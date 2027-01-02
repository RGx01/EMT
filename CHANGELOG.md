# Changelog

All notable changes to EMT are recorded here.

Versions are CalVer — `YYYY.M.PATCH` — matching Home Assistant's own convention. `v5` is the
internal name for everything before the first public release and never appears in a version string.

## [Unreleased]

- **No energy is lost when a sensor drops out.** When Home Assistant lost your meter's sensor for more than half an hour,
  EMT could store those half-hours as 0 kWh and lose what was used; a shorter drop over the half-hour lost a little.
  After a restart that missed a half-hour, a device could lose what it used just before EMT came back. EMT now waits for
  the meter's sensor, up to 12 hours, and shares what the meter moved over the half-hours it missed. They appear once the
  sensor is back. Half-hours already stored are not changed. With a supplier account, settled figures correct your
  import as before.

## [2027.1.2] — 2027-01-01

- **Direct import on Insights' Usage tab.** Each device had a card with its kWh and cost, but the house's own use
  had only its kWh, as "Direct to House". It now has a card like theirs, with its kWh, cost and the rates it
  was charged at, and its change when you compare. With the device cards it adds up to all your grid import. It is called
  Direct import there now, as in the rest of EMT.

## [2027.1.1] — 2027-01-01

- **Insights says where a difference in cost came from.** On the Usage tab, comparing a month or year now shows the
  steps from the earlier net cost to this one, as Compare does in Usage Stats: using more or less from the grid, the
  cheap rate's share, the rates, the standing charge, your export and its price. They add up to the difference. Below
  them, each device and the house show what they used more or less. The old list could count the same pounds twice.
- **Credits in Compare.** Usage Stats' **Compare** now has the **Inc. credits** box, for the net cost and the net p/kWh:
  what you paid a day, after what your supplier credited to you. Choose **Free electricity** or **All credits**, as on
  the other charts. The table gains a Credits column, **Where from** shows how much of a difference they made, and
  hovering a dot lists that month's. **Credits** can also be compared by itself. The box is off until you tick it.
- **Credits on Insights' Usage tab.** Tick **Inc. credits** to take your supplier's credits off the net cost. It is the
  same setting as on Usage Stats.
- **Net rate on Insights.** The Usage tab shows what each kWh you imported cost you all told: import and standing
  charge, less your export and any credits you include. It sits beside **Avg import rate**, and is the same figure as
  Compare's **Net p/kWh**. With a comparison on, it shows how many pence it moved.
- **Import p/kWh in Compare.** What you paid for each kWh you imported, with no standing charge, export or credits in it:
  the same figure as **Avg import rate** in Insights. Net p/kWh is still there, for what each cost once those are counted.
- **Export on Insights' Rate Brackets.** The card shows your export by the price you were paid, under your import by
  the price you were charged.
- **Your own icon for an era.** A home era of the kind **Other** can have an emoji as its icon: click one of a few, or
  type any other. It marks the era on Usage Stats' charts, in **Span** and on Compare, where it was a dot.
- **A month or year still running is compared fairly.** The Usage tab set it against the whole of the earlier one. It now uses
  the same days of each, up to the same time, and the card says which days they are.
- **Carbon compares the same days too.** Insights' Carbon tab set a month or year still running against the whole of the
  earlier one, so on 1 January your carbon looked almost 100% down on last year. It now uses the same days of each, as
  the Usage tab does, for the percentages, the list and the second generation mix bar, and says which days they are.
- **Insights' grid generation mix is the period's.** "Grid generation mix this period" showed only about the last day,
  the same for a month as for a year, and nothing for an earlier period: each half-hour lost its mix when its settled
  reading came. The mix is now kept, and EMT fetches it for your past half-hours from National Grid's public service,
  newest first, over some hours after the update. Until a period is filled, a line says how much of its import the bar
  covers. **vs Last Year** and the month comparisons show the other period's mix below it,
  with its percentages.
- **Carbon figures for very windy regions.** EMT took a half-hour at 0 gCO₂, or with 95% of one fuel, for a mistake in
  National Grid's data and ignored it. In North Scotland that is most of the time, so a home there had no carbon
  reading or generation mix of its own. South Scotland, North East England, South Wales and South West England lost some
  half-hours too. These now count. A figure that can't be right, such as 97% solar at night, is still ignored.
- **No gap at New Year.** When EMT fetches past carbon data, National Grid's service stops at 31 December if asked for days
  either side of it, so the first days of a January could have no generation mix. EMT now asks for each year
  separately, and fetches what was missed.
- **Net cost is rounded once, as your bill is.** Usage Stats, Insights, the Overview's **This Year** and Billing's period
  list rounded each day to the penny before adding the days up, so a month could be up to 3p away from its bill, and a year some
  pence out. They now add up the full figures and round the total once. **Compare** and **Tariffs** give the same
  figure as the rest. Each day is still shown to the penny, so adding up the days you see can differ by a few pence.
- **December's credits stay in December.** A credit your supplier hadn't put on a statement yet counted on today's date, so on
  1 January the Overview's **This Year**, and a month or year on the Billing tab, took December's credits from the old year into the new
  one. From the day a new bill began until the old one's statement came, they would have moved to the new bill too, on every page. A credit
  now counts on its own date everywhere, and stays with the bill it is dated in.
- **The standing charge of the day you change tariff.** A new tariff goes on sale before you join it. The last day or two on
  your old tariff could be given the new one's standing charge when they settled, usually a few pence out. Each
  day now takes the charge of the tariff you were on.
- **Days with the wrong standing charge are put right.** EMT corrects the days it stored with another of your tariffs'
  standing charge, by itself, soon after the update. Besides the days above, these are a few days from an early v4
  import, at a change of price or of the clocks. A past bill or year can move, mostly by a few pence. No
  other charge is touched, and the log lists each day with its old and new charge.
- **Re-fetch checks the standing charge.** In Data Management, **Re-fetch from Octopus** on whole days now lists any day
  whose standing charge is not its tariff's, and corrects it if you apply.
- **Where from says when a price is an average.** In Compare, a rate that changed in the months compared is now marked
  "on average", as it may be a price you never paid. Hover the line for each price and the dates it applied.
- **Tariffs and eras line up with the bars.** On Usage Stats, tariff changes, price changes and eras were spread over the
  gaps between the bars too, so that they drifted from the bar they belong to, most of all on **Year**, where one from
  last month could sit to the right of "now". They are now placed across the bar itself, as "now" is.
- **A PDF of a span says which span.** Exported from Usage Stats on **Span**, the line of settings at the top named the
  years last chosen in another view, such as "Years 2025". It now has the span's name and dates. The PDF of
  **Tariffs** named those years too, though it shows everything held, and now says so.
- **The Agile cards' power line stands out from the bars.** On Overview, the planned power's dashes were hard to see on
  yellow and green bars. The line now has an edge in the card's own colour, and the dashes are a little bolder.

## [2027.1.0] — 2027-01-01

- **Favourite charts.** **☆** on Usage Stats keeps the chart, with its settings, under a name of your choice. Favourites
  are listed under **Charts** in the menu, below Billing, Heatmaps and Usage Stats, for everyone who uses this EMT. One
  opens on today, or this billing period, unless you choose another. Change a setting on one and **Update** keeps it, or
  **Save as new** makes another; **Undo** takes back an **Update**. The same chart can be kept for today and for tomorrow. Click **★** to rename or remove
  it. **Favourite charts** in the ⚙︎ menu has the order, and a file to share them. They are in EMT's backups.
- **Folders for favourites.** On Charts, unlock the padlock beside **Favourites** in the menu to drag favourites into order
  and into folders. **+ New folder** makes one; removing a folder leaves its favourites in the menu. The box behind the star has the
  folder too. Everyone who uses this EMT has the same folders, and each browser remembers which are closed.
- **Your solar forecast in EMT.** With a solar forecast in Home Assistant (Solcast, Forecast.Solar and others), Usage
  Stats' **Solar yield** draws it as a dashed line over the half-hours in **HH**, with a **Tomorrow** button beside
  **Today** and a **Forecast** box to turn it off, and the Overview's Solar card shows what was made today, what is
  still forecast, and tomorrow. EMT uses the one chosen on Home Assistant's Energy dashboard; Solcast works without
  that, from its own sensors. If you have more than one, choose in Settings → Site → **Solar**. It is for show only:
  no cost or bill uses it.
- **Planned export on Solar yield.** With Predbat, ticking **Export** on **HH** also shows the export it has planned, as
  hatched bars, for the rest of today and for tomorrow. The table has it too, marked ≈.
- **Today's solar yield on the Overview.** The Solar card has a small chart of what your panels made in each half-hour
  today, with the forecast as a dashed line where you have one, and can now be expanded. With no Solar card, the
  forecast is under the battery card's PV gauge, without the chart.
- **Four strings fit on the Solar card.** With four strings on one inverter, the Overview squeezed their dials into one
  row and the names ran into each other. They are now two rows of two at full size, and a name too long for its dial is
  cut short: point at it for the whole of it.
- **What is planned, on the Overview.** The small charts carry on past the "now" line, dashed, to midnight. If you run
  Predbat, the battery card (its charge, or its energy in kWh) and Live Power's import and export follow its plan, and
  change as soon as Predbat does. On Intelligent, the car's card shows the charging Octopus has planned, with or without
  Predbat, level to midnight if nothing more is planned today, and the planned import includes it. Where the card has room, the figure after the arrow is about where the
  day ends. Point at a chart for the planned figure at any time. **Plan** on any of the cards turns it off. It is for
  show only: no cost or bill uses it. There is nothing to set up. With more than one battery that has a charge sensor,
  or more than one car, it is not on their cards, as the plan is for all of them together.
- **What is planned, on Usage Stats.** On **HH**, today's half-hours still to come are hatched bars, in kWh and in cost. The
  car is the charging your supplier has planned, the battery what it takes from the grid on Predbat's plan, and
  everything else is Direct import, at your tariff's prices, planned charges and the 6-hour cap included. With Predbat
  the export is there too, and **Running total** carries on dashed to midnight. The half-hour under way is what
  has been used and what is planned for the rest of it. The table has the planned half-hours too, marked ≈, with a
  **With plan** row under **Totals**, which stay what was used. **Tomorrow**, beside **Today**, shows the whole of
  tomorrow's plan. **Plan** beside the chart turns it off.
- **A wider menu.** Drag the menu's right edge to change its width, so that long favourite names fit; double-click the edge
  to go back. Each browser keeps its own width. A long list now scrolls, and the menu on a phone is a little wider.
