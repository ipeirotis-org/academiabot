"""Annotation pilot 3, revision r4 (Anya, 2026-12-18): the 100 real rows of r2, unchanged, plus 18
planted rows, 118 in all.

The planted rows check the annotators, never the pipeline: they are marked only in
internal/answers_internal.csv (`planted` yes, `planted_kind`, `graded_question`, `expected_answer`,
`expected_qid`) and never count as pipeline errors. Each looks like any other row. Three kinds,
6 rows each (Anya's plan with Panos, 2026-12-18):

- q1_sibling_parent: a real unit of the 12 files whose saved page names the unit and its own school.
  "Part of" shows a sibling school of the same university. Expected question 1: no.
- q2_other_university_item: a real unit of the 12 files. Question 2 shows a Wikidata academic
  department item (P31 Q2467461), for a unit typed department, with the same plain label ("Department of Chemistry") at another
  university: the label names no university, only the description and the parent do, so the row
  tests real attention. Each item is shown once. Expected question 2: no. (Until 2026-12-18 these
  were items from the 12 files, whose labels name the other university: 479 of 486 do.)
- q3_verified_no_item (3 rows): Caltech divisions, checked by hand on 2026-12-08 and searched again
  (read only) when the rows are built; the saved searches are in internal/plant_checks.json.
  Expected question 3: not found.
- q3_known_item_shown_new (3 rows): units from Anya's reviewed A1 labels that have a Wikidata item,
  shown as if the pipeline found none, typed College, School, or Graduate School, one per university, units of the 12 universities first; the
  page must load now and name the unit, and the item must still have a label. Expected question 3:
  found, with that QID.

Only the graded question of a planted row has an expected answer; its other questions are not scored.
The planted units are never one of the 100 real units.

Draw: one random.Random(seed), kinds in this order: Caltech divisions, q1, q2, A1. The candidates of
each kind are sorted, shuffled, and taken in turn from universities in QID order (at most 2 rows of
one kind and 3 planted rows in all from one university), skipping a candidate that fails its check. Then all 118 rows are shuffled and numbered R001 to R118;
`r2_item_id` keeps each real row's r2 number. The real rows keep every cell of r2.

Inputs: the r2 folder (annotation_sheet.csv and internal/answers_internal.csv), the 12 hierarchy
files, the review proposals list, and the A1 labels. Reads: saved pages (BigQuery evidence and the
bucket), A1 pages (fetched now, read only), labels and searches (SPARQL, read only). No AI call. No
Wikidata write. --upload copies to gs://academiabot/annotation_pilot/v3/r4/ (never overwrites);
do not use it until Panos answers.

  python -m wikidata_discover.annotation_pilot_r4 --r2 DIR --a1-labels CSV --seed 20261218 FILE...
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from wikidata_discover import annotation_pilot_v3 as V

OUT = V.RESULTS / "annotation_pilot_v3_r4"
BUCKET_DIR = "annotation_pilot/v3/r4"
PER_KIND = 6
PER_UNIVERSITY = 2                 # of one kind
MAX_PER_UNIVERSITY = 3             # of all planted rows
KINDS = ("q1_sibling_parent", "q2_other_university_item", "q3_verified_no_item", "q3_known_item_shown_new")
WANT = {"q1_sibling_parent": 6, "q2_other_university_item": 6, "q3_verified_no_item": 3, "q3_known_item_shown_new": 3}
EXTRA_COLUMNS = ["r2_item_id", "planted", "graded_question", "expected_answer", "expected_qid", "plant_source"]
INTERNAL_COLUMNS = V.INTERNAL_COLUMNS + EXTRA_COLUMNS
CALTECH = "Q161562"
NOT_ACADEMIC = re.compile(r"bookstore|\bstore\b|\bshop\b|\boffice\b|librar|museum|clinic|hospital|"
                          r"athletic|admission|bursar|registrar|housing|dining|alumni", re.I)
A1_TYPES = {"college", "school", "graduate school"}   # campuses, divisions, affiliates are held or out


# ── names (pure) ─────────────────────────────────────────────────────────

def core(name: str) -> str:
    """A unit name without "Department of" and the like, lowercase, letters only. Pure."""
    s = (name or "").lower().replace("&", "and")
    s = re.sub(r"^(the )?(department|dept\.?|school|division|program|college|faculty) (of|in|for) ", "", s)
    s = re.sub(r"[^a-z ]", " ", s)
    return " ".join(s.split())


def _words(s: str) -> set:
    return {w for w in core(s).split() if len(w) > 3 and w not in {"school", "college", "university", "graduate", "studies"}}


def mentions(text: str, name: str) -> bool:
    return V.excerpt(text or "", name) is not None or V.excerpt(text or "", core(name)) is not None


# ── candidates (pure) ────────────────────────────────────────────────────

def q1_candidates(docs: List[dict], free: List[dict]) -> List[dict]:
    """Confident departments under a level-1 school, with the sibling schools that could be
    shown instead. Pure."""
    out = []
    by_uni = {d["university_qid"]: d for d in docs}
    for r in free:
        d = by_uni[r["university_qid"]]
        nodes = {n["node_id"]: n for n in d["nodes"]}
        n = nodes[r["node_id"]]
        if r["stratum"] != "confident" or n.get("unit_type") != "department" or len(n.get("parent_ids") or []) != 1:
            continue
        p = nodes.get(n["parent_ids"][0])
        if not p or p.get("unit_type") != "school" or p.get("level") != 1:
            continue
        unit_core = core(n["name"])
        sibs = []
        for s in d["nodes"]:
            if s.get("level") != 1 or s.get("unit_type") != "school" or s["node_id"] == p["node_id"]:
                continue
            if NOT_ACADEMIC.search(s["name"]):
                continue            # a shop or office typed as a school (Howard's law bookstore)
            if _words(s["name"]) & _words(p["name"]):
                continue            # "School of Engineering" against "Engineering School": too close
            if any(core(c["name"]) == unit_core for c in d["nodes"] if s["node_id"] in (c.get("parent_ids") or [])):
                continue            # the sibling has a unit with the same name: the answer could be yes
            sibs.append(s["name"])
        if len(sibs) >= 1:
            out.append({**r, "kind": "q1_sibling_parent", "true_parent": p["name"], "siblings": sorted(sibs)})
    return out


UNIVERSITY_WORDS = re.compile(r"universit|college|institute|school|\bMIT\b|\bUT\b|\bUC\b|\bCUNY\b|\bNYU\b|Caltech|"
                              r"Stanford|Berkeley|Columbia|Chicago|Howard|Michigan|Texas|Austin|Missouri", re.I)


def names_a_university(label: str) -> bool:
    """True when an item label names a university or a school (so it gives the answer away). Pure."""
    return bool(UNIVERSITY_WORDS.search(label or ""))


def plain_label(core_name: str) -> str:
    """The label a plain department item has: "Department of Curriculum and Instruction". Pure."""
    small = {"and", "of", "the", "in", "for", "on"}
    return "Department of " + " ".join(w if w in small else w.capitalize() for w in core_name.split())


def q2_candidates(docs: List[dict], free: List[dict], items: List[dict]) -> List[dict]:
    """Confident units with a Wikidata department item of the same name whose label names no
    university, while its description and parent name another one. items: rows of
    same_name_items (item, label, desc, parent, parentLabel). Pure."""
    labels = {d["university_qid"]: (d.get("university_label") or "").lower() for d in docs}
    types = {(d["university_qid"], n["node_id"]): n.get("unit_type") for d in docs for n in d["nodes"]}
    by_core: Dict[str, List[dict]] = defaultdict(list)
    for it in items:
        if it.get("desc") and it.get("parentLabel") and not names_a_university(it["label"]):
            by_core[core(it["label"])].append(it)
    out = []
    for r in free:
        if r["stratum"] != "confident" or types.get((r["university_qid"], r["node_id"])) != "department":
            continue
        own = labels.get(r["university_qid"], "")
        other = sorted((it for it in by_core.get(core(r["unit_name"]), [])
                        if own not in it["parentLabel"].lower() and own not in it["desc"].lower()),
                       key=lambda it: (it["item"], it["parentLabel"]))
        if other:
            it = other[0]
            out.append({**r, "kind": "q2_other_university_item", "shown_qid": it["item"].rsplit("/", 1)[-1],
                        "plant_source": f"same-named department item of {it['parentLabel']}; the label names no "
                                        f"university, the description does ({it['desc'][:80]})"})
    return out


def q3_caltech(docs: List[dict], free: List[dict]) -> List[dict]:
    """Caltech's divisions: new schools that no search found. Pure."""
    keep = {r["node_id"]: r for r in free if r["university_qid"] == CALTECH}
    d = next((d for d in docs if d["university_qid"] == CALTECH), None)
    if d is None:
        return []
    return [{**keep[n["node_id"]], "kind": "q3_verified_no_item"} for n in d["nodes"]
            if n["node_id"] in keep and n.get("level") == 1 and n.get("unit_type") == "school"
            and n.get("alignment") == "new" and n["name"].lower().startswith("division")]


