"""
An Ohme boost, as the charger reports it, is recorded; dan-r's integration is no longer read (29 Nov 2026).

The official Ohme integration's charge-mode select reads `max_charge` for a boost. EMT read it at each poll, but
only to leave the half-hour out of the off-peak capture: nothing kept it. Later, the 6-hour cap and settle had
only the dispatch lifecycle to go on, and a boost in a half-hour that had a plan (Octopus's superset for Ohme
has one nearly everywhere) reads planned + completed + not started — "ambiguous" to the reconcile, so the cap
counted it although it was priced peak. The user (29 Nov 2026): use the sensor, keep the lifecycle's guess as the
fallback, and drop dan-r's HomeAssistant-Ohme (archived March 2025).

Now `_capture_ohme_slots` writes a `boost` row (source `boost`) for the half-hour when the select reads Max charge
and the Status sensor, where there is one, reads charging. `_iog_slot_is_boost` reads it, so settle prices the EV
leg at peak and the cap leaves it out at once. Its own kind: no reader of planned / started / completed sees it.
dan-r's Charge Slot Active sensor is spotted, never read: the log and Settings say to install the official one.

The same day, the user asked for a check on the integration changing (as #286, where the select's state turned
out to be `smart_charge`, priced every charge at peak in silence): a mode or status value EMT does not know, Ohme
entities with no charge-mode select EMT recognises, and a charge plan it cannot read are each logged once. Flags
only — nothing EMT does changes.

Discriminating: every test fails on the parent tree but the two GUARDs, marked.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "web"))
import engine                                    # noqa: E402
from block_store import BlockStore               # noqa: E402
from kraken_api_client import detect_ohme_charge_mode   # noqa: E402

SELECT = "select.ohme_home_pro_charge_mode"
STATUS = "sensor.ohme_home_pro_status"
DANR = "binary_sensor.ohme_epod_charge_slot_active"


class _Sched:
    """The guaranteed window 23:30–05:30 local (22:30–04:30 UTC)."""
    def is_off_peak(self, ts):
        hm = ts[11:16]
        return hm >= "22:30" or hm < "04:30"


class _HA:
    def __init__(self, states):
        self.states = states

    def get_state(self, eid):
        return self.states.get(eid)


class TheBoostSlot(unittest.TestCase):
    """engine._ohme_boost_slot, pure."""
    NOW = datetime(2026, 9, 10, 12, 40)

    def test_max_charge_while_charging_is_recorded(self):
        self.assertEqual(engine._ohme_boost_slot(True, "boost", "charging", self.NOW), "2026-09-10T12:30:00")

    def test_max_charge_with_no_status_sensor_is_recorded(self):
        self.assertEqual(engine._ohme_boost_slot(True, "boost", None, self.NOW), "2026-09-10T12:30:00")

    def test_not_while_the_charger_is_not_charging(self):
        self.assertIsNone(engine._ohme_boost_slot(True, "boost", "plugged_in", self.NOW))

    def test_not_a_smart_charge_nor_without_the_select(self):
        self.assertIsNone(engine._ohme_boost_slot(True, "smart", "charging", self.NOW))
        self.assertIsNone(engine._ohme_boost_slot(False, None, None, self.NOW))


class TheCapture(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = BlockStore(self.tmp.name)
        self._saved = (engine._store, engine._engine_ha, engine._detected_integrations,
                       dict(engine._kraken_rate_schedules), engine._band_rates)
        engine._store = self.store
        engine._kraken_rate_schedules.clear()
        engine._kraken_rate_schedules["import"] = _Sched()
        engine._band_rates = lambda bs: (0.07, 0.30)
        engine._detected_integrations = {"ohme": {
            "found": True, "integration": "official", "charge_mode_entity": SELECT, "status_entity": STATUS}}
        self.slot = engine._ohme_slot_for_now(datetime.now(timezone.utc).replace(tzinfo=None))

    def tearDown(self):
        (engine._store, engine._engine_ha, engine._detected_integrations, sched,
         engine._band_rates) = self._saved
        engine._kraken_rate_schedules.clear()
        engine._kraken_rate_schedules.update(sched)
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def _poll(self, mode, status="charging"):
        engine._engine_ha = _HA({SELECT: mode, STATUS: status})
        engine._capture_ohme_slots("OHME", [])

    def _kinds(self):
        return {(r["kind"], r["source"]) for r in self.store.get_dispatch_history_for_slot(self.slot)}

    def test_a_boost_is_recorded(self):
        self._poll("max_charge")
        self.assertIn(("boost", "boost"), self._kinds())
        self.assertTrue(engine._iog_slot_is_boost(self.slot, self.store))      # settle's is_boost

    def test_a_boost_in_a_planned_half_hour_is_left_out_of_the_cap(self):
        # the gap: Octopus's plan for Ohme covers it, it completed, it never "started"
        self.store.record_dispatch_history(self.slot, "planned", provider="OHME", source="ohme", energy_kwh=-3.4)
        self._poll("max_charge")
        end = (datetime.fromisoformat(self.slot) + timedelta(minutes=30)).isoformat()
        self.store.record_dispatch_history(self.slot, "completed", provider="OHME", source="unknown",
                                           energy_kwh=-3.5, raw_start=self.slot, raw_end=end)
        self.assertTrue(engine.cap_excluded(self.slot, self.store))

    def test_a_smart_charge_records_no_boost(self):
        # GUARD: passes on the parent tree too — a smart tick records a start, never a boost
        self._poll("smart_charge")
        self.assertEqual(self._kinds(), {("started", "ohme")})

    def test_a_boost_while_not_charging_records_nothing(self):
        # GUARD: passes on the parent tree too
        self._poll("max_charge", status="plugged_in")
        self.assertEqual(self._kinds(), set())

    def test_the_card_shows_the_session_as_a_boost(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("server_ohme_boost", os.path.join(_ROOT, "web", "server.py"))
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)
        self.store.record_dispatch_history(self.slot, "planned", provider="OHME", source="ohme", energy_kwh=-3.4)
        self._poll("max_charge")
        end = (datetime.fromisoformat(self.slot) + timedelta(minutes=30)).isoformat()
        self.store.record_dispatch_history(self.slot, "completed", provider="OHME", source="unknown",
                                           energy_kwh=-3.5, raw_start=self.slot, raw_end=end)
        hist = self.store.get_dispatch_history_for_slot(self.slot)
        # the block's rate still reads off-peak (before settle reprices it): the boost wins the colour
        sessions = srv._build_charge_sessions(hist, {self.slot: 0.07}, {self.slot[:10]: 0.30})
        self.assertEqual([f["off_peak"] for f in sessions[0]["fill"]], [False])


class TheChangeCheck(unittest.TestCase):
    """A value or shape the official integration did not have on 29 Nov 2026 is logged once."""

    def setUp(self):
        engine._ohme_told.clear()
        self._saved = (engine._engine_ha, engine._detected_integrations, engine._store)
        self.store = BlockStore(":memory:")
        engine._store = self.store

    def tearDown(self):
        engine._engine_ha, engine._detected_integrations, engine._store = self._saved
        engine._ohme_told.clear()

    def test_known_and_empty_values_are_quiet(self):
        for v in ("smart_charge", "Max charge", "paused", "unavailable", "", None):
            self.assertFalse(engine._ohme_unexpected("mode", SELECT, v), v)
        for v in ("Charging", "plugged_in", "Finished charging", "unknown"):
            self.assertFalse(engine._ohme_unexpected("status", STATUS, v), v)

    def test_an_unknown_mode_is_logged_once(self):
        engine._detected_integrations = {"ohme": {
            "found": True, "integration": "official", "charge_mode_entity": SELECT, "status_entity": STATUS}}
        engine._engine_ha = _HA({SELECT: "eco_charge", STATUS: "charging"})
        with self.assertLogs("engine", level="WARNING") as cm:
            engine._capture_ohme_slots("OHME", [])
            engine._capture_ohme_slots("OHME", [])
        hits = [m for m in cm.output if "'eco_charge'" in m]
        self.assertEqual(len(hits), 1)

    def test_an_unknown_status_is_logged(self):
        engine._detected_integrations = {"ohme": {
            "found": True, "integration": "official", "charge_mode_entity": SELECT, "status_entity": STATUS}}
        engine._engine_ha = _HA({SELECT: "smart_charge", STATUS: "drawing"})
        with self.assertLogs("engine", level="WARNING") as cm:
            engine._capture_ohme_slots("OHME", [])
        self.assertTrue(any("'drawing'" in m for m in cm.output))

    def test_ohme_entities_without_a_select_are_logged(self):
        class _H:
            async def get_all_states(self):
                return [{"entity_id": "select.ohme_home_pro_mode_of_charging", "state": "fast"},
                        {"entity_id": "sensor.ohme_home_pro_power", "state": "7.0"}]
        import asyncio
        try:
            with self.assertLogs("engine", level="WARNING") as cm:
                asyncio.run(engine._detect_and_log_integrations(_H()))
        finally:
            engine._detected_integrations = self._saved[1]
        self.assertTrue(any("2 Ohme entities" in m for m in cm.output))

    def test_an_unreadable_plan_is_logged_once(self):
        ent = "sensor.ohme_home_pro_charge_slot_list"
        engine._detected_integrations = {"ohme": {"found": True, "integration": "official",
                                                  "charge_mode_entity": SELECT, "slot_list_entity": ent}}
        engine._engine_ha = _HA({ent: "01:00 to 02:30"})
        with self.assertLogs("engine", level="WARNING") as cm:
            engine._record_ohme_dispatch_history("OHME", [], [])
            engine._record_ohme_dispatch_history("OHME", [], [])
        self.assertEqual(len([m for m in cm.output if "'01:00 to 02:30'" in m]), 1)


class DanR(unittest.TestCase):

    def test_its_sensor_is_spotted_not_read(self):
        d = detect_ohme_charge_mode([{"entity_id": DANR, "state": "on"}])
        self.assertFalse(d["found"])
        self.assertIsNone(d["integration"])
        self.assertEqual(d["danr_entity"], DANR)

    def test_its_mode_is_idle(self):
        self.assertEqual(engine._ohme_interpret_mode("danr", "on"), "idle")

    def test_its_slot_list_shape_is_not_read(self):
        raw = [{"start": "2026-09-10T01:00:00+00:00", "end": "2026-09-10T02:00:00+00:00"}]
        self.assertEqual(engine._parse_ohme_slots(raw, datetime(2026, 9, 10, 0, 0), "UTC"), [])

    def test_the_log_says_to_switch(self):
        class _H:
            async def get_all_states(self):
                return [{"entity_id": DANR, "state": "on"}]
        import asyncio
        saved = engine._detected_integrations
        try:
            with self.assertLogs("engine", level="WARNING") as cm:
                asyncio.run(engine._detect_and_log_integrations(_H()))
        finally:
            engine._detected_integrations = saved
        self.assertTrue(any("official Ohme integration" in m for m in cm.output))

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_settings_says_to_switch(self):
        tmpl = os.path.join(_ROOT, "web", "templates", "meter_config.html")
        src = open(tmpl, encoding="utf-8").read()
        i = src.index("function ohmeEvNote()")
        j = src.index("\n}\n", i) + 3
        js = ("var DATA_SOURCE_MODE='api'; var OHME_DETECTION={found:false, danr_entity:%r};"
              "function esc(s){return String(s);}\n" % DANR) + src[i:j] + "\nconsole.log(ohmeEvNote());"
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        p = os.path.join(d, "h.js")
        with open(p, "w", encoding="utf-8") as f:
            f.write(js)
        out = subprocess.run(["node", p], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("no longer read", out.stdout)
        self.assertIn(DANR, out.stdout)


if __name__ == "__main__":
    unittest.main()
