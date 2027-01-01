"""
C acceptance 7 — billing totals reconcile with v4 to the penny.

`.build/reconcile_v4.py` runs the real check: v4.5.16's own `compute_period_net`
(the Billing card), loaded from a v4 checkout, against v5's surfaces on a real
database. v4 rounded each day to the penny; since 1 Jan 2027 v5 rounds a period once,
so the tool takes v5's figures a day at a time, v4's way.

The suite cannot hold a real database or a v4 checkout, so it pins the PROPERTY on
synthetic data: the net over local-day rollups equals compute_period_net, in a
BST month and across a clock change, and each is rounded once.
"""
import ast
import os
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, ".build"))

import billing                                  # noqa: E402
from block_store import BlockStore              # noqa: E402

TZ = "Europe/London"


def _store(days, start="2026-10-10T23:00:00", seed=7):
    """A main meter with random half-hourly costs over `days` local days, the same
    daily standing charge on every block, and some export."""
    st = BlockStore(os.path.join(tempfile.mkdtemp(), "blocks.db"))
    st._conn.execute("PRAGMA foreign_keys=OFF")
    st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, "
                     "block_minutes, timezone) VALUES (1, '2020-01-01T00:00:00', 1, 30, ?)", (TZ,))
    st._conn.execute("INSERT INTO meters (meter_id, config_period_id, is_sub_meter) "
                     "VALUES ('electricity_main', 1, 0), ('ev_charger', 1, 1)")
    rnd = random.Random(seed)
    t = datetime.fromisoformat(start)
    for i in range(days * 48 + 2):                 # +2 covers the 25-hour day
        bs = (t + timedelta(minutes=30 * i)).isoformat()
        st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_cost, exp_kwh, exp_cost, standing_charge) VALUES (?,?,'electricity_main',1,"
            "?,?,?,?,?)", (bs, bs, 1.0, round(rnd.uniform(0, 0.4), 6), 0.2,
                           round(rnd.uniform(0, 0.03), 6), 0.6123))
        # a device on the same slot: attributes supply, never adds to the bill
        st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_cost) VALUES (?,?,'ev_charger',1,?,?)", (bs, bs, 0.5, round(rnd.uniform(0, 0.2), 6)))
    st._conn.commit()
    return st


