"""Solar arrays (the solar arrays design, 2 Dec 2026, the user): "the ability to add arrays as well as combined
arrays … stack individual arrays within the combined array … historical sensors much in the same way we can with
devices".

- The upgrade: the Site's yield and PV power sensors become one array, "Solar", with their half-hours and history
  mark kept (nothing fetched again); `solar_yield` is rebuilt keyed by sensor.
- An array's half-hour is worked out on read from its sensors, newest first: the newest holding it wins, a 0 gives
  way to an older sensor holding more, a history sensor's use-until date is honoured.
- A combined array with a sensor of its own is its own figure; with none, its arrays added up. The Site is its
  top-level arrays: a combined array counted once.
- Settings' save is checked (one entity per kind on one array, one level of combined arrays) and a yield sensor
  taken off every array takes its half-hours with it; a use-until date is a local day, inclusive.
- Usage Stats' rows carry each array's yield; Live Power's dials are the ticked arrays', else the combined one's.

Discriminating: every test fails on the parent tree (no solar_arrays table, no solar_yield.resolve, no /api/solar).
"""
import os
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

CONFIG = {"meters": {
    "electricity_main": {"meta": {"billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
                                  "currency_symbol": "£", "currency_code": "GBP",
                                  "solar_yield_sensor": "sensor.site_yield", "pv_power_sensor": "sensor.site_pv"},
                         "channels": {"import": {}, "export": {}}},
}}
A, B, C = "2026-11-28T10:00:00", "2026-11-28T10:30:00", "2026-11-28T11:00:00"


def _cfg(arrays, sensors):
    """solar_config's shape: arrays (id, name, parent_id, show_power) and sensors (array_id, kind, entity_id, role,
    use_until), in the order given."""
    return {"arrays": [dict({"show_power": 1, "position": i}, **a) for i, a in enumerate(arrays)],
            "sensors": [dict({"kind": "yield", "role": "primary", "use_until": None}, **x) for x in sensors]}


class TheUpgrade(unittest.TestCase):
    """A 2026.12.0 database: solar_yield keyed by the half-hour, the Site's sensors on the main meter."""

    @classmethod
    def setUpClass(cls):
        p = os.path.join(tempfile.mkdtemp(), "blocks.db")
        st = BlockStore(p)
        st.insert_config_period(CONFIG)
        st.set_meta("solar_yield_history", {"sensor": "sensor.site_yield", "from": "2024-06-01T00:00:00",
                                            "through": "2026-11-28T12:00:00"})
        st.close()
        c = sqlite3.connect(p)             # as 2026.12.0 left it
        c.execute("DROP TABLE solar_yield")
        c.execute("DROP TABLE solar_arrays")
        c.execute("DROP TABLE solar_sensors")
        c.execute("CREATE TABLE solar_yield (period_start TEXT NOT NULL PRIMARY KEY, kwh REAL NOT NULL, "
                  "source TEXT NOT NULL CHECK (source IN ('5minute', 'hour')), sensor TEXT NOT NULL, "
                  "recorded_at TEXT NOT NULL)")
        c.executemany("INSERT INTO solar_yield VALUES (?, ?, ?, 'sensor.site_yield', 'x')",
                      [(A, 0.3, "5minute"), (B, 0.6, "hour")])
        c.commit()
        c.close()
        cls.st = BlockStore(p)

    def test_the_sites_sensors_become_one_array(self):
        cfg = self.st.solar_config()
        self.assertEqual([(a["name"], a["parent_id"]) for a in cfg["arrays"]], [("Solar", None)])
        self.assertEqual({(x["kind"], x["entity_id"], x["role"], x["origin"]) for x in cfg["sensors"]},
                         {("yield", "sensor.site_yield", "primary", "site"), ("power", "sensor.site_pv", "primary", "site")})

    def test_the_half_hours_are_kept_by_sensor(self):
        self.assertEqual(sorted(self.st.solar_yield_rows("2026", "2027")),
                         [("sensor.site_yield", A, 0.3, False), ("sensor.site_yield", B, 0.6, True)])
        pk = [r[1] for r in self.st._conn.execute("PRAGMA table_info(solar_yield)") if r[5]]
        self.assertEqual(sorted(pk), ["period_start", "sensor"])

    def test_its_history_mark_becomes_its_sensors(self):
        self.assertEqual(self.st.get_meta(sy.HISTORY_KEY),
                         {"sensor.site_yield": {"from": "2024-06-01T00:00:00", "through": "2026-11-28T12:00:00"}})

    def test_the_meters_columns_are_cleared_and_a_second_open_does_nothing(self):
        self.assertEqual(self.st._conn.execute(
            "SELECT solar_yield_sensor, pv_power_sensor FROM meters WHERE is_sub_meter = 0").fetchone()[:], (None, None))
        self.st._solar_to_arrays()
        self.assertEqual(len(self.st.solar_config()["arrays"]), 1)


