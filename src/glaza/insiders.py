"""SEC EDGAR Form 4 insider trading parser & 12-month aggregation."""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from lxml import etree

from .config import Config
from .fetch import ARCHIVES_URL, SecClient
from .jobs import write_json
from .universe import resolve_universe

log = logging.getLogger(__name__)
MAX_FORM4_FILINGS = 15
LOOKBACK_DAYS = 365


def _text(node: etree._Element | None, xpath: str) -> str:
    if node is None:
        return ""
    val = node.xpath(f"string({xpath})")
    return str(val).strip() if val else ""


def _num(val: str) -> float | None:
    if not val:
        return None
    try:
        return float(val.replace(",", ""))
    except ValueError:
        return None


def parse_form4_xml(
    xml_bytes: bytes, accession: str, filing_date: str, sec_url: str
) -> list[dict[str, Any]]:
    """Parse one SEC Form 4 XML document into normalized transaction rows."""
    root = etree.fromstring(xml_bytes)
    owner = root.find(".//reportingOwner")
    name = _text(owner, "reportingOwnerId/rptOwnerName") or "Unknown insider"
    is_dir = _text(owner, "reportingOwnerRelationship/isDirector") in {"1", "true", "True"}
    is_off = _text(owner, "reportingOwnerRelationship/isOfficer") in {"1", "true", "True"}
    title = _text(owner, "reportingOwnerRelationship/officerTitle") or (
        "Director" if is_dir else ("Officer" if is_off else "10% Owner")
    )

    txs: list[dict[str, Any]] = []
    for tx in root.findall(".//nonDerivativeTable/nonDerivativeTransaction"):
        tx_date = _text(tx, "transactionDate/value") or filing_date
        code = _text(tx, "transactionCoding/transactionCode").upper()
        ad = _text(tx, "transactionAmounts/transactionAcquiredDisposedCode/value").upper()
        shares = _num(_text(tx, "transactionAmounts/transactionShares/value"))
        price = _num(_text(tx, "transactionAmounts/transactionPricePerShare/value"))
        owned_after = _num(
            _text(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")
        )
        value_usd = round(shares * price, 2) if (shares is not None and price is not None) else None
        txs.append(
            {
                "accession": accession,
                "filing_date": filing_date,
                "transaction_date": tx_date,
                "insider": name,
                "role": title,
                "is_director": is_dir,
                "is_officer": is_off,
                "code": code,
                "acquired_disposed": ad,
                "shares": shares,
                "price": price,
                "value_usd": value_usd,
                "shares_after": owned_after,
                "sec_url": sec_url,
            }
        )
    return txs


def _recent_form4_index(sub_data: dict[str, Any], cik: int, cutoff: date) -> list[dict[str, str]]:
    recent = (sub_data.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    accs = recent.get("accessionNumber") or []
    dates = recent.get("filingDate") or []
    docs = recent.get("primaryDocument") or []
    out: list[dict[str, str]] = []
    for form, acc, fdate, doc in zip(forms, accs, dates, docs, strict=False):
        if form not in {"4", "4/A"}:
            continue
        try:
            d = date.fromisoformat(fdate)
        except ValueError:
            continue
        if d < cutoff:
            continue
        # SEC submissions prefixes XSL folder (e.g. xslF345X06/form4.xml) — strip to raw XML
        raw_doc = str(doc).split("/")[-1]
        if not raw_doc.lower().endswith(".xml"):
            continue
        nodash = str(acc).replace("-", "")
        out.append(
            {
                "accession": str(acc),
                "filing_date": str(fdate),
                "raw_doc": raw_doc,
                "xml_url": ARCHIVES_URL.format(cik=cik, accession_nodash=nodash, document=raw_doc),
                "sec_url": ARCHIVES_URL.format(cik=cik, accession_nodash=nodash, document=raw_doc),
            }
        )
        if len(out) >= MAX_FORM4_FILINGS:
            break
    return out


def fetch_company_insiders(
    ticker: str,
    cik: int,
    cfg: Config,
    client: SecClient | None = None,
) -> dict[str, Any]:
    """Aggregate recent Form 4 insider activity from EDGAR submissions & cached XML."""
    sub_path = cfg.paths.raw / "submissions" / f"CIK{cik:010d}.json"
    if not sub_path.exists():
        return {
            "ticker": ticker,
            "available": False,
            "signal": "Unavailable",
            "note": "SEC submissions cache missing.",
            "transactions": [],
            "recent_filings": [],
        }
    sub_data = json.loads(sub_path.read_text(encoding="utf-8"))
    cutoff = date.today() - timedelta(days=LOOKBACK_DAYS)
    filings = _recent_form4_index(sub_data, cik, cutoff)

    txs: list[dict[str, Any]] = []
    fetched = 0
    for item in filings:
        rel_cache = Path("form4") / f"CIK{cik:010d}" / f"{item['accession']}.xml"
        abs_cache = cfg.paths.raw / rel_cache
        xml_bytes: bytes | None = None
        if abs_cache.exists():
            xml_bytes = abs_cache.read_bytes()
        elif client is not None:
            try:
                xml_bytes = client.get_bytes(item["xml_url"], rel_cache)
            except Exception as exc:
                log.warning("Failed Form 4 XML %s %s: %s", ticker, item["accession"], exc)
        if xml_bytes:
            fetched += 1
            try:
                txs.extend(
                    parse_form4_xml(
                        xml_bytes, item["accession"], item["filing_date"], item["sec_url"]
                    )
                )
            except etree.XMLSyntaxError as exc:
                log.warning("Invalid Form 4 XML %s %s: %s", ticker, item["accession"], exc)

    buys_usd = sum(
        t["value_usd"] or 0.0 for t in txs if t["code"] == "P" and (t["value_usd"] or 0) > 0
    )
    sells_usd = sum(
        t["value_usd"] or 0.0 for t in txs if t["code"] == "S" and (t["value_usd"] or 0) > 0
    )
    buy_count = sum(1 for t in txs if t["code"] == "P")
    sell_count = sum(1 for t in txs if t["code"] == "S")
    net_usd = buys_usd - sells_usd

    if not filings:
        signal = "No Recent Filings"
    elif fetched == 0:
        signal = "Pending XML Fetch"
    elif buys_usd > 0 and net_usd > 0:
        signal = "Net Buying"
    elif sells_usd > 0 and net_usd < 0:
        signal = "Net Selling"
    else:
        signal = "Neutral / Grants Only"

    txs.sort(key=lambda t: (t["transaction_date"], t["filing_date"]), reverse=True)
    return {
        "ticker": ticker,
        "available": fetched > 0,
        "xml_fetched": fetched,
        "filings_checked": len(filings),
        "signal": signal,
        "open_market_buys_usd": round(buys_usd, 2),
        "open_market_sells_usd": round(sells_usd, 2),
        "net_open_market_usd": round(net_usd, 2),
        "buy_count": buy_count,
        "sell_count": sell_count,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "recent_filings": filings,
        "transactions": txs[:40],
    }


def export_all_insiders(
    cfg: Config,
    client: SecClient | None = None,
    tickers: list[str] | None = None,
) -> dict[str, Any]:
    """Export ``web/data/insiders/<TICKER>.json`` for all companies."""
    out_dir = cfg.paths.web_data / "insiders"
    out_dir.mkdir(parents=True, exist_ok=True)
    if client is None and (os.environ.get("SEC_CONTACT_EMAIL") or cfg.sec.contact_email):
        client = SecClient(
            cfg.paths.raw,
            cfg.sec.user_agent(),
            cfg.sec.max_requests_per_second,
            cfg.sec.timeout_seconds,
            cfg.sec.retries,
        )
    wanted = {t.upper() for t in tickers} if tickers else None
    offline_client = SecClient(cfg.paths.raw, offline=True)
    companies = resolve_universe(offline_client, cfg.universe)
    exported = 0
    fetched_xml = 0
    for co in companies:
        if wanted and co.ticker.upper() not in wanted:
            continue
        # Form 4s belong to the current/equity CIK unless filings_cik is the legacy filer
        cik = co.cik if co.cik else co.filings_cik
        doc = fetch_company_insiders(co.ticker, cik, cfg, client=client)
        if not doc["recent_filings"] and co.filings_cik != cik:
            doc = fetch_company_insiders(co.ticker, co.filings_cik, cfg, client=client)
        write_json(out_dir / f"{co.ticker}.json", doc)
        exported += 1
        fetched_xml += doc.get("xml_fetched", 0)
    return {"companies_exported": exported, "xml_fetched": fetched_xml}
