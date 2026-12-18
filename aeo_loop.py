#!/usr/bin/env python3
"""
aeo_loop.py — Generalized AEO Operating Loop CLI (Track -> Diagnose -> Fix -> Measure).

Zero hardcoded brand logic. Configure any brand via YAML + CSV and run across
OpenAI, Gemini, Perplexity, Claude, or offline mock mode.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aeo.agentic_audit import parse_lighthouse_report, run_lighthouse_agentic, write_agentic_outputs
from aeo.bq_export import export_to_bigquery
from aeo.config import load_config, load_env_file, load_experiment, load_facts, load_prompts
from aeo.diagnose import run_diagnose
from aeo.fix_planner import run_fix_planner
from aeo.ingest import ingest_ga4_ai_csv, ingest_gsc_genai_csv, ingest_server_logs
from aeo.measure import run_measure
from aeo.providers import SUPPORTED_ENGINES, create_provider
from aeo.storage import AEOStore, write_csv, write_json


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.dir).resolve()
    target.mkdir(parents=True, exist_ok=True)
    brand = args.brand
    domain = args.domain.lower().lstrip("www.")

    (target / "config.yaml").write_text(
        f"""brand:
  name: "{brand}"
  aliases:
    - "{brand}"
    - "{domain}"
  domains:
    - "{domain}"
  default_market: "{args.market}"
  default_language: "{args.language}"

competitors:
  - name: "Competitor A"
    domains: ["competitor-a.example"]
  - name: "Competitor B"
    domains: ["competitor-b.example"]

domain_categories:
  forum: ["reddit.com"]
  video: ["youtube.com", "youtu.be"]
  review_media: ["trustpilot.com"]

tracking:
  runs_per_prompt: 3
  delay_seconds: 0.4
  timeout_seconds: 60
  max_retries: 3
  quarter_label: "2026-Q4"

paths:
  prompts_csv: "prompts.csv"
  facts_yaml: "facts.yaml"
  experiment_yaml: "experiment.yaml"
  db_path: "./data/aeo.db"
  output_dir: "./outputs"
""",
        encoding="utf-8",
    )

    (target / "prompts.csv").write_text(
        f"""prompt_id,prompt,market,language,intent,funnel_stage,branded,cohort,demand,business_value,effort,target_page_type
P001,What is the best place to compare options in this category?,{args.market},{args.language},comparison,comparison,false,treatment,9,9,3,comparison_page
P002,Is {brand} free and trustworthy?,{args.market},{args.language},brand_trust,brand,true,treatment,6,9,1,fact_page
P003,How does {brand} work and how often is data updated?,{args.market},{args.language},brand_process,brand,true,control,5,8,1,fact_page
""",
        encoding="utf-8",
    )

    (target / "facts.yaml").write_text(
        f"""facts:
  - id: "pricing_model"
    topic: "Pricing and fees"
    canonical_statement: "{brand} is free to use with no hidden fees."
    canonical_url: "https://{domain}/"
    required_any: ["free"]
    forbidden_patterns:
      - "\\\\b(monthly subscription fee|paid membership required)\\\\b"
    applies_to_intents: ["brand_trust", "brand_process"]
""",
        encoding="utf-8",
    )

    (target / "experiment.yaml").write_text(
        """experiment:
  name: "Q4 AEO Experiment"
  description: "Treatment pages upgraded vs matched control group over 4-8 weeks."
  treatment_cohort: "treatment"
  control_cohort: "control"
  pre_start: ""
  pre_end: ""
  post_start: ""
  post_end: ""
