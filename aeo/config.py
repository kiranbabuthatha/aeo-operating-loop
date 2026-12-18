"""Configuration, prompt-set, fact-sheet, and experiment loaders."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class Competitor:
    name: str
    domains: list[str] = field(default_factory=list)


@dataclass
class BrandFact:
    fact_id: str
    topic: str
    canonical_statement: str
    canonical_url: str
    required_any: list[str] = field(default_factory=list)
    forbidden_patterns: list[str] = field(default_factory=list)
    applies_to_intents: list[str] = field(default_factory=list)


@dataclass
class PromptItem:
    prompt_id: str
    prompt: str
    market: str
    language: str
    intent: str
    funnel_stage: str
    branded: bool
    cohort: str = "baseline"
    demand: float = 5.0
    business_value: float = 5.0
    effort: float = 3.0
    target_page_type: str = "fact_page"


@dataclass
class ExperimentConfig:
    name: str
    description: str
    treatment_cohort: str = "treatment"
    control_cohort: str = "control"
    pre_start: str = ""
    pre_end: str = ""
    post_start: str = ""
    post_end: str = ""


@dataclass
class LoopConfig:
    config_dir: Path
    brand_name: str
    brand_aliases: list[str]
    brand_domains: list[str]
    default_market: str
    default_language: str
    competitors: list[Competitor]
    domain_categories: dict[str, list[str]]
    runs_per_prompt: int
    delay_seconds: float
    timeout_seconds: int
    max_retries: int
    quarter_label: str
    prompts_csv: Path
    facts_yaml: Path
    experiment_yaml: Path | None
    db_path: Path
    output_dir: Path

    def resolve_paths(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)


def load_env_file(env_path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from .env without overriding existing env vars."""
    candidates = [env_path] if env_path else [Path.cwd() / ".env"]
    for path in candidates:
        if not path or not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


def _resolve_rel(base_dir: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (base_dir / p).resolve()


def load_config(config_path: str | Path) -> LoopConfig:
    path = Path(config_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    base_dir = path.parent

    brand = raw.get("brand", {})
    tracking = raw.get("tracking", {})
    paths = raw.get("paths", {})

    competitors = [
        Competitor(
            name=c["name"],
            domains=[d.lower().lstrip("www.") for d in c.get("domains", [])],
        )
        for c in raw.get("competitors", [])
    ]

    domain_cats = {
        cat: [d.lower().lstrip("www.") for d in domains]
        for cat, domains in (raw.get("domain_categories") or {}).items()
    }

    exp_raw = paths.get("experiment_yaml")
    exp_path = _resolve_rel(base_dir, exp_raw) if exp_raw else None

    cfg = LoopConfig(
        config_dir=base_dir,
        brand_name=brand["name"],
        brand_aliases=brand.get("aliases") or [brand["name"]],
        brand_domains=[d.lower().lstrip("www.") for d in brand.get("domains", [])],
        default_market=brand.get("default_market", "GLOBAL"),
        default_language=brand.get("default_language", "en"),
        competitors=competitors,
        domain_categories=domain_cats,
        runs_per_prompt=int(tracking.get("runs_per_prompt", 3)),
        delay_seconds=float(tracking.get("delay_seconds", 0.4)),
        timeout_seconds=int(tracking.get("timeout_seconds", 60)),
        max_retries=int(tracking.get("max_retries", 3)),
        quarter_label=str(tracking.get("quarter_label", "Q1")),
        prompts_csv=_resolve_rel(base_dir, paths.get("prompts_csv", "prompts.csv")),
        facts_yaml=_resolve_rel(base_dir, paths.get("facts_yaml", "facts.yaml")),
        experiment_yaml=exp_path,
        db_path=_resolve_rel(base_dir, paths.get("db_path", "./data/aeo.db")),
        output_dir=_resolve_rel(base_dir, paths.get("output_dir", "./outputs")),
    )
    cfg.resolve_paths()
    return cfg


def load_prompts(csv_path: Path, default_market: str = "GLOBAL", default_lang: str = "en") -> list[PromptItem]:
    if not csv_path.exists():
        raise FileNotFoundError(f"Prompts CSV not found: {csv_path}")

    items: list[PromptItem] = []
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for idx, row in enumerate(reader, 1):
            prompt_text = (row.get("prompt") or "").strip()
            if not prompt_text or prompt_text.startswith("#"):
                continue
            branded_raw = (row.get("branded") or "false").strip().lower()
            items.append(
                PromptItem(
                    prompt_id=(row.get("prompt_id") or f"P{idx:03d}").strip(),
                    prompt=prompt_text,
                    market=(row.get("market") or default_market).strip(),
                    language=(row.get("language") or default_lang).strip(),
                    intent=(row.get("intent") or "general").strip(),
                    funnel_stage=(row.get("funnel_stage") or "problem").strip().lower(),
                    branded=branded_raw in {"true", "1", "yes", "y"},
                    cohort=(row.get("cohort") or "baseline").strip(),
                    demand=float(row.get("demand") or 5.0),
                    business_value=float(row.get("business_value") or 5.0),
                    effort=max(0.5, float(row.get("effort") or 3.0)),
                    target_page_type=(row.get("target_page_type") or "fact_page").strip(),
                )
            )
    return items


def load_facts(facts_path: Path) -> list[BrandFact]:
    if not facts_path.exists():
        return []
    raw = yaml.safe_load(facts_path.read_text(encoding="utf-8")) or {}
    facts: list[BrandFact] = []
    for item in raw.get("facts", []):
        facts.append(
            BrandFact(
                fact_id=item["id"],
                topic=item.get("topic", item["id"]),
                canonical_statement=item.get("canonical_statement", ""),
                canonical_url=item.get("canonical_url", ""),
                required_any=item.get("required_any") or [],
                forbidden_patterns=item.get("forbidden_patterns") or [],
                applies_to_intents=item.get("applies_to_intents") or [],
            )
        )
    return facts


def load_experiment(exp_path: Path | None) -> ExperimentConfig | None:
    if not exp_path or not exp_path.exists():
        return None
    raw = yaml.safe_load(exp_path.read_text(encoding="utf-8")) or {}
    exp = raw.get("experiment") or raw
    if not exp:
        return None
    return ExperimentConfig(
        name=exp.get("name", "AEO Experiment"),
        description=exp.get("description", ""),
        treatment_cohort=exp.get("treatment_cohort", "treatment"),
        control_cohort=exp.get("control_cohort", "control"),
        pre_start=str(exp.get("pre_start") or ""),
        pre_end=str(exp.get("pre_end") or ""),
        post_start=str(exp.get("post_start") or ""),
        post_end=str(exp.get("post_end") or ""),
    )
