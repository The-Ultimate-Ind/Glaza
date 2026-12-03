"""XBRL facts -> clean annual financials, ratios and checks. Deterministic, no AI.

The four known XBRL problems and where each one is handled:

1. **Many tags for one concept** (``Revenues`` vs ``RevenueFromContractWithCustomer...``):
   :func:`pick` walks the fallback list from ``xbrl_tag_map.yaml`` and records the tag used.
2. **The same number in several filings** (each 10-K repeats two prior years, sometimes
   restated): :func:`annual_facts` keeps one fact per period, the most recently filed.
3. **Quarterly numbers inside 10-Ks**: :func:`annual_facts` keeps only durations of
   350-380 days (52/53-week years included).
4. **The ``fy`` field is the filing's year, not the period's**: :func:`fiscal_year_labels`
   reads each 10-K's own period end and the label the company gave it.

Missing values stay ``None`` (NaN in tables) with a reason. Nothing is filled with zero.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

from .config import Concept

ANNUAL_FORMS = {"10-K", "10-K/A"}
MIN_ANNUAL_DAYS, MAX_ANNUAL_DAYS = 350, 380

Status = Literal["reported", "derived", "computed", "missing", "not_meaningful"]
StatementType = Literal["standard", "bank", "insurer"]

NOT_MEANINGFUL: dict[str, dict[str, str]] = {
    "bank": {
        "cost_of_revenue": "Banks report interest expense and provisions, not cost of revenue.",
        "gross_profit": "Banks have no gross profit line.",
        "operating_income": "Banks do not report operating income.",
        "current_assets": "Bank balance sheets are not split into current and noncurrent.",
        "current_liabilities": "Bank balance sheets are not split into current and noncurrent.",
        "gross_margin": "Banks have no gross profit line.",
        "operating_margin": "Banks do not report operating income.",
        "current_ratio": "Bank balance sheets are not split into current and noncurrent.",
        "debt_to_equity": "Deposits and trading liabilities make debt-to-equity "
        "incomparable for banks.",
        "free_cash_flow": "Bank operating cash flow mixes lending and trading flows.",
    },
    "insurer": {
        "cost_of_revenue": "Insurers report claims and benefits, not cost of revenue.",
        "gross_profit": "Insurers have no gross profit line.",
        "current_assets": "Insurer balance sheets are not split into current and noncurrent.",
        "current_liabilities": "Insurer balance sheets are not split into current and noncurrent.",
        "gross_margin": "Insurers have no gross profit line.",
        "current_ratio": "Insurer balance sheets are not split into current and noncurrent.",
    },
}

RATIO_UNITS = {
    "gross_margin": "ratio",
    "operating_margin": "ratio",
    "net_margin": "ratio",
    "roe": "ratio",
    "roa": "ratio",
    "debt_to_equity": "ratio",
    "current_ratio": "ratio",
    "free_cash_flow": "USD",
    "revenue_yoy": "ratio",
    "net_income_yoy": "ratio",
}


@dataclass
class Value:
    """One number plus where it came from. The website shows ``tag`` and ``note`` on hover."""

    value: float | None
    unit: str
    status: Status
    tag: str | None = None
    source_accession: str | None = None
    source_filed: str | None = None
    note: str | None = None

    @property
    def ok(self) -> bool:
        return self.value is not None and self.status in ("reported", "derived", "computed")


@dataclass
class Check:
    name: str
    fiscal_year: int
    status: Literal["pass", "fail", "not_testable"]
    detail: str


@dataclass
class FiscalYearData:
    fiscal_year: int
    period_start: pd.Timestamp | None
    period_end: pd.Timestamp
    line_items: dict[str, Value] = field(default_factory=dict)
    ratios: dict[str, Value] = field(default_factory=dict)


@dataclass
class PeriodLabel:
    fiscal_year: int
    accession: str  # the 10-K whose own period this is
    filed: str


def facts_to_frame(companyfacts: dict, concepts: dict[str, Concept]) -> pd.DataFrame:
    """Flatten SEC companyfacts JSON into one row per fact, for the tags we use only."""
    wanted = {_split_tag(tag) for c in concepts.values() for tag in c.tags}
    rows = []
    for taxonomy, tags in companyfacts.get("facts", {}).items():
        for tag, body in tags.items():
            if (taxonomy, tag) not in wanted:
                continue
            for unit, facts in body.get("units", {}).items():
                for f in facts:
                    rows.append(
                        (
                            taxonomy,
                            tag,
                            unit,
                            f.get("start"),
                            f["end"],
                            f["val"],
                            f.get("fy"),
                            f.get("fp"),
                            f.get("form"),
                            f.get("filed"),
                            f.get("accn"),
                        )
                    )
    df = pd.DataFrame(
        rows,
        columns=[
            "taxonomy",
            "tag",
            "unit",
            "start",
            "end",
            "val",
            "fy",
            "fp",
            "form",
            "filed",
            "accn",
        ],
    )
    df["start"] = pd.to_datetime(df["start"])
    df["end"] = pd.to_datetime(df["end"])
    return df


def annual_facts(df: pd.DataFrame) -> pd.DataFrame:
    """Keep 10-K facts that describe a full year (or a year-end balance), one per period."""
    df = df[df["form"].isin(ANNUAL_FORMS)].copy()
    days = (df["end"] - df["start"]).dt.days
    is_duration = df["start"].notna()
    df = df[~is_duration | days.between(MIN_ANNUAL_DAYS, MAX_ANNUAL_DAYS)]
    df = df.sort_values(["filed", "accn"], ascending=False, kind="stable")
    return df.drop_duplicates(subset=["taxonomy", "tag", "unit", "start", "end"], keep="first")


def fiscal_year_labels(df: pd.DataFrame) -> dict[pd.Timestamp, PeriodLabel]:
    """Map each 10-K's own period end to the fiscal year the company gave it."""
    tenk = df[(df["form"] == "10-K") & df["start"].notna()]
    days = (tenk["end"] - tenk["start"]).dt.days
    tenk = tenk[days.between(MIN_ANNUAL_DAYS, MAX_ANNUAL_DAYS)]
    labels: dict[pd.Timestamp, PeriodLabel] = {}
    for accn, group in tenk.groupby("accn"):
        period_end = group["end"].max()
        fy_values = group.loc[group["end"] == period_end, "fy"].dropna()
        if fy_values.empty:
            continue
        fy = int(Counter(fy_values).most_common(1)[0][0])
        filed = str(group["filed"].iloc[0])
        current = labels.get(period_end)
        if current is None or filed > current.filed:
            labels[period_end] = PeriodLabel(fy, str(accn), filed)
    return labels


