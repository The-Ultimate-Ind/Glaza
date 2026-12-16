"""Unit tests for Glaza's point-in-time backtesting engine, CLI, and server API."""

from __future__ import annotations

import pandas as pd
import pytest

from glaza import backtest, cli, config


def _snap(
    ticker: str,
    fy: int,
    filing_date: str,
    roe: float = 0.2,
    op_m: float = 0.2,
    fcf: float = 1e9,
    rev: float = 5e9,
    rev_yoy: float = 0.1,
    shares: float = 1e8,
    ai: float | None = None,
    ai_measures: dict[str, float] | None = None,
) -> backtest.FilingSnapshot:
    return backtest.FilingSnapshot(
        ticker=ticker,
        name=ticker,
        sector="Tech",
        statement_type="standard",
        fiscal_year=fy,
        period_end=f"{fy - 1}-12-31",
        filing_date=filing_date,
        revenue=rev,
        net_income=rev * op_m * 0.8,
        operating_margin=op_m,
        net_margin=op_m * 0.8,
        roe=roe,
        free_cash_flow=fcf,
        fcf_margin=fcf / rev if rev else None,
        revenue_yoy=rev_yoy,
        diluted_shares=shares,
        ai_composite=ai,
        ai_measures=ai_measures or {},
    )


def test_zero_lookahead_enforced():
    snaps = [
        _snap("AAA", 2023, "2023-02-15", ai=None),
        _snap("AAA", 2024, "2024-02-15", ai=7.5),
        _snap("AAA", 2025, "2025-02-20", ai=8.5),
    ]
    # Before first filing -> None
    assert backtest.latest_snapshot(snaps, "2023-02-15") is None
    # Day AFTER 2023 filing -> FY2023
    s1 = backtest.latest_snapshot(snaps, "2023-02-16")
    assert s1 is not None and s1.fiscal_year == 2023
    # With require_ai=True before 2024 AI filing -> still None
    assert backtest.latest_snapshot(snaps, "2024-02-15", require_ai=True) is None
    # Day strictly after 2024 AI filing -> FY2024
    s2 = backtest.latest_snapshot(snaps, "2024-02-16", require_ai=True)
    assert s2 is not None and s2.fiscal_year == 2024
    # Same day as FY2025 filing must NOT see FY2025 yet
    s3 = backtest.latest_snapshot(snaps, "2025-02-20", require_ai=True)
    assert s3 is not None and s3.fiscal_year == 2024
    s4 = backtest.latest_snapshot(snaps, "2025-02-21", require_ai=True)
    assert s4 is not None and s4.fiscal_year == 2025


def test_split_share_harmonization():
    snaps = [
        _snap("NVDA", 2022, "2022-03-18", shares=2.5e9),  # un-restated pre-10:1 split
        _snap("NVDA", 2023, "2023-02-24", shares=25.0e9),  # already restated
        _snap("NVDA", 2025, "2025-02-26", shares=24.8e9),
    ]
    splits = [("2024-06-10", 10.0)]
    backtest._harmonize_split_shares(snaps, splits)
    assert snaps[0].diluted_shares == pytest.approx(25.0e9)
    assert snaps[1].diluted_shares == pytest.approx(25.0e9)
    assert snaps[2].diluted_shares == pytest.approx(24.8e9)


