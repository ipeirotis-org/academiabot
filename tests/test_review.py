"""Week 7 (Shuo): the review sheet and the reviews table. The three "You check it by" steps
of TASKS.md are test_check1_*, test_check2_*, and test_check3_*."""

import copy
import json
from pathlib import Path

import pytest

from wikidata_discover import review as R
from wikidata_discover import run_log
from wikidata_discover.eval import confidence as conf

FIXTURE = Path(__file__).parent / "fixtures" / "hierarchy_nyu_sample.json"


def hierarchy():
    return conf.load_hierarchy(FIXTURE)


def sheet(tmp_path, review_pass="blind", checks=(), name="sheet.xlsx", h=None, **kw):
    rows, columns, fill = R.build_rows(h or hierarchy(), review_pass, checks, **kw)
    return R.write_sheet(tmp_path / name, rows, columns, fill, "test"), rows, columns


def fill_xlsx(path, answers):
    """Fill rows of a saved xlsx by node_id, as a reviewer would in Excel, and save it."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    ws = wb["review"]
    header = [c.value for c in ws[1]]
    for row in ws.iter_rows(min_row=2):
        nid = row[header.index("node_id")].value
        for col, value in answers.get(nid, {}).items():
            row[header.index(col)].value = value
    wb.save(path)


def accept_cells(row):
    return {"verdict": "accept", **{f"url_checked_{k}": "yes" for k in (1, 2) if row.get(f"page_{k}_url")}}


def load(path, reviewer, store, pass_problems=False):
    rows = R.read_sheet(path)
    existing = R.read_reviews(local=store)
    new, problems, skipped = R.plan_load(rows, reviewer, existing)
    if not pass_problems:
        assert problems == []
    for r in new:
        r["review_id"] = run_log.new_id()
        r["reviewed_at"] = run_log.now_iso()
    R.append_local(new, store)
    return new, problems, skipped


# ─────────────────────────  THE SHEET  ─────────────────────────

def test_blind_sheet_has_every_exported_value_and_no_checks(tmp_path):
    _, rows, columns = sheet(tmp_path)
    for c in ("name", "aliases", "unit_type", "qid", "alignment_candidates", "country", "country_source",
              "description", "website", "source_url", "parent_1", "parent_1_qid", "parent_1_rank",
              "parent_1_qualifiers", "parent_1_source", "parent_2", "page_1_url", "verdict", "url_checked_1",
              "fix_name", "fix_qid", "fix_parent_1", "fix_parent_1_source", "fix_country_source", "notes",
              "node_version", "shown_hash", "run_id"):
        assert c in columns, c
    assert not [c for c in columns if c.startswith("check_") or c == "confidence"]
    assert len(rows) == 9 and {r["pass"] for r in rows} == {"blind"}


def test_blind_order_is_fixed_by_the_seed():
    """The same seed gives the same order, and the first N rows are the same for any N."""
    a = [r["node_id"] for r in R.build_rows(hierarchy(), "blind")[0]]
    b = [r["node_id"] for r in R.build_rows(hierarchy(), "blind")[0]]
    c = [r["node_id"] for r in R.build_rows(hierarchy(), "blind", limit=4)[0]]
    d = [r["node_id"] for r in R.build_rows(hierarchy(), "blind", seed=1)[0]]
    assert a == b and c == a[:4] and d != a
    assert a != sorted(a)


def test_shown_sheet_puts_doubtful_rows_first():
    h = hierarchy()
    good = {"url": "https://cas.nyu.edu/ewp", "outcome": "ok", "status": 200, "final_url": "", "detail": "",
            "title": "", "name_check": "done", "text": "Expository Writing Program, College of Arts and Science",
            "evidence_id": "e"}
    checks = []
    for n in conf.reviewable_nodes(h):
        p = good if n["node_id"] == "n00224" else None
        checks += conf.node_checks(n, p, ["nyu.edu"], lambda u, *a: {"verdict": "supported", "quote": u,
                                                                     "llm_call_ids": []})
    rows = R.build_rows(h, "shown", checks)[0]
    levels = [r["confidence"] for r in rows]
    assert levels == sorted(levels, key=conf.LEVELS.index)
    assert rows[-1]["node_id"] == "n00224" and rows[-1]["confidence"] == "high"
    assert all(r["check_page_status"] for r in rows)


def test_parent_link_source_is_the_unit_page():
    rows = R.build_rows(hierarchy(), "blind")[0]
    shanghai = next(r for r in rows if r["node_id"] == "n00022")
    assert shanghai["parent_1_source"] == shanghai["page_1_url"] == shanghai["parent_2_source"]
    assert shanghai["parent_2_qid"] == "Q2034790"


# ─────────────────────────  CHECK 1: REJECT, FIX, SAVE, REOPEN  ─────────────────────────

def test_check1_verdicts_and_corrections_survive_save_and_reopen(tmp_path):
    path, rows, _ = sheet(tmp_path)
    ids = [r["node_id"] for r in rows]
    by_id = {r["node_id"]: r for r in rows}
    rejects, fix_name, fix_parent = ids[:3], ids[3], ids[4]
    answers = {nid: {"verdict": "reject", "notes": f"not a real unit {i}"} for i, nid in enumerate(rejects)}
    answers[fix_name] = {**{k: "yes" for k in ("url_checked_1",) if by_id[fix_name]["page_1_url"]},
                         "verdict": "fix", "fix_name": "Corrected Name", "url_checked_2":
                         "no" if by_id[fix_name]["page_2_url"] else None}
    answers[fix_parent] = {"verdict": "fix", "fix_parent_1": "College of Arts and Science",
                           "fix_parent_1_qid": "Q5146469", "fix_parent_1_source": "https://cas.nyu.edu/about",
                           "fix_qid": "Q123", "url_checked_1": "no" if by_id[fix_parent]["page_1_url"] else None,
                           "url_checked_2": "yes" if by_id[fix_parent]["page_2_url"] else None}
    fill_xlsx(path, answers)
    reopened = {r["node_id"]: r for r in R.read_sheet(path)}          # save and reopen
    for nid, cells in answers.items():
        for col, value in cells.items():
            assert reopened[nid][col] == (value or ""), (nid, col)
    store = tmp_path / "reviews.jsonl"
    new, _, _ = load(path, "shuo", store)
    assert len(new) == 5
    saved = {r["node_id"]: r for r in R.read_reviews(local=store)}
    assert sorted(saved) == sorted(answers)
    assert [saved[n]["verdict"] for n in rejects] == ["reject"] * 3
    assert saved[fix_name]["corrections"] == {"name": "Corrected Name"}
    assert saved[fix_parent]["corrections"] == {"parent_1": "College of Arts and Science", "parent_1_qid": "Q5146469",
                                                "parent_1_source": "https://cas.nyu.edu/about", "qid": "Q123"}
    assert saved[rejects[0]]["notes"] == "not a real unit 0"
    for n, r in saved.items():
        assert r["node_version"] == by_id[n]["node_version"] and r["pass"] == "blind"
        assert r["run_id"] == "discover-20261118T192056Z-01d646" and r["reviewer"] == "shuo"
    exported = R.export_rows(R.read_reviews(local=store))
    assert len(exported) == 5 and json.loads(next(e for e in exported if e["node_id"] == fix_name)["corrections"]) \
        == {"name": "Corrected Name"}


# ─────────────────────────  CHECK 2: A SECOND REVIEWER  ─────────────────────────

def test_check2_second_reviewer_is_a_new_row(tmp_path):
    path, rows, _ = sheet(tmp_path)
    first = rows[0]
    fill_xlsx(path, {first["node_id"]: accept_cells(first)})
    store = tmp_path / "reviews.jsonl"
    load(path, "shuo", store)
    load(path, "panos", store)
    saved = [r for r in R.read_reviews(local=store) if r["node_id"] == first["node_id"]]
    assert sorted(r["reviewer"] for r in saved) == ["panos", "shuo"]
    assert len({r["review_id"] for r in saved}) == 2
    status = {s["node_id"]: s for s in R.status_rows(hierarchy(), R.read_reviews(local=store))}
    assert status[first["node_id"]]["blind"] == "panos: accept; shuo: accept"


def test_loading_the_same_sheet_twice_adds_nothing(tmp_path):
    path, rows, _ = sheet(tmp_path)
    fill_xlsx(path, {rows[0]["node_id"]: accept_cells(rows[0])})
    store = tmp_path / "reviews.jsonl"
    assert len(load(path, "shuo", store)[0]) == 1
    new, _, skipped = load(path, "shuo", store)
    assert new == [] and skipped == 1
    assert len(R.read_reviews(local=store)) == 1


def test_a_changed_mind_is_a_new_row_and_the_old_one_stays(tmp_path):
    path, rows, _ = sheet(tmp_path)
    nid = rows[0]["node_id"]
    fill_xlsx(path, {nid: accept_cells(rows[0])})
    store = tmp_path / "reviews.jsonl"
    load(path, "shuo", store)
    fill_xlsx(path, {nid: {"verdict": "reject", "notes": "second look"}})
    load(path, "shuo", store)
    saved = R.read_reviews(local=store)
    assert [r["verdict"] for r in saved] == ["accept", "reject"]


# ─────────────────────────  CHECK 3: A LATER RUN CHANGES THE SOURCE URL  ─────────────────────────

def test_check3_changed_source_url_makes_the_unit_unreviewed(tmp_path):
    path, rows, _ = sheet(tmp_path)
    fill_xlsx(path, {r["node_id"]: accept_cells(r) for r in rows[:3]})
    store = tmp_path / "reviews.jsonl"
    load(path, "shuo", store)
    reviews = R.read_reviews(local=store)
    before = {s["node_id"]: s["status"] for s in R.status_rows(hierarchy(), reviews)}
    target = rows[0]["node_id"]
    assert before[target] == "reviewed"

    later = copy.deepcopy(hierarchy())                       # a later run: one new source URL
    later["run_id"] = "discover-later"
    n = next(x for x in later["nodes"] if x["node_id"] == target)
    n["source_url"] = "https://www.nyu.edu/a-new-page"
    n["run_id"] = "discover-later"
    after = {s["node_id"]: s for s in R.status_rows(later, reviews)}
    assert after[target]["status"] == "unreviewed" and after[target]["older_versions"] == 1
    assert [k for k, s in after.items() if s["status"] == "reviewed"] == [r["node_id"] for r in rows[1:3]]
    assert R.current_reviews(n, reviews) == []

    keep = [k for k, s in after.items() if s["status"] == "unreviewed"]
    again = R.build_rows(later, "blind", node_ids=keep)[0]
    assert target in [r["node_id"] for r in again]
    assert next(r for r in again if r["node_id"] == target)["node_version"] != rows[0]["node_version"]


def test_a_hand_edit_without_a_new_version_does_not_keep_the_verdict(tmp_path):
    """The version is computed from the fields, so a stale stored node_version cannot keep an
    old verdict valid."""
    path, rows, _ = sheet(tmp_path)
    fill_xlsx(path, {rows[0]["node_id"]: accept_cells(rows[0])})
    store = tmp_path / "reviews.jsonl"
    load(path, "shuo", store)
    later = copy.deepcopy(hierarchy())
    n = next(x for x in later["nodes"] if x["node_id"] == rows[0]["node_id"])
    n["name"] = n["name"] + " (renamed)"                      # node_version left as it was
    status = {s["node_id"]: s["status"] for s in R.status_rows(later, R.read_reviews(local=store))}
    assert status[rows[0]["node_id"]] == "unreviewed"


# ─────────────────────────  RULES FOR A VERDICT  ─────────────────────────

def problems_for(tmp_path, cells_for):
    path, rows, _ = sheet(tmp_path)
    row = next(r for r in rows if r["page_1_url"] and r["page_2_url"])
    fill_xlsx(path, {row["node_id"]: cells_for(row)})
    return R.plan_load(R.read_sheet(path), "shuo", [])


def test_accept_needs_yes_for_every_page(tmp_path):
    new, problems, _ = problems_for(tmp_path, lambda r: {"verdict": "accept", "url_checked_1": "yes"})
    assert new == [] and "url_checked yes for every page (page 2)" in problems[0]


def test_accept_with_a_fix_value_is_refused(tmp_path):
    new, problems, _ = problems_for(tmp_path, lambda r: {**accept_cells(r), "fix_name": "Other"})
    assert new == [] and "use fix instead" in problems[0]


def test_fix_needs_yes_or_no_per_page_and_a_url_for_a_parent_link(tmp_path):
    _, problems, _ = problems_for(tmp_path, lambda r: {"verdict": "fix", "fix_parent_1": "X", "url_checked_1": "no"})
    assert any("page 2" in p for p in problems)
    assert any("fix_parent_1_source" in p for p in problems)


def test_fix_country_needs_its_source_and_urls_must_be_urls(tmp_path):
    _, problems, _ = problems_for(tmp_path, lambda r: {"verdict": "fix", "fix_country": "China",
                                                       "fix_source_url": "nyu.edu/page",
                                                       "url_checked_1": "no", "url_checked_2": "no"})
    assert any("fix_country_source" in p for p in problems)
    assert any("fix_source_url must be a URL" in p for p in problems)


def test_fix_with_a_dead_page_marked_no_is_saved(tmp_path):
    new, problems, _ = problems_for(tmp_path, lambda r: {"verdict": "fix", "fix_source_url": "https://www.nyu.edu/x",
                                                         "url_checked_1": "no", "url_checked_2": "yes"})
    assert problems == [] and new[0]["url_checked"][0]["checked"] == "no"
    assert new[0]["corrections"] == {"source_url": "https://www.nyu.edu/x"}


def test_a_changed_shown_value_is_refused(tmp_path):
    new, problems, _ = problems_for(tmp_path, lambda r: {**accept_cells(r), "name": "Edited in place"})
    assert new == [] and "shown value was changed" in problems[0]


def test_bad_verdict_word_is_refused(tmp_path):
    new, problems, _ = problems_for(tmp_path, lambda r: {"verdict": "maybe"})
    assert new == [] and "accept, reject, or fix" in problems[0]


def test_empty_rows_are_not_verdicts(tmp_path):
    path, _, _ = sheet(tmp_path)
    assert R.plan_load(R.read_sheet(path), "shuo", []) == ([], [], 0)


def test_reviewer_name_is_required(tmp_path):
    path, _, _ = sheet(tmp_path)
    assert R.plan_load(R.read_sheet(path), " ", [])[1] == ["give the reviewer's name (--reviewer)"]


# ─────────────────────────  THE TWO PASSES  ─────────────────────────

def shown_checks(h):
    return [c for n in conf.reviewable_nodes(h) for c in conf.node_checks(n, None, ["nyu.edu"], None)]


def test_second_pass_needs_a_first_pass_verdict(tmp_path):
    h = hierarchy()
    path, rows, _ = sheet(tmp_path, "shown", shown_checks(h), name="shown.xlsx")
    fill_xlsx(path, {rows[0]["node_id"]: {"verdict": "reject"}})
    new, problems, _ = R.plan_load(R.read_sheet(path), "shuo", [])
    assert new == [] and "needs a first-pass verdict" in problems[0]


def test_first_pass_after_seeing_the_checks_is_refused(tmp_path):
    h = hierarchy()
    blind, brows, _ = sheet(tmp_path, name="blind.xlsx")
    nid = brows[0]["node_id"]
    fill_xlsx(blind, {nid: {"verdict": "reject"}})
    store = tmp_path / "reviews.jsonl"
    load(blind, "shuo", store)
    shown, _, _ = sheet(tmp_path, "shown", shown_checks(h), name="shown.xlsx")
    fill_xlsx(shown, {nid: {"verdict": "reject", "notes": "after the checks"}})
    new, _, _ = load(shown, "shuo", store)
    assert new[0]["pass"] == "shown"
    fill_xlsx(blind, {nid: {"verdict": "reject", "notes": "again"}})
    new, problems, _ = load(blind, "shuo", store, pass_problems=True)
    assert new == [] and "not blind" in problems[0]
    # Panos has not seen the checks, so his first pass is still blind.
    assert len(load(blind, "panos", store)[0]) == 1


def test_shown_hash_covers_the_checks():
    h = hierarchy()
    blind = {r["node_id"]: r for r in R.build_rows(h, "blind")[0]}
    shown = {r["node_id"]: r for r in R.build_rows(h, "shown", shown_checks(h))[0]}
    for nid in blind:
        assert blind[nid]["shown_hash"] != shown[nid]["shown_hash"]
        assert blind[nid]["node_version"] == shown[nid]["node_version"]


# ─────────────────────────  FILES AND THE TABLE  ─────────────────────────

def test_csv_saved_by_excel_on_windows_is_read(tmp_path):
    path, rows, columns = sheet(tmp_path, name="sheet.csv")
    assert path.read_text(encoding="utf-8").splitlines()[0].split(",") == columns
    back = R.read_sheet(path)
    assert [r["node_id"] for r in back] == [r["node_id"] for r in rows]
    cp = tmp_path / "cp1252.csv"
    cp.write_bytes(path.read_text(encoding="utf-8").replace("Liberal", "Libéral", 1).encode("cp1252"))
    assert R.read_sheet(cp)[0]["node_id"] == rows[0]["node_id"]


def test_reviews_table_schema_and_add_review():
    names = [c[0] for c in run_log.SCHEMAS["reviews"]]
    for c in ("review_id", "node_id", "candidate_id", "parent_id", "run_id", "node_version", "shown_hash",
              "reviewer", "source", "pass", "verdict", "corrections", "url_checked", "notes", "reviewed_at"):
        assert c in names
    assert "reviews" in run_log.TABLES
    log = run_log.RunLog("review-load-test", enabled=False)
    rid = log.add_review({"run_id": "discover-x", "node_id": "n1", "node_version": "v1", "pass": "blind",
                          "verdict": "fix", "corrections": {"name": "A"}, "url_checked": [], "reviewer": "shuo"})
    row = log.pending["reviews"][0]
    assert row["review_id"] == rid and row["run_id"] == "discover-x" and row["load_run_id"] == "review-load-test"
    assert json.loads(row["corrections"]) == {"name": "A"}
    with pytest.raises(ValueError):
        log.add_review({"run_id": "r", "node_version": "v", "pass": "blind", "verdict": "maybe"})
    with pytest.raises(ValueError):
        log.add_review({"run_id": "r", "node_version": "v", "pass": "later", "verdict": "accept"})


def test_shown_cells_do_not_depend_on_the_order_of_the_checks():
    """BigQuery returns rows in any order; the cells and shown_hash must not change."""
    h = hierarchy()
    checks = shown_checks(h)
    a = {r["node_id"]: r["shown_hash"] for r in R.build_rows(h, "shown", checks)[0]}
    b = {r["node_id"]: r["shown_hash"] for r in R.build_rows(h, "shown", list(reversed(checks)))[0]}
    assert a == b


# ─────────────────────────  WEEK 8 (PR 30 PLAN): A SHEET FOR SOME SCHOOLS  ─────────────────────────

def test_nodes_under_keeps_children_of_the_named_parents():
    h = hierarchy()
    assert R.nodes_under(h, ["n00001"]) == ["n00182", "n00085", "n00224"]
    assert R.nodes_under(h, ["n00003"]) == ["n00283"]
    assert sorted(R.nodes_under(h, ["n00001", "n00003"])) == ["n00085", "n00182", "n00224", "n00283"]


def test_nodes_under_takes_a_qid_and_keeps_a_joint_unit_once():
    h = hierarchy()
    every = R.nodes_under(h, ["Q49210"])
    assert "n00022" in every and len(every) == len(set(every))
    assert R.nodes_under(h, ["Q49210"]) == R.nodes_under(h, ["root"])


def test_nodes_under_refuses_an_unknown_parent():
    with pytest.raises(ValueError):
        R.nodes_under(hierarchy(), ["n99999"])


def test_school_sheet_has_the_same_order_columns_and_hash_as_the_full_sheet(tmp_path):
    """A verdict on the school sheet is the same as on the full sheet: same version and
    shown_hash, and the rows keep the full sheet's random order."""
    h = hierarchy()
    full = R.build_rows(h, "blind")
    part = R.build_rows(h, "blind", node_ids=R.nodes_under(h, ["n00001", "n00003"]))
    assert part[1] == full[1] and part[2] == full[2]
    full_ids = [r["node_id"] for r in full[0]]
    part_ids = [r["node_id"] for r in part[0]]
    assert part_ids == [k for k in full_ids if k in set(part_ids)]
    by_id = {r["node_id"]: r for r in full[0]}
    for r in part[0]:
        assert r["shown_hash"] == by_id[r["node_id"]]["shown_hash"]
        assert r["node_version"] == by_id[r["node_id"]]["node_version"]


