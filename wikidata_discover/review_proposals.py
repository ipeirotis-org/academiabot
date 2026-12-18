"""Review proposals (rules 9.4 and 9.5): a sheet for a person to approve or reject.

Reads hierarchy files (week 8 depth 2 runs) and the Wikidata snapshot saved next to each one
(`<run>/hierarchy/<QID>/snapshot.json`). Writes:

  results/review_proposals/proposals.csv        one row per proposal, with blank decision, reviewer, notes
  results/review_proposals/proposal_counts.csv  counts per kind and strength

(Its own folder since 2026-12-18: Shuo's review code ignores results/review/ and writes its sheets
there.) Copies go to the bucket and are never overwritten (if_generation_match=0):

  --upload LABEL        the two files above, to gs://academiabot/review_proposals/<LABEL>/
  upload-filled FILE --reviewer NAME
                        a filled copy, to gs://academiabot/review_proposals/filled/<UTC time>_<NAME>_<file name>

Two kinds of proposal:

- duplicate (rule 9.4): two Wikidata items that may be one unit. Pairs come from the snapshot
  (the same name under the same parent, a shared website, ROR, ISNI, or Ringgold id), from a
  node's `wikidata_duplicates`, and from similar names under one parent. Strength is `strong`
  only with a shared website, ISNI, Ringgold, or ROR id, else `weak`: a shared parent and a similar
  name (UAMS Q7863741 and Q101024194), or a shared location or street address, because one
  building holds many units (Teachers College; Anya, 2026-12-11). The suggested canonical item is the one
  with a Wikipedia sitelink, then more statements, then the lower Q-number
  (modeling_rules.canonical_qid). The action is always "suggest merge for a person; we never merge".
  Only units are paired: nodes of the tree, and snapshot items that the snapshot rules type as a
  school, department, program, or campus and the modeling rules keep (else
  `skipped_out_of_scope`: telescopes, sports teams). A pair whose names give two different types
  (a department and a lab) is `skipped_by_guard`; a pair with the university is `skipped_university`.
- wrong_type (rule 9.5): a node whose P31 contradicts the type that its name gives
  (modeling_rules.p31_conflict), with the current P31, our proposed type, and the evidence (the
  name, and whether the saved page names the unit). A college or school typed "faculty" is never
  listed: the week 7 spot check showed that this fits. Our own type (from the name and the page)
  must agree with the name: when they disagree, a person could not tell which type to propose.

A rerun keeps the decision, reviewer, and notes already filled in for the same proposal_id.
Read only: SPARQL reads (ISNI, Ringgold, sitelinks, statements, location, P31, label) are saved
under results/review_proposals/wikidata_reads/ and reused with --reuse-reads. No AI call. Never writes
to Wikidata and never merges anything.

  python -m wikidata_discover.review_proposals FILE_OR_GS_URI [...] [--reuse-reads] [--no-wikidata] [--upload LABEL]
  python -m wikidata_discover.review_proposals upload-filled FILE --reviewer NAME
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from rapidfuzz import fuzz

from wikidata_discover import modeling_rules as mr
from wikidata_discover.duplicate_mapping import initials
from wikidata_discover.structure_check import duplicate_pairs, out_of_scope, p31_labels, site

RESULTS = Path(__file__).resolve().parent / "results"
OUT = RESULTS / "review_proposals"
BUCKET_DIR = "review_proposals"
MERGE_ACTION = "suggest merge for a person; we never merge"
TYPE_ACTION = "suggest a P31 change for a person; we never edit Wikidata"
DECISIONS = ("approve", "reject", "unsure")
REVIEW_COLUMNS = ["decision", "reviewer", "notes"]
COLUMNS = ["proposal_id", "kind", "university_qid", "university_label", "qid", "other_qid", "name",
           "other_name", "node_ids", "strength", "evidence", "suggested_canonical_qid", "canonical_reason",
           "current_p31", "proposed_type", "action", "run_id"] + REVIEW_COLUMNS
SIMILAR = 85          # rapidfuzz ratio of the core names for a "similar name"
STRONG_WORDS = ("shared website", "shared ISNI", "shared Ringgold", "shared ROR")


# ── pure parts ──────────────────────────────────────────────────────────

def proposal_id(kind: str, *parts: str) -> str:
    """A stable id: the same proposal gets the same id in every run. Pure."""
    key = "|".join([kind] + sorted(p for p in parts if p) if kind == "duplicate" else [kind] + list(parts))
    return f"{'dup' if kind == 'duplicate' else 'type'}-{hashlib.sha1(key.encode()).hexdigest()[:10]}"


def core(name: str, university: str) -> str:
    """The name without the university's name and initials, normalized. Pure."""
    words = mr.strip_university(name, university).split()
    uni = set(mr.norm(university).split())
    return " ".join(w for w in words if w != initials(university) and w not in uni)


