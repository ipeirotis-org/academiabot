# AGENTS.md

Instructions for AI coding agents working in this repo. `CLAUDE.md` imports this file.

## Project

**AcademiaBot** populates Wikidata with the full organizational hierarchy of universities worldwide (university > college/school > department > program) and connects faculty/researcher entities to their departments. We use LLMs for entity discovery, disambiguation, and matching, and the Wikidata API + SPARQL for reads/writes.

## Repository layout

```
academiabot/
├── wikidata_discover/           # Main package
│   ├── cli.py                   # argparse CLI: "harvest" and "discover" commands
│   ├── config.py                # Env vars, constants (OPENAI_API_KEY, LLM_MODEL, SPARQL_ENDPOINT)
│   ├── discovery.py             # Core Discovery class: orchestrates LLM + SPARQL + matching
│   ├── harvester.py             # SPARQL harvest of all U.S. universities to JSON
│   ├── hierarchy.py             # BFS crawler over P527/P355/P199/P361/P749
│   ├── llm_helpers.py           # LLMHelper: per-provider extract_divisions_*, ensemble, judge_union, choose_match
│   ├── sparql_helpers.py        # Thin wrapper around SPARQLWrapper
│   ├── wikidata_api.py          # wbsearchentities wrapper
│   ├── to_qs_wikidata.py        # Export missing entities as QuickStatements
│   ├── batch.py                 # Resumable batch over many QIDs; uploads every artifact to the bucket
│   ├── run_log.py               # Run log: BigQuery rows, texts in the bucket, local JSON fallback
│   ├── snapshot.py              # snapshot <QID>: a university's whole subtree as Wikidata has it today
│   ├── legacy_import.py         # One-time import of run us-tier1 into llm_calls and candidates (legacy)
│   ├── hierarchy_file.py        # discover --depth 2 (week 5): the hierarchy file and the nodes rows
│   ├── node_register.py         # Stable node ids: the register in gs://academiabot/hierarchy/<QID>/ids.json
│   ├── alignment.py             # Week 6: six read-only searches and the decision (choose, yes-no)
│   ├── a1_eval.py               # Research question A1: run (searches, decisions) and score (rates)
│   ├── modeling_rules.py        # Week 7: docs/MODELING_RULES.md as pure functions; open rules give "held: rule open"
│   ├── structure_check.py       # Extra beyond week 7: read-only flags a to g over NYU, us-tier1 snapshots, A1
│   ├── duplicate_mapping.py     # Extra beyond week 7: suggested merges and original -> canonical QID -> node_id
│   ├── extract_setup.py         # Week 8: discover --extract (one provider x samples, merged; or generators + judge)
│   ├── replay.py                # Week 8: record every input of a depth 2 run; --replay RUN_ID [--strict]
│   ├── data/                    # study_away_sites.json, extra_intermediates.pem (pinned CA certificate)
│   ├── cloud/collect_function.py # Cloud Function (gen 2) entry point: one time slice of a run, on a schedule
│   ├── requirements.txt
│   ├── eval/                    # Ground truth for 12 universities + run_eval.py harness;
│   │                            #   dept_scorer.py scores a department list against a department CSV
│   │                            #   verifier.py and minicheck.py: does the saved page support the claim (week 6)
│   │                            #   confidence.py: checks and one confidence per node of a hierarchy file (week 7)
│   ├── review.py                # Review sheets (blind and shown passes), review load, the reviews table (week 7)
│   ├── results/                 # Output CSVs, universities_us.json, LLM cache
│   └── scripts/
│       ├── wikidata_division_discover.py   # Entrypoint
│       └── batch_collect.py                # CLI wrapper around batch.py
├── deploy/                      # deploy_collect_function.sh: Cloud Function + paused half-hourly Scheduler job
├── SPECS.md                     # Full build spec for each week of TASKS.md (students read the short version)
├── docs/                        # BACKGROUND.md (origins, decisions), LITERATURE.md (research behind the plan),
│                                #   RUN_LOG_SCHEMA.md (the 4 run-log tables, for readers),
│                                #   SPARQL_QUERIES.md (the queries the snapshot runs, for pasting);
│                                #   later MODELING_RULES.md, REVIEW_GUIDE.md, REVIEW_PROTOCOL.md
├── tests/                       # pytest unit tests; tests/fixtures/ holds made-up CSVs
└── misc_scripts/                # Legacy hierarchy scripts (deprecated, not imported)
```

```mermaid
flowchart LR
    CLI[cli.py<br/>harvest, discover] --> DISC[discovery.py]
    BATCH[batch.py] --> DISC
    CF[cloud/collect_function.py] --> BATCH
    BC[scripts/batch_collect.py] --> BATCH
    DISC --> LLM[llm_helpers.py<br/>OpenAI, Anthropic, Gemini]
    DISC --> SP[sparql_helpers.py]
    DISC --> WA[wikidata_api.py<br/>search]
    DISC --> HI[hierarchy.py<br/>descendants]
    DISC --> QS[to_qs_wikidata.py<br/>QuickStatements]
    HI --> SP
    LLM & SP & WA --> CFG[config.py<br/>keys, models, user agent]
    LLM --> CACHE[(results/cache)]
    DISC & QS --> OUT[(results/<br/>CSV, .qs, reports)]
    BATCH --> GCS[(gs://academiabot/runs)]
```

## How to run

```bash
pip install -r wikidata_discover/requirements.txt -r wikidata_discover/cloud/requirements.txt pytest
# Keys: discover and the eval harness read them from Secret Manager when the environment and .env have none.
# Without GCP credentials, copy env.example to .env and set at least one provider key (OPENAI_API_KEY preferred)
python -m wikidata_discover.scripts.wikidata_division_discover harvest
python -m wikidata_discover.scripts.wikidata_division_discover discover Q49210  # NYU
python -m wikidata_discover.eval.run_eval      # precision/recall against ground truth
python -m wikidata_discover.eval.dept_scorer --truth gt.csv --proposed list.csv  # department scores
python -m pytest tests -q
```

## Tech stack

- Python 3.11+
- Three LLM providers with structured JSON output: OpenAI Responses API (with `web_search_preview`),
  Anthropic Messages API and Google Gemini (`google-genai`), both currently without web search or grounding
- SPARQLWrapper for Wikidata SPARQL endpoint
- rapidfuzz for fuzzy name matching
- pandas for CSV I/O
- rich for console output

## Key Wikidata properties

| Property | Meaning | Usage |
|----------|---------|-------|
| P31 | instance of | Classify entities (Q3918=university, Q1183543=academic dept) |
| P279 | subclass of | Type hierarchy |
| P749 | parent organization | **Primary relationship**: school -> university, dept -> school |
| P361 | part of | Alternative/supplementary upward link |
| P527 | has part | Downward: university -> schools |
| P355 | has subsidiary | Downward: org -> sub-org |
| P199 | business division | Downward: org -> division |
| P856 | official website | QA and verification |
| P1771 | IPEDS ID | U.S. institution identifier |
| P108 | employer | Researcher -> institution |
| P39 | position held | Faculty role |
| P101 | field of work | Department/researcher discipline |
| P3418 | academic discipline | More specific than P101 |
| P1960 | Google Scholar author ID | Researcher profile link |
| P496 | ORCID iD | Researcher identifier |
| P6782 | ROR ID | Research Organization Registry identifier for institutions |
| P571 | inception | When a unit was founded (optional) |

## Data model (target hierarchy)

```
University (Q3918)
  └─ P749 ─ College/School (Q31855 or Q3918)
       └─ P749 ─ Department (Q1183543 / Q2467461)
            └─ P749 ─ Program / Lab / Center (Q1664727 / Q4830453)
                 └─ P108 ─ Faculty/Researcher
```

Use **P749 (parent organization)** as the primary relationship. Add P361 as supplementary only. For dual-parent units (joint departments), add a second P749 with rank=normal and qualifiers.

Minimum statement set for any new item: label, English description, P31, P749, P17, and P856 if known. Universities also get P1771. One QuickStatements file per hierarchy level. Reasoning for these choices is in `docs/BACKGROUND.md`.

## Current pipeline

1. `harvest`: SPARQL fetches all U.S. universities (P31/P279 -> Q3918, P17 -> Q30)
2. `discover <QID>`: For a given university:
   a. Fetch university label + website from Wikidata
   b. `extract_divisions_best_available()` tries OpenAI, then Anthropic, then Gemini, and returns the
      first non-empty result. Only OpenAI has web search. The ensemble + judge is NOT used here yet.
   c. (eval only) `extract_divisions_ensemble()` runs two generators and `judge_union()`; see known issue 9
   d. For each candidate: fuzzy-match against existing Wikidata children (rapidfuzz)
   e. Unmatched candidates go to LLM `choose_match` for disambiguation
   f. Results classified as: exists_linked, exists_orphan, missing, or unresolved (Wikidata could not be
      checked for that candidate, or no LLM could judge the match; it is listed in the JSON report as
      `unresolved_candidates` and never written to the CSV or QuickStatements file)
   g. Results exported to CSV + QuickStatements: missing entities as CREATE blocks, orphans as a single
      statement linking the existing QID to the university

## Department scorer (Shuo, week 2)

