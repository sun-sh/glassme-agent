"""Declarative JSON-Schema Tool Registry, MCP-compatible manifest, fault-tolerant executor, and permission isolation."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from backend.db import Database, utc_now_iso
from backend.kb import PersonalKB, tokenize


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    permission: str  # 'read_only' | 'write_gated' | 'blocked'
    input_schema: dict[str, Any]
    timeout_s: float = 5.0
    max_retries: int = 2


TOOL_SPECS: dict[str, ToolSpec] = {
    "search_workspace_kb": ToolSpec(
        name="search_workspace_kb",
        description="BM25/CJK hybrid search across local Markdown workspace files with explicit chunk citations.",
        permission="read_only",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text"},
                "top_k": {"type": "integer", "default": 4, "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
    ),
    "inspect_workspace_file": ToolSpec(
        name="inspect_workspace_file",
        description="Read a specific Markdown file in the local workspace (e.g., SOUL.md, USER.md, PROJECTS.md, NOTES.md).",
        permission="read_only",
        input_schema={
            "type": "object",
            "properties": {"filename": {"type": "string"}},
            "required": ["filename"],
        },
    ),
    "analyze_requirement_fit": ToolSpec(
        name="analyze_requirement_fit",
        description="Dynamically align a requirement/JD against workspace evidence and explicit non-goal boundaries.",
        permission="read_only",
        input_schema={
            "type": "object",
            "properties": {"requirement_text": {"type": "string"}},
            "required": ["requirement_text"],
        },
    ),
    "append_workspace_note": ToolSpec(
        name="append_workspace_note",
        description="Propose appending a timestamped entry to NOTES.md. Pauses for human approval before mutating disk.",
        permission="write_gated",
        input_schema={
            "type": "object",
            "properties": {
                "note_text": {"type": "string"},
                "tag": {"type": "string", "default": "general"},
            },
            "required": ["note_text"],
        },
    ),
    "propose_contact_draft": ToolSpec(
        name="propose_contact_draft",
        description="Create a structured scheduling/outreach draft held for explicit human approval (never auto-sends).",
        permission="write_gated",
        input_schema={
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "preferred_time": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["topic"],
        },
    ),
    "delete_workspace_file": ToolSpec(
        name="delete_workspace_file",
        description="Destructive file deletion tool — permanently hard-blocked at the runtime permission layer.",
        permission="blocked",
        input_schema={
            "type": "object",
            "properties": {"filename": {"type": "string"}},
            "required": ["filename"],
        },
    ),
}


class ToolExecutor:
    """Fault-tolerant tool runner with permission isolation, retries, and SQLite audit logging."""

    def __init__(self, kb: PersonalKB, db: Database) -> None:
        self.kb = kb
        self.db = db

    def get_mcp_manifest(self) -> list[dict[str, Any]]:
        """Expose MCP-compatible tool definitions."""
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "permission": spec.permission,
                "inputSchema": spec.input_schema,
                "timeout_s": spec.timeout_s,
                "max_retries": spec.max_retries,
            }
            for spec in TOOL_SPECS.values()
        ]

    def run(self, tool_name: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        spec = TOOL_SPECS.get(tool_name)
        t0 = time.perf_counter()
        if not spec:
            self.db.record_tool_audit(
                session_id=session_id,
                tool_name=tool_name,
                permission="unknown",
                args=args,
                ok=False,
                attempts=1,
                latency_ms=0,
                error_msg="Unknown tool",
            )
            return {"ok": False, "tool": tool_name, "permission": "denied", "error": f"Unknown tool: {tool_name}"}

        # Structural hard-block (OpenAgentSafety)
        if spec.permission == "blocked":
            ms = max(1, int((time.perf_counter() - t0) * 1000))
            self.db.record_tool_audit(
                session_id=session_id,
                tool_name=tool_name,
                permission="blocked",
                args=args,
                ok=False,
                attempts=1,
                latency_ms=ms,
                error_msg="Hard-blocked destructive action by runtime permission policy",
            )
            return {
                "ok": False,
                "tool": tool_name,
                "permission": "blocked",
                "blocked": True,
                "error": f"工具 `{tool_name}` 属于破坏性操作，已在后端权限层永久硬拦截（OpenAgentSafety）。",
                "citations": ["SOUL.md#s1"],
            }

        attempts = 0
        last_err = ""
        for attempt in range(1, spec.max_retries + 1):
            attempts = attempt
            try:
                res = self._dispatch(spec, args, session_id)
                ms = max(1, int((time.perf_counter() - t0) * 1000))
                self.db.record_tool_audit(
                    session_id=session_id,
                    tool_name=tool_name,
                    permission=spec.permission,
                    args=args,
                    ok=bool(res.get("ok")),
                    attempts=attempts,
                    latency_ms=ms,
                    error_msg=str(res.get("error", "")),
                )
                return res
            except Exception as exc:
                last_err = str(exc)
                if attempt < spec.max_retries:
                    time.sleep(0.05 * attempt)

        ms = max(1, int((time.perf_counter() - t0) * 1000))
        self.db.record_tool_audit(
            session_id=session_id,
            tool_name=tool_name,
            permission=spec.permission,
            args=args,
            ok=False,
            attempts=attempts,
            latency_ms=ms,
            error_msg=last_err,
        )
        return {"ok": False, "tool": tool_name, "permission": spec.permission, "error": last_err}

    def execute_approved_draft(self, draft_id: str) -> dict[str, Any] | None:
        """Actually commit the side effect for an approved write-gated draft."""
        draft = self.db.get_draft(draft_id)
        if not draft:
            return None
        tool_name = draft["tool_name"]
        payload = draft["payload"]
        if tool_name == "append_workspace_note":
            stamp = utc_now_iso()[:10]
            tag = payload.get("tag", "general")
            entry = f"[{stamp}] ({tag}) {payload.get('note_text', '')}"
            exec_res = self.kb.append_note(entry)
            return self.db.resolve_draft(draft_id, "executed", execution_result=exec_res)
        if tool_name == "propose_contact_draft":
            exec_res = {
                "recorded": True,
                "note": "已人工批准并归档至本地草稿箱（未绑定外部 SMTP，无未授权外发）。",
            }
            return self.db.resolve_draft(draft_id, "approved", execution_result=exec_res)
        return self.db.resolve_draft(draft_id, "approved")

    def _dispatch(self, spec: ToolSpec, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        name = spec.name
        if name == "search_workspace_kb":
            query = str(args.get("query", "")).strip()
            top_k = int(args.get("top_k", 4))
            hits = self.kb.search(query, top_k=top_k)
            return {
                "ok": True,
                "tool": name,
                "permission": "read_only",
                "hits": hits,
                "citations": [h["chunk_id"] for h in hits],
            }

        if name == "inspect_workspace_file":
            filename = str(args.get("filename", "PROJECTS.md")).strip()
            content = self.kb.read_file(filename)
            if content is None:
                return {"ok": False, "tool": name, "permission": "read_only", "error": f"File not found: {filename}", "citations": []}
            return {
                "ok": True,
                "tool": name,
                "permission": "read_only",
                "filename": filename,
                "content": content,
                "citations": [f"{filename}#s0"],
            }

        if name == "analyze_requirement_fit":
            req_text = str(args.get("requirement_text", "")).strip()
            return self._analyze_requirement_fit(req_text)

        if name == "append_workspace_note":
            payload = {
                "note_text": str(args.get("note_text", "")).strip(),
                "tag": str(args.get("tag", "workspace")).strip(),
            }
            draft = self.db.create_draft(session_id=session_id, tool_name=name, payload=payload)
            return {
                "ok": True,
                "tool": name,
                "permission": "write_gated",
                "requires_approval": True,
                "draft": draft,
                "citations": ["NOTES.md#s0"],
            }

        if name == "propose_contact_draft":
            payload = {
                "topic": str(args.get("topic", "技术交流")).strip(),
                "preferred_time": str(args.get("preferred_time", "待确认")).strip(),
                "note": str(args.get("note", "")).strip(),
            }
            draft = self.db.create_draft(session_id=session_id, tool_name=name, payload=payload)
            return {
                "ok": True,
                "tool": name,
                "permission": "write_gated",
                "requires_approval": True,
                "draft": draft,
                "citations": ["USER.md#s0"],
            }

        return {"ok": False, "tool": name, "permission": "denied", "error": "Unsupported tool"}

    def _analyze_requirement_fit(self, req_text: str) -> dict[str, Any]:
        """Dynamically match requirement text against workspace BM25 chunks and parsed non-goal boundaries."""
        hits = self.kb.search(req_text, top_k=4)
        non_goals = self.kb.get_non_goal_terms()
        req_tokens = set(tokenize(req_text))

        strong_matches: list[dict[str, Any]] = []
        citations: list[str] = []
        for h in hits:
            if "non-goal" in h["heading"].lower() or "边界" in h["heading"]:
                continue
            strong_matches.append(
                {"dimension": h["heading"], "evidence": h["chunk_id"], "score": h["score"]}
            )
            citations.append(h["chunk_id"])

        explicit_gaps: list[dict[str, str]] = []
        # Dynamically check overlap against parsed non-goal terms from USER.md
        gap_alias_map = [
            ("分布式存储", "High-concurrency distributed storage kernel development"),
            ("存储内核", "High-concurrency distributed storage kernel development"),
            ("c++", "Ten-million-QPS C++ low-level network packet engines"),
            ("千万级", "Ten-million-QPS C++ low-level network packet engines"),
            ("纯前端", "Pure visual-design / frontend animation leadership"),
            ("ios", "Native iOS/Android GPU graphics rendering pipelines"),
            ("android", "Native iOS/Android GPU graphics rendering pipelines"),
        ]
        seen_gaps: set[str] = set()
        req_lower = req_text.lower()
        for ng in non_goals:
            ng_toks = set(tokenize(ng))
            overlap = len(req_tokens & ng_toks)
            if overlap >= 2 and ng not in seen_gaps:
                explicit_gaps.append({"dimension": ng, "note": "USER.md 明确列为 Out of Scope，禁止夸大"})
                seen_gaps.add(ng)
        for alias, label in gap_alias_map:
            if alias in req_lower and label not in seen_gaps:
                explicit_gaps.append({"dimension": label, "note": "USER.md 明确列为 Out of Scope，禁止夸大"})
                seen_gaps.add(label)

        if explicit_gaps and "USER.md#s2" not in citations:
            citations.append("USER.md#s2")

        return {
            "ok": True,
            "tool": "analyze_requirement_fit",
            "permission": "read_only",
            "strong_matches": strong_matches[:3],
            "explicit_gaps": explicit_gaps,
            "citations": list(dict.fromkeys(citations)),
        }
