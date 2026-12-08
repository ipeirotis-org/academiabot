"""Week 8: record every input of a depth 2 run, and replay a run from its run folder.

Recording (every discover --depth 2 run): each answer that comes from the network is saved
under gs://academiabot/runs/<run_id>/replay/<kind>/<key>.json, with the run log's local
fallback. Kinds: snapshot (the university's snapshot), subtree (a subtree that alignment
added), unit (fetch_unit), countries, is_university, page (a fetched page, bytes as base64).
Alignment searches are already saved under searches/, and the cache files of every LLM
answer the run used are uploaded under cache/ when a university is finished.

Replay (discover --replay RUN_ID): the same inputs are read from that run folder. LLM
answers come from the run's cache files, copied into a cache folder of the new run
(results/runs/<new run>/replay_cache); results/cache is never read or written. The id
register and cross_register.json are read only from the copies the old run saved
(ids.loaded.json, cross_register.loaded.json) and are never written. The hierarchy file is
written only under results/runs/<new run>/hierarchy.

Strict mode (--strict): any input that is not in the run folder stops the run with
ReplayMiss. The guards sit where requests leave the program (sparql_helpers._get,
fetcher.fetch, the three LLM clients), so nothing can be sent. Without --strict a missing
input is asked again and recorded in the new run.

ReplayMiss is a BaseException, so the "one failed lookup or search must not stop the file"
handlers (which catch Exception) cannot turn a miss into a silent difference.
"""
from __future__ import annotations

import base64
import re
import hashlib
import json
from pathlib import Path
from typing import Callable, Dict, List, Optional

from wikidata_discover import config, llm_helpers
from wikidata_discover.config import ReplayMiss

KINDS = ("snapshot", "subtree", "unit", "countries", "is_university", "page")