- **The Overview spreads out its refreshes.** Its cards all asked for their figures at the same moment each minute, which
  filled the log with "Task queue depth" warnings. Each is still refreshed as often, a few seconds apart. A support
  file's list of recent errors now counts those warnings instead of listing them, so that they cannot hide an error.
- **Power on the Agile cards, up to date.** The power line could stop up to 10 minutes before now. It now moves on every
  half a minute, with the price now, and shows each minute rather than five-minute averages. With Predbat, its planned
  import and export carry on past now as a dashed line, half-hour by half-hour, for as far as there are prices.
- **Taller charts on the Overview's power cards.** The gap between a card's title and its gauges is closed up, and the
  small chart has the room. The cards are the same size.
- **Solar yield keeps its latest half-hour after a restart.** When EMT started just before or on a half-hour, that
  half-hour's yield could be missing from Usage Stats and the Overview until the next one ended. It now comes within a
  few minutes.
- **Solar yield arrives sooner.** A half-hour's yield took about three minutes to show on the Overview and in Usage
  Stats. It now takes about one, and if Home Assistant isn't ready EMT asks again each minute.
- **Usage Stats' table draws cleanly in Safari.** With the page zoomed out, moving along the bars could leave yellow
  lines in the table at the last half-hour you pointed at, until the mouse crossed them. Rows also showed through a
  thin gap between the table's header and its Totals as it scrolled, in any browser. Only the drawing was wrong, not
  the figures.
- **The light theme stays light in Safari.** Safari's Adaptive Dark Mode could darken EMT's light theme, but not its
  charts, which left them hard to read. EMT now tells the browser which theme it is showing, and Safari leaves it as
  you chose. A PDF export's page stays white too. In the dark theme, the browser's own controls, such as scrollbars and
  date pickers, are now dark, and Settings' **Archive** and **Clear history** buttons are easier to read.
- **The Overview's charts follow a change of theme at once.** The Agile charts' text and the small charts' "now" lines
  kept the old theme's colours for up to a minute.
- **Add device works with an ad blocker on.** Settings → **+ Add device** could show no devices to choose from, because
  ad blockers took the buttons for adverts and hid them.
- **The logo no longer flickers as you move between pages.** It was asked for again on every page, Settings and Help
  included. Your browser now keeps it until EMT is updated, and the menu below it no longer moves while it loads.
- **Tariffs and Eras by the year.** Usage Stats' **Year** bars could show your tariffs and eras only on a **Span**. They
  now do on a **Period** too, for billing and calendar years, with the "now" line.
- **Tidier fields in Settings.** A number no longer runs into its up and down arrows, and the notes about the postcode,
  the timezone and the supplier line up with their fields. On Carbon, the boxes start in line.

## [2026.12.17] — 2026-12-30

- **A v4 backup that began on version 2.0 can be restored.** Some were refused with "This backup holds data this version
  of EMT does not know how to import (column meters.supplier)". The column is an empty one an early v4 update left
  behind, and EMT now ignores it. If your backup was refused for this, restore it again.

## [2026.12.16] — 2026-12-28

- **Usage Stats' HH view keeps up with each new half-hour.** Left open on today's half-hours, the chart could move
  its "now" line on without adding the half-hour that had just finished, most often when the page was in the
  background. It affected Solar yield, Devices and Rate brackets, and lasted until something else changed or you
  reloaded the page. The new bar now appears within a few minutes of the half-hour ending.
- **EDF's credits on the bill.** With an EDF login, the Billing tab's Bill Summary now lists the credits EDF has given
  you, as it does for Octopus: Power Perks free electricity, the smart charging saving, a referral reward. Each is
  shown under the statement it was on, with their total and the bill after credits. The Total Bill and the price of
  each half-hour don't change. EDF doesn't say which hours a free electricity credit was for, so it shows by the
  date it was given. If one doesn't match your EDF statement, please let us know.
- **A bump charge no longer uses up the 6-hour cap once it's billed.** On IOG-SMB, EMT left a bump out of the 6 hours,
  then counted it when Octopus billed it at the off-peak rate. The Smart Charging card and the Overview could then
  say you were over the cap, and smart charging later that day showed at the peak rate until its own bill arrived.
  A bump now stays out of the count however it's billed. What it cost still follows Octopus's bill.
- **The bill shows EV and Home lines only where your statement does.** That is IOG-SMB. On EDF's Intelligent tariff
  and Octopus's older ones, the statement has one line per rate, but the Bill Summary split each rate into EV and
  Home by EMT's own estimate. It now shows one line per rate there too, on earlier bills as well. In a billing
  period where you moved to or from IOG-SMB, only its half-hours are split. The totals and prices are the same, and
  the car still shows in the breakdown by meter, on the charts and in Usage Stats.
- **Bill totals are now after credits.** The Billing tab's headings and list of periods, and This Bill and This Year on
  the Overview, showed the bill before your supplier's credits. They now show it after them, as the Bill Summary's
  last line does, and say "after credits". So these totals are lower than before for any period with credits; one
  without is unchanged. The Overview's cards gain a Credits line. The bill before credits is still the Bill
  Summary's Total Bill, and Today is as it was.
- **A bill in your favour reads "-£10.22"**, not "£-10.22", in the Billing tab's headings, list of periods and totals.
- **One label for the standing charge on a phone.** Usage Stats' box read "Inc. standing charge SC", the full label and
  the short one together. It now reads "SC", as it was meant to.
- **Your credits in Usage Stats.** In Cost, a new **Inc. credits** box takes what your supplier has credited to you
  off the net, as **Inc. standing charge** adds that. Choose **Free electricity** (Weekend Happy Hours, EDF's Power
  Perks and the like) or **All credits**, which adds referrals, Octopoints and the rest. They're drawn below the axis
  in their own colour, listed when you hover, and given a column in the table. Running total can include them too, or
  show them on their own. Neither supplier says which day a credit was for, so each sits on its own date, or the
  nearest day in the bill that lists it. No half-hour's price, device's cost or kWh changes, and the box is off until
  you tick it. It's there only if you have credits, by the day or longer. Their colour can be changed with the
  others, in the Charts page's **Bar colours**, and goes into the eras & colours file. The Charts help now explains credits,
  and why each sits on the day it was credited, not the day you earned it.

## [2026.12.15] — 2026-12-22

- **A device's half-hours no longer overlap.** While a car or battery was charging across a half-hour boundary,
  EMT could count up to a minute of its energy in both half-hours, so the device's total read slightly high and
  the house's slightly low. Each half-hour now ends where the next begins. The bill's total was not affected: it
  comes from the main meter. This applies to half-hours from the update on; earlier ones stay as they are.

## [2026.12.14] — 2026-12-20

- **Octopus's later House/EV split is picked up.** On an IOG-SMB tariff, Octopus sometimes changes how it
  splits a night between the car and the house a day or two after its first answer, with the same kWh in
  each half-hour. EMT kept the first answer, so the car's figures could differ from Octopus's until you
  re-fetched the day. EMT now asks Octopus once more about each night the car charged, 5 days after it,
  and takes the new split if it has changed. Earlier nights since your IOG-SMB agreement began, whose split
  EMT fetched within 5 days, are asked once after the update.
- **The log counts the re-asks apart.** A pass of Octopus asks now says how many were re-asked splits, and
  how many of them Octopus had changed, rather than counting them all as bills cached.

## [2026.12.13] — 2026-12-18

- **Usage Stats' table stays lit when you move off a bar.** Hovering a bar lights its figure in the table below.
  Moving off the bar now closes the bar's details and leaves the figure lit until you reach another bar, and it
  stays lit when you leave the chart, to be read in the table.
- **Billing's day tables follow the hover.** With a day's data table open, hovering a bar lights its half-hour's
  row, the device's columns, and its kWh where they meet, as Usage Stats does. Moving off the bar leaves them
  lit until you reach another bar, and they stay lit when you leave the chart, until you're on a day chart
  again. A day chart's details now show on a bar only, as Usage Stats' do, so they no longer follow the pointer
  over the empty part of the chart.

## [2026.12.12] — 2026-12-15

- **Ready for a change Octopus has announced to its Mini telemetry.** Octopus will remove one of the figures EMT
  asked for in each Home Mini reading, on or after 1 December 2027. EMT never used it, and no longer asks for it,
  so Mini readings keep arriving after the change.

## [2026.12.11] — 2026-12-14

- **The Carbon Intensity card says when the forecast is short.** National Grid's forecast normally runs 48 hours
  ahead. When they stop publishing it for a while, what they had runs out a half-hour at a time, and the card showed
  a few bars and said nothing, as if EMT were at fault. It now says how far the forecast still reaches, when that's
  under a day, and that National Grid has none for now when it has run out: before, that said the postcode might be
  wrong. The bars fill again on their own once National Grid publishes.
- **Help on eras and chapters.** Charts' help has a section of its own on what an era is, how to add one, what the
  charts do with it, and how Compare cuts your history into chapters from your eras and tariffs, with examples:
  solar then a battery, a battery replaced, a new export tariff, a heat pump and a tariff together, insulation and
  a house move.
- **A search on the help.** The box above the help's list of pages finds every part of the help holding all the
  words you type, from any help page, with a line of each. A result opens its page at that part, with your words
  marked.
- **EMT's icon in Safari's tab on Logs and Help.** Safari showed no icon in the tab on those two pages, though
  every page names the same one, written into the page. Each page now names the icon's file as well, for Safari to
  load.
- **No build.yaml warning in the Supervisor's log.** Home Assistant has deprecated the file that named EMT's base
  image, and the Supervisor warned about it on each build. The Dockerfile now names it, the same Alpine 3.22 image
  as before.

## [2026.12.10] — 2026-12-13

- **A bump is priced at peak straight away.** A charge you bump outside a smart charge was priced off-peak, and
  counted towards the 6-hour cap, for 6 hours after each half-hour, while EMT waited for a dispatch that can't
  arrive for a bump. A bump that ran past noon, when a new cap day starts, showed its last few minutes as 30
  minutes of that day's cap on the charger card. EMT now decides as soon as Octopus reports the charge complete,
  usually within the hour: peak, and left out of the cap. Octopus's bill still has the last word when it arrives.

## [2026.12.9] — 2026-12-13

- **A water heater device.** Settings' **Add device** and the setup wizard offer a **Water Heater**: an immersion
  heater on its own, on a timer, or fed by a solar diverter such as an Eddi. Like a heat pump, it's priced from its
  share of your grid import: the solar a diverter sends it is normal, and only the part from the grid is counted.
  With a power sensor it has its own Overview card; give it a tank temperature sensor too, and the card shows the
  tank's temperature beside its power and on its chart, as a heat pump's shows the outdoor one. Insights gives it a
  card of its own and a line against the period before. "Water heater" is also a kind of home era, so Compare can
  start a chapter there.
