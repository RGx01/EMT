"""The panels' yield, from Home Assistant's statistics (the solar yield design, 29 Nov 2026).

The Site's yield sensor is a kWh total (`state_class` total or total_increasing, as HA's Energy
dashboard takes). EMT does not follow it live: HA already keeps its statistics, 5-minute ones for
about ten days and hourly ones for as long as HA keeps long-term statistics (by default, for good),
and asking for them survives an EMT restart, an outage or a sensor added today with years behind it.

- **5-minute statistics** give each half-hour exactly (`engine._recorder_half_hours`, the setup gap's
  rule: all six rows, the row before, nothing negative). Asked for after each half-hour, from a little
  before the newest one held, and on the first run for the ten days HA keeps.
- **Hourly statistics** give the history before them, the whole of it once per sensor and then from a
  day before where the last pass ended: each hour split evenly between its half-hours and marked an
  estimate (`source = 'hour'`). A 5-minute figure replaces an estimate; an estimate never replaces a
  5-minute figure.
- **Each sensor's half-hours are kept apart** (the solar arrays design, 2 Dec 2026), each with its own
  history mark, and `resolve` works out each array's from them when it is read: newest first, a 0 giving
  way to an older sensor holding more, a history sensor's `use_until` honoured, a combined array with no
  sensor of its own its arrays added up.

Nothing here reads or writes a block: the yield is for Usage Stats to show, never consumption.
"""
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

HISTORY_KEY = "solar_yield_history"      # store_meta: {sensor: {"from", "through"}}: how far each one's hours are in
SHORT_TERM_DAYS = 10                      # HA's default for its 5-minute statistics
CEILING_KWH = 50.0                        # a half-hour beyond this is not a home's panels
UNITS = {"energy": "kWh"}                 # HA converts Wh / MWh to kWh for us
_DAY = timedelta(days=1)
_told = set()                             # sensors already logged as having no statistics
_HH = timedelta(minutes=30)


def _naive(dt):
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _iso_z(dt) -> str:
    return _naive(dt).isoformat() + "+00:00"


