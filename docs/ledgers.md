# Handwritten ledgers (Phase 7, steps 3 and 4)

Spec section 7 "Handwriting" and FR-18: keep the source image, link every value to the spot it
came from, flag what can't be read, reconcile totals, and never invent a value.

## Reading a page (step 3)

`backend/apps/ledgers/`. `POST /api/workspaces/<id>/ledgers/` takes a photo (JPEG, PNG or
WebP, up to `LEDGER_UPLOAD_MAX_BYTES`, 15 MB) and, optionally, the table its rows are for.

1. **The photo** is turned upright (from the camera's orientation tag), shrunk to at most
   `LEDGER_IMAGE_MAX_SIDE` (2400) pixels on its longest side and kept as JPEG. That is the
   picture the AI reads and the person checks against, so the spots match.
2. **First reading** (`ledger_read`, the proposal model): the columns, every row's cells as
   written (`text`) and as meant (`value`), each cell's spot on the photo (`box`, 0–1000),
   how sure the AI is, which table the rows are for and which field each column fills, and
   any totals written on the page. The AI sees the photo and the workspace's structure,
   never its records.
3. **Second reading** (`ledger_check`, the QA model, `LEDGER_SECOND_READING`): the same
   page, for the same column headings, read independently.
4. **Code checks** (`reading.py`):
   - illegible cell: no value, flagged;
   - unsure (below 0.8): flagged;
   - numbers: code reads the number from what's written (45,000 · ₦45,000.00 · 45000/= ·
     4.5k); a different AI value, or nothing readable as a number, is flagged;
   - dates: a day (or month) not in what's written is flagged; no year written is noted;
   - choices: a label becomes its key; something that isn't a choice is flagged;
   - the two readings: rows are matched up, and every cell they disagree on is flagged with
     the other reading kept; a row only one reading saw is added and flagged;
   - totals: each total written on the page is compared with its column's sum; one that
     doesn't add up (or can't be checked) marks the whole column.

The page then waits for a person to check it (step 4). Nothing is saved as records before.

`GET .../ledgers/` lists pages, `GET .../ledgers/<page>/` gives the reading,
`GET .../ledgers/<page>/image/` the photo. Only owners and admins add and check pages, as
with spreadsheet imports (spec s.5).

## Photos added together: two reviews

Photos added in one go (several pictures, or a folder) are one batch (`LedgerPage.batch`).
A photo import has two reviews:

1. **The photo review** (`/imports/photos/<batch>`, API `GET/PATCH .../ledgers/batches/<batch>/`):
   one page for the whole batch, with a strip of every photo and only what was flagged
   (unreadable, unsure, not what's written, the two readings differ, a total that doesn't
   add up, a row only one reading saw), each shown magnified on its photo. Clean pages ask
   nothing. After setup it also shows the table and the field each column fills, as the AI
   chose them, to change if wrong.
2. **The data review**: `POST .../batches/<batch>/continue/` combines pages with the same
   columns into one CSV: during setup a setup file, read by the design and reviewed on the
   setup review page; after setup one import of the chosen table, reviewed on the import
   screen (links, new records, duplicates, missing values).

What the data review catches on photo data is what it catches on a spreadsheet: values that
don't fit, unknown choices, names that don't match, duplicates, dates read two ways and
worked-out numbers that don't add up. A plausible misread that both readings agree on, with
no written total over it, is caught by neither: `run_ledger_eval` measures how often.

## Checking a single page (step 4)

Imports > **Add ledger photos** takes one photo or several (or **Add a folder**), one page
per photo, up to 30 at a time; files that aren't JPEG, PNG or WebP are skipped. One photo
opens its check screen; several are read in turn and listed to check one by one. The check
screen shows the photo on one side, what was read on the other. Picking a cell draws a
box round the spot on the photo it was read from.

- Flagged cells are highlighted with the reason and the other reading. Typing a new value
  or pressing **Looks right** marks the cell checked. A value typed is checked like the
  reading was (a number must be a number, a date a date, a choice one of the choices).
- Rows can be removed or added; the table and each column's field can be changed (or a
  column left out). Two columns can't go to the same field.
- Totals written on the page are shown with whether the rows add up. They are worked out
  again after every change.
- **Continue to import** is blocked until no flagged cell is left and a table is chosen.
  It turns the page into a normal import (a CSV built from the checked values, with choice
  labels), so the rows go through the same import screen as a spreadsheet: links matched,
  new linked records, duplicates and missing required values shown, and nothing saved
  until **Import** is pressed. The page then shows "Sent to import" with a link to it.

`PATCH .../ledgers/<page>/` takes `cells` [{row, column, value}], `remove_rows`, `add_row`,
`table` and `columns` {column: field}; `POST .../ledgers/<page>/import/` makes the import.

## A ledger photo during setup

A business that keeps its records on paper can start from a ledger photo. Step 3 of setup
("Add your records") has **Photo of a paper ledger** (several photos or a folder at once, as on Imports): each page is read the same way, with no
tables to match, so the reading also says whether each column holds numbers, dates or text
(`read_kind`), and cells are checked as that kind (a number column still flags "12k" read as
1200). The owner checks the page on the same screen, without the table and field choices,
and **Use for setup** turns it into a CSV setup file (`LedgerPage.source_file`). The design
then reads it like a spreadsheet, and its rows are imported when the workspace starts.
Pages not yet checked are listed on the setup step with a **Check it** link.

## Accuracy check (exit gate)

`python manage.py run_ledger_eval <folder> --save` reads every photo in the folder with the
live AI and scores it against a CSV with the same name (`page1.jpg` + `page1.csv`). The CSV's
header is `Heading:kind` per column (kind is `number`, `date` or `text`), then one row per
ledger row, numbers plain and dates as YYYY-MM-DD, in the page's column order.

Gate: at least 95% of cells right, and no wrong cell left unflagged (a wrong cell must be
flagged, or sit in a column whose written total doesn't add up). It also counts right cells
that were flagged anyway, because each one costs the owner a look.

While the Gemini key is on the free tier, use pages written for testing, not real
customers' ledgers: Google may use free-tier inputs.
