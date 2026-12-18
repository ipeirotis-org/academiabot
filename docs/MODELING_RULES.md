# Modeling rules

**Status: Proposed by Anya, 2026-10-29; sections 9 and 10 added 2026-11-30; section 11
(decisions with Panos) added 2026-12-08.** A rule marked **Open** has no decision yet. Panos
decided questions 10.1, 10.3, 10.4, 10.6, 10.7, 10.8, and 10.12, and rules 9.1 and 9.4, on
2026-12-08. Section 11 has each decision. Rules 9.2, 9.3, and 9.5 are still proposals.

These rules say which units go into a hierarchy, and with which type. The code, the review
sheet, and the export follow them. Each rule has one real example from weeks 1 to 4. A
"unit" is any part of a university. The terms are in `TASKS.md` section 12.

## 1. Scope

Schools, campuses, departments, and degree programs are in scope. Each one has its own type.

Offices, museums, and libraries are out of scope. Centers, institutes, labs, and minors are
out of scope too. So are observatories, facilities, and workshops; athletics programs and
sports teams; places (corridors, courtyards, buildings); courses that are not degree
programs; and governing boards. All are decided with Panos, 2026-12-08 (section 11, Q6).

Examples:

- In scope: Stern (Q770467) is a school of NYU. Applied Psychology is a department of
  Steinhardt (check 1).
- Out of scope: the Grey Art Gallery (Q16972698) is a museum of NYU. The Elmer Holmes Bobst Library
  (Q3051566) is a library of NYU. Both are direct units of NYU in the week 3 snapshot.

**Decided with Panos, 2026-12-08 (section 11, Q6):** centers, institutes, labs, and minors
are out of scope. A unit that the LLM typed school or
department stays in, even when its name says "institute" (the Institute of Fine Arts). It
gets a flag for a person. Examples from check 1:

- Courant's Center for Data Science has its own faculty and grants degrees. Shuo's ground
  truth lists it as a department. The LLM typed it "center".
- Steinhardt's Music and Audio Research Laboratory is a lab. The LLM typed it "center",
  because the sub-unit step has no lab type.

## 2. Types

Each unit gets exactly one of these types: school, campus, department, program, center,
office, other.

Never record a department or a program as a school.

Example: in run `us-tier1`, the LLM proposed "Digital Arts" (University of Advancing
Technology) and "Online Program" (Appalachian Bible College) as schools. In the week 3
check 4 sample, Anya marked both as not a school.

## 3. What counts as a department

A department is an academic unit inside a school or college. It must meet all three tests:

1. It has its own faculty.
2. It teaches courses or runs degrees in one field, or in a group of related fields.
3. The university's own website lists it as a department, a division, or an academic unit.

The name alone does not decide.

Example: Stanford's "Department of Environmental Health and Safety" (Q101029382) has
"academic department" as its P31 on Wikidata. The name says "department", but it is a
safety office, not an academic unit. It does not meet test 1 or test 2.

## 4. Department or program

A program has no faculty of its own. A department has its own faculty (rule 3, test 1).

Example: in check 1, the LLM typed 4 Stern units as "program": Business and Society
Program; Entertainment, Media and Technology; Fintech; and Management Communication
Program. Shuo's ground truth lists all 4 as departments. The Stern page puts them under
the heading "Academic Departments and Programs", so the page does not settle it.

**Open:** how to decide when the website does not make the difference clear.

## 5. Campuses

A campus is a place. Record it with type campus.

**Campus type: Q209465, decided by Anya, approved by Panos, 2026-12-18.** A new campus gets P31 = campus (Q209465), not
satellite campus (Q4819632). Its link to the university is P749, as for every other unit. The
9 new NYU study-away sites use this class. NYU Berlin already exists on Wikidata (Q99285162,
P31 = campus), so it gets only the missing P749. P31 on existing items does not change.

A campus can have its own schools, and it can be in another country. Record a campus's
country from the campus's own page. Never copy the country from the parent university.

