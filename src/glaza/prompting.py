"""Build what the AI reads: passages, prompt text and the response schema. No AI call here."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT, AiSettings
from .measures import Measure, scale_direction
from .sections import MIN_CHARS, ParsedFiling, Section

PROMPTS = ROOT / "prompts"
WHOLE = {"item_1c"}
LEAD_SHARE = 0.5


@dataclass
class Context:
    text: str
    chars: int
    paragraph_ids: list[str]


def present_sections(parsed: ParsedFiling) -> dict[str, Section]:
    """Sections that hold content. 'Item 1C. Not applicable.' does not count as Item 1C."""
    out = {}
    for sid, sec in parsed.sections.items():
        minimum = MIN_CHARS["1c"] if sid == "item_1c" else 150
        if sec.chars >= minimum:
            out[sid] = sec
    return out


def is_disclosable(measure: Measure, parsed: ParsedFiling) -> tuple[bool, str]:
    """Code-level ``not_disclosed``: a required section is absent, or nothing to read."""
    have = present_sections(parsed)
    missing = [s for s in measure.requires_sections if s not in have]
    if missing:
        names = ", ".join(
            s.replace("item_", "Item ").upper().replace("ITEM", "Item") for s in missing
        )
        return False, f"{names} is not present in this filing, so this measure is not scored."
    if not any(s in have for s in measure.sections_to_read):
        return False, "None of the sections this measure reads is present in this filing."
    return True, ""


def _keyword_score(text: str, patterns: list[re.Pattern]) -> float:
    distinct = sum(bool(p.search(text)) for p in patterns)
    total = sum(len(p.findall(text)) for p in patterns)
    return distinct * 3 + min(total, 8)


def select_paragraphs(measure: Measure, parsed: ParsedFiling, budget: int) -> set[str]:
    """Paragraph ids for one measure, best first, within ``budget`` characters."""
    have = present_sections(parsed)
    patterns = [re.compile(r"\b" + re.escape(k), re.I) for k in measure.keywords]
    chosen: set[str] = set()
    used = 0
    sections = [have[s] for s in measure.sections_to_read if s in have]

    for sec in sections:
        if sec.section_id in WHOLE:
            chosen.update(p["id"] for p in sec.paragraphs)
    readable = [s for s in sections if s.section_id not in WHOLE]

    if measure.selection == "lead" and readable:
        each = int(budget * LEAD_SHARE / len(readable))
        for sec in readable:
            size = 0
            for p in sec.paragraphs:
                n = p["end"] - p["start"]
                if size + n > each:
                    break
                chosen.add(p["id"])
                size += n
            used += size

    ranked = []
    for sec in readable:
        for order, p in enumerate(sec.paragraphs):
            n = p["end"] - p["start"]
            if n < 60 or n > 6000 or p["id"] in chosen:
                continue
            score = _keyword_score(sec.text[p["start"] : p["end"]], patterns)
            if score:
                ranked.append((-score / (1 + n / 3000), order, p["id"], n))
    for _, _, pid, n in sorted(ranked):
        if used + n > budget:
            continue
        chosen.add(pid)
        used += n
    return chosen


def build_context(measures: list[Measure], parsed: ParsedFiling, ai: AiSettings) -> Context:
    """The union of what the measures need, in document order, marked by section."""
    have = present_sections(parsed)
    if ai.context_mode == "full":
        wanted_sections = {s for m in measures for s in m.sections_to_read}
        wanted = {
            p["id"] for sid in wanted_sections if sid in have for p in have[sid].paragraphs
        }
    else:
        wanted = set()
        for m in measures:
            wanted |= select_paragraphs(m, parsed, ai.chars_per_measure)
    parts, ids = [], []
    for sid, sec in have.items():
        keep = [p for p in sec.paragraphs if p["id"] in wanted]
        if not keep:
            continue
        ids += [p["id"] for p in keep]
        body = "\n".join(sec.text[p["start"] : p["end"]] for p in keep)
        note = "" if len(keep) == len(sec.paragraphs) else ' excerpt="true"'
        parts.append(f'<section id="{sid}"{note}>\n{body}\n</section>')
    text = "\n\n".join(parts)
    return Context(text, len(text), ids)


def response_schema(measure_ids: list[str]) -> dict:
    """Schema for the AI's answer."""
    evidence = {
        "type": "object",
        "additionalProperties": False,
        "required": ["section_id", "quote"],
        "properties": {"section_id": {"type": "string"}, "quote": {"type": "string"}},
    }
    item = {
        "type": "object",
        "additionalProperties": False,
        "required": ["measure_id", "status", "score", "summary", "confidence", "evidence"],
        "properties": {
            "measure_id": {"type": "string", "enum": measure_ids},
            "status": {"type": "string", "enum": ["scored", "not_disclosed"]},
            "score": {"anyOf": [{"type": "integer", "enum": list(range(11))}, {"type": "null"}]},
            "summary": {"type": "string"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            "evidence": {"type": "array", "items": evidence},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["measures"],
        "properties": {"measures": {"type": "array", "items": item}},
    }


def measure_text(measures: list[Measure]) -> str:
    direction = scale_direction()
    return "\n".join(
        f"- {m.id} | {m.name}: {m.definition} Scale: {direction} "
        f"Sections: {', '.join(m.sections_to_read)}."
        for m in measures
    )


def rubric_text(measures: list[Measure]) -> str:
    return "\n".join(
        f"{m.id}\n" + "\n".join(f"  {band}: {text}" for band, text in m.rubric.items())
        for m in measures
    )


def render(template: str, values: dict[str, str]) -> str:
    """Fill {{variables}} in one pass, so filing text containing '{{...}}' is left alone."""
    unknown = set(re.findall(r"\{\{(\w+)\}\}", template)) - set(values)
    if unknown:
        raise ValueError(f"prompt template uses unknown variables: {sorted(unknown)}")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)


def load_template(prompt_version: str, measures: list[Measure]) -> tuple[str, str]:
    system = (PROMPTS / prompt_version / "system.md").read_text(encoding="utf-8")
    custom = measures[0].prompt_file if len(measures) == 1 else None
    path = ROOT / custom if custom else PROMPTS / prompt_version / "score.md"
    return system, Path(path).read_text(encoding="utf-8")


def build_prompt(
    company: str,
    fiscal_year: int,
    measures: list[Measure],
    parsed: ParsedFiling,
    ai: AiSettings,
) -> tuple[str, str, Context]:
    system, template = load_template(ai.prompt_version, measures)
    ctx = build_context(measures, parsed, ai)
    user = render(
        template,
        {
            "company_name": company,
            "fiscal_year": str(fiscal_year),
            "measure_definition": measure_text(measures),
            "rubric": rubric_text(measures),
            "section_text": ctx.text,
            "output_schema": json.dumps(response_schema([m.id for m in measures])),
        },
    )
    return system, user, ctx