class TheResolve(unittest.TestCase):
    """solar_yield.resolve: an array's half-hours from its sensors, worked out on read."""

    def test_the_newest_sensor_holding_a_half_hour_wins(self):
        cfg = _cfg([{"id": 1, "name": "Roof", "parent_id": None}],
                   [{"array_id": 1, "entity_id": "new"}, {"array_id": 1, "entity_id": "old", "role": "secondary"}])
        got = sy.resolve(cfg, [("new", A, 0.5, False), ("old", A, 0.7, False), ("old", B, 0.4, True)])
        self.assertEqual(got["arrays"][1], {A: (0.5, 0.0), B: (0.4, 0.4)})

    def test_a_zero_gives_way_to_an_older_sensor_holding_more(self):
        cfg = _cfg([{"id": 1, "name": "Roof", "parent_id": None}],
                   [{"array_id": 1, "entity_id": "new"}, {"array_id": 1, "entity_id": "old", "role": "secondary"}])
        got = sy.resolve(cfg, [("new", A, 0.0, False), ("old", A, 0.7, False), ("new", B, 0.0, False)])
        self.assertEqual(got["arrays"][1], {A: (0.7, 0.0), B: (0.0, 0.0)})

    def test_a_history_sensor_is_not_used_from_its_use_until(self):
        cfg = _cfg([{"id": 1, "name": "Roof", "parent_id": None}],
                   [{"array_id": 1, "entity_id": "new"},
                    {"array_id": 1, "entity_id": "old", "role": "secondary", "use_until": B}])
        got = sy.resolve(cfg, [("old", A, 0.7, False), ("old", B, 0.8, False), ("old", C, 0.9, False),
                               ("new", C, 0.0, False)])
        self.assertEqual(got["arrays"][1], {A: (0.7, 0.0), C: (0.0, 0.0)})

    def test_a_combined_array_is_its_own_figure_and_counts_once(self):
        cfg = _cfg([{"id": 1, "name": "Inverter", "parent_id": None}, {"id": 2, "name": "East", "parent_id": 1},
                    {"id": 3, "name": "West", "parent_id": 1}, {"id": 4, "name": "Garage", "parent_id": None}],
                   [{"array_id": 1, "entity_id": "inv"}, {"array_id": 2, "entity_id": "e"},
                    {"array_id": 3, "entity_id": "w"}, {"array_id": 4, "entity_id": "g"}])
        got = sy.resolve(cfg, [("inv", A, 1.0, False), ("e", A, 0.3, False), ("w", A, 0.4, False),
                               ("g", A, 0.2, True)])
        self.assertEqual(got["arrays"][1][A], (1.0, 0.0))            # its own, not 0.7
        self.assertEqual(got["site"][A], (1.2, 0.2))                 # 1.0 + 0.2; the arrays inside not again

    def test_a_combined_array_without_a_sensor_is_its_arrays_added_up(self):
        cfg = _cfg([{"id": 1, "name": "Inverter", "parent_id": None}, {"id": 2, "name": "East", "parent_id": 1},
                    {"id": 3, "name": "West", "parent_id": 1}],
                   [{"array_id": 2, "entity_id": "e"}, {"array_id": 3, "entity_id": "w"}])
        got = sy.resolve(cfg, [("e", A, 0.3, False), ("w", A, 0.4, True)])
        self.assertEqual(got["arrays"][1][A], (0.7, 0.4))
        self.assertEqual(got["site"][A], (0.7, 0.4))

    def test_settings_dates_name_where_a_newer_sensor_takes_over(self):
        cfg = _cfg([{"id": 1, "name": "Roof", "parent_id": None}],
                   [{"array_id": 1, "entity_id": "new"}, {"array_id": 1, "entity_id": "old", "role": "secondary"}])
        use = sy.sensor_use(cfg, [("old", A, 0.7, False), ("old", B, 0.8, False), ("new", B, 0.5, False)])
        self.assertEqual(use["old"], {"used": [A, A, 1], "over": {"by": "new", "from": B}})
        self.assertEqual(use["new"], {"used": [B, B, 1], "over": None})


