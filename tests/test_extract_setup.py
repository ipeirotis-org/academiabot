"""Week 8: discover --extract (extraction setup, samples, merge rule)."""
import argparse

import pytest

from wikidata_discover import cli, llm_helpers
from wikidata_discover import extract_setup as xs


def U(*names):
    return [{"name": n, "unit_type": "department"} for n in names]


def test_union_keeps_every_name_and_records_samples():
    out = xs.merge_lists([U("Economics", "History"), U("economics", "Art"), U("History")], "union")
    assert [u["name"] for u in out] == ["Economics", "History", "Art"]
    assert out[0]["named_by_samples"] == [1, 2] and out[2]["named_by_samples"] == [2]


def test_2of3_keeps_only_names_two_samples_give():
    out = xs.merge_lists([U("Economics", "History"), U("Economics", "Art"), U("History")], "2of3")
    assert [u["name"] for u in out] == ["Economics", "History"]


def test_a_name_twice_in_one_sample_is_one_vote():
    assert xs.merge_lists([U("Art", "Art"), U(), U()], "2of3") == []


def test_default_setup_is_shuos_choice_anthropic_three_samples_union():
    s = xs.ExtractSetup()
    assert (s.mode, s.provider, s.samples, s.merge) == ("one", "anthropic", 3, "union")


def test_mode_one_asks_each_sample_number_once_and_merges():
    calls = []

    def call_one(unit, provider, sample):
        calls.append((provider, sample))
        return U(f"Unit {sample}", "Shared"), [f"c{sample}"]
    units, prov, ids = xs.make_extract(xs.ExtractSetup(), call_one=call_one)({"label": "X"})
    assert calls == [("anthropic", 1), ("anthropic", 2), ("anthropic", 3)]
    assert [u["name"] for u in units] == ["Unit 1", "Shared", "Unit 2", "Unit 3"]
    assert ids == ["c1", "c2", "c3"] and prov == "anthropic x3 union"


def test_mode_judge_unions_two_generators_then_keeps_the_judges_names():
    calls = []

    def call_one(unit, provider, sample):
        calls.append((provider, sample))
        return (U("Law", "Career Office") if provider == "openai" else U("Law", "Medicine")), []
    judged = []

    def judge(label, names, provider, level):
        judged.append((names, provider, level))
        return ["Law", "Medicine"]
    setup = xs.ExtractSetup(mode="judge", generators=("openai", "anthropic"), judge="gemini")
    units, prov, _ = xs.make_extract(setup, call_one=call_one, judge=judge)({"label": "U", "is_university": True})
    assert calls == [("openai", None), ("anthropic", None)]
    assert judged == [(["Law", "Career Office", "Medicine"], "gemini", "school")]
    assert [u["name"] for u in units] == ["Law", "Medicine"]


def test_bad_setups_are_refused():
    for s in (xs.ExtractSetup(merge="majority"), xs.ExtractSetup(samples=1, merge="2of3"),
              xs.ExtractSetup(mode="judge", generators=("openai", "openai"))):
        with pytest.raises(ValueError):
            s.check()


def test_sample_number_is_in_the_cache_key(monkeypatch):
    keys = []
    monkeypatch.setattr(llm_helpers, "_load_cache", lambda k: keys.append(k) or [])
    monkeypatch.setattr(llm_helpers, "_record_cache_hit", lambda call, key: None)
    unit = {"qid": "Q1", "label": "Caltech", "parent_label": None, "website": None, "country": None}
    for s in (None, 1, 2):
        monkeypatch.setattr(llm_helpers, "SUBUNIT_SAMPLE", s)
        llm_helpers._subunits_from("anthropic", unit, "only_anthropic")
    assert len(set(keys)) == 3


def test_cli_without_extract_gives_the_default_and_restores_globals(monkeypatch):
    args = argparse.Namespace(extract=None, extract_provider="anthropic", samples=3, merge="union",
                              generators=["openai", "anthropic"], judge="gemini")
    assert cli.extract_setup_from(args).record()["samples"] == 3
    monkeypatch.setattr(llm_helpers.LLMHelper, "extract_subunits", staticmethod(lambda unit: U("A")))
    before = (cli.config.ONLY_PROVIDER, llm_helpers.SUBUNIT_SAMPLE)
    xs._one_provider({"label": "x"}, "anthropic", 2)
    assert (cli.config.ONLY_PROVIDER, llm_helpers.SUBUNIT_SAMPLE) == before
