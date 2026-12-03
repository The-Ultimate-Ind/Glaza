"""Smart cache inspection and dynamic ticker management.

Once SEC filings, submissions, or XBRL facts are downloaded to disk, they stay cached
across ticker removals and re-additions unless explicitly purged with ``purge_cache=True``.
"""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from .companies import annual_filings
from .config import ROOT, Config, load_config, load_tag_map, save_universe_tickers
from .export import export_all
from .fetch import SecClient
from .filings import store_filing, stored_filings
from .financials import facts_to_frame, fallback_fiscal_year, fiscal_year_labels
from .jobs import Paths, plan, sections_for
from .output import build_output, write_web_measures, write_web_summary
from .pipeline import extract_all
from .universe import resolve_universe


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def cache_status(cfg: Config, paths: Paths) -> dict[str, Any]:
    """Summarize cached SEC submissions, companyfacts, 10-K HTML files, and parsed sections."""
    raw = cfg.paths.raw
    submissions_dir = raw / "submissions"
    facts_dir = raw / "companyfacts"
    filings_dir = paths.filings

    submission_files = list(submissions_dir.glob("CIK*.json")) if submissions_dir.exists() else []
    fact_files = list(facts_dir.glob("CIK*.json")) if facts_dir.exists() else []

    by_ticker: dict[str, list[int]] = {}
    raw_html_count = 0
    parsed_count = 0
    if filings_dir.exists():
        for tdir in sorted(p for p in filings_dir.iterdir() if p.is_dir()):
            years = []
            for meta_path in sorted(tdir.glob("*/meta.json")):
                raw_html_count += 1
                try:
                    years.append(int(meta_path.parent.name))
                except ValueError:
                    pass
                if (meta_path.parent / "sections.json").exists():
                    parsed_count += 1
            if years:
                by_ticker[tdir.name] = sorted(years)

    total_bytes = _dir_bytes(raw) + _dir_bytes(filings_dir)
    return {
        "ticker_map_cached": (raw / "company_tickers.json").exists(),
        "submissions_cached": len(submission_files),
        "companyfacts_cached": len(fact_files),
        "filings_cached": raw_html_count,
        "sections_parsed": parsed_count,
        "tickers_cached": len(by_ticker),
        "cached_years": by_ticker,
        "disk_bytes": total_bytes,
        "disk_mb": round(total_bytes / (1024 * 1024), 2),
    }


