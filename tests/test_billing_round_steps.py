"""
12 Dec 2026 (the user): the billing day charts' rate lines round their corners where the rate changes, and
Overview's chart axis text in the light theme is readable.

- **Rounded steps.** Chart.js's `stepped` line has square corners and no radius. The rate datasets keep
  `stepped: 'before'` (data, hover, legend unchanged); a plugin draws each in its place with `arcTo` corners and
  returns false so Chart.js's square steps are not drawn. Its vertices are Chart.js's own for 'before' — across at
  the old rate to the next point's x, then up or down — a gap ends a run, and a vertex on a straight line is no
  corner. A corner's radius is 6 px, or half the shorter side where a rate moves a little.
- **Overview's light axis text** was #9ca3af, 2.5:1 on white; it is #555566, the other Overview chart's.

Checked in the local preview on 12 Dec 2026 (the billing charts; Overview's colour read from `_phGetTheme`, the
preview having no live readings to draw).

Discriminating: every test fails on the parent tree.
"""
import json
import os
import shutil
import subprocess
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(_ROOT, "web", "templates", name), encoding="utf-8") as f:
        return f.read()


BILL = _read("billing_module.html")
LIVE = _read("live_power.html")


def _fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", i)
    while True:
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1


def _node(expr):
    js = "\n".join([_fn(BILL, "stepRuns"), _fn(BILL, "cornerR"), "console.log(JSON.stringify(%s));" % expr])
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class RoundedSteps(unittest.TestCase):

    def test_the_vertices_are_chart_js_stepped_before(self):
        # 5p, 5p, 30p, (no rate), 12p, 12p: across at 5p to the third point's x, up to 30p; a gap; a flat run
        pts = [{"x": 0, "y": 100}, {"x": 10, "y": 100}, {"x": 20, "y": 40}, {"x": 30, "y": None, "skip": True},
               {"x": 40, "y": 70}, {"x": 50, "y": 70}]
        self.assertEqual(_node("stepRuns(%s)" % json.dumps(pts)),
                         [[[0, 100], [20, 100], [20, 40]], [[40, 70], [50, 70]]])

    def test_a_step_up_and_back_has_four_corners(self):
        pts = [{"x": 0, "y": 100}, {"x": 10, "y": 40}, {"x": 20, "y": 100}]
        self.assertEqual(_node("stepRuns(%s)" % json.dumps(pts)),
                         [[[0, 100], [10, 100], [10, 40], [20, 40], [20, 100]]])

    def test_a_small_change_gets_a_small_corner(self):
        self.assertEqual(_node("cornerR([0, 100], [20, 100], [20, 40], 6)"), 6)
        self.assertEqual(_node("cornerR([0, 100], [20, 100], [20, 97], 6)"), 1.5)       # 3 px of rise


class ThePage(unittest.TestCase):

    def test_the_plugin_draws_the_rate_lines_in_their_place(self):
        self.assertIn("plugins: [plotBg, roundSteps, EMT.nowPlugin(", _fn(BILL, "buildChart"))
        i = BILL.index("var roundSteps = {id: 'emtRoundSteps', beforeDatasetDraw:")
        plugin = BILL[i:BILL.index("}};", i)]
        self.assertIn("if (!ds._rate) return;", plugin)
        self.assertIn("ctx.arcTo(", plugin)
        self.assertIn("return false;", plugin)
        self.assertIn("ctx.setLineDash(ds.borderDash || [])", plugin)       # a dashed rate line stays dashed

    def test_overview_light_axis_text_reads(self):
        self.assertIn("text:   isDark ? '#9399a8' : '#555566',", _fn(LIVE, "_phGetTheme"))


if __name__ == "__main__":
    unittest.main()
