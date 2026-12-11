"""Qualification test for paid annotators (Time Etc, later Prolific): 12 rows with known answers.

Each worker answers this short sheet before the main annotation sheet (pilot v3, revision r2,
gs://academiabot/annotation_pilot/v3/r2/). The sheet has the same columns, dropdowns, and rules as
that pilot. The rows are real units of the 12 week 8 hierarchy files, never one of the 100 pilot
rows. Ten answers are known by construction, because the test changes a real row on purpose:

- swap_parent (4 rows): "Part of" is another school of the same university. The saved page names
  the unit and its real parent, and never the school shown. Question 1 must be "no".
- other_university_item (2 rows): the Wikidata item shown is a unit with the same name at another
  of the 12 universities. Question 2 must be "no".
- university_item (1 row): the Wikidata item shown is the university itself. Question 2 must be "no".
- hidden_item (3 rows): the unit has a Wikidata item, but the row shows none. Question 3 must be
  "found", with a link to that item (or to a duplicate item that the hierarchy file lists).
- plain (2 rows): unchanged rows, so that not every row is a trap.

The other answers (Question 1 on rows whose parent was not changed, Question 2 or 3 on swapped and
plain rows) are the pipeline's answers. The key marks them "to confirm". A person checks them and
writes "confirmed" in the basis column, or corrects the expected answer. Only "constructed" answers
decide pass or fail; "confirmed" answers are reported next to them.

A lazy worker who answers yes, yes, and "not found" on every row gets 0 of the 10 constructed
answers right, because each constructed answer is the opposite of the easy answer.

Draw (one random.Random(seed)): each kind's candidates sorted by (university, node_id) and
shuffled; the first PREFETCH of each kind have their saved pages read; then the kinds are filled
in the order of KINDS, at most PER_UNIVERSITY rows from one university and each unit once. A
candidate is taken only when its saved page names the unit (and, for swap_parent, names the real
parent and none of the shown school's names). The 12 rows are shuffled and numbered T01 to T12.

  python -m wikidata_discover.eval.qualification build --seed 20261211 [--out DIR]
  python -m wikidata_discover.eval.qualification score KEY_DIR SHEET.xlsx [SHEET.csv ...]

build reads the 12 file names and the 100 pilot rows from --pilot (default: the r2 internal
folder), saved pages from BigQuery and the bucket, and English labels by one read-only SPARQL
query. No AI call, no upload, no Wikidata write. score reads only local files.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz

from wikidata_discover.eval.verifier import quote_on_page
from wikidata_discover.fetcher import name_in_text

RESULTS = Path(__file__).resolve().parents[1] / "results" / "qualification"
TEMPLATE = Path(__file__).resolve().parents[1] / "data" / "qualification_instructions.md"
PILOT = "gs://academiabot/annotation_pilot/v3/r2/internal"

# The sheet: the same columns, choices, and words as pilot v3 (annotation_pilot_v3.py in
# gs://academiabot/annotation_pilot/v3/r2/internal/), so the test trains the same task.
SKIP = "skip"
Q1, Q1_QUOTE = "Question 1: is the unit part of it?", "Question 1: words from the page"
Q2, Q3 = "Question 2: is the Wikidata item the same unit?", "Question 3: did you find it on Wikidata?"
Q3_LINK, NOTES, MINUTES = "Question 3: link", "Notes", "Minutes"
SHEET_COLUMNS = ["Row", "University", "Unit", "Part of", "Web page", "Text from the page", Q1, Q1_QUOTE,
                 "Wikidata name", "Wikidata description", "Wikidata link", Q2, Q3, Q3_LINK, NOTES, MINUTES]
CHOICES = {Q1: ["yes", "no", "unclear"], Q2: ["yes", "no", "unclear"], Q3: ["found", "not found", "unclear"]}
TO_FILL = [Q1, Q1_QUOTE, Q2, Q3, Q3_LINK, NOTES, MINUTES]
MAX_WORDS = 100

KINDS = [("swap_parent", 4), ("other_university_item", 2), ("university_item", 1), ("hidden_item", 3), ("plain", 2)]
PER_UNIVERSITY = 2
PREFETCH = 40
PASS_SHARE = 0.8
CONSTRUCTED, TO_CONFIRM, CONFIRMED = "constructed", "to confirm", "confirmed"
UNIT_TYPES = ("school", "department", "program", "campus")
KEY_COLUMNS = ["item_id", "kind", "university_qid", "university_label", "node_id", "run_id", "node_version",
               "unit_name", "shown_parent", "real_parent", "shown_qid", "real_qid", "accepted_qids",
               "evidence_id", "source_url", "q1_expected", "q1_basis", "q2_expected", "q2_basis",
               "q3_expected", "q3_basis", "why"]


# ── names (pure) ─────────────────────────────────────────────────────────

_PREFIX = re.compile(r"^(the |department |dept |school |college |division |program |programme |faculty |"
                     r"institute |of |in |for |and )+")


def _plain(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def without_university(name: str, university_label: str) -> str:
    """The name without the university's own name in it ("New York University Department of
    Chemistry" -> "Department of Chemistry"). Pure."""
    if not university_label:
        return (name or "").strip()
    out = re.sub(re.escape(university_label), " ", name or "", flags=re.I)
    return re.sub(r"\s+", " ", out).strip(" ,-:")