def fallback_fiscal_year(period_end: pd.Timestamp) -> int:
    """Used only when no 10-K labels a period."""
    if period_end.month == 1 and period_end.day <= 7:
        return period_end.year - 1
    return period_end.year


class FactIndex:
    """Facts grouped by (taxonomy, tag) so each lookup scans one small table."""

    def __init__(self, annual: pd.DataFrame) -> None:
        self._groups = {key: g for key, g in annual.groupby(["taxonomy", "tag"])}

    def lookup(
        self,
        tag: str,
        unit: str,
        period: str,
        period_end: pd.Timestamp,
        accession: str | None,
    ) -> pd.Series | None:
        taxonomy, name = _split_tag(tag)
        g = self._groups.get((taxonomy, name))
        if g is None:
            return None
        g = g[g["unit"] == unit]
        if taxonomy == "dei":
            g = g[g["accn"] == accession] if accession else g.iloc[0:0]
        elif period == "instant":
            g = g[g["start"].isna() & (g["end"] == period_end)]
        else:
            g = g[g["start"].notna() & (g["end"] == period_end)]
        return None if g.empty else g.iloc[0]

    def annual_ends(self) -> set[pd.Timestamp]:
        return {e for g in self._groups.values() for e in g.loc[g["start"].notna(), "end"]}

    def period_start(self, period_end: pd.Timestamp) -> pd.Timestamp | None:
        starts = Counter()
        for g in self._groups.values():
            hit = g[g["start"].notna() & (g["end"] == period_end)]
            starts.update(hit["start"].tolist())
        return starts.most_common(1)[0][0] if starts else None