Examples:

- NYU Abu Dhabi is in the United Arab Emirates. Its own page,
  nyuad.nyu.edu/en/about/the-nyuad-campus/global-university.html, says "the UAE". The page
  was saved in run `subunits-20261029T135111Z-a3e3d4` (week 4, check 4).
- NYU Shanghai is in China. Its own page, shanghai.nyu.edu, was saved in the same run. That
  page names the city but not the country. A page with the full address would be stronger.
  **Flagged for review** (week 4, check 4).
- In run `us-tier1`, the LLM proposed "USU Wendover" (Utah State University) as a school.
  It is a campus. The week 3 check 4 sample marked it as not a school.

## 6. Offices

Never record an office as a unit. Examples of offices are a registrar, student services,
and career services.

Keep each office in the run log, with the flag "out of scope". The sub-unit step does this
today: an office gets `in_scope` "no".

Examples:

- In the week 1 spot check of `us-tier1`, about 7 of 40 "missing" schools were offices,
  such as "Career Services" and "Division of Student Affairs".
- The week 3 check 4 sample had "Office of the Registrar" (Welch College) and "Student
  Services" (Stone Child College).
- In check 1, the LLM found 13 offices at Steinhardt. None of them is in the department
  list.

## 7. Endowed chairs

An endowed chair is a named professorship. It is a position, not a unit. Never count a
chair as a unit.

Example: in the week 3 snapshot, 904 of Stanford's 1,228 direct units on Wikidata have
"chair" (Q1363750) as their P31. One example is the King Philanthropies Professorship. This
is the main reason why Stanford's gap in the week 3 gap report is -1,219.

## 8. Open questions

- **Decided 2026-12-08 (section 11, Q3): a unit with parents in two universities.** Example:
  NYU Shanghai has P749 to NYU and also to East China Normal University. Both parents stay.
- **Open: renamed units.** Example: Penn State's graduate school is now the "J. Jeffrey and
  Ann Marie Fox Graduate School". Wikidata has it under the old name, "Penn State Graduate
  School" (Q15265896), with no P749 or P361 to Penn State. The week 3 check 4 sample found
  it. Alignment by name alone did not find it.
- **Open: typos on Wikidata.** It is not decided whether we match through a typo, fix it, or
  report it to a person. Example: the English label of Q10867642 is "University of
  Michigan–Shanghai Jiao Tong Univeristy Joint Institute", with "Univeristy" for
  "University". It is a joint institute with P749 to the University of Michigan (Q230492)
  and to Shanghai Jiao Tong University (Q525169). The week 3 snapshot `snapshot-us-tier1`
  has it, and week 3 check 3 found it. It is the only label with this typo in the 1,519
  snapshots.

## 9. Proposed decisions (Proposed by Anya, to confirm with Panos)

These five rules are proposals. The code follows them until Panos confirms or changes them.
Each one is marked "Proposed by Anya, to confirm with Panos" (2026-11-30).

### 9.1 Same name, different schools: Tandon and Courant Mathematics

**Decided with Panos, 2026-12-08 (section 11, Q1).** The two stay separate and flagged. Tandon's Department of Mathematics and the Arts
and Science (Courant) Department of Mathematics (Q101027501) are separate units, unless a page
shows that they are one unit.

Reason: two schools can each have a department with the same name (rule 10.2). The Tandon page
engineering.nyu.edu/academics/departments says: "The Courant Department of Mathematics is the
math department for both the Faculty of Arts and Science and the Tandon School of Engineering."
That sentence says one department serves both schools. If Panos accepts the page as proof,
Mathematics becomes one joint unit with two parents (rule 10.1). Until then, the code keeps
them separate and flags the pair for a person. In the annotation pilot (P16), both annotators
answered `unclear` for Tandon as the parent.

### 9.2 The unit is the university: Alaska Bible College

**Proposed by Anya, to confirm with Panos.** When a proposed unit is the university itself,
leave it out of the hierarchy, with the reason in the file's `left_out`.