def test_cli_sheet_under(tmp_path):
    out = tmp_path / "three.csv"
    assert R.main(["sheet", str(FIXTURE), "--pass", "blind", "--under", "n00001", "--out", str(out)]) in (0, None)
    rows = R.read_sheet(out)
    assert sorted(r["node_id"] for r in rows) == ["n00085", "n00182", "n00224"]
    assert [r["row"] for r in rows] == ["1", "2", "3"]


# ─────────────────────────  WEEK 8 (PR 30 PLAN): COMPARE TWO REVIEWERS  ─────────────────────────

def load_at(path, reviewer, store, stamp):
    rows = R.read_sheet(path)
    new, problems, _ = R.plan_load(rows, reviewer, R.read_reviews(local=store))
    assert problems == []
    for r in new:
        r["review_id"] = run_log.new_id()
        r["reviewed_at"] = stamp
    R.append_local(new, store)
    return new


def fix_cells(row, name):
    return {"verdict": "fix", "fix_name": name,
            **{f"url_checked_{k}": "yes" for k in (1, 2) if row.get(f"page_{k}_url")}}


def two_reviewers(tmp_path):
    """Shuo and Panos judge the first 5 rows blind: rows 1-2 both accept, row 3 accept and
    reject, row 4 both fix with different names, row 5 only Shuo."""
    store = tmp_path / "reviews.jsonl"
    path, rows, _ = sheet(tmp_path, name="s.xlsx")
    ids = [r["node_id"] for r in rows]
    by = {r["node_id"]: r for r in rows}
    shuo = {ids[0]: accept_cells(by[ids[0]]), ids[1]: accept_cells(by[ids[1]]), ids[2]: accept_cells(by[ids[2]]),
            ids[3]: fix_cells(by[ids[3]], "Name A"), ids[4]: {"verdict": "reject", "notes": "not a unit"}}
    panos = {ids[0]: accept_cells(by[ids[0]]), ids[1]: accept_cells(by[ids[1]]),
             ids[2]: {"verdict": "reject", "notes": "a center"}, ids[3]: fix_cells(by[ids[3]], "Name B")}
    for who, answers, stamp in (("shuo", shuo, "2026-12-08T10:00:00Z"), ("panos", panos, "2026-12-08T11:00:00Z")):
        p, _, _ = sheet(tmp_path, name=f"{who}.xlsx")
        fill_xlsx(p, answers)
        load_at(p, who, store, stamp)
    return store, ids, by