def pick(
    index: FactIndex, concept: Concept, period_end: pd.Timestamp, accession: str | None
) -> Value:
    """First tag in the fallback list that has a value for this period wins."""
    for tag in concept.tags:
        row = index.lookup(tag, concept.unit, concept.period, period_end, accession)
        if row is not None:
            return Value(
                float(row["val"]),
                concept.unit,
                "reported",
                tag=tag,
                source_accession=str(row["accn"]),
                source_filed=str(row["filed"]),
            )
    return Value(
        None,
        concept.unit,
        "missing",
        note="None of the tags in xbrl_tag_map.yaml is reported for this period.",
    )


def derive_line_items(items: dict[str, Value]) -> None:
    """Fill a few totals that companies often do not tag, and say how (status 'derived')."""

    def derived(value: float, unit: str, note: str) -> Value:
        return Value(value, unit, "derived", note=note)

    rev, cost = items["revenue"], items["cost_of_revenue"]
    if not items["gross_profit"].ok and rev.ok and cost.ok:
        items["gross_profit"] = derived(
            rev.value - cost.value, "USD", "Revenue minus cost of revenue."
        )

    if not items["equity_incl_nci"].ok and items["equity"].ok:
        items["equity_incl_nci"] = derived(
            items["equity"].value,
            "USD",
            "No noncontrolling interests reported; equals shareholders' equity.",
        )

    equity_total = items["equity_incl_nci"] if items["equity_incl_nci"].ok else items["equity"]
    if not items["total_liabilities"].ok and items["liabilities_and_equity"].ok and equity_total.ok:
        items["total_liabilities"] = derived(
            items["liabilities_and_equity"].value - equity_total.value,
            "USD",
            "Not reported; derived as total liabilities and equity minus total equity "
            "(includes any temporary equity).",
        )

    ltd, nc, cur = (
        items["long_term_debt"],
        items["long_term_debt_noncurrent"],
        items["long_term_debt_current"],
    )
    if not ltd.ok and nc.ok:
        if cur.ok:
            items["long_term_debt"] = derived(
                nc.value + cur.value, "USD", "Noncurrent plus current portion."
            )
        else:
            items["long_term_debt"] = derived(
                nc.value, "USD", "Noncurrent portion only; current portion not reported."
            )

    ltd, std = items["long_term_debt"], items["short_term_debt"]
    if items["total_debt"].ok:
        pass
    elif ltd.ok and std.ok:
        items["total_debt"] = derived(
            ltd.value + std.value,
            "USD",
            f"Long-term debt incl. current portion + {std.tag}.",
        )
    elif ltd.ok:
        items["total_debt"] = derived(
            ltd.value,
            "USD",
            "Long-term debt incl. current portion; no short-term borrowings reported. "
            "Excludes leases.",
        )
    elif std.ok:
        items["total_debt"] = derived(
            std.value,
            "USD",
            "Short-term borrowings only; no long-term debt reported.",
        )
    else:
        items["total_debt"] = Value(
            None, "USD", "missing", note="No debt tag reported for this period."
        )


def apply_not_meaningful(values: dict[str, Value], statement_type: StatementType) -> None:
    for name, reason in NOT_MEANINGFUL.get(statement_type, {}).items():
        if name in values:
            values[name] = Value(None, values[name].unit, "not_meaningful", note=reason)


def _missing(unit: str, *inputs: tuple[str, Value]) -> Value:
    bad = [name for name, v in inputs if not v.ok]
    return Value(None, unit, "missing", note="Input not available: " + ", ".join(bad) + ".")


def safe_ratio(num: Value, den: Value, num_name: str, den_name: str) -> Value:
    if not (num.ok and den.ok):
        return _missing("ratio", (num_name, num), (den_name, den))
    if den.value == 0:
        return Value(None, "ratio", "missing", note=f"{den_name} is zero.")
    return Value(num.value / den.value, "ratio", "computed")


