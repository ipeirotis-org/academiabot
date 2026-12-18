"""Pilot 3 screening test (Anya, 2026-12-18): 10 rows, 5 of them gold rows with a known answer. A
worker passes with 4 or more of the 5 gold answers right.

The rows look like the rows of the main sheet (same columns, same instructions). None of their units is
one of the 118 rows of revision r4, so the screening shows no answer of the main sheet. Gold rows, one
graded question each:

- q1_yes: the saved page names the unit, and the parent within the same short excerpt. Expected Q1 yes.
- q1_no: a sibling school shown as the parent (as r4's q1_sibling_parent). Expected Q1 no.
- q2_yes: a linked unit whose Wikidata label, without the university's name, is the unit's name.
  Expected Q2 yes.
- q2_no: a plain-labelled department item of another university (as r4's q2). Expected Q2 no.
- q3_found: an A1 college or school with an item, shown as new (as r4). Expected Q3 found, with the QID.

The other 5 rows are ordinary confident rows (page loads and names the unit), not graded.

The key (internal/screening_key.csv) has a blank `confirmed_by` column. A person checks each gold row
by hand and writes a name there; `score` refuses to run until all 5 are confirmed.

Read only: saved pages (BigQuery evidence and the bucket), A1 pages (fetched now), and labels and
searches by SPARQL. No AI call. No Wikidata write. Nothing is uploaded.

  python -m wikidata_discover.annotation_screening build FILE... --r4 DIR --a1-labels CSV --seed 20261219
  python -m wikidata_discover.annotation_screening score --key KEY.csv --answers answers.jsonl [--out DIR]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from wikidata_discover import annotation_pilot_r4 as R4
from wikidata_discover import annotation_pilot_v3 as V

OUT = V.RESULTS / "annotation_screening"
GOLD = ("q1_yes", "q1_no", "q2_yes", "q2_no", "q3_found")
OTHER_ROWS = 5
PASS_MARK = 4
KEY_COLUMNS = ["item_id", "gold", "graded_question", "expected_answer", "expected_qid", "university_qid",
               "node_id", "unit_name", "shown_parent", "shown_qid", "source_url", "why", "confirmed_by"]
ANSWER_FIELD = {"1": "q1", "2": "q2", "3": "q3"}


# ── choices (pure) ───────────────────────────────────────────────────────

def parent_in_excerpt(text: str, unit: str, parent: str) -> bool:
    """True when the short excerpt around the unit's name also names the parent. Pure."""
    ex = V.excerpt(text or "", unit)
    return bool(ex) and R4.mentions(ex, parent)


def same_name_label(label: str, unit: str, university: str) -> bool:
    """True when the item label, without the university's name, is the unit's name. Pure."""
    rest = re.sub(re.escape(university or ""), " ", label or "", flags=re.I) if university else (label or "")
    return bool(R4.core(rest)) and R4.core(rest) == R4.core(unit)


def gold_row(r: dict, gold: str) -> dict:
    """A gold candidate as a sample row with its key fields. Pure."""
    q = gold[1]
    row = {**r, "gold": gold, "graded_question": q, "expected_qid": ""}
    if gold == "q1_yes":
        row.update(proposed_parent=r["true_parent"], shown_qid=r.get("pipeline_qid") or "", expected_answer="yes",
                   why=f"the page excerpt names {r['unit_name']!r} and {r['true_parent']!r}")
    elif gold == "q1_no":
        row.update(proposed_parent=r["shown_parent"], shown_qid=r.get("pipeline_qid") or "", expected_answer="no",
                   why=f"true parent {r['true_parent']!r}; shown {r['shown_parent']!r}")
    elif gold == "q2_yes":
        row.update(shown_qid=r["pipeline_qid"], expected_answer="yes",
                   why=f"linked on Wikidata (P749 to its parent); label {r['item_label']!r}")
    elif gold == "q2_no":
        row.update(expected_answer="no", why=r.get("plant_source", ""))
    else:
        row.update(shown_qid="", expected_answer="found", expected_qid=r["expected_qid"],
                   why=f"A1 reviewed label {r['expected_qid']}")
    return row