Reason: a unit cannot be part of itself. In the A1 sample (A1-045), the unit "Alaska Bible
College" is the university Alaska Bible College (Q4708506), with the same website.

### 9.3 Same name, different types: Constantin College and Eugene Constantin Campus

**Proposed by Anya, to confirm with Panos.** Constantin College (a college of the University of
Dallas) and the Eugene Constantin Campus (its Rome campus, udallas.edu/rome) are two separate
units: one school and one campus.

Reason: a campus is a place and a college is an academic unit (rule 5). A shared name does not
make them one unit. In the A1 sample (A1-114), the search found the college, not the campus.

### 9.4 Two Wikidata items for one unit: UAMS College of Medicine

**Decided with Panos, 2026-12-08 (section 11, Q5).** When Wikidata has two items for one unit, flag the
pair for a person. Never merge the items, and never write to Wikidata.

In our data, both QIDs lead to one node. The canonical QID is used for matching, joins, and
counts. The other QID stays in `wikidata_duplicates`. The canonical QID is the item with a
Wikipedia sitelink, then the item with more statements, then the lower Q-number. A pair counts
as one unit only with evidence: the same parent and the same location or website, or a shared
ISNI (P213), Ringgold (P3500), or ROR (P6782) id. A shared name is never enough. A college is
never paired with its university or with a hospital.

Reason: a merge on Wikidata is a decision for a person. Example: the University of Arkansas
for Medical Sciences College of Medicine has two items, Q7863741 and Q101024194 (A1-134).
Q7863741 is the older item and is the proposed canonical QID.

### 9.5 Wrong P31 on Wikidata

**Proposed by Anya, to confirm with Panos.** Take the unit type from the name and the page, not
from P31. Report a wrong P31 in the structure check. Do not fix it.

Reason: Wikidata types are often wrong. Examples: the College of Natural and Agricultural
Sciences at UC Riverside (Q101028421, A1-141) is typed as a faculty; "New York University
Department of Accounting" is typed as a business school (week 5).

## 10. Open questions for Panos

Each question has a real case. The code gives every open case below the result "held: rule
open", so a person decides, until Panos sets the rule. Questions 1, 3, 4, 6, 7, 8, and 12
were decided on 2026-12-08: section 11 has the decisions.

1. **Joint unit in one university.** *Decided 2026-12-08: section 11, Q2.* The Furman Center (Q594306) has P749 to Wagner and P355
   from the Law School. Is it one unit with two P749 parents? Which rank does each link get
   (both normal?), and which qualifiers?
2. **Same-name departments.** Proposed default, already in the code: departments with the
   same name under different parents are separate units, unless they share a QID or a
   website. Confirm.
3. **One department under several parents.** *Decided 2026-12-08: section 11, Q1.* Computer Science is in the NYU tree under 4
   parents. Is it one unit with several parents, or several units?
4. **A unit with parents in two universities.** *Decided 2026-12-08: section 11, Q3.* NYU Shanghai has P749 to NYU and to East China
   Normal University (Q2034790). Which register owns it? Which rank and qualifiers does each
   link get? No saved page names East China Normal University: is the Wikidata statement
   enough evidence for that link?
5. **The Faculty of Arts and Science.** Q107684046 contains the College of Arts and Science and
   the Graduate School of Arts and Science, which also sit directly under NYU. Is the Faculty
   a level of the tree? Which parent does the College get?
6. **Departments attached to the university.** *Decided 2026-12-08: section 11, Q4.* 33 Wikidata items, such as "New York University
   Department of Accounting", hang directly under NYU and not under their school. Do we add
   P749 to the school? What happens to the existing link to NYU? (We never remove statements.)
7. **Centers, institutes, labs, and minors** *Decided 2026-12-08: section 11, Q6.* (rule 1): in scope, and with which type? Cases:
   Courant's Center for Data Science, the Furman Center, a minor such as "Political Science"
   at NYU Abu Dhabi.
