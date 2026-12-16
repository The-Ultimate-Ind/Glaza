"""Tests for universal 10,348-ticker directory, incremental pipeline, and Interactions API."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from glaza import config, directory, export, llm_runner, pipeline
from glaza.jobs import Paths, write_json


def test_interactions_api_routing_and_extraction(tmp_path: Path, monkeypatch):
    cfg = config.load_config()
    cfg.llm.runner = "gemini_api"
    cfg.ai.api_model = "gemini-4-hydrogen"
    cfg.ai.allow_free_tier_gemini = True
    cfg.ai.max_api_usd = 0.0
    paths = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.synthetic-test-key-0000")

    calls = []

    class FakeResp:
        status_code = 200
        text = "{}"

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    class FakeSess:
        def post(self, url, json=None, headers=None, timeout=None):
            calls.append((url, json, headers))
            return FakeResp(
                {
                    "id": "v1_test",
                    "status": "completed",
                    "model": "gemini-4-hydrogen",
                    "usage": {"total_input_tokens": 120, "total_output_tokens": 35},
                    "steps": [
                        {"type": "thought", "signature": "sig"},
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "text", "text": '```json\n{"answer":"ok"}\n```'}
                            ],
                        },
                    ],
                }
            )

    out, meta = llm_runner._call_gemini_structured(
        "sys",
        "usr",
        {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}},
        cfg,
        paths,
        session=FakeSess(),
    )
    assert out == {"answer": "ok"}
    assert meta["input_tokens"] == 120
    assert meta["output_tokens"] == 35
    assert meta["free_tier"] is True
    assert len(calls) == 1
    url, payload, headers = calls[0]
    assert url.endswith("/v1beta/interactions")
    assert headers["x-goog-api-key"] == "AQ.synthetic-test-key-0000"
    assert payload["system_instruction"] == "sys"
    assert payload["response_format"]["mime_type"] == "application/json"


def test_directory_export_and_search_ranking(tmp_path: Path):
    cfg = config.load_config()
    cfg.paths.raw = tmp_path / "raw"
    cfg.paths.web_data = tmp_path / "web_data"
    cfg.paths.raw.mkdir(parents=True)
    write_json(
        cfg.paths.raw / "company_tickers.json",
        {
            "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
            "1": {"cik_str": 1065280, "ticker": "NFLX", "title": "NETFLIX INC"},
            "2": {"cik_str": 1543151, "ticker": "UBER", "title": "Uber Technologies, Inc"},
            "3": {"cik_str": 9999999, "ticker": "NFLXD", "title": "Netflix Dummy Sub"},
        },
    )
    res = directory.export_sec_directory(cfg)
    assert res["count"] == 4
    hits = directory.search_directory("nflx", cfg, loaded_tickers={"AAPL"}, limit=5)
    assert [h["ticker"] for h in hits] == ["NFLX", "NFLXD"]
    assert hits[0]["in_watchlist"] is False

    hits2 = directory.search_directory("apple", cfg, loaded_tickers={"AAPL"}, limit=5)
    assert hits2[0]["ticker"] == "AAPL" and hits2[0]["in_watchlist"] is True


def test_save_local_tickers_preserves_tracked_config_yaml(tmp_path: Path):
    base_yaml = tmp_path / "config.yaml"
    original = (Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8")
    base_yaml.write_text(original, encoding="utf-8")

    saved = config.save_local_tickers(["AAPL", "nflx", "AAPL"], config_path=base_yaml)
    assert saved == ["AAPL", "NFLX"]
    assert base_yaml.read_text(encoding="utf-8") == original
    assert load_tickers(base_yaml) == ["AAPL", "NFLX"]


def load_tickers(cfg_path: Path) -> list[str]:
    return config.load_config(cfg_path).universe.tickers


def test_extract_single_company_upserts_and_rejects_20f(tmp_path: Path):
    cfg = config.load_config()
    cfg.paths.raw = tmp_path / "raw"
    cfg.paths.processed = tmp_path / "processed"
    cfg.paths.web_data = tmp_path / "web_data"
    cfg.paths.schema_dir = Path(__file__).resolve().parents[1] / "schema"

    def make_sub(cik, name, form="10-K"):
        return {
            "cik": str(cik),
            "name": name,
            "sic": "3571",
            "sicDescription": "Electronic Computers",
            "tickers": [name.split()[0].upper()],
            "exchanges": ["Nasdaq"],
            "stateOfIncorporation": "CA",
            "category": "Large accelerated filer",
            "filings": {
                "recent": {
                    "form": [form],
                    "accessionNumber": [f"000000{cik}-25-000001"],
                    "filingDate": ["2025-11-01"],
                    "reportDate": ["2025-09-27"],
                    "primaryDocument": ["doc.htm"],
                }
            },
        }

    def make_facts(rev):
        return {
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "units": {
                            "USD": [
                                {
                                    "start": "2024-09-28",
                                    "end": "2025-09-27",
                                    "val": rev,
                                    "fy": 2025,
                                    "fp": "FY",
                                    "form": "10-K",
                                    "filed": "2025-11-01",
                                    "accn": "0000001001-25-000001",
                                }
                            ]
                        }
                    }
                }
            }
        }

    class FakeClient:
        offline = False

        def submissions(self, cik, min_10k=6):
            if cik == 1001:
                return make_sub(1001, "Alpha One")
            if cik == 1002:
                return make_sub(1002, "Beta Two")
            return make_sub(1003, "ASML Foreign", form="20-F")

        def companyfacts(self, cik):
            return make_facts(100e9 if cik == 1001 else 250e9)

    seed = SimpleNamespace(
        ticker="ALPHA", cik=1001, filings_cik=1001, sec_title="Alpha One", override_note=None
    )
    concepts = config.load_tag_map()
    ident, f_rows, v_rows, c_rows, urls = pipeline.extract_company_data(
        seed, cfg, FakeClient(), concepts
    )
    pipeline._write_processed_tables(
        cfg.paths.processed,
        pd.DataFrame([ident]),
        pd.DataFrame(f_rows),
        pd.DataFrame(v_rows),
        pd.DataFrame(c_rows),
        urls={seed.ticker: urls},
    )
    export.export_all(
        cfg.paths.processed,
        cfg.paths.web_data,
        cfg.paths.schema_dir,
        concepts,
        pd.Timestamp("2025-11-01").date(),
    )

    beta = SimpleNamespace(
        ticker="BETA", cik=1002, filings_cik=1002, sec_title="Beta Two", override_note=None
    )
    pipeline.extract_single_company(beta, cfg, client=FakeClient())
    entry = export.export_single_company(
        "BETA",
        cfg.paths.processed,
        cfg.paths.web_data,
        cfg.paths.schema_dir,
        concepts,
        pd.Timestamp("2025-11-01").date(),
    )
    assert entry.ticker == "BETA"
    idx = json.loads((cfg.paths.web_data / "index.json").read_text(encoding="utf-8"))
    assert {c["ticker"] for c in idx["companies"]} == {"ALPHA", "BETA"}

    foreign = SimpleNamespace(
        ticker="ASML", cik=1003, filings_cik=1003, sec_title="ASML Foreign", override_note=None
    )
    with pytest.raises(ValueError, match="Form 20-F"):
        pipeline.extract_single_company(foreign, cfg, client=FakeClient())


def test_server_v4_search_and_load(tmp_path: Path, monkeypatch):
    import functools
    import threading
    from http.server import ThreadingHTTPServer

    import requests as req

    from glaza import server

    cfg_src = (Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8")
    (tmp_path / "config.yaml").write_text(cfg_src, encoding="utf-8")
    (tmp_path / "web" / "data").mkdir(parents=True)
    write_json(
        tmp_path / "web" / "data" / "sec_directory.json",
        {"count": 2, "items": [["AAPL", "Apple Inc.", 320193], ["NFLX", "Netflix Inc.", 1065280]]},
    )

    def make_cfg():
        c = config.load_config(tmp_path / "config.yaml")
        c.paths.raw = tmp_path / "raw"
        c.paths.web_data = tmp_path / "web" / "data"
        return c

    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(server, "load_config", make_cfg)
    monkeypatch.setattr(
        server,
        "Paths",
        lambda: Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards"),
    )
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "test@example.com")

    handler = functools.partial(server.Handler, directory=str(tmp_path / "web"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st = req.get(f"{base}/api/status", timeout=5).json()
        assert st["api_version"] == 4
        assert st["sec_directory_count"] == 2

        sr = req.get(f"{base}/api/search?q=nflx&limit=5", timeout=5).json()
        assert sr["results"][0]["ticker"] == "NFLX"
    finally:
        srv.shutdown()
        srv.server_close()
