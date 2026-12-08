"""Week 8: the extraction setup behind discover --extract.

Two modes:
  one    one provider, run SAMPLES times (sample 1, 2, ...), the lists merged by MERGE.
         Default: Shuo's week 6 choice: Anthropic, web search on, no judge, 3 samples.
  judge  two generators (one sample each), the lists merged by name, then one judge
         keeps the real units (LLMHelper.judge_sampled, sample 1).

Merge rules for the samples of mode "one":
  union  keep every unit that any sample names (the rule: decided by Anya, 2026-12-08)
  2of3   keep a unit that at least 2 samples name (a majority of 3; kept as a switch)

Each sample is its own LLM call with its own cache file: the sample number is part of the
request, so it is in the cache key (llm_helpers.SUBUNIT_SAMPLE). Two units are the same
when their normalized names match (modeling_rules.norm). The merged unit keeps the fields of
the first sample that named it, and records which samples named it in "named_by_samples".
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from wikidata_discover import config, llm_helpers
from wikidata_discover.modeling_rules import norm

MERGES = ("union", "2of3")


@dataclass
class ExtractSetup:
    mode: str = "one"                     # one | judge
    provider: str = "anthropic"           # mode one
    samples: int = 3                      # mode one
    merge: str = "union"                  # mode one: union | 2of3
    generators: Tuple[str, str] = ("openai", "anthropic")   # mode judge
    judge: str = "gemini"                 # mode judge

    def check(self) -> None:
        if self.mode not in ("one", "judge"):
            raise ValueError(f"--extract must be one or judge, got {self.mode!r}")
        if self.merge not in MERGES:
            raise ValueError(f"--merge must be one of {', '.join(MERGES)}, got {self.merge!r}")
        if self.samples < 1:
            raise ValueError("--samples must be 1 or more")
        if self.mode == "one" and self.merge == "2of3" and self.samples < 2:
            raise ValueError("--merge 2of3 needs --samples 2 or more")
        if self.mode == "judge" and (len(self.generators) != 2 or len(set(self.generators)) != 2):
            raise ValueError("--extract judge needs two different --generators")

    def record(self) -> dict:
        """What the runs row records."""
        d = asdict(self)
        d["generators"] = list(self.generators)
        return d


def min_votes(merge: str, samples: int) -> int:
    """How many samples must name a unit for it to be kept. Pure."""
    return 1 if merge == "union" else 2


def merge_lists(lists: List[List[dict]], merge: str = "union") -> List[dict]:
    """Merge sample lists by normalized name. Order: first appearance. Pure."""
    need = min_votes(merge, len(lists))
    first: Dict[str, dict] = {}
    votes: Dict[str, List[int]] = {}
    for i, units in enumerate(lists, start=1):
        for u in units or []:
            k = norm(u.get("name") or "")
            if not k:
                continue
            if k not in first:
                first[k] = dict(u)
            if i not in votes.setdefault(k, []):
                votes[k].append(i)
    out = []
    for k, u in first.items():
        if len(votes[k]) >= need:
            u["named_by_samples"] = votes[k]
            out.append(u)
    return out


def _one_provider(unit: dict, provider: str, sample: Optional[int]) -> Tuple[List[dict], List[str]]:
    """One provider alone, one sample. Restores the global settings it changes."""
    old_only, old_sample = config.ONLY_PROVIDER, llm_helpers.SUBUNIT_SAMPLE
    try:
        config.ONLY_PROVIDER, llm_helpers.SUBUNIT_SAMPLE = provider, sample
        units = llm_helpers.LLMHelper.extract_subunits(unit)
        return units, list(llm_helpers.last_subunit_call_ids)
    finally:
        config.ONLY_PROVIDER, llm_helpers.SUBUNIT_SAMPLE = old_only, old_sample


def make_extract(setup: ExtractSetup, call_one: Callable = _one_provider,
                 judge: Callable = None) -> Callable[[dict], Tuple[List[dict], str, List[str]]]:
    """The function hierarchy_file.Deps.extract calls: unit -> (units, provider, llm_call_ids).
    call_one(unit, provider, sample) and judge(label, names, provider, level) are injectable
    for tests."""
    setup.check()
    judge = judge or (lambda label, names, prov, level: llm_helpers.LLMHelper.judge_sampled(
        label, names, prov, 1, "", level))

    def extract(unit: dict):
        if setup.mode == "one":
            lists, ids = [], []
            for s in range(1, setup.samples + 1):
                units, call_ids = call_one(unit, setup.provider, s)
                lists.append(units)
                ids += call_ids
            name = f"{setup.provider} x{setup.samples} {setup.merge}"
            return merge_lists(lists, setup.merge), name, ids
        lists, ids = [], []
        for g in setup.generators:
            units, call_ids = call_one(unit, g, None)
            lists.append(units)
            ids += call_ids
        merged = merge_lists(lists, "union")
        level = "school" if unit.get("is_university") else "department"
        kept = judge(unit.get("label") or "", [u["name"] for u in merged], setup.judge, level)
        if kept is None:
            raise ValueError(f"the {setup.judge} judge gave no valid answer for {unit.get('label')!r}")
        if llm_helpers.last_judge_call_id:
            ids.append(llm_helpers.last_judge_call_id)
        keep = {norm(k) for k in kept}
        name = f"{' + '.join(setup.generators)}, {setup.judge} judge"
        return [u for u in merged if norm(u["name"]) in keep], name, ids

    return extract
