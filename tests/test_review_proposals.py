"""Review proposals (rules 9.4 and 9.5): duplicates and wrong types for a person to decide."""
import csv
import json
import pytest

from wikidata_discover import review_proposals as rp
from wikidata_discover.review_proposals import MERGE_ACTION


def unit(qid, label, p31, parents=(), website=None, ror=None):
    return {"qid": qid, "label": label, "in_tree": True, "P31": [{"qid": "Qx", "label": t} for t in p31],
            "P856": [{"value": website}] if website else [], "P6782": [{"value": ror}] if ror else [],
            "parents": [{"parent": p, "prop": "P749"} for p in parents]}


def snapshot(*units):
    us = [unit("Q1", "Test University", ["university"])] + list(units)
    return {"university_qid": "Q1", "university_label": "Test University", "units": {u["qid"]: u for u in us}}


def node(node_id, name, qid, unit_type, dups=(), on_page="yes", url="https://tu.edu/x"):
    return {"node_id": node_id, "name": name, "qid": qid, "unit_type": unit_type, "wikidata_duplicates": list(dups),
            "source_url": url, "evidence": [{"fact": "unit", "name_on_page": on_page, "url": url}]}


def doc(*nodes, left_out=()):
    return {"university_qid": "Q1", "university_label": "Test University", "run_id": "discover-x",
            "nodes": [node("root", "Test University", "Q1", "university")] + list(nodes), "left_out": list(left_out)}


SCHOOL = unit("Q10", "School of Medicine", ["medical school"], ["Q1"])


def test_a_shared_website_is_a_strong_pair_with_the_sitelink_item_as_canonical():
    snap = snapshot(SCHOOL, unit("Q20", "Department of Biology", ["academic department"], ["Q10"], "https://bio.tu.edu"),
                    unit("Q21", "TU Biology Department", ["academic department"], ["Q10"], "https://bio.tu.edu/"))
    reads = {"Q20": {"sitelinks": 0, "statements": 30}, "Q21": {"sitelinks": 2, "statements": 5}}
    rows, _ = rp.duplicate_proposals(doc(node("n1", "Department of Biology", "Q20", "department")), snap, reads)
    [r] = rows
    assert r["strength"] == "strong" and "shared website bio.tu.edu" in r["evidence"]
    assert r["suggested_canonical_qid"] == "Q21" and r["canonical_reason"] == "has a Wikipedia sitelink"
    assert r["action"] == MERGE_ACTION and r["decision"] == "" if "decision" in r else True


def test_uams_same_parent_and_similar_name_only_is_weak():
    # UAMS: Q7863741 and Q101024194, same parent, no shared website, location, or id.
    snap = snapshot(unit("Q7863741", "UAMS College of Medicine", ["medical school"], ["Q1"]),
                    unit("Q101024194", "College of Medicine", ["medical school"], ["Q1"]))
    rows, _ = rp.duplicate_proposals(doc(), snap, {})
    [r] = rows
    assert r["strength"] == "weak"
    assert "same parent Q1" in r["evidence"] and "similar name" in r["evidence"]
    assert not any(w in r["evidence"] for w in rp.STRONG_WORDS)


def test_canonical_order_sitelink_then_statements_then_lower_q_number():
    snap = snapshot(unit("Q30", "School of Law", ["law school"], ["Q1"], ror="0abc"),
                    unit("Q31", "TU School of Law", ["law school"], ["Q1"], ror="0abc"))
    def canon(reads):
        rows, _ = rp.duplicate_proposals(doc(), snap, reads)
        return rows[0]["suggested_canonical_qid"], rows[0]["canonical_reason"]
    assert canon({"Q30": {"sitelinks": 0, "statements": 50}, "Q31": {"sitelinks": 1, "statements": 3}}) == \
        ("Q31", "has a Wikipedia sitelink")
    assert canon({"Q30": {"sitelinks": 0, "statements": 3}, "Q31": {"sitelinks": 0, "statements": 9}}) == \
        ("Q31", "more statements")
    assert canon({"Q30": {"sitelinks": 0, "statements": 4}, "Q31": {"sitelinks": 0, "statements": 4}}) == \
        ("Q30", "lower Q-number")


def test_shared_isni_and_ringgold_are_strong_and_a_location_alone_is_weak():
    snap = snapshot(unit("Q40", "School of Nursing", ["nursing school"], ["Q1"]),
                    unit("Q41", "TU Nursing School", ["nursing school"], ["Q1"]))
    for reads, word in (({"Q40": {"isni": ["0001"]}, "Q41": {"isni": ["0001"]}}, "shared ISNI"),
                        ({"Q40": {"ringgold": ["12"]}, "Q41": {"ringgold": ["12"]}}, "shared Ringgold"),
                        ({"Q40": {"coords": ["Point(-74.0 40.7)"]}, "Q41": {"coords": ["Point(-74.00001 40.70001)"]}},
                         "shared location")):
        rows, _ = rp.duplicate_proposals(doc(), snap, reads)
        assert rows and word in rows[0]["evidence"]
        assert rows[0]["strength"] == ("weak" if word == "shared location" else "strong")


