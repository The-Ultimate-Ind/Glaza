# Glaza

**Eyes on every SEC 10-K filing.**

[![CI](https://github.com/The-Ultimate-Ind/Glaza/actions/workflows/ci.yml/badge.svg)](https://github.com/The-Ultimate-Ind/Glaza/actions/workflows/ci.yml)
[![Pages](https://github.com/The-Ultimate-Ind/Glaza/actions/workflows/pages.yml/badge.svg)](https://github.com/The-Ultimate-Ind/Glaza/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Glaza is an Antigravity-native SEC Form 10-K analysis platform built on one design rule:
**deterministic code for numbers, AI only for unstructured text with deterministic quote verification.**

- **V1 Quantitative & 10-Q Quarterly Engine:** Fetches SEC EDGAR `submissions` & `companyfacts` XBRL APIs, extracts 5 annual years + 8 standalone 10-Q quarters (resolving restatements and YTD cash flow differencing), computes 24 concepts + ratios, flags banks/insurers (`not_meaningful`), and exports Parquet, DuckDB (`analyst.duckdb`), and Schema-validated JSON cards.
- **V2 Multi-Year Qualitative Scoring & YoY 10-K Risk Diffs:** Parses raw 10-K HTML into Item sections (`1`–`10`), scores 15 qualitative measures on a unified `0–10` scale (`10 = most favorable / lowest risk`) across multiple fiscal years with verbatim quote verification, and computes deterministic word-level YoY diffs across Item 1A Risk Factors and Item 7 MD&A.
- **Market Valuation, Screener & Form 4 Insiders:** Enriches XBRL fundamentals with live `yfinance` prices, 1Y weekly history, market cap, P/E, EV/EBITDA, and Glaza FCF yield (`screener.html` + scatter plot), plus SEC EDGAR Form 4 open-market insider buy/sell tracking.
- **Point-in-Time Backtesting Engine & Event Study (`backtest.html`):** Zero-lookahead walk-forward simulation (`filing_date < rebalance_date`) across XBRL factors and AI scores, post-filing 30D/90D/180D event studies, 15-measure Spearman Rank IC, and interactive custom factor blend tuning.
- **TradingView-Style Universal Search & Personal Dashboard (`index.html`, `dashboard.html`):** Instant search across 10,348 US SEC filers paired with a dedicated watchlist dashboard, 2-stage on-demand loader, and full-page / drawer verified `"Ask the 10-K"` Research Chat (`chat.html`).
- **Zero-Cost Antigravity + Gemini Interactions (`gemini-4-hydrogen`) & OpenAI Fallback:** Runs via Antigravity Skills (`$0`), Gemini REST / Interactions API (`GEMINI_API_KEY`, supporting both `AIza…` and `AQ.…` keys), OpenAI (`OPENAI_API_KEY`, optional fallback), or local Ollama — managed via a local **Settings** modal saving keys strictly to git-ignored `.env` (`0600`) and `config.local.yaml` with a hard USD budget cap.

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

SEC requires a contact email in every EDGAR request's `User-Agent`, and AI features support Bring-Your-Own-Key (BYOK):

```bash
cp .env.example .env   # then add your own GEMINI_API_KEY / OPENAI_API_KEY / SEC_CONTACT_EMAIL
```

Or click **API & SEC Settings** at the bottom of Glaza's left sidebar to configure keys interactively (saved to git-ignored `.env` locally, or browser `localStorage` on GitHub Pages).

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
| `glaza directory-build` | Export full 10,348-ticker SEC EDGAR search directory (`sec_directory.json`) |
| `glaza add <TICKER>` | Validate, cache, extract, parse, and queue any US 10-K filer |
| `glaza remove <TICKER>` | Remove ticker from universe (keeps cached SEC files unless `--purge-cache`) |
| `glaza cache` | Inspect cached submissions, XBRL JSON, 10-K HTMLs, and disk usage |
| `glaza fetch` / `extract` / `export` | Run V1 SEC download, DuckDB/Parquet extraction, and JSON export |
| `glaza download` / `parse` | Download raw 10-Ks and parse Item sections (incremental SHA-256 skip) |
| `glaza score <cmd>` | `plan`, `status`, `next`, `show`, `submit`, `build`, `report`, `estimate`, `run-api`, `backfill` |
| `glaza market` | Fetch & cache `yfinance` prices, 1Y weekly history & valuation multiples |
| `glaza quarterly` | Export 8-quarter 10-Q XBRL financial trends per company |
| `glaza diff` | Compute deterministic YoY Item 1A Risk Factors & Item 7 MD&A diffs |
| `glaza insiders` | Parse SEC Form 4 insider buying/selling XML filings |
| `glaza screener-build` | Build unified `web/data/screener.json` across all engines |
| `glaza backtest` | Run point-in-time factor & AI 10-K backtests (`web/data/backtest.json`) |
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
