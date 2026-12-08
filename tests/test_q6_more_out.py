"""Q6 extended (2026-12-08, MIT run): athletics programs and sports teams, places, courses
that are not degree programs, and governing boards are left out with --apply-rules, before
level 2, so a unit left out is never looked up. MIT cases with their real labels and P31."""
import pytest

from wikidata_discover import hierarchy_file as hf
from wikidata_discover import modeling_rules as mr
from tests.test_hierarchy_file import World, by_name, llm, make_snapshot, snap_unit

out = mr.more_out_of_scope


# ── the pure rule, MIT cases ─────────────────────────────────────────────

@pytest.mark.parametrize("name,p31,kind", [
    ("MIT Engineers", ["university and college sports club"], "athletics"),
    ("MIT Engineers football", ["American football team", "college sports team"], "athletics"),
    ("MIT Engineers men's ice hockey", ["college sports team", "ice hockey team"], "athletics"),
    ("Infinite Corridor", ["corridor", "geographic location"], "a place"),
    ("Killian Court", ["courtyard"], "a place"),
    ("MIT Bootcamps", ["course"], "a course"),
    ("Introduction to Brain-Computer Interfaces (Wikiversity course)", ["science project", "written work"], "a course"),
    ("MIT Corporation", ["board of directors", "organization"], "governing board"),
    ("Board of Trustees", [], "governing board"),
])
def test_mit_cases_are_out_and_marked_decided_with_panos(name, p31, kind):
    why = out(name, p31)
    assert why and kind in why
    assert "Decided with Panos, 2026-12-08" in why and "to confirm" not in why


@pytest.mark.parametrize("name,p31,unit_type", [
    ("Athletic Training", ["degree program"], "program"),
    ("Athletic Training Program", [], "program"),
    ("Department of Physical Education", ["academic department"], "department"),
    ("Department of Athletics", [], "department"),
    ("MIT-WHOI Joint Program", ["doctoral program"], "program"),
    ("School of Engineering", ["faculty"], "school"),
    ("Department of Biology", ["academic department", "organization"], "department"),
    ("Harvard–MIT Division of Health Sciences and Technology", ["medical school", "doctoral program"], "school"),
    ("Course 6", ["academic department"], "department"),
])
def test_real_units_are_not_caught(name, p31, unit_type):
    assert out(name, p31, unit_type) is None


@pytest.mark.parametrize("name,p31,unit_type,is_campus", [
    ("NYU Abu Dhabi", ["geographic location"], "campus", False),        # typed campus
    ("Test University Downtown Campus", ["geographic location"], "other", False),   # named campus
    ("NYU Florence", ["geographic location", "plaza"], "other", True),  # a study-away site
    ("Villa La Pietra", ["university campus", "courtyard"], "other", False),         # P31 says campus
])
def test_a_campus_is_never_caught_by_the_places_rule(name, p31, unit_type, is_campus):
    assert out(name, p31, unit_type, is_campus) is None


def test_a_generic_location_p31_with_an_academic_p31_is_not_a_place():
    assert out("Center Campus Quad Department", ["geographic location", "academic department"]) is None


# ── typing (classify_snapshot_unit) ─────────────────────────────────────

def test_whoi_doctoral_program_is_typed_program_with_rules_only(monkeypatch):
    whoi = {"label": "MIT-WHOI Joint Program", "P31": [{"label": "doctoral program"}]}
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    assert hf.classify_snapshot_unit(whoi)[:2] == ("program", "yes")
    hst = {"label": "Harvard–MIT Division of Health Sciences and Technology",
           "P31": [{"label": "medical school"}, {"label": "doctoral program"}]}
    assert hf.classify_snapshot_unit(hst)[0] == "school"
    monkeypatch.setattr(hf, "APPLY_RULES", False)
    assert hf.classify_snapshot_unit(whoi)[:2] == ("other", "check")       # unchanged without the flag


# ── the build: left out before level 2 ───────────────────────────────────

