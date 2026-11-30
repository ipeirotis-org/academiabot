"""Read-only structure check and duplicate mapping (extra work beyond week 7)."""
from wikidata_discover import duplicate_mapping as dm
from wikidata_discover import structure_check as sc


def unit(qid, label, parents=("U",), p31=(), site=None, ror=None):
    return {"qid": qid, "label": label, "parents": [{"parent": p, "prop": "P749"} for p in parents],
            "P31": [{"label": l, "qid": "Q0"} for l in p31],
            "P856": [{"value": site}] if site else [], "P6782": [{"value": ror}] if ror else []}


def snap(*units):
    return {"university_qid": "U", "university_label": "Example University",
            "units": {u["qid"]: u for u in units}}


def flags_of(rows, code):
    return [r for r in rows if r["flag"] == sc.FLAGS[code]]


def test_a_same_name_and_parent_or_shared_id_is_a_duplicate_flag_with_canonical():
    s = snap(unit("Q1", "Example University College of Law"), unit("Q2", "College of Law"),
             unit("Q3", "School of Art", ror="0abc"), unit("Q4", "Art School", parents=("X",), ror="0abc"))
    pairs = {(a, b) for a, b, _ in sc.duplicate_pairs(s, {})}
    assert pairs == {("Q1", "Q2"), ("Q3", "Q4")}
    isni = sc.duplicate_pairs(snap(unit("Q5", "A"), unit("Q6", "B", parents=("X",))),
                              {"Q5": {"isni": ["1"]}, "Q6": {"isni": ["1"]}})
    assert isni[0][2] == ["shared ISNI 1"]


def test_b_unit_with_the_university_name():
    rows = sc.check_snapshot(snap(unit("Q7", "Example University")), {}, {})
    assert len(flags_of(rows, "b")) == 1


def test_c_candidate_with_no_label_and_no_p31():
    labels = [{"item_id": "A1-1", "unit_name": "School of X", "university": "U", "university_qid": "U"}]
    details = {"Q9": {"label": "", "p31": [], "p31_labels": []}, "Q8": {"label": "x", "p31": ["Q1"], "p31_labels": []}}
    rows = sc.check_a1(labels, details, {"A1-1": ["Q8", "Q9"]}, {})
    assert [r["qid"] for r in flags_of(rows, "c")] == ["Q9"]


def test_d_type_that_contradicts_the_name():
    rows = sc.check_snapshot(snap(unit("Q10", "College of Sciences", p31=["faculty"])), {}, {})
    assert len(flags_of(rows, "d")) == 1


def test_e_department_attached_to_the_university_and_not_a_school():
    rows = sc.check_snapshot(snap(unit("Q11", "Department of History"), unit("Q12", "School of Music"),
                                  unit("Q13", "Department of Art", parents=("Q12",))), {}, {})
    assert [r["qid"] for r in flags_of(rows, "e")] == ["Q11"]


def test_f_one_unit_under_several_parents_in_our_tree():
    nodes = [{"node_id": "n1", "qid": "Q594306", "parent_ids": ["a"], "flags": []},
             {"node_id": "n2", "qid": None, "parent_ids": ["b"],
              "flags": ["same QID Q594306 as another unit of this tree; QID removed until a person decides"]},
             {"node_id": "n3", "qid": "Q5", "parent_ids": ["a"], "flags": []}]
    out = sc.several_parents_nodes(nodes)
    assert [(q, [n["node_id"] for n in ns]) for q, ns in out] == [("Q594306", ["n1", "n2"])]


def test_g_similar_names_with_different_types():
    pairs = sc.similar_other_type([("Q1", "Constantin College"), ("Q2", "Constantin Campus"),
                                   ("Q3", "Department of Biology")])
    assert [(a, b) for a, b, _, _ in pairs] == [("Q1", "Q2")]


def test_out_of_scope_units_are_never_flagged_as_duplicates():
    s = snap(unit("Q1", "Rome Campus Library", site="lib.x.edu"), unit("Q2", "Main Campus Library", site="lib.x.edu"))
    assert sc.duplicate_pairs(s, {}) == []


def test_suggested_merges_need_rule_evidence_never_a_name_alone():
    base = {"flag": sc.FLAGS["a"], "qid": "Q1", "other_qid": "Q2", "name": "School of Law", "other_name": "The School of Law",
            "university_qid": "U", "university_label": "x", "source": "s", "suggested_canonical_qid": "Q1"}
    name_only = dict(base, evidence="same name and same parent U")
    with_site = dict(base, evidence="same name and same parent U; shared website x.edu")
    with_id = dict(base, qid="Q3", other_qid="Q4", suggested_canonical_qid="Q4", evidence="shared ISNI 1")
    merges = dm.suggested_merges([name_only, with_site, with_id])
    assert [(m["merge_from"], m["merge_to"]) for m in merges] == [("Q2", "Q1"), ("Q3", "Q4")]


def test_node_map_points_both_qids_to_one_node_and_keeps_the_other_as_duplicate():
    canon = dm.canonical_map([{"merge_from": "Q101024194", "merge_to": "Q7863741"}])
    rows = dm.node_map([{"node_id": "n1", "name": "College of Medicine", "qid": "Q101024194", "flags": []}],
                       canon, "test")
    assert rows[0]["original_qid"] == "Q101024194" and rows[0]["canonical_qid"] == "Q7863741"
    rows = dm.node_map([{"node_id": "n1", "name": "College of Medicine", "qid": "Q7863741", "flags": []}],
                       canon, "test")
    assert rows[0]["canonical_qid"] == "Q7863741" and rows[0]["wikidata_duplicates"] == "Q101024194"


