"""Week 6: every search before "new", two ways to decide, merges, and duplicates (fakes only)."""
import json
import re

import pytest

from wikidata_discover import alignment as al, hierarchy_file as hf, node_register as nr
from tests.test_hierarchy_file import World, by_name, llm, make_snapshot, snap_unit


# ── a fake Wikidata search service ───────────────────────────────────────

class FakeWikidata:
    """Answers the alignment queries from a small table. Records every query."""

    def __init__(self, items=None, prefix=None, fulltext=None, sites=None, broken=()):
        self.items = items or {}            # qid -> details
        self.prefix = prefix or {}          # text -> [qid]
        self.fulltext = fulltext or {}      # text -> [qid]
        self.sites = sites or {}            # url -> qid
        self.broken = set(broken)           # kinds that fail: "fulltext", ..., or "details"
        self.queries = []

    def __call__(self, q):
        self.queries.append(q)
        uri = lambda x: {"value": "http://www.wikidata.org/entity/" + x}
        if '"EntitySearch"' in q:
            if "prefix" in self.broken:
                raise RuntimeError("HTTP 500")
            text = json.loads(re.search(r"mwapi:search (\".*?\");", q).group(1))
            return [{"item": uri(x)} for x in self.prefix.get(text, [])]
        if '"Search"' in q:
            if "fulltext" in self.broken:
                raise RuntimeError("HTTP 500")
            text = json.loads(re.search(r"mwapi:srsearch (\".*?\");", q).group(1))
            return [{"item": uri(x)} for x in self.fulltext.get(text, [])]
        if "?site" in q and "wdt:P856 ?site" in q and "VALUES ?site" in q:
            urls = re.findall(r"<([^>]+)>", q.split("VALUES ?site")[1].split("}")[0])
            return [{"item": uri(self.sites[u])} for u in urls if u in self.sites]
        if "VALUES ?item" in q:
            if "details" in self.broken:
                raise RuntimeError("HTTP 504 after 3 retries")
            rows = []
            for x in re.findall(r"wd:(Q\d+)", q):
                d = self.items.get(x)
                if d:
                    rows.append({"item": uri(x), "label": {"value": d["label"]},
                                 **({"p31s": {"value": d["p31"]}} if d.get("p31") else {}),
                                 **({"p31Labels": {"value": d["p31_label"]}} if d.get("p31_label") else {})})
            return rows
        raise AssertionError("unexpected query: " + q[:80])


def unit(name="Wheelock College", **kw):
    return {"name": name, "unit_type": "school", "parent_name": "Boston University",
            "university": "Boston University", "website": None, "source_url": None, "aliases": [], **kw}


def chooser(choice=None, also=()):
    calls = []

    def fn(u, cands):
        calls.append([c["qid"] for c in cands])
        return {"choice": choice, "also_same_unit": list(also), "reason": "fake", "llm_call_ids": ["c1"],
                "provider": "fake"}
    fn.calls = calls
    return fn


# ── SPECS.md week 6 tests ────────────────────────────────────────────────

def test_a_unit_found_only_by_full_text_search_is_linked_not_new():
    wd = FakeWikidata(items={"Q4948183": {"label": "Boston University Wheelock College of Education"}},
                      fulltext={"Wheelock College": ["Q4948183"]})
    choose = chooser("Q4948183")
    r = al.align_unit(unit(), al.Searcher(wd), "choose", choose_fn=choose)
    assert r["status"] == "aligned" and r["qid"] == "Q4948183"
    assert r["candidates"][0]["found_by"] == ["fulltext"]
    only_prefix = al.align_unit(unit(), al.Searcher(wd), "choose", kinds=["prefix"], choose_fn=chooser("Q4948183"))
    assert only_prefix["status"] == "new"             # the old method would have called it new


