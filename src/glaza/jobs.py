"""Scoring jobs: what still has to be scored, and what happens to each answer.

A job is one filing plus the measures that still need a result, written as two files:

    data/scoring/jobs/<job_id>.json         ids, attempt, kind
    data/scoring/jobs/<job_id>.prompt.md    exactly what the AI reads

Whoever runs the AI (Antigravity scheduled task, Gemini API, or OpenAI-compatible runner)
turns the prompt into an answer and calls :func:`submit`. Code then verifies it.
Rejected -> retried once -> ``needs_review``. Verified results live in
``data/scoring/verified/<ticker>/<fiscal_year>.json`` and are never overwritten.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ROOT, AiSettings
from .filings import FILINGS_DIR, filing_dir, read_meta, stored_filings
from .measures import Measure, load_measures
from .prompting import build_prompt, is_disclosable
from .sections import PARSER_VERSION, ParsedFiling, load_sections, parse_filing
from .verify import check_answer


@dataclass
class Paths:
    scoring: Path = ROOT / "data" / "scoring"
    filings: Path = FILINGS_DIR
    cards: Path = ROOT / "web" / "data" / "companies"

    @property
    def jobs(self) -> Path:
        return self.scoring / "jobs"

    @property
    def done(self) -> Path:
        return self.scoring / "done"

    @property
    def verified(self) -> Path:
        return self.scoring / "verified"

    @property
    def repeat(self) -> Path:
        return self.scoring / "repeat"

    @property
    def tests(self) -> Path:
        return self.scoring / "tests"


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sections_for(meta: dict, paths: Paths) -> ParsedFiling:
    """Parsed sections, from disk or parsed now. Skips re-parsing when parser version and
    source SHA-256 match."""
    folder = filing_dir(meta["ticker"], meta["fiscal_year"], paths.filings)
    cached = folder / "sections.json"
    sha = meta.get("sha256", "")
    if cached.exists():
        parsed = load_sections(cached)
        if parsed.parser_version == PARSER_VERSION and (
            not parsed.source_sha256 or not sha or parsed.source_sha256 == sha
        ):
            return parsed
    parsed = parse_filing(
        (folder / meta["document"]).read_bytes(), meta["report_date"], source_sha256=sha
    )
    cached.write_text(parsed.to_json(), encoding="utf-8")
    return parsed


def company_name(ticker: str, paths: Paths) -> str:
    card = paths.cards / f"{ticker}.json"
    return read_json(card)["identity"]["name"] if card.exists() else ticker


def load_verified(ticker: str, fy: int, paths: Paths) -> dict[str, dict]:
    path = paths.verified / ticker / f"{fy}.json"
    return read_json(path)["results"] if path.exists() else {}


def save_verified(
    ticker: str, fy: int, accession: str, results: list[dict], paths: Paths
) -> int:
    """Add results. Scored/not_disclosed results are immutable; needs_review can be replaced."""
    path = paths.verified / ticker / f"{fy}.json"
    data = read_json(path) if path.exists() else {"accession_number": accession, "results": {}}
    if data["accession_number"] != accession:
        raise RuntimeError(f"{path} belongs to {data['accession_number']}, not {accession}")
    changed = 0
    for r in results:
        old = data["results"].get(r["measure_id"])
        if old and old["status"] != "needs_review":
            continue
        data["results"][r["measure_id"]] = r
        changed += 1
    if changed:
        write_json(path, data)
    return changed


def job_files(paths: Paths) -> list[Path]:
    return sorted(p for p in paths.jobs.glob("*.json")) if paths.jobs.exists() else []


def list_jobs(paths: Paths) -> list[dict]:
    """Waiting jobs, most useful first: tests, retries, then each company's newest year."""
    jobs = [read_json(p) for p in job_files(paths)]
    newest: dict[str, list[int]] = {}
    for t in {j["ticker"] for j in jobs}:
        newest[t] = sorted(
            {m["fiscal_year"] for m in stored_filings(t, paths.filings)}, reverse=True
        )
    return sorted(
        jobs,
        key=lambda j: (
            j["kind"] != "test",
            j["attempt"] == 1,
            newest[j["ticker"]].index(j["fiscal_year"])
            if j["fiscal_year"] in newest[j["ticker"]]
            else 999,
            j["ticker"],
            j["kind"],
        ),
    )


