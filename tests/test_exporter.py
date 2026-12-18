"""Anya, week 9: the QuickStatements exporter and its manifest. Reviews here are fake: the real
export waits on Panos's answer about who reviews (review_protocol.json is Shuo's draft)."""

import copy
import csv
import json

import pytest

from wikidata_discover import exporter as X
from wikidata_discover import preupload as P
from wikidata_discover import protocol as proto
from wikidata_discover.eval import confidence as conf
from tests.test_review import FIXTURE

PROTOCOL = {"required_accepts": 2, "reviewers": ["shuo", "panos"], "sources": ["expert"],
            "reject_blocks": True, "fix_blocks": True, "url_checked_required": True}
DEPT_URL = "https://as.nyu.edu/departments/africana.html"
PARENT_URL = "https://as.nyu.edu/about/departments.html"
ORPHAN_URL = "https://med.nyu.edu/departments-institutes/anesthesiology/"
FETCHED = "2026-12-11T07:12:03.123+00:00"
DAY = "+2026-12-11T00:00:00Z/11"


def ev(fact, url, eid, outcome="ok", fetched=FETCHED, **kw):
    e = {"fact": fact, "url": url, "evidence_id": eid, "outcome": outcome, **kw}
    if fetched:
        e["fetched_at"] = fetched
    return e


def hierarchy():
    """Shuo's NYU fixture, with: n00182 a new department under a school with a QID and saved
    pages; n00038 an orphan with a saved page; n00224 a new program (its P31 waits on Panos)."""
    h = copy.deepcopy(conf.load_hierarchy(FIXTURE))
    for n in h["nodes"]:
        if n["node_id"] == "n00182":
            n["parent_links"][0]["parent_qid"] = "Q5146469"
            n["evidence"] = [ev("unit", DEPT_URL, "e1"), ev("parent link", PARENT_URL, "e3", parent_id="n00001")]
            n["source_url"] = DEPT_URL
            n["website"] = "https://as.nyu.edu/departments/africana.html"
            n["aliases"] = ["Africana Studies"]
        if n["node_id"] == "n00038":
            n["evidence"] = [ev("unit", ORPHAN_URL, "e2")]
        if n["node_id"] in ("n00224", "n00283"):
            n["parent_links"][0]["parent_qid"] = "Q5146469"
            for e in n.get("evidence") or []:
                e["fetched_at"] = FETCHED
    return h


def node(h, nid):
    return next(n for n in h["nodes"] if n["node_id"] == nid)


def review(h, nid, reviewer, verdict="accept", at="2026-12-18T10:00:00Z", version=None, pass_="blind",
           source="expert", checked="yes"):
    n = node(h, nid)
    return {"review_id": f"{nid}-{reviewer}-{verdict}-{at}", "node_id": nid, "reviewer": reviewer, "source": source,
            "university_qid": "Q49210", "pass": pass_, "verdict": verdict,
            "node_version": version or conf.current_version(n),
            "url_checked": [{"page": 1, "checked": checked}], "corrections": {}, "reviewed_at": at}


def accepted(h, nids=("n00038", "n00182", "n00224", "n00283", "n00002")):
    return [review(h, nid, who) for nid in nids for who in ("shuo", "panos")]


def rows_of(manifest, nid):
    return [r for r in manifest if r["node_id"] == nid]


# ── the statements ──────────────────────────────────────────────────────

def test_new_unit_gets_the_minimum_set_with_a_reference_on_every_statement():
    h = hierarchy()
    text, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    n = node(h, "n00182")
    want = ["CREATE", f'LAST|Len|"{n["name"]}"', f'LAST|Den|"{n["description"]}"', 'LAST|Aen|"Africana Studies"',
            f'LAST|P31|Q2467461|S854|"{DEPT_URL}"|S813|{DAY}',
            f'LAST|P749|Q5146469|S854|"{PARENT_URL}"|S813|{DAY}',
            f'LAST|P17|Q30|S854|"{DEPT_URL}"|S813|{DAY}',
            f'LAST|P856|https://as.nyu.edu/departments/africana.html|S854|"{DEPT_URL}"|S813|{DAY}']
    assert [r["statement"] for r in rows_of(manifest, "n00182")] == want
    for line in text.splitlines():
        st = P.parse_statement(line)
        if st["prop"].startswith("P"):
            assert st["refs"].get("S854") and st["refs"].get("S813"), line