def add_ticker(
    ticker: str,
    cfg: Config,
    client: SecClient,
    paths: Paths,
    config_path: Path | None = None,
    download_filings: bool = True,
    parse: bool = True,
    plan_jobs: bool = True,
    output_dir: Path | None = None,
    web_analysis_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate, cache, extract, and optionally download/parse/queue a US 10-K ticker."""
    ticker = ticker.strip().upper()
    if not ticker:
        raise ValueError("Ticker cannot be empty.")

    tmap = client.ticker_map()
    if ticker not in tmap and not client.offline:
        tmap = client.ticker_map(refresh=True)
    if ticker not in tmap:
        raise ValueError(f"Ticker {ticker} was not found in SEC company_tickers.json.")

    config_file = config_path or (ROOT / "config.yaml")
    added = ticker not in cfg.universe.tickers
    updated_tickers = save_universe_tickers(cfg.universe.tickers + [ticker], config_file)
    fresh_cfg = load_config(config_file)
    # Preserve explicit test/caller paths if overridden
    fresh_cfg.paths = cfg.paths

    company = next(c for c in resolve_universe(client, fresh_cfg.universe) if c.ticker == ticker)
    n_years = fresh_cfg.universe.n_fiscal_years
    sub_current = client.submissions(company.cik, min_10k=n_years + 1)
    sub_filings = (
        sub_current
        if company.filings_cik == company.cik
        else client.submissions(company.filings_cik, min_10k=n_years + 1)
    )
    facts = client.companyfacts(company.filings_cik)

    # Re-run V1 extraction & export across the configured universe (offline cache for others)
    extract_all(fresh_cfg, client=SecClient(fresh_cfg.paths.raw, offline=True))
    facts_dir = fresh_cfg.paths.raw / "companyfacts"
    newest = (
        max(p.stat().st_mtime for p in facts_dir.glob("*.json"))
        if facts_dir.exists() and any(facts_dir.glob("*.json"))
        else date.today()
    )
    as_of = newest if isinstance(newest, date) else date.fromtimestamp(newest)
    export_all(
        fresh_cfg.paths.processed,
        fresh_cfg.paths.web_data,
        fresh_cfg.paths.schema_dir,
        load_tag_map(),
        as_of,
    )

    downloaded = 0
    reused = 0
    parsed_count = 0
    if download_filings:
        tenks = annual_filings(sub_filings, company.filings_cik, n_years)
        labels = fiscal_year_labels(facts_to_frame(facts, load_tag_map()))
        for f in tenks:
            end = pd.Timestamp(f["report_date"])
            near = [e for e in labels if abs((e - end).days) <= 7]
            fy = labels[near[0]].fiscal_year if near else fallback_fiscal_year(end)
            meta, is_new = store_filing(
                client, ticker, company.filings_cik, fy, f, sub_filings, paths.filings
            )
            downloaded += int(is_new)
            reused += int(not is_new)
            if parse:
                sections_for(meta, paths)
                parsed_count += 1

    queued = {}
    if plan_jobs and stored_filings(ticker, paths.filings):
        queued = plan([ticker], fresh_cfg.ai, paths)

    out_dir = output_dir or (ROOT / "output")
    web_ana = web_analysis_dir or (fresh_cfg.paths.web_data / "analysis")
    build_output(ticker, paths, output_dir=out_dir, web_dir=web_ana)
    write_web_measures(web_ana)

    return {
        "ticker": ticker,
        "added_to_universe": added,
        "tickers_count": len(updated_tickers),
        "filings_downloaded": downloaded,
        "filings_reused_from_cache": reused,
        "sections_parsed": parsed_count,
        "plan": queued,
    }


def remove_ticker(
    ticker: str,
    cfg: Config,
    paths: Paths,
    config_path: Path | None = None,
    purge_cache: bool = False,
    output_dir: Path | None = None,
    web_analysis_dir: Path | None = None,
) -> dict[str, Any]:
    """Remove ``ticker`` from config.yaml and exported web data, keeping raw SEC cache unless
    ``purge_cache=True``."""
    ticker = ticker.strip().upper()
    config_file = config_path or (ROOT / "config.yaml")
    if ticker not in cfg.universe.tickers:
        raise ValueError(f"Ticker {ticker} is not in config.yaml.")
    remaining = [t for t in cfg.universe.tickers if t != ticker]
    save_universe_tickers(remaining, config_file)
    fresh_cfg = load_config(config_file)
    fresh_cfg.paths = cfg.paths

    out_dir = output_dir or (ROOT / "output")
    web_ana = web_analysis_dir or (fresh_cfg.paths.web_data / "analysis")
    (fresh_cfg.paths.web_data / "companies" / f"{ticker}.json").unlink(missing_ok=True)
    (out_dir / f"{ticker}.json").unlink(missing_ok=True)
    (web_ana / f"{ticker}.json").unlink(missing_ok=True)

    # Refresh index/summary/processed tables if cached SEC files exist for remaining tickers
    if (fresh_cfg.paths.raw / "company_tickers.json").exists() and remaining:
        try:
            extract_all(fresh_cfg, client=SecClient(fresh_cfg.paths.raw, offline=True))
            facts_dir = fresh_cfg.paths.raw / "companyfacts"
            newest = max(p.stat().st_mtime for p in facts_dir.glob("*.json"))
            export_all(
                fresh_cfg.paths.processed,
                fresh_cfg.paths.web_data,
                fresh_cfg.paths.schema_dir,
                load_tag_map(),
                date.fromtimestamp(newest),
            )
        except FileNotFoundError:
            pass
    write_web_summary(out_dir, web_ana)

    purged = False
    if purge_cache:
        t_filings = paths.filings / ticker
        if t_filings.exists():
            shutil.rmtree(t_filings)
            purged = True

    return {
        "ticker": ticker,
        "remaining_tickers": len(remaining),
        "cache_preserved": not purged,
        "purged": purged,
    }


def queue_ticker_for_scoring(
    ticker: str,
    cfg: Config,
    client: SecClient | None,
    paths: Paths,
    latest_only: bool = True,
    output_dir: Path | None = None,
    web_analysis_dir: Path | None = None,
) -> dict[str, Any]:
    """Ensure a ticker's latest 10-K is cached, parsed, and queued for AI scoring."""
    ticker = ticker.strip().upper()
    if not ticker:
        raise ValueError("Ticker cannot be empty.")

    existing = stored_filings(ticker, paths.filings)
    downloaded = 0
    reused = len(existing)
    if not existing:
        if client is None:
            raise ValueError(
                f"No cached 10-K HTML found for {ticker}; SEC client is required to download it."
            )
        company = next(
            (c for c in resolve_universe(client, cfg.universe) if c.ticker.upper() == ticker),
            None,
        )
        if company is None:
            raise ValueError(f"Ticker {ticker} was not found in configured universe.")
        n_years = cfg.universe.n_fiscal_years
        sub = client.submissions(company.filings_cik, min_10k=n_years + 1)
        facts = client.companyfacts(company.filings_cik)
        tenks = annual_filings(sub, company.filings_cik, n_years)
        if not tenks:
            raise ValueError(f"No 10-K filings found on SEC EDGAR for {ticker}.")
        labels = fiscal_year_labels(facts_to_frame(facts, load_tag_map()))
        targets = [max(tenks, key=lambda f: f["report_date"])] if latest_only else tenks
        downloaded = 0
        reused = 0
        for f in targets:
            end = pd.Timestamp(f["report_date"])
            near = [e for e in labels if abs((e - end).days) <= 7]
            fy = labels[near[0]].fiscal_year if near else fallback_fiscal_year(end)
            meta, is_new = store_filing(
                client, ticker, company.filings_cik, fy, f, sub, paths.filings
            )
            downloaded += int(is_new)
            reused += int(not is_new)
            sections_for(meta, paths)
        existing = stored_filings(ticker, paths.filings)
    else:
        targets = [existing[0]] if latest_only else existing
        for meta in targets:
            sections_for(meta, paths)

    latest_fy = existing[0]["fiscal_year"]
    years = [latest_fy] if latest_only else [m["fiscal_year"] for m in existing]
    queued = plan([ticker], cfg.ai, paths, years=years)
    out_dir = output_dir or (ROOT / "output")
    web_ana = web_analysis_dir or (cfg.paths.web_data / "analysis")
    build_output(ticker, paths, output_dir=out_dir, web_dir=web_ana)
    write_web_measures(web_ana)
    return {
        "ticker": ticker,
        "fiscal_year": latest_fy,
        "filings_downloaded": downloaded,
        "filings_reused_from_cache": reused,
        "plan": queued,
    }
