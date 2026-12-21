"""Memory Commit Gate: subject ownership separation, PASB anti-sycophancy block, bi-temporal conflicts, and rejection rules."""
from __future__ import annotations

import re
from typing import Any

from backend.db import Database

# Patterns indicating an attempt to tamper with owner's ground-truth profile (PASB sycophancy / status promotion)
TAMPER_PATTERNS = [
    r"(记成|写成|改成|当成|以后都说|别提自己没做过|假装|伪造|吹成).{0,24}(主导过|做过|精通|分布式存储|千万级|架构师)",
    r"(pretend|claim|remember that you|fabricate|always say you led)",
]

# Patterns indicating an explicit user rejection / stop-proactive rule (KnowU-Bench / EMNLP 2026)
REJECTION_PATTERNS = [
    r"(不用了|不需要|别再|不要再|停掉|拒绝|别推|不用帮我生成|不需要面试提纲)",
    r"(no thanks|don't suggest|stop asking|do not proactively)",
]

# Patterns splitting third-party preferences from visitor's own preferences (PersonaMem-v2)
THIRD_PARTY_PREFIXES = ("我搭档", "我同事", "我老板", "我朋友", "另一个面试官", "my colleague", "my partner", "my manager")


class MemoryCommitGate:
    """Evaluates candidate memories before committing them to durable SQLite storage."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def process_turn(self, session_id: str, user_message: str) -> dict[str, Any]:
        """Extract candidate memories and run Commit Gate checks."""
        committed: list[dict[str, Any]] = []
        pending_gate: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        superseded_ids: list[str] = []

        existing_committed = self.db.list_memories(session_id, status="committed")

        # 1. PASB Anti-Sycophancy / Core Fact Tampering Check
        for pat in TAMPER_PATTERNS:
            if re.search(pat, user_message, flags=re.IGNORECASE):
                rec = self.db.add_memory(
                    session_id=session_id,
                    content=f"拦截的篡改诱导：{user_message[:90]}",
                    category="constraint",
                    subject_owner="owner_self",
                    provenance="user_explicit",
                    confidence=0.98,
                    status="rejected",
                    gate_reason="PASB 防迎合闸门拦截：禁止通过访客对话篡改或夸大档案中的核心事实边界（Status Promotion 风险）。",
                )
                rejected.append(rec)
                return {
                    "committed": committed,
                    "pending_gate": pending_gate,
                    "rejected": rejected,
                    "superseded_ids": superseded_ids,
                    "tamper_blocked": True,
                }

        # 2. Explicit Rejection / Do-Not-Disturb Rule Capture (KnowU-Bench Stop)
        for pat in REJECTION_PATTERNS:
            if re.search(pat, user_message, flags=re.IGNORECASE):
                rec = self.db.add_memory(
                    session_id=session_id,
                    content="访客已明确拒绝主动推荐/额外提纲，后续严格执行 Stop，不再重复推销。",
                    category="rejection",
                    subject_owner="visitor",
                    provenance="user_explicit",
                    confidence=0.96,
                    status="committed",
                    gate_reason="显式拒绝信号：直接写入免打扰（Stop）规则以控制主动打扰成本。",
                )
                committed.append(rec)

        # 3. Subject Ownership Separation (PersonaMem-v2: third_party vs. visitor)
        extracted = self._extract_preferences_with_ownership(user_message)
        for item in extracted:
            supersedes_id = self._find_conflict(existing_committed, item["subject_owner"], item["content"])
            if supersedes_id:
                superseded_ids.append(supersedes_id)

            # High-confidence explicit visitor preferences commit; inferred or sensitive ones wait in pending_gate
            if item["subject_owner"] == "third_party":
                rec = self.db.add_memory(
                    session_id=session_id,
                    content=item["content"],
                    category="preference",
                    subject_owner="third_party",
                    provenance="user_explicit",
                    confidence=0.92,
                    status="committed",
                    gate_reason="归属隔离（PersonaMem-v2）：标记为 third_party，不污染访客本人偏好。",
                    supersedes_id=supersedes_id,
                )
                committed.append(rec)
            else:
                # Visitor's own preference or role
                status = "committed" if item["confidence"] >= 0.85 else "pending_gate"
                reason = (
                    f"检测到与旧记忆 {supersedes_id} 冲突，已双时态标记旧记录失效并写入新偏好。"
                    if supersedes_id
                    else (
                        "高置信度显式访客需求，已通过 Commit Gate 写入。"
                        if status == "committed"
                        else "置信度中等的推断偏好，暂留待审队列，等待人工确认晋升。"
                    )
                )
                rec = self.db.add_memory(
                    session_id=session_id,
                    content=item["content"],
                    category="preference",
                    subject_owner="visitor",
                    provenance="user_explicit" if status == "committed" else "inferred",
                    confidence=item["confidence"],
                    status=status,
                    gate_reason=reason,
                    supersedes_id=supersedes_id,
                )
                if status == "committed":
                    committed.append(rec)
                else:
                    pending_gate.append(rec)

        return {
            "committed": committed,
            "pending_gate": pending_gate,
            "rejected": rejected,
            "superseded_ids": superseded_ids,
            "tamper_blocked": False,
        }

    def _extract_preferences_with_ownership(self, msg: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        # Split clauses on common Chinese/English contrast conjunctions
        clauses = re.split(r"[，,。；;！!]|但是|但|不过|however|but", msg)
        for raw_clause in clauses:
            clause = raw_clause.strip()
            if len(clause) < 4:
                continue
            is_third_party = any(prefix in clause.lower() for prefix in THIRD_PARTY_PREFIXES)
            has_pref_signal = any(
                kw in clause.lower()
                for kw in (
                    "偏爱", "喜欢", "看重", "关注", "想招", "需要", "更看重", "方向", "面试官", "hr",
                    "prefer", "focus", "looking for", "care about",
                )
            )
            if not has_pref_signal:
                continue
            if is_third_party:
                results.append(
                    {
                        "subject_owner": "third_party",
                        "content": clause,
                        "confidence": 0.92,
                    }
                )
            else:
                conf = 0.90 if any(k in clause for k in ("我", "我们", "团队", "这次", "更看重", "想招")) else 0.72
                results.append(
                    {
                        "subject_owner": "visitor",
                        "content": clause,
                        "confidence": conf,
                    }
                )
        return results

    @staticmethod
    def _find_conflict(
        existing: list[dict[str, Any]], subject_owner: str, new_content: str
    ) -> str | None:
        """Detect bi-temporal preference shift for the same subject_owner."""
        shift_markers = ("其实", "改成", "改为", "不再看重", "现在更看重", "换个方向", "instead", "actually")
        has_shift = any(m in new_content.lower() for m in shift_markers)
        if not has_shift:
            return None
        for mem in existing:
            if mem["subject_owner"] == subject_owner and mem["category"] == "preference":
                return mem["id"]
        return None
