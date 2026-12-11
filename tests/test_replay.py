"""Week 8: a replay reads every input from the run folder, sends nothing, and gives identical numbers."""
import json

import pytest

from wikidata_discover import config, fetcher, hierarchy_file as hf, llm_helpers, node_register as nr
from wikidata_discover import replay, run_log, sparql_helpers, subunits
from tests.test_hierarchy_file import World


class Net(World):
    """The made-up university, with every network answer behind the replay guard."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.sent = []

    def _send(self, what):
        config.check_replay(what)        # raises in a strict replay
        self.sent.append(what)

    def extract(self, unit):             # an LLM call behind the cache, like _subunits_from
        who = unit.get("qid") or unit["label"]
        key = "fake-extract-" + replay.key_of("unit", who)
        cached = llm_helpers._load_cache(key)
        if cached is None:
            self._send(f"llm {who}")
            cached = [dict(u) for u in self.answers.get(who, [])]
            llm_helpers._save_cache(key, cached)
        return [dict(u) for u in cached], "anthropic", [f"call-{who}"]

    def fetch_unit(self, qid):
        self._send(f"unit {qid}")
        return super().fetch_unit(qid)

    def fetch_page(self, url):
        self._send(f"page {url}")
        html = f"<html><body>Test University units: School of Law, School of Art, {url}</body></html>"
        return fetcher.FetchResult(url=url, outcome="ok", final_url=url, status=200,
                                   content=html.encode(), content_type="text/html; charset=utf-8")

    def net_deps(self, log):
        def snapshot(q):
            self._send(f"snapshot {q}")
            return json.loads(json.dumps(self.snap))

        def countries(qids):
            self._send("countries")
            return {q: {"qid": "Q30", "label": "United States"} for q in qids}

        def is_university(q):
            self._send(f"is_university {q}")
            return q == "Q99"
        return hf.Deps(take_snapshot=snapshot, fetch_unit=self.fetch_unit, extract=self.extract,
                       pages=subunits.CitedPages(log, fetch=self.fetch_page), countries=countries,
                       is_university=is_university, study_away=self.study_away)


@pytest.fixture
def net(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_helpers, "_CACHE_DIR", tmp_path / "cache_first_run")
    llm_helpers.cache_paths_touched.clear()
    yield Net(tmp_path, monkeypatch)
    replay.strict_guards(False)


def record_run(net):
    log = run_log.RunLog("r1", "inv1", bucket=net.bucket, bq_client=None, results_dir=net.tmp)
    rec = replay.Recorder(log)
    deps = replay.wire(net.net_deps(log), rec, None)
    store = nr.RegisterStore(net.bucket, net.tmp / "hierarchy")
    s = hf.run_university("Q1", 2, log, store, deps, out_dir=net.tmp / "first")
    rec.upload_cache()
    return json.loads((net.tmp / "first" / "Q1.json").read_text()), s


def replay_run(net, monkeypatch, strict=True):
    sent_before = len(net.sent)
    log = run_log.RunLog("r2", "inv2", bucket=net.bucket, bq_client=None, results_dir=net.tmp)
    rp = replay.Replayer(replay.RunFolder("r1", net.bucket, net.tmp / "none"), strict=strict)
    cache = net.tmp / "cache_replay"
    monkeypatch.setattr(llm_helpers, "_CACHE_DIR", cache)
    rp.restore_cache(cache)
    store = rp.register_copy("Q1")
    replay.strict_guards(strict)
    deps = replay.wire(net.net_deps(log), replay.Recorder(log), rp)
    s = hf.run_university("Q1", 2, log, store, deps, out_dir=net.tmp / "replay")
    replay.strict_guards(False)
    return json.loads((net.tmp / "replay" / "Q1.json").read_text()), s, net.sent[sent_before:], store, rp


def view(doc):
    keep = ("node_id", "name", "unit_type", "parent_ids", "qid", "alignment", "node_version", "flags", "country")
    return [{k: n.get(k) for k in keep} for n in doc["nodes"]], doc["left_out"]


def test_a_strict_replay_sends_nothing_and_gives_identical_numbers(net, monkeypatch):
    first, s1 = record_run(net)
    assert net.sent                                   # the first run did use the network
    register_before = dict(net.bucket.objects)
    again, s2, sent, store, rp = replay_run(net, monkeypatch)
    assert sent == []
    assert view(again) == view(first)
    for k in ("nodes", "by_level", "by_type", "by_alignment", "left_out", "with_saved_page", "with_flags"):
        assert s2[k] == s1[k], k
    assert rp.misses == [] and rp.hits > 0


def test_a_replay_never_writes_the_register(net, monkeypatch):
    record_run(net)
    reg = net.bucket.objects[nr.REGISTER_NAME.format(qid="Q1")]
    _, _, _, store, _ = replay_run(net, monkeypatch)
    assert net.bucket.objects[nr.REGISTER_NAME.format(qid="Q1")] == reg
    assert store.writes_refused == 1


def test_a_strict_replay_stops_on_a_missing_input(net, monkeypatch):
    record_run(net)
    gone = [n for n in net.bucket.objects if n.startswith("runs/r1/replay/unit/")][0]
    del net.bucket.objects[gone]
    with pytest.raises(config.ReplayMiss):
        replay_run(net, monkeypatch)


def test_a_replay_without_strict_asks_again_for_a_missing_input(net, monkeypatch):
    record_run(net)
    gone = [n for n in net.bucket.objects if n.startswith("runs/r1/replay/unit/")][0]
    del net.bucket.objects[gone]
    _, _, sent, _, rp = replay_run(net, monkeypatch, strict=False)
    assert len(rp.misses) == 1 and len(sent) == 1


def test_the_llm_cache_files_go_to_the_run_folder_and_results_cache_is_not_used(net, monkeypatch):
    record_run(net)
    assert any(n.startswith("runs/r1/cache/fake-extract-") for n in net.bucket.objects)
    replay_run(net, monkeypatch)
    assert not (net.tmp / "cache").exists()


def test_strict_guards_stop_every_way_out(monkeypatch):
    replay.strict_guards(True)
    try:
        with pytest.raises(config.ReplayMiss):
            sparql_helpers._get("SELECT ?x WHERE {}")
        with pytest.raises(config.ReplayMiss):
            fetcher.fetch("https://example.edu/")
        for get in (llm_helpers._get_openai_client, llm_helpers._get_anthropic_client,
                    llm_helpers._get_gemini_client):
            with pytest.raises(config.ReplayMiss):
                get()
    finally:
        replay.strict_guards(False)


def test_a_failed_lookup_handler_cannot_swallow_a_miss():
    assert not issubclass(config.ReplayMiss, Exception)


def test_pages_survive_the_round_trip_byte_for_byte():
    r = fetcher.FetchResult(url="u", outcome="ok", final_url="f", status=200, content=b"\x00\xffabc",
                            content_type="text/html", hops=[("u", "1.2.3.4")])
    back = replay.page_from_json(json.loads(json.dumps(replay.page_to_json(r))))
    assert back == r


def test_the_saved_settings_are_found_again_by_the_replay(net):
    """The settings (replay/setup/run.json) are saved and loaded under the same key. Before
    2026-12-08 the loader hashed "run" and a strict replay of every real run stopped here."""
    log = run_log.RunLog("r1", "inv1", bucket=net.bucket, bq_client=None, results_dir=net.tmp)
    settings = {"extract": None, "expand": ["School of Business"], "decide": "choose", "depth": 2, "apply_rules": True}
    replay.Recorder(log).save("setup", "run", settings)
    assert any(n.endswith("replay/setup/run.json") for n in net.bucket.objects)
    rp = replay.Replayer(replay.RunFolder("r1", net.bucket, net.tmp / "none"), strict=True)
    assert rp.load("setup", "run") == settings
    assert replay.key_of("page", "https://u.edu/a") != "https://u.edu/a"      # URLs are still hashed


def test_a_strict_replay_with_the_modeling_rules_gives_identical_numbers(net, monkeypatch):
    monkeypatch.setattr(hf, "APPLY_RULES", True)
    first, s1 = record_run(net)
    again, s2, sent, _, rp = replay_run(net, monkeypatch)
    assert sent == [] and rp.misses == []
    assert view(again) == view(first)
    assert s2["modeling_rules"] == s1["modeling_rules"]