def test_two_of_our_nodes_for_one_unit_under_two_names_are_merged(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    # Wikidata has "Department of Accounting" directly under the university (Q50); the LLM
    # names "Accounting Department" under the School of Law. Search finds Q50 in the tree.
    w.snap = make_snapshot([snap_unit("Q50", "Test University Department of Accounting", ["academic department"],
                                      [("Q1", "P361")])])
    w.answers["Q10"] = [llm("Accounting Department", "department")]
    wd = FakeWikidata(items={"Q50": {"label": "Test University Department of Accounting"}})
    deps = w.deps()
    deps.aligner = hf.SearchAligner(al.Searcher(wd), "choose", choose_fn=lambda u, c: {
        "choice": "Q50" if u["name"] == "Accounting Department" else None, "also_same_unit": [],
        "reason": "fake", "llm_call_ids": [], "provider": "fake"})
    w.deps = lambda: deps
    doc, _, _ = w.run()
    names = by_name(doc)
    assert "Test University Department of Accounting" not in names
    acc = names["Accounting Department"]
    assert acc["qid"] == "Q50" and acc["parents_shown"][0]["qid"] == "Q10"
    assert "Test University Department of Accounting" in acc["aliases"]
    assert doc["merged"] == [{"name": "Test University Department of Accounting", "qid": "Q50",
                              "origin": "snapshot", "merged_into": "Accounting Department",
                              "reason": "same QID Q50"}]


def test_two_wikidata_items_for_one_unit_are_flagged_and_not_merged():
    wd = FakeWikidata(items={"Q7": {"label": "Kent State University at Geauga"},
                             "Q8": {"label": "Kent State Geauga"}},
                      fulltext={"Kent State Geauga": ["Q7", "Q8"]})
    r = al.align_unit(unit("Kent State Geauga"), al.Searcher(wd), "choose", choose_fn=chooser("Q7", also=["Q8"]))
    assert r["qid"] == "Q7" and r["duplicates"] == ["Q7", "Q8"]
    # In yes-no mode, two yes answers choose neither, and the pair is flagged.
    yn = al.align_unit(unit("Kent State Geauga"), al.Searcher(wd), "yes-no", yes_no_fn=lambda u, c: {
        "same_unit": True, "reason": "fake", "llm_call_ids": [], "provider": "fake"})
    assert yn["qid"] is None and yn["status"] == "uncertain" and yn["duplicates"] == ["Q7", "Q8"]
    # Nothing is ever written to Wikidata: only read queries were sent.
    assert all(q.lstrip().upper().startswith("SELECT") for q in wd.queries)


def test_every_node_records_its_candidates_and_the_reason(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    wd = FakeWikidata(items={"Q60": {"label": "Test University School of Music"}},
                      fulltext={"School of Music": ["Q60"]})
    deps = w.deps()
    deps.aligner = hf.SearchAligner(al.Searcher(wd), "choose", choose_fn=chooser(None))
    w.deps = lambda: deps
    doc, _, _ = w.run()
    for n in doc["nodes"]:
        assert n["alignment_reason"], n["name"]
        assert isinstance(n["alignment_candidates"], list)
    music = by_name(doc)["School of Music"]
    assert music["alignment"] == "new"
    assert music["alignment_candidates"] == [{"qid": "Q60", "label": "Test University School of Music",
                                              "found_by": ["fulltext"], "chosen": False}]
    assert music["alignment_reason"].startswith("no item after every search")


def test_yes_no_mode_runs_behind_its_flag_and_the_default_is_unchanged():
    wd = FakeWikidata(items={"Q1": {"label": "A"}, "Q2": {"label": "B"}}, fulltext={"Wheelock College": ["Q1", "Q2"]})
    asked = []

    def yes_no(u, c):
        asked.append(c["qid"])
        return {"same_unit": c["qid"] == "Q2", "reason": "fake", "llm_call_ids": [], "provider": "fake"}
    choose = chooser("Q1")
    default = al.align_unit(unit(), al.Searcher(wd), choose_fn=choose, yes_no_fn=yes_no)
    assert default["qid"] == "Q1" and asked == [] and len(choose.calls) == 1
    yn = al.align_unit(unit(), al.Searcher(wd), "yes-no", choose_fn=choose, yes_no_fn=yes_no)
    assert yn["qid"] == "Q2" and asked == ["Q1", "Q2"] and len(choose.calls) == 1


# ── more rules ───────────────────────────────────────────────────────────

def test_a_failed_search_makes_a_unit_uncertain_never_new():
    wd = FakeWikidata(broken={"fulltext"})
    r = al.align_unit(unit(), al.Searcher(wd), choose_fn=chooser(None))
    assert r["status"] == "uncertain" and "fulltext" in r["search_errors"]


def test_new_only_after_every_search_kind_ran():
    wd = FakeWikidata()
    tree_asked = []
    r = al.align_unit(unit(website="https://wheelock.bu.edu"), al.Searcher(wd), choose_fn=chooser(None),
                      tree_fn=lambda u: tree_asked.append(1) or [])
    assert r["status"] == "new" and set(r["found"]) == set(al.SEARCH_KINDS) and tree_asked == [1]
    assert any("VALUES ?site" in q for q in wd.queries)                       # website search ran
    assert any('"EntitySearch"' in q and "Wheelock College" in q for q in wd.queries)
    assert any("Boston University Wheelock College" in q for q in wd.queries)  # university name in front


def test_the_university_and_the_parent_are_never_candidates():
    wd = FakeWikidata(items={"Q1": {"label": "Boston University"}, "Q9": {"label": "Wheelock"}},
                      fulltext={"Wheelock College": ["Q1", "Q9"]})
    choose = chooser(None)
    al.align_unit(unit(), al.Searcher(wd), choose_fn=choose, exclude={"Q1"})
    assert choose.calls == [["Q9"]]


def test_categories_and_people_are_not_shown_to_the_llm():
    wd = FakeWikidata(items={"Q3": {"label": "Category:Wheelock College"}, "Q4": {"label": "John Wheelock",
                                                                                 "p31": "Q5"}},
                      fulltext={"Wheelock College": ["Q3", "Q4"]})
    choose = chooser(None)
    r = al.align_unit(unit(), al.Searcher(wd), choose_fn=choose)
    assert choose.calls == [] and r["status"] == "new"


def test_a_choice_outside_the_list_is_never_used(monkeypatch):
    from wikidata_discover import llm_helpers
    monkeypatch.setattr(llm_helpers, "_align_json", lambda *a, **k: (
        {"choice": "Q999", "also_same_unit": ["Q888"], "reason": "x"}, [], "fake"))
    r = llm_helpers._decide_choose({"name": "X"}, [{"qid": "Q1"}])
    assert r["choice"] is None and r["also_same_unit"] == []


def test_other_names_turn_the_name_around():
    assert al.other_names("Department of Finance", []) == ["Finance Department"]
    assert "School of Law" in al.other_names("Law School", [])
    assert al.other_names("Stern", ["Stern"]) == []


def test_website_variants_cover_scheme_www_and_slash():
    vs = al.website_variants("https://www.stern.nyu.edu/")
    assert "https://www.stern.nyu.edu/" in vs and "http://stern.nyu.edu" in vs and len(vs) == 8


def test_every_search_response_is_saved_with_the_run(tmp_path):
    from wikidata_discover import run_log
    from tests.test_node_register import FakeBucket
    bucket = FakeBucket()
    log = run_log.RunLog("r1", "i1", bucket=bucket, results_dir=tmp_path)
    wd = FakeWikidata(fulltext={"Wheelock College": []})
    s = al.Searcher(wd, log=log)
    s.run(unit())
    saved = [k for k in bucket.objects if k.startswith("runs/r1/searches/")]
    assert len(saved) == s.queries > 0


def test_register_records_a_merge_and_retires_the_old_id():
    root = {"key": "root", "qid": "Q1", "name": "U", "parent_keys": [], "is_root": True}
    snapnode = {"key": "s", "qid": "Q50", "name": "U Department of Accounting", "parent_keys": ["root"]}
    llmnode = {"key": "l", "qid": None, "name": "Department of Accounting", "parent_keys": ["root"]}
    ids1, _, reg = nr.assign_ids(nr.empty_register("Q1"), [root, snapnode, llmnode], "r1")
    # Week 6: the LLM node gets Q50, and the Wikidata node is merged away (not passed).
    ids2, flags, reg2 = nr.assign_ids(reg, [root, dict(llmnode, qid="Q50")], "r2")
    survivor = ids2["l"]
    old = ({ids1["s"], ids1["l"]} - {survivor}).pop()
    assert reg2["merged"] == {old: survivor}
    ids3, flags3, reg3 = nr.assign_ids(reg2, [root, dict(llmnode, qid="Q50")], "r3")
    assert ids3["l"] == survivor and not flags3 and reg3["merged"] == {old: survivor}


def test_two_llm_units_on_one_qid_are_not_merged():
    nodes = [{"key": "a", "qid": "Q5", "origin": "llm and search", "name": "Center for Data Science", "level": 2,
              "parent_keys": ["x"], "flags": []},
             {"key": "b", "qid": "Q5", "origin": "llm and search", "name": "Center for Data Science", "level": 2,
              "parent_keys": ["y"], "flags": []}]
    kept, merged = hf.merge_same_qid(nodes)
    assert merged == [] and len(kept) == 2
    assert all(n["qid"] is None and n["search_status"] == "uncertain" and n["flags"] for n in kept)


def test_an_item_found_outside_the_snapshot_brings_its_subtree(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    sub = {"university_qid": "Q70", "units": {
        "Q70": snap_unit("Q70", "Conservatory of Music", ["music school"], depth=0),
        "Q71": snap_unit("Q71", "Department of Piano (Wikidata)", ["academic department"], [("Q70", "P749")])},
        "links": [{"child": "Q71", "parent": "Q70", "prop": "P749", "rank": "normal", "statement_id": "Q71-Q70",
                   "statement_on": "Q71", "qualifiers": {}, "parent_in_tree": True}]}
    wd = FakeWikidata(items={"Q70": {"label": "Conservatory of Music"}}, sites={"https://music.tu.edu": "Q70"})
    deps = w.deps()
    deps.aligner = hf.SearchAligner(al.Searcher(wd), "choose", take_subtree=lambda q: sub,
                                    choose_fn=lambda u, c: {"choice": "Q70" if u["name"] == "School of Music" else None,
                                                            "also_same_unit": [], "reason": "fake",
                                                            "llm_call_ids": [], "provider": "fake"})
    w.deps = lambda: deps
    doc, _, _ = w.run()
    music = by_name(doc)["School of Music"]
    assert music["qid"] == "Q70" and music["alignment"] == "orphan"     # no P749 to the university
    assert by_name(doc)["Department of Piano (Wikidata)"]["parent_ids"] == [music["node_id"]]
    assert doc["alignment"]["subtrees_added"] == [{"qid": "Q70", "units_added": 2}]


def test_details_come_one_row_per_item_with_joined_values():
    rows = [{"item": {"value": "http://www.wikidata.org/entity/Q5"}, "label": {"value": "X School"},
             "aliases": {"value": "XS|X"}, "p31s": {"value": "Q3918|Q1"}, "p31Labels": {"value": "university"},
             "parents": {"value": "Q9"}, "sites": {"value": "https://x.edu"}}]
    d = al.parse_details(rows)["Q5"]
    assert d["aliases"] == ["XS", "X"] and d["p31_qids"] == ["Q3918", "Q1"] and d["parent_qids"] == ["Q9"]
    assert d["countries"] == [] and d["websites"] == ["https://x.edu"]
    assert "GROUP BY ?item" in al.details_query(["Q5"])


def test_search_queries_stop_after_one_result_page():
    for q in (al.prefix_query("College of Education"), al.fulltext_query("College of Education")):
        assert 'wikibase:limit "once"' in q


def test_generic_hits_never_push_a_precise_hit_out_of_the_candidate_list():
    generic = [f"Q{i}" for i in range(100, 114)]                # 14 unrelated "College of Business" items
    found = {"prefix": generic[:7], "fulltext": generic[7:], "university_name": ["Q5"], "tree": ["Q5"]}
    details = {q: {"qid": q, "label": q} for q in generic + ["Q5"]}
    pool = al.candidate_pool(found, details, al.SEARCH_KINDS)
    assert len(pool) == al.MAX_CANDIDATES and pool[0]["qid"] == "Q5"
    assert pool[0]["found_by"] == ["university_name", "tree"]


# ── review of pull request 27: a failure leaves one unit uncertain, never stops the run ──

def _no_provider(call_ids=()):
    from wikidata_discover import llm_helpers

    def fn(*a, **k):
        e = llm_helpers.LLMUnavailable("no provider could make the alignment decision")
        e.llm_call_ids = list(call_ids)
        raise e
    return fn


def test_a_failed_decision_makes_a_unit_uncertain_never_new():
    wd = FakeWikidata(items={"Q9": {"label": "BU Wheelock College"}}, fulltext={"Wheelock College": ["Q9"]})
    r = al.align_unit(unit(), al.Searcher(wd), choose_fn=_no_provider(["c1", "c2"]))
    assert r["status"] == "uncertain" and r["qid"] is None
    assert r["decision_error"].startswith("LLMUnavailable")
    assert "not called new" in r["reason"] and r["llm_call_ids"] == ["c1", "c2"]   # the failed calls
    assert r["candidates"] == [{"qid": "Q9", "label": "BU Wheelock College", "found_by": ["fulltext"],
                                "chosen": False}]


def test_a_failed_yes_no_answer_keeps_the_earlier_calls_and_makes_the_unit_uncertain():
    wd = FakeWikidata(items={"Q1": {"label": "A"}, "Q2": {"label": "B"}}, fulltext={"Wheelock College": ["Q1", "Q2"]})

    def yes_no(u, c):
        if c["qid"] == "Q2":
            _no_provider(["c2"])()
        return {"same_unit": True, "reason": "fake", "llm_call_ids": ["c1"], "provider": "fake"}
    r = al.align_unit(unit(), al.Searcher(wd), "yes-no", yes_no_fn=yes_no)
    assert r["status"] == "uncertain" and r["qid"] is None and r["llm_call_ids"] == ["c1", "c2"]


def test_a_deadline_still_stops_the_attempt():
    from wikidata_discover import llm_helpers
    wd = FakeWikidata(items={"Q9": {"label": "BU Wheelock College"}}, fulltext={"Wheelock College": ["Q9"]})

    def late(*a, **k):
        raise llm_helpers.LLMDeadline("no time left")
    with pytest.raises(llm_helpers.LLMDeadline):
        al.align_unit(unit(), al.Searcher(wd), choose_fn=late)


def test_a_failed_details_query_makes_a_unit_uncertain_never_new():
    wd = FakeWikidata(fulltext={"Wheelock College": ["Q9"]}, broken={"details"})
    choose = chooser("Q9")
    r = al.align_unit(unit(), al.Searcher(wd), choose_fn=choose)
    assert r["status"] == "uncertain" and r["qid"] is None and "details" in r["search_errors"]
    assert choose.calls == []                       # nothing to show the AI without the details
    # With no QIDs found, no details query is sent, so nothing can fail: the unit is new.
    empty = al.align_unit(unit(), al.Searcher(FakeWikidata(broken={"details"})), choose_fn=chooser(None))
    assert empty["status"] == "new"


def test_one_failed_decision_or_details_query_does_not_stop_the_hierarchy_file(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    wd = FakeWikidata(items={"Q60": {"label": "Test University School of Music"}},
                      fulltext={"School of Music": ["Q60"]})
    deps = w.deps()
    deps.aligner = hf.SearchAligner(al.Searcher(wd), "choose", choose_fn=_no_provider())
    w.deps = lambda: deps
    doc, _, _ = w.run()
    music = by_name(doc)["School of Music"]
    assert music["alignment"] == "uncertain" and "no AI could make the decision" in music["alignment_reason"]

    w2 = World(tmp_path / "second", monkeypatch)
    deps2 = w2.deps()
    deps2.aligner = hf.SearchAligner(al.Searcher(FakeWikidata(fulltext={"School of Music": ["Q60"]},
                                                              broken={"details"})),
                                     "choose", choose_fn=chooser("Q60"))
    w2.deps = lambda: deps2
    doc2, _, _ = w2.run()
    music2 = by_name(doc2)["School of Music"]
    assert music2["alignment"] == "uncertain" and "details" in music2["alignment_reason"]


def test_the_same_decision_asked_twice_at_once_is_sent_once(tmp_path, monkeypatch):
    """Two A1 candidate sets can give one prompt. Run at the same time, they must share
    one answer, not send two calls that can disagree."""
    import threading
    import time as _time
    from wikidata_discover import config, llm_helpers as lh
    monkeypatch.setattr(lh, "_CACHE_DIR", tmp_path)
    monkeypatch.setattr(config, "OPENAI_API_KEY", "k")
    monkeypatch.setattr(config, "ONLY_PROVIDER", "openai")
    sent = []

    class R:
        output = ["x"]

        def __init__(self, n):
            self.output_text = json.dumps({"choice": "Q1" if n == 1 else "none", "also_same_unit": [],
                                           "reason": f"answer {n}"})

    class Client:
        def with_options(self, **kw):
            return self

        class responses:
            @staticmethod
            def create(**kw):
                sent.append(1)
                n = len(sent)
                _time.sleep(0.2)            # both threads are inside the call at once without the lock
                return R(n)
    monkeypatch.setattr(lh, "_get_openai_client", lambda: Client())
    cands = [{"qid": "Q1", "label": "A"}]
    out = []
    threads = [threading.Thread(target=lambda: out.append(lh._decide_choose({"name": "X"}, cands)))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(sent) == 1
    assert [r["choice"] for r in out] == ["Q1", "Q1"]
    # A different prompt is not held back by the lock of another prompt.
    lh._decide_choose({"name": "Y"}, cands)
    assert len(sent) == 2


# ── 2026-12-08: scholarly articles (no label, no P31 in the query service) ──

def test_searches_keep_the_first_7_items_with_a_label_or_p31_in_service_order():
    for q in (al.prefix_query("Electrical Engineering"), al.fulltext_query("Electrical Engineering")):
        assert 'wikibase:limit "once"' in q and f'"{al.SEARCH_PAGE}"' in q
        assert "rdfs:label ?anyLabel" in q and "wdt:P31 ?anyType" in q and "||" in q
        assert "wikibase:apiOrdinal true" in q and q.endswith(f"ORDER BY ?ordinal LIMIT {al.PER_SEARCH}")


def test_electrical_engineering_is_not_linked_to_a_scholarly_article():
    # Caltech pilot discover-20261208T064358Z-9fd4e1: the university-name search found
    # Q138318146 (an article on building energy demand), and the decision chose it. Q114878394
    # and Q113877735, named in its duplicate flag, are articles too. In the query service all
    # three have no label and no P31; Computation and Neural Systems (Q16950790) has a label
    # and no P31, and stays.
    found = {"prefix": [], "fulltext": ["Q113877735"], "university_name": ["Q138318146", "Q114878394"],
             "other_names": ["Q16950790"], "website": [], "tree": []}
    details = {q: {"qid": q, "label": None, "p31_qids": [], "p31": []} for q in ("Q138318146", "Q114878394", "Q113877735")}
    details["Q16950790"] = {"qid": "Q16950790", "label": "Computation and Neural Systems", "p31_qids": [], "p31": []}
    pool = al.candidate_pool(found, details, al.SEARCH_KINDS)
    assert [c["qid"] for c in pool] == ["Q16950790"]
    seen = []
    out = al.align_unit({"name": "Electrical Engineering", "university": "California Institute of Technology"},
                        searcher=None, found={**found, "other_names": []}, errors={}, details=details,
                        choose_fn=lambda unit, cands: (seen.append(cands), {"qid": None, "duplicates": [], "reason": "none"})[1])
    assert out["qid"] is None and out["candidates"] == [] and seen == []     # nothing left to ask about
    assert out["status"] == "new"
