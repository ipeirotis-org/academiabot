import json
import logging
import re
from typing import List, Dict, Any, Optional, Tuple
from rich.console import Console
import hashlib
import threading
import time
from pathlib import Path

from wikidata_discover import config
from wikidata_discover.config import require_key
# Model names and API keys are read from config at call time (config.LLM_MODEL,
# config.OPENAI_API_KEY etc.), never captured at import, so that the CLI --llm
# override, Secret Manager loading in batch.py, and tests can change them.

console = Console()
logger = logging.getLogger(__name__)

# ─────────────────────────  LLM PROMPTS  ─────────────────────────
SYSTEM_EXTRACT = (
    "You are an education data analyst. Given the name of a university and (optionally) its website URL, return a JSON "
    "key `units` whose value is an *array* of objects, each describing a *top-level* "
    "academic or administrative unit (school, college, faculty, division, or campus). "
    "Each object *must* include: name, unit_type, city, state, website. Use null if a "
    "value is unknown. Do not list departments or research centers."
    "Provide also a URL as a reference so that someone can validate the information. The key for the reference URL should be 'reference'."
    "You should double check that reference URL exists and contains the supporting information for the existence of the units."
)

MATCH_TEMPLATE = (
    "You are assisting with entity alignment to Wikidata. Below is the name of a "
    "candidate academic unit *CANDIDATE* from UNIVERSITY, followed by a numbered "
    "list of existing descendant units from Wikidata, each labelled `[n] QID -- LABEL`.\n\n"
    "If the candidate is equivalent to a listed unit **that already has** a parent-"
    "link to UNIVERSITY, reply with that QID.\n"
    "If it matches a listed unit but that unit is **missing** the parent link, "
    "reply `ORPHAN:QID`.\n"
    "If none match, reply `NONE`.\n"
    "*Return that single token only -- no explanation.*"
)

JUDGE_PROMPT_TEMPLATE = (
    "You are evaluating academic units for a university. Given the name of UNIVERSITY and a union of school/college/division names "
    "proposed by multiple automated extraction systems, filter to only those that are real, top-level academic units of UNIVERSITY.\n\n"
    "Proposed units:\nUNITS_LIST\n\n"
    "Return a JSON object with a 'keep' key containing an array of unit names you confirm as real top-level units. "
    "Do not invent or add units not in the list above."
)

# The same judge for departments (Shuo's week 4): SCHOOL is "<school>, <university>".
DEPT_JUDGE_PROMPT_TEMPLATE = (
    "You are evaluating academic departments of a school. Given the name of SCHOOL and a union of department names "
    "proposed by multiple automated extraction systems, filter to only those that are real academic departments of SCHOOL.\n\n"
    "Proposed departments:\nUNITS_LIST\n\n"
    "Return a JSON object with a 'keep' key containing an array of department names you confirm as real departments. "
    "Do not invent or add departments not in the list above."
)

UNIVERSITY_UNITS_SCHEMA = {
    "type": "object",
    "properties": {
        "units": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name":      {"type": "string"},
                    "unit_type": {"type": "string"},
                    "city":      {"type": "string"},
                    "state":     {"type": "string"},
                    "website":   {"type": ["string", "null"]}
                },
                "required": ["name", "unit_type", "city", "state", "website"],
                "additionalProperties": False
            }
        },
        "reference": {"type": "string"}
    },
    "required": ["units", "reference"],
    "additionalProperties": False
}

JUDGE_KEEP_SCHEMA = {
    "type": "object",
    "properties": {
        "keep": {
            "type": "array",
            "items": {"type": "string"}
        }
    },
    "required": ["keep"],
    "additionalProperties": False
}

# The verifier (Shuo's week 6): does one piece of a saved page support one claim?
# The rules follow the annotator instructions (annotation-pilot/annotator_instructions.md).
VERIFY_PROMPT_TEMPLATE = (
    "You check whether a saved web page supports a claim. Judge only what the page text says, "
    "not whether the claim is true, and do not use what you know about the university.\n\n"
    "Claim: UNIT is part of PARENT.\n\n"
    "Answer with one verdict:\n"
    "- supported: the text names the unit and shows that it belongs to the parent. The tie can come from a "
    "sentence, a heading over a list, a breadcrumb, the page title, or a page that is plainly the parent's "
    "own list of its units.\n"
    "- unsupported: the text shows an error or 'page not found', the unit is not named, nothing ties the unit "
    "to the parent, or the text shows that the unit belongs to a different parent.\n"
    "- unclear: the text names a unit that is probably the same but under a different name, shows only a "
    "looser tie (manages, operates, affiliated with, partner), says the unit was renamed, merged or closed, "
    "contradicts itself, or is only a login or 'checking your browser' screen.\n\n"
    "Names count as the same despite capital letters, punctuation, '&' for 'and', a unit word left off when "
    "the context gives it ('Accounting' under 'Academic Departments'), the university's or a donor's name "
    "added or left off, or an abbreviation the page itself uses. A different unit word ('School' against "
    "'College') or a different subject word is a different name.\n\n"
    "quote: copy the shortest text from the page that decides the verdict, character for character. Do not "
    "fix spelling, case, or spacing. If the evidence is in two places, join the two copies with ' ... '. "
    "Leave quote empty when the unit is not on the page or the page is an error page.\n\n"
    "PIECE_NOTE\n\nPage text:\n<<<\nPAGE_TEXT\n>>>"
)

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["supported", "unsupported", "unclear"]},
        "quote": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "quote", "reason"],
    "additionalProperties": False,
}
VERIFY_PROMPT_HASH = None  # set below, after _prompt_hash is defined
VERIFY_MAX_TOKENS = 1024
VERIFY_VERDICTS = ("supported", "unsupported", "unclear")

_EXTRACT_MAX_RETRIES = 2
_CACHE_DIR = config.LLM_CACHE_DIR   # ACADEMIABOT_CACHE_DIR overrides it

# ─────────────────────────  LAZY CLIENTS  ─────────────────────────

_openai_client = None
_anthropic_client = None
_gemini_client = None
LLM_TIMEOUT_S = 180  # one LLM request; the SDK defaults (10 minutes) are too long for a timed slice
_MIN_TIME_FOR_LLM_CALL_S = 30  # below this much time before config.DEADLINE, no LLM call is started


class LLMUnavailable(RuntimeError):
    """Raised by choose_match when no provider produced a usable answer (every one
    failed, was not configured, or replied with nothing). It is not a NONE: the
    caller leaves the candidate unresolved instead of calling it missing."""


class LLMDeadline(RuntimeError):
    """Raised when a decision could not be asked for because the process deadline
    is too close. The attempt fails and is retried; it is never an answer."""


def llm_timeout() -> float:
    """Timeout for one LLM request: LLM_TIMEOUT_S, or less when config.DEADLINE is
    closer (never below 5 seconds)."""
    left = config.seconds_left()
    return LLM_TIMEOUT_S if left is None else max(5.0, min(LLM_TIMEOUT_S, left))


LLM_MAX_RETRIES = 2   # the OpenAI and Anthropic SDK default


