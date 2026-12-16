"""Glaza local web server + non-blocking JSON API on http://127.0.0.1:8000."""

from __future__ import annotations

import argparse
import functools
import inspect
import json
import threading
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import backtest, chat, directory, insiders, market, screener_data
from .cache import (
    add_ticker,
    backfill_historical_scores,
    cache_status,
    load_ticker_stage1,
    load_ticker_stage2,
    queue_ticker_for_scoring,
    remove_ticker,
)
from .config import (
    ROOT,
    load_config,
    local_settings_summary,
    save_local_settings,
    save_sec_contact_email,
)
from .fetch import SecClient
from .filings import filing_dir, stored_filings
from .jobs import Paths, list_jobs, now, read_json
from .llm_runner import spent
from .measure_lab import LabError, activate, as_json, draft, start_test, test_status
from .measures import SECTION_IDS, load_measures, set_enabled
from .output import OUTPUT, coverage, write_web_measures
from .sections import load_sections
from .updates import check_for_new_filings

WEB = ROOT / "web"
MAX_BODY = 200_000
WRITE_LOCK = threading.Lock()
TASKS_LOCK = threading.Lock()
TASKS: dict[str, dict[str, Any]] = {}


def spawn_background_task(name: str, fn) -> dict[str, Any]:
    """Launch ``fn()`` or ``fn(progress_cb)`` in a daemon thread and return a task handle."""
    task_id = f"{name}-{uuid.uuid4().hex[:8]}"
    entry: dict[str, Any] = {
        "task_id": task_id,
        "name": name,
        "status": "running",
        "progress": "Starting…",
        "started_at": now(),
        "finished_at": None,
        "result": None,
        "error": None,
    }
    with TASKS_LOCK:
        TASKS[task_id] = entry

    def report_progress(message: str) -> None:
        with TASKS_LOCK:
            if task_id in TASKS:
                TASKS[task_id]["progress"] = message

    accepts_progress = len(inspect.signature(fn).parameters) >= 1

    def runner() -> None:
        try:
            with WRITE_LOCK:
                res = fn(report_progress) if accepts_progress else fn()
            with TASKS_LOCK:
                TASKS[task_id].update(
                    {
                        "status": "done",
                        "progress": "Complete",
                        "finished_at": now(),
                        "result": res,
                    }
                )
        except Exception as exc:
            with TASKS_LOCK:
                TASKS[task_id].update(
                    {
                        "status": "error",
                        "progress": "Failed",
                        "finished_at": now(),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

    threading.Thread(target=runner, daemon=True).start()
    return dict(entry)


def get_task(task_id: str) -> dict[str, Any] | None:
    with TASKS_LOCK:
        t = TASKS.get(task_id)
        return dict(t) if t else None


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:
        if "/api/" in (self.path or ""):
            super().log_message(fmt, *args)

    def reply(self, data: Any, status: int = 200) -> None:
        body = as_json(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self) -> bool:
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in allowed and (
            origin is None or origin in {f"http://{h}" for h in allowed}
        )

    def do_GET(self) -> None:
        if not self.path.startswith("/api/"):
            super().do_GET()
            return
        if not self.local():
            self.reply({"error": "forbidden"}, 403)
            return
        cfg, paths = load_config(), Paths()
        parsed_url = urlsplit(self.path)
        route_path = parsed_url.path
        try:
            if route_path == "/api/search":
                qs = parse_qs(parsed_url.query)
                q = (qs.get("q") or [""])[0]
                limit = max(1, min(30, int((qs.get("limit") or ["12"])[0])))
                hits = directory.search_directory(
                    q, cfg, loaded_tickers=set(cfg.universe.tickers), limit=limit
                )
                self.reply({"query": q, "results": hits})
            elif route_path == "/api/status":
                sec_dir_file = cfg.paths.web_data / "sec_directory.json"
                sec_dir_count = (
                    int(read_json(sec_dir_file).get("count", 0)) if sec_dir_file.exists() else 0
                )
                scored_cos = 0
                for t in cfg.universe.tickers:
                    p = OUTPUT / f"{t}.json"
                    if not p.exists():
                        continue
                    doc = read_json(p)
                    if any(
                        m.get("status") == "scored"
                        for f in doc.get("filings", [])
                        for m in ((f.get("ai_analysis") or {}).get("measures") or [])
                    ):
                        scored_cos += 1
                self.reply(
                    {
                        "api_version": 4,
                        "runner": cfg.llm.runner,
                        "scoring_model": cfg.ai.scoring_model or cfg.ai.api_model,
                        "jobs_waiting": len(list_jobs(paths)),
                        "queued_tickers": sorted(
                            {j["ticker"] for j in list_jobs(paths) if j.get("kind") == "score"}
                        ),
                        "coverage": coverage(cfg.universe.tickers),
                        "companies_total": len(cfg.universe.tickers),
                        "companies_scored": scored_cos,
                        "sec_directory_count": sec_dir_count,
                        "api_spent_usd": spent(paths),
                        "api_budget_usd": cfg.ai.max_api_usd,
                        "tickers": cfg.universe.tickers,
                        "sections": SECTION_IDS,
                        "cache": cache_status(cfg, paths),
                        **local_settings_summary(cfg),
                    }
                )
            elif route_path == "/api/cache":
                self.reply(cache_status(cfg, paths))
            elif self.path == "/api/measures":
                self.reply(
                    {
                        "measures": [
                            m.model_dump(mode="json") for m in load_measures(include_disabled=True)
                        ]
                    }
                )
            elif self.path.startswith("/api/measures/test/"):
                self.reply(test_status(self.path.rsplit("/", 1)[1], paths))
            elif self.path.startswith("/api/tasks/"):
                tid = self.path.rsplit("/", 1)[1]
                task = get_task(tid)
                if task is None:
                    self.reply({"error": f"Unknown task {tid}"}, 404)
                else:
                    self.reply(task)
            elif self.path.startswith("/api/section/"):
                parts = self.path.split("/")
                if len(parts) != 6:
                    self.reply({"error": "invalid section path"}, 400)
                    return
                _, _, _, ticker, year_s, section_id = parts
                sec_file = filing_dir(ticker.upper(), int(year_s), paths.filings) / "sections.json"
                if not sec_file.exists():
                    self.reply({"error": "parsed filing sections not on disk"}, 404)
                    return
                parsed = load_sections(sec_file)
                sec = parsed.sections.get(section_id)
                if sec is None:
                    self.reply({"error": f"section {section_id} not found"}, 404)
                    return
                paragraphs = [
                    sec.text[p["start"] : p["end"]] for p in sec.paragraphs
                ] or sec.text.split("\n")
                self.reply(
                    {
                        "ticker": ticker.upper(),
                        "fiscal_year": int(year_s),
                        "section_id": section_id,
                        "title": sec.title,
                        "text": sec.text,
                        "paragraphs": paragraphs,
                    }
                )
            else:
                self.reply({"error": "not found"}, 404)
        except (LabError, ValueError) as exc:
            self.reply({"error": str(exc)}, 400)

    def do_POST(self) -> None:
        if (
            not self.local()
            or self.headers.get("Origin") is None
            or not (self.headers.get("Content-Type") or "").startswith("application/json")
        ):
            self.reply({"error": "forbidden"}, 403)
            return
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            self.reply({"error": "request too large"}, 413)
            return
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.reply({"error": "body must be a JSON object"}, 400)
            return
        cfg, paths = load_config(), Paths()
        try:
            if self.path == "/api/settings/sec-email":
                saved = save_sec_contact_email(str(body.get("email") or ""))
                self.reply({"sec_email_configured": True, "sec_contact_email": saved})
                return
            if self.path == "/api/settings/local":
                summary = save_local_settings(body)
                self.reply(summary)
                return
            if self.path == "/api/chat":
                tickers_raw = body.get("tickers")
                tickers = [str(t).strip().upper() for t in tickers_raw] if tickers_raw else None
                res = chat.answer_question(
                    question=str(body.get("question") or ""),
                    tickers=tickers,
                    mode=str(body.get("mode") or "research"),
                    cfg=cfg,
                    paths=paths,
                    provider=str(body.get("provider") or "auto"),
                    history=body.get("history") or [],
                )
                self.reply(res)
                return
            if self.path == "/api/backtest/run":
                suite = str(body.get("suite") or "2y")
                if suite not in ("2y", "5y"):
                    suite = "2y"
                top_n = max(2, min(25, int(body.get("top_n") or 8)))
                rebalance = str(body.get("rebalance") or "quarterly")
                if rebalance not in ("quarterly", "monthly"):
                    rebalance = "quarterly"
                cost_bps = max(
                    0.0,
                    min(
                        100.0,
                        float(body.get("cost_bps") if body.get("cost_bps") is not None else 10.0),
                    ),
                )
                raw_w = body.get("weights") if isinstance(body.get("weights"), dict) else {}
                weights = {
                    k: max(0.0, float(raw_w.get(k, d)))
                    for k, d in (("ai", 0.5), ("quality", 0.3), ("growth", 0.0), ("value", 0.2))
                }
                res = backtest.run_custom_simulation(
                    cfg,
                    paths,
                    suite=suite,
                    top_n=top_n,
                    rebalance=rebalance,
                    cost_bps=cost_bps,
                    weights=weights,
                )
                self.reply(res)
                return
            if self.path == "/api/market/refresh":
                tickers_raw = body.get("tickers")
                tickers = [str(t).strip().upper() for t in tickers_raw] if tickers_raw else None

                def run_market(progress):
                    progress("Fetching latest market prices & multiples…")
                    res = market.refresh_all_market(cfg, tickers=tickers, refresh=True)
                    screener_data.build_screener(cfg)
                    return {"updated": len(res["companies"]), "errors": res["errors"]}

                self.reply(spawn_background_task("market_refresh", run_market), 202)
                return
            if self.path == "/api/insiders/refresh":
                tickers_raw = body.get("tickers")
                tickers = [str(t).strip().upper() for t in tickers_raw] if tickers_raw else None

                def run_insiders(progress):
                    progress("Fetching & parsing SEC Form 4 XML filings…")
                    res = insiders.export_all_insiders(cfg, tickers=tickers)
                    screener_data.build_screener(cfg)
                    return res

                self.reply(spawn_background_task("insiders_refresh", run_insiders), 202)
                return
            if self.path == "/api/score/backfill":
                tickers_raw = body.get("tickers")
                tickers = [str(t).strip().upper() for t in tickers_raw] if tickers_raw else None
                task = spawn_background_task(
                    "backfill_scores",
                    lambda progress: backfill_historical_scores(
                        cfg, paths, tickers=tickers, progress=progress
                    ),
                )
                self.reply(task, 202)
                return
            if body.get("contact_email"):
                save_sec_contact_email(str(body["contact_email"]))
                cfg = load_config()
            if self.path == "/api/updates":
                client = SecClient(
                    cfg.paths.raw,
                    cfg.sec.user_agent(),
                    cfg.sec.max_requests_per_second,
                    cfg.sec.timeout_seconds,
                    cfg.sec.retries,
                )
                task = spawn_background_task(
                    "updates", lambda: check_for_new_filings(cfg, client).__dict__
                )
                self.reply(task, 202)
                return
            if self.path == "/api/tickers/load":
                ticker = str(body.get("ticker") or "").strip().upper()
                if not ticker:
                    raise LabError("Ticker is required.")
                client = SecClient(
                    cfg.paths.raw,
                    cfg.sec.user_agent(),
                    cfg.sec.max_requests_per_second,
                    cfg.sec.timeout_seconds,
                    cfg.sec.retries,
                )

                def run_progressive(progress):
                    s1 = load_ticker_stage1(ticker, cfg, client, paths, progress=progress)
                    s2_task = spawn_background_task(
                        f"load2_{ticker}",
                        lambda p2: load_ticker_stage2(ticker, cfg, client, paths, progress=p2),
                    )
                    return {**s1, "stage2_task_id": s2_task["task_id"]}

                task = spawn_background_task(f"load_{ticker}", run_progressive)
                self.reply(task, 202)
                return
            if self.path == "/api/tickers/add":
                ticker = str(body.get("ticker") or "").strip().upper()
                if not ticker:
                    raise LabError("Ticker is required.")
                client = SecClient(
                    cfg.paths.raw,
                    cfg.sec.user_agent(),
                    cfg.sec.max_requests_per_second,
                    cfg.sec.timeout_seconds,
                    cfg.sec.retries,
                )
                task = spawn_background_task(
                    f"add_{ticker}",
                    lambda progress: add_ticker(ticker, cfg, client, paths, progress=progress),
                )
                self.reply(task, 202)
                return
            if self.path == "/api/tickers/queue":
                ticker = str(body.get("ticker") or "").strip().upper()
                if not ticker:
                    raise LabError("Ticker is required.")
                has_cached = bool(stored_filings(ticker, paths.filings))
                client = (
                    None
                    if has_cached
                    else SecClient(
                        cfg.paths.raw,
                        cfg.sec.user_agent(),
                        cfg.sec.max_requests_per_second,
                        cfg.sec.timeout_seconds,
                        cfg.sec.retries,
                    )
                )
                task = spawn_background_task(
                    f"queue_{ticker}",
                    lambda: queue_ticker_for_scoring(ticker, cfg, client, paths),
                )
                self.reply(task, 202)
                return
            with WRITE_LOCK:
                self.reply(self.route(body, cfg, paths))
        except (LabError, ValueError) as exc:
            self.reply({"error": str(exc)}, 400)
        except KeyError as exc:
            self.reply({"error": f"missing or unknown: {exc}"}, 400)
        except SystemExit as exc:
            self.reply({"error": str(exc)}, 400)
        except Exception as exc:
            self.log_error("%s", exc)
            self.reply({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def route(self, body: dict, cfg, paths: Paths):
        if self.path == "/api/measures/draft":
            return draft(body["form"], cfg)
        if self.path == "/api/measures/test":
            return start_test(
                body["form"], body["prompt"], body["ticker"], int(body["year"]), cfg, paths
            )
        if self.path == "/api/measures/activate":
            return activate(body["id"], cfg, paths)
        if self.path == "/api/measures/enabled":
            set_enabled(body["id"], bool(body["enabled"]))
            write_web_measures()
            return {"id": body["id"], "enabled": bool(body["enabled"])}
        if self.path == "/api/tickers/remove":
            ticker = str(body.get("ticker") or "").strip().upper()
            purge = bool(body.get("purge_cache", False))
            return remove_ticker(ticker, cfg, paths, purge_cache=purge)
        raise LabError("unknown action")


def serve_site(port: int = 8000, read_only: bool = False, web_dir: Path = WEB) -> None:
    cls = SimpleHTTPRequestHandler if read_only else Handler
    handler = functools.partial(cls, directory=str(web_dir))
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        mode = "read-only" if read_only else "with local API"
        print(f"Glaza serving {mode} at http://127.0.0.1:{port}  (Ctrl+C to stop)")
        server.serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(description="Glaza website with local API")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--read-only", action="store_true")
    a = ap.parse_args()
    serve_site(port=a.port, read_only=a.read_only)