def half_hour_floor(dt):
    return dt.replace(minute=(dt.minute // 30) * 30, second=0, microsecond=0)


def hours_to_half_hours(rows) -> tuple:
    """HA's hourly statistics rows → ({half-hour start: kWh}, {reason: count}). Each hour's
    `change` (else the difference of `sum` from the hour before) is split evenly between its two
    half-hours. A negative change or one over the ceiling is refused. Naive UTC keys. Pure."""
    import statistics_probe as _sp
    byh = {}
    for r in rows or []:
        t = _sp._to_utc(r.get("start"))
        if t is not None:
            byh[_naive(t).replace(minute=0, second=0, microsecond=0)] = r
    out, refused = {}, {}
    for t in sorted(byh):
        r = byh[t]
        e = r.get("change")
        if e is None:
            prev = byh.get(t - timedelta(hours=1))
            if prev is not None and r.get("sum") is not None and prev.get("sum") is not None:
                e = float(r["sum"]) - float(prev["sum"])
        if e is None:
            refused["no_change"] = refused.get("no_change", 0) + 1
            continue
        e = float(e)
        if e < 0 or e > 2 * CEILING_KWH:
            why = "negative" if e < 0 else "ceiling"
            refused[why] = refused.get(why, 0) + 1
            continue
        out[t.isoformat()] = round(e / 2, 6)
        out[(t + _HH).isoformat()] = round(e / 2, 6)
    return out, refused


def five_minutes_to_half_hours(rows, lo, hi) -> tuple:
    """HA's 5-minute statistics rows → ({half-hour start: kWh}, {reason: count}) over [lo, hi),
    by the setup gap's rule (`engine._recorder_half_hours`), with the yield's own ceiling."""
    import engine as _eng
    got, refused = _eng._recorder_half_hours(rows, lo, hi)
    out = {}
    for k, v in got.items():
        if v > CEILING_KWH:
            refused["ceiling"] = refused.get("ceiling", 0) + 1
        else:
            out[k] = v
    return out, refused


async def _stats(ha, sensor, lo, hi, period):
    res = await ha.get_statistics([sensor], _iso_z(lo), _iso_z(hi), period=period,
                                  types=["change", "sum"], units=UNITS)
    return (res or {}).get(sensor) or []


async def _first_month(ha, sensor, now):
    """The first month HA holds a statistic for the sensor, or None: one cheap monthly ask."""
    import statistics_probe as _sp
    rows = await _stats(ha, sensor, datetime(2000, 1, 1), now, "month")
    starts = [t for t in (_sp._to_utc(r.get("start")) for r in rows) if t is not None]
    return _naive(min(starts)) if starts else None


async def sync(ha, store, sensor, now=None, yield_fn=None) -> dict:
    """Bring the stored yield up to date for `sensor`. Returns {five_minute, hours, refused,
    cleared, reason}. Never raises. `yield_fn`: awaited between HA's answers (the loop's turn)."""
    import asyncio as _aio
    res = {"five_minute": 0, "hours": 0, "refused": {}, "cleared": 0, "reason": None}

    def _refused(d):
        for k, v in (d or {}).items():
            res["refused"][k] = res["refused"].get(k, 0) + v

    async def _turn():
        await (yield_fn() if yield_fn else _aio.sleep(0))
    try:
        if not sensor:
            res["reason"] = "no_sensor"
            return res
        if ha is None:
            res["reason"] = "no_ha"
            return res
        now = _naive(now or datetime.now(timezone.utc))
        hi = half_hour_floor(now)

        # 5-minute statistics: from a little before the newest held, else the days HA keeps
        last = store.solar_yield_latest("5minute", sensor)
        floor5 = half_hour_floor(now - timedelta(days=SHORT_TERM_DAYS))
        lo = max(floor5, datetime.fromisoformat(last) - timedelta(hours=1)) if last else floor5
        t = lo
        while t < hi:
            u = min(hi, t + _DAY)
            # from 5 minutes before, so the half-hour's row before is in the answer
            rows = await _stats(ha, sensor, t - timedelta(minutes=5), u, "5minute")
            got, why = five_minutes_to_half_hours(rows, t, u)
            res["five_minute"] += store.upsert_solar_yield(got, "5minute", sensor)
            if rows:
                _refused({k: v for k, v in why.items() if k != "incomplete"})
            t = u
            await _turn()

        # hourly statistics: the whole history once per sensor, then from a day before where the
        # last pass ended — so a stretch the 5-minute ones no longer reach (EMT off for a fortnight)
        # still comes back, as an estimate. Up to the last whole hour: an estimate never replaces a
        # 5-minute figure, so the hours the 5-minute ones cover cost nothing.
        marks = store.get_meta(HISTORY_KEY) or {}
        if not isinstance(marks, dict) or "sensor" in marks:      # none, or a pre-arrays mark not upgraded
            marks = {}
        hist = dict(marks.get(sensor) or {})
        end = hi.replace(minute=0)
        if hist.get("through"):
            t = datetime.fromisoformat(hist["through"]) - _DAY
        else:
            t = await _first_month(ha, sensor, now)
            hist = {"from": t.isoformat() if t else None}
        first_pass = not hist.get("through")
        while t is not None and t < end:
            u = min(end, t + timedelta(days=31))
            got, why = hours_to_half_hours(await _stats(ha, sensor, t, u, "hour"))
            res["hours"] += store.upsert_solar_yield(got, "hour", sensor)
            _refused(why)
            t = u
            await _turn()
        if first_pass and not hist.get("from"):
            # HA holds no statistics for it (not a kWh total with a state_class, or brand new): nothing
            # marked done, so the next pass asks again — one monthly ask a half-hour
            res["reason"] = "no_statistics"
            if sensor not in _told:
                _told.add(sensor)
                logger.warning("solar yield: Home Assistant has no statistics for %s — it needs to be an energy "
                               "sensor (kWh) with a state_class of total or total_increasing", sensor)
            return res
        hist["through"] = end.isoformat()
        marks = store.get_meta(HISTORY_KEY) or {}             # afresh: another sensor's pass may have run
        if not isinstance(marks, dict) or "sensor" in marks:
            marks = {}
        marks[sensor] = hist
        store.set_meta(HISTORY_KEY, marks)
        if first_pass:
            logger.info("solar yield: HA's hourly history for %s — %d half-hour(s) from %s",
                        sensor, res["hours"], (hist.get("from") or "none")[:10])
        if res["refused"]:
            logger.info("solar yield: refused %s", res["refused"])
    except Exception as e:
        res["reason"] = "error"
        logger.warning("solar yield: sync failed: %s", e)
    return res


# ── An array's yield, worked out on read (the solar arrays design, 2 Dec 2026) ─────────────────────
def array_sensors(config: dict) -> dict:
    """`{array id: [(entity_id, use_until or None)]}` — each array's yield sensors, newest first: its
    primary, then its history sensors in their order. A primary's use_until is never set. An archived
    inverter's arrays (§6) end at its archive date where that is earlier. See `sensor_from` for the start."""
    arrays = config.get("arrays") or []
    out = {a["id"]: [] for a in arrays}
    ends = {a["id"]: a.get("archived_at") for a in arrays}
    for x in config.get("sensors") or []:
        if x["kind"] == "yield" and x["array_id"] in out:
            u = x.get("use_until") if x["role"] == "secondary" else None
            e = ends.get(x["array_id"])
            if e and (u is None or e < u):
                u = e
            out[x["array_id"]].append((x["entity_id"], u))
    return out


def sensor_from(config: dict) -> dict:
    """`{(array id, entity_id): naive-UTC start}` — where an array starts reading a yield sensor it shares with
    an archived inverter (§6: a replacement reusing the old one's entity ids). The holders in archive-date order:
    each archived one from the previous one's archive date (the first from the start), the live one from the
    last. Only shared sensors are listed; none is stored, so an unretire or a removal moves nothing."""
    ends = {a["id"]: a.get("archived_at") for a in config.get("arrays") or []}
    holders = {}
    for x in config.get("sensors") or []:
        if x["kind"] == "yield" and x["array_id"] in ends:
            holders.setdefault(x["entity_id"], []).append(x["array_id"])
    out = {}
    for ent, aids in holders.items():
        if len(aids) < 2:
            continue
        prev = None
        for aid in sorted(aids, key=lambda a: (ends[a] is None, ends[a] or "", a)):
            if prev:
                out[(aid, ent)] = prev
            if ends[aid]:
                prev = ends[aid]
    return out


def _live(config: dict) -> list:
    """The arrays of live inverters, in order (an archived inverter's strings read its archive date)."""
    return [a for a in config.get("arrays") or [] if not a.get("archived_at")]


def pick(cands):
    """One half-hour from an array's sensors, newest first: `cands` is `[(kwh, estimated)]`, a sensor
    with nothing for the half-hour left out. The newest wins; a 0 gives way to an older sensor holding
    more (a sensor HA knew before it was wired up reads 0). None when none holds it."""
    first = None
    for kwh, est in cands:
        if first is None:
            first = (kwh, est)
        if kwh > 0:
            return (kwh, est)
    return first


def resolve(config: dict, rows) -> dict:
    """Every array's half-hours and the Site's, from each sensor's (`rows`: `(sensor, period_start, kwh,
    estimated)`). Returns `{"arrays": {id: {ps: (kWh, kWh of it from HA's hours)}}, "site": {ps: the same},
    "unsplit": {inverter id: {ps: the same}}}`.

    - An inverter or string with yield sensors: per half-hour, `pick` over them newest first, each history
      sensor only before its `use_until`.
    - An inverter with strings: its own sensor where it holds the half-hour, else its strings added up (an
      inverter with no sensor of its own: its strings added up throughout).
    - `unsplit`: for an inverter with a sensor of its own and strings with yield sensors, its own figure in the
      half-hours none of its strings holds (before their sensors started) — what Usage Stats draws as the
      inverter there, so the bar is never empty, and never on top of its strings (the solar arrays design §5.3).
    - The Site: its inverters' totals added up."""
    by_sensor = {}
    for sensor, ps, kwh, est in rows:
        by_sensor.setdefault(sensor, {})[ps] = (float(kwh), bool(est))
    sens = array_sensors(config)
    frm = sensor_from(config)
    arrays = config.get("arrays") or []
    kids = {}
    for a in arrays:
        if a.get("parent_id") is not None:
            kids.setdefault(a["parent_id"], []).append(a["id"])
    out = {}
    for a in arrays:                                  # the arrays with sensors of their own
        mine = sens.get(a["id"]) or []
        if not mine:
            continue
        held = {}
        for ent, _until in mine:
            for ps in by_sensor.get(ent) or {}:
                held[ps] = True
        got = {}
        aid = a["id"]
        for ps in held:
            v = pick([by_sensor[e][ps] for e, until in mine
                      if ps in (by_sensor.get(e) or {}) and not (until and ps >= until)
                      and not (frm.get((aid, e)) and ps < frm[(aid, e)])])
            if v is not None:
                got[ps] = (v[0], v[0] if v[1] else 0.0)
        out[a["id"]] = got
    unsplit = {}
    for a in arrays:                                  # an inverter with strings: its total, half-hour by half-hour
        if a["id"] not in kids:
            continue
        summed = {}
        for k in kids[a["id"]]:
            for ps, (kwh, est) in (out.get(k) or {}).items():
                t = summed.get(ps, (0.0, 0.0))
                summed[ps] = (t[0] + kwh, t[1] + est)
        own = out.get(a["id"])
        if own is None:                               # no sensor of its own: its strings added up
            out[a["id"]] = summed
            continue
        # its own sensor where it holds the half-hour, else its strings added up (§5.3); and where none of its
        # strings holds it — before their sensors started, say — its own figure is the inverter's unsplit yield
        total = dict(summed)
        total.update(own)
        out[a["id"]] = total
        if any(sens.get(k) for k in kids[a["id"]]):     # strings with a yield sensor, held here or not
            unsplit[a["id"]] = {ps: v for ps, v in own.items() if ps not in summed}
    site = {}
    for a in arrays:
        if a.get("parent_id") is not None:
            continue
        for ps, (kwh, est) in (out.get(a["id"]) or {}).items():
            t = site.get(ps, (0.0, 0.0))
            site[ps] = (t[0] + kwh, t[1] + est)
    return {"arrays": out, "site": site, "unsplit": unsplit}


def sensor_use(config: dict, rows) -> dict:
    """What each yield sensor gives its array, for Settings (the solar arrays design §3.5): `{entity:
    {"used": [first, last, n] or None, "over": {"by": entity, "from": ps} or None}}` — the half-hours
    `resolve` takes from it, and where the next newer sensor takes over: from that sensor's first reading
    (or its own use-until date, where earlier). Only arrays with more than one yield sensor, or one shared with an
    archived inverter (§6), are looked at; a lone sensor is used for all it holds. Each is also keyed
    `(array id, entity)`: a shared sensor's figures differ by array."""
    by_sensor = {}
    for sensor, ps, kwh, est in rows:
        by_sensor.setdefault(sensor, {})[ps] = float(kwh)
    out = {}
    frm = sensor_from(config)
    archived = {a["id"] for a in config.get("arrays") or [] if a.get("archived_at")}
    shared = {e for _a, e in frm}                     # a sensor on an archived inverter and another (§6)
    for aid, mine in array_sensors(config).items():
        if len(mine) < 2 and not any(e in shared for e, _u in mine):
            continue
        # a sensor shared with an archived inverter (§6): this array's half-hours of it only
        mine_rows = {e: {ps: v for ps, v in (by_sensor.get(e) or {}).items()
                         if not (frm.get((aid, e)) and ps < frm[(aid, e)])} for e, _u in mine}
        info = {e: {"used": None, "over": None} for e, _u in mine}
        held = sorted({ps for e, _u in mine for ps in mine_rows[e]})
        for ps in held:
            cands = [(e, mine_rows[e][ps]) for e, until in mine
                     if ps in mine_rows[e] and not (until and ps >= until)]
            chosen = None
            for e, kwh in cands:
                if chosen is None:
                    chosen = e
                if kwh > 0:
                    chosen = e
                    break
            if chosen is not None:
                u = info[chosen]["used"]
                info[chosen]["used"] = [ps, ps, 1] if u is None else [u[0], ps, u[2] + 1]
            for e, until in mine:                     # held here, not chosen: taken over from here
                if e == chosen or ps not in mine_rows[e] or info[e]["over"] is not None:
                    continue
                if until and ps >= until:
                    info[e]["over"] = {"by": None, "from": until}
                elif chosen is not None:
                    info[e]["over"] = {"by": chosen, "from": ps}
        # Superseded from the next newer sensor's first reading (§5.3), where this one holds anything from then on
        # — what resolve does there (the newer wins wherever it holds), said by the dates rather than only where
        # both hold the same half-hour. Its own end date, where earlier, says it instead.
        firsts = {e: min(mine_rows[e]) for e, _u in mine if mine_rows[e]}
        for i, (e, until) in enumerate(mine):
            newer = next((n for n, _nu in reversed(mine[:i]) if n in firsts), None)
            if newer is None or e not in firsts or max(mine_rows[e]) < firsts[newer]:
                continue
            if until and until <= firsts[newer]:
                info[e]["over"] = {"by": None, "from": until}
            else:
                info[e]["over"] = {"by": newer, "from": firsts[newer]}
        for e in info:                                # a sensor on two arrays (§6): the live array's says it,
            if e not in out or aid not in archived:   # and each array's own under (array id, entity)
                out[e] = info[e]
            out[(aid, e)] = info[e]
    return out


def battery_links(config: dict, batteries) -> dict:
    """`{inverter id: battery meter id or None}` — the battery each inverter's PV shows with on Live Power (the
    solar arrays design, inverters). An inverter's own choice where it names a battery still set up; 'none' for
    none; unset, the home's one battery when it has exactly one inverter and exactly one battery. Decided on
    read, never stored: adding a second inverter or battery undoes it until one is chosen, and nothing goes stale."""
    batteries = list(batteries or [])
    tops = [a for a in _live(config) if a.get("parent_id") is None]     # an archived inverter has none (§6)
    out = {}
    for a in tops:
        b = a.get("battery_meter")
        if b == "none":
            out[a["id"]] = None
        elif b:
            out[a["id"]] = b if b in batteries else None
        else:
            out[a["id"]] = batteries[0] if (len(tops) == 1 and len(batteries) == 1) else None
    return out


def live_power_plan(config: dict, batteries) -> dict:
    """Where Live Power shows the panels' power (the solar arrays design, inverters, 2 Dec 2026):
    `{"battery": {battery meter id: [PV power entities, summed]}, "cards": [{"id", "name", "dials":
    [(label, [entities, summed])]}]}`.

    - An inverter's total is its own PV power sensor, else its strings' added up.
    - Linked to a battery: the total is that battery card's PV dial; with 2+ string power sensors the
      inverter also has a card of its own, a dial per string.
    - Not linked: a card of its own — a dial per string with 2+ string power sensors, else one for the total.
    An inverter with no power sensor at all shows nothing."""
    arrays = _live(config)                            # an archived inverter shows nothing live (§6)
    power = {x["array_id"]: x["entity_id"] for x in config.get("sensors") or []
             if x["kind"] == "power" and x["role"] == "primary"}
    links = battery_links(config, batteries)
    out = {"battery": {}, "cards": []}
    for inv in (a for a in arrays if a.get("parent_id") is None):
        strings = [(s["name"], power[s["id"]]) for s in arrays
                   if s.get("parent_id") == inv["id"] and s["id"] in power]
        total = [power[inv["id"]]] if inv["id"] in power else [e for _n, e in strings]
        bat = links.get(inv["id"])
        if bat and total:
            out["battery"].setdefault(bat, []).extend(total)
        if len(strings) >= 2:
            out["cards"].append({"id": inv["id"], "name": inv["name"], "dials": [(n, [e]) for n, e in strings]})
        elif not bat and total:
            out["cards"].append({"id": inv["id"], "name": inv["name"], "dials": [("PV", total)]})
    return out