def core_name(name: str, university_label: str = "") -> str:
    """The distinctive words of a unit name: no university name, no punctuation, no leading
    "Department of", "School of", "College of", "Program in". Pure."""
    return _PREFIX.sub("", _plain(without_university(name, university_label))).strip()


def parent_forms(name: str, university_label: str) -> List[str]:
    """Every form of a parent's name that counts as naming it on a page: the full name, the name
    without the university, and its core ("Liberal Arts", "Law"). A page matches a form only as
    whole words (fetcher.name_in_text), so "Law" never matches "Lawrence". Pure."""
    forms = [name, without_university(name, university_label), core_name(name, university_label)]
    return [f for f in dict.fromkeys(f.strip() for f in forms) if len(f) >= 3]


_GENERIC = {"school", "college", "institute", "department", "division", "faculty", "center", "centre",
            "program", "programme", "academy", "conservatory"}
_SMALL = {"of", "for", "in", "and", "the", "at"}


def shown_forms(name: str, university_label: str) -> List[str]:
    """The forms of the school shown on a swap_parent row that the page must not name: the
    parent_forms, plus the words before its first generic word ("Gallatin" in "Gallatin School of
    Individualized Study", "Lyndon B Johnson"), the last of those words ("Schwarzman"), and the
    words after the generic word ("Public Affairs", "Computing"). Strict on purpose: a page that
    mentions any of them, even in a menu, gives the row up. Pure."""
    forms = parent_forms(name, university_label)
    ws = _plain(without_university(name, university_label)).split()
    cut = next((i for i, w in enumerate(ws) if w in _GENERIC), None)
    if cut:
        head = ws[:cut]
        forms += [" ".join(head)] + ([head[-1]] if len(head[-1]) >= 4 else [])
    if cut is not None:
        tail = ws[cut + 1:]
        while tail and tail[0] in _SMALL:
            tail = tail[1:]
        if tail:
            forms.append(" ".join(tail))
    return [f for f in dict.fromkeys(forms) if len(f) >= 3]


# ── the hierarchy file (pure) ───────────────────────────────────────────

def unit_evidence(n: dict) -> dict:
    return next((e for e in n.get("evidence") or [] if e.get("fact") == "unit"), {})


def by_id(doc: dict) -> Dict[str, dict]:
    return {n["node_id"]: n for n in doc.get("nodes") or []}


