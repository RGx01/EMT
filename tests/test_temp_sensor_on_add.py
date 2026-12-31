"""
A heat pump's outdoor temperature and a water heater's tank, asked when the device is added (12 Dec 2026, the user:
"where can the temperature sensor be added?" — only on the device's card, after adding it; "add it to both, heat
pump too").

The Add device form and the first-run wizard's step for each now ask for it beside the power sensor, filtered to
temperature sensors, and save it as the card does: `outdoor_temp_sensor` for a heat pump, `tank_temp_sensor` for a
water heater. Change Setup reads it back, so a sensor set on the card is not dropped when the wizard saves.

Checked in the local preview: the add form's field and label for each type, and the meta it builds.

Discriminating: every test fails on the parent tree.
"""
import os
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "meter_config.html"), encoding="utf-8").read()


def _fn(name):
    i = PAGE.index("function %s(" % name)
    depth, j = 0, PAGE.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(PAGE[j], 0)
        if PAGE[j] == "}" and depth == 0:
            return PAGE[i:j + 1]
        j += 1


class TheAddForm(unittest.TestCase):

    def test_it_asks_beside_the_power_sensor(self):
        form = PAGE[PAGE.index('<div id="newdev-hp-fields">'):PAGE.index("<!-- Common fields -->")]
        self.assertIn('id="newdev-temp-sensor"', form)
        self.assertIn('data-field="temp"', form)
        self.assertIn('<span id="newdev-temp-label">Outdoor</span> Temperature Sensor', form)

    def test_named_for_the_type_and_cleared_each_time(self):
        add = _fn("addDevice")
        self.assertIn("document.getElementById('newdev-temp-label').textContent       = type === 'water_heater' ? 'Tank' : 'Outdoor';", add)
        self.assertIn("'newdev-temp-sensor'", add)

    def test_saved_as_the_card_saves_it(self):
        self.assertIn("if (tmp) meta[type === 'water_heater' ? 'tank_temp_sensor' : 'outdoor_temp_sensor'] = tmp;",
                      _fn("confirmAddDevice"))

    def test_its_list_is_temperatures(self):
        self.assertIn("temp:     'outdoor_temp_sensor',", _fn("setupAdEntityDropdowns"))


class TheWizard(unittest.TestCase):

    def test_its_step_asks_for_both_types(self):
        step = _fn("wizStepSubSensors")
        self.assertIn("buildWizEntity('wiz-sub-' + devId + '-temp', sd.temp||'')", step)
        self.assertIn("(devId === 'water' ? 'Tank' : 'Outdoor') + ' Temperature Sensor", step)

    def test_it_saves_each_to_its_own_setting(self):
        self.assertIn("...(devId === 'heat' && sd.temp ? { outdoor_temp_sensor: sd.temp } : {}),", PAGE)
        self.assertIn("...(devId === 'water' && sd.temp ? { tank_temp_sensor: sd.temp } : {}),", PAGE)

    def test_change_setup_reads_it_back(self):
        self.assertIn("temp:                  m.meta.outdoor_temp_sensor || m.meta.tank_temp_sensor || '',", PAGE)
        self.assertIn("if (tempEl)   wiz.data.subMeters[devId].temp = tempEl.value.trim();", PAGE)

    def test_its_list_is_temperatures(self):
        self.assertIn("else if (/-temp$/.test(id))             field = 'outdoor_temp_sensor';", _fn("showDropById"))


if __name__ == "__main__":
    unittest.main()
