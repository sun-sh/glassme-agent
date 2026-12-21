"""Permission-tiered tools for GlassMe: 3 Read-Only tools + 1 Write-Gated draft tool."""
from __future__ import annotations

import re
from typing import Any

from backend.db import Database
from backend.kb import PersonalKB

TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "search_personal_kb": {
        "permission": "read_only",
        "description": "检索个人档案、技能矩阵与项目证据（只读，返回出处 ID）。",
    },
    "inspect_project_artifact": {
        "permission": "read_only",
        "description": "按项目名称或关键词拉取架构取舍、技术栈与实测成果（只读）。",
    },
    "evaluate_jd_fit": {
        "permission": "read_only",
        "description": "结构化拆解 JD 要求并对照真实证据输出强匹配、可迁移项与明确短板（只读）。",
    },
    "propose_contact_draft": {
        "permission": "write_gated",
        "description": "生成约聊或联络草稿并挂起等待人工审批，绝不自动对外发送（受控写入）。",
    },
}


class ToolExecutor:
    """Executes tools while strictly enforcing read-only vs. write-gated backend isolation."""

    def __init__(self, kb: PersonalKB, db: Database) -> None:
        self.kb = kb
        self.db = db

    def run(self, tool_name: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        meta = TOOL_REGISTRY.get(tool_name)
        if not meta:
            return {"ok": False, "error": f"Unknown tool: {tool_name}", "permission": "denied"}

        if tool_name == "search_personal_kb":
            query = str(args.get("query", "")).strip()
            top_k = int(args.get("top_k", 3))
            hits = self.kb.search(query, top_k=top_k)
            return {
                "ok": True,
                "tool": tool_name,
                "permission": "read_only",
                "hits": hits,
                "citations": [h["chunk_id"] for h in hits],
            }

        if tool_name == "inspect_project_artifact":
            project_hint = str(args.get("project", "glassme")).strip()
            proj = self.kb.get_project(project_hint)
            if not proj:
                return {
                    "ok": False,
                    "tool": tool_name,
                    "permission": "read_only",
                    "error": f"未找到与 '{project_hint}' 匹配的项目记录",
                    "citations": [],
                }
            return {
                "ok": True,
                "tool": tool_name,
                "permission": "read_only",
                "artifact": proj,
                "citations": [proj["chunk_id"]],
            }

        if tool_name == "evaluate_jd_fit":
            jd_text = str(args.get("jd_text", "")).strip()
            return self._evaluate_jd_fit(jd_text)

        if tool_name == "propose_contact_draft":
            payload = {
                "visitor_name": str(args.get("visitor_name", "访客")),
                "topic": str(args.get("topic", "技术交流 / 岗位沟通")),
                "preferred_time": str(args.get("preferred_time", "待确认")),
                "contact_channel": str(args.get("contact_channel", "Email / GitHub")),
                "note": str(args.get("note", "")),
            }
            draft = self.db.create_draft(session_id=session_id, tool_name=tool_name, payload=payload)
            return {
                "ok": True,
                "tool": tool_name,
                "permission": "write_gated",
                "requires_approval": True,
                "draft": draft,
                "citations": ["profile.md#s0"],
            }

        return {"ok": False, "error": "Unhandled tool", "permission": "denied"}

    def _evaluate_jd_fit(self, jd_text: str) -> dict[str, Any]:
        text_lower = jd_text.lower()
        strong_rules = [
            ("Agent 状态机与工程编排", ["agent", "智能体", "状态机", "编排", "tool", "mcp", "workflow"], "projects.md#s1"),
            ("LLM 评测与复杂指令遵循", ["eval", "评测", "评估", "指令遵循", "benchmark", "bad case", "数据"], "projects.md#s2"),
            ("记忆管理与混合检索", ["memory", "记忆", "rag", "检索", "bm25", "上下文"], "projects.md#s3"),
            ("Python / FastAPI 后端工程", ["python", "fastapi", "后端", "工程", "稳定性", "api"], "skills.md#s2"),
        ]
        gap_rules = [
            ("高并发底层分布式存储内核", ["分布式存储", "存储内核", "rocksdb", "ceph", "paxos", "raft"]),
            ("千万级 QPS C++ 底层网络引擎", ["c++", "dpdk", "千万级", "底层网络"]),
            ("纯前端全栈视觉/动效主导", ["纯前端", "react native", "ios", "android", "客户端渲染"]),
        ]

        strong_matches: list[dict[str, str]] = []
        gaps: list[dict[str, str]] = []
        citations: list[str] = ["profile.md#s2"]

        for label, keywords, cite in strong_rules:
            if any(k in text_lower for k in keywords):
                strong_matches.append({"dimension": label, "evidence": cite})
                citations.append(cite)

        for label, keywords in gap_rules:
            if any(k in text_lower for k in keywords):
                gaps.append({"dimension": label, "note": "档案明确标注未主导该领域，禁止夸大"})

        if not strong_matches:
            hits = self.kb.search(jd_text, top_k=2)
            for h in hits:
                strong_matches.append({"dimension": h["heading"], "evidence": h["chunk_id"]})
                citations.append(h["chunk_id"])

        transferable = [
            "可快速迁移：基于 Python + 自动化评测管道接入新业务模型与私有工具链",
            "工程兜底：具备 Human-in-the-loop 安全边界与回归防退化经验",
        ]
        if not gaps:
            gaps.append(
                {
                    "dimension": "待澄清的专属业务约束",
                    "note": "未在输入中提供具体团队规模、SLA 与并发指标，需进一步对齐",
                }
            )

        # Deduplicate citations preserving order
        dedup_citations = list(dict.fromkeys(citations))
        return {
            "ok": True,
            "tool": "evaluate_jd_fit",
            "permission": "read_only",
            "strong_matches": strong_matches,
            "transferable": transferable,
            "explicit_gaps": gaps,
            "citations": dedup_citations,
        }
