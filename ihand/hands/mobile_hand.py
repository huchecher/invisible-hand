"""Cross-Device Mobile Hand (`MobileHand`) — v5.0 Pillar 6 (#5 什么软件都能用 · 含手机).

Extends Invisible Hand Pro from Mac desktop directly onto the user's smartphone:
1. **iPhone via macOS Native `iPhone Mirroring.app` (`/System/Applications/iPhone Mirroring.app`)**:
   - Connects to or launches `iPhone Mirroring`, locates its `CGWindowID`, uses `VisionHand` (`SoM` + OCR)
     to inspect the live iPhone screen (even when behind other windows!), and supports native iPhone hardware
     shortcuts (`home` -> `Cmd+1`, `app_switcher` -> `Cmd+2`, `spotlight` -> `Cmd+3`)!
2. **Android via `adb` (auto-discovered if `adb` is in `PATH`)**:
   - Lists connected USB/Wi-Fi Android devices, captures UI / taps / swipes / keyevents cleanly.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from ..concurrency import find_cg_window
from .vision_hand import VisionHand

IS_MAC = platform.system() == "Darwin"
IPHONE_MIRROR_APP = Path("/System/Applications/iPhone Mirroring.app")
IPHONE_SHORTCUT_KEYS = {
    "home": (18, True),          # Cmd+1 = iPhone Home Screen
    "app_switcher": (19, True),  # Cmd+2 = iPhone App Switcher
    "spotlight": (20, True),     # Cmd+3 = iPhone Spotlight Search
}


class MobileHand:
    name = "mobile"

    def __init__(self, vision: VisionHand):
        self.vision = vision

    def available(self) -> tuple[bool, str]:
        has_ios = IS_MAC and IPHONE_MIRROR_APP.exists()
        has_adb = shutil.which("adb") is not None
        channels = []
        if has_ios:
            channels.append("iPhone 镜像 (macOS 原生)")
        if has_adb:
            channels.append("Android ADB")
        if channels:
            return True, f"跨端手机控制就绪（{' + '.join(channels)}）"
        return False, "未检测到 iPhone Mirroring.app 或 adb"

    def status(self) -> dict[str, Any]:
        ios_win = find_cg_window(app_name="iPhone Mirroring") or find_cg_window(app_name="iPhone 镜像")
        adb_bin = shutil.which("adb")
        android_devices: list[str] = []
        if adb_bin:
            try:
                proc = subprocess.run([adb_bin, "devices"], capture_output=True, text=True, timeout=4)
                for ln in proc.stdout.splitlines()[1:]:
                    if "\tdevice" in ln:
                        android_devices.append(ln.split("\t")[0].strip())
            except Exception:
                pass
        return {
            "ok": True,
            "iphone_mirroring_installed": IPHONE_MIRROR_APP.exists(),
            "iphone_window_active": ios_win is not None,
            "iphone_window": ios_win,
            "adb_installed": adb_bin is not None,
            "android_devices": android_devices,
        }

    def iphone_open(self) -> dict[str, Any]:
        if not IPHONE_MIRROR_APP.exists():
            return {"ok": False, "code": "NOT_SUPPORTED", "message": "当前 macOS 版本不包含 iPhone Mirroring.app"}
        subprocess.run(["open", "-a", str(IPHONE_MIRROR_APP)], capture_output=True, timeout=6)
        time.sleep(0.5)
        win = find_cg_window(app_name="iPhone Mirroring") or find_cg_window(app_name="iPhone 镜像")
        return {
            "ok": True,
            "hand": self.name,
            "window": win,
            "message": "已唤起 macOS 原生 iPhone 镜像（首次连接请在手机解锁确认，连接后即可直接用 snapshot_iphone 观察与操控）",
        }

    def iphone_snapshot(self, som: bool = True) -> dict[str, Any]:
        win = find_cg_window(app_name="iPhone Mirroring") or find_cg_window(app_name="iPhone 镜像")
        if win is None:
            open_res = self.iphone_open()
            win = open_res.get("window")
            if win is None:
                return {"ok": False, "code": "IPHONE_WINDOW_NOT_READY", "message": "未检测到已打开的 iPhone 镜像窗口"}
        res = self.vision.snapshot(
            app_name=win["app_name"],
            window_id=int(win["window_id"]),
            som=som,
            background=True,
            max_elements=120,
        )
        return res.to_envelope()

    def iphone_action(self, action: str) -> dict[str, Any]:
        """Send native iPhone hardware action (`home` | `app_switcher` | `spotlight`) via `CGEventPostToPid`!"""
        if action not in IPHONE_SHORTCUT_KEYS:
            return {"ok": False, "code": "INVALID_ACTION", "message": f"未知 iPhone 系统动作: {action}（支持 home / app_switcher / spotlight）"}
        win = find_cg_window(app_name="iPhone Mirroring") or find_cg_window(app_name="iPhone 镜像")
        if win is None:
            return {"ok": False, "code": "IPHONE_NOT_RUNNING", "message": "请先打开 iPhone 镜像"}

        import Quartz

        pid = int(win["pid"])
        keycode, use_cmd = IPHONE_SHORTCUT_KEYS[action]
        kd = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
        ku = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
        if use_cmd:
            Quartz.CGEventSetFlags(kd, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventSetFlags(ku, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPostToPid(pid, kd)
        time.sleep(0.03)
        Quartz.CGEventPostToPid(pid, ku)
        return {"ok": True, "hand": self.name, "action": action, "pid": pid, "message": f"已向 iPhone 镜像直投系统键：{action}"}

    def android_act(self, cmd_kind: str, x: int = 0, y: int = 0, text: str = "", device_id: str = "") -> dict[str, Any]:
        adb = shutil.which("adb")
        if not adb:
            return {"ok": False, "code": "NO_ADB", "message": "未安装 adb（可通过 brew install android-platform-tools 安装）"}
        base = [adb] + (["-s", device_id] if device_id else [])
        if cmd_kind == "tap":
            proc = subprocess.run([*base, "shell", "input", "tap", str(x), str(y)], capture_output=True, text=True, timeout=6)
        elif cmd_kind == "text":
            safe_txt = text.replace(" ", "%s")
            proc = subprocess.run([*base, "shell", "input", "text", safe_txt], capture_output=True, text=True, timeout=6)
        elif cmd_kind == "home":
            proc = subprocess.run([*base, "shell", "input", "keyevent", "KEYCODE_HOME"], capture_output=True, text=True, timeout=6)
        elif cmd_kind == "back":
            proc = subprocess.run([*base, "shell", "input", "keyevent", "KEYCODE_BACK"], capture_output=True, text=True, timeout=6)
        else:
            return {"ok": False, "code": "INVALID_CMD", "message": f"未知 Android 动作: {cmd_kind}"}
        return {"ok": proc.returncode == 0, "hand": self.name, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}
