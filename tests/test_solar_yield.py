"""The panels' yield (the solar yield design, 29 Nov 2026, the user: "a solar yield sensor so we can plot the
panel output in usage stats").

The Site's yield sensor is a kWh total; EMT reads HA's statistics for it, never the live state:
- 5-minute statistics give each half-hour exactly; hourly ones give the history before, each hour halved and
  marked an estimate; a 5-minute figure replaces an estimate, never the reverse. Since the solar arrays design
  (2 Dec 2026) each sensor's half-hours are kept apart: another sensor no longer clears the table.
- The yield lives in its own table and only Usage Stats reads it: each day's and half-hour's row carries
  `solar_kwh` (None where none is held), and nothing else on the row moves.
- The day fingerprints, the history token and the change poll follow it, so a day kept in the browser redraws.
- The PV power sensor is the Site's: a battery's is moved to the main meter on open.

Discriminating: every test fails on the parent tree (no solar_yield module, table, column or row fields).
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "web"))

import solar_yield as sy                      # noqa: E402
import usage_view                             # noqa: E402
from block_store import BlockStore            # noqa: E402

SENSOR = "sensor.pv_total_yield"
NOW = datetime(2026, 11, 28, 12, 10)          # naive UTC
CONFIG = {"meters": {
    "electricity_main": {"meta": {"billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
                                  "currency_symbol": "£", "currency_code": "GBP",
                                  "solar_yield_sensor": SENSOR},
                         "channels": {"import": {}, "export": {}}},
    "house_battery": {"meta": {"sub_meter": True, "meter_type": "battery", "device": "Battery",
                               "parent_meter": "electricity_main", "pv_power_sensor": "sensor.pv_power"},
                      "channels": {"import": {}}},
}}


def _ms(dt):
    return dt.replace(tzinfo=timezone.utc).timestamp() * 1000


class FakeHA:
    """HA's `recorder/statistics_during_period`: 5-minute rows 09:55–12:00 on 28 Nov (0.05 kWh each),
    hourly rows 1 Nov – 28 Nov 12:00 (1.2 kWh each), and the month they begin in."""

    def __init__(self):
        self.asks = []

    async def get_statistics(self, ids, start, end, period="hour", types=None, units=None, timeout=45.0):
        self.asks.append((period, units))
        lo = datetime.fromisoformat(start).astimezone(timezone.utc).replace(tzinfo=None)
        hi = datetime.fromisoformat(end).astimezone(timezone.utc).replace(tzinfo=None)
        rows = []
        if period == "5minute":
            t = datetime(2026, 11, 28, 9, 55)
            while t < datetime(2026, 11, 28, 12, 0):
                if lo <= t < hi:
                    rows.append({"start": _ms(t), "change": 0.05})
                t += timedelta(minutes=5)
        elif period == "hour":
            t = datetime(2026, 11, 1)
            while t < datetime(2026, 11, 28, 12, 0):
                if lo <= t < hi:
                    rows.append({"start": _ms(t), "change": 1.2})
                t += timedelta(hours=1)
        elif period == "month":
            rows.append({"start": _ms(datetime(2026, 11, 1)), "change": 800.0})
        return {ids[0]: rows}


def _store():
    st = BlockStore(":memory:")
    st.insert_config_period(CONFIG)
    # the Site's yield sensor as one array (the solar arrays design, 2 Dec 2026)
    st.save_solar_config([{"key": "a", "name": "Solar", "parent": None}],
                         [{"array": "a", "kind": "yield", "entity_id": SENSOR, "role": "primary"}])
    return st


def _sync(st, ha=None, sensor=SENSOR, now=NOW):
    return asyncio.run(sy.sync(ha or FakeHA(), st, sensor, now))


def _rows(st):
    return {r[0]: (round(r[1], 4), r[2]) for r in st._conn.execute(
        "SELECT period_start, kwh, source FROM solar_yield ORDER BY period_start")}


class TheHours(unittest.TestCase):

    def test_an_hour_is_halved_and_a_negative_one_refused(self):
        got, why = sy.hours_to_half_hours([{"start": _ms(datetime(2026, 6, 1, 11)), "change": 2.4},
                                           {"start": _ms(datetime(2026, 6, 1, 12)), "change": -0.3}])
        self.assertEqual(got, {"2026-06-01T11:00:00": 1.2, "2026-06-01T11:30:00": 1.2})
        self.assertEqual(why, {"negative": 1})


class TheSync(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.st = _store()
        cls.ha = FakeHA()
        cls.res = _sync(cls.st, cls.ha)
        cls.rows = _rows(cls.st)

    def test_five_minute_statistics_give_the_half_hour_exactly(self):
        self.assertEqual(self.rows["2026-11-28T10:00:00"], (0.3, "5minute"))
        self.assertEqual(self.rows["2026-11-28T11:30:00"], (0.3, "5minute"))

    def test_hours_give_the_history_halved_as_an_estimate(self):
        self.assertEqual(self.rows["2026-11-01T00:00:00"], (0.6, "hour"))
        self.assertEqual(self.rows["2026-11-28T09:30:00"], (0.6, "hour"))

    def test_an_estimate_never_replaces_a_five_minute_figure(self):
        # the hours reach 12:00 too; the half-hours the 5-minute rows covered kept theirs
        self.assertEqual(self.rows["2026-11-28T10:30:00"], (0.3, "5minute"))

    def test_ha_is_asked_for_kwh(self):
        self.assertTrue(all(u == {"energy": "kWh"} for _, u in self.ha.asks))

    def test_a_second_pass_asks_only_from_the_day_before(self):
        ha = FakeHA()
        _sync(self.st, ha)
        self.assertNotIn("month", [p for p, _ in ha.asks], "the history was read again")
        self.assertEqual(_rows(self.st), self.rows)

    def test_a_sensor_ha_has_no_statistics_for_is_asked_again(self):
        class Empty(FakeHA):
            async def get_statistics(self, ids, *a, **k):
                return {}
        st = _store()
        self.assertEqual(_sync(st, Empty())["reason"], "no_statistics")
        self.assertIsNone(st.get_meta(sy.HISTORY_KEY), "marked done with nothing read")
        _sync(st)
        self.assertEqual(_rows(st)["2026-11-01T00:00:00"], (0.6, "hour"))

    def test_another_sensors_rows_are_kept_apart(self):
        # the solar arrays design (2 Dec 2026): it cleared the table until then
        st = _store()
        _sync(st)
        st.upsert_solar_yield({"2020-01-01T00:00:00": 9.0}, "hour", SENSOR)
        _sync(st, sensor="sensor.other_yield")
        self.assertEqual(st._conn.execute("SELECT kwh FROM solar_yield WHERE sensor = ? AND period_start = ?",
                                          (SENSOR, "2020-01-01T00:00:00")).fetchone()[0], 9.0)
        self.assertEqual({r[0] for r in st._conn.execute("SELECT DISTINCT sensor FROM solar_yield")},
                         {SENSOR, "sensor.other_yield"})


class TheRows(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.st = _store()
        cp = cls.st.get_current_config_period_id()
        with cls.st._conn:
            for bs in ("2026-11-28T10:00:00", "2026-11-28T10:30:00"):
                cls.st._conn.execute(
                    "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, imp_rate, "
                    "imp_cost, exp_kwh, exp_cost, standing_charge) VALUES (?, ?, 'electricity_main', ?, 0.4, 0.25, "
                    "0.1, 0.2, 0.03, 0)", (bs, bs, cp))
        cls.before = usage_view.day_stats(cls.st, CONFIG, "Europe/London",
                                          "2026-11-28T00:00:00", "2026-11-29T00:00:00")
        cls.fp_before = cls.st.day_fingerprints("2026-11-28T00:00:00", "2026-11-29T00:00:00")
        cls.tok_before = cls.st.history_token("2026-11-29T00:00:00")
        cls.st.upsert_solar_yield({"2026-11-28T10:00:00": 0.3, "2026-11-28T10:30:00": 0.25}, "5minute", SENSOR)
        cls.st.upsert_solar_yield({"2026-11-28T11:00:00": 0.6}, "hour", SENSOR)
        cls.day = usage_view.day_stats(cls.st, CONFIG, "Europe/London",
                                       "2026-11-28T00:00:00", "2026-11-29T00:00:00")
        cls.hh = usage_view.slot_stats(cls.st, CONFIG, "Europe/London",
                                       "2026-11-28T00:00:00", "2026-11-29T00:00:00")

    def test_the_page_knows_there_is_a_yield_sensor(self):
        self.assertTrue(self.day["has_solar"])
        bare = BlockStore(":memory:")          # no array: no view
        self.assertFalse(usage_view._solar_meta(bare)["has_solar"])

    def test_the_day_carries_its_yield_and_the_estimated_part(self):
        r = self.day["rows"][0]
        self.assertEqual((r["solar_kwh"], r["solar_est_kwh"]), (1.15, 0.6))

    def test_the_half_hours_carry_theirs_and_none_where_none_is_held(self):
        by = {r["slot"]: r["solar_kwh"] for r in self.hh["rows"]}
        self.assertEqual(by["2026-11-28T10:00:00"], 0.3)
        self.assertEqual(by["2026-11-28T11:00:00"], 0.6)
        self.assertIsNone(by["2026-11-28T09:00:00"])

    def test_nothing_else_on_the_row_moves(self):
        strip = lambda r: {k: v for k, v in r.items() if not k.startswith("solar")}   # noqa: E731
        self.assertEqual([strip(r) for r in self.day["rows"]], [strip(r) for r in self.before["rows"]])

    def test_the_fingerprints_follow_it(self):
        self.assertNotEqual(self.st.day_fingerprints("2026-11-28T00:00:00", "2026-11-29T00:00:00"),
                            self.fp_before)
        self.assertNotEqual(self.st.history_token("2026-11-29T00:00:00"), self.tok_before)


class ThePvPowerSensor(unittest.TestCase):

    def test_a_batterys_moves_to_the_site_on_open(self):
        p = os.path.join(tempfile.mkdtemp(), "blocks.db")
        st = BlockStore(p)
        st.insert_config_period(CONFIG)
        st.close()
        c = sqlite3.connect(p)            # as an older EMT left it: on the battery, none on the main
        c.execute("UPDATE meters SET pv_power_sensor = CASE WHEN is_sub_meter = 1 THEN 'sensor.pv_power' END")
        c.commit()
        c.close()
        st = BlockStore(p)
        got = dict(st._conn.execute("SELECT meter_id, pv_power_sensor FROM meters").fetchall())
        sol = st.solar_config()
        st.close()
        # moved to the Site, and then (the solar arrays design, 2 Dec 2026) to its array, "Solar"
        self.assertEqual(got, {"electricity_main": None, "house_battery": None})
        self.assertEqual([a["name"] for a in sol["arrays"]], ["Solar"])
        self.assertEqual({(x["kind"], x["entity_id"]) for x in sol["sensors"]},
                         {("power", "sensor.pv_power"), ("yield", SENSOR)})


class TheView(unittest.TestCase):
    """Usage Stats' Solar yield view, run in node: the yield above the axis, the export below when ticked, a
    bar with nothing held a gap; and the metric the other views chose comes back on the way out."""

    @staticmethod
    def _node(js):
        import json
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            raise unittest.SkipTest("node not installed")
        r = subprocess.run([node, "-e", js], capture_output=True, text=True)
        if r.returncode:
            raise AssertionError("node: " + r.stderr.strip()[-300:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    @staticmethod
    def _fn(src, start):
        i = src.index(start)
        return src[i:src.index("\n}\n", i) + 3]

    def test_the_bars_and_the_metric(self):
        src = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
        js = ("var barShow = 'devices', barMetric = 'cost', barSolarPrevMetric = null, barExportColor = '#0f0';"
              "var BAR_SOLAR_COLOR = '#ff0'; var exp = {checked: false};"
              "var document = {getElementById: function (id) { return id === 'bar-solar-exp' ? exp : null; }};"
              "function barSetActive() {} function barSaveState() {} function barSyncUI() {} function barRender() {}"
              "function barSolar() { return barShow === 'solar'; }"
              "function barSolarExport() { var cb = document.getElementById('bar-solar-exp'); return !!(cb && cb.checked); }"
              "function barSolarFcOn() { return false; }"          # the forecast line and the planned export: test_solar_forecast
              "function barSolarPlanExp() { return null; }"
              + "var barSolarArrays = [], BAR_SOLAR_SHADES = ['#ff0'], barSolarShown = [];"
              + self._fn(src, "function barSolarBy(a) {")
              + self._fn(src, "function barSolarDetail() {")
              + self._fn(src, "function barSolarRestShown(id) {")
              + self._fn(src, "function barSolarInverters() {")
              + self._fn(src, "function barSolarSegments() {")
              + self._fn(src, "function barSolarSegValue(seg, a) {")
              + self._fn(src, "function barSolarDatasets(aggList) {")
              + self._fn(src, "function barSetShow(v, el) {")
              + "var aggs = [{solar_kwh: 2.5, exp_kwh: 1.25}, {solar_kwh: null, exp_kwh: 0.5}];"
              "var out = {}; barSetShow('solar'); out.inSolar = barMetric;"
              "out.off = barSolarDatasets(aggs).map(function (d) { return [d.label, d.data]; });"
              "exp.checked = true; out.on = barSolarDatasets(aggs).map(function (d) { return [d.label, d.data]; });"
              "barSetShow('devices'); out.back = barMetric; console.log(JSON.stringify(out));")
        got = self._node(js)
        self.assertEqual(got["inSolar"], "kwh")
        self.assertEqual(got["back"], "cost")
        self.assertEqual(got["off"], [["Solar yield", [2.5, None]]])
        self.assertEqual(got["on"], [["Solar yield", [2.5, None]], ["Export", [-1.25, -0.5]]])


class TheSolarCard(unittest.TestCase):
    """Live Power with solar and no battery (29 Nov 2026, the user asked): the Site's PV dial on a Solar card of its
    own. Its day is today's half-hours of yield (29 Dec 2026, the user; test_solar_forecast), and its expand button
    is there only with one."""

    def test_the_day_and_the_expand_wait_for_figures(self):
        src = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()
        i = src.index("function buildSocCard(meterId, info) {")
        fn = src[i:src.index("\n}\n", i)]
        self.assertIn("var isSolar = type === 'solar';", fn)
        self.assertIn("if ((isBatt || isSolar) && info.pv_entity) {", fn)
        self.assertIn("""title="Expand"' + (isSolar ? ' style="display:none;"' : '')""", fn)
        self.assertIn("""data-td-kind="' + (isSolar ? 'solar' : 'device')""", fn)
        self.assertIn("""(isSolar ? ' style="display:none;"' : '') + '></div>'""", fn)


if __name__ == "__main__":
    unittest.main()
