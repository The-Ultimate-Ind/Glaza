---
name: glaza-check-updates
description: Poll SEC EDGAR for newer 10-K filings and 10-K/A amendments across tracked companies, update V1 financials, and queue V2 scoring for new filings.
---

# Check SEC EDGAR for New Filings

## Procedure
1. Preview updates without writing changes:
   ```bash
   .venv/bin/glaza update --dry-run
   ```
2. Apply updates when new 10-Ks or 10-K/A amendments are found:
   ```bash
   .venv/bin/glaza update
   ```
3. Report newly downloaded 10-Ks, newly flagged 10-K/A amendments, any successor CIK notices (such as `XOM`), and the number of newly queued AI measures.
