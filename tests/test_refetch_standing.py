"""The re-fetch and a day's standing charge (1 Jan 2027). It compared kWh, export and the bill only, so a
day given another tariff's charge read as matching. Made-up prices."""
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import engine  # noqa: E402
from kraken_rates import RateSchedule  # noqa: E402
from test_range_refetch import _Harness, _Octopus  # noqa: E402

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "templates", "heatmap_module.html"),
            encoding="utf-8").read()
# 31 Aug and 1, 2 Sep 2026 as local days: the tariff changes at the start of 2 September
D31, D1, D2, D3 = ("2026-08-30T23:00:00", "2026-08-31T23:00:00", "2026-09-01T23:00:00", "2026-09-02T23:00:00")


class TheStandingCharge(_Harness):

    def setUp(self):
        super().setUp()
        self._sc = engine._kraken_standing_schedule
        s = RateSchedule([("2025-01-01T00:00:00", D2, 42.0), (D2, None, 52.5)])
        s.by_agreement = True
        engine._kraken_standing_schedule = s
        import datetime as dt
        t, self.charge = dt.datetime.fromisoformat(D31), {}
        while t.isoformat() < D3:
            a = t.isoformat(); t += dt.timedelta(minutes=30)
            sc = 0.42 if a < D1 else 0.525              # 1 Sep holds the new tariff's: the fault
            self.st._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                "imp_kwh_api, imp_rate, imp_cost, standing_charge) VALUES (?,?,?,1,0,0,0.2,0,?)",
                (a, t.isoformat(), "electricity_main", sc))
        self.st._conn.commit()

    def tearDown(self):
        engine._kraken_standing_schedule = self._sc
        super().tearDown()

    def _held(self, a, b):
        return sorted({v for _s, v in self.st.get_standing_charges(a, b)})

    def _ask(self, a=D31, b=D3, **k):
        return self._preview(_Octopus(kwh=0.0), a, b, **k)

    def _set(self, a, b, v):
        self.st._conn.execute("UPDATE blocks SET standing_charge=? WHERE block_start>=? AND block_start<?",
                              (v, a, b)); self.st._conn.commit()

    def test_the_wrong_day_is_listed_once_and_corrected_whole(self):
        st = self._ask()
        self.assertEqual(st["standing"], [{"day": "2026-09-01", "from": D1, "to": D2,
                                           "stored": 0.525, "tariff": 0.42}])
        self.assertEqual((st["summary"]["standing"], st["summary"]["differ"]), (1, 0))
        self.assertEqual(self._held(D1, D2), [0.525])                 # the preview writes nothing
        done = self._apply(st["token"])
        self.assertEqual(done["applied"]["standing"], 1, done)
        self.assertEqual([self._held(D31, D1), self._held(D1, D2), self._held(D2, D3)],
                         [[0.42], [0.42], [0.525]])
        self.assertEqual(self._ask()["standing"], [])

    def test_a_day_with_no_charge_is_given_its_own(self):
        self._set(D1, D2, 0.0)
        self.assertEqual(self._ask()["standing"][0]["stored"], 0.0)

    def test_imported_history_is_corrected_too(self):
        self.st._conn.execute("UPDATE blocks SET source='imported_api'"); self.st._conn.commit()
        self._apply(self._ask()["token"])
        self.assertEqual(self._held(D1, D2), [0.42])

    def test_GUARD_a_day_changed_since_the_preview_is_not_written(self):
        token = self._ask()["token"]
        self._set(D1, D2, 0.3)
        self.assertIn("changed since the preview", engine.refetch_apply_check(token))

    def test_a_day_that_runs_past_the_range_is_checked_too(self):
        """A long selection goes up in 31-day pieces, which a clock change puts off local midnight."""
        b = "2026-09-01T22:00:00"
        token = self._ask(D31, b)["token"]
        self._set(b, D2, 0.3)
        self.assertEqual(engine._refetch_standing(self.st, D31, b)[0]["to"], D2)
        self._set(D1, b, 0.3)
        self.assertIsNotNone(engine.refetch_apply_check(token))

    def test_GUARD_a_day_that_bills_right_is_left_alone(self):
        """The bill reads the day's first charged half-hour: zeros after it change nothing."""
        self._set(D1, D2, 0.0); self._set(D1, "2026-08-31T23:30:00", 0.42)
        self.assertEqual(self._ask().get("standing") or [], [])

    def test_GUARD_a_rounding_is_not_a_difference(self):
        self._set(D1, D2, 0.42004)
        self.assertEqual(self._ask().get("standing") or [], [])

    def test_GUARD_nothing_is_offered_where_the_agreements_are_not_known(self):
        engine._kraken_standing_schedule.by_agreement = False
        self.assertEqual(self._ask().get("standing") or [], [])

    def test_a_day_with_half_hours_missing_is_checked(self):
        """The heatmap asks for the half-hours a day holds, which can be a few."""
        a, b = "2026-09-01T10:00:00", "2026-09-01T14:00:00"
        self.st._conn.execute("DELETE FROM blocks WHERE block_start < ? OR block_start >= ?", (a, b))
        self.st._conn.commit()
        self.assertEqual([d["day"] for d in self._ask(a, b)["standing"]], ["2026-09-01"])

    def test_GUARD_a_half_hour_alone_does_not_change_its_day(self):
        self.assertEqual(self._ask(D1, "2026-08-31T23:30:00").get("standing") or [], [])


class TheDialog(unittest.TestCase):

    def test_a_day_is_shown_even_where_the_half_hours_match(self):
        self.assertIn("if (!sm.differ && !days.length)", PAGE)
        self.assertIn("totals.not_settled || totals.standing) reloadRange", PAGE)

    def test_the_table(self):
        i = PAGE.index("  function standingTable("); fn = PAGE[i:PAGE.index("\n  }\n", i) + 4]
        js = ("function esc(s){return s}" + fn + "console.log(standingTable([{day:'2026-09-01',stored:0.525,"
              "tariff:0.42},{day:'2026-09-02',stored:0,tariff:0.42}]));console.log('['+standingTable([])+']')")
        try:
            out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            self.skipTest("node is not installed")
        self.assertIn("<td>01/09/2026</td><td>£0.5250 → £0.4200</td>", out.stdout, out.stderr)
        self.assertIn("<td>02/09/2026</td><td>— → £0.4200</td>", out.stdout)
        self.assertIn("[]", out.stdout)




if __name__ == "__main__":
    unittest.main()
