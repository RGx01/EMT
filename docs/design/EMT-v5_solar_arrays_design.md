# Solar arrays: more than one, and their history

*Design — 2 Dec 2026, decided and built the same day (archiving an inverter, §6: decided and built 3 Dec); reworked as inverters and strings the same evening (§5,
which overrides §3.1, §3.4–§3.6 where they differ). Builds on the solar yield design (29 Nov 2026,
`docs/design/EMT-v5_solar_yield_design.md`), which gave the Site one yield sensor and one PV power sensor.*

## 1. Why

A home can have more than one set of panels: two roofs, an east and a west string, a garage, each with
its own yield sensor, and often an inverter whose own total covers some or all of them. The user, 2 Dec
2026:

> I think we need the ability to add arrays as well as combined arrays. Usage stats should have the
> ability to stack individual arrays within the combined array. There should also be the ability to
> add historical sensors much in the same way we can with devices.

Today one sensor is the Site's whole yield, and changing it clears the table and starts again from
HA's statistics, so a renamed entity loses its history.

## 2. Decided (2 Dec 2026, the user)

- **Arrays, and combined arrays.** An array has a yield sensor. A combined array holds arrays and is a
  **measured** sensor (an inverter's total, say). Where a combined array has **no sensor of its own**, EMT
  **adds up its arrays** to make it.
- **Usage Stats stacks each array inside its combined array.**
- **History sensors, as devices have them.** Each array (combined ones too) has its live sensor and,
  for history only, older sensors.
- **Where two of an array's sensors overlap in time, the newest wins.** EMT takes each half-hour from the
  newest sensor that holds it, and an older sensor only where the newer ones hold nothing — **or hold 0
  where an older one holds more** (a sensor HA knew before it was wired up can read 0 for days).
- **History sensors can be reordered**, and each shows the dates it covers and where a newer one takes
  over from it: "a user setting up from scratch is bound to make mistakes."
- **One entity on one array only**: the same sensor on two arrays is refused on save.
- **A history sensor can have a "use until" date**, for one still reporting after it was replaced (the user:
  "a great idea if it's still reporting"): none of its half-hours after that day is used.
- **A combined array that reads more or less than its arrays is the user's to judge.** A home may have
  three arrays and set up two; the difference shows as the combined array's rest, never as a warning.
- **PV power per array**, each with a tick to show it on Live Power. Where no array's is ticked, the
  combined array's PV power sensor is shown, as the Site's is today.

## 3. The design

### 3.1 Arrays

`solar_arrays` (new): `id`, `name`, `parent_id` (the combined array it sits in; NULL at the top),
`position` (order on the page), `show_power` (the Live Power tick), `added_at`. An array with arrays
under it is a combined array. One level only: a combined array is not put inside another.

The Site's yield is the sum of its **top-level** arrays: a combined array counts once, its own figure,
never its arrays as well.

### 3.2 Their sensors

`solar_sensors` (new), shaped as `device_sensors` (device sensors design §2): `id`, `array_id`, `kind`
(`yield` | `power`), `entity_id`, `role` (`primary` | `secondary`), `position`, `origin`
(`configured` | `rename`), `added_at`. One primary per array and kind, the live one; secondaries are for
the yield's history only, never read live.

Their own tables, not `meters` and `device_sensors`: a device is a sub-meter, and dozens of queries sum
every sub-meter into the bill (solar yield design §3.1). The yield is never consumption.

**Newest** is the array's own order, as a device's: the primary, then the history sensors in their
order, newest first. A sensor renamed out from under the array goes first among its history sensors
(§3.5); one added by hand goes last, taken to be older than those listed; either can be moved.

An entity is on one array at most, per kind (`UNIQUE (kind, entity_id)`), so a yield sensor is never
counted on two arrays; Settings refuses the save and names the other array.

### 3.3 Each sensor's half-hours, kept apart

`solar_yield` is keyed by **sensor and half-hour** (`sensor`, `period_start`; the half-hour alone before).
A row names no array: which array a sensor is on is `solar_sensors`' to say, so moving a sensor moves
nothing stored. The sync (`solar_yield.sync`, unchanged in how it reads HA: 5-minute statistics for the
ten days HA keeps them, hourly ones for the history, an estimate never replacing a 5-minute figure) runs
**once per yield sensor**, each with its own history mark (`solar_yield_history` becomes one per sensor).

**An array's half-hour is worked out when it is read**, never stored: from its sensors, newest first, the
first that holds the half-hour — passing over a 0 where an older sensor holds more, and a history sensor's
half-hours from its use-until date (§2). So adding a history sensor, removing one, reordering them or
setting a date never asks HA again, and only the sensor added is fetched (`solar_yield.resolve`).

**When:** each array's live sensor 2½ minutes after each half-hour, as before; a sensor added within a minute;
a history sensor once a day after its first pass.

A combined array with no sensor of its own is its arrays added up, half-hour by half-hour. With a
sensor, it is its own figure.

### 3.4 Usage Stats

- `has_solar` stays; beside it, `solar_arrays` lists the arrays (id, name, parent, combined, measured), from the
  store (`usage_view._solar_meta`), only where there is solar: a home without it gets the payload it got.
- Each day's and half-hour's row gains `solar` — `{array_id: kwh}` for every array — beside `solar_kwh`
  (the Site's total, §3.1) and `solar_est_kwh`, which keep their meaning. None where nothing is held.
- **The Solar yield view stacks the arrays.**
  - Top-level arrays stack side by side in the bar.
  - A **measured** combined array is drawn as its arrays, stacked, plus **"rest of <name>"**: its own
    figure less its arrays'. Where its arrays add up to more than it (losses, rounding, clocks), the rest
    is drawn as 0 and the hover gives both figures. Either way it is the user's to judge (§2): an array
    not set up shows as the rest, and nothing warns.
  - An **added-up** combined array is just its arrays.
  - The hover gives each array, the combined total and the Site total; the table gains a column per
    array.
  - Export below the axis, as today.
- The fingerprints and the change poll fold in every sensor's rows, as they fold the table in today.

### 3.5 Settings

The Site tab's two solar fields become a **Solar** section:

- **The arrays**, in order: add an array, add a combined array, move an array into or out of one, rename,
  remove.
- **Each array:** a yield sensor, **History sensors (optional)** under it with the same entity picker (as
  the device screen's), a PV power sensor and its **Show on Live Power** tick.
- **The history sensors in order, with their dates.** Each sensor shows the first and last day it holds,
  the days the array takes from it, and the date a newer sensor takes over from it ("superseded by `<id>`
  from 3 Mar 2025", or "not used from" its use-until date), or "not used" where newer sensors cover all it
  holds (`solar_yield.sensor_use`). Up and down move it, and a **Use until** date (a local day, inclusive;
  stored as the UTC start of the next) cuts it; the dates follow on save, as the array is worked out on
  read (§3.3). A sensor whose statistics HA hasn't been asked for yet says so.
- **Changing an array's yield sensor asks "Keep `<old id>` as a history sensor?"**, yes by default (the
  device sensors design §3). Yes keeps its half-hours and puts it first among the history sensors. No
  drops it and its half-hours.
- Removing an array drops its sensors and their half-hours, and says so before it does.

### 3.6 Live Power

One PV dial per array whose PV power sensor is ticked: on the first battery's card as today, or on the
Solar card without a battery. Where none is ticked, the combined array's PV power sensor, or the one
top-level array's.

### 3.7 Upgrading

On the first open, the Site's yield sensor and PV power sensor become one top-level array, **"Solar"**,
with them as its primaries. Its half-hours are kept: they gain its id, and its history mark becomes that
sensor's, so nothing is fetched again. A Site with no yield sensor gets no array.

The tables are added by `_ensure_schema`, with no revision (as the car-share columns were), so a backup
from 2026.12.0 restores into this version and is upgraded on its first open. `solar_yield` changes its key,
so it is rebuilt once, copying its rows. The importer still drops the yield (v4 had none), and a restore
re-syncs anything HA still holds.

## 4. Open

Nothing. The device sensors design chose no dates on a device's sensors (§2 there); a solar history sensor has
one because the yield is worked out on read, so a date moves nothing stored and can be changed back.

## 5. Inverters and strings (2 Dec 2026, the same evening)

Seen on staging, the user:

> I think we need a hierarchy of inverters and arrays. so user labels an inverter and adds either a total pv
> sensor and/or arrays of total yields. if there's more than 1 string in an inverter with a power sensor for
> each it gets its own overview card. else the single pv sensor stays on the battery card. if there's no yield
> sensors on the strings it should not use the arrays in usage stats. the x button to remove should be a
> labelled Delete. currently it doesn't work.

### 5.1 Decided (the user)

- **Inverters, each with strings.** A top-level row is an inverter (labelled), a row under it a string. An
  inverter has an optional total yield sensor (with history sensors) and an optional total PV power sensor;
  a string the same, its own. **Several inverters**; the Site's yield is theirs added up. The tables stay
  (§3.1, §3.2): `parent_id` already was the hierarchy, so a lone top-level array is an inverter with no strings
  and a combined array an inverter with strings — **no upgrade step**.
- **The battery on an inverter** (`solar_arrays.battery_meter`, on an inverter only): its Live Power card's PV
  dial is that inverter's total. **With one inverter and one battery they go together without asking**,
  worked out on read (`solar_yield.battery_links`), never stored, so adding a second inverter or battery
  undoes it until one is chosen and nothing goes stale; `'none'` says no battery.
- **Live Power** (`solar_yield.live_power_plan`; replaces §3.6 and the Live Power tick, whose column is no
  longer read): an inverter's total is its own PV power sensor, else its strings' added up. Linked, the total
  is the battery card's one PV dial — no extra dials squeezed onto a battery card. An inverter with **no
  battery** has a Solar card of its own, one dial; one with **two or more string power sensors** has a Solar
  card with a dial per string, linked or not. Asked whether the second inverter always gets a card of its own,
  the user put the choice the other way: link a battery to an inverter; which is what this does.
- **Usage Stats** (replaces §3.4's stacking): only strings **with a yield sensor** are stacked, under their
  inverter, with "rest of" it where it has a total sensor; an inverter none of whose strings has one is its
  total alone; inverters stand side by side (`usage_view._solar_meta` lists only what is drawn).
- **Names once among their siblings** (§2 had one array name per Site): two inverters may each have an "East".
- **Settings**: **Delete** buttons, labelled, for an inverter, a string and a history sensor; **Add string**
  inside an inverter; **Add another inverter** at the bottom; a string can move to another inverter. EMT's own
  dialog asks before a delete and before dropping a replaced sensor, never the browser's `confirm()`.

### 5.2 "It didn't stick"

The user deleted an array, pressed the card's Save, saw it gone, and found it back on the next visit. Every
local attempt to reproduce it saved (a delete, a reload, a restart). What the card did on a **refused** save
explains it: the server answered 400 with its reason, the page put the reason in the alert at the top of the
page — out of view below the fold — and redrew the card from its own unsaved state, the array gone and the
status cleared. It looked saved; the next visit read the server's. Plausible refusals on staging: two arrays
with one name (§2's rule), or one sensor on two arrays. Now a refusal is said in the card's own status line, in
the danger colour, and the card keeps the changes and its Save button; only a successful save redraws from what
the server answers.


### 5.3 Totals, and history sensors by their data (3 Dec 2026)

Seen on staging with real strings, the user: an inverter's yield sensor measures the same thing as its strings
added up — not AC against DC — and the "rest of" it was non-zero only because the string sensors started part
way into the month; in later months it was 0. Decided:

- **"Rest of <inverter>" is the inverter's own figure in the half-hours none of its strings holds** — before their
  sensors started — worked out per half-hour (`solar_yield.resolve`'s `unsplit`, `u<id>` in the rows), never its
  total less its strings' where they report: nothing goes on top of them. It is drawn, listed, tabled and hovered
  **only in a period where it is above 0** (the month the strings started), absent in later ones.
- **An inverter's total** is its own sensor where it holds the half-hour, else its strings added up. The table
  has each string, the rest where shown, **a total column per inverter**, and the last column, **Total** (was
  "Solar yield"): the Site's, the inverters' totals added up. **With one inverter** its total *is* Total, so it
  has no column of its own — two columns saying the same.
- **History sensors in the order they started**, newest first, from each one's first held half-hour (read with
  the config, so the page, `resolve` and `sensor_use` share one order); one holding nothing yet goes last. Moving
  one by hand stores the order and marks the row (`solar_arrays.history_manual`); "Order them by when each started"
  clears the mark — the positions stay, unread, until then.
- **Superseded from the next newer sensor's first reading**, where the older one holds anything from then on —
  what `resolve` does there, as the newer wins wherever it holds.
- **The end date (use until) is folded away** under each history sensor ("Set an end date") and shown where one
  is set; stored as before.
- **"No readings since <date>"** where a history sensor's last half-hour is 14 days or more before a newer
  sensor's latest on the same row. Said only: a sensor is never ended by itself.

The HH view's rows are each half-hour's own, not aggregated, and carry `solar` rather than `solar_by`: its
strings read as nothing held (found here; `barSolarBy` reads either).

## 6. Archiving an inverter (3 Dec 2026, decided and built the same day)

The user, the morning after §5.3:

> we may need an archive inverter option also. the idea being that in the event of a field replacement we could
> keep the history and set up a new one. not sure what would happen if same sensor names were reused on the new
> replacement

and then: "what if user moves house?"

### 6.1 When it is not needed

- **The replacement reuses the old entity ids and the layout is the same.** Nothing to do. HA's statistics for an
  id carry on across the swap (a `total_increasing` counter that falls back towards 0 is a meter reset, not
  negative yield), so EMT sees one inverter with continuous history.
- **New entity ids, same layout.** History sensors already cover it (§3.2, §5.3): the new sensor is the
  inverter's own, the old one a history sensor, and the hand-over is read from the data.

Archiving is for keeping the old inverter as **its own, named thing**: the layout changed (other strings, an
inverter split or merged), the user wants old and new apart, or the house is a different one (§6.5).

### 6.2 Decided (the user)

- **The device policy, word for word.** A device is **Archive**d from a date with an optional reason, comes back
  with **↩ Unretire** (refused while a live device uses its sensor, `BlockStore.unretire_meter`), and goes for
  good with **✕ Remove**, whose dialog says to take a backup first. A solar inverter does the same, in the same
  words. §5.1's **Delete** buttons become **✕ Remove**.
- **Lifetime stats.** An archived inverter's history stays in Usage Stats; its columns appear only in a period
  where it holds yield above 0, so a lifetime view shows old and new side by side and a later year only the new.
- **Settings:** archived inverters in a collapsed **Archived inverters** section under the live ones.

### 6.3 The design

- **An inverter is archived, with its strings.** A string is never archived alone; a string's sensor replaced
  is a history sensor (§3.2). `solar_arrays` gains `archived_at` (naive UTC, the start of the chosen local day;
  exclusive, as `use_until` is) and `archived_reason`, set on the inverter row only. Two `ADD COLUMN`s.
- **From the archive date an archived inverter and its strings:** are not synced, unless a live array holds the
  same entity (below); have no Live Power card and no dial (`live_power_plan` passes them over); lose their
  battery link (`battery_links` counts live inverters only, so one live inverter and one battery link by
  themselves again). Their sensors stay configured, unread live, so ↩ Unretire brings them back as they were.
- **A reused entity is split by date, on read; nothing is copied.** `solar_yield` keeps each sensor's
  half-hours once (§3.3). An entity may be on **one live array and any number of archived ones**. Its holders
  are ordered by archive date; each archived holder reads it from the previous holder's archive date (from the
  start for the first) **up to its own**, and the live holder from the last. Without the start bound the new
  inverter would claim the old one's whole history: HA's statistics for a reused id cover both. `resolve` and
  `sensor_use` take the bounds from the config (`solar_yield.sensor_from`); none is stored, so an unretire or a
  removal moves nothing. Settings gives a shared sensor each array's own dates (`sensor_use` keys them by array
  as well): on the preview the replacement's one sensor first showed the archived inverter's days.
- **`UNIQUE (kind, entity_id)` goes**, as SQLite cannot say "one live array" across rows: `solar_sensors` is
  rebuilt without it on first open (a table rebuild, not `DROP`, which older SQLite refuses — §5.3's CI
  failure), and `api_solar_save` refuses an entity on two live arrays. `solar_yield_sensors` lists an entity
  once.
- **The archive date is offered, never guessed silently.** The dialog prefills the day after the inverter's
  sensors last held a half-hour, where that is a day or more ago (new entity ids: the old ones stopped);
  otherwise today. A reused id shows nothing in the data, so the user sets it. A house move prefills its date
  (§6.5).
- **↩ Unretire** is refused while a live array holds any of the inverter's sensors (yield or power), naming
  them, as a device's is. The date cannot be edited: unretire, then archive again.
- **✕ Remove** of an archived inverter drops the half-hours of its yield sensors that no other array holds
  (live or archived) — what the save's `before − after` already does, the entities being a set.
- **Usage Stats:** an archived inverter is labelled "<name> (archived <date>)", ordered after the live ones;
  "rest of" and its total column as any inverter's (§5.3), and only in a period where it is above 0. The Site's
  Total is every inverter's added up; the date bounds keep a reused entity from counting twice.

### 6.4 Settings

Under the live inverters, collapsed, **Archived inverters (n)**. Each shows its name, its strings and sensors
(read-only), "📦 Archived <date> — <reason>", **↩ Unretire** and **✕ Remove**. A live inverter gains
**Archive** beside **✕ Remove**, opening a dialog with the date and an optional reason, as a device's does.
Archiving saves at once, as a device's does, not with the card's Save; a card with unsaved changes asks to save
or discard them first.

### 6.5 A house move

EMT already finds a move: a new import supply point in the stored agreements is a **House move** home era, dated
at its first (`engine._find_home_eras`, the home eras design). Where one is newer than a live inverter's
`added_at`, Settings → Solar says so: "You moved on <date>. Archive <inverter> at that date?", with **Archive**
(the dialog, prefilled) and **Not now** (remembered per era in `store_meta`). Never archived by itself: someone
may have taken their battery and inverter with them (the flag-not-act rule, #334). A move to another supplier or
another Octopus account shows no new supply point, so no notice; the user archives by hand, as for a replaced
inverter. A new house with panels of its own: new inverters, and a reused entity id is split at the archive
date as in §6.3. A new house without: the Total stops at the move.

### 6.6 Open

Nothing. A refurbished replacement whose lifetime counter starts above the old one's never falls back, so HA
records the jump as yield in one hour. The sync already refuses it: a half-hour above `solar_yield.CEILING_KWH`
(50 kWh; 100 kWh for an hourly statistic) or a negative change is never stored, and the refusals are logged
("solar yield: refused …"), as the device and main-meter ceilings in `engine._apply_pass2` refuse a lost opener.
A jump under the ceiling (a new unit's factory-test kWh) is counted in its hour; accepted.
