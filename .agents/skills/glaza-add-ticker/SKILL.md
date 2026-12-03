---
name: glaza-add-ticker
description: Add any US public 10-K filer to Glaza, download/reuse cached EDGAR filings, extract XBRL financials, parse sections, and queue qualitative scoring.
---

# Add a Ticker to Glaza

Use this skill when the user wants to track a new US public company in Glaza.

## Procedure
1. Ensure `SEC_CONTACT_EMAIL` is set in the environment or `config.local.yaml` (`sec.contact_email`).
2. Run:
   ```bash
   .venv/bin/glaza add <TICKER>
   ```
   This validates the ticker against SEC `company_tickers.json`, updates `config.yaml`, fetches submissions and `companyfacts` (reusing cached files if already downloaded), updates DuckDB & Parquet tables, exports `web/data/`, downloads & parses 10-Ks, and queues qualitative scoring jobs.
3. Optionally run `.venv/bin/glaza score next -n 1` (or invoke `glaza-score-queue`) to score the newly queued filings immediately.
4. Summarize the new ticker's latest fiscal year financials, data checks, and queued AI jobs.
