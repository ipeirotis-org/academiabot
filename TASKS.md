# TASKS.md

**Goal for this term.** Put the departments of Stern, Courant and Steinhardt on Wikidata by
Dec 17, under the right school, each with a source page that a person checked. NYU's
schools are already on Wikidata, so the departments are where an upload adds something.
These three schools are also the ones with Shuo's answer key. This is the first real test
of the whole pipeline: build, check, review, export, upload.

**The bigger goal.** Build the structure of every U.S. university (university, then
school, then department) as a hierarchy we keep offline, aligned with Wikidata, with
evidence for every unit. Measure how good it is, with other LLMs, with the evidence, and
with people. Only what passes goes to Wikidata, by hand.

This file is the plan for Anya and Shuo. You direct a coding agent, and the agent writes
most of the code. Read your own week each week. The glossary is at the end.

Last updated: 2026-11-29. The week-by-week plan up to Nov 26 is in the git history of this
file.

---

## How a week works

- **Start:** read your week, then ask the agent to plan it. Correct the plan before work
  starts.
- **During:** one thing at a time, one pull request per week, against `master`. Check the
  result yourself before you ask Panos to merge. Push at the end of every session.
- **Ask Panos first** about anything that spends real money or writes to Wikidata.
- **End:** tick your boxes here and send Panos a short update: done, stuck, next.

---

## Where we are

- **Anya:** NYU's whole hierarchy is built (624 units, stable ids, matched to Wikidata),
  and the rate of wrongly calling a unit "new" is measured on 150 units.
- **Shuo:** agreement, judge, page checks and the verifier are done (97 of 100 agree with
  your labels). NYU's units have confidence scores and a review sheet, on branch
  `claude/shuo-week7`.

---

## Anya

### Nov 30 to Dec 6

- [ ] Settle the department cases for the three schools in `docs/MODELING_RULES.md` with
  Panos: departments Wikidata hangs directly under NYU, two departments with one name
  (Stern's Economics and Arts and Science's), and units with two parents.
- [ ] Have the agent write the exporter: one QuickStatements file for the three schools'
  departments, parent link P749, a source URL and date on every statement, and only
  departments that passed review. Done when the QuickStatements preview shows a source on
  every statement. Preview only.

### Dec 7 to 13

- [ ] Rerun the three schools against today's Wikidata, so nothing an editor added since
  Nov 18 turns into a duplicate.
- [ ] Export the reviewed departments and read every line with Shuo.

### Dec 14 to 17

- [ ] Once Shuo's pre-upload check passes, upload under your own Wikidata account, with Shuo and Panos. Record the batch id
  here, and confirm with a SPARQL query.
- [ ] Ask the agent to write a one-page status summary in `docs/`: what works, the numbers,
  what comes next.

---

## Shuo

### Nov 30 to Dec 6

- [ ] Open a pull request for `claude/shuo-week7` and ask Panos to merge it.
- [ ] Review the departments of the three schools on the sheet (accept, reject or fix, and
  open each URL), and time yourself. Panos reviews the same rows on his own.
- [ ] Send Maria Yatco the 20-item source-check pilot agreed on Nov 27. Take the items from
  your week 5 labels, so you already know the answers.

### Dec 7 to 13

- [ ] Compare your verdicts with Panos's and settle every disagreement. Only departments
  you both accept go to the export.
- [ ] Write `docs/REVIEW_PROTOCOL.md`: half a page on who reviews and what counts as
  accepted.
- [ ] Have the agent write the pre-upload check: it rebuilds the export and refuses the
  file if anything differs or any statement lacks an accept on its current version. Done
  when it refuses a file you edited by hand.

### Dec 14 to 17

- [ ] Run the pre-upload check on Anya's file. Upload only if it passes.
- [ ] Score Maria's 20 items against your labels.
- [ ] Upload with Anya and Panos. Watch the uploaded items for a week, and if an editor
  changes one, find out why.
- [ ] Ask the agent to write a one-page status summary in `docs/`.

---

## January

- The rest of NYU, then the 12 ground-truth universities.
- More reviewers: Maria's larger batch, or a Prolific task.
- Page-first extraction, and the final reports with the research-question notes.

---

## The two tracks

```mermaid
flowchart LR
    subgraph A[Anya: build the hierarchy]
        A1[What Wikidata<br/>already has] --> A2[LLMs propose<br/>sub-units + URL]
        A2 --> A3[Save the cited<br/>pages = evidence]
        A3 --> A4[Align with Wikidata:<br/>QID or truly new]
        A4 --> H[(hierarchy file<br/>one node per unit)]
    end
    subgraph B[Shuo: check the hierarchy]
        H --> B1[Other LLMs extract<br/>independently: agreement]
        H --> B2[LLM judge]
        H --> B3[Does the saved page<br/>support the unit?]
        B1 & B2 & B3 --> C[One confidence<br/>per unit]
        C --> B4[People review:<br/>experts, Prolific]
        B4 --> Q[(quality report:<br/>precision, recall,<br/>duplicates)]
    end
    Q --> UP[Upload what passed<br/>by hand]
    style A fill:#dff5f2,stroke:#333,color:#000
    style B fill:#fde2f3,stroke:#333,color:#000
    style UP fill:#d4edda,stroke:#333,color:#000
```