def q3_a1(a1_rows: List[dict], twelve: set) -> List[dict]:
    """A1 units that Anya's reviewed labels give an item, with no note against them. Units of the
    12 universities come first, so a planted row does not stand out by its university. Pure."""
    out = []
    for x in a1_rows:
        q = (x.get("my_qid") or "").strip()
        if not re.fullmatch(r"Q\d+", q) or (x.get("notes") or "").strip() or (x.get("second_qid") or "").strip():
            continue
        if (x.get("unit_type") or "").strip().lower() not in A1_TYPES:
            continue
        url = (x.get("website_or_source_url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        out.append({"kind": "q3_known_item_shown_new", "university_qid": x["university_qid"],
                    "university_label": x["university"], "node_id": x["item_id"], "unit_name": x["unit_name"],
                    "proposed_parent": x["university"], "source_url": url, "evidence_id": "", "expected_qid": q,
                    "in_twelve": x["university_qid"] in twelve, "stratum": "", "run_id": "", "node_version": "",
                    "alignment": "", "flags": "", "name_on_page": "", "page_outcome": "", "pipeline_qid": "",
                    "uncertain_reasons": ""})
    return sorted(out, key=lambda r: (not r["in_twelve"], r["node_id"]))


# ── the draw (pure) ──────────────────────────────────────────────────────

