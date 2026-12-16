"""Unified Glaza CLI (`glaza <command>`)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import pandas as pd

from . import backtest, directory, insiders, llm_runner, market, quarterly, risk_diff, screener_data
from .cache import (
    add_ticker,
    backfill_historical_scores,
    cache_status,
    remove_ticker,
)
from .config import ROOT, load_config, load_tag_map
from .export import export_all
from .fetch import SecClient
from .filings import filing_dir, read_meta, store_filing, stored_filings
from .jobs import (
    Paths,
    WrongModelError,
    list_jobs,
    load_verified,
    make_job,
    plan,
    read_json,
    sections_for,
    submit,
)
from .measures import load_measures
from .output import build_output, coverage, write_web_measures
from .pipeline import extract_all
from .prompting import is_disclosable
from .reports import export_csv_financials, export_markdown_report, run_sql_query
from .sections import PARSER_VERSION, load_sections, parse_filing
from .server import serve_site
from .universe import resolve_universe
from .updates import check_for_new_filings

PART_CHARS = 24_000


def prompt_parts(text: str, size: int = PART_CHARS) -> list[str]:
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        if current and len(current) + len(line) > size:
            parts.append(current)
            current = ""
        current += line
    return parts + [current] if current else parts


def cmd_fetch(args) -> int:
    cfg = load_config()
    client = SecClient(
        raw_dir=cfg.paths.raw,
        user_agent=cfg.sec.user_agent(),
        max_requests_per_second=cfg.sec.max_requests_per_second,
        timeout_seconds=cfg.sec.timeout_seconds,
        retries=cfg.sec.retries,
    )
    if args.refresh:
        client.ticker_map(refresh=True)
    companies = resolve_universe(client, cfg.universe)
    if args.tickers:
        wanted = {t.upper() for t in args.tickers}
        companies = [c for c in companies if c.ticker.upper() in wanted]

    def fetch_one(c):
        client.submissions(c.cik, min_10k=cfg.universe.n_fiscal_years + 1, refresh=args.refresh)
        if c.filings_cik != c.cik:
            client.submissions(
                c.filings_cik, min_10k=cfg.universe.n_fiscal_years + 1, refresh=args.refresh
            )
        client.companyfacts(c.filings_cik, refresh=args.refresh)

    failed = {}
    with ThreadPoolExecutor(max_workers=cfg.sec.max_parallel_downloads) as pool:
        futs = {pool.submit(fetch_one, c): c for c in companies}
        for f in as_completed(futs):
            c = futs[f]
            try:
                f.result()
                print(f"[ok] {c.ticker}")
            except Exception as exc:
                failed[c.ticker] = str(exc)
                print(f"[fail] {c.ticker}: {exc}")
    print(f"Network calls: {client.network_calls}")
    return 1 if failed else 0


def cmd_extract(_args) -> int:
    cfg = load_config()
    fin, checks = extract_all(cfg)
    print(f"Extracted {len(fin)} metric rows and {len(checks)} check rows -> {cfg.paths.processed}")
    return 0


def cmd_export(_args) -> int:
    cfg = load_config()
    facts_dir = cfg.paths.raw / "companyfacts"
    newest = max(p.stat().st_mtime for p in facts_dir.glob("*.json"))
    idx = export_all(
        cfg.paths.processed,
        cfg.paths.web_data,
        cfg.paths.schema_dir,
        load_tag_map(),
        date.fromtimestamp(newest),
    )
    print(f"Exported {len(idx.companies)} company cards + index.json to {cfg.paths.web_data}")
    return 0


def cmd_download(args) -> int:
    cfg = load_config()
    client = SecClient(
        cfg.paths.raw,
        cfg.sec.user_agent(),
        cfg.sec.max_requests_per_second,
        cfg.sec.timeout_seconds,
        cfg.sec.retries,
    )
    filings = pd.read_parquet(cfg.paths.processed / "filings.parquet")
    jobs = []
    for co in resolve_universe(client, cfg.universe):
        if args.tickers and co.ticker not in args.tickers:
            continue
        sub = client.submissions(co.filings_cik, min_10k=cfg.universe.n_fiscal_years + 1)
        for f in filings[filings["ticker"] == co.ticker].to_dict("records"):
            if pd.isna(f["fiscal_year"]):
                continue
            jobs.append((co.ticker, co.filings_cik, int(f["fiscal_year"]), f, sub))
    new = kept = failed = 0
    with ThreadPoolExecutor(cfg.sec.max_parallel_downloads) as pool:
        futs = {pool.submit(store_filing, client, *j): j for j in jobs}
        for fut in as_completed(futs):
            t, _, fy, *_ = futs[fut]
            try:
                _, downloaded = fut.result()
                new += downloaded
                kept += not downloaded
            except Exception as exc:
                failed += 1
                print(f"[fail] {t} FY{fy}: {exc}")
    print(f"Filings: {new} downloaded, {kept} cached, {failed} failed")
    return 1 if failed else 0


def cmd_parse(args) -> int:
    cfg = load_config()
    rows = []
    for t in args.tickers or cfg.universe.tickers:
        for meta in stored_filings(t):
            folder = filing_dir(meta["ticker"], meta["fiscal_year"])
            out = folder / "sections.json"
            sha = meta.get("sha256", "")
            parsed = None
            if out.exists() and not args.force:
                candidate = load_sections(out)
                if candidate.parser_version == PARSER_VERSION and (
                    not candidate.source_sha256 or not sha or candidate.source_sha256 == sha
                ):
                    parsed = candidate
            if parsed is None:
                parsed = parse_filing(
                    (folder / meta["document"]).read_bytes(),
                    meta["report_date"],
                    source_sha256=sha,
                )
                out.write_text(parsed.to_json(), encoding="utf-8")
            rows.append(
                {
                    "ticker": t,
                    "fy": meta["fiscal_year"],
                    "period": meta["report_date"],
                    **{k.replace("item_", ""): s.chars // 1000 for k, s in parsed.sections.items()},
                    "issues": "; ".join(parsed.issues),
                }
            )
    df = pd.DataFrame(rows)
    if not df.empty:
        keep = [
            "ticker",
            "fy",
            "period",
            "1",
            "1a",
            "1c",
            "2",
            "3",
            "7",
            "7a",
            "9a",
            "10",
            "issues",
        ]
        cols = [c for c in keep if c in df]
        df = df[cols]
        cfg.paths.processed.mkdir(parents=True, exist_ok=True)
        df.to_csv(cfg.paths.processed / "sections_report.csv", index=False)
    print(f"Parsed {len(df)} filings.")
    return 0


def cmd_add(args) -> int:
    cfg, paths = load_config(), Paths()
    client = SecClient(
        cfg.paths.raw,
        cfg.sec.user_agent(),
        cfg.sec.max_requests_per_second,
        cfg.sec.timeout_seconds,
        cfg.sec.retries,
    )
    res = add_ticker(
        args.ticker,
        cfg,
        client,
        paths,
        download_filings=not args.no_download,
    )
    print(json.dumps(res, indent=2))
    return 0


def cmd_remove(args) -> int:
    cfg, paths = load_config(), Paths()
    res = remove_ticker(args.ticker, cfg, paths, purge_cache=args.purge_cache)
    print(json.dumps(res, indent=2))
    return 0


def cmd_cache(_args) -> int:
    cfg, paths = load_config(), Paths()
    print(json.dumps(cache_status(cfg, paths), indent=2))
    return 0


def cmd_score(args) -> int:
    cfg, paths = load_config(), Paths()
    tickers = cfg.universe.tickers
    cmd = args.score_cmd

    if cmd == "plan":
        ms = load_measures()
        if args.measures:
            ms = [m for m in ms if m.id in args.measures]
        print(json.dumps(plan(args.tickers or tickers, cfg.ai, paths, ms, args.years), indent=1))
    elif cmd == "status":
        jobs = list_jobs(paths)
        done = len(list(paths.done.glob("*.json"))) if paths.done.exists() else 0
        print(
            f"{len(jobs)} jobs waiting, {sum(len(j['measure_ids']) for j in jobs)} measures "
            f"in them, {done} jobs finished"
        )
    elif cmd == "next":
        if cfg.ai.scoring_model:
            print(f"ONLY {cfg.ai.scoring_model} may answer. If you are another model, stop now.")
        jobs = list_jobs(paths)[: args.n]
        for j in jobs:
            text = (paths.jobs / f"{j['job_id']}.prompt.md").read_text(encoding="utf-8")
            print(
                f"JOB {j['job_id']}\n"
                f"  read:  glaza score show {j['job_id']} --part N   "
                f"(N = 1 to {len(prompt_parts(text))}, read all)\n"
                f"  write: data/scoring/results/{j['job_id']}.json\n"
                f"  then:  glaza score submit {j['job_id']} --model <your model id>"
            )
        if not jobs:
            print("NO JOBS WAITING")
    elif cmd == "show":
        parts = prompt_parts((paths.jobs / f"{args.job_id}.prompt.md").read_text(encoding="utf-8"))
        if not 1 <= args.part <= len(parts):
            print(f"part must be 1 to {len(parts)}")
            return 1
        print(f"=== PART {args.part} OF {len(parts)} ===")
        print(parts[args.part - 1], end="")
        print(f"\n=== END OF PART {args.part} OF {len(parts)} ===")
    elif cmd == "submit":
        path = paths.scoring / "results" / f"{args.job_id}.json"
        try:
            answer = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"NOT VALID JSON: {exc}. Fix {path} and submit again (no attempt is used).")
            return 1
        try:
            report = submit(args.job_id, answer, args.model, args.runner, cfg.ai, paths)
        except WrongModelError as exc:
            print("WRONG MODEL:", exc)
            return 3
        build_output(args.job_id.split("_")[0], paths)
        print(json.dumps(report, indent=1, ensure_ascii=False))
    elif cmd == "repeat":
        meta = read_meta(args.ticker.upper(), args.year)
        if not meta:
            print(f"No stored filing for {args.ticker} FY{args.year}")
            return 1
        parsed = sections_for(meta, paths)
        ms = [m for m in load_measures() if is_disclosable(m, parsed)[0] and not m.prompt_file]
        print(make_job(meta, ms, cfg.ai, paths, "repeat", run=args.run)["job_id"])
    elif cmd == "repeat-report":
        files = sorted(paths.repeat.glob("*.json")) if paths.repeat.exists() else []
        diffs = []
        for f in files:
            data = read_json(f)
            job = data["job"]
            first = load_verified(job["ticker"], job["fiscal_year"], paths)
            for mid, r in data["results"].items():
                a1, b1 = first.get(mid), r
                if a1 and a1["status"] == "scored" and b1["status"] == "scored":
                    diffs.append(abs(a1["score"] - b1["score"]))
                    if diffs[-1] > 1:
                        print(
                            f"  OUTSIDE +/-1: {f.stem} {mid}: {a1['score']} ({a1['model']}) "
                            f"vs {b1['score']} ({b1['model']})"
                        )
                elif a1 and a1["status"] != b1["status"]:
                    print(f"  STATUS DIFFERS: {f.stem} {mid}: {a1['status']} vs {b1['status']}")
        if diffs:
            within = sum(d <= 1 for d in diffs)
            print(
                f"{len(files)} repeat runs, {len(diffs)} scores compared: {within} within 1 "
                f"point ({within / len(diffs):.0%}), largest difference {max(diffs)}"
            )
        else:
            print("No repeat run has been answered yet.")
    elif cmd == "build":
        for t in tickers:
            build_output(t, paths)
        write_web_measures()
        screener_data.build_screener(cfg)
        print(f"{len(tickers)} files valid against the schema and saved in output/")
    elif cmd == "report":
        c = coverage(tickers)
        total = sum(v for k, v in c.items() if k != "company_years")
        print(f"company-years: {c.get('company_years', 0)}   measures: {total}")
        for k in ("scored", "not_disclosed", "needs_review", "pending"):
            print(f"  {k:14s} {c.get(k, 0)}")
        spent_usd = llm_runner.spent(paths)
        print(f"jobs waiting: {len(list_jobs(paths))}   API cost so far: ${spent_usd:.2f}")
        rejected = 0
        for f in paths.done.glob("*.json") if paths.done.exists() else []:
            rejected += len(read_json(f)["report"]["rejected"])
        print(f"measure answers rejected by the evidence check: {rejected}")
    elif cmd == "estimate":
        jobs = list_jobs(paths)
        est = llm_runner.estimate(jobs, cfg.ai, batch=False)
        print(f"standard  {len(jobs)} jobs: about ${est:.4f}")
        print(f"approved budget: ${cfg.ai.max_api_usd:.2f}")
    elif cmd == "run-api":
        try:
            reports = llm_runner.run_direct(cfg.ai, paths, args.n, llm=cfg.llm)
            for rep in reports:
                build_output(rep["job_id"].split("_")[0], paths)
            print(json.dumps(reports, indent=1))
        except llm_runner.BudgetError as exc:
            print("BLOCKED:", exc)
            return 2
    elif cmd == "backfill":
        res = backfill_historical_scores(cfg, paths, tickers=args.tickers)
        print(json.dumps(res, indent=1))
    return 0


def cmd_update(args) -> int:
    cfg = load_config()
    client = SecClient(
        cfg.paths.raw,
        cfg.sec.user_agent(),
        cfg.sec.max_requests_per_second,
        cfg.sec.timeout_seconds,
        cfg.sec.retries,
    )
    r = check_for_new_filings(cfg, client, args.tickers, apply=not args.dry_run)
    for name in ("found", "downloaded", "amended", "attention", "failed"):
        for line in getattr(r, name):
            print(f"{name:11s} {line}")
    print(
        f"checked {len(r.skipped) + len(r.found)} companies: {len(r.skipped)} up to date, "
        f"{len(r.found)} new, {len(r.downloaded)} downloaded, {len(r.failed)} failed, "
        f"{r.queued_measures} measures queued"
    )
    return 1 if r.failed else 0


def cmd_report(args) -> int:
    paths = Paths()
    if args.format == "csv":
        content = export_csv_financials(args.ticker, paths)
    else:
        content = export_markdown_report(args.ticker, paths, output_dir=ROOT / "output")
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        print(f"Saved report -> {out_path}")
    else:
        print(content)
    return 0


def cmd_query(args) -> int:
    print(run_sql_query(args.sql, fmt=args.format))
    return 0


def cmd_serve(args) -> int:
    serve_site(port=args.port, read_only=args.read_only)
    return 0


def cmd_market(args) -> int:
    cfg = load_config()
    res = market.refresh_all_market(cfg, tickers=args.tickers, refresh=args.refresh)
    screener_data.build_screener(cfg)
    print(f"Market quotes: {len(res['companies'])} updated, {len(res['errors'])} errors")
    return 0


def cmd_quarterly(args) -> int:
    cfg = load_config()
    res = quarterly.export_all_quarterly(cfg, tickers=args.tickers)
    screener_data.build_screener(cfg)
    print(f"Quarterly 10-Q: {res['companies_exported']} companies exported")
    return 0


def cmd_insiders(args) -> int:
    cfg = load_config()
    res = insiders.export_all_insiders(cfg, tickers=args.tickers)
    screener_data.build_screener(cfg)
    print(
        f"Form 4 insiders: {res['companies_exported']} companies exported "
        f"({res['xml_fetched']} XML filings parsed)"
    )
    return 0


def cmd_diff(args) -> int:
    cfg = load_config()
    res = risk_diff.export_all_diffs(cfg, Paths(), tickers=args.tickers)
    screener_data.build_screener(cfg)
    print(f"YoY 10-K diffs: {res['companies_diffed']} companies exported")
    return 0


def cmd_screener_build(_args) -> int:
    cfg = load_config()
    res = screener_data.build_screener(cfg)
    print(f"Screener dataset: {res['count']} companies saved to web/data/screener.json")
    return 0


def cmd_directory_build(args) -> int:
    cfg = load_config()
    res = directory.export_sec_directory(cfg, refresh=args.refresh)
    print(f"SEC directory: {res['count']} US tickers saved to {res['path']}")
    return 0


def cmd_backtest(args) -> int:
    cfg = load_config()
    res = backtest.export_backtest(
        cfg,
        Paths(),
        refresh=args.refresh,
        top_n=args.top_n,
        rebalance=args.rebalance,
        cost_bps=args.cost_bps,
    )
    payload = res["payload"]
    cfg_info = payload["config"]
    print(
        f"Backtest exported to {res['path']} "
        f"({cfg_info['universe_tickers']} tickers, {cfg_info['total_filings']} filings)"
    )
    for suite_key in ("suite_2y_ai", "suite_5y"):
        suite = payload[suite_key]
        m = suite["meta"]
        print(
            f"\n[{suite['title']}] {m['start_date']} -> {m['end_date']} "
            f"(n={m['n_tickers']} tickers, {m['n_filings']} filings)"
        )
        for st in suite["strategies"]:
            mt = st["metrics"]
            sp = mt["sharpe"]
            print(
                f"  - {st['label']}: Total={mt['total_return'] * 100:+.1f}% | "
                f"CAGR={mt['cagr'] * 100:+.1f}% | Vol={mt['annualized_vol'] * 100:.1f}% | "
                f"Sharpe={sp if sp is not None else '—'} | MaxDD={mt['max_drawdown'] * 100:.1f}%"
            )
    es = payload["event_study"]
    ic = es["composite_ic"]
    print(
        f"\n[Event Study] {es['n_events']} scored filings | Composite IC: "
        f"30D={ic['30d']['ic']} 90D={ic['90d']['ic']} 180D={ic['180d']['ic']}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="glaza",
        description="Glaza — Eyes on every SEC 10-K filing",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="Download SEC submissions & companyfacts (cached)")
    p.add_argument("--tickers", nargs="*")
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("extract", help="Extract XBRL financials, ratios, checks & DuckDB")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("export", help="Export website company cards, index.json & schemas")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("download", help="Download raw 10-K HTML documents (cached)")
    p.add_argument("--tickers", nargs="*")
    p.set_defaults(func=cmd_download)

    p = sub.add_parser("parse", help="Parse stored 10-K HTML files into sections.json")
    p.add_argument("--tickers", nargs="*")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("add", help="Add any US public 10-K ticker to Glaza")
    p.add_argument("ticker")
    p.add_argument("--no-download", action="store_true")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("remove", help="Remove a ticker (preserves cached SEC files by default)")
    p.add_argument("ticker")
    p.add_argument("--purge-cache", action="store_true")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("cache", help="Inspect cached SEC filings & disk usage")
    p.set_defaults(func=cmd_cache)

    sc = sub.add_parser("score", help="Manage and run V2 qualitative AI scoring jobs")
    sc_sub = sc.add_subparsers(dest="score_cmd", required=True)
    p = sc_sub.add_parser("plan")
    p.add_argument("--tickers", nargs="*")
    p.add_argument("--years", nargs="*", type=int)
    p.add_argument("--measures", nargs="*")
    sc_sub.add_parser("status")
    p = sc_sub.add_parser("next")
    p.add_argument("-n", type=int, default=1)
    p = sc_sub.add_parser("show")
    p.add_argument("job_id")
    p.add_argument("--part", type=int, default=1)
    p = sc_sub.add_parser("submit")
    p.add_argument("job_id")
    p.add_argument("--model", required=True)
    p.add_argument(
        "--runner",
        default="antigravity_scheduled",
        choices=["antigravity_scheduled", "antigravity_session"],
    )
    p = sc_sub.add_parser("repeat")
    p.add_argument("ticker")
    p.add_argument("year", type=int)
    p.add_argument("--run", type=int, default=2)
    for name in ("build", "report", "estimate", "repeat-report"):
        sc_sub.add_parser(name)
    p = sc_sub.add_parser("run-api")
    p.add_argument("-n", type=int, default=1)
    p = sc_sub.add_parser("backfill")
    p.add_argument("--tickers", nargs="*")
    sc.set_defaults(func=cmd_score)

    p = sub.add_parser("update", help="Check EDGAR for new 10-Ks and 10-K/A amendments")
    p.add_argument("--tickers", nargs="*")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("report", help="Export Markdown dossier or CSV financials for a ticker")
    p.add_argument("ticker")
    p.add_argument("--format", choices=["md", "csv"], default="md")
    p.add_argument("--out", help="Optional output file path")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("query", help="Run read-only SQL against analyst.duckdb")
    p.add_argument("sql")
    p.add_argument("--format", choices=["table", "csv", "json"], default="table")
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("serve", help="Start the local Glaza web server")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--read-only", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("market", help="Fetch & cache yfinance quotes, 1Y history & multiples")
    p.add_argument("--tickers", nargs="*")
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_market)

    p = sub.add_parser("quarterly", help="Export 8-quarter 10-Q XBRL series per company")
    p.add_argument("--tickers", nargs="*")
    p.set_defaults(func=cmd_quarterly)

    p = sub.add_parser("insiders", help="Parse SEC Form 4 insider buying/selling activity")
    p.add_argument("--tickers", nargs="*")
    p.set_defaults(func=cmd_insiders)

    p = sub.add_parser("diff", help="Compute YoY Item 1A & Item 7 10-K paragraph diffs")
    p.add_argument("--tickers", nargs="*")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("screener-build", help="Rebuild unified web/data/screener.json")
    p.set_defaults(func=cmd_screener_build)

    p = sub.add_parser("directory-build", help="Export full SEC company_tickers.json directory")
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_directory_build)

    p = sub.add_parser(
        "backtest", help="Run zero-lookahead factor & AI backtest and export web/data/backtest.json"
    )
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--top-n", type=int, default=8)
    p.add_argument("--rebalance", choices=["quarterly", "monthly"], default="quarterly")
    p.add_argument("--cost-bps", type=float, default=10.0)
    p.set_defaults(func=cmd_backtest)

    return ap


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)
