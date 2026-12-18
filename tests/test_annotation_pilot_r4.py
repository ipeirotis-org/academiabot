"""Pilot 3 revision r4: the 100 real rows of r2 unchanged, plus 18 planted rows."""
import random
from collections import Counter

import pytest

from wikidata_discover import annotation_pilot_r4 as R


def node(nid, name, utype, level, parents=(), qid=None, alignment="new"):
    return {"node_id": nid, "name": name, "unit_type": utype, "level": level, "parent_ids": list(parents),
            "qid": qid, "alignment": alignment}


def doc(uq, nodes, label=""):
    return {"university_qid": uq, "university_label": label or uq, "nodes": nodes}


def free_row(uq, nid, name, stratum="confident", qid=""):
    return {"university_qid": uq, "node_id": nid, "unit_name": name, "stratum": stratum, "pipeline_qid": qid,
            "evidence_id": f"e-{uq}-{nid}"}


def test_core_drops_department_of_and_case():
    assert R.core("Department of Economics") == R.core("economics") == "economics"
    assert R.core("Dept. of Art & Design") == "art and design"


def test_q1_shows_only_a_sibling_school_that_cannot_hold_the_unit():
    d = doc("Q1", [node("n0", "U", "university", 0), node("n1", "School of Arts", "school", 1, ["n0"]),
                   node("n2", "School of Law", "school", 1, ["n0"]), node("n3", "Arts School", "school", 1, ["n0"]),
                   node("n4", "School of Medicine", "school", 1, ["n0"]),
                   node("n7", "School of Law Official Bookstore", "school", 1, ["n0"]),
                   node("n5", "Department of History", "department", 2, ["n1"]),
                   node("n6", "History", "department", 2, ["n4"])])
    c = R.q1_candidates([d], [free_row("Q1", "n5", "Department of History")])
    # "Arts School" is too close to "School of Arts"; Medicine has its own History
    assert c[0]["true_parent"] == "School of Arts" and c[0]["siblings"] == ["School of Law"]
    assert R.q1_candidates([d], [free_row("Q1", "n5", "Department of History", stratum="uncertain")]) == []


def test_q2_shows_a_plain_labelled_item_of_another_university():
    a = doc("Q1", [node("n1", "Physics", "department", 2)], "Alpha University")
    items = [{"item": "http://www.wikidata.org/entity/Q10", "label": "Alpha University Department of Physics",
              "desc": "x", "parent": "p", "parentLabel": "Beta University"},
             {"item": "http://www.wikidata.org/entity/Q11", "label": "Department of Physics",
              "desc": "academic department of Alpha University", "parent": "p", "parentLabel": "Alpha University"},
             {"item": "http://www.wikidata.org/entity/Q12", "label": "Department of Physics",
              "desc": "", "parent": "p", "parentLabel": "Gamma University"},
             {"item": "http://www.wikidata.org/entity/Q13", "label": "Department of Physics",
              "desc": "academic department of Delta University", "parent": "p", "parentLabel": "Delta University"}]
    c = R.q2_candidates([a], [free_row("Q1", "n1", "Physics")], items)
    # Q10 names a university in its label, Q11 is the unit's own university, Q12 has no description
    assert [x["shown_qid"] for x in c] == ["Q13"] and "Delta University" in c[0]["plant_source"]
    assert R.q2_candidates([a], [free_row("Q1", "n1", "Physics", stratum="uncertain")], items) == []
    school = doc("Q1", [node("n1", "School of Physics", "school", 1)], "Alpha University")
    assert R.q2_candidates([school], [free_row("Q1", "n1", "School of Physics")], items) == []


def test_plain_labels_and_university_words():
    assert R.plain_label("curriculum and instruction") == "Department of Curriculum and Instruction"
    assert R.names_a_university("University of Michigan Department of Statistics")
    assert R.names_a_university("MIT Anthropology") and not R.names_a_university("Department of Statistics")


def test_q3_caltech_takes_only_new_level_1_divisions():
    d = doc(R.CALTECH, [node("n1", "Division of Biology", "school", 1), node("n2", "Division of X", "school", 1, qid="Q5", alignment="linked"),
                        node("n3", "Biology", "department", 2, ["n1"])])
    free = [free_row(R.CALTECH, n, "x") for n in ("n1", "n2", "n3")]
    assert [r["node_id"] for r in R.q3_caltech([d], free)] == ["n1"]


def test_caltech_hit_needs_the_field_and_caltech():
    hits = [{"qid": "Q1", "label": "John R. Beckett", "description": "geologist"},
            {"qid": "Q2", "label": "Caltech Division of Biology", "description": ""}]
    assert R.caltech_hit("Division of Geological and Planetary Sciences", hits) == []
    assert [h["qid"] for h in R.caltech_hit("Division of Biology", hits)] == ["Q2"]


def test_q3_a1_keeps_clear_labels_and_the_12_universities_first():
    rows = [{"item_id": "A1-001", "unit_name": "X", "university": "U", "university_qid": "Q9", "my_qid": "Q5",
             "second_qid": "", "notes": "", "website_or_source_url": "https://x.edu", "unit_type": "College"},
            {"item_id": "A1-002", "unit_name": "Y", "university": "V", "university_qid": "Q1", "my_qid": "Q6",
             "second_qid": "", "notes": "", "website_or_source_url": "https://y.edu", "unit_type": "School"},
            {"item_id": "A1-003", "unit_name": "Z", "university": "V", "university_qid": "Q1", "my_qid": "none",
             "second_qid": "", "notes": "", "website_or_source_url": "https://z.edu"},
            {"item_id": "A1-004", "unit_name": "W", "university": "V", "university_qid": "Q1", "my_qid": "Q7",
             "second_qid": "", "notes": "unsure", "website_or_source_url": "https://w.edu"}]
    rows.append({**rows[0], "item_id": "A1-005", "unit_type": "Division"})
    got = R.q3_a1(rows, {"Q1"})
    assert [(r["node_id"], r["expected_qid"]) for r in got] == [("A1-002", "Q6"), ("A1-001", "Q5")]


