"""Tests for the SEC client (no network) and the website contract."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from glaza.config import ROOT
from glaza.fetch import RateLimiter, SecClient
from glaza.schemas import CompanyCard, Metric, SiteIndex


def test_rate_limiter_spaces_requests():
    limiter = RateLimiter(rate=50)
    started = time.monotonic()
    for _ in range(6):
        limiter.wait()
    assert time.monotonic() - started >= 5 * 0.02 * 0.9


def test_offline_client_reads_cache_and_never_downloads(tmp_path: Path):
    cached = tmp_path / "companyfacts" / "CIK0000000001.json"
    cached.parent.mkdir(parents=True)
    cached.write_text(json.dumps({"facts": {}}))
    client = SecClient(tmp_path, offline=True)
    assert client.companyfacts(1) == {"facts": {}}
    with pytest.raises(FileNotFoundError):
        client.companyfacts(2)
    assert client.network_calls == 0


def test_online_client_requires_a_user_agent(tmp_path: Path):
    with pytest.raises(ValueError):
        SecClient(tmp_path, user_agent=None)


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        Metric(value=1.0, unit="USD", status="reported", extra_field="nope")


WEB_DATA = ROOT / "web" / "data"


@pytest.mark.skipif(not (WEB_DATA / "index.json").exists(), reason="run glaza export first")
def test_exported_files_match_the_schema():
    index = SiteIndex.model_validate_json((WEB_DATA / "index.json").read_text(encoding="utf-8"))
    assert index.companies
    for entry in index.companies:
        card = CompanyCard.model_validate_json(
            (WEB_DATA / entry.card).read_text(encoding="utf-8")
        )
        assert card.identity.ticker == entry.ticker
        assert [f.period_end for f in card.financials] == sorted(
            f.period_end for f in card.financials
        )
