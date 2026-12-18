"""
The pre-upload check (Shuo, Dec 7 to 13 in the PR 30 plan): the last gate before a person
pastes a QuickStatements file into the QuickStatements tool.

It reads the export file, its manifest, the hierarchy file, the reviews, and
`review_protocol.json`, and refuses the file when any of these is true:

1. The protocol file is missing or invalid.
2. A statement line has no manifest line, or a manifest line has no statement line, or the
   two texts differ.
3. A statement's node is not in the hierarchy file, its manifest version is not the node's
   current version, or the node is not accepted on that version under the protocol.
   The review ids in the manifest must be exactly the accepts that authorize the node.
4. A node with alignment linked, pending, or uncertain has a statement. One exception (2026-12-18):
   a P749 on a confirmed duplicate item of a linked or orphan unit. Its manifest reason must be
   "duplicate of <the unit's QID>", and the item must lack that P749 (`p749_now`).
5. A statement value is not what the hierarchy file says (a hand edit): the label, the
   description, an alias, P31, P749, P17, or P856. Any other property is refused.
6. A property statement has no reference URL (S854) from the node's saved pages, or no
   retrieval date (S813).
7. An in-scope node of the levels in the file has no manifest line (a node silently dropped).
   A node left out needs status left_out and a reason; a linked node needs status linked.
8. The rebuilt export differs from the file. This needs Anya's exporter
   (`wikidata_discover.exporter.build_export`). Until it exists, the check refuses unless
   `--no-rebuild` is given, and the report says that step did not run.

The manifest is a CSV with the columns in MANIFEST_COLUMNS: one row per statement line
(status `statement`, with the line number and the exact statement text), and one row per
in-scope node with no statement (status `left_out` with a reason, or `linked`).

Usage:
    python -m wikidata_discover.preupload FILE.qs MANIFEST.csv HIERARCHY.json [--protocol P.json]
        [--under NODE_OR_QID ...] [--local reviews.jsonl] [--no-rebuild]
"""

import argparse
import csv
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from wikidata_discover import config
from wikidata_discover import protocol as proto
from wikidata_discover.eval import confidence as conf

console = config.console

MANIFEST_COLUMNS = ["line", "statement", "node_id", "node_version", "review_ids", "status", "reason"]
STATUSES = ("statement", "left_out", "linked")
EXPORTABLE = ("new", "orphan")
QID = re.compile(r"^Q\d+$")


# ─────────────────────────  PARSING  ─────────────────────────

def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v


def parse_statement(text: str) -> dict:
    """One QuickStatements V1 line (tab or | separated) as a dict: subject, prop, value, refs
    (S-property to value), and qualifiers. CREATE has prop CREATE. Pure."""
    parts = [p.strip() for p in (text.split("\t") if "\t" in text else text.split("|"))]
    if parts == ["CREATE"]:
        return {"subject": None, "prop": "CREATE", "value": "", "refs": {}, "qualifiers": {}}
    if len(parts) < 3 or len(parts) % 2 == 0:
        return {"subject": parts[0] if parts else "", "prop": "?", "value": "", "refs": {}, "qualifiers": {},
                "error": "not a statement of the form SUBJECT|PROPERTY|VALUE[|P|V ...]"}
    refs, quals = {}, {}
    for k, v in zip(parts[3::2], parts[4::2]):
        (refs if k.startswith("S") else quals)[k] = _unquote(v)
    return {"subject": parts[0], "prop": parts[1], "value": _unquote(parts[2]), "refs": refs, "qualifiers": quals}


def read_lines(text: str) -> List[Tuple[int, str]]:
    """(line number, text) for every non-empty line. Pure."""
    return [(i, line.rstrip("\r\n")) for i, line in enumerate(text.splitlines(), 1) if line.strip()]


