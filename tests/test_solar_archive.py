"""Archiving an inverter (the solar arrays design §6, 3 Dec 2026, the user).

A replaced inverter, or the panels of a house moved from, keeps its history as its own named inverter: Archive
from a day (with an optional reason), ↩ Unretire, ✕ Remove — the devices' policy and words. From its archive day
an archived inverter and its strings are not synced, have no Live Power card or battery link, and are read only up
to that day. A replacement that reuses the old entity ids shares the sensor: one stream in `solar_yield`, split by
the archive date when read — the archived inverter before it, the live one from it — so nothing is counted twice
and nothing is copied. An entity is on one LIVE array only, and any number of archived ones; the old table's
UNIQUE (kind, entity_id) is rebuilt away. A House move home era newer than a live inverter offers its date, never
archives by itself. Usage Stats draws an archived inverter only in a period where it holds yield.

The routes answer a refusal in EMT's own words, never an exception's text (CodeQL's py/stack-trace-exposure on
#287): the store returns its refusal, and the route checks the date itself.

Discriminating: every test fails on the parent tree (no archived_at, no sensor_from, no solar_archive /
solar_unretire, no routes, UNIQUE (kind, entity_id), the archived inverter read after its date and drawn in every
period), except those marked GUARD.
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
import usage_view                             # noqa: E402
from block_store import BlockStore            # noqa: E402

CHARTS = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
SETTINGS = open(os.path.join(_ROOT, "web", "templates", "meter_config.html"), encoding="utf-8").read()

SWAP = "2026-06-01T00:00:00"                   # the archive day's start (naive UTC)
BEFORE, AFTER = "2026-05-20T12:00:00", "2026-06-10T12:00:00"


def _cfg(arrays, sensors):
    """arrays: (id, name, parent, archived_at); sensors: (array id, entity, role)."""
    return {"arrays": [{"id": i, "name": n, "parent_id": p, "archived_at": at} for i, n, p, at in arrays],
            "sensors": [{"array_id": a, "kind": "yield", "entity_id": e, "role": r, "use_until": None}
                        for a, e, r in sensors]}


class TheYieldIsSplitByTheArchiveDate(unittest.TestCase):

    def test_an_archived_inverter_is_read_only_up_to_its_day(self):
        cfg = _cfg([(1, "Old", None, SWAP)], [(1, "sensor.old", "primary")])
        res = sy.resolve(cfg, [("sensor.old", BEFORE, 1.0, False), ("sensor.old", AFTER, 2.0, False)])
        self.assertEqual(set(res["arrays"][1]), {BEFORE})
        self.assertEqual(res["site"], {BEFORE: (1.0, 0.0)})

    def test_a_reused_entity_goes_to_the_old_inverter_before_and_the_new_one_from(self):
        cfg = _cfg([(1, "Old", None, SWAP), (2, "New", None, None)],
                   [(1, "sensor.yield", "primary"), (2, "sensor.yield", "primary")])
        res = sy.resolve(cfg, [("sensor.yield", BEFORE, 1.0, False), ("sensor.yield", AFTER, 2.0, False)])
        self.assertEqual(res["arrays"][1], {BEFORE: (1.0, 0.0)})
        self.assertEqual(res["arrays"][2], {AFTER: (2.0, 0.0)})
        self.assertEqual(res["site"], {BEFORE: (1.0, 0.0), AFTER: (2.0, 0.0)})     # once each, never twice

    def test_two_archives_of_one_entity_each_take_their_stretch(self):
        later = "2026-09-01T00:00:00"
        cfg = _cfg([(1, "First", None, SWAP), (2, "Second", None, later), (3, "Third", None, None)],
                   [(1, "sensor.y", "primary"), (2, "sensor.y", "primary"), (3, "sensor.y", "primary")])
        self.assertEqual(sy.sensor_from(cfg), {(2, "sensor.y"): SWAP, (3, "sensor.y"): later})
        res = sy.resolve(cfg, [("sensor.y", BEFORE, 1.0, False), ("sensor.y", AFTER, 2.0, False),
                               ("sensor.y", "2026-10-01T12:00:00", 3.0, False)])
        self.assertEqual([sorted(res["arrays"][i]) for i in (1, 2, 3)],
                         [[BEFORE], [AFTER], ["2026-10-01T12:00:00"]])

    def test_a_string_of_an_archived_inverter_ends_with_it(self):
        cfg = _cfg([(1, "Old", None, SWAP), (2, "East", 1, SWAP)], [(2, "sensor.east", "primary")])
        res = sy.resolve(cfg, [("sensor.east", BEFORE, 1.0, False), ("sensor.east", AFTER, 2.0, False)])
        self.assertEqual(set(res["arrays"][1]), {BEFORE})

    def test_settings_dates_read_the_live_arrays_share(self):
        cfg = _cfg([(1, "Old", None, SWAP), (2, "New", None, None)],
                   [(1, "sensor.yield", "primary"), (2, "sensor.yield", "primary"), (2, "sensor.older", "secondary")])
        use = sy.sensor_use(cfg, [("sensor.yield", BEFORE, 1.0, False), ("sensor.yield", AFTER, 2.0, False),
                                  ("sensor.older", BEFORE, 0.5, False)])
        self.assertEqual(use["sensor.yield"]["used"], [AFTER, AFTER, 1])

    def test_a_lone_shared_sensor_has_each_arrays_own_dates(self):
        """Seen on the preview: the new inverter's only sensor showed the archived one's days."""
        cfg = _cfg([(1, "Old", None, SWAP), (2, "New", None, None)],
                   [(1, "sensor.yield", "primary"), (2, "sensor.yield", "primary")])
        use = sy.sensor_use(cfg, [("sensor.yield", BEFORE, 1.0, False), ("sensor.yield", AFTER, 2.0, False)])
        self.assertEqual(use[(1, "sensor.yield")]["used"], [BEFORE, BEFORE, 1])
        self.assertEqual(use[(2, "sensor.yield")]["used"], [AFTER, AFTER, 1])
        self.assertEqual(use["sensor.yield"]["used"], [AFTER, AFTER, 1])          # the live one's, by entity

    def test_an_unshared_live_sensor_is_read_whole(self):
        """GUARD: no archive, no bound — §5.3's resolve as it was."""
        cfg = _cfg([(1, "Inverter", None, None)], [(1, "sensor.y", "primary")])
        self.assertEqual(set(sy.resolve(cfg, [("sensor.y", BEFORE, 1.0, False),
                                              ("sensor.y", AFTER, 1.0, False)])["arrays"][1]), {BEFORE, AFTER})


