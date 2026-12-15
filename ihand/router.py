"""Smart Router v5.0: Orchestrates Layer-0 IntentHand, AX, Web, ShadowWeb, Vision+SoM, Mobile + Immunity + TimeMachine.

v5.0 Upgrades:
1. Layer-0 `IntentHand`, `ShadowWebPool`, and `MobileHand` unified alongside `AxHand`, `WebHand`, `VisionHand`.
2. **Prompt Injection Firewall & Outbound Exfiltration Taint Guard (`immunity.py`)**:
   - Every snapshot is automatically scanned and sanitized against hidden prompt-injection instructions.
   - Outbound writes/URLs leaking secrets or tainted vault reads are escalated to L3 `TAINT_EXFILTRATION_GUARD`!
3. **TimeMachine Auto-Checkpointing & Black-Box Flight Recorder (`timemachine.py`)**:
   - Automatically records pre-mutation control values (`set_value`, `check`, `uncheck`) and app `Cmd+Z` checkpoints.
   - Records lightweight `CGWindowID` keyframes into `~/.invisible-hand/replays/` for video-scrubber playback.
4. **Personal Memory & Proactive Habit Logging (`memory.py`)** + **Durable Job Engine (`durable.py`)**.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .diff import compute_ui_diff
from .durable import DurableJobEngine
from .hands import AxHand, IntentHand, MobileHand, ShadowWebPool, SystemHand, VisionHand, WebHand
from .humanizer import Humanizer
from .immunity import TaintTracker, scan_and_shield_snapshot
from .memory import MemoryGraph
from .profiles import list_app_profiles
from .protocol import (
    ActionKind,
    ActionRequest,
    DeliveryState,
    Disposition,
    ElementNode,
    HandResult,
    RetryPolicy,
    SnapshotStore,
    TargetKind,
)
from .remote_notify import RemoteApprovalNotifier
from .safety import SafetyGate, check_snapshot_text, classify_action
from .timemachine import FlightRecorder, TimeMachine

BROWSER_NAMES = {"safari", "google chrome", "chrome", "arc", "brave browser", "microsoft edge"}


class Router:
    def __init__(
        self,
        *,
        profile: str = "careful",
        dry_run: bool = False,
        state_dir: Path | None = None,
    ):
        self.store = SnapshotStore(max_snapshots=48, ttl_seconds=600.0)
        self.humanizer = Humanizer(profile=profile, dry_run=dry_run)
        self.safety = SafetyGate(state_dir=state_dir)
        self.remote_notifier = RemoteApprovalNotifier(state_dir=state_dir)
        self.taint = TaintTracker()
        self.timemachine = TimeMachine(state_dir=state_dir)
        self.flight_recorder = FlightRecorder(state_dir=state_dir)
        self.memory = MemoryGraph(state_dir=state_dir)
        self.durable = DurableJobEngine(state_dir=state_dir)

        self.intent = IntentHand()
        self.ax = AxHand(self.store)
        self.web = WebHand(self.store)
        self.shadow_web = ShadowWebPool(state_dir=state_dir)
        self.vision = VisionHand(self.store)
        self.mobile = MobileHand(self.vision)
        self.system = SystemHand()
        self.default_dry_run = dry_run
        self.panic_locked = False

    def set_panic(self, locked: bool, actor: str = "user") -> dict[str, Any]:
        self.panic_locked = locked
        self.safety.write_audit("panic_switch", {"locked": locked, "actor": actor})
        if locked:
            self.system.send_notification("紧急急停已开启", "所有智能体的电脑控制动作已被冻结")
        return {"panic_locked": self.panic_locked}

    def status(self) -> dict[str, Any]:
        hands_info = {}
        for h in (self.intent, self.ax, self.web, self.shadow_web, self.vision, self.mobile, self.system):
            ok, why = h.available()
            hands_info[h.name] = {"available": ok, "detail": why}
        rem_cfg = self.remote_notifier.load_config()
        return {
            "ok": True,
            "panic_locked": self.panic_locked,
            "hands": hands_info,
            "doctor": self.system.doctor_report(),
            "budget": {
                "steps_used": self.humanizer._steps,
                "max_steps": self.humanizer.max_steps,
                "external_sends_used": self.humanizer._external_sends,
            },
            "pending_approvals": len(self.safety.list_approvals(pending_only=True)),
            "builtin_app_profiles": len(list_app_profiles()),
            "memory_entries": len(self.memory.list_all()),
            "waiting_durable_jobs": len(self.durable.list_jobs(status="waiting")),
            "undo_checkpoints": len([c for c in self.timemachine.list_checkpoints() if not c["undone"]]),
            "replay_sessions": len(self.flight_recorder.list_sessions()),
            "remote_webhook_configured": bool(rem_cfg.get("webhook_url")),
        }

    def snapshot(
        self,
        *,
        target: TargetKind = TargetKind.AUTO,
        app_name: str = "",
        window_id: int = 0,
        window_title: str = "",
        background: bool = False,
        url: str = "",
        surface: str = "window",
        skeleton: bool = False,
        root_ref: str = "",
        interactive_only: bool = False,
        smart_prune: bool = True,
        som: bool = False,
        max_elements: int = 300,
        agent_id: str = "local-agent",
    ) -> HandResult:
        logs: list[str] = []

        if root_ref:
            res = self.ax.snapshot(
                app_name=app_name,
                window_title=window_title,
                surface=surface,
                skeleton=skeleton,
                root_ref=root_ref,
                interactive_only=interactive_only,
                smart_prune=False,
                max_elements=max_elements,
            )
            return self._scan_stop_and_immunity(res, logs, agent_id)

        if target == TargetKind.MENU or surface == "menubar":
            res = self.ax.snapshot(app_name=app_name, surface="menubar", smart_prune=False, max_elements=max_elements)
            return self._scan_stop_and_immunity(res, logs, agent_id)

        if target == TargetKind.VISION or som:
            res = self.vision.snapshot(
                app_name=app_name,
                max_elements=max_elements,
                som=som,
                window_id=window_id,
                window_title=window_title,
                background=background,
            )
            return self._scan_stop_and_immunity(res, logs, agent_id)

        if target == TargetKind.WEB or url:
            web_res = self.web.snapshot(app_name=app_name, url=url, max_elements=max_elements)
            if web_res.ok:
                logs.append("网页快照通过 WebHand 完成")
                return self._scan_stop_and_immunity(web_res, logs, agent_id)
            logs.append(f"WebHand 未直连 ({web_res.code})，自动切换 AxHand 读取浏览器 AXWebArea")
            ax_res = self.ax.snapshot(
                app_name=app_name or "Safari",
                window_title=window_title,
                surface=surface,
                skeleton=skeleton,
                interactive_only=interactive_only,
                smart_prune=smart_prune,
                max_elements=max(max_elements, 600),
            )
            if ax_res.ok:
                return self._scan_stop_and_immunity(ax_res, logs, agent_id)
            logs.append("AxHand 未读到浏览器树，降级到 VisionHand 单窗透视 OCR + SoM")
            vis_res = self.vision.snapshot(
                app_name=app_name,
                max_elements=max_elements,
                som=True,
                window_id=window_id,
                window_title=window_title,
                background=background,
            )
            return self._scan_stop_and_immunity(vis_res, logs, agent_id)

        ax_res = self.ax.snapshot(
            app_name=app_name,
            window_title=window_title,
            surface=surface,
            skeleton=skeleton,
            interactive_only=interactive_only,
            smart_prune=smart_prune,
            max_elements=max_elements,
        )
        if ax_res.ok:
            logs.append("原生 AX 快照完成（零光标干扰，无需窗口置顶）")
            return self._scan_stop_and_immunity(ax_res, logs, agent_id)

        if ax_res.code == "EMPTY_AX_TREE":
            logs.append("目标窗口无标准 AX 控件（自绘界面），自动启用单窗透视 Vision + SoM 视觉兜底")
            vis_res = self.vision.snapshot(
                app_name=app_name,
                max_elements=max_elements,
                som=True,
                window_id=window_id,
                window_title=window_title,
                background=background,
            )
            if vis_res.ok:
                return self._scan_stop_and_immunity(vis_res, logs, agent_id)

        ax_res.log = logs
        return ax_res

    def execute(
        self,
        req: ActionRequest,
        *,
        secret_token: str = "",
        abort_check: Any = None,
    ) -> HandResult:
        t0 = time.monotonic()
        if callable(abort_check) and abort_check():
            return HandResult(
                ok=False,
                hand="router",
                code="JOB_PAUSED",
                message="任务已收到暂停指令，动作未下发执行",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "job_paused"),
            )
        if self.default_dry_run and not req.dry_run:
            req.dry_run = True

        if req.kind == ActionKind.SNAPSHOT:
            return self.snapshot(target=req.target, app_name=req.app_name, url=req.url, agent_id=req.agent_id)

        if self.panic_locked and not req.dry_run:
            return HandResult(
                ok=False,
                hand="router",
                code="PANIC_LOCKED",
                message="紧急急停开关处于锁定状态，所有控制动作已冻结；请在控制台解除急停后再操作",
                needs_human="panic_locked",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.NEVER),
            )

        baseline_snap_dict: dict[str, Any] | None = None
        resolved_node: ElementNode | None = None
        resolved_pid: int = 0
        owning_hand_name = ""
        if req.ref:
            rec, node, err_code = self.store.resolve_ref(req.ref)
            if err_code or node is None or rec is None:
                return HandResult(
                    ok=False,
                    hand="router",
                    code=err_code or "STALE_REF",
                    message=f"引用 {req.ref} 已过期或不存在（{err_code}），请先重新执行 snapshot 获取最新引用",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, err_code),
                )
            resolved_node = node
            resolved_pid = rec.pid
            owning_hand_name = node.hand
            baseline_snap_dict = rec.to_public_dict(compact=True)
            if not req.app_name and rec.app_name and not rec.app_name.startswith("jxa:"):
                req.app_name = rec.app_name
        else:
            latest_rec = self.store.latest_for_app(req.app_name)
            if latest_rec is not None:
                resolved_pid = latest_rec.pid
                baseline_snap_dict = latest_rec.to_public_dict(compact=True)

        level, safety_reason = classify_action(req, resolved_node)

        # v5.0 Outbound Secret & Cross-App Taint Exfiltration Firewall (#13, #14)
        if req.kind in (ActionKind.SET_VALUE, ActionKind.TYPE_TEXT, ActionKind.OPEN_APP) and (req.text or req.url):
            taint_hit = self.taint.check_outbound_exfiltration(
                agent_id=req.agent_id,
                target_app=req.app_name,
                text=req.text,
                url=req.url,
            )
            if taint_hit:
                level = "L3"
                safety_reason = taint_hit

        action_summary = self._summarize_action(req, resolved_node)

        if level in ("L2", "L3") and not req.dry_run:
            approved_item = self.safety.verify_and_consume_token(req.approval_token)
            if approved_item is None:
                apr = self.safety.create_approval(
                    level=level,
                    reason=safety_reason,
                    action_summary=action_summary,
                    app_name=req.app_name or "Screen",
                    agent_id=req.agent_id,
                )
                self.system.send_notification(
                    f"[{level} 待审批] {req.app_name or '桌面操作'}",
                    f"{action_summary}（{safety_reason}）— 请在桌面幻影浮窗或手机通知确认",
                )
                if secret_token:
                    self.remote_notifier.notify_async(secret_token, apr.to_public_dict())
                return HandResult(
                    ok=False,
                    hand="safety-gate",
                    code="APPROVAL_REQUIRED",
                    safety_level=level,
                    needs_human=level.lower(),
                    approval_id=apr.approval_id,
                    message=(
                        f"触发 {level} 安全闸门（{safety_reason}）：已挂起动作「{action_summary}」，"
                        f"审批单号 {apr.approval_id}。请在桌面悬浮窗或手机远程通知审批（10 分钟未批自动拒绝）。"
                    ),
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.NEVER, "awaiting_human_approval"),
                )

        is_web = owning_hand_name == "web" or req.target == TargetKind.WEB or (req.app_name.casefold() in BROWSER_NAMES)
        is_ext_send = level == "L3" and req.kind in (ActionKind.PRESS, ActionKind.SELECT_MENU)
        if not req.dry_run:
            budget_err = self.humanizer.check_budget(is_web_sensitive=is_web, is_external_send=is_ext_send)
            if budget_err:
                return HandResult(
                    ok=False,
                    hand="humanizer",
                    code="BUDGET_EXCEEDED",
                    safety_level=level,
                    needs_human="budget",
                    message=budget_err,
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.NEVER, "budget_exceeded"),
                )

        logs: list[str] = []
        if not req.dry_run:
            think_s = self.humanizer.think(req.profile)
            if think_s > 0:
                logs.append(f"拟人思考停顿 {think_s:.2f}s (profile={req.profile})")

        if callable(abort_check) and abort_check():
            return HandResult(
                ok=False,
                hand="router",
                code="JOB_PAUSED",
                safety_level=level,
                message="任务在思考停顿期间收到暂停指令，已拦截后续窗口写入",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE, "job_paused"),
                timing_ms=int((time.monotonic() - t0) * 1000),
                log=logs,
            )

        # v5.0 TimeMachine Pre-Action Reversible Checkpoint (#11 默认一切可撤销)
        if not req.dry_run and resolved_node is not None and resolved_node.hand == "ax" and resolved_node.live_handle is not None:
            el_label = resolved_node.name or resolved_node.role
            if req.kind in (ActionKind.SET_VALUE, ActionKind.TYPE_TEXT):
                self.timemachine.checkpoint_ax_value(
                    agent_id=req.agent_id,
                    app_name=req.app_name,
                    pid=resolved_pid,
                    live_handle=resolved_node.live_handle,
                    element_label=el_label,
                    prev_value=resolved_node.value,
                )
            elif req.kind in (ActionKind.CHECK, ActionKind.UNCHECK) and resolved_node.checked is not None:
                self.timemachine.checkpoint_ax_check(
                    agent_id=req.agent_id,
                    app_name=req.app_name,
                    pid=resolved_pid,
                    live_handle=resolved_node.live_handle,
                    element_label=el_label,
                    prev_checked=resolved_node.checked,
                )

        hand_obj = self._pick_hand_for_action(req, owning_hand_name)
        res = hand_obj.act(req)
        res.safety_level = level

        if (
            not res.ok
            and res.code == "AX_SET_REFUSED"
            and res.disposition.retry == RetryPolicy.SAFE
            and req.kind == ActionKind.SET_VALUE
            and not req.dry_run
        ):
            logs.append("控件拒绝直接 AXValue 设值，安全回退到剪贴板粘贴输入（自动备份并恢复剪贴板）")
            fallback_req = ActionRequest(**{**req.__dict__, "kind": ActionKind.TYPE_TEXT})
            res = self.ax.act(fallback_req)
            res.safety_level = level

        if not req.dry_run and res.ok and resolved_pid > 0 and req.kind in (ActionKind.PRESS, ActionKind.DRAG):
            self.timemachine.checkpoint_app_cmd_z(
                agent_id=req.agent_id,
                app_name=req.app_name,
                pid=resolved_pid,
                action_desc=action_summary,
            )

        self.safety.write_audit(
            "action_executed",
            {
                "agent": req.agent_id,
                "level": level,
                "hand": res.hand,
                "kind": req.kind.value,
                "app": req.app_name,
                "action": action_summary,
                "ok": res.ok,
                "code": res.code,
                "delivery": res.disposition.delivery.value,
                "dry_run": req.dry_run,
            },
        )

        already_verified = res.disposition.delivery in (
            DeliveryState.DELIVERED_VERIFIED,
            DeliveryState.ALREADY_IN_STATE,
        ) or req.kind in (ActionKind.FOCUS, ActionKind.OPEN_APP)
        if res.ok and req.verify and not already_verified and not req.dry_run and req.kind != ActionKind.SNAPSHOT:
            after_s = self.humanizer.after_action(req.profile)
            if after_s > 0:
                logs.append(f"动作后观察等待 {after_s:.2f}s")
            verify_target = (
                TargetKind.WEB if res.hand == "web"
                else TargetKind.VISION if res.hand == "vision"
                else TargetKind.NATIVE
            )
            post = self.snapshot(
                target=verify_target,
                app_name=req.app_name,
                window_id=req.window_id,
                window_title=req.window_title,
                background=req.background,
                max_elements=160,
                agent_id=req.agent_id,
            )
            if post.snapshot is not None:
                res.post_snapshot = post.snapshot
                res.ui_diff = compute_ui_diff(baseline_snap_dict, post.snapshot)
                if post.needs_human:
                    res.needs_human = post.needs_human
                    logs.append(f"验证快照触发人工接管信号：{post.needs_human}")

        # v5.0 Black-Box Flight Recorder & Proactive Habit Logging (#8, #18)
        if not req.dry_run:
            hl_pt = resolved_node.bounds.center if (resolved_node and resolved_node.bounds) else (
                (req.x, req.y) if (req.x is not None and req.y is not None) else None
            )
            diff_txt = res.ui_diff.get("summary", "") if res.ui_diff else ""
            actually_delivered = res.ok and res.disposition.delivery in (
                DeliveryState.DELIVERED_VERIFIED,
                DeliveryState.DELIVERED_UNVERIFIED,
                DeliveryState.ALREADY_IN_STATE,
            )
            should_capture = (req.profile != "instant") and (actually_delivered or req.window_id > 0)
            rec_info = self.flight_recorder.record_step(
                agent_id=req.agent_id,
                app_name=req.app_name,
                window_id=req.window_id,
                action_summary=action_summary,
                ok=res.ok,
                ui_diff_summary=diff_txt,
                highlight_pt=hl_pt,
                capture_frame=should_capture,
            )
            res.data.setdefault("replay_session_id", rec_info["session_id"])
            if actually_delivered:
                self.memory.log_workflow_event(req.app_name, req.kind.value, action_summary[:60])

        res.log = [*logs, *res.log]
        res.timing_ms = int((time.monotonic() - t0) * 1000)
        return res

    def preflight_goal(self, goal: str, app_name: str = "") -> dict[str, Any]:
        """One-call Pre-flight Readiness Check (#1 只说结果不说步骤 + #9 懂得什么时候问)."""
        memories = self.memory.recall(query=goal, app_scope=app_name, limit=15)
        native_cap = self.intent.inspect_app_capabilities(app_name) if app_name else {"scriptable": False}
        shortcuts = [s for s in self.intent.list_shortcuts() if any(tok in s.lower() for tok in goal.lower().split()[:4])]
        return {
            "ok": True,
            "goal": goal,
            "recalled_memories": memories,
            "native_app_intent_support": native_cap,
            "matching_shortcuts": shortcuts[:10],
            "guidance": (
                "已为你调取个人记忆库（路径/网址/品味偏好）与系统第 0 层原生能力。"
                "若关键参数已在记忆中，直接静默完成并汇报结果；仅当存在真正无法推断的唯一业务分歧时，合并为 1 个简短问题询问用户。"
            ),
        }

    def _pick_hand_for_action(self, req: ActionRequest, owning_hand_name: str) -> Any:
        if req.kind in (ActionKind.PICK_FILE, ActionKind.DRAG):
            return self.ax
        if owning_hand_name == "vision":
            return self.vision
        if owning_hand_name == "web":
            if req.kind == ActionKind.HOVER:
                return self.ax
            return self.web
        if owning_hand_name == "ax":
            return self.ax
        if req.kind == ActionKind.PIXEL_CLICK or req.target == TargetKind.VISION:
            return self.vision
        if req.target == TargetKind.WEB or (req.url and req.kind != ActionKind.OPEN_APP):
            return self.web
        return self.ax

    def _summarize_action(self, req: ActionRequest, node: ElementNode | None) -> str:
        target_str = ""
        if node is not None:
            target_str = f"[{node.role}] {node.name or node.description!r} ({node.ref})"
        elif req.file_path:
            target_str = f"文件 {Path(req.file_path).name!r}"
        elif req.menu_path:
            target_str = " -> ".join(req.menu_path)
        elif req.name:
            target_str = f"{req.role or '控件'} {req.name!r}"
        elif req.key:
            target_str = f"按键 {req.key}"
        elif req.x is not None and req.y is not None:
            target_str = f"坐标 ({req.x}, {req.y})"
        elif req.url:
            target_str = req.url
        return f"{req.kind.value} {target_str} @ {req.app_name or '前台'}".strip()

    def _scan_stop_and_immunity(self, res: HandResult, logs: list[str], agent_id: str) -> HandResult:
        res.log = [*logs, *res.log]
        if res.snapshot:
            # 1. Prompt Injection Firewall (#13 不被网页骗)
            inj_alerts = scan_and_shield_snapshot(res.snapshot)
            if inj_alerts:
                res.log.append(f"🛡️ 免疫防火墙已拦截并脱毒 {len(inj_alerts)} 处疑似提示词注入文本")
            # 2. Taint & Privacy Footprint Ledger (#14 隐私可控)
            self.taint.record_observation(agent_id, str(res.snapshot.get("app_name") or ""), res.snapshot)
            # 3. Hard Stop Signals (CAPTCHA / 2FA / Payment)
            sample_text = " ".join(
                [
                    str(res.snapshot.get("title", "")),
                    str(res.snapshot.get("compact_text", ""))[:4000],
                ]
            )
            stop = check_snapshot_text(sample_text)
            if stop:
                res.needs_human = stop
                res.log.append(f"安全停手信号：{stop}")
        return res
