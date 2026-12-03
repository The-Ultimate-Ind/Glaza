"""Tests for the V1 number rules, on a small hand-made companyfacts file."""

from __future__ import annotations

import pandas as pd
import pytest

from glaza.config import load_tag_map
from glaza.financials import (
    Value,
    build_financials,
    compute_ratios,
    fallback_fiscal_year,
    statement_type_for,
)

FILINGS = {"A1": ("2024-02-20", 2023), "A2": ("2025-02-20", 2024), "A3": ("2026-02-20", 2025)}
YEAR = {
    2022: ("2022-01-01", "2022-12-31"),
    2023: ("2023-01-01", "2023-12-31"),
    2024: ("2024-01-01", "2024-12-31"),
    2025: ("2025-01-01", "2025-12-31"),
}


def flow(val, year, accn):
    start, end = YEAR[year]
    filed, fy = FILINGS[accn]
    return {
        "start": start,
        "end": end,
        "val": val,
        "fy": fy,
        "fp": "FY",
        "form": "10-K",
        "filed": filed,
        "accn": accn,
    }


def balance(val, year, accn):
    f = flow(val, year, accn)
    del f["start"]
    return f


def companyfacts(overrides: dict | None = None) -> dict:
    tags = {
        "Revenues": [
            flow(95, 2023, "A1"),
            flow(100, 2024, "A2"),
            flow(95, 2023, "A2"),
            flow(120, 2025, "A3"),
            flow(105, 2024, "A3"),
            flow(95, 2023, "A3"),
            {
                "start": "2025-10-01",
                "end": "2025-12-31",
                "val": 35,
                "fy": 2025,
                "fp": "FY",
                "form": "10-K",
                "filed": "2026-02-20",
                "accn": "A3",
            },
        ],
        "SalesRevenueNet": [flow(80, 2022, "A1")],
        "CostOfRevenue": [flow(50, 2023, "A1"), flow(55, 2024, "A2")],
        "NetIncomeLoss": [
            flow(8, 2022, "A1"),
            flow(10, 2023, "A1"),
            flow(12, 2024, "A2"),
            flow(18, 2025, "A3"),
        ],
        "Assets": [
            balance(180, 2022, "A1"),
            balance(200, 2023, "A1"),
            balance(220, 2024, "A2"),
            balance(240, 2025, "A3"),
        ],
        "Liabilities": [
            balance(120, 2023, "A1"),
            balance(130, 2024, "A2"),
            balance(150, 2025, "A3"),
        ],
        "StockholdersEquity": [
            balance(70, 2022, "A1"),
            balance(80, 2023, "A1"),
            balance(90, 2024, "A2"),
            balance(90, 2025, "A3"),
        ],
        "LongTermDebt": [balance(40, 2023, "A1"), balance(45, 2024, "A2"), balance(45, 2025, "A3")],
        "NetCashProvidedByUsedInOperatingActivities": [
            flow(20, 2023, "A1"),
            flow(22, 2024, "A2"),
            flow(30, 2025, "A3"),
        ],
        "PaymentsToAcquirePropertyPlantAndEquipment": [
            flow(5, 2023, "A1"),
            flow(6, 2024, "A2"),
            flow(7, 2025, "A3"),
        ],
    }
    tags.update(overrides or {})
    us_gaap = {tag: {"units": {"USD": rows}} for tag, rows in tags.items()}
    return {"facts": {"us-gaap": us_gaap}}


REPORT_DATES = [
    pd.Timestamp("2023-12-31"),
    pd.Timestamp("2024-12-31"),
    pd.Timestamp("2025-12-31"),
]


@pytest.fixture(scope="module")
def concepts():
    return load_tag_map()


@pytest.fixture(scope="module")
def result(concepts):
    years, checks = build_financials(companyfacts(), concepts, REPORT_DATES)
    return {y.fiscal_year: y for y in years}, checks


def test_fiscal_years_come_from_each_10k_not_the_fy_field(result):
    years, _ = result
    assert sorted(years) == [2023, 2024, 2025]


def test_restated_value_from_newest_filing_wins(result):
    years, _ = result
    rev = years[2024].line_items["revenue"]
    assert rev.value == 105 and rev.source_accession == "A3"


def test_quarterly_facts_inside_10k_are_ignored(result):
    years, _ = result
    assert years[2025].line_items["revenue"].value == 120


