"""Step 2 (Diagnose): Answer labelling, 6 AEO KPIs, 4 gap types, and cited-domain ranking."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any
from urllib.parse import urlparse

from .config import BrandFact, LoopConfig
from .storage import AEOStore, write_csv, write_json

POSITIVE_CUES = (
    "recommended",
    "best option",
    "top pick",
    "reliable",
    "trustworthy",
    "widely recommended",
    "solid reference",
    "transparent",
    "stands out",
    "100% free",
)

NEGATIVE_CUES = (
    "complain",
    "complaints",
    "confusing",
    "unclear",
    "unreliable",
    "avoid",
    "scam",
    "hidden fee",
    "outdated",
    "poor review",
    "mixed reviews",
    "frustrating",
    "slow support",
)


def extract_domain(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _domain_matches(domain: str, candidates: list[str]) -> bool:
    for c in candidates:
        if domain == c or domain.endswith("." + c):
            return True
    return False


def classify_domain(domain: str, cfg: LoopConfig) -> str:
    if not domain:
        return "other"
    if _domain_matches(domain, cfg.brand_domains):
        return "own"
    for comp in cfg.competitors:
        if _domain_matches(domain, comp.domains):
            return "competitor"
    for cat, domains in cfg.domain_categories.items():
        if _domain_matches(domain, domains):
            return cat
    return "other"


def _find_first_index(text_lower: str, needles: list[str]) -> int | None:
    hits = []
    for n in needles:
        if not n:
            continue
        m = re.search(rf"(?<!\w){re.escape(n.lower())}(?!\w)", text_lower)
        if m:
            hits.append(m.start())
    return min(hits) if hits else None


def _check_facts(answer_text: str, intent: str, brand_mentioned: bool, facts: list[BrandFact]) -> tuple[str, list[str]]:
    if not brand_mentioned or not facts:
        return "not_applicable", []
    issues: list[str] = []
    for fact in facts:
        if fact.applies_to_intents and intent not in fact.applies_to_intents:
            continue
        for pat in fact.forbidden_patterns:
            if re.search(pat, answer_text, flags=re.I):
                issues.append(f"{fact.fact_id}: matched forbidden/outdated claim ({fact.topic})")
                break
    return ("wrong", issues) if issues else ("accurate", [])


def _classify_sentiment(answer_text: str, brand_mentioned: bool) -> tuple[str, str]:
    if not brand_mentioned:
        return "neutral", ""
    lower = answer_text.lower()
    neg_hits = [w for w in NEGATIVE_CUES if w in lower]
    pos_hits = [w for w in POSITIVE_CUES if w in lower]
    if neg_hits and not pos_hits:
        return "negative", f"Negative cues: {', '.join(neg_hits[:3])}"
    if neg_hits and len(neg_hits) >= len(pos_hits):
        return "negative", f"Mixed/negative cues: {', '.join(neg_hits[:3])}"
    if pos_hits:
        return "positive", f"Positive cues: {', '.join(pos_hits[:3])}"
    return "neutral", ""


def label_answer(answer: dict[str, Any], cfg: LoopConfig, facts: list[BrandFact]) -> dict[str, Any]:
    text = answer.get("answer_text") or ""
    lower = text.lower()
    urls = answer.get("cited_urls") or []

    brand_idx = _find_first_index(lower, cfg.brand_aliases)
    brand_mentioned = brand_idx is not None

    comp_positions: list[tuple[int, str]] = []
    for comp in cfg.competitors:
        c_idx = _find_first_index(lower, [comp.name] + comp.domains)
        if c_idx is not None:
            comp_positions.append((c_idx, comp.name))

    competitors_mentioned = [name for _, name in sorted(comp_positions)]

    mention_position: int | None = None
    if brand_mentioned and brand_idx is not None:
        earlier_competitors = sum(1 for pos, _ in comp_positions if pos < brand_idx)
        mention_position = earlier_competitors + 1

    # Cited domains & own-citation check
    cited_domains: list[dict[str, str]] = []
    own_cited = False
    seen_dom: set[str] = set()
    for u in urls:
        dom = extract_domain(u)
        if not dom:
            continue
        cat = classify_domain(dom, cfg)
        if cat == "own":
            own_cited = True
        if dom not in seen_dom:
            seen_dom.add(dom)
            cited_domains.append({"domain": dom, "category": cat})

    sentiment, sentiment_reason = _classify_sentiment(text, brand_mentioned)
    if not brand_mentioned:
        rec_type = "none"
    elif sentiment == "positive" or (mention_position == 1 and any(w in lower for w in ("recommend", "best", "top"))):
        rec_type = "recommended"
    else:
        rec_type = "listed"

    fact_status, fact_issues = _check_facts(text, answer["intent"], brand_mentioned, facts)

    # Gap classification (priority order: wrong -> missing -> weak -> uncited -> ok)
    if fact_status == "wrong":
        gap_type = "wrong"
    elif not brand_mentioned:
        gap_type = "missing"
    elif sentiment == "negative":
        gap_type = "weak"
    elif not own_cited:
        gap_type = "uncited"
    else:
        gap_type = "ok"

    return {
        "answer_id": answer["id"],
        "run_id": answer["run_id"],
        "brand_mentioned": brand_mentioned,
        "mention_position": mention_position,
        "recommendation_type": rec_type,
        "competitors": competitors_mentioned,
        "own_cited": own_cited,
        "cited_domains": cited_domains,
        "fact_status": fact_status,
        "fact_issues": fact_issues,
        "sentiment": sentiment,
        "sentiment_reason": sentiment_reason,
        "gap_type": gap_type,
    }


def compute_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    if total == 0:
        return {
            "runs": 0,
            "mention_rate": 0.0,
            "share_of_voice": 0.0,
            "own_citation_share": 0.0,
            "accuracy_rate": 1.0,
            "net_sentiment": 0.0,
            "missing_count": 0,
            "wrong_count": 0,
            "weak_count": 0,
            "uncited_count": 0,
            "ok_count": 0,
        }

    brand_mentions = sum(1 for r in rows if r["brand_mentioned"])
    comp_mentions = sum(len(r["competitors"]) for r in rows)
    total_entity_mentions = brand_mentions + comp_mentions

    own_cited_when_mentioned = sum(1 for r in rows if r["brand_mentioned"] and r["own_cited"])
    accurate_when_mentioned = sum(1 for r in rows if r["brand_mentioned"] and r["fact_status"] != "wrong")
    pos = sum(1 for r in rows if r["brand_mentioned"] and r["sentiment"] == "positive")
    neg = sum(1 for r in rows if r["brand_mentioned"] and r["sentiment"] == "negative")

    gap_counts = Counter(r["gap_type"] for r in rows)

    return {
        "runs": total,
        "mention_rate": round(brand_mentions / total, 4),
        "share_of_voice": round(brand_mentions / total_entity_mentions, 4) if total_entity_mentions else 0.0,
        "own_citation_share": round(own_cited_when_mentioned / brand_mentions, 4) if brand_mentions else 0.0,
        "accuracy_rate": round(accurate_when_mentioned / brand_mentions, 4) if brand_mentions else 1.0,
        "net_sentiment": round((pos - neg) / brand_mentions, 4) if brand_mentions else 0.0,
        "missing_count": gap_counts.get("missing", 0),
        "wrong_count": gap_counts.get("wrong", 0),
        "weak_count": gap_counts.get("weak", 0),
        "uncited_count": gap_counts.get("uncited", 0),
        "ok_count": gap_counts.get("ok", 0),
    }


def run_diagnose(cfg: LoopConfig, store: AEOStore, facts: list[BrandFact], run_id: str | None = None) -> dict[str, Any]:
    target_run = run_id or store.latest_run_id()
    if not target_run:
        raise ValueError("No tracking runs found in database. Run `track` first.")

    answers = store.get_answers(target_run)
    for ans in answers:
        lbl = label_answer(ans, cfg, facts)
        store.upsert_label(lbl)

    joined = store.get_joined_results(target_run)
    overall = compute_metrics(joined)

    # Slice by market x intent x funnel_stage
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in joined:
        grouped[(row["market"], row["intent"], row["funnel_stage"])].append(row)

    slice_rows: list[dict[str, Any]] = []
    for (market, intent, stage), group in sorted(grouped.items()):
        m = compute_metrics(group)
        slice_rows.append({"market": market, "intent": intent, "funnel_stage": stage, **m})

    # Prompt-level gap list
    prompt_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in joined:
        prompt_groups[row["prompt_id"]].append(row)

    gap_rows: list[dict[str, Any]] = []
    for pid, group in sorted(prompt_groups.items()):
        sample = group[0]
        m = compute_metrics(group)
        # Dominant non-ok gap
        if m["wrong_count"] > 0:
            primary_gap = "wrong"
        elif m["missing_count"] >= len(group) / 2:
            primary_gap = "missing"
        elif m["weak_count"] > 0:
            primary_gap = "weak"
        elif m["uncited_count"] > 0:
            primary_gap = "uncited"
        else:
            primary_gap = "ok"

        top_doms = Counter(d["domain"] for r in group for d in r["cited_domains"]).most_common(5)
        issues = sorted({iss for r in group for iss in r["fact_issues"]})
        gap_rows.append(
            {
                "prompt_id": pid,
                "market": sample["market"],
                "intent": sample["intent"],
                "funnel_stage": sample["funnel_stage"],
                "branded": sample["branded"],
                "cohort": sample["cohort"],
                "prompt": sample["prompt"],
                "primary_gap": primary_gap,
                "mention_rate": m["mention_rate"],
                "share_of_voice": m["share_of_voice"],
                "own_citation_share": m["own_citation_share"],
                "accuracy_rate": m["accuracy_rate"],
                "net_sentiment": m["net_sentiment"],
                "fact_issues": "; ".join(issues),
                "top_cited_domains": ", ".join(f"{d} ({c})" for d, c in top_doms),
            }
        )

    # Cited domain leaderboard (Top 30)
    dom_counts: Counter[tuple[str, str]] = Counter()
    dom_intents: dict[str, set[str]] = defaultdict(set)
    for r in joined:
        for d in r["cited_domains"]:
            dom_counts[(d["domain"], d["category"])] += 1
            dom_intents[d["domain"]].add(r["intent"])

    cited_rows = [
        {
            "rank": idx,
            "domain": dom,
            "category": cat,
            "citation_count": count,
            "citation_share": round(count / max(1, len(joined)), 4),
            "intents_influenced": ", ".join(sorted(dom_intents[dom])),
        }
        for idx, ((dom, cat), count) in enumerate(dom_counts.most_common(30), 1)
    ]

    # Write artefacts
    out_dir = cfg.output_dir
    write_csv(out_dir / "metrics_summary.csv", slice_rows)
    write_csv(out_dir / "gaps.csv", gap_rows)
    write_csv(out_dir / "cited_domains.csv", cited_rows)
    write_json(
        out_dir / "diagnosis.json",
        {
            "run_id": target_run,
            "brand": cfg.brand_name,
            "overall": overall,
            "slices": slice_rows,
            "gaps": gap_rows,
            "top_cited_domains": cited_rows,
            "telemetry": store.telemetry_summary(),
        },
    )

    # Weekly Markdown summary
    md = _render_weekly_markdown(cfg, target_run, overall, slice_rows, gap_rows, cited_rows)
    (out_dir / "weekly_diagnosis.md").write_text(md, encoding="utf-8")

    return {
        "run_id": target_run,
        "overall": overall,
        "slices": slice_rows,
        "gaps": gap_rows,
        "cited_domains": cited_rows,
    }


def _pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def _render_weekly_markdown(
    cfg: LoopConfig,
    run_id: str,
    overall: dict[str, Any],
    slices: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    cited: list[dict[str, Any]],
) -> str:
    lines = [
        f"# Weekly AEO Diagnosis — {cfg.brand_name}",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Total logged answers:** {overall['runs']}",
        f"- **Mention rate:** {_pct(overall['mention_rate'])} | **Share of voice:** {_pct(overall['share_of_voice'])} | **Own-citation share:** {_pct(overall['own_citation_share'])}",
        f"- **Accuracy rate:** {_pct(overall['accuracy_rate'])} | **Net sentiment:** {overall['net_sentiment']:+.2f}",
        f"- **Gap breakdown (runs):** Wrong={overall['wrong_count']}, Missing={overall['missing_count']}, Weak={overall['weak_count']}, Uncited={overall['uncited_count']}, OK={overall['ok_count']}",
        "",
        "## Metrics by Market × Intent × Funnel Stage",
        "",
        "| Market | Intent | Funnel | Runs | Mention % | SoV % | Own-Cite % | Accuracy % | Gaps (W/M/Wk/U) |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for s in slices:
        lines.append(
            f"| {s['market']} | {s['intent']} | {s['funnel_stage']} | {s['runs']} | "
            f"{_pct(s['mention_rate'])} | {_pct(s['share_of_voice'])} | {_pct(s['own_citation_share'])} | "
            f"{_pct(s['accuracy_rate'])} | {s['wrong_count']}/{s['missing_count']}/{s['weak_count']}/{s['uncited_count']} |"
        )

    lines.extend(["", "## Flagged Prompt Gaps", ""])
    flagged = [g for g in gaps if g["primary_gap"] != "ok"]
    if not flagged:
        lines.append("No gaps detected in this run.")
    else:
        lines.append("| ID | Gap | Intent | Mention % | Prompt | Top Cited Domains |")
        lines.append("| --- | --- | --- | ---: | --- | --- |")
        for g in flagged:
            lines.append(
                f"| {g['prompt_id']} | **{g['primary_gap'].upper()}** | {g['intent']} | "
                f"{_pct(g['mention_rate'])} | {g['prompt']} | {g['top_cited_domains']} |"
            )

    lines.extend(["", "## Top Cited Domains (External & Own)", ""])
    lines.append("| Rank | Domain | Category | Citations | Intents |")
    lines.append("| ---: | --- | --- | ---: | --- |")
    for c in cited[:20]:
        lines.append(
            f"| {c['rank']} | `{c['domain']}` | {c['category']} | {c['citation_count']} | {c['intents_influenced']} |"
        )
    return "\n".join(lines) + "\n"