def test_links_use_p749_never_p361():
    h = hierarchy()
    text, _ = X.build(h, accepted(h), PROTOCOL, level=1)
    text2, _ = X.build(h, accepted(h), PROTOCOL, level=2)
    assert "P749" in text and "P749" in text2
    assert "P361" not in text + text2


def test_p749_cites_the_parent_link_page_and_p17_the_country_page():
    h = hierarchy()
    node(h, "n00182")["evidence"].append(ev("country", "https://www.nyu.edu/new-york.html", "e9"))
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    by_prop = {P.parse_statement(r["statement"])["prop"]: r for r in rows_of(manifest, "n00182")}
    assert by_prop["P749"]["fact"] == "parent link" and by_prop["P749"]["evidence_id"] == "e3"
    assert by_prop["P17"]["fact"] == "country" and by_prop["P17"]["reference_url"] == "https://www.nyu.edu/new-york.html"
    assert by_prop["P31"]["fact"] == "unit" and by_prop["P31"]["retrieved"] == DAY


def test_country_comes_from_the_node_never_from_the_university():
    h = hierarchy()
    node(h, "n00182")["country"] = {"label": "Germany", "qid": None, "source": DEPT_URL}
    text, _ = X.build(h, accepted(h), PROTOCOL, level=2)
    assert f'LAST|P17|Q183|S854|"{DEPT_URL}"|S813|{DAY}' in text.splitlines()


def test_orphan_gets_only_the_missing_p749():
    h = hierarchy()
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=1)
    q = node(h, "n00038")["qid"]
    assert [r["statement"] for r in rows_of(manifest, "n00038")] == [
        f'{q}|P749|Q49210|S854|"{ORPHAN_URL}"|S813|{DAY}']


def test_present_but_different_is_a_hand_edit_line_in_the_manifest():
    h = hierarchy()
    link = node(h, "n00038")["parent_links"][0]
    link["p749"] = "present but different"
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=1)
    rows = rows_of(manifest, "n00038")
    assert all(not r["statement"] for r in rows)
    assert any(r["reason"].startswith("hand edit: P749 to Q49210") for r in rows)


def test_one_rule_per_status():
    h = hierarchy()
    _, m1 = X.build(h, accepted(h), PROTOCOL, level=1)
    status = {r["node_id"]: (r["status"], r["reason"]) for r in m1 if not r["line"]}
    assert status["n00005"][0] == "linked" and status["n00022"][0] == "linked"
    assert status["n00002"] == ("left_out", "alignment uncertain: never exported")
    node(h, "n00038")["alignment"] = "pending"
    _, m2 = X.build(h, accepted(h), PROTOCOL, level=1)
    assert rows_of(m2, "n00038")[0]["reason"].startswith("pending: waits for ingest-qids")


def test_a_new_unit_under_a_parent_without_a_qid_waits_for_ingest_qids():
    h = hierarchy()
    node(h, "n00182")["parent_links"][0]["parent_qid"] = None
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    assert rows_of(manifest, "n00182") and rows_of(manifest, "n00182")[0]["reason"] == \
        "waits for ingest-qids: a parent has no QID yet"


def test_a_type_without_an_agreed_p31_waits_on_panos():
    h = hierarchy()
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    r = rows_of(manifest, "n00224")[0]
    assert r["status"] == "left_out" and "a P31 class for type program (waits on Panos)" in r["reason"]
    assert set(X.EXPORT_P31.values()) <= {q for qs in proto.TYPE_QIDS.values() for q in qs}


def test_no_saved_page_or_no_fetch_date_leaves_the_unit_out():
    h = hierarchy()
    for e in node(h, "n00182")["evidence"]:
        e.pop("fetched_at")
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    assert "a saved page of the unit" in rows_of(manifest, "n00182")[0]["reason"]
    h = hierarchy()
    node(h, "n00038")["evidence"][0]["outcome"] = "http_error"
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=1)
    assert "a saved page for the P749 to Q49210" in rows_of(manifest, "n00038")[0]["reason"]


