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
- **The table follows the sensor**: a different sensor clears it and starts again.

Nothing here reads or writes a block: the yield is for Usage Stats to show, never consumption.
"""
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

HISTORY_KEY = "solar_yield_history"      # store_meta: {"sensor", "from", "through"}: how far the hours are in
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
        held = store.solar_yield_sensor_stored()
        if held and held != sensor:
            res["cleared"] = store.clear_solar_yield()
            store.set_meta(HISTORY_KEY, None)
            logger.info("solar yield: the Site's sensor changed — cleared %d half-hour(s)", res["cleared"])
        hi = half_hour_floor(now)

        # 5-minute statistics: from a little before the newest held, else the days HA keeps
        last = store.solar_yield_latest("5minute")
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
        hist = store.get_meta(HISTORY_KEY) or {}
        if not (isinstance(hist, dict) and hist.get("sensor") == sensor):
            hist = {}
        end = hi.replace(minute=0)
        if hist.get("through"):
            t = datetime.fromisoformat(hist["through"]) - _DAY
        else:
            t = await _first_month(ha, sensor, now)
            hist = {"sensor": sensor, "from": t.isoformat() if t else None}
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
        store.set_meta(HISTORY_KEY, hist)
        if first_pass:
            logger.info("solar yield: HA's hourly history for the Site's sensor — %d half-hour(s) from %s",
                        res["hours"], (hist.get("from") or "none")[:10])
        if res["refused"]:
            logger.info("solar yield: refused %s", res["refused"])
    except Exception as e:
        res["reason"] = "error"
        logger.warning("solar yield: sync failed: %s", e)
    return res