def guard(a: str, b: str, university: str) -> Optional[str]:
    """Why a pair must not be proposed, or None. Never evidence itself: two names that give two
    different types (a department and a lab), or one item that is the university. Pure."""
    if mr.norm(a) == mr.norm(university) or mr.norm(b) == mr.norm(university):
        return "one item is the university itself"
    ta, tb = mr.type_from_name(a), mr.type_from_name(b)
    if ta and tb and ta != tb:
        return f"the names give two types ({ta}, {tb})"
    return None


def location_key(loc: dict) -> List[str]:
    """Comparable location values of an item: street address, and coordinates to 4 decimals
    (about 10 m). Pure."""
    out = []
    for a in loc.get("address") or []:
        if a.strip():
            out.append("address " + mr.norm(a))
    for c in loc.get("coords") or []:
        try:
            lon, lat = c.replace("Point(", "").replace(")", "").split()
            out.append(f"coordinates {float(lat):.4f},{float(lon):.4f}")
        except ValueError:
            continue
    return out


def item_facts(q: str, snap: dict, reads: dict, nodes_by_qid: Dict[str, List[dict]]) -> dict:
    """Everything the pair rules need about one item, from the snapshot, the reads, and our nodes."""
    u = snap["units"].get(q) or {}
    r = reads.get(q) or {}
    sites = {site(w.get("value")) for w in u.get("P856") or [] if site(w.get("value"))}
    sites |= {site(s) for s in r.get("websites") or [] if site(s)}
    return {"qid": q, "label": u.get("label") or r.get("label") or q,
            "parents": sorted({p["parent"] for p in u.get("parents") or []}),
            "sites": sites, "ror": {x.get("value") for x in u.get("P6782") or [] if x.get("value")} | set(r.get("ror") or []),
            "isni": set(r.get("isni") or []), "ringgold": set(r.get("ringgold") or []),
            "location": set(location_key(r)), "sitelinks": r.get("sitelinks"), "statements": r.get("statements"),
            "node_ids": sorted(n["node_id"] for n in nodes_by_qid.get(q, []))}


def pair_evidence(a: dict, b: dict, university: str) -> Tuple[str, List[str]]:
    """(strength, evidence) for a pair. strong: a shared website, ISNI, Ringgold, or ROR id.
    weak: anything else, also a shared location (listed only with a shared parent). Pure."""
    ev = []
    parents = sorted(set(a["parents"]) & set(b["parents"]))
    for key, label in (("sites", "website"), ("location", "location"), ("isni", "ISNI"),
                       ("ringgold", "Ringgold"), ("ror", "ROR")):
        shared = sorted(a[key] & b[key])
        if shared and (key != "location" or parents):   # a location counts with a shared parent
            ev.append(f"shared {label} {shared[0]}")
    if parents:
        ev.append(f"same parent {parents[0]}")
    ratio = fuzz.ratio(core(a["label"], university), core(b["label"], university))
    if ratio >= SIMILAR:
        ev.append(f"similar name ({ratio:.0f})")
    strong = any(e.startswith(STRONG_WORDS) for e in ev)
    return ("strong" if strong else "weak"), ev


def similar_pairs(snap: dict) -> List[Tuple[str, str]]:
    """Snapshot items with one parent in common and similar core names. Pure."""
    uni = snap.get("university_label") or ""
    by_parent: Dict[str, List[str]] = defaultdict(list)
    for q, u in snap["units"].items():
        if q == snap.get("university_qid") or out_of_scope(u):
            continue
        for p in {p["parent"] for p in u.get("parents") or []}:
            by_parent[p].append(q)
    out = set()
    for qs in by_parent.values():
        for a, b in combinations(sorted(set(qs)), 2):
            ca, cb = core(snap["units"][a].get("label") or "", uni), core(snap["units"][b].get("label") or "", uni)
            if ca and cb and fuzz.ratio(ca, cb) >= SIMILAR:
                out.add((a, b))
    return sorted(out)


