# The pages and the API

*Reference — describes the code on `dev` (`web/server.py`). When this page and the code disagree, the
code is right and this page is fixed.*

## Pages are shells

Each page (`/live-power` — the Overview — `/charts`, `/insights`, `/data-management`,
`/historical-import`, `/settings`, `/billing-history`, `/logs`, `/help/…`, `/welcome`) is a Jinja
template that renders no figures: it fetches JSON from the routes below and draws it in the browser (Chart.js). Nothing is pre-rendered.
There are no dashboard-card pages: v4's `/lovelace/billing` and `/lovelace/heatmap` were removed on
20 Nov 2026, so the direct port serves the signed-in app and nothing else.

Charts and its heatmap poll a fingerprint (`/api/energy?fields=fingerprint`) and
refetch only what changed. The poll runs every minute while the page is in view, and again 90 s after each
half-hour boundary. A tab notes the fingerprint it read just before loading, so a half-hour that lands while it
loads still counts as a change at the next poll. Live Power's cost cards check it every minute too, and fetch
`/api/periods?kind=live` again only when it has moved.

## The Overview

Rows of cards ([design record](../history/design/EMT-v5_overview_rows_design.md)): Power (Live Power and the
device cards), Grid and carbon, Smart Charging, Agile import, Agile export, Costs — every row orderable, and the
cards along each (22 Nov 2026, the user, after the record: the costs were fixed last and only the Power row's
cards moved). The user's choices are settings beside `overview_hidden`: `overview_rows` (row order),
`overview_card_order` (every row's cards, one list), `overview_costs_compact` (cost totals only) and
`overview_power_compact` (the power cards as gauges only) — each switched from a button on every card of its
row, the same icon on both — and
`overview_battery_view` ({card key: `soc` | `energy`}). Unlocked (the padlock), a row is dragged by its strip and a
card along its row by its handle, with the pointer, so a finger works as a mouse does. The Power row is spread evenly: as few
lines as fit at 220 px, then as even as they can be. In the Grid and carbon row a hidden card's neighbours fill
its place.

`/api/overview/days` also carries `ev_cap` with a car on a capped agreement — today's noon-to-noon 6 hours,
used, planned and the plan's windows ([pricing](pricing-and-settlement.md#the-6-hour-cap-iog-smb)) — and gives
each power card today against yesterday, as cumulative [minute, value] points since
each day's local midnight (`overview_days.py`):

- **Live Power**: the main meter's half-hours, plus the half-hour in progress from its register reads.
- **What is planned** (`/api/overview/plan`; [design](../design/EMT-v5_predbat_plan_design.md)), from now to midnight,
  never stored. `predbat_plan.py`: the charge, the battery's energy, import and export from Predbat's entities, as Home
  Assistant pushes them; `/api/power`'s `plan_stamp` changes when Predbat publishes, and the page fetches the plan then.
  `car_plan.py`: the car's planned dispatches, EMT's own record of them, else BottlecapDave's sensor; added to the
  planned import unless Predbat's plan already takes that energy in the car's windows. The page joins it to the lines
  above at now (`_tdWithPlan`); `overview_hide_plan` is the user's choice not to draw it. A route of its own, so a slow
  Home Assistant does not hold up the cards. `power`: the import and export in average kW a half-hour, to the end of Predbat's plan, which the
  Agile cards draw as far as their prices go.
- **What is planned, by the half-hour** (`/api/plan/half-hours`, `plan_hh.py`): today's half-hours still to come and
  tomorrow's (from `next`) for Usage Stats' HH view (on Solar yield, the export alone), each the car, the battery's grid charging, the rest and the export, in kWh and at the tariff's prices
  (`engine.planned_rates`), a cost None where there is no price yet; `now`, the one under way, counted and planned. Never stored.
- **A device**: its power sensor's samples (`sub_meter_history`, kept 50 hours), trapezoid-summed in SQLite into
  5-minute steps (`BlockStore.get_sample_energy_steps`). A gap over 5 minutes adds nothing. The route keeps a
  day's finished steps and sums only the samples from the first unfinished one (`_ov_day_steps`; a restore
  starts again): about 2 ms a minute where the per-sample sum in Python took 0.44 s for three devices on a Mac
  (22 Nov 2026). Positive is in; negative is out, shown for a battery or a V2X car. The charts draw
  export and out below zero. This is the
  device's own measurement, not its billed grid share. A device without a power sensor: its half-hours, in only.
