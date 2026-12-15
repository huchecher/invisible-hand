"""Personal Memory Graph, Taste Profile & Proactive Habit Engine — v5.3 Hardened (#1, #9, #10, #15, #18).

Backed by a local `0600` SQLite WAL database (`~/.invisible-hand/memory.db`):
- Composite primary key `(category, key, app_scope)` so per-app memories never overwrite other apps' keys.
- Unbounded full-corpus relevance scoring so >200 stored entries never truncate older exact paths or global `taste_style` entries.
- Proactive Habit Sniffer records only genuinely delivered actions.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class MemoryGraph:
    def __init__(self, state_dir: Path | None = None):
        base = state_dir or (Path.home() / ".invisible-hand")
        base.mkdir(parents=True, exist_ok=True)
        self.db_path = base / "memory.db"
        self._lock = threading.RLock()
        self._init_db()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            # Losslessly migrate legacy 2-column PK `(category, key)` to 3-column PK `(category, key, app_scope)` if needed
            tbl_info = conn.execute("PRAGMA table_info(memories);").fetchall()
            pk_cols = [r["name"] for r in tbl_info if int(r["pk"]) > 0]
            if tbl_info and "app_scope" not in pk_cols:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS memories_v53 (
                        category TEXT NOT NULL,
                        key TEXT NOT NULL,
                        value TEXT NOT NULL,
                        app_scope TEXT NOT NULL DEFAULT '',
                        updated_at REAL NOT NULL,
                        hit_count INTEGER DEFAULT 0,
                        PRIMARY KEY (category, key, app_scope)
                    );
                    INSERT OR REPLACE INTO memories_v53 (category, key, value, app_scope, updated_at, hit_count)
                    SELECT category, key, value, COALESCE(app_scope, ''), updated_at, COALESCE(hit_count, 0)
                    FROM memories;
                    DROP TABLE memories;
                    ALTER TABLE memories_v53 RENAME TO memories;
                    """
                )

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    app_scope TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL,
                    hit_count INTEGER DEFAULT 0,
                    PRIMARY KEY (category, key, app_scope)
                );

                CREATE TABLE IF NOT EXISTS habit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signature TEXT NOT NULL,
                    label TEXT NOT NULL,
                    weekday INTEGER NOT NULL,
                    hour_bucket INTEGER NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS dismissed_habits (
                    signature TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    def remember(
        self,
        *,
        category: str,
        key: str,
        value: str,
        app_scope: str = "",
    ) -> dict[str, Any]:
        valid_cats = {"asset_path", "system_entry", "taste_style", "app_lesson", "preference"}
        cat = category if category in valid_cats else "preference"
        clean_key = key.strip()
        clean_val = value.strip()
        clean_scope = app_scope.strip()
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (category, key, value, app_scope, updated_at, hit_count)
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(category, key, app_scope) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (cat, clean_key, clean_val, clean_scope, now),
            )
        return {"ok": True, "category": cat, "key": clean_key, "value": clean_val, "app_scope": clean_scope}

    def forget(self, category: str, key: str, app_scope: str | None = None) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            if app_scope is not None and app_scope != "":
                cur = conn.execute(
                    "DELETE FROM memories WHERE category=? AND key=? AND lower(app_scope)=?",
                    (category, key, app_scope.strip().lower()),
                )
            else:
                cur = conn.execute("DELETE FROM memories WHERE category=? AND key=?", (category, key))
            return {"ok": True, "deleted": cur.rowcount > 0}

    def recall(self, query: str = "", category: str = "", app_scope: str = "", limit: int = 25) -> list[dict[str, Any]]:
        q_low = (query or "").strip().lower()
        ws_tokens = [t.strip() for t in re.split(r"[\s,，。！？；：、/\\|]+", q_low) if len(t.strip()) >= 2]
        ascii_words = re.findall(r"[a-z0-9_\-]{2,}", q_low)
        cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", q_low)
        cjk_bigrams: list[str] = []
        for run in cjk_runs:
            for i in range(len(run) - 1):
                cjk_bigrams.append(run[i : i + 2])
        all_grams = set(ws_tokens) | set(ascii_words) | set(cjk_bigrams)

        with self._lock, self._connect() as conn:
            sql = "SELECT * FROM memories WHERE 1=1"
            params: list[Any] = []
            if category:
                sql += " AND category=?"
                params.append(category)
            if app_scope:
                sql += " AND (app_scope='' OR lower(app_scope)=?)"
                params.append(app_scope.strip().lower())
            sql += " ORDER BY updated_at DESC"
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

            if q_low:
                scored: list[tuple[int, dict[str, Any]]] = []
                taste_rows: list[tuple[int, dict[str, Any]]] = []
                for r in rows:
                    k_low = str(r["key"]).strip().lower()
                    v_low = str(r["value"]).strip().lower()
                    s_low = str(r["app_scope"]).strip().lower()
                    hay = f"{k_low} {v_low} {s_low}"
                    score = 0
                    if len(k_low) >= 2 and k_low in q_low:
                        score += 20
                    if len(q_low) >= 2 and q_low in hay:
                        score += 12
                    if app_scope and s_low == app_scope.strip().lower():
                        score += 4
                    for g in all_grams:
                        if g in k_low:
                            score += 4
                        elif g in hay:
                            score += 1

                    if r["category"] == "taste_style":
                        taste_rows.append((max(score, 1), r))
                    elif score > 0:
                        scored.append((score, r))

                scored.sort(key=lambda item: (item[0], item[1]["updated_at"]), reverse=True)
                taste_rows.sort(key=lambda item: (item[0], item[1]["updated_at"]), reverse=True)

                # Reserve slots for top global `taste_style` entries so personal style is NEVER drowned out by 200+ bulk rows!
                reserved_tastes = [item[1] for item in taste_rows[: min(3, limit)]]
                seen_ids = {(m["category"], m["key"], m["app_scope"]) for m in reserved_tastes}
                matched: list[dict[str, Any]] = []
                # Put high-confidence query matches first, then ensure reserved_tastes are always included within `limit`
                top_budget = max(0, limit - len(reserved_tastes))
                for _, cand in scored:
                    cid = (cand["category"], cand["key"], cand["app_scope"])
                    if cid not in seen_ids and len(matched) < top_budget:
                        matched.append(cand)
                        seen_ids.add(cid)
                matched.extend(reserved_tastes)
                for _, cand in scored:
                    if len(matched) >= limit:
                        break
                    cid = (cand["category"], cand["key"], cand["app_scope"])
                    if cid not in seen_ids:
                        matched.append(cand)
                        seen_ids.add(cid)
            else:
                matched = rows[:limit]

            for m in matched:
                conn.execute(
                    "UPDATE memories SET hit_count = hit_count + 1 WHERE category=? AND key=? AND app_scope=?",
                    (m["category"], m["key"], m["app_scope"]),
                )
            return matched

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM memories ORDER BY category, updated_at DESC").fetchall()]

    # --- Proactive Habit Sniffer (#18 会主动，但有分寸) ---

    def log_workflow_event(self, app_name: str, action_kind: str, label: str = "") -> None:
        if not app_name or action_kind in ("snapshot", "doctor"):
            return
        lt = time.localtime()
        sig = f"{app_name.strip().lower()}::{action_kind}"
        human_label = label or f"在「{app_name}」执行 {action_kind}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO habit_events (signature, label, weekday, hour_bucket, created_at) VALUES (?, ?, ?, ?, ?)",
                (sig, human_label, lt.tm_wday, lt.tm_hour, time.time()),
            )

    def get_proactive_suggestions(self, min_occurrences: int = 3) -> list[dict[str, Any]]:
        weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT h.signature, h.label, h.weekday, COUNT(*) as cnt
                FROM habit_events h
                LEFT JOIN dismissed_habits d ON h.signature = d.signature
                WHERE d.signature IS NULL
                GROUP BY h.signature, h.weekday
                HAVING cnt >= ?
                ORDER BY cnt DESC
                LIMIT 3
                """,
                (min_occurrences,),
            ).fetchall()

        suggestions = []
        for r in rows:
            wname = weekday_names[int(r["weekday"]) % 7]
            suggestions.append(
                {
                    "signature": r["signature"],
                    "occurrences": r["cnt"],
                    "prompt": f"发现你在{wname}多次重复「{r['label']}」，以后需要我自动替你准备吗？",
                }
            )
        return suggestions

    def dismiss_habit(self, signature: str, status: str = "dismissed") -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO dismissed_habits (signature, status, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(signature) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at
                """,
                (signature, status, time.time()),
            )
        return {"ok": True, "signature": signature, "status": status}
