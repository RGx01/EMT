"""
Tariffs and eras are placed on the bars as the now line is (31 Dec 2026, the user, on Solar yield by the Year: "tick
positions in year view are wrong").

A bar is drawn narrower than its slot on the axis. The now line has gone across the bar as drawn since 8 Dec 2026;
the tariff bands, their price ticks and the eras went across the slot, so on Year, where the gaps are wide, a change
in early December was drawn to the right of a now of 31 December. And on Span, whose first and last bars' dates are
clipped, they were spread by the clipped dates where now goes by the whole year. All three now share `barAcross`.

Discriminating: every test fails on the parent tree but those labelled GUARD.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read() + open(os.path.join(_ROOT, "web", "templates", "_where_from.html"), encoding="utf-8").read()


def _fn(name):
    if "function " + name + "(" not in PAGE:
        return ""                                # the parent has no barAcross: its placement is what is tested
    i = PAGE.index("function " + name + "(")
    line = PAGE[i:PAGE.index("\n", i)]
    if line.count("{") == line.count("}"):
        return line + "\n"
    return PAGE[i:PAGE.index("\n}\n", i) + 3]


@unittest.skipUnless(shutil.which("node"), "node not available")
class OnTheBars(unittest.TestCase):
    """Two years' slots of 400 px from 0, each bar 300 px wide in the middle: 50–350 and 450–750."""

    YEARS = [{"from": "2025-01-01", "to": "2026-01-01"}, {"from": "2026-01-01", "to": "2027-01-01"}]

    def _run(self, js, bars=True, now="2026-12-31"):
        src = "\n".join(_fn(n) for n in ("barDayNo", "barAcross", "barTariffX", "barTariffDateAt", "barTariffSegments",
                                         "barEraMarks", "barNowX")) + """
          var EMT = {nowLocal: function () { return {ymd: '%s', min: 0}; }};
          var BAR_TARIFF_LANE = 14, BAR_ERA_CHIP = 16, barEras = [], barTariffs = [];
          var chart = {chartArea: {top: 0, bottom: 400, left: 0, right: 800},
            data: {datasets: %s}, getDatasetMeta: function () {
              return {type: 'bar', data: [{x: 200, width: 300}, {x: 600, width: 300}]}; },
            scales: {x: {getPixelForValue: function (i) { return 200 + 400 * i; }, left: 0, right: 800}}};
          var years = %s;
          console.log(JSON.stringify((function () { %s })()));
        """ % (now, "[{}]" if bars else "[]", json.dumps(self.YEARS), js)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_date_and_now_agree(self):
        x, now = self._run("return [barTariffX(chart, years, '2026-07-02'),"
                           " barNowX(chart, {labels: ['2025', '2026'], bucketRanges: years})];", now="2026-07-02")
        self.assertAlmostEqual(x, now, places=6)
        self.assertAlmostEqual(x, 450 + 300 * 182 / 365, places=6)

    def test_an_era_this_month_is_left_of_now(self):
        era, now = self._run("barEras = [{start: '2026-12-10'}];"
                             "return [barEraMarks(chart, years, null)[0].x,"
                             " barNowX(chart, {labels: ['2025', '2026'], bucketRanges: years})];")
        self.assertLess(era, now)

    def test_the_bands_start_and_end_with_the_bars(self):
        segs = self._run("barTariffs = [{from: '2020-01-01', to: '2026-01-01', direction: 'import'},"
                         " {from: '2026-01-01', to: null, direction: 'import'}];"
                         "return barTariffSegments(chart, years, {imp: true}).map(function (s) { return [s.x0, s.x1]; });")
        self.assertEqual(segs, [[50, 450], [450, 750]])

    def test_a_span_s_clipped_bar_is_still_its_whole_year(self):
        """On a span of 1 July 2025 to 1 July 2026, the bars are the years: an October change three quarters along."""
        clipped = "[{from: '2025-07-01', to: '2026-01-01'}, {from: '2026-01-01', to: '2026-07-02'}]"
        out = self._run("""
          var clipped = %s;
          barEras = [{start: '2025-10-01'}, {start: '2025-02-01'}];
          barTariffs = [{from: '2025-10-01', to: null, direction: 'import'}, {from: '2025-01-01', to: '2025-03-01', direction: 'import'}];
          return {eras: barEraMarks(chart, clipped, null, null, years).map(function (m) { return m.x; }),
                  segs: barTariffSegments(chart, clipped, {imp: true}, years).map(function (s) { return s.x0; })};""" % clipped)
        x = 50 + 300 * 273 / 365
        self.assertEqual(len(out["eras"]), 1)               # February's is before the span
        self.assertAlmostEqual(out["eras"][0], x, places=6)
        self.assertEqual(len(out["segs"]), 1)               # as is the tariff that ended in March
        self.assertAlmostEqual(out["segs"][0], x, places=6)

    def test_no_change_is_marked_at_the_bars_edges(self):
        """GUARD: the parent's bands ran to the chart's edge, where no tick is drawn. Ours stop at the bars, so a tariff
        from before them, or one that runs on, must not look like a change there."""
        ticks = self._run(_fn("barTariffPlugin") + _fn("barTariffPriceStarts") + """
          function barGetTheme() { return {tooltipTitle: '#fff'}; }
          function barIsDark() { return true; }
          var document = {body: {}}, at = [];
          function getComputedStyle() { return {}; }
          chart.ctx = {measureText: function (t) { return {width: 6 * t.length}; }, moveTo: function (x) { at.push(x); }};
          ['save', 'restore', 'fillRect', 'fillText', 'beginPath', 'lineTo', 'stroke'].forEach(function (n) { chart.ctx[n] = function () {}; });
          barTariffs = [{name: 'A', from: '2020-01-01', to: '2026-01-01', direction: 'import', prices: []},
                        {name: 'B', from: '2026-01-01', to: '2028-01-01', direction: 'import', prices: []}];
          barTariffPlugin(years, {imp: true}).afterDatasetsDraw(chart);
          return at;""")
        self.assertEqual(ticks, [450])

    def test_the_hover_reads_the_date_drawn(self):
        out = self._run("return ['2025-04-01', '2025-10-01', '2026-03-15'].map(function (d) {"
                        " return barTariffDateAt(chart, years, barTariffX(chart, years, d) + 0.01); })"
                        ".concat([barTariffDateAt(chart, years, 390), barTariffDateAt(chart, years, 410), barTariffDateAt(chart, years, 0)]);")
        self.assertEqual(out, ["2025-04-01", "2025-10-01", "2026-03-15", "2025-12-31", "2026-01-01", "2025-01-01"])

    def test_with_no_bar_drawn_the_slot(self):
        """GUARD: every series hidden in the legend, the axis is all there is."""
        self.assertAlmostEqual(self._run("return barTariffX(chart, years, '2026-07-02');", bars=False),
                               400 + 400 * 182 / 365, places=6)


if __name__ == "__main__":
    unittest.main()