def clean_units(doc: dict, exclude: set) -> List[dict]:
    """The units a test row may use: a school, department, program, or campus with one parent,
    alignment linked, orphan, or new, a saved page (outcome ok) that names it, no "check" flag
    for a person, and not one of the pilot rows (exclude holds (university_qid, node_id)). Pure."""
    uq = doc["university_qid"]
    out = []
    for n in doc.get("nodes") or []:
        ev = unit_evidence(n)
        if (n.get("unit_type") in UNIT_TYPES and len(n.get("parent_ids") or []) == 1
                and n.get("alignment") in ("linked", "orphan", "new")
                and ev.get("outcome") == "ok" and ev.get("name_on_page") == "yes" and ev.get("evidence_id")
                and not any(str(f).startswith("check") for f in n.get("flags") or [])
                and (uq, n["node_id"]) not in exclude):
            out.append(n)
    return out


def item_label(n: dict) -> str:
    """The label of the unit's own Wikidata item, as alignment saw it; the node name for a unit
    that came from the Wikidata snapshot. Pure."""
    chosen = next((c for c in n.get("alignment_candidates") or [] if c.get("chosen") and c.get("qid") == n.get("qid")), {})
    if chosen.get("label"):
        return chosen["label"]
    return n["name"] if "snapshot" in (n.get("origin") or "") else ""


def candidates(docs: Sequence[dict], exclude: set) -> Dict[str, List[dict]]:
    """Every possible row of each kind, in a fixed order (university, node_id). A candidate is
    {kind, doc, node, real_parent, ...}: options (the other schools) for swap_parent, shown_qid for
    the two item kinds. select() picks the school to show. Pure."""
    out: Dict[str, List[dict]] = {k: [] for k, _ in KINDS}
    by_core: Dict[Tuple[str, str], List[Tuple[str, dict]]] = {}
    for d in docs:
        for n in d.get("nodes") or []:
            core = core_name(n.get("name") or "", d.get("university_label") or "")
            if n.get("qid") and n.get("unit_type") in UNIT_TYPES and len(core) >= 5:
                by_core.setdefault((n["unit_type"], core), []).append((d["university_qid"], n))
    for d in sorted(docs, key=lambda d: d["university_qid"]):
        uq, ul = d["university_qid"], d.get("university_label") or ""
        nodes = by_id(d)
        own_qids = {n.get("qid") for n in nodes.values() if n.get("qid")} | {uq}
        schools = sorted((n for n in nodes.values() if n.get("unit_type") == "school" and n.get("level") == 1),
                         key=lambda n: n["node_id"])
        for n in sorted(clean_units(d, exclude), key=lambda n: n["node_id"]):
            pid = n["parent_ids"][0]
            parent = nodes.get(pid)
            base = {"doc": d, "node": n, "real_parent": parent["name"] if parent else ul}
            out["plain"].append({**base, "kind": "plain"})
            if parent and parent.get("unit_type") == "school":
                pcore = core_name(parent["name"], ul)
                others = [s for s in schools if s["node_id"] != pid and core_name(s["name"], ul) != pcore
                          and s["node_id"] not in (n.get("parent_ids") or [])]
                if others:
                    out["swap_parent"].append({**base, "kind": "swap_parent", "options": others})
            if n.get("qid") and n.get("alignment") in ("linked", "orphan"):
                out["university_item"].append({**base, "kind": "university_item", "shown_qid": uq})
                core = core_name(n["name"], ul)
                twins = [m for u, m in by_core.get((n["unit_type"], core), [])
                         if u != uq and m.get("qid") and m["qid"] not in own_qids]
                if twins:
                    out["other_university_item"].append({**base, "kind": "other_university_item",
                                                         "shown_qid": sorted(m["qid"] for m in twins)[0]})
                label = item_label(n)
                if label and fuzz.token_set_ratio(core_name(label, ul), core) >= 90:
                    out["hidden_item"].append({**base, "kind": "hidden_item"})
    return out


# ── the draw (pure) ──────────────────────────────────────────────────────

def page_names(page: Optional[dict], name: str) -> bool:
    """True when the saved page is readable and names the unit. Pure."""
    if not page or page.get("outcome") not in (None, "", "ok") or not page.get("text"):
        return False
    if page["text"].strip().lower().startswith("just a moment"):
        return False
    return excerpt(page["text"], name) is not None


