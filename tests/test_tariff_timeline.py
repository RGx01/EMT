"""
The Tariffs view (docs/design/EMT-v5_tariff_timeline_design.md, 10 Dec 2026, the user): each tariff and the
stretches between its price changes, what each cost and paid, and the net a day. The crossover (design §4):
every figure is over its own row's dates, so each lane adds up to the same total and no day is split.

The model under node, on 10 days of data, each £1 import, £0.40 export, £0.50 standing (net £1.10 a day):
  import  A 1–5 Jan (price change on the 3rd), B 6 Jan on, running
  export  X 3–7 Jan, Y 8 Jan on, running — so 1–2 Jan have no export tariff

Discriminating: none of this exists on the parent.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8") as _f:
    CHARTS = _f.read()


def _js_fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and depth == 0:
            return src[i:j + 1]
        j += 1


FNS = ["barFlowYmd", "barAddDay", "barDayNo", "barTariffPriceStarts", "barTariffChangeDays", "barTariffVatOnly",
       "barAccDateLabel", "barTrfDays", "barTrfSum", "barTrfLanes", "barTrfModel"]
ROWS = [{"year": 2026, "month": 1, "day": d, "imp_kwh": 4.0, "imp_cost": 1.0, "exp_kwh": 2.0, "exp_cost": 0.4,
         "standing": 0.5} for d in range(1, 11)]
TARIFFS = [
    {"direction": "import", "name": "A", "from": "2026-01-01", "to": "2026-01-06",
     "prices": [{"kind": "unit", "band": "day", "from": "2026-01-01", "to": "2026-01-03", "exc": 20},
                {"kind": "unit", "band": "day", "from": "2026-01-03", "to": "2026-01-06", "exc": 25}]},
    {"direction": "import", "name": "B", "from": "2026-01-06", "to": None, "prices": []},
    {"direction": "export", "name": "X", "from": "2026-01-03", "to": "2026-01-08", "prices": []},
    {"direction": "export", "name": "Y", "from": "2026-01-08", "to": None, "prices": []},
]


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheModel(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        src = "\n".join(["var BAR_ACC_MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];"]
                        + [_js_fn(CHARTS, f) for f in FNS] + [
            "var m = barTrfModel(%s, %s, '2026-01-10');" % (json.dumps(TARIFFS), json.dumps(ROWS)),
            "function row(lane, name) { return m.rows[lane].filter(function (r) { return r.t.name === name; })[0]; }",
            "console.log(JSON.stringify({",
            " end: m.end, from: m.from, total: m.total,",
            " imp: m.rows.import.map(function (r) { return [r.t.name, r.t.from, r.t.to, r.fig.days, +r.fig.net.toFixed(4),"
            "   r.fig.across, r.t.running, r.stretches.map(function (s) { return [s.s.from, s.s.to, s.s.label, s.fig.days]; })]; }),",
            " exp: m.rows.export.map(function (r) { return [r.t.name, r.t.from, r.t.to, r.fig.days, +r.fig.net.toFixed(4),"
            "   +r.fig.ec.toFixed(4), r.fig.across]; }),",
            " segs: m.segs.map(function (s) { return [s.from, s.to, s.days, s.perDay == null ? null : +s.perDay.toFixed(4)]; })",
            "}));"])
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        if r.returncode:
            raise AssertionError(r.stderr)
        cls.m = json.loads(r.stdout)

    def test_each_lane_adds_up_to_the_total(self):
        """The crossover (design §4): rows never overlap within a lane, so each lane's nets and days sum to the
        whole data's — the export lane through its row of days no export tariff held."""
        total = self.m["total"]
        self.assertAlmostEqual(total["net"], 10 * 1.1, places=6)
        for lane in ("imp", "exp"):
            self.assertAlmostEqual(sum(r[4] for r in self.m[lane]), total["net"], places=6)
            self.assertEqual(sum(r[3] for r in self.m[lane]), total["days"])

    def test_an_import_row_carries_the_export_of_its_own_dates(self):
        a = self.m["imp"][0]
        self.assertEqual(a[:5], ["A", "2026-01-01", "2026-01-06", 5, round(5 * 1.1, 4)])
        self.assertEqual(a[5], ["X"])                        # crossed by X alone (1–2 Jan had none)
        b = self.m["imp"][1]
        self.assertEqual(b[0], "B")
        self.assertEqual(b[5], ["X", "Y"])                   # its dates cross the export change on the 8th
        self.assertTrue(b[6])                                # running

    def test_an_export_row_is_the_mirror(self):
        x = [r for r in self.m["exp"] if r[0] == "X"][0]
        self.assertEqual(x[1:4], ["2026-01-03", "2026-01-08", 5])
        self.assertAlmostEqual(x[5], 5 * 0.4, places=6)      # its own credit
        self.assertEqual(x[6], ["A", "B"])

    def test_days_no_export_tariff_held_are_a_row_of_their_own(self):
        gap = self.m["exp"][0]
        self.assertEqual(gap[:4], ["No tariff held", "2026-01-01", "2026-01-03", 2])

    def test_a_price_change_is_a_stretch(self):
        st = self.m["imp"][0][7]
        self.assertEqual([s[:2] for s in st], [["2026-01-01", "2026-01-03"], ["2026-01-03", "2026-01-06"]])
        self.assertEqual(st[1][2], "price change 3 Jan 2026")
        self.assertEqual([s[3] for s in st], [2, 3])
        self.assertEqual(self.m["imp"][1][7], [])           # one stretch: no rows under it

    def test_the_line_steps_at_every_boundary_in_either_lane(self):
        self.assertEqual([s[0] for s in self.m["segs"]],
                         ["2026-01-01", "2026-01-03", "2026-01-06", "2026-01-08"])
        self.assertEqual(self.m["segs"][-1][1], "2026-01-11")   # the running tariffs to the day after the last
        self.assertTrue(all(s[3] == 1.1 for s in self.m["segs"]))


