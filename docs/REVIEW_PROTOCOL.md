# Review protocol

**Approved by Panos, 2026-12-18** (reported by Anya): Anya is a reviewer, and one accept is
enough (`required_accepts`: 1). Before, the draft asked for two accepts, from Shuo and Panos.

This page says who reviews a unit and what counts as accepted. `review_protocol.json` at the
repository root holds the same rule. The exporter and the pre-upload check read that file, so
the two files must agree. Change both in the same pull request.

## Who reviews

- Anya, Shuo, and Panos are the reviewers. One of them or more reviews every unit that goes into
  an upload, each on their own sheet.
- The first pass is blind: no checks and no confidence on the sheet.
- A reviewer opens every page on the row and writes yes or no in `url_checked`.
  A parent link with its own saved page has its own `url_checked` column.
- To remove a wrong parent, a reviewer writes `none` in `fix_parent_<k>` and the reason in `notes`.
- `wikidata_duplicates` shows every Wikidata item for the unit. An accept covers all of them: the
  export adds the missing parent link (P749) to each one (`docs/MODELING_RULES.md`, section 13). Open
  each item before you accept.
- To add or correct a duplicate, write `fix` and put the other QIDs in `fix_wikidata_duplicates`, with
  `;` between them. Write `none` to empty the list. The new version of the unit needs a new accept.

## What counts as accepted

1. Only a verdict on the unit's current version counts. A unit that changes gets a new
   version and needs new verdicts.
2. One reviewer or more accepts the unit (`required_accepts`: 1). The latest blind verdict of
   each reviewer is the one that counts.
3. An accept counts only when every page on the row has `url_checked` yes.
4. A reject or a fix from any reviewer blocks the unit, also when another reviewer accepted it.
   A fix makes a new version, which needs a new accept.
5. Only expert verdicts count. A Prolific worker can block a unit, but never accepts one.

## Disagreements

These steps are for units that two people reviewed. Put their two names after `--reviewers`.

1. Run `python -m wikidata_discover.review compare HIERARCHY.json --reviewers shuo panos --sheets`.
2. Meet and talk about each unit in `disagreements.csv`.
3. Each reviewer who changes a verdict fills the unit again on `settle_<name>.xlsx` and
   loads it. Write "settled" and the reason in `notes`.
4. The agreement numbers use each reviewer's first blind verdict, so a settled verdict does
   not change them.

## Before an upload

**Before the first real upload (weeks 10 and 11), `required_accepts` goes back to 2.** `TASKS.md`
says that Anya and Shuo review every school together, on its current version. One accept is
enough only for exports that nobody uploads.

1. Change `required_accepts` to 2 in `review_protocol.json` and on this page, in one commit.
2. Get a second accept, from a different reviewer, for every unit in the file.
3. Export again. An export made with one accept is not valid for the upload.

Run the pre-upload check on the export file and its manifest. Upload only when it says PASSED.
