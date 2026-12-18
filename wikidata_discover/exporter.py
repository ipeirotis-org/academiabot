"""
The QuickStatements exporter (Anya, week 9): reviewed units of a hierarchy file as one
QuickStatements file per level, with a manifest next to it.

It never uploads anything. A person previews the file in the QuickStatements tool and uploads
it after the pre-upload check (`python -m wikidata_discover.preupload`) says PASSED.

Rules per unit of the level (alignment from the hierarchy file):

- linked: no statement; the manifest says "linked".
- new: CREATE, the English label (Len), description (Den), aliases (Aen), P31, a P749 to every
  parent, P17, and P856 when the unit has a website. A parent without a QID makes the unit
  wait for `ingest-qids`.
- orphan: only the missing P749 statements. A P749 that is "present but different" is a hand
  edit for a person (QuickStatements cannot change a rank); the manifest says so.
- pending: waits for `ingest-qids`. uncertain: never exported.
- A unit is exported only when `protocol.authorization` accepts it on its current version
  (`review_protocol.json`). Without a valid protocol file nothing is exported.

References: every property statement gets S854 (the public URL of the saved page for that fact)
and S813 (the day that page was fetched). The bucket copy is private, so the reference is never
a gs:// path. P749 uses the saved "parent link" page of that parent, else the unit's own page;
P17 uses the saved "country" page, else the unit's page; P31 and P856 use the unit's page. Only
pages fetched with outcome "ok" count. Labels, descriptions, and aliases cannot carry a
reference in QuickStatements. The fetch date comes from the `evidence` table: the command adds
`fetched_at` to each evidence entry of a copy of the hierarchy file (`export_input.json`), and
the pre-upload check reads that copy. `fetched_at` is not part of `node_version`, so the copy
has the same versions as the file the reviewers saw.

General pages: a home page (no path) that GENERAL_PAGE_MIN_NODES or more units of the file cite
(allnyu.nyu.edu cites 21 NYU schools) shows that a unit exists, not where it sits. When a
statement's reference would be such a page, the unit's own saved page is cited instead: an ok
page of the same node on the unit's own website host (NYU Abu Dhabi: nyuad.nyu.edu). A page
saved for another node never counts, because the reviewer did not see it on this unit's row.
Every statement that still cites a general page is listed in the manifest column
`reference_note`, so a person can check those first.

P31: only the classes in EXPORT_P31 are written. AGENTS.md's data model lists classes that are
wrong on Wikidata (Q31855 is "research institute", Q1183543 "device", Q1664727 a religious
institute, Q4830453 "business"; checked 2026-12-18), so every type except department and
campus waits on Panos (campus type: Q209465, decided by Anya, approved by Panos, 2026-12-18). A new unit of such a type is left out with that reason.

Duplicates (rule of 2026-12-18, docs/MODELING_RULES.md section 13): when a person accepted a unit
whose row shows a second Wikidata item (`wikidata_duplicates`), the missing P749 goes to both
items, with the same reference. The manifest gives each extra line the reason "duplicate of
<the unit's QID>". The command reads the P749 of both items from Wikidata (read only) and keeps
the answer in `export_input.json` (`p749_now`); an item that already has the right P749 is
skipped. A linked unit can get lines for its duplicate only. A duplicate whose state was not read,
that was merged (a redirect), or that is another unit of the file gets no line, and the manifest
says why. Nothing is merged, and the pair stays in `wikidata_duplicates` for a person.

A unit is exported whole or not at all: when one of its statements has no reference, the unit
is left out, with the reason.

Usage:
    python -m wikidata_discover.exporter HIERARCHY.json --level 1 [--under PARENT ...]
        [--local reviews.jsonl] [--protocol FILE] [--out DIR] [--no-dates]
"""

import argparse
import csv
import json
import re
import secrets
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from wikidata_discover import config
from wikidata_discover import protocol as proto
from wikidata_discover.eval import confidence as conf

console = config.console

# The P31 the export writes for each unit type. Only classes checked on Wikidata and agreed are
# here; every other type waits on Panos (see the module docstring).
EXPORT_P31: Dict[str, str] = {
    "department": "Q2467461",
    "campus": "Q209465",      # campus type: Q209465, decided by Anya, approved by Panos, 2026-12-18
}

MANIFEST_COLUMNS = ["line", "statement", "node_id", "node_version", "review_ids", "status", "reason",
                    "fact", "evidence_id", "reference_url", "retrieved", "reference_note"]
