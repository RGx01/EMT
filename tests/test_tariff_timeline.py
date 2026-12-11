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
       "barTariffPricesMove", "barAccDateLabel", "barTrfDays", "barTrfSum", "barTrfMonthStarts", "barTrfLanes",
       "barTrfModel", "barTrfRowKeys", "barTrfPer"]
PRELUDE = ("var BAR_ACC_MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];"
           "var BAR_TARIFF_MOVING_DAYS = 7; var BAR_TRF_MIN_KWH = 0.5;")


def _run(lines):
    src = "\n".join([PRELUDE] + [_js_fn(CHARTS, f) for f in FNS] + lines)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(src)
    try:
        r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(f.name)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)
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
        cls.m = _run([
            "var m = barTrfModel(%s, %s, '2026-01-10');" % (json.dumps(TARIFFS), json.dumps(ROWS)),
            "function row(lane, name) { return m.rows[lane].filter(function (r) { return r.t.name === name; })[0]; }",
            "console.log(JSON.stringify({",
            " end: m.end, from: m.from, total: m.total,",
            " imp: m.rows.import.map(function (r) { return [r.t.name, r.t.from, r.t.to, r.fig.days, +r.fig.net.toFixed(4),"
            "   r.fig.across, r.t.running, r.stretches.map(function (s) { return [s.s.from, s.s.to, s.s.label, s.fig.days]; })]; }),",
            " exp: m.rows.export.map(function (r) { return [r.t.name, r.t.from, r.t.to, r.fig.days, +r.fig.net.toFixed(4),"
            "   +r.fig.ec.toFixed(4), r.fig.across]; }),",
            " segs: m.segs.map(function (s) { return [s.from, s.to, s.days, s.perDay == null ? null : +s.perDay.toFixed(4),"
            "   s.imp, s.exp]; }),",
            " keys4: barTrfRowKeys(m, '2026-01-04', '2026-01-05', null),",
            " keysBandX: barTrfRowKeys(m, '2026-01-04', '2026-01-05', 'export'),",
            " keysWide: barTrfRowKeys(m, '2026-01-01', '2026-01-11', 'import')",
            "}));"])

    def test_each_lane_adds_up_to_the_total(self):
        """The crossover (design §4): rows never overlap within a lane, so each lane's nets and days sum to the
        whole data's — the export lane through its row of days no export tariff held."""
        total = self.m["total"]
        self.assertAlmostEqual(total["net"], 10 * 1.1, places=6)
        for lane in ("imp", "exp"):
            self.assertAlmostEqual(sum(r[4] for r in self.m[lane]), total["net"], places=6)
            self.assertEqual(sum(r[3] for r in self.m[lane]), total["days"])

    def test_running_is_now_not_past_the_end_of_the_span_shown(self):
        # 11 Dec 2026: cut to a span ending the day A did, A read as running
        got = _run(["var m = barTrfModel(%s, %s, '2026-01-10', {from: '2026-01-01', to: '2026-01-06'});" % (
                        json.dumps(TARIFFS), json.dumps(ROWS)),
                    "console.log(JSON.stringify(m.rows.import.map(function (r) { return [r.t.name, r.t.running]; })));"])
        self.assertEqual(got, [["A", False]])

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

    def test_a_bar_at_every_boundary_in_either_lane(self):
        self.assertEqual([s[0] for s in self.m["segs"]],
                         ["2026-01-01", "2026-01-03", "2026-01-06", "2026-01-08"])
        self.assertEqual(self.m["segs"][-1][1], "2026-01-11")   # the running tariffs to the day after the last
        self.assertTrue(all(s[3] == 1.1 for s in self.m["segs"]))
        self.assertEqual(self.m["segs"][1][4:], [["A"], ["X"]])  # the tariffs over each bar, for its hover
        self.assertEqual(self.m["segs"][0][5], [])               # 1–2 Jan: no export tariff

    def test_the_table_follows_a_bar(self):
        """Design §3: a bar lights the tariff and the stretch holding it, in both lanes; a band its own lane's.
        Keys as barTrfTable writes them: i<tariff>[.<stretch>], e<tariff>, the export lane's gap row e0."""
        self.assertEqual(self.m["keys4"], ["i0", "i0.1", "e1"])
        self.assertEqual(self.m["keysBandX"], ["e1"])
        self.assertEqual(self.m["keysWide"], ["i0", "i0.0", "i0.1", "i1"])