def candidate_pairs(doc: dict, snap: dict, reads: dict) -> List[Tuple[str, str]]:
    """Every pair to look at: snapshot rules, node duplicates, similar names. Pure."""
    ids = {q: {"isni": r.get("isni") or [], "ringgold": r.get("ringgold") or []} for q, r in reads.items()}
    pairs = {tuple(sorted((a, b))) for a, b, _ in duplicate_pairs(snap, ids)}
    for n in doc.get("nodes") or []:
        group = {x for x in (n.get("wikidata_duplicates") or []) + [n.get("qid")] if x}
        for x, y in combinations(sorted(group), 2):
            pairs.add((x, y))
    pairs |= set(similar_pairs(snap))
    pairs |= set(read_pairs(snap, reads))
    return sorted(pairs)


def read_pairs(snap: dict, reads: dict) -> List[Tuple[str, str]]:
    """Pairs from the Wikidata reads: a shared ROR id, or the same location under the same
    parent (rule 9.4; one building can hold several departments, so a location alone is not
    enough). A group of 5 or more is a portal or a building, not one unit. Pure."""
    keys: Dict[Tuple, List[str]] = defaultdict(list)
    for q, r in reads.items():
        for v in r.get("ror") or []:
            keys[("ror", v)].append(q)
        parents = {p["parent"] for p in (snap["units"].get(q) or {}).get("parents") or []}
        for loc in location_key(r):
            for p in parents:
                keys[("location", p, loc)].append(q)
    out = set()
    for qs in keys.values():
        qs = sorted(set(qs))
        if 2 <= len(qs) <= 4:
            out |= set(combinations(qs, 2))
    return sorted(out)


def in_scope_items(doc: dict, snap: dict) -> set:
    """QIDs that are units for this sheet: every node of the tree, and every snapshot item that
    rules type as a school, department, program, or campus and the modeling rules keep (not
    left out of the file as out of scope, not out under Q6 extended). A telescope or a sports
    team is never half of a pair. Pure."""
    from wikidata_discover import hierarchy_file as hf
    keep = {n["qid"] for n in doc.get("nodes") or [] if n.get("qid")}
    out_file = {l.get("qid") for l in doc.get("left_out") or []
                if l.get("qid") and not (l.get("reason") or "").startswith("not placed")}
    old = hf.APPLY_RULES
    hf.APPLY_RULES = True
    try:
        for q, u in snap["units"].items():
            if q in keep or q in out_file or out_of_scope(u):
                continue
            labels = p31_labels(u)
            t, scope, _ = hf.classify_snapshot_unit(u)
            if scope != "yes" or t not in ("school", "department", "program", "campus") \
                    or mr.more_out_of_scope(u.get("label") or "", labels):
                continue
            if mr.scope(u.get("label") or "")[0] == "no":
                continue
            keep.add(q)
    finally:
        hf.APPLY_RULES = old
    return keep


def pair_in_scope(qa: str, qb: str, scope_ok: set, in_snapshot: set) -> bool:
    """Both items are units; or one is a node of the tree and the other is outside the snapshot
    (an item alignment named as a duplicate: the snapshot cannot say what it is). Pure."""
    if qa in scope_ok and qb in scope_ok:
        return True
    return any(x in scope_ok and y not in in_snapshot for x, y in ((qa, qb), (qb, qa)))


def duplicate_proposals(doc: dict, snap: dict, reads: dict) -> Tuple[List[dict], Counter]:
    """Duplicate rows for one university, and the skipped pairs by reason (skipped_university,
    skipped_out_of_scope, skipped_by_guard). Pure."""
    uq, ul = doc["university_qid"], doc.get("university_label") or snap.get("university_label") or ""
    by_qid: Dict[str, List[dict]] = defaultdict(list)
    for n in doc.get("nodes") or []:
        if n.get("qid"):
            by_qid[n["qid"]].append(n)
    rows, skipped = [], Counter()
    scope_ok = in_scope_items(doc, snap)
    for qa, qb in candidate_pairs(doc, snap, reads):
        if uq in (qa, qb):
            skipped["skipped_university"] += 1
            continue
        if not pair_in_scope(qa, qb, scope_ok, set(snap["units"])):
            skipped["skipped_out_of_scope"] += 1
            continue
        a, b = item_facts(qa, snap, reads, by_qid), item_facts(qb, snap, reads, by_qid)
        if guard(a["label"], b["label"], ul):
            skipped["skipped_by_guard"] += 1
            continue
        strength, ev = pair_evidence(a, b, ul)
        canon, why = mr.canonical_qid([a, b])
        rows.append({"proposal_id": proposal_id("duplicate", qa, qb), "kind": "duplicate",
                     "university_qid": uq, "university_label": ul, "qid": qa, "other_qid": qb,
                     "name": a["label"], "other_name": b["label"], "node_ids": " ".join(a["node_ids"] + b["node_ids"]),
                     "strength": strength, "evidence": "; ".join(ev) or "named as a possible duplicate by alignment",
                     "suggested_canonical_qid": canon, "canonical_reason": why, "current_p31": "",
                     "proposed_type": "", "action": MERGE_ACTION, "run_id": doc.get("run_id") or ""})
    return rows, skipped


