"""Step 3 (Fix): Priority scoring, Content Briefs, Engineering Tickets, and Offsite Target List."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .config import BrandFact, LoopConfig, PromptItem
from .storage import AEOStore, write_csv

PAGE_TYPE_GUIDANCE = {
    "fact_page": "Single-source fact page (pricing, process, warranty, returns, update cadence) with exact numbers in the first two sentences.",
    "city_location_page": "Unique city/branch page with local logistics, booking flow, and exact LocalBusiness schema matching Google Business Profile.",
    "special_case_guide": "Focused guide answering one specific edge case or fit/eligibility question with numbered steps and clear conditions.",
    "category_budget_hub": "Category/model/budget hub combining product comparison criteria, current price ranges, and buying advice AI can quote.",
    "comparison_page": "Transparent Brand vs. Alternatives page using a clean HTML <table> with honest trade-offs.",
    "original_data_study": "Original market index, price-drop analysis, or survey with citable primary statistics.",
}


def run_fix_planner(
    cfg: LoopConfig,
    store: AEOStore,
    prompts: list[PromptItem],
    facts: list[BrandFact],
    run_id: str | None = None,
) -> dict[str, Any]:
    target_run = run_id or store.latest_run_id()
    if not target_run:
        raise ValueError("No runs found. Run `track` and `diagnose` first.")

    joined = store.get_joined_results(target_run)
    if not joined:
        raise ValueError("No diagnosed labels found for latest run. Run `diagnose` first.")

    prompt_map = {p.prompt_id: p for p in prompts}

    # Group by intent
    by_intent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in joined:
        by_intent[row["intent"]].append(row)

    priorities: list[dict[str, Any]] = []
    for intent, rows in by_intent.items():
        pids = sorted({r["prompt_id"] for r in rows})
        p_objs = [prompt_map[pid] for pid in pids if pid in prompt_map]

        demand = sum(p.demand for p in p_objs) / max(1, len(p_objs))
        biz_val = sum(p.business_value for p in p_objs) / max(1, len(p_objs))
        effort = sum(p.effort for p in p_objs) / max(1, len(p_objs))
        page_type = Counter(p.target_page_type for p in p_objs).most_common(1)[0][0] if p_objs else "fact_page"

        brand_mentions = sum(1 for r in rows if r["brand_mentioned"])
        comp_mentions = sum(len(r["competitors"]) for r in rows)
        sov = brand_mentions / (brand_mentions + comp_mentions) if (brand_mentions + comp_mentions) else 0.0
        gap_size = round(1.0 - sov, 4)

        gap_counts = Counter(r["gap_type"] for r in rows)
        has_wrong = gap_counts.get("wrong", 0) > 0
        # Extra weight for wrong facts + automatic P0 override
        effective_gap = min(1.5, gap_size + (0.5 if has_wrong else 0.0))
        score = round((demand * biz_val * max(0.05, effective_gap)) / max(0.5, effort), 2)

        if has_wrong:
            tier = "P0 (Wrong Fact Override)"
            dominant_gap = "wrong"
        elif gap_counts.get("missing", 0) > 0:
            tier = "P1" if score >= 15 else "P2"
            dominant_gap = "missing"
        elif gap_counts.get("weak", 0) > 0:
            tier = "P1" if score >= 12 else "P2"
            dominant_gap = "weak"
        elif gap_counts.get("uncited", 0) > 0:
            tier = "P2"
            dominant_gap = "uncited"
        else:
            tier = "Monitor"
            dominant_gap = "ok"

        owners: list[str] = []
        if dominant_gap in ("wrong", "missing", "weak"):
            owners.append("Content")
        if dominant_gap in ("uncited", "wrong"):
            owners.append("Engineering")
        if dominant_gap in ("missing", "weak", "wrong"):
            owners.append("Brand Marketing")
        if not owners:
            owners.append("AEO")

        priorities.append(
            {
                "tier": tier,
                "priority_score": score,
                "intent": intent,
                "dominant_gap": dominant_gap,
                "demand": round(demand, 2),
                "business_value": round(biz_val, 2),
                "gap_size": gap_size,
                "effort": round(effort, 2),
                "target_page_type": page_type,
                "owners": ", ".join(owners),
                "wrong_runs": gap_counts.get("wrong", 0),
                "missing_runs": gap_counts.get("missing", 0),
                "weak_runs": gap_counts.get("weak", 0),
                "uncited_runs": gap_counts.get("uncited", 0),
            }
        )

    # Sort: P0 first, then descending priority_score
    priorities.sort(key=lambda x: (0 if x["tier"].startswith("P0") else 1, -x["priority_score"]))

    out_dir = cfg.output_dir
    write_csv(out_dir / "priorities.csv", priorities)

    # 1. Generate Markdown Content Briefs for every non-Monitor intent
    briefs_dir = out_dir / "briefs"
    briefs_dir.mkdir(parents=True, exist_ok=True)
    brief_paths: list[Path] = []
    for item in priorities:
        if item["dominant_gap"] == "ok":
            continue
        intent = item["intent"]
        rows = by_intent[intent]
        brief_path = briefs_dir / f"{intent}.md"
        brief_path.write_text(_render_content_brief(cfg, item, rows, facts), encoding="utf-8")
        brief_paths.append(brief_path)

    # 2. Generate Engineering Tickets for uncited / technical / wrong-fact sync gaps
    eng_path = out_dir / "engineering_tickets.md"
    eng_path.write_text(_render_engineering_tickets(cfg, priorities, by_intent), encoding="utf-8")

    # 3. Generate Brand Marketing Offsite Target List (external cited domains)
    ext_counts: Counter[tuple[str, str]] = Counter()
    ext_intents: dict[str, set[str]] = defaultdict(set)
    ext_gaps: dict[str, Counter[str]] = defaultdict(Counter)
    for r in joined:
        for d in r["cited_domains"]:
            if d["category"] == "own":
                continue
            ext_counts[(d["domain"], d["category"])] += 1
            ext_intents[d["domain"]].add(r["intent"])
            ext_gaps[d["domain"]][r["gap_type"]] += 1

    offsite_rows = []
    for rank, ((dom, cat), count) in enumerate(ext_counts.most_common(30), 1):
        g_summary = ", ".join(f"{k}:{v}" for k, v in ext_gaps[dom].most_common())
        action = _recommended_offsite_action(cat, ext_gaps[dom])
        offsite_rows.append(
            {
                "rank": rank,
                "domain": dom,
                "category": cat,
                "citations": count,
                "intents": ", ".join(sorted(ext_intents[dom])),
                "gap_context": g_summary,
                "recommended_action": action,
            }
        )
    write_csv(out_dir / "offsite_targets.csv", offsite_rows)

    return {
        "priorities": priorities,
        "briefs_generated": len(brief_paths),
        "offsite_targets": len(offsite_rows),
        "engineering_tickets_path": str(eng_path),
    }


def _recommended_offsite_action(category: str, gap_counts: Counter[str]) -> str:
    if gap_counts.get("wrong", 0) > 0:
        return "Request factual correction with canonical fact-sheet URL"
    if category == "review_media":
        return "Pitch inclusion in comparison/test articles with verified product/data specs"
    if category == "forum":
        return "Publish transparent official answers & address recurring trust questions"
    if category == "video":
        return "Partner on independent review / comparison walkthroughs"
    if category == "competitor":
        return "Benchmark page depth and counter with own comparison / hub page"
    return "Evaluate partnership, directory accuracy, or editorial outreach"


def _render_content_brief(
    cfg: LoopConfig,
    item: dict[str, Any],
    rows: list[dict[str, Any]],
    facts: list[BrandFact],
) -> str:
    intent = item["intent"]
    unique_prompts = sorted({r["prompt"] for r in rows})
    top_urls = Counter(u for r in rows for u in r["cited_urls"]).most_common(8)
    relevant_facts = [f for f in facts if not f.applies_to_intents or intent in f.applies_to_intents]
    sample_answer = next((r["answer_text"] for r in rows if r["gap_type"] == item["dominant_gap"]), rows[0]["answer_text"])
    snippet = sample_answer[:500].replace("\n", " ").strip() + ("..." if len(sample_answer) > 500 else "")

    lines = [
        f"# Content Brief — `{intent}` ({item['tier']})",
        "",
        f"- **Brand:** {cfg.brand_name}",
        f"- **Priority Score:** {item['priority_score']} (`Demand {item['demand']} × Value {item['business_value']} × Gap {item['gap_size']} ÷ Effort {item['effort']}`)",
        f"- **Dominant Gap:** `{item['dominant_gap'].upper()}`",
        f"- **Recommended Page Type:** `{item['target_page_type']}` — {PAGE_TYPE_GUIDANCE.get(item['target_page_type'], '')}",
        "",
        "## 1. Target Question Group & Tracked Prompts",
        "",
    ]
    for p in unique_prompts:
        lines.append(f"- {p}")

    lines.extend(
        [
            "",
            "## 2. Current AI Answer Snapshot & Cited Sources",
            "",
            f"> {snippet}",
            "",
            "**Currently cited URLs:**",
        ]
    )
    if top_urls:
        for u, cnt in top_urls:
            lines.append(f"- ({cnt}×) {u}")
    else:
        lines.append("- None logged")

    lines.extend(["", "## 3. Mandatory Verified Facts (Single Source of Truth)", ""])
    if relevant_facts:
        for f in relevant_facts:
            lines.append(f"- **{f.topic}:** {f.canonical_statement} *(Canonical: {f.canonical_url})*")
    else:
        lines.append("- Pull exact numbers, conditions, and pricing from your central brand fact sheet.")

    lines.extend(
        [
            "",
            "## 4. Writing & Structure Requirements (People-First + Quotable)",
            "",
            "- Put the direct answer in the **first two sentences** under headings matching the user's question.",
            "- State concrete numbers, constraints, and ranges — avoid vague marketing slogans.",
            "- Use native HTML `<table>` markup for comparisons and `<ol>` for step-by-step processes.",
            "- Include visible author/reviewer attribution and a real `<time datetime=\"...\">` last-updated date.",
            "- Retire or consolidate any thin/conflicting pages covering this same intent.",
            "",
            "## 5. Technical, Schema & Internal Linking Checklist",
            "",
            "- Server-side render all core answer copy, prices, and comparison tables.",
            "- Add matching JSON-LD (`Organization`, `Product`/`Offer`, `LocalBusiness`, or `Article`) aligned strictly with visible text.",
            "- Link inbound from homepage/category hubs and outbound to canonical fact pages.",
            "",
            "## 6. Success Metrics (4–8 Week Readout)",
            "",
            "- Lift in Mention Rate and Share of Voice for this intent's prompt group vs. matched control cohort.",
            "- Own-Citation Share growth and 100% factual accuracy rate.",
            "- Search Console Generative AI impressions/clicks + GA4 AI-referral conversions.",
        ]
    )
    return "\n".join(lines) + "\n"


def _render_engineering_tickets(
    cfg: LoopConfig,
    priorities: list[dict[str, Any]],
    by_intent: dict[str, list[dict[str, Any]]],
) -> str:
    lines = [
        f"# Engineering & Technical AEO Tickets — {cfg.brand_name}",
        "",
        "Generated from `uncited`, `wrong`, and crawl/rendering diagnostics.",
        "",
    ]
    tech_items = [p for p in priorities if p["uncited_runs"] > 0 or p["wrong_runs"] > 0]
    if not tech_items:
        lines.append("No technical/uncited gaps flagged in this run.")
        return "\n".join(lines) + "\n"

    for idx, item in enumerate(tech_items, 1):
        intent = item["intent"]
        rows = by_intent[intent]
        issues = sorted({iss for r in rows for iss in r["fact_issues"]})
        lines.extend(
            [
                f"## TICKET-{idx:02d}: `{intent}` ({item['tier']})",
                f"- **Uncited runs:** {item['uncited_runs']} | **Wrong-fact runs:** {item['wrong_runs']}",
                f"- **Target page type:** `{item['target_page_type']}`",
                "- **Checks to verify:**",
                "  1. Confirm server-side HTML renders prices, tables, and key facts without requiring client JS.",
                "  2. Verify `robots.txt` and WAF/CDN allow `Googlebot`, `OAI-SearchBot`, and `PerplexityBot`.",
                "  3. Validate canonical tag, XML sitemap `<lastmod>`, and matching JSON-LD schema.",
                "  4. Run `python aeo_loop.py audit-agentic --urls <target-url>` to check Accessibility Tree & CLS.",
            ]
        )
        if issues:
            lines.append(f"- **Detected fact mismatches to sync from central fact sheet:** {'; '.join(issues)}")
        lines.append("")
    return "\n".join(lines)