8. **Study-away sites.** *Decided 2026-12-08: section 11, Q6.* NYU has 13 (for example NYU Florence). Are they campuses in scope?
   Do they get P749? Today their children are not looked up.
9. **Renamed units** (section 8): which name becomes the label, and does the old name become
   an alias?
10. **Typos on Wikidata** (section 8): match through, report, or fix?
11. **Department or program** (rule 4): how to decide when the page does not say.
12. **Rank and qualifiers of a single-parent link.** *Decided 2026-12-08: section 11, Q2.* Preferred or normal? Any qualifiers, such
    as start time (P580)?
13. **Hand-labeled duplicate without shared evidence: is a person's judgment enough to suggest
    a merge?** Case: the UAMS College of Medicine has two items, Q7863741 ("UAMS College of
    Medicine", medical school, website medicine.uams.edu, Little Rock, 1 sitelink) and
    Q101024194 ("University of Arkansas for Medical Sciences College of Medicine", faculty,
    ISNI 0000000403925148, Ringgold 155638). Both are P361 of the university (Q941298); neither
    has P749 or P276. They share no website, location, ISNI, or Ringgold id, so rule 9.4 does
    not suggest a merge, although Anya labeled them as one unit in the A1 sample (A1-134).

## 11. Decisions with Panos (2026-12-08)

Panos decided these questions on 2026-12-08. `modeling_rules.py` follows them, and
`discover --depth 2 --apply-rules` applies them inside the run.

### Q1. One department under several parents (questions 10.3 and 10.2, rule 9.1)

**Case.** In the week 6 NYU file, 97 nodes were "uncertain". Each one shared a QID with
another node, so the code removed the QID. Example: Computer Science (Q101027490) sat under
the College of Arts and Science, the Graduate School of Arts and Science, the Faculty of Arts
and Science, and Courant.

**Decision.** A department under several parents is one node with several parents. Nodes
that share a QID become one node only when the evidence agrees: the same website or the same
source page. A chain counts: when A and B share a website, and B and C share a source page,
all three are one node. Nodes whose evidence does not agree stay separate. They lose the QID
and get a flag, and a person decides. Tandon's and Courant's Departments of Mathematics stay
separate: their websites and source pages differ.

**Reason.** A shared QID can come from a wrong alignment choice. A shared website or source
page is independent evidence that the nodes are one unit.

Decided with Panos, 2026-12-08.

### Q2. Joint units and the rank of every parent link (questions 10.1 and 10.12)

**Case.** The Furman Center (Q594306) has P749 to Wagner and P355 from the Law School.

**Decision.** Write one P749 to each parent, with normal rank and no qualifiers. A link to a
single parent also gets normal rank and no qualifiers.

**Reason.** Panos said that any link is acceptable when the unit is linked. Normal rank and
no qualifiers is the simplest form that QuickStatements can write.

Decided with Panos, 2026-12-08.

### Q3. Parents in two universities (question 10.4)

**Case.** NYU Shanghai has P749 to NYU and to East China Normal University (Q2034790).

**Decision.** A unit can have parents in two universities. NYU Shanghai keeps both. Each link
is a normal P749 (Q2). Page metadata counts as evidence: the page title, the meta
description, and the og tags (og:title, og:description, og:site_name). The name check reads
them as well as the visible text.

**Reason.** Some pages name the unit or its parent only in the metadata. The saved page text
and its hash do not change, so node versions stay the same.

Decided with Panos, 2026-12-08.

### Q4. Departments attached to the university (question 10.6)

**Case.** 41 Wikidata department items, such as "New York University Department of
Accounting", have P749 to NYU and not to their school.

**Decision.** Propose a P749 to the school only when the evidence shows that the department
belongs to that school. One of these is enough:

1. A saved page of the school lists the department. The page is the school's source page, or
   a page under the school's website, and the department's name is on it.
2. The department's own page (a page under its website) names the school.

A page that only belongs to the school because it is on the university's home site (the
school's website is the university's website) does not count. Without such a page, propose
nothing, and flag the unit for a person. Never remove the existing P749 to the university.

