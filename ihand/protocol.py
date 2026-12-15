"""Core protocol, qualified snapshot refs (@s<snap>:e<idx>), and delivery dispositions.

Design invariants:
1. Every action targeting an element uses a snapshot-scoped ref (`@s8f3k2p9:e12`) or explicit selector,
   verified against live state before execution.
2. Snapshot store lives strictly in memory (LRU + TTL) so private desktop/note/mail text is never leaked to disk.
3. Every action returns an explicit Disposition (`delivery` + `retry`) so callers never double-click/double-submit
   when macOS AX returns kAXErrorCannotComplete (-25204) or pasteboard verification is indeterminate.
"""
from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class TargetKind(str, Enum):
    NATIVE = "native"          # macOS native App via PyObjC Accessibility
    MENU = "menu"              # macOS App Menu Bar via PyObjC Accessibility
    WEB = "web"                # Browser page via pure-Python CDP or JXA DOM bridge
    VISION = "vision"          # Self-drawn UI / Canvas via Apple Vision OCR + SoM + Retina Quartz
    SYSTEM = "system"          # App/Window/Clipboard/System via AppKit & AppleScript
    AUTO = "auto"              # Router inspects target and picks optimal hand


class ActionKind(str, Enum):
    SNAPSHOT = "snapshot"
    PRESS = "press"            # Semantic click / AXPress / DOM click
    SET_VALUE = "set_value"    # Direct AXValue / DOM value write + read-back verification
    TYPE_TEXT = "type_text"    # Pasteboard-backed or keystroke input with focus & frontmost check
    FOCUS = "focus"
    CHECK = "check"            # Idempotent checkbox check
    UNCHECK = "uncheck"        # Idempotent checkbox uncheck
    SELECT_MENU = "select_menu"  # Menu path e.g. ["文件", "新建文件夹"]
    PRESS_KEY = "press_key"    # Key or shortcut e.g. "enter", "cmd+s"
    SCROLL = "scroll"          # Scroll up/down/left/right
    OPEN_APP = "open_app"      # Launch / activate app or open URL
    HOVER = "hover"            # 35ms micro-hover (triggers CSS :hover / mouseenter) + instant cursor snap-back!
    DRAG = "drag"              # Smooth Bezier drag-and-drop between two @refs or coordinates (headed L2)
    PICK_FILE = "pick_file"    # Penetrate native macOS Open/Save panel (AXSheet or openAndSavePanelService) by file path!
    PIXEL_CLICK = "pixel_click"  # Headed physical cursor Bezier move + click (L2/approval gated)


class DeliveryState(str, Enum):
    DELIVERED_VERIFIED = "delivered_verified"      # Action succeeded AND post-state verified
    DELIVERED_UNVERIFIED = "delivered_unverified"  # OS accepted action, post-state check pending/unchanged
    ALREADY_IN_STATE = "already_in_state"          # Idempotent check/uncheck/set already satisfied
    UNCERTAIN = "uncertain"                        # e.g. AX -25204 or SecureTextField: DO NOT auto-retry!
    NOT_DELIVERED = "not_delivered"                # Refused/stale/not found before side effect: SAFE to retry/fallback


class RetryPolicy(str, Enum):
    SAFE = "safe"              # Guaranteed no side effect occurred; safe to fallback or retry
    INSPECT_FIRST = "inspect_first"  # Must re-snapshot and verify before deciding to retry
    NEVER = "never"            # Blocked by safety gate, stop signal, or non-retryable error


@dataclass
class Bounds:
    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[float, float]:
        return (round(self.x + self.width / 2.0, 1), round(self.y + self.height / 2.0, 1))

    def to_dict(self) -> dict[str, float]:
        return {
            "x": round(self.x, 1),
            "y": round(self.y, 1),
            "width": round(self.width, 1),
            "height": round(self.height, 1),
        }