class TheDayRuleIsTheBill(unittest.TestCase):

    def _check(self, st, s, e):
        want = round(st.compute_period_net(s, e, TZ), 2)
        got = billing.bill_net_from_day_rollups(st.get_day_rollups(s, e, TZ))
        self.assertEqual(round(got * 100), round(want * 100))

    def test_across_the_clocks_back_day(self):
        """25 Oct 2026: a 25-hour local day, three weeks either side."""
        st = _store(30)
        self._check(st, "2026-10-10T23:00:00", "2026-11-09T00:00:00")

    def test_over_many_random_periods(self):
        st = _store(60, seed=11)
        base = datetime(2026, 10, 10, 23, 0)
        rnd = random.Random(3)
        for _ in range(25):
            a = base + timedelta(days=rnd.randint(0, 40))
            b = a + timedelta(days=rnd.randint(1, 19))
            self._check(st, a.isoformat(), b.isoformat())

    def test_a_period_is_rounded_once(self):
        """1 Jan 2027, the user: a supplier's bill is rounded once. Each day rounded to the penny first put a bill up
        to 3p off; both totals did."""
        st = _store(60, seed=11)
        base = datetime(2026, 10, 10, 23, 0)
        rnd = random.Random(3)
        differs = 0
        for _ in range(25):
            a = base + timedelta(days=rnd.randint(0, 40))
            b = (a + timedelta(days=rnd.randint(1, 19))).isoformat()
            a = a.isoformat()
            rows = [r for r in st.get_day_rollups(a, b, TZ) if r["meter_id"] == "electricity_main"]
            nets = [r["imp_cost"] + r["standing_charge"] - r["exp_cost"] for r in rows]
            self.assertAlmostEqual(st.compute_period_net(a, b, TZ), sum(nets), delta=0.00501)
            self.assertAlmostEqual(billing.bill_net_from_day_rollups(rows), sum(nets), delta=0.00501)
            differs += round(sum(nets) * 100) != round(sum(round(n, 2) for n in nets) * 100)
        self.assertGreater(differs, 10)          # the fixture does tell the two rules apart

    def test_a_standing_charge_is_not_rounded_by_the_day(self):
        """£0.12345 a day is £0.1235 to four places: 1.5p over 300 days, always the same way."""
        st = _store(300)
        st._conn.execute("UPDATE blocks SET imp_cost = 0, exp_cost = 0, standing_charge = 0.12345 "
                         "WHERE meter_id = 'electricity_main'")
        st._conn.commit()
        s, e = "2026-10-10T23:00:00", "2027-08-05T23:00:00"           # 299 local days
        rows = st.get_day_rollups(s, e, TZ)
        self.assertEqual(len([r for r in rows if r["meter_id"] == "electricity_main"]), 299)
        self.assertEqual(st.compute_period_net(s, e, TZ), 36.91)      # 299 × 0.12345 = 36.9116; to 4 dp, 36.93
        self.assertEqual(billing.bill_net_from_day_rollups(rows), 36.91)

    def test_what_is_added_is_rounded_with_it(self):
        """The Agile adjustment on a period's label: one rounding for both."""
        rows = [{"meter_id": "electricity_main", "imp_cost": 1.004, "exp_cost": 0, "standing_charge": 0}]
        self.assertEqual(billing.bill_net_from_day_rollups(rows), 1.0)
        self.assertEqual(billing.bill_net_from_day_rollups(rows, 0.004), 1.01)


class TheRouteUsesTheDayRule(unittest.TestCase):

    def test_period_net_cost_comes_from_the_day_rule(self):
        """One derivation for the period's net and for what a client makes of its days."""
        tree = ast.parse(open(os.path.join(_ROOT, "web", "server.py"), encoding="utf-8").read())
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_usage_facet")
        src = ast.unparse(fn)
        self.assertIn("out['net_cost'] = bill_net_from_day_rollups(", src)
        self.assertIn("store.get_day_rollups(utc_start, utc_end, tz_name)", src)


class TheTool(unittest.TestCase):
    """GUARD: the reconciliation tool runs end to end, against a stand-in with v4's rule, so this
    proves the plumbing, not agreement with v4."""

    def test_it_runs_and_prints_no_money_by_default(self):
        import reconcile_v4
        st = _store(35)
        path = st._path
        st._conn.close()
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "block_store.py"), "w") as f:
            f.write(_V4_STANDIN % 0.0)
        report, ok = reconcile_v4.run(d, path)
        self.assertTrue(ok, report)
        self.assertIn("verdict: PASS", report)
        self.assertNotRegex(report, r"v4 \d+\.\d\d")


# A stand-in for a v4 checkout: v5's store with v4.5.16's import rule, which rebuilds a
# day's import as round(direct, 4) + Σ round(sub, 4), direct clamped at zero. BREAK adds
# a penny a day, a difference that rule does not explain.
_V4_STANDIN = """
import sys
from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import block_store as _v5
BREAK = %r


class BlockStore(_v5.BlockStore):
    def compute_period_net(self, utc_s, utc_e, tz_name, finalised_only=False):
        tz = ZoneInfo(tz_name)
        main = defaultdict(float); exp = defaultdict(float); sc = {}; first = {}
        subs = defaultdict(lambda: defaultdict(float))
        for bs, ic, ec, s, sub, mid in self._conn.execute(
                "SELECT b.block_start, b.imp_cost, b.exp_cost, b.standing_charge, "
                "m.is_sub_meter, m.meter_id FROM blocks b JOIN meters m "
                "ON m.meter_id = b.meter_id AND m.config_period_id = b.config_period_id "
                "WHERE b.block_start >= ? AND b.block_start < ?", (utc_s, utc_e)):
            d = datetime.fromisoformat(bs).replace(tzinfo=timezone.utc).astimezone(tz).date()
            if sub:
                subs[d][mid] += float(ic or 0)
                continue
            main[d] += float(ic or 0)
            exp[d] += float(ec or 0)
            s = float(s or 0)
            if s > 0 and (d not in first or bs < first[d]):
                first[d], sc[d] = bs, s
        nets = []
        for d in sorted(main):
            raw = list(subs[d].values())
            dm = main[d] - sum(raw)
            direct = round(dm if main[d] < 0 else max(0.0, dm), 4)
            imp = round(direct + sum(round(v, 4) for v in raw), 4)
            nets.append(round(imp + round(sc.get(d, 0.0), 4) - round(exp[d], 4), 2) + BREAK)
        return round(sum(nets), 2)
"""

