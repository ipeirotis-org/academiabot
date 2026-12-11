"""Week 8 additions (2026-12-11, after the CUNY run): administrative divisions, continuing
education, K-12 schools, archives and buildings, media, foundations, endowed positions, the
reviewed exclusion list, copies of one unit, and --live-register."""
import csv

import pytest

from wikidata_discover import cli, hierarchy_file as hf, modeling_rules as mr, node_register as nr
from wikidata_discover.scripts.week8_removal_preview import preview
from tests.test_hierarchy_file import World, by_name, llm, make_snapshot, snap_unit
from tests.test_node_register import first_run, unit

out = mr.week8_out


# ── what goes out ────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,p31,unit_type,wd_only,kind", [
    ("Division of Enrollment Management", [], "other", False, "administrative"),
    ("Division of Finance and Business", [], "other", False, "administrative"),
    ("Division for Advancement, Communications & External Relations", [], "other", False, "administrative"),
    ("Division of Information Technology", [], "other", False, "administrative"),
    ("Division of Adult and Continuing Education (ACE)", [], "other", False, "continuing education"),
    ("Continuing Education Programs", [], "other", False, "continuing education"),
    ("Hunter College High School", ["high school"], "school", True, "K-12"),
    ("University High School", [], "school", False, "K-12"),
    ("Brooklyn College Heating Plant", ["heat-only boiler station"], "other", True, "building"),
    ("Archives and Special Collections, Brooklyn College Library", ["archives"], "other", True, "archive"),
    ("Indoor Voices Podcast", ["podcast show"], "other", True, "media"),
    ("KALX", ["radio station"], "other", True, "media"),
    ("Research Foundation of The City University of New York", [], "other", True, "foundation"),
    ("Professional Staff Congress", ["trade union"], "other", True, "foundation"),
    ("W. Haywood Burns Chair in Human & Civil Rights", [], "program", False, "endowed chair"),
    ("Department of Student Affairs", [], "department", False, "office"),
])
def test_units_that_go_out(name, p31, unit_type, wd_only, kind):
    assert kind in (out(name, p31, unit_type, wikidata_only=wd_only) or "")


def test_k12_and_continuing_education_say_decided():
    for why in (out("Hunter College High School", ["high school"], "school"),
                out("Division of Continuing Education", [], "other")):
        assert "Decided, 2026-12-11" in why and "to confirm" not in why
    assert "Panos" not in out("Division of Enrollment Management", [], "other")


# ── what must stay ───────────────────────────────────────────────────────

CALTECH = ["Division of Biology and Biological Engineering", "Division of Chemistry and Chemical Engineering",
           "Division of Engineering and Applied Science", "Division of Geological and Planetary Sciences",
           "Division of Physics, Mathematics and Astronomy", "Division of the Humanities and Social Sciences"]
CHICAGO = ["Biological Sciences Division", "University of Chicago Biological Sciences Division",
           "Division of the Biological Sciences", "Division of the Physical Sciences", "Division of the Social Sciences",
           "Division of the Arts & Humanities", "Physical Sciences Division", "Social Sciences Division",
           "Biological Sciences Collegiate Division", "New Collegiate Division"]
OTHERS = ["Division of Social Sciences", "Division of Arts & Humanities", "Division of Biological Sciences",
          "Division of Mathematical & Physical Sciences", "Division of Undergraduate Studies",
          "Division of Allied Health Sciences", "Division of Nursing Practice", "Division of Humanities & the Arts",
          "The Division of Science", "Division of Science and Technology", "Division of Administration of Justice",
          "Finance Division", "Division of Business and Economics"]


@pytest.mark.parametrize("name", CALTECH + CHICAGO + OTHERS)
@pytest.mark.parametrize("unit_type", ["school", "department", "program", "other"])
def test_academic_divisions_always_stay(name, unit_type):
    """Whatever type the AI gave the division, even "other"."""
    assert not mr.is_admin_division(name)
    assert out(name, [], unit_type) is None


