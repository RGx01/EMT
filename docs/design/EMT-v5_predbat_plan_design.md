# EMT v5 — Predbat's plan on the charts

29 Dec 2026. The user: "could we use predbats plan to plot data right of the now line on charts? It would effect running
total lines etc, we could show outlines of bars or hatched bars to indicate predicted etc". First: the battery and Live
Power cards; then Usage Stats' half-hours (§3).

## 1. What Predbat gives

Read off a real one, 29 Dec 2026; its documentation leaves units and layout open. Entities, each with a `results`
attribute of {ISO time with offset: value} on a 5-minute grid, from the plan's own time to the end of its horizon:

| Entity | Values |
|---|---|
| `predbat.soc_kw_best` | the charge in kWh; `soc_max` is the battery's size |
| `predbat.best_import_energy`, `predbat.best_export_energy` | running totals in kWh since midnight, which do not start again at the next midnight |

A value equal to those either side is left out, so a level stretch has its two ends alone and is drawn straight between
them. Predbat's licence is for personal use: nothing here is taken from its code.

A car's planned charging was not in the user's Predbat's import (29 Dec 2026), though Predbat can be set up to plan for a
car: §4.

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
- **As new as Predbat's own** (the user, on b8: "the plan needs to update at the same pace as predbat"). Home Assistant
  pushes each change; the live power's 5-second look carries a stamp, and a new one fetches the plan. With the Octopus
  Mini as the source that look is every minute.
- **Nothing to set up.** Found by its usual entity names; **Plan** on a card hides it on both
  (`overview_hide_plan`). A Predbat given another prefix is not found.
- **A stopped Predbat** leaves its last plan in Home Assistant: one over 30 minutes old is not drawn.

## 3. A day's half-hours (Usage Stats, HH; 29 Dec 2026)

The user: "shall we put the plan on the HH usage stats?" The first proposal was kWh alone, in one colour, as the import's
price depends on what is off-peak and Predbat's import has no devices. The user: "we can easily work out from predbat and
the TOU of any particular tariff the cost/category of the load type. the ones that aren't controlled by octopus or edf
fall into direct import."

- **By category.** The car is what the supplier has planned (§4). The battery is what its planned charge rises by while
  the home imports, a 5-minute step at a time, so charging from the panels is not counted. The rest is Direct import. Any
  other device, and a car or battery where there are several, is in Direct import.
- **At the tariff's prices** (`engine.planned_rates`): the clock's rate, or Agile's published one. On Intelligent a
  half-hour with a planned charge is off-peak whole, as EMT prices one under way; on the 6-hour cap, the planned charges
  are counted after the ones made, and past it the car is at peak. No price yet, no bar in cost; but
  nothing planned is £0 at any price, as Agile's prices stop at 23:00 in winter, an hour short of the day.
- **Hatched and outlined**, in each category's own colour, to midnight. The half-hour under way is one bar: what is counted
  (the car, then the battery, inside the meter's import) and what is planned for the rest of it.
- **The Running total** carries on dashed, over the half-hour under way.
- **In the table**, each figure marked ≈. Totals stay what was used; a **With plan** row under them adds the plan, and says to
  when where prices run out. The PDF and the copy are the chart and table as on screen.
- b12 had neither the half-hour under way nor the table. The user, the same day: "the current block is not showing the
  prediction and also predictions/plan not showing in the data table".
- **Tomorrow** (the user, the same day: "can we add a tomorrow button when plan is on?"): the HH view goes one day past
  today while Plan is on and has something for it. All of it is planned, so the table has a **Planned** row and no
  Totals. The standing charge is known ahead and is in it. The Running total starts again at midnight. Past the end of
  the plan is a dash, not a nought. Turning Plan off, or another view, goes back to today.
- **Without Predbat**, the car's charging alone, and no line: it is not the home's.
- **Not on Billing's day charts**, beside the bill card. Not asked for.

## 4. The car (29 Dec 2026)

The user, on b8: "the EVSE card needs a plan if bottlecapdave is installed. I noticed the main meter does not include the
car charge plan".

- **EMT's own record of Octopus's plan first** (`_build_upcoming_dispatches`, asked for every 5 minutes): it has each
  half-hour's kWh, and needs no other integration. BottlecapDave's dispatching sensor is for a home where EMT has none.
  Its documentation gives a planned charge's times and no energy, so without one it is the charger's power for all of
  them, which can be more than the car takes.
- **Level to midnight with nothing more planned today** (the user, on b9, with a charge planned for 05:00: no line read as
  no plan). Only where EMT would know of a charge: on Intelligent and connected, or with BottlecapDave's sensor.
- **On the import as well**, unless Predbat has it: the car is in Predbat's plan where, over the car's windows, its house
  load rises by 80% of the car's energy, or its import less what the battery takes does. Judged by the figures, as
  Predbat's settings for a car are many. A home using most of a car's power at the time could be taken for one with the
  car in it, and the car is then left out.
- **No Predbat, no plan on the import**: the car alone would read as the whole home's.
- **One car.** Octopus's plan does not say whose it is, so with two it is on the import alone.

## 5. The Agile cards (29 Dec 2026)

The user: "can we do something with the agile cards to show power at a greater frequency (same as the power cards)?
possibly even the plan?"

- **The readings were there**: the engine keeps one every 10 seconds and the page fetched them every 30. The card cut them
  at its own "now", which came with the prices, every 10 minutes. Now it keeps time itself, and averages by the minute.
- **The plan in kW, a step a half-hour**, as the prices are and as Predbat plans. Its totals are rounded and in 5-minute
  steps, so the power between two of them is mostly rounding. To the last published price, so past midnight, unlike the
  cards that count a day.
- **The car on the import** as in §4, and the kW scale allows for the plan shown or not, so **Plan** moves nothing else.
