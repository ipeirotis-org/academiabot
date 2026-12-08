# Instructions: checking university units (pilot, 20 items)

Each row of the sheet is one **unit** of a university: a school, a department, a program, a
center, or a campus. Most rows are units of New York University (NYU); 8 rows are units of
8 other U.S. universities. A computer program found the unit on the web and proposed two
things about it. You check both. You need no knowledge of Wikidata.

## What is on each row

- **unit_name**: the name of the unit.
- **proposed_parent**: the larger unit that the unit is said to belong to (for example, a
  department belongs to a school).
- **source_url** and **excerpt**: the web page where the unit was found, and the part of that
  page that names the unit (at most about 100 words). Many excerpts are menus or lists of
  departments, not full sentences.
- **proposed_wikidata_qid**, **wikidata_label**, **wikidata_description**, **wikidata_link**:
  an entry in Wikidata (a free online database, like a Wikipedia for facts) that may describe
  the same unit. A QID is the entry's number, such as Q49210 (New York University).

## Question 1: the parent

**Do the excerpt and the page show that the unit is part of the proposed parent?** Answer
`yes`, `no`, or `unclear` in `Q1_parent_answer`.

1. Read the excerpt first.
2. Open the source_url and check the page too. Do this on every row, also when the excerpt
   is clear.
3. Answer from both. If the excerpt and the page agree, answer as usual (steps 4 to 6).
   If they disagree, answer from the page. Write in `notes` that the excerpt and the page
   disagree, and how.
4. Answer `yes` only when the page (or the excerpt) shows that the unit belongs to the parent.
   A list of departments on the parent's own page counts. A page header such as
   "NYU Stern / Departments" counts.
5. Answer `no` when the page shows that the unit belongs to a different parent.
6. Answer `unclear` when the page names the unit but does not show which parent it belongs to.
7. Copy the words that support your answer into `Q1_supporting_quote` (one short quote).
   If the excerpt has no such words, copy the quote from the page.

If the page does not load, answer from the excerpt alone. Write "page did not load" in `notes`.
If the excerpt says "[No saved copy of this page]" and the page does not load, answer `unclear`.

Include the time to open and read the page in `time_spent_minutes`.

Small differences in the name are fine: "Dept. of Finance" is "Department of Finance".
Answer Question 1 without looking at the Wikidata columns.

## Question 2: the Wikidata entry

**Is this Wikidata entry the same unit?** Answer `yes`, `no`, `unclear`, or `no item proposed`
in `Q2_wikidata_answer`.

1. If the QID column is empty, answer `no item proposed`. Go to the next row.
2. Read the label and the description. If you are not sure, open the wikidata_link.
3. Answer `yes` when the entry is this unit, also under an older name.
4. Answer `no` when the entry is a different thing: the whole university, another campus, a
   different department with a similar name, a building, a person, or an article.
5. Answer `unclear` when the entry has too little information to decide.

The entry's own parent on Wikidata can be wrong or missing. That does not make the answer `no`.

## Notes and time

- Write anything odd in `notes`: a spelling error on the page, a page that does not open, a
  unit that looks like an office and not an academic unit.
- Write the minutes you spent on the row in `time_spent_minutes` (a whole number).

## Three worked examples (made up; they are not in the sheet)

**Example 1: yes, yes.** Unit "Department of Chemistry", parent "College of Science". Excerpt:
"College of Science / Departments: Biology, Chemistry, Physics". QID Q123, label "Example
University Department of Chemistry", description "academic department". Q1 `yes`, quote
"College of Science / Departments: Biology, Chemistry, Physics". Q2 `yes`: same unit; the
university's name in front is normal on Wikidata.

**Example 2: parent right, entry wrong.** Unit "School of Engineering", parent "Example
University". Excerpt: "Our schools: School of Business, School of Engineering, School of Law".
QID Q456, label "Example University", description "private university in Ohio". Q1 `yes`, quote
"Our schools: ... School of Engineering". Q2 `no`: the entry is the whole university, not the
school.

**Example 3: unclear.** Unit "Center for Urban Studies", parent "School of Law". Excerpt: "News:
Center for Urban Studies hosts a talk with law and planning students." QID empty. Q1 `unclear`,
quote "Center for Urban Studies hosts a talk with law and planning students": the page names
the center but does not say which school it belongs to. Q2 `no item proposed`.