@pytest.mark.parametrize("name,p31,unit_type", [
    ("UC Berkeley Extension", [], "school"),
    ("CUNY School of Professional Studies", [], "school"),
    ("School of Continuing and Professional Studies", [], "school"),
    ("School of Continuing Education", [], "school"),
    ("Graham School of Continuing Liberal and Professional Studies", [], "school"),
    ("Committee on Immunology", [], "program"), ("Committee on Education", [], "other"),
    ("Committee on Clinical Pharmacology and Pharmacogenomics", [], "program"),
    ("The Fu Foundation School of Engineering and Applied Science", [], "school"),
    ("Cathy Hughes School of Communications", [], "school"),
    ("Department of Radio-Television-Film", ["academic department"], "department"),
    ("Department of Library", [], "department"), ("Graduate School of Library and Information Studies", [], "school"),
    ("Department of Elementary School Education", [], "department"),
    ("Department of Health Policy and Health Services Administration", [], "department"),
    ("Master of Finance", ["master's degree"], "program"), ("Finance", [], "department"),
    ("Department of Information Technology", [], "department"), ("Research Administration and Compliance", [], "department"),
    ("Knight-Hennessy Scholars", ["academic institution"], "other"),
    ("School of Public Safety", [], "school"), ("Stanford Law School", ["law school"], "school"),
])
def test_real_units_stay(name, p31, unit_type):
    assert out(name, p31, unit_type) is None


def test_a_continuing_education_unit_with_departments_or_programs_stays():
    assert out("Division of Continuing Education", [], "other", has_academic_children=True) is None


# ── clinics, at every university ────────────────────────────────────────

@pytest.mark.parametrize("name,p31,unit_type,website", [
    ("Employment Law Clinic", [], "program", None),
    ("Death Penalty Clinic", ["legal clinic"], "program", None),
    ("Jenner & Block Supreme Court and Appellate Clinic", [], "program", None),
    ("Transactional Law Clinics Program", [], "program", None),
    ("Main Street Legal Services", [], "program", None),
    ("EXerT Clinic", ["clinic"], "other", None),
    ("Brooklyn College Health Clinic", ["free clinic"], "other", None),
    ("Brooklyn College Health Clinic", ["free clinic"], "school", None),
    ("Student Health Clinic", [], "other", None), ("Speech and Hearing Clinic", [], "other", None),
    ("University of Chicago Hospitals and Clinics", ["division"], "other", None),
    ("Clinical Programs", [], "program", "https://www.law.nyu.edu/academics/clinics"),
])
def test_clinics_are_out(name, p31, unit_type, website):
    why = out(name, p31, unit_type, website=website)
    assert why and "clinic" in why and "Decided, 2026-12-11" in why and "to confirm" not in why


@pytest.mark.parametrize("name,unit_type", [
    ("Clinical Psychology", "program"), ("Clinical Psychology (Ph.D.)", "program"), ("Clinical Nursing", "program"),
    ("Clinical Nursing", "department"), ("Clinical Laboratory Science", "program"),
    ("Department of Clinical Laboratory Sciences", "department"), ("Department of Clinical Pharmacy", "department"),
    ("Doctorate in Clinical Social Work (DSW) Program", "program"), ("PhD in Clinical Pharmacy Translational Science", "program"),
    ("Committee on Clinical and Translational Science", "program"), ("Clinical Pastoral Education (CPE)", "program"),
    ("Health and Clinical Sciences", "department"), ("Section of Hospital Dentistry", "department"),
    ("Cleveland Clinic Lerner College of Medicine", "school"), ("Department of Clinics and Surgery", "department"),
    ("Master of Science in Clinic Management", "program"), ("Clinic Management", "program"),
    ("Department of Health Policy and Health Services Administration", "department"),
])
def test_a_program_or_department_with_clinical_in_its_name_stays(name, unit_type):
    assert out(name, [], unit_type) is None


def test_a_degree_program_on_a_clinics_page_stays():
    assert out("Master of Clinical Law", [], "program", website="https://x.edu/clinics/mcl") is None
    assert out("Clinical Nursing", ["degree program"], "program", website="https://x.edu/clinics/") is None


def test_a_kept_unit_the_reviewer_is_unsure_of_is_flagged():
    row = {"university_qid": "Q1", "parent": "Honors", "name": "Science Forward", "reason": "unclear"}
    flag = lambda d, rec: mr.flagged_by_list([{**row, "decision": d, "recommendation": rec}], "Q1", "Honors", "Science Forward")
    assert "a person decides" in flag("strike", "unsure") and flag("flag", "")
    assert flag("strike", "exclude") is None and flag("approve", "unsure") is None and flag("", "unsure") is None


# ── endowed positions (Stanford) ─────────────────────────────────────────