def read_manifest(path: Path) -> List[dict]:
    with Path(path).open(newline="", encoding="utf-8") as f:
        return [{k: (v or "").strip() if k != "statement" else (v or "").rstrip("\r\n") for k, v in r.items()}
                for r in csv.DictReader(f)]


# ─────────────────────────  VALUE CHECKS  ─────────────────────────

def page_urls(node: dict) -> set:
    """URLs a reference may cite: the node's saved pages and its country source URL. Pure."""
    urls = {e.get("url") for e in node.get("evidence") or [] if e.get("url")}
    if node.get("source_url"):
        urls.add(node["source_url"])
    src = (node.get("country") or {}).get("source") or ""
    if src.startswith(("http://", "https://")):
        urls.add(src)
    return urls


def allowed_parents(node: dict) -> set:
    """Parent QIDs that a P749 statement may name: every parent of a new item, and for an
    existing item only the links that are missing or present but different. Pure."""
    out = set()
    for link in node.get("parent_links") or []:
        q = link.get("parent_qid")
        if not q:
            continue
        if node.get("alignment") == "new" or link.get("p749") in ("missing", "present but different"):
            out.add(q)
    return out


def is_duplicate(st: dict, node: dict) -> bool:
    """The statement's subject is a duplicate item of a linked or orphan unit, as the review
    sheet shows it (`wikidata_duplicates`). Pure."""
    return (node.get("alignment") in ("linked", "orphan") and bool(node.get("qid")) and bool(st["subject"])
            and st["subject"] != node["qid"] and st["subject"] in (node.get("wikidata_duplicates") or []))


def value_problems(st: dict, node: dict) -> List[str]:
    """Problems of one parsed statement against its node. Pure."""
    prop, val = st["prop"], st["value"]
    if st.get("error"):
        return [st["error"]]
    if prop == "CREATE":
        return [] if node.get("alignment") == "new" else ["CREATE for a node that already has a QID"]
    out = []
    if node.get("alignment") == "new":
        if st["subject"] != "LAST":
            out.append("a new item's statements must use LAST after its CREATE")
    elif st["subject"] != node.get("qid") and not is_duplicate(st, node):
        out.append(f"subject {st['subject']} is not the node's QID {node.get('qid')}")
    if node.get("alignment") == "orphan" and prop != "P749":
        out.append("an existing item (orphan) gets only the missing P749 statements")
    if prop == "Len":
        if val != node.get("name"):
            out.append(f"label {val!r} is not the name {node.get('name')!r}")
        return out
    if prop == "Den":
        if val != (node.get("description") or ""):
            out.append(f"description {val!r} is not {node.get('description')!r}")
        return out
    if prop == "Aen":
        if val not in (node.get("aliases") or []):
            out.append(f"alias {val!r} is not one of the node's aliases")
        return out
    if prop == "P31":
        ok = proto.TYPE_QIDS.get(node.get("unit_type") or "", ())
        if val not in ok:
            out.append(f"P31 {val} is not allowed for type {node.get('unit_type')} ({', '.join(ok) or 'none'})")
    elif prop == "P749":
        if is_duplicate(st, node):
            if val not in {l.get("parent_qid") for l in node.get("parent_links") or [] if l.get("parent_qid")}:
                out.append(f"P749 {val} is not a parent of the unit")
            state = ((node.get("p749_now") or {}).get(st["subject"]) or {}).get(val)
            if state != "missing":
                out.append(f"duplicate {st['subject']}: its P749 {val} is {state or 'not read'}, not missing")
        elif val not in allowed_parents(node):
            out.append(f"P749 {val} is not a parent link the export may write")
    elif prop == "P17":
        want = proto.expected_country(node)
        if val != want:
            out.append(f"P17 {val} is not the country {want or '(no QID)'}")
    elif prop == "P856":
        if val != node.get("website"):
            out.append(f"P856 {val} is not the website {node.get('website')}")
    else:
        return out + [f"property {prop} is not one the export writes; the check refuses it"]
    url = st["refs"].get("S854", "")
    if not url:
        out.append("no reference URL (S854)")
    elif url not in page_urls(node):
        out.append(f"reference URL {url} is not one of the node's saved pages")
    if not st["refs"].get("S813"):
        out.append("no retrieval date (S813)")
    return out


