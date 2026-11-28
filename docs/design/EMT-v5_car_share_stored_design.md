# The car's share, stored: Octopus's view written by settle

*Design — 28 Nov 2026, being decided. Supersedes the read-side fold of #256 (`car_first.fold`) and
RGx01/EMT#257. Target: in 2026.12.0, on 1 Dec 2026.*

## 1. Why

#256 gave the charts a choice of how to show the car on an account with an EV charger: Octopus's split
of each half-hour, or the charger's own meter. EMT stores only the charger's view, so Octopus's view was
worked out again on every page as it read (`car_first.fold`). The same rule now lives in six readers —
the Billing day chart, Usage Stats by the day and by the half-hour, the rate brackets (and Flow), the
Overview card's SQL and Insights — and every disagreement found on 28 Nov came from one copy missing or
differing:

- the choice moved today's figures, where Octopus had not split the half-hours yet (the readers took
  EMT's dispatch estimate for Octopus's split);
- the Overview's rows came to more than its Total Import (0.293 kWh, £0.016, on a real day);
- the rate brackets' house dropped the charger's overshoot of Octopus's car slice;
- the browser's day cache served the old figures, because a day's fingerprint follows its data and
  the data had not moved.

It also breaks the rule this project already holds for the grid boundary: **clip once, where shares are
written** (`settle.device_grid_shares`, PASS 2), never again on read.

## 2. What is stored today

Each sub-meter's half-hour row holds its grid share (`imp_kwh_grid`) and its £ (`imp_rate`, `imp_cost`,
`imp_cost_exc`), written by settle() with the main row in one transaction
(`BlockStore._write_half_hour`). The share comes from one rule, `settle.device_grid_shares`:

- **with an EV meter**: the charger's reading first, then every other device in proportion to what is
  left, Direct import the rest — the charger's view;
- **without one**: the main's car (`Facts.ev_kwh`: the bill's EV on IOG-SMB, else the completed
  dispatch) is reserved first, then the devices — already Octopus's view. Nothing changes for these
  accounts, and they get no switch.

Octopus's own split of a half-hour is the main's EV segments (`block_segments`, attribution `ev`), and
its breakdown is cached in `measured_cost` (`home_kwh`, `ev_kwh`).

## 3. The design

### 3.1 Two views, both stored

Every sub-meter row of an account **with an EV meter** gains Octopus's view beside the charger's:

| column | holds |
|---|---|
| `imp_kwh_grid_oct` | the device's grid share with the car at Octopus's figure |
| `imp_cost_oct` | its £, inc VAT |
| `imp_cost_exc_oct` | its £, ex VAT |

- **Written only where Octopus has split the half-hour**: settle() applied a bill that carries the
  breakdown (not a held one, 4.5.23's hold-back; not a cost-only bill). That is settle's own fact,
  so no reader asks `measured_cost` again (`slots_with_bill_split` leaves the readers).
- **NULL everywhere else**: before Octopus splits (today, usually yesterday), pre-seam history, an
  account without an EV meter. A NULL reads as the charger's view, so "Octopus's split" shows the
  charger's reading until Octopus has split — the 28 Nov decision — with no reader deciding it.

### 3.2 The rule: the same function, with Octopus's car

settle() computes Octopus's view by calling the rules it already has with the car at Octopus's figure:

- **the EV meter's row**: Octopus's EV — the kWh and £ of the bill's EV legs (`Settled.legs`,
  attribution `ev`);
- **every other device**: `device_grid_shares(grid, others, ev_kwh=Octopus's EV, has_ev_meter=False)` —
  the no-EV-meter rule, which reserves the car first and shares what is left in proportion — priced
  from the legs' pools as `_devices` prices any device (house pool first, then the EV pool).

So a battery charging beside the car is cut, in proportion, to what Octopus's car leaves, and its £
with it at its own pool's price: `car_first.fold`'s answer, from the one place that writes shares.
Direct import stays a reader's subtraction (`direct_import`: the main less the devices, floored), over
whichever view is shown. The half-hour's kWh and £ are the same in both views.

