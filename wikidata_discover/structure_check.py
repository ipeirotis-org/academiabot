"""Read-only structure check (extra work beyond week 7; see AGENTS.md).

Flags, one flag type each, over three saved sources:
  - NYU's week 6 hierarchy file (results/hierarchy/Q49210.json, run discover-20261118T192056Z-01d646)
  - the snapshot-us-tier1 snapshots (results/runs/snapshot-us-tier1/snapshots/<QID>.json)
  - the A1 sample: gs://academiabot/a1/ labels and the saved searches of run a1-eval-20261118T145714Z-8af05f

Flag types (in build order):
  a duplicate_items          two Wikidata items for one unit (same name and parent, or a shared
                             ISNI, Ringgold, ROR, or website), with the suggested canonical QID
  b same_name_as_university  a unit with the same name as its university
  c no_label_no_p31          a search candidate with no label and no P31 (likely a scholarly article)
  d p31_contradicts_name     a Wikidata type that contradicts the name (rule 9.5: report, do not fix)
  e attached_to_university   a department attached to the university instead of its school
  f several_parents          one unit under several parents in our tree
  g similar_name_other_type  similar names with different unit types (a college and a campus)

No AI call. No Wikidata write. Wikidata reads: SPARQL for ISNI (P213), Ringgold (P3500),
sitelinks, and statement counts, through sparql_helpers, saved under results/week7/wikidata_reads/.
results/cache is never read or written.

  python -m wikidata_discover.structure_check [--no-wikidata]
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import re
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from rapidfuzz import fuzz

from wikidata_discover import modeling_rules as mr

RESULTS = Path(__file__).resolve().parent / "results"
OUT = RESULTS / "week7"
NYU_FILE = RESULTS / "hierarchy" / "Q49210.json"
SNAP_DIR = RESULTS / "runs" / "snapshot-us-tier1" / "snapshots"
A1_RUN = "a1-eval-20261118T145714Z-8af05f"
FLAGS = {
    "a": "duplicate_items", "b": "same_name_as_university", "c": "no_label_no_p31",
    "d": "p31_contradicts_name", "e": "attached_to_university", "f": "several_parents",
    "g": "similar_name_other_type",
}
COLUMNS = ["flag", "source", "university_qid", "university_label", "qid", "other_qid", "node_id",
           "name", "other_name", "reason", "evidence", "suggested_canonical_qid", "canonical_reason"]
DOWN = ("P527", "P355", "P199")  # a statement on the parent that points down


def site(url: str) -> str:
    """A website without scheme, www, and trailing slash, for comparison. Pure."""
    if not url:
        return ""
    p = urlparse(url if "//" in url else "//" + url)
    return (p.netloc.lower().removeprefix("www.") + p.path.rstrip("/").lower())


def flag(code, source, uq="", ul="", qid="", other_qid="", node_id="", name="", other_name="",
         reason="", evidence="", canonical="", canonical_reason="") -> dict:
    return {"flag": FLAGS[code], "source": source, "university_qid": uq, "university_label": ul,
            "qid": qid, "other_qid": other_qid, "node_id": node_id, "name": name,
            "other_name": other_name, "reason": reason, "evidence": evidence,
            "suggested_canonical_qid": canonical, "canonical_reason": canonical_reason}


def unit_parents(u: dict) -> List[str]:
    return sorted({p["parent"] for p in u.get("parents") or []})


def p31_labels(u: dict) -> List[str]:
    return [p.get("label") or "" for p in u.get("P31") or []]


def is_chair(u: dict) -> bool:
    return any(p.get("qid") in mr.CHAIR_P31 for p in u.get("P31") or [])


def out_of_scope(u: dict) -> bool:
    """Chairs, offices, museums, and libraries (rules 1, 6, 7): never flagged as units."""
    return is_chair(u) or mr.scope(u.get("label") or "", [p.get("qid") for p in u.get("P31") or []])[0] == "no"


# a. Two Wikidata items for one unit.
def duplicate_pairs(snap: dict, ids: Dict[str, dict]) -> List[Tuple[str, str, List[str]]]:
    """Pairs of snapshot items that look like one unit: the same name (university name removed)
    and a shared parent, or a shared ISNI, Ringgold, ROR, or website. Pure.
    ids: {qid: {isni: [...], ringgold: [...]}} from Wikidata (may be empty)."""
    uni = snap.get("university_label") or ""
    units = {q: u for q, u in snap["units"].items() if not out_of_scope(u) and q != snap.get("university_qid")}
    keys: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for q, u in units.items():
        core = mr.strip_university(u.get("label") or "", uni)
        for p in unit_parents(u):
            keys[("name+parent", f"{core}|{p}")].append(q)
        for w in u.get("P856") or []:
            if site(w.get("value")):
                keys[("website", site(w["value"]))].append(q)
        for r in u.get("P6782") or []:
            keys[("ROR", r.get("value"))].append(q)
        for k, label in (("isni", "ISNI"), ("ringgold", "Ringgold")):
            for v in (ids.get(q) or {}).get(k) or []:
                keys[(label, v)].append(q)
    pairs: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for (kind, value), qs in keys.items():
        qs = sorted(set(qs))
        if len(qs) < 2 or len(qs) > 4:  # a website shared by 5 or more items is a portal, not one unit
            continue
        for a, b in combinations(qs, 2):
            if kind == "name+parent":
                pairs[(a, b)].append(f"same name and same parent {value.split('|')[1]}")
            else:
                pairs[(a, b)].append(f"shared {kind} {value}")
    return [(a, b, ev) for (a, b), ev in sorted(pairs.items())]


# f. One unit under several parents in our tree.
def several_parents_nodes(nodes: List[dict]) -> List[Tuple[str, List[dict]]]:
    """QIDs (including a QID the one-QID rule removed) held by nodes under 2 or more parents,
    and nodes with 2 or more parent_ids. Pure."""
    from wikidata_discover.scripts.week7_oddities import removed_qid
    by_qid: Dict[str, List[dict]] = defaultdict(list)
    for n in nodes:
        q = removed_qid(n)
        if q:
            by_qid[q].append(n)
    out = []
    for q, ns in sorted(by_qid.items()):
        parents = {p for n in ns for p in n.get("parent_ids") or []}
        if len(parents) > 1:
            out.append((q, ns))
    return out


# g. Similar names, different types.
TYPE_WORDS = r"\b(college|campus|school|faculty|department|dept|division|institute|center|centre|program|of|the|and)\b"


def core_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(TYPE_WORDS, " ", mr.norm(name))).strip()


def similar_other_type(names: List[Tuple[str, str]], university: str = "",
                       threshold: int = 90) -> List[Tuple[str, str, str, str]]:
    """Pairs (id, name) whose core names (university name and type words removed) are similar
    but whose name types differ, one of them a campus. Pure."""
    rows = []
    typed = [(i, n, mr.type_from_name(n), core_name(mr.strip_university(n, university))) for i, n in names]
    typed = [t for t in typed if t[2] and len(t[3]) >= 4]
    for (i, n, t, c), (j, m, s, d) in combinations(typed, 2):
        if t != s and "campus" in (t, s) and fuzz.ratio(c, d) >= threshold:
            rows.append((i, j, n, m))
    return rows


def check_snapshot(snap: dict, ids: Dict[str, dict], meta: Dict[str, dict]) -> List[dict]:
    uq, ul = snap["university_qid"], snap.get("university_label") or ""
    src = "snapshot-us-tier1"
    units = snap["units"]
    rows = []
    for a, b, ev in duplicate_pairs(snap, ids):
        canon, why = mr.canonical_qid([dict(qid=q, **(meta.get(q) or {})) for q in (a, b)]) if meta else ("", "")
        rows.append(flag("a", src, uq, ul, a, b, name=units[a]["label"], other_name=units[b]["label"],
                         reason="two Wikidata items may be one unit (rule 9.4: flag, never merge)",
                         evidence="; ".join(ev), canonical=canon, canonical_reason=why))
    for q, u in units.items():
        if q == uq or out_of_scope(u):
            continue
        name = u.get("label") or ""
        if mr.norm(name) == mr.norm(ul):
            rows.append(flag("b", src, uq, ul, q, name=name, reason="the unit has the university's name (rule 9.2)",
                             evidence=f"label {name!r} = university label"))
        if name == q and not u.get("P31"):
            rows.append(flag("c", src, uq, ul, q, reason="no label and no P31", evidence="snapshot"))
        why = mr.p31_conflict(name, p31_labels(u))
        if why:
            rows.append(flag("d", src, uq, ul, q, name=name, reason=why,
                             evidence="P31: " + ", ".join(p31_labels(u))))
        name_type = mr.type_from_name(mr.strip_university(name, ul))
        is_dept = name_type == "department" or (name_type is None and any("department" in lbl for lbl in p31_labels(u)))
        if is_dept and uq in unit_parents(u):
            props = sorted({p["prop"] for p in u["parents"] if p["parent"] == uq})
            rows.append(flag("e", src, uq, ul, q, name=name,
                             reason=f"{mr.HELD}: a department attached to the university (question 10.6)",
                             evidence=f"{'/'.join(props)} to {uq}; other parents: "
                                      f"{', '.join(p for p in unit_parents(u) if p != uq) or 'none'}"))
    for i, j, n, m in similar_other_type([(q, u.get("label") or "") for q, u in units.items()
                                          if q != uq and not out_of_scope(u)], ul):
        rows.append(flag("g", src, uq, ul, i, j, name=n, other_name=m,
                         reason="similar names, different types: two units (rule 9.3, proposed)",
                         evidence=f"{mr.type_from_name(n)} vs. {mr.type_from_name(m)}"))
    return rows


def check_nyu(doc: dict, snap_units: Dict[str, dict]) -> List[dict]:
    from wikidata_discover.scripts.week7_oddities import removed_qid
    uq, ul = doc["university_qid"], doc["university_label"]
    src = f"nyu-week6 {doc['run_id']}"
    nodes = doc["nodes"]
    by_id = {n["node_id"]: n for n in nodes}
    rows = []
    for n in nodes:
        for d in n.get("wikidata_duplicates") or []:
            other = d.get("qid") if isinstance(d, dict) else d
            rows.append(flag("a", src, uq, ul, n.get("qid") or "", other or "", n["node_id"], n["name"],
                             reason="week 6 alignment flagged a second item for this unit", evidence=json.dumps(d)))
        if n.get("level") and mr.norm(n["name"]) == mr.norm(ul):
            rows.append(flag("b", src, uq, ul, n.get("qid") or "", node_id=n["node_id"], name=n["name"],
                             reason="the unit has the university's name (rule 9.2)"))
        q = n.get("qid")
        if q and q in snap_units:
            why = mr.p31_conflict(n["name"], p31_labels(snap_units[q]))
            if why:
                rows.append(flag("d", src, uq, ul, q, node_id=n["node_id"], name=n["name"], reason=why,
                                 evidence="P31: " + ", ".join(p31_labels(snap_units[q]))))
    for q, ns in several_parents_nodes(nodes):
        parents = sorted({by_id[p]["name"] if p in by_id else ("New York University" if p == "root" else p)
                          for n in ns for p in n.get("parent_ids") or []})
        rows.append(flag("f", src, uq, ul, q, node_id=" ".join(n["node_id"] for n in ns), name=ns[0]["name"],
                         reason=f"one unit under {len(parents)} parents in our tree (question 10.3)",
                         evidence="parents: " + "; ".join(parents)))
    return rows


def a1_pair_evidence(a: str, b: str, details: Dict[str, dict], ids: Dict[str, dict]) -> List[str]:
    """Rule 9.4 evidence for a labeled A1 pair, from the saved details and the id reads. Pure."""
    def item(q):
        d, i = details.get(q) or {}, ids.get(q) or {}
        return {"qid": q, "parents": d.get("parents") or [], "website": (d.get("sites") or [None])[0],
                "isni": i.get("isni") or [], "ringgold": i.get("ringgold") or []}
    ev = mr.same_item_evidence(item(a), item(b))
    pa, pb = set(item(a)["parents"]), set(item(b)["parents"])
    if not ev and pa & pb:
        ev = [f"same parent {sorted(pa & pb)[0]} only (no shared website, location, or id: not enough, rule 9.4)"]
    return ev


def check_a1(labels: List[dict], details: Dict[str, dict], candidates: Dict[str, List[str]],
             meta: Dict[str, dict], ids: Dict[str, dict] = None) -> List[dict]:
    """A1 sample: labeled second QIDs (a), unit = university (b), candidates with no label and
    no P31 (c), P31 against the name of the labeled item (d)."""
    src = f"a1 {A1_RUN}"
    rows = []
    for r in labels:
        uq, ul, name = r["university_qid"], r["university"], r["unit_name"]
        if r.get("second_qid") and r.get("my_qid", "").startswith("Q"):
            pair = [r["my_qid"], r["second_qid"]]
            canon, why = mr.canonical_qid([dict(qid=q, **(meta.get(q) or {})) for q in pair]) if meta else ("", "")
            rows.append(flag("a", src, uq, ul, pair[0], pair[1], r["item_id"], name,
                             reason="the A1 label lists two items for this unit (rule 9.4: flag, never merge)",
                             evidence="; ".join(a1_pair_evidence(pair[0], pair[1], details, ids or {})
                                                + [f"A1 label by a person; notes: {r.get('notes') or ''}"]),
                             canonical=canon, canonical_reason=why))
        if mr.norm(name) == mr.norm(ul) or r.get("my_qid") == uq:
            rows.append(flag("b", src, uq, ul, r.get("my_qid") or "", node_id=r["item_id"], name=name,
                             reason="the unit is the university itself (rule 9.2)", evidence=r.get("notes") or ""))
        lab = details.get(r.get("my_qid") or "")
        if lab:
            why = mr.p31_conflict(name, lab["p31_labels"])
            if why:
                rows.append(flag("d", src, uq, ul, r["my_qid"], node_id=r["item_id"], name=name, reason=why,
                                 evidence="P31: " + ", ".join(lab["p31_labels"])))
        for q in sorted(candidates.get(r["item_id"], [])):
            d = details.get(q)
            if d is not None and not d["label"] and not d["p31"]:
                rows.append(flag("c", src, uq, ul, q, node_id=r["item_id"], name=name,
                                 reason="search candidate with no label and no P31 (likely a scholarly article)",
                                 evidence="details query of the A1 run"))
    return rows


def a1_details(search_dir: Path) -> Dict[str, dict]:
    """{qid: {label, p31, p31_labels}} from the saved details queries of the A1 run."""
    out = {}
    for f in glob.glob(str(search_dir / "*.json")):
        d = json.loads(Path(f).read_text())
        if "p31s" not in d["query"]:
            continue
        asked = re.findall(r"wd:(Q\d+)", d["query"].split("VALUES ?item {", 1)[1].split("}", 1)[0])
        got = {}
        for b in d["bindings"]:
            q = b["item"]["value"].rsplit("/", 1)[-1]
            v = lambda k: (b.get(k) or {}).get("value", "")
            got[q] = {"label": v("label"), "p31": [x for x in v("p31s").split("|") if x],
                      "p31_labels": [x for x in v("p31Labels").split("|") if x],
                      "parents": [x for x in v("parents").split("|") if x],
                      "sites": [site(x) for x in v("sites").split("|") if x]}
        for q in asked:
            if q not in out or got.get(q):
                out[q] = got.get(q, {"label": "", "p31": [], "p31_labels": [], "parents": [], "sites": []})
    return out


def wikidata_ids(qids: List[str], what: str, batch: int = 300, tag: str = "") -> Dict[str, dict]:
    """Read-only SPARQL. what='ids': ISNI and Ringgold; what='meta': sitelinks and statements.
    Every response is saved under results/week7/wikidata_reads/."""
    from wikidata_discover import sparql_helpers
    folder = OUT / "wikidata_reads"
    folder.mkdir(parents=True, exist_ok=True)
    out: Dict[str, dict] = {}
    for i in range(0, len(qids), batch):
        vals = " ".join(f"wd:{q}" for q in qids[i:i + batch])
        if what == "ids":
            query = (f"SELECT ?item ?isni ?ring WHERE {{ VALUES ?item {{ {vals} }} "
                     "{ ?item wdt:P213 ?isni } UNION { ?item wdt:P3500 ?ring } }")
        else:
            query = (f"SELECT ?item ?sl ?st WHERE {{ VALUES ?item {{ {vals} }} "
                     "?item wikibase:sitelinks ?sl ; wikibase:statements ?st . }")
        bindings = sparql_helpers.execute_sparql_bindings(query)
        (folder / f"{tag or what}_{i // batch:04d}.json").write_text(json.dumps({"query": query, "bindings": bindings}))
        for b in bindings:
            q = b["item"]["value"].rsplit("/", 1)[-1]
            d = out.setdefault(q, {"isni": [], "ringgold": []} if what == "ids" else {})
            if what == "ids":
                for k, key in (("isni", "isni"), ("ring", "ringgold")):
                    if k in b and b[k]["value"] not in d[key]:
                        d[key].append(b[k]["value"])
            else:
                d["sitelinks"], d["statements"] = int(b["sl"]["value"]), int(b["st"]["value"])
        time.sleep(0.3)
    return out


# Flags d and e are candidates for review, not errors: Wikidata is often loose with P31,
# and a department on the university may be a modeling choice (question 10.6).
STATUS = {"p31_contradicts_name": "candidates for review", "attached_to_university": "candidates for review"}
SPOT_SEED = 20261130


def spot_check(rows: List[dict], n: int = 10, seed: int = SPOT_SEED) -> List[dict]:
    """n random rows each of flags d and e, for a hand check. Same seed, same rows. Pure."""
    import random
    out = []
    for code in ("d", "e"):
        pool = [r for r in rows if r["flag"] == FLAGS[code]]
        rng = random.Random(f"{seed}-{code}")
        for r in rng.sample(pool, min(n, len(pool))):
            out.append({"seed": seed, **r, "hand_check (correct / wrong / unclear)": "", "hand_notes": ""})
    return out


def has_verdicts(path: Path) -> bool:
    """True when a spot check file exists and a person filled in a hand_check or hand_notes
    cell. A rerun must not replace it with blank columns (review of pull request 31)."""
    if not path.exists():
        return False
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if any((v or "").strip() for k, v in row.items() if k and k.startswith(("hand_check", "hand_notes"))):
                return True
    return False


def counts(rows: List[dict]) -> List[dict]:
    c = Counter(r["flag"] for r in rows)
    by_src = Counter((r["flag"], r["source"].split()[0]) for r in rows)
    return [{"flag": f, "status": STATUS.get(f, "flag"), "total": c.get(f, 0),
             **{s: by_src.get((f, s), 0) for s in ("nyu-week6", "snapshot-us-tier1", "a1")}}
            for f in FLAGS.values()]


def write_csv(path: Path, rows: List[dict], columns: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> None:
    import pandas as pd
    ap = argparse.ArgumentParser(description="Read-only structure check (extra work beyond week 7)")
    ap.add_argument("--no-wikidata", action="store_true", help="skip the ISNI, Ringgold, and sitelink reads")
    ap.add_argument("--reuse-reads", action="store_true",
                    help="use the ISNI and Ringgold reads saved in results/week7/wikidata_reads/ids_and_meta.json")
    ap.add_argument("--a1-labels", default=None, help="local a1_labels_anya_reviewed.csv")
    ap.add_argument("--a1-searches", default=None, help="local folder with the A1 run's saved searches")
    ap.add_argument("--a1-decisions", default=None, help="local a1_decisions.jsonl")
    ap.add_argument("--nyu-snapshot", default=None, help="local snapshot.json of the NYU week 6 run")
    a = ap.parse_args(argv)
    snaps = [json.loads(Path(f).read_text()) for f in sorted(glob.glob(str(SNAP_DIR / "*.json")))]
    all_qids = sorted({q for s in snaps for q in s["units"]})
    saved = OUT / "wikidata_reads" / "ids_and_meta.json"
    if a.reuse_reads:
        ids = json.loads(saved.read_text())["ids"]
    else:
        ids = {} if a.no_wikidata else wikidata_ids(all_qids, "ids")
    rows: List[dict] = []
    for s in snaps:
        rows += check_snapshot(s, ids, {})
    labels = pd.read_csv(a.a1_labels, dtype=str).fillna("").to_dict("records")
    details = a1_details(Path(a.a1_searches))
    cands = {}
    for line in Path(a.a1_decisions).read_text().splitlines():
        d = json.loads(line)
        if "searches" in d:
            cands.setdefault(d["item_id"], set()).update(q for v in d["searches"].values() for q in v)
    if not a.no_wikidata:
        pairs = sorted({q for r in labels if r.get("second_qid") for q in (r["my_qid"], r["second_qid"])})
        ids.update(wikidata_ids(pairs, "ids", tag="ids_a1_pairs"))
    rows += check_a1(labels, details, cands, {}, ids)
    doc = json.loads(NYU_FILE.read_text())
    nyu_snap = json.loads(Path(a.nyu_snapshot).read_text())["units"]
    rows += check_nyu(doc, nyu_snap)
    # Canonical QIDs for flag a: one read of sitelinks and statements for the flagged items only.
    pair_qids = sorted({q for r in rows if r["flag"] == FLAGS["a"] for q in (r["qid"], r["other_qid"]) if q})
    if a.reuse_reads:
        meta = json.loads(saved.read_text())["meta"]
        missing = [q for q in pair_qids if q not in meta]
        if missing:
            meta.update(wikidata_ids(missing, "meta", tag="meta_extra"))
    else:
        meta = {} if a.no_wikidata else wikidata_ids(pair_qids, "meta")
    for r in rows:
        if r["flag"] == FLAGS["a"] and r["qid"] and r["other_qid"]:
            r["suggested_canonical_qid"], r["canonical_reason"] = mr.canonical_qid(
                [dict(qid=q, **(meta.get(q) or {})) for q in (r["qid"], r["other_qid"])])
    write_csv(OUT / "structure_flags.csv", rows, COLUMNS)
    cs = counts(rows)
    write_csv(OUT / "structure_flag_counts.csv", cs, list(cs[0]))
    spots = spot_check(rows)
    if has_verdicts(OUT / "spot_check_d_e.csv"):
        print("spot_check_d_e.csv already has hand_check verdicts; left unchanged")
    else:
        write_csv(OUT / "spot_check_d_e.csv", spots, list(spots[0]))
    # Save the reads only when this run made them. With --no-wikidata, ids and meta are empty,
    # and with --reuse-reads they came from the file: writing either would replace the saved
    # reads that a later --reuse-reads needs (review of pull request 31).
    if not (a.no_wikidata or a.reuse_reads):
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({"ids": ids, "meta": meta}))
    for c in cs:
        print(c)


if __name__ == "__main__":
    main()