def swap_target(c: dict, page_text: str, rng: random.Random) -> Optional[dict]:
    """The school to show as the wrong parent: the page must name the real parent, and must not
    name any form of the school shown. None when no school fits. Pure apart from rng."""
    ul = c["doc"].get("university_label") or ""
    real_forms = [f for f in parent_forms(c["real_parent"], ul) if f != core_name(c["real_parent"], ul)]
    if not any(name_in_text(f, page_text) for f in real_forms):
        return None
    fits = [s for s in c["options"] if not any(name_in_text(f, page_text) for f in shown_forms(s["name"], ul))]
    return rng.choice(fits) if fits else None


def order(cands: Dict[str, List[dict]], rng: random.Random) -> Dict[str, List[dict]]:
    """Each kind's candidates shuffled with the one rng, in the order of KINDS. Pure apart from rng."""
    out = {}
    for kind, _ in KINDS:
        lst = list(cands.get(kind) or [])
        rng.shuffle(lst)
        out[kind] = lst
    return out


def select(ordered: Dict[str, List[dict]], pages: Dict[str, dict], rng: random.Random,
           kinds: Sequence[Tuple[str, int]] = tuple(KINDS), per_university: int = PER_UNIVERSITY) -> List[dict]:
    """Fill each kind in order from its shuffled candidates. Raises ValueError when a kind cannot
    be filled. Pure apart from rng."""
    used, per_uni, picked = set(), Counter(), []
    for kind, want in kinds:
        got = 0
        for c in ordered.get(kind) or []:
            if got == want:
                break
            n, uq = c["node"], c["doc"]["university_qid"]
            if (uq, n["node_id"]) in used or per_uni[uq] >= per_university:
                continue
            page = pages.get(unit_evidence(n)["evidence_id"])
            if not page_names(page, n["name"]):
                continue
            row = dict(c)
            if kind == "swap_parent":
                target = swap_target(c, page["text"], rng)
                if target is None:
                    continue
                row["shown_parent"] = target["name"]
            used.add((uq, n["node_id"]))
            per_uni[uq] += 1
            picked.append(row)
            got += 1
        if got < want:
            raise ValueError(f"only {got} of {want} rows of kind {kind} fit the rules")
    return picked


# ── rows (pure) ──────────────────────────────────────────────────────────

def words(text: str) -> List[str]:
    return re.findall(r"\S+", text or "")


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower().replace("&", "and"))


def excerpt(text: str, name: str, max_words: int = MAX_WORDS) -> Optional[str]:
    """The passages that name the unit (a window of words around each of the first two mentions,
    at most max_words in all), or None when the text never names it. The same rule as pilot v3.
    Pure."""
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


def safe_cell(s: str) -> str:
    """Text from the web that a spreadsheet must not run as a formula or refuse. Pure."""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s or "")
    return " " + s if s.startswith(("=", "+", "-", "@", "\t", "\r")) else s


