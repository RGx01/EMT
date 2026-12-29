# Solar yield: the panels' output in Usage Stats

*Design — 29 Nov 2026, built the same day. Target: 2026.12.0, on 1 Dec 2026.*

## 1. Why

A home with solar panels sees its import and export in Usage Stats, but not what the panels made. The
user (29 Nov 2026): "if the user has solar can we add a solar yield sensor so we can plot the panel output
in usage stats … a separate button … much like Devices with Solar yield per period on the positive y and
an option to plot the export kWh on the negative".

EMT already took one solar sensor: a live **PV power** sensor (W/kW) on the battery, for a dial on its Live
Power card. A home with panels and no battery had nowhere to put it.

## 2. Decided (29 Nov 2026, the user)

- **Site level**, not the battery's: both solar sensors belong to the Site, with a battery or without.
- **An energy sensor only**: a kWh total (`state_class` total or total_increasing), as HA's Energy
  dashboard takes for solar production. EMT does not integrate a power sensor itself; HA's Riemann sum
  helper does that.
- **The PV power sensor moves to the Site too.**
- **Before the release** (2026.12.0, 1 Dec).

## 3. The design

### 3.1 Never consumption

The yield must not be counted as a device. Devices are sub-meter rows of `blocks`, and dozens of queries sum
every sub-meter (the bill's `max(0, main − Σsubs) + Σsubs`, the device fit, settle's grid shares). Nor can it
sit in `ha_reads` under the battery: some of its readers do not filter by channel. So it has **its own table**,
`solar_yield` (`period_start`, `kwh`, `source`, `sensor`, `recorded_at`), and only Usage Stats reads it.

### 3.2 From HA's statistics, never live

EMT does not follow the sensor's state. HA already keeps its statistics — 5-minute ones for about ten days,
hourly ones for as long as it keeps long-term statistics (by default, for good) — and asking for them
survives an EMT restart or outage, and gives a sensor set today the years behind it.

- **5-minute statistics** give each half-hour exactly, by the setup gap's rule
  (`engine._recorder_half_hours`: all six rows and the row before, nothing negative), with a ceiling of
  50 kWh a half-hour. Asked from an hour before the newest held, or over the ten days on the first pass.
- **Hourly statistics** give the history: the whole of it once per sensor (from the first month HA holds,
  one monthly ask), then from a day before where the last pass ended (`store_meta` `solar_yield_history`),
  so a stretch the 5-minute ones no longer reach still comes back. Each hour is split evenly between its
  two half-hours and marked `source = 'hour'`, an estimate.
- **A 5-minute figure replaces an estimate; an estimate never replaces a 5-minute figure.**
- **HA converts to kWh** (`units: {"energy": "kWh"}` on `recorder/statistics_during_period`).
- **The table follows the sensor**: another sensor clears it and starts again. Taking the sensor off keeps
  the rows (the view goes, the history stays, should HA have lost it).
- **When** (`engine.solar_yield_task`, once per process like the lag monitor): after startup's writes settle,
  then 2½ minutes after each half-hour (HA compiles its 5-minute statistics a few seconds after each five
  minutes), and within a minute of the sensor being set or changed. Skipped while the tick is paused (a
  restore, a delete, a vacuum). A day of half-hours a transaction, the loop yielded between HA's answers.

### 3.3 Usage Stats

