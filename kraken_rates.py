"""
kraken_rates.py — historical rate schedule for DCC reconcile-time repair.

Chunk 5. When the DCC re-run processes a settled block whose stored rate is
zero/missing (the gap-fill hole, or a cold-start), it needs the *actual*
tariff rate that applied at that block's timestamp. This module fetches a
tariff's rate history from the Kraken REST API ONCE per drain cycle and builds
an in-memory RateSchedule that resolves a rate for any naive-UTC timestamp via
a range search — so the synchronous re-run never makes a network call per block.

Design notes
------------
- Fixed tariffs (e.g. INTELLI-FIX) return ~1 record spanning the term, so the
  schedule is tiny and one fetch covers the whole backfill cheaply.
- Variable tariffs (e.g. OUTGOING-VAR) return sparse change-point records, not
  one per half-hour, so still cheap.
- Rate record valid_from/valid_to are offset-aware (the API publishes in CET /
  with offsets); we normalise to naive UTC with the SAME helper the ingester
  uses, so rate periods align with block_start strings.
- payment_method: the endpoint can return both Direct-Debit and non-DD variants
  for the same period. We prefer DIRECT_DEBIT (the common case) but fall back to
  whatever is present, and never mix — picking one method consistently.
- This module only READS rates. It never writes; the re-run applies them.
"""

from __future__ import annotations

import logging
import asyncio
import bisect
import functools
from typing import Optional

from kraken_ingester import normalise_to_naive_utc
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover - zoneinfo is stdlib on 3.9+
    ZoneInfo = None

logger = logging.getLogger("kraken_rates")

_PREFERRED_PAYMENT = "DIRECT_DEBIT"


# A builder's VAT context (C rule 2: required, no default). Pass the store's learned
# VAT calendar (a list, possibly empty — the statutory seed always applies) for an
# import tariff or standing charge, or NO_VAT for export: domestic export carries no
# VAT, so its inc == exc is the truth and must never be grossed up.
NO_VAT = "no-vat"


class RateFetchError(Exception):
    """A rate fetch FAILED (transport error, HTTP 4xx/5xx, edge 403) — as opposed
    to succeeding and returning no records. The two must not be conflated: a
    failed fetch is transient and must NOT be reported as an unsupported tariff.
    Only raised when `build_rate_schedule(..., raise_on_error=True)`.
    """


@functools.lru_cache(maxsize=8192)
def _local_day_bounds(ts_hour: str):
    """[start, end) of the UK-local day containing the naive-UTC `ts_hour`
    (YYYY-MM-DDTHH, or a bare date taken as local), as naive-UTC ISO strings. Tariff
    days and VAT boundaries are UK-local; the schedule is naive UTC. Cached by hour."""
    import vat_calendar as _vc
    day = _vc.local_day(ts_hour + ":00:00" if len(ts_hour) == 13 else ts_hour)
    tz = ZoneInfo(_vc.TZ_NAME)
    d0 = datetime.fromisoformat(day).replace(tzinfo=tz)
    d1 = (d0 + timedelta(days=1)).replace(tzinfo=tz)
    def _u(d):
        return d.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    return _u(d0), _u(d1)


