"""
solar_forecast.py — the panels' forecast from Home Assistant (docs/design/EMT-v5_solar_yield_design.md §6, 28 Dec
2026). For display alone: nothing here is stored but the choice of forecast, and nothing that prices, settles or
splits reads it.

  * read(ha)             — every forecast found, as sources (below): those the Energy dashboard has (HA's own
                           `energy/solar_forecast`, the same for every integration), and Solcast's sensors where it
                           is not on the dashboard. Kept for _KEEP_S, so open pages do not each ask;
  * chosen(srcs, picked) — the sources to add up. Automatic (`picked` None): the dashboard's, of one integration —
                           several entries of one are its roof faces, but two integrations are two opinions of the
                           same roof, and adding them would double it. Else exactly the ones ticked ([]: none);
  * half_hours(wh)       — HA's {period start: Wh} as {naive-UTC half-hour: kWh};
  * summary(hh, ...)     — what is still to come today, and tomorrow.

A source: {key, name, domain, dashboard, hh}; `hh` None for an integration installed but not on the dashboard, which
HA gives no forecast for until it is chosen there.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

HH = timedelta(minutes=30)
META_KEY = "solar_forecast_sources"        # store_meta: the keys ticked; None or absent: automatic
_KEEP_S = 300                              # an answer serves every page this long; a failure is retried after it
_ASK_S = 15.0
_state = {"at": None, "sources": [], "error": None, "ha": None}
_lock = None


def _utc(s):
    """An ISO time with its offset as naive UTC; None without an offset (an hour out would be worse than a gap)."""
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo is not None else None


def _floor(t):
    return t.replace(minute=t.minute - t.minute % 30, second=0, microsecond=0)


def half_hours(wh: dict) -> dict:
    """{period start: Wh} -> {naive-UTC half-hour start: kWh}. A period runs to the next one, and no longer than the
    usual step between them (30 minutes for Solcast, an hour or 15 minutes for others; never over an hour), so a
    night left out is not filled; one longer than a half-hour is shared evenly over the time it covers."""
    pts = sorted((t, float(v)) for t, v in ((_utc(k), v) for k, v in (wh or {}).items())
                 if t is not None and isinstance(v, (int, float)))
    gaps = [(b[0] - a[0]) for a, b in zip(pts, pts[1:]) if b[0] > a[0]]
    step = min(max(set(gaps), key=lambda g: (gaps.count(g), -g)), timedelta(hours=1)) if gaps else timedelta(hours=1)
    out = {}
    for i, (t, v) in enumerate(pts):
        end = min(t + step, pts[i + 1][0]) if i + 1 < len(pts) else t + step
        span = (end - t).total_seconds()
        if span <= 0:
            continue
        at = _floor(t)
        while at < end:
            part = (min(end, at + HH) - max(t, at)).total_seconds()
            key = at.isoformat()
            out[key] = out.get(key, 0.0) + v / 1000.0 * part / span
            at += HH
    return out


def solcast_half_hours(states: list) -> dict:
    """Solcast's half-hours from its sensors' `detailedForecast` (a sensor a day: `period_start`, `pv_estimate` in
    kW). {} where no sensor has it."""
    out = {}
    for s in states or []:
        if "solcast" not in (s.get("entity_id") or ""):
            continue
        for x in (s.get("attributes") or {}).get("detailedForecast") or []:
            t = _utc((x or {}).get("period_start"))
            kw = (x or {}).get("pv_estimate")
            if t is not None and isinstance(kw, (int, float)):
                out[_floor(t).isoformat()] = kw * 0.5
    return out


def build_sources(answer: dict, entries: list, solcast: dict) -> list:
    """Every forecast found. `answer`: energy/solar_forecast's {entry id: {wh_hours}}; `entries`: the config entries
    of the integrations that can forecast; `solcast`: solcast_half_hours."""
    by_id = {e.get("entry_id"): e for e in entries or []}
    out = []
    for eid, f in (answer or {}).items():
        e = by_id.get(eid) or {}
        out.append({"key": eid, "name": e.get("title") or e.get("domain") or "Solar forecast",
                    "domain": e.get("domain") or eid, "dashboard": True, "hh": half_hours((f or {}).get("wh_hours"))})
    for e in entries or []:
        if e.get("entry_id") in (answer or {}) or e.get("disabled_by"):
            continue
        # Solcast is set up once at most, so its sensors are this entry's: the same key as on the dashboard, and a
        # choice made before it was put there still holds
        own = dict(solcast) if solcast and "solcast" in (e.get("domain") or "") else None
        out.append({"key": e["entry_id"], "name": e.get("title") or e.get("domain"), "domain": e.get("domain"),
                    "dashboard": False, "hh": own})
    return out


def chosen(sources: list, picked=None) -> list:
    """The sources to add up: the ticked ones, or, never chosen, one integration's (the module's own note)."""
    have = [s for s in sources or [] if s["hh"]]
    if picked is not None:
        return [s for s in have if s["key"] in picked]
    first = next((s for s in have if s["dashboard"]), have[0] if have else None)
    return [s for s in have if first and s["domain"] == first["domain"]]


def combine(sources: list) -> dict:
    out = {}
    for s in sources:
        for k, v in s["hh"].items():
            out[k] = out.get(k, 0.0) + v
    return out


def between(hh: dict, utc_start: str, utc_end: str) -> dict:
    return {k: round(v, 4) for k, v in sorted(hh.items()) if utc_start <= k < utc_end}


def summary(hh: dict, now: datetime, today: tuple, tomorrow: tuple) -> dict:
    """{left_kwh, tomorrow_kwh}, each None where the forecast does not reach that day. `now` naive UTC, `today` and
    `tomorrow` the local days' UTC bounds. The half-hour now falls in counts for what is left of it."""
    def day(b):
        return {k: v for k, v in hh.items() if b[0] <= k < b[1]}
    t, m = day(today), day(tomorrow)
    left = 0.0
    for k, v in t.items():
        a = datetime.fromisoformat(k)
        left += v * max(0.0, min(1.0, (a + HH - now) / HH))
    return {"left_kwh": round(left, 3) if t else None, "tomorrow_kwh": round(sum(m.values()), 3) if m else None}


