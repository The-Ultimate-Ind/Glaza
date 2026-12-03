# Glaza

**Eyes on every SEC 10-K filing.**

[![CI](https://github.com/keshavfulal/glaza/actions/workflows/ci.yml/badge.svg)](https://github.com/keshavfulal/glaza/actions/workflows/ci.yml)
[![Pages](https://github.com/keshavfulal/glaza/actions/workflows/pages.yml/badge.svg)](https://github.com/keshavfulal/glaza/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Glaza is an Antigravity-native SEC Form 10-K analysis platform built on one design rule:
**deterministic code for numbers, AI only for unstructured text with deterministic quote verification.**

- **V1 Quantitative Engine:** Fetches SEC EDGAR `submissions` & `companyfacts` XBRL APIs, filters full-year periods (350–380 days), resolves restatements, computes 24 financial concepts + 10 ratios, flags banks/insurers (`not_meaningful`), and exports Parquet, DuckDB (`analyst.duckdb`), and JSON Schema–validated cards.
- **V2 Qualitative Scoring:** Downloads raw 10-K HTML untouched, parses Item sections (`1`, `1A`, `1C`, `2`, `3`, `7`, `7A`, `9A`, `10`), and scores 15 qualitative measures on a unified `0–10` scale (`10 = most favorable / lowest risk`). Every score requires 1–3 verbatim quotes (`<= 40` words) verified character-for-character against the filing with exact `char_start`/`char_end` spans and paragraph context.
- **Zero-Cost Antigravity + Pluggable LLM Runners:** Runs via Antigravity Skills & `/schedule` automations at `$0` API cost (`antigravity_scheduled`), Google Gemini REST API (`gemini_api`, defaulting to `gemini-2.5-flash`), or any OpenAI-compatible endpoint including local Ollama (`openai_compatible`) — protected by a hard USD budget cap (`ai.max_api_usd`).
- **Static + Local Dashboard:** Zero-dependency HTML/CSS/JS dashboard (`web/`) that deploys directly to GitHub Pages and upgrades with live local API features (Add Ticker modal, Custom Measure Lab, Expand Full 10-K Section, EDGAR update check) when run via `glaza serve`.

## Architecture

```mermaid
flowchart LR
    EDGAR["SEC EDGAR APIs & 10-K HTML"] --> Cache["Permanent File Cache<br/>data/raw/sec + data/filings"]
    Cache --> V1["V1 Deterministic XBRL<br/>financials.py + DuckDB"]
    Cache --> Parse["V2 Section Parser<br/>lxml Item 1..10"]
    Parse --> Queue["Resumable Job Queue<br/>data/scoring/jobs"]
    Queue --> AGY["Antigravity Skill / /schedule ($0)"]
    Queue --> API["Gemini API / OpenAI-Compatible"]
    AGY --> Verify["Deterministic Quote Verifier<br/>verify.py + char offsets"]
    API --> Verify
    V1 --> Out["Validated JSON + Markdown/CSV<br/>output/ + web/data/"]
    Verify --> Out
    Out --> Web["Glaza Web Dashboard<br/>GitHub Pages or glaza serve"]
```

## Quickstart

Requires Python 3.10+.

```bash
# 1. Create a virtual environment and install Glaza
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Or with uv:
# uv sync
```

SEC requires a contact email in every EDGAR request's `User-Agent`:

```bash
export SEC_CONTACT_EMAIL="you@example.com"
```

(Or put it in git-ignored `config.local.yaml` under `sec.contact_email`.)

### Run the Pipeline & Open the Dashboard

```bash
# Serve the static + local API dashboard immediately (pre-populated demo data included)
glaza serve --port 8000

# Or run the full V1 + V2 pipeline from SEC EDGAR
glaza fetch
glaza extract
glaza export
glaza download
glaza parse
glaza score plan
```

## Scoring with Antigravity ($0 API Cost)

Glaza ships with native Antigravity workspace customizations in `.agents/skills/` and `AGENTS.md`:

- **Recurring automation (`/schedule`):** Paste `prompts/antigravity_schedule.md` into an Antigravity `/schedule` automation to drain `data/scoring/jobs/` automatically at `$0` API spend.
- **On-demand skills:** Ask Antigravity to run `glaza-score-queue`, `glaza-add-ticker`, or `glaza-check-updates`.

### Alternative: Gemini API or Local Ollama

1. **Google Gemini API (`gemini-2.5-flash`):**
   ```bash
   export GEMINI_API_KEY="your-key"
   # In config.yaml: set llm.runner: gemini_api and ai.max_api_usd: 1.00
   glaza score estimate
   glaza score run-api -n 3
   ```
2. **Local Ollama (`$0` API cost):**
   ```yaml
   # config.yaml
   llm:
     runner: openai_compatible
     openai_base_url: "http://localhost:11434/v1"
   ai:
     api_model: qwen2.5:14b
     price_input: 0
     price_output: 0
   ```

## CLI Reference

| Command | Purpose |
| --- | --- |
| `glaza add <TICKER>` | Validate, cache, extract, parse, and queue any US 10-K filer |
| `glaza remove <TICKER>` | Remove ticker from universe (keeps cached SEC files unless `--purge-cache`) |
| `glaza cache` | Inspect cached submissions, XBRL JSON, 10-K HTMLs, and disk usage |
| `glaza fetch` / `extract` / `export` | Run V1 SEC download, DuckDB/Parquet extraction, and JSON export |
| `glaza download` / `parse` | Download raw 10-Ks and parse Item sections (incremental SHA-256 skip) |
| `glaza score <cmd>` | `plan`, `status`, `next`, `show`, `submit`, `build`, `report`, `estimate`, `run-api` |
| `glaza update [--dry-run]` | Poll EDGAR for new 10-Ks and 10-K/A amendments |
| `glaza report <TICKER>` | Export Markdown dossier (`--format md`) or CSV financials (`--format csv`) |
| `glaza query "<SQL>"` | Run read-only SQL queries against `data/processed/analyst.duckdb` |
| `glaza serve` | Launch the local dashboard + non-blocking API on `127.0.0.1:8000` |

## Testing & Verification

```bash
ruff check .
pytest -v
```

## Deploying to GitHub Pages

Push to `main` and enable **GitHub Pages → Source: GitHub Actions** in repository settings. `.github/workflows/pages.yml` deploys `web/` directly with zero build step.
