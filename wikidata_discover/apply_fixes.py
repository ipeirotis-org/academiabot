"""
Apply "fix" verdicts to a hierarchy file (Anya, week 9). A fix is never exported directly: the
correction goes into the hierarchy file, the affected steps run again, and the unit gets a new
node_version, which needs its own accept before the export writes it.

Which fixes: for each node, the latest verdict of each reviewer on the node's CURRENT version
(`review.review_time` order). When that verdict is a fix, its corrections are applied. Two
reviewers who fix the same field with different values are a conflict: the node is not changed
and is listed for a person.

What each correction does (the `fix_` columns of Shuo's review sheet):

- name: the new name; the old name becomes an alias. aliases: "; " separated, replaces the list.
- unit_type, description, website: the new value.
- qid: a QID, or "new" / "none" for no item.
- wikidata_duplicates: the other items for the same unit ("; " separated QIDs), or "none". The
  unit needs a QID. The list gets the unit's own QID first, as alignment writes it.
- source_url: fetched and saved now; it replaces the unit's saved page (fact "unit").
- country (a name or a QID) with country_source (a URL, fetched and saved as fact "country").
- parent_<k> (the new parent: a node id, a QID, or the exact name of one node of the file),
  parent_<k>_qid, parent_<k>_rank, parent_<k>_qualifiers (JSON), with parent_<k>_source (a URL,
  fetched and saved as the "parent link" page of that parent).
- parent_<k> "none": that parent is removed, with its link and its saved "parent link" page. The
  numbers k are those of the sheet, also when two parents change in one fix. A fix that would
  leave no parent, or that also corrects the removed link, is not applied. It changes only our
  file: a P749 that Wikidata already has stays there.

Then, for every changed node:

- The P749 state of each parent link is read again from Wikidata (read only): present, missing,
  or not applicable when either side has no QID.
- A node without a QID whose name, aliases, type, website, or parent changed goes through
  alignment again (the six searches and the decision, as `discover`). With --no-realign it
  becomes "uncertain" (never exported) with the reason, so nothing old is kept by mistake.
- alignment is recomputed (`hierarchy_file.alignment_of`) and node_version is recomputed.

The file is written to results/hierarchy/<QID>.json (the current file) and, with the file it
replaced, to the run folder in the bucket. The node keeps a "fixes" list (review ids,
corrections, run_id). It never writes to Wikidata.

Usage:
    python -m wikidata_discover.apply_fixes HIERARCHY.json [--local reviews.jsonl] [--out FILE]
        [--no-realign] [--dry-run]
"""

import argparse
import copy
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from wikidata_discover import config
from wikidata_discover.eval import confidence as conf

console = config.console
QID = re.compile(r"^Q\d+$")
REMOVE_PARENT = "none"                                       # as review.REMOVE_PARENT
SEARCHED = ("name", "aliases", "unit_type", "website")      # fields alignment searches with


# ─────────────────────────  WHICH FIXES (pure)  ─────────────────────────

def _obj(v, default):
    if isinstance(v, str):
        try:
            return json.loads(v) if v else default
        except ValueError:
            return default
    return v if v is not None else default


def pending_fixes(hierarchy: dict, reviews: Sequence[dict]) -> Tuple[Dict[str, dict], List[str]]:
    """({node_id: {"corrections", "review_ids"}}, conflicts) for the fixes to apply now. Pure."""
    from wikidata_discover.review import review_time
    out: Dict[str, dict] = {}
    conflicts: List[str] = []
    for node in conf.reviewable_nodes(hierarchy):
        version = conf.current_version(node)
        latest: Dict[str, dict] = {}
        for r in sorted((r for r in reviews if r.get("node_id") == node["node_id"]
                         and r.get("node_version") == version), key=lambda r: review_time(r.get("reviewed_at"))):
            latest[r.get("reviewer")] = r
        fixes = [r for _, r in sorted(latest.items()) if r.get("verdict") == "fix"]
        if not fixes:
            continue
        merged: Dict[str, str] = {}
        clash = []
        for r in fixes:
            for k, v in _obj(r.get("corrections"), {}).items():
                if k in merged and merged[k] != v:
                    clash.append(k)
                merged.setdefault(k, v)
        if clash:
            conflicts.append(f"{node['node_id']} ({node.get('name')}): reviewers fixed {', '.join(sorted(set(clash)))} "
                             "with different values; a person decides")
            continue
        out[node["node_id"]] = {"corrections": merged, "review_ids": sorted(r["review_id"] for r in fixes)}
    return out, conflicts