- **A battery's SoC**, the last reading in each 5 minutes; and **a heat pump's outdoor temperature** the same
  way (`outdoor_temp_sensor` on the heat pump, sampled with its power into `sub_meter_history.temp_c`, °C — °F
  and K converted), drawn on the chart's second axis. **A water heater's tank temperature** (`tank_temp_sensor`,
  12 Dec 2026) is sampled into the same column and drawn the same way; the device's `temp_name` says which,
  "Outdoor" or "Tank".

## Who may ask

Through Home Assistant's sidebar (ingress, a request from the Supervisor) every page and route is open:
Home Assistant has signed the user in. On the **direct port** (8098) every request needs EMT's session
cookie, `emt_session_<10 hex>` (`web/signin.py`, `cookie_name()`: a hash of the install's id, so two EMTs at
one host — a browser keeps cookies by host, not port or path — keep a cookie each; until 20 Nov 2026 it was
`emt_session` for every install, and signing in to one signed the other out), apart from `/signin`, `/signin/start`, `/signin/done`,
`/signin/check` and `/static/…`:

- without it, a page redirects to `/signin?next=…` and an API, or any write, answers 401;
- with it, a write (anything but GET, HEAD and OPTIONS) must carry an `Origin` (else `Referer`) on EMT's
  own host, or it answers 403.

`/signin` sends the browser to Home Assistant's sign-in (OAuth, PKCE). Where to send it is
`signin.ha_addresses()`: Home Assistant's own local address (its core config's `internal_url`; standalone,
`HA_PUBLIC_URL` or `HA_URL`'s port on this host), then plain HTTP and HTTPS at this host's port 8123. The page
tries each from the browser and takes the first that answers; `/signin/start?ha=N` goes to the list's
place N, and to the first for anything else — never to an address the request names. (A local address set
to `https://` while Home Assistant serves plain HTTP left the browser unable to connect, 20 Nov 2026.) `/signin/done` finishes it with Home
Assistant, admits an administrator only, revokes Home Assistant's tokens and sets the cookie for 30 days;
`/signin/check` says so when the browser did not keep it; `POST /signin/out` signs out. The cookie is signed
with `session_secret`, a file beside `blocks.db`.

`.build/serve_local.py` runs with no sign-in unless
`EMT_PREVIEW_SIGNIN=1`. Standalone, `EMT_DIRECT_LOGIN=off` turns all of this off,
and `HA_PUBLIC_URL` says where the browser reaches Home Assistant. The design:
[EMT-v5_direct_port_login_design.md](../history/design/EMT-v5_direct_port_login_design.md).

## The main read: `/api/energy`

