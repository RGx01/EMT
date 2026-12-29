# EMT v5 — Predbat's plan on the charts

29 Dec 2026. The user: "could we use predbats plan to plot data right of the now line on charts? It would effect running
total lines etc, we could show outlines of bars or hatched bars to indicate predicted etc". First: the battery and Live
Power cards. Later, to be discussed: a day's bars on Billing and Usage Stats.

## 1. What Predbat gives

Read off a real one, 29 Dec 2026; its documentation leaves units and layout open. Entities, each with a `results`
attribute of {ISO time with offset: value} on a 5-minute grid, from the plan's own time to the end of its horizon:

| Entity | Values |
|---|---|
| `predbat.soc_kw_best` | the charge in kWh; `soc_max` is the battery's size |
| `predbat.best_import_energy`, `predbat.best_export_energy` | running totals in kWh since midnight, which do not start again at the next midnight |

A value equal to those either side is left out, so a level stretch has its two ends alone and is drawn straight between
them. Predbat's licence is for personal use: nothing here is taken from its code.

Not known: whether a car's planned charging is in the import. No car was planned when it was read.

## 2. Settled

- **For display alone.** Never stored, never in a figure that prices, settles or splits.
- **What was measured stays apart.** The figure since midnight is the meter's; the planned end of the day is beside it,
  after an arrow and with an "≈".
- **The two lines meet.** Predbat's day so far differs a little from the meter's, so the plan's increases are added to the
  meter's own total. The charge is drawn as planned, from the sensor's value now.
- **"Plan" moves nothing but the plan** (the user, on seeing b8: "the card scales jump around when plan view is toggled and
  when it is turned on yesterdays data is no longer shown"). b8 stopped yesterday's line at now, and dropped its figure
  on a narrow card, to make room. Now yesterday's is always there, the scale allows for the plan shown or not, and the
  end-of-day figure is left out where it would take another line.
- **The battery's energy** (kWh) is the rises and falls of its planned charge. Predbat's battery power would say it too,
  but the direction of its sign is not documented. The battery's losses make it a few per cent low. Not drawn on a
  battery with no power sensor, whose line is its grid charging alone.
- **One battery.** Predbat's charge is for all the batteries together, so with two or more it is on none of them.
- **Nothing to set up.** Found by its usual entity names, looked for every half-hour; **Plan** on a card hides it on both
  (`overview_hide_plan`). A Predbat given another prefix is not found.
- **A stopped Predbat** leaves its last plan in Home Assistant: one over 30 minutes old is not drawn.

## 3. Open: a day's bars

Hatched or outlined bars for the half-hours to come. To decide: import and export alone, or cost as well; whose prices;
and what the day's totals, table and PDF show. Not built.