GENERAL_PAGE_MIN_NODES = 5
EXPORT_DIR = config.RESULTS_DIR / "export"
_BAD = re.compile(r'["|\t\r\n]')


class ExportError(ValueError):
    """The export cannot run (for example, no valid review_protocol.json)."""


# ─────────────────────────  PIECES (pure)  ─────────────────────────

def qs_date(fetched_at) -> Optional[str]:
    """A fetched_at value as a QuickStatements day: +2026-12-11T00:00:00Z/11. Pure."""
    if not fetched_at:
        return None
    if isinstance(fetched_at, datetime):
        day = fetched_at.astimezone(timezone.utc).date().isoformat()
    else:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", str(fetched_at).strip())
        if not m:
            return None
        day = m.group(1)
    return f"+{day}T00:00:00Z/11"


def _citable(e: dict) -> bool:
    url = e.get("url") or ""
    return (e.get("outcome") == "ok" and url.startswith(("http://", "https://")) and not _BAD.search(url)
            and bool(qs_date(e.get("fetched_at"))))


def page(node: dict, fact: str, parent_id: Optional[str] = None) -> Optional[dict]:
    """The saved page for one fact that a reference may cite: outcome ok, a public http(s)
    URL, and a fetch date. For a parent link, only the page of that parent. Pure."""
    for e in node.get("evidence") or []:
        if e.get("fact") != fact:
            continue
        if fact == "parent link" and e.get("parent_id") != parent_id:
            continue
        if _citable(e):
            return e
    return None


