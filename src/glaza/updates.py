"""``check_for_new_filings()``: is there a newer 10-K on EDGAR than the one we stored?

For each company: re-read the filing list, compare accession numbers, and when a new 10-K
exists download it, refresh the XBRL facts, re-run V1, parse the sections and queue the AI
measures. Earlier years are not touched. Amendments (10-K/A) are flagged on the original.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .companies import annual_filings
from .config import ROOT, Config, load_tag_map
from .fetch import SecClient
from .filings import amendments_for, read_meta, store_filing, stored_filings
from .financials import facts_to_frame, fallback_fiscal_year, fiscal_year_labels
from .jobs import Paths, now, plan, write_json
from .output import build_output
from .universe import Company, resolve_universe

log = logging.getLogger(__name__)
LOG_FILE = ROOT / "logs" / "updates.jsonl"


@dataclass
class UpdateReport:
    checked_at: str
    found: list[str] = field(default_factory=list)
    downloaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    amended: list[str] = field(default_factory=list)
    attention: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    queued_measures: int = 0


def _label(client: SecClient, company: Company, report_date: str) -> int:
    """Fiscal year of a new filing, from fresh XBRL facts (same rule as V1)."""
    facts = client.companyfacts(company.filings_cik, refresh=True)
    labels = fiscal_year_labels(facts_to_frame(facts, load_tag_map()))
    end = pd.Timestamp(report_date)
    near = [e for e in labels if abs((e - end).days) <= 7]
    return labels[near[0]].fiscal_year if near else fallback_fiscal_year(end)


def check_company(
    client: SecClient, company: Company, rep: UpdateReport, paths: Paths, apply: bool
) -> bool:
    """Returns True when something new was stored."""
    t = company.ticker
    sub = client.submissions(company.filings_cik, min_10k=1, refresh=True)
    latest = annual_filings(sub, company.filings_cik, 1)
    stored = stored_filings(t, paths.filings)
    known = {m["accession_number"] for m in stored}

    if company.cik != company.filings_cik:
        other = annual_filings(
            client.submissions(company.cik, min_10k=1, refresh=True), company.cik, 1
        )
        if other and other[0]["accession_number"] not in known:
            rep.attention.append(
                f"{t}: CIK {company.cik} filed its own 10-K ({other[0]['accession_number']}); "
                f"update cik_overrides in config.yaml before it can be added"
            )

    changed = False
    for m in stored:
        fresh = amendments_for(sub, company.filings_cik, m["report_date"])
        new = [a for a in fresh if a not in m["amendments"]]
        if new:
            rep.amended.append(
                f"{t} FY{m['fiscal_year']}: {[a['accession_number'] for a in new]}"
            )
            if apply:
                path = paths.filings / t / str(m["fiscal_year"]) / "meta.json"
                write_json(path, {**m, "amendments": m["amendments"] + new})
                changed = True

    if not latest or latest[0]["accession_number"] in known:
        rep.skipped.append(f"{t}: up to date")
        return changed
    f = latest[0]
    if stored and f["report_date"] <= stored[-1]["report_date"]:
        rep.skipped.append(f"{t}: latest listed 10-K is not newer than the stored one")
        return changed
    rep.found.append(f"{t}: {f['accession_number']} for {f['report_date']}")
    if not apply:
        return changed
    fy = _label(client, company, f["report_date"])
    if read_meta(t, fy, paths.filings):
        rep.failed.append(f"{t}: FY{fy} is already stored under another accession")
        return changed
    store_filing(client, t, company.filings_cik, fy, f, sub, paths.filings)
    rep.downloaded.append(f"{t} FY{fy} {f['accession_number']}")
    return True


def run_v1() -> None:
    for script in ("02_extract.py", "04_export.py"):
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script)],
            check=True,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )


def check_for_new_filings(
    cfg: Config,
    client: SecClient,
    tickers: list[str] | None = None,
    apply: bool = True,
    paths: Paths | None = None,
    v1=run_v1,
    log_file: Path = LOG_FILE,
) -> UpdateReport:
    """``apply=False`` only reports what it would do."""
    paths = paths or Paths()
    rep = UpdateReport(now())
    changed, new_filings = [], False
    for company in resolve_universe(client, cfg.universe):
        if tickers and company.ticker not in tickers:
            continue
        before = len(rep.downloaded)
        try:
            if check_company(client, company, rep, paths, apply):
                changed.append(company.ticker)
        except Exception as exc:
            rep.failed.append(f"{company.ticker}: {exc}")
        new_filings |= len(rep.downloaded) > before
    if apply and new_filings:
        v1()
    if apply and changed:
        counts = plan(changed, cfg.ai, paths)
        rep.queued_measures = counts["measures_queued"]
        for t in changed:
            try:
                build_output(t, paths)
            except Exception as exc:
                rep.failed.append(f"{t}: output not rebuilt: {exc}")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({**rep.__dict__, "apply": apply}) + "\n")
    return rep
