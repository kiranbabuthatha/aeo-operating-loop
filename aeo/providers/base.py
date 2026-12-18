"""Base provider contract and shared HTTP retry + URL extraction helpers."""

from __future__ import annotations

import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import requests

URL_RE = re.compile(r"https?://[^\s\)\]>\"'`]+", re.I)


@dataclass
class ProviderResponse:
    engine: str
    model: str
    answer_text: str
    cited_urls: list[str] = field(default_factory=list)
    latency_ms: int = 0
    error: str = ""


def extract_urls_from_text(text: str) -> list[str]:
    found = URL_RE.findall(text or "")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in found:
        url = raw.rstrip(".,;:!?")
        if url not in seen:
            seen.add(url)
            cleaned.append(url)
    return cleaned


def deduplicate_urls(urls: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = (raw or "").strip().rstrip(".,;:!?")
        if u and u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            out.append(u)
    return out


class BaseProvider(ABC):
    name: str = "base"

    def __init__(self, timeout_seconds: int = 60, max_retries: int = 3) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    @abstractmethod
    def query(self, prompt: str, market: str = "GLOBAL", language: str = "en", repeat_index: int = 0) -> ProviderResponse:
        raise NotImplementedError

    def _post_json(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        params: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], int]:
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            start = time.monotonic()
            try:
                resp = requests.post(
                    url,
                    headers=headers,
                    json=payload,
                    params=params,
                    timeout=self.timeout_seconds,
                )
                latency_ms = int((time.monotonic() - start) * 1000)
                if resp.status_code in (429, 500, 502, 503, 504):
                    retry_after = float(resp.headers.get("Retry-After", 1.5 * (2**attempt)))
                    time.sleep(min(retry_after, 30.0))
                    continue
                resp.raise_for_status()
                return resp.json(), latency_ms
            except requests.RequestException as exc:
                last_err = exc
                time.sleep(min(1.5 * (2**attempt), 15.0))
        raise RuntimeError(f"{self.name} request failed after {self.max_retries} attempts: {last_err}")