class RateSchedule:
    """An ordered set of (valid_from, valid_to, value) periods in naive-UTC.

    Holds either unit rates OR standing charges — both are "a value (in the
    API's native pence units) that applies over a time period", so one class
    serves both. resolve(ts) returns the value active at naive-UTC ts, or None.
    valid_to is exclusive; an open-ended final period (valid_to None) covers
    everything from its valid_from onward.
    """

    def __init__(self, periods: list[tuple[str, Optional[str], float]],
                 exc_periods: Optional[list[tuple[str, Optional[str], float]]] = None):
        # Sorted by valid_from ascending; each entry (from, to|None, rate).
        self._periods = sorted(periods, key=lambda p: p[0])
        # BL-56: bisect index + a "safe to bisect" flag. Resolution is O(log n)
        # for a non-overlapping/contiguous schedule (every real schedule — Agile,
        # standard-unit-rates, the BL-52 reconstruction, the BL-54 stitch), which
        # matters now the stitch can reach 100k+ periods. An OVERLAPPING schedule
        # (a period's vto extends past the next period's vfrom, or an open-ended
        # period that isn't last) keeps the exact linear "last-overlap-wins" scan.
        self._vfroms = [p[0] for p in self._periods]
        _mono = True
        for _i in range(len(self._periods) - 1):
            _vt = self._periods[_i][1]
            if _vt is None or _vt > self._periods[_i + 1][0]:
                _mono = False
                break
        self._monotonic = _mono
        # BL-23 (4.2): optional parallel EX-VAT schedule, exposed as `.exc`. It's a
        # sibling RateSchedule, so every resolver (resolve / day_rate_bounds /
        # off_peak_rate_near / flat_rate) works on exc for free — no duplicated logic
        # and the inc path is untouched. None when exc rates weren't supplied (standing
        # charges, older callers). The sibling is built with exc_periods=None, so its
        # own `.exc` is None — no recursion.
        self.exc = RateSchedule(exc_periods) if exc_periods else None
        # The schedule as Octopus published it, when with_vat() restated this one —
        # the learner reads the published VAT ratios from it (vat_periods).
        self.raw = None

    def __len__(self) -> int:
        return len(self._periods)

    def is_empty(self) -> bool:
        return not self._periods

    def end(self) -> Optional[str]:
        """Where the schedule's cover ends, naive UTC: the latest period's valid_to, or None if one is
        open-ended (or the schedule is empty)."""
        if not self._periods or any(p[1] is None for p in self._periods):
            return None
        return max(p[1] for p in self._periods)

    def resolve(self, ts: str) -> Optional[float]:
        """Return the rate active at naive-UTC ts, or None if uncovered."""
        p = self._periods
        if not p:
            return None
        if self._monotonic:
            # rightmost period with vfrom <= ts; it covers ts unless ts is in a gap
            k = bisect.bisect_right(self._vfroms, ts) - 1
            if k < 0:
                return None
            vfrom, vto, rate = p[k]
            return rate if (vto is None or ts < vto) else None
        # overlapping/degenerate schedule — exact last-overlap-wins linear scan
        match: Optional[float] = None
        for vfrom, vto, rate in p:
            if ts < vfrom:
                break
            if vto is None or ts < vto:
                match = rate
        return match

    def resolve_or_carry(self, ts: str) -> Optional[float]:
        """Like resolve(), but if `ts` falls in a GAP (no period's [vfrom,vto)
        covers it) the nearest period AT OR BEFORE ts carries forward (earliest
        period if ts precedes them all). A TOU band rate is stable until a new
        agreement, so a trailing/interior gap in one band's feed should extend
        that band's own rate — NEVER borrow the other band's. Returns None only
        for a genuinely empty schedule."""
        p = self._periods
        if not p:
            return None
        r = self.resolve(ts)
        if r is not None:
            return r
        k = bisect.bisect_right(self._vfroms, ts) - 1
        if k < 0:
            k = 0
        return p[k][2]

    def _day_rates(self, ts: str) -> list:
        """Rates of every period overlapping ts's UK-LOCAL day (local midnight to
        local midnight, in naive UTC — _local_day_bounds). Bisects to the day for a
        monotonic schedule (O(log n + periods-in-day)); exact linear scan otherwise.
        Shared by off_peak_rate_near / day_rate_bounds.

        It was the UTC date (ts[:10]), whose day also takes in the first local hour
        of the NEXT day in BST. Harmless while every day carried the same prices —
        until 1 Oct 2026's 0% VAT began at local midnight: 30 Sep's "day" then held
        1 Oct's 0% figures, its off-peak read 5.2314 instead of 5.493, and the
        dispatch reconcile priced 30 Sep's EV slots without VAT."""
        p = self._periods
        if not p:
            return []
        day_start, day_end = _local_day_bounds(str(ts)[:13])
        rates = []
        if self._monotonic:
            i = bisect.bisect_right(self._vfroms, day_start) - 1
            if i < 0:
                i = 0
            n = len(p)
            while i < n:
                vfrom, vto, rate = p[i]
                if vfrom >= day_end:
                    break
                if vto is None or vto > day_start:
                    rates.append(rate)
                i += 1
            return rates
        for vfrom, vto, rate in p:
            if vfrom >= day_end:
                break
            if vto is None or vto > day_start:
                rates.append(rate)
        return rates

    def off_peak_rate_near(self, ts: str) -> Optional[float]:
        """The minimum rate among periods active on the same calendar day as ts.

        For a time-of-use tariff (e.g. IOG: 5.493 off-peak / 32.3092 peak) this is
        the off-peak rate — the dispatch overlay uses it to know what rate to
        override an out-of-window dispatched slot to. Tariff-agnostic: off-peak is
        always the cheaper rate. Returns None if the day isn't covered.

        We scan periods overlapping [day_start, day_end) rather than a single
        instant, so we capture both the peak and off-peak rates of that day and
        pick the minimum. Agile (which can go negative) would return its lowest
        rate of the day, which is acceptable — the overlay only applies to
        genuine dispatch slots, and a dispatched Agile slot getting the day's
        cheapest rate is defensible.
        """
        rates = self._day_rates(ts)
        return min(rates) if rates else None

    def day_rate_bounds(self, ts: str):
        """(min_rate, max_rate) over the calendar day of ts — i.e. (off-peak,
        peak) for a banded tariff, or (r, r) for a flat one. (None, None) if the
        day isn't covered. Used to give imported blocks a CLEAN tariff rate keyed
        by their OFF_PEAK/STANDARD label instead of a jittery cost÷kWh."""
        rates = self._day_rates(ts)
        return (min(rates), max(rates)) if rates else (None, None)

    def is_off_peak(self, ts: str, tol: float = 1e-9) -> Optional[bool]:
        """Whether naive-UTC ts falls in the tariff's OFF-PEAK band — the rate
        active at ts equals the day's minimum (off-peak) rate.

        This is what makes the guaranteed home off-peak window (IOG's 23:30–05:30)
        AGREEMENT-DRIVEN for the 6-hour-cap classifier: read from the published
        schedule, never hard-coded. True in the off-peak band, False in a higher
        (peak/day) band, None if the day/ts isn't covered. On a FLAT tariff every
        covered ts reads True (min == max) — a caller that only means banded IOG
        should gate with `day_rate_bounds` (min < max) first. Uses the same
        day-scan as off_peak_rate_near, so a dispatch overlay applied on TOP of the
        base schedule doesn't affect it — this reflects the base tariff window."""
        now = self.resolve(ts)
        op = self.off_peak_rate_near(ts)
        if now is None or op is None:
            return None
        return now <= op + tol

    def flat_rate(self, tol: float = 1e-6):
        """The single rate if this schedule is FLAT — every period carries the
        same value (a fixed-price tariff, e.g. a flat OUTGOING export). None if
        the schedule is empty OR carries more than one distinct rate (a banded
        tariff like IOG, or a rate that changed mid-agreement).

        Used to keep a flat tariff's schedule authoritative even at a tariff-
        TRANSITION seam: a new agreement's published unit rates can begin AFTER
        its valid_from, leaving the early days uncovered, so resolve() /
        day_rate_bounds() read None for them and pricing would drop to a jittery
        cost÷kWh that fragments the one flat rate. A flat schedule has the same
        rate everywhere, so those uncovered days take it too. Returning None for
        any non-flat schedule keeps banded (IOG) pricing on its exact per-slot
        path — this can never stamp a wrong band."""
        if not self._periods:
            return None
        rates = [r for (_vf, _vt, r) in self._periods]
        lo, hi = min(rates), max(rates)
        return lo if (hi - lo) <= tol else None

    def vat_periods(self):
        """[(valid_from, valid_to, vat)] as PUBLISHED — vat = inc/exc − 1 from the
        schedule Octopus returned (`.raw` when this one was restated) against its
        `.exc` sibling. vat_calendar.learn_from_records dates them. Empty when no exc
        sibling."""
        src = self.raw if self.raw is not None else self
        if src.exc is None:
            return []
        out = []
        for vfrom, vto, inc in src._periods:
            exc = src.exc.resolve(vfrom)
            if exc is not None and abs(exc) > 1e-9 and inc is not None:
                out.append((vfrom, vto, float(inc) / float(exc) - 1.0))
        return out

    def with_vat(self, vat):
        """This schedule with every inc-VAT figure TRUE AT ITS OWN DATE: ex-VAT x
        (1 + the VAT calendar's rate there). `vat` is the learned calendar (seed
        always applies), or NO_VAT to leave the schedule as published (export).

        Octopus's inc figure is only right for the VAT in force when it was last
        written: on 1 Oct 2026 it edited its open records in place, so a record from
        5 Jul reads inc == exc and, used as published, prices July-September with no
        VAT. A period is split at each calendar boundary inside it (local midnight,
        in naive UTC); a piece whose published VAT agrees with the calendar keeps
        Octopus's figure, and one that disagrees is rebuilt from ex-VAT, rounded to
        the 4 dp Octopus publishes (30.7707 x 1.05 -> 32.3092). Idempotent: it
        always restates from the published schedule."""
        base = self.raw if self.raw is not None else self
        if vat is NO_VAT or base.exc is None or not base._periods:
            return base
        import vat_calendar as _vc
        merged = _vc._merged(vat)
        cps = _vc.change_points_utc(vat)
        rates = [r for _d, r in merged]

        def _rate_at(ts):
            k = bisect.bisect_right(cps, ts)
            return rates[k - 1] if k > 0 else _vc.DEFAULT_RATE

        inc = []
        for vf, vt, val in base._periods:
            exc = base.exc.resolve(vf)
            if exc is None or abs(exc) <= 1e-9 or val is None:
                inc.append((vf, vt, val))
                continue
            published = _vc.snap_vat(float(val) / float(exc) - 1.0)
            lo = bisect.bisect_right(cps, vf)
            hi = len(cps) if vt is None else bisect.bisect_left(cps, vt)
            bounds = [vf] + cps[lo:hi] + [vt]
            for a, b in zip(bounds, bounds[1:]):
                r = _rate_at(a)
                inc.append((a, b, val if r == published else round(float(exc) * (1.0 + r), 4)))
        out = RateSchedule(inc, base.exc._periods)
        out.raw = base
        return out

    @classmethod
    def from_api_records(cls, records: list[dict]) -> "RateSchedule":
        """Build from raw standard-unit-rates results, choosing one payment
        method and normalising timestamps to naive UTC.

        Each record: {value_inc_vat, value_exc_vat, valid_from, valid_to,
        payment_method?}. value_inc_vat is used (what the customer pays).
        """
        if not records:
            return cls([])

        # Choose a single payment method to avoid mixing DD / non-DD prices.
        methods = {r.get("payment_method") for r in records
                   if r.get("payment_method")}
        chosen_method = None
        if methods:
            chosen_method = (_PREFERRED_PAYMENT if _PREFERRED_PAYMENT in methods
                             else sorted(m for m in methods if m)[0])

        periods: list[tuple[str, Optional[str], float]] = []
        exc_periods: list[tuple[str, Optional[str], float]] = []
        for r in records:
            if chosen_method and r.get("payment_method") not in (chosen_method, None):
                continue
            val = r.get("value_inc_vat")
            if val is None:
                continue
            vfrom_raw = r.get("valid_from")
            if not vfrom_raw:
                continue
            try:
                vfrom = normalise_to_naive_utc(vfrom_raw)
            except ValueError:
                continue
            vto_raw = r.get("valid_to")
            vto: Optional[str] = None
            if vto_raw:
                try:
                    vto = normalise_to_naive_utc(vto_raw)
                except ValueError:
                    vto = None
            periods.append((vfrom, vto, float(val)))
            _exc = r.get("value_exc_vat")   # BL-23: parallel ex-VAT series (same window)
            if _exc is not None:
                exc_periods.append((vfrom, vto, float(_exc)))
        return cls(periods, exc_periods or None)


