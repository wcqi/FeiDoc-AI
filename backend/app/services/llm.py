"""OpenAI-compatible async streaming client for grounded answers."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Sequence
from typing import Any

from openai import AsyncOpenAI

from app.services.rag.retriever import RetrievedChunk


SYSTEM_PROMPT = """你是企业知识库问答助手。请严格依据下方参考资料回答用户问题。
不得使用参考资料之外的知识补充事实，不得猜测或编造。若资料没有足够信息，明确说资料中未提及。
回答中的事实应使用对应的 [序号] 标注来源。不要在正文中虚构文档名；系统会在回答末尾列出引用文档名称。

参考资料：
{context}"""


class OpenAIChatStreamer:
    def __init__(
        self,
        client: Any | None = None,
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self.client = client or AsyncOpenAI(
            api_key=os.getenv("LLM_API_KEY") or "not-configured",
            base_url=os.getenv("LLM_BASE_URL") or None,
        )
        self.model = model or os.getenv("LLM_MODEL", "deepseek-chat")
        self.temperature = float(temperature if temperature is not None else os.getenv("LLM_TEMPERATURE", "0.2"))
        self.max_tokens = int(max_tokens if max_tokens is not None else os.getenv("LLM_MAX_TOKENS", "2048"))

    async def stream_answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> AsyncIterator[str]:
        context = "\n\n".join(
            f"[{index}] 文档：{chunk.document_title}\n内容：{chunk.content}"
            for index, chunk in enumerate(chunks, start=1)
        )
        response = await self.client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            stream=True,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT.format(context=context)},
                {"role": "user", "content": question},
            ],
        )
        async for item in response:
            delta = item.choices[0].delta.content
            if delta:
                yield delta
