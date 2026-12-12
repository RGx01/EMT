"""
Change Setup keeps a device's other settings (12 Dec 2026).

Re-running the setup wizard over an existing config rebuilt each device it manages from the wizard's own fields, so
everything else on it was lost at the save: a power sensor's invert and unit override, the chart's colour and rate
line, an archived date. (History sensors were safe: a save that leaves `history_reads` out keeps them, block_store
`_sync_device_sensors`.) The main meter already had a non-destructive merge for the same reason.

Now `wizMergeDevice` lays the wizard's answers over the existing device: its own fields (`WIZ_DEVICE_META`) are the
wizard's, set or cleared; any other setting and channel key is kept.

Reproduced in the local preview before the fix — a battery's unit override and chart colour, an EV charger's invert
and unit, gone from the posted config — and checked after it, with the save stubbed: all kept, a SoC sensor cleared in
the wizard cleared, a rename applied.

Discriminating: every test fails on the parent tree.
"""
import json
import os
import shutil
import subprocess
import tempfile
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


def _var(name):
    i = PAGE.index("var %s = " % name)
    return PAGE[i:PAGE.index(";", i) + 1]


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TheMerge(unittest.TestCase):

    def _merge(self, prev, built):
        js = (_var("WIZ_DEVICE_META") + "\n" + _fn("wizMergeDevice")
              + "\nconsole.log(JSON.stringify(wizMergeDevice(%s, %s)));" % (json.dumps(prev), json.dumps(built)))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(js)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    PREV = {"meta": {"sub_meter": True, "meter_type": "battery", "device": "Battery", "soc_sensor": "sensor.soc",
                     "inverter_power_sensor": "sensor.inv", "inverter_power_unit": "W", "retired_at": None},
            "channels": {"import": {"read": "sensor.charge", "rate": "", "rate_source": "main",
                                    "history_reads": ["sensor.old_charge"], "bar_color": "#123456",
                                    "rate_line": "dashed"},
                         "export": {"read": "sensor.discharge"}}}

    def test_what_the_wizard_does_not_ask_is_kept(self):
        built = {"meta": {"sub_meter": True, "meter_type": "battery", "device": "Battery", "soc_sensor": "sensor.soc",
                          "inverter_power_sensor": "sensor.inv"},
                 "channels": {"import": {"read": "sensor.charge", "rate": "", "rate_source": "main"}}}
        m = self._merge(self.PREV, built)
        self.assertEqual(m["meta"]["inverter_power_unit"], "W")
        self.assertEqual((m["channels"]["import"]["bar_color"], m["channels"]["import"]["rate_line"]),
                         ("#123456", "dashed"))
        self.assertEqual(m["channels"]["import"]["history_reads"], ["sensor.old_charge"])
        self.assertEqual(m["channels"]["export"], {"read": "sensor.discharge"})

    def test_the_wizards_answers_win_and_a_blank_one_clears(self):
        built = {"meta": {"sub_meter": True, "meter_type": "battery", "device": "Home Battery",
                          "inverter_power_sensor": "sensor.inv2"},
                 "channels": {"import": {"read": "sensor.charge2", "rate": "", "rate_source": "main"}}}
        m = self._merge(self.PREV, built)
        self.assertEqual(m["meta"]["device"], "Home Battery")
        self.assertEqual(m["meta"]["inverter_power_sensor"], "sensor.inv2")
        self.assertNotIn("soc_sensor", m["meta"])                  # cleared in the wizard
        self.assertEqual(m["channels"]["import"]["read"], "sensor.charge2")

    def test_a_temperature_sensor_cleared_in_the_wizard_is_cleared(self):
        prev = {"meta": {"meter_type": "heat_pump", "outdoor_temp_sensor": "sensor.out", "device_power_invert": True},
                "channels": {"import": {"read": "sensor.hp"}}}
        built = {"meta": {"meter_type": "heat_pump", "device": "Heat Pump"}, "channels": {"import": {"read": "sensor.hp"}}}
        m = self._merge(prev, built)
        self.assertNotIn("outdoor_temp_sensor", m["meta"])
        self.assertTrue(m["meta"]["device_power_invert"])


class TheApply(unittest.TestCase):

    def test_change_setup_merges_over_an_existing_device(self):
        self.assertIn("config.meters[subId] = existing ? wizMergeDevice(config.meters[existing], built) : built;",
                      _fn("wizApplyAndClose"))


if __name__ == "__main__":
    unittest.main()
