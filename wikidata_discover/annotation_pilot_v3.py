"""Annotation pilot 3 (Anya, 2026-12-08): 100 units from the week 8 hierarchy files.

Same sheet and the same two questions as pilot v2 (question 1: the excerpt and the source page;
question 2: the Wikidata item), with the v2b instructions (check both the excerpt and the page).
Not yet drawn for real: build and test with --test on Caltech and MIT, and draw the real sample
only after all 12 final files exist.

Strata (50 and 50; Anya's decision of 2026-12-08, also in pilot_meta.json as `definitions`):
- confident: alignment linked, orphan, or new; the saved page names the unit; and no flags
  other than the three that do not count: "register: ... merged into ..." (bookkeeping about node
  ids; added 2026-12-11, after the first draw and before the upload); "wrong P31 ... faculty" on a school or
  college (the week 7 spot check showed that it fits), and a Q4 "propose P749" flag that has a
  saved page as evidence. A Q4 "check" flag still counts.
- uncertain: any other flag, or the saved page does not name the unit (or there is none),
  alignment pending or uncertain, a Q4 "check", or a duplicate or wrong-type proposal
  (results/review/proposals.csv). Each row records its reasons.
- none: every other unit (not drawn).

Question 2 shows the pipeline's own item (the node's QID) or, on some uncertain rows, an item
planted to test question 2: a duplicate's other item, a QID removed under Q1, or a candidate
that alignment did not choose. answers_internal.csv says for every row which it is
(`shown_item_origin` pipeline, planted, or none; `planted_kind`), and planted rows have
`counts_as_pipeline_error` = never: a "no" there is the expected answer, not a pipeline error.

Draw (one random.Random(seed), in this order; the seed is in pilot_meta.json):
1. Pools per stratum and university, sorted by node_id, each shuffled (universities in QID order).
2. Confident: 50 rows split over the universities in proportion to their pool (D'Hondt), at
   most CONF_CAP from one university. Uncertain: first PLANT_MIN rows from units that have an
   item to plant, then the rest, at most CAP minus the confident rows from one university.
   Then, within each university's confident rows, first just enough rows with a QID to reach
   MIN_WITH_ITEM rows with an item in all (new units have none), then the rest from the whole
   confident pool. `confident_draw` in answers_internal.csv says which, for weighting.
3. Planted rows take a kind in turn (duplicate, Q1, unchosen candidate), the first one available.
4. All rows are shuffled and numbered P001 to P100. The stratum is only in answers_internal.csv.
The program checks the quotas (50/50, cap, at least 60 rows with an item, at least 15 planted)
and stops when one fails; with --test it only warns.

Inputs: hierarchy files (gs:// or local) and their saved pages (BigQuery evidence text_path),
labels and descriptions by one read-only SPARQL query (saved). No AI call, no Wikidata write.
--upload copies the files to gs://academiabot/annotation_pilot/v3/ with if_generation_match=0
and stops before any upload when one file is already there, so nothing is overwritten.
answers_internal.csv goes to v3/internal/, apart from the files for annotators.

  python -m wikidata_discover.annotation_pilot_v3 --test FILE...      # Caltech and MIT, no upload
  python -m wikidata_discover.annotation_pilot_v3 --seed N FILE... [--upload]   # 12 final files
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from wikidata_discover.review_proposals import load_json, read_csv

RESULTS = Path(__file__).resolve().parent / "results"
OUT = RESULTS / "annotation_pilot_v3"
TEST_OUT = RESULTS / "annotation_pilot_v3_test"
TEMPLATE = Path(__file__).resolve().parent / "data" / "annotation_instructions_v2b.md"
BUCKET_DIR = "annotation_pilot/v3"
N_CONFIDENT, N_UNCERTAIN, CAP, CONF_CAP = 50, 50, 15, 8
MIN_WITH_ITEM, PLANT_MIN = 60, 15
MAX_WORDS = 100
PLANT_KINDS = ("duplicate_other_item", "q1_removed_qid", "unchosen_candidate")
SHEET_COLUMNS = ["item_id", "unit_name", "proposed_parent", "source_url", "excerpt",
                 "Q1_parent_answer (yes/no/unclear)", "Q1_supporting_quote", "proposed_wikidata_qid",
                 "wikidata_label", "wikidata_description", "wikidata_link",
                 "Q2_wikidata_answer (yes/no/unclear/no item proposed)", "notes", "time_spent_minutes"]
INTERNAL_COLUMNS = ["item_id", "university_qid", "university_label", "node_id", "run_id", "node_version",
                    "unit_name", "stratum", "uncertain_reasons", "alignment", "flags", "name_on_page",
                    "page_outcome", "evidence_id", "pipeline_qid", "shown_qid", "shown_item_origin",
                    "planted_kind", "counts_as_pipeline_error", "expected_Q2", "confident_draw"]
OLD_TITLE = "# Instructions: checking university units (pilot, 20 items)"
NEW_TITLE = "# Instructions: checking university units (pilot 3, 100 items)"
OLD_INTRO = ("center, or a campus. Most rows are units of New York University (NYU); 8 rows are units of\n"
             "8 other U.S. universities.")
NEW_INTRO = "center, or a campus. The rows are units of 12 U.S. universities."


# ── excerpt (from pilot v1, make_pilot.py) ───────────────────────────────

def words(text: str) -> List[str]:
    return re.findall(r"\S+", text or "")


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower().replace("&", "and"))


def excerpt(text: str, name: str, max_words: int = MAX_WORDS) -> Optional[str]:
    """The passages that name the unit (a window of words around each mention, at most
    max_words in all), or None when the text never names it. Pure."""
    ws = words(text)
    nw = [_norm(w) for w in ws]
    target = [t for t in (_norm(w) for w in words(name.replace("&", " and "))) if t]
    if not target:
        return None
    hits = [i for i in range(len(nw) - len(target) + 1) if nw[i:i + len(target)] == target]
    if not hits:
        return None
    half = max(10, (max_words // min(2, len(hits)) - len(target)) // 2)
    parts, last_end = [], -1
    for i in hits[:2]:
        a, b = max(0, i - half), min(len(ws), i + len(target) + half)
        if a <= last_end:
            continue
        parts.append(("... " if a > 0 else "") + " ".join(ws[a:b]) + (" ..." if b < len(ws) else ""))
        last_end = b
    return " / ".join(parts)


def excerpt_for(page: Optional[dict], name: str) -> str:
    """The excerpt cell, as in pilot v2. page: {text, outcome, name_check} or None. Pure."""
    if not page or not page.get("text"):
        if page and (page.get("name_check") or "").startswith("skipped"):
            return f"[The page is not an HTML page ({page['name_check']}). Open the source URL to read it.]"
        return "[No saved copy of this page. Open the source URL to read it.]"
    ex = excerpt(page["text"], name)
    core = re.sub(r"^(department|school|division|program|college) (of|in) ", "", name, flags=re.I)
    if ex is None and core != name:
        ex = excerpt(page["text"], core)
    if ex is None:
        ex = "[No sentence on this page names the unit. Start of the page:] " + " ".join(words(page["text"])[:MAX_WORDS])
    return ex


# ── pool and strata (pure) ───────────────────────────────────────────────

def unit_evidence(n: dict) -> dict:
    return next((e for e in n.get("evidence") or [] if e.get("fact") == "unit"), {})


def name_on_page(n: dict) -> str:
    vals = {e.get("name_on_page") for e in n.get("evidence") or [] if e.get("fact") == "unit"} - {None, ""}
    return "yes" if "yes" in vals else (sorted(vals)[0] if vals else "no saved page")


def plant_options(n: dict, dup_partners: Dict[str, List[str]]) -> Dict[str, str]:
    """{kind: QID} of items that could be planted for question 2 on this unit. Pure."""
    out: Dict[str, str] = {}
    q = n.get("qid")
    others = [d for d in (n.get("wikidata_duplicates") or []) + dup_partners.get(q or "", []) if d and d != q]
    if others:
        out["duplicate_other_item"] = sorted(set(others))[0]
    for f in n.get("flags") or []:
        m = re.search(r"same QID (Q\d+) .*QID removed", f)
        if m:
            out["q1_removed_qid"] = m.group(1)
            break
    for c in n.get("alignment_candidates") or []:
        if not c.get("chosen") and c.get("qid") and c["qid"] != q and c["qid"] not in out.values() \
                and "merge check" not in (c.get("found_by") or []):
            out["unchosen_candidate"] = c["qid"]
            break
    return out


# Flags that do not make a unit uncertain (Anya, 2026-12-08).
_FACULTY_FIT = re.compile(r"^wrong P31 reported: the name says school, P31 says faculty \(")
_REGISTER_MERGE = re.compile(r"^register: n\d+ merged into n\d+ \(")
_Q4_PROPOSE = re.compile(r"^propose P749 to .*\(the school's saved page https?://\S+ lists ")
DEFINITIONS = {
    "confident": "alignment linked, orphan, or new; the saved page names the unit; no flags other than "
                 "the ignored ones",
    "ignored_flags": ["wrong P31 ... faculty on a school or college (the week 7 spot check showed it fits)",
                      "Q4 'propose P749' with a saved page as evidence",
                      "register: ... merged into ... (bookkeeping about node ids, not about the unit)"],
    "uncertain": "any other flag (a Q4 'check' counts), or the saved page does not name the unit or there is "
                 "none, or alignment pending or uncertain, or a duplicate or wrong-type proposal",
    "min_rows_with_item": "at least 60 rows show a Wikidata item; confident rows with a QID are drawn "
                          "first, just enough to reach it (confident_draw 'with item (minimum)')",
    "decided": "Anya, 2026-12-08; the register note on 2026-12-11",
}
CHANGES = ["2026-12-11, after the first draw (seed 20261211) and before any upload: the 'register: ... merged "
           "into ...' note no longer makes a unit uncertain. The same seed drew the sample again.",
           "2026-12-11, at the same time: in review_proposals, a shared location alone is 'weak', not 'strong'. "
           "The strata do not use the strength, so this does not change the draw."]


def counted_flags(n: dict) -> List[str]:
    """The flags that make a unit uncertain: all but the three ignored kinds. Pure."""
    out = []
    for f in n.get("flags") or []:
        if _FACULTY_FIT.match(f) and n.get("unit_type") in ("school", "college"):
            continue
        if _Q4_PROPOSE.match(f) or _REGISTER_MERGE.match(f):
            continue
        out.append(f)
    return out


def uncertain_reasons(n: dict, proposal_nodes: Dict[str, List[str]], proposal_qids: Dict[str, List[str]]) -> List[str]:
    why = []
    if counted_flags(n):
        why.append("flagged")
    if name_on_page(n) != "yes":
        why.append(f"page does not name the unit ({name_on_page(n)})")
    if n.get("alignment") in ("pending", "uncertain"):
        why.append(f"alignment {n['alignment']}")
    if any(f.startswith("check:") and "Q4" in f for f in n.get("flags") or []):
        why.append("Q4 check")
    kinds = set(proposal_nodes.get(n["node_id"], [])) | set(proposal_qids.get(n.get("qid") or "", []))
    why += [f"{k} proposal" for k in sorted(kinds)]
    return why


def pool(doc: dict, proposals: List[dict]) -> List[dict]:
    """Every node of one hierarchy file as a candidate row, with its stratum (confident,
    uncertain, or none) and what could be planted. Pure."""
    uq, ul = doc["university_qid"], doc.get("university_label") or ""
    by_id = {n["node_id"]: n for n in doc.get("nodes") or []}
    p_nodes: Dict[str, List[str]] = defaultdict(list)
    p_qids: Dict[str, List[str]] = defaultdict(list)
    partners: Dict[str, List[str]] = defaultdict(list)
    for p in proposals:
        if p.get("university_qid") != uq:
            continue
        for nid in (p.get("node_ids") or "").split():
            p_nodes[nid].append(p["kind"])
        for q in (p.get("qid"), p.get("other_qid")):
            if q:
                p_qids[q].append(p["kind"])
        if p["kind"] == "duplicate" and p.get("qid") and p.get("other_qid"):
            partners[p["qid"]].append(p["other_qid"])
            partners[p["other_qid"]].append(p["qid"])
    rows = []
    for n in doc.get("nodes") or []:
        if n["node_id"] == "root" or n.get("unit_type") == "university":
            continue
        why = uncertain_reasons(n, p_nodes, p_qids)
        confident = n.get("alignment") in ("linked", "orphan", "new") and name_on_page(n) == "yes" \
            and not counted_flags(n)
        stratum = "confident" if confident and not why else ("uncertain" if why else "none")
        pid = (n.get("parent_ids") or ["root"])[0]
        parent = ul if pid == "root" else (by_id.get(pid) or {}).get("name") or pid
        ev = unit_evidence(n)
        rows.append({"university_qid": uq, "university_label": ul, "node_id": n["node_id"],
                     "run_id": doc.get("run_id") or "", "node_version": n.get("node_version") or "",
                     "unit_name": n["name"], "proposed_parent": parent,
                     "source_url": ev.get("url") or n.get("source_url") or "", "evidence_id": ev.get("evidence_id") or "",
                     "page_outcome": ev.get("outcome") or "", "name_on_page": name_on_page(n),
                     "alignment": n.get("alignment") or "", "flags": " | ".join(n.get("flags") or []),
                     "pipeline_qid": n.get("qid") or "", "stratum": stratum, "uncertain_reasons": "; ".join(why),
                     "plant_options": plant_options(n, partners)})
    return rows


# ── the draw (pure) ──────────────────────────────────────────────────────

def allocate(avail: Dict[str, int], total: int, cap: Dict[str, int]) -> Dict[str, int]:
    """Split total over universities in proportion to avail (D'Hondt), each at most
    min(avail, cap). Ties go to the lower QID. Pure."""
    k = {u: 0 for u in avail}
    for _ in range(total):
        open_ = [u for u in sorted(avail) if k[u] < min(avail[u], cap.get(u, avail[u]))]
        if not open_:
            break
        u = max(open_, key=lambda x: (avail[x] / (k[x] + 1), -int(x.lstrip("Q") or 0)))
        k[u] += 1
    return k


def draw(rows: List[dict], seed: int, n_conf: int = N_CONFIDENT, n_unc: int = N_UNCERTAIN, cap: int = CAP,
         conf_cap: int = CONF_CAP, plant_min: int = PLANT_MIN, min_item: int = MIN_WITH_ITEM) -> List[dict]:
    """The sample, shuffled and numbered, with the item shown for question 2. Pure."""
    rng = random.Random(seed)
    pools: Dict[Tuple[str, str], List[dict]] = {}
    unis = sorted({r["university_qid"] for r in rows})
    for u in unis:
        for s in ("confident", "uncertain"):
            p = sorted((r for r in rows if r["university_qid"] == u and r["stratum"] == s), key=lambda r: r["node_id"])
            rng.shuffle(p)
            pools[(u, s)] = p
    conf_k = allocate({u: len(pools[(u, "confident")]) for u in unis}, n_conf, {u: conf_cap for u in unis})
    # Uncertain: planted rows first, then the rest.
    unc_cap = {u: cap - conf_k[u] for u in unis}
    plantable = {u: [r for r in pools[(u, "uncertain")] if r["plant_options"]] for u in unis}
    plant_k = allocate({u: len(plantable[u]) for u in unis}, plant_min, unc_cap)
    taken = {id(r) for u in unis for r in plantable[u][:plant_k[u]]}
    planted = [dict(r) for u in unis for r in plantable[u][:plant_k[u]]]
    rest = {u: [r for r in pools[(u, "uncertain")] if id(r) not in taken] for u in unis}
    rest_k = allocate({u: len(rest[u]) for u in unis}, n_unc - len(planted),
                      {u: unc_cap[u] - plant_k[u] for u in unis})
    others = [dict(r) for u in unis for r in rest[u][:rest_k[u]]]
    # Confident: enough rows with an item to reach min_item rows with an item in all (a
    # sub-stratum, recorded on each row), then the rest from the whole confident pool.
    unc_items = len(planted) + sum(1 for r in others if r["pipeline_qid"])
    need = max(0, min_item - unc_items)
    with_item = {u: [r for r in pools[(u, "confident")] if r["pipeline_qid"]] for u in unis}
    item_k = allocate({u: len(with_item[u]) for u in unis}, need, conf_k)
    chosen = []
    for u in unis:
        first = with_item[u][:item_k[u]]
        ids = {id(r) for r in first}
        fill = [r for r in pools[(u, "confident")] if id(r) not in ids][:conf_k[u] - len(first)]
        chosen += [dict(r, confident_draw="with item (minimum)") for r in first]
        chosen += [dict(r, confident_draw="whole pool") for r in fill]
    for i, r in enumerate(planted):
        order = PLANT_KINDS[i % 3:] + PLANT_KINDS[:i % 3]
        kind = next(k for k in order if k in r["plant_options"])
        r.update(shown_qid=r["plant_options"][kind], shown_item_origin="planted", planted_kind=kind)
    for r in chosen + others:
        q = r["pipeline_qid"]
        r.update(shown_qid=q, shown_item_origin="pipeline" if q else "none", planted_kind="")
    for r in planted + others:
        r["confident_draw"] = ""
    sample = chosen + planted + others
    rng.shuffle(sample)
    for i, r in enumerate(sample, 1):
        r["item_id"] = f"P{i:03d}"
        planted_row = r["shown_item_origin"] == "planted"
        r["counts_as_pipeline_error"] = "never (planted)" if planted_row else (
            "yes if Q2 is no" if r["shown_qid"] else "not applicable (no item)")
        # A planted item is likely wrong, not surely: an unchosen candidate can be the unit.
        r["expected_Q2"] = "likely no (planted)" if planted_row else ("" if r["shown_qid"] else "no item proposed")
    return sample


def check(sample: List[dict], n_conf: int = N_CONFIDENT, n_unc: int = N_UNCERTAIN, cap: int = CAP,
          min_item: int = MIN_WITH_ITEM, plant_min: int = PLANT_MIN) -> List[str]:
    """Quota problems, or []. Pure."""
    p = []
    c = Counter(r["stratum"] for r in sample)
    if c["confident"] != n_conf or c["uncertain"] != n_unc:
        p.append(f"strata {dict(c)}, expected {n_conf} confident and {n_unc} uncertain")
    per = Counter(r["university_qid"] for r in sample)
    if per and max(per.values()) > cap:
        p.append(f"a university has {max(per.values())} rows (cap {cap})")
    if sum(1 for r in sample if r["shown_qid"]) < min_item:
        p.append(f"{sum(1 for r in sample if r['shown_qid'])} rows with an item (at least {min_item})")
    if sum(1 for r in sample if r["shown_item_origin"] == "planted") < plant_min:
        p.append(f"{sum(1 for r in sample if r['shown_item_origin'] == 'planted')} planted rows (at least {plant_min})")
    if len({r['node_id'] + r['university_qid'] for r in sample}) != len(sample):
        p.append("a unit is in the sample twice")
    return p


def sheets(sample: List[dict], pages: Dict[str, dict], wd: Dict[str, Tuple[str, str]]) -> Tuple[List[dict], List[dict]]:
    """(annotation sheet rows, answers_internal rows). The sheet has no stratum. Pure."""
    sheet, internal = [], []
    for r in sorted(sample, key=lambda r: r["item_id"]):
        q = r["shown_qid"]
        label, desc = wd.get(q, ("", "")) if q else ("", "")
        sheet.append({"item_id": r["item_id"], "unit_name": r["unit_name"], "proposed_parent": r["proposed_parent"],
                      "source_url": r["source_url"], "excerpt": excerpt_for(pages.get(r["evidence_id"]), r["unit_name"]),
                      "proposed_wikidata_qid": q, "wikidata_label": label, "wikidata_description": desc,
                      "wikidata_link": f"https://www.wikidata.org/wiki/{q}" if q else "",
                      **{c: "" for c in SHEET_COLUMNS if c.startswith(("Q1_", "Q2_")) or c in ("notes", "time_spent_minutes")}})
        internal.append({c: r.get(c, "") for c in INTERNAL_COLUMNS})
    return sheet, internal


def instructions(template: str) -> str:
    if OLD_TITLE not in template or OLD_INTRO not in template:
        raise SystemExit("the v2b instructions changed: the title or the intro sentence was not found")
    return template.replace(OLD_TITLE, NEW_TITLE).replace(OLD_INTRO, NEW_INTRO)


# ── I/O ─────────────────────────────────────────────────────────────────

def saved_pages(evidence_ids: List[str]) -> Dict[str, dict]:
    """{evidence_id: {text, outcome, name_check}} from BigQuery and the bucket."""
    from google.cloud import bigquery, storage
    from wikidata_discover import config
    ids = sorted({e for e in evidence_ids if e})
    if not ids:
        return {}
    bq = bigquery.Client(project=config.GCP_PROJECT)
    q = (f"SELECT evidence_id, text_path, outcome, name_check FROM `{config.GCP_PROJECT}.{config.RUNLOG_DATASET}.evidence` "
         "WHERE evidence_id IN UNNEST(@ids)")
    rows = bq.query(q, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ArrayQueryParameter("ids", "STRING", ids)])).result()
    gcs = storage.Client(project=config.GCP_PROJECT)
    out = {}
    for r in rows:
        text = ""
        if r["text_path"]:
            bucket, _, name = r["text_path"].removeprefix("gs://").partition("/")
            text = gcs.bucket(bucket).blob(name).download_as_text()
        out[r["evidence_id"]] = {"text": text, "outcome": r["outcome"], "name_check": r["name_check"] or ""}
    return out


def wikidata_labels(qids: List[str], folder: Path) -> Dict[str, Tuple[str, str]]:
    """English label and description of each QID; one read-only query, saved."""
    from wikidata_discover import sparql_helpers
    qids = sorted(set(q for q in qids if q))
    if not qids:
        return {}
    query = ("SELECT ?item ?label ?desc WHERE { VALUES ?item { " + " ".join(f"wd:{q}" for q in qids) + " } "
             "OPTIONAL { ?item rdfs:label ?label FILTER(LANG(?label) = 'en') } "
             "OPTIONAL { ?item schema:description ?desc FILTER(LANG(?desc) = 'en') } }")
    bindings = sparql_helpers.execute_sparql_bindings(query)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "wikidata_labels.json").write_text(json.dumps({"query": query, "bindings": bindings}))
    out = {}
    for b in bindings:
        q = b["item"]["value"].rsplit("/", 1)[-1]
        out[q] = (b.get("label", {}).get("value", ""), b.get("desc", {}).get("value", ""))
    return out


def write_csv(path: Path, rows: List[dict], columns: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


UPLOADS = [("annotation_sheet.csv", "text/csv"), ("annotation_sheet_anya.csv", "text/csv"),
           ("annotation_sheet_shuo.csv", "text/csv"), ("INSTRUCTIONS.md", "text/markdown"),
           ("pilot_meta.json", "application/json"), ("internal/answers_internal.csv", "text/csv")]


def upload(out: Path, bucket) -> List[str]:
    """Every file goes up with if_generation_match=0. First check that none is there: a
    second run never overwrites the first, and never leaves half a set."""
    there = [n for n, _ in UPLOADS if bucket.blob(f"{BUCKET_DIR}/{n}").exists()]
    if there:
        raise SystemExit(f"gs://{bucket.name}/{BUCKET_DIR}/ already has {', '.join(there)}. Nothing was uploaded.")
    done = []
    for name, ctype in UPLOADS:
        bucket.blob(f"{BUCKET_DIR}/{name}").upload_from_filename(str(out / name), content_type=ctype, if_generation_match=0)
        done.append(f"gs://{bucket.name}/{BUCKET_DIR}/{name}")
    bucket.blob(f"{BUCKET_DIR}/annotation_pilot_v3.py").upload_from_filename(__file__, content_type="text/x-python",
                                                                              if_generation_match=0)
    return done


def build(files: List[str], seed: int, out: Path, proposals_csv: Path, test: bool = False,
          load: Callable = load_json, pages_fn: Callable = saved_pages, labels_fn: Callable = wikidata_labels) -> dict:
    docs = [load(f) for f in files]
    unis = {d["university_qid"] for d in docs}
    if not test and len(unis) != 12:
        raise SystemExit(f"the real draw needs the 12 final files; got {len(unis)} universities. Use --test to try it.")
    proposals = read_csv(proposals_csv)
    rows = [r for d in docs for r in pool(d, proposals)]
    avail = Counter((r["university_qid"], r["stratum"]) for r in rows)
    if test:
        nc = min(N_CONFIDENT, sum(v for (u, s), v in avail.items() if s == "confident"))
        nu = min(N_UNCERTAIN, sum(v for (u, s), v in avail.items() if s == "uncertain"))
        sample = draw(rows, seed, nc, nu, cap=100, conf_cap=100)
        problems = check(sample, nc, nu, cap=100)
    else:
        sample = draw(rows, seed)
        problems = check(sample)
        if problems:
            raise SystemExit("the sample breaks a rule: " + "; ".join(problems))
    pages = pages_fn([r["evidence_id"] for r in sample])
    wd = labels_fn([r["shown_qid"] for r in sample], out)
    sheet, internal = sheets(sample, pages, wd)
    write_csv(out / "annotation_sheet.csv", sheet, SHEET_COLUMNS)
    for who in ("anya", "shuo"):
        shutil.copyfile(out / "annotation_sheet.csv", out / f"annotation_sheet_{who}.csv")
    write_csv(out / "internal" / "answers_internal.csv", internal, INTERNAL_COLUMNS)
    (out / "INSTRUCTIONS.md").write_text(instructions(TEMPLATE.read_text(encoding="utf-8")), encoding="utf-8")
    meta = {"seed": seed, "test": test, "definitions": DEFINITIONS, "changes": CHANGES, "files": files, "proposals": str(proposals_csv),
            "sizes": {"confident": sum(1 for r in sample if r["stratum"] == "confident"),
                      "uncertain": sum(1 for r in sample if r["stratum"] == "uncertain")},
            "cap_per_university": None if test else CAP, "confident_cap_per_university": None if test else CONF_CAP,
            "plant_min": PLANT_MIN, "min_rows_with_item": MIN_WITH_ITEM,
            "pool": {f"{u} {s}": n for (u, s), n in sorted(avail.items())},
            "per_university": dict(sorted(Counter(r["university_qid"] for r in sample).items())),
            "shown_item_origin": dict(Counter(r["shown_item_origin"] for r in sample)),
            "planted_kind": dict(Counter(r["planted_kind"] for r in sample if r["planted_kind"])),
            "problems": problems,
            "method": __doc__.split("Draw (")[1].split("Inputs:")[0].strip()}
    (out / "pilot_meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def main(argv=None) -> None:
    from wikidata_discover import config
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", help="hierarchy files: gs:// URIs or local paths")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--proposals", default=str(RESULTS / "review" / "proposals.csv"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--test", action="store_true", help="any number of universities, no cap, never uploads")
    ap.add_argument("--upload", action="store_true", help="copy to gs://academiabot/annotation_pilot/v3/")
    a = ap.parse_args(argv)
    if a.test and a.upload:
        raise SystemExit("--test never uploads. Nothing was run.")
    out = Path(a.out) if a.out else (TEST_OUT if a.test else OUT)
    meta = build(a.files, a.seed, out, Path(a.proposals), a.test)
    config.console.print(json.dumps({k: meta[k] for k in ("sizes", "per_university", "shown_item_origin",
                                                          "planted_kind", "problems")}, indent=1))
    if a.upload:
        from google.cloud import storage
        for u in upload(out, storage.Client(project=config.GCP_PROJECT).bucket("academiabot")):
            config.console.print(f"uploaded {u}")
    config.console.print(f"Wrote {out}. Nothing was written to Wikidata.")


if __name__ == "__main__":
    main()