def faculty_fits(name: str, labels: Iterable[str]) -> bool:
    """A college or school typed "faculty" fits (week 7 spot check): never a proposal. Pure."""
    mapped = {mr.P31_TYPES.get((l or "").lower()) for l in labels} - {None}
    return mr.type_from_name(name) == "school" and mapped == {"faculty"}


def type_proposals(doc: dict, snap: dict, reads: dict) -> List[dict]:
    """Wrong type rows for one university: one per node QID whose P31 contradicts the name. Pure."""
    uq, ul = doc["university_qid"], doc.get("university_label") or snap.get("university_label") or ""
    by_qid: Dict[str, List[dict]] = defaultdict(list)
    for n in doc.get("nodes") or []:
        if n.get("qid") and n["qid"] != uq:
            by_qid[n["qid"]].append(n)
    rows = []
    for q, nodes in sorted(by_qid.items()):
        u = snap["units"].get(q)
        labels = p31_labels(u) if u else list((reads.get(q) or {}).get("p31_labels") or [])
        n = nodes[0]
        name = mr.strip_university(n["name"], ul) or n["name"]
        why = mr.p31_conflict(name, labels)
        if not why or faculty_fits(name, labels):
            continue
        # Our type (from the name and the page) must agree with the name; when they disagree a
        # person cannot tell which type to propose, so it is not a proposal.
        named = mr.type_from_name(name)
        if (named if named != "faculty" else "school") != n.get("unit_type"):
            continue
        on_page = sorted({e.get("name_on_page") or "" for e in n.get("evidence") or [] if e.get("fact") == "unit"} - {""})
        proposed = mr.type_from_name(name)
        ev = [f"the name says {proposed}", f"our type {n.get('unit_type')}",
              f"saved page names the unit: {'/'.join(on_page) or 'no saved page'}"]
        if n.get("source_url"):
            ev.append(f"page {n['source_url']}")
        rows.append({"proposal_id": proposal_id("wrong_type", q, proposed or ""), "kind": "wrong_type",
                     "university_qid": uq, "university_label": ul, "qid": q, "other_qid": "",
                     "name": n["name"], "other_name": "", "node_ids": " ".join(sorted(x["node_id"] for x in nodes)),
                     "strength": "", "evidence": "; ".join(ev), "suggested_canonical_qid": "", "canonical_reason": "",
                     "current_p31": ", ".join(labels), "proposed_type": proposed or "", "action": TYPE_ACTION,
                     "run_id": doc.get("run_id") or ""})
    return rows


def keep_decisions(rows: List[dict], old: List[dict]) -> List[dict]:
    """Copy decision, reviewer, and notes from an earlier sheet, by proposal_id. Pure."""
    by_id = {o.get("proposal_id"): o for o in old}
    out = []
    for r in rows:
        o = by_id.get(r["proposal_id"]) or {}
        out.append({**r, **{c: (o.get(c) or "") for c in REVIEW_COLUMNS}})
    return out


def counts(rows: List[dict], skipped: Counter) -> List[dict]:
    c = Counter((r["kind"], r["strength"] or "-") for r in rows)
    out = [{"kind": k, "strength": s, "count": n} for (k, s), n in sorted(c.items())]
    for why in ("skipped_out_of_scope", "skipped_by_guard", "skipped_university"):
        out.append({"kind": "duplicate", "strength": why, "count": skipped.get(why, 0)})
    out.append({"kind": "all", "strength": "-", "count": len(rows)})
    return out


