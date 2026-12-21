"""Optional OpenAI-compatible LLM client with zero-key local fallback."""
from __future__ import annotations

from typing import Any

import httpx

from backend.config import OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL


class OptionalLLMClient:
    """Calls an OpenAI-compatible endpoint if configured; otherwise returns None so the local engine handles it."""

    def __init__(self) -> None:
        self.api_key = OPENAI_API_KEY
        self.base_url = OPENAI_BASE_URL
        self.model = OPENAI_MODEL

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def synthesize_answer(
        self,
        *,
        user_message: str,
        evidence_blocks: list[str],
        visitor_memories: list[str],
        has_stop_rule: bool,
    ) -> tuple[str | None, dict[str, int]]:
        if not self.enabled:
            return None, {"prompt_tokens": 0, "completion_tokens": 0}

        system_prompt = (
            "你是 GlassMe 透明盒个人分身智能体。请严格基于提供的知识库证据用简体中文回答，"
            "绝不编造未在证据中出现的经历，在关键结论后保留方括号出处 ID。"
            + (" 访客已拒绝主动建议，严禁在末尾推销面试提纲或额外建议。" if has_stop_rule else "")
        )
        user_payload = (
            f"访客问题：{user_message}\n\n"
            f"访客生效偏好：{visitor_memories or ['暂无']}\n\n"
            f"知识库证据：\n" + "\n---\n".join(evidence_blocks or ["暂无直接命中"])
        )
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "temperature": 0.2,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_payload},
                        ],
                    },
                )
                resp.raise_for_status()
                data: dict[str, Any] = resp.json()
                text = data["choices"][0]["message"]["content"].strip()
                usage = data.get("usage", {})
                return text, {
                    "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                    "completion_tokens": int(usage.get("completion_tokens", 0)),
                }
        except Exception:
            return None, {"prompt_tokens": 0, "completion_tokens": 0}