def test_compare_counts_agreement_on_units_both_judged(tmp_path):
    store, ids, _ = two_reviewers(tmp_path)
    summary, rows = R.compare_reviewers(hierarchy(), R.read_reviews(local=store), "shuo", "panos")
    assert summary["both_judged_blind"] == 4 and summary["same_verdict"] == 3
    assert summary["agreement"] == 0.75
    assert summary["shuo_accept__panos_reject"] == 1 and summary["shuo_fix__panos_fix"] == 1
    assert summary["both_fix_different_corrections"] == 1
    out = {r["node_id"]: r["outcome"] for r in rows}
    assert [out[k] for k in ids[:5]] == ["both accept", "both accept", "disagree", "disagree", "waiting"]
    assert summary["outcome_both_accept"] == 2 and summary["outcome_disagree"] == 2


def test_cohen_kappa():
    assert R.cohen_kappa([]) is None
    assert R.cohen_kappa([("accept", "accept"), ("reject", "reject")]) == 1.0
    assert R.cohen_kappa([("accept", "accept")] * 3) is None
    k = R.cohen_kappa([("accept", "accept"), ("accept", "reject"), ("reject", "reject"), ("reject", "accept")])
    assert abs(k) < 1e-9


def test_a_settled_verdict_changes_the_outcome_but_not_the_agreement(tmp_path):
    """Panos changes the reject on row 3 to accept after the two talk. The unit is now
    accepted by both, but agreement still uses each first blind verdict."""
    store, ids, by = two_reviewers(tmp_path)
    before, _ = R.compare_reviewers(hierarchy(), R.read_reviews(local=store), "shuo", "panos")
    p, _, _ = sheet(tmp_path, name="settle.xlsx", node_ids=[ids[2]])
    fill_xlsx(p, {ids[2]: accept_cells(by[ids[2]])})
    load_at(p, "panos", store, "2026-12-09T09:00:00Z")
    after, rows = R.compare_reviewers(hierarchy(), R.read_reviews(local=store), "shuo", "panos")
    assert {r["node_id"]: r["outcome"] for r in rows}[ids[2]] == "both accept"
    assert after["same_verdict"] == before["same_verdict"] and after["agreement"] == before["agreement"]