def wanted_qids(doc: dict, snap: dict) -> List[str]:
    qs = set(snap["units"]) | {n["qid"] for n in doc.get("nodes") or [] if n.get("qid")}
    for n in doc.get("nodes") or []:
        qs |= {d for d in n.get("wikidata_duplicates") or [] if d}
    return sorted(q for q in qs if q and q.startswith("Q"))


# ── I/O ─────────────────────────────────────────────────────────────────

QUERIES = {
    "ids": ("SELECT ?item ?isni ?ring ?ror WHERE {{ VALUES ?item {{ {vals} }} "
            "{{ ?item wdt:P213 ?isni }} UNION {{ ?item wdt:P3500 ?ring }} UNION {{ ?item wdt:P6782 ?ror }} }}"),
    "meta": ("SELECT ?item ?sl ?st WHERE {{ VALUES ?item {{ {vals} }} "
             "?item wikibase:sitelinks ?sl ; wikibase:statements ?st . }}"),
    "where": ("SELECT ?item ?addr ?coord ?site WHERE {{ VALUES ?item {{ {vals} }} "
              "{{ ?item wdt:P6375 ?addr }} UNION {{ ?item wdt:P625 ?coord }} UNION {{ ?item wdt:P856 ?site }} }}"),
    "p31": ("SELECT ?item ?label ?p31Label WHERE {{ VALUES ?item {{ {vals} }} "
            "OPTIONAL {{ ?item rdfs:label ?label FILTER(LANG(?label) = 'en') }} "
            "OPTIONAL {{ ?item wdt:P31 ?p31 . ?p31 rdfs:label ?p31Label FILTER(LANG(?p31Label) = 'en') }} }}"),
}


def fold(reads: Dict[str, dict], what: str, bindings: List[dict]) -> None:
    """Add SPARQL bindings of one read to reads. Pure on its arguments."""
    def add(d, k, v):
        if v not in d.setdefault(k, []):
            d[k].append(v)
    for b in bindings:
        q = b["item"]["value"].rsplit("/", 1)[-1]
        d = reads.setdefault(q, {})
        val = {k: v["value"] for k, v in b.items()}
        if what == "ids":
            for k, key in (("isni", "isni"), ("ring", "ringgold"), ("ror", "ror")):
                if k in val:
                    add(d, key, val[k])
        elif what == "meta":
            d["sitelinks"], d["statements"] = int(val["sl"]), int(val["st"])
        elif what == "where":
            for k, key in (("addr", "address"), ("coord", "coords"), ("site", "websites")):
                if k in val:
                    add(d, key, val[k])
        else:
            if val.get("label"):
                d["label"] = val["label"]
            if val.get("p31Label"):
                add(d, "p31_labels", val["p31Label"])


def read_wikidata(qids: List[str], folder: Path, reuse: bool, batch: int = 200) -> Dict[str, dict]:
    """Read-only SPARQL; every response is saved and, with reuse, read back instead."""
    from wikidata_discover import sparql_helpers
    folder.mkdir(parents=True, exist_ok=True)
    reads: Dict[str, dict] = {}
    for what, template in QUERIES.items():
        for i in range(0, len(qids), batch):
            chunk = qids[i:i + batch]
            query = template.format(vals=" ".join(f"wd:{q}" for q in chunk))
            key = hashlib.sha1(query.encode()).hexdigest()[:16]
            path = folder / f"{what}_{key}.json"
            if reuse and path.exists():
                bindings = json.loads(path.read_text())["bindings"]
            else:
                bindings = sparql_helpers.execute_sparql_bindings(query)
                path.write_text(json.dumps({"query": query, "bindings": bindings}))
                time.sleep(0.3)
            fold(reads, what, bindings)
    return reads


def load_json(where: str) -> dict:
    if where.startswith("gs://"):
        from google.cloud import storage
        bucket, _, name = where[5:].partition("/")
        return json.loads(storage.Client().bucket(bucket).blob(name).download_as_text())
    return json.loads(Path(where).read_text())


def snapshot_path(hfile: str, qid: str) -> str:
    """<run>/hierarchy/<QID>.json -> <run>/hierarchy/<QID>/snapshot.json. Pure."""
    base = hfile.rsplit("/", 1)[0] if "/" in hfile else "."
    return f"{base}/{qid}/snapshot.json"