@unittest.skipUnless(shutil.which("node"), "node not available")
class BeforeTheData(unittest.TestCase):

    def test_a_tariff_before_the_data_counts_no_days(self):
        tariffs = [{"direction": "import", "name": "Old", "from": "2025-06-01", "to": "2026-01-01", "prices": []},
                   {"direction": "import", "name": "New", "from": "2026-01-01", "to": None, "prices": []}]
        out = _run([
            "var m = barTrfModel(%s, %s, '2026-01-10');" % (json.dumps(tariffs), json.dumps(ROWS)),
            "var o = m.rows.import[0].fig;",
            "console.log(JSON.stringify({from: m.from, first: m.first, days: o.days, cal: o.calDays,"
            " seg0: [m.segs[0].from, m.segs[0].to, m.segs[0].perDay], months: m.months.length}));"])
        self.assertEqual((out["from"], out["first"]), ("2025-06-01", "2026-01-01"))
        self.assertEqual((out["days"], out["cal"]), (0, 0))  # the table says "before the data"
        self.assertEqual(out["seg0"], ["2025-06-01", "2025-07-01", None])  # no bar where no day is held
        self.assertEqual(out["months"], 1)                   # Month: only months with days


@unittest.skipUnless(shutil.which("node"), "node not available")
class ByMonth(unittest.TestCase):
    """Design §3–§4 (revised 10 Dec 2026): a bar a month, split where a tariff changed; the months for the
    Month order. 25 Jan – 5 Feb 2026, £1 import, £0.40 export, £0.50 standing a day; A to 28 Jan, B on."""

    ROWS2 = [{"year": 2026, "month": mo, "day": d, "imp_kwh": 4.0, "imp_cost": 1.0, "exp_kwh": 2.0,
              "exp_cost": 0.4, "standing": 0.5}
             for mo, d in [(1, d) for d in range(25, 32)] + [(2, d) for d in range(1, 6)]]
    T2 = [{"direction": "import", "name": "A", "from": "2025-11-01", "to": "2026-01-28", "prices": []},
          {"direction": "import", "name": "B", "from": "2026-01-28", "to": None, "prices": []}]

    @classmethod
    def setUpClass(cls):
        cls.m = _run([
            "var m = barTrfModel(%s, %s, '2026-02-05');" % (json.dumps(cls.T2), json.dumps(cls.ROWS2)),
            "console.log(JSON.stringify({",
            " segs: m.segs.filter(function (s) { return s.days; }).map(function (s) { return [s.from, s.to, s.days]; }),",
            " months: m.months.map(function (o) { return [o.y, o.mo, o.days, +o.net.toFixed(4), o.imp, o.started]; }),",
            " net: +m.total.net.toFixed(4)}));"])

    def test_a_month_is_split_where_a_tariff_changed(self):
        self.assertEqual(self.m["segs"], [["2026-01-25", "2026-01-28", 3], ["2026-01-28", "2026-02-01", 4],
                                          ["2026-02-01", "2026-02-06", 5]])

    def test_the_months_sum_to_the_total(self):
        mo = self.m["months"]
        self.assertEqual([o[:3] for o in mo], [[2026, 1, 7], [2026, 2, 5]])
        self.assertAlmostEqual(sum(o[3] for o in mo), self.m["net"], places=6)
        self.assertEqual(mo[0][4], ["A", "B"])               # a switch inside January: both tariffs
        self.assertEqual(mo[0][5], ["B"])                    # B started in January: its ring
        self.assertEqual(mo[1][5], [])