- **A temperature sensor when you add a heat pump or water heater.** Settings' **Add device** and the setup
  wizard now ask for a heat pump's outdoor temperature sensor, or a water heater's tank temperature sensor, beside
  its power sensor. Before, you could only set it on the device's own tab once it was added.
- **Change Setup keeps your devices' other settings.** Running Change Setup again rebuilt each device from the
  wizard's questions alone, so saving it lost what the wizard doesn't ask: a power sensor's invert or unit
  setting, the device's chart colour and rate line, an archived date. They're kept now; history sensors always
  were.

## [2026.12.8] — 2026-12-12

- **Compare, a new Usage Stats view.** Pick an era, a tariff, or everything EMT holds, and it's broken into
  chapters wherever your home or a tariff changed: solar, then solar with a battery, then those with a new
  export tariff. Each chapter is a line over January to December of what a day averaged, so you can set one
  June against another — in net cost, import, export, p/kWh, CO₂, solar yield or one device. A month a chapter
  holds in two years is the average of them, and a part month never skews a whole one. You choose which changes
  start a chapter — a tariff renewed under the same name doesn't until you tick it — and the table sets each
  against the one before over the whole months both had. Click a dot or a row to open its chapter in Devices,
  Flow or another view; the chapters you last compared are in Span's list there.
- **Compare by year.** Switch Compare to **Years** for a line for each calendar year, every month its own figure
  and nothing averaged: in Net p/kWh, what a kWh really cost you this October against last. A number on a line
  is where a chapter starts. It takes the place of the Tariffs view's **Month**: for the same lines, choose
  Everything held.
- **Where a difference came from.** Under Compare's "Against the one before", **Where from** splits the change
  in net cost into parts that add up to it: using more or less from the grid, buying more of it at the cheap rate
  (a car charged by Octopus in the day counts here), the rates changing, the standing charge, exporting more or
  less, and the export rate changing. For chapters and years alike. It names the years each side's months come
  from — "Oct–Nov 2026 against Oct–Nov 2025" — and the prices on each rate line, "15.00p → 12.00p": a chapter's
  months are often a year from the one before's, so a rate can have moved though neither chapter's tariff did.
  It's drawn as a bridge from one net to the other, a step a part, across the width of the table,
  and in the PDF too.
- **What a tariff's price change was.** Each price change in the Tariffs view's table now lists the prices that
  moved, before and after with the difference — "peak 25.40p → 27.77p (+2.37p)" — VAT included. Hovering a
  tariff says the same, as does Compare's list of changes.
- **Tomorrow's Agile prices on Overview sooner.** On Agile (or Agile Outgoing), the card's prices came from
  your tariff as EMT last read it, every six hours, so tomorrow's, out at about 4pm, could take until late
  evening to appear. EMT now asks for them from 4:30pm, as it does for Agile in your region. After 4pm the card
  no longer says tomorrow's come "from about 4pm"; it says they're not in yet.
- **The rate brackets' scale holds still.** Hovering the Rate brackets scale named the bracket beside it, and
  the scale grew or shrank to fit the name. It keeps one length now, and import's and export's line up.
- **Overview's chart labels are readable in the light theme.** The 48-hour history's axis text was a pale grey
  (2.5:1 on white); it's the darker grey of Overview's other charts now.
- **Grey text you can read in the dark theme.** The dark theme's secondary grey — dates, notes, table cells, chart
  axes and tooltips — was too dim against its background (3.4:1, where small text wants 4.5:1). It's lighter now,
  about 5.9:1, and still a step below the main text.
- **A tariff that's ended isn't "running".** With Span on an era that ended as a tariff did, the Tariffs view called
  that tariff running.
- **An expanded Overview card keeps up.** Opened large, a card kept the readings it had when you opened it:
  a battery's level and gauges, the meter, the car, the heat pump, Carbon Intensity, the Agile cards'
  prices and Smart Charging's list. They now update as the card does.
- **A hidden Overview card stays hidden.** An Overview left open on another phone or computer, from before
  you hid a card, brought it back the next time a card was hidden or shown there. Each change now touches
  only its own card, and the Overview checks which cards are hidden when you return to it.

## [2026.12.7] — 2026-12-10

- **Your Octopus credits on the bill.** Under the Total Bill, the Billing tab's bill card now lists the
  credits on your statement for the period — as the statement lists them — with their total and the bill
  after credits, and those made since your last statement in the current period. A Weekend Happy Hour credit
  says which hour it was for — "Sun 6 Dec, 11:00–12:00 · 10.0 kWh" — and Saving Sessions and Power Ups you
  took part in are listed with the Octopoints they earned, beside the points you hold. Corrections a statement
  lists are shown but not counted. EMT asks Octopus once a day.
- **An export switch reprices the export since it.** EMT checks your agreements once a day, so a new
  export tariff can be seen hours after it starts. The export in between kept the old tariff's rate —
  and, as export has no bill from your supplier to settle it, kept it for good. Those half-hours are
  now priced again at the new tariff's rates when the switch is taken, as import already was, and
  any still waiting for their settled export are put right when it arrives; a rate you've set from a
  sensor in Home Assistant is left alone.
- **Fewer calls to your supplier for prices.** Each refresh asked for a tariff's whole price history —
  an Agile Outgoing tariff's back to the first day EMT holds, 42 requests every six hours. A refresh
  now asks only for prices it doesn't hold yet, and the current export tariff only from when it began.
- **Your home's eras are always in Span's list on Tariffs.** Refreshing the page while on the Tariffs view left
  them out until you opened another view.

## [2026.12.6] — 2026-12-10

- **Tariffs, a new Usage Stats view.** Every tariff you've had on one timeline — import above export, with a
  line where each one's prices changed — and under them a bar a month in £ a day: import and the standing
  charge up, export down, the net a dot — or in pence a kWh imported. A month in which a tariff changed is
  split at the change. By Month the years lie over January to December, so June sits over June: the seasons
  move the figures more than most tariff changes do. Your home's eras can be marked along the dates, and
  Span cuts the view to an era or a tariff, as on the other charts. The table lists what each tariff, and
  each stretch between its price changes, cost and paid, with its average price per kWh and its net a day,
  so tariffs that ran for different lengths compare; hover the chart and it lights and scrolls to the rows.
  Each row is worked out over its own dates, so the import tariffs and the export tariffs add up to the same
  total. Click a tariff or a bar to open it in Span.
- **A tariff switch is taken without asking.** EMT holds back an answer from Octopus that rewrites an
  agreement which ended long ago, and asks you to accept it. A running tariff has no end date, and it
  was read as one that had ended long ago — so switching from a variable tariff, such as Agile or
  Flexible, waited for you to accept it, and was priced at the old tariff until you did. A switch is
  now taken at the next daily check, and the half-hours since it are priced again at the new rates.

## [2026.12.5] — 2026-12-09

- **Usage Stats shows every day as the new version works it out.** Usage Stats keeps each day's figures in
  your browser and asks again only for the days whose data changes, so a fix to how a day is worked out —
  like the car's carbon below — reached only recent days. After an update it now fetches every day once.
- **The car's share of carbon in Usage Stats.** With no EV charger set up as a device, Usage Stats splits
  the car out of Direct import by your supplier's figures — but in CO₂ the car showed none and Direct kept
  it all. The car now carries its carbon, at each half-hour's grid intensity, and Direct the rest; the
  totals don't change.
- **The table follows your pointer.** Hovering a bar in Usage Stats lights its row in the table below, the
  column of the part of the bar you're over, and the figure where they meet, and the table scrolls smoothly to
  the row. In Rate brackets it lights the bracket's row. It clears when you move off the chart; on a phone a
  tap lights them without scrolling the page.
- **One re-fetch is enough on a day the battery covered.** When your battery or solar covers the
  house, your meter's reading can stand still for a half-hour where your supplier's figures show
  0.001 kWh. A re-fetch asked for bills only where EMT had seen use, so those half-hours got their
  reading but not their bill, and stayed unsettled until a second re-fetch. They're asked in the same
  re-fetch now.
- **A re-fetch no longer reports a half-hour that's about to settle as a failure.** Where a re-fetch
  brings both a half-hour's settled reading and its bill, the bill settles it a few seconds later, once
  the reading is in. The re-fetch said the bill was stored but not re-settled, so it looked as if you
  had to apply again. It now says they settle in a few seconds, and redraws them once they have.
- **Solar yield by strings, inverters or the whole Site.** Usage Stats' Solar yield view draws each
  inverter's strings, and "rest of" it where they don't report. A new choice beside Export draws it by
  **Inverters** instead — each inverter's total, from its own sensor or else its strings added up — or as
  the **Site total**, one bar. It's offered where you have strings or more than one inverter, and kept.
- **A "now" line on the charts over time.** Usage Stats' bars and running totals, the Billing tab's chart
  for today and the Overview's today-against-yesterday lines mark where now falls: inside the current
  half-hour, day, month or year bar, as far across it as now is through it. It moves on each half-hour.

## [2026.12.4] — 2026-12-08

- **A restored EDF backup reconnects to EDF.** A backup holds no credentials, so after restoring one
  onto a fresh install Settings asks for them again — but it offered Octopus's API key, even for an EDF
  database. It now asks for your EDF email and password, and saves them for EDF.
- **Half-hours your meter missed get their bills at once.** Where your meter read nothing for a
  half-hour and your supplier's settled reading shows use, EMT waited for the next hourly pass to ask
  what it cost, and the heatmap showed it red until then. It's asked in the same pass now.

## [2026.12.3] — 2026-12-08

- **A long read of your supplier's half-hours misses none.** EDF's answer to a long read — the history
  read from your first EDF agreement — came back in two pages, and the second repeated some half-hours
  and left others out, so a few stayed unsettled. EMT now asks four weeks at a time, each on one page,
  and an answer that still repeats a half-hour is asked again a day at a time, with a warning in the log.
- **A move to EDF reads EDF's own history.** Where your history came from v4 on Octopus and you've since
  moved to EDF, EMT reads EDF's half-hourly figures once, from your first EDF agreement, and settles the
  half-hours v4 could only estimate — they stayed red on Data Management, as EMT re-reads the last 30 days
  only. The settings periods before that agreement are labelled Octopus, not EDF, so the daily warning that
  thousands of EDF half-hours were on no EDF agreement stops.