def test_simulate_portfolio_returns_and_tx_costs():
    dates = pd.date_range("2025-01-02", "2025-07-15", freq="B")
    # AAA rises steadily (+0.2%/day), BBB flat (0%), CCC down (-0.1%/day), SPY flat
    n = len(dates)
    adj = pd.DataFrame(
        {
            "AAA": [100.0 * (1.002**i) for i in range(n)],
            "BBB": [100.0 for _ in range(n)],
            "CCC": [100.0 * (0.999**i) for i in range(n)],
            "SPY": [100.0 for _ in range(n)],
        },
        index=dates,
    )
    records = {
        "AAA": [
            _snap("AAA", 2024, "2024-03-01", ai=8.5, roe=0.35),
            _snap("AAA", 2025, "2025-03-01", ai=4.5, roe=0.10),  # flips rank before Q2 rebalance
        ],
        "BBB": [_snap("BBB", 2024, "2024-03-01", ai=7.0, roe=0.25)],
        "CCC": [_snap("CCC", 2024, "2024-03-01", ai=6.0, roe=0.15)],
    }

    res_zero = backtest.simulate_portfolio(
        "ai_top",
        "AI Top",
        records,
        adj,
        adj,
        start_date="2025-01-02",
        top_n=1,
        cost_bps=0.0,
        require_ai=True,
    )
    res_cost = backtest.simulate_portfolio(
        "ai_top",
        "AI Top",
        records,
        adj,
        adj,
        start_date="2025-01-02",
        top_n=1,
        cost_bps=50.0,
        require_ai=True,
    )
    # Initial holding was AAA, flips to BBB on 2025-04-01
    assert res_zero["current_holdings"][0]["ticker"] == "BBB"
    assert res_zero["rebalance_count"] == 3
    assert res_zero["nav_series"].iloc[-1] > res_cost["nav_series"].iloc[-1]


def test_event_study_and_spearman_ic():
    dates = pd.date_range("2025-01-02", "2025-12-31", freq="B")
    # SPY flat at 100. Six tickers have monotonic 30d+ returns matching their AI score
    df_cols: dict[str, list[float]] = {"SPY": [100.0] * len(dates)}
    scores = [4.0, 5.0, 6.0, 7.0, 8.0, 9.0]
    records: dict[str, list[backtest.FilingSnapshot]] = {}
    for k, sc in enumerate(scores):
        sym = f"T{k}"
        daily_rate = 0.0005 * (k + 1)
        df_cols[sym] = [100.0 * ((1.0 + daily_rate) ** i) for i in range(len(dates))]
        records[sym] = [
            _snap(sym, 2025, "2025-02-01", ai=sc, ai_measures={"mdna_tone": sc}),
        ]

    adj = pd.DataFrame(df_cols, index=dates)
    measures = [{"id": "mdna_tone", "name": "MD&A Tone", "category": "Tone"}]
    es = backtest.compute_event_study(records, adj, measures)

    assert es["n_events"] == 6
    # Entry must be strictly after 2025-02-01 (Saturday) -> Monday 2025-02-03
    assert es["events"][0]["entry_date"] == "2025-02-03"
    assert es["composite_ic"]["30d"]["ic"] == pytest.approx(1.0)
    assert es["measure_ics"][0]["ic_90d"] == pytest.approx(1.0)
    top = next(t for t in es["terciles"] if t["bucket"] == "Top")
    bot = next(t for t in es["terciles"] if t["bucket"] == "Bottom")
    assert top["horizons"]["90d"]["mean_excess"] > bot["horizons"]["90d"]["mean_excess"]


def test_backtest_cli_and_custom_runner(monkeypatch, tmp_path):
    ap = cli.build_parser()
    args = ap.parse_args(["backtest", "--top-n", "5", "--rebalance", "monthly", "--cost-bps", "15"])
    assert args.top_n == 5
    assert args.rebalance == "monthly"
    assert args.cost_bps == 15.0

    # Fast local smoke check using existing web/data and cached prices if present
    cfg = config.load_config()
    adj_cache = cfg.paths.processed / backtest.ADJ_CACHE_NAME
    if adj_cache.exists():
        res = backtest.run_custom_simulation(
            cfg,
            suite="2y",
            top_n=6,
            rebalance="monthly",
            cost_bps=10.0,
            weights={"ai": 0.4, "quality": 0.4, "growth": 0.1, "value": 0.1},
        )
        assert res["id"] == "custom_2y"
        assert len(res["strategies"]) == 3
        assert len(res["dates"]) > 20
