"""Annotation pilot 3 (Anya, 2026-12-08; changed 2026-12-11): 100 units from the 12 week 8 files.

Outside annotators answer it, to check the pipeline's answers. Question 1: is the unit part of
its parent. Question 2, on rows that show a Wikidata item: is the item the same unit. Question
3, on rows that show none: search Wikidata for it.

Planted items (put back 2026-12-11, revision r3): on PLANT_ROWS (15) uncertain rows where the
pipeline has no item, question 2 shows a likely wrong one: a duplicate's other item, a QID
removed under Q1, or a candidate that alignment did not choose. answers_internal.csv marks
them (`shown_item_origin`, `planted_kind`). They never count as pipeline errors in question 2.

Strata (50 and 50; pilot_meta.json has them as `definitions`; annotators never see them):
- confident: alignment linked, orphan, or new; the saved page names the unit; and no flags
  other than the three that do not count: "register: ... merged into ..." (bookkeeping about node
  ids; added 2026-12-11, after the first draw and before the upload); "wrong P31 ... faculty" on a
  school or college (it fits); and a Q4 "propose P749" with a saved page. A Q4 "check" counts.
- uncertain: any other flag, or the saved page does not name the unit (or there is none),
  alignment pending or uncertain, a Q4 "check", or a duplicate or wrong-type proposal
  (results/review_proposals/proposals.csv). Each row records its reasons.

answers_internal.csv also says what the pipeline answered (`pipeline_answer`): "item", "new" (it
searched, and says there is none: question 3 checks it), or "undecided" (no item, but it did
not say new: question 3 is asked, and never counts as a pipeline error).

Draw (one random.Random(seed), in this order; the seed is in pilot_meta.json):
1. Pools per stratum, university, and with or without a Wikidata item, sorted by node_id, each
   shuffled (universities in QID order).
2. Confident, then uncertain: ITEM_ROWS (20) rows with an item, then 30 without one, each split
   over the universities in proportion to their pool (D'Hondt). At most CONF_CAP confident rows
   and CAP rows in all from one university. Items are drawn more often than they occur, so a rate
   for a whole group needs `draw_weight` (pool rows per drawn row of the same kind).
3. All rows are shuffled and numbered P001 to P100.
4. 15 random rows of the uncertain rows without an item, among those with something to plant, get a
   planted item. They take a kind in turn, the first one available. This step comes last, so the
   100 units and their order are the same as in revision r2.
The program checks 50/50, at least 20 rows with an item of
the pipeline in each group, at least 15 planted rows, the cap, and that each unit is there
once, and stops when one fails.

Inputs: hierarchy files (gs:// or local) and their saved pages (BigQuery evidence text_path),
labels and descriptions by one read-only SPARQL query (saved). No AI call, no Wikidata write.
--upload copies the files to gs://academiabot/annotation_pilot/v3/ with if_generation_match=0
and stops before any upload when one file is already there, so nothing is overwritten. Only the
files for annotators are in v3/; the answer key and pilot_meta.json are in v3/internal/.

  python -m wikidata_discover.annotation_pilot_v3 --test FILE...      # any files, no upload
  python -m wikidata_discover.annotation_pilot_v3 --seed N FILE... [--upload --revision r3]   # 12 files

Revision r3 (v3/r3/) is the one to send; it replaces r2 (v3/r2/) and the first upload (v3/).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from wikidata_discover.review_proposals import load_json, read_csv

RESULTS = Path(__file__).resolve().parent / "results"
OUT = RESULTS / "annotation_pilot_v3"
TEST_OUT = RESULTS / "annotation_pilot_v3_test"
TEMPLATE = Path(__file__).resolve().parent / "data" / "annotation_instructions_v3.md"
BUCKET_DIR = "annotation_pilot/v3"
N_CONFIDENT, N_UNCERTAIN, CAP, CONF_CAP = 50, 50, 15, 8
ITEM_ROWS = 20                       # rows with the pipeline's own item, in each group
PLANT_ROWS = 15
PLANT_KINDS = ("duplicate_other_item", "q1_removed_qid", "unchosen_candidate")
MAX_WORDS = 100
SKIP = "skip"
Q1, Q1_QUOTE = "Question 1: is the unit part of it?", "Question 1: words from the page"
Q2, Q3 = "Question 2: is the Wikidata item the same unit?", "Question 3: did you find it on Wikidata?"
Q3_LINK, NOTES, MINUTES = "Question 3: link", "Notes", "Minutes"
SHEET_COLUMNS = ["Row", "University", "Unit", "Part of", "Web page", "Text from the page", Q1, Q1_QUOTE,
                 "Wikidata name", "Wikidata description", "Wikidata link", Q2, Q3, Q3_LINK, NOTES, MINUTES]
CHOICES = {Q1: ["yes", "no", "unclear"], Q2: ["yes", "no", "unclear"], Q3: ["found", "not found", "unclear"]}
TO_FILL = [Q1, Q1_QUOTE, Q2, Q3, Q3_LINK, NOTES, MINUTES]
INTERNAL_COLUMNS = ["item_id", "university_qid", "university_label", "node_id", "run_id", "node_version",
                    "unit_name", "stratum", "uncertain_reasons", "alignment", "flags", "name_on_page",
                    "page_outcome", "evidence_id", "pipeline_qid", "pipeline_answer", "questions",
                    "counts_as_pipeline_error", "draw_weight", "shown_qid", "shown_item_origin",
                    "planted_kind", "expected_question_2"]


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


def excerpt_for(page: Optional[dict], name: str, url: str = "x") -> str:
    """The "Text from the page" cell. page: {text, outcome, name_check} or None. Pure."""
    if not url:
        return "[There is no web page for this row.]"
    # A page that refused us is saved with its error text ("Just a moment..."): not a copy.
    if not page or not page.get("text") or page.get("outcome") not in (None, "", "ok") \
            or page["text"].strip().lower().startswith("just a moment"):
        return "[We have no copy of this page. Please open the web page.]"
    ex = excerpt(page["text"], name)
    core = re.sub(r"^(department|school|division|program|college) (of|in) ", "", name, flags=re.I)
    if ex is None and core != name:
        ex = excerpt(page["text"], core)
    if ex is None:
        ex = "[Our copy of the page does not show the unit's name. The page starts:] " + \
            " ".join(words(page["text"])[:MAX_WORDS])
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
    "decided": "Anya, 2026-12-08; the register note on 2026-12-11",
}
CHANGES = ["2026-12-11, after the first draw (seed 20261211) and before any upload: the 'register: ... merged "
           "into ...' note no longer makes a unit uncertain. The same seed drew the sample again.",
           "2026-12-11, at the same time: in review_proposals, a shared location alone is 'weak', not 'strong'. "
           "The strata do not use the strength, so this does not change the draw.",
           "2026-12-11, before any upload: outside annotators check the pipeline's answers. No planted items, no "
           "quota of rows with an item, and a question 3 (search Wikidata) on rows without an item.",
           "2026-12-11, revision r2, after the first upload to v3/ and before anything was sent to annotators: 20 "
           "rows with a Wikidata item in each group (the first upload had 7 confident and 19 uncertain, too few to "
           "check the matches). Same seed. Revision r2 is in v3/r2/ and replaces the files in v3/.",
           "2026-12-11, revision r3, after r2 was uploaded: planted items are back (Anya). 15 uncertain rows without "
           "a pipeline item show a likely wrong item in question 2 instead of question 3. The 100 units, their "
           "order, and the seed are the same as in r2. Revision r3 is in v3/r3/ and replaces r2."]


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
    """Every node of one hierarchy file as a candidate row, with its stratum. Pure."""
    uq, ul = doc["university_qid"], doc.get("university_label") or ""
    by_id = {n["node_id"]: n for n in doc.get("nodes") or []}
    p_nodes: Dict[str, List[str]] = defaultdict(list)
    p_qids: Dict[str, List[str]] = defaultdict(list)
    for p in proposals:
        if p.get("university_qid") != uq:
            continue
        for nid in (p.get("node_ids") or "").split():
            p_nodes[nid].append(p["kind"])
        for q in (p.get("qid"), p.get("other_qid")):
            if q:
                p_qids[q].append(p["kind"])
    partners: Dict[str, List[str]] = defaultdict(list)
    for p in proposals:
        if p.get("university_qid") == uq and p["kind"] == "duplicate" and p.get("qid") and p.get("other_qid"):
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
         conf_cap: int = CONF_CAP, n_item: int = ITEM_ROWS, n_plant: int = PLANT_ROWS) -> List[dict]:
    """The sample, shuffled and numbered. Pure."""
    rng = random.Random(seed)
    pools: Dict[Tuple[str, str, bool], List[dict]] = {}
    unis = sorted({r["university_qid"] for r in rows})
    for u in unis:
        for s in ("confident", "uncertain"):
            for item in (True, False):
                p = sorted((r for r in rows if r["university_qid"] == u and r["stratum"] == s
                            and bool(r["pipeline_qid"]) == item), key=lambda r: r["node_id"])
                rng.shuffle(p)
                pools[(u, s, item)] = p
    used = {u: 0 for u in unis}
    sample: List[dict] = []
    for s, n, most in (("confident", n_conf, conf_cap), ("uncertain", n_unc, cap)):
        start, taken = dict(used), 0
        for item, want in ((True, min(n_item, n)), (False, None)):
            size = {u: len(pools[(u, s, item)]) for u in unis}
            k = allocate(size, n - taken if want is None else want,
                         {u: min(most - (used[u] - start[u]), cap - used[u]) for u in unis})
            got = sum(k.values())
            for u in unis:
                used[u] += k[u]
                sample += [{**r, "draw_weight": round(sum(size.values()) / got, 3)} for r in pools[(u, s, item)][:k[u]]]
            taken += got
    rng.shuffle(sample)
    for i, r in enumerate(sample, 1):
        r["item_id"] = f"P{i:03d}"
        if r["pipeline_qid"]:
            r.update(pipeline_answer="item", questions="1 and 2", counts_as_pipeline_error="yes if question 2 is no")
        elif r["alignment"] == "new":
            r.update(pipeline_answer="new", questions="1 and 3", counts_as_pipeline_error="yes if question 3 is found")
        else:
            r.update(pipeline_answer="undecided", questions="1 and 3",
                     counts_as_pipeline_error="never for question 3 (the pipeline did not decide)")
        r.update(shown_qid=r["pipeline_qid"], planted_kind="", expected_question_2="",
                 shown_item_origin="pipeline" if r["pipeline_qid"] else "none")
    plantable = [r for r in sample if r["stratum"] == "uncertain" and not r["pipeline_qid"] and r["plant_options"]]
    for i, r in enumerate(rng.sample(plantable, min(n_plant, len(plantable)))):
        kind = next(k for k in PLANT_KINDS[i % 3:] + PLANT_KINDS[:i % 3] if k in r["plant_options"])
        # Likely wrong, not surely: an unchosen candidate can be the unit.
        r.update(shown_qid=r["plant_options"][kind], shown_item_origin="planted", planted_kind=kind,
                 questions="1 and 2", expected_question_2="likely no (planted)",
                 counts_as_pipeline_error="never for question 2 (planted)")
    return sample


def check(sample: List[dict], n_conf: int = N_CONFIDENT, n_unc: int = N_UNCERTAIN, cap: int = CAP,
          n_item: int = ITEM_ROWS, n_plant: int = PLANT_ROWS) -> List[str]:
    """Quota problems, or []. Pure."""
    p = []
    c = Counter(r["stratum"] for r in sample)
    if c["confident"] != n_conf or c["uncertain"] != n_unc:
        p.append(f"strata {dict(c)}, expected {n_conf} confident and {n_unc} uncertain")
    for s in ("confident", "uncertain"):
        items = sum(1 for r in sample if r["stratum"] == s and r["pipeline_qid"])
        if items < n_item:
            p.append(f"{items} {s} rows with a Wikidata item, expected at least {n_item}")
    planted = sum(1 for r in sample if r["shown_item_origin"] == "planted")
    if planted < n_plant:
        p.append(f"{planted} planted rows, expected at least {n_plant}")
    per = Counter(r["university_qid"] for r in sample)
    if per and max(per.values()) > cap:
        p.append(f"a university has {max(per.values())} rows (cap {cap})")
    if len({r['node_id'] + r['university_qid'] for r in sample}) != len(sample):
        p.append("a unit is in the sample twice")
    return p


def safe_cell(s: str) -> str:
    """Text from the web that a spreadsheet must not run as a formula or refuse. Pure."""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s or "")
    return " " + s if s.startswith(("=", "+", "-", "@", "\t", "\r")) else s


def sheets(sample: List[dict], pages: Dict[str, dict], wd: Dict[str, Tuple[str, str]]) -> Tuple[List[dict], List[dict]]:
    """(annotation sheet rows, answers_internal rows). The sheet has no stratum. Pure."""
    sheet, internal = [], []
    for r in sorted(sample, key=lambda r: r["item_id"]):
        q = r["shown_qid"]
        label, desc = wd.get(q, ("", "")) if q else ("", "")
        row = {"Row": r["item_id"], "University": r["university_label"], "Unit": r["unit_name"],
               "Part of": r["proposed_parent"], "Web page": r["source_url"],
               "Text from the page": excerpt_for(pages.get(r["evidence_id"]), r["unit_name"], r["source_url"]),
               "Wikidata name": (label or "[no English name on Wikidata]") if q else "",
               "Wikidata description": (desc or "[no description on Wikidata]") if q else "",
               "Wikidata link": f"https://www.wikidata.org/wiki/{q}" if q else "",
               **{c: "" for c in TO_FILL}}
        for c in ([Q3, Q3_LINK] if q else [Q2]):
            row[c] = SKIP
        sheet.append({c: safe_cell(v) for c, v in row.items()})
        internal.append({c: r.get(c, "") for c in INTERNAL_COLUMNS})
    return sheet, internal


# ── the Excel file ──────────────────────────────────────────────────────

WIDTHS = {"Row": 7, "University": 20, "Unit": 30, "Part of": 26, "Web page": 30, "Text from the page": 60, Q1: 17,
          Q1_QUOTE: 34, "Wikidata name": 26, "Wikidata description": 24, "Wikidata link": 24, Q2: 18, Q3: 18,
          Q3_LINK: 26, NOTES: 28, MINUTES: 10}


def write_xlsx(path: Path, sheet: List[dict], text: str) -> None:
    """Two tabs: Instructions, and Sheet with a dropdown in every answer cell."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ins = wb.active
    ins.title = "Instructions"
    ws = wb.create_sheet("Sheet")
    ins.column_dimensions["A"].width = 110
    for n, line in enumerate(instruction_lines(text), 1):
        c = ins.cell(n, 1, line.lstrip("# "))
        c.data_type = "s"
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if line.startswith("#"):
            c.font = Font(bold=True, size=16 if line.startswith("# ") else 13)
    blue, gray, yellow = (PatternFill("solid", fgColor=x) for x in ("1F4E78", "EDEDED", "FFF9E5"))
    top = Alignment(wrap_text=True, vertical="top")
    for k, name in enumerate(SHEET_COLUMNS, 1):
        c = ws.cell(1, k, name)
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), blue, Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(k)].width = WIDTHS[name]
    lists = {}
    for name, options in CHOICES.items():
        dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True, showErrorMessage=True,
                            errorTitle="Please choose from the list", error="Choose one: " + ", ".join(options))
        ws.add_data_validation(dv)
        lists[name] = dv
    number = DataValidation(type="decimal", operator="between", formula1="0", formula2="120", allow_blank=True,
                            showErrorMessage=True, errorTitle="A number, please", error="Write the minutes as a number.")
    ws.add_data_validation(number)
    for n, row in enumerate(sheet, 2):
        for k, name in enumerate(SHEET_COLUMNS, 1):
            c = ws.cell(n, k, row[name] or None)
            if row[name]:
                c.data_type = "s"                      # text from the web is never a formula
            c.alignment = top
            answer = name in TO_FILL and row[name] != SKIP
            c.fill = yellow if answer else gray
            if answer and name in lists:
                lists[name].add(c)
            if name == MINUTES:
                number.add(c)
            if name in ("Web page", "Wikidata link") and row[name].startswith(("http://", "https://")):
                c.hyperlink, c.font = row[name], Font(color="0563C1", underline="single")
        ws.row_dimensions[n].height = 150
    ws.freeze_panes = "D2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def instruction_lines(text: str) -> List[str]:
    """The markdown instructions as one line per paragraph, heading, or list item. Pure."""
    out: List[str] = []
    for raw in text.splitlines():
        s = raw.strip().replace("**", "").replace("`", "")
        starts = re.match(r"(#|- |\d+\. )", s)
        if not s:
            out.append("")
        elif starts or not out or not out[-1] or out[-1].startswith("#"):
            out.append(("    " if raw.startswith("   ") else "") + s)
        else:
            out[-1] += " " + s
    return out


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


