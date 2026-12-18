"""
The review protocol: which verdicts authorize a unit for export (Shuo, week 8 in the PR 30 plan).

`review_protocol.json` at the repository root holds the rule. The exporter and the pre-upload
check both read it, and both refuse to run when it is missing or invalid. Its keys:

- `required_accepts` (whole number, 1 or more): distinct reviewers who must accept.
- `reviewers` (list of names, may be empty): when not empty, only these reviewers' accepts count.
- `sources` (list): which `reviews.source` values count. Must include "expert". A Prolific
  verdict can block, but an accept from Prolific never replaces an expert accept.
- `reject_blocks`, `fix_blocks` (true or false): a reviewer's latest verdict of that kind, in
  either pass, blocks the unit.
- `url_checked_required` (true or false): an accept counts only when every page on the row
  was checked (yes).

How an accept counts (AGENTS.md, "Run log"): only verdicts on the node's current version; per
distinct reviewer, the latest blind verdict is the one that counts toward the accepts; the
latest verdict in either pass blocks when it is a reject or a fix.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from wikidata_discover.eval import confidence as conf

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "review_protocol.json"
KEYS = {"required_accepts": int, "reviewers": list, "sources": list, "reject_blocks": bool,
        "fix_blocks": bool, "url_checked_required": bool}

# What the export may write for P31 and P17. The exporter and the pre-upload check must use the
# same values. P31 follows "Data model" in AGENTS.md; change it here and in docs/MODELING_RULES.md together.
TYPE_QIDS: Dict[str, Tuple[str, ...]] = {
    "school": ("Q31855", "Q3918"),
    "department": ("Q1183543", "Q2467461"),
    "program": ("Q1664727",),
    "center": ("Q4830453",),
    "campus": ("Q209465",),      # campus type: Q209465, decided by Anya, approved by Panos, 2026-12-18
}
COUNTRY_QIDS: Dict[str, str] = {
    "United States": "Q30", "United Arab Emirates": "Q878", "China": "Q148", "United Kingdom": "Q145",
    "Ghana": "Q117", "Germany": "Q183", "Argentina": "Q414", "Italy": "Q38", "Spain": "Q29", "France": "Q142",
    "Czech Republic": "Q213", "Australia": "Q408", "Israel": "Q801",
}


class ProtocolError(ValueError):
    """The protocol file is missing or invalid. Nothing may be exported."""


def validate(p: dict) -> dict:
    """The protocol, or ProtocolError with every problem. Pure."""
    if not isinstance(p, dict):
        raise ProtocolError("the protocol must be a JSON object")
    problems = []
    for k, t in KEYS.items():
        if k not in p:
            problems.append(f"{k} is missing")
        elif not isinstance(p[k], t) or (t is int and isinstance(p[k], bool)):
            problems.append(f"{k} must be {t.__name__}")
    if not problems:
        if p["required_accepts"] < 1:
            problems.append("required_accepts must be 1 or more")
        if "expert" not in p["sources"] or not set(p["sources"]) <= {"expert", "prolific"}:
            problems.append('sources must include "expert" and hold only "expert" and "prolific"')
        if p["reviewers"] and len(p["reviewers"]) < p["required_accepts"]:
            problems.append("reviewers names fewer people than required_accepts")
    if problems:
        raise ProtocolError("invalid review protocol: " + "; ".join(problems))
    return p


def load(path: Optional[Path] = None) -> dict:
    path = Path(path) if path else DEFAULT_PATH
    if not path.exists():
        raise ProtocolError(f"no review protocol at {path}; nothing may be exported")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ProtocolError(f"{path} is not valid JSON: {e}")
    return validate(data)


def _time(r: dict) -> str:
    from wikidata_discover.review import review_time
    return review_time(r.get("reviewed_at"))


def _all_checked(r: dict) -> bool:
    pages = r.get("url_checked") or []
    if isinstance(pages, str):
        pages = json.loads(pages) if pages else []
    return all(p.get("checked") == "yes" for p in pages)


def authorization(node: dict, reviews: Sequence[dict], protocol: dict) -> Tuple[bool, List[str], str]:
    """(authorized, ids of the accepts that authorize it, reason) for one node. Pure."""
    version = conf.current_version(node)
    mine = [r for r in reviews if r.get("node_id") == node["node_id"] and r.get("node_version") == version
            and (r.get("source") or "expert") in protocol["sources"]]
    if not mine:
        return False, [], "no verdict on the current version"
    latest: Dict[str, dict] = {}
    latest_blind: Dict[str, dict] = {}
    for r in sorted(mine, key=_time):
        latest[r["reviewer"]] = r
        if r.get("pass") == "blind":
            latest_blind[r["reviewer"]] = r
    blocks = [f"{who}: {r['verdict']}" for who, r in sorted(latest.items())
              if (r["verdict"] == "reject" and protocol["reject_blocks"])
              or (r["verdict"] == "fix" and protocol["fix_blocks"])]
    if blocks:
        return False, [], "blocked by " + ", ".join(blocks)
    allowed = {x.lower() for x in protocol["reviewers"]}
    accepts = [r for who, r in sorted(latest_blind.items())
               if r["verdict"] == "accept" and (r.get("source") or "expert") == "expert"
               and (not allowed or who in allowed)
               and (not protocol["url_checked_required"] or _all_checked(r))]
    if len(accepts) < protocol["required_accepts"]:
        return False, [], f"{len(accepts)} of {protocol['required_accepts']} required accepts"
    return True, sorted(r["review_id"] for r in accepts), "accepted"


def expected_country(node: dict) -> Optional[str]:
    """The P17 value the export may write: the country QID, else the QID of its label. Pure."""
    c = node.get("country") or {}
    return c.get("qid") or COUNTRY_QIDS.get(c.get("label") or "")
