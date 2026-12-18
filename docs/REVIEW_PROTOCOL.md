# Review protocol (draft for Shuo to edit)

This page says who reviews a unit and what counts as accepted. `review_protocol.json` at the
repository root holds the same rule. The exporter and the pre-upload check read that file, so
the two files must agree. Change both in the same pull request.

## Who reviews

- Shuo and Panos review every unit that goes into an upload, each on their own sheet.
- The first pass is blind: no checks and no confidence on the sheet.
- A reviewer opens every page on the row and writes yes or no in `url_checked`.
  A parent link with its own saved page has its own `url_checked` column.
- To remove a wrong parent, a reviewer writes `none` in `fix_parent_<k>` and the reason in `notes`.

## What counts as accepted

1. Only a verdict on the unit's current version counts. A unit that changes gets a new
   version and needs new verdicts.
2. Both Shuo and Panos accept the unit (`required_accepts`: 2). The latest blind verdict of
   each reviewer is the one that counts.
3. An accept counts only when every page on the row has `url_checked` yes.
4. A reject or a fix from either reviewer blocks the unit. A fix makes a new version, which
   needs two new accepts.
5. Only expert verdicts count. A Prolific worker can block a unit, but never accepts one.

## Disagreements

1. Run `python -m wikidata_discover.review compare HIERARCHY.json --reviewers shuo panos --sheets`.
2. Meet and talk about each unit in `disagreements.csv`.
3. Each reviewer who changes a verdict fills the unit again on `settle_<name>.xlsx` and
   loads it. Write "settled" and the reason in `notes`.
4. The agreement numbers use each reviewer's first blind verdict, so a settled verdict does
   not change them.

## Before an upload

Run the pre-upload check on the export file and its manifest. Upload only when it says PASSED.
