"""Non-Intrusive Human Demonstration Recorder — Teach Mode (v4.0 Pillar 3).

How it works:
1. Uses a listen-only `Quartz.CGEventTapCreate(..., kCGEventTapOptionListenOnly, ...)` in a dedicated
   background `CFRunLoop` thread, leveraging `InvisibleHandDaemon.app`'s existing Accessibility permission.
2. Never intercepts, delays, or alters user input!
3. On each human left-click or Command shortcut / Enter key:
   - Ignores clicks on `InvisibleHandConsole` (the HUD itself).
   - Queries `AXUIElementCopyElementAtPosition(system_wide, x, y)` to resolve the exact native control's
     `app_name`, `role`, `name`/`description`, and `window`.
   - Synthesizes clean semantic `ActPayload` steps (`press` by `name`+`role`, or fallback `pixel_click` if unnamed,
     plus `press_key` for shortcuts/Enter) ready to save directly into `PlaybookStore`!
"""
from __future__ import annotations

import platform
import threading
import time
from typing import Any

from .playbooks import Playbook, PlaybookStore, sanitize_playbook_name

IS_MAC = platform.system() == "Darwin"

if IS_MAC:
    try:
        import AppKit
        import CoreFoundation
        import Quartz
        from ApplicationServices import (
            AXUIElementCopyAttributeValue,
            AXUIElementCopyElementAtPosition,
            AXUIElementCreateSystemWide,
            AXUIElementGetPid,
        )

        RECORDER_AVAILABLE = True
    except Exception:  # pragma: no cover
        RECORDER_AVAILABLE = False
else:  # pragma: no cover
    RECORDER_AVAILABLE = False

KEYCODE_TO_NAME = {
    36: "enter",
    48: "tab",
    53: "esc",
    51: "delete",
    49: "space",
    126: "up",
    125: "down",
    123: "left",
    124: "right",
    0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v",
    11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t", 31: "o", 32: "u",
    34: "i", 35: "p", 37: "l", 38: "j", 40: "k", 45: "n", 46: "m",
}

IGNORED_BUNDLES = {
    "com.hucheche.invisible-hand-console",
    "com.hucheche.invisible-hand-daemon",
}


def _ax_attr(el: Any, attr: str) -> Any:
    try:
        err, val = AXUIElementCopyAttributeValue(el, attr, None)
        return val if err == 0 else None
    except Exception:
        return None


