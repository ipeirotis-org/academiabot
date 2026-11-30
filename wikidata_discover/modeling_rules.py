"""Week 7: apply docs/MODELING_RULES.md to the units of a hierarchy file.

Every function here is pure: no AI call, no Wikidata request, no file write. Each rule of
the doc has one function (or one entry of RULES) and one test in tests/test_modeling_rules.py.

Rule status (RULES): "decided" (sections 1 to 7), "proposed" (section 9: proposed by Anya,
to confirm with Panos), or "open" (section 10). An open rule never guesses: its outcome is
HELD ("held: rule open") and a person decides.

Parent links take their rank and qualifiers from PARENT_LINK_RULES. Every entry is open
today (questions 10.1, 10.4, 10.12), so each link gets rank HELD. When Panos decides, fill in
the table; nothing else changes.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

HELD = "held: rule open"

RULES: Dict[str, dict] = {
    "1_scope": {"status": "decided", "section": "1"},
    "1_centers": {"status": "open", "section": "1, 10.7"},
    "2_types": {"status": "decided", "section": "2"},
    "3_department": {"status": "decided", "section": "3"},
    "4_program": {"status": "decided", "section": "4"},
    "4_program_unclear": {"status": "open", "section": "4, 10.11"},
    "5_campus": {"status": "decided", "section": "5"},
    "6_office": {"status": "decided", "section": "6"},
    "7_chair": {"status": "decided", "section": "7"},
    "8_renamed": {"status": "open", "section": "8, 10.9"},
    "8_typo": {"status": "open", "section": "8, 10.10"},
    "9_1_same_name_other_school": {"status": "proposed", "section": "9.1"},
    "9_2_unit_is_university": {"status": "proposed", "section": "9.2"},
    "9_3_college_vs_campus": {"status": "proposed", "section": "9.3"},
    "9_4_wikidata_duplicates": {"status": "proposed", "section": "9.4"},
    "9_5_wrong_p31": {"status": "proposed", "section": "9.5"},
    "10_1_joint_unit": {"status": "open", "section": "10.1"},
    "10_3_several_parents": {"status": "open", "section": "10.3"},
    "10_4_two_universities": {"status": "open", "section": "10.4"},
    "10_5_faculty_level": {"status": "open", "section": "10.5"},
    "10_6_attached_to_university": {"status": "open", "section": "10.6"},
    "10_8_study_away": {"status": "open", "section": "10.8"},
}

# Rank and qualifiers per kind of parent link. HELD until Panos decides (10.1, 10.4, 10.12).
PARENT_LINK_RULES: Dict[str, dict] = {
    "single": {"rank": HELD, "qualifiers": HELD},
    "joint_same_university": {"rank": HELD, "qualifiers": HELD},
    "other_university": {"rank": HELD, "qualifiers": HELD},
}

TYPES = ("school", "campus", "department", "program", "center", "office", "other")

OUT_OF_SCOPE_WORDS = {
    "office": ("office of", "registrar", "student services", "student affairs", "career services",
               "admissions", "financial aid", "human resources"),
    "museum": ("museum", "gallery"),
    "library": ("library", "libraries"),
}
CENTER_WORDS = ("center", "centre", "institute", "laboratory", " lab")
CHAIR_P31 = {"Q1363750"}  # chair (professorship)

# Words in a name that give the type (rule 9.5: the name and the page decide, not P31).
NAME_TYPES = [
    (("campus",), "campus"),
    (("department", "dept."), "department"),
    (("faculty",), "faculty"),
    (("school", "college"), "school"),
    (("program", "programme"), "program"),
    (("center", "centre", "institute", "laboratory"), "center"),
]
# P31 labels that each name type rules out (wrong P31 on Wikidata).
P31_TYPES = {
    "faculty": "faculty", "college": "school", "school": "school", "business school": "school",
    "medical school": "school", "law school": "school", "graduate school": "school",
    "academic department": "department", "university department": "department",
    "campus": "campus", "university campus": "campus", "research institute": "center",
    "research center": "center", "academic program": "program",
}


def norm(name: str) -> str:
    """Lower case, '&' as 'and', no punctuation, single spaces. Pure."""
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_university(name: str, university: str) -> str:
    """The name without a leading university name ("New York University Department of X")."""
    n, u = norm(name), norm(university)
    return n[len(u):].strip() if u and n.startswith(u + " ") else n


# Rule 1, 6, 7 and 9.2: scope.
def scope(name: str, p31: Iterable[str] = (), university_name: str = "",
          unit_qid: Optional[str] = None, university_qid: Optional[str] = None) -> Tuple[str, str]:
    """('yes' | 'no' | HELD, reason) for one unit. Pure."""
    n = norm(name)
    if (unit_qid and unit_qid == university_qid) or (university_name and n == norm(university_name)):
        return "no", "the unit is the university itself (rule 9.2, proposed)"
    if set(p31) & CHAIR_P31:
        return "no", "endowed chair: a position, not a unit (rule 7)"
    for kind, words in OUT_OF_SCOPE_WORDS.items():
        if any(w in n for w in words):
            rule = "6" if kind == "office" else "1"
            return "no", f"out of scope: {kind} (rule {rule})"
    if any(w in f" {n}" for w in CENTER_WORDS):
        return HELD, "center, institute, or lab: scope is open (rule 1, question 10.7)"
    return "yes", "school, campus, department, or program (rule 1)"


# Rule 2 and 9.5: type from the name, and the P31 check.
def type_from_name(name: str) -> Optional[str]:
    """The type the name gives, or None when the name gives none. Pure."""
    n = f" {norm(name)} "
    for words, t in NAME_TYPES:
        if any(f" {norm(w)} " in n for w in words):
            return t
    return None


def p31_conflict(name: str, p31_labels: Iterable[str]) -> Optional[str]:
    """A reason when every known P31 contradicts the type the name gives (rule 9.5), else None.
    Report only; never fix it on Wikidata."""
    t = type_from_name(name)
    mapped = [(lbl, P31_TYPES.get((lbl or "").lower())) for lbl in p31_labels]
    mapped = [(lbl, m) for lbl, m in mapped if m]
    if not t or not mapped or any(m == t for _, m in mapped):
        return None
    shown = ", ".join(lbl for lbl, _ in mapped)
    return f"the name says {t}, P31 says {shown} (rule 9.5: report, do not fix)"


def check_type(unit_type: str, level_kind: str = "") -> Tuple[bool, str]:
    """Rule 2: one type from TYPES; a department or program is never recorded as a school."""
    if unit_type not in TYPES:
        return False, f"type {unit_type!r} is not one of {', '.join(TYPES)} (rule 2)"
    if level_kind == "school" and unit_type in ("department", "program"):
        return False, f"a {unit_type} is never recorded as a school (rule 2)"
    return True, "ok (rule 2)"


# Rules 3 and 4: department or program.
def department_or_program(own_faculty: Optional[bool], one_field: Optional[bool] = True,
                          listed_by_university: Optional[bool] = True) -> Tuple[str, str]:
    """Rule 3 (three tests) and rule 4 (no own faculty: program). Unknown faculty is open."""
    if own_faculty is None:
        return HELD, "the page does not say whether it has its own faculty (rule 4, question 10.11)"
    if not own_faculty:
        return "program", "no faculty of its own (rule 4)"
    if one_field and listed_by_university:
        return "department", "own faculty, one field, listed by the university (rule 3)"
    return "other", "fails rule 3 test 2 or 3: not a department, whatever the name says"


# Rule 5: campuses.
def campus_country(own_page_country: Optional[dict], parent_country: Optional[dict] = None) -> Tuple[Optional[dict], str]:
    """A campus's country comes from its own page only, never from the parent (rule 5)."""
    if own_page_country and own_page_country.get("source"):
        return own_page_country, "from the campus's own page (rule 5)"
    return None, "no country: the campus's own page gives none, and the parent's is never copied (rule 5)"


