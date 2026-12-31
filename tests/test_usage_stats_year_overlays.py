"""
Tariffs and Eras on Period's Year view (31 Dec 2026, the user: they show on a Span's yearly bars, and not here).

The home eras design has them on Yearly; the boxes were first built for Monthly and Daily, and Yearly was
left out. A yearly bar is one stretch of time: it now carries its dates, for calendar years and billing
years, and the boxes show.

Discriminating: every test fails on the parent.
"""
import json
import os
import shutil
import subprocess
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()


def _fn(name):
    i = PAGE.index("function " + name + "(")
    return PAGE[i:PAGE.index("\n}\n", i) + 2]


def _node(js):
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheYears(unittest.TestCase):

    def _ranges(self, starts, calendar, active):
        rows = [{"year": int(s[:4]), "month": int(s[5:7]), "day": int(s[8:10]), "billing_period_start": s}
                for s in starts]
        return _node("var barPeriod='yearly', barCalendar=%s, barActiveYears=new Set(%s), barData=%s, barBillingDay=1;"
                     "function barAggRows(f){return barData.filter(f).length;}"
                     "function barGetYears(){return [...new Set(barData.map(function(r){return r.year;}))].sort();}"
                     % (json.dumps(calendar), json.dumps(active), json.dumps(rows))
                     + "\n".join(_fn(f) for f in ("barBillingKey", "barBillingYearRange", "barGetDataForPeriodAll")
                                  if "function %s(" % f in PAGE)
                     + "console.log(JSON.stringify(barGetDataForPeriodAll().bucketRanges || null));")

    STARTS = ["2024-07-14", "2024-12-14", "2025-01-14", "2025-12-14", "2026-01-14", "2026-05-14"]

    def test_a_calendar_year_is_its_own(self):
        self.assertEqual(self._ranges(self.STARTS, True, [2024, 2025, 2026]),
                         [{"from": "2024-01-01", "to": "2025-01-01"}, {"from": "2025-01-01", "to": "2026-01-01"},
                          {"from": "2026-01-01", "to": "2027-01-01"}])

    def test_a_billing_year_runs_from_its_january_period_to_the_next(self):
        self.assertEqual(self._ranges(self.STARTS, False, [2024, 2025, 2026]),
                         [{"from": "2024-01-14", "to": "2025-01-14"}, {"from": "2025-01-14", "to": "2026-01-14"},
                          {"from": "2026-01-14", "to": "2027-01-14"}])

    def test_a_changed_billing_day_leaves_no_gap(self):
        r = self._ranges(["2025-01-14", "2025-12-14", "2026-01-03", "2026-02-03"], False, [2025, 2026])
        self.assertEqual(r, [{"from": "2025-01-14", "to": "2026-01-03"}, {"from": "2026-01-03", "to": "2027-01-03"}])

    def test_a_year_turned_off_leaves_the_others_dates(self):
        for calendar, day in ((True, "01"), (False, "14")):
            r = self._ranges(self.STARTS, calendar, [2024, 2026])
            self.assertEqual([x["from"] for x in r], ["2024-01-" + day, "2026-01-" + day])
            self.assertEqual(r[0]["to"], "2025-01-" + day)

    def test_both_boxes_show(self):
        for fn, data in (("barTariffsAvailable", "barTariffs"), ("barErasAvailable", "barEras")):
            js = ("var barPeriod='yearly', barMonthOrder='month', %s=[{}]; function barSpanMonthFirst(){return false;}"
                  % data + _fn(fn) + "console.log(JSON.stringify(%s()));" % fn)
            self.assertTrue(_node(js), fn)


if __name__ == "__main__":
    unittest.main()