def make_job(
    meta: dict,
    measures: list[Measure],
    ai: AiSettings,
    paths: Paths,
    kind: str,
    attempt: int = 1,
    notes: dict[str, str] | None = None,
    run: int = 1,
) -> dict:
    parsed = sections_for(meta, paths)
    name = company_name(meta["ticker"], paths)
    system, user, ctx = build_prompt(name, meta["fiscal_year"], measures, parsed, ai)
    if notes:
        user += (
            "\nYour previous answer was rejected by the automatic check. Fix these points "
            "and answer again:\n"
            + "\n".join(f"- {k}: {v}" for k, v in notes.items())
            + "\n"
        )
    ids = [m.id for m in measures]
    digest = hashlib.sha256(",".join(ids).encode()).hexdigest()[:8]
    job_id = f"{meta['ticker']}_{meta['fiscal_year']}_{kind}{run}_a{attempt}_{digest}"
    job = {
        "job_id": job_id,
        "kind": kind,
        "ticker": meta["ticker"],
        "attempt": attempt,
        "run": run,
        "fiscal_year": meta["fiscal_year"],
        "accession_number": meta["accession_number"],
        "measure_ids": ids,
        "prompt_version": ai.prompt_version,
        "context_mode": ai.context_mode,
        "prompt_chars": len(system) + len(user),
        "created_at": now(),
    }
    if kind == "test":
        job["measures"] = [m.model_dump(mode="json") for m in measures]
    paths.jobs.mkdir(parents=True, exist_ok=True)
    (paths.jobs / f"{job_id}.prompt.md").write_text(
        f"# SYSTEM\n\n{system}\n\n# USER\n\n{user}", encoding="utf-8"
    )
    write_json(paths.jobs / f"{job_id}.json", job)
    return job


def rule_result(measure: Measure, reason: str, ai: AiSettings) -> dict:
    return {
        "measure_id": measure.id,
        "status": "not_disclosed",
        "score": None,
        "summary": reason,
        "confidence": "high",
        "evidence": [],
        "model": "rule (no AI)",
        "prompt_version": ai.prompt_version,
        "generated_at": now(),
        "runner": "rule",
        "context_mode": ai.context_mode,
        "attempts": 0,
    }


def plan(
    tickers: list[str],
    ai: AiSettings,
    paths: Paths,
    measures: list[Measure] | None = None,
    years: list[int] | None = None,
) -> dict[str, int]:
    """Create a job for every filing with missing measures. Idempotent."""
    measures = measures if measures is not None else load_measures()
    waiting: dict[tuple, set[str]] = {}
    for j in list_jobs(paths):
        if j["kind"] == "score":
            key = (j["ticker"], j["fiscal_year"])
            waiting.setdefault(key, set()).update(j["measure_ids"])
    counts = {
        "filings": 0,
        "jobs_created": 0,
        "measures_queued": 0,
        "already_done": 0,
        "already_queued": 0,
        "not_disclosed_by_rule": 0,
    }
    for ticker in tickers:
        for meta in stored_filings(ticker, paths.filings):
            fy = meta["fiscal_year"]
            if years and fy not in years:
                continue
            counts["filings"] += 1
            have = load_verified(ticker, fy, paths)
            queued = waiting.get((ticker, fy), set())
            parsed = sections_for(meta, paths)
            todo, ruled = [], []
            for m in measures:
                if m.id in have:
                    counts["already_done"] += 1
                elif m.id in queued:
                    counts["already_queued"] += 1
                else:
                    ok, reason = is_disclosable(m, parsed)
                    if ok:
                        todo.append(m)
                    else:
                        ruled.append(rule_result(m, reason, ai))
            if ruled:
                counts["not_disclosed_by_rule"] += save_verified(
                    ticker, fy, meta["accession_number"], ruled, paths
                )
            groups = [[m for m in todo if not m.prompt_file]] + [
                [m] for m in todo if m.prompt_file
            ]
            for group in groups:
                if group:
                    make_job(meta, group, ai, paths, "score")
                    counts["jobs_created"] += 1
                    counts["measures_queued"] += len(group)
    return counts