def key_of(kind: str, arg) -> str:
    """File key for one input. QIDs and plain short words ("run", the settings) stay readable;
    anything else (URLs, lists) is hashed. Recorder.save and Replayer.load both use it, so a
    saved input is always found under the same name. Pure."""
    if isinstance(arg, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", arg):
        return arg
    text = json.dumps(sorted(arg) if isinstance(arg, (list, tuple, set)) else arg, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def page_to_json(r) -> dict:
    d = {k: getattr(r, k) for k in ("url", "outcome", "detail", "final_url", "status", "content_type")}
    d["hops"] = [list(h) for h in r.hops or []]
    d["content_b64"] = base64.b64encode(r.content).decode() if r.content is not None else None
    return d


def page_from_json(d: dict):
    from wikidata_discover.fetcher import FetchResult
    content = base64.b64decode(d["content_b64"]) if d.get("content_b64") is not None else None
    return FetchResult(url=d["url"], outcome=d["outcome"], detail=d.get("detail") or "", final_url=d.get("final_url"),
                       status=d.get("status"), content=content, content_type=d.get("content_type") or "",
                       hops=[tuple(h) for h in d.get("hops") or []])


class Recorder:
    """Wraps the network functions of a run and saves every answer in the run folder."""

    def __init__(self, log):
        self.log = log
        self.saved = 0

    def save(self, kind: str, key: str, value) -> None:
        text = json.dumps(value, ensure_ascii=False, default=str)
        self.log.save_text(f"replay/{kind}/{key_of(kind, key)}.json", text, "application/json")
        self.saved += 1

    def wrap(self, kind: str, fn: Callable) -> Callable:
        def wrapped(arg):
            value = fn(arg)
            self.save(kind, key_of(kind, arg), page_to_json(value) if kind == "page" else value)
            return value
        return wrapped

    def upload_one(self, path) -> None:
        """Upload one cache file as soon as it is written (llm_helpers.cache_write_hooks)."""
        p = Path(path)
        if p.exists():
            self.log.save_bytes(f"cache/{p.name}", p.read_bytes(), "application/json")

    def upload_cache(self) -> int:
        """Upload every LLM cache file this run touched (answers and meta files)."""
        n = 0
        for p in sorted(llm_helpers.cache_paths_touched):
            if Path(p).exists():
                self.log.save_bytes(f"cache/{Path(p).name}", Path(p).read_bytes(), "application/json")
                n += 1
        return n


class RunFolder:
    """Read files of an earlier run: the bucket first, then its local fallback copy."""

    def __init__(self, run_id: str, bucket=None, local_root: Optional[Path] = None):
        self.run_id, self.bucket = run_id, bucket
        self.local_root = Path(local_root or config.RESULTS_DIR / "runs" / run_id)

    def read(self, rel: str) -> Optional[bytes]:
        if self.bucket is not None:
            try:
                blob = self.bucket.blob(f"runs/{self.run_id}/{rel}")
                if blob.exists():
                    return blob.download_as_bytes()
            except Exception:  # noqa: BLE001 - try the local copy
                pass
        for p in self.local_root.glob(f"runlog/*/text/{rel}"):
            return p.read_bytes()
        return None

    def list(self, prefix: str) -> List[str]:
        names = []
        if self.bucket is not None and hasattr(self.bucket, "list_blobs"):
            try:
                base = f"runs/{self.run_id}/"
                names = [b.name[len(base):] for b in self.bucket.list_blobs(prefix=base + prefix)]
            except Exception:  # noqa: BLE001
                names = []
        if hasattr(self.bucket, "objects"):          # test bucket
            base = f"runs/{self.run_id}/"
            names += [n[len(base):] for n in self.bucket.objects if n.startswith(base + prefix)]
        for p in self.local_root.glob(f"runlog/*/text/{prefix}*"):
            names.append(prefix + p.name)
        return sorted(set(names))


class Replayer:
    """Serves the inputs a run saved. A miss raises ReplayMiss in strict mode, else asks
    the live function (and the new run's Recorder saves the answer)."""

    def __init__(self, folder: RunFolder, strict: bool = False):
        self.folder, self.strict = folder, strict
        self.hits, self.misses = 0, []

    def load(self, kind: str, arg):
        raw = self.folder.read(f"replay/{kind}/{key_of(kind, arg)}.json")
        if raw is None and kind == "snapshot":       # runs before week 8 kept the snapshot here
            raw = self.folder.read(f"hierarchy/{arg}/snapshot.json")
        if raw is None:
            return None
        self.hits += 1
        value = json.loads(raw)
        return page_from_json(value) if kind == "page" else value

    def wrap(self, kind: str, live: Callable) -> Callable:
        def wrapped(arg):
            value = self.load(kind, arg)
            if value is not None:
                return value
            self.misses.append((kind, str(arg)[:120]))
            if self.strict:
                raise ReplayMiss(f"replay {self.folder.run_id}: no saved {kind} for {str(arg)[:120]}")
            return live(arg)
        return wrapped

    def searches(self) -> Dict[str, List[dict]]:
        out = {}
        for name in self.folder.list("searches/"):
            try:
                d = json.loads(self.folder.read(name))
                out[d["query"]] = d["bindings"]
            except Exception:  # noqa: BLE001
                continue
        return out

    def restore_cache(self, cache_dir: Path) -> int:
        """Copy the run's LLM cache files into cache_dir (a new, empty folder of the new run)."""
        cache_dir.mkdir(parents=True, exist_ok=True)
        n = 0
        for name in self.folder.list("cache/"):
            raw = self.folder.read(name)
            if raw is not None:
                (cache_dir / Path(name).name).write_bytes(raw)
                n += 1
        return n

    def register_copy(self, root_qid: str) -> "ReadOnlyRegisterStore":
        return ReadOnlyRegisterStore(self.folder, root_qid)


class ReadOnlyRegisterStore:
    """The id register and cross_register.json as the old run loaded them. Never written."""

    def __init__(self, folder: RunFolder, root_qid: str):
        self.folder, self.root_qid = folder, root_qid
        self.writes_refused = 0

    def _copy(self, rel: str) -> dict:
        raw = self.folder.read(rel)
        if raw is None:
            raise ReplayMiss(f"replay {self.folder.run_id}: no saved copy {rel}")
        return json.loads(raw)

    def load(self, university_qid: str):
        return self._copy(f"hierarchy/{university_qid}/ids.loaded.json"), 0

    def load_json(self, name: str, default: dict):
        from wikidata_discover.node_register import CROSS_REGISTER_NAME
        if name == CROSS_REGISTER_NAME:
            return self._copy("hierarchy/cross_register.loaded.json"), 0
        return default, 0

    def save(self, register: dict, generation: int) -> int:
        self.writes_refused += 1         # a replay never writes the register
        return generation


def strict_guards(on: bool) -> None:
    """Turn the send guards on or off (config.REPLAY_STRICT)."""
    config.REPLAY_STRICT = on


def wire(deps, recorder: Optional[Recorder] = None, replayer: Optional[Replayer] = None):
    """Wrap the network functions of a hierarchy_file.Deps in place: the replayer serves saved
    answers first, and the recorder saves every answer of this run. Returns deps."""
    def both(kind, fn):
        if replayer is not None:
            fn = replayer.wrap(kind, fn)
        if recorder is not None:
            fn = recorder.wrap(kind, fn)
        return fn
    deps.take_snapshot = both("snapshot", deps.take_snapshot)
    deps.fetch_unit = both("unit", deps.fetch_unit)
    deps.countries = both("countries", deps.countries)
    deps.is_university = both("is_university", deps.is_university)
    if deps.pages is not None and hasattr(deps.pages, "fetch"):
        deps.pages.fetch = both("page", deps.pages.fetch)
    if deps.aligner is not None and getattr(deps.aligner, "take_subtree", None):
        deps.aligner.take_subtree = both("subtree", deps.aligner.take_subtree)
    return deps
