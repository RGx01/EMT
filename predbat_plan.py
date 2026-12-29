"""
predbat_plan.py — Predbat's plan from Home Assistant, for the Overview's Live Power and battery cards
(docs/design/EMT-v5_predbat_plan_design.md, 29 Dec 2026). For display alone: nothing here is stored, and nothing that
prices, settles or splits reads it.

Predbat publishes its plan as entities whose `results` attribute is {ISO time with offset: value}, on a 5-minute grid
from the plan's own time to a day or two ahead (read off a real one, 29 Dec 2026):
  * import and export are running totals in kWh since midnight that do not start again at the next;
  * the battery's charge is in kWh, `soc_max` its size;
  * a value the same as those either side is left out, so a level stretch has its two ends alone.

  * read(ha)           — each entity's attributes, as Home Assistant sent them last: as new as Predbat's own;
  * stamp(ha)          — changes when Predbat publishes, so an open page fetches the plan then;
  * plan(attrs, now, day0, day1) — those as [minutes since day0, value] points from now to the end of the day, or None.
"""
import asyncio
import logging
import time
from datetime import timedelta

from solar_forecast import _utc

logger = logging.getLogger(__name__)

ENTITIES = {"soc": "predbat.soc_kw_best", "imp": "predbat.best_import_energy", "exp": "predbat.best_export_energy",
            "load": "predbat.best_load_energy"}      # the house's, not drawn: whether the car is in it (car_plan)
STALE = timedelta(minutes=30)      # Predbat plans every 5: a plan older than this is from one that has stopped
_LOOK_S = 1800                     # how often to look for what is not there: it reads every state in HA
_AGAIN_S = 300                     # and where HA did not answer
_state = {"ha": None, "look": None, "plan": {}, "cars": {}, "held": {}, "said": False, "n": 0}
_lock = None


def _points(results) -> list:
    pts = {}
    for k, v in (results.items() if isinstance(results, dict) else ()):
        t = _utc(k)
        if t is not None and isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            pts[t] = float(v)
    return sorted(pts.items())


def _at(pts, t):
    """The value at `t`, straight between the points either side: a level stretch has its two ends alone."""
    for (a, x), (b, y) in zip(pts, pts[1:]):
        if a <= t <= b:
            return x + (y - x) * ((t - a) / (b - a))
    return None


def _day(pts, now, day0, day1) -> list:
    """From now to the day's end, or to the plan's where that is sooner, as [minute, value]."""
    if not pts or not pts[0][0] <= now < min(day1, pts[-1][0]):
        return []
    end = min(day1, pts[-1][0])
    out = [(now, _at(pts, now))] + [p for p in pts if now < p[0] < end] + [(end, _at(pts, end))]
    return [[round((t - day0).total_seconds() / 60.0, 2), round(v, 3)] for t, v in out]


def _in_out(pts):
    """The battery's charging and discharging as running totals, from its planned charge in kWh: the rises and the
    falls. A few per cent under what its power sensor will count, by the battery's losses."""
    up, down, ups, downs = 0.0, 0.0, [], []
    for i, (t, v) in enumerate(pts):
        d = v - pts[i - 1][1] if i else 0.0
        up, down = up + max(0.0, d), down + max(0.0, -d)
        ups.append((t, up))
        downs.append((t, down))
    return ups, downs


def _live(a, now) -> list:
    """An entity's points, [] where its plan is an old one."""
    pts = _points((a or {}).get("results"))
    if not pts or now - pts[0][0] > STALE:
        return []
    if pts[0][0] > now and pts[0][0] - now < timedelta(minutes=5):          # the clocks a little apart
        pts.insert(0, (now, pts[0][1]))
    return pts


