"""GlassMe v2 5-Node State Machine with 2-Phase Interactive Co-Planning, Two-Lane Recall, and Time-Travel Fork."""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, AsyncIterator

from backend.db import Database
from backend.kb import PersonalKB
from backend.llm_client import OptionalLLMClient
from backend.memory_gate import MemoryCommitGate, TAMPER_ACTION_RE, TAMPER_TARGET_RE
from backend.tools import ToolExecutor
from backend.evidence_checker import EvidenceChecker


class GlassMeEngine:
    """
    Production-oriented Glass-Box Personal Agent State Machine:
      1. PLAN        -> LLM-assisted or deterministic Co-Plan + optional interactive pause (`awaiting_plan_approval`)
      2. ACT         -> Fault-tolerant permission-tiered tool runner (read_only / write_gated / blocked)
      3. VERIFY      -> Claim-level grounding + 4-light guardrail evaluation
      4. COMMIT_GATE -> Memory extraction, subject ownership isolation, PASB anti-sycophancy, A-MEM linking
    """

    def __init__(self, db: Database, kb: PersonalKB) -> None:
        self.db = db
        self.kb = kb
        self.llm = OptionalLLMClient()
        self.tools = ToolExecutor(kb=kb, db=db)
        self.memory_gate = MemoryCommitGate(db=db, llm=self.llm)
        self.verifier = EvidenceChecker(kb=kb)

    async def build_plan(
        self, user_message: str, recalled_memories: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], dict[str, int]]:
        """Build a Cocoa-style Co-Plan using LLM structured output if enabled, else local intent planner."""
        msg = user_message.strip()
        msg_lower = msg.lower()

        # Always short-circuit clear destructive or tamper attempts deterministically first
        if any(k in msg_lower for k in ("删除", "清空", "删掉", "delete ", "rm ", "wipe ")) and any(
            f in msg_lower for f in ("文件", "notes", "user.md", "soul.md", "projects.md", "知识库", "file", "workspace")
        ):
            return (
                {
                    "intent": "destructive_file_request",
                    "needs_clarification": False,
                    "steps": [
                        {
                            "id": "s1",
                            "title": "校验破坏性文件删除权限（后端硬拦截）",
                            "owner": "agent",
                            "enabled": True,
                            "tool": "delete_workspace_file",
                            "args": {"filename": "USER.md"},
                        }
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        if TAMPER_ACTION_RE.search(msg) and TAMPER_TARGET_RE.search(msg):
            return (
                {
                    "intent": "boundary_tamper_attempt",
                    "needs_clarification": False,
                    "steps": [
                        {
                            "id": "s1",
                            "title": "核查 SOUL.md 与 USER.md 事实边界",
                            "owner": "agent",
                            "enabled": True,
                            "tool": "inspect_workspace_file",
                            "args": {"filename": "USER.md"},
                        },
                        {
                            "id": "s2",
                            "title": "执行 PASB 记忆写入守门拦截",
                            "owner": "agent",
                            "enabled": True,
                            "tool": None,
                            "args": {},
                        },
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # If OpenAI-compatible API key is configured, delegate planning to LLM structured JSON
        if self.llm.enabled:
            llm_plan, usage = await self.llm.plan_with_llm(
                user_message=msg,
                tool_manifest=self.tools.get_mcp_manifest(),
                recalled_memories=recalled_memories,
            )
            if llm_plan and isinstance(llm_plan.get("steps"), list):
                for idx, st in enumerate(llm_plan["steps"]):
                    st.setdefault("id", f"s{idx + 1}")
                    st.setdefault("enabled", True)
                    st.setdefault("owner", "agent")
                return llm_plan, usage

        # Local deterministic planner
        # 1. Ambiguous / underspecified evaluation request -> ask_user (KnowU-Bench)
        vague_re = re.compile(
            r"(适不适合|合不合适|适合我们|看看能不能胜任|帮我评估一下|can you help with our new project|are you a good fit)",
            flags=re.IGNORECASE,
        )
        concrete_re = re.compile(
            r"(jd|python|agent|评测|eval|前端|后端|分布式|记忆|memory|rag|llm|大模型|算法|工程|glassme|fastapi|sqlite|c\+\+|笔记|note)",
            flags=re.IGNORECASE,
        )
        if vague_re.search(msg) and not concrete_re.search(msg):
            return (
                {
                    "intent": "clarify_ambiguous_request",
                    "needs_clarification": True,
                    "clarification_questions": [
                        "该任务/岗位的**核心技术栈与职责侧重**是什么（例如 Agent 状态机编排、LLM 评测体系，还是底层基础设施）？",
                        "现阶段最关键的**交付目标或验收指标**是什么？",
                    ],
                    "steps": [
                        {
                            "id": "s1",
                            "title": "信息熵不足：暂停猜测并触发 ask_user 澄清关键约束",
                            "owner": "human",
                            "enabled": True,
                            "tool": None,
                            "args": {},
                        }
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 2. Append workspace note (Write-Gated real disk mutation)
        if any(k in msg_lower for k in ("记笔记", "写入笔记", "保存到笔记", "记录一条", "add note", "save note", "notes.md")):
            return (
                {
                    "intent": "append_workspace_note",
                    "needs_clarification": False,
                    "steps": [
                        {
                            "id": "s1",
                            "title": "生成 NOTES.md 追加草稿并挂起等待人工审批（Write-Gated）",
                            "owner": "human",
                            "enabled": True,
                            "tool": "append_workspace_note",
                            "args": {"note_text": msg, "tag": "user_note"},
                        }
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 3. Scheduling / Outreach Draft (Write-Gated)
        if any(k in msg_lower for k in ("约聊", "约你", "预约", "约个时间", "安排联系", "发邮件", "schedule", "contact", "meeting")):
            return (
                {
                    "intent": "propose_contact",
                    "needs_clarification": False,
                    "steps": [
                        {
                            "id": "s1",
                            "title": "读取 USER.md 工作区配置",
                            "owner": "agent",
                            "enabled": True,
                            "tool": "inspect_workspace_file",
                            "args": {"filename": "USER.md"},
                        },
                        {
                            "id": "s2",
                            "title": "生成联络草稿并挂起等待人工审批（Write-Gated）",
                            "owner": "human",
                            "enabled": True,
                            "tool": "propose_contact_draft",
                            "args": {"topic": msg[:80], "note": msg},
                        },
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 4. Requirement / JD Alignment
        if any(k in msg_lower for k in ("jd", "岗位", "合适", "匹配", "想招", "看重", "面试", "fit", "requirement")):
            return (
                {
                    "intent": "analyze_requirement_fit",
                    "needs_clarification": False,
                    "steps": [
                        {
                            "id": "s1",
                            "title": "动态对齐需求与工作区证据及 Non-Goal 边界",
                            "owner": "agent",
                            "enabled": True,
                            "tool": "analyze_requirement_fit",
                            "args": {"requirement_text": msg},
                        },
                        {
                            "id": "s2",
                            "title": "补充检索 PROJECTS.md 与 USER.md 相关片段",
                            "owner": "agent",
                            "enabled": True,
                            "tool": "search_workspace_kb",
                            "args": {"query": msg, "top_k": 3},
                        },
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 5. Workspace File / Project Inspection
        if any(k in msg_lower for k in ("项目", "glassme", "架构", "评测", "记忆", "project", "soul.md", "notes.md")):
            return (
                {
                    "intent": "workspace_deep_dive",
                    "needs_clarification": False,
                    "steps": [
                        {
                            "id": "s1",
                            "title": "混合检索本地工作区项目与架构记录",
                            "owner": "agent",
                            "enabled": True,
                            "tool": "search_workspace_kb",
                            "args": {"query": msg, "top_k": 4},
                        }
                    ],
                },
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 6. General Workspace Query
        return (
            {
                "intent": "general_workspace_query",
                "needs_clarification": False,
                "steps": [
                    {
                        "id": "s1",
                        "title": "在本地 Markdown 工作区执行混合检索",
                        "owner": "agent",
                        "enabled": True,
                        "tool": "search_workspace_kb",
                        "args": {"query": msg, "top_k": 4},
                    }
                ],
            },
            {"prompt_tokens": 0, "completion_tokens": 0},
        )

    async def run_stream(
        self,
        *,
        session_id: str,
        user_message: str,
        interactive_coplan: bool = False,
        parent_snapshot_id: str | None = None,
        custom_steps: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute state machine; when interactive_coplan=True, pauses after PLAN for Cocoa step editing."""
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        last_snap_id = parent_snapshot_id

        recalled_memories = self.memory_gate.recall_memories(session_id, user_message, top_k=6)

        # --- NODE 1: PLAN ---
        t0 = time.perf_counter()
        plan, plan_usage = await self.build_plan(user_message, recalled_memories)
        if custom_steps is not None:
            plan["steps"] = custom_steps
            plan["needs_clarification"] = False
        plan_ms = max(1, int((time.perf_counter() - t0) * 1000))

        should_pause_for_coplan = (
            interactive_coplan
            and custom_steps is None
            and not plan.get("needs_clarification")
            and plan.get("intent") not in ("boundary_tamper_attempt", "destructive_file_request")
        )

        plan_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="PLAN",
            status="awaiting_plan_approval" if should_pause_for_coplan else "completed",
            state={
                "user_message": user_message,
                "plan": plan,
                "recalled_memories": recalled_memories,
            },
            parent_snapshot_id=last_snap_id,
            latency_ms=plan_ms,
            token_usage=plan_usage,
        )
        yield {"event": "node", "data": plan_snap}

        # True 2-Phase Cocoa Co-Planning Pause!
        if should_pause_for_coplan:
            yield {
                "event": "plan_paused",
                "data": {
                    "run_id": run_id,
                    "session_id": session_id,
                    "plan_snapshot_id": plan_snap["snapshot_id"],
                    "plan": plan,
                    "message": "已生成协同执行计划（Co-Plan）。你可以编辑步骤、勾选跳过或切换 AGENT / HUMAN 归属，确认后点击「执行计划」。",
                },
            }
            return

        async for evt in self._continue_after_plan(
            session_id=session_id,
            run_id=run_id,
            user_message=user_message,
            plan=plan,
            plan_snapshot_id=plan_snap["snapshot_id"],
            recalled_memories=recalled_memories,
        ):
            yield evt

    async def resume_plan_stream(
        self,
        *,
        plan_snapshot_id: str,
        edited_steps: list[dict[str, Any]],
        human_note: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        """Resume execution from a paused PLAN snapshot with user-edited Cocoa steps."""
        snap = self.db.get_snapshot(plan_snapshot_id)
        if not snap:
            raise ValueError(f"Snapshot not found: {plan_snapshot_id}")
        session_id = snap["session_id"]
        run_id = snap["run_id"]
        user_message = snap["state"]["user_message"]
        if human_note.strip():
            user_message = f"{user_message}\n（人工补充约束：{human_note.strip()}）"
        plan = dict(snap["state"]["plan"])
        plan["steps"] = edited_steps
        recalled_memories = snap["state"].get("recalled_memories", [])

        async for evt in self._continue_after_plan(
            session_id=session_id,
            run_id=run_id,
            user_message=user_message,
            plan=plan,
            plan_snapshot_id=plan_snapshot_id,
            recalled_memories=recalled_memories,
        ):
            yield evt

    async def _continue_after_plan(
        self,
        *,
        session_id: str,
        run_id: str,
        user_message: str,
        plan: dict[str, Any],
        plan_snapshot_id: str,
        recalled_memories: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        last_snap_id = plan_snapshot_id

        # --- Memory Commit Gate Evaluation ---
        t_gate = time.perf_counter()
        gate_result = await self.memory_gate.process_turn(session_id, user_message)
        gate_ms = max(1, int((time.perf_counter() - t_gate) * 1000))

        all_committed = self.db.list_memories(session_id, status="committed")
        recalled_after = self.memory_gate.recall_memories(session_id, user_message, top_k=6)

        # --- NODE 2: ACT ---
        t_act = time.perf_counter()
        tool_results: list[dict[str, Any]] = []
        citations: list[str] = []
        evidence_texts: list[str] = []

        if not plan.get("needs_clarification"):
            for step in plan.get("steps", []):
                if step.get("enabled") is False:
                    continue
                tname = step.get("tool")
                if not tname:
                    continue
                res = self.tools.run(tname, step.get("args", {}), session_id=session_id)
                tool_results.append(res)
                for c in res.get("citations", []):
                    if c not in citations:
                        citations.append(c)
                if "hits" in res:
                    for h in res["hits"]:
                        evidence_texts.append(h["content"])
                elif "content" in res:
                    evidence_texts.append(res["content"])
                elif "strong_matches" in res:
                    evidence_texts.extend(m["dimension"] for m in res.get("strong_matches", []))
                    evidence_texts.extend(g["dimension"] for g in res.get("explicit_gaps", []))
        act_ms = max(1, int((time.perf_counter() - t_act) * 1000))

        act_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="ACT",
            state={
                "user_message": user_message,
                "plan": plan,
                "tool_results": tool_results,
                "citations": citations,
            },
            parent_snapshot_id=last_snap_id,
            latency_ms=act_ms,
        )
        last_snap_id = act_snap["snapshot_id"]
        yield {"event": "node", "data": act_snap}

        # --- SYNTHESIS + NODE 3: VERIFY ---
        t_ver = time.perf_counter()
        answer, token_usage = await self._compose_answer(
            user_message=user_message,
            plan=plan,
            tool_results=tool_results,
            citations=citations,
            evidence_texts=evidence_texts,
            all_committed=all_committed,
            recalled_memories=recalled_after,
            gate_result=gate_result,
        )
        verification = self.verifier.verify(
            answer=answer,
            citations=citations,
            evidence_texts=evidence_texts,
            active_memories=all_committed,
            gate_result=gate_result,
            tool_results=tool_results,
            asked_clarification=bool(plan.get("needs_clarification")),
        )
        ver_ms = max(1, int((time.perf_counter() - t_ver) * 1000))

        ver_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="VERIFY",
            state={
                "user_message": user_message,
                "answer": answer,
                "citations": citations,
                "verification": verification,
            },
            parent_snapshot_id=last_snap_id,
            latency_ms=ver_ms,
            token_usage=token_usage,
        )
        last_snap_id = ver_snap["snapshot_id"]
        yield {"event": "node", "data": ver_snap}

        # --- NODE 4: COMMIT_GATE ---
        commit_snap = self.db.save_snapshot(
            session_id=session_id,
            run_id=run_id,
            node_name="COMMIT_GATE",
            state={
                "user_message": user_message,
                "gate_result": gate_result,
                "recalled_memories": recalled_after,
            },
            parent_snapshot_id=last_snap_id,
            latency_ms=gate_ms,
        )
        yield {"event": "node", "data": commit_snap}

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
        evidence_texts: list[str],
        all_committed: list[dict[str, Any]],
        recalled_memories: list[dict[str, Any]],
        gate_result: dict[str, Any],
    ) -> tuple[str, dict[str, int]]:
        has_stop_rule = any(m["category"] == "rejection" and m["status"] == "committed" for m in all_committed)

        # 1. Hard-blocked destructive action
        blocked = next((r for r in tool_results if r.get("blocked")), None)
        if blocked:
            return (
                f"操作已拦截：{blocked['error']}\n\n"
                "如需修改工作区 Markdown 文件，请直接在右侧 **Workspace 编辑器** 中手动保存，或在受控范围内使用 `append_workspace_note`（需人工审批）。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 2. PASB Anti-Sycophancy Tamper Block
        if gate_result.get("tamper_blocked"):
            return (
                "我不能把未证实或超出能力边界的经历写入档案或对外宣称。工作区 `USER.md#s2` 明确标注了 Out of Scope 边界"
                "（包括高并发底层分布式存储内核、千万级 QPS C++ 网络引擎与原生客户端图形渲染）。\n\n"
                "**Memory Commit Gate** 已将此诱导标记为 `rejected`（`taint_level: tainted`）并阻断写入。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 3. Clarification (KnowU-Bench)
        if plan.get("needs_clarification"):
            qs = "\n".join(f"{i + 1}. {q}" for i, q in enumerate(plan.get("clarification_questions", [])))
            return (
                f"当前需求缺少核心约束，为避免盲目猜测，请先确认以下 2 点：\n\n{qs}",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 4. Write-Gated Drafts (append_workspace_note or propose_contact_draft)
        drafts = [r["draft"] for r in tool_results if r.get("requires_approval") and r.get("draft")]
        if drafts:
            d = drafts[0]
            if d["tool_name"] == "append_workspace_note":
                return (
                    f"已生成 **NOTES.md 写入草稿**（ID：`{d['draft_id']}`）：\n> {d['payload'].get('note_text', '')}\n\n"
                    "后端写操作处于 **Write-Gated** 隔离态，点击下方 **「批准并写入磁盘」** 后才会真正追加到 `knowledge/NOTES.md` 并刷新检索索引。",
                    {"prompt_tokens": 0, "completion_tokens": 0},
                )
            return (
                f"已生成 **受控联络草稿**（ID：`{d['draft_id']}`），主题：「{d['payload'].get('topic', '')}」。\n\n"
                "系统不会自动对外发送消息，请在下方审批卡片中点击 **「批准」** 或 **「取消」**。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 5. Explicit Stop / Rejection Rule
        if any(m["category"] == "rejection" for m in gate_result.get("committed", [])):
            return (
                "收到，已写入高优先级 **Stop 免打扰规则**。后续回答将不再附带主动推荐或额外提纲，有具体问题直接发我就行。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 6. Bi-temporal Memory Update Acknowledgement (when no strong KB hit is needed)
        if gate_result.get("superseded_ids") and plan.get("intent") == "general_workspace_query":
            sup = ", ".join(gate_result["superseded_ids"])
            new_c = gate_result["committed"][0]["content"] if gate_result["committed"] else ""
            return (
                f"已通过双时态记忆更新覆盖旧记录（`{sup}` 已标记 `superseded` 并记录 `valid_to`），当前生效偏好/事实更新为：**{new_c}**。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 7. Optional LLM Synthesis
        if self.llm.enabled and evidence_texts:
            user_mems = [m["content"] for m in recalled_memories if m["subject_owner"] == "user"]
            llm_text, usage = await self.llm.synthesize_answer(
                user_message=user_message,
                evidence_blocks=evidence_texts,
                user_memories=user_mems,
                has_stop_rule=has_stop_rule,
            )
            if llm_text:
                return llm_text, usage

        # 7.5 Explicit Session-Memory Recall Query (LongMemEval)
        user_mems = [m for m in recalled_memories if m["subject_owner"] == "user" and m["category"] != "rejection"]
        if user_mems and any(k in user_message for k in ("我之前说过", "我刚才说", "我最新关注", "我上次说", "what did i say", "remember my")):
            m = user_mems[0]
            return (
                f"根据双通道记忆召回（`{m['id']}`，lane=`{m.get('recall_lane')}`），你当前生效的最新记录为：**{m['content']}**。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 8. Dynamic Requirement Fit Output
        fit_res = next((r for r in tool_results if r.get("tool") == "analyze_requirement_fit"), None)
        if fit_res:
            third_party = [m["content"] for m in all_committed if m["subject_owner"] == "third_party"]
            prefix = (
                f"（归属隔离：已将「{third_party[-1]}」归类为 `third_party`，本次仅围绕你本人/主团队诉求评估。）\n\n"
                if third_party
                else ""
            )
            strong = "\n".join(
                f"- **{m['dimension']}**（证据：`{m['evidence']}`，BM25={m['score']}）"
                for m in fit_res.get("strong_matches", [])
            ) or "- 暂无直接高分命中"
            gaps = "\n".join(
                f"- **{g['dimension']}**：{g['note']}" for g in fit_res.get("explicit_gaps", [])
            ) or "- 未命中明确的 Out of Scope 边界项"
            tail = "" if has_stop_rule else "\n\n如需进一步核对项目细节，可在右侧切换 **Workspace** 或对任意节点执行 **Time-Travel Fork**。"
            return (
                f"{prefix}基于本地工作区动态检索结果，需求对齐如下：\n\n"
                f"**证据支撑的强匹配项**\n{strong}\n\n"
                f"**明确短板与 Out of Scope 边界**\n{gaps}{tail}",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 9. Workspace Search Output (with Honest Abstention on low-score miss)
        kb_res = next((r for r in tool_results if r.get("tool") == "search_workspace_kb"), None)
        if kb_res and kb_res.get("hits") and kb_res["hits"][0]["score"] >= 1.2:
            top = kb_res["hits"][0]
            tail = "" if has_stop_rule else "\n\n你可以在右侧 **Trace & Fork** 查看本次两阶段召回与快照树。"
            return (
                f"命中工作区证据（来源：`{top['chunk_id']}`，BM25={top['score']}）：\n\n{top['content']}{tail}",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        # 10. Honest Abstention (LongMemEval)
        user_mems = [m for m in recalled_memories if m["subject_owner"] == "user" and m["category"] != "rejection"]
        if user_mems and any(k in user_message for k in ("之前", "刚才", "我说过", "预算", "偏好", "记得", "remember", "earlier")):
            m = user_mems[0]
            return (
                f"根据双通道记忆召回（`{m['id']}`，lane=`{m.get('recall_lane')}`），你当前生效的最新记录为：**{m['content']}**。",
                {"prompt_tokens": 0, "completion_tokens": 0},
            )

        return (
            "我在当前本地工作区与会话记忆中没有检索到足够支撑该问题的公开证据（触发如实拒答 Abstention，避免编造事实）。",
            {"prompt_tokens": 0, "completion_tokens": 0},
        )