def _build_schedule_and_diag(records, product_code, tariff_code, vat):
    """CPU-bound: build the RateSchedule from API records and log diagnostics.

    Runs in a worker thread (via run_in_executor) so a long half-hourly tariff
    history — Agile is ~34k periods over a couple of years — can't run inline on
    the engine event loop during a rate refresh / first-time connect and stall
    the HA WebSocket heartbeat (the observed PONG timeout → setup "Could not
    connect" timeout). Pure CPU, no awaits, safe off-loop. For a large schedule
    the per-period distinct/date-span walk (O(n) + a multi-KB log line) is capped
    to a count, keeping both the CPU and the log cheap.
    """
    sched = RateSchedule.from_api_records(records).with_vat(vat)
    try:
        _p = sched._periods
        n = len(_p)
        _first = [(x[0], x[1], round(x[2], 4)) for x in _p[:3]]
        _last = [(x[0], x[1], round(x[2], 4)) for x in _p[-3:]]
        if n > 2000:
            logger.info("build_rate_schedule: %s/%s \u2192 %d periods (large; diag capped)",
                        product_code, tariff_code, n)
            logger.info("build_rate_schedule: FIRST=%s LAST=%s", _first, _last)
        else:
            _vals = sorted({round(x[2], 4) for x in _p})
            _span = {}
            for vf, vt, rate in _p:
                k = round(rate, 4)
                if k not in _span:
                    _span[k] = [vf, vf]
                else:
                    _span[k][1] = vf
            _span_s = {k: (v[0][:10], v[1][:10]) for k, v in _span.items()}
            logger.info("build_rate_schedule: %s/%s \u2192 %d periods, distinct=%s",
                        product_code, tariff_code, n, _vals)
            logger.info("build_rate_schedule: FIRST=%s LAST=%s", _first, _last)
            logger.info("build_rate_schedule: rate date-span (earliest..latest "
                        "valid_from per rate)=%s", _span_s)
    except Exception as _de:
        logger.info("build_rate_schedule: %s/%s \u2192 %d periods (diag failed: %s)",
                    product_code, tariff_code, len(sched), _de)
    return sched




