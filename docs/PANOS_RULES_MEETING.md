# Rules meeting with Panos

**Outcome (2026-12-08):** Panos decided questions 1, 3, 4, 6, 7, 8, and 12, and rules 9.1
and 9.4. The decisions are in `docs/MODELING_RULES.md` section 11 (Q1 to Q6). Rules 9.2,
9.3, and 9.5 and questions 2, 5, 9, 10, 11, and 13 stay as they are below.

Anya, 2026-11-30. One page. The full text is in `docs/MODELING_RULES.md`, sections 9 and 10.
For each item, please confirm, change, or decide. Until then, the code holds every open case
for a person ("held: rule open") and never guesses.

## Part 1: five proposed decisions (please confirm or change)

| # | Case | Proposed decision | Why |
|---|---|---|---|
| 9.1 | Tandon's Department of Mathematics and the Courant Department of Mathematics (Q101027501) | Two separate units, unless a page shows that they are one. The pair is flagged for a person. | The Tandon page says Courant's department is "the math department for both" schools. That sentence could mean one joint unit. |
| 9.2 | Alaska Bible College, proposed as a unit of Alaska Bible College | Leave it out. | A unit cannot be part of itself. It has the same name and website as the university. |
| 9.3 | Constantin College and the Eugene Constantin Campus (University of Dallas) | Two units: a school and a campus. | A campus is a place, and a college is an academic unit. A shared name does not make them one. |
| 9.4 | UAMS College of Medicine: Q7863741 and Q101024194 | Flag it for a person. Never merge on Wikidata. In our data, both QIDs point to one node. | A merge is a decision for a person. Q7863741 is the older item and has a Wikipedia article. |
| 9.5 | UC Riverside's College of Natural and Agricultural Sciences is typed "faculty". NYU's Department of Accounting is typed "business school". | Take the type from the name and the page. Report the wrong type; do not fix it. | Wikidata types are often wrong. |

## Part 2: thirteen open questions (please decide)

1. **One unit, two schools.** The Furman Center is under the Wagner school and the Law School.
   Is it one unit with two parents? Which rank and qualifiers does each parent link get?
2. **Same-name departments.** Stern's Economics and Arts and Science's Economics are two units.
   Proposed: same name under different parents means two units, unless they share a QID or a
   website. Confirm?
3. **One department under many parents.** Computer Science is under 4 parents in our NYU tree.
   Is it one unit or four?
4. **Parents in two universities.** NYU Shanghai is under NYU and East China Normal University.
   Which university's tree owns it? Our saved pages never name East China Normal University.
   Is the Wikidata statement enough evidence for that link?
5. **The Faculty of Arts and Science.** It contains the College and the Graduate School, which
   also sit directly under NYU. Is the Faculty a level of the tree? Which parent does the
   College get?
6. **Departments on the university.** 41 Wikidata department items hang directly on NYU, not on
   their school. Do we add a link to the school? What happens to the link to NYU? We never
   remove statements.
7. **Centers, institutes, labs, and minors.** Are they in scope? Do they get their own types?
   Cases: Courant's Center for Data Science (it grants degrees), the Furman Center, and a minor
   such as Political Science at NYU Abu Dhabi.
8. **Study-away sites.** NYU has 13, such as NYU Florence. Are they campuses in scope? Do they
   get a parent link? Today we do not look for their units.
9. **Renamed units.** Penn State's graduate school is now the Fox Graduate School, but Wikidata
   has the old name. Which name becomes the label? Does the old name become an alias?
10. **Typos on Wikidata.** One label says "Univeristy". Do we match through it, report it, or
    fix it?
11. **Department or program.** Stern lists 4 units under "Academic Departments and Programs".
    The page does not say which is which. How do we decide?
12. **A unit with one parent.** Which rank does its parent link get, preferred or normal? Any
    qualifiers, such as a start date?
13. **A duplicate labeled by a person, without shared evidence.** UAMS College of Medicine: the
    two items share a parent, but no website, location, or id. Anya labeled them as one unit.
    Is a person's judgment enough to suggest a merge?

## What happens after the meeting

- Anya writes each decision into `docs/MODELING_RULES.md`, with its case and reason.
- The agent fills the rank and qualifiers table in `modeling_rules.py` and replaces each
  "held: rule open" with the decision. One test changes per decision.