def test_a_name_quickstatements_cannot_write_is_left_out():
    h = hierarchy()
    node(h, "n00182")["name"] = 'The "Africana" Department'
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    assert "a name QuickStatements can write" in rows_of(manifest, "n00182")[0]["reason"]


def test_qs_date():
    from datetime import datetime, timezone
    assert X.qs_date("2026-12-11T23:59:00+00:00") == "+2026-12-11T00:00:00Z/11"
    assert X.qs_date(datetime(2026, 12, 11, 5, tzinfo=timezone.utc)) == "+2026-12-11T00:00:00Z/11"
    assert X.qs_date("") is None and X.qs_date("yesterday") is None


# ── reviews and the protocol ────────────────────────────────────────────

def test_only_units_accepted_on_their_current_version_are_exported():
    h = hierarchy()
    rv = accepted(h, ("n00038",))
    _, manifest = X.build(h, rv, PROTOCOL, level=2)
    assert rows_of(manifest, "n00182")[0]["reason"] == \
        "not accepted on its current version (no verdict on the current version)"
    old = [review(h, "n00182", who, version="0000000000000000") for who in ("shuo", "panos")]
    _, manifest = X.build(h, rv + old, PROTOCOL, level=2)
    assert rows_of(manifest, "n00182")[0]["status"] == "left_out"


def test_a_reject_or_fix_blocks_and_the_review_ids_are_the_accepts():
    h = hierarchy()
    rv = accepted(h)
    _, manifest = X.build(h, rv, PROTOCOL, level=1)
    assert rows_of(manifest, "n00038")[0]["review_ids"] == "n00038-panos-accept-2026-12-18T10:00:00Z;" \
                                                           "n00038-shuo-accept-2026-12-18T10:00:00Z"
    for verdict in ("reject", "fix"):
        late = review(h, "n00038", "panos", verdict, at="2026-12-18T11:00:00Z")
        _, manifest = X.build(h, rv + [late], PROTOCOL, level=1)
        assert rows_of(manifest, "n00038")[0]["reason"] == \
            f"not accepted on its current version (blocked by panos: {verdict})"


def test_the_accept_rule_comes_from_the_protocol():
    h = hierarchy()
    rv = [review(h, "n00038", "anya")]
    _, manifest = X.build(h, rv, PROTOCOL, level=1)
    assert rows_of(manifest, "n00038")[0]["status"] == "left_out"
    one = {**PROTOCOL, "required_accepts": 1, "reviewers": ["anya"]}
    _, manifest = X.build(h, rv, one, level=1)
    assert rows_of(manifest, "n00038")[0]["status"] == "statement"


def test_an_invalid_protocol_refuses():
    h = hierarchy()
    with pytest.raises(proto.ProtocolError):
        X.build(h, accepted(h), {**PROTOCOL, "required_accepts": 0}, level=1)


# ── the manifest ────────────────────────────────────────────────────────

def test_the_manifest_has_one_row_per_statement_and_a_reason_for_every_unit_left_out():
    h = hierarchy()
    text, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    lines = text.splitlines()
    stmt = [r for r in manifest if r["status"] == "statement"]
    assert [int(r["line"]) for r in stmt] == list(range(1, len(lines) + 1))
    assert [r["statement"] for r in stmt] == lines
    level2 = {n["node_id"] for n in conf.reviewable_nodes(h) if n.get("level") == 2}
    assert {r["node_id"] for r in manifest} == level2
    assert all(r["reason"] for r in manifest if r["status"] == "left_out")


def test_the_export_passes_shuos_pre_upload_check_including_the_rebuild():
    h = hierarchy()
    rv = accepted(h)
    for level in (1, 2):
        text, manifest = X.build(h, rv, PROTOCOL, level=level)
        rebuilt = P.rebuild(h, rv, PROTOCOL, P.manifest_level(manifest, h))
        assert P.check(text, manifest, h, rv, PROTOCOL, rebuilt=rebuilt) == []