def take(cands: List[dict], n: int, rng: random.Random, ok: Callable[[dict], Optional[dict]],
         taken: set, per_uni: int = PER_UNIVERSITY, totals: Optional[Counter] = None,
         max_total: int = MAX_PER_UNIVERSITY) -> List[dict]:
    """n candidates, in turn from universities in QID order, at most per_uni from one, each passing
    ok() (which may return a changed candidate, or None to skip). Pure apart from ok()."""
    pool = sorted(cands, key=lambda r: (r["university_qid"], r["node_id"]))
    rng.shuffle(pool)
    by_uni: Dict[str, List[dict]] = defaultdict(list)
    for r in pool:
        by_uni[r["university_qid"]].append(r)
    got: List[dict] = []
    count: Counter = Counter()
    totals = Counter() if totals is None else totals
    while len(got) < n and any(by_uni.values()):
        for u in sorted(by_uni):
            if len(got) >= n:
                break
            while by_uni[u] and count[u] < per_uni and totals[u] < max_total:
                r = by_uni[u].pop(0)
                key = (r["university_qid"], r["node_id"])
                if key in taken:
                    continue
                r2 = ok(r)
                if r2 is not None:
                    got.append(r2)
                    taken.add(key)
                    count[u] += 1
                    totals[u] += 1
                    break
            if count[u] >= per_uni or totals[u] >= max_total:
                by_uni[u] = []
    return got


