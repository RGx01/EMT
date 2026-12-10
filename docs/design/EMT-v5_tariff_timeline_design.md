# Tariffs: a timeline of what each tariff cost and paid

*Design — 10 Dec 2026, decided with the user the same day, and built the same day. A Usage Stats view
beside Flow and Running total.*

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
- **Compared by the day:** the chart's line is net **£ per day**; totals are in the table. Stretches
  differ in length, so their totals cannot be compared by eye.

## 3. What it shows

```
           Mar 2025        Oct 2025           Mar 2026     Aug 2026      Dec
Import  │ Intelligent Go ┊ (price chg) ┊      │ IOG fixed ┊      │ IOG-SMB fixed │
Export  │ Outgoing Fixed 15p              │ Outgoing Agile ──────────────────────│
Net/day │▁▁▂▂▂▃▃▃▂▂▁▁░░░░▁▁▂▂▃▃▃▃▂▂▁▁▁▁▂▂▃▃▂▂▁▁▁░░░▁▁▂▂▃▃│  ← stepped, £/day
```

All of history on one time axis (§5):

- **Two lanes above the plot: Import and Export.** One band per agreement, its width the dates it ran,
  a thin divider at each price change inside it (`barTariffChangeDays`; a VAT-only change is a divider
  too, labelled VAT, as Span labels it — `barTariffVatOnly`). Agile and Tracker, whose prices move by
  the half-hour or the day (`barTariffPricesMove`), have no dividers, as on the overlay.
- **Under them, net £ per day**, a stepped line that steps at every boundary in either lane (§4). Above
  zero costs, below zero earns.
- **Hover a band** for the tariff's name, dates and the prices in force where the pointer is — the
  overlay's own hover (`barTariffShow`). **Hover the line** for that segment's figures.
- **Click a band or a table row** to open that tariff or stretch in Span (`barSetSpan` with its id), where
  the bars, Flow and the rest show it day by day.

## 4. The crossover

Import and export tariffs change on different dates. Every figure is worked out **over its own row's
dates**, and nothing is shared out between rows:

- **Segments.** Every boundary in either lane — an agreement's start or end, a price change — cuts the
  timeline. Inside a segment exactly one import stretch and one export stretch (or none) apply, and the
  line's step is that segment's net ÷ its days with data.
- **An import tariff's row** (and each of its stretches) shows its own import kWh and £ and standing
  charge, and the **export earned on the same dates**, whichever export tariff paid it; its net is
  import + standing − that export. When more than one export tariff ran in those dates, the row says so
  ("export across Outgoing Fixed and Outgoing Agile").
- **An export tariff's row** is the mirror: its own export kWh and credit, and the import and standing
  charge over its dates; its net the same sum.
- **A day is wholly on one stretch of each lane** — agreements are dated by local day (§6) — so no day is
  split by estimate.

Rows never overlap within a lane, so each lane's rows add up to the grand total over the days it covers.
Days no agreement covers make a lane row of their own ("No tariff held"), so every lane adds up to the
same grand total. The crossover shows only as an export row's net not lining up with any one import
row, and its note says which it spans.

## 5. The table

Below the chart, nested — each tariff, then its stretches, open by default, newest first, import then
export:

| Tariff / stretch | From → to | Days | Import kWh | Import £ | p/kWh | Standing £ | Export kWh | Export £ | Net £ | Net £/day |
|---|---|---|---|---|---|---|---|---|---|---|

- **p/kWh** is import £ ÷ import kWh: the stretch's average, what Agile and Tracker need in place of their
  prices.
- **Days** are days with data in the row's dates (the running tariff to today). Where that is fewer than
  the calendar days, the row says how many are missing; £/day divides by days with data.
- **Totals**: each lane's own (equal to the grand total, §4), in the table's sticky header as the other
  views have it.
- **Copy to clipboard** and the PDF take the table as for the other views.
- **The table follows the hover** (#315): hovering a segment lights its rows in both lanes.

## 6. The data, and what it is not

- **No new server work.** The day rows Usage Stats already holds for all of history (`EMTDayRows`:
  `imp_kwh`, `imp_cost`, `exp_kwh`, `exp_cost`, `standing`) and the agreements with their price periods
  (`/api/tariff-agreements`: `direction`, `name`, `from`, `to` as local dates, `prices`) are everything it
  reads. The segments and rows are pure functions of the two, so they are tested under node.
- **Standing** is each day row's own `standing`, as the bill counts it — not `barStandingVal`, which follows
  *Inc. standing charge*: the view ignores that switch, since net is decided as the bill's (§2).
- **The EV Split switch** does not touch it: these are the whole meter's figures.
- **Not carbon.** Tariffs are priced in £; CO₂ by tariff is a later question.
- **An agreement is dated by local day**, as `/api/tariff-agreements` gives it. Agreements normally start
  at local midnight; one that started mid-day would put that whole day on the tariff it started.

## 7. Edges

- **The running tariff** ends at today and is marked *running*; today is a partial day.
- **Before EMT's data starts**, an agreement's band is hatched, its row counts no days.
- **No export tariff** at all: the Export lane is not drawn; the export columns still show what the meter
  exported and any credit stored for it.
- **A tariff Octopus lists twice** (a renewal with the same code) is two bands, as the agreements are.
- **A phone**: the lanes and line keep the full width, the table scrolls sideways.

## 8. PRs

1. This design.
2. The view: the segment and row functions (with node tests, including that each lane sums to the grand
   total over a crossover), the chart (a stepped line with the lanes drawn by a plugin, as the bars'
   tariff overlay is), the table, the hover and the click to Span, the PDF and copy; the help page.
   For 2026.12.6b1.

## 9. Open

Nothing.
