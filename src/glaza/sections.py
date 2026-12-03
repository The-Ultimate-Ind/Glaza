"""10-K HTML -> clean text sections with stable IDs (V2, deterministic, no AI).

Section IDs never change: item_1, item_1a, item_1c, item_3, item_7, item_7a, item_9a, ...
Quotes are checked against ``text`` of a section, and ``char_start``/``char_end`` index it.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lxml import etree, html

PARSER_VERSION = "2"

ITEM_TITLES = {
    "1": r"business|general",
    "1a": r"risk\s+factors",
    "1b": r"unresolved\s+staff",
    "1c": r"cybersecurity",
    "2": r"propert",
    "3": r"legal\s+proceedings",
    "4": r"mine\s+safety|submission|reserved",
    "5": r"market\s+for",
    "6": r"selected|\[?\s*reserved",
    "7": r"management|md&a",
    "7a": r"quantitative",
    "8": r"(consolidated\s+)?financial\s+statements",
    "9": r"changes\s+in\s+and|change\s+in",
    "9a": r"controls",
    "9b": r"other\s+information",
    "9c": r"disclosure\s+regarding",
    "10": r"directors",
    "11": r"executive\s+comp",
    "12": r"security\s+ownership",
    "13": r"certain\s+relation",
    "14": r"principal\s+account",
    "15": r"exhibit",
    "16": r"form\s*10-?k\s+summary",
}
ORDER = {k: i for i, k in enumerate(ITEM_TITLES)}
KEEP = ["1", "1a", "1c", "2", "3", "7", "7a", "9a", "10"]
MIN_CHARS = {"1": 4000, "1a": 8000, "1c": 800, "7": 8000}

HEADING = re.compile(
    r"^\W*items?\s*(1[0-6]|[1-9])\s*\(?([abc])?\)?(?=[\s.:|\-–—,]|$)"
    r"(?:\s*(?:and|&|,)\s*\d+[abc]?)?[\s.:|\-–—]*(.*)$",
    re.IGNORECASE,
)
BLOCK_TAGS = {
    "p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table", "ul", "ol",
    "body", "section", "article", "center", "blockquote", "pre", "hr", "br", "td", "th",
}
NOISE = re.compile(r"^(table of contents|\d{1,3}|[ivx]{1,5}|page \d+( of \d+)?|\W*)$", re.I)


@dataclass
class Section:
    section_id: str
    title: str
    text: str
    method: str  # "item_heading" | "mda_heading" | "cross_reference"
    paragraphs: list[dict] = field(default_factory=list)  # [{id, start, end}]

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass
class ParsedFiling:
    parser_version: str
    sections: dict[str, Section]
    issues: list[str]
    source_sha256: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> ParsedFiling:
        d = json.loads(raw)
        return cls(
            d["parser_version"],
            {k: Section(**v) for k, v in d["sections"].items()},
            d["issues"],
            d.get("source_sha256", ""),
        )


def clean_space(s: str) -> str:
    s = s.replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "").replace("\xad", "")
    return re.sub(r"\s+", " ", s).strip()


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1].lower() if isinstance(tag, str) else ""


def _hidden(el) -> bool:
    style = (el.get("style") or "").replace(" ", "").lower()
    return "display:none" in style


def html_to_blocks(raw: bytes) -> list[str]:
    """Visible text as blocks in reading order; a table row is one block with ' | '."""
    raw = re.sub(rb"<\?xml[^>]*\?>", b"", raw, count=1)
    root = html.fromstring(raw, parser=html.HTMLParser(encoding="utf-8", huge_tree=True))
    blocks: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        text = clean_space("".join(buf))
        buf.clear()
        text = re.sub(r"^(\|\s*)+|(\s*\|)+$", "", text).strip()
        text = re.sub(r"(\|\s*){2,}", "| ", text)
        if text and not NOISE.match(text):
            blocks.append(text)

    stack: list[tuple[str, object, bool]] = [("open", root, False)]
    while stack:
        kind, el, in_row = stack.pop()
        if kind == "tail":
            buf.append(el)  # type: ignore[arg-type]
            continue
        tag = _local(el.tag)
        if kind == "close":
            if tag in ("td", "th") and in_row:
                buf.append(" | ")
            elif tag in BLOCK_TAGS and not in_row:
                flush()
            elif tag in ("p", "div", "br", "li"):
                buf.append(" ")
            continue
        if isinstance(el, etree._Comment) or not isinstance(el.tag, str):
            continue
        if (
            tag in ("script", "style", "head", "title")
            or (tag == "header" and "ix" in el.tag)
            or _hidden(el)
        ):
            continue
        if tag in BLOCK_TAGS and not in_row:
            flush()
        row = in_row or tag == "tr"
        stack.append(("close", el, in_row))
        for child in reversed(el):
            if child.tail:
                stack.append(("tail", child.tail, row))
            stack.append(("open", child, row))
        if el.text and not isinstance(el, etree._Comment):
            buf.append(el.text)
    flush()
    return blocks


def heading_item(block: str) -> str | None:
    """'Item 1A. Risk Factors' -> '1a'. None for body text that merely mentions an Item."""
    if len(block) > 220:
        return None
    m = HEADING.match(block)
    if not m:
        return None
    key = m.group(1) + (m.group(2) or "").lower()
    if key not in ITEM_TITLES:
        return None
    rest = re.sub(r"[\s|]+", " ", m.group(3)).strip(" .:-–—\"'“”")
    if not rest or re.fullmatch(r"\(?continued\)?|\d{1,3}", rest, re.I):
        return key
    return key if re.match(r"(?:the\s+)?(?:" + ITEM_TITLES[key] + ")", rest, re.I) else None


def find_runs(blocks: list[str]) -> list[tuple[str, int, int]]:
    """Merge consecutive hits of one Item; each run extends to the next run's start."""
    hits = [(i, key) for i, b in enumerate(blocks) if (key := heading_item(b))]
    runs: list[list] = []
    for i, key in hits:
        if runs and runs[-1][0] == key:
            continue
        runs.append([key, i, len(blocks)])
        if len(runs) > 1:
            runs[-2][2] = i
    return [tuple(r) for r in runs]


