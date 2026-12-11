"""Tests for the qualification test of paid annotators (wikidata_discover/eval/qualification.py).

Two made-up universities. Alpha has three schools (Science, Business, Law) and four departments;
Beta has a College of Science with its own Department of Chemistry. No network, no bucket."""
import csv
import random

import pytest
from openpyxl import load_workbook

from wikidata_discover.eval import qualification as qt


def node(node_id, name, unit_type, parent="root", qid=None, alignment="new", level=2, ev=None,
         flags=None, label=None, dups=None, origin="llm"):
    n = {"node_id": node_id, "name": name, "unit_type": unit_type, "parent_ids": [parent], "qid": qid,
         "alignment": alignment, "level": level, "flags": flags or [], "origin": origin,
         "node_version": "v" + node_id, "wikidata_duplicates": dups or [],
         "evidence": [{"fact": "unit", "evidence_id": ev, "url": f"https://x.edu/{ev}", "outcome": "ok",
                       "name_on_page": "yes"}] if ev else []}
    if qid:
        n["alignment_candidates"] = [{"qid": qid, "label": label or name, "chosen": True}]
    return n


def alpha():
    return {"university_qid": "Q1", "university_label": "Alpha University", "run_id": "run-a", "nodes": [
        {"node_id": "root", "name": "Alpha University", "unit_type": "university", "parent_ids": []},
        node("n1", "School of Science", "school", level=1, qid="Q11", alignment="linked"),
        node("n2", "School of Business", "school", level=1, qid="Q12", alignment="linked"),
        node("n3", "School of Law", "school", level=1),
        node("d1", "Department of Chemistry", "department", "n1", "Q101", "orphan", ev="e1",
             label="Alpha University Department of Chemistry"),
        node("d2", "Department of Physics", "department", "n1", ev="e2"),
        node("d3", "Department of Biology", "department", "n1", "Q103", "linked", ev="e3", dups=["Q999"]),
        node("d4", "Department of Finance", "department", "n2", "Q104", "orphan", ev="e4"),
    ]}


def beta():
    return {"university_qid": "Q2", "university_label": "Beta University", "run_id": "run-b", "nodes": [
        {"node_id": "root", "name": "Beta University", "unit_type": "university", "parent_ids": []},
        node("m1", "College of Science", "school", level=1, qid="Q21", alignment="linked"),
        node("m2", "Beta University Department of Chemistry", "department", "m1", "Q201", "orphan", ev="e5"),
    ]}


SCIENCE = ("School of Science. Our departments: Department of Chemistry, Department of Physics, "
           "Department of Biology. Contact the School of Science office.")
PAGES = {"e1": {"text": SCIENCE, "outcome": "ok"}, "e2": {"text": SCIENCE, "outcome": "ok"},
         "e3": {"text": SCIENCE, "outcome": "ok"},
         "e4": {"text": "School of Business. Department of Finance. Apply now.", "outcome": "ok"},
         "e5": {"text": "College of Science: Beta University Department of Chemistry.", "outcome": "ok"}}
LABELS = {"Q1": ("Alpha University", "university in Nowhere"), "Q201": ("Beta University Department of Chemistry", ""),
          "Q101": ("Alpha University Department of Chemistry", ""), "Q103": ("Alpha University Department of Biology", ""),
          "Q104": ("Alpha University Department of Finance", "")}
SMALL = (("swap_parent", 1), ("other_university_item", 1), ("university_item", 1), ("hidden_item", 1), ("plain", 1))


def make(tmp_path, seed=7, exclude=frozenset(), pages=None, kinds=SMALL):
    docs = {"a.json": alpha(), "b.json": beta()}
    return qt.build(seed, tmp_path, pilot="pilot", files=None, load=lambda f: docs[f],
                    pilot_fn=lambda p: (["a.json", "b.json"], set(exclude)),
                    pages_fn=lambda ids: {i: (pages or PAGES)[i] for i in ids if i in (pages or PAGES)},
                    labels_fn=lambda qids, folder: LABELS, kinds=kinds, per_university=10)


