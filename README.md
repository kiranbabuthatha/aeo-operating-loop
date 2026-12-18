# AEO Operating Loop

An open-source, brand-agnostic Python toolkit that automates the complete **Answer Engine Optimization (AEO / GEO)** operating loop:

```text
Track (prompts + telemetry) -> Diagnose (6 KPIs + 4 gaps) -> Fix (briefs, tickets, offsite) -> Measure (DiD experiments + monthly report)
```

Nothing is hardcoded to a single domain. Point it at any brand's `config.yaml`, `prompts.csv`, and `facts.yaml` to track visibility across **OpenAI (ChatGPT web search)**, **Google Gemini (Search grounding)**, **Perplexity Sonar**, and **Anthropic Claude (web search)** — or run the entire loop offline in `--engines mock` mode with zero API keys.

For the full methodology behind this toolkit, see the two-part series on [kiranbabuthatha.com/blog/aeo-operating-loop/](https://kiranbabuthatha.com/blog/aeo-operating-loop/) and [kiranbabuthatha.com/blog/aeo-brand-content-strategy/](https://kiranbabuthatha.com/blog/aeo-brand-content-strategy/).

---

## What It Automates

| Loop Stage | Command | Outputs |
| --- | --- | --- |
| **0. Scaffold** | `python aeo_loop.py init --dir configs/local/mybrand --brand "MyBrand" --domain mybrand.com` | Starter `config.yaml`, `prompts.csv`, `facts.yaml`, `experiment.yaml` |
| **1. Track** | `python aeo_loop.py track --config ... --engines openai,gemini,perplexity,claude --runs 3` | SQLite trend DB + `raw_runs.csv` / `.json` |
| **1b. Ingest** | `python aeo_loop.py ingest --config ... --gsc-csv ... --ga4-csv ... --access-log ...` | Joins GSC Generative AI, GA4 AI referrals, and server-log AI bot hits (`OAI-SearchBot`, `GPTBot`, `ChatGPT-User`, `PerplexityBot`, `Googlebot`) |
| **2. Diagnose** | `python aeo_loop.py diagnose --config ...` | Labels mentions, position, recommendation type, competitors, cited domains, fact-sheet violations, sentiment; outputs 6 KPIs, 4 Gap Types (`Missing`, `Wrong`, `Weak`, `Uncited`), Top 30 cited domains, and `weekly_diagnosis.md` |
| **3. Fix** | `python aeo_loop.py plan-fixes --config ...` | Priority scores (`Demand × Value × Gap ÷ Effort` + automatic **P0 wrong-fact override**), Markdown Content Briefs (`outputs/briefs/*.md`), `engineering_tickets.md`, and `offsite_targets.csv` for Brand Marketing |
| **3b. Agentic Audit** | `python aeo_loop.py audit-agentic --config ... --urls https://example.com/` | Runs or parses **Lighthouse Agentic Browsing** (`--only-categories=agentic-browsing`) fractional pass ratios across Accessibility Tree, CLS, WebMCP, `llms.txt`, and `ard-schema` |
| **4. Measure** | `python aeo_loop.py measure --config ...` | 4–8 week **Treatment vs. Control** Difference-in-Differences experiment readout + 1-page `monthly_report.md` |
| **Full Loop** | `python aeo_loop.py run-all --config ...` | Runs `track -> diagnose -> plan-fixes -> measure` (+ optional `--bq-project` / `--bq-dataset` BigQuery export) |

---

## Quick Start (Offline in 10 Seconds)

```bash
git clone https://github.com/kiranbabuthatha/aeo-operating-loop.git
cd aeo-operating-loop

python3 -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows (PowerShell)

pip install -r requirements.txt

# 1. Verify everything offline (no API keys required)
python test_loop.py              # expect: ALL PASSED

# 2. Run the full 4-step loop on the included demo brand
python aeo_loop.py run-all --config examples/demo_brand/config.yaml --engines mock --runs 3
```

Inspect the generated artefacts in `outputs/demo_brand/`:
- `weekly_diagnosis.md` — 6 KPIs sliced by `market × intent × funnel_stage`, flagged gaps, and top cited domains
- `priorities.csv` — ranked question groups with P0 wrong-fact override
- `briefs/*.md` — ready-to-assign Content Manager briefs pre-filled from tracking data
- `engineering_tickets.md` — technical & agentic tickets for uncited/wrong gaps
- `offsite_targets.csv` — ranked external domains for Brand Marketing
- `monthly_report.md` — 1-page executive summary

---

## Running Live Against AI Engines

1. Copy `.env.example` to `.env` and add keys only for the engines you want to query (`.env` is gitignored):
   - `OPENAI_API_KEY` (Responses API with `web_search_preview`)
   - `GEMINI_API_KEY` (Gemini API with Google Search grounding)
   - `PERPLEXITY_API_KEY` (Perplexity Sonar API)
   - `ANTHROPIC_API_KEY` (Claude Messages API with `web_search`)
2. Scaffold your private brand config inside `configs/local/` (gitignored so private prompts & facts stay out of public repos):

```bash
python aeo_loop.py init \
  --dir configs/local/my_site \
  --brand "MyBrand" \
  --domain "mybrand.com" \
  --market "EU" \
  --language "en"
```

3. Edit `prompts.csv` (150–300 conversational prompts across funnel stages, locked for a quarter) and `facts.yaml` (single source of truth for prices, policies, and forbidden outdated claims), then run:

```bash
python aeo_loop.py run-all \
  --config configs/local/my_site/config.yaml \
  --engines openai,gemini,perplexity \
  --runs 3
```

---

## Automated Weekly Runs via GitHub Actions

`.github/workflows/weekly-aeo-loop.yml` runs every Monday at 06:00 UTC (or manually via **workflow_dispatch**). Add whichever provider keys you use as repository Secrets (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `PERPLEXITY_API_KEY`, `ANTHROPIC_API_KEY`), and every weekly run uploads the complete `outputs/` directory as a 90-day build artifact.

---

## Optional BigQuery Export

```bash
pip install -r requirements-optional.txt
python aeo_loop.py export-bq \
  --config configs/local/my_site/config.yaml \
  --project your-gcp-project \
  --dataset aeo_analytics
```

---

## License

MIT — built by [Kiran Babu Thatha](https://kiranbabuthatha.com/).
