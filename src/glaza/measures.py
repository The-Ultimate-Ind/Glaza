"""Load, validate, add and enable/disable the AI measures.

Two files, same shape:
  config/measures.yaml         the 15 default measures, edited by hand
  config/measures_custom.yaml  measures created on the website, written by code

A measure can be disabled, never deleted: its history stays in the output files.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import ROOT

DEFAULTS = ROOT / "config" / "measures.yaml"
CUSTOM = ROOT / "config" / "measures_custom.yaml"
BANDS = ["0-2", "3-4", "5-6", "7-8", "9-10"]
SECTION_IDS = [
    "item_1",
    "item_1a",
    "item_1c",
    "item_2",
    "item_3",
    "item_7",
    "item_7a",
    "item_9a",
    "item_10",
]


class Measure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    name: str = Field(min_length=3, max_length=80)
    enabled: bool = True
    definition: str = Field(min_length=20, max_length=1200)
    sections_to_read: list[str] = Field(min_length=1)
    requires_sections: list[str] = []
    selection: Literal["keywords", "lead"] = "keywords"
    keywords: list[str] = []
    rubric: dict[str, str]
    created: date | None = None
    prompt_file: str | None = None  # set when a custom measure has its own edited prompt

    @field_validator("sections_to_read", "requires_sections")
    @classmethod
    def _known_sections(cls, v: list[str]) -> list[str]:
        unknown = [s for s in v if s not in SECTION_IDS]
        if unknown:
            raise ValueError(f"unknown sections {unknown}; use {SECTION_IDS}")
        return v

    @field_validator("rubric")
    @classmethod
    def _all_bands(cls, v: dict[str, str]) -> dict[str, str]:
        missing = [b for b in BANDS if not (v.get(b) or "").strip()]
        if missing or set(v) - set(BANDS):
            raise ValueError(f"rubric needs exactly these bands: {BANDS}")
        return {b: v[b].strip() for b in BANDS}


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40].strip("_")
    return slug if re.match(r"[a-z]", slug) else f"m_{slug}"


def _read(path: Path) -> list[Measure]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [Measure.model_validate(m) for m in data.get("measures", [])]


def scale_direction(path: Path = DEFAULTS) -> str:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["scale_direction"]


def load_measures(
    include_disabled: bool = False,
    defaults: Path | None = None,
    custom: Path | None = None,
) -> list[Measure]:
    measures = _read(defaults or DEFAULTS) + _read(custom or CUSTOM)
    ids = [m.id for m in measures]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate measure ids: {sorted(dupes)}")
    return [m for m in measures if m.enabled or include_disabled]


def add_measure(
    measure: Measure, custom: Path | None = None, defaults: Path | None = None
) -> None:
    custom = custom or CUSTOM
    existing = load_measures(include_disabled=True, defaults=defaults, custom=custom)
    if measure.id in {m.id for m in existing}:
        raise ValueError(f"a measure with id '{measure.id}' already exists")
    saved = [m.model_dump(mode="json", exclude_none=True) for m in _read(custom)]
    saved.append(measure.model_dump(mode="json", exclude_none=True))
    _write(custom, saved)


def set_enabled(
    measure_id: str,
    enabled: bool,
    custom: Path | None = None,
    defaults: Path | None = None,
) -> None:
    """Flip one flag. In the hand-edited file only that line changes (comments survive)."""
    custom, defaults = custom or CUSTOM, defaults or DEFAULTS
    items = _read(custom)
    if any(m.id == measure_id for m in items):
        for m in items:
            if m.id == measure_id:
                m.enabled = enabled
        _write(custom, [m.model_dump(mode="json", exclude_none=True) for m in items])
        return
    text = defaults.read_text(encoding="utf-8")
    block = rf"- id: {re.escape(measure_id)}\n(?:    .*\n)*?    enabled: "
    pattern = re.compile(rf"({block})(true|false)")
    new, n = pattern.subn(
        lambda m: m.group(1) + ("true" if enabled else "false"), text, count=1
    )
    if n == 0:
        raise KeyError(measure_id)
    _replace(defaults, new)


def _write(path: Path, measures: list[dict]) -> None:
    header = "# Measures created on the website. Written by code; disable, never delete.\n"
    _replace(
        path,
        header
        + yaml.safe_dump(
            {"schema_version": 1, "measures": measures},
            sort_keys=False,
            allow_unicode=True,
            width=100,
        ),
    )


def _replace(path: Path, text: str) -> None:
    tmp = path.with_suffix(".yaml.part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
