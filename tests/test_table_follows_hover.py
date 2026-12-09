"""
The table follows the hover (9 Dec 2026, the user): hovering Usage Stats' bars lights the bar's row in the table,
the column of the segment under the pointer and the cell where they meet, and the table glides to the row; cleared
when the pointer leaves. Rate brackets' rows are brackets: there the segment's bracket is the row.

Discriminating: none of these functions or attributes exists on the parent.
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


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheMarks(unittest.TestCase):

    def _css(self, row, k, color):
        return _node(_js_fn(CHARTS, "barHoverCss") +
                     "\nconsole.log(JSON.stringify(barHoverCss(%s, %s, %s)));" % (
                         json.dumps(row), json.dumps(k), json.dumps(color)))

    def test_the_row_the_column_and_where_they_meet(self):
        css = self._css("5", 3, "#9467bd")
        self.assertIn('#bar-table tr[data-row="5"] > td{', css)
        self.assertIn("#bar-table tr > :nth-child(3){", css)
        self.assertIn('#bar-table tr[data-row="5"] > td:nth-child(3){', css)
        self.assertIn("box-shadow:inset 0 0 0 2px #9467bd", css)

    def test_over_the_cells_own_backgrounds(self):
        """A background image, not a colour: the stripes stay, and the sticky header stays opaque."""
        css = self._css("5", 3, "#9467bd")
        self.assertIn("background-image:linear-gradient(", css)
        self.assertNotIn("background:", css)

    def test_above_a_bar_the_row_alone(self):
        css = self._css("5", 0, None)
        self.assertIn('tr[data-row="5"]', css)
        self.assertNotIn("nth-child", css)

    def test_a_bracket_row_key_and_a_stray_colour(self):
        css = self._css('import:"11', 0, None)
        self.assertIn('tr[data-row="import:\\"11"]', css)
        css = self._css("2", 2, "red;} body{display:none")
        self.assertNotIn("display:none", css)
        self.assertIn("inset 0 0 0 2px var(--text)", css)

    def test_nothing_is_nothing(self):
        self.assertEqual(self._css(None, 0, None), "")


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheScroll(unittest.TestCase):

    def _to(self, *a):
        return _node(_js_fn(CHARTS, "barHoverScrollTo") +
                     "\nconsole.log(JSON.stringify(barHoverScrollTo(%s)));" % ",".join(json.dumps(x) for x in a))

    def test_the_row_centred_below_the_sticky_header(self):
        # a 300 px view, its header 70 px: 230 px left; a 30 px row 600 px down is centred at 70 + 100
        self.assertEqual(self._to(0, 600, 30, 70, 300), 600 - 70 - 100)

    def test_from_where_it_is_scrolled_to(self):
        self.assertEqual(self._to(400, 200, 30, 70, 300), 400 + 200 - 70 - 100)

    def test_never_above_the_top(self):
        self.assertEqual(self._to(0, 80, 30, 70, 300), 0)


@unittest.skipUnless(shutil.which("node"), "node not available")
class ThePick(unittest.TestCase):
    """barHoverPick on a stand-in chart: bar 2 under the pointer, its dataset 1 the segment."""

    def _pick(self, brackets=False, both=False, seg=True, ds=None, x=150):
        ds = ds or [{"_col": "imp_main"}, {"_col": "imp_ev", "_bracket": 11, "_side": "export"}]
        src = "\n".join([
            "function barBrackets() { return %s; }" % json.dumps(brackets),
            "function barBrBoth() { return %s; }" % json.dumps(both),
            _js_fn(CHARTS, "barBrRowKey"), _js_fn(CHARTS, "barHoverPick"),
            "var chart = {chartArea: {left: 100, right: 500, top: 10, bottom: 300}, data: {datasets: %s},"
            " getElementsAtEventForMode: function (e, mode, o) {"
            "  if (mode === 'nearest') return %s;"
            "  return [{index: 2, datasetIndex: 0}]; }};" % (
                json.dumps(ds),
                json.dumps([{"index": 2, "datasetIndex": 1,
                             "element": {"options": {"backgroundColor": "#9467bd"}}}] if seg else [])),
            "console.log(JSON.stringify(barHoverPick(chart, {offsetX: %d, offsetY: 100})));" % x])
        return _node(src)

    def test_the_bar_and_its_segment(self):
        self.assertEqual(self._pick(), {"row": "2", "col": "imp_ev", "color": "#9467bd"})

    def test_above_a_bar_the_row_alone(self):
        self.assertEqual(self._pick(seg=False), {"row": "2", "col": None, "color": None})

    def test_outside_the_plot_nothing(self):
        self.assertIsNone(self._pick(x=50))

    def test_a_bracket_is_its_own_row(self):
        self.assertEqual(self._pick(brackets=True), {"row": "11", "col": None, "color": "#9467bd"})
        self.assertEqual(self._pick(brackets=True, both=True)["row"], "export:11")
        self.assertIsNone(self._pick(brackets=True, seg=False))


class TheTablesCarryTheirKeys(unittest.TestCase):
    """The rows and columns the marks name (guards on the markup the builders write)."""

    def test_rows_by_bar_and_columns_by_key(self):
        main = _js_fn(CHARTS, "barBuildTable")
        self.assertIn("'<tr data-row=\"' + i + '\">", main)
        self.assertIn("'<th data-col=\"' + c.key + '\">'", main)
        self.assertIn('data-col="total"', main)
        self.assertIn("data-row=", _js_fn(CHARTS, "barSolarBuildTable"))
        self.assertIn("barBrRowKey(side, n)", _js_fn(CHARTS, "barBrTableRows"))

    def test_each_segment_names_its_column(self):
        ds = _js_fn(CHARTS, "barGetDatasets")
        for col in ("'imp_'", "'standing'", "'co2_exp'", "'exp'", "'total'"):
            self.assertIn(col, ds)
        self.assertIn("_col: seg.site ? 'total' : seg.key", _js_fn(CHARTS, "barSolarDatasets"))

    def test_a_rebuilt_table_clears_the_marks(self):
        self.assertIn("barHoverClear()", _js_fn(CHARTS, "barBuildTable"))
        self.assertIn("barHoverClear()", _js_fn(CHARTS, "barAccBuildTable"))
