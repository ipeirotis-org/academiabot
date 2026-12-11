# SPECS.md

The full build specification for each week of `TASKS.md`. This file is for the coding agent. Students read the short version of each week in `TASKS.md`; the agent builds to the full
version here.

How to use it:

1. The student names a track and a week. `TASKS.md` section 4 has the dates.
2. Read that week here, and the matching week in `TASKS.md`.
3. The acceptance test is the "You check it by" steps of that week in `TASKS.md`, plus the
   **Tests** list of that week here. Write each item of the Tests list as a pytest test.
   Make them all pass, and show them passing.
4. Read the parts of `AGENTS.md` it points to ("Run log", "Hierarchy file", "Running
   collection in the cloud").

Until 2026-11-04, `TASKS.md` held a long version of each week. On that date it was cut to a
short version for the students. Every rule it held is here now: in the build text of each
week, in its Tests list, and in the method of each research question. The schedule moved on
the same date; the week numbers stayed the same.

Section numbers in this file ("section 8") refer to `TASKS.md`. The SPARQL queries are in
`docs/SPARQL_QUERIES.md`. When this file and `AGENTS.md` disagree, stop and ask. When a week
changes, change it here and in `TASKS.md` in the same pull request.



## Anya's track: build the hierarchy

### Anya, week 2 (Oct 9 to 15)

**Record everything.** A run log in BigQuery with four tables: `runs` (one row per command
run), `llm_calls` (every prompt and raw response), `evidence` (every web page fetched),
`candidates` (every unit proposed, with links to the calls and pages that produced it). Big
text goes to Cloud Storage; the row keeps the path. Local JSON files when GCP is unreachable.
Also: `config.py` reads API keys from Secret Manager when `.env` has none.

**Checked by (done):** two NYU runs both in BigQuery; a school name found in one raw
response in Cloud Storage; a run with `.env` deleted still works; with the cloud writer
made to fail (a bucket that does not exist), the run, calls, evidence, and candidates are
all in `wikidata_discover/results/runs/`.

### Anya, week 3 (Oct 16 to 22)

**What Wikidata already has, and what is missing.** A `snapshot <QID>` command that saves a
university's whole subtree as Wikidata has it today: every unit below it through P749, P361,
P527, P355, P199, crawled one unit at a time over full statements (every rank except
deprecated, with each statement's rank and qualifiers kept, using the per-unit query in
`docs/SPARQL_QUERIES.md`), plus every unit's own upward P749 and P361 statements (the parents
query there),
so a second parent outside the university's tree is kept too (NYU Shanghai also has P749 to
East China Normal University), with labels, other names, P31, website (P856), ROR id (P6782),
and parents. A one-time import of the `us-tier1` results into `candidates`, marked as legacy:
the cached LLM answers in the bucket become `llm_calls` rows marked legacy (no raw response or
prompt was kept), the evidence ids stay empty, and each row points to the original CSV in the
bucket, so nothing looks more traceable than it is. A gap report over the 1,519 universities:
per university, units on Wikidata, units the LLM proposed, how many linked, orphan, missing,
and how many units the old crowd table (`docs/BACKGROUND.md`) has, where it has the university.

**Checked by (done):** for NYU, every unit of the "every unit below a university" query in
`docs/SPARQL_QUERIES.md` is in the snapshot, and one extra unit that only the full-statement
crawl sees was checked by hand; for 5 units, other names, P31, website, ROR id, and parents
match each unit's Wikidata page; 20 random "missing" schools from the gap report were
searched by hand (also as "university name + school name"), which gave the week 6 baseline.

### Anya, week 4 (Oct 23 to 29)

**Departments, with evidence.** The LLM step takes any unit (a university or a school) and
returns its sub-units. Each comes with a name, a type (department, program, center), a website
if known, **one source URL**, and its country with the page or address that shows it (the
parent's country is only a starting guess that must be confirmed, since a unit can sit abroad:
NYU Abu Dhabi). Web search or grounding turned on for Anthropic and Gemini too. Each provider
can also be run on its own (a `--provider` option), so Shuo can compare them on departments;
`discover` keeps using the first provider that answers until week 8. Every cited page is
fetched once and saved: HTTP status, final URL after redirects, content hash, page text, all in
the `evidence` table and linked to the candidate. A unit without a URL is kept and flagged. The
URLs come from an LLM, so the fetcher only follows `http` and `https`, refuses any address that
is not public (localhost, private networks, cloud metadata) on the first request and on every
redirect, and stops after 5 redirects, 5 MB, or 20 seconds. It connects to the exact address it
checked, so a name that resolves to a public address when checked and a private one a moment
later (DNS rebinding) cannot slip through. A refused URL is recorded as refused.