def assemble(rows: List[dict], seed: int) -> List[dict]:
    """Shuffle and number S01..S10. Pure."""
    rows = sorted(rows, key=lambda r: (r.get("gold", ""), r["university_qid"], r["node_id"]))
    random.Random(seed).shuffle(rows)
    return [{**r, "item_id": f"S{i:02d}"} for i, r in enumerate(rows, 1)]


def check(rows: List[dict], r4_units: set) -> List[str]:
    p = []
    c = Counter(r.get("gold", "") for r in rows)
    for g in GOLD:
        if c[g] != 1:
            p.append(f"{c[g]} {g} rows, expected 1")
    if c[""] != OTHER_ROWS:
        p.append(f"{c['']} other rows, expected {OTHER_ROWS}")
    units = [(r["university_qid"], r["node_id"]) for r in rows]
    if len(set(units)) != len(units):
        p.append("a unit is in the screening twice")
    if set(units) & r4_units:
        p.append("a screening unit is also a row of r4")
    return p


# ── scoring (pure) ───────────────────────────────────────────────────────

def norm_answer(v: str) -> str:
    return " ".join((v or "").strip().lower().split())


def qid_of(link: str) -> str:
    m = re.search(r"\b(Q\d+)\b", link or "")
    return m.group(1) if m else ""


def is_right(key: dict, answer: dict) -> bool:
    """One gold answer against the key. Q3 found also needs the expected QID. Pure."""
    got = norm_answer(answer.get(ANSWER_FIELD[key["graded_question"]], ""))
    if got != key["expected_answer"]:
        return False
    if key["expected_qid"]:
        return qid_of(answer.get("q3_link", "")) == key["expected_qid"]
    return True


def score(key: List[dict], answers: List[dict]) -> List[dict]:
    """One row per worker session: gold answered, right, passed. The latest answer per row counts. Pure."""
    unconfirmed = [k["item_id"] for k in key if k.get("gold") and not (k.get("confirmed_by") or "").strip()]
    if unconfirmed:
        raise SystemExit(f"gold rows not confirmed by a person: {', '.join(unconfirmed)}. Nothing was scored.")
    gold = {k["item_id"]: k for k in key if k.get("gold")}
    latest: Dict[Tuple[str, str], dict] = {}
    workers: Dict[str, dict] = {}
    for a in sorted(answers, key=lambda a: a.get("answered_at", "")):
        if a.get("task") != "screening":
            continue
        latest[(a["session"], a["row"])] = a
        workers[a["session"]] = a
    out = []
    for s, w in sorted(workers.items()):
        right = [k for k in gold if (s, k) in latest and is_right(gold[k], latest[(s, k)])]
        answered = sum((s, k) in latest for k in gold)
        out.append({"session": s, "worker": w.get("worker", ""), "source": w.get("source", ""),
                    "study_id": w.get("study_id", ""), "gold_answered": answered, "gold_right": len(right),
                    "right_rows": ";".join(sorted(right)),
                    "passed": "yes" if len(right) >= PASS_MARK else "no",
                    "complete": "yes" if answered == len(gold) else "no"})
    return out


# ── build (I/O) ──────────────────────────────────────────────────────────

