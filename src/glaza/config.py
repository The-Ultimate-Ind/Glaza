"""Load config.yaml and xbrl_tag_map.yaml into validated objects.

Validation happens here once, so a typo in the YAML fails loudly at start-up instead of
producing a half-finished run.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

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
    fallback_runner: Literal["none", "openai_compatible", "gemini_api"] = "none"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"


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
    allow_free_tier_gemini: bool = False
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


def load_dotenv_if_present(root: Path = ROOT) -> None:
    """Load simple KEY=VALUE lines from ``.env`` without overriding existing env vars."""
    env_path = root / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key:
            os.environ.setdefault(key, val)


def load_config(path: Path | None = None) -> Config:
    path = path or ROOT / "config.yaml"
    load_dotenv_if_present(path.parent)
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
    local_path = path.with_name("config.local.yaml")
    if local_path.exists():
        ldata = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if isinstance(ldata, dict) and isinstance(ldata.get("universe"), dict):
            ldata["universe"].pop("tickers", None)
            if not ldata["universe"]:
                ldata.pop("universe", None)
            ltmp = local_path.with_suffix(".yaml.part")
            ltmp.write_text(
                yaml.safe_dump(ldata, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            ltmp.replace(local_path)
    load_config(path)
    return cleaned


def save_local_tickers(tickers: list[str], config_path: Path | None = None) -> list[str]:
    """Persist local watchlist ``universe.tickers`` into git-ignored ``config.local.yaml``."""
    base_path = config_path or (ROOT / "config.yaml")
    local_path = base_path.with_name("config.local.yaml")
    cleaned: list[str] = []
    seen: set[str] = set()
    for t in tickers:
        u = str(t).strip().upper()
        if u and u not in seen:
            cleaned.append(u)
            seen.add(u)
    data = (
        yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if local_path.exists()
        else {}
    )
    if not isinstance(data, dict):
        data = {}
    uni = data.setdefault("universe", {})
    if not isinstance(uni, dict):
        uni = {}
        data["universe"] = uni
    uni["tickers"] = cleaned
    tmp = local_path.with_suffix(".yaml.part")
    tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(local_path)
    load_config(base_path)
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


def mask_secret(value: str | None) -> str | None:
    """Return a non-sensitive masked display hint for an API key."""
    if not value:
        return None
    s = value.strip()
    if not s:
        return None
    return f"••••{s[-4:]}" if len(s) >= 4 else "••••"


def _write_dotenv_updates(env_path: Path, updates: dict[str, str | None]) -> None:
    """Update ``.env`` atomically with chmod 0600, keeping unrelated entries."""
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()
    handled: set[str] = set()
    new_lines: list[str] = []
    for raw in existing_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(raw)
            continue
        k = stripped.split("=", 1)[0].strip()
        if k.startswith("export "):
            k = k[7:].strip()
        if k not in updates:
            new_lines.append(raw)
            continue
        handled.add(k)
        val = updates[k]
        if val:
            safe = val.replace('"', '\\"')
            new_lines.append(f'{k}="{safe}"')
            os.environ[k] = val
        else:
            os.environ.pop(k, None)
    for k, val in updates.items():
        if k in handled:
            continue
        if val:
            safe = val.replace('"', '\\"')
            new_lines.append(f'{k}="{safe}"')
            os.environ[k] = val
        else:
            os.environ.pop(k, None)
    text = ("\n".join(new_lines).rstrip() + "\n") if new_lines else ""
    tmp = env_path.with_suffix(".env.part")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(env_path)


def local_settings_summary(cfg: Config) -> dict[str, Any]:
    """Return safe local settings state (never exposing raw API keys)."""
    sec_email = os.environ.get("SEC_CONTACT_EMAIL") or cfg.sec.contact_email
    gem = os.environ.get("GEMINI_API_KEY") or ""
    oai = os.environ.get("OPENAI_API_KEY") or ""
    return {
        "sec_email_configured": bool(sec_email),
        "sec_contact_email": sec_email,
        "gemini_key_configured": bool(gem.strip()),
        "gemini_key_hint": mask_secret(gem),
        "openai_key_configured": bool(oai.strip()),
        "openai_key_hint": mask_secret(oai),
        "runner": cfg.llm.runner,
        "fallback_runner": cfg.llm.fallback_runner,
        "openai_model": cfg.llm.openai_model,
        "api_model": cfg.ai.api_model,
        "max_api_usd": cfg.ai.max_api_usd,
        "allow_free_tier_gemini": cfg.ai.allow_free_tier_gemini,
    }


def save_local_settings(updates: dict[str, Any], config_path: Path | None = None) -> dict[str, Any]:
    """Persist personal preferences to ``config.local.yaml`` and API keys to ``.env``."""
    base_path = config_path or (ROOT / "config.yaml")
    local_path = base_path.with_name("config.local.yaml")
    env_path = base_path.with_name(".env")

    data = (
        yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if local_path.exists()
        else {}
    )
    if not isinstance(data, dict):
        data = {}

    email = updates.get("contact_email")
    if isinstance(email, str) and email.strip():
        save_sec_contact_email(email, base_path)
        data = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}

    llm_sec = data.setdefault("llm", {})
    ai_sec = data.setdefault("ai", {})

    if updates.get("runner") in {"antigravity_scheduled", "gemini_api", "openai_compatible"}:
        llm_sec["runner"] = updates["runner"]
    if updates.get("fallback_runner") in {"none", "openai_compatible", "gemini_api"}:
        llm_sec["fallback_runner"] = updates["fallback_runner"]
    if isinstance(updates.get("openai_model"), str) and updates["openai_model"].strip():
        llm_sec["openai_model"] = updates["openai_model"].strip()
    if isinstance(updates.get("api_model"), str) and updates["api_model"].strip():
        ai_sec["api_model"] = updates["api_model"].strip()
    if "max_api_usd" in updates and updates["max_api_usd"] is not None:
        cap = float(updates["max_api_usd"])
        if cap < 0:
            raise ValueError("max_api_usd must be >= 0.")
        ai_sec["max_api_usd"] = cap
    if "allow_free_tier_gemini" in updates and updates["allow_free_tier_gemini"] is not None:
        ai_sec["allow_free_tier_gemini"] = bool(updates["allow_free_tier_gemini"])

    tmp = local_path.with_suffix(".yaml.part")
    tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(local_path)

    env_updates: dict[str, str | None] = {}
    if "gemini_api_key" in updates and updates["gemini_api_key"] is not None:
        env_updates["GEMINI_API_KEY"] = str(updates["gemini_api_key"]).strip() or None
    if "openai_api_key" in updates and updates["openai_api_key"] is not None:
        env_updates["OPENAI_API_KEY"] = str(updates["openai_api_key"]).strip() or None
    if env_updates:
        _write_dotenv_updates(env_path, env_updates)

    cfg = load_config(base_path)
    return local_settings_summary(cfg)


def load_tag_map(path: Path | None = None) -> dict[str, Concept]:
    path = path or ROOT / "xbrl_tag_map.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {name: Concept.model_validate(spec) for name, spec in raw["concepts"].items()}
