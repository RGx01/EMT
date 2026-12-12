"""
12 Dec 2026 (the user): the dark theme's grey text was not a readable contrast. `--muted` was #6b7080, 3.4:1 on
`--surface` (#1a1d27), under the 4.5:1 small text needs; it is #9399a8 now, 5.9:1, and the chart text colours that
spelt the old grey out (axis labels, tooltips, the log's debug lines) follow it. Lines, patterns and markers keep it.

The contrast is computed from base.html's own variables, so a later change that dims the grey fails here.

Discriminating: the first and third fail on the parent tree; the second (a step below the main text) is a GUARD.
"""
import os
import re
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_T = os.path.join(_ROOT, "web", "templates")


def _read(*p):
    with open(os.path.join(_T, *p), encoding="utf-8") as f:
        return f.read()


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    x, y = sorted((_lum(a), _lum(b)))
    return (y + 0.05) / (x + 0.05)


def _theme(name):
    block = re.search(r'\[data-theme="%s"\]\s*\{(.*?)\}' % name, _read("base.html"), re.S).group(1)
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", block))


class DarkMutedContrast(unittest.TestCase):

    def test_grey_text_reads_on_every_dark_background(self):
        v = _theme("dark")
        for bg in ("surface", "bg", "border"):          # the border shade is a hover's and a header's background
            self.assertGreaterEqual(_ratio(v["muted"], v[bg]), 4.5, bg)

    def test_still_a_step_below_the_main_text(self):
        v = _theme("dark")
        self.assertGreaterEqual(_ratio(v["text"], v["muted"]), 2)

    def test_chart_text_follows_the_grey(self):
        for f, s in (("charts.html", "axisC:  dark ? '#9399a8'"), ("charts.html", "tooltipBody: dark ? '#9399a8'"),
                     ("billing_module.html", "axisC: d ? '#9399a8'"), ("heatmap_module.html", "dark() ? '#9399a8'"),
                     ("insights.html", "textC  = isDark ? '#9399a8'"), ("live_power.html", "txt = dark ? '#9399a8'"),
                     ("live_power.html", "text:   isDark ? '#9399a8'"), ("logs.html", ".log-debug   { color: #9399a8; }")):
            self.assertIn(s, _read(f), f)


if __name__ == "__main__":
    unittest.main()
