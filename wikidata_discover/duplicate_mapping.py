"""Duplicate Wikidata items: suggested merges for a person, and a QID mapping per node.

Extra work beyond week 7 (see AGENTS.md). Reads results/week7/structure_flags.csv (flag
duplicate_items) and NYU's week 6 hierarchy file. Writes:
  results/week7/suggested_merges.csv  merge_from, merge_to, evidence: only pairs with evidence
      (rule 9.4: a shared ISNI, Ringgold, or ROR id, or the same parent and the same website or
      location). A pair with a name match alone is never suggested; it stays a flag.
  results/week7/node_qid_map.csv      original_qid -> canonical_qid -> node_id, for every NYU
      node with a QID (or a QID removed by the week 6 one-QID rule) and every A1 item.

Never merges anything and never writes to Wikidata. A person decides, after Panos sets the rule.
Known limitation: a later run does not yet resolve Wikidata redirects (a merged item).

  python -m wikidata_discover.duplicate_mapping
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, List, Tuple

from wikidata_discover.structure_check import FLAGS, NYU_FILE, OUT, write_csv

MERGE_COLUMNS = ["merge_from", "merge_to", "merge_from_name", "merge_to_name", "university_qid",
                 "university_label", "source", "evidence", "canonical_reason"]
MAP_COLUMNS = ["source", "node_id", "name", "original_qid", "canonical_qid", "wikidata_duplicates"]


def qualifying_evidence(evidence: str) -> List[str]:
    """The parts of a flag's evidence that rule 9.4 accepts: a shared ISNI, Ringgold, or ROR id,
    or the same parent together with the same website or location. Pure."""
    parts = [p.strip() for p in (evidence or "").split(";") if p.strip()]
    ids = [p for p in parts if p.startswith(("shared ISNI", "shared Ringgold", "shared ROR"))]
    parent = [p for p in parts if "same parent" in p]
    site = [p for p in parts if p.startswith("shared website") or "same location" in p or "same website" in p]
    out = list(ids)
    if parent and site:
        out += parent + site
    return out


def initials(university: str) -> str:
    """'University of California, Los Angeles' -> 'ucla'. Pure."""
    from wikidata_discover.modeling_rules import norm
    return "".join(w[0] for w in norm(university).split() if w not in ("of", "the", "and", "at"))


def same_kind_of_unit(a: str, b: str, university: str, threshold: int = 85) -> bool:
    """A guard on top of the evidence, never evidence itself: the two names give the same type
    and match closely once the university's name and initials are removed. It stops an id
    shared by a department and a lab, or by a campus and its university. Pure."""
    from rapidfuzz import fuzz
    from wikidata_discover.modeling_rules import norm, strip_university, type_from_name
    def core(n):
        words = strip_university(n, university).split()
        return " ".join(w for w in words if w != initials(university) and w not in norm(university).split())
    if type_from_name(a) != type_from_name(b) or norm(a) == norm(university) or norm(b) == norm(university):
        return False
    return fuzz.ratio(core(a), core(b)) >= threshold


def suggested_merges(flags: List[dict]) -> List[dict]:
    """One row per flagged pair with qualifying evidence: merge the other QID into the
    suggested canonical QID. Pure."""
    rows, seen = [], set()
    for f in flags:
        if f["flag"] != FLAGS["a"] or not f["qid"] or not f["other_qid"]:
            continue
        ev = qualifying_evidence(f["evidence"])
        canon = f.get("suggested_canonical_qid") or ""
        if not ev or canon not in (f["qid"], f["other_qid"]):
            continue
        if not same_kind_of_unit(f["name"], f.get("other_name") or "", f["university_label"]):
            continue
        other = f["other_qid"] if canon == f["qid"] else f["qid"]
        names = {f["qid"]: f["name"], f["other_qid"]: f.get("other_name") or ""}
        if (other, canon) in seen:
            continue
        seen.add((other, canon))
        rows.append({"merge_from": other, "merge_to": canon, "merge_from_name": names[other],
                     "merge_to_name": names[canon], "university_qid": f["university_qid"],
                     "university_label": f["university_label"], "source": f["source"],
                     "evidence": "; ".join(ev), "canonical_reason": f.get("canonical_reason") or ""})
    return rows


def canonical_map(merges: List[dict]) -> Dict[str, str]:
    """{qid: canonical qid}, following chains (A -> B -> C gives A -> C). Pure."""
    m = {r["merge_from"]: r["merge_to"] for r in merges}
    out = {}
    for q in m:
        seen, c = {q}, m[q]
        while c in m and c not in seen:
            seen.add(c)
            c = m[c]
        out[q] = c
    return out


def node_map(nodes: List[dict], canon: Dict[str, str], source: str) -> List[dict]:
    """original_qid -> canonical_qid -> node_id for each node with a QID. Both QIDs of a pair
    lead to one node; the other QID stays in wikidata_duplicates. Pure."""
    from wikidata_discover.scripts.week7_oddities import removed_qid
    rows = []
    for n in nodes:
        q = removed_qid(n)
        if not q:
            continue
        dups = [d.get("qid") if isinstance(d, dict) else d for d in n.get("wikidata_duplicates") or []]
        dups += [o for o, c in canon.items() if c == canon.get(q, q) and o != q and o not in dups]
        rows.append({"source": source, "node_id": n["node_id"], "name": n["name"], "original_qid": q,
                     "canonical_qid": canon.get(q, q), "wikidata_duplicates": " ".join(d for d in dups if d)})
    return rows


def main(argv=None) -> None:
    flags = list(csv.DictReader((OUT / "structure_flags.csv").open()))
    merges = suggested_merges(flags)
    canon = canonical_map(merges)
    doc = json.loads(NYU_FILE.read_text())
    rows = node_map(doc["nodes"], canon, f"nyu-week6 {doc['run_id']}")
    for f in flags:  # A1 items with two labeled items: the pair maps to the A1 item
        if f["flag"] == FLAGS["a"] and f["source"].startswith("a1"):
            for q in (f["qid"], f["other_qid"]):
                rows.append({"source": f["source"], "node_id": f["node_id"], "name": f["name"], "original_qid": q,
                             "canonical_qid": f["suggested_canonical_qid"] or canon.get(q, q),
                             "wikidata_duplicates": f["other_qid"] if q == f["qid"] else f["qid"]})
    write_csv(OUT / "suggested_merges.csv", merges, MERGE_COLUMNS)
    write_csv(OUT / "node_qid_map.csv", rows, MAP_COLUMNS)
    print(f"{len(merges)} suggested merges (of {sum(f['flag'] == FLAGS['a'] for f in flags)} duplicate flags); "
          f"{len(rows)} mapping rows")


if __name__ == "__main__":
    main()
