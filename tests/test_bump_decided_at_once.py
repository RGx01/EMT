"""
A bump is decided as its completed dispatch lands, not 6 hours later (13 Dec 2026).

A charge with no plan and no start, completed while EMT was recording, is a bump by EMT's own rule: peak,
and out of the 6-hour cap. But the lifecycle (`engine._lifecycle_band`) left every not-started half-hour
inside the 6-hour settle window undecided, so for 6 hours the bump kept the off-peak price its completed
dispatch gave it and counted in the cap. On the user's account (support file, 13 Dec 2026) a bump at
10:00–12:00 UTC was priced off-peak at 12:55, and its 0.07 kWh tail at 12:00 — alone in the new noon-to-noon
cap-day — counted as 30 minutes on the charger card.

The window waits for a completed that may still come. A completed with no plan or start has nothing left to
wait for: no plan or start ever arrived after its completed (measured, 29 Nov 2026), and `started` needs a
plan active during the half-hour. Energies here are made up.

Discriminating: test_a_recent_bump_is_peak, test_a_recent_bump_leaves_the_cap,
test_its_small_tail_counts_no_time fail on the parent tree; the two deferral tests are GUARDS.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine
import iog_cap
from block_store import BlockStore


class _Day:
    """Never inside the guaranteed window: the lifecycle decides every half-hour here."""
    def is_off_peak(self, ts):
        return False


def _slot(hours_ago):
    t = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0) - timedelta(hours=hours_ago)
    return t.replace(minute=(t.minute // 30) * 30).strftime("%Y-%m-%dT%H:%M:00")


class TheBump(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = BlockStore(self.tmp.name)
        self._saved = (engine._store, dict(engine._kraken_rate_schedules), engine._RECONCILE_SETTLE_HOURS)
        engine._store = self.store
        engine._kraken_rate_schedules.clear()
        engine._kraken_rate_schedules["import"] = _Day()
        engine._RECONCILE_SETTLE_HOURS = 6.0              # the real settle window

    def tearDown(self):
        engine._store, sched, engine._RECONCILE_SETTLE_HOURS = self._saved
        engine._kraken_rate_schedules.clear()
        engine._kraken_rate_schedules.update(sched)
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def _row(self, slot, kind, energy=None, source=None):
        end = (datetime.fromisoformat(slot) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:00")
        seen = (datetime.fromisoformat(slot) + timedelta(minutes=40)).isoformat()
        with self.store._conn:
            self.store._conn.execute(
                "INSERT INTO dispatch_history (slot_start, kind, provider, source, energy_kwh, first_seen, "
                "last_seen, raw_start, raw_end) VALUES (?,?,'Myenergi',?,?,?,?,?,?)",
                (slot, kind, source, None if energy is None else -energy, seen, seen,
                 slot if kind == "completed" else None, end if kind == "completed" else None))

    def test_a_recent_bump_is_peak(self):
        s = _slot(1)
        self._row(s, "completed", 3.4, "unknown")
        self.assertEqual(engine._lifecycle_band(s, "off_peak"), "peak")

    def test_a_recent_bump_leaves_the_cap(self):
        s = _slot(1)
        self._row(s, "completed", 3.4, "unknown")
        self.assertTrue(engine.cap_excluded(s, self.store))

    def test_its_small_tail_counts_no_time(self):
        # the tail alone in its cap-day sets the power from itself: counted, 0.07 kWh read as 30 minutes
        s = _slot(1)
        self._row(s, "completed", 0.07, "unknown")
        end = (datetime.fromisoformat(s) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:00")
        rows = [(s, end, -0.07, not engine.cap_excluded(s, self.store))]
        used = sum(d["used_hours"] for d in iog_cap.cap_usage(rows, "UTC", 6.0).values())
        self.assertEqual(used, 0.0)

    def test_a_planned_slot_still_waits(self):
        # GUARD: passes on the parent tree too — a plan with no completed yet is left for the window
        s = _slot(1)
        self._row(s, "planned", 3.4, "smart-charge")
        self.assertIsNone(engine._lifecycle_band(s, "off_peak"))

    def test_a_planned_completed_slot_still_waits(self):
        # GUARD: passes on the parent tree too — planned, completed, not started: the ambiguous case
        s = _slot(1)
        self._row(s, "planned", 3.4, "smart-charge")
        self._row(s, "completed", 3.4, "unknown")
        self.assertIsNone(engine._lifecycle_band(s, "off_peak"))


if __name__ == "__main__":
    unittest.main()