# ── BL-54: agreement-stitched import schedule ────────────────────────────────
# The overlay and the reconcile price a HISTORICAL block with the CURRENT import
# schedule (RateSchedule for the current tariff only). For any account whose
# current tariff differs in rate from the tariff that actually applied on a
# block's date, that misprices pre-migration blocks. Stitch ONE schedule across
# ALL agreements — each agreement's rates (via build_rate_schedule, incl. the
# BL-52 window reconstruction) clipped to its [valid_from, valid_to) — so
# resolve(ts) returns the tariff that applied on ts. Historical (closed)
# agreements are immutable and cached by (tariff, from, to).
_AGREEMENT_SCHED_CACHE: dict = {}


def _refused(e) -> bool:
    """Whether a fetch failed because Octopus refused the request itself — an HTTP 4xx that asking
    again cannot change (not 401/403, a key's problem, nor 429, a limit's) — rather than in transit."""
    while e is not None:
        st = getattr(e, "status", None)
        if isinstance(st, int):
            return 400 <= st < 500 and st not in (401, 403, 429)
        e = e.__cause__
    return False


def _agreement_ended(ag_vt) -> bool:
    """Whether an agreement is over — its `valid_to` (naive-UTC iso) is in the past — so its
    schedule can no longer change and may be cached for the life of the process.

    Having a `valid_to` is not enough (18 Oct 2026, the Pi): a fixed-term agreement still in force
    has one, and IOG-SMB's windows are synthesised only up to now + `_IOG_SYNTH_HORIZON_DAYS`
    (BL-52), so the copy cached when the process started stopped two days later. v4's process ran
    from the 4.5.23 install on 12 Oct; its schedule stopped at 14 Oct, and every bill from 15 Oct
    was refused for want of a rate."""
    if not ag_vt:
        return False
    return str(ag_vt) <= datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat()


def _clip_periods(periods, ag_vf, ag_vt):
    """Clip (vfrom, vto, rate) periods to the agreement window [ag_vf, ag_vt)."""
    out = []
    for pvf, pvt, rate in periods:
        cvf = max(pvf, ag_vf) if ag_vf else pvf
        ends = [x for x in (pvt, ag_vt) if x is not None]
        cvt = min(ends) if ends else None
        if cvt is not None and cvf >= cvt:
            continue
        out.append((cvf, cvt, rate))
    return out


async def agreement_schedules(client, agreements, *, kind: str = "rate", product_of=None,
                              on_built=None, reuse=None) -> list:
    """Each agreement's schedule AS PUBLISHED (no VAT applied), in agreement order — the one place
    an agreement's rates are fetched (engine step 5c, 27 Oct 2026: the API import fetched every
    agreement again for itself). [(valid_from, valid_to, RateSchedule)], naive UTC, None where open.

    `kind`: 'rate' (build_rate_schedule, incl. the BL-52 window reconstruction) or 'standing'
    (build_standing_charge_schedule). Closed agreements are cached for the process by
    (tariff, from, to) — `('standing', …)` for standing charges — as they cannot change; a running
    one is fetched every call (v4 #513: a fixed-term agreement still in force has a valid_to, and
    IOG-SMB's synthesised windows reach only now + 2 days). A degenerate window (from >= to) is
    skipped — the REST API rejects it with HTTP 400, and it can price nothing. An agreement whose
    fetch fails or comes back empty is left out. `product_of(tariff_code)`: the product code;
    the client's own lookup by default. `on_built(tariff_code, valid_from_raw, kind, sched, valid_to_raw)`: told of
    each schedule fetched this call (not a cached one) — G2's price periods are summarised from it;
    its failure is logged and never stops the fetch. `reuse` {tariff_code: RateSchedule}: a running
    agreement's schedule the caller already fetched this cycle, as published — taken in place of a
    second fetch (the export stitch, 10 Dec 2026: the current export tariff is fetched every refresh
    anyway), and not told to `on_built`."""
    if not agreements:
        return []
    ttp = product_of or getattr(client, "_tariff_to_product_code", None)
    out = []
    for ag in sorted(agreements, key=lambda a: a.get("valid_from") or ""):
        tc = ag.get("tariff_code")
        if not tc:
            continue
        vf_raw, vt_raw = ag.get("valid_from"), ag.get("valid_to")
        try:
            ag_vf = normalise_to_naive_utc(vf_raw) if vf_raw else None
        except ValueError:
            ag_vf = None
        ag_vt = None
        if vt_raw:
            try:
                ag_vt = normalise_to_naive_utc(vt_raw)
            except ValueError:
                ag_vt = None
        if ag_vf is not None and ag_vt is not None and ag_vf >= ag_vt:
            logger.info("agreement_schedules: skipping %s — empty agreement window %s..%s",
                        tc, ag_vf, ag_vt)
            continue
        is_open = not _agreement_ended(ag_vt)        # running, or open-ended: fetched every call
        ckey = (tc, vf_raw, vt_raw) if kind == "rate" else (kind, tc, vf_raw, vt_raw)
        sched = None if is_open else _AGREEMENT_SCHED_CACHE.get(ckey)
        if sched is None and is_open and reuse and reuse.get(tc) is not None \
                and not reuse[tc].is_empty():
            sched = reuse[tc]
        elif sched is None:
            pc = ttp(tc) if ttp else None
            if not pc:
                logger.warning("agreement_schedules: no product for tariff %s — skipped", tc)
                continue
            try:
                if kind == "standing":
                    sched = await build_standing_charge_schedule(
                        client, pc, tc, vat=NO_VAT, period_from=vf_raw, period_to=vt_raw)
                else:
                    sched = await build_rate_schedule(
                        client, pc, tc, vat=NO_VAT, period_from=vf_raw, period_to=vt_raw,
                        raise_on_error=True)
            except Exception as e:
                if not is_open and _refused(e):
                    # Octopus refuses this closed agreement's rates for good (a 4xx: a two-rate
                    # tariff's standard rates, 5 Nov 2026) — remembered for the process as an empty
                    # schedule, so a refresh or an import retry does not ask again
                    _AGREEMENT_SCHED_CACHE[ckey] = RateSchedule([])
                    logger.warning("agreement_schedules: %s %s refused by Octopus (%s) — span "
                                   "uncovered; not asked again until a restart", kind, tc, e)
                else:
                    logger.warning("agreement_schedules: %s %s fetch failed (%s) — span uncovered",
                                   kind, tc, e)
                continue
            if not is_open and not sched.is_empty():
                _AGREEMENT_SCHED_CACHE[ckey] = sched
            if on_built is not None and not sched.is_empty():
                try:
                    on_built(tc, vf_raw, kind, sched, vt_raw)
                except Exception as e:
                    logger.warning("agreement_schedules: %s %s prices not kept (%s)", kind, tc, e)
        if not sched.is_empty():
            out.append((ag_vf, ag_vt, sched))
    return out


