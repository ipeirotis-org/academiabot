# First Wikidata edits (2026-12-30)

Each person has a separate set of statements: `panos`, `anya`, and `shuo`. No item is in
two sets, so two people never edit the same item. Each set has 54 or more lines, so it gives
50 or more edits even when you add every line by hand.

Each line was checked on 2026-12-30:

- The statement is not on Wikidata yet.
- The reference page loads and names the unit. The page is on the university's own website.
- For most lines, Wikidata already says that the unit is "part of" (P361) the same parent.
  The new "parent organization" (P749) link is the main link of our data model.

## Files

- `<name>.qs`: the QuickStatements commands. One line is one statement.
- `<name>.csv`: the same lines, with a link to each item, the reference page, and the reason.

## Steps

1. Open your CSV file. For each line, open the item link and the reference page.
2. Check that the page names the unit and its parent. Write "ok" in the `done` column.
3. Remove from the `.qs` file every line that you did not mark "ok".
4. Log in to Wikidata with your own account.
5. Open QuickStatements (quickstatements.toolforge.org) and log in with your Wikidata account.
6. Select "New batch", paste the `.qs` file, and select "Import V1 commands".
7. Select "Run". Keep the browser tab open until the batch ends.
8. Count your edits on Special:Contributions with your user name.

If QuickStatements refuses to run for a new account, add the lines by hand:

1. Open the item link from the CSV.
2. Select "add statement", then type "parent organization" and the value QID.
3. Select "add reference". Add "reference URL" with the page, and "retrieved" with the date.
4. Select "publish". Each saved statement is one edit.

Wikidata makes an account autoconfirmed when it has 50 edits and is at least 4 days old.

## Warning

Do not add a line that you did not check. We never remove or merge items. If a line looks
wrong, write "no" and the reason in the `done` column, and leave it out.
