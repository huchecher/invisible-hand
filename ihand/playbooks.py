"""Zero-Token Parameterized Playbook Store & Template Engine (v4.0 Pillar 3).

Allows users and agents to save multi-step workflows (either demonstrated by human Teach Mode
or authored by an agent) as reusable parameterized JSON playbooks under `~/.invisible-hand/playbooks/`.

Every step inside a playbook still runs through `handsd`'s `SafetyGate` (L1/L2/L3),
so even replayed playbooks never bypass security boundaries!
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+")
TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def sanitize_playbook_name(name: str) -> str:
    cleaned = SAFE_NAME_RE.sub("-", (name or "").strip()).strip("-")
    return cleaned or f"playbook-{int(time.time())}"


def _interpolate_value(val: Any, variables: dict[str, str]) -> Any:
    if isinstance(val, str):
        return TEMPLATE_VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), val)
    if isinstance(val, list):
        return [_interpolate_value(x, variables) for x in val]
    if isinstance(val, dict):
        return {k: _interpolate_value(v, variables) for k, v in val.items()}
    return val


@dataclass
class Playbook:
    name: str
    description: str
    app_name: str = ""
    variables: list[str] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    source: str = "recorded"   # recorded | agent | builtin
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


BUILTIN_STARTER_PLAYBOOKS: tuple[Playbook, ...] = (
    Playbook(
        name="notes-quick-capture",
        description="打开苹果备忘录并快速新建一条指定标题与正文的笔记（参数：content）",
        app_name="Notes",
        variables=["content"],
        source="builtin",
        created_at="2026-11-28T00:00:00Z",
        steps=[
            {"kind": "open_app", "app_name": "Notes"},
            {"kind": "press_key", "app_name": "Notes", "key": "cmd+n"},
            {"kind": "type_text", "app_name": "Notes", "role": "AXTextArea", "name": "", "text": "{{content}}"},
        ],
    ),
    Playbook(
        name="safari-open-url",
        description="唤醒 Safari 新建标签页并访问目标网址（参数：url）",
        app_name="Safari",
        variables=["url"],
        source="builtin",
        created_at="2026-11-28T00:00:00Z",
        steps=[
            {"kind": "open_app", "app_name": "Safari", "url": "{{url}}"},
        ],
    ),
)


class PlaybookStore:
    def __init__(self, state_dir: Path | None = None):
        base = state_dir or (Path.home() / ".invisible-hand")
        self.dir = base / "playbooks"
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        self._seed_starters()

    def _seed_starters(self) -> None:
        for pb in BUILTIN_STARTER_PLAYBOOKS:
            p = self.dir / f"{pb.name}.json"
            if not p.exists():
                self.save(pb)

    def save(self, pb: Playbook) -> dict[str, Any]:
        pb.name = sanitize_playbook_name(pb.name)
        if not pb.created_at:
            pb.created_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        # Auto-extract any {{var}} placeholders used in steps
        raw_json = json.dumps(pb.steps, ensure_ascii=False)
        found_vars = sorted(set(TEMPLATE_VAR_RE.findall(raw_json)) | set(pb.variables))
        pb.variables = found_vars
        path = self.dir / f"{pb.name}.json"
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(pb.to_dict(), f, ensure_ascii=False, indent=2)
        return {**pb.to_dict(), "path": str(path)}

    def get(self, name: str) -> Playbook | None:
        safe = sanitize_playbook_name(name)
        path = self.dir / f"{safe}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return Playbook(**{k: v for k, v in data.items() if k in Playbook.__dataclass_fields__})

    def delete(self, name: str) -> bool:
        safe = sanitize_playbook_name(name)
        path = self.dir / f"{safe}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def list_all(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted(self.dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                out.append(
                    {
                        "name": d.get("name", p.stem),
                        "description": d.get("description", ""),
                        "app_name": d.get("app_name", ""),
                        "variables": d.get("variables", []),
                        "step_count": len(d.get("steps") or []),
                        "source": d.get("source", "recorded"),
                        "created_at": d.get("created_at", ""),
                    }
                )
            except Exception:
                continue
        return out

    def render_steps(self, name: str, variables: dict[str, str] | None = None) -> tuple[Playbook | None, list[dict[str, Any]], str]:
        pb = self.get(name)
        if pb is None:
            return None, [], f"找不到名为 {name!r} 的剧本"
        vars_map = variables or {}
        missing = [v for v in pb.variables if v not in vars_map]
        if missing:
            return pb, [], f"运行剧本 {pb.name!r} 缺少必填变量：{', '.join(missing)}"
        rendered = _interpolate_value(pb.steps, vars_map)
        return pb, rendered, ""