# ─────────────────────────  APPLYING ONE FIX (pure)  ─────────────────────────

def find_parent(hierarchy: dict, value: str) -> Optional[dict]:
    """The node a corrected parent names: node id, QID, or the exact name of exactly one
    node. The university is "root". Pure."""
    nodes = hierarchy.get("nodes") or []
    v = (value or "").strip()
    for n in nodes:
        if n["node_id"] == v:
            return n
    if QID.match(v):
        hits = [n for n in nodes if n.get("qid") == v]
    else:
        hits = [n for n in nodes if (n.get("name") or "").strip().lower() == v.lower()]
    return hits[0] if len(hits) == 1 else None


def apply_corrections(node: dict, corrections: Dict[str, str], hierarchy: dict) -> Tuple[dict, dict]:
    """(changed copy of the node, needs) where needs = {"fetch": [(fact, url, parent_id)],
    "realign": bool, "relink": bool, "problems": [text]}. Pure: pages are fetched later."""
    n = copy.deepcopy(node)
    needs = {"fetch": [], "realign": False, "relink": False, "problems": []}
    c = dict(corrections)
    if "name" in c and c["name"] != n.get("name"):
        old = n.get("name")
        n["name"] = c["name"]
        n["aliases"] = [a for a in dict.fromkeys((n.get("aliases") or []) + [old]) if a and a != n["name"]]
        needs["realign"] = True
    if "aliases" in c:
        n["aliases"] = [a.strip() for a in c["aliases"].split(";") if a.strip() and a.strip() != n["name"]]
        needs["realign"] = True
    for f in ("unit_type", "description", "website"):
        if f in c:
            n[f] = c[f]
            if f in SEARCHED:
                needs["realign"] = True
    if "qid" in c:
        v = c["qid"].strip()
        if v.lower() in ("new", "none", ""):
            n["qid"] = None
            n["search_status"] = "new"
            n["match_reason"] = "a reviewer's fix says there is no item"
        elif QID.match(v):
            n["qid"] = v
        else:
            needs["problems"].append(f"fix_qid {v!r} is not a QID or 'new'")
        needs["relink"] = True
    if "wikidata_duplicates" in c:
        v = c["wikidata_duplicates"].strip()
        dups = [] if v.lower() == "none" else [d.strip() for d in v.split(";") if d.strip() and d.strip() != n.get("qid")]
        if not all(QID.match(d) for d in dups):
            needs["problems"].append(f"fix_wikidata_duplicates {v!r} must be QIDs or none")
        elif dups and not n.get("qid"):
            needs["problems"].append("fix_wikidata_duplicates needs a unit with a QID (use fix_qid too)")
        else:
            n["wikidata_duplicates"] = [n["qid"]] + dups if dups else []
            n["flags"] = [f for f in n.get("flags") or [] if not f.startswith("possible duplicate items on Wikidata")]
            if dups:
                n["flags"].append("possible duplicate items on Wikidata: " + ", ".join(n["wikidata_duplicates"])
                                  + "; a person decides (never merged by us)")
    if "source_url" in c:
        n["source_url"] = c["source_url"]
        needs["fetch"].append(("unit", c["source_url"], None))
    if "country" in c:
        v = c["country"].strip()
        country = dict(n.get("country") or {})
        if QID.match(v):
            country.update(qid=v)
        else:
            country.update(label=v, qid=None)
        if "country_source" in c:
            country["source"] = c["country_source"]
            needs["fetch"].append(("country", c["country_source"], None))
        n["country"] = country
    links = n.get("parent_links") or []
    shown = n.get("parents_shown") or []
    removed = [int(m.group(1)) for f, v in c.items()
               if (m := re.match(r"^parent_(\d+)$", f)) and v.strip().lower() == REMOVE_PARENT]
    for k in removed:
        if not 1 <= k <= len(links):
            needs["problems"].append(f"fix_parent_{k} is none, but the unit has no parent {k}")
        extra = sorted(f for f in c if f.startswith(f"parent_{k}_"))
        if extra:
            needs["problems"].append(f"fix_parent_{k} removes the parent, but {', '.join(extra)} corrects it")
    if removed and not set(range(1, len(links) + 1)) - set(removed):
        needs["problems"].append("the fix would leave the unit with no parent")
    if needs["problems"]:
        return n, needs
    for k in range(1, len(links) + 1):
        if k in removed:
            continue
        keys = [s for s in ("", "_qid", "_rank", "_qualifiers", "_source") if f"parent_{k}{s}" in c]
        if not keys:
            continue
        link = links[k - 1]
        pid = link.get("parent_id")
        if f"parent_{k}" in c:
            target = find_parent(hierarchy, c[f"parent_{k}"])
            if target is None:
                needs["problems"].append(f"fix_parent_{k} {c[f'parent_{k}']!r} names no single node of the file")
                continue
            pid = target["node_id"]
            link.update(parent_id=pid, parent_key=pid, parent_qid=target.get("qid"))
            if k - 1 < len(n.get("parent_ids") or []):
                n["parent_ids"][k - 1] = pid
            entry = {"node_id": pid, "name": target.get("name"), "qid": target.get("qid")}
            if k - 1 < len(shown):
                shown[k - 1] = entry
            n["evidence"] = [e for e in n.get("evidence") or []
                             if not (e.get("fact") == "parent link" and e.get("parent_id") == node["parent_ids"][k - 1])]
            needs["realign"] = True
        if f"parent_{k}_qid" in c:
            link["parent_qid"] = c[f"parent_{k}_qid"].strip() or None
        if f"parent_{k}_rank" in c:
            link["rank"] = c[f"parent_{k}_rank"].strip()
        if f"parent_{k}_qualifiers" in c:
            link["qualifiers"] = _obj(c[f"parent_{k}_qualifiers"], {})
        if f"parent_{k}_source" in c:
            needs["fetch"].append(("parent link", c[f"parent_{k}_source"], pid))
        needs["relink"] = True
    if removed:                     # last, so every k above is still the sheet's number
        gone = {links[k - 1].get("parent_id") for k in removed}
        for field in ("parent_ids", "parent_links", "parents_shown"):
            n[field] = [v for i, v in enumerate(n.get(field) or [], 1) if i not in removed]
        gone -= {link.get("parent_id") for link in n["parent_links"]}
        n["evidence"] = [e for e in n.get("evidence") or []
                         if not (e.get("fact") == "parent link" and e.get("parent_id") in gone)]
        n["evidence_ids"] = [e["evidence_id"] for e in n["evidence"] if e.get("evidence_id")]
        needs["realign"] = needs["relink"] = True
    return n, needs