def test_the_furniture_chair_and_other_positions_count_as_endowed_positions():
    for q in ("Q1363750", "Q15026", "Q1569495", "Q30587619", "Q723682", "Q4182948"):
        assert "rule 7" in out("Himalaya Foundation Faculty Scholar", [], "school", [q])
        assert mr.scope("Himalaya Foundation Faculty Scholar", [q])[0] == "no"
    assert out("School of Medicine", ["medical school"], "school", ["Q494230"]) is None


# ── typing: the parent's name does not give the type ─────────────────────

def test_the_parents_name_is_ignored_when_reading_the_type(monkeypatch):
    plant = {"label": "Brooklyn College Heating Plant", "P31": [{"label": "heat-only boiler station"}]}
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    assert hf.classify_snapshot_unit(plant, ("Brooklyn College",))[0] == "other"
    assert hf.classify_snapshot_unit({"label": "Archives, City College of New York", "P31": []},
                                     ("The City College of New York",))[0] == "other"
    assert hf.classify_snapshot_unit({"label": "Hunter College School of Education", "P31": []}, ("Hunter College",))[0] == "school"
    monkeypatch.setattr(hf, "APPLY_RULES", False)
    assert hf.classify_snapshot_unit(plant, ("Brooklyn College",))[0] == "school"      # unchanged without the rules


@pytest.mark.parametrize("label,parent,want", [
    ("Columbia College", "Columbia College", "Columbia College"),                 # nothing would be left
    ("Columbia College of Physicians and Surgeons", "Columbia College", "Columbia College of Physicians and Surgeons"),
    ("Brooklyn College Health Clinic", "Brooklyn College", "Health Clinic"),
    ("New York University School of Law", "New York University", "School of Law"),
    ("School of Art", "", "School of Art"),
])
def test_strip_parent_name(label, parent, want):
    assert mr.strip_parent_name(label, parent) == want


# ── the exclusion list ───────────────────────────────────────────────────

def test_only_approved_rows_of_the_exclusion_list_count():
    row = {"university_qid": "Q1", "parent": "School of Law", "name": "College Now", "reason": "not a degree"}
    assert mr.excluded_by_list([{**row, "decision": "approve"}], "Q1", "School of Law", "College now")
    for d in ("", "strike", "maybe"):
        assert mr.excluded_by_list([{**row, "decision": d}], "Q1", "School of Law", "College Now") is None
    assert mr.excluded_by_list([{**row, "decision": "approve"}], "Q1", "School of Art", "College Now") is None
    assert mr.excluded_by_list([{**row, "decision": "approve"}], "Q2", "School of Law", "College Now") is None


def test_every_row_of_the_committed_list_has_a_reason():
    rows = hf.load_exclusions()
    assert rows
    for r in rows:
        assert r["reason"] and r["name"] and r["parent"] and r["university_qid"]
        assert r["decision"].strip().lower() in ("", "approve", "strike", "flag")


# ── the build ────────────────────────────────────────────────────────────

@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    monkeypatch.setattr(hf, "EXCLUSIONS_FILE", tmp_path / "exclusions.csv")
    return World(tmp_path, monkeypatch)


def test_the_build_leaves_the_units_out_with_the_reason(world, tmp_path):
    world.snap = make_snapshot([snap_unit("Q60", "Faculty Scholar in Testing", ["chair"], [("Q1", "P749")])])
    world.snap["units"]["Q60"]["P31"][0]["qid"] = "Q15026"
    world.answers["Q10"] += [llm("Division of Enrollment Management", "other"), llm("College Now", "program"),
                             llm("Division of Engineering and Applied Science", "other")]
    with (tmp_path / "exclusions.csv").open("w", newline="") as f:
        csv.writer(f).writerows([["decision", "university_qid", "parent", "name", "reason"],
                                 ["approve", "Q1", "School of Law", "College Now", "not a degree"]])
    doc, _, _ = world.run()
    names, left = by_name(doc), {l["name"]: l["reason"] for l in doc["left_out"]}
    for n, why in (("Division of Enrollment Management", "administrative"), ("College Now", "exclusion list"),
                   ("Faculty Scholar in Testing", "rule 7")):
        assert n not in names and why in left[n]
    assert "Division of Engineering and Applied Science" in names
    assert "Q60" not in world.asked                       # never looked up


def node(key, name, parents, website=None, source=None, qid=None, t="department", origin="llm"):
    return {"key": key, "name": name, "parent_keys": parents, "website": website, "source_url": source, "qid": qid,
            "unit_type": t, "origin": origin, "aliases": [], "flags": [], "llm_call_ids": [], "level": 2}