def planted_row(r: dict) -> dict:
    """A planted candidate as a sample row (the keys V.sheets reads), with its key. Pure."""
    kind = r["kind"]
    row = {**r, "planted": "yes", "planted_kind": kind, "r2_item_id": "", "draw_weight": "",
           "counts_as_pipeline_error": "never (planted row)", "plant_source": r.get("plant_source", "")}
    if kind == "q1_sibling_parent":
        row.update(proposed_parent=r["shown_parent"], shown_qid=r.get("pipeline_qid") or "",
                   shown_item_origin="pipeline" if r.get("pipeline_qid") else "none",
                   questions="1 and 2" if r.get("pipeline_qid") else "1 and 3", graded_question="1",
                   expected_answer="no", expected_qid="", expected_question_2="",
                   plant_source=f"true parent {r['true_parent']}; shown sibling {r['shown_parent']}")
    elif kind == "q2_other_university_item":
        row.update(shown_item_origin="planted", questions="1 and 2", graded_question="2", expected_answer="no",
                   expected_qid="", expected_question_2="no (planted)")
    elif kind == "q3_verified_no_item":
        row.update(shown_qid="", shown_item_origin="none", questions="1 and 3", graded_question="3",
                   expected_answer="not found", expected_qid="", expected_question_2="",
                   plant_source="Caltech division: no item by hand (2026-12-08) and by the saved searches")
    else:
        row.update(shown_qid="", shown_item_origin="none", questions="1 and 3", graded_question="3",
                   expected_answer="found", expected_question_2="",
                   plant_source="A1 reviewed label (a1_labels_anya_reviewed.csv), shown as if new")
    row["pipeline_answer"] = "planted"
    return row


def assemble(real_sheet: List[dict], real_internal: List[dict], planted_sheet: List[dict],
             planted_internal: List[dict], seed: int) -> Tuple[List[dict], List[dict]]:
    """All rows shuffled and numbered R001..; the real rows keep every other cell. Pure."""
    rng = random.Random(seed)
    key = {r["item_id"]: r for r in real_internal}
    both = [(s, {**key[s["Row"]], "r2_item_id": s["Row"], "planted": "no", "graded_question": "",
                 "expected_answer": "", "expected_qid": "", "plant_source": ""}) for s in real_sheet]
    both += list(zip(planted_sheet, planted_internal))
    rng.shuffle(both)
    sheet, internal = [], []
    for i, (s, k) in enumerate(both, 1):
        rid = f"R{i:03d}"
        sheet.append({**s, "Row": rid})
        internal.append({**k, "item_id": rid})
    return sheet, internal


def check(sheet: List[dict], internal: List[dict], real_sheet: List[dict]) -> List[str]:
    """Problems, or []. Pure."""
    p = []
    if len(sheet) != len(real_sheet) + sum(WANT.values()):
        p.append(f"{len(sheet)} rows, expected {len(real_sheet) + sum(WANT.values())}")
    c = Counter(k["planted_kind"] for k in internal if k.get("planted") == "yes")
    for kind, n in WANT.items():
        if c[kind] != n:
            p.append(f"{c[kind]} {kind} rows, expected {n}")
    real = {s["Row"]: s for s in real_sheet}
    for s, k in zip(sheet, internal):
        if k.get("planted") == "no":
            r = real.get(k["r2_item_id"])
            if r is None or {c: v for c, v in r.items() if c != "Row"} != {c: v for c, v in s.items() if c != "Row"}:
                p.append(f"{s['Row']}: real row {k['r2_item_id']} changed")
    units = [(k["university_qid"], k["node_id"]) for k in internal]
    if len(set(units)) != len(units):
        p.append("a unit is in the sheet twice")
    if Counter(k["planted"] for k in internal)["no"] != len(real_sheet):
        p.append("the real rows are not all there")
    return p


# ── I/O ─────────────────────────────────────────────────────────────────

def fetch_pages(urls: List[str], folder: Path) -> Dict[str, dict]:
    """A1 pages, fetched now (read only); the text is saved in the internal folder."""
    from wikidata_discover import fetcher
    out = {}
    folder.mkdir(parents=True, exist_ok=True)
    for url in urls:
        res = fetcher.fetch(url)
        text, check_ = fetcher.read_result(res)
        out[url] = {"text": text or "", "outcome": res.outcome, "name_check": check_ or ""}
    (folder / "a1_pages.json").write_text(json.dumps(out, ensure_ascii=False))
    return out


