"""Week 7: apply docs/MODELING_RULES.md to the units of a hierarchy file.

Every function here is pure: no AI call, no Wikidata request, no file write. Each rule of
the doc has one function (or one entry of RULES) and one test in tests/test_modeling_rules.py.

Rule status (RULES): "decided" (sections 1 to 7, and the questions Panos decided on
2026-12-08), "proposed" (section 9: proposed by Anya, to confirm with Panos), or "open"
(section 10). An open rule never guesses: its outcome is HELD ("held: rule open") and a
person decides.

Decided with Panos, 2026-12-08 (docs/MODELING_RULES.md section 11):
- Q1 (10.3, 9.1): units on one QID are one unit with several parents only when the evidence
  agrees (same website or same source page): evidence_components().
- Q2 (10.1, 10.12): one P749 to each parent, normal rank, no qualifiers (PARENT_LINK_RULES).
- Q3 (10.4): parents in two universities are allowed; page metadata counts as evidence.
- Q4 (10.6): propose P749 to the school only when a saved page ties the department to it
  (school_evidence()); never remove the existing statement.
- Q5 (9.4): Wikidata duplicates are flagged for a person; we never merge.
- Q6 (1, 10.7, 10.8): campuses, schools, departments, and degree programs are in; centers,
  institutes, labs, and minors are out (Decided with Panos, 2026-12-08: he confirmed it); a
  campus link is optional; study-away sites stay campuses and are not expanded.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, Iterable, List, Optional, Tuple

HELD = "held: rule open"

RULES: Dict[str, dict] = {
    "1_scope": {"status": "decided", "section": "1"},
    "1_centers": {"status": "decided", "section": "1, 10.7, 11 Q6",
                  "note": "Decided with Panos, 2026-12-08; also observatories, facilities, workshops, "
                          "athletics, places, courses that are not degree programs, governing boards"},
    "2_types": {"status": "decided", "section": "2"},
    "3_department": {"status": "decided", "section": "3"},
    "4_program": {"status": "decided", "section": "4"},
    "4_program_unclear": {"status": "open", "section": "4, 10.11"},
    "5_campus": {"status": "decided", "section": "5"},
    "6_office": {"status": "decided", "section": "6"},
    "7_chair": {"status": "decided", "section": "7"},
    "8_renamed": {"status": "open", "section": "8, 10.9"},
    "8_typo": {"status": "open", "section": "8, 10.10"},
    "9_1_same_name_other_school": {"status": "decided", "section": "9.1, 11 Q1"},
    "9_2_unit_is_university": {"status": "proposed", "section": "9.2"},
    "9_3_college_vs_campus": {"status": "proposed", "section": "9.3"},
    "9_4_wikidata_duplicates": {"status": "decided", "section": "9.4, 11 Q5"},
    "9_5_wrong_p31": {"status": "proposed", "section": "9.5"},
    "10_1_joint_unit": {"status": "decided", "section": "10.1, 11 Q2"},
    "10_3_several_parents": {"status": "decided", "section": "10.3, 11 Q1"},
    "10_4_two_universities": {"status": "decided", "section": "10.4, 11 Q3"},
    "10_5_faculty_level": {"status": "open", "section": "10.5"},
    "10_6_attached_to_university": {"status": "decided", "section": "10.6, 11 Q4"},
    "10_8_study_away": {"status": "decided", "section": "10.8, 11 Q6"},
    "10_12_single_parent_rank": {"status": "decided", "section": "10.12, 11 Q2"},
}

# Rank and qualifiers per kind of parent link (Q2 and Q3, decided with Panos 2026-12-08):
# one P749 to each parent, normal rank, no qualifiers, for every kind of link.
PARENT_LINK_RULES: Dict[str, dict] = {
    "single": {"rank": "normal", "qualifiers": {}},
    "joint_same_university": {"rank": "normal", "qualifiers": {}},
    "other_university": {"rank": "normal", "qualifiers": {}},
}
# Panos confirmed the Q6 scope on 2026-12-08. Files written before then say "interpreted from
# Panos's answer, to confirm" in their reasons: the rule is the same, only the wording changed.
DECIDED_Q6 = "Decided with Panos, 2026-12-08"

TYPES = ("school", "campus", "department", "program", "center", "office", "other")

OUT_OF_SCOPE_WORDS = {
    "office": ("office of", "registrar", "student services", "student affairs", "career services",
               "admissions", "financial aid", "human resources"),
    "museum": ("museum", "gallery"),
    "library": ("library", "libraries"),
}
CENTER_WORDS = ("center", "centre", "centers", "centres", "institute", "institutes", "laboratory",
                "laboratories", "lab", "labs", "minor")
_CENTER_RE = re.compile(r"\b(" + "|".join(CENTER_WORDS) + r")\b")
# Q6 extended (2026-12-08, Caltech pilot): observatories, lab facilities, and shops are out
# like labs. A whole word in the name ("Palomar Observatory", "Liquid NMR Facility", "Glass
# Shop"; not "Workshop"), or, for a unit typed "other", a source page or website on a
# service-center or facilities page ("Mass Spectrometry" cited from cce.caltech.edu/research/service-centers).
FACILITY_WORDS = ("observatory", "observatories", "facility", "facilities", "shop", "shops")
_FACILITY_RE = re.compile(r"\b(" + "|".join(FACILITY_WORDS) + r")\b")
_FACILITY_PAGE_RE = re.compile(r"/(service-centers?|service-facilities|core-facilities|facilities|shared-facilities)(/|$)")
FACILITY_REASON = f"out of scope: observatory, lab facility, or shop (rule 1, Q6; {DECIDED_Q6})"


# Q6 extended again (2026-12-08, MIT run): athletics programs and sports teams, places,
# courses that are not degree programs, and governing boards are out. Applied in the
# hierarchy build before level 2 (hierarchy_file.leave_out_more), so a unit left out is never
# looked up: Wikidata types MIT Engineers "university and college sports club", and the word
# "college" made it a school with 31 teams under it.
# Marks the four kinds that Q6 extended leaves out in the build (counted as left_out_q6_more).
Q6_MORE_TAG = "rule 1, Q6 extended"
# The same four kinds, as files written before 2026-12-08 (Panos's confirmation) word them.
Q6_MORE_OLD = "interpreted from Panos's answer (Q6), to confirm"
_SPORTS_P31 = ("sports team", "sports club", "athletic", "sports program", "sports league")
_SPORTS_NAME = re.compile(r"\b(athletics|intercollegiate sports|varsity sports)\b")
_PLACE_P31 = {"corridor", "courtyard", "quadrangle", "plaza", "square", "town square", "stadium", "arena",
              "sports venue", "residence hall", "dormitory", "student housing", "park", "garden",
              "street", "tunnel", "lawn"}
_PLACE_GENERIC_P31 = {"geographic location", "location", "place"}
_COURSE_P31 = {"course", "online course", "massive open online course", "academic course", "training course"}
_COURSE_NAME = re.compile(r"\bwikiversity\b|\(\s*[^)]*\bcourse\)")
_BOARD_P31 = ("board of directors", "board of trustees", "board of regents", "board of governors",
              "board of visitors", "governing body", "board of overseers")
_BOARD_NAME = re.compile(r"\bboard of (trustees|regents|governors|directors|visitors|overseers)\b")
# P31 words that mark a real academic unit: such a unit is never a "place" by a generic P31.
_ACADEMIC_P31 = ("department", "school", "faculty", "college", "university", "campus", "program", "programme",
                 "institute", "academic", "division")
_DEGREE_P31 = ("degree program", "academic degree", "doctoral program", "graduate program", "master's program",
               "academic program", "study program")


def more_out_of_scope(name: str, p31_labels: Iterable[str] = (), unit_type: Optional[str] = None,
                      is_campus: bool = False) -> Optional[str]:
    """The reason a unit is out as a sports team or athletics program, a place, a course
    that is not a degree program, or a governing board (Q6 extended, Decided with Panos,
    2026-12-08); None when it stays. A campus (typed, named, or a study-away site: is_campus)
    is never a place. A name word alone never removes a unit whose name says department,
    school, or program ("Department of Athletics" stays). Pure."""
    n = norm(name)
    labels = [(l or "").lower().strip() for l in p31_labels]
    named_type = type_from_name(name)
    academic_name = named_type in ("department", "school", "faculty", "program", "campus")
    degree = any(any(d in l for d in _DEGREE_P31) for l in labels)
    tag = f"({Q6_MORE_TAG}; {DECIDED_Q6})"
    if any(any(w in l for w in _SPORTS_P31) for l in labels) or (_SPORTS_NAME.search(n) and not academic_name):
        return f"out of scope: athletics program or sports team {tag}"
    campus = is_campus or unit_type == "campus" or named_type == "campus" or any("campus" in l for l in labels)
    if not campus:
        if any(l in _PLACE_P31 for l in labels):
            return f"out of scope: a place, not a unit {tag}"
        if any(l in _PLACE_GENERIC_P31 for l in labels) and not any(
                any(a in l for a in _ACADEMIC_P31) for l in labels):
            return f"out of scope: a place, not a unit {tag}"
    if not degree and (any(l in _COURSE_P31 for l in labels)
                       or (_COURSE_NAME.search((name or "").lower()) and not academic_name)):
        return f"out of scope: a course, not a degree program {tag}"
    if any(any(b in l for b in _BOARD_P31) for l in labels) or _BOARD_NAME.search(n):
        return f"out of scope: a governing board, like an office {tag}"
    return None


def facility_by_page(unit_type: str, urls: Iterable[Optional[str]]) -> bool:
    """True when a unit typed "other" is cited from, or lives on, a service-center or
    facilities page (Q6 extended). Only "other": a department listed on a facilities page
    stays a department. Pure."""
    if unit_type != "other":
        return False
    for u in urls:
        path = re.sub(r"^[a-z]+://[^/]+", "", (u or "").lower().split("?")[0].split("#")[0])
        if _FACILITY_PAGE_RE.search(path):
            return True
    return False
# A field of study named after an out-of-scope kind is not that kind ("Museum Studies" is a program).
OUT_OF_SCOPE_FIELDS = ("museum studies", "library science", "library and information science",
                       "information and library science", "gallery studies")
# Positions, not units (rule 7). Q1363750 is the named professorship. Q15026 is the chair one
# sits on: Wikidata editors typed over 100 Stanford professorships with it by mistake.
CHAIR_P31 = {"Q1363750", "Q15026", "Q1569495", "Q30587619", "Q723682", "Q4182948"}
CHAIR_P31_LABELS = {"chair", "lecturer", "adjunct professor in north america", "dean", "head of department"}

# ── Week 8 additions (2026-12-11, after the CUNY run) ────────────────────
# Applied with Q6 extended, before level 2 (hierarchy_file.leave_out_more). W8_TAG marks them.
W8_TAG = "week 8 rules, 2026-12-11"
# K-12, continuing education, and clinics. Files written before say "to confirm with Panos":
# the rule is the same, only the wording changed.
W8_DECIDED = "Decided, 2026-12-11"
_CHAIR_NAME = re.compile(r"\b(professorship|lectureship|lecturership|endowed chair|endowed directorship)\b|\bchair in\b")
# A "Division of ..." is administrative only when EVERY word of its name is in this list and
# it holds an administrative phrase. "Division of Engineering and Applied Science" has other
# words, so it can never match.
_ADMIN_WORDS = set("""division office of for the and academic affairs administration administrative
    finance financial business enrollment management advancement institutional communications
    external relations student success development information technology services""".split())
_ADMIN_PHRASE = re.compile(r"\b(academic affairs|administration|enrollment|advancement|external (affairs|relations)"
                           r"|information technology|student (affairs|success|development|services)"
                           r"|finance and business|business and finance)\b")
_CONT_ED = re.compile(r"\bcontinuing education\b|^division of adult\b")
_K12_NAME = re.compile(r"\b(high school|elementary school|campus schools|nursery school|high school district)$")
_K12_P31 = {"high school", "elementary school", "primary school", "middle school", "secondary school",
            "nursery school", "high school in the united states", "elementary school in the united states",
            "school district"}
_MEDIA_NAME = re.compile(r"\b(podcast|tv|radio|press|publishing|journal|law review|journalism review|newspaper|academic works)\b")
_MEDIA_P31 = {"podcast show", "podcast", "publishing house", "publisher", "television station", "radio station",
              "student newspaper", "newspaper", "magazine", "academic journal", "institutional repository"}
_ORG_NAME = re.compile(r"\bfoundation$|^research foundation\b|^geology foundation\b|\bassociation\b|\bstaff congress\b")
_ORG_P31 = {"trade union", "labor union", "local union", "learned society"}
_BUILDING_NAME = re.compile(r"\b(heating plant|health clinic|playhouse|archives?|special collections)\b")


# Clinics (Decided, 2026-12-11): law clinics, legal services, and health
# clinics run as a service. The whole word "clinic": "Clinical Psychology" never matches.
_CLINIC_NAME = re.compile(r"\bclinics?\b(?! (management|administration))|\blegal (services|aid)\b")
_CLINIC_P31 = {"legal clinic", "clinic", "free clinic", "health clinic", "legal aid society"}
_CLINIC_PAGE = re.compile(r"/clinics?(/|$)")
_DEGREE_NAME = re.compile(r"\b(phd|ph d|doctor|doctorate|doctoral|master|masters|bachelor|bachelors|degree|mba|jd|llm|ma|ms|ba|bs)\b")


def is_clinic(name: str, p31_labels: Iterable[str] = (), unit_type: Optional[str] = None,
              website: Optional[str] = None) -> bool:
    """A clinic at any university, by the whole word in its name, its Wikidata type, or its own
    web address (.../clinics). A department, a school named as one ("Cleveland Clinic Lerner College of
    Medicine"), and a degree program are not clinics. Pure."""
    n = norm(name)
    labels = {(l or "").lower().strip() for l in p31_labels}
    if unit_type in ("department", "campus") or type_from_name(name) in ("department", "school", "faculty"):
        # "Brooklyn College Health Clinic": the college is its parent; Wikidata's type decides.
        return bool(labels & _CLINIC_P31) and unit_type != "department"
    if _DEGREE_NAME.search(n.replace("master s", "masters")) or any(any(d in l for d in _DEGREE_P31) for l in labels):
        return False
    if labels & _CLINIC_P31 or _CLINIC_NAME.search(n):
        return True
    return unit_type in ("program", "other") and bool(_CLINIC_PAGE.search(
        re.sub(r"^[a-z]+://[^/]+", "", (website or "").lower().split("?")[0].split("#")[0])))


def is_admin_division(name: str) -> bool:
    """"Division of Enrollment Management": yes. "Division of Engineering and Applied
    Science", "Biological Sciences Division", "Division of Administration of Justice": no. Pure."""
    n = norm(name)
    return bool(re.match(r"division (of|for) ", n)) and set(n.split()) <= _ADMIN_WORDS and bool(_ADMIN_PHRASE.search(n))


def is_continuing_education(name: str) -> bool:
    """A name of a continuing or adult education division. Pure."""
    return bool(_CONT_ED.search(norm(name)))


def strip_parent_name(label: str, parent_name: str) -> str:
    """The label without its parent's name, for reading the type words: the "College" of
    "Brooklyn College Heating Plant" is the parent's. Unchanged when nothing would be left, or
    when "of" follows (a longer name: "Columbia College of Physicians"). Pure."""
    p = re.sub(r"^the\s+", "", (parent_name or "").strip(), flags=re.I)
    if not p:
        return label
    s = re.sub(r"(\bthe\s+)?\b" + re.escape(p) + r"\b(?!\s+of\b)", " ", label or "", flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" ,.-")
    return s or label


def week8_out(name: str, p31_labels: Iterable[str] = (), unit_type: Optional[str] = None, p31_qids: Iterable[str] = (),
              wikidata_only: bool = False, has_academic_children: bool = False,
              website: Optional[str] = None) -> Optional[str]:
    """The reason a unit is out by the week 8 additions, or None. Most kinds look only at a unit
    typed "other", so a school, department, or program is never removed by a name word. Pure."""
    n = norm(name)
    labels = {(l or "").lower().strip() for l in p31_labels}
    other = unit_type == "other"
    tag = f"({W8_TAG})"
    if set(p31_qids) & CHAIR_P31 or (_CHAIR_NAME.search(n) and not n.startswith(("department", "school", "program"))):
        return f"out of scope: endowed chair or position, not a unit (rule 7; {W8_TAG})"
    degree = any(any(d in l for d in _DEGREE_P31) for l in labels)
    if (labels & _K12_P31 or _K12_NAME.search(n)) and unit_type not in ("department", "program", "campus") and not degree:
        return f"out of scope: a school for children, K-12 ({W8_TAG}; {W8_DECIDED})"
    if is_clinic(name, p31_labels, unit_type, website):
        return f"out of scope: clinic, not a degree program ({W8_TAG}; {W8_DECIDED})"
    if n == "department of student affairs" or (n.endswith("public safety department") and wikidata_only):
        return f"out of scope: office (rule 6; {W8_TAG})"
    if (other or (wikidata_only and unit_type not in ("department", "program"))) and _BUILDING_NAME.search(n):
        return f"out of scope: archive or building {tag}"
    if not other:
        return None
    if is_continuing_education(name) and not has_academic_children:
        return f"out of scope: continuing education division that grants no degrees ({W8_TAG}; {W8_DECIDED})"
    if is_admin_division(name):
        return f"out of scope: administrative division (rule 6; {W8_TAG})"
    if labels & _ORG_P31 or _ORG_NAME.search(n):
        return f"out of scope: foundation, union, or association {tag}"
    if labels & _MEDIA_P31 or _MEDIA_NAME.search(n):
        return f"out of scope: media or publishing {tag}"
    return None


def flagged_by_list(rows: Iterable[dict], university_qid: str, parent_name: str, name: str) -> Optional[str]:
    """A flag for a unit the reviewer kept but is not sure of: decision "flag", or a kept
    ("strike") row whose recommendation is "unsure". Pure."""
    for r in rows:
        d = (r.get("decision") or "").strip().lower()
        if (d == "flag" or (d == "strike" and (r.get("recommendation") or "") == "unsure")) \
                and r.get("university_qid") == university_qid \
                and norm(r.get("parent") or "") == norm(parent_name) and norm(r.get("name") or "") == norm(name):
            return f"check: kept by the reviewer, a person decides whether it is a unit: {r.get('reason')} ({W8_TAG})"
    return None


def excluded_by_list(rows: Iterable[dict], university_qid: str, parent_name: str, name: str) -> Optional[str]:
    """The reason in the reviewed exclusion list (data/exclusions.csv). Only a row whose
    decision is "approve" counts; blank, "strike", and "flag" rows remove nothing. Pure."""
    for r in rows:
        if (r.get("decision") or "").strip().lower() == "approve" and r.get("university_qid") == university_qid \
                and norm(r.get("parent") or "") == norm(parent_name) and norm(r.get("name") or "") == norm(name):
            return f"out of scope: exclusion list: {r.get('reason')} ({W8_TAG})"
    return None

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


_DEGREE_ABBR = {"phd", "ma", "ms", "mfa", "ba", "bs", "bfa", "jd", "llm", "mba", "edd", "md", "am", "msc"}
_GENERIC_CORE = {"", "graduate", "undergraduate", "doctoral", "phd", "masters", "master", "mba", "certificate",
                 "general", "honors"}


def core_name(name: str, unit_type: str, university: str = "") -> Tuple[str, ...]:
    """The words that tell one unit from another under one parent: without the university's
    name, small words, and, for a department or program, the words department and program
    ("Department of Chemistry" and "Chemistry"). A bracketed abbreviation of the name goes too
    ("... Leadership Development (CELD)"), but never a degree ("Theatre (PhD)"). Pure."""
    s = name or ""
    m = re.search(r"\(\s*([A-Za-z&]{2,7})\s*\)", s)
    if m and m.group(1).lower() not in _DEGREE_ABBR:
        rest = s[:m.start()] + " " + s[m.end():]
        initials = "".join(w[0] for w in norm(rest).split())
        it = iter(initials)
        if all(c in it for c in m.group(1).lower().replace("&", "a")):
            s = rest
    drop = {"of", "the", "in", "for", "and"}
    if unit_type in ("department", "program", "other"):
        drop |= {"department", "departments", "dept", "program", "programs", "programme"}
    return tuple(w for w in strip_university(s, university).split() if w not in drop)


def one_unit(a: dict, b: dict, university: str = "") -> Optional[str]:
    """Why two units under the same parent are one unit listed twice, else None. a and b:
    name, unit_type, website, source_url, qid, origin. Pure.

    - Same type and the same name words in the same order: one unit, whatever the pages say.
      A name with nothing of its own ("Graduate Program") also needs a shared page.
    - Same words in another order ("Social Sciences Division", "Division of the Social
      Sciences"): also needs a shared page, one QID, or at least 5 words.
    - Different types: only with the same website, or with the exact same name when one is
      only a Wikidata item, one has the type "other", or both have the same page. A department and the degree program of the same field stay two units."""
    ca, cb = (core_name(x["name"], x["unit_type"], university) for x in (a, b))
    same_qid = bool(a.get("qid")) and a.get("qid") == b.get("qid")
    page = evidence_agrees(a, b)
    if sorted(ca) != sorted(cb):
        return None
    if a["unit_type"] != b["unit_type"]:
        if same_qid or (page or "").startswith("same website"):
            return page or "same QID"
        if norm(strip_university(a["name"], university)) == norm(strip_university(b["name"], university)) \
                and "snapshot" in (a.get("origin"), b.get("origin")):
            return "same name, one only on Wikidata"
        # "other" means the type is not known, so it does not make two units; nor do two
        # types given to one exact name on one page.
        exact = norm(strip_university(a["name"], university)) == norm(strip_university(b["name"], university))
        if exact and " ".join(ca) not in _GENERIC_CORE and (page or "other" in (a["unit_type"], b["unit_type"])):
            return page or "same name, one of unknown type"
        return None
    if " ".join(ca) in _GENERIC_CORE:
        return page
    if ca == cb:
        return page or "same name and type"
    if page or same_qid or len(ca) >= 5:
        return page or "same name words"
    return None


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
        if kind != "office" and any(f in n for f in OUT_OF_SCOPE_FIELDS):
            continue
        if any(w in n for w in words):
            rule = "6" if kind == "office" else "1"
            return "no", f"out of scope: {kind} (rule {rule})"
    if _CENTER_RE.search(n):
        return "no", f"out of scope: center, institute, lab, or minor (rule 1, Q6; {DECIDED_Q6})"
    if _FACILITY_RE.search(n):
        return "no", FACILITY_REASON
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


# Q1: evidence agrees when two units share a website or a source page.
def norm_url(url: Optional[str]) -> str:
    """host + path, lower case, without scheme, "www.", query, fragment, or a final slash. Pure."""
    u = (url or "").strip().lower()
    u = re.sub(r"^[a-z]+://", "", u)
    u = re.sub(r"[?#].*$", "", u)
    u = re.sub(r"^www\.", "", u)
    return u.rstrip("/")


def evidence_agrees(a: dict, b: dict) -> Optional[str]:
    """The shared website or source page of two units, else None (Q1). Empty values never
    agree. a and b: website, source_url (a merged unit may list more in source_urls). Pure."""
    def urls(x, keys):
        out = {norm_url(x.get(k)) for k in keys}
        out |= {norm_url(u) for u in x.get("source_urls") or []} if "source_url" in keys else set()
        return out - {""}
    web = urls(a, ["website"]) & urls(b, ["website"])
    if web:
        return f"same website {sorted(web)[0]}"
    src = urls(a, ["source_url"]) & urls(b, ["source_url"])
    if src:
        return f"same source page {sorted(src)[0]}"
    return None


def evidence_components(units: List[dict]) -> List[List[int]]:
    """Q1: split units that share one QID into groups whose evidence agrees, through any
    chain of shared websites or source pages. Returns lists of indexes, in input order. Pure."""
    parent = list(range(len(units)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(units)):
        for j in range(i + 1, len(units)):
            if evidence_agrees(units[i], units[j]):
                parent[find(j)] = find(i)
    groups: Dict[int, List[int]] = {}
    for i in range(len(units)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


# Rule 9.1, 9.3 and 10.2: same name, different units.
def same_unit(a: dict, b: dict) -> Tuple[bool, str]:
    """Two units are one only with a shared QID and agreeing evidence (Q1), or the same name
    under the same parent, or the same name and website. Same name under other parents, or
    other types (college and campus), stays separate. a and b: name, unit_type, parent_ids,
    qid, website, source_url."""
    if a.get("qid") and a.get("qid") == b.get("qid"):
        agree = evidence_agrees(a, b)
        if agree:
            return True, f"same QID and {agree} (Q1)"
        return False, "same QID, but no shared website or source page: separate units, flagged (Q1)"
    if norm(a.get("name")) != norm(b.get("name")):
        return False, "different names"
    if a.get("unit_type") and b.get("unit_type") and a["unit_type"] != b["unit_type"] \
            and "campus" in (a["unit_type"], b["unit_type"]):
        return False, "same name, but a campus and an academic unit (rule 9.3, proposed)"
    if set(a.get("parent_ids") or []) & set(b.get("parent_ids") or []):
        return True, "same name under the same parent"
    if a.get("website") and a.get("website") == b.get("website"):
        return True, "same name and same website"
    return False, "same name under different parents: separate units (rule 9.1, Q1)"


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


def parent_links_for(parent_ids: List[str], table: Dict[str, dict] = None,
                     unit_type: Optional[str] = None) -> List[dict]:
    """One link per parent, with the rank and qualifiers of PARENT_LINK_RULES. A campus's
    links are optional (Q6: campuses are not a focus). Pure."""
    table = table or PARENT_LINK_RULES
    out = []
    for p in parent_ids:
        kind = link_kind(p, len(parent_ids))
        rule = table[kind]
        link = {"parent_id": p, "kind": kind, "rank": rule["rank"], "qualifiers": rule["qualifiers"]}
        if unit_type == "campus":
            link["optional"] = True
        out.append(link)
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


# Q4 (10.6): a department attached to the university, not to its school.
def url_under(url: Optional[str], base: Optional[str]) -> bool:
    """True when url is the base page or a page below it (same host, path under the base's
    path; a final file name such as "x.html" counts as the folder "x"). Pure."""
    u, b = norm_url(url), norm_url(base)
    if not u or not b:
        return False
    b = re.sub(r"\.(html?|php|aspx?)$", "", b)
    return u == b or u.startswith(b + "/") or re.sub(r"\.(html?|php|aspx?)$", "", u) == b


def _named(names: Iterable[str], page: dict) -> Optional[str]:
    from wikidata_discover.fetcher import name_in_text
    text = " ".join([page.get("text") or "", page.get("meta") or ""])
    return next((n for n in names if n and name_in_text(n, text)), None)


def school_evidence(unit: dict, school: dict, pages: List[dict], university_website: Optional[str] = None) -> Optional[str]:
    """Q4: why a saved page shows that the department belongs to the school, else None. Pure.
    Either the school's saved page lists the department (a page that is the school's source
    page, or under the school's website, has the department's name), or the department's own
    page (under its website) names the school. A school whose website is the university's
    own home page has no pages of its own by host. unit, school: name, aliases, website,
    source_url. pages: [{url, outcome, text, meta}] that this run saved."""
    school_web = school.get("website")
    if school_web and university_website and norm_url(school_web) == norm_url(university_website):
        school_web = None
    unit_names = [unit.get("name")] + list(unit.get("aliases") or [])
    school_names = [school.get("name")] + list(school.get("aliases") or [])
    for page in pages:
        if page.get("outcome") != "ok":
            continue
        url = page.get("url")
        if norm_url(url) == norm_url(school.get("source_url")) or url_under(url, school_web):
            hit = _named(unit_names, page)
            if hit:
                return f"the school's saved page {url} lists '{hit}'"
    for page in pages:
        if page.get("outcome") == "ok" and url_under(page.get("url"), unit.get("website")):
            hit = _named(school_names, page)
            if hit:
                return f"the department's own page {page.get('url')} names '{hit}'"
    return None


def attached_to_university(unit_parent_qids: Iterable[str], university_qid: str, unit_type: str,
                           school: Optional[str] = None, evidence: Optional[str] = None) -> Optional[str]:
    """Q4: None unless Wikidata attaches this department to the university. Then: propose
    P749 to the school when a saved page ties it to the school, else nothing is proposed
    and a person checks. The existing P749 to the university is never removed. Pure."""
    if unit_type != "department" or university_qid not in set(unit_parent_qids):
        return None
    if school and evidence:
        return (f"propose P749 to {school} ({evidence}); keep the existing P749 to the university "
                "(rule 10.6, Q4)")
    if school:
        return (f"check: Wikidata attaches this department to the university; no saved page ties it to "
                f"{school}, so no P749 to the school is proposed (rule 10.6, Q4)")
    return ("check: Wikidata attaches this department to the university and no school is known; "
            "nothing is proposed (rule 10.6, Q4)")


# ── discover --apply-rules: the rules on a tree from hierarchy_file.build_tree ──

PROTECTED_TYPES = ("school", "campus", "department", "program")
KEEP_DESPITE_CENTER_NAME = ("school", "department")


def _held_qid(n: dict) -> Optional[str]:
    for f in n.get("flags") or []:
        m = re.match(r"same QID (Q\d+) as another unit", f)
        if m:
            return m.group(1)
    return n.get("qid")


def apply_to_tree(tree: dict, root_qid: str,
                  school_evidence_fn: Optional[Callable[[dict, dict], Optional[str]]] = None) -> Dict[str, int]:
    """Apply the decided and proposed rules to the nodes of a tree (before ids are assigned).
    Changes tree in place; returns counts. The tree comes from hierarchy_file.build_tree,
    after the Q1 merge (hierarchy_file.merge_same_qid with by_evidence).

    - scope (rules 1, 6, 7, 9.2): an office, museum, library, chair, or the university itself
      is moved to left_out with its descendants. A name word alone never removes a unit typed
      school, campus, department, or program whose name also says so ("School of Library
      Science"): it is flagged instead.
    - centers, institutes, labs, minors, observatories, lab facilities, shops (Q6, Decided
      with Panos, 2026-12-08): out, by name or by type "center"; a unit typed "other"
      also by a service-center or facilities page (facility_by_page). A unit typed school or department stays, with a flag
      ("Institute of Fine Arts"), and so does a center that has departments or programs
      under it in the tree (it is acting as a school).
    - wrong P31 (9.5): a flag; the type stays the one from the name and the page.
    - one QID under several parents (Q1): merged or flagged by merge_same_qid; counted here.
    - a department attached to the university on Wikidata (Q4): school_evidence_fn(node,
      school) says whether a saved page ties it to its school in the tree. With a reason, the
      link to that school carries it and a P749 is proposed; without one, a person checks.
    Parent link rank and qualifiers come from PARENT_LINK_RULES (hierarchy_file.parent_links)."""
    nodes, snap = tree["nodes"], tree.get("snapshot") or {"units": {}}
    root = next(n for n in nodes if n.get("is_root"))
    by_key = {n["key"]: n for n in nodes}
    counts = {"left_out": 0, "left_out_center": 0, "left_out_facility": 0, "center_kept_checked": 0, "p31_reported": 0,
              "q1_merged": sum(1 for m in tree.get("merged") or [] if "(Q1)" in (m.get("merge_reason") or "")),
              "q1_kept_apart": 0, "q4_proposed": 0, "q4_checked": 0, "name_word_checked": 0,
              # Q6 extended (sports, places, courses, boards): left out in the build, before level 2
              "left_out_q6_more": sum(1 for l in tree.get("left_out") or [] if Q6_MORE_TAG in (l.get("reason") or "") or Q6_MORE_OLD in (l.get("reason") or ""))}
    children: Dict[str, List[dict]] = {}
    for n in nodes:
        for k in n.get("parent_keys") or []:
            children.setdefault(k, []).append(n)
    remove = set()
    for n in nodes:
        if n.get("is_root"):
            continue
        su = snap["units"].get(n.get("qid") or "") or {}
        p31 = [p.get("qid") for p in su.get("P31") or []]
        out, why = scope(n["name"], p31, root["name"], n.get("qid"), root_qid)
        is_center = out == "no" and "Q6" in why
        if out == "yes" and n["unit_type"] == "center":
            out, why, is_center = "no", (f"out of scope: typed center (rule 1, Q6; {DECIDED_Q6})"), True
        if out == "yes" and facility_by_page(n["unit_type"], (n.get("source_url"), n.get("website"))):
            out, why, is_center = "no", FACILITY_REASON + " (by its page)", True
        if is_center:
            acting_school = any(c["unit_type"] in ("department", "program") for c in children.get(n["key"], []))
            if n["unit_type"] in KEEP_DESPITE_CENTER_NAME or acting_school:
                kept = n["unit_type"] if not acting_school else "a center with departments or programs under it"
                n["flags"].append(f"check: {why}, but kept: {kept} (modeling rules)")
                counts["center_kept_checked"] += 1
            else:
                remove.add(n["key"])
                n["_why"] = f"modeling rules: {why}"
                counts["left_out_facility" if why.startswith(FACILITY_REASON) else "left_out_center"] += 1
            continue
        if out == "no":
            if n["unit_type"] in PROTECTED_TYPES and type_from_name(n["name"]) in PROTECTED_TYPES \
                    and "9.2" not in why and "rule 7" not in why:
                n["flags"].append(f"check: {why}, but the name and type say {n['unit_type']} (modeling rules)")
                counts["name_word_checked"] += 1
            else:
                remove.add(n["key"])
                n["_why"] = f"modeling rules: {why}"
            continue
        why31 = p31_conflict(n["name"], [p.get("label") or "" for p in su.get("P31") or []])
        if why31:
            n["flags"].append(f"wrong P31 reported: {why31}")
            counts["p31_reported"] += 1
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
    # A parent that was left out is no longer a parent of a unit that stays (its other parent).
    for n in tree["nodes"]:
        n["parent_keys"] = [k for k in n.get("parent_keys") or [] if k not in remove]
    # Q1: units on one QID that merge_same_qid kept apart.
    held: Dict[str, int] = {}
    for n in tree["nodes"]:
        if not n.get("qid") and _held_qid(n):
            held[_held_qid(n)] = held.get(_held_qid(n), 0) + 1
    counts["q1_kept_apart"] = sum(held.values())
    # Q4: departments that Wikidata attaches to the university.
    for n in tree["nodes"]:
        su = snap["units"].get(n.get("qid") or "") or {}
        wd_parents = [p["parent"] for p in su.get("parents") or []]
        if n["unit_type"] != "department" or root_qid not in wd_parents:
            continue
        schools = [by_key[k] for k in n["parent_keys"] if k in by_key and by_key[k]["unit_type"] == "school"
                   and not by_key[k].get("is_root")]
        if not schools:
            n["flags"].append(attached_to_university(wd_parents, root_qid, "department"))
            counts["q4_checked"] += 1
            continue
        for school in schools:
            reason = school_evidence_fn(n, school) if school_evidence_fn else None
            n["flags"].append(attached_to_university(wd_parents, root_qid, "department", school["name"], reason))
            if reason:
                n.setdefault("link_evidence", {})[school["key"]] = reason
                counts["q4_proposed"] += 1
            else:
                counts["q4_checked"] += 1
    return counts
