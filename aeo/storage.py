"""SQLite trend database plus CSV/JSON export helpers."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    brand TEXT NOT NULL,
    quarter TEXT NOT NULL,
    started_at TEXT NOT NULL,
    engines TEXT NOT NULL,
    prompt_count INTEGER NOT NULL,
    runs_per_prompt INTEGER NOT NULL,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    prompt_id TEXT NOT NULL,
    prompt TEXT NOT NULL,
    market TEXT NOT NULL,
    language TEXT NOT NULL,
    intent TEXT NOT NULL,
    funnel_stage TEXT NOT NULL,
    branded INTEGER NOT NULL,
    cohort TEXT NOT NULL,
    engine TEXT NOT NULL,
    model TEXT NOT NULL,
    repeat_index INTEGER NOT NULL,
    answer_text TEXT NOT NULL,
    cited_urls_json TEXT NOT NULL,
    latency_ms INTEGER DEFAULT 0,
    error TEXT DEFAULT '',
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS labels (
    answer_id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    brand_mentioned INTEGER NOT NULL,
    mention_position INTEGER,
    recommendation_type TEXT NOT NULL,
    competitors_json TEXT NOT NULL,
    own_cited INTEGER NOT NULL,
    cited_domains_json TEXT NOT NULL,
    fact_status TEXT NOT NULL,
    fact_issues_json TEXT NOT NULL,
    sentiment TEXT NOT NULL,
    sentiment_reason TEXT DEFAULT '',
    gap_type TEXT NOT NULL,
    FOREIGN KEY (answer_id) REFERENCES answers(id)
);

CREATE TABLE IF NOT EXISTS gsc_genai (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ingested_at TEXT NOT NULL,
    date TEXT,
    url TEXT NOT NULL,
    country TEXT DEFAULT '',
    device TEXT DEFAULT '',
    impressions INTEGER DEFAULT 0,
    clicks INTEGER DEFAULT 0,
    ctr REAL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS ga4_ai_referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ingested_at TEXT NOT NULL,
    date TEXT,
    source TEXT NOT NULL,
    landing_page TEXT DEFAULT '',
    sessions INTEGER DEFAULT 0,
    conversions INTEGER DEFAULT 0,
    revenue REAL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS bot_log_hits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ingested_at TEXT NOT NULL,
    bot_name TEXT NOT NULL,
    path_group TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    hits INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_answers_run ON answers(run_id);
CREATE INDEX IF NOT EXISTS idx_answers_prompt ON answers(prompt_id);
CREATE INDEX IF NOT EXISTS idx_labels_run ON labels(run_id);
"""


class AEOStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "AEOStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def create_run(
        self,
        run_id: str,
        brand: str,
        quarter: str,
        started_at: str,
        engines: list[str],
        prompt_count: int,
        runs_per_prompt: int,
        notes: str = "",
    ) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO runs
            (run_id, brand, quarter, started_at, engines, prompt_count, runs_per_prompt, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, brand, quarter, started_at, ",".join(engines), prompt_count, runs_per_prompt, notes),
        )
        self.conn.commit()

    def insert_answer(self, record: dict[str, Any]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO answers (
                run_id, recorded_at, prompt_id, prompt, market, language,
                intent, funnel_stage, branded, cohort, engine, model,
                repeat_index, answer_text, cited_urls_json, latency_ms, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["run_id"],
                record["recorded_at"],
                record["prompt_id"],
                record["prompt"],
                record["market"],
                record["language"],
                record["intent"],
                record["funnel_stage"],
                1 if record["branded"] else 0,
                record["cohort"],
                record["engine"],
                record["model"],
                record["repeat_index"],
                record["answer_text"],
                json.dumps(record.get("cited_urls", []), ensure_ascii=False),
                int(record.get("latency_ms", 0)),
                record.get("error", ""),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def upsert_label(self, label: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO labels (
                answer_id, run_id, brand_mentioned, mention_position,
                recommendation_type, competitors_json, own_cited,
                cited_domains_json, fact_status, fact_issues_json,
                sentiment, sentiment_reason, gap_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                label["answer_id"],
                label["run_id"],
                1 if label["brand_mentioned"] else 0,
                label["mention_position"],
                label["recommendation_type"],
                json.dumps(label["competitors"], ensure_ascii=False),
                1 if label["own_cited"] else 0,
                json.dumps(label["cited_domains"], ensure_ascii=False),
                label["fact_status"],
                json.dumps(label["fact_issues"], ensure_ascii=False),
                label["sentiment"],
                label.get("sentiment_reason", ""),
                label["gap_type"],
            ),
        )
        self.conn.commit()

    def list_runs(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM runs ORDER BY started_at ASC").fetchall()
        return [dict(r) for r in rows]

    def latest_run_id(self) -> str | None:
        row = self.conn.execute("SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()
        return row["run_id"] if row else None

    def get_answers(self, run_id: str | None = None) -> list[dict[str, Any]]:
        if run_id:
            rows = self.conn.execute("SELECT * FROM answers WHERE run_id = ? ORDER BY id ASC", (run_id,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM answers ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["branded"] = bool(d["branded"])
            d["cited_urls"] = json.loads(d["cited_urls_json"])
            out.append(d)
        return out

    def get_joined_results(self, run_id: str | None = None) -> list[dict[str, Any]]:
        sql = """
            SELECT a.*, l.brand_mentioned, l.mention_position, l.recommendation_type,
                   l.competitors_json, l.own_cited, l.cited_domains_json,
                   l.fact_status, l.fact_issues_json, l.sentiment,
                   l.sentiment_reason, l.gap_type
            FROM answers a
            JOIN labels l ON a.id = l.answer_id
        """
        params: tuple[Any, ...] = ()
        if run_id:
            sql += " WHERE a.run_id = ?"
            params = (run_id,)
        sql += " ORDER BY a.recorded_at ASC, a.id ASC"
        rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["branded"] = bool(d["branded"])
            d["brand_mentioned"] = bool(d["brand_mentioned"])
            d["own_cited"] = bool(d["own_cited"])
            d["cited_urls"] = json.loads(d["cited_urls_json"])
            d["competitors"] = json.loads(d["competitors_json"])
            d["cited_domains"] = json.loads(d["cited_domains_json"])
            d["fact_issues"] = json.loads(d["fact_issues_json"])
            out.append(d)
        return out

    def insert_gsc_rows(self, rows: Iterable[dict[str, Any]]) -> int:
        data = [
            (
                r["ingested_at"], r.get("date", ""), r["url"], r.get("country", ""),
                r.get("device", ""), int(r.get("impressions", 0)),
                int(r.get("clicks", 0)), float(r.get("ctr", 0.0)),
            )
            for r in rows
        ]
        self.conn.executemany(
            """
            INSERT INTO gsc_genai (ingested_at, date, url, country, device, impressions, clicks, ctr)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            data,
        )
        self.conn.commit()
        return len(data)

    def insert_ga4_rows(self, rows: Iterable[dict[str, Any]]) -> int:
        data = [
            (
                r["ingested_at"], r.get("date", ""), r["source"], r.get("landing_page", ""),
                int(r.get("sessions", 0)), int(r.get("conversions", 0)), float(r.get("revenue", 0.0)),
            )
            for r in rows
        ]
        self.conn.executemany(
            """
            INSERT INTO ga4_ai_referrals (ingested_at, date, source, landing_page, sessions, conversions, revenue)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            data,
        )
        self.conn.commit()
        return len(data)

    def insert_bot_hits(self, rows: Iterable[dict[str, Any]]) -> int:
        data = [
            (r["ingested_at"], r["bot_name"], r["path_group"], int(r["status_code"]), int(r["hits"]))
            for r in rows
        ]
        self.conn.executemany(
            """
            INSERT INTO bot_log_hits (ingested_at, bot_name, path_group, status_code, hits)
            VALUES (?, ?, ?, ?, ?)
            """,
            data,
        )
        self.conn.commit()
        return len(data)

    def telemetry_summary(self) -> dict[str, Any]:
        gsc = dict(
            self.conn.execute(
                "SELECT COALESCE(SUM(impressions),0) AS impressions, COALESCE(SUM(clicks),0) AS clicks, COUNT(DISTINCT url) AS urls FROM gsc_genai"
            ).fetchone()
        )
        ga4 = dict(
            self.conn.execute(
                "SELECT COALESCE(SUM(sessions),0) AS sessions, COALESCE(SUM(conversions),0) AS conversions, COALESCE(SUM(revenue),0.0) AS revenue FROM ga4_ai_referrals"
            ).fetchone()
        )
        bots = [
            dict(r)
            for r in self.conn.execute(
                "SELECT bot_name, SUM(hits) AS hits FROM bot_log_hits GROUP BY bot_name ORDER BY hits DESC"
            ).fetchall()
        ]
        return {"gsc_genai": gsc, "ga4_ai_referrals": ga4, "bot_hits": bots}


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        if fieldnames:
            with path.open("w", encoding="utf-8", newline="") as fh:
                csv.DictWriter(fh, fieldnames=fieldnames).writeheader()
        return
    cols = fieldnames or list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
