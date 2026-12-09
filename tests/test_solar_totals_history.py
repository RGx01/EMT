"""Solar totals and history sensors by their data (the solar arrays design §5.3, 3 Dec 2026, the user).

Usage Stats: an inverter's yield sensor measures what its strings add up to, so "rest of <inverter>" is its own
figure only in the half-hours none of its strings holds — strings whose sensors started part way into a period —
never its total less its strings' where they report; it is drawn, listed and tabled only where it is above 0. The
table has each inverter's total (its own sensor where it holds the half-hour, else its strings added up) and
"Total", the Site's. The HH view reads each half-hour's own figures (its rows are not aggregated).

History sensors: ordered by when each started (newest start first), unless the order was set by hand; superseded
from the next newer sensor's first reading, as resolve takes it; "no readings since" where a sensor stopped 14 days
or more before a newer one's latest — said, never acted on; the end date ("use until") folded away until wanted.

Discriminating: every test fails on the parent tree (no `unsplit`, the total its own sensor only, history sensors
by position, no `history_manual`, no `quiet_since`, the page's "rest of" its total less its strings' in every
period, the HH view's arrays read from `solar_by` alone), except those marked GUARD.
"""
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
sys.path.insert(0, os.path.join(_ROOT, "web"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import solar_yield as sy                      # noqa: E402
from block_store import BlockStore            # noqa: E402

CHARTS = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
SETTINGS = open(os.path.join(_ROOT, "web", "templates", "meter_config.html"), encoding="utf-8").read()
A, B, C = "2026-11-14T12:00:00", "2026-11-15T12:00:00", "2026-11-16T12:00:00"


def _cfg():
    """An inverter with its own yield sensor and two strings whose sensors start on 15 Nov."""
    return {"arrays": [{"id": 1, "name": "Inverter", "parent_id": None}, {"id": 2, "name": "East", "parent_id": 1},
                       {"id": 3, "name": "West", "parent_id": 1}],
            "sensors": [{"array_id": a, "kind": "yield", "role": "primary", "entity_id": e, "use_until": None}
                        for a, e in ((1, "sensor.inv"), (2, "sensor.east"), (3, "sensor.west"))]}


class TheResolve(unittest.TestCase):

    def test_rest_of_is_the_inverter_where_no_string_holds_the_half_hour(self):
        rows = [("sensor.inv", A, 1.0, False), ("sensor.inv", B, 1.1, False),
                ("sensor.east", B, 0.6, False), ("sensor.west", B, 0.4, False)]
        res = sy.resolve(_cfg(), rows)
        self.assertEqual(res["unsplit"], {1: {A: (1.0, 0.0)}})        # 15 Nov: the strings, nothing on top
        self.assertEqual(res["arrays"][1], {A: (1.0, 0.0), B: (1.1, 0.0)})
        self.assertEqual(res["site"], {A: (1.0, 0.0), B: (1.1, 0.0)})

    def test_an_inverters_total_falls_back_to_its_strings_where_its_own_holds_nothing(self):
        rows = [("sensor.inv", A, 1.0, False), ("sensor.east", C, 0.6, False), ("sensor.west", C, 0.3, False)]
        res = sy.resolve(_cfg(), rows)
        self.assertAlmostEqual(res["arrays"][1][C][0], 0.9)
        self.assertAlmostEqual(res["site"][C][0], 0.9)

    def test_a_window_before_the_strings_is_all_rest_of(self):
        # decided by the strings' sensors, not by what the window holds: else the bar was empty
        res = sy.resolve(_cfg(), [("sensor.inv", A, 1.0, False)])
        self.assertEqual(res["unsplit"], {1: {A: (1.0, 0.0)}})

    def test_an_inverter_without_string_sensors_has_no_rest_of(self):
        cfg = _cfg()
        cfg["sensors"] = cfg["sensors"][:1]
        self.assertEqual(sy.resolve(cfg, [("sensor.inv", A, 1.0, False)])["unsplit"], {})


class TheHistoryOrder(unittest.TestCase):

    def _store(self, manual=False):
        st = BlockStore(":memory:")
        st.upsert_solar_yield({"2026-09-01T12:00:00": 1.0}, "5minute", "sensor.older")
        st.upsert_solar_yield({"2026-10-01T12:00:00": 1.0}, "5minute", "sensor.old")
        st.save_solar_config([{"key": "i", "name": "Inverter", "parent": None, "history_manual": manual}],
                             [{"array": "i", "kind": "yield", "role": "primary", "entity_id": "sensor.live"},
                              {"array": "i", "kind": "yield", "role": "secondary", "entity_id": "sensor.fresh"},
                              {"array": "i", "kind": "yield", "role": "secondary", "entity_id": "sensor.older"},
                              {"array": "i", "kind": "yield", "role": "secondary", "entity_id": "sensor.old"}])
        return st

    def _order(self, st):
        return [x["entity_id"] for x in st.solar_config()["sensors"] if x["kind"] == "yield"]

    def test_by_when_each_started_newest_first_one_holding_nothing_last(self):
        self.assertEqual(self._order(self._store()), ["sensor.live", "sensor.old", "sensor.older", "sensor.fresh"])

    def test_an_order_set_by_hand_is_kept(self):
        st = self._store(manual=True)
        self.assertEqual(self._order(st), ["sensor.live", "sensor.fresh", "sensor.older", "sensor.old"])
        self.assertEqual(st.solar_config()["arrays"][0]["history_manual"], 1)

    def test_resolve_takes_the_same_order(self):
        # both hold 1 Oct: by their data the newer start wins, whatever order they were entered in
        st = self._store()
        st.upsert_solar_yield({"2026-10-01T12:00:00": 2.0}, "5minute", "sensor.older")
        res = sy.resolve(st.solar_config(), st.solar_yield_rows("2026", "2027"))
        aid = st.solar_config()["arrays"][0]["id"]
        self.assertEqual(res["arrays"][aid]["2026-10-01T12:00:00"][0], 1.0)

    def test_a_database_from_before_gains_the_column(self):
        p = os.path.join(tempfile.mkdtemp(), "blocks.db")
        BlockStore(p).close()
        c = sqlite3.connect(p)
        # The table as it was before the column, rebuilt rather than DROP COLUMN: CI's older SQLite
        # refuses that here ("incomplete input", the DDL's trailing comment).
        c.executescript(
            "DROP TABLE solar_arrays;"
            "CREATE TABLE solar_arrays (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
            "parent_id INTEGER, position INTEGER NOT NULL DEFAULT 0, show_power INTEGER NOT NULL DEFAULT 1, "
            "added_at TEXT NOT NULL, battery_meter TEXT);")
        c.execute("INSERT INTO solar_arrays (name, added_at) VALUES ('Solar', 'x')")
        c.commit()
        c.close()
        self.assertEqual([a["history_manual"] for a in BlockStore(p).solar_config()["arrays"]], [None])


class TheSettingsView(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import test_server as TS
        cls.server = TS.server

    def _view(self, old_last):
        st = BlockStore(":memory:")
        st.upsert_solar_yield({"2026-10-01T12:00:00": 1.0, old_last: 1.0}, "5minute", "sensor.old")
        st.upsert_solar_yield({"2026-11-05T12:00:00": 1.0, "2026-12-02T12:00:00": 1.0}, "5minute", "sensor.live")
        st.save_solar_config([{"key": "i", "name": "Inverter", "parent": None}],
                             [{"array": "i", "kind": "yield", "role": "primary", "entity_id": "sensor.live"},
                              {"array": "i", "kind": "yield", "role": "secondary", "entity_id": "sensor.old"}])
        with mock.patch.object(self.server, "_config_timezone", return_value="UTC"), \
                mock.patch.object(self.server, "load_config", return_value={"meters": {}}):
            return {x["entity_id"]: x for x in self.server._solar_view(st)["sensors"]}

    def test_a_sensor_quiet_14_days_before_a_newer_ones_latest_is_said(self):
        v = self._view("2026-11-14T12:00:00")
        self.assertEqual(v["sensor.old"]["quiet_since"], "2026-11-14")
        self.assertEqual(v["sensor.old"]["over"], {"by": "sensor.live", "from": "2026-11-05"})
        self.assertIsNone(v["sensor.live"]["quiet_since"])

    def test_thirteen_days_is_not(self):
        self.assertIsNone(self._view("2026-11-19T12:00:00")["sensor.old"]["quiet_since"])

    def test_a_save_carries_an_order_set_by_hand_and_only_a_true_one(self):
        arrays, _s, err = self.server._solar_check(
            {"arrays": [{"key": "i", "name": "A", "history_manual": True}, {"key": "j", "name": "B", "history_manual": "yes"}],
             "sensors": []}, "UTC")
        self.assertIsNone(err)
        self.assertEqual([a["history_manual"] for a in arrays], [True, False])


def _js_fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and depth == 0:
            return src[i:j + 1]
        j += 1


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheUsageStatsView(unittest.TestCase):
    """charts.html's segments and columns, run under node."""

    def _run(self, arrays, bars, detail="strings"):
        # the page's Strings / Inverters / Site total choice (8 Dec 2026), as the select would give it
        src = "\n".join(["var BAR_SOLAR_SHADES = ['a','b','c','d','e','f','g','h']; var barSolarShown = [];",
                         "var barSolarArrays = %s;" % json.dumps(arrays),
                         "function barSolarDetail() { return %s; }" % json.dumps(detail)] +
                        [_js_fn(CHARTS, n) for n in ("barSolarBy", "barSolarRestShown", "barSolarInverters",
                                                     "barSolarSegments", "barSolarSegValue", "barSolarColumns")])
        src += """
barSolarShown = %s;
console.log(JSON.stringify({segs: barSolarSegments().map(function(s) { return [s.label, s.key]; }),
  cols: barSolarColumns().map(function(c) { return [c.label, c.key]; }),
  vals: barSolarShown.map(function(a) { return barSolarSegments().map(function(s) { return barSolarSegValue(s, a); }); })}));
""" % json.dumps(bars)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    ONE = [{"id": 1, "name": "Inverter", "parent": None, "combined": True, "measured": True},
           {"id": 2, "name": "East", "parent": 1, "combined": False, "measured": True},
           {"id": 3, "name": "West", "parent": 1, "combined": False, "measured": True}]

    def test_the_month_the_strings_started_has_rest_of(self):
        out = self._run(self.ONE, [{"solar_kwh": 9.0, "solar_by": {"1": 9.0, "2": 2.0, "3": 1.5, "u1": 5.5}}])
        self.assertEqual(out["segs"], [["rest of Inverter", "u1"], ["East", "2"], ["West", "3"]])
        self.assertEqual(out["vals"], [[5.5, 2.0, 1.5]])          # never 9.0 − 3.5 on top of the strings
        self.assertEqual(out["cols"], [["East", "2"], ["West", "3"], ["rest of Inverter", "u1"]])

    def test_a_later_month_has_none(self):
        out = self._run(self.ONE, [{"solar_kwh": 4.0, "solar_by": {"1": 4.0, "2": 2.3, "3": 1.6, "u1": 0}}])
        self.assertEqual(out["segs"], [["East", "2"], ["West", "3"]])
        self.assertEqual(out["cols"], [["East", "2"], ["West", "3"]])     # one inverter: its total is Total

    def test_the_hh_view_reads_each_half_hours_own_figures(self):
        out = self._run(self.ONE, [{"solar_kwh": 0.4, "solar": {"1": 0.4, "2": 0.25, "3": 0.15}}])
        self.assertEqual(out["vals"], [[0.25, 0.15]])

    def test_two_inverters_each_have_a_total_column(self):
        arrays = self.ONE + [{"id": 4, "name": "Garage", "parent": None, "combined": False, "measured": True}]
        out = self._run(arrays, [{"solar_kwh": 5.0, "solar_by": {"1": 4.0, "2": 2.3, "3": 1.6, "4": 1.0}}])
        self.assertEqual(out["cols"], [["East", "2"], ["West", "3"], ["Inverter total", "1"], ["Garage", "4"]])


    # ── the Strings / Inverters / Site total choice (8 Dec 2026, the user) ──
    TWO = ONE + [{"id": 4, "name": "Garage", "parent": None, "combined": False, "measured": True}]
    BAR = [{"solar_kwh": 9.0, "solar_by": {"1": 8.0, "2": 2.3, "3": 1.6, "u1": 4.1, "4": 1.0}}]

    def test_inverters_draws_each_inverters_total(self):
        """Each inverter's total (its own sensor, else its strings) — no strings, no "rest of"."""
        out = self._run(self.TWO, self.BAR, "inverters")
        self.assertEqual(out["segs"], [["Inverter", "1"], ["Garage", "4"]])
        self.assertEqual(out["vals"], [[8.0, 1.0]])
        self.assertEqual(out["cols"], [["Inverter", "1"], ["Garage", "4"]])

    def test_site_total_draws_one_bar(self):
        out = self._run(self.TWO, self.BAR, "total")
        self.assertEqual(out["segs"], [["Solar yield", None]])
        self.assertEqual(out["vals"], [[9.0]])
        self.assertEqual(out["cols"], [])                    # the table's Total is the whole of it

    def test_inverters_with_one_inverter_is_its_total(self):
        out = self._run(self.ONE, [{"solar_kwh": 9.0, "solar_by": {"1": 9.0, "2": 2.0, "3": 1.5, "u1": 5.5}}],
                        "inverters")
        self.assertEqual(out["segs"], [["Solar yield", "1"]])
        self.assertEqual(out["vals"], [[9.0]])
        self.assertEqual(out["cols"], [])

    def test_GUARD_strings_is_as_before(self):
        out = self._run(self.TWO, self.BAR, "strings")
        self.assertEqual(out["segs"], [["rest of Inverter", "u1"], ["East", "2"], ["West", "3"], ["Garage", "4"]])


class ThePages(unittest.TestCase):

    def test_the_choice_is_offered_and_kept(self):
        """The select sits with the Solar yield view's toggles, is saved with the view, and is
        offered only where it changes something (strings, or two inverters)."""
        self.assertIn('id="bar-solar-by"', CHARTS)
        self.assertIn("solarBy:     barSolarDetail()", CHARTS)
        self.assertIn("vis('bar-solar-by', so && barSolarByOffered()", CHARTS)

    def test_the_table_ends_with_total(self):
        build = _js_fn(CHARTS, "barSolarBuildTable")
        self.assertIn("th(BAR_SOLAR_COLOR, 'Total', 'total')", build)
        self.assertNotIn("'Solar yield') +", build)

    def test_the_end_date_waits_to_be_asked_for(self):
        rows = _js_fn(SETTINGS, "solarYieldHtml")
        self.assertIn("Set an end date", rows)
        self.assertIn("e.showUntil || e.until", rows)          # an existing date still shows, and still works

    def test_moving_a_history_sensor_by_hand_is_kept_as_such(self):
        click = _js_fn(SETTINGS, "solarClick")
        self.assertIn("a.manual = true", click)
        self.assertIn("history_manual: !!a.manual", _js_fn(SETTINGS, "solarSave"))


if __name__ == "__main__":
    unittest.main()
