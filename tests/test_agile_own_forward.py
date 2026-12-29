"""
An Agile direction's own prices, forward (12 Dec 2026).

The Overview's Agile card reads an Agile account's own rate schedule, which only the six-hourly poll
rebuilds. Octopus publishes tomorrow's prices about 4pm, so the card could miss them until nearly
10pm: a support file showed the export schedule ending at 23:00 today at 5pm, the poll's next due at
8:43pm, while the 16:30 public Agile ask had fetched tomorrow's import prices (the account is not on
Agile import) and asked nothing for Agile Outgoing, the direction the account *is* on.

Now the same ask fetches an own direction's tariff from where its prices stop to `target_through`,
keeps them in the record's `own`, and `agile_prices` shows them past the schedule's end. Display
only: the schedule that prices half-hours is not touched. And the card's footer, after 4pm, says
tomorrow's are not in yet rather than "from about 4pm".

Discriminating: every test fails on the parent tree except the three labelled GUARD.
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import agile_public as A                         # noqa: E402
from kraken_rates import RateSchedule           # noqa: E402

LON = ZoneInfo("Europe/London")
OUT_TC = "E-1R-AGILE-OUTGOING-19-05-13-C"


class TheRules(unittest.TestCase):

    def test_an_own_direction_short_is_due(self):
        now_l = datetime(2026, 12, 12, 17, 0, tzinfo=LON)
        now_u = now_l.astimezone(timezone.utc).replace(tzinfo=None)
        self.assertTrue(A.due({}, now_u, now_l, LON, [], {"export": datetime(2026, 12, 12, 23, 0)}))
        self.assertFalse(A.due({}, now_u, now_l, LON, [], {"export": datetime(2026, 12, 13, 23, 0)}))
        # paced like the public ones: asked for it 30 minutes ago, not again
        rec = {"asked": (now_u - timedelta(minutes=30)).isoformat(), "asked_for": [A.own_name("export")]}
        self.assertFalse(A.due(rec, now_u, now_l, LON, [], {"export": datetime(2026, 12, 12, 23, 0)}))

    def test_own_prices_laid_over_the_old_dropped(self):
        sch = RateSchedule([("2026-12-12T23:00:00", "2026-12-12T23:30:00", 14.5),
                            ("2026-12-12T23:30:00", "2026-12-13T00:00:00", 13.25)])
        kept = [["2026-12-10T12:00:00", 9.0], ["2026-12-12T23:00:00", 1.0]]
        got = A.own_prices(kept, sch, datetime(2026, 12, 12, 23, 0), datetime(2026, 12, 13, 1, 0),
                           datetime(2026, 12, 12, 17, 0))
        self.assertEqual(got, [["2026-12-12T23:00:00", 14.5], ["2026-12-12T23:30:00", 13.25]])

    def test_a_schedule_says_where_it_ends(self):
        self.assertEqual(RateSchedule([("2026-12-12T22:30:00", "2026-12-12T23:00:00", 1.0),
                                       ("2026-12-12T22:00:00", "2026-12-12T22:30:00", 2.0)]).end(),
                         "2026-12-12T23:00:00")
        self.assertIsNone(RateSchedule([("2026-12-12T22:30:00", None, 1.0)]).end())
        self.assertIsNone(RateSchedule([]).end())


class _Octopus:
    def __init__(self):
        self.products_asked = 0
        self.rates_asked = []

    async def get_products(self):
        self.products_asked += 1
        return [{"code": "AGILE-24-10-01", "available_from": "2024-10-01T00:00:00Z", "available_to": None},
                {"code": "AGILE-OUTGOING-19-05-13", "available_from": "2019-05-13T00:00:00Z", "available_to": None}]

    async def get_unit_rates(self, product, tariff, period_from=None, period_to=None, **kw):
        self.rates_asked.append((product, tariff, period_from, period_to))
        t = datetime.fromisoformat(period_from[:19])
        out = []
        while t.isoformat() + "Z" < period_to:
            out.append({"valid_from": t.isoformat() + "Z", "valid_to": (t + timedelta(minutes=30)).isoformat() + "Z",
                        "value_inc_vat": 21.5, "value_exc_vat": 21.5})
            t += timedelta(minutes=30)
        return out


class TheFetch(unittest.TestCase):

    def setUp(self):
        import engine
        from block_store import BlockStore
        self.engine = engine
        self.st = BlockStore(":memory:")
        self.st._conn.execute("INSERT OR IGNORE INTO config_periods (id, effective_from, billing_day, block_minutes, "
                              "timezone) VALUES (1,'2020-01-01T00:00:00',1,30,'Europe/London')")
        self.st._conn.commit()
        self.oct = _Octopus()
        self.disc = {"import": {"tariff_code": "E-1R-IOG-SMB-FIX-12M-26-03-17-C"},
                     "export": {"tariff_code": OUT_TC, "product_code": "AGILE-OUTGOING-19-05-13"}}
        # the schedule ends at the last 23:00, local: short whenever the test runs, and inside the day `OWN_KEEP` keeps
        today = (datetime.now(LON) + timedelta(hours=1)).date()
        self.end = datetime(today.year, today.month, today.day, 23, 0, tzinfo=LON) - timedelta(days=1)
        self.end = self.end.astimezone(timezone.utc).replace(tzinfo=None)
        t, periods = self.end - timedelta(hours=30), []
        while t < self.end:
            periods.append((t.isoformat(), (t + timedelta(minutes=30)).isoformat(), 12.0))
            t += timedelta(minutes=30)
        self.sched = {"export": RateSchedule(periods)}
        self.p = [mock.patch.object(engine, "_store", self.st), mock.patch.object(engine, "_reader", lambda: self.st),
                  mock.patch.object(engine, "_kraken_client", self.oct), mock.patch.object(engine, "_kraken_discovery", self.disc),
                  mock.patch.object(engine, "_kraken_rate_schedules", self.sched)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.st.close()

    def test_due_for_the_direction_the_account_is_on_agile_for(self):
        self.assertEqual(self.engine._agile_own_through({}), {"export": self.end})
        self.assertTrue(self.engine._agile_public_due())

    def test_its_own_tariff_asked_from_where_its_schedule_ends(self):
        rec = asyncio.run(self.engine._fetch_agile_public())
        own = [r for r in self.oct.rates_asked if r[1] == OUT_TC]
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0][2], self.end.isoformat() + "Z")
        self.assertEqual(rec["own"]["export"]["tariff"], OUT_TC)
        self.assertEqual(rec["own"]["export"]["prices"][0], [self.end.isoformat(), 21.5])
        self.assertIn("own-export", rec["asked_for"])
        # the public ask is for import only: the account is on Agile Outgoing itself
        self.assertEqual([r[1] for r in self.oct.rates_asked if r[1] != OUT_TC], ["E-1R-AGILE-24-10-01-C"])

    def test_then_the_card_shows_them_past_the_schedule(self):
        asyncio.run(self.engine._fetch_agile_public())
        prices = dict(map(tuple, self.engine.agile_prices()["export"]["prices"]))
        self.assertEqual(prices.get((self.end - timedelta(minutes=30)).isoformat()), 12.0)    # the schedule's
        self.assertEqual(prices.get(self.end.isoformat()), 21.5)                              # then the ask's
        self.assertFalse(self.engine._agile_public_due())

    def test_the_schedule_is_not_touched(self):
        """GUARD: display only — passes on the parent tree, which fetched nothing for it."""
        asyncio.run(self.engine._fetch_agile_public())
        self.assertIsNone(self.sched["export"].resolve(self.end.isoformat()))

    def test_a_schedule_already_through_tomorrow_asks_nothing_of_its_own(self):
        """GUARD: passes on the parent tree too, which never asked for an own direction."""
        far = self.end + timedelta(days=3)
        self.sched["export"] = RateSchedule([(self.end.isoformat(), far.isoformat(), 12.0)])
        asyncio.run(self.engine._fetch_agile_public())
        self.assertEqual([r for r in self.oct.rates_asked if r[1] == OUT_TC], [])


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TheFooter(unittest.TestCase):

    PAGE = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()

    def _status(self, last, now):
        def fn(n):
            i = self.PAGE.index("function " + n + "(")
            depth, j = 0, self.PAGE.index("{", i)
            while True:
                depth += {"{": 1, "}": -1}.get(self.PAGE[j], 0)
                if self.PAGE[j] == "}" and depth == 0:
                    return self.PAGE[i:j + 1]
                j += 1
        js = "\n".join(fn(n) for n in ("_agileMs", "_agileHHMM", "_agileStatus")) \
            + "\nconsole.log(JSON.stringify(_agileStatus([['%s', 1]], _agileMs('%s'))));" % (last, now)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(js)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30,
                               env=dict(os.environ, TZ="Europe/London"))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_after_4pm_it_says_tomorrows_are_not_in_yet(self):
        self.assertEqual(self._status("2026-12-12T22:30:00", "2026-12-12T17:09:00"),
                         "Published to 23:00 · tomorrow’s not in yet")

    def test_before_4pm_when_they_come(self):
        """GUARD: as the parent tree said it."""
        self.assertEqual(self._status("2026-12-12T22:30:00", "2026-12-12T09:00:00"),
                         "Published to 23:00 · tomorrow’s from about 4pm")


if __name__ == "__main__":
    unittest.main()
