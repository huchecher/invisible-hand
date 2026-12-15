"""Remote Mobile Approval Bridge — Feishu / WeCom / Bark / Generic Webhook (v4.0 Pillar 5).

When the user steps away from their Mac while an autonomous agent runs a long workflow,
any L2/L3 gate automatically pushes an interactive notification to the user's phone
with an HMAC-SHA256 signed one-tap Approve / Reject callback URL!

Configuration file: `~/.invisible-hand/config.json` (mode `0600`):
```json
{
  "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/...",
  "webhook_kind": "auto",
  "callback_base_url": ""
}
```
Supported `webhook_kind`: `"auto"` | `"feishu"` | `"wecom"` | `"bark"` | `"generic"`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("198.18.0.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


class RemoteApprovalNotifier:
    def __init__(self, state_dir: Path | None = None, port: int = 17880):
        self.state_dir = state_dir or (Path.home() / ".invisible-hand")
        self.config_path = self.state_dir / "config.json"
        self.port = port

    def load_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            return {"webhook_url": "", "webhook_kind": "auto", "callback_base_url": ""}
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return {
                "webhook_url": str(data.get("webhook_url", "")).strip(),
                "webhook_kind": str(data.get("webhook_kind", "auto")).strip() or "auto",
                "callback_base_url": str(data.get("callback_base_url", "")).strip(),
            }
        except Exception:
            return {"webhook_url": "", "webhook_kind": "auto", "callback_base_url": ""}

    def save_config(
        self,
        *,
        webhook_url: str,
        webhook_kind: str = "auto",
        callback_base_url: str = "",
    ) -> dict[str, Any]:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        cfg = {
            "webhook_url": webhook_url.strip(),
            "webhook_kind": webhook_kind.strip() or "auto",
            "callback_base_url": callback_base_url.strip().rstrip("/"),
        }
        fd = os.open(str(self.config_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return {"ok": True, "config_path": str(self.config_path), **cfg}

    @staticmethod
    def sign_decision(secret_token: str, approval_id: str, approve: bool) -> str:
        msg = f"{approval_id}:{'1' if approve else '0'}".encode("utf-8")
        return hmac.new(secret_token.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:28]

    @classmethod
    def verify_signature(cls, secret_token: str, approval_id: str, approve: bool, sig: str) -> bool:
        if not secret_token or not sig:
            return False
        expected = cls.sign_decision(secret_token, approval_id, approve)
        return hmac.compare_digest(expected, sig)

    def build_decision_urls(self, secret_token: str, approval_id: str) -> tuple[str, str]:
        cfg = self.load_config()
        base = cfg["callback_base_url"] or f"http://{_detect_lan_ip()}:{self.port}"
        sig_ok = self.sign_decision(secret_token, approval_id, True)
        sig_no = self.sign_decision(secret_token, approval_id, False)
        approve_url = f"{base}/api/remote-decide/{approval_id}?approve=1&sig={sig_ok}"
        reject_url = f"{base}/api/remote-decide/{approval_id}?approve=0&sig={sig_no}"
        return approve_url, reject_url

    def notify_async(self, secret_token: str, approval_dict: dict[str, Any]) -> bool:
        cfg = self.load_config()
        url = cfg.get("webhook_url", "")
        if not url:
            return False
        threading.Thread(
            target=self._send_webhook_sync,
            args=(url, cfg.get("webhook_kind", "auto"), secret_token, approval_dict),
            daemon=True,
        ).start()
        return True

    def _send_webhook_sync(
        self, webhook_url: str, kind: str, secret_token: str, apr: dict[str, Any]
    ) -> bool:
        aid = apr.get("approval_id", "")
        level = apr.get("level", "L3")
        app_name = apr.get("app_name", "Mac")
        summary = apr.get("action_summary", "")
        reason = apr.get("reason", "")
        approve_url, reject_url = self.build_decision_urls(secret_token, aid)

        low_url = webhook_url.casefold()
        resolved_kind = kind
        if resolved_kind == "auto":
            if "feishu.cn" in low_url or "larksuite.com" in low_url:
                resolved_kind = "feishu"
            elif "weixin.qq.com" in low_url:
                resolved_kind = "wecom"
            elif "day.app" in low_url or "/bark" in low_url:
                resolved_kind = "bark"
            else:
                resolved_kind = "generic"

        title = f"🛡️ 无形之手 [{level} 待审批] · {app_name}"
        body_lines = (
            f"动作：{summary}\n"
            f"原因：{reason}\n"
            f"单号：{aid}\n\n"
            f"✅ 批准执行：{approve_url}\n"
            f"🛑 拒绝拦截：{reject_url}"
        )

        try:
            if resolved_kind == "bark":
                enc_title = urllib.parse.quote(title)
                enc_body = urllib.parse.quote(f"{summary}\n（点此通知可直接批准放行）")
                target = f"{webhook_url.rstrip('/')}/{enc_title}/{enc_body}?url={urllib.parse.quote(approve_url)}"
                req = urllib.request.Request(target, method="GET")
            else:
                if resolved_kind == "feishu":
                    payload: dict[str, Any] = {
                        "msg_type": "text",
                        "content": {"text": f"{title}\n{body_lines}"},
                    }
                elif resolved_kind == "wecom":
                    payload = {
                        "msgtype": "markdown",
                        "markdown": {
                            "content": (
                                f"### {title}\n"
                                f"> **动作**：`{summary}`\n"
                                f"> **原因**：{reason}\n\n"
                                f"[✅ 点击批准并立即执行]({approve_url}) ｜ [🛑 拒绝拦截]({reject_url})"
                            )
                        },
                    }
                else:
                    payload = {
                        "event": "approval_requested",
                        "title": title,
                        "approval": apr,
                        "approve_url": approve_url,
                        "reject_url": reject_url,
                    }
                req = urllib.request.Request(
                    webhook_url,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json; charset=utf-8"},
                )
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False
