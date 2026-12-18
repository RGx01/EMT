"""
Billing's day tables follow the hover (18 Dec 2026, the user: "the same" as Usage Stats', #315 and #382).

With a day's data table open, hovering a bar lights the half-hour's row, the meter's columns and its kWh where
they meet, outlined in the bar's colour. Off the bars the details box closes (it shows on a bar only now, the
user's choice) and the last bar's marks stay, until another bar; out of the chart too (18 Dec 2026, the user),
until the pointer is on a day chart again. Before any bar the row follows the pointer; a tap off the bars still
moves or clears the marks.

Discriminating: the functions were new in #383, so every test failed on its parent, the GUARDs included (named
so: they pin behaviour #382 gave Usage Stats, not a defect here). The marks staying out of the chart: those two
tests fail on #383, which cleared them.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = open(os.path.join(_ROOT, "web", "templates", "billing_module.html"), encoding="utf-8").read()


def _fn(name):
    i = SRC.index("function %s(" % name)
    depth, j = 0, SRC.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(SRC[j], 0)
        if SRC[j] == "}" and depth == 0:
            return SRC[i:j + 1]
        j += 1


def _node(src):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(src)
    try:
        r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(f.name)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def _day(bill_rounding):
    """A made-up day of two half-hours: export, direct import and an EV charger, each with a rate."""
    def m(name, y, export=False):
        return {"nice_name": name, "y": y, "cost": [abs(v) * 0.25 for v in y], "rate": [0.25, 0.25],
                "is_export": export}
    return {"currency": "£", "slots": 2, "x_ranges": ["00:00 - 00:30", "00:30 - 01:00"], "bill_rounding": bill_rounding,
            "ti_kwh": [1.5, 7.0], "ti_cost": [0.375, 1.75], "ti_rate": [0.25, 0.25],
            "meters": {"electricity_main_export": m("Export", [-0.111, -0.222], True),
                       "electricity_main": m("Direct", [1.333, 0.444]),
                       "ev_charger": m("EV", [0.167, 6.556])},
            "meter_totals": {}}


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheColumnsAreTheTables(unittest.TestCase):
    """tableCols names the cells buildTable writes: each meter's kWh in each row, with and without bill rounding."""

    def _cells(self, br):
        src = "\n".join(["function esc(s) { return String(s); } function hoverClear() {}",
                         _fn("tableKeys"), _fn("buildTable"), _fn("tableCols"),
                         "var d = %s, w = {};" % json.dumps(_day(br)),
                         "buildTable(w, d);",
                         "console.log(JSON.stringify({html: w.innerHTML, cols: tableCols(d)}));"])
        out = _node(src)
        body = out["html"].split("<tbody>")[1].split("</tbody>")[0]
        rows = [re.findall(r"<td>(.*?)</td>", r) for r in body.split("</tr>") if "<td>" in r]
        return rows, out["cols"]

    def test_each_meters_kwh(self):
        for br in (False, True):
            rows, cols = self._cells(br)
            for k, want in (("electricity_main_export", ["0.111", "0.222"]), ("electricity_main", ["1.333", "0.444"]),
                            ("ev_charger", ["0.167", "6.556"])):
                self.assertEqual([r[cols[k]["kwh"] - 1] for r in rows], want, (br, k))

    def test_each_meters_columns(self):
        rows, cols = self._cells(True)
        self.assertEqual(cols["electricity_main_export"]["b"] - cols["electricity_main_export"]["a"], 2)
        self.assertEqual(cols["ev_charger"]["b"] - cols["ev_charger"]["a"], 3)     # an import's exc and inc
        self.assertEqual(cols["ev_charger"]["b"], len(rows[0]))


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheMarks(unittest.TestCase):

    def _css(self, day, row, c, color):
        return _node(_fn("tableCss") + "\nconsole.log(JSON.stringify(tableCss(%s, %s, %s, %s)));" % (
            json.dumps(day), json.dumps(row), json.dumps(c), json.dumps(color)))

    def test_the_row_the_meter_and_where_they_meet(self):
        css = self._css("2026-12-18", 3, {"a": 8, "b": 11, "kwh": 9}, "#e377c2")
        t = '.emt-bill .day-chart-wrap[data-day="2026-12-18"] .day-meter-table '
        self.assertIn(t + "tbody tr:nth-child(4) > td{", css)
        self.assertIn(t + "tr > td:nth-child(n+8):nth-child(-n+11){", css)
        self.assertIn(t + "tbody tr:nth-child(4) > td:nth-child(9){", css)
        self.assertIn("box-shadow:inset 0 0 0 2px #e377c2", css)
        self.assertIn("background-image:linear-gradient(", css)       # over the cells' own backgrounds

    def test_off_the_bars_the_row_alone(self):
        css = self._css("2026-12-18", 3, None, None)
        self.assertIn("tbody tr:nth-child(4) > td{", css)
        self.assertNotIn("n+", css)

    def test_a_stray_day_or_colour(self):
        self.assertEqual(self._css('2026-12-18"] body{', 0, None, None), "")
        css = self._css("2026-12-18", 0, {"a": 2, "b": 4, "kwh": 3}, "red;} body{display:none")
        self.assertNotIn("display:none", css)
        self.assertIn("inset 0 0 0 2px var(--text)", css)


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheHover(unittest.TestCase):
    """Runs bindHover over a stand-in chart and table: what is lit after each step."""

    BAR = {"seg": [1, 2], "x": 1}                    # on the EV bar of half-hour 1
    BAR_EXP = {"seg": [0, 0], "x": 0}                # on the export bar of half-hour 0
    ABOVE0 = {"x": 0}                                # in the plot, on no bar, over half-hour 0
    OFF = {"x": None}                                # over the axis labels

    def _lit(self, *steps, table=True, before=None):
        """`before`: another day's marks lit before the steps."""
        src = "\n".join([
            "var on = {};",
            "var tbl = {_built: %s, style: {display: %s}, scrollWidth: 1, clientWidth: 1," % (
                json.dumps(table), json.dumps("flex" if table else "none")),
            "  querySelector: function () { return null; }};",
            "var canvas = {addEventListener: function (t, f) { on[t] = f; },"
            " closest: function () { return {querySelector: function () { return tbl; }}; }};",
            "var style = {textContent: ''}, document = {getElementById: function () { return style; }};",
            "function requestAnimationFrame(f) { f(); }",
            "var DS = [{_key: 'electricity_main_export', backgroundColor: '#8c564b'}, {_rate: true},",
            "          {_key: 'ev_charger', backgroundColor: '#e377c2'}];",
            "var step = null, chart = {chartArea: {left: 50, right: 450, top: 0, bottom: 300}, data: {datasets: DS},",
            "  scales: {x: {max: 1.5, getValueForPixel: function (px) { return (px - 50) / 200 - 0.5; }}},",
            "  getElementsAtEventForMode: function () {",
            "    return step.seg ? [{index: step.seg[0], datasetIndex: step.seg[1]}] : []; }};",
            "var state = {charts: {'2026-12-18': chart}, cur: {dayRows: {'2026-12-18': {chart: %s}}}};" %
            json.dumps(_day(False)),
            "\n".join(_fn(f) for f in ("tableKeys", "tableCols", "tablePick", "tableHolds", "tableCss",
                                        "hoverStyle", "hoverClear", "hoverShow", "bindHover")),
            "var hov = {day: null, key: null, seg: false};",
            ("hov = {day: '2026-12-17', key: '2026-12-17|5|ev_charger', seg: true}; style.textContent = 'x';"
             if before else ""),
            "bindHover(canvas, '2026-12-18');",
            "%s.forEach(function (s) {" % json.dumps(steps),
            "  var touch = Array.isArray(s); if (touch) s = s[0];",
            "  var e = {pointerType: touch ? 'touch' : 'mouse'};",
            "  if (s === 'leave') { on.pointerleave(e); return; }",
            "  step = s; e.offsetX = s.x == null ? 60 : 50 + 200 * s.x + 100; e.offsetY = s.x == null ? 320 : 100;",
            "  on.pointermove(e); });",
            "console.log(JSON.stringify([hov.key, style.textContent !== '']));"])
        return _node(src)

    def test_a_bar_lights_its_half_hour_and_meter(self):
        self.assertEqual(self._lit(self.BAR), ["2026-12-18|1|ev_charger", True])

    def test_off_the_bars_its_marks_stay(self):
        self.assertEqual(self._lit(self.BAR, self.ABOVE0), ["2026-12-18|1|ev_charger", True])
        self.assertEqual(self._lit(self.BAR, self.OFF), ["2026-12-18|1|ev_charger", True])

    def test_guard_the_next_bar_takes_over(self):
        self.assertEqual(self._lit(self.BAR, self.ABOVE0, self.BAR_EXP), ["2026-12-18|0|electricity_main_export", True])

    def test_out_of_the_chart_its_marks_stay(self):
        self.assertEqual(self._lit(self.BAR, "leave"), ["2026-12-18|1|ev_charger", True])

    def test_on_another_days_chart_its_table_shut_the_marks_go(self):
        self.assertEqual(self._lit(self.OFF, table=False, before=True), [None, False])

    def test_guard_on_another_days_chart_its_own_take_over(self):
        self.assertEqual(self._lit(self.ABOVE0, before=True), ["2026-12-18|0|null", True])

    def test_guard_before_any_bar_the_row_follows(self):
        self.assertEqual(self._lit(self.ABOVE0), ["2026-12-18|0|null", True])

    def test_guard_a_tap_off_the_bars_clears(self):
        self.assertEqual(self._lit([self.BAR], [self.OFF]), [None, False])

    def test_nothing_with_the_table_shut(self):
        self.assertEqual(self._lit(self.BAR, table=False), [None, False])


class TheChartAndTable(unittest.TestCase):
    """Guards on the wiring: the details box on a bar only (bars, not an area chart), each bar names its meter, and
    a rebuilt table, a shut one or a released chart clears the marks."""

    def test_the_details_box_on_a_bar_only(self):
        self.assertIn("interaction: {mode: 'index', intersect: !area}", _fn("buildChart"))
        self.assertIn("bindHover(canvas, day)", _fn("buildChart"))
        self.assertEqual(_fn("buildChart").count("_key: k"), 2)

    def test_the_marks_are_cleared(self):
        self.assertIn("hoverClear()", _fn("buildTable"))
        self.assertIn("hoverClear(day)", _fn("releaseChart"))
        self.assertIn("hoverClear(wrap.dataset.day)", _fn("toggleDay"))


if __name__ == "__main__":
    unittest.main()
