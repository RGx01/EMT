"""The car's share on the charts: Octopus's split or the charger's meter (28 Nov 2026, the user).

A user compared EMT-Lite's car with EMT's day charts and found them apart in a few half-hours: where a
battery charged from the grid beside the car, Octopus's figure for the car and the battery's meter
together claimed more than the half-hour's import, and the charts cut the car to fit. That left the car
neither Octopus's figure nor the charger's (the charger's reading plus the house's last few Wh).

Now the Charts page chooses (`car`, car_first): on Octopus's split (the default) the car is Octopus's
figure and the battery is cut, in proportion, to what is left; on the charger's meter, the stored shares
as they are. The Billing day chart, Usage Stats by the day and by the half-hour, and the rate brackets
agree in both. The half-hour's import and £ never move.

One made-up half-hour at 5p/kWh: import 4.000 kWh; the charger read 1.900, the battery's grid charge
2.080, Direct import 0.020; Octopus's split gives the car 1.980 and the house 2.020.

Discriminating: every test fails on the parent (car_first is new; the parent showed the car at 1.920,
the battery at 2.080) but those labelled GUARD.
"""
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import usage_view as uv                           # noqa: E402
import billing_view as bv                         # noqa: E402
from block_store import BlockStore                # noqa: E402

CONFIG = {"meters": {
    "electricity_main": {"meta": {"billing_day": 1, "block_minutes": 30, "timezone": "UTC",
                                  "currency_symbol": "£", "currency_code": "GBP"},
                         "channels": {"import": {}, "export": {}}},
    "ev_charger": {"meta": {"sub_meter": True, "meter_type": "ev_charger", "device": "Charger",
                            "parent_meter": "electricity_main"},
                   "channels": {"import": {}}},
    "house_battery": {"meta": {"sub_meter": True, "meter_type": "battery", "device": "Battery",
                               "parent_meter": "electricity_main"},
                      "channels": {"import": {}}},
}}
A, B = "2026-08-01T00:00:00", "2026-08-02T00:00:00"
BS = "2026-08-01T01:00:00"
RATE = 0.05
MAIN, CHARGER, BATTERY, OCT_CAR = 4.0, 1.9, 2.08, 1.98


def _store(stated=True):
    st = BlockStore(":memory:")
    st.insert_config_period(CONFIG)
    cp = st.get_current_config_period_id()
    with st._conn:
        st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
            "VALUES (?, ?, 'electricity_main', ?, ?, ?, ?, 0, 0, 0)", (BS, BS, cp, MAIN, RATE, MAIN * RATE))
        st._replace_segments(BS, "electricity_main", [(OCT_CAR, RATE, None, "off_peak", "ev"),
                                                      (MAIN - OCT_CAR, RATE, None, "off_peak", "house")])
        for mid, k in (("ev_charger", CHARGER), ("house_battery", BATTERY)):
            st._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                "imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0)", (BS, BS, mid, cp, k, k, RATE, k * RATE))
    if stated:                                            # Octopus has split the half-hour (its breakdown)
        st.upsert_measured_breakdown(BS, home_kwh=MAIN - OCT_CAR, home_rate=RATE, ev_kwh=OCT_CAR,
                                     ev_rate=RATE)
    return st


def _views(car, stated=True):
    st = _store(stated)
    cfg = st.config_from_db(st.get_current_config_period_id())
    day = bv.day_billing(st, cfg, "UTC", A, B, car)["days"][0]["chart"]["meters"]
    i = 2                                                     # 01:00
    chart = {m: (round(v["y"][i], 4), round(v["cost"][i], 4)) for m, v in day.items()
             if not m.endswith("_export")}
    us_day = {m: (round(v["imp_kwh"], 4), round(v["imp_cost"], 4))
              for m, v in uv.day_stats(st, cfg, "UTC", A, B, car)["rows"][0]["meters"].items()}
    hh = next(r for r in uv.slot_stats(st, cfg, "UTC", A, B, car)["rows"] if r["slot"] == BS)["meters"]
    us_hh = {m: (round(v["imp_kwh"], 4), round(v["imp_cost"], 4)) for m, v in hh.items()}
    br = uv.day_brackets(st, "UTC", A, B, car)["rows"][0]["b"]
    brackets = {m: round(sum(v[0] for v in nb.values()), 4) for m, nb in br.items()}
    return chart, us_day, us_hh, brackets


