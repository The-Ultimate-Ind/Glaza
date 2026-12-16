"""Point-in-time factor & AI 10-K backtesting engine (zero lookahead)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

from .config import ROOT, Config
from .jobs import read_json, write_json

WEB_DATA = ROOT / "web" / "data"
ADJ_CACHE_NAME = "backtest_adj_close.parquet"
SPLIT_CACHE_NAME = "backtest_split_close.parquet"
SPLITS_CACHE_NAME = "backtest_splits.json"

SUITE_5Y_START = "2022-04-01"
SUITE_2Y_START = "2025-04-01"
RISK_FREE_RATE = 0.04
HORIZONS = (30, 90, 180)


@dataclass
class FilingSnapshot:
    """Single 10-K filing aligned with XBRL financials and optional AI scores."""

    ticker: str
    name: str
    sector: str
    statement_type: str
    fiscal_year: int
    period_end: str
    filing_date: str
    revenue: float | None
    net_income: float | None
    operating_margin: float | None
    net_margin: float | None
    roe: float | None
    free_cash_flow: float | None
    fcf_margin: float | None
    revenue_yoy: float | None
    diluted_shares: float | None
    ai_composite: float | None
    ai_measures: dict[str, float]


def _safe_metric(section: dict[str, Any] | None, key: str) -> float | None:
    if not isinstance(section, dict):
        return None
    item = section.get(key)
    if not isinstance(item, dict):
        return None
    if item.get("status") == "not_meaningful":
        return None
    val = item.get("value")
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _normalize_frame(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    return df.sort_index()


def _extract_field(df: pd.DataFrame, field: str, tickers: list[str]) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        if field not in df.columns.get_level_values(0):
            return pd.DataFrame()
        sub = df[field].copy()
    else:
        if field not in df.columns:
            return pd.DataFrame()
        sub = df[[field]].copy()
        sub.columns = [tickers[0]]
    return _normalize_frame(sub)


def fetch_price_history(
    tickers: list[str],
    cache_dir: Path,
    period: str = "5y",
    refresh: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, list[tuple[str, float]]]]:
    """Fetch & cache dividend+split-adjusted returns prices, split-only closes, and splits."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    adj_path = cache_dir / ADJ_CACHE_NAME
    split_path = cache_dir / SPLIT_CACHE_NAME
    splits_path = cache_dir / SPLITS_CACHE_NAME

    symbols = sorted({t.upper() for t in tickers if t} | {"SPY"})
    if not refresh and adj_path.exists() and split_path.exists() and splits_path.exists():
        adj = _normalize_frame(pd.read_parquet(adj_path))
        split_close = _normalize_frame(pd.read_parquet(split_path))
        splits_raw = read_json(splits_path) or {}
        if all(sym in adj.columns for sym in symbols) and not adj.empty:
            return adj[symbols], split_close[symbols], splits_raw

    raw = yf.download(
        symbols,
        period=period,
        auto_adjust=False,
        actions=True,
        progress=False,
        threads=True,
    )
    adj = _extract_field(raw, "Adj Close", symbols)
    split_close = _extract_field(raw, "Close", symbols)
    splits_df = _extract_field(raw, "Stock Splits", symbols)

    if adj.empty:
        raise RuntimeError("yfinance returned empty price history for backtest.")

    splits_map: dict[str, list[tuple[str, float]]] = {}
    if not splits_df.empty:
        for sym in splits_df.columns:
            col = splits_df[sym].dropna()
            ev = [(d.strftime("%Y-%m-%d"), float(v)) for d, v in col.items() if float(v) > 0]
            if ev:
                splits_map[str(sym)] = ev

    adj = adj.ffill(limit=5)
    split_close = split_close.ffill(limit=5)
    adj.to_parquet(adj_path)
    split_close.to_parquet(split_path)
    write_json(splits_path, splits_map)
    return adj, split_close, splits_map


def _harmonize_split_shares(
    snaps: list[FilingSnapshot],
    splits: list[tuple[str, float]],
) -> None:
    """Align older un-restated SEC share counts to yfinance split-adjusted units."""
    if not splits or not snaps:
        return
    latest_shares = max((s.diluted_shares or 0.0) for s in snaps)
    if latest_shares <= 0:
        return
    for snap in snaps:
        if not snap.diluted_shares or snap.diluted_shares <= 0:
            continue
        factor = 1.0
        for split_date, ratio in splits:
            if split_date > snap.period_end and ratio > 1.0:
                factor *= ratio
        if factor > 1.2 and (latest_shares / snap.diluted_shares) >= 0.65 * factor:
            snap.diluted_shares *= factor


