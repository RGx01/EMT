"""
plan_hh.py — what is planned for a day's half-hours, by category and at the tariff's prices, for Usage Stats' HH view
(docs/design/EMT-v5_predbat_plan_design.md §3, 29 Dec 2026). For display alone, as predbat_plan and car_plan. Pure.

  * half_hours(...) — kWh: what Octopus or EDF has planned for the car, what the battery takes from the grid on Predbat's
                      plan, the rest of the import (Direct import), and the export;
  * priced(...)     — £ on each, at the rates the caller gives.
"""
from datetime import timedelta

import iog_cap
from car_plan import between
from predbat_plan import _at, _live

_STEP = timedelta(minutes=5)          # Predbat's own grid
_HALF = timedelta(minutes=30)
_NIL = 0.0005                         # kWh shown as 0.000
DRAW_KWH = 0.1                        # a planned charge below it moves no rate, as engine._DISPATCH_OVERLAY_MIN_KWH


def _flows(pts, windows, alone, a, b):
    """kWh from `a` to `b`: {"car", "bat", "house", "exp"}. The battery's share is taken a step at a time, where its
    planned charge rises while the home imports: charging from the panels, with nothing imported, is not the grid's."""
    car, imp, bat = between(windows, a, b), 0.0, 0.0
    t = a
    while t < b:
        u = min(b, t + _STEP)
        d = max(0.0, _at(pts["imp"], u) - _at(pts["imp"], t))
        rest = d if alone else max(0.0, d - between(windows, t, u))
        rise = [_at(pts["soc"], x) for x in (t, u)] if pts["soc"] else [None]
        if None not in rise:
            bat += min(rest, max(0.0, rise[1] - rise[0]))
        imp += d
        t = u
    if alone:
        imp += car
    car = min(car, imp)
    bat = min(bat, imp - car)
    ex = [_at(pts["exp"], x) for x in (a, b)] if pts["exp"] else [None]
    return {"car": car, "bat": bat, "house": imp - car - bat, "exp": max(0.0, ex[1] - ex[0]) if None not in ex else 0.0}


def half_hours(attrs, windows, alone, now, end):
    """{"whole", "slots": {UTC start: kWh}, "rest": kWh or None}: the half-hours from the next one to `end`, and what is
    left of the one under way. `whole` False without Predbat's import: the car's planned charge is then all there is, not
    the home's. `alone`: the car is not in Predbat's plan. Naive UTC."""
    first = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0) + _HALF
    pts = {k: _live((attrs or {}).get(k), now) for k in ("imp", "exp", "soc")}
    whole = bool(pts["imp"]) and pts["imp"][0][0] <= now
    out = {"whole": whole, "slots": {}, "rest": None}
    if whole:
        out["rest"] = _flows(pts, windows, alone, now, first) if first <= pts["imp"][-1][0] else None
    elif between(windows, now, first) > 0.001:
        out["rest"] = {"car": between(windows, now, first), "bat": 0.0, "house": 0.0, "exp": 0.0}
    t = first
    while t < end:
        u = t + _HALF
        if whole:
            if u > pts["imp"][-1][0]:
                break
            r = _flows(pts, windows, alone, t, u)
        else:
            r = {"car": between(windows, t, u), "bat": 0.0, "house": 0.0, "exp": 0.0}
        if whole or r["car"] > 0.001:
            out["slots"][t.isoformat()] = r
        t = u
    return out


def boundary(completed, windows, tz_name):
    """{cap-day: where the 6 hours run out}, the planned charges counted after the ones made (`iog_cap.cap_usage` rows)."""
    return iog_cap.cap_day_boundaries(
        list(completed) + [(a.isoformat(), b.isoformat(), k) for a, b, k in windows], tz_name, None)


def priced(start, r, rates, bounds=None, tz_name=None):
    """£ for each of the half-hour's kWh, or None on a side with no rate yet and something planned: none is £0 at any
    price, and Agile's prices stop at 23:00 in winter, an hour short of the day. `rates`: "imp" and "exp", the clock's own;
    on Intelligent "lo" and "hi", its two, and on the 6-hour cap "ev_lo" and "ev_hi". A planned charge puts its whole
    half-hour off-peak, as EMT prices one under way; past the cap it does not."""
    base, ex = rates.get("imp"), rates.get("exp")
    out = dict.fromkeys(("car", "bat", "house"), None if r["car"] + r["bat"] + r["house"] >= _NIL else 0.0)
    out["exp"] = r["exp"] * ex if ex is not None else None if r["exp"] >= _NIL else 0.0
    if base is None:
        return out
    lo, car_rate, rest_rate = rates.get("lo"), base, base
    if lo is not None and r["car"] >= DRAW_KWH:
        if rates.get("ev_lo") is None:
            car_rate = rest_rate = min(base, lo)
        else:
            c = iog_cap.classify_slot(start, start, in_off_peak_window=base <= lo + 1e-9, is_dispatch=True,
                                      boundary=(bounds or {}).get(iog_cap.cap_day_key(start, tz_name)))
            e, h = c["ev_offpeak_frac"], c["house_offpeak_frac"]
            car_rate = e * rates["ev_lo"] + (1 - e) * rates["ev_hi"]
            rest_rate = h * lo + (1 - h) * rates["hi"]
    out.update(car=r["car"] * car_rate, bat=r["bat"] * rest_rate, house=r["house"] * rest_rate)
    return out
