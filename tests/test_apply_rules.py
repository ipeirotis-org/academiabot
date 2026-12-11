"""Week 8: discover --apply-rules runs modeling_rules.py inside the hierarchy build."""
import pytest

from wikidata_discover import hierarchy_file as hf
from wikidata_discover.modeling_rules import HELD
from wikidata_discover import modeling_rules as mr
from tests.test_hierarchy_file import World, by_name, llm, snap_unit


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.answers["Q1"] += [llm("Office of the Registrar", "other"), llm("Center for Old Maps", "center"),
                        llm("Library School"), llm("Test University", "school")]
    return w


def test_without_the_flag_nothing_changes(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", False)
    doc, _, s = world.run()
    assert "Office of the Registrar" in by_name(doc) and "modeling_rules" not in s


def test_offices_and_the_university_itself_are_left_out_with_the_reason(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, s = world.run()
    names = by_name(doc)
    assert "Office of the Registrar" not in names
    reasons = {l["name"]: l["reason"] for l in doc["left_out"]}
    assert "office" in reasons["Office of the Registrar"] and "9.2" in reasons["Test University"]
    assert s["modeling_rules"]["left_out"] >= 2


def test_a_school_whose_name_has_an_out_of_scope_word_is_kept_and_flagged(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, _ = world.run()
    lib = by_name(doc)["Library School"]
    assert any(f.startswith("check:") for f in lib["flags"])


def test_q6_a_center_is_left_out_decided_with_panos(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, s = world.run()
    assert "Center for Old Maps" not in by_name(doc)
    why = {l["name"]: l["reason"] for l in doc["left_out"]}["Center for Old Maps"]
    assert "Q6" in why and "Decided with Panos, 2026-12-08" in why and "to confirm" not in why
    assert s["modeling_rules"]["left_out_center"] >= 1


def test_q6_an_institute_typed_school_or_department_stays_with_a_flag(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    world.answers["Q1"].append(llm("Institute of Fine Arts", "school"))
    doc, _, _ = world.run()
    ifa = by_name(doc)["Institute of Fine Arts"]
    assert any(f.startswith("check:") and "Q6" in f for f in ifa["flags"])


def test_q6_a_center_with_departments_under_it_is_kept():
    tree = {"snapshot": {"units": {}}, "left_out": [], "merged": [], "nodes": [
        {"key": "root", "is_root": True, "name": "Test University", "unit_type": "university", "parent_keys": [],
         "flags": [], "qid": "Q1"},
        {"key": "c", "name": "Center for Data Science", "unit_type": "center", "parent_keys": ["root"], "flags": []},
        {"key": "d", "name": "Department of Data", "unit_type": "department", "parent_keys": ["c"], "flags": []}]}
    mr.apply_to_tree(tree, "Q1")
    assert {n["key"] for n in tree["nodes"]} == {"root", "c", "d"}
    assert any("kept" in f for f in tree["nodes"][1]["flags"])


def test_q2_q3_parent_links_are_normal_rank_without_qualifiers_and_campus_links_optional(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, _ = world.run()
    shanghai = by_name(doc)["TU Shanghai"]
    assert [l["kind"] for l in shanghai["parent_links"]] == ["joint_same_university", "other_university"]
    assert all(l["rank"] == "normal" and l["qualifiers"] == {} for l in shanghai["parent_links"])
    assert all(l.get("optional") for l in shanghai["parent_links"])       # a campus (Q6)
    law = by_name(doc)["School of Law"]
    assert law["parent_links"][0]["kind"] == "single" and law["parent_links"][0]["rank"] == "normal"
    assert "optional" not in law["parent_links"][0]
    assert not any(HELD in f for n in doc["nodes"] for f in n["flags"])


def _same_qid_world(world, music_site, art_site):
    """Department of Piano under Music and under Art; both fit one snapshot item Q30."""
    world.snap["units"]["Q30"] = snap_unit("Q30", "Test University Department of Piano", ["academic department"],
                                           [("Q11", "P361")], depth=2)
    world.snap["links"].append({"child": "Q30", "parent": "Q11", "prop": "P361", "rank": "normal",
                                "statement_id": "Q30-Q11", "statement_on": "Q30", "qualifiers": {},
                                "parent_in_tree": True})
    world.answers["Q11"].append(llm("Department of Piano", "department", website=art_site,
                                    source_url="https://art.tu.edu/departments"))
    world.answers["School of Music"] = [llm("Department of Piano", "department", website=music_site,
                                            source_url="https://music.tu.edu/departments")]


def _align_piano_to_q30(monkeypatch):
    real = hf.build_level

    def build_level(*a, **k):
        out = real(*a, **k)
        for n in out:
            if n["name"] == "Department of Piano":
                n["qid"], n["origin"] = "Q30", "llm and search"
        return out
    monkeypatch.setattr(hf, "build_level", build_level)


def test_q1_units_on_one_qid_with_the_same_website_become_one_node_with_both_parents(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    _same_qid_world(world, "https://tu.edu/piano", "https://tu.edu/piano/")
    _align_piano_to_q30(monkeypatch)
    doc, _, s = world.run()
    pianos = [n for n in doc["nodes"] if n["name"] == "Department of Piano"]
    assert len(pianos) == 1 and pianos[0]["qid"] == "Q30"
    names = {p["name"] for p in pianos[0]["parents_shown"]}
    assert names == {"School of Art", "School of Music"}
    assert any(m["reason"] and "(Q1)" in m["reason"] for m in doc["merged"])
    # each parent link keeps its own source page as evidence
    assert any(e["fact"] == "parent link" and e["url"] == "https://music.tu.edu/departments"
               for e in pianos[0]["evidence"])
    assert s["modeling_rules"]["q1_merged"] == 1


def test_q1_units_on_one_qid_with_different_evidence_stay_apart_and_flagged(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    _same_qid_world(world, "https://music.tu.edu/piano", "https://art.tu.edu/piano")
    _align_piano_to_q30(monkeypatch)
    doc, _, s = world.run()
    pianos = [n for n in doc["nodes"] if n["name"] == "Department of Piano"]
    assert len(pianos) == 2 and all(n["qid"] is None and n["alignment"] == "uncertain" for n in pianos)
    assert all(any("no shared website or source page" in f for f in n["flags"]) for n in pianos)
    assert s["modeling_rules"]["q1_kept_apart"] == 2


def test_without_the_flag_two_llm_units_on_one_qid_both_lose_it(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", False)
    _same_qid_world(world, "https://tu.edu/piano", "https://tu.edu/piano")
    _align_piano_to_q30(monkeypatch)
    doc, _, _ = world.run()
    assert [n["qid"] for n in doc["nodes"] if n["name"] == "Department of Piano"] == [None, None]


def _attached_world(world, page_text):
    """Wikidata has 'Test University Department of Torts' with P749 to the university only; the
    LLM names 'Department of Torts' under the School of Law."""
    world.snap["units"]["Q40"] = snap_unit("Q40", "Test University Department of Torts", ["academic department"],
                                           [("Q1", "P749")])
    world.snap["links"].append({"child": "Q40", "parent": "Q1", "prop": "P749", "rank": "normal",
                                "statement_id": "Q40-Q1", "statement_on": "Q40", "qualifiers": {},
                                "parent_in_tree": True})
    world.answers["Q10"] = [llm("Department of Torts", "department", source_url="https://law.tu.edu/departments")]
    world.page_texts = {"https://law.tu.edu/departments": page_text,
                        "https://tu.edu/units": "Schools: School of Law, School of Art"}


def _align_torts_to_q40(monkeypatch):
    real = hf.build_level

    def build_level(*a, **k):
        out = real(*a, **k)
        for n in out:
            if n["name"] == "Department of Torts" and n["origin"] == "llm":
                n["qid"], n["origin"] = "Q40", "llm and search"
        return out
    monkeypatch.setattr(hf, "build_level", build_level)


def test_q4_department_attached_to_the_university_gets_a_school_link_only_with_a_school_page(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    _attached_world(world, "Departments of the School of Law: Department of Torts")
    _align_torts_to_q40(monkeypatch)
    doc, _, s = world.run()
    torts = by_name(doc)["Department of Torts"]
    assert torts["qid"] == "Q40" and [p["name"] for p in torts["parents_shown"]] == ["School of Law"]
    assert any(f.startswith("propose P749 to School of Law") and "keep the existing P749" in f for f in torts["flags"])
    link = torts["parent_links"][0]
    assert link["p749"] == "missing" and "lists 'Department of Torts'" in link["evidence"]
    assert torts["alignment"] == "orphan" and s["modeling_rules"]["q4_proposed"] == 1


def test_q4_without_a_page_that_ties_it_to_the_school_nothing_is_proposed(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    _attached_world(world, "Welcome to our news page")
    _align_torts_to_q40(monkeypatch)
    doc, _, s = world.run()
    torts = by_name(doc)["Department of Torts"]
    assert any(f.startswith("check:") and "no P749 to the school is proposed" in f for f in torts["flags"])
    assert "evidence" not in torts["parent_links"][0] and s["modeling_rules"]["q4_checked"] >= 1


def test_q6_extended_observatory_shop_and_service_center_unit_are_left_out(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    world.answers["Q1"] += [llm("Palomar Observatory", "other"), llm("Glass Shop", "other"),
                            llm("Mass Spectrometry", "other", source_url="https://tu.edu/research/service-centers"),
                            llm("Mass Spectrometry Program", "program", source_url="https://tu.edu/research/service-centers")]
    doc, _, s = world.run()
    names = by_name(doc)
    for gone in ("Palomar Observatory", "Glass Shop", "Mass Spectrometry"):
        assert gone not in names
    assert "Mass Spectrometry Program" in names                 # a program on that page stays
    why = {l["name"]: l["reason"] for l in doc["left_out"]}
    assert "by its page" in why["Mass Spectrometry"] and "Decided with Panos, 2026-12-08" in why["Glass Shop"]
    assert s["modeling_rules"]["left_out_facility"] == 3
