"""
Each meter's rate line shown or hidden on the Billing day charts (3 Dec 2026, the user, having seen one
switch for every line on staging: a switch on each meter's row of Bar colours instead — the house, each
device, Export — whether that meter's rate line is visible by default on the Billing charts).

What they pin:

- **The store:** the channel keeps it, `meter_channels.rate_hidden` (1 hidden, NULL shown), beside its
  colour and rate line; an older database gains the column on open; the config carries it
  (`rate_hidden: true`, only where hidden) through a save and a load. The EV with no device keeps it in
  `ev_style`. Unset — every meter before it — is shown.
- **The route** (`/api/chart-styles`, the Bar colours modal) gives each row its `shown`, and writes it only
  where a row carries a boolean `shown`: a POST from the page before it leaves the choice as it is. The EV
  tab's own route keeps it too.
- **The config token** moves when one is chosen, so the page's kept day rows are re-fetched.
- **The day charts' data** marks a hidden meter's series `rate_hidden`, and the page builds that rate line
  `hidden` — still a dataset, so still in the legend, where a click draws it (Chart.js's own toggle).
- **The modal** has the switch on each row's rate-line line, and the one switch for every line is gone.
- **The eras and colours file** carries each style's `rate_shown`; a file without it imports without
  touching the meter's choice, and one carrying the old `billing_rate_lines` key imports, the key ignored.
  The version stays 1, so an older EMT still reads a newer file.
- **The one switch is gone** (it never shipped in a release): a database with `billing_rate_lines` in its
  meta is read as if it were not there.

Discriminating: every test fails on the parent tree (dev at 8b2f518, with the one switch), but the GUARDs
named in their docstrings, which pass there.
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import chart_style as CS                          # noqa: E402
import energy_charts as EC                        # noqa: E402
from block_store import BlockStore               # noqa: E402

BILL = open(os.path.join(_ROOT, "web", "templates", "billing_module.html"), encoding="utf-8").read()
CHARTS = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
DM = open(os.path.join(_ROOT, "web", "templates", "data_management.html"), encoding="utf-8").read()


def _store():
    """The house (import, export) and a heat pump, on config period 1."""
    st = BlockStore(":memory:")
    c = st._conn
    c.execute("INSERT OR IGNORE INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
              "VALUES (1,'2020-01-01T00:00:00',1,30,'UTC')")
    c.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter) VALUES (1,'electricity_main',0)")
    main = c.execute("SELECT id FROM meters WHERE meter_id='electricity_main'").fetchone()[0]
    c.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter, device_label, meter_type) "
              "VALUES (1,'heat_pump',1,'Pump','heat_pump')")
    hp = c.execute("SELECT id FROM meters WHERE meter_id='heat_pump'").fetchone()[0]
    for mid, ch in ((main, "import"), (main, "export"), (hp, "import")):
        c.execute("INSERT INTO meter_channels (meter_id, channel, read_sensor) VALUES (?, ?, 'sensor.x')", (mid, ch))
    c.commit()
    return st


def _hidden(st, meter, ch):
    return st._conn.execute(
        "SELECT mc.rate_hidden FROM meter_channels mc JOIN meters m ON m.id = mc.meter_id "
        "WHERE m.meter_id = ? AND mc.channel = ?", (meter, ch)).fetchone()[0]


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


class TheStore(unittest.TestCase):

    def test_set_and_cleared_beside_the_style(self):
        st = _store()
        self.assertIsNone(_hidden(st, "heat_pump", "import"))
        CS.apply_styles(st, 1, [("heat_pump", "import", "#2e8b57", "solid", False)])
        self.assertEqual(_hidden(st, "heat_pump", "import"), 1)
        CS.apply_styles(st, 1, [("heat_pump", "import", "#2e8b57", "solid", True)])
        self.assertIsNone(_hidden(st, "heat_pump", "import"))

    def test_a_row_without_it_leaves_it(self):
        st = _store()
        CS.apply_styles(st, 1, [("electricity_main", "export", None, "dashed", False)])
        CS.apply_styles(st, 1, [("electricity_main", "export", "#111111", "solid")])           # 4 fields
        CS.apply_styles(st, 1, [("electricity_main", "export", "#111111", "solid", None)])
        CS.apply_styles(st, 1, [("electricity_main", "export", "#111111", "solid", "false")])  # not a bool
        self.assertEqual(_hidden(st, "electricity_main", "export"), 1)

    def test_the_config_carries_it_through_a_save_and_a_load(self):
        st = _store()
        CS.apply_styles(st, 1, [("heat_pump", "import", None, None, False)])
        cfg = st.config_from_db(1)
        self.assertIs(cfg["meters"]["heat_pump"]["channels"]["import"].get("rate_hidden"), True)
        self.assertNotIn("rate_hidden", cfg["meters"]["electricity_main"]["channels"]["import"])
        st2 = BlockStore(":memory:")                   # a Settings save writes the config it loaded
        pid = st2.insert_config_period(cfg, effective_from="2020-01-01T00:00:00")
        back = st2.config_from_db(pid)["meters"]
        self.assertIs(back["heat_pump"]["channels"]["import"].get("rate_hidden"), True)
        self.assertNotIn("rate_hidden", back["electricity_main"]["channels"]["export"])

    def test_an_older_database_gains_the_column_on_open(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "blocks.db")
            BlockStore(p)._conn.close()
            con = sqlite3.connect(p)
            con.execute("ALTER TABLE meter_channels DROP COLUMN rate_hidden")
            con.commit()
            con.close()
            st = BlockStore(p)
            self.assertIn("rate_hidden", {r[1] for r in st._conn.execute("PRAGMA table_info(meter_channels)")})
            st._conn.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TheStyles(unittest.TestCase):

    def test_hidden_where_chosen_shown_by_default(self):
        cfg = _store().config_from_db(1)
        cfg["meters"]["heat_pump"]["channels"]["import"]["rate_hidden"] = True
        st = EC.build_meter_styles(cfg)
        self.assertEqual({m: s["hidden"] for m, s in st.items()},
                         {"electricity_main": False, "heat_pump": True, "electricity_main_export": False})

    def test_the_ev_without_a_device(self):
        st = _store()
        self.assertFalse(EC.ev_dispatch_style(st)["hidden"])
        st.set_meta("ev_style", {"bar_color": "#2e8b57", "rate_hidden": True})
        self.assertTrue(EC.ev_dispatch_style(st)["hidden"])
        st.set_meta("ev_style", {"rate_hidden": "yes"})          # only a real true
        self.assertFalse(EC.ev_dispatch_style(st)["hidden"])


class TheRoute(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("server_rl_meter", os.path.join(_ROOT, "web", "server.py"))
        cls.srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.srv)

    def setUp(self):
        self.st = _store()
        self.had_ev = False
        self.p = [mock.patch.object(self.srv, "load_config", lambda: self.st.config_from_db(1)),
                  mock.patch.object(self.srv.store_access, "store", lambda: self.st),
                  mock.patch.object(self.srv, "_engine_write", lambda op: op(self.st)),
                  mock.patch.object(EC, "has_had_ev", lambda s: self.had_ev)]
        for x in self.p:
            x.start()
        self.c = self.srv.app.test_client()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.st.close()

    def _shown(self):
        return {s["key"]: s["shown"] for s in self.c.get("/api/chart-styles").get_json()["styles"]}

    def test_get_gives_each_row_shown_by_default(self):
        self.assertEqual(self._shown(), {"electricity_main": True, "heat_pump": True,
                                         "electricity_main_export": True})

    def test_post_sets_each_meter_on_its_own(self):
        r = self.c.post("/api/chart-styles", json={"styles": [
            {"key": "electricity_main_export", "bar_color": "", "rate_line": "dashed", "shown": False},
            {"key": "heat_pump", "bar_color": "", "rate_line": "solid", "shown": True}]}).get_json()
        self.assertEqual(r, {"ok": True, "written": 2})
        self.assertEqual(self._shown(), {"electricity_main": True, "heat_pump": True,
                                         "electricity_main_export": False})
        self.c.post("/api/chart-styles", json={"styles": [
            {"key": "electricity_main_export", "bar_color": "", "rate_line": "dashed", "shown": True}]})
        self.assertTrue(self._shown()["electricity_main_export"])

    def test_a_post_without_it_leaves_it(self):
        """The page before this change posts colour and line only: the switch it knows nothing of stays."""
        CS.apply_styles(self.st, 1, [("heat_pump", "import", None, None, False)])
        self.c.post("/api/chart-styles", json={"styles": [
            {"key": "heat_pump", "bar_color": "#111111", "rate_line": "solid"},
            {"key": "electricity_main", "bar_color": "#222222", "rate_line": "solid", "shown": "no"}]})
        self.assertEqual(self._shown(), {"electricity_main": True, "heat_pump": False,
                                         "electricity_main_export": True})
        self.assertEqual(_hidden(self.st, "heat_pump", "import"), 1)

    def test_the_ev_without_a_device(self):
        self.had_ev = True
        self.c.post("/api/chart-styles", json={"styles": [{"key": "ev_dispatch", "bar_color": "#2e8b57",
                                                           "rate_line": "solid", "shown": False}]})
        self.assertEqual(self.st.get_meta("ev_style"),
                         {"bar_color": "#2e8b57", "rate_line": "solid", "rate_hidden": True})
        self.assertFalse(self._shown()["ev_dispatch"])
        # a POST without it — this page's colour, or the EV tab's own route — keeps it
        self.c.post("/api/chart-styles", json={"styles": [{"key": "ev_dispatch", "bar_color": "#123456",
                                                           "rate_line": "solid"}]})
        self.assertIs(self.st.get_meta("ev_style").get("rate_hidden"), True)
        self.c.post("/api/ev-style", json={"bar_color": "#654321"})
        self.assertEqual(self.st.get_meta("ev_style"), {"bar_color": "#654321", "rate_hidden": True})
        self.c.post("/api/chart-styles", json={"styles": [{"key": "ev_dispatch", "bar_color": "", "rate_line": "",
                                                           "shown": True}]})
        self.assertIsNone(self.st.get_meta("ev_style"))

    def test_it_moves_the_config_token(self):
        plain = self.srv._config_token(self.st)
        CS.apply_styles(self.st, 1, [("heat_pump", "import", None, None, False)])
        hidden = self.srv._config_token(self.st)
        self.assertNotEqual(hidden, plain)
        CS.apply_styles(self.st, 1, [("heat_pump", "import", None, None, True)])
        self.assertEqual(self.srv._config_token(self.st), plain)

    def test_a_style_set_before_it_keeps_its_token(self):
        """GUARD: a colour chosen before the switch existed gives the token it gave — no refetch on update."""
        CS.apply_styles(self.st, 1, [("heat_pump", "import", "#2e8b57", "dashed")])
        t = self.srv._config_token(self.st)
        s = self.st._conn.execute(
            "SELECT m.meter_id || '.' || mc.channel || '=' || COALESCE(mc.bar_color, '') || '/' "
            "|| COALESCE(mc.rate_line, '') FROM meter_channels mc JOIN meters m ON m.id = mc.meter_id "
            "WHERE mc.bar_color IS NOT NULL").fetchone()[0]
        import zlib
        self.assertIn("/%d" % zlib.crc32(s.encode()), t)

    def test_the_old_switch_is_read_as_not_there(self):
        """A staging database that chose the one switch (never released): its key is ignored, every line shown."""
        self.st.set_meta("billing_rate_lines", "hidden")
        plain = _store()
        self.assertEqual(self.srv._config_token(self.st), self.srv._config_token(plain))
        self.assertTrue(all(self._shown().values()))
        self.assertNotIn("billing_rate_lines", self.c.get("/api/chart-styles").get_json())


class TheDayCharts(unittest.TestCase):

    def _chart(self, rate_hidden):
        blk = {"meters": {"electricity_main": {"meta": {}, "standing_charge": 0.5, "channels": {
            "import": {"kwh": 1.0, "cost": 0.25, "rate": 0.25},
            "export": {"kwh": 0.5, "cost": 0.075, "rate": 0.15}}}}}
        return EC.day_chart_data("2026-11-26", [(20, blk)], {"electricity_main": "#1f77b4"},
                                 cap_from=None, import_schedule=None, timezone_name="UTC",
                                 rate_hidden=rate_hidden)["chart"]["meters"]

    def test_a_hidden_meters_series_says_so_and_only_it(self):
        m = self._chart({"electricity_main_export": True})
        self.assertIs(m["electricity_main_export"].get("rate_hidden"), True)
        self.assertNotIn("rate_hidden", m["electricity_main"])
        self.assertTrue(all("rate_hidden" not in v for v in self._chart(None).values()))

    def test_billing_context_carries_each_meters_choice(self):
        st = _store()
        CS.apply_styles(st, 1, [("heat_pump", "import", None, None, False)])
        import billing_view
        ctx = billing_view._context(st, st.config_from_db(1), [])
        self.assertEqual(ctx["meter_rate_hidden"], {"heat_pump": True})

    def test_the_day_billing_response_has_no_page_wide_switch(self):
        import billing_view
        st = _store()
        st.set_meta("billing_rate_lines", "hidden")
        out = billing_view.day_billing(st, st.config_from_db(1), "UTC", "2026-11-01T00:00:00", "2026-12-01T00:00:00")
        self.assertNotIn("rate_lines", out)
        self.assertNotIn("r.rate_lines", BILL)

    def test_the_page_builds_a_hidden_line_hidden(self):
        self.assertIn("ds.push(rateDataset(m))", _fn(BILL, "buildChart"))
        node = shutil.which("node")
        if not node:
            raise unittest.SkipTest("node not installed")
        m = {"nice_name": "Export", "rate_x": [-0.5, 0.5], "rate": [0.15, 0.15], "line_color": "#b495d1",
             "rate_dashed": True}
        js = _fn(BILL, "rateDataset") + """