def day_slots(made: dict, hh: dict, utc_start: str, utc_end: str, tz: str) -> list:
    """A local day's half-hours for the Overview's small chart: `[minutes since its start, its local HH:MM, made kWh
    or None, forecast kWh or None]`, every one of them (46 or 50 on a day the clocks change). `made`:
    solar_yield.resolve's `site`."""
    from zoneinfo import ZoneInfo
    zone, t, end, out = ZoneInfo(tz), datetime.fromisoformat(utc_start), datetime.fromisoformat(utc_end), []
    start = t
    while t < end:
        k = t.isoformat()
        out.append([int((t - start).total_seconds() // 60),
                    t.replace(tzinfo=timezone.utc).astimezone(zone).strftime("%H:%M"),
                    round(made[k][0], 4) if k in made else None, round(hh[k], 4) if k in hh else None])
        t += HH
    return out


async def _ask(ha) -> list:
    info = await ha.ws_command("energy/info", timeout=_ASK_S) or {}
    domains = info.get("solar_forecast_domains") or []
    if not domains:
        return []
    entries = []
    for d in domains:
        entries += await ha.ws_command("config_entries/get", timeout=_ASK_S, domain=d) or []
    if not entries:
        return []
    answer = await ha.ws_command("energy/solar_forecast", timeout=_ASK_S) or {}
    solcast = {}
    ids = {e.get("entry_id") for e in entries if "solcast" in (e.get("domain") or "")}
    if ids and not ids & set(answer):
        solcast = solcast_half_hours(await ha.get_all_states())
    return build_sources(answer, entries, solcast)


async def read(ha, force: bool = False) -> dict:
    """{sources, error}, on the engine's loop. A failure keeps the last answer, says why once until it answers
    again, and is not asked again for _KEEP_S. Never raises."""
    global _lock
    _lock = _lock or asyncio.Lock()
    async with _lock:
        if _state["ha"] is not ha:
            _state.update(at=None, sources=[], error=None, ha=ha)
        if not force and _state["at"] is not None and time.monotonic() - _state["at"] < _KEEP_S:
            return {"sources": _state["sources"], "error": _state["error"]}
        try:
            got = await _ask(ha)
            if _state["at"] is None or _state["error"] or {s["key"] for s in got} != {s["key"] for s in _state["sources"]}:
                logger.info("solar forecast: %s", ", ".join(
                    "%s (%s)" % (s["domain"], "Energy dashboard" if s["dashboard"] else "its sensors" if s["hh"]
                                 else "not on the Energy dashboard") for s in got) or "none in Home Assistant")
            _state.update(sources=got, error=None)
        except Exception as e:
            if not _state["error"]:
                logger.warning("solar forecast: Home Assistant did not answer: %s", e or type(e).__name__)
            _state["error"] = str(e) or type(e).__name__
        _state["at"] = time.monotonic()
        return {"sources": _state["sources"], "error": _state["error"]}
