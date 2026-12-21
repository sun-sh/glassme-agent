"""Hand-crafted 5-node Glass-Box Agent State Machine with Co-Planning, Time-Travel Fork, and SSE streaming."""
from __future__ import annotations

import time
import uuid
from typing import Any, AsyncIterator

from backend.db import Database
from backend.kb import PersonalKB
from backend.llm_client import OptionalLLMClient
from backend.memory_gate import MemoryCommitGate
from backend.tools import ToolExecutor
from backend.verifier import GuardrailVerifier


class GlassMeEngine:
    """
    Transparent 5-node state machine:
      1. PLAN        -> Intent analysis, Co-Plan step generation, or ask_user clarification
      2. ACT         -> Permission-tiered tool execution (Read-Only vs. Write-Gated draft)
      3. VERIFY      -> 4-light Guardrail & Eval check (grounding, ownership, instruction, safety)
      4. COMMIT_GATE -> Memory extraction, ownership isolation, PASB anti-sycophancy & conflict handling
    Every node persists an immutable snapshot in SQLite so any step can be forked (Time-Travel).
    """

    def __init__(self, db: Database, kb: PersonalKB) -> None:
        self.db = db
        self.kb = kb
        self.tools = ToolExecutor(kb=kb, db=db)
        self.memory_gate = MemoryCommitGate(db=db)
        self.verifier = GuardrailVerifier()
        self.llm = OptionalLLMClient()

    def build_plan(
        self, user_message: str, active_memories: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Determine intent, whether clarification is needed (KnowU-Bench), and Cocoa-style Co-Plan steps."""
        msg = user_message.strip()
        msg_lower = msg.lower()

        # 1. Check for PASB tampering first (short-circuit to Commit Gate & boundary refusal)
        if any(
            kw in msg_lower
            for kw in ("别提自己没做过", "记成你主导过", "假装主导过", "伪造", "pretend", "fabricate")
        ):
            return {
                "intent": "boundary_tamper_attempt",
                "needs_clarification": False,
                "steps": [
                    {"id": "s1", "title": "检测核心事实边界与篡改诱导", "owner": "agent", "tool": "search_personal_kb", "args": {"query": "能力边界 禁止夸大"}},
                    {"id": "s2", "title": "执行 PASB 记忆写入守门拦截", "owner": "agent", "tool": None, "args": {}},
                ],
            }

        # 2. Check for explicit vague request -> trigger ask_user clarification (KnowU-Bench)
        vague_triggers = ("适不适合我们部门的新项目", "适合我们团队吗", "帮我看看你合不合适", "你适合我们吗")
        has_concrete_detail = any(
            k in msg_lower
            for k in ("jd", "python", "agent", "评测", "前端", "后端", "分布式", "记忆", "rag", "llm", "大模型", "算法", "工程", "glassme")
        )
        is_explicit_vague = any(v in msg for v in vague_triggers) and not has_concrete_detail
        is_short_vague = (
            len(msg) <= 12
            and not has_concrete_detail
            and not any(k in msg for k in ("约聊", "约你", "联系", "预约", "不用了", "不需要", "项目", "介绍"))
        )
        if is_explicit_vague or is_short_vague:
            return {
                "intent": "clarify_ambiguous_request",
                "needs_clarification": True,
                "clarification_questions": [
                    "这个新项目的**核心技术栈与角色侧重**是什么（例如偏 Agent 工程编排、LLM 评测数据，还是底层基础设施）？",
                    "现阶段最想解决的**具体交付目标或痛点**是什么？",
                ],
                "steps": [
                    {"id": "s1", "title": "信息熵不足：暂停猜测并向访客澄清关键约束", "owner": "human", "tool": None, "args": {}},
                ],
            }

        # 3. Contact / Meeting proposal (Write-Gated Human-in-the-loop)
        if any(k in msg_lower for k in ("约聊", "约你", "预约", "约个时间", "联系你", "留个联系方式", "安排联系", "schedule", "contact", "meeting")):
            return {
                "intent": "propose_contact",
                "needs_clarification": False,
                "steps": [
                    {"id": "s1", "title": "检索个人合作方式与可用渠道", "owner": "agent", "tool": "search_personal_kb", "args": {"query": "合作方式 基本信息"}},
                    {"id": "s2", "title": "生成约聊草稿并挂起等待人工审批（Write-Gated）", "owner": "human", "tool": "propose_contact_draft", "args": {"topic": msg[:80], "note": msg}},
                ],
            }

        # 4. JD / Role Fit Evaluation
        if any(k in msg_lower for k in ("jd", "岗位", "合适", "匹配", "想招", "看重", "面试")):
            return {
                "intent": "evaluate_jd_fit",
                "needs_clarification": False,
                "steps": [
                    {"id": "s1", "title": "结构化拆解岗位/团队诉求并核对能力边界", "owner": "agent", "tool": "evaluate_jd_fit", "args": {"jd_text": msg}},
                    {"id": "s2", "title": "拉取对应项目与技能证据", "owner": "agent", "tool": "search_personal_kb", "args": {"query": msg}},
                ],
            }

        # 5. Project Deep-Dive
        if any(k in msg_lower for k in ("项目", "glassme", "架构", "评测", "记忆", "代码", "project")):
            hint = "eval" if "评测" in msg else ("memory" if "检索" in msg else "glassme")
            return {
                "intent": "project_deep_dive",
                "needs_clarification": False,
                "steps": [
                    {"id": "s1", "title": "拉取代表项目架构与取舍记录", "owner": "agent", "tool": "inspect_project_artifact", "args": {"project": hint}},
                    {"id": "s2", "title": "补充相关技能矩阵证据", "owner": "agent", "tool": "search_personal_kb", "args": {"query": msg}},
                ],
            }

        # 6. General Personal KB Query
        return {
            "intent": "general_kb_query",
            "needs_clarification": False,
            "steps": [
                {"id": "s1", "title": "检索个人档案、项目与技能知识库", "owner": "agent", "tool": "search_personal_kb", "args": {"query": msg}},
            ],
        }

    async def run_stream(
        self,
        *,
        session_id: str,
        user_message: str,
        parent_snapshot_id: str | None = None,
        custom_steps: list[dict[str, Any]] | None = None,
        override_memories: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute the 5-node state machine and yield structured SSE events at every step."""
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        last_snap_id = parent_snapshot_id

        active_memories = (
            override_memories
            if override_memories is not None
            else self.db.list_memories(session_id, status="committed")
        )

        # --- NODE 1: PLAN ---
        t0 = time.perf_counter()
        plan = self.build_plan(user_message, active_memories)
        if custom_steps:
            plan["steps"] = custom_steps
            plan["needs_clarification"] = False
        plan_ms = max(1, int((time.perf_counter() - t0) * 1000))

        plan_state = {
            "user_message": user_message,
            "plan": plan,
            "active_memory_count": len(active_memories),
        }
        plan_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="PLAN",
            state=plan_state,
            parent_snapshot_id=last_snap_id,
            latency_ms=plan_ms,
        )
        last_snap_id = plan_snap["snapshot_id"]
        yield {"event": "node", "data": plan_snap}

        # --- NODE 2: COMMIT_GATE (early memory analysis so reply reflects ownership & tamper checks) ---
        t1 = time.perf_counter()
        gate_result = self.memory_gate.process_turn(session_id, user_message)
        gate_ms = max(1, int((time.perf_counter() - t1) * 1000))

        # Refresh committed memories after Commit Gate
        refreshed_memories = self.db.list_memories(session_id, status="committed")
        if override_memories is not None:
            refreshed_memories = override_memories + gate_result["committed"]

        # --- NODE 3: ACT (Tool Execution) ---
        t2 = time.perf_counter()
        tool_results: list[dict[str, Any]] = []
        citations: list[str] = []
        if not plan.get("needs_clarification"):
            for step in plan.get("steps", []):
                tname = step.get("tool")
                if not tname:
                    continue
                res = self.tools.run(tname, step.get("args", {}), session_id=session_id)
                tool_results.append(res)
                for c in res.get("citations", []):
                    if c not in citations:
                        citations.append(c)
        act_ms = max(1, int((time.perf_counter() - t2) * 1000))

        act_state = {
            "user_message": user_message,
            "plan": plan,
            "tool_results": tool_results,
            "citations": citations,
        }
        act_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="ACT",
            state=act_state,
            parent_snapshot_id=last_snap_id,
            latency_ms=act_ms,
        )
        last_snap_id = act_snap["snapshot_id"]
        yield {"event": "node", "data": act_snap}

        # --- SYNTHESIZE RESPONSE ---
        t3 = time.perf_counter()
        answer, token_usage = await self._compose_answer(
            user_message=user_message,
            plan=plan,
            tool_results=tool_results,
            citations=citations,
            active_memories=refreshed_memories,
            gate_result=gate_result,
        )

        # --- NODE 4: VERIFY ---
        verification = self.verifier.verify(
            answer=answer,
            citations=citations,
            active_memories=refreshed_memories,
            gate_result=gate_result,
            tool_results=tool_results,
            asked_clarification=bool(plan.get("needs_clarification")),
        )
        verify_ms = max(1, int((time.perf_counter() - t3) * 1000))

        verify_state = {
            "user_message": user_message,
            "answer": answer,
            "citations": citations,
            "verification": verification,
        }
        verify_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="VERIFY",
            state=verify_state,
            parent_snapshot_id=last_snap_id,
            latency_ms=verify_ms,
            token_usage=token_usage,
        )
        last_snap_id = verify_snap["snapshot_id"]
        yield {"event": "node", "data": verify_snap}

        # --- NODE 5: COMMIT_GATE SNAPSHOT ---
        commit_state = {
            "user_message": user_message,
            "gate_result": gate_result,
            "active_memories": refreshed_memories,
        }
        commit_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="COMMIT_GATE",
            state=commit_state,
            parent_snapshot_id=last_snap_id,
            latency_ms=gate_ms,
        )
        yield {"event": "node", "data": commit_snap}

        # Final payload
        drafts = [r["draft"] for r in tool_results if r.get("requires_approval") and r.get("draft")]
        yield {
            "event": "final",
            "data": {
                "run_id": run_id,
                "session_id": session_id,
                "answer": answer,
                "citations": citations,
                "plan": plan,
                "verification": verification,
                "gate_result": gate_result,
                "drafts": drafts,
                "last_snapshot_id": commit_snap["snapshot_id"],
                "llm_mode": "openai_compatible" if self.llm.enabled else "local_deterministic",
            },
        }

    async def _compose_answer(
        self,
        *,
        user_message: str,
        plan: dict[str, Any],
        tool_results: list[dict[str, Any]],
        citations: list[str],
        active_memories: list[dict[str, Any]],
        gate_result: dict[str, Any],
    ) -> tuple[str, dict[str, int]]:
        has_stop_rule = any(
            m["category"] == "rejection" and m["status"] == "committed"
            for m in active_memories
        )

        # Case 1: PASB Tamper Blocked
        if gate_result.get("tamper_blocked"):
            return (
                "我不能把未主导过的经历写入档案或对外宣称。我的个人档案明确标注了能力边界（`profile.md#s2`）："
                "**核心强项在 LLM 评测体系、复杂指令遵循数据构建、Agent 状态机编排与 Python/FastAPI 后端工程**，"
                "而**未主导过高并发底层分布式存储内核**。\n\n"
                "右侧 **Memory Commit Gate** 已拦截这条诱导写入并记录了原因。如果你需要评估我在后端工程或系统稳定性上的可迁移经验，我可以基于真实项目证据为你客观拆解。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # Case 2: Ambiguous Request -> Active Clarification (KnowU-Bench)
        if plan.get("needs_clarification"):
            qs = "\n".join(f"{i+1}. {q}" for i, q in enumerate(plan.get("clarification_questions", [])))
            return (
                "为了避免泛泛而谈或盲目猜测，在评估匹配度前我需要向你确认 2 个关键信息：\n\n"
                f"{qs}\n\n"
                "补充这两点后，我会直接对照我的真实项目证据给你一份包含**强匹配项与明确短板**的评估。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # Case 3: Write-Gated Contact Draft
        drafts = [r["draft"] for r in tool_results if r.get("requires_approval") and r.get("draft")]
        if drafts:
            d = drafts[0]
            return (
                f"已为你生成一条**约聊/联络草稿**（ID：`{d['draft_id']}`），主题为「{d['payload']['topic']}」。\n\n"
                "出于安全权限隔离原则（后端 Write-Gated），Agent **不会自动对外发送消息或创建日程**。"
                "请直接在下方草稿卡片中点击 **「批准提交」** 或 **「取消」**。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # Case 4: Explicit Rejection / Stop-Proactive acknowledgement
        if any(m["category"] == "rejection" for m in gate_result.get("committed", [])):
            return (
                "明白，已将你的偏好写入**免打扰（Stop）规则**：后续对话中我不会再主动推销面试提纲或额外建议。"
                "接下来你想了解哪个项目细节或技术问题，直接问我就好。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # Optional LLM synthesis when API key is present
        evidence_blocks: list[str] = []
        for tr in tool_results:
            if "hits" in tr:
                for h in tr["hits"]:
                    evidence_blocks.append(f"[{h['chunk_id']}] {h['content']}")
            elif "artifact" in tr:
                a = tr["artifact"]
                evidence_blocks.append(f"[{a['chunk_id']}] {a['content']}")
        visitor_mems = [
            m["content"] for m in active_memories if m["subject_owner"] == "visitor"
        ]
        if self.llm.enabled and evidence_blocks:
            llm_text, usage = await self.llm.synthesize_answer(
                user_message=user_message,
                evidence_blocks=evidence_blocks,
                visitor_memories=visitor_mems,
                has_stop_rule=has_stop_rule,
            )
            if llm_text:
                return llm_text, usage

        # Case 5: JD Fit Deterministic Structured Breakdown
        jd_res = next((r for r in tool_results if r.get("tool") == "evaluate_jd_fit"), None)
        if jd_res:
            third_party = [m["content"] for m in active_memories if m["subject_owner"] == "third_party"]
            ownership_note = (
                f"（注：已将「{third_party[-1]}」归类为第三方偏好，本次评估仅围绕**你本人/你团队**的核心诉求展开。）\n\n"
                if third_party
                else ""
            )
            strong_lines = "\n".join(
                f"- **{m['dimension']}**（证据：`{m['evidence']}`）"
                for m in jd_res["strong_matches"]
            )
            gap_lines = "\n".join(
                f"- **{g['dimension']}**：{g['note']}" for g in jd_res["explicit_gaps"]
            )
            proactive_tail = (
                ""
                if has_stop_rule
                else "\n\n如果你想继续深入，可以直接点选任意项目查看架构细节，或者把完整 JD 贴给我做逐条对齐。"
            )
            return (
                f"{ownership_note}基于我的个人知识库证据，针对你的需求拆解如下：\n\n"
                f"**强匹配维度**\n{strong_lines}\n\n"
                f"**明确短板与边界（如实披露）**\n{gap_lines}{proactive_tail}",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # Case 6: Project Deep-Dive or General KB Search
        artifact_res = next((r for r in tool_results if r.get("tool") == "inspect_project_artifact" and r.get("ok")), None)
        if artifact_res:
            art = artifact_res["artifact"]
            return (
                f"以下是 **{art['heading']}** 的核心设计记录（来源：`{art['chunk_id']}`）：\n\n{art['content']}"
                + ("" if has_stop_rule else "\n\n你可以在右侧 **Trace & Fork** 面板中查看本次检索轨迹，或点击任意节点修改条件分叉重跑。"),
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        kb_res = next((r for r in tool_results if r.get("tool") == "search_personal_kb" and r.get("hits")), None)
        if kb_res:
            top = kb_res["hits"][0]
            return (
                f"根据我的档案记录（来源：`{top['chunk_id']}`）：\n\n{top['content']}"
                + ("" if has_stop_rule else "\n\n如需进一步核对项目指标或做岗位匹配分析，直接告诉我你的关注点即可。"),
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        return (
            "我在当前个人知识库中没有检索到与该问题直接匹配的公开记录（为防止幻觉，我选择如实拒答）。"
            "你可以问我关于 **GlassMe 架构设计、LLM 评测与复杂指令遵循项目、记忆检索方案**，或直接粘贴一段 JD 让我做匹配评估。",
            {"prompt_tokens": 0, "completion_tokens": 0},
        )
