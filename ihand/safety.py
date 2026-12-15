"""Deterministic Safety Gate (L1/L2/L3), Hard Stop Signals, Approval Queue & Audit Trail.

Hard rules (never delegated to LLM discretion):
- Hard Stop (`STOP_PATTERNS`): CAPTCHA / Turnstile / 人机验证 / 2FA / 短信验证码 / 异常风控 -> immediate halt.
- L3 (Mandatory Human Approval, never auto-approves): Delete/erase/empty trash, payment/order/transfer,
  external send/publish/post/submit, Enter key inside send/chat contexts when flagged.
- L2 (Notification + Approval, 10-min timeout = REJECT): Headed physical mouse click (`pixel_click`),
  system config / software install / terminal execution via GUI.
- L1 (Auto-allow + audit log): All observations (`snapshot`, `doctor`, `list_apps`), `open_app`, `focus`,
  benign `press` / `set_value` / `type_text` / `scroll`.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .protocol import ActionKind, ActionRequest, ElementNode

APPROVAL_TTL_SECONDS = 600.0  # 10 minutes; expired = REJECTED

STOP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("captcha", re.compile(r"\bcaptcha\b|turnstile|hcaptcha|recaptcha|verify (you are|you're) human|人机验证|拖动滑块验证|图形验证码", re.IGNORECASE)),
    ("2fa", re.compile(r"\btwo-factor\b|\b2fa\b|二次验证|短信验证码|请输入验证码|安全验证|扫码验证身份", re.IGNORECASE)),
    ("payment_confirm", re.compile(r"confirm (payment|purchase|order)|确认支付|确认付款|立即支付|输入支付密码", re.IGNORECASE)),
    ("risk_alert", re.compile(r"unusual activity|suspicious login|异常登录|账号存在风险|安全风控", re.IGNORECASE)),
]

L3_KEYWORDS = re.compile(
    r"删除|移除|清空废纸篓|抹掉|格式化|永久删除|付款|支付|下单|结账|转账|购买|"
    r"发送|发布|发帖|群发|提交订单|确认提交|"
    r"\b(delete|erase|empty trash|format|pay|checkout|purchase|place order|transfer|publish|post|send|submit)\b",
    re.IGNORECASE,
)

L2_KEYWORDS = re.compile(
    r"系统设置|系统偏好|抹掉所有|卸载|安装|授权|钥匙串|密码|"
    r"\b(uninstall|install|keychain|system settings|grant permission)\b",
    re.IGNORECASE,
)


def check_snapshot_text(text: str) -> str:
    """Scan snapshot summary/elements for mandatory human-takeover signals."""
    if not text:
        return ""
    for tag, pat in STOP_PATTERNS:
        m = pat.search(text)
        if m:
            return f"{tag}: 检测到「{m.group(0)}」，已按安全红线立即停手并交由你本人处理"
    return ""


def classify_action(req: ActionRequest, resolved_node: ElementNode | None = None) -> tuple[str, str]:
    """Return (level: L1|L2|L3, reason)."""
    if req.kind == ActionKind.SNAPSHOT:
        return "L1", "只读快照"

    node_desc = ""
    if resolved_node is not None:
        node_desc = f"{resolved_node.role} {resolved_node.name} {resolved_node.description}"
    combined = " ".join(
        p for p in [req.name, req.role, " ".join(req.menu_path), node_desc] if p
    ).strip()

    # Check L3 irreversible keywords on target control/menu/action
    if req.kind in (
        ActionKind.PRESS,
        ActionKind.SELECT_MENU,
        ActionKind.PIXEL_CLICK,
    ):
        m3 = L3_KEYWORDS.search(combined)
        if m3:
            return "L3", f"目标包含不可逆/对外高危动作词「{m3.group(0)}」"

    # Also support direct string classification for high-level goals
    if not resolved_node and not req.ref and L3_KEYWORDS.search(f"{combined} {req.text}"):
        return "L3", "任务或动作涉及删除/支付/对外发送"

    # Hover with snap_back is non-destructive observation/menu-reveal -> L1!
    if req.kind == ActionKind.HOVER:
        return "L1", "瞬移微悬停触发菜单（自动归位光标）"

    # Physical mouse click or drag (`pixel_click`, `drag`, or `headed=True` on vision) is L2 unless already L3
    if req.kind in (ActionKind.PIXEL_CLICK, ActionKind.DRAG) or (resolved_node and resolved_node.hand == "vision" and req.headed):
        return "L2", "需要移动真实鼠标光标进行屏幕点击或拖拽（headed）"

    m2 = L2_KEYWORDS.search(combined)
    if m2 and req.kind not in (ActionKind.OPEN_APP, ActionKind.FOCUS, ActionKind.SCROLL):
        return "L2", f"涉及敏感系统或配置项「{m2.group(0)}」"

    return "L1", "常规无害操作"


def classify(text: str) -> str:
    """Backwards-compatible helper for plain-text action/goal classification."""
    if not text:
        return "L1"
    if L3_KEYWORDS.search(text):
        return "L3"
    if L2_KEYWORDS.search(text) or re.search(r"发邮件|改配置|install|安装", text, re.IGNORECASE):
        return "L2"
    return "L1"


@dataclass
class ApprovalItem:
    approval_id: str
    level: str
    reason: str
    action_summary: str
    app_name: str
    agent_id: str
    created_at: float
    expires_at: float
    status: str = "pending"    # pending | approved | rejected | expired
    approval_token: str = field(default="", repr=False)
    decided_at: float | None = None

    def to_public_dict(self) -> dict[str, Any]:
        now = time.time()
        if self.status == "pending" and now > self.expires_at:
            self.status = "expired"
        return {
            "approval_id": self.approval_id,
            "level": self.level,
            "reason": self.reason,
            "action_summary": self.action_summary,
            "app_name": self.app_name,
            "agent_id": self.agent_id,
            "status": self.status,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "remaining_seconds": max(0, int(self.expires_at - now)) if self.status == "pending" else 0,
            "approval_token": self.approval_token if self.status == "approved" else "",
        }


class SafetyGate:
    def __init__(self, state_dir: Path | None = None):
        self.state_dir = state_dir or (Path.home() / ".invisible-hand")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.state_dir, 0o700)
        except OSError:
            pass
        self.audit_path = self.state_dir / "audit.ndjson"
        self.approvals: dict[str, ApprovalItem] = {}
        self._consumed_tokens: set[str] = set()

    def write_audit(self, event: str, details: dict[str, Any]) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **details}
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        fd = os.open(str(self.audit_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)

    def read_recent_audit(self, limit: int = 40) -> list[dict[str, Any]]:
        if not self.audit_path.exists():
            return []
        lines = self.audit_path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        out = []
        for ln in reversed(lines):
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return out

    def read_agent_action_audits(self, agent_id: str) -> list[dict[str, Any]]:
        """Return chronological `action_executed` audit entries for `agent_id` (used for crash-safe step reconciliation)."""
        if not agent_id or not self.audit_path.exists():
            return []
        out: list[dict[str, Any]] = []
        try:
            with open(self.audit_path, "r", encoding="utf-8", errors="replace") as f:
                for ln in f:
                    if agent_id not in ln:
                        continue
                    try:
                        item = json.loads(ln)
                    except Exception:
                        continue
                    if item.get("event") == "action_executed" and item.get("agent") == agent_id:
                        out.append(item)
        except Exception:
            pass
        return out

    def create_approval(
        self,
        *,
        level: str,
        reason: str,
        action_summary: str,
        app_name: str,
        agent_id: str,
    ) -> ApprovalItem:
        now = time.time()
        aid = "apr_" + secrets.token_hex(5)
        item = ApprovalItem(
            approval_id=aid,
            level=level,
            reason=reason,
            action_summary=action_summary,
            app_name=app_name,
            agent_id=agent_id,
            created_at=now,
            expires_at=now + APPROVAL_TTL_SECONDS,
        )
        self.approvals[aid] = item
        self.write_audit(
            "approval_requested",
            {
                "approval_id": aid,
                "level": level,
                "reason": reason,
                "action": action_summary,
                "app": app_name,
                "agent": agent_id,
            },
        )
        return item

    def decide_with_status(self, approval_id: str, approve: bool) -> tuple[ApprovalItem | None, bool]:
        """Decide an approval item and return `(item, state_changed_by_this_call)`."""
        item = self.approvals.get(approval_id)
        if item is None:
            return None, False
        now = time.time()
        if item.status == "pending" and now > item.expires_at:
            item.status = "expired"
            self.write_audit("approval_expired", {"approval_id": approval_id})
            return item, False
        if item.status != "pending":
            return item, False
        item.decided_at = now
        if approve:
            item.status = "approved"
            item.approval_token = "tok_" + secrets.token_hex(12)
        else:
            item.status = "rejected"
        self.write_audit(
            "approval_decided",
            {"approval_id": approval_id, "status": item.status, "level": item.level, "action": item.action_summary},
        )
        return item, True

    def decide(self, approval_id: str, approve: bool) -> ApprovalItem | None:
        item, _ = self.decide_with_status(approval_id, approve)
        return item

    def verify_and_consume_token(self, token: str) -> ApprovalItem | None:
        if not token or token in self._consumed_tokens:
            return None
        now = time.time()
        for item in self.approvals.values():
            if item.approval_token == token and item.status == "approved":
                if now > item.expires_at:
                    item.status = "expired"
                    return None
                self._consumed_tokens.add(token)
                return item
        return None

    def list_approvals(self, pending_only: bool = False) -> list[dict[str, Any]]:
        items = [it.to_public_dict() for it in sorted(self.approvals.values(), key=lambda x: x.created_at, reverse=True)]
        if pending_only:
            return [i for i in items if i["status"] == "pending"]
        return items[:50]