**Anya's output: the hierarchy file.** One file per university, with one node per unit.
Each node has:

- our own stable id (the same unit gets the same id on every run);
- a name, other names, and a type (school, department, program, center, campus, office,
  other);
- its parents (a list, because a joint department has two), and for each parent, whether
  Wikidata already has that link;
- its Wikidata QID, or none, and an alignment status: linked, orphan, new, pending, or
  uncertain (see the glossary);
- the Wikidata items it was compared with, and why one was chosen or none;
- the evidence: the source URL, and a saved copy of the page with the date it was fetched;
- the run and the LLM calls that proposed it.

AGENTS.md ("Hierarchy file") has the exact field list.

**Shuo's output: checks, reviews, and a quality report.**

- Every automated check of a unit is one row in the `checks` table. Examples: which
  providers named it, what the judge said, whether the page supports it.
- Every human verdict is one row in the `reviews` table.
- Nobody overwrites a row in either table.
- A quality report per run comes from the two tables. It gives precision by level with a
  confidence interval, an estimate of recall, the share of cited pages that support their
  unit, and the duplicate rate.

Each student also owns two research questions (below).

---

## Research questions

Each student owns two small questions. Each one uses data that the pipeline produces
anyway. The literature has not settled any of them for our kind of data.
`docs/LITERATURE.md` has the references and the full reasoning, and `SPECS.md` has the
exact method. In January, write each one up as a two-page note: question, data,
method, result, and what we changed because of it.

### Anya

**A1. How often is a "new" unit already on Wikidata, and what finds it?** (weeks 3 and 6)

- Why it matters: our spot checks found existing items among "missing" schools. In
  knowledge bases built by LLMs, only about a quarter of the entities have an exact-label
  match on Wikidata (Hu et al., GPTKB). Entity linkers mostly ignore types and parents
  (Möller et al.).
- What to measure, on 150 hand-labeled units: the false-new rate (we would create a
  duplicate) and the false-link rate (we would attach the wrong item). Measure both for
  each search method of week 6, and for a choice from a list against a yes or no per
  candidate (Wang et al., COLING 2025).
- This number decides whether Wikidata editors will trust our uploads.

**A2. Ask and cite, or read the page?** (January)

- Today the LLM lists units and cites a URL for each. Generative search engines cite pages
  that fully support the claim only about three quarters of the time (Liu, Zhang, Liang
  2023).