def key_of(tmp_path):
    with open(tmp_path / "internal" / "answer_key.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fill(tmp_path, answers):
    """Write answers {item_id: {column: value}} into a copy of the test sheet; return its path."""
    wb = load_workbook(tmp_path / "test_sheet.xlsx")
    ws = wb["Sheet"]
    head = [c.value for c in ws[1]]
    for r in range(2, ws.max_row + 1):
        for col, v in answers.get(ws.cell(r, 1).value, {}).items():
            ws.cell(r, head.index(col) + 1, v)
    out = tmp_path / "returned.xlsx"
    wb.save(out)
    return out


def right_answers(key):
    out = {}
    for k in key:
        a = {qt.Q1: k["q1_expected"], qt.Q1_QUOTE: k["unit_name"], qt.MINUTES: 3}
        if k["q2_expected"]:
            a[qt.Q2] = k["q2_expected"]
        if k["q3_expected"]:
            a[qt.Q3] = k["q3_expected"]
            if k["accepted_qids"]:
                a[qt.Q3_LINK] = "https://www.wikidata.org/wiki/" + k["accepted_qids"].split()[0]
        out[k["item_id"]] = a
    return out


def lazy_answers(key):
    out = {}
    for k in key:
        a = {qt.Q1: "yes", qt.MINUTES: 0.5}
        if k["q2_expected"]:
            a[qt.Q2] = "yes"
        if k["q3_expected"]:
            a[qt.Q3] = "not found"
        out[k["item_id"]] = a
    return out


# ── names ───────────────────────────────────────────────────────────────

def test_core_name_drops_university_and_generic_words():
    assert qt.core_name("Beta University Department of Chemistry", "Beta University") == "chemistry"
    assert qt.core_name("Department of Art & Music") == "art and music"
    assert qt.core_name("College of Liberal Arts") == "liberal arts"


# ── candidates and the draw ─────────────────────────────────────────────

def test_clean_units_leave_out_pilot_rows_check_flags_joint_units_and_unsaved_pages():
    doc = alpha()
    doc["nodes"][5]["flags"] = ["check: a person must look"]            # d2
    doc["nodes"][6]["parent_ids"] = ["n1", "n2"]                        # d3, joint
    doc["nodes"][7]["evidence"][0]["outcome"] = "http_error"            # d4
    ids = [n["node_id"] for n in qt.clean_units(doc, {("Q1", "d1")})]
    assert ids == []
    assert [n["node_id"] for n in qt.clean_units(alpha(), {("Q1", "d1")})] == ["d2", "d3", "d4"]


def test_other_university_item_is_the_same_name_unit_of_another_university():
    c = qt.candidates([alpha(), beta()], set())
    twins = {x["node"]["node_id"]: x["shown_qid"] for x in c["other_university_item"]}
    assert twins == {"d1": "Q201", "m2": "Q101"}
    assert {x["shown_qid"] for x in c["university_item"] if x["doc"]["university_qid"] == "Q1"} == {"Q1"}


def test_swap_parent_never_shows_a_school_that_the_page_names():
    c = next(x for x in qt.candidates([alpha()], set())["swap_parent"] if x["node"]["node_id"] == "d1")
    rng = random.Random(1)
    assert qt.swap_target(c, SCIENCE, rng)["name"] in ("School of Business", "School of Law")
    assert qt.swap_target(c, SCIENCE + " Also see the School of Business.", rng)["name"] == "School of Law"
    assert qt.swap_target(c, SCIENCE + " School of Business and the Law school.", rng) is None
    assert qt.swap_target(c, "Department of Chemistry only.", rng) is None     # real parent not named


def test_shown_school_forms_catch_menu_mentions():
    forms = qt.shown_forms("Gallatin School of Individualized Study", "New York University")
    assert "gallatin" in forms and "individualized study" in forms
    forms = qt.shown_forms("MIT Stephen A. Schwarzman College of Computing", "Massachusetts Institute of Technology")
    assert "schwarzman" in forms and "computing" in forms
    # Strict on purpose: "New York" on a CUNY page rules York College out as the school shown.
    assert "york" in qt.shown_forms("York College", "City University of New York")
    page = "Undergraduate 4+1 Program Gallatin/GPH 4+1 Programs. School of Global Public Health departments."
    assert any(qt.name_in_text(f, page) for f in qt.shown_forms("Gallatin School of Individualized Study", ""))


def test_build_writes_one_row_of_each_kind_with_constructed_answers(tmp_path):
    meta = make(tmp_path)
    key = {k["kind"]: k for k in key_of(tmp_path)}
    assert set(key) == {"swap_parent", "other_university_item", "university_item", "hidden_item", "plain"}
    assert meta["constructed_answers"] == 4
    swap = key["swap_parent"]
    assert swap["q1_expected"] == "no" and swap["q1_basis"] == "constructed"
    assert swap["shown_parent"] != swap["real_parent"]
    assert key["university_item"]["shown_qid"] == key["university_item"]["university_qid"]
    assert key["university_item"]["q2_expected"] == "no" and key["university_item"]["q2_basis"] == "constructed"
    other = key["other_university_item"]
    assert other["shown_qid"] != other["real_qid"] and other["q2_expected"] == "no"
    hidden = key["hidden_item"]
    assert hidden["shown_qid"] == "" and hidden["q3_expected"] == "found" and hidden["q3_basis"] == "constructed"
    assert hidden["real_qid"] in hidden["accepted_qids"].split()
    assert key["plain"]["q1_basis"] == "to confirm"
    sheet = {r["Row"]: r for r in csv.DictReader(open(tmp_path / "test_sheet.csv", encoding="utf-8"))}
    assert sheet[hidden["item_id"]][qt.Q2] == "skip" and sheet[hidden["item_id"]]["Wikidata link"] == ""
    assert sheet[swap["item_id"]]["Part of"] == swap["shown_parent"]
    for k in key.values():
        assert (tmp_path / "internal" / "pages" / f"{k['evidence_id']}.txt").exists()


def test_build_excludes_the_pilot_rows(tmp_path):
    make(tmp_path, exclude={("Q1", "d1"), ("Q1", "d2")}, kinds=(("plain", 3),))
    assert {k["node_id"] for k in key_of(tmp_path)} == {"d3", "d4", "m2"}


def test_build_stops_when_a_kind_cannot_be_filled(tmp_path):
    with pytest.raises(SystemExit, match="swap_parent"):
        make(tmp_path, kinds=(("swap_parent", 9),))
    assert not (tmp_path / "test_sheet.xlsx").exists()


def test_same_seed_gives_the_same_test(tmp_path):
    make(tmp_path / "a", seed=11)
    make(tmp_path / "b", seed=11)
    for f in ("test_sheet.csv", "internal/answer_key.csv"):
        assert (tmp_path / "a" / f).read_text() == (tmp_path / "b" / f).read_text()


def test_xlsx_has_dropdowns_and_reads_back(tmp_path):
    make(tmp_path)
    wb = load_workbook(tmp_path / "test_sheet.xlsx")
    assert wb.sheetnames == ["Instructions", "Sheet"]
    formulas = {dv.formula1 for dv in wb["Sheet"].data_validations.dataValidation}
    assert '"yes,no,unclear"' in formulas and '"found,not found,unclear"' in formulas
    rows = qt.read_sheet(tmp_path / "test_sheet.xlsx")
    csv_rows = qt.read_sheet(tmp_path / "test_sheet.csv")
    assert [r["Row"] for r in rows] == [r["Row"] for r in csv_rows] and len(rows) == 5


# ── scoring ─────────────────────────────────────────────────────────────

def test_lazy_sheet_fails_and_is_flagged(tmp_path):
    make(tmp_path)
    s = qt.score(tmp_path, [fill(tmp_path, lazy_answers(key_of(tmp_path)))], tmp_path / "scores")[0]
    assert s["passed"] == "no" and s["constructed_right"] == 0 and s["constructed_total"] == 4
    assert "every answer is the easy answer" in s["flags"]
    assert "have no quote" in s["flags"] and "under 1 minute" in s["flags"]


def test_careful_sheet_passes_with_no_flags(tmp_path):
    make(tmp_path)
    s = qt.score(tmp_path, [fill(tmp_path, right_answers(key_of(tmp_path)))], tmp_path / "scores")[0]
    assert s["passed"] == "yes" and s["constructed_right"] == 4 and s["needed_to_pass"] == 4
    assert s["flags"] == ""
    assert (tmp_path / "scores" / "summary.csv").exists() and (tmp_path / "scores" / "returned_answers.csv").exists()


def test_found_needs_a_link_to_an_accepted_item():
    key = [{"item_id": "T01", "kind": "hidden_item", "evidence_id": "e3", "q1_expected": "yes", "q1_basis": "to confirm",
            "q2_expected": "", "q2_basis": "", "q3_expected": "found", "q3_basis": "constructed",
            "accepted_qids": "Q103 Q999"}]

    def one(link):
        sheet = [{"Row": "T01", qt.Q1: "yes", qt.Q1_QUOTE: "Department of Biology", qt.Q3: "found",
                  qt.Q3_LINK: link, qt.MINUTES: "4"}]
        return qt.score_sheet(sheet, key, {"e3": SCIENCE})

    assert one("https://www.wikidata.org/wiki/Q999")[1]["constructed_right"] == 1     # a listed duplicate
    assert one("https://www.wikidata.org/wiki/Q5")[1]["constructed_right"] == 0
    answers, summary = one("")
    assert summary["constructed_right"] == 0 and "have no Wikidata link" in summary["flags"]


def test_quote_not_on_the_saved_page_is_flagged():
    key = [{"item_id": "T01", "kind": "swap_parent", "evidence_id": "e1", "q1_expected": "no", "q1_basis": "constructed",
            "q2_expected": "", "q2_basis": "", "q3_expected": "not found", "q3_basis": "to confirm", "accepted_qids": ""}]
    on = [{"Row": "T01", qt.Q1: "no", qt.Q1_QUOTE: "Our departments: Department of Chemistry", qt.Q3: "not found", qt.MINUTES: 3}]
    off = [{**on[0], qt.Q1_QUOTE: "Chemistry belongs to the School of Business"}]
    assert qt.score_sheet(on, key, {"e1": SCIENCE})[1]["flags"] == ""
    assert "1 quotes are not on the saved page" in qt.score_sheet(off, key, {"e1": SCIENCE})[1]["flags"]


def test_only_confirmed_answers_count_next_to_the_constructed_ones():
    key = [{"item_id": "T01", "kind": "plain", "evidence_id": "e2", "q1_expected": "yes", "q1_basis": "confirmed",
            "q2_expected": "", "q2_basis": "", "q3_expected": "not found", "q3_basis": "to confirm", "accepted_qids": ""}]
    sheet = [{"Row": "T01", qt.Q1: "yes", qt.Q1_QUOTE: "Department of Physics", qt.Q3: "found", qt.MINUTES: 2}]
    answers, summary = qt.score_sheet(sheet, key, {"e2": SCIENCE})
    assert summary["confirmed_right"] == 1 and summary["confirmed_total"] == 1
    assert summary["constructed_total"] == 0 and summary["passed"] == "no"
    assert {a["question"]: a["counts"] for a in answers} == {"Question 1": "yes", "Question 3": "no"}