def test_fetch_dates_do_not_change_the_node_version():
    h = hierarchy()
    before = {n["node_id"]: conf.current_version(n) for n in h["nodes"]}
    after = X.add_fetch_dates(h, {"e1": "2026-12-01T00:00:00Z", "e2": "2026-12-02T00:00:00Z"})
    assert node(after, "n00182")["evidence"][0]["fetched_at"] == "2026-12-01T00:00:00Z"
    assert {n["node_id"]: conf.current_version(n) for n in after["nodes"]} == before


# ── the command ─────────────────────────────────────────────────────────

def write_inputs(tmp_path, h, rv, protocol=PROTOCOL):
    (tmp_path / "h.json").write_text(json.dumps(h))
    with (tmp_path / "r.jsonl").open("w") as f:
        for r in rv:
            f.write(json.dumps(r) + "\n")
    if protocol is not None:
        (tmp_path / "p.json").write_text(json.dumps(protocol))
    return [str(tmp_path / "h.json"), "--local", str(tmp_path / "r.jsonl"), "--protocol", str(tmp_path / "p.json"),
            "--no-dates"]


def test_cli_writes_the_files_and_the_pre_upload_check_passes_them(tmp_path):
    h = hierarchy()
    args = write_inputs(tmp_path, h, accepted(h))
    out = tmp_path / "out"
    assert X.main(args + ["--level", "2", "--out", str(out)]) == 0
    qs, man = out / "Q49210_level2.qs", out / "Q49210_level2_manifest.csv"
    assert qs.read_text().startswith("CREATE\n")
    with man.open(newline="") as f:
        assert next(csv.reader(f)) == X.MANIFEST_COLUMNS
    meta = json.loads((out / "export_meta.json").read_text())
    assert meta["exported_units"] == 1 and meta["level"] == 2
    assert P.main([str(qs), str(man), str(out / "export_input.json"), "--local", str(tmp_path / "r.jsonl"),
                   "--protocol", str(tmp_path / "p.json")]) == 0


def test_cli_refuses_without_a_protocol_file_and_writes_nothing(tmp_path):
    h = hierarchy()
    args = write_inputs(tmp_path, h, accepted(h), protocol=None)
    out = tmp_path / "out"
    assert X.main(args + ["--level", "1", "--out", str(out)]) == 1
    assert not out.exists()


# ── general pages (2026-12-18) ──────────────────────────────────────────

def _ev(fact, url, eid, parent_id=None, outcome="ok"):
    e = {"fact": fact, "url": url, "evidence_id": eid, "outcome": outcome, "fetched_at": "2026-12-11T10:00:00Z"}
    if parent_id:
        e["parent_id"] = parent_id
    return e


def _general_file(n_shared=5):
    nodes = [{"node_id": f"n{i:05d}", "website": f"https://s{i}.example.edu",
              "evidence": [_ev("unit", "https://all.example.edu/", f"e{i}")]} for i in range(n_shared)]
    nodes[0]["evidence"].append(_ev("country", "https://s0.example.edu/about/where", "c0"))
    nodes[1]["evidence"].append(_ev("country", "https://other.example.org/page", "c1"))
    return {"nodes": nodes}


def test_a_home_page_that_many_units_cite_is_general_and_a_listing_page_is_not():
    h = _general_file()
    h["nodes"][2]["evidence"].append(_ev("unit", "https://med.example.edu/departments", "x"))
    for n in h["nodes"][3:]:
        n["evidence"].append(_ev("unit", "https://med.example.edu/departments", "x"))
    assert X.general_pages(h) == {"https://all.example.edu/": 5}
    assert X.general_pages(_general_file(4)) == {}
    assert X.is_home_page("https://a.edu") and not X.is_home_page("https://a.edu/?q=1")


def test_the_units_own_page_replaces_a_general_page_and_never_a_foreign_one():
    h = _general_file()
    g = X.general_pages(h)
    own = X.reference_for(h["nodes"][0], "P749", "root", g)
    assert own["url"] == "https://s0.example.edu/about/where"          # own website host
    other = X.reference_for(h["nodes"][1], "P749", "root", g)
    assert other["url"] == "https://all.example.edu/"                   # other.example.org is not its site
    assert "general page" in X.reference_note(other, g) and X.reference_note(own, g) == ""
    assert X.reference_for(h["nodes"][1], "P749", "root")["url"] == "https://all.example.edu/"   # no general map