class TheSave(unittest.TestCase):
    """POST /api/solar's check and the store's save."""

    @classmethod
    def setUpClass(cls):
        import test_server as TS
        cls.server = TS.server

    def check(self, body):
        return self.server._solar_check(body, "Europe/London")

    def test_a_sensor_on_two_arrays_is_refused(self):
        _a, _s, err = self.check({"arrays": [{"key": "a", "name": "A"}, {"key": "b", "name": "B"}],
                                  "sensors": [{"array": "a", "kind": "yield", "role": "primary", "entity_id": "sensor.x"},
                                              {"array": "b", "kind": "yield", "role": "secondary", "entity_id": "sensor.x"}]})
        self.assertIn("one array only", err)

    def test_one_level_of_combined_arrays(self):
        _a, _s, err = self.check({"arrays": [{"key": "a", "name": "A"}, {"key": "b", "name": "B", "parent": "a"},
                                             {"key": "c", "name": "C", "parent": "b"}], "sensors": []})
        self.assertIn("one level only", err)

    def test_a_use_until_day_is_inclusive_and_local(self):
        _a, s, err = self.check({"arrays": [{"key": "a", "name": "A"}],
                                 "sensors": [{"array": "a", "kind": "yield", "role": "secondary", "entity_id": "sensor.old",
                                              "use_until_date": "2026-06-30"}]})
        self.assertIsNone(err)
        self.assertEqual(s[0]["use_until"], "2026-06-30T23:00:00")    # 1 Jul 00:00 BST

    def test_an_array_keeps_its_id_across_a_save(self):
        # the page's rows name arrays by id: a save that renumbered them moved every cached row's keys
        st = BlockStore(":memory:")
        st.save_solar_config([{"key": "x", "name": "East", "parent": None}], [])
        aid = st.solar_config()["arrays"][0]["id"]
        _a, _s, err = self.check({"arrays": [{"key": "a%d" % aid, "name": "East"}, {"key": "n1", "name": "West"}],
                                  "sensors": []})
        st.save_solar_config(_a, _s)
        self.assertEqual({a["name"]: a["id"] for a in st.solar_config()["arrays"]}["East"], aid)

    def test_a_sensor_taken_off_takes_its_half_hours_and_no_other(self):
        st = BlockStore(":memory:")
        st.upsert_solar_yield({A: 0.3}, "5minute", "sensor.keep")
        st.upsert_solar_yield({A: 0.4}, "5minute", "sensor.gone")
        st.save_solar_config([{"key": "a", "name": "A", "parent": None}],
                             [{"array": "a", "kind": "yield", "role": "primary", "entity_id": "sensor.keep"}],
                             ["sensor.gone"])
        self.assertEqual([r[0] for r in st.solar_yield_rows("2026", "2027")], ["sensor.keep"])


class TheRowsAndTheDials(unittest.TestCase):

    def test_each_days_row_carries_each_arrays_yield(self):
        st = BlockStore(":memory:")
        st.insert_config_period(CONFIG)
        st.save_solar_config([{"key": "i", "name": "Inverter", "parent": None},
                              {"key": "e", "name": "East", "parent": "i"}],
                             [{"array": "i", "kind": "yield", "role": "primary", "entity_id": "sensor.inv"},
                              {"array": "e", "kind": "yield", "role": "primary", "entity_id": "sensor.east"}])
        cp = st.get_current_config_period_id()
        with st._conn:                         # a day of the meter's for the row to be on
            st._conn.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                             "imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) VALUES (?, ?, "
                             "'electricity_main', ?, 0.4, 0.25, 0.1, 0.2, 0.03, 0)", (A, B, cp))
        st.upsert_solar_yield({A: 1.0}, "5minute", "sensor.inv")
        st.upsert_solar_yield({A: 0.4}, "5minute", "sensor.east")
        ids = {a["name"]: a["id"] for a in st.solar_config()["arrays"]}
        day = usage_view.day_stats(st, CONFIG, "Europe/London", "2026-11-28T00:00:00", "2026-11-29T00:00:00")
        self.assertEqual(day["rows"][0]["solar_kwh"], 1.0)
        self.assertEqual(day["rows"][0]["solar"], {str(ids["Inverter"]): 1.0, str(ids["East"]): 0.4})
        self.assertEqual([(a["name"], a["combined"], a["measured"]) for a in day["solar_arrays"]],
                         [("Inverter", True, True), ("East", False, True)])

    def test_live_power_shows_the_ticked_arrays_else_the_combined(self):
        import test_server as TS
        st = BlockStore(":memory:")
        st.save_solar_config([{"key": "i", "name": "Inverter", "parent": None},
                              {"key": "e", "name": "East", "parent": "i", "show_power": True},
                              {"key": "w", "name": "West", "parent": "i", "show_power": False}],
                             [{"array": "i", "kind": "power", "role": "primary", "entity_id": "sensor.inv_w"},
                              {"array": "e", "kind": "power", "role": "primary", "entity_id": "sensor.east_w"},
                              {"array": "w", "kind": "power", "role": "primary", "entity_id": "sensor.west_w"}])
        self.assertEqual([(n, e) for _i, n, e in TS.server._solar_dials(st)], [("East", "sensor.east_w")])
        with st._conn:
            st._conn.execute("UPDATE solar_arrays SET show_power = 0 WHERE name = 'East'")
        self.assertEqual([(n, e) for _i, n, e in TS.server._solar_dials(st)], [("Inverter", "sensor.inv_w")])


if __name__ == "__main__":
    unittest.main()
