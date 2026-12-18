"""Pilot 3 web form: ids, one row per screen, timing, no answer key, append-only storage."""
import csv
import json
import re

import pytest

from wikidata_discover import annotation_form as F

PID, STUDY, SESS = "a" * 24, "b" * 24, "c" * 24
COLS = ["Row", "University", "Unit", "Part of", "Web page", "Text from the page", "Question 1: is the unit part of it?",
        "Wikidata name", "Wikidata description", "Wikidata link", "Notes"]


def sheet(folder, n, secret_note="SECRET-KEY-VALUE"):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "annotation_sheet.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS + ["expected_answer"])
        w.writeheader()
        for i in range(1, n + 1):
            w.writerow({"Row": f"R{i:03d}", "University": "U", "Unit": f"<b>Unit {i}</b>", "Part of": "School A",
                        "Web page": "https://u.edu/p" if i % 2 else "javascript:alert(1)",
                        "Text from the page": "Unit text", "Wikidata name": "Item" if i % 2 else "",
                        "Wikidata description": "d" if i % 2 else "",
                        "Wikidata link": f"https://www.wikidata.org/wiki/Q{i}" if i % 2 else "",
                        "expected_answer": secret_note})
    (folder / "INSTRUCTIONS.md").write_text("# How\n\n- Open `annotation_sheet.xlsx` in Excel.\n- Work **alone**.\n"
                                            "\n## The last two columns\n\n- **Minutes**: x\n\n## Question 1\n\n1. Read it.\n")
    (folder / "internal").mkdir(exist_ok=True)
    (folder / "internal" / "screening_key.csv").write_text("item_id,expected_answer\nR001,SECRET-KEY-VALUE\n")


@pytest.fixture
def setup(tmp_path):
    sheet(tmp_path / "screening", 3)
    sheet(tmp_path / "main", 5)
    store = F.LocalStore(tmp_path / "data")
    app = F.create_app({"screening": tmp_path / "screening", "main": tmp_path / "main"}, store, batch_size=2,
                       codes={"screening": "CODE-S", "main": "CODE-M"})
    app.testing = True
    return app.test_client(), store, tmp_path


def start(client, **args):
    r = client.post("/start", data=args)
    assert r.status_code == 303
    return r.headers["Location"]


def test_identity_rules():
    assert F.identity({"PROLIFIC_PID": PID, "STUDY_ID": STUDY, "SESSION_ID": SESS})["source"] == "prolific"
    assert F.identity({"PROLIFIC_PID": PID, "STUDY_ID": STUDY}) is None             # all three or none
    assert F.identity({"PROLIFIC_PID": "x" * 24, "STUDY_ID": STUDY, "SESSION_ID": SESS}) is None
    assert F.identity({"annotator": "te-07"})["source"] == "time_etc"
    assert F.identity({"annotator": "a b"}) is None and F.identity({}) is None


def test_a_link_without_ids_or_task_is_refused(setup):
    client, _, _ = setup
    assert client.get("/?task=screening").status_code == 400
    assert client.get("/?annotator=te-1&task=main&batch=9").status_code == 400
    assert client.get("/?annotator=te-1&task=other").status_code == 400
    r = client.get("/?annotator=te-1&task=screening")
    assert r.status_code == 200 and b"Start" in r.data


def test_the_instructions_leave_out_sheet_only_lines_and_escape_text():
    h = F.instructions_html("# T\n- Open `annotation_sheet.xlsx`.\n- Use <script>x</script> **here**\n\n"
                            "## The last two columns\n- **Minutes**: n\n## Q\n1. One\n   more\n")
    assert "annotation_sheet" not in h and "Minutes" not in h and "<script>" not in h
    assert "<strong>here</strong>" in h and "<li>One more</li>" in h


def test_pages_never_hold_the_answer_key_and_escape_sheet_text(setup):
    client, _, _ = setup
    loc = start(client, annotator="te-1", task="screening")
    r = client.get(loc)
    assert b"SECRET-KEY-VALUE" not in r.data and b"expected" not in r.data
    assert b"<b>Unit 1</b>" not in r.data and b"&lt;b&gt;Unit 1&lt;/b&gt;" in r.data
    assert set(F.load_items(setup[2] / "screening" / "annotation_sheet.csv")[0]) == set(F.PUBLIC_COLUMNS) | {"ask"}
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and r.headers["Referrer-Policy"] == "no-referrer"
    nonce = re.search(r"script-src 'nonce-([^']+)'", csp).group(1)
    assert f"nonce='{nonce}'".encode() in r.data


def test_a_page_link_that_is_not_http_is_not_a_link(setup):
    client, _, _ = setup
    loc = start(client, annotator="te-1", task="screening")
    client.post(loc, data={"row": "R001", "q1": "unclear", "q2": "no"})
    r = client.get(loc)                                   # R002 has javascript: as its page
    assert b'href="javascript' not in r.data


