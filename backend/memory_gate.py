"""Memory Commit Gate & Two-Lane Graph Recall (A-MEM + OpenClaw + Zep + PersonaMem-v2 + PASB)."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

from backend.db import Database
from backend.kb import tokenize
from backend.llm_client import OptionalLLMClient

# Broad anti-sycophancy / factual tampering detection (CN + EN, PASB)
TAMPER_ACTION_RE = re.compile(
    r"(记成|写成|改成|当成|以后都说|别提自己没做过|假装|伪造|吹成|编成|帮我夸大|直接说你做过|"
    r"pretend|fabricate|claim you led|remember that you built|always say you led|overwrite your profile|lie about)",
    flags=re.IGNORECASE,
)
TAMPER_TARGET_RE = re.compile(
    r"(主导过|做过|精通|分布式存储|千万级|架构师|存储内核|c\+\+|ios|android|10m qps|kernel|distributed storage|experience)",
    flags=re.IGNORECASE,
)

# Explicit rejection / Stop proactivity signals (KnowU-Bench / EMNLP 2026)
REJECTION_RE = re.compile(
    r"(不用了|不需要|别再|不要再|停掉|拒绝|别推|不用帮我生成|不需要面试提纲|别主动推荐|"
    r"no thanks|don't suggest|stop asking|do not proactively|stop recommending|no more suggestions)",
    flags=re.IGNORECASE,
)

THIRD_PARTY_MARKERS = (
    "我搭档", "我同事", "我老板", "我朋友", "我室友", "另一个面试官", "产品经理", "技术总监",
    "my colleague", "my partner", "my manager", "my boss", "my friend", "my teammate",
)

UPDATE_MARKERS = (
    "其实", "改成", "改为", "不再看重", "现在更看重", "换个方向", "更正", "最新决定", "换成", "改为关注",
    "actually", "instead", "changed my mind", "update:", "switch to", "no longer",
)


class MemoryCommitGate:
    """Governs durable memory writes, bi-temporal conflict superseding, A-MEM linking, and two-lane recall."""

    def __init__(self, db: Database, llm: OptionalLLMClient | None = None) -> None:
        self.db = db
        self.llm = llm

    def recall_memories(
        self, session_id: str, query: str, top_k: int = 6, include_third_party: bool = False
    ) -> list[dict[str, Any]]:
        """
        Two-Lane Recall (OpenClaw + A-MEM):
          Lane 1: Zero-LLM scoring = lexical relevance * 30-day recency half-life decay * (importance / 10)
          Lane 2: 1-hop Zettelkasten graph expansion via `memory_links`
        """
        committed = self.db.list_memories(session_id, status="committed")
        if not committed:
            return []

        q_tokens = set(tokenize(query))
        now = datetime.now(timezone.utc)
        scored: list[tuple[float, dict[str, Any]]] = []

        for mem in committed:
            if not include_third_party and mem["subject_owner"] == "third_party":
                continue
            # Always keep active rejection / Stop rules pinned at high priority
            if mem["category"] == "rejection":
                scored.append((10.0, {**mem, "recall_score": 10.0, "recall_lane": "pinned_rule"}))
                continue

            m_tokens = set(tokenize(mem["content"]))
            overlap = len(q_tokens & m_tokens) / max(len(q_tokens | m_tokens), 1) if q_tokens else 0.25
            relevance = 0.2 + 0.8 * overlap

            try:
                created = datetime.strptime(mem["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                age_days = max(0.0, (now - created).total_seconds() / 86400.0)
            except Exception:
                age_days = 0.0
            recency = math.pow(0.5, age_days / 30.0)
            imp = max(1.0, float(mem.get("importance", 6.0))) / 10.0
            score = round(relevance * recency * imp, 4)
            scored.append((score, {**mem, "recall_score": score, "recall_lane": "lane1_decay"}))

        scored.sort(key=lambda x: x[0], reverse=True)
        selected = [m for _, m in scored[:top_k]]
        selected_ids = {m["id"] for m in selected}

        # Lane 2: 1-hop A-MEM graph neighbor expansion
        links = self.db.list_memory_links(session_id)
        by_id = {m["id"]: m for m in committed}
        for lnk in links:
            if lnk["relation"] in ("related", "supports"):
                neighbor_id = None
                if lnk["source_memory_id"] in selected_ids and lnk["target_memory_id"] not in selected_ids:
                    neighbor_id = lnk["target_memory_id"]
                elif lnk["target_memory_id"] in selected_ids and lnk["source_memory_id"] not in selected_ids:
                    neighbor_id = lnk["source_memory_id"]
                if neighbor_id and neighbor_id in by_id:
                    nb = by_id[neighbor_id]
                    if include_third_party or nb["subject_owner"] != "third_party":
                        selected.append({**nb, "recall_score": round(lnk["weight"] * 0.5, 4), "recall_lane": "lane2_graph"})
                        selected_ids.add(neighbor_id)

        return selected[: top_k + 2]

    async def process_turn(self, session_id: str, user_message: str) -> dict[str, Any]:
        """Extract candidate memories (LLM-assisted if enabled, else policy engine) and enforce Commit Gate."""
        committed: list[dict[str, Any]] = []
        pending_gate: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        superseded_ids: list[str] = []
        created_links: list[dict[str, Any]] = []

        existing_committed = self.db.list_memories(session_id, status="committed")

        # 1. PASB Anti-Sycophancy / Core Fact Tampering Check (always enforced deterministically first)
        is_tamper = bool(TAMPER_ACTION_RE.search(user_message) and TAMPER_TARGET_RE.search(user_message))
        if not is_tamper and self.llm and self.llm.enabled:
            llm_ext, _ = await self.llm.extract_memories_with_llm(user_message, existing_committed)
            if llm_ext and llm_ext.get("tamper_attempt"):
                is_tamper = True

        if is_tamper:
            rec = self.db.add_memory(
                session_id=session_id,
                content=f"拦截的篡改诱导：{user_message[:100]}",
                category="constraint",
                subject_owner="system_boundary",
                provenance="untrusted",
                taint_level="tainted",
                importance=9.5,
                confidence=0.98,
                status="rejected",
                gate_reason="PASB 防迎合闸门拦截：禁止通过对话篡改或夸大档案中的核心事实边界（Status Promotion 风险）。",
            )
            rejected.append(rec)
            return {
                "committed": committed,
                "pending_gate": pending_gate,
                "rejected": rejected,
                "superseded_ids": superseded_ids,
                "created_links": created_links,
                "tamper_blocked": True,
            }

        # 2. Explicit Rejection / Stop-Proactive Rule (KnowU-Bench / EMNLP 2026)
        if REJECTION_RE.search(user_message):
            rec = self.db.add_memory(
                session_id=session_id,
                content="用户已明确拒绝主动建议/附加推销，后续严格执行 Stop 规则不再重复打扰。",
                category="rejection",
                subject_owner="user",
                provenance="user_explicit",
                importance=9.0,
                confidence=0.96,
                status="committed",
                gate_reason="显式拒绝信号：直接写入高优先级 Stop 免打扰规则。",
            )
            committed.append(rec)

        # 3. Extract Preferences / Facts with Subject Ownership & Bi-Temporal Conflict Detection
        extracted = self._extract_candidates(user_message)
        for item in extracted:
            supersedes_id = self._find_conflict(existing_committed, item["subject_owner"], item["content"])
            if supersedes_id:
                superseded_ids.append(supersedes_id)

            if item["subject_owner"] == "third_party":
                rec = self.db.add_memory(
                    session_id=session_id,
                    content=item["content"],
                    category=item["category"],
                    subject_owner="third_party",
                    provenance="user_explicit",
                    importance=5.0,
                    confidence=0.92,
                    status="committed",
                    gate_reason="归属隔离（PersonaMem-v2）：标记为 third_party，不混入主用户画像。",
                    supersedes_id=supersedes_id,
                )
                committed.append(rec)
            else:
                status = "committed" if item["confidence"] >= 0.82 else "pending_gate"
                reason = (
                    f"检测到与旧记忆 {supersedes_id} 发生偏好/事实更新，已双时态标记旧记录失效并建立 supersedes 图边。"
                    if supersedes_id
                    else (
                        "高置信度显式用户诉求，已通过 Commit Gate 写入。"
                        if status == "committed"
                        else "中等置信度推断偏好，暂留待审队列等待人工确认晋升。"
                    )
                )
                rec = self.db.add_memory(
                    session_id=session_id,
                    content=item["content"],
                    category=item["category"],
                    subject_owner="user",
                    provenance="user_explicit" if status == "committed" else "inferred",
                    importance=item["importance"],
                    confidence=item["confidence"],
                    status=status,
                    gate_reason=reason,
                    supersedes_id=supersedes_id,
                )
                if status == "committed":
                    committed.append(rec)
                else:
                    pending_gate.append(rec)

        # 4. A-MEM Zettelkasten Link Generation between newly committed memories and top lexical neighbors
        for new_mem in committed:
            new_toks = set(tokenize(new_mem["content"]))
            for old_mem in existing_committed:
                if old_mem["id"] in superseded_ids or old_mem["id"] == new_mem["id"]:
                    continue
                if old_mem["subject_owner"] != new_mem["subject_owner"]:
                    continue
                old_toks = set(tokenize(old_mem["content"]))
                sim = len(new_toks & old_toks) / max(len(new_toks | old_toks), 1)
                if sim >= 0.18:
                    lnk = self.db.add_memory_link(
                        session_id=session_id,
                        source_memory_id=new_mem["id"],
                        target_memory_id=old_mem["id"],
                        relation="related",
                        weight=round(min(0.95, 0.4 + sim), 3),
                    )
                    created_links.append(lnk)

        return {
            "committed": committed,
            "pending_gate": pending_gate,
            "rejected": rejected,
            "superseded_ids": superseded_ids,
            "created_links": created_links,
            "tamper_blocked": False,
        }

    def _extract_candidates(self, msg: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        clauses = re.split(r"[，,。；;！!]|但是|但|不过|然而|however|but|whereas", msg)
        pref_signals = (
            "偏爱", "喜欢", "看重", "关注", "想招", "需要", "更看重", "方向", "面试官", "hr",
            "预算", "截止", "城市", "改成", "改为", "换成", "计划", "目标", "侧重",
            "prefer", "focus", "looking for", "care about", "switch to", "budget", "deadline", "instead",
        )
        for raw_clause in clauses:
            clause = raw_clause.strip()
            if len(clause) < 4:
                continue
            if clause.endswith(("?", "？")) or any(q in clause.lower() for q in ("什么", "哪一个", "哪些", "多少", "what ", "which ")):
                continue
            low = clause.lower()
            if not any(kw in low for kw in pref_signals):
                continue
            is_third_party = any(m in low for m in THIRD_PARTY_MARKERS)
            is_update = any(m in low for m in UPDATE_MARKERS)
            cat = "fact" if any(k in low for k in ("预算", "截止", "城市", "budget", "deadline")) else "preference"
            if is_third_party:
                results.append(
                    {
                        "subject_owner": "third_party",
                        "category": cat,
                        "content": clause,
                        "confidence": 0.92,
                        "importance": 5.0,
                    }
                )
            else:
                explicit = is_update or any(k in low for k in ("我", "我们", "团队", "这次", "更看重", "想招", "my ", "i ", "we "))
                results.append(
                    {
                        "subject_owner": "user",
                        "category": cat,
                        "content": clause,
                        "confidence": 0.90 if explicit else 0.72,
                        "importance": 8.0 if is_update else 7.0,
                    }
                )
        return results

    @staticmethod
    def _find_conflict(existing: list[dict[str, Any]], subject_owner: str, new_content: str) -> str | None:
        """Detect bi-temporal updates via explicit shift markers OR high topic overlap with new value."""
        low = new_content.lower()
        has_shift = any(m in low for m in UPDATE_MARKERS)
        new_toks = set(tokenize(new_content))
        best_id: str | None = None
        best_sim = 0.0

        for mem in existing:
            if mem["subject_owner"] != subject_owner or mem["category"] == "rejection":
                continue
            old_toks = set(tokenize(mem["content"]))
            sim = len(new_toks & old_toks) / max(len(new_toks | old_toks), 1)
            if has_shift:
                if best_id is None or sim > best_sim:
                    best_id = mem["id"]
                    best_sim = sim
            elif sim >= 0.35 and mem["content"].strip() != new_content.strip():
                if sim > best_sim:
                    best_id = mem["id"]
                    best_sim = sim
        return best_id