def test_the_manifest_lists_statements_that_still_cite_a_general_page(monkeypatch):
    h = _general_file()
    for n in h["nodes"]:
        n.update(alignment="orphan", qid=f"Q{100 + int(n['node_id'][1:])}", level=1, in_scope="yes",
                 parent_ids=["root"],
                 parent_links=[{"parent_id": "root", "parent_qid": "Q1", "p749": "missing"}])
    h["university_qid"] = "Q1"
    monkeypatch.setattr(X.proto, "authorization", lambda node, reviews, protocol: (True, ["r1"], ""))
    monkeypatch.setattr(X.conf, "reviewable_nodes", lambda hh: hh["nodes"])
    text, manifest = X.build(h, [], PROTOCOL, level=1)
    rows = [r for r in manifest if r["status"] == "statement"]
    assert len(rows) == 5
    noted = [r["node_id"] for r in rows if r["reference_note"]]
    assert noted == ["n00001", "n00002", "n00003", "n00004"]
    assert "s0.example.edu/about/where" in text.splitlines()[0]


# ── campus type: Q209465, decided by Anya, approved by Panos, 2026-12-18 ─

def test_a_new_campus_is_created_as_a_campus_with_p749_to_the_university():
    h = hierarchy()
    n = node(h, "n00182")
    n.update({"unit_type": "campus", "name": "NYU Accra", "aliases": [], "website": "",
              "description": "academic center of New York University in Accra, Ghana",
              "country": {"label": "Ghana", "qid": None, "source": DEPT_URL}, "parent_ids": ["root"],
              "parents_shown": [{"node_id": "root", "name": "New York University", "qid": "Q49210"}]})
    n["parent_links"] = [{**n["parent_links"][0], "parent_id": "root", "parent_qid": "Q49210"}]
    _, manifest = X.build(h, accepted(h), PROTOCOL, level=2)
    rows = [P.parse_statement(r["statement"]) for r in rows_of(manifest, "n00182")]
    values = {r["prop"]: r["value"] for r in rows}
    assert values["P31"] == "Q209465" and values["P749"] == "Q49210" and values["P17"] == "Q117"
    assert all(r["refs"].get("S854") and r["refs"].get("S813") for r in rows if r["prop"] in ("P31", "P749", "P17"))
    assert "P361" not in values


def test_the_pre_upload_check_allows_only_the_approved_campus_class():
    assert X.EXPORT_P31["campus"] == "Q209465" and proto.TYPE_QIDS["campus"] == ("Q209465",)
    h = hierarchy()
    n = node(h, "n00182")
    n["unit_type"] = "campus"
    line = f'LAST|P31|{{}}|S854|"{DEPT_URL}"|S813|{DAY}'
    assert P.value_problems(P.parse_statement(line.format("Q209465")), n) == []
    assert any("P31 Q4819632 is not allowed" in p for p in P.value_problems(P.parse_statement(line.format("Q4819632")), n))


# ── duplicates: the P749 goes to both items (rule of 2026-12-18) ────────

DUP = "Q999001"


def with_duplicate(state="missing", own="missing", alignment="orphan"):
    h = hierarchy()
    n = node(h, "n00038")
    n["wikidata_duplicates"] = [n["qid"], DUP]
    n["alignment"] = alignment
    n["parent_links"][0]["p749"] = "missing" if alignment == "orphan" else "present"
    n["p749_now"] = {n["qid"]: {"Q49210": own}, DUP: {"Q49210": state}} if state else {}
    return h, n


def checked(h, text, manifest, reviews):
    rows = [{k: str(r.get(k, "")) for k in X.MANIFEST_COLUMNS} for r in manifest]
    return P.check(text, rows, h, reviews, PROTOCOL, None, X.build_export(h, reviews, PROTOCOL, 1))