- `resolution` = `period` | `day` | `block`.
- `include` = `usage`, `carbon`, `billing`, `stats`, `settle` (each half-hour's settlement state), `gaps`.
- `fields=brackets` (at `day` or `block`): grid import by 2.5p rate bracket (`usage_view._rate_brackets`),
  `{series: {n: [kWh, £, g]}}` per day or half-hour, for `meter`, the house (`electricity_main`), each
  device, `export`, and on an account with no EV meter the car (`ev_series`, `ev_dispatch`) by the Devices
  view's split. `g` is grams of CO₂ (since 4 Nov 2026, for Flow).
- `fields=stats`: the car carved from Direct import (`ev_dispatch` with no EV meter; a charger's
  half-hours with no row of its own) carries its `carbon_g` too — its kWh at the half-hour's import
  intensity (`_import_intensity`), taken from Direct's — since 9 Dec 2026; it had none.
- `car=meter` (28 Nov 2026): on an account with an EV charger set up as a device, the day charts
  (`include=billing` at `day`), the stats rows and the brackets read each device's stored share in the
  charger's view (`imp_kwh_grid`). Without it, Octopus's view where settle() stored one (a half-hour
  Octopus has split), else the charger's ([pricing-and-settlement.md](pricing-and-settlement.md#the-cars-share-on-the-charts)).
  The Charts page sends it when its **EV Split** switch is off; the bill card's breakdown is always
  Octopus's split.
- `include=billing` at `day`: a meter whose rate line is switched off for the Billing charts (Bar colours,
  3 Dec 2026; `/api/chart-styles`' `shown` per row, `meter_channels.rate_hidden`, the EV's `ev_style`) has
  `rate_hidden: true` on its series, and the page builds that line hidden — in the legend, drawn when
  clicked there. Absent on every other series. The figures are the same either way; a change moves the
  config fingerprint, so kept day rows are re-fetched.
- `fields=stats` (at `day` or `block`): the Usage Stats rows. With solar arrays (`has_solar`, 29 Nov 2026;
  arrays 2 Dec 2026) the payload lists `solar_arrays` and each row also has `solar_kwh` and `solar_est_kwh` — the
  Site's yield and the part of it from HA's hourly statistics — and `solar`, each inverter's and string's yield
  by its id, and `u<id>`: an inverter's own figure in the half-hours none of its strings holds (Usage Stats'
  "rest of" it); None where none is held. `solar_arrays` lists each inverter with a figure and, under it, only the
  strings with a yield sensor ([data-management-and-devices.md](data-management-and-devices.md#solar-yield)).
  At `day` the payload also has `credits` where any are held (27 Dec 2026): every counted credit whatever the range,
  `{day, free, title, gbp}` (`account_credits.usage_credits`), beside the rows and in none of their figures,
  and `credits_color`, what they are drawn in (Bar colours: `/api/chart-styles`' `credits` row, a colour with no rate line).
  `fields=days`' fingerprint carries their token as `credits`, so a credit fetched reaches the kept rows.
- `include=usage`'s `usage` carries `credits` where the account holds any (1 Jan 2027): `{all, free, kinds}`, £ on the
  period's local days as Usage Stats places them (`usage_view.credits_between`); `net_cost` is before them.
- `against=prev|year`, with `include=usage` or `include=carbon` (one, not both) at `period` and `kind=month|year` (1 Jan 2027, Insights): the period
  before, or the same one a year before, over the days both have (`match_periods.matched`): `against` is
  `{match, label, then}`, `then` a `usage` or `carbon` of its own, or null where they share no day. Carbon's days are
  those with carbon data. Where the history starts inside
  the earlier one, `now` is this period's own over the same days. `match` gives each side's `start`, `end` and `until`,
  which `kind=range` takes back (`until=HH:MM`: where the last day stops). The page's steps between the two are
  Compare's (`web/templates/_where_from.html`, included by both pages).
- Capped: 31 days at `block`, 366 at `period` (`_ENERGY_MAX_DAYS`).
- `include=billing` at `period`: the card's rows end, after the Total Bill, with the credits on each statement
  that charges for it (and, in the period holding today, those on no statement yet), their total and the
  bill after credits, the corrections listed and not counted (`cls` `credit-sub` | `correction`), and the Saving Sessions / Power Ups in it with their
  Octopoints (`account_credits.card_rows`; [pricing-and-settlement.md](pricing-and-settlement.md#credits-and-octoplus-events-on-the-bill-card)).
  Rows of the card's own kinds (`title`, `line` with `cls` `credit` | `octoplus` | `channel-total`,
  `line_block` `after-credits`); none where the period has neither. The change token
  (`_blocks_data_version`) carries the credits' (`credits_token`), so a credit fetched redraws the card.
- `/api/periods` lists the periods to choose from (`kind` = billing, month, quarter, year, live).
  With `include=net_cost`, each period's total is its local days' net, summed in full and rounded to the penny once — except
  `kind=live`'s *This Bill*, which is the Billing card's Total Bill (`bill_card.bill_total`): the
  statement's rounding, import and standing rounded once less the export credit. The two can differ by
  a penny; the Overview card matches the Billing tab (22 Nov 2026). On Agile the Billing tab's cards take
  each half-hour at the statement's kWh (`statement_kwh`), so for every kind but `live` each day's net takes
  what that moves it by (`agile_bill.statement_day_adjustments`), and a label stays within pennies of its
  card; Today and This Year stay what was used. This Bill carries `statement_rounded` — its period has
  Agile half-hours — for the card's **?**: its total is the statement's, its rows the meter's (26 Nov 2026).
  `net_cost` is before the supplier's credits. A period with any (but Today) also carries `credits`,
  `after_credits` and `headline_text` — "£x after credits", as the picker prints it — and `include=rows` a
  **Credits** row (`billing_view.period_credits`). `include=billing`'s card carries the same as `headline`,
  beside its `total` (28 Dec 2026). None of them where there are no credits.

## Route families

| Family | For |
|---|---|
| `/api/power*`, `/api/carbon*`, `/api/charge-sessions`, `/api/agile-prices`, `/api/overview/days`, `/api/overview/plan` | the Overview: live power, carbon, the smart-charging card, Agile in your region, the cards' today against yesterday, what is planned |
| `/api/blocks/settlement`, `/api/data-health`, `/api/settlement/*` (re-fetch, the asker's state, parity) | Data Management: a half-hour's details, the health strip, the re-fetch |
| `/api/gaps/*`, `/api/backfill/*`, `/api/historical/*` | filling gaps; importing from Octopus, a CSV or PDF bills |
| `/api/blocks/delete*` | deletes |
| `/api/backup/*`, `/api/restore/*` | backups; the two-step restore |
| `/api/config*`, `/api/settings`, `/api/kraken-config` | the configuration; the supplier connection — an Octopus API key, or EDF's email and password, which `GET /api/kraken-config` never returns (it names the email, the supplier and whether the credentials were refused; with none saved, as after a restore, `reconnect_supplier` is the one the database was connected to, so the reconnect form asks for EDF's login or Octopus's key). `POST /api/settings` with `overview_card` (`{"key", "hidden"}`) hides or shows one Overview card and answers with the whole list |
| `/api/tariff-agreements*` | the account's agreements and their prices (display only); accepting a changed answer |
| `/api/home-eras`, `/api/battery-sensor/*`, `/api/update-check` | home eras; the battery-sensor flag; whether a newer release is out |
| `/api/customisations`, `/api/customisations/import` | the eras and chart colours as a file, from this database or a kept backup; a file applied (a preview without `apply`) |
| `/api/favourite-charts` | Usage Stats' favourites (`favourites.py`), one list for everyone on this EMT: `{favourites: [{id, name, when, state}], menu: [id or {id, name, ids}]}` (`menu`, the order and the folders), or with `?file=1` the file to download. A POST is one change, `{op: "save", favourite, folder?}`, `{op: "delete", id}`, `{op: "move", id, folder, before}`, `{op: "folder", name, id?}`, `{op: "unfolder", id}` or `{op: "import", file}`, and answers with both as they then are. `/charts?fav=<id>` opens one |
| `/api/help/index` | the help's search: each help page's cards and subheadings as plain text, with the anchor a result opens at (`help_search.py`; built once a process) |

The retired sub-pages (`/bill-rounding`, `/delete-blocks`, `/corrections`, `/historical-probe`)
redirect to where their tools now are.

## Tariff agreements and prices

- `tariff_agreements` is Octopus's answer for the account, replaced whole on each discovery (dropped
  rows kept as superseded). Read before discovery, so a restart with Octopus down still knows them.
- A changed answer that drops or moves an agreement that started and ended over 30 days ago is not
  taken: it is kept for the user to accept. A running agreement (no end) is held the same way where
  the answer drops it, moves its start, or ends it over 30 days ago; a switch — the answer ending it
  within the 30 days, at its same start — is taken (10 Dec 2026). A taken change re-settles the spans
  it moved.
- Every reader that needs "which agreement covers this half-hour" asks the agreements, and a half-hour
  outside them is `no_agreement`.
- `tariff_prices` holds each agreement's price periods ex-VAT, for the Usage Stats tariff overlay's
  hover only — no pricing path reads it. Closed agreements' prices are fetched a few at a time, paced.
