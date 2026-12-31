"""
Usage Stats' table (29 Dec 2026, the user): the edges of the hover's last box stayed on screen in Safari at 90% zoom
until the mouse crossed the cell, and rows showed through between the pinned header and its Totals.

Safari paints a cell's inset box over a shared (collapsed) border and clears less than that when the row is not on a
whole pixel, so each cell has a border of its own. The header and Totals were pinned apart, the Totals at a fixed
33px under a header about 30px tall, so they are now pinned as one block.

Discriminating: each fails on the parent. They read the stylesheet; the painting itself was checked in WebKit by hand.
"""
import os
import re
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8") as _f:
    CHARTS = _f.read()
RULES = re.findall(r"^\s*(#bar-table[^{}]*?)\s*\{([^{}]*)\}", CHARTS, re.M)


class TheUsageTable(unittest.TestCase):

    def test_each_cell_has_its_own_border(self):
        own = [b for s, b in RULES if s == "#bar-table"]
        self.assertTrue(any("border-collapse: separate" in b and "border-spacing: 0" in b for b in own))
        tag = re.search(r'<table id="bar-table"[^>]*>', CHARTS).group(0)
        self.assertNotIn("collapse:collapse", tag.replace(" ", ""))      # an inline style would win

    def test_the_header_and_totals_are_pinned_as_one(self):
        pinned = [s for s, b in RULES if re.search(r"position:\s*sticky", b) and ".bar-cmp-split" not in s]
        self.assertEqual(pinned, ["#bar-table thead"])

    def test_pointing_at_the_totals_keeps_them_opaque(self):
        """The rows' see-through hover colour is for the body: on the pinned Totals the rows showed through it."""
        hover = [s for s, _ in RULES if "tr:hover" in s]
        self.assertEqual(hover, ["#bar-table tbody tr:hover td"])


if __name__ == "__main__":
    unittest.main()
