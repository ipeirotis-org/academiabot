"""Anya, week 9: fix verdicts go into the hierarchy file and make a new version (check 2)."""

import copy
import json

from wikidata_discover import apply_fixes as A
from wikidata_discover import exporter as X
from wikidata_discover.eval import confidence as conf
from tests.test_exporter import DAY, FETCHED, PROTOCOL, accepted, hierarchy, node, review, rows_of

NEW_PAGE = "https://as.nyu.edu/departments/africana-new.html"
PARENT_PAGE = "https://med.nyu.edu/about/departments.html"


def fake_fetch(url):
    return {"url": url, "evidence_id": "ev-" + url.rsplit("/", 1)[-1], "outcome": "ok", "fetched_at": FETCHED,
            "content_hash": "c-" + url, "text_hash": "t-" + url,
            "page": {"text": "Department of Africana and Black Studies, Faculty of Arts and Science", "name_check": "done",
                     "meta": ""}}


def deps(present=()):
    calls = []

    def align(unit, exclude=()):
        calls.append(unit["name"])
        return {"status": "new", "reason": "no item after every search", "candidates": [], "duplicates": [],
                "qid": None, "llm_call_ids": ["call-1"]}
    d = A.Deps(fetch=fake_fetch, has_p749=lambda c, p: (c, p) in set(present), align=align)
    d.calls = calls
    return d


def fix(h, nid, who, corrections, at="2026-12-18T12:00:00Z"):
    r = review(h, nid, who, "fix", at=at)
    r["corrections"] = corrections
    return r


def test_no_fix_changes_nothing():
    h = hierarchy()
    out = A.run(h, accepted(h), deps())
    assert out["changed"] == [] and out["hierarchy"] == h


def test_a_name_fix_makes_a_new_version_keeps_the_old_name_and_aligns_again():
    h = hierarchy()
    d = deps()
    out = A.run(h, [fix(h, "n00182", "shuo", {"name": "Department of Africana and Black Studies"})], d)
    n = node(out["hierarchy"], "n00182")
    assert n["name"] == "Department of Africana and Black Studies"
    assert "Department of Africana Studies" in n["aliases"]
    assert d.calls == ["Department of Africana and Black Studies"]
    assert n["alignment"] == "new" and n["fixes"][0]["corrections"] == {"name": "Department of Africana and Black Studies"}
    assert conf.current_version(n) != conf.current_version(node(h, "n00182"))
    assert n["node_id"] == "n00182"


def test_without_realign_a_searched_field_fix_makes_the_unit_uncertain():
    h = hierarchy()
    out = A.run(h, [fix(h, "n00182", "shuo", {"name": "Africana"})], deps(), realign=False)
    assert node(out["hierarchy"], "n00182")["alignment"] == "uncertain"


def test_a_parent_fix_moves_the_link_fetches_its_page_and_reads_p749_again():
    h = hierarchy()
    q = node(h, "n00038")["qid"]
    out = A.run(h, [fix(h, "n00038", "panos", {"parent_1": "n00005", "parent_1_source": PARENT_PAGE})], deps())
    n = node(out["hierarchy"], "n00038")
    assert n["parent_ids"] == ["n00005"]
    assert n["parent_links"][0]["parent_id"] == "n00005" and n["parent_links"][0]["parent_qid"] == "Q946028"
    assert n["parent_links"][0]["p749"] == "missing" and n["alignment"] == "orphan"
    ev = [e for e in n["evidence"] if e["fact"] == "parent link"]
    assert ev == [{**{k: v for k, v in fake_fetch(PARENT_PAGE).items() if k != "page"}, "fact": "parent link",
                   "parent_id": "n00005"}]
    out2 = A.run(h, [fix(h, "n00038", "panos", {"parent_1": "Q946028", "parent_1_source": PARENT_PAGE})],
                 deps(present=[(q, "Q946028")]))
    assert node(out2["hierarchy"], "n00038")["alignment"] == "linked"


def test_a_parent_that_names_no_single_node_is_not_applied():
    h = hierarchy()
    out = A.run(h, [fix(h, "n00038", "panos", {"parent_1": "No Such School", "parent_1_source": PARENT_PAGE})], deps())
    assert out["changed"] == [] and "names no single node" in out["problems"][0]