async def build_agreement_stitched_schedule(client, agreements, *, vat, on_built=None,
                                            reuse=None) -> "RateSchedule":
    """Stitch a single RateSchedule (import, or export since 10 Dec 2026) across ALL agreements so resolve(ts)
    prices ts on the tariff that applied then: each agreement's rates
    (agreement_schedules — closed ones cached by (tariff, from, to)) clipped to its window.
    On total failure returns an empty schedule (caller keeps its last-known). Each agreement is
    built (and cached) as published; `vat` is applied once, to the stitch."""
    segs = await agreement_schedules(client, agreements, kind="rate", on_built=on_built, reuse=reuse)
    inc, exc = [], []
    for ag_vf, ag_vt, ag_sched in segs:
        inc.extend(_clip_periods(ag_sched._periods, ag_vf, ag_vt))
        if ag_sched.exc is not None:
            exc.extend(_clip_periods(ag_sched.exc._periods, ag_vf, ag_vt))
    if not inc:
        return RateSchedule([])
    logger.info("build_agreement_stitched_schedule: stitched %d/%d agreement(s) "
                "→ %d periods", len(segs), len(agreements or []), len(inc))
    return RateSchedule(inc, exc or None).with_vat(vat)


# ── BL-52: reconstruct the windowed periods IOG's old standard-unit-rates gave ──
# The uncapped IOG tariff delivered its day/night split via `standard-unit-rates`
# as time-boundaried periods (night 23:30-05:30 local, day otherwise), so
# RateSchedule.resolve()/is_off_peak() worked for free. The new 4-rate
# IOG-SMB tariff drops standard-unit-rates and returns day/night as two FLAT,
# windowless rates — collapsing resolve() to a single all-day rate. We rebuild the
# missing windowed periods here; nothing downstream changes.
_IOG_OFFPEAK_START = (23, 30)   # local (UK) time the off-peak (night) band begins
_IOG_OFFPEAK_END   = (5, 30)    # local (UK) time it ends (day band begins)
_IOG_TZ_NAME       = "Europe/London"   # IOG is UK-only; the window is UK local time
_IOG_SYNTH_HORIZON_DAYS = 2
# Economy 7 (BL-102, 5 Nov 2026): Octopus's day and night rates carry no times of day. On a smart meter —
# every account EMT reads half-hourly from Octopus has one — the night is 00:30-07:30 UTC all year
# (01:30-08:30 in summer), as Octopus publishes and BottlecapDave's integration applies
# (`__is_night_rate`). A meter that switches otherwise is caught by the cost check (engine,
# `check_e7_window`), which only says so.
_E7_NIGHT_START = (0, 30)
_E7_NIGHT_END = (7, 30)
_E7_TZ_NAME = "UTC"


def _is_two_rate(tariff_code) -> bool:
    """An Economy 7-style two-rate tariff: `E-2R-…` (not Intelligent's own day/night shape)."""
    parts = (tariff_code or "").upper().split("-")
    return len(parts) > 2 and parts[1] == "2R" and "IOG" not in parts and "INTELLI" not in (tariff_code or "").upper()


def _day_and_night_refused(e) -> bool:
    """Octopus's answer to a two-rate tariff's standard rates: HTTP 400, "has day and night rates"."""
    return getattr(e, "status", None) == 400 and "day and night" in str(e).lower()


def _synthesize_iog_tou_windowed(day_records, night_records,
                                 *, tz_name: str,
                                 horizon_days: int = _IOG_SYNTH_HORIZON_DAYS,
                                 now: "datetime | None" = None,
                                 night_start=_IOG_OFFPEAK_START,
                                 night_end=_IOG_OFFPEAK_END) -> list:
    """Rebuild time-windowed day/night unit-rate records from IOG's flat 4-rate
    day/night buckets, so the schedule has the SAME shape the old
    standard-unit-rates feed produced. Night rate inside 23:30-05:30 local, day
    rate outside; DST-aware; across the span the buckets cover. Returns records in
    the shape RateSchedule.from_api_records consumes. On ANY problem returns the
    plain concatenation (windowless) so pricing degrades to the rates, never to
    nothing. `night_start` / `night_end` (hour, minute) in `tz_name`: IOG's by default;
    Economy 7 on a smart meter passes 00:30-07:30 in UTC (`_E7_*`)."""
    day_records = day_records or []
    night_records = night_records or []
    try:
        if ZoneInfo is None:
            return day_records + night_records
        tz = ZoneInfo(tz_name)
        day_sched = RateSchedule.from_api_records(day_records)
        night_sched = RateSchedule.from_api_records(night_records)
        if day_sched.is_empty() and night_sched.is_empty():
            return []
        froms = []
        for r in day_records + night_records:
            vf = r.get("valid_from")
            if not vf:
                continue
            try:
                froms.append(normalise_to_naive_utc(vf))
            except ValueError:
                pass
        if not froms:
            return day_records + night_records
        start_dt = datetime.fromisoformat(min(froms))
        _now = now or datetime.utcnow()
        horizon = _now.replace(microsecond=0) + timedelta(days=max(1, horizon_days))
        # 05:30 (day begins) + 23:30 (night begins) LOCAL boundaries, day by day.
        # Both are clear of the 01:00-02:00 DST fold/gap, so no ambiguous times.
        first_local = ((start_dt.replace(tzinfo=timezone.utc)).astimezone(tz).date()
                       - timedelta(days=1))
        bounds = []            # (naive-UTC datetime, band)
        d, guard = first_local, 0
        while guard < 4000:    # safety cap (~5.5 yr of day/night boundaries)
            guard += 1
            day_begin = datetime(d.year, d.month, d.day,
                                 night_end[0], night_end[1], tzinfo=tz)
            night_begin = datetime(d.year, d.month, d.day,
                                   night_start[0], night_start[1], tzinfo=tz)
            bounds.append((day_begin.astimezone(timezone.utc).replace(tzinfo=None), "day"))
            bounds.append((night_begin.astimezone(timezone.utc).replace(tzinfo=None), "night"))
            d = d + timedelta(days=1)
            probe = (datetime(d.year, d.month, d.day, tzinfo=tz)
                     .astimezone(timezone.utc).replace(tzinfo=None))
            if probe > horizon:
                break
        bounds.sort(key=lambda b: b[0])
        out = []
        for i in range(len(bounds) - 1):
            vf, band = bounds[i]
            vt = bounds[i + 1][0]
            if vt <= start_dt:          # wholly before the agreement start
                continue
            if vf >= horizon:
                break
            own = day_sched if band == "day" else night_sched
            other = night_sched if band == "day" else day_sched
            # Carry the band's OWN most-recent rate across a gap in its feed (common
            # for recent dates: Octopus's day- or night- feed trails the other).
            # Borrowing the OTHER band here silently priced a PEAK (day) window at the
            # OFF-PEAK (night) rate — the recent-daytime-off-peak bug.
            src = own
            inc = own.resolve_or_carry(vf.isoformat()) if not own.is_empty() else None
            if inc is None:             # own band ENTIRELY empty → degrade to the other
                src = other
                inc = other.resolve_or_carry(vf.isoformat()) if not other.is_empty() else None
            if inc is None:
                continue
            rec = {"value_inc_vat": inc,
                   "valid_from": vf.isoformat(),
                   "valid_to": vt.isoformat(),
                   "payment_method": None}
            exc = (src.exc.resolve_or_carry(vf.isoformat())
                   if (src.exc is not None and not src.exc.is_empty()) else None)
            if exc is not None:
                rec["value_exc_vat"] = exc
            out.append(rec)
        return out or (day_records + night_records)
    except Exception as e:
        logger.warning("_synthesize_iog_tou_windowed: failed (%s) — falling back "
                       "to windowless day/night rates", e)
        return day_records + night_records