- **A charge's last half-hour keeps the car when Octopus's first answer drops it.** Octopus sometimes
  first puts a dispatched half-hour wholly on the house, and corrects it days later. EMT waits for the
  correction where it knows the car drew — but at the tail of a charge the dispatch's own figure could be
  too small to count, and the first answer was kept. Now any half-hour Octopus records a completed dispatch
  in waits for the car, with or without a charger meter.
- **A support file hides your meter's serial number everywhere.** A supplier integration's sensors carry the
  serial in their names, which EMT copies into the support file's settings. Where EMT's database didn't
  hold the serial, it was left in full beside a hidden MPAN. It's hidden now, as are the meters EMT's
  supplier connection knows.
- **EDF's unpublished export rate no longer warns at every refresh.** EMT reads it from your account and
  says so once. It warns only if your account gives no export rate either.

- **EMT names your supplier.** Where a page means "your supplier" — the settlement pill, the banners, the
  heatmap and its Re-fetch, Data Management, Settings' Disconnect and history offer, the EV Split switch — it
  now says EDF on an EDF account, where it said Octopus. Octopus's own features (the Home Mini, the 6-hour
  cap, Agile's rounding) keep Octopus's name. With no supplier API, the EV Split switch no longer promises
  a supplier's split.
- **Octopus Agile in your region, on any supplier.** Octopus publishes Agile's prices to anyone, so an EDF
  account's Overview now shows them, as **Octopus Agile**, fetched from Octopus without your details. Before,
  the card stayed empty and EMT asked EDF for Octopus's products several times a day.
- **The Home Mini is looked for on Octopus accounts only.**
- **EDF's bills are asked for.** EMT read every half-hour of an EDF account as another supplier's, so it
  never asked EDF what a GoElectric half-hour cost, and the heatmap showed each one as not on an agreement.
  It now reads them as your supplier's: the bills are asked for, back over your GoElectric agreement, and the
  heatmap shows each half-hour waiting for or settled by its bill.

- **EDF GoElectric is priced as an Intelligent tariff.** A smart-charge slot outside the overnight hours is
  priced at the off-peak rate when your charger had one, as on Octopus's Intelligent Go, and EMT asks EDF
  for what each half-hour cost so its bill settles it. Before, GoElectric was priced by the clock alone, so
  a daytime slot stayed at the peak rate. Usage Stats names the tariff "EDF GoElectric".
- **EDF's export is priced.** EDF doesn't publish its export tariff's rates as Octopus does, so EMT had no
  export rate and said so at every refresh. It now reads the rate your EDF account states for your export
  meter, and says once in the log that it did.
- **A failed rate fetch keeps the last rates.** When Octopus answered the import's rates but not the
  export's, EMT dropped the export rates it had while its log said it was keeping them. It keeps them now.