var m = %s, h = Object.assign({rate_hidden: true}, m);
console.log(JSON.stringify({hidden: rateDataset(h), shown: rateDataset(m)}));
""" % json.dumps(m)
        got = json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertIs(got["hidden"]["hidden"], True)
        self.assertIs(got["shown"]["hidden"], False)
        for k in ("label", "data", "yAxisID", "borderColor", "borderDash", "_rate"):
            self.assertEqual(got["hidden"][k], got["shown"][k], k)
        self.assertEqual(got["hidden"]["label"], "Export rate")

    def test_the_legend_keeps_a_hidden_line(self):
        """GUARD: the legend lists every dataset (no `filter`), so a hidden rate line is there to click."""
        b = _fn(BILL, "buildChart")
        legend = b[b.index("legend: {"):b.index("tooltip: {")]
        self.assertNotIn("filter", legend)
        self.assertNotIn("onClick", legend)


class TheModal(unittest.TestCase):

    def test_a_switch_on_each_rows_rate_line_line(self):
        render = _fn(CHARTS, "coloursRender")
        self.assertIn("}).join('') + _colShownSwitch(s, n) + '</div>'", render)
        sw = _fn(CHARTS, "_colShownSwitch")
        self.assertIn('class="emt-switch col-shown"', sw)
        self.assertIn('role="switch"', sw)
        self.assertIn("Show on Billing charts", sw)
        self.assertIn("shown: 'shown' in e ? e.shown : s.shown !== false", _fn(CHARTS, "_colNow"))

    def test_saved_with_the_rows_style(self):
        save = _fn(CHARTS, "coloursSave")
        self.assertIn("rate_line: n.dashed ? 'dashed' : 'solid', shown: n.shown}", save)
        self.assertIn("else if (what === 'shown') e.shown = !!val;", _fn(CHARTS, "coloursSet"))

    def test_the_one_switch_is_gone(self):
        self.assertNotIn("colours-rl-hidden", CHARTS)
        self.assertNotIn("billing_rate_lines", CHARTS)


class TheFile(unittest.TestCase):

    def _file(self, styles, **extra):
        import customisations as cz
        return dict({"format": cz.FORMAT, "version": 1, "styles": styles}, **extra)

    def test_collect_carries_each_styles_choice(self):
        import customisations as cz
        st = _store()
        CS.apply_styles(st, 1, [("electricity_main", "export", None, None, False)])
        got = {s["role"]: s["rate_shown"] for s in cz.collect(st, st.config_from_db(1), False)["styles"]}
        self.assertEqual(got, {"house": True, "export": False, "heat_pump": True})
        self.assertNotIn("billing_rate_lines", cz.collect(st, st.config_from_db(1), False))

    def test_a_file_with_it_sets_it(self):
        import customisations as cz
        st = _store()
        parsed = cz.parse(self._file([{"role": "export", "bar_color": "#111111", "rate_line": "dashed",
                                       "rate_shown": False},
                                      {"role": "heat_pump", "rate_shown": False}]))
        p = cz.plan(parsed, cz.targets(st.config_from_db(1), False))
        self.assertEqual([s["rate_shown"] for s in cz.summary(parsed, p, 0)["styles"]], [False, False])
        cz.apply(st, parsed, p, 1)
        self.assertEqual((_hidden(st, "electricity_main", "export"), _hidden(st, "heat_pump", "import")), (1, 1))

    def test_a_file_without_it_leaves_each_choice(self):
        import customisations as cz
        st = _store()
        CS.apply_styles(st, 1, [("heat_pump", "import", None, None, False)])
        for f in (self._file([{"role": "heat_pump", "bar_color": "#2e8b57", "rate_line": "solid"}]),
                  self._file([{"role": "heat_pump", "bar_color": "#2e8b57", "rate_line": "solid",
                               "rate_shown": "no"}]),
                  # a file from the day the one switch was on dev: imports, the key ignored
                  self._file([{"role": "heat_pump", "bar_color": "#2e8b57", "rate_line": "solid"}],
                             billing_rate_lines="hidden")):
            parsed = cz.parse(f)
            self.assertIsNone(parsed["styles"][0]["rate_shown"])
            self.assertNotIn("billing_rate_lines", parsed)
            cz.apply(st, parsed, cz.plan(parsed, cz.targets(st.config_from_db(1), False)), 1)
            self.assertEqual(_hidden(st, "heat_pump", "import"), 1)
            self.assertEqual(_hidden(st, "electricity_main", "export"), None)

    def test_the_ev_without_a_device(self):
        import customisations as cz
        st = _store()
        parsed = cz.parse(self._file([{"role": "ev", "bar_color": "#9467bd", "rate_line": "solid",
                                       "rate_shown": False}]))
        cz.apply(st, parsed, cz.plan(parsed, cz.targets(st.config_from_db(1), True)), 1)
        self.assertEqual(st.get_meta("ev_style"), {"bar_color": "#9467bd", "rate_line": "solid", "rate_hidden": True})
        parsed = cz.parse(self._file([{"role": "ev", "bar_color": "#9467bd", "rate_line": "solid"}]))
        cz.apply(st, parsed, cz.plan(parsed, cz.targets(st.config_from_db(1), True)), 1)
        self.assertIs(st.get_meta("ev_style").get("rate_hidden"), True)

    def test_the_preview_names_a_hidden_line(self):
        self.assertIn("s.rate_shown === false ? ', hidden on the Billing charts until clicked'", DM)
        self.assertNotIn("billing_rate_lines", DM)

    def test_the_version_stays_one(self):
        """GUARD: an older EMT refuses a file whose version is above its own; the new key is optional, so the
        version is unchanged and an older EMT reads the file, ignoring the key."""
        import customisations as cz
        self.assertEqual(cz.VERSION, 1)


if __name__ == "__main__":
    unittest.main()
