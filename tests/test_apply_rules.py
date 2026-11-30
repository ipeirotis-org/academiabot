"""Week 8: discover --apply-rules runs modeling_rules.py inside the hierarchy build."""
import pytest

from wikidata_discover import hierarchy_file as hf
from wikidata_discover.modeling_rules import HELD
from tests.test_hierarchy_file import World, by_name, llm


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.answers["Q1"] += [llm("Office of the Registrar", "other"), llm("Center for Old Maps", "center"),
                        llm("School of Library Science"), llm("Test University", "school")]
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
    lib = by_name(doc)["School of Library Science"]
    assert any(f.startswith("check:") for f in lib["flags"])


def test_a_center_is_held_for_a_person(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, _ = world.run()
    c = by_name(doc)["Center for Old Maps"]
    assert c["in_scope"] == "check" and any(f.startswith(HELD) for f in c["flags"])


def test_parent_links_take_rank_and_qualifiers_from_the_rules_table(world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, _ = world.run()
    shanghai = by_name(doc)["TU Shanghai"]
    assert [l["kind"] for l in shanghai["parent_links"]] == ["joint_same_university", "other_university"]
    assert all(l["rank"] == HELD for l in shanghai["parent_links"])
    law = by_name(doc)["School of Law"]
    assert law["parent_links"][0]["kind"] == "single"