**Reason.** A unit that the LLM placed under a school is not proof by itself. We never
remove statements from Wikidata.

Decided with Panos, 2026-12-08.

### Q5. Wikidata duplicates (rule 9.4)

**Case.** The UAMS College of Medicine has two items, Q7863741 and Q101024194.

**Decision.** Flag the pair for a person to review. We never merge items on Wikidata.

**Reason.** A merge on Wikidata is a decision for a person.

Decided with Panos, 2026-12-08.

### Q6. Scope (rule 1, questions 10.7 and 10.8)

**Case.** Courant's Center for Data Science, the Furman Center, a minor such as "Political
Science" at NYU Abu Dhabi, and NYU's 13 study-away sites.

**Decision.**

- Campuses, schools, and degree programs are in scope. Departments stay in scope.
- Campuses are not a focus. A link to a campus is optional (`optional` on the parent link).
- Study-away sites stay campuses. Their children are not looked up.
- Centers, institutes, labs, and minors are out of scope. **Decided with Panos,
  2026-12-08.** Reason: they are not one of the levels that Panos wants on Wikidata
  (university, school or campus, department, degree program). A unit typed school or
  department stays in, with a flag, even when its name says "institute" or "center".
- Observatories, facilities, and workshops are out of scope like labs. **Decided with
  Panos, 2026-12-08.** Reason: they are places and services for research, not academic
  units. We found them in the Caltech pilot. The name decides by a whole word
  ("Palomar Observatory", "Liquid NMR Facility", "Glass Shop"). The code reads "workshop" as
  a shop for research (a glass shop, a machine shop), so the word "Workshop" alone does not
  remove a unit: the Iowa Writers' Workshop is a degree program. A unit typed "other" is also out when its source page or website is a
  service-center or facilities page ("Mass Spectrometry", cited from the Caltech CCE
  service-centers page). A department or program on such a page stays in.
- Four more kinds are out of scope (found in the MIT run). **Decided with Panos,
  2026-12-08.** Reason: none of them is an academic unit. A team or an athletics program
  does not teach, a place or a building is not an organization, a course is not a degree
  program, and a board governs the university but is not one of its units. These rules
  apply only with `discover --apply-rules`.
  - Athletics programs and sports teams: a P31 with "sports team", "sports club", or
    "athletic", or the word "Athletics" in a name that does not also say department, school,
    or program. Example: MIT Engineers (P31 "university and college sports club") and its
    31 teams. "Athletic Training" (a degree program) and the Department of Physical
    Education stay in.
  - Places: a P31 such as corridor, courtyard, quadrangle, plaza, stadium, arena, or
    residence hall, or "geographic location" with no academic P31. Examples: the Infinite
    Corridor and Killian Court. Buildings were already out (section 6). A campus is never a
    place: a unit typed or named campus, with a P31 that says campus, or a study-away site.
  - Courses that are not degree programs: a P31 such as course or online course, or
    "(Wikiversity course)" in the name. Examples: MIT Bootcamps, "Introduction to
    Brain-Computer Interfaces (Wikiversity course)". A unit with a degree program P31 stays in.
  - Governing boards, like offices: a P31 such as board of directors or board of trustees,
    or "Board of Trustees" or "Board of Regents" in the name. Example: the MIT Corporation.
- These four kinds are left out when the tree is built, before level 2. So a unit left out
  is never looked up, whatever its Wikidata type says. Before this rule, the word "college"
  in "university and college sports club" made MIT Engineers a school, and its lookup cost
  about $3.50.
- A Wikidata item with a doctoral, graduate, or academic program P31 is typed program
  (the MIT-WHOI Joint Program). A P31 that also says school, college, faculty, or
  department keeps that type (Harvard-MIT HST is "medical school | doctoral program").
