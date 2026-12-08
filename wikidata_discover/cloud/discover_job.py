"""Cloud Run job (week 8): one task builds the depth 2 hierarchy of one university.

The job runs the tasks one at a time (--parallelism 1). Task i takes the i-th QID of QIDS
(smallest university first). Each task:

1. reads the progress file gs://academiabot/jobs/<JOB_NAME>/progress.jsonl. A QID with a
   "done" line is skipped (a second execution of the job continues where the first ended);
2. adds up the LLM cost so far: every run in the progress file plus BASE_RUNS (Caltech),
   priced from the llm_calls rows in BigQuery (cost_of_rows). When that total plus a high
   estimate for this university (estimate_usd) would pass CAP_USD, it writes a
   "stopped_cost_cap" line and starts nothing. Every later task does the same;
3. restores the LLM cache files of every earlier attempt at this QID (runs/<run>/cache/,
   uploaded as each answer arrives) and passes --replay-searches with those runs, so a
   retry never pays for an Opus call twice and reuses the searches already made;
4. runs `discover <QID> <DISCOVER_ARGS>` and writes "started" (with the run id), then
   "done" (run id, minutes, cost, total, 429 count, summary row) or "failed". The output
   of discover goes to jobs/<JOB_NAME>/logs/. A failed task exits 1, so Cloud Run retries it.

A finished run saves everything a strict replay needs (cli.discover_depth2_with_run_log).
Keys come from Secret Manager at run time (config.load_api_keys); the job image is the
public python image and the code is a tarball in the bucket (deploy/deploy_discover_job.sh).

Environment: JOB_NAME, QIDS (comma list), CAP_USD (DEFAULT_CAP_USD, 400: a safety limit against runaway cost, not a budget), BASE_RUNS (comma list),
DISCOVER_ARGS ("--depth 2 --apply-rules"), CLOUD_RUN_TASK_INDEX, CLOUD_RUN_TASK_ATTEMPT,
CLOUD_RUN_EXECUTION, GIT_COMMIT, RERUN_QIDS (optional: run these done QIDs again once with
this code version, reusing the cache and searches of all their earlier runs).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

BUCKET = os.getenv("ACADEMIABOT_BUCKET", "academiabot")
RUN_ID_RE = re.compile(r"discover-\d{8}T\d{6}Z-[0-9a-f]{6}")

# Dollars per million tokens (input, output), from the price tables used on 2026-12-08.
PRICES = {"claude-opus-4-6": (5.0, 25.0), "gpt-4o": (2.5, 10.0)}
# Anthropic web search is billed per search ($10 per 1,000). llm_calls has no search count,
# so each fresh Anthropic extract call is charged the Caltech pilot's mean: 97 searches in 21 calls.
WEB_SEARCH_USD_PER_EXTRACT = 97 / 21 * 0.01
# Caltech pilot: $6.85 Opus + $0.97 search for 21 extract calls (3 per unit list), $0.20 for 71
# decisions over 6 schools. A university with S schools needs 3 * (S + 1) extract calls.
USD_PER_EXTRACT_CALL = (6.85 + 0.97) / 21
USD_DECISIONS_PER_SCHOOL = 0.20 / 6
ESTIMATE_MARGIN = 1.3
# The cost cap (2026-12-08: raised from $250 to $400 by Anya). A safety limit against runaway
# cost only; every progress line still logs the running total (total_usd, or "cost so far" in why).
DEFAULT_CAP_USD = 400.0


def schools_of(qid: str) -> int:
    from wikidata_discover.eval import ground_truth
    v = ground_truth.GROUND_TRUTH.get(qid) or {}
    return len(v.get("schools") or []) or 15


def estimate_usd(schools: int) -> float:
    """A high estimate of one university's LLM cost, from the Caltech pilot. Pure."""
    return ESTIMATE_MARGIN * (3 * (schools + 1) * USD_PER_EXTRACT_CALL + schools * USD_DECISIONS_PER_SCHOOL)


def cost_of_rows(rows: Iterable[dict]) -> float:
    """Dollars for llm_calls rows (dicts with model, purpose, provider, cache_hit, tokens_in,
    tokens_out). Cache hits cost nothing. Pure."""
    total = 0.0
    for r in rows:
        if r.get("cache_hit"):
            continue
        p_in, p_out = PRICES.get(r.get("model") or "", (0.0, 0.0))
        total += (r.get("tokens_in") or 0) * p_in / 1e6 + (r.get("tokens_out") or 0) * p_out / 1e6
        if r.get("provider") == "anthropic" and r.get("purpose") == "extract":
            total += WEB_SEARCH_USD_PER_EXTRACT
    return total


def parse_progress(text: str) -> List[dict]:
    out = []
    for line in (text or "").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def runs_of(progress: List[dict], qid: Optional[str] = None) -> List[str]:
    """Run ids named in the progress file (for one QID, or all), in order, no repeats. Pure."""
    out = []
    for p in progress:
        r = p.get("run_id")
        if r and (qid is None or p.get("qid") == qid) and r not in out:
            out.append(r)
    return out


