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
    assert rows["In a proposal"]["plant_options"] == {"duplicate_other_item": "Q7"}


def test_plant_options_q1_removed_and_unchosen_candidate():
    n = node("x", "Music", None, "uncertain", cands=["Q50"],
             flags=["same QID Q40 as another unit of this tree; QID removed until a person decides"])
    n["alignment_candidates"].append({"qid": "Q40", "found_by": ["merge check"], "chosen": False})
    assert ap.plant_options(n, {}) == {"q1_removed_qid": "Q40", "unchosen_candidate": "Q50"}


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


def test_planted_rows_are_marked_and_never_count_as_pipeline_errors():
    sample = ap.draw(rows_of([university(i) for i in range(12)]), 3)
    planted = [r for r in sample if r["shown_item_origin"] == "planted"]
    assert len(planted) >= ap.PLANT_MIN and all(r["stratum"] == "uncertain" for r in planted)
    assert all(r["planted_kind"] in ap.PLANT_KINDS for r in planted)
    assert all(r["counts_as_pipeline_error"] == "never (planted)" and "planted" in r["expected_Q2"] for r in planted)
    own = [r for r in sample if r["shown_item_origin"] == "pipeline"]
    assert own and all(r["shown_qid"] == r["pipeline_qid"] and r["counts_as_pipeline_error"] == "yes if Q2 is no"
                       for r in own)
    none = [r for r in sample if r["shown_item_origin"] == "none"]
    assert all(not r["shown_qid"] and r["planted_kind"] == "" for r in none)
    assert sum(1 for r in sample if r["shown_qid"]) >= ap.MIN_WITH_ITEM


def test_planted_kinds_take_turns():
    docs = [university(i) for i in range(12)]
    for d in docs:
        for n in d["nodes"]:
            if n["node_id"].startswith("u"):
                n["wikidata_duplicates"] = ["Q7" + n["node_id"][1:] + d["university_qid"][1:]]
                n["flags"].append(f"same QID Q8{d['university_qid'][1:]}{n['node_id'][1:]} as another unit of this "
                                  "tree; QID removed until a person decides")
    kinds = {r["planted_kind"] for r in ap.draw(rows_of(docs), 5) if r["planted_kind"]}
    assert kinds == set(ap.PLANT_KINDS)


def test_check_reports_each_broken_quota():
    sample = ap.draw(rows_of([university(i, plant=False) for i in range(12)]), 2)
    assert any("planted rows" in p for p in ap.check(sample))
    small = ap.draw(rows_of([university(i, 3, 3) for i in range(2)]), 2)
    assert any("strata" in p for p in ap.check(small))


def test_the_sheet_hides_the_stratum_and_the_blank_copies_match(tmp_path):
    files = []
    for i in range(12):
        f = tmp_path / f"u{i}.json"
        f.write_text(json.dumps(university(i)))
        files.append(str(f))
    out = tmp_path / "v3"
    pages = lambda ids: {e: {"text": "The Dept C1 is part of the school.", "outcome": "ok", "name_check": "done"}
                         for e in ids}
    labels = lambda qids, folder: {q: (f"label {q}", "a department") for q in qids if q}
    meta = ap.build(files, 11, out, tmp_path / "none.csv", pages_fn=pages, labels_fn=labels)
    assert meta["problems"] == [] and meta["seed"] == 11
    head = open(out / "annotation_sheet.csv", encoding="utf-8").readline()
    assert "stratum" not in head and "planted" not in head and "origin" not in head
    for who in ("anya", "shuo"):
        assert (out / f"annotation_sheet_{who}.csv").read_bytes() == (out / "annotation_sheet.csv").read_bytes()
    sheet = list(csv.DictReader(open(out / "annotation_sheet.csv", encoding="utf-8")))
    internal = list(csv.DictReader(open(out / "internal" / "answers_internal.csv", encoding="utf-8")))
    assert [r["item_id"] for r in sheet] == [r["item_id"] for r in internal]
    assert all(r["Q1_parent_answer (yes/no/unclear)"] == "" and r["notes"] == "" for r in sheet)
    assert all(r["stratum"] in ("confident", "uncertain") for r in internal)
    for s, i in zip(sheet, internal):
        assert s["proposed_wikidata_qid"] == i["shown_qid"]
    text = (out / "INSTRUCTIONS.md").read_text()
    assert "pilot 3, 100 items" in text and "12 U.S. universities" in text
    assert "Open the source_url and check the page too" in text           # v2b: both the excerpt and the page


def test_the_real_draw_needs_12_universities(tmp_path):
    f = tmp_path / "u.json"
    f.write_text(json.dumps(university(1)))
    with pytest.raises(SystemExit, match="12 final files"):
        ap.build([str(f)], 1, tmp_path / "o", tmp_path / "p.csv")


def test_excerpts_as_in_pilot_v2():
    assert ap.excerpt_for(None, "Physics").startswith("[No saved copy")
    assert "not an HTML page" in ap.excerpt_for({"text": "", "name_check": "skipped: PDF"}, "Physics")
    assert "Department of Physics" in ap.excerpt_for({"text": "Our Department of Physics is in the school."},
                                                     "Department of Physics")
    assert "Physics" in ap.excerpt_for({"text": "Units: Physics, Chemistry."}, "Department of Physics")
    assert ap.excerpt_for({"text": "Nothing here."}, "Department of Art").startswith("[No sentence")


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
    saved = json.loads((tmp_path / "v3" / "pilot_meta.json").read_text())
    assert saved["definitions"] == ap.DEFINITIONS and "new" in saved["definitions"]["confident"]
    assert len(saved["definitions"]["ignored_flags"]) == 3 and meta["problems"] == []


def test_many_new_confident_units_still_give_60_rows_with_an_item():
    docs = []
    for i in range(12):
        d = university(i, 4, 10, 0)
        d["nodes"] += [node(f"w{j}", f"New Dept {j}", None, "new") for j in range(12)]   # confident, no QID
        docs.append(d)
    sample = ap.draw(rows_of(docs), 9)
    assert ap.check(sample) == []
    conf = [r for r in sample if r["stratum"] == "confident"]
    assert {r["confident_draw"] for r in conf} <= {"with item (minimum)", "whole pool"}
    assert any(r["confident_draw"] == "with item (minimum)" for r in conf)
    assert all(r["pipeline_qid"] for r in conf if r["confident_draw"] == "with item (minimum)")
    assert all(r["confident_draw"] == "" for r in sample if r["stratum"] == "uncertain")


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