class WrongModelError(RuntimeError):
    """The answer came from a model the queue does not accept. Nothing was used or saved."""


def submit(
    job_id: str,
    answer: Any,
    model: str,
    runner: str,
    ai: AiSettings,
    paths: Paths,
    usage: dict | None = None,
) -> dict:
    """Verify one answer and store the outcome. Returns a small report."""
    if (
        runner not in ("gemini_api", "openai_compatible")
        and ai.scoring_model
        and model != ai.scoring_model
    ):
        raise WrongModelError(
            f"This queue only accepts answers from {ai.scoring_model}, not {model}. Nothing was "
            f"saved and the job is still waiting. Set your model to {ai.scoring_model} or update "
            f"ai.scoring_model in config.yaml."
        )
    job_path = paths.jobs / f"{job_id}.json"
    if not job_path.exists():
        raise FileNotFoundError(f"no waiting job {job_id}")
    job = read_json(job_path)
    meta = read_meta(job["ticker"], job["fiscal_year"], paths.filings)
    if meta is None or meta["accession_number"] != job["accession_number"]:
        raise RuntimeError(f"{job_id}: the stored filing changed since the job was made")
    if job["kind"] == "test":
        measures = [Measure.model_validate(m) for m in job["measures"]]
    else:
        known = {m.id: m for m in load_measures(include_disabled=True)}
        measures = [known[i] for i in job["measure_ids"]]
    parsed = sections_for(meta, paths)
    accepted, rejected = check_answer(answer, measures, parsed)
    stamp = {
        "model": model,
        "prompt_version": job["prompt_version"],
        "generated_at": now(),
        "runner": runner,
        "context_mode": job["context_mode"],
        "attempts": job["attempt"],
    }
    accepted = [{**r, **stamp} for r in accepted]
    report = {
        "job_id": job_id,
        "accepted": [r["measure_id"] for r in accepted],
        "rejected": rejected,
        "retry_job": None,
        "needs_review": [],
    }
    by_id = {m.id: m for m in measures}

    if rejected and job["attempt"] == 1:
        retry = make_job(
            meta,
            [by_id[i] for i in rejected],
            ai,
            paths,
            job["kind"],
            attempt=2,
            notes=rejected,
            run=job["run"],
        )
        report["retry_job"] = retry["job_id"]
    review = []
    if rejected and job["attempt"] > 1:
        review = [
            {
                "measure_id": i,
                "status": "needs_review",
                "score": None,
                "summary": f"Rejected twice by the evidence check: {why}",
                "confidence": "low",
                "evidence": [],
                **stamp,
            }
            for i, why in rejected.items()
        ]
        report["needs_review"] = list(rejected)

    if job["kind"] == "score":
        save_verified(
            job["ticker"], job["fiscal_year"], job["accession_number"], accepted + review, paths
        )
    else:
        base = paths.repeat if job["kind"] == "repeat" else paths.tests
        name = (
            f"{job['ticker']}_{job['fiscal_year']}_{job['run']}.json"
            if job["kind"] == "repeat"
            else f"{job['measure_ids'][0]}_{job['ticker']}_{job['fiscal_year']}.json"
        )
        old = (
            read_json(base / name)["results"]
            if (base / name).exists() and job["attempt"] > 1
            else {}
        )
        old.update({r["measure_id"]: r for r in accepted + review})
        write_json(
            base / name,
            {"job": job, "results": old, "waiting_retry": bool(report["retry_job"])},
        )

    write_json(
        paths.done / f"{job_id}.json",
        {
            **job,
            "finished_at": now(),
            "model": model,
            "runner": runner,
            "usage": usage,
            "answer": answer,
            "report": report,
        },
    )
    prompt = paths.jobs / f"{job_id}.prompt.md"
    if prompt.exists():
        prompt.replace(paths.done / prompt.name)
    job_path.unlink()
    return report
