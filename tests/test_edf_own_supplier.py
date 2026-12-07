"""
An EDF account's own half-hours are its own supplier's (7 Dec 2026, an EDF tester's support file).

`settlement_state.other_supplier` read any period not labelled Octopus as another supplier's (G1
design §6, written when EMT spoke to Octopus alone). On an EDF account every period is labelled
EDF, so every half-hour read `no_agreement` on the heatmap and the one asker skipped all of them as
"another supplier's": EMT never asked EDF what a GoElectric half-hour cost, and the bill never
settled one. Now a label is compared with the supplier EMT signs in to (Octopus where none is known),
and the label check that logs a period its agreements do not cover reads the account's supplier too.

Discriminating: every test here fails on the parent, but those labelled GUARD.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ask_dry_run as D                     # noqa: E402  (store, discovery, a block helper)
import test_no_agreement as N                    # noqa: E402  (the state's facts and clock)
import settlement_state as ss                    # noqa: E402
import suppliers                                 # noqa: E402
engine = D.engine

ON = N.ON
PRE = N.PRE


class _Client:
    def __init__(self, host):
        self.base_url = host


def _bill(f, account, kind="intelligent"):
    return ss.classify(f, smb=False, now=N.NOW, kind_at=lambda s: kind, account=account)["bill"]


class TheLabel(unittest.TestCase):

    def test_an_edf_period_is_the_edf_accounts_own(self):
        for label in ("edf", "EDF", "EDF Energy"):
            self.assertFalse(ss.other_supplier(label, "edf"), label)

    def test_an_octopus_period_on_an_edf_account_is_another_suppliers(self):
        self.assertTrue(ss.other_supplier("Octopus Energy", "edf"))
        self.assertTrue(ss.other_supplier("British Gas", "edf"))

    def test_GUARD_with_no_account_octopus_as_before(self):
        self.assertTrue(ss.other_supplier("edf", None))
        self.assertFalse(ss.other_supplier("Octopus Energy", None))
        self.assertFalse(ss.other_supplier("", "edf"))
        self.assertFalse(ss.other_supplier(None, None))


class TheState(unittest.TestCase):

    def test_an_edf_half_hour_waits_for_its_bill(self):
        self.assertEqual(_bill(N._f(ON, supplier="edf"), "edf"), "overdue")

    def test_GUARD_an_edf_half_hour_on_an_octopus_account_is_not_on_an_agreement(self):
        self.assertEqual(_bill(N._f(ON, supplier="edf"), "octopus"), "no_agreement")

    def test_the_heatmap_passes_the_account(self):
        import inspect
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
        import server
        self.assertIn("account=_eng._api_supplier()", inspect.getsource(server._settlement_states))


class TheAsker(D._Base):

    def _edf(self):
        self.st._conn.execute("UPDATE config_periods SET supplier = 'edf'")
        self.st._conn.commit()

    def test_an_edf_accounts_half_hour_is_asked(self):
        self._edf()
        self._blk(ON)
        with mock.patch.object(engine, "_kraken_client", _Client(suppliers.EDF_HOST)):
            self.assertEqual(engine._ask_selection(self.st), {ON: "bill"})

    def test_GUARD_an_edf_period_on_an_octopus_account_is_not_asked(self):
        self._edf()
        self._blk(ON)
        with mock.patch.object(engine, "_kraken_client", _Client(suppliers.OCTOPUS_HOST)):
            self.assertEqual(engine._ask_selection(self.st), {})


class TheLabelCheck(D._Base):

    def test_an_edf_period_outside_its_agreements_is_counted(self):
        self.st._conn.execute("UPDATE config_periods SET supplier = 'edf'")
        self._blk(PRE)
        self._blk(ON)
        r = self.st.own_labelled_outside([("2025-01-01T00:00:00", None)], "edf")
        self.assertEqual((r["n"], r["first"]), (1, PRE))

    def test_the_log_names_edf(self):
        self.st._conn.execute("UPDATE config_periods SET supplier = 'edf'")
        self._blk(PRE)
        with mock.patch.object(engine, "_kraken_client", _Client(suppliers.EDF_HOST)), \
             mock.patch.object(engine, "_agreement_windows",
                               lambda d: [("E-1R-EDF_EV_FIX_GOELEC_18M_HH-N", "2025-01-01T00:00:00", None)]), \
             self.assertLogs(engine.logger, "WARNING") as cm:
            engine._log_label_mismatch()
        self.assertIn("a period labelled EDF are on no EDF agreement", cm.output[0])
