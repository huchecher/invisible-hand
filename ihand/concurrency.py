"""Multi-Agent Concurrency Guard & Background Window Pinning Engine (v4.1).

Solves two core multi-agent & background desktop challenges on macOS:
1. **Anti-Collision Concurrency (`MultiAgentCoordinator`)**:
   - **Per-App Async Locks**: Agent A working on `Notes` and Agent B working on `Safari` execute 100% in parallel;
     if two agents target the SAME app (`WeChat`), the second waits cleanly in FIFO order so UI states never collide!
   - **Global Hardware Seat Lock (`seat_lock`)**: Serializes the brief moments when an action touches global
     single-seat OS resources (system `NSPasteboard` clipboard in `type_text`, foreground window activation in
     `open_app` / foreground `press_key`, or physical cursor in `hover` / `pixel_click` / `drag`).
     Pure background `AX` actions (`press`, `set_value`, `select_menu`, background `CGEventPostToPid`) bypass `seat_lock`!
   - **Per-Agent Step Accounting**: Tracks action budgets per `agent_id` in addition to global shield telemetry.

2. **Background Window Pinning & `CGWindowID` X-Ray Discovery (`list_cg_windows` / `find_cg_window`)**:
   - Enumerates live macOS WindowServer `CGWindowID`s (`kCGWindowNumber`) even when a window is 100% covered
     behind other full-sized windows!
   - Allows each `agent_id` to pin a specific `(app_name, window_id, window_title, background=True)` target
     so subsequent snapshots (including Vision OCR/SoM via `screencapture -x -o -l <CGWindowID>`) and actions
     stay locked onto that exact background window without bringing it to the front!
"""
from __future__ import annotations

import asyncio
import platform
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Any, AsyncIterator

from .protocol import ActionKind

IS_MAC = platform.system() == "Darwin"

if IS_MAC:
    try:
        import Quartz

        # Eagerly resolve & warm PyObjC bridge symbols at import time on main thread
        # so concurrent cold-start calls NEVER hit ObjCLazyModule.__getattr__ race (`KeyError: 'CGWindowListCopyWindowInfo'`)!
        _CGWindowListCopyWindowInfo = Quartz.CGWindowListCopyWindowInfo
        _kCGWindowListExcludeDesktopElements = int(Quartz.kCGWindowListExcludeDesktopElements)
        _kCGWindowListOptionOnScreenOnly = int(Quartz.kCGWindowListOptionOnScreenOnly)
        _kCGWindowListOptionAll = int(Quartz.kCGWindowListOptionAll)
        _kCGNullWindowID = int(Quartz.kCGNullWindowID)
        _ = _CGWindowListCopyWindowInfo(_kCGWindowListOptionOnScreenOnly, _kCGNullWindowID)
        QUARTZ_WIN_AVAILABLE = True
    except Exception:  # pragma: no cover
        QUARTZ_WIN_AVAILABLE = False
else:  # pragma: no cover
    QUARTZ_WIN_AVAILABLE = False

# Actions that touch global single-seat hardware/clipboard state
SEAT_EXCLUSIVE_KINDS = {
    ActionKind.TYPE_TEXT,
    ActionKind.HOVER,
    ActionKind.DRAG,
    ActionKind.PIXEL_CLICK,
    ActionKind.PICK_FILE,
}


def list_cg_windows(
    app_name: str = "",
    title_contains: str = "",
    *,
    on_screen_only: bool = False,
) -> list[dict[str, Any]]:
    """List macOS application windows with their hardware `CGWindowID` (including occluded background windows!)."""
    if not QUARTZ_WIN_AVAILABLE:
        return []
    opts = _kCGWindowListExcludeDesktopElements
    if on_screen_only:
        opts |= _kCGWindowListOptionOnScreenOnly
    else:
        opts |= _kCGWindowListOptionAll

    raw_list = _CGWindowListCopyWindowInfo(opts, _kCGNullWindowID) or []
    app_q = app_name.strip().casefold()
    title_q = title_contains.strip().casefold()
    results: list[dict[str, Any]] = []

    for info in raw_list:
        layer = int(info.get("kCGWindowLayer", 0))
        if layer != 0:
            continue
        b = info.get("kCGWindowBounds") or {}
        w = float(b.get("Width", 0.0))
        h = float(b.get("Height", 0.0))
        if w < 80 or h < 60:
            continue
        alpha = float(info.get("kCGWindowAlpha", 1.0))
        if alpha <= 0.01:
            continue

        owner = str(info.get("kCGWindowOwnerName") or "")
        title = str(info.get("kCGWindowName") or "")
        pid = int(info.get("kCGWindowOwnerPID", 0))
        wid = int(info.get("kCGWindowNumber", 0))
        on_screen = bool(info.get("kCGWindowIsOnscreen", False))

        if app_q and app_q not in owner.casefold():
            continue
        if title_q and title_q not in title.casefold():
            continue

        results.append(
            {
                "window_id": wid,
                "app_name": owner,
                "pid": pid,
                "title": title,
                "on_screen": on_screen,
                "bounds": {
                    "x": round(float(b.get("X", 0.0)), 1),
                    "y": round(float(b.get("Y", 0.0)), 1),
                    "width": round(w, 1),
                    "height": round(h, 1),
                },
            }
        )

    # Prefer on-screen (including occluded!) windows with titles first, ordered front-to-back as returned by WindowServer
    results.sort(key=lambda item: (not item["on_screen"], item["title"] == ""))
    return results


def find_cg_window(
    *,
    window_id: int = 0,
    app_name: str = "",
    title_contains: str = "",
) -> dict[str, Any] | None:
    """Locate a specific window's metadata and `CGWindowID`."""
    all_wins = list_cg_windows(
        app_name="" if window_id > 0 else app_name,
        title_contains="" if window_id > 0 else title_contains,
        on_screen_only=False,
    )
    if window_id > 0:
        for w in all_wins:
            if w["window_id"] == window_id:
                return w
        return None
    return all_wins[0] if all_wins else None


