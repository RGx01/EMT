# Tariffs: what each tariff cost and paid, month by month

*Design — 10 Dec 2026, decided with the user the same day. A Usage Stats view beside Flow and Running
total. First built the same day as a stepped line of each stretch's net a day (#323); revised the same
day to months (§2a), and rebuilt the same day (#325); then the order named Date | Month, a p/kWh measure,
eras and the table's alignment (§2b).*

## 1. Why

The user, 10 Dec 2026:

> I'd like a tariff time line (including the price changes within) that shows the import/export costs
> for both price changes and total and net on the tariff. This may be a little complex because net costs
> have crossover times.

Usage Stats already knows each tariff and the stretches between its price changes: Span's picker
lists them (`barSpans`), and its Tariffs overlay draws them along the bars (`barTariffPlugin`). Picking
one Span at a time shows its figures; nothing shows them **side by side**, so "was the fixed tariff
cheaper than the variable one before it?" means picking spans and remembering numbers.

## 2. Decided (10 Dec 2026, the user: "go with your preferences")

- **A view of its own, *Tariffs***, beside Devices, Solar yield, Rate brackets, Flow and Running total —
  not a table under Span.
- **Net is the bill's:** import + standing charge − export credit.
- **Compared by the day:** the chart shows **£ per day**; totals are in the table. Months, and the
  stretches in the table, differ in length, so their totals cannot be compared by eye.

## 2a. Revised: months, not stretches (10 Dec 2026)

The first build (#323) drew one step per stretch: that stretch's average net a day. Seen on a real
history of 1,284 days (the user: "I'm trying to work out how the chart helps the user because there's
nothing to compare to — would the chart be more useful if it was divided or stacked seasonally?"), it
said little:

- **Between tariffs it showed the seasons.** The green dips were summers, when solar export is large; they
  said little about the export tariff paying them. Each tariff ran through different months, so no two
  steps were like for like.
- **Within a tariff it hid them.** A tariff held ten months was one flat step, a summer and a winter
  averaged together.

So the chart is now **months** (§3), with a **Month** order laying the years over one another (§4).
The table keeps the tariffs and their stretches (§6): it is where a tariff's own totals are read. The
stepped line is rejected for the reasons above.

**What this still is not:** a like-for-like comparison of tariffs. Even month over month, the figures mix
the tariff with changes in the household — a battery, a car, a heat pump. Only pricing the same
half-hours on each tariff answers "was this tariff better?"; that is the ROADMAP's *comparing eras*, with
its own design to come, and Agile needs Octopus's past rates fetched for it (sparingly).

## 2b. Seen in use (10 Dec 2026)

The user, on #325: the table's figures did not sit under their left-aligned headers; the toggle should read
as the bars' own order, *Date | Month*; the Date view wants a grid line at each month and the eras marked,
and could be cut to one era; and "it would also make sense to view net price per kWh". Decided:

- **Date | Month** replaces *Along the tariffs | Same months* (§3, §4).
- **A measure: £ a day | p/kWh** (§3a).
- **Eras**: the bars' markers on Date, under Usage Stats' own *Eras* box; and the view cut to one era by
  Span, as on the other charts (§3b; #326 first gave it a box of its own).
- **Every column of the table left-aligned**, so the figures sit under their headers (§6).

## 3. The chart: Date, the months along the tariffs

```
           Mar 2025        Oct 2025           Mar 2026     Aug 2026      Dec
Import  │ Intelligent Go ┊ (price chg) ┊      │ IOG fixed ┊      │ IOG-SMB fixed │
Export  │ Outgoing Fixed 15p              │ Outgoing Agile ──────────────────────│
£/day   │ ▆ ▆ ▅ ▃ ▂ ▁ ▁ ▂ ▃▃ ▅ ▆ ▆ ▅ ▃ ▂ ▁ ▁ ▁ ▂ ▃ ▅ ▆ ▆ ▅ ▃ ▂ ▁ ▁ ▂ ▃ ▅ │  ← stacked bars, net a dot
```

All of history on one time axis — a day axis, so the lanes and the bars line up:

- **Two lanes above the plot: Import and Export**, as #323 draws them. One band per agreement, its width
  the dates it ran, a thin divider at each price change inside it (`barTariffChangeDays`; a VAT-only
  change labelled VAT — `barTariffVatOnly`). **Agile and Tracker**, whose prices move by the half-hour or
  the day (`barTariffPricesMove`), have **no dividers and no stretches** (§6) — the rule the tariff dots
  already follow. #323 missed it: a Tracker tariff would make a stretch a day.
- **Under them, a bar per month**, stacked in £ a day: import and standing charge up, export credit down,
  and **net** as a marker on each bar. Above zero costs, below zero earns.
- **A month that straddles a boundary is split at it.** A bar is a month's piece within one segment
  (§5), its width its days, so every bar lies under exactly one band in each lane. A switch on the 26th
  makes a wide bar and a narrow one.
- **A grid line at each month's start**, a stronger one at each year's; a label every month, three, six or
  twelve, by how many show.
- **The eras**, where the *Eras* box is ticked and there are eras: the bars' own markers (`barErasPlugin`),
  a dashed line at each start and its icon, on this view's day axis.
- **The zoom** — the bar views' (`barZoom`): drag its ends to zoom, its middle to pan. It narrows the
  bars and the lanes together; the table keeps every row.
- **Hover a band** for the tariff's name, dates and the prices in force where the pointer is — the
  overlay's own hover (`barTariffShow`). **Hover a bar** for that month's figures and the tariffs it was
  on.
- **The table follows the hover** (#315's pattern): hovering a bar lights and scrolls to the rows that
  hold it, in both lanes — the tariff and the stretch. Hovering a band lights that tariff's rows.
- **Click a band, a bar or a table row** to open that tariff or stretch in Span (`barSetSpan` with its
  id), where the bars, Flow and the rest show it day by day. A bar opens the import stretch it lies in.

## 3a. The measure: £ a day | p/kWh

- **£ a day**: each figure ÷ the days with data.
- **p/kWh**: import £, standing charge and export credit each ÷ the **kWh imported** in the same days, in
  pence, so the three still stack to the net: what each kWh taken from the grid cost once export is taken
  off. One denominator for all three is what lets them stack; the import and export rates themselves
  (import £ ÷ import kWh, export £ ÷ export kWh) are in the hover. A bar or month with under
  `BAR_TRF_MIN_KWH` (0.5 kWh) imported has none: a price a kWh of nothing says nothing.
- The table's last column follows it: *Net a day* or *Net p/kWh*. Remembered.

## 3b. An era: Span

- **Period | Span, as every other chart has them** (the user, 10 Dec 2026: #326's era box of its own "seems to
  be in the wrong place"). *Period* is all of history; *Span* cuts the view to the span picked in the row
  below — an era, a tariff, or a stretch of one — the same picker, and the same choice, as the other views.
- The days are cut to the span's dates (its end exclusive), and each tariff to its start — a tariff keeps its
  own id, so a click still opens it in Span. Each lane then sums to the span's total (§5).

## 4. Month, the years over one another

*Removed, 11 Dec 2026 (the user): Compare's Years draws the same lines, for any span and measure, with every change at
home marked and not the tariffs' alone (`EMT-v5_compare_design.md` §4). Date is the view; its switch went too.*

The order on the view, *Date* | *Month*, as the bars name theirs:

- **January to December across the bottom, one line per year**, each month's net in the measure shown — the year
  colours of Running total's Year by year, so the same year is the same colour in both.
- **A dot where a tariff started**, on its year's line at that month, as Year by year marks them
  (`barAccTariffDays`, with its Agile/Tracker rule); hover it for the tariff.
- **Hover a month's point** for that month's figures and its tariffs; the table follows it as in §3.
- **No lanes** — there is no single time axis for them — and **no zoom**.
- June 2024 sits over June 2025: a change between the lines at the same month is the tariff, the
  weather, or the household (§2a); the dots say where a tariff changed.
- A month split by a switch is one point here — its net over all its days — and its hover lists both
  tariffs.

## 5. The crossover

Import and export tariffs change on different dates. Every figure is worked out **over its own row's
dates**, and nothing is shared out between rows:

- **Segments.** Every boundary in either lane — an agreement's start or end, a price change — cuts the
  timeline, and so does every month's start. Inside a segment exactly one import stretch and one export
  stretch (or none) apply; each bar of §3 is one segment.
- **An import tariff's row** (and each of its stretches) shows its own import kWh and £ and standing
  charge, and the **export earned on the same dates**, whichever export tariff paid it; its net is
  import + standing − that export. When more than one export tariff ran in those dates, the row says so
  ("export across Outgoing Fixed and Outgoing Agile").
- **An export tariff's row** is the mirror: its own export kWh and credit, and the import and standing
  charge over its dates; its net the same sum.
- **A day is wholly on one stretch of each lane** — agreements are dated by local day (§7) — so no day is
  split by estimate.

Rows never overlap within a lane, so each lane's rows add up to the grand total over the days it covers.
Days no agreement covers make a lane row of their own ("No tariff held"), so every lane adds up to the
same grand total, and so do the bars.

## 6. The table

Below the chart, nested — each tariff, then its stretches, open by default, newest first, import then
export:

| Tariff / stretch | Dates | Days | Import kWh | Import £ | p/kWh | Standing £ | Export kWh | Export £ | Net £ | Net £/day |
|---|---|---|---|---|---|---|---|---|---|---|

- **It fits the width** (the user, 10 Dec 2026: #323's table scrolled sideways on a laptop, with dead
  space between the dates and the days): the tariff column wraps to up to three lines, the dates to two
  (from, then → to), and **every column is left-aligned**, so the figures sit under their headers (§2b). A
  phone may still scroll sideways.
- **p/kWh** is import £ ÷ import kWh: the stretch's average, what Agile and Tracker need in place of their
  prices.
- **Agile and Tracker** have one row each and no stretches (§3).
- **Days** are days with data in the row's dates (the running tariff to today). Where that is fewer than
  the calendar days, the row says how many are missing; £/day divides by days with data.
- **Totals**: the grand total, in the table's sticky header as the other views have it (every lane sums
  to it, §5).
- **Copy to clipboard** and the PDF take the table as for the other views.

## 7. The data, and what it is not

- **No new server work.** The day rows Usage Stats already holds for all of history (`EMTDayRows`:
  `imp_kwh`, `imp_cost`, `exp_kwh`, `exp_cost`, `standing`) and the agreements with their price periods
  (`/api/tariff-agreements`: `direction`, `name`, `from`, `to` as local dates, `prices`) are everything it
  reads. The segments, months and rows are pure functions of the two, so they are tested under node.
- **Standing** is each day row's own `standing`, as the bill counts it — not `barStandingVal`, which follows
  *Inc. standing charge*: the view ignores that switch, since net is decided as the bill's (§2).
- **The EV Split switch** does not touch it: these are the whole meter's figures.
- **Not carbon.** Tariffs are priced in £; CO₂ by tariff is a later question.
- **An agreement is dated by local day**, as `/api/tariff-agreements` gives it. Agreements normally start
  at local midnight; one that started mid-day would put that whole day on the tariff it started.

## 8. Edges

- **The running tariff** ends at today and is marked *running*; today is a partial day, and so is the
  month's bar.
- **Before EMT's data starts**, an agreement's band is hatched, its row counts no days, and there are no
  bars.
- **No export tariff** at all: the Export lane is not drawn; the export columns and the bars still show
  what the meter exported and any credit stored for it.
- **A tariff Octopus lists twice** (a renewal with the same code) is two bands, as the agreements are.
- **A phone**: the lanes and bars keep the full width; the hover is a tap, and the table does not scroll
  vertically there (its wrap is not a scroll box), as for the other views.

## 9. PRs

1. The design (#321), and this revision.
2. The first view (#323): lanes, a stepped line by stretch, the table, the hover on the lanes and the
   click to Span.
3. The view by month: the segment and month functions (with node tests, including that each lane and the
   bars sum to the grand total over a crossover, and that a Tracker tariff makes no stretches), the
   chart along the tariffs with the zoom, Same months, the table's width and the hover that scrolls it;
   the help page (#325).
4. Date | Month, the p/kWh measure, the eras' markers and picker, the month grid and the table's alignment
   (§2b) (#326); then Span in place of #326's era box. For 2026.12.6b1, with #322.

## 10. Open

Nothing.