def _flag_unreadable(kind: str, product_code: str, tariff_code: str, records, sched) -> None:
    """The REST watch's shape half (21 Nov 2026): Octopus's REST products API has no schema to
    introspect, so a renamed or reshaped rate record reaches EMT as records that build nothing.
    Records came back and none was readable: say so loudly, with a greppable token and the fields
    the first record now carries (names only, no values). Flag only; the caller's empty schedule
    is handled as it was."""
    if records and sched.is_empty():
        first = records[0] if isinstance(records[0], dict) else {}
        logger.error("kraken_rest_drift: %s for %s/%s — Octopus returned %d record(s) and none "
                     "was readable; the first carries %s. Octopus's REST API may have changed "
                     "shape (expected value_inc_vat, valid_from).", kind, product_code,
                     tariff_code, len(records), sorted(first) or type(records[0]).__name__)


# The rates a refresh already holds (10 Dec 2026, the user: "why do we need to refetch each time? we only
# need to refetch for periods that are missing"). A published period does not change; only the newest can
# — a running price is given its end when the next is published, and new ones follow. So a refresh asks
# from the start of the newest period held and merges the answer in: Agile Outgoing's 61,680 half-hours
# were 42 requests and ~28 s at every refresh. Held on the client (a new client — a reconnect — starts
# afresh), and asked whole once a day, so a rare restatement is still taken.
_RATES_WHOLE_S = 24 * 3600
_RATE_KEYS = ("valid_from", "valid_to", "value_inc_vat", "value_exc_vat", "payment_method")


def _rate_key(r) -> tuple:
    return (r.get("valid_from") or "", r.get("payment_method"))


async def _unit_rates(client, product_code, tariff_code, *, rate_type="standard-unit-rates",
                      period_from=None, period_to=None, now=None) -> list:
    """client.get_unit_rates, asked only from the newest period held where this client asked the same
    before, within the day; raises as it does."""
    import time as _time
    now = _time.time() if now is None else now
    try:
        held_all = client.__dict__.setdefault("_emt_unit_rates", {})
    except Exception:
        held_all = None                                  # a client that keeps nothing: asked whole
    key = (product_code, tariff_code, rate_type, period_from, period_to)
    held = held_all.get(key) if held_all is not None else None
    # the standard rates asked as they always were, without a rate type
    kw = {} if rate_type == "standard-unit-rates" else {"rate_type": rate_type}
    if held and held["records"] and now - held["at"] < _RATES_WHOLE_S:
        since = max(r["valid_from"] for r in held["records"] if r.get("valid_from"))
        fresh = await client.get_unit_rates(product_code, tariff_code, period_from=since,
                                            period_to=period_to, **kw)
        merged = {_rate_key(r): r for r in held["records"] if (r.get("valid_from") or "") < since}
        for r in fresh or []:
            merged[_rate_key(r)] = {k: r.get(k) for k in _RATE_KEYS}
        held["records"] = list(merged.values())
        return list(held["records"])
    records = await client.get_unit_rates(product_code, tariff_code, period_from=period_from,
                                          period_to=period_to, **kw)
    if held_all is not None and records:
        held_all[key] = {"at": now, "records": [{k: r.get(k) for k in _RATE_KEYS} for r in records]}
    return records