# Rule 8 (open): renamed units and typos.
def renamed(name: str, wikidata_label: str, wikidata_aliases: Iterable[str] = ()) -> Tuple[str, str]:
    """Same unit under another name: HELD (question 10.9). Same name: 'same'. Pure."""
    if norm(name) == norm(wikidata_label):
        return "same", "same name"
    if norm(name) in {norm(a) for a in wikidata_aliases}:
        return HELD, "renamed: our name is an alias of the item; which name is the label is open (10.9)"
    return "different", "names differ; alignment decides"


# Rule 9.1, 9.3 and 10.2: same name, different units.
def same_unit(a: dict, b: dict) -> Tuple[bool, str]:
    """Two units are one only with a shared QID, or the same name under the same parent, or the
    same name and website. Same name under other parents, or other types (college and campus),
    stays separate. a and b: name, unit_type, parent_ids, qid, website."""
    if a.get("qid") and a.get("qid") == b.get("qid"):
        return True, "same QID"
    if norm(a.get("name")) != norm(b.get("name")):
        return False, "different names"
    if a.get("unit_type") and b.get("unit_type") and a["unit_type"] != b["unit_type"] \
            and "campus" in (a["unit_type"], b["unit_type"]):
        return False, "same name, but a campus and an academic unit (rule 9.3, proposed)"
    if set(a.get("parent_ids") or []) & set(b.get("parent_ids") or []):
        return True, "same name under the same parent"
    if a.get("website") and a.get("website") == b.get("website"):
        return True, "same name and same website"
    return False, "same name under different parents: separate units (rule 9.1, proposed)"


