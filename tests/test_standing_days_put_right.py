"""Stored days that hold another tariff's standing charge are corrected by themselves (1 Jan 2027).
Made-up prices. New behaviour: every test but the GUARDs fails on the tree before it."""
import asyncio
import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import engine  # noqa: E402
from block_store import local_date_to_utc_bounds  # noqa: E402
from kraken_rates import RateSchedule  # noqa: E402
from test_range_refetch import _Harness  # noqa: E402

OLD, NEW = "E-1R-VAR-24-01-01-A", "E-1R-FIX-12M-26-03-10-A"
AGS = [{"tariff_code": OLD, "valid_from": "2025-06-30T23:00:00Z", "valid_to": "2026-04-10T23:00:00Z"},
       {"tariff_code": NEW, "valid_from": "2026-04-10T23:00:00Z", "valid_to": "2099-04-10T23:00:00Z"}]


def _at(day):
    return local_date_to_utc_bounds(day, "Europe/London")[0][:19]


class TheStoredDays(_Harness):
    """25 March to 14 April 2026: the old tariff 42p, 44.1p from 1 April; the new 52.5p from 11 April
    (and 48.3p before the account joined it). Clocks go forward on 29 March."""

    def setUp(self):
        super().setUp()
        self._sc = engine._kraken_standing_schedule
        self.st.replace_tariff_prices(OLD, "2025-06-30T23:00:00", "standing", [
            {"band": None, "window": None, "value_exc": 40.0, "valid_from": "2025-06-30T23:00:00",
             "valid_to": "2026-03-31T23:00:00"},
            {"band": None, "window": None, "value_exc": 42.0, "valid_from": "2026-03-31T23:00:00",
             "valid_to": "2026-04-10T23:00:00"}], "2026-04-11T01:00:00")
        engine._kraken_discovery = {"import": {"mpan": "2600000000001", "tariff_code": NEW,
                                               "product_code": "FIX-12M-26-03-10", "agreements": AGS}}
        self._schedule()
        self.right = {}
        d = dt.date(2026, 3, 25)
        while d <= dt.date(2026, 4, 14):
            day = d.isoformat(); d += dt.timedelta(days=1)
            sc = 0.42 if day < "2026-04-01" else 0.441 if day < "2026-04-11" else 0.525
            self.right[day] = sc
            t, end = dt.datetime.fromisoformat(_at(day)), _at(d.isoformat())
            while t.isoformat() < end:
                a = t.isoformat(); t += dt.timedelta(minutes=30)
                self.st._conn.execute(
                    "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                    "imp_rate, imp_cost, standing_charge) VALUES (?,?,?,1,0,0.2,0,?)",
                    (a, t.isoformat(), "electricity_main", sc))
        self.st._conn.commit()

    def tearDown(self):
        engine._kraken_standing_schedule = self._sc
        super().tearDown()

    def _schedule(self, charge=50.0):
        p = [("2026-03-10T00:00:00", "2026-04-05T23:00:00", 46.0), ("2026-04-05T23:00:00", None, charge)]
        pub = RateSchedule([(a, b, v * 1.05) for a, b, v in p], p).with_vat([])
        engine._kraken_standing_schedule = engine._standing_by_agreement(pub, NEW)

    def _set(self, day, v):
        a, b = (x[:19] for x in local_date_to_utc_bounds(day, "Europe/London"))
        self.st.set_standing_charge(a, b, v)

    def _run(self):
        return asyncio.run(engine._put_standing_days_right())

    def _days(self):
        out = {}
        for s, v in self.st.get_standing_charges("2026-03-01T00:00:00", "2026-05-01T00:00:00"):
            out.setdefault(engine._local_date_of_utc(s, "Europe/London"), set()).add(round(v, 6))
        return {d: (v.pop() if len(v) == 1 else v) for d, v in out.items()}

    def test_the_old_tariffs_last_day(self):
        self._set("2026-04-10", 0.525)
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._days(), self.right)

    def test_the_new_tariffs_charge_from_before_the_account_joined_it(self):
        self._set("2026-04-10", 0.483)
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._days(), self.right)

    def test_a_first_half_hour_from_the_day_before(self):
        """v4's import by the UTC date: 1 April's first two half-hours held March's charge."""
        self.st.set_standing_charge("2026-03-31T23:00:00", "2026-04-01T00:00:00", 0.42)
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._days(), self.right)

    def test_the_clock_changes_two_days_on_one(self):
        self._set("2026-03-29", 0.84)
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._days(), self.right)

    def test_what_it_changed_is_kept(self):
        self._set("2026-04-10", 0.525)
        self._run()
        (r,) = json.loads(self.st.get_kraken_state("standing_corrected"))
        self.assertEqual((r["day"], r["stored"], r["tariff"]), ("2026-04-10", 0.525, 0.441))

    def test_once_for_a_schedule_and_again_when_the_prices_known_change(self):
        self._run()
        self._set("2026-04-10", 0.525)
        self.assertEqual(self._run(), 0)                       # the same schedule: not read again
        self._schedule(51.0)
        self.assertEqual(engine._kraken_standing_resolver("2026-04-10T12:00:00"), 0.441)
        self._set("2026-04-10", 0.5355)
        self.assertGreaterEqual(self._run(), 1)
        self.assertEqual(self._days()["2026-04-10"], 0.441)

    def test_a_charge_that_is_none_of_the_tariffs_is_left(self):
        for v in (0.30, 0.0):
            self._set("2026-04-03", v)
            self.st.set_kraken_state("standing_checked", "")
            self.assertEqual(self._run(), 0)
            self.assertEqual(self._days()["2026-04-03"], v)

    def test_nothing_without_the_agreements(self):
        self._set("2026-04-10", 0.525)
        engine._kraken_standing_schedule = RateSchedule([("2025-01-01T00:00:00", None, 42.0)])
        self.assertEqual(self._run(), 0)
        self.assertEqual(self._days()["2026-04-10"], 0.525)

    def test_the_poll_runs_it_after_the_rates_are_built(self):
        src = open(engine.__file__, encoding="utf-8").read()
        i = src.index("            await _put_standing_days_right()")
        self.assertIn("await _refresh_kraken_rate_schedules()", src[i - 900:i])


if __name__ == "__main__":
    unittest.main()