def load_measure_catalog(web_data: Path = WEB_DATA) -> list[dict[str, str]]:
    """Return enabled qualitative AI measures from web/data/analysis/measures.json."""
    raw = read_json(web_data / "analysis" / "measures.json") or {}
    out: list[dict[str, str]] = []
    for m in raw.get("measures", []):
        if m.get("enabled", True) and m.get("id"):
            out.append(
                {
                    "id": str(m["id"]),
                    "name": str(m.get("name") or m["id"]),
                    "category": str(m.get("category") or ""),
                }
            )
    return out


def load_point_in_time_records(
    tickers: list[str] | None = None,
    splits_map: dict[str, list[tuple[str, float]]] | None = None,
    web_data: Path = WEB_DATA,
) -> dict[str, list[FilingSnapshot]]:
    """Load all 10-K filings with exact SEC filing dates, XBRL ratios, and AI scores."""
    if tickers is None:
        idx = read_json(web_data / "index.json") or {}
        tickers = [str(c["ticker"]).upper() for c in idx.get("companies", []) if c.get("ticker")]

    records: dict[str, list[FilingSnapshot]] = {}
    for ticker in sorted({t.upper() for t in tickers}):
        card = read_json(web_data / "companies" / f"{ticker}.json")
        if not card:
            continue
        ident = card.get("identity") or {}
        filings_by_fy = {
            int(f["fiscal_year"]): str(f["filing_date"])
            for f in card.get("filings", [])
            if f.get("fiscal_year") is not None and f.get("filing_date")
        }

        analysis = read_json(web_data / "analysis" / f"{ticker}.json") or {}
        ai_by_fy: dict[int, tuple[float | None, dict[str, float], str | None]] = {}
        for af in analysis.get("filings", []):
            fy = af.get("fiscal_year")
            if fy is None:
                continue
            measures_raw = (af.get("ai_analysis") or {}).get("measures", [])
            m_scores: dict[str, float] = {}
            for m in measures_raw:
                mid = m.get("measure_id")
                sc = m.get("score")
                if mid and sc is not None and m.get("status") != "not_applicable":
                    try:
                        m_scores[str(mid)] = float(sc)
                    except (TypeError, ValueError):
                        pass
            comp = sum(m_scores.values()) / len(m_scores) if m_scores else None
            ai_by_fy[int(fy)] = (comp, m_scores, af.get("filing_date"))

        snaps: list[FilingSnapshot] = []
        for fin in card.get("financials", []):
            fy = fin.get("fiscal_year")
            if fy is None:
                continue
            fy_int = int(fy)
            period_end = str(fin.get("period_end") or "")
            ai_comp, ai_measures, ai_fdate = ai_by_fy.get(fy_int, (None, {}, None))
            fdate = filings_by_fy.get(fy_int) or ai_fdate
            if not fdate:
                if not period_end:
                    continue
                fdate = (date.fromisoformat(period_end) + timedelta(days=60)).isoformat()

            li = fin.get("line_items") or {}
            ratios = fin.get("ratios") or {}
            rev = _safe_metric(li, "revenue")
            fcf = _safe_metric(ratios, "free_cash_flow")
            fcf_margin = (fcf / rev) if (fcf is not None and rev and rev > 0) else None

            snaps.append(
                FilingSnapshot(
                    ticker=ticker,
                    name=str(ident.get("name") or ticker),
                    sector=str(ident.get("sector") or ""),
                    statement_type=str(ident.get("statement_type") or "standard"),
                    fiscal_year=fy_int,
                    period_end=period_end,
                    filing_date=str(fdate),
                    revenue=rev,
                    net_income=_safe_metric(li, "net_income"),
                    operating_margin=_safe_metric(ratios, "operating_margin"),
                    net_margin=_safe_metric(ratios, "net_margin"),
                    roe=_safe_metric(ratios, "roe"),
                    free_cash_flow=fcf,
                    fcf_margin=fcf_margin,
                    revenue_yoy=_safe_metric(ratios, "revenue_yoy"),
                    diluted_shares=_safe_metric(li, "weighted_diluted_shares"),
                    ai_composite=ai_comp,
                    ai_measures=ai_measures,
                )
            )
        snaps.sort(key=lambda s: (s.filing_date, s.fiscal_year))
        if splits_map and ticker in splits_map:
            _harmonize_split_shares(snaps, splits_map[ticker])
        if snaps:
            records[ticker] = snaps
    return records


def latest_snapshot(
    snaps: list[FilingSnapshot],
    as_of_date: str,
    require_ai: bool = False,
) -> FilingSnapshot | None:
    """Return latest filing strictly BEFORE as_of_date (zero lookahead)."""
    eligible = [
        s
        for s in snaps
        if s.filing_date < as_of_date and (not require_ai or s.ai_composite is not None)
    ]
    return eligible[-1] if eligible else None


