# Data Management and devices

*Reference — describes the code on `dev`. When this page and the code disagree, the code is right and
this page is fixed.*

## The page

`/data-management` is a topbar and two things below it:

- **Topbar:** a *History ▾* menu (the Octopus import and *Recover every gap* with the supplier
  API; *Import a CSV*, *Import PDF bills*; *Delete all imported history* when there is some), a
  *Backup & restore* modal (the backups, restore, compact, the support file) and *Backup now*.
- **The health strip** (`/api/data-health`): per view, the Import bill's and Export bill's half-hours
  "to look at" — counted by the heatmap's own `isIssue` — the missing half-hours and gaps (a main
  block with no `imp_kwh` is missing too, a settled figure alone included, `block_store._HAS_IMPORT`: the gaps list, the gap fill
  and the heatmap ask the same, and a fill writes its import and the export again), the last
  backup and what made it, the database's size. It refreshes every 60 s (30 s while a job runs), and
  its counts wait while a job rewrites history. Counts are kept per month in `health_counts.json`.
- **The data heatmap** (`heatmap_module.html`, data mode): the **Import bill** view with the supplier
  API, and **Export bill** beside it where the main meter exports — a live export read sensor, or an
  export MPAN Octopus knows (`_main_has_export`; setup's export channel holding only its rate sources
  is not one) — else **Missing** only; a half-hour a cell, a day a row. *Issues only*
  folds clean days and clean months. `?day=` and `?issues=1` open it there. The states and colours are
  in [pricing-and-settlement.md](pricing-and-settlement.md).