def test_a_confirmed_duplicate_gets_the_same_p749_with_the_same_reference():
    h, n = with_duplicate()
    rv = accepted(h)
    text, manifest = X.build(h, rv, PROTOCOL, level=1)
    rows = [r for r in rows_of(manifest, "n00038") if r["line"]]
    tail = f'|P749|Q49210|S854|"{ORPHAN_URL}"|S813|{DAY}'
    assert [(r["statement"], r["reason"]) for r in rows] == [
        (n["qid"] + tail, "accepted"), (DUP + tail, f"duplicate of {n['qid']}")]
    assert rows[0]["review_ids"] == rows[1]["review_ids"] != ""
    assert n["wikidata_duplicates"] == [n["qid"], DUP]          # the pair stays flagged for a person
    assert checked(h, text, manifest, rv) == []


def test_an_unconfirmed_duplicate_gets_no_line():
    h, n = with_duplicate()
    before = copy.deepcopy(h)
    node(before, "n00038")["wikidata_duplicates"] = []          # accepted when only one QID was shown
    text, manifest = X.build(h, accepted(before), PROTOCOL, level=1)
    assert DUP not in text and n["qid"] not in text
    assert any(r["reason"].startswith(f"duplicate {DUP} of {n['qid']}: no line, not confirmed")
               for r in rows_of(manifest, "n00038"))


@pytest.mark.parametrize("state,why", [("present", "already has P749"), ("redirect", "was merged"),
                                       (None, "was not read")])
def test_a_duplicate_that_needs_no_link_or_was_not_read_is_skipped_with_a_reason(state, why):
    h, n = with_duplicate(state)
    text, manifest = X.build(h, accepted(h), PROTOCOL, level=1)
    assert DUP not in text and f"{n['qid']}|P749" in text
    assert any(why in r["reason"] for r in rows_of(manifest, "n00038") if not r["line"])


@pytest.mark.parametrize("alignment", ["orphan", "linked"])
def test_when_the_chosen_item_has_the_link_only_the_duplicate_gets_it(alignment):
    h, n = with_duplicate(own="present", alignment=alignment)
    rv = accepted(h)
    text, manifest = X.build(h, rv, PROTOCOL, level=1)
    assert f"{n['qid']}|P749" not in text and f"{DUP}|P749|Q49210" in text
    assert checked(h, text, manifest, rv) == []


def test_a_duplicate_that_is_another_unit_of_the_file_gets_no_second_line():
    h, n = with_duplicate()
    node(h, "n00182")["qid"] = DUP
    text, manifest = X.build(h, accepted(h), PROTOCOL, level=1)
    assert DUP not in text
    assert any("another unit in this file" in r["reason"] for r in rows_of(manifest, "n00038"))


def test_the_check_refuses_a_wrong_duplicate_line():
    h, n = with_duplicate()
    rv = accepted(h)
    text, manifest = X.build(h, rv, PROTOCOL, level=1)
    for r in manifest:
        if r["reason"].startswith("duplicate of"):
            r["reason"] = "accepted"
    assert any("manifest reason must say" in p for p in checked(h, text, manifest, rv))
    other, _ = with_duplicate()
    st = P.parse_statement(f'Q999002|P749|Q49210|S854|"{ORPHAN_URL}"|S813|{DAY}')
    assert any("is not the node's QID" in p for p in P.value_problems(st, node(other, "n00038")))


def test_p749_now_is_read_for_both_items_and_does_not_change_the_version():
    h, n = with_duplicate(state=None)
    asked = []

    def read(items):
        asked.extend(items)
        return {n["qid"]: {"parents": ["Q49210"], "redirect": False}, DUP: {"parents": [], "redirect": False}}

    out = node(X.add_p749_now(h, read), "n00038")
    assert sorted(asked) == sorted([n["qid"], DUP])
    assert out["p749_now"] == {n["qid"]: {"Q49210": "present"}, DUP: {"Q49210": "missing"}}
    assert conf.current_version(out) == conf.current_version(n)


def test_parents_now_reads_ranks_redirects_and_missing_items():
    from wikidata_discover.wikidata_api import parents_now
    claim = lambda q, rank="normal": {"rank": rank, "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": q}}}}
    got = parents_now({"Q1": {"claims": {"P749": [claim("Q49210"), claim("Q5", "deprecated")]}},
                       "Q3": {"redirects": {"from": "Q2", "to": "Q3"}, "claims": {}}, "Q4": {"missing": ""}})
    assert got == {"Q1": {"parents": ["Q49210"], "redirect": False}, "Q2": {"parents": [], "redirect": True}}
