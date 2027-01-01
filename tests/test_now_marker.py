"""
The now marker (8 Dec 2026, the user): on a chart whose x axis is time — Usage Stats' bars and running totals,
Billing's day charts, the Overview's today-against-yesterday lines — a dashed line where now falls, inside the
current half-hour, day, month or year bar in proportion to how far through it we are; drawn when the chart
draws, and again each half-hour.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*p):
    with open(os.path.join(_ROOT, *p), encoding="utf-8") as f:
        return f.read()


BASE = _read("web", "templates", "base.html")
CHARTS = _read("web", "templates", "charts.html") + _read("web", "templates", "_where_from.html")
BILLING = _read("web", "templates", "billing_module.html")
LIVE = _read("web", "templates", "live_power.html")


def _js_fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and depth == 0:
            return src[i:j + 1]
        j += 1


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheBarsPosition(unittest.TestCase):
    """barNowX under node, on a stand-in category axis: bar i centred at 100 + 20 i, 20 px wide."""

    def _x(self, pd, now_local=None, now_ms=None, bar_w=None):
        src = "\n".join([
            "var EMT = {nowLocal: function () { return %s; }};" % json.dumps(now_local or {"ymd": "", "min": 0}),
            "var barBlockMinutes = 30;",
            "Date.now = function () { return %s; };" % json.dumps(now_ms or 0),
            _js_fn(CHARTS, "barDayNo"), _js_fn(CHARTS, "barAcross"), _js_fn(CHARTS, "barNowX"),
            "var chart = {data: {datasets: %s}, getDatasetMeta: function (k) { return this._meta[k]; }, _meta: %s,"
            " scales: {x: {getPixelForValue: function (i) { return 100 + 20 * i; },"
            " left: 90, right: 90 + 20 * %d}}};" % (json.dumps([{}] if bar_w else []),
                                                   json.dumps([{"type": "bar", "data": [
                                                       {"x": 100 + 20 * i, "width": bar_w}
                                                       for i in range(len(pd["labels"]))]}] if bar_w else []),
                                                   len(pd["labels"])),
            "console.log(JSON.stringify(barNowX(chart, %s)));" % json.dumps(pd)])
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    MONTHS = {"labels": ["Oct", "Nov", "Dec"], "aggList": [{}, {}, {}],
              "bucketRanges": [{"from": "2026-10-03", "to": "2026-11-03"},
                               {"from": "2026-11-03", "to": "2026-12-03"},
                               {"from": "2026-12-03", "to": "2027-01-03"}]}

    def test_a_month_bar_by_how_far_through_it(self):
        # 8 Dec 18:00 in a 3 Dec – 3 Jan billing month: 5.75 of 31 days across the third bar (left edge 130)
        x = self._x(self.MONTHS, {"ymd": "2026-12-08", "min": 18 * 60})
        self.assertAlmostEqual(x, 130 + 20 * 5.75 / 31, places=6)

    def test_a_spans_last_month_by_the_whole_month(self):
        """Regression (8 Dec 2026, the user): Span clips its bars to the span, and a span to now ends December
        on 9 Dec, so 8 Dec 18:00 read as 97% through it, past the bar. The whole month is the period."""
        pd = {"labels": ["Nov", "Dec"], "aggList": [{}, {}],
              "bucketRanges": [{"from": "2026-11-01", "to": "2026-12-01"},
                               {"from": "2026-12-01", "to": "2026-12-09"}],
              "nowRanges": [{"from": "2026-11-01", "to": "2026-12-01"},
                            {"from": "2026-12-01", "to": "2027-01-01"}]}
        x = self._x(pd, {"ymd": "2026-12-08", "min": 18 * 60})
        self.assertAlmostEqual(x, 110 + 20 * 7.75 / 31, places=6)

    def test_span_gives_its_months_and_years_whole(self):
        f = _js_fn(CHARTS, "barSpanData")
        self.assertIn("nowRanges: months.map(function(m) { var f = m + '-01'; return {from: f, to: barAddMonth(f)}; })", f)
        self.assertIn("nowRanges: years.map(", f)
        self.assertIn("'nowRanges'", CHARTS[CHARTS.index("var BAR_ZOOM_LISTS"):][:200])   # zoom slices it too

    def test_across_the_bar_as_drawn(self):
        """Regression (8 Dec 2026, the user): a bar is narrower than its slot — 10 px of 20 here — so the
        fraction is of the bar: 8 Dec 18:00 in December sits 25% across the drawn bar, not on its left edge."""
        pd = {"labels": ["Nov", "Dec"], "aggList": [{}, {}],
              "bucketRanges": [{"from": "2026-11-01", "to": "2026-12-01"},
                               {"from": "2026-12-01", "to": "2027-01-01"}]}
        x = self._x(pd, {"ymd": "2026-12-08", "min": 18 * 60}, bar_w=10)
        self.assertAlmostEqual(x, 120 - 5 + 10 * 7.75 / 31, places=6)

    def test_none_where_now_has_no_bar(self):
        self.assertIsNone(self._x(self.MONTHS, {"ymd": "2027-02-01", "min": 0}))

    def test_a_half_hour_by_its_own_utc_start(self):
        """HH: the row whose `slot` holds now, however the clock change labelled it."""
        pd = {"isHH": True, "labels": ["17:00", "17:30", "18:00"],
              "aggList": [{"slot": "2026-12-08T17:00:00"}, {"slot": "2026-12-08T17:30:00"},
                          {"slot": "2026-12-08T18:00:00"}]}
        import calendar
        t = calendar.timegm((2026, 12, 8, 17, 45, 0)) * 1000          # 15 of the 30 minutes
        self.assertAlmostEqual(self._x(pd, now_ms=t), 120 - 10 + 0.5 * 20, places=6)

    def test_GUARD_another_days_half_hours_have_none(self):
        pd = {"isHH": True, "labels": ["17:00"], "aggList": [{"slot": "2026-12-07T17:00:00"}]}
        import calendar
        self.assertIsNone(self._x(pd, now_ms=calendar.timegm((2026, 12, 8, 17, 10, 0)) * 1000))


class ThePages(unittest.TestCase):

    def test_one_marker_for_every_page(self):
        for name in ("EMT.nowLocal = function", "EMT.drawNow = function", "EMT.nowPlugin = function",
                     "EMT.onHalfHour = function"):
            self.assertIn(name, BASE)

    def test_usage_stats_bars_and_running_totals(self):
        self.assertIn("EMT.nowPlugin(function(ch) { return barNowX(ch, pd); })", CHARTS)
        acc = CHARTS[CHARTS.index("barAccCharts.push(new Chart("):]
        self.assertIn("EMT.nowPlugin(", acc[:1500])
        self.assertIn("Math.max(s.life[s.life.length - 1].x, barAccNowValue())", CHARTS)   # Lifetime runs to now

    def test_billing_marks_today_alone(self):
        self.assertIn("return day === nl.ymd ? ch.scales.x.getPixelForValue(nl.min / d.block_minutes - 0.5) : null;",
                      BILLING)

    def test_the_overview_lines_use_it(self):
        self.assertIn("EMT.drawNow(g, X(nowMin), padT, h - padB, !big)", LIVE)

    def test_each_half_hour_the_charts_draw_again(self):
        self.assertIn("EMT.onHalfHour(", CHARTS)
        self.assertIn("EMT.onHalfHour(", BILLING)


if __name__ == "__main__":
    unittest.main()
