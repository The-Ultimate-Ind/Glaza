"""Full SEC company_tickers.json directory export & fast ranked search."""

from __future__ import annotations

import json
import re
from typing import Any

from .config import Config
from .fetch import SecClient
from .jobs import write_json

WORD_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def load_raw_directory(cfg: Config, refresh: bool = False) -> list[list[Any]]:
    """Return deduplicated ``[[ticker, title, cik], ...]`` from SEC ``company_tickers.json``."""
    tpath = cfg.paths.raw / "company_tickers.json"
    if not tpath.exists() or refresh:
        client = SecClient(
            cfg.paths.raw,
            user_agent=cfg.sec.user_agent() if refresh else None,
            offline=not refresh,
        )
        tmap = client.ticker_map(refresh=refresh)
        rows = [
            [str(k).upper(), str(v["title"]), int(v["cik_str"])]
            for k, v in tmap.items()
        ]
        return rows

    raw = json.loads(tpath.read_text(encoding="utf-8"))
    out: list[list[Any]] = []
    seen: set[str] = set()
    for row in raw.values():
        t = str(row.get("ticker") or "").strip().upper()
        title = str(row.get("title") or "").strip()
        cik = row.get("cik_str")
        if not t or t in seen or cik is None:
            continue
        seen.add(t)
        out.append([t, title, int(cik)])
    return out


def export_sec_directory(cfg: Config, refresh: bool = False) -> dict[str, Any]:
    """Write compact ``web/data/sec_directory.json`` containing all SEC-listed US tickers."""
    items = load_raw_directory(cfg, refresh=refresh)
    out_path = cfg.paths.web_data / "sec_directory.json"
    payload = {"count": len(items), "items": items}
    write_json(out_path, payload)
    return {"count": len(items), "path": str(out_path)}


def search_directory(
    query: str,
    cfg: Config,
    loaded_tickers: set[str] | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Search all cached SEC tickers ranking exact ticker > prefix > word > substring."""
    q = query.strip()
    if not q:
        return []
    q_up = q.upper()
    q_low = q.lower()
    loaded = loaded_tickers if loaded_tickers is not None else set(cfg.universe.tickers)

    sec_dir_file = cfg.paths.web_data / "sec_directory.json"
    if sec_dir_file.exists():
        items = json.loads(sec_dir_file.read_text(encoding="utf-8")).get("items", [])
    else:
        items = load_raw_directory(cfg)

    scored: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    for idx, row in enumerate(items):
        ticker, name, cik = row[0], row[1], int(row[2])
        n_low = name.lower()
        if ticker == q_up:
            rank = 0
        elif ticker.startswith(q_up):
            rank = 1
        elif n_low.startswith(q_low):
            rank = 2
        elif any(w.startswith(q_low) for w in WORD_SPLIT_RE.split(n_low) if w):
            rank = 3
        elif q_up in ticker or q_low in n_low:
            rank = 4
        else:
            continue
        scored.append(
            (
                (rank, 0 if ticker in loaded else 1, f"{idx:06d}"),
                {
                    "ticker": ticker,
                    "name": name,
                    "cik": cik,
                    "in_watchlist": ticker in loaded,
                },
            )
        )
    scored.sort(key=lambda pair: pair[0])
    return [pair[1] for pair in scored[:limit]]
