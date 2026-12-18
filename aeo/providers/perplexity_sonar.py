"""Perplexity Sonar API provider with native web citations."""

from __future__ import annotations

import os
from typing import Any

from .base import BaseProvider, ProviderResponse, deduplicate_urls, extract_urls_from_text


class PerplexitySonarProvider(BaseProvider):
    name = "perplexity"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int = 60,
        max_retries: int = 3,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, max_retries=max_retries)
        self.api_key = api_key or os.environ.get("PERPLEXITY_API_KEY", "")
        if not self.api_key:
            raise ValueError("PERPLEXITY_API_KEY is not set.")
        self.model = model or os.environ.get("PERPLEXITY_MODEL", "sonar")

    def query(self, prompt: str, market: str = "GLOBAL", language: str = "en", repeat_index: int = 0) -> ProviderResponse:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": f"Answer accurately and concisely for market {market} ({language}).",
                },
                {"role": "user", "content": prompt},
            ],
        }
        try:
            data, latency_ms = self._post_json("https://api.perplexity.ai/chat/completions", headers, payload)
        except Exception as exc:
            return ProviderResponse(engine=self.name, model=self.model, answer_text="", error=str(exc))

        answer = ""
        choices = data.get("choices") or []
        if choices:
            answer = ((choices[0].get("message") or {}).get("content") or "").strip()

        urls = list(data.get("citations") or [])
        urls.extend(extract_urls_from_text(answer))
        return ProviderResponse(
            engine=self.name,
            model=self.model,
            answer_text=answer,
            cited_urls=deduplicate_urls(urls),
            latency_ms=latency_ms,
        )