def test_copies_of_one_unit_are_merged_and_real_twins_are_kept():
    same = [node("a", "Accounting", ["s"], "https://x.edu/acc"), node("b", "Accounting", ["s"], "https://www.x.edu/acc/")]
    kept, merged = hf.merge_same_name(same)
    assert [n["key"] for n in kept] == ["a"] and kept[0]["absorbed_names"] == ["Accounting"] and merged[0]["key"] == "b"
    for x, y in [
        (node("a", "Graduate Program", ["s"], "https://x.edu/1"), node("b", "Graduate Program", ["s"], "https://x.edu/2")),
        (node("a", "Economics", ["s"], "https://x.edu/e"), node("b", "Economics", ["t"], "https://x.edu/e")),
        (node("a", "Department of History", ["s"], "https://x.edu/h"), node("b", "History", ["s"], t="program")),
        (node("a", "Theatre (PhD)", ["s"], t="program"), node("b", "Theatre (MFA)", ["s"], t="program")),
        (node("a", "Engineering Management", ["s"]), node("b", "Management Engineering", ["s"])),
        (node("a", "School of Arts", ["s"], t="school"), node("b", "College of Arts", ["s"], t="school")),
    ]:
        assert len(hf.merge_same_name([x, y])[0]) == 2


@pytest.mark.parametrize("a,b,kw", [
    ("Chemistry", "Department of Chemistry", {}),
    ("Archaeology", "Archaeology Program", {"t": "program"}),
    ("Department of Orthodontics and Pediatric Dentistry (OPD)", "Orthodontics & Pediatric Dentistry", {}),
    ("Test University Department of History", "Department of History", {}),
])
def test_two_spellings_of_one_unit_are_merged(a, b, kw):
    kept, _ = hf.merge_same_name([node("a", a, ["s"], **kw), node("b", b, ["s"], **kw)], "Test University")
    assert len(kept) == 1


def test_a_department_and_a_program_on_one_website_are_one_department():
    kept, _ = hf.merge_same_name([node("a", "Fine Arts", ["s"], "https://x.edu/fa", t="program"),
                                  node("b", "Department of Fine Arts", ["s"], "https://x.edu/fa")])
    assert len(kept) == 1 and kept[0]["unit_type"] == "department"


def test_two_merged_schools_bring_their_children_together():
    s1 = node("s1", "Social Sciences Division", ["root"], "https://ss.edu", t="school")
    s2 = node("s2", "Division of the Social Sciences", ["root"], "https://ss.edu/", t="school")
    kids = [node("a", "Committee on Education", ["s1"], t="program"), node("b", "Committee on Education", ["s2"], t="program")]
    kept, merged = hf.merge_same_name([s1, s2, *kids])
    assert [n["key"] for n in kept] == ["s1", "a"] and kept[1]["parent_keys"] == ["s1"] and len(merged) == 2


def test_a_second_wikidata_item_is_recorded_not_lost():
    kept, _ = hf.merge_same_name([node("a", "Music", ["s"], qid="Q1"), node("b", "Music", ["s"], qid="Q2", origin="snapshot")])
    assert len(kept) == 1 and kept[0]["qid"] == "Q1" and kept[0]["wikidata_duplicates"] == ["Q2"]


def test_the_register_follows_children_of_a_merged_school():
    units = [unit("s1", "Social Sciences Division", "root"), unit("s2", "Division of the Social Sciences", "root"),
             unit("k", "Committee on Education", "s2")]
    ids, _, reg = first_run(units)
    after = [{**unit("s1", "Social Sciences Division", "root", aliases=["Division of the Social Sciences"]),
              "absorbed_names": ["Division of the Social Sciences"]}, unit("k", "Committee on Education", "s1")]
    ids2, _, reg2 = nr.assign_ids(reg, after, "r2")
    assert ids2["s1"] == ids["s1"] and ids2["k"] == ids["k"] and reg2["merged"][ids["s2"]] == ids["s1"]


def test_the_copy_with_a_qid_survives():
    kept, _ = hf.merge_same_name([node("a", "Art", ["s"], source="https://x.edu/l"),
                                  node("b", "Art", ["s"], source="https://x.edu/l", qid="Q5")])
    assert [n["key"] for n in kept] == ["b"]


# ── the id register ──────────────────────────────────────────────────────

