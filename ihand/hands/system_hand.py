"""System Hand: macOS System Notification, Window Info, Clipboard Hygiene & Permission Guide."""
from __future__ import annotations

import platform
import subprocess
from typing import Any

from .ax_hand import PYOBJC_AVAILABLE, check_ax_trusted
from .vision_hand import get_display_geometry

IS_MAC = platform.system() == "Darwin"


class SystemHand:
    name = "system"

    def available(self) -> tuple[bool, str]:
        if not IS_MAC:
            return False, "当前系统不是 macOS"
        return True, "macOS AppKit / System Events 就绪"

    def send_notification(self, title: str, message: str, subtitle: str = "无形之手 Pro") -> bool:
        if not IS_MAC:
            return False
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')[:180]
        safe_title = title.replace("\\", "\\\\").replace('"', '\\"')[:60]
        safe_sub = subtitle.replace("\\", "\\\\").replace('"', '\\"')[:60]
        script = f'display notification "{safe_msg}" with title "{safe_title}" subtitle "{safe_sub}"'
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
        return proc.returncode == 0

    def open_privacy_pane(self, pane: str = "accessibility") -> bool:
        if not IS_MAC:
            return False
        urls = {
            "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
            "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
        }
        url = urls.get(pane, urls["accessibility"])
        proc = subprocess.run(["open", url], capture_output=True, text=True, timeout=5)
        return proc.returncode == 0

    def doctor_report(self) -> dict[str, Any]:
        w_pts, h_pts, scale = get_display_geometry()
        ax_trusted = check_ax_trusted(prompt=False)
        return {
            "platform": platform.platform(),
            "arch": platform.machine(),
            "python": platform.python_version(),
            "pyobjc_available": PYOBJC_AVAILABLE,
            "ax_trusted_in_current_process": ax_trusted,
            "display": {
                "logical_width": w_pts,
                "logical_height": h_pts,
                "retina_scale": scale,
            },
        }
