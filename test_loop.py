#!/usr/bin/env python3
"""Offline end-to-end test suite for the AEO Operating Loop (no API keys required)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from aeo.agentic_audit import parse_lighthouse_report
from aeo.config import load_config, load_experiment, load_facts, load_prompts
from aeo.diagnose import run_diagnose
from aeo.fix_planner import run_fix_planner
from aeo.ingest import ingest_ga4_ai_csv, ingest_gsc_genai_csv, ingest_server_logs
from aeo.measure import run_measure
from aeo.storage import AEOStore
from aeo_loop import main as cli_main


def run_tests() -> None:
    repo_root = Path(__file__).parent.resolve()
    demo_cfg_src = repo_root / "examples" / "demo_brand" / "config.yaml"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # 1. Test `init` scaffolding
        init_dir = tmp_path / "scaffolded_brand"
        rc = cli_main(["init", "--dir", str(init_dir), "--brand", "AcmeDemo", "--domain", "acme-demo.example"])
        assert rc == 0, "init failed"
        assert (init_dir / "config.yaml").exists()
        assert (init_dir / "prompts.csv").exists()
        assert (init_dir / "facts.yaml").exists()

        # 2. Copy demo config pointing DB & outputs to temp dir
        demo_dir = tmp_path / "demo_run"
        demo_dir.mkdir()
        for fn in ("prompts.csv", "facts.yaml", "experiment.yaml"):
            (demo_dir / fn).write_text((demo_cfg_src.parent / fn).read_text(encoding="utf-8"), encoding="utf-8")
        cfg_text = demo_cfg_src.read_text(encoding="utf-8")
        cfg_text = cfg_text.replace("../../data/demo_brand.db", str(demo_dir / "aeo.db"))
        cfg_text = cfg_text.replace("../../outputs/demo_brand", str(demo_dir / "outputs"))
        cfg_path = demo_dir / "config.yaml"
        cfg_path.write_text(cfg_text, encoding="utf-8")

        # 3. Run baseline (PRE) full loop in mock mode
        rc = cli_main([
            "run-all",
            "--config", str(cfg_path),
            "--engines", "mock",
            "--runs", "3",
            "--run-id", "run_pre_01",
            "--timestamp", "2026-11-01T08:00:00Z",
            "--mock-scenario", "baseline",
        ])
        assert rc == 0, "baseline run-all failed"

        cfg = load_config(cfg_path)
        out = cfg.output_dir
        assert (out / "weekly_diagnosis.md").exists()
        assert (out / "gaps.csv").exists()
        assert (out / "cited_domains.csv").exists()
        assert (out / "priorities.csv").exists()
        assert (out / "offsite_targets.csv").exists()
        assert (out / "engineering_tickets.md").exists()
        assert (out / "monthly_report.md").exists()

        # Verify all 4 gap types were detected in baseline
        diag = json.loads((out / "diagnosis.json").read_text(encoding="utf-8"))
        ov = diag["overall"]
        assert ov["wrong_count"] > 0, f"Expected wrong facts in baseline: {ov}"
        assert ov["missing_count"] > 0, f"Expected missing gaps in baseline: {ov}"
        assert ov["weak_count"] > 0, f"Expected weak/negative gaps in baseline: {ov}"
        assert ov["uncited_count"] > 0, f"Expected uncited gaps in baseline: {ov}"

        # Verify P0 override appears first in priorities.csv
        prio_lines = (out / "priorities.csv").read_text(encoding="utf-8").splitlines()
        assert len(prio_lines) > 2
        assert prio_lines[1].startswith("P0 (Wrong Fact Override)"), f"Expected P0 first, got: {prio_lines[1]}"

        # Verify content briefs were created
        briefs = list((out / "briefs").glob("*.md"))
        assert len(briefs) >= 3, f"Expected multiple content briefs, got {len(briefs)}"

        # 4. Test first-party telemetry ingestion (GSC, GA4, server logs)
        gsc_csv = demo_dir / "gsc.csv"
        gsc_csv.write_text(
            "Top pages,Country,Device,Impressions,Clicks,CTR\n"
            "https://peakgrip.example/compare-bouldering-shoes/,DEU,MOBILE,1420,96,6.76%\n",
            encoding="utf-8",
        )
        ga4_csv = demo_dir / "ga4.csv"
        ga4_csv.write_text(
            "# GA4 export\n"
            "Session source,Landing page,Sessions,Conversions,Total revenue\n"
            "chatgpt.com,/compare-bouldering-shoes/,85,12,1440.50\n"
            "google,/compare-bouldering-shoes/,500,40,4800.00\n",
            encoding="utf-8",
        )
        access_log = demo_dir / "access.log"
        access_log.write_text(
            '66.249.66.1 - - [18/Dec/2026:10:00:01 +0000] "GET /compare-bouldering-shoes/ HTTP/2.0" 200 1234 "-" "Mozilla/5.0 (compatible; Googlebot/2.1)"\n'
            '23.98.142.176 - - [18/Dec/2026:10:01:01 +0000] "GET /how-it-works/ HTTP/2.0" 200 980 "-" "OAI-SearchBot/1.0"\n'
            '23.98.142.177 - - [18/Dec/2026:10:02:01 +0000] "GET /how-it-works/ HTTP/2.0" 200 980 "-" "PerplexityBot/1.0"\n',
            encoding="utf-8",
        )

        with AEOStore(cfg.db_path) as store:
            assert ingest_gsc_genai_csv(store, gsc_csv) == 1
            assert ingest_ga4_ai_csv(store, ga4_csv) == 1  # filters out non-AI google row
            assert ingest_server_logs(store, access_log) == 3
            tel = store.telemetry_summary()
            assert tel["gsc_genai"]["clicks"] == 96
            assert tel["ga4_ai_referrals"]["conversions"] == 12
            assert len(tel["bot_hits"]) == 3

        # 5. Run improved (POST) snapshot & verify Difference-in-Differences experiment lift
        rc = cli_main([
            "run-all",
            "--config", str(cfg_path),
            "--engines", "mock",
            "--runs", "3",
            "--run-id", "run_post_02",
            "--timestamp", "2026-12-15T08:00:00Z",
            "--mock-scenario", "improved",
        ])
        assert rc == 0, "post run-all failed"

        exp_out = json.loads((out / "experiment_readout.json").read_text(encoding="utf-8"))
        assert exp_out["has_pre_post"] is True
        assert exp_out["metrics"]["mention_rate"]["did_lift"] > 0, f"Expected positive DiD lift: {exp_out}"
        assert exp_out["metrics"]["accuracy_rate"]["treatment_post"] == 1.0

        # 6. Test Lighthouse Agentic Browsing JSON parser offline
        sample_lh = {
            "finalDisplayedUrl": "https://peakgrip.example/",
            "categories": {
                "agentic-browsing": {
                    "auditRefs": [
                        {"id": "cumulative-layout-shift"},
                        {"id": "button-name"},
                        {"id": "llms-txt"},
                        {"id": "ard-schema"},
                    ]
                }
            },
            "audits": {
                "cumulative-layout-shift": {"title": "Cumulative Layout Shift", "score": 1.0, "displayValue": "0.00"},
                "button-name": {"title": "Buttons have an accessible name", "score": 0.0, "displayValue": "1 failure"},
                "llms-txt": {"title": "Valid llms.txt", "score": 1.0},
                "ard-schema": {"title": "ARD manifest schema", "score": None, "scoreDisplayMode": "informative"},
            },
        }
        lh_file = demo_dir / "lh_sample.json"
        lh_file.write_text(json.dumps(sample_lh), encoding="utf-8")
        parsed = parse_lighthouse_report(sample_lh)
        assert parsed["pass_ratio"] == "2/3", f"Unexpected pass_ratio: {parsed}"
        assert parsed["informative"] == 1
        assert cli_main(["audit-agentic", "--config", str(cfg_path), "--from-json", str(lh_file)]) == 0
        assert (out / "agentic_audit.md").exists()

        # Verify module-level direct calls still work cleanly
        prompts = load_prompts(cfg.prompts_csv)
        facts = load_facts(cfg.facts_yaml)
        exp = load_experiment(cfg.experiment_yaml)
        with AEOStore(cfg.db_path) as store:
            assert run_diagnose(cfg, store, facts)["overall"]["runs"] == len(prompts) * 3
            assert run_fix_planner(cfg, store, prompts, facts)["priorities"]
            assert run_measure(cfg, store, exp)["latest_overall"]["runs"] == len(prompts) * 3

    print("ALL PASSED")


if __name__ == "__main__":
    run_tests()
