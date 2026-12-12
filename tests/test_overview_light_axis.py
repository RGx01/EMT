"""
12 Dec 2026 (the user): Overview's 48-hour power history drew its light-theme axis text in #9ca3af, 2.5:1 on white;
it is #555566, the grey of Overview's other chart (#350).

The same PR rounded the billing day charts' rate-line corners. The user had them taken out the same day: drawing the
line in Chart.js's place lost its hover marker, and Agile's half-hourly steps looked wavy. The rate lines are
Chart.js's own `stepped: 'before'` again, drawn by Chart.js.

Discriminating: the second test fails on #350's tree (the first is a GUARD there, and fails before it).
"""
import os
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(_ROOT, "web", "templates", name), encoding="utf-8") as f:
        return f.read()


class OverviewLightAxis(unittest.TestCase):

    def test_overview_light_axis_text_reads(self):
        self.assertIn("text:   isDark ? '#9399a8' : '#555566',", _read("live_power.html"))


class BillingRateLines(unittest.TestCase):

    def test_chart_js_draws_the_rate_lines(self):
        b = _read("billing_module.html")
        self.assertIn("stepped: 'before'", b)
        self.assertNotIn("roundSteps", b)
        self.assertNotIn("beforeDatasetDraw", b)
        self.assertIn("plugins: [plotBg, EMT.nowPlugin(", b)


if __name__ == "__main__":
    unittest.main()