@unittest.skipUnless(shutil.which("node"), "node not available")
class Tracker(unittest.TestCase):
    """Design §3: a tariff whose price moves by the day is one stretch — the rule the tariff dots follow
    (barTariffPricesMove). #323 made a stretch a day."""

    def test_a_price_a_day_makes_no_stretches(self):
        prices = [{"kind": "unit", "band": "day", "from": "2026-01-%02d" % d, "to": "2026-01-%02d" % (d + 1),
                   "exc": 20 + d} for d in range(1, 11)]
        tariffs = [{"direction": "import", "name": "Tracker", "from": "2026-01-01", "to": None, "prices": prices}]
        out = _run([
            "var m = barTrfModel(%s, %s, '2026-01-10');" % (json.dumps(tariffs), json.dumps(ROWS)),
            "console.log(JSON.stringify({st: m.lanes.import[0].stretches.length, rows: m.rows.import[0].stretches.length,"
            " segs: m.segs.length}));"])
        self.assertEqual(out, {"st": 1, "rows": 0, "segs": 1})


@unittest.skipUnless(shutil.which("node"), "node not available")
class PerKwh(unittest.TestCase):
    """The p/kWh measure (10 Dec 2026, the user): import, standing and export each over the kWh imported, so they
    add up to the net; none under half a kWh."""

    def test_the_measures(self):
        out = _run([
            "var o = {days: 10, ik: 40, ic: 10, sc: 5, ec: 4, net: 11};",
            "var z = {days: 3, ik: 0.2, ic: 0.05, sc: 1.5, ec: 0, net: 1.55};",
            "console.log(JSON.stringify({day: barTrfPer(o, 'day'), kwh: barTrfPer(o, 'kwh'),"
            " small: barTrfPer(z, 'kwh'), smallDay: barTrfPer(z, 'day'), none: barTrfPer({days: 0}, 'day')}));"])
        self.assertEqual(out["day"], {"imp": 1, "sc": 0.5, "exp": 0.4, "net": 1.1})
        k = out["kwh"]
        self.assertEqual((k["imp"], k["sc"], k["exp"]), (25, 12.5, 10))
        self.assertAlmostEqual(k["imp"] + k["sc"] - k["exp"], k["net"], places=9)
        self.assertAlmostEqual(k["net"], 27.5, places=9)
        self.assertIsNone(out["small"])
        self.assertAlmostEqual(out["smallDay"]["net"], 1.55 / 3, places=9)
        self.assertIsNone(out["none"])


@unittest.skipUnless(shutil.which("node"), "node not available")
class AnEra(unittest.TestCase):
    """Cut to a span — an era, a tariff, a stretch (10 Dec 2026, the user): the days and the tariffs cut to its
    dates, the end exclusive; a tariff keeps its id, so Span still opens it."""

    def test_cut_to_the_era(self):
        out = _run([
            "var m = barTrfModel(%s, %s, '2026-01-10', {from: '2026-01-04', to: '2026-01-09'});"
            % (json.dumps(TARIFFS), json.dumps(ROWS)),
            "console.log(JSON.stringify({first: m.first, end: m.end, from: m.from, days: m.total.days,"
            " imp: m.lanes.import.map(function (t) { return [t.name, t.from, t.to, t.id, t.stretches.map(function (s) { return s.id; })]; }),"
            " exp: m.lanes.export.map(function (t) { return [t.name, t.from, t.to]; })}));"])
        self.assertEqual((out["first"], out["end"], out["from"], out["days"]),
                         ("2026-01-04", "2026-01-09", "2026-01-04", 5))
        self.assertEqual(out["imp"], [["A", "2026-01-04", "2026-01-06", "tariff:2026-01-01", ["tariff:2026-01-01@2026-01-01"]],
                                      ["B", "2026-01-06", "2026-01-09", "tariff:2026-01-06", ["tariff:2026-01-06@2026-01-06"]]])
        self.assertEqual(out["exp"], [["X", "2026-01-04", "2026-01-08"], ["Y", "2026-01-08", "2026-01-09"]])