class TheFold(unittest.TestCase):

    def test_octopus_first_cuts_the_battery(self):
        import car_first as cf
        d, c, o = cf.fold((0.02, 0.001), (1.9, 0.095), {"bat": (2.08, 0.104)}, (1.98, 0.099))
        self.assertEqual(round(c[0], 4), 1.98)
        self.assertEqual(round(o["bat"][0], 4), 2.02)          # 4.0 − 1.98, the battery's 2.08 cut
        self.assertEqual(round(d[0], 4), 0.0)
        self.assertAlmostEqual(d[0] + c[0] + o["bat"][0], 4.0, places=9)
        self.assertAlmostEqual(d[1] + c[1] + o["bat"][1], 0.2, places=9)

    def test_GUARD_room_in_direct_moves_only_direct(self):
        import car_first as cf
        d, c, o = cf.fold((0.5, 0.025), (1.9, 0.095), {"bat": (1.6, 0.08)}, (1.98, 0.099))
        self.assertEqual((round(d[0], 4), round(c[0], 4), o["bat"]), (0.42, 1.98, (1.6, 0.08)))

    def test_GUARD_the_choice(self):
        import car_first as cf
        self.assertEqual([cf.mode(x) for x in (None, "", "octopus", "meter", "METER", "x")],
                         ["octopus", "octopus", "octopus", "meter", "meter", "octopus"])


class OctopusSplit(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.chart, cls.day, cls.hh, cls.br = _views("octopus")

    def test_the_day_chart(self):
        self.assertEqual(self.chart["ev_charger"], (1.98, 0.099))
        self.assertEqual(self.chart["house_battery"], (2.02, 0.101))
        self.assertEqual(self.chart["electricity_main"], (0.0, 0.0))

    def test_usage_stats_agree(self):
        for got in (self.day, self.hh):
            with self.subTest(got=got):
                self.assertEqual(got["ev_charger"], (1.98, 0.099))
                self.assertEqual(got["house_battery"], (2.02, 0.101))
                self.assertEqual(got["electricity_main"][0], 0.0)

    def test_the_brackets_agree(self):
        self.assertEqual((self.br["ev_charger"], self.br["house_battery"]), (1.98, 2.02))
        self.assertNotIn("electricity_main", self.br)


class TheOverview(unittest.TestCase):
    """The Overview card has no switch: it shows the car as the switch on does, the battery cut to
    what the car leaves, so its rows add up to its Total Import (28 Nov 2026; the battery kept its
    2.08 beside Octopus's 1.98, 0.06 kWh over the meter). Fails on the parent."""

    def _live(self, stated):
        st = _store(stated)
        return st.get_day_live_rollups(A, B, "UTC", "ev_charger")

    def test_the_battery_is_cut(self):
        live = self._live(True)
        day = A[:10]
        self.assertEqual((round(live["ev"][day]["kwh"], 4), round(live["ev"][day]["cost"], 4)), (1.98, 0.099))
        bat = live["meters"][day]["house_battery"]
        self.assertEqual((round(bat["grid_kwh"], 4), round(bat["imp_cost"], 4)), (2.02, 0.101))
        self.assertEqual(round(live["direct"][day]["kwh"], 4), 0.0)
        self.assertEqual(live["meters"][day]["electricity_main"]["grid_kwh"], MAIN)

    def test_GUARD_before_octopus_splits_the_charger_stands(self):
        live = self._live(False)
        day = A[:10]
        self.assertEqual(round(live["ev"][day]["kwh"], 4), CHARGER)
        self.assertEqual(round(live["meters"][day]["house_battery"]["grid_kwh"], 4), BATTERY)
        self.assertEqual(round(live["direct"][day]["kwh"], 4), 0.02)


class ChargersMeter(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.chart, cls.day, cls.hh, cls.br = _views("meter")

    def test_the_meters_as_stored(self):
        _as_stored(self)


class NotYetSplit(unittest.TestCase):
    """Today's half-hours: the EV segments are EMT's dispatch estimate until Octopus splits them,
    so Octopus's split shows the charger's reading, as the charger's meter does (28 Nov 2026, the
    user: the choice moved today's figures). Fails on the parent: the estimate was folded in."""

    @classmethod
    def setUpClass(cls):
        cls.chart, cls.day, cls.hh, cls.br = _views("octopus", stated=False)

    def test_the_charger_stands(self):
        _as_stored(self)


def _as_stored(self):
    for got in (self.chart, self.day, self.hh):
        with self.subTest(got=got):
            self.assertEqual(got["ev_charger"], (1.9, 0.095))
            self.assertEqual(got["house_battery"], (2.08, 0.104))
            self.assertEqual(got["electricity_main"], (0.02, 0.001))
    self.assertEqual((self.br["ev_charger"], self.br["house_battery"], self.br["electricity_main"]),
                     (1.9, 2.08, 0.02))


if __name__ == "__main__":
    unittest.main()