**Checked by (done):** the three NYU schools of Shuo's ground truth scored with Shuo's
scorer; 5 saved pages each contain the unit's name; a dead URL is saved with its status and
the run does not crash; NYU Abu Dhabi and NYU Shanghai come out with their own countries and
a page for each; `http://localhost/`, `http://169.254.169.254/`, and a public URL that
redirects to one of them are all refused, with nothing fetched; a hostname whose DNS answer
changes from public to private after the check is contacted only at the public address.

### Anya, week 5 (Nov 6 to 12)

**The hierarchy file.** `discover --depth 2` writes one hierarchy file per university (format
in AGENTS.md): one node per unit with a stable id, parents and whether each link exists on
Wikidata, QID or none, alignment status, evidence, and the run and calls that proposed it.
Every in-scope unit from the week 3 snapshot goes in too, even if no LLM named it, and gets its
departments looked up like any other. So does the Wikidata subtree of any unit that alignment
matches to an existing item outside the snapshot: it is crawled and merged before the file is
written. It also gets the week 4 evidence step for itself (a saved source page, from its
website or a search, and its country), since the snapshot holds only what Wikidata says. Ids
come from a register that keeps a unit's id when it is renamed, moved, or later matched to a
QID. The same nodes go into a `nodes` table in BigQuery. Every level is written to the run log.

**Tests:**

- Remove one school from the LLM's answer by hand. It is still in the file (from the
  snapshot), and its departments are looked up.
- Rename one unit and give another a QID, then run again. Both keep their node ids.
- A second run on the same input gives every unit the same node id.
- Every node has a source URL or a flag.

### Anya, week 6 (Nov 13 to 19)

**No duplicates.** Before calling a unit "new", search harder: full-text search, not only label
prefix (the prefix search missed "Boston University Wheelock College..."); the name with the
university's name in front; other names and abbreviations; the website domain (P856); items
whose parent is any unit already in the tree. Then an LLM picks one of the candidates or none
(choose from the list, not yes or no per item). Inside our own tree, merge nodes that are the
same unit under two names. When Wikidata itself has two items for one unit, flag it for a
person and never merge it ourselves. Every node records the candidates looked at and the reason
for the choice. Behind a flag, a second way to decide: ask yes or no for each candidate
separately. It is the baseline for research question A1.

**Research question A1, method.** The 150 units come from every status, so that both rates
have a denominator:

1. Draw 150 units from `us-tier1` at random: 100 that it called missing, and 50 that it
   called linked or orphan. Record the seed. These are the two strata.
2. The student labels each by hand: the right QID, or "none". When Wikidata has two items
   for the unit (like Kent State Geauga), the label lists all of them.
3. A link to any one of the duplicates counts as right. Score separately whether the
   pipeline flagged the duplicate.
4. False-new rate: of the units a method calls new, the share that have a QID. False-link
   rate: of the units a method gives a QID, the share given the wrong one. Measure both
   before and after this week, for each kind of search, and for both ways to decide (choose
   from the list; yes or no per candidate) on the same 150 units. Record which search found
   each item.
5. Report each rate per stratum and overall. The overall rate is weighted: give each labeled
   unit a weight equal to the size of its stratum in `us-tier1` divided by the number
   sampled from it; add up the weights in the numerator and, separately, in the denominator;
   divide the first sum by the second. Never average the two stratum rates, because a method
   can move units between "new" and "linked".

**Tests:** a unit found only by full-text search is linked, not new; two of our nodes for
one unit under two names are merged; two Wikidata items for one unit are flagged and not
merged; every node records its candidates and the reason; the yes-or-no mode runs behind its
flag and leaves the default unchanged. Added in the review of pull request 27: a failed details
query makes the unit uncertain, never new; a decision that no provider can make makes the unit
uncertain, and the run continues; a deadline still stops the attempt; the same decision asked
twice at the same time is sent once.