def _host(url: str) -> str:
    h = (urlsplit(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def is_home_page(url: str) -> bool:
    parts = urlsplit(url or "")
    return parts.path in ("", "/") and not parts.query


def general_pages(hierarchy: dict, min_nodes: int = GENERAL_PAGE_MIN_NODES) -> Dict[str, int]:
    """Home pages that min_nodes or more nodes of the file saved (outcome ok): url -> nodes. Pure."""
    count: Dict[str, int] = {}
    for n in hierarchy.get("nodes") or []:
        for url in {e.get("url") for e in n.get("evidence") or [] if e.get("outcome") == "ok" and e.get("url")}:
            count[url] = count.get(url, 0) + 1
    return {u: c for u, c in count.items() if c >= min_nodes and is_home_page(u)}


def own_page(node: dict, general: Dict[str, int]) -> Optional[dict]:
    """An ok saved page of this node on its own website host (or a subdomain of it), and not a
    general page. Pure."""
    host = _host(node.get("website") or "")
    if not host:
        return None
    for e in node.get("evidence") or []:
        h = _host(e.get("url") or "")
        if _citable(e) and e.get("url") not in general and (h == host or h.endswith("." + host)):
            return e
    return None


def reference_for(node: dict, prop: str, parent_id: Optional[str] = None,
                  general: Optional[Dict[str, int]] = None) -> Optional[dict]:
    """The evidence entry a statement cites, with the fact it was saved for. A general page
    gives way to the unit's own saved page when there is one. Pure."""
    e = None
    if prop == "P749":
        e = page(node, "parent link", parent_id)
    if prop == "P17":
        e = page(node, "country")
    e = e or page(node, "unit")
    if e is not None and general and e.get("url") in general:
        return own_page(node, general) or e
    return e


def reference_note(ref: Optional[dict], general: Dict[str, int]) -> str:
    """The manifest note for a statement that still cites a general page. Pure."""
    url = (ref or {}).get("url")
    if url not in general:
        return ""
    return (f"general page: {url} is a home page that {general[url]} units of this file cite; "
            f"the unit has no own saved page. Check this reference first")


def statement(subject: str, prop: str, value: str, ref: Optional[dict] = None) -> str:
    """One QuickStatements V1 line, | separated. Pure."""
    parts = [subject, prop, value]
    if ref is not None:
        parts += ["S854", f'"{ref["url"]}"', "S813", qs_date(ref.get("fetched_at"))]
    return "|".join(parts)


def _text_ok(v: str) -> bool:
    return bool(v) and not _BAD.search(v)


def parent_qid(link: dict, hierarchy: dict) -> Optional[str]:
    q = link.get("parent_qid")
    if not q and link.get("parent_id") == "root":
        q = hierarchy.get("university_qid")
    return q or None


def duplicate_qids(node: dict) -> List[str]:
    """The other Wikidata items of a unit that has a QID, as the review sheet shows them. Pure."""
    if not node.get("qid"):
        return []
    return [q for q in dict.fromkeys(node.get("wikidata_duplicates") or []) if q and q != node["qid"]]


def plan_duplicates(node: dict, hierarchy: dict, general: Dict[str, int]) -> Tuple[List[tuple], List[str]]:
    """([(text, ref, reason)], notes) for the duplicates of an accepted unit. Pure."""
    lines, notes = [], []
    now = node.get("p749_now") or {}
    others = {n.get("qid") for n in hierarchy.get("nodes") or [] if n.get("node_id") != node["node_id"]}
    for dup in duplicate_qids(node):
        tag = f"duplicate {dup} of {node['qid']}"
        if dup in others:
            notes.append(f"{tag}: no line, it is the item of another unit in this file")
            continue
        for link in node.get("parent_links") or []:
            parent = parent_qid(link, hierarchy)
            if not parent:
                continue
            state = (now.get(dup) or {}).get(parent)
            if state == "present":
                notes.append(f"{tag}: no line, it already has P749 {parent}")
            elif state == "redirect":
                notes.append(f"{tag}: no line, it was merged on Wikidata (a redirect)")
            elif state != "missing":
                notes.append(f"{tag}: no line, its P749 was not read from Wikidata")
            else:
                ref = reference_for(node, "P749", link.get("parent_id"), general)
                if ref is None:
                    notes.append(f"{tag}: no line, no saved page for the P749 to {parent}")
                else:
                    lines.append((statement(dup, "P749", parent, ref), ref, f"duplicate of {node['qid']}"))
    return lines, notes


def plan_node(node: dict, hierarchy: dict, reviews: Sequence[dict], protocol: dict,
              general: Optional[Dict[str, int]] = None) -> dict:
    """plan_unit, plus the lines and notes for the unit's duplicates: "dup_lines" and
    "dup_notes". Only a linked or orphan unit that is accepted on its current version, so a
    person saw both QIDs, gets duplicate lines. Pure."""
    general = general_pages(hierarchy) if general is None else general
    plan = {**plan_unit(node, hierarchy, reviews, protocol, general), "dup_lines": [], "dup_notes": []}
    if node.get("alignment") not in ("linked", "orphan") or node.get("in_scope") not in (None, "yes") \
            or not duplicate_qids(node):
        return plan
    ok, ids, why = proto.authorization(node, reviews, protocol)
    if not ok:
        plan["dup_notes"] = [f"duplicate {d} of {node['qid']}: no line, not confirmed ({why})" for d in duplicate_qids(node)]
        return plan
    plan["dup_lines"], plan["dup_notes"] = plan_duplicates(node, hierarchy, general)
    if plan["dup_lines"]:
        if plan["status"] != "statement":
            plan["dup_notes"].insert(0, f"no line for the unit's own item {node['qid']}: {plan['reason']}")
        plan.update(status="statement", review_ids=ids)
    return plan


def plan_unit(node: dict, hierarchy: dict, reviews: Sequence[dict], protocol: dict,
              general: Optional[Dict[str, int]] = None) -> dict:
    """What the export does with one node: {"status", "reason", "lines": [(text, ref or None)],
    "review_ids", "hand_edits": [reason]}. Pure."""
    if general is None:
        general = general_pages(hierarchy)
    out = {"status": "left_out", "reason": "", "lines": [], "review_ids": [], "hand_edits": []}
    al = node.get("alignment")
    if al == "linked":
        return {**out, "status": "linked", "reason": "already linked on Wikidata"}
    if node.get("in_scope") not in (None, "yes"):
        return {**out, "reason": f"not in scope (in_scope {node.get('in_scope')})"}
    if al == "uncertain":
        return {**out, "reason": "alignment uncertain: never exported"}
    if al == "pending":
        return {**out, "reason": "pending: waits for ingest-qids (a parent has no QID yet)"}
    if al not in ("new", "orphan"):
        return {**out, "reason": f"alignment {al!r} is not exported"}
    links = node.get("parent_links") or []
    if al == "new" and any(not parent_qid(link, hierarchy) for link in links):
        return {**out, "reason": "waits for ingest-qids: a parent has no QID yet"}
    ok, ids, why = proto.authorization(node, reviews, protocol)
    if not ok:
        return {**out, "reason": f"not accepted on its current version ({why})"}
    out["review_ids"] = ids

    lines: List[Tuple[str, Optional[dict]]] = []
    missing: List[str] = []
    if al == "new":
        name, desc = node.get("name") or "", node.get("description") or ""
        if not _text_ok(name):
            missing.append("a name QuickStatements can write")
        if not _text_ok(desc):
            missing.append("an English description")
        p31 = EXPORT_P31.get(node.get("unit_type") or "")
        if not p31:
            missing.append(f"a P31 class for type {node.get('unit_type')} (waits on Panos)")
        elif p31 not in proto.TYPE_QIDS.get(node.get("unit_type") or "", ()):
            missing.append(f"P31 {p31} is not allowed by protocol.TYPE_QIDS")
        country = proto.expected_country(node)
        if not country:
            missing.append(f"a country QID (country {(node.get('country') or {}).get('label')!r})")
        if not links:
            missing.append("a parent")
        unit_ref = reference_for(node, "P31", general=general)
        if unit_ref is None:
            missing.append("a saved page of the unit (outcome ok, with a fetch date) for the references")
        if missing:
            return {**out, "review_ids": [], "reason": "cannot export, missing: " + "; ".join(missing)}
        lines += [("CREATE", None), (f'LAST|Len|"{name}"', None), (f'LAST|Den|"{desc}"', None)]
        lines += [(f'LAST|Aen|"{a}"', None) for a in node.get("aliases") or [] if _text_ok(a)]
        lines.append((statement("LAST", "P31", p31, unit_ref), unit_ref))
        for link in links:
            ref = reference_for(node, "P749", link.get("parent_id"), general)
            lines.append((statement("LAST", "P749", parent_qid(link, hierarchy), ref), ref))
        ref = reference_for(node, "P17", general=general)
        lines.append((statement("LAST", "P17", country, ref), ref))
        website = node.get("website") or ""
        if website.startswith(("http://", "https://")) and _text_ok(website):
            lines.append((statement("LAST", "P856", website, unit_ref), unit_ref))
    else:  # orphan
        qid = node.get("qid") or ""
        for link in links:
            state = link.get("p749")
            live = ((node.get("p749_now") or {}).get(qid) or {}).get(parent_qid(link, hierarchy))
            if state == "missing" and live == "present":
                continue      # read today, for a unit with a duplicate: the item has it already
            if state == "missing":
                ref = reference_for(node, "P749", link.get("parent_id"), general)
                if ref is None:
                    missing.append(f"a saved page for the P749 to {parent_qid(link, hierarchy)}")
                    continue
                lines.append((statement(qid, "P749", parent_qid(link, hierarchy), ref), ref))
            elif state == "present but different":
                out["hand_edits"].append(
                    f"hand edit: P749 to {parent_qid(link, hierarchy)} exists with another rank or qualifiers "
                    f"(expected rank {link.get('rank')}, qualifiers {json.dumps(link.get('qualifiers') or {})})")
        if missing:
            return {**out, "review_ids": [], "hand_edits": [], "reason": "cannot export, missing: " + "; ".join(missing)}
        if not lines:
            reason = "no missing P749" + (" (hand edit only)" if out["hand_edits"] else "")
            return {**out, "review_ids": [], "reason": reason}
    return {**out, "status": "statement", "reason": "accepted", "lines": lines}


def level_nodes(hierarchy: dict, level: int, under: Optional[Sequence[str]] = None) -> List[dict]:
    """The reviewable nodes of one level, in file order, optionally only those under the
    given parents (as `review sheet --under`). Pure."""
    nodes = [n for n in conf.reviewable_nodes(hierarchy) if int(n.get("level") or 0) == int(level)]
    if under:
        from wikidata_discover.review import nodes_under
        keep = set(nodes_under(hierarchy, under))
        nodes = [n for n in nodes if n["node_id"] in keep]
    return nodes


def build(hierarchy: dict, reviews: Sequence[dict], protocol: dict, level: int = 1,
          under: Optional[Sequence[str]] = None) -> Tuple[str, List[dict]]:
    """(QuickStatements text, manifest rows) for one level. Pure."""
    proto.validate(protocol)
    text_lines: List[str] = []
    manifest: List[dict] = []
    general = general_pages(hierarchy)
    for node in level_nodes(hierarchy, level, under):
        plan = plan_node(node, hierarchy, reviews, protocol, general)
        version = conf.current_version(node)
        base = {"node_id": node["node_id"], "node_version": version, "review_ids": ";".join(plan["review_ids"])}
        if plan["status"] != "statement":
            manifest.append({**base, "line": "", "statement": "", "status": plan["status"], "reason": plan["reason"]})
            for h in plan["hand_edits"]:
                manifest.append({**base, "line": "", "statement": "", "status": "left_out", "reason": h})
            for d in plan["dup_notes"]:
                manifest.append({**base, "line": "", "statement": "", "status": "left_out", "reason": d})
            continue
        for text, ref, why in [(t, r, "accepted") for t, r in plan["lines"]] + plan["dup_lines"]:
            text_lines.append(text)
            manifest.append({**base, "line": str(len(text_lines)), "statement": text, "status": "statement",
                             "reason": why, "fact": (ref or {}).get("fact", ""),
                             "evidence_id": (ref or {}).get("evidence_id", ""),
                             "reference_url": (ref or {}).get("url", ""),
                             "retrieved": qs_date((ref or {}).get("fetched_at")) or "" if ref else "",
                             "reference_note": reference_note(ref, general)})
        for h in plan["hand_edits"] + plan["dup_notes"]:
            manifest.append({**base, "line": "", "statement": "", "status": "left_out", "reason": h})
    return ("\n".join(text_lines) + "\n" if text_lines else ""), manifest


def build_export(hierarchy: dict, reviews: Sequence[dict], protocol: dict, level: int = 1,
                 under: Optional[Sequence[str]] = None) -> str:
    """The QuickStatements text alone; the interface `preupload.rebuild` calls. Pure."""
    return build(hierarchy, reviews, protocol, level, under)[0]


def add_fetch_dates(hierarchy: dict, dates: Dict[str, object]) -> dict:
    """A copy of the hierarchy with `fetched_at` on each evidence entry whose id is in dates.
    node_version does not change. Pure."""
    doc = json.loads(json.dumps(hierarchy, default=str))
    for n in doc.get("nodes") or []:
        for e in n.get("evidence") or []:
            d = dates.get(e.get("evidence_id") or "")
            if d is not None:
                e["fetched_at"] = d.isoformat() if isinstance(d, datetime) else str(d)
    return doc


def add_p749_now(hierarchy: dict, read) -> dict:
    """A copy of the hierarchy with `p749_now` on each unit that has a duplicate: for the unit's
    own item and every duplicate, {item: {parent QID: present, missing, or redirect}}.
    read([items]) -> {item: {"parents": [QID], "redirect": bool}}; an item it does not return
    stays unread. node_version does not change. Pure apart from `read`."""
    doc = json.loads(json.dumps(hierarchy, default=str))
    units = [n for n in conf.reviewable_nodes(doc) if duplicate_qids(n)]
    items = sorted({q for n in units for q in [n["qid"]] + duplicate_qids(n)})
    got = read(items) if items else {}
    for n in units:
        parents = [q for q in (parent_qid(l, doc) for l in n.get("parent_links") or []) if q]
        n["p749_now"] = {q: {p: "redirect" if got[q]["redirect"] else "present" if p in got[q]["parents"] else "missing"
                             for p in parents} for q in [n["qid"]] + duplicate_qids(n) if q in got}
    return doc


# ─────────────────────────  I/O  ─────────────────────────

def read_p749(items: Sequence[str]) -> Dict[str, dict]:
    """The P749 values (deprecated ones left out) and the redirect state of each item, by SPARQL
    (read only)."""
    from wikidata_discover import sparql_helpers
    out = {q: {"parents": [], "redirect": False} for q in items}
    for i in range(0, len(items), 100):
        values = " ".join(f"wd:{q}" for q in items[i:i + 100])
        rows = sparql_helpers.execute_sparql_bindings(
            f"SELECT ?i ?p ?to WHERE {{ VALUES ?i {{ {values} }} OPTIONAL {{ ?i owl:sameAs ?to }} "
            "OPTIONAL { ?i p:P749 ?s . ?s ps:P749 ?p . "
            "FILTER NOT EXISTS { ?s wikibase:rank wikibase:DeprecatedRank } } }")
        for r in rows:
            q = _value(r["i"]).rsplit("/", 1)[-1]
            if r.get("p"):
                out[q]["parents"].append(_value(r["p"]).rsplit("/", 1)[-1])
            if r.get("to"):
                out[q]["redirect"] = True
    return out


def _value(v) -> str:
    return v["value"] if isinstance(v, dict) else str(v)


def fetch_dates(evidence_ids: Sequence[str]) -> Dict[str, object]:
    """{evidence_id: fetched_at} from the BigQuery evidence table (read only)."""
    from google.cloud import bigquery
    ids = sorted({e for e in evidence_ids if e})
    if not ids:
        return {}
    client = bigquery.Client(project=config.GCP_PROJECT)
    q = (f"SELECT evidence_id, MIN(fetched_at) AS fetched_at FROM `{config.GCP_PROJECT}.{config.RUNLOG_DATASET}.evidence` "
         "WHERE evidence_id IN UNNEST(@ids) GROUP BY evidence_id")
    job = client.query(q, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ArrayQueryParameter("ids", "STRING", ids)]))
    return {r["evidence_id"]: r["fetched_at"] for r in job.result()}


