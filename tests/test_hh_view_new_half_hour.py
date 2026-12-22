"""
Usage Stats' HH view and a new half-hour (22 Dec 2026, the user: "in HH mode the chart does not update as the tick
goes over the next HH", on Solar yield).

The HH view's rows are fetched apart from the days' (barLoadHH), and only when barHHDataDate is not the day shown.
The refresh 90 s after each boundary, and a tab opened again past the 5-minute TTL, go through barInit and
_barFetchFresh, which noted the new change token without dropping the HH rows: the next poll found the token
unchanged, and the half-hour stayed off the chart. In a background tab only that refresh runs, so Solar yield,
whose figure lands after it, was swallowed by the next one.

The page's own functions run in node over a stand-in server. Discriminating unless labelled GUARD.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()


def _fn(name):
    """An async function's whole text, by matching its braces."""
    i = PAGE.index("async function " + name + "(")
    depth, j = 0, PAGE.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(PAGE[j], 0)
        if depth == 0:
            return PAGE[i:j + 1]
        j += 1


_SETUP = """
var server = {token: 'v1', hh: 'rows1'}, hhFetches = 0, drawn = null;
var barInited = true, barData = [1], barLastFetch = 0, BAR_TTL_MS = 300000, _lastDataVersion = 'v1';
var barHHDate = '2026-12-22', barHHDataDate = '2026-12-22', barHHRows = 'rows1';
var _refreshInFlight = false, _activeChart = 'bar', chartsLoaded = {};
var EMT = {carFigure: function () { return 'octopus'; }};
var EMTDayRows = {get: async function () { return {rows: [1]}; }, peek: function () { return null; }};
async function _fetchDataVersion() { return server.token; }
function _applyBarJson(j) { barData = j.rows; barInited = true; if (j.data_version) _lastDataVersion = j.data_version; }
function barInitSplit() {} function _setBarLoading() {} function _refreshSettleNote() {}
function _captureChartScroll() {} function _restoreChartScroll() {}
async function barLoadHH() { hhFetches++; barHHRows = server.hh; barHHDataDate = barHHDate; barRender(); }
function barRender() { if (barHHDataDate !== barHHDate) { barLoadHH(); return; } drawn = barHHRows; }
var settle = function () { return new Promise(function (r) { setTimeout(r, 5); }); };
// scheduleChartRefresh's, on this tab
async function after90s() { barLastFetch = 0; await barInit(); await settle(); }
async function poll() { await _refreshIfChanged(false); await settle(); }
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class HHViewNewHalfHour(unittest.TestCase):
    def _run(self, steps):
        js = (_SETUP + "\n".join(_fn(n) for n in ("_barFetchFresh", "barInit", "_refreshIfChanged")) +
              "\n(async function () {" + steps +
              "\nconsole.log(JSON.stringify({drawn: drawn, fetches: hhFetches}));})();")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w") as f:
                f.write(js)
            out = subprocess.run(["node", p], capture_output=True, text=True, timeout=60)
        if out.returncode:
            raise AssertionError(out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_the_refresh_after_a_boundary_draws_the_new_half_hour(self):
        r = self._run("server = {token: 'v2', hh: 'rows2'}; await after90s();")
        self.assertEqual(r["drawn"], "rows2")

    def test_a_background_tab_is_up_to_date_when_it_comes_back(self):
        """Hidden, the poll does not run: the yield lands, the next boundary's refresh notes it, the tab is shown."""
        r = self._run("server = {token: 'v2', hh: 'block'}; await after90s();"
                      "server = {token: 'v3', hh: 'block+yield'}; await after90s(); await poll();")
        self.assertEqual(r["drawn"], "block+yield")

    def test_a_tab_opened_again_after_the_ttl_draws_the_new_half_hour(self):
        r = self._run("server = {token: 'v2', hh: 'rows2'}; barLastFetch = Date.now() - BAR_TTL_MS - 1;"
                      "await barInit(); await settle(); await poll();")
        self.assertEqual(r["drawn"], "rows2")

    def test_guard_the_poll_draws_the_new_half_hour(self):
        """GUARD: this path was right before."""
        r = self._run("server = {token: 'v2', hh: 'rows2'}; await poll();")
        self.assertEqual(r["drawn"], "rows2")

    def test_guard_unchanged_data_is_not_fetched_again(self):
        """GUARD: with nothing new, the half-hours are not asked for again."""
        r = self._run("await after90s(); await poll();")
        self.assertEqual((r["drawn"], r["fetches"]), ("rows1", 0))


if __name__ == "__main__":
    unittest.main()