def read_csv(path: Path) -> List[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: List[dict], columns: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def build(files: List[str], out: Path = OUT, reuse_reads: bool = False, wikidata: bool = True,
          load=load_json, reader=read_wikidata) -> Tuple[List[dict], List[dict]]:
    rows, skipped = [], Counter()
    for f in files:
        doc = load(f)
        snap = load(snapshot_path(f, doc["university_qid"]))
        reads = reader(wanted_qids(doc, snap), out / "wikidata_reads" / doc["university_qid"], reuse_reads) \
            if wikidata else {}
        dup, sk = duplicate_proposals(doc, snap, reads)
        rows += dup + type_proposals(doc, snap, reads)
        skipped.update(sk)
    seen, unique = set(), []
    for r in rows:
        if r["proposal_id"] not in seen:
            seen.add(r["proposal_id"])
            unique.append(r)
    unique = keep_decisions(unique, read_csv(out / "proposals.csv"))
    cnt = counts(unique, skipped)
    write_csv(out / "proposals.csv", unique, COLUMNS)
    write_csv(out / "proposal_counts.csv", cnt, ["kind", "strength", "count"])
    return unique, cnt


def bucket_names(label: str, files: List[str]) -> List[str]:
    """Bucket object names for an upload under one label. A label is one safe path part. Pure."""
    import re
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", label or "") or label in (".", ".."):
        raise SystemExit(f"a label is letters, digits, '.', '-', '_' (at most 100), not {label!r}. Nothing was uploaded.")
    return [f"{BUCKET_DIR}/{label}/{Path(f).name}" for f in files]


def filled_name(path: str, reviewer: str, now) -> str:
    """The bucket object name of one filled copy. Pure."""
    import re
    who = re.sub(r"[^A-Za-z0-9_-]+", "-", reviewer or "").strip("-")
    if not who:
        raise SystemExit("--reviewer needs a name. Nothing was uploaded.")
    return f"{BUCKET_DIR}/filled/{now.strftime('%Y%m%dT%H%M%SZ')}_{who}_{Path(path).name}"


def upload_new(bucket, pairs: List[Tuple[str, str]]) -> List[str]:
    """Upload (local path, object name) pairs, none of which may exist yet: check them all
    first, so nothing is overwritten and no half set is left."""
    there = [name for _, name in pairs if bucket.blob(name).exists()]
    if there:
        raise SystemExit(f"already in gs://{bucket.name}/: {', '.join(there)}. Nothing was uploaded.")
    done = []
    for local, name in pairs:
        bucket.blob(name).upload_from_filename(local, content_type="text/csv", if_generation_match=0)
        done.append(f"gs://{bucket.name}/{name}")
    return done


def _bucket():
    from google.cloud import storage
    from wikidata_discover import config
    return storage.Client(project=config.GCP_PROJECT).bucket("academiabot")


def main(argv=None) -> None:
    import sys
    from datetime import datetime, timezone
    from wikidata_discover import config
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["upload-filled"]:
        up = argparse.ArgumentParser(prog="review_proposals upload-filled")
        up.add_argument("file")
        up.add_argument("--reviewer", required=True)
        u = up.parse_args(argv[1:])
        if not Path(u.file).is_file():
            raise SystemExit(f"{u.file} is not a file. Nothing was uploaded.")
        name = filled_name(u.file, u.reviewer, datetime.now(timezone.utc))
        for d in upload_new(_bucket(), [(u.file, name)]):
            config.console.print(f"uploaded {d}")
        return
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", help="hierarchy files: local paths or gs:// URIs")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--reuse-reads", action="store_true", help="use the saved Wikidata reads")
    ap.add_argument("--no-wikidata", action="store_true", help="no Wikidata reads (snapshot only)")
    ap.add_argument("--upload", metavar="LABEL", help="copy the list to gs://academiabot/review_proposals/LABEL/")
    a = ap.parse_args(argv)
    if a.upload:
        bucket_names(a.upload, [])          # a bad label stops before any work
    rows, cnt = build(a.files, Path(a.out), a.reuse_reads, not a.no_wikidata)
    for c in cnt:
        config.console.print(f"{c['kind']:10} {c['strength']:17} {c['count']}")
    config.console.print(f"Wrote {Path(a.out) / 'proposals.csv'} ({len(rows)} proposals). Nothing was written to Wikidata.")
    if a.upload:
        local = [str(Path(a.out) / "proposals.csv"), str(Path(a.out) / "proposal_counts.csv")]
        for d in upload_new(_bucket(), list(zip(local, bucket_names(a.upload, local)))):
            config.console.print(f"uploaded {d}")

if __name__ == "__main__":
    main()
