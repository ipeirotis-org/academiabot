"""Week 8 check: the rules decided with Panos (2026-12-08) on the 97 "uncertain" NYU nodes.

The week 6 run cannot be replayed strictly: runs before week 8 kept no pages, unit lists,
or LLM cache files in the run folder. So this check reapplies the new rules to the saved
week 6 hierarchy file and its snapshot (no AI call, no Wikidata request, no page fetch):

  1. Each node that week 6 left "uncertain" because it shared a QID gets that QID back
     (it is named in the node's flag).
  2. hierarchy_file.merge_same_qid(by_evidence=True): rule Q1.
  3. modeling_rules.apply_to_tree: rules Q6 (scope) and the rest. The saved file keeps no
     page text, so Q4 has no school evidence here; Q4 is not part of the 97.

Inputs: results/runs/<RUN_ID>/hierarchy/Q49210.json (or --hierarchy) and the run's
snapshot (gs://academiabot/runs/<RUN_ID>/hierarchy/Q49210/snapshot.json, or --snapshot).
Writes results/week8/rules_check_97.csv: one row per node of the 97, with its outcome.

  python -m wikidata_discover.scripts.week8_rules_check [--snapshot PATH]
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
from pathlib import Path
from typing import Dict, List

from wikidata_discover import hierarchy_file as hf, modeling_rules as mr
from wikidata_discover.scripts.week7_oddities import RUN_ID, load_snapshot, removed_qid

RESULTS = Path(__file__).resolve().parents[1] / "results"
COLUMNS = ["node_id", "name", "parents", "qid", "outcome", "detail", "new_alignment"]
SAME_QID = re.compile(r"same QID (Q\d+) as another unit")


def to_tree(hierarchy: dict, snap: dict) -> dict:
    """The saved file's nodes in the form build_tree gives, with the week 6 QID restored. Pure."""
    nodes = []
    for n in hierarchy["nodes"]:
        nodes.append({
            "key": n["node_id"], "is_root": n.get("alignment") == "root", "level": n["level"], "name": n["name"],
            "aliases": list(n.get("aliases") or []), "unit_type": n["unit_type"], "in_scope": n.get("in_scope"),
            "origin": n["origin"], "parent_keys": list(n.get("parent_ids") or []), "qid": removed_qid(n) or None,
            "website": n.get("website"), "source_url": n.get("source_url"), "llm_call_ids": n.get("llm_call_ids") or [],
            "alignment_candidates": n.get("alignment_candidates") or [],
            "flags": [f for f in n.get("flags") or [] if not SAME_QID.match(f)],
            "match_reason": n.get("alignment_reason"), "search_status": n.get("search_status") or "aligned",
            "external_parents": {p["node_id"]: {"qid": p["qid"], "name": p["name"]}
                                 for p in n.get("parents_shown") or [] if "/" in p["node_id"]}})
    return {"snapshot": snap, "root": next(n for n in nodes if n["is_root"]), "nodes": nodes,
            "left_out": [], "merged": []}


def new_alignment(n: dict, by_key: Dict[str, dict], snap: dict) -> str:
    parents = [{"key": k, "qid": (by_key.get(k) or {}).get("qid") or (n.get("external_parents") or {}).get(k, {}).get("qid")}
               for k in n["parent_keys"]]
    links = hf.parent_links({"qid": n.get("qid")}, parents, snap)
    return hf.alignment_of({"qid": n.get("qid"), "parent_links": links, "match_reason": n.get("match_reason"),
                            "search_status": n.get("search_status")})[0]


def check(hierarchy: dict, snap: dict) -> List[dict]:
    """One row per week 6 uncertain node: resolved (merged, or one node with its QID back),
    left out by a scope rule, or still flagged, with the reason. Pure."""
    targets = {n["node_id"]: n for n in hierarchy["nodes"] if n.get("alignment") == "uncertain"
               and any(SAME_QID.match(f) for f in n.get("flags") or [])}
    tree = to_tree(hierarchy, snap)
    names = {n["key"]: n["name"] for n in tree["nodes"]}
    tree["nodes"], tree["merged"] = hf.merge_same_qid(tree["nodes"], by_evidence=True)
    merged = {m["key"]: m for m in tree["merged"]}
    mr.apply_to_tree(tree, hierarchy["university_qid"])
    kept = {n["key"]: n for n in tree["nodes"]}
    left = {}
    for l in tree["left_out"]:
        left.setdefault(l["name"], l["reason"])
    rows = []
    for nid, old in targets.items():
        parents = "; ".join(names.get(p, p) for p in old.get("parent_ids") or [])
        q = removed_qid(old)
        row = {"node_id": nid, "name": old["name"], "parents": parents, "qid": q, "new_alignment": ""}
        survivor_key = nid
        while survivor_key in merged:
            survivor_key = merged[survivor_key]["merged_into_key"]
        if survivor_key not in kept:
            reason = left.get(names.get(survivor_key)) or left.get(old["name"]) or "left out"
            if survivor_key != nid:
                reason = f"merged into {survivor_key} '{names.get(survivor_key)}', which was left out: {reason}"
            row.update(outcome="left out", detail=reason)
        else:
            s = kept[survivor_key]
            if s.get("qid"):
                via = merged[nid]["merge_reason"] if nid in merged else (
                    f"one node with {len(s['parent_keys'])} parents (the others merged into it)")
                row.update(outcome="resolved", detail=(f"merged into {s['key']} '{s['name']}': " if nid in merged else "")
                           + via + "; parents now " + "; ".join(names.get(p, p) for p in s["parent_keys"]),
                           new_alignment=new_alignment(s, kept, snap))
            else:
                flag = next((f for f in s["flags"] if SAME_QID.match(f)), "")
                row.update(outcome="still flagged", detail=(f"merged into {s['key']}; " if nid in merged else "") + flag)
        rows.append(row)
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hierarchy", default=str(RESULTS / "runs" / RUN_ID / "hierarchy" / "Q49210.json"))
    ap.add_argument("--snapshot", default=None, help="local copy of the run's snapshot.json")
    ap.add_argument("--out", default=str(RESULTS / "week8" / "rules_check_97.csv"))
    a = ap.parse_args(argv)
    hierarchy = json.loads(Path(a.hierarchy).read_text())
    if hierarchy["run_id"] != RUN_ID:
        raise SystemExit(f"expected the week 6 replay run {RUN_ID}, got {hierarchy['run_id']}")
    rows = check(hierarchy, load_snapshot(a.snapshot))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    by = collections.Counter(r["outcome"] for r in rows)
    print(f"{len(rows)} uncertain nodes: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
    print("new alignment of the resolved: " + ", ".join(
        f"{k} {v}" for k, v in sorted(collections.Counter(r["new_alignment"] for r in rows if r["new_alignment"]).items())))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
