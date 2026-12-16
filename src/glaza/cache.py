"""Smart cache inspection and dynamic ticker management.

Once SEC filings, submissions, or XBRL facts are downloaded to disk, they stay cached
across ticker removals and re-additions unless explicitly purged with ``purge_cache=True``.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from . import insiders, llm_runner, market, quarterly, risk_diff, screener_data
from .companies import annual_filings
from .config import (
    ROOT,
    Config,
    load_config,
    load_tag_map,
    save_local_tickers,
)
from .export import export_all, export_single_company, remove_from_web_index
from .fetch import SecClient
from .filings import store_filing, stored_filings
from .financials import facts_to_frame, fallback_fiscal_year, fiscal_year_labels
from .jobs import Paths, list_jobs, plan, sections_for
from .output import build_output, write_web_measures, write_web_summary
from .pipeline import extract_all, extract_single_company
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
    latest_only_plan: bool = True,
    auto_score: bool = True,
    progress: Callable[[str], None] | None = None,
    output_dir: Path | None = None,
    web_analysis_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate, cache, extract, download/parse 10-Ks, queue, and optionally auto-score."""
    emit = progress or (lambda _msg: None)
    ticker = ticker.strip().upper()
    if not ticker:
        raise ValueError("Ticker cannot be empty.")

    emit(f"Validating {ticker} on SEC EDGAR…")
    tmap = client.ticker_map()
    if ticker not in tmap and not client.offline:
        tmap = client.ticker_map(refresh=True)
    if ticker not in tmap:
        raise ValueError(f"Ticker {ticker} was not found in SEC company_tickers.json.")

    config_file = config_path or (ROOT / "config.yaml")
    added = ticker not in cfg.universe.tickers
    updated_tickers = save_local_tickers(cfg.universe.tickers + [ticker], config_file)
    fresh_cfg = load_config(config_file)
    # Preserve explicit test/caller paths if overridden
    fresh_cfg.paths = cfg.paths

    emit(f"Fetching SEC submissions & XBRL facts for {ticker}…")
    company = next(c for c in resolve_universe(client, fresh_cfg.universe) if c.ticker == ticker)
    n_years = fresh_cfg.universe.n_fiscal_years
    sub_current = client.submissions(company.cik, min_10k=n_years + 1)
    sub_filings = (
        sub_current
        if company.filings_cik == company.cik
        else client.submissions(company.filings_cik, min_10k=n_years + 1)
    )
    facts = client.companyfacts(company.filings_cik)

    emit("Extracting 5-year financials & exporting company cards…")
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
        for idx, f in enumerate(tenks, start=1):
            end = pd.Timestamp(f["report_date"])
            near = [e for e in labels if abs((e - end).days) <= 7]
            fy = labels[near[0]].fiscal_year if near else fallback_fiscal_year(end)
            emit(f"Downloading & parsing {ticker} FY{fy} 10-K ({idx}/{len(tenks)})…")
            meta, is_new = store_filing(
                client, ticker, company.filings_cik, fy, f, sub_filings, paths.filings
            )
            downloaded += int(is_new)
            reused += int(not is_new)
            if parse:
                sections_for(meta, paths)
                parsed_count += 1

    queued: dict[str, Any] = {}
    stored = stored_filings(ticker, paths.filings)
    latest_fy = max((m["fiscal_year"] for m in stored), default=None)
    if plan_jobs and stored:
        years = [latest_fy] if (latest_only_plan and latest_fy is not None) else None
        emit(f"Queuing {ticker} FY{latest_fy} for AI scoring…")
        queued = plan([ticker], fresh_cfg.ai, paths, years=years)

    out_dir = output_dir or (ROOT / "output")
    web_ana = web_analysis_dir or (fresh_cfg.paths.web_data / "analysis")

    auto_scored = False
    auto_score_error: str | None = None
    gemini_ready = (
        fresh_cfg.llm.runner == "gemini_api"
        and bool(os.environ.get("GEMINI_API_KEY"))
        and (fresh_cfg.ai.max_api_usd > 0 or fresh_cfg.ai.allow_free_tier_gemini)
    )
    openai_ready = fresh_cfg.llm.runner == "openai_compatible" and (
        llm_runner.is_local_endpoint(fresh_cfg.llm.openai_base_url)
        or (bool(os.environ.get("OPENAI_API_KEY")) and fresh_cfg.ai.max_api_usd > 0)
    )
    if auto_score and (gemini_ready or openai_ready) and queued.get("jobs_created", 0) > 0:
        emit(f"Scoring {ticker} FY{latest_fy} with {fresh_cfg.ai.api_model}…")
        try:
            llm_runner.run_direct(fresh_cfg.ai, paths, 1, llm=fresh_cfg.llm)
            auto_scored = True
        except Exception as exc:
            auto_score_error = f"{type(exc).__name__}: {exc}"

    build_output(ticker, paths, output_dir=out_dir, web_dir=web_ana)
    write_web_measures(web_ana)
    if output_dir is None and web_analysis_dir is None:
        try:
            emit(f"Updating quarterly, YoY diff & market data for {ticker}…")
            quarterly.export_all_quarterly(fresh_cfg, tickers=[ticker])
            risk_diff.export_all_diffs(fresh_cfg, paths, tickers=[ticker])
            market.refresh_all_market(fresh_cfg, tickers=[ticker])
            screener_data.build_screener(fresh_cfg)
        except Exception:
            pass

    return {
        "ticker": ticker,
        "added_to_universe": added,
        "tickers_count": len(updated_tickers),
        "latest_fiscal_year": latest_fy,
        "filings_downloaded": downloaded,
        "filings_reused_from_cache": reused,
        "sections_parsed": parsed_count,
        "plan": queued,
        "auto_scored": auto_scored,
        "auto_score_error": auto_score_error,
    }