""",
        encoding="utf-8",
    )

    print(f"Initialized AEO config in: {target}")
    print(f"Next: edit {target / 'prompts.csv'} and run:")
    print(f"  python aeo_loop.py run-all --config {target / 'config.yaml'} --engines mock")
    return 0


def cmd_track(args: argparse.Namespace) -> int:
    load_env_file()
    cfg = load_config(args.config)
    prompts = load_prompts(cfg.prompts_csv, cfg.default_market, cfg.default_language)
    if args.limit and args.limit > 0:
        prompts = prompts[: args.limit]

    engines = [e.strip().lower() for e in args.engines.split(",") if e.strip()]
    runs_per_prompt = args.runs if args.runs is not None else cfg.runs_per_prompt
    providers = [create_provider(e, cfg, mock_scenario=args.mock_scenario) for e in engines]

    started_at = args.timestamp or _now_iso()
    run_id = args.run_id or f"run_{started_at.replace(':', '').replace('-', '')}"

    raw_records: list[dict[str, Any]] = []
    with AEOStore(cfg.db_path) as store:
        store.create_run(
            run_id=run_id,
            brand=cfg.brand_name,
            quarter=cfg.quarter_label,
            started_at=started_at,
            engines=engines,
            prompt_count=len(prompts),
            runs_per_prompt=runs_per_prompt,
            notes=args.notes or "",
        )
        total_calls = len(prompts) * len(providers) * runs_per_prompt
        completed = 0
        for p in prompts:
            for prov in providers:
                for rep in range(runs_per_prompt):
                    resp = prov.query(p.prompt, market=p.market, language=p.language, repeat_index=rep)
                    rec = {
                        "run_id": run_id,
                        "recorded_at": args.timestamp or _now_iso(),
                        "prompt_id": p.prompt_id,
                        "prompt": p.prompt,
                        "market": p.market,
                        "language": p.language,
                        "intent": p.intent,
                        "funnel_stage": p.funnel_stage,
                        "branded": p.branded,
                        "cohort": p.cohort,
                        "engine": resp.engine,
                        "model": resp.model,
                        "repeat_index": rep,
                        "answer_text": resp.answer_text,
                        "cited_urls": resp.cited_urls,
                        "latency_ms": resp.latency_ms,
                        "error": resp.error,
                    }
                    store.insert_answer(rec)
                    raw_records.append(rec)
                    completed += 1
                    if prov.name != "mock" and cfg.delay_seconds > 0:
                        time.sleep(cfg.delay_seconds)

    write_json(cfg.output_dir / "raw_runs.json", raw_records)
    csv_rows = [
        {**{k: v for k, v in r.items() if k != "cited_urls"}, "cited_urls": " | ".join(r["cited_urls"])}
        for r in raw_records
    ]
    write_csv(cfg.output_dir / "raw_runs.csv", csv_rows)
    print(f"[track] Completed {completed}/{total_calls} runs -> run_id={run_id} (DB: {cfg.db_path})")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    with AEOStore(cfg.db_path) as store:
        if args.gsc_csv:
            n = ingest_gsc_genai_csv(store, Path(args.gsc_csv))
            print(f"[ingest] Loaded {n} GSC Generative AI rows")
        if args.ga4_csv:
            n = ingest_ga4_ai_csv(store, Path(args.ga4_csv))
            print(f"[ingest] Loaded {n} GA4 AI-assistant referral rows")
        if args.access_log:
            n = ingest_server_logs(store, Path(args.access_log))
            print(f"[ingest] Loaded {n} aggregated server-log bot rows")
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    facts = load_facts(cfg.facts_yaml)
    with AEOStore(cfg.db_path) as store:
        res = run_diagnose(cfg, store, facts, run_id=args.run_id)
    ov = res["overall"]
    print(
        f"[diagnose] run_id={res['run_id']} | Mention={ov['mention_rate']*100:.1f}% "
        f"| SoV={ov['share_of_voice']*100:.1f}% | OwnCite={ov['own_citation_share']*100:.1f}% "
        f"| Accuracy={ov['accuracy_rate']*100:.1f}% "
        f"| Gaps(W/M/Wk/U)={ov['wrong_count']}/{ov['missing_count']}/{ov['weak_count']}/{ov['uncited_count']}"
    )
    print(f"[diagnose] Reports written to {cfg.output_dir}")
    return 0


def cmd_plan_fixes(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    prompts = load_prompts(cfg.prompts_csv, cfg.default_market, cfg.default_language)
    facts = load_facts(cfg.facts_yaml)
    with AEOStore(cfg.db_path) as store:
        res = run_fix_planner(cfg, store, prompts, facts, run_id=args.run_id)
    print(
        f"[plan-fixes] Scored {len(res['priorities'])} intents | "
        f"Generated {res['briefs_generated']} content briefs | "
        f"{res['offsite_targets']} offsite target domains"
    )
    return 0


def cmd_audit_agentic(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.from_json:
        report = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        parsed = [parse_lighthouse_report(report)]
        write_agentic_outputs(parsed, cfg.output_dir)
        print(f"[audit-agentic] Parsed report: pass_ratio={parsed[0]['pass_ratio']} -> {cfg.output_dir / 'agentic_audit.md'}")
        return 0
    urls = [u.strip() for u in (args.urls or "").split(",") if u.strip()]
    if not urls:
        raise ValueError("Provide --urls https://... or --from-json path/to/lighthouse.json")
    results = run_lighthouse_agentic(urls, cfg.output_dir)
    for r in results:
        print(f"[audit-agentic] {r['url']} -> pass_ratio={r['pass_ratio']}")
    return 0


def cmd_measure(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    exp_path = Path(args.experiment) if args.experiment else cfg.experiment_yaml
    exp = load_experiment(exp_path)
    with AEOStore(cfg.db_path) as store:
        res = run_measure(cfg, store, exp=exp)
    print(f"[measure] Monthly report written to {cfg.output_dir / 'monthly_report.md'}")
    if res["experiment"] and res["experiment"]["has_pre_post"]:
        lift = res["experiment"]["metrics"]["mention_rate"]["did_lift"] * 100
        print(f"[measure] Experiment DiD Mention Lift: {lift:+.1f} pp (see experiment_readout.md)")
    return 0


def cmd_export_bq(args: argparse.Namespace) -> int:
    load_env_file()
    cfg = load_config(args.config)
    with AEOStore(cfg.db_path) as store:
        res = export_to_bigquery(store, project_id=args.project, dataset_id=args.dataset, run_id=args.run_id)
    print(f"[export-bq] Loaded {res['rows_loaded']} rows into {res['table']}")
    return 0


def cmd_run_all(args: argparse.Namespace) -> int:
    cmd_track(args)
    cmd_diagnose(args)
    cmd_plan_fixes(args)
    cmd_measure(args)
    if args.bq_project and args.bq_dataset:
        bq_args = argparse.Namespace(
            config=args.config,
            project=args.bq_project,
            dataset=args.bq_dataset,
            run_id=args.run_id,
        )
        cmd_export_bq(bq_args)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aeo_loop.py",
        description="Generalized AEO Operating Loop CLI (Track -> Diagnose -> Fix -> Measure).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", help="Scaffold config.yaml, prompts.csv, facts.yaml, and experiment.yaml")
    p_init.add_argument("--dir", required=True, help="Target directory for brand configuration")
    p_init.add_argument("--brand", required=True, help="Brand display name")
    p_init.add_argument("--domain", required=True, help="Canonical brand domain (e.g. example.com)")
    p_init.add_argument("--market", default="GLOBAL", help="Default market code (e.g. EU, US, DE)")
    p_init.add_argument("--language", default="en", help="Default language code (e.g. en, de, fr)")
    p_init.set_defaults(func=cmd_init)

    # track
    p_track = sub.add_parser("track", help="Step 1: Run prompt set across AI search engines")
    p_track.add_argument("--config", required=True, help="Path to config.yaml")
    p_track.add_argument("--engines", default="mock", help=f"Comma-separated engines ({', '.join(SUPPORTED_ENGINES)})")
    p_track.add_argument("--runs", type=int, default=None, help="Repeats per prompt (default from config)")
    p_track.add_argument("--limit", type=int, default=0, help="Optional max prompts to run (0 = all)")
    p_track.add_argument("--run-id", default=None, help="Optional explicit run ID")
    p_track.add_argument("--timestamp", default=None, help="Optional ISO UTC timestamp override")
    p_track.add_argument("--mock-scenario", default="baseline", choices=["baseline", "improved"], help="Mock engine mode")
    p_track.add_argument("--notes", default="", help="Optional run notes")
    p_track.set_defaults(func=cmd_track)

    # ingest
    p_ing = sub.add_parser("ingest", help="Step 1b: Ingest GSC Gen-AI CSV, GA4 AI CSV, or server access logs")
    p_ing.add_argument("--config", required=True, help="Path to config.yaml")
    p_ing.add_argument("--gsc-csv", help="Path to Search Console Generative AI CSV export")
    p_ing.add_argument("--ga4-csv", help="Path to GA4 referral/traffic CSV export")
    p_ing.add_argument("--access-log", help="Path to Apache/Nginx combined access log")
    p_ing.set_defaults(func=cmd_ingest)

    # diagnose
    p_diag = sub.add_parser("diagnose", help="Step 2: Label answers, compute 6 KPIs, classify 4 gaps")
    p_diag.add_argument("--config", required=True, help="Path to config.yaml")
    p_diag.add_argument("--run-id", default=None, help="Run ID to diagnose (defaults to latest)")
    p_diag.set_defaults(func=cmd_diagnose)

    # plan-fixes
    p_fix = sub.add_parser("plan-fixes", help="Step 3: Score priorities and generate briefs, tickets & offsite list")
    p_fix.add_argument("--config", required=True, help="Path to config.yaml")
    p_fix.add_argument("--run-id", default=None, help="Run ID to plan from (defaults to latest)")
    p_fix.set_defaults(func=cmd_plan_fixes)

    # audit-agentic
    p_ag = sub.add_parser("audit-agentic", help="Step 3b: Run/parse Lighthouse Agentic Browsing audits")
    p_ag.add_argument("--config", required=True, help="Path to config.yaml")
    p_ag.add_argument("--urls", help="Comma-separated URLs to audit via `npx lighthouse`")
    p_ag.add_argument("--from-json", help="Parse an existing Lighthouse JSON report offline")
    p_ag.set_defaults(func=cmd_audit_agentic)

    # measure
    p_meas = sub.add_parser("measure", help="Step 4: Compute Test vs Control DiD lift and monthly report")
    p_meas.add_argument("--config", required=True, help="Path to config.yaml")
    p_meas.add_argument("--experiment", default=None, help="Optional override path to experiment.yaml")
    p_meas.set_defaults(func=cmd_measure)

    # export-bq
    p_bq = sub.add_parser("export-bq", help="Export diagnosed answers to Google BigQuery")
    p_bq.add_argument("--config", required=True, help="Path to config.yaml")
    p_bq.add_argument("--project", required=True, help="GCP Project ID")
    p_bq.add_argument("--dataset", required=True, help="BigQuery Dataset ID")
    p_bq.add_argument("--run-id", default=None, help="Run ID to export (defaults to latest)")
    p_bq.set_defaults(func=cmd_export_bq)

    # run-all
    p_all = sub.add_parser("run-all", help="Execute full Track -> Diagnose -> Plan-Fixes -> Measure pipeline")
    p_all.add_argument("--config", required=True, help="Path to config.yaml")
    p_all.add_argument("--engines", default="mock", help=f"Comma-separated engines ({', '.join(SUPPORTED_ENGINES)})")
    p_all.add_argument("--runs", type=int, default=None, help="Repeats per prompt")
    p_all.add_argument("--limit", type=int, default=0, help="Optional max prompts (0 = all)")
    p_all.add_argument("--run-id", default=None, help="Optional run ID")
    p_all.add_argument("--timestamp", default=None, help="Optional ISO UTC timestamp override")
    p_all.add_argument("--mock-scenario", default="baseline", choices=["baseline", "improved"], help="Mock mode")
    p_all.add_argument("--notes", default="", help="Optional run notes")
    p_all.add_argument("--experiment", default=None, help="Optional override path to experiment.yaml")
    p_all.add_argument("--bq-project", default=None, help="Optional GCP project for BigQuery export")
    p_all.add_argument("--bq-dataset", default=None, help="Optional BigQuery dataset")
    p_all.set_defaults(func=cmd_run_all)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
