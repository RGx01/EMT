"""
EDF does not publish its export product (4 Dec 2026, an EDF tester's log): `EDF_EXPORT_SEG_12M_V2`'s
`standard-unit-rates` answers 404, and its product page too, checked without signing in. EMT logged
it as a transient failure at every refresh and the export had no rate. Now a 404 reads the rate the
account states for the export meter's agreement (one GraphQL call), and says so once.

Also found: a failed fetch that is not a 404 logged "keeping last-known schedule" but dropped it, since
the refresh replaces the whole cache with the channels that answered. It is carried now.

Discriminating: every test fails on the parent except the one marked GUARD (`rate_not_published`'s
other answers, which fails there only because the name is new).
"""
import asyncio
import logging
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine                                     # noqa: E402
import kraken_rates                               # noqa: E402
from block_store import BlockStore                # noqa: E402
from kraken_api_client import KrakenAPIError      # noqa: E402

IMP_MPAN, EXP_MPAN = "2600000000001", "2600000000002"
IMP_CODE = "E-1R-EDF_EV_FIX_GOELEC_18M_HH-N"
EXP_CODE = "E-1R-EDF_EXPORT_SEG_12M_V2-N"
IMP = {"mpan": IMP_MPAN, "tariff_code": IMP_CODE, "product_code": "EDF_EV_FIX_GOELEC_18M_HH",
       "agreements": [{"tariff_code": IMP_CODE, "valid_from": "2026-09-13T23:00:00Z",
                       "valid_to": None}]}
EXP = {"mpan": EXP_MPAN, "tariff_code": EXP_CODE, "product_code": "EDF_EXPORT_SEG_12M_V2",
       "agreements": [{"tariff_code": EXP_CODE, "valid_from": "2026-11-17T00:00:00Z",
                       "valid_to": None}]}

ROWS = [
    # the export: the rate the account states
    {"mpan": EXP_MPAN, "tariff_code": EXP_CODE, "valid_from": "2026-11-17T00:00:00Z",
     "valid_to": None, "unit_rate": 15.0, "pre_vat_unit_rate": 15.0},
    # the import's own agreement: another meter, not read for the export
    {"mpan": IMP_MPAN, "tariff_code": IMP_CODE, "valid_from": "2026-09-13T23:00:00Z",
     "valid_to": None, "unit_rate": 28.872, "pre_vat_unit_rate": 28.872},
    # an empty window on the export meter (#53): skipped
    {"mpan": EXP_MPAN, "tariff_code": "E-1R-EDF_EXPORT_SEG_12M-N",
     "valid_from": "2026-11-17T00:00:00Z", "valid_to": "2026-11-17T00:00:00Z",
     "unit_rate": 99.0, "pre_vat_unit_rate": 99.0},
]


class _Client:
    def __init__(self, rows=ROWS):
        self.rows, self.asked = rows, 0

    async def get_agreement_unit_rates(self, account_number=None):
        self.asked += 1
        return self.rows


def _fetch_error(status):
    try:
        try:
            raise KrakenAPIError(f"HTTP {status} for …", status=status)
        except KrakenAPIError as e:
            raise kraken_rates.RateFetchError(f"unit-rate fetch failed: {e}") from e
    except kraken_rates.RateFetchError as e:
        return e


class TheRule(unittest.TestCase):

    def test_a_404_is_not_published(self):
        self.assertTrue(kraken_rates.rate_not_published(_fetch_error(404)))

    def test_other_failures_are_not(self):
        """GUARD (the name is new: fails on the parent only by its absence)."""
        self.assertFalse(kraken_rates.rate_not_published(_fetch_error(500)))
        self.assertFalse(kraken_rates.rate_not_published(_fetch_error(403)))

    def test_the_account_rate_for_this_meter_only(self):
        s = asyncio.run(kraken_rates.build_account_rate_schedule(
            _Client(), EXP_MPAN, EXP_CODE, vat=kraken_rates.NO_VAT))
        self.assertEqual(s.resolve("2026-12-01T12:00:00"), 15.0)
        self.assertEqual(len(s), 1)

    def test_no_rate_on_the_account_is_an_empty_schedule(self):
        rows = [dict(ROWS[0], unit_rate=None)]
        s = asyncio.run(kraken_rates.build_account_rate_schedule(
            _Client(rows), EXP_MPAN, EXP_CODE, vat=kraken_rates.NO_VAT))
        self.assertTrue(s.is_empty())


class TheRefresh(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")
        self.client = _Client()
        self.export_error = 404
        self.p = [mock.patch.object(engine, "_store", self.st),
                  mock.patch.object(engine, "_stored_agreements", None),
                  mock.patch.object(engine, "_kraken_discovery", {"import": IMP, "export": EXP}),
                  mock.patch.object(engine, "_kraken_client", self.client),
                  mock.patch.object(engine, "_kraken_rate_schedules", {}),
                  mock.patch.object(engine, "_kraken_standing_schedule", None),
                  mock.patch.object(engine, "_rate_schedule_unsupported", None),
                  mock.patch.object(engine, "_rate_schedule_tariff", {}),
                  mock.patch.object(engine, "_rest_drift_flagged", set()),
                  mock.patch.object(engine, "_UNPUBLISHED_LOGGED", set(), create=True),
                  mock.patch.object(kraken_rates, "build_rate_schedule", self._rates),
                  mock.patch.object(kraken_rates, "build_standing_charge_schedule", self._standing)]
        for x in self.p:
            x.start()
        engine._AGREEMENT_WINDOWS.clear()

    def tearDown(self):
        engine._AGREEMENT_WINDOWS.clear()
        for x in self.p:
            x.stop()
        self.st.close()

    async def _rates(self, client, product, tariff, *, vat, period_from=None, period_to=None,
                     raise_on_error=False):
        if tariff == EXP_CODE:
            raise _fetch_error(self.export_error)
        return kraken_rates.RateSchedule([("2026-09-13T23:00:00", None, 28.872)])

    async def _standing(self, client, product, tariff, *, vat, period_from=None, period_to=None):
        return kraken_rates.RateSchedule([])

    def _refresh(self):
        asyncio.run(engine._refresh_kraken_rate_schedules())

    def test_an_unpublished_export_takes_the_accounts_rate(self):
        self._refresh()
        exp = engine._kraken_rate_schedules.get("export")
        self.assertIsNotNone(exp)
        self.assertEqual(exp.resolve("2026-12-01T12:00:00"), 15.0)
        self.assertEqual(self.client.asked, 1)

    def test_said_once_with_no_figure(self):
        with self.assertLogs("engine", level=logging.INFO) as logs:
            self._refresh()
            self._refresh()
        lines = [m for m in logs.output if "is not published" in m]
        self.assertEqual(len(lines), 1)
        self.assertIn("found", lines[0])
        self.assertNotIn("15", lines[0])
        self.assertFalse(any("failed transiently" in m for m in logs.output))

    def test_a_failed_fetch_keeps_the_last_known_and_asks_nothing(self):
        self.export_error = 500
        prev = kraken_rates.RateSchedule([("2026-11-17T00:00:00", None, 12.0)])
        engine._kraken_rate_schedules["export"] = prev
        self._refresh()
        self.assertIs(engine._kraken_rate_schedules.get("export"), prev)
        self.assertEqual(self.client.asked, 0)


if __name__ == "__main__":
    unittest.main()
