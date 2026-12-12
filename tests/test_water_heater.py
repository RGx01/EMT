"""
A water heater device (12 Dec 2026, the user: "a Water Heater Device to the device picker").

One type, `water_heater`, for an immersion heater on its own, on a timer or fed by a solar diverter (an Eddi).
It is a pure consumer, like the heat pump: its sensor reports the energy it used, its solar is clipped at the grid
boundary, and only the grid share is priced — so pricing and the split are unchanged, and nothing here tests them.
What it adds: the picker's button and the type's option (setup page and first-run wizard), an Overview card for its
power sensor, its Insights card and period line, and a home era kind.

Checked in the local preview: the picker, the add form's power-sensor label, the device card's type list.

Its tank temperature (TheTank) was added after the user asked for it.

Discriminating: every test fails on the parent tree except the one labelled GUARD.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import home_eras as H                       # noqa: E402
import meter_roles                          # noqa: E402

CONFIG = open(os.path.join(_ROOT, "web", "templates", "meter_config.html"), encoding="utf-8").read()
LIVE = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()
INSIGHTS = open(os.path.join(_ROOT, "web", "templates", "insights.html"), encoding="utf-8").read()
CHARTS = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()


def _fn(page, name):
    i = page.index("function %s(" % name)
    depth, j = 0, page.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(page[j], 0)
        if page[j] == "}" and depth == 0:
            return page[i:j + 1]
        j += 1


def _node(js):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.js")
        with open(p, "w", encoding="utf-8") as f:
            f.write(js)
        r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class ThePicker(unittest.TestCase):

    def test_the_add_device_tab_offers_it(self):
        panel = CONFIG[CONFIG.index('<div id="add-device-panel" data-panel="add">'):]
        panel = panel[:panel.index('<div id="add-device-form"')]
        self.assertIn("addDevice('water_heater')", panel)
        self.assertIn("<span>Water Heater</span>", panel)

    def test_its_form_asks_for_a_power_sensor_and_keeps_it(self):
        add = _fn(CONFIG, "addDevice")
        self.assertIn("type === 'heat_pump' || type === 'water_heater' ? '' : 'none'", add)
        self.assertIn("water_heater: 'Water Heater'", add)
        self.assertIn("} else if (type === 'heat_pump' || type === 'water_heater') {", _fn(CONFIG, "confirmAddDevice"))

    def test_a_device_card_can_be_typed_one_and_names_it_when_locked(self):
        self.assertIn('<option value="water_heater"', CONFIG)
        self.assertIn("meta.meter_type==='water_heater' ? '🚿 Water Heater'", CONFIG)
        self.assertIn("((isEV || isHeatPump || isWaterHeater)", CONFIG)

    def test_the_wizard_offers_it_and_saves_its_type(self):
        self.assertIn("{ id: 'water',   icon: '🚿', label: 'Water Heater'", _fn(CONFIG, "wizStepDevices"))
        self.assertIn("water:   { v2x_capable: false, meter_type: 'water_heater' }", CONFIG)
        self.assertIn("typeMap = { ev: 'ev', battery: 'battery', heat: 'heat_pump', water: 'water_heater' }", CONFIG)
        # Change Setup finds the one it made, so its sensors are not dropped on the next save
        self.assertIn("heat_pump: 'heat', water_heater: 'water' };", CONFIG)

    def test_GUARD_its_role_is_its_type_and_no_id_is_guessed_one(self):
        """GUARD: an explicit type was already its own role; `heater` was never a guess."""
        self.assertEqual(meter_roles.role("sub_meter_1", {"meter_type": "water_heater"}), "water_heater")
        self.assertIsNone(meter_roles.role_from_name("water_heater"))


class TheOverview(unittest.TestCase):

    def test_its_power_sensor_makes_a_card(self):
        from tests.test_server import make_client, server
        meta = {"sub_meter": False, "block_minutes": 30, "timezone": "UTC", "billing_day": 1,
                "currency_symbol": "£", "currency_code": "GBP"}
        wh = {"sub_meter": True, "parent_meter": "electricity_main", "meter_type": "water_heater",
              "device": "Immersion", "device_power_sensor": "sensor.immersion_power"}
        cfg = {"meters": {"electricity_main": {"meta": meta, "channels": {"import": {"read": "sensor.imp"}}},
                          "wh": {"meta": wh, "channels": {"import": {"read": "sensor.immersion_kwh"}}}}}
        client = make_client()
        with mock.patch.object(server, "load_config", lambda: cfg):
            server._ha_client.get_state.side_effect = lambda e: {"sensor.immersion_power": "2900"}.get(e)
            server._ha_client.get_attributes.return_value = {"unit_of_measurement": "W"}
            d = client.get("/api/power").get_json()
        card = d["soc_sensors"]["wh"]
        self.assertEqual(card["type"], "water_heater")
        self.assertAlmostEqual(card["power_kw"], 2.9)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_the_card_is_the_heaters(self):
        js = ("var TD_COL = {temp: '#f59e0b'};\nfunction socColour(){ return '#0f0'; }\n"
              + _fn(LIVE, "buildSocCard")
              + "\nconsole.log(JSON.stringify(buildSocCard('wh', {type: 'water_heater', label: 'Immersion',"
                " power_entity: 'sensor.p'})));")
        html = _node(js)
        self.assertIn("🚿 Immersion", html)
        self.assertIn("⚡ Heater", html)
        self.assertNotIn("Heat Pump", html)

    def test_its_gauge_reads_heating(self):
        self.assertIn("label = isHeatPump ? 'Consumption' : isWaterHeater ? 'Heating' : 'Charging';", LIVE)


class TheTank(unittest.TestCase):
    """Its tank's temperature (12 Dec 2026, the user: "this should've been asked for"), as a heat pump's outdoor one:
    `meters.tank_temp_sensor`, sampled into `sub_meter_history.temp_c`, a gauge beside its power and its chart's
    second line, named "Tank"."""

    def test_the_setting_round_trips_and_clears(self):
        from block_store import BlockStore
        st = BlockStore(":memory:")
        try:
            cfg = {"meters": {"electricity_main": {"meta": {"timezone": "UTC", "billing_day": 1}, "channels": {}},
                              "wh": {"meta": {"sub_meter": True, "meter_type": "water_heater", "device": "Immersion",
                                              "tank_temp_sensor": "sensor.tank"}, "channels": {}}}}
            st.insert_config_period(cfg)
            meta = st.config_from_db(st.get_current_config_period_id())["meters"]["wh"]["meta"]
            self.assertEqual(meta.get("tank_temp_sensor"), "sensor.tank")
            cfg["meters"]["wh"]["meta"].pop("tank_temp_sensor")
            st.insert_config_period(cfg)
            meta = st.config_from_db(st.get_current_config_period_id())["meters"]["wh"]["meta"]
            self.assertNotIn("tank_temp_sensor", meta)
        finally:
            st.close()

    def test_an_older_database_gains_the_column_on_open(self):
        import sqlite3
        from block_store import BlockStore
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            BlockStore(path).close()
            raw = sqlite3.connect(path)
            raw.execute("ALTER TABLE meters DROP COLUMN tank_temp_sensor")
            raw.commit()
            raw.close()
            st = BlockStore(path)
            self.assertIn("tank_temp_sensor", {r[1] for r in st._conn.execute("PRAGMA table_info(meters)")})
            st.close()
        finally:
            os.remove(path)

    def test_the_v4_import_carries_the_column(self):
        from v4import import rules
        self.assertIn("tank_temp_sensor", dict(rules.CARRY)["meters"])

    def test_the_engine_samples_it(self):
        src = open(os.path.join(_ROOT, "engine.py"), encoding="utf-8").read()
        self.assertIn('temp_s = meta.get("outdoor_temp_sensor") or meta.get("tank_temp_sensor")', src)

    def test_meter_config_offers_it_on_a_water_heater(self):
        self.assertIn("buildEntityInput(meterId + '__tank_temp__tank_temp_sensor'", CONFIG)
        self.assertIn("tank_temp_sensor:        { units: ['°C', '°F', 'C', 'F', 'K']", CONFIG)
        self.assertIn("} else if (ch === 'tank_temp') {", CONFIG)

    def test_the_card_and_the_chart_name_it_the_tank(self):
        from tests.test_server import make_client, server
        from block_store import BlockStore
        from datetime import datetime, timedelta, timezone
        cfg = {"meters": {
            "electricity_main": {"meta": {"timezone": "UTC", "billing_day": 1}},
            "wh": {"meta": {"sub_meter": True, "device": "Immersion", "meter_type": "water_heater",
                            "device_power_sensor": "sensor.wh", "tank_temp_sensor": "sensor.tank"}}}}
        st = BlockStore(os.path.join(tempfile.mkdtemp(), "blocks.db"))
        t0 = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
        st.append_sub_meter_history((t0 + timedelta(minutes=2)).isoformat(), "wh", None, 2.9, 55.0)
        client = make_client()
        with mock.patch.object(server, "load_config", lambda: cfg), \
             mock.patch.object(server.store_access, "store", lambda: st), \
             mock.patch.object(server, "_config_timezone", lambda: "UTC"):
            server._ha_client.get_state.side_effect = lambda e: {"sensor.wh": "2900", "sensor.tank": "56.5"}.get(e)
            server._ha_client.get_attributes.side_effect = lambda e: {"unit_of_measurement":
                                                                       "°C" if e == "sensor.tank" else "W"}
            card = client.get("/api/power").get_json()["soc_sensors"]["wh"]
            days = client.get("/api/overview/days").get_json()["devices"]["wh"]
        st.close()
        self.assertEqual((card["temp_entity"], card["temp_c"]), ("sensor.tank", 56.5))
        self.assertEqual(days["temp_name"], "Tank")
        self.assertEqual(days["temp"]["today"], [[2.0, 55.0]])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_its_gauge_reads_the_tank_on_its_own_range(self):
        js = ("var TD_COL = {temp: '#f59e0b'};\nfunction socColour(){ return '#0f0'; }\n"
              + "var TEMP_LO = -10, TEMP_HI = 30, TANK_LO = 20, TANK_HI = 70;\n"
              + _fn(LIVE, "buildSocCard") + "\n" + _fn(LIVE, "_tempFrac")
              + "\nconsole.log(JSON.stringify([buildSocCard('wh', {type: 'water_heater', label: 'Immersion',"
                " power_entity: 'sensor.p', temp_entity: 'sensor.t'}), _tempFrac(45, TANK_LO, TANK_HI), _tempFrac(10)]));")
        html, tank, outdoor = _node(js)
        self.assertIn("🌡️ Tank", html)
        self.assertEqual((tank, outdoor), (0.5, 0.5))
        self.assertIn("var tank = !!card && card.getAttribute('data-type') === 'water_heater';", LIVE)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_the_charts_line_takes_its_name(self):
        js = ("var TD_NAME = {temp: 'Outdoor'};\n" + _fn(LIVE, "_tdSeries")
              + "\nvar d = {devices: {w: {out: false, energy: {today: {}, yesterday: {}}, temp_name: 'Tank',"
                " temp: {today: [[1, 55]], yesterday: []}}, h: {out: false, energy: {today: {}, yesterday: {}},"
                " temp: {today: [], yesterday: []}}}};"
              + "\nconsole.log(JSON.stringify([_tdSeries(d, 'device', 'w', 'energy').y2.label,"
                " _tdSeries(d, 'device', 'h', 'energy').y2.label]));")
        self.assertEqual(_node(js), ["Tank", "Outdoor"])


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TheInsights(unittest.TestCase):

    def test_its_card(self):
        got = _node(_fn(INSIGHTS, "uDeviceMeta")
                    + "\nconsole.log(JSON.stringify([uDeviceMeta({meter_type: 'water_heater'}),"
                      " uDeviceMeta({meter_type: 'mystery'}).order]));")
        self.assertEqual((got[0]["icon"], got[0]["title"], got[0]["order"]), ("🚿", "Water Heater", 4))
        self.assertEqual(got[1], 5)          # a device of no known type after it

    def test_its_line_against_the_period_before(self):
        self.assertIn("} else if (sm.meter_type === 'water_heater') {", INSIGHTS)
        self.assertIn("'Water heater <strong>' + sign(whPct) + whPct + '%</strong>'", INSIGHTS)


class TheEra(unittest.TestCase):

    def test_a_water_heater_fitted_is_an_era(self):
        era = H.clean_one({"id": "0a1b2c3d", "kind": "water_heater", "label": "Immersion fitted",
                           "start": "2025-06-01", "kw": 3.0})
        self.assertEqual((era["kind"], era["kw"]), ("water_heater", 3.0))

    def test_the_page_offers_the_kind(self):
        self.assertIn("water_heater: {icon: '🚿', name: 'Water heater',   kw: 'Rated kW'}", CHARTS)


if __name__ == "__main__":
    unittest.main()
