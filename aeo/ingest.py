"""First-party telemetry ingestion: GSC Generative AI, GA4 AI referrals, server logs."""

from __future__ import annotations

import csv
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .storage import AEOStore

AI_REFERRER_PATTERNS = (
    "chatgpt.com",
    "chat.openai.com",
    "perplexity.ai",
    "gemini.google.com",
    "copilot.microsoft.com",
    "claude.ai",
)

TRACKED_BOTS = (
    ("OAI-SearchBot", re.compile(r"OAI-SearchBot", re.I)),
    ("ChatGPT-User", re.compile(r"ChatGPT-User", re.I)),
    ("GPTBot", re.compile(r"GPTBot", re.I)),
    ("PerplexityBot", re.compile(r"PerplexityBot", re.I)),
    ("ClaudeBot", re.compile(r"ClaudeBot|Claude-SearchBot", re.I)),
    ("Googlebot", re.compile(r"Googlebot", re.I)),
)

# Standard Apache/Nginx combined access log pattern
COMBINED_LOG_RE = re.compile(
    r'"(?:GET|HEAD|POST)\s+(?P<path>[^\s?]+)[^\s"]*\s+HTTP/[\d.]+"\s+(?P<status>\d{3})\s+\S+\s+"[^"]*"\s+"(?P<ua>[^"]*)"'
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_float(val: str | None) -> float:
    if not val:
        return 0.0
    cleaned = val.strip().replace("%", "").replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _clean_int(val: str | None) -> int:
    return int(round(_clean_float(val)))


def ingest_gsc_genai_csv(store: AEOStore, csv_path: Path) -> int:
    """Ingest a Google Search Console Generative AI performance CSV export."""
    if not csv_path.exists():
        raise FileNotFoundError(f"GSC CSV not found: {csv_path}")

    now = _now_iso()
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            url = norm.get("top pages") or norm.get("page") or norm.get("url") or ""
            if not url:
                continue
            impressions = _clean_int(norm.get("impressions"))
            clicks = _clean_int(norm.get("clicks"))
            ctr = _clean_float(norm.get("ctr"))
            if ctr > 1.0:
                ctr = round(ctr / 100.0, 4)
            rows.append(
                {
                    "ingested_at": now,
                    "date": norm.get("date", ""),
                    "url": url,
                    "country": norm.get("country", ""),
                    "device": norm.get("device", ""),
                    "impressions": impressions,
                    "clicks": clicks,
                    "ctr": ctr,
                }
            )
    return store.insert_gsc_rows(rows)


def ingest_ga4_ai_csv(store: AEOStore, csv_path: Path, filter_ai_only: bool = True) -> int:
    """Ingest a GA4 traffic/referral CSV export and isolate AI assistant sources."""
    if not csv_path.exists():
        raise FileNotFoundError(f"GA4 CSV not found: {csv_path}")

    now = _now_iso()
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        # Skip GA4 comment header lines starting with '#'
        lines = [ln for ln in fh if not ln.lstrip().startswith("#")]
    reader = csv.DictReader(lines)
    for row in reader:
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        source = (
            norm.get("session source")
            or norm.get("source")
            or norm.get("session source / medium")
            or norm.get("page referrer")
            or ""
        )
        if not source:
            continue
        src_lower = source.lower()
        if filter_ai_only and not any(pat in src_lower for pat in AI_REFERRER_PATTERNS):
            continue
        rows.append(
            {
                "ingested_at": now,
                "date": norm.get("date", ""),
                "source": source,
                "landing_page": norm.get("landing page") or norm.get("landing page + query string") or "",
                "sessions": _clean_int(norm.get("sessions")),
                "conversions": _clean_int(norm.get("conversions") or norm.get("key events")),
                "revenue": _clean_float(norm.get("total revenue") or norm.get("revenue")),
            }
        )
    return store.insert_ga4_rows(rows)


def _path_group(path: str) -> str:
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return "/"
    return f"/{parts[0]}/"


def ingest_server_logs(store: AEOStore, log_path: Path) -> int:
    """Parse Apache/Nginx combined access logs for AI search bots and Googlebot."""
    if not log_path.exists():
        raise FileNotFoundError(f"Access log not found: {log_path}")

    counts: Counter[tuple[str, str, int]] = Counter()
    with log_path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            match = COMBINED_LOG_RE.search(line)
            if not match:
                continue
            ua = match.group("ua")
            bot_hit = None
            for bot_name, pattern in TRACKED_BOTS:
                if pattern.search(ua):
                    bot_hit = bot_name
                    break
            if not bot_hit:
                continue
            group = _path_group(match.group("path"))
            status = int(match.group("status"))
            counts[(bot_hit, group, status)] += 1

    now = _now_iso()
    rows = [
        {
            "ingested_at": now,
            "bot_name": bot,
            "path_group": group,
            "status_code": status,
            "hits": hits,
        }
        for (bot, group, status), hits in counts.items()
    ]
    return store.insert_bot_hits(rows)