def test_tag_fallback_is_used_and_recorded(result):
    years, _ = result
    assert years[2023].ratios["revenue_yoy"].value == pytest.approx(95 / 80 - 1)


def test_missing_values_stay_missing_never_zero(result):
    years, _ = result
    items, ratios = years[2025].line_items, years[2025].ratios
    assert items["cost_of_revenue"].value is None
    assert items["cost_of_revenue"].status == "missing"
    assert items["gross_profit"].value is None
    assert ratios["gross_margin"].status == "missing"
    assert "gross profit" in ratios["gross_margin"].note


def test_gross_profit_derived_when_not_tagged(result):
    years, _ = result
    gp = years[2024].line_items["gross_profit"]
    assert gp.status == "derived" and gp.value == 105 - 55


def test_ratio_math(result):
    years, _ = result
    r = years[2025].ratios
    assert r["net_margin"].value == pytest.approx(18 / 120)
    assert r["roe"].value == pytest.approx(18 / ((90 + 90) / 2))
    assert r["roa"].value == pytest.approx(18 / ((240 + 220) / 2))
    assert r["debt_to_equity"].value == pytest.approx(45 / 90)
    assert r["free_cash_flow"].value == 30 - 7
    assert r["revenue_yoy"].value == pytest.approx(120 / 105 - 1)
    assert r["net_income_yoy"].value == pytest.approx(18 / 12 - 1)


def test_balance_sheet_check_passes(result):
    _, checks = result
    fy2025 = [c for c in checks if c.name == "balance_sheet" and c.fiscal_year == 2025][0]
    assert fy2025.status == "pass"


def test_balance_sheet_check_fails_on_a_gap(concepts):
    bad = companyfacts(
        {
            "Liabilities": [
                balance(120, 2023, "A1"),
                balance(130, 2024, "A2"),
                balance(100, 2025, "A3"),
            ]
        }
    )
    _, checks = build_financials(bad, concepts, REPORT_DATES)
    fy2025 = [c for c in checks if c.name == "balance_sheet" and c.fiscal_year == 2025][0]
    assert fy2025.status == "fail"


def test_negative_equity_makes_roe_not_meaningful():
    items = {
        k: Value(1.0, "USD", "reported")
        for k in (
            "revenue",
            "net_income",
            "gross_profit",
            "operating_income",
            "current_assets",
            "current_liabilities",
            "total_assets",
            "total_debt",
            "operating_cash_flow",
            "capex",
        )
    }
    items["equity"] = Value(-3.0, "USD", "reported")
    prior = {"equity": Value(3.3, "USD", "reported")}
    r = compute_ratios(items, prior)
    assert r["roe"].status == "not_meaningful" and r["roe"].value is None
    assert r["debt_to_equity"].status == "not_meaningful"


def test_growth_after_a_loss_is_not_meaningful():
    items = {
        k: Value(1.0, "USD", "reported")
        for k in (
            "revenue",
            "net_income",
            "gross_profit",
            "operating_income",
            "current_assets",
            "current_liabilities",
            "total_assets",
            "total_debt",
            "operating_cash_flow",
            "capex",
            "equity",
        )
    }
    r = compute_ratios(items, {"net_income": Value(-5.0, "USD", "reported")})
    assert r["net_income_yoy"].status == "not_meaningful"


def test_banks_get_not_meaningful_instead_of_wrong_ratios(concepts):
    years, _ = build_financials(companyfacts(), concepts, REPORT_DATES, statement_type="bank")
    fy = {y.fiscal_year: y for y in years}[2024]
    assert fy.ratios["gross_margin"].status == "not_meaningful"
    assert fy.ratios["current_ratio"].status == "not_meaningful"
    assert fy.ratios["net_margin"].status == "computed"


def test_statement_type_from_sic():
    types = {"bank": [6021], "insurer": [6331]}
    assert statement_type_for(6021, types) == "bank"
    assert statement_type_for(6331, types) == "insurer"
    assert statement_type_for(3571, types) == "standard"
    assert statement_type_for(None, types) == "standard"


@pytest.mark.parametrize(
    "end, fy",
    [
        ("2021-01-02", 2020),
        ("2026-01-25", 2026),
        ("2025-09-27", 2025),
    ],
)
def test_fallback_fiscal_year(end, fy):
    assert fallback_fiscal_year(pd.Timestamp(end)) == fy
