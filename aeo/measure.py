"""Step 4 (Measure): 4-8 week Test vs Control readout and 1-page monthly executive report."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .config import ExperimentConfig, LoopConfig
from .diagnose import compute_metrics
from .storage import AEOStore, write_json


def _two_proportion_p_value(k1: int, n1: int, k2: int, n2: int) -> float | None:
    """Two-sided z-test p-value for difference in two proportions (pure stdlib)."""
    if n1 == 0 or n2 == 0:
        return None
    p1 = k1 / n1
    p2 = k2 / n2
    pooled = (k1 + k2) / (n1 + n2)
    se = math.sqrt(max(0.0, pooled * (1.0 - pooled) * (1.0 / n1 + 1.0 / n2)))
    if se == 0.0:
        return 1.0
    z = abs(p1 - p2) / se
    # Two-sided normal p-value via erfc
    return round(math.erfc(z / math.sqrt(2.0)), 4)


def _split_pre_post(rows: list[dict[str, Any]], exp: ExperimentConfig) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if exp.pre_start or exp.post_start:
        pre = [
            r for r in rows
            if (not exp.pre_start or r["recorded_at"][:10] >= exp.pre_start)
            and (not exp.pre_end or r["recorded_at"][:10] <= exp.pre_end)
            and (not exp.post_start or r["recorded_at"][:10] < exp.post_start)
        ]
        post = [
            r for r in rows
            if (not exp.post_start or r["recorded_at"][:10] >= exp.post_start)
            and (not exp.post_end or r["recorded_at"][:10] <= exp.post_end)
        ]
        return pre, post

    # Auto-split distinct run_ids into first half (pre) and second half (post)
    run_ids: list[str] = []
    for r in rows:
        if r["run_id"] not in run_ids:
            run_ids.append(r["run_id"])
    if len(run_ids) < 2:
        return [], rows
    mid = len(run_ids) // 2
    pre_ids = set(run_ids[:mid])
    post_ids = set(run_ids[mid:])
    return [r for r in rows if r["run_id"] in pre_ids], [r for r in rows if r["run_id"] in post_ids]


def evaluate_experiment(rows: list[dict[str, Any]], exp: ExperimentConfig) -> dict[str, Any]:
    pre_rows, post_rows = _split_pre_post(rows, exp)
    t_pre = [r for r in pre_rows if r["cohort"] == exp.treatment_cohort]
    t_post = [r for r in post_rows if r["cohort"] == exp.treatment_cohort]
    c_pre = [r for r in pre_rows if r["cohort"] == exp.control_cohort]
    c_post = [r for r in post_rows if r["cohort"] == exp.control_cohort]

    m_t_pre = compute_metrics(t_pre)
    m_t_post = compute_metrics(t_post)
    m_c_pre = compute_metrics(c_pre)
    m_c_post = compute_metrics(c_post)

    metrics_compare: dict[str, dict[str, Any]] = {}
    for key in ("mention_rate", "share_of_voice", "own_citation_share", "accuracy_rate"):
        t_delta = round(m_t_post[key] - m_t_pre[key], 4)
        c_delta = round(m_c_post[key] - m_c_pre[key], 4)
        did_lift = round(t_delta - c_delta, 4)
        metrics_compare[key] = {
            "treatment_pre": m_t_pre[key],
            "treatment_post": m_t_post[key],
            "treatment_delta": t_delta,
            "control_pre": m_c_pre[key],
            "control_post": m_c_post[key],
            "control_delta": c_delta,
            "did_lift": did_lift,
        }

    # Statistical check on treatment pre vs post mention rate
    p_val_mention = _two_proportion_p_value(
        sum(1 for r in t_pre if r["brand_mentioned"]),
        len(t_pre),
        sum(1 for r in t_post if r["brand_mentioned"]),
        len(t_post),
    )

    return {
        "experiment_name": exp.name,
        "description": exp.description,
        "has_pre_post": bool(pre_rows and post_rows),
        "sample_sizes": {
            "treatment_pre": len(t_pre),
            "treatment_post": len(t_post),
            "control_pre": len(c_pre),
            "control_post": len(c_post),
        },
        "metrics": metrics_compare,
        "treatment_mention_p_value": p_val_mention,
    }


def run_measure(cfg: LoopConfig, store: AEOStore, exp: ExperimentConfig | None = None) -> dict[str, Any]:
    all_rows = store.get_joined_results()
    if not all_rows:
        raise ValueError("No diagnosed answers in database. Run `track` and `diagnose` first.")

    latest_id = store.latest_run_id()
    latest_rows = [r for r in all_rows if r["run_id"] == latest_id]
    latest_overall = compute_metrics(latest_rows)
    telemetry = store.telemetry_summary()

    exp_result = evaluate_experiment(all_rows, exp) if exp else None

    out_dir = cfg.output_dir
    if exp_result:
        write_json(out_dir / "experiment_readout.json", exp_result)
        (out_dir / "experiment_readout.md").write_text(_render_experiment_md(exp_result), encoding="utf-8")

    # One-page monthly executive report
    monthly_md = _render_monthly_report(cfg, latest_id or "", latest_overall, latest_rows, telemetry, exp_result)
    (out_dir / "monthly_report.md").write_text(monthly_md, encoding="utf-8")

    return {
        "latest_run_id": latest_id,
        "latest_overall": latest_overall,
        "telemetry": telemetry,
        "experiment": exp_result,
    }


def _pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def _pp(val: float) -> str:
    return f"{val * 100:+.1f} pp"


def _render_experiment_md(res: dict[str, Any]) -> str:
    lines = [
        f"# Experiment Readout — {res['experiment_name']}",
        "",
        res["description"] or "",
        "",
    ]
    if not res["has_pre_post"]:
        lines.append(
            "> Only one run exists in the database so far. Run at least two dated snapshots "
            "(pre and post rollout) to compute difference-in-differences lift."
        )
        return "\n".join(lines) + "\n"

    ss = res["sample_sizes"]
    lines.extend(
        [
            f"- **Sample sizes (runs):** Treatment pre={ss['treatment_pre']}, post={ss['treatment_post']} | Control pre={ss['control_pre']}, post={ss['control_post']}",
            f"- **Treatment pre→post Mention Rate p-value:** `{res['treatment_mention_p_value']}`",
            "",
            "| Metric | Treat Pre | Treat Post | Treat Δ | Ctrl Pre | Ctrl Post | Ctrl Δ | Net DiD Lift |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for k, v in res["metrics"].items():
        lines.append(
            f"| {k} | {_pct(v['treatment_pre'])} | {_pct(v['treatment_post'])} | {_pp(v['treatment_delta'])} | "
            f"{_pct(v['control_pre'])} | {_pct(v['control_post'])} | {_pp(v['control_delta'])} | **{_pp(v['did_lift'])}** |"
        )
    return "\n".join(lines) + "\n"


def _render_monthly_report(
    cfg: LoopConfig,
    run_id: str,
    overall: dict[str, Any],
    latest_rows: list[dict[str, Any]],
    telemetry: dict[str, Any],
    exp_result: dict[str, Any] | None,
) -> str:
    dom_counts = Counter(d["domain"] for r in latest_rows for d in r["cited_domains"]).most_common(10)
    gsc = telemetry["gsc_genai"]
    ga4 = telemetry["ga4_ai_referrals"]
    bots = telemetry["bot_hits"]

    lines = [
        f"# Monthly AEO Executive Report — {cfg.brand_name}",
        "",
        f"**Quarter:** {cfg.quarter_label} | **Latest Run:** `{run_id}`",
        "",
        "## 1. Headline Visibility & Accuracy",
        "",
        "| Mention Rate | Share of Voice | Own-Citation Share | Accuracy Rate | Net Sentiment |",
        "| ---: | ---: | ---: | ---: | ---: |",
        f"| {_pct(overall['mention_rate'])} | {_pct(overall['share_of_voice'])} | {_pct(overall['own_citation_share'])} | {_pct(overall['accuracy_rate'])} | {overall['net_sentiment']:+.2f} |",
        "",
        "## 2. First-Party Search, Traffic & Bot Telemetry",
        "",
        f"- **GSC Generative AI (AI Overviews + AI Mode):** {gsc['impressions']:,} impressions · {gsc['clicks']:,} clicks across {gsc['urls']} URLs",
        f"- **GA4 AI Assistants Channel:** {ga4['sessions']:,} sessions · {ga4['conversions']:,} conversions · {ga4['revenue']:,.2f} revenue",
        "- **Server Log AI Bot Hits:** " + (", ".join(f"{b['bot_name']}={b['hits']:,}" for b in bots) if bots else "No server logs ingested yet"),
        "",
        "## 3. Top 10 Cited Domains",
        "",
        ", ".join(f"`{d}` ({c})" for d, c in dom_counts) if dom_counts else "None logged.",
        "",
        "## 4. Experiment Status",
        "",
    ]
    if exp_result and exp_result["has_pre_post"]:
        lift = exp_result["metrics"]["mention_rate"]["did_lift"]
        acc_lift = exp_result["metrics"]["accuracy_rate"]["did_lift"]
        lines.append(
            f"- **{exp_result['experiment_name']}:** Net DiD Mention Lift **{_pp(lift)}**, "
            f"Accuracy Lift **{_pp(acc_lift)}** (p={exp_result['treatment_mention_p_value']})."
        )
    else:
        lines.append("- Baseline established; collect post-rollout runs over 4–8 weeks for DiD readout.")

    lines.extend(
        [
            "",
            "## 5. Next Month Priorities",
            "",
            "- Review `priorities.csv` (P0 wrong-fact overrides first) and execute briefs in `outputs/briefs/`.",
            "- Hand `offsite_targets.csv` to Brand Marketing and track domain citation shifts weekly.",
        ]
    )
    return "\n".join(lines) + "\n"
