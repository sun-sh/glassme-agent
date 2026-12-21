"""SQLite persistence layer for GlassMe v2: bi-temporal graph memories, snapshots, drafts, and tool audit logs."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import DB_PATH


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    """Zero-ops SQLite store supporting A-MEM memory graphs, Time-Travel snapshots, write-gated drafts, and audit logs."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL,
                    subject_owner TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    taint_level TEXT NOT NULL DEFAULT 'clean',
                    importance REAL NOT NULL DEFAULT 6.0,
                    confidence REAL NOT NULL,
                    status TEXT NOT NULL,
                    valid_from TEXT NOT NULL,
                    valid_to TEXT,
                    supersedes_id TEXT,
                    gate_reason TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id, status);

                CREATE TABLE IF NOT EXISTS memory_links (
                    link_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    source_memory_id TEXT NOT NULL,
                    target_memory_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 0.8,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_links_session ON memory_links(session_id);

                CREATE TABLE IF NOT EXISTS snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    parent_snapshot_id TEXT,
                    node_name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'completed',
                    state_json TEXT NOT NULL,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    token_usage_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_snapshots_session ON snapshots(session_id, created_at);

                CREATE TABLE IF NOT EXISTS action_drafts (
                    draft_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    execution_result_json TEXT,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS tool_audit_logs (
                    log_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    permission TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 1,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    error_msg TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )

    # --- Memory & Graph Operations ---

    def add_memory(
        self,
        *,
        session_id: str,
        content: str,
        category: str,
        subject_owner: str,
        provenance: str,
        confidence: float,
        status: str,
        importance: float = 6.0,
        taint_level: str = "clean",
        gate_reason: str = "",
        supersedes_id: str | None = None,
        valid_to: str | None = None,
    ) -> dict[str, Any]:
        mem_id = f"mem_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.connect() as conn:
            if supersedes_id:
                conn.execute(
                    "UPDATE memories SET status = 'superseded', valid_to = ? WHERE id = ? AND session_id = ?",
                    (now, supersedes_id, session_id),
                )
            conn.execute(
                """
                INSERT INTO memories (
                    id, session_id, content, category, subject_owner, provenance,
                    taint_level, importance, confidence, status, valid_from, valid_to,
                    supersedes_id, gate_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mem_id,
                    session_id,
                    content,
                    category,
                    subject_owner,
                    provenance,
                    taint_level,
                    round(importance, 2),
                    round(confidence, 3),
                    status,
                    now,
                    valid_to,
                    supersedes_id,
                    gate_reason,
                    now,
                ),
            )
        if supersedes_id:
            self.add_memory_link(
                session_id=session_id,
                source_memory_id=mem_id,
                target_memory_id=supersedes_id,
                relation="supersedes",
                weight=1.0,
            )
        return self.get_memory(mem_id)  # type: ignore[return-value]

    def get_memory(self, mem_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
            return dict(row) if row else None

    def list_memories(self, session_id: str, status: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM memories WHERE session_id = ? AND status = ? ORDER BY created_at DESC",
                    (session_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memories WHERE session_id = ? ORDER BY created_at DESC",
                    (session_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def update_memory(
        self,
        mem_id: str,
        *,
        content: str | None = None,
        status: str | None = None,
        subject_owner: str | None = None,
        gate_reason: str | None = None,
        importance: float | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_memory(mem_id)
        if not existing:
            return None
        new_content = content if content is not None else existing["content"]
        new_status = status if status is not None else existing["status"]
        new_owner = subject_owner if subject_owner is not None else existing["subject_owner"]
        new_reason = gate_reason if gate_reason is not None else existing["gate_reason"]
        new_imp = importance if importance is not None else existing["importance"]
        new_valid_to = utc_now_iso() if new_status in ("superseded", "rejected", "expired") else None
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE memories
                SET content = ?, status = ?, subject_owner = ?, gate_reason = ?, importance = ?,
                    valid_to = COALESCE(?, valid_to)
                WHERE id = ?
                """,
                (new_content, new_status, new_owner, new_reason, new_imp, new_valid_to, mem_id),
            )
        return self.get_memory(mem_id)

    def add_memory_link(
        self,
        *,
        session_id: str,
        source_memory_id: str,
        target_memory_id: str,
        relation: str,
        weight: float = 0.8,
    ) -> dict[str, Any]:
        link_id = f"lnk_{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_links (link_id, session_id, source_memory_id, target_memory_id, relation, weight, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (link_id, session_id, source_memory_id, target_memory_id, relation, round(weight, 3), now),
            )
        return {
            "link_id": link_id,
            "session_id": session_id,
            "source_memory_id": source_memory_id,
            "target_memory_id": target_memory_id,
            "relation": relation,
            "weight": round(weight, 3),
            "created_at": now,
        }

    def list_memory_links(self, session_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memory_links WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Snapshot Operations (Time-Travel & 2-Phase Co-Plan) ---

    def save_snapshot(
        self,
        *,
        session_id: str,
        run_id: str,
        node_name: str,
        state: dict[str, Any],
        status: str = "completed",
        parent_snapshot_id: str | None = None,
        latency_ms: int = 0,
        token_usage: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        snap_id = f"snap_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        usage = token_usage or {"prompt_tokens": 0, "completion_tokens": 0}
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO snapshots (
                    snapshot_id, session_id, run_id, parent_snapshot_id,
                    node_name, status, state_json, latency_ms, token_usage_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id,
                    session_id,
                    run_id,
                    parent_snapshot_id,
                    node_name,
                    status,
                    json.dumps(state, ensure_ascii=False),
                    latency_ms,
                    json.dumps(usage, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_snapshot(snap_id)  # type: ignore[return-value]

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["state"] = json.loads(item.pop("state_json"))
            item["token_usage"] = json.loads(item.pop("token_usage_json"))
            return item

    def list_snapshots(self, session_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM snapshots WHERE session_id = ? ORDER BY created_at ASC",
                (session_id,),
            ).fetchall()
            out = []
            for row in rows:
                item = dict(row)
                item["state"] = json.loads(item.pop("state_json"))
                item["token_usage"] = json.loads(item.pop("token_usage_json"))
                out.append(item)
            return out

    # --- Write-Gated Action Drafts ---

    def create_draft(
        self, *, session_id: str, tool_name: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        draft_id = f"draft_{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO action_drafts (draft_id, session_id, tool_name, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, 'pending_approval', ?)
                """,
                (draft_id, session_id, tool_name, json.dumps(payload, ensure_ascii=False), now),
            )
        return self.get_draft(draft_id)  # type: ignore[return-value]

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM action_drafts WHERE draft_id = ?", (draft_id,)
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json"))
            raw_res = item.pop("execution_result_json", None)
            item["execution_result"] = json.loads(raw_res) if raw_res else None
            return item

    def resolve_draft(
        self, draft_id: str, status: str, execution_result: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE action_drafts
                SET status = ?, execution_result_json = ?, resolved_at = ?
                WHERE draft_id = ?
                """,
                (
                    status,
                    json.dumps(execution_result, ensure_ascii=False) if execution_result else None,
                    now,
                    draft_id,
                ),
            )
        return self.get_draft(draft_id)

    # --- Tool Audit Logs ---

    def record_tool_audit(
        self,
        *,
        session_id: str,
        tool_name: str,
        permission: str,
        args: dict[str, Any],
        ok: bool,
        attempts: int,
        latency_ms: int,
        error_msg: str = "",
    ) -> dict[str, Any]:
        log_id = f"aud_{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tool_audit_logs (
                    log_id, session_id, tool_name, permission, args_json, ok, attempts, latency_ms, error_msg, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    session_id,
                    tool_name,
                    permission,
                    json.dumps(args, ensure_ascii=False),
                    1 if ok else 0,
                    attempts,
                    latency_ms,
                    error_msg,
                    now,
                ),
            )
        return {
            "log_id": log_id,
            "tool_name": tool_name,
            "permission": permission,
            "ok": ok,
            "attempts": attempts,
            "latency_ms": latency_ms,
            "error_msg": error_msg,
            "created_at": now,
        }

    def list_tool_audits(self, session_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tool_audit_logs WHERE session_id = ? ORDER BY created_at DESC LIMIT 30",
                (session_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["ok"] = bool(d["ok"])
                d["args"] = json.loads(d.pop("args_json"))
                out.append(d)
            return out
