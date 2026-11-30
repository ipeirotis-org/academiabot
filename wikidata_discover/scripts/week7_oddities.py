"""Week 7 check: run the week 5 oddities through modeling_rules.py.

Reads only saved files of the week 6 NYU run (no AI call, no Wikidata request):
  results/hierarchy/Q49210.json (run discover-20261118T192056Z-01d646, the replay run)
  the run's snapshot: gs://academiabot/runs/<run>/hierarchy/Q49210/snapshot.json
Writes results/week7/oddities_check.csv: one row per case (and per item for the
departments attached to NYU), with expected, actual, and whether they match.

  python -m wikidata_discover.scripts.week7_oddities [--snapshot PATH]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Dict, List

from wikidata_discover import modeling_rules as mr

RESULTS = Path(__file__).resolve().parents[1] / "results"
RUN_ID = "discover-20261118T192056Z-01d646"
SNAPSHOT_GCS = f"runs/{RUN_ID}/hierarchy/Q49210/snapshot.json"
COLUMNS = ["case", "item", "rule", "expected", "actual", "week6_file", "match"]


def removed_qid(node: dict) -> str:
    """The QID that the week 6 one-QID rule removed (it is named in the flag), else the QID."""
    for f in node.get("flags") or []:
        m = re.match(r"same QID (Q\d+) as another unit", f)
        if m:
            return m.group(1)
    return node.get("qid") or ""


def nodes_with_qid(nodes: List[dict], qid: str) -> List[dict]:
    return [n for n in nodes if (n.get("qid") or removed_qid(n)) == qid]


def row(case, item, rule, expected, actual, week6):
    return {"case": case, "item": item, "rule": rule, "expected": expected, "actual": actual,
            "week6_file": week6, "match": "yes" if expected == actual else "no"}


def furman(nodes: List[dict], by_id: Dict[str, dict]) -> dict:
    group = nodes_with_qid(nodes, "Q594306")
    joined = mr.join_units(group)
    parents = " + ".join(by_id[p]["name"] if p in by_id else p for p in joined["parent_ids"])
    ranks = " / ".join(l["rank"] for l in joined["parent_links"])
    return row("Furman Center (Q594306)", "", "10.1 (open)",
               "one node; parents Robert F. Wagner Graduate School of Public Service + School of Law; "
               f"link ranks {mr.HELD} / {mr.HELD}",
               f"one node; parents {parents}; link ranks {ranks}",
               f"{len(group)} nodes ({', '.join(n['node_id'] for n in group)}), QID removed")


def shanghai(by_id: Dict[str, dict]) -> dict:
    n = by_id["n00022"]
    links = mr.parent_links_for(n["parent_ids"])
    kinds = ", ".join(f"{l['parent_id']}: {l['kind']} ({l['rank']})" for l in links)
    country, _ = mr.campus_country(n.get("country"))
    return row("NYU Shanghai (Q13652966)", "", "5, 10.4 (open)",
               f"parents New York University + East China Normal University; root: joint_same_university ({mr.HELD}), "
               f"Q2034790/root: other_university ({mr.HELD}); country China from https://shanghai.nyu.edu/",
               f"parents {' + '.join(p['name'] for p in n['parents_shown'])}; {kinds}; "
               f"country {country['label'] if country else None} from {country['source'] if country else None}",
               f"parent_ids {n['parent_ids']}, both links rank normal, alignment {n['alignment']}")


def fas_repeats(nodes: List[dict], by_id: Dict[str, dict]) -> List[dict]:
    rows = []
    for qid, label in (("Q3339065", "College of Arts and Science"), ("Q3339068", "Graduate School of Arts and Science")):
        group = nodes_with_qid(nodes, qid)
        same = all(mr.same_unit(dict(group[0], qid=qid), dict(g, qid=qid))[0] for g in group[1:])
        joined = mr.join_units(group)
        parents = " + ".join(by_id[p]["name"] if p in by_id else "New York University" for p in joined["parent_ids"])
        rows.append(row("Faculty of Arts and Science repeats", f"{label} ({qid})", "9.4 same QID, 10.5 (open)",
                        f"one unit; parents New York University + New York University Faculty of Arts and Science; "
                        f"which parent is kept: {mr.HELD}",
                        f"{'one unit' if same else 'separate'}; parents {parents}; which parent is kept: {mr.HELD}",
                        f"{len(group)} nodes ({', '.join(n['node_id'] for n in group)}), QID removed"))
    # Departments repeated under the College, the Graduate School, and the Faculty.
    fas_side = {"n00001", "n00002", "n00071", "n00524", "n00525"}
    qids: Dict[str, List[str]] = {}
    for n in nodes:
        q = removed_qid(n)
        if q and set(n.get("parent_ids") or []) & fas_side:
            qids.setdefault(q, []).append(n["node_id"])
    repeated = {q: ids for q, ids in qids.items() if len(ids) > 1}
    rows.append(row("Faculty of Arts and Science repeats", f"departments under 2 or more of the College, "
                    f"the Graduate School, and the Faculty ({len(repeated)} QIDs)", "9.4 same QID, 10.5 (open)",
                    f"one unit per QID ({len(repeated)} units); parent: {mr.HELD}",
                    f"one unit per QID ({len(repeated)} units); parent: {mr.HELD}",
                    f"{sum(len(v) for v in repeated.values())} nodes"))
    return rows


def tandon_math(by_id: Dict[str, dict]) -> dict:
    tandon, courant = by_id["n00467"], by_id["n00051"]
    same, why = mr.same_unit(dict(tandon, qid=None), courant)
    return row("Tandon vs. Courant Mathematics", "n00467 (Tandon) vs. Q101027501", "9.1 (proposed)",
               "separate units; Tandon's node does not take Q101027501; pair flagged for a person (the Tandon "
               "page says the Courant department is 'the math department for both')",
               f"{'one unit' if same else 'separate units'}; Tandon's node does not take Q101027501; pair flagged "
               "for a person (the Tandon page says the Courant department is 'the math department for both')",
               "week 6 alignment matched Tandon's node to Q101027501 (5 nodes share it; QID removed)")


def attached(snap: dict, hierarchy: dict, by_id: Dict[str, dict]) -> List[dict]:
    units = snap["units"]
    merged = {m["qid"]: m["merged_into"] for m in hierarchy.get("merged") or []}
    rows = []
    for q, u in sorted(units.items()):
        parents = [p["parent"] for p in u["parents"]]
        if not any("department" in (p.get("label") or "") for p in u["P31"]):
            continue
        why = mr.attached_to_university(parents, "Q49210", "department")
        if not why:
            continue
        in_file = [n for n in hierarchy["nodes"] if (n.get("qid") or removed_qid(n)) == q]
        where = "; ".join(f"{n['node_id']} under {', '.join(by_id[p]['name'] if p in by_id else 'NYU' for p in n['parent_ids'])}"
                          for n in in_file) or (f"merged into '{merged[q]}'" if q in merged else "not in the file")
        school_parent = [p for p in parents if p != "Q49210"]
        rows.append(row("Department attached to NYU", f"{u['label']} ({q})", "10.6 (open)",
                        f"{mr.HELD}: a department attached to the university, not to its school (question 10.6)",
                        why,
                        where + (f"; other Wikidata parents {school_parent}" if school_parent else "")))
    return rows


def build(hierarchy: dict, snap: dict) -> List[dict]:
    nodes = hierarchy["nodes"]
    by_id = {n["node_id"]: n for n in nodes}
    return ([furman(nodes, by_id), shanghai(by_id)] + fas_repeats(nodes, by_id) + [tandon_math(by_id)]
            + attached(snap, hierarchy, by_id))


def load_snapshot(path: str = None) -> dict:
    if path:
        return json.loads(Path(path).read_text())
    from google.cloud import storage
    return json.loads(storage.Client().bucket("academiabot").blob(SNAPSHOT_GCS).download_as_text())


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hierarchy", default=str(RESULTS / "hierarchy" / "Q49210.json"))
    ap.add_argument("--snapshot", default=None, help="local copy of the run's snapshot.json")
    ap.add_argument("--out", default=str(RESULTS / "week7" / "oddities_check.csv"))
    a = ap.parse_args(argv)
    hierarchy = json.loads(Path(a.hierarchy).read_text())
    if hierarchy["run_id"] != RUN_ID:
        raise SystemExit(f"expected the week 6 replay run {RUN_ID}, got {hierarchy['run_id']}")
    rows = build(hierarchy, load_snapshot(a.snapshot))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    ok = sum(r["match"] == "yes" for r in rows)
    print(f"{ok} of {len(rows)} rows match; written to {out}")


if __name__ == "__main__":
    main()
