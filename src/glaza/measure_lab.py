"""Create a measure from the website: draft -> edit prompt -> test on one filing -> activate."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from .config import ROOT, Config
from .filings import read_meta
from .jobs import Paths, list_jobs, make_job, plan, read_json, sections_for, write_json
from .measures import CUSTOM, Measure, add_measure, load_measures, slugify
from .output import write_web_measures
from .prompting import (
    PROMPTS,
    is_disclosable,
    measure_text,
    render,
    response_schema,
    rubric_text,
)

REQUIRED_VARS = {"section_text", "output_schema"}
ALLOWED_VARS = REQUIRED_VARS | {"company_name", "fiscal_year", "measure_definition", "rubric"}


class LabError(ValueError):
    """A problem to show to the person filling in the form."""


def drafts_dir(paths: Paths) -> Path:
    return paths.scoring / "drafts"


def build_measure(form: dict[str, Any]) -> Measure:
    definition = str(form.get("definition") or "").strip()
    hi, lo = str(form.get("direction_10") or "").strip(), str(form.get("direction_0") or "").strip()
    if not hi or not lo:
        raise LabError("Say what 10 and what 0 mean for this measure.")
    definition += f" For this measure, 10 = {hi.rstrip('.')}; 0 = {lo.rstrip('.')}."
    mid = str(form.get("id") or "").strip() or slugify(str(form.get("name") or ""))
    keywords = [k.strip() for k in form.get("keywords") or [] if str(k).strip()]
    if not keywords:
        words = re.findall(r"[a-z]{6,}", f"{form.get('name')} {form.get('definition')}".lower())
        keywords = list(dict.fromkeys(words))[:10]
    try:
        m = Measure(
            id=mid,
            name=str(form.get("name") or "").strip(),
            definition=definition,
            sections_to_read=form.get("sections_to_read") or [],
            keywords=keywords,
            rubric=form.get("rubric") or {},
            created=date.today(),
            prompt_file=f"prompts/custom/{mid}.md",
        )
    except ValueError as exc:
        errors = getattr(exc, "errors", lambda: [])()
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors)
        raise LabError(detail or str(exc)) from exc
    if mid in {x.id for x in load_measures(include_disabled=True)}:
        raise LabError(f"A measure with id '{mid}' already exists. Ids are never reused.")
    return m


def draft(form: dict[str, Any], cfg: Config) -> dict[str, Any]:
    m = build_measure(form)
    template = (PROMPTS / cfg.ai.prompt_version / "score.md").read_text(encoding="utf-8")
    prompt = render(
        template,
        {
            "company_name": "{{company_name}}",
            "fiscal_year": "{{fiscal_year}}",
            "section_text": "{{section_text}}",
            "output_schema": "{{output_schema}}",
            "measure_definition": measure_text([m]),
            "rubric": rubric_text([m]),
        },
    )
    entry = response_schema([m.id])["properties"]["measures"]["items"]
    return {"measure": m.model_dump(mode="json"), "prompt": prompt, "schema_entry": entry}


def check_prompt(prompt: str) -> None:
    used = set(re.findall(r"\{\{(\w+)\}\}", prompt))
    if REQUIRED_VARS - used:
        raise LabError(
            "The prompt must keep "
            + " and ".join(f"{{{{{v}}}}}" for v in sorted(REQUIRED_VARS - used))
            + "."
        )
    if used - ALLOWED_VARS:
        raise LabError(f"Unknown variables in the prompt: {sorted(used - ALLOWED_VARS)}")


def fingerprint(measure: Measure, prompt: str) -> str:
    body = measure.model_dump_json(exclude={"created", "enabled"}) + prompt
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def start_test(
    form: dict[str, Any], prompt: str, ticker: str, year: int, cfg: Config, paths: Paths
) -> dict[str, Any]:
    m = build_measure(form)
    check_prompt(prompt)
    if ticker not in cfg.universe.tickers:
        raise LabError(f"{ticker} is not a tracked company.")
    meta = read_meta(ticker, year, paths.filings)
    if meta is None:
        raise LabError(f"No stored 10-K for {ticker} FY{year}.")
    ok, reason = is_disclosable(m, sections_for(meta, paths))
    if not ok:
        raise LabError(f"This filing cannot test the measure: {reason}")
    prompt_path = ROOT / m.prompt_file
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text(prompt, encoding="utf-8")
    for old in list_jobs(paths):
        if old["kind"] == "test" and old["measure_ids"] == [m.id]:
            (paths.jobs / f"{old['job_id']}.json").unlink()
            (paths.jobs / f"{old['job_id']}.prompt.md").unlink(missing_ok=True)
    result_file = paths.tests / f"{m.id}_{ticker}_{year}.json"
    result_file.unlink(missing_ok=True)
    job = make_job(meta, [m], cfg.ai, paths, "test")
    write_json(
        drafts_dir(paths) / f"{m.id}.json",
        {
            "measure": m.model_dump(mode="json"),
            "fingerprint": fingerprint(m, prompt),
            "ticker": ticker,
            "year": year,
            "job_id": job["job_id"],
        },
    )
    return {"id": m.id, "job_id": job["job_id"], "status": "waiting"}


def test_status(measure_id: str, paths: Paths) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", measure_id):
        raise LabError("bad id")
    path = drafts_dir(paths) / f"{measure_id}.json"
    if not path.exists():
        raise LabError(f"No draft '{measure_id}'.")
    d = read_json(path)
    result_file = paths.tests / f"{measure_id}_{d['ticker']}_{d['year']}.json"
    if not result_file.exists() or read_json(result_file)["waiting_retry"]:
        return {"status": "waiting", "ticker": d["ticker"], "year": d["year"]}
    results = read_json(result_file)["results"]
    return {
        "status": "done",
        "ticker": d["ticker"],
        "year": d["year"],
        "result": results.get(measure_id),
    }


def activate(
    measure_id: str,
    cfg: Config,
    paths: Paths,
    custom: Path | None = None,
    refresh_web: bool = True,
) -> dict[str, Any]:
    status = test_status(measure_id, paths)
    if status["status"] != "done" or not status["result"]:
        raise LabError("The test has not come back yet.")
    if status["result"]["status"] == "needs_review":
        raise LabError(
            "The test failed the evidence check twice. Edit the measure and test again."
        )
    d = read_json(drafts_dir(paths) / f"{measure_id}.json")
    m = Measure.model_validate(d["measure"])
    prompt = (ROOT / m.prompt_file).read_text(encoding="utf-8")
    if fingerprint(m, prompt) != d["fingerprint"]:
        raise LabError("The prompt changed after the test. Test again before activating.")
    add_measure(m, custom or CUSTOM)
    counts = plan(cfg.universe.tickers, cfg.ai, paths, [m])
    if refresh_web:
        write_web_measures()
    (drafts_dir(paths) / f"{measure_id}.json").unlink()
    return {"id": m.id, **counts}


def as_json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")