class NothingLiveForAnArchivedInverter(unittest.TestCase):

    def _cfg(self):
        return {"arrays": [{"id": 1, "name": "Old", "parent_id": None, "archived_at": SWAP, "battery_meter": None},
                           {"id": 2, "name": "New", "parent_id": None, "archived_at": None, "battery_meter": None}],
                "sensors": [{"array_id": 1, "kind": "power", "entity_id": "sensor.old_w", "role": "primary"},
                            {"array_id": 2, "kind": "power", "entity_id": "sensor.new_w", "role": "primary"}]}

    def test_the_one_live_inverter_and_one_battery_link_by_themselves(self):
        self.assertEqual(sy.battery_links(self._cfg(), ["house_battery"]), {2: "house_battery"})

    def test_no_live_power_card_or_dial(self):
        plan = sy.live_power_plan(self._cfg(), ["house_battery"])
        self.assertEqual(plan, {"battery": {"house_battery": ["sensor.new_w"]}, "cards": []})


def _store_with(old_archived=True):
    st = BlockStore(":memory:")
    st.save_solar_config([{"key": "o", "name": "Old", "parent": None}, {"key": "e", "name": "East", "parent": "o"}],
                         [{"array": "o", "kind": "yield", "role": "primary", "entity_id": "sensor.yield"},
                          {"array": "e", "kind": "yield", "role": "primary", "entity_id": "sensor.east"},
                          {"array": "o", "kind": "power", "role": "primary", "entity_id": "sensor.pv_w"}])
    if old_archived:
        st.solar_archive(st.solar_config()["arrays"][0]["id"], SWAP, "Inverter replaced")
    return st


