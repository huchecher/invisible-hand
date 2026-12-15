"""Upgraded Native macOS Accessibility Hand (PyObjC).

Evolves ~/.claude/skills/invisible-hand/tools/ with:
1. Qualified snapshot refs (@s<id>:e<idx>) + live AXUIElement verification before acting.
2. Progressive Skeleton mode (`skeleton=True` -> shallow tree with `children_count`) + Subtree Drill (`root_ref`).
3. Multi-surface support: windows, sheets, alerts/dialogs, popovers, focused element, and full App Menu Bar!
4. Element screen bounds (`kAXPositionAttribute` / `kAXSizeAttribute`) without screenshots.
5. Idempotent Check/Uncheck, Menu Bar path click (`["文件", "新建"]`), cursorless `AXPress` & `AXValue` set,
   plus pasteboard-backed `type_text` (multi-UTI backup & restore + focus check) and `front_is`-guarded key sending.
6. Explicit DeliveryState handling for `AX_CANNOT_COMPLETE (-25204)` so callers never double-execute.
"""
from __future__ import annotations

import os
import platform
import subprocess
import time
from typing import Any

from ..diff import smart_prune_elements
from ..humanizer import bezier_trajectory
from ..profiles import match_app_profile
from ..protocol import (
    ActionKind,
    ActionRequest,
    Bounds,
    DeliveryState,
    Disposition,
    ElementNode,
    HandResult,
    RetryPolicy,
    SnapshotRecord,
    SnapshotStore,
)
from .vision_hand import CornerFailsafeTriggered, check_corner_failsafe, get_cursor_position

IS_MAC = platform.system() == "Darwin"

if IS_MAC:
    try:
        import AppKit
        import CoreFoundation
        import Quartz
        from ApplicationServices import (
            AXIsProcessTrusted,
            AXIsProcessTrustedWithOptions,
            AXUIElementCopyActionNames,
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementCreateSystemWide,
            AXUIElementGetPid,
            AXUIElementPerformAction,
            AXUIElementSetAttributeValue,
            AXUIElementSetMessagingTimeout,
            AXValueGetValue,
            kAXValueCGPointType,
            kAXValueCGSizeType,
        )

        # Standard macOS Accessibility CFString attribute/action constants (HIServices/AXAttributeConstants.h)
        kAXWindowsAttribute = "AXWindows"
        kAXChildrenAttribute = "AXChildren"
        kAXRoleAttribute = "AXRole"
        kAXSubroleAttribute = "AXSubrole"
        kAXTitleAttribute = "AXTitle"
        kAXDescriptionAttribute = "AXDescription"
        kAXIdentifierAttribute = "AXIdentifier"
        kAXValueAttribute = "AXValue"
        kAXEnabledAttribute = "AXEnabled"
        kAXFocusedAttribute = "AXFocused"
        kAXFocusedUIElementAttribute = "AXFocusedUIElement"
        kAXFocusedWindowAttribute = "AXFocusedWindow"
        kAXMainWindowAttribute = "AXMainWindow"
        kAXMenuBarAttribute = "AXMenuBar"
        kAXSheetsAttribute = "AXSheets"
        kAXPositionAttribute = "AXPosition"
        kAXSizeAttribute = "AXSize"
        kAXPressAction = "AXPress"
        kAXCancelAction = "AXCancel"

        PYOBJC_AVAILABLE = True
        PYOBJC_ERR = ""
    except Exception as exc:  # pragma: no cover
        PYOBJC_AVAILABLE = False
        PYOBJC_ERR = str(exc)
else:  # pragma: no cover
    PYOBJC_AVAILABLE = False
    PYOBJC_ERR = "仅支持 macOS (Darwin)"

AX_CANNOT_COMPLETE = -25204

ACTIONABLE_ROLES = {
    "AXButton",
    "AXTextField",
    "AXSecureTextField",
    "AXTextArea",
    "AXSearchField",
    "AXLink",
    "AXMenuItem",
    "AXMenuBarItem",
    "AXMenuButton",
    "AXPopUpButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXSlider",
    "AXComboBox",
    "AXTabGroup",
    "AXRadioGroup",
    "AXDisclosureTriangle",
    "AXIncrementor",
    "AXColorWell",
    "AXRow",
    "AXCell",
    "AXOutlineRow",
    "AXStaticText",
}

CONTAINER_ROLES = {
    "AXGroup",
    "AXScrollArea",
    "AXSplitGroup",
    "AXToolbar",
    "AXTabGroup",
    "AXOutline",
    "AXTable",
    "AXList",
    "AXWebArea",
    "AXSheet",
    "AXDrawer",
    "AXPopover",
}

SET_ROLES = {
    "AXTextField",
    "AXSecureTextField",
    "AXTextArea",
    "AXSearchField",
    "AXComboBox",
}

KEY_CODES = {
    "enter": 36,
    "return": 36,
    "tab": 48,
    "escape": 53,
    "esc": 53,
    "delete": 51,
    "backspace": 51,
    "forwarddelete": 117,
    "space": 49,
    "up": 126,
    "down": 125,
    "left": 123,
    "right": 124,
    "home": 115,
    "end": 119,
    "pageup": 116,
    "pagedown": 121,
}