def rows(picked: List[dict], pages: Dict[str, dict], labels: Dict[str, Tuple[str, str]],
         rng: random.Random) -> Tuple[List[dict], List[dict]]:
    """(sheet rows, answer key rows), shuffled with rng and numbered T01 to T12. Pure apart from rng."""
    picked = list(picked)
    rng.shuffle(picked)
    sheet, key = [], []
    for i, c in enumerate(picked, 1):
        d, n, kind = c["doc"], c["node"], c["kind"]
        ev = unit_evidence(n)
        real_qid = n.get("qid") or ""
        shown_qid = c.get("shown_qid", "" if kind == "hidden_item" else real_qid)
        shown_parent = c.get("shown_parent", c["real_parent"])
        k = {"item_id": f"T{i:02d}", "kind": kind, "university_qid": d["university_qid"],
             "university_label": d.get("university_label") or "", "node_id": n["node_id"],
             "run_id": d.get("run_id") or n.get("run_id") or "", "node_version": n.get("node_version") or "",
             "unit_name": n["name"], "shown_parent": shown_parent, "real_parent": c["real_parent"],
             "shown_qid": shown_qid, "real_qid": real_qid, "accepted_qids": "",
             "evidence_id": ev["evidence_id"], "source_url": ev.get("url") or "",
             "q1_expected": "yes", "q1_basis": TO_CONFIRM, "q2_expected": "", "q2_basis": "",
             "q3_expected": "", "q3_basis": "", "why": ""}
        if kind == "swap_parent":
            k.update(q1_expected="no", q1_basis=CONSTRUCTED,
                     why=f"the page names the real parent {c['real_parent']!r} and never {shown_parent!r}")
        if shown_qid:
            constructed = kind in ("other_university_item", "university_item")
            k.update(q2_expected="no" if constructed else "yes", q2_basis=CONSTRUCTED if constructed else TO_CONFIRM)
            if kind == "university_item":
                k["why"] = "the item shown is the university itself"
            elif kind == "other_university_item":
                k["why"] = f"the item shown is the same-name unit of another university; the unit's own item is {real_qid}"
        else:
            constructed = kind == "hidden_item"
            accepted = [real_qid] + [q for q in n.get("wikidata_duplicates") or [] if isinstance(q, str)]
            k.update(q3_expected="found" if constructed else "not found", q3_basis=CONSTRUCTED if constructed else TO_CONFIRM,
                     accepted_qids=" ".join(q for q in accepted if q) if constructed else "")
            if constructed:
                k["why"] = f"the unit's item {real_qid} exists; the row hides it"
        label, desc = labels.get(shown_qid, ("", "")) if shown_qid else ("", "")
        row = {"Row": k["item_id"], "University": k["university_label"], "Unit": n["name"], "Part of": shown_parent,
               "Web page": k["source_url"], "Text from the page": excerpt(pages[ev["evidence_id"]]["text"], n["name"]) or "",
               "Wikidata name": (label or "[no English name on Wikidata]") if shown_qid else "",
               "Wikidata description": (desc or "[no description on Wikidata]") if shown_qid else "",
               "Wikidata link": f"https://www.wikidata.org/wiki/{shown_qid}" if shown_qid else "",
               **{col: "" for col in TO_FILL}}
        for col in ([Q3, Q3_LINK] if shown_qid else [Q2]):
            row[col] = SKIP
        sheet.append({col: safe_cell(v) for col, v in row.items()})
        key.append(k)
    return sheet, key


# ── scoring (pure) ───────────────────────────────────────────────────────

def answer(v) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip().lower()


def qids_in(link: str) -> List[str]:
    return re.findall(r"\bQ\d+\b", link or "", flags=re.I)