def power(attrs: dict, now, car=None) -> dict:
    """{"imp", "exp"}: [start, average kW] a half-hour, as far as the plan runs, for the Agile cards; the first is what is
    left of the one under way, unless that is under 5 minutes. `car(a, b)`: kWh to put on the import between two times.
    Averages, as Predbat plans by the half-hour and rounds its totals: the 5-minute steps are mostly rounding."""
    out = {}
    for name in ("imp", "exp"):
        pts, t, out[name] = _live((attrs or {}).get(name), now), now, []
        if not pts or pts[0][0] > now:
            continue
        while True:
            end = t.replace(minute=t.minute // 30 * 30, second=0, microsecond=0) + timedelta(minutes=30)
            if end > pts[-1][0]:
                break
            if end - t >= timedelta(minutes=5):
                kwh = max(0.0, _at(pts, end) - _at(pts, t)) + (car(t, end) if car and name == "imp" else 0.0)
                out[name].append([t.isoformat(), round(kwh / ((end - t).total_seconds() / 3600.0), 2)])
            t = end
    return out if any(out.values()) else {}


def plan(attrs: dict, now, day0, day1):
    """{"soc": points in %, "imp", "exp", and the battery's "in", "out": points in kWh}, each [] where Predbat does not
    give it; None with nothing to draw. `now`, `day0` and `day1` naive UTC, the days' bounds the local day's."""
    out = {"in": [], "out": []}
    for name in ("soc", "imp", "exp"):
        a = (attrs or {}).get(name) or {}
        pts = _live(a, now)
        if not pts:
            out[name] = []
            continue
        if name == "soc":
            out["in"], out["out"] = (_day(x, now, day0, day1) for x in _in_out(pts))
            size = a.get("soc_max")
            if not isinstance(size, (int, float)) or size <= 0:
                out[name] = []
                continue
            pts = [(t, min(100.0, max(0.0, v / size * 100.0))) for t, v in pts]
        out[name] = _day(pts, now, day0, day1)
    return out if any(out.values()) else None


def _pushed(ha) -> dict:
    """What Home Assistant has sent of itself: every change of every entity comes to EMT as it is made."""
    got = {}
    for name, e in ENTITIES.items():
        a = ha.get_attributes(e)
        if isinstance((a or {}).get("results"), dict):
            got[name] = a
    return got


def stamp(ha) -> int:
    """A number that changes when Predbat publishes a plan, for the page to see at its next look at the live power."""
    if ha is None:
        return 0
    for name, a in _pushed(ha).items():
        if _state["held"].get(name) is not a:            # each change comes as a new object; held, so it is not reused
            _state["held"][name] = a
            _state["n"] += 1
    return _state["n"]


async def read(ha) -> dict:
    """{"plan": each entity's attributes, "cars": BottlecapDave's dispatching sensors' attributes}, on the engine's loop.
    Never raises. Home Assistant is asked only for what it has not sent yet: at most every _LOOK_S, as the answer is
    every state it has."""
    global _lock
    from car_plan import BCD_RE
    _lock = _lock or asyncio.Lock()
    async with _lock:
        if _state["ha"] is not ha:
            _state.update(ha=ha, look=None, plan={}, cars={}, held={}, said=False)
        plan = dict(_state["plan"], **_pushed(ha))
        due = _state["look"] is None or time.monotonic() >= _state["look"]
        if due and not (plan and _state["cars"]):
            wait = _LOOK_S
            try:
                states = await ha.get_all_states() or []
                if not states:
                    wait = _AGAIN_S
                by_id = {v: k for k, v in ENTITIES.items()}
                for s in states:
                    e, a = s.get("entity_id") or "", s.get("attributes") or {}
                    if e in by_id and a:
                        _state["plan"][by_id[e]] = a
                    elif BCD_RE.match(e):
                        _state["cars"][e] = a
            except Exception as e:
                wait = _AGAIN_S
                logger.debug("Predbat's plan: Home Assistant did not answer: %s", e or type(e).__name__)
            _state["look"] = time.monotonic() + wait
            plan = dict(_state["plan"], **_pushed(ha))
        if plan and not _state["said"]:
            _state["said"] = True
            logger.info("Predbat's plan found: shown on the Overview's Live Power and battery cards")
        return {"plan": plan, "cars": [ha.get_attributes(e) or a for e, a in _state["cars"].items()]}
