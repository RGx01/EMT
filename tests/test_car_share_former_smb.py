"""An account that was on IOG-SMB and has moved on gets Octopus's view for that era only (29 Nov 2026, the
user; the car's share stored design §3.1).

settle() writes Octopus's view of the devices where Octopus has split the half-hour: its breakdown is
held, and the agreement live AT THAT HALF-HOUR is IOG-SMB (`split_at`, through `_agreement_era`). Every
other test of the stored car share stands `split_at` in with a fixed answer; this one gives the engine a
real agreement list and leaves `split_at`, `tariff_kind_at` and `capped_at` as they are, so a regression
that judged a past half-hour by today's tariff fails here.

One account, three eras, a half-hour in each with an EV charger, a battery and Octopus's breakdown held:
IOG-SMB (Octopus splits it), then Intelligent without the device split, then Agile.

GUARD: today's code already judges each half-hour by its own agreement; the test pins it.
"""
import os
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import engine                                     # noqa: E402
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
SMB, INTELLI, AGILE = "2026-09-01T01:00:00", "2026-10-01T01:00:00", "2026-11-01T01:00:00"
AGREEMENTS = {"import": {
    "tariff_code": "E-1R-AGILE-24-10-01-B",
    "agreements": [
        {"tariff_code": "E-1R-IOG-SMB-FIX-12M-26-03-17-B", "valid_from": "2026-08-25T23:00:00Z",
         "valid_to": "2026-09-15T00:00:00Z"},
        {"tariff_code": "E-1R-INTELLI-VAR-24-10-29-B", "valid_from": "2026-09-15T00:00:00Z",
         "valid_to": "2026-10-15T00:00:00Z"},
        {"tariff_code": "E-1R-AGILE-24-10-01-B", "valid_from": "2026-10-15T00:00:00Z", "valid_to": None},
    ]}}
RATE = 0.05
MAIN, CHARGER, BATTERY, OCT_CAR = 4.0, 1.9, 2.08, 1.98


class _Sched:
    def is_empty(self): return False
    def day_rate_bounds(self, ts): return (RATE * 100, 30.0)
    def resolve(self, ts): return RATE * 100
    def is_off_peak(self, ts): return True


def _store():
    st = BlockStore(":memory:")
    st.insert_config_period(CONFIG)
    cp = st.get_current_config_period_id()
    with st._conn:
        for bs in (SMB, INTELLI, AGILE):
            st._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                "imp_kwh_api, imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
                "VALUES (?, ?, 'electricity_main', ?, ?, ?, ?, ?, 0, 0, 0)",
                (bs, bs, cp, MAIN, MAIN, RATE, MAIN * RATE))
            for mid, k in (("ev_charger", CHARGER), ("house_battery", BATTERY)):
                st._conn.execute(
                    "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                    "imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0)", (bs, bs, mid, cp, k, k, RATE, k * RATE))
    for bs in (SMB, INTELLI, AGILE):              # Octopus's breakdown held in every era
        st.upsert_measured_cost(bs, mpan="M", cost_incl=MAIN * RATE, label="OFF_PEAK", kwh=MAIN)
        st.upsert_measured_breakdown(bs, mpan="M", home_kwh=MAIN - OCT_CAR, home_rate=RATE,
                                     ev_kwh=OCT_CAR, ev_rate=RATE)
    return st


class FormerSMB(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        p = [mock.patch.object(engine, "_kraken_rate_schedules", {"import": _Sched()}),
             mock.patch.object(engine, "_stored_agreements", AGREEMENTS),
             mock.patch.object(engine, "_agreement_priced_ok", lambda bs: True)]
        for x in p:
            x.start()
        try:
            # the real lookups, read from the agreements above — nothing stands in for them
            cls.kinds = {bs: (engine.tariff_kind_at(bs), engine.split_at(bs)) for bs in (SMB, INTELLI, AGILE)}
            cls.st = _store()
            for bs in (SMB, INTELLI, AGILE):
                engine.settle_half_hour(cls.st, bs)
        finally:
            for x in p:
                x.stop()

    def _oct(self, bs):
        return {r[0]: (None if r[1] is None else round(r[1], 4)) for r in self.st._conn.execute(
            "SELECT meter_id, imp_kwh_grid_oct FROM blocks WHERE block_start = ? AND meter_id != "
            "'electricity_main'", (bs,))}

    def test_GUARD_each_half_hour_is_judged_by_its_own_agreement(self):
        self.assertEqual(self.kinds, {SMB: ("intelligent", True), INTELLI: ("intelligent", False),
                                      AGILE: ("published", False)})

    def test_GUARD_octopus_view_in_the_smb_era(self):
        self.assertEqual(self._oct(SMB), {"ev_charger": 1.98, "house_battery": 2.02})

    def test_GUARD_none_after_it(self):
        for bs in (INTELLI, AGILE):
            with self.subTest(bs=bs):
                self.assertEqual(self._oct(bs), {"ev_charger": None, "house_battery": None})


if __name__ == "__main__":
    unittest.main()
