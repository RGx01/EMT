"""
What a tariff's price change was, beside it (11 Dec 2026, the user): each price that moved, before and after with the
difference, inc VAT — under the change in the Tariffs table, in the tariff's hover, and in Compare's list of changes.

Discriminating: nothing on the parent says what a price moved from.
"""
import json
import os
import shutil
import subprocess
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8") as _f:
    PAGE = _f.read()
with open(os.path.join(_ROOT, "web", "templates", "_where_from.html"), encoding="utf-8") as _f:      # Compare's working, shared with Insights
    PAGE += _f.read()


def _fn(name):
    i = PAGE.index("function " + name + "(")
    return PAGE[i:PAGE.index("\n}\n", i) + 2]


def _p(kind, band, window, frm, to, inc, exc=None):
    return {"kind": kind, "band": band, "window": window, "from": frm, "to": to, "inc": inc, "exc": exc or inc}


# Off-peak holds on 1 Apr, the peak rises and the standing charge falls; 1 Oct is VAT's alone
GO = {"direction": "import", "name": "Go", "from": "2026-01-01", "to": None, "prices": [
    _p("standing", "", None, "2026-01-01", "2026-04-01", 50.0), _p("standing", "", None, "2026-04-01", None, 48.25),
    _p("unit", "off_peak", "23:30-05:30", "2026-01-01", "2026-10-01", 7.35, 7.0),
    _p("unit", "off_peak", "23:30-05:30", "2026-10-01", None, 7.0, 7.0),
    _p("unit", "peak", "05:30-23:30", "2026-01-01", "2026-04-01", 25.404),
    _p("unit", "peak", "05:30-23:30", "2026-04-01", None, 27.773)]}


def _moves(a, iso):
    js = "\n".join(_fn(n) for n in ("barTariffPriceStarts", "barTariffPricesAt", "barTariffMoves", "barTariffMoveText"))
    js += "\nconsole.log(JSON.stringify(barTariffMoves(%s, %s).map(barTariffMoveText)));" % (json.dumps(a), json.dumps(iso))
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheMoves(unittest.TestCase):

    def test_each_price_that_moved_and_no_other(self):
        self.assertEqual(_moves(GO, "2026-04-01"), [
            "peak 25.40p → 27.77p (+2.37p)", "standing charge 50.00p → 48.25p (−1.75p)"])

    def test_a_vat_change_moves_what_is_paid(self):
        self.assertEqual(_moves(GO, "2026-10-01"), ["off-peak 7.35p → 7.00p (−0.35p)"])

    def test_the_tariffs_start_is_no_change(self):
        self.assertEqual(_moves(GO, "2026-01-01"), [])

    def test_a_flat_rate_and_an_export_rate_are_named(self):
        for direction, name in (("import", "unit rate"), ("export", "export rate")):
            a = {"direction": direction, "from": "2025-07-14", "to": None, "prices": [
                _p("unit", "", None, "2025-07-14", "2026-03-01", 15.0), _p("unit", "", None, "2026-03-01", None, 12.0)]}
            self.assertEqual(_moves(a, "2026-03-01"), [name + " 15.00p → 12.00p (−3.00p)"])

    def test_a_band_at_several_times_of_day_is_said_once(self):
        a = {"direction": "import", "from": "2026-01-01", "to": None, "prices": [
            _p("unit", "cosy", w, f, t, v) for w in ("04:00-07:00", "13:00-16:00")
            for f, t, v in (("2026-01-01", "2026-04-01", 12.0), ("2026-04-01", None, 13.0))]}
        self.assertEqual(_moves(a, "2026-04-01"), ["cosy 12.00p → 13.00p (+1.00p)"])

    def test_a_half_hourly_price_and_one_not_held_say_nothing(self):
        a = {"direction": "import", "from": "2026-01-01", "to": None, "prices": [
            _p("unit", "dynamic", None, "2026-01-01", "2026-04-01", None), _p("unit", "dynamic", None, "2026-04-01", None, None)]}
        self.assertEqual(_moves(a, "2026-04-01"), [])


class WhereItIsSaid(unittest.TestCase):

    def test_in_the_table_the_hover_and_compares_list(self):
        for f in ("barTrfTable", "barTariffShow", "barCmpChanges"):
            self.assertIn("barTariffMoves(", _fn(f))
        self.assertIn("if (j) sn = barTariffMoves", _fn("barTrfTable"))      # a tariff's first stretch is no change


if __name__ == "__main__":
    unittest.main()