FOR_ANNOTATORS = [
    ("annotation_sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("annotation_sheet.csv", "text/csv"), ("INSTRUCTIONS.md", "text/markdown")]
UPLOADS = FOR_ANNOTATORS + [("internal/pilot_meta.json", "application/json"),
                            ("internal/answers_internal.csv", "text/csv")]


def upload(out: Path, bucket, revision: str = "") -> List[str]:
    """Every file goes up with if_generation_match=0. First check that none is there: a
    second run never overwrites the first, and never leaves half a set. A revision (r2)
    goes to its own folder in v3/."""
    if revision and not re.fullmatch(r"r\d+", revision):
        raise SystemExit(f"a revision looks like r2, not {revision!r}. Nothing was uploaded.")
    folder = f"{BUCKET_DIR}/{revision}" if revision else BUCKET_DIR
    there = [n for n, _ in UPLOADS if bucket.blob(f"{folder}/{n}").exists()]
    if there:
        raise SystemExit(f"gs://{bucket.name}/{folder}/ already has {', '.join(there)}. Nothing was uploaded.")
    done = []
    for name, ctype in UPLOADS:
        bucket.blob(f"{folder}/{name}").upload_from_filename(str(out / name), content_type=ctype, if_generation_match=0)
        done.append(f"gs://{bucket.name}/{folder}/{name}")
    bucket.blob(f"{folder}/internal/annotation_pilot_v3.py").upload_from_filename(
        __file__, content_type="text/x-python", if_generation_match=0)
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
        problems = check(sample, nc, nu, cap=100, n_item=0, n_plant=0)
    else:
        sample = draw(rows, seed)
        problems = check(sample)
        if problems:
            raise SystemExit("the sample breaks a rule: " + "; ".join(problems))
    pages = pages_fn([r["evidence_id"] for r in sample])
    wd = labels_fn([r["shown_qid"] for r in sample], out / "internal")
    sheet, internal = sheets(sample, pages, wd)
    text = TEMPLATE.read_text(encoding="utf-8")
    write_csv(out / "annotation_sheet.csv", sheet, SHEET_COLUMNS)
    write_xlsx(out / "annotation_sheet.xlsx", sheet, text)
    write_csv(out / "internal" / "answers_internal.csv", internal, INTERNAL_COLUMNS)
    (out / "INSTRUCTIONS.md").write_text(text, encoding="utf-8")
    meta = {"seed": seed, "test": test, "definitions": DEFINITIONS, "changes": CHANGES, "files": files,
            "proposals": str(proposals_csv),
            "sizes": dict(Counter(r["stratum"] for r in sample)),
            "cap_per_university": None if test else CAP, "confident_cap_per_university": None if test else CONF_CAP,
            "pool": {f"{u} {s}": n for (u, s), n in sorted(avail.items())},
            "per_university": dict(sorted(Counter(r["university_qid"] for r in sample).items())),
            "pipeline_answer": dict(Counter(r["pipeline_answer"] for r in sample)),
            "pipeline_answer_by_stratum": {f"{s} {a}": n for (s, a), n in sorted(
                Counter((r["stratum"], r["pipeline_answer"]) for r in sample).items())},
            "rows_with_item_per_group": None if test else ITEM_ROWS, "shown_item_origin": dict(Counter(r["shown_item_origin"] for r in sample)),
            "planted_kind": dict(Counter(r["planted_kind"] for r in sample if r["planted_kind"])),
            "problems": problems,
            "method": __doc__.split("Draw (")[1].split("Inputs:")[0].strip()}
    (out / "internal" / "pilot_meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def main(argv=None) -> None:
    from wikidata_discover import config
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", help="hierarchy files: gs:// URIs or local paths")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--proposals", default=str(RESULTS / "review_proposals" / "proposals.csv"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--test", action="store_true", help="any number of universities, no cap, never uploads")
    ap.add_argument("--upload", action="store_true", help="copy to gs://academiabot/annotation_pilot/v3/")
    ap.add_argument("--revision", default="", help="upload to v3/<revision>/, such as r2")
    a = ap.parse_args(argv)
    if a.test and a.upload:
        raise SystemExit("--test never uploads. Nothing was run.")
    out = Path(a.out) if a.out else (TEST_OUT if a.test else OUT)
    meta = build(a.files, a.seed, out, Path(a.proposals), a.test)
    config.console.print(json.dumps({k: meta[k] for k in ("sizes", "per_university", "pipeline_answer_by_stratum", "planted_kind",
                                                          "problems")}, indent=1))
    if a.upload:
        from google.cloud import storage
        for u in upload(out, storage.Client(project=config.GCP_PROJECT).bucket("academiabot"), a.revision):
            config.console.print(f"uploaded {u}")
    config.console.print(f"Wrote {out}. Nothing was written to Wikidata.")


if __name__ == "__main__":
    main()
