"""Download SEC EDGAR data once and keep it on disk.

Design choices:

* **A plain file cache instead of a cache database.** Every URL is saved to a fixed,
  readable path under ``data/raw/sec/`` (for example
  ``companyfacts/CIK0000320193.json``). A second run reads the file and makes no network
  call, an interrupted run resumes where it stopped, and anyone can open the raw JSON in
  an editor or a notebook.
* **Polite to SEC.** Every request carries a User-Agent with a contact email, and request
  starts are spaced so we never exceed ``max_requests_per_second`` (SEC's limit is 10).
* **Atomic writes.** A half-downloaded file is never mistaken for a complete one.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/{document}"


class SecError(RuntimeError):
    """An SEC request failed for a reason that retrying will not fix."""


class RateLimiter:
    """Spaces out request *starts* across threads: at most ``rate`` starts per second."""

    def __init__(self, rate: float) -> None:
        self.min_interval = 1.0 / rate
        self._lock = threading.Lock()
        self._next_start = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_start)
            self._next_start = start + self.min_interval
        delay = start - now
        if delay > 0:
            time.sleep(delay)


class SecClient:
    """Fetches SEC files through a read-through file cache.

    ``offline=True`` never touches the network: a file that is not cached raises
    ``FileNotFoundError``. Tests and later pipeline steps use this mode.
    """

    def __init__(
        self,
        raw_dir: Path,
        user_agent: str | None = None,
        max_requests_per_second: float = 5,
        timeout_seconds: float = 300,
        retries: int = 3,
        offline: bool = False,
    ) -> None:
        self.raw_dir = Path(raw_dir)
        self.offline = offline
        self.timeout = (60, timeout_seconds)
        self.retries = retries
        self.limiter = RateLimiter(max_requests_per_second)
        self.session = requests.Session()
        if not offline:
            if not user_agent:
                raise ValueError("A User-Agent with a contact email is required for SEC requests")
            self.session.headers.update(
                {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
            )
        self.network_calls = 0

    # ------------------------------------------------------------------ core

    def get_bytes(self, url: str, path: Path, refresh: bool = False) -> bytes:
        """Return the content of ``url``, downloading it only when ``path`` is missing."""
        path = self.raw_dir / path
        if path.exists() and not refresh:
            return path.read_bytes()
        if self.offline:
            raise FileNotFoundError(f"Not cached (offline mode): {path}")

        content = self._download(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(content)
        tmp.replace(path)  # atomic on the same disk
        return content

    def get_json(self, url: str, path: Path, refresh: bool = False) -> Any:
        return json.loads(self.get_bytes(url, path, refresh=refresh))

    def _download(self, url: str) -> bytes:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                backoff = 5 * 2 ** (attempt - 1)  # 5 s, 10 s, 20 s ...
                log.warning(
                    "Retry %d/%d in %ds: %s (%s)",
                    attempt,
                    self.retries,
                    backoff,
                    url,
                    last_error,
                )
                time.sleep(backoff)
            self.limiter.wait()
            started = time.monotonic()
            try:
                resp = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:  # timeouts, resets, DNS
                last_error = exc
                continue
            self.network_calls += 1
            elapsed = time.monotonic() - started
            if resp.status_code == 200:
                log.info("GET %s  %.1fs  %d KB", url, elapsed, len(resp.content) // 1024)
                return resp.content
            if resp.status_code == 404:
                raise SecError(f"404 Not Found: {url}")
            if resp.status_code == 403:
                raise SecError(
                    f"403 Forbidden from SEC for {url}. Check the User-Agent contact email "
                    "and the request rate."
                )
            last_error = SecError(f"HTTP {resp.status_code}")  # 429 / 5xx: worth retrying
        raise SecError(f"Giving up after {self.retries + 1} attempts: {url} ({last_error})")

    # ------------------------------------------------------------- endpoints

    def ticker_map(self, refresh: bool = False) -> dict[str, dict[str, Any]]:
        """Ticker -> {cik, ticker, title}. SEC lists dashes for share classes (BRK-B)."""
        data = self.get_json(TICKERS_URL, Path("company_tickers.json"), refresh=refresh)
        return {row["ticker"].upper(): row for row in data.values()}

    def submissions(self, cik: int, min_10k: int = 4, refresh: bool = False) -> dict[str, Any]:
        """Company identity + filing list (paginated when needed)."""
        name = f"CIK{cik:010d}.json"
        sub = self.get_json(
            SUBMISSIONS_URL.format(name=name), Path("submissions") / name, refresh=refresh
        )
        recent = sub["filings"]["recent"]
        pages = sorted(sub["filings"].get("files", []), key=lambda f: f["filingTo"], reverse=True)
        for page in pages:
            if recent["form"].count("10-K") >= min_10k:
                break
            extra = self.get_json(
                SUBMISSIONS_URL.format(name=page["name"]), Path("submissions") / page["name"]
            )
            for key, values in extra.items():
                if key in recent:
                    recent[key] = recent[key] + values
        return sub

    def companyfacts(self, cik: int, refresh: bool = False) -> dict[str, Any]:
        """Every XBRL fact the company ever filed (non-dimensional, all forms)."""
        name = f"CIK{cik:010d}.json"
        return self.get_json(
            COMPANYFACTS_URL.format(cik=cik), Path("companyfacts") / name, refresh=refresh
        )


def filing_document_url(cik: int, accession: str, document: str) -> str:
    return ARCHIVES_URL.format(
        cik=cik, accession_nodash=accession.replace("-", ""), document=document
    )


def filing_index_url(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