@dataclass
class ElementNode:
    ref: str                   # Qualified ref e.g. "@s4f8a1c2e:e0"
    index: int
    hand: str
    role: str
    name: str = ""
    description: str = ""
    value: str = ""
    enabled: bool = True
    focused: bool = False
    checked: bool | None = None
    window: str = ""
    surface: str = "window"    # window | sheet | alert | popover | menubar | web | vision
    children_count: int = 0    # Non-zero in skeleton mode when subtree was truncated
    bounds: Bounds | None = None
    confidence: float = 1.0    # <1.0 for Vision OCR / SoM nodes
    som_id: int | None = None  # Set-of-Mark visual badge number [0], [1], ...
    path: tuple[int, ...] = field(default_factory=tuple, repr=False)
    live_handle: Any = field(default=None, repr=False)  # In-memory PyObjC AXUIElement or DOM selector

    def to_public_dict(self, compact: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ref": self.ref,
            "role": self.role,
            "name": self.name,
        }
        if self.window:
            out["window"] = self.window
        if self.path:
            out["path"] = "/".join(str(x) for x in self.path)
        if self.som_id is not None:
            out["som_id"] = self.som_id
        if self.value:
            out["value"] = self.value[:120] + ("…" if len(self.value) > 120 else "")
        if not compact:
            if self.description and self.description != self.name:
                out["description"] = self.description[:120]
            if not self.enabled:
                out["enabled"] = False
            if self.focused:
                out["focused"] = True
            if self.checked is not None:
                out["checked"] = self.checked
            if self.window:
                out["window"] = self.window
            if self.surface != "window":
                out["surface"] = self.surface
            if self.children_count > 0:
                out["children_count"] = self.children_count
            if self.bounds is not None:
                out["bounds"] = self.bounds.to_dict()
            if self.confidence < 1.0:
                out["confidence"] = round(self.confidence, 3)
        else:
            if not self.enabled:
                out["enabled"] = False
            if self.checked is not None:
                out["checked"] = self.checked
            if self.children_count > 0:
                out["children_count"] = self.children_count
            if self.bounds is not None and self.hand == "vision":
                out["bounds"] = self.bounds.to_dict()
        return out

    def format_compact_line(self) -> str:
        badge = f"[#{self.som_id}] " if self.som_id is not None else ""
        parts = [f"{self.ref} {badge}[{self.role}]"]
        label = self.name or self.description or "(无名)"
        parts.append(f'"{label}"')
        if self.value:
            v = self.value[:60] + ("…" if len(self.value) > 60 else "")
            parts.append(f"val={v!r}")
        if self.checked is not None:
            parts.append("checked" if self.checked else "unchecked")
        if not self.enabled:
            parts.append("disabled")
        if self.focused:
            parts.append("focused")
        if self.children_count > 0:
            parts.append(f"children={self.children_count}")
        if self.surface != "window":
            parts.append(f"surface={self.surface}")
        elif self.window:
            parts.append(f"win={self.window!r}")
        if self.bounds is not None and self.hand == "vision":
            cx, cy = self.bounds.center
            parts.append(f"@({cx:g},{cy:g})")
        return " ".join(parts)


@dataclass
class Disposition:
    delivery: DeliveryState
    retry: RetryPolicy
    reason: str = ""

    def to_dict(self) -> dict[str, str]:
        d = {"delivery": self.delivery.value, "retry": self.retry.value}
        if self.reason:
            d["reason"] = self.reason
        return d


@dataclass
class SnapshotRecord:
    snapshot_id: str
    created_at: float
    hand: str
    app_name: str = ""
    bundle_id: str = ""
    pid: int = 0
    window_id: int = 0
    url: str = ""
    title: str = ""
    surface: str = "window"
    skeleton: bool = False
    som: bool = False
    smart_pruned_count: int = 0
    truncated: bool = False
    total_scanned: int = 0
    screenshot_path: str = ""
    som_screenshot_path: str = ""
    elements: list[ElementNode] = field(default_factory=list)
    surfaces_detected: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def get_element(self, ref: str) -> ElementNode | None:
        for el in self.elements:
            if el.ref == ref:
                return el
        return None

    def to_public_dict(self, compact: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "snapshot_id": self.snapshot_id,
            "hand": self.hand,
            "app_name": self.app_name,
            "bundle_id": self.bundle_id,
            "pid": self.pid,
            "url": self.url,
            "title": self.title,
            "surface": self.surface,
            "skeleton": self.skeleton,
            "truncated": self.truncated,
            "element_count": len(self.elements),
            "surfaces_detected": self.surfaces_detected,
            "screenshot_path": self.screenshot_path,
            "notes": self.notes,
            "elements": [e.to_public_dict(compact=compact) for e in self.elements],
            "compact_text": "\n".join(e.format_compact_line() for e in self.elements),
        }
        if self.som:
            out["som"] = True
            out["som_screenshot_path"] = self.som_screenshot_path
        if self.smart_pruned_count > 0:
            out["smart_pruned_count"] = self.smart_pruned_count
        if self.window_id > 0:
            out["window_id"] = self.window_id
        return out


