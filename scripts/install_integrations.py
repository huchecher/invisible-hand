#!/usr/bin/env python3
"""Universal Agent Wiring: Connects Invisible Hand Pro MCP + Skill to all installed AI agents on macOS."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BIN_IHAND = PROJECT_ROOT / "bin" / "ihand"
SKILL_SRC = PROJECT_ROOT / "skills" / "invisible-hand"
BACKUP_DIR = Path.home() / ".invisible-hand" / "backups"


def replace_with_symlink(target_link: Path, src: Path, label: str) -> str:
    target_link.parent.mkdir(parents=True, exist_ok=True)
    if target_link.is_symlink():
        if target_link.resolve() == src.resolve():
            return f"[OK] {label} 软链已就绪 -> {src}"
        target_link.unlink()
    elif target_link.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        bak = BACKUP_DIR / f"{label}-{ts}"
        shutil.move(str(target_link), str(bak))
        print(f"[BACKUP] 已备份旧目录 {target_link} -> {bak}")
    target_link.symlink_to(src)
    return f"[LINKED] {target_link} -> {src}"


def upsert_json_mcp(cfg_path: Path, entry: dict[str, object], label: str, mode: int = 0o600) -> str:
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    raw = cfg_path.read_text(encoding="utf-8").strip() if cfg_path.exists() else ""
    if raw:
        bak = BACKUP_DIR / f"{cfg_path.name}.{int(time.time())}.bak"
        shutil.copy2(cfg_path, bak)
        data = json.loads(raw)
    else:
        data = {}

    mcp_servers = data.setdefault("mcpServers", {})
    mcp_servers["invisible-hand"] = entry

    tmp = cfg_path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(cfg_path)
    return f"[MCP] {label} 已自动挂载 -> {cfg_path}"


def main() -> None:
    os.chmod(BIN_IHAND, 0o755)
    home = Path.home()

    # 1. CLI symlink (~/.local/bin/ihand)
    print(replace_with_symlink(home / ".local" / "bin" / "ihand", BIN_IHAND, "local-bin-ihand"))

    # 2. Skills across ecosystems
    print(replace_with_symlink(home / ".claude" / "skills" / "invisible-hand", SKILL_SRC, "claude-skill"))
    print(replace_with_symlink(home / ".gemini" / "config" / "skills" / "invisible-hand", SKILL_SRC, "antigravity-skill"))
    print(replace_with_symlink(home / ".agents" / "skills" / "invisible-hand", SKILL_SRC, "agents-skill"))
    if (home / ".codex").exists():
        print(replace_with_symlink(home / ".codex" / "skills" / "invisible-hand", SKILL_SRC, "codex-skill"))

    stdio_entry = {"command": str(BIN_IHAND), "args": ["mcp"]}

    # 3. Claude Code (~/.claude.json)
    if (home / ".claude").exists() or (home / ".claude.json").exists():
        print(upsert_json_mcp(home / ".claude.json", {"type": "stdio", **stdio_entry}, "Claude Code"))

    # 4. Antigravity (~/.gemini/config/mcp_config.json)
    if (home / ".gemini").exists():
        print(upsert_json_mcp(home / ".gemini" / "config" / "mcp_config.json", stdio_entry, "Google Antigravity", mode=0o644))

    # 5. Claude Desktop (~/Library/Application Support/Claude/claude_desktop_config.json)
    claude_desktop_dir = home / "Library" / "Application Support" / "Claude"
    if claude_desktop_dir.exists():
        print(upsert_json_mcp(claude_desktop_dir / "claude_desktop_config.json", stdio_entry, "Claude Desktop"))

    # 6. Cursor (~/.cursor/mcp.json)
    if (home / ".cursor").exists():
        print(upsert_json_mcp(home / ".cursor" / "mcp.json", stdio_entry, "Cursor"))

    # 7. OpenAI Codex (~/.codex/config.toml)
    codex_cfg = home / ".codex" / "config.toml"
    if codex_cfg.exists():
        raw_toml = codex_cfg.read_text(encoding="utf-8")
        if "[mcp_servers.invisible-hand]" not in raw_toml and '[mcp_servers."invisible-hand"]' not in raw_toml:
            bak = BACKUP_DIR / f"codex.config.toml.{int(time.time())}.bak"
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(codex_cfg, bak)
            block = (
                f'\n[mcp_servers.invisible-hand]\n'
                f'command = "{BIN_IHAND}"\n'
                f'args = ["mcp"]\n'
            )
            with open(codex_cfg, "a", encoding="utf-8") as f:
                f.write(block)
            print(f"[MCP] OpenAI Codex 已自动挂载 -> {codex_cfg}")
        else:
            print(f"[OK] OpenAI Codex MCP 配置已存在 -> {codex_cfg}")


if __name__ == "__main__":
    main()
