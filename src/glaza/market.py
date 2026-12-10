"""Market quotes, 1Y price history, and cross-computed valuation multiples via yfinance."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yfinance as yf

from .config import ROOT, Config
from .jobs import write_json

log = logging.getLogger(__name__)
CACHE_TTL_SECONDS = 24 * 3600


def _num(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN check without math import
        return None
    return f


def _latest_glaza_card(ticker: str, cards_dir: Path) -> tuple[str, dict[str, Any] | None]:
    p = cards_dir / f"{ticker}.json"
    if not p.exists():
        return "standard", None
    card = json.loads(p.read_text(encoding="utf-8"))
    st = (card.get("identity") or {}).get("statement_type") or "standard"
    fins = card.get("financials") or []
    return st, (fins[0] if fins else None)


def _metric_val(fy: dict[str, Any] | None, key: str) -> float | None:
    if not fy:
        return None
    m = (fy.get("line_items") or {}).get(key) or (fy.get("ratios") or {}).get(key)
    if not m or m.get("status") == "not_meaningful":
        return None
    return _num(m.get("value"))


def fetch_market_quote(
    ticker: str,
    cfg: Config,
    refresh: bool = False,
    yf_ticker_factory=None,
) -> dict[str, Any]:
    """Fetch & cache one ticker's price, multiples, and 1Y weekly history via yfinance."""
    cache_dir = ROOT / "data" / "market"
    cache_path = cache_dir / f"{ticker}.json"
    if cache_path.exists() and not refresh:
        age = time.time() - cache_path.stat().st_mtime
        if age < CACHE_TTL_SECONDS:
            return json.loads(cache_path.read_text(encoding="utf-8"))

    factory = yf_ticker_factory or yf.Ticker
    yt = factory(ticker)
    info = yt.info or {}
    fast = getattr(yt, "fast_info", None)

    price = _num(info.get("currentPrice") or info.get("regularMarketPrice"))
    if price is None and fast is not None:
        price = _num(getattr(fast, "last_price", None))
    prev_close = _num(info.get("previousClose") or info.get("regularMarketPreviousClose"))
    if prev_close is None and fast is not None:
        prev_close = _num(getattr(fast, "previous_close", None))
    change_pct = (
        ((price - prev_close) / prev_close)
        if (price is not None and prev_close and prev_close > 0)
        else None
    )

    mcap = _num(info.get("marketCap"))
    if mcap is None and fast is not None:
        mcap = _num(getattr(fast, "market_cap", None))

    hist_rows: list[dict[str, Any]] = []
    try:
        hist = yt.history(period="1y", interval="1wk")
        if hist is not None and not hist.empty:
            for ts, row in hist.iterrows():
                c = _num(row.get("Close"))
                if c is not None:
                    hist_rows.append({"date": ts.strftime("%Y-%m-%d"), "close": round(c, 2)})
    except Exception as exc:
        log.warning("Price history failed for %s: %s", ticker, exc)

    if price is None and hist_rows:
        price = hist_rows[-1]["close"]

    div_raw = _num(info.get("dividendYield"))
    # yfinance sometimes reports dividendYield in % (e.g. 0.44 -> 0.44%) vs decimal
    if div_raw is not None and div_raw > 0.25:
        div_raw = div_raw / 100.0

    rec: dict[str, Any] = {
        "ticker": ticker,
        "price": round(price, 2) if price is not None else None,
        "previous_close": round(prev_close, 2) if prev_close is not None else None,
        "change_pct": round(change_pct, 5) if change_pct is not None else None,
        "market_cap": round(mcap, 0) if mcap is not None else None,
        "enterprise_value": _num(info.get("enterpriseValue")),
        "trailing_pe": _num(info.get("trailingPE")),
        "forward_pe": _num(info.get("forwardPE")),
        "price_to_sales": _num(info.get("priceToSalesTrailing12Months")),
        "ev_to_ebitda": _num(info.get("enterpriseToEbitda")),
        "beta": _num(info.get("beta")),
        "dividend_yield": round(div_raw, 5) if div_raw is not None else None,
        "week52_high": _num(info.get("fiftyTwoWeekHigh")),
        "week52_low": _num(info.get("fiftyTwoWeekLow")),
        "currency": info.get("currency") or "USD",
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "history": hist_rows,
    }
    write_json(cache_path, rec)
    return rec


def enrich_with_glaza_multiples(
    quote: dict[str, Any],
    cards_dir: Path,
) -> dict[str, Any]:
    """Compute Glaza-native valuation multiples using deterministic latest 10-K XBRL numbers."""
    out = dict(quote)
    st_type, latest_fy = _latest_glaza_card(out["ticker"], cards_dir)
    mcap = _num(out.get("market_cap"))
    ev = _num(out.get("enterprise_value"))

    ni = _metric_val(latest_fy, "net_income")
    fcf = _metric_val(latest_fy, "free_cash_flow")
    cash = _metric_val(latest_fy, "cash") or 0.0
    debt = _metric_val(latest_fy, "total_debt") or 0.0
    if ev is None and mcap is not None and st_type == "standard":
        ev = mcap + debt - cash
        out["enterprise_value"] = round(ev, 0)

    glaza_pe = (mcap / ni) if (mcap and ni and ni > 0) else None
    if st_type == "standard" and mcap and fcf and fcf > 0:
        glaza_fcf_yield = fcf / mcap
        glaza_ev_to_fcf = (ev / fcf) if (ev and ev > 0) else None
    else:
        glaza_fcf_yield = None
        glaza_ev_to_fcf = None

    out["glaza_pe"] = round(glaza_pe, 2) if glaza_pe is not None else None
    out["glaza_fcf_yield"] = round(glaza_fcf_yield, 5) if glaza_fcf_yield is not None else None
    out["glaza_ev_to_fcf"] = round(glaza_ev_to_fcf, 2) if glaza_ev_to_fcf is not None else None
    return out


def refresh_all_market(
    cfg: Config,
    tickers: list[str] | None = None,
    refresh: bool = False,
    yf_ticker_factory=None,
) -> dict[str, Any]:
    """Fetch & export ``web/data/market.json`` for the configured universe."""
    cards_dir = cfg.paths.web_data / "companies"
    wanted = [t.upper() for t in (tickers or cfg.universe.tickers)]
    out_companies: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for ticker in wanted:
        try:
            q = fetch_market_quote(
                ticker, cfg, refresh=refresh, yf_ticker_factory=yf_ticker_factory
            )
            out_companies[ticker] = enrich_with_glaza_multiples(q, cards_dir)
        except Exception as exc:
            errors[ticker] = str(exc)
            log.warning("Market fetch error for %s: %s", ticker, exc)
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "companies": out_companies,
        "errors": errors,
    }
    write_json(cfg.paths.web_data / "market.json", payload)
    return payload
