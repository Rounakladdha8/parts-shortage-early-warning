# Data dictionary: raw data (`data/raw/`)

> **All data is SIMULATED.** It describes an invented battery pack assembly line.
> Suppliers, people and email domains are fictional (`.example` domains are reserved and cannot be real).

**Period:** 180 days, 2026-01-05 (Mon) to 2026-07-03. The line runs Monday to Saturday with two shifts (A, B).
The normal plan is 120 packs a day (60 per shift).
**Extract time:** end of day 2026-07-03. Anything after that is unknown. Purchase orders placed in the
60 days before 2026-01-05 also appear in `shipments.csv`, because they are part of the order history.

**Answer key:** `answers/` holds what *really* happened. The pipeline and app must never read it.

Every raw file is stored as text, exactly as a plant system or a person typed it. Types below are the
*intended* type after cleaning. The "Known issues" sections list the kinds of problems you will find.
They are written the way a careful analyst would document a source, not as a list of every bad row.

---

## parts.csv: one row per part (bill of materials for one pack)

| column | intended type | meaning |
|---|---|---|
| part_id | text, `P###` | part number (the key) |
| name | text | part description |
| supplier_id | text, `S##` | the part's supplier |
| unit_cost | decimal, USD | cost of one piece |
| qty_per_unit | integer | pieces used in one pack |
| lead_time_days | integer | days from order to promised delivery |
| safety_stock | integer, pieces | buffer the plant tries to keep on hand |
| order_multiple | integer, pieces | orders are placed in multiples of this (pallet or box size) |
| single_source | boolean | TRUE = no approved second supplier |

**Known issues:** stray spaces and inconsistent capitalization in `name`; a missing `unit_cost`; a number
stored with text (`"9 days"`); one part listed twice with a slightly different name; `single_source`
written as Y/yes/TRUE/N/no/FALSE.

## suppliers.csv

| column | intended type | meaning |
|---|---|---|
| supplier_id | text, `S##` | key |
| name | text | supplier name (fictional) |
| region | text | Asia / Europe / North America |
| on_time_rate | decimal 0-1 | on-time delivery rate **from the supplier scorecard** (may not match real behavior) |

**Known issues:** rates written as `0.95` or `95%`; region capitalization; a missing region; one
supplier repeated with id `s06 ` (lowercase, trailing space).

## shipments.csv: one row per purchase order (PO)

| column | intended type | meaning |
|---|---|---|
| po_id | text, `PO-#####` | key |
| part_id | text | part ordered |
| order_date | date | day the PO was placed |
| promised_date | date | supplier's **original** promised delivery date (not updated by later emails) |
| actual_date | date | day it arrived; blank if still open at extract time |
| qty_ordered | integer | pieces ordered |
| qty_received | integer | pieces delivered (can be less than ordered: short shipment) |
| qty_rejected | integer | pieces rejected at incoming inspection (not usable) |
| carrier | text | freight company (fictional) |
| status | text | Received / Open / In Transit / Partial / Closed, written in several ways |

**Usable stock from a PO = qty_received - qty_rejected.**
**Known issues:** `part_id` typed as `P004`, `P-004`, `p004`, `" P004 "` or a part name; dates in ISO
(`2026-03-04`), US (`03/04/2026`), `04-Mar-2026`, `2026/03/04`, and **European `04.03.2026` (day first)**
for European suppliers; quantities like `1,200` or `1200 pcs`; blank carrier or blank rejected
(blank rejected means 0); exact duplicate rows; a few impossible rows (negative quantity, received before
ordered, unknown part, "Received" with no date, a quantity ×10 typo).

## inventory_counts.csv: system stock snapshots and physical cycle counts

Two kinds of rows share this file:
* **Daily snapshot** (`counter_id` = `AUTO` or blank, `counted_qty` blank): the inventory **system's**
  quantity at about 23:50 each day, per location.