def _merge_interrupted(
    runs: list[tuple[str, int, int]], blocks: list[str]
) -> list[tuple[str, int, int]]:
    """Merge A, tiny B, A -> A when a cross-reference line appears mid-section."""
    out = list(runs)
    changed = True
    while changed:
        changed = False
        for k in range(1, len(out) - 1):
            (a, s1, _), (_, s2, e2), (c, _, e3) = out[k - 1], out[k], out[k + 1]
            size = sum(len(b) for b in blocks[s2:e2])
            if a == c and size < 1500:
                out[k - 1 : k + 2] = [(a, s1, e3)]
                changed = True
                break
    return out


def _mda_fallback(blocks: list[str], start_at: int) -> tuple[int, int] | None:
    """Cross-reference filers: the MD&A sits under its own heading further on."""
    head = re.compile(r"^\W*management.{0,3}s\s+discussion\s+and\s+analysis", re.I)
    stop = re.compile(
        r"^\W*(report\s+of\s+independent\s+registered|management.{0,3}s\s+"
        r"(report\s+on\s+internal|responsibility\s+for))",
        re.I,
    )
    best = None
    for i in range(start_at, len(blocks)):
        if len(blocks[i]) < 200 and head.match(blocks[i]):
            j = i + 1
            while j < len(blocks) and not (len(blocks[j]) < 160 and stop.match(blocks[j])):
                j += 1
            size = sum(len(b) for b in blocks[i:j])
            if best is None or size > best[2]:
                best = (i, j, size)
    return (best[0], best[1]) if best and best[2] >= MIN_CHARS["7"] else None


def _cyber_from_mda(blocks: list[str], limit: int = 9000) -> list[str] | None:
    """The passage under a bare 'Cybersecurity risk' heading, up to ``limit`` characters."""
    for i, b in enumerate(blocks):
        if re.fullmatch(r"\W*cybersecurity(\s+risk)?\W*", b, re.I):
            out, size = [], 0
            for x in blocks[i:]:
                if size + len(x) > limit:
                    break
                out.append(x)
                size += len(x)
            return out if size > 800 else None
    return None


def _build(section_id: str, blocks: list[str], method: str) -> Section:
    paras, parts, pos = [], [], 0
    for n, b in enumerate(blocks):
        paras.append({"id": f"{section_id}-p{n:04d}", "start": pos, "end": pos + len(b)})
        parts.append(b)
        pos += len(b) + 1
    return Section(section_id, blocks[0] if blocks else "", "\n".join(parts), method, paras)


def parse_filing(
    raw: bytes, fiscal_year_end: str, source_sha256: str = ""
) -> ParsedFiling:
    """``fiscal_year_end`` (YYYY-MM-DD) decides whether Item 1C is expected."""
    blocks = html_to_blocks(raw)
    runs = _merge_interrupted(find_runs(blocks), blocks)
    sections: dict[str, Section] = {}
    issues: list[str] = []
    for key in KEEP:
        mine = [r for r in runs if r[0] == key]
        if not mine:
            continue
        _, s, e = max(mine, key=lambda r: sum(len(b) for b in blocks[r[1] : r[2]]))
        sections[f"item_{key}"] = _build(f"item_{key}", blocks[s:e], "item_heading")

    item7 = sections.get("item_7")
    if item7 is None or item7.chars < MIN_CHARS["7"]:
        found = _mda_fallback(blocks, 0)
        if found:
            sections["item_7"] = _build("item_7", blocks[found[0] : found[1]], "mda_heading")
            issues.append(
                "item_7: cross-referenced; taken from the Management's Discussion heading"
            )

    item1c = sections.get("item_1c")
    if (
        item1c
        and item1c.chars < MIN_CHARS["1c"]
        and re.search(r"refer to|see |incorporated", item1c.text, re.I)
        and "item_7" in sections
    ):
        found = _cyber_from_mda(sections["item_7"].text.splitlines())
        if found:
            sections["item_1c"] = _build(
                "item_1c", item1c.text.splitlines() + found, "cross_reference"
            )
            issues.append(
                "item_1c: a pointer to the MD&A; the Cybersecurity risk passage "
                "it points to was added"
            )

    for key, minimum in MIN_CHARS.items():
        if key == "1c" and fiscal_year_end < "2023-12-15":
            continue
        sec = sections.get(f"item_{key}")
        if sec is None:
            issues.append(f"item_{key}: not found")
        elif sec.chars < minimum:
            issues.append(f"item_{key}: only {sec.chars} characters")
    return ParsedFiling(PARSER_VERSION, sections, issues, source_sha256=source_sha256)


def load_sections(path: Path) -> ParsedFiling:
    return ParsedFiling.from_json(path.read_text(encoding="utf-8"))
