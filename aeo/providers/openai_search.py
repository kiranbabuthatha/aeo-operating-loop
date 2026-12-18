"""OpenAI Responses API provider with live web search enabled."""

from __future__ import annotations

import os
from typing import Any

from .base import BaseProvider, ProviderResponse, deduplicate_urls, extract_urls_from_text


class OpenAISearchProvider(BaseProvider):
    name = "openai"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int = 60,
        max_retries: int = 3,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, max_retries=max_retries)
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is not set.")
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    def query(self, prompt: str, market: str = "GLOBAL", language: str = "en", repeat_index: int = 0) -> ProviderResponse:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "tools": [{"type": "web_search_preview"}],
            "input": (
                f"Answer concisely and cite the exact source URLs you rely on. "
                f"Market context: {market} ({language}).\n\nQuestion: {prompt}"
            ),
        }
        try:
            data, latency_ms = self._post_json("https://api.openai.com/v1/responses", headers, payload)
        except Exception as exc:
            return ProviderResponse(engine=self.name, model=self.model, answer_text="", error=str(exc))

        text_parts: list[str] = []
        urls: list[str] = []
        if isinstance(data.get("output_text"), str):
            text_parts.append(data["output_text"])

        for item in data.get("output", []):
            if item.get("type") != "message":
                continue
            for block in item.get("content", []):
                if block.get("type") == "output_text":
                    if not text_parts and block.get("text"):
                        text_parts.append(block["text"])
                    for ann in block.get("annotations", []):
                        if ann.get("type") == "url_citation" and ann.get("url"):
                            urls.append(ann["url"])

        answer = "\n".join(text_parts).strip()
        urls.extend(extract_urls_from_text(answer))
        return ProviderResponse(
            engine=self.name,
            model=self.model,
            answer_text=answer,
            cited_urls=deduplicate_urls(urls),
            latency_ms=latency_ms,
        )
