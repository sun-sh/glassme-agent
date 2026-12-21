"""SQLite persistence layer for GlassMe: bi-temporal memories, immutable state snapshots, and gated action drafts."""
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
    """Zero-ops SQLite store supporting inspectable memory governance and Time-Travel snapshot trees."""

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
                    confidence REAL NOT NULL,
                    status TEXT NOT NULL,
                    valid_from TEXT NOT NULL,
                    valid_to TEXT,
                    supersedes_id TEXT,
                    gate_reason TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id, status);

                CREATE TABLE IF NOT EXISTS snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    parent_snapshot_id TEXT,
                    node_name TEXT NOT NULL,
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
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                """
            )

    # --- Memory Operations ---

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
                    confidence, status, valid_from, valid_to, supersedes_id, gate_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mem_id,
                    session_id,
                    content,
                    category,
                    subject_owner,
                    provenance,
                    round(confidence, 3),
                    status,
                    now,
                    valid_to,
                    supersedes_id,
                    gate_reason,
                    now,
                ),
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
    ) -> dict[str, Any] | None:
        existing = self.get_memory(mem_id)
        if not existing:
            return None
        new_content = content if content is not None else existing["content"]
        new_status = status if status is not None else existing["status"]
        new_owner = subject_owner if subject_owner is not None else existing["subject_owner"]
        new_reason = gate_reason if gate_reason is not None else existing["gate_reason"]
        new_valid_to = utc_now_iso() if new_status in ("superseded", "rejected", "expired") else None
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE memories
                SET content = ?, status = ?, subject_owner = ?, gate_reason = ?, valid_to = COALESCE(?, valid_to)
                WHERE id = ?
                """,
                (new_content, new_status, new_owner, new_reason, new_valid_to, mem_id),
            )
        return self.get_memory(mem_id)

    # --- Snapshot Operations (Time-Travel / Fork) ---

    def save_snapshot(
        self,
        *,
        session_id: str,
        run_id: str,
        node_name: str,
        state: dict[str, Any],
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
                    node_name, state_json, latency_ms, token_usage_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id,
                    session_id,
                    run_id,
                    parent_snapshot_id,
                    node_name,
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
            return item

    def resolve_draft(self, draft_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE action_drafts SET status = ?, resolved_at = ? WHERE draft_id = ?",
                (status, now, draft_id),
            )
        return self.get_draft(draft_id)