class TeachRecorder:
    def __init__(self, playbook_store: PlaybookStore):
        self.store = playbook_store
        self._lock = threading.RLock()
        self.recording: bool = False
        self.current_name: str = ""
        self.started_at: float = 0.0
        self.steps: list[dict[str, Any]] = []
        self._thread: threading.Thread | None = None
        self._runloop: Any = None
        self._tap: Any = None
        self._last_click_ts: float = 0.0

    def _status_unlocked(self) -> dict[str, Any]:
        return {
            "recording": self.recording,
            "name": self.current_name,
            "step_count": len(self.steps),
            "elapsed_seconds": int(time.time() - self.started_at) if self.recording else 0,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._status_unlocked()

    def start(self, name: str = "") -> dict[str, Any]:
        with self._lock:
            if self.recording:
                st = self._status_unlocked()
                return {
                    "ok": True,
                    "already_recording": True,
                    **st,
                    "message": f"当前已在示教录制中（{st['name']}，已录 {st['step_count']} 步）",
                }
            self.current_name = sanitize_playbook_name(name or f"demo-{time.strftime('%H%M%S')}")
            self.steps = []
            self.started_at = time.time()
            self.recording = True

        if RECORDER_AVAILABLE:
            self._thread = threading.Thread(target=self._event_tap_loop, daemon=True)
            self._thread.start()

        return {
            "ok": True,
            "recording": True,
            "name": self.current_name,
            "message": f"已开启示教录制（{self.current_name}）：请正常点击或按键操作，完成后再次点击停止即可生成可复用剧本",
        }

    def stop_and_save(self, name: str = "", description: str = "") -> dict[str, Any]:
        with self._lock:
            was_recording = self.recording
            self.recording = False
            final_name = sanitize_playbook_name(name or self.current_name or f"demo-{time.strftime('%H%M%S')}")
            captured = list(self.steps)
            rl = self._runloop
            self._runloop = None

        if rl is not None and RECORDER_AVAILABLE:
            try:
                CoreFoundation.CFRunLoopStop(rl)
            except Exception:
                pass

        if not was_recording and not captured:
            return {"ok": False, "code": "NOT_RECORDING", "message": "当前未处于示教录制状态"}

        if not captured:
            return {
                "ok": True,
                "recording": False,
                "saved_playbook": None,
                "step_count": 0,
                "message": "示教录制已结束（未捕获到点击或按键动作，未生成空剧本）",
            }

        primary_app = ""
        for st in captured:
            if st.get("app_name"):
                primary_app = st["app_name"]
                break

        pb = Playbook(
            name=final_name,
            description=description or f"人类示教录制剧本（共 {len(captured)} 步，主应用：{primary_app or '桌面'}）",
            app_name=primary_app,
            steps=captured,
            source="recorded",
        )
        saved = self.store.save(pb)
        return {
            "ok": True,
            "recording": False,
            "saved_playbook": saved,
            "step_count": len(captured),
            "message": f"示教录制已保存为剧本「{pb.name}」（共捕获 {len(captured)} 步语义动作）",
        }

    def _inspect_click_at(self, x: float, y: float) -> dict[str, Any] | None:
        try:
            sys_wide = AXUIElementCreateSystemWide()
            err, hit = AXUIElementCopyElementAtPosition(sys_wide, float(x), float(y), None)
            if err != 0 or hit is None:
                return None

            # Climb up to 3 ancestors if hit is an unlabelled decorative child (e.g. AXImage inside AXButton)
            cur = hit
            for _ in range(3):
                role_now = str(_ax_attr(cur, "AXRole") or "")
                title_now = str(_ax_attr(cur, "AXTitle") or _ax_attr(cur, "AXDescription") or "").strip()
                if role_now in ("AXButton", "AXMenuItem", "AXTextField", "AXTextArea", "AXSearchField", "AXLink", "AXCheckBox", "AXRadioButton") or title_now:
                    break
                parent = _ax_attr(cur, "AXParent")
                if parent is None:
                    break
                cur = parent

            err_p, pid = AXUIElementGetPid(cur, None)
            if err_p != 0 or not pid:
                return None
            ns_app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
            if ns_app is None:
                return None
            bundle_id = str(ns_app.bundleIdentifier() or "")
            if bundle_id in IGNORED_BUNDLES:
                return None
            app_name = str(ns_app.localizedName() or "")
            role = str(_ax_attr(cur, "AXRole") or "")
            label = str(_ax_attr(cur, "AXTitle") or _ax_attr(cur, "AXDescription") or "").strip()

            if label and role in ("AXButton", "AXLink", "AXMenuItem", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXTab"):
                return {
                    "kind": "press",
                    "app_name": app_name,
                    "role": role,
                    "name": label,
                }
            if role in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"):
                step: dict[str, Any] = {"kind": "focus", "app_name": app_name, "role": role}
                if label:
                    step["name"] = label
                return step
            if label:
                return {"kind": "press", "app_name": app_name, "name": label}
            return {
                "kind": "pixel_click",
                "app_name": app_name,
                "x": round(x, 1),
                "y": round(y, 1),
                "headed": True,
            }
        except Exception:
            return None

    def _event_tap_loop(self) -> None:
        mask = (
            Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDown)
            | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
        )

        def callback(proxy: Any, ev_type: int, event: Any, refcon: Any) -> Any:
            if not self.recording:
                return event
            try:
                if ev_type == Quartz.kCGEventLeftMouseDown:
                    now = time.monotonic()
                    if now - self._last_click_ts < 0.12:
                        return event
                    self._last_click_ts = now
                    loc = Quartz.CGEventGetLocation(event)
                    step = self._inspect_click_at(float(loc.x), float(loc.y))
                    if step is not None:
                        with self._lock:
                            self.steps.append(step)
                elif ev_type == Quartz.kCGEventKeyDown:
                    keycode = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                    flags = int(Quartz.CGEventGetFlags(event))
                    has_cmd = bool(flags & Quartz.kCGEventFlagMaskCommand)
                    # Only record intentional Command shortcuts or Enter/Tab/Esc (never log raw password/chat characters!)
                    if has_cmd or keycode in (36, 48, 53):
                        base = KEYCODE_TO_NAME.get(keycode)
                        if base:
                            mods = []
                            if flags & Quartz.kCGEventFlagMaskControl:
                                mods.append("ctrl")
                            if flags & Quartz.kCGEventFlagMaskAlternate:
                                mods.append("opt")
                            if flags & Quartz.kCGEventFlagMaskShift:
                                mods.append("shift")
                            if has_cmd:
                                mods.append("cmd")
                            key_str = "+".join([*mods, base])
                            ws = AppKit.NSWorkspace.sharedWorkspace()
                            front = ws.frontmostApplication()
                            bid = str(front.bundleIdentifier() or "") if front else ""
                            if bid not in IGNORED_BUNDLES:
                                app_n = str(front.localizedName() or "") if front else ""
                                if app_n:
                                    with self._lock:
                                        self.steps.append({"kind": "press_key", "app_name": app_n, "key": key_str})
            except Exception:
                pass
            return event

        tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,
            mask,
            callback,
            None,
        )
        if tap is None:
            return
        self._tap = tap
        src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        rl = CoreFoundation.CFRunLoopGetCurrent()
        self._runloop = rl
        CoreFoundation.CFRunLoopAddSource(rl, src, CoreFoundation.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        CoreFoundation.CFRunLoopRun()
