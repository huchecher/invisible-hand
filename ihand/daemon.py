"""handsd v5.0 — Autonomous Digital Twin Daemon (`127.0.0.1:17880`).

Integrates all 6 v5.0 pillars on top of v4.1:
1. Layer-0 `IntentHand` (`/api/intent`) — `sdef` dictionary discovery, `Shortcuts`, and <25ms native intents.
2. Prompt Injection & Outbound Taint Exfiltration Firewall (`immunity.py` + `/api/privacy`).
3. 3-Layer Reversible TimeMachine & Visual Flight Recorder (`/replay`, `/api/replays`, `/api/timemachine/*`).
4. SQLite Personal Memory Graph, Taste Profile & Proactive Habit Sniffer (`/api/memory/*`).
5. Crash-Safe Multi-Day Durable Jobs & Background Event Watchers (`/api/jobs/*` + background watcher loop).
6. Parallel Headless `ShadowWebPool` (`/api/shadow-web`) & `MobileHand` iPhone Mirroring (`/api/mobile`).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from . import __version__
from .concurrency import MultiAgentCoordinator, list_cg_windows
from .diff import compute_ui_diff
from .playbooks import Playbook, PlaybookStore
from .profiles import list_app_profiles
from .protocol import ActionKind, ActionRequest, TargetKind
from .recorder import TeachRecorder
from .remote_notify import RemoteApprovalNotifier
from .router import Router

DEFAULT_HOST = os.environ.get("IHAND_BIND_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("IHAND_PORT", "17880"))
STATE_DIR = Path(os.environ.get("IHAND_STATE_DIR", str(Path.home() / ".invisible-hand")))
TOKEN_FILE = STATE_DIR / "daemon.token"
PID_FILE = STATE_DIR / "handsd.pid"
STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"
STATIC_REPLAY = Path(__file__).resolve().parent / "static" / "replay.html"
ICON_PNG = Path(__file__).resolve().parents[1] / "assets" / "icon-256.png"


def ensure_daemon_token(state_dir: Path = STATE_DIR) -> str:
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(state_dir, 0o700)
    except OSError:
        pass
    tok_path = state_dir / "daemon.token"
    if tok_path.exists():
        tok = tok_path.read_text(encoding="utf-8").strip()
        if len(tok) >= 24:
            return tok
    tok = secrets.token_urlsafe(32)
    fd = os.open(str(tok_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok + "\n")
    return tok


class SnapshotPayload(BaseModel):
    target: str = "auto"
    app_name: str = ""
    window_id: int = 0
    window_title: str = ""
    background: bool = False
    url: str = ""
    surface: str = "window"
    skeleton: bool = False
    root_ref: str = ""
    interactive_only: bool = False
    smart_prune: bool = True
    som: bool = False
    max_elements: int = Field(default=300, ge=1, le=5000)
    agent_id: str = "local-agent"


class ActPayload(BaseModel):
    kind: str
    target: str = "auto"
    app_name: str = ""
    window_id: int = 0
    window_title: str = ""
    background: bool = False
    ref: str = ""
    to_ref: str = ""
    name: str = ""
    role: str = ""
    text: str = ""
    file_path: str = ""
    key: str = ""
    menu_path: list[str] = Field(default_factory=list)
    direction: str = "down"
    amount: int = 3
    x: float | None = None
    y: float | None = None
    to_x: float | None = None
    to_y: float | None = None
    coord_space: str = "points"
    snap_back: bool = True
    hold_ms: int = 45
    url: str = ""
    profile: str = ""
    force_profile: bool = False
    dry_run: bool = False
    headed: bool = False
    verify: bool = True
    wait_for_approval: bool = True
    approval_token: str = ""
    agent_id: str = "local-agent"


class BatchPayload(BaseModel):
    steps: list[ActPayload]
    app_name: str = ""
    verify_at_end: bool = True
    agent_id: str = "local-agent"


class ApprovalDecisionPayload(BaseModel):
    approve: bool


class PanicPayload(BaseModel):
    locked: bool


class ProfilePayload(BaseModel):
    profile: str
    delay_scale: float | None = None


class RecorderStartPayload(BaseModel):
    name: str = ""


class RecorderStopPayload(BaseModel):
    name: str = ""
    description: str = ""


class PlaybookSavePayload(BaseModel):
    name: str
    description: str = ""
    app_name: str = ""
    variables: list[str] = Field(default_factory=list)
    steps: list[dict[str, Any]]


class PlaybookRunPayload(BaseModel):
    variables: dict[str, str] = Field(default_factory=dict)
    verify_at_end: bool = True
    agent_id: str = "playbook-runner"


class RemoteConfigPayload(BaseModel):
    webhook_url: str
    webhook_kind: str = "auto"
    callback_base_url: str = ""


class PinWindowPayload(BaseModel):
    agent_id: str = "local-agent"
    app_name: str = ""
    window_id: int = 0
    window_title: str = ""
    background: bool = True
    strict: bool = False


class IntentPayload(BaseModel):
    action: str                # "builtin" | "inspect_sdef" | "list_shortcuts" | "run_shortcut"
    intent: str = ""
    app_name: str = ""
    shortcut_name: str = ""
    input_text: str = ""
    input_path: str = ""
    params: dict[str, Any] = Field(default_factory=dict)


class UndoPayload(BaseModel):
    checkpoint_id: str = ""


class FileCheckpointPayload(BaseModel):
    path: str
    agent_id: str = "local-agent"


class MemoryPayload(BaseModel):
    action: str                # "remember" | "recall" | "forget" | "preflight" | "habits" | "dismiss_habit"
    category: str = "preference"
    key: str = ""
    value: str = ""
    query: str = ""
    goal: str = ""
    app_scope: str = ""
    signature: str = ""


class DurableJobPayload(BaseModel):
    action: str = "create"     # "create" | "checkpoint" | "cancel" | "tick"
    job_id: str = ""
    title: str = ""
    goal: str = ""
    watcher_kind: str = "after_seconds"
    watcher_config: dict[str, Any] = Field(default_factory=dict)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    playbook_name: str = ""
    playbook_vars: dict[str, str] = Field(default_factory=dict)


class ShadowWebPayload(BaseModel):
    urls: list[str]
    js_expr: str = ""
    wait_ms: int = 650
    max_workers: int = 12


class MobilePayload(BaseModel):
    action: str                # "status" | "iphone_open" | "iphone_snapshot" | "iphone_key" | "android"
    key: str = "home"
    som: bool = True
    cmd_kind: str = "tap"
    x: int = 0
    y: int = 0
    text: str = ""
    device_id: str = ""


def create_app(state_dir: Path = STATE_DIR) -> FastAPI:
    expected_token = ensure_daemon_token(state_dir)
    router = Router(profile="brisk", dry_run=False, state_dir=state_dir)
    playbook_store = PlaybookStore(state_dir=state_dir)
    recorder = TeachRecorder(playbook_store)
    coordinator = MultiAgentCoordinator()

    @asynccontextmanager
    async def lifespan(app_inst: FastAPI) -> AsyncIterator[None]:
        stop_ev = asyncio.Event()

        async def _durable_watcher_loop() -> None:
            # 0.25s after startup: immediately resume any crash-interrupted `running` jobs (`P1-02`/`P1-03`),
            # then poll `waiting` watchers every 2.8s (<3.2s auto-wake while never preempting immediate manual `tick`s)
            try:
                await asyncio.wait_for(stop_ev.wait(), timeout=0.25)
            except asyncio.TimeoutError:
                pass
            if not stop_ev.is_set():
                try:
                    await _tick_durable_jobs(recover_only=True)
                except Exception:
                    pass
            while not stop_ev.is_set():
                try:
                    await asyncio.wait_for(stop_ev.wait(), timeout=2.8)
                except asyncio.TimeoutError:
                    pass
                if stop_ev.is_set():
                    break
                try:
                    await _tick_durable_jobs()
                except Exception:
                    pass

        task = asyncio.create_task(_durable_watcher_loop())
        try:
            yield
        finally:
            stop_ev.set()
            task.cancel()
            router.shadow_web.shutdown()
            my_pid = str(os.getpid())
            for cand_pid_file in {PID_FILE, state_dir / "handsd.pid"}:
                try:
                    if cand_pid_file.exists() and cand_pid_file.read_text(encoding="utf-8").strip() == my_pid:
                        cand_pid_file.unlink(missing_ok=True)
                except Exception:
                    pass

    app = FastAPI(title=f"无形之手 Pro · handsd v{__version__}", version=__version__, lifespan=lifespan)
    app.state.router = router
    app.state.playbook_store = playbook_store
    app.state.recorder = recorder
    app.state.coordinator = coordinator
    app.state.token = expected_token
    app.state.approval_events: dict[str, asyncio.Event] = {}
    app.state.active_task: dict[str, Any] | None = None
    app.state.last_work_finished_at: float = 0.0
    app.state.last_work_summary: str = ""

    async def _tick_durable_jobs(*, recover_only: bool = False) -> list[dict[str, Any]]:
        def _probe_win_text(app_n: str) -> str:
            r = router.snapshot(app_name=app_n, background=True, max_elements=80, agent_id="durable-watcher")
            if r.snapshot:
                return f"{r.snapshot.get('title', '')} {r.snapshot.get('compact_text', '')}"
            return ""

        due = await asyncio.to_thread(router.durable.check_due_jobs, _probe_win_text, recover_only=recover_only)
        triggered: list[dict[str, Any]] = []
        for job, ev_info in due:
            jid = job["job_id"]
            recovered = bool(job.get("_recovered_from_crash"))
            # P1-01: If a queued claimed job was paused before its turn started, execute ZERO steps!
            if router.durable.is_cancelled(jid):
                router.durable.record_paused_outcome(
                    jid,
                    {
                        "event": ev_info,
                        "completed_steps": 0,
                        "message": "任务在排队阶段已暂停，未下发任何动作",
                    },
                )
                continue
            try:
                pb_name = job.get("playbook_name", "")
                if pb_name:
                    pb_vars = dict(job.get("playbook_vars") or {})
                    if ev_info.get("first_file"):
                        pb_vars.setdefault("file_path", ev_info["first_file"])
                    pb, steps, err = playbook_store.render_steps(pb_name, pb_vars)
                    if not err and pb and steps:
                        act_steps = [ActPayload.model_validate(s) for s in steps]
                        res = await _execute_batch_internal(
                            BatchPayload(
                                steps=act_steps,
                                app_name=pb.app_name,
                                verify_at_end=True,
                                agent_id=f"durable:{jid}",
                            ),
                            durable_job_id=jid,
                            recovered_from_crash=recovered,
                        )
                        if res.get("code") == "JOB_PAUSED" or router.durable.is_cancelled(jid):
                            router.durable.record_paused_outcome(
                                jid,
                                {
                                    "event": ev_info,
                                    "completed_steps": res.get("completed_steps", 0),
                                    "playbook_result": res,
                                },
                            )
                            continue
                        outcome_payload: dict[str, Any] = {"event": ev_info, "playbook_result": res}
                        if res.get("recovery"):
                            outcome_payload["recovery"] = res["recovery"]
                        router.durable.complete_job(jid, outcome_payload, failed=not res.get("ok"))
                    else:
                        router.durable.complete_job(jid, {"event": ev_info, "error": err or "剧本不存在或为空"}, failed=True)
                else:
                    outcome_simple: dict[str, Any] = {"event": ev_info, "woke_at": time.time()}
                    if recovered:
                        outcome_simple["recovery"] = {"recovered_from_crash": True}
                    router.durable.complete_job(jid, outcome_simple)

                if not router.durable.is_cancelled(jid):
                    router.system.send_notification(
                        f"长任务已唤醒：{job['title']}",
                        f"触发条件已满足 ({ev_info.get('matched')})",
                    )
                    triggered.append({"job_id": jid, "title": job["title"], "event": ev_info})
            except Exception as exc:
                if router.durable.is_cancelled(jid):
                    router.durable.record_paused_outcome(jid, {"event": ev_info, "error": str(exc)})
                else:
                    router.durable.complete_job(jid, {"event": ev_info, "error": str(exc)}, failed=True)
        return triggered

    def verify_auth(request: Request) -> None:
        host = request.headers.get("host", "")
        if host and not (host.startswith("127.0.0.1") or host.startswith("localhost")):
            raise HTTPException(status_code=403, detail="仅允许本机回环访问")
        origin = request.headers.get("origin", "")
        if origin and origin not in (
            f"http://127.0.0.1:{DEFAULT_PORT}",
            f"http://localhost:{DEFAULT_PORT}",
        ):
            raise HTTPException(status_code=403, detail="拒绝跨源请求 (CSRF 防护)")

        header_tok = request.headers.get("x-ihand-token", "")
        cookie_tok = request.cookies.get("ihand_session", "")
        provided = header_tok or cookie_tok
        if not provided or not hmac.compare_digest(provided, app.state.token):
            raise HTTPException(status_code=401, detail="缺少或无效的本机鉴权令牌 (~/.invisible-hand/daemon.token)")

    def _serve_html_with_session(path: Path, request: Request) -> Response:
        host = request.headers.get("host", "")
        if host and not (host.startswith("127.0.0.1") or host.startswith("localhost")):
            raise HTTPException(status_code=403, detail="仅允许本机访问")
        html = path.read_text(encoding="utf-8")
        resp = HTMLResponse(content=html)
        resp.set_cookie(key="ihand_session", value=app.state.token, httponly=True, samesite="strict")
        return resp

    @app.get("/", response_class=HTMLResponse)
    def web_console(request: Request) -> Response:
        return _serve_html_with_session(STATIC_INDEX, request)

    @app.get("/replay", response_class=HTMLResponse)
    def web_replay_player(request: Request) -> Response:
        return _serve_html_with_session(STATIC_REPLAY, request)

    @app.get("/icon.png")
    def app_icon() -> Response:
        if ICON_PNG.exists():
            return FileResponse(ICON_PNG, media_type="image/png")
        raise HTTPException(status_code=404, detail="Icon not found")

    @app.get("/api/ping")
    def ping() -> dict[str, Any]:
        return {"ok": True, "service": "handsd", "version": __version__, "pid": os.getpid()}

    @app.get("/api/status", dependencies=[Depends(verify_auth)])
    def api_status() -> dict[str, Any]:
        st = router.status()
        st["profile"] = router.humanizer.profile
        st["daemon_pid"] = os.getpid()
        st["version"] = __version__
        st["recorder"] = recorder.status()
        st["playbook_count"] = len(playbook_store.list_all())
        st["concurrency"] = coordinator.status_summary()
        st["replay_url"] = f"http://127.0.0.1:{DEFAULT_PORT}/replay"
        return st

    @app.get("/api/ui-state", dependencies=[Depends(verify_auth)])
    def api_ui_state() -> dict[str, Any]:
        pending = router.safety.list_approvals(pending_only=True)
        ax_ok, _ = router.ax.available()
        web_ok, _ = router.web.available()
        vis_ok, _ = router.vision.available()
        rec_st = recorder.status()
        undo_avail = any(not c["undone"] for c in router.timemachine.list_checkpoints(limit=10))
        suggestions = router.memory.get_proactive_suggestions()

        now = time.monotonic()
        elapsed_since_work = (now - app.state.last_work_finished_at) if app.state.last_work_finished_at > 0 else 9999.0
        recently_working = elapsed_since_work < 1.4
        just_completed = (1.4 <= elapsed_since_work < 8.0) and bool(app.state.last_work_summary)
        pinned_names = " · ".join(sorted({p.app_name for p in coordinator.pins.values() if p.app_name}))

        if router.panic_locked:
            light = "panic"
            light_label = "全局急停已锁定"
            capsule_label = "已急停锁定"
        elif pending:
            light = "waiting_approval"
            light_label = f"等待人工裁决 · {len(pending)} 项挂起"
            capsule_label = f"待裁决 · {len(pending)}"
        elif rec_st["recording"]:
            light = "recording"
            light_label = f"示教录制中 · 已捕获 {rec_st['step_count']} 步"
            capsule_label = f"录制中 · {rec_st['step_count']} 步"
        elif app.state.active_task is not None or recently_working:
            light = "working"
            summary = (
                app.state.active_task["summary"]
                if app.state.active_task is not None
                else app.state.last_work_summary
            )
            light_label = f"正在执行 · {summary}"
            capsule_label = summary
        elif not ax_ok:
            light = "permission_needed"
            light_label = "需授予辅助功能权限"
            capsule_label = "待系统授权"
        elif just_completed:
            light = "completed"
            light_label = f"已完成 · {app.state.last_work_summary}"
            capsule_label = f"已完成 · {app.state.last_work_summary}"
        elif pinned_names:
            light = "pinned"
            light_label = f"后台透视锁窗 · {pinned_names}"
            capsule_label = f"锁窗 · {pinned_names}"
        else:
            light = "ready"
            light_label = "静默巡航待命 · 零光标干扰"
            capsule_label = "静默待命"

        # Gather lightweight live deck telemetry (<0.4ms in-memory/SQLite read)
        all_pbs = [p for p in playbook_store.list_all() if p.get("step_count", 0) > 0]
        pb_preview = [
            {
                "name": p["name"],
                "description": p.get("description", ""),
                "app_name": p.get("app_name", ""),
                "step_count": p.get("step_count", 0),
                "has_vars": len(p.get("variables") or []) > 0,
            }
            for p in all_pbs[:6]
        ]

        sessions = router.flight_recorder.list_sessions(limit=1)
        latest_replay = None
        if sessions:
            s_full = router.flight_recorder.get_session(sessions[0]["session_id"])
            if s_full:
                latest_replay = {
                    "session_id": s_full.get("session_id", ""),
                    "primary_app": s_full.get("primary_app", "桌面"),
                    "started_at": s_full.get("started_at", ""),
                    "steps": (s_full.get("steps") or [])[-12:],
                }

        priv = router.taint.privacy_ledger(limit=5)
        raw_apps = priv.get("apps_observed_today") or []
        apps_touched = ["桌面视觉层" if a == "Screen" else a for a in raw_apps if a]
        mems = [
            {
                "category": m["category"],
                "key": m["key"],
                "value": m["value"][:42],
                "hit_count": m.get("hit_count", 0),
            }
            for m in router.memory.list_all()[:4]
        ]

        return {
            "ok": True,
            "version": __version__,
            "state_light": light,
            "state_label": light_label,
            "capsule_label": capsule_label,
            "pinned_apps": pinned_names,
            "panic_locked": router.panic_locked,
            "profile": router.humanizer.profile,
            "delay_scale": round(router.humanizer.delay_scale, 2),
            "hands": {"ax": ax_ok, "web": web_ok, "vision": vis_ok, "mcp": True},
            "budget": {
                "steps_used": router.humanizer._steps,
                "max_steps": router.humanizer.max_steps,
            },
            "recorder": rec_st,
            "undo_available": undo_avail,
            "proactive_suggestion": suggestions[0] if suggestions else None,
            "playbook_count": len(all_pbs),
            "playbooks_preview": pb_preview,
            "latest_replay": latest_replay,
            "trust_summary": {
                "apps_touched": apps_touched,
                "active_taints": len(priv.get("active_taint_guards") or []),
                "memories": mems,
            },
            "pending_approvals": pending,
            "recent_audit": router.safety.read_recent_audit(limit=4),
        }

    @app.post("/api/profile", dependencies=[Depends(verify_auth)])
    def api_set_profile(body: ProfilePayload) -> dict[str, Any]:
        from .humanizer import PROFILES

        if body.profile not in PROFILES:
            raise HTTPException(status_code=400, detail=f"未知档位: {body.profile}")
        router.humanizer.profile = body.profile
        if body.delay_scale is not None:
            router.humanizer.delay_scale = max(0.0, min(3.0, float(body.delay_scale)))
        router.safety.write_audit(
            "profile_changed",
            {"profile": body.profile, "delay_scale": router.humanizer.delay_scale},
        )
        return {"ok": True, "profile": router.humanizer.profile, "delay_scale": router.humanizer.delay_scale}

    @app.get("/api/apps", dependencies=[Depends(verify_auth)])
    def api_apps(query: str = "", include_background: bool = False) -> dict[str, Any]:
        apps = router.ax.list_apps(query=query, include_background=include_background)
        return {"ok": True, "count": len(apps), "apps": apps}

    @app.get("/api/windows", dependencies=[Depends(verify_auth)])
    def api_windows(app_name: str = "", title: str = "", on_screen_only: bool = False) -> dict[str, Any]:
        wins = list_cg_windows(app_name=app_name, title_contains=title, on_screen_only=on_screen_only)
        return {"ok": True, "count": len(wins), "windows": wins}

    @app.get("/api/pins", dependencies=[Depends(verify_auth)])
    def api_pins_list() -> dict[str, Any]:
        return {"ok": True, **coordinator.status_summary()}

    @app.post("/api/pins", dependencies=[Depends(verify_auth)])
    def api_pin_set(body: PinWindowPayload) -> dict[str, Any]:
        res = coordinator.pin_window(
            agent_id=body.agent_id,
            app_name=body.app_name,
            window_id=body.window_id,
            window_title=body.window_title,
            background=body.background,
            strict=body.strict,
        )
        router.safety.write_audit("window_pinned", {"agent": body.agent_id, "ok": res.get("ok"), "app": body.app_name})
        return res

    @app.delete("/api/pins/{agent_id}", dependencies=[Depends(verify_auth)])
    def api_pin_delete(agent_id: str) -> dict[str, Any]:
        return coordinator.unpin_window(agent_id)

    @app.get("/api/profiles", dependencies=[Depends(verify_auth)])
    def api_profiles() -> dict[str, Any]:
        return {"ok": True, "profiles": list_app_profiles()}

    @app.post("/api/snapshot", dependencies=[Depends(verify_auth)])
    def api_snapshot(body: SnapshotPayload) -> dict[str, Any]:
        try:
            kind = TargetKind(body.target)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"未知 target: {body.target}")

        app_name = body.app_name
        win_id = body.window_id
        win_title = body.window_title
        bg = body.background

        pin = coordinator.get_pin(body.agent_id)
        if pin is not None:
            if pin.strict and app_name and coordinator.normalize_app_key(app_name) != coordinator.normalize_app_key(pin.app_name):
                return {
                    "ok": False,
                    "code": "PIN_VIOLATION",
                    "message": f"智能体 {body.agent_id!r} 已严格锁定在「{pin.app_name}」，拒绝跨应用观察「{app_name}」",
                }
            if not app_name or coordinator.normalize_app_key(app_name) == coordinator.normalize_app_key(pin.app_name):
                app_name = app_name or pin.app_name
                win_id = win_id or pin.window_id
                win_title = win_title or pin.window_title
                bg = bg or pin.background

        res = router.snapshot(
            target=kind,
            app_name=app_name,
            window_id=win_id,
            window_title=win_title,
            background=bg,
            url=body.url,
            surface=body.surface,
            skeleton=body.skeleton,
            root_ref=body.root_ref,
            interactive_only=body.interactive_only,
            smart_prune=body.smart_prune,
            som=body.som,
            max_elements=body.max_elements,
            agent_id=body.agent_id,
        )
        return res.to_envelope()

    async def _execute_act_internal(body: ActPayload, *, abort_check: Any = None) -> dict[str, Any]:
        if callable(abort_check) and abort_check():
            return {
                "ok": False,
                "hand": "router",
                "code": "JOB_PAUSED",
                "safety_level": "L1",
                "message": "任务已收到暂停指令，后续动作未下发执行",
                "disposition": {"delivery": "not_delivered", "retry": "safe", "reason": "job_paused"},
                "timing_ms": 0,
            }
        try:
            ak = ActionKind(body.kind)
            tk = TargetKind(body.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        app_name = body.app_name
        win_id = body.window_id
        win_title = body.window_title
        bg = body.background

        pin = coordinator.get_pin(body.agent_id)
        if pin is not None:
            if pin.strict and app_name and coordinator.normalize_app_key(app_name) != coordinator.normalize_app_key(pin.app_name):
                return {
                    "ok": False,
                    "code": "PIN_VIOLATION",
                    "message": f"智能体 {body.agent_id!r} 已严格锁定在「{pin.app_name}」，拒绝操作其它应用「{app_name}」",
                }
            if not app_name or coordinator.normalize_app_key(app_name) == coordinator.normalize_app_key(pin.app_name):
                app_name = app_name or pin.app_name
                win_id = win_id or pin.window_id
                win_title = win_title or pin.window_title
                bg = bg or pin.background

        lock_app = app_name
        if not lock_app and body.ref:
            rec_peek, _, _ = router.store.resolve_ref(body.ref)
            if rec_peek is not None and rec_peek.app_name:
                lock_app = rec_peek.app_name

        effective_profile = (
            body.profile if (body.force_profile and body.profile) else router.humanizer.profile
        )
        req = ActionRequest(
            kind=ak,
            target=tk,
            app_name=app_name,
            window_id=win_id,
            window_title=win_title,
            background=bg,
            ref=body.ref,
            to_ref=body.to_ref,
            name=body.name,
            role=body.role,
            text=body.text,
            file_path=body.file_path,
            key=body.key,
            menu_path=body.menu_path,
            direction=body.direction,
            amount=body.amount,
            x=body.x,
            y=body.y,
            to_x=body.to_x,
            to_y=body.to_y,
            coord_space=body.coord_space,
            snap_back=body.snap_back,
            hold_ms=body.hold_ms,
            url=body.url,
            profile=effective_profile,
            dry_run=body.dry_run,
            headed=body.headed,
            verify=body.verify,
            approval_token=body.approval_token,
            agent_id=body.agent_id,
        )

        summary_txt = f"[{body.agent_id}] {lock_app or '桌面'} · {body.kind}"
        app.state.active_task = {"agent": body.agent_id, "summary": summary_txt}
        try:
            async with coordinator.guard_action(
                agent_id=body.agent_id, app_name=lock_app, kind=ak, background=bg
            ) as lock_meta:
                if callable(abort_check) and abort_check():
                    return {
                        "ok": False,
                        "hand": "router",
                        "code": "JOB_PAUSED",
                        "safety_level": "L1",
                        "message": "任务在排队等待锁期间收到暂停指令，已拦截执行",
                        "disposition": {"delivery": "not_delivered", "retry": "safe", "reason": "job_paused"},
                        "timing_ms": 0,
                    }
                res = await asyncio.to_thread(
                    router.execute,
                    req,
                    secret_token=app.state.token,
                    abort_check=abort_check,
                )
                if lock_meta.get("waited_ms", 0) >= 15:
                    res.log.insert(0, f"多智能体防冲突排队等待 {lock_meta['waited_ms']}ms")

            if (
                not res.ok
                and res.code == "APPROVAL_REQUIRED"
                and res.approval_id
                and body.wait_for_approval
            ):
                apr_id = res.approval_id
                ev = asyncio.Event()
                app.state.approval_events[apr_id] = ev
                try:
                    await asyncio.wait_for(ev.wait(), timeout=600.0)
                except asyncio.TimeoutError:
                    router.safety.decide(apr_id, approve=False)
                    return {
                        **res.to_envelope(),
                        "code": "APPROVAL_TIMEOUT",
                        "message": f"审批单 {apr_id} 超时 10 分钟未确认，已自动拒绝执行",
                    }
                finally:
                    app.state.approval_events.pop(apr_id, None)

                item = router.safety.approvals.get(apr_id)
                if item is None or item.status != "approved" or not item.approval_token:
                    return {
                        **res.to_envelope(),
                        "code": "APPROVAL_REJECTED",
                        "needs_human": "",
                        "message": f"用户在安全护盾中拒绝了动作（单号 {apr_id}），已安全终止",
                    }

                req.approval_token = item.approval_token
                app.state.active_task = {"agent": body.agent_id, "summary": f"已放行 · {summary_txt}"}
                async with coordinator.guard_action(
                    agent_id=body.agent_id, app_name=lock_app, kind=ak, background=bg
                ):
                    res = await asyncio.to_thread(
                        router.execute,
                        req,
                        secret_token=app.state.token,
                        abort_check=abort_check,
                    )

            return res.to_envelope()
        finally:
            app.state.last_work_summary = summary_txt
            app.state.last_work_finished_at = time.monotonic()
            app.state.active_task = None

    @app.post("/api/act", dependencies=[Depends(verify_auth)])
    async def api_act(body: ActPayload) -> dict[str, Any]:
        return await _execute_act_internal(body)

    async def _execute_batch_internal(
        body: BatchPayload,
        *,
        durable_job_id: str = "",
        recovered_from_crash: bool = False,
    ) -> dict[str, Any]:
        if not body.steps:
            raise HTTPException(status_code=400, detail="steps 不能为空")
        t0 = time.monotonic()
        results: list[dict[str, Any]] = []
        last_app = body.app_name
        baseline_rec = router.store.latest_for_app(last_app) if last_app else None
        baseline_dict = baseline_rec.to_public_dict(compact=True) if baseline_rec else None

        abort_fn = (lambda: router.durable.is_cancelled(durable_job_id)) if durable_job_id else None
        start_idx = 0
        recovery_meta: dict[str, Any] | None = None

        if durable_job_id:
            done_steps, inflight_nums = router.durable.get_recorded_steps(durable_job_id)
            agent_audits = router.safety.read_agent_action_audits(f"durable:{durable_job_id}")
            # Reconcile any step that already wrote `audit.jsonl` right before SIGKILL hit SQLite `record_step_done`!
            if len(agent_audits) > len(done_steps):
                for s_i in range(len(done_steps), min(len(body.steps), len(agent_audits))):
                    aud = agent_audits[s_i]
                    rec_entry = {
                        "step": s_i + 1,
                        "kind": aud.get("kind", body.steps[s_i].kind),
                        "ok": bool(aud.get("ok", True)),
                        "code": aud.get("code", "OK"),
                        "message": f"[崩溃恢复·审计已确认] {aud.get('action', '')}",
                        "disposition": {
                            "delivery": aud.get("delivery", "delivered_verified"),
                            "retry": "inspect_first",
                        },
                        "recovered_from_audit": True,
                    }
                    router.durable.record_step_done(durable_job_id, s_i + 1, rec_entry)
                    done_steps.append(rec_entry)

            results = list(done_steps)
            start_idx = len(results)
            if recovered_from_crash or start_idx > 0 or inflight_nums:
                recovery_meta = {
                    "recovered_from_crash": True,
                    "pre_crash_completed_steps": start_idx,
                    "resumed_from_step": min(start_idx + 1, len(body.steps)),
                    "inflight_steps_inspected": inflight_nums,
                }
                # If a real side-effecting step was in-flight without an audit record yet, inspect target state first!
                if (start_idx + 1) in inflight_nums and start_idx < len(body.steps):
                    cand_step = body.steps[start_idx]
                    cand_app = cand_step.app_name or last_app
                    if not cand_step.dry_run and cand_step.kind in ("set_value", "type_text") and cand_app and cand_step.name:
                        snap_chk = router.snapshot(app_name=cand_app, background=True, max_elements=140, agent_id=body.agent_id)
                        els_chk = (snap_chk.snapshot or {}).get("elements") or []
                        matched_el = next((e for e in els_chk if e.get("name") == cand_step.name), None)
                        if matched_el is not None and str(matched_el.get("value") or "") == str(cand_step.text or ""):
                            already_entry = {
                                "step": start_idx + 1,
                                "kind": cand_step.kind,
                                "ok": True,
                                "code": "OK",
                                "message": f"[崩溃恢复·目标值已核实一致，免重发] {cand_step.name}",
                                "disposition": {"delivery": "already_in_state", "retry": "safe"},
                            }
                            router.durable.record_step_done(durable_job_id, start_idx + 1, already_entry)
                            results.append(already_entry)
                            start_idx += 1
                            recovery_meta["resumed_from_step"] = min(start_idx + 1, len(body.steps))

        for idx in range(start_idx, len(body.steps)):
            if abort_fn is not None and abort_fn():
                out_paused: dict[str, Any] = {
                    "ok": False,
                    "code": "JOB_PAUSED",
                    "paused": True,
                    "stopped_at_step": idx + 1,
                    "completed_steps": len(results),
                    "total_steps": len(body.steps),
                    "message": f"任务已暂停：已完成前 {len(results)}/{len(body.steps)} 步，后续步骤已停止下发",
                    "steps": results,
                    "timing_ms": int((time.monotonic() - t0) * 1000),
                }
                if recovery_meta:
                    out_paused["recovery"] = recovery_meta
                return out_paused

            step = body.steps[idx]
            if not step.app_name and last_app:
                step.app_name = last_app
            if step.app_name:
                last_app = step.app_name
                if baseline_dict is None:
                    r0 = router.store.latest_for_app(last_app)
                    baseline_dict = r0.to_public_dict(compact=True) if r0 else None
            step.agent_id = body.agent_id
            step.verify = False

            if durable_job_id:
                router.durable.record_step_inflight(durable_job_id, idx + 1, {"step": idx + 1, "kind": step.kind})

            step_res = await _execute_act_internal(step, abort_check=abort_fn)
            if step_res.get("code") == "JOB_PAUSED":
                out_paused2: dict[str, Any] = {
                    "ok": False,
                    "code": "JOB_PAUSED",
                    "paused": True,
                    "stopped_at_step": idx + 1,
                    "completed_steps": len(results),
                    "total_steps": len(body.steps),
                    "message": f"任务在第 {idx + 1} 步下发前收到暂停，已完成前 {len(results)}/{len(body.steps)} 步",
                    "steps": results,
                    "timing_ms": int((time.monotonic() - t0) * 1000),
                }
                if recovery_meta:
                    out_paused2["recovery"] = recovery_meta
                return out_paused2

            step_entry = {
                "step": idx + 1,
                "kind": step.kind,
                "ok": step_res.get("ok"),
                "code": step_res.get("code"),
                "message": step_res.get("message"),
                "disposition": step_res.get("disposition"),
            }
            results.append(step_entry)
            if durable_job_id:
                router.durable.record_step_done(durable_job_id, idx + 1, step_entry)

            delivery = (step_res.get("disposition") or {}).get("delivery", "")
            if not step_res.get("ok") or delivery == "uncertain":
                diag = router.snapshot(app_name=last_app, max_elements=140, agent_id=body.agent_id).to_envelope() if last_app else {}
                post_s = diag.get("snapshot")
                out_fail: dict[str, Any] = {
                    "ok": False,
                    "code": step_res.get("code", "BATCH_ABORTED"),
                    "stopped_at_step": idx + 1,
                    "completed_steps": len(results) - 1,
                    "total_steps": len(body.steps),
                    "message": f"批量流水线在第 {idx + 1}/{len(body.steps)} 步熔断暂停：{step_res.get('message')}",
                    "steps": results,
                    "ui_diff": compute_ui_diff(baseline_dict, post_s),
                    "post_snapshot": post_s,
                    "timing_ms": int((time.monotonic() - t0) * 1000),
                }
                if recovery_meta:
                    out_fail["recovery"] = recovery_meta
                return out_fail

            if abort_fn is not None and abort_fn():
                out_paused3: dict[str, Any] = {
                    "ok": False,
                    "code": "JOB_PAUSED",
                    "paused": True,
                    "stopped_at_step": idx + 1,
                    "completed_steps": len(results),
                    "total_steps": len(body.steps),
                    "message": f"任务在第 {idx + 1} 步完成后收到暂停，已完成 {len(results)}/{len(body.steps)} 步",
                    "steps": results,
                    "timing_ms": int((time.monotonic() - t0) * 1000),
                }
                if recovery_meta:
                    out_paused3["recovery"] = recovery_meta
                return out_paused3

        post_snap = None
        ui_diff = None
        needs_human = ""
        if body.verify_at_end and last_app and (abort_fn is None or not abort_fn()):
            post_env = router.snapshot(app_name=last_app, max_elements=160, agent_id=body.agent_id).to_envelope()
            post_snap = post_env.get("snapshot")
            ui_diff = compute_ui_diff(baseline_dict, post_snap)
            needs_human = post_env.get("needs_human", "")

        out_ok: dict[str, Any] = {
            "ok": True,
            "code": "OK",
            "total_steps": len(body.steps),
            "completed_steps": len(results),
            "message": f"批量连招完成：共 {len(results)} 步一次闭环执行成功",
            "steps": results,
            "ui_diff": ui_diff,
            "post_snapshot": post_snap,
            "needs_human": needs_human,
            "timing_ms": int((time.monotonic() - t0) * 1000),
        }
        if recovery_meta:
            out_ok["recovery"] = recovery_meta
        return out_ok

    @app.post("/api/batch", dependencies=[Depends(verify_auth)])
    async def api_batch(body: BatchPayload) -> dict[str, Any]:
        return await _execute_batch_internal(body)

    # --- v5.0 Pillar 1: Layer-0 IntentHand ---

    @app.post("/api/intent", dependencies=[Depends(verify_auth)])
    async def api_intent(body: IntentPayload) -> dict[str, Any]:
        if body.action == "inspect_sdef":
            return await asyncio.to_thread(router.intent.inspect_app_capabilities, body.app_name)
        if body.action == "list_shortcuts":
            scs = await asyncio.to_thread(router.intent.list_shortcuts)
            return {"ok": True, "count": len(scs), "shortcuts": scs}
        if body.action == "run_shortcut":
            return await asyncio.to_thread(
                router.intent.run_shortcut, body.shortcut_name, body.input_text, body.input_path
            )
        return await asyncio.to_thread(router.intent.execute_builtin_intent, body.intent, body.params)

    # --- v5.0 Pillar 2 & 3: TimeMachine, Visual Flight Replay & Privacy Ledger ---

    @app.get("/api/timemachine", dependencies=[Depends(verify_auth)])
    def api_timemachine_list() -> dict[str, Any]:
        return {"ok": True, "checkpoints": router.timemachine.list_checkpoints()}

    @app.post("/api/timemachine/checkpoint-file", dependencies=[Depends(verify_auth)])
    def api_timemachine_cp_file(body: FileCheckpointPayload) -> dict[str, Any]:
        return router.timemachine.checkpoint_file(body.path, agent_id=body.agent_id)

    @app.post("/api/timemachine/undo", dependencies=[Depends(verify_auth)])
    def api_timemachine_undo(body: UndoPayload) -> dict[str, Any]:
        res = router.timemachine.undo(body.checkpoint_id)
        router.safety.write_audit("timemachine_undo", {"ok": res.get("ok"), "checkpoint_id": body.checkpoint_id})
        return res

    @app.get("/api/replays", dependencies=[Depends(verify_auth)])
    def api_replays_list() -> dict[str, Any]:
        return {
            "ok": True,
            "player_url": f"http://127.0.0.1:{DEFAULT_PORT}/replay",
            "sessions": router.flight_recorder.list_sessions(),
        }

    @app.get("/api/replays/{session_id}", dependencies=[Depends(verify_auth)])
    def api_replay_detail(session_id: str) -> dict[str, Any]:
        sess = router.flight_recorder.get_session(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="录像卷不存在")
        return {"ok": True, "session": sess}

    @app.get("/api/replays/{session_id}/frame/{filename}", dependencies=[Depends(verify_auth)])
    def api_replay_frame(session_id: str, filename: str) -> Response:
        fp = router.flight_recorder.resolve_frame_path(session_id, filename)
        if fp is None:
            raise HTTPException(status_code=404, detail="关键帧不存在")
        return FileResponse(fp, media_type="image/jpeg")

    @app.get("/api/privacy", dependencies=[Depends(verify_auth)])
    def api_privacy_ledger() -> dict[str, Any]:
        return {"ok": True, **router.taint.privacy_ledger()}

    # --- v5.0 Pillar 4: Personal Memory Graph, Pre-flight & Proactive Habits ---

    @app.get("/api/memory", dependencies=[Depends(verify_auth)])
    def api_memory_list(query: str = "", category: str = "", app_scope: str = "") -> dict[str, Any]:
        if query or category or app_scope:
            return {"ok": True, "memories": router.memory.recall(query=query, category=category, app_scope=app_scope)}
        return {"ok": True, "memories": router.memory.list_all()}

    @app.post("/api/memory", dependencies=[Depends(verify_auth)])
    def api_memory_op(body: MemoryPayload) -> dict[str, Any]:
        if body.action == "remember":
            return router.memory.remember(category=body.category, key=body.key, value=body.value, app_scope=body.app_scope)
        if body.action == "recall":
            return {"ok": True, "memories": router.memory.recall(query=body.query, category=body.category, app_scope=body.app_scope)}
        if body.action == "forget":
            return router.memory.forget(body.category, body.key, app_scope=body.app_scope)
        if body.action == "preflight":
            return router.preflight_goal(body.goal or body.query, app_name=body.app_scope)
        if body.action == "habits":
            return {"ok": True, "suggestions": router.memory.get_proactive_suggestions(min_occurrences=2)}
        if body.action == "dismiss_habit":
            return router.memory.dismiss_habit(body.signature)
        raise HTTPException(status_code=400, detail=f"未知 memory action: {body.action}")

    # --- v5.0 Pillar 5: Crash-Safe Multi-Day Durable Jobs ---

    @app.get("/api/jobs", dependencies=[Depends(verify_auth)])
    def api_jobs_list(status: str = "") -> dict[str, Any]:
        return {"ok": True, "jobs": router.durable.list_jobs(status=status)}

    @app.post("/api/jobs", dependencies=[Depends(verify_auth)])
    async def api_jobs_op(body: DurableJobPayload) -> dict[str, Any]:
        try:
            if body.action == "create":
                job = router.durable.create_job(
                    title=body.title,
                    goal=body.goal,
                    watcher_kind=body.watcher_kind,
                    watcher_config=body.watcher_config,
                    checkpoint=body.checkpoint,
                    playbook_name=body.playbook_name,
                    playbook_vars=body.playbook_vars,
                )
                return {"ok": True, "job": job}
            if body.action == "checkpoint":
                return {"ok": True, "job": router.durable.save_checkpoint(body.job_id, body.checkpoint)}
            if body.action == "cancel":
                return router.durable.cancel_job(body.job_id)
            if body.action == "tick":
                fired = await _tick_durable_jobs()
                return {"ok": True, "triggered": fired}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        raise HTTPException(status_code=400, detail=f"未知 job action: {body.action}")

    # --- v5.0 Pillar 6: ShadowWebPool & MobileHand (iPhone Mirroring + ADB) ---

    @app.post("/api/shadow-web", dependencies=[Depends(verify_auth)])
    async def api_shadow_web(body: ShadowWebPayload) -> dict[str, Any]:
        return await asyncio.to_thread(
            router.shadow_web.run_parallel,
            body.urls,
            js_expr=body.js_expr,
            wait_ms=body.wait_ms,
            max_workers=body.max_workers,
        )

    @app.post("/api/mobile", dependencies=[Depends(verify_auth)])
    async def api_mobile(body: MobilePayload) -> dict[str, Any]:
        if body.action == "status":
            return await asyncio.to_thread(router.mobile.status)
        if body.action == "iphone_open":
            return await asyncio.to_thread(router.mobile.iphone_open)
        if body.action == "iphone_snapshot":
            return await asyncio.to_thread(router.mobile.iphone_snapshot, body.som)
        if body.action == "iphone_key":
            return await asyncio.to_thread(router.mobile.iphone_action, body.key)
        if body.action == "android":
            return await asyncio.to_thread(
                router.mobile.android_act, body.cmd_kind, body.x, body.y, body.text, body.device_id
            )
        raise HTTPException(status_code=400, detail=f"未知 mobile action: {body.action}")

    # --- Teach Mode Recorder & Playbooks ---

    @app.get("/api/recorder/status", dependencies=[Depends(verify_auth)])
    def api_recorder_status() -> dict[str, Any]:
        return {"ok": True, **recorder.status()}

    @app.post("/api/recorder/start", dependencies=[Depends(verify_auth)])
    def api_recorder_start(body: RecorderStartPayload) -> dict[str, Any]:
        res = recorder.start(name=body.name)
        router.safety.write_audit("recorder_started", {"name": res.get("name")})
        return res

    @app.post("/api/recorder/stop", dependencies=[Depends(verify_auth)])
    def api_recorder_stop(body: RecorderStopPayload) -> dict[str, Any]:
        res = recorder.stop_and_save(name=body.name, description=body.description)
        router.safety.write_audit("recorder_stopped", {"step_count": res.get("step_count", 0)})
        return res

    @app.get("/api/playbooks", dependencies=[Depends(verify_auth)])
    def api_playbooks_list() -> dict[str, Any]:
        return {"ok": True, "playbooks": playbook_store.list_all()}

    @app.get("/api/playbooks/{name}", dependencies=[Depends(verify_auth)])
    def api_playbook_get(name: str) -> dict[str, Any]:
        pb = playbook_store.get(name)
        if pb is None:
            raise HTTPException(status_code=404, detail=f"剧本 {name!r} 不存在")
        return {"ok": True, "playbook": pb.to_dict()}

    @app.post("/api/playbooks", dependencies=[Depends(verify_auth)])
    def api_playbook_save(body: PlaybookSavePayload) -> dict[str, Any]:
        if not body.name or not body.name.strip():
            raise HTTPException(status_code=400, detail="剧本名称 name 不能为空")
        if not body.steps:
            raise HTTPException(status_code=400, detail="剧本步骤 steps 不能为空")
        for idx, raw_step in enumerate(body.steps):
            if not isinstance(raw_step, dict):
                raise HTTPException(status_code=400, detail=f"第 {idx + 1} 步必须为对象")
            try:
                parsed_step = ActPayload.model_validate(raw_step)
                ActionKind(parsed_step.kind)
                TargetKind(parsed_step.target)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"剧本第 {idx + 1} 步参数非法: {exc}")

        pb = Playbook(
            name=body.name,
            description=body.description,
            app_name=body.app_name,
            variables=body.variables,
            steps=body.steps,
            source="agent",
        )
        saved = playbook_store.save(pb)
        return {"ok": True, "playbook": saved}

    @app.delete("/api/playbooks/{name}", dependencies=[Depends(verify_auth)])
    def api_playbook_delete(name: str) -> dict[str, Any]:
        deleted = playbook_store.delete(name)
        return {"ok": deleted, "name": name}

    @app.post("/api/playbooks/{name}/run", dependencies=[Depends(verify_auth)])
    async def api_playbook_run(name: str, body: PlaybookRunPayload) -> dict[str, Any]:
        pb, rendered_steps, err = playbook_store.render_steps(name, body.variables)
        if err or pb is None:
            return {"ok": False, "code": "PLAYBOOK_ERROR", "message": err}
        if not rendered_steps:
            return {"ok": True, "code": "EMPTY_PLAYBOOK", "message": f"剧本 {pb.name!r} 无可执行步骤"}
        act_steps = [ActPayload(**s) for s in rendered_steps]
        batch_body = BatchPayload(
            steps=act_steps,
            app_name=pb.app_name,
            verify_at_end=body.verify_at_end,
            agent_id=body.agent_id,
        )
        res = await api_batch(batch_body)
        res["playbook"] = pb.name
        return res

    # --- Approvals & Remote Mobile Webhook ---

    @app.get("/api/approvals", dependencies=[Depends(verify_auth)])
    def api_approvals(pending_only: bool = False) -> dict[str, Any]:
        return {"ok": True, "approvals": router.safety.list_approvals(pending_only=pending_only)}

    @app.post("/api/approvals/demo", dependencies=[Depends(verify_auth)])
    def api_demo_approval() -> dict[str, Any]:
        apr = router.safety.create_approval(
            level="L3",
            reason="界面演练测试（不会执行任何真实系统动作）",
            action_summary="press [AXButton] '演练测试按钮' @ 无形之手演练台",
            app_name="PhantomDemo",
            agent_id="ui-self-test",
        )
        router.remote_notifier.notify_async(app.state.token, apr.to_public_dict())
        return {"ok": True, "approval": apr.to_public_dict()}

    @app.post("/api/approvals/{approval_id}/decide", dependencies=[Depends(verify_auth)])
    def api_decide(approval_id: str, body: ApprovalDecisionPayload) -> dict[str, Any]:
        item, changed = router.safety.decide_with_status(approval_id, approve=body.approve)
        if item is None:
            raise HTTPException(status_code=404, detail="审批单不存在")
        ev = app.state.approval_events.get(approval_id)
        if ev is not None:
            ev.set()
        status_map = {"approved": "已批准", "rejected": "已拒绝", "expired": "已过期", "pending": "待审批"}
        st_cn = status_map.get(item.status, item.status)
        msg = (
            f"已批准放行审批单 {approval_id}" if (changed and item.status == "approved")
            else f"已拒绝拦截审批单 {approval_id}" if (changed and item.status == "rejected")
            else f"该审批单此前已处于「{st_cn}」状态，未重复变更"
        )
        return {
            "ok": True,
            "changed": changed,
            "code": "OK" if changed else "ALREADY_DECIDED",
            "final_status": item.status,
            "message": msg,
            "approval": item.to_public_dict(),
        }

    @app.get("/api/remote-decide/{approval_id}", response_class=HTMLResponse)
    def api_remote_decide(approval_id: str, approve: int = 0, sig: str = "") -> Response:
        want_approve = bool(int(approve) == 1)
        if not RemoteApprovalNotifier.verify_signature(app.state.token, approval_id, want_approve, sig):
            return HTMLResponse(
                status_code=403,
                content="<html><body style='background:#08090c;color:#f2455e;font-family:-apple-system,sans-serif;padding:36px;text-align:center'><h2>签名校验未通过</h2><p style='color:rgba(255,255,255,0.6)'>该远程审批链接无效或已过期。</p></body></html>",
            )
        item, changed = router.safety.decide_with_status(approval_id, approve=want_approve)
        if item is None:
            return HTMLResponse(
                status_code=404,
                content="<html><body style='background:#08090c;color:#f5a829;font-family:-apple-system,sans-serif;padding:36px;text-align:center'><h2>审批单不存在或已处理</h2></body></html>",
            )
        ev = app.state.approval_events.get(approval_id)
        if ev is not None:
            ev.set()
        if not changed:
            badge_color = "#f5a829"
            status_txt = f"该审批单此前已裁决（当前状态：{item.status}），未重复变更"
        elif item.status == "approved":
            badge_color = "#34d399"
            status_txt = "已远程批准并立即放行执行"
        else:
            badge_color = "#f2455e"
            status_txt = "已远程拒绝并安全拦截"
        html = f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>无形之手 Pro 远程裁决</title></head>
        <body style="background:#08090c;color:#f7f8fa;font-family:-apple-system,sans-serif;padding:28px;text-align:center">
        <div style="max-width:420px;margin:20px auto;padding:24px;border-radius:18px;background:rgba(255,255,255,0.038);border:1px solid {badge_color}55">
          <div style="font-size:11px;letter-spacing:0.6px;color:rgba(255,255,255,0.42);font-family:ui-monospace,monospace;margin-bottom:8px">PHANTOM SECURITY GATE · v{__version__}</div>
          <h2 style="color:{badge_color};margin:0 0 8px 0;font-size:18px;font-weight:600">{status_txt}</h2>
          <p style="color:rgba(255,255,255,0.62);font-size:13px;margin:0 0 14px 0">单号 {approval_id} · 目标应用 {item.app_name}</p>
          <code style="display:block;padding:10px 12px;background:rgba(0,0,0,0.45);border:1px solid rgba(255,255,255,0.08);border-radius:10px;color:#f7f8fa;font-size:12px;text-align:left">{item.action_summary}</code>
        </div></body></html>"""
        return HTMLResponse(content=html)

    @app.get("/api/remote-config", dependencies=[Depends(verify_auth)])
    def api_get_remote_config() -> dict[str, Any]:
        return {"ok": True, **router.remote_notifier.load_config()}

    @app.post("/api/remote-config", dependencies=[Depends(verify_auth)])
    def api_set_remote_config(body: RemoteConfigPayload) -> dict[str, Any]:
        saved = router.remote_notifier.save_config(
            webhook_url=body.webhook_url,
            webhook_kind=body.webhook_kind,
            callback_base_url=body.callback_base_url,
        )
        router.safety.write_audit("remote_webhook_updated", {"kind": body.webhook_kind, "configured": bool(body.webhook_url)})
        return saved

    @app.get("/api/audit", dependencies=[Depends(verify_auth)])
    def api_audit(limit: int = 40) -> dict[str, Any]:
        return {"ok": True, "audit": router.safety.read_recent_audit(limit=min(limit, 200))}

    @app.post("/api/panic", dependencies=[Depends(verify_auth)])
    def api_panic(body: PanicPayload) -> dict[str, Any]:
        return {"ok": True, **router.set_panic(body.locked, actor="web-or-cli")}

    @app.post("/api/budget/reset", dependencies=[Depends(verify_auth)])
    def api_reset_budget() -> dict[str, Any]:
        router.humanizer.reset_budget()
        return {"ok": True, "message": "动作步数与频率预算已重置"}

    @app.post("/api/permissions/open", dependencies=[Depends(verify_auth)])
    def api_open_perm(pane: str = "accessibility") -> dict[str, Any]:
        opened = router.system.open_privacy_pane(pane)
        return {"ok": opened, "pane": pane}

    @app.post("/api/shutdown", dependencies=[Depends(verify_auth)])
    async def api_shutdown() -> dict[str, Any]:
        import signal

        if recorder.recording:
            recorder.stop_and_save()
        router.shadow_web.shutdown()
        router.safety.write_audit("daemon_shutdown", {"actor": "console-ui"})

        async def _exit_soon() -> None:
            await asyncio.sleep(0.15)
            os.kill(os.getpid(), signal.SIGTERM)

        asyncio.create_task(_exit_soon())
        return {"ok": True, "message": "守护进程即将退出"}

    return app


def run_daemon(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    import uvicorn

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    try:
        uvicorn.run(create_app(STATE_DIR), host=host, port=port, log_level="warning")
    finally:
        if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    run_daemon()