def earlier_attempts(progress: List[dict], qid: str) -> List[str]:
    """Runs of this QID that never finished (their cache and searches are reused). Pure."""
    done = {p.get("run_id") for p in progress if p.get("qid") == qid and p.get("event") == "done"}
    return [r for r in runs_of(progress, qid) if r not in done]


def wants_rerun(qid: str, progress: List[dict], rerun_qids: Iterable[str], git_commit: str) -> bool:
    """True when a person asked to run a done QID again (RERUN_QIDS, set for one execution
    with `gcloud run jobs execute --update-env-vars`) and no done line of this code version
    exists yet, so a later execution with the same setting never runs it a third time. Pure."""
    if qid not in set(rerun_qids):
        return False
    return not any(p.get("qid") == qid and p.get("event") == "done" and p.get("git_commit") == git_commit
                   for p in progress)


def reuse_runs(progress: List[dict], qid: str, rerun: bool) -> List[str]:
    """Runs whose cache and searches a task reuses: unfinished attempts, or for a rerun every
    earlier run of the QID, done ones included. Pure."""
    return runs_of(progress, qid) if rerun else earlier_attempts(progress, qid)


def plan_task(qid: str, progress: List[dict], spent_usd: float, estimate: float, cap_usd: float,
              rerun: bool = False) -> Tuple[str, str]:
    """('skip' | 'stop' | 'run', why) for one task. Pure."""
    if not rerun and any(p.get("qid") == qid and p.get("event") == "done" for p in progress):
        return "skip", f"{qid} is done"
    if any(p.get("event") == "stopped_cost_cap" for p in progress):
        return "stop", "the job stopped at the cost cap; a person decides"
    if spent_usd + estimate > cap_usd:
        return "stop", (f"cost so far ${spent_usd:.2f} plus a high estimate of ${estimate:.2f} for {qid} "
                        f"would pass the cap of ${cap_usd:.2f}")
    return "run", f"cost so far ${spent_usd:.2f}, estimate ${estimate:.2f}, cap ${cap_usd:.2f}"


def summary_row(doc: dict) -> dict:
    """The summary fields a person recounts, from a hierarchy file. Pure."""
    s = doc.get("summary") or {}
    keep = ("nodes", "by_level", "by_type", "by_alignment", "by_origin", "with_saved_page", "with_flags",
            "left_out", "merged", "modeling_rules")
    return {k: s.get(k) for k in keep if k in s}


def count_429(text: str) -> int:
    return len(re.findall(r"SPARQL 429", text or ""))


# ── I/O ─────────────────────────────────────────────────────────────────

class Progress:
    """The progress file in the bucket; every append is a generation-match write."""

    def __init__(self, bucket, job: str):
        self.blob_name = f"jobs/{job}/progress.jsonl"
        self.bucket = bucket

    def read(self) -> Tuple[List[dict], int]:
        blob = self.bucket.blob(self.blob_name)
        if not blob.exists():
            return [], 0
        blob.reload()
        return parse_progress(blob.download_as_text()), blob.generation

    def append(self, record: dict) -> None:
        from google.api_core.exceptions import PreconditionFailed
        record = {"time": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **record}
        for _ in range(8):
            blob = self.bucket.blob(self.blob_name)
            text, gen = "", 0
            if blob.exists():
                blob.reload()
                text, gen = blob.download_as_text(), blob.generation
            try:
                self.bucket.blob(self.blob_name).upload_from_string(
                    text + json.dumps(record) + "\n", content_type="application/x-ndjson", if_generation_match=gen)
                print("progress:", json.dumps(record), flush=True)
                return
            except PreconditionFailed:
                time.sleep(1)
        raise RuntimeError("could not append to the progress file")


def spent_usd(run_ids: List[str]) -> float:
    if not run_ids:
        return 0.0
    from google.cloud import bigquery
    from wikidata_discover import config
    client = bigquery.Client(project=config.GCP_PROJECT)
    q = (f"SELECT provider, model, purpose, cache_hit, tokens_in, tokens_out "
         f"FROM `{config.GCP_PROJECT}.{config.RUNLOG_DATASET}.llm_calls` WHERE run_id IN UNNEST(@runs)")
    job = client.query(q, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ArrayQueryParameter("runs", "STRING", run_ids)]))
    return cost_of_rows(dict(r) for r in job.result())


def restore_cache(bucket, run_ids: List[str], cache_dir: Path) -> int:
    cache_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    for rid in run_ids:
        for blob in bucket.list_blobs(prefix=f"runs/{rid}/cache/"):
            name = blob.name.rsplit("/", 1)[-1]
            if name:
                (cache_dir / name).write_bytes(blob.download_as_bytes())
                n += 1
    return n


