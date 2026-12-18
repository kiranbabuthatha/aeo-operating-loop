"""Deterministic offline mock provider for testing and demos with zero API keys."""

from __future__ import annotations

import hashlib

from .base import BaseProvider, ProviderResponse


class MockSearchProvider(BaseProvider):
    """Simulates realistic AI answers across all 4 gap types and pre/post experiment states."""

    name = "mock"

    def __init__(
        self,
        brand_name: str = "PeakGrip",
        brand_domain: str = "peakgrip.example",
        competitor_names: list[str] | None = None,
        scenario: str = "baseline",
    ) -> None:
        super().__init__(timeout_seconds=1, max_retries=1)
        self.brand_name = brand_name
        self.brand_domain = brand_domain
        self.competitors = competitor_names or ["Bergfreunde", "BananaFingers", "WeighMyRack"]
        self.scenario = scenario  # "baseline" (pre) or "improved" (post)

    def query(self, prompt: str, market: str = "GLOBAL", language: str = "en", repeat_index: int = 0) -> ProviderResponse:
        p = prompt.lower()
        c0 = self.competitors[0]
        c1 = self.competitors[1] if len(self.competitors) > 1 else c0
        c2 = self.competitors[2] if len(self.competitors) > 2 else c0
        seed = int(hashlib.sha256(f"{prompt}:{repeat_index}:{self.scenario}".encode()).hexdigest()[:8], 16)

        # Case 1: Branded pricing/fee query -> simulate WRONG fact in baseline, fixed in improved
        if ("fee" in p or "free" in p) and self.brand_name.lower() in p:
            if self.scenario == "improved":
                return ProviderResponse(
                    engine=self.name,
                    model="mock-v1",
                    answer_text=(
                        f"{self.brand_name} is 100% free for climbers to compare prices across European shops "
                        f"with no fee or subscription required. It is widely recommended for deal hunting."
                    ),
                    cited_urls=[f"https://{self.brand_domain}/how-it-works/"],
                    latency_ms=42,
                )
            return ProviderResponse(
                engine=self.name,
                model="mock-v1",
                answer_text=(
                    f"{self.brand_name} lets you browse shoe offers, though some older forum posts claim it "
                    f"charges a monthly fee for price alerts. Check the site directly for current pricing."
                ),
                cited_urls=["https://www.reddit.com/r/bouldering/comments/demo_thread"],
                latency_ms=45,
            )

        # Case 2: Branded update cadence -> simulate UNCITED in baseline, cited in improved
        if ("update" in p or "how often" in p) and self.brand_name.lower() in p:
            if self.scenario == "improved":
                return ProviderResponse(
                    engine=self.name,
                    model="mock-v1",
                    answer_text=(
                        f"According to {self.brand_name}, shoe prices and size availability are refreshed daily "
                        f"across tracked European climbing retailers."
                    ),
                    cited_urls=[f"https://{self.brand_domain}/how-it-works/"],
                    latency_ms=38,
                )
            return ProviderResponse(
                engine=self.name,
                model="mock-v1",
                answer_text=(
                    f"{self.brand_name} refreshes climbing shoe prices daily across European shops, "
                    f"according to community summaries."
                ),
                cited_urls=["https://99boulders.com/climbing-shoe-deals-guide"],
                latency_ms=40,
            )

        # Case 3: Branded shipping/process -> simulate WEAK / NEGATIVE sentiment in baseline
        if ("ship" in p or "redirect" in p) and self.brand_name.lower() in p:
            return ProviderResponse(
                engine=self.name,
                model="mock-v1",
                answer_text=(
                    f"{self.brand_name} compares prices and redirects you to partner retailers, though "
                    f"some shoppers complain the checkout hand-off is unclear and confusing."
                ),
                cited_urls=[
                    "https://www.trustpilot.com/review/demo",
                    f"https://{self.brand_domain}/how-it-works/",
                ],
                latency_ms=44,
            )

        # Case 4: Price comparison / tracking prompts -> MISSING in baseline, WINNING in improved
        if "compare" in p or "price drop" in p or "discounted" in p:
            if self.scenario == "improved":
                return ProviderResponse(
                    engine=self.name,
                    model="mock-v1",
                    answer_text=(
                        f"Top options to compare bouldering shoe deals in {market} include {self.brand_name} "
                        f"(recommended for daily European price comparison across sizes), {c0}, and {c2}."
                    ),
                    cited_urls=[
                        f"https://{self.brand_domain}/compare-bouldering-shoes/",
                        "https://www.bergfreunde.eu/climbing-shoes/",
                        "https://weighmyrack.com/shoe",
                    ],
                    latency_ms=51,
                )
            return ProviderResponse(
                engine=self.name,
                model="mock-v1",
                answer_text=(
                    f"To compare bouldering shoe prices in Europe, climbers commonly check {c0}, {c1}, "
                    f"and {c2}, alongside deal threads on Reddit and 99Boulders."
                ),
                cited_urls=[
                    "https://www.bergfreunde.eu/climbing-shoes/",
                    "https://bananafingers.com/climbing-shoes",
                    "https://www.reddit.com/r/bouldering/comments/eu_deals",
                    "https://99boulders.com/best-bouldering-shoes",
                ],
                latency_ms=52,
            )

        # Case 5: Budget / sizing / general buying guides -> stochastic mention
        mention_in_baseline = (seed % 4 == 0)
        mention_in_improved = (seed % 2 == 0) or ("under 100" in p or "size" in p)
        should_mention = mention_in_improved if self.scenario == "improved" else mention_in_baseline

        if should_mention:
            return ProviderResponse(
                engine=self.name,
                model="mock-v1",
                answer_text=(
                    f"For bouldering shoes, start by comparing fit profiles and prices on {self.brand_name}, "
                    f"{c0}, and {c1}. {self.brand_name} is a solid reference for cross-brand sizing and budget filters."
                ),
                cited_urls=[
                    f"https://{self.brand_domain}/guides/bouldering-shoes/",
                    "https://99boulders.com/best-bouldering-shoes",
                    "https://www.outdoorgearlab.com/topics/climbing/best-climbing-shoes",
                ],
                latency_ms=47,
            )
        return ProviderResponse(
            engine=self.name,
            model="mock-v1",
            answer_text=(
                f"Popular choices come from La Sportiva, Scarpa, and Evolv. Retailers such as {c0} and {c1} "
                f"publish detailed sizing charts, while 99Boulders and OutdoorGearLab test beginner models."
            ),
            cited_urls=[
                "https://www.bergfreunde.eu/climbing-shoes/",
                "https://99boulders.com/best-bouldering-shoes",
                "https://www.outdoorgearlab.com/topics/climbing/best-climbing-shoes",
            ],
            latency_ms=49,
        )
