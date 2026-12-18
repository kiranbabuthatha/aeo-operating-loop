"""Provider factory for AI search engines."""

from __future__ import annotations

from ..config import LoopConfig
from .base import BaseProvider, ProviderResponse
from .claude_search import ClaudeSearchProvider
from .gemini_search import GeminiSearchProvider
from .mock_provider import MockSearchProvider
from .openai_search import OpenAISearchProvider
from .perplexity_sonar import PerplexitySonarProvider

SUPPORTED_ENGINES = ("openai", "gemini", "perplexity", "claude", "mock")


def create_provider(
    engine: str,
    cfg: LoopConfig,
    mock_scenario: str = "baseline",
) -> BaseProvider:
    key = engine.strip().lower()
    if key == "openai":
        return OpenAISearchProvider(timeout_seconds=cfg.timeout_seconds, max_retries=cfg.max_retries)
    if key == "gemini":
        return GeminiSearchProvider(timeout_seconds=cfg.timeout_seconds, max_retries=cfg.max_retries)
    if key == "perplexity":
        return PerplexitySonarProvider(timeout_seconds=cfg.timeout_seconds, max_retries=cfg.max_retries)
    if key == "claude":
        return ClaudeSearchProvider(timeout_seconds=cfg.timeout_seconds, max_retries=cfg.max_retries)
    if key == "mock":
        return MockSearchProvider(
            brand_name=cfg.brand_name,
            brand_domain=cfg.brand_domains[0] if cfg.brand_domains else "example.com",
            competitor_names=[c.name for c in cfg.competitors] or ["Competitor A", "Competitor B"],
            scenario=mock_scenario,
        )
    raise ValueError(f"Unknown engine '{engine}'. Choose from: {', '.join(SUPPORTED_ENGINES)}")


__all__ = ["BaseProvider", "ProviderResponse", "SUPPORTED_ENGINES", "create_provider"]
