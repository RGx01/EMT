"""
Overview's Agile cards show the power under the prices (19 Nov 2026, the user: "on the overview page agile import
and agile export cards could we show the power history (split by import power/export power appropriately) on y2
axis?").

The 48-hour history card's readings (`_phData`, net kW, import positive) are drawn on each Agile card's own right-hand
axis: import's side on the import card, export's on the export card, averaged five minutes at a time over the 24 hours
before now. The hover adds the half-hour's average power. Without readings (no power sensor) the card is as it was.

Checked in the local preview on 19 Nov 2026 on a copy of a support database, its readings and Agile prices moved
forward 27 hours so the last 24 h had both: the import card's line in amber, the export card's in teal, a kW axis on
the right, light and dark; the hover "06:30–07:00 · 30.46p · Importing 12.80 kW avg".

Discriminating: every test failed on its parent tree, where none of it existed.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()


def _fn(n):
    i = PAGE.index("function " + n + "(")
    depth, j = 0, PAGE.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(PAGE[j], 0)
        if PAGE[j] == "}" and depth == 0:
            return PAGE[i:j + 1]
        j += 1


T0 = "Date.UTC(2026, 10, 18, 12)"            # 18 Nov 12:00Z; now 24 h later
NOW = "Date.UTC(2026, 10, 19, 12)"
ROWS = [  # 12:00:00 and 12:02:00 in one bucket (import 2 and 4 kW), 12:06 exporting 1.5 kW, one before t0, one after now
    {"captured_at": "2026-11-18T12:00:00", "net_kw": 2.0},
    {"captured_at": "2026-11-18T12:02:00", "net_kw": 4.0},
    {"captured_at": "2026-11-18T12:06:00", "net_kw": -1.5},
    {"captured_at": "2026-11-18T11:59:00", "net_kw": 9.0},
    {"captured_at": "2026-11-19T12:01:00", "net_kw": 9.0},
    {"captured_at": "2026-11-18T13:00:00", "net_kw": None},
]


@unittest.skipUnless(shutil.which("node"), "node not available")
class ThePower(unittest.TestCase):

    def _run(self, expr):
        js = "var AGILE_PW_BUCKET = 300000;\n" + "\n".join(
            _fn(n) for n in ("_agileMs", "_agilePowerSeries", "_agilePowerScale")) + \
            "\nconsole.log(JSON.stringify(" + expr + "));"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(js)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def _series(self, ch):
        return self._run("_agilePowerSeries(%s, %s, %s, %s, 300000)" % (json.dumps(ROWS), json.dumps(ch), T0, NOW))

    def test_import_is_the_positive_side_averaged_a_bucket_at_a_time(self):
        s = self._series("import")
        t0 = 1795003200000                                   # 18 Nov 2026 12:00Z
        self.assertEqual(s, [[t0, 3.0], [t0 + 300000, 0]])   # (2 + 4) / 2; the exporting bucket imports nothing

    def test_export_is_the_negative_side_turned_round(self):
        t0 = 1795003200000
        self.assertEqual(self._series("export"), [[t0, 0], [t0 + 300000, 1.5]])

    def test_the_axis_steps_in_round_kilowatts(self):
        self.assertEqual(self._run("_agilePowerScale([[0, 0.2]])"), {"max": 0.5, "step": 0.5})
        self.assertEqual(self._run("_agilePowerScale([[0, 3.2]])"), {"max": 4, "step": 1})
        self.assertEqual(self._run("_agilePowerScale([[0, 12.8]])"), {"max": 15, "step": 5})


@unittest.skipUnless(shutil.which("node"), "node not available")
class ThePlan(unittest.TestCase):
    """29 Dec 2026, the user: "show power at a greater frequency (same as the power cards)? possibly even the plan?" """

    _run = ThePower._run

    def _js(self, expr):
        return self._run("(function(){ " + "\n".join(_fn(n) for n in ("_agileNow", "_agilePlanSeries")) + expr + " })()")

    def test_now_moves_on_from_the_prices(self):
        """The line stopped at the last price fetch, up to 10 minutes back, whatever readings had come since."""
        got = self._js("var _agile = {now: '2026-11-19T12:00:00', at: Date.now() - 240000}; return _agileNow() - %s;" % NOW)
        self.assertTrue(240000 <= got < 250000, got)

    def test_the_plan_runs_from_now_to_the_charts_end(self):
        p = {"plan": {"power": {"imp": [["2026-11-19T11:30:00", 9], ["2026-11-19T12:10:00", 1.5], ["2026-11-19T12:30:00", 2],
                                        ["2026-11-19T13:00:00", 3]], "exp": []}}}
        t = 1795089600000                                    # 19 Nov 2026 12:00Z
        go = "return _agilePlanSeries(%s, '%s', %d, %d);"
        self.assertEqual(self._js(go % (json.dumps(p), "import", t + 900000, t + 3600000)),
                         [[t + 900000, t + 1800000, 1.5], [t + 1800000, t + 3600000, 2]])
        self.assertEqual(self._js(go % (json.dumps(p), "export", t, t + 3600000)), [])
        self.assertEqual(self._js(go % ("null", "import", t, t + 3600000)), [])

    def test_the_scale_has_the_plan_shown_or_not(self):
        d = _fn("_agileDraw")
        self.assertIn("_agilePowerScale(pw.concat(q.plan.map(", d)
        self.assertLess(d.index("_agilePowerScale("), d.index("_tdHidePlan"))


class TheCard(unittest.TestCase):

    def test_drawn_on_the_right_from_the_history_cards_readings(self):
        d = _fn("_agileDraw")
        parts = _fn("_agileParts")
        self.assertIn("_agilePowerSeries(typeof _phData !== 'undefined' ? _phData : [], ch, sp[0], now, AGILE_PW_BUCKET)", parts)
        self.assertIn("padR: pw.length || plan.length ? AGILE_PAD_R : 0", parts)       # no readings, no plan: no axis
        self.assertIn("ctx.fillText((+kv.toFixed(1)) + ' kW', PAD_L + CW + 4, y2(kv));", d)

    def test_the_hover_gives_the_half_hours_power_on_the_same_width(self):
        i = PAGE.index("cv.addEventListener('mousemove', function(e){\n    if (!_agile) return;")
        h = PAGE[i:PAGE.index("cv.addEventListener('mouseleave'", i)]
        self.assertIn("(r.width - AGILE_PAD_L - q.padR)", h)
        self.assertIn("(ch === 'export' ? 'Exporting ' : 'Importing ') + kw.toFixed(2) + ' kW avg'", h)

    def test_redrawn_when_the_readings_land_and_named_in_the_legend(self):
        i = PAGE.index("async function _phLoad()")
        self.assertIn("_agileRedraw();", PAGE[i:i + 800])
        self.assertIn("{{ 'Export' if ch == 'export' else 'Import' }} power (kW, right)", PAGE)


def _lum(c):
    v = [x / 255 for x in c]
    v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheLineStandsOutFromTheBars(unittest.TestCase):
    """31 Dec 2026, the user: "the import agile card future power dotted line isn't contrasty enough to be visible". Amber
    dashes on yellow bars. The card is drawn here with a recording canvas. Fails on the parent tree, which drew no edge."""

    def _strokes(self, ch, theme, surface):
        js = """
          var AGILE_PW_BUCKET = 60000, AGILE_PW_GAP = 900000, _tdHidePlan = false, _agile = {}, log = [], dash = [];
          var window = {}, document = {documentElement: {getAttribute: function () { return '%s'; }},
            getElementById: function (id) { return id.indexOf('canvas') < 0 ? {card: 1} : {
              getBoundingClientRect: function () { return {width: 900, height: 120}; }, getContext: function () { return ctx; }}; }};
          function getComputedStyle(el) { return {backgroundColor: el.card ? '%s' : ''}; }
          var ctx = {setLineDash: function (d) { dash = d; },
                     stroke: function () { log.push({c: this.strokeStyle, w: this.lineWidth, dash: dash.slice()}); }};
          ['scale', 'clearRect', 'fillText', 'fillRect', 'beginPath', 'moveTo', 'lineTo'].forEach(function (n) { ctx[n] = function () {}; });
          var H = 3600000, now = 24 * H;
          function _agilePrices() { return [['1970-01-02T00:00:00', 20], ['1970-01-02T00:30:00', 25]]; }
          function _agileParts() { return {now: now, t0: 0, span: 48 * H, padR: 40, pw: [[H, 3], [H + 60000, 4]],
                                           plan: [[now, now + H / 2, 5]]}; }
          """ % (theme, surface) + PAGE[PAGE.index("var AGILE_PAD_L"):PAGE.index("function _agileDraw")] + "\n".join(
            _fn(n) for n in ("_agileMs", "_agileHHMM", "_agileColor", "_agileExportColor", "_agilePowerScale", "_agileDraw")) + \
            "\n_agileDraw('%s'); console.log(JSON.stringify({log: log, line: AGILE_PW_COLOR['%s']}));" % (ch, ch)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(js)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_power_and_the_plan_are_edged_in_the_cards_colour(self):
        for theme, surface in (("dark", (26, 29, 39)), ("light", (255, 255, 255))):
            for ch in ("import", "export"):
                with self.subTest(theme=theme, ch=ch):
                    css = "rgb(%d, %d, %d)" % surface
                    out = self._strokes(ch, theme, css)
                    line = out["line"][1 if theme == "dark" else 0]
                    at = [i for i, s in enumerate(out["log"]) if s["c"] == line]
                    self.assertEqual(len(at), 2)                                   # the power, then the plan
                    for i in at:
                        under, over = out["log"][i - 1], out["log"][i]
                        self.assertEqual((under["c"], under["dash"]), (css, []))   # solid, so it shows between the dashes
                        self.assertGreaterEqual(under["w"], over["w"] + 2)         # a pixel or more each side
                    self.assertEqual([bool(out["log"][i]["dash"]) for i in at], [False, True])
                    a, b = sorted((_lum(surface), _lum([int(line[k:k + 2], 16) for k in (1, 3, 5)])))
                    self.assertGreater((b + 0.05) / (a + 0.05), 4.5)               # the line on its edge


if __name__ == "__main__":
    unittest.main()
