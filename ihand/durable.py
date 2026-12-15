"""Crash-Safe Multi-Day Durable Job Engine & Event Watchers — v5.4 Hardened (#4 能干长活).

Persists long-running jobs, claimed events, and O(1) per-step execution progress in SQLite WAL
(`~/.invisible-hand/memory.db` -> `durable_jobs` + `durable_job_steps`):
- Atomic single-claim job transition (`waiting -> running`) with immediate `claimed_event_json` persistence
  so transient file triggers deleted before a crash are NEVER lost (`P1-03`).
- O(1) per-step `inflight` / `done` ledger (`durable_job_steps`) reconciled with `audit.jsonl` on crash recovery
  so confirmed steps execute AT MOST ONCE across `SIGKILL` restarts (`P1-02`).
- Immediate cooperative cancellation (`paused`) + CAS-guarded `complete_job` (`WHERE status='running'`)
  so paused active/queued jobs stop immediately and old runners can never overwrite `paused` (`P1-01`).
"""
from __future__ import annotations

import glob
import json
import math
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

VALID_WATCHER_KINDS = {"after_seconds", "file_glob", "window_text", "manual_checkpoint"}


class DurableJobEngine:
    def __init__(self, state_dir: Path | None = None):
        base = state_dir or (Path.home() / ".invisible-hand")
        base.mkdir(parents=True, exist_ok=True)
        self.db_path = base / "memory.db"
        self._lock = threading.RLock()
        self._active_in_this_process: set[str] = set()
        self._paused_ids: set[str] = set()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=15.0)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS durable_jobs (
                    job_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    goal TEXT DEFAULT '',
                    status TEXT NOT NULL,          -- waiting | running | completed | paused | failed
                    watcher_kind TEXT NOT NULL,    -- file_glob | window_text | after_seconds | manual_checkpoint
                    watcher_config_json TEXT NOT NULL,
                    checkpoint_json TEXT DEFAULT '{}',
                    playbook_name TEXT DEFAULT '',
                    playbook_vars_json TEXT DEFAULT '{}',
                    claimed_event_json TEXT DEFAULT '{}',
                    exec_progress_json TEXT DEFAULT '{}',
                    result_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS durable_job_steps (
                    job_id TEXT NOT NULL,
                    step_num INTEGER NOT NULL,
                    state TEXT NOT NULL,           -- inflight | done
                    step_json TEXT DEFAULT '{}',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (job_id, step_num)
                );
                """
            )
            cols = {str(r["name"]) for r in self._conn.execute("PRAGMA table_info(durable_jobs)").fetchall()}
            if "claimed_event_json" not in cols:
                self._conn.execute("ALTER TABLE durable_jobs ADD COLUMN claimed_event_json TEXT DEFAULT '{}'")
            if "exec_progress_json" not in cols:
                self._conn.execute("ALTER TABLE durable_jobs ADD COLUMN exec_progress_json TEXT DEFAULT '{}'")
            # Pre-populate paused set from persisted DB state
            for r in self._conn.execute("SELECT job_id FROM durable_jobs WHERE status='paused'").fetchall():
                self._paused_ids.add(str(r["job_id"]))
            self._conn.commit()
            # IMPORTANT: Do NOT blindly reset `status='running'` back to `'waiting'` on startup!
            # Keeping `status='running'` preserves claimed transient events (`claimed_event_json`) and
            # per-step progress (`durable_job_steps`) so `check_due_jobs()` resumes interrupted jobs cleanly!

    def create_job(
        self,
        *,
        title: str,
        goal: str = "",
        watcher_kind: str = "after_seconds",
        watcher_config: dict[str, Any] | None = None,
        checkpoint: dict[str, Any] | None = None,
        playbook_name: str = "",
        playbook_vars: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if watcher_kind not in VALID_WATCHER_KINDS:
            raise ValueError(f"不支持的 watcher_kind: {watcher_kind!r}（可选：{sorted(VALID_WATCHER_KINDS)}）")
        if not title or not title.strip():
            raise ValueError("title 不能为空")

        jid = "job_" + secrets.token_hex(4)
        now = time.time()
        wcfg = dict(watcher_config or {})

        if watcher_kind == "after_seconds":
            raw_sec = wcfg.get("seconds", 60)
            if isinstance(raw_sec, bool):
                raise ValueError(f"seconds 必须为数值，收到: {raw_sec!r}")
            try:
                delay = float(raw_sec)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"seconds 必须为有效数值，收到: {raw_sec!r}") from exc
            if math.isnan(delay) or math.isinf(delay) or delay < 0:
                raise ValueError(f"seconds 必须为非负有限数值，收到: {raw_sec!r}")
            wcfg["wake_at"] = now + delay
        elif watcher_kind == "file_glob":
            pattern = os.path.expanduser(str(wcfg.get("pattern", "")).strip())
            if not pattern:
                raise ValueError("file_glob 必须提供非空 pattern")
            wcfg["pattern"] = pattern
            if not wcfg.get("trigger_on_existing", False):
                wcfg["baseline_files"] = sorted(f for f in glob.glob(pattern) if os.path.isfile(f))
        elif watcher_kind == "window_text":
            if not str(wcfg.get("app_name", "")).strip() or not str(wcfg.get("contains", "")).strip():
                raise ValueError("window_text 必须同时提供 app_name 与 contains")

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO durable_jobs
                (job_id, title, goal, status, watcher_kind, watcher_config_json, checkpoint_json,
                 playbook_name, playbook_vars_json, claimed_event_json, exec_progress_json, result_json,
                 created_at, updated_at)
                VALUES (?, ?, ?, 'waiting', ?, ?, ?, ?, ?, '{}', '{}', '{}', ?, ?)
                """,
                (
                    jid,
                    title.strip(),
                    goal.strip(),
                    watcher_kind,
                    json.dumps(wcfg, ensure_ascii=False),
                    json.dumps(checkpoint or {}, ensure_ascii=False),
                    playbook_name.strip(),
                    json.dumps(playbook_vars or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_job(jid) or {"ok": False}

    def save_checkpoint(self, job_id: str, checkpoint: dict[str, Any], status: str = "waiting") -> dict[str, Any]:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE durable_jobs SET checkpoint_json=?, status=?, updated_at=? WHERE job_id=?",
                (json.dumps(checkpoint, ensure_ascii=False), status, now, job_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise KeyError(f"长任务 {job_id!r} 不存在")
            if status == "paused":
                self._paused_ids.add(job_id)
            else:
                self._paused_ids.discard(job_id)
        return self.get_job(job_id) or {"ok": False, "code": "JOB_NOT_FOUND"}

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            if job_id in self._paused_ids:
                return True
            row = self._conn.execute("SELECT status FROM durable_jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                return True
            st = str(row["status"])
            if st == "paused":
                self._paused_ids.add(job_id)
                return True
            return False

    def record_step_inflight(self, job_id: str, step_num: int, meta: dict[str, Any] | None = None) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO durable_job_steps (job_id, step_num, state, step_json, updated_at)
                VALUES (?, ?, 'inflight', ?, ?)
                ON CONFLICT(job_id, step_num) DO UPDATE SET
                    state=CASE WHEN durable_job_steps.state='done' THEN 'done' ELSE 'inflight' END,
                    updated_at=excluded.updated_at
                """,
                (job_id, int(step_num), json.dumps(meta or {"step": step_num}, ensure_ascii=False), now),
            )
            self._conn.commit()

    def record_step_done(self, job_id: str, step_num: int, step_entry: dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO durable_job_steps (job_id, step_num, state, step_json, updated_at)
                VALUES (?, ?, 'done', ?, ?)
                ON CONFLICT(job_id, step_num) DO UPDATE SET
                    state='done',
                    step_json=excluded.step_json,
                    updated_at=excluded.updated_at
                """,
                (job_id, int(step_num), json.dumps(step_entry, ensure_ascii=False, default=str), now),
            )
            self._conn.commit()

    def get_recorded_steps(self, job_id: str) -> tuple[list[dict[str, Any]], list[int]]:
        """Return `(done_step_entries_sorted, inflight_step_nums)` for crash-recovery reconciliation."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT step_num, state, step_json FROM durable_job_steps WHERE job_id=? ORDER BY step_num ASC",
                (job_id,),
            ).fetchall()
        done_entries: list[dict[str, Any]] = []
        inflight_nums: list[int] = []
        for r in rows:
            snum = int(r["step_num"])
            if str(r["state"]) == "done":
                try:
                    obj = json.loads(r["step_json"] or "{}")
                except Exception:
                    obj = {"step": snum, "ok": True, "code": "RECOVERED"}
                obj.setdefault("step", snum)
                done_entries.append(obj)
            else:
                inflight_nums.append(snum)
        return done_entries, inflight_nums

    def complete_job(self, job_id: str, result: dict[str, Any], failed: bool = False) -> bool:
        """CAS-guarded completion: NEVER overwrite a `paused` job with `completed` or `failed`!"""
        now = time.time()
        with self._lock:
            self._active_in_this_process.discard(job_id)
            row = self._conn.execute(
                "SELECT status, claimed_event_json, result_json FROM durable_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if row is None:
                return False
            cur_status = str(row["status"])
            if job_id in self._paused_ids or cur_status == "paused":
                # Preserve `status='paused'` while recording verifiable partial execution metadata!
                existing_res = json.loads(row["result_json"] or "{}")
                merged_res = {
                    **existing_res,
                    **result,
                    "paused": True,
                    "final_status": "paused",
                }
                self._conn.execute(
                    "UPDATE durable_jobs SET result_json=?, updated_at=? WHERE job_id=? AND status='paused'",
                    (json.dumps(merged_res, ensure_ascii=False, default=str), now, job_id),
                )
                self._conn.commit()
                return False

            st = "failed" if failed else "completed"
            cur = self._conn.execute(
                "UPDATE durable_jobs SET status=?, result_json=?, updated_at=? WHERE job_id=? AND status='running'",
                (st, json.dumps(result, ensure_ascii=False, default=str), now, job_id),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def record_paused_outcome(self, job_id: str, partial_result: dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            self._active_in_this_process.discard(job_id)
            row = self._conn.execute("SELECT result_json FROM durable_jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                return
            existing_res = json.loads(row["result_json"] or "{}")
            merged = {**existing_res, **partial_result, "paused": True, "final_status": "paused"}
            self._conn.execute(
                "UPDATE durable_jobs SET status='paused', result_json=?, updated_at=? WHERE job_id=?",
                (json.dumps(merged, ensure_ascii=False, default=str), now, job_id),
            )
            self._conn.commit()

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT status, claimed_event_json, result_json FROM durable_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if row is None:
                return {"ok": False, "code": "JOB_NOT_FOUND", "job_id": job_id, "message": f"长任务 {job_id!r} 不存在"}
            self._paused_ids.add(job_id)
            done_steps, _ = self.get_recorded_steps(job_id)
            claimed_ev = json.loads(row["claimed_event_json"] or "{}")
            existing_res = json.loads(row["result_json"] or "{}")
            paused_res = dict(existing_res)
            if claimed_ev and "event" not in paused_res:
                paused_res["event"] = claimed_ev
            paused_res["paused"] = True
            paused_res["paused_at"] = now
            paused_res["completed_steps_at_pause"] = len(done_steps)
            self._conn.execute(
                "UPDATE durable_jobs SET status='paused', result_json=?, updated_at=? WHERE job_id=?",
                (json.dumps(paused_res, ensure_ascii=False, default=str), now, job_id),
            )
            self._conn.commit()
            return {"ok": True, "job_id": job_id, "status": "paused"}

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM durable_jobs WHERE job_id=?", (job_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_jobs(self, status: str = "", limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM durable_jobs WHERE status=? ORDER BY updated_at DESC LIMIT ?", (status, limit)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM durable_jobs ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
            return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "title": row["title"],
            "goal": row["goal"],
            "status": row["status"],
            "watcher_kind": row["watcher_kind"],
            "watcher_config": json.loads(row["watcher_config_json"] or "{}"),
            "checkpoint": json.loads(row["checkpoint_json"] or "{}"),
            "playbook_name": row["playbook_name"],
            "playbook_vars": json.loads(row["playbook_vars_json"] or "{}"),
            "result": json.loads(row["result_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def check_due_jobs(
        self,
        window_text_probe: Callable[[str], str] | None = None,
        *,
        recover_only: bool = False,
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Claim both:
        1) Any crash-interrupted `running` jobs from a dead prior process (using their persisted `claimed_event_json`!), AND
        2) Newly triggered `waiting` jobs (unless `recover_only=True`).
        """
        claimed: list[tuple[dict[str, Any], dict[str, Any]]] = []
        now = time.time()

        # Phase 1: Resume crash-interrupted `running` jobs not yet active in THIS process!
        with self._lock:
            running_rows = self._conn.execute(
                "SELECT * FROM durable_jobs WHERE status='running' ORDER BY created_at ASC"
            ).fetchall()
            for r in running_rows:
                jid = str(r["job_id"])
                if jid in self._active_in_this_process or jid in self._paused_ids:
                    continue
                self._active_in_this_process.add(jid)
                job_dict = self._row_to_dict(r)
                saved_ev = json.loads(r["claimed_event_json"] or "{}")
                if not saved_ev:
                    saved_ev = (job_dict.get("result") or {}).get("event") or {"matched": "recovered_after_crash", "ts": now}
                job_dict["_recovered_from_crash"] = True
                claimed.append((job_dict, saved_ev))

        if recover_only:
            return claimed

        # Phase 2: Evaluate `waiting` jobs in FIFO creation order (`created_at ASC`)
        with self._lock:
            w_rows = self._conn.execute(
                "SELECT * FROM durable_jobs WHERE status='waiting' ORDER BY created_at ASC LIMIT 80"
            ).fetchall()
            waiting = [self._row_to_dict(r) for r in w_rows]
        candidates: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []

        for job in waiting:
            kind = job["watcher_kind"]
            cfg = dict(job["watcher_config"] or {})

            if kind == "after_seconds":
                wake_at = float(cfg.get("wake_at", 0))
                if now >= wake_at:
                    candidates.append((job, {"matched": "timer_elapsed", "ts": now}, cfg))

            elif kind == "file_glob":
                pat = str(cfg.get("pattern", ""))
                if pat:
                    baseline = set(cfg.get("baseline_files") or [])
                    cur_files = sorted(f for f in glob.glob(pat) if os.path.isfile(f))
                    new_files = [f for f in cur_files if f not in baseline]
                    if new_files:
                        updated_cfg = dict(cfg)
                        updated_cfg["baseline_files"] = sorted(baseline | set(new_files))
                        candidates.append((job, {"matched": "new_files", "files": new_files, "first_file": new_files[0]}, updated_cfg))

            elif kind == "window_text" and window_text_probe is not None:
                app_n = str(cfg.get("app_name", ""))
                needle = str(cfg.get("contains", "")).strip()
                if app_n and needle:
                    hay = window_text_probe(app_n)
                    if needle.lower() in hay.lower():
                        candidates.append((job, {"matched": "window_text_found", "app": app_n, "keyword": needle}, cfg))

        if candidates:
            with self._lock:
                for job, ev, new_cfg in candidates:
                    jid = job["job_id"]
                    if jid in self._paused_ids:
                        continue
                    ev_json = json.dumps(ev, ensure_ascii=False, default=str)
                    init_res_json = json.dumps({"event": ev, "claimed_at": time.time()}, ensure_ascii=False, default=str)
                    cur = self._conn.execute(
                        """
                        UPDATE durable_jobs
                        SET status='running',
                            watcher_config_json=?,
                            claimed_event_json=?,
                            result_json=?,
                            updated_at=?
                        WHERE job_id=? AND status='waiting'
                        """,
                        (json.dumps(new_cfg, ensure_ascii=False), ev_json, init_res_json, time.time(), jid),
                    )
                    if cur.rowcount == 1:
                        self._active_in_this_process.add(jid)
                        job_copy = dict(job)
                        job_copy["status"] = "running"
                        job_copy["watcher_config"] = new_cfg
                        claimed.append((job_copy, ev))
                self._conn.commit()

        return claimed
