"""
The Billing charts' rate lines hidden until clicked in the legend (2 Dec 2026, the user: an option in Bar
colours so the rate lines do not plot by default on the Billing charts, still in the legend to show them).

What they pin:

- **The option** is the store's meta, `billing_rate_lines`: 'hidden' where chosen; unset — every database
  and backup before it — or anything else is 'shown', the charts as they always were
  (`chart_style.billing_rate_lines`).
- **The route** (`/api/chart-styles`, the Bar colours modal) gives it, and takes it only when the body
  carries it: a POST without the key — the page before this change — leaves it as it is.
- **The config token** moves when it is chosen, so the page's kept day rows are re-fetched; unset, the
  token keeps its shape.
- **The day charts' data** carries it (`billing.rate_lines` at `resolution=day&include=billing`), and the
  page builds each rate line `hidden` from it — still a dataset, so still in the legend, where a click draws it
  (Chart.js's own toggle; the legend filters nothing out).
- **The eras and colours file** carries it; a file from before it (no key) imports without touching it,
  and the file's version stays 1, so an older EMT still reads a newer file.

Discriminating: every test fails on the parent tree (no option, no key, no `rateDataset`) but two GUARDs,
which pass there: test_the_legend_keeps_a_hidden_line and test_the_version_stays_one. And
test_unset_is_shown_as_before and test_a_file_without_it_leaves_the_option are GUARDs in substance — what
they expect is the parent's behaviour — that fail there only because the functions are new.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import chart_style as CS                          # noqa: E402
from block_store import BlockStore               # noqa: E402

BILL = open(os.path.join(_ROOT, "web", "templates", "billing_module.html"), encoding="utf-8").read()
CHARTS = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()


def _store():
    st = BlockStore(":memory:")
    c = st._conn
    c.execute("INSERT OR IGNORE INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
              "VALUES (1,'2020-01-01T00:00:00',1,30,'UTC')")
    c.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter) VALUES (1,'electricity_main',0)")
    main = c.execute("SELECT id FROM meters WHERE meter_id='electricity_main'").fetchone()[0]
    for ch in ("import", "export"):
        c.execute("INSERT INTO meter_channels (meter_id, channel, read_sensor) VALUES (?, ?, 'sensor.x')", (main, ch))
    c.commit()
    return st


def _fn(src, name):
    """A function's whole text, by matching its braces."""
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


class TheOption(unittest.TestCase):

    def test_unset_is_shown_as_before(self):
        st = _store()
        self.assertEqual(CS.billing_rate_lines(st), "shown")
        self.assertEqual(CS.billing_rate_lines(None), "shown")

    def test_hidden_kept_and_shown_clears_it(self):
        st = _store()
        CS.set_billing_rate_lines(st, "hidden")
        self.assertEqual(CS.billing_rate_lines(st), "hidden")
        CS.set_billing_rate_lines(st, "shown")
        self.assertEqual(CS.billing_rate_lines(st), "shown")
        self.assertIsNone(st.get_meta(CS.BILLING_RATE_LINES_KEY))

    def test_junk_reads_as_shown_and_is_not_taken(self):
        st = _store()
        st.set_meta(CS.BILLING_RATE_LINES_KEY, {"not": "an option"})
        self.assertEqual(CS.billing_rate_lines(st), "shown")
        for v in (None, "", "Hidden", "dotted", 1, ["hidden"]):
            self.assertIsNone(CS.clean_billing_rate_lines(v), v)
        self.assertEqual(CS.clean_billing_rate_lines("hidden"), "hidden")


class TheRoute(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("server_rl_hidden", os.path.join(_ROOT, "web", "server.py"))
        cls.srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.srv)

    def setUp(self):
        self.st = _store()
        self.cfg = self.st.config_from_db(1)
        import energy_charts
        self.p = [mock.patch.object(self.srv, "load_config", lambda: self.cfg),
                  mock.patch.object(self.srv.store_access, "store", lambda: self.st),
                  mock.patch.object(self.srv, "_engine_write", lambda op: op(self.st)),
                  mock.patch.object(energy_charts, "has_had_ev", lambda s: False)]
        for x in self.p:
            x.start()
        self.c = self.srv.app.test_client()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.st.close()

    def _get(self):
        return self.c.get("/api/chart-styles").get_json()["billing_rate_lines"]

    def test_get_gives_it_shown_by_default(self):
        self.assertEqual(self._get(), "shown")

    def test_post_sets_and_clears_it(self):
        self.assertTrue(self.c.post("/api/chart-styles", json={"styles": [], "billing_rate_lines": "hidden"})
                        .get_json()["ok"])
        self.assertEqual(self._get(), "hidden")
        self.c.post("/api/chart-styles", json={"styles": [], "billing_rate_lines": "shown"})
        self.assertEqual(self._get(), "shown")

    def test_a_post_without_it_leaves_it(self):
        """The page before this change posts styles only: the option it knows nothing of stays."""
        CS.set_billing_rate_lines(self.st, "hidden")
        r = self.c.post("/api/chart-styles", json={"styles": [
            {"key": "electricity_main", "bar_color": "#111111", "rate_line": "solid"}]}).get_json()
        self.assertEqual(r, {"ok": True, "written": 1})
        self.assertEqual(self._get(), "hidden")
        self.c.post("/api/chart-styles", json={"styles": [], "billing_rate_lines": "zigzag"})
        self.assertEqual(self._get(), "hidden")

    def test_it_moves_the_config_token_and_unset_keeps_its_shape(self):
        plain = self.srv._config_token(self.st)
        CS.set_billing_rate_lines(self.st, "hidden")
        self.assertNotEqual(self.srv._config_token(self.st), plain)
        CS.set_billing_rate_lines(self.st, "shown")
        self.assertEqual(self.srv._config_token(self.st), plain)