@dataclass
class AgentWindowPin:
    agent_id: str
    app_name: str
    window_id: int = 0
    window_title: str = ""
    background: bool = True    # True = operate & capture in background without bringing window to front!
    strict: bool = False       # True = reject accidental calls targeting a different app while pinned
    pinned_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MultiAgentCoordinator:
    """Coordinates concurrent agents with per-app locks, global seat mutex, and per-agent window pins."""

    def __init__(self) -> None:
        self._app_locks: dict[str, asyncio.Lock] = {}
        self._app_holders: dict[str, str] = {}
        self._seat_lock = asyncio.Lock()
        self._seat_holder: str = ""
        self._pin_lock = threading.RLock()
        self.pins: dict[str, AgentWindowPin] = {}
        self.agent_steps: dict[str, int] = {}

    @staticmethod
    def normalize_app_key(app_name: str) -> str:
        raw = (app_name or "").strip().casefold()
        if raw in ("weixin", "微信", "com.tencent.xinwechat"):
            return "wechat"
        if raw in ("备忘录", "com.apple.notes"):
            return "notes"
        if raw in ("访达", "com.apple.finder"):
            return "finder"
        return raw or "__frontmost__"

    def pin_window(
        self,
        *,
        agent_id: str,
        app_name: str = "",
        window_id: int = 0,
        window_title: str = "",
        background: bool = True,
        strict: bool = False,
    ) -> dict[str, Any]:
        win = find_cg_window(window_id=window_id, app_name=app_name, title_contains=window_title)
        resolved_app = (win["app_name"] if win else app_name).strip()
        resolved_wid = int(win["window_id"]) if win else int(window_id)
        resolved_title = str(win["title"]) if (win and not window_title) else window_title

        if not resolved_app and not resolved_wid:
            return {
                "ok": False,
                "code": "WINDOW_NOT_FOUND",
                "message": f"未找到可锁定的目标窗口（app={app_name!r}, title={window_title!r}, window_id={window_id}）",
            }

        pin = AgentWindowPin(
            agent_id=agent_id,
            app_name=resolved_app,
            window_id=resolved_wid,
            window_title=resolved_title,
            background=background,
            strict=strict,
            pinned_at=time.time(),
        )
        with self._pin_lock:
            self.pins[agent_id] = pin
        return {
            "ok": True,
            "pin": pin.to_dict(),
            "matched_window": win,
            "message": (
                f"已为智能体 {agent_id!r} 锁定目标窗口：{resolved_app}"
                + (f"「{resolved_title}」" if resolved_title else "")
                + (f" (CGWindowID={resolved_wid})" if resolved_wid else "")
                + (" · 后台静默穿透模式（不抢顶层焦点）" if background else " · 允许前置")
            ),
        }

    def unpin_window(self, agent_id: str) -> dict[str, Any]:
        with self._pin_lock:
            removed = self.pins.pop(agent_id, None)
        return {
            "ok": True,
            "agent_id": agent_id,
            "unpinned": removed.to_dict() if removed else None,
            "message": f"已解除智能体 {agent_id!r} 的窗口锁定" if removed else f"智能体 {agent_id!r} 当前无锁定窗口",
        }

    def get_pin(self, agent_id: str) -> AgentWindowPin | None:
        with self._pin_lock:
            return self.pins.get(agent_id)

    def list_pins(self) -> list[dict[str, Any]]:
        with self._pin_lock:
            return [p.to_dict() for p in self.pins.values()]

    def needs_seat_lock(self, kind: ActionKind, background: bool) -> bool:
        if kind in SEAT_EXCLUSIVE_KINDS:
            return True
        if kind == ActionKind.OPEN_APP and not background:
            return True
        if kind == ActionKind.PRESS_KEY and not background:
            return True
        return False

    @asynccontextmanager
    async def guard_action(
        self,
        *,
        agent_id: str,
        app_name: str,
        kind: ActionKind,
        background: bool,
    ) -> AsyncIterator[dict[str, Any]]:
        """Acquire per-app lock (always) + global hardware seat lock (only if touching clipboard/cursor/foreground)."""
        app_key = self.normalize_app_key(app_name)
        app_lock = self._app_locks.setdefault(app_key, asyncio.Lock())
        want_seat = self.needs_seat_lock(kind, background)

        t0 = time.monotonic()
        contended_with = self._app_holders.get(app_key, "")
        async with app_lock:
            self._app_holders[app_key] = agent_id
            try:
                if want_seat:
                    async with self._seat_lock:
                        self._seat_holder = agent_id
                        try:
                            waited_ms = int((time.monotonic() - t0) * 1000)
                            self.agent_steps[agent_id] = self.agent_steps.get(agent_id, 0) + 1
                            yield {"app_key": app_key, "seat_locked": True, "waited_ms": waited_ms, "contended_with": contended_with}
                        finally:
                            self._seat_holder = ""
                else:
                    waited_ms = int((time.monotonic() - t0) * 1000)
                    self.agent_steps[agent_id] = self.agent_steps.get(agent_id, 0) + 1
                    yield {"app_key": app_key, "seat_locked": False, "waited_ms": waited_ms, "contended_with": contended_with}
            finally:
                if self._app_holders.get(app_key) == agent_id:
                    self._app_holders.pop(app_key, None)

    def status_summary(self) -> dict[str, Any]:
        return {
            "active_app_holders": dict(self._app_holders),
            "seat_holder": self._seat_holder,
            "pinned_windows": self.list_pins(),
            "agent_steps": dict(self.agent_steps),
        }