# ─────────────────────────  THE CHECK  ─────────────────────────

def check(qs_text: str, manifest: Sequence[dict], hierarchy: dict, reviews: Sequence[dict], protocol: dict,
          scope: Optional[Sequence[str]] = None, rebuilt: Optional[str] = None) -> List[str]:
    """Every reason to refuse the file; an empty list means it passes. `scope` limits rule 7 to
    these node ids (for an export of some schools only). `rebuilt` is the export rebuilt from
    the same inputs; None means the rebuild did not run. Pure."""
    problems: List[str] = []
    nodes = {n["node_id"]: n for n in conf.reviewable_nodes(hierarchy)}
    lines = dict(read_lines(qs_text))
    stmt_rows = [r for r in manifest if r.get("status") == "statement"]
    by_line: Dict[int, dict] = {}
    for r in manifest:
        if r.get("status") not in STATUSES:
            problems.append(f"manifest node {r.get('node_id')}: status must be one of {STATUSES}")
    for r in stmt_rows:
        try:
            n = int(r.get("line") or "")
        except ValueError:
            problems.append(f"manifest node {r.get('node_id')}: a statement row needs a line number")
            continue
        if n in by_line:
            problems.append(f"line {n}: two manifest rows")
        by_line[n] = r
    for n, text in sorted(lines.items()):
        r = by_line.get(n)
        if r is None:
            problems.append(f"line {n}: no manifest row ({text})")
        elif r.get("statement") != text:
            problems.append(f"line {n}: the statement differs from its manifest row")
    for n in sorted(set(by_line) - set(lines)):
        problems.append(f"manifest line {n}: no such statement in the file")

    auth_cache: Dict[str, Tuple[bool, List[str], str]] = {}
    created = set()
    for n, r in sorted(by_line.items()):
        if n not in lines:
            continue
        nid = r.get("node_id", "")
        node = nodes.get(nid)
        where = f"line {n} ({nid})"
        if node is None:
            problems.append(f"{where}: node not in the hierarchy file")
            continue
        if r.get("node_version") != conf.current_version(node):
            problems.append(f"{where}: manifest version {r.get('node_version')} is not the current version "
                            f"{conf.current_version(node)}")
        st = parse_statement(lines[n])
        dup = is_duplicate(st, node)
        if node.get("alignment") not in EXPORTABLE and not dup:
            problems.append(f"{where}: alignment {node.get('alignment')} is never exported")
        if dup != (r.get("reason") or "").startswith("duplicate of ") or \
                (dup and r.get("reason") != f"duplicate of {node['qid']}"):
            problems.append(f"{where}: the manifest reason must say \"duplicate of {node.get('qid')}\" for a "
                            "duplicate item, and only for one")
        if nid not in auth_cache:
            auth_cache[nid] = proto.authorization(node, reviews, protocol)
        ok, ids, reason = auth_cache[nid]
        if not ok:
            problems.append(f"{where}: not accepted on its current version ({reason})")
        elif sorted(x for x in r.get("review_ids", "").split(";") if x.strip()) != ids:
            problems.append(f"{where}: the manifest review ids are not the accepts that authorize the node")
        if st["prop"] == "CREATE":
            created.add(nid)
        elif st["subject"] == "LAST" and nid not in created:
            problems.append(f"{where}: LAST before the node's CREATE")
        problems += [f"{where}: {p}" for p in value_problems(st, node)]

    listed = {r.get("node_id") for r in manifest}
    for r in manifest:
        if r.get("status") == "left_out" and not r.get("reason"):
            problems.append(f"manifest node {r.get('node_id')}: left out with no reason")
        if r.get("status") == "linked" and (nodes.get(r.get("node_id")) or {}).get("alignment") != "linked":
            problems.append(f"manifest node {r.get('node_id')}: status linked, but its alignment is not linked")
    levels = {nodes[r["node_id"]].get("level") for r in stmt_rows if r.get("node_id") in nodes}
    want = [k for k, x in nodes.items() if x.get("in_scope") == "yes" and x.get("level") in levels
            and (scope is None or k in set(scope))]
    for k in want:
        if k not in listed:
            problems.append(f"node {k} ({nodes[k].get('name')}): in scope, but not in the manifest")

    if rebuilt is not None and rebuilt.strip() != qs_text.strip():
        problems.append("the rebuilt export differs from the file")
    return problems


