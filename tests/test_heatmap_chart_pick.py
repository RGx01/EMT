"""
A click on a Charts heatmap picks the cell; the pricing panel opens only for an estimate (2 Dec 2026, the user).

A click on any cell of the Charts heatmaps opened the half-hour's pricing panel (kWh, bill, rate, export) — on the
gCO2 and gCO2/kWh views too, where it said nothing about carbon. Now, as in EMT-Lite, a click (or tap) picks the
cell: outlined, its details shown. On the kWh view only, an estimate — a half-hour whose import or export is not
final — is hatched (amber while it waits to settle, red once it needs a look) and a click on it, or on a missing
half-hour, opens its panel and the way to Data Management; a click on a day bar opens the day's menu if the day
has any of them. The carbon views have none of it (the user: "Carbon charts don't need the new treatment").
Data Management's heatmap is unchanged.

The decision is `chartClick` and `estimateOf` in heatmap_module.html, run here under node.

Discriminating: every test fails on the parent tree, where neither function exists and the click handler opened the
panel for every cell, except test_data_management_click_is_unchanged, a GUARD.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEATMAP = open(os.path.join(_ROOT, "web", "templates", "heatmap_module.html"), encoding="utf-8").read()


def _fn(name):
    i = HEATMAP.index("function %s(" % name)
    depth, j = 0, HEATMAP.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(HEATMAP[j], 0)
        if HEATMAP[j] == "}" and depth == 0:
            return HEATMAP[i:j + 1]
        j += 1


def _var(name):
    i = HEATMAP.index("var %s = " % name)
    return HEATMAP[i:HEATMAP.index(";", i) + 1]


CELL = {"kwh": 0.4, "imp": 0.4, "exp": 0.0, "co2": 60.0, "int": 150, "starts": ["2026-11-28T00:00:00"]}
CASES = {
    "settled": dict(CELL, bill="applied", export="none"),
    "kwh_waiting": dict(CELL, bill="estimate_cad", export="none"),
    "cost_waiting": dict(CELL, bill="estimate_dcc", export="none"),
    "split_waiting": dict(CELL, bill="split_pending", export="none"),
    "export_waiting": dict(CELL, bill="applied", export="waiting"),
    "overdue": dict(CELL, bill="overdue", export="none"),
    "abandoned": dict(CELL, bill="abandoned", export="none"),
    "flagged": dict(CELL, bill="flagged", export="none"),
    "export_no_data": dict(CELL, bill="applied", export="no_data"),
    "emt_split": dict(CELL, bill="applied_emt_split", export="none"),   # the cost is Octopus's: not an estimate
    "no_states": dict(CELL),                                            # not an Octopus account
    "missing": {"kwh": None, "co2": None, "int": None, "missing": 1, "starts": ["2026-11-28T00:30:00"]},
}


@unittest.skipUnless(shutil.which("node"), "node not available")
class ChartsClick(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        src = "\n".join([_var("EST_WAIT"), _var("EST_LOOK"), _fn("isMissing"), _fn("estimateOf"), _fn("chartClick")])
        src += """
var CASES = %s, out = {};
Object.keys(CASES).forEach(function (k) {
  var c = CASES[k];
  out[k] = {est: estimateOf(c, 'kwh'), estCo2: estimateOf(c, 'co2'),
            kwh: chartClick('kwh', c, false), co2: chartClick('co2', c, false),
            intensity: chartClick('intensity', c, false),
            dayKwh: chartClick('kwh', null, true, [CASES.settled, c, null]),
            dayCo2: chartClick('co2', null, true, [CASES.settled, c, null])};
});
console.log(JSON.stringify(out));
""" % json.dumps(CASES)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        if r.returncode:
            raise AssertionError(r.stderr)
        cls.out = json.loads(r.stdout)

    def test_carbon_views_never_open_the_pricing_panel(self):
        for k, o in self.out.items():
            self.assertEqual((o["co2"], o["intensity"], o["dayCo2"]), ("pick", "pick", "pick"), k)

    def test_carbon_views_hatch_nothing(self):
        for k, o in self.out.items():
            self.assertIsNone(o["estCo2"], k)

    def test_a_settled_kwh_cell_is_picked(self):
        for k in ("settled", "emt_split", "no_states"):
            self.assertEqual((self.out[k]["est"], self.out[k]["kwh"]), (None, "pick"), k)

    def test_every_estimate_is_hatched_and_opens_its_panel(self):
        for k in ("kwh_waiting", "cost_waiting", "split_waiting", "export_waiting"):
            self.assertEqual((self.out[k]["est"], self.out[k]["kwh"]), ("wait", "panel"), k)
        for k in ("overdue", "abandoned", "flagged", "export_no_data"):
            self.assertEqual((self.out[k]["est"], self.out[k]["kwh"]), ("look", "panel"), k)

    def test_a_missing_half_hour_opens_its_missing_panel(self):
        self.assertEqual(self.out["missing"]["kwh"], "missing")

    def test_a_day_bar_opens_the_day_only_with_an_estimate_or_a_gap(self):
        for k, o in self.out.items():
            want = "pick" if k in ("settled", "emt_split", "no_states") else "day"
            self.assertEqual(o["dayKwh"], want, k)



class TheClickHandler(unittest.TestCase):
    """The page's click listener, read from the source: the Charts branch first, Data Management's after it."""

    def test_the_click_handler_asks_chartClick_on_charts(self):
        click = HEATMAP[HEATMAP.index("row.addEventListener('click'"):]
        click = click[:click.index("row.addEventListener('contextmenu'")]
        self.assertLess(click.index("if (!isData())"), click.index("openPanel("))
        self.assertIn("chartClick(state.metric", click)

    def test_data_management_click_is_unchanged(self):
        # GUARD: after the Charts branch, Data Management's click still opens the half-hour's panel
        click = HEATMAP[HEATMAP.index("row.addEventListener('click'"):]
        click = click[:click.index("row.addEventListener('contextmenu'")]
        tail = click[click.index("tipEl().style.display = 'none';\n      if (state.dragEnded) return;"):]
        self.assertIn("openPanel(h.starts, h.day + ' ' + h.label);", tail)


if __name__ == "__main__":
    unittest.main()