def test_take_spreads_rows_over_universities_and_respects_the_caps():
    cands = [{"university_qid": u, "node_id": f"n{i}"} for u in ("Q1", "Q2", "Q3") for i in range(5)]
    totals = Counter({"Q3": R.MAX_PER_UNIVERSITY})
    got = R.take(cands, 6, random.Random(1), lambda r: r, set(), totals=totals)
    c = Counter(r["university_qid"] for r in got)
    assert c == {"Q1": 2, "Q2": 2}          # 2 per kind, Q3 already full
    assert R.take(cands, 3, random.Random(1), lambda r: None, set()) == []
    again = R.take(cands, 4, random.Random(1), lambda r: r, set())
    assert again == R.take(cands, 4, random.Random(1), lambda r: r, set())


def test_planted_rows_have_one_graded_question_and_are_never_pipeline_errors():
    base = {"university_qid": "Q1", "node_id": "n1", "unit_name": "X", "pipeline_qid": ""}
    q1 = R.planted_row({**base, "kind": "q1_sibling_parent", "shown_parent": "School B", "true_parent": "School A"})
    assert (q1["proposed_parent"], q1["graded_question"], q1["expected_answer"]) == ("School B", "1", "no")
    q2 = R.planted_row({**base, "kind": "q2_other_university_item", "shown_qid": "Q9"})
    assert (q2["shown_qid"], q2["graded_question"], q2["expected_answer"], q2["questions"]) == ("Q9", "2", "no", "1 and 2")
    q3 = R.planted_row({**base, "kind": "q3_verified_no_item"})
    assert (q3["shown_qid"], q3["expected_answer"]) == ("", "not found")
    q4 = R.planted_row({**base, "kind": "q3_known_item_shown_new", "expected_qid": "Q7"})
    assert (q4["shown_qid"], q4["expected_answer"], q4["expected_qid"]) == ("", "found", "Q7")
    for r in (q1, q2, q3, q4):
        assert r["planted"] == "yes" and r["counts_as_pipeline_error"].startswith("never")


def sheets(n_real=4, n_planted=2):
    real_sheet = [{"Row": f"P{i:03d}", "Unit": f"u{i}", "Notes": ""} for i in range(1, n_real + 1)]
    real_internal = [{"item_id": f"P{i:03d}", "university_qid": "Q1", "node_id": f"n{i}", "planted_kind": ""} for i in range(1, n_real + 1)]
    p_sheet = [{"Row": f"X{i:03d}", "Unit": f"p{i}", "Notes": ""} for i in range(n_planted)]
    p_internal = [{"item_id": f"X{i:03d}", "university_qid": "Q2", "node_id": f"m{i}", "planted": "yes",
                   "planted_kind": "q1_sibling_parent"} for i in range(n_planted)]
    return real_sheet, real_internal, p_sheet, p_internal


def test_assemble_renumbers_shuffles_and_keeps_every_real_cell():
    rs, ri, ps, pi = sheets()
    sheet, internal = R.assemble(rs, ri, ps, pi, 7)
    assert [s["Row"] for s in sheet] == [f"R{i:03d}" for i in range(1, 7)]
    assert [s["Row"] for s in sheet] == [k["item_id"] for k in internal]
    real = {k["r2_item_id"]: s for s, k in zip(sheet, internal) if k["planted"] == "no"}
    assert {k: v["Unit"] for k, v in real.items()} == {r["Row"]: r["Unit"] for r in rs}
    assert R.assemble(rs, ri, ps, pi, 7) == (sheet, internal)
    assert [s["Unit"] for s in sheet] != [s["Unit"] for s in R.assemble(rs, ri, ps, pi, 8)[0]]


def test_check_finds_a_changed_real_row_and_wrong_counts():
    rs, ri, ps, pi = sheets()
    sheet, internal = R.assemble(rs, ri, ps, pi, 7)
    problems = R.check(sheet, internal, rs)
    assert any("rows, expected" in p for p in problems)      # 6 rows, not 4 + 18
    i = next(i for i, k in enumerate(internal) if k["planted"] == "no")
    sheet[i] = {**sheet[i], "Unit": "changed"}
    assert any("changed" in p for p in R.check(sheet, internal, rs))


def test_upload_never_overwrites(tmp_path):
    class Blob:
        def __init__(s, b, n): s.b, s.n = b, n
        def exists(s): return s.n in s.b.objects
        def upload_from_filename(s, path, content_type=None, if_generation_match=None):
            assert if_generation_match == 0
            s.b.objects[s.n] = 1

    class Bucket:
        name = "academiabot"
        def __init__(s): s.objects = {}
        def blob(s, n): return Blob(s, n)

    for name, _ in R.UPLOADS:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    b = Bucket()
    assert len(R.upload(tmp_path, b)) == len(R.UPLOADS)
    with pytest.raises(SystemExit, match="Nothing was uploaded"):
        R.upload(tmp_path, b)


def test_the_cli_needs_the_12_files_and_the_a1_labels(tmp_path):
    with pytest.raises(SystemExit, match="12 final files"):
        R.main(["f1.json", "--r2", str(tmp_path), "--a1-labels", "x.csv", "--seed", "1"])
