"""
ingest-qids (Anya, week 9): the step after a person uploads a school-level QuickStatements file.
The new items now have QIDs; this step records them, so the departments under them can be
exported.

Two steps, with a person in between:

1. `find`: for every unit the export file created (a CREATE in the manifest), look on Wikidata
   (read only, SPARQL) for an item with that English label and a P749 to the unit's parent.
   It writes `ingest_candidates.csv`: one row per unit, every item found, and `qid` filled in
   only when exactly one item fits. `confirm` and `confirmed_by` are blank. A QID from the
   QuickStatements batch result may be typed into `qid` by hand.
2. A person checks each row, writes yes in `confirm`, their name in `confirmed_by`, and corrects
   `qid` when needed. Nothing is recorded without that.
3. `apply`: for every confirmed row, the unit gets the QID in the hierarchy file and in the id
   register (gs://academiabot/hierarchy/<QID>/ids.json, generation-match write). The P749 of
   the unit and of each of its children is read again from Wikidata (read only), and alignment
   is recomputed: a department under the new school now has the school's QID on its parent link,
   so a new department can be exported, and an existing one turns from pending to orphan or
   linked. Every changed node gets a new node_version, so it needs a new accept before export.

It never writes to Wikidata.

Usage:
    python -m wikidata_discover.ingest_qids find HIERARCHY.json MANIFEST.csv [--out CSV]
    python -m wikidata_discover.ingest_qids apply HIERARCHY.json CSV [--out FILE]
"""

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from wikidata_discover import config
from wikidata_discover.apply_fixes import finish_version, relink
from wikidata_discover.eval import confidence as conf

console = config.console
QID = re.compile(r"^Q\d+$")
CSV_COLUMNS = ["node_id", "name", "parent_qids", "found", "qid", "confirm", "confirmed_by", "notes"]


# ─────────────────────────  FIND (pure parts)  ─────────────────────────

def created_nodes(manifest: Sequence[dict]) -> List[str]:
    """Node ids with a CREATE line in an export manifest, in file order. Pure."""
    out: List[str] = []
    for r in manifest:
        if r.get("status") == "statement" and (r.get("statement") or "").strip() == "CREATE" and r["node_id"] not in out:
            out.append(r["node_id"])
    return out