def average(current: Value, prior: Value | None) -> tuple[Value, str]:
    """Average of opening and closing balance; falls back to the closing balance."""
    if prior is not None and current.ok and prior.ok:
        return Value((current.value + prior.value) / 2, current.unit, "computed"), "average"
    return current, "year-end"


def growth(current: Value, prior: Value | None, name: str) -> Value:
    if prior is None or not (current.ok and prior.ok):
        return Value(None, "ratio", "missing", note=f"Prior-year {name} not available.")
    if prior.value <= 0:
        return Value(
            None,
            "ratio",
            "not_meaningful",
            note=f"Prior-year {name} is zero or negative, so growth is not meaningful.",
        )
    return Value(current.value / prior.value - 1, "ratio", "computed")


def compute_ratios(items: dict[str, Value], prior: dict[str, Value] | None) -> dict[str, Value]:
    p = prior or {}
    rev, ni = items["revenue"], items["net_income"]
    r: dict[str, Value] = {
        "gross_margin": safe_ratio(items["gross_profit"], rev, "gross profit", "revenue"),
        "operating_margin": safe_ratio(
            items["operating_income"], rev, "operating income", "revenue"
        ),
        "net_margin": safe_ratio(ni, rev, "net income", "revenue"),
        "current_ratio": safe_ratio(
            items["current_assets"],
            items["current_liabilities"],
            "current assets",
            "current liabilities",
        ),
    }

    avg_equity, basis = average(items["equity"], p.get("equity"))
    balances = [v for v in (items["equity"], p.get("equity")) if v is not None and v.ok]
    if any(v.value <= 0 for v in balances):
        r["roe"] = Value(
            None,
            "ratio",
            "not_meaningful",
            note="Shareholders' equity is zero or negative at one of the year ends, "
            "so ROE is not meaningful.",
        )
    else:
        r["roe"] = safe_ratio(ni, avg_equity, "net income", "equity")
        if r["roe"].ok:
            r["roe"].note = f"Net income / {basis} shareholders' equity."

    avg_assets, basis = average(items["total_assets"], p.get("total_assets"))
    r["roa"] = safe_ratio(ni, avg_assets, "net income", "total assets")
    if r["roa"].ok:
        r["roa"].note = f"Net income / {basis} total assets."

    equity = items["equity"]
    if equity.ok and equity.value <= 0:
        r["debt_to_equity"] = Value(
            None, "ratio", "not_meaningful", note="Shareholders' equity is zero or negative."
        )
    else:
        r["debt_to_equity"] = safe_ratio(items["total_debt"], equity, "total debt", "equity")

    ocf, capex = items["operating_cash_flow"], items["capex"]
    if ocf.ok and capex.ok:
        r["free_cash_flow"] = Value(
            ocf.value - capex.value,
            "USD",
            "computed",
            note="Operating cash flow minus capital expenditure.",
        )
    else:
        r["free_cash_flow"] = _missing("USD", ("operating cash flow", ocf), ("capex", capex))

    r["revenue_yoy"] = growth(rev, p.get("revenue"), "revenue")
    r["net_income_yoy"] = growth(ni, p.get("net_income"), "net income")
    return r