# 12 Oct 2026 (local): costs at which rounding each sub-meter on its own tips the day's
# total across a half-penny — v5 rounds 1.2048..., v4 rebuilds 1.2049..., 1.20 vs 1.21.
_FLIP = {"electricity_main": 1.204875, "ev_charger": 0.1000655, "house_battery": 0.2000565}


def _flip_store():
    st = BlockStore(os.path.join(tempfile.mkdtemp(), "blocks.db"))
    st._conn.execute("PRAGMA foreign_keys=OFF")
    st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, "
                     "block_minutes, timezone) VALUES (1, '2020-01-01T00:00:00', 1, 30, ?)", (TZ,))
    st._conn.execute("INSERT INTO meters (meter_id, config_period_id, is_sub_meter) VALUES "
                     "('electricity_main', 1, 0), ('ev_charger', 1, 1), ('house_battery', 1, 1)")
    for mid, cost in _FLIP.items():
        st._conn.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                         "imp_kwh, imp_cost) VALUES ('2026-10-12T09:00:00', '2026-10-12T09:00:00', "
                         "?, 1, 1.0, ?)", (mid, cost))
    st._conn.commit()
    path = st._path
    st._conn.close()
    return path


class TheToolExplainsSubMeterRounding(unittest.TestCase):
    """3 Oct 2026: on a production-like database the tool failed 6 of 81 periods by 1p.
    Each was one day where v4's sub-meter rebuild rounded across a half-penny and v5's
    main-meter rule did not; the tool now explains such a period instead of failing it."""

    def _v4(self, brk=0.0):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "block_store.py"), "w") as f:
            f.write(_V4_STANDIN % brk)
        return d

    def test_the_fixture_flips_a_penny(self):
        """GUARD on the fixture: v4's rule and v5's really are a penny apart here."""
        import reconcile_v4
        v4 = reconcile_v4._load(os.path.join(self._v4(), "block_store.py"), "v4_standin_a")
        s, e = "2026-10-11T23:00:00", "2026-10-12T23:00:00"
        a = round(v4.BlockStore(_flip_store()).compute_period_net(s, e, TZ) * 100)
        b = round(BlockStore(_flip_store()).compute_period_net(s, e, TZ) * 100)
        self.assertEqual(a - b, 1)

    def test_a_sub_meter_rounding_difference_passes_as_explained(self):
        """Fails on the parent tree, which reported FAIL here."""
        import reconcile_v4
        report, ok = reconcile_v4.run(self._v4(), _flip_store())
        self.assertTrue(ok, report)
        self.assertIn("explained: v4 rebuilds the import from sub-meters", report)
        self.assertIn("0 of ", report)
        self.assertRegex(report, r"; [1-9]\d* by v4's sub-meter rebuild")

    def test_any_other_difference_still_fails(self):
        """GUARD: a penny the rebuild does not explain fails, as it always did."""
        import reconcile_v4
        report, ok = reconcile_v4.run(self._v4(brk=0.01), _flip_store())
        self.assertFalse(ok, report)
        self.assertIn("verdict: FAIL", report)


if __name__ == "__main__":
    unittest.main()
