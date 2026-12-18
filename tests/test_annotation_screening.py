"""Pilot 3 screening test: 10 rows, 5 gold, pass with 4 of 5."""
import pytest

from wikidata_discover import annotation_screening as S


def key_row(i, gold, q, expected, qid="", confirmed="anya"):
    return {"item_id": f"S{i:02d}", "gold": gold, "graded_question": q, "expected_answer": expected,
            "expected_qid": qid, "confirmed_by": confirmed}


KEY = [key_row(1, "q1_yes", "1", "yes"), key_row(2, "q1_no", "1", "no"), key_row(3, "q2_yes", "2", "yes"),
       key_row(4, "q2_no", "2", "no"), key_row(5, "q3_found", "3", "found", "Q45"),
       {"item_id": "S06", "gold": "", "graded_question": "", "expected_answer": "", "expected_qid": "", "confirmed_by": ""}]


def ans(session, row, at="2026-12-19T10:00:00Z", **kw):
    return {"task": "screening", "session": session, "worker": "p-" + session, "source": "prolific",
            "row": row, "answered_at": at, **kw}


def test_parent_in_excerpt_and_same_name_label():
    text = "Our College of Pharmacy has the Pharmaceutical Sciences Department and more."
    assert S.parent_in_excerpt(text, "Pharmaceutical Sciences Department", "College of Pharmacy")
    assert not S.parent_in_excerpt(text, "Pharmaceutical Sciences Department", "School of Law")
    assert S.same_name_label("University of Chicago Law School", "Law School", "University of Chicago")
    assert not S.same_name_label("University of Chicago", "Law School", "University of Chicago")


def test_four_of_five_passes_and_three_fails():
    good = [ans("a", "S01", q1="Yes"), ans("a", "S02", q1="no"), ans("a", "S03", q2="yes"), ans("a", "S04", q2="no"),
            ans("a", "S05", q3="found", q3_link="https://www.wikidata.org/wiki/Q999")]      # wrong QID
    bad = [ans("b", "S01", q1="unclear"), ans("b", "S02", q1="yes"), ans("b", "S03", q2="yes"), ans("b", "S04", q2="no"),
           ans("b", "S05", q3="found", q3_link="https://www.wikidata.org/wiki/Q45")]
    out = {r["session"]: r for r in S.score(KEY, good + bad)}
    assert (out["a"]["gold_right"], out["a"]["passed"], out["a"]["complete"]) == (4, "yes", "yes")
    assert (out["b"]["gold_right"], out["b"]["passed"]) == (3, "no")


def test_the_latest_answer_counts_and_main_task_answers_are_ignored():
    rows = [ans("a", "S01", at="1", q1="no"), ans("a", "S01", at="2", q1="yes"),
            {**ans("a", "S02", q1="no"), "task": "main"}]
    out = S.score(KEY, rows)[0]
    assert (out["gold_right"], out["gold_answered"], out["complete"]) == (1, 1, "no")


def test_score_refuses_unconfirmed_gold_rows():
    key = [dict(k) for k in KEY]
    key[2]["confirmed_by"] = " "
    with pytest.raises(SystemExit, match="S03"):
        S.score(key, [])


def test_check_and_assemble():
    rows = [{"gold": g, "university_qid": "Q1", "node_id": f"g{i}"} for i, g in enumerate(S.GOLD)]
    rows += [{"gold": "", "university_qid": "Q2", "node_id": f"o{i}"} for i in range(S.OTHER_ROWS)]
    out = S.assemble(rows, 1)
    assert [r["item_id"] for r in out] == [f"S{i:02d}" for i in range(1, 11)]
    assert out == S.assemble(rows, 1) and S.check(out, set()) == []
    assert any("also a row of r4" in p for p in S.check(out, {("Q1", "g0")}))
    assert any("q1_yes" in p for p in S.check(out[1:], set()) + S.check([r for r in out if r["gold"] != "q1_yes"], set()))


def test_gold_rows_show_the_right_parent_and_item():
    base = {"university_qid": "Q1", "node_id": "n1", "unit_name": "X", "pipeline_qid": "Q7", "true_parent": "A",
            "shown_parent": "B", "item_label": "U X", "expected_qid": "Q9"}
    assert S.gold_row(base, "q1_yes")["proposed_parent"] == "A"
    assert S.gold_row(base, "q1_no")["proposed_parent"] == "B"
    assert S.gold_row(base, "q2_yes")["shown_qid"] == "Q7"
    g = S.gold_row(base, "q3_found")
    assert (g["shown_qid"], g["expected_answer"], g["expected_qid"]) == ("", "found", "Q9")