- `page_meta` gains `has_solar` (a yield sensor on the Site); with it, each day's and half-hour's row gains
  `solar_kwh` and `solar_est_kwh` (the part from HA's hours), None where nothing is held — "not known", not 0.
  Nothing else on a row moves.
- `day_fingerprints`, `history_token` and the change poll fold the table in, so a day the browser keeps redraws
  when the sync adds to it.
- The **Solar yield** button sits beside Devices, shown only with the sensor. Its bars are the yield above the
  axis; **Export** (off by default, remembered) adds the main meter's export below it. kWh only: the metric
  buttons go while it is on and the one chosen in the other views comes back after. No Net or Running total
  line, no EV Split switch. HH, Day, Month, Year and Span work as in Devices. The hover gives the yield, the
  export, and how much of the bar came from HA's hours; the table marks such a bar ≈.

### 3.4 The Site's sensors

- `meters.solar_yield_sensor` (new, main meter only) and `meters.pv_power_sensor` (now the main meter's).
- `BlockStore._pv_power_to_site`, on every open: a main meter with no PV sensor takes its period's first
  device's, and every device's is cleared. A no-op once moved; a restored backup and an imported v4 database
  are moved on their first open.
- Settings: both fields on the **Site** tab; the battery's card, Add device and the setup wizard's battery step
  point there. The wizard's battery step had a PV field; it goes (29 Nov 2026, the user: the battery wizard
  "shouldn't be the place where pv power and yield gets added"), and a re-run of the wizard keeps what the Site
  holds.
- Live Power: the Site's PV dial on the first battery's card, as before; with no battery, a **Solar** card of
  its own.

## 4. What it costs

- One table and one column; no schema revision (`_DDL` creates the table, `_ensure_schema` adds the column).
- HA: one small ask per half-hour (an hour of 5-minute rows, a day of hours); on a sensor's first pass, ten
  daily 5-minute asks, one monthly ask and a monthly hourly ask per month of history.
- The SD card: about 48 rows a day; the first pass a month of hours a transaction.

## 5. Not done

- **Self-consumption** (yield − export) is not shown: with a battery exporting, it would not be what the house
  used of the panels' output.
- **Insights, the Overview, Running total and Flow** do not show the yield.
- **The setup wizard** has no solar field; both are set on the Site tab.

## 6. The forecast (28 Dec 2026)

The user: "show the forecast on the solar yield HH chart and on the PV overview card, I use solcast, would it need
the user to say which one is configured in settings?", then "if the energy dashboard is not configured then you'd
need a setting in EMT? users could have multiple integrations?"

- **From Home Assistant, by its own standard.** `energy/solar_forecast` answers `{config entry: {wh_hours: {period
  start: Wh}}}` for each forecast chosen on the Energy dashboard, whatever the integration (read in HA core, 28 Dec
  2026: Forecast.Solar and Victron Remote Monitoring in core, Solcast and Open-Meteo from HACS). `energy/info` names
  the integrations that can answer and `config_entries/get` their titles. No key and no call to a forecast service.
- **Without the dashboard**, HA gives no standard answer. Solcast's day sensors carry the half-hours themselves
  (`detailedForecast`: `period_start`, `pv_estimate` in kW), so it is read from them; it may be set up once only, so
  it keeps the entry's key either way. Its dashboard figures follow the estimate chosen in Solcast (10, 50 or 90);
  its sensors are read at `pv_estimate`. Another integration's sensors have totals alone: Settings says to choose it
  on the dashboard.
- **Several.** HA's dashboard adds together all that are chosen. Automatic here is one integration's: several
  entries of one are its roof faces, but two integrations are two opinions of the same roof, and adding them would
  double it. Settings' Solar card lists every one found; ticking replaces automatic (`store_meta`
  `solar_forecast_sources`: the keys, `[]` for none, null for automatic). The list is there, and Home Assistant
  asked for it, only once the site has a saved inverter that is not archived. The chart's hover names what is used.
- **Never kept.** Read for a page when it asks, held five minutes for all of them. An earlier day shows what the
  integration still has for it, which may have been revised since. Comparing the forecast with the yield over months
  would need each day's kept as it stood; not built.
- **Tomorrow** (29 Dec 2026, the user: "with solar yield there is no tomorrow chart when theres a forecast"): the HH
  view goes to tomorrow while there is a forecast for it and the Forecast box is on, as Devices does for the plan.
- **Predbat's planned export** (29 Dec 2026, the user: "if predbat is available the predicted export should show for both
  today and tomorrow if the export option is checked"): hatched, with **Export** ticked, which alone decides it; the table
  marks it ≈ under a **With plan** row, as Devices does. It opens tomorrow by itself, with no forecast. Not where the plan
  is the car's charging alone, whose export is not known.
- **Shown** as a dashed line on the HH Solar yield view (a box, on by default), its hover and table; and on the
  Overview: made today, still forecast today, tomorrow. The forecast is the whole home's, so it is not split between
  inverters. No PV power sensor, no dial and so no card for it.
- **On the Solar card, with its day** (29 Dec 2026, the user, on seeing b2: "I was expecting the forecast on the pv card
  not the battery card. also I was expecting a little solar yield chart on the card much like the HH yield chart"). It
  had gone on the first card with a PV dial, which was the battery's. Now the first Solar card shown, with today's
  half-hours as bars and the forecast dashed; the yield is drawn with no forecast too. A home whose only PV dial is on
  a battery's card keeps the figures there, without the chart: that card has a chart of its own.