def test_spot_check_draws_10_of_d_and_10_of_e_with_a_fixed_seed():
    rows = [{"flag": sc.FLAGS[c], "qid": f"Q{i}", "source": "snapshot-us-tier1"} for c in ("d", "e") for i in range(30)]
    a, b = sc.spot_check(rows), sc.spot_check(rows)
    assert len(a) == 20 and [r["qid"] for r in a] == [r["qid"] for r in b]
    assert all(r["seed"] == sc.SPOT_SEED for r in a)
    assert {r["status"] for r in sc.counts(rows) if r["flag"] in (sc.FLAGS["d"], sc.FLAGS["e"])} == {"candidates for review"}


def test_shared_id_between_different_kinds_of_unit_is_never_a_suggested_merge():
    def pair(a, b, uni):
        return {"flag": sc.FLAGS["a"], "qid": "Q1", "other_qid": "Q2", "name": a, "other_name": b,
                "university_qid": "U", "university_label": uni, "source": "s",
                "suggested_canonical_qid": "Q2", "evidence": "shared ISNI 1"}
    assert dm.suggested_merges([pair("Columbia University Department of Physics", "Nevis Laboratories",
                                     "Columbia University")]) == []
    assert dm.suggested_merges([pair("LIU Brooklyn", "Long Island University", "LIU Post")]) == []
    assert dm.suggested_merges([pair("Talbot School of Theology Christian Apologetics", "Talbot School of Theology",
                                     "Biola University")]) == []
    ucla = pair("University of California Los Angeles Department of English", "UCLA Department of English",
                "University of California, Los Angeles")
    assert len(dm.suggested_merges([ucla])) == 1


import json as _json

import pytest


def run_main(tmp_path, monkeypatch, mode):
    """One structure_check run on a made-up snapshot, with no Wikidata read. Returns
    (week7 folder, the Wikidata calls asked)."""
    out, snaps = tmp_path / "week7", tmp_path / "snapshots"
    (out / "wikidata_reads").mkdir(parents=True, exist_ok=True)
    snaps.mkdir(exist_ok=True)
    s = snap(unit("Q2", "Department of History", p31=("academic department",)),
             unit("Q3", "School of Law", p31=("academic department",)),
             unit("Q4", "College of Arts", p31=("academic department",)))
    (snaps / "U.json").write_text(_json.dumps(s))
    nyu = tmp_path / "nyu.json"
    nyu.write_text(_json.dumps({"university_qid": "Q49210", "university_label": "New York University",
                                "run_id": "r", "nodes": []}))
    labels = tmp_path / "labels.csv"
    labels.write_text("item_id,university_qid,university,unit_name,my_qid,second_qid,notes\n")
    (tmp_path / "searches").mkdir(exist_ok=True)
    (tmp_path / "decisions.jsonl").write_text("")
    (tmp_path / "nyu_snap.json").write_text(_json.dumps({"units": {}}))
    monkeypatch.setattr(sc, "OUT", out)
    monkeypatch.setattr(sc, "SNAP_DIR", snaps)
    monkeypatch.setattr(sc, "NYU_FILE", nyu)
    asked = []
    monkeypatch.setattr(sc, "wikidata_ids", lambda qids, *a, **k: asked.append(list(qids)) or {})
    sc.main([mode, "--a1-labels", str(labels), "--a1-searches", str(tmp_path / "searches"),
             "--a1-decisions", str(tmp_path / "decisions.jsonl"), "--nyu-snapshot", str(tmp_path / "nyu_snap.json")])
    assert (out / "structure_flags.csv").exists()          # the run did finish
    return out, asked


@pytest.mark.parametrize("mode", ["--no-wikidata", "--reuse-reads"])
def test_a_run_without_fresh_reads_leaves_the_saved_reads_unchanged(tmp_path, monkeypatch, mode):
    """Review of pull request 31: --no-wikidata wrote empty dicts over ids_and_meta.json."""
    saved = tmp_path / "week7" / "wikidata_reads" / "ids_and_meta.json"
    saved.parent.mkdir(parents=True)
    saved.write_text(_json.dumps({"ids": {"Q2": {"isni": ["0000000000000001"], "ringgold": ["1"]}},
                                  "meta": {"Q2": {"sitelinks": 3, "statements": 9}}}))
    before = saved.read_bytes()
    _, asked = run_main(tmp_path, monkeypatch, mode)
    assert saved.read_bytes() == before
    if mode == "--no-wikidata":
        assert asked == []


def test_a_rerun_leaves_a_spot_check_file_with_verdicts_unchanged(tmp_path, monkeypatch):
    """Review of pull request 31: a rerun wrote blank hand_check columns over the verdicts."""
    out, _ = run_main(tmp_path, monkeypatch, "--no-wikidata")
    spot = out / "spot_check_d_e.csv"
    blank = spot.read_text()
    assert sc.has_verdicts(spot) is False
    lines = blank.splitlines()
    lines[1] = lines[1][:-2] + "wrong,a student service office"   # the two hand columns end the row
    spot.write_text("\n".join(lines) + "\n")
    filled = spot.read_bytes()
    assert sc.has_verdicts(spot) is True
    run_main(tmp_path, monkeypatch, "--no-wikidata")
    assert spot.read_bytes() == filled


def test_a_spot_check_file_without_verdicts_is_written_again(tmp_path, monkeypatch):
    out, _ = run_main(tmp_path, monkeypatch, "--no-wikidata")
    spot = out / "spot_check_d_e.csv"
    spot.write_text(spot.read_text().replace("seed", "old_seed", 1))
    run_main(tmp_path, monkeypatch, "--no-wikidata")
    assert spot.read_text().startswith("seed,")