`wikidata_discover/eval/dept_scorer.py` loads a department ground-truth CSV (parent, name, type,
source_url, qid; qid "none" means searched and not found, blank means not checked) and scores a
proposed list (name, optional parent and qid) from the same university. Matching is one to one:
first within the same parent, then a leftover row may match a same-name department under another
school. Shuo chose this on 2026-10-16: it counts as found for name recall, wrong for edge F1, and
1 of 2 ancestors right for ancestor F1. "Department of", "Dept. of", "Division of" and "Program in"
are removed before the fuzzy match; `discover` is unchanged. A parent may be a short form ("Stern"
for "Stern School of Business", either way) when it fits exactly one school. A proposed row
whose parent is not a school in the answer key is left out of every score
(`parent_not_in_answer_key`), even when its name matches a key department: the key covers
only some schools, and other schools have departments with the same names (Economics).
QIDs only break a tie between equally good matches. An empty list scores 0 recall and F1. Shuo's ground truth for
Stern, Courant and Steinhardt is `wikidata_discover/eval/dept_ground_truth.csv` (24 rows, 2026-10-16);
`tests/fixtures/dept_truth_sample.csv` is a copy of those 24 rows, and a test fails if they differ.
Week 4 (2026-11-17) added 15 rows checked by Shuo for 3 schools outside NYU: UT Austin's Cockrell
School of Engineering (7), Howard's College of Engineering and Architecture (5), and Winthrop's
College of Business and Technology (3; its Wikidata item Q101028456 has the old name "College of
Business Administration"). Their school QIDs are in `eval/dept_schools.csv`.
Tests: `tests/test_dept_scorer.py`.

## Agreement runs (Shuo, week 3)

`python -m wikidata_discover.eval.agreement` asks every provider with a key to list the schools
of every university in `eval/ground_truth.py` (the 12 in `GROUND_TRUTH`, plus the 6 in
`SMALL_GROUND_TRUTH`, 30 schools that Shuo checked on 2026-11-09, with one source URL per
school in `eval/small_ground_truth_sources.csv`), 3 samples each (`--samples`). Report: `results/agreement/<run_id>/` (not in git).

- Samples: the three extractors take `sample=` (1 or more). The sample goes into the cache key
  (`|sample=N` after the website, `_extract_extra()` in `llm_helpers.py`) and into the call's
  `request_config`. Without a sample the key is unchanged, so old cache files still match.
- Sampled Gemini calls run with thinking off (`thinking_budget=0`, also in the cache key).
  With thinking on, Gemini spent its 2048 output tokens thinking and most answers were cut off
  (finish reason MAX_TOKENS): only 9 of 36 answered in the first run on 2026-11-04. Gemini
  calls without a sample (discover, the eval harness) still have thinking on and the same
  problem; that fix is outside week 3.
- Each school a provider names in one sample is a `candidates` row with status `unaligned`
  (no Wikidata matching in this step) and its extract call in `llm_call_ids`.
- Name comparison ignores the university's own name inside a school name ("Stanford Law
  School" matches "School of Law"; `strip_university()`), and notes in brackets.
- Name variants are grouped with `is_fuzzy_match`: a name joins the first group with a member it
  matches, visited in a fixed order (provider, sample, position), so the same answers give the
  same groups. Each group gets one `checks` row: kind `agreement`, result `pass` when 2 or more
  providers named it (else `fail`), score = runs that named it / runs that answered, the first
  member's `candidate_id`, and every member's id in `detail`. Its `llm_call_ids` hold the call of every
  answered run, also the runs that did not name the school, because the score counts them (since
  2026-11-17, review of pull request 25; the 299 rows of the final week 3 run list only the naming calls).
- Scoring: groups match true schools one to one (maximum matching). A second group that matches
  an already matched school is a `duplicate` and counts as wrong, as a repeated name does in
  week 2. Other wrong groups are `non_academic` (library, office, hospital, admissions, ... in
  the name or the LLM's unit_type), `campus`, or `invented` (everything else; "not in the ground
  truth", which a person must confirm). Each row of `precision_by_agreement.csv` matches its own subset of
  groups to the true schools again (`matched_count`), so a duplicate kept without its first group
  counts as correct (2026-11-17, review of pull request 25: the 1-provider precision rose from 0.12 to 0.14).
- S1: Chapman for each pair of providers, M_t (independent lists: solve
  prod(1 - n_j/N) = 1 - r/N) for all providers together and for the samples of one provider.
  Each counted two ways: `all` (every group) and `matched` (only groups that match a true
  school). No overlap at all gives no M_t estimate (blank).
- `--no-run-log` writes the report only, with no run log rows. Use it to rescore cached
  answers, so BigQuery does not get a second copy of the same candidates and checks. It makes
  no LLM calls: a sample with no cache file is not asked, and its row in `cache_files.csv` has
  `missing_from_cache` true (review of pull request 24). A cache file that does not hold a valid answer
  (cut off, not JSON) also counts as missing, and a valid empty answer (`[]`) counts as answered
  (review of pull request 25). It loads no keys and keeps every
  requested provider, because the cache is read before any key is needed. A run with the run log uploads the
  dirty-worktree patch with `attach_source_patch()`, as `discover` does.
- `--compare DIR_A DIR_B` checks that two runs gave identical report files (`ids.csv` and
  `cache_files.csv` hold new ids or paths each run and are left out).
- `--draw-small --seed 2026` prints the draw order of the small universities: sort us-tier1 by
  (sitelinks, QID number), take the bottom third (506), `random.Random(seed).sample(bottom, 20)`.
  Sitelinks come from the saved snapshot `eval/us_tier1_sitelinks.csv` (2026-10-23), because live
  counts drift. Shuo's rule (2026-11-04): walk the order and keep the first 6 universities with
  at least one top-level academic unit. A person decided which have none (`SKIPPED_NO_UNITS`:
  #1, #6, #8), so the 6 kept QIDs are fixed in `SMALL_UNIVERSITIES` (#2 to #5, #7, #9). The
  sample therefore shows small universities that have schools, not all small universities.
- Final run with the run log: `agreement-20261109T204358Z-32c21a` (18 universities, 162 calls,
  1,863 candidates, 299 checks). A change to a ground truth changes only the scoring: rescore
  with `--no-run-log`, which replays the cache and makes no new calls.
- `single_provider_review.csv` is a random sample (seed 2026) of 20 one-provider schools, with
  blank `real` and `notes` columns for Shuo's verdicts. Shuo's verdicts (2026-11-10) are in
  `eval/single_provider_review_verdicts.csv` (4 real, 16 not) and, for the 18 eval schools that
  2 or more providers named outside the ground truth, `eval/not_in_ground_truth_verdicts.csv`.
  From them, `GROUND_TRUTH` grew from 171 to 180 schools: 9 added, and 2 renamed to the
  current name (Berkeley's College of Computing, Data Science, and Society; Howard's Chadwick
  A. Boseman College of Fine Arts). Affiliates (Barnard, Teachers College), seminaries, and
  labs (SLAC, Hoover, JPL) stay out, and so does UChicago's The College (Shuo's call).
- The `checks` table must exist in BigQuery (`python -m wikidata_discover.run_log setup` creates
  missing tables only). Without it, the first flush fails and the rest of the run log goes to
  the local fallback.

Tests: `tests/test_agreement.py`.

## Judge runs (Shuo, week 4)

`python -m wikidata_discover.eval.judge` tests the LLM judge on the week 3 merged school lists.
Report: `results/judge/<run_id>/` (not in git).

- The merged list of a university is every week 3 group (`agreement.collect` with
  `cache_only=True`, then `analyze_all`), one name per group (the group label). It needs the
  162 week 3 extraction answers in `results/cache`; without them it stops, because the list
  would differ. On 2026-11-16 the cache was rebuilt from the raw responses in the bucket
  (`llm_calls.response_path`, parsed with the same code); a cache-only replay of week 3 gave
  identical report files. A copy is in the project files (`week4-judge/week3_cache_restored`).
- Each judge (OpenAI, Anthropic, Gemini) runs 4 times: order A (names sorted A to Z, case
  ignored) samples 1 and 2, and order B (A reversed) samples 1 and 2.
  `LLMHelper.judge_sampled()` uses the `judge_union` prompt; its cache key
  (`judge_cache_key`) holds provider, model, prompt hash, university, the hash of the list in
  its order, the sample, and the output budget (2048). A list that reads the same in reverse (one
  name) also has the order in its key, so orders A and B stay separate calls; no other key changed. Gemini runs with thinking off (also in
  the key). A bad answer is retried once and never cached; no valid answer gives None (the
  run counts as not answered, and its verdicts are blank). `judge_union` itself is unchanged.
- Returned names are mapped back to the list (`map_kept`): exact, then case and punctuation
  ignored, then a name variant (`university_matcher`). A returned name that fits nothing is in
  `judge_runs.csv` (`unmapped`).
- With the run log, each verdict is a `checks` row: kind `judge`, result pass (kept), fail
  (dropped), or unclear (no answer), on the `candidate_id` of the week 3 agreement check of the
  same group (`week3_agreement_checks()`, run `agreement-20261109T204358Z-32c21a`; group ids
  are stable; the lookup runs inside the run log block, so a failed lookup still writes the runs
  row), with the judge call in `llm_call_ids` and judge, order, sample, and position in
  `detail`.
- Tables: `flip_rates.csv` (same order: A1-A2 and B1-B2; cross order: the 4 A-B pairs; order
  effect = cross minus same), `self_preference.csv` (keep rate of schools the judge's own
  provider named against the others', per correctness; scope `one_provider` uses only
  one-provider schools, so agreement does not mix in), `precision_recall.csv` (no filter,
  agreement 2+ and 3, each judge per run, mean, and majority 3 of 4). Recall counts the true schools of every
  requested university or school in its set, also one that gave no list (review of pull request 25).
  The kept schools are matched to the true schools again for each filter and run (`matched_count`,
  on each group's `truth_options`), so a kept duplicate counts when its school's first group was dropped.
- `--hand-list FILE` (check 1): a CSV `university_qid,name,fake`; fake is `yes` (planted),
  `wrong` (a known wrong school, such as a wrong week 3 group), or `no`. Each judge runs 4 times
  on it; a fake or wrong school must be dropped. `hand_list_summary.csv` gives fakes removed,
  known wrong removed, and real kept. Shuo's check 1 (2026-11-17): Caltech's 7 week 3 groups
  (6 real, JPL wrong) plus 3 fakes. Every judge removed every fake in every run; Gemini kept JPL
  in both order B runs.
- `--departments`: the same test on departments. The lists come from
  `subunits <QID> --provider P --sample N` (new `--sample`, `llm_helpers.SUBUNIT_SAMPLE`: the
  sample is in the request and so in the cache key; without it the key is unchanged; the CSV
  files get `_s<N>`). Schools and their QIDs are in `eval/dept_schools.csv`, which must have a
  row for every school whose departments are scored. Each list is scored with
  `dept_scorer.score` (`departments/list_scores.csv`), the lists are merged with
  `dept_names_match`, and the merged list is judged with `DEPT_JUDGE_PROMPT_TEMPLATE`.
  Department verdicts write no `checks` rows: the subunits CSV files carry no candidate ids.
- A school with no Wikidata item has `school_qid` "none" in `dept_schools.csv`. Its lists come
  from `subunits --no-item NAME WEBSITE PARENT_QID` (`subunits.no_item_unit`: name and website
  as given, parent from Wikidata, qid None, so the cache key holds the name and website). Its
  files are named `noitem-<parent QID>-<name>` (`subunits.unit_stem`), and its candidates rows have an empty
  parent_qid. First use: Point Park's Conservatory of Performing Arts (2026-11-17). Since 2026-11-27
  (review of pull request 28) the parent QID is in the name, so two schools with the same name at two
  universities never share a file. The judge finds a `dept_schools.csv` row's files by its `parent_qid`
  column, else `university_qid`, and reads an older `noitem-<name>` file when no new file exists.
- `--no-run-log` makes no LLM calls and rescores from the cache. A judge cache file without a valid
  `keep` list counts as not answered and is never sent to the provider. `--compare DIR_A DIR_B`
  compares the report files, including `departments/`.
- In a Claude Code cloud session the page fetcher could not resolve host names (no direct DNS)
  until 2026-11-18, so the week 4 `subunits` runs there recorded every cited page as `refused`
  ("the host name does not resolve"). On 2026-11-24 the project's cloud environment (Network
  access: Full) resolves names and the fetcher connects directly, unchanged.
- `google-genai` is pinned below 3: version 3 calls API v1 by default, which refuses
  `thinking_budget=0` ("Thinking is not enabled for api version v1").

Tests: `tests/test_judge.py`.

## Page checks (Shuo, week 5)

`python -m wikidata_discover.eval.page_checks` (`wikidata_discover/eval/page_checks.py`):
does each cited page exist and name the unit. A claim is one candidates row (one unit, one
provider, one sample) with its cited `source_url`. Each distinct URL is fetched once per run
(8 threads; evidence rows are written by the main thread only), and each claim gets 4
`checks` rows: `page_status`, `soft_404`, `on_domain`, `name_on_page`.

- Week 5 was started again from the beginning on 2026-11-24, on branch `claude/shuo-week5`
  (kept local until 2026-11-27, Shuo's choice). The first attempt (run `page-checks-20261118T024852Z-0ea415`, closed pull request 26)
  stays in BigQuery and is not counted.
- Claim sets, reported apart: `week3` (run `agreement-20261109T204358Z-32c21a`; OpenAI had
  `web_search_preview`, not forced; Anthropic and Gemini no search), `schools_on` (week 5
  `subunits <university> --provider P --sample N` runs from 2026-11-24 06:00 UTC on, search on
  for all), `depts_on` (the week 4 department runs of the 6 ground-truth schools, search on),
  `us_tier1` (300 random legacy rows, one per distinct `website`, seed 20261124; those
  answers had no reference field, so the website is the cited page). For `schools_on` and
  `depts_on` only the latest run of each (parent, provider, sample) list counts
  (`latest_lists`), because the week 4 step was run more than once for some schools.
- Search on or off comes from the extract call's `request_config.tools`.
- Results: `page_status` fails for no URL, 404, 410, a host that does not exist, or a refused
  URL; it is unclear for 401, 403, 405, 406, 429, 451, 999 (the site refuses the fetcher), 5xx,
  timeouts, TLS errors, connection resets, and redirect loops. On 2026-11-24, columbia.edu,
  umich.edu, and uth.edu answered 403 and nyu.edu 405 to the fetcher from the cloud session.
  The fetcher never poses as a browser. `soft_404` fails when the title or first 300
  characters say "not found", a deep link lands on the home page, the final URL of a redirect says
  not-found/404/error, or the page's own path says not-found/404. `--rescore` keeps the labels in
  `pairs_100.csv` and `failures_20.csv`, and S1 page_pass skips a broken cache file (`missing_from_cache`). `on_domain` compares registrable domains (`site_domain`, a short
  two-level suffix list) with the university's P856 websites plus the ground-truth website.
  `name_on_page` passes on the exact name (1.0), a swapped form such as "Finance Department"
  (0.95), the core name of 2 words or more ("Social Work", 0.8), or a rapidfuzz partial_ratio
  of 90 or more for names of 10 letters or more.
- Output in `results/page_checks/<run_id>/`: `claims.csv`, `pages.csv` and `pages/*.txt` (the
  text of each page), `summary.csv` (k of n with 95% Wilson intervals per claim, and
  `url_ci_*` intervals that resample cited pages; report the second), `pairs_100.csv`
  (34/33/33 per provider, one per distinct provider-name-URL, seed 20261124),
  `failures_20.csv` (seed 20261125), `s1_page_pass.csv` (S1 counting only week 3 groups with a
  proposal whose four checks pass; needs `--week3-report DIR`, a week 3 agreement folder).
  `claims_input.json` and `domains.json` let `--rescore DIR` check the saved pages again with
  no fetch and no run log.
- `--check10 FILE` is the week's check 1: url, unit_name, university_qid, your_label (dead,
  other_page, correct). It writes `check10_result.csv` with the machine's label beside each.

Tests: `tests/test_page_checks.py`.

## Verifier (Shuo, week 6)

`python -m wikidata_discover.eval.verifier` (`wikidata_discover/eval/verifier.py`): does the
saved page support the claim "Unit is part of Parent". Answers are supported, unsupported, or
unclear, with a quote. The prompt (`VERIFY_PROMPT_TEMPLATE` in `llm_helpers.py`) follows the
rules of `annotation-pilot/annotator_instructions.md`; the call is `LLMHelper.verify_piece`
(purpose `verify`, temperature 0, JSON schema; Gemini with thinking off).

- A page is decided without a model when it was not read: 404 or 410 is unsupported ("page not
  found", as in the annotator rules); any other fetch outcome than `ok` (401, 403, 405, 429,
  5xx, refused) or an empty text is unclear. `decided_by` says `page_status` then.
- Other pages are split into fixed pieces of `PIECE_CHARS` (12,000) characters that overlap by
  `PIECE_OVERLAP` (1,500). Each piece is its own call and cache entry (the piece hash, its place,
  and the claim are in the key). Reading stops at the first supporting piece.
- A quote must be on the saved page word for word (`quote_on_page`): only spaces, curly quotes,
  dashes, and Unicode forms are evened out, and case is kept. A quote may join two places with
  " ... " and start with "[title]". Each piece is checked on its own: not their order, and not
  that they are near each other (Shuo's check 2 found 3 such quotes in 10). Otherwise the
  answer becomes unclear; `model_verdict` keeps what the model said. A supported answer without
  a quote is unclear too. A quote can be only the unit's name (4 of Shuo's 10), with nothing
  that ties it to the parent; the check does not catch that.
- The claim: the first supported piece; else the first unclear piece (or a piece with no
  answer); else unsupported.
- `--minicheck` also runs MiniCheck (`eval/minicheck.py`, `lytang/MiniCheck-Flan-T5-Large` on
  the CPU, 400-word pieces that overlap by 50, highest probability, 0.5 or more is supported).
  It needs `torch` (CPU wheel) and `transformers`, which `requirements.txt` leaves out (about
  1 GB). Its first run downloads about 3 GB of weights. Unreadable pages get the same
  page-status answer as the LLM verifier, collapsed to two classes.
- Scoring: 3-way accuracy and confusion matrix per provider for the LLM verifier, and 2-way
  (supported against the rest) for both. "Balanced" is the pairs as drawn (34, 33, 33);
  "weighted" weights each provider's accuracy by its share of distinct saved pages in claims.csv
  (week3, schools_on, depts_on); a report made with `--no-run-log` has no evidence ids, and there
  a page is its cited URL (review of pull request 29). A pair's candidate is found again with the week 5 draw rule
  (the first claim of each provider, claim text, and URL in claims.csv order).
- Each pair gets one `checks` row of kind `verifier` per method (detail `method` llm or
  minicheck; MiniCheck's probability is `score`). result: pass = supported, fail =
  unsupported, unclear = unclear.
- `--long-page-check` is the week's check 3: a 600,000-character page (more than gpt-4o's
  128,000-token window) with the supporting sentence at 96% of the page.
- Output in `results/verifier/<run_id>/`: `verdicts.csv`, `accuracy.csv`, `confusion.csv`,
  `spot_check_10.csv` (10 supported quotes, seed 20261127, for check 2). `--rescore` keeps the
  `quote_on_page` and `notes` of a row with the same pair and quote.
- The Anthropic verifier call sends temperature 0, and its cache key says so (review of pull
  request 29: the first version left the temperature out). The counted run used gpt-4o only.
- `google-genai` must stay below 3 (`requirements.txt`). On 2026-11-27 a `pip install
  transformers` in the cloud session had pulled in 3.6.1, and every Gemini judge call failed
  with "Thinking is not enabled for api version v1". Run `pip check` after adding packages.
  That first school judge run (`judge-20261127T064603Z-fa6074`) was stopped by hand: it has
  `llm_calls` and `checks` rows for its first universities but no `runs` row. Do not count
  it; the counted run is `judge-20261127T064809Z-b49180`.

## Setup choice numbers (Shuo, week 6)

- `judge --search-on CLAIMS_CSV` reruns the week 4 school judge test on the week 5 search-on
  school lists (claims.csv rows of `schools_on`, units of type `school` only, because the week
  5 prompt also lists offices, centers and programs). It also writes `groups.csv`. Each judge
  check names the candidate of the group's first member, and its detail names the list runs.
  The department judge test of week 4 already ran on search-on lists, so it was not rerun.
- `python -m wikidata_discover.eval.setup_choice --departments DIR --schools DIR2 --out OUT`
  writes `dept_generators.csv` (each provider's department lists, mean precision, recall, F1)
  and `combos.csv` (each set of generators and each filter: none, 2 or more of them, each
  judge's majority of 4 runs). For a smaller set of generators, its units keep the verdict the
  judge gave on the full merged list, which is close to but not the same as judging that list.
  Each kept subset is matched to the true units again (`matched_count`, review of pull request 29),
  so a kept duplicate counts as correct when its unit's first group was dropped. groups.csv has
  only `truth_name`, so a duplicate's one option is the unit it duplicates. This changed only
  rows of the small school set and of `all` (one duplicate, Q7896431); no department row and no
  eval school row changed. Every requested university or school counts in its set's recall,
  also one with no groups (`unit_sets`, review of pull request 29); no row changed, because every
  one had groups.
- Shuo's choice (2026-11-27), for Anya's week 8 `--extract`: departments are listed by one
  provider, Anthropic, with search on and no judge. Run 3 samples (`--sample 1..3`) and merge
  them: the 3 lists merged scored precision 1.00, recall 0.95, F1 0.97 on the 39 departments of
  the 6 ground-truth schools; one list alone averaged precision 0.98, recall 0.92. Shuo first
  chose all 3 providers with no judge (0.95, 0.95), then changed to this on the same day.

Tests: `tests/test_verifier.py`, `tests/test_setup_choice.py`, and the week 6 part of
`tests/test_judge.py`.

## Confidence and review sheet (Shuo, week 7)

Built 2026-11-27 on branch `claude/shuo-week7` (on top of `claude/shuo-week6`). Input: a
hierarchy file (Anya's week 5 format, `hierarchy-file-week5`). For NYU that is run
`discover-20261118T192056Z-01d646`, a copy of which is in the project files at
`annotation-pilot/anya_data/Q49210_discover-20261118T192056Z-01d646.json` (604 nodes, so 603
units without the university). Anya's `hierarchy_file.py` is on branch `anya-week-5-6` (pull
request 27, not merged), so the week 7 code reads the JSON file and does not import it.

- `eval/confidence.py HIERARCHY.json` runs the checks on each node and records them as
  `checks` rows with `node_id` and `node_version`: the four week 5 page checks on the node's
  saved source page (evidence fact `unit`), and the week 6 verifier (gpt-4o) once per parent
  link, with `parent_id`. The page text comes from the evidence row and the bucket; the page
  is never fetched again. Agreement is a check only when the run asked 2 or more providers.
  Anya's NYU run asked Anthropic only, so it has no agreement checks. The week 3 and week 4
  agreement and judge checks were made on other runs' candidates, so no NYU node has one.
- `node_version` is computed from the node's fields with the same rule as Anya's
  `hierarchy_file.node_version` (`VERSION_FIELDS`). A test checks that it gives the stored
  value on the fixture. The code uses the computed value, so a hand edit to a node without a
  new version still makes old checks and verdicts stop counting.
- Confidence (`confidence()`), from checks on the current version only: high when the four
  page checks pass and the verifier says supported for every parent link (and agreement
  passes, when there is one); low when the page is dead or missing (`page_status` fail), is
  an error page (`soft_404` fail), or the verifier says unsupported; medium otherwise. A
  node with no checks on its version is low.
- `review sheet HIERARCHY.json --pass blind|shown` writes an xlsx (or .csv) sheet, one row per
  node except the university. The blind order is `random.Random(20261127).shuffle` of the
  node ids sorted, so every reviewer gets the same order and `--limit N` gives the same first
  N rows. The shown sheet adds the confidence and each check, sorted low, medium, high (more
  problems first), ties in the blind order. `--unreviewed [--reviewer X]` keeps units with
  no current verdict; `--reviewed-by X` keeps units X judged blind on the current version.
- Each parent link's source is the unit's source page (the hierarchy file has no separate
  parent evidence). The pages to confirm are the unit's page and the country's page when the
  country source is a URL, so a row has at most 2 `url_checked` columns for NYU.
- `shown_hash` hashes every shown cell and the meta columns. `review load` refuses a row whose
  shown cells were changed, an accept without yes for every page or with a `fix_` value, a
  fix without yes or no per page, a fixed parent link without `fix_parent_<k>_source`, a fixed
  country without `fix_country_source`, and a URL field that is not http(s). One bad row
  stops the whole load unless `--skip-invalid`.
- Pass order per reviewer and version: a shown verdict needs a blind verdict first, and a
  blind verdict is refused after the reviewer gave a shown verdict on that version.
- `reviews` (BigQuery table created 2026-11-27, 19 columns, documented in
  `docs/RUN_LOG_SCHEMA.md`): `run_id` is the hierarchy file's run, `load_run_id` and
  `invocation_id` are the `review load`. Rows are only added. A row identical to a saved one
  (reviewer, node, version, pass, verdict, corrections, url_checked, notes, shown_hash) is
  skipped, so a sheet can be loaded twice. When BigQuery fails, the rows go to
  `results/review/reviews_local.jsonl`, which `read_reviews` also reads.
- `review status HIERARCHY.json` says which units have a blind verdict on their current
  version. `review export --university QID --out FILE.csv` writes the saved reviews.
- NYU checks run `node-checks-20261127T221235Z-52ca8d` (2026-11-27, gpt-4o): 3,017 checks,
  336 verifier calls; 279 high, 271 medium, 53 low. The verifier read 321 claims; 284 were
  decided by the page status alone. 26 of the 53 low units are snapshot units with no source
  page. A copy of `confidence.csv` and `node_checks.csv` is in the project files at
  `week7-review/checks_open_after_first_pass/`; reviewers must not open it before their first pass.
- The shown sheet orders the checks by parent link, kind, and text, because BigQuery returns
  rows in any order and the order changed `shown_hash` (2 of 603 rows before the fix).
- The NYU first-pass sheets (603 rows, seed 20261127) are in the project files:
  `week7-review/NYU_first_pass_shuo.xlsx` and `NYU_first_pass_panos.xlsx`.
  Shuo's choice (2026-11-28): Shuo and Panos each review rows 1 to 150 of the first pass.
  The sheets were not cut; empty rows are ignored on load.

- Review of pull request 32 (2026-12-07): a parent link with several verifier checks on one
  version is fail if any is fail, else unclear unless all pass, so row order never matters.
  Agreement compares only providers that answered the same parent's request (`run_providers_of`
  gives providers per parent; a node's own providers come from `providers`, else `provider`).
  A shown sheet needs `--reviewed-by NAME`. `reviewed_at` values are compared as UTC instants
  (`review_time`), because BigQuery gives datetimes and the local store gives text. A CSV
  sheet keeps a new line inside a cell. `read_reviews` uses the local store alone when
  BigQuery cannot be read. No NYU confidence changed: the NYU run has one verifier check per
  link and one provider.

Tests: `tests/test_confidence.py`, `tests/test_review.py` (`test_check1_*` to `test_check3_*`
are the three "You check it by" steps), fixture `tests/fixtures/hierarchy_nyu_sample.json`
(10 nodes of the NYU file).

## Three-school review, compare, protocol, pre-upload check (Shuo, PR 30 plan)

Built 2026-12-07 on branch `claude/shuo-week8` (on top of `claude/shuo-week7`). Shuo chose to
follow the plan in pull request 30 (not merged on that day): review the units of Stern,
Courant and Steinhardt with Panos, settle the disagreements, write the protocol, and build
the pre-upload check. The Prolific task of master's weeks 8 and 9 moves to January there.

- `review sheet ... --under NODE_OR_QID ...` keeps units with a parent link to one of the
  given node ids or QIDs (`nodes_under`). The rows keep the full sheet's order, columns, and
  `shown_hash`, so a verdict counts on either sheet. NYU: `--under n00005 n00010 n00018` gives
  55 units (Stern 32, Steinhardt 20, Courant 3); 13 of them are in week 7 rows 1 to 150. The
  sheets are in the project files at `week8-review/`.
- `review compare HIERARCHY.json --reviewers A B [--under ...] [--sheets]` writes
  `summary.csv` (agreement, Cohen's kappa on 3 verdicts and on accept or not, the 3x3 table),
  `units.csv`, `disagreements.csv`, and with `--sheets` one blind sheet per reviewer with the
  disagreement units only. Agreement uses each reviewer's FIRST blind verdict on the current
  version; the outcome (both accept, disagree, both block, waiting) uses the LATEST verdict in
  either pass. Two fixes with different corrections are a disagreement.
- `protocol.py` reads and validates `review_protocol.json` (first draft: 2 accepts from shuo and
  panos; since 2026-12-18 one accept from anya, shuo, or panos; expert only, reject and fix block, every page checked) and decides
  `authorization(node, reviews, protocol)`. It also holds `TYPE_QIDS` (P31 per unit type,
  from "Data model" above) and `COUNTRY_QIDS` (P17 for the 13 country labels in the NYU file,
  where `country.qid` is empty for 572 of 604 nodes). Anya's exporter must use the same values.
- `preupload.py` (rules in its docstring) refuses a file for a missing or invalid protocol, a
  statement without its manifest row or the reverse, a stale version, a node not accepted
  under the protocol, wrong manifest review ids, a value that differs from the hierarchy file,
  a missing or foreign reference, or an in-scope node missing from the manifest. The manifest
  format (`MANIFEST_COLUMNS`) is defined here, because the exporter did not exist yet; Anya's
  exporter must write it. The rebuild step calls `wikidata_discover.exporter.build_export`;
  until that exists the check refuses unless `--no-rebuild` is given.

Tests: `tests/test_review.py` (week 8 part), `tests/test_preupload.py`.

## LLM integration details

- `extract_divisions_openai/anthropic/gemini()`: one per provider, same output shape. Only the OpenAI call
  enables a web search tool; the other two answer from model knowledge, so their cited URLs are unverified
- `extract_divisions_best_available()`: first-success fallback (OpenAI, then Anthropic, then Gemini). This is
  what `discover` calls. It does not run all providers and does not call the judge
- `--provider openai|anthropic|gemini` (sets `config.ONLY_PROVIDER`) runs one provider alone, for extraction
  and matching, with no fallback. The runs row records `only_provider`. Without it, the cache keys are the
  same as before; with it, a match decision is cached under that provider alone
- `extract_divisions_ensemble()`: OpenAI + Anthropic generate, Gemini judges. Used by the eval harness only
- `judge_union()`: one provider reviews the union of all candidates and keeps only real units
- `choose_match()`: single-token classification (QID / ORPHAN:QID / NONE)
- Responses are cached in `results/cache/`, keyed by (university, provider, model, prompt hash,
  website, and the sample number when there is one).
  Match decisions are also keyed by which providers are configured, and a cached decision
  made by a fallback provider is asked again once the preferred provider answers
- Models configured in `config.py`: `LLM_MODEL` (OpenAI), `ANTHROPIC_MODEL`, `GEMINI_MODEL`; all overridable in `.env`
- Eval on 12 universities: best config is Anthropic judge over OpenAI + Gemini, about 0.95 precision and recall
  (see `eval/results_summary.csv`). Those numbers predate the 2026-11-10 ground truth changes
  (171 to 180 schools), so a rerun of `run_eval` will differ

## Working norms (read first)

Students on this project direct agents; they do not write most of the code. There are two
students with two tracks in `TASKS.md`: Anya builds the hierarchy, aligned with Wikidata and with
evidence for every unit (section 5); Shuo checks it with other LLMs, the evidence, and people
(section 6). Each also owns two research questions (section 8), and the measurements they need
are part of the weekly tasks. So:

- Work on exactly the track and week in `TASKS.md` that the student names. Do not start the next one.
- Build to the full specification for that week in `SPECS.md`. `TASKS.md` has the short version for
  the student. If you change a week, change it in both files in the same pull request.
- The acceptance test is the "You check it by" steps for that week in `TASKS.md`, plus the **Tests**
  list for that week in `SPECS.md`. Write each Tests item as a pytest test. Make them all pass and
  show them passing. Since 2026-11-04 `TASKS.md` keeps at most 5 build items and 5 checks per week;
  put any new edge case in `SPECS.md`, not in `TASKS.md`.
- Open each pull request against `master`. Pull request 21 (Anya's week 4) was opened against
  `anya-week-3` after that branch was already merged, so its work missed `master` until pull
  request 22.
- Push the branch at the end of every session, finished or not. On 2026-11-04 the code behind 685
  `checks` rows (Shuo's week 3, commits `3122988` and `ff51783`) was in a Codespace only.
- Before writing code, give a short plan (five lines or fewer) and wait for a go-ahead.
- Explain what you did in plain language. Assume the reader can run a command and open a CSV but will not read a diff.
- Run `python -m pytest tests -q` before saying anything is done. Add a test for every behavior you add.
- At the end of a session: tick the boxes you completed in `TASKS.md`, add anything a future agent needs to this file, and leave the student a three-line summary.
- Never upload to Wikidata, never run QuickStatements batches, never write to the Wikidata API. Humans do that step.
- Never commit `.env` or any API key.
- Never move, overwrite, or delete files in `wikidata_discover/results/cache`. Answers cached
  before 2026-10-14 have no raw response, so the cache file is the only copy. A fresh call
  saves its answer under the same file name and replaces the old answer. To force a fresh LLM
  call in a test, set `ACADEMIABOT_CACHE_DIR` to a separate, empty folder. (On 2026-10-14 an
  agent moved the cache aside for a test, and the fresh NYU answer replaced the old one. The
  old answer was restored from `gs://academiabot/runs/us-tier1/cache/`.)
- One milestone per branch and pull request.

## Coding conventions

- All SPARQL goes through `sparql_helpers.py` (never construct SPARQLWrapper directly)
- All LLM calls go through `LLMHelper` static methods in `llm_helpers.py`
- Use `config.console` (rich Console) for user-facing output
- Keep 0.3s sleep between SPARQL requests (polite crawling)
- Output files go to `wikidata_discover/results/`
- Never use em-dashes in code comments, docstrings, or output strings
- Write functions that are independently testable (separate logic from I/O)
- For new LLM prompts, follow the pattern in `llm_helpers.py` (structured JSON schema)

## Writing style (about 80% ASD-STE100)

Write prose for people in a style close to ASD-STE100 Simplified Technical English. This
applies to `TASKS.md`, files in `docs/`, guides for the students, pull request descriptions,
session summaries, reports, and user-facing output strings. It does not apply to code,
identifiers, or quoted data. The readers are business undergraduates with little technical
background.

Follow these STE rules:

- Keep sentences short: 20 words or fewer in an instruction, 25 or fewer in a description.
- Write one instruction per sentence. Use the imperative: "Run the tests." Not "You should run the tests."
- Use the active voice. Use the passive only when the actor is unknown or not important.
- Keep one topic per paragraph, and 6 sentences or fewer per paragraph.
- Use one word for one meaning. Use the same term for the same thing in all files (the
  glossary in `TASKS.md` section 12 is the reference). Do not change words for variety.
- Use simple tenses: present, past, future. Do not use "-ing" words as verbs.
- Prefer a single verb to a phrasal verb: "start", not "kick off"; "find", not "figure out".
- Keep "a", "an" and "the". Do not write in telegraphic style.
- Use numbered lists for steps in sequence and bullets for parallel items.
- Put a warning before the step it applies to, not after.
- Be specific: give the number, the file, the command. Do not use vague words such as
  "some", "various", "appropriate", or "as needed".

The other 20% (where we relax STE):

- You do not have to use the STE approved dictionary. Common words are fine when they have
  one clear meaning in context.
- Technical names are allowed: Wikidata, QID, P749, BigQuery, precision, recall. Define each
  one on first use or point to the glossary.
- A sentence that explains *why* (not an instruction) may use "because", "if", or "would",
  within the 25-word limit.
- A short analogy is allowed when it makes an idea clear to a non-technical reader.

Also: no em-dashes, and no filler phrases such as "honest", "load-bearing", "it's not X,
it's Y", "dive into", or "robust".

## Known issues

1. ~~`config.py` hardcodes `LLM_MODEL = "gpt-5"` but README says "gpt-4o"~~ Fixed: reads from `.env` with default `gpt-4o`
2. ~~`misc_scripts/hierarchy.py` uses broken relative imports~~ Fixed: scripts are standalone; deprecated in favor of `wikidata_discover.hierarchy`
3. ~~No rate limiting on `wikidata_api.quick_wd_search()`~~ Fixed: 0.3s delay added
4. ~~No retry/backoff on API failures~~ Fixed: tenacity exponential backoff on SPARQL and Wikidata API
5. ~~`to_qs_wikidata.py` caps at 10 items (`missing[:10]`) with no config~~ Fixed: configurable `max_items` param, defaults to all
6. ~~CLI `--llm` override is broken~~ Fixed twice: `cli.py` now sets `config.LLM_MODEL`, and `llm_helpers.py`
   reads model names from `config` at call time instead of capturing them at import
7. ~~No tests exist~~ Fixed: `tests/test_fuzzy.py` covers `normalize_name` and `is_fuzzy_match`
8. Discovery only goes one level deep (schools). Departments are the current work; see TASKS.md
9. `discover` uses `extract_divisions_best_available()` (first provider that answers), not the ensemble that
   scored best in eval. Wiring the ensemble into `discover` is Anya's week 8 (TASKS.md)
10. Web search is enabled only for OpenAI. Anthropic and Gemini extraction has no search or grounding tool.
    Fix is Anya's week 4 (TASKS.md)
11. `to_qs_wikidata.py` links new items to the university with P361, but the data model says P749 is primary.
    Fix when the exporter is reworked in Anya's week 9 (TASKS.md)
12. ~~`choose_match()` could never return an orphan: it compared the whole `ORPHAN:QID` token to bare QIDs~~
    Fixed: `parse_match_answer()` handles QID, ORPHAN:QID, and NONE, with tests
13. ~~Every Gemini call failed with `Part.from_text() takes 1 positional argument`: the code used an
    old `google-genai` signature~~ Fixed: `Part.from_text(text=...)` and `config=GenerateContentConfig(...)`.
    Gemini had silently never worked as a fallback or judge
14. Alignment searches with `wbsearchentities`, which matches label prefixes only. It misses items
    whose label starts with the university's name ("Boston University Wheelock College ..." for
    "Wheelock College ..."). A spot check of 40 "missing" schools in `us-tier1` found at least 5
    that already exist. Fix is Anya's week 6 (full-text search, website, parent). Until then,
    treat "missing" as "not found by prefix search"
15. Extraction proposes non-academic units (career services, student affairs) and campuses as
    schools. About 10 of the 40 spot-checked "missing" rows. `docs/MODELING_RULES.md` (week 4)
    decides how each is handled
16. ~~`artifact_paths()` could skip a fresh report: it kept a file only if its modification time
    was at or after the start time, but some file systems store that time a few milliseconds
    late. `test_run_batch_uploads_log_under_run_prefix_and_dedupes` failed in the Codespace~~
    Fixed (2026-10-15): a 2 s margin (`MTIME_SLACK_S` in `batch.py`), with a test

## Cloud Credentials

- **Provider:** GCP
- **Project:** `wikidata-academia`
- **Service account:** `claude-agent@wikidata-academia.iam.gserviceaccount.com`
- **Roles granted:**
  - `roles/bigquery.dataEditor` -- read/write collected data in BigQuery
  - `roles/bigquery.jobUser` -- run BigQuery queries
  - `roles/storage.objectAdmin` -- read/write data files in GCS buckets
  - `roles/logging.viewer` -- view logs for debugging
  - `roles/cloudfunctions.developer` -- deploy Cloud Functions for data collection
  - `roles/cloudscheduler.admin` -- schedule recurring data collection jobs
  - `roles/iam.serviceAccountUser` -- required for deploying Cloud Functions as the service account
  - `roles/secretmanager.secretAccessor` -- securely access API keys
  - `roles/secretmanager.admin` -- create and manage secrets in Secret Manager
  - `roles/aiplatform.user` -- use Vertex AI / Gemini for entity discovery and judging
  - `roles/run.developer` -- deploy Cloud Run services for long-running tasks
  - `roles/pubsub.editor` -- event-driven pipelines between collection, verification, and writing stages
  - `roles/cloudfunctions.invoker` -- allow scheduler and other functions to trigger Cloud Functions
    (gen 1). The gen 2 function is invoked through `roles/run.developer`, which includes
    `run.routes.invoke`; the deploy script checks this with a real OIDC call after every deploy
- **Multi-user setup:** Each team member has their own `.cloud-credentials.<email>.enc` file, encrypted with their personal passphrase
- **Authentication:** Handled automatically via the `cloud-bootstrap` skill and SessionStart hook (`.claude/hooks/cloud-auth.sh`). The hook matches the credentials file to `git config user.email`, so that must be set to the team member's email.
- **Cross-project access:** The service account also has READER on dataset `nyu-datasets.academiabot` (granted 2026-10-02). See "BigQuery access" below.
- **New team members:** The agent handles onboarding via the cloud-bootstrap "Add Team Member" flow
- **Permission escalation:** Ask the agent to escalate; it will propose roles and ask you to approve via `gcloud`

## Run log (first four tables built in Anya's week 2, `checks` in Shuo's week 3, `nodes` in Anya's week 5)

Every run must be reproducible. The first four tables below are in dataset
`academiabot` of project `wikidata-academia`, with large text in Cloud Storage and the GCS path
kept in the row. The other three come later and are specified here so both tracks build to the
same shape: `nodes` (Anya, week 5; now in `run_log.py`), `checks` (Shuo, week 3; now in `run_log.py`), `reviews` (Shuo, week 7; now in `run_log.py`).

How it works today (`wikidata_discover/run_log.py`; every column is explained in
`docs/RUN_LOG_SCHEMA.md`, and a test fails when a column is missing there):

- `discover` makes a new run_id (`discover-<UTC time>-<6 hex>`) per command; the batch runner and
  the Cloud Function use their own run_id and invocation_id. One `runs` row per invocation,
  written at the end.
- Every LLM call adds an `llm_calls` row: purpose `extract`, `match`, or `judge`, one row per
  attempt, failed attempts included with `error`. The prompt goes to
  `gs://academiabot/runs/<run_id>/llm_calls/<llm_call_id>/prompt.json` and the raw response to
  `response.txt` next to it, before the answer is parsed. OpenAI, Anthropic, and Gemini responses
  are saved as the SDK's full JSON (OpenAI's includes the web search calls). A match prompt
  includes `choices`: every Wikidata item the model was shown.
- A cache hit also adds a row, with `cache_hit` true. A fresh call leaves `<cache key>.meta.json`
  next to the cache file, so a later hit points to the original call (`cached_from_llm_call_id`,
  same `response_path`). Answers cached before 2026-10-14 have no meta file: their rows have
  `raw_response_available` false and a note saying no raw response exists.
- Every unit the LLM proposes adds a `candidates` row: linked, orphan, missing, or unresolved,
  with `match_method` (fuzzy, llm, none), `match_choices` (each choice with source
  `linked_child` or `search`), `source_url` (the answer's `reference` URL), and the extract and
  match `llm_call_ids`.
- `evidence` exists but stays empty until pages are fetched (Anya's week 4). `add_evidence()` is
  ready for it.
- Fallback: when the bucket or BigQuery fails, the failure is kept for the rest of the
  invocation, and rows and texts go to `results/runs/<run_id>/runlog/<invocation_id>/`
  (`runs.jsonl`, `llm_calls.jsonl`, `evidence.jsonl`, `candidates.jsonl`, `text/`). The runs row
  names the failure in `storage_problems`. Nothing copies these files to BigQuery later yet;
  ids are unique, so a later import can skip rows already there.
- `ACADEMIABOT_BUCKET` and `ACADEMIABOT_DATASET` override the bucket and dataset (used to test the
  fallback). Runs never create tables. `python -m wikidata_discover.run_log setup` creates the
  dataset and tables once; it was run on 2026-10-14. A new column needs a schema change there too.
- Tests never touch the real run log: `tests/conftest.py` sets `run_log.DISABLED`.
- `snapshot <QID>...` (or `--all` for `gs://academiabot/universities_us_tier1.json`) writes one
  runs row per invocation and saves each snapshot to `gs://academiabot/runs/<run_id>/snapshots/`,
  `results/runs/<run_id>/snapshots/`, and `results/snapshots/<QID>.json` (latest copy). With a
  fixed `--run-id`, a restart skips universities already in the bucket. It builds its bucket and
  BigQuery clients at the start, so a long run survives the session-end hook that deletes the
  key file. Start a long run with `setsid nohup ... &` so it does not belong to the Claude shell.
  Full run `snapshot-us-tier1` finished 2026-10-21 05:45 UTC: 1,519 of 1,519 ok, none truncated,
  20,997 units, 592 universities with no units. It took two invocations. The first
  (`c44afd9efc21`, 1,062 universities) stopped at 01:57 UTC, probably at the Codespace's 30 minute
  idle timeout, and has no runs row (that row is written at the end); `progress.jsonl` keeps its
  invocation id. Keep the Codespace active during a long run. Pilot `snapshot-pilot-20261020` (6 universities,
  older format without qualifiers in `parents`).
- `runs/<run_id>/progress.jsonl` is the history of every snapshot invocation of a run. Since
  2026-11-04, `snapshot` downloads it at the start and appends to it, so a resume in a fresh
  checkout or on another host keeps the lines of a killed earlier invocation. Each upload uses
  a generation-match precondition; on a conflict it reads the file again, merges (bucket lines
  first, then the local lines it lacks), and retries up to 5 times. Before the fix, a resume
  with an empty local file replaced the bucket file. The `snapshot-us-tier1` file was checked
  on 2026-11-04: 1,519 lines, both invocations, not affected.
- `python -m wikidata_discover.legacy_import` (dry run) and `--write` import run `us-tier1`. `--write`
  loads llm_calls, then candidates, and each table skips legacy ids it already has, so a retry
  after a partial failure adds only the missing rows. Rules and limits are in `docs/RUN_LOG_SCHEMA.md`. It reads only
  the bucket, never `results/cache`. Dry run 2026-10-21: 9,190 candidates (2,327 linked, 450
  orphan, 6,413 missing), 8,169 llm_calls, 1 university not imported (Q16998232, failed run).
  `--write` ran 2026-10-21 (run `import-legacy-20261021T122118Z-a5c0a3`): the same counts are in
  BigQuery; 446 of 450 orphans got a label (4 QIDs have no English label). The us-tier1 answers
  had no reference field, so `source_url` is empty in every legacy row; `website` has the URL.
- Until 2026-10-21, `legacy_import` and `gap_report` saved the dirty-worktree patch only locally
  and left `source_patch_path` empty; both now upload it with `RunLog.attach_source_patch()`, as
  snapshot and discover do. The two real runs from before the fix (`import-legacy-20261021T122118Z-a5c0a3`
  and `gap-report-20261021T122252Z-f29e6e`, both `7164e67-dirty-1b794ffecf29`) had their patch
  uploaded afterwards to `runs/<run_id>/source-7164e67-dirty-1b794ffecf29.patch`. Their runs rows
  still have `source_patch_path` empty, on purpose: rows are not rewritten.
- `python -m wikidata_discover.gap_report --candidates bigquery` writes `results/gap_report.csv`
  (one row per university; `gap` = LLM proposed minus Wikidata direct units). Wikidata counts
  include every unit the snapshot follows (P749, P361, P527, P355, P199), not only schools, so a
  large negative gap (Stanford, -1,219) is not a list of missing schools. Final run 2026-10-21:
  `gap-report-20261021T122252Z-f29e6e`.
- `python -m wikidata_discover.scripts.check4_sample` redoes the week 3 check 4 draw (seed
  20261021) into `results/check4_missing_sample.csv`; inputs are named in its docstring.
- `subunits <QID>... [--provider X] [--max-searches N] [--no-fetch]` (week 4,
  `wikidata_discover/subunits.py`, prompt and calls in `llm_helpers.py`): the direct sub-units of a
  university or school, with type (school, department, program, center, campus, office, other),
  `in_scope` (offices "no", centers and other "check"), one source URL, and a country with its
  source. Writes `results/subunits/<QID>_<provider>.csv` and `_departments.csv`; candidates rows get
  status `unaligned`. Without `--provider` it tries Anthropic first. Anthropic uses the basic
  `web_search_20250305` tool, streamed: `web_search_20260209` ran 46 code-execution steps for 3
  searches on Stern (552k input tokens, 808 s). OpenAI needs `tool_choice` forcing the search, or
  gpt-4o answers from memory, and `max_output_tokens`, or the JSON is cut off.
- Every value in a sub-unit request is in its cache key (`_subunits_from`). Adding a field to the
  request dict changes the key for every provider, so the next run calls the LLM again.
- `fetcher.py` fetches cited pages under the URL rules above (one test or more per rule in
  `tests/test_fetcher.py`); `subunits` saves each cited URL once in `evidence` and links it to
  the citing candidates. A `country_source` that is a URL counts as a cited URL (an address is
  not fetched); the CSV column `country_evidence_outcome` gives its fetch outcome. New `evidence` columns (2026-10-29, added in BigQuery to that table only):
  final_url, outcome, detail, content_type, text_path. nyu.edu answers 405 to the fetcher's
  User-Agent on some pages; the fetcher does not pose as a browser. The 20 s budget covers each DNS lookup
  (`lookup_within`: a worker thread, waited on for the time left; a late answer is never used)
  and every socket read and write (`_DeadlineSocket`, `_DeadlineSSLSocket`), so slow DNS or
  headers sent a byte at a time cannot pass it.
- Since 2026-11-04, `add_evidence` saves the page bytes exactly as received (`RunLog.save_bytes`,
  bucket or local fallback), named `.html`, `.pdf`, or `.bin` and stored with the server's
  Content-Type, so the snapshot's SHA-256 equals `content_hash`. The `.txt` text decodes HTML
  with its declared charset (header, then `<meta>`; ISO-8859-1 is read as windows-1252, as in
  the HTML standard). PDFs and other types are not read: the text is empty and the new
  evidence column `name_check` says `skipped: ...`, so an empty `unit_names` there never means
  "name not found". The 16 evidence rows from 2026-10-29 were saved as UTF-8 text; all 16 were
  checked on 2026-11-04 and their SHA-256 matches `content_hash` (all were UTF-8 HTML).
  The `name_check` column was added to the BigQuery `evidence` table on 2026-11-04 (`run_log setup`).
- Since 2026-11-04, one `subunits.CitedPages` map (cited URL -> evidence row and page text)
  serves a whole run: `cli.subunits_with_run_log` makes one and passes it to every
  `subunits_for` call. A URL is fetched and saved once per run, even when units of several
  QIDs cite it; later units link to the same evidence id. Pass the same object to week 5's
  depth-2 run. A later unit's name is checked against the saved text and goes to the CSV column
  `name_on_page` (yes, no, skipped, or empty). The evidence row's `unit_names` keeps only
  the names found at fetch time, because that row may already be in BigQuery and rows are
  not rewritten. A `checks` row (Shuo, kind `name_on_page`) is the place for it later.
- An Anthropic `pause_turn` continuation is its own `llm_calls` row. Since 2026-11-04 its
  `prompt_path` holds the exact request sent: `system`, the full `messages` (the user prompt
  plus every earlier assistant turn, tool results included), and `request` (model,
  max_tokens, tools). Its `request_config` has `continuation` (1, 2, ...) and
  `continues_llm_call_id` (the call before it). A failed continuation logs the request
  that failed. Checked 2026-11-04: no week 4 `llm_calls` row is a continuation (all fresh
  Anthropic responses stopped with `end_turn`), so no saved prompt is wrong.
- `--max-searches` accepts only a whole number of 1 or more (`cli.positive_int`); argparse
  stops with an error before any AI call. `normalize_subunits` drops a repeated name only when
  its source URL or website also matches an earlier unit (or neither has any URL); two units
  with the same name and different pages are both kept. Checked 2026-11-04: no week 4 answer
  had a repeated name, so no run lost a unit to the old name-only rule.
- A unit name counts as on the page only as a run of whole words (`fetcher.name_in_text`,
  used by `names_on_page` and the CSV column `name_on_page`): "Art" is not found in
  "Department", "School of Art" is found in "the School of Art and Design". Case, spacing,
  and "&" against "and" are ignored as before. Rechecked 2026-11-04 on the saved text of
  all 16 week 4 evidence rows (166 unit-to-page links): no result changed.
- Since 2026-11-04 (review of pull request 22): a body that ends before its Content-Length is
  outcome `error` ("connection closed after N of M bytes") and saves no page, because
  `read1()` returns an empty chunk there and raises nothing. A declared charset that Python
  knows but cannot decode text with (base64, hex, rot13, zlib, idna) is read as UTF-8 in
  `decode_page`, so one odd page never stops a run. Tests in `tests/test_fetcher.py`.
- In the sub-unit step, an answer that parsed with an empty list (`{"units": []}`) is valid:
  `_subunits_from` returns `[]` for it and `None` only when no answer parsed. `extract_subunits`
  stops at the first parsed answer, so an empty one asks no other provider; `subunits_for`
  writes the two CSV files with the header only, and its summary (in the runs row) has
  `outcome` "no sub-units" (else "ok"). Only an answer that does not parse falls back. The
  school-level `discover` is unchanged: an empty list there still counts as a failure.
- `subunits_for` attributes every run log row to the root university (`university_qid`) and
  gives each candidates row its immediate parent (`parent_qid`). A deeper run (week 5) passes
  the root as `university_qid=` and reads it back from the summary; without it,
  `find_university` walks up Wikidata (P749 before P361, at most 6 levels). It keeps the
  highest university that is not a university system (Q20857129): campuses such as NYU Abu
  Dhabi (typed as a university, parent NYU) are walked past, and systems such as the
  University of California are never the root of UC Berkeley. A run on a system itself
  (CUNY) keeps the system. A joint unit whose parents lead to two universities (NYU
  Shanghai: NYU and East China Normal University, both P749) gets no university_qid and a
  warning, never a guess. Checked 2026-11-04: every week 4 candidates and llm_calls row
  already had the right university_qid (all NYU schools, or the university itself).
- Before each Anthropic `pause_turn` continuation, `_subunit_requests` rechecks
  `enough_time_for_llm_call()` and builds the client again with the timeout from the time
  left. Without enough time it sends nothing and raises `LLMDeadline`. The `llm_calls` row
  of that unsent continuation has `not_sent` and `stopped_for_deadline` in `request_config`
  and the error, and nothing is cached. The error reaches the caller, so the attempt fails
  (never "no sub-units") and a later run can retry it.
- When the last allowed continuation (`_MAX_CONTINUATIONS`, 3) still returns `pause_turn`,
  the answer is incomplete: its `llm_calls` row keeps the raw response, with error "still
  pause_turn after 3 continuations", and `SubunitsIncomplete` (a ValueError) makes it a
  provider failure. It is not parsed, not cached, and not retried. The next provider may
  answer, and with `--provider` the step fails. Checked 2026-11-04: no week 4 `llm_calls` row
  and none of the 11 sub-unit cache files ended on `pause_turn`.
- `normalize_subunits` raises `SubunitsIncomplete` when a nonempty "units" list has no valid
  member (no object, or no name): like an unparseable answer it is retried, never cached,
  and then the next provider is asked. A real `{"units": []}` is still a valid empty answer.
  Two same-name rows are one unit when their URL sets {source_url, website} overlap
  (empty values ignored), or when neither row has any URL. Checked 2026-11-04: none of the
  71 cache answer files holds an empty unit list.
- Week 5 and 6 (Anya, branch `anya-week-5-6`, 2026-11-18). `discover <QID> --depth 2`
  (`hierarchy_file.py`) writes `results/hierarchy/<QID>.json`, a copy under
  `runs/<run_id>/hierarchy/` with the snapshot it used, and one `nodes` row per node
  (table created by `run_log setup` on 2026-11-18). Options: `--expand QID...` (level 2 only
  below these units), `--decide choose|yes-no`, `--no-search` (week 5: snapshot only), and
  `--replay-searches RUN_ID...` (use the search answers those runs saved; for a second run
  that tests ids and merges, not Wikidata changes). Level 2 is looked up only below schools
  and campuses. Study-away sites (`data/study_away_sites.json`, 13 for NYU) get "children not
  looked up (study-away site)". Snapshot units are typed from the label first, then P31
  (Wikidata types are often wrong); journals, scholarships, libraries, and buildings are left
  out, with the reason, in the file's `left_out`. A second P749 parent outside the tree
  is kept as `<QID>/root` (NYU Shanghai -> `Q2034790/root`).
- Node ids (`node_register.py`): the register is loaded before any AI call; without the
  bucket the run stops (no ids, no file). Rules in the module docstring. A joint unit can be
  in the tree twice with one QID (Furman Center: Wagner and Law): the parent decides. A merge
  is recorded in the register's `merged` map (old id -> surviving id) and the old id is never
  matched again. A URL that several units of one run share (allnyu.nyu.edu) is ignored by
  the URL rules. `node_version` hashes the page's text, not its bytes (nyu.edu adds a new
  encrypted token to every response) and never the evidence row ids.
- Week 6 alignment (`alignment.py`) runs only for nodes without a QID. Every search goes
  through SPARQL `mwapi` with `wikibase:limit "once"` (without it a generic name returned
  thousands of results and the answer arrived cut off), and the details query is grouped,
  one row per item. Every response is saved under `runs/<run_id>/searches/`. "New" only
  after every search ran; a failed search makes the unit "uncertain". The candidate list is
  ranked (tree, website, university-name hits first) before the cut at 12. Decisions use
  OpenAI first (gpt-4o, purpose `match`, cached per prompt). Two AI nodes on one QID lose it
  and are flagged; a Wikidata-only node on the same QID as an AI node is merged into it.
  Known gap: scholarly articles have no label and no P31 in the main query service, so the
  P31 filter misses them (A1-040, A1-055, A1-045 linked to articles). Fixed 2026-12-08: each
  prefix and full-text search asks for 50 results and keeps, in the service's order
  (`apiOrdinal`), the first 7 with a label or a P31 in the query service, and
  `candidate_pool` drops any item with neither (Caltech's Electrical Engineering had been
  linked to the article Q138318146). The search query text changed, so searches saved
  before this fix are not reused by a replay or `--replay-searches`; they are asked again.
  A strict replay of a run made before the fix stops at its first search: check out that
  run's `git_commit` (in its runs row) to replay it strictly. Known gap: a department listed under several schools
  (NYU Mathematics, 5 nodes) is held for a person by the two-nodes-one-QID rule (week 7).
- Since 2026-11-30 (review of pull request 27): when the details query fails after its
  retries (`Searcher.details_or_error`, error kind `details`), or no provider can make the
  decision (`LLMUnavailable`), the unit is "uncertain" and the run continues. The node keeps
  the ids of the failed calls (`LLMUnavailable.llm_call_ids`). `LLMDeadline` still stops the
  attempt. `_align_json` holds one lock per cache key (`_key_lock`), so two A1 jobs with the
  same prompt send one call and share its answer.
- The scored A1 run `a1-eval-20261118T145714Z-8af05f` ran before the lock (checked
  2026-11-30 in `llm_calls` and `a1_decisions.jsonl`). It had no failed decision, but 103
  prompts were sent 2 or more times (277 calls). One of them changed a result: A1-091
  (Auburn "Graduate School", label none) got Q137797107 in the set that ends with
  other_names and none in the two larger sets, from one prompt. With one call, all three sets
  would get the same answer. If that answer is Q137797107, the "all six searches, choose"
  false-link rate (reviewed labels) is 4.8%, not 2.3%; if it is none, the set that ends with
  other_names drops from 5.0% to 2.4%. Rescoring cannot settle this; only a new run can.
  Yes-no had no such case. The run before the ranking fix (`...140956Z-d21ff0`) had 4 (A1-046
  choose; A1-040, A1-043, A1-055 yes-no).
- NYU runs: week 5 full run `discover-20261118T033819Z-768cb9` (624 nodes, 27 min, about
  $8.40; no cache about $10.50); check 5 `discover-20261118T090518Z-e73506` and
  `discover-20261118T092730Z-283d9b` (624 of 624 ids). Week 6 run 1
  `discover-20261118T161209Z-51ed25` (resumed from the stopped `...150430Z-05696c`; 604
  nodes, 20 merges, 2,027 searches) and run 2 `discover-20261118T192056Z-01d646` (replay, 0
  searches, 604 of 604 ids). `docs/MIDPOINT_REPORT_WEEK5.md` has the week 5 numbers.
- Week 6 checks: `python -m wikidata_discover.scripts.week6_checks ground-truth|baseline`
  writes `results/week6/check1_ground_truth.csv` and `check2_baseline_<decide>.csv`.
- A1 (`a1_eval.py`): sample in `gs://academiabot/a1/` (seed 20261118; 100 missing, 50
  linked or orphan; weights 64.13 and 55.54). Labels: `a1_labels_anya.csv` (first) and
  `a1_labels_anya_reviewed.csv` (after review). Scored run `a1-eval-20261118T145714Z-8af05f`
  (after the ranking fix; `...140956Z-d21ff0` is before it); score files carry the suffix
  `_first_labels`, `_reviewed`, or `_reviewed_without_045_147`. `run --resume-from RUN_ID`
  reuses saved searches; rows are flushed every 10 units and 100 decisions. The "before"
  false-link rate on linked rows is rebuilt and approximate (us-tier1 kept no QID).
- The Codespace restarted at 12:50, 13:57, and 16:04 UTC on 2026-11-18 and stopped the
  detached runs each time (idle timeout). Start long runs with `setsid nohup`, keep the
  Codespace open, and resume with `--resume-from` / `--replay-searches`.
- Week 7 (Anya, branch `anya-week-7`, 2026-11-30). `docs/MODELING_RULES.md` section 9 has
  five proposed decisions ("Proposed by Anya, to confirm with Panos") and section 10 the open
  questions. `modeling_rules.py` applies the decided rules (1 to 7) and the proposed ones (9.1
  to 9.5) as pure functions; every open rule returns `HELD` ("held: rule open"), never a guess.
  Rank and qualifiers of a parent link come from `PARENT_LINK_RULES` (kinds `single`,
  `joint_same_university`, `other_university`); every entry is HELD until Panos decides, and
  filling the table is the only change needed. "faculty" is its own name type, so a "College
  of ..." typed as faculty is reported (rule 9.5).
- Panos decided Q1 to Q6 on 2026-12-08 (`docs/MODELING_RULES.md` section 11). Q1: nodes on
  one QID are one node only when the evidence agrees (`evidence_components`: same website or
  source page, chained); else separate and flagged. Q2/Q3: every parent link is normal rank,
  no qualifiers (`PARENT_LINK_RULES`). Q4: `school_evidence` and `attached_to_university`
  propose P749 to the school only with a saved page that ties them. Q6: centers, institutes,
  labs, and minors are out (whole words; "Decided with Panos, 2026-12-08": Panos confirmed
  it that day; reasons written before say "interpreted from Panos's answer, to confirm");
  campus links get `optional`. Still open: 10.5, 10.9, 10.10, 10.11. `week7_oddities`
  expects the decided behavior: 47 of 47 on 2026-12-08. `modeling_rules.py` is not yet called by
  `discover`; wiring it in is week 8 or later.
- Week 7 check: `python -m wikidata_discover.scripts.week7_oddities` reads the saved week 6
  replay run (`discover-20261118T192056Z-01d646`, its hierarchy file and its snapshot in the
  bucket) and writes `results/week7/oddities_check.csv` (expected, actual, week 6 file, match).
  No AI call. 2026-11-30: 47 of 47 rows as expected. 41 Wikidata department items hang
  directly on NYU (the midpoint report said 33: that count was narrower); 30 of them still
  have a node directly under NYU in the week 6 file.
- Extra work beyond week 7 (not in TASKS.md or SPECS.md): `python -m
  wikidata_discover.structure_check --a1-labels ... --a1-searches ... --a1-decisions ...
  --nyu-snapshot ...` (local copies of the A1 files in `gs://academiabot/a1/`, the A1 run's
  saved searches, and the NYU week 6 snapshot) writes `results/week7/structure_flags.csv` and
  `structure_flag_counts.csv`. Seven flag types, a to g, listed in the module docstring.
  Read only: no AI call, no Wikidata write, `results/cache` untouched. It reads ISNI (P213),
  Ringgold (P3500), sitelinks, and statement counts by SPARQL and saves every response under
  `results/week7/wikidata_reads/`; `--reuse-reads` uses the saved reads, `--no-wikidata` skips
  them. It reads the snapshots in `results/runs/snapshot-us-tier1/snapshots/`. Chairs,
  offices, museums, and libraries are never flagged. Flags d and e are "candidates for
  review", not errors (the counts file has a `status` column). `spot_check_d_e.csv` holds 10
  random rows of each (seed 20261130) for a hand check. Run 2026-11-30: a 129, b 18, c 193,
  d 2,344, e 5,426, f 38, g 5. The flags are not `checks` rows: Shuo's
  kinds (agreement, judge, page_status, soft_404, on_domain, name_on_page, verifier) ask
  whether evidence supports a unit; these flags ask about Wikidata's data and the tree's
  shape, and most are on snapshot items that have no node. No overlap in kinds; a new kind
  for the NYU nodes needs Shuo's agreement first.
- Extra work beyond week 7: `python -m wikidata_discover.duplicate_mapping` reads the
  duplicate_items flags and writes `results/week7/suggested_merges.csv` (merge_from, merge_to,
  evidence; for a person, never applied) and `node_qid_map.csv` (original QID -> canonical QID
  -> node_id). A pair is suggested only with rule 9.4 evidence (shared ISNI, Ringgold, or ROR,
  or the same parent with the same website or location); a name match alone stays a flag.
  A guard on top (never evidence itself): both names give the same type and match closely
  once the university's name and initials are removed. Without it, a shared ISNI paired
  Columbia's Physics department with Nevis Laboratories, and LIU Brooklyn with Long Island
  University. Run 2026-11-30: 9 suggested merges of 129 duplicate flags. UAMS (Q7863741,
  Q101024194) is not one: same parent only, no shared website, location, or id (open question
  10.13).
- Week 8 (Anya, branch `anya-week-8` from `anya-week-7`, 2026-11-30; its pull request goes
  against `anya-week-7` until #31 is merged). `discover --depth 2` takes `--extract one|judge`.
  Default (no `--extract`): Shuo's week 6 choice, Anthropic alone with web search, 3 samples
  (`--samples`), merged by `--merge union` (or `2of3`). Union is the rule (Anya,
  2026-12-08): a unit counts if any of the 3 samples names it. `--merge 2of3` stays as a
  switch for now. Each sample is its own call and cache file (`SUBUNIT_SAMPLE` in the key), so
  sample 1 does not reuse a cache file made without a sample. A merged unit records
  `named_by_samples`. `--extract judge --generators A B --judge C` unions two generators and
  keeps what the judge (`judge_sampled`, sample 1) keeps.
- Every depth 2 run now records its network inputs under `runs/<run_id>/replay/<kind>/`
  (snapshot, subtree, unit, countries, is_university, page with base64 bytes) and its
  settings (`replay/setup/run.json`), and uploads the LLM cache files it used under
  `runs/<run_id>/cache/`. `--replay RUN_ID` reads them back, with the old run's settings;
  the cache files go to `results/runs/<new run>/replay_cache` (results/cache is never used),
  the register comes only from the saved `ids.loaded.json` and `cross_register.loaded.json`
  and is never written, and the file goes only to `results/runs/<new run>/hierarchy/`.
  `--strict` stops on any missing input: guards in `sparql_helpers._get`, `fetcher.fetch`,
  `wikidata_api`, and the three LLM clients raise `config.ReplayMiss`, a BaseException so
  that no "failed lookup" handler can swallow it. Runs before week 8 have no `replay/`
  folder: only their snapshot (`hierarchy/<QID>/snapshot.json`), searches, and register
  copies replay; a strict replay of them stops at the first page or unit.
- `--apply-rules` runs `modeling_rules.apply_to_tree` after the tree is built and before ids
  are assigned (offices, museums, libraries, chairs, and the university itself go to
  `left_out` with their descendants), and parent links take rank, qualifiers, and `kind` from
  `PARENT_LINK_RULES`. Counts are in the summary under `modeling_rules`. Off by default.
  Since 2026-12-08 it follows Panos's decisions Q1 to Q6 (`docs/MODELING_RULES.md` section 11):
  `merge_same_qid(by_evidence=True)` joins LLM nodes on one QID whose website or source page
  agrees into one node with every parent (each parent keeps its own source page as a
  "parent link" evidence entry); the survivor is a node typed school, department, program,
  or campus first. Disagreeing nodes lose the QID and are flagged "(Q1)". Centers,
  institutes, labs, and minors are left out (Q6, Decided with Panos, 2026-12-08), except a unit typed school or
  department, or a center with departments under it (kept, flagged "check:"). "Museum
  Studies" and "Library Science" are fields, not museums or libraries. Q4: for a department
  that Wikidata attaches to the university, `school_link_evidence` reads the saved pages and
  fetches the department's website once; with a reason the link to the school carries
  `evidence` and the flag starts "propose P749 to"; without one it starts "check:". Q3: the
  name check also reads the title, meta description, and og tags (`fetcher.page_meta`,
  `CitedPages` key `meta`); the text and `text_hash` are unchanged. Campus links get
  `optional`. All links are normal rank, no qualifiers.
- `python -m wikidata_discover.scripts.week8_rules_check` reapplies the new rules to the
  saved week 6 NYU file (week 6 runs cannot be strictly replayed; no AI call, no Wikidata
  request) and writes `results/week8/rules_check_97.csv`. 2026-12-08: of the 97 uncertain
  nodes, 64 resolved (all orphan), 7 left out (centers, Q6), 26 still flagged (no shared
  website or source page: Courant vs. CAS Computer Science and Mathematics, Tandon
  Mathematics, Grossman vs. Long Island departments, Tisch vs. CAS Cinema Studies,
  Steinhardt vs. FAS Music, Museum Studies, ISAW).
- Caltech pilot (week 8, 2026-12-08): `discover Q161562 --depth 2 --apply-rules` (Anthropic,
  search on, 3 samples, union) is run `discover-20261208T064358Z-9fd4e1`: 56 nodes, 70 min,
  about $8 (Opus extraction $6.85, about $0.97 web search, gpt-4o decisions $0.20). Anya
  recounted its summary row by hand: every field matches (week 8 check 1). Strict replay
  `discover-20261208T115249Z-e61309` (4 min): every node and node_version identical. The six
  divisions are not on Wikidata (checked by hand), so "new" is right. After the article
  filter and the extended Q6: non-strict replay `discover-20261208T120653Z-e39249` (95 min,
  most of it 429 waits; $0.14, gpt-4o only): 43 nodes, 13 observatories, facilities, and
  shops left out, Electrical Engineering new instead of the article Q138318146. 10 of the
  pilot's 56 nodes cite a saved page that does not name them (name_on_page "no"): the six
  divisions cite caltech.edu/about/at-a-glance.
- Q6 extended again (2026-12-08, after the MIT job run): with `--apply-rules`,
  `modeling_rules.more_out_of_scope` leaves out athletics programs and sports teams, places,
  courses that are not degree programs, and governing boards ("Decided with Panos,
  2026-12-08"; `docs/MODELING_RULES.md` section 11, Q6). Files written before that day,
  including every file of the week 8 job, say "interpreted from Panos's answer (Q6), to
  confirm" in their reasons: the rule is the same, only the wording changed. The summary
  count `left_out_q6_more` counts both wordings (`Q6_MORE_TAG`, `Q6_MORE_OLD`). `hierarchy_file.leave_out_more`
  applies it to each level before alignment and before level 2, so a unit left out is never
  looked up. A campus (typed, named, P31 campus, or a study-away site) is never a place.
  `classify_snapshot_unit` types a doctoral or graduate program P31 as program (MIT-WHOI),
  only with `--apply-rules`. The summary's `modeling_rules.left_out_q6_more` counts them.
  Without `--apply-rules` nothing changes, so earlier runs replay the same. The MIT run before
  the fix (`discover-20261208T141835Z-7df5db`, $10.86) looked up MIT Engineers (P31
  "university and college sports club": the word "college" made it a school) and got 31 teams.
  Tests: `tests/test_q6_more_out.py`.
- Cloud Run job `academiabot-discover` (job name `week8-12`, `cloud/discover_job.py`): `RERUN_QIDS`
  runs a done QID again, once per code version (`git_commit` is now in every progress line),
  with the cache and searches of all its earlier runs. Set it for one execution only:
  `gcloud run jobs execute academiabot-discover --region=us-east1 --tasks=1 --update-env-vars=RERUN_QIDS=Q49108`.
  A replay (`--replay`) cannot replace a final file: it writes only to `results/runs/<run>/`.
  The cost cap is $400 since 2026-12-08 (`DEFAULT_CAP_USD`, and `CAP_USD` in the deploy script;
  Anya raised it from $250). It is a safety limit against runaway cost only, not a budget. Every
  progress line still logs the running total (`total_usd`; "cost so far" in `why`).
- Week 8 additions (2026-12-11, branch `anya-week-8`; `docs/MODELING_RULES.md` section 12): with
  `--apply-rules`, `modeling_rules.week8_out` and the reviewed `data/exclusions.csv` (only rows
  with decision "approve") leave out more units, inside `hierarchy_file.leave_out_more`, so before
  level 2. `merge_same_name` joins copies of one unit (a school listed under two names was looked
  up twice, and only the schools were merged: 324 extra nodes in 6 of the 12 files). The register
  records each copy's id as merged into the oldest id ("absorbed_names"). A plain `--replay` numbers
  node ids from the old run's register copy, so its ids do not match the bucket register (35 of
  42 units in Caltech's `discover-20261208T120653Z-e39249`). Use `--replay RUN_ID --live-register`
  for a final file: it reads and writes today's register and `results/hierarchy`. Strict mode can
  stop on `countries`, whose key is the whole list of QIDs. Preview before a replay:
  `python -m wikidata_discover.scripts.week8_removal_preview FILES SNAPSHOTS`.
- Known limitation: umich.edu (and, in part, other sites) answers 403 to our fetcher. In Michigan's week 8
  run all 191 failed pages were 403, so 289 of 346 nodes have no saved page. Shuo saw the same
  on 2026-11-24. The fetcher does not pose as a browser.
- K-12 schools, continuing education without a degree, and clinics are out of scope: "Decided, 2026-12-11"
  (`docs/MODELING_RULES.md` section 12). The 12 final files still say "to confirm with Panos" in
  their reasons: same rule, older wording.
- Week 8 final files (2026-12-11): the 12 run ids and bucket paths are in
  `results/week8/summary.csv`. They are replays with `--live-register` ($0.01 in all). A unit that
  absorbed copies retires their register entries BEFORE its children are matched
  (`node_register.retire_copies`); before that fix, 43 Chicago units got new ids. The
  Codespace's idle timeout stopped the replay twice: for a long run, stay active in the session and keep
  the log under `results/runs/` (the scratchpad is wiped).
- Week 9 exporter (Anya, branch `anya-week-9`, 2026-12-18): `python -m wikidata_discover.exporter
  HIERARCHY.json --level 1|2 [--under ...] [--local reviews.jsonl]` writes `<QID>_level<k>.qs`,
  `<QID>_level<k>_manifest.csv`, `export_input.json` (the hierarchy file with `fetched_at` from the
  `evidence` table on each saved page; `node_version` unchanged), and `export_meta.json` under
  `results/export/<QID>/<export id>/`. Rules and references are in the module docstring. It reuses
  Shuo's `protocol.authorization`, `TYPE_QIDS`, and `COUNTRY_QIDS`, so the pre-upload check and the
  export agree. P31 is written only from `exporter.EXPORT_P31` (department Q2467461;
  campus type: Q209465, decided by Anya, approved by Panos, 2026-12-18): the
  P31 classes in the data model above are wrong on Wikidata (checked 2026-12-18: Q31855 "research
  institute", Q1183543 "device", Q1664727 a religious institute, Q4830453 "business"), so every
  other type waits on Panos. `preupload` now rebuilds the same level and `--under` scope as the
  file, and `--no-rebuild` skips rule 8 as its help says. Measured on the NYU week 8 file with
  fake accepts on every unit (scratchpad only, never in `reviews`): level 1 gives 18 P749 lines for
  15 orphans (23 orphans have no saved page that loaded, 10 campuses wait on P31); level 2 gives
  525 lines for 91 units (153 programs wait on P31, 49 units have no saved page). Shuo's review
  code came in by a merge of `claude/shuo-week8` (PR 32 was closed without a merge), with his okay.
  Protocol since 2026-12-18 (approved by Panos, reported by Anya): reviewers anya, shuo, panos; one accept
  is enough. NYU level 1 from Anya's real accepts: 17 lines, 15 units, pre-upload check PASSED. Not uploaded.
  Before the first real upload (weeks 10 and 11), `required_accepts` goes back to 2, because TASKS.md says
  Anya and Shuo review every school together. Then export again: a PASSED export made with one accept is
  not enough for an upload. The code does not enforce this; a person changes the protocol file.
- Exporter general pages (2026-12-18): a home page that 5 or more units of the file cite
  (`GENERAL_PAGE_MIN_NODES`; NYU: `allnyu.nyu.edu/` 21 units, `tisch.nyu.edu/` 14) gives way to the unit's
  own saved page (an ok page of the same node on its own website host). A page saved for another node
  never counts: the reviewer did not see it on that row, and `preupload` refuses it. Lines that still cite
  a general page get a `reference_note` in the manifest and are counted in `general_page_references`.
  NYU fake-accept preview: level 1, 15 of 18 lines (allnyu); level 2, 29 of 525 (tisch home page).
  No NYU school has an own page that loaded, so the fix is a new fetch of each school's website.
- Week 9 `apply_fixes` (2026-12-18): `python -m wikidata_discover.apply_fixes HIERARCHY.json [--local
  reviews.jsonl] [--no-realign] [--dry-run]` applies each reviewer's latest "fix" on a unit's current
  version (rules in the module docstring). Pages named in a fix are fetched and saved; a node without a
  QID whose searched fields changed goes through `alignment.align_unit` again; every parent link's P749
  is read again by SPARQL (read only); node_version changes, so the unit needs a new accept. Two
  reviewers who fix one field differently are a conflict and change nothing. The node id never
  changes; the id register learns a new name at the next `discover` run, not here. It writes
  `results/hierarchy/<QID>.json` and, with the old file, `runs/apply-fixes-<time>/hierarchy/` in the
  bucket. No `nodes` rows are written.
- Remove a parent (Anya, 2026-12-18; changes Shuo's `review.py`): `none` in `fix_parent_<k>` of a fix row
  removes that parent, its link, and its saved "parent link" page. No source is needed. `review load` and
  `apply_fixes` both refuse it when no parent would remain, when the unit has no parent k, or with another
  `fix_parent_<k>_` value. It works on sheets made before the change: columns and `shown_hash` are the same.
- Parent pages on the review sheet (Anya, 2026-12-18; changes Shuo's `review.py`): `pages_of` also lists the
  saved "parent link" page of each parent, with its own `url_checked_<k>`, and `parent_<k>_source` shows it.
  This is the page the export cites. A parent page that did not load (NYU: 22 of 35) is not listed, because
  the export cites the unit's page then. Sheets made before this change still load with their own columns.
- Week 9 `ingest_qids` (2026-12-18): after a person uploads a school file, `python -m
  wikidata_discover.ingest_qids find HIERARCHY.json MANIFEST.csv` looks up each created unit (English
  label and P749 to its parent, SPARQL read only) and writes `ingest_candidates.csv` (qid filled only
  when exactly one item fits). A person writes yes in `confirm` and a name in `confirmed_by`; `apply
  HIERARCHY.json CSV` then records the QIDs in the hierarchy file and the id register (generation-match
  write), reads P749 again for the unit and its children, and recomputes alignment and versions. A child
  that was pending becomes orphan or linked; a new child gets the parent QID and can be exported after a
  new accept. No other node changes.
- Duplicates rule (decided by Anya, 2026-12-18; `docs/MODELING_RULES.md` section 13): an accept on a
  unit whose row shows `wikidata_duplicates` covers every QID there, and the export adds the missing P749
  to each, manifest reason "duplicate of <QID>". `exporter.add_p749_now` reads both items with
  `wikidata_api.read_p749` (wbgetentities; on 2026-12-18 the SPARQL service gave stale P749 answers
  minutes after an edit) at export time into `export_input.json` (`p749_now`, not in `node_version`). A linked unit can get a
  line for its duplicate only. `preupload` (Shuo's) allows such a line only for a QID in
  `wikidata_duplicates` whose P749 is missing. `fix_wikidata_duplicates` (new column in `review.py`)
  records a pair a person found.
- `docs/PANOS_RULES_MEETING.md`: one page with the 5 proposed decisions and 13 open questions.
  Canonical: a Wikipedia sitelink, then more statements, then the lower Q-number. Known
  limitations: Wikidata redirects (merged items) are not resolved on later runs; the mapping
  is not yet read by alignment or the id register.

| Table | One row per | Must contain |
|---|---|---|
| `runs` | command invocation | run_id, invocation_id (a resumable cloud run keeps one run_id across many scheduled invocations, so each invocation has its own id and row), who, git commit, the exact command and arguments (subcommand, QIDs, flags), config (providers, models, depth), start and end time, outcome |
| `llm_calls` | API call | llm_call_id, run_id, invocation_id, provider, model, purpose (extract, judge, match, verify), the request configuration (tools such as web search or grounding, extraction mode, sample number), the cache key, prompt hash, GCS paths to the full prompt and the raw response, tokens, latency, cache hit |
| `evidence` | web page fetched | evidence_id, run_id, invocation_id, url, fetched_at, http_status, content hash, GCS path to the snapshot, unit names found on the page |
| `candidates` | unit proposed | candidate_id, run_id, invocation_id, parent_qid (or parent_candidate_id when the parent has no QID), name, unit_type, status (linked, orphan, missing, unresolved), matched_qid, source_url, provider, llm_call_ids, evidence_ids |
| `nodes` | unit in a hierarchy file | the fields of the hierarchy file below, plus run_id and invocation_id |
| `checks` | one automated check of one unit, or of one of its parent links | check_id, run_id, invocation_id, node_id or candidate_id, parent_id (the parent link checked, as in `reviews`; empty for a check on the whole unit), node_version it evaluated (a check on an older version never counts toward the current confidence), kind (agreement, judge, page_status, name_on_page, verifier), result (pass, fail, unclear), score, detail (for example the quoted sentence or the providers that agreed), llm_call_ids and evidence_ids (every call and page the check used: an agreement check lists the call of each provider and sample it counted), checked_at |
| `reviews` | one reviewer's verdict on one unit, or on one of its parent links | review_id, node_id or candidate_id, parent_id (the parent link judged, for a Prolific item or any verdict on one link; empty for a verdict on the whole unit), run_id and node_version of what was shown (or the candidate's evidence content hash), shown_hash (hash of the whole review row as displayed, checks and confidence included), reviewer, source (expert, prolific), pass or arm (blind: checks hidden; shown: checks visible), verdict (accept, reject, fix), corrections (field to corrected value, for any value the export writes, including each parent link's target, rank, qualifiers, and source), url_checked (one yes/no per evidence page shown), notes, reviewed_at |

Every table has its own stable id so that the `llm_call_ids` and `evidence_ids` of a candidate
or a check resolve to exact rows. `llm_calls`, `evidence`, `candidates`, `nodes`, and `checks`
rows carry the invocation_id as well as the run_id, so each row leads to the exact invocation,
arguments, and time that produced it. Reviews are append-only: a second reviewer adds a row, never
overwrites one, so agreement between reviewers can be computed. Checks are append-only too. The
export honors the reviews a protocol says it should (for example, two accepts and no reject),
and only reviews whose node_version equals the node's current version: node ids are reused
across runs, so a verdict on an earlier version (different name, parent, QID, alignment, or
evidence) never authorizes the new one. A verdict judges the facts and their evidence, so
node_version deliberately leaves out the machine checks: rerunning a verifier does not void a
person's verdict, and shown_hash records what that person saw. Only blind verdicts (checks
hidden) enter precision estimates and the evaluation of confidence scores.

The exporter writes a manifest next to each QuickStatements file: one line per statement with
node_id, node_version, and the review ids that authorize it, plus every in-scope node of that
level that was left out and why. The pre-upload check validates file, manifest, hierarchy,
and reviews together, so a statement without a current verdict, or a node silently dropped,
is caught.

### Hierarchy file (planned, Anya week 5)

One JSON file per university and run, at `results/hierarchy/<QID>.json` and in the bucket
under the run folder. It is the contract between the two tracks: Anya's code writes it,
Shuo's checks and review sheet read it, the exporter turns the reviewed part into
QuickStatements. Each node:

| Field | Meaning |
|---|---|
| node_id | Our own stable id, assigned once when a unit is first seen and never derived from fields that can change. A per-university id register in the bucket (`gs://academiabot/hierarchy/<QID>/ids.json`, kept outside the run folders with the cross-register file below; see "Running collection in the cloud") maps each id to the QID, names, parents, normalized website, and source URLs last seen (the matching rules below need them after the run that saw them is gone); a later run reuses an id when the unit matches (same QID, else same normalized name or alias under the same parent, else an alignment merge). A name match under the same parent counts only when it is unique on both sides: one register entry and one unit in this run with that name there. When a parent has two units with the same name (two "Graduate Program" units under one school), each is matched by its source URL or website, and a unit that still fits more than one entry, or none uniquely, gets a new id and is flagged for a person. A unit without a QID that moves to another parent is matched under the university only when the name or alias and the website or source URL both match, and exactly one register entry fits. A name-only match under another parent is not a move (two schools can each have a "Department of Economics", and an LLM can drop one and name the other): the unit gets a new id and the possible old id is flagged for a person, as when several entries fit. Ids are never guessed. A unit without a QID that was renamed and no longer carries its old name is matched by the same source URL or website under the same parent, again only when exactly one entry fits; otherwise the same flag. A unit that becomes aligned, is renamed, or moves to another parent keeps its id. When two nodes merge, the register records old id -> surviving id, so checks and reviews on the old id still resolve. A unit run jointly by two universities (the Coulter Department of Biomedical Engineering belongs to Georgia Tech and Emory) is kept in one register only. Before any export, a check across all registers looks for the same unit in two universities. The same QID is the same unit: the register that recorded it first owns it. Without a QID, a shared name is not enough (every university has a "Department of Economics"): a pair is proposed only when the names or aliases match and the website or source page is the same, and it is held as uncertain until a person either picks the register that owns it or marks the two as distinct. Both answers are kept in `gs://academiabot/hierarchy/cross_register.json`, so a pair is never asked twice. The non-owning hierarchy then refers to the unit as `<owner QID>/<node_id>` and never allocates its own id, and a parent link into the other tree is written only once that parent has a QID (held back like a department of a new school) |
| name, aliases | Name as the unit uses it; other names and abbreviations found |
| unit_type | school, department, program, center, campus, office, other (as `docs/MODELING_RULES.md` defines them) |
| parent_ids | List of node_ids. Two for a joint unit. The university is the root node. A parent in another university's hierarchy is written `<owner QID>/<node_id>` |
| parent_links | One entry per parent: parent_id and whether Wikidata already has P749 from this QID to that parent's QID (present, present but different, missing, or not applicable when either side has no QID). Each entry also carries the rank and qualifiers `docs/MODELING_RULES.md` sets for that link (joint units get normal rank and the qualifiers the rules name); "present but different" means the existing statement's rank or qualifiers differ from those, and the entry records both. For an existing item (orphan), the exporter writes one P749 per missing entry, with them, so a joint unit linked to one parent and not the other gets exactly the missing link. For a "present but different" entry it writes the missing qualifiers onto the existing statement only when that item has exactly one P749 statement with that parent as its value (QuickStatements adds qualifiers to the first statement with the same value and cannot pick one by statement id); with two or more, the whole correction goes into the manifest as a hand edit; a rank, or a qualifier value, that differs is listed in the manifest as a hand edit for a person, with the existing and expected values, because QuickStatements cannot change a rank and changing another editor's statement is a judgment call. For a new item, every entry is "not applicable" and the exporter writes a P749 to every parent |
| qid | Wikidata QID, or null |
| country | Country QID for P17, with the evidence it came from (the page, an address, or the Wikidata item). Never assumed from the university: NYU Abu Dhabi and NYU Shanghai are not in the U.S. |
| node_version | Hash of everything the review sheet shows: name, aliases, description, unit_type, parent_ids, each parent's current name and QID, parent_links, qid, country, alignment, alignment_candidates, wikidata_duplicates, website, source_url, and the evidence ids with their content hashes. Changes whenever any of them changes, so new alignment evidence also sends a unit back for review. A fetch of the same page with the same content adds an evidence row but does not replace the node's evidence ids, so the version, and the snapshot the export cites, stay the ones the reviewer saw; changed content replaces them and makes a new version |
| alignment | Summary of parent_links: linked (QID, and P749 present, as the rules set it, to every parent), orphan (QID, and P749 missing or present but different for at least one parent; a unit connected only through P361, P527, P355, or P199 counts as missing, so the export adds the P749), new (no item; searched), pending (QID, and no P749 is missing or different except to parents that have no QID yet; held back from export until `ingest-qids` records the parent's QID and alignment is rerun, which turns it into linked or orphan), uncertain (could not decide; never exported) |
| alignment_candidates | QIDs considered, how each was found (prefix search, full-text search, website, parent), and the reason for the choice |
| wikidata_duplicates | QIDs that look like a second item for the same unit on Wikidata; flagged for a person, never merged by us |
| website | P856 value or the URL found |
| description | English description a new item would get; shown to reviewers like every other exported value |
| source_url, evidence_ids | Where the unit was found, and the saved page(s). Evidence is kept per fact: each parent link and the country carry their own evidence ids, and each exported statement is referenced with the evidence for that fact: the exact saved snapshot the reviewer saw, with that snapshot's URL and retrieval date. Fetching the same page again later adds a new evidence row but does not change what an already reviewed version exports |
| candidate_ids, run_id | Which `candidates` rows and run proposed it |

Every unit in the Wikidata snapshot (Anya's week 3) that the modeling rules put in scope
enters the file, whether or not an LLM named it, and is expanded to the next level like any
other node. It also goes through the same evidence step as an LLM-named unit before the file
is written: a source page for the unit itself (its P856 website, else a search), fetched and
saved, and its country and parent link checked against it; without one it carries the same
flag as a unit with no URL. A Wikidata statement is not evidence for exporting a fix to it. Otherwise a school the LLM forgot would drop out with all its departments. The same holds for a unit that alignment links to an existing item outside the snapshot (a school with a QID that no snapshot property connects to the university): before the file is written, its own subtree is crawled with the same per-unit queries and merged in, so its existing departments are kept even if the LLM omits them.

The export emits no statement for a linked unit and lists it in the manifest as already linked.
Which verdicts authorize a unit is read from `review_protocol.json` (number of accepts,
whether a reject blocks, which sources count, `url_checked` required); the export and the
pre-upload check both refuse to run when it is missing or invalid. Accepts are counted per
distinct reviewer, never per row: the reviewer's latest blind-pass verdict on that version (and,
for a verdict on one parent link, on that link: verdicts on two links of a joint unit never
replace each other) is the one that counts toward the accepts, and the reviewer's latest verdict in either pass blocks
if it is a reject or a fix (a fix says this version is wrong; only the corrected version can be
accepted). Only expert verdicts authorize an export. A Prolific worker judges only the claim
("this page shows X is a unit of Y") and never sees the QID, country, type, website, rank, or
qualifiers, so a worker's verdict can add a required accept or block on a reject or fix, but
never replaces the expert accept, whatever the protocol file says. A "fix"
verdict is applied to the hierarchy file and the affected steps are rerun: a corrected source
URL is fetched and saved, a corrected country or parent link must come with its own URL,
which is fetched and saved as that fact's evidence, a correction to anything alignment searches with (name, aliases, type, website, QID, or parent) goes back through alignment so that
parent_links and alignment are recomputed. That makes a new node version, which needs its own
accept before export. Right before each
upload batch (schools, then departments), alignment for that level is rerun against current
Wikidata, and changed nodes go back for review. The pre-upload check regenerates the export
from the hierarchy file, reviews, and protocol, and refuses any difference from the file to
be uploaded. Reviewers confirm each evidence page on the row separately (`url_checked` per
page), and every value the export writes has a correction field.

Export is staged by level. A department whose parent is new has no parent QID yet, so it is
held back. After a person uploads the school batch, an `ingest-qids` step records the new
QIDs in the register and the hierarchy file (from the batch result, or a SPARQL lookup by
label and parent, each match confirmed by a person), reruns alignment for the children of those
schools so their parent_links and versions are recomputed (an existing department under a new
school now shows that link as missing), and only then is the department file
written.

Units that the LLM proposed but alignment found nowhere on the web (no URL, dead URL) stay in
the file with their flags; Shuo's checks decide what to do with them.

Rules: write the raw LLM response to storage before parsing it, and save every Wikidata search response alignment used (prefix, full-text, website, parent) with the run, so a replay gives the same answer. Repeated samples of the same
request (Shuo's week 3) carry a sample number in the cache key, so they are distinct calls that
replay deterministically. Cited URLs are untrusted input: fetch only `http`/`https`, refuse
non-public addresses (loopback, private, link-local, metadata) on the first request and every
redirect, and cap redirects (5), size (5 MB), and time (20 s). Connect to the address that was checked
(resolve once, then connect to that IP), so DNS rebinding cannot reach a private address. Cache keys include the whole request configuration (provider, model, tools such as web search or grounding, extraction mode, sample number), so a search-on run never reads a search-off answer. Cache keys include the prompt
hash. Local JSON under `results/runs/` is the fallback when GCP is unreachable. Keys come from
Secret Manager when `.env` has none (see "Secret Manager" below).

## Running collection in the cloud

Collection runs should not depend on a laptop or a sandbox session. `wikidata_discover/batch.py`
holds the resumable batch logic; `scripts/batch_collect.py` runs it from a terminal and
`cloud/collect_function.py` runs it as a Cloud Function (gen 2, HTTP, 30 minute timeout) that
processes one time slice per invocation and resumes from the run log in the bucket. Cloud
Scheduler calls it every 30 minutes (its HTTP deadline is 30 minutes at most, so a slice
has a 25 minute budget). State and artifacts live only in `gs://academiabot/runs/<run_id>/`, with one exception: the
node id registers at `gs://academiabot/hierarchy/<QID>/ids.json` and the cross-register
decisions at `gs://academiabot/hierarchy/cross_register.json`, which must survive across
runs. Every run that builds a hierarchy loads the register at the start, writes it back at the
end with a generation-match precondition (so two runs never silently overwrite each other; on
a conflict, reload and redo the assignment), and keeps a local copy under
`results/hierarchy/<QID>/`. `cross_register.json` is written the same way: generation-match
precondition, and on a conflict reload, reapply this run's decisions, and retry, so two people
resolving different pairs at once both keep their answers. Only decisions on pairs the reloaded
file does not already have are reapplied; when it already has a different answer for the same
pair, the write stops and both answers go to a person, so neither silently wins. The local copy is read-only: when the bucket register cannot be
read or written, the run assigns no new ids and writes no hierarchy file (the rest of the run
log still goes to `results/runs/`), so ids are only ever allocated against the canonical
register. Each run records the generation of the register and of `cross_register.json` it
loaded, and saves a copy of both in its run folder; a replay uses that copy, read-only, so a
later merge or ownership decision cannot change a replayed run's ids or counts.

```mermaid
flowchart LR
    S[Cloud Scheduler<br/>7 and 37 past the hour<br/>PAUSED until a person resumes it] -->|POST run_id| F[Cloud Function<br/>academiabot-collect<br/>1 instance, 25 min of work]
    SM[Secret Manager<br/>3 API keys] --> F
    F -->|read list, log, caches| B[(gs://academiabot<br/>runs/run_id/)]
    F -->|next universities<br/>not yet done| D[discover]
    D -->|CSV, .qs, report,<br/>cache, log line| B
    P[Panos] -->|resume = start spending<br/>pause = stop| S
    R[Student] -->|read log.jsonl| B
```

- Deploy or update: `bash deploy/deploy_collect_function.sh` (creates or updates the scheduler
  job and leaves it PAUSED, even if it was running before).
- Start collecting: `gcloud scheduler jobs resume academiabot-collect-slice --location=us-east1`.
  Only a person does this; it spends LLM credit.
- Stop: `gcloud scheduler jobs pause academiabot-collect-slice --location=us-east1`.
- Progress: read `runs/<run_id>/log.jsonl` in the bucket. One line per university attempt.
  The last record for a QID wins; a QID is done only when its last record is ok and uploaded
  and has no unresolved candidates. A university with unresolved candidates, or a failed
  attempt, is retried on later invocations, up to 3 attempts in total, then left for a
  person. Three failures usually mean the item is not a university (the LLM returns no
  units, and that counts as a failure).
  `invocations.jsonl` has a start record and an end record (end time, outcome, summary)
  for every invocation; both carry an `invocation_id`, and so does every QID record that
  invocation wrote, so the history can be reconstructed exactly. An invocation that refused
  to run (cold instance, bucket unreachable) is recorded in `refused.jsonl` instead, a file
  that can never replace bucket history: before an upload it is merged with the bucket's copy
  (the bucket's lines first, then the local lines it lacks).
- A run id is one safe path component (letters, digits, `.`, `-`, `_`, max 100). Anything
  else is refused, because it names a folder under `results/runs` and a bucket prefix.
- Request body (all optional): `run_id`, `list_object`, `max_universities` (60), `time_budget_s`
  (1500), `reserve_s` (420: no university starts unless that much budget, or the longest
  university so far, is left), `qids` (explicit list, still de-duplicated and capped).
- LLM cache files that an unfinished university used, and cache files in the bucket that no
  log record mentions, are restored before a retry, so a fresh instance reuses the same
  LLM answers. The run's stored answer replaces a local file of the same name that another
  run on the same instance wrote.
- Hard deadline: the function passes its own timeout (1800 s) to the batch runner, which sets
  `config.DEADLINE` 90 s before it. Wikidata requests, retries, and 429 waits stop at that
  point and no new Wikidata request starts after it; LLM requests time out after 180 s (or
  sooner, at the deadline), the OpenAI and Anthropic SDKs retry only as often as still fits
  before the deadline (their default is 2), and no LLM call starts in the last 30 s. Secret
  Manager reads carry the same bound as bucket calls. A university caught by
  the deadline fails that attempt (never "missing") and is retried in a later slice, so the
  attempt's records are always written. No university starts once the work deadline is
  closer than the reserve. Every bucket call (the resume reads at the start, uploads,
  stale-export checks and deletes) is bounded by the kill time (`config.HARD_DEADLINE`),
  retries included, and none starts in the last 10 s; the 90 s after the work deadline
  are for the final uploads. Artifact uploads keep 20 s for the run log upload that
  follows them, the run folder is uploaded records first (log, invocations, run.json), and
  the invocation's end record is uploaded on its own before the final run-folder upload.
- The deploy script ships only the package: `.env` files, `*.enc`, credential files, and
  caches are removed from the staging tree, and the deploy stops if a secrets file remains.
  A bad request or a missing key is still recorded in the bucket's run history, because
  the storage client is built before and independently of those checks, in the Cloud
  Function and in the terminal runner alike. A supplied `run_id` is always validated; the
  daily default applies only when the field is absent.
- A QID must look like `Q49210`. The Cloud Function rejects a request with anything else in
  `qids`, skips such rows in the university list, and the terminal runner refuses them.
- A candidate that no LLM provider could judge (every one failed or answered nothing) is
  `unresolved`, never `missing`. Gemini runs the match question with thinking off, because
  its thinking counts against the tiny output budget and would leave the answer empty.
- Every invocation record carries `git_commit`, `providers` (which API keys were set), and
  the models; every university record carries `provider` (whose answer was used), so a run
  can be repeated with the same setup.
- Uncommitted code is recorded as `<sha>-dirty-<hash>` with the patch saved next to the
  record: the deploy script (`ALLOW_DIRTY=1`) puts it at
  `gs://academiabot/deploys/<name>.patch`, the terminal runner at `runs/<run_id>/source-<name>.patch`.
  `git checkout <sha> && git apply <patch>` rebuilds the source that ran.
- `needs_review` in every summary and end record: universities given up on after 3 attempts.
  They are skipped by later slices, not finished. Their log records say why.
- Deployed 2026-10-02: function `academiabot-collect` (us-east1), scheduler job
  `academiabot-collect-slice` (paused). The Cloud Functions, Run, Build, Artifact Registry,
  Scheduler, Eventarc, and Resource Manager APIs are enabled. The service account cannot
  enable APIs; a project owner does that.
- Test one slice by hand (spends a little LLM credit):
  `gcloud functions call academiabot-collect --gen2 --region=us-east1 --data '{"run_id": "test", "qids": ["Q49213"], "time_budget_s": 500, "reserve_s": 120}'`
- The `gcloud` CLI in a Claude Code cloud session needs `env -u CLOUDSDK_AUTH_ACCESS_TOKEN` in
  front of it, because the session proxy sets that variable to a placeholder.
- Wikidata rate limits are per IP, so one instance at a time (`--max-instances=1`), about 40
  universities per hour over two slices. The full U.S. list is roughly three days.
- Run `us-tier1` (finished 2026-10-03): school level for the 1,519 universities in
  `gs://academiabot/universities_us_tier1.json`. 9,190 candidates: 2,327 linked, 450 orphan,
  6,413 missing, 1 university failed. 1,503 answers came from OpenAI. 15% of rows have no
  source URL. It predates the run log; Anya's week 3 imports it into `candidates`.
- The Wikidata action API (`wbsearchentities`) can return 429 to a cloud session's shared IP
  while the SPARQL endpoint still answers. For a read-only lookup from a session, the SPARQL
  `wikibase:mwapi` service with `wikibase:api "Search"` (full-text) or `"EntitySearch"` (prefix)
  works; see the last query in `docs/SPARQL_QUERIES.md`.

## BigQuery access

The earlier crowdsourced hierarchy (about 16,000 organizations) lives in
`nyu-datasets.academiabot.organization`. The service account has READER on that dataset.
Schema and caveats are in `docs/BACKGROUND.md`.

Query it with the Python client. The `bq` command-line tool returns "Invalid Credentials"
behind the cloud session proxy, so do not use it here.

```python
from google.cloud import bigquery
client = bigquery.Client()   # uses GOOGLE_APPLICATION_CREDENTIALS set by the SessionStart hook
rows = client.query("SELECT name FROM `nyu-datasets.academiabot.organization` WHERE parent_id = 1519").result()
```

The SessionStart hook decrypts the service account key to a private, uniquely named temp
file for this session only, exports `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_CLOUD_PROJECT`,
and `REQUESTS_CA_BUNDLE`, and the SessionEnd hook deletes the file. If the client import fails on the container's system Python with a `_cffi_backend`
or `packaging` error, run this once, then `pip install -r wikidata_discover/requirements.txt`:

```bash
pip install --ignore-installed packaging cffi cryptography
```

## Secret Manager (API keys)

All LLM API keys are stored in **GCP Secret Manager** under project `wikidata-academia`. This is the canonical source for keys used by Cloud Functions, Cloud Run, and other deployed services. Local development can still use `.env` as a fallback.

| Secret name | Description | Accessed by |
|-------------|-------------|-------------|
| `openai-api-key` | OpenAI API key for GPT-4o / Responses API | `llm_helpers.py`, Cloud Functions |
| `anthropic-api-key` | Anthropic API key for Claude models | `llm_helpers.py` (`ANTHROPIC_API_KEY`) |
| `gemini-api-key` | Google Gemini API key | `llm_helpers.py` (`GOOGLE_API_KEY`) |

**Accessing secrets in code** (via `google-cloud-secret-manager`):
```python
from google.cloud import secretmanager

def get_secret(secret_id: str, project_id: str = "wikidata-academia") -> str:
    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{project_id}/secrets/{secret_id}/versions/latest"
    response = client.access_secret_version(request={"name": name})
    return response.payload.data.decode("UTF-8")
```

**Accessing secrets via gcloud**:
```bash
gcloud secrets versions access latest --secret=openai-api-key --project=wikidata-academia
```

**Key resolution order** (`config.load_missing_keys()`, called by the eval harness and, through
`config.load_api_keys()`, by `discover`; the batch runner uses its own loader in `batch.py`, which
also picks up rotated keys):
1. Environment variable (e.g., `OPENAI_API_KEY`) -- for local dev and CI
2. `.env` file (loaded into the environment when `config` is imported). `load_dotenv()` never
   overrides a variable that is already set, so the environment wins.
3. Secret Manager, for each key still missing. It is not contacted when all three keys are set
   locally. This is how Claude Code on the web sessions get keys: the SessionStart hook
   activates the service account, and the service account can read the secrets. Without
   Google credentials the step prints one warning and the key stays missing.

The runs row records where each key came from (`key_sources` in `config`: `env`, `dotenv`,
`secret_manager`, or `missing`), never the key.

**Rotating a key**: Create a new version, then disable the old one:
```bash
printf "new-key-value" | gcloud secrets versions add openai-api-key --project=wikidata-academia --data-file=-
gcloud secrets versions disable <old-version-number> --secret=openai-api-key --project=wikidata-academia
```

## Important: always check TASKS.md for current milestones and priorities.