def write_manifest(path: Path, rows: Sequence[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in MANIFEST_COLUMNS})


def _git_commit() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except Exception:
        return ""


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="exporter", description=__doc__.split("\n\n")[1])
    ap.add_argument("hierarchy")
    ap.add_argument("--level", type=int, required=True, help="1 = schools, 2 = departments")
    ap.add_argument("--under", nargs="+", metavar="PARENT", help="only units under these node ids or QIDs")
    ap.add_argument("--protocol", help="review_protocol.json (default: the one at the repository root)")
    ap.add_argument("--local", help="read reviews from this JSONL file instead of BigQuery")
    ap.add_argument("--out", help="output folder (default: results/export/<QID>/<export id>)")
    ap.add_argument("--no-dates", action="store_true",
                    help="use the fetched_at and p749_now already in the file (no BigQuery or Wikidata read); "
                         "for tests and replays")
    a = ap.parse_args(argv)
    try:
        protocol = proto.load(Path(a.protocol) if a.protocol else None)
    except proto.ProtocolError as e:
        console.print(f"[red]REFUSED: {e}. Nothing was exported.[/red]")
        return 1
    from wikidata_discover import review as R
    hierarchy = conf.load_hierarchy(Path(a.hierarchy))
    if not a.no_dates:
        ids = [e.get("evidence_id") for n in hierarchy.get("nodes") or [] for e in n.get("evidence") or []]
        hierarchy = add_p749_now(add_fetch_dates(hierarchy, fetch_dates(ids)), read_p749)
    reviews = R.read_reviews(hierarchy.get("university_qid"), Path(a.local) if a.local else None)
    text, manifest = build(hierarchy, reviews, protocol, a.level, a.under)
    qid = hierarchy.get("university_qid") or "unknown"
    export_id = f"export-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
    out = Path(a.out) if a.out else EXPORT_DIR / qid / export_id
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{qid}_level{a.level}"
    (out / f"{stem}.qs").write_text(text, encoding="utf-8")
    write_manifest(out / f"{stem}_manifest.csv", manifest)
    (out / "export_input.json").write_text(json.dumps(hierarchy, default=str), encoding="utf-8")
    counts: Dict[str, int] = {}
    for r in manifest:
        if r["status"] != "statement" or r["statement"] == "CREATE":
            key = "statement nodes" if r["status"] == "statement" else r["status"]
            counts[key] = counts.get(key, 0) + 1
    meta = {"export_id": export_id, "university_qid": qid, "level": a.level, "under": a.under,
            "hierarchy": a.hierarchy, "run_id": hierarchy.get("run_id"), "git_commit": _git_commit(),
            "protocol": protocol, "reviews_from": a.local or "bigquery", "lines": len(text.splitlines()),
            "units": len({r["node_id"] for r in manifest}),
            "exported_units": len({r["node_id"] for r in manifest if r["status"] == "statement"}),
            "linked": sum(1 for r in manifest if r["status"] == "linked"),
            "left_out": len({r["node_id"] for r in manifest if r["status"] == "left_out" and not r["line"]
                             and r["reason"] and not r["reason"].startswith(("hand edit", "duplicate ", "no line for"))}),
            "duplicate_lines": sum(1 for r in manifest if r["line"] and r["reason"].startswith("duplicate of")),
            "hand_edits": sum(1 for r in manifest if r["reason"].startswith("hand edit")),
            "general_page_references": sum(1 for r in manifest if r.get("reference_note")),
            "written": datetime.now(timezone.utc).isoformat()}
    (out / "export_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    console.print(json.dumps({k: meta[k] for k in ("lines", "units", "exported_units", "linked", "left_out",
                                                   "hand_edits", "duplicate_lines", "general_page_references")}))
    console.print(f"Wrote {out}. Preview it in QuickStatements; do not run it. Check it first with:\n"
                  f"  python -m wikidata_discover.preupload {out / (stem + '.qs')} {out / (stem + '_manifest.csv')} "
                  f"{out / 'export_input.json'}" + (f" --local {a.local}" if a.local else ""))
    console.print("Nothing was written to Wikidata.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