def minutes(v) -> Optional[float]:
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def score_sheet(sheet_rows: Sequence[dict], key_rows: Sequence[dict], page_texts: Dict[str, str],
                pass_share: float = PASS_SHARE) -> Tuple[List[dict], dict]:
    """(one row per scored question, summary) for one returned sheet. A constructed or confirmed
    answer is right when it equals the expected answer; Question 3 "found" is right only with a
    link to an accepted QID. Pass: at least pass_share of the constructed answers right. Pure."""
    by_row = {str(r.get("Row") or "").strip(): r for r in sheet_rows}
    out, flags = [], []
    blank = no_quote = off_page = fast = no_minutes = no_link = 0
    q1s, q2s, q3s = [], [], []
    for k in key_rows:
        r = by_row.get(k["item_id"], {})
        q1 = answer(r.get(Q1))
        q1s.append(q1)
        quote = str(r.get(Q1_QUOTE) or "").strip()
        if q1 in ("yes", "no") and not quote:
            no_quote += 1
        if quote and k["evidence_id"] in page_texts and not quote_on_page(quote, page_texts[k["evidence_id"]]):
            off_page += 1
        m = minutes(r.get(MINUTES))
        if m is None:
            no_minutes += 1
        elif m < 1:
            fast += 1
        questions = [("Question 1", q1, k["q1_expected"], k["q1_basis"], "")]
        if k.get("q2_expected"):
            q2 = answer(r.get(Q2))
            q2s.append(q2)
            questions.append(("Question 2", q2, k["q2_expected"], k["q2_basis"], ""))
        if k.get("q3_expected"):
            q3 = answer(r.get(Q3))
            q3s.append(q3)
            link = str(r.get(Q3_LINK) or "").strip()
            if q3 == "found" and not qids_in(link):
                no_link += 1
            questions.append(("Question 3", q3, k["q3_expected"], k["q3_basis"], link))
        for name, given, expected, basis, link in questions:
            if not given:
                blank += 1
            right = given == expected
            if name == "Question 3" and expected == "found":
                ok = {q.upper() for q in (k.get("accepted_qids") or "").split()}
                right = right and any(q.upper() in ok for q in qids_in(link))
            out.append({"item_id": k["item_id"], "kind": k["kind"], "question": name, "expected": expected,
                        "given": given, "link": link, "basis": basis, "right": "yes" if right else "no",
                        "counts": "yes" if basis in (CONSTRUCTED, CONFIRMED) else "no"})
    con = [o for o in out if o["basis"] == CONSTRUCTED]
    conf = [o for o in out if o["basis"] == CONFIRMED]
    need = math.ceil(pass_share * len(con)) if con else 0
    con_right = sum(o["right"] == "yes" for o in con)
    if q1s and all(a == "yes" for a in q1s) and all(a == "yes" for a in q2s) and all(a == "not found" for a in q3s):
        flags.append("every answer is the easy answer (yes, yes, not found)")
    elif len(q1s) > 1 and len(set(q1s)) == 1:
        flags.append(f"every Question 1 answer is {q1s[0] or 'blank'!r}")
    for n, text in ((blank, "answers are blank"), (no_quote, "yes or no answers to Question 1 have no quote"),
                    (off_page, "quotes are not on the saved page"), (no_link, "'found' answers have no Wikidata link"),
                    (fast, "rows took under 1 minute"), (no_minutes, "rows have no minutes")):
        if n:
            flags.append(f"{n} {text}")
    total_minutes = sum(m for m in (minutes(by_row.get(k["item_id"], {}).get(MINUTES)) for k in key_rows) if m)
    summary = {"rows": len(key_rows), "constructed_right": con_right, "constructed_total": len(con),
               "needed_to_pass": need, "passed": "yes" if con and con_right >= need else "no",
               "confirmed_right": sum(o["right"] == "yes" for o in conf), "confirmed_total": len(conf),
               "minutes": round(total_minutes, 1), "flags": "; ".join(flags)}
    return out, summary


# ── the Excel file ──────────────────────────────────────────────────────

WIDTHS = {"Row": 7, "University": 20, "Unit": 30, "Part of": 26, "Web page": 30, "Text from the page": 60, Q1: 17,
          Q1_QUOTE: 34, "Wikidata name": 26, "Wikidata description": 24, "Wikidata link": 24, Q2: 18, Q3: 18,
          Q3_LINK: 26, NOTES: 28, MINUTES: 10}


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


def write_xlsx(path: Path, sheet: List[dict], text: str) -> None:
    """Two tabs, as in pilot v3: Instructions, and Sheet with a dropdown in every answer cell."""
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
                c.data_type = "s"
            c.alignment = top
            fill = name in TO_FILL and row[name] != SKIP
            c.fill = yellow if fill else gray
            if fill and name in lists:
                lists[name].add(c)
            if name == MINUTES:
                number.add(c)
            if name in ("Web page", "Wikidata link") and str(row[name]).startswith(("http://", "https://")):
                c.hyperlink, c.font = row[name], Font(color="0563C1", underline="single")
        ws.row_dimensions[n].height = 150
    ws.freeze_panes = "D2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def read_sheet(path: Path) -> List[dict]:
    """The rows of a returned sheet: the tab "Sheet" of an .xlsx file, or a .csv file."""
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb["Sheet"] if "Sheet" in wb.sheetnames else wb.worksheets[-1]
        it = ws.iter_rows(values_only=True)
        head = [str(h).strip() if h is not None else "" for h in next(it)]
        out = [{h: ("" if v is None else v) for h, v in zip(head, r)} for r in it if any(v is not None for v in r)]
        wb.close()
        return out
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def read_csv(path: Path) -> List[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows_: Iterable[dict], columns: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows_)