def _lit(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def lookup_query(name: str, parent_qids: Sequence[str]) -> str:
    """Items with this English label and a P749 to one of the parents. Pure."""
    values = " ".join(f"wd:{q}" for q in parent_qids if QID.match(q or ""))
    return ("SELECT DISTINCT ?item ?label WHERE { VALUES ?parent { " + values + " } "
            f"?item rdfs:label {_lit(name)}@en ; wdt:P749 ?parent . ?item rdfs:label ?label FILTER(LANG(?label)='en') }}")


def candidate_rows(hierarchy: dict, node_ids: Sequence[str], found: Dict[str, List[Tuple[str, str]]]) -> List[dict]:
    """One CSV row per created unit. found: {node_id: [(QID, label)]}. Pure."""
    nodes = {n["node_id"]: n for n in hierarchy.get("nodes") or []}
    rows = []
    for nid in node_ids:
        n = nodes[nid]
        hits = sorted(set(found.get(nid) or []))
        rows.append({"node_id": nid, "name": n.get("name"),
                     "parent_qids": ";".join(l.get("parent_qid") or "" for l in n.get("parent_links") or []),
                     "found": "; ".join(f"{q} ({label})" for q, label in hits),
                     "qid": hits[0][0] if len(hits) == 1 else "", "confirm": "", "confirmed_by": "",
                     "notes": "" if len(hits) == 1 else ("no item found" if not hits else "more than one item: choose")})
    return rows


# ─────────────────────────  APPLY (pure parts)  ─────────────────────────

def confirmed(rows: Sequence[dict]) -> Tuple[Dict[str, str], List[str]]:
    """({node_id: QID} of the rows a person confirmed, problems). Pure."""
    out, problems = {}, []
    for r in rows:
        yes = (r.get("confirm") or "").strip().lower() in ("yes", "y")
        if not yes:
            continue
        q, who = (r.get("qid") or "").strip(), (r.get("confirmed_by") or "").strip()
        if not QID.match(q):
            problems.append(f"{r.get('node_id')}: confirmed, but qid {q!r} is not a QID")
        elif not who:
            problems.append(f"{r.get('node_id')}: confirmed, but confirmed_by is empty (a person's name)")
        elif q in out.values():
            problems.append(f"{r.get('node_id')}: {q} is confirmed for another unit too")
        else:
            out[r["node_id"]] = q
    return out, problems


def ingest(hierarchy: dict, qids: Dict[str, str], has_p749: Callable[[str, str], bool],
           run_id: str = "", who: Dict[str, str] = None) -> dict:
    """{"hierarchy", "changed", "problems"}: the units get their QIDs, and they and their
    children are linked again. Pure apart from has_p749 (a Wikidata read)."""
    import copy
    doc = copy.deepcopy(hierarchy)
    nodes = {n["node_id"]: n for n in doc.get("nodes") or []}
    changed: Dict[str, dict] = {}
    problems: List[str] = []
    used = {n.get("qid"): n["node_id"] for n in doc.get("nodes") or [] if n.get("qid")}
    for nid, q in qids.items():
        n = nodes.get(nid)
        if n is None:
            problems.append(f"{nid}: not in the hierarchy file")
            continue
        if n.get("qid"):
            problems.append(f"{nid}: already has QID {n['qid']}; not changed")
            continue
        if q in used:
            problems.append(f"{nid}: {q} is already the QID of {used[q]}; not changed")
            continue
        before = conf.current_version(n)
        n["qid"] = q
        n["ingested"] = {"qid": q, "run_id": run_id, "confirmed_by": (who or {}).get(nid, "")}
        relink(n, has_p749)
        changed[nid] = {"node_id": nid, "name": n.get("name"), "old_version": before, "why": f"got QID {q}"}
        for m in doc.get("nodes") or []:
            if nid not in (m.get("parent_ids") or []):
                continue
            mb = conf.current_version(m)
            for link in m.get("parent_links") or []:
                if link.get("parent_id") == nid:
                    link["parent_qid"] = q
            for p in m.get("parents_shown") or []:
                if p.get("node_id") == nid:
                    p["qid"] = q
            relink(m, has_p749)
            changed.setdefault(m["node_id"], {"node_id": m["node_id"], "name": m.get("name"), "old_version": mb,
                                              "why": f"its parent {nid} got QID {q}"})
    for c in changed.values():
        finish_version(nodes[c["node_id"]])
        c["new_version"] = conf.current_version(nodes[c["node_id"]])
        c["alignment"] = nodes[c["node_id"]].get("alignment")
    return {"hierarchy": doc, "changed": list(changed.values()), "problems": problems}


def register_with_qids(register: dict, qids: Dict[str, str]) -> dict:
    """The register with the confirmed QIDs on their entries. Pure."""
    import copy
    reg = copy.deepcopy(register)
    for nid, q in qids.items():
        if nid in reg.get("entries", {}):
            reg["entries"][nid]["qid"] = q
    return reg


# ─────────────────────────  I/O  ─────────────────────────

def read_csv(path: Path) -> List[dict]:
    with Path(path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: Sequence[dict], columns: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def cmd_find(a) -> int:
    from wikidata_discover import exporter, sparql_helpers
    from wikidata_discover.preupload import read_manifest
    hierarchy = conf.load_hierarchy(Path(a.hierarchy))
    nodes = {n["node_id"]: n for n in hierarchy["nodes"]}
    ids = created_nodes(read_manifest(Path(a.manifest)))
    found: Dict[str, List[Tuple[str, str]]] = {}
    reads = []
    for nid in ids:
        n = nodes[nid]
        parents = [exporter.parent_qid(l, hierarchy) for l in n.get("parent_links") or []]
        q = lookup_query(n["name"], [p for p in parents if p])
        rows = sparql_helpers.execute_sparql_bindings(q)
        time.sleep(0.3)
        reads.append({"node_id": nid, "query": q, "bindings": rows})
        found[nid] = [(b["item"]["value"].rsplit("/", 1)[-1], b["label"]["value"]) for b in rows]
    out = Path(a.out) if a.out else Path(a.manifest).with_name("ingest_candidates.csv")
    write_csv(out, candidate_rows(hierarchy, ids, found), CSV_COLUMNS)
    out.with_name("ingest_reads.json").write_text(json.dumps(reads, ensure_ascii=False, indent=1))
    console.print(f"Wrote {out} ({len(ids)} units). Check each row, write yes in confirm and your name in "
                  "confirmed_by, then run: python -m wikidata_discover.ingest_qids apply "
                  f"{a.hierarchy} {out}")
    return 0


def cmd_apply(a) -> int:
    from google.cloud import storage
    from wikidata_discover import node_register, run_log, sparql_helpers
    from wikidata_discover.apply_fixes import P749_QUERY
    from wikidata_discover.batch import operator_identity
    from wikidata_discover.exporter import _git_commit
    src = Path(a.hierarchy)
    hierarchy = conf.load_hierarchy(src)
    rows = read_csv(Path(a.csv))
    qids, problems = confirmed(rows)
    for p in problems:
        console.print(f"[red]{p}[/red]")
    if problems or not qids:
        console.print("[red]REFUSED: fix the rows above (or confirm at least one). Nothing was written.[/red]"
                      if problems else "No confirmed rows. Nothing was written.")
        return 1 if problems else 0
    who = {r["node_id"]: r.get("confirmed_by", "") for r in rows if r["node_id"] in qids}
    uq = hierarchy.get("university_qid")
    run_id = f"ingest-qids-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    log = run_log.start(run_id, command="ingest_qids apply", args={"argv": sys.argv[1:]}, qids=[uq],
                        who=operator_identity(), git_commit=_git_commit())
    outcome, summary = "failed", {}
    try:
        result = ingest(hierarchy, qids, lambda c, p: bool(sparql_helpers.execute_sparql_bindings(P749_QUERY % (c, p))),
                        run_id, who)
        for p in result["problems"]:
            console.print(f"[yellow]{p}[/yellow]")
        done = {c["node_id"]: qids[c["node_id"]] for c in result["changed"] if c["node_id"] in qids}
        store = node_register.RegisterStore(storage.Client(project=config.GCP_PROJECT).bucket(config.RUNLOG_BUCKET),
                                            config.RESULTS_DIR / "hierarchy")
        for attempt in range(node_register.MAX_CONFLICT_RETRIES):
            reg, gen = store.load(uq)
            try:
                store.save(register_with_qids(reg, done), gen)
                break
            except node_register.RegisterConflict:
                if attempt == node_register.MAX_CONFLICT_RETRIES - 1:
                    raise
        out = Path(a.out) if a.out else config.RESULTS_DIR / "hierarchy" / f"{uq}.json"
        text = json.dumps(result["hierarchy"], ensure_ascii=False, indent=1)
        log.save_text(f"hierarchy/{uq}.before.json", src.read_text(encoding="utf-8"), "application/json")
        log.save_text(f"hierarchy/{uq}.json", text, "application/json")
        log.save_text("ingest_candidates.csv", Path(a.csv).read_text(encoding="utf-8"), "text/csv")
        out.write_text(text, encoding="utf-8")
        for c in result["changed"]:
            console.print(f"  {c['node_id']} {c['name']}: {c['why']}; alignment {c['alignment']}")
        console.print(f"Wrote {out} and the register. Every changed unit needs a new accept before export.")
        outcome, summary = "ok", {"qids": done, "changed": len(result["changed"]), "problems": result["problems"]}
        return 0
    finally:
        console.print(run_log.describe(log.finish(outcome, summary)))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="ingest_qids", description=__doc__.split("\n\n")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find")
    f.add_argument("hierarchy")
    f.add_argument("manifest")
    f.add_argument("--out")
    p = sub.add_parser("apply")
    p.add_argument("hierarchy")
    p.add_argument("csv")
    p.add_argument("--out")
    a = ap.parse_args(argv)
    return cmd_find(a) if a.cmd == "find" else cmd_apply(a)


if __name__ == "__main__":
    sys.exit(main())