### Anya, week 7 (Nov 20 to 26, Thanksgiving)

**The messy cases.** Code that follows `docs/MODELING_RULES.md`: joint departments get two
parents (with the rank and qualifiers the rules set for each link), same-name departments stay
separate, renamed units are handled the way the rules say, campuses and offices are handled the
way the rules say. One test per rule.

### Anya, week 8 (Nov 27 to Dec 3)

**Twelve universities.** An `--extract` flag that picks the extraction setup (one provider, or
two generators and a judge). Set it to the setup Shuo chose at the end of week 6, then run
depth 2 on all 12 ground-truth universities, written to the run log, with a summary table per
university. A replay mode reruns one university from what was stored with the run and asks
nothing again: the Wikidata snapshot and the saved pages; the stored response of every
alignment search (prefix, full-text, website, parent); and the run's own copy of the id
register and the cross-register decisions, read-only. A normal rerun can differ, because
Wikidata or a page changed; that is correct.

**Tests:** a replay sends no request to Wikidata, the web, or an LLM, and gives numbers
identical to the original run; a replay never writes to the id register or to
`cross_register.json`.

### Anya, week 9 (Dec 4 to 10)

**A correct export.** The QuickStatements exporter reads the hierarchy file and the `reviews`
table. It links with P749 (not P361), puts a reference on every statement from the evidence for
that statement (the page that shows the unit belongs to that parent for each P749, the
country's own source for P17, with the date it was retrieved; the manifest records which),
writes one file per level, and handles each status: **new** gets the minimum statement set,
with a P749 to every parent (both, for a new joint unit) and P17 from the node's own country
(never assumed from the university: NYU Abu Dhabi is not in the U.S.), **orphan** gets only the
missing P749s, with the rank and qualifiers `docs/MODELING_RULES.md` sets for joint units,
plus, for a P749 that exists with the wrong rank or qualifiers, the missing qualifiers added to
it (only when the item has exactly one P749 to that parent; QuickStatements adds qualifiers to
the first matching statement, so with two the whole fix is a hand edit) and a hand-edit line in
the manifest for any rank or qualifier value that differs (QuickStatements cannot change a
rank), **linked** gets no statement, **pending** (an existing unit whose only unlinked parent
is new) waits for `ingest-qids`, **uncertain** is never exported. A "fix" verdict is never
exported directly: the correction is applied to the hierarchy file (a corrected source URL goes
through the fetcher first), which makes a new node version, and that version needs its own
accept. Which verdicts authorize a unit (how many accepts, whether any reject blocks it,
experts only or not) is read from `review_protocol.json`, so the rule Shuo writes in week 10 is
the rule the export applies; the week 9 exporter ships a `review_protocol.json` with the
default (one blind expert accept and no reject), and Shuo's week 10 protocol replaces it.
Accepts are counted per distinct reviewer, never per row: one person's blind and second-pass
accepts count once. A reviewer's latest blind verdict is what counts toward the accepts; a
reject or a fix from that reviewer in either pass blocks (a fix means only the corrected
version can be accepted). At least one accept must come from an expert, whatever the protocol
says, because Prolific workers judge only the claim and never see the QID, country, type,
website, rank, or qualifiers. If the file is missing or invalid, the export refuses to run.
Next to each QuickStatements file it writes a manifest: for every statement, the node_id,
node_version, and review ids that authorize it, and for every in-scope node of that level not
exported, the reason (already linked, rejected, uncertain, not enough verdicts, parent not yet
uploaded). It refuses any unit without a human verdict on its current version: a verdict given
to an earlier version of the unit (different name, parent, QID, alignment candidates, or
evidence) does not count. A joint unit gets one P749 for each parent link that is missing. A
department whose parent school is new is held back: after the school file is uploaded, an
`ingest-qids` command records the schools' new QIDs (each confirmed by a person) and reruns
alignment for their departments, so a department that already had a QID now shows its link to
the new school as missing; only then is the department file written. Check this with one
existing department under a new school: the department file adds its P749. And with one
existing joint unit whose second P749 lacks its qualifiers: the file adds them, and a wrong
rank shows up in the manifest as a hand edit.

**Tests** (preview only: never run a file in QuickStatements):

- One row with an accept and a second reviewer's reject is refused under the default rule.
- With the rule set to two accepts, one row with two accepts from the same reviewer (blind
  and second pass) is refused.
- One new unit outside the U.S. gets its own country in P17.
- One new joint unit gets two P749 statements, with their qualifiers.
- Linked units appear in the manifest as "already linked".
- Remove one verdict: the export refuses that row.
- The manifest has one line per statement, with its node and version.
- One existing department under a new school: after `ingest-qids`, the department file adds
  its P749.
- One existing joint unit whose second P749 lacks its qualifiers: the file adds them. A
  wrong rank appears in the manifest as a hand edit.
- Without `review_protocol.json`, or with an invalid one, the export refuses to run.

### Anya, week 10 (Dec 11 to 17, together with week 11)

First, fixes the upload needs. Then **page first**, for research question A2: an
`--extract page-first` mode that finds the unit's own page listing its sub-units (on the unit's
website, else by search), saves it, and extracts units from the saved text only, each citing
that page. A2 is measured on the 6 ground-truth schools, for both modes: precision, recall,
the share of units whose page supports them (Shuo's week 6 verifier), and cost.

**Tests:** in page-first mode, every unit cites the one saved page, and its name is in the
text of that page.

### Anya, week 11 (Dec 11 to 17, together with week 10)

Cleanup. All tests pass. Boxes ticked in `TASKS.md`.

## Shuo's track: check the hierarchy

### Shuo, week 2 (Oct 9 to 15)

**A scorer.** Loads a department ground-truth CSV (one row per department: parent, name, type,
`source_url`, `qid`) and scores any list against it: precision and recall on names, and
alignment accuracy on QIDs (right QID, or rightly "new"). When parents are given, also edge F1
(right parent) and ancestor F1 (right university). Matching is one to one and within the same
parent: one proposed name can match only one true department, a repeated name counts once, and
two departments with the same name under different schools are different rows. A proposed
department left over after that, whose name matches a leftover true department under another
school, counts as found for name recall but has the wrong parent: it is wrong for edge F1, and
it gets 1 of its 2 ancestors (the university) right for ancestor F1 (Shuo's choice, 2026-10-16).

**Checked by (done; `tests/test_dept_scorer.py`):** the ground truth plus 2 made-up names
gives recall 100% and precision N/(N+2); one real name removed gives recall (N-1)/N; one
changed QID lowers alignment accuracy by exactly 1/N; one real department proposed twice
counts once and lowers precision; two same-name departments under two schools, one proposed
under the wrong school, give one right and one wrong.

### Shuo, week 3 (Oct 16 to 22; finish by Nov 12)

**Parallel extraction: do independent LLMs agree?** Each provider lists the schools of the 12
eval universities and of the 6 small universities below (as soon as their ground truth is in)
on its own, 3 runs each, through the existing extractors. Each run gets a sample number that is
part of its cache key, so the three runs are three real calls (not one call read back from the
cache three times) and a rerun replays the same three answers. Name variants of one school are
grouped ("Dept. of CS" and "Computer Science"). For each school proposed, one row in a new
`checks` table: how many providers and runs named it. Plus a table: precision at each agreement
level, and how often provider B names a wrong school when provider A did. Plus research
question S1 (section 8): from the overlap between providers, estimate how many schools each
university has, and compare with the true count. Compute it two ways: counting every grouped
proposal (the version that works on any university, where invented units inflate the count),
and counting only proposals that match a real school in the ground truth (what a perfect
verifier would give). The ground truth is otherwise used only to score the estimates. Report
each provider's invented and non-academic proposals separately. In week 5, add a third way that
works without ground truth: count only proposals whose page check passes.

The 6 small universities are drawn at random from the bottom third of `us-tier1` by the
number of Wikidata sitelinks (Wikipedia articles about the university), with the seed
recorded. The student builds their school-level ground truth.

Decisions made while building it (2026-10-23): each school a provider names in one sample is a
`candidates` row with status `unaligned`, because this step does no Wikidata matching. An
agreement check passes when 2 or more providers named the school. A second group that matches an
already matched true school is a duplicate and counts as wrong (a repeated name counts once, as in
week 2). Wrong groups are split into duplicate, non-academic, campus, and invented. S1 uses
Chapman for pairs of providers and model M_t for three providers and for the samples of one
provider. The small universities were drawn with seed 2026 from a saved sitelink snapshot; walking that
order, the first 6 with at least one top-level academic unit are kept (3 without units skipped,
2026-11-04).

Status on 2026-11-10: done. The final run `agreement-20261109T204358Z-32c21a` covered all 18
universities (162 calls, 1,863 `candidates` rows, 299 `checks` rows). Three earlier runs on the
12 evaluation universities (2026-11-04) also wrote 685 `checks` and 4,347 `candidates` rows,
with older grouping rules. Use the final run.

**Tests:** a rerun gives identical numbers from the cache; the cache folder has 3 files per
provider and university, not 1.

### Shuo, week 4 (Nov 6 to 12)

**The LLM judge, tested.** Each provider takes a turn as judge of the merged list. Each judge
runs four times: twice with the list in one order and twice in another (each call its own cache
entry, as in week 3). Report: how often a verdict flips between two runs in the same order
(ordinary randomness) and between orders; the order effect is the difference, whether a judge
keeps its own provider's schools more often than others' at the same correctness, and whether
the judge's gain is in precision (removing wrong ones) or recall (keeping right ones). Then the
same on departments: each provider lists the departments of the six ground-truth schools on its
own, through Anya's week 4 step with `--provider` (not the first-answer fallback, which gives
one list), 3 runs each with sample numbers, so every possible generator has its own list to
score and to judge.

Order A is the list sorted A to Z (case ignored); order B is order A reversed. Each judge call's
cache key holds the list in its order and the sample number. Each school verdict is a `checks`
row (kind `judge`) on the candidate of its week 3 agreement check. A returned name is mapped
back to the list exactly, then ignoring case and punctuation, then as a name variant.

**Tests:** each (order, sample) is its own call and a rerun replays all four from the cache;
order, sample, provider, and level (school or department) each change the judge cache key; a
bad answer is retried and never cached; flip rates count same-order and cross-order pairs and
leave out a run with no answer; self-preference compares own and other schools at the same
correctness; precision and recall before and after a judge, and the majority of 4 runs; a
judge that keeps a fake school on the hand-made list is reported; a subunits sample has its own
cache key, and no sample keeps the old key.

### Shuo, week 5 (Nov 13 to 19)

**Does the page exist and name the unit?** Over Anya's `evidence` table: dead links, pages that
say "not found" with status 200, pages off the university's domain, and whether the unit's name
appears on the page (allowing small differences). Your week 3 lists came before Anya turned on
search for Anthropic and Gemini (Anya's week 4), so first rerun each provider on the same
universities, and on the departments of the six ground-truth schools, with search on, then run
Anya's week 4 fetcher over the URLs each provider cited, so every provider has saved pages to
count. Report search-off and search-on separately; the setup choice in week 6 uses search-on.
Also on 300 random school URLs from `us-tier1` (almost all OpenAI, reported separately). Each
result is a row in `checks`.

The 100 claim-and-page pairs that the student labels are drawn at random from all saved
pages, a third per provider, dead and odd pages included, and the draw is recorded so that
it can be repeated. The midpoint report gives, per provider, the share of cited URLs that
exist and support the unit, with confidence intervals, from the week 3 lists, where all
three providers answered the same questions.

nyu.edu answers status 405 to the fetcher on some pages (4 of the 16 pages saved in week 4),
because the site refuses the fetcher's User-Agent (AGENTS.md). Such a page is not dead.

Built 2026-11-24 (`eval/page_checks.py`; AGENTS.md, "Page checks"). Four kinds of `checks`
rows per claim: `page_status`, `soft_404`, `on_domain`, `name_on_page`. Any 401, 403, 405,
406, 429, 451, or 999 answer is unclear, never dead. Shares come with two 95% intervals: one
per claim (Wilson) and one that resamples cited pages, because claims that cite one list
page are not independent. Report the second.

**Tests:** a 404 page is dead and a 403 or 405 page is unclear; a page whose title says "Page
Not Found" fails the soft 404 check, and so does a deep link that lands on the home page; a
page on Wikipedia is off the university's domain, and a redirect onto the domain is on it;
"Finance Department" counts for "Department of Finance", and "Business" alone never counts for
"School of Business"; each URL is fetched once and each claim gets 4 `checks` rows; the 100
pairs are 34, 33, and 33 per provider, the same for the same seed; the 10-URL check sorts a
dead, an other, and a correct page as given.

### Shuo, week 6 (Nov 20 to 26, Thanksgiving)

**LLM verifier.** Given a claim and the saved page, answer supported, not supported, or
unclear, and quote the sentence that decides it. Long pages are split into fixed, overlapping
pieces that fit the model; the claim is supported if any piece supports it, not supported if
every piece was read and none supports it (a wrong page that never mentions the unit is not
supported, as in your week 5 labels), and unclear only when the page could not be read or the
deciding text is ambiguous. If the quote is not in the saved page word for word, the answer
becomes unclear. Run it with one provider's model and, for cost, with one small checker
(MiniCheck). MiniCheck answers only supported or not, with a probability, and gives no quote,
so it is scored as a yes-or-no checker.

Scoring against the student's 100 labels: accuracy and the three-way confusion matrix, per
provider. Give the overall number two ways, and say which is which: provider-balanced (as
sampled), and weighted by each provider's share of all saved pages. Compare MiniCheck with
the labels collapsed to two (supported, against everything else), and collapse the LLM
verifier the same way, so that the two compare on equal terms.

Before the student chooses the extraction setup for departments, rerun the week 4 judge test
on the search-on lists from week 5, because a judge chosen on lists from memory can behave
differently on the lists it will really see. The choice uses search-on numbers only, and
scores each provider as a generator on its own department lists for the six ground-truth
schools. The choice goes to Anya by Nov 26.

**Tests:** one test page longer than the model can read at once, with the supporting
sentence near the end, gives supported; a quote that is not in the saved page word for word
gives unclear; a page that was read in full and never names the unit gives not supported.

Built 2026-11-27 (`eval/verifier.py`, `eval/minicheck.py`, `eval/setup_choice.py`,
`judge --search-on`; AGENTS.md, "Verifier" and "Setup choice numbers"). Pieces are 12,000
characters and overlap by 1,500. A 404 or 410 page is not supported and a page that was
not read (refused, 5xx, no text) is unclear, both without a model call, as in the annotator
rules. Accuracy is given over all pairs and over the pairs whose page the model read, because
the first number includes the pairs that the page status alone decides. The department judge
test of week 4 already used search-on lists, so only the school judge test was rerun.

### Shuo, week 7 (Nov 27 to Dec 3)

**One confidence per unit, and a review sheet.** Combine the checks into one confidence per
node of a hierarchy file, using only checks recorded against the node's current version. The
agreement and judge checks from weeks 3 and 4 were made on candidates, before any node existed,
so they are recomputed for each node (from the candidates it came from) and recorded against
its current version first (start with a simple rule, such as "all providers agree and the page
supports it" = high). A `review` command that writes one row per node: parent, name, type, QID
or new, the Wikidata items Anya's alignment considered, country and where it came from, the
English description and website a new item would get, source URL. Every value the export would
write is on the row, including, for each parent link, its rank, qualifiers, and the page that
supports it. Two passes: in the first, rows are in random order and the checks and confidence
are hidden, and the reviewer records a verdict; only then are the checks shown, sorted doubtful
first, and the reviewer may record a second verdict. Columns to fill: `verdict` (accept,
reject, fix), one correction column per field a reviewer can fix (one `fix_` column for every
value shown on the row, including, per parent link, its target, rank, qualifiers, and source).
A correction to a fact that is exported with its own reference (the source, the country, a
parent link) must come with a URL for it, and `notes`. An accept needs a `url_checked` of yes
for every evidence page on the row (the unit's source, the country's source, each parent link's
source), recorded page by page: the reviewer opened it and it supports its fact. A fix records
yes or no per page, so a dead or wrong page can be marked no, and comes with the corrected URL;
that page is fetched into the new version, which needs its own accept with every page yes. Each
verdict is saved as its own row in the `reviews` table (one per reviewer per unit), never
overwriting another reviewer's, and records the run and the node version it was given (see
AGENTS.md), plus which pass it was and a hash of the whole row as shown, so a verdict always
says exactly what the reviewer saw.

### Shuo, week 8 (Dec 4 to 10, together with week 9)

**A Prolific task, ready to launch.** One parent link per item: the unit's name, one of its
parents, and the saved page as a picture (not copyable text). Answer accept, reject, or fix.
The worker judges only the claim and the page ("this page shows X is a unit of Y"); whether the
QID or "new" is right stays with experts, because it needs Wikidata searching that a short paid
task cannot ask for. One qualification question. Gold items made by corrupting units you
checked (wrong parent, a fake unit, the wrong page). Two versions: one shows the verifier's
answer, one does not. Each worker is assigned to one version at random and only ever sees that
one; a worker who took either version is excluded from the other (Prolific's exclusion list),
so no blind answer comes from someone who has seen the verifier's answers. The instructions ask
workers directly not to use AI tools. A script that computes agreement with your verdicts.

**Rules against low-effort answers (Panos, 2026-12-11).** In the 100-row pilot sheet (Anya,
`gs://academiabot/annotation_pilot/v3/r2/`), the easy answers are "yes" (parent), "yes"
(Wikidata item), and "not found" (search). They are also the pipeline's answers. A worker who
gives them on every row agrees with the pipeline on every row. The pilot then reports no errors,
and no difference between confident and uncertain units. Revision r2 has no gold items, so
nobody would see it. Every paid task (Time Etc or Prolific) follows these rules:

1. **Gold items.** About 15% of the rows are gold items whose right answer takes work: "no" for
   a wrong parent or a wrong Wikidata item, "found" for an item that exists. Score them apart.
   They never count toward pipeline accuracy.
2. **The easy answer is not the pipeline's answer.** Ask "What is this unit part of, according to
   the page?" and offer the proposed parent, two sibling schools, and "the page does not say", in
   random order. Do the same for the Wikidata item: the pipeline's item, its other candidates,
   and "none of these". Random clicks then match the pipeline about a quarter of the time.
3. **A test first.** Each worker answers the qualification test (below) before the main sheet.
   Only a worker who passes gets more rows (on Prolific, through an allowlist). Shuffle the row
   order for each worker, so that late, tired rows are not always the same items.
4. **A web form on Prolific.** It records the time on each row and whether the worker opened the
   page link. It shows the page text as a picture, so that nobody can paste it into an AI tool
   (this cut AI use from 27.6% to 15.9% in Veselovsky et al. 2025). Flag rows under about 45
   seconds, quotes that are not on the saved page, and "page did not load" on a page that our
   fetcher saved.
5. **Screening and pay.** On Prolific: an approval rate of 99% or more, a minimum number of
   earlier approvals, and fluent English. Pay a fair hourly rate, plus a bonus for accuracy on
   the gold items, announced in the instructions. Prolific limits rejections for wrong answers:
   read its current rules before you reject a worker, and use the gold items to drop data and
   set bonuses.
6. **Overlap.** At least 2 workers on part of the items, and a trusted reference on about 20 of
   them: Maria (Time Etc), or Shuo or Anya without the pipeline's answers. Each worker then gets
   an accuracy score.

**Qualification test (built 2026-12-11).** `python -m wikidata_discover.eval.qualification
build --seed N` writes a 12-row sheet with the columns, dropdowns, and rules of the pilot v3
sheet. The rows are real units of the 12 week 8 hierarchy files, never one of the 100 pilot
rows, at most 2 from one university, each with a saved page that names the unit. Ten answers
are known because the test changes a real row on purpose:

- 4 rows show another school of the same university as the parent. The saved page names the
  real parent and never the school shown, in any form ("Gallatin", "Schwarzman", "Public
  Affairs"). Question 1 must be "no".
- 2 rows show the item of a unit with the same name at another of the 12 universities, and 1
  row shows the university's own item. Question 2 must be "no".
- 3 rows hide an item that exists. Question 3 must be "found", with a link to that item or to a
  duplicate item that the hierarchy file lists.
- 2 rows are unchanged, so that not every row is a trap.

The other answers on each row are the pipeline's answers, marked "to confirm" in
`internal/answer_key.csv`. Before the sheet goes out, a person checks the key: each "to
confirm" becomes "confirmed", or gets the right answer. A worker passes with 8 or more of the
10 constructed answers right. Confirmed answers are reported next to them. `score KEY_DIR
SHEET...` also flags the easy answer on every row, blank answers, yes or no without a quote,
quotes that are not on the saved page, "found" without a link, and rows under 1 minute.

**Tests:** a sheet with yes, yes, and not found on every row fails with 0 constructed answers
right, and is flagged; a sheet with the right answers passes with no flags; "found" counts only
with a link to the unit's item or a listed duplicate; a quote that is not on the saved page is
flagged; the school shown on a swapped row is never named on the page, also in a menu; the 100
pilot rows are never used; the same seed gives the same sheet and key.

### Shuo, week 9 (Dec 4 to 10, together with week 8)

**Prolific pilot, and the quality estimate.** Draw a random sample of about 150 parent links
from Anya's 12-university run: one item per unit and parent, so the two links of a joint unit
are two items, each judged on its own. Launch with 3 workers per item that has a saved page in
the version that hides the verifier's answer, plus a second set of workers on the same items in
the version that shows it. Workers see only items with a saved page, so every worker analysis
uses that subset and says how many items it has: worker accuracy against your blind "supported"
labels; Dawid-Skene against simple majority; the effect of showing the verifier's answer.
Research question S2 (section 8): precision of all 12 hierarchies (the share of parent links
that are true) estimated from the human sample alone, and from the human sample plus verifier
labels on every link. Precision uses your "true" label, not page support: a real unit with a
dead or poor page is still true, and page support is reported as its own rate. The accuracy of
QIDs and "new" is a property of units, not links, so it is computed over the distinct units in
the sample, each weighted by the inverse of its chance of being drawn (a joint unit with two
links had about twice the chance), and the report says how many distinct units that is. Only
verdicts from the version that hides the verifier's answer go into these estimates; the other
version is used only to measure anchoring. Sampled items with no saved page (no URL, dead, or
refused) stay in the sample: workers do not see them, the verifier counts them as not
supported, your labels decide whether they are true, and the report gives their share.

The student's blind labels have three parts: true (a real unit of that parent, by any
source; "cannot tell" when nothing decides it), supported (the saved page shows it; no when
there is no page), and alignment (the QID, or "new", is right). Report the "cannot tell"
items separately, and compute precision both ways: with them counted as true, and as not
true. Workers are scored against "supported" only, because the page is all they see. Only
verdicts given without the verifier's answer enter the S2 estimate, because otherwise the
verifier's errors come back as human agreement.

### Shuo, week 10 (Dec 11 to 17, together with week 11)

**Pre-upload check.** A command that reads an export file and its manifest, and checks them
against the hierarchy file, the `reviews` table, `review_protocol.json` (refusing to run if
that file is missing or invalid), and the complete review of the chosen university on its
current versions (every unit reviewed after the last alignment refresh): if the share of units
accepted without correction is below the protocol's minimum, or any current unit lacks a
verdict, it refuses. This is exact, not an estimate, so it stays valid after the refresh. The
week 9 pooled estimate is recorded with the batch for context but does not gate it, because it
was measured on earlier versions. It first regenerates the export from the hierarchy file, the
reviews, and the protocol, and refuses the file if it differs in any statement, value, rank,
qualifier, or reference. It also refuses it if any statement lacks a reference, has no manifest
line, or has no accepting verdict on the node's current version, or if an in-scope node is
missing from both the file and the manifest's list of nodes left out.

**Tests:** the check refuses when one verdict is removed, and accepts again when it is
restored; it refuses when an accepting verdict has `url_checked` no for one page; when the
protocol's minimum is above the university's accepted share; when one statement's manifest
line is deleted; when one P17 value in the export file is edited by hand; when a node is
deleted from both the file and the manifest; and when `review_protocol.json` is missing or
invalid.

### Shuo, week 11 (Dec 11 to 17, together with week 10)

Cleanup. All tests pass. Boxes ticked in `TASKS.md`.