# ── I/O ─────────────────────────────────────────────────────────────────

def read_text(uri: str) -> str:
    """A local file, or a gs:// object."""
    if uri.startswith("gs://"):
        from google.cloud import storage
        from wikidata_discover import config
        bucket, _, name = uri[5:].partition("/")
        return storage.Client(project=config.GCP_PROJECT).bucket(bucket).blob(name).download_as_text()
    return Path(uri).read_text(encoding="utf-8")


def pilot_inputs(pilot: str) -> Tuple[List[str], set]:
    """(the hierarchy files of the pilot, its (university_qid, node_id) rows) from the pilot's
    internal folder: pilot_meta.json and answers_internal.csv."""
    meta = json.loads(read_text(pilot.rstrip("/") + "/pilot_meta.json"))
    rows_ = list(csv.DictReader(read_text(pilot.rstrip("/") + "/answers_internal.csv").splitlines()))
    return list(meta["files"]), {(r["university_qid"], r["node_id"]) for r in rows_}


def saved_pages(evidence_ids: Sequence[str]) -> Dict[str, dict]:
    """{evidence_id: {text, outcome}} from the BigQuery evidence table and the bucket."""
    from google.cloud import bigquery, storage
    from wikidata_discover import config
    ids = sorted({e for e in evidence_ids if e})
    if not ids:
        return {}
    bq = bigquery.Client(project=config.GCP_PROJECT)
    q = (f"SELECT evidence_id, text_path, outcome FROM `{config.GCP_PROJECT}.{config.RUNLOG_DATASET}.evidence` "
         "WHERE evidence_id IN UNNEST(@ids)")
    found = bq.query(q, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ArrayQueryParameter("ids", "STRING", ids)])).result()
    gcs = storage.Client(project=config.GCP_PROJECT)
    out = {}
    for r in found:
        text = ""
        if r["text_path"]:
            bucket, _, name = r["text_path"].removeprefix("gs://").partition("/")
            text = gcs.bucket(bucket).blob(name).download_as_text()
        out[r["evidence_id"]] = {"text": text, "outcome": r["outcome"]}
    return out


def wikidata_labels(qids: Sequence[str], folder: Path) -> Dict[str, Tuple[str, str]]:
    """English label and description of each QID: one read-only query, saved with its answer."""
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