def test_a_verdict_on_an_old_version_is_not_compared(tmp_path):
    store, ids, _ = two_reviewers(tmp_path)
    later = copy.deepcopy(hierarchy())
    n = next(x for x in later["nodes"] if x["node_id"] == ids[0])
    n["source_url"] = "https://www.nyu.edu/another-page"
    _, rows = R.compare_reviewers(later, R.read_reviews(local=store), "shuo", "panos")
    assert {r["node_id"]: r["outcome"] for r in rows}[ids[0]] == "waiting"


def test_cli_compare_writes_report_and_settle_sheets(tmp_path):
    store, ids, _ = two_reviewers(tmp_path)
    out = tmp_path / "cmp"
    R.main(["compare", str(FIXTURE), "--reviewers", "shuo", "panos", "--local", str(store),
            "--out", str(out), "--sheets"])
    for f in ("summary.csv", "units.csv", "disagreements.csv", "settle_shuo.xlsx", "settle_panos.xlsx"):
        assert (out / f).exists(), f
    settle = R.read_sheet(out / "settle_panos.xlsx")
    assert sorted(r["node_id"] for r in settle) == sorted(ids[2:4])
# ─────────────────────────  REVIEW OF PULL REQUEST 32  ─────────────────────────

def test_a_shown_sheet_needs_reviewed_by(tmp_path):
    with pytest.raises(SystemExit):
        R.main(["sheet", str(FIXTURE), "--pass", "shown", "--checks", "x.csv", "--out", str(tmp_path / "s.csv")])
    with pytest.raises(SystemExit):
        R.main(["sheet", str(FIXTURE), "--pass", "shown", "--reviewed-by", "shuo", "--unreviewed",
                "--checks", "x.csv", "--out", str(tmp_path / "s.csv")])


