# Glaza — Antigravity Workspace Guide

Glaza (*"Eyes on every SEC 10-K filing"*) combines deterministic SEC EDGAR XBRL financials with quote-verified qualitative AI scoring.

## Core Engineering Rules
- **Numbers by deterministic rules:** Financial metrics, ratios, and accounting consistency checks come strictly from SEC XBRL (`src/glaza/financials.py`) and never from an LLM. Missing values stay `null` / `NaN`, never zero.
- **Text by AI with deterministic verification:** Qualitative 0–10 measure scores require verbatim 1–3 quotes (<= 40 words each) verified by `src/glaza/verify.py` against `sections.json`. Unverified quotes are rejected.
- **No accidental API spend:** `ai.max_api_usd` defaults to `0` in `config.yaml`. Paid API calls (`gemini_api` / remote `openai_compatible`) are blocked unless explicitly funded.
- **Permanent file cache:** Downloaded SEC JSON and raw 10-K HTML files stay cached under `data/raw/sec/` and `data/filings/` across ticker removals and re-adds unless explicitly purged.

## Common Commands
- Run tests: `.venv/bin/pytest -v`
- Lint: `.venv/bin/ruff check .`
- Check cache: `.venv/bin/glaza cache`
- Queue & score jobs: `.venv/bin/glaza score next -n 1`, `show`, `submit`
- Serve local dashboard: `.venv/bin/glaza serve --port 8000`
