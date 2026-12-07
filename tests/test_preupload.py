"""Shuo, Dec 7 to 13 (PR 30 plan): the review protocol and the pre-upload check. The three
"You check it by" steps of master's weeks 10 and 11 are test_check1_* to test_check3_*."""

import copy
import csv
import json

import pytest

from wikidata_discover import preupload as P
from wikidata_discover import protocol as proto
from wikidata_discover.eval import confidence as conf
from tests.test_review import FIXTURE

PROTOCOL = {"required_accepts": 2, "reviewers": ["shuo", "panos"], "sources": ["expert"],
            "reject_blocks": True, "fix_blocks": True, "url_checked_required": True}
URL = "https://as.nyu.edu/departments/africana.html"
ORPHAN_URL = "https://med.nyu.edu/departments-institutes/anesthesiology/"
DATE = "+2026-11-18T00:00:00Z/11"


def hierarchy():
    """The NYU fixture, with a parent QID for n00182 and a saved page for n00038, so both can
    be exported: n00038 (orphan, level 1) and n00182 (new, level 2)."""
    h = copy.deepcopy(conf.load_hierarchy(FIXTURE))
    for n in h["nodes"]:
        if n["node_id"] == "n00182":
            n["parent_links"][0]["parent_qid"] = "Q5146469"
            n["evidence"] = [{"fact": "unit", "url": URL, "evidence_id": "e1", "outcome": "ok"}]
            n["source_url"] = URL
        if n["node_id"] == "n00038":
            n["evidence"] = [{"fact": "unit", "url": ORPHAN_URL, "evidence_id": "e2", "outcome": "ok"}]
    return h


def node(h, nid):
    return next(n for n in h["nodes"] if n["node_id"] == nid)


def review(h, nid, reviewer, verdict="accept", rid=None, at="2026-12-08T10:00:00Z", version=None, pass_="blind"):
    n = node(h, nid)
    return {"review_id": rid or f"{nid}-{reviewer}", "node_id": nid, "reviewer": reviewer, "source": "expert",
            "university_qid": "Q49210",
            "pass": pass_, "verdict": verdict, "node_version": version or conf.current_version(n),
            "url_checked": [{"page": 1, "checked": "yes"}], "corrections": {}, "reviewed_at": at}


def reviews(h):
    return [review(h, nid, who) for nid in ("n00038", "n00182") for who in ("shuo", "panos")]


def export(h):
    """A correct export of n00038 and n00182, and its manifest. Pure."""
    n38, n182 = node(h, "n00038"), node(h, "n00182")
    ref = f'S854|"{URL}"|S813|{DATE}'
    lines = [
        (n38, f'{n38["qid"]}|P749|Q49210|S854|"{ORPHAN_URL}"|S813|{DATE}'),
        (n182, "CREATE"),
        (n182, f'LAST|Len|"{n182["name"]}"'),
        (n182, f'LAST|Den|"{n182.get("description") or ""}"'),
        (n182, f"LAST|P31|Q1183543|{ref}"),
        (n182, f"LAST|P749|Q5146469|{ref}"),
        (n182, f"LAST|P17|Q30|{ref}"),
    ]
    text = "\n".join(t for _, t in lines) + "\n"
    ids = {"n00038": "n00038-panos;n00038-shuo", "n00182": "n00182-panos;n00182-shuo"}
    manifest = [{"line": str(i), "statement": t, "node_id": n["node_id"], "node_version": conf.current_version(n),
                 "review_ids": ids[n["node_id"]], "status": "statement", "reason": ""}
                for i, (n, t) in enumerate(lines, 1)]
    for nid, status, reason in (("n00002", "left_out", "alignment uncertain"), ("n00003", "left_out", "alignment uncertain"),
                                ("n00005", "linked", ""), ("n00022", "linked", ""),
                                ("n00085", "left_out", "alignment uncertain"), ("n00224", "left_out", "not accepted"),
                                ("n00283", "left_out", "parent has no QID")):
        manifest.append({"line": "", "statement": "", "node_id": nid, "node_version": "", "review_ids": "",
                         "status": status, "reason": reason})
    return text, manifest


def run(h=None, rv=None, text=None, manifest=None, protocol=PROTOCOL, **kw):
    h = h or hierarchy()
    t, m = export(h)
    return P.check(text if text is not None else t, manifest if manifest is not None else m, h,
                   reviews(h) if rv is None else rv, protocol, **kw)


def test_a_correct_file_passes():
    assert run() == []