def test_a_source_url_fix_replaces_the_unit_page_and_checks_the_name():
    h = hierarchy()
    out = A.run(h, [fix(h, "n00182", "shuo", {"source_url": NEW_PAGE})], deps())
    n = node(out["hierarchy"], "n00182")
    unit = [e for e in n["evidence"] if e["fact"] == "unit"]
    assert len(unit) == 1 and unit[0]["url"] == NEW_PAGE and unit[0]["name_on_page"] == "no"
    assert n["source_url"] == NEW_PAGE and n["alignment"] == "new"


def test_two_reviewers_who_fix_one_field_differently_are_a_conflict():
    h = hierarchy()
    rv = [fix(h, "n00182", "shuo", {"name": "A"}), fix(h, "n00182", "panos", {"name": "B"})]
    out = A.run(h, rv, deps())
    assert out["changed"] == [] and "reviewers fixed name with different values" in out["conflicts"][0]


def test_only_the_latest_verdict_on_the_current_version_counts():
    h = hierarchy()
    rv = [fix(h, "n00182", "shuo", {"name": "A"}, at="2026-12-18T09:00:00Z"),
          review(h, "n00182", "shuo", "accept", at="2026-12-18T10:00:00Z")]
    assert A.pending_fixes(h, rv)[0] == {}
    old = fix(h, "n00182", "shuo", {"name": "A"})
    old["node_version"] = "0000000000000000"
    assert A.pending_fixes(h, [old])[0] == {}


def test_check2_rejects_are_absent_and_fixes_wait_for_an_accept_of_the_new_version():
    """Week 9 check 2: 3 rejects and 2 fixes (one name, one parent), then export again."""
    h = hierarchy()
    # Make more units exportable so 3 can be rejected: n00224 and n00283 get the department type.
    for nid in ("n00224", "n00283"):
        node(h, nid)["unit_type"] = "department"
    rv = accepted(h)
    _, before = X.build(h, rv, PROTOCOL, level=2)
    assert {r["node_id"] for r in before if r["status"] == "statement"} == {"n00182", "n00224", "n00283"}

    late = "2026-12-18T12:00:00Z"
    rejects = [review(h, nid, "panos", "reject", at=late) for nid in ("n00224", "n00283", "n00002")]
    fixes = [fix(h, "n00182", "panos", {"name": "Department of Africana and Black Studies"}, at=late),
             fix(h, "n00038", "shuo", {"parent_1": "n00005", "parent_1_source": PARENT_PAGE}, at=late)]
    rv2 = rv + rejects + fixes
    for level in (1, 2):
        text, manifest = X.build(h, rv2, PROTOCOL, level=level)
        assert text == ""
    out = A.run(h, rv2, deps())
    h2 = out["hierarchy"]
    assert {c["node_id"] for c in out["changed"]} == {"n00182", "n00038"}
    # The fixed units now wait: no verdict on their new versions. The rejected ones stay out.
    _, m2 = X.build(h2, rv2, PROTOCOL, level=2)
    assert rows_of(m2, "n00182")[0]["reason"] == "not accepted on its current version (no verdict on the current version)"
    assert "blocked by panos: reject" in rows_of(m2, "n00224")[0]["reason"]
    # Accept the new versions: the corrections are exported.
    rv3 = rv2 + [review(h2, nid, who, at="2026-12-18T13:00:00Z") for nid in ("n00182", "n00038")
                 for who in ("shuo", "panos")]
    t2, m2 = X.build(h2, rv3, PROTOCOL, level=2)
    assert 'LAST|Len|"Department of Africana and Black Studies"' in t2.splitlines()
    t1, m1 = X.build(h2, rv3, PROTOCOL, level=1)
    q = node(h, "n00038")["qid"]
    assert t1.splitlines() == [f'{q}|P749|Q946028|S854|"{PARENT_PAGE}"|S813|{DAY}']
    assert "blocked by panos: reject" in rows_of(m2, "n00283")[0]["reason"]


def test_cli_dry_run_writes_nothing(tmp_path):
    h = hierarchy()
    (tmp_path / "h.json").write_text(json.dumps(h))
    (tmp_path / "r.jsonl").write_text(json.dumps(fix(h, "n00182", "shuo", {"name": "A"})) + "\n")
    before = (tmp_path / "h.json").read_text()
    assert A.main([str(tmp_path / "h.json"), "--local", str(tmp_path / "r.jsonl"), "--dry-run"]) == 0
    assert (tmp_path / "h.json").read_text() == before and sorted(p.name for p in tmp_path.iterdir()) == ["h.json", "r.jsonl"]