Charts' heatmap is the same module in chart mode: kWh, gCO₂ and gCO₂/kWh, read-only, with *Open in
Data Management*. A click (or tap) there picks the cell, as EMT-Lite's does: outlined, its details shown
(`chartText`: kWh's import and export, gCO₂'s grid intensity) and kept on a touch until a scroll or a tap off
the grid; touch and hold, then slide, reads cell to cell (`attachScrub`). On the kWh view of an account
whose costs come from Octopus (`/api/billing-source`'s `uses_api` and the `bill` view), the month carries
its settlement states (`include=settle`) and every estimate is hatched over its colour (`estimateOf`: the
Import bill's `estimate_cad`, `estimate_dcc` and `split_pending`, or the export's `waiting`, in amber; its
`overdue`, `abandoned`, `differs` and `flagged`, or the export's `overdue` and `no_data`, in red). Only an
estimate or a missing half-hour opens a panel on a click, and a day bar opens the day's menu only when the
day holds one (`chartClick`). The carbon views hatch nothing and open no panel on a click; a right click
still offers *Show details* and *Open in Data Management* on every view.

## The tools on a selection

Drag (whole days across rows) or shift-click to select; right-click or long-press for the menu.

| Tool | What it writes | Backup first |
|---|---|---|
| **Re-fetch from Octopus** | only the half-hours Octopus's answer differs on | `pre-refetch` |
| **Fill this gap…** | the whole gap holding the selection, from Octopus, a CSV or PDF bills; lifts its tombstone; then rebuilds the devices | none |
| **Fill the missing export…** | export from a CSV or PDF bills, where import is held | — |
| **Delete…** | whole half-hours, every meter, leaving a tombstone (or *only the imported half-hours*) | `pre-delete` |
| **Delete the imported export…** | an import's export over whole local days, recorded in `export_deleted` | `pre-delete-export` |
| **Make a support file…** | nothing — a download | — |

*Delete all imported history* (History) removes imported blocks and their devices' rows after a
required `pre-purge-import` backup, and keeps `ha_reads`.

## Backups

- Zips in `/share/energy_meter_tracker_backup_<site>/backups/` (supervised; standalone, inside the
  data volume in `backup/`), named `<UTC time>_<label>.zip`; the newest 20 kept (`_BACKUP_KEEP`).
- Made by *Backup now*, before every change that cannot be undone (the labels above, and
  `pre_config_save`, `pre_restore`, `pre-attribution`, `pre-api-import`, `pre-csv-import`), and once per
  new version before it starts (`pre_upgrade_<version>`, a raw copy).
- A daily copy of `blocks.db` beside them, at about 03:15 or 03:45 local. It skips a window while the
  settle sweep, an import, a delete, a restore or a device history rebuild runs — a rebuild only while
  the last copy is under 48 hours old (`_SHARE_BACKUP_REBUILD_CAP_H`).
- *Backup now* (`/api/backup`, and `/api/backup/create`) is refused while a device history rebuild
  runs — 409, naming the device — as a backup then would hold it half done (`_rebuild_refuses_backup`).
- The `/share` folder is claimed by an instance-id marker, so two installs never share or restore each
  other's backups (`instance.py`) — below.

### Two installs on one `/share`

`/data` is per add-on, so each install's `blocks.db` is its own; `/share`, where the backups live, is
shared by every add-on on the machine. Restoring one install's backup into another on the same
machine is routine (a test install restored from the real one), and a backup carries the site name.

- **Two identities.** `install_id` (`/data/energy_meter_tracker/instance_id`) is minted once per
  install and never changes on a restore; it alone owns a backup folder, through the folder's
  `.emt_instance` marker. `db_uuid` (`store_meta`) travels with the data and marks its lineage. A
  native database has `db_uuid == install_id`; a restored one carries the source's.
- **Why ownership is the install's.** Keyed on the data's `db_uuid`, a restored install would adopt
  the source install's live backup folder — two installs writing one folder.
- **Scan first** (`resolve_backup_dir`): the folder whose marker is this install's id, wherever it is
  and whatever the site is now called. Without the scan, a restored install would follow the source's
  site name, find that folder owned, and make a new folder at every start. A site rename moves the
  folder when the new name is free; otherwise the owned folder is kept. Names are cosmetic; the marker
  decides. Ownership is by identity, never by whether the other install is running.
- **The notice.** A database with `db_uuid != install_id` raises one dismissible notice, "restored
  data from another instance" (`/api/instance/notice`). Dismissals are kept per `db_uuid` in `/data`
  (`acknowledged_db_uuids`), not in `blocks.db`, so they survive the next restore of the same source.
- **Not handled:** a reinstall that lost `/data` gets a new id and does not recognise its old folder;
  its backups are still on `/share` and can be restored by hand. Standalone keeps backups in its own
  data volume, so none of this applies.

## Eras and colours to a file

*Backup & restore* downloads the home's eras and every chart colour and rate line as a `.json` file —
this database's (*Download eras & colours*), or a kept backup's (its row's 🎨: the zip's `blocks.db`
read from a temp copy, read-only) — and imports one (*Import eras & colours…*, or a `.json` dropped on
the page). `customisations.py`; routes `GET /api/customisations[?backup=<zip>]` and
`POST /api/customisations/import`.

- **What it holds** (`format: "emt-customisations"`, `version: 1`): the eras (`home_eras`, the store's
  meta) and a style per meter that draws — the house (the main meter's import), its export, each
  device's import, and the EV without a device (`ev_style`) where the account has had one — each
  `{role, label, bar_color, rate_line, rate_shown}`, the colour **as drawn** (chosen, else the palette's
  by position), so a theme looks the same wherever it lands. No MPAN, account or meter id. `rate_shown`
  (3 Dec 2026) is whether that meter's rate line starts drawn on the Billing day charts or hidden until
  clicked in the legend — Bar colours' switch, `meter_channels.rate_hidden` (`ev_style.rate_hidden` for
  the EV). It is optional: a style without it imports and leaves the meter's choice as it is; an older EMT
  ignores the key, so `version` stays 1. A file carrying `billing_rate_lines` — one switch for every
  line, on `dev` for a day and never released — imports with that key ignored. Where the account has
  credits, their Usage Stats colour is a style too (27 Dec 2026): role `credits`, `bar_color` alone, kept
  in the store's meta as `credits_style`.
- **Roles, not ids.** `house`, `export`, and each device's `meter_roles.role` (its `meter_type`, else a
  guess from its id); the EV without a device is `ev`. Two of a role pair in config order: the file's
  first battery to the first battery here. A style with nothing to land on is reported *not used*; a
  meter the file has nothing for keeps its own.
- **The eras are replaced** by the file's (`home_eras.save`: a found era no longer there is dismissed,
  as a delete on the eras modal does). A file with no `eras` key leaves them; an empty list clears them.
  An *Other* era's `emoji` (31 Dec 2026) is its icon on the charts: one emoji, else the era is refused; dropped
  from any other kind. An older EMT ignores the key.
