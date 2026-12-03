"""Tests for Glaza features: Gemini/OpenAI runner, caching, reports, SQL, server, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from glaza import cache, cli, llm_runner, reports
from glaza.config import (
    AiSettings,
    LlmSettings,
    load_config,
    save_sec_contact_email,
    save_universe_tickers,
)
from glaza.jobs import Paths, plan, sections_for, write_json
from glaza.measures import load_measures
from glaza.server import get_task, spawn_background_task


def _filing_html(year: int) -> bytes:
    fill = " The company operates stores and serves customers globally." * 60
    sec_note = "Security testing is annual." * 40
    return (
        "<html><body>"
        f"<p>Item 1. Business</p><p>We sell goods in {year}.{fill}</p>"
        f"<p>Item 1A. Risk Factors</p><p>We face strong competition from larger rivals.{fill}</p>"
        f"<p>Item 1C. Cybersecurity</p>"
        f"<p>Our CISO reports to the Audit Committee quarterly. {sec_note}</p>"
        f"<p>Item 7. Management's Discussion and Analysis</p>"
        f"<p>Revenue grew strongly.{fill}{fill}</p>"
        "</body></html>"
    ).encode()


def _make_fake_session(response_json: dict):
    calls = []

    class FakeResp:
        status_code = 200

        def json(self):
            return response_json

    class FakeSession:
        def post(self, url, json=None, headers=None, timeout=None):
            calls.append({"url": url, "json": json, "headers": headers})
            return FakeResp()

    return FakeSession(), calls


def test_gemini_schema_conversion_strips_unsupported_keywords():
    s = llm_runner.to_gemini_schema(
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["score"],
            "properties": {
                "score": {"anyOf": [{"type": "integer", "enum": [0, 1]}, {"type": "null"}]}
            },
        }
    )
    assert "additionalProperties" not in s
    assert s["properties"]["score"]["type"] == "integer"
    assert s["properties"]["score"]["nullable"] is True


def test_gemini_api_runner_records_ledger_and_submits(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    write_json(
        paths.cards / "TST.json",
        {"identity": {"name": "Test Co", "filings_cik": 1, "sector": None}, "financials": []},
    )
    html_path = paths.filings / "TST" / "2024" / "doc.htm"
    html_path.parent.mkdir(parents=True)
    html_path.write_bytes(_filing_html(2024))
    write_json(
        paths.filings / "TST" / "2024" / "meta.json",
        {
            "ticker": "TST", "cik": 1, "fiscal_year": 2024, "form": "10-K",
            "accession_number": "0000000001-25-000001", "filing_date": "2025-02-01",
            "report_date": "2024-12-31", "source_url": "https://www.sec.gov/x.htm",
            "document": "doc.htm", "bytes": 100, "sha256": "abc123", "amendments": [],
        },
    )
    ms = [m for m in load_measures() if m.id == "competitive_position"]
    plan(["TST"], AiSettings(), paths, ms)
    answer = {
        "measures": [
            {
                "measure_id": "competitive_position",
                "status": "scored",
                "score": 6,
                "summary": "Faces competition from larger rivals.",
                "confidence": "high",
                "evidence": [
                    {
                        "section_id": "item_1a",
                        "quote": "We face strong competition from larger rivals.",
                    }
                ],
            }
        ]
    }
    sess, calls = _make_fake_session(
        {
            "candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
            "usageMetadata": {"promptTokenCount": 4000, "candidatesTokenCount": 500},
        }
    )
    ai = AiSettings(
        max_api_usd=1.0,
        api_model="gemini-2.5-flash",
        price_input=0.15,
        price_output=0.60,
    )
    reps = llm_runner.run_direct(
        ai, paths, 1, llm=LlmSettings(runner="gemini_api"), session=sess
    )
    assert reps[0]["accepted"] == ["competitive_position"]
    assert "generativelanguage.googleapis.com" in calls[0]["url"]
    assert llm_runner.spent(paths) == pytest.approx(4000 * 0.15 / 1e6 + 500 * 0.60 / 1e6)


def test_local_ollama_openai_compatible_runs_with_zero_budget(tmp_path: Path):
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    write_json(
        paths.cards / "TST.json",
        {"identity": {"name": "Test Co", "filings_cik": 1, "sector": None}, "financials": []},
    )
    html_path = paths.filings / "TST" / "2024" / "doc.htm"
    html_path.parent.mkdir(parents=True)
    html_path.write_bytes(_filing_html(2024))
    write_json(
        paths.filings / "TST" / "2024" / "meta.json",
        {
            "ticker": "TST", "cik": 1, "fiscal_year": 2024, "form": "10-K",
            "accession_number": "0000000001-25-000001", "filing_date": "2025-02-01",
            "report_date": "2024-12-31", "source_url": "https://www.sec.gov/x.htm",
            "document": "doc.htm", "bytes": 100, "sha256": "abc123", "amendments": [],
        },
    )
    ms = [m for m in load_measures() if m.id == "competitive_position"]
    plan(["TST"], AiSettings(), paths, ms)
    answer = {
        "measures": [
            {
                "measure_id": "competitive_position",
                "status": "scored",
                "score": 5,
                "summary": "Strong rivalry.",
                "confidence": "medium",
                "evidence": [
                    {
                        "section_id": "item_1a",
                        "quote": "We face strong competition from larger rivals.",
                    }
                ],
            }
        ]
    }
    sess, calls = _make_fake_session(
        {
            "model": "qwen2.5:14b",
            "choices": [{"message": {"content": json.dumps(answer)}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
        }
    )
    ai = AiSettings(max_api_usd=0, api_model="qwen2.5:14b", price_input=0, price_output=0)
    llm = LlmSettings(runner="openai_compatible", openai_base_url="http://localhost:11434/v1")
    reps = llm_runner.run_direct(ai, paths, 1, llm=llm, session=sess)
    assert reps[0]["accepted"] == ["competitive_position"]
    assert calls[0]["url"] == "http://localhost:11434/v1/chat/completions"
    assert llm_runner.spent(paths) == 0.0


def test_sections_for_skips_reparse_when_sha_matches(tmp_path: Path, monkeypatch):
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    folder = paths.filings / "TST" / "2024"
    folder.mkdir(parents=True)
    (folder / "doc.htm").write_bytes(_filing_html(2024))
    meta = {
        "ticker": "TST", "fiscal_year": 2024, "report_date": "2024-12-31",
        "document": "doc.htm", "sha256": "deadbeef",
    }
    p1 = sections_for(meta, paths)
    assert p1.source_sha256 == "deadbeef"
    from glaza import jobs as jobs_mod

    monkeypatch.setattr(
        jobs_mod,
        "parse_filing",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not reparse")),
    )
    p2 = sections_for(meta, paths)
    assert p2.source_sha256 == "deadbeef"


def test_remove_ticker_preserves_cache_unless_purged(tmp_path: Path):
    cfg_path = tmp_path / "config.yaml"
    from glaza.config import ROOT

    cfg_path.write_text((ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    cfg = load_config(cfg_path)
    cfg.paths.raw = tmp_path / "raw" / "sec"
    cfg.paths.processed = tmp_path / "processed"
    cfg.paths.web_data = tmp_path / "web_data"
    cfg.paths.schema_dir = tmp_path / "schema"
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", cfg.paths.web_data / "companies")
    (paths.filings / "AAPL" / "2025").mkdir(parents=True)
    (paths.filings / "AAPL" / "2025" / "meta.json").write_text("{}")
    (cfg.paths.web_data / "companies").mkdir(parents=True)
    (cfg.paths.web_data / "companies" / "AAPL.json").write_text("{}")

    out_dir = tmp_path / "out"
    web_ana = tmp_path / "web_data" / "analysis"
    res = cache.remove_ticker(
        "AAPL",
        cfg,
        paths,
        config_path=cfg_path,
        purge_cache=False,
        output_dir=out_dir,
        web_analysis_dir=web_ana,
    )
    assert res["cache_preserved"] is True
    assert (paths.filings / "AAPL" / "2025" / "meta.json").exists()
    assert "AAPL" not in load_config(cfg_path).universe.tickers

    save_universe_tickers(["AAPL", "MSFT"], cfg_path)
    cfg2 = load_config(cfg_path)
    cfg2.paths = cfg.paths
    res2 = cache.remove_ticker(
        "AAPL",
        cfg2,
        paths,
        config_path=cfg_path,
        purge_cache=True,
        output_dir=out_dir,
        web_analysis_dir=web_ana,
    )
    assert res2["purged"] is True
    assert not (paths.filings / "AAPL").exists()


def test_reports_markdown_csv_and_sql_query(tmp_path: Path):
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    metric = {
        "value": 100e9,
        "unit": "USD",
        "status": "reported",
        "tag": "Revenues",
        "source_accession": "0000000001-25-000001",
        "note": None,
    }
    ratio = {
        "value": 0.25,
        "unit": "ratio",
        "status": "computed",
        "tag": None,
        "source_accession": None,
        "note": None,
    }
    li_keys = (
        "revenue",
        "cost_of_revenue",
        "gross_profit",
        "operating_income",
        "net_income",
        "eps_basic",
        "eps_diluted",
        "weighted_diluted_shares",
        "total_assets",
        "current_assets",
        "total_liabilities",
        "current_liabilities",
        "equity",
        "equity_incl_nci",
        "cash",
        "long_term_debt",
        "short_term_debt",
        "total_debt",
        "operating_cash_flow",
        "capex",
        "shares_outstanding",
    )
    ra_keys = (
        "gross_margin",
        "operating_margin",
        "net_margin",
        "roe",
        "roa",
        "debt_to_equity",
        "current_ratio",
        "free_cash_flow",
        "revenue_yoy",
        "net_income_yoy",
    )
    li = {k: metric for k in li_keys}
    ra = {k: ratio for k in ra_keys}
    write_json(
        paths.cards / "AAPL.json",
        {
            "identity": {
                "ticker": "AAPL",
                "name": "Apple Inc.",
                "cik": 320193,
                "filings_cik": 320193,
                "sector": "Technology",
                "sic": 3571,
                "sic_description": "Computers",
                "statement_type": "standard",
                "fiscal_year_end": "09-27",
            },
            "financials": [
                {"fiscal_year": 2025, "period_end": "2025-09-27", "line_items": li, "ratios": ra}
            ],
            "checks": [
                {
                    "name": "balance_sheet",
                    "fiscal_year": 2025,
                    "status": "pass",
                    "detail": "gap 0.00%",
                }
            ],
        },
    )
    md = reports.export_markdown_report("AAPL", paths, output_dir=tmp_path / "out")
    assert "Apple Inc. (AAPL)" in md and "balance_sheet" in md
    csv_out = reports.export_csv_financials("AAPL", paths)
    assert "ticker,fiscal_year" in csv_out and "AAPL,2025" in csv_out

    db = tmp_path / "analyst.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE TABLE companies AS SELECT 'AAPL' AS ticker, 'Apple Inc.' AS name")
    out = reports.run_sql_query("SELECT ticker, name FROM companies", db_path=db, fmt="json")
    assert json.loads(out) == [{"ticker": "AAPL", "name": "Apple Inc."}]


def test_background_task_manager_and_cli_parser():
    t = spawn_background_task("unit", lambda: {"ok": True})
    for _ in range(50):
        cur = get_task(t["task_id"])
        if cur["status"] == "done":
            break
    assert cur["status"] == "done" and cur["result"] == {"ok": True}

    def prog_fn(report):
        report("Step 2: doing work")
        return {"stepped": True}

    t2 = spawn_background_task("unit_prog", prog_fn)
    for _ in range(50):
        cur2 = get_task(t2["task_id"])
        if cur2["status"] == "done":
            break
    assert cur2["status"] == "done" and cur2["result"] == {"stepped": True}

    ap = cli.build_parser()
    assert ap.parse_args(["cache"]).cmd == "cache"
    assert ap.parse_args(["add", "NFLX"]).ticker == "NFLX"
    assert ap.parse_args(["query", "SELECT 1"]).sql == "SELECT 1"


def test_add_ticker_progress_and_latest_only_queue(tmp_path: Path, monkeypatch):
    from glaza.config import ROOT

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text((ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    save_universe_tickers([], cfg_path)
    cfg = load_config(cfg_path)
    cfg.paths.raw = tmp_path / "raw" / "sec"
    cfg.paths.processed = tmp_path / "processed"
    cfg.paths.web_data = tmp_path / "web_data"
    cfg.paths.schema_dir = tmp_path / "schema"
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", cfg.paths.web_data / "companies")

    class FakeClient:
        offline = False

        def ticker_map(self, refresh=False):
            return {"TST": {"cik_str": 1, "ticker": "TST", "title": "Test Co"}}

        def submissions(self, cik, min_10k=6, refresh=False):
            return {"cik": 1, "sic": "3571", "name": "Test Co", "tickers": ["TST"]}

        def companyfacts(self, cik, refresh=False):
            return {"facts": {}}

    monkeypatch.setattr(
        cache,
        "resolve_universe",
        lambda c, u: [SimpleNamespace(ticker="TST", cik=1, filings_cik=1)],
    )
    monkeypatch.setattr(cache, "extract_all", lambda c, client=None: None)
    monkeypatch.setattr(cache, "export_all", lambda *a, **k: None)
    monkeypatch.setattr(
        cache,
        "annual_filings",
        lambda sub, cik, n: [
            {"report_date": "2024-12-31", "accession_number": "0000000001-25-000001"},
            {"report_date": "2025-12-31", "accession_number": "0000000001-26-000001"},
        ],
    )
    monkeypatch.setattr(cache, "facts_to_frame", lambda f, tm: None)
    monkeypatch.setattr(cache, "fiscal_year_labels", lambda df: {})

    def fake_store(client, ticker, cik, fy, f, sub, filings_dir):
        folder = filings_dir / ticker / str(fy)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "doc.htm").write_bytes(_filing_html(fy))
        meta = {
            "ticker": ticker,
            "cik": cik,
            "fiscal_year": fy,
            "form": "10-K",
            "accession_number": f["accession_number"],
            "filing_date": f"{fy + 1}-02-01",
            "report_date": f["report_date"],
            "source_url": "https://www.sec.gov/x.htm",
            "document": "doc.htm",
            "bytes": 100,
            "sha256": f"sha{fy}",
            "amendments": [],
        }
        write_json(folder / "meta.json", meta)
        return meta, True

    monkeypatch.setattr(cache, "store_filing", fake_store)
    monkeypatch.setattr(
        cache,
        "build_output",
        lambda t, p, output_dir=None, web_dir=None: write_json(web_dir / f"{t}.json", {}),
    )
    monkeypatch.setattr(cache, "write_web_measures", lambda *a, **k: None)

    events = []
    res = cache.add_ticker(
        "TST",
        cfg,
        FakeClient(),
        paths,
        config_path=cfg_path,
        latest_only_plan=True,
        auto_score=True,
        progress=events.append,
        output_dir=tmp_path / "out",
        web_analysis_dir=tmp_path / "web_data" / "analysis",
    )
    assert res["latest_fiscal_year"] == 2025
    assert res["filings_downloaded"] == 2
    assert res["auto_scored"] is False
    assert res["plan"]["jobs_created"] == 1
    assert any("Downloading & parsing TST FY2025" in m for m in events)
    assert any("Queuing TST FY2025" in m for m in events)


def test_save_sec_contact_email_writes_local_config_and_rejects_bad_email(
    tmp_path: Path, monkeypatch
):
    monkeypatch.delenv("SEC_CONTACT_EMAIL", raising=False)
    from glaza.config import ROOT

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text((ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(ValueError):
        save_sec_contact_email("not-an-email", config_path=cfg_path)

    saved = save_sec_contact_email("analyst@example.com", config_path=cfg_path)
    assert saved == "analyst@example.com"
    loaded = load_config(cfg_path)
    assert loaded.sec.contact_email == "analyst@example.com"
    assert loaded.sec.user_agent().endswith("analyst@example.com")


def test_queue_ticker_for_scoring_reuses_cached_filings(tmp_path: Path):
    cfg = load_config()
    cfg.paths.raw = tmp_path / "raw"
    cfg.paths.processed = tmp_path / "processed"
    cfg.paths.web_data = tmp_path / "web_data"
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    write_json(
        paths.cards / "TST.json",
        {
            "identity": {"name": "Test Co", "filings_cik": 1, "sector": None},
            "financials": [],
        },
    )
    folder = paths.filings / "TST" / "2026"
    folder.mkdir(parents=True)
    (folder / "doc.htm").write_bytes(_filing_html(2026))
    write_json(
        folder / "meta.json",
        {
            "ticker": "TST",
            "cik": 1,
            "fiscal_year": 2026,
            "form": "10-K",
            "accession_number": "0000000001-26-000001",
            "filing_date": "2026-02-01",
            "report_date": "2026-01-31",
            "source_url": "https://www.sec.gov/x.htm",
            "document": "doc.htm",
            "bytes": 100,
            "sha256": "abc123",
            "amendments": [],
        },
    )
    res = cache.queue_ticker_for_scoring(
        "TST",
        cfg,
        client=None,
        paths=paths,
        latest_only=True,
        output_dir=tmp_path / "out",
        web_analysis_dir=tmp_path / "web_data" / "analysis",
    )
    assert res["ticker"] == "TST"
    assert res["fiscal_year"] == 2026
    assert res["filings_reused_from_cache"] == 1
    assert res["plan"]["jobs_created"] == 1
    assert (tmp_path / "web_data" / "analysis" / "TST.json").exists()