Where Octopus's car and the charger agree, the `_oct` columns equal the stored ones; they are still
written, so "written" always means "Octopus has split this half-hour" (§3.4 relies on it).

### 3.3 Readers: a column choice

The switch stays as #257 built it — **EV Split**, on by default, a Home Assistant-style switch, its
hover saying what on and off mean and that the bill card always shows Octopus's split — and sends
`car=meter` when off. Every reader of a device's share reads:

- switch on: `COALESCE(imp_kwh_grid_oct, imp_kwh_grid)`, and the same for £;
- switch off: `imp_kwh_grid`, as today.

| reader | today | after |
|---|---|---|
| Billing day chart (`energy_charts.day_chart_data`) | H6b swap + `car_first.fold` | the column pair |
| Usage Stats by day / half-hour (`usage_view`) | `_hybrid_ev_by_block`, `_hybrid_ev_slot_moves`, the fold | the column pair; the hybrid swap for an EV meter goes |
| Rate brackets, Flow (`usage_view._rate_brackets`) | `_hybrid_ev_brackets` + fold factor | each device at its own row's £ ÷ kWh |
| Overview card (`get_day_live_rollups`) | hybrid CASE in SQL | the column pair in its existing sum |
| Insights (`_aggregate_usage`) | hybrid per block + `price_devices_hybrid` | the column pair |
| Bill card | Octopus's split | unchanged — always Octopus's split |

Deleted: `car_first.py` (but `mode()`, which moves to `usage_view`), the EV-meter branch of
`_hybrid_ev_by_block`, `_hybrid_ev_slot_moves`, `_hybrid_ev_brackets`' fold, the Overview's `hb`/`hf`
SQL, Insights' hybrid swap, and the per-request `slots_with_bill_split` reads (query budgets return to
their pre-#256 counts or below). Kept from #257: the switch, the help, `_house_brackets` (a device's
single rate can still overshoot one of the main's slices on a two-rate half-hour, in either view).

The accounts without an EV meter keep their readers' dispatch paths (`_dispatch_ev_slot_map`,
`_ev_slot_share`): their stored shares already reserve the car, so those paths only place the car
beside them. A test builds that half-hour through settle() (not by writing shares by hand, as the
28 Nov check did) and asserts every page agrees.

### 3.4 Filling history: the settle sweep

The columns need no schema revision: `_ensure_schema` adds a missing column on open, so a revision-5
backup and an imported v4 database gain them (`EMT_SCHEMA` stays 5; `test_schema_baseline` holds).
What they need is values. The settle history sweep already walks every half-hour through settle() and
writes only where the answer differs, once per `_SETTLE_HISTORY_VERSION`, and again after an import
(`force`). Raising the version to **3** fills Octopus's view on:

- every running install, on its first start of the release;
- a restored backup — its `store_meta` carries the version it was swept at;
- an imported v4 database (below).

The sweep's "differs" must count the `_oct` columns (a NULL where settle has a value differs), and the
write is `_write_half_hour`'s, which takes both views in its one transaction.

**Self-healing.** A whole-row rewrite of a settled sub-meter row (`append_block_replace`, the round-trip
pattern) would reset the `_oct` columns; settle's next write of the half-hour, or the next sweep, puts
them back. Any such writer found while building is fixed to carry them, as `imp_kwh_grid` is.

### 3.5 The v4 floor (4.5.23)

An imported v4 database is settled by the same sweep (`force` after the import), so it needs nothing
of its own. What it brings:

- **IOG-SMB half-hours v4 settled itself** (4.5.7 onwards): `measured_cost` carries the breakdown
  (`home_kwh`, `ev_kwh`; `v4import/rules.py` carries those columns), so settle() applies it and writes
  Octopus's view;
- **v4's imported API history**: no breakdown (v4 wrote no `measured_cost` row; the importer's
  transform 3c writes an `IMPORTED` bill with no split), so the `_oct` columns stay NULL and the
  charger's view is shown — there is no Octopus split to show;