def test_merged_copies_keep_the_oldest_id_and_the_others_point_to_it():
    school = unit("s", "School of X")
    copies = [school, unit("a", "Accounting", "s", source_url="https://x.edu/list"),
              unit("b", "Accounting", "s", source_url="https://x.edu/list")]
    ids, _, reg = first_run(copies)
    assert ids["a"] != ids["b"]
    one = [school, {**unit("a", "Accounting", "s", source_url="https://x.edu/list"), "absorbed_names": ["Accounting"]}]
    ids2, _, reg2 = nr.assign_ids(reg, one, "r2")
    assert ids2["a"] == min(ids["a"], ids["b"])
    assert reg2["merged"][max(ids["a"], ids["b"])] == ids2["a"]
    # Without the merge this run made, two old entries still mean a new id and a flag.
    ids3, flags3, _ = nr.assign_ids(reg, [school, unit("a", "Accounting", "s", source_url="https://x.edu/list")], "r2")
    assert ids3["a"] not in (ids["a"], ids["b"]) and flags3["a"]


# ── the preview, and the command ─────────────────────────────────────────

def test_the_preview_lists_the_same_units_as_the_build(world):
    world.answers["Q10"] += [llm("Division of Enrollment Management", "other")]
    hf.APPLY_RULES = False
    before, _, _ = world.run()
    hf.APPLY_RULES = True
    rows = preview(before, world.snap, [])
    assert [(r["action"], r["name"]) for r in rows] == [("remove", "Division of Enrollment Management")]


def test_live_register_needs_replay(monkeypatch):
    monkeypatch.setattr("sys.argv", ["x", "discover", "Q1", "--depth", "2", "--live-register"])
    with pytest.raises(SystemExit) as e:
        cli.run_cli()
    assert "--live-register needs --replay" in str(e.value)


@pytest.mark.parametrize("qid_entry", ["a", "b", "w"])
def test_children_keep_their_ids_when_merged_schools_are_found_by_qid(qid_entry):
    # Chicago, 2026-12-11: three entries for one division, one with the QID. The survivor took the
    # QID, the other two entries were not retired, and 43 children got new ids.
    names = {"a": "Biological Sciences Division", "b": "Division of the Biological Sciences", "w": "Biosciences"}
    units = [unit(k, n, "root", qid="Q113172796" if k == qid_entry else None) for k, n in names.items()]
    units += [unit("k1", "Department of Medicine", "a"), unit("k2", "Department of Medicine", "b")]
    ids, _, reg = first_run(units)
    others = [n for k, n in names.items() if k != "a"]
    after = [{**unit("a", names["a"], "root", qid="Q113172796", aliases=others), "absorbed_names": others},
             {**unit("k1", "Department of Medicine", "a"), "absorbed_names": ["Department of Medicine"]}]
    ids2, _, reg2 = nr.assign_ids(reg, after, "r2")
    assert ids2["a"] == ids[qid_entry] and ids2["k1"] == ids["k1"]
    assert reg2["merged"][ids["k2"]] == ids["k1"]
    ids3, _, reg3 = nr.assign_ids(reg2, after, "r3")          # and a third run changes nothing
    assert ids3 == ids2 and reg3["merged"] == reg2["merged"]


def test_ids_given_by_the_faulty_run_fold_back_into_the_oldest():
    units = [unit("a", "Social Sciences Division", "root"), unit("k1", "Committee on Education", "a"),
             unit("k2", "Committee on Education", "a"), unit("k3", "Committee on Education", "a")]
    ids, _, reg = first_run(units)
    after = [units[0], {**unit("k1", "Committee on Education", "a"), "absorbed_names": ["Committee on Education"]}]
    ids2, _, reg2 = nr.assign_ids(reg, after, "r2")
    assert ids2["k1"] == min(ids["k1"], ids["k2"], ids["k3"]) and len(reg2["merged"]) == 2


def test_one_name_with_an_unknown_type_is_one_unit_but_a_department_and_a_program_are_two():
    kept, _ = hf.merge_same_name([node("a", "Committee on Education", ["s"], t="program"), node("b", "Committee on Education", ["s"], t="other")])
    assert len(kept) == 1 and kept[0]["unit_type"] == "program"
    kept, _ = hf.merge_same_name([node("a", "History", ["s"], source="https://x.edu/l", t="program"), node("b", "History", ["s"], source="https://x.edu/l")])
    assert len(kept) == 1
    kept, _ = hf.merge_same_name([node("a", "Department of History", ["s"]), node("b", "History", ["s"], t="program")])
    assert len(kept) == 2
