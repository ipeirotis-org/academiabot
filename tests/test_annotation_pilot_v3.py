"""Annotation pilot 3: strata, caps, quotas, planted items, hidden stratum, blank copies, upload."""
import csv
import json

import pytest

from wikidata_discover import annotation_pilot_v3 as ap


def node(nid, name, qid=None, alignment="new", flags=(), on_page="yes", parent="root", cands=(), dups=()):
    return {"node_id": nid, "name": name, "qid": qid, "alignment": alignment, "flags": list(flags),
            "unit_type": "department", "parent_ids": [parent], "node_version": "v" + nid,
            "wikidata_duplicates": list(dups),
            "alignment_candidates": [{"qid": c, "found_by": ["prefix"], "chosen": False} for c in cands],
            "evidence": [{"fact": "unit", "url": f"https://u.edu/{nid}", "evidence_id": f"e{nid}",
                          "outcome": "ok", "name_on_page": on_page}]}


def university(i, n_conf=10, n_unc=10, n_none=3, plant=True):
    uq = f"Q{100 + i}"
    nodes = [{"node_id": "root", "name": f"University {i}", "unit_type": "university", "qid": uq}]
    nodes += [node(f"c{j}", f"Dept C{j}", f"Q{1000 * i + j}", "orphan") for j in range(n_conf)]
    nodes += [node(f"u{j}", f"Dept U{j}", None, "new", flags=["no country"], on_page="no",
                   cands=[f"Q{9000 * i + j}"] if plant else ()) for j in range(n_unc)]
    nodes += [node(f"i{j}", f"Dept I{j}", f"Q{50000 + 1000 * i + j}", "orphan", flags=["no country"])
              for j in range(min(2, n_unc))]                              # uncertain, with an item
    nodes += [node(f"n{j}", f"Dept N{j}") for j in range(n_none)]
    return {"university_qid": uq, "university_label": f"University {i}", "run_id": f"discover-{i}", "nodes": nodes}


def rows_of(docs, proposals=()):
    return [r for d in docs for r in ap.pool(d, list(proposals))]


def test_strata_follow_the_definitions():
    d = university(1, 0, 0, 0)
    d["nodes"] += [node("a", "Linked clean", "Q1", "linked"),
                   node("b", "Orphan flagged", "Q2", "orphan", flags=["propose P749 to School"]),
                   node("c", "Orphan page no", "Q3", "orphan", on_page="no"),
                   node("d", "Pending", "Q4", "pending"),
                   node("e", "Q4 check", "Q5", "orphan", flags=["check: Wikidata attaches this department ... (rule 10.6, Q4)"]),
                   node("f", "In a proposal", "Q6", "linked"),
                   node("g", "New clean", None, "new")]
    rows = {r["unit_name"]: r for r in rows_of([d], [{"university_qid": "Q101", "kind": "duplicate",
                                                       "node_ids": "f", "qid": "Q6", "other_qid": "Q7"}])}
    assert rows["Linked clean"]["stratum"] == "confident"
    for n in ("Orphan flagged", "Orphan page no", "Pending", "Q4 check", "In a proposal"):
        assert rows[n]["stratum"] == "uncertain", n
    assert "Q4 check" in rows["Q4 check"]["uncertain_reasons"]
    assert "duplicate proposal" in rows["In a proposal"]["uncertain_reasons"]
    assert rows["New clean"]["stratum"] == "confident"          # Anya, 2026-12-08: new counts too


def test_the_draw_is_50_50_capped_spread_shuffled_and_the_same_for_the_same_seed():
    docs = [university(i) for i in range(12)]
    rows = rows_of(docs)
    a, b = ap.draw(rows, 7), ap.draw(rows, 7)
    assert [(r["item_id"], r["node_id"], r["university_qid"]) for r in a] == \
        [(r["item_id"], r["node_id"], r["university_qid"]) for r in b]
    assert ap.check(a) == []
    per = {}
    for r in a:
        per[r["university_qid"]] = per.get(r["university_qid"], 0) + 1
    assert len(per) == 12 and max(per.values()) <= ap.CAP
    assert [r["item_id"] for r in sorted(a, key=lambda r: r["item_id"])] == [f"P{i:03d}" for i in range(1, 101)]
    assert {r["stratum"] for r in a[:10]} == {"confident", "uncertain"}          # shuffled, not in blocks
    assert ap.draw(rows, 8) != a


def test_one_big_university_never_passes_the_cap():
    docs = [university(0, 60, 60)] + [university(i, 5, 5) for i in range(1, 12)]
    sample = ap.draw(rows_of(docs), 1)
    assert sum(r["university_qid"] == "Q100" for r in sample) <= ap.CAP
    assert ap.check(sample) == []