class TheStore(unittest.TestCase):

    def test_an_archived_inverter_and_its_strings_read_the_date(self):
        cfg = _store_with().solar_config()
        self.assertEqual([(a["name"], a["archived_at"], a["archived_reason"]) for a in cfg["arrays"]],
                         [("Old", SWAP, "Inverter replaced"), ("East", SWAP, "Inverter replaced")])

    def test_a_replacement_may_reuse_the_entity_and_only_the_live_one_is_synced(self):
        st = _store_with()
        old = st.solar_config()["arrays"]
        st.save_solar_config(
            [{"key": "a%d" % old[0]["id"], "id": old[0]["id"], "name": "Old", "parent": None},
             {"key": "a%d" % old[1]["id"], "id": old[1]["id"], "name": "East", "parent": "a%d" % old[0]["id"]},
             {"key": "n", "name": "New", "parent": None}],
            [{"array": "a%d" % old[0]["id"], "kind": "yield", "role": "primary", "entity_id": "sensor.yield"},
             {"array": "a%d" % old[1]["id"], "kind": "yield", "role": "primary", "entity_id": "sensor.east"},
             {"array": "n", "kind": "yield", "role": "primary", "entity_id": "sensor.yield"}])
        cfg = st.solar_config()
        self.assertEqual([a["archived_at"] for a in cfg["arrays"] if a["parent_id"] is None], [SWAP, None])
        self.assertEqual(st.solar_yield_sensors(), [("sensor.yield", "primary")])   # once; sensor.east not synced

    def test_unretire_is_refused_while_a_live_inverter_holds_its_sensor(self):
        st = _store_with()
        oid = st.solar_config()["arrays"][0]["id"]
        st.save_solar_config(
            [{"key": "a%d" % oid, "id": oid, "name": "Old", "parent": None}, {"key": "n", "name": "New", "parent": None}],
            [{"array": "a%d" % oid, "kind": "yield", "role": "primary", "entity_id": "sensor.yield"},
             {"array": "n", "kind": "yield", "role": "primary", "entity_id": "sensor.yield"}])
        self.assertIn("sensor.yield", st.solar_unretire(oid))             # said, not raised (CodeQL, #287)
        self.assertIsNotNone(st.solar_config()["arrays"][0]["archived_at"])

    def test_unretire_brings_it_back_as_it_was(self):
        st = _store_with()
        oid = st.solar_config()["arrays"][0]["id"]
        st.solar_unretire(oid)
        self.assertEqual([a["archived_at"] for a in st.solar_config()["arrays"]], [None, None])
        self.assertEqual(sorted(st.solar_yield_sensors()), [("sensor.east", "primary"), ("sensor.yield", "primary")])

    def test_a_string_is_never_archived_alone(self):
        st = _store_with(old_archived=False)
        self.assertEqual(st.solar_archive(st.solar_config()["arrays"][1]["id"], SWAP),
                         "a string is archived with its inverter")

    def test_a_table_from_before_loses_one_array_per_entity_and_keeps_its_rows(self):
        fd, p = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            BlockStore(p).close()
            c = sqlite3.connect(p)
            c.executescript(
                "DROP TABLE solar_sensors;"
                "CREATE TABLE solar_sensors (id INTEGER PRIMARY KEY AUTOINCREMENT, array_id INTEGER NOT NULL, "
                "kind TEXT NOT NULL CHECK (kind IN ('yield', 'power')), entity_id TEXT NOT NULL, "
                "role TEXT NOT NULL CHECK (role IN ('primary', 'secondary')), position INTEGER, use_until TEXT, "
                "origin TEXT NOT NULL DEFAULT 'configured', added_at TEXT NOT NULL, UNIQUE (kind, entity_id));"
                "CREATE UNIQUE INDEX idx_solar_sensors_primary ON solar_sensors (array_id, kind) WHERE role = 'primary';"
                "INSERT INTO solar_arrays (id, name, parent_id, position, show_power, added_at) "
                "VALUES (7, 'Inverter', NULL, 0, 1, '2026-11-01T00:00:00');"
                "INSERT INTO solar_sensors (id, array_id, kind, entity_id, role, added_at) "
                "VALUES (40, 7, 'yield', 'sensor.yield', 'primary', '2026-11-01T00:00:00');")
            c.commit()
            c.close()
            st = BlockStore(p)
            self.assertEqual([(x["id"], x["entity_id"]) for x in st.solar_config()["sensors"]], [(40, "sensor.yield")])
            st._conn.execute("INSERT INTO solar_sensors (array_id, kind, entity_id, role, added_at) "
                             "VALUES (8, 'yield', 'sensor.yield', 'primary', 'x')")      # a second holder: allowed
            with self.assertRaises(sqlite3.IntegrityError):                              # one live yield per array, still
                st._conn.execute("INSERT INTO solar_sensors (array_id, kind, entity_id, role, added_at) "
                                 "VALUES (7, 'yield', 'sensor.other', 'primary', 'x')")
            st.close()
        finally:
            os.unlink(p)


