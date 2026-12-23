# Suggestions (Phase 6, spec section 19)

Syntropy suggests changes; the owner approves them. Nothing changes until then.

## How a change is made

Every suggestion is a change proposal (`apps/changes`) holding typed operations:
add a field, choice, table or link; turn a text field into a list of choices or a link; set
values; merge records entered twice. Before approval the owner sees an impact preview
(what changes, which forms and reports are touched, how many records are written, examples
before and after). Approving publishes a new structure version and writes the records in one
transaction; if anything fails, nothing is kept. Undo takes the change back out and is refused,
with the reason, once something depends on it (a report using a new field, records using a new
choice or link). Values someone edited after the change are left as edited.

Owners approve and undo; owners and admins can decline or put off ("Later" brings it back
after 7 days). Every outcome is in Activity under Structure changes.

## Where suggestions come from

Each night at 01:15 UTC ("Nightly suggestions"), and when someone presses "Check my data now":

| Check | Suggestion |
| --- | --- |
| Same name and details entered twice | Merge the records (links move to the kept one) |
| One choice spelled several ways | Use the most common spelling |
| Text field used like a short list (2 to 12 values, 20+ records) | Make it a list of choices |
| Text field holding another table's record names (80%+ match) | Make it a link; missing names are added when that table needs nothing else |
| Notes that keep saying "Label: value" | A new field, filled from the notes |
| Text that is only counts of a few kinds ("5 ripe 5 unripe", "2 large, 1 small"), each kind in 3+ records | A number field per kind, filled from those values ("all ripe" is the record's whole quantity); the text stays, records that don't say are left empty. Setup does this itself (spec s.7); this catches text typed in later |
| Phrases that recur in notes (AI, weekly) | A new yes/no or number field, checked against the records first |
| A text or choice field that is the same on every record linking to the same record (3+ linked records with 2+ each, 10+ values, none without a link) | Move it to the linked table (Phase 7) |

| A table with records that no report reads | One report that fits it (money by month, by what it links to, or a count by a list of choices) |
| A list of choices no report groups by | A count by it |
| An Ask question asked on 3+ different days in 60 days | Save it as a report; its date range becomes the report's period |

Answered Ask questions are kept 90 days for this (question text and its query only).

Missing values, odd numbers, dates and codes, repeated names and Needs check records are shown
on the Data quality tab, linked to the records, because they need a person.

Turning text into choices or a link rewrites report filters on that field, and refuses (changing
nothing) if a report couldn't run afterwards. Undo restores the original text, spellings
included, and removes records it added that nothing links to.

The AI part sees table and field names and the recurring phrases with their counts, never whole
records (see data-governance.md). `ARRANGE_AI=false` turns it off.

## Restructuring (Phase 7)

Tables settings > **Change structure** (owners and admins) proposes five changes that go
beyond adding. Each becomes a suggestion with the usual preview, waits for the owner's
approval, is in Activity, and can be undone (`apps/changes/restructure.py`).

| Change | What happens to the records | Refused when |
| --- | --- | --- |
| Rename a table or field | Nothing: IDs stay, so forms, reports and links keep working | The name is taken |
| Retire a field | Its values leave the records and are kept with the change | It names each record, or a report, rule or link uses it |
| Change a type (text to number, money, date or yes/no; numbers to text or each other; dates, yes/no and choices to text) | Every value is converted; report filters on it are rewritten | Any value can't convert (shown with examples; nothing is rounded or guessed), values would clash on a unique field, or other fields are worked out from it |
| Move fields to a linked table | Each linked record gets the value its records share; the source records no longer hold them | Records of the same linked record disagree, a record has a value but no link, or a report or rule uses them |
| Split fields into a new table | One new record per name (written several ways: the most common spelling), each source record linked to its one | Records of the same name disagree, or a record has values but no name |

Dates like 3/12/2026 are read in the order the values themselves show (a 25/11 means day
first); when values disagree the change is refused, and when none tells, day first.

A restructuring is proposed on its own, never with other operations. Undo puts the
structure from before back, then the values, and needs the structure unchanged since (undo
later changes first). It is refused when something has come to depend on the change:
records added to or edited in a split-off table, moved values changed since, a report
using a moved field, or a value typed since that can't go back to the old type.

`POST /api/workspaces/<id>/changes/` with `{"operation": {...}}` proposes one.