def set_evidence(node: dict, fact: str, entry: dict, parent_id: Optional[str] = None) -> None:
    """Put a newly saved page in place of the node's page for that fact (and parent). Pure
    on the node."""
    keep = [e for e in node.get("evidence") or []
            if not (e.get("fact") == fact and (fact != "parent link" or e.get("parent_id") == parent_id))]
    node["evidence"] = keep + [{**entry, "fact": fact, **({"parent_id": parent_id} if parent_id else {})}]
    node["evidence_ids"] = [e["evidence_id"] for e in node["evidence"] if e.get("evidence_id")]


def relink(node: dict, has_p749: Callable[[str, str], bool]) -> None:
    """Recompute each parent link's P749 state and the node's alignment. has_p749 reads
    Wikidata (read only). Pure on the node apart from has_p749."""
    from wikidata_discover.hierarchy_file import alignment_of
    for link in node.get("parent_links") or []:
        if not node.get("qid") or not link.get("parent_qid"):
            link["p749"] = "not applicable"
        else:
            link["p749"] = "present" if has_p749(node["qid"], link["parent_qid"]) else "missing"
    if not node.get("qid") and node.get("search_status") is None:
        node["search_status"] = "new" if node.get("alignment") == "new" else None
    node["alignment"], node["alignment_reason"] = alignment_of(node)


def finish_version(node: dict) -> None:
    from wikidata_discover.hierarchy_file import node_version
    node["node_version"] = node_version(node)


# ─────────────────────────  THE RUN  ─────────────────────────