def _zscore_map(values: dict[str, float]) -> dict[str, float]:
    """Cross-sectional z-scores clipped to [-3, +3]."""
    if len(values) < 3:
        return {k: 0.0 for k in values}
    s = pd.Series(values, dtype=float)
    std = float(s.std(ddof=0))
    if std < 1e-12:
        return {k: 0.0 for k in values}
    mean = float(s.mean())
    return {k: max(-3.0, min(3.0, (v - mean) / std)) for k, v in values.items()}


def _compute_factor_scores(
    active: dict[str, FilingSnapshot],
    split_prices: pd.Series,
) -> dict[str, dict[str, float]]:
    """Compute cross-sectional point-in-time z-scores for Quality, Growth, Value, and AI."""
    op_m = {t: s.operating_margin for t, s in active.items() if s.operating_margin is not None}
    roe = {t: s.roe for t, s in active.items() if s.roe is not None}
    profit_m = {
        t: (s.fcf_margin if s.fcf_margin is not None else s.net_margin)
        for t, s in active.items()
        if (s.fcf_margin is not None or s.net_margin is not None)
    }
    growth = {t: s.revenue_yoy for t, s in active.items() if s.revenue_yoy is not None}

    yield_vals: dict[str, float] = {}
    for t, s in active.items():
        px = split_prices.get(t)
        if (
            px is None
            or pd.isna(px)
            or float(px) <= 0
            or not s.diluted_shares
            or s.diluted_shares <= 0
        ):
            continue
        mcap = float(px) * s.diluted_shares
        numerator = s.free_cash_flow if s.free_cash_flow is not None else s.net_income
        if numerator is not None and mcap > 0:
            yield_vals[t] = numerator / mcap

    ai_vals = {t: s.ai_composite for t, s in active.items() if s.ai_composite is not None}

    z_op = _zscore_map(op_m)
    z_roe = _zscore_map(roe)
    z_prof = _zscore_map(profit_m)
    z_growth = _zscore_map(growth)
    z_val = _zscore_map(yield_vals)
    z_ai = _zscore_map(ai_vals)

    out: dict[str, dict[str, float]] = {}
    for t in active:
        q_parts = [z[t] for z in (z_roe, z_op, z_prof) if t in z]
        quality_z = sum(q_parts) / len(q_parts) if q_parts else None
        out[t] = {}
        if quality_z is not None:
            out[t]["quality"] = quality_z
        if t in z_growth:
            out[t]["growth"] = z_growth[t]
        if t in z_val:
            out[t]["value"] = z_val[t]
        if t in z_ai:
            out[t]["ai"] = z_ai[t]
    return out