- The alternative: find the school's own "departments" page first, and extract units from
  its saved text. Then the evidence exists before the claim (Singhania et al., "Recall Them
  All").
- What to measure, on the 6 ground-truth schools, for both methods: precision, recall, the
  share of units whose page supports them (Shuo's verifier), and cost.

### Shuo

**S1. Can we estimate recall without ground truth?** (weeks 3 to 5)

- Why it matters: we will never have a hand-built list for the 1,519 universities.
- The idea: if two providers find units independently, the overlap of their lists
  estimates how many units exist. This is capture and recapture, as ecologists use to count
  fish (for lists: Trushkowsky et al. 2013).
- The risk: when two LLMs are both wrong, they agree about 60% of the time (Kim et al.,
  ICML 2025). So they tend to miss the same obscure units, and the estimate will be too low.
- What to measure, on the 12 famous and the 6 small universities: the estimate against the
  true count, for two providers, for three, and for repeated runs of one. Also how much the
  correlation biases it.

**S2. How few human labels can certify the hierarchy?** (January)

- Why it matters: a check of every unit by hand does not scale.
- The method: prediction-powered inference (Angelopoulos et al., Science 2023). It gives a
  valid confidence interval for precision from a small human sample plus cheap verifier
  labels on everything. The better the verifier, the tighter the interval.
- What to measure, for 50 to 150 human labels: the interval width with and without the
  verifier labels, and how many labels give plus or minus 3 points.
- A second question in the same pilot: do reviewers who see the verifier's answer copy it?
  Studies of LLM-assisted annotation find that they mostly do (Schroeder et al. 2025).
  That would make our precision look better than it is.

**If a question finishes early,** these are good next ones:

- Does web search help most for small universities? (Mallen et al. 2023 predicts yes.)
- Edge F1 against ancestor F1 at the department level: are the errors wrong parents or
  missing units?
- A calibrated threshold that lets high-confidence units skip human review (conformal
  factuality, Mohri and Hashimoto 2024).

---

## Parked (not now)

Good ideas that are not the bottleneck. Do not start them unless Panos asks.

- Direct Wikidata API writes with a bot account (needs Wikidata bot approval).
- Salary data for public-university faculty.
- Packaging as an installable command, continuous integration, type checking.
- Reconciling the IPEDS institution list against Wikidata.
- Merging duplicate items that are already on Wikidata. We flag them; editors merge.

---

## Reference: SPARQL queries

The queries are in `docs/SPARQL_QUERIES.md`. Paste them into https://query.wikidata.org.

---

## Glossary

- **Wikidata.** A free database of facts that Wikipedia and many others read from. Anyone
  can edit it. We add to it.
- **LLM (large language model).** An AI model that answers text questions, such as GPT,
  Claude, or Gemini.
- **SPARQL.** The query language for Wikidata. `docs/SPARQL_QUERIES.md` has examples to
  paste into https://query.wikidata.org.
- **BigQuery, Cloud Storage, bucket.** Google Cloud services. BigQuery holds our tables.
  Cloud Storage holds files in a "bucket" (ours is `academiabot`).
- **QID.** Wikidata's id for a thing. NYU is Q49210. Stern is Q770467.
- **Property.** Wikidata's name for a kind of fact. P749 means "parent organization".
  P31 means "is a". The ones we use are listed in `AGENTS.md`.
- **Statement.** One fact: item, property, value. "Stern, parent organization, NYU."
- **Reference.** The source attached to a statement: a URL and the date we looked at it.
- **QuickStatements.** A Wikidata tool that takes a text file of statements and adds them
  in bulk. Our exporter writes those files. A person uploads them.
- **Hierarchy file.** Our offline copy of one university's structure: one node per unit,
  with its parent, its QID if it has one, and its evidence.
- **Node, node id.** One unit in the hierarchy file. The node id is our own id for it. It
  stays the same when the unit is renamed, moved, or gets a QID.
- **Node version.** A fingerprint of everything a reviewer sees for a node. If any fact
  changes, the version changes, and the node needs a new review.
- **Manifest.** A list written next to each QuickStatements file. It says which review
  allowed each statement, and why each left-out unit was left out.
- **Alignment.** Deciding, for each unit we found, which Wikidata item it is, or that it
  has none. Done right, we never create a second item for something that exists.
- **Linked, orphan, new, pending, uncertain.** A unit's alignment status. Linked: on Wikidata and
  attached to its parent with P749. Orphan: on Wikidata but without that P749 (even if
  another property connects them). New: not on Wikidata. Pending: on Wikidata, but its
  parent is new and has no QID yet, so it waits until the parent is uploaded.
  Uncertain: we could not tell, so it is never exported.
- **Duplicate.** Two Wikidata items for the same unit. The worst thing we could create.
- **False-new rate.** Of the units we call new, the share that already exist on Wikidata.
- **False-link rate.** Of the units we give a QID, the share given the wrong one.
- **Evidence.** The page that says a unit exists, saved with the date we fetched it.
- **Check.** One automated test of one unit (do providers agree, does the page support
  it). Each is a row in the `checks` table.
- **Verdict.** One person's decision on one unit: accept, reject, or fix.
- **Blind pass.** A review in which the reviewer does not see the machine checks. Only
  blind verdicts count when we measure precision.
- **Agreement.** How many independent providers or runs named the same unit.
- **Judge.** An LLM that reviews a merged list from other LLMs and removes what is not real.
- **Verifier.** An LLM that reads a saved page and says whether it supports a claim.
- **Precision.** Of the units proposed, the share that are real.
- **Recall.** Of the real units, the share that were found.
- **Edge F1, ancestor F1.** Two scores for a hierarchy. Edge F1 gives credit only for the
  exact parent. Ancestor F1 also gives credit for a correct higher level (the right
  university, but the wrong school).
- **Confidence interval.** The range a number probably lies in, given how few units we
  checked. "Precision 0.93, between 0.89 and 0.96" can be acted on; "0.93" alone cannot.
- **Capture and recapture.** Estimating how many things exist from how much two
  independent lists overlap. Little overlap means many things neither list found.
- **Ground truth.** The correct answer, built by hand, that we score against.
- **Seed.** The start number for a random draw. If you record it, someone else can repeat
  the same draw.
- **Stratum.** One group in a sample that is drawn group by group. Week 6 has two strata:
  units called missing, and units called linked or orphan.
- **Cache.** Stored LLM answers. A second run reads the stored answer and does not pay
  for a new call.
- **Gold item.** A review item whose right answer we know, mixed in to check reviewers.
- **Run log.** Our record of everything a run did: every LLM call, every page fetched,
  every unit proposed. Lives in BigQuery and Cloud Storage.
- **Provider.** An LLM company: OpenAI, Anthropic, Google (Gemini).
- **Prolific.** A website where we pay people to do short review tasks.