class TheDayCharts(unittest.TestCase):

    def test_the_day_data_carries_it(self):
        import billing_view
        st = _store()
        cfg = st.config_from_db(1)
        rng = ("2026-11-01T00:00:00", "2026-12-01T00:00:00")
        self.assertEqual(billing_view.day_billing(st, cfg, "UTC", *rng)["rate_lines"], "shown")
        CS.set_billing_rate_lines(st, "hidden")
        self.assertEqual(billing_view.day_billing(st, cfg, "UTC", *rng)["rate_lines"], "hidden")

    def test_each_day_row_takes_the_months_option(self):
        i = BILL.index("function loadMonth(")
        self.assertIn("r.rate_lines = j.billing.rate_lines", BILL[i:i + 1500])
        self.assertIn("ds.push(rateDataset(m, row.rate_lines))", _fn(BILL, "buildChart"))

    def test_hidden_starts_hidden_and_unset_is_drawn(self):
        node = shutil.which("node")
        if not node:
            raise unittest.SkipTest("node not installed")
        m = {"nice_name": "EV", "rate_x": [-0.5, 0.5], "rate": [0.066, 0.33655], "line_color": "#b495d1",
             "rate_dashed": False}
        js = _fn(BILL, "rateDataset") + """
var m = %s;
console.log(JSON.stringify({hidden: rateDataset(m, 'hidden'), shown: rateDataset(m, 'shown'),
                            unset: rateDataset(m, undefined)}));
""" % json.dumps(m)
        got = json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertIs(got["hidden"]["hidden"], True)
        self.assertIs(got["shown"]["hidden"], False)
        self.assertIs(got["unset"]["hidden"], False)
        # hidden or not, the same line: its label (the legend's entry), its data, its rate axis
        for k in ("label", "data", "yAxisID", "borderColor", "_rate"):
            self.assertEqual(got["hidden"][k], got["unset"][k], k)
        self.assertEqual(got["hidden"]["label"], "EV rate")

    def test_the_legend_keeps_a_hidden_line(self):
        """GUARD: the legend lists every dataset (no `filter`), so a hidden rate line is there to click."""
        b = _fn(BILL, "buildChart")
        legend = b[b.index("legend: {"):b.index("tooltip: {")]
        self.assertNotIn("filter", legend)
        self.assertNotIn("onClick", legend)


class TheModal(unittest.TestCase):

    def test_the_option_is_in_bar_colours_and_sent_only_when_changed(self):
        i = CHARTS.index('id="colours-backdrop"')
        self.assertIn('id="colours-rl-hidden"', CHARTS[i:i + 2000])
        self.assertIn("document.getElementById('colours-rl-hidden').checked = _coloursRateLines === 'hidden'",
                      _fn(CHARTS, "coloursOpen"))
        save = _fn(CHARTS, "coloursSave")
        self.assertIn("if (rl !== _coloursRateLines) body.billing_rate_lines = rl;", save)
        self.assertIn("if (!styles.length && !body.billing_rate_lines) { coloursClose(); return; }", save)


class TheFile(unittest.TestCase):

    def _file(self, **extra):
        import customisations as cz
        return dict({"format": cz.FORMAT, "version": 1, "styles": []}, **extra)

    def test_collect_carries_it(self):
        import customisations as cz
        st = _store()
        self.assertEqual(cz.collect(st, st.config_from_db(1), False)["billing_rate_lines"], "shown")
        CS.set_billing_rate_lines(st, "hidden")
        self.assertEqual(cz.collect(st, st.config_from_db(1), False)["billing_rate_lines"], "hidden")

    def test_a_file_with_it_sets_it(self):
        import customisations as cz
        st = _store()
        parsed = cz.parse(self._file(billing_rate_lines="hidden"))
        p = cz.plan(parsed, cz.targets(st.config_from_db(1), False))
        self.assertEqual(cz.summary(parsed, p, 0)["billing_rate_lines"], "hidden")
        cz.apply(st, parsed, p, 1)
        self.assertEqual(CS.billing_rate_lines(st), "hidden")
        parsed = cz.parse(self._file(billing_rate_lines="shown"))
        cz.apply(st, parsed, cz.plan(parsed, []), 1)
        self.assertEqual(CS.billing_rate_lines(st), "shown")

    def test_a_file_without_it_leaves_the_option(self):
        import customisations as cz
        st = _store()
        CS.set_billing_rate_lines(st, "hidden")
        for f in (self._file(), self._file(billing_rate_lines="zigzag")):
            parsed = cz.parse(f)
            self.assertIsNone(parsed["billing_rate_lines"])
            cz.apply(st, parsed, cz.plan(parsed, []), 1)
            self.assertEqual(CS.billing_rate_lines(st), "hidden")

    def test_the_version_stays_one(self):
        """GUARD: an older EMT refuses a file whose version is above its own; the new key is optional, so the
        version is unchanged and an older EMT reads the file, ignoring the key."""
        import customisations as cz
        self.assertEqual(cz.VERSION, 1)


if __name__ == "__main__":
    unittest.main()