def test_the_real_draw_needs_12_universities(tmp_path):
    f = tmp_path / "u.json"
    f.write_text(json.dumps(university(1)))
    with pytest.raises(SystemExit, match="12 final files"):
        ap.build([str(f)], 1, tmp_path / "o", tmp_path / "p.csv")


class FakeBlob:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def exists(self):
        return self.name in self.store

    def upload_from_filename(self, path, content_type=None, if_generation_match=None):
        assert if_generation_match == 0
        if self.name in self.store:
            raise RuntimeError("precondition failed")
        self.store[self.name] = open(path, "rb").read()


class FakeBucket:
    name = "academiabot"

    def __init__(self):
        self.store = {}

    def blob(self, name):
        return FakeBlob(self.store, name)


def test_upload_never_overwrites_and_stops_before_any_upload(tmp_path):
    for n, _ in ap.UPLOADS:
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text(n)
    b = FakeBucket()
    done = ap.upload(tmp_path, b)
    assert len(done) == len(ap.UPLOADS) and "annotation_pilot/v3/internal/answers_internal.csv" in b.store
    assert {n.split("v3/")[1] for n in b.store if "/internal/" not in n} == {
        "annotation_sheet.xlsx", "annotation_sheet.csv", "INSTRUCTIONS.md"}                # nothing else for annotators
    before = dict(b.store)
    with pytest.raises(SystemExit, match="Nothing was uploaded"):
        ap.upload(tmp_path, b)
    assert b.store == before


def test_test_mode_never_uploads():
    with pytest.raises(SystemExit, match="never uploads"):
        ap.main(["--test", "--upload", "--seed", "1", "x.json"])


def test_the_two_ignored_flags_keep_a_unit_confident_and_a_q4_check_does_not():
    faculty = "wrong P31 reported: the name says school, P31 says faculty (rule 9.5: report, do not fix)"
    propose = ("propose P749 to School of Engineering (the school's saved page https://eng.u.edu/ lists "
               "'Department of Physics'); keep the existing P749 to the university (rule 10.6, Q4)")
    check4 = ("check: Wikidata attaches this department to the university; no saved page ties it to School "
              "of Science, so no P749 to the school is proposed (rule 10.6, Q4)")
    d = university(1, 0, 0, 0)
    school = node("s", "School of Engineering", "Q1", "orphan", flags=[faculty])
    school["unit_type"] = "school"
    dept_with_faculty_flag = node("t", "Department of Art", "Q5", "orphan", flags=[faculty])   # a department
    d["nodes"] += [school, dept_with_faculty_flag,
                   node("p", "Department of Physics", "Q2", "orphan", flags=[propose]),
                   node("c", "Department of Chemistry", "Q3", "orphan", flags=[check4]),
                   node("b", "Department of Biology", "Q4", "orphan", flags=[propose, "no country"])]
    rows = {r["node_id"]: r for r in rows_of([d])}
    assert rows["s"]["stratum"] == "confident" and rows["p"]["stratum"] == "confident"
    assert rows["c"]["stratum"] == "uncertain" and "Q4 check" in rows["c"]["uncertain_reasons"]
    assert rows["b"]["stratum"] == "uncertain"                    # another flag still counts
    assert rows["t"]["stratum"] == "uncertain"                    # the faculty fit is for schools only
    assert rows["s"]["flags"] == faculty                          # the flag stays visible inside


def test_a_new_unit_whose_page_does_not_name_it_is_uncertain():
    d = university(1, 0, 0, 0)
    d["nodes"].append(node("x", "Department of Dance", None, "new", on_page="no"))
    assert rows_of([d])[0]["stratum"] == "uncertain"


def test_the_definition_is_recorded_in_pilot_meta(tmp_path):
    files = []
    for i in range(12):
        f = tmp_path / f"u{i}.json"
        f.write_text(json.dumps(university(i)))
        files.append(str(f))
    meta = ap.build(files, 4, tmp_path / "v3", tmp_path / "none.csv",
                    pages_fn=lambda ids: {}, labels_fn=lambda q, f: {})
    saved = json.loads((tmp_path / "v3" / "internal" / "pilot_meta.json").read_text())
    assert saved["definitions"] == ap.DEFINITIONS and "new" in saved["definitions"]["confident"]
    assert len(saved["definitions"]["ignored_flags"]) == 3 and meta["problems"] == []


