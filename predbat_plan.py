"""
predbat_plan.py — Predbat's plan from Home Assistant, for the Overview's Live Power and battery cards
(docs/design/EMT-v5_predbat_plan_design.md, 29 Dec 2026). For display alone: nothing here is stored, and nothing that
prices, settles or splits reads it.

Predbat publishes its plan as entities whose `results` attribute is {ISO time with offset: value}, on a 5-minute grid
from the plan's own time to a day or two ahead (read off a real one, 29 Dec 2026):
  * import and export are running totals in kWh since midnight that do not start again at the next;
  * the battery's charge is in kWh, `soc_max` its size;
  * a value the same as those either side is left out, so a level stretch has its two ends alone.

  * read(ha)           — {"soc", "imp", "exp"}: each entity's attributes, or {} with no Predbat. Kept for _KEEP_S, so
                         open pages do not each ask;
  * plan(attrs, now, day0, day1) — those as [minutes since day0, value] points from now to the end of the day, or None.
"""
import asyncio
import logging
import time
from datetime import timedelta

from solar_forecast import _utc

logger = logging.getLogger(__name__)

ENTITIES = {"soc": "predbat.soc_kw_best", "imp": "predbat.best_import_energy", "exp": "predbat.best_export_energy"}
STALE = timedelta(minutes=30)      # Predbat plans every 5: a plan older than this is from one that has stopped
_KEEP_S = 60
_LOOK_S = 1800                     # with no Predbat, how often to look for one: it reads every state in HA
_AGAIN_S = 300                     # and where there was one, or HA did not answer
_state = {"at": None, "attrs": {}, "ha": None, "again": False}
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


def plan(attrs: dict, now, day0, day1):
    """{"soc": points in %, "imp", "exp", and the battery's "in", "out": points in kWh}, each [] where Predbat does not
    give it; None with nothing to draw. `now`, `day0` and `day1` naive UTC, the days' bounds the local day's."""
    out = {"in": [], "out": []}
    for name in ENTITIES:
        a = (attrs or {}).get(name) or {}
        pts = _points(a.get("results"))
        if not pts or now - pts[0][0] > STALE:
            out[name] = []
            continue
        if pts[0][0] > now and pts[0][0] - now < timedelta(minutes=5):      # the clocks a little apart
            pts.insert(0, (now, pts[0][1]))
        if name == "soc":
            out["in"], out["out"] = (_day(x, now, day0, day1) for x in _in_out(pts))
            size = a.get("soc_max")
            if not isinstance(size, (int, float)) or size <= 0:
                out[name] = []
                continue
            pts = [(t, min(100.0, max(0.0, v / size * 100.0))) for t, v in pts]
        out[name] = _day(pts, now, day0, day1)
    return out if any(out.values()) else None


async def read(ha) -> dict:
    """On the engine's loop. Never raises."""
    global _lock
    _lock = _lock or asyncio.Lock()
    async with _lock:
        if _state["ha"] is not ha:
            _state.update(at=None, attrs={}, ha=ha, again=False)
        keep = _KEEP_S if _state["attrs"] else _AGAIN_S if _state["again"] else _LOOK_S
        if _state["at"] is not None and time.monotonic() - _state["at"] < keep:
            return _state["attrs"]
        got, again = {}, _state["again"] or bool(_state["attrs"])
        try:
            if _state["attrs"]:
                for name in _state["attrs"]:
                    a = await ha.get_entity_attributes(ENTITIES[name])
                    if a:
                        got[name] = a
            else:                                # asked for by name, an entity that is not there is a warning in the log
                by_id = {v: k for k, v in ENTITIES.items()}
                states = await ha.get_all_states() or []
                again = again or not states
                for s in states:
                    name = by_id.get(s.get("entity_id"))
                    if name and s.get("attributes"):
                        got[name] = s["attributes"]
                if got:
                    logger.info("Predbat's plan found: shown on the Overview's Live Power and battery cards")
        except Exception as e:
            again = True
            logger.debug("Predbat's plan: Home Assistant did not answer: %s", e or type(e).__name__)
        _state.update(attrs=got, at=time.monotonic(), again=again)
        return got