class SnapshotStore:
    """In-memory LRU store for snapshots and live element refs."""

    def __init__(self, max_snapshots: int = 32, ttl_seconds: float = 300.0):
        self.max_snapshots = max_snapshots
        self.ttl_seconds = ttl_seconds
        self._records: OrderedDict[str, SnapshotRecord] = OrderedDict()

    def new_id(self) -> str:
        return "s" + secrets.token_hex(4)

    def put(self, record: SnapshotRecord) -> SnapshotRecord:
        self._prune()
        self._records[record.snapshot_id] = record
        self._records.move_to_end(record.snapshot_id)
        while len(self._records) > self.max_snapshots:
            self._records.popitem(last=False)
        return record

    def get(self, snapshot_id: str) -> SnapshotRecord | None:
        self._prune()
        rec = self._records.get(snapshot_id)
        if rec is not None:
            self._records.move_to_end(snapshot_id)
        return rec

    def latest_for_app(self, app_name: str = "") -> SnapshotRecord | None:
        self._prune()
        for rec in reversed(self._records.values()):
            if not app_name or rec.app_name.casefold() == app_name.casefold() or app_name.casefold() in rec.app_name.casefold():
                return rec
        return None

    def resolve_ref(self, ref: str) -> tuple[SnapshotRecord | None, ElementNode | None, str]:
        """Parse `@s1234abcd:e5` -> (SnapshotRecord, ElementNode, error_code)."""
        raw = ref.strip()
        if not raw.startswith("@") or ":e" not in raw:
            return None, None, "INVALID_REF_FORMAT"
        snap_id, idx_part = raw[1:].split(":e", 1)
        if not idx_part.isdigit():
            return None, None, "INVALID_REF_FORMAT"
        rec = self.get(snap_id)
        if rec is None:
            return None, None, "SNAPSHOT_EXPIRED"
        node = rec.get_element(raw)
        if node is None:
            return rec, None, "STALE_REF"
        return rec, node, ""

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._records.items() if now - v.created_at > self.ttl_seconds]
        for k in expired:
            self._records.pop(k, None)


@dataclass
class ActionRequest:
    kind: ActionKind
    target: TargetKind = TargetKind.AUTO
    app_name: str = ""
    window_id: int = 0         # Locked CGWindowID (0 = default)
    window_title: str = ""     # Optional window title filter
    background: bool = False   # True = DO NOT bring target app to front; operate silently behind other windows!
    ref: str = ""              # Qualified ref e.g. "@s8f3k2p9:e8"
    to_ref: str = ""           # Destination @ref for drag
    name: str = ""             # Fallback substring/exact name match if no ref supplied
    role: str = ""             # Optional role filter when matching by name
    text: str = ""             # Text for set_value / type_text
    file_path: str = ""        # Local file path for pick_file
    key: str = ""              # Key/shortcut for press_key e.g. "enter", "cmd+s"
    menu_path: list[str] = field(default_factory=list)  # e.g. ["文件", "新建文件夹"]
    direction: str = "down"    # Scroll direction: down | up | left | right
    amount: int = 3            # Scroll ticks
    x: float | None = None     # Logical or screenshot coordinates for pixel_click / hover / drag
    y: float | None = None
    to_x: float | None = None  # Destination logical coordinates for drag
    to_y: float | None = None
    coord_space: str = "points"  # "points" (logical screen points) or "pixels" (Retina screenshot pixels)
    snap_back: bool = True     # For hover: snap physical cursor back to user's original spot after 40ms!
    hold_ms: int = 45          # Hover dwell time in milliseconds
    url: str = ""
    profile: str = "careful"   # instant | brisk | careful | slow
    dry_run: bool = False
    headed: bool = False       # Physical cursor/foreground allowed?
    verify: bool = True        # Automatically re-snapshot to verify post-action state
    approval_token: str = ""   # Token from an approved L2/L3 request
    agent_id: str = "local-agent"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"] = self.kind.value
        d["target"] = self.target.value
        if self.text and "secure" in self.role.lower():
            d["text"] = "***REDACTED***"
        return d


@dataclass
class HandResult:
    ok: bool
    hand: str
    code: str = "OK"           # OK | STALE_REF | AMBIGUOUS_TARGET | PERMISSION_DENIED | APPROVAL_REQUIRED | STOPPED_FOR_HUMAN | ...
    message: str = ""
    disposition: Disposition = field(
        default_factory=lambda: Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE)
    )
    safety_level: str = "L1"
    needs_human: str = ""      # Non-empty if captcha / 2FA / risk / L2-L3 gate hit
    approval_id: str = ""
    snapshot: dict[str, Any] | None = None
    post_snapshot: dict[str, Any] | None = None
    ui_diff: dict[str, Any] | None = None
    data: dict[str, Any] = field(default_factory=dict)
    timing_ms: int = 0
    log: list[str] = field(default_factory=list)

    def to_envelope(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.ok,
            "hand": self.hand,
            "code": self.code,
            "safety_level": self.safety_level,
            "message": self.message,
            "disposition": self.disposition.to_dict(),
            "timing_ms": self.timing_ms,
        }
        if self.needs_human:
            out["needs_human"] = self.needs_human
        if self.approval_id:
            out["approval_id"] = self.approval_id
        if self.data:
            out["data"] = self.data
        if self.ui_diff is not None:
            out["ui_diff"] = self.ui_diff
        if self.snapshot is not None:
            out["snapshot"] = self.snapshot
        if self.post_snapshot is not None:
            out["post_snapshot"] = self.post_snapshot
        if self.log:
            out["log"] = self.log
        return out