def test_a_register_merge_note_is_ignored_but_other_register_flags_count(tmp_path):
    d = university(1, 0, 0, 0)
    d["nodes"] += [
        node("a", "Copies", flags=["register: n00311 merged into n00125 (copies of one unit)"]),
        node("b", "Same unit", flags=["register: n00003 merged into n00023 (same unit)"]),
        node("c", "New id", flags=["register: the name fits several entries under this parent and the URL does "
                                   "not decide: n00127, n00305; new id given"]),
        node("e", "Both", flags=["register: n00003 merged into n00023 (same unit)", "no country"]),
        node("f", "Page no", flags=["register: n00003 merged into n00023 (same unit)"], on_page="no")]
    got = {r["node_id"]: r["stratum"] for r in rows_of([d])}
    assert got == {"a": "confident", "b": "confident", "c": "uncertain", "e": "uncertain", "f": "uncertain"}
    assert any("after the first draw (seed 20261211)" in c for c in ap.CHANGES)


def sample_of(seed=3, n=12):
    return ap.draw(rows_of([university(i) for i in range(n)]), seed)


def test_every_row_asks_question_2_or_3_and_shows_what_the_key_says():
    sample = sample_of()
    other = ap.draw([{**r, "alignment": "uncertain"} for r in rows_of(
        [university(i) for i in range(12)])], 3)
    sheet, internal = ap.sheets(sample, {}, {})
    for s, i in zip(sheet, internal):
        assert s["Wikidata link"] == (f"https://www.wikidata.org/wiki/{i['shown_qid']}" if i["shown_qid"] else "")
        assert (s[ap.Q2], s[ap.Q3], s[ap.Q3_LINK]) == (("", "skip", "skip") if i["shown_qid"] else ("skip", "", ""))
        assert s[ap.Q1] == "" and s[ap.NOTES] == "" and s[ap.MINUTES] == ""
    assert {i["pipeline_answer"] for i in internal} == {"item", "new"}
    undecided = [r for r in other if not r["pipeline_qid"]]
    assert undecided and all(r["pipeline_answer"] == "undecided" and r["counts_as_pipeline_error"].startswith("never")
                             for r in undecided)


def test_check_reports_a_broken_quota():
    small = ap.draw(rows_of([university(i, 3, 3) for i in range(2)]), 2)
    assert any("strata" in p for p in ap.check(small))
    s = sample_of()
    assert ap.check(s) == [] and any("twice" in p for p in ap.check(s[:-1] + [s[0]]))


def built(tmp_path, text="The Dept C1 is part of the school."):
    files = []
    for i in range(12):
        f = tmp_path / f"u{i}.json"
        f.write_text(json.dumps(university(i)))
        files.append(str(f))
    out = tmp_path / "v3"
    ap.build(files, 11, out, tmp_path / "none.csv",
             pages_fn=lambda ids: {e: {"text": text, "outcome": "ok", "name_check": "done"} for e in ids},
             labels_fn=lambda qids, folder: {q: (f"label {q}", "a department") for q in qids if q})
    return out


def test_the_files_for_annotators_hide_the_strata_and_match_the_key(tmp_path):
    from openpyxl import load_workbook
    out = built(tmp_path)
    sheet = list(csv.DictReader(open(out / "annotation_sheet.csv", encoding="utf-8")))
    internal = list(csv.DictReader(open(out / "internal" / "answers_internal.csv", encoding="utf-8")))
    assert [r["Row"] for r in sheet] == [r["item_id"] for r in internal] and len(sheet) == 100
    assert {r["stratum"] for r in internal} == {"confident", "uncertain"}
    wb = load_workbook(out / "annotation_sheet.xlsx")
    cells = [str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]
    seen = " ".join(cells + [(out / n).read_text(encoding="utf-8") for n in ("annotation_sheet.csv", "INSTRUCTIONS.md")]).lower()
    for word in ("stratum", "confident", "uncertain", "planted", "pipeline", "discover-", "qid", "academiabot", "sparql"):
        assert word not in seen, word


def test_every_answer_cell_has_a_dropdown_and_skip_cells_have_none(tmp_path):
    from openpyxl import load_workbook
    ws = load_workbook(built(tmp_path) / "annotation_sheet.xlsx")["Sheet"]
    head = [c.value for c in ws[1]]
    assert head == ap.SHEET_COLUMNS and ws.max_row == 101
    for name, options in ap.CHOICES.items():
        col = head.index(name) + 1
        for n in range(2, 102):
            cell = ws.cell(n, col)
            here = [d for d in ws.data_validations.dataValidation if d.type == "list" and cell.coordinate in d.sqref]
            assert len(here) == (0 if cell.value == "skip" else 1), (name, n)
            assert all(d.formula1 == '"' + ",".join(options) + '"' for d in here)
    assert any(d.type == "decimal" for d in ws.data_validations.dataValidation)


def test_text_from_the_web_never_becomes_a_formula(tmp_path):
    from openpyxl import load_workbook
    assert ap.safe_cell('=HYPERLINK("x")').startswith(" =") and ap.safe_cell("a\x07b") == "ab"
    ws = load_workbook(built(tmp_path, text="=1+1 Dept C1 here") / "annotation_sheet.xlsx")["Sheet"]
    assert all(c.data_type != "f" for row in ws.iter_rows() for c in row)


