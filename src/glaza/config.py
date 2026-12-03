"""Load config.yaml and xbrl_tag_map.yaml into validated objects.

Validation happens here once, so a typo in the YAML fails loudly at start-up instead of
producing a half-finished run.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[2]


class SecSettings(BaseModel):
    app_name: str
    contact_email: str | None = None
    max_requests_per_second: float = Field(5, gt=0, le=10)
    max_parallel_downloads: int = Field(4, ge=1, le=8)
    timeout_seconds: float = 300
    retries: int = Field(3, ge=0)

    def user_agent(self) -> str:
        """SEC requires 'Name email' in the User-Agent. The env variable wins over YAML."""
        email = os.environ.get("SEC_CONTACT_EMAIL") or self.contact_email
        if not email:
            raise SystemExit(
                "SEC requires a contact email in the User-Agent header.\n"
                "Set sec.contact_email in config.yaml, config.local.yaml, or the "
                "SEC_CONTACT_EMAIL environment variable."
            )
        return f"{self.app_name} {email}"


class CikOverride(BaseModel):
    filings_cik: int
    note: str


class Universe(BaseModel):
    tickers: list[str]
    n_fiscal_years: int = Field(3, ge=1, le=10)
    cik_overrides: dict[str, CikOverride] = {}
    statement_types: dict[Literal["bank", "insurer"], list[int]] = {}


class Paths(BaseModel):
    raw: Path
    processed: Path
    web_data: Path
    schema_dir: Path = Field(alias="schema")

    def resolve(self) -> Paths:
        """Turn the relative paths from YAML into absolute paths under the project root."""
        data_override = os.environ.get("GLAZA_DATA_DIR")
        cache_override = os.environ.get("GLAZA_CACHE_DIR")
        raw_path = (
            Path(cache_override) / "sec"
            if cache_override
            else (Path(data_override) / "raw" / "sec" if data_override else ROOT / self.raw)
        )
        processed_path = (
            Path(data_override) / "processed" if data_override else ROOT / self.processed
        )
        return Paths(
            raw=raw_path,
            processed=processed_path,
            web_data=ROOT / self.web_data,
            schema=ROOT / self.schema_dir,
        )


class LlmSettings(BaseModel):
    runner: Literal["antigravity_scheduled", "gemini_api", "openai_compatible"] = (
        "antigravity_scheduled"
    )
    openai_base_url: str = "https://api.openai.com/v1"


class AiSettings(BaseModel):
    """V2 scoring settings (config.yaml, section ``ai``)."""

    prompt_version: str = "v2.0"
    context_mode: Literal["passages", "full"] = "passages"
    chars_per_measure: int = 9000
    scoring_model: str | None = None  # None = any model may submit
    api_model: str = "gemini-2.5-flash"
    api_effort: Literal["low", "medium", "high"] = "medium"
    api_max_tokens: int = 16000
    max_api_usd: float = 0
    price_input: float = 0.15
    price_output: float = 0.60


class Config(BaseModel):
    sec: SecSettings
    universe: Universe
    paths: Paths
    llm: LlmSettings = LlmSettings()
    ai: AiSettings = AiSettings()


class Concept(BaseModel):
    label: str
    period: Literal["duration", "instant"]
    unit: str
    tags: list[str]


def load_config(path: Path | None = None) -> Config:
    path = path or ROOT / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    local = path.with_name("config.local.yaml")  # git-ignored: personal settings only
    if local.exists():
        for section, values in (yaml.safe_load(local.read_text(encoding="utf-8")) or {}).items():
            data.setdefault(section, {}).update(values)
    cfg = Config.model_validate(data)
    cfg.paths = cfg.paths.resolve()
    return cfg


def save_universe_tickers(tickers: list[str], path: Path | None = None) -> list[str]:
    """Update ``universe.tickers`` in config.yaml while preserving comments and layout."""
    path = path or ROOT / "config.yaml"
    cleaned = []
    seen = set()
    for t in tickers:
        u = str(t).strip().upper()
        if u and u not in seen:
            cleaned.append(u)
            seen.add(u)
    text = path.read_text(encoding="utf-8")
    lines = []
    for i in range(0, len(cleaned), 10):
        chunk = ", ".join(cleaned[i : i + 10])
        if i == 0 and len(cleaned) <= 10:
            lines.append(f"  tickers: [{chunk}]")
        elif i == 0:
            lines.append(f"  tickers: [{chunk},")
        elif i + 10 >= len(cleaned):
            lines.append(f"            {chunk}]")
        else:
            lines.append(f"            {chunk},")
    replacement = "\n".join(lines) if lines else "  tickers: []"
    pattern = re.compile(r"^  tickers:\s*\[.*?\]", re.MULTILINE | re.DOTALL)
    if pattern.search(text):
        new_text, count = pattern.subn(replacement, text, count=1)
        if count == 0:
            raise ValueError("Could not update tickers block in config.yaml")
    else:
        data = yaml.safe_load(text)
        data.setdefault("universe", {})["tickers"] = cleaned
        new_text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    tmp = path.with_suffix(".yaml.part")
    tmp.write_text(new_text, encoding="utf-8")
    tmp.replace(path)
    load_config(path)
    return cleaned


def save_sec_contact_email(email: str, config_path: Path | None = None) -> str:
    """Persist SEC User-Agent contact email into git-ignored ``config.local.yaml``."""
    cleaned = email.strip()
    if not cleaned or "@" not in cleaned or "." not in cleaned.split("@", 1)[1] or any(
        c.isspace() for c in cleaned
    ):
        raise ValueError("Enter a valid contact email address (e.g. you@example.com).")
    base_path = config_path or (ROOT / "config.yaml")
    local_path = base_path.with_name("config.local.yaml")
    data = (
        yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if local_path.exists()
        else {}
    )
    if not isinstance(data, dict):
        data = {}
    sec_section = data.setdefault("sec", {})
    if not isinstance(sec_section, dict):
        sec_section = {}
        data["sec"] = sec_section
    sec_section["contact_email"] = cleaned
    tmp = local_path.with_suffix(".yaml.part")
    tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(local_path)
    load_config(base_path)
    return cleaned


def load_tag_map(path: Path | None = None) -> dict[str, Concept]:
    path = path or ROOT / "xbrl_tag_map.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {name: Concept.model_validate(spec) for name, spec in raw["concepts"].items()}
