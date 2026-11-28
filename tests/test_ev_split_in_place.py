"""The EV Split switch redraws in place (28 Nov 2026, the user: the page went blank on a switch, until the
reload brought the new figures).

`EMT.setCarFigure` no longer reloads: it stores the choice, sets every switch on the page, and calls
`EMT.onCarChange`, which drops what is kept for the other view and refreshes as the data poll does — each
view keeping what is on screen until its new figures are drawn. The day rows' cache (`EMTDayRows`) gains
`reset()`: a fetch begun for the other view, finishing after the switch, keeps nothing.

Discriminating: both fail on the parent (`setCarFigure` reloaded; `EMTDayRows` had no reset).
"""
import json
import os
import re
import shutil
import subprocess
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()


def _block(start, end_marker):
    i = SRC.index(start)
    return SRC[i:SRC.index(end_marker, i) + len(end_marker)]


def _node(js):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not installed")
    r = subprocess.run([node, "-e", js], capture_output=True, text=True)
    if r.returncode:
        err = [l for l in r.stderr.splitlines() if "Error" in l] or r.stderr.strip().splitlines()[-1:]
        raise AssertionError("node: " + err[0][:300])
    return json.loads(r.stdout.strip().splitlines()[-1])


PRELUDE = """
var store = {}, calls = [], pending = [];
var localStorage = {getItem: function (k) { return k in store ? store[k] : null; },
                    setItem: function (k, v) { store[k] = String(v); },
                    removeItem: function (k) { delete store[k]; }};
var window = {}; var EMT = window.EMT = {car: 'octopus'};
EMT.carFigure = function () { return EMT.car; };
EMT.carQ = function () { return EMT.car === 'meter' ? '&car=meter' : ''; };
EMT.lsKey = function (n) { return n + '::i'; };
function apiUrl(u) { return u; }
function fetch(u) {
  calls.push(u);
  return new Promise(function (res) { pending.push(function (body) {
    res({status: 200, json: function () { return Promise.resolve(body); }}); }); });
}
"""


class TheDayRowsCache(unittest.TestCase):

    def test_a_fetch_begun_for_the_other_view_keeps_nothing(self):
        rows = _block("window.EMTDayRows = (function () {", "\n})();")
        got = _node(PRELUDE + rows + """
(async function () {
  var EMTDayRows = window.EMTDayRows;
  var p = EMTDayRows.get('t1');                       // begun for Octopus's view
  await new Promise(function (r) { setTimeout(r, 0); });
  EMT.car = 'meter'; EMTDayRows.reset();              // the switch moved
  pending.shift()({stats: {rows: [{year: 2026, month: 11, day: 25, meters: {}}]}});
  await new Promise(function (r) { setTimeout(r, 0); });
  pending.shift()({fingerprint: {history: 'h', epoch: 'e', config: 'c', days: {}}});
  await p;
  console.log(JSON.stringify({keys: Object.keys(store), first: calls[0]}));
})();
""")
        self.assertEqual(got["first"], "/api/energy?resolution=day&kind=all&fields=stats")
        self.assertEqual(got["keys"], [], "the other view's rows were kept")


class TheSwitch(unittest.TestCase):

    def test_it_redraws_in_place_and_sets_every_switch(self):
        fn = _block("EMT.setCarFigure = function (v) {", "\n};")
        got = _node(PRELUDE + """
var reloaded = 0, changed = 0;
var location = {reload: function () { reloaded++; }};
var inputs = [{checked: true}, {checked: true}];
var document = {querySelectorAll: function (q) { return q === '.emt-switch input' ? inputs : []; }};
EMT.onCarChange = function () { changed++; };
""" + fn + """
EMT.setCarFigure('meter');
console.log(JSON.stringify({reloaded: reloaded, changed: changed, stored: store['emt_car_figure::i'],
                            checked: inputs.map(function (i) { return i.checked; })}));
""")
        self.assertEqual(got, {"reloaded": 0, "changed": 1, "stored": "meter", "checked": [False, False]})

    def test_GUARD_the_change_drops_every_cache_of_the_other_view(self):
        """What onCarChange drops: the day rows, the brackets (by day and by half-hour), and the Billing
        tab's months when it is not on screen; the view on screen refreshes as the data poll does."""
        fn = _block("EMT.onCarChange = function () {", "\n};")
        for want in ("EMTDayRows.reset()", "barBrDays = null", "barBrHHKey = null", "_refreshIfChanged(true)",
                     "EMTBilling.refresh()"):
            self.assertIn(want, fn)
        self.assertNotIn("location.reload", fn)


if __name__ == "__main__":
    unittest.main()