def same_name_items(cores: List[str], folder: Path) -> List[dict]:
    """Read only: academic department items (P31 Q2467461) labelled "Department of <name>" for
    each core name, with description and parent (P749 or P361). Saved in folder/items.json."""
    from wikidata_discover import sparql_helpers
    rows = []
    for i in range(0, len(cores), 40):
        vals = " ".join(json.dumps(plain_label(c)) + "@en" for c in cores[i:i + 40])
        q = ("SELECT ?item ?label ?desc ?parent ?parentLabel WHERE { VALUES ?label { " + vals + " } "
             "?item rdfs:label ?label; wdt:P31 wd:Q2467461. "
             "OPTIONAL { ?item schema:description ?desc FILTER(LANG(?desc) = \"en\") } "
             "OPTIONAL { ?item wdt:P749|wdt:P361 ?parent. ?parent rdfs:label ?parentLabel "
             "FILTER(LANG(?parentLabel) = \"en\") } }")
        for b in sparql_helpers.execute_sparql_bindings(q):
            rows.append({k: b.get(k, {}).get("value", "") for k in ("item", "label", "desc", "parent", "parentLabel")})
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "items.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    return rows


def caltech_searches(names: List[str], folder: Path) -> Dict[str, List[dict]]:
    """Read-only full-text and prefix searches for each division, as alignment runs them."""
    from wikidata_discover import alignment, sparql_helpers
    out = {}
    for name in names:
        hits = []
        for q in (alignment.fulltext_query(f"Caltech {name}"), alignment.fulltext_query(f"California Institute of Technology {name}"),
                  alignment.prefix_query(name)):
            for b in sparql_helpers.execute_sparql_bindings(q):
                hits.append({"query": q, "item": b.get("item", {}).get("value", "")})
        qids = sorted({h["item"].rsplit("/", 1)[-1] for h in hits if h["item"]})
        labels = V.wikidata_labels(qids, folder / name.replace("/", "_")) if qids else {}
        out[name] = [{"qid": q, "label": labels.get(q, ("", ""))[0], "description": labels.get(q, ("", ""))[1]} for q in qids]
    return out


def caltech_hit(name: str, hits: List[dict]) -> List[dict]:
    """Search hits that could be the division itself: the label names the division's field and the
    label or description names Caltech. Pure."""
    field = core(name)
    return [h for h in hits if field and field in core(h["label"])
            and re.search(r"caltech|california institute of technology", (h["label"] + " " + h["description"]).lower())]


