# Compare: a span, broken into its chapters

*Design — 11 Dec 2026, decided with the user that day; §7's second part decided the same evening on their data.
Takes up the ROADMAP's* comparing eras.

## 1. Why

The user, 11 Dec 2026:

> I thought the user would start with a span or era and then break that span down into possible sub spans, e.g.
> the user added solar in 2022 but in that time they added an additional battery in 2023 and moved to Agile
> Outgoing in 2024. The sub eras/tariffs displayed are filtered by their existence within the overarching era or
> tariff.

What compares today: Billing sets a bill beside the one before or last year's; Insights a month or a year; Tariffs
lays the **years** over January to December. None lays one **set-up of the home** over another. A year's line mixes
the months before a battery with those after it.

## 2. Decided (11 Dec 2026, with the user)

- **Chapters, not overlapping lines.** A change does not end when the next one starts: "since the battery" holds all
  of "since Agile Outgoing". Drawn as they are, the two lines would count the same days twice. The span is cut at
  each change instead, so a day is in one chapter, and neighbours differ by one change.
- **A view of its own, *Compare***, under Usage Stats' **Show**. Not chapters added to each chart: in Devices, Solar
  yield and Rate brackets colour already means something; Flow is one diagram for one span; and on Running total,
  chapters of different lengths and seasons from nought would mislead.
- **The other charts open a chapter as a span.** Span's picker lists the chapters of the span last compared, in
  a group of their own at the top. As agreed they were to sit under each era and tariff, but on a real account that
  put 56 lines into a list of 33, most of them the same days under another name (11 Dec 2026).
- **Tariffs by Month stays.** It shows how each year went; Compare shows how each set-up went. Looked at again once
  Compare has been used: it was, the same day, and Compare was given Years (§4).

## 3. The chapters

The parent is any of Span's choices — an era, a tariff, or a stretch of one — or **everything held**, Compare's own:
without it, an account with tariffs and no eras could not set two import tariffs against each other, as no one span
holds both. It is the choice until a span is picked. Inside it:

| | |
|---|---|
| **What cuts it** | an era's start, or its end; an import or export tariff starting. An era replaced by another of its kind the same day is one change, "in place of" the old; a zero-length tariff is none |
| **What does not** | anything already in place at the parent's start and not ending inside it: it is named once, as *throughout* |
| **Offered, not ticked** | price changes inside a tariff (on Agile and Tracker there are none: their prices always move); a tariff renewed under the same name (the user, 11 Dec 2026); a meter change |

- **A tick list of the changes**, all those above ticked unless noted. Unticking one merges the chapters either side.
  Only changes inside the parent are listed. Remembered for each parent.
- **Changes close together are one cut** (within 14 days of the one before). An import and an export
  tariff often switch days apart, and the chapter between would be a few days of nothing. The cut is at the last of
  them, the days between stay with the earlier chapter, and the hover names every change and its date.