# Rule 9.4: two Wikidata items for one unit.
def canonical_qid(items: List[dict]) -> Tuple[str, str]:
    """The canonical QID of a duplicate group: a Wikipedia sitelink first, then more statements,
    then the lower Q-number. items: [{qid, sitelinks, statements}]. Pure."""
    def key(i):
        return (-(1 if (i.get("sitelinks") or 0) > 0 else 0), -(i.get("statements") or 0),
                int(str(i["qid"]).lstrip("Q")))
    best = sorted(items, key=key)[0]
    first, second = sorted(items, key=key)[:2] if len(items) > 1 else (best, best)
    if (first.get("sitelinks") or 0) > 0 and not (second.get("sitelinks") or 0) > 0:
        why = "has a Wikipedia sitelink"
    elif (first.get("statements") or 0) != (second.get("statements") or 0):
        why = "more statements"
    else:
        why = "lower Q-number"
    return best["qid"], why


def same_item_evidence(a: dict, b: dict) -> List[str]:
    """Evidence that two Wikidata items are one unit (rule 9.4). A name alone is never evidence.
    a and b: qid, parents, website, isni, ringgold, ror, location, kind ('college', 'university',
    'hospital'). Returns [] when the pair must not be paired."""
    kinds = {a.get("kind"), b.get("kind")}
    if len(kinds - {None}) > 1:
        return []  # a college is never paired with its university or a hospital
    ev = []
    for key, label in (("isni", "ISNI"), ("ringgold", "Ringgold"), ("ror", "ROR")):
        shared = set(a.get(key) or []) & set(b.get(key) or [])
        if shared:
            ev.append(f"shared {label} {sorted(shared)[0]}")
    same_parent = set(a.get("parents") or []) & set(b.get("parents") or [])
    if same_parent and a.get("website") and a.get("website") == b.get("website"):
        ev.append(f"same parent {sorted(same_parent)[0]} and same website {a['website']}")
    elif same_parent and a.get("location") and a.get("location") == b.get("location"):
        ev.append(f"same parent {sorted(same_parent)[0]} and same location {a['location']}")
    return ev


# Parent links: joint units, other universities (10.1, 10.4).
def link_kind(parent_id: str, n_parents: int) -> str:
    if "/" in parent_id:
        return "other_university"
    return "joint_same_university" if n_parents > 1 else "single"


def parent_links_for(parent_ids: List[str], table: Dict[str, dict] = None) -> List[dict]:
    """One link per parent, with the rank and qualifiers of PARENT_LINK_RULES. Pure."""
    table = table or PARENT_LINK_RULES
    out = []
    for p in parent_ids:
        kind = link_kind(p, len(parent_ids))
        rule = table[kind]
        out.append({"parent_id": p, "kind": kind, "rank": rule["rank"], "qualifiers": rule["qualifiers"]})
    return out


def join_units(nodes: List[dict]) -> dict:
    """Join nodes that are one unit (same QID) under different parents into one node with every
    parent (rule 10.1 structure; rank and qualifiers from the table). The first node's id stays."""
    first = dict(nodes[0])
    parents: List[str] = []
    for n in nodes:
        for p in n.get("parent_ids") or []:
            if p not in parents:
                parents.append(p)
    first["parent_ids"] = parents
    first["parent_links"] = parent_links_for(parents)
    first["joined_node_ids"] = [n["node_id"] for n in nodes]
    return first


# 10.6 (open): a department attached to the university, not to its school.
def attached_to_university(unit_parent_qids: Iterable[str], university_qid: str, unit_type: str) -> Optional[str]:
    if unit_type == "department" and university_qid in set(unit_parent_qids):
        return f"{HELD}: a department attached to the university, not to its school (question 10.6)"
    return None


# ── discover --apply-rules: the rules on a tree from hierarchy_file.build_tree ──

