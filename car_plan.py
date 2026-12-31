"""
car_plan.py — the car's planned charging, for the Overview (docs/design/EMT-v5_predbat_plan_design.md §4, 29 Dec 2026).
For display alone, as predbat_plan.

The plan is Octopus's: EMT's own record of it (`_build_upcoming_dispatches`, asked for every 5 minutes), which says how
much each half-hour is to take. Where EMT has none — it is not connected to Octopus — BottlecapDave's Octopus Energy
integration's, from its dispatching sensor, which may say the times alone: then the charger's power for all of them.

A window is (start, end, kWh), the times naive UTC. Pure.
"""
import re
from datetime import datetime, timedelta

from predbat_plan import _at, _points
from solar_forecast import _utc

BCD_RE = re.compile(r"^binary_sensor\.octopus_energy_.+_intelligent_dispatching$")
SEEN = 0.8        # Predbat has the car where its plan takes this much of the car's energy in the car's windows


def from_sessions(sessions) -> list:
    """EMT's own: each session's half-hours, the first and last cut to the times Octopus gave."""
    out = []
    for s in sessions or []:
        a, b = (datetime.fromisoformat(s[k]) for k in ("exact_start", "exact_end"))
        for f in s.get("fill") or []:
            t = datetime.fromisoformat(f["slot"])
            lo, hi = max(t, a), min(t + timedelta(minutes=30), b)
            if hi <= lo:
                lo, hi = t, t + timedelta(minutes=30)
            out.append((lo, hi, float(f["kwh"])))
    return sorted(out)


def from_bottlecapdave(sensors) -> list:
    """From the dispatching sensors' attributes, one sensor a car."""
    out = []
    for a in sensors or []:
        power = a.get("charge_point_power_in_kw")
        for d in a.get("planned_dispatches") or []:
            t0, t1 = _utc((d or {}).get("start")), _utc((d or {}).get("end"))
            if t0 is None or t1 is None or t1 <= t0:
                continue
            kwh = d.get("charge_in_kwh")
            if not isinstance(kwh, (int, float)) or not kwh:
                if not isinstance(power, (int, float)):
                    continue
                kwh = power * (t1 - t0).total_seconds() / 3600.0
            out.append((t0, t1, abs(float(kwh))))          # Octopus writes a charge as negative
    return sorted(out)


def _done(windows, t) -> float:
    return sum(k * min(1.0, max(0.0, (t - a) / (b - a))) for a, b, k in windows)


def between(windows, a, b) -> float:
    """kWh planned from `a` to `b`."""
    return _done(windows, b) - _done(windows, a)


def points(windows, now, day0, day1) -> list:
    """What is still to come today as a running total, [minutes since day0, kWh] from now to the day's end: level where
    nothing more is planned today, as when the charge is after midnight (29 Dec 2026, the user)."""
    ts = sorted({now, day1} | {t for a, b, _ in windows for t in (a, b) if now < t < day1})
    return [[round((t - day0).total_seconds() / 60.0, 2), round(_done(windows, t) - _done(windows, now), 3)] for t in ts]


def predbat_has_it(attrs, windows, now) -> bool:
    """Whether Predbat's plan already holds the car: its house load, or its import less what the battery takes, rises by
    the car's energy over the car's windows. Predbat may not know of the car, or have been told to leave it out."""
    s = {k: _points(((attrs or {}).get(k) or {}).get("results")) for k in ("imp", "load", "soc")}

    def rise(k, a, b):
        x, y = _at(s[k], a), _at(s[k], b)
        return None if x is None or y is None else y - x
    car = imp = load = 0.0
    for a, b, k in windows:
        a, whole = max(a, now), b - a
        if a >= b or rise("imp", a, b) is None:
            continue
        car += k * ((b - a) / whole)
        imp += rise("imp", a, b) - max(0.0, rise("soc", a, b) or 0.0)
        load += rise("load", a, b) or 0.0
    return car > 0 and max(imp, load) >= SEEN * car


def added(imp, car) -> list:
    """The planned import with the car's on top; both [minute, kWh] from now."""
    if not imp or not car:
        return imp
    def at(pts, m):
        return next((x + (y - x) * (m - a) / ((b - a) or 1) for (a, x), (b, y) in zip(pts, pts[1:]) if a <= m <= b),
                    pts[-1][1] if m > pts[-1][0] else pts[0][1])
    end = imp[-1][0]
    ms = sorted({p[0] for p in imp} | {p[0] for p in car if p[0] < end})
    return [[m, round(at(imp, m) + at(car, m), 3)] for m in ms]
