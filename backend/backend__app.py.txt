"""FastAPI application for GlassMe v2: 2-phase Co-Plan, Time-Travel Fork, Memory Graph, MCP Manifest, Workspace Editor, and Eval Runner."""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import DOCS_DIR, FRONTEND_DIR, RATE_LIMIT_PER_MINUTE
from backend.db import Database
from backend.engine import GlassMeEngine
from backend.kb import PersonalKB
from backend.replays import STRESS_TEST_REPLAYS
from evals.runner import run_benchmark_suite


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=4000)
    interactive_coplan: bool = False
    custom_steps: list[dict[str, Any]] | None = None


class PlanResumeRequest(BaseModel):
    plan_snapshot_id: str
    edited_steps: list[dict[str, Any]]
    human_note: str = ""


class ForkRequest(BaseModel):
    snapshot_id: str
    modified_message: str | None = None
    modified_steps: list[dict[str, Any]] | None = None


class MemoryUpdateRequest(BaseModel):
    content: str | None = None
    status: str | None = None
    subject_owner: str | None = None
    gate_reason: str | None = None
    importance: float | None = None


class DraftResolveRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|cancelled)$")


class WorkspaceFileWriteRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=100000)


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="GlassMe v2 — Local-First Glass-Box Personal Agent Runtime", version="2.0.0")
    db = Database(db_path=db_path)
    kb = PersonalKB()
    engine = GlassMeEngine(db=db, kb=kb)

    ip_hits: dict[str, deque[float]] = defaultdict(deque)

    def check_rate_limit(request: Request) -> None:
        client_ip = request.client.host if request.client else "local"
        now = time.time()
        window = ip_hits[client_ip]
        while window and now - window[0] > 60.0:
            window.popleft()
        if len(window) >= RATE_LIMIT_PER_MINUTE:
            raise HTTPException(
                status_code=429,
                detail="请求过于频繁，已触发 IP 限流保护。请切换至零成本 Replay 模式或稍后再试。",
            )
        window.append(now)

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "2.0.0",
            "kb_chunks": len(kb.chunks),
            "llm_mode": "openai_compatible" if engine.llm.enabled else "local_deterministic",
        }

    @app.get("/api/mcp/tools")
    async def mcp_tools() -> dict[str, Any]:
        return {"protocol": "mcp-compatible-v1", "tools": engine.tools.get_mcp_manifest()}

    @app.get("/api/replays")
    async def list_replays() -> dict[str, Any]:
        return {"replays": STRESS_TEST_REPLAYS}

    @app.get("/api/docs/architecture")
    async def get_architecture_doc() -> dict[str, Any]:
        doc_path = DOCS_DIR / "ARCHITECTURE_AND_BAD_CASES.md"
        if not doc_path.exists():
            return {"markdown": "# Architecture Notes\nDocument not found."}
        return {"markdown": doc_path.read_text(encoding="utf-8")}

    # --- Workspace Live Markdown Editor ---

    @app.get("/api/workspace/files")
    async def list_workspace_files() -> dict[str, Any]:
        return {"files": kb.list_files()}

    @app.put("/api/workspace/files/{filename}")
    async def update_workspace_file(filename: str, req: WorkspaceFileWriteRequest) -> dict[str, Any]:
        try:
            meta = kb.write_file(filename, req.content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"updated": meta}

    # --- State Machine SSE Endpoints ---

    @app.post("/api/chat/stream")
    async def chat_stream(req: ChatRequest, request: Request) -> StreamingResponse:
        check_rate_limit(request)

        async def event_generator():
            async for item in engine.run_stream(
                session_id=req.session_id,
                user_message=req.message,
                interactive_coplan=req.interactive_coplan,
                custom_steps=req.custom_steps,
            ):
                payload = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {item['event']}\ndata: {payload}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.post("/api/plan/resume")
    async def resume_plan(req: PlanResumeRequest, request: Request) -> StreamingResponse:
        check_rate_limit(request)
        if not db.get_snapshot(req.plan_snapshot_id):
            raise HTTPException(status_code=404, detail="未找到待确认的计划快照")

        async def event_generator():
            async for item in engine.resume_plan_stream(
                plan_snapshot_id=req.plan_snapshot_id,
                edited_steps=req.edited_steps,
                human_note=req.human_note,
            ):
                payload = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {item['event']}\ndata: {payload}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.post("/api/fork")
    async def fork_from_snapshot(req: ForkRequest, request: Request) -> StreamingResponse:
        check_rate_limit(request)
        snap = db.get_snapshot(req.snapshot_id)
        if not snap:
            raise HTTPException(status_code=404, detail="未找到指定快照 ID")

        base_msg = req.modified_message or snap["state"].get("user_message", "")
        if not base_msg:
            raise HTTPException(status_code=400, detail="快照缺少原始输入，无法分叉")

        async def event_generator():
            async for item in engine.run_stream(
                session_id=snap["session_id"],
                user_message=base_msg,
                interactive_coplan=False,
                parent_snapshot_id=snap["snapshot_id"],
                custom_steps=req.modified_steps,
            ):
                payload = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {item['event']}\ndata: {payload}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    # --- Inspection & Governance Endpoints ---

    @app.get("/api/sessions/{session_id}/snapshots")
    async def get_snapshots(session_id: str) -> dict[str, Any]:
        return {"snapshots": db.list_snapshots(session_id)}

    @app.get("/api/sessions/{session_id}/memories")
    async def get_memories(session_id: str) -> dict[str, Any]:
        return {
            "memories": db.list_memories(session_id),
            "links": db.list_memory_links(session_id),
        }

    @app.get("/api/sessions/{session_id}/audits")
    async def get_tool_audits(session_id: str) -> dict[str, Any]:
        return {"audits": db.list_tool_audits(session_id)}

    @app.patch("/api/memories/{mem_id}")
    async def patch_memory(mem_id: str, req: MemoryUpdateRequest) -> dict[str, Any]:
        updated = db.update_memory(
            mem_id,
            content=req.content,
            status=req.status,
            subject_owner=req.subject_owner,
            gate_reason=req.gate_reason,
            importance=req.importance,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="记忆条目不存在")
        return {"memory": updated}

    @app.post("/api/drafts/{draft_id}/resolve")
    async def resolve_draft(draft_id: str, req: DraftResolveRequest) -> dict[str, Any]:
        if req.decision == "approved":
            draft = engine.tools.execute_approved_draft(draft_id)
        else:
            draft = db.resolve_draft(draft_id, "cancelled")
        if not draft:
            raise HTTPException(status_code=404, detail="草稿不存在")
        return {"draft": draft}

    # --- Live 25-Case Quantitative Eval Runner ---

    @app.post("/api/evals/run")
    async def trigger_eval_suite() -> dict[str, Any]:
        return await run_benchmark_suite()

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/")
        async def serve_index() -> FileResponse:
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