PROTECTED_TYPES = ("school", "campus", "department", "program")


def _held_qid(n: dict) -> Optional[str]:
    for f in n.get("flags") or []:
        m = re.match(r"same QID (Q\d+) as another unit", f)
        if m:
            return m.group(1)
    return n.get("qid")


def apply_to_tree(tree: dict, root_qid: str) -> Dict[str, int]:
    """Apply the decided and proposed rules to the nodes of a tree (before ids are assigned),
    and flag every case of an open rule with HELD. Changes tree in place; returns counts.

    - scope (rules 1, 6, 7, 9.2): an office, museum, library, chair, or the university itself
      is moved to left_out with its descendants. A name word alone never removes a unit typed
      school, campus, department, or program whose name also says so ("School of Library
      Science"): it is flagged instead.
    - centers, institutes, labs (10.7): in_scope "check" and a HELD flag.
    - wrong P31 (9.5): a flag; the type stays the one from the name and the page.
    - one unit (one QID) under several parents (10.1, 10.3): a HELD flag naming the parents.
    - a department attached to the university on Wikidata (10.6): a HELD flag.
    Parent link rank and qualifiers come from PARENT_LINK_RULES (hierarchy_file.parent_links)."""
    nodes, snap = tree["nodes"], tree.get("snapshot") or {"units": {}}
    root = next(n for n in nodes if n.get("is_root"))
    by_key = {n["key"]: n for n in nodes}
    counts = {"left_out": 0, "held_center": 0, "p31_reported": 0, "held_several_parents": 0,
              "held_attached_to_university": 0, "name_word_checked": 0}
    remove = set()
    for n in nodes:
        if n.get("is_root"):
            continue
        su = snap["units"].get(n.get("qid") or "") or {}
        p31 = [p.get("qid") for p in su.get("P31") or []]
        out, why = scope(n["name"], p31, root["name"], n.get("qid"), root_qid)
        if out == "no":
            if n["unit_type"] in PROTECTED_TYPES and type_from_name(n["name"]) in PROTECTED_TYPES \
                    and "9.2" not in why and "rule 7" not in why:
                n["flags"].append(f"check: {why}, but the name and type say {n['unit_type']} (modeling rules)")
                counts["name_word_checked"] += 1
            else:
                remove.add(n["key"])
                n["_why"] = f"modeling rules: {why}"
            continue
        if out == HELD and n["unit_type"] not in PROTECTED_TYPES:
            n["in_scope"] = "check"
            n["flags"].append(f"{HELD}: {why}")
            counts["held_center"] += 1
        why31 = p31_conflict(n["name"], [p.get("label") or "" for p in su.get("P31") or []])
        if why31:
            n["flags"].append(f"wrong P31 reported: {why31}")
            counts["p31_reported"] += 1
        if n["unit_type"] == "department" and root_qid in {p["parent"] for p in su.get("parents") or []}:
            n["flags"].append(f"{HELD}: Wikidata attaches this department to the university, "
                              "not to its school (question 10.6)")
            counts["held_attached_to_university"] += 1
    # descendants of a removed unit go with it
    changed = True
    while changed:
        changed = False
        for n in nodes:
            if n["key"] not in remove and n.get("parent_keys") and all(k in remove for k in n["parent_keys"]
                                                                        if k in by_key):
                if any(k in remove for k in n["parent_keys"]):
                    remove.add(n["key"])
                    n["_why"] = "modeling rules: its parent was left out"
                    changed = True
    for n in nodes:
        if n["key"] in remove:
            tree["left_out"].append({"name": n["name"], "qid": n.get("qid"), "level": n.get("level"),
                                     "origin": n.get("origin"), "reason": n.pop("_why")})
            counts["left_out"] += 1
    tree["nodes"] = [n for n in nodes if n["key"] not in remove]
    groups: Dict[str, List[dict]] = {}
    for n in tree["nodes"]:
        q = _held_qid(n)
        if q and not n.get("is_root"):
            groups.setdefault(q, []).append(n)
    names = {n["key"]: n["name"] for n in tree["nodes"]}
    for q, ns in groups.items():
        parents = sorted({names.get(k, k) for n in ns for k in n.get("parent_keys") or []})
        if len(parents) > 1:
            for n in ns:
                n["flags"].append(f"{HELD}: {q} sits under {len(parents)} parents ({'; '.join(parents)}); "
                                  "one unit with several parents or several units (questions 10.1, 10.3)")
                counts["held_several_parents"] += 1
    return counts