def build(r2: Path, files: List[str], proposals: Path, a1_csv: Path, seed: int, out: Path,
          load=None, pages_fn=None, labels_fn=None, fetch_fn=None, search_fn=None, items_fn=None) -> dict:
    from wikidata_discover.review_proposals import load_json, read_csv
    load = load or load_json
    pages_fn, labels_fn = pages_fn or V.saved_pages, labels_fn or V.wikidata_labels
    fetch_fn, search_fn = fetch_fn or fetch_pages, search_fn or caltech_searches
    items_fn = items_fn or same_name_items
    real_sheet = read_csv(r2 / "annotation_sheet.csv")
    real_internal = read_csv(r2 / "internal" / "answers_internal.csv")
    docs = [load(f) for f in files]
    props = read_csv(proposals)
    used = {(k["university_qid"], k["node_id"]) for k in real_internal}
    free = [r for d in docs for r in V.pool(d, props) if (r["university_qid"], r["node_id"]) not in used]
    if not a1_csv.is_file():
        raise SystemExit(f"{a1_csv} is not a file (the A1 labels). Nothing was built.")
    rng = random.Random(seed)
    taken = set(used)
    totals: Counter = Counter()
    checks: Dict[str, object] = {}

    # q3 first: the Caltech divisions that the searches still do not find (3 of Caltech's rows).
    c3 = q3_caltech(docs, free)
    searches = search_fn([r["unit_name"] for r in c3], out / "internal" / "caltech_searches")
    checks["caltech_searches"] = searches
    q3v = take(c3, WANT["q3_verified_no_item"], rng, lambda r: None if caltech_hit(r["unit_name"], searches.get(r["unit_name"], [])) else r,
               taken, per_uni=WANT["q3_verified_no_item"], totals=totals)

    # q1: the saved page names the unit and its own school, and not the sibling shown.
    c1 = q1_candidates(docs, free)
    texts = pages_fn([r["evidence_id"] for r in c1])
    def ok1(r):
        t = (texts.get(r["evidence_id"]) or {}).get("text") or ""
        if (texts.get(r["evidence_id"]) or {}).get("outcome") not in (None, "", "ok"):
            return None
        if not (mentions(t, r["unit_name"]) and mentions(t, r["true_parent"])):
            return None
        sibs = [s for s in r["siblings"] if not mentions(t, s)]
        return {**r, "shown_parent": rng.choice(sibs)} if sibs else None
    q1 = take(c1, WANT["q1_sibling_parent"], rng, ok1, taken, totals=totals)

    # q2: a saved page that names the unit (so question 1 reads like any row).
    cores = sorted({core(r["unit_name"]) for r in free if r["stratum"] == "confident" and 2 < len(core(r["unit_name"])) < 60})
    items = items_fn(cores, out / "internal" / "q2_items")
    c2 = q2_candidates(docs, free, items)
    texts2 = pages_fn([r["evidence_id"] for r in c2])
    shown_items: set = set()
    def ok2(r):
        page = texts2.get(r["evidence_id"]) or {}
        if r["shown_qid"] in shown_items or page.get("outcome") not in (None, "", "ok") \
                or not mentions(page.get("text") or "", r["unit_name"]):
            return None
        shown_items.add(r["shown_qid"])
        return r
    q2 = take(c2, WANT["q2_other_university_item"], rng, ok2, taken, totals=totals)

    texts.update(pages_fn([r["evidence_id"] for r in q3v]))

    # q3: A1 units with an item; the page must load and name the unit; the item must still exist.
    a1 = q3_a1(read_csv(a1_csv), {d["university_qid"] for d in docs})
    a1_labels = labels_fn([r["expected_qid"] for r in a1], out / "internal" / "a1_labels")
    a1 = [r for r in a1 if a1_labels.get(r["expected_qid"], ("", ""))[0]]
    head = [r for r in a1 if r["in_twelve"]]     # units of the 12 universities first, then the others
    tail = [r for r in a1 if not r["in_twelve"]]
    rng.shuffle(head)
    rng.shuffle(tail)
    a1_pages = fetch_fn([r["source_url"] for r in head + tail][:30], out / "internal")
    def ok4(r):
        pg = a1_pages.get(r["source_url"]) or {}
        return r if pg.get("outcome") == "ok" and mentions(pg.get("text") or "", r["unit_name"]) else None
    q3k, seen_unis = [], set()
    for r in head + tail:              # one per university, units of the 12 universities first
        if len(q3k) >= WANT["q3_known_item_shown_new"]:
            break
        if r["university_qid"] in seen_unis or (r["university_qid"], r["node_id"]) in taken \
                or totals[r["university_qid"]] >= MAX_PER_UNIVERSITY or ok4(r) is None:
            continue
        q3k.append(r)
        seen_unis.add(r["university_qid"])
        totals[r["university_qid"]] += 1
        taken.add((r["university_qid"], r["node_id"]))
    checks["a1_items"] = {r["expected_qid"]: a1_labels.get(r["expected_qid"]) for r in q3k}

    planted = [planted_row(r) for r in q1 + q2 + q3v + q3k]
    all_pages = {**texts, **texts2}
    for r in planted:
        if r["planted_kind"] == "q3_known_item_shown_new":
            r["evidence_id"] = "a1:" + r["source_url"]
            all_pages[r["evidence_id"]] = a1_pages.get(r["source_url"])
    wd = labels_fn([r["shown_qid"] for r in planted if r.get("shown_qid")], out / "internal" / "shown_labels")
    for i, r in enumerate(planted):
        r["item_id"] = f"X{i:03d}"
    p_sheet, p_internal = V.sheets(planted, all_pages, wd)
    p_internal = [{**k, **{c: r.get(c, "") for c in EXTRA_COLUMNS}} for k, r in zip(p_internal, planted)]
    sheet, internal = assemble(real_sheet, real_internal, p_sheet, p_internal, seed)
    problems = check(sheet, internal, real_sheet)

    text = V.TEMPLATE.read_text(encoding="utf-8").replace("You will check 100 rows.", f"You will check {len(sheet)} rows.")
    V.write_csv(out / "annotation_sheet.csv", sheet, V.SHEET_COLUMNS)
    V.write_xlsx(out / "annotation_sheet.xlsx", sheet, text)
    V.write_csv(out / "internal" / "answers_internal.csv", internal, INTERNAL_COLUMNS)
    (out / "INSTRUCTIONS.md").write_text(text, encoding="utf-8")
    (out / "internal" / "plant_checks.json").write_text(json.dumps(checks, ensure_ascii=False, indent=1, default=str))
    meta = {"seed": seed, "revision": "r4", "rows": len(sheet), "real_rows_from": str(r2), "files": files,
            "planted": dict(Counter(k["planted_kind"] for k in internal if k["planted"] == "yes")),
            "planted_per_university": dict(Counter(k["university_qid"] for k in internal if k["planted"] == "yes")),
            "problems": problems, "method": __doc__.split("Draw:")[1].split("Inputs:")[0].strip(),
            "kinds": __doc__.split("Three kinds,")[1].split("Only the graded")[0].strip()}
    (out / "internal" / "pilot_meta.json").write_text(json.dumps(meta, indent=2))
    return meta


