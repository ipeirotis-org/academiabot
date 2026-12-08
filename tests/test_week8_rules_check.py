"""Week 8 check of the 97 uncertain NYU nodes, on a made-up saved file (no real files)."""
from wikidata_discover import hierarchy_file as hf
from wikidata_discover.scripts import week8_rules_check as w

FLAG = "same QID {} as another unit of this tree; QID removed until a person decides"


def node(nid, name, parents, level=2, qid=None, website=None, source=None, unit_type="department",
         alignment="uncertain", origin="llm"):
    return {"node_id": nid, "name": name, "parent_ids": parents, "level": level, "unit_type": unit_type,
            "origin": origin, "qid": None if alignment == "uncertain" else qid, "website": website,
            "source_url": source, "alignment": alignment, "in_scope": "yes",
            "flags": [FLAG.format(qid)] if alignment == "uncertain" else [], "parents_shown": []}


def saved_file():
    return {"run_id": w.RUN_ID, "university_qid": "Q1", "nodes": [
        node("root", "Test University", [], 0, "Q1", unit_type="university", alignment="root", origin="snapshot"),
        node("cas", "College", ["root"], 1, "Q2", unit_type="school", alignment="linked"),
        node("gsas", "Graduate School", ["root"], 1, "Q3", unit_type="school", alignment="linked"),
        node("eng", "School of Engineering", ["root"], 1, "Q4", unit_type="school", alignment="linked"),
        node("a1", "Department of Physics", ["cas"], qid="Q10", website="https://u.edu/physics"),
        node("a2", "Department of Physics", ["gsas"], qid="Q10", website="https://u.edu/physics/"),
        node("m1", "Department of Mathematics", ["cas"], qid="Q11", website="https://u.edu/math"),
        node("m2", "Department of Mathematics", ["eng"], qid="Q11", website="https://eng.u.edu/math"),
        node("c1", "Center for Maps", ["cas"], qid="Q12", website="https://u.edu/maps", unit_type="center"),
        node("c2", "Center for Maps", ["gsas"], qid="Q12", website="https://u.edu/maps", unit_type="center"),
    ]}


def snapshot():
    def unit(q, parents):
        return {"qid": q, "label": q, "P31": [], "parents": [{"parent": p, "prop": "P749"} for p in parents]}
    units = {q: unit(q, ps) for q, ps in {"Q1": [], "Q2": ["Q1"], "Q3": ["Q1"], "Q4": ["Q1"], "Q10": ["Q2"],
                                           "Q11": ["Q2"], "Q12": []}.items()}
    links = [{"child": q, "parent": p["parent"], "prop": "P749"} for q, u in units.items() for p in u["parents"]]
    return {"university_qid": "Q1", "units": units, "links": links}


def test_rows_say_resolved_left_out_or_still_flagged_with_the_reason(monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    rows = {r["node_id"]: r for r in w.check(saved_file(), snapshot())}
    assert set(rows) == {"a1", "a2", "m1", "m2", "c1", "c2"}
    # Physics: same website under two parents -> one node with both parents, QID back
    assert rows["a1"]["outcome"] == rows["a2"]["outcome"] == "resolved"
    assert "College" in rows["a1"]["detail"] and "Graduate School" in rows["a1"]["detail"]
    assert rows["a1"]["new_alignment"] == "orphan"            # P749 to the Graduate School is missing
    # Mathematics: different websites -> stays separate and flagged (Q1)
    assert rows["m1"]["outcome"] == rows["m2"]["outcome"] == "still flagged"
    assert "no shared website or source page" in rows["m2"]["detail"]
    # a center is left out (Q6)
    assert rows["c1"]["outcome"] == "left out" and "Q6" in rows["c1"]["detail"]
