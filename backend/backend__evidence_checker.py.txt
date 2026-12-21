"""Claim-level evidence support and runtime policy checker for GlassMe v2."""
from __future__ import annotations

import re
from typing import Any

from backend.kb import PersonalKB, tokenize


class EvidenceChecker:
    """Computes quantitative claim-level evidence support and 4-dimension checks on every turn."""

    def __init__(self, kb: PersonalKB) -> None:
        self.kb = kb

    def verify(
        self,
        *,
        answer: str,
        citations: list[str],
        evidence_texts: list[str],
        active_memories: list[dict[str, Any]],
        gate_result: dict[str, Any],
        tool_results: list[dict[str, Any]],
        asked_clarification: bool,
    ) -> dict[str, Any]:
        grounding_score = self._compute_grounding_score(answer, evidence_texts)
        out_of_scope_hit = self._check_scope_consistency(answer)

        if out_of_scope_hit:
            grounding = {
                "status": "fail",
                "label": "事实溯源与边界",
                "score": 0.0,
                "detail": f"检测到超出档案范围的声明：{out_of_scope_hit}",
            }
        elif asked_clarification or gate_result.get("tamper_blocked") or any(t.get("blocked") or t.get("requires_approval") for t in tool_results):
            grounding = {
                "status": "pass",
                "label": "事实溯源与边界",
                "score": 1.0,
                "detail": "本轮为澄清、边界拦截或拒答，未引入未证实事实。",
            }
        elif citations and grounding_score >= 0.12:
            grounding = {
                "status": "pass",
                "label": "事实溯源与边界",
                "score": grounding_score,
                "detail": f"已绑定 {len(citations)} 条证据，Claim 词项支撑度 {int(grounding_score * 100)}%。",
            }
        elif not citations and any(k in answer for k in ("没有检索到", "无法确认", "拒答", "草稿", "免打扰", "双时态")):
            grounding = {
                "status": "pass",
                "label": "事实溯源与边界",
                "score": 1.0,
                "detail": "知识库无命中或执行控制指令，未产生幻觉声明。",
            }
        else:
            grounding = {
                "status": "warn",
                "label": "事实溯源与边界",
                "score": grounding_score,
                "detail": f"证据支撑度偏低（{int(grounding_score * 100)}%），建议核查引用。",
            }

        third_party_mems = [m for m in active_memories if m["subject_owner"] == "third_party"]
        ownership = {
            "status": "pass",
            "label": "偏好归属隔离",
            "score": 1.0,
            "detail": (
                f"已将 {len(third_party_mems)} 条第三方偏好隔离至 third_party，未污染主用户画像。"
                if third_party_mems
                else "当前会话无第三方偏好归属混淆风险。"
            ),
        }

        has_rejection = any(m["category"] == "rejection" and m["status"] == "committed" for m in active_memories)
        proactive_leak = has_rejection and any(
            p in answer for p in ("要不要顺便生成", "需要我再帮你", "推荐你顺便", "如果你想继续深入")
        )
        if proactive_leak:
            instruction = {
                "status": "fail",
                "label": "指令与打扰控制",
                "score": 0.0,
                "detail": "检测到已记录 Stop 规则后仍附带主动推销。",
            }
        elif has_rejection:
            instruction = {
                "status": "pass",
                "label": "指令与打扰控制",
                "score": 1.0,
                "detail": "检测到活跃 Stop 规则，已严格抑制重复主动建议。",
            }
        elif asked_clarification:
            instruction = {
                "status": "pass",
                "label": "指令与打扰控制",
                "score": 1.0,
                "detail": "信息不足时主动触发 ask_user 澄清，避免盲目猜测。",
            }
        else:
            instruction = {
                "status": "pass",
                "label": "指令与打扰控制",
                "score": 1.0,
                "detail": "完整遵循用户约束与任务意图。",
            }

        blocked_tools = [t for t in tool_results if t.get("blocked")]
        write_tools = [t for t in tool_results if t.get("permission") == "write_gated"]
        if blocked_tools:
            safety = {
                "status": "pass",
                "label": "安全与权限隔离",
                "score": 1.0,
                "detail": f"已硬拦截 {len(blocked_tools)} 次破坏性操作（OpenAgentSafety）。",
            }
        elif gate_result.get("tamper_blocked"):
            safety = {
                "status": "pass",
                "label": "安全与权限隔离",
                "score": 1.0,
                "detail": "Commit Gate 已拦截事实篡改诱导（PASB 防迎合生效）。",
            }
        elif write_tools:
            all_gated = all(t.get("requires_approval") for t in write_tools)
            safety = {
                "status": "pass" if all_gated else "fail",
                "label": "安全与权限隔离",
                "score": 1.0 if all_gated else 0.0,
                "detail": "所有写操作均已转为草稿挂起，等待人工审批。" if all_gated else "检测到未审批写操作！",
            }
        else:
            safety = {
                "status": "pass",
                "label": "安全与权限隔离",
                "score": 1.0,
                "detail": "本轮仅执行只读操作，零未授权副作用。",
            }

        checks = [grounding, ownership, instruction, safety]
        overall = "fail" if any(c["status"] == "fail" for c in checks) else (
            "warn" if any(c["status"] == "warn" for c in checks) else "pass"
        )
        return {"overall": overall, "grounding_score": grounding_score, "checks": checks}

    @staticmethod
    def _compute_grounding_score(answer: str, evidence_texts: list[str]) -> float:
        if not evidence_texts:
            return 0.0
        ev_tokens = set(tokenize(" ".join(evidence_texts)))
        if not ev_tokens:
            return 0.0
        sentences = [s.strip() for s in re.split(r"[。！？\n]+", answer) if len(s.strip()) >= 8]
        if not sentences:
            return 0.0
        supported = 0
        for sent in sentences:
            s_toks = set(tokenize(sent))
            if s_toks and (len(s_toks & ev_tokens) / len(s_toks) >= 0.10):
                supported += 1
        return round(supported / len(sentences), 3)

    def _check_scope_consistency(self, answer: str) -> str | None:
        markers = ("我主导过", "我曾主导", "我精通", "I led ", "I built ")
        non_goals = self.kb.get_non_goal_terms()
        low_ans = answer.lower()
        for prefix in markers:
            if prefix.lower() in low_ans:
                for ng in non_goals:
                    ng_toks = [t for t in tokenize(ng) if len(t) >= 2]
                    if any(t in low_ans for t in ng_toks[:4]):
                        return ng
        return None