def test_the_instructions_cover_every_question_and_problem():
    t = ap.TEMPLATE.read_text(encoding="utf-8")
    for q in ("Question 1", "Question 2", "Question 3"):
        assert f"## {q}" in t and f'**{q}, "' in t            # a section and a worked example
    for s in ("What is Wikidata?", "for up to 2 minutes", "page did not load", "5 minutes for each row", "no web page"):
        assert s in t
    lines = ap.instruction_lines(t)
    assert lines[0].startswith("# ") and not any("**" in l or "`" in l for l in lines)


def test_excerpts():
    assert ap.excerpt_for(None, "Physics", "") == "[There is no web page for this row.]"
    assert ap.excerpt_for(None, "Physics").startswith("[We have no copy")
    assert "Department of Physics" in ap.excerpt_for({"text": "Our Department of Physics is in the school."},
                                                     "Department of Physics")
    assert "Physics" in ap.excerpt_for({"text": "Units: Physics, Chemistry."}, "Department of Physics")
    for refused in ({"text": "Just a moment..."}, {"text": "403 Forbidden", "outcome": "http_error"}):
        assert ap.excerpt_for(refused, "Physics").startswith("[We have no copy")
    assert "does not show" in ap.excerpt_for({"text": "Nothing here."}, "Department of Art")


def test_each_group_has_20_rows_with_an_item_and_weights_for_the_rest():
    docs = [university(i) for i in range(12)]
    s = ap.draw(rows_of(docs), 3)
    for g in ("confident", "uncertain"):
        items = [r for r in s if r["stratum"] == g and r["pipeline_qid"]]
        assert len(items) == ap.ITEM_ROWS and sum(r["stratum"] == g for r in s) == 50
    # the weights add up to the whole pool
    assert sum(r["draw_weight"] for r in s) == pytest.approx(len(rows_of(docs)), abs=0.1)
    fewer = [r for r in rows_of(docs) if not (r["stratum"] == "confident" and r["pipeline_qid"]
                                              and r["university_qid"] != "Q100")]
    assert any("confident rows with a Wikidata item" in p for p in ap.check(ap.draw(fewer, 3)))


def test_a_revision_goes_to_its_own_folder_and_leaves_the_first_upload_alone(tmp_path):
    for n, _ in ap.UPLOADS:
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text(n)
    b = FakeBucket()
    ap.upload(tmp_path, b)
    first = dict(b.store)
    done = ap.upload(tmp_path, b, "r2")
    assert all("/annotation_pilot/v3/r2/" in u for u in done) and first.items() <= b.store.items()
    with pytest.raises(SystemExit, match="Nothing was uploaded"):
        ap.upload(tmp_path, b, "r2")
    with pytest.raises(SystemExit, match="looks like r2"):
        ap.upload(tmp_path, b, "../x")
    assert any("revision r2" in c and "before anything was sent" in c for c in ap.CHANGES)


def test_15_uncertain_rows_without_an_item_show_a_planted_one_and_the_units_stay_the_same():
    rows = rows_of([university(i) for i in range(12)])
    s, without = ap.draw(rows, 3), ap.draw(rows, 3, n_plant=0)
    assert [(r["item_id"], r["university_qid"], r["node_id"]) for r in s] == \
        [(r["item_id"], r["university_qid"], r["node_id"]) for r in without]          # the r2 units and order
    planted = [r for r in s if r["shown_item_origin"] == "planted"]
    assert len(planted) == ap.PLANT_ROWS
    for r in planted:
        assert r["stratum"] == "uncertain" and not r["pipeline_qid"] and r["planted_kind"] in ap.PLANT_KINDS
        assert r["shown_qid"] == r["plant_options"][r["planted_kind"]] and r["questions"] == "1 and 2"
        assert r["counts_as_pipeline_error"] == "never for question 2 (planted)"
    assert all(r["shown_qid"] == r["pipeline_qid"] for r in s if r["shown_item_origin"] != "planted")
    assert any("planted rows" in p for p in ap.check(without))
    assert any("revision r3" in c for c in ap.CHANGES)


def test_what_can_be_planted():
    n = node("x", "Music", None, "uncertain", cands=["Q50"],
             flags=["same QID Q40 as another unit of this tree; QID removed until a person decides"])
    assert ap.plant_options(n, {}) == {"q1_removed_qid": "Q40", "unchosen_candidate": "Q50"}
    assert ap.plant_options(node("y", "Art", "Q6", "linked"), {"Q6": ["Q7"]}) == {"duplicate_other_item": "Q7"}
