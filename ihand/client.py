"""Transparent Client & Native macOS App/LaunchAgent Builder for Invisible Hand Pro.

- Every agent (CLI or MCP) calls `HandsClient`.
- If `handsd` (`127.0.0.1:17880`) is alive, `HandsClient` sends authenticated requests to `handsd`
  so all agents share `handsd`'s macOS TCC Accessibility/Screen Recording permissions and snapshot cache!
- If `handsd` is not running, `HandsClient` can auto-start `handsd` OR execute in-process seamlessly.
- `build_macos_daemon_app()` compiles a native Mach-O binary (`InvisibleHandDaemon.app`) linked directly
  to Python.framework (`Py_BytesMain`) so macOS TCC recognizes `InvisibleHandDaemon.app` as its own first-class app!
"""
from __future__ import annotations

import json
import os
import plistlib
import signal
import subprocess
import sys
import sysconfig
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .daemon import DEFAULT_HOST, DEFAULT_PORT, PID_FILE, STATE_DIR, ensure_daemon_token
from .protocol import ActionKind, ActionRequest, TargetKind
from .router import Router

# Dedicated zero-proxy opener so HTTP_PROXY / HTTPS_PROXY / Clash NEVER hijack 127.0.0.1 loopback calls!
_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_BUNDLE_PATH = Path.home() / "Applications" / "InvisibleHandDaemon.app"
CONSOLE_APP_PATH = Path.home() / "Applications" / "InvisibleHandConsole.app"
LAUNCH_AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.hucheche.invisible-hand-daemon.plist"
CONSOLE_LAUNCH_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.hucheche.invisible-hand-console.plist"