* **Cycle count** (`counter_id` = `C##`, `counted_qty` filled): a person physically counted the location.
  Done about every 14 days per part, plus the day after a part ran short. A gap between `counted_qty` and
  `system_qty` is corrected in the system **2-5 days later**, after approval.

| column | intended type | meaning |
|---|---|---|
| timestamp | datetime | when the scan or count happened |
| part_id | text | part |
| location | text | `WH-MAIN` (warehouse) or `LINESIDE-1` (bins at the line, about 1 day of use) |
| system_qty | integer | what the system believes is at that location |
| counted_qty | integer | what the counter found (counts only) |
| counter_id | text | who counted (`C01`-`C08`), `AUTO` for snapshots |

**Total stock of a part = WH-MAIN + LINESIDE-1.**
**Known issues:** three timestamp formats (`2026-01-05 23:51:07`, `2026-01-05T23:51:07`,
`01/05/2026 11:51 PM`); location written as `WH MAIN`, `Warehouse`, `Line Side 1`, `LS1`; part id formats;
**duplicate scans** (the same scan sent twice); missing `system_qty`; `99999` typos; a negative count;
`system_qty` can legitimately be negative (the system can believe it used more than it had).

## production.csv: one row per shift

| column | intended type | meaning |
|---|---|---|
| date | date | production day |
| shift | text | A or B (also typed `a`, `Shift A`, `1`=A, `2`=B) |
| planned_units | integer | packs planned for the shift |
| built_units | integer | good packs built |
| downtime_min | integer | minutes lost (equipment + waiting for material); blank means 0 |
| scrap_qty | integer | **packs** scrapped at end-of-line test |
| stop_reason | text | main reason for downtime, e.g. `Material shortage - LV harness`, `Conveyor jam`; blank/`None`/`-` = none |

**Known issues:** mixed date formats; shift spelling; part names inside `stop_reason` vary; missing
`built_units`; exact duplicate rows; two shifts entered twice where the **later row is the correction**;
one `built_units` typo far above plan.

## plan_changes.csv: one row per (change, affected day)

| column | intended type | meaning |
|---|---|---|
| change_date | date | day the planner entered the change |
| affected_date | date | production day whose plan changed |
| old_units | integer | daily plan before the change |
| new_units | integer | daily plan after the change |
| reason | text | why (blank sometimes) |

**Known issues:** mixed date formats, duplicate rows, missing reasons. Plan changes are **not** fed to
the plant's ordering rule, which only looks at the last 14 days of usage.

## supplier_emails.txt: free text

Emails separated by a line of `=` signs. Each has `Message-ID`, `Date`, `From`, `To`, `Subject`, a body
and a signature with the supplier name. Kinds: delivery delays, early deliveries, confirmations,
invoices, holiday notices, price letters.

**Known issues:** three header date formats; dates in the body written the way the sender's region writes
them, **sometimes without a year** (`March 3`, `03.03.`); some emails name the PO, some only the part
(by a nickname); some replies quote an older email containing the **old** date; a supplier's "new date"
can still turn out to be optimistic.

## shift_notes.txt: free text

One note per shift (about 1 in 10 shifts has none). Header line: `[N-####] <date> | Shift <A/B> | <supervisor>`,
then the note text. Notes mention downtime, shortages, scrap at a station, packs failing the end-of-line
test, missing pallets, plan heads-ups, and bins that "look low". **Notes are opinions:** some
"looks low" remarks are false alarms.

**Known issues:** three date formats in headers; part names written many ways.

---

## The plant's own ordering rule (context, not a data file)

Every working day, for each part: *position* = system stock + open PO quantity. If position ≤
average daily usage (last 14 days) × lead time + safety stock, the plant orders enough to cover about
14 more days, rounded up to the order multiple. This rule uses the **system** quantity, so it is blind
to stock that is missing but still on the books, and it only reacts to plan increases after usage
has already gone up.
