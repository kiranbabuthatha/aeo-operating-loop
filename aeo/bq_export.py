"""Optional Google BigQuery exporter (lazy-imports google-cloud-bigquery)."""

from __future__ import annotations

from typing import Any

from .storage import AEOStore


def export_to_bigquery(
    store: AEOStore,
    project_id: str,
    dataset_id: str,
    run_id: str | None = None,
) -> dict[str, int]:
    """Export diagnosed answers & labels from SQLite into BigQuery."""
    try:
        from google.cloud import bigquery  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError(
            "google-cloud-bigquery is not installed. Run: pip install -r requirements-optional.txt"
        ) from exc

    target_run = run_id or store.latest_run_id()
    if not target_run:
        raise ValueError("No runs available to export.")

    rows = store.get_joined_results(target_run)
    bq_rows: list[dict[str, Any]] = []
    for r in rows:
        bq_rows.append(
            {
                "run_id": r["run_id"],
                "recorded_at": r["recorded_at"],
                "prompt_id": r["prompt_id"],
                "prompt": r["prompt"],
                "market": r["market"],
                "language": r["language"],
                "intent": r["intent"],
                "funnel_stage": r["funnel_stage"],
                "branded": bool(r["branded"]),
                "cohort": r["cohort"],
                "engine": r["engine"],
                "model": r["model"],
                "repeat_index": int(r["repeat_index"]),
                "brand_mentioned": bool(r["brand_mentioned"]),
                "mention_position": r["mention_position"],
                "recommendation_type": r["recommendation_type"],
                "own_cited": bool(r["own_cited"]),
                "fact_status": r["fact_status"],
                "sentiment": r["sentiment"],
                "gap_type": r["gap_type"],
                "cited_urls_json": r["cited_urls_json"],
                "competitors_json": r["competitors_json"],
            }
        )

    client = bigquery.Client(project=project_id)
    table_ref = f"{project_id}.{dataset_id}.aeo_answers_diagnosed"
    job_config = bigquery.LoadJobConfig(
        autodetect=True,
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
    )
    job = client.load_table_from_json(bq_rows, table_ref, job_config=job_config)
    job.result()
    return {"table": table_ref, "rows_loaded": len(bq_rows)}