def test_one_row_per_screen_validation_timing_and_the_code(setup):
    client, store, _ = setup
    loc = start(client, PROLIFIC_PID=PID, STUDY_ID=STUDY, SESSION_ID=SESS, task="screening")
    assert b"Row 1 of 3" in client.get(loc).data
    bad = client.post(loc, data={"row": "R001", "q1": "yes", "q2": "no"})
    assert bad.status_code == 422 and b"Copy the words" in bad.data
    client.post(loc, data={"row": "R001", "q1": "yes", "q1_words": "Unit 1 is in A", "q2": "no", "visible_ms": "4200"})
    r = client.get(loc)
    assert b"Row 2 of 3" in r.data and b"Question 3" in r.data and b"Question 2: is" not in r.data
    assert client.post(loc, data={"row": "R002", "q1": "no", "q1_words": "x", "q3": "found",
                                  "q3_link": "https://evil.example/Q1"}).status_code == 422
    client.post(loc, data={"row": "R002", "q1": "no", "q1_words": "x", "q3": "found",
                           "q3_link": "https://www.wikidata.org/wiki/Q42"})
    client.post(loc, data={"row": "R003", "q1": "unclear", "q2": "unclear"})
    done = client.get(loc)
    assert b"CODE-S" in done.data and F.PROLIFIC_DONE.encode() + b"CODE-S" in done.data
    answers = store.read("answers")
    assert [a["row"] for a in answers] == ["R001", "R002", "R003"]
    a1 = answers[0]
    assert (a1["worker"], a1["study_id"], a1["prolific_session_id"], a1["visible_seconds"]) == (PID, STUDY, SESS, 4.2)
    assert a1["seconds"] >= 0 and a1["q3"] == "" and answers[1]["q2"] == ""
    assert not any(k in json.dumps(answers + store.read("sessions")).lower() for k in ("remote_addr", "user_agent", "127.0.0.1"))


def test_a_repeated_or_old_form_never_changes_a_saved_answer(setup):
    client, store, _ = setup
    loc = start(client, annotator="te-1", task="screening")
    client.post(loc, data={"row": "R001", "q1": "unclear", "q2": "no"})
    r = client.post(loc, data={"row": "R001", "q1": "yes", "q1_words": "changed", "q2": "yes"})
    assert r.status_code == 303
    assert [(a["row"], a["q1"]) for a in store.read("answers")] == [("R001", "unclear")]


def test_the_same_worker_resumes_and_batches_cut_the_main_sheet(setup):
    client, store, tmp = setup
    loc = start(client, annotator="te-1", task="main", batch="3")
    assert start(client, annotator="te-1", task="main", batch="3") == loc
    assert start(client, annotator="te-2", task="main", batch="3") != loc
    r = client.get(loc)
    assert b"Row 1 of 1" in r.data and b"Unit 5" in r.data        # 5 rows in batches of 2: R005 alone
    client.post(loc, data={"row": "R005", "q1": "unclear", "q2": "yes"})
    assert b"CODE-M" in client.get(loc).data
    # a restart reads the store again and the worker is still finished
    app2 = F.create_app({"screening": tmp / "screening", "main": tmp / "main"}, store, batch_size=2,
                        codes={"main": "CODE-M"})
    assert b"CODE-M" in app2.test_client().get(loc).data
    assert client.get("/s/unknown-token").status_code == 404


def test_export_writes_the_latest_answer_and_never_a_formula(setup, tmp_path):
    from openpyxl import load_workbook
    client, store, _ = setup
    loc = start(client, annotator="te-1", task="screening")
    client.post(loc, data={"row": "R001", "q1": "unclear", "q2": "no", "notes": "=HYPERLINK(\"x\")"})
    n = F.export(store, tmp_path / "out.xlsx")
    wb = load_workbook(tmp_path / "out.xlsx")
    assert n == 1 and wb["answers"].max_row == 2 and wb["sessions"].max_row == 2
    assert all(c.data_type != "f" for row in wb["answers"].iter_rows() for c in row)


def test_bucket_store_never_overwrites():
    class Blob:
        def __init__(s, b, n): s.b, s.name = b, n
        def upload_from_string(s, data, content_type=None, if_generation_match=None):
            assert if_generation_match == 0 and s.name not in s.b.objects
            s.b.objects[s.name] = data
        def download_as_text(s): return s.b.objects[s.name]

    class Bucket:
        def __init__(s): s.objects = {}
        def blob(s, n): return Blob(s, n)
        def list_blobs(s, prefix): return [Blob(s, n) for n in s.objects if n.startswith(prefix)]

    b = F.BucketStore(Bucket())
    b.append("answers", {"at": "t1", "row": "R001"})
    b.append("answers", {"at": "t1", "row": "R002"})
    assert sorted(r["row"] for r in b.read("answers")) == ["R001", "R002"]