def llm_retries() -> int:
    """How many times the OpenAI or Anthropic SDK may retry one request. The SDK
    applies the timeout to each try, so the tries together must still fit before
    config.DEADLINE: the default 2 when there is room, fewer when there is not."""
    left = config.seconds_left()
    if left is None:
        return LLM_MAX_RETRIES
    return max(0, min(LLM_MAX_RETRIES, int(left // llm_timeout()) - 1))


def _client_options() -> dict:
    """with_options() arguments for one OpenAI or Anthropic request: a timeout and a
    retry count that together end before the deadline."""
    return {"timeout": llm_timeout(), "max_retries": llm_retries()}


def _gemini_http_options():
    """Per-request Gemini timeout, capped at the deadline like the other providers."""
    from google.genai import types as genai_types
    return genai_types.HttpOptions(timeout=int(llm_timeout() * 1000))


def enough_time_for_llm_call() -> bool:
    """False once config.DEADLINE is too close to start another LLM request."""
    left = config.seconds_left()
    return left is None or left >= _MIN_TIME_FOR_LLM_CALL_S


def reset_clients() -> None:
    """Forget the cached provider clients so the next call builds them from the
    current keys in config (used after a key is loaded or rotated)."""
    global _openai_client, _anthropic_client, _gemini_client
    _openai_client = _anthropic_client = _gemini_client = None


def _get_openai_client():
    global _openai_client
    config.check_replay("an OpenAI request")
    if _openai_client is None:
        from openai import OpenAI
        _openai_client = OpenAI(api_key=require_key("OPENAI_API_KEY", config.OPENAI_API_KEY), timeout=LLM_TIMEOUT_S)
    return _openai_client


def _get_anthropic_client():
    global _anthropic_client
    config.check_replay("an Anthropic request")
    if _anthropic_client is None:
        import anthropic
        _anthropic_client = anthropic.Anthropic(
            api_key=require_key("ANTHROPIC_API_KEY", config.ANTHROPIC_API_KEY), timeout=LLM_TIMEOUT_S
        )
    return _anthropic_client


def _get_gemini_client():
    global _gemini_client
    config.check_replay("a gemini request")
    if _gemini_client is None:
        from google import genai
        from google.genai import types as genai_types
        _gemini_client = genai.Client(api_key=require_key("GOOGLE_API_KEY", config.GOOGLE_API_KEY),
                                      http_options=genai_types.HttpOptions(timeout=int(LLM_TIMEOUT_S * 1000)))
    return _gemini_client

# ─────────────────────────  NAME MATCHING  ─────────────────────────


def _names_match(a: str, b: str) -> bool:
    """Lightweight fuzzy name match for deduplicating ensemble outputs."""
    from rapidfuzz import fuzz
    na = re.sub(r"[^a-z0-9 ]", "", a.lower().strip())
    nb = re.sub(r"[^a-z0-9 ]", "", b.lower().strip())
    return na == nb or fuzz.token_sort_ratio(na, nb) >= 88


def _prompt_hash(*parts: Any) -> str:
    """Short hash of the prompt text and schema a call uses, so a changed prompt
    never reads an answer produced by the old one."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


EXTRACT_PROMPT_HASH = _prompt_hash(SYSTEM_EXTRACT, UNIVERSITY_UNITS_SCHEMA)


def _cache_key(univ_label: str, provider: str, model: str, purpose: str = "extract",
               prompt_hash: str = EXTRACT_PROMPT_HASH, extra: str = "") -> str:
    """Cache key: provider, model, purpose, university, the hash of the prompt and
    schema (so a new prompt gets a new file), and `extra` for anything else the
    request depends on (the website, so two institutions with one name differ)."""
    return hashlib.sha256(f"{provider}|{purpose}|{prompt_hash}|{univ_label}|{model}|{extra}".encode()).hexdigest()


def _extract_extra(website: str, sample: Optional[int]) -> str:
    """The `extra` part of an extraction cache key. Without a sample number it is the
    website alone, so the keys of answers cached before samples existed do not
    change. Repeated samples of one request (Shuo's week 3) add `|sample=N`, so each
    sample is its own call with its own cache file, and a rerun replays it."""
    if sample is None:
        return website or ""
    if isinstance(sample, bool) or not isinstance(sample, int) or sample < 1:
        raise ValueError(f"sample must be a whole number of 1 or more, not {sample!r}")
    return f"{website or ''}|sample={sample}"


def _extract_key_extra(provider: str, website: str, sample: Optional[int]) -> str:
    """The `extra` part of an extraction cache key for one provider. Sampled Gemini
    calls run with thinking off (see extract_divisions_gemini), and their key says so."""
    extra = _extract_extra(website, sample)
    if provider == "gemini" and sample is not None:
        extra += "|thinking_budget=0"
    return extra


def extract_cache_key(provider: str, univ_label: str, website: str, sample: Optional[int] = None) -> str:
    """The cache key an extract_divisions_<provider>() call uses with the current models."""
    model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL, "gemini": config.GEMINI_MODEL}[provider]
    return _cache_key(univ_label, provider, model, extra=_extract_key_extra(provider, website, sample))


JUDGE_PROMPT_HASH = _prompt_hash(JUDGE_PROMPT_TEMPLATE, JUDGE_KEEP_SCHEMA)
VERIFY_PROMPT_HASH = _prompt_hash(VERIFY_PROMPT_TEMPLATE, VERIFY_SCHEMA)


def verify_prompt(unit: str, parent: str, piece: str, piece_no: int = 1, pieces: int = 1) -> str:
    """The verifier prompt for one piece of a saved page. Pure."""
    note = ("The page text below is the whole page." if pieces == 1 else
            f"The page is long, so it is split into {pieces} overlapping pieces. This is piece {piece_no} of "
            f"{pieces}. Judge this piece only: if this piece does not name the unit, answer unsupported.")
    return (VERIFY_PROMPT_TEMPLATE.replace("UNIT", unit).replace("PARENT", parent)
            .replace("PIECE_NOTE", note).replace("PAGE_TEXT", piece))


def verify_cache_key(provider: str, unit: str, parent: str, piece: str, piece_no: int, pieces: int) -> str:
    """Cache key of one verifier call: provider, model, the verify prompt, the claim, the
    hash of the piece text, the piece's place, and the output budget. Gemini's key also
    says thinking is off. Anthropic's key says temperature 0, because its first requests
    left the temperature out (review of pull request 29), so an older answer is not reused."""
    model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL, "gemini": config.GEMINI_MODEL}[provider]
    piece_hash = hashlib.sha256(piece.encode()).hexdigest()[:16]
    extra = f"parent={parent}|piece={piece_hash}|{piece_no}/{pieces}|max_tokens={VERIFY_MAX_TOKENS}"
    if provider == "gemini":
        extra += "|thinking_budget=0"
    if provider == "anthropic":
        extra += "|temperature=0"
    return _cache_key(unit, provider, model, purpose="verify", prompt_hash=VERIFY_PROMPT_HASH, extra=extra)


def parse_verify_answer(raw_text: Optional[str]) -> Dict[str, str]:
    """{verdict, quote, reason} from a verifier's raw text (the JSON may be wrapped in
    markdown). Raises ValueError when the answer is empty, not JSON, or the verdict is
    not one of VERIFY_VERDICTS."""
    if not raw_text:
        raise ValueError("Empty response text")
    match = re.search(r"\{[\s\S]*\}", raw_text)
    payload = _parse_json_text(match.group(0) if match else raw_text)
    if not isinstance(payload, dict) or payload.get("verdict") not in VERIFY_VERDICTS:
        raise ValueError("verifier answer: no valid verdict")
    quote, reason = payload.get("quote") or "", payload.get("reason") or ""
    if not isinstance(quote, str) or not isinstance(reason, str):
        raise ValueError("verifier answer: quote and reason must be text")
    return {"verdict": payload["verdict"], "quote": quote, "reason": reason}


def _verify_request(provider: str, model: str, prompt: str):
    """Send one verifier prompt with the JSON schema. Returns (raw SDK response, answer text)."""
    if provider == "openai":
        resp = _get_openai_client().with_options(**_client_options()).responses.create(
            model=model, input=[{"role": "user", "content": prompt}], temperature=0,
            text={"format": {"type": "json_schema", "name": "verify", "schema": VERIFY_SCHEMA, "strict": True}},
            max_output_tokens=VERIFY_MAX_TOKENS, store=False)
        return resp, (resp.output_text if resp.output else None)
    if provider == "anthropic":
        resp = _get_anthropic_client().with_options(**_client_options()).messages.create(
            model=model, max_tokens=VERIFY_MAX_TOKENS, temperature=0,
            messages=[{"role": "user", "content": prompt + "\n\nReturn only a JSON object with keys verdict, quote, reason."}])
        text = "".join(getattr(b, "text", "") or "" for b in (resp.content or []) if getattr(b, "type", "") == "text")
        return resp, (text or None)
    if provider == "gemini":
        from google.genai import types as genai_types
        resp = _get_gemini_client().models.generate_content(
            model=model, contents=[genai_types.Content(parts=[genai_types.Part.from_text(text=prompt)])],
            config=genai_types.GenerateContentConfig(
                max_output_tokens=VERIFY_MAX_TOKENS, temperature=0,
                response_mime_type="application/json",
                thinking_config=genai_types.ThinkingConfig(thinking_budget=0),
                http_options=_gemini_http_options()))
        return resp, (resp.text or None)
    raise ValueError(f"Unknown verifier provider: {provider}")


DEPT_JUDGE_PROMPT_HASH = _prompt_hash(DEPT_JUDGE_PROMPT_TEMPLATE, JUDGE_KEEP_SCHEMA)
JUDGE_LEVELS = {"school": (JUDGE_PROMPT_TEMPLATE, "UNIVERSITY", JUDGE_PROMPT_HASH),
                "department": (DEPT_JUDGE_PROMPT_TEMPLATE, "SCHOOL", DEPT_JUDGE_PROMPT_HASH)}
JUDGE_SAMPLED_MAX_TOKENS = 2048


def _list_hash(names: List[str]) -> str:
    """Hash of a list of names in its order: a list in another order has another hash."""
    return hashlib.sha256(json.dumps(list(names)).encode()).hexdigest()[:16]


def judge_cache_key(provider: str, univ_label: str, candidates: List[str], sample: int,
                    level: str = "school", order: str = "") -> str:
    """The cache key of one sampled judge call (Shuo's week 4): provider, model, the
    judge prompt, the university, the list in its order, the sample number, and the
    output budget. Gemini's key also says thinking is off. A list that reads the same
    in reverse (one name) is the same in order A and order B, so its key also holds
    the order; other keys do not, so they stay as they were."""
    if isinstance(sample, bool) or not isinstance(sample, int) or sample < 1:
        raise ValueError(f"sample must be a whole number of 1 or more, not {sample!r}")
    model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL, "gemini": config.GEMINI_MODEL}[provider]
    extra = f"list={_list_hash(candidates)}|sample={sample}|max_tokens={JUDGE_SAMPLED_MAX_TOKENS}"
    if provider == "gemini":
        extra += "|thinking_budget=0"
    if order and list(candidates) == list(reversed(candidates)):
        extra += f"|order={order}"
    return _cache_key(univ_label, provider, model, purpose="judge", prompt_hash=JUDGE_LEVELS[level][2], extra=extra)


def parse_judge_answer(raw_text: Optional[str]) -> List[str]:
    """The names a judge kept, from its raw text. The JSON may be wrapped in markdown.
    Raises ValueError when the answer is empty, not JSON, or 'keep' is not a list of
    strings."""
    if not raw_text:
        raise ValueError("Empty response text")
    match = re.search(r"\{[\s\S]*\}", raw_text)
    payload = _parse_json_text(match.group(0) if match else raw_text)
    kept = payload.get("keep") if isinstance(payload, dict) else None
    if not isinstance(kept, list) or not all(isinstance(k, str) for k in kept):
        raise ValueError("judge answer: 'keep' is not a list of strings")
    return kept


def _judge_request(provider: str, model: str, prompt: str):
    """Send one judge prompt. Returns (raw SDK response, answer text)."""
    if provider == "openai":
        resp = _get_openai_client().with_options(**_client_options()).responses.create(
            model=model, input=[{"role": "user", "content": prompt}],
            text={"format": {"type": "json_schema", "name": "judge_keep", "schema": JUDGE_KEEP_SCHEMA}},
            max_output_tokens=JUDGE_SAMPLED_MAX_TOKENS, store=False)
        return resp, (resp.output_text if resp.output else None)
    if provider == "anthropic":
        resp = _get_anthropic_client().with_options(**_client_options()).messages.create(
            model=model, max_tokens=JUDGE_SAMPLED_MAX_TOKENS, messages=[{"role": "user", "content": prompt}])
        text = "".join(getattr(b, "text", "") or "" for b in (resp.content or []) if getattr(b, "type", "") == "text")
        return resp, (text or None)
    if provider == "gemini":
        from google.genai import types as genai_types
        resp = _get_gemini_client().models.generate_content(
            model=model, contents=[genai_types.Content(parts=[genai_types.Part.from_text(text=prompt)])],
            config=genai_types.GenerateContentConfig(
                max_output_tokens=JUDGE_SAMPLED_MAX_TOKENS,
                thinking_config=genai_types.ThinkingConfig(thinking_budget=0),
                http_options=_gemini_http_options()))
        return resp, (resp.text or None)
    raise ValueError(f"Unknown judge provider: {provider}")


# The llm_calls id behind the last judge_sampled() answer (None without a run log).
last_judge_call_id = None

# Cache files read or written since the last reset. A batch runner uses this to
# upload exactly the cache entries a run depended on, including old ones it reused.
cache_paths_touched: set = set()
# Called with the path of every cache file just written (an answer or its meta file).
# discover --depth 2 uploads each one to the run folder at once (replay.Recorder.upload_one),
# so a Cloud Run task that stops never loses an answer it paid for (week 8).
cache_write_hooks: list = []


def _after_cache_write(path: Path) -> None:
    for hook in list(cache_write_hooks):
        try:
            hook(path)
        except Exception as e:  # noqa: BLE001 - an upload problem never stops the run
            logger.warning("cache write hook failed for %s: %s", path.name, e)

# The provider whose answer the last extract_divisions_best_available() call used
# (None before any call, or when every provider failed). Recorded per university.
last_extraction_provider = None

# Run log ids (wikidata_discover/run_log.py) of the llm_calls rows behind the last
# extraction that returned units, and behind the last choose_match() decision. The
# discovery step copies them into each candidates row. None and [] when no run log
# is active.
last_extraction_call_id = None
last_match_call_ids: list = []

# Which extraction entry point is running, recorded in each call's request_config.
_extraction_mode = "single"


# ─────────────────────────  RUN LOG RECORDING  ─────────────────────────

def _record(**fields) -> Optional[str]:
    """Add one llm_calls row to the active run log. Returns its id, or None when no
    run log is active. Never raises: a logging problem must not stop a run."""
    from wikidata_discover import run_log
    log = run_log.current()
    if log is None:
        return None
    try:
        return log.record_llm_call(**fields)
    except Exception as e:  # noqa: BLE001
        logger.warning("run log: could not record an LLM call (%s: %s)", type(e).__name__, e)
        return None


def _raw_dump(resp: Any, text: Optional[str]) -> Optional[str]:
    """The full raw response as JSON text when the SDK object can give it (it keeps
    the web search calls and sources), else the plain response text."""
    try:
        dumped = resp.model_dump_json(indent=2)
        if isinstance(dumped, str):
            return dumped
    except Exception:  # noqa: BLE001
        pass
    return text


def _usage(resp: Any) -> Tuple[Optional[int], Optional[int]]:
    """(input tokens, output tokens) from an OpenAI, Anthropic, or Gemini response."""
    def as_int(v):
        return v if isinstance(v, int) and not isinstance(v, bool) else None
    usage = getattr(resp, "usage", None)
    if usage is not None:
        return as_int(getattr(usage, "input_tokens", None)), as_int(getattr(usage, "output_tokens", None))
    meta = getattr(resp, "usage_metadata", None)
    if meta is not None:
        return as_int(getattr(meta, "prompt_token_count", None)), as_int(getattr(meta, "candidates_token_count", None))
    return None, None


def _record_response(call: dict, resp: Any, text: Optional[str], attempt: int, t0: float,
                     error: Optional[str] = None) -> Optional[str]:
    """Record a call that returned. `call` holds provider, model, purpose, prompt,
    request_config, cache_key, prompt_hash. Done before the answer is parsed. `error`
    marks a response that arrived but is a failure (still pause_turn at the cap)."""
    tokens_in, tokens_out = _usage(resp)
    return _record(**call, raw_response=_raw_dump(resp, text), attempt=attempt, error=error,
                   tokens_in=tokens_in, tokens_out=tokens_out, latency_ms=int((time.time() - t0) * 1000))


def _record_error(call: dict, exc: Exception, attempt: int, t0: float) -> Optional[str]:
    return _record(**call, attempt=attempt, error=f"{type(exc).__name__}: {str(exc)[:500]}",
                   latency_ms=int((time.time() - t0) * 1000))


def _record_cache_hit(call: dict, key: str) -> Optional[str]:
    """Record an answer read from the cache. It points to the original call's prompt
    and raw response when the cache file has a .meta.json record of them."""
    return _record(**call, cache_hit=True, cached_from=_load_cache_meta(key))


def _meta_path(key: str) -> Path:
    return _CACHE_DIR / f"{key}.meta.json"


def _save_cache_meta(key: str, call_id: Optional[str]) -> None:
    """Next to a cache file, keep which call produced it and where its prompt and raw
    response are, so a later cache hit can point to them."""
    from wikidata_discover import run_log
    log = run_log.current()
    if not call_id or log is None:
        return
    meta = {"llm_call_id": call_id, "run_id": log.run_id, **log.text_paths.get(call_id, {})}
    path = _meta_path(key)
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=2))
    cache_paths_touched.add(path)
    _after_cache_write(path)


def _load_cache_meta(key: str) -> Optional[dict]:
    path = _meta_path(key)
    if not path.exists():
        return None
    try:
        meta = json.loads(path.read_text())
    except Exception:  # noqa: BLE001
        return None
    cache_paths_touched.add(path)
    return meta if isinstance(meta, dict) else None


def _extract_call(provider: str, model: str, key: str, prompt: dict, sample: Optional[int] = None,
                  **request) -> dict:
    """The fixed fields of one extraction call's llm_calls row."""
    return {"provider": provider, "model": model, "purpose": "extract", "prompt": prompt,
            "cache_key": key, "prompt_hash": EXTRACT_PROMPT_HASH,
            "request_config": {"extraction_mode": _extraction_mode, "sample": sample, **request}}


def chosen(items: List[Any]) -> List[Any]:
    """The (provider name, ...) entries to try: all of them, or only config.ONLY_PROVIDER."""
    return [i for i in items if config.ONLY_PROVIDER in (None, i[0])]


def available_providers() -> dict:
    """Which providers have a key right now, in call order. Recorded with every run so
    a replay with a different set of keys cannot pass for the same configuration."""
    return {"openai": bool(config.OPENAI_API_KEY), "anthropic": bool(config.ANTHROPIC_API_KEY),
            "gemini": bool(config.GOOGLE_API_KEY)}


def _load_cache(key: str) -> Optional[List[Dict[str, Any]]]:
    path = _CACHE_DIR / f"{key}.json"
    if path.exists():
        try:
            data = json.loads(path.read_text())
            cache_paths_touched.add(path)
            return data
        except Exception:
            pass
    return None


def _save_cache(key: str, units: List[Dict[str, Any]]) -> None:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _CACHE_DIR / f"{key}.json"
    path.write_text(json.dumps(units, indent=2))
    cache_paths_touched.add(path)
    _after_cache_write(path)


def _parse_json_text(text: str) -> Any:
    """Parse JSON text, raising on invalid JSON or empty input."""
    if not text:
        raise ValueError("Empty response text")
    return json.loads(text)


def _normalize_units(payload: Any) -> List[Dict[str, Any]]:
    """Extract and normalize units from provider response payload.

    Expects payload to be a dict with 'units' key containing a list.
    Returns normalized list or raises ValueError if structure is invalid.
    """
    if not isinstance(payload, dict):
        raise ValueError(f"Expected dict payload, got {type(payload).__name__}")

    units = payload.get("units")
    if not isinstance(units, list):
        raise ValueError(f"Expected 'units' to be a list, got {type(units).__name__ if units else 'None'}")

    # Normalize entries: wrap bare strings into dicts, validate all items are dicts.
    # The answer's one reference URL is kept on each unit as its source.
    reference = payload.get("reference") if isinstance(payload.get("reference"), str) else None
    result = []
    for itm in units:
        if isinstance(itm, str):
            itm = {"name": itm}
        elif not isinstance(itm, dict):
            raise ValueError(f"Invalid unit entry: expected string or dict, got {type(itm).__name__}: {itm}")
        if reference:
            itm = {**itm, "reference": itm.get("reference") or reference}
        result.append(itm)
    return result


class LLMHelper:
    """Multi-provider LLM extraction and matching helper."""

    @staticmethod
    def extract_divisions(univ_label: str, website: str) -> List[Dict[str, Any]]:
        """Extract top-level academic/administrative units for a university.

        Deprecated: use extract_divisions_best_available() for multi-provider support.
        Falls back to OpenAI-only extraction.
        """
        try:
            return LLMHelper.extract_divisions_openai(univ_label, website)
        except Exception as e:
            logger.error("extract_divisions (OpenAI fallback) failed: %s", e)
            return []

    @staticmethod
    def extract_divisions_openai(univ_label: str, website: str,
                                 sample: Optional[int] = None) -> List[Dict[str, Any]]:
        """Extract divisions using OpenAI API."""
        global last_extraction_call_id
        last_extraction_call_id = None
        model = config.LLM_MODEL
        key = _cache_key(univ_label, "openai", model, extra=_extract_extra(website, sample))
        messages = [
            {"role": "system", "content": SYSTEM_EXTRACT},
            {"role": "user", "content": f"{univ_label} -- {website}"}
        ]
        call = _extract_call("openai", model, key, {"input": messages, "schema": UNIVERSITY_UNITS_SCHEMA},
                             sample, tools=["web_search_preview"], store=False)
        cached = _load_cache(key)
        if cached is not None:
            logger.info("extract_divisions_openai: cache hit for %s", univ_label)
            last_extraction_call_id = _record_cache_hit(call, key)
            return cached

        client = _get_openai_client()

        for attempt in range(1, _EXTRACT_MAX_RETRIES + 1):
            if not enough_time_for_llm_call():
                logger.warning("extract_divisions_openai: deadline too close, not calling for %s", univ_label)
                break
            call_id, t0 = None, time.time()
            try:
                resp = client.with_options(**_client_options()).responses.create(
                    model=model,
                    input=messages,
                    tools=[{"type": "web_search_preview"}],
                    text={"format": {"type": "json_schema", "name": "university_units", "schema": UNIVERSITY_UNITS_SCHEMA}},
                    store=False
                )

                raw_text = resp.output_text if resp.output else None
                call_id = _record_response(call, resp, raw_text, attempt, t0)
                if not raw_text:
                    logger.warning(
                        "extract_divisions_openai attempt %d/%d: empty response for %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label,
                    )
                    continue

                try:
                    payload = _parse_json_text(raw_text)
                except json.JSONDecodeError as exc:
                    logger.error(
                        "extract_divisions_openai attempt %d/%d: JSON parse error for %s: %s\nRaw response: %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label, exc, raw_text[:500],
                    )
                    continue

                try:
                    result = _normalize_units(payload)
                except ValueError as exc:
                    logger.error(
                        "extract_divisions_openai attempt %d/%d: payload normalization error for %s: %s\nParsed payload: %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label, exc, json.dumps(payload)[:500],
                    )
                    continue

                _save_cache(key, result)
                _save_cache_meta(key, call_id)
                last_extraction_call_id = call_id
                return result

            except Exception as e:
                if call_id is None:
                    _record_error(call, e, attempt, t0)
                logger.error(
                    "extract_divisions_openai attempt %d/%d: API error for %s: %s",
                    attempt, _EXTRACT_MAX_RETRIES, univ_label, e
                )
                continue

        logger.error("extract_divisions_openai failed for %s after %d attempts", univ_label, _EXTRACT_MAX_RETRIES)
        return []

    @staticmethod
    def extract_divisions_anthropic(univ_label: str, website: str,
                                    sample: Optional[int] = None) -> List[Dict[str, Any]]:
        """Extract divisions using Anthropic Claude API."""
        global last_extraction_call_id
        last_extraction_call_id = None
        model = config.ANTHROPIC_MODEL
        key = _cache_key(univ_label, "anthropic", model, extra=_extract_extra(website, sample))
        messages = [{"role": "user", "content": f"{univ_label} -- {website}"}]
        call = _extract_call("anthropic", model, key, {"system": SYSTEM_EXTRACT, "messages": messages},
                             sample, tools=[], max_tokens=2048)
        cached = _load_cache(key)
        if cached is not None:
            logger.info("extract_divisions_anthropic: cache hit for %s", univ_label)
            last_extraction_call_id = _record_cache_hit(call, key)
            return cached

        client = _get_anthropic_client()

        for attempt in range(1, _EXTRACT_MAX_RETRIES + 1):
            if not enough_time_for_llm_call():
                logger.warning("extract_divisions_anthropic: deadline too close, not calling for %s", univ_label)
                break
            call_id, t0 = None, time.time()
            try:
                resp = client.with_options(**_client_options()).messages.create(
                    model=model,
                    max_tokens=2048,
                    system=SYSTEM_EXTRACT,
                    messages=messages
                )

                raw_text = resp.content[0].text if resp.content else None
                call_id = _record_response(call, resp, raw_text, attempt, t0)
                if not raw_text:
                    logger.warning(
                        "extract_divisions_anthropic attempt %d/%d: empty response for %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label,
                    )
                    continue

                # Try to extract JSON from response (may be wrapped in markdown)
                match = re.search(r'\{[\s\S]*\}', raw_text)
                json_text = match.group(0) if match else raw_text

                try:
                    payload = _parse_json_text(json_text)
                except json.JSONDecodeError as exc:
                    logger.error(
                        "extract_divisions_anthropic attempt %d/%d: JSON parse error for %s: %s\nRaw response: %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label, exc, raw_text[:500],
                    )
                    continue

                try:
                    result = _normalize_units(payload)
                except ValueError as exc:
                    logger.error(
                        "extract_divisions_anthropic attempt %d/%d: payload normalization error for %s: %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label, exc
                    )
                    continue

                _save_cache(key, result)
                _save_cache_meta(key, call_id)
                last_extraction_call_id = call_id
                return result

            except Exception as e:
                if call_id is None:
                    _record_error(call, e, attempt, t0)
                logger.error(
                    "extract_divisions_anthropic attempt %d/%d: API error for %s: %s",
                    attempt, _EXTRACT_MAX_RETRIES, univ_label, e
                )
                continue

        logger.error("extract_divisions_anthropic failed for %s after %d attempts", univ_label, _EXTRACT_MAX_RETRIES)
        return []

    @staticmethod
    def extract_divisions_gemini(univ_label: str, website: str,
                                 sample: Optional[int] = None) -> List[Dict[str, Any]]:
        """Extract divisions using Google Gemini API."""
        global last_extraction_call_id
        last_extraction_call_id = None
        model = config.GEMINI_MODEL
        # Gemini counts its thinking against max_output_tokens, and with thinking on most
        # answers were cut off after one or two units (finish reason MAX_TOKENS). Sampled
        # calls (Shuo's week 3) turn thinking off, and the cache key says so, so they never
        # read an answer made with thinking on. Calls without a sample are unchanged.
        thinking_off = sample is not None
        key = _cache_key(univ_label, "gemini", model, extra=_extract_key_extra("gemini", website, sample))
        prompt_text = f"System: {SYSTEM_EXTRACT}\n\nInput: {univ_label} -- {website}"
        call = _extract_call("gemini", model, key, {"text": prompt_text},
                             sample, tools=[], temperature=0.7, max_output_tokens=2048,
                             **({"thinking_budget": 0} if thinking_off else {}))
        cached = _load_cache(key)
        if cached is not None:
            logger.info("extract_divisions_gemini: cache hit for %s", univ_label)
            last_extraction_call_id = _record_cache_hit(call, key)
            return cached

        client = _get_gemini_client()

        for attempt in range(1, _EXTRACT_MAX_RETRIES + 1):
            if not enough_time_for_llm_call():
                logger.warning("extract_divisions_gemini: deadline too close, not calling for %s", univ_label)
                break
            call_id, t0 = None, time.time()
            try:
                from google.genai import types as genai_types

                resp = client.models.generate_content(
                    model=model,
                    contents=[
                        genai_types.Content(
                            parts=[
                                genai_types.Part.from_text(text=prompt_text)
                            ]
                        )
                    ],
                    config=genai_types.GenerateContentConfig(
                        temperature=0.7,
                        max_output_tokens=2048,
                        **({"thinking_config": genai_types.ThinkingConfig(thinking_budget=0)} if thinking_off else {}),
                        http_options=_gemini_http_options(),
                    ),
                )

                raw_text = resp.text if resp.text else None
                call_id = _record_response(call, resp, raw_text, attempt, t0)
                if not raw_text:
                    logger.warning(
                        "extract_divisions_gemini attempt %d/%d: empty response for %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label,
                    )
                    continue

                # Try to extract JSON from response (may be wrapped in markdown)
                match = re.search(r'\{[\s\S]*\}', raw_text)
                json_text = match.group(0) if match else raw_text

                try:
                    payload = _parse_json_text(json_text)
                except json.JSONDecodeError as exc:
                    logger.error(
                        "extract_divisions_gemini attempt %d/%d: JSON parse error for %s: %s\nRaw response: %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label, exc, raw_text[:500],
                    )
                    continue

                try:
                    result = _normalize_units(payload)
                except ValueError as exc:
                    logger.error(
                        "extract_divisions_gemini attempt %d/%d: payload normalization error for %s: %s",
                        attempt, _EXTRACT_MAX_RETRIES, univ_label, exc
                    )
                    continue

                _save_cache(key, result)
                _save_cache_meta(key, call_id)
                last_extraction_call_id = call_id
                return result

            except Exception as e:
                if call_id is None:
                    _record_error(call, e, attempt, t0)
                logger.error(
                    "extract_divisions_gemini attempt %d/%d: API error for %s: %s",
                    attempt, _EXTRACT_MAX_RETRIES, univ_label, e
                )
                continue

        logger.error("extract_divisions_gemini failed for %s after %d attempts", univ_label, _EXTRACT_MAX_RETRIES)
        return []

    @staticmethod
    def extract_divisions_best_available(univ_label: str, website: str) -> List[Dict[str, Any]]:
        """Extract divisions using the best available provider.

        Tries providers in order: OpenAI, Anthropic, Gemini.
        Falls back to next provider if current one fails or is not configured.
        Raises ValueError if no providers are available.
        """
        global last_extraction_provider, last_extraction_call_id, _extraction_mode
        last_extraction_provider = last_extraction_call_id = None
        _extraction_mode = f"only_{config.ONLY_PROVIDER}" if config.ONLY_PROVIDER else "best_available"
        try:
            return LLMHelper._best_available(univ_label, website)
        finally:
            _extraction_mode = "single"

    @staticmethod
    def _best_available(univ_label: str, website: str) -> List[Dict[str, Any]]:
        global last_extraction_provider
        providers = chosen([
            ("openai", LLMHelper.extract_divisions_openai),
            ("anthropic", LLMHelper.extract_divisions_anthropic),
            ("gemini", LLMHelper.extract_divisions_gemini),
        ])

        for provider_name, extractor in providers:
            try:
                logger.debug("Trying %s for extraction...", provider_name)
                result = extractor(univ_label, website)
                if result:  # Successfully extracted non-empty list
                    logger.info("extract_divisions_best_available: %s returned %d units", provider_name, len(result))
                    last_extraction_provider = provider_name
                    return result
                else:
                    logger.debug("extract_divisions_best_available: %s returned empty list", provider_name)
            except ValueError as e:
                # Provider not configured (missing key)
                logger.debug("extract_divisions_best_available: %s not available (%s)", provider_name, e)
                continue
            except Exception as e:
                logger.warning("extract_divisions_best_available: %s raised error (%s), trying next", provider_name, e)
                continue

        logger.error("extract_divisions_best_available: all providers failed, unavailable, or empty for %s", univ_label)
        if config.ONLY_PROVIDER:
            raise ValueError(f"{config.ONLY_PROVIDER} (run alone with --provider) returned no units for "
                             f"{univ_label!r}: it was not configured, failed, or answered with an empty list.")
        raise ValueError(
            f"No LLM provider returned any units for {univ_label!r}: each one was not "
            f"configured, failed, or answered with an empty list (an empty list usually "
            f"means the item is not a university). Configure at least one of "
            f"OPENAI_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY if none is set."
        )

    @staticmethod
    def extract_divisions_ensemble(univ_label: str, website: str) -> List[Dict[str, Any]]:
        """Extract divisions using ensemble: generate from OpenAI + Anthropic, judge with Gemini.

        Returns union of kept names from judge, or empty list if any step fails.
        """
        global _extraction_mode
        _extraction_mode = "ensemble"
        try:
            return LLMHelper._ensemble(univ_label, website)
        finally:
            _extraction_mode = "single"

    @staticmethod
    def _ensemble(univ_label: str, website: str) -> List[Dict[str, Any]]:
        try:
            openai_units = LLMHelper.extract_divisions_openai(univ_label, website)
            openai_names = [u.get("name") or u.get("unit") for u in openai_units if u.get("name") or u.get("unit")]
        except Exception as e:
            logger.error("ensemble: OpenAI extraction failed: %s", e)
            openai_names = []

        try:
            anthropic_units = LLMHelper.extract_divisions_anthropic(univ_label, website)
            anthropic_names = [u.get("name") or u.get("unit") for u in anthropic_units if u.get("name") or u.get("unit")]
        except Exception as e:
            logger.error("ensemble: Anthropic extraction failed: %s", e)
            anthropic_names = []

        if not openai_names and not anthropic_names:
            logger.error("ensemble: both generators failed for %s", univ_label)
            return []

        # Union of both extractions
        union = _union_names(openai_names, anthropic_names)
        if not union:
            logger.warning("ensemble: union is empty after merging for %s", univ_label)
            return []

        # Judge the union with Gemini
        try:
            kept = LLMHelper.judge_union(univ_label, union, "gemini")
        except Exception as e:
            logger.error("ensemble: judge failed for %s: %s", univ_label, e)
            kept = union  # Fall back to union if judge fails

        # Deduplicate and restrict to original union
        result = []
        seen = set()
        for name in kept:
            if name not in seen and any(_names_match(name, u) for u in union):
                seen.add(name)
                result.append({"name": name})

        return result

    @staticmethod
    def judge_union(univ_label: str, candidates: List[str], judge_provider: str) -> List[str]:
        """Use a judge provider to filter candidates to real top-level units.

        Returns list of approved unit names.
        """
        if not candidates:
            return []

        candidates_list = "\n".join(f"- {c}" for c in candidates)
        prompt = JUDGE_PROMPT_TEMPLATE.replace("UNIVERSITY", univ_label).replace("UNITS_LIST", candidates_list)
        model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL,
                 "gemini": config.GEMINI_MODEL}.get(judge_provider)
        call = {"provider": judge_provider, "model": model, "purpose": "judge",
                "prompt": {"text": prompt, "candidates": candidates},
                "prompt_hash": _prompt_hash(prompt, JUDGE_KEEP_SCHEMA),
                "request_config": {"max_output_tokens": 1024, "tools": []}}
        t0 = time.time()

        if judge_provider == "openai":
            try:
                client = _get_openai_client()
                resp = client.responses.create(
                    model=config.LLM_MODEL,
                    input=[{"role": "user", "content": prompt}],
                    text={"format": {"type": "json_schema", "name": "judge_keep", "schema": JUDGE_KEEP_SCHEMA}},
                    max_output_tokens=1024,
                    store=False
                )
                raw_text = resp.output_text if resp.output else None
                _record_response(call, resp, raw_text, 1, t0)
            except Exception as e:
                _record_error(call, e, 1, t0)
                logger.error("judge_union (OpenAI) failed: %s", e)
                raise

        elif judge_provider == "anthropic":
            recorded = None
            try:
                client = _get_anthropic_client()
                resp = client.messages.create(
                    model=config.ANTHROPIC_MODEL,
                    max_tokens=1024,
                    messages=[{"role": "user", "content": prompt}]
                )
                raw_text = resp.content[0].text if resp.content else None
                recorded = _record_response(call, resp, raw_text, 1, t0)
                # Extract JSON if wrapped in markdown
                match = re.search(r'\{[\s\S]*\}', raw_text) if raw_text else None
                raw_text = match.group(0) if match else raw_text
            except Exception as e:
                if recorded is None:
                    _record_error(call, e, 1, t0)
                logger.error("judge_union (Anthropic) failed: %s", e)
                raise

        elif judge_provider == "gemini":
            recorded = None
            try:
                client = _get_gemini_client()
                from google.genai import types as genai_types
                resp = client.models.generate_content(
                    model=config.GEMINI_MODEL,
                    contents=[genai_types.Content(parts=[genai_types.Part.from_text(text=prompt)])],
                    config=genai_types.GenerateContentConfig(max_output_tokens=1024, http_options=_gemini_http_options()),
                )
                raw_text = resp.text if resp.text else None
                recorded = _record_response(call, resp, raw_text, 1, t0)
                # Extract JSON if wrapped in markdown
                match = re.search(r'\{[\s\S]*\}', raw_text) if raw_text else None
                raw_text = match.group(0) if match else raw_text
            except Exception as e:
                if recorded is None:
                    _record_error(call, e, 1, t0)
                logger.error("judge_union (Gemini) failed: %s", e)
                raise
        else:
            raise ValueError(f"Unknown judge provider: {judge_provider}")

        try:
            payload = _parse_json_text(raw_text)
            kept = payload.get("keep", [])
            if not isinstance(kept, list):
                raise ValueError(f"judge_union: 'keep' field is not a list, got {type(kept).__name__}")
            # Validate each element is a string
            for i, item in enumerate(kept):
                if not isinstance(item, str):
                    raise ValueError(f"judge_union: 'keep[{i}]' is not a string, got {type(item).__name__}: {item}")
            return kept
        except Exception as e:
            logger.error("judge_union: failed to parse judge response: %s", e)
            raise

    @staticmethod
    def judge_sampled(univ_label: str, candidates: List[str], judge_provider: str, sample: int,
                      order: str = "", level: str = "school") -> Optional[List[str]]:
        """One sampled run of the judge (Shuo's week 4): the same prompt as judge_union,
        with the list in the order given. The order of the list and the sample number are
        part of the cache key, so each (order, sample) is its own call and a rerun replays
        it. Gemini runs with thinking off, as in the sampled extraction. Returns the names
        the judge kept, or None when no attempt gave a valid answer (nothing is cached)."""
        global last_judge_call_id
        last_judge_call_id = None
        if not candidates:
            return []
        model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL,
                 "gemini": config.GEMINI_MODEL}[judge_provider]
        key = judge_cache_key(judge_provider, univ_label, candidates, sample, level, order)
        template, slot, prompt_hash = JUDGE_LEVELS[level]
        prompt = template.replace(slot, univ_label).replace("UNITS_LIST", "\n".join(f"- {c}" for c in candidates))
        request = {"max_output_tokens": JUDGE_SAMPLED_MAX_TOKENS, "tools": [], "sample": sample,
                   "order": order, "list_hash": _list_hash(candidates), "level": level}
        if judge_provider == "gemini":
            request["thinking_budget"] = 0
        call = {"provider": judge_provider, "model": model, "purpose": "judge",
                "prompt": {"text": prompt, "candidates": list(candidates)}, "cache_key": key,
                "prompt_hash": prompt_hash, "request_config": request}
        cached = _load_cache(key)
        if isinstance(cached, dict) and isinstance(cached.get("keep"), list):
            last_judge_call_id = _record_cache_hit(call, key)
            return list(cached["keep"])

        for attempt in range(1, _EXTRACT_MAX_RETRIES + 1):
            if not enough_time_for_llm_call():
                logger.warning("judge_sampled: deadline too close, not calling for %s", univ_label)
                break
            call_id, t0 = None, time.time()
            try:
                resp, raw_text = _judge_request(judge_provider, model, prompt)
                call_id = _record_response(call, resp, raw_text, attempt, t0)
                kept = parse_judge_answer(raw_text)
            except Exception as e:  # noqa: BLE001
                if call_id is None:
                    _record_error(call, e, attempt, t0)
                logger.warning("judge_sampled (%s) attempt %d/%d for %s failed: %s",
                               judge_provider, attempt, _EXTRACT_MAX_RETRIES, univ_label, e)
                continue
            _save_cache(key, {"keep": kept})
            _save_cache_meta(key, call_id)
            last_judge_call_id = call_id
            return kept
        return None

    @staticmethod
    def verify_piece(provider: str, unit: str, parent: str, piece: str, piece_no: int = 1,
                     pieces: int = 1) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
        """One verifier call (Shuo's week 6) on one piece of a saved page. Returns
        ({verdict, quote, reason}, llm_call_id), or (None, None) when no attempt gave a
        valid answer (nothing is cached). The quote is not checked here: the caller
        checks it against the saved page."""
        model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL,
                 "gemini": config.GEMINI_MODEL}[provider]
        key = verify_cache_key(provider, unit, parent, piece, piece_no, pieces)
        prompt = verify_prompt(unit, parent, piece, piece_no, pieces)
        request = {"max_output_tokens": VERIFY_MAX_TOKENS, "tools": [], "temperature": 0,
                   "piece": piece_no, "pieces": pieces}
        if provider == "gemini":
            request["thinking_budget"] = 0
        call = {"provider": provider, "model": model, "purpose": "verify",
                "prompt": {"text": prompt, "unit": unit, "parent": parent}, "cache_key": key,
                "prompt_hash": VERIFY_PROMPT_HASH, "request_config": request}
        cached = _load_cache(key)
        if isinstance(cached, dict) and cached.get("verdict") in VERIFY_VERDICTS:
            return dict(cached), _record_cache_hit(call, key)
        for attempt in range(1, _EXTRACT_MAX_RETRIES + 1):
            if not enough_time_for_llm_call():
                logger.warning("verify_piece: deadline too close, not calling for %s", unit)
                break
            call_id, t0 = None, time.time()
            try:
                resp, raw_text = _verify_request(provider, model, prompt)
                call_id = _record_response(call, resp, raw_text, attempt, t0)
                answer = parse_verify_answer(raw_text)
            except Exception as e:  # noqa: BLE001
                if call_id is None:
                    _record_error(call, e, attempt, t0)
                logger.warning("verify_piece (%s) attempt %d/%d for %s failed: %s",
                               provider, attempt, _EXTRACT_MAX_RETRIES, unit, e)
                continue
            _save_cache(key, answer)
            _save_cache_meta(key, call_id)
            return answer, call_id
        return None, None

    @staticmethod
    def choose_match(candidate: str, univ_label: str, children: List[Tuple[str, str]]) -> Optional[Tuple[str, str]]:
        """Return (qid,label) if LLM says the candidate matches one of the children, else None.

        Uses best available provider for matching. Every call, and every decision read
        from the cache, is recorded in the run log with the full list of choices shown;
        their ids are left in last_match_call_ids.
        """
        global last_match_call_ids
        last_match_call_ids = []
        if not children:
            return None

        # Compose numbered list for prompt
        listing_lines = [
            f"[{i+1}] {qid} -- {label}" for i, (qid, label) in enumerate(children)
        ]
        listing = "\n".join(listing_lines)

        prompt = (
            MATCH_TEMPLATE.replace("CANDIDATE", candidate).replace(
                "UNIVERSITY", univ_label
            )
            + "\n\nExisting units:\n"
            + listing
        )

        # Try providers in order (only the one given with --provider, if any)
        providers = chosen([
            ("openai", _get_openai_client, config.LLM_MODEL),
            ("anthropic", _get_anthropic_client, config.ANTHROPIC_MODEL),
            ("gemini", _get_gemini_client, config.GEMINI_MODEL),
        ])

        # A match decision is cached on the full prompt (candidate, university, and
        # the exact list of choices), the models in use, and which providers are
        # configured, so a retry of the same university repeats no paid call and
        # cannot flip an earlier decision. A decision that a fallback provider made
        # while the preferred one was failing is not reused once the preferred one
        # is configured again: it is asked afresh and the new answer replaces it.
        configured = [n for n, on in available_providers().items() if on and config.ONLY_PROVIDER in (None, n)]
        match_hash = _prompt_hash(prompt)
        match_key = _cache_key(univ_label, "match", "|".join(m for _, _, m in providers),
                               purpose="match", prompt_hash=match_hash, extra=",".join(configured))
        # What the run log keeps as this call's prompt: the exact text, and the same
        # choices as a list, so a reviewer sees every Wikidata item the model chose from.
        logged_prompt = {"text": prompt, "candidate": candidate, "university": univ_label,
                         "choices": [{"n": i + 1, "qid": q, "label": l} for i, (q, l) in enumerate(children)]}

        def call_fields(provider_name, model, **request):
            return {"provider": provider_name, "model": model, "purpose": "match", "prompt": logged_prompt,
                    "cache_key": match_key, "prompt_hash": match_hash,
                    "request_config": {"configured_providers": configured, "tools": [], **request}}

        cached = _load_cache(match_key)
        fallback_cached = None
        if isinstance(cached, dict) and "answer" in cached:
            cached_model = dict((n, m) for n, _, m in providers).get(cached.get("provider"))
            cached_call = call_fields(cached.get("provider"), cached_model)
            if not configured or cached.get("provider") == configured[0]:
                last_match_call_ids.append(_record_cache_hit(cached_call, match_key))
                return parse_match_answer(cached["answer"], children)
            # A fallback provider decided while the preferred one was failing. Ask
            # the preferred one again; if it still fails, the cached decision stands
            # rather than paying a fallback provider a second time for a new one.
            fallback_cached = cached
            logger.info("choose_match: cached answer came from %s, not the preferred %s; asking it again",
                        cached.get("provider"), configured[0])

        deadline_hit = False
        for provider_name, get_client, model in providers:
            if fallback_cached is not None and provider_name != configured[0]:
                logger.info("choose_match: %s still gives no answer; keeping the cached %s decision",
                            configured[0], fallback_cached.get("provider"))
                last_match_call_ids.append(_record_cache_hit(cached_call, match_key))
                return parse_match_answer(fallback_cached["answer"], children)
            if not enough_time_for_llm_call():
                logger.warning("choose_match: deadline too close, not calling for candidate '%s'", candidate)
                deadline_hit = True
                break
            call, call_id, t0 = None, None, time.time()
            try:
                if provider_name == "openai":
                    client = get_client().with_options(**_client_options())
                    call, t0 = call_fields(provider_name, model, max_output_tokens=16), time.time()
                    resp = client.responses.create(
                        model=model,
                        input=[{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
                        max_output_tokens=16,
                    )
                    answer = (resp.output_text or "").strip()

                elif provider_name == "anthropic":
                    client = get_client().with_options(**_client_options())
                    call, t0 = call_fields(provider_name, model, max_tokens=16), time.time()
                    resp = client.messages.create(
                        model=model,
                        max_tokens=16,
                        messages=[{"role": "user", "content": prompt}]
                    )
                    answer = (resp.content[0].text if resp.content else "").strip()

                elif provider_name == "gemini":
                    client = get_client()
                    call, t0 = call_fields(provider_name, model, max_output_tokens=32, thinking_budget=0), time.time()
                    from google.genai import types as genai_types
                    # One token is wanted. Gemini counts its thinking against
                    # max_output_tokens and answers with nothing when thinking uses
                    # it all, so thinking is off for this classification.
                    resp = client.models.generate_content(
                        model=model,
                        contents=[genai_types.Content(parts=[genai_types.Part.from_text(text=prompt)])],
                        config=genai_types.GenerateContentConfig(
                            max_output_tokens=32, http_options=_gemini_http_options(),
                            thinking_config=genai_types.ThinkingConfig(thinking_budget=0)),
                    )
                    answer = (resp.text or "").strip()

                call_id = _record_response(call, resp, answer, 1, t0)
                last_match_call_ids.append(call_id)
                if not answer:
                    logger.debug("choose_match (%s): empty response for candidate '%s'", provider_name, candidate)
                    continue

                if answer.upper() == "NONE":
                    logger.debug("choose_match (%s): returned NONE for candidate '%s'", provider_name, candidate)
                    _save_cache(match_key, {"answer": "NONE", "provider": provider_name})
                    _save_cache_meta(match_key, call_id)
                    return None

                parsed = parse_match_answer(answer, children)
                if parsed is not None:
                    _save_cache(match_key, {"answer": answer, "provider": provider_name})
                    _save_cache_meta(match_key, call_id)
                    return parsed

                logger.debug("choose_match (%s): answer '%s' did not match any child QID", provider_name, answer)
                continue

            except ValueError as e:
                # Provider not configured (no call was made), or a call that failed
                if call is not None and call_id is None:
                    last_match_call_ids.append(_record_error(call, e, 1, t0))
                logger.debug("choose_match: %s not available (%s)", provider_name, e)
                continue
            except Exception as e:
                if call is not None and call_id is None:
                    last_match_call_ids.append(_record_error(call, e, 1, t0))
                logger.warning("choose_match: %s failed (%s), trying next provider", provider_name, e)
                continue

        if deadline_hit:
            # Not an answer: nobody was asked. Returning None here would make the
            # candidate "missing" and export a possible duplicate. Fail the attempt
            # instead; the university is retried in a later slice.
            raise LLMDeadline(f"no time left to match candidate {candidate!r} before the deadline")
        # Not an answer either: every provider failed or said nothing. None would make
        # the candidate "missing" and export a possible duplicate.
        raise LLMUnavailable(f"no provider could judge candidate {candidate!r}")


    @staticmethod
    def extract_subunits(unit: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The direct sub-units of one unit (a university or a school), each with a name,
        a type, a website, one source URL, and a country with the page or address that
        shows it. Tries the providers in order, or only config.ONLY_PROVIDER, and returns
        the first answer that parsed, also when its list is empty (no sub-units). Each
        provider searches the web while it answers.

        unit: {"qid", "label", "parent_label", "website", "country"} from Wikidata.
        Sets last_subunit_provider and last_subunit_call_ids. Raises ValueError when no
        provider gave an answer that parsed, and LLMDeadline when a pause_turn
        continuation was stopped for the deadline."""
        global last_subunit_provider, last_subunit_call_ids
        last_subunit_provider, last_subunit_call_ids = None, []
        mode = f"only_{config.ONLY_PROVIDER}" if config.ONLY_PROVIDER else "best_available"
        # Anthropic first here: on Stern it found all 10 units of Shuo's ground truth in
        # 55 s, and OpenAI found 5 (week 4 experiments). discover keeps its own order.
        for provider in chosen([(p,) for p in SUBUNIT_PROVIDER_ORDER]):
            try:
                units, call_ids = _subunits_from(provider[0], unit, mode)
            except ValueError as e:      # no key for this provider
                logger.debug("extract_subunits: %s not available (%s)", provider[0], e)
                continue
            # A parsed answer ends the search, even with no units: it is valid, and asking
            # another provider would only add cost. Only an answer that did not parse falls back.
            if units is not None:
                last_subunit_provider, last_subunit_call_ids = provider[0], call_ids
                return units
        who = f"{config.ONLY_PROVIDER} (run alone with --provider)" if config.ONLY_PROVIDER else "No provider"
        raise ValueError(f"{who} returned no usable sub-unit answer for {unit.get('label')!r} ({unit.get('qid')}).")

def parse_match_answer(answer: str, children: List[Tuple[str, str]]) -> Optional[Tuple[str, str]]:
    """Turn a choose_match reply into (qid, label), ("ORPHAN:" + qid, label), or None.

    The model replies with a bare QID, ORPHAN:QID, or NONE. The QID must be one of the
    offered children; anything else is treated as no match. Pure function, unit tested.
    """
    token = (answer or "").strip().split()[0] if (answer or "").strip() else ""
    if not token or token.upper() == "NONE":
        return None
    orphan = False
    if token.upper().startswith("ORPHAN:"):
        orphan = True
        token = token.split(":", 1)[1].strip()
    token = token.upper()
    for qid, label in children:
        if qid.upper() == token:
            return (f"ORPHAN:{qid}", label) if orphan else (qid, label)
    return None


def _union_names(names_a: List[str], names_b: List[str]) -> List[str]:
    """Compute union of names, deduplicating fuzzy matches."""
    result = []
    for name in names_a + names_b:
        if not any(_names_match(name, r) for r in result):
            result.append(name)
    return result


# ─────────────────────────  SUB-UNITS (week 4)  ─────────────────────────

SUBUNIT_TYPES = ("school", "department", "program", "center", "campus", "office", "other")
# Panos's scope rule (2026-10-29): offices are out; centers and "other" need a person.
SUBUNIT_IN_SCOPE = {"school": "yes", "department": "yes", "program": "yes", "campus": "yes",
                    "office": "no", "center": "check", "other": "check"}

SYSTEM_SUBUNITS = (
    "You list the organizational sub-units of one academic unit, for a database of university "
    "structures. The input gives the unit, the university it belongs to, its website, and the "
    "country Wikidata has for it.\n"
    "List the direct sub-units only, one level down. For a university: its schools, colleges, "
    "faculties, and campuses. For a school or college: its departments, the degree programs that "
    "are not part of a listed department, its research centers, its campuses, and its offices.\n"
    "Do not list courses, majors, or concentrations inside a department. Do not invent units.\n"
    "Search the web to find and check each unit. For each unit give:\n"
    "- name: the name the unit uses for itself.\n"
    "- unit_type: one of school, department, program, center, campus, office, other.\n"
    "- website: the unit's own website, or null.\n"
    "- source_url: one page, on an official site of the university when possible, that names this "
    "unit as part of the parent unit. Give the exact URL you saw. Use null if you found none.\n"
    "- country: the country where the unit is, in English. Do not copy the parent's country: a "
    "unit can be in another country (NYU Abu Dhabi is in the United Arab Emirates).\n"
    "- country_source: the URL of a page, or the street address, that shows that country.\n"
    "Reply with one JSON object and nothing else: {\"units\": [ ... ]}."
)

SUBUNITS_SCHEMA = {
    "type": "object",
    "properties": {
        "units": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "unit_type": {"type": "string", "enum": list(SUBUNIT_TYPES)},
                    "website": {"type": ["string", "null"]},
                    "source_url": {"type": ["string", "null"]},
                    "country": {"type": ["string", "null"]},
                    "country_source": {"type": ["string", "null"]},
                },
                "required": ["name", "unit_type", "website", "source_url", "country", "country_source"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["units"],
    "additionalProperties": False,
}

SUBUNIT_PROMPT_HASH = _prompt_hash(SYSTEM_SUBUNITS, SUBUNITS_SCHEMA)
SUBUNIT_PROVIDER_ORDER = ("anthropic", "openai", "gemini")
SUBUNIT_MAX_SEARCHES = 5         # web searches per request (Anthropic max_uses, OpenAI max_tool_calls)
# The basic Anthropic search tool. The newer web_search_20260209 filters results by running
# code: on Stern it made 46 code-execution steps for 3 searches (552k input tokens, 808 s).
ANTHROPIC_SEARCH_TOOL = "web_search_20250305"


def subunit_tools(provider: str) -> list:
    """The search tool each provider gets, with the current search limit (Gemini has none)."""
    return {"openai": [{"type": "web_search_preview"}],
            "anthropic": [{"type": ANTHROPIC_SEARCH_TOOL, "name": "web_search", "max_uses": SUBUNIT_MAX_SEARCHES}],
            "gemini": [{"google_search": {}}]}[provider]
SUBUNIT_MAX_TOKENS = 16000
SUBUNIT_SAMPLE: Optional[int] = None   # set by subunits --sample N; part of the cache key when set
SUBUNIT_TIMEOUT_S = 600          # one request; a web search over a whole school takes minutes
_MAX_CONTINUATIONS = 3           # Anthropic pause_turn resumptions per request

last_subunit_provider: Optional[str] = None
last_subunit_call_ids: list = []


def subunit_input(unit: Dict[str, Any]) -> str:
    """The user message of a sub-unit request. Pure."""
    return (f"Unit: {unit.get('label')} ({unit.get('qid')})\n"
            f"Part of: {unit.get('parent_label') or 'none (this unit is the university)'}\n"
            f"Website: {unit.get('website') or 'unknown'}\n"
            f"Country on Wikidata (a first guess only): {unit.get('country') or 'unknown'}")


def json_with_units(text: str) -> Any:
    """The last JSON object in `text` that has a "units" key. The model may write a
    sentence or a code fence around it. Raises ValueError when there is none. Pure."""
    if not text:
        raise ValueError("empty response text")
    decoder, found = json.JSONDecoder(), None
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "units" in obj:
            found = obj
    if found is None:
        raise ValueError("no JSON object with a 'units' key in the response")
    return found


def _http_url(value: Any) -> Optional[str]:
    v = value.strip() if isinstance(value, str) else ""
    return v if re.match(r"^https?://\S+$", v, re.I) else None


class SubunitsIncomplete(ValueError):
    """The provider's answer is not usable: still pause_turn after the last continuation,
    or a nonempty "units" list with no valid member. A provider failure like an answer
    that does not parse: it is never cached, the next provider may answer, and with
    --provider the step fails."""


def _same_unit_urls(a: Tuple[Optional[str], Optional[str]], b: Tuple[Optional[str], Optional[str]]) -> bool:
    """True when two same-name units are one unit: their URL sets {source_url, website}
    overlap (ignoring empty values and a final "/"), so a URL given as one row's source
    and the other's website counts, or neither row has any URL. Two units with the same
    name and different pages are both kept. Pure."""
    def urls(pair):
        return {u.rstrip("/") for u in pair if u}
    ua, ub = urls(a), urls(b)
    if not ua and not ub:
        return True
    return bool(ua & ub)


def normalize_subunits(payload: Any) -> List[Dict[str, Any]]:
    """Clean one answer: a known type ("other" otherwise), http(s) URLs only, one row per
    unit (a repeated name is dropped only when its URLs overlap an earlier row's, see
    _same_unit_urls), the in_scope value of Panos's rule, and a no_url flag. {"units": []}
    is a valid empty answer; a nonempty list with no valid member raises
    SubunitsIncomplete. Pure."""
    if not isinstance(payload, dict) or not isinstance(payload.get("units"), list):
        raise ValueError("expected an object with a 'units' list")
    out, seen = [], {}           # casefolded name -> [(source_url, website)] of units kept
    for u in payload["units"]:
        if not isinstance(u, dict) or not str(u.get("name") or "").strip():
            continue
        name = " ".join(str(u["name"]).split())
        source, website = _http_url(u.get("source_url")), _http_url(u.get("website"))
        if any(_same_unit_urls((source, website), earlier) for earlier in seen.get(name.casefold(), [])):
            continue
        seen.setdefault(name.casefold(), []).append((source, website))
        t = str(u.get("unit_type") or "").strip().lower()
        t = t if t in SUBUNIT_TYPES else "other"
        country_source = u.get("country_source")
        country_source = " ".join(country_source.split()) if isinstance(country_source, str) and country_source.strip() else None
        country = u.get("country")
        out.append({"name": name, "unit_type": t, "in_scope": SUBUNIT_IN_SCOPE[t],
                    "website": website, "source_url": source,
                    "country": country.strip() if isinstance(country, str) and country.strip() else None,
                    "country_source": country_source, "no_url": source is None})
    if payload["units"] and not out:
        # Units were listed but none is usable: a failure, never an empty answer.
        raise SubunitsIncomplete(f"{len(payload['units'])} units listed, none with a name")
    return out


def _subunit_timeout() -> float:
    left = config.seconds_left()
    return SUBUNIT_TIMEOUT_S if left is None else max(5.0, min(SUBUNIT_TIMEOUT_S, left))


def _jsonable(obj: Any) -> Any:
    """Plain JSON values for a request payload that holds SDK content blocks. Pure."""
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    if hasattr(obj, "model_dump"):
        return _jsonable(obj.model_dump(mode="json", exclude_none=True))
    if hasattr(obj, "__dict__"):
        return _jsonable({k: v for k, v in vars(obj).items() if not k.startswith("_")})
    return str(obj)


def _subunit_requests(provider: str, model: str, user: str, sent: Optional[list] = None):
    """Send one sub-unit request. Yields (response, text) for every API response, so
    each is recorded before the next; the text of the last one holds the answer.
    For Anthropic, each request is appended to `sent` before it goes out: a pause_turn
    continuation carries the earlier assistant content, so it is a different prompt."""
    if provider == "openai":
        client = _get_openai_client().with_options(timeout=_subunit_timeout(), max_retries=0)
        resp = client.responses.create(
            model=model, input=[{"role": "system", "content": SYSTEM_SUBUNITS}, {"role": "user", "content": user}],
            # Without a forced search, gpt-4o answered Stern from memory (no search call).
            tools=subunit_tools("openai"), tool_choice={"type": "web_search_preview"},
            max_tool_calls=SUBUNIT_MAX_SEARCHES, max_output_tokens=SUBUNIT_MAX_TOKENS, store=False,
            text={"format": {"type": "json_schema", "name": "subunits", "schema": SUBUNITS_SCHEMA}})
        yield resp, (resp.output_text if resp.output else None)
    elif provider == "anthropic":
        # Streamed, so a long search never sits silent until the read timeout, and no SDK
        # retry: the attempt loop in _subunits_from retries and records every attempt.
        messages = [{"role": "user", "content": user}]
        for n in range(_MAX_CONTINUATIONS + 1):
            t0 = time.time()
            request = {"model": model, "max_tokens": SUBUNIT_MAX_TOKENS, "system": SYSTEM_SUBUNITS,
                       "tools": subunit_tools("anthropic"), "messages": messages}
            if sent is not None:
                sent.append(request)
            # A continuation may come minutes after the first request: check the deadline
            # again, and give this request only the time that is left.
            if n > 0 and not enough_time_for_llm_call():
                raise LLMDeadline(f"not sent: too close to the deadline for continuation {n}")
            client = _get_anthropic_client().with_options(timeout=_subunit_timeout(), max_retries=0)
            with client.messages.stream(**request) as stream:
                for event in stream:
                    block = getattr(event, "content_block", None)
                    if getattr(event, "type", None) == "content_block_start" and \
                            getattr(block, "type", None) == "server_tool_use":
                        logger.info("extract_subunits anthropic: web search started (%.0f s)", time.time() - t0)
                resp = stream.get_final_message()
            searches = getattr(getattr(getattr(resp, "usage", None), "server_tool_use", None), "web_search_requests", None)
            logger.info("extract_subunits anthropic: done in %.0f s, stop %s, %s searches, %s output tokens",
                        time.time() - t0, resp.stop_reason, searches, getattr(getattr(resp, "usage", None), "output_tokens", None))
            text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
            yield resp, (text or None)
            if resp.stop_reason != "pause_turn":
                return
            # The server stopped its search loop early: send the turn back and it resumes.
            messages = messages + [{"role": "assistant", "content": resp.content}]
    elif provider == "gemini":
        from google.genai import types as genai_types
        client = _get_gemini_client()
        resp = client.models.generate_content(
            model=model, contents=f"{SYSTEM_SUBUNITS}\n\n{user}",
            config=genai_types.GenerateContentConfig(
                tools=[genai_types.Tool(google_search=genai_types.GoogleSearch())],
                max_output_tokens=SUBUNIT_MAX_TOKENS,
                http_options=genai_types.HttpOptions(timeout=int(_subunit_timeout() * 1000))))
        yield resp, (resp.text or None)
    else:
        raise ValueError(f"unknown provider {provider!r}")


def _continuation_call(call: dict, sent: list, n: int, call_ids: list) -> dict:
    """The record of request n of one attempt. Request 0 is the original prompt. A
    pause_turn continuation (n >= 1) saves the exact request sent (system, every message
    so far with the earlier assistant content and tool results, and the settings) as its
    prompt, and request_config names the call before it in continues_llm_call_id. Pure."""
    if n == 0 or n >= len(sent):
        return call
    request = _jsonable(sent[n])
    return {**call, "prompt": {"system": request.pop("system", None), "messages": request.pop("messages", []),
                               "request": request},
            "request_config": {**call["request_config"], "continuation": n,
                               "continues_llm_call_id": call_ids[n - 1] if len(call_ids) >= n else None}}


def _subunits_from(provider: str, unit: Dict[str, Any], mode: str) -> Tuple[Optional[List[Dict[str, Any]]], List[str]]:
    """One provider's sub-units for one unit, from the cache or a fresh call, and the
    llm_calls ids behind them. The list is None when no answer parsed (a failure), and
    [] when an answer parsed with no units (a valid answer). Raises ValueError when the
    provider has no key."""
    model = {"openai": config.LLM_MODEL, "anthropic": config.ANTHROPIC_MODEL, "gemini": config.GEMINI_MODEL}[provider]
    user = subunit_input(unit)
    request = {"tools": subunit_tools(provider), "max_tokens": SUBUNIT_MAX_TOKENS,
               "max_searches": SUBUNIT_MAX_SEARCHES if provider != "gemini" else None,
               "search_forced": provider == "openai"}
    if SUBUNIT_SAMPLE is not None:
        # Repeated samples (Shuo's week 4): the sample is part of the request, so it is in
        # the cache key. Without a sample the key is the same as before.
        request["sample"] = SUBUNIT_SAMPLE
    # The key holds the whole request: unit, input, tools, and limits, so a run with
    # search never reads an answer made without it.
    key = _cache_key(unit.get("label") or "", provider, model, purpose="subunits", prompt_hash=SUBUNIT_PROMPT_HASH,
                     extra=json.dumps({"qid": unit.get("qid"), "input": user, **request}, sort_keys=True))
    call = {"provider": provider, "model": model, "purpose": "extract",
            "prompt": {"system": SYSTEM_SUBUNITS, "user": user, "schema": SUBUNITS_SCHEMA},
            "cache_key": key, "prompt_hash": SUBUNIT_PROMPT_HASH,
            "request_config": {"step": "subunits", "extraction_mode": mode, "sample": None, **request}}
    cached = _load_cache(key)
    if isinstance(cached, list):
        return cached, [i for i in [_record_cache_hit(call, key)] if i]
    if provider == "openai":
        require_key("OPENAI_API_KEY", config.OPENAI_API_KEY)
    elif provider == "anthropic":
        require_key("ANTHROPIC_API_KEY", config.ANTHROPIC_API_KEY)
    else:
        require_key("GOOGLE_API_KEY", config.GOOGLE_API_KEY)

    for attempt in range(1, _EXTRACT_MAX_RETRIES + 1):
        if not enough_time_for_llm_call():
            logger.warning("extract_subunits: deadline too close, not calling %s for %s", provider, unit.get("label"))
            break
        call_ids, text, t0, sent = [], None, time.time(), []
        try:
            for n, (resp, text) in enumerate(_subunit_requests(provider, model, user, sent)):
                # The last allowed continuation still paused: the answer is incomplete.
                incomplete = (f"still pause_turn after {n} continuations"
                              if n >= _MAX_CONTINUATIONS and getattr(resp, "stop_reason", None) == "pause_turn" else None)
                call_ids.append(_record_response(_continuation_call(call, sent, n, call_ids), resp, text, attempt, t0,
                                                 error=incomplete))
                t0 = time.time()
                if incomplete:
                    raise SubunitsIncomplete(incomplete)
        except SubunitsIncomplete as e:
            # A provider failure: not parsed, not cached, and not retried (a retry would
            # most likely pause again and cost 4 more requests). The next provider may answer.
            logger.error("extract_subunits %s: %s for %s; no answer used", provider, e, unit.get("label"))
            return None, [i for i in call_ids if i]
        except LLMDeadline as e:
            # Stopped for the deadline: recorded as such (never as "no sub-units"), and the
            # caller sees the deadline, so the attempt fails and is retried later.
            n = max(len(sent) - 1, 0)        # the request that was not sent
            part = _continuation_call(call, sent, n, call_ids)
            part = {**part, "request_config": {**part["request_config"], "not_sent": True,
                                               "stopped_for_deadline": True}}
            _record_error(part, e, attempt, t0)
            logger.warning("extract_subunits %s: stopped for the deadline for %s (%s)", provider, unit.get("label"), e)
            raise
        except Exception as e:  # noqa: BLE001 - recorded, then the next attempt
            n = max(len(sent) - 1, 0)        # the request that failed
            call_ids.append(_record_error(_continuation_call(call, sent, n, call_ids), e, attempt, t0))
            logger.error("extract_subunits %s attempt %d/%d: API error for %s: %s",
                         provider, attempt, _EXTRACT_MAX_RETRIES, unit.get("label"), e)
            continue
        try:
            units = normalize_subunits(json_with_units(text or ""))
        except ValueError as e:
            logger.error("extract_subunits %s attempt %d/%d: no usable answer for %s: %s",
                         provider, attempt, _EXTRACT_MAX_RETRIES, unit.get("label"), e)
            continue
        _save_cache(key, units)
        _save_cache_meta(key, call_ids[-1])
        return units, [i for i in call_ids if i]
    return None, []


# ─────────────────────────  ALIGNMENT DECISIONS (Anya, week 6)  ─────────────────────────
# Is a unit one of the Wikidata items the searches found? Two ways to decide (research
# question A1): choose one item from the whole list, or none (the default); or one
# yes-or-no question per item (behind --decide yes-no). Both use structured JSON, and
# every answer is cached and recorded in the run log with purpose "match".

ALIGN_SYSTEM = (
    "You decide whether a unit of a university (a school, department, program, center, or campus) "
    "already has an item on Wikidata. Compare the unit with each Wikidata item: the name and other "
    "names, the type, the parent organization, the website, and the country. An item counts only if "
    "it is the same organizational unit, not a related one: not the university itself, not a parent "
    "or a sub-unit, not a building, a degree, a journal, a person, or a category page. A unit can "
    "have an old name on Wikidata. Two items can be the same unit (a duplicate on Wikidata)."
)

ALIGN_CHOOSE_SCHEMA = {
    "type": "object",
    "properties": {
        "choice": {"type": "string", "description": "The QID of the item that is this unit, or \"none\"."},
        "also_same_unit": {"type": "array", "items": {"type": "string"},
                           "description": "Other QIDs in the list that are the same unit (duplicates)."},
        "reason": {"type": "string"},
    },
    "required": ["choice", "also_same_unit", "reason"],
    "additionalProperties": False,
}

ALIGN_YES_NO_SCHEMA = {
    "type": "object",
    "properties": {"same_unit": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["same_unit", "reason"],
    "additionalProperties": False,
}

ALIGN_MAX_TOKENS = 400


def describe_unit_for_alignment(unit: Dict[str, Any]) -> str:
    """The unit as the decision prompt shows it. Pure."""
    return (f"Unit: {unit.get('name')}\nType: {unit.get('unit_type') or 'unknown'}\n"
            f"Parent: {unit.get('parent_name') or 'unknown'}\nUniversity: {unit.get('university') or 'unknown'}\n"
            f"Website: {unit.get('website') or 'unknown'}\nSource page: {unit.get('source_url') or 'unknown'}")


def describe_item_for_alignment(c: Dict[str, Any]) -> str:
    """One Wikidata item as the decision prompt shows it. Pure."""
    def j(xs):
        return "; ".join(x for x in xs or [] if x) or "none"
    return (f"{c['qid']}: {c.get('label') or c['qid']}\n  description: {c.get('description') or 'none'}\n"
            f"  other names: {j(c.get('aliases'))}\n  instance of: {j(c.get('p31'))}\n"
            f"  parent organization or part of: {j(c.get('parents'))}\n  website: {j(c.get('websites'))}\n"
            f"  country: {j(c.get('countries'))}")


def align_choose_prompt(unit: Dict[str, Any], candidates: List[Dict[str, Any]]) -> str:
    items = "\n".join(describe_item_for_alignment(c) for c in candidates)
    return (f"{describe_unit_for_alignment(unit)}\n\nWikidata items found by search:\n{items}\n\n"
            "Which item is this unit? Give its QID as choice, or \"none\" if no item is this unit. "
            "List in also_same_unit any other item in the list that is the same unit too. "
            "Reply with one JSON object.")


def align_yes_no_prompt(unit: Dict[str, Any], candidate: Dict[str, Any]) -> str:
    return (f"{describe_unit_for_alignment(unit)}\n\nWikidata item:\n{describe_item_for_alignment(candidate)}\n\n"
            "Is this Wikidata item the same unit? Reply with one JSON object: same_unit true or false, and a reason.")


_KEY_LOCKS: Dict[str, threading.Lock] = {}
_KEY_LOCKS_GUARD = threading.Lock()


def _key_lock(key: str) -> threading.Lock:
    """One lock per cache key. Two threads that ask the same question at the same time
    (two A1 candidate sets that give the same prompt) send it once: the second waits, then
    reads the first answer from the cache (review of pull request 27)."""
    with _KEY_LOCKS_GUARD:
        return _KEY_LOCKS.setdefault(key, threading.Lock())


def _align_json(purpose_label: str, prompt: str, schema: dict, logged: dict) -> Tuple[Dict[str, Any], List[str], Optional[str]]:
    """One alignment decision as JSON, from the cache or the first provider that answers
    with valid JSON (OpenAI, then Anthropic, then Gemini; or only --provider).
    Returns (payload, llm_call_ids, provider), with no shared state, so several decisions
    can run at the same time; the same question asked twice at once is sent once
    (`_key_lock`). Raises LLMUnavailable when no provider answers; its `llm_call_ids` lists
    the calls that failed."""
    call_ids: List[str] = []
    providers = chosen([("openai", config.LLM_MODEL), ("anthropic", config.ANTHROPIC_MODEL),
                        ("gemini", config.GEMINI_MODEL)])
    configured = [n for n, on in available_providers().items() if on and config.ONLY_PROVIDER in (None, n)]
    phash = _prompt_hash(ALIGN_SYSTEM, schema, prompt)
    key = _cache_key(purpose_label, "align", "|".join(m for _, m in providers), purpose="match",
                     prompt_hash=phash, extra=json.dumps({"configured": configured, "max_tokens": ALIGN_MAX_TOKENS}))

    def call_fields(provider, model):
        return {"provider": provider, "model": model, "purpose": "match", "cache_key": key, "prompt_hash": phash,
                "prompt": {"system": ALIGN_SYSTEM, "user": prompt, "schema": schema, **logged},
                "request_config": {"step": "align", "decide": purpose_label, "tools": [],
                                   "max_tokens": ALIGN_MAX_TOKENS, "configured_providers": configured}}

    with _key_lock(key):
        cached = _load_cache(key)
        if isinstance(cached, dict) and "payload" in cached:
            model = dict(providers).get(cached.get("provider"))
            call_ids = [i for i in [_record_cache_hit(call_fields(cached.get("provider"), model), key)] if i]
            return cached["payload"], call_ids, cached.get("provider")
        for provider, model in providers:
            if not enough_time_for_llm_call():
                raise LLMDeadline("no time left for an alignment decision before the deadline")
            call, t0, text = call_fields(provider, model), time.time(), None
            try:
                if provider == "openai":
                    require_key("OPENAI_API_KEY", config.OPENAI_API_KEY)
                    resp = _get_openai_client().with_options(**_client_options()).responses.create(
                        model=model, instructions=ALIGN_SYSTEM, input=[{"role": "user", "content": prompt}],
                        text={"format": {"type": "json_schema", "name": "align", "schema": schema, "strict": True}},
                        max_output_tokens=ALIGN_MAX_TOKENS, store=False)
                    text = resp.output_text if resp.output else None
                elif provider == "anthropic":
                    require_key("ANTHROPIC_API_KEY", config.ANTHROPIC_API_KEY)
                    resp = _get_anthropic_client().with_options(**_client_options()).messages.create(
                        model=model, max_tokens=ALIGN_MAX_TOKENS,
                        system=ALIGN_SYSTEM + "\nReply with one JSON object and nothing else, with these fields: "
                        + json.dumps(schema["properties"]),
                        messages=[{"role": "user", "content": prompt}])
                    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
                else:
                    require_key("GOOGLE_API_KEY", config.GOOGLE_API_KEY)
                    from google.genai import types as genai_types
                    resp = _get_gemini_client().models.generate_content(
                        model=model, contents=[genai_types.Content(parts=[genai_types.Part.from_text(text=prompt)])],
                        config=genai_types.GenerateContentConfig(
                            system_instruction=ALIGN_SYSTEM, max_output_tokens=ALIGN_MAX_TOKENS,
                            response_mime_type="application/json", http_options=_gemini_http_options(),
                            thinking_config=genai_types.ThinkingConfig(thinking_budget=0)))
                    text = resp.text
            except ValueError as e:              # no key: nothing was sent
                logger.debug("alignment decision: %s not available (%s)", provider, e)
                continue
            except Exception as e:  # noqa: BLE001 - recorded, then the next provider
                call_ids.append(_record_error(call, e, 1, t0))
                logger.warning("alignment decision: %s failed (%s); trying the next provider", provider, e)
                continue
            call_id = _record_response(call, resp, text, 1, t0)
            call_ids.append(call_id)
            try:
                payload = _parse_json_text(re.search(r"\{[\s\S]*\}", text or "").group(0))
                missing = [k for k in schema["required"] if k not in payload]
                if missing:
                    raise ValueError(f"missing fields {missing}")
            except Exception as e:  # noqa: BLE001
                logger.warning("alignment decision: %s gave no valid JSON (%s); trying the next provider", provider, e)
                continue
            _save_cache(key, {"payload": payload, "provider": provider})
            _save_cache_meta(key, call_id)
            return payload, [i for i in call_ids if i], provider
        err = LLMUnavailable("no provider could make the alignment decision")
        err.llm_call_ids = [i for i in call_ids if i]     # the failed calls, for the node
        raise err


def _decide_choose(unit: Dict[str, Any], candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    payload, ids, provider = _align_json("choose", align_choose_prompt(unit, candidates), ALIGN_CHOOSE_SCHEMA,
                          {"unit": unit, "choices": [c["qid"] for c in candidates]})
    allowed = {c["qid"] for c in candidates}
    choice = str(payload.get("choice") or "none").strip()
    if choice not in allowed:
        choice = "none"          # an answer outside the list is never used
    also = [q for q in payload.get("also_same_unit") or [] if q in allowed and q != choice]
    return {"choice": None if choice == "none" else choice, "also_same_unit": also,
            "reason": str(payload.get("reason") or ""), "llm_call_ids": ids, "provider": provider}


def _decide_yes_no(unit: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
    payload, ids, provider = _align_json("yes_no", align_yes_no_prompt(unit, candidate), ALIGN_YES_NO_SCHEMA,
                          {"unit": unit, "choices": [candidate["qid"]]})
    return {"same_unit": payload.get("same_unit") is True, "reason": str(payload.get("reason") or ""),
            "llm_call_ids": ids, "provider": provider}


# LLMHelper entry points (all LLM calls go through LLMHelper).
LLMHelper.decide_alignment_choose = staticmethod(_decide_choose)
LLMHelper.decide_alignment_yes_no = staticmethod(_decide_yes_no)
