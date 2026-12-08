"""
EDF's GoElectric is its Intelligent tariff (the user, 4 Dec 2026, from an EDF tester's account):
smart-charge slots re-band a half-hour, as on Octopus's IOG before the 6-hour cap. EMT read
`E-1R-EDF_EV_FIX_GOELEC_18M_HH-N` as a published two-rate tariff, so a daytime slot was priced at
peak by the clock and EDF's own cost was never asked for.

Discriminating: every test fails on the parent except those marked GUARD, which pin what must not
move (Octopus's Go stays published; GoElectric is not capped).
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import test_engine  # noqa: F401,E402  — installs stubs, imports engine
import engine                                    # noqa: E402
import tariff_names                              # noqa: E402

GOELEC = "E-1R-EDF_EV_FIX_GOELEC_18M_HH-N"
EDF_EXPORT = "E-1R-EDF_EXPORT_SEG_12M_V2-N"
EDF_VARIABLE = "E-1R-EDF_STANDARD_VARIABLE-N"
OCTOPUS_GO = "E-1R-GO-VAR-22-10-14-A"


class TheCode(unittest.TestCase):

    def test_goelectric_is_intelligent(self):
        self.assertTrue(engine._is_intelligent_code(GOELEC))

    def test_edf_export_and_variable_are_not(self):
        """GUARD."""
        self.assertFalse(engine._is_intelligent_code(EDF_EXPORT))
        self.assertFalse(engine._is_intelligent_code(EDF_VARIABLE))

    def test_octopus_go_stays_published(self):
        """GUARD."""
        self.assertFalse(engine._is_intelligent_code(OCTOPUS_GO))


class TheAccount(unittest.TestCase):
    """The tester's shape: a variable tariff, then GoElectric open-ended."""

    AGS = [{"tariff_code": EDF_VARIABLE, "valid_from": "2026-06-01T23:00:00Z",
            "valid_to": "2026-09-13T23:00:00Z"},
           {"tariff_code": GOELEC, "valid_from": "2026-09-13T23:00:00Z", "valid_to": None}]

    def setUp(self):
        getattr(engine, "_AGREEMENT_WINDOWS", {}).clear()
        self.p = mock.patch.object(engine, "_kraken_discovery",
                                   {"import": {"tariff_code": GOELEC, "agreements": self.AGS}})
        self.p.start()

    def tearDown(self):
        self.p.stop()
        getattr(engine, "_AGREEMENT_WINDOWS", {}).clear()

    def test_a_goelectric_half_hour_is_intelligent(self):
        self.assertEqual(engine.tariff_kind_at("2026-11-20T14:00:00"), "intelligent")

    def test_the_variable_tariff_before_it_stays_published(self):
        """GUARD."""
        self.assertEqual(engine.tariff_kind_at("2026-07-20T14:00:00"), "published")

    def test_its_window_is_asked_for_bills_uncapped(self):
        wins = engine._intelligent_windows()
        self.assertEqual(len(wins), 1)
        self.assertTrue(wins[0][0].startswith("2026-09-13T23:00"))
        self.assertFalse(wins[0][2])                        # not IOG-SMB: no cap

    def test_the_bill_stage_fetches(self):
        with mock.patch.object(engine, "_import_is_smb_capped", lambda *a, **k: False):
            st = engine.bill_stage()
        self.assertTrue(st["fetched"])
        self.assertFalse(st["every_half_hour"])


class TheName(unittest.TestCase):

    def test_goelectric_named(self):
        self.assertEqual(tariff_names.tariff_name(GOELEC), "EDF GoElectric fixed")

    def test_edf_export_named(self):
        self.assertEqual(tariff_names.tariff_name(EDF_EXPORT), "EDF Export")

    def test_octopus_names_unchanged(self):
        """GUARD."""
        self.assertEqual(tariff_names.tariff_name(OCTOPUS_GO), "Go")
        self.assertEqual(tariff_names.tariff_name("E-1R-INTELLI-FIX-12M-26-03-17-B"),
                         "Intelligent Go fixed")


if __name__ == "__main__":
    unittest.main()