def run_discover(qid: str, args: List[str], runs_dir: Path, on_run_id) -> Tuple[int, str, Optional[str]]:
    """Run discover; call on_run_id(run_id) once its run folder appears. (exit code, output, run id)."""
    before = set(p.name for p in runs_dir.glob("discover-*")) if runs_dir.exists() else set()
    cmd = [sys.executable, "-m", "wikidata_discover.scripts.wikidata_division_discover", "discover", qid, *args]
    print("running:", " ".join(cmd), flush=True)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines: List[str] = []
    found: Dict[str, Optional[str]] = {"run_id": None}

    def watch():
        while proc.poll() is None and not found["run_id"]:
            new = sorted(set(p.name for p in runs_dir.glob("discover-*")) - before) if runs_dir.exists() else []
            if new:
                found["run_id"] = new[0]
                on_run_id(new[0])
                return
            time.sleep(2)
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    for line in proc.stdout:
        lines.append(line)
        sys.stdout.write(line)
    code = proc.wait()
    t.join(timeout=5)
    text = "".join(lines)
    if not found["run_id"]:
        m = RUN_ID_RE.search(text)
        found["run_id"] = m.group(0) if m else None
        if found["run_id"]:
            on_run_id(found["run_id"])
    return code, text, found["run_id"]


def main() -> int:
    from google.cloud import storage
    from wikidata_discover import config
    job = os.environ["JOB_NAME"]
    qids = [q.strip() for q in os.environ["QIDS"].split(",") if q.strip()]
    index = int(os.getenv("CLOUD_RUN_TASK_INDEX", "0"))
    attempt = int(os.getenv("CLOUD_RUN_TASK_ATTEMPT", "0"))
    execution = os.getenv("CLOUD_RUN_EXECUTION", "local")
    cap = float(os.getenv("CAP_USD", str(DEFAULT_CAP_USD)))
    base_runs = [r for r in os.getenv("BASE_RUNS", "").split(",") if r]
    args = shlex.split(os.getenv("DISCOVER_ARGS", "--depth 2 --apply-rules"))
    if index >= len(qids):
        print(f"task {index}: no QID (only {len(qids)})")
        return 0
    qid = qids[index]
    bucket = storage.Client(project=config.GCP_PROJECT).bucket(BUCKET)
    progress = Progress(bucket, job)
    lines, _ = progress.read()
    git_commit = os.getenv("GIT_COMMIT", "")
    rerun = wants_rerun(qid, lines, [q.strip() for q in os.getenv("RERUN_QIDS", "").split(",") if q.strip()],
                        git_commit)
    where = {"qid": qid, "task": index, "attempt": attempt, "execution": execution, "git_commit": git_commit}
    if rerun:
        where["rerun"] = True
    spent = spent_usd(base_runs + runs_of(lines))
    est = estimate_usd(schools_of(qid))
    action, why = plan_task(qid, lines, spent, est, cap, rerun)
    if action == "skip":
        print(why)
        return 0
    if action == "stop":
        if not any(p.get("event") == "stopped_cost_cap" for p in lines):
            progress.append({**where, "event": "stopped_cost_cap", "why": why, "total_usd": round(spent, 2)})
        print(why)
        return 0
    earlier = reuse_runs(lines, qid, rerun)
    extra: List[str] = []
    if earlier:
        n = restore_cache(bucket, earlier, config.LLM_CACHE_DIR)
        extra = ["--replay-searches", *earlier]
        print(f"restored {n} cache files from {earlier}", flush=True)
    t0 = time.time()
    code, text, run_id = run_discover(
        qid, args + extra, config.RESULTS_DIR / "runs",
        lambda rid: progress.append({**where, "event": "started", "run_id": rid, "resumes": earlier, "why": why}))
    minutes = round((time.time() - t0) / 60, 1)
    log_name = f"jobs/{job}/logs/{qid}-{execution}-{attempt}.log"
    bucket.blob(log_name).upload_from_string(text, content_type="text/plain")
    lines, _ = progress.read()
    cost = spent_usd([run_id]) if run_id else 0.0
    total = spent_usd(base_runs + runs_of(lines))
    record = {**where, "run_id": run_id, "minutes": minutes, "cost_usd": round(cost, 2),
              "total_usd": round(total, 2), "sparql_429": count_429(text), "log": f"gs://{BUCKET}/{log_name}"}
    hfile = config.RESULTS_DIR / "hierarchy" / f"{qid}.json"
    if code == 0 and run_id and hfile.exists():
        doc = json.loads(hfile.read_text())
        progress.append({**record, "event": "done", "hierarchy_file":
                         f"gs://{BUCKET}/runs/{run_id}/hierarchy/{qid}.json", "summary": summary_row(doc)})
        return 0
    progress.append({**record, "event": "failed", "exit_code": code, "tail": text[-600:]})
    return 1


if __name__ == "__main__":
    sys.exit(main())