def build(seed: int, out: Path, pilot: str = PILOT, files: Optional[List[str]] = None,
          load: Callable[[str], dict] = lambda u: json.loads(read_text(u)),
          pilot_fn: Callable = pilot_inputs, pages_fn: Callable = saved_pages,
          labels_fn: Callable = wikidata_labels, template: Path = TEMPLATE,
          kinds: Sequence[Tuple[str, int]] = tuple(KINDS), per_university: int = PER_UNIVERSITY) -> dict:
    """Write test_sheet.xlsx, test_sheet.csv, INSTRUCTIONS.md, and internal/ (answer_key.csv,
    meta.json, the saved page texts, the label query) to out."""
    pilot_files, exclude = pilot_fn(pilot)
    files = files or pilot_files
    docs = [load(f) for f in files]
    rng = random.Random(seed)
    ordered = order(candidates(docs, exclude), rng)
    ids = [unit_evidence(c["node"])["evidence_id"] for lst in ordered.values() for c in lst[:PREFETCH]]
    pages = pages_fn(ids)
    try:
        picked = select(ordered, pages, rng, kinds, per_university)
    except ValueError as e:
        raise SystemExit(f"{e}. Nothing was written.")
    labels = labels_fn([c.get("shown_qid") or c["node"].get("qid") or "" for c in picked if c["kind"] != "hidden_item"],
                       out / "internal")
    sheet, key = rows(picked, pages, labels, rng)
    text = template.read_text(encoding="utf-8")
    write_csv(out / "test_sheet.csv", sheet, SHEET_COLUMNS)
    write_xlsx(out / "test_sheet.xlsx", sheet, text)
    (out / "INSTRUCTIONS.md").write_text(text, encoding="utf-8")
    write_csv(out / "internal" / "answer_key.csv", key, KEY_COLUMNS)
    for k in key:
        p = out / "internal" / "pages" / f"{k['evidence_id']}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(pages[k["evidence_id"]]["text"], encoding="utf-8")
    meta = {"seed": seed, "pilot": pilot, "files": files, "pilot_rows_excluded": len(exclude),
            "kinds": dict(kinds), "per_university": per_university, "prefetch": PREFETCH, "pass_share": PASS_SHARE,
            "candidates": {k: len(v) for k, v in ordered.items()},
            "rows_per_university": dict(sorted(Counter(k["university_qid"] for k in key).items())),
            "constructed_answers": sum(k[f"q{i}_basis"] == CONSTRUCTED for k in key for i in (1, 2, 3)),
            "method": __doc__.split("Draw (")[1].split("  python")[0].strip()}
    (out / "internal" / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def score(key_dir: Path, sheets: Sequence[Path], out: Path) -> List[dict]:
    """Score each returned sheet against key_dir/internal/answer_key.csv. Writes
    <sheet name>_answers.csv per sheet and summary.csv to out."""
    key = read_csv(key_dir / "internal" / "answer_key.csv")
    texts = {}
    for k in key:
        p = key_dir / "internal" / "pages" / f"{k['evidence_id']}.txt"
        if p.exists():
            texts[k["evidence_id"]] = p.read_text(encoding="utf-8")
    summaries = []
    for s in sheets:
        answers, summary = score_sheet(read_sheet(s), key, texts)
        write_csv(out / f"{s.stem}_answers.csv", answers,
                  ["item_id", "kind", "question", "expected", "given", "link", "basis", "right", "counts"])
        summaries.append({"sheet": s.name, **summary})
    write_csv(out / "summary.csv", summaries, ["sheet", "rows", "constructed_right", "constructed_total",
                                               "needed_to_pass", "passed", "confirmed_right", "confirmed_total",
                                               "minutes", "flags"])
    return summaries


def main(argv=None) -> None:
    from wikidata_discover import config
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write the 12-row test sheet and its answer key")
    b.add_argument("--seed", type=int, required=True)
    b.add_argument("--pilot", default=PILOT, help="the pilot's internal folder (pilot_meta.json, answers_internal.csv)")
    b.add_argument("--out", default=None, help="default: results/qualification/seed-<seed>")
    b.add_argument("files", nargs="*", help="hierarchy files; default: the files of the pilot")
    s = sub.add_parser("score", help="score returned sheets against a key folder")
    s.add_argument("key_dir")
    s.add_argument("sheets", nargs="+", help=".xlsx or .csv files")
    s.add_argument("--out", default=None, help="default: KEY_DIR/scores")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        out = Path(a.out) if a.out else RESULTS / f"seed-{a.seed}"
        if (out / "internal" / "answer_key.csv").exists():
            raise SystemExit(f"{out} already has a test. Use another --out. Nothing was written.")
        meta = build(a.seed, out, a.pilot, a.files or None)
        config.console.print(json.dumps({k: meta[k] for k in ("candidates", "rows_per_university",
                                                              "constructed_answers")}, indent=1))
        config.console.print(f"Wrote {out}. A person must check internal/answer_key.csv before the sheet goes out. "
                             "Nothing was uploaded or written to Wikidata.")
    else:
        key_dir = Path(a.key_dir)
        out = Path(a.out) if a.out else key_dir / "scores"
        for r in score(key_dir, [Path(x) for x in a.sheets], out):
            config.console.print(f"{r['sheet']}: passed {r['passed']} ({r['constructed_right']} of "
                                 f"{r['constructed_total']} known answers right, {r['needed_to_pass']} needed). "
                                 f"Flags: {r['flags'] or 'none'}")
        config.console.print(f"Wrote {out}.")


if __name__ == "__main__":
    main()