class TheServer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import test_server as TS
        cls.server = TS.server

    def setUp(self):
        self.st = _store_with(old_archived=False)
        self.p = [mock.patch.object(self.server.store_access, "store", lambda: self.st),
                  mock.patch.object(self.server, "_engine_write", lambda op: op(self.st)),
                  mock.patch.object(self.server, "_config_timezone", return_value="Europe/London"),
                  mock.patch.object(self.server, "load_config", return_value={"meters": {}})]
        for x in self.p:
            x.start()
        self.c = self.server.app.test_client()
        self.oid = self.st.solar_config()["arrays"][0]["id"]

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_archive_takes_the_local_days_start(self):
        d = self.c.post("/api/solar/archive", json={"id": self.oid, "date": "2026-07-01", "reason": " new  unit "}).get_json()
        self.assertTrue(d["ok"])
        old = d["arrays"][0]
        self.assertEqual((old["archived_at"], old["archived_date"], old["archived_reason"]),
                         ("2026-06-30T23:00:00", "2026-07-01", "new unit"))          # BST: local midnight

    def test_an_impossible_date_is_refused_in_emts_words(self):
        """CodeQL on #287: the route answered a ValueError with its own text. 2026-02-31 passed the pattern."""
        r = self.c.post("/api/solar/archive", json={"id": self.oid, "date": "2026-02-31"})
        self.assertEqual((r.status_code, r.get_json()), (400, {"error": "that isn't a date"}))

    def test_unretire_refused_says_why_in_emts_words(self):
        """GUARD: the parent's str(e) gave the same words; the refusal is now returned, not raised."""
        r = self.c.post("/api/solar/unretire", json={"id": self.oid})          # not archived
        self.assertEqual((r.status_code, r.get_json()), (400, {"error": "that inverter isn't archived"}))

    def test_no_solar_route_answers_with_an_exceptions_text(self):
        import inspect
        for fn in (self.server.api_solar_archive, self.server.api_solar_unretire, self.server.api_solar_move_seen,
                   self.server.api_solar_save, self.server.api_solar):
            self.assertEqual(inspect.getsource(fn).count("str(e)"), 0, fn.__name__)

    def test_a_day_after_today_is_refused(self):
        r = self.c.post("/api/solar/archive", json={"id": self.oid, "date": "2999-01-01"})
        self.assertEqual(r.status_code, 400)
        self.assertIsNone(self.st.solar_config()["arrays"][0]["archived_at"])

    def test_a_save_lets_the_new_inverter_take_the_archived_ones_entity_but_not_two_live_ones(self):
        self.c.post("/api/solar/archive", json={"id": self.oid, "date": "2026-06-01"})
        k = "a%d" % self.oid
        kids = [a for a in self.st.solar_config()["arrays"] if a["parent_id"] == self.oid]
        body = {"arrays": [{"key": k, "name": "Old"}, {"key": "a%d" % kids[0]["id"], "name": "East", "parent": k},
                           {"key": "n", "name": "Old"}],                         # a name an archived one has: allowed
                "sensors": [{"array": k, "kind": "yield", "role": "primary", "entity_id": "sensor.yield"},
                            {"array": "n", "kind": "yield", "role": "primary", "entity_id": "sensor.yield"}]}
        d = self.c.post("/api/solar", json=body).get_json()
        self.assertTrue(d.get("ok"), d)
        body["arrays"].append({"key": "m", "name": "Third"})
        body["sensors"].append({"array": "m", "kind": "yield", "role": "primary", "entity_id": "sensor.yield"})
        r = self.c.post("/api/solar", json=body)
        self.assertEqual(r.status_code, 400)
        self.assertIn("one inverter or string only", r.get_json()["error"])

    def test_unretire_by_the_route(self):
        self.c.post("/api/solar/archive", json={"id": self.oid, "date": "2026-06-01"})
        self.assertTrue(self.c.post("/api/solar/unretire", json={"id": self.oid}).get_json()["ok"])

    def test_a_house_move_offers_its_date_until_not_now(self):
        self.st.set_meta("home_eras", [{"kind": "house_move", "start": "2999-01-01", "label": "Moved house"}])
        v = self.c.get("/api/solar").get_json()
        self.assertEqual(v["move"], {"date": "2999-01-01", "inverters": [self.oid]})
        self.assertEqual([a["archived_at"] for a in self.st.solar_config()["arrays"]], [None, None])   # said only
        self.assertIsNone(self.c.post("/api/solar/move-seen", json={"date": "2999-01-01"}).get_json()["move"])

    def test_a_move_before_the_inverter_was_added_says_nothing(self):
        """An inverter set up at the new house is not offered for archiving."""
        self.st.set_meta("home_eras", [{"kind": "house_move", "start": "2000-01-01", "label": "Moved house"}])
        self.assertIsNone(self.c.get("/api/solar").get_json()["move"])