def test_teachers_college_programs_at_one_street_address_are_weak():
    # 2026-12-11: 48 of 57 "strong" pairs were Teachers College programs in one building.
    address = {"address": ["525 W 120th Street, New York, New York 10027"]}
    units = [unit("Q50", "Anthropology and Education Program, Teachers College", ["academic department"], ["Q1"]),
             unit("Q51", "Philosophy and Education Program, Teachers College", ["academic department"], ["Q1"])]
    d = doc(node("n1", units[0]["label"], "Q50", "program"), node("n2", units[1]["label"], "Q51", "program"))
    [r] = rp.duplicate_proposals(d, snapshot(*units), {"Q50": address, "Q51": address})[0]
    assert "shared location address 525 w 120th street" in r["evidence"] and r["strength"] == "weak"
    # The same address and one ISNI: the ISNI makes it strong.
    [r] = rp.duplicate_proposals(d, snapshot(*units), {q: {**address, "isni": ["0001"]} for q in ("Q50", "Q51")})[0]
    assert r["strength"] == "strong"


def test_a_node_duplicate_from_alignment_is_proposed_even_outside_the_snapshot():
    snap = snapshot(SCHOOL, unit("Q20", "Department of Biology", ["academic department"], ["Q10"]))
    d = doc(node("n1", "Department of Biology", "Q20", "department", dups=["Q999"]))
    rows, _ = rp.duplicate_proposals(d, snap, {"Q999": {"label": "Biology Department", "p31_labels": ["organization"]}})
    assert {(r["qid"], r["other_qid"]) for r in rows} == {("Q20", "Q999")}
    assert rows[0]["node_ids"] == "n1"


def test_telescopes_teams_and_a_department_with_a_lab_are_never_paired():
    snap = snapshot(unit("Q50", "Keck I 10m", ["optical telescope"], ["Q5"]),
                    unit("Q51", "Keck II 10m", ["optical telescope"], ["Q5"]),
                    unit("Q52", "TU Engineers men's basketball", ["college sports team"], ["Q6"]),
                    unit("Q53", "TU Engineers women's basketball", ["college sports team"], ["Q6"]),
                    unit("Q54", "Department of Physics", ["academic department"], ["Q1"], ror="0x"),
                    unit("Q55", "Physics Laboratory", ["laboratory"], ["Q1"], ror="0x"))
    d = doc(node("n1", "Department of Physics", "Q54", "department", dups=["Q55"]))
    rows, skipped = rp.duplicate_proposals(d, snap, {})
    assert rows == []
    assert skipped["skipped_out_of_scope"] >= 2


def test_a_wrong_type_lists_current_p31_proposed_type_and_evidence():
    snap = snapshot(unit("Q60", "Program in Women's and Gender Studies", ["organization", "academic department"], ["Q1"]))
    d = doc(node("n1", "Program in Women's and Gender Studies", "Q60", "program", on_page="no"))
    [r] = rp.type_proposals(d, snap, {})
    assert r["kind"] == "wrong_type" and r["current_p31"] == "organization, academic department"
    assert r["proposed_type"] == "program"
    assert "saved page names the unit: no" in r["evidence"] and "https://tu.edu/x" in r["evidence"]


def test_a_college_or_school_typed_faculty_is_never_listed():
    snap = snapshot(unit("Q70", "School of Engineering", ["faculty"], ["Q1"]),
                    unit("Q71", "College of Arts", ["faculty"], ["Q1"]))
    d = doc(node("n1", "School of Engineering", "Q70", "school"), node("n2", "College of Arts", "Q71", "school"))
    assert rp.type_proposals(d, snap, {}) == []


def test_no_wrong_type_when_our_type_disagrees_with_the_name():
    # The name says center, our type (from the page) is department: a person could not tell.
    snap = snapshot(unit("Q80", "Center for Transportation and Logistics", ["academic department"], ["Q1"]))
    d = doc(node("n1", "Center for Transportation and Logistics", "Q80", "department"))
    assert rp.type_proposals(d, snap, {}) == []


def test_a_wrong_type_for_a_p31_outside_the_snapshot_uses_the_reads():
    snap = snapshot()
    d = doc(node("n1", "Department of Music", "Q90", "department"))
    [r] = rp.type_proposals(d, snap, {"Q90": {"p31_labels": ["faculty"]}})
    assert r["proposed_type"] == "department" and r["current_p31"] == "faculty"