- **EDF, in a limited way while it is tested.** EDF runs on the same platform as Octopus. Choose **EDF** in
  the setup and sign in with the email and password you use on EDF's website: EDF changes its API keys
  without warning and the new one can't be read back, so EMT doesn't use one, and never creates one (a new
  key would cancel any other app's). The password is kept in a private file, never in EMT's backups or a
  support file, and never shown again. EDF's IOG goes through the same rules as Octopus's; how EDF bills a
  daytime dispatch is still to be confirmed. EDF's PDF bills are read as Octopus's, and where one doesn't
  read, the log says which part of the layout didn't match, with no figures.
- **A refused login or key says so on every page.** If your supplier refuses EMT's credentials — EDF after
  a password change, or an Octopus key that was revoked — a banner says so and links to the form to enter
  them again. A refused EDF login is never tried again until you do, so EMT can't lock your account. Your
  meter keeps recording meanwhile, and settlement catches up once you're back in.

## [2026.12.2] — 2026-12-03

- **Solar inverters and their strings.** Settings → Site → **Solar** now holds your panels as inverters: each
  with a name, a total yield sensor and a total PV power sensor where it has them, and a **string** for each set
  of panels on it with sensors of its own. An inverter without a total sensor is its strings added up. Add as
  many inverters as you have; the Site's yield is theirs added up. Your yield sensor and PV power sensor become
  an inverter called "Solar", with everything EMT holds for them kept.
- **Usage Stats stacks the strings** that have a yield sensor inside their inverter in each Solar yield bar;
  inverters stand side by side. Before the strings' sensors started, the inverter's own total shows as **rest
  of** it, so a month the strings started part way through still shows it all; where the strings report,
  nothing is added on top. "Rest of" appears only in a period that has some. An inverter whose strings have no
  yield sensors shows its total alone. The hover gives each inverter's total beside its strings', and the
  table has a column for each string, each inverter's total where you have more than one, and **Total**.
- **History sensors**, as a device has them, for an inverter's total and for each string: older sensors for
  its history, in the order they started, newest first — or yours, if you move them. Where they overlap, the
  newest wins, unless it reads 0 where an older one has a figure. Each shows the days it holds, the days used,
  where the next newer sensor takes over (from its first reading), and "no readings since" where one has
  stopped while a newer one reports. **Set an end date** on one still reporting after it was replaced. Change a sensor and EMT offers to keep
  the old one as history. Nothing is fetched from Home Assistant again when you do.
- **PV on Live Power follows the inverter.** Choose the **battery on each inverter**: its card's PV dial shows
  that inverter's total, as the one PV dial did. With one inverter and one battery they go together without
  asking. An inverter with no battery has a Solar card of its own, and one with two or more strings that
  have PV power sensors has a card with a dial for each string.
- **Removing is a labelled ✕ Remove button**, as for devices, asked in EMT's own dialog, and a save Settings
  refuses now says why in the Solar card and keeps your changes, instead of looking saved and coming back on the
  next visit.
- **Archive an inverter** you replaced, or the panels of a house you moved from, as you archive a device: from a
  date, with an optional reason. It stops syncing and leaves Live Power, and its history stays in Usage Stats as
  its own inverter, named with its date, in the periods it has yield. **↩ Unretire** brings it back. A
  replacement can reuse the old inverter's sensors: the figures before the date go to the old one, those from it
  to the new one, never both. When EMT has found a house move after an inverter was set up, the Solar card offers
  to archive it at that date; it never archives anything by itself.

## [2026.12.1] — 2026-12-02

- **A click on the carbon heatmaps no longer opens the half-hour's pricing.** On gCO₂ and gCO₂/kWh it
  showed the cost, rate and export, and nothing about carbon. Now, on every Charts heatmap, a click or tap
  picks the cell: it is outlined, and its details show (on kWh the import and export, on gCO₂ the grid's
  intensity too). A day's total gives the day's import and export.
- **On a phone, touch and hold a heatmap cell, then slide** to read each half-hour without scrolling, as
  in EMT-Lite. The details sit just under the times, and Android phones give a tick of vibration on each new
  cell.
- **Estimates are hatched on the kWh heatmap.** With Octopus, a half-hour whose import or export is not
  final yet is hatched amber while it waits to settle, and red once it needs a look. A click on one, or on a
  missing half-hour, opens its pricing and the way to Data Management, and a day with any of them offers the
  day there. Elsewhere a click no longer opens the pricing; a right click still does.
- **The EV rate line no longer jumps to peak while the car is unplugged** (#277). On an Intelligent
  Octopus Go day the EV line sits at the off-peak rate outside a dispatch, but a charger's meter that
  ticks with no car charging (a Zappi's 0.01 kWh step) lifted it to the peak rate for that half-hour, at
  scattered times. A half-hour now counts as a charge on the line from 0.05 kWh, the floor EMT already
  uses for "no evidence of a charge". The bars and costs are unchanged.
- **Rate lines can wait to be asked for on the Billing charts.** In Charts → ⚙︎ → Bar colours, each meter's
  row — the house, each device, and Export — has a **Show on Billing charts** switch beside its rate line.
  Switch one off and that meter's rate line starts hidden on the Billing tab's day charts: it is still in
  each chart's legend, struck through, and clicking its name there draws it. Every switch starts on, so the
  charts are as they were until you choose. No other chart changes. The choice goes into the eras & colours
  file, and a file made before it imports without changing yours.

## [2026.12.0] — 2026-12-01

The first release of EMT. It follows the public beta, `2026.11.0b1` to `2026.11.0b33` from this repository and
`2026.11.0b34` to `2026.11.0b40` from EMT (beta); coming from `2026.11.0b33`, everything below is new to you.
Betas now come from EMT (beta) only, and this repository takes releases.

- **Backups restore forward.** A backup made by this release, or by any beta since 10 October, restores into
  this version and every later one.
- **An Ohme boost no longer uses the 6 hours.** With the official Ohme integration, EMT already priced a
  half-hour at peak when the charger's Charge mode read Max charge, but kept nothing of it. Later, a boost in
  a half-hour Octopus had planned looked like a paused smart charge, and it counted toward the 6 hours. Now
  EMT records the boost as the charger reports it, so the 6 hours leave it out, the car's share of it is
  priced at peak, and the Smart Charging card shows it as a boost. Without the official integration EMT
  still judges from Octopus's dispatches. **dan-r's HomeAssistant-Ohme is no longer read**: it was archived
  in March 2025, and the official Ohme integration has been in Home Assistant since 2025.1. If EMT finds
  dan-r's sensor, Settings and the log say to install the official one. And should the official integration
  change what it reports, a charge mode or charger status EMT does not know, Ohme entities with no Charge
  mode EMT recognises, or a charge plan it cannot read, the log now says so once, naming the entity and the
  value, where before EMT carried on quietly.
- **A bump's last trickle no longer counts as half an hour of the 6.** The Smart Charging card and the
  Overview's EV card count charging time from each half-hour's energy and the charger's power, and took the
  power from the charges left once a bump was set aside. When a bump ended with a few hundredths of a kWh in
  its last half-hour, that trickle was all that was left, and it counted as a full 30 minutes. The power now
  comes from all the day's charges, bump included, so the trickle counts the seconds it took. The same count
  sets where the 6 hours run out for the car's price.
- **Solar yield in Usage Stats.** With solar panels, set the Site's new **Solar Yield Sensor** — the kWh
  total HA's Energy dashboard takes for solar production — and Usage Stats gains a **Solar yield** view
  beside Devices: what the panels made each half-hour, day, month or year, and with **Export** ticked the
  grid export below the axis. EMT reads the sensor's history from HA's statistics, so the chart reaches back
  as far as HA has kept it: the last ten days or so to the half-hour, older days from HA's hourly figures
  with each hour split in two (the hover and the table say where). The yield is never part of the bill or
  the devices. The **Solar / PV Power Sensor** moves from the battery to the Site too, so a home with panels
  and no battery can have its PV dial on Live Power: on the battery's card as before, or a Solar card of its
  own. A PV sensor set on a battery moves to the Site by itself.
- **The car on the charts: Octopus's split or your charger's meter.** With an EV charger set up, Billing's
  day charts and Usage Stats now have an **EV Split** switch, which redraws the page in place. On (the default), a half-hour Octopus has
  split shows the car as Octopus split it, as the bill card and EMT-Lite do; until Octopus splits it (today,
  and usually yesterday) it shows your charger's reading. Where your battery charged from the grid while the
  car did, Octopus's car and the battery's meter can claim a few hundredths of a kWh more than the
  half-hour's import, and the battery is now the one cut to fit: the charts cut the car, which left it
  neither Octopus's figure nor your charger's. Off shows the car as your charger read it, the battery as its
  meter read it, and the house the rest. The Overview and Insights show the car as the switch on does, and the
  Overview's rows now add up to its Total Import (its battery kept its whole figure beside Octopus's car). The
  bill card always shows Octopus's split, and the import and its cost are the same either way. EMT now stores
  both views as it settles each half-hour, so every page shows the same figures; after the update it works
  them out over your history once, in the background. The help's EMT-Lite link now goes to its site.
- **Billing's day charts: the cost on the hover.** Hovering a half-hour gave each bar's kWh only. Each now
  has its cost in brackets after it, and the hover's last line is the half-hour's total import and its cost.
  A half-hour not priced yet shows no cost.
- **The re-pricing banner no longer waits on Octopus that is not connected.** After restoring a backup
  made under another Octopus account, EMT leaves the connection off until you reconnect, so the history
  can't be re-priced; the banner still said "Finishing your upgrade" with a count of days that never
  moved, and the daily backup copy waited on it. Both now wait only while Octopus is connected.
- **The bill card matches an Agile statement.** Octopus prices each Agile half-hour at its rate × its kWh
  rounded to 0.01 kWh, so a half-hour of a few watt-hours — a home running from its battery has hundreds a
  month — costs nothing on the statement. The bill card, and the Overview's This Bill, now round the same way
  on Agile and Agile Outgoing, and match the statement. What EMT keeps, and Usage Stats, stay the meter's
  measured kWh, so on Agile the two can differ by tens of pence a month: a new section of *How EMT counts*
  explains which to compare with your statement. Intelligent statements charge Octopus's own cost, as before.
  The Billing tab's period list rounds the same way, so each label matches its card, and on Agile This Bill
  has a small **?** saying its lines are the meter's. Today and This Year stay what you used.
- **Retry settlement asks for the bill too.** The settlement pill's *Retry settlement* fetched the meter's
  half-hours and stopped there: a day it settled stayed an estimate until the hourly check asked for its
  bill. It now asks for the bill straight after, and the pill says "Asking Octopus…" until both are in.
- **Rate brackets: Import & export.** Where you export, the picker offers both at once, first in its list: import above the axis
  and export below, each in its own colours, with a section each in the table. In Cost the bars are money —
  above the axis what you paid, below what you were paid — so a plunge's credit sits below with the export.
- **Usage Stats: Period or Span, then the bars.** The period row was HH, Daily, Monthly, Yearly and Span,
  with Day, Month and Year under Span only, and Flow renamed the buttons. It is now **Period** or **Span**, and
  one row for what each bar holds: **HH**, **Day**, **Month** or **Year**. Under Period, HH shows a day, Day a
  month, Month and Year the years, picked in the row below as before; a span's bars are a day, a month or a
  year. Your view is remembered as it was. Each group of buttons has a rule between it and the next.
- **Usage Stats: Running total by the day, the month or the year.** As HH has: the net so far from the first
  bar, drawn on its own axis; its last point is the table's Total. With many bars (a span by the day) the Net and
  Running total lines drop their dots and thin, so they read as lines.
- **A slow moment no longer restarts EMT's work.** On an SD card, saving can hold EMT for 20 seconds or
  more; Home Assistant may drop the connection meanwhile, and on reconnecting EMT ran its whole startup
  again, which held it as long a second time. It now reconnects and carries on, and runs its startup
  again only when Home Assistant itself was down.

## [2026.11.0b33] — 2026-11-23

**The last beta here.** EMT's first release, **2026.12.0**, comes to this repository on 1 December 2026,
and every install from it updates to that. Betas after it come from a separate repository,
[EMT_beta](https://github.com/RGx01/EMT_beta): a separate add-on, "EMT (beta)", installed beside or
instead of EMT; your data moves across with a backup and a restore.

- **The Agile cards show everything published.** They ran 24 hours either side of now, so once tomorrow's
  prices were out (about 4pm) the last few hours to 23:00 tomorrow — the evening peak — were cut off. They now
  run from 24 hours back to the last published half-hour.
- **The Overview's text is 12px at least.** The power cards' charts, their axes and legends, the gauges'
  units and every card title were 9–11px; none is under 12px now, and the expanded cards follow. The Meter's
  reading is the car's size and stays on one line, and the gauges' tiny end labels (Export/Import, Out/In, 0)
  are gone — the reading, its sign and the Meter's pill already say which way the power is going.

## [2026.11.0b32] — 2026-11-22

- **A hidden Agile card comes back up to date.** Hiding an Agile card stopped EMT fetching its prices, so
  shown again it was a day behind, and the link at the foot of the page could fail to bring it back at all
  until a hard refresh. EMT now keeps both directions' prices whatever is hidden — hiding only hides — and
  the page never reuses an old answer from the browser's cache. In Safari a card shown again, Agile or any
  other alone in its row, stayed invisible until the page was reloaded; it appears at once now.
- **Usage Stats: zoom.** A bar in the data table's heading is a window on the chart: drag either end to zoom
  from that side, the middle to move along, ↺ to see everything again. The table follows it.
- **Usage Stats: Rate brackets' colours in month order.** Ordered by Month, the brackets' legend lost its colours
  and pointing at a bracket did not pick it out. Both work again.
- **Usage Stats: Month order separates the months.** On Monthly, ordered by Month, a line now separates each
  month's group of bars, and the Net line runs within a month instead of joining it to the next.
- **Usage Stats: Span by the day, the month or the year, and by Month.** A span's bars can be a day, a month or
  a year each, and grouped by month across the years as Monthly's can.
- **The car's 6 hours on its Overview card.** On Intelligent Octopus Go's capped agreement (IOG-SMB), the EV
  card shows today's noon-to-noon allowance beside its gauge: about how much smart charging has been used, how
  much Octopus's current plan would add, and how much is left — or how far the plan runs over — with the next
  planned window. These are EMT's estimates, counted as the Smart Charging card counts them.
- **A heat pump's outdoor temperature.** Give your heat pump an outdoor temperature sensor in Meter Config and
  its Overview card shows a temperature gauge beside its power, and its chart draws the temperature since
  midnight, today over yesterday, on a scale of its own. A °F sensor is shown in °C.
- **Today against yesterday on the Overview's power cards.** The 🏠 Meter card (was Live Power) shows your
  import and export since midnight, today's line over yesterday's, export below the line. Each device card
  shows the energy its power sensor measured since midnight; a battery or a V2X car shows what went out, below
  the line, as well as in. A battery with a charge sensor switches between its charge and its energy. Point at
  a chart (or tap it) for the figures at that time; the expand button opens a card large, with its times and
  scale. The compact button on any power card shows them all as gauges only. The gauges are smaller and line
  up across the row, the Meter's import/export pill sits beside its gauge, and a battery's level stands upright
  beside its inverter and solar gauges, which are now the same size.
- **Arrange the Overview.** The Overview's cards now sit in rows: Power (the Meter and your devices), Grid
  and carbon (the generation mix, carbon intensity and the 48-hour history together), Smart Charging, Agile
  import and Agile export prices, and the cost cards. Unlock the padlock at the top of the page and drag the
  rows, and the cards along each row, into place; while it is unlocked a gentle wave runs down the rows now and
  then (not if your device asks for less motion). When the Power row's cards do not fit on one line, they
  split evenly, three and two rather than four and one. Carbon Intensity no longer grows and shrinks beside
  the gauges, a hidden card's neighbours fill its place, and the 48-hour history fills the height of its row.
  The compact button on any cost card shows them all as a total each, on one line. The Agile chart is drawn
  at its card's size from the start (on a Pi it could load stretched until expanded).
- **The Overview's bill card shows the Billing tab's total.** The two worked out the same money with
  different rounding: the Overview rounded each day to the penny and added up the days, the Billing tab
  rounds once, as your Octopus statement does. They could sit a few pence apart (£19.86 against £19.88).
  The Overview's *This Bill* now shows the statement figure. Today and This Year are unchanged.
- **Backups wait for a device's history rebuild.** *Backup now* is refused while *Rebuild history* or
  *Replace history* is running, saying which device, as a backup then would hold its history half done.
  The nightly copy waits for it too, unless the last copy is two days old.
- **A device's history rebuild that was cut off says so.** If EMT restarts, the power goes, or a backup
  taken mid-rebuild is restored while *Rebuild history* or *Replace history* is running, the device's card
  now says the rebuild was cut off and that *Rebuild history* finishes it. Before, a part-done history
  looked finished. The run is in the undo list from its start, so it covers what was written.
- **Restoring a backup stops a device's history rebuild first.** A restore while *Rebuild history* or
  *Replace history* was running let the rebuild carry on: it went on writing the old database during the
  restore's checks, and could, with the timing against it, have written into the restored one. The restore
  now stops it first (and says so if it will not stop), and afterwards the device's card shows the
  restored history, not the stopped run's error. *Rebuild history* finishes a rebuild that was cut off.
- **Your car is its own line beside a battery too.** On Intelligent Octopus Go with no EV sensor in EMT,
  the car shows as an "EV" line, from Octopus's split and its dispatches. With another device set up — a
  battery, a heat pump — the Overview and Billing's day charts showed it, but the Bill card's breakdown,
  Usage Stats and Flow left it inside Direct import. Every view now shows it the same way. Bill totals do
  not change.
- **Insights counts a charge Octopus billed to your car.** On IOG-SMB, where Octopus's bill splits house
  and car, a charge it put on the car that EMT had no dispatch for stayed in the house on Insights'
  carbon figures. It is the car's now, as on the bill.
- **EMT talks to Octopus at its new address.** Octopus has moved its API to `api.oegb-kraken.energy`; EMT
  now asks there for your history, rates and bills. The old address still answers for now, and nothing
  else changes: the same API key, the same data.
- **A change to Octopus's rates feed is said, and your rates are kept.** If Octopus's rates feed answers
  with no rates for a tariff that had them, or with rates EMT cannot read, EMT now says so in the log
  (`kraken_rest_drift`), and keeps the rates it had rather than dropping them. Before, the import's rates
  were dropped and the "tariff not supported" banner showed, and an export tariff's went quietly.
- **A heat-pump tariff keeps the car's split.** Octopus has added a heat-pump band to its tariffs.
  If a heat pump's use arrives in Octopus's house/car breakdown under a name EMT did not know, EMT set
  aside that half-hour's whole breakdown, car included. It now counts the heat pump as part of the house,
  says so in the log the first time, and keeps the house's own rate apart from the heat pump's.

## [2026.11.0b31] — 2026-11-21

- **Billing shows a new half-hour without a reload.** Opened or reloaded just before a half-hour arrived,
  Billing (and Heatmaps) could miss it until something else changed, often the next half-hour, and the refresh just after
  each half-hour only redrew what was already on the page. Billing now takes each new half-hour within
  about a minute, however recently the page was opened.
- **The Overview's cost cards keep up.** Today, This Bill and This Year updated once, a minute after each
  half-hour, so a half-hour EMT finished later than that, or a bill arriving in between, waited half an
  hour to show. They now update within about a minute of anything changing.
- **The settlement pill is on the Overview too.** The pill at the top of Charts that counts half-hours still
  waiting for Octopus (their kWh, their bill, their split) now shows at the top of the Overview as well,
  and works the same: a click opens Data Management on them, a right-click or long press retries
  settlement.

## [2026.11.0b30] — 2026-11-21

- **EMT pauses less on an SD card.** Every ten seconds EMT checked for devices' half-hours that were waiting
  on a later reading, and did it by reading your whole history, so a busy SD card could hold EMT for
  seconds, once for over three minutes. It now looks only at those half-hours, of which there are usually
  none.
- **Charts keeps what you chose when you come back to it.** Returning to Charts from another page, three
  choices could quietly reset: Running total's year start (a tariff or an era) went back to 1 January, a
  year ticked before the first calendar year of your data came back unticked, and Rate brackets' device or
  Export went back to Import. They now stay where you left them.
- **EMT no longer reads a field Octopus is retiring.** From May 2027 Octopus is removing the field
  that said whether a smart charger or car was set up, and EMT has warned about it at every start
  since 17 November. It now reads the device's state instead, and still picks the same charger
  for your planned charges, plugged in or not, when the account lists more than one device.
- **The carbon backfill stops warning every day about half-hours that have no carbon figure.** The Carbon
  Intensity API has nothing for some old stretches, so EMT asked for them again each day, filled nothing and
  logged a warning, for ever. A half-hour that comes back empty on three days is now set aside: EMT stops
  asking for it, says so once in the log, naming the stretches, and charts show it as missing, as before.
  Newer half-hours without carbon are still fetched, and changing your region asks again.

## [2026.11.0b29] — 2026-11-20

- **Signing in to one EMT no longer signs you out of another on the same machine.** A browser keeps one
  set of cookies for a machine, whatever the port, so two EMTs on one box (a test copy beside the real one)
  shared their sign-in cookie, and each sign-in replaced the other's. Each EMT now keeps a cookie of its
  own. After updating, sign in on EMT's own port once more.

## [2026.11.0b28] — 2026-11-20

- **Signing in on EMT's own port works when Home Assistant's local address is set wrong.** EMT sent your
  browser to the local address set in Home Assistant (Settings → System → Network). Where that said
  `https://` but Home Assistant answers plain HTTP, the browser could not connect. The sign-in page now
  tries that address, then this machine's port 8123 over HTTP and HTTPS, and uses the first that answers.

## [2026.11.0b27] — 2026-11-20

- **A device renamed on Settings is renamed on the charts.** Usage Stats, Flow, Running total and Spiral
  kept the old name until some day's figures changed, which on an Octopus-only setup could be a day. They
  now redraw with the new name as soon as you save.
- **The Data Management heatmap's key is easier to read.** It now starts at the left, and hovering an item
  shows that colour as a cell of the grid, at the grid's own size, so a hatch looks as it does on the
  heatmap.
- **The direct port no longer takes Home Assistant's sidebar headers from just anyone.** EMT believed a
  request came through Home Assistant's sidebar if it said so. Now it believes that only from Home
  Assistant's own Supervisor; a request to port 8098 is always a direct one. This is the first step
  towards a login on that port.
- **Port 8098 asks you to sign in with Home Assistant.** Opening EMT directly on its port, rather than from
  Home Assistant's sidebar, now takes you to Home Assistant's own sign-in, two-factor included, and only a
  Home Assistant administrator gets in. You stay signed in on that browser for 30 days, through restarts
  and updates, and **Sign out** is at the foot of the sidebar. Every change made on that port must come from
  EMT's own pages. The sidebar is unchanged. On standalone Docker, set `HA_PUBLIC_URL` if Home Assistant
  runs on another machine or port from EMT's; `EMT_DIRECT_LOGIN=off` turns the sign-in off.

## [2026.11.0b26] — 2026-11-19

- **Yesterday's export no longer reads as a gap after an import.** Importing your history before Octopus
  had settled yesterday's export brought that day in with no export figure, and Data Management showed it
  hatched red, night included, as if Octopus would never send it. It now waits, amber, like any half-hour
  Octopus hasn't settled yet, and only reads as a gap once it's older than Octopus takes.

## [2026.11.0b25] — 2026-11-19

- **The Agile cards show your power under the prices.** On the Overview, with a power sensor, the Agile
  import card draws what you imported over the last 24 hours, and the export card what you exported, as a
  line on its own kW scale on the right. Hovering a half-hour gives its price and its average power.
- **Flow shows the house at its own size, and the export growing out of it.** The house's box was
  drawn as tall as the export when the export was larger, so a house that imported little looked as
  big as what it exported. The house is now as tall as its own import, and the export flows out of it,
  widening or narrowing to the export's size. In Cost the export's price bands come back together in
  one Export bar; in kWh and CO₂ the export goes straight to it. The bar and the Grid are each named
  with their total.
- **Flow shows the standing charge by its daily rate.** With Inc. standing charge, a span where the
  standing charge changed showed it as one amount; it now goes through each rate it was charged at,
  as the import goes through its price, and hovering a rate says how many days it was charged.
- **Running total's Lifetime line marks your tariffs' price changes.** With Tariffs ticked, a dot sits on
  the line where each tariff started and where its unit rate or standing charge changed, import and
  export, as on Year by year, and the tariff band above has a tick at each change. Hovering the band
  shows the prices from the day under the pointer. Agile and Tracker, whose prices move every half-hour
  or day, mark only where they started, on Year by year too.
- **Your eras and chart colours can go to a file and come back.** Data Management → Backup & restore can
  download your home's eras and every chart colour and rate line as a small `.json` file, from the
  database or from any kept backup, and import one on any EMT, on this machine or another. An import
  shows what it will change first; its eras replace yours, and each colour goes to the meter of the
  same kind (the house, export, an EV, a battery; the first of a kind to the first), so a theme can be
  shared between homes whose devices have different names.

## [2026.11.0b24] — 2026-11-18

- **More of the half-hours left waiting for a bill get one.** On some days Octopus answers a request
  that starts at midnight with no costs, for the day and for the month alike, though it has them.
  When the day and the month leave a half-hour without a cost, EMT now also asks from noon the day
  before to noon (or noon to noon the next day), and Octopus answers that. A night Octopus cannot
  cost in any request stays waiting; importing that month's statement settles it.

## [2026.11.0b23] — 2026-11-16

- **Octopus's costs come back for half-hours EMT kept asking about.** Asking again, and the nightly
  check for bills, asked Octopus a window running from half an hour before the day to three hours
  after it, and Octopus answers a window like that with no costs. Both now ask exactly the day, then
  exactly the month, as the import always has, so the half-hours left waiting for a bill get one.
- **EMT no longer reads a field Octopus is retiring.** Octopus is removing a smart device's `provider`
  from April 2027. EMT used it only when a device had no make, so it now goes by the make alone; the
  charger whose planned charges EMT reads is picked as before.

## [2026.11.0b22] — 2026-11-16

- **Usage Stats lists your export tariffs as well as your import ones.** Span, the Running total's year
  start, and the Running total's tariff band and dots showed only the import tariffs; each export tariff
  now has its own entries, under its own heading in the pickers and its own band on the Lifetime line.
- **Rate brackets and Running total pick what they show in the same place.** The choice of import,
  export or a device now sits first on the row below the toolbar, just before the Span or year-start
  picker, in both views; Rate brackets' "Whole meter" is now "Import", as Running total already said.
- **A Span stays a Span after a look at Running total.** Going from Devices or Rate brackets on a Span to
  Running total and back showed Yearly instead; it now comes back to the Span you left.

## [2026.11.0b21] — 2026-11-15

- **A v4 backup is no longer refused over a few half-hours whose car/house split doesn't add up.** v4 kept
  the split twice, and the two could disagree. Up to ten such half-hours now come across with the split v5
  uses, and each is named in the log and in a support file, so it can be looked into.
- **A device is the kind you set it to, whatever it's called.** Charts, Usage Stats and Settings told
  the EV apart partly by its name, so a battery or heat pump whose name happened to contain "ev"
  (`battery_level`) could be taken for the car, and a second car's price line on Billing followed the
  house. Each device is now what its type says; the name is only read for a device with no type.

## [2026.11.0b20] — 2026-11-14

- **The EV's price line on Billing no longer follows the house when the car isn't charging.** On an install
  set up in v5, the day chart drew the car's line on the house's price all day on Intelligent Octopus Go,
  instead of resting at the off-peak rate between charges as it does on a v4 import. Only the line was wrong;
  the bars, costs and bills were right.

## [2026.11.0b19] — 2026-11-14

- **A v4 backup with Intelligent Octopus Go history is no longer refused over a sliver of house.** When EMT
  moved a half-hour's car/house split to Octopus's bill and the bill left almost nothing for the house, the
  house share's price strayed by a fraction of a penny and the import refused the whole backup. Each such
  half-hour now keeps one price for both shares, and costs what it did.
- **A refused v4 import says which half-hours.** The log names the first few with their figures, so a report
  is enough to look into without the backup.

## [2026.11.0b18] — 2026-11-10

- **A support file hides your site name too.** People often name the site after the house. With *Hide my
  meter and account details* ticked, every site name EMT holds, including your home eras' and an old
  address's, now becomes a placeholder like the MPANs and account number.
- **The support file says what it still holds.** The dialog, its help, BETA.md and the issue forms now say
  that anything attached to a GitHub issue can be downloaded by anyone, and that the file still holds your
  usage and costs, device names and the log, with a way to report a problem without posting it.

## [2026.11.0b17] — 2026-11-10

- **EMT is now a public beta.** Anyone can add it to Home Assistant and try it before its first release; the
  README and BETA.md say how, and what to send back.
- **Home eras can be added again after closing the window mid-way.** Closing it with ✕, a click outside or
  Escape while adding an era left "+ Add an era" hidden, so the next time it offered Edit only, until an edit was
  cancelled. It now opens with the button every time.
- **A v4 backup too old to restore now says what you can do whatever v4's add-on store offers.** It said to open
  the backup in the last v4 release first, which helps only while Home Assistant can still install v4. It now
  says to update v4 to 4.5.23 or later if the store still offers it, and otherwise to bring back about two years
  of your history from Octopus. A backup holding prices in pence now asks you to open it in v4 again, which works
  with the v4 you have.

## [2026.11.0b16] — 2026-11-07

- **Any card on the Overview can be hidden.** Each one now has the hide button the Agile cards have, including the
  live gauges, your devices and the Today, This Bill and This Year cards. Hiding applies to everyone using this EMT,
  and a link at the foot of the page brings a card back.
- **The Smart Charging card no longer calls your earlier charges "outside a smart charge".** Octopus only gives
  recent dispatches, so after a fresh install every night before EMT's first check read that way, in red, and the
  6-hour bar on the first night was far too low. Those nights now come from Octopus's split of your bill, as
  ordinary charges with their bars, cost and share of the 6 hours.
- **The card's "Also charged outside a smart charge" line stays with its charge.** It showed the latest such run in
  the last 7 days, even under a charge days later. It now appears only for the same noon-to-noon day.
- **Repairing a gap no longer re-prices your whole history.** Filling 13 half-hours started a walk over every day
  you have, under a banner saying "Finishing your import". A repair now prices only what it filled, with no banner.
- **The re-pricing banner no longer tells you to avoid restarting.** A restart is safe, because the walk carries on
  from where it stopped. It also now says "days of history left", as that count is not a time estimate.
- **Agile cards now show tomorrow's prices.** EMT looked for prices up to midnight, but Agile's day ends at 23:00,
  so it kept asking Octopus through the night and had used all its tries for the day by 04:30. When tomorrow's
  prices came out at about 4pm, it had none left, and the card stopped at 23:00 tonight. It now asks once they
  are out, and tries made earlier in the day can no longer use up the ones that fetch needs.
- **Agile import and export have a card each.** Each has its own scale, the price now, its best hour, and what
  your last 30 days would have come to.
- **The Agile cards can be expanded and hidden.** Hiding one applies to everyone using this EMT, and it stops
  asking Octopus for those prices. A link at the foot of the Overview brings it back.
- **Billing History says when it is taking a backup.** Saving, adding or deleting a period, and applying a site
  change, all take a backup first. Each now says so while it works. Apply had shown nothing and could be pressed
  twice, and Escape could close the dialog during a save.
- **The rest of EMT says so too.** Finishing the setup wizard, saving a postcode, rebuilding a new device's
  history, deleting a device, applying a re-fetch and saving sites before an import all now say they are backing up.
  A postcode save and the rebuild could also be pressed twice, which took a second backup.
- **Filling a gap no longer says it is backing up.** It said so, but a gap fill takes no backup.

## [2026.11.0b15] — 2026-11-06

- **Save Config shows when there is something to save.** It is dimmed until you change a setting, then lights up.
- **Rate brackets' legend takes one row on Agile.** More than a dozen brackets now show as a single colour scale
  instead of a key each. Hover a colour to name its bracket and pick it out in the bars. Tariffs with fewer
  brackets keep their named keys.
- **Save Config says what it is doing.** A save takes a backup first, which took a moment with nothing on screen.
  EMT now says so while it works, and the button can't be pressed a second time, which took a second backup.
- **Removing a device's read sensor asks if it was wrong.** If it was, the history it left is wrong too. After the
  save, EMT says so and offers Clear history there and then.
- **History imports ask Octopus for 30 days at a time, not 60.** The first 60-day ask often timed out on
  slower accounts, which cost one tester 8 minutes of a 20-minute import before EMT asked for less.
  Gap fills ask the same way.
- **The half-hours with no usage figure can be filled, this time from a click.** They showed as missing, but
  clicking one showed its details and only Re-fetch, which cannot add the figure. It now offers Fill this gap.
- **A device can go without a read sensor.** A battery whose inverter reports no grid charge can now be
  set up with the read sensor empty, or have a wrong one removed. It keeps its Overview card and its charge
  counts in the house. EMT no longer warns about a sensor that has gone, and **Clear history** on the
  device's card removes what the old sensor recorded, after a backup, and gives that usage back to the house.

## [2026.11.0b14] — 2026-11-06

- **The last half-hours with no usage figure can be filled too.** A half-hour that had Octopus's settled
  figure but no usage of its own showed as missing on the heatmap, while the gap fill said there was
  nothing to fill, and its kWh was left out of your totals. Both now agree it is missing, and filling
  it puts the kWh back.
- **Billing charts mark a rate with a line.** In the legend and the hover, a rate was a box, and a bar
  was a box with a white outline, so they were hard to tell apart. A rate is now a line, dashed where
  its line is, and a bar a plain block.
- **Billing charts keep your place when new data arrives.** The page redraws itself when data changes,
  often as you come back to it. It used to jump back to where you were when the redraw began, and close
  any data tables you had open, which moved you further still. It now stays where you are, tables open.
- **Billing charts stop pushing you back as they load, in Safari above all.** A day grows when its figures
  arrive. If that day was above where you were reading, everything moved down the screen, so scrolling
  straight after arriving could throw you back. What you are reading now stays still.
- **Billing and Usage Stats remember your place.** EMT rebuilds these pages each time you visit them, so
  you always started at the top, with your data tables shut. Come back now and you are where you left
  off, tables open, unless you have already started scrolling. This lasts as long as the browser tab.

## [2026.11.0b13] — 2026-11-05

- **A battery is no longer flagged for counting solar because of missing usage.** The battery check
  compares what the battery charged with what the house took from the grid. Where EMT had no usage
  figure for a half-hour, it read that as nothing taken from the grid, so a battery charging from the
  grid overnight looked like it had charged from the panels, and its sensor was flagged. Half-hours
  with no usage figure are now left out of the check, and a flag they caused clears within the hour.
- **No more repeated errors for half-hours with no usage figure.** EMT re-checks a half-hour once Octopus
  settles it, and for one holding only its export that re-check failed, logged an error, and was tried
  again every time, without changing anything. It now runs.

## [2026.11.0b12] — 2026-11-05

- **A history import no longer skips its newest months when Octopus fails once.** If Octopus didn't
  answer for the newest two months of your usage but did for your export, the import moved on and
  never asked for those months again: they came in with export and no usage, and your devices' share
  of them showed as nothing. Each side of the meter now keeps its own place and asks again for what it
  missed, and the log says when Octopus didn't answer.
- **Half-hours with no usage figure show as missing, so you can fill them.** Where history already came
  in that way, it had a row for each half-hour, so Data Management showed no gap and nothing would ask
  Octopus again. A half-hour with no usage figure is now missing on the heatmap, in the gaps list and
  in Data health, and filling it fetches the usage from Octopus.

## [2026.11.0b11] — 2026-11-05

- **A history import keeps going when Octopus is slow.** On some accounts Octopus takes too long to
  answer for two months of half-hours at once, and the import asked for the same two months again and
  again, sometimes for hours without getting further. Now, each time a stretch fails, it asks for half
  as many days (down to a week), and keeps every stretch that arrives.
- **EMT says when a device's sensor is reading the whole house.** A device's sensor has to measure that
  device. Some inverters and clamps offer a reading of the house's whole grid import, which looks right
  but makes the device take the house's usage — and the battery check, which looks for a battery
  reading *more* than the grid, could not see it. EMT now compares each device with the meter: where it
  matches the meter's import in most half-hours over the last 30 days, it says so at the top of every
  page and on the device's card, and how to fix it. It changes nothing in your data, and *Keep this
  sensor anyway* clears the warning.

## [2026.11.0b10] — 2026-11-05

- **The export carbon setting works.** Settings has always let you count the carbon your export saves
  at a fixed intensity of your own instead of the grid's average, but nothing used it: every figure
  stayed at the grid's average. Now, if you choose *Custom fixed intensity*, your export's carbon in
  Usage Stats, Running total, Flow and Insights is counted at your figure, and the net carbon follows.
  With the default, *Grid average*, nothing changes.
- **Flow's CO₂ view shows what your export saved.** The export now flows out of the house, in green,
  to *Displaced by export*: the grid carbon your export saved. Before, it was left off the chart and
  only the figures above it gave it.
- **Span's list is simpler.** *Span* (in Devices, Rate brackets and Flow) now lists your tariffs first,
  then your eras grouped by kind, in the same order as Running total's year-start list. The chapters
  are gone: each was named after what started it, not what your home had then, so they were hard to
  read. Running total's year-start list now sits where Span's does, in the row under the buttons.
- **Flow's £ view shows each device's net cost.** On Agile, when a price goes below zero, each device
  that used power then is paid back, drawn as a flow out of it to *Plunge credit*. The device's block is
  its cost before that credit, so the net was nowhere on the chart. Now each device is named with its
  net cost, and hovering its *Plunge credit* flow does the sum: what it cost, less what it was paid back.
- **Help on a device's sensor.** A *?* on a device's *Import Channel* and *History from Home Assistant*
  headings opens new help: what EMT needs from a sensor, and how to fix one, from a sensor Home
  Assistant renamed to one that was wrong from the start. For a wrong one, it goes step by step: put in
  the right sensor, answer *It was the wrong sensor*, and replace the device's history from it.
- **Colours are set in one place.** The *Chart style* sections on Settings' device, Main meter and EV
  tabs are gone: every meter's colour and rate line is set on the Charts page, from its ⚙︎ menu, *Bar
  colours*, where they already were. Colours you chose are kept.

## [2026.11.0b9] — 2026-11-05

- **A new install's first day or two get their devices.** After the history import, EMT records live from
  its first reading, and Octopus fills the gap between a day or two later. Those half-hours had the
  meter's figures but no devices, so an EV's charging there counted as the house's. Now, when Octopus
  fills half-hours in, EMT splits out the devices from what Home Assistant recorded. **On b8 or
  earlier:** press *Rebuild history* on each device's card to fill those days.
- **With a CAD, a new install's first day or two are there from the start.** If EMT reads your meter
  through a CAD in Home Assistant as well as Octopus's API, the history import now fills the half-hours
  between its last day and EMT's first live reading from what Home Assistant recorded. They show EMT's
  prediction, like every other day, until Octopus's figures and then the bill settle them, rather than
  appearing a day or two later. Any half-hour Home Assistant didn't record in full is left for Octopus
  to fill, as before. A CSV import does the same.
- **Flow in kWh and CO₂ shows where the energy went, without price bands.** The price bands now appear
  only in Cost, where they mean something. In kWh and CO₂ the grid goes straight to the house and each
  device. Hover a flow for its kWh, cost and carbon together, with its average price and grams per kWh.
  In CO₂, export isn't drawn: its carbon is what it displaced on the grid, which the figures above the
  chart now give as *Displaced by export*.
- **EMT stops asking Octopus questions it can't answer.** On a tariff that isn't Intelligent, EMT no
  longer asks for smart-charging dispatches every five minutes; Octopus could only say there's no
  device. An old tariff whose rates Octopus refuses is asked once, not at every rate refresh. And a slow
  history import no longer fetches your tariff's rates again each time it retries.
- **Economy 7 is priced.** With Octopus's API, an Economy 7 tariff had no rates, because Octopus gives
  its day and night prices without saying which hours are night. EMT now uses Octopus's own rule for
  smart meters: night is 00:30 to 07:30 UTC all year, which is 01:30 to 08:30 in summer. After a
  history import, EMT checks the rule against what Octopus actually charged you and says in its log
  if your meter seems to switch at other times.
- **No Export bill without an export meter.** On an account that only imports, Data Management showed an
  Export bill with every half-hour of your history "to look at", because setup had given the main
  meter an export channel with nothing to read. Export now appears only where there's an export
  sensor or Octopus knows an export meter.

## [2026.11.0b8] — 2026-11-04

- **Replace history no longer loses a device's history when Home Assistant doesn't answer.** In b7,
  *Replace history* dropped the old history first and then asked Home Assistant for the new sensor's.
  Dropping it held EMT busy for over a minute, long enough for Home Assistant's connection to drop, so
  the request went unanswered and the device was left with no history. Now EMT asks Home Assistant
  first and drops nothing unless it gets an answer, and it no longer holds everything up while it works.
  The device's card shows the replace from the moment you click, and its buttons wait until it's done.
  **If this happened to you:** press *Rebuild history* on the device's card. Your old history is also in
  the `pre-replace-history` backup.
- **Removing a device's rebuilt history works.** *Remove* on a device's card in Setup failed every time
  with "The undo failed". It now runs in the background, and the card says when it's done. Deleting a
  range of a device's data now also corrects the other devices' share of the house, which it was
  meant to and didn't. And removing a device no longer holds EMT busy while it tidies up, which could
  drop its connection to Home Assistant.

## [2026.11.0b7] — 2026-11-04

- **Flow's periods are named by what it shows.** In Flow, the period buttons now read *Daily*,
  *Monthly* and *Yearly*: a day's flow, a month's, and the years you've ticked. They were HH, Daily and
  Monthly, named after the bars the other views draw. Devices, Rate brackets and Running total keep
  theirs.
- **Setup keeps a battery's Solar / PV power sensor.** The setup wizard asks for a battery's PV power
  sensor, but never saved it, so the battery's card in Setup came up without it and the PV dial didn't
  appear. It is saved now. If you set up a battery before this, add the sensor on its card in Setup.

- **Importing your history rebuilds your devices' history too.** After you set up a device and import
  your history from Octopus or a CSV, EMT now fetches the device's history from Home Assistant and fits
  it into the imported half-hours, without asking. Before, it only offered to, the next time you opened
  Setup. It checks the sensor first, as *Rebuild history* does: if it reads more than your house drew, or
  far less, nothing is written and the device's card in Setup says why. Devices that already have
  history are left as they are.

- **You can replace a device's history after picking the wrong sensor.** Changing a device's sensor
  now asks why: Home Assistant renamed it, it's a new device, or it was the wrong sensor. Before, EMT
  assumed a rename. If it was the wrong sensor, EMT offers to replace the device's history once you've
  saved. It takes a backup, drops what the wrong sensor recorded and the history rebuilt from it, and
  rebuilds the device from the new sensor. The device's card in Setup has a *Replace history* button
  for the same thing, and shows which sensors its history came from, flagging any it no longer uses.
  Before, the wrong sensor's figures stayed: *Rebuild history* only fills half-hours that have none.

## [2026.11.0b6] — 2026-11-04

- **IOG-SMB history imported from Octopus gets its House/EV split.** After you import your history on
  IOG-SMB, EMT is meant to ask Octopus for each half-hour's House/EV breakdown, which is what settles
  the half-hour's price there. It only asked where it had seen the car charge, and imported history
  has no record of that, so it asked for none. The half-hours stayed light amber, and a smart charge
  Octopus billed off-peak in the day stayed at the day rate. EMT now asks for every imported IOG-SMB
  half-hour, newest first and paced, and settles each one as its answer arrives.
- **Flow shows your export by price, and plunges in Cost.** Your export now leaves the house through
  the price it earned, in the same 2.5p bands as your import, so on Agile Outgoing or Flux you can see
  what each price paid. In Cost, an Agile plunge's credit is drawn too: from whatever used the energy to
  *Plunge credit*, and paying to export at a negative price to *Paid to export*. Before, the credit
  was only in the figures above the chart.

## [2026.11.0b5] — 2026-11-04

- **IOG-SMB history waiting for its split is amber, not red.** After importing your history on
  IOG-SMB, a half-hour Octopus billed off-peak in the day showed red on the heatmap until EMT had
  fetched its House/EV breakdown. It is light amber now — *Octopus's cost is in, waiting for its
  split* — and turns green when the breakdown arrives.
- **The tariff you're on, when Octopus lists a blip.** EMT took the latest-starting agreement as
  your current tariff when every agreement had an end date — so on a fixed-term tariff, a
  zero-length agreement Octopus lists after it (an Agile blip on one tester's account) became the
  "current" one, and new half-hours took its standing charge. It now takes the agreement in force
  today.
- **Flow and Rate brackets agree with Devices on an EV charger.** With an EV device, the Devices view
  shows Octopus's split of the car where it has one; Flow and Rate brackets showed the charger's own
  reading, a little off, with the house off the other way. They show the same as Devices now.
- **Span, in Devices, Rate brackets and Flow.** Pick a stretch to look at: a chapter of your home,
  from one era's start to the next era's (and *Before the first era*); an era on its own, from its
  start to its own end or today; or a tariff, from its start to its end, with each stretch between its
  price changes under it. Devices and Rate brackets draw a bar a
  day for a span of up to two months, a bar a month beyond; Flow draws the span as one flow. In Flow,
  Span takes Yearly's place, which showed the same as Monthly.

## [2026.11.0b4] — 2026-11-04

- **Usage Stats → Flow.** Where the grid's electricity went, as a Sankey: from the grid, through the
  price it was charged (in 2.5p bands, the small ones together as *Other*), to the house and each
  device, with export leaving the house — in kWh, £ or CO₂, for the day, month or year on screen.
  Hover a flow for its kWh, cost and price; the table below lists every flow.
- **Rate brackets shows the car on an account with no devices.** Octopus's split of your EV was
  counted in the house there; it is a series of its own now, as in the Devices view.
- **A new account is offered its history.** Finishing the setup wizard on Octopus's API now asks,
  once, whether to bring in your history — up to the two years Octopus keeps. *Import my history*
  opens the import, which shows what it will fetch before it starts.
- **Data Management's *Whole history* menu is *History*.**
- **Running total: one legend, and a year keeps its colour.** The line view had a legend on each
  card; it now has the spiral's, one above the cards. And a year's colour no longer changes when you
  hide another year: each year has its own, on the line, the spiral and the legend.

## [2026.11.0b3] — 2026-11-03

- **Setting up a new account on Agile works.** Connecting to Octopus in the setup wizard waited for
  your tariff's whole price history before it answered — on Agile, years of half-hours — and gave
  up after 45 seconds, so the wizard stayed on its first page with "Could not connect" and never
  set up your meter. It now answers as soon as Octopus has, and fetches the prices after. The same
  applies to reconnecting in Settings.
- **Fewer requests to Octopus for your prices.** EMT fetched your tariff's prices from the day the
  tariff launched — on Agile, back to 2018, close to a hundred requests each time it refreshed them.
  It now starts from when your account joined the tariff, or your oldest recorded half-hour if that
  is earlier.
- **A new account keeps its supplier.** Setting up from scratch saved the meter and the site but
  not the supplier you chose.
- **A configuration that could not be saved says so.** Saving Settings could report *Saved* when
  the database refused the change; it now shows the error.
- **No "Finishing your upgrade" on a new install.** Connecting to Octopus before your meter was set
  up showed the upgrade banner, with "null days left".
- **The EV's colour reaches the charts straight away.** On an account with no EV device, a colour
  chosen on Settings' EV tab now redraws an open Usage Stats page at its next check, as a device's
  colour always did. Before, it waited until something else changed.
- **The Running total spiral has a legend** — each year in its colour, above the cards and in the
  enlarged view, and in the PDF.

## [2026.11.0b2] — 2026-11-02

- **Error messages say what happened, and nothing of yours.** When Octopus refuses or fails a
  request, the page now says so in plain words — *Octopus refused the API key — check it in
  Settings*, *Octopus's rate limit was reached; EMT tries again later*, *Octopus answered with an
  error (HTTP 404)*. Before, an import, gap fill or re-fetch that failed, or connecting in Settings,
  could show Octopus's own error text, which named your account number, MPAN or meter serial. Any
  other unexpected error says where and when it happened, and the log has the detail.
- **Backups are only ever read from the backups folder.** Restoring or listing a backup checks its
  name the way downloading and deleting one always did.

## [2026.11.0b1] — 2026-11-02

**The first beta**, for a few invited testers (see [BETA.md](BETA.md)): EMT installs
beside v4 as its own add-on (`emt`), and starts from scratch or brings v4's history across from a
backup of v4 4.5.23 or later. [docs/ROADMAP.md](docs/ROADMAP.md) has the state of each workstream.
EMT is under the [PolyForm Noncommercial License 1.0.0](LICENSE): free for any noncommercial use.