def test_check1_remove_one_verdict_refuses_then_restore_accepts():
    h = hierarchy()
    rv = reviews(h)
    removed = [r for r in rv if r["review_id"] != "n00182-panos"]
    problems = run(h, removed)
    assert problems and all("n00182" in p for p in problems)
    assert any("1 of 2 required accepts" in p for p in problems)
    assert run(h, rv) == []


def test_check2_delete_one_manifest_line_refuses():
    h = hierarchy()
    text, manifest = export(h)
    del manifest[4]
    problems = run(h, manifest=manifest)
    assert any(p.startswith("line 5: no manifest row") for p in problems)


def test_check3_hand_edit_of_p17_refuses():
    h = hierarchy()
    text, manifest = export(h)
    edited = text.replace("LAST|P17|Q30", "LAST|P17|Q148")
    for r in manifest:
        r["statement"] = r["statement"].replace("LAST|P17|Q30", "LAST|P17|Q148")
    problems = run(h, text=edited, manifest=manifest)
    assert any("P17 Q148 is not the country Q30" in p for p in problems)


def test_a_statement_edited_without_its_manifest_row_refuses():
    h = hierarchy()
    text, _ = export(h)
    problems = run(h, text=text.replace('"Department of Africana Studies"', '"Africana"'))
    assert any("differs from its manifest row" in p for p in problems)
    assert any("is not the name" in p for p in problems)


def test_an_added_statement_refuses():
    h = hierarchy()
    text, _ = export(h)
    problems = run(h, text=text + "LAST|P856|https://example.org\n")
    assert any("line 8: no manifest row" in p for p in problems)


def test_a_reject_or_fix_blocks_even_after_two_accepts():
    h = hierarchy()
    for verdict in ("reject", "fix"):
        rv = reviews(h) + [review(h, "n00182", "shuo", verdict, rid="later", at="2026-12-09T10:00:00Z", pass_="shown")]
        assert any(f"blocked by shuo: {verdict}" in p for p in run(h, rv))


def test_a_verdict_on_an_old_version_does_not_count():
    h = hierarchy()
    rv = [r if r["review_id"] != "n00182-shuo" else review(h, "n00182", "shuo", version="oldversion")
          for r in reviews(h)]
    assert any("n00182" in p and "required accepts" in p for p in run(h, rv))


def test_an_accept_from_someone_else_or_from_prolific_does_not_count():
    h = hierarchy()
    rv = [r for r in reviews(h) if r["review_id"] != "n00182-panos"]
    other = review(h, "n00182", "maria", rid="m")
    crowd = dict(review(h, "n00182", "worker1", rid="w"), source="prolific")
    assert any("1 of 2" in p for p in run(h, rv + [other]))
    proto2 = dict(PROTOCOL, sources=["expert", "prolific"], reviewers=[])
    assert any("1 of 2" in p for p in run(h, rv + [crowd], protocol=proto2))


def test_an_accept_without_every_page_checked_does_not_count():
    h = hierarchy()
    rv = reviews(h)
    rv[0]["url_checked"] = [{"page": 1, "checked": "no"}]
    assert any("n00038" in p and "1 of 2" in p for p in run(h, rv))


def test_wrong_manifest_review_ids_refuse():
    h = hierarchy()
    text, manifest = export(h)
    manifest[0]["review_ids"] = "n00038-shuo"
    assert any("review ids" in p for p in run(h, manifest=manifest))


def test_a_changed_node_makes_the_manifest_version_stale():
    h = hierarchy()
    text, manifest = export(h)
    rv = reviews(h)
    node(h, "n00182")["description"] = "something else"
    problems = P.check(text, manifest, h, rv, PROTOCOL)
    assert any("is not the current version" in p for p in problems)


def test_a_dropped_node_refuses_and_a_left_out_node_needs_a_reason():
    h = hierarchy()
    text, manifest = export(h)
    dropped = [r for r in manifest if r["node_id"] != "n00224"]
    assert any("n00224" in p and "not in the manifest" in p for p in run(h, manifest=dropped))
    for r in manifest:
        if r["node_id"] == "n00224":
            r["reason"] = ""
    assert any("left out with no reason" in p for p in run(h, manifest=manifest))


def test_scope_limits_the_completeness_rule():
    h = hierarchy()
    text, manifest = export(h)
    only = [r for r in manifest if r["status"] == "statement"]
    assert any("not in the manifest" in p for p in run(h, manifest=only))
    problems = run(h, manifest=only, scope=["n00182", "n00038"])
    assert problems == []


