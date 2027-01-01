"""The standing charge by agreement (1 Jan 2027, found beside EMT-Lite).

A tariff is on sale before an account joins it. The settlement re-run checked a half-hour's standing
charge against the running tariff's published one alone, so the last days of the old tariff, settling a
day or two after a switch, took the new tariff's charge. Made-up prices."""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import engine  # noqa: E402
import kraken_rates  # noqa: E402
from block_store import BlockStore  # noqa: E402

OLD, NEW = "E-1R-VAR-24-01-01-A", "E-1R-FIX-12M-26-03-10-A"
SWITCH = "2026-03-12T00:00:00"
AGS = [{"tariff_code": OLD, "valid_from": "2025-06-30T23:00:00Z", "valid_to": "2026-03-12T00:00:00Z"},
       {"tariff_code": NEW, "valid_from": "2026-03-12T00:00:00Z", "valid_to": "2099-03-12T00:00:00Z"}]
IMP = {"mpan": "2600000000001", "product_code": "FIX-12M-26-03-10", "tariff_code": NEW,
       "agreements": AGS}


def _published():
    """The new tariff's charge as Octopus publishes it: from the day it went on sale, two before the switch."""
    return kraken_rates.RateSchedule([("2026-03-10T00:00:00", None, 52.5)],
                                     [("2026-03-10T00:00:00", None, 50.0)])


class TheStandingCharge(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")
        self.st.replace_tariff_prices(OLD, "2025-06-30T23:00:00", "standing", [
            {"band": None, "window": None, "value_exc": 30.0, "valid_from": "2025-06-30T23:00:00",
             "valid_to": "2025-09-30T23:00:00"},
            {"band": None, "window": None, "value_exc": 40.0, "valid_from": "2025-09-30T23:00:00",
             "valid_to": SWITCH}], "2026-03-12T01:00:00")
        self.imp = dict(IMP)
        self.p = [mock.patch.object(engine, "_store", self.st),
                  mock.patch.object(engine, "_stored_agreements", None),
                  mock.patch.object(engine, "_kraken_client", object()),
                  mock.patch.object(engine, "_kraken_rate_schedules", {}),
                  mock.patch.object(engine, "_kraken_standing_schedule", None),
                  mock.patch.object(engine, "_rate_schedule_unsupported", None),
                  mock.patch.object(engine, "_rate_schedule_tariff", {}),
                  mock.patch.object(kraken_rates, "build_rate_schedule", self._rates),
                  mock.patch.object(kraken_rates, "build_standing_charge_schedule", self._standing)]
        for x in self.p:
            x.start()
        self.asked = []

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.st.close()

    async def _rates(self, client, product, tariff, **k):
        return kraken_rates.RateSchedule([("2025-01-01T00:00:00", None, 20.0)])

    async def _standing(self, client, product, tariff, **k):
        self.asked.append(tariff)
        return _published().with_vat(k["vat"])

    def _refresh(self):
        with mock.patch.object(engine, "_kraken_discovery", {"import": self.imp}):
            asyncio.run(engine._refresh_kraken_rate_schedules())

    def test_the_last_day_of_the_old_tariff_keeps_its_charge(self):
        self._refresh()
        self.assertEqual(engine._kraken_standing_resolver("2026-03-11T12:00:00"), 0.42)
        self.assertEqual(engine._kraken_standing_resolver("2026-03-11T23:30:00"), 0.42)
        self.assertEqual(engine._kraken_standing_resolver(SWITCH), 0.525)

    def test_an_earlier_price_of_the_old_tariff_is_its_own(self):
        self._refresh()
        self.assertEqual(engine._kraken_standing_resolver("2025-08-01T12:00:00"), 0.315)

    def test_settling_a_half_hour_leaves_the_right_charge(self):
        self._refresh()
        block = {"start": "2026-03-11T12:00:00", "meters": {"electricity_main": {
            "standing_charge": 0.42, "imp_kwh_api": 1.0,
            "channels": {"import": {"kwh": 1.0, "rate": 0.2, "cost": 0.2}}}}}
        engine._rerun_pass2_for_settled_block(block, standing_resolver=engine._kraken_standing_resolver)
        self.assertEqual(block["meters"]["electricity_main"]["standing_charge"], 0.42)

    def test_with_no_old_price_stored_the_half_hour_keeps_what_it_has(self):
        self.st.replace_tariff_prices(OLD, "2025-06-30T23:00:00", "standing", [], "2026-03-12T01:00:00")
        self._refresh()
        self.assertIsNone(engine._kraken_standing_resolver("2026-03-11T12:00:00"))
        self.assertEqual(engine._kraken_standing_resolver(SWITCH), 0.525)

    def test_GUARD_no_further_request_is_made(self):
        self._refresh()
        self.assertEqual(self.asked, [NEW])

    def test_GUARD_vat_is_each_days_own(self):
        """0% from 1 Oct 2026, on a charge published at 5%."""
        self._refresh()
        self.assertEqual(engine._kraken_standing_resolver("2026-09-30T12:00:00"), 0.525)
        self.assertEqual(engine._kraken_standing_resolver("2026-10-01T12:00:00"), 0.5)

    def test_GUARD_an_account_with_no_agreements_known_uses_the_running_tariff(self):
        self.imp = dict(IMP, agreements=[])
        self._refresh()
        self.assertEqual(engine._kraken_standing_resolver("2026-03-11T12:00:00"), 0.525)

    def test_GUARD_the_running_tariffs_charge_carries_on_past_its_end(self):
        """After a switch, until discovery sees it, the old charge is the best one known."""
        self.imp = dict(IMP, agreements=[AGS[0], dict(AGS[1], valid_to="2026-04-01T00:00:00Z")])
        self._refresh()
        self.assertEqual(engine._kraken_standing_resolver("2026-04-02T12:00:00"), 0.525)

    def test_GUARD_its_stored_prices_are_still_the_agreements_own(self):
        self._refresh()
        rows = [p for p in self.st.get_tariff_prices() if p["tariff_code"] == NEW and p["kind"] == "standing"]
        self.assertEqual([(r["valid_from"], r["value_exc"]) for r in rows], [(SWITCH, 50.0)])


if __name__ == "__main__":
    unittest.main()
