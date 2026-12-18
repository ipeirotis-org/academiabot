"""Pilot 3 web form (Anya, 2026-12-18): one row per screen for Prolific and Time Etc annotators.

Nothing here is public. `serve` binds 127.0.0.1. A Cloud Run deploy waits on Panos (two permissions:
public access, and the form's own service account).

What the form does:

- A worker opens a link with Prolific's PROLIFIC_PID, STUDY_ID and SESSION_ID (24 hex characters each),
  or with `annotator=<id>` (Time Etc). A link without them is refused. The same worker, task and batch
  resume the same session.
- `task=screening` shows the 10 screening rows. `task=main&batch=K` shows batch K of the main sheet: the
  rows in sheet order, cut into batches of FORM_BATCH_SIZE (default 12; workers per row wait on Panos's
  budget).
- One row per screen, forward only. Question 1 on every row, then Question 2 (the row has a Wikidata
  item) or Question 3 (it has none), as in the sheet. The time per row is measured by the server (from
  the first time the row was shown to the answer) and, as `visible_seconds`, by the page (time the tab
  was visible).
- At the end the page shows the completion code (FORM_CODE_SCREENING, FORM_CODE_MAIN; never in git).
  A Prolific worker also gets the Prolific completion link.

What it never does: load an answer key (it reads only the public columns of annotation_sheet.csv; the
screening is scored offline by `annotation_screening score`), store an IP address or browser data, or
change a saved answer (records are only added; the latest answer for a row counts).

Storage: FORM_DATA (local folder, JSONL files) or FORM_BUCKET (one object per record under
`annotation_form/<kind>/`, written with if_generation_match=0). `export` writes the Excel backup.

  python -m wikidata_discover.annotation_form serve --screening DIR --main DIR --data DIR [--port 8080]
  python -m wikidata_discover.annotation_form export --data DIR --out answers.xlsx
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

FORM_VERSION = "2026-12-18"
PUBLIC_COLUMNS = ["Row", "University", "Unit", "Part of", "Web page", "Text from the page",
                  "Wikidata name", "Wikidata description", "Wikidata link"]
HEX24 = re.compile(r"^[0-9a-f]{24}$")
ANNOTATOR = re.compile(r"^[A-Za-z0-9_-]{2,40}$")
WIKIDATA_LINK = re.compile(r"^https://(www\.|m\.)?wikidata\.org/wiki/Q[1-9]\d*$")
CHOICES = {"q1": ("yes", "no", "unclear"), "q2": ("yes", "no", "unclear"), "q3": ("found", "not found", "unclear")}
MAX_TEXT = {"q1_words": 1000, "q3_link": 200, "notes": 2000}
PROLIFIC_DONE = "https://app.prolific.com/submissions/complete?cc="
ANSWER_COLUMNS = ["task", "batch", "session", "source", "worker", "study_id", "prolific_session_id", "row",
                  "q1", "q1_words", "q2", "q3", "q3_link", "notes", "seconds", "visible_seconds",
                  "shown_at", "answered_at", "form_version"]
# Lines of the sheet instructions that do not apply to the form.
SHEET_ONLY = re.compile(r"annotation_sheet\.xlsx|your own copy|gray cells|\*\*Minutes\*\*|The last two columns", re.I)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ── items (pure) ─────────────────────────────────────────────────────────

def load_items(sheet_csv: Path) -> List[dict]:
    """The public columns of a sheet, and which of Question 2 or 3 each row asks."""
    with Path(sheet_csv).open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [{**{c: r.get(c, "") for c in PUBLIC_COLUMNS}, "ask": "q2" if r.get("Wikidata link") else "q3"} for r in rows]


def batches(items: List[dict], size: int) -> List[List[dict]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def identity(args: Dict[str, str]) -> Optional[dict]:
    """The worker from the link, or None. Prolific ids first. Pure."""
    pid, study, sess = (args.get(k, "") for k in ("PROLIFIC_PID", "STUDY_ID", "SESSION_ID"))
    if pid or study or sess:
        if all(HEX24.match(v or "") for v in (pid, study, sess)):
            return {"source": "prolific", "worker": pid, "study_id": study, "prolific_session_id": sess}
        return None
    a = args.get("annotator", "")
    if ANNOTATOR.match(a or ""):
        return {"source": "time_etc", "worker": a, "study_id": "", "prolific_session_id": ""}
    return None


def validate(item: dict, form: Dict[str, str]) -> (dict, List[str]):
    """The cleaned answer and the problems, or []. Pure."""
    a = {k: " ".join((form.get(k) or "").split()) if k != "notes" else (form.get(k) or "").strip()
         for k in ("q1", "q1_words", "q2", "q3", "q3_link", "notes")}
    errors = []
    for k, n in MAX_TEXT.items():
        if len(a[k]) > n:
            errors.append(f"{k.replace('_', ' ')} is too long (at most {n} characters).")
    if a["q1"] not in CHOICES["q1"]:
        errors.append("Answer Question 1.")
    elif a["q1"] in ("yes", "no") and not a["q1_words"]:
        errors.append("Copy the words from the page that show your answer to Question 1.")
    ask = item["ask"]
    other = "q3" if ask == "q2" else "q2"
    a[other] = ""
    if ask == "q3":
        if a["q3"] not in CHOICES["q3"]:
            errors.append("Answer Question 3.")
        elif a["q3"] in ("found", "unclear") and not a["q3_link"]:
            errors.append("Paste the link of the Wikidata item for Question 3.")
        if a["q3_link"] and not WIKIDATA_LINK.match(a["q3_link"]):
            errors.append("The Question 3 link must look like https://www.wikidata.org/wiki/Q123.")
    else:
        a["q3_link"] = ""
        if a["q2"] not in CHOICES["q2"]:
            errors.append("Answer Question 2.")
    return a, errors


def instructions_html(md: str) -> str:
    """A small Markdown subset (headings, lists, bold, code) as HTML; all text is escaped. Lines that
    only fit the Excel sheet are left out. Pure."""
    out, in_list = [], None
    skip_section = False
    for raw in md.splitlines():
        line = raw.rstrip()
        if line.startswith("#"):
            skip_section = bool(SHEET_ONLY.search(line))
        if skip_section or SHEET_ONLY.search(line):
            continue
        m_ul, m_ol = re.match(r"^\s*- (.*)", line), re.match(r"^\s*\d+\. (.*)", line)
        kind = "ul" if m_ul else "ol" if m_ol else None
        if in_list and kind != in_list and not (line.startswith("  ") and line.strip()):
            out.append(f"</{in_list}>")
            in_list = None
        text = html.escape((m_ul or m_ol).group(1) if kind else line.strip())
        text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
        if kind:
            if in_list != kind:
                out.append(f"<{kind}>")
                in_list = kind
            out.append(f"<li>{text}</li>")
        elif line.startswith("  ") and line.strip() and in_list:
            out[-1] = out[-1][:-5] + " " + text + "</li>"
        elif line.startswith("#"):
            level = min(len(line) - len(line.lstrip("#")), 3)
            out.append(f"<h{level + 1}>{html.escape(line.lstrip('#').strip())}</h{level + 1}>")
        elif text:
            out.append(f"<p>{text}</p>")
    if in_list:
        out.append(f"</{in_list}>")
    return "\n".join(out)


# ── storage ──────────────────────────────────────────────────────────────

class LocalStore:
    """JSONL files, one per kind; records are only appended."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def append(self, kind: str, rec: dict) -> None:
        with self.lock, (self.folder / f"{kind}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def read(self, kind: str) -> List[dict]:
        p = self.folder / f"{kind}.jsonl"
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


class BucketStore:
    """One object per record, never overwritten (if_generation_match=0)."""

    def __init__(self, bucket, prefix: str = "annotation_form"):
        self.bucket, self.prefix = bucket, prefix

    def append(self, kind: str, rec: dict) -> None:
        name = f"{self.prefix}/{kind}/{rec.get('at') or now()}_{secrets.token_hex(6)}.json"
        self.bucket.blob(name).upload_from_string(json.dumps(rec, ensure_ascii=False), content_type="application/json",
                                                  if_generation_match=0)

    def read(self, kind: str) -> List[dict]:
        blobs = sorted(self.bucket.list_blobs(prefix=f"{self.prefix}/{kind}/"), key=lambda b: b.name)
        return [json.loads(b.download_as_text()) for b in blobs]


# ── the app ──────────────────────────────────────────────────────────────

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{{ title }}</title>
<style nonce="{{ nonce }}">
body{font-family:system-ui,sans-serif;max-width:52rem;margin:1.5rem auto;padding:0 1rem;line-height:1.45;color:#1b1b1b}
.box{border:1px solid #ccc;border-radius:6px;padding:.8rem 1rem;margin:.8rem 0}
.excerpt{background:#f6f6f6;white-space:pre-wrap;font-size:.95rem}
.err{background:#fdecea;border:1px solid #e0a39c;padding:.6rem 1rem;border-radius:6px}
label{display:block;margin:.2rem 0} textarea,input[type=text]{width:100%;box-sizing:border-box;font:inherit}
.muted{color:#555;font-size:.9rem} button{font:inherit;padding:.5rem 1.4rem}
th{text-align:left;padding-right:1rem;vertical-align:top;white-space:nowrap}
</style></head><body>{{ body|safe }}</body></html>"""


def create_app(tasks: Dict[str, Path], store, batch_size: int = 12, codes: Optional[Dict[str, str]] = None):
    from flask import Flask, abort, g, redirect, render_template_string, request

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024
    items = {t: load_items(Path(d) / "annotation_sheet.csv") for t, d in tasks.items()}
    guide = {t: instructions_html((Path(d) / "INSTRUCTIONS.md").read_text(encoding="utf-8"))
             if (Path(d) / "INSTRUCTIONS.md").exists() else "" for t, d in tasks.items()}
    codes = codes or {}
    lock = threading.Lock()
    sessions: Dict[str, dict] = {s["session"]: s for s in store.read("sessions")}
    by_key = {s["key"]: s["session"] for s in sessions.values()}
    shown: Dict[tuple, str] = {}
    for r in store.read("shown"):
        shown.setdefault((r["session"], r["row"]), r["at"])
    answered: Dict[str, set] = {}
    for r in store.read("answers"):
        answered.setdefault(r["session"], set()).add(r["row"])

    def rows_of(s: dict) -> List[dict]:
        if s["task"] == "screening":
            return items["screening"]
        parts = batches(items["main"], batch_size)
        return parts[s["batch"] - 1]

    @app.before_request
    def _nonce():
        g.nonce = secrets.token_urlsafe(12)

    @app.after_request
    def _headers(resp):
        resp.headers["Content-Security-Policy"] = (
            f"default-src 'none'; style-src 'nonce-{g.get('nonce', '')}'; script-src 'nonce-{g.get('nonce', '')}'; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def page(title: str, body: str, status: int = 200):
        return render_template_string(PAGE, title=title, body=body, nonce=g.nonce), status

    def task_and_batch(args) -> Optional[tuple]:
        t = args.get("task", "")
        if t == "screening" and "screening" in items:
            return t, 0
        if t == "main" and "main" in items:
            try:
                b = int(args.get("batch", ""))
            except ValueError:
                return None
            return (t, b) if 1 <= b <= len(batches(items["main"], batch_size)) else None
        return None

    @app.get("/")
    def start():
        who, tb = identity(request.args), task_and_batch(request.args)
        if who is None or tb is None:
            return page("Link problem", "<h1>This link is not complete</h1><p>Open the study again from Prolific, "
                        "or ask the researcher for your link.</p>", 400)
        hidden = "".join(f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
                         for k, v in request.args.items() if k in ("PROLIFIC_PID", "STUDY_ID", "SESSION_ID",
                                                                   "annotator", "task", "batch"))
        n = len(items[tb[0]]) if tb[0] == "screening" else len(batches(items["main"], batch_size)[tb[1] - 1])
        body = (f"<h1>Check university units</h1><p>You will check <strong>{n}</strong> rows, one per screen. "
                f"Read the instructions first. You can come back to them from each row.</p>"
                f'<div class="box">{guide[tb[0]]}</div>'
                f'<form method="post" action="/start">{hidden}<button type="submit">Start</button></form>')
        return page("Instructions", body)

    @app.post("/start")
    def begin():
        who, tb = identity(request.form), task_and_batch(request.form)
        if who is None or tb is None:
            abort(400)
        key = f"{tb[0]}|{tb[1]}|{who['source']}|{who['worker']}|{who['study_id']}"
        with lock:
            if key not in by_key:
                s = {"session": secrets.token_urlsafe(18), "key": key, "task": tb[0], "batch": tb[1], **who,
                     "at": now(), "form_version": FORM_VERSION}
                store.append("sessions", s)
                sessions[s["session"]] = s
                by_key[key] = s["session"]
        return redirect(f"/s/{by_key[key]}", 303)

    def next_item(s: dict) -> Optional[dict]:
        done = answered.get(s["session"], set())
        return next((it for it in rows_of(s) if it["Row"] not in done), None)

    def item_page(s: dict, it: dict, errors: List[str], values: Dict[str, str]):
        rows = rows_of(s)
        pos = [r["Row"] for r in rows].index(it["Row"]) + 1
        def link(u):
            if not re.match(r"^https?://", u or ""):
                return html.escape(u or "[none]")
            return f'<a href="{html.escape(u)}" target="_blank" rel="noopener noreferrer">{html.escape(u)}</a>'
        def radios(name, label):
            opts = "".join(f'<label><input type="radio" name="{name}" value="{o}"'
                           f'{" checked" if values.get(name) == o else ""}> {o}</label>' for o in CHOICES[name])
            return f"<fieldset class='box'><legend><strong>{label}</strong></legend>{opts}"
        v = {k: html.escape(values.get(k, "")) for k in ("q1_words", "q3_link", "notes")}
        err = "".join(f"<p>{html.escape(e)}</p>" for e in errors)
        q1 = (radios("q1", f"Question 1: is “{html.escape(it['Unit'])}” part of “{html.escape(it['Part of'])}”?")
              + f"<label>Words from the page that show it<textarea name='q1_words' rows='2'>{v['q1_words']}</textarea></label></fieldset>")
        if it["ask"] == "q2":
            q23 = (f"<div class='box'><table><tr><th>Wikidata name</th><td>{html.escape(it['Wikidata name'])}</td></tr>"
                   f"<tr><th>Description</th><td>{html.escape(it['Wikidata description'])}</td></tr>"
                   f"<tr><th>Link</th><td>{link(it['Wikidata link'])}</td></tr></table></div>"
                   + radios("q2", "Question 2: is the Wikidata item the same unit?") + "</fieldset>")
        else:
            q23 = (radios("q3", "Question 3: search Wikidata for up to 2 minutes. Did you find an item for this unit?")
                   + f"<label>Link of the item (if found or unclear)<input type='text' name='q3_link' value='{v['q3_link']}' "
                     "placeholder='https://www.wikidata.org/wiki/Q123'></label></fieldset>")
        body = (f"<p class='muted'>Row {pos} of {len(rows)} · <a href='/guide/{s['session']}' target='_blank' "
                f"rel='noopener noreferrer'>instructions</a></p>"
                + (f"<div class='err'>{err}</div>" if err else "")
                + f"<div class='box'><table><tr><th>University</th><td>{html.escape(it['University'])}</td></tr>"
                f"<tr><th>Unit</th><td><strong>{html.escape(it['Unit'])}</strong></td></tr>"
                f"<tr><th>Part of</th><td>{html.escape(it['Part of'])}</td></tr>"
                f"<tr><th>Web page</th><td>{link(it['Web page'])}</td></tr></table>"
                f"<p class='muted'>Text from the page:</p><div class='box excerpt'>{html.escape(it['Text from the page'])}</div></div>"
                f"<form method='post'><input type='hidden' name='row' value='{html.escape(it['Row'])}'>"
                f"<input type='hidden' name='visible_ms' id='visible_ms' value='0'>{q1}{q23}"
                f"<label class='box'>Notes (optional; do not write your name or other personal details)"
                f"<textarea name='notes' rows='2'>{v['notes']}</textarea></label>"
                f"<button type='submit'>Save and go to the next row</button></form>"
                f"<script nonce='{g.nonce}'>(function(){{var t=0,since=document.hidden?null:Date.now();"
                "document.addEventListener('visibilitychange',function(){if(document.hidden){if(since){t+=Date.now()-since;since=null;}}"
                "else{since=Date.now();}});document.querySelector('form').addEventListener('submit',function(){"
                "if(since){t+=Date.now()-since;since=Date.now();}document.getElementById('visible_ms').value=t;});})();</script>")
        return page(f"Row {pos}", body, 422 if errors else 200)

    def session_or_404(token: str) -> dict:
        s = sessions.get(token)
        if s is None:
            abort(404)
        return s

    @app.get("/s/<token>")
    def show(token):
        s = session_or_404(token)
        it = next_item(s)
        if it is None:
            return finished(s)
        with lock:
            if (token, it["Row"]) not in shown:
                rec = {"session": token, "row": it["Row"], "at": now()}
                shown[(token, it["Row"])] = rec["at"]
                store.append("shown", rec)
        return item_page(s, it, [], {})

    @app.post("/s/<token>")
    def answer(token):
        s = session_or_404(token)
        it = next_item(s)
        if it is None or request.form.get("row") != it["Row"]:
            return redirect(f"/s/{token}", 303)          # an old or repeated form: show the current row
        a, errors = validate(it, request.form)
        if errors:
            return item_page(s, it, errors, request.form)
        t = now()
        start_at = shown.get((token, it["Row"])) or t
        try:
            visible = max(0, int(request.form.get("visible_ms", "0"))) / 1000
        except ValueError:
            visible = None
        rec = {"task": s["task"], "batch": s["batch"], "session": token, "source": s["source"], "worker": s["worker"],
               "study_id": s["study_id"], "prolific_session_id": s["prolific_session_id"], "row": it["Row"], **a,
               "shown_at": start_at, "answered_at": t,
               "seconds": round((datetime.fromisoformat(t) - datetime.fromisoformat(start_at)).total_seconds(), 1),
               "visible_seconds": visible, "form_version": FORM_VERSION}
        with lock:
            if it["Row"] not in answered.get(token, set()):
                store.append("answers", rec)
                answered.setdefault(token, set()).add(it["Row"])
        return redirect(f"/s/{token}", 303)

    @app.get("/guide/<token>")
    def guide_page(token):
        s = session_or_404(token)
        return page("Instructions", f"<div class='box'>{guide[s['task']]}</div>")

    def finished(s: dict):
        code = codes.get(s["task"], "")
        if not code:
            return page("Done", "<h1>Thank you</h1><p>Your answers are saved. Tell the researcher that you finished.</p>")
        body = f"<h1>Thank you</h1><p>Your answers are saved. Your completion code is <strong>{html.escape(code)}</strong>.</p>"
        if s["source"] == "prolific":
            body += f"<p><a href='{html.escape(PROLIFIC_DONE + code)}'>Go back to Prolific to finish</a></p>"
        return page("Done", body)

    return app


# ── export (Excel backup) ───────────────────────────────────────────────

def latest_answers(answers: List[dict]) -> List[dict]:
    """The latest answer per session and row, in session and row order. Pure."""
    out: Dict[tuple, dict] = {}
    for a in sorted(answers, key=lambda a: a.get("answered_at", "")):
        out[(a["session"], a["row"])] = a
    return [out[k] for k in sorted(out)]


def export(store, path: Path) -> int:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "answers"
    rows = latest_answers(store.read("answers"))
    ws.append(ANSWER_COLUMNS)
    for r in rows:
        ws.append([_cell(r.get(c)) for c in ANSWER_COLUMNS])
    ss = wb.create_sheet("sessions")
    cols = ["session", "task", "batch", "source", "worker", "study_id", "prolific_session_id", "at", "form_version"]
    ss.append(cols)
    for s in store.read("sessions"):
        ss.append([_cell(s.get(c)) for c in cols])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return len(rows)


def _cell(v):
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
        return " " + v                                   # never a formula
    return v


def store_from(data: Optional[str], bucket: Optional[str]):
    if bucket:
        from google.cloud import storage
        return BucketStore(storage.Client().bucket(bucket))
    return LocalStore(Path(data))


def app_from_env():
    """For gunicorn on Cloud Run (later): FORM_SCREENING, FORM_MAIN, FORM_DATA or FORM_BUCKET."""
    tasks = {t: Path(os.environ[f"FORM_{t.upper()}"]) for t in ("screening", "main") if os.environ.get(f"FORM_{t.upper()}")}
    return create_app(tasks, store_from(os.environ.get("FORM_DATA", "form_data"), os.environ.get("FORM_BUCKET")),
                      int(os.environ.get("FORM_BATCH_SIZE", "12")),
                      {"screening": os.environ.get("FORM_CODE_SCREENING", ""), "main": os.environ.get("FORM_CODE_MAIN", "")})


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the form on this computer only (127.0.0.1)")
    s.add_argument("--screening", help="folder with annotation_sheet.csv and INSTRUCTIONS.md")
    s.add_argument("--main", help="folder with annotation_sheet.csv and INSTRUCTIONS.md")
    s.add_argument("--data", required=True, help="folder for the answers (JSONL)")
    s.add_argument("--batch-size", type=int, default=12)
    s.add_argument("--port", type=int, default=8080)
    e = sub.add_parser("export", help="the Excel backup of every answer")
    e.add_argument("--data")
    e.add_argument("--bucket")
    e.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "export":
        if not (a.data or a.bucket):
            raise SystemExit("give --data or --bucket")
        n = export(store_from(a.data, a.bucket), Path(a.out))
        print(f"Wrote {a.out}: {n} answers.")
        return
    tasks = {t: Path(d) for t, d in (("screening", a.screening), ("main", a.main)) if d}
    if not tasks:
        raise SystemExit("give --screening or --main (or both)")
    for d in tasks.values():
        if (d / "annotation_sheet.csv").exists() is False:
            raise SystemExit(f"{d} has no annotation_sheet.csv")
    import logging
    logging.getLogger("werkzeug").setLevel(logging.ERROR)   # no request log lines (they hold IP addresses)
    app = create_app(tasks, LocalStore(Path(a.data)), a.batch_size,
                     {"screening": os.environ.get("FORM_CODE_SCREENING", ""), "main": os.environ.get("FORM_CODE_MAIN", "")})
    print(f"Form on http://127.0.0.1:{a.port}/?task=screening&annotator=test-1 (this computer only)")
    app.run(host="127.0.0.1", port=a.port, debug=False)


if __name__ == "__main__":
    main()
