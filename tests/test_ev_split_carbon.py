"""
The EV split carries its carbon (9 Dec 2026, the user): on an account with no EV meter, Usage Stats carves the car
from Direct import — its kWh and £ — and in CO₂ the car had none (`carbon_g: None`) while Direct kept it all. The
car's grams are now its kWh at the half-hour's import intensity, moved from Direct as its kWh are; the row's
totals do not move. The same for a charger account's half-hours the charger has no row for (`_place_split_car`).

One half-hour, 10 kWh imported at 200 g/kWh (2,000 g), 4 kWh of it the car's (an EV segment): the car 800 g,
Direct 1,200 g.

Discriminating: the car's carbon was None on the parent, and Direct 2,000 g (three tests); two are guards.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_server as TS                         # noqa: E402  (stubs; server)
import usage_view as uv                          # noqa: E402

RATE, G = 0.30, 200.0
DAY = ("2025-06-01T00:00:00", "2025-06-02T00:00:00")
SLOT = "2025-06-01T02:00:00"
MAIN = {"meta": {"billing_day": 1, "block_minutes": 30, "timezone": "UTC",
                 "currency_symbol": "£", "currency_code": "GBP"},
        "channels": {"import": {}, "export": {}}}
CHARGER = {"meta": {"sub_meter": True, "meter_type": "ev_charger", "parent_meter": "electricity_main",
                    "device": "EV"}, "channels": {"import": {}}}


def _store(charger=False, carbon=True):
    st = TS.BlockStore(":memory:")
    cfg = {"meters": {"electricity_main": MAIN}}
    if charger:
        cfg["meters"]["ev_charger"] = CHARGER
    st.insert_config_period(cfg)
    cp = st.get_current_config_period_id()
    with st._conn:
        st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge, carbon_g) "
            "VALUES (?, ?, 'electricity_main', ?, 10.0, 10.0, ?, ?, 0, 0, 0, ?)",
            (SLOT, SLOT, cp, RATE, 10.0 * RATE, 10.0 * G if carbon else None))
        for seq, (k, attr) in enumerate([(4.0, "ev"), (6.0, "house")]):
            st._conn.execute(
                "INSERT INTO block_segments (block_start, meter_id, channel, seq, kwh, inc_rate, "
                "exc_rate, band, attribution) VALUES (?, 'electricity_main', 'import', ?, ?, ?, ?, "
                "'off_peak', ?)", (SLOT, seq, k, RATE, round(RATE / 1.05, 6), attr))
    if not charger:                               # the car of an account with no EV meter: a completed dispatch
        st.record_dispatch_history(SLOT, "completed", provider="Myenergi", source="unknown", energy_kwh=-4.0)
        st._conn.commit()
    return st, st.config_from_db(cp)


class NoEvMeter(unittest.TestCase):

    def _meters(self, carbon=True, slots=False):
        st, cfg = _store(carbon=carbon)
        if slots:
            rows = uv.slot_stats(st, cfg, "UTC", *DAY)["rows"]
            return next(r["meters"] for r in rows if r["meters"].get("ev_dispatch"))
        return uv.day_stats(st, cfg, "UTC", *DAY)["rows"][0]["meters"]

    def test_the_car_takes_its_grams_from_direct(self):
        m = self._meters()
        self.assertAlmostEqual(m["ev_dispatch"]["imp_kwh"], 4.0, places=4)
        self.assertAlmostEqual(m["ev_dispatch"]["carbon_g"], 4.0 * G, places=3)
        self.assertAlmostEqual(m["electricity_main"]["carbon_g"], 6.0 * G, places=3)

    def test_the_import_total_does_not_move(self):
        """GUARD: the gross import carbon (the CO₂ Import column) stays the meter's."""
        m = self._meters()
        self.assertAlmostEqual(m["electricity_main"]["carbon_g_imp"], 10.0 * G, places=3)

    def test_the_half_hours_too(self):
        m = self._meters(slots=True)
        self.assertAlmostEqual(m["ev_dispatch"]["carbon_g"], 4.0 * G, places=3)
        self.assertAlmostEqual(m["electricity_main"]["carbon_g"], 6.0 * G, places=3)

    def test_no_carbon_held_is_none_still(self):
        """GUARD: a half-hour with no carbon gives the car none, as before."""
        m = self._meters(carbon=False)
        self.assertIsNone(m["ev_dispatch"]["carbon_g"])


class AChargerWithNoRow(unittest.TestCase):
    """A charger account's half-hour the charger has no row for: the car is the main's EV split (§7)."""

    def test_the_car_takes_its_grams_from_direct(self):
        st, cfg = _store(charger=True)
        m = uv.day_stats(st, cfg, "UTC", *DAY)["rows"][0]["meters"]
        self.assertAlmostEqual(m["ev_charger"]["imp_kwh"], 4.0, places=4)
        self.assertAlmostEqual(m["ev_charger"]["carbon_g"], 4.0 * G, places=3)
        self.assertAlmostEqual(m["electricity_main"]["carbon_g"], 6.0 * G, places=3)