- **4.5.23's hold-back** is in the import (an `octopus_ask` 'hold' row): a held answer is not stored
  (`_store_bill` is skipped), so `measured_cost` has no breakdown for it and settle() writes no
  Octopus view until the hold ends and the answer is stored.

"Octopus has split" is settle's own fact (`settle_facts`): the half-hour's breakdown is held, it
carries an EV figure, and the agreement is one Octopus splits (`split_at`, IOG-SMB) — exactly where
`Facts.ev_kwh` is Octopus's EV rather than the completed dispatch. `Facts.split` records it.

The import spec gains a line (no new transform), and the build adds an import test: a 4.5.23-shaped
fixture with an EV meter, a battery and a breakdown that overlaps them, imported and swept, shows
Octopus's car and the battery cut on every page.

## 4. What it costs

- Three columns on `blocks`, NULL on every main row and on every account without an EV meter.
- One sweep of history on each install's first start, beside the live tick, as every sweep runs: held
  until startup's writes have settled (`_hold_sweep_after_startup`: 60 s after startup, no poll running,
  at most 5 min), then a day a transaction, the loop yielded between. The tick is not paused — only a
  restore (a v4 import is one), a delete and a vacuum pause it, and a pause across a half-hour boundary
  costs an interpolated block, where a commit stall costs only a late tick (blocks hold register
  readings; nothing is lost). After a restore or upgrade the SD card has shown about a minute of 2–6 s
  stalls. Version 3 writes only the half-hours Octopus has split on an account with an EV meter, and
  on each only the `_oct` columns: the build measures the walk on the prod copy, the soak on the Pi.
- settle() does a second share calculation per settled half-hour with an EV meter: arithmetic only.

## 5. Order of the build

1. settle(): Octopus's view in `Settled` and `DeviceCost`; unit tests on the made-up half-hour
   (main 4.000, charger 1.900, battery 2.080, Octopus's car 1.980 → battery 2.020).
2. The columns, `_write_half_hour`, the sweep's "differs", `_SETTLE_HISTORY_VERSION = 3`.
3. Readers, one at a time, each with its test across pages (day chart = Usage Stats day = HH =
   brackets = Overview = Insights, in both views and before Octopus splits).
4. Delete the read-side fold; query budgets; architecture count.
5. The switch, help and changelog from #257; close #257.
6. v4 import test at the floor; the import spec and `docs/reference/` pages.
7. Check on the prod copy: 25 Nov reads EV 37.969 / Direct 3.840 on, 38.300 / 3.216 off, on every page;
   27–28 Nov the same either way. Then a soak on the Pi for the sweep's stalls.

## 6. Decided

- Octopus's view is the default; the charger's is the switch off (28 Nov 2026, the user).
- Until Octopus splits a half-hour, both views are the charger's (28 Nov 2026, the user).
- Where Octopus's car and the battery overlap, the battery is cut, not the car (28 Nov 2026, the user:
  "3 is just wrong because it's neither the zappi or octopus value for the car").
- The bill card always shows Octopus's split, whatever the switch.
- Stored, written by settle(), not worked out on read (28 Nov 2026, the user).

## 7. Open

- **A charger account's half-hour with no charger row** (the charger set up after Intelligent began, its
  sensor history not covering the whole period) — *decided and built, 28 Nov 2026 (the user): where the
  sensor history does not reach, the car is Octopus's split* (the main's EV split: Octopus's once it has
  split, the completed dispatch before). settle() reserves it there as it does with no charger, so the
  other devices' stored shares leave it room; the day chart, Usage Stats and the brackets place it under
  the charger's own series (`usage_view._split_without_charger`, `_place_split_car`; the day chart's
  `_car_split`), as the Overview and Insights already did, with the switch on or off. None of the
  databases to hand has such a half-hour; `test_car_share_stored` builds one.
- **The sweep on the Pi**: measured on the prod copy (a month, 1,440 half-hours, 750 written, 0.2 s on the
  Mac); the soak measures its stalls on the SD card.
