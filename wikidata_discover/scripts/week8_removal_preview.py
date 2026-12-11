"""Week 8: what the new rules would remove from saved hierarchy files, before any replay.

    python -m wikidata_discover.scripts.week8_removal_preview FOLDER_OF_FILES FOLDER_OF_SNAPSHOTS

Reads <QID>.json in each folder (copies of runs/<run>/hierarchy/<QID>.json and
.../<QID>/snapshot.json), applies the same functions as discover --apply-rules, and writes
results/week8/removal_preview.csv: one row per node removed or merged. No AI call, no Wikidata
request, nothing else is written. Exclusion-list rows are shown as "pending" until
data/exclusions.csv says approve.
"""
import csv
import json
import sys
from pathlib import Path
from typing import List

from wikidata_discover import config, hierarchy_file as hf, modeling_rules as mr

COLUMNS = ["university", "action", "kind", "name", "unit_type", "parent", "qid", "alignment", "reason",
           "source_url", "node_id"]


def preview(doc: dict, snap: dict, exclusions: List[dict]) -> List[dict]:
    """The rows for one university. Pure."""
    nodes = [n for n in doc["nodes"] if n["node_id"] != "root"]
    name = {n["node_id"]: n["name"] for n in doc["nodes"]}
    units, uni = snap["units"], doc["university_qid"]
    gone, rows = {}, []

    def row(n, action, kind, reason):
        rows.append({"university": doc["university_label"], "action": action, "kind": kind, "name": n["name"],
                     "unit_type": n["unit_type"], "parent": " / ".join(name.get(p, p) for p in n["parent_ids"]),
                     "qid": n.get("qid") or "", "alignment": n.get("alignment") or "", "reason": reason,
                     "source_url": n.get("source_url") or "", "node_id": n["node_id"]})
    for n in nodes:
        su = units.get(n.get("qid") or "") or {}
        labels = [t.get("label") or "" for t in su.get("P31") or []]
        t, wd_only = n["unit_type"], n["origin"] == "snapshot"
        if wd_only and n["qid"] in units and not str(n.get("children_lookup", "")).startswith("children not looked up"):
            pnames = [name.get(p, "") for p in n["parent_ids"]] + [
                (units.get(x["parent"]) or {}).get("label") or "" for x in su.get("parents") or []
                if x["parent"] in {m.get("qid") for m in doc["nodes"] if m["node_id"] in n["parent_ids"]}]
            t = hf.classify_snapshot_unit(hf._snap_view(snap, n["qid"]), tuple(pnames))[0]
        kids = [units[q] for q in hf.snapshot_children(snap, n["qid"])] \
            if n.get("qid") in units and mr.is_continuing_education(n["name"]) else []
        academic = any(hf.classify_snapshot_unit(k)[0] in ("school", "department", "program") for k in kids)
        why = mr.week8_out(n["name"], labels, t, [p.get("qid") for p in su.get("P31") or []], wd_only, academic, n.get("website"))
        if not why and t != n["unit_type"] and t not in mr.PROTECTED_TYPES:
            scope, reason = mr.scope(n["name"], [], doc["university_label"])
            why = reason if scope == "no" else None
        if why:
            gone[n["node_id"]] = why
            kind = why.split("out of scope: ")[-1].split(" (")[0]
            row(n, "remove", kind, why)
            continue
        for p in n["parent_ids"]:
            listed = [r for r in exclusions if r["university_qid"] == uni and mr.norm(r["name"]) == mr.norm(n["name"])
                      and mr.norm(r["parent"]) == mr.norm(name.get(p, ""))]
            if listed and listed[0].get("decision", "").strip().lower() not in ("strike", "flag"):
                ok = mr.excluded_by_list(exclusions, uni, name.get(p, ""), n["name"])
                row(n, "remove" if ok else "pending", "exclusion list", listed[0]["reason"])
                if ok:
                    gone[n["node_id"]] = ok
                break
    changed = True
    while changed:                              # units under a removed unit go with it
        changed = False
        for n in nodes:
            if n["node_id"] not in gone and n["parent_ids"] and all(p in gone for p in n["parent_ids"]):
                gone[n["node_id"]] = "its parent was left out"
                row(n, "remove", "its parent was left out", "its parent was left out")
                changed = True
    left = [{**n, "key": n["node_id"], "parent_keys": list(n["parent_ids"]), "aliases": list(n.get("aliases") or [])}
            for n in nodes if n["node_id"] not in gone]
    for m in hf.merge_same_name(left, doc["university_label"])[1]:
        n = next(x for x in nodes if x["node_id"] == m["key"])
        row(n, "merge", "copy of another node", f"merged into {m['merged_into_key']}: {m['merge_reason']}")
    return rows


def main(argv=None) -> int:
    files, snaps = [Path(a) for a in (argv or sys.argv[1:])[:2]]
    hf.APPLY_RULES = True
    rows, exclusions = [], hf.load_exclusions()
    for f in sorted(files.glob("Q*.json")):
        doc = json.loads(f.read_text())
        got = preview(doc, json.loads((snaps / f.name).read_text()), exclusions)
        rows += got
        n = {a: sum(r["action"] == a for r in got) for a in ("remove", "merge", "pending")}
        print(f"{doc['university_label']}: {len(doc['nodes'])} nodes, remove {n['remove']}, merge {n['merge']}, "
              f"pending {n['pending']} -> {len(doc['nodes']) - n['remove'] - n['merge']}")
    out = config.RESULTS_DIR / "week8" / "removal_preview.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, COLUMNS)
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["university"], r["action"] != "remove", r["kind"], r["name"])))
    print(f"Wrote {out}: {len(rows)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
