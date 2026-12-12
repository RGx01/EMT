"""
A water heater device (12 Dec 2026, the user: "a Water Heater Device to the device picker").

One type, `water_heater`, for an immersion heater on its own, on a timer or fed by a solar diverter (an Eddi).
It is a pure consumer, like the heat pump: its sensor reports the energy it used, its solar is clipped at the grid
boundary, and only the grid share is priced — so pricing and the split are unchanged, and nothing here tests them.
What it adds: the picker's button and the type's option (setup page and first-run wizard), an Overview card for its
power sensor, its Insights card and period line, and a home era kind.

Checked in the local preview: the picker, the add form's power-sensor label, the device card's type list.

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