def test_an_uncertain_node_is_never_exported():
    h = hierarchy()
    node(h, "n00182")["alignment"] = "uncertain"
    rv = reviews(h)
    assert any("alignment uncertain is never exported" in p for p in run(h, rv))


def test_an_orphan_gets_only_missing_p749():
    h = hierarchy()
    text, manifest = export(h)
    q = node(h, "n00038")["qid"]
    extra = f'{q}|P17|Q30|S854|"{ORPHAN_URL}"|S813|{DATE}'
    manifest.insert(7, dict(manifest[0], line="8", statement=extra))
    problems = run(h, text=text + extra + "\n", manifest=manifest)
    assert any("only the missing P749" in p for p in problems)


def test_references_are_required_and_must_be_a_saved_page():
    h = hierarchy()
    text, manifest = export(h)
    bad = text.replace(f'S854|"{URL}"|S813|{DATE}', "", 1).replace("|\n", "\n")
    for r in manifest:
        if r["line"] == "5":
            r["statement"] = "LAST|P31|Q1183543"
    bad = text.replace(f'LAST|P31|Q1183543|S854|"{URL}"|S813|{DATE}', "LAST|P31|Q1183543")
    problems = run(h, text=bad, manifest=manifest)
    assert any("no reference URL" in p for p in problems) and any("no retrieval date" in p for p in problems)
    other = text.replace(f'LAST|P749|Q5146469|S854|"{URL}"', 'LAST|P749|Q5146469|S854|"https://evil.example/"')
    for r in manifest:
        r["statement"] = r["statement"].replace(f'LAST|P749|Q5146469|S854|"{URL}"', 'LAST|P749|Q5146469|S854|"https://evil.example/"')
    assert any("not one of the node's saved pages" in p for p in run(h, text=other, manifest=manifest))


def test_a_rebuilt_export_that_differs_refuses():
    h = hierarchy()
    text, _ = export(h)
    assert run(h, rebuilt=text) == []
    assert any("rebuilt export differs" in p for p in run(h, rebuilt=text.replace("Q30", "Q31")))


def test_protocol_missing_or_invalid_refuses(tmp_path):
    with pytest.raises(proto.ProtocolError):
        proto.load(tmp_path / "none.json")
    bad = tmp_path / "bad.json"
    for content in ("not json", json.dumps(dict(PROTOCOL, required_accepts=0)),
                    json.dumps({k: v for k, v in PROTOCOL.items() if k != "reject_blocks"}),
                    json.dumps(dict(PROTOCOL, sources=["prolific"]))):
        bad.write_text(content)
        with pytest.raises(proto.ProtocolError):
            proto.load(bad)


def test_the_repository_protocol_file_is_valid():
    assert proto.load()["required_accepts"] >= 1


def write_inputs(tmp_path, h):
    text, manifest = export(h)
    (tmp_path / "f.qs").write_text(text)
    with (tmp_path / "m.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=P.MANIFEST_COLUMNS)
        w.writeheader()
        w.writerows(manifest)
    (tmp_path / "h.json").write_text(json.dumps(h))
    with (tmp_path / "r.jsonl").open("w") as f:
        for r in reviews(h):
            f.write(json.dumps(r) + "\n")
    (tmp_path / "p.json").write_text(json.dumps(PROTOCOL))
    return [str(tmp_path / x) for x in ("f.qs", "m.csv", "h.json")] + ["--local", str(tmp_path / "r.jsonl"),
                                                                       "--protocol", str(tmp_path / "p.json")]


def test_cli_passes_with_no_rebuild_and_refuses_without_an_exporter(tmp_path):
    args = write_inputs(tmp_path, hierarchy())
    assert P.main(args + ["--no-rebuild"]) == 0
    assert P.main(args) == 1


def test_cli_refuses_without_a_protocol(tmp_path):
    args = write_inputs(tmp_path, hierarchy())
    (tmp_path / "p.json").unlink()
    assert P.main(args + ["--no-rebuild"]) == 1


def test_latest_verdict_uses_utc_time_across_bigquery_and_local_rows():
    from datetime import datetime, timezone
    h = hierarchy()
    rv = reviews(h)
    late_reject = review(h, "n00182", "shuo", "reject", rid="bq", pass_="shown")
    late_reject["reviewed_at"] = datetime(2026, 12, 8, 11, 0, tzinfo=timezone.utc)
    assert any("blocked by shuo: reject" in p for p in run(h, rv + [late_reject]))