@unittest.skipUnless(shutil.which("node"), "node not available")
class BeforeTheData(unittest.TestCase):

    def test_a_tariff_before_the_data_counts_no_days(self):
        tariffs = [{"direction": "import", "name": "Old", "from": "2025-06-01", "to": "2026-01-01", "prices": []},
                   {"direction": "import", "name": "New", "from": "2026-01-01", "to": None, "prices": []}]
        src = "\n".join(["var BAR_ACC_MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];"]
                        + [_js_fn(CHARTS, f) for f in FNS] + [
            "var m = barTrfModel(%s, %s, '2026-01-10');" % (json.dumps(tariffs), json.dumps(ROWS)),
            "var o = m.rows.import[0].fig;",
            "console.log(JSON.stringify({from: m.from, first: m.first, days: o.days, cal: o.calDays,"
            " seg0: [m.segs[0].from, m.segs[0].perDay]}));"])
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        out = json.loads(r.stdout)
        self.assertEqual((out["from"], out["first"]), ("2025-06-01", "2026-01-01"))
        self.assertEqual((out["days"], out["cal"]), (0, 0))  # the table says "before the data"
        self.assertEqual(out["seg0"], ["2025-06-01", None])  # no line where no day is held


class TheView(unittest.TestCase):
    """Guards on the wiring."""

    def test_a_view_beside_the_others(self):
        self.assertIn("barSetShow('tariffs',this)", CHARTS)
        self.assertIn("'devices','brackets','flow','running','tariffs'", CHARTS)
        self.assertIn("if (barTrf()) { barTrfRender(); return; }", _js_fn(CHARTS, "barRender"))

    def test_standing_is_the_rows_own(self):
        """Design §6: not barStandingVal, which follows "Inc. standing charge"."""
        days = _js_fn(CHARTS, "barTrfDays")
        self.assertIn("sc: r.standing || 0", days)
        self.assertNotIn("barStandingVal", days)


if __name__ == "__main__":
    unittest.main()