def test_review_times_from_bigquery_and_the_local_store_sort_together():
    from datetime import datetime, timezone
    bq = {"reviewer": "shuo", "pass": "blind", "verdict": "reject",
          "reviewed_at": datetime(2026, 12, 8, 11, 0, tzinfo=timezone.utc)}
    local = {"reviewer": "shuo", "pass": "blind", "verdict": "accept", "reviewed_at": "2026-12-08T10:00:00Z"}
    assert R.latest_by_reviewer([bq, local], "blind")["shuo"]["verdict"] == "reject"
    assert R.latest_by_reviewer([local, bq], "blind")["shuo"]["verdict"] == "reject"
    assert R.review_time("2026-12-08 10:00:00+00:00") == R.review_time("2026-12-08T10:00:00Z")


def test_a_csv_sheet_keeps_a_note_with_a_new_line(tmp_path):
    path, rows, _ = sheet(tmp_path, name="s.csv")
    import csv as _csv
    with path.open(newline="", encoding="utf-8") as f:
        data = list(_csv.DictReader(f))
    data[0].update({"verdict": "reject", "notes": "First line\nSecond line"})
    with path.open("w", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    back = R.read_sheet(path)
    assert back[0]["notes"] == "First line\nSecond line"
    new, problems, _ = R.plan_load(back, "shuo", [])
    assert problems == [] and new[0]["notes"] == "First line\nSecond line"


def test_reviews_fall_back_to_the_local_store_when_bigquery_fails(tmp_path, monkeypatch):
    import google.cloud.bigquery as bq

    def boom(*a, **k):
        raise RuntimeError("no credentials")
    monkeypatch.setattr(bq, "Client", boom)
    store = tmp_path / "local.jsonl"
    store.write_text(json.dumps({"review_id": "r1", "university_qid": "Q49210", "verdict": "accept"}) + "\n")
    monkeypatch.setattr(R, "LOCAL_STORE", store)
    assert [r["review_id"] for r in R.read_reviews("Q49210")] == ["r1"]


# ── remove a parent: "none" in fix_parent_<k> (Anya, week 9) ────────────

def removal(**cells):
    row = {"row": "1", "node_id": "n1", "pass": "blind", "verdict": "fix", "parent_1": "NYU", "parent_2": "FAS", **cells}
    row["shown_hash"] = R.shown_hash(row, ["parent_1", "parent_2"])
    return R.verdict_of(row, ["parent_1", "parent_2"], 3, 1)


def test_none_removes_a_parent_without_a_source():
    v, problems = removal(fix_parent_2="None")
    assert problems == [] and v["corrections"] == {"parent_2": "none"}
    v, problems = removal(fix_parent_1="none", fix_parent_2="CAS", fix_parent_2_source="https://cas.nyu.edu/")
    assert problems == [] and v["corrections"]["parent_1"] == "none"


def test_a_removal_that_cannot_be_right_is_refused():
    for cells, text in (({"fix_parent_1": "none", "fix_parent_2": "none"}, "must remain"),
                        ({"fix_parent_3": "none"}, "has no parent 3"),
                        ({"fix_parent_2": "none", "fix_parent_2_source": "https://x.edu/"}, "fix_parent_2_source must be empty"),
                        ({"fix_parent_2": "none", "verdict": "accept"}, "an accept has no fix_ values")):
        v, problems = removal(**cells)
        assert v is None and any(text in p for p in problems), cells


def test_the_sheet_readme_explains_the_removal():
    assert any("none in fix_parent_<k>" in line for line in R.README_LINES)


# ── each parent's own source page (Anya, week 9) ────────────────────────

PARENT_URL = "https://bulletins.example.edu/arts-science/"


def with_parent_page(nid="n00022", k=2, outcome="ok", url=PARENT_URL):
    h = hierarchy()
    n = next(x for x in h["nodes"] if x["node_id"] == nid)
    n["evidence"] = list(n.get("evidence") or []) + [
        {"fact": "parent link", "parent_id": conf.parents(n)[k - 1]["parent_id"], "url": url, "outcome": outcome,
         "evidence_id": "pl", "fetched_at": "2026-12-18T00:00:00Z"}]
    return h, n


def test_a_parent_with_its_own_page_gets_its_own_url_checked_column():
    h, n = with_parent_page()
    rows, columns, fill = R.build_rows(h, "blind")
    r = next(x for x in rows if x["node_id"] == "n00022")
    k = next(i for i in range(1, 9) if r.get(f"page_{i}_url") == PARENT_URL)
    assert r[f"page_{k}_fact"].startswith("parent 2 link (") and f"url_checked_{k}" in fill
    assert r["parent_2_source"] == PARENT_URL and r["parent_1_source"] == r["page_1_url"]
    assert r["page_1_fact"] == "unit, parent 1 link"      # page 1 no longer stands for parent 2


def test_the_sheet_shows_the_page_the_export_cites():
    from wikidata_discover import exporter as X
    for outcome in ("ok", "http_error"):
        h, n = with_parent_page(outcome=outcome)
        for e in n["evidence"]:
            e["fetched_at"] = "2026-12-18T00:00:00Z"
        r = next(x for x in R.build_rows(h, "blind")[0] if x["node_id"] == "n00022")
        cited = X.reference_for(n, "P749", conf.parents(n)[1]["parent_id"])
        assert cited is None or r["parent_2_source"] == cited["url"]
        assert (PARENT_URL in [p["url"] for p in R.pages_of(n)]) == (outcome == "ok")


def test_one_page_for_two_facts_is_listed_once():
    h, n = with_parent_page()
    n["country"] = {"label": "China", "source": PARENT_URL}
    n["evidence"] = [e for e in n["evidence"] if e["fact"] != "country"] + [
        {"fact": "country", "url": PARENT_URL, "outcome": "ok"}]
    facts = [p["fact"] for p in R.pages_of(n) if p["url"] == PARENT_URL]
    assert len(facts) == 1 and "parent 2 link" in facts[0] and facts[0].endswith(", country")
    h, n = with_parent_page(url=R.pages_of(next(x for x in hierarchy()["nodes"] if x["node_id"] == "n00022"))[0]["url"])
    assert len({p["url"] for p in R.pages_of(n)}) == len(R.pages_of(n))


def test_an_accept_needs_yes_for_the_parent_page_too(tmp_path):
    h, n = with_parent_page()
    rows, columns, fill = R.build_rows(h, "blind", node_ids=["n00022"])
    path = R.write_sheet(tmp_path / "s.csv", rows, columns, fill)
    row = R.read_sheet(path)[0]
    hashed, n_parents, n_pages = R.sheet_layout(row)
    k = next(i for i in range(1, n_pages + 1) if row[f"page_{i}_url"] == PARENT_URL)
    row["verdict"] = "accept"
    row.update({f"url_checked_{i}": "yes" for i in range(1, n_pages + 1) if row[f"page_{i}_url"] and i != k})
    v, problems = R.verdict_of(row, hashed, n_parents, n_pages)
    assert v is None and len(problems) == 1 and "yes" in problems[0]
    row[f"url_checked_{k}"] = "yes"
    v, problems = R.verdict_of(row, hashed, n_parents, n_pages)
    assert problems == [] and any(p["url"] == PARENT_URL and p["checked"] == "yes" for p in v["url_checked"])


# ── duplicates on the sheet (rule of 2026-12-18) ────────────────────────

def test_the_sheet_shows_the_duplicates_and_takes_a_corrected_list():
    assert "wikidata_duplicates" in R.UNIT_FIELDS and "wikidata_duplicates" in R.FIXABLE_UNIT
    assert any("An accept covers all of them" in line for line in R.README_LINES)
    v, problems = removal(fix_wikidata_duplicates="Q1; Q2")
    assert problems == [] and v["corrections"] == {"wikidata_duplicates": "Q1; Q2"}
    assert removal(fix_wikidata_duplicates="none")[1] == []
    v, problems = removal(fix_wikidata_duplicates="NYU London")
    assert v is None and any("must be QIDs" in p for p in problems)