- Checked on the 1,519 us-tier1 snapshots (2026-12-08): the rule catches 72 places, 70
  sports teams or athletics programs, 12 boards, and 5 courses. Only 5 are not plainly
  non-academic: 3 residence halls with "college" in the name, and the Lushootseed Language
  Institute (twice). Other rules already left all 5 out (buildings and Q6 centers).

**Reason.** Panos named the levels that he wants on Wikidata. The other kinds can come back
when he confirms.

Decided with Panos, 2026-12-08.

## 12. Week 8 additions (Anya, 2026-12-11)

The CUNY run showed units that no rule left out. These kinds are out with `--apply-rules`.
The reason of each unit holds the tag "week 8 rules, 2026-12-11".

| Kind | Applies to | Status |
|---|---|---|
| Administrative divisions | type "other", and every word of "Division of ..." is administrative | rule 6 |
| Endowed chairs and positions | any type | rule 7 |
| Offices named department (Student Affairs; Public Safety) | any type | rule 6 |
| K-12 schools | any type but department, program, and campus | **Decided, 2026-12-11** |
| Continuing education divisions | type "other", with no school, department, or program below it on Wikidata | **Decided, 2026-12-11** |
| Clinics (law clinics, legal services, health clinics), at every university; never a department or a degree program | any type but department and campus | **Decided, 2026-12-11** |
| Archives and buildings | type "other", or a unit only Wikidata names | Anya |
| Media and publishing; foundations, unions, associations | type "other" | Anya |
| Units in `wikidata_discover/data/exclusions.csv` | only rows with the decision "approve" | Anya, one by one |

**Decided, 2026-12-11.** These three kinds are out of scope:

- **K-12 schools.** Reason: they teach children. They are not part of the university's degree programs.
- **Continuing education without a degree.** Reason: it offers courses but grants no degrees. A
  unit that grants degrees stays.
- **Clinics.** Reason: they give a service or practical training (law students may take them for course credit), but
  they aren't departments or degree programs.

The rules did not change on that date, only their status. The 12 final files of week 8 were
written before. Their reasons still say "to confirm with Panos", which means the same rule.

- An academic division always stays: Caltech's six divisions, Chicago's divisions. A school of
  professional studies or an extension school that grants degrees stays.
- Rule 7 now also reads the Wikidata types chair (Q15026), lecturer, adjunct professor, dean,
  and head of department. Q15026 is the piece of furniture. Editors used it by mistake for 109
  units below Stanford.
- The parent's name does not give a unit its type. "Brooklyn College Heating Plant" is not a college.
- No unit is listed twice under one parent (`modeling_rules.one_unit`). Copies came from two
  places. One school had two or three names, each was looked up, and the children of every copy
  stayed. Or two samples wrote one name in two ways ("Chemistry", "Department of Chemistry").
  A department and the degree program of the same field stay two units, with a flag, unless they
  have the same website. Two Wikidata items for one unit: one node keeps the first QID, and the
  second goes to `wikidata_duplicates`.

## 13. Both items of a duplicate pair get the parent link (2026-12-18)

Decided by Anya, 2026-12-18.

**Case.** One unit can have two items on Wikidata. An example is the Grossman Long Island School of
Medicine: Q107684047 and Q135067824. Before this rule, the export linked only the item that we chose.

**Decision.** When a unit has a confirmed duplicate, the export adds the missing P749 to both items,
with the same reference.

- **Confirmed** means that a person accepted the unit and its row showed both QIDs
  (`wikidata_duplicates` on the review sheet). A search candidate is not a confirmed duplicate.
- An item that already has the right P749 gets no line. The export reads both items from Wikidata first.
- An item that was merged (a redirect), or that is another unit in the file, gets no line.
- The manifest lists each extra line with the reason "duplicate of" and the QID of the chosen item.
- The pair stays flagged as a possible merge, in `wikidata_duplicates` and in the review proposals
  list. A person decides. We never merge items (section 9.4).

**Reason.** Both items describe the same unit, so the parent link is true for both. If a person
merges the items later, the links become one.
