"""Week 7 oddities check: the parts that do not need the real NYU files."""
from wikidata_discover.scripts import week7_oddities as w


def test_removed_qid_reads_the_week6_flag():
    n = {"qid": None, "flags": ["same QID Q594306 as another unit of this tree; QID removed until a person decides"]}
    assert w.removed_qid(n) == "Q594306"
    assert w.removed_qid({"qid": "Q1", "flags": []}) == "Q1"


def test_department_attached_to_university_gives_a_decided_row():
    snap = {"units": {"Q9": {"label": "NYU Department of X", "parents": [{"parent": "Q49210"}],
                             "P31": [{"label": "academic department"}]},
                      "Q8": {"label": "Stern", "parents": [{"parent": "Q49210"}], "P31": [{"label": "business school"}]}}}
    hier = {"nodes": [{"node_id": "n1", "qid": "Q9", "parent_ids": ["root"], "flags": []}], "merged": []}
    rows = w.attached(snap, hier, {"n1": hier["nodes"][0]})
    assert len(rows) == 1 and rows[0]["match"] == "yes" and "no school is known" in rows[0]["actual"]
    assert "held: rule open" not in rows[0]["actual"]
