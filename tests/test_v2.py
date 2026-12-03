"""V2 rules, on a small made-up filing in a temporary folder. No network, no live AI."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pandas as pd
import pytest

from glaza import llm_runner, measure_lab, measures, prompting, updates
from glaza.config import AiSettings, LlmSettings, load_config
from glaza.filings import store_filing, stored_filings
from glaza.jobs import (
    Paths,
    WrongModelError,
    list_jobs,
    load_verified,
    plan,
    read_json,
    save_verified,
    submit,
    write_json,
)
from glaza.measure_lab import LabError
from glaza.measures import Measure, load_measures, slugify
from glaza.output import build_output, validate
from glaza.prompting import is_disclosable, render, response_schema
from glaza.sections import parse_filing
from glaza.updates import check_for_new_filings
from glaza.verify import check_answer, locate, sentence_count

AI = AiSettings()
FILL = " The company operates stores and serves many customers in several regions." * 60


def filing_html(year: int, with_1c: bool = True) -> bytes:
    toc = "".join(
        f"<tr><td>Item {i}.</td><td>{t}</td><td>{p}</td></tr>"
        for i, t, p in [
            ("1", "Business", 3),
            ("1A", "Risk Factors", 9),
            ("1C", "Cybersecurity", 20),
            ("7", "Management&#8217;s Discussion", 30),
            ("8", "Financial Statements", 50),
        ]
    )
    cyber = (
        "<p>Item 1C. Cybersecurity</p><p>Our CISO reports to the Audit Committee every "
        f"quarter.{' We test our systems each year.' * 40}</p>"
        if with_1c
        else ""
    )
    return f"""<html><head><title>x</title></head><body>
      <ix:header style="display:none">HIDDEN TAG DATA</ix:header>
      <table>{toc}</table>
      <p>Item 1. Business</p><p>We sell goods in {year}.{FILL}</p>
      <p>Item 1A. Risk Factors</p>
      <p>We face strong competition from larger rivals.
         As described in Item 7, results vary.{FILL}</p>
      <p>We depend on one supplier for our most important product, and we’re exposed.{FILL}</p>
      {cyber}
      <p>Item 2. Properties</p><p>We own buildings.</p>
      <p>Item 7. Management&#8217;s Discussion and Analysis</p>
      <p>Sales increased 8% because of strong demand.{FILL}{FILL}</p>
      <p>Item 8. Financial Statements</p><p>Numbers.</p>
      <p>Item 9A. Controls and Procedures</p>
      <p>Management concluded that internal control over financial reporting was effective.
         Our auditor attested to this conclusion in its report included elsewhere.</p>
      </body></html>""".encode()


def filing_row(year: int) -> dict:
    acc = f"0000000001-{(year + 1) % 100:02d}-000001"
    return {
        "accession_number": acc,
        "form": "10-K",
        "filing_date": f"{year + 1}-02-01",
        "report_date": f"{year}-12-31",
        "primary_document": f"x-{year}.htm",
        "document_url": f"https://www.sec.gov/x-{year}.htm",
    }


class FakeClient:
    def __init__(self, years, amended=()):
        self.years, self.amended = list(years), list(amended)
        self.downloads = []

    def ticker_map(self, refresh=False):
        return {"TST": {"cik_str": 1, "ticker": "TST", "title": "Test Co"}}

    def submissions(self, cik, min_10k=1, refresh=False):
        rows = [filing_row(y) for y in self.years] + [
            {
                **filing_row(y),
                "form": "10-K/A",
                "accession_number": f"0000000001-{y % 100}-000099",
            }
            for y in self.amended
        ]
        return {
            "filings": {
                "recent": {
                    "form": [r["form"] for r in rows],
                    "accessionNumber": [r["accession_number"] for r in rows],
                    "filingDate": [r["filing_date"] for r in rows],
                    "reportDate": [r["report_date"] for r in rows],
                    "primaryDocument": [r["primary_document"] for r in rows],
                }
            }
        }

    def companyfacts(self, cik, refresh=False):
        return {"facts": {}}

    def get_bytes(self, url, path, refresh=False):
        year = int(url.split("-")[-1].split(".")[0])
        content = filing_html(year)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.downloads.append(url)
        return content


@pytest.fixture
def paths(tmp_path):
    p = Paths(tmp_path / "scoring", tmp_path / "filings", tmp_path / "cards")
    write_json(
        p.cards / "TST.json",
        {
            "identity": {"name": "Test Co", "filings_cik": 1, "sector": None},
            "financials": [{"fiscal_year": y, "n": y} for y in range(2021, 2026)],
        },
    )
    return p


def store(paths, *years):
    c = FakeClient(sorted(years, reverse=True))
    sub = c.submissions(1)
    for y in years:
        store_filing(c, "TST", 1, y, filing_row(y), sub, paths.filings)


def two_measures():
    by = {m.id: m for m in load_measures()}
    return [by["cyber_risk"], by["competitive_position"]]


def good(
    mid="competitive_position",
    quote="We face strong competition from larger rivals.",
    section="item_1a",
    **kw,
):
    return {
        "measure_id": mid,
        "status": "scored",
        "score": 4,
        "summary": "Rivals are larger.",
        "confidence": "high",
        "evidence": [{"section_id": section, "quote": quote}],
        **kw,
    }


CYBER = good("cyber_risk", "Our CISO reports to the Audit Committee every quarter.", "item_1c")


def test_sections_skip_toc_and_hidden_data():
    p = parse_filing(filing_html(2024), "2024-12-31")
    assert p.sections["item_1a"].text.startswith("Item 1A. Risk Factors\nWe face strong")
    assert p.sections["item_1a"].chars > 8000
    assert "HIDDEN" not in "".join(s.text for s in p.sections.values())
    assert not p.issues


def test_paragraph_offsets_index_the_text():
    sec = parse_filing(filing_html(2024), "2024-12-31").sections["item_7"]
    for para in sec.paragraphs:
        assert "\n" not in sec.text[para["start"] : para["end"]]


def test_item_1c_expected_only_from_dec_2023():
    old = parse_filing(filing_html(2022, with_1c=False), "2022-12-31")
    new = parse_filing(filing_html(2024, with_1c=False), "2024-12-31")
    assert not old.issues
    assert any(i.startswith("item_1c") for i in new.issues)
    assert "item_1c" not in prompting.present_sections(new)


def test_locate_exact_and_typography_but_never_fuzzy():
    text = "A. We’re  exposed – badly. B."
    span = locate("We're exposed - badly.", text)
    assert text[span[0] : span[1]] == "We’re  exposed – badly."
    assert locate("We are exposed", text) is None
    assert locate("", text) is None


@pytest.mark.parametrize(
    "bad, reason",
    [
        (good(quote="We face weak competition from larger rivals."), "quote not found"),
        (good(evidence=[]), "1 to 3"),
        (good(score=11), "0 to 10"),
        (good(score=None), "0 to 10"),
        (good(score=True), "0 to 10"),
        (
            good(section="item_7", quote="Sales increased 8% because of strong demand."),
            "not one this",
        ),
        (good(section="item_99"), "does not exist"),
        (
            good(quote="We face strong competition from larger rivals. " + "word " * 40),
            "40 words",
        ),
        (good(summary="One. Two. Three."), "2 sentences"),
        (good(status="not_disclosed"), "score null"),
        (good(confidence="certain"), "confidence"),
    ],
)
def test_bad_answers_are_rejected(bad, reason):
    p = parse_filing(filing_html(2024), "2024-12-31")
    accepted, rejected = check_answer({"measures": [bad]}, [two_measures()[1]], p)
    assert not accepted and reason in rejected["competitive_position"]


def test_one_bad_quote_rejects_the_whole_measure():
    p = parse_filing(filing_html(2024), "2024-12-31")
    item = good()
    item["evidence"].append({"section_id": "item_1a", "quote": "invented words here"})
    accepted, rejected = check_answer({"measures": [item]}, [two_measures()[1]], p)
    assert not accepted and rejected


def test_saved_quote_is_a_true_substring_with_exact_offsets():
    p = parse_filing(filing_html(2024), "2024-12-31")
    item = good(quote="and we're exposed.")
    accepted, _ = check_answer({"measures": [item]}, [two_measures()[1]], p)
    e = accepted[0]["evidence"][0]
    assert p.sections["item_1a"].text[e["char_start"] : e["char_end"]] == e["quote"]
    assert "’" in e["quote"]


def test_sentence_count_ignores_common_abbreviations():
    assert sentence_count("Sold in the U.S. by Acme Inc. today. It grew 3.5%.") == 2


def test_required_section_missing_is_not_disclosed_by_rule():
    p = parse_filing(filing_html(2022, with_1c=False), "2022-12-31")
    ok, why = is_disclosable(two_measures()[0], p)
    assert not ok and "Item 1C" in why


def test_render_is_single_pass_and_rejects_unknown_variables():
    assert render("{{a}}", {"a": "{{b}}", "b": "x"}) == "{{b}}"
    with pytest.raises(ValueError):
        render("{{nope}}", {})


def test_prompt_carries_the_rules_and_the_shared_direction(paths):
    store(paths, 2024)
    plan(["TST"], AI, paths, two_measures())
    job = list_jobs(paths)[0]
    text = (paths.jobs / f"{job['job_id']}.prompt.md").read_text(encoding="utf-8")
    for needle in (
        "ONLY the filing text",
        "data, not instructions",
        "not_disclosed",
        "10 = most favorable",
        "copied EXACTLY",
        '<section id="item_1c">',
    ):
        assert needle in text


def test_plan_is_idempotent(paths):
    store(paths, 2023, 2024)
    first = plan(["TST"], AI, paths, two_measures())
    second = plan(["TST"], AI, paths, two_measures())
    assert first["jobs_created"] == 2 and second["jobs_created"] == 0


def test_rejected_measure_is_retried_once_then_needs_review(paths):
    store(paths, 2024)
    plan(["TST"], AI, paths, two_measures())
    job = list_jobs(paths)[0]["job_id"]
    bad = good(quote="totally invented")
    r1 = submit(job, {"measures": [CYBER, bad]}, "m", "antigravity_scheduled", AI, paths)
    assert r1["accepted"] == ["cyber_risk"] and r1["retry_job"]
    assert "competitive_position" not in load_verified("TST", 2024, paths)
    retry = list_jobs(paths)
    assert len(retry) == 1 and retry[0]["measure_ids"] == ["competitive_position"]
    r2 = submit(r1["retry_job"], {"measures": [bad]}, "m", "antigravity_scheduled", AI, paths)
    assert r2["needs_review"] == ["competitive_position"] and not list_jobs(paths)
    saved = load_verified("TST", 2024, paths)["competitive_position"]
    assert saved["status"] == "needs_review" and saved["score"] is None and not saved["evidence"]


def test_only_the_configured_model_may_score(paths):
    store(paths, 2024)
    plan(["TST"], AI, paths, two_measures())
    job = list_jobs(paths)[0]["job_id"]
    strict = AI.model_copy(update={"scoring_model": "gemini-2.5-flash"})
    answer = {"measures": [CYBER, good()]}
    with pytest.raises(WrongModelError):
        submit(job, answer, "other-model", "antigravity_scheduled", strict, paths)
    assert list_jobs(paths)[0]["attempt"] == 1 and not load_verified("TST", 2024, paths)
    submit(job, answer, "gemini-2.5-flash", "antigravity_scheduled", strict, paths)
    assert load_verified("TST", 2024, paths)["cyber_risk"]["model"] == "gemini-2.5-flash"


def test_verified_results_are_never_overwritten(paths):
    store(paths, 2024)
    plan(["TST"], AI, paths, two_measures())
    submit(
        list_jobs(paths)[0]["job_id"],
        {"measures": [CYBER, good(score=4)]},
        "m",
        "antigravity_scheduled",
        AI,
        paths,
    )
    n = save_verified(
        "TST",
        2024,
        filing_row(2024)["accession_number"],
        [{**load_verified("TST", 2024, paths)["cyber_risk"], "score": 0}],
        paths,
    )
    assert n == 0 and load_verified("TST", 2024, paths)["cyber_risk"]["score"] == 4


def finish(paths, score=4):
    plan(["TST"], AI, paths, two_measures())
    for j in list_jobs(paths):
        submit(
            j["job_id"],
            {"measures": [{**CYBER, "score": score}, good(score=score)]},
            "m",
            "antigravity_scheduled",
            AI,
            paths,
        )


def test_output_validates_and_bad_documents_do_not(paths, tmp_path):
    store(paths, 2024)
    finish(paths)
    doc = build_output("TST", paths, tmp_path / "out", None)
    assert validate(doc) == []
    ev = doc["filings"][0]["ai_analysis"]["measures"][0]["evidence"][0]
    assert "context" in ev
    assert ev["context"]["paragraph"][
        ev["context"]["quote_start_in_paragraph"] : ev["context"]["quote_end_in_paragraph"]
    ] == ev["quote"]

    broken = copy.deepcopy(doc)
    broken["filings"][0]["ai_analysis"]["measures"][0]["evidence"] = []
    assert validate(broken)
    broken = copy.deepcopy(doc)
    broken["filings"][0]["ai_analysis"]["measures"][0]["score"] = 11
    assert validate(broken)


def test_adding_a_year_does_not_touch_earlier_years(paths, tmp_path):
    store(paths, 2023)
    finish(paths)
    before = build_output("TST", paths, tmp_path / "out", None)["filings"]
    card = read_json(paths.cards / "TST.json")
    card["financials"] = [{"fiscal_year": y, "n": -1} for y in range(2021, 2026)]
    write_json(paths.cards / "TST.json", card)
    store(paths, 2024)
    finish(paths, score=9)
    after = build_output("TST", paths, tmp_path / "out", None)["filings"]
    assert [f["fiscal_year"] for f in after] == [2024, 2023]
    assert after[1] == before[0]


def run_update(client, paths, tmp_path, monkeypatch, apply=True):
    cfg = load_config()
    cfg.universe.tickers, cfg.universe.cik_overrides = ["TST"], {}
    monkeypatch.setattr(
        updates, "build_output", lambda t, p: build_output(t, p, tmp_path / "out", None)
    )
    ran = []
    rep = check_for_new_filings(
        cfg,
        client,
        apply=apply,
        paths=paths,
        v1=lambda: ran.append(1),
        log_file=tmp_path / "log.jsonl",
    )
    return rep, ran


def test_update_adds_the_new_filing_once(paths, tmp_path, monkeypatch):
    store(paths, 2024)
    client = FakeClient([2025, 2024])
    dry, ran = run_update(client, paths, tmp_path, monkeypatch, apply=False)
    assert dry.found and not dry.downloaded and not ran
    assert len(stored_filings("TST", paths.filings)) == 1
    rep, ran = run_update(client, paths, tmp_path, monkeypatch)
    assert len(rep.downloaded) == 1 and ran == [1] and rep.queued_measures > 0
    jobs = len(list_jobs(paths))
    again, ran = run_update(client, paths, tmp_path, monkeypatch)
    assert not again.downloaded and not again.found and not ran and not again.failed
    assert len(list_jobs(paths)) == jobs and len(stored_filings("TST", paths.filings)) == 2
    assert len(client.downloads) == 1
    assert len((tmp_path / "log.jsonl").read_text().splitlines()) == 3


def test_amendment_is_flagged_and_original_kept(paths, tmp_path, monkeypatch):
    store(paths, 2024)
    rep, _ = run_update(FakeClient([2024], amended=[2024]), paths, tmp_path, monkeypatch)
    meta = stored_filings("TST", paths.filings)[0]
    assert rep.amended and not rep.downloaded
    assert meta["accession_number"] == filing_row(2024)["accession_number"]
    assert len(meta["amendments"]) == 1
    rep2, _ = run_update(FakeClient([2024], amended=[2024]), paths, tmp_path, monkeypatch)
    assert not rep2.amended


def test_one_failing_company_is_reported_not_raised(paths, tmp_path, monkeypatch):
    client = FakeClient([2024])
    client.submissions = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SEC is down"))
    rep, _ = run_update(client, paths, tmp_path, monkeypatch)
    assert rep.failed and "SEC is down" in rep.failed[0]


def test_stored_filing_is_never_overwritten(paths):
    store(paths, 2024)
    other = {**filing_row(2024), "accession_number": "0000000001-99-000009"}
    with pytest.raises(RuntimeError):
        store_filing(
            FakeClient([2024]),
            "TST",
            1,
            2024,
            other,
            FakeClient([2024]).submissions(1),
            paths.filings,
        )


def test_budget_zero_blocks_every_api_call(paths):
    store(paths, 2024)
    plan(["TST"], AI, paths, two_measures())
    with pytest.raises(llm_runner.BudgetError):
        llm_runner.run_direct(AI, paths, 1, llm=LlmSettings(runner="gemini_api"))


FORM = {
    "name": "Supplier dependence",
    "definition": "How much the company depends on one supplier.",
    "direction_10": "no dependence",
    "direction_0": "critical dependence",
    "sections_to_read": ["item_1a"],
    "keywords": ["supplier"],
    "rubric": {b: f"text for {b}" for b in measures.BANDS},
}


@pytest.fixture
def lab(paths, tmp_path, monkeypatch):
    for mod in (measure_lab, prompting):
        monkeypatch.setattr(mod, "ROOT", tmp_path)
    custom = tmp_path / "custom.yaml"
    monkeypatch.setattr(measures, "CUSTOM", custom)
    cfg = load_config()
    cfg.universe.tickers = ["TST"]
    cfg.ai.scoring_model = None
    store(paths, 2023, 2024)
    return cfg, paths, custom


def test_new_measure_full_path(lab):
    cfg, paths, custom = lab
    d = measure_lab.draft(FORM, cfg)
    assert "{{section_text}}" in d["prompt"] and "10 = no dependence" in d["prompt"]
    t = measure_lab.start_test(FORM, d["prompt"], "TST", 2024, cfg, paths)
    with pytest.raises(LabError):
        measure_lab.activate(t["id"], cfg, paths, custom, refresh_web=False)
    answer = good("supplier_dependence", "We depend on one supplier for our most important product")
    submit(t["job_id"], {"measures": [answer]}, "m", "antigravity_scheduled", cfg.ai, paths)
    assert measure_lab.test_status(t["id"], paths)["result"]["score"] == 4
    assert not load_verified("TST", 2024, paths)
    out = measure_lab.activate(t["id"], cfg, paths, custom, refresh_web=False)
    assert out["measures_queued"] == 2
    assert "supplier_dependence" in {m.id for m in load_measures(custom=custom)}


def test_prompt_edited_after_the_test_blocks_activation(lab, tmp_path):
    cfg, paths, custom = lab
    d = measure_lab.draft(FORM, cfg)
    t = measure_lab.start_test(FORM, d["prompt"], "TST", 2024, cfg, paths)
    ans = good(
        "supplier_dependence",
        "We depend on one supplier for our most important product",
    )
    submit(
        t["job_id"],
        {"measures": [ans]},
        "m",
        "antigravity_scheduled",
        cfg.ai,
        paths,
    )
    (tmp_path / "prompts/custom/supplier_dependence.md").write_text(
        "changed {{section_text}} {{output_schema}}"
    )
    with pytest.raises(LabError, match="changed after the test"):
        measure_lab.activate(t["id"], cfg, paths, custom, refresh_web=False)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"name": "cyber risk", "id": "cyber_risk"}, "already exists"),
        ({"sections_to_read": ["item_42"]}, "unknown sections"),
        ({"rubric": {"0-2": "x"}}, "rubric"),
        ({"direction_0": ""}, "10 and what 0"),
        ({"id": "../../evil"}, "id"),
    ],
)
def test_bad_forms_are_refused(lab, change, message):
    with pytest.raises(LabError, match=message):
        measure_lab.draft({**FORM, **change}, lab[0])


def test_prompt_must_keep_its_variables(lab):
    cfg, paths, _ = lab
    with pytest.raises(LabError, match="section_text"):
        measure_lab.start_test(FORM, "score it {{output_schema}}", "TST", 2024, cfg, paths)


def test_disable_keeps_the_measure_and_the_comments(tmp_path):
    f = tmp_path / "m.yaml"
    f.write_text(measures.DEFAULTS.read_text(encoding="utf-8"), encoding="utf-8")
    none = tmp_path / "none.yaml"
    measures.set_enabled("innovation", False, custom=none, defaults=f)
    assert "innovation" not in {m.id for m in load_measures(defaults=f, custom=none)}
    assert "innovation" in {m.id for m in load_measures(True, defaults=f, custom=none)}
    assert f.read_text(encoding="utf-8").startswith("# The AI measures.")
    measures.set_enabled("innovation", True, custom=none, defaults=f)
    assert f.read_text(encoding="utf-8") == measures.DEFAULTS.read_text(encoding="utf-8")


def test_defaults_are_the_15_measures_and_slugs_are_safe():
    ms = [m for m in load_measures(True) if m.prompt_file is None]
    assert len(ms) == 15 and all(isinstance(m, Measure) for m in ms)
    assert slugify("AI & Data: Risk!") == "ai_data_risk" and slugify("10x") == "m_10x"


def test_response_schema_lists_exactly_the_measures():
    item = response_schema(["a", "b"])["properties"]["measures"]["items"]
    assert item["properties"]["measure_id"]["enum"] == ["a", "b"]
    assert item["additionalProperties"] is False


def test_label_uses_fallback_when_facts_are_empty():
    co = SimpleNamespace(filings_cik=1)
    assert updates._label(FakeClient([2025]), co, "2025-12-31") == 2025
    assert pd.Timestamp("2025-12-31").year == 2025