class HandsClient:
    def __init__(
        self,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        state_dir: Path = STATE_DIR,
        prefer_daemon: bool = True,
    ):
        self.base_url = f"http://{host}:{port}"
        self.state_dir = state_dir
        self.prefer_daemon = prefer_daemon
        self._local_router: Router | None = None

    def _local(self) -> Router:
        if self._local_router is None:
            self._local_router = Router(profile="careful", dry_run=False, state_dir=self.state_dir)
        return self._local_router

    def daemon_alive(self) -> bool:
        try:
            with _LOOPBACK_OPENER.open(f"{self.base_url}/api/ping", timeout=0.6) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                if not raw:
                    return False
                data = json.loads(raw)
                return bool(data.get("ok"))
        except Exception:
            return False

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 25.0) -> dict[str, Any]:
        token = ensure_daemon_token(self.state_dir)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "X-IHand-Token": token,
            },
        )
        try:
            with _LOOPBACK_OPENER.open(req, timeout=timeout) as resp:
                raw_ok = resp.read().decode("utf-8", errors="replace").strip()
                if not raw_ok:
                    raise ConnectionError("空响应体 (0 bytes)")
                return json.loads(raw_ok)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                return {"ok": False, "code": f"HTTP_{exc.code}", **json.loads(raw)}
            except Exception:
                return {"ok": False, "code": f"HTTP_{exc.code}", "message": raw}

    def _try_daemon(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 25.0) -> dict[str, Any] | None:
        """Fast single-hop loopback request to handsd, resilient to proxy/sandbox anomalies."""
        if not self.prefer_daemon:
            return None
        try:
            return self._request(method, path, body=body, timeout=timeout)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError):
            return None

    def status(self) -> dict[str, Any]:
        st = self._try_daemon("GET", "/api/status", timeout=2.0)
        if st is not None:
            st["mode"] = "daemon"
            st["console_url"] = self.base_url
            return st
        st = self._local().status()
        st["mode"] = "in-process (handsd 未启动，运行 `ihand daemon start` 可启用全局权限共享)"
        return st

    def list_apps(self, query: str = "", include_background: bool = False) -> dict[str, Any]:
        import urllib.parse as _up
        qs = _up.urlencode({"query": query, "include_background": str(include_background).lower()})
        res = self._try_daemon("GET", f"/api/apps?{qs}", timeout=5.0)
        if res is not None:
            return res
        apps = self._local().ax.list_apps(query=query, include_background=include_background)
        return {"ok": True, "count": len(apps), "apps": apps}

    def snapshot(self, **kwargs: Any) -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/snapshot", kwargs, timeout=25.0)
        if res is not None:
            return res
        kw = dict(kwargs)
        kw.pop("agent_id", None)
        kw["target"] = TargetKind(kw.get("target", "auto"))
        return self._local().snapshot(**kw).to_envelope()

    def act(self, **kwargs: Any) -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/act", kwargs, timeout=620.0)
        if res is not None:
            return res
        kw = dict(kwargs)
        kw.pop("wait_for_approval", None)
        kw.pop("force_profile", None)
        if not kw.get("profile"):
            kw["profile"] = self._local().humanizer.profile
        kw["kind"] = ActionKind(kw["kind"])
        kw["target"] = TargetKind(kw.get("target", "auto"))
        return self._local().execute(ActionRequest(**kw)).to_envelope()

    def batch(self, steps: list[dict[str, Any]], app_name: str = "", verify_at_end: bool = True, agent_id: str = "local-agent") -> dict[str, Any]:
        payload = {"steps": steps, "app_name": app_name, "verify_at_end": verify_at_end, "agent_id": agent_id}
        res = self._try_daemon("POST", "/api/batch", payload, timeout=620.0)
        if res is not None:
            return res
        out_steps = []
        for idx, st in enumerate(steps):
            st_copy = {**st, "verify": False, "agent_id": agent_id}
            if not st_copy.get("app_name") and app_name:
                st_copy["app_name"] = app_name
            r = self.act(**st_copy)
            out_steps.append({"step": idx + 1, **r})
            if not r.get("ok"):
                return {"ok": False, "stopped_at_step": idx + 1, "steps": out_steps}
        return {"ok": True, "completed_steps": len(out_steps), "steps": out_steps}

    def list_approvals(self, pending_only: bool = False) -> dict[str, Any]:
        if self.prefer_daemon and self.daemon_alive():
            q = "?pending_only=true" if pending_only else ""
            return self._request("GET", f"/api/approvals{q}")
        return {"ok": True, "approvals": self._local().safety.list_approvals(pending_only=pending_only)}

    def decide_approval(self, approval_id: str, approve: bool) -> dict[str, Any]:
        if self.prefer_daemon and self.daemon_alive():
            return self._request("POST", f"/api/approvals/{approval_id}/decide", {"approve": approve})
        item = self._local().safety.decide(approval_id, approve=approve)
        if item is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "审批单不存在"}
        return {"ok": True, "approval": item.to_public_dict()}

    def set_panic(self, locked: bool) -> dict[str, Any]:
        if self.prefer_daemon and self.daemon_alive():
            return self._request("POST", "/api/panic", {"locked": locked})
        return {"ok": True, **self._local().set_panic(locked)}

    def open_permissions(self, pane: str = "accessibility") -> dict[str, Any]:
        if self.prefer_daemon and self.daemon_alive():
            return self._request("POST", f"/api/permissions/open?pane={pane}")
        ok = self._local().system.open_privacy_pane(pane)
        return {"ok": ok, "pane": pane}

    # --- v4.0 Playbooks, Teach Recorder & Remote Mobile Config ---

    def list_playbooks(self) -> dict[str, Any]:
        res = self._try_daemon("GET", "/api/playbooks", timeout=5.0)
        if res is not None:
            return res
        from .playbooks import PlaybookStore
        return {"ok": True, "playbooks": PlaybookStore(self.state_dir).list_all()}

    def get_playbook(self, name: str) -> dict[str, Any]:
        res = self._try_daemon("GET", f"/api/playbooks/{name}", timeout=5.0)
        if res is not None:
            return res
        from .playbooks import PlaybookStore
        pb = PlaybookStore(self.state_dir).get(name)
        if pb is None:
            return {"ok": False, "code": "NOT_FOUND", "message": f"剧本 {name!r} 不存在"}
        return {"ok": True, "playbook": pb.to_dict()}

    def save_playbook(self, name: str, steps: list[dict[str, Any]], description: str = "", app_name: str = "") -> dict[str, Any]:
        payload = {"name": name, "description": description, "app_name": app_name, "steps": steps}
        res = self._try_daemon("POST", "/api/playbooks", payload, timeout=10.0)
        if res is not None:
            return res
        from .playbooks import Playbook, PlaybookStore
        saved = PlaybookStore(self.state_dir).save(Playbook(name=name, description=description, app_name=app_name, steps=steps, source="agent"))
        return {"ok": True, "playbook": saved}

    def run_playbook(self, name: str, variables: dict[str, str] | None = None, agent_id: str = "playbook-runner") -> dict[str, Any]:
        payload = {"variables": variables or {}, "verify_at_end": True, "agent_id": agent_id}
        res = self._try_daemon("POST", f"/api/playbooks/{name}/run", payload, timeout=620.0)
        if res is not None:
            return res
        from .playbooks import PlaybookStore
        pb, rendered, err = PlaybookStore(self.state_dir).render_steps(name, variables)
        if err or pb is None:
            return {"ok": False, "code": "PLAYBOOK_ERROR", "message": err}
        return self.batch(steps=rendered, app_name=pb.app_name, agent_id=agent_id)

    def recorder_start(self, name: str = "") -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/recorder/start", {"name": name}, timeout=5.0)
        return res or {"ok": False, "message": "示教录制需要守护进程在线（请先运行 ihand daemon start）"}

    def recorder_stop(self, name: str = "", description: str = "") -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/recorder/stop", {"name": name, "description": description}, timeout=5.0)
        return res or {"ok": False, "message": "守护进程未运行"}

    def get_remote_config(self) -> dict[str, Any]:
        res = self._try_daemon("GET", "/api/remote-config", timeout=5.0)
        if res is not None:
            return res
        return {"ok": True, **self._local().remote_notifier.load_config()}

    def set_remote_config(self, webhook_url: str, webhook_kind: str = "auto", callback_base_url: str = "") -> dict[str, Any]:
        payload = {"webhook_url": webhook_url, "webhook_kind": webhook_kind, "callback_base_url": callback_base_url}
        res = self._try_daemon("POST", "/api/remote-config", payload, timeout=5.0)
        if res is not None:
            return res
        return self._local().remote_notifier.save_config(**payload)

    def list_windows(self, app_name: str = "", title: str = "", on_screen_only: bool = False) -> dict[str, Any]:
        import urllib.parse as _up
        qs = _up.urlencode({"app_name": app_name, "title": title, "on_screen_only": str(on_screen_only).lower()})
        res = self._try_daemon("GET", f"/api/windows?{qs}", timeout=5.0)
        if res is not None:
            return res
        from .concurrency import list_cg_windows
        wins = list_cg_windows(app_name=app_name, title_contains=title, on_screen_only=on_screen_only)
        return {"ok": True, "count": len(wins), "windows": wins}

    def pin_window(
        self,
        *,
        agent_id: str = "local-agent",
        app_name: str = "",
        window_id: int = 0,
        window_title: str = "",
        background: bool = True,
        strict: bool = False,
    ) -> dict[str, Any]:
        payload = {
            "agent_id": agent_id,
            "app_name": app_name,
            "window_id": window_id,
            "window_title": window_title,
            "background": background,
            "strict": strict,
        }
        res = self._try_daemon("POST", "/api/pins", payload, timeout=5.0)
        if res is not None:
            return res
        return {"ok": False, "message": "窗口锁定需要常驻守护进程在线（请先运行 ihand daemon start）"}

    def unpin_window(self, agent_id: str = "local-agent") -> dict[str, Any]:
        import urllib.parse as _up
        res = self._try_daemon("DELETE", f"/api/pins/{_up.quote(agent_id, safe='')}", timeout=5.0)
        return res or {"ok": False, "message": "守护进程未运行"}

    def list_pins(self) -> dict[str, Any]:
        res = self._try_daemon("GET", "/api/pins", timeout=5.0)
        return res or {"ok": True, "pinned_windows": []}

    # --- v5.0 Intent, Memory, TimeMachine, Durable Jobs, ShadowWeb & Mobile ---

    def intent(self, **kwargs: Any) -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/intent", kwargs, timeout=35.0)
        if res is not None:
            return res
        act = kwargs.get("action", "builtin")
        ih = self._local().intent
        if act == "inspect_sdef":
            return ih.inspect_app_capabilities(kwargs.get("app_name", ""))
        if act == "list_shortcuts":
            scs = ih.list_shortcuts()
            return {"ok": True, "count": len(scs), "shortcuts": scs}
        if act == "run_shortcut":
            return ih.run_shortcut(kwargs.get("shortcut_name", ""), kwargs.get("input_text", ""), kwargs.get("input_path", ""))
        return ih.execute_builtin_intent(kwargs.get("intent", ""), kwargs.get("params"))

    def memory_op(self, **kwargs: Any) -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/memory", kwargs, timeout=10.0)
        if res is not None:
            return res
        r = self._local()
        act = kwargs.get("action", "recall")
        if act == "remember":
            return r.memory.remember(
                category=kwargs.get("category", "preference"),
                key=kwargs.get("key", ""),
                value=kwargs.get("value", ""),
                app_scope=kwargs.get("app_scope", ""),
            )
        if act == "forget":
            return r.memory.forget(kwargs.get("category", "preference"), kwargs.get("key", ""))
        if act == "preflight":
            return r.preflight_goal(kwargs.get("goal") or kwargs.get("query", ""), app_name=kwargs.get("app_scope", ""))
        if act == "habits":
            return {"ok": True, "suggestions": r.memory.get_proactive_suggestions(min_occurrences=2)}
        if act == "dismiss_habit":
            return r.memory.dismiss_habit(kwargs.get("signature", ""))
        return {"ok": True, "memories": r.memory.recall(query=kwargs.get("query", ""), category=kwargs.get("category", ""), app_scope=kwargs.get("app_scope", ""))}

    def timemachine_list(self) -> dict[str, Any]:
        res = self._try_daemon("GET", "/api/timemachine", timeout=5.0)
        return res or {"ok": True, "checkpoints": self._local().timemachine.list_checkpoints()}

    def timemachine_checkpoint_file(self, path: str, agent_id: str = "local-agent") -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/timemachine/checkpoint-file", {"path": path, "agent_id": agent_id}, timeout=15.0)
        return res or self._local().timemachine.checkpoint_file(path, agent_id=agent_id)

    def timemachine_undo(self, checkpoint_id: str = "") -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/timemachine/undo", {"checkpoint_id": checkpoint_id}, timeout=15.0)
        return res or self._local().timemachine.undo(checkpoint_id)

    def list_replays(self) -> dict[str, Any]:
        res = self._try_daemon("GET", "/api/replays", timeout=5.0)
        return res or {"ok": True, "player_url": f"{self.base_url}/replay", "sessions": self._local().flight_recorder.list_sessions()}

    def privacy_ledger(self) -> dict[str, Any]:
        res = self._try_daemon("GET", "/api/privacy", timeout=5.0)
        return res or {"ok": True, **self._local().taint.privacy_ledger()}

    def jobs_list(self, status: str = "") -> dict[str, Any]:
        q = f"?status={status}" if status else ""
        res = self._try_daemon("GET", f"/api/jobs{q}", timeout=5.0)
        return res or {"ok": True, "jobs": self._local().durable.list_jobs(status=status)}

    def jobs_op(self, **kwargs: Any) -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/jobs", kwargs, timeout=30.0)
        if res is not None:
            return res
        act = kwargs.get("action", "create")
        d = self._local().durable
        if act == "create":
            return {"ok": True, "job": d.create_job(
                title=kwargs.get("title", ""),
                goal=kwargs.get("goal", ""),
                watcher_kind=kwargs.get("watcher_kind", "after_seconds"),
                watcher_config=kwargs.get("watcher_config"),
                checkpoint=kwargs.get("checkpoint"),
                playbook_name=kwargs.get("playbook_name", ""),
                playbook_vars=kwargs.get("playbook_vars"),
            )}
        if act == "checkpoint":
            return {"ok": True, "job": d.save_checkpoint(kwargs.get("job_id", ""), kwargs.get("checkpoint") or {})}
        return d.cancel_job(kwargs.get("job_id", ""))

    def shadow_web(self, urls: list[str], js_expr: str = "", wait_ms: int = 650, max_workers: int = 12) -> dict[str, Any]:
        payload = {"urls": urls, "js_expr": js_expr, "wait_ms": wait_ms, "max_workers": max_workers}
        res = self._try_daemon("POST", "/api/shadow-web", payload, timeout=60.0)
        return res or self._local().shadow_web.run_parallel(urls, js_expr=js_expr, wait_ms=wait_ms, max_workers=max_workers)

    def mobile_op(self, **kwargs: Any) -> dict[str, Any]:
        res = self._try_daemon("POST", "/api/mobile", kwargs, timeout=25.0)
        if res is not None:
            return res
        m = self._local().mobile
        act = kwargs.get("action", "status")
        if act == "iphone_open":
            return m.iphone_open()
        if act == "iphone_snapshot":
            return m.iphone_snapshot(som=bool(kwargs.get("som", True)))
        if act == "iphone_key":
            return m.iphone_action(kwargs.get("key", "home"))
        if act == "android":
            return m.android_act(kwargs.get("cmd_kind", "tap"), int(kwargs.get("x", 0)), int(kwargs.get("y", 0)), kwargs.get("text", ""), kwargs.get("device_id", ""))
        return m.status()