async def build_rate_schedule(
    client, product_code: str, tariff_code: str,
    *, vat, period_from: Optional[str] = None, period_to: Optional[str] = None,
    raise_on_error: bool = False,
) -> RateSchedule:
    """Fetch a tariff's unit-rate history and build a RateSchedule.

    One network call (paginated internally) per tariff.

    By default returns an empty schedule on ANY failure, so pricing/drain callers
    degrade to 'no rate found' rather than raising. Callers that must tell a
    *failed fetch* from a *tariff genuinely lacking rates* (e.g. the schedule
    refresh, which drives the "tariff unsupported" banner) pass
    `raise_on_error=True`: a fetch failure then raises RateFetchError, while a
    successful-but-empty result still returns an empty schedule.

    `vat` (required — C rule 2) is the learned VAT calendar, or NO_VAT for export;
    see RateSchedule.with_vat.
    """
    if not product_code or not tariff_code:
        return RateSchedule([])
    two_rate = _is_two_rate(tariff_code)
    records = None
    if not two_rate:
        try:
            records = await _unit_rates(
                client, product_code, tariff_code,
                period_from=period_from, period_to=period_to)
        except Exception as e:
            if _day_and_night_refused(e):
                two_rate = True          # a two-rate tariff whose code did not say so
            else:
                _msg = str(e) or type(e).__name__   # timeouts can stringify empty
                # Raised, the caller logs it: the refresh reads an unpublished product's rate from
                # the account and says so once, and warns on a real failure (7 Dec 2026, an EDF
                # tester: EDF's export 404 warned at every refresh while its rate was found).
                (logger.debug if raise_on_error else logger.warning)(
                    "build_rate_schedule: fetch failed for %s/%s: %s", product_code, tariff_code, _msg)
                if raise_on_error:
                    raise RateFetchError(
                        f"unit-rate fetch failed for {product_code}/{tariff_code}: {_msg}"
                    ) from e
                return RateSchedule([])
    if two_rate:
        # BL-102: Economy 7 has no standard rates (Octopus answers 400); its day and night rates,
        # placed by Octopus's smart-meter rule — night 00:30-07:30 UTC
        try:
            day = await _unit_rates(
                client, product_code, tariff_code, rate_type="day-unit-rates",
                period_from=period_from, period_to=period_to)
            night = await _unit_rates(
                client, product_code, tariff_code, rate_type="night-unit-rates",
                period_from=period_from, period_to=period_to)
        except Exception as e:
            _msg = str(e) or type(e).__name__
            (logger.debug if raise_on_error else logger.warning)(
                "build_rate_schedule: day/night fetch failed for %s/%s: %s",
                product_code, tariff_code, _msg)
            if raise_on_error:
                raise RateFetchError(
                    f"day/night rate fetch failed for {product_code}/{tariff_code}: {_msg}"
                ) from e
            return RateSchedule([])
        records = []
        if day and night:
            records = _synthesize_iog_tou_windowed(
                day, night, tz_name=_E7_TZ_NAME,
                night_start=_E7_NIGHT_START, night_end=_E7_NIGHT_END)
            logger.info("build_rate_schedule: %s — Economy 7: %d period(s) from day(%d)+night(%d), "
                        "night 00:30-07:30 UTC", tariff_code, len(records), len(day), len(night))
        else:
            logger.warning("build_rate_schedule: %s — Economy 7 without both day (%d) and night (%d) "
                           "rates: not priced", tariff_code, len(day or []), len(night or []))
    if not records and not two_rate:
        # New IOG time-of-use / 6-hour-cap tariff (IOG-SMB-TOU) drops
        # `standard-unit-rates` for split `day` + `night` (general usage) and
        # `ev-device-*` (EV charging) buckets. Reconstruct the base TOU schedule
        # by merging day + night — each carries its own half-hour periods, so
        # concatenating them rebuilds the full day/night schedule. The EV-device
        # rates and the 6-hour cap are not applied here: build_ev_device_schedules
        # fetches the EV buckets and iog_cap classifies against the cap
        # (docs/reference/pricing-and-settlement.md, *The 6-hour cap*).
        try:
            day = await _unit_rates(
                client, product_code, tariff_code, rate_type="day-unit-rates",
                period_from=period_from, period_to=period_to)
            night = await _unit_rates(
                client, product_code, tariff_code, rate_type="night-unit-rates",
                period_from=period_from, period_to=period_to)
            _is_iog = "IOG" in (tariff_code or "").upper()
            if (day or night) and _is_iog:
                # BL-52: rebuild the windowed periods the new 4-rate feed omits.
                records = _synthesize_iog_tou_windowed(day, night, tz_name=_IOG_TZ_NAME)
                logger.info("build_rate_schedule: %s — no standard rates; "
                            "reconstructed %d windowed period(s) from day(%d)+"
                            "night(%d) TOU buckets (IOG 23:30-05:30 local)",
                            tariff_code, len(records), len(day or []), len(night or []))
            else:
                records = (day or []) + (night or [])
                if records:
                    logger.info("build_rate_schedule: %s — no standard rates; built "
                                "from day(%d)+night(%d) TOU buckets (new IOG structure)",
                                tariff_code, len(day or []), len(night or []))
        except Exception as e:
            logger.warning("build_rate_schedule: day/night fallback failed for "
                           "%s/%s: %s", product_code, tariff_code, e)
            if raise_on_error:
                raise RateFetchError(
                    f"day/night rate fetch failed for {product_code}/"
                    f"{tariff_code}: {e}"
                ) from e
    # 4.5.3-A: build the schedule + diagnostics OFF the event loop. Both are pure
    # CPU and O(number of periods); a long half-hourly history (Agile ~34k periods)
    # would otherwise stall the engine loop / HA WebSocket heartbeat here during a
    # rate refresh or first-time connect (the reported setup timeout).
    sched = await asyncio.get_event_loop().run_in_executor(
        None, _build_schedule_and_diag, records, product_code, tariff_code, vat)
    _flag_unreadable("unit rates", product_code, tariff_code, records, sched)
    return sched


def rate_not_published(e) -> bool:
    """A RateFetchError that is the supplier saying it does not publish the product (HTTP 404),
    not a failed fetch: EDF's export product (EDF support design §8)."""
    cause = getattr(e, "__cause__", None)
    return getattr(cause, "status", None) == 404


async def build_account_rate_schedule(client, mpan: str, tariff_code: str, *, vat,
                                      product_code: str = "") -> RateSchedule:
    """A schedule from the unit rates the account states for this meter's agreements, for a
    product the supplier does not publish (EDF's export, 4 Dec 2026). One GraphQL call. Each
    agreement with a rate gives one period, clipped to the agreement's window; an empty schedule
    when the account gives none. Raises what the client raises."""
    rows = await client.get_agreement_unit_rates()
    records = []
    for r in rows:
        if mpan and r.get("mpan") and r["mpan"] != mpan:
            continue
        if r.get("unit_rate") is None or not r.get("valid_from"):
            continue
        if r.get("valid_to") and r["valid_to"] == r["valid_from"]:
            continue                          # an empty window (#53)
        rec = {"value_inc_vat": r["unit_rate"], "valid_from": r["valid_from"],
               "valid_to": r.get("valid_to")}
        if r.get("pre_vat_unit_rate") is not None:
            rec["value_exc_vat"] = r["pre_vat_unit_rate"]
        records.append(rec)
    records.sort(key=lambda x: x["valid_from"])
    if not records:
        return RateSchedule([])
    return _build_schedule_and_diag(records, product_code or "account", tariff_code, vat)