def manifest_level(manifest: Sequence[dict], hierarchy: dict) -> Optional[int]:
    """The one level of the nodes in the manifest, or None when there are none or several
    (Anya, week 9: one file per level). Pure."""
    by_id = {n["node_id"]: n for n in hierarchy.get("nodes") or []}
    levels = {int(by_id[r["node_id"]].get("level") or 0) for r in manifest if r.get("node_id") in by_id}
    return levels.pop() if len(levels) == 1 else None


def rebuild(hierarchy: dict, reviews: Sequence[dict], protocol: dict, level: Optional[int] = None,
            under: Optional[Sequence[str]] = None) -> Optional[str]:
    """The export rebuilt with Anya's exporter, or None while it does not exist. `level` and
    `under` (added in week 9) rebuild the same level and units as the file."""
    try:
        from wikidata_discover import exporter  # noqa: F401  (Anya's week 9 exporter)
    except ImportError:
        return None
    if level is None:
        return exporter.build_export(hierarchy, reviews, protocol)
    return exporter.build_export(hierarchy, reviews, protocol, level=level, under=under)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="preupload", description=__doc__.split("\n\n")[0])
    ap.add_argument("export")
    ap.add_argument("manifest")
    ap.add_argument("hierarchy")
    ap.add_argument("--protocol", help="review_protocol.json (default: the one at the repository root)")
    ap.add_argument("--under", nargs="+", metavar="PARENT", help="the export covers only units under these")
    ap.add_argument("--local", help="read reviews from this JSONL file instead of BigQuery")
    ap.add_argument("--no-rebuild", action="store_true",
                    help="skip rule 8 (only until Anya's exporter exists; the report says so)")
    args = ap.parse_args(argv)
    from wikidata_discover import review as R
    try:
        protocol = proto.load(Path(args.protocol) if args.protocol else None)
    except proto.ProtocolError as e:
        console.print(f"[red]REFUSED: {e}[/red]")
        return 1
    hierarchy = conf.load_hierarchy(Path(args.hierarchy))
    reviews = R.read_reviews(hierarchy.get("university_qid"), Path(args.local) if args.local else None)
    scope = R.nodes_under(hierarchy, args.under) if args.under else None
    text = Path(args.export).read_text(encoding="utf-8")
    manifest = read_manifest(Path(args.manifest))
    rebuilt = None if args.no_rebuild else rebuild(hierarchy, reviews, protocol, manifest_level(manifest, hierarchy),
                                                   args.under)
    problems = check(text, manifest, hierarchy, reviews, protocol, scope, rebuilt)
    if rebuilt is None and not args.no_rebuild:
        problems.append("the export was not rebuilt: there is no exporter (use --no-rebuild only until it exists)")
    for p in problems:
        console.print(f"[red]{p}[/red]")
    if problems:
        console.print(f"[red]REFUSED: {len(problems)} problems.[/red]")
        return 1
    note = " The rebuild step did not run (--no-rebuild)." if rebuilt is None else ""
    console.print(f"[green]PASSED: {len(read_lines(text))} statement lines.{note}[/green]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