def check_ax_trusted(prompt: bool = False) -> bool:
    if not PYOBJC_AVAILABLE:
        return False
    try:
        if prompt:
            return bool(AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": True}))
        return bool(AXIsProcessTrusted())
    except Exception:
        return False


def ax_get(el: Any, attr: str) -> Any:
    if el is None:
        return None
    try:
        err, val = AXUIElementCopyAttributeValue(el, attr, None)
        if err == 0:
            return val
    except Exception:
        pass
    return None


def ax_bounds(el: Any) -> Bounds | None:
    pos_val = ax_get(el, kAXPositionAttribute)
    size_val = ax_get(el, kAXSizeAttribute)
    if pos_val is None or size_val is None:
        return None
    try:
        ok_p, pt = AXValueGetValue(pos_val, kAXValueCGPointType, None)
        ok_s, sz = AXValueGetValue(size_val, kAXValueCGSizeType, None)
        if ok_p and ok_s:
            return Bounds(float(pt.x), float(pt.y), float(sz.width), float(sz.height))
    except Exception:
        pass
    return None


def app_matches(ns_app: Any, query: str) -> bool:
    q = query.strip()
    if not q:
        return False
    loc = str(ns_app.localizedName() or "")
    bundle = str(ns_app.bundleIdentifier() or "")
    exe_url = ns_app.executableURL()
    exe_name = str(exe_url.lastPathComponent() or "") if exe_url else ""
    tail = bundle.rsplit(".", 1)[-1] if bundle else ""
    qc = q.casefold()
    return (
        loc.casefold() == qc
        or bundle.casefold() == qc
        or tail.casefold() == qc
        or exe_name.casefold() == qc
        or qc in loc.casefold()
    )


def _pump_runloop() -> None:
    """Tick CFRunLoop briefly so NSWorkspace updates runningApplications/frontmostApplication in headless daemons."""
    try:
        CoreFoundation.CFRunLoopRunInMode(CoreFoundation.kCFRunLoopDefaultMode, 0.005, False)
    except Exception:
        pass


class _FallbackRunningApp:
    """Lightweight `NSRunningApplication`-compatible adapter backed directly by WindowServer / POSIX PID!

    In a headless `uvicorn` daemon without a Cocoa `NSApplication` runloop, `NSWorkspace` /
    `NSRunningApplication.runningApplicationWithProcessIdentifier_()` can return `None` for newly
    spawned GUI processes even though `CGWindowListCopyWindowInfo` and `AXUIElementCreateApplication(pid)`
    see them immediately!
    """

    def __init__(self, pid: int, name: str, has_gui_window: bool = True):
        self._pid = int(pid)
        self._name = name
        self._regular = has_gui_window

    def processIdentifier(self) -> int:
        return self._pid

    def localizedName(self) -> str:
        return self._name

    def bundleIdentifier(self) -> str:
        return ""

    def executableURL(self) -> None:
        return None

    def activationPolicy(self) -> int:
        return 0 if self._regular else 1

    def isTerminated(self) -> bool:
        try:
            os.kill(self._pid, 0)
            return False
        except OSError:
            return True

    def isActive(self) -> bool:
        try:
            sys_el = AXUIElementCreateSystemWide()
            foc = ax_get(sys_el, "AXFocusedApplication")
            if foc is not None:
                err, fpid = AXUIElementGetPid(foc, None)
                if err == 0 and int(fpid) == self._pid:
                    return True
        except Exception:
            pass
        return False

    def activateWithOptions_(self, _opts: int = 0) -> bool:
        try:
            app_el = AXUIElementCreateApplication(self._pid)
            return AXUIElementSetAttributeValue(app_el, "AXFrontmost", True) == 0
        except Exception:
            return False


def _live_frontmost_app() -> Any:
    """Read live frontmost app via `AXFocusedApplication` (never stale in background daemons)."""
    _pump_runloop()
    ws = AppKit.NSWorkspace.sharedWorkspace()
    try:
        sys_el = AXUIElementCreateSystemWide()
        foc_app = ax_get(sys_el, "AXFocusedApplication")
        if foc_app is not None:
            err, pid = AXUIElementGetPid(foc_app, None)
            if err == 0 and pid:
                ip = int(pid)
                ns_app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(ip)
                if ns_app is not None:
                    return ns_app
                title = str(ax_get(foc_app, kAXTitleAttribute) or f"PID-{ip}")
                return _FallbackRunningApp(ip, title, has_gui_window=True)
    except Exception:
        pass
    return ws.frontmostApplication()


def _live_running_ns_apps() -> list[Any]:
    """Return fresh app handles, merging live WindowServer PIDs with `_FallbackRunningApp` so new apps are NEVER missed!"""
    _pump_runloop()
    ws = AppKit.NSWorkspace.sharedWorkspace()
    by_pid: dict[int, Any] = {}
    for a in ws.runningApplications() or []:
        try:
            if a is not None and not bool(a.isTerminated()):
                by_pid[int(a.processIdentifier())] = a
        except Exception:
            continue

    try:
        win_list = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
        for w in win_list:
            wpid = int(w.get("kCGWindowOwnerPID", 0))
            owner = str(w.get("kCGWindowOwnerName") or "").strip()
            layer = int(w.get("kCGWindowLayer", 0))
            if wpid > 0 and wpid not in by_pid:
                ns_a = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(wpid)
                if ns_a is not None and not bool(ns_a.isTerminated()):
                    by_pid[wpid] = ns_a
                elif owner:
                    by_pid[wpid] = _FallbackRunningApp(wpid, owner, has_gui_window=(layer == 0))
    except Exception:
        pass
    return list(by_pid.values())


def find_running_app(name: str = "") -> tuple[Any, int, list[dict[str, Any]]]:
    all_apps = _live_running_ns_apps()
    running = []
    exact_match = None
    fuzzy_match = None
    qc = name.strip().casefold() if name else ""

    # Track PIDs that currently own a real layer-0 WindowServer window so we always prefer the GUI process
    # over any wrapper/launcher process sharing a similar name!
    gui_win_pids: set[int] = set()
    try:
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []:
            if int(w.get("kCGWindowLayer", 0)) == 0:
                b = w.get("kCGWindowBounds") or {}
                if float(b.get("Width", 0)) >= 60 and float(b.get("Height", 0)) >= 40:
                    gui_win_pids.add(int(w.get("kCGWindowOwnerPID", 0)))
    except Exception:
        pass

    def _app_rank(cand: Any) -> tuple[int, int]:
        cpid = int(cand.processIdentifier())
        cpol = int(cand.activationPolicy())
        return (1 if cpid in gui_win_pids else 0, 1 if cpol == 0 else 0)

    for a in all_apps:
        loc = str(a.localizedName() or "")
        bundle = str(a.bundleIdentifier() or "")
        exe_url = a.executableURL()
        exe_name = str(exe_url.lastPathComponent() or "") if exe_url else ""
        pid = int(a.processIdentifier())
        policy = int(a.activationPolicy())  # 0 = regular GUI app, 1 = accessory
        if (loc or exe_name) and policy in (0, 1):
            running.append({"name": loc or exe_name, "bundle_id": bundle, "pid": pid, "regular": policy == 0})
        if qc:
            tail = bundle.rsplit(".", 1)[-1].casefold() if bundle else ""
            if qc in (loc.casefold(), bundle.casefold(), tail, exe_name.casefold()):
                if exact_match is None or _app_rank(a) > _app_rank(exact_match):
                    exact_match = a
            elif (loc and qc in loc.casefold()) or (exe_name and qc in exe_name.casefold()):
                if fuzzy_match is None or _app_rank(a) > _app_rank(fuzzy_match):
                    fuzzy_match = a

    # Fallback for brand-new windowless GUI apps launched milliseconds ago: query `pgrep -if` -> PID lookup!
    if qc and exact_match is None and fuzzy_match is None:
        try:
            proc = subprocess.run(["pgrep", "-if", name.strip()], capture_output=True, text=True, timeout=1.5)
            for ln in proc.stdout.splitlines():
                if ln.strip().isdigit():
                    cand_pid = int(ln.strip())
                    if cand_pid == os.getpid():
                        continue
                    ns_cand = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(cand_pid)
                    if ns_cand is not None and not bool(ns_cand.isTerminated()) and app_matches(ns_cand, name):
                        exact_match = ns_cand
                        break
                    ps_proc = subprocess.run(["ps", "-p", str(cand_pid), "-o", "comm="], capture_output=True, text=True, timeout=1.0)
                    comm_base = os.path.basename(ps_proc.stdout.strip())
                    if comm_base and (qc == comm_base.casefold() or qc in comm_base.casefold()):
                        exact_match = _FallbackRunningApp(cand_pid, comm_base, has_gui_window=(cand_pid in gui_win_pids))
                        break
        except Exception:
            pass

    if name:
        chosen = exact_match or fuzzy_match
        if chosen is not None:
            return chosen, int(chosen.processIdentifier()), running
        return None, 0, running
    front = _live_frontmost_app()
    if front is not None:
        return front, int(front.processIdentifier()), running
    return None, 0, running


def front_matches(app_name: str) -> tuple[bool, str]:
    front = _live_frontmost_app()
    if front is None:
        return False, "无前台应用"
    front_name = str(front.localizedName() or "")
    if not app_name:
        return True, front_name
    return app_matches(front, app_name), front_name


class AxHand:
    """Pure-Python + PyObjC macOS Accessibility Hand."""

    name = "ax"

    def __init__(self, store: SnapshotStore):
        self.store = store

    def available(self) -> tuple[bool, str]:
        if not IS_MAC:
            return False, "当前系统不是 macOS"
        if not PYOBJC_AVAILABLE:
            return False, f"缺少 PyObjC: {PYOBJC_ERR}"
        if not check_ax_trusted(prompt=False):
            return False, "当前宿主进程尚未获得 macOS「辅助功能」权限（运行 ihand permissions --open 授权守护进程即可全局生效）"
        return True, "PyObjC Accessibility 就绪"

    def list_apps(self, query: str = "", include_background: bool = False) -> list[dict[str, Any]]:
        if not PYOBJC_AVAILABLE:
            return []
        _, _, running = find_running_app()
        front = _live_frontmost_app()
        front_pid = int(front.processIdentifier()) if front is not None else -1
        q_low = query.strip().casefold()
        out = []
        for item in sorted(running, key=lambda x: (not x["regular"], x["name"].casefold())):
            if not include_background and not q_low and not item["regular"]:
                continue
            if q_low and q_low not in item["name"].casefold() and q_low not in item["bundle_id"].casefold():
                continue
            item["frontmost"] = item["pid"] == front_pid
            out.append(item)
        return out

    def _find_open_panel_service_windows(self) -> list[tuple[Any, str, int]]:
        """Detect LIVE macOS out-of-process file open/save dialogs (`com.apple.appkit.xpc.openAndSavePanelService`).

        In macOS ViewBridge, XPC backing windows always report `kCGWindowIsOnscreen=False` (composited into the host window),
        AND dormant XPC daemons keep empty `500x500` shells or stale `'Go to Folder'` popovers (`Close` only).
        Therefore we verify each XPC window genuinely contains active `Open`/`Save`/`Choose` + `Cancel` `AXButton`s!
        """
        if not PYOBJC_AVAILABLE:
            return []

        confirm_words = {"open", "choose", "save", "upload", "打开", "选取", "存储", "保存", "上传"}
        cancel_words = {"cancel", "取消"}

        def _is_live_file_browser_win(w_el: Any) -> bool:
            has_ok = False
            has_cancel = False
            stack = [(w_el, 0)]
            visited = 0
            while stack and visited < 140:
                cur, d = stack.pop()
                visited += 1
                cr = str(ax_get(cur, kAXRoleAttribute) or "")
                if cr in ("AXOutline", "AXTable", "AXBrowser"):
                    continue
                if cr == "AXButton":
                    bt = str(ax_get(cur, kAXTitleAttribute) or ax_get(cur, kAXDescriptionAttribute) or "").strip().casefold()
                    bid = str(ax_get(cur, kAXIdentifierAttribute) or "").strip().casefold()
                    if bt in confirm_words or bid == "okbutton":
                        has_ok = True
                    elif bt in cancel_words or bid == "cancelbutton":
                        has_cancel = True
                    if has_ok and has_cancel:
                        return True
                if d < 6:
                    for sh in list(ax_get(cur, kAXSheetsAttribute) or []):
                        stack.append((sh, d + 1))
                    for ch in list(ax_get(cur, kAXChildrenAttribute) or []):
                        stack.append((ch, d + 1))
            return False

        found: list[tuple[Any, str, int]] = []
        try:
            proc = subprocess.run(["pgrep", "-if", "openAndSavePanelService"], capture_output=True, text=True, timeout=1.2)
            cand_pids = [int(ln.strip()) for ln in proc.stdout.splitlines() if ln.strip().isdigit()]
            for pid in cand_pids:
                try:
                    svc_el = AXUIElementCreateApplication(pid)
                    AXUIElementSetMessagingTimeout(svc_el, 0.35)
                    wins = list(ax_get(svc_el, kAXWindowsAttribute) or [])
                    if not wins:
                        continue
                    live_panel_wins = [w for w in wins if not bool(ax_get(w, "AXMinimized")) and _is_live_file_browser_win(w)]
                    if live_panel_wins:
                        # Include both the main file browser window (first!) and any attached Go-To-Folder child window of THIS same active XPC PID
                        for w in live_panel_wins:
                            wt = str(ax_get(w, kAXTitleAttribute) or "文件选择框")
                            found.append((w, wt, pid))
                        for w in wins:
                            if w not in live_panel_wins and not bool(ax_get(w, "AXMinimized")):
                                wt = str(ax_get(w, kAXTitleAttribute) or "文件选择框")
                                found.append((w, wt, pid))
                except Exception:
                    continue
        except Exception:
            pass
        return found

    def _detect_in_process_file_panels(self, app_el: Any) -> list[tuple[Any, str]]:
        """Detect in-process AppKit `NSOpenPanel` / `NSSavePanel` whether presented as a window, modal dialog, or child `AXSheet`!"""
        panels: list[tuple[Any, str]] = []
        seen_ids: set[int] = set()

        def _looks_like_file_panel(el: Any, depth: int = 0) -> bool:
            ident = str(ax_get(el, kAXIdentifierAttribute) or "").casefold()
            if ident in ("open-panel", "save-panel") or "openpanel" in ident or "savepanel" in ident:
                return True
            wtitle = str(ax_get(el, kAXTitleAttribute) or "").strip().casefold()
            sub = str(ax_get(el, kAXSubroleAttribute) or "")
            modal = bool(ax_get(el, "AXModal"))
            role = str(ax_get(el, kAXRoleAttribute) or "")
            if role == "AXSheet":
                return True
            # Scan top-level controls inside candidate dialog/panel for Open/Save + Cancel buttons or file browser split/outline
            has_confirm = False
            has_cancel = False
            has_browser_view = False
            stack = [(el, 0)]
            visited = 0
            confirm_words = {"open", "choose", "save", "upload", "打开", "选取", "存储", "保存", "上传"}
            cancel_words = {"cancel", "取消"}
            while stack and visited < 90:
                cur, d = stack.pop()
                visited += 1
                cr = str(ax_get(cur, kAXRoleAttribute) or "")
                cid = str(ax_get(cur, kAXIdentifierAttribute) or "").casefold()
                if cid in ("open-panel", "save-panel", "okbutton", "cancelbutton") or " finder" in cid or "sidebar" in cid:
                    if cid == "okbutton":
                        has_confirm = True
                    elif cid == "cancelbutton":
                        has_cancel = True
                    else:
                        has_browser_view = True
                if cr in ("AXBrowser", "AXSplitGroup", "AXOutline"):
                    has_browser_view = True
                elif cr == "AXButton":
                    bt = str(ax_get(cur, kAXTitleAttribute) or ax_get(cur, kAXDescriptionAttribute) or "").strip().casefold()
                    if bt in confirm_words:
                        has_confirm = True
                    elif bt in cancel_words:
                        has_cancel = True
                if d < 5:
                    for ch in list(ax_get(cur, kAXChildrenAttribute) or []):
                        stack.append((ch, d + 1))

            if has_confirm and has_cancel and (has_browser_view or modal or sub in ("AXDialog", "AXSystemDialog", "AXFloatingWindow") or wtitle in confirm_words):
                return True
            return False

        cand_windows: list[Any] = []
        for attr in (kAXFocusedWindowAttribute, kAXMainWindowAttribute):
            fw = ax_get(app_el, attr)
            if fw is not None:
                cand_windows.append(fw)
        cand_windows.extend(list(ax_get(app_el, kAXWindowsAttribute) or []))

        for w in cand_windows:
            if id(w) in seen_ids:
                continue
            seen_ids.add(id(w))
            wt = str(ax_get(w, kAXTitleAttribute) or "文件选择框")
            # 1. Explicit `kAXSheetsAttribute`
            for sh in list(ax_get(w, kAXSheetsAttribute) or []):
                panels.append((sh, wt))
            # 2. Direct child `AXSheet` in `kAXChildrenAttribute` (common in macOS Sonoma/Sequoia/26 AppKit sheets!)
            for ch in list(ax_get(w, kAXChildrenAttribute) or []):
                if str(ax_get(ch, kAXRoleAttribute) or "") == "AXSheet":
                    panels.append((ch, wt))
            # 3. Standalone modal `NSOpenPanel` / `NSSavePanel` window
            if _looks_like_file_panel(w):
                panels.append((w, wt))
        return panels

    def snapshot(
        self,
        app_name: str = "",
        *,
        window_title: str = "",
        surface: str = "window",
        skeleton: bool = False,
        root_ref: str = "",
        interactive_only: bool = False,
        include_bounds: bool = False,
        smart_prune: bool = True,
        max_elements: int = 350,
    ) -> HandResult:
        t0 = time.monotonic()
        ok, why = self.available()
        if not ok:
            return HandResult(
                ok=False,
                hand=self.name,
                code="PERMISSION_DENIED",
                message=why,
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        roots: list[tuple[Any, str, str]] = []  # (ax_el, window_title, surface_tag)
        surfaces_detected: list[str] = []
        notes: list[str] = []

        if root_ref:
            prev_rec, prev_node, err_code = self.store.resolve_ref(root_ref)
            if err_code or prev_node is None or prev_rec is None:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code=err_code or "STALE_REF",
                    message=f"无法下钻 {root_ref}：快照已过期或引用不存在，请重新 snapshot",
                )
            if prev_node.live_handle is None:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="STALE_REF",
                    message=f"引用 {root_ref} 无 live AX 句柄，请重新 snapshot",
                )
            loc_name = prev_rec.app_name
            bundle_id = prev_rec.bundle_id
            pid = prev_rec.pid
            roots.append((prev_node.live_handle, prev_node.window, prev_node.surface))
            notes.append(f"已从 {root_ref} ({prev_node.role} {prev_node.name!r}) 下钻展开子树")
        else:
            ns_app, pid, running = find_running_app(app_name)
            if ns_app is None:
                sample = ", ".join(a["name"] for a in running[:15])
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="APP_NOT_FOUND",
                    message=f"找不到正在运行的应用「{app_name or '前台应用'}」。当前运行中：{sample}",
                )
            loc_name = str(ns_app.localizedName() or "")
            bundle_id = str(ns_app.bundleIdentifier() or "")
            app_el = AXUIElementCreateApplication(pid)
            app_prof = match_app_profile(loc_name, bundle_id)
            if app_prof is not None:
                notes.extend(app_prof.tips)
            # Wake up full AXWebArea / Electron / WebKit DOM accessibility tree when inspecting browsers & webviews
            if (app_prof and app_prof.wake_enhanced_ax) or any(
                b in bundle_id.casefold() or b in loc_name.casefold()
                for b in ("safari", "chrome", "brave", "arc", "edge", "webkit", "electron", "lark", "obsidian", "dingtalk", "code")
            ):
                try:
                    AXUIElementSetAttributeValue(app_el, "AXEnhancedUserInterface", True)
                    AXUIElementSetAttributeValue(app_el, "AXManualAccessibility", True)
                except Exception:
                    pass

            windows = list(ax_get(app_el, kAXWindowsAttribute) or [])
            if not windows and int(ns_app.activationPolicy()) == 0:
                # Newly-launched GUI apps may still be registering their first AXWindow with WindowServer; retry once after 60ms
                time.sleep(0.06)
                _pump_runloop()
                windows = list(ax_get(app_el, kAXWindowsAttribute) or [])
                if not windows:
                    fw = ax_get(app_el, kAXFocusedWindowAttribute) or ax_get(app_el, kAXMainWindowAttribute)
                    if fw is not None:
                        windows = [fw]

            if window_title and len(windows) > 1:
                wt_q = window_title.strip().casefold()
                filtered_w = [w for w in windows if wt_q in str(ax_get(w, kAXTitleAttribute) or "").casefold()]
                if filtered_w:
                    windows = filtered_w
                    notes.append(f"已按锁定窗口标题过滤：{window_title!r}（忽略同应用其它无关窗口）")
            if windows and "window" not in surfaces_detected:
                surfaces_detected.append("window")
            menubar = ax_get(app_el, kAXMenuBarAttribute)
            if menubar is not None:
                surfaces_detected.append("menubar")

            # Check both out-of-process Open/Save Panel Service AND in-process AppKit NSOpenPanel/NSSavePanel!
            ext_panels = self._find_open_panel_service_windows()
            inproc_panels = self._detect_in_process_file_panels(app_el)
            if ext_panels or inproc_panels:
                if "file_dialog" not in surfaces_detected:
                    surfaces_detected.append("file_dialog")
                notes.append("检测到系统原生文件选择框已打开：可直接调用 hands_pick_file(file_path='/绝对路径') 一键穿透上传/保存！")

            # Detect sheets / alerts / dialogs across windows (use `==` CFEqual comparison, not Python `id()`)
            sheet_els: list[tuple[Any, str]] = []
            dialog_els: list[tuple[Any, str, str]] = []
            for p_el, p_wt in inproc_panels:
                if str(ax_get(p_el, kAXRoleAttribute) or "") == "AXSheet":
                    if "sheet" not in surfaces_detected:
                        surfaces_detected.append("sheet")
                    if not any(s[0] == p_el for s in sheet_els):
                        sheet_els.append((p_el, p_wt))
                else:
                    if "sheet" not in surfaces_detected:
                        surfaces_detected.append("sheet")
                    if not any(d[0] == p_el for d in dialog_els):
                        dialog_els.append((p_el, p_wt, "sheet"))
            for w in windows:
                w_title = str(ax_get(w, kAXTitleAttribute) or "")
                subrole = str(ax_get(w, kAXSubroleAttribute) or "")
                role = str(ax_get(w, kAXRoleAttribute) or "")
                if subrole in ("AXDialog", "AXSystemDialog") or role in ("AXSheet", "AXPopover"):
                    tag = "alert" if "Dialog" in subrole else "sheet"
                    if tag not in surfaces_detected:
                        surfaces_detected.append(tag)
                    if not any(d[0] == w for d in dialog_els):
                        dialog_els.append((w, w_title, tag))
                for sh in ax_get(w, kAXSheetsAttribute) or []:
                    if "sheet" not in surfaces_detected:
                        surfaces_detected.append("sheet")
                    if not any(s[0] == sh for s in sheet_els):
                        sheet_els.append((sh, w_title))
                for ch in ax_get(w, kAXChildrenAttribute) or []:
                    if str(ax_get(ch, kAXRoleAttribute) or "") == "AXSheet":
                        if "sheet" not in surfaces_detected:
                            surfaces_detected.append("sheet")
                        if not any(s[0] == ch for s in sheet_els):
                            sheet_els.append((ch, w_title))

            def _is_goto_popover_win(w_el: Any) -> bool:
                for ch in list(ax_get(w_el, kAXChildrenAttribute) or []):
                    if str(ax_get(ch, kAXRoleAttribute) or "") == "AXButton":
                        bt = str(ax_get(ch, kAXTitleAttribute) or ax_get(ch, kAXDescriptionAttribute) or "").strip().casefold()
                        if bt in ("close", "关闭"):
                            return True
                return False

            if surface == "menubar":
                if menubar is None:
                    return HandResult(
                        ok=False,
                        hand=self.name,
                        code="NO_MENUBAR",
                        message=f"应用「{loc_name}」没有可访问的菜单栏",
                    )
                roots.append((menubar, "MenuBar", "menubar"))
            elif surface in ("sheet", "alert"):
                for pw, pwt, _ in ext_panels:
                    if not inproc_panels or _is_goto_popover_win(pw):
                        roots.append((pw, pwt, "sheet"))
                for sh, wt in sheet_els:
                    roots.append((sh, wt, "sheet"))
                for dlg, wt, tag in dialog_els:
                    roots.append((dlg, wt, tag))
                if not roots:
                    return HandResult(
                        ok=False,
                        hand=self.name,
                        code="NO_SURFACE",
                        message=f"应用「{loc_name}」当前没有打开的弹窗/Sheet/文件框",
                    )
            elif surface == "focused":
                foc = ax_get(app_el, kAXFocusedUIElementAttribute) or ax_get(app_el, kAXFocusedWindowAttribute)
                if foc is not None:
                    roots.append((foc, str(ax_get(foc, kAXTitleAttribute) or ""), "focused"))
            else:
                # Prioritize open sheets/dialogs/file-panels first so file open/save dialogs are never buried!
                for pw, pwt, _ in ext_panels:
                    if not inproc_panels or _is_goto_popover_win(pw):
                        roots.append((pw, pwt, "sheet"))
                for sh, wt in sheet_els:
                    roots.append((sh, wt, "sheet"))
                for dlg, wt, tag in dialog_els:
                    roots.append((dlg, wt, tag))
                for w in windows:
                    if not any(d[0] == w for d in dialog_els):
                        roots.append((w, str(ax_get(w, kAXTitleAttribute) or ""), "window"))

            if not roots:
                notes.append(f"应用「{loc_name}」当前无打开窗口（可能最小化或仅在菜单栏）；可尝试 surface='menubar' 或先 open_app 激活")

        snap_id = self.store.new_id()
        elements: list[ElementNode] = []
        max_depth = 5 if skeleton else 32
        scanned = 0
        truncated = False
        in_walk_pruned_rows = 0
        enable_online_prune = bool(smart_prune and not root_ref and not skeleton and surface != "menubar")

        def walk(el: Any, depth: int, win_title: str, surf_tag: str, path: tuple[int, ...]) -> None:
            nonlocal scanned, truncated, in_walk_pruned_rows
            if len(elements) >= max_elements:
                truncated = True
                return
            children = list(ax_get(el, kAXChildrenAttribute) or [])
            if not children:
                return

            # Online In-Walk Sibling Row Pruning: prevents 234-row Cocoa/Catalyst tables (`AXTable`/`AXOutline`)
            # (where `children` = `[AXRow_0..AXRow_N, AXColumn_0]`) from exhausting `max_elements` before reaching the editor!
            iter_indices: list[int] | range = range(len(children))
            parent_role = str(ax_get(el, kAXRoleAttribute) or "")
            if enable_online_prune and (parent_role in ("AXTable", "AXOutline", "AXList") or len(children) > 9):
                r_first = str(ax_get(children[0], kAXRoleAttribute) or "")
                if parent_role in ("AXTable", "AXOutline", "AXList") or r_first in ("AXRow", "AXOutlineRow"):
                    row_idxs: list[int] = []
                    other_idxs: list[int] = []
                    for ci, c_el in enumerate(children):
                        cr = str(ax_get(c_el, kAXRoleAttribute) or "")
                        if cr in ("AXRow", "AXOutlineRow"):
                            row_idxs.append(ci)
                        elif cr == "AXColumn":
                            # Cocoa AXColumn duplicates all table cells already present under AXRows; skip redundant subtree!
                            continue
                        else:
                            other_idxs.append(ci)
                    if len(row_idxs) > 9:
                        kept_rows = set(row_idxs[:5]) | set(row_idxs[-2:])
                        for ri in row_idxs[5:-2]:
                            if bool(ax_get(children[ri], "AXSelected")) or bool(ax_get(children[ri], kAXFocusedAttribute)):
                                kept_rows.add(ri)
                        in_walk_pruned_rows += len(row_idxs) - len(kept_rows)
                        iter_indices = sorted(kept_rows | set(other_idxs))
                    elif row_idxs:
                        iter_indices = sorted(set(row_idxs) | set(other_idxs))

            for idx in iter_indices:
                ch = children[idx]
                if len(elements) >= max_elements:
                    truncated = True
                    return
                scanned += 1
                role = str(ax_get(ch, kAXRoleAttribute) or "")
                sub_children = list(ax_get(ch, kAXChildrenAttribute) or [])
                is_actionable = role in ACTIONABLE_ROLES
                if interactive_only and role == "AXStaticText":
                    is_actionable = False
                is_skeleton_cut = skeleton and depth >= max_depth and role in CONTAINER_ROLES and len(sub_children) > 0

                if is_actionable or is_skeleton_cut:
                    title = ax_get(ch, kAXTitleAttribute)
                    desc = ax_get(ch, kAXDescriptionAttribute)
                    name_str = str(title or desc or "").strip()
                    desc_str = str(desc or "").strip()
                    if not name_str and role in ("AXTextField", "AXComboBox"):
                        ph = str(ax_get(ch, "AXPlaceholderValue") or "").strip()
                        subr = str(ax_get(ch, kAXSubroleAttribute) or "")
                        if ph:
                            name_str = ph
                        elif subr == "AXSearchField":
                            name_str = "搜索"
                    raw_val = ax_get(ch, kAXValueAttribute)
                    checked: bool | None = None
                    val_str = ""
                    if role in ("AXCheckBox", "AXRadioButton", "AXMenuItem") and isinstance(raw_val, (int, bool)):
                        if role in ("AXCheckBox", "AXRadioButton"):
                            checked = bool(int(raw_val) == 1)
                    elif raw_val is not None and role != "AXSecureTextField":
                        val_str = str(raw_val)
                    enabled = ax_get(ch, kAXEnabledAttribute)
                    focused = ax_get(ch, kAXFocusedAttribute)
                    if role in ("AXRow", "AXOutlineRow") and not focused and bool(ax_get(ch, "AXSelected")):
                        focused = True
                    b = ax_bounds(ch) if include_bounds else None
                    el_idx = len(elements)
                    node = ElementNode(
                        ref=f"@{snap_id}:e{el_idx}",
                        index=el_idx,
                        hand=self.name,
                        role=role,
                        name=name_str,
                        description=desc_str,
                        value=val_str,
                        enabled=True if enabled is None else bool(enabled),
                        focused=bool(focused) if focused is not None else False,
                        checked=checked,
                        window=win_title,
                        surface=surf_tag,
                        children_count=len(sub_children) if is_skeleton_cut else 0,
                        bounds=b,
                        path=(*path, idx),
                        live_handle=ch,
                    )
                    elements.append(node)

                if depth < max_depth and not is_skeleton_cut:
                    walk(ch, depth + 1, win_title, surf_tag, (*path, idx))

        for r_idx, (root_el, w_title, s_tag) in enumerate(roots):
            walk(root_el, 0, w_title, s_tag, (r_idx,))

        pruned_count = in_walk_pruned_rows
        if in_walk_pruned_rows > 0:
            notes.append(
                f"已在线智能折叠长列表中间 {in_walk_pruned_rows} 行（保留前 5 行、当前选中行与末 2 行），"
                "确保右侧主编辑区完整呈现；如需展开全部行请传 smart_prune=false 或 root_ref。"
            )
        if enable_online_prune:
            elements, post_pruned, prune_notes = smart_prune_elements(elements, snap_id)
            pruned_count += post_pruned
            notes.extend(prune_notes)

        if truncated:
            notes.append(
                f"元素已达单次上限 {max_elements}（已扫描 {scanned} 个节点）。"
                "可用 skeleton=True 先看骨架 + root_ref 下钻，或调大 max_elements，不要盲目降级为截图点击。"
            )
        if not elements and roots:
            notes.append("窗口存在但未读到标准 AX 控件（可能是自绘 Canvas / 游戏 / 未展开的懒加载视图），可尝试 target='vision', som=True 走 Apple Vision + SoM 视觉兜底。")

        rec = SnapshotRecord(
            snapshot_id=snap_id,
            created_at=time.monotonic(),
            hand=self.name,
            app_name=loc_name,
            bundle_id=bundle_id,
            pid=pid,
            title=roots[0][1] if roots else "",
            surface=surface,
            skeleton=skeleton,
            smart_pruned_count=pruned_count,
            truncated=truncated,
            total_scanned=scanned,
            elements=elements,
            surfaces_detected=surfaces_detected,
            notes=notes,
        )
        self.store.put(rec)
        return HandResult(
            ok=len(elements) > 0 or len(roots) == 0,
            hand=self.name,
            code="OK" if elements else "EMPTY_AX_TREE",
            message=f"AX 快照成功：{loc_name} 共 {len(elements)} 个元素 (snapshot={snap_id})",
            snapshot=rec.to_public_dict(compact=True),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _resolve_target_element(self, req: ActionRequest) -> tuple[Any, ElementNode | None, int, str, HandResult | None]:
        """Resolve either `@s...:e...` ref (with live freshness check) or `--name` + `--role`."""
        if req.ref:
            rec, node, err_code = self.store.resolve_ref(req.ref)
            if err_code or rec is None or node is None:
                return None, None, 0, "", HandResult(
                    ok=False,
                    hand=self.name,
                    code=err_code or "STALE_REF",
                    message=f"引用 {req.ref} 无效或已过期（{err_code}），请重新 snapshot 后使用新 ref",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, err_code),
                )
            if node.hand != self.name or node.live_handle is None:
                return None, None, 0, "", HandResult(
                    ok=False,
                    hand=self.name,
                    code="WRONG_HAND_REF",
                    message=f"引用 {req.ref} 来自 {node.hand}，不能交给 AX 手执行",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )
            el = node.live_handle
            live_role = str(ax_get(el, kAXRoleAttribute) or "")
            if not live_role or live_role != node.role:
                return None, None, 0, "", HandResult(
                    ok=False,
                    hand=self.name,
                    code="STALE_REF",
                    message=f"引用 {req.ref} 对应控件已变化或销毁（原 {node.role} -> 现 {live_role or '不存在'}），请重拍快照",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "live_role_mismatch"),
                )
            live_title = str(ax_get(el, kAXTitleAttribute) or ax_get(el, kAXDescriptionAttribute) or "").strip()
            if node.name and live_title and live_title != node.name:
                return None, None, 0, "", HandResult(
                    ok=False,
                    hand=self.name,
                    code="STALE_REF",
                    message=f"引用 {req.ref} 的名称已从 {node.name!r} 变为 {live_title!r}，为防误点已拦截，请重拍快照",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "live_name_changed"),
                )
            return el, node, rec.pid, rec.app_name, None

        # Name-based resolution: take a fresh large internal scan and check uniqueness
        if not req.name:
            return None, None, 0, "", HandResult(
                ok=False,
                hand=self.name,
                code="INVALID_ARGS",
                message="必须提供 ref（推荐，如 @s1a2b3c4:e5）或 name",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        snap_res = self.snapshot(req.app_name, max_elements=3000)
        if not snap_res.ok or snap_res.snapshot is None:
            return None, None, 0, "", snap_res
        rec = self.store.get(snap_res.snapshot["snapshot_id"])
        assert rec is not None
        matches = [
            e for e in rec.elements
            if req.name in (e.name or e.description)
            and (not req.role or e.role == req.role)
        ]
        if not matches:
            return None, None, rec.pid, rec.app_name, HandResult(
                ok=False,
                hand=self.name,
                code="ELEMENT_NOT_FOUND",
                message=f"在「{rec.app_name}」({len(rec.elements)} 个元素) 中找不到名字包含 {req.name!r} 的控件",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                snapshot=rec.to_public_dict(compact=True),
            )
        if len(matches) > 1:
            cands = "\n".join(m.format_compact_line() for m in matches[:12])
            return None, None, rec.pid, rec.app_name, HandResult(
                ok=False,
                hand=self.name,
                code="AMBIGUOUS_TARGET",
                message=f"名字 {req.name!r} 匹配到 {len(matches)} 个控件，请改用具体 ref 重试：\n{cands}",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "ambiguous_name"),
            )
        chosen = matches[0]
        return chosen.live_handle, chosen, rec.pid, rec.app_name, None

    def act(self, req: ActionRequest) -> HandResult:
        t0 = time.monotonic()
        if not IS_MAC or not PYOBJC_AVAILABLE:
            return HandResult(ok=False, hand=self.name, code="UNAVAILABLE", message=PYOBJC_ERR or "仅支持 macOS")

        # open_app (`open -a`) does not require macOS Accessibility TCC permission!
        if req.kind == ActionKind.OPEN_APP:
            return self._open_app(req, t0)

        # Validate pick_file path upfront before touching macOS Accessibility!
        if req.kind == ActionKind.PICK_FILE:
            from pathlib import Path as _P
            raw_fp = (req.file_path or req.text or "").strip()
            if not raw_fp:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="INVALID_ARGS",
                    message="pick_file 必须提供本地文件路径 file_path",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )
            if not _P(raw_fp).expanduser().resolve().exists():
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="FILE_NOT_FOUND",
                    message=f"要选择的文件不存在：{raw_fp}",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )

        # Allow dry_run previews even before TCC Accessibility permission is granted
        if req.dry_run and not req.ref:
            target_desc = " -> ".join(req.menu_path) if req.menu_path else (req.name or req.key or req.app_name)
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] AX {req.kind.value} -> {target_desc}",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "dry_run"),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        ok, why = self.available()
        if not ok:
            return HandResult(ok=False, hand=self.name, code="PERMISSION_DENIED", message=why)

        if req.kind == ActionKind.SELECT_MENU:
            return self._select_menu(req, t0)
        if req.kind == ActionKind.PRESS_KEY:
            return self._press_key(req, t0)
        if req.kind == ActionKind.PICK_FILE:
            return self._pick_file(req, t0)
        if req.kind == ActionKind.DRAG:
            return self._drag_between(req, t0)
        if req.kind == ActionKind.HOVER and not req.ref and not req.name and req.x is not None and req.y is not None:
            return self._micro_hover_coords((req.x, req.y), "坐标点", req, t0)

        el, node, pid, app_name, err_res = self._resolve_target_element(req)
        if err_res is not None or node is None:
            return err_res or HandResult(ok=False, hand=self.name, code="ELEMENT_NOT_FOUND", message="未定位到目标")

        if req.dry_run:
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] AX {req.kind.value} -> {node.format_compact_line()}",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "dry_run"),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        if req.kind == ActionKind.FOCUS:
            err = AXUIElementSetAttributeValue(el, kAXFocusedAttribute, True)
            return self._wrap_ax_err(err, f"聚焦 {node.role} {node.name!r}", t0)

        if req.kind in (ActionKind.PRESS, ActionKind.CHECK, ActionKind.UNCHECK):
            if req.kind in (ActionKind.CHECK, ActionKind.UNCHECK) and node.role in ("AXCheckBox", "AXRadioButton"):
                raw_v = ax_get(el, kAXValueAttribute)
                is_checked = bool(int(raw_v) == 1) if isinstance(raw_v, (int, bool)) else False
                want_checked = req.kind == ActionKind.CHECK
                if is_checked == want_checked:
                    return HandResult(
                        ok=True,
                        hand=self.name,
                        code="OK",
                        message=f"复选框 {node.name!r} 已经处于 {'选中' if want_checked else '未选中'} 状态，无需重复点击",
                        disposition=Disposition(DeliveryState.ALREADY_IN_STATE, RetryPolicy.SAFE),
                        timing_ms=int((time.monotonic() - t0) * 1000),
                    )
            err = AXUIElementPerformAction(el, kAXPressAction)
            res = self._wrap_ax_err(err, f"AXPress {node.role} {node.name!r}（零光标移动）", t0)
            if res.ok and req.kind in (ActionKind.CHECK, ActionKind.UNCHECK):
                raw_after = ax_get(el, kAXValueAttribute)
                want = 1 if req.kind == ActionKind.CHECK else 0
                if isinstance(raw_after, (int, bool)) and int(raw_after) == want:
                    res.disposition = Disposition(DeliveryState.DELIVERED_VERIFIED, RetryPolicy.INSPECT_FIRST)
            return res

        if req.kind == ActionKind.SET_VALUE:
            if node.role not in SET_ROLES:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="UNSUPPORTED_ROLE",
                    message=f"{node.role} 不支持直接 AXValue 设值；若需模拟输入请改用 type_text",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )
            AXUIElementSetAttributeValue(el, kAXFocusedAttribute, True)
            err = AXUIElementSetAttributeValue(el, kAXValueAttribute, req.text)
            if err == AX_CANNOT_COMPLETE:
                return self._wrap_ax_err(err, f"设置 {node.name!r} 值", t0)
            if err != 0:
                # Safe refusal: fallback to pasteboard type_text if target app is frontmost or allowed
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="AX_SET_REFUSED",
                    message=f"目标控件拒绝直接设值 (ax_err={err})，可改用 type_text 剪贴板方案",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, f"ax_err={err}"),
                    timing_ms=int((time.monotonic() - t0) * 1000),
                )
            if node.role == "AXSecureTextField":
                return HandResult(
                    ok=True,
                    hand=self.name,
                    code="OK",
                    message=f"已向密码框 {node.name!r} 写入值（密码框不可读回验证）",
                    disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST, "secure_field_no_readback"),
                    timing_ms=int((time.monotonic() - t0) * 1000),
                )
            readback = str(ax_get(el, kAXValueAttribute) or "")
            verified = readback == req.text or (req.text and req.text in readback)
            return HandResult(
                ok=verified,
                hand=self.name,
                code="OK" if verified else "VERIFY_MISMATCH",
                message=f"AX 设值 {node.name!r}：读回验证{'通过' if verified else '不一致'}",
                disposition=Disposition(
                    DeliveryState.DELIVERED_VERIFIED if verified else DeliveryState.UNCERTAIN,
                    RetryPolicy.INSPECT_FIRST,
                ),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        if req.kind == ActionKind.TYPE_TEXT:
            return self._paste_text(el, node, pid, app_name or req.app_name, req.text, t0)

        if req.kind == ActionKind.HOVER:
            b = node.bounds or ax_bounds(el)
            if b is None:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="NO_BOUNDS",
                    message=f"无法获取控件 {node.name!r} 的屏幕坐标以执行悬停",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )
            return self._micro_hover_coords(b.center, f"{node.role} {node.name!r}", req, t0)

        if req.kind == ActionKind.SCROLL:
            return self._scroll(node, req.direction, req.amount, t0)

        return HandResult(
            ok=False,
            hand=self.name,
            code="UNSUPPORTED_ACTION",
            message=f"AX 手暂不支持 {req.kind.value}",
            disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
        )

    def _micro_hover_coords(
        self, target_pt: tuple[float, float], label: str, req: ActionRequest, t0: float
    ) -> HandResult:
        """35-45ms micro-hover to trigger CSS :hover / mouseenter menus, then snap cursor right back!"""
        orig_pt = get_cursor_position()
        tx, ty = float(target_pt[0]), float(target_pt[1])
        # Ensure target app is active if specified so WebKit/Chromium dispatches mouseenter to its view
        if req.app_name:
            ns_app, _, _ = find_running_app(req.app_name)
            if ns_app is not None and not front_matches(req.app_name)[0]:
                bid = str(ns_app.bundleIdentifier() or "")
                if bid:
                    subprocess.run(["open", "-b", bid], capture_output=True, text=True, timeout=4)
                    time.sleep(0.08)

        mv1 = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (tx - 1.0, ty), Quartz.kCGMouseButtonLeft)
        mv2 = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (tx, ty), Quartz.kCGMouseButtonLeft)
        if mv1 is None or mv2 is None:
            return HandResult(ok=False, hand=self.name, code="HOVER_FAILED", message="无法创建鼠标悬停事件")
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, mv1)
        time.sleep(0.012)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, mv2)
        dwell_s = max(0.02, min(1.5, req.hold_ms / 1000.0))
        time.sleep(dwell_s)

        if req.snap_back:
            back = Quartz.CGEventCreateMouseEvent(
                None, Quartz.kCGEventMouseMoved, (float(orig_pt[0]), float(orig_pt[1])), Quartz.kCGMouseButtonLeft
            )
            if back is not None:
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, back)

        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=(
                f"已在 {label} @ ({tx:.0f}, {ty:.0f}) 完成 {int(dwell_s * 1000)}ms 瞬移悬停触发"
                + ("（物理光标已无感归位原处）" if req.snap_back else "（光标保留在目标上方）")
            ),
            disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _resolve_point(self, ref: str, x: float | None, y: float | None) -> tuple[tuple[float, float] | None, str]:
        if ref:
            rec, node, err = self.store.resolve_ref(ref)
            if err or node is None:
                return None, f"引用 {ref} 无效 ({err})"
            b = node.bounds or (ax_bounds(node.live_handle) if node.hand == "ax" else None)
            if b is None:
                return None, f"引用 {ref} 缺少屏幕坐标"
            return b.center, f"{ref} ({node.name!r})"
        if x is not None and y is not None:
            return (float(x), float(y)), f"({x:.0f}, {y:.0f})"
        return None, "缺少起点/终点 ref 或坐标"

    def _drag_between(self, req: ActionRequest, t0: float) -> HandResult:
        """Smooth Bezier drag-and-drop between two @refs or logical screen coordinates."""
        src_pt, src_desc = self._resolve_point(req.ref, req.x, req.y)
        if src_pt is None:
            return HandResult(ok=False, hand=self.name, code="INVALID_ARGS", message=f"拖拽起点错误：{src_desc}")
        dst_pt, dst_desc = self._resolve_point(req.to_ref, req.to_x, req.to_y)
        if dst_pt is None:
            return HandResult(ok=False, hand=self.name, code="INVALID_ARGS", message=f"拖拽终点错误：{dst_desc}")

        if req.dry_run:
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] 贝塞尔拖拽 {src_desc} {src_pt} -> {dst_desc} {dst_pt}",
            )
        if not req.headed:
            return HandResult(
                ok=False,
                hand=self.name,
                code="HEADED_REQUIRED",
                message="拖拽动作会移动真实鼠标光标，必须显式设置 headed=True",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        try:
            check_corner_failsafe()
            orig_pt = get_cursor_position()
            mv_start = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, src_pt, Quartz.kCGMouseButtonLeft)
            down = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, src_pt, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, mv_start)
            time.sleep(0.03)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
            time.sleep(0.05)

            for px, py in bezier_trajectory(src_pt, dst_pt, steps=18):
                check_corner_failsafe()
                drg = Quartz.CGEventCreateMouseEvent(
                    None, Quartz.kCGEventLeftMouseDragged, (float(px), float(py)), Quartz.kCGMouseButtonLeft
                )
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, drg)
                if req.profile != "instant":
                    time.sleep(0.012)

            up = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, dst_pt, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
            time.sleep(0.03)
            if req.snap_back:
                back = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, orig_pt, Quartz.kCGMouseButtonLeft)
                if back is not None:
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, back)
        except CornerFailsafeTriggered as exc:
            return HandResult(
                ok=False,
                hand=self.name,
                code="FAILSAFE_ABORTED",
                message=str(exc),
                needs_human="failsafe",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.NEVER),
            )
        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"已完成平滑拖拽：{src_desc} -> {dst_desc}",
            disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _pick_file(self, req: ActionRequest, t0: float) -> HandResult:
        """Penetrate macOS native Open/Save file dialog (AXSheet OR Open and Save Panel Service) by exact path!"""
        from pathlib import Path

        raw_path = (req.file_path or req.text or "").strip()
        if not raw_path:
            return HandResult(
                ok=False,
                hand=self.name,
                code="INVALID_ARGS",
                message="pick_file 必须提供本地文件路径 file_path",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        fpath = Path(raw_path).expanduser().resolve()
        if not fpath.exists():
            return HandResult(
                ok=False,
                hand=self.name,
                code="FILE_NOT_FOUND",
                message=f"要选择的文件不存在：{fpath}",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        if req.dry_run:
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] 原生文件选择框直投路径：{fpath}",
            )

        # 1. Resolve owning host app AND active file panel (out-of-process Open/Save Panel Service, in-process AXSheet,
        #    OR WindowServer layer-0 Open/Save panel window whose ViewBridge AX tree wakes on activation!)
        panel_root = None
        panel_pid = 0
        front_app = _live_frontmost_app()
        front_pid = int(front_app.processIdentifier()) if front_app is not None else 0

        ns_app, host_pid, _ = find_running_app(req.app_name)
        target_ns_app = ns_app

        # Only prefer `front_app` over `find_running_app` when `front_app` actually owns an active file panel!
        if front_app is not None and front_pid > 0 and (not req.app_name or app_matches(front_app, req.app_name)):
            if self._detect_in_process_file_panels(AXUIElementCreateApplication(front_pid)):
                target_ns_app = front_app
                host_pid = front_pid

        # Collect ONLY on-screen layer-0 GUI window owner PIDs (3-6 responsive apps; NEVER scan 180 background processes via AX IPC!)
        onscreen_pids: list[int] = []
        try:
            for cw in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
                if int(cw.get("kCGWindowLayer", 0)) == 0:
                    wp = int(cw.get("kCGWindowOwnerPID", 0))
                    if wp > 0 and wp not in onscreen_pids:
                        onscreen_pids.append(wp)
        except Exception:
            pass

        def _scan_ax_file_panels() -> tuple[Any, int, int]:
            nonlocal target_ns_app
            ext_p = self._find_open_panel_service_windows()
            if ext_p:
                pr, _, ppid = ext_p[0]
                hpid = host_pid
                if not hpid or not self._detect_in_process_file_panels(AXUIElementCreateApplication(hpid)):
                    for cpid in ([front_pid] if front_pid > 0 else []) + onscreen_pids[:8]:
                        if cpid <= 0:
                            continue
                        ra_c = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(cpid)
                        if req.app_name and (ra_c is None or not app_matches(ra_c, req.app_name)):
                            continue
                        if self._detect_in_process_file_panels(AXUIElementCreateApplication(cpid)):
                            if ra_c is not None:
                                target_ns_app = ra_c
                            hpid = cpid
                            break
                return pr, ppid, hpid

            check_pids: list[int] = []
            if host_pid > 0:
                check_pids.append(host_pid)
            if front_pid > 0 and front_pid not in check_pids:
                check_pids.append(front_pid)
            for opid in onscreen_pids[:8]:
                if opid not in check_pids:
                    check_pids.append(opid)
            for cpid in check_pids:
                ra_c = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(cpid)
                if req.app_name and cpid != host_pid and (ra_c is None or not app_matches(ra_c, req.app_name)):
                    continue
                inproc_c = self._detect_in_process_file_panels(AXUIElementCreateApplication(cpid))
                if inproc_c:
                    if ra_c is not None:
                        target_ns_app = ra_c
                    return inproc_c[0][0], cpid, cpid
            return None, 0, host_pid

        panel_root, panel_pid, host_pid = _scan_ax_file_panels()

        # Fallback for background unactivated apps on macOS 26: `CGWindowListCopyWindowInfo` sees the `'Open'`/`'Save'` sheet
        # immediately even before ViewBridge populates `openAndSavePanelService` AXWindows! Wake that exact window & rescan!
        saw_cg_panel_win = False
        if panel_root is None:
            panel_titles = {"open", "save", "choose", "upload", "打开", "存储", "保存", "选取", "上传"}
            try:
                cg_wins = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
                for cw in cg_wins:
                    if int(cw.get("kCGWindowLayer", 0)) != 0:
                        continue
                    wname = str(cw.get("kCGWindowName") or "").strip()
                    wowner = str(cw.get("kCGWindowOwnerName") or "").strip()
                    wpid = int(cw.get("kCGWindowOwnerPID", 0))
                    wb = cw.get("kCGWindowBounds") or {}
                    ww, wh = float(wb.get("Width", 0)), float(wb.get("Height", 0))
                    if wpid > 0 and ww >= 300 and wh >= 200 and wname.casefold() in panel_titles:
                        if req.app_name and req.app_name.strip().casefold() not in wowner.casefold():
                            ra_w = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(wpid)
                            if ra_w is None or not app_matches(ra_w, req.app_name):
                                continue
                        saw_cg_panel_win = True
                        # Wake ViewBridge on this exact dialog window via 20ms click + instant cursor snap-back!
                        orig_c = get_cursor_position()
                        wx = float(wb.get("X", 0)) + min(72.0, ww * 0.35)
                        wy = float(wb.get("Y", 0)) + 12.0
                        md = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (wx, wy), Quartz.kCGMouseButtonLeft)
                        mu = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (wx, wy), Quartz.kCGMouseButtonLeft)
                        Quartz.CGEventPost(Quartz.kCGHIDEventTap, md)
                        time.sleep(0.02)
                        Quartz.CGEventPost(Quartz.kCGHIDEventTap, mu)
                        time.sleep(0.06)
                        if orig_c is not None:
                            Quartz.CGWarpMouseCursorPosition(orig_c)
                        host_pid = wpid
                        time.sleep(0.14)
                        panel_root, panel_pid, host_pid = _scan_ax_file_panels()
                        if panel_root is not None:
                            break
            except Exception:
                pass

        if panel_root is None or not panel_pid:
            if saw_cg_panel_win and bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked")):
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="SCREEN_LOCKED",
                    needs_human="screen_locked",
                    message="检测到文件选择窗口存在，但当前 macOS 处于锁屏状态，系统暂停了 ViewBridge 弹窗交互；请解锁屏幕后重试",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "screen_locked"),
                )
            return HandResult(
                ok=False,
                hand=self.name,
                code="NO_FILE_DIALOG",
                message="未检测到已打开的 macOS 原生文件选择框（请先点击页面/应用中的『上传/选择文件』按钮触发弹窗后再调用）",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )

        def _is_pid_active(pid_chk: int) -> bool:
            if pid_chk <= 0:
                return False
            fa = _live_frontmost_app()
            if fa is not None and int(fa.processIdentifier()) == pid_chk:
                return True
            try:
                ra = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid_chk)
                if ra is not None and bool(ra.isActive()):
                    return True
            except Exception:
                pass
            return False

        # Activate `host_pid` ONLY if it is NOT already frontmost!
        # NEVER call `open -a Python.app` (which launches/activates the wrong Python PID when PyObjC scripts run)!
        if host_pid and not _is_pid_active(host_pid):
            host_bundle_path = ""
            try:
                live_ra = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(int(host_pid))
                if live_ra is not None:
                    live_ra.activateWithOptions_(int(AppKit.NSApplicationActivateIgnoringOtherApps))
                    if live_ra.bundleURL() is not None:
                        host_bundle_path = str(live_ra.bundleURL().path() or "")
                AXUIElementSetAttributeValue(AXUIElementCreateApplication(host_pid), "AXFrontmost", True)
                time.sleep(0.08)
            except Exception:
                pass

            if not _is_pid_active(host_pid) and host_bundle_path and "python.app" not in host_bundle_path.casefold():
                subprocess.run(["open", "-a", host_bundle_path], capture_output=True, text=True, timeout=2.0)
                time.sleep(0.14)

            # PID-exact fallback for background PyObjC / unbundled binaries: click window titlebar & snap cursor back in 20ms!
            if not _is_pid_active(host_pid):
                win_b = ax_bounds(panel_root)
                if win_b is None:
                    for hw in list(ax_get(AXUIElementCreateApplication(host_pid), kAXWindowsAttribute) or []):
                        win_b = ax_bounds(hw)
                        if win_b is not None:
                            break
                if win_b is not None and win_b.width > 40 and win_b.height > 30:
                    orig_pt = get_cursor_position()
                    tx = win_b.x + min(72.0, win_b.width * 0.35)
                    ty = win_b.y + 10.0
                    md = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (tx, ty), Quartz.kCGMouseButtonLeft)
                    mu = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (tx, ty), Quartz.kCGMouseButtonLeft)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, md)
                    time.sleep(0.02)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, mu)
                    time.sleep(0.06)
                    if orig_pt is not None:
                        Quartz.CGWarpMouseCursorPosition(orig_pt)
                    time.sleep(0.06)

        def post_key(pid_target: int, keycode: int, flags: int = 0, via_hid: bool = False) -> None:
            kd = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
            ku = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
            if flags:
                Quartz.CGEventSetFlags(kd, flags)
                Quartz.CGEventSetFlags(ku, flags)
            if via_hid:
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, kd)
                time.sleep(0.025)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ku)
            else:
                Quartz.CGEventPostToPid(pid_target, kd)
                time.sleep(0.025)
                Quartz.CGEventPostToPid(pid_target, ku)

        def find_in_tree(root: Any, roles: set[str], depth: int = 0, max_depth: int = 5) -> list[Any]:
            if depth > max_depth or root is None:
                return []
            found_els: list[Any] = []
            r = str(ax_get(root, kAXRoleAttribute) or "")
            if r in roles:
                found_els.append(root)
            for sh in list(ax_get(root, kAXSheetsAttribute) or []):
                found_els.extend(find_in_tree(sh, roles, depth + 1, max_depth))
            for ch in list(ax_get(root, kAXChildrenAttribute) or []):
                cr = str(ax_get(ch, kAXRoleAttribute) or "")
                # Never descend into 500-row file browser tables (`AXOutline`/`AXTable`/`AXBrowser`) when only looking for buttons/fields!
                if cr in ("AXOutline", "AXTable", "AXBrowser") and not (roles & {"AXRow", "AXCell"}):
                    continue
                found_els.extend(find_in_tree(ch, roles, depth + 1, max_depth))
            return found_els

        svc_app_el = AXUIElementCreateApplication(panel_pid)

        def _locate_goto_popover() -> tuple[Any, Any]:
            # Returns (popover_root, path_text_field) when Go-To-Folder (`Cmd+Shift+G`) popover is open.
            for sr in [*list(ax_get(svc_app_el, kAXWindowsAttribute) or []), panel_root]:
                btns = [
                    str(ax_get(b, kAXTitleAttribute) or ax_get(b, kAXDescriptionAttribute) or "").strip().casefold()
                    for b in find_in_tree(sr, {"AXButton"})
                ]
                if "close" in btns or "关闭" in btns:
                    for cand in find_in_tree(sr, {"AXTextField", "AXComboBox"}):
                        if str(ax_get(cand, kAXSubroleAttribute) or "") != "AXSearchField":
                            return sr, cand
            foc = ax_get(svc_app_el, kAXFocusedUIElementAttribute)
            if foc is not None and str(ax_get(foc, kAXRoleAttribute) or "") in ("AXTextField", "AXComboBox"):
                if str(ax_get(foc, kAXSubroleAttribute) or "") != "AXSearchField":
                    return panel_root, foc
            return None, None

        # 2. Summon Go-To-Folder (`Cmd+Shift+G`, keycode 5)
        cmd_mask = int(Quartz.kCGEventFlagMaskCommand)
        cmd_shift = int(Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift)
        post_key(panel_pid, 5, cmd_shift, via_hid=True)
        time.sleep(0.24)
        goto_root, path_field = _locate_goto_popover()

        if path_field is None:
            post_key(panel_pid, 5, cmd_shift, via_hid=False)
            time.sleep(0.24)
            goto_root, path_field = _locate_goto_popover()

        if path_field is None:
            return HandResult(
                ok=False,
                hand=self.name,
                code="GOTO_FIELD_NOT_FOUND",
                message="已触发 Cmd+Shift+G 但未定位到路径输入框，请用 snapshot(surface='sheet') 查看弹窗结构",
                disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST),
            )

        AXUIElementSetAttributeValue(path_field, kAXFocusedAttribute, True)
        time.sleep(0.04)

        # Paste full path via NSPasteboard (preserving user's clipboard!) so SwiftUI Go-To-Folder responder chain
        # registers genuine text input and honors Return (`onSubmit`) to close Go-To-Folder AND highlight `fpath`!
        board = AppKit.NSPasteboard.generalPasteboard()
        saved_clip = [
            {str(kind): item.dataForType_(kind) for kind in (item.types() or [])}
            for item in (board.pasteboardItems() or [])
        ]
        try:
            board.clearContents()
            board.setString_forType_(str(fpath), AppKit.NSPasteboardTypeString)
            post_key(panel_pid, 0, cmd_mask, via_hid=True)  # Cmd+A
            time.sleep(0.03)
            post_key(panel_pid, 9, cmd_mask, via_hid=True)  # Cmd+V
            time.sleep(0.16)
        finally:
            board.clearContents()
            objs = []
            for kinds in saved_clip:
                it = AppKit.NSPasteboardItem.alloc().init()
                for k, d in kinds.items():
                    if d is not None:
                        it.setData_forType_(d, k)
                objs.append(it)
            if objs:
                board.writeObjects_(objs)

        if fpath.name not in str(ax_get(path_field, kAXValueAttribute) or ""):
            err_set = AXUIElementSetAttributeValue(path_field, kAXValueAttribute, str(fpath))
            if err_set != 0:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="PATH_SET_FAILED",
                    message=f"向文件路径框写入路径失败 (ax_err={err_set})",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )

        # 3. Allow Go-To-Folder completion row to resolve, then press Return (`keycode 36`) via HID!
        time.sleep(0.24)
        post_key(panel_pid, 36, 0, via_hid=True)
        time.sleep(0.28)
        if _locate_goto_popover()[0] is not None:
            post_key(panel_pid, 36, 0, via_hid=True)
            time.sleep(0.26)

        # 4. Wait up to 0.9s for "Open" / "Choose" / "打开" / "选取" AXButton to enable after file highlight, then press it!
        confirm_labels = {"open", "choose", "upload", "save", "打开", "选取", "上传", "存储", "确定"}
        clicked_btn = False
        for _ in range(8):
            scan_roots = [*list(ax_get(svc_app_el, kAXWindowsAttribute) or []), panel_root]
            if host_pid and host_pid != panel_pid:
                scan_roots.extend(list(ax_get(AXUIElementCreateApplication(host_pid), kAXWindowsAttribute) or []))
            for sr in scan_roots:
                for btn in find_in_tree(sr, {"AXButton"}):
                    btitle = str(ax_get(btn, kAXTitleAttribute) or ax_get(btn, kAXDescriptionAttribute) or "").strip()
                    bident = str(ax_get(btn, kAXIdentifierAttribute) or "").strip().casefold()
                    benabled = ax_get(btn, kAXEnabledAttribute)
                    if (btitle.casefold() in confirm_labels or bident == "okbutton") and (benabled is None or bool(benabled)):
                        if AXUIElementPerformAction(btn, kAXPressAction) == 0:
                            clicked_btn = True
                            break
                if clicked_btn:
                    break
            if clicked_btn:
                break
            time.sleep(0.11)

        if not clicked_btn:
            post_key(panel_pid, 36, 0, via_hid=True)

        # 5. Poll up to 0.6s to confirm the file dialog actually closed!
        still_open = True
        host_ax_el = AXUIElementCreateApplication(host_pid) if host_pid else svc_app_el
        for _ in range(6):
            time.sleep(0.10)
            still_open = bool(self._find_open_panel_service_windows()) or bool(self._detect_in_process_file_panels(host_ax_el))
            if not still_open:
                break

        if still_open:
            return HandResult(
                ok=False,
                hand=self.name,
                code="PICK_UNCONFIRMED",
                message=f"已填入路径 {fpath.name}，但文件选择框尚未关闭，请用 snapshot(surface='sheet') 核查文件类型过滤或按钮状态",
                data={"file_path": str(fpath), "dialog_closed": False},
                disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"原生文件框一键直投完成：{fpath.name}（弹窗已确认关闭）",
            data={"file_path": str(fpath), "dialog_closed": True},
            disposition=Disposition(DeliveryState.DELIVERED_VERIFIED, RetryPolicy.INSPECT_FIRST),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _wrap_ax_err(self, err: int, desc: str, t0: float) -> HandResult:
        ms = int((time.monotonic() - t0) * 1000)
        if err == 0:
            return HandResult(
                ok=True,
                hand=self.name,
                code="OK",
                message=f"{desc} 成功",
                disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
                timing_ms=ms,
            )
        if err == AX_CANNOT_COMPLETE:
            return HandResult(
                ok=False,
                hand=self.name,
                code="AX_UNCERTAIN_DELIVERY",
                message=f"{desc} 返回 -25204 (kAXErrorCannotComplete)：目标应用未确认但动作可能已生效！请先重拍 snapshot 核实，切勿盲目重试",
                disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST, "ax_err=-25204"),
                timing_ms=ms,
            )
        return HandResult(
            ok=False,
            hand=self.name,
            code="AX_ERROR",
            message=f"{desc} 失败 (ax_err={err})",
            disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, f"ax_err={err}"),
            timing_ms=ms,
        )

    def _paste_text(self, el: Any, node: ElementNode, pid: int, app_name: str, text: str, t0: float) -> HandResult:
        """Pasteboard-backed Chinese/English input with frontmost guard & full NSPasteboard restore."""
        if app_name:
            subprocess.run(["open", "-a", app_name], capture_output=True, text=True, timeout=5)
            time.sleep(0.15)
        matched, front_name = front_matches(app_name)
        if not matched:
            return HandResult(
                ok=False,
                hand=self.name,
                code="FRONTMOST_MISMATCH",
                message=f"当前前台是「{front_name}」而非「{app_name}」，拒绝发送 Cmd+V 粘贴以防误输",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "frontmost_mismatch"),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        AXUIElementSetAttributeValue(el, kAXFocusedAttribute, True)
        time.sleep(0.05)

        board = AppKit.NSPasteboard.generalPasteboard()
        saved = [
            {str(kind): item.dataForType_(kind) for kind in (item.types() or [])}
            for item in (board.pasteboardItems() or [])
        ]

        def restore() -> None:
            board.clearContents()
            objs = []
            for kinds in saved:
                it = AppKit.NSPasteboardItem.alloc().init()
                for k, d in kinds.items():
                    if d is not None:
                        it.setData_forType_(d, k)
                objs.append(it)
            if objs:
                board.writeObjects_(objs)

        before_val = ax_get(el, kAXValueAttribute)
        before_str = str(before_val) if isinstance(before_val, str) else None

        board.clearContents()
        board.setString_forType_(text, AppKit.NSPasteboardTypeString)

        # Send Cmd+V via Quartz CGEvent (uses Accessibility permission directly; no System Events prompt!)
        v_down = Quartz.CGEventCreateKeyboardEvent(None, 9, True)  # keycode 9 = 'v'
        v_up = Quartz.CGEventCreateKeyboardEvent(None, 9, False)
        if v_down is None or v_up is None:
            restore()
            return HandResult(
                ok=False,
                hand=self.name,
                code="PASTE_FAILED",
                message="无法创建 Cmd+V 键盘事件",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )
        Quartz.CGEventSetFlags(v_down, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventSetFlags(v_up, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, v_down)
        time.sleep(0.02)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, v_up)

        if node.role == "AXSecureTextField":
            time.sleep(0.25)
            board.clearContents()  # Never leave password in clipboard!
            return HandResult(
                ok=True,
                hand=self.name,
                code="OK",
                message="已向密码框粘贴并清空剪贴板（密码框无法读回，请勿盲目重输）",
                disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST, "secure_field"),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cur = ax_get(el, kAXValueAttribute)
            if isinstance(cur, str) and cur != before_str and text in cur:
                restore()
                return HandResult(
                    ok=True,
                    hand=self.name,
                    code="OK",
                    message=f"剪贴板输入 {len(text)} 字已验证上屏，原剪贴板已无损恢复",
                    disposition=Disposition(DeliveryState.DELIVERED_VERIFIED, RetryPolicy.INSPECT_FIRST),
                    timing_ms=int((time.monotonic() - t0) * 1000),
                )
            time.sleep(0.05)

        return HandResult(
            ok=False,
            hand=self.name,
            code="PASTE_UNCONFIRMED",
            message="已发送粘贴但未能在焦点控件读回验证（可能为自绘输入框），暂不覆盖剪贴板；请先 snapshot 核实是否已输入",
            disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST, "paste_unconfirmed"),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _select_menu(self, req: ActionRequest, t0: float) -> HandResult:
        """Click a native macOS Menu Bar item path (e.g. ['文件', '新建文件夹']) purely via AX without cursor!"""
        if len(req.menu_path) < 2:
            return HandResult(
                ok=False,
                hand=self.name,
                code="INVALID_ARGS",
                message="menu_path 至少需要两级，例如 ['文件', '新建文件夹']",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        ns_app, pid, _ = find_running_app(req.app_name)
        if ns_app is None:
            return HandResult(ok=False, hand=self.name, code="APP_NOT_FOUND", message=f"找不到应用 {req.app_name!r}")
        if req.dry_run:
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] 菜单点击 {' -> '.join(req.menu_path)} ({ns_app.localizedName()})",
            )
        app_el = AXUIElementCreateApplication(pid)
        cur = ax_get(app_el, kAXMenuBarAttribute)
        if cur is None:
            return HandResult(ok=False, hand=self.name, code="NO_MENUBAR", message="无法读取菜单栏")

        for depth, label in enumerate(req.menu_path):
            found = None
            # MenuBar -> AXMenuBarItem -> child AXMenu -> AXMenuItem
            candidates = list(ax_get(cur, kAXChildrenAttribute) or [])
            expanded: list[Any] = []
            for c in candidates:
                r = str(ax_get(c, kAXRoleAttribute) or "")
                if r == "AXMenu":
                    expanded.extend(ax_get(c, kAXChildrenAttribute) or [])
                else:
                    expanded.append(c)
            for item in expanded:
                t = str(ax_get(item, kAXTitleAttribute) or "").strip()
                if t == label or label in t:
                    found = item
                    break
            if found is None:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code="MENU_ITEM_NOT_FOUND",
                    message=f"在菜单层级第 {depth + 1} 级找不到「{label}」",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )
            if depth == len(req.menu_path) - 1:
                err = AXUIElementPerformAction(found, kAXPressAction)
                return self._wrap_ax_err(err, f"菜单项 {' -> '.join(req.menu_path)}", t0)
            cur = found

        return HandResult(ok=False, hand=self.name, code="MENU_ERROR", message="菜单路径未完成")

    def _press_key(self, req: ActionRequest, t0: float) -> HandResult:
        if not req.app_name:
            return HandResult(
                ok=False,
                hand=self.name,
                code="APP_REQUIRED",
                message="发送按键必须指定 app_name，防止按键误打到其它窗口",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        key_spec = req.key.strip().lower()
        if not key_spec:
            return HandResult(ok=False, hand=self.name, code="INVALID_ARGS", message="缺少 key 参数")
        if req.dry_run:
            return HandResult(ok=True, hand=self.name, code="DRY_RUN", message=f"[干跑] 按键 {key_spec} -> {req.app_name}")

        # Resolve target PID and post directly to target process via CGEventPostToPid (zero cursor & zero wrong-window risk!)
        ns_app, target_pid, _ = find_running_app(req.app_name)
        if ns_app is None or not target_pid:
            return HandResult(
                ok=False,
                hand=self.name,
                code="APP_NOT_FOUND",
                message=f"找不到正在运行的应用「{req.app_name}」",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        bundle_id = str(ns_app.bundleIdentifier() or "")
        loc_name = str(ns_app.localizedName() or req.app_name)

        matched, _ = front_matches(req.app_name)
        if not matched and bundle_id and not req.background:
            subprocess.run(["open", "-b", bundle_id], capture_output=True, text=True, timeout=5)
            for _ in range(15):
                m_now, _ = front_matches(req.app_name)
                if m_now:
                    matched = True
                    break
                time.sleep(0.04)

        ansi_keycodes = {
            "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
            "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
            "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
            "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
            "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
        }
        parts = [p.strip() for p in key_spec.split("+") if p.strip()]
        base_key = parts[-1]
        mods = set(parts[:-1])
        mod_flags = {
            "cmd": Quartz.kCGEventFlagMaskCommand,
            "command": Quartz.kCGEventFlagMaskCommand,
            "ctrl": Quartz.kCGEventFlagMaskControl,
            "control": Quartz.kCGEventFlagMaskControl,
            "alt": Quartz.kCGEventFlagMaskAlternate,
            "opt": Quartz.kCGEventFlagMaskAlternate,
            "option": Quartz.kCGEventFlagMaskAlternate,
            "shift": Quartz.kCGEventFlagMaskShift,
        }
        unknown_mods = mods - set(mod_flags)
        if unknown_mods:
            return HandResult(ok=False, hand=self.name, code="INVALID_KEY", message=f"未知修饰键: {sorted(unknown_mods)}")

        keycode = KEY_CODES.get(base_key)
        if keycode is None:
            keycode = ansi_keycodes.get(base_key)
        if keycode is None:
            return HandResult(
                ok=False,
                hand=self.name,
                code="INVALID_KEY",
                message=f"不支持的按键 {req.key!r}（支持 enter/tab/esc/delete/space/方向键，以及 cmd/ctrl/opt/shift+字母数字）",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )

        flags = 0
        for m in mods:
            flags |= int(mod_flags[m])

        ev_down = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
        ev_up = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
        if ev_down is None or ev_up is None:
            return HandResult(ok=False, hand=self.name, code="KEY_SEND_FAILED", message="无法创建 Quartz 键盘事件")
        if flags:
            Quartz.CGEventSetFlags(ev_down, flags)
            Quartz.CGEventSetFlags(ev_up, flags)

        # Direct PID-targeted delivery (`CGEventPostToPid`) guarantees key never leaks to another app!
        Quartz.CGEventPostToPid(target_pid, ev_down)
        time.sleep(0.03)
        Quartz.CGEventPostToPid(target_pid, ev_up)

        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"已通过 CGEventPostToPid 直投按键 {req.key} -> 「{loc_name}」(pid={target_pid}，零光标移动)",
            disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _scroll(self, node: ElementNode, direction: str, amount: int, t0: float) -> HandResult:
        dy, dx = 0, 0
        amt = max(1, min(20, amount))
        if direction == "down":
            dy = -amt * 3
        elif direction == "up":
            dy = amt * 3
        elif direction == "left":
            dx = amt * 3
        elif direction == "right":
            dx = -amt * 3
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, dy, dx)
        if ev is None:
            return HandResult(ok=False, hand=self.name, code="SCROLL_FAILED", message="无法创建滚动事件")
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"已在 {node.window or node.name} 滚动 ({direction} x {amt})",
            disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def _open_app(self, req: ActionRequest, t0: float) -> HandResult:
        if req.dry_run:
            return HandResult(ok=True, hand=self.name, code="DRY_RUN", message=f"[干跑] 打开 {req.app_name or req.url}")
        cmd = ["open"]
        if req.background:
            cmd.append("-g")
        ns_app, _, _ = find_running_app(req.app_name) if req.app_name else (None, 0, [])
        bundle_id = str(ns_app.bundleIdentifier() or "") if ns_app is not None else ""
        use_bundle = bundle_id or (req.app_name if "." in req.app_name and " " not in req.app_name else "")
        app_flag = ["-b", use_bundle] if use_bundle else ["-a", req.app_name]

        if req.app_name and req.url:
            cmd += [*app_flag, req.url]
        elif req.app_name:
            cmd += app_flag
        elif req.url:
            cmd += [req.url]
        else:
            return HandResult(ok=False, hand=self.name, code="INVALID_ARGS", message="open_app 需要 app_name 或 url")
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode != 0:
            return HandResult(
                ok=False,
                hand=self.name,
                code="OPEN_FAILED",
                message=proc.stderr.strip() or f"无法打开 {req.app_name or req.url}",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )
        time.sleep(0.10)
        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"已打开并前置 {req.app_name or req.url}（零光标移动）",
            disposition=Disposition(DeliveryState.DELIVERED_VERIFIED, RetryPolicy.SAFE),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )
