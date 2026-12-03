"""Solar inverters (the solar arrays design, inverters, 2 Dec 2026, the user): "a hierarchy of inverters and arrays …
if there's more than 1 string in an inverter with a power sensor for each it gets its own overview card, else the
single pv sensor stays on the battery card … if there's no yield sensors on the strings it should not use the arrays
in usage stats … the x button to remove should be a labelled Delete … Saving appears to save … it didn't stick."

- An inverter (a top-level row) can be linked to a battery; unset, the home's one battery when it has one inverter
  and one battery (worked out on read). Its PV total — its own power sensor, else its strings' added up — is that
  battery card's PV dial. An inverter with no battery, or with two or more string power sensors, has a Solar card.
- Usage Stats lists only strings with a yield sensor; an inverter none of whose strings has one is its total alone.
- Settings: names once among their siblings (two inverters may each have an "East"), a battery only on an inverter,
  and a refused save says why in the card and keeps the changes.

Discriminating: every test fails on the parent tree (no battery_links / live_power_plan, no battery_meter column,
`_solar_meta` listing every array, names unique across all arrays, the card re-rendering a refusal as saved),
except those marked GUARD.
"""
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "web"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import solar_yield as sy                      # noqa: E402
import usage_view                             # noqa: E402
from block_store import BlockStore            # noqa: E402

PAGE = open(os.path.join(_ROOT, "web", "templates", "meter_config.html"), encoding="utf-8").read()


def _cfg(arrays, power=()):
    """solar_config's shape: arrays (id, name, parent_id, battery_meter), and PV power sensors {array id: entity}."""
    return {"arrays": [dict({"parent_id": None, "battery_meter": None, "position": i}, **a) for i, a in enumerate(arrays)],
            "sensors": [{"array_id": a, "kind": "power", "role": "primary", "entity_id": e, "use_until": None}
                        for a, e in dict(power).items()]}


class TheBatteryLink(unittest.TestCase):

    def test_one_inverter_and_one_battery_link_by_themselves(self):
        self.assertEqual(sy.battery_links(_cfg([{"id": 1, "name": "Inverter"}]), ["house_battery"]), {1: "house_battery"})

    def test_two_inverters_wait_to_be_told(self):
        cfg = _cfg([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "Garage"}])
        self.assertEqual(sy.battery_links(cfg, ["house_battery"]), {1: None, 2: None})

    def test_a_chosen_battery_and_no_battery(self):
        cfg = _cfg([{"id": 1, "name": "Inverter", "battery_meter": "bat_b"},
                    {"id": 2, "name": "Garage", "battery_meter": "none"}])
        self.assertEqual(sy.battery_links(cfg, ["bat_a", "bat_b"]), {1: "bat_b", 2: None})

    def test_a_battery_no_longer_set_up_links_nothing(self):
        cfg = _cfg([{"id": 1, "name": "Inverter", "battery_meter": "gone"}])
        self.assertEqual(sy.battery_links(cfg, ["house_battery"]), {1: None})