- **Preview first.** The import posts the file without `apply` and shows what replaces what; *Import*
  posts it again with `apply`, written on the engine thread (`chart_style.apply_styles` for the
  channels of the current config period, `ev_style` for the car), with no engine restart. A file that
  is not one, from a newer EMT, or with an era that cannot be kept is refused (400) before anything is
  written.
- **Not in the file:** Usage Stats' view — period, metric, series pickers, Running total's mode and
  start, Flow's span — is per browser (`localStorage`, `emt_bar_state`); spans are not stored, they are
  the tariffs and the eras.

## The CSV import format

One file per channel (import, export); the bill parser (`bill_parser.py`) writes the same format from
PDF bills. Headers are matched by substring, ignoring case and order (`csv_import.parse_octopus_csv`):

```
Start, End, Consumption (kWh), Unit Rate (p/kWh), Estimated Cost Inc. Tax (p), Standing Charge Inc. Tax (p)
```

and, optionally, `Unit Rate Exc. Tax (p/kWh)` and `Estimated Cost Exc. Tax (p)`. The import page's
*Template* button writes a file for a span with every half-hour's Start and End filled in
(`csv_import.TEMPLATE_HEADERS`).

- **`Start` needs its offset** (`2024-07-03T00:00:00+01:00`); a row without one is refused. On the
  night the clocks go back, the repeated 01:00 and 01:30 carry `+01:00` then `+00:00`, or they land on
  one UTC half-hour.
