"""Pluggable LLM runner: Gemini REST API and OpenAI-compatible endpoints (OpenAI, Ollama, etc.).

Respects a strict USD budget ledger (``api_ledger.json``) controlled by ``ai.max_api_usd``
in ``config.yaml``. When ``max_api_usd`` is 0, paid API calls are blocked before any
network call is made. Local endpoints (``localhost`` / ``127.0.0.1``) with zero token
prices record ``$0.00`` spend and can run locally even with ``max_api_usd: 0``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any
from urllib.parse import urlparse

import requests

from .config import AiSettings, Config, LlmSettings
from .jobs import Paths, list_jobs, now, read_json, submit, write_json
from .prompting import response_schema

log = logging.getLogger(__name__)
CHARS_PER_TOKEN = 3.3
EXPECTED_OUTPUT_TOKENS = 8000
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _is_interactions_mode(api_key: str, model: str) -> bool:
    return api_key.startswith("AQ.") or model.startswith("gemini-4")


def _strip_json_fences(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s[3:]
        if s.endswith("```"):
            s = s[:-3]
    return s.strip()


def _extract_interactions_text_and_usage(data: dict[str, Any]) -> tuple[str, int, int]:
    """Parse text and token counts from Gemini Interactions API (steps or outputs)."""
    chunks: list[str] = []
    for step in data.get("steps") or []:
        if step.get("type") == "model_output":
            for part in step.get("content") or []:
                if isinstance(part, dict) and part.get("text"):
                    chunks.append(str(part["text"]))
    if not chunks:
        for out in data.get("outputs") or []:
            if isinstance(out, dict) and out.get("text"):
                chunks.append(str(out["text"]))
    usage = data.get("usage") or {}
    in_tok = int(usage.get("total_input_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("total_output_tokens") or usage.get("output_tokens") or 0)
    return _strip_json_fences("".join(chunks)), in_tok, out_tok


def _invoke_gemini(
    system: str,
    user: str,
    raw_schema: dict[str, Any],
    ai: AiSettings,
    session: requests.Session,
    key: str,
    temperature: float = 0.0,
    max_tokens: int | None = None,
) -> tuple[dict[str, Any], int, int, str]:
    """Invoke either classic Gemini generateContent or Interactions API (Verona / gemini-4)."""
    schema = to_gemini_schema(raw_schema)
    if _is_interactions_mode(key, ai.api_model):
        url = f"{GEMINI_API_BASE}/interactions"
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        models = [ai.api_model]
        if ai.api_model == "gemini-4-hydrogen":
            models.append("gemini-3.5-flash-lite")
        last_exc: Exception | None = None
        for idx, cand_model in enumerate(models):
            payload = {
                "model": cand_model,
                "system_instruction": system,
                "input": user,
                "response_format": {
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
            }
            try:
                retries = 1 if idx + 1 < len(models) else 3
                data = _post_with_retry(session, url, payload, headers, retries=retries)
                text, in_tok, out_tok = _extract_interactions_text_and_usage(data)
                return json.loads(text), in_tok, out_tok, str(data.get("model") or cand_model)
            except Exception as exc:
                last_exc = exc
                if idx + 1 < len(models):
                    log.warning(
                        "Interactions model %s failed (%s); falling back to %s",
                        cand_model,
                        exc,
                        models[idx + 1],
                    )
                    continue
                raise
        raise RuntimeError(f"Interactions API failed: {last_exc}")

    url = f"{GEMINI_API_BASE}/models/{ai.api_model}:generateContent?key={key}"
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens or ai.api_max_tokens,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }
    data = _post_with_retry(session, url, payload, {"Content-Type": "application/json"})
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = _strip_json_fences("".join(p.get("text", "") for p in parts))
    meta = data.get("usageMetadata") or {}
    in_tok = int(meta.get("promptTokenCount") or 0)
    out_tok = int(meta.get("candidatesTokenCount") or 0)
    return json.loads(text), in_tok, out_tok, ai.api_model


class BudgetError(RuntimeError):
    """The next call could pass the approved budget, so it is not made."""


def split_prompt(text: str) -> tuple[str, str]:
    head, user = text.split("\n# USER\n", 1)
    return head.replace("# SYSTEM\n", "", 1).strip(), user.strip()


def cost(input_tokens: float, output_tokens: float, ai: AiSettings, batch: bool = False) -> float:
    usd = (input_tokens * ai.price_input + output_tokens * ai.price_output) / 1e6
    return usd / 2 if batch else usd


def estimate(jobs: list[dict], ai: AiSettings, batch: bool = False) -> float:
    return sum(
        cost(j["prompt_chars"] / CHARS_PER_TOKEN, EXPECTED_OUTPUT_TOKENS, ai, batch)
        for j in jobs
    )


def spent(paths: Paths) -> float:
    ledger = paths.scoring / "api_ledger.json"
    return sum(e["usd"] for e in read_json(ledger)) if ledger.exists() else 0.0


def record(paths: Paths, entry: dict[str, Any]) -> None:
    ledger = paths.scoring / "api_ledger.json"
    write_json(ledger, (read_json(ledger) if ledger.exists() else []) + [entry])


def is_local_endpoint(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def check_budget(
    needed: float,
    ai: AiSettings,
    paths: Paths,
    runner: str = "gemini_api",
    base_url: str = "",
) -> None:
    if runner == "openai_compatible" and is_local_endpoint(base_url) and needed == 0:
        return
    if runner == "gemini_api" and ai.allow_free_tier_gemini:
        return
    already = spent(paths)
    if already + needed > ai.max_api_usd or (ai.max_api_usd <= 0 and needed > 0):
        raise BudgetError(
            f"Needs about ${needed:.4f}, already spent ${already:.4f}, approved budget "
            f"${ai.max_api_usd:.2f} (ai.max_api_usd in config.yaml). No call was made."
        )


def to_gemini_schema(schema: Any) -> Any:
    """Convert JSON Schema to Gemini REST OpenAPI schema subset."""
    if isinstance(schema, list):
        return [to_gemini_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    if "anyOf" in schema:
        non_null = [s for s in schema["anyOf"] if s.get("type") != "null"]
        has_null = any(s.get("type") == "null" for s in schema["anyOf"])
        if len(non_null) == 1:
            converted = to_gemini_schema(non_null[0])
            if has_null and isinstance(converted, dict):
                converted["nullable"] = True
            return converted

    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k in ("$schema", "$id", "additionalProperties"):
            continue
        if k == "const":
            out["enum"] = [v]
            continue
        if k == "enum" and schema.get("type") == "integer":
            # Gemini responseSchema accepts plain integer without enum constraint
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: to_gemini_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            out[k] = to_gemini_schema(v)
        else:
            out[k] = to_gemini_schema(v)
    return out


def build_gemini_payload(job: dict, ai: AiSettings, paths: Paths) -> dict[str, Any]:
    system, user = split_prompt(
        (paths.jobs / f"{job['job_id']}.prompt.md").read_text(encoding="utf-8")
    )
    schema = to_gemini_schema(response_schema(job["measure_ids"]))
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": ai.api_max_tokens,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }


def build_openai_payload(job: dict, ai: AiSettings, paths: Paths) -> dict[str, Any]:
    system, user = split_prompt(
        (paths.jobs / f"{job['job_id']}.prompt.md").read_text(encoding="utf-8")
    )
    return {
        "model": ai.api_model,
        "temperature": 0.0,
        "max_tokens": ai.api_max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "glaza_measures",
                "strict": True,
                "schema": response_schema(job["measure_ids"]),
            },
        },
    }


def _post_with_retry(
    session: requests.Session,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    retries: int = 3,
    timeout: float = 180,
) -> dict[str, Any]:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        if attempt:
            time.sleep(min(20, 2**attempt))
        try:
            resp = session.post(url, json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            last_exc = exc
            continue
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code in (429, 500, 502, 503, 504):
            last_exc = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            continue
        raise RuntimeError(f"API error {resp.status_code}: {resp.text[:500]}")
    raise RuntimeError(f"API request failed after retries: {last_exc}")


def run_gemini_job(
    job: dict,
    ai: AiSettings,
    paths: Paths,
    session: requests.Session | None = None,
    api_key: str | None = None,
) -> dict:
    key = api_key or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY environment variable is required for gemini_api runner.")
    sess = session or requests.Session()
    system, user = split_prompt(
        (paths.jobs / f"{job['job_id']}.prompt.md").read_text(encoding="utf-8")
    )
    parsed, in_tok, out_tok, model_used = _invoke_gemini(
        system, user, response_schema(job["measure_ids"]), ai, sess, key, temperature=0.0
    )
    free_tier = bool(ai.allow_free_tier_gemini and ai.max_api_usd <= 0)
    usd = 0.0 if free_tier else cost(in_tok, out_tok, ai, batch=False)
    record(
        paths,
        {
            "job_id": job["job_id"],
            "runner": "gemini_api",
            "model": model_used,
            "usd": usd,
            "free_tier": free_tier,
            "batch": False,
            "at": now(),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        },
    )
    return submit(
        job["job_id"],
        parsed,
        model_used,
        "gemini_api",
        ai,
        paths,
        usage={"input_tokens": in_tok, "output_tokens": out_tok, "usd": usd},
    )


def run_openai_job(
    job: dict,
    ai: AiSettings,
    llm: LlmSettings,
    paths: Paths,
    session: requests.Session | None = None,
    api_key: str | None = None,
) -> dict:
    key = api_key or os.environ.get("OPENAI_API_KEY") or ""
    if not key and not is_local_endpoint(llm.openai_base_url):
        raise RuntimeError(
            "OPENAI_API_KEY environment variable is required for non-local "
            "openai_compatible runner."
        )
    sess = session or requests.Session()
    base = llm.openai_base_url.rstrip("/")
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = build_openai_payload(job, ai, paths)
    data = _post_with_retry(sess, url, payload, headers)
    choice = (data.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    usage_raw = data.get("usage") or {}
    in_tok = int(usage_raw.get("prompt_tokens") or 0)
    out_tok = int(usage_raw.get("completion_tokens") or 0)
    usd = 0.0 if is_local_endpoint(base) else cost(in_tok, out_tok, ai, batch=False)
    model_used = data.get("model") or ai.api_model
    record(
        paths,
        {
            "job_id": job["job_id"],
            "runner": "openai_compatible",
            "model": model_used,
            "usd": usd,
            "batch": False,
            "at": now(),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        },
    )
    return submit(
        job["job_id"],
        json.loads(text),
        model_used,
        "openai_compatible",
        ai,
        paths,
        usage={"input_tokens": in_tok, "output_tokens": out_tok, "usd": usd},
    )


def run_direct(
    ai: AiSettings,
    paths: Paths,
    limit: int = 1,
    llm: LlmSettings | None = None,
    session: requests.Session | None = None,
) -> list[dict]:
    """Run up to ``limit`` waiting jobs using the configured API runner."""
    llm = llm or LlmSettings(runner="gemini_api")
    runner = llm.runner if llm.runner in ("gemini_api", "openai_compatible") else "gemini_api"
    jobs = list_jobs(paths)[:limit]
    reports = []
    for job in jobs:
        needed = estimate([job], ai, batch=False)
        if runner == "openai_compatible" and is_local_endpoint(llm.openai_base_url):
            needed = 0.0
        check_budget(needed, ai, paths, runner=runner, base_url=llm.openai_base_url)
        if runner == "gemini_api":
            reports.append(run_gemini_job(job, ai, paths, session=session))
        else:
            reports.append(run_openai_job(job, ai, llm, paths, session=session))
    return reports


def _call_gemini_structured(
    system: str,
    user: str,
    schema: dict[str, Any],
    cfg: Config,
    paths: Paths,
    session: requests.Session | None = None,
    job_tag: str = "chat",
) -> tuple[dict[str, Any], dict[str, Any]]:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured. Add it in local Settings or .env.")
    est_usd = cost(len(system + user) / CHARS_PER_TOKEN, 1800, cfg.ai, batch=False)
    if cfg.ai.allow_free_tier_gemini and cfg.ai.max_api_usd <= 0:
        est_usd = 0.0
    check_budget(est_usd, cfg.ai, paths, runner="gemini_api", base_url="")
    sess = session or requests.Session()
    parsed, in_tok, out_tok, model_used = _invoke_gemini(
        system,
        user,
        schema,
        cfg.ai,
        sess,
        key,
        temperature=0.1,
        max_tokens=min(cfg.ai.api_max_tokens, 8192),
    )
    free_tier = bool(cfg.ai.allow_free_tier_gemini and cfg.ai.max_api_usd <= 0)
    usd = 0.0 if free_tier else cost(in_tok, out_tok, cfg.ai, batch=False)
    record(
        paths,
        {
            "job_id": job_tag,
            "runner": "gemini_api",
            "model": model_used,
            "usd": usd,
            "free_tier": free_tier,
            "batch": False,
            "at": now(),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        },
    )
    return parsed, {
        "provider": "gemini_api",
        "model": model_used,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "usd": usd,
        "free_tier": free_tier,
    }


def _call_openai_structured(
    system: str,
    user: str,
    schema: dict[str, Any],
    cfg: Config,
    paths: Paths,
    session: requests.Session | None = None,
    job_tag: str = "chat",
) -> tuple[dict[str, Any], dict[str, Any]]:
    base = cfg.llm.openai_base_url.rstrip("/")
    local = is_local_endpoint(base)
    key = os.environ.get("OPENAI_API_KEY") or ""
    if not key and not local:
        raise RuntimeError("OPENAI_API_KEY is not configured. Add it in local Settings or .env.")
    est_usd = (
        0.0
        if local
        else cost(len(system + user) / CHARS_PER_TOKEN, 1800, cfg.ai, batch=False)
    )
    check_budget(est_usd, cfg.ai, paths, runner="openai_compatible", base_url=base)
    sess = session or requests.Session()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    model = cfg.llm.openai_model or cfg.ai.api_model
    payload = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": min(cfg.ai.api_max_tokens, 8192),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "glaza_response", "strict": True, "schema": schema},
        },
    }
    data = _post_with_retry(sess, f"{base}/chat/completions", payload, headers)
    choice = (data.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    usage_raw = data.get("usage") or {}
    in_tok = int(usage_raw.get("prompt_tokens") or 0)
    out_tok = int(usage_raw.get("completion_tokens") or 0)
    usd = 0.0 if local else cost(in_tok, out_tok, cfg.ai, batch=False)
    model_used = data.get("model") or model
    record(
        paths,
        {
            "job_id": job_tag,
            "runner": "openai_compatible",
            "model": model_used,
            "usd": usd,
            "free_tier": False,
            "batch": False,
            "at": now(),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        },
    )
    return json.loads(text), {
        "provider": "openai_compatible",
        "model": model_used,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "usd": usd,
        "free_tier": False,
    }


def complete_structured(
    system: str,
    user: str,
    schema: dict[str, Any],
    cfg: Config,
    paths: Paths,
    provider: str = "auto",
    session: requests.Session | None = None,
    job_tag: str = "chat",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run a structured JSON completion with Gemini primary and optional OpenAI fallback."""
    if provider in {"gemini", "gemini_api"}:
        candidates = ["gemini_api"]
    elif provider in {"openai", "openai_compatible"}:
        candidates = ["openai_compatible"]
    else:
        primary = "openai_compatible" if cfg.llm.runner == "openai_compatible" else "gemini_api"
        candidates = [primary]
        fb = cfg.llm.fallback_runner
        if fb in {"gemini_api", "openai_compatible"} and fb not in candidates:
            candidates.append(fb)
        elif not os.environ.get("GEMINI_API_KEY") and os.environ.get("OPENAI_API_KEY"):
            candidates = ["openai_compatible"]

    errors: list[str] = []
    for cand in candidates:
        try:
            if cand == "gemini_api":
                return _call_gemini_structured(system, user, schema, cfg, paths, session, job_tag)
            return _call_openai_structured(system, user, schema, cfg, paths, session, job_tag)
        except Exception as exc:
            errors.append(f"{cand}: {exc}")
            if len(candidates) == 1:
                raise
    raise RuntimeError(" ; ".join(errors))