def _api_scoring_ready(cfg: Config) -> bool:
    gemini_ready = (
        cfg.llm.runner == "gemini_api"
        and bool(os.environ.get("GEMINI_API_KEY"))
        and (cfg.ai.max_api_usd > 0 or cfg.ai.allow_free_tier_gemini)
    )
    openai_ready = cfg.llm.runner == "openai_compatible" and (
        llm_runner.is_local_endpoint(cfg.llm.openai_base_url)
        or (bool(os.environ.get("OPENAI_API_KEY")) and cfg.ai.max_api_usd > 0)
    )
    return gemini_ready or openai_ready


def load_ticker_stage1(
    ticker: str,
    cfg: Config,
    client: SecClient,
    paths: Paths,
    config_path: Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Fast Stage 1 (~4s): validate SEC ticker, save locally, extract 5Y XBRL + 10-Q + market."""
    emit = progress or (lambda _msg: None)
    ticker = ticker.strip().upper()
    if not ticker:
        raise ValueError("Ticker cannot be empty.")

    emit(f"Validating {ticker} on SEC EDGAR…")
    tmap = client.ticker_map()
    if ticker not in tmap and not client.offline:
        tmap = client.ticker_map(refresh=True)
    if ticker not in tmap:
        raise ValueError(f"Ticker {ticker} was not found in SEC company_tickers.json.")

    config_file = config_path or (ROOT / "config.yaml")
    prev_tickers = list(cfg.universe.tickers)
    added = ticker not in prev_tickers
    updated_tickers = save_local_tickers(prev_tickers + [ticker], config_file)
    fresh_cfg = load_config(config_file)
    fresh_cfg.paths = cfg.paths

    try:
        emit(f"Fetching SEC submissions & XBRL facts for {ticker}…")
        company = next(
            c for c in resolve_universe(client, fresh_cfg.universe) if c.ticker == ticker
        )
        n_years = fresh_cfg.universe.n_fiscal_years
        client.submissions(company.cik, min_10k=n_years + 1)
        if company.filings_cik != company.cik:
            client.submissions(company.filings_cik, min_10k=n_years + 1)
        client.companyfacts(company.filings_cik)

        emit(f"Extracting 5-year XBRL financials for {ticker}…")
        offline_client = SecClient(fresh_cfg.paths.raw, offline=True)
        extract_single_company(company, fresh_cfg, client=offline_client)

        facts_dir = fresh_cfg.paths.raw / "companyfacts"
        newest = (
            max(p.stat().st_mtime for p in facts_dir.glob("*.json"))
            if facts_dir.exists() and any(facts_dir.glob("*.json"))
            else date.today()
        )
        as_of = newest if isinstance(newest, date) else date.fromtimestamp(newest)
        entry = export_single_company(
            ticker,
            fresh_cfg.paths.processed,
            fresh_cfg.paths.web_data,
            fresh_cfg.paths.schema_dir,
            load_tag_map(),
            as_of,
        )

        emit(f"Computing 10-Q quarters, Form 4 index & live market valuation for {ticker}…")
        try:
            quarterly.export_all_quarterly(fresh_cfg, tickers=[ticker])
            insiders.export_all_insiders(fresh_cfg, client=client, tickers=[ticker])
            market.refresh_all_market(fresh_cfg, tickers=[ticker])
            screener_data.build_screener(fresh_cfg)
        except Exception:
            pass
    except Exception:
        if added:
            save_local_tickers(prev_tickers, config_file)
        raise

    return {
        "ticker": ticker,
        "name": entry.name,
        "latest_fiscal_year": entry.latest_fiscal_year,
        "tickers_count": len(updated_tickers),
        "stage": 1,
        "ready": True,
    }


def load_ticker_stage2(
    ticker: str,
    cfg: Config,
    client: SecClient,
    paths: Paths,
    config_path: Path | None = None,
    max_filings: int = 2,
    auto_score: bool = True,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Background Stage 2 load: download/parse latest 2 10-Ks, YoY diff, and auto-score."""
    emit = progress or (lambda _msg: None)
    ticker = ticker.strip().upper()
    config_file = config_path or (ROOT / "config.yaml")
    fresh_cfg = load_config(config_file)
    fresh_cfg.paths = cfg.paths

    company = next(c for c in resolve_universe(client, fresh_cfg.universe) if c.ticker == ticker)
    n_years = fresh_cfg.universe.n_fiscal_years
    sub_filings = client.submissions(company.filings_cik, min_10k=n_years + 1)
    facts = client.companyfacts(company.filings_cik)

    tenks = annual_filings(sub_filings, company.filings_cik, max(1, max_filings))
    labels = fiscal_year_labels(facts_to_frame(facts, load_tag_map()))
    downloaded = reused = parsed_count = 0
    for idx, f in enumerate(tenks, start=1):
        end = pd.Timestamp(f["report_date"])
        near = [e for e in labels if abs((e - end).days) <= 7]
        fy = labels[near[0]].fiscal_year if near else fallback_fiscal_year(end)
        emit(f"Downloading & parsing {ticker} FY{fy} 10-K ({idx}/{len(tenks)})…")
        meta, is_new = store_filing(
            client, ticker, company.filings_cik, fy, f, sub_filings, paths.filings
        )
        downloaded += int(is_new)
        reused += int(not is_new)
        sections_for(meta, paths)
        parsed_count += 1

    emit(f"Computing YoY 10-K Risk Diff for {ticker}…")
    risk_diff.export_all_diffs(fresh_cfg, paths, tickers=[ticker])

    stored = stored_filings(ticker, paths.filings)
    latest_fy = max((m["fiscal_year"] for m in stored), default=None)
    queued: dict[str, Any] = {}
    if stored:
        emit(f"Queuing {ticker} FY{latest_fy} qualitative analysis…")
        queued = plan([ticker], fresh_cfg.ai, paths, years=[latest_fy] if latest_fy else None)

    auto_scored = False
    auto_score_error: str | None = None
    if auto_score and _api_scoring_ready(fresh_cfg) and queued.get("jobs_created", 0) > 0:
        emit(f"Scoring {ticker} FY{latest_fy} with {fresh_cfg.ai.api_model}…")
        try:
            llm_runner.run_direct(fresh_cfg.ai, paths, 1, llm=fresh_cfg.llm)
            auto_scored = True
        except Exception as exc:
            auto_score_error = f"{type(exc).__name__}: {exc}"

    build_output(
        ticker,
        paths,
        output_dir=ROOT / "output",
        web_dir=fresh_cfg.paths.web_data / "analysis",
    )
    write_web_measures(fresh_cfg.paths.web_data / "analysis")
    screener_data.build_screener(fresh_cfg)

    return {
        "ticker": ticker,
        "latest_fiscal_year": latest_fy,
        "filings_downloaded": downloaded,
        "filings_reused_from_cache": reused,
        "sections_parsed": parsed_count,
        "auto_scored": auto_scored,
        "auto_score_error": auto_score_error,
        "stage": 2,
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
    """Remove ``ticker`` from local watchlist and exported web data, preserving cache unless
    ``purge_cache=True``."""
    ticker = ticker.strip().upper()
    config_file = config_path or (ROOT / "config.yaml")
    if ticker not in cfg.universe.tickers:
        raise ValueError(f"Ticker {ticker} is not in watchlist.")
    remaining = [t for t in cfg.universe.tickers if t != ticker]
    save_local_tickers(remaining, config_file)
    fresh_cfg = load_config(config_file)
    fresh_cfg.paths = cfg.paths

    out_dir = output_dir or (ROOT / "output")
    web_ana = web_analysis_dir or (fresh_cfg.paths.web_data / "analysis")
    (fresh_cfg.paths.web_data / "companies" / f"{ticker}.json").unlink(missing_ok=True)
    remove_from_web_index(ticker, fresh_cfg.paths.web_data)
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
    if output_dir is None and web_analysis_dir is None:
        screener_data.build_screener(fresh_cfg)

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
        newest = max(existing, key=lambda m: m["fiscal_year"])
    else:
        newest = max(existing, key=lambda m: m["fiscal_year"])
        targets = [newest] if latest_only else existing
        for meta in targets:
            sections_for(meta, paths)

    latest_fy = newest["fiscal_year"]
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


def backfill_historical_scores(
    cfg: Config,
    paths: Paths,
    tickers: list[str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Queue and optionally score all remaining historical 10-K years."""
    emit = progress or (lambda _msg: None)
    targets = [t.upper() for t in (tickers or cfg.universe.tickers)]
    emit(f"Queuing unscored historical 10-Ks for {len(targets)} companies…")
    queued = plan(targets, cfg.ai, paths)
    waiting = [j for j in list_jobs(paths) if j.get("ticker") in set(targets)]

    gemini_ready = (
        cfg.llm.runner == "gemini_api"
        and bool(os.environ.get("GEMINI_API_KEY"))
        and (cfg.ai.max_api_usd > 0 or cfg.ai.allow_free_tier_gemini)
    )
    openai_ready = cfg.llm.runner == "openai_compatible" and (
        llm_runner.is_local_endpoint(cfg.llm.openai_base_url)
        or (bool(os.environ.get("OPENAI_API_KEY")) and cfg.ai.max_api_usd > 0)
    )
    scored_jobs = 0
    errors: list[str] = []
    mode = "queued"
    if (gemini_ready or openai_ready) and waiting:
        mode = "api"
        for idx, job in enumerate(waiting, 1):
            emit(f"Scoring {job['ticker']} FY{job['fiscal_year']} ({idx}/{len(waiting)})…")
            try:
                llm_runner.run_direct(cfg.ai, paths, 1, llm=cfg.llm)
                build_output(job["ticker"], paths)
                scored_jobs += 1
            except Exception as exc:
                errors.append(f"{job['job_id']}: {exc}")
                break
        write_web_measures()
        screener_data.build_screener(cfg)

    return {
        "mode": mode,
        "tickers": targets,
        "jobs_created": queued.get("jobs_created", 0),
        "jobs_waiting": len(list_jobs(paths)),
        "scored_jobs": scored_jobs,
        "errors": errors,
    }
