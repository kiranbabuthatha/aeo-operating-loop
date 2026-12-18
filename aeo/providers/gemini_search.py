"""Google Gemini API provider with Google Search grounding enabled."""

from __future__ import annotations

import os
from typing import Any

from .base import BaseProvider, ProviderResponse, deduplicate_urls, extract_urls_from_text


class GeminiSearchProvider(BaseProvider):
    name = "gemini"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int = 60,
        max_retries: int = 3,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, max_retries=max_retries)
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not set.")
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

    def query(self, prompt: str, market: str = "GLOBAL", language: str = "en", repeat_index: int = 0) -> ProviderResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        headers = {"Content-Type": "application/json"}
        payload: dict[str, Any] = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": (
                                f"Answer concisely using grounded web sources. "
                                f"Market context: {market} ({language}).\n\nQuestion: {prompt}"
                            )
                        }
                    ]
                }
            ],
            "tools": [{"google_search": {}}],
        }
        try:
            data, latency_ms = self._post_json(url, headers, payload, params={"key": self.api_key})
        except Exception as exc:
            return ProviderResponse(engine=self.name, model=self.model, answer_text="", error=str(exc))

        text_parts: list[str] = []
        urls: list[str] = []
        for cand in data.get("candidates", []):
            content = cand.get("content", {})
            for part in content.get("parts", []):
                if part.get("text"):
                    text_parts.append(part["text"])
            grounding = cand.get("groundingMetadata") or {}
            for chunk in grounding.get("groundingChunks", []):
                web = chunk.get("web") or {}
                if web.get("uri"):
                    urls.append(web["uri"])

        answer = "\n".join(text_parts).strip()
        urls.extend(extract_urls_from_text(answer))
        return ProviderResponse(
            engine=self.name,
            model=self.model,
            answer_text=answer,
            cited_urls=deduplicate_urls(urls),
            latency_ms=latency_ms,
        )