def build(files: List[str], r4: Path, proposals: Path, a1_csv: Path, seed: int, out: Path,
          load=None, pages_fn=None, labels_fn=None, fetch_fn=None, items_fn=None) -> dict:
    from wikidata_discover.review_proposals import load_json, read_csv
    load = load or load_json
    pages_fn, labels_fn = pages_fn or V.saved_pages, labels_fn or V.wikidata_labels
    fetch_fn, items_fn = fetch_fn or R4.fetch_pages, items_fn or R4.same_name_items
    if not a1_csv.is_file():
        raise SystemExit(f"{a1_csv} is not a file (the A1 labels). Nothing was built.")
    r4_key = read_csv(r4 / "internal" / "answers_internal.csv")
    if len(r4_key) != 118:
        raise SystemExit(f"{r4} has {len(r4_key)} rows, not the 118 of r4. Nothing was built.")
    r4_units = {(k["university_qid"], k["node_id"]) for k in r4_key}
    docs = [load(f) for f in files]
    free = [r for d in docs for r in V.pool(d, read_csv(proposals)) if (r["university_qid"], r["node_id"]) not in r4_units]
    rng = random.Random(seed)
    taken, totals = set(r4_units), Counter()
    picked: List[dict] = []
    nodes = {(d["university_qid"], n["node_id"]): n for d in docs for n in d["nodes"]}

    c1 = R4.q1_candidates(docs, free)
    pages = pages_fn([r["evidence_id"] for r in c1])
    def page_ok(r):
        p = pages.get(r["evidence_id"]) or {}
        return p.get("outcome") in (None, "", "ok") and R4.mentions(p.get("text") or "", r["unit_name"])
    yes = R4.take(c1, 1, rng, lambda r: r if page_ok(r) and parent_in_excerpt(
        (pages.get(r["evidence_id"]) or {}).get("text"), r["unit_name"], r["true_parent"]) else None, taken, totals=totals)
    def ok_no(r):
        t = (pages.get(r["evidence_id"]) or {}).get("text") or ""
        if not (page_ok(r) and R4.mentions(t, r["true_parent"])):
            return None
        sibs = [s for s in r["siblings"] if not R4.mentions(t, s)]
        return {**r, "shown_parent": rng.choice(sibs)} if sibs else None
    no = R4.take(c1, 1, rng, ok_no, taken, totals=totals)
    picked += [gold_row(r, "q1_yes") for r in yes] + [gold_row(r, "q1_no") for r in no]

    linked = [r for r in free if r["stratum"] == "confident" and r.get("pipeline_qid")
              and nodes[(r["university_qid"], r["node_id"])].get("alignment") == "linked"]
    labels = {}
    for i in range(0, len(linked), 50):
        labels.update(labels_fn([r["pipeline_qid"] for r in linked[i:i + 50]], out / "internal" / "labels" / str(i)))
    pages.update(pages_fn([r["evidence_id"] for r in linked]))
    def ok_q2y(r):
        label = (labels.get(r["pipeline_qid"]) or ("", ""))[0]
        if not page_ok(r) or not same_name_label(label, r["unit_name"], r["university_label"]):
            return None
        return {**r, "item_label": label}
    q2y = R4.take(linked, 1, rng, ok_q2y, taken, totals=totals)
    picked += [gold_row(r, "q2_yes") for r in q2y]

    cores = sorted({R4.core(r["unit_name"]) for r in free if r["stratum"] == "confident" and 2 < len(R4.core(r["unit_name"])) < 60})
    items = items_fn(cores, out / "internal" / "q2_items")
    r4_shown = {k["shown_qid"] for k in r4_key if k.get("shown_qid")}
    c2 = [r for r in R4.q2_candidates(docs, free, items) if r["shown_qid"] not in r4_shown]
    pages.update(pages_fn([r["evidence_id"] for r in c2]))
    q2n = R4.take(c2, 1, rng, lambda r: r if page_ok(r) else None, taken, totals=totals)
    picked += [gold_row(r, "q2_no") for r in q2n]

    r4_a1 = {k["node_id"] for k in r4_key if k.get("planted_kind") == "q3_known_item_shown_new"}
    a1 = [r for r in R4.q3_a1(read_csv(a1_csv), {d["university_qid"] for d in docs}) if r["node_id"] not in r4_a1]
    a1_labels = labels_fn([r["expected_qid"] for r in a1], out / "internal" / "a1_labels")
    a1 = [r for r in a1 if (a1_labels.get(r["expected_qid"]) or ("", ""))[0]]
    rng.shuffle(a1)
    a1_pages = fetch_fn([r["source_url"] for r in a1][:15], out / "internal")
    q3 = next((r for r in a1 if (a1_pages.get(r["source_url"]) or {}).get("outcome") == "ok"
               and R4.mentions((a1_pages.get(r["source_url"]) or {}).get("text") or "", r["unit_name"])), None)
    if q3:
        g = gold_row(q3, "q3_found")
        g["evidence_id"] = "a1:" + q3["source_url"]
        pages[g["evidence_id"]] = a1_pages[q3["source_url"]]
        picked.append(g)
        taken.add((q3["university_qid"], q3["node_id"]))

    plain = [r for r in free if r["stratum"] == "confident"]
    pages.update(pages_fn([r["evidence_id"] for r in plain]))
    others = R4.take(plain, OTHER_ROWS, rng, lambda r: r if page_ok(r) else None, taken, per_uni=1, totals=totals)
    picked += [{**r, "gold": "", "shown_qid": r.get("pipeline_qid") or ""} for r in others]

    rows = assemble(picked, seed)
    problems = check(rows, r4_units)
    wd = labels_fn([r["shown_qid"] for r in rows if r.get("shown_qid")], out / "internal" / "shown_labels")
    sheet, _ = V.sheets(rows, pages, wd)
    text = V.TEMPLATE.read_text(encoding="utf-8").replace("You will check 100 rows.", f"You will check {len(sheet)} rows.")
    V.write_csv(out / "annotation_sheet.csv", sheet, V.SHEET_COLUMNS)
    V.write_xlsx(out / "annotation_sheet.xlsx", sheet, text)
    (out / "INSTRUCTIONS.md").write_text(text, encoding="utf-8")
    V.write_csv(out / "internal" / "screening_key.csv", [{**r, "shown_parent": r.get("proposed_parent", "")} for r in rows],
                KEY_COLUMNS)
    meta = {"seed": seed, "rows": len(rows), "gold": dict(Counter(r["gold"] for r in rows if r["gold"])),
            "pass_mark": f"{PASS_MARK} of {len(GOLD)}", "problems": problems, "files": files, "r4": str(r4)}
    (out / "internal" / "screening_meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def read_jsonl(path: Path) -> List[dict]:
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main(argv=None) -> None:
    from wikidata_discover import config
    from wikidata_discover.review_proposals import read_csv
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("files", nargs="+")
    b.add_argument("--r4", required=True, help="the r4 folder (internal/answers_internal.csv)")
    b.add_argument("--a1-labels", required=True)
    b.add_argument("--proposals", default=str(V.RESULTS / "review_proposals" / "proposals.csv"))
    b.add_argument("--seed", type=int, required=True)
    b.add_argument("--out", default=str(OUT))
    s = sub.add_parser("score")
    s.add_argument("--key", required=True)
    s.add_argument("--answers", required=True, help="answers.jsonl from the form")
    s.add_argument("--out", default=None, help="write screening_scores.csv here")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        if len(a.files) != 12:
            raise SystemExit(f"the screening needs the 12 final files; got {len(a.files)}. Nothing was built.")
        meta = build(a.files, Path(a.r4), Path(a.proposals), Path(a.a1_labels), a.seed, Path(a.out))
        config.console.print(json.dumps({k: meta[k] for k in ("rows", "gold", "pass_mark", "problems")}, indent=1))
        if meta["problems"]:
            raise SystemExit("the screening breaks a rule: " + "; ".join(meta["problems"]))
        config.console.print(f"Wrote {a.out}. Confirm each gold row in internal/screening_key.csv (confirmed_by). "
                             "Nothing was uploaded.")
        return
    rows = score(read_csv(Path(a.key)), read_jsonl(Path(a.answers)))
    cols = ["session", "worker", "source", "study_id", "gold_answered", "gold_right", "right_rows", "passed", "complete"]
    if a.out:
        V.write_csv(Path(a.out) / "screening_scores.csv", rows, cols)
    for r in rows:
        config.console.print(f"{r['worker']:30} {r['gold_right']} of {len(GOLD)} right  passed {r['passed']}  complete {r['complete']}")
    config.console.print(f"{sum(r['passed'] == 'yes' for r in rows)} of {len(rows)} passed (pass mark {PASS_MARK} of {len(GOLD)}).")


if __name__ == "__main__":
    main()
