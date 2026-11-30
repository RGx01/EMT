"""
The 6-hour cap sets the charger's power before it leaves a bump out (29 Nov 2026).

The cap counts charging time as each completed half-hour's energy over the charger's power, and takes the power
as twice the cap-day's fullest half-hour (`iog_cap.cap_usage`). Its callers left a bump out first
(`engine.cap_excluded`: completed with no plan or start, past the reconcile's settle window), so the power came
from what was left. On the user's account on 29 Nov 2026 a bump charged two full half-hours, 12:00 and 12:30 UTC,
and trickled into 13:00. Once the two full half-hours were left out, the trickle was the fullest half-hour: its
power was twice itself, and it counted as 30 minutes of the 6 (the Smart Charging card: "≈30m of 6h used").

Now a left-out half-hour is passed with `counted` False: it adds no time but still sets the power. Shaped on that
day with illustrative energies: 3.3 and 3.5 kWh, then 0.07 kWh.

Discriminating: every test fails on the parent tree but test_a_smart_charge_counts_as_before and\ntest_the_bump_is_left_out_and_the_trickle_counts, GUARDs (the setup's premise).
"""
import importlib.util
import os
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "web"))
import engine                       # noqa: E402
import iog_cap                      # noqa: E402
from block_store import BlockStore  # noqa: E402

TZ = "Europe/London"
DAY = "2026-09-10"                  # well past the reconcile's settle window
BUMP = (("2026-09-10T12:00:00", 3.3), ("2026-09-10T12:30:00", 3.5))
TAIL = ("2026-09-10T13:00:00", 0.07)


def _end(slot):
    h, m = divmod(int(slot[11:13]) * 60 + int(slot[14:16]) + 30, 60)
    return slot[:11] + "%02d:%02d:00" % (h % 24, m)


class _Sched:
    """The guaranteed window 23:30–05:30 local (22:30–04:30 UTC in September)."""
    def is_off_peak(self, ts):
        hm = ts[11:16]
        return hm >= "22:30" or hm < "04:30"


class TheCount(unittest.TestCase):
    """iog_cap.cap_usage, pure."""

    def _rows(self, tail_counted=True):
        return ([(s, _end(s), -e, False) for s, e in BUMP]
                + [(TAIL[0], _end(TAIL[0]), -TAIL[1], tail_counted)])

    def test_a_trickle_after_a_bump_counts_its_own_seconds(self):
        u = iog_cap.cap_usage(self._rows(), TZ, 6.0)[DAY]
        self.assertAlmostEqual(u["used_hours"] * 60, 0.07 / 7.0 * 60, places=2)   # power 2 × 3.5 kW: ~36 s
        self.assertLess(u["used_hours"] * 60, 1.0)

    def test_a_day_of_bumps_only_counts_nothing(self):
        self.assertNotIn(DAY, iog_cap.cap_usage(self._rows(tail_counted=False), TZ, 6.0))   # as no rows

    def test_a_smart_charge_counts_as_before(self):
        # GUARD: rows without the flag count, as they always did
        rows = [(s, _end(s), -e) for s, e in BUMP] + [(TAIL[0], _end(TAIL[0]), -TAIL[1])]
        self.assertAlmostEqual(iog_cap.cap_usage(rows, TZ, 6.0)[DAY]["used_hours"],
                               (3.3 + 3.5 + 0.07) / 7.0, places=4)


class TheStoreAndTheCard(unittest.TestCase):
    """BlockStore.cap_day_boundary (settle, the day chart) and server._cap_rows (the Smart Charging and EV cards),
    with the bump left out by EMT's own rule."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = BlockStore(self.tmp.name)
        self._saved = (engine._store, dict(engine._kraken_rate_schedules), iog_cap.CAP_HOURS, engine._band_rates)
        engine._store = self.store
        engine._kraken_rate_schedules.clear()
        engine._kraken_rate_schedules["import"] = _Sched()
        engine._band_rates = lambda bs: (0.07, 0.30)
        with self.store._conn:
            for s, e in BUMP + (TAIL,):
                self.store._conn.execute(
                    "INSERT INTO dispatch_history (slot_start, kind, provider, source, energy_kwh, first_seen, "
                    "last_seen, raw_start, raw_end) VALUES (?,'completed','T','unknown',?,?,?,?,?)",
                    (s, -e, s, s, s, _end(s)))
            # the trickle counts (on the day, it was still inside the reconcile's 6-hour window): planned, started
            for kind in ("planned", "started"):
                self.store._conn.execute(
                    "INSERT INTO dispatch_history (slot_start, kind, provider, source, energy_kwh, first_seen, "
                    "last_seen) VALUES (?,?,'T','smart-charge',NULL,?,?)", (TAIL[0], kind, TAIL[0], TAIL[0]))

    def tearDown(self):
        engine._store, sched, iog_cap.CAP_HOURS, engine._band_rates = self._saved
        engine._kraken_rate_schedules.clear()
        engine._kraken_rate_schedules.update(sched)
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_the_bump_is_left_out_and_the_trickle_counts(self):
        for s, _e in BUMP:
            self.assertTrue(engine.cap_excluded(s, self.store), s)
        self.assertFalse(engine.cap_excluded(TAIL[0], self.store))

    def test_the_pricing_boundary_is_not_reached_by_the_trickle(self):
        # a 15-minute cap: the trickle taken as a full half-hour reached it
        iog_cap.CAP_HOURS = 0.25
        self.assertIsNone((engine._iog_cap_day_boundary(TAIL[0], TZ, self.store) or (None,))[0])

    def test_the_cards_count_the_trickles_seconds(self):
        spec = importlib.util.spec_from_file_location("server_cap_power", os.path.join(_ROOT, "web", "server.py"))
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)
        hist = self.store.get_dispatch_history(DAY + "T00:00:00", "2026-09-11T00:00:00")
        u = iog_cap.cap_usage(srv._cap_rows(hist, self.store), TZ, None).get(DAY) or {}
        self.assertLess(float(u.get("used_hours") or 0.0) * 60, 1.0)      # was 30


if __name__ == "__main__":
    unittest.main()