class Deps:
    """Network access; tests pass fakes. fetch(url) -> evidence entry dict (with evidence_id,
    outcome, url, fetched_at, text_hash, content_hash, name text); has_p749(child, parent) ->
    bool; align(unit) -> alignment.align_unit result."""

    def __init__(self, fetch=None, has_p749=None, align=None):
        self.fetch, self.has_p749, self.align = fetch, has_p749, align


def run(hierarchy: dict, reviews: Sequence[dict], deps: Deps, run_id: str = "", realign: bool = True) -> dict:
    """{"hierarchy": new file, "changed": [...], "conflicts": [...], "problems": [...]}."""
    from wikidata_discover import subunits
    fixes, conflicts = pending_fixes(hierarchy, reviews)
    doc = copy.deepcopy(hierarchy)
    by_id = {n["node_id"]: i for i, n in enumerate(doc["nodes"])}
    root = next((n for n in doc["nodes"] if n["node_id"] == "root"), {})
    changed, problems = [], []
    for nid, fx in fixes.items():
        old = doc["nodes"][by_id[nid]]
        before = conf.current_version(old)
        n, needs = apply_corrections(old, fx["corrections"], doc)
        if needs["problems"]:
            problems += [f"{nid} ({old.get('name')}): {p}; not applied" for p in needs["problems"]]
            continue
        for fact, url, pid in needs["fetch"]:
            entry = deps.fetch(url)
            name_seen = subunits.name_on_page(n["name"], entry.get("page")) if entry.get("page") else ""
            clean = {k: v for k, v in entry.items() if k != "page"}
            if fact == "unit":
                clean["name_on_page"] = name_seen or "no"
            set_evidence(n, fact, clean, pid)
        if realign and needs["realign"] and not n.get("qid") and deps.align is not None:
            parent = next((p for p in n.get("parents_shown") or []), {})
            r = deps.align({"name": n["name"], "unit_type": n.get("unit_type"), "parent_name": parent.get("name") or "",
                            "university": root.get("name") or "", "website": n.get("website"),
                            "source_url": n.get("source_url"), "aliases": n.get("aliases") or []},
                           exclude={q for q in (root.get("qid"), parent.get("qid")) if q})
            n["alignment_candidates"] = r["candidates"]
            n["wikidata_duplicates"] = r["duplicates"]
            n["search_status"], n["match_reason"] = r["status"], r["reason"]
            n["llm_call_ids"] = list(n.get("llm_call_ids") or []) + list(r.get("llm_call_ids") or [])
            if r["status"] == "aligned":
                n["qid"] = r["qid"]
            needs["relink"] = True
        elif needs["realign"] and not n.get("qid"):
            n["search_status"] = "uncertain"
            n["match_reason"] = "a fix changed a field alignment searches with; alignment must run again"
            needs["relink"] = True
        relink(n, deps.has_p749)
        n["fixes"] = list(n.get("fixes") or []) + [{"review_ids": fx["review_ids"], "corrections": fx["corrections"],
                                                    "run_id": run_id}]
        finish_version(n)
        doc["nodes"][by_id[nid]] = n
        changed.append({"node_id": nid, "name": n["name"], "old_version": before,
                        "new_version": conf.current_version(n), "alignment": n["alignment"],
                        "fields": sorted(fx["corrections"])})
    # A renamed parent shows its new name on its children's rows.
    names = {n["node_id"]: n for n in doc["nodes"]}
    for n in doc["nodes"]:
        for p in n.get("parents_shown") or []:
            t = names.get(p.get("node_id"))
            if t is not None and p.get("name") != t.get("name") and n["node_id"] not in {c["node_id"] for c in changed}:
                p["name"] = t.get("name")
                finish_version(n)
                changed.append({"node_id": n["node_id"], "name": n["name"], "old_version": "", "new_version":
                                conf.current_version(n), "alignment": n.get("alignment"),
                                "fields": ["parent name (its parent was renamed)"]})
    return {"hierarchy": doc, "changed": changed, "conflicts": conflicts, "problems": problems}


# ─────────────────────────  I/O  ─────────────────────────

P749_QUERY = ("SELECT ?s WHERE { wd:%s p:P749 ?s . ?s ps:P749 wd:%s . "
              "FILTER NOT EXISTS { ?s wikibase:rank wikibase:DeprecatedRank } } LIMIT 1")