MIT_LIKE = (
    snap_unit("Q50", "TU Engineers", ["university and college sports club"], [("Q1", "P361")]),
    snap_unit("Q51", "TU Engineers football", ["American football team", "college sports team"],
              [("Q50", "P361")], depth=2),
    snap_unit("Q52", "Infinite Corridor", ["corridor", "geographic location"], [("Q1", "P361")]),
    snap_unit("Q53", "Killian Court", ["courtyard"], [("Q1", "P361")]),
    snap_unit("Q54", "TU Bootcamps", ["course"], [("Q1", "P361")]),
    snap_unit("Q55", "Introduction to Maps (Wikiversity course)", ["science project", "written work"], [("Q1", "P361")]),
    snap_unit("Q56", "TU Corporation", ["board of directors", "organization"], [("Q1", "P361")]),
    snap_unit("Q57", "TU-WHOI Joint Program", ["doctoral program"], [("Q1", "P361")]),
    snap_unit("Q58", "Department of Physical Education", ["academic department"], [("Q1", "P361")]),
    snap_unit("Q59", "Athletic Training", ["degree program"], [("Q1", "P361")]),
    snap_unit("Q60", "TU Florence Piazza", ["plaza", "geographic location"], [("Q1", "P361")]),
)
OUT_NAMES = ("TU Engineers", "Infinite Corridor", "Killian Court", "TU Bootcamps",
             "Introduction to Maps (Wikiversity course)", "TU Corporation")


@pytest.fixture
def mit_world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.snap = make_snapshot(MIT_LIKE)
    w.study_away = {"Q1": {"qids": ["Q60"], "sites": ["TU Florence"]}}
    w.answers["Q50"] = [llm(f"Men's Sport {i}", "other") for i in range(3)]
    return w


def test_with_rules_the_mit_cases_are_left_out_and_tu_engineers_is_never_looked_up(mit_world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, s = mit_world.run()
    names = by_name(doc)
    for n in OUT_NAMES:
        assert n not in names
    assert "Q50" not in mit_world.asked                                    # no level 2 lookup
    assert not any(n.startswith("Men's Sport") for n in names)
    reasons = {l["name"]: l["reason"] for l in doc["left_out"]}
    for n in OUT_NAMES:
        assert "Decided with Panos, 2026-12-08" in reasons[n] and "to confirm" not in reasons[n]
    assert "athletics" in reasons["TU Engineers"] and "a place" in reasons["Killian Court"]
    assert s["modeling_rules"]["left_out_q6_more"] == len(OUT_NAMES)


def test_with_rules_real_units_and_a_study_away_site_stay(mit_world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    doc, _, _ = mit_world.run()
    names = by_name(doc)
    assert names["TU-WHOI Joint Program"]["unit_type"] == "program"
    assert names["TU-WHOI Joint Program"]["in_scope"] == "yes"
    assert names["Department of Physical Education"]["unit_type"] == "department"
    assert names["Athletic Training"]["unit_type"] == "program"
    assert "TU Florence Piazza" in names                                  # a study-away site, not a place


def test_an_llm_named_athletics_program_is_left_out_by_name(mit_world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    mit_world.answers["Q1"].append(llm("Department of Athletics", "school"))
    mit_world.answers["Q1"].append(llm("Intercollegiate Athletics", "school"))
    doc, _, _ = mit_world.run()
    names = by_name(doc)
    assert "Intercollegiate Athletics" not in names and "Intercollegiate Athletics" not in mit_world.asked
    assert "Department of Athletics" in names                              # the name says department


def test_without_rules_nothing_changes(mit_world, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", False)
    doc, _, s = mit_world.run()
    names = by_name(doc)
    assert names["TU Engineers"]["unit_type"] == "school" and "Q50" in mit_world.asked
    assert "Killian Court" in names and "modeling_rules" not in s


def test_left_out_q6_more_counts_the_new_and_the_old_wording():
    new = mr.more_out_of_scope("Board of Trustees")
    old = "out of scope: governing board (rule 1, Q6; interpreted from Panos's answer (Q6), to confirm)"
    assert new and "Decided with Panos, 2026-12-08" in new
    root = {"key": "Q1", "name": "Uni", "is_root": True, "level": 0, "qid": "Q1", "unit_type": "university",
            "parent_keys": [], "flags": []}
    tree = {"nodes": [root], "left_out": [{"name": "A", "reason": new}, {"name": "B", "reason": old},
                                      {"name": "C", "reason": "out of scope: office (rule 6)"}]}
    assert mr.apply_to_tree(tree, "Q1")["left_out_q6_more"] == 2