def _select_target_weights(
    strategy_id: str,
    active: dict[str, FilingSnapshot],
    factors: dict[str, dict[str, float]],
    top_n: int,
    custom_weights: dict[str, float] | None = None,
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Select target portfolio weights and scored top holdings for one rebalance date."""
    if strategy_id == "equal_weight":
        tickers = sorted(active.keys())
        if not tickers:
            return {}, []
        w = 1.0 / len(tickers)
        holdings = [
            {"ticker": t, "name": active[t].name, "score": None, "weight": w} for t in tickers
        ]
        return dict.fromkeys(tickers, w), holdings

    if strategy_id == "spy":
        return {"SPY": 1.0}, [
            {"ticker": "SPY", "name": "SPDR S&P 500 ETF Trust", "score": None, "weight": 1.0}
        ]

    scored: list[tuple[float, str]] = []
    for t, snap in active.items():
        f = factors.get(t, {})
        val: float | None = None
        if strategy_id == "quality_compounders":
            val = f.get("quality")
        elif strategy_id == "high_growth":
            val = f.get("growth")
        elif strategy_id == "fcf_value":
            val = f.get("value")
        elif strategy_id == "ai_top" and snap.ai_composite is not None:
            val = snap.ai_composite
        elif strategy_id == "ai_bottom" and snap.ai_composite is not None:
            val = -snap.ai_composite
        elif strategy_id in ("glaza_combined", "custom"):
            wmap = custom_weights or {"ai": 0.5, "quality": 0.3, "growth": 0.0, "value": 0.2}
            num = 0.0
            den = 0.0
            for k in ("ai", "quality", "growth", "value"):
                wk = max(0.0, float(wmap.get(k, 0.0)))
                if wk > 0 and k in f:
                    num += wk * f[k]
                    den += wk
            val = (num / den) if den > 0 else None

        if val is not None and math.isfinite(val):
            scored.append((val, t))

    if not scored:
        return {}, []

    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    chosen = scored[: max(1, min(top_n, len(scored)))]
    w = 1.0 / len(chosen)
    weights = {t: w for _, t in chosen}
    holdings = [
        {
            "ticker": t,
            "name": active[t].name,
            "score": round(score, 3),
            "ai_composite": round(active[t].ai_composite, 2)
            if active[t].ai_composite is not None
            else None,
            "weight": round(w, 4),
        }
        for score, t in chosen
    ]
    return weights, holdings


def _is_rebalance_day(prev_dt: pd.Timestamp | None, cur_dt: pd.Timestamp, freq: str) -> bool:
    if prev_dt is None:
        return True
    if freq == "monthly":
        return (cur_dt.year, cur_dt.month) != (prev_dt.year, prev_dt.month)
    return (cur_dt.year, (cur_dt.month - 1) // 3) != (prev_dt.year, (prev_dt.month - 1) // 3)


def _compute_metrics(
    nav_series: pd.Series,
    spy_series: pd.Series,
    ew_series: pd.Series | None,
    rebalance_turnovers: list[float],
    rebalance_freq: str,
) -> dict[str, Any]:
    if len(nav_series) < 2:
        return {
            "total_return": 0.0,
            "cagr": 0.0,
            "annualized_vol": 0.0,
            "sharpe": None,
            "sortino": None,
            "max_drawdown": 0.0,
            "calmar": None,
            "alpha_vs_spy": 0.0,
            "alpha_vs_ew": 0.0,
            "monthly_win_rate": None,
            "annual_turnover": 0.0,
        }

    total_ret = float(nav_series.iloc[-1] / nav_series.iloc[0] - 1.0)
    cal_days = max(1, (nav_series.index[-1] - nav_series.index[0]).days)
    years = cal_days / 365.25
    cagr = float((nav_series.iloc[-1] / nav_series.iloc[0]) ** (1.0 / years) - 1.0)

    daily_ret = nav_series.pct_change().dropna()
    ann_vol = float(daily_ret.std(ddof=0) * math.sqrt(252.0)) if len(daily_ret) > 1 else 0.0
    sharpe = float((cagr - RISK_FREE_RATE) / ann_vol) if ann_vol > 1e-9 else None

    daily_rf = RISK_FREE_RATE / 252.0
    downside = daily_ret[daily_ret < daily_rf] - daily_rf
    downside_vol = (
        float(math.sqrt(float((downside**2).mean())) * math.sqrt(252.0))
        if len(downside) > 0
        else 0.0
    )
    sortino = float((cagr - RISK_FREE_RATE) / downside_vol) if downside_vol > 1e-9 else None

    running_max = nav_series.cummax()
    dd = nav_series / running_max - 1.0
    max_dd = float(dd.min())
    calmar = float(cagr / abs(max_dd)) if max_dd < -1e-6 else None

    spy_cagr = float((spy_series.iloc[-1] / spy_series.iloc[0]) ** (1.0 / years) - 1.0)
    alpha_spy = cagr - spy_cagr

    alpha_ew = None
    if ew_series is not None and len(ew_series) == len(nav_series):
        ew_cagr = float((ew_series.iloc[-1] / ew_series.iloc[0]) ** (1.0 / years) - 1.0)
        alpha_ew = cagr - ew_cagr

    # Monthly win rate vs SPY
    m_strat = nav_series.resample("ME").last().pct_change().dropna()
    m_spy = spy_series.resample("ME").last().pct_change().dropna()
    common_m = m_strat.index.intersection(m_spy.index)
    win_rate = (
        float((m_strat.loc[common_m] > m_spy.loc[common_m]).mean()) if len(common_m) > 0 else None
    )

    # Exclude initial Day-0 100% ramp from ongoing rebalance turnover average
    ongoing = rebalance_turnovers[1:] if len(rebalance_turnovers) > 1 else []
    periods_per_yr = 12.0 if rebalance_freq == "monthly" else 4.0
    ann_turnover = float((sum(ongoing) / len(ongoing)) * periods_per_yr) if ongoing else 0.0

    return {
        "total_return": round(total_ret, 4),
        "cagr": round(cagr, 4),
        "annualized_vol": round(ann_vol, 4),
        "sharpe": round(sharpe, 2) if sharpe is not None else None,
        "sortino": round(sortino, 2) if sortino is not None else None,
        "max_drawdown": round(max_dd, 4),
        "calmar": round(calmar, 2) if calmar is not None else None,
        "alpha_vs_spy": round(alpha_spy, 4),
        "alpha_vs_ew": round(alpha_ew, 4) if alpha_ew is not None else None,
        "monthly_win_rate": round(win_rate, 3) if win_rate is not None else None,
        "annual_turnover": round(ann_turnover, 3),
    }


def simulate_portfolio(
    strategy_id: str,
    label: str,
    records: dict[str, list[FilingSnapshot]],
    adj_prices: pd.DataFrame,
    split_prices: pd.DataFrame,
    start_date: str,
    top_n: int = 8,
    rebalance: str = "quarterly",
    cost_bps: float = 10.0,
    require_ai: bool = False,
    custom_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Simulate a zero-lookahead point-in-time strategy on daily adjusted returns."""
    window = adj_prices.loc[adj_prices.index >= pd.Timestamp(start_date)]
    if window.empty:
        raise ValueError(f"No trading dates on or after {start_date}")

    split_win = split_prices.reindex(window.index)
    daily_rets = window.pct_change().fillna(0.0)
    dates = list(window.index)

    nav = 10_000.0
    weights: dict[str, float] = {}
    turnovers: list[float] = []
    nav_values: list[float] = []
    latest_holdings: list[dict[str, Any]] = []
    rebalance_count = 0
    prev_dt: pd.Timestamp | None = None

    for i, dt in enumerate(dates):
        if i > 0 and weights:
            day_ret = sum(w * float(daily_rets.iloc[i].get(t, 0.0)) for t, w in weights.items())
            nav *= 1.0 + day_ret
            # Drift weights by asset performance
            gross = sum(
                w * (1.0 + float(daily_rets.iloc[i].get(t, 0.0))) for t, w in weights.items()
            )
            if gross > 0:
                weights = {
                    t: (w * (1.0 + float(daily_rets.iloc[i].get(t, 0.0)))) / gross
                    for t, w in weights.items()
                }

        if _is_rebalance_day(prev_dt, dt, rebalance):
            date_iso = dt.strftime("%Y-%m-%d")
            active: dict[str, FilingSnapshot] = {}
            for t, snaps in records.items():
                if t not in window.columns or pd.isna(window.iloc[i].get(t)):
                    continue
                snap = latest_snapshot(snaps, date_iso, require_ai=require_ai)
                if snap is not None:
                    active[t] = snap

            if strategy_id == "spy" or active:
                factors = _compute_factor_scores(active, split_win.iloc[i]) if active else {}
                new_weights, holdings = _select_target_weights(
                    strategy_id, active, factors, top_n, custom_weights=custom_weights
                )
                if new_weights:
                    all_names = set(weights) | set(new_weights)
                    if not weights:
                        traded_notional = sum(new_weights.values())
                        one_way_turn = 1.0
                    else:
                        traded_notional = sum(
                            abs(new_weights.get(t, 0.0) - weights.get(t, 0.0)) for t in all_names
                        )
                        one_way_turn = 0.5 * traded_notional
                    tx_cost = (
                        traded_notional * (max(0.0, cost_bps) / 10_000.0)
                        if strategy_id != "spy"
                        else 0.0
                    )
                    nav *= 1.0 - tx_cost
                    weights = new_weights
                    latest_holdings = holdings
                    turnovers.append(one_way_turn)
                    rebalance_count += 1

        nav_values.append(nav)
        prev_dt = dt

    nav_series = pd.Series(nav_values, index=window.index, dtype=float)
    return {
        "id": strategy_id,
        "label": label,
        "nav_series": nav_series,
        "turnovers": turnovers,
        "rebalance_count": rebalance_count,
        "current_holdings": latest_holdings,
    }


def _build_suite_payload(
    suite_id: str,
    title: str,
    subtitle: str,
    specs: list[tuple[str, str, bool, dict[str, float] | None]],
    records: dict[str, list[FilingSnapshot]],
    adj_prices: pd.DataFrame,
    split_prices: pd.DataFrame,
    start_date: str,
    top_n: int,
    rebalance: str,
    cost_bps: float,
) -> dict[str, Any]:
    raw_results = [
        simulate_portfolio(
            sid,
            label,
            records,
            adj_prices,
            split_prices,
            start_date=start_date,
            top_n=top_n,
            rebalance=rebalance,
            cost_bps=cost_bps,
            require_ai=req_ai,
            custom_weights=w_map,
        )
        for sid, label, req_ai, w_map in specs
    ]
    by_id = {r["id"]: r for r in raw_results}
    spy_series = by_id["spy"]["nav_series"]
    ew_series = by_id["equal_weight"]["nav_series"]

    # Sample weekly points (every 5 trading days + final day) for compact UI rendering
    idx = spy_series.index
    sample_pos = list(range(0, len(idx), 5))
    if sample_pos[-1] != len(idx) - 1:
        sample_pos.append(len(idx) - 1)
    sample_dates = [idx[p].strftime("%Y-%m-%d") for p in sample_pos]

    strategies: list[dict[str, Any]] = []
    for r in raw_results:
        metrics = _compute_metrics(
            r["nav_series"], spy_series, ew_series, r["turnovers"], rebalance
        )
        curve = [round(float(r["nav_series"].iloc[p]), 2) for p in sample_pos]
        strategies.append(
            {
                "id": r["id"],
                "label": r["label"],
                "metrics": metrics,
                "ending_value": round(float(r["nav_series"].iloc[-1]), 2),
                "rebalance_count": r["rebalance_count"],
                "current_holdings": r["current_holdings"],
                "curve": curve,
            }
        )

    all_snaps = [s for lst in records.values() for s in lst]
    if suite_id == "suite_2y_ai":
        eligible_snaps = [s for s in all_snaps if s.ai_composite is not None]
    else:
        eligible_snaps = all_snaps
    eligible_tickers = {s.ticker for s in eligible_snaps}

    spread_cagr = None
    if "ai_top" in by_id and "ai_bottom" in by_id:
        top_m = next(s["metrics"] for s in strategies if s["id"] == "ai_top")
        bot_m = next(s["metrics"] for s in strategies if s["id"] == "ai_bottom")
        spread_cagr = round(top_m["cagr"] - bot_m["cagr"], 4)

    return {
        "id": suite_id,
        "title": title,
        "subtitle": subtitle,
        "meta": {
            "start_date": idx[0].strftime("%Y-%m-%d"),
            "end_date": idx[-1].strftime("%Y-%m-%d"),
            "trading_days": len(idx),
            "n_tickers": len(eligible_tickers),
            "n_filings": len(eligible_snaps),
            "top_n": top_n,
            "rebalance": rebalance,
            "cost_bps": cost_bps,
            "top_minus_bottom_cagr": spread_cagr,
        },
        "dates": sample_dates,
        "strategies": strategies,
    }


def _forward_return(series: pd.Series, idx0: int, horizon_days: int) -> float | None:
    d0 = series.index[idx0]
    target = d0 + pd.Timedelta(days=horizon_days)
    if target > series.index[-1]:
        return None
    pos1 = int(series.index.searchsorted(target, side="left"))
    if pos1 >= len(series):
        return None
    p0 = float(series.iloc[idx0])
    p1 = float(series.iloc[pos1])
    if pd.isna(p0) or pd.isna(p1) or p0 <= 0 or p1 <= 0:
        return None
    return (p1 / p0) - 1.0


def compute_event_study(
    records: dict[str, list[FilingSnapshot]],
    adj_prices: pd.DataFrame,
    measures: list[dict[str, str]],
) -> dict[str, Any]:
    """Compute post-filing excess returns vs SPY, tercile buckets, and Spearman IC."""
    events: list[dict[str, Any]] = []
    spy_col = adj_prices["SPY"]

    for ticker, snaps in sorted(records.items()):
        if ticker not in adj_prices.columns:
            continue
        px_col = adj_prices[ticker]
        for s in snaps:
            if s.ai_composite is None:
                continue
            f_ts = pd.Timestamp(s.filing_date)
            # First trading day strictly after filing_date
            idx0 = int(adj_prices.index.searchsorted(f_ts, side="right"))
            if idx0 >= len(adj_prices):
                continue
            t0_iso = adj_prices.index[idx0].strftime("%Y-%m-%d")

            horizons_out: dict[str, dict[str, float | None]] = {}
            for h in HORIZONS:
                r_stock = _forward_return(px_col, idx0, h)
                r_spy = _forward_return(spy_col, idx0, h)
                if r_stock is not None and r_spy is not None:
                    horizons_out[f"{h}d"] = {
                        "stock": round(r_stock, 4),
                        "spy": round(r_spy, 4),
                        "excess": round(r_stock - r_spy, 4),
                    }
                else:
                    horizons_out[f"{h}d"] = {"stock": None, "spy": None, "excess": None}

            events.append(
                {
                    "ticker": ticker,
                    "name": s.name,
                    "fiscal_year": s.fiscal_year,
                    "filing_date": s.filing_date,
                    "entry_date": t0_iso,
                    "ai_composite": round(s.ai_composite, 3),
                    "ai_measures": s.ai_measures,
                    "horizons": horizons_out,
                }
            )

    events.sort(key=lambda e: (-e["ai_composite"], e["filing_date"], e["ticker"]))
    n_ev = len(events)
    for i, ev in enumerate(events):
        if n_ev < 3:
            ev["tercile"] = "Middle"
        elif i < n_ev / 3:
            ev["tercile"] = "Top"
        elif i < (2 * n_ev) / 3:
            ev["tercile"] = "Middle"
        else:
            ev["tercile"] = "Bottom"

    terciles: list[dict[str, Any]] = []
    for bucket in ("Top", "Middle", "Bottom"):
        group = [e for e in events if e["tercile"] == bucket]
        avg_score = round(sum(e["ai_composite"] for e in group) / len(group), 2) if group else None
        h_stats: dict[str, dict[str, Any]] = {}
        for h in HORIZONS:
            hk = f"{h}d"
            ex = [
                e["horizons"][hk]["excess"]
                for e in group
                if e["horizons"][hk]["excess"] is not None
            ]
            raw = [
                e["horizons"][hk]["stock"] for e in group if e["horizons"][hk]["stock"] is not None
            ]
            h_stats[hk] = {
                "n": len(ex),
                "mean_excess": round(sum(ex) / len(ex), 4) if ex else None,
                "median_excess": round(float(pd.Series(ex).median()), 4) if ex else None,
                "mean_return": round(sum(raw) / len(raw), 4) if raw else None,
                "spy_beat_rate": round(sum(1 for v in ex if v > 0) / len(ex), 3) if ex else None,
            }
        terciles.append(
            {
                "bucket": bucket,
                "count": len(group),
                "avg_ai_score": avg_score,
                "horizons": h_stats,
            }
        )

    def _spearman_ic(score_getter, horizon_key: str) -> tuple[float | None, int]:
        xs: list[float] = []
        ys: list[float] = []
        for ev in events:
            sc = score_getter(ev)
            ex = ev["horizons"][horizon_key]["excess"]
            if sc is not None and ex is not None:
                xs.append(float(sc))
                ys.append(float(ex))
        if len(xs) < 5:
            return None, len(xs)
        sx = pd.Series(xs, dtype=float)
        sy = pd.Series(ys, dtype=float)
        if sx.nunique() < 2 or sy.nunique() < 2:
            return 0.0, len(xs)
        ic = float(sx.rank().corr(sy.rank()))
        return (round(ic, 3) if math.isfinite(ic) else None), len(xs)

    composite_ic: dict[str, Any] = {}
    for h in HORIZONS:
        hk = f"{h}d"
        ic_val, n_pairs = _spearman_ic(lambda e: e["ai_composite"], hk)
        composite_ic[hk] = {"ic": ic_val, "n": n_pairs}

    measure_ics: list[dict[str, Any]] = []
    for m in measures:
        mid = m["id"]
        row: dict[str, Any] = {"id": mid, "name": m["name"], "category": m["category"]}
        for h in HORIZONS:
            hk = f"{h}d"
            ic_val, n_pairs = _spearman_ic(lambda e, k=mid: e["ai_measures"].get(k), hk)
            row[f"ic_{hk}"] = ic_val
            row[f"n_{hk}"] = n_pairs
        measure_ics.append(row)

    measure_ics.sort(
        key=lambda r: (
            -(r["ic_90d"] if r["ic_90d"] is not None else -99.0),
            r["name"],
        )
    )

    # Strip per-measure dicts from compact UI event table rows
    event_rows = [
        {k: v for k, v in ev.items() if k != "ai_measures"}
        for ev in sorted(events, key=lambda e: (e["filing_date"], e["ticker"]), reverse=True)
    ]

    return {
        "n_events": len(events),
        "terciles": terciles,
        "composite_ic": composite_ic,
        "measure_ics": measure_ics,
        "events": event_rows,
    }


def run_full_backtest(
    cfg: Config,
    paths: Any = None,
    refresh: bool = False,
    top_n: int = 8,
    rebalance: str = "quarterly",
    cost_bps: float = 10.0,
) -> dict[str, Any]:
    """Run both 5Y XBRL factor and 2Y AI point-in-time backtest suites plus Event Study."""
    del paths
    idx = read_json(WEB_DATA / "index.json") or {}
    tickers = [str(c["ticker"]).upper() for c in idx.get("companies", []) if c.get("ticker")]
    if not tickers:
        tickers = list(cfg.universe.tickers)

    adj_prices, split_prices, splits_map = fetch_price_history(
        tickers, cfg.paths.processed, period="5y", refresh=refresh
    )
    records = load_point_in_time_records(tickers, splits_map=splits_map, web_data=WEB_DATA)
    measures = load_measure_catalog(WEB_DATA)

    suite_2y = _build_suite_payload(
        suite_id="suite_2y_ai",
        title="2-Year AI + Combined Factor Suite",
        subtitle="Walk-forward point-in-time simulation across scored FY2024-2026 10-K filings.",
        specs=[
            (
                "glaza_combined",
                "Glaza Combined (50% AI / 30% Quality / 20% Value)",
                True,
                {"ai": 0.5, "quality": 0.3, "growth": 0.0, "value": 0.2},
            ),
            ("ai_top", f"Top {top_n} AI Composite", True, None),
            ("ai_bottom", f"Bottom {top_n} AI Composite", True, None),
            ("equal_weight", "Universe Equal Weight", False, None),
            ("spy", "SPY Benchmark", False, None),
        ],
        records=records,
        adj_prices=adj_prices,
        split_prices=split_prices,
        start_date=SUITE_2Y_START,
        top_n=top_n,
        rebalance=rebalance,
        cost_bps=cost_bps,
    )

    suite_5y = _build_suite_payload(
        suite_id="suite_5y",
        title="5-Year XBRL Fundamental Factor Suite",
        subtitle="Point-in-time quantitative factors from 5 years of SEC 10-K filings.",
        specs=[
            ("quality_compounders", f"Quality Compounders (Top {top_n})", False, None),
            ("high_growth", f"High Revenue Growth (Top {top_n})", False, None),
            ("fcf_value", f"FCF / Earnings Yield Value (Top {top_n})", False, None),
            ("equal_weight", "Universe Equal Weight", False, None),
            ("spy", "SPY Benchmark", False, None),
        ],
        records=records,
        adj_prices=adj_prices,
        split_prices=split_prices,
        start_date=SUITE_5Y_START,
        top_n=top_n,
        rebalance=rebalance,
        cost_bps=cost_bps,
    )

    event_study = compute_event_study(records, adj_prices, measures)

    return {
        "generated_at": date.today().isoformat(),
        "config": {
            "top_n": top_n,
            "rebalance": rebalance,
            "cost_bps": cost_bps,
            "risk_free_rate": RISK_FREE_RATE,
            "universe_tickers": len(records),
            "total_filings": sum(len(v) for v in records.values()),
        },
        "suite_2y_ai": suite_2y,
        "suite_5y": suite_5y,
        "event_study": event_study,
    }


def run_custom_simulation(
    cfg: Config,
    paths: Any = None,
    suite: str = "2y",
    top_n: int = 8,
    rebalance: str = "quarterly",
    cost_bps: float = 10.0,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Run a custom weighted factor simulation against SPY and Universe Equal Weight."""
    del paths
    idx = read_json(WEB_DATA / "index.json") or {}
    tickers = [
        str(c["ticker"]).upper() for c in idx.get("companies", []) if c.get("ticker")
    ] or list(cfg.universe.tickers)
    adj_prices, split_prices, splits_map = fetch_price_history(
        tickers, cfg.paths.processed, period="5y", refresh=False
    )
    records = load_point_in_time_records(tickers, splits_map=splits_map, web_data=WEB_DATA)

    is_5y = suite == "5y"
    start = SUITE_5Y_START if is_5y else SUITE_2Y_START
    wmap = dict(weights or {"ai": 0.5, "quality": 0.3, "growth": 0.0, "value": 0.2})
    if is_5y:
        wmap["ai"] = 0.0
    if sum(max(0.0, float(v)) for v in wmap.values()) <= 0:
        wmap = {
            "ai": 0.0 if is_5y else 0.5,
            "quality": 0.5,
            "growth": 0.0,
            "value": 0.5 if is_5y else 0.2,
        }

    req_ai = (not is_5y) and float(wmap.get("ai", 0.0)) > 0
    sub = (
        f"Custom weights (AI {wmap.get('ai', 0):.0%} / "
        f"Quality {wmap.get('quality', 0):.0%} / "
        f"Growth {wmap.get('growth', 0):.0%} / "
        f"Value {wmap.get('value', 0):.0%})."
    )
    return _build_suite_payload(
        suite_id="custom_5y" if is_5y else "custom_2y",
        title="Custom Strategy Simulation",
        subtitle=sub,
        specs=[
            ("custom", f"Custom Top {top_n}", req_ai, wmap),
            ("equal_weight", "Universe Equal Weight", False, None),
            ("spy", "SPY Benchmark", False, None),
        ],
        records=records,
        adj_prices=adj_prices,
        split_prices=split_prices,
        start_date=start,
        top_n=top_n,
        rebalance=rebalance,
        cost_bps=cost_bps,
    )


def export_backtest(
    cfg: Config,
    paths: Any = None,
    refresh: bool = False,
    top_n: int = 8,
    rebalance: str = "quarterly",
    cost_bps: float = 10.0,
) -> dict[str, Any]:
    """Run full backtest and write web/data/backtest.json."""
    payload = run_full_backtest(
        cfg,
        paths=paths,
        refresh=refresh,
        top_n=top_n,
        rebalance=rebalance,
        cost_bps=cost_bps,
    )
    out_path = WEB_DATA / "backtest.json"
    write_json(out_path, payload)
    return {"path": str(out_path), "payload": payload}