def test_decisions_are_blank_on_a_first_run_and_kept_on_a_rerun(tmp_path):
    hfile = tmp_path / "Q1.json"
    snap = snapshot(unit("Q7863741", "UAMS College of Medicine", ["medical school"], ["Q1"]),
                    unit("Q101024194", "College of Medicine", ["medical school"], ["Q1"]),
                    unit("Q60", "Program on Science and Society", ["academic department"], ["Q1"]))
    hfile.write_text(json.dumps(doc(node("n1", "Program on Science and Society", "Q60", "program"))))
    (tmp_path / "Q1").mkdir()
    (tmp_path / "Q1" / "snapshot.json").write_text(json.dumps(snap))
    out = tmp_path / "review"
    rows, cnt = rp.build([str(hfile)], out, wikidata=False)
    assert {r["kind"] for r in rows} == {"duplicate", "wrong_type"}
    assert all(r[c] == "" for r in rows for c in rp.REVIEW_COLUMNS)
    assert {(c["kind"], c["strength"]): c["count"] for c in cnt}[("all", "-")] == 2
    # A reviewer fills in one row; the next run keeps it, by proposal_id.
    with open(out / "proposals.csv", newline="") as f:
        sheet = list(csv.DictReader(f))
    sheet[0].update(decision="approve", reviewer="Anya", notes="same school")
    rp.write_csv(out / "proposals.csv", sheet, rp.COLUMNS)
    rows2, _ = rp.build([str(hfile)], out, wikidata=False)
    kept = {r["proposal_id"]: r for r in rows2}[sheet[0]["proposal_id"]]
    assert (kept["decision"], kept["reviewer"], kept["notes"]) == ("approve", "Anya", "same school")
    assert len(rows2) == len(rows)


def test_proposal_ids_are_stable_and_order_free():
    assert rp.proposal_id("duplicate", "Q2", "Q1") == rp.proposal_id("duplicate", "Q1", "Q2")
    assert rp.proposal_id("wrong_type", "Q1", "program") != rp.proposal_id("wrong_type", "Q1", "department")


def test_the_snapshot_path_sits_next_to_the_file():
    assert rp.snapshot_path("gs://academiabot/runs/r/hierarchy/Q1.json", "Q1") == \
        "gs://academiabot/runs/r/hierarchy/Q1/snapshot.json"


def test_a_location_alone_or_a_crowded_building_is_not_a_pair():
    depts = [unit(f"Q{100 + i}", f"Department of {n}", ["academic department"], [f"Q{9 + i % 2}"])
             for i, n in enumerate(["Art", "Music"])]
    reads = {d["qid"]: {"address": ["1 Main St"]} for d in depts}      # different parents
    assert rp.read_pairs(snapshot(*depts), reads) == []
    five = [unit(f"Q{200 + i}", f"Department of {n}", ["academic department"], ["Q10"])
            for i, n in enumerate(["Art", "Music", "Dance", "Film", "Drama"])]
    reads = {d["qid"]: {"address": ["1 Main St"]} for d in five}      # one building, 5 departments
    assert rp.read_pairs(snapshot(*five), reads) == []
    reads = {d["qid"]: {"address": ["1 Main St"]} for d in five[:2]}
    assert rp.read_pairs(snapshot(*five), reads) == [("Q200", "Q201")]


# ── its own folder and bucket copies (2026-12-18) ───────────────────────

class _Blob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    def exists(self):
        return self.name in self.bucket.objects

    def upload_from_filename(self, path, content_type=None, if_generation_match=None):
        assert if_generation_match == 0
        if self.name in self.bucket.objects:
            raise RuntimeError("412 precondition failed")
        self.bucket.objects[self.name] = open(path).read()


class _Bucket:
    name = "academiabot"

    def __init__(self):
        self.objects = {}

    def blob(self, name):
        return _Blob(self, name)


def test_the_list_has_its_own_folder_not_shuos_review_folder():
    from wikidata_discover import annotation_pilot_v3 as V
    assert rp.OUT.name == "review_proposals"
    assert V.RESULTS / "review_proposals" / "proposals.csv" == rp.OUT / "proposals.csv"


def test_upload_never_overwrites_and_never_leaves_half_a_set(tmp_path):
    a, b = tmp_path / "proposals.csv", tmp_path / "proposal_counts.csv"
    a.write_text("x\n")
    b.write_text("y\n")
    bucket = _Bucket()
    names = rp.bucket_names("review_20261211", [str(a), str(b)])
    assert names == ["review_proposals/review_20261211/proposals.csv", "review_proposals/review_20261211/proposal_counts.csv"]
    rp.upload_new(bucket, list(zip([str(a), str(b)], names)))
    assert bucket.objects[names[0]] == "x\n"
    a.write_text("changed\n")
    with pytest.raises(SystemExit, match="Nothing was uploaded"):
        rp.upload_new(bucket, list(zip([str(a), str(b)], names)))
    assert bucket.objects[names[0]] == "x\n"
    bucket2 = _Bucket()
    bucket2.objects[names[1]] = "old"
    with pytest.raises(SystemExit):
        rp.upload_new(bucket2, list(zip([str(a), str(b)], names)))
    assert names[0] not in bucket2.objects


def test_labels_and_filled_names_are_safe_path_parts():
    from datetime import datetime, timezone
    with pytest.raises(SystemExit):
        rp.bucket_names("../x", [])
    now = datetime(2026, 12, 18, 9, 30, tzinfo=timezone.utc)
    assert rp.filled_name("/tmp/proposals filled.csv", "Anya T", now) == \
        "review_proposals/filled/20261218T093000Z_Anya-T_proposals filled.csv"
    with pytest.raises(SystemExit):
        rp.filled_name("f.csv", " / ", now)
