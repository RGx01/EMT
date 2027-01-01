"""The same days of two calendar periods (1 Jan 2027, the user): Insights' Usage tab sets a month or a year against an
earlier one, and did so whole: a year one day old was read against twelve months. `matched` cuts both to the days both
have: the later to where the data ends, to the half-hour, and the earlier to the same time of the same day; and where
the history starts inside the earlier one, both from the day after. Local dates throughout; nothing here reads the
store."""
import calendar
from datetime import date, datetime, time, timedelta


def _put(d: date, to: date, yearly: bool) -> date:
    """`d`'s day in the period starting at `to`: the same month and day of a year, the same day of a month; the
    month's last where it has no such day."""
    y, m = (to.year, d.month) if yearly else (to.year, to.month)
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def matched(now: tuple, then: tuple, first: datetime, last: datetime, yearly: bool):
    """`now`, `then`: each period's first day and the day after its last. `first`, `last`: where the data starts and
    ends (the end of its last half-hour), local. {now: {start, end, until}, then: the same, cut, whole} or None where
    they share no day: days inclusive, `until` HH:MM where the last day is not a whole one; `cut`, the later does not
    start at its own start, so its own figures are not the ones to compare; `whole`, neither is cut at all. Pure."""
    (n0, n1), (t0, t1) = now, then
    start_n, start_t = n0, t0
    if first > datetime.combine(t0, time()):
        start_t = first.date() + timedelta(days=0 if first.time() == time() else 1)
        start_n = _put(start_t, n0, yearly)
    end_n, end_t, until = n1 - timedelta(days=1), t1 - timedelta(days=1), None
    if last < datetime.combine(n1, time()):
        if last.time() == time():
            end_n = last.date() - timedelta(days=1)
        else:
            end_n, until = last.date(), last.strftime("%H:%M")
        end_t = _put(end_n, t0, yearly)
    if start_n > end_n or start_t > end_t or not t0 <= start_t < t1:
        return None
    short = until if end_t.day == end_n.day else None       # the earlier month ended before that day: all of its last
    return {"now": {"start": start_n.isoformat(), "end": end_n.isoformat(), "until": until},
            "then": {"start": start_t.isoformat(), "end": end_t.isoformat(), "until": short},
            "cut": start_n != n0,
            "whole": start_n == n0 and start_t == t0 and end_n == n1 - timedelta(days=1) and until is None}
