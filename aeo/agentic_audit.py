"""Step 3b: Lighthouse Agentic Browsing audit wrapper & JSON report parser."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .storage import write_json

CORE_AGENTIC_AUDITS = (
    "cumulative-layout-shift",
    "button-name",
    "link-name",
    "label",
    "aria-allowed-attr",
    "aria-valid-attr",
    "llms-txt",
    "ard-schema",
    "webmcp",
)


def parse_lighthouse_report(report: dict[str, Any], url: str = "") -> dict[str, Any]:
    """Parse a Lighthouse JSON output (Chrome 150+ / Lighthouse 13.3+ agentic-browsing)."""
    final_url = url or report.get("finalDisplayedUrl") or report.get("requestedUrl") or ""
    categories = report.get("categories") or {}
    audits = report.get("audits") or {}

    cat = categories.get("agentic-browsing") or {}
    audit_refs = cat.get("auditRefs") or []

    passed = 0
    failed = 0
    informative = 0
    not_applicable = 0
    findings: list[dict[str, Any]] = []

    ref_ids = [ref.get("id") for ref in audit_refs if ref.get("id")]
    if not ref_ids:
        # Fallback if a standard Lighthouse JSON without agentic category is supplied
        ref_ids = [aid for aid in CORE_AGENTIC_AUDITS if aid in audits]

    for aid in ref_ids:
        a = audits.get(aid)
        if not a:
            continue
        mode = a.get("scoreDisplayMode", "")
        score = a.get("score")
        if mode == "notApplicable":
            not_applicable += 1
            status = "not_applicable"
        elif mode == "informative" or score is None:
            informative += 1
            status = "informative"
        elif score >= 0.9:
            passed += 1
            status = "pass"
        else:
            failed += 1
            status = "fail"

        findings.append(
            {
                "id": aid,
                "title": a.get("title", aid),
                "status": status,
                "score": score,
                "display_value": a.get("displayValue", ""),
            }
        )

    evaluated = passed + failed
    return {
        "url": final_url,
        "category_present": bool(cat),
        "passed": passed,
        "failed": failed,
        "evaluated": evaluated,
        "pass_ratio": f"{passed}/{evaluated}" if evaluated else "0/0",
        "informative": informative,
        "not_applicable": not_applicable,
        "failures": [f for f in findings if f["status"] == "fail"],
        "findings": findings,
    }


def run_lighthouse_agentic(urls: list[str], output_dir: Path, timeout_seconds: int = 120) -> list[dict[str, Any]]:
    """Invoke `npx lighthouse <url> --only-categories=agentic-browsing` for each URL."""
    npx = shutil.which("npx")
    if not npx:
        raise RuntimeError(
            "Node/npx not found on PATH. Install Node.js (and Chrome 150+) to run live Lighthouse "
            "Agentic Browsing audits, or pass --from-json <report.json> to parse an existing report."
        )

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, url in enumerate(urls):
            out_json = Path(tmpdir) / f"lh_{idx}.json"
            cmd = [
                npx,
                "--yes",
                "lighthouse",
                url,
                "--only-categories=agentic-browsing",
                "--output=json",
                f"--output-path={out_json}",
                "--chrome-flags=--headless=new --no-sandbox",
                "--quiet",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
            if proc.returncode != 0 or not out_json.exists():
                results.append(
                    {
                        "url": url,
                        "category_present": False,
                        "passed": 0,
                        "failed": 0,
                        "evaluated": 0,
                        "pass_ratio": "0/0",
                        "error": (proc.stderr or proc.stdout or "Lighthouse exited with error").strip()[:400],
                        "failures": [],
                        "findings": [],
                    }
                )
                continue
            report = json.loads(out_json.read_text(encoding="utf-8"))
            results.append(parse_lighthouse_report(report, url=url))

    write_agentic_outputs(results, output_dir)
    return results


def write_agentic_outputs(results: list[dict[str, Any]], output_dir: Path) -> None:
    write_json(output_dir / "agentic_audit.json", results)
    lines = [
        "# Lighthouse Agentic Browsing Audit Summary",
        "",
        "| URL | Pass Ratio | Failed Checks | Informative | Top Failures |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    for r in results:
        if r.get("error"):
            lines.append(f"| {r['url']} | ERROR | - | - | {r['error']} |")
            continue
        fail_names = ", ".join(f["id"] for f in r.get("failures", [])[:5]) or "None"
        lines.append(
            f"| {r['url']} | **{r['pass_ratio']}** | {r['failed']} | {r.get('informative', 0)} | {fail_names} |"
        )
    (output_dir / "agentic_audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