def run_checks(year: FiscalYearData) -> list[Check]:
    it, fy, out = year.line_items, year.fiscal_year, []

    assets, liab = it["total_assets"], it["total_liabilities"]
    if not assets.ok or not liab.ok:
        out.append(Check("balance_sheet", fy, "not_testable", "Assets or liabilities missing."))
    elif liab.status == "derived":
        out.append(
            Check(
                "balance_sheet",
                fy,
                "not_testable",
                "Total liabilities is derived from the balance sheet total, so the "
                "identity holds by construction.",
            )
        )
    else:
        gaps = []
        for label, eq in (
            ("incl. noncontrolling interests", it["equity_incl_nci"]),
            ("parent only", it["equity"]),
        ):
            if eq.ok:
                gaps.append((abs(assets.value - liab.value - eq.value) / assets.value, label))
        if not gaps:
            out.append(Check("balance_sheet", fy, "not_testable", "Equity missing."))
        else:
            gap, label = min(gaps)
            status = "pass" if gap <= 0.01 else "fail"
            out.append(
                Check(
                    "balance_sheet",
                    fy,
                    status,
                    f"Assets vs liabilities + equity ({label}): gap {gap:.2%} (tolerance 1%).",
                )
            )

    gp, rev, cost = it["gross_profit"], it["revenue"], it["cost_of_revenue"]
    if gp.status == "reported" and rev.ok and cost.ok and rev.value:
        gap = abs(gp.value - (rev.value - cost.value)) / abs(rev.value)
        out.append(
            Check(
                "gross_profit",
                fy,
                "pass" if gap <= 0.01 else "fail",
                f"Gross profit vs revenue - cost of revenue: gap {gap:.2%} (tolerance 1%).",
            )
        )

    eps, ni, shares = it["eps_diluted"], it["net_income"], it["weighted_diluted_shares"]
    if eps.ok and ni.ok and shares.ok and shares.value and eps.value:
        implied = ni.value / shares.value
        gap = abs(eps.value - implied) / abs(eps.value)
        detail = (
            f"Diluted EPS {eps.value:.2f} vs net income / diluted shares {implied:.2f}: "
            f"gap {gap:.1%} (tolerance 5%)."
        )
        if gap > 0.05:
            detail += (
                " Common causes: preferred dividends, several share classes, "
                "or EPS stated per class-A share."
            )
        out.append(Check("eps", fy, "pass" if gap <= 0.05 else "fail", detail))
    return out


def build_financials(
    companyfacts: dict,
    concepts: dict[str, Concept],
    report_dates: list[pd.Timestamp],
    statement_type: StatementType = "standard",
) -> tuple[list[FiscalYearData], list[Check]]:
    """All V1 numbers for one company."""
    raw = facts_to_frame(companyfacts, concepts)
    labels = fiscal_year_labels(raw)
    index = FactIndex(annual_facts(raw))

    period_ends = [_match_period(d, labels) for d in sorted(report_dates)]
    known = sorted(e for e in labels if e < period_ends[0])
    if known:
        prior_end = known[-1]
    else:
        earlier = [
            e
            for e in index.annual_ends()
            if MIN_ANNUAL_DAYS <= (period_ends[0] - e).days <= MAX_ANNUAL_DAYS
        ]
        prior_end = max(earlier) if earlier else None

    def year_data(end: pd.Timestamp) -> FiscalYearData:
        label = labels.get(end)
        fy = label.fiscal_year if label else fallback_fiscal_year(end)
        items = {
            name: pick(index, c, end, label.accession if label else None)
            for name, c in concepts.items()
        }
        derive_line_items(items)
        return FiscalYearData(fy, index.period_start(end), end, items)

    prior = year_data(prior_end) if prior_end is not None else None
    years, checks = [], []
    for end in period_ends:
        year = year_data(end)
        year.ratios = compute_ratios(year.line_items, prior.line_items if prior else None)
        checks.extend(run_checks(year))
        apply_not_meaningful(year.line_items, statement_type)
        apply_not_meaningful(year.ratios, statement_type)
        years.append(year)
        prior = year
    return years, checks


def statement_type_for(sic: int | None, statement_types: dict[str, list[int]]) -> StatementType:
    for kind, codes in statement_types.items():
        if sic is not None and sic in codes:
            return kind  # type: ignore[return-value]
    return "standard"


def _match_period(
    report_date: pd.Timestamp, labels: dict[pd.Timestamp, PeriodLabel]
) -> pd.Timestamp:
    """Submissions' report date normally equals the XBRL period end; allow a few days."""
    if report_date in labels:
        return report_date
    close = [e for e in labels if abs((e - report_date).days) <= 7]
    return min(close, key=lambda e: abs((e - report_date).days)) if close else report_date


def _split_tag(tag: str) -> tuple[str, str]:
    return ("dei", tag[4:]) if tag.startswith("dei:") else ("us-gaap", tag)