def live_deps(log, realign: bool) -> Deps:
    import hashlib
    from wikidata_discover import alignment, fetcher, sparql_helpers

    def fetch(url: str) -> dict:
        result = fetcher.fetch(url)
        read = fetcher.read_result(result)
        eid = fetcher.record(log, result, [], read)
        content = getattr(result, "content", None)
        meta = fetcher.page_meta(content, getattr(result, "content_type", "") or "") if read[0] is not None else ""
        return {"url": url, "evidence_id": eid, "outcome": result.outcome,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "content_hash": hashlib.sha256(content).hexdigest() if content is not None else None,
                "text_hash": hashlib.sha256(read[0].encode()).hexdigest() if read[0] else None,
                "page": {"text": read[0], "name_check": read[1], "meta": meta}}

    def has_p749(child: str, parent: str) -> bool:
        return bool(sparql_helpers.execute_sparql_bindings(P749_QUERY % (child, parent)))

    searcher = alignment.Searcher(log=log)

    def align(unit: dict, exclude=()) -> dict:
        return alignment.align_unit(unit, searcher, "choose", exclude=exclude)

    return Deps(fetch=fetch, has_p749=has_p749, align=align if realign else None)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="apply_fixes", description=__doc__.split("\n\n")[0])
    ap.add_argument("hierarchy")
    ap.add_argument("--local", help="read reviews from this JSONL file instead of BigQuery")
    ap.add_argument("--out", help="where to write the new file (default: results/hierarchy/<QID>.json)")
    ap.add_argument("--no-realign", action="store_true", help="no new searches; changed units become uncertain")
    ap.add_argument("--dry-run", action="store_true", help="list the fixes; fetch, search, and write nothing")
    a = ap.parse_args(argv)
    from wikidata_discover import review as R
    from wikidata_discover import run_log
    from wikidata_discover.batch import operator_identity
    from wikidata_discover.exporter import _git_commit
    src = Path(a.hierarchy)
    hierarchy = conf.load_hierarchy(src)
    reviews = R.read_reviews(hierarchy.get("university_qid"), Path(a.local) if a.local else None)
    fixes, conflicts = pending_fixes(hierarchy, reviews)
    for c in conflicts:
        console.print(f"[yellow]{c}[/yellow]")
    console.print(f"{len(fixes)} units have a fix on their current version.")
    for nid, fx in fixes.items():
        console.print(f"  {nid}: {', '.join(sorted(fx['corrections']))} ({'; '.join(fx['review_ids'])})")
    if a.dry_run or not fixes:
        console.print("Nothing was written.")
        return 0
    qid = hierarchy.get("university_qid") or "unknown"
    run_id = f"apply-fixes-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    if not a.no_realign:
        config.load_api_keys()
    log = run_log.start(run_id, command="apply_fixes", args={"argv": sys.argv[1:] if argv is None else argv},
                        qids=[qid], who=operator_identity(), git_commit=_git_commit())
    outcome, summary = "failed", {}
    try:
        result = run(hierarchy, reviews, live_deps(log, not a.no_realign), run_id, realign=not a.no_realign)
        out = Path(a.out) if a.out else config.RESULTS_DIR / "hierarchy" / f"{qid}.json"
        text = json.dumps(result["hierarchy"], ensure_ascii=False, indent=1)
        log.save_text(f"hierarchy/{qid}.before.json", src.read_text(encoding="utf-8"), "application/json")
        log.save_text(f"hierarchy/{qid}.json", text, "application/json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        for p in result["problems"] + result["conflicts"]:
            console.print(f"[yellow]{p}[/yellow]")
        for c in result["changed"]:
            console.print(f"  {c['node_id']} {c['name']}: version {c['old_version'] or '-'} -> {c['new_version']}, "
                          f"alignment {c['alignment']} ({', '.join(c['fields'])})")
        console.print(f"Wrote {out}. Each changed unit needs a new accept: "
                      f"python -m wikidata_discover.review sheet {out} --pass blind --unreviewed")
        outcome = "ok"
        summary = {"changed": result["changed"], "problems": result["problems"], "conflicts": result["conflicts"]}
        return 0
    finally:
        console.print(run_log.describe(log.finish(outcome, summary)))

if __name__ == "__main__":
    sys.exit(main())
