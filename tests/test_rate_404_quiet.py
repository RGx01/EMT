"""
A product the supplier does not publish is not a warning at every refresh (7 Dec 2026, an EDF tester's
support file on 2026.12.3b3).

EDF's export answers 404 and the refresh reads its rate from the account, saying so once ("found"). Yet
`build_rate_schedule` still warned "fetch failed" before each such read, nine times in the tester's
log. Raised to its caller (`raise_on_error=True`), the failure is now a debug line — both callers log
what they do with it — and the refresh's own line is a warning where the account gives no rate either.

Discriminating: every test fails on the parent, but those labelled GUARD.
"""
import asyncio
import logging
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_edf_export_rate as X          # noqa: E402  (the EDF discovery, a 404 error, a client)
engine, kraken_rates = X.engine, X.kraken_rates
from kraken_api_client import KrakenAPIError   # noqa: E402


class _Refusing:
    async def get_unit_rates(self, *a, **k):
        raise KrakenAPIError("HTTP 404 for …", status=404)


def _build(raise_on_error):
    return asyncio.run(kraken_rates.build_rate_schedule(
        _Refusing(), "EDF_EXPORT_SEG_12M_V2", X.EXP_CODE, vat=kraken_rates.NO_VAT,
        raise_on_error=raise_on_error))


class TheFetch(unittest.TestCase):

    def test_raised_to_the_caller_it_is_not_a_warning(self):
        with self.assertLogs(kraken_rates.logger, "DEBUG") as cm, \
             self.assertRaises(kraken_rates.RateFetchError):
            _build(True)
        self.assertFalse([r for r in cm.records if r.levelno >= logging.WARNING])

    def test_GUARD_kept_by_itself_it_still_warns(self):
        with self.assertLogs(kraken_rates.logger, "WARNING"):
            _build(False)


class TheRefresh(unittest.TestCase):

    def _refresh(self, rows):
        engine._UNPUBLISHED_LOGGED.clear()
        self.addCleanup(engine._UNPUBLISHED_LOGGED.clear)
        with mock.patch.object(kraken_rates, "build_rate_schedule",
                               mock.AsyncMock(side_effect=lambda *a, **k: (_ for _ in ()).throw(
                                   X._fetch_error(404)))), \
             mock.patch.object(engine, "_kraken_client", X._Client(rows)), \
             mock.patch.object(engine, "_kraken_discovery", {"export": X.EXP}), \
             mock.patch.object(engine, "_kraken_rate_schedules", {}), \
             self.assertLogs(engine.logger, "INFO") as cm:
            asyncio.run(engine._refresh_kraken_rate_schedules())
        return [r for r in cm.records if "is not published" in r.getMessage()]

    def test_no_rate_from_the_account_is_a_warning(self):
        recs = self._refresh([])
        self.assertEqual([r.levelno for r in recs], [logging.WARNING])
        self.assertIn("none given", recs[0].getMessage())

    def test_GUARD_a_rate_found_is_said_once_as_info(self):
        recs = self._refresh(X.ROWS)
        self.assertEqual([r.levelno for r in recs], [logging.INFO])