def build_macos_daemon_app(bundle_path: Path = APP_BUNDLE_PATH) -> dict[str, Any]:
    """Compile native `InvisibleHandDaemon.app` embedding Python C-API `Py_BytesMain`.

    Because the Mach-O main executable inside `InvisibleHandDaemon.app` embeds libpython directly
    in-process (no child `python3` spawn), macOS TCC attributes Accessibility & Screen Recording
    directly to `InvisibleHandDaemon` (`com.hucheche.invisible-hand-daemon`)!
    """
    contents = bundle_path / "Contents"
    macos_dir = contents / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    exe_path = macos_dir / "InvisibleHandDaemon"

    include_dir = sysconfig.get_path("include") or ""
    libdir = sysconfig.get_config_var("LIBDIR") or ""
    py_prefix = sys.base_prefix
    extra_site_paths = [p for p in sys.path if "site-packages" in p]
    full_py_path = ":".join([str(PROJECT_ROOT), *extra_site_paths])

    c_src = f"""
#include <Python.h>
#include <stdlib.h>

int main(int argc, char **argv) {{
    setenv("PYTHONHOME", "{py_prefix}", 1);
    setenv("PYTHONPATH", "{full_py_path}", 1);
    setenv("PYTHONUTF8", "1", 1);
    char *py_argv[] = {{
        argv[0],
        "-m",
        "ihand.daemon",
        NULL
    }};
    return Py_BytesMain(3, py_argv);
}}
"""
    src_file = STATE_DIR / "daemon_entry.c"
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    src_file.write_text(c_src, encoding="utf-8")

    # Link against framework if using Python.framework, otherwise -lpython3.x
    compile_cmd = ["clang", "-O2", str(src_file), f"-I{include_dir}", "-o", str(exe_path)]
    if "Python.framework" in py_prefix:
        fw_root = str(Path(py_prefix).parents[2])  # e.g. /Library/Frameworks
        compile_cmd += [f"-F{fw_root}", "-framework", "Python", f"-Wl,-rpath,{fw_root}"]
    else:
        py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
        compile_cmd += [f"-L{libdir}", f"-l{py_ver}", f"-Wl,-rpath,{libdir}"]

    proc = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        return {"ok": False, "error": f"clang 编译失败: {proc.stderr.strip()}", "cmd": compile_cmd}

    resources_dir = contents / "Resources"
    resources_dir.mkdir(parents=True, exist_ok=True)
    icns_src = PROJECT_ROOT / "assets" / "AppIcon.icns"
    if icns_src.exists():
        import shutil
        shutil.copy2(icns_src, resources_dir / "AppIcon.icns")

    info_plist = {
        "CFBundleName": "InvisibleHandDaemon",
        "CFBundleDisplayName": "无形之手守护进程 (InvisibleHandDaemon)",
        "CFBundleIdentifier": "com.hucheche.invisible-hand-daemon",
        "CFBundleVersion": __version__,
        "CFBundleShortVersionString": __version__,
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "InvisibleHandDaemon",
        "CFBundleIconFile": "AppIcon",
        "LSUIElement": True,  # Menu-less background agent: no Dock icon clutter!
        "NSAppleEventsUsageDescription": "无形之手需要通过 Apple Events 控制目标应用与浏览器标签页。",
    }
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(info_plist, f)

    (bundle_path / "Icon\r").unlink(missing_ok=True)
    subprocess.run(["xattr", "-cr", str(bundle_path)], capture_output=True, timeout=10)
    sign_proc = subprocess.run(
        ["codesign", "--force", "--deep", "--sign", "-", str(bundle_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if sign_proc.returncode != 0:
        return {"ok": False, "error": f"codesign 签名失败: {sign_proc.stderr.strip()}"}
    return {"ok": True, "app_bundle": str(bundle_path), "executable": str(exe_path)}


def _read_bundle_short_version(bundle_path: Path) -> str:
    pl_path = bundle_path / "Contents" / "Info.plist"
    if not pl_path.exists():
        return ""
    try:
        with open(pl_path, "rb") as f:
            pl = plistlib.load(f)
        return str(pl.get("CFBundleShortVersionString") or pl.get("CFBundleVersion") or "")
    except Exception:
        return ""


def _live_daemon_holds_tcc_trust(bundle_path: Path) -> bool:
    """Return True ONLY when `bundle_path` is the live active `APP_BUNDLE_PATH` already holding macOS TCC AX trust."""
    try:
        if bundle_path.resolve() != APP_BUNDLE_PATH.resolve():
            return False
        cli = HandsClient(prefer_daemon=True)
        if not cli.daemon_alive():
            return False
        st = cli._try_daemon("GET", "/api/status", timeout=1.2) or {}
        return bool((st.get("doctor") or {}).get("ax_trusted_in_current_process"))
    except Exception:
        return False


def install_launch_agent(bundle_path: Path = APP_BUNDLE_PATH, *, force_rebuild: bool = False) -> dict[str, Any]:
    exe_path = bundle_path / "Contents" / "MacOS" / "InvisibleHandDaemon"
    cur_bundle_ver = _read_bundle_short_version(bundle_path)
    needs_build = (not exe_path.exists()) or force_rebuild
    tcc_preserved = False
    if not needs_build and cur_bundle_ver != __version__:
        if _live_daemon_holds_tcc_trust(bundle_path):
            # Preserve live ad-hoc CDHash so macOS Accessibility TCC permission is never silently invalidated!
            tcc_preserved = True
        else:
            needs_build = True

    if needs_build:
        res = build_macos_daemon_app(bundle_path)
        if not res.get("ok"):
            return res

    LAUNCH_AGENT_PLIST.parent.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = STATE_DIR / "handsd.log"

    plist_data = {
        "Label": "com.hucheche.invisible-hand-daemon",
        "ProgramArguments": [str(exe_path)],
        "BundleProgram": "Contents/MacOS/InvisibleHandDaemon",
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "WorkingDirectory": str(PROJECT_ROOT),
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "IHAND_PORT": str(DEFAULT_PORT),
        },
    }
    with open(LAUNCH_AGENT_PLIST, "wb") as f:
        plistlib.dump(plist_data, f)

    return {
        "ok": True,
        "plist": str(LAUNCH_AGENT_PLIST),
        "app_bundle": str(bundle_path),
        "executable": str(exe_path),
        "bundle_version": _read_bundle_short_version(bundle_path),
        "tcc_cdhash_preserved": tcc_preserved,
    }


def build_macos_console_app(bundle_path: Path = CONSOLE_APP_PATH) -> dict[str, Any]:
    """Compile native SwiftUI Phantom HUD + MenuBar app (`InvisibleHandConsole.app`)."""
    import shutil

    swift_src = PROJECT_ROOT / "ui" / "InvisibleHandConsole.swift"
    if not swift_src.exists():
        return {"ok": False, "error": f"找不到 SwiftUI 源码: {swift_src}"}

    contents = bundle_path / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)
    exe_path = macos_dir / "InvisibleHandConsole"

    cmd = [
        "swiftc",
        "-O",
        str(swift_src),
        "-framework",
        "SwiftUI",
        "-framework",
        "AppKit",
        "-framework",
        "Carbon",
        "-framework",
        "Combine",
        "-o",
        str(exe_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if proc.returncode != 0:
        return {"ok": False, "error": f"swiftc 编译失败:\n{proc.stderr.strip()}"}

    icns_src = PROJECT_ROOT / "assets" / "AppIcon.icns"
    png_src = PROJECT_ROOT / "assets" / "icon-256.png"
    if icns_src.exists():
        shutil.copy2(icns_src, res_dir / "AppIcon.icns")
    if png_src.exists():
        shutil.copy2(png_src, res_dir / "icon-256.png")

    info_plist = {
        "CFBundleName": "无形之手 Pro",
        "CFBundleDisplayName": "无形之手 Pro 控制台",
        "CFBundleIdentifier": "com.hucheche.invisible-hand-console",
        "CFBundleVersion": __version__,
        "CFBundleShortVersionString": __version__,
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "InvisibleHandConsole",
        "CFBundleIconFile": "AppIcon",
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(info_plist, f)

    # Remove any legacy Finder `Icon\r` resource-fork file & extended attributes BEFORE codesigning
    (bundle_path / "Icon\r").unlink(missing_ok=True)
    subprocess.run(["xattr", "-cr", str(bundle_path)], capture_output=True, timeout=10)
    sign_proc = subprocess.run(
        ["codesign", "--force", "--deep", "--sign", "-", str(bundle_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if sign_proc.returncode != 0:
        return {"ok": False, "error": f"codesign 签名失败: {sign_proc.stderr.strip()}"}
    verify_proc = subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", str(bundle_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if verify_proc.returncode != 0:
        return {"ok": False, "error": f"codesign 严格校验未通过: {verify_proc.stderr.strip()}"}

    # Register bundle icon cleanly via LaunchServices (`CFBundleIconFile = AppIcon`) — NEVER call `setIcon_forFile_` after codesign!
    lsreg = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
    if os.path.exists(lsreg):
        subprocess.run([lsreg, "-f", str(bundle_path)], capture_output=True, timeout=5)

    # Write LaunchAgent so Console HUD starts automatically on login too
    CONSOLE_LAUNCH_PLIST.parent.mkdir(parents=True, exist_ok=True)
    with open(CONSOLE_LAUNCH_PLIST, "wb") as f:
        plistlib.dump(
            {
                "Label": "com.hucheche.invisible-hand-console",
                "ProgramArguments": [str(exe_path)],
                "BundleProgram": "Contents/MacOS/InvisibleHandConsole",
                "RunAtLoad": True,
                "KeepAlive": False,
            },
            f,
        )

    return {"ok": True, "console_app": str(bundle_path), "executable": str(exe_path)}


def ensure_console_app_running() -> bool:
    exe_path = CONSOLE_APP_PATH / "Contents" / "MacOS" / "InvisibleHandConsole"
    if not exe_path.exists():
        res = build_macos_console_app(CONSOLE_APP_PATH)
        if not res.get("ok"):
            return False
    chk = subprocess.run(["pgrep", "-x", "InvisibleHandConsole"], capture_output=True, text=True)
    if chk.returncode != 0:
        subprocess.run(["open", "-g", "-a", str(CONSOLE_APP_PATH)], capture_output=True, text=True, timeout=10)
    return True


def start_daemon_background() -> dict[str, Any]:
    client = HandsClient()
    if client.daemon_alive():
        ensure_console_app_running()
        return {"ok": True, "already_running": True, "console_app": str(CONSOLE_APP_PATH), "status": client.status()}

    exe_path = APP_BUNDLE_PATH / "Contents" / "MacOS" / "InvisibleHandDaemon"
    if not exe_path.exists():
        build_macos_daemon_app(APP_BUNDLE_PATH)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if APP_BUNDLE_PATH.exists() and exe_path.exists():
        # Launch via macOS LaunchServices (`open -g -a`) so TCC attributes responsibility
        # to InvisibleHandDaemon.app itself rather than whichever agent/IDE spawned the CLI!
        subprocess.run(["open", "-g", "-a", str(APP_BUNDLE_PATH)], capture_output=True, text=True, timeout=10)
    else:
        log_f = open(STATE_DIR / "handsd.log", "a", encoding="utf-8")
        env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}
        subprocess.Popen([sys.executable, "-m", "ihand.daemon"], stdout=log_f, stderr=log_f, start_new_session=True, env=env)

    for _ in range(25):
        if client.daemon_alive():
            ensure_console_app_running()
            return {
                "ok": True,
                "started": True,
                "console_url": f"http://{DEFAULT_HOST}:{DEFAULT_PORT}",
                "app_bundle": str(APP_BUNDLE_PATH),
                "console_app": str(CONSOLE_APP_PATH),
                "status": client.status(),
            }
        time.sleep(0.15)
    return {"ok": False, "error": f"handsd 启动超时，请查看日志 {STATE_DIR / 'handsd.log'}"}


def stop_daemon() -> dict[str, Any]:
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.3)
            PID_FILE.unlink(missing_ok=True)
            return {"ok": True, "stopped_pid": pid}
        except ProcessLookupError:
            PID_FILE.unlink(missing_ok=True)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    return {"ok": True, "message": "handsd 未在运行"}
