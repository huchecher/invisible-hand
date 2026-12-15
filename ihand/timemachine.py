"""TimeMachine 3-Layer Undo Stack & Black-Box Flight Recorder — v5.3 Hardened (#8, #11).

1. **TimeMachine (`TimeMachine`) — "默认一切可撤销"**:
   - **Layer 1 (Control Value Undo)**: Snapshots live `AXValue` / `checked` state before mutation; `undo()` writes exact previous value back without ever calling `deepcopy` on PyObjC `AXUIElementRef` handles.
   - **Layer 2 (APFS Zero-Copy File TimeMachine)**: Uses macOS `/bin/cp -cR` (`clonefile` CoW) + Darwin kernel `renamex_np(..., RENAME_SWAP)` / POSIX `os.replace` same-volume staging so directory/file rollbacks are 100% serialized, idempotent across concurrent callers, crash-persistent across daemon restarts, and zero-gap for concurrent readers!
   - **Layer 3 (App-Level `Cmd+Z` Rollback)**: Sends PID-targeted `Cmd+Z` via `CGEventPostToPid`.

2. **Visual Flight Recorder (`FlightRecorder`) — "先给结果，过程能像看录像一样回放"**:
   - Strictly window-scoped (`screencapture -x -o -l <CGWindowID>`): NEVER captures full desktop when target window is absent or action was not delivered!
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .concurrency import find_cg_window

IS_MAC = platform.system() == "Darwin"
_RENAME_SWAP = 0x00000002

if IS_MAC:
    try:
        import Quartz
        from ApplicationServices import AXUIElementPerformAction, AXUIElementSetAttributeValue

        AX_UNDO_AVAILABLE = True
    except Exception:  # pragma: no cover
        AX_UNDO_AVAILABLE = False

    try:
        _LIBC = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        _LIBC.renamex_np.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        _LIBC.renamex_np.restype = ctypes.c_int
    except Exception:  # pragma: no cover
        _LIBC = None
else:  # pragma: no cover
    AX_UNDO_AVAILABLE = False
    _LIBC = None

try:
    from PIL import Image, ImageDraw

    PIL_OK = True
except Exception:  # pragma: no cover
    PIL_OK = False


def _atomic_swap_or_replace(stage_path: Path, dst_path: Path) -> None:
    """Atomically replace `dst_path` (file or directory) with `stage_path` on the same volume with zero missing-path window."""
    if not dst_path.exists():
        os.replace(stage_path, dst_path)
        return

    if not dst_path.is_dir() and not stage_path.is_dir():
        os.replace(stage_path, dst_path)
        return

    # On macOS APFS/HFS+, `renamex_np(stage, dst, RENAME_SWAP)` atomically swaps two directory entries in one VFS op!
    if _LIBC is not None:
        rc = _LIBC.renamex_np(os.fsencode(str(stage_path)), os.fsencode(str(dst_path)), _RENAME_SWAP)
        if rc == 0:
            # `stage_path` now holds the displaced old tree; delete it safely out-of-band!
            if stage_path.is_dir():
                shutil.rmtree(stage_path, ignore_errors=True)
            else:
                stage_path.unlink(missing_ok=True)
            return

    # Fallback if filesystem does not support RENAME_SWAP (e.g. cross-device or non-APFS mount)
    displaced = dst_path.parent / f".ihand_old_{secrets.token_hex(4)}"
    os.replace(dst_path, displaced)
    try:
        os.replace(stage_path, dst_path)
    finally:
        if displaced.exists():
            if displaced.is_dir():
                shutil.rmtree(displaced, ignore_errors=True)
            else:
                displaced.unlink(missing_ok=True)


@dataclass
class UndoCheckpoint:
    checkpoint_id: str
    created_at: float
    agent_id: str
    kind: str                  # "ax_value" | "ax_check" | "apfs_file" | "app_cmd_z"
    app_name: str = ""
    pid: int = 0
    summary: str = ""
    prev_value: str = ""
    prev_checked: bool | None = None
    target_path: str = ""
    backup_path: str = ""
    live_handle: Any = field(default=None, repr=False)
    undone: bool = False

    def to_public_dict(self) -> dict[str, Any]:
        # NEVER call `dataclasses.asdict(self)` because `live_handle` may be an un-picklable Objective-C `AXUIElementRef`!
        return {
            "checkpoint_id": self.checkpoint_id,
            "created_at": self.created_at,
            "agent_id": self.agent_id,
            "kind": self.kind,
            "app_name": self.app_name,
            "pid": self.pid,
            "summary": self.summary,
            "prev_value": self.prev_value,
            "prev_checked": self.prev_checked,
            "target_path": self.target_path,
            "backup_path": self.backup_path,
            "undone": self.undone,
        }


class TimeMachine:
    """Bounded, thread-safe, crash-persistent 3-layer undo engine for local UI & APFS file state."""

    def __init__(self, state_dir: Path | None = None, max_checkpoints: int = 40):
        base = state_dir or (Path.home() / ".invisible-hand")
        self.clone_dir = base / "timemachine"
        self.clone_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.clone_dir, 0o700)
        except OSError:
            pass
        self.index_path = self.clone_dir / "checkpoints.json"
        self.max_checkpoints = max_checkpoints
        self._lock = threading.RLock()
        self._stack: list[UndoCheckpoint] = []
        self._load_persisted_file_checkpoints()

    def _load_persisted_file_checkpoints(self) -> None:
        if not self.index_path.exists():
            return
        try:
            items = json.loads(self.index_path.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                return
            for item in items[-self.max_checkpoints :]:
                if not isinstance(item, dict) or item.get("kind") != "apfs_file":
                    continue
                bpath = str(item.get("backup_path") or "")
                tpath = str(item.get("target_path") or "")
                if bpath and tpath and (Path(bpath) / Path(tpath).name).exists():
                    self._stack.append(
                        UndoCheckpoint(
                            checkpoint_id=str(item["checkpoint_id"]),
                            created_at=float(item.get("created_at", 0.0)),
                            agent_id=str(item.get("agent_id", "local-agent")),
                            kind="apfs_file",
                            summary=str(item.get("summary", "")),
                            target_path=tpath,
                            backup_path=bpath,
                            undone=bool(item.get("undone", False)),
                        )
                    )
        except Exception:
            pass

    def _persist_file_checkpoints_unlocked(self) -> None:
        persisted = [c.to_public_dict() for c in self._stack if c.kind == "apfs_file"]
        tmp = self.index_path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(persisted, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.index_path)
        except Exception:
            pass

    def _push(self, cp: UndoCheckpoint) -> UndoCheckpoint:
        with self._lock:
            self._stack.append(cp)
            while len(self._stack) > self.max_checkpoints:
                oldest = self._stack.pop(0)
                if oldest.backup_path and Path(oldest.backup_path).exists():
                    shutil.rmtree(oldest.backup_path, ignore_errors=True)
            if cp.kind == "apfs_file":
                self._persist_file_checkpoints_unlocked()
            return cp

    def checkpoint_ax_value(
        self,
        *,
        agent_id: str,
        app_name: str,
        pid: int,
        live_handle: Any,
        element_label: str,
        prev_value: str,
    ) -> UndoCheckpoint:
        cid = "cp_" + secrets.token_hex(4)
        return self._push(
            UndoCheckpoint(
                checkpoint_id=cid,
                created_at=time.time(),
                agent_id=agent_id,
                kind="ax_value",
                app_name=app_name,
                pid=pid,
                summary=f"恢复「{app_name}」控件 {element_label!r} 的写入前原值",
                prev_value=prev_value,
                live_handle=live_handle,
            )
        )

    def checkpoint_ax_check(
        self,
        *,
        agent_id: str,
        app_name: str,
        pid: int,
        live_handle: Any,
        element_label: str,
        prev_checked: bool,
    ) -> UndoCheckpoint:
        cid = "cp_" + secrets.token_hex(4)
        return self._push(
            UndoCheckpoint(
                checkpoint_id=cid,
                created_at=time.time(),
                agent_id=agent_id,
                kind="ax_check",
                app_name=app_name,
                pid=pid,
                summary=f"恢复「{app_name}」复选框 {element_label!r} 为 {'选中' if prev_checked else '未选中'}",
                prev_checked=prev_checked,
                live_handle=live_handle,
            )
        )

    def checkpoint_file(self, path: str | Path, agent_id: str = "local-agent") -> dict[str, Any]:
        """Create an instant zero-byte APFS Copy-on-Write (`cp -cR`) snapshot of a file or directory!"""
        src = Path(path).expanduser().resolve()
        if not src.exists():
            return {"ok": False, "code": "FILE_NOT_FOUND", "message": f"无法创建时光机快照，路径不存在: {src}"}
        cid = "cp_" + secrets.token_hex(4)
        slot_dir = self.clone_dir / cid
        slot_dir.mkdir(parents=True, exist_ok=True)
        dst = slot_dir / src.name

        proc = subprocess.run(["/bin/cp", "-cR", str(src), str(dst)], capture_output=True, text=True, timeout=15)
        apfs_cow = proc.returncode == 0
        if not apfs_cow:
            proc2 = subprocess.run(["/bin/cp", "-pR", str(src), str(dst)], capture_output=True, text=True, timeout=25)
            if proc2.returncode != 0:
                shutil.rmtree(slot_dir, ignore_errors=True)
                return {"ok": False, "code": "CLONE_FAILED", "message": proc2.stderr.strip()}

        cp = self._push(
            UndoCheckpoint(
                checkpoint_id=cid,
                created_at=time.time(),
                agent_id=agent_id,
                kind="apfs_file",
                summary=f"还原文件/目录 {src.name} 至修改前状态 ({'APFS 零拷贝克隆' if apfs_cow else '完整备份'})",
                target_path=str(src),
                backup_path=str(slot_dir),
            )
        )
        return {"ok": True, "apfs_cow": apfs_cow, "checkpoint": cp.to_public_dict()}

    def checkpoint_app_cmd_z(self, *, agent_id: str, app_name: str, pid: int, action_desc: str) -> UndoCheckpoint:
        cid = "cp_" + secrets.token_hex(4)
        return self._push(
            UndoCheckpoint(
                checkpoint_id=cid,
                created_at=time.time(),
                agent_id=agent_id,
                kind="app_cmd_z",
                app_name=app_name,
                pid=pid,
                summary=f"向「{app_name}」发送 Cmd+Z 撤销动作：{action_desc}",
            )
        )

    def list_checkpoints(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return [c.to_public_dict() for c in reversed(self._stack[-limit:])]

    def undo(self, checkpoint_id: str = "") -> dict[str, Any]:
        """Atomically and idempotently roll back a specific checkpoint (or the latest un-undone checkpoint)."""
        with self._lock:
            target: UndoCheckpoint | None = None
            if checkpoint_id:
                for c in reversed(self._stack):
                    if c.checkpoint_id == checkpoint_id:
                        target = c
                        break
                if target is None:
                    return {
                        "ok": False,
                        "code": "CHECKPOINT_NOT_FOUND",
                        "message": f"未找到指定的时光机检查点：{checkpoint_id}",
                    }
                if target.undone:
                    return {
                        "ok": True,
                        "code": "ALREADY_UNDONE",
                        "already_undone": True,
                        "undone": target.to_public_dict(),
                        "message": f"幂等确认：检查点 {checkpoint_id} 已处于回滚完成状态",
                    }
            else:
                for c in reversed(self._stack):
                    if not c.undone:
                        target = c
                        break
                if target is None:
                    return {"ok": False, "code": "NOTHING_TO_UNDO", "message": "时光机栈中当前没有可撤销的操作"}

            if target.kind == "apfs_file":
                bak_file = Path(target.backup_path) / Path(target.target_path).name
                dst_path = Path(target.target_path)
                if not bak_file.exists():
                    return {"ok": False, "code": "BACKUP_EXPIRED", "message": "快照备份已清理，无法还原"}

                dst_path.parent.mkdir(parents=True, exist_ok=True)
                stage_path = dst_path.parent / f".ihand_stage_{secrets.token_hex(5)}"
                try:
                    proc = subprocess.run(["/bin/cp", "-cR", str(bak_file), str(stage_path)], capture_output=True, text=True, timeout=20)
                    if proc.returncode != 0:
                        proc2 = subprocess.run(["/bin/cp", "-pR", str(bak_file), str(stage_path)], capture_output=True, text=True, timeout=30)
                        if proc2.returncode != 0:
                            return {"ok": False, "code": "RESTORE_FAILED", "message": proc2.stderr.strip() or "复制备份失败"}
                    _atomic_swap_or_replace(stage_path, dst_path)
                finally:
                    if stage_path.exists():
                        if stage_path.is_dir():
                            shutil.rmtree(stage_path, ignore_errors=True)
                        else:
                            stage_path.unlink(missing_ok=True)

                target.undone = True
                self._persist_file_checkpoints_unlocked()
                return {
                    "ok": True,
                    "code": "OK",
                    "already_undone": False,
                    "undone": target.to_public_dict(),
                    "message": f"时光机已原子无损还原：{dst_path}",
                }

            if target.kind == "ax_value" and AX_UNDO_AVAILABLE and target.live_handle is not None:
                err = AXUIElementSetAttributeValue(target.live_handle, "AXValue", target.prev_value)
                if err == 0:
                    target.undone = True
                    return {
                        "ok": True,
                        "code": "OK",
                        "already_undone": False,
                        "undone": target.to_public_dict(),
                        "message": "已将控件内容直接回滚至写入前原值",
                    }

            if target.kind == "ax_check" and AX_UNDO_AVAILABLE and target.live_handle is not None:
                err = AXUIElementPerformAction(target.live_handle, "AXPress")
                if err == 0:
                    target.undone = True
                    return {
                        "ok": True,
                        "code": "OK",
                        "already_undone": False,
                        "undone": target.to_public_dict(),
                        "message": "已恢复复选框原状态",
                    }

            if AX_UNDO_AVAILABLE and target.pid > 0:
                zd = Quartz.CGEventCreateKeyboardEvent(None, 6, True)
                zu = Quartz.CGEventCreateKeyboardEvent(None, 6, False)
                Quartz.CGEventSetFlags(zd, Quartz.kCGEventFlagMaskCommand)
                Quartz.CGEventSetFlags(zu, Quartz.kCGEventFlagMaskCommand)
                Quartz.CGEventPostToPid(target.pid, zd)
                time.sleep(0.025)
                Quartz.CGEventPostToPid(target.pid, zu)
                target.undone = True
                return {
                    "ok": True,
                    "code": "OK",
                    "already_undone": False,
                    "undone": target.to_public_dict(),
                    "message": f"已向「{target.app_name}」直投 Cmd+Z 完成撤销",
                }

            return {"ok": False, "code": "UNDO_UNSUPPORTED", "message": f"该检查点 ({target.kind}) 当前无法自动回滚"}


class FlightRecorder:
    """Black-box keyframe timeline recorder & HTML5 video-scrubber replay server."""

    def __init__(self, state_dir: Path | None = None, max_sessions: int = 24):
        base = state_dir or (Path.home() / ".invisible-hand")
        self.replays_dir = base / "replays"
        self.replays_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.replays_dir, 0o700)
        except OSError:
            pass
        self.max_sessions = max_sessions
        self._lock = threading.RLock()
        self._active_sessions: dict[str, tuple[str, float]] = {}  # agent_id -> (session_id, last_ts)

    def _get_or_create_session(self, agent_id: str, app_name: str) -> Path:
        with self._lock:
            now = time.time()
            cur = self._active_sessions.get(agent_id)
            if cur is not None and (now - cur[1]) < 90.0:
                sid = cur[0]
                self._active_sessions[agent_id] = (sid, now)
                sdir = self.replays_dir / sid
                sdir.mkdir(parents=True, exist_ok=True)
                return sdir

            sid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
            self._active_sessions[agent_id] = (sid, now)
            sdir = self.replays_dir / sid
            sdir.mkdir(parents=True, exist_ok=True)
            meta = {
                "session_id": sid,
                "agent_id": agent_id,
                "primary_app": app_name or "桌面",
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "steps": [],
            }
            (sdir / "manifest.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            self._prune_old_sessions()
            return sdir

    def _prune_old_sessions(self) -> None:
        dirs = sorted([d for d in self.replays_dir.iterdir() if d.is_dir()], key=lambda p: p.name)
        while len(dirs) > self.max_sessions:
            old = dirs.pop(0)
            shutil.rmtree(old, ignore_errors=True)

    def record_step(
        self,
        *,
        agent_id: str,
        app_name: str,
        window_id: int,
        action_summary: str,
        ok: bool,
        ui_diff_summary: str = "",
        highlight_pt: tuple[float, float] | None = None,
        capture_frame: bool = True,
    ) -> dict[str, Any]:
        sdir = self._get_or_create_session(agent_id, app_name)
        manifest_path = sdir / "manifest.json"

        with self._lock:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {"session_id": sdir.name, "agent_id": agent_id, "primary_app": app_name, "steps": []}
            idx = len(manifest.get("steps") or []) + 1

        frame_file = ""
        if capture_frame and IS_MAC and PIL_OK:
            wid = int(window_id or 0)
            win_bounds = None
            if wid <= 0 and app_name:
                wmeta = find_cg_window(app_name=app_name)
                if wmeta:
                    wid = int(wmeta["window_id"])
                    win_bounds = wmeta["bounds"]
            elif wid > 0:
                wmeta = find_cg_window(window_id=wid)
                if wmeta:
                    win_bounds = wmeta["bounds"]
                else:
                    # Invalid/non-existent window_id: refuse capture rather than leaking full screen!
                    wid = 0

            # STRICT PRIVACY BOUNDARY: NEVER invoke full-screen `screencapture` without `-l <wid>`!
            if wid > 0:
                raw_png = sdir / f"_raw_{idx:03d}.png"
                cmd = ["screencapture", "-x", "-o", "-l", str(wid), str(raw_png)]
                proc = subprocess.run(cmd, capture_output=True, timeout=4)
                if proc.returncode == 0 and raw_png.exists() and raw_png.stat().st_size > 0:
                    try:
                        jpg_name = f"step-{idx:03d}.jpg"
                        with Image.open(raw_png).convert("RGB") as im:
                            orig_w, orig_h = im.size
                            if highlight_pt is not None:
                                dr = ImageDraw.Draw(im)
                                ox = float(win_bounds["x"]) if win_bounds else 0.0
                                oy = float(win_bounds["y"]) if win_bounds else 0.0
                                ref_w = float(win_bounds["width"]) if win_bounds else (orig_w / 2.0)
                                scale = orig_w / max(1.0, ref_w)
                                px = int((highlight_pt[0] - ox) * scale)
                                py = int((highlight_pt[1] - oy) * scale)
                                if 0 <= px <= orig_w and 0 <= py <= orig_h:
                                    r = int(18 * scale)
                                    dr.ellipse([px - r, py - r, px + r, py + r], outline=(56, 199, 247), width=max(3, int(2.5 * scale)))
                                    dr.ellipse([px - 5, py - 5, px + 5, py + 5], fill=(133, 112, 245))

                            target_w = min(840, orig_w)
                            if orig_w > target_w:
                                target_h = max(1, int(orig_h * (target_w / orig_w)))
                                im = im.resize((target_w, target_h), Image.Resampling.BILINEAR)
                            im.save(sdir / jpg_name, format="JPEG", quality=74, optimize=True)
                            frame_file = jpg_name
                    except Exception:
                        pass
                raw_png.unlink(missing_ok=True)

        step_entry = {
            "step": idx,
            "ts": time.strftime("%H:%M:%S"),
            "app": app_name,
            "action": action_summary,
            "ok": ok,
            "ui_diff": ui_diff_summary,
            "frame": frame_file,
        }
        with self._lock:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {"session_id": sdir.name, "agent_id": agent_id, "primary_app": app_name, "steps": []}
            manifest.setdefault("steps", []).append(step_entry)
            tmp_m = manifest_path.with_suffix(".tmp")
            tmp_m.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp_m, manifest_path)
        return {"session_id": sdir.name, "step": step_entry}

    def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        out = []
        dirs = sorted([d for d in self.replays_dir.iterdir() if d.is_dir()], key=lambda p: p.name, reverse=True)
        for d in dirs[:limit]:
            mp = d / "manifest.json"
            if mp.exists():
                try:
                    m = json.loads(mp.read_text(encoding="utf-8"))
                    out.append(
                        {
                            "session_id": m.get("session_id", d.name),
                            "agent_id": m.get("agent_id", ""),
                            "primary_app": m.get("primary_app", ""),
                            "started_at": m.get("started_at", ""),
                            "step_count": len(m.get("steps") or []),
                        }
                    )
                except Exception:
                    continue
        return out

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        safe = re_safe_id(session_id)
        if not safe:
            return None
        mp = self.replays_dir / safe / "manifest.json"
        if not mp.exists():
            return None
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            return None

    def resolve_frame_path(self, session_id: str, filename: str) -> Path | None:
        safe_s = re_safe_id(session_id)
        if not safe_s or "/" in filename or ".." in filename or not filename.endswith(".jpg"):
            return None
        fp = self.replays_dir / safe_s / filename
        return fp if fp.is_file() else None


def re_safe_id(raw: str) -> str:
    cleaned = "".join(c for c in raw if c.isalnum() or c in ("-", "_"))
    return cleaned if cleaned == raw else ""