UPLOADS = [("annotation_sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
           ("annotation_sheet.csv", "text/csv"), ("INSTRUCTIONS.md", "text/markdown"),
           ("internal/pilot_meta.json", "application/json"), ("internal/answers_internal.csv", "text/csv"),
           ("internal/plant_checks.json", "application/json")]


def upload(out: Path, bucket) -> List[str]:
    there = [n for n, _ in UPLOADS if bucket.blob(f"{BUCKET_DIR}/{n}").exists()]
    if there:
        raise SystemExit(f"gs://{bucket.name}/{BUCKET_DIR}/ already has {', '.join(there)}. Nothing was uploaded.")
    done = []
    for name, ctype in UPLOADS:
        bucket.blob(f"{BUCKET_DIR}/{name}").upload_from_filename(str(out / name), content_type=ctype, if_generation_match=0)
        done.append(f"gs://{bucket.name}/{BUCKET_DIR}/{name}")
    return done


def main(argv=None) -> None:
    from wikidata_discover import config
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", help="the 12 hierarchy files (gs:// or local)")
    ap.add_argument("--r2", required=True, help="the r2 folder (annotation_sheet.csv, internal/answers_internal.csv)")
    ap.add_argument("--a1-labels", required=True, help="a1_labels_anya_reviewed.csv")
    ap.add_argument("--proposals", default=str(V.RESULTS / "review_proposals" / "proposals.csv"))
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--upload", action="store_true", help="copy to gs://academiabot/annotation_pilot/v3/r4/ (after Panos answers)")
    a = ap.parse_args(argv)
    if len(a.files) != 12:
        raise SystemExit(f"r4 needs the 12 final files; got {len(a.files)}. Nothing was built.")
    meta = build(Path(a.r2), a.files, Path(a.proposals), Path(a.a1_labels), a.seed, Path(a.out))
    config.console.print(json.dumps({k: meta[k] for k in ("rows", "planted", "planted_per_university", "problems")}, indent=1))
    if meta["problems"]:
        raise SystemExit("the sheet breaks a rule: " + "; ".join(meta["problems"]))
    if a.upload:
        from google.cloud import storage
        for u in upload(Path(a.out), storage.Client(project=config.GCP_PROJECT).bucket("academiabot")):
            config.console.print(f"uploaded {u}")
    config.console.print(f"Wrote {a.out}. Nothing was written to Wikidata.")


if __name__ == "__main__":
    main()