class UsageStats(unittest.TestCase):

    def test_an_archived_inverter_comes_last_named_with_its_date(self):
        st = _store_with()
        st.save_solar_config(
            [{"key": "a%d" % a["id"], "id": a["id"], "name": a["name"],
              "parent": "a%d" % a["parent_id"] if a["parent_id"] else None} for a in st.solar_config()["arrays"]]
            + [{"key": "n", "name": "New", "parent": None}],
            [{"array": "a%d" % st.solar_config()["arrays"][0]["id"], "kind": "yield", "role": "primary",
              "entity_id": "sensor.yield"},
             {"array": "n", "kind": "yield", "role": "primary", "entity_id": "sensor.yield"}])
        st.site_timezone = lambda: "Europe/London"
        m = usage_view._solar_meta(st)
        self.assertEqual([(a["name"], a["archived"]) for a in m["solar_arrays"]],
                         [("New", False), ("Old (archived 1 Jun 2026)", True)])


def _js_fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and depth == 0:
            return src[i:j + 1]
        j += 1


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheChart(unittest.TestCase):
    """charts.html, run under node: an archived inverter only in the periods it holds yield."""

    ARR = [{"id": 2, "name": "New", "parent": None, "combined": False, "measured": True},
           {"id": 1, "name": "Old (archived 1 Jun 2026)", "parent": None, "combined": False, "measured": True,
            "archived": True}]

    def _segs(self, bars):
        src = "\n".join(["var BAR_SOLAR_SHADES = ['a','b','c','d']; var barSolarShown = %s;" % json.dumps(bars),
                         "var barSolarArrays = %s;" % json.dumps(self.ARR),
                         "var document = {getElementById: function () { return null; }};"] +
                        [_js_fn(CHARTS, n) for n in ("barSolarBy", "barSolarDetail", "barSolarRestShown",
                                                     "barSolarInverters", "barSolarSegments")])
        src += "\nconsole.log(JSON.stringify(barSolarSegments().map(function(s) { return s.label; })));"
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    def test_the_lifetime_view_has_both(self):
        """GUARD: where both hold yield, both are drawn — the lifetime stats the user wants kept."""
        self.assertEqual(self._segs([{"solar_by": {"1": 400.0}}, {"solar_by": {"2": 300.0}}]),
                         ["New", "Old (archived 1 Jun 2026)"])

    def test_a_later_year_has_the_new_one_alone(self):
        self.assertEqual(self._segs([{"solar_kwh": 300.0, "solar_by": {"2": 300.0}}]), ["Solar yield"])


class TheSettingsCard(unittest.TestCase):

    BLOCK = SETTINGS[SETTINGS.index("// ── Solar: inverters and their strings"):SETTINGS.index("// ── Entity dropdown")]

    def test_the_devices_words(self):
        self.assertIn('data-act="archive"', self.BLOCK)
        self.assertIn('>↩ Unretire</button>', self.BLOCK)
        self.assertIn('data-act="remove-archived"', self.BLOCK)
        self.assertNotIn(">Delete</button>", self.BLOCK)
        self.assertIn("Archived inverters (", _js_fn(SETTINGS, "solarArchivedHtml"))

    def test_a_reorder_keeps_the_archived_inverters(self):
        self.assertIn("tops.concat(solarArchivedTops())", _js_fn(SETTINGS, "solarClick"))


if __name__ == "__main__":
    unittest.main()