class TheLivePowerPlan(unittest.TestCase):

    def test_a_linked_inverter_puts_its_total_on_the_battery_card(self):
        # one inverter, one battery, the inverter's own power sensor: as the Site's PV dial was
        plan = sy.live_power_plan(_cfg([{"id": 1, "name": "Inverter"}], {1: "sensor.inv_w"}), ["house_battery"])
        self.assertEqual(plan, {"battery": {"house_battery": ["sensor.inv_w"]}, "cards": []})

    def test_without_its_own_sensor_the_total_is_its_strings_added_up(self):
        cfg = _cfg([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "East", "parent_id": 1}], {2: "sensor.east_w"})
        self.assertEqual(sy.live_power_plan(cfg, ["house_battery"])["battery"], {"house_battery": ["sensor.east_w"]})

    def test_two_string_power_sensors_give_the_inverter_a_card_of_strings(self):
        cfg = _cfg([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "East", "parent_id": 1},
                    {"id": 3, "name": "West", "parent_id": 1}], {1: "sensor.inv_w", 2: "sensor.east_w", 3: "sensor.west_w"})
        plan = sy.live_power_plan(cfg, ["house_battery"])
        self.assertEqual(plan["battery"], {"house_battery": ["sensor.inv_w"]})       # the total stays on the battery
        self.assertEqual(plan["cards"], [{"id": 1, "name": "Inverter",
                                          "dials": [("East", ["sensor.east_w"]), ("West", ["sensor.west_w"])]}])

    def test_an_inverter_with_no_battery_has_a_card_of_its_own(self):
        cfg = _cfg([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "Garage", "battery_meter": "none"}],
                   {1: "sensor.inv_w", 2: "sensor.garage_w"})
        plan = sy.live_power_plan(cfg, ["house_battery"])          # two inverters: neither linked by itself
        self.assertEqual(plan["battery"], {})
        self.assertEqual([(c["name"], c["dials"]) for c in plan["cards"]],
                         [("Inverter", [("PV", ["sensor.inv_w"])]), ("Garage", [("PV", ["sensor.garage_w"])])])

    def test_the_battery_card_adds_its_strings_up_and_reads_each_string(self):
        import test_server as TS
        states = {"sensor.east_w": ("1500", "W"), "sensor.west_w": ("0.5", "kW"), "sensor.off_w": ("unavailable", "W")}
        ha = mock.Mock()
        ha.get_state.side_effect = lambda e: states[e][0]
        ha.get_attributes.side_effect = lambda e: {"unit_of_measurement": states[e][1]}
        out = TS.server._build_soc_response({
            "house_battery": {"type": "battery", "pv_entity": "sensor.east_w",
                              "pv_entities": ["sensor.east_w", "sensor.west_w", "sensor.off_w"]},
            "solar_1": {"type": "solar", "pv_entity": "sensor.east_w",
                        "pv_dials": [{"label": "East", "entities": ["sensor.east_w"]},
                                     {"label": "Off", "entities": ["sensor.off_w"]}]}}, ha)
        self.assertAlmostEqual(out["house_battery"]["pv_kw"], 2.0)
        self.assertEqual([(d["label"], d["kw"]) for d in out["solar_1"]["pv_dials"]], [("East", 1.5), ("Off", None)])


class TheUsageStatsStack(unittest.TestCase):

    def _meta(self, arrays, yields):
        st = mock.Mock()
        st.solar_config.return_value = {
            "arrays": [dict({"parent_id": None}, **a) for a in arrays],
            "sensors": [{"array_id": a, "kind": "yield", "role": "primary", "entity_id": "sensor.y%d" % a} for a in yields]}
        return usage_view._solar_meta(st)

    def test_a_string_without_a_yield_sensor_is_not_stacked(self):
        m = self._meta([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "East", "parent_id": 1},
                        {"id": 3, "name": "Porch", "parent_id": 1}], [1, 2])
        self.assertEqual([(a["name"], a["combined"]) for a in m["solar_arrays"]], [("Inverter", True), ("East", False)])

    def test_an_inverter_whose_strings_have_no_yield_is_its_total_alone(self):
        m = self._meta([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "East", "parent_id": 1}], [1])
        self.assertEqual([(a["name"], a["combined"], a["measured"]) for a in m["solar_arrays"]], [("Inverter", False, True)])

    def test_an_inverter_with_no_figure_is_left_out(self):
        m = self._meta([{"id": 1, "name": "Inverter"}, {"id": 2, "name": "Garage"}], [1])
        self.assertEqual([a["name"] for a in m["solar_arrays"]], ["Inverter"])


class TheSave(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import test_server as TS
        cls.server = TS.server

    def check(self, body):
        return self.server._solar_check(body, "Europe/London")

    def test_two_inverters_may_each_have_a_string_called_east(self):
        _a, _s, err = self.check({"arrays": [{"key": "i", "name": "Inverter"}, {"key": "e", "name": "East", "parent": "i"},
                                             {"key": "g", "name": "Garage"}, {"key": "f", "name": "East", "parent": "g"}],
                                  "sensors": []})
        self.assertIsNone(err)

    def test_one_inverter_with_two_strings_of_one_name_is_refused(self):
        _a, _s, err = self.check({"arrays": [{"key": "i", "name": "Inverter"}, {"key": "e", "name": "East", "parent": "i"},
                                             {"key": "f", "name": "east", "parent": "i"}], "sensors": []})
        self.assertEqual(err, "Inverter has two strings called east")

    def test_a_battery_goes_on_an_inverter_not_a_string(self):
        _a, _s, err = self.check({"arrays": [{"key": "i", "name": "Inverter"},
                                             {"key": "e", "name": "East", "parent": "i", "battery": "house_battery"}],
                                  "sensors": []})
        self.assertIn("the battery goes on its inverter", err)

    def test_the_store_keeps_an_inverters_battery(self):
        st = BlockStore(":memory:")
        arrays, sensors, err = self.check({"arrays": [{"key": "i", "name": "Inverter", "battery": "none"},
                                                      {"key": "e", "name": "East", "parent": "i"}], "sensors": []})
        st.save_solar_config(arrays, sensors)
        self.assertEqual([(a["name"], a["battery_meter"]) for a in st.solar_config()["arrays"]],
                         [("Inverter", "none"), ("East", None)])

    def test_a_database_from_before_gains_the_battery_column(self):
        p = os.path.join(tempfile.mkdtemp(), "blocks.db")
        BlockStore(p).close()
        c = sqlite3.connect(p)                 # solar_arrays as 2026.12.1 left it
        c.execute("DROP TABLE solar_arrays")
        c.execute("CREATE TABLE solar_arrays (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, parent_id INTEGER, "
                  "position INTEGER NOT NULL DEFAULT 0, show_power INTEGER NOT NULL DEFAULT 1, added_at TEXT NOT NULL)")
        c.execute("INSERT INTO solar_arrays (name, added_at) VALUES ('Solar', 'x')")
        c.commit()
        c.close()
        st = BlockStore(p)
        self.assertEqual([(a["name"], a["battery_meter"]) for a in st.solar_config()["arrays"]], [("Solar", None)])


class TheCard(unittest.TestCase):
    """The Solar card's script, read from the page (its behaviour in the browser is checked by hand)."""

    def _fn(self, name):
        i = PAGE.index("function %s(" % name)
        depth, j = 0, PAGE.index("{", i)
        while True:
            depth += {"{": 1, "}": -1}.get(PAGE[j], 0)
            if PAGE[j] == "}" and depth == 0:
                return PAGE[i:j + 1]
            j += 1

    def test_a_refused_save_is_said_in_the_card_and_keeps_the_changes(self):
        save = self._fn("solarSave")
        refused = save[save.index("} catch (e) {"):]
        self.assertIn("solar.error = 'Not saved: ' + e.message", refused)
        self.assertIn("solar.dirty = true", refused)
        self.assertNotIn("solarFromApi", refused)            # never the server's (unchanged) state, as if saved

    def test_deleting_is_a_labelled_button_and_emts_own_dialog(self):
        block = PAGE[PAGE.index("// ── Solar: inverters and their strings"):PAGE.index("// ── Entity dropdown")]
        self.assertNotIn("confirm(", block.replace("solarConfirm(", ""))
        # labelled ✕ Remove since §6 (3 Dec 2026), the devices' word
        self.assertIn('data-act="remove" data-a="\' + a.key + \'">✕ Remove</button>', block)
        self.assertNotIn('">✕</button>', block)              # never the bare ✕ again
        self.assertIn("+ Add another inverter", block)
        self.assertIn('data-act="add-string"', block)


if __name__ == "__main__":
    unittest.main()