- **A chapter's name is what changed at its start**: "+ Battery", "+ Agile Outgoing", and "− Battery" for an era that
  ended. A tariff replaces the one before it, so its hover names both. The first is named for the parent ("At the
  start" for everything held), and takes any change within 14 days of the parent's own start.
- **The chapters add up to the parent**: every day held is in exactly one. A test holds it, on the demo household.

Worked through, for the user's example:

| Chapter | In place |
|---|---|
| ☀️ Solar | solar |
| + 🔋 Battery | solar, battery |
| + Agile Outgoing | solar, battery, Agile Outgoing |

## 4. The chart

- **January to December across, a line a chapter.**
- **Each point is an average a day**: the month's total in that chapter ÷ its days with data. Where a chapter holds
  the same month in more than one year, it is all those days together, and the hover lists each year. The line above
  the chart says so: a chapter of two years on a twelve-month axis puzzled the user (11 Dec 2026).
- **Only whole months count** (the user, 11 Dec 2026, on 2026.12.8b2): where a chapter holds a month whole in any
  year, its part months are left out, and the hover says so. The first 19 days of an August are sunnier than its last
  12, and a chapter each side of the cut made the gap between them half what it was. Up to three days short is whole:
  a day lost to an outage, or a cut on the 3rd, skews little.
- **A part month is a hollow dot**, where it is all the chapter has: a short chapter is not left blank. It is
  joined to its own line by dots (the user, 11 Dec 2026): solid, seven days of a December read as a trend; unjoined,
  as first done, a short chapter was strays. Never from one chapter to the next: a dot can be several years', so there
  is no one year they follow on in. Years shows what followed what. Its hover says how
  many days.
- **A month a chapter does not hold is a gap**, never nought and never joined across.
- **Measures**: net cost, import cost, export credit, import kWh, export kWh, net p/kWh, CO₂, solar yield, and one
  device's kWh, cost or CO₂. Net is the bill's (import + standing charge − export credit), and p/kWh is Tariffs'
  (each £ over the kWh imported, none under half a kWh), from the chapter's totals and not an average of averages.
  A measure the home has no data for is not offered, and a device's months before its data are gaps.
- **Credits** (1 Jan 2027, the user: "credits should impact how much you paid per day"). *Inc. credits*, Usage Stats'
  own box and choice, takes the supplier's credits off the net cost and the net p/kWh, each on the day the other
  charts put it (`barCreditDays`): in the dots, the table (a column of their own, so a row still adds up), *Against the
  one before* and *Where from* (a part of their own). They are a measure too. No other measure holds one, and the box
  is not shown there. Off until ticked, and then the net p/kWh is no longer Tariffs', which stays what the tariff
  charged. A credit is on the day it was given, so one earned before a cut can fall after it: said in the help.
- **Hover** a point: the chapter, its figure, its days and years, and what is in place.

**Chapters or Years** (the user, 11 Dec 2026, of Tariffs' Month: "it shows the true cost per kWh … the compare view
tries to average months within a chapter"). A switch beside the measure. *Chapters* asks whether a change made a
difference, *Years* what each month cost:

- **A line a calendar year, no month averaged with another's.** A year is a part of the span cut at 1 January, so its
  sums, part months and table are a chapter's. Net p/kWh over everything held is Tariffs' Month, to the penny.
- **The chapters stay, as numbers on the lines** at the month each starts in; the strip is their key, in no line's
  colour, and the years are buttons under it in Running total's year colours.
- **Tariffs' Month went** once this had been used in its place (the user, 11 Dec 2026).

## 5. Colour and legend

- **A hue a chapter, eight in a fixed order** (the user, 11 Dec 2026), stepped for each theme, neighbours apart for
  colour-blind readers too. First built as one blue, pale for the oldest to strong for the newest: the order showed,
  but past two or three the lines could not be told apart, and the numbers and the strip give the order anyway. Past
  eight chapters the older are grey; a hue is never used twice.
- **Never colour alone**: each line is numbered at its end, as the legend is, and the newest is drawn thicker.
- **The legend is the parent as a strip above the chart**, cut into its chapters at their true widths, in their
  colours, each with its number, its name and, where they fit, its dates. Hover one and its line stands out; click it to hide or show its line.
  Hiding does not recolour the others. A chapter too narrow for its name shows its number alone.
- **Five lines at most**: the newest five are drawn, and the rest stay in the strip, unfilled, to click on.

## 6. The table

A row a chapter, newest first: its dates and days, what changed, its totals, its figure a day, and **against the
chapter before, over the whole months both hold**. That last is the like for like: each shared calendar month counts
once, as its figure a day in each chapter, and the column says which months. Each counts at
its length, so twelve whole months come to the year's own figure, and p/kWh is their £ over their kWh, not the mean of
the months' prices. A month either
holds only part of is left out (§4). With none shared it says so.

Clicking a row or a point (a strip piece shows or hides its line) offers to open the chapter in Devices, Solar yield,
Rate brackets, Flow or the Tariffs view, through Span. Compare keeps the span it was cut from to come back to. A chapter's id is its dates, so it opens the same days whatever is ticked later.

With fewer than two chapters the view says nothing changed inside the span, and names the changes it could be cut
at if some are unticked.

## 7. What a gap between two lines is not

It is not the change's doing alone: prices, the weather and the household's habits moved too, and laying June over
June takes out the season, not the year's weather. The view says so under the strip, in one line.

**The second part: where the difference came from** (decided with the user, 11 Dec 2026, on their own data). Two
chapters, or two years, over the whole months both hold, split into parts that add up to the difference in net cost.
Each month counts once, at its length and its average day, as in "Against the one before".

Import is split by **rate**, not by the clock: each half-hour's kWh was bought at the tariff's **cheap** rate or its
**standard** rate. With Q the kWh, s a rate's share of them, r its price paid, and a bar the mean of the two chapters:

| Part | Sum | Reads as |
|---|---|---|
| **Used more or less** | (Q₂ − Q₁) × p̄, p the average price paid | you took more from the grid, or less |
| **Bought at the cheap rate** | Q̄ × Σ (s₂ − s₁) × r̄ | more, or less, of it was at the cheap rate |
| **The rates changed** | Q̄ × Σ s̄ × (r₂ − r₁) | the same mix cost more, or less |
| **Standing charge** | its difference | |
| **Exported more or less** | −(E₂ − E₁) × ē, E the kWh exported and e their price | |
| **The export rate changed** | −Ē × (e₂ − e₁) | |

- **The midpoint makes the order not matter.** Swapping the two gives the same parts with their signs turned. Pricing
  usage at the first chapter's price instead, as first proposed, made the answer depend on which came first.
- **The car's cheap daytime half-hours are the cheap rate** (the user, 11 Dec 2026). Intelligent's dispatches do not
  change the tariff's prices; they are when the power was used. Split by the clock instead, as first proposed, a
  dispatched afternoon read as a price cut and the shift to cheap power was lost: on the user's data the clock said
  going solar made their timing worse, where by rate it was the largest saving of all.
- **A rate a chapter never used** is priced from the tariff's published rate for that month, so the part is still
  defined.
- **Agile, or any import tariff with no cheap and standard rate, on either side:** the two rate parts are one, **The
  price paid**. An export tariff has no such split, so export is two parts on any tariff.
- **It cannot say why the grid use moved**: the car, the battery's charging, a cold winter. Splitting that part by
  device is later, if wanted.

Tried on a copy of the user's own data, the parts added up to the difference to the penny, and swapping the chapters
turned their signs. A made-up household shows the shape (the user's figures stay out of the repository):

| | Before solar → Solar | Solar → + Battery |
|---|---|---|
| Net cost | £1,000 → £100 | £100 → £130 |
| Used more from the grid | +£500 | +£60 |
| Bought at the cheap rate | −£550 | +£5 |
| The rates changed | −£150 | −£70 |
| Standing charge | +£10 | −£10 |
| Exported more | −£710 | −£95 |
| The export rate changed | — | +£140 |
| **Total** | **−£900** | **+£30** |

The second column is why it is worth having: after the new battery the net cost rose £30, and a lower export rate
cost £140 of it.

**Where it is shown:** click a chapter's, or a year's, *Against the one before* for a bridge across the width the
table shows: the earlier net, a step a part (up for what added, down for what saved), the later net. Its scale is the
steps' and the nets', not from zero, so the parts are not slivers beside the net. The heading names each side's months
with their years, because a chapter and the one before are often a year apart (a rate can move inside the earlier
chapter, so neither chapter's own tariff shows it); the rate lines give each side's price, marked "on average" where it changed in
those months, with the prices and dates behind it in the hover (1 Jan 2027, the user: "when did I pay 5.89p?"). Built first as a table 760
px wide, under each row (11 Dec); a bridge from 12 Dec, when the table read as the same months and wasted the width.
Chapters and Years alike.

**The data:** Rate brackets' answer (`/api/energy?fields=brackets&resolution=day`) already holds each day's import by
2.5p of price, kWh and £ including VAT, from the meter's slices at their own rates, so a car's half-hours on IOG keep
theirs. A bracket is cheap where its price is nearer the day's published cheap rate than its standard rate, from the
tariffs the page holds. No new route, and nothing new asked of the Pi beyond the brackets Rate brackets already
asks for. The prototype classed by each day's lowest and highest rate paid instead; the build is checked against it
on the same data.

It still would not say "this tariff would have been cheaper": that is re-pricing the same half-hours on another
tariff, where a battery and a car that charged to suit the old one count against the new. Not this design.

## 8. How it is built

- **The data is on the page.** Usage Stats holds a row a day (`barData`: import, export, standing charge, CO₂, solar
  yield, each device), the tariffs and the eras; PR 3 adds Rate brackets' day answer, already a route. None of the
  three needs a new route or a supplier call.
- **Pure functions, tested in node**, as Tariffs' are: the changes inside a parent, the chapters from those ticked,
  a chapter's months, the shared-months comparison.
- **Display only.** Eras and chapters never reach pricing, settlement or a bill.

| PR | |
|---|---|
| 1 | The chapters, the Compare view with its strip, chart and table, its help |
| 2 | Chapters in Span's picker, and opening one from Compare |
| 3 | Where the difference came from (§7): the parts, their table from *Against the one before*, help (built 11 Dec 2026) |

Later, if wanted: Rate brackets as a 100% bar a chapter, to show import moving to cheaper hours.

## 9. Rejected

- **Overlapping lines** ("since the battery"): the same days counted in two lines (§2).
- **Days since the change along the bottom**: it lays one chapter's June over another's December.
- **Chapters as a switch on every Span chart**: colour is taken on most of them (§2).
- **Filling a missing month** from its neighbours or another year: a guess drawn as a reading.
