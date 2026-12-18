"""Anya, week 9: ingest-qids records the QIDs of a school upload, so the departments below can
be exported. No Wikidata write; Wikidata reads are fakes here."""

import copy

from wikidata_discover import exporter as X
from wikidata_discover import ingest_qids as I
from wikidata_discover.eval import confidence as conf
from tests.test_exporter import FETCHED, PROTOCOL, ev, hierarchy, node, review, rows_of

SCHOOL_URL = "https://as.nyu.edu/"


def with_new_school():
    """The fixture plus n00001, a new school with a saved page; n00182 (new department) and
    n00085 (given a QID, so pending) hang under it with no parent QID yet."""
    h = hierarchy()
    school = {"node_id": "n00001", "level": 1, "name": "Faculty of Arts and Science", "aliases": [],
              "unit_type": "school", "in_scope": "yes", "parent_ids": ["root"],
              "parents_shown": [{"node_id": "root", "name": "New York University", "qid": "Q49210"}],
              "parent_links": [{"parent_id": "root", "parent_key": "root", "parent_qid": "Q49210",
                                "p749": "not applicable", "rank": "normal", "qualifiers": {}}],
              "qid": None, "alignment": "new", "country": {"label": "United States", "qid": None},
              "description": "school of New York University", "website": SCHOOL_URL, "source_url": SCHOOL_URL,
              "evidence": [ev("unit", SCHOOL_URL, "e7")], "flags": []}
    h["nodes"].insert(1, school)
    node(h, "n00182")["parent_links"][0]["parent_qid"] = None
    n85 = node(h, "n00085")
    n85["qid"], n85["alignment"] = "Q7777777", "pending"
    n85["evidence"] = [ev("unit", "https://as.nyu.edu/anthropology.html", "e8")]
    return h


def test_created_nodes_reads_the_creates_of_a_manifest():
    m = [{"node_id": "a", "status": "statement", "statement": "CREATE"},
         {"node_id": "a", "status": "statement", "statement": 'LAST|Len|"A"'},
         {"node_id": "b", "status": "left_out", "statement": ""},
         {"node_id": "c", "status": "statement", "statement": "Q1|P749|Q2|S854|\"u\"|S813|+x"},
         {"node_id": "d", "status": "statement", "statement": "CREATE"}]
    assert I.created_nodes(m) == ["a", "d"]


def test_lookup_query_asks_for_the_label_and_a_p749_to_the_parent():
    q = I.lookup_query('School of "Arts"', ["Q49210", "bad"])
    assert 'rdfs:label "School of \\"Arts\\""@en' in q and "wd:Q49210" in q and "bad" not in q


def test_candidate_rows_propose_a_qid_only_when_exactly_one_item_fits():
    h = with_new_school()
    rows = I.candidate_rows(h, ["n00001", "n00182"], {"n00001": [("Q123", "Faculty of Arts and Science")],
                                                      "n00182": [("Q1", "x"), ("Q2", "x")]})
    assert rows[0]["qid"] == "Q123" and rows[0]["confirm"] == "" and rows[0]["parent_qids"] == "Q49210"
    assert rows[1]["qid"] == "" and rows[1]["notes"] == "more than one item: choose"


def test_only_rows_a_person_confirmed_count():
    rows = [{"node_id": "n1", "qid": "Q1", "confirm": "yes", "confirmed_by": "anya"},
            {"node_id": "n2", "qid": "Q2", "confirm": "", "confirmed_by": ""},
            {"node_id": "n3", "qid": "Q3", "confirm": "yes", "confirmed_by": ""},
            {"node_id": "n4", "qid": "nope", "confirm": "yes", "confirmed_by": "anya"},
            {"node_id": "n5", "qid": "Q1", "confirm": "yes", "confirmed_by": "anya"}]
    qids, problems = I.confirmed(rows)
    assert qids == {"n1": "Q1"}
    assert len(problems) == 3 and "confirmed_by is empty" in problems[0] and "another unit" in problems[2]


def test_ingest_links_the_school_and_lets_its_departments_be_exported():
    h = with_new_school()
    rv = [review(h, nid, who) for nid in ("n00182", "n00085") for who in ("shuo", "panos")]
    _, before = X.build(h, rv, PROTOCOL, level=2)
    assert rows_of(before, "n00182")[0]["reason"] == "waits for ingest-qids: a parent has no QID yet"
    assert rows_of(before, "n00085")[0]["reason"].startswith("pending")

    present = {("Q555", "Q49210")}
    out = I.ingest(h, {"n00001": "Q555"}, lambda c, p: (c, p) in present, "ingest-test", {"n00001": "anya"})
    h2 = out["hierarchy"]
    school, dept, n85 = node(h2, "n00001"), node(h2, "n00182"), node(h2, "n00085")
    assert school["qid"] == "Q555" and school["alignment"] == "linked"
    assert school["ingested"] == {"qid": "Q555", "run_id": "ingest-test", "confirmed_by": "anya"}
    assert dept["parent_links"][0]["parent_qid"] == "Q555" and dept["alignment"] == "new"
    assert n85["alignment"] == "orphan" and n85["parent_links"][0]["p749"] == "missing"
    assert {c["node_id"] for c in out["changed"]} == {"n00001", "n00182", "n00085", "n00224"}  # all three children of n00001
    assert all(c["old_version"] != c["new_version"] for c in out["changed"])
    # The old verdicts are on old versions: the departments wait for new accepts.
    _, m = X.build(h2, rv, PROTOCOL, level=2)
    assert rows_of(m, "n00182")[0]["reason"].startswith("not accepted on its current version")
    rv2 = [review(h2, nid, who) for nid in ("n00182", "n00085") for who in ("shuo", "panos")]
    text, m = X.build(h2, rv2, PROTOCOL, level=2)
    assert any(line.startswith("LAST|P749|Q555|") for line in text.splitlines())
    assert any(line.startswith("Q7777777|P749|Q555|") for line in text.splitlines())


def test_ingest_refuses_a_unit_with_a_qid_or_a_qid_already_used():
    h = with_new_school()
    out = I.ingest(h, {"n00038": "Q9", "n00001": node(h, "n00005")["qid"]}, lambda c, p: False)
    assert out["changed"] == [] and len(out["problems"]) == 2


def test_the_register_gets_the_qid():
    reg = {"university_qid": "Q49210", "entries": {"n00001": {"qid": None, "names": ["x"]}}, "merged": {}, "next_seq": 2}
    new = I.register_with_qids(reg, {"n00001": "Q555", "n09999": "Q1"})
    assert new["entries"]["n00001"]["qid"] == "Q555" and "n09999" not in new["entries"]
    assert reg["entries"]["n00001"]["qid"] is None
