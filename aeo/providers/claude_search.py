"""Anthropic Claude Messages API provider with web search tool enabled."""

from __future__ import annotations

import os
from typing import Any

from .base import BaseProvider, ProviderResponse, deduplicate_urls, extract_urls_from_text


class ClaudeSearchProvider(BaseProvider):
    name = "claude"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int = 60,
        max_retries: int = 3,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, max_retries=max_retries)
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is not set.")
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-20250514")

    def query(self, prompt: str, market: str = "GLOBAL", language: str = "en", repeat_index: int = 0) -> ProviderResponse:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 1024,
            "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}],
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"Answer concisely and cite the web sources you used. "
                        f"Market context: {market} ({language}).\n\nQuestion: {prompt}"
                    ),
                }
            ],
        }
        try:
            data, latency_ms = self._post_json("https://api.anthropic.com/v1/messages", headers, payload)
        except Exception as exc:
            return ProviderResponse(engine=self.name, model=self.model, answer_text="", error=str(exc))

        text_parts: list[str] = []
        urls: list[str] = []
        for block in data.get("content", []):
            if block.get("type") == "text":
                if block.get("text"):
                    text_parts.append(block["text"])
                for cit in block.get("citations", []) or []:
                    if cit.get("url"):
                        urls.append(cit["url"])
            elif block.get("type") == "web_search_tool_result":
                for res in block.get("content", []) or []:
                    if isinstance(res, dict) and res.get("url"):
                        urls.append(res["url"])

        answer = "\n".join(text_parts).strip()
        urls.extend(extract_urls_from_text(answer))
        return ProviderResponse(
            engine=self.name,
            model=self.model,
            answer_text=answer,
            cited_urls=deduplicate_urls(urls),
            latency_ms=latency_ms,
        )