- **Rate first.** A row with a unit rate is costed rate × kWh, and its cost column is ignored; a row
  with only a cost (Octopus's own export) uses the cost. Both inc-VAT, in pence. The ex-VAT columns
  follow the same rule and never change an inc-VAT figure.
- **Standing charge** is summed per day: the day's charge on one row, or a 48th on each — never the
  day's charge on every row.
- **Channels:** import is written first, export merges onto the same half-hours by `Start`.
- **What it may write** (`BlockStore.apply_csv_import`): an empty half-hour is filled. A half-hour
  already held is left as it is, except: an earlier import over an agreement Octopus does not cost may
  be replaced; and a half-hour whose kWh has settled and which has no bill takes the CSV's cost as its
  bill, its kWh and devices untouched — on an Intelligent tariff, when the CSV's kWh is the settled kWh
  and its cost ÷ kWh is one of the two rates (not a blend). Live and settled readings and user
  corrections are never replaced.
- A `pre-csv-import` backup is taken first; the import's half-hours can be deleted as imported
  history.

## The setup gap

On `cad+api`, after an Octopus or a CSV import, the main meter's empty half-hours between the imported
history's last and the first live one are filled from Home Assistant's 5-minute statistics for the CAD
sensors (`fill_setup_gap_from_ha`), so a new install's first day or two are predicted like any other
half-hour until Octopus settles them. Each is written unsettled (`imp_kwh_api` NULL), `source =
'ha_recorder'`, `interpolated = 3`, flagged for PASS 2; the import's device rebuild then takes them in.
A half-hour without all six 5-minute rows, the first after a hole in HA's rows, a negative change, or
one over `_ROGUE_BLOCK_KWH_CEILING` is left for the poll's BL-8 backfill, as is everything when HA
does not answer. A filled half-hour's devices are clipped to the grid as on a live one.

`interpolated` says where a half-hour's main-meter kWh came from: 0 a live reading or an import, 1
interpolated locally (a restart gap), 2 backfilled from Octopus's settled figure (BL-8), 3 filled from
HA's recorder. A rewrite keeps it.

Design: [history/design/EMT-v5_setup_gap_from_ha_design.md](../history/design/EMT-v5_setup_gap_from_ha_design.md).

## The support file

`support_file.py`: one zip of `emt.log`, `support.json` (the configuration without secrets, counts, the
job coordinator's state, the host) and `blocks.db` cut to a chosen span (`VACUUM INTO`). *Hide my
meter and account details*, on by default, replaces MPANs, meter serials, the account number and the
postcode with placeholders (`MPAN-1` …) everywhere they appear, tariff agreements included. Besides those
the database holds, it takes the meters discovery knows and any a supplier integration's sensor names carry
(`…_electricity_<serial>_<mpan>_…`, found in the summary and the log); a serial goes in either case, as
Home Assistant lower-cases it in an entity id. Site names —
every billing period's, each home era's, the live config's and the Instance name — become `SITE-1` …
only where the name stands whole (a column holding exactly it, the name quoted in JSON or the log, the
backup folder's slug), so a site called "Home" leaves "Home Assistant" alone. The API key, an EDF password and a login's token
are never in it: they live in their own files, which it does not read. A size estimate warns over 10 MB.

## Devices

- **What a device is** comes from its `meter_type` (`ev`, `battery`, `heat_pump`, `water_heater`; the derived
  EV is `ev_charger`); its id only says which one. A water heater (12 Dec 2026) is an immersion heater, on its
  own, on a timer or fed by a solar diverter: a pure consumer like the heat pump, so its solar is clipped at the
  grid boundary and only its grid share is priced. No id is guessed to be one. Pricing reads the type alone. Charts, Usage Stats and the
  setup page ask `meter_roles` (`role`, `meters_of`; `_roleFromId` in `meter_config.html`), which
  guesses from the whole words of the id only for a meter with no type: `ev_charger` is the EV,
  `battery_level` and a wizard's `sub_meter_<n>` are not. Billing and Usage Stats still fold one EV
  device into their EV line, the first in the config.
- **One split rule**, `settle.device_grid_shares`, used by both `_apply_pass2` (at write) and
  `settle()`: an EV meter claims its reading of the grid first (with no EV meter, the dispatch's EV is
  reserved); the other devices share what is left in proportion to their readings, in whole Wh, never
  above their own reading. A device's reading beyond its share came from elsewhere (solar, the
  battery) and is not priced.
- **The house's Direct import** = the meter − the devices' grid shares (`direct_import.py`, one rule for
  every reader).
- **A device's cost** is its grid share at the half-hour's rates. A settled half-hour whose devices cost
  more than the meter (beyond a thousandth of a penny) is flagged red; a re-fetch prices them again.
- **`ha_reads`** keeps what Home Assistant reported: each live half-hour (written at finalise), and
  recorder hours as hours. Deleting half-hours keeps it; only removing a device removes its rows.
- **An outage's half-hours wait for the meter's sensor** (`_held_for_the_meter`, `_meter_still_to_read`; 1 Jan
  2027): while the meter's own sensor has read nothing since the half-hour ended, it stays open, up to
  `GAP_FILL_LIMIT_HOURS`, and a restart's gap waits the same. The next read shares the register's move over the
  half-hours it spans; the last one filled ends at its boundary and the one under way opens on that register
  (`_open_after_gap`). A device read all the while keeps its own. Without a local import sensor nothing waits.
- **A gap fill settles its own half-hours** (`_gap_fill_spans`, `_queue_settle_spans`): an Octopus or
  a CSV import walks the whole history afterwards, a gap fill queues only what it filled, and again
  if its device rebuild wrote anything, since PASS 2 writes those rows at the main's single rate. The
  re-pricing banner shows for a walk only (`settle_history_walking`), so a repair shows none.
- **A refill rebuilds the devices** (`rebuild_devices_after_refill`): after a gap fill, an Octopus
  import or a CSV import, each device is rebuilt over the span from `ha_reads`, without asking Home
  Assistant. So is a poll that creates half-hours Octopus settled and EMT had none of (BL-8,
  `rebuild_devices_after_backfill`) — on a new install, the day or two between the import's end and the
  first live tick, which the import's own rebuild could not reach.
- **An import rebuilds a new device from Home Assistant** (`fetch_new`): after an Octopus or a CSV
  import (not a gap fill), a device whose history EMT never had (`devices_without_history`: no recorder
  hours kept, no device row before its first live half-hour) is rebuilt over its whole history from
  HA's recorder, as *Rebuild history* does. The sensor check runs first; a sensor reading more than the
  house drew, or far less, is held — nothing written, a note on its card.
- **Sensors:** `device_sensors` holds a device's primary sensor and its history sensors; each block
  records the sensor that wrote it. *Rebuild history* and the history sensors are on the device's card
  in Settings, with the sensors its kept history came from (`device_history_sources`).
- **After device rows go** — *Remove* on a device's rebuilt history, a range delete, removing a
  device, a replace — the parent meter is re-derived over the span (`recompute_remainders_for_window_async`)
  on the engine's thread, yielding to its loop every 50 blocks, so a whole history does not stall Home
  Assistant's connection. *Remove* (`/api/historical/attribute/backout`) is started on the engine and
  answers at once; the card polls `/backout/status` for its result (`last`).
- **A sensor change asks why:** renamed (the old one kept as a history sensor), a new device (its
  history stays, the old sensor off the stitch), or the wrong sensor — which offers a replace after the
  save's reload.
- **Replace history** (`/api/historical/attribute/replace`, `replace_device_history`): the sensor
  check and a backup (none, no replace); then **HA's statistics first**, kept as recorder hours — a
  fetch that fails or finds nothing ends it, nothing dropped; then the device's rebuilt half-hours and
  everything a sensor it no longer uses recorded (`ha_reads`, live half-hours) are dropped
  (`drop_device_history`); the house over the span again, yielding to the loop every 50 blocks
  (`recompute_remainders_for_window_async`); and the rebuild from the kept hours, with no second
  fetch. A rebuild whose every fetch failed is an error, not "done".
- **A rebuild cut off** — by a restart, a power cut, or a backup copied mid-run — is finished exactly
  by *Rebuild history*: the recorder hours are kept before anything is dropped, and it re-splits each
  half-hour it writes ([interrupted rebuild design](../history/design/EMT-v5_interrupted_rebuild_design.md), soak 21 Nov 2026). **A restore stops a rebuild
  first** (`_restore_worker` step 1c): it cancels any rebuild or replace and waits for it, as for an
  import, and aborts if it will not stop; a replace checks for cancel between its re-split chunks.
  Once the file is swapped, `engine.database_replaced()` counts it: a rebuild, replace or queued refill
  rebuild started on the old database stops at its next half-hour, writing nothing into the new one,
  and finished runs' progress and errors are forgotten.
- **The ledger run from its start** (`recorder_attribution_runs`): a rebuild, replace or refill rebuild
  is entered when it starts — `status` running, its `kind` and `step` — its progress (`blocks_written`,
  `done_to`) every 200 hours, and closed done, cancelled or error; a replace stopped after its drop
  `interrupted`. At startup (`mark_cut_off_rebuilds`) a run still running with no run of its device alive
  is marked `interrupted` and logged; `/api/historical/attribute/runs` names each device's (`cut_off`),
  and its card says it was cut off and that *Rebuild history* finishes it. A later run of the device that
  finishes marks it `resumed`.
- **A device with no read sensor** is allowed: nothing is read for it, its usage counts in the house,
  and its Overview cards (which read only its power and SoC sensors) still work. Emptying the sensor
  skips the change dialog, and the old one comes off the stitch; after the save's reload the page asks
  whether it was wrong and offers Clear history (`_maybeOfferClear`). Neither sensor check judges such a device.
  **Clear history** (`/api/historical/attribute/clear`, `_backout_impl(whole=True)`): refused while it
  has any sensor; after a backup, every row and `ha_reads` row of the device go, so a refill cannot
  bring them back, and the house is recomputed over the span. The page polls `/backout/status`.
- **A battery counting solar** (`check_battery_sensors`, at start-up and hourly): a half-hour counts
  against a battery when it reads over 1.5× the grid import and over 0.25 kWh above it — only where the
  main block has an import kWh (one with none is not a zero import); on 5 days in 30 the sensor is flagged. Data is never changed — a banner and a card note, and *Keep this sensor
  anyway* per sensor.
- **A device sensor reading the whole house** (BL-108, `check_whole_house_sensors`, hourly with the
  battery check): any device whose sensor is within 5% of the meter's import in at least 75% of the
  half-hours the house imported over 0.1 kWh, over the meter's last 30 days and on 200 or more, is
  flagged — the house's grid import, read at an inverter or a clamp, not the device's. As the battery
  check: rows naming its sensor or none, only the new sensor's once a flagged one is replaced; a banner
  and a card note from `/api/battery-sensor/flagged`'s `whole_house`; *Keep this sensor anyway*
  (`kind: "whole_house"`); nothing in the data changes.

## Solar yield

[Solar yield design](../design/EMT-v5_solar_yield_design.md), 29 Nov 2026;
[solar arrays design](../design/EMT-v5_solar_arrays_design.md), 2 Dec 2026 (archiving an inverter, §6, 3 Dec 2026).

- **Inverters and strings.** `solar_arrays`: a top-level row is an **inverter**, a row with `parent_id` a
  **string** of it (one level only); name, position, and on an inverter `battery_meter` — the battery device
  whose Live Power card shows its PV, `'none'`, or NULL (unset); `history_manual` — 1 where its history
  sensors' order was set by hand. `show_power` is no longer read. `solar_sensors` (per inverter or string: one
  primary `yield` and one primary `power` sensor, and `secondary` yield sensors for history, each with an
  optional `use_until`, naive UTC, exclusive — the card's folded-away **end date**). The history sensors are
  newest first **by their data** (`solar_config`: each one's first held half-hour, the latest start first; one
  holding nothing yet last), or by `position` where `history_manual` is set — moving one by hand sets it, and
  "Order them by when each started" clears it. An entity is on one **live** inverter or string only, per kind,
  and any number of archived ones (below); the table has no UNIQUE for it (SQLite cannot say "live" across rows),
  so `_solar_check` holds it. Never `meters`: the yield is not consumption. Settings' **Solar** card saves them
  through `/api/solar`, checked by `web/server.py`'s `_solar_check`: a name once among its live siblings (two
  inverters may each have an "East"), strings one level under an inverter, a battery only on an inverter. A
  yield sensor taken off every row takes its half-hours with it. A refused save is said in the card, which keeps
  the changes; **✕ Remove** asks in EMT's own dialog.
- **Archiving an inverter** (§6), the devices' policy and words: **Archive** (`/api/solar/archive`, a local day
  and an optional reason; not after today) sets `archived_at` — naive UTC, the start of that local day — and
  `archived_reason` on the inverter (`BlockStore.solar_archive`; its strings read the inverter's in
  `solar_config`). Saved at once; a save keeps it. From that day it and its strings are not synced
  (`solar_yield_sensors` lists live arrays' sensors, each once), have no Live Power card or battery link
  (`battery_links` and `live_power_plan` read live inverters only; the stored link stays for an unretire), and are
  read only before it. **↩ Unretire** (`/api/solar/unretire`, `solar_unretire`) is refused, naming them, while a
  live array holds any of its sensors. **✕ Remove** of an archived inverter is a save without it. A replacement
  reusing its entity ids **shares the sensor**: one stream in `solar_yield`, split on read (`solar_yield.sensor_from`:
  the holders in archive-date order, each from the previous one's archive date, the live one from the last).
  Settings lists archived inverters, collapsed, under the live ones. A **House move** home era newer than a live
  inverter's `added_at` is offered as the archive day (`_solar_view`'s `move`); "Not now" is kept per move in
  `store_meta` `solar_move_dismissed`. Never archived by itself.
- **The upgrade** (`BlockStore._solar_to_arrays`, every open, a no-op once done): `solar_yield` keyed by the
  half-hour alone is rebuilt keyed by sensor; `solar_sensors` with UNIQUE (kind, entity_id) is rebuilt without
  it, its rows and ids kept (§6); with no array, the main meter's `solar_yield_sensor` and
  `pv_power_sensor` (`_pv_power_to_site` moves a device's there first) become the array "Solar", the columns
  are cleared, and `store_meta` `solar_yield_history` becomes a mark per sensor.
- **`solar_yield`** holds each sensor's half-hours apart (`sensor`, `period_start`, kWh, `source`); nothing that
  prices, settles or splits reads it. `solar_yield.sync` fills one sensor from HA's statistics (asked in kWh):
  5-minute ones to the half-hour (`engine._recorder_half_hours`' rule) from a little before the newest held,
  else the ten days HA keeps; hourly ones over the whole history once per sensor, then from a day before the
  last pass, each hour halved and marked `hour`. A 5-minute figure replaces an hour's; never the reverse.
- **An array's yield is worked out on read** (`solar_yield.resolve`): per half-hour, its yield sensors newest
  first, the first holding it wins — a 0 gives way to an older sensor holding more — and a history sensor's
  half-hours from its `use_until` are not used — nor, on an archived inverter's arrays, from its `archived_at`, nor
  a shared sensor's before `sensor_from`'s start. An inverter's total is its own sensor where it holds the
  half-hour, else its strings added up. `unsplit` is an inverter's own figure in the half-hours none of its
  strings holds (strings whose sensors started part way into a period) — Usage Stats' "rest of" it; where its
  strings hold a half-hour nothing is added on top, as its sensor measures what they add up to. The Site is its
  inverters' totals. Settings says, per sensor, where the next newer one takes over — from that one's first
  reading (`solar_yield.sensor_use`) — and "no readings since" where one stopped 14 days or more before a
  newer one's latest (`_solar_view`'s `quiet_since`): said only, never acted on.
- **The forecast** (the solar yield design §6, 28 Dec 2026): `solar_forecast.read` asks Home Assistant when a page
  does (`/api/solar/forecast`; kept five minutes, never stored): `energy/solar_forecast` for those chosen on the
  Energy dashboard, else Solcast's own sensors. `solar_forecast.chosen` adds up one integration's, or those ticked in
  Settings (`/api/solar/forecast/sources`; `store_meta` `solar_forecast_sources`). Shown on the HH Solar yield view, tomorrow included
  (with Predbat's planned export, `/api/plan/half-hours`, while Export is ticked),
  and on the Overview's first Solar card with today's half-hours of yield (else, without them, under the battery
  card's PV dial); nothing that prices, settles or splits reads it.
- **When:** `engine.solar_yield_task`, once per process — after startup's writes settle
  (`_hold_sweep_after_startup`), then each array's live sensor 30 seconds after each half-hour and each minute until that half-hour is held (for five minutes at most), a sensor added
  within a minute, and a history sensor once a day; skipped while the tick is paused. A delete of blocks
  leaves the table.
- **Readers:** `usage_view.day_stats` / `slot_stats` add `solar_kwh`, `solar_est_kwh` (the Site's) and `solar`
  (`{array id: kWh}`, an inverter's total by its id and `u<id>` its rest) — None where none is held — and `solar_arrays` beside `has_solar`
  (`usage_view._solar_meta`: each inverter with a figure, and under it only the strings with a yield sensor;
  an inverter none of whose strings has one is `combined` False, drawn as its total alone; an archived one after
  the live ones, `archived`, named "<name> (archived <day>)" — the page draws it only where the bars on show hold
  its yield above 0). The page draws an
  inverter's strings and its "rest of" — only in a period where it is above 0 — and tables each string, the rest
  where shown, each inverter's total (with more than one inverter) and Total, the Site's. A choice beside Export
  (`bar-solar-by`, saved as `solarBy`, offered with strings or two inverters) draws it by strings (that), by
  inverters (each inverter's total: its own sensor, else its strings) or as the Site total, one bar;
  `day_fingerprints`, `history_token` and the change poll's token fold the table in,
  and `_config_token` the arrays and sensors (`solar_config_token`), so a reorder or a date redraws.
- **Live Power** (`solar_yield.live_power_plan`, through `web/server.py` `_solar_plan`): an inverter's PV total
  is its own power sensor, else its strings' added up (`_build_soc_response` sums `pv_entities`). Linked to a
  battery (`solar_yield.battery_links`: its own choice; unset, the home's one battery when there is exactly one
  inverter and one battery, worked out on read, never stored), the total is that battery card's PV dial. An
  inverter with no battery has a Solar card of its own with one dial; one with two or more string power sensors
  has a Solar card with a dial per string (`pv_dials`; four in two rows of two, more in threes), linked or not. An inverter with no power sensor shows
  nothing.