class TheView(unittest.TestCase):
    """Guards on the wiring."""

    def test_a_view_beside_the_others(self):
        self.assertIn("barSetShow('tariffs',this)", CHARTS)
        self.assertIn("'devices','brackets','flow','running','tariffs'", CHARTS)
        self.assertIn("if (barTrf()) { barTrfRender(); return; }", _js_fn(CHARTS, "barRender"))

    def test_date_and_month_as_the_bars_order_them(self):
        """10 Dec 2026, the user: the order reads Date | Month, as the bars' own."""
        self.assertIn("barSetTrfMode('date',this)\" data-v=\"date\">Date</button>", CHARTS)
        self.assertIn("barSetTrfMode('month',this)\" data-v=\"month\">Month</button>", CHARTS)
        self.assertNotIn("Same months</button>", CHARTS)

    def test_the_choices_are_remembered(self):
        for k in ("trfMode:     barTrfMode,", "trfMetric:   barTrfMetric,"):
            self.assertIn(k, CHARTS)
        self.assertIn("if (st.trfMode === 'date' || st.trfMode === 'month') barTrfMode = st.trfMode;", CHARTS)
        self.assertIn("if (st.trfMetric === 'day' || st.trfMetric === 'kwh') barTrfMetric = st.trfMetric;", CHARTS)

    def test_the_eras_are_asked_for_on_this_view(self):
        """10 Dec 2026, the user: a refresh on Tariffs left the eras out of Span's picker — only the other
        views asked for them."""
        self.assertIn("barLoadEras();", _js_fn(CHARTS, "barTrfRender"))

    def test_span_cuts_it_as_it_does_every_chart(self):
        """10 Dec 2026, the user: the era filter as on the other charts — Period | Span, and Span's own picker in
        the row below — not a box of its own."""
        r = _js_fn(CHARTS, "barTrfRender")
        self.assertIn("sp = barPeriod === 'span' ? barSpanCurrent() : null;", r)
        self.assertIn("var win = sp ? {from: sp.from, to: sp.to} : null", r)
        self.assertIn("if (sp) barBuildSubBar();", r)
        self.assertNotIn("'bar-period-seg'", _js_fn(CHARTS, "barTrfSyncUI"))
        self.assertNotIn("bar-trf-era", CHARTS)

    def test_the_zoom_is_offered_by_date(self):
        self.assertIn("barTrf() ? barTrfMode === 'date' && barZoomN >= 3", _js_fn(CHARTS, "barZoomSync"))

    def test_eras_marked_by_date(self):
        """The bars' era markers, on this view's day axis, where the Eras box is ticked."""
        f = _js_fn(CHARTS, "barTrfRenderAlong")
        self.assertIn("plugins.push(barErasPlugin([{from: m.from, to: m.end}], null,", f)
        self.assertIn("var X = xOf || barTariffX;", _js_fn(CHARTS, "barEraMarks"))
        self.assertIn("vis('bar-eras-wrap', barTrfMode === 'date'", _js_fn(CHARTS, "barTrfSyncUI"))

    def test_a_grid_line_each_month(self):
        f = _js_fn(CHARTS, "barTrfRenderAlong")
        self.assertIn("afterBuildTicks: function(ax) {", f)
        self.assertIn("return d.slice(5, 7) === '01' ? th.gridC", f)

    def test_the_table_fits_the_width(self):
        """Design §6: every column left-aligned, so the figures sit under their headers (10 Dec 2026, the user:
        left-aligned headers over right-aligned figures did not line up); the dates on two lines, a name clamped
        to three. Other views drop the class."""
        t = _js_fn(CHARTS, "barTrfTable")
        self.assertIn("tbl.classList.add('trf');", t)
        self.assertIn("#bar-table.trf th, #bar-table.trf td { text-align: left; }", CHARTS)
        self.assertIn("if (_tb && !barTrf() && !barCmp()) _tb.classList.remove('trf');", _js_fn(CHARTS, "barRender"))
        self.assertIn("-webkit-line-clamp:3", t)
        self.assertIn("' →</span> <span style=\"display:block;", t)

    def test_standing_is_the_rows_own(self):
        """Design §7: not barStandingVal, which follows "Inc. standing charge"."""
        days = _js_fn(CHARTS, "barTrfDays")
        self.assertIn("sc: r.standing || 0", days)
        self.assertNotIn("barStandingVal", days)


if __name__ == "__main__":
    unittest.main()