async def build_ev_device_schedules(
    client, product_code: str, tariff_code: str,
    *, vat, period_from: Optional[str] = None, period_to: Optional[str] = None,
) -> tuple:
    """Fetch the IOG-SMB-TOU EV-device rate buckets — returns
    (off_peak_schedule, peak_schedule) from `ev-device-off-peak-unit-rates` /
    `ev-device-peak-unit-rates`.

    Only the new 6-hour-cap tariff exposes these; any other tariff simply returns
    empty schedules. Additive and non-fatal by design — a fetch failure or a
    missing bucket yields an empty RateSchedule, so the cap classifier just has no
    EV-device rate for that slot and the caller falls back to the general overlay.
    Used to price the EV portion of a dispatched slot (off-peak within the 6-hour
    cap, peak beyond). See docs/reference/pricing-and-settlement.md, *The 6-hour cap*. `vat` as build_rate_schedule."""
    async def _one(rate_type: str) -> RateSchedule:
        if not product_code or not tariff_code:
            return RateSchedule([])
        try:
            recs = await client.get_unit_rates(
                product_code, tariff_code, rate_type=rate_type,
                period_from=period_from, period_to=period_to)
        except Exception as e:
            logger.warning("build_ev_device_schedules: %s fetch failed for %s/%s: %s",
                           rate_type, product_code, tariff_code, e)
            return RateSchedule([])
        return RateSchedule.from_api_records(recs or []).with_vat(vat)

    off_peak = await _one("ev-device-off-peak-unit-rates")
    peak = await _one("ev-device-peak-unit-rates")
    return off_peak, peak


_EV_DEVICE_SCHED_CACHE: dict = {}


async def build_ev_device_stitched(client, agreements, *, vat) -> tuple:
    """The EV-device rate buckets (off_peak_schedule, peak_schedule) stitched across the IOG-SMB
    `agreements`, each agreement's own product's rates clipped to its [valid_from, valid_to) — so
    a capped half-hour takes the EV rates of the agreement it was on, after a renewal onto a new
    product or after leaving IOG-SMB (capped pricing by agreement design §5 (c), 17 Oct 2026).
    The import's stitch, for the EV buckets: closed agreements cached by (tariff, from, to), each
    built as published, `vat` applied once to each stitch. An agreement whose fetch fails or whose
    product has no EV buckets leaves its span uncovered (the seam then prices it uncapped)."""
    ttp = getattr(client, "_tariff_to_product_code", None)
    off, peak, off_exc, peak_exc = [], [], [], []
    n_ok = 0
    ags = sorted(agreements or [], key=lambda a: a.get("valid_from") or "")
    for ag in ags:
        tc = ag.get("tariff_code")
        if not tc:
            continue
        vf_raw, vt_raw = ag.get("valid_from"), ag.get("valid_to")
        try:
            ag_vf = normalise_to_naive_utc(vf_raw) if vf_raw else None
            ag_vt = normalise_to_naive_utc(vt_raw) if vt_raw else None
        except ValueError:
            continue
        ckey = (tc, vf_raw, vt_raw)
        pair = _EV_DEVICE_SCHED_CACHE.get(ckey) if _agreement_ended(ag_vt) else None
        if pair is None:
            pc = ttp(tc) if ttp else None
            if not pc:
                logger.warning("ev stitch: no product for tariff %s — skipped", tc)
                continue
            pair = await build_ev_device_schedules(client, pc, tc, vat=NO_VAT,
                                                   period_from=vf_raw, period_to=vt_raw)
            if _agreement_ended(ag_vt) and not (pair[0].is_empty() or pair[1].is_empty()):
                _EV_DEVICE_SCHED_CACHE[ckey] = pair
        o, p = pair
        if o.is_empty() or p.is_empty():
            continue
        off.extend(_clip_periods(o._periods, ag_vf, ag_vt))
        peak.extend(_clip_periods(p._periods, ag_vf, ag_vt))
        if o.exc is not None:
            off_exc.extend(_clip_periods(o.exc._periods, ag_vf, ag_vt))
        if p.exc is not None:
            peak_exc.extend(_clip_periods(p.exc._periods, ag_vf, ag_vt))
        n_ok += 1
    if not off or not peak:
        return RateSchedule([]), RateSchedule([])
    logger.info("build_ev_device_stitched: stitched %d/%d IOG-SMB agreement(s) → %d/%d periods",
                n_ok, len(ags), len(off), len(peak))
    return (RateSchedule(off, off_exc or None).with_vat(vat),
            RateSchedule(peak, peak_exc or None).with_vat(vat))


async def build_standing_charge_schedule(
    client, product_code: str, tariff_code: str,
    *, vat, period_from: Optional[str] = None, period_to: Optional[str] = None,
) -> RateSchedule:
    """Fetch a tariff's standing-charge history and build a RateSchedule.

    Same shape and caching story as build_rate_schedule, but hits the
    standing-charges endpoint. Values are pence/day (the consumer converts to
    £/day). Returns an empty schedule on any failure. `vat` as build_rate_schedule
    (a standing charge carries VAT like the unit rate).
    """
    if not product_code or not tariff_code:
        return RateSchedule([])
    try:
        records = await client.get_standing_charges(
            product_code, tariff_code,
            period_from=period_from, period_to=period_to)
    except Exception as e:
        logger.warning("build_standing_charge_schedule: fetch failed for %s/%s: %s",
                       product_code, tariff_code, str(e) or type(e).__name__)
        return RateSchedule([])
    sched = RateSchedule.from_api_records(records).with_vat(vat)
    _flag_unreadable("standing charges", product_code, tariff_code, records, sched)
    logger.info("build_standing_charge_schedule: %s/%s → %d periods",
                product_code, tariff_code, len(sched))
    return sched