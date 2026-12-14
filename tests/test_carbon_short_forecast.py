"""
The Carbon Intensity card says when National Grid's forecast is short (14 Dec 2026, the user: "this morning it has 3
bars, usually it looks well into the future").

National Grid's forecast normally runs 48 hours ahead and is renewed each half-hour. It had not been renewed for two
days, so what they had ran out a half-hour at a time: EMT fetched it every 15 minutes, and the API itself answered
with three half-hours. The card drew them under "Next 48 hours" and said nothing, so it looked broken; and once the
forecast ran out it would have said "Could not load forecast. Check your postcode prefix", which was not the cause.

`carbonForecastNote` says how far the forecast reaches when that is under a day ahead, and that there is none when it
has run out; `processCarbonData` shows that in place of the postcode message when the API answered with no slots.

Discriminating: every test fails on the parent (no `carbonForecastNote`, no note, and the postcode message shown for
an empty forecast), except the one marked GUARD: a failed fetch still points at the postcode.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()


def _fn(name):
    i = PAGE.find("function %s(" % name)
    return "" if i < 0 else PAGE[i:PAGE.index("\n}\n", i) + 2]


# The elements processCarbonData touches when there are no slots
_DOM = """
var _els = {};
['carbon-loading', 'carbon-content', 'carbon-error', 'carbon-note', 'carbon-none'].forEach(function(id) {
  _els[id] = {style: {display: /note|none/.test(id) ? 'none' : ''}, textContent: ''};      // as the markup starts
});
var document = {getElementById: function(id) { return _els[id] || null; }};
function shown(id) { return _els[id].style.display !== 'none'; }
"""


def _slots(now_ms, first_ms, n):
    """n half-hours from first_ms, as the route gives them"""
    out = []
    for i in range(n):
        a = first_ms + i * 1800000
        out.append({"from": a, "to": a + 1800000, "intensity": 100, "index": "low"})
    return out


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheNote(unittest.TestCase):

    def _js(self, code):
        src = _DOM + _fn("carbonForecastNote") + "\n" + _fn("processCarbonData") + "\n" + code
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(src)
        try:
            r = subprocess.run(["node", fh.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(fh.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    NOW = 1765699200000          # 14 Dec 2025 08:00 UTC; any instant serves

    def _note(self, slots):
        return self._js("console.log(JSON.stringify(carbonForecastNote(%s, new Date(%d))));"
                        % (json.dumps([{"from": s["from"], "to": s["to"]} for s in slots]), self.NOW))

    def test_three_half_hours_left_say_how_far_it_reaches(self):
        got = self._note(_slots(self.NOW, self.NOW, 3))
        self.assertIn("reaches only", got)
        self.assertIn("National Grid", got)

    def test_a_forecast_two_days_ahead_says_nothing(self):
        self.assertEqual(self._note(_slots(self.NOW, self.NOW, 96)), "")

    def test_one_a_little_late_says_nothing(self):
        # a renewal an hour or two late still reaches well over a day ahead
        self.assertEqual(self._note(_slots(self.NOW, self.NOW, 90)), "")

    def test_none_left_says_there_is_none(self):
        got = self._js("console.log(JSON.stringify(carbonForecastNote([], new Date(%d))));" % self.NOW)
        self.assertIn("no forecast published", got)

    def test_an_empty_forecast_is_not_blamed_on_the_postcode(self):
        got = self._js("""
            processCarbonData({postcode: 'SW1A', slots: []});
            console.log(JSON.stringify({error: shown('carbon-error'), none: shown('carbon-none'),
                                        text: _els['carbon-none'].textContent}));""")
        self.assertFalse(got["error"])
        self.assertTrue(got["none"])
        self.assertIn("no forecast published", got["text"])

    def test_a_failed_fetch_still_points_at_the_postcode(self):
        # GUARD: passes on the parent too
        got = self._js("""
            processCarbonData({error: 'http_400'});
            console.log(JSON.stringify({error: shown('carbon-error'), none: shown('carbon-none')}));""")
        self.assertTrue(got["error"])
        self.assertFalse(got["none"])


class TheExpandedView(unittest.TestCase):

    def test_the_note_is_copied_to_the_expanded_view(self):
        i = PAGE.index("var _EXPAND_PARTS")
        carbon = PAGE[i:PAGE.index("};", i)].split("carbon:")[1].split("\n")[0]
        self.assertIn("'.carbon-note'", carbon)


if __name__ == "__main__":
    unittest.main()
