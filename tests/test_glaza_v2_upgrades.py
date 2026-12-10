"""Unit tests for Glaza v2.0 upgrades: .env settings, market, quarterly, Form 4, diffs, chat."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pandas as pd
import pytest

from glaza import chat, config, insiders, llm_runner, market, quarterly, risk_diff, screener_data
from glaza.jobs import Paths, write_json
from glaza.sections import PARSER_VERSION, ParsedFiling, Section


class _Resp:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class _SeqSession:
    def __init__(self, handlers):
        self.handlers = handlers
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        return self.handlers(url, json, headers)


def test_dotenv_loader_and_save_local_settings(tmp_path: Path, monkeypatch):
    cfg_src = (Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8")
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(cfg_src, encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    summary = config.save_local_settings(
        {
            "contact_email": "analyst@example.com",
            "runner": "gemini_api",
            "fallback_runner": "openai_compatible",
            "allow_free_tier_gemini": True,
            "max_api_usd": 0.0,
            "gemini_api_key": "AIzaSecret123456",
            "openai_api_key": "sk-proj-abc9876",
        },
        config_path=cfg_file,
    )
    assert summary["sec_email_configured"] is True
    assert summary["sec_contact_email"] == "analyst@example.com"
    assert summary["gemini_key_configured"] is True
    assert summary["gemini_key_hint"] == "••••3456"
    assert summary["openai_key_hint"] == "••••9876"
    assert "AIzaSecret123456" not in json.dumps(summary)
    assert "sk-proj-abc9876" not in json.dumps(summary)

    env_path = tmp_path / ".env"
    assert env_path.exists()
    mode = stat.S_IMODE(env_path.stat().st_mode)
    assert mode == 0o600

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    loaded = config.load_config(cfg_file)
    assert loaded.ai.allow_free_tier_gemini is True
    assert loaded.llm.fallback_runner == "openai_compatible"
    assert os.environ.get("GEMINI_API_KEY") == "AIzaSecret123456"


def test_free_tier_gemini_budget_gate(tmp_path: Path):
    paths = Paths(tmp_path)
    blocked_ai = config.AiSettings(max_api_usd=0.0, allow_free_tier_gemini=False)
    with pytest.raises(llm_runner.BudgetError):
        llm_runner.check_budget(0.05, blocked_ai, paths, runner="gemini_api")

    free_ai = config.AiSettings(max_api_usd=0.0, allow_free_tier_gemini=True)
    llm_runner.check_budget(0.05, free_ai, paths, runner="gemini_api")


def test_market_quote_and_glaza_multiples(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(market, "ROOT", tmp_path)
    cards = tmp_path / "web" / "data" / "companies"
    cards.mkdir(parents=True)
    write_json(
        cards / "ACME.json",
        {
            "identity": {"ticker": "ACME", "statement_type": "standard"},
            "financials": [
                {
                    "fiscal_year": 2025,
                    "line_items": {
                        "net_income": {"value": 100.0, "status": "reported"},
                        "cash": {"value": 50.0, "status": "reported"},
                        "total_debt": {"value": 25.0, "status": "reported"},
                    },
                    "ratios": {"free_cash_flow": {"value": 120.0, "status": "computed"}},
                }
            ],
        },
    )
    write_json(
        cards / "BANK.json",
        {
            "identity": {"ticker": "BANK", "statement_type": "bank"},
            "financials": [
                {
                    "fiscal_year": 2025,
                    "line_items": {"net_income": {"value": 80.0, "status": "reported"}},
                    "ratios": {"free_cash_flow": {"value": None, "status": "not_meaningful"}},
                }
            ],
        },
    )

    class FakeTicker:
        def __init__(self, t):
            self.t = t
            self.info = {
                "currentPrice": 50.0,
                "previousClose": 48.0,
                "marketCap": 2000.0,
                "trailingPE": 21.0,
                "dividendYield": 1.2,
                "fiftyTwoWeekHigh": 60.0,
                "fiftyTwoWeekLow": 35.0,
            }

        def history(self, period="1y", interval="1wk"):
            return pd.DataFrame(
                {"Close": [42.0, 50.0]},
                index=pd.to_datetime(["2025-01-01", "2026-01-01"]),
            )

    cfg = config.load_config()
    cfg.paths.web_data = tmp_path / "web" / "data"
    res = market.refresh_all_market(
        cfg, tickers=["ACME", "BANK"], refresh=True, yf_ticker_factory=FakeTicker
    )
    acme = res["companies"]["ACME"]
    assert acme["price"] == 50.0
    assert acme["glaza_pe"] == 20.0
    assert acme["glaza_fcf_yield"] == 0.06
    assert acme["dividend_yield"] == 0.012
    assert len(acme["history"]) == 2
    assert res["companies"]["BANK"]["glaza_fcf_yield"] is None


def test_quarterly_extraction_and_ytd_cashflow_diff(tmp_path: Path):
    cfg = config.load_config()
    cfg.paths.raw = tmp_path / "raw"
    cf_dir = cfg.paths.raw / "companyfacts"
    cf_dir.mkdir(parents=True)
    write_json(
        cf_dir / "CIK0000999999.json",
        {
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "units": {
                            "USD": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-03-31",
                                    "val": 100,
                                    "fy": 2025,
                                    "fp": "Q1",
                                    "form": "10-Q",
                                    "filed": "2025-05-01",
                                    "accn": "0001",
                                },
                                {
                                    "start": "2025-04-01",
                                    "end": "2025-06-30",
                                    "val": 120,
                                    "fy": 2025,
                                    "fp": "Q2",
                                    "form": "10-Q",
                                    "filed": "2025-08-01",
                                    "accn": "0002",
                                },
                            ]
                        }
                    },
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "units": {
                            "USD": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-03-31",
                                    "val": 25,
                                    "fy": 2025,
                                    "fp": "Q1",
                                    "form": "10-Q",
                                    "filed": "2025-05-01",
                                    "accn": "0001",
                                },
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-06-30",
                                    "val": 60,
                                    "fy": 2025,
                                    "fp": "Q2",
                                    "form": "10-Q",
                                    "filed": "2025-08-01",
                                    "accn": "0002",
                                },
                            ]
                        }
                    },
                }
            }
        },
    )
    out = quarterly.extract_quarterly_company("TEST", 999999, "standard", cfg)
    assert [q["label"] for q in out["quarters"]] == ["FY2025 Q2", "FY2025 Q1"]
    q2 = out["quarters"][0]
    assert q2["line_items"]["revenue"]["value"] == 120.0
    assert q2["line_items"]["operating_cash_flow"]["value"] == 35.0
    assert q2["line_items"]["operating_cash_flow"]["status"] == "derived"


def test_form4_xsl_stripping_and_aggregation(tmp_path: Path):
    cfg = config.load_config()
    cfg.paths.raw = tmp_path / "raw"
    sub_dir = cfg.paths.raw / "submissions"
    sub_dir.mkdir(parents=True)
    acc = "0001140361-26-046128"
    write_json(
        sub_dir / "CIK0000123456.json",
        {
            "filings": {
                "recent": {
                    "form": ["4"],
                    "accessionNumber": [acc],
                    "filingDate": ["2026-12-01"],
                    "primaryDocument": ["xslF345X06/form4.xml"],
                }
            }
        },
    )
    f4_path = cfg.paths.raw / "form4" / "CIK0000123456" / f"{acc}.xml"
    f4_path.parent.mkdir(parents=True)
    f4_path.write_bytes(
        b"""<?xml version="1.0"?>
        <ownershipDocument>
          <reportingOwner>
            <reportingOwnerId><rptOwnerName>Jane CEO</rptOwnerName></reportingOwnerId>
            <reportingOwnerRelationship>
              <isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>CEO</officerTitle>
            </reportingOwnerRelationship>
          </reportingOwner>
          <nonDerivativeTable>
            <nonDerivativeTransaction>
              <transactionDate><value>2026-11-30</value></transactionDate>
              <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
              <transactionAmounts>
                <transactionShares><value>1000</value></transactionShares>
                <transactionPricePerShare><value>50.00</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
              </transactionAmounts>
              <postTransactionAmounts>
                <sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction>
              </postTransactionAmounts>
            </nonDerivativeTransaction>
          </nonDerivativeTable>
        </ownershipDocument>"""
    )
    doc = insiders.fetch_company_insiders("TEST", 123456, cfg, client=None)
    assert doc["signal"] == "Net Buying"
    assert doc["open_market_buys_usd"] == 50000.0
    assert doc["recent_filings"][0]["raw_doc"] == "form4.xml"
    assert "xsl" not in doc["recent_filings"][0]["xml_url"]


def test_risk_diff_added_removed_modified():
    unchanged = "We operate retail stores across North America and serve millions of customers." * 2
    old_mod = (
        "Our semiconductor supply chain relies on third-party foundries in Taiwan for leading "
        "silicon wafers and assembly capacity worldwide."
    )
    new_mod = (
        "Our semiconductor supply chain relies on third-party foundries in Taiwan and Arizona "
        "for advanced 3nm EUV wafers, CoWoS packaging substrates, and regional test capacity."
    )
    removed = "Legacy floppy disk sales represent a seasonal revenue decline risk in Europe." * 2
    added = "New AI compute export licensing rules in Asia could restrict flagship GPU sales." * 2

    res = risk_diff.diff_paragraphs([unchanged, old_mod, removed], [unchanged, new_mod, added])
    assert res["counts"]["added"] == 1
    assert res["counts"]["removed"] == 1
    assert res["counts"]["modified"] == 1
    assert res["counts"]["unchanged"] == 1
    assert any(seg[0] == "ins" and "Arizona" in seg[1] for seg in res["modified"][0]["segments"])


def test_chat_verification_and_provider_fallback(tmp_path: Path, monkeypatch):
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    cfg = config.load_config()
    cfg.paths.web_data = tmp_path / "web" / "data"
    cfg.llm.runner = "gemini_api"
    cfg.llm.fallback_runner = "openai_compatible"
    cfg.ai.allow_free_tier_gemini = True
    cfg.ai.max_api_usd = 1.0

    sec_text = (
        "Our cybersecurity program is overseen by the Audit Committee and led by our CISO "
        "with annual penetration testing across critical global cloud systems.\n\n"
        "Supply chain disruption in foundry partners could materially affect product availability."
    )
    parsed = ParsedFiling(
        PARSER_VERSION,
        {"item_1a": Section("item_1a", "Risk Factors", sec_text, "test", [])},
        [],
    )
    sec_dir = paths.filings / "ACME" / "2025"
    sec_dir.mkdir(parents=True)
    (sec_dir / "sections.json").write_text(parsed.to_json(), encoding="utf-8")
    write_json(
        sec_dir / "meta.json",
        {
            "ticker": "ACME",
            "fiscal_year": 2025,
            "accession_number": "0001",
            "report_date": "2025-12-31",
        },
    )
    write_json(
        cfg.paths.web_data / "screener.json",
        {
            "companies": [
                {
                    "ticker": "ACME",
                    "name": "Acme Corp",
                    "sector": "Tech",
                    "latest_fy": 2025,
                    "ai_composite": 7.5,
                }
            ]
        },
    )

    monkeypatch.setenv("GEMINI_API_KEY", "bad-gem-key")
    monkeypatch.setenv("OPENAI_API_KEY", "good-oai-key")

    payload_answer = {
        "answer": "ACME highlights foundry supply chain risk and Audit Committee cyber oversight.",
        "key_numbers": [{"ticker": "ACME", "label": "AI Score", "value": "7.5/10"}],
        "citations": [
            {
                "ticker": "ACME",
                "fiscal_year": 2025,
                "section_id": "item_1a",
                "quote": (
                    "cybersecurity program is overseen by the Audit Committee and led by our CISO"
                ),
                "note": "Board cyber oversight",
            },
            {
                "ticker": "ACME",
                "fiscal_year": 2025,
                "section_id": "item_1a",
                "quote": "This completely fabricated quote is nowhere in the 10-K",
                "note": "Hallucinated",
            },
        ],
        "follow_ups": ["What did ACME spend on R&D?"],
    }

    def handler(url, _payload, _headers):
        if "generativelanguage" in url:
            return _Resp(400, {"error": "gemini down"})
        return _Resp(
            200,
            {
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": json.dumps(payload_answer)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    sess = _SeqSession(handler)
    res = chat.answer_question(
        "What are ACME cyber risks?", ["ACME"], "company", cfg, paths, session=sess
    )
    assert res["meta"]["provider"] == "openai_compatible"
    assert res["meta"]["unverified_dropped"] == 1
    assert len(res["citations"]) == 1
    assert res["citations"][0]["verified"] is True
    assert res["citations"][0]["context"]["paragraph"].startswith("Our cybersecurity program")
    assert screener_data._metric_val(None, "revenue") is None


def test_server_v3_status_settings_and_chat(tmp_path: Path, monkeypatch):
    import functools
    import threading
    from http.server import ThreadingHTTPServer

    import requests as req

    from glaza import server

    cfg_src = (Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8")
    (tmp_path / "config.yaml").write_text(cfg_src, encoding="utf-8")
    (tmp_path / "web").mkdir()
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(
        server, "load_config", lambda: config.load_config(tmp_path / "config.yaml")
    )
    monkeypatch.setattr(
        server,
        "Paths",
        lambda: Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards"),
    )
    monkeypatch.setattr(
        server,
        "save_local_settings",
        lambda body: config.save_local_settings(body, config_path=tmp_path / "config.yaml"),
    )
    monkeypatch.setattr(
        server.chat,
        "answer_question",
        lambda **kw: {
            "answer": "Verified answer for " + ",".join(kw.get("tickers") or ["AAPL"]),
            "key_numbers": [],
            "citations": [],
            "follow_ups": [],
            "meta": {"model": "gemini-2.5-flash", "free_tier": True},
        },
    )

    handler = functools.partial(server.Handler, directory=str(tmp_path / "web"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st = req.get(f"{base}/api/status", timeout=5).json()
        assert st["api_version"] == 3

        saved = req.post(
            f"{base}/api/settings/local",
            json={"gemini_api_key": "AIzaServerTest99", "allow_free_tier_gemini": True},
            headers={"Origin": base, "Content-Type": "application/json"},
            timeout=5,
        ).json()
        assert saved["gemini_key_hint"] == "••••st99"
        assert "AIzaServerTest99" not in json.dumps(saved)

        ans = req.post(
            f"{base}/api/chat",
            json={"question": "Summarize cyber risks", "tickers": ["WMT"]},
            headers={"Origin": base, "Content-Type": "application/json"},
            timeout=5,
        ).json()
        assert "WMT" in ans["answer"]
        assert ans["meta"]["free_tier"] is True
    finally:
        srv.shutdown()
        srv.server_close()

