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
