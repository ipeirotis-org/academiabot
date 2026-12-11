"""Week 8: the Cloud Run job that runs one university per task (cloud/discover_job.py)."""
import json

from wikidata_discover import llm_helpers, replay
from wikidata_discover.cloud import discover_job as dj


def test_cost_counts_fresh_calls_only_with_web_search_for_anthropic_extracts():
    rows = [{"provider": "anthropic", "model": "claude-opus-4-6", "purpose": "extract", "cache_hit": False,
             "tokens_in": 1_000_000, "tokens_out": 100_000},
            {"provider": "anthropic", "model": "claude-opus-4-6", "purpose": "extract", "cache_hit": True,
             "tokens_in": None, "tokens_out": None},
            {"provider": "openai", "model": "gpt-4o", "purpose": "match", "cache_hit": False,
             "tokens_in": 1_000_000, "tokens_out": 0}]
    assert abs(dj.cost_of_rows(rows) - (5 + 2.5 + 2.5 + dj.WEB_SEARCH_USD_PER_EXTRACT)) < 1e-9


def test_the_estimate_is_high_for_caltech():
    # Caltech (6 schools) cost about $8.0; the estimate must be above it, never below
    assert 8.0 < dj.estimate_usd(6) < 12.0


def test_a_task_skips_a_done_university_and_stops_before_the_cap():
    progress = [{"qid": "Q1", "event": "done", "run_id": "r1"}]
    assert dj.plan_task("Q1", progress, 0, 10, 250)[0] == "skip"
    assert dj.plan_task("Q2", progress, 230, 25, 250)[0] == "stop"
    assert dj.plan_task("Q2", progress, 200, 25, 250)[0] == "run"
    stopped = progress + [{"event": "stopped_cost_cap"}]
    assert dj.plan_task("Q2", stopped, 0, 1, 250)[0] == "stop"      # a person decides after a stop


def test_a_retry_reuses_the_runs_that_never_finished():
    progress = [{"qid": "Q1", "event": "started", "run_id": "a"}, {"qid": "Q1", "event": "failed", "run_id": "a"},
                {"qid": "Q1", "event": "started", "run_id": "b"}, {"qid": "Q2", "event": "started", "run_id": "c"}]
    assert dj.earlier_attempts(progress, "Q1") == ["a", "b"]
    progress.append({"qid": "Q1", "event": "done", "run_id": "b"})
    assert dj.earlier_attempts(progress, "Q1") == ["a"]
    assert dj.runs_of(progress) == ["a", "b", "c"]


def test_progress_lines_and_429_count():
    text = json.dumps({"qid": "Q1"}) + "\nnot json\n" + json.dumps({"qid": "Q2"}) + "\n"
    assert [p["qid"] for p in dj.parse_progress(text)] == ["Q1", "Q2"]
    assert dj.count_429("SPARQL 429 (). Waiting 120s.\nok\nSPARQL 429 ().") == 2


def test_every_cache_file_is_uploaded_as_soon_as_it_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_helpers, "_CACHE_DIR", tmp_path)
    saved = {}

    class Log:
        def save_bytes(self, rel, data, content_type):
            saved[rel] = data

    rec = replay.Recorder(Log())
    llm_helpers.cache_write_hooks.append(rec.upload_one)
    try:
        llm_helpers._save_cache("k1", [{"name": "School of X"}])
    finally:
        llm_helpers.cache_write_hooks.remove(rec.upload_one)
    assert json.loads(saved["cache/k1.json"]) == [{"name": "School of X"}]


def test_a_failing_upload_never_stops_the_cache_write(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_helpers, "_CACHE_DIR", tmp_path)

    def boom(path):
        raise OSError("bucket down")
    llm_helpers.cache_write_hooks.append(boom)
    try:
        llm_helpers._save_cache("k2", [])
    finally:
        llm_helpers.cache_write_hooks.remove(boom)
    assert (tmp_path / "k2.json").exists()


def test_a_rerun_runs_a_done_university_once_per_code_version_and_reuses_every_earlier_run():
    progress = [{"qid": "Q1", "event": "started", "run_id": "discover-a"},
                {"qid": "Q1", "event": "done", "run_id": "discover-a", "git_commit": "old"}]
    assert not dj.wants_rerun("Q1", progress, [], "new")
    assert dj.wants_rerun("Q1", progress, ["Q1"], "new")
    assert dj.plan_task("Q1", progress, 0, 10, 250, rerun=True)[0] == "run"
    assert dj.plan_task("Q1", progress, 245, 10, 250, rerun=True)[0] == "stop"     # the cap still holds
    assert dj.reuse_runs(progress, "Q1", rerun=True) == ["discover-a"]
    assert dj.reuse_runs(progress, "Q1", rerun=False) == []
    done_again = progress + [{"qid": "Q1", "event": "done", "run_id": "discover-b", "git_commit": "new"}]
    assert not dj.wants_rerun("Q1", done_again, ["Q1"], "new")                    # never a third time
    assert not dj.wants_rerun("Q2", progress, ["Q1"], "new")


def test_the_cap_is_400_in_the_job_and_the_deploy_script():
    import re
    from pathlib import Path
    assert dj.DEFAULT_CAP_USD == 400
    script = (Path(__file__).resolve().parents[1] / "deploy" / "deploy_discover_job.sh").read_text()
    assert re.search(r"^CAP_USD=\$\{CAP_USD:-400\}$", script, re.M)
    assert dj.plan_task("Q2", [], 380, 25, dj.DEFAULT_CAP_USD)[0] == "stop"
    assert dj.plan_task("Q2", [], 240, 25, dj.DEFAULT_CAP_USD)[0] == "run"     # stopped at $250 before
