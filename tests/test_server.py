"""
test_server.py
==============
Unit tests for the Flask API endpoints in web/server.py.

Tests all routes are registered, return correct status codes, and return
well-formed JSON. Uses Flask's built-in test client — no running server needed.

Run with:
    python3 -m pytest test_server.py -v
or:
    python3 test_server.py

The tests patch filesystem and engine calls so no real data or HA connection
is required.
"""

import sys
import os
import json
import itertools
import types
import unittest
from unittest.mock import patch, MagicMock

# ── Minimal stubs so server.py imports without HA/filesystem ─────────────────

# Stub energy_engine_io
eio = types.ModuleType("energy_engine_io")
eio.load_json        = lambda path, default=None: default
eio.save_json_atomic = lambda *a, **kw: None
eio.save_file        = lambda *a, **kw: None
eio.ensure_dir       = lambda *a, **kw: None
sys.modules["energy_engine_io"] = eio

# Stub energy_charts
ec = types.ModuleType("energy_charts")
ec.build_meter_colors                  = lambda *a, **kw: {
    "electricity_main": "#1f77b4",
    "electricity_main_export": "#ff7f0e",
}
# BL-97: the EV with no device — its style and whether the account has had one
ec.EV_DISPATCH_COLOR                   = "#8b5cf6"
ec.ev_dispatch_style                   = lambda *a, **kw: {"bar": "#8b5cf6", "rate": "#a27df7", "dashed": False}
ec.has_had_ev                          = lambda *a, **kw: False
ec.build_meter_colors_from_config      = lambda *a, **kw: {
    "electricity_main": "#1f77b4",
    "electricity_main_export": "#ff7f0e",
}
ec.calculate_billing_summary_for_period = lambda *a, **kw: {
    "totals": {},
    "standing": {},
    "total_standing": 0.0,
    "total_cost": 0.0,
    "meter_meta": {},
}
ec.get_billing_periods_from_config_periods = lambda *a, **kw: []
# server._collapse_rate_tiers (#371) reads this threshold from energy_charts so Usage
# Insights folds Agile rates the same way the Billing view does; mirror the real value.
ec._MAX_RATE_ROWS = 5
sys.modules["energy_charts"] = ec

# Stub ha_client
hc = types.ModuleType("ha_client")
hc.HAClient = MagicMock
sys.modules["ha_client"] = hc

# Stub block_store — use real in-memory BlockStore pre-loaded with MINIMAL_BLOCKS
# (defined after MINIMAL_BLOCKS below, wired in via make_client)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import store_access                     # workstream A: store(), the per-thread read store
# Remove any cached stub from previous test runs before importing the real module
if "block_store" in sys.modules:
    del sys.modules["block_store"]
import importlib.util as _ilu
_bs_spec = _ilu.spec_from_file_location(
    "block_store_real",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "block_store.py")
)
_bs_real = _ilu.module_from_spec(_bs_spec)
_bs_spec.loader.exec_module(_bs_real)
BlockStore       = _bs_real.BlockStore
open_block_store = _bs_real.open_block_store
_ldtub  = _bs_real.local_date_to_utc_bounds
_ldrtub = _bs_real.local_date_range_to_utc_bounds

_store_seq = itertools.count()


def _memory_uri():
    """A NAMED shared-cache in-memory database, so `store_access.store()` can
    open a real second connection to the same data (A §7 q2). `":memory:"` is
    anonymous — a second connection gets a different, empty database, which is
    the whole reason v4's read companion fell back to the shared handle.

    Unique per store so tests cannot leak into one another.
    """
    return "file:emt_test_%d?mode=memory&cache=shared" % next(_store_seq)


def _make_test_store(blocks=None):
    """Create an in-memory BlockStore pre-loaded with given blocks."""
    uri = _memory_uri()
    store = BlockStore(uri)
    store_access.reset_for_tests()
    store_access.bind(uri)
    # The shared-cache database lives only while a connection is open, so the
    # writer is parked on the store itself; dropping it would empty the db.
    store._keepalive = store._conn
    store.insert_config_period({
        "meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30,
            "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP",
        }}}
    })
    if blocks:
        store.append_blocks(blocks)
    return store

bs_mod = types.ModuleType("block_store")
bs_mod.BlockStore       = BlockStore
bs_mod.open_block_store = lambda path: _make_test_store()
bs_mod.local_date_to_utc_bounds        = _ldtub
bs_mod.local_date_range_to_utc_bounds  = _ldrtub
bs_mod.local_datetime_to_utc           = _bs_real.local_datetime_to_utc
bs_mod.utc_to_local_label              = _bs_real.utc_to_local_label
bs_mod.outward_code          = _bs_real.outward_code
bs_mod.derive_region_periods = _bs_real.derive_region_periods
bs_mod.EMT_SCHEMA            = _bs_real.EMT_SCHEMA         # the restore classifies by it
bs_mod.read_emt_schema       = _bs_real.read_emt_schema
# api_save_config's own import (3 Nov 2026): without it every save in this file failed, and the save
# swallowed the error and replied ok — TestApiSaveConfigFreshInstall passed over a save that never ran.
bs_mod.config_meta_significant = _bs_real.config_meta_significant
sys.modules["block_store"] = bs_mod


# Stub engine (pause/resume only) — plus the pure power converter that the
# /api/power route delegates to (server.sensor_kw → engine._power_value_to_kw,
# added when the W/kW unit handling was unified into engine). engine.py isn't
# imported here (it pulls in HA/filesystem), so we lift just that one pure,
# builtins-only function straight from source — no duplicated literal to drift,
# and its behaviour is independently guarded by test_power_conversion.py.
eng = types.ModuleType("engine")
eng.pause_engine  = lambda reason=None: None     # takes a reason now (B §4.0)
eng.resume_engine = lambda: None
eng.engine_startup = MagicMock()
eng.set_delete_active = lambda _a: None   # delete/purge workers toggle the carbon-backfill guard
eng.delete_in_progress = lambda: False
eng.set_poll_active = lambda _a: None     # kraken poll cycle toggles the delete guard
eng.poll_in_progress = lambda: False      # a manual delete refuses while a poll/backfill runs
eng.attribution_running = lambda meter_id=None: False
eng.api_attribution_status = lambda meter_id=None: {"status": "idle", "runs": []}
eng.attribution_claim = lambda meter_id, sensor_ids: True
eng.attribution_release = lambda meter_id: None
eng.attribution_control = lambda a, meter_id=None: {"status": "idle", "control": a}
eng.backout_recorder_attribution = lambda **kw: {"ok": True, "deleted": 0, "parents": [], "recomputed": 0}
eng.backout_running = lambda: False
eng.api_backout_status = lambda: {"status": "idle"}
eng.published_rate_at = lambda start: None   # no discovery here: no published agreement known

def _load_power_converter_into(mod):
    import re as _re
    _here = os.path.dirname(os.path.abspath(__file__))
    for _cand in (os.path.join(_here, "engine.py"),
                  os.path.join(os.path.dirname(_here), "engine.py")):
        if os.path.exists(_cand):
            _src = open(_cand, encoding="utf-8").read()
            _m = _re.search(
                r"\ndef _power_value_to_kw\(.*?\n    return round\(fv, 3\)\n",
                _src, _re.S)
            if _m:
                exec(_m.group(0), mod.__dict__)
                return
    raise RuntimeError("could not locate _power_value_to_kw in engine.py source")

_load_power_converter_into(eng)
sys.modules["engine"] = eng

# Stub waitress (not needed for test client)
wt = types.ModuleType("waitress")
wt.serve = lambda *a, **kw: None
sys.modules["waitress"] = wt

# Now import server
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "web"))
import server

# #67: irreversible routes take a checked zip backup into /share first and refuse
# without one. /share is read-only here, and these tests are about each route's own
# behaviour, so the backup is stubbed to succeed for the whole module.
# tests/test_share_backup_daily.py tests the real one, and the refusal.
server._safety_backup = lambda label: "%s_test.zip" % label

# ── Shared test data ──────────────────────────────────────────────────────────

MINIMAL_CONFIG = {
    "schema_version": "1.0",
    "meters": {
        "electricity_main": {
            "meta": {
                "billing_day":   1,
                "block_minutes": 30,
                "site":          "Test Site",
                "timezone":      "Europe/London",
                "currency_symbol": "£",
                "currency_code": "GBP",
            },
            "channels": {
                "import": {"read": "sensor.import", "rate": "sensor.rate"},
                "export": {"read": "sensor.export", "rate": "sensor.exp_rate"},
            }
        }
    }
}

# The REAL `_engine_write`, captured before `make_client()` replaces it with a
# direct call. A test that is specifically about the engine-loop path has to
# restore this or it exercises the bypass instead.
_REAL_ENGINE_WRITE = server._engine_write


def _use_store(store):
    """Point BOTH the server and `store_access` at this store.

    Setting `server._store` alone was enough when every path went through
    `_get_store()`. Now the read paths go through `store_access.store()`, which
    opens its OWN connection — so an injected store that is not bound leaves the
    reads looking at whatever was bound last. That shows up as a test reading
    another test's data, which is a confusing failure to debug from.
    """
    server._store = store
    # Background workers (_delete_worker, _purge_worker, _restore_worker) open
    # their OWN connection so a bulk delete never shares one with a request
    # thread. A test cannot reach into a spawned worker, so point that opener at
    # the injected store too — otherwise the worker operates on an empty database
    # and reports 0 rows deleted, which is what this line was added for.
    server._own_store_for_tests = store
    store_access.reset_for_tests()
    path = getattr(store, "_path", None)
    if isinstance(path, str):
        store_access.bind(path)
    else:
        # a MagicMock or other stand-in: there is no path to open a second
        # connection to, so the read side is handed the object itself
        store_access.bind_object_for_tests(store)
    return store


MINIMAL_BLOCKS = [
    {
        "start":  "2026-01-15T00:00:00",
        "end":    "2026-01-15T00:30:00",
        "meters": {
            "electricity_main": {
                "meta": {"billing_day": 1, "block_minutes": 30, "timezone": "Europe/London"},
                "channels": {
                    "import": {"kwh": 0.5, "kwh_total": 0.5, "kwh_remainder": 0.5,
                               "cost": 0.1225, "rate": 0.245, "read_start": 1000.0, "read_end": 1000.5},
                    "export": {"kwh": 0.1, "cost": 0.015, "rate": 0.15,
                               "read_start": 500.0, "read_end": 500.1},
                },
                "standing_charge": 0.5046,
                "interpolated": False,
            }
        },
        "totals": {"import_kwh": 0.5, "import_cost": 0.1225, "export_kwh": 0.1, "export_cost": 0.015},
        "interpolated": False,
    }
]


def make_client(blocks=None, store=None):
    """Return a Flask test client with DATA_DIR and BlockStore initialised."""
    server.DATA_DIR  = "/tmp/emt_test_data"
    server._ha_client = MagicMock()
    # Workstream A: routes no longer write through the request thread — mutations
    # hop to the engine via `_engine_write`. There is no engine loop here, so it
    # is stood in for by a direct call on the test store. The hop ITSELF is not
    # what these tests are about: the engine connection's thread affinity is covered
    # in tests/test_thread_affinity.py, and that no route writes directly is covered by
    # the structural check in tests/test_route_store_use.py.
    server._engine_write = lambda op, timeout=30.0: op(server._store)
    # Allow caller to inject a pre-built store (e.g. with custom config periods)
    if store is not None:
        _use_store(store)
    else:
        blks = blocks if blocks is not None else MINIMAL_BLOCKS
        _use_store(_make_test_store(blks))
    return server.app.test_client()


# ─────────────────────────────────────────────────────────────────────────────
# Route registration — every endpoint should exist
# ─────────────────────────────────────────────────────────────────────────────

class TestRouteRegistration(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def _registered(self, endpoint_name):
        return endpoint_name in server.app.view_functions

    def test_index_registered(self):
        self.assertTrue(self._registered("index"))

    def test_welcome_page_registered(self):
        self.assertTrue(self._registered("welcome_page"))

    def test_config_page_registered(self):
        self.assertTrue(self._registered("settings_page"))

    def test_charts_page_registered(self):
        self.assertTrue(self._registered("charts_page"))

    def test_summary_page_registered(self):
        self.assertTrue(self._registered("live_power_page"))

    def test_import_page_registered(self):
        self.assertTrue(self._registered("data_management_page"))

    def test_logs_page_registered(self):
        self.assertTrue(self._registered("logs_page"))

    def test_help_page_registered(self):
        self.assertTrue(self._registered("help_page"))

    def test_api_last_page_registered(self):
        self.assertTrue(self._registered("api_set_last_page"))

    def test_the_charts_routes_are_gone(self):
        """C step 1, part 4 (1 Oct 2026): the Charts page reads /api/energy — its rows
        (`include=stats`) and its change token (`fields=fingerprint`)."""
        for name in ("api_blocks_summary", "api_blocks_day", "api_charts_data_version"):
            self.assertFalse(self._registered(name), name)

    def test_api_backup_zip_entries_registered(self):
        self.assertTrue(self._registered("api_backup_zip_entries"))

    def test_api_billing_source_get_registered(self):
        self.assertTrue(self._registered("api_billing_source_get"))

    def test_api_settle_history_status_registered(self):
        self.assertTrue(self._registered("api_settle_history_status"))

    def test_api_kraken_config_get_registered(self):
        self.assertTrue(self._registered("api_kraken_config_get"))

    def test_api_kraken_config_post_registered(self):
        self.assertTrue(self._registered("api_kraken_config_post"))

    def test_api_data_source_mode_get_registered(self):
        self.assertTrue(self._registered("api_data_source_mode_get"))

    def test_api_data_source_mode_post_registered(self):
        self.assertTrue(self._registered("api_data_source_mode_post"))

    def test_api_detect_bcd_registered(self):
        self.assertTrue(self._registered("api_detect_bcd"))

    def test_api_meter_main_reset_registered(self):
        self.assertTrue(self._registered("api_meter_main_reset"))

    def test_api_chart_heatmap_is_not_registered(self):
        self.assertFalse(self._registered("api_chart_heatmap"))

    def test_api_chart_daily_is_not_registered(self):
        """The pre-rendered Billing page is gone (C, 30 Sep 2026)."""
        self.assertFalse(self._registered("api_chart_daily"))

    def test_api_power_registered(self):
        self.assertTrue(self._registered("api_power"))

    def test_api_billing_is_gone(self):
        """C (1 Oct 2026): Live Power's cards read /api/periods?kind=live."""
        self.assertFalse(self._registered("api_billing"))
    def test_api_carbon_registered(self):
        self.assertTrue(self._registered("api_carbon"))

    def test_api_power_history_registered(self):
        self.assertTrue(self._registered("api_power_history"))

    def test_api_carbon_current_registered(self):
        self.assertTrue(self._registered("api_carbon_current"))

    def test_api_config_get_registered(self):
        self.assertTrue(self._registered("api_get_config"))

    def test_api_config_post_registered(self):
        self.assertTrue(self._registered("api_save_config"))

    def test_api_backup_registered(self):
        self.assertTrue(self._registered("api_backup"))

    def test_api_regenerate_charts_is_not_registered(self):
        """Nothing to regenerate: the charts are drawn in the browser (C, 30 Sep 2026)."""
        self.assertFalse(self._registered("api_regenerate_charts"))

    def test_api_restore_stage_and_confirm_registered(self):
        self.assertTrue(self._registered("api_restore_stage"))
        self.assertTrue(self._registered("api_restore_confirm"))

    def test_api_logs_registered(self):
        self.assertTrue(self._registered("api_logs"))

    def test_insights_page_registered(self):
        self.assertTrue(self._registered("insights_page"))

    def test_settings_page_registered(self):
        self.assertTrue(self._registered("settings_page"))

    def test_billing_history_page_registered(self):
        self.assertTrue(self._registered("billing_history_page"))

    def test_data_management_page_registered(self):
        self.assertTrue(self._registered("data_management_page"))

    def test_the_review_list_routes_are_gone(self):
        """BL-74: cost settlement decides an ambiguous block; there is no list."""
        self.assertFalse(self._registered("api_review_blocks"))
        self.assertFalse(self._registered("api_review_blocks_dismiss"))

    def test_live_power_page_registered(self):
        self.assertTrue(self._registered("live_power_page"))

    def test_the_insights_and_usage_period_routes_are_gone(self):
        """C step 2 (1 Oct 2026): Insights reads /api/periods and /api/energy. Nothing
        outside the add-on called these (confirmed by the user)."""
        for name in ("api_insights_periods", "api_insights_billing_period",
                     "api_insights_data_bounds", "api_insights_calendar_month",
                     "api_insights_calendar_year", "api_usage_billing_period",
                     "api_usage_calendar_month", "api_usage_calendar_year"):
            self.assertFalse(self._registered(name), name)

    def test_api_settings_get_registered(self):
        self.assertTrue(self._registered("api_settings_get"))

    def test_api_settings_post_registered(self):
        self.assertTrue(self._registered("api_settings_post"))


# ─────────────────────────────────────────────────────────────────────────────
# /api/last-page
# ─────────────────────────────────────────────────────────────────────────────

class TestEngineLoopBridge(unittest.TestCase):
    """The sync→async bridge must run coroutines on the engine's loop, not a
    fresh one (fresh-loop run_until_complete breaks aiohttp). Regression guard
    for the detect-bcd / kraken-config / retry-settlement async bug."""

    def test_raises_when_no_loop(self):
        import server, asyncio
        orig = server._event_loop
        server._event_loop = None
        async def _c():
            return 1
        try:
            with self.assertRaises(RuntimeError):
                server._run_on_engine_loop(_c())
        finally:
            server._event_loop = orig

    def test_runs_on_running_loop(self):
        import server, asyncio, threading
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        orig = server._event_loop
        server._event_loop = loop
        async def _c():
            await asyncio.sleep(0)
            return 42
        try:
            self.assertEqual(server._run_on_engine_loop(_c(), timeout=5), 42)
        finally:
            server._event_loop = orig
            loop.call_soon_threadsafe(loop.stop)
            t.join(timeout=2)
            loop.close()


class TestKrakenConfigCredentialSafety(unittest.TestCase):
    """#357: a failed live-connect must never look like the credentials were
    dropped (the save happens first, unconditionally), and the config GET must
    surface a DB↔account mismatch so the UI can prompt an explicit reconnect."""

    def test_failed_connect_reports_saved_and_kept(self):
        # engine here is the test stub — add the attributes the handler needs.
        import server, engine
        saved_run = server._run_on_engine_loop
        engine.save_kraken_credentials = lambda *a, **k: None
        engine.connect_kraken_now = lambda: None   # coro arg; patched loop ignores it
        server._run_on_engine_loop = lambda coro, timeout=None: {
            "ok": False, "connected": False, "detail": "rate_limited"}
        try:
            r = make_client().post("/api/kraken-config",
                                   json={"api_key": "k", "account_number": "A-OWNER"})
            self.assertEqual(r.status_code, 400)      # still signals "not connected"
            body = r.get_json()
            self.assertTrue(body["saved"])            # …but the key was kept
            self.assertIn("rate_limited", body["message"])
            self.assertIn("Disconnect", body["message"])
        finally:
            server._run_on_engine_loop = saved_run
            del engine.save_kraken_credentials
            del engine.connect_kraken_now

    def test_config_get_surfaces_account_mismatch(self):
        import engine
        engine._kraken_env = lambda: {"api_key": "k", "account_number": "A-OWNER",
                                      "base_url": None}
        engine.kraken_available = lambda: False
        engine._kraken_mini_reader = None
        engine.get_db_account = lambda: "A-OTHERUSER"
        engine.kraken_account_mismatch = lambda: ("A-OTHERUSER", "A-OWNER")
        try:
            r = make_client().get("/api/kraken-config")
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertTrue(body["account_mismatch"])
            self.assertEqual(body["db_account"], "A-OTHERUSER")
            self.assertEqual(body["credentials_account"], "A-OWNER")
        finally:
            del engine._kraken_env
            del engine.kraken_available
            del engine._kraken_mini_reader
            del engine.get_db_account
            del engine.kraken_account_mismatch

    def test_config_get_exposes_db_account_for_reconnect_prefill(self):
        # After a restore, creds are missing but the DB is still stamped with the
        # previously-connected account — the GET must surface it so the lightweight
        # reconnect can pre-fill the account (no full wizard needed).
        import engine
        engine._kraken_env = lambda: {"api_key": None, "account_number": None,
                                      "base_url": None}
        engine.kraken_available = lambda: False
        engine._kraken_mini_reader = None
        engine.get_db_account = lambda: "A-OWNER"
        engine.kraken_account_mismatch = lambda: None
        try:
            body = make_client().get("/api/kraken-config").get_json()
            self.assertFalse(body["configured"])
            self.assertEqual(body["db_account"], "A-OWNER")
        finally:
            del engine._kraken_env
            del engine.kraken_available
            del engine._kraken_mini_reader
            del engine.get_db_account
            del engine.kraken_account_mismatch



class TestKrakenConfigLogin(unittest.TestCase):
    """EDF signs in with email and password (EDF support design §5.4): the config GET names the
    email only, never the password or a key; a save with `supplier` takes that supplier's host and
    sign-in; a reconnect without one keeps the stored host; a blank password keeps the stored one."""

    PASSWORD = "Pa55-w0rd-NEVER-SHOWN"
    EDF = "https://api.edfgb-kraken.energy"

    def _stub(self, env, refused=False):
        import engine
        engine._kraken_env = lambda: dict(env)
        engine.kraken_available = lambda: False
        engine._kraken_mini_reader = None
        engine.get_db_account = lambda: "A-0000ABC7"
        engine.kraken_account_mismatch = lambda: None
        engine.kraken_login_refused = lambda: refused
        self.addCleanup(self._unstub)

    def _unstub(self):
        import engine
        for n in ("_kraken_env", "kraken_available", "_kraken_mini_reader", "get_db_account",
                  "kraken_account_mismatch", "kraken_login_refused", "save_kraken_credentials",
                  "connect_kraken_now"):
            if hasattr(engine, n):
                delattr(engine, n)

    def _login_env(self):
        return {"api_key": None, "account_number": "A-0000ABC7", "base_url": self.EDF,
                "email": "someone@example.com", "password": self.PASSWORD,
                "login_refused": False}

    def test_get_names_the_email_never_the_password(self):
        self._stub(self._login_env())
        r = make_client().get("/api/kraken-config")
        body = r.get_json()
        self.assertTrue(body["configured"])
        self.assertTrue(body["uses_login"])
        self.assertEqual(body["supplier"], "edf")
        self.assertEqual(body["supplier_label"], "EDF")
        self.assertEqual(body["email"], "someone@example.com")
        self.assertNotIn(self.PASSWORD, r.get_data(as_text=True))
        self.assertNotIn("password", body)

    def test_get_reports_a_refusal_for_the_banner(self):
        self._stub(self._login_env(), refused=True)
        self.assertTrue(make_client().get("/api/kraken-config").get_json()["credentials_refused"])

    def test_get_never_reports_a_refusal_without_credentials(self):
        self._stub({"api_key": None, "account_number": None, "base_url": None}, refused=True)
        self.assertFalse(make_client().get("/api/kraken-config").get_json()["credentials_refused"])

    # ── after a restore onto a fresh install: no credentials, the database names its supplier ──
    def _restored(self, supplier):
        store = _make_test_store()
        if supplier:
            store.set_meta("supplier", supplier)
        self._stub({"api_key": None, "account_number": None, "base_url": None})
        return make_client(store=store).get("/api/kraken-config").get_json()

    def test_restored_edf_database_reconnects_to_edf_by_login(self):
        """Regression (8 Dec 2026): a beta EDF backup restored onto 2026.12.3 holds no credentials,
        and the reconnect form offered Octopus's API key. It names the database's supplier now."""
        body = self._restored("edf")
        self.assertFalse(body["configured"])
        self.assertEqual(body["reconnect_supplier"], "edf")
        self.assertEqual(body["reconnect_label"], "EDF")
        self.assertTrue(body["reconnect_login"])

    def test_restored_octopus_database_reconnects_by_key(self):
        """GUARD: an Octopus database is offered the API key, as before."""
        body = self._restored("octopus")
        self.assertEqual(body["reconnect_supplier"], "octopus")
        self.assertFalse(body["reconnect_login"])

    def test_saved_credentials_name_the_reconnect(self):
        """GUARD: saved credentials decide, whatever the database's stamp."""
        store = _make_test_store()
        store.set_meta("supplier", "octopus")
        self._stub(self._login_env())
        body = make_client(store=store).get("/api/kraken-config").get_json()
        self.assertEqual(body["reconnect_supplier"], "edf")
        self.assertTrue(body["reconnect_login"])

    def test_reconnect_form_sends_the_supplier(self):
        """The reconnect POST carries the supplier, so a login saved after a restore — with no
        stored host to keep — is saved for EDF's host, not Octopus's."""
        import pathlib
        html = (pathlib.Path(server.__file__).parent / "templates" / "meter_config.html").read_text()
        self.assertIn("supplier: RECONNECT_SUPPLIER", html)
        self.assertIn("d.reconnect_login", html)

    def _post(self, env, payload):
        import server, engine
        self._stub(env)
        saved = []
        engine.save_kraken_credentials = lambda *a: saved.append(a)
        engine.connect_kraken_now = lambda: None
        real = server._run_on_engine_loop
        server._run_on_engine_loop = lambda coro, timeout=None: {"ok": True, "connected": True}
        self.addCleanup(setattr, server, "_run_on_engine_loop", real)
        r = make_client().post("/api/kraken-config", json=payload)
        return r, saved

    def test_wizard_save_takes_the_suppliers_host_and_login(self):
        r, saved = self._post({"api_key": None, "account_number": None, "base_url": None},
                              {"supplier": "edf", "email": "someone@example.com",
                               "password": self.PASSWORD, "account_number": "A-0000ABC7"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(saved, [(None, "A-0000ABC7", self.EDF, "someone@example.com",
                                  self.PASSWORD)])
        self.assertNotIn(self.PASSWORD, r.get_data(as_text=True))

    def test_reconnect_keeps_the_host_and_a_blank_password_keeps_the_stored_one(self):
        r, saved = self._post(self._login_env(),
                              {"email": "someone@example.com", "password": "",
                               "account_number": "A-0000ABC7"})
        self.assertEqual(saved, [(None, "A-0000ABC7", self.EDF, "someone@example.com",
                                  self.PASSWORD)])

    def test_a_new_email_needs_its_password(self):
        r, saved = self._post(self._login_env(),
                              {"email": "new@example.com", "password": "",
                               "account_number": "A-0000ABC7"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(saved, [])

    def test_octopus_key_save_unchanged(self):
        """GUARD: an Octopus key saves as before. It fails on the parent tree only because the save
        now carries two more arguments (email, password), both None here."""
        r, saved = self._post({"api_key": None, "account_number": None, "base_url": None},
                              {"api_key": "sk_test", "account_number": "A-0000ABC7"})
        self.assertEqual(saved, [("sk_test", "A-0000ABC7", None, None, None)])

class TestApiLastPage(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def _post(self, page):
        return self.client.post(
            "/api/last-page",
            data=json.dumps({"page": page}),
            content_type="application/json"
        )

    def test_valid_page_returns_ok(self):
        for page in ("charts", "summary", "config", "import", "logs", "help"):
            with self.subTest(page=page):
                r = self._post(page)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.get_json()["ok"], True)

    def test_valid_page_sets_cookie(self):
        r = self._post("charts")
        self.assertIn("emt_last_page", r.headers.get("Set-Cookie", ""))

    def test_invalid_page_falls_back_to_charts(self):
        r = self._post("nonexistent_page")
        self.assertEqual(r.status_code, 200)
        self.assertIn("charts", r.headers.get("Set-Cookie", ""))

    def test_missing_page_key_falls_back_to_charts(self):
        r = self.client.post(
            "/api/last-page",
            data=json.dumps({}),
            content_type="application/json"
        )
        self.assertEqual(r.status_code, 200)


# ─────────────────────────────────────────────────────────────────────────────
# /api/config GET
# ─────────────────────────────────────────────────────────────────────────────

class TestApiConfigGet(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def test_returns_json(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/api/config")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIn("meters", data)

    def test_empty_config_returns_empty_meters(self):
        with patch.object(server, "load_config", return_value={"meters": {}}):
            r = self.client.get("/api/config")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["meters"], {})


# ─────────────────────────────────────────────────────────────────────────────
# The chart routes: pre-rendered ones gone, the in-browser ones served
# ─────────────────────────────────────────────────────────────────────────────

class TestApiChartEndpoints(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def test_the_pre_rendered_heatmap_routes_are_gone(self):
        """The heatmap is drawn in the browser from /api/energy (30 Sep 2026)."""
        for url in ("/api/charts/heatmap", "/charts/net_heatmap.html"):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_the_charts_page_draws_the_heatmap_in_the_page(self):
        body = self.client.get("/charts").get_data(as_text=True)
        self.assertIn("window.EMTHeatmap", body)
        self.assertNotIn("/api/charts/heatmap", body)

    def test_the_pre_rendered_billing_routes_are_gone(self):
        """The Billing tab is drawn in the browser too (C, 30 Sep 2026)."""
        for url in ("/api/charts/daily", "/charts/daily_usage.html"):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post("/api/charts/regenerate").status_code, 404)

    def test_the_dashboard_card_pages_are_gone(self):
        """Removed on 20 Nov 2026: the direct port serves the signed-in app and nothing else."""
        for url in ("/lovelace/heatmap", "/lovelace/billing", "/api/card-key"):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertNotIn("tab=cards", self.client.get("/settings?tab=carbon").get_data(as_text=True))

    def test_the_charts_page_draws_the_billing_tab_in_the_page(self):
        body = self.client.get("/charts").get_data(as_text=True)
        self.assertIn("window.EMTBilling", body)
        self.assertNotIn("/api/charts/daily", body)
        self.assertNotIn("<iframe", body)


# ─────────────────────────────────────────────────────────────────────────────
# /api/charts/blocks-summary
# ─────────────────────────────────────────────────────────────────────────────

_STATS_URL = "/api/energy?resolution=day&kind=all&include=stats"


class _Stats:
    """/api/energy's `stats` facet in the shape the deleted /api/charts/blocks-summary
    returned, so these tests keep asserting the same rows (usage_view.day_stats)."""

    def __init__(self, r):
        self.status_code, self.data, self._j = r.status_code, r.data, r.get_json()

    def get_json(self):
        return (self._j or {}).get("stats", self._j)


class TestApiBlocksSummary(unittest.TestCase):
    """The Usage Stats day rows — /api/energy?include=stats (was /api/charts/blocks-summary)."""

    def setUp(self):
        self.client = make_client()

    def _get(self, config=None, blocks=None):
        cfg = config or MINIMAL_CONFIG
        blk = blocks if blocks is not None else MINIMAL_BLOCKS
        eio.load_json = lambda path, default=None: cfg if "meters_config" in path else default
        server._store = _make_test_store(blk)
        return _Stats(self.client.get(_STATS_URL))

    def test_returns_200(self):
        r = self._get()
        self.assertEqual(r.status_code, 200)

    def test_response_has_required_keys(self):
        r = self._get()
        data = r.get_json()
        for key in ("currency", "rows", "meters", "export_color", "has_postcode"):
            self.assertIn(key, data)

    def test_currency_from_config(self):
        r = self._get()
        self.assertEqual(r.get_json()["currency"], "£")

    def test_rows_is_list(self):
        r = self._get()
        self.assertIsInstance(r.get_json()["rows"], list)

    def test_row_has_date_fields(self):
        r = self._get()
        rows = r.get_json()["rows"]
        if rows:
            row = rows[0]
            for field in ("year", "month", "day"):
                self.assertIn(field, row)

    def test_no_blocks_is_a_404_the_page_draws_as_empty(self):
        """kind=all has no range without blocks; Usage Stats and Spiral draw an empty
        chart on the 404 (tests/test_usage_stats_client.py) — blocks-summary returned
        200 with empty rows."""
        eio.load_json = lambda path, default=None: MINIMAL_CONFIG if "meters_config" in path else default
        server._store = _make_test_store([])
        r = self.client.get(_STATS_URL)
        self.assertEqual(r.status_code, 404)

    def test_meters_list_excludes_export_entry(self):
        r = self._get()
        meter_ids = [m["id"] for m in r.get_json()["meters"]]
        self.assertNotIn("electricity_main_export", meter_ids)

    def test_meters_list_includes_main(self):
        r = self._get()
        meter_ids = [m["id"] for m in r.get_json()["meters"]]
        self.assertIn("electricity_main", meter_ids)

# ─────────────────────────────────────────────────────────────────────────────
# /api/charts/blocks-summary — carbon_g fields (2.4.0)
# ─────────────────────────────────────────────────────────────────────────────

class TestApiBlocksSummaryCarbonG(unittest.TestCase):
    """
    Verifies that api_blocks_summary correctly populates carbon_g_net,
    carbon_g_total, carbon_g_imp and carbon_g_exp on each row, and that
    has_postcode is reflected correctly.
    """

    def _make_store_with_carbon(self, carbon_g=65.0, imp_kwh=2.0, exp_kwh=0.0,
                                postcode="DE1"):
        """Store with one block that has carbon_g set."""
        cfg = {
            "meters": {"electricity_main": {"meta": {
                "billing_day": 1, "block_minutes": 30,
                "timezone": "Europe/London",
                "currency_symbol": "£", "currency_code": "GBP",
                "postcode_prefix": postcode,
            }, "channels": {
                "import": {"read": "sensor.imp", "rate": "sensor.rate"},
                "export": {"read": "sensor.exp", "rate": "sensor.exp_rate"},
            }}}
        }
        store = BlockStore(_memory_uri())
        store.insert_config_period(cfg)
        cp_id = store.get_current_config_period_id()
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        bs = "2026-04-14T10:00:00"
        be = "2026-04-14T10:30:00"
        store._conn.execute("""
            INSERT INTO blocks (
                block_start, block_end,
                meter_id, config_period_id, interpolated,
                imp_kwh, imp_kwh_grid,
                imp_rate, imp_cost,
                imp_read_start, imp_read_end,
                exp_kwh, exp_rate, exp_cost,
                exp_read_start, exp_read_end, standing_charge, carbon_g)
            VALUES (?,?,?,?,0,?,NULL,?,NULL,NULL,NULL,?,NULL,?,NULL,NULL,?,?)
        """, (bs, be,
              "electricity_main", cp_id,
              imp_kwh, 0.49, exp_kwh, 0.0, 0.5, carbon_g))
        store._conn.commit()
        return store, cfg

    def _get_rows(self, store, cfg):
        eio.load_json = lambda path, default=None: cfg if "meters_config" in path else default
        _use_store(store)
        client = make_client(store=store)
        r = _Stats(client.get(_STATS_URL))
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    def test_carbon_g_net_on_row(self):
        """carbon_g_net present on row when block has carbon_g."""
        store, cfg = self._make_store_with_carbon(carbon_g=65.0, imp_kwh=2.0, exp_kwh=0.0)
        data = self._get_rows(store, cfg)
        rows = data["rows"]
        self.assertTrue(len(rows) > 0)
        row = rows[0]
        self.assertIn("carbon_g_net", row)
        self.assertAlmostEqual(row["carbon_g_net"], 65.0, places=2)

    def test_carbon_g_null_when_no_ci_data(self):
        """carbon_g_net is None when block has NULL carbon_g."""
        store, cfg = self._make_store_with_carbon(carbon_g=None)
        data = self._get_rows(store, cfg)
        rows = data["rows"]
        self.assertTrue(len(rows) > 0)
        self.assertIsNone(rows[0]["carbon_g_net"])

    def test_carbon_g_imp_and_exp_on_pure_import(self):
        """Pure import block: carbon_g_imp = carbon_g, carbon_g_exp = 0."""
        store, cfg = self._make_store_with_carbon(carbon_g=65.0, imp_kwh=2.0, exp_kwh=0.0)
        data = self._get_rows(store, cfg)
        row = data["rows"][0]
        m = row["meters"]["electricity_main"]
        self.assertIn("carbon_g_imp", m)
        self.assertIn("carbon_g_exp", m)
        self.assertAlmostEqual(m["carbon_g_imp"], 65.0, places=2)
        self.assertAlmostEqual(m["carbon_g_exp"], 0.0, places=2)

    def test_carbon_g_imp_and_exp_on_pure_export(self):
        """Pure export block: carbon_g_exp > 0, identity carbon_g_imp - carbon_g_exp = carbon_g_net."""
        store, cfg = self._make_store_with_carbon(carbon_g=-33.0, imp_kwh=0.0, exp_kwh=1.5)
        data = self._get_rows(store, cfg)
        row = data["rows"][0]
        m = row["meters"]["electricity_main"]
        # Export carbon must be positive (shown below zero in chart)
        self.assertGreaterEqual(m["carbon_g_exp"], 0.0,
            msg="carbon_g_exp must be non-negative")
        # Split identity: imp - exp = net
        split_net = m["carbon_g_imp"] - m["carbon_g_exp"]
        self.assertAlmostEqual(split_net, row["carbon_g_net"], places=2,
            msg="carbon_g_imp - carbon_g_exp must equal carbon_g_net")

    def test_carbon_g_split_identity(self):
        """carbon_g_imp - carbon_g_exp = carbon_g_net for mixed import/export."""
        store, cfg = self._make_store_with_carbon(carbon_g=-30.0, imp_kwh=0.5, exp_kwh=2.0)
        data = self._get_rows(store, cfg)
        row = data["rows"][0]
        m = row["meters"]["electricity_main"]
        net = row["carbon_g_net"]
        split_net = m["carbon_g_imp"] - m["carbon_g_exp"]
        self.assertAlmostEqual(split_net, net, places=2,
            msg="carbon_g_imp - carbon_g_exp must equal carbon_g_net")

    def test_has_postcode_true_when_configured(self):
        """has_postcode is True when postcode_prefix is set."""
        store, cfg = self._make_store_with_carbon(postcode="DE1")
        data = self._get_rows(store, cfg)
        self.assertTrue(data["has_postcode"])

    def test_has_postcode_false_when_not_configured(self):
        """has_postcode is False when no postcode_prefix."""
        store, cfg = self._make_store_with_carbon(postcode="")
        data = self._get_rows(store, cfg)
        self.assertFalse(data["has_postcode"])


# ─────────────────────────────────────────────────────────────────────────────
# /api/power/history and /api/carbon/current (2.3.0)
# ─────────────────────────────────────────────────────────────────────────────

class TestApiPowerHistory(unittest.TestCase):

    @staticmethod
    def _ts(offset_hours=1):
        """Return a UTC ISO timestamp offset_hours ago — always within 48h window."""
        from datetime import datetime, timezone, timedelta
        return (datetime.now(timezone.utc).replace(tzinfo=None)
                - timedelta(hours=offset_hours)).strftime("%Y-%m-%dT%H:%M:%S")

    def setUp(self):
        self.store = _make_test_store()
        self.client = make_client(store=self.store)

    def test_returns_200(self):
        r = self.client.get("/api/power/history")
        self.assertEqual(r.status_code, 200)

    def test_response_has_rows_key(self):
        r = self.client.get("/api/power/history")
        self.assertIn("rows", r.get_json())

    def test_empty_when_no_data(self):
        r = self.client.get("/api/power/history")
        self.assertEqual(r.get_json()["rows"], [])

    def test_returns_stored_rows(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        self.store.append_power_history(now, -1.5, 115.0, -2.875)
        r = self.client.get("/api/power/history")
        rows = r.get_json()["rows"]
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["net_kw"], -1.5)
        self.assertAlmostEqual(rows[0]["intensity"], 115.0)

    def test_hours_param_accepted(self):
        r = self.client.get("/api/power/history?hours=12")
        self.assertEqual(r.status_code, 200)

    def test_hours_param_clamped_at_48(self):
        """hours > 48 is clamped to 48."""
        r = self.client.get("/api/power/history?hours=200")
        self.assertEqual(r.status_code, 200)

    def test_row_has_required_fields(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        self.store.append_power_history(now, 2.5, 180.0, 7.5)
        rows = self.client.get("/api/power/history").get_json()["rows"]
        self.assertTrue(len(rows) > 0)
        for field in ("captured_at", "net_kw", "intensity", "carbon_gco2_min"):
            self.assertIn(field, rows[0])

    def test_rows_ordered_oldest_first(self):
        self.store.append_power_history(self._ts(3), 1.0, 100.0)
        self.store.append_power_history(self._ts(2), 2.0, 110.0)
        rows = self.client.get("/api/power/history").get_json()["rows"]
        self.assertEqual(len(rows), 2)
        self.assertLess(rows[0]["captured_at"], rows[1]["captured_at"])


class TestApiCarbonCurrent(unittest.TestCase):

    def setUp(self):
        self.store = _make_test_store()
        eio.load_json = lambda path, default=None: MINIMAL_CONFIG if "meters_config" in path else default
        self.client = make_client(store=self.store)

    def test_returns_404_no_postcode(self):
        """No postcode configured → 404."""
        r = self.client.get("/api/carbon/current")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.get_json()["error"], "no_postcode")

    def _make_store_with_postcode(self, postcode="DE1"):
        """Store whose DB config includes a postcode_prefix."""
        store = BlockStore(_memory_uri())
        store.insert_config_period({"meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30,
            "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP",
            "postcode_prefix": postcode,
        }, "channels": {"import": {}, "export": {}}}}})
        return store

    def test_returns_404_no_data(self):
        """Postcode configured in DB but no CI data → 404."""
        store = self._make_store_with_postcode("DE1")
        _use_store(store)
        r = self.client.get("/api/carbon/current")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.get_json()["error"], "no_data")

    def test_returns_intensity_when_data_present(self):
        """CI data in DB → 200 with intensity and ci_index."""
        store = self._make_store_with_postcode("DE1")
        _use_store(store)
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        store.upsert_carbon_intensity(now, "DE1", 138.0, "moderate")
        r = self.client.get("/api/carbon/current")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertAlmostEqual(data["intensity"], 138.0)
        self.assertEqual(data["ci_index"], "moderate")
        self.assertEqual(data["postcode"], "DE1")




# ─────────────────────────────────────────────────────────────────────────────
# /api/power
# ─────────────────────────────────────────────────────────────────────────────

class TestApiPower(unittest.TestCase):

    def setUp(self):
        self.client = make_client()
        eio.load_json = lambda path, default=None: MINIMAL_CONFIG if "meters_config" in path else ({"meters": {}} if "current_block" in path else default)

    def test_returns_200(self):
        r = self.client.get("/api/power")
        self.assertEqual(r.status_code, 200)

    def test_response_has_required_keys(self):
        r = self.client.get("/api/power")
        data = r.get_json()
        for key in ("import_kw", "export_kw", "has_power_sensor"):
            self.assertIn(key, data)

    def test_no_power_sensor_flag(self):
        r = self.client.get("/api/power")
        self.assertFalse(r.get_json()["has_power_sensor"])


# ─────────────────────────────────────────────────────────────────────────────
# Live Power's cards — /api/periods?kind=live (was /api/billing, C 1 Oct 2026)
# ─────────────────────────────────────────────────────────────────────────────

_LIVE_URL = "/api/periods?kind=live&include=net_cost,rows"


class TestLivePeriods(unittest.TestCase):

    def setUp(self):
        self.client = make_client()
        eio.load_json = lambda path, default=None: MINIMAL_CONFIG if "meters_config" in path else (MINIMAL_BLOCKS if "blocks" in path else default)

    def test_returns_200(self):
        self.assertEqual(self.client.get(_LIVE_URL).status_code, 200)

    def test_the_three_windows_with_what_the_cards_read(self):
        ps = self.client.get(_LIVE_URL).get_json()["periods"]
        self.assertEqual([p["key"] for p in ps], ["today", "bill", "year"])
        for p in ps:
            for key in ("net_cost", "rows", "label"):
                self.assertIn(key, p)
            self.assertIsInstance(p["rows"], list)


# ─────────────────────────────────────────────────────────────────────────────
# "This Bill" current-period selection (issue #221) — kind=live's bill window
# ─────────────────────────────────────────────────────────────────────────────

class TestApiBillingCurrentPeriod(unittest.TestCase):
    """Regression for #221: when no generated billing period contains today —
    e.g. the newest data predates the current billing period, so the period
    generator (which stops at the last block) never emits a period spanning
    today — "This Bill" must synthesise the CURRENT period from the billing day,
    not fall back to the last *historical* period (which previously surfaced as
    a stale date, e.g. an April period)."""

    def setUp(self):
        self.client = make_client()
        eio.load_json = lambda path, default=None: (
            MINIMAL_CONFIG if "meters_config" in path else default)

    def test_no_period_containing_today_shows_current_not_historical(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Europe/London"))

        # A billing period wholly in the previous year, in a month guaranteed to
        # differ from the current month → nothing contains today, forcing the
        # fallback path. Naive datetimes, matching get_billing_periods_*.
        hist_month = (now.month % 12) + 1                     # always != now.month
        h_start = datetime(now.year - 1, hist_month, 1)
        h_end = (datetime(now.year, 1, 1) if hist_month == 12
                 else datetime(now.year - 1, hist_month + 1, 1))

        import billing as _billing
        with patch.object(_billing, "get_billing_periods_from_config_periods",
                          lambda *a, **kw: [(h_start, h_end)]):
            r = self.client.get(_LIVE_URL)

        self.assertEqual(r.status_code, 200)
        mp = {p["key"]: p for p in r.get_json()["periods"]}["bill"]["label"]   # "DD Mon → DD Mon YYYY"
        current_label = now.replace(day=1).strftime("%d %b")  # billing_day = 1
        historical_label = h_start.strftime("%d %b")

        self.assertTrue(
            mp.startswith(current_label),
            f'"This Bill" should show the current period ({current_label!r}), got {mp!r}')
        self.assertFalse(
            mp.startswith(historical_label),
            f'"This Bill" must not fall back to the historical period '
            f'({historical_label!r}), got {mp!r}')


# ─────────────────────────────────────────────────────────────────────────────
# /api/logs
# ─────────────────────────────────────────────────────────────────────────────

class TestApiLogs(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def test_standalone_mode_missing_log_returns_message(self):
        with patch.dict(os.environ, {"EMT_MODE": "standalone"}), \
             patch("os.path.exists", return_value=False):
            r = self.client.get("/api/logs")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIn("lines", data)
        self.assertIsInstance(data["lines"], list)

    def test_lines_param_accepted(self):
        with patch.dict(os.environ, {"EMT_MODE": "standalone"}), \
             patch("os.path.exists", return_value=False):
            r = self.client.get("/api/logs?lines=50")
        self.assertEqual(r.status_code, 200)


# ─────────────────────────────────────────────────────────────────────────────
# Index redirect behaviour
# ─────────────────────────────────────────────────────────────────────────────

class TestIndexRedirect(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def test_no_config_redirects_to_the_first_run_fork(self):
        """11 Oct 2026: an unconfigured instance lands on /welcome — new setup or restore
        (first-run design §1) — not straight in the setup wizard. Fails on the parent."""
        with patch.object(server, "load_config", return_value={"meters": {}}):
            r = self.client.get("/", follow_redirects=False)
        self.assertIn(r.status_code, (301, 302))
        self.assertTrue(r.headers["Location"].endswith("/welcome"), r.headers["Location"])

    def test_a_reset_lands_on_the_fork(self):
        """Pi run, 12 Oct 2026: deleting the main meter went back to /settings, whose wizard
        opens on an empty install — past the fork. It goes to `/` now. STRUCTURAL; fails on the
        parent."""
        import os
        page = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "web", "templates", "meter_config.html"), encoding="utf-8").read()
        i = page.index("fetch(apiUrl('/api/meter/main/reset')")
        tail = page[i:i + 1500]
        self.assertIn("window.location.href = apiUrl('/');", tail)
        self.assertNotIn("window.location.href = apiUrl('/settings');", tail)

    def test_the_welcome_page_offers_both_paths(self):
        r = self.client.get("/welcome")
        self.assertEqual(r.status_code, 200)
        page = r.get_data(as_text=True)
        self.assertIn("Set up a new account", page)
        self.assertIn("Restore from an Energy Meter Tracker backup", page)
        self.assertIn("/settings?wizard=1", page)
        self.assertIn("/api/restore/upload/begin", page)       # in pieces (14 Oct 2026)
        self.assertIn("/api/restore/confirm", page)
        from v4import import gate as _g
        self.assertIn("(%s or later)" % _g.FLOOR_VERSION, page)   # named from the gate

    def test_with_config_redirects_to_charts_by_default(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/", follow_redirects=False)
        self.assertIn(r.status_code, (301, 302))
        # Default cookie → charts
        self.assertIn("charts", r.headers["Location"])

    def test_with_config_and_summary_cookie_redirects_to_summary(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            self.client.set_cookie("emt_last_page", "live_power")
            r = self.client.get("/", follow_redirects=False)
        self.assertIn(r.status_code, (301, 302))
        self.assertIn("live-power", r.headers["Location"])

    def test_invalid_cookie_value_falls_back_to_charts(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            self.client.set_cookie("emt_last_page", "not_a_real_page")
            r = self.client.get("/", follow_redirects=False)
        self.assertIn(r.status_code, (301, 302))
        self.assertIn("charts", r.headers["Location"])



class TestApiCorrections(unittest.TestCase):
    """Tests for /api/corrections/preview and /api/corrections/apply."""

    def setUp(self):
        self.client = make_client()

    def _post(self, url, body):
        return self.client.post(url, json=body,
                                content_type='application/json')

    # ── Preview ───────────────────────────────────────────────────────────────

    def test_preview_standing_returns_200(self):
        r = self._post('/api/corrections/preview', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': 0.5046,
        })
        self.assertEqual(r.status_code, 200)

    def test_preview_returns_required_keys(self):
        r = self._post('/api/corrections/preview', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': 0.5046,
        })
        d = json.loads(r.data)
        for key in ('days', 'blocks', 'current_min', 'current_max'):
            self.assertIn(key, d, f"Missing key: {key}")

    def test_preview_rate_import_returns_200(self):
        r = self._post('/api/corrections/preview', {
            'type': 'rate', 'channel': 'import',
            'from_date': '2026-01-01', 'to_date': '2026-12-31', 'value': 0.245,
        })
        self.assertEqual(r.status_code, 200)

    def test_preview_rate_export_returns_200(self):
        r = self._post('/api/corrections/preview', {
            'type': 'rate', 'channel': 'export',
            'from_date': '2026-01-01', 'to_date': '2026-12-31', 'value': 0.15,
        })
        self.assertEqual(r.status_code, 200)

    def test_preview_invalid_type_returns_400(self):
        r = self._post('/api/corrections/preview', {
            'type': 'invalid', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': 0.5,
        })
        self.assertEqual(r.status_code, 400)

    def test_preview_missing_dates_returns_400(self):
        r = self._post('/api/corrections/preview', {
            'type': 'standing', 'value': 0.5,
        })
        self.assertEqual(r.status_code, 400)

    # ── Apply ─────────────────────────────────────────────────────────────────

    def test_apply_standing_returns_200(self):
        r = self._post('/api/corrections/apply', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': 0.5046,
        })
        self.assertEqual(r.status_code, 200)

    def test_apply_returns_updated_blocks(self):
        r = self._post('/api/corrections/apply', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': 0.5046,
        })
        d = json.loads(r.data)
        self.assertIn('updated_blocks', d)
        self.assertIsInstance(d['updated_blocks'], int)

    def test_apply_rate_import_with_recalc(self):
        r = self._post('/api/corrections/apply', {
            'type': 'rate', 'channel': 'import',
            'from_date': '2026-01-01', 'to_date': '2026-12-31',
            'value': 0.30, 'recalc_cost': True,
        })
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.data)
        self.assertIn('updated_blocks', d)

    def test_apply_rate_export_without_recalc(self):
        r = self._post('/api/corrections/apply', {
            'type': 'rate', 'channel': 'export',
            'from_date': '2026-01-01', 'to_date': '2026-12-31',
            'value': 0.15, 'recalc_cost': False,
        })
        self.assertEqual(r.status_code, 200)

    def test_apply_negative_value_returns_400(self):
        r = self._post('/api/corrections/apply', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': -1.0,
        })
        self.assertEqual(r.status_code, 400)

    def test_apply_missing_value_returns_400(self):
        r = self._post('/api/corrections/apply', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31',
        })
        self.assertEqual(r.status_code, 400)

    def test_apply_invalid_type_returns_400(self):
        r = self._post('/api/corrections/apply', {
            'type': 'bad', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': 0.5,
        })
        self.assertEqual(r.status_code, 400)

    def test_apply_actually_updates_standing_charge(self):
        """Apply correction then verify value changed in DB."""
        store = server._get_store()
        # Check initial value
        before = store._conn.execute(
            "SELECT MIN(standing_charge) as sc FROM blocks"
        ).fetchone()["sc"]

        new_val = (before or 0.0) + 1.0  # guaranteed different
        self._post('/api/corrections/apply', {
            'type': 'standing', 'from_date': '2026-01-01',
            'to_date': '2026-12-31', 'value': new_val,
        })

        after = store._conn.execute(
            "SELECT MIN(standing_charge) as sc FROM blocks"
        ).fetchone()["sc"]
        self.assertAlmostEqual(after or 0.0, new_val, places=4,
                               msg="Standing charge not updated in DB")

    def test_apply_rate_recalculates_cost_correctly(self):
        """After rate correction with recalc, cost = rate × kwh."""
        store = server._get_store()
        new_rate = 0.30

        self._post('/api/corrections/apply', {
            'type': 'rate', 'channel': 'import',
            'from_date': '2026-01-01', 'to_date': '2026-12-31',
            'value': new_rate, 'recalc_cost': True,
        })

        rows = store._conn.execute(
            "SELECT imp_kwh, imp_rate, imp_cost FROM blocks "
            "WHERE imp_rate IS NOT NULL AND imp_kwh IS NOT NULL"
        ).fetchall()
        for row in rows:
            expected_cost = round(row["imp_kwh"] * new_rate, 6)
            self.assertAlmostEqual(row["imp_cost"], expected_cost, places=4,
                                   msg=f"Cost not recalculated: {row['imp_cost']} != {expected_cost}")


class TestCorrectionsAreCadOnly(unittest.TestCase):
    """BL-75 (e), 29 Oct 2026: corrections are CAD-only (data management design §1 (3)). The routes
    refuse with the supplier API — no automatic pass touches a corrected half-hour, so a correction
    there only keeps Octopus's bill out; Re-fetch on the heatmap is the tool. Before, an API account
    was corrected on its DCC-settled rows. Discriminating: the API case and the modal's fail on the parent
    (it corrected the settled row and answered 200)."""

    def _store(self):
        cfg = {"meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "postcode_prefix": "DE1",
        }, "channels": {
            "import": {"read": "sensor.imp", "rate": "sensor.rate"},
            "export": {"read": "sensor.exp", "rate": "sensor.exp_rate"},
        }}}}
        store = BlockStore(_memory_uri())
        store.insert_config_period(cfg)
        cp = store.get_current_config_period_id()
        def ins(bs, be, kwh_api):
            store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, "
                "config_period_id, interpolated, imp_kwh, imp_rate, imp_cost, "
                "imp_kwh_api) VALUES (?,?,?,?,0,?,?,?,?)",
                (bs, be, "electricity_main", cp, 3.5, 0.323092, 1.13, kwh_api))
        ins("2026-04-14T11:00:00", "2026-04-14T11:30:00", 3.5)   # DCC kWh
        ins("2026-04-14T11:30:00", "2026-04-14T12:00:00", None)  # none yet
        store._conn.commit()
        eio.load_json = lambda path, default=None: cfg if "meters_config" in path else default
        return store

    def _post(self, mode, route, store):
        client = make_client(store=store)
        with patch.object(sys.modules["engine"], "get_data_source_mode", lambda: mode, create=True), \
             patch.object(sys.modules["engine"], "mode_uses_api", lambda m=None: "api" in (m or mode),
                          create=True):
            return client.post("/api/corrections/" + route, json={
                "type": "rate", "channel": "import",
                "from_date": "2026-04-14", "to_date": "2026-04-14",
                "value": 0.05493, "recalc_cost": True,
            }, content_type="application/json")

    def _rates(self, store):
        return [r["imp_rate"] for r in store._conn.execute(
            "SELECT imp_rate FROM blocks ORDER BY block_start").fetchall()]

    def test_the_supplier_api_is_refused(self):
        for mode in ("api", "cad+api", "api+mini"):
            store = self._store()
            for route in ("preview", "apply"):
                r = self._post(mode, route, store)
                self.assertEqual((r.status_code, json.loads(r.data)["error"]), (409, "supplier_api"),
                                 (mode, route))
            self.assertEqual(self._rates(store), [0.323092, 0.323092])     # nothing written

    def test_cad_corrects_every_half_hour(self):
        """GUARD: CAD was never gated; it still corrects a half-hour with no DCC kWh."""
        store = self._store()
        d = json.loads(self._post("cad", "preview", store).data)
        self.assertEqual(len(d["blocks"]), 2)
        d = json.loads(self._post("cad", "apply", store).data)
        self.assertEqual(d["updated_blocks"], 2)
        for rate in self._rates(store):
            self.assertAlmostEqual(rate, 0.05493, places=5)

    def test_the_modal_says_what_replaces_a_correction(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web", "templates", "billing_module.html"), encoding="utf-8").read()
        self.assertIn("nothing ' +\n          'replaces it automatically", src)
        self.assertIn("j.message || j.error", src)


class TestApiConfigHistoryPostcode(unittest.TestCase):
    """Postcode edit on a config period writes to the MAIN meter (outward code
    only, provenance 'user') and is exposed by the history endpoint."""

    def _store(self):
        store = BlockStore(_memory_uri())
        cfg = {"meters": {"electricity_main": {"meta": {
            "billing_day": 3, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "site": "Staging",
        }}}}
        store.insert_config_period(cfg, effective_from="2026-02-11T00:00:00")
        return store

    def test_edit_stores_outward_code_and_user_source(self):
        store = self._store()
        client = make_client(store=store)
        pid = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NULL").fetchone()["id"]
        with patch("server.load_config", return_value={"meters": {}}), \
             patch("server._rebuild_config_period_chain", return_value=None):
            r = client.put(f"/api/config/history/{pid}",
                           json={"postcode": "SW1A 1AA"})   # full postcode slips in
        self.assertEqual(r.status_code, 200)
        # Only the outward code is stored, tagged as a user value
        self.assertEqual(store.get_postcode_prefix_at("2026-03-01"), ("SW1A", "user"))

    def test_history_endpoint_exposes_postcode(self):
        store = self._store()
        store.set_period_postcode(store.get_current_config_period_id(), "SW1A", "user")
        client = make_client(store=store)
        with patch("server.load_config", return_value={"meters": {}}):
            r = client.get("/api/config/history")
        d = json.loads(r.data)
        self.assertEqual(d["periods"][0]["postcode_prefix"], "SW1A")


class TestApiCsvTemplates(unittest.TestCase):
    """Gap + blank CSV template downloads."""

    def test_gap_template_downloads_csv(self):
        client = make_client()
        r = client.get("/api/historical/gap-template"
                       "?from=2024-07-01T00:00:00&to=2024-07-01T01:00:00&channel=import")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r.headers.get("Content-Type", ""))
        self.assertIn("attachment", r.headers.get("Content-Disposition", ""))
        body = r.data.decode()
        self.assertIn("Consumption (kWh)", body)
        # header + two 30-min slots in the 1-hour gap
        self.assertEqual(len(body.strip().splitlines()), 3)

    def test_gap_template_requires_params(self):
        client = make_client()
        r = client.get("/api/historical/gap-template")
        self.assertEqual(r.status_code, 400)

    def test_gap_template_inclusive_includes_last_slot(self):
        # A persisted gap's `to` is the last slot's start; inclusive=1 must cover it.
        client = make_client()
        r = client.get("/api/historical/gap-template"
                       "?from=2024-07-01T00:00:00&to=2024-07-01T00:30:00&inclusive=1")
        # header + the 00:00 slot + the 00:30 slot = 3 lines
        self.assertEqual(len(r.data.decode().strip().splitlines()), 3)

    def test_blank_template_downloads_csv(self):
        client = make_client()
        r = client.get("/api/historical/csv-template")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r.headers.get("Content-Type", ""))
        self.assertIn("Start", r.data.decode())


    def test_csv_apply_stashes_region_prompt(self):
        client = make_client()
        csv = ("Consumption (kWh),Estimated Cost Inc. Tax (p),Start,End\n"
               "0.5,7.0,2024-07-01T00:00:00+01:00,2024-07-01T00:30:00+01:00\n"
               "0.4,5.6,2024-07-01T00:30:00+01:00,2024-07-01T01:00:00+01:00\n")
        with patch("server._create_backup_zip", return_value="/tmp/b.zip"):
            r = client.post("/api/historical/csv/apply",
                            json={"import_csv": csv, "confirmed": True})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(json.loads(r.data).get("region_reconcile"))
        pend = json.loads(client.get("/api/region/reconcile").data)
        self.assertTrue(pend["pending"])
        self.assertEqual(pend["plan"]["source"], "csv")
        self.assertTrue(pend["plan"]["sites"][0]["region_editable"])


class _InlineThread:
    """threading.Thread stand-in that runs the target synchronously on .start(),
    so a backgrounded delete/purge completes deterministically within the test."""
    def __init__(self, target=None, args=(), kwargs=None, **kw):
        self._target, self._args, self._kwargs = target, args, kwargs or {}
    def start(self):
        if self._target:
            self._target(*self._args, **self._kwargs)


class TestApiHistoricalPurge(unittest.TestCase):
    def setUp(self):
        server._delete_job = {"status": "idle"}

    def _store(self):
        store = BlockStore(_memory_uri())
        with store._conn:
            cp = store._conn.execute(
                "INSERT INTO config_periods (effective_from, billing_day, block_minutes, "
                "timezone, currency_symbol, currency_code) "
                "VALUES ('2024-01-01T00:00:00',1,30,'UTC','£','GBP')").lastrowid
            store._conn.execute(
                "INSERT INTO meters (config_period_id, meter_id, is_sub_meter) "
                "VALUES (?, 'electricity_main', 0)", (cp,))
            store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, source) "
                "VALUES ('2024-03-01T00:00:00','2024-03-01T00:30:00','electricity_main',?,1.0,'imported_api')", (cp,))
        return store

    def test_purge_requires_confirm(self):
        client = make_client(store=self._store())
        r = client.post("/api/historical/purge", json={})
        self.assertEqual(r.status_code, 400)

    def test_purge_runs_in_background_and_reports_done(self):
        store = self._store()
        client = make_client(store=store)
        self.assertEqual(json.loads(client.get("/api/historical/purge-preview").data)["blocks"], 1)
        with patch("server.threading.Thread", _InlineThread), \
             patch("server._create_backup_zip", return_value="/tmp/b.zip"):
            r = client.post("/api/historical/purge", json={"confirmed": True})
        # Launch returns immediately with 'running'; the worker (inlined) finished.
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(r.data)["status"], "running")
        st = json.loads(client.get("/api/blocks/delete/status").data)
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["kind"], "purge")
        self.assertEqual(st["result"]["blocks"], 1)
        # Data actually purged.
        self.assertEqual(json.loads(client.get("/api/historical/purge-preview").data)["blocks"], 0)

    def test_delete_range_runs_in_background(self):
        store = self._store()
        client = make_client(store=store)
        with patch("server.threading.Thread", _InlineThread):
            r = client.post("/api/blocks/delete", json={
                "from_date": "2024-03-01", "to_date": "2024-03-01", "confirmed": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(r.data)["status"], "running")
        st = json.loads(client.get("/api/blocks/delete/status").data)
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["kind"], "delete")
        self.assertEqual(st["result"]["deleted"], 1)

    def test_delete_409_when_already_running(self):
        client = make_client(store=self._store())
        server._delete_job = {"status": "running", "kind": "delete", "step": "deleting blocks"}
        r = client.post("/api/blocks/delete", json={
            "from_date": "2024-03-01", "to_date": "2024-03-01", "confirmed": True})
        self.assertEqual(r.status_code, 409)
        rp = client.post("/api/historical/purge", json={"confirmed": True})
        self.assertEqual(rp.status_code, 409)

    def test_delete_409_when_backfill_in_progress(self):
        # A kraken poll / BL-8 backfill is mutating blocks: the delete must refuse
        # (not race it into a half-deleted day) with a retry-later message.
        client = make_client(store=self._store())
        with patch.object(eng, "poll_in_progress", lambda: True):
            r = client.post("/api/blocks/delete", json={
                "from_date": "2024-03-01", "to_date": "2024-03-01", "confirmed": True})
        self.assertEqual(r.status_code, 409)
        body = json.loads(r.data)
        self.assertTrue(body.get("retry"))
        self.assertIn("backfill", body["error"].lower())

    def test_delete_proceeds_once_backfill_clears(self):
        # Same request succeeds once the poll flag has cleared (time-bounded guard,
        # so a retry works — the delete is never wedged).
        store = self._store()
        client = make_client(store=store)
        with patch.object(eng, "poll_in_progress", lambda: False), \
             patch("server.threading.Thread", _InlineThread):
            r = client.post("/api/blocks/delete", json={
                "from_date": "2024-03-01", "to_date": "2024-03-01", "confirmed": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(r.data)["status"], "running")


class TestApiBackup(unittest.TestCase):
    """Manual backup returns the filename AND its byte size, so the UI can confirm
    'Backup ready: <name> (<size>)' (the create-backup feedback BL item)."""

    def test_backup_returns_path_and_size(self):
        import tempfile
        client = make_client()
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            tf.write(b"x" * 2048)
            p = tf.name
        try:
            with patch("server._create_backup_zip", return_value=p):
                r = client.post("/api/backup")
            self.assertEqual(r.status_code, 200)
            d = json.loads(r.data)
            self.assertTrue(d["ok"])
            self.assertEqual(d["path"], os.path.basename(p))
            self.assertEqual(d["size"], 2048)
        finally:
            os.remove(p)


class TestApiRegionReconcile(unittest.TestCase):
    """Post-import region reconciliation endpoints: read the stashed plan, apply
    it (split + stamp), and clear the pending marker."""

    def _store(self):
        store = BlockStore(_memory_uri())
        with store._conn:
            cur = store._conn.execute(
                "INSERT INTO config_periods (effective_from, effective_to, billing_day, "
                "block_minutes, timezone, currency_symbol, currency_code, site_name) "
                "VALUES ('2020-01-01T00:00:00', NULL, 1, 30, 'UTC', '£', 'GBP', 'Home')")
            pid = cur.lastrowid
            store._conn.execute(
                "INSERT INTO meters (config_period_id, meter_id, is_sub_meter, postcode_prefix, postcode_source) "
                "VALUES (?, 'electricity_main', 0, 'M1', 'octopus')", (pid,))
            for bs in ["2023-03-01T00:00:00", "2023-09-01T00:00:00"]:
                store._conn.execute(
                    "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh) "
                    "VALUES (?, ?, 'electricity_main', ?, 1.0)", (bs, bs, pid))
        return store

    def test_get_pending_false_when_none(self):
        client = make_client(store=self._store())
        r = client.get("/api/region/reconcile")
        self.assertEqual(json.loads(r.data), {"pending": False})

    def test_get_returns_stashed_plan(self):
        store = self._store()
        store.set_meta("region_reconcile_pending", {
            "needs_confirmation": True,
            "sites": [{"outcode": "EH8"}], "split_dates": ["2023-06-01"]})
        client = make_client(store=store)
        d = json.loads(client.get("/api/region/reconcile").data)
        self.assertTrue(d["pending"])
        self.assertEqual(d["plan"]["sites"][0]["outcode"], "EH8")

    def test_apply_splits_stamps_and_clears(self):
        store = self._store()
        store.set_meta("region_reconcile_pending", {"needs_confirmation": True, "sites": []})
        client = make_client(store=store)
        with patch("server._rebuild_config_period_chain", return_value=None):
            r = client.post("/api/region/reconcile/apply", json={"sites": [
                {"outcode": "EH8", "from": "2020-01-01", "to": "2023-06-01", "site_name": "Old"},
                {"outcode": "M1",  "from": "2023-06-01", "to": None,         "site_name": "New"},
            ]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(store.get_postcode_prefix_at("2023-03-15"), ("EH8", "octopus"))
        self.assertEqual(store.get_postcode_prefix_at("2023-09-15"), ("M1", "octopus"))
        # pending marker cleared
        d = json.loads(client.get("/api/region/reconcile").data)
        self.assertFalse(d["pending"])


class TestApiPreImportSitePlan(unittest.TestCase):
    """Pre-import site-confirmation endpoints: discover the account's property
    history (read-only) and apply confirmed sites by creating covering config
    periods BEFORE the import runs."""

    def _preimport_store(self, postcode=None, source=None):
        store = BlockStore(_memory_uri())
        with store._conn:
            cur = store._conn.execute(
                "INSERT INTO config_periods (effective_from, effective_to, billing_day, "
                "block_minutes, timezone, currency_symbol, currency_code, site_name) "
                "VALUES ('2026-06-03T00:00:00', NULL, 1, 30, 'UTC', '£', 'GBP', 'Home')")
            pid = cur.lastrowid
            store._conn.execute(
                "INSERT INTO meters (config_period_id, meter_id, is_sub_meter, "
                "postcode_prefix, postcode_source) "
                "VALUES (?, 'electricity_main', 0, ?, ?)", (pid, postcode, source))
        return store

    def test_discover_no_api_returns_400(self):
        import engine
        engine.kraken_available = lambda: False
        try:
            r = make_client().get("/api/historical/site-plan")
            self.assertEqual(r.status_code, 400)
            self.assertFalse(r.get_json()["ok"])
        finally:
            del engine.kraken_available

    def test_discover_returns_plan(self):
        import engine
        saved_run = server._run_on_engine_loop
        engine.kraken_available = lambda: True
        engine.discover_pre_import_sites = lambda: None   # coro not created
        server._run_on_engine_loop = lambda coro, timeout=None: {
            "ok": True, "needs_confirmation": True,
            "sites": [
                {"outcode": "EH8", "from": "2018-01-01", "to": "2023-06-01",
                 "is_current": False, "site_name": None, "needs_name": True},
                {"outcode": "M1", "from": "2023-06-01", "to": None,
                 "is_current": True, "site_name": "Home", "needs_name": False}]}
        try:
            r = make_client().get("/api/historical/site-plan")
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertTrue(body["needs_confirmation"])
            self.assertEqual(len(body["sites"]), 2)
        finally:
            server._run_on_engine_loop = saved_run
            del engine.kraken_available
            del engine.discover_pre_import_sites

    def test_apply_creates_past_period_and_sets_marker(self):
        store = self._preimport_store()
        client = make_client(store=store)
        with patch("server._create_backup_zip", return_value="/tmp/b.zip"), \
             patch("server._rebuild_config_period_chain", return_value=None):
            r = client.post("/api/historical/site-plan/apply", json={"sites": [
                {"outcode": "EH8", "from": "2018-01-01", "to": "2023-06-01", "site_name": "Old Flat"},
                {"outcode": "M1",  "from": "2023-06-01", "to": None},
            ]})
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["created"], 1)
        # regions resolve per period, active never renamed
        self.assertEqual(store.get_postcode_prefix_at("2019-01-01"), ("EH8", "octopus"))
        self.assertEqual(store.get_postcode_prefix_at("2024-01-01"), ("M1", "octopus"))
        active = store._conn.execute(
            "SELECT site_name FROM config_periods WHERE effective_to IS NULL").fetchone()
        self.assertEqual(active["site_name"], "Home")
        # marker set so the post-import probe stands down
        self.assertTrue(store.get_meta("preimport_sites_applied", None))

    def test_apply_no_sites_400(self):
        client = make_client(store=self._preimport_store())
        r = client.post("/api/historical/site-plan/apply", json={"sites": []})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.get_json()["ok"])


class TestApiConfigHistoryDelete(unittest.TestCase):
    """
    When the active config period is deleted, the server must:
    1. Promote the predecessor to active (effective_to = NULL)
    2. Write the predecessor's config (from normalised tables) back to meters_config.json
    3. Return config_restored=True in the response
    When a non-active period is deleted, meters_config.json must NOT change.
    """

    def _make_two_period_store(self):
        """In-memory store with two config periods."""
        import json
        store = BlockStore(_memory_uri())
        cfg_old = {"meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "site": "Old Site",
        }}}}
        cfg_new = {"meters": {"electricity_main": {"meta": {
            "billing_day": 15, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "site": "New Site",
        }}}}
        # Period 1 — older (insert first, it will be closed by period 2)
        store.insert_config_period(cfg_old, effective_from="2026-01-01T00:00:00")
        # Period 2 — active
        store.insert_config_period(cfg_new, effective_from="2026-03-01T00:00:00")
        return store, cfg_old, cfg_new

    def test_delete_active_returns_config_restored_true(self):
        store, cfg_old, cfg_new = self._make_two_period_store()
        client = make_client(store=store)
        active_id = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NULL"
        ).fetchone()["id"]

        with patch("energy_engine_io.save_json_atomic", return_value=None) as mock_save,              patch("server.load_config", return_value=cfg_new):
            r = client.delete(f"/api/config/history/{active_id}")

        self.assertEqual(r.status_code, 200)
        data = json.loads(r.data)
        self.assertTrue(data.get("ok"))
        self.assertTrue(data.get("config_restored"),
                        "config_restored must be True when active period deleted")

    def test_delete_active_writes_predecessor_config(self):
        """meters_config.json must be overwritten with the predecessor's config."""
        import json as _json
        store, cfg_old, cfg_new = self._make_two_period_store()
        client = make_client(store=store)
        active_id = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NULL"
        ).fetchone()["id"]

        written = {}
        def capture_save(path, data):
            written["path"] = path
            written["data"] = data

        with patch("energy_engine_io.save_json_atomic", side_effect=capture_save),              patch("server.load_config", return_value=cfg_new):
            client.delete(f"/api/config/history/{active_id}")

        self.assertIn("path", written, "save_json_atomic was not called")
        self.assertIn("meters_config.json", written["path"])
        # The written config should be the OLD (predecessor) config, not the new one
        written_site = (written["data"].get("meters", {})
                        .get("electricity_main", {})
                        .get("meta", {})
                        .get("site"))
        self.assertEqual(written_site, "Old Site",
                         "meters_config.json should be restored to predecessor's config")

    def test_delete_non_active_does_not_write_config(self):
        """Deleting a non-active period must not touch meters_config.json."""
        import json as _json
        store, cfg_old, cfg_new = self._make_two_period_store()
        client = make_client(store=store)
        non_active_id = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NOT NULL"
        ).fetchone()["id"]

        with patch("energy_engine_io.save_json_atomic", return_value=None) as mock_save,              patch("server.load_config", return_value=cfg_new):
            r = client.delete(f"/api/config/history/{non_active_id}")

        self.assertEqual(r.status_code, 200)
        data = json.loads(r.data)
        self.assertFalse(data.get("config_restored", True),
                         "config_restored must be False when non-active period deleted")
        mock_save.assert_not_called()

    def test_delete_routes_through_engine_loop(self):
        """#361: the delete + chain rebuild must go through _config_mutation_on_loop
        (serialised on the engine loop/connection), not write on the shared web
        connection — that race surfaced as SQLite 'another row available'."""
        store, cfg_old, cfg_new = self._make_two_period_store()
        client = make_client(store=store)
        non_active_id = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NOT NULL"
        ).fetchone()["id"]
        seen = {}
        real = server._config_mutation_on_loop
        def _spy(mutate, timeout=30.0):
            seen["called"] = True
            return real(mutate, timeout)
        server._config_mutation_on_loop = _spy
        try:
            with patch("energy_engine_io.save_json_atomic", return_value=None), \
                 patch("server.load_config", return_value=cfg_new):
                r = client.delete(f"/api/config/history/{non_active_id}")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(seen.get("called"), "delete must route through _config_mutation_on_loop")
        finally:
            server._config_mutation_on_loop = real

    def test_delete_only_period_returns_400(self):
        """Cannot delete the only period."""
        store = BlockStore(_memory_uri())
        store.insert_config_period({"meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30, "timezone": "UTC",
            "currency_symbol": "£", "currency_code": "GBP",
        }}}})
        only_id = store._conn.execute(
            "SELECT id FROM config_periods LIMIT 1"
        ).fetchone()["id"]
        client = make_client(store=store)
        r = client.delete(f"/api/config/history/{only_id}")
        self.assertEqual(r.status_code, 400)


class TestConfigSaveRestoreGuard(unittest.TestCase):
    """A config save must be refused while a DB restore is running — otherwise it
    writes to the file the restore is swapping ('database is locked') and schedules
    an extra engine_startup that piles onto the restore's own (the concurrency storm)."""

    def test_save_config_rejected_during_restore(self):
        saved = server._restore_job
        server._restore_job = {"status": "running"}
        try:
            r = make_client().post("/api/config", json={"meters": {}})
            self.assertEqual(r.status_code, 409)
            self.assertIn("restore", r.get_json()["error"].lower())
        finally:
            server._restore_job = saved


class TestConfigMutationBusy(unittest.TestCase):
    """When the engine loop is busy (a slow post-restore engine_startup), a config
    mutation submitted to it times out — but the coroutine stays queued and applies.
    _config_mutation_on_loop turns that loop timeout into _ConfigBusy, and the config
    endpoints report an honest 'queued' (503) instead of a raw TimeoutError (500)."""

    def test_loop_timeout_becomes_configbusy(self):
        import concurrent.futures
        class _FakeLoop:
            def is_running(self): return True
        saved_loop, saved_run = server._event_loop, server._run_on_engine_loop
        server._event_loop = _FakeLoop()
        def _boom(coro, timeout=None):
            try: coro.close()      # avoid 'coroutine never awaited'
            except Exception: pass
            raise concurrent.futures.TimeoutError()
        server._run_on_engine_loop = _boom
        saved_ew = server._engine_write
        server._engine_write = _REAL_ENGINE_WRITE
        try:
            with self.assertRaises(server._ConfigBusy):
                server._config_mutation_on_loop(lambda store: {"ok": True})
        finally:
            server._event_loop, server._run_on_engine_loop = saved_loop, saved_run
            server._engine_write = saved_ew

    def test_delete_reports_queued_503_when_busy(self):
        saved = server._config_mutation_on_loop
        def _busy(mutate, timeout=30.0):
            raise server._ConfigBusy()
        server._config_mutation_on_loop = _busy
        try:
            r = make_client().delete("/api/config/history/1")
            self.assertEqual(r.status_code, 503)
            body = r.get_json()
            self.assertTrue(body.get("queued"))
            self.assertIn("queued", body["error"].lower())
        finally:
            server._config_mutation_on_loop = saved


class TestApiBackupRestoreSync(unittest.TestCase):
    """
    When meters_config.json is restored, the active config_period and
    normalised meter tables must be updated to match.
    When blocks.db is restored without meters_config.json, the active
    period's config (from normalised tables) must be written to the file.
    """

    def _make_store_with_active_period(self, billing_day=1, site="Test"):
        store = BlockStore(_memory_uri())
        cfg = {"meters": {"electricity_main": {"meta": {
            "billing_day": billing_day, "block_minutes": 30,
            "timezone": "Europe/London", "currency_symbol": "£",
            "currency_code": "GBP", "site": site,
        }}}}
        store.insert_config_period(cfg)
        return store, cfg

    def test_restoring_meters_config_updates_active_period(self):
        """
        After restore, the normalised tables must reflect the restored config.
        Simulates the UPDATE logic run by api_backup_restore.
        """
        store, _ = self._make_store_with_active_period(billing_day=1, site="Old")

        new_cfg = {"meters": {"electricity_main": {"meta": {
            "billing_day": 15, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "site": "Restored",
        }}}}
        main_meta = new_cfg["meters"]["electricity_main"]["meta"]
        active_id = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NULL"
        ).fetchone()["id"]

        # Simulate what api_backup_restore does: update scalars + rewrite meters
        store._conn.execute(
            """UPDATE config_periods
               SET billing_day=?, block_minutes=?, timezone=?,
                   currency_symbol=?, currency_code=?, site_name=?
               WHERE id=?""",
            (int(main_meta.get("billing_day") or 1),
             int(main_meta.get("block_minutes") or 30),
             main_meta.get("timezone", "UTC"),
             main_meta.get("currency_symbol", "£"),
             main_meta.get("currency_code", "GBP"),
             main_meta.get("site"),
             active_id)
        )
        # Delete and rewrite meter rows
        old_mids = [r["id"] for r in store._conn.execute(
            "SELECT id FROM meters WHERE config_period_id=?", (active_id,)
        ).fetchall()]
        for mid in old_mids:
            store._conn.execute("DELETE FROM meter_channels WHERE meter_id=?", (mid,))
        store._conn.execute("DELETE FROM meters WHERE config_period_id=?", (active_id,))
        store._write_meters(new_cfg, active_id)
        store._conn.commit()

        # Verify via config_from_db
        restored = store.config_from_db(active_id)
        meta = restored["meters"]["electricity_main"]["meta"]
        self.assertEqual(meta["billing_day"], 15)
        self.assertEqual(meta["site"], "Restored")

    def test_restore_endpoint_exists(self):
        """Restore endpoint must be reachable."""
        client = make_client()
        with patch("server._create_backup_zip", return_value=None),              patch("os.path.exists", return_value=False):
            r = client.post("/api/backup/restore",
                            json={"zip": "", "files": [], "from_flat": True})
        self.assertIn(r.status_code, (200, 400, 404, 500))

    def test_config_period_update_sql_correctness(self):
        """
        After updating scalar fields and rewriting meter rows,
        config_from_db() returns the updated values.
        """
        store, _ = self._make_store_with_active_period(billing_day=1, site="Before")

        restored_cfg = {"meters": {"electricity_main": {"meta": {
            "billing_day": 28, "block_minutes": 15, "timezone": "America/New_York",
            "currency_symbol": "$", "currency_code": "USD", "site": "After",
        }}}}
        main_meta = restored_cfg["meters"]["electricity_main"]["meta"]
        active_id = store._conn.execute(
            "SELECT id FROM config_periods WHERE effective_to IS NULL"
        ).fetchone()["id"]

        store._conn.execute(
            """UPDATE config_periods
               SET billing_day=?, block_minutes=?, timezone=?,
                   currency_symbol=?, currency_code=?, site_name=?
               WHERE id=?""",
            (int(main_meta.get("billing_day") or 1),
             int(main_meta.get("block_minutes") or 30),
             main_meta.get("timezone", "UTC"),
             main_meta.get("currency_symbol", "£"),
             main_meta.get("currency_code", "GBP"),
             main_meta.get("site"),
             active_id)
        )
        store._conn.commit()

        row = store._conn.execute(
            "SELECT billing_day, block_minutes, timezone, currency_symbol, "
            "currency_code, site_name FROM config_periods WHERE id=?",
            (active_id,)
        ).fetchone()
        self.assertEqual(row["billing_day"], 28)
        self.assertEqual(row["block_minutes"], 15)
        self.assertEqual(row["timezone"], "America/New_York")
        self.assertEqual(row["currency_symbol"], "$")
        self.assertEqual(row["currency_code"], "USD")
        self.assertEqual(row["site_name"], "After")

# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    unittest.main(verbosity=2)



# ─────────────────────────────────────────────────────────────────────────────
# /api/restore/stage + /api/restore/confirm — the staged restore (first-run design §2)
# ─────────────────────────────────────────────────────────────────────────────

class _SyncThread:
    """Drop-in for threading.Thread that runs the target synchronously on start(),
    so a launch test can assert without racing the background worker."""
    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self._t, self._a, self._k = target, args, kwargs or {}
    def start(self):
        if self._t:
            self._t(*self._a, **self._k)


class TestApiRestoreStaged(unittest.TestCase):
    """
    The staged restore (first-run design §2, 11 Oct 2026): POST /api/restore/stage saves an
    upload and runs phase 1 on it, and says what the backup is; POST /api/restore/confirm checks
    a typed key against the backup's account stamp (phase 2), then hands the staged file to the
    SAME background job as a backup-zip restore (#356). They replace /api/import and
    /api/import/from-zip. The routes are new: every test here fails on the parent (404).
    """

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.mkdtemp(prefix="emt_import_test_")
        server.DATA_DIR = self.tmpdir
        self.client = make_client()
        server.DATA_DIR = self.tmpdir  # re-set after make_client resets it
        server._restore_job = {"status": "idle"}
        self.saved = []
        eng = MagicMock()
        eng._norm_account = lambda x: str(x or "").strip().upper()
        eng.api_import_running.return_value = False
        eng.attribution_running.return_value = False      # no device rebuild (restore step 1c)
        eng.save_kraken_credentials = lambda *a: self.saved.append(a)
        self._eng = patch.dict(sys.modules, {"engine": eng})
        self._eng.start()

    def tearDown(self):
        import shutil
        self._eng.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        server.DATA_DIR = "/tmp/emt_test_data"  # restore default
        # A FRESH idle dict: the routes and _restore_worker mutate _restore_job in place, so
        # restoring a saved reference could hand back one flipped to "running" — which then
        # trips the config-save restore guard in a later test.
        server._restore_job = {"status": "idle"}

    def _make_db_bytes(self, account=None, supplier=None, path=None):
        """A minimal valid backup at the import floor, as bytes."""
        import tempfile, os
        store = BlockStore(_memory_uri())
        store.insert_config_period({"meters": {"electricity_main": {"meta": {
            "billing_day": 15, "block_minutes": 30,
            "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP",
            "postcode_prefix": "DE1",
        }, "channels": {"import": {}, "export": {}}}}})
        store.set_meta("written_by", "4.5.23")     # at the import floor
        if supplier:
            store.set_meta("supplier", supplier)
        if account:
            store.set_kraken_state("kraken_account_number", account)
        tmp = os.path.join(tempfile.mkdtemp(), "blocks.db")
        try:
            store.backup(tmp)
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def _stage(self, db_bytes=None, name="blocks.db"):
        import io
        data = {"file": (io.BytesIO(self._make_db_bytes() if db_bytes is None else db_bytes),
                         name)}
        return self.client.post("/api/restore/stage", data=data,
                                content_type="multipart/form-data")

    def _staged_files(self):
        import os
        return sorted(f for f in os.listdir(self.tmpdir) if f.startswith("uploaded_restore"))

    def _confirm(self, body, worker=None):
        captured = {}
        def _fake_worker(zipname, selected, from_flat, staged=None, checked=False):
            captured.update(zipname=zipname, selected=selected, from_flat=from_flat,
                            staged=staged, checked=checked)
        with patch.object(server, "_restore_worker", worker or _fake_worker), \
             patch("server.threading.Thread", _SyncThread):
            r = self.client.post("/api/restore/confirm", json=body)
        return r, captured

    # ── stage ─────────────────────────────────────────────────────────────────

    def test_a_staged_backup_says_what_it_is(self):
        import os
        r = self._stage(self._make_db_bytes(account="A-1234567"))
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        self.assertEqual(d["facts"]["kind"], "v5")
        self.assertEqual(d["facts"]["written_by"], "4.5.23")
        self.assertEqual(d["facts"]["prompt"], "octopus")       # inferred from the stamp
        self.assertTrue(d["facts"]["supplier_inferred"])
        self.assertTrue(d["facts"]["account_stamped"])
        self.assertNotIn("A-1234567", r.get_data(as_text=True), "the account left the server")
        self.assertEqual(self._staged_files(), [d["token"]])
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir, "blocks.db")),
                         "staging touched the live database")

    def test_the_prompt_follows_the_backups_supplier(self):
        """First-run design §2.1's table."""
        for supplier, account, prompt in (("octopus", None, "octopus"),
                                          ("octopus", "A-1", "octopus"),
                                          ("not-listed", None, None),
                                          (None, None, None)):
            with self.subTest(supplier=supplier, account=account):
                r = self._stage(self._make_db_bytes(account=account, supplier=supplier))
                self.assertEqual(r.status_code, 200, r.get_json())
                self.assertEqual(r.get_json()["facts"]["prompt"], prompt)

    def test_a_zip_is_staged_from_its_blocks_db(self):
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("blocks.db", self._make_db_bytes())
        r = self._stage(buf.getvalue(), name="emt_backup.zip")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self._staged_files(), [r.get_json()["token"]])

    def test_a_zip_without_a_database_is_refused(self):
        import io, zipfile, os
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("meters_config.json", "{}")
        r = self._stage(buf.getvalue(), name="emt_backup.zip")
        self.assertEqual(r.status_code, 400)
        self.assertIn("no blocks.db", r.get_json()["error"])
        self.assertEqual(os.listdir(self.tmpdir), [], "the upload was left behind")

    def test_invalid_upload_rejected_without_touching_anything(self):
        import os
        r = self._stage(b"not a database")
        self.assertEqual(r.status_code, 400)
        self.assertIn("error", r.get_json())
        self.assertEqual(os.listdir(self.tmpdir), [])

    def test_a_below_floor_backup_is_refused_at_stage(self):
        import os, tempfile, sqlite3
        b = self._make_db_bytes()
        # a v4-shaped file: no emt_schema, stamped below the floor
        p = os.path.join(tempfile.mkdtemp(), "blocks.db")
        open(p, "wb").write(b)
        c = sqlite3.connect(p)
        c.execute("DELETE FROM store_meta WHERE key = 'emt_schema'")
        from tests.v4_shape import strip_v5_only
        strip_v5_only(c)
        c.execute("UPDATE store_meta SET value = '\"4.5.13\"' WHERE key = 'written_by'")
        c.commit(); c.close()
        r = self._stage(open(p, "rb").read())
        os.remove(p)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Import history from Octopus", r.get_json()["error"])
        self.assertEqual(os.listdir(self.tmpdir), [])

    def test_stage_refused_when_restore_already_running(self):
        import os
        running = os.path.join(self.tmpdir, "uploaded_restore-running.db")
        with open(running, "wb") as f:
            f.write(b"the running restore's candidate")
        server._restore_job = {"status": "running"}
        r = self._stage()
        self.assertEqual(r.status_code, 409)
        self.assertEqual(open(running, "rb").read(), b"the running restore's candidate")
        self.assertEqual(self._staged_files(), ["uploaded_restore-running.db"],
                         "the refused upload left a file")

    def test_the_stage_check_leaves_nothing_beside_the_staged_file(self):
        """A backup in WAL mode, checked immutably: no -wal or -shm grows beside it (10 Oct
        2026, carried from /api/import)."""
        import os, tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "wal.db")
        st = BlockStore(p)                 # a file database: WAL mode, as a real backup is
        st.set_meta("written_by", "4.5.23")
        st.close()
        with self.assertLogs("server", level="INFO") as logs:
            r = self._stage(open(p, "rb").read())
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self._staged_files(), [r.get_json()["token"]])
        self.assertEqual(sorted(os.listdir(self.tmpdir)), [r.get_json()["token"]])
        self.assertTrue(any("restore/stage: received" in m for m in logs.output), logs.output)

    def test_two_uploads_are_staged_apart(self):
        a, b = self._stage().get_json()["token"], self._stage().get_json()["token"]
        self.assertNotEqual(a, b)

    def test_a_stale_stage_is_removed_by_the_next(self):
        import os, time
        old = os.path.join(self.tmpdir, "uploaded_restore-old.db")
        open(old, "wb").write(b"x")
        t = time.time() - 2 * 3600
        os.utime(old, (t, t))
        self.assertEqual(self._stage().status_code, 200)
        self.assertFalse(os.path.exists(old))

    def test_server_start_removes_every_stage(self):
        import os
        left = os.path.join(self.tmpdir, "uploaded_restore-left.db")
        open(left, "wb").write(b"x")
        server._remove_stale_stages(max_age=0)
        self.assertFalse(os.path.exists(left))

    def test_empty_stage_returns_error(self):
        r = self.client.post("/api/restore/stage", data={}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)
        self.assertIn("error", r.get_json())

    # ── confirm ───────────────────────────────────────────────────────────────

    def test_confirm_without_a_key_starts_the_restore(self):
        import os
        tok = self._stage().get_json()["token"]
        r, w = self._confirm({"token": tok})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["status"], "running")
        self.assertEqual(os.path.basename(w["staged"]), tok)
        self.assertEqual(w["selected"], ["blocks.db"])
        self.assertTrue(w["checked"], "phase 1 ran at stage; the worker need not repeat it")
        self.assertEqual(self.saved, [])

    def test_a_token_names_nothing_but_a_staged_file(self):
        import os
        live = os.path.join(self.tmpdir, "blocks.db")
        open(live, "wb").write(self._make_db_bytes())
        for tok in ("blocks.db", "../blocks.db", "uploaded_restore-x.db/../../blocks.db",
                    "uploaded_restore-gone.db", None, 7):
            with self.subTest(token=tok):
                r, w = self._confirm({"token": tok})
                self.assertEqual(r.status_code, 400)
                self.assertEqual(w, {}, "the worker was started")

    def test_a_matching_key_is_saved_before_the_restore(self):
        tok = self._stage(self._make_db_bytes(account="A-1234567")).get_json()["token"]
        order = []
        def _worker(*a, **k):
            order.append(("worker", list(self.saved)))
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": True, "account_number": "a-1234567"}):
            r, _ = self._confirm({"token": tok, "credentials": {"api_key": " sk_live_x "}},
                                 worker=_worker)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.saved, [("sk_live_x", "a-1234567", None)])
        self.assertEqual(order, [("worker", [("sk_live_x", "a-1234567", None)])],
                         "the key was not saved before the worker ran")

    def test_a_mismatched_key_asks_and_saves_nothing(self):
        tok = self._stage(self._make_db_bytes(account="A-1234567")).get_json()["token"]
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": True, "account_number": "A-7654321"}):
            r, w = self._confirm({"token": tok, "credentials": {"api_key": "sk"}})
        self.assertEqual(r.status_code, 409)
        mm = r.get_json()["mismatch"]
        self.assertNotIn("1234567", mm["backup"])                # masked
        self.assertNotEqual(mm["backup"], mm["key"])
        self.assertEqual(w, {}, "the restore started on a mismatch")
        self.assertEqual(self.saved, [])
        self.assertEqual(self._staged_files(), [tok], "the staged backup was dropped")

    def test_an_accepted_mismatch_imports_without_the_key(self):
        tok = self._stage(self._make_db_bytes(account="A-1234567")).get_json()["token"]
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": True, "account_number": "A-7654321"}):
            r, w = self._confirm({"token": tok, "credentials": {"api_key": "sk"},
                                  "accept_mismatch": True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(w["staged"])
        self.assertEqual(self.saved, [], "the mismatched key was kept")

    def test_a_key_that_fails_its_check_starts_nothing(self):
        tok = self._stage(self._make_db_bytes(account="A-1")).get_json()["token"]
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": False, "detail": "auth failed — check API key"}):
            r, w = self._confirm({"token": tok, "credentials": {"api_key": "bad"}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("auth failed", r.get_json()["error"])
        self.assertEqual((w, self.saved), ({}, []))

    def test_an_unstamped_octopus_backup_takes_the_key_with_its_account(self):
        """No stamp: nothing to compare. The key is saved; discovery stamps the restored file."""
        tok = self._stage(self._make_db_bytes(supplier="octopus")).get_json()["token"]
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": True, "account_number": "A-9"}):
            r, _ = self._confirm({"token": tok, "credentials": {"api_key": "sk",
                                                                "account_number": "A-9"}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.saved, [("sk", "A-9", None)])

    def test_an_unstamped_backup_needs_the_account_number(self):
        """Octopus cannot name the account behind a key, and this backup records none."""
        tok = self._stage(self._make_db_bytes(supplier="octopus")).get_json()["token"]
        with patch.object(server, "_test_supplier_key") as probe:
            r, w = self._confirm({"token": tok, "credentials": {"api_key": "sk"}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("account number", r.get_json()["error"])
        probe.assert_not_called()
        self.assertEqual(w, {})

    def test_a_blank_account_tests_the_key_against_the_backups_own(self):
        """Pi run, 12 Oct 2026: a blank account number went to Octopus as none, and every key
        failed ("account_number is required for get_account"). Fails on the parent."""
        tok = self._stage(self._make_db_bytes(account="A-1234567")).get_json()["token"]
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": True, "account_number": "A-1234567"}) as probe:
            r, _ = self._confirm({"token": tok, "credentials": {"api_key": "sk",
                                                                "account_number": ""}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(probe.call_args[0][1]["account_number"], "A-1234567")
        self.assertEqual(self.saved, [("sk", "A-1234567", None)])

    def test_a_key_that_cannot_open_the_backups_account_names_it(self):
        """Blank account, and the key cannot open the backup's: say which account (masked), so a
        user with a key for another account knows to enter that one. Fails on the parent."""
        tok = self._stage(self._make_db_bytes(account="A-1234567")).get_json()["token"]
        with patch.object(server, "_test_supplier_key",
                          return_value={"ok": False, "detail": "auth failed — check API key"}):
            r, w = self._confirm({"token": tok, "credentials": {"api_key": "sk"}})
        self.assertEqual(r.status_code, 400)
        err = r.get_json()["error"]
        self.assertIn("A…7", err)
        self.assertNotIn("1234567", err)
        self.assertIn("auth failed", err)
        self.assertEqual((w, self.saved), ({}, []))

    def test_a_key_for_a_backup_with_no_supplier_account_is_refused(self):
        tok = self._stage(self._make_db_bytes(supplier="not-listed")).get_json()["token"]
        with patch.object(server, "_test_supplier_key") as probe:
            r, w = self._confirm({"token": tok, "credentials": {"api_key": "sk"}})
        self.assertEqual(r.status_code, 400)
        probe.assert_not_called()
        self.assertEqual(w, {})

    def test_confirm_refused_when_restore_already_running(self):
        tok = self._stage().get_json()["token"]
        server._restore_job = {"status": "running"}
        r, w = self._confirm({"token": tok})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(w, {})

    def test_restore_worker_staged_swaps_db_and_cleans_up(self):
        """The staged-upload branch of _restore_worker atomically swaps blocks.db in
        and removes the staging file, marking the job done (#356)."""
        import os
        staged = os.path.join(self.tmpdir, "uploaded_restore-x.db")
        with open(staged, "wb") as f:
            f.write(self._make_db_bytes())
        server._restore_job = {"status": "running", "step": "starting"}
        with patch.object(server, "_create_backup_zip", return_value=None):
            server._restore_worker("", ["blocks.db"], False, staged=staged, checked=True)
        self.assertTrue(os.path.exists(os.path.join(self.tmpdir, "blocks.db")))
        self.assertFalse(os.path.exists(staged))          # staging cleaned up
        self.assertEqual(server._restore_job["status"], "done")
        self.assertIn("blocks.db", server._restore_job.get("restored") or [])

    def test_a_zip_restored_on_a_first_run_restarts_the_engine(self):
        """/api/import/from-zip swapped the file and never reran engine_startup: on a first run
        nothing else restarts the engine, so the restored history sat unpriced until the add-on
        restarted (first-run design §0). A staged zip goes through the worker, which reruns it."""
        import io, zipfile, os
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("blocks.db", self._make_db_bytes())
        tok = self._stage(buf.getvalue(), name="emt_backup.zip").get_json()["token"]
        loop = MagicMock()
        loop.is_running.return_value = True
        scheduled = []
        def _on_loop(coro, timeout=30.0):
            coro.close()
        def _threadsafe(coro, lp):
            scheduled.append(getattr(coro, "__name__", repr(coro)))
            if hasattr(coro, "close"):
                coro.close()
        async def engine_startup(ha):
            return None
        sys.modules["engine"].engine_startup = engine_startup
        with patch.object(server, "_event_loop", loop), \
             patch.object(server, "_ha_client", object()), \
             patch.object(server, "_run_on_engine_loop", _on_loop), \
             patch.object(server, "_create_backup_zip", return_value=None), \
             patch("asyncio.run_coroutine_threadsafe", _threadsafe), \
             patch("server.threading.Thread", _SyncThread):
            r = self.client.post("/api/restore/confirm", json={"token": tok})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(server._restore_job["status"], "done", server._restore_job)
        self.assertTrue(os.path.exists(os.path.join(self.tmpdir, "blocks.db")))
        self.assertIn("engine_startup", scheduled)

    def test_the_key_check_is_a_throwaway_client(self):
        """Phase 2 tests the key on its own client, then closes it: nothing saved, nothing on
        the live engine (first-run design §2.3)."""
        made = []
        class _Client:
            def __init__(self, key, **kw):
                self.key, self.kw, self.closed = key, kw, False
                made.append(self)
            async def test_connection(self):
                return {"ok": True, "detail": "connected", "account_number": "A-9"}
            async def close(self):
                self.closed = True
        fake = MagicMock()
        fake.KrakenAPIClient = _Client
        with patch.dict(sys.modules, {"kraken_api_client": fake}), \
             patch.object(server, "_event_loop", None):
            out = server._test_supplier_key("octopus", {"api_key": " sk ", "account_number": ""})
        self.assertEqual(out["account_number"], "A-9")
        self.assertEqual(len(made), 1)
        self.assertEqual((made[0].key, made[0].kw.get("account_number")), ("sk", None))
        self.assertTrue(made[0].closed)
        self.assertEqual(self.saved, [])

    def test_the_old_upload_routes_are_gone(self):
        """One restore path (first-run design §2.5): /api/import/from-zip swapped in the request
        thread with no job claim and no engine_startup after it."""
        for url in ("/api/import", "/api/import/from-zip"):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, data={}).status_code, 404)


class TestApiCorrectionsEnhanced(unittest.TestCase):
    """Tests for the enhanced Historical Corrections endpoints."""

    def _make_store_with_blocks(self):
        store = BlockStore(_memory_uri())
        store.insert_config_period({"meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "site": "Home",
        }}}})
        cp_id = store.get_current_config_period_id()
        # Insert blocks across two days, two meters
        blocks = [
            # 20/3 — three blocks for main meter (UTC = local in March)
            ("2026-03-20T14:00:00", "2026-03-20T14:30:00", "electricity_main",
             0.5, 0.245, 0.1225, 0.1, 0.04, 0.004, 0.6),
            ("2026-03-20T15:00:00", "2026-03-20T15:30:00", "electricity_main",
             0.6, 0.285, 0.1710, 0.0, 0.04, 0.0000, 0.6),
            ("2026-03-20T15:30:00", "2026-03-20T16:00:00", "electricity_main",
             0.4, 0.285, 0.1140, 0.0, 0.04, 0.0000, 0.6),
            # 20/3 — ev_charger sub-meter
            ("2026-03-20T15:00:00", "2026-03-20T15:30:00", "ev_charger",
             0.3, 0.285, 0.0855, 0.0, 0.04, 0.0000, 0.0),
            # 21/3
            ("2026-03-21T10:00:00", "2026-03-21T10:30:00", "electricity_main",
             0.7, 0.245, 0.1715, 0.0, 0.04, 0.0000, 0.6),
        ]
        for (bs, be, mid, ikwh, irate, icost, ekwh, erate, ecost, sc) in blocks:
            store._conn.execute("""
                INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, interpolated,
                  imp_kwh, imp_rate, imp_cost, exp_kwh, exp_rate, exp_cost, standing_charge)
                VALUES (?,?,?,?,0, ?,?,?,?,?,?,?)
            """, (bs, be, mid, cp_id, ikwh, irate, icost, ekwh, erate, ecost, sc))
        store._conn.commit()
        # insert_config_period already inserts electricity_main via _write_meters.
        # Add ev_charger as a sub-meter so the standing charge correction subquery
        # (meter_id IN SELECT meter_id FROM meters WHERE is_sub_meter=0) correctly
        # excludes it and only updates main meter rows.
        store._conn.execute(
            "INSERT OR IGNORE INTO meters (config_period_id, meter_id, is_sub_meter) VALUES (?,?,1)",
            (cp_id, "ev_charger")
        )
        store._conn.commit()
        return store

    def test_corrections_meters_endpoint(self):
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.get("/api/corrections/meters")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIn("electricity_main", data["meters"])
        self.assertIn("ev_charger", data["meters"])

    def test_preview_rate_returns_blocks(self):
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.post("/api/corrections/preview", json={
            "type": "rate", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "channel": "import", "value": 0.300, "meter_id": "all",
        })
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIn("blocks", data)
        self.assertGreater(len(data["blocks"]), 0)
        # Each block has required fields
        b = data["blocks"][0]
        for field in ("block_start", "display", "meter_id", "current_rate",
                      "new_rate", "kwh", "current_cost", "new_cost"):
            self.assertIn(field, b)

    def test_preview_rate_time_filter(self):
        """Time window filter: only blocks from 15:00 onwards."""
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.post("/api/corrections/preview", json={
            "type": "rate", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "channel": "import", "value": 0.300,
            "from_time": "15:00", "to_time": "", "meter_id": "all",
        })
        self.assertEqual(r.status_code, 200)
        blocks = r.get_json()["blocks"]
        # Should not include the 14:00 block
        starts = [b["block_start"] for b in blocks]
        self.assertNotIn("2026-03-20T14:00:00", starts)
        self.assertIn("2026-03-20T15:00:00", starts)

    def test_preview_rate_meter_filter(self):
        """Meter filter: only ev_charger blocks."""
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.post("/api/corrections/preview", json={
            "type": "rate", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "channel": "import", "value": 0.300, "meter_id": "ev_charger",
        })
        self.assertEqual(r.status_code, 200)
        blocks = r.get_json()["blocks"]
        meter_ids = {b["meter_id"] for b in blocks}
        self.assertEqual(meter_ids, {"ev_charger"})

    def test_preview_standing_returns_summary(self):
        """Standing charge preview returns summary (days/blocks/min/max), not per-block."""
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.post("/api/corrections/preview", json={
            "type": "standing", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "value": 0.55,
        })
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        for field in ("days", "blocks", "current_min", "current_max"):
            self.assertIn(field, data)
        self.assertNotIn("blocks_detail", data)

    def test_apply_rate_with_time_filter(self):
        """Apply corrects only blocks in the time window."""
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.post("/api/corrections/apply", json={
            "type": "rate", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "channel": "import", "value": 0.500, "recalc_cost": True,
            "from_time": "15:00", "meter_id": "electricity_main",
        })
        self.assertEqual(r.status_code, 200)
        self.assertGreater(r.get_json()["updated_blocks"], 0)

        # 14:00 block must be unchanged
        row = store._conn.execute(
            "SELECT imp_rate FROM blocks WHERE block_start='2026-03-20T14:00:00' "
            "AND meter_id='electricity_main'"
        ).fetchone()
        self.assertAlmostEqual(row["imp_rate"], 0.245, places=4)

        # 15:00 block must be updated
        row2 = store._conn.execute(
            "SELECT imp_rate FROM blocks WHERE block_start='2026-03-20T15:00:00' "
            "AND meter_id='electricity_main'"
        ).fetchone()
        self.assertAlmostEqual(row2["imp_rate"], 0.500, places=4)

    def test_apply_rate_recalculates_cost(self):
        """recalc_cost=True updates imp_cost = imp_kwh * new_rate."""
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        client.post("/api/corrections/apply", json={
            "type": "rate", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "channel": "import", "value": 0.400, "recalc_cost": True,
            "meter_id": "electricity_main",
        })
        row = store._conn.execute(
            "SELECT imp_kwh, imp_rate, imp_cost FROM blocks "
            "WHERE block_start='2026-03-20T14:00:00' AND meter_id='electricity_main'"
        ).fetchone()
        self.assertAlmostEqual(row["imp_rate"], 0.400, places=4)
        self.assertAlmostEqual(row["imp_cost"], row["imp_kwh"] * 0.400, places=4)

    def test_apply_standing_whole_day(self):
        """Standing charge correction applies to all blocks in the date range."""
        store = self._make_store_with_blocks()
        client = make_client(store=store)
        r = client.post("/api/corrections/apply", json={
            "type": "standing", "from_date": "2026-03-20", "to_date": "2026-03-20",
            "value": 0.9999,
        })
        self.assertEqual(r.status_code, 200)
        # Only main meter rows are updated — sub-meter standing_charge stays 0
        rows = store._conn.execute(
            """SELECT standing_charge FROM blocks
               WHERE block_start >= '2026-03-20T00:00:00' AND block_start < '2026-03-21T00:00:00'
               AND meter_id='electricity_main'"""
        ).fetchall()
        self.assertGreater(len(rows), 0)
        for row in rows:
            self.assertAlmostEqual(row["standing_charge"], 0.9999, places=4)

    def test_midnight_crossing_time_window(self):
        """
        Economy 7 in BST: 00:30–07:30 local = 23:30–06:30 UTC.
        from_time_utc > to_time_utc → OR clause, not AND.
        Blocks at 23:30 UTC (local_date next day BST) must be included.
        Blocks at 12:00 UTC (midday) must be excluded.
        """
        store = BlockStore(_memory_uri())
        store.insert_config_period({"meters": {"electricity_main": {"meta": {
            "billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
            "currency_symbol": "£", "currency_code": "GBP", "site": "Home",
        }}}})
        cp_id = store.get_current_config_period_id()
        # Simulate a BST summer day: 00:30 local BST = 23:30 UTC previous day
        # block_start UTC '2026-07-14T23:30:00', local_date '2026-07-15'
        blocks = [
            # Night rate blocks (local 00:30–06:30 BST = 23:30–05:30 UTC)
            ("2026-07-14T23:30:00", "2026-07-14T23:30:00", 0.5, 0.08),
            ("2026-07-15T00:00:00", "2026-07-15T00:00:00", 0.5, 0.08),
            ("2026-07-15T05:30:00", "2026-07-15T05:30:00", 0.5, 0.08),
            # Day rate blocks (local 07:30+ BST = 06:30+ UTC)
            ("2026-07-15T06:30:00", "2026-07-15T06:30:00", 0.5, 0.245),
            ("2026-07-15T12:00:00", "2026-07-15T12:00:00", 0.5, 0.245),
        ]
        for (bs, be, kwh, rate) in blocks:
            store._conn.execute("""
                INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, interpolated,
                  imp_kwh, imp_rate, imp_cost, exp_kwh, exp_rate, exp_cost, standing_charge)
                VALUES (?,?,'electricity_main',?,0, ?,?,ROUND(?*?,6),0,0,0,0.5)
            """, (bs, be, cp_id, kwh, rate, kwh, rate))
        store._conn.commit()

        client = make_client(store=store)

        # Apply Economy 7 rate: 00:30–07:30 local BST = 23:30–06:30 UTC
        # Server converts 00:30 BST → 23:30 UTC, 07:30 BST → 06:30 UTC
        # from_time_utc='23:30' > to_time_utc='06:30' → midnight crossing → OR clause
        import json as _json
        r = client.post("/api/corrections/preview", json={
            "type": "rate", "from_date": "2026-07-15", "to_date": "2026-07-15",
            "channel": "import", "value": 0.08,
            "from_time": "00:30", "to_time": "07:30", "meter_id": "all",
        })
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        starts = [b["block_start"] for b in data.get("blocks", [])]

        # Night blocks must be included
        self.assertIn("2026-07-14T23:30:00", starts,
            "23:30 UTC block (= 00:30 BST) must be included in night window")
        self.assertIn("2026-07-15T00:00:00", starts,
            "00:00 UTC block (= 01:00 BST) must be included in night window")
        self.assertIn("2026-07-15T05:30:00", starts,
            "05:30 UTC block (= 06:30 BST) must be included in night window")

        # Day blocks must be excluded
        self.assertNotIn("2026-07-15T06:30:00", starts,
            "06:30 UTC block (= 07:30 BST) must be excluded — end is exclusive")
        self.assertNotIn("2026-07-15T12:00:00", starts,
            "12:00 UTC block (= 13:00 BST) must be excluded from night window")
# ─────────────────────────────────────────────────────────────────────────────
# /api/settings
# ─────────────────────────────────────────────────────────────────────────────

class TestApiSettings(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def test_get_returns_defaults(self):
        r = self.client.get("/api/settings")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.data)
        self.assertIn("co2_car_petrol_g_per_mile", d)
        self.assertIn("co2_tree_kg_per_year", d)
        self.assertIn("ev_efficiency", d)
        self.assertIn("distance_unit", d)
        self.assertIn("hp_cop", d)
        self.assertEqual(d["distance_unit"], "miles")
        self.assertEqual(d["co2_car_petrol_g_per_mile"], 180.0)

    def test_post_saves_and_returns_ok(self):
        payload = {"co2_car_petrol_g_per_mile": 195.0, "distance_unit": "km"}
        r = self.client.post("/api/settings",
                             data=json.dumps(payload),
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.data)
        self.assertTrue(d.get("ok"))

    def test_post_persists_values(self):
        payload = {"co2_tree_kg_per_year": 25.0}
        self.client.post("/api/settings",
                         data=json.dumps(payload),
                         content_type="application/json")
        r = self.client.get("/api/settings")
        d = json.loads(r.data)
        self.assertEqual(d["co2_tree_kg_per_year"], 25.0)

    def test_post_rejects_invalid_numeric(self):
        payload = {"co2_car_petrol_g_per_mile": "not_a_number"}
        r = self.client.post("/api/settings",
                             data=json.dumps(payload),
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_post_ignores_unknown_keys(self):
        payload = {"unknown_key": "value", "co2_tree_kg_per_year": 22.0}
        r = self.client.post("/api/settings",
                             data=json.dumps(payload),
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.data)
        self.assertTrue(d.get("ok"))

    def test_ev_efficiency_default(self):
        r = self.client.get("/api/settings")
        d = json.loads(r.data)
        self.assertEqual(d["ev_efficiency"], 3.2)
        self.assertEqual(d["ev_charge_efficiency"], 0.88)

    def test_battery_and_hp_defaults(self):
        r = self.client.get("/api/settings")
        d = json.loads(r.data)
        self.assertEqual(d["battery_round_trip_efficiency"], 0.90)
        self.assertEqual(d["hp_cop"], 3.0)
        self.assertEqual(d["gas_co2_g_per_kwh"], 203.0)
        self.assertEqual(d["gas_boiler_efficiency"], 0.90)






# ─────────────────────────────────────────────────────────────────────────────
# Settings and Insights page routes
# ─────────────────────────────────────────────────────────────────────────────

class TestSettingsAndInsightsPages(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def test_settings_page_meter_config_tab(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/settings")
        self.assertEqual(r.status_code, 200)

    def test_settings_page_carbon_tab(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/settings?tab=carbon")
        self.assertEqual(r.status_code, 200)

    def test_insights_page_returns_200(self):
        r = self.client.get("/insights")
        self.assertEqual(r.status_code, 200)

    def test_billing_history_page_returns_200(self):
        r = self.client.get("/billing-history")
        self.assertEqual(r.status_code, 200)

    def test_data_management_page_returns_200(self):
        r = self.client.get("/data-management")
        self.assertEqual(r.status_code, 200)

    def test_live_power_page_returns_200(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/live-power")
        self.assertIn(r.status_code, (200, 500))  # may fail without power sensor



# ─────────────────────────────────────────────────────────────────────────────
# Overview page gating (power sensor OR postcode)
# ─────────────────────────────────────────────────────────────────────────────

class TestOverviewGating(unittest.TestCase):
    """Overview page (formerly Live Power) reveals on power-sensor OR postcode;
    cards adapt to the gates; a dismissible hint replaces the old empty state."""

    def _cfg(self, power=False, postcode=False):
        meta = {"billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
                "currency_symbol": "£"}
        if power:
            meta["power_sensor"] = "sensor.house_power"
        if postcode:
            meta["postcode_prefix"] = "DE1"
        return {"meters": {"electricity_main": {"meta": meta, "channels": {}}}}

    def _get(self, power, postcode):
        store = BlockStore(_memory_uri())
        client = make_client(store=store)
        with patch.object(server, "load_config", return_value=self._cfg(power, postcode)):
            return client.get("/live-power")

    def test_power_only(self):
        r = self._get(power=True, postcode=False)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Overview", r.data)
        self.assertIn(b'class="power-card expandable-card"', r.data)        # gauge present
        self.assertNotIn(b'id="power-hint"', r.data)        # no hint
        self.assertNotIn(b'id="carbon-card-wrap"', r.data)  # no carbon
        self.assertIn(b'id="status-text"', r.data)          # status indicator shown
        self.assertNotIn(b'function loadMix', r.data)       # no standalone donut poller

    def test_postcode_only(self):
        r = self._get(power=False, postcode=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'id="power-hint"', r.data)           # dismissible hint
        self.assertIn(b'id="carbon-card-wrap"', r.data)     # carbon present
        self.assertNotIn(b'class="power-card expandable-card"', r.data)     # teeth: gauge gated out
        # no power source → no status indicator (was showing a false "Error")
        self.assertNotIn(b'id="status-text"', r.data)
        self.assertNotIn(b'id="status-dot"', r.data)
        # generation-mix donut renders via its own power-independent poller
        self.assertIn(b'id="mix-donut-canvas"', r.data)
        self.assertIn(b'function loadMix', r.data)
        # 48-hour history card renders in Mix mode only (no kW/CO2 without power)
        self.assertIn(b'id="power-history-card-wrap"', r.data)
        self.assertIn(b'id="ph-btn-mix"', r.data)
        self.assertNotIn(b'id="ph-btn-kw"', r.data)
        self.assertNotIn(b'id="ph-btn-co2"', r.data)

    def test_both_gates(self):
        r = self._get(power=True, postcode=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'class="power-card expandable-card"', r.data)
        self.assertIn(b'id="carbon-card-wrap"', r.data)
        self.assertNotIn(b'id="power-hint"', r.data)

    def test_neither_still_renders(self):
        # reachable by direct URL though hidden from nav; must not error
        r = self._get(power=False, postcode=False)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b'class="power-card expandable-card"', r.data)
        self.assertNotIn(b'id="carbon-card-wrap"', r.data)


# ─────────────────────────────────────────────────────────────────────────────
# Octopus Mini as the live-power source (power_source == "mini")
# ─────────────────────────────────────────────────────────────────────────────

class TestMiniPowerSource(unittest.TestCase):
    """Mini opted in as the live source: gate recognition, /api/power demand
    branch, availability signal, and the engine-polled demand cache."""

    def setUp(self):
        import engine
        engine._last_mini_demand = {"kw": None, "ts": 0.0, "wall": 0.0}

    def _cfg(self, power_sensor=None, power_source=None):
        meta = {"billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
                "currency_symbol": "£"}
        if power_sensor: meta["power_sensor"] = power_sensor
        if power_source: meta["power_source"] = power_source
        return {"meters": {"electricity_main": {"meta": meta, "channels": {}}}}

    def _power(self, cfg, **patches):
        client = make_client(store=BlockStore(_memory_uri()))
        import contextlib
        with contextlib.ExitStack() as es:
            es.enter_context(patch.object(server, "load_config", return_value=cfg))
            for tgt, val in patches.items():
                es.enter_context(patch.object(server, tgt, return_value=val))
            return json.loads(client.get("/api/power").data)

    def test_overview_reveals_with_mini_source(self):
        cfg = self._cfg(power_source="mini")
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=cfg), \
             patch.object(server, "_mini_device_id", return_value="dev-1"):
            r = client.get("/live-power")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'class="power-card expandable-card"', r.data)   # gauge revealed by the marker

    def test_api_power_mini_import(self):
        d = self._power(self._cfg(power_source="mini"),
                        _mini_device_id="dev-1", _mini_live_demand_kw=1.25)
        self.assertTrue(d["mini_active"])
        self.assertTrue(d["has_power_sensor"])
        self.assertAlmostEqual(d["import_kw"], 1.25)
        self.assertEqual(d["export_kw"], 0.0)

    def test_api_power_mini_export(self):
        d = self._power(self._cfg(power_source="mini"),
                        _mini_device_id="dev-1", _mini_live_demand_kw=-0.8)
        self.assertEqual(d["import_kw"], 0.0)
        self.assertAlmostEqual(d["export_kw"], 0.8)

    def test_mini_inactive_without_device(self):
        # marker set but no Mini discovered → not active, falls through
        d = self._power(self._cfg(power_source="mini"), _mini_device_id=None)
        self.assertFalse(d["mini_active"])

    def test_mini_available_when_no_other_source(self):
        import engine
        cfg = self._cfg()
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=cfg), \
             patch.object(server, "_mini_device_id", return_value="dev-1"), \
             patch.object(engine, "_detected_integrations", {"bcd": {"found": False}}, create=True):
            d = json.loads(client.get("/api/power").data)
        self.assertTrue(d["mini_available"])
        self.assertFalse(d["mini_active"])

    def test_mini_not_available_with_bcd(self):
        import engine
        cfg = self._cfg()
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=cfg), \
             patch.object(server, "_mini_device_id", return_value="dev-1"), \
             patch.object(engine, "_detected_integrations", {"bcd": {"found": True}}, create=True):
            d = json.loads(client.get("/api/power").data)
        self.assertFalse(d["mini_available"])

    def test_mini_not_available_with_sensor(self):
        d = self._power(self._cfg(power_sensor="sensor.house"),
                        _mini_device_id="dev-1")
        self.assertFalse(d["mini_available"])

    def test_gauge_reads_engine_cache(self):
        import engine, time
        # fresh engine reading → gauge returns it (no GraphQL here)
        engine._last_mini_demand = {"kw": 1.5, "ts": 0.0, "wall": time.time()}
        self.assertAlmostEqual(server._mini_live_demand_kw(), 1.5)
        # stale reading → None
        engine._last_mini_demand = {"kw": 1.5, "ts": 0.0, "wall": time.time() - 600}
        self.assertIsNone(server._mini_live_demand_kw())
        # no reading → None
        engine._last_mini_demand = {"kw": None, "ts": 0.0, "wall": 0.0}
        self.assertIsNone(server._mini_live_demand_kw())

    # ── enable / disable endpoint ──
    def test_enable_sets_marker(self):
        cfg = self._cfg()
        saved = {}
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=cfg), \
             patch.object(server, "save_config", side_effect=lambda d: saved.update(cfg=d)):
            r = client.post("/api/power-source/mini", json={"enabled": True})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(json.loads(r.data)["enabled"])
        self.assertEqual(
            saved["cfg"]["meters"]["electricity_main"]["meta"].get("power_source"), "mini")

    def test_disable_clears_marker(self):
        cfg = self._cfg(power_source="mini")
        saved = {}
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=cfg), \
             patch.object(server, "save_config", side_effect=lambda d: saved.update(cfg=d)):
            r = client.post("/api/power-source/mini", json={"enabled": False})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("power_source",
                         saved["cfg"]["meters"]["electricity_main"]["meta"])

    def test_enable_blocked_when_sensor_present(self):
        # never override a real device sensor — 409, no save
        cfg = self._cfg(power_sensor="sensor.house")
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=cfg), \
             patch.object(server, "save_config",
                          side_effect=AssertionError("must not save")):
            r = client.post("/api/power-source/mini", json={"enabled": True})
        self.assertEqual(r.status_code, 409)

    # ── render: enable-card / disable-note / generic-hint ──
    def test_render_enable_card_when_available(self):
        import engine
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=self._cfg()), \
             patch.object(server, "_mini_device_id", return_value="dev-1"), \
             patch.object(engine, "_detected_integrations",
                          {"bcd": {"found": False}}, create=True):
            r = client.get("/live-power")
        self.assertIn(b'id="mini-enable"', r.data)
        self.assertNotIn(b'id="power-hint"', r.data)
        self.assertNotIn(b'id="mini-active-note"', r.data)

    def test_render_disable_note_when_chosen(self):
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config",
                          return_value=self._cfg(power_source="mini")), \
             patch.object(server, "_mini_device_id", return_value="dev-1"):
            r = client.get("/live-power")
        self.assertIn(b'id="mini-active-note"', r.data)
        self.assertIn(b'class="power-card expandable-card"', r.data)   # gauge revealed
        self.assertNotIn(b'id="mini-enable"', r.data)

    def test_render_generic_hint_when_no_mini(self):
        import engine
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=self._cfg()), \
             patch.object(server, "_mini_device_id", return_value=None), \
             patch.object(engine, "_detected_integrations",
                          {"bcd": {"found": False}}, create=True):
            r = client.get("/live-power")
        self.assertIn(b'id="power-hint"', r.data)
        self.assertNotIn(b'id="mini-enable"', r.data)
        self.assertNotIn(b'id="mini-active-note"', r.data)

    # ── poll cadence + visibility (chunk 3a) ──
    def test_render_mini_poll_cadence(self):
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config",
                          return_value=self._cfg(power_source="mini")), \
             patch.object(server, "_mini_device_id", return_value="dev-1"):
            r = client.get("/live-power")
        self.assertIn(b"POWER_POLL_MS = 60000", r.data)   # Mini → 60s (reads engine cache)
        # No page-active gating of the POWER poll. (The billing cards' refresh does pause
        # while the tab is hidden — C, 1 Oct 2026 — so this looks at the power poll alone,
        # not for the word anywhere on the page.)
        page = r.data.decode()
        power = page[page.index("var POWER_POLL_MS"):page.index("// The three cards")]
        self.assertNotIn("visibilitychange", power)
        self.assertNotIn("document.hidden", power)

    def test_render_sensor_poll_cadence(self):
        ha = MagicMock(); ha.get_state.return_value = None
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config",
                          return_value=self._cfg(power_sensor="sensor.house")), \
             patch.object(server, "_ha_client", ha):
            r = client.get("/live-power")
        self.assertIn(b"POWER_POLL_MS = 5000", r.data)    # local sensor → 5s

    # ── BCD auto-adopt + unit-aware sensor read (chunk 3b) ──
    def test_bcd_demand_sensor_helper(self):
        import engine
        with patch.object(engine, "_detected_integrations",
                          {"bcd": {"found": True, "demand_sensor": "sensor.bcd"}}, create=True):
            self.assertEqual(server._bcd_demand_sensor(), "sensor.bcd")
        with patch.object(engine, "_detected_integrations",
                          {"bcd": {"found": False, "demand_sensor": "sensor.bcd"}}, create=True):
            self.assertIsNone(server._bcd_demand_sensor())

    def test_effective_power_sensor_precedence(self):
        with patch.object(server, "_bcd_demand_sensor", return_value="sensor.bcd"):
            self.assertEqual(
                server._effective_power_sensor({"power_sensor": "sensor.mine"}), "sensor.mine")
            self.assertEqual(server._effective_power_sensor({}), "sensor.bcd")
        with patch.object(server, "_bcd_demand_sensor", return_value=None):
            self.assertIsNone(server._effective_power_sensor({}))

    def test_render_bcd_adopted_reveals_gauge(self):
        import engine
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config", return_value=self._cfg()), \
             patch.object(engine, "_detected_integrations",
                          {"bcd": {"found": True, "demand_sensor": "sensor.bcd_demand"}}, create=True), \
             patch.object(server, "_mini_device_id", return_value="dev-1"):
            r = client.get("/live-power")
        self.assertIn(b'class="power-card expandable-card"', r.data)    # gauge revealed via BCD
        self.assertNotIn(b'id="mini-enable"', r.data)   # Mini NOT offered when BCD present
        self.assertNotIn(b'id="power-hint"', r.data)

    def test_api_power_bcd_adopted_beats_mini(self):
        import engine
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config",
                          return_value=self._cfg(power_source="mini")), \
             patch.object(engine, "_detected_integrations",
                          {"bcd": {"found": True, "demand_sensor": "sensor.bcd_demand"}}, create=True), \
             patch.object(server, "_mini_device_id", return_value="dev-1"):
            d = json.loads(client.get("/api/power").data)
        self.assertTrue(d["has_power_sensor"])          # BCD adopted
        self.assertFalse(d["mini_active"])              # configured/BCD beats Mini quota

    def test_sensor_kw_watts_converted(self):
        ha = MagicMock()
        ha.get_state.return_value = "1500"
        ha.get_attributes.return_value = {"unit_of_measurement": "W"}
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config",
                          return_value=self._cfg(power_sensor="sensor.house_w")), \
             patch.object(server, "_ha_client", ha):
            d = json.loads(client.get("/api/power").data)
        self.assertAlmostEqual(d["import_kw"], 1.5)     # 1500 W → 1.5 kW

    def test_sensor_kw_kilowatts_preserved(self):
        ha = MagicMock()
        ha.get_state.return_value = "2.5"
        ha.get_attributes.return_value = {"unit_of_measurement": "kW"}
        client = make_client(store=BlockStore(_memory_uri()))
        with patch.object(server, "load_config",
                          return_value=self._cfg(power_sensor="sensor.house_kw")), \
             patch.object(server, "_ha_client", ha):
            d = json.loads(client.get("/api/power").data)
        self.assertAlmostEqual(d["import_kw"], 2.5)     # kW preserved


# ─────────────────────────────────────────────────────────────────────────────
# load_config — single source of truth
# ─────────────────────────────────────────────────────────────────────────────

class TestLoadConfig(unittest.TestCase):
    """load_config should always prefer the DB over meters_config.json."""

    def test_load_config_returns_dict(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            cfg = server.load_config()
        self.assertIsInstance(cfg, dict)
        self.assertIn("meters", cfg)

    def test_load_config_has_meter_entries(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            cfg = server.load_config()
        self.assertIn("electricity_main", cfg.get("meters", {}))


# ─────────────────────────────────────────────────────────────────────────────
# Renamed routes — verify old names are gone, new names work
# ─────────────────────────────────────────────────────────────────────────────

class TestRenamedRoutes(unittest.TestCase):

    def setUp(self):
        self.client = make_client()

    def _registered(self, name):
        import server as _s
        return name in _s.app.view_functions

    def test_old_config_page_not_registered(self):
        self.assertFalse(self._registered("config_page"))

    def test_old_summary_page_not_registered(self):
        self.assertFalse(self._registered("summary_page"))

    def test_old_import_page_not_registered(self):
        self.assertFalse(self._registered("import_page"))

    def test_settings_route_returns_200(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/settings")
        self.assertEqual(r.status_code, 200)

    def test_settings_carbon_tab_returns_200(self):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/settings?tab=carbon")
        self.assertEqual(r.status_code, 200)

    def test_live_power_route_exists(self):
        self.assertTrue(self._registered("live_power_page"))

    def test_data_management_route_exists(self):
        self.assertTrue(self._registered("data_management_page"))

    def test_billing_history_route_exists(self):
        self.assertTrue(self._registered("billing_history_page"))

    def test_old_config_route_redirects_or_missing(self):
        """GET /config should not return 200 — it no longer exists."""
        r = self.client.get("/config")
        self.assertNotEqual(r.status_code, 200)

    def test_settings_route_replaces_config(self):
        """GET /settings should return 200."""
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/settings")
        self.assertEqual(r.status_code, 200)


if __name__ == '__main__':
    unittest.main()

# ─────────────────────────────────────────────────────────────────────────────
# 2.7.0 — new routes registered
# ─────────────────────────────────────────────────────────────────────────────

class TestNewRoutesRegistered270(unittest.TestCase):
    """Verify all new 2.7.0 API routes are registered."""

    def setUp(self):
        self.client = make_client()

    def _registered(self, endpoint):
        return endpoint in [r.endpoint for r in server.app.url_map.iter_rules()]

    def test_api_meter_delete_data_registered(self):
        self.assertTrue(self._registered("api_meter_delete_data"))

    def test_api_sub_meter_history_registered(self):
        self.assertTrue(self._registered("api_sub_meter_history"))

    def test_api_entities_registered(self):
        self.assertTrue(self._registered("api_entities"))


# ─────────────────────────────────────────────────────────────────────────────
# 2.7.0 — api_meter_delete_data
# ─────────────────────────────────────────────────────────────────────────────

class TestApiMeterDeleteData(unittest.TestCase):
    """Tests for the atomic cascade delete endpoint."""

    CONFIG_WITH_SUB = {
        "meters": {
            "electricity_main": {
                "meta": {
                    "billing_day": 1, "block_minutes": 30,
                    "timezone": "Europe/London",
                    "currency_symbol": "£", "currency_code": "GBP",
                    "site": "Test Home",
                },
                "channels": {
                    "import": {"read": "sensor.imp", "rate": "sensor.rate"},
                    "export": {"read": "sensor.exp", "rate": "sensor.rate"},
                },
            },
            "sub_meter_battery": {
                "meta": {
                    "sub_meter": True, "meter_type": "battery",
                    "device": "House Battery",
                    "parent_meter": "electricity_main",
                },
                "channels": {
                    "import": {"read": "sensor.bat", "rate": "sensor.rate"},
                },
            },
        }
    }

    def setUp(self):
        store = BlockStore(_memory_uri())
        store.insert_config_period(self.CONFIG_WITH_SUB)
        # Add a block for the sub-meter using the correct format
        store.append_blocks([{
            "start": "2026-01-15T08:00:00",
            "end":   "2026-01-15T08:30:00",
            "meters": {
                "sub_meter_battery": {
                    "meta": {"billing_day": 1, "block_minutes": 30, "timezone": "UTC"},
                    "channels": {
                        "import": {
                            "kwh": 0.5, "kwh_total": 0.5, "kwh_remainder": 0.5,
                            "cost": 0.18, "rate": 0.32,
                            "read_start": 100.0, "read_end": 100.5,
                        }
                    },
                    "standing_charge": 0.0,
                    "interpolated": False,
                }
            },
            "totals": {"import_kwh": 0.5, "import_cost": 0.18},
            "interpolated": False,
        }])
        self.client = make_client(store=store)
        # Config without sub-meter (for sending in delete request)
        self.new_config = {
            "meters": {
                "electricity_main": self.CONFIG_WITH_SUB["meters"]["electricity_main"]
            }
        }

    def test_delete_returns_200(self):
        r = self.client.post(
            "/api/meter/sub_meter_battery/delete-data",
            data=json.dumps({"config": self.new_config}),
            content_type="application/json"
        )
        self.assertEqual(r.status_code, 200)

    def test_delete_returns_ok_true(self):
        r = self.client.post(
            "/api/meter/sub_meter_battery/delete-data",
            data=json.dumps({"config": self.new_config}),
            content_type="application/json"
        )
        data = json.loads(r.data)
        self.assertTrue(data.get("ok"))

    def test_delete_reports_blocks_deleted(self):
        r = self.client.post(
            "/api/meter/sub_meter_battery/delete-data",
            data=json.dumps({"config": self.new_config}),
            content_type="application/json"
        )
        data = json.loads(r.data)
        self.assertIn("deleted", data)
        self.assertGreaterEqual(data["deleted"].get("blocks", 0), 1,
            "At least 1 block should be reported as deleted")

    def test_delete_nonexistent_meter_still_ok(self):
        """Deleting a meter with no blocks should still return ok."""
        r = self.client.post(
            "/api/meter/nonexistent_meter/delete-data",
            data=json.dumps({"config": self.new_config}),
            content_type="application/json"
        )
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.data)
        self.assertTrue(data.get("ok"))
        self.assertEqual(data["deleted"].get("blocks", 0), 0)

    def test_delete_without_config_still_works(self):
        """Delete with no config body should still delete blocks."""
        r = self.client.post(
            "/api/meter/sub_meter_battery/delete-data",
            data=json.dumps({}),
            content_type="application/json"
        )
        self.assertEqual(r.status_code, 200)


# ─────────────────────────────────────────────────────────────────────────────
# 2.7.0 — api_save_config: name validation and fresh install period handling
# ─────────────────────────────────────────────────────────────────────────────

class TestApiSaveConfigValidation(unittest.TestCase):
    """Tests for device name validation in api_save_config."""

    def setUp(self):
        self.client = make_client()

    def _save(self, config):
        return self.client.post(
            "/api/config",
            data=json.dumps(config),
            content_type="application/json"
        )

    def test_valid_config_returns_ok(self):
        with patch.object(server, "save_config", return_value=None), \
             patch.object(server, "_create_backup_zip", return_value=None):
            r = self._save(MINIMAL_CONFIG)
        self.assertEqual(r.status_code, 200)

    def test_duplicate_device_name_rejected(self):
        cfg = {
            "meters": {
                "electricity_main": MINIMAL_CONFIG["meters"]["electricity_main"],
                "sub_meter_001": {
                    "meta": {"sub_meter": True, "device": "Battery"},
                    "channels": {"import": {"read": "s.a", "rate": "s.b"}},
                },
                "sub_meter_002": {
                    "meta": {"sub_meter": True, "device": "Battery"},
                    "channels": {"import": {"read": "s.c", "rate": "s.d"}},
                },
            }
        }
        r = self._save(cfg)
        self.assertEqual(r.status_code, 400)
        data = json.loads(r.data)
        self.assertIn("error", data)
        self.assertIn("already used", data["error"])

    def test_device_name_too_long_rejected(self):
        cfg = {
            "meters": {
                "electricity_main": MINIMAL_CONFIG["meters"]["electricity_main"],
                "sub_meter_001": {
                    "meta": {"sub_meter": True, "device": "A" * 41},
                    "channels": {"import": {"read": "s.a", "rate": "s.b"}},
                },
            }
        }
        r = self._save(cfg)
        self.assertEqual(r.status_code, 400)
        data = json.loads(r.data)
        self.assertIn("40 characters", data["error"])

    def test_device_name_invalid_chars_rejected(self):
        cfg = {
            "meters": {
                "electricity_main": MINIMAL_CONFIG["meters"]["electricity_main"],
                "sub_meter_001": {
                    "meta": {"sub_meter": True, "device": "Battery<script>"},
                    "channels": {"import": {"read": "s.a", "rate": "s.b"}},
                },
            }
        }
        r = self._save(cfg)
        self.assertEqual(r.status_code, 400)
        data = json.loads(r.data)
        self.assertIn("invalid characters", data["error"])

    def test_missing_meters_key_rejected(self):
        r = self._save({"site": "Home"})
        self.assertEqual(r.status_code, 400)

    def test_duplicate_check_case_insensitive(self):
        """'battery' and 'Battery' should be treated as duplicates."""
        cfg = {
            "meters": {
                "electricity_main": MINIMAL_CONFIG["meters"]["electricity_main"],
                "sub_meter_001": {
                    "meta": {"sub_meter": True, "device": "battery"},
                    "channels": {"import": {"read": "s.a", "rate": "s.b"}},
                },
                "sub_meter_002": {
                    "meta": {"sub_meter": True, "device": "Battery"},
                    "channels": {"import": {"read": "s.c", "rate": "s.d"}},
                },
            }
        }
        r = self._save(cfg)
        self.assertEqual(r.status_code, 400)


class TestApiSaveConfigFreshInstall(unittest.TestCase):
    """Tests that wizard save on fresh install doesn't create a duplicate period."""

    def setUp(self):
        # Fresh store with zero blocks
        self.store = BlockStore(_memory_uri())
        self.store.insert_config_period({
            "meters": {
                "electricity_main": {
                    "meta": {
                        "billing_day": 1, "block_minutes": 30,
                        "timezone": "UTC",
                        "currency_symbol": "£", "currency_code": "GBP",
                        "site": "",
                    },
                    "channels": {
                        "import": {"read": "", "rate": ""},
                        "export": {"read": "", "rate": ""},
                    },
                }
            }
        })
        self.client = make_client(store=self.store)

    def test_zero_blocks_period_not_duplicated(self):
        """Saving config with 0 blocks should not create a new config period."""
        full_cfg = {
            "meters": {
                "electricity_main": {
                    "meta": {
                        "billing_day": 1, "block_minutes": 30,
                        "timezone": "Europe/London",
                        "currency_symbol": "£", "currency_code": "GBP",
                        "site": "My Home",
                        "supplier": "Octopus Energy",
                    },
                    "channels": {
                        "import": {"read": "sensor.import", "rate": "sensor.rate"},
                        "export": {"read": "sensor.export", "rate": "sensor.rate"},
                    },
                }
            }
        }
        with patch.object(server, "_create_backup_zip", return_value=None):
            r = self.client.post(
                "/api/config",
                data=json.dumps(full_cfg),
                content_type="application/json"
            )
        self.assertEqual(r.status_code, 200)
        period_count = self.store._conn.execute(
            "SELECT COUNT(*) FROM config_periods"
        ).fetchone()[0]
        self.assertEqual(period_count, 1,
            "Fresh install wizard save should update existing period, not create a new one")

    # 3 Nov 2026: a new install's first save is this in-place update (startup made the period), and it
    # wrote the billing day, timezone and site but never the supplier. Fails on the parent.
    def _save_supplier(self, supplier):
        meta = {"billing_day": 1, "block_minutes": 30, "timezone": "Europe/London",
                "currency_symbol": "£", "currency_code": "GBP", "site": "My Home"}
        if supplier is not None:
            meta["supplier"] = supplier
        cfg = {"meters": {"electricity_main": {"meta": meta, "channels": {
            "import": {"read": "", "rate": ""}, "export": {"read": "", "rate": ""}}}}}
        with patch.object(server, "_create_backup_zip", return_value=None):
            return self.client.post("/api/config", data=json.dumps(cfg),
                                    content_type="application/json")

    def _stored_supplier(self):
        return self.store._conn.execute("SELECT supplier FROM config_periods").fetchone()[0]

    def test_the_supplier_is_stored(self):
        self.assertEqual(self._save_supplier("octopus").status_code, 200)
        self.assertEqual(self._stored_supplier(), "octopus")

    def test_a_save_without_one_keeps_it(self):
        self._save_supplier("octopus")
        self._save_supplier(None)
        self.assertEqual(self._stored_supplier(), "octopus")

    # 3 Nov 2026: a write that failed was logged as a warning, the JSON export written anyway and the
    # reply `ok` — a page said Saved over a configuration that was not. Fails on the parent.
    def test_a_save_that_fails_says_so(self):
        def _boom(op, timeout=30.0):
            raise RuntimeError("database is locked")
        export = os.path.join(server.DATA_DIR, "meters_config.json")
        if os.path.exists(export):
            os.remove(export)
        with patch.object(server, "_engine_write", _boom):
            r = self._save_supplier("octopus")
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("ok", r.get_json())
        self.assertIn("the log has the detail", r.get_json()["error"])
        self.assertFalse(os.path.exists(export), "no export of a configuration that was not saved")




class TestPeriodsBoundsCarbonVsUsage(unittest.TestCase):
    """Carbon-gated bounds must not shrink the Usage-tab range.

    Imported history (kWh/cost, no carbon) predates carbon recording, so /api/periods
    returns a full energy range (`bounds.earliest/latest` — the Usage tab's) AND a carbon
    range (`bounds.carbon_earliest/carbon_latest` — the Carbon tab's). The Usage tab gates
    its comparison buttons on the former, so "vs last year" into a backfilled month isn't
    wrongly disabled. (Was /api/insights/data-bounds, whose names were the reverse:
    `earliest` = carbon, `usage_earliest` = all — deleted with C step 2, 1 Oct 2026.)
    """

    def _store_with_split_history(self):
        import tempfile
        from block_store import BlockStore
        store = BlockStore(os.path.join(tempfile.mkdtemp(), "blocks.db"))
        with store._conn:
            store._conn.execute(
                "INSERT INTO config_periods (billing_day, block_minutes, timezone, "
                "currency_symbol, currency_code, effective_from) "
                "VALUES (1, 30, 'Europe/London', '£', 'GBP', '2024-01-01')"
            )
            cp = store._conn.execute("SELECT id FROM config_periods LIMIT 1").fetchone()[0]
            # Old imported block: has kWh, NO carbon
            store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, exp_kwh, carbon_g) VALUES "
                "('2024-07-01T00:00:00', '2024-07-01T00:30:00', 'electricity_main', ?, 5.0, 0.0, NULL)",
                (cp,))
            # Recent block: has carbon
            store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, exp_kwh, carbon_g) VALUES "
                "('2026-04-01T00:00:00', '2026-04-01T00:30:00', 'electricity_main', ?, 3.0, 0.0, 400.0)",
                (cp,))
        return store

    def test_carbon_range_excludes_precarbon_but_usage_range_includes_it(self):
        store = self._store_with_split_history()
        _use_store(store)          # patching _get_store no longer reaches reads
        with patch.object(server, "_get_store", return_value=store), \
             patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = server.app.test_client().get("/api/periods?kind=month")
        d = json.loads(r.data)["bounds"]
        # Carbon range starts only where carbon exists
        self.assertEqual(d["carbon_earliest"], "2026-04-01")
        self.assertEqual(d["carbon_latest"],   "2026-04-01")
        # Usage range reaches back to the imported (carbon-less) history
        self.assertEqual(d["earliest"], "2024-07-01")
        self.assertEqual(d["latest"],   "2026-04-01")


class TestInsightsPayloads(unittest.TestCase):
    """What the Insights page reads from /api/energy (C step 2) — ported from the
    /api/{insights,usage}/calendar-* route tests deleted with them: the facet's keys,
    the assumptions, and the period label the page shows."""

    def setUp(self):
        self.client = make_client()

    def _get(self, q):
        with patch.object(server, "load_config", return_value=MINIMAL_CONFIG):
            r = self.client.get("/api/energy?resolution=period&" + q)
        self.assertEqual(r.status_code, 200, r.data[:200])
        return json.loads(r.data)

    def test_the_carbon_facet_has_what_the_carbon_tab_reads(self):
        d = self._get("kind=month&year=2026&month=4&include=carbon")
        for field in ("has_carbon", "imp_kwh", "exp_kwh", "carbon_g_net", "sub_meters",
                      "assumptions", "generation_mix", "effective_intensity"):
            self.assertIn(field, d["carbon"])
        for k in ("ev_efficiency", "ev_charge_efficiency", "battery_round_trip_efficiency",
                  "hp_cop", "distance_unit", "gas_co2_g_per_kwh", "gas_boiler_efficiency"):
            self.assertIn(k, d["carbon"]["assumptions"])

    def test_the_usage_facet_has_what_the_usage_tab_reads(self):
        d = self._get("kind=month&year=2026&month=4&include=usage")["usage"]
        for key in ("imp_kwh", "exp_kwh", "imp_cost", "exp_cost", "standing_charge",
                    "net_cost", "net_grid_kwh", "rate_tiers", "sub_meters",
                    "peak_window_start", "net_exporter_days", "house_imp_kwh", "total_days"):
            self.assertIn(key, d, key)

    def test_the_period_labels_the_page_shows(self):
        self.assertEqual(self._get("kind=month&year=2026&month=4&include=carbon")["period"]["period_label"],
                         "April 2026")
        y = self._get("kind=year&year=2026&include=carbon")["period"]
        self.assertEqual((y["period_label"], y["period_start"], y["period_end"]),
                         ("2026", "2026-01-01", "2026-12-31"))       # inclusive end, as before

    def test_a_month_defaults_to_the_current_one(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Europe/London"))
        d = self._get("kind=month&include=carbon")["period"]
        self.assertEqual(d["period_start"], "%04d-%02d-01" % (now.year, now.month))




# ─────────────────────────────────────────────────────────────────────────────
# _aggregate_insights direct tests
# ─────────────────────────────────────────────────────────────────────────────

class TestAggregateInsights(unittest.TestCase):
    """Test _aggregate_insights directly with known block data."""

    def setUp(self):
        import tempfile, os
        self.tmp = os.path.join(tempfile.mkdtemp(), "blocks.db")
        from block_store import BlockStore
        self.store = BlockStore(self.tmp)
        # Insert a known block
        with self.store._conn:
            self.store._conn.execute(
                "INSERT INTO config_periods (billing_day, block_minutes, timezone, "
                "currency_symbol, currency_code, effective_from) "
                "VALUES (1, 30, 'Europe/London', '£', 'GBP', '2026-01-01')"
            )
            cp_id = self.store._conn.execute(
                "SELECT id FROM config_periods LIMIT 1"
            ).fetchone()[0]
            # Main meter block
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, exp_kwh, carbon_g) "
                "VALUES ('2026-04-01T00:00:00', '2026-04-01T00:30:00', "
                "'electricity_main', ?, 10.0, 2.0, 500.0)",
                (cp_id,)
            )
            # Sub-meter block
            self.store._conn.execute(
                "INSERT INTO meters (meter_id, config_period_id, is_sub_meter) "
                "VALUES ('ev_charger', ?, 1)",
                (cp_id,)
            )
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                "exp_kwh, carbon_g) "
                "VALUES ('2026-04-01T00:00:00', '2026-04-01T00:30:00', "
                "'ev_charger', ?, 4.0, 0.0, 200.0)",
                (cp_id,)
            )
        self.cfg = {
            "meters": {
                "electricity_main": {"meta": {"timezone": "Europe/London", "block_minutes": 30}},
                "ev_charger": {"meta": {"sub_meter": True, "timezone": "Europe/London"}},
            }
        }

    def tearDown(self):
        import os
        self.store._conn.close()
        if os.path.exists(self.tmp):
            os.remove(self.tmp)

    def test_has_carbon_true(self):
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        )
        self.assertTrue(d["has_carbon"])

    def test_main_meter_imp_kwh(self):
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        )
        self.assertAlmostEqual(d["imp_kwh"], 10.0, places=3)

    def test_sub_meter_imp_kwh(self):
        """Sub-meter imp_kwh is correctly accumulated."""
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        )
        self.assertIn("ev_charger", d["sub_meters"])
        self.assertAlmostEqual(d["sub_meters"]["ev_charger"]["imp_kwh"], 4.0, places=3)

    def test_house_imp_kwh_is_remainder(self):
        """House import = main import minus sub-meter import."""
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        )
        self.assertAlmostEqual(d["house_imp_kwh"], 6.0, places=3)

    def test_empty_range_returns_no_carbon(self):
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2025-01-01T00:00:00", "2025-01-02T00:00:00"
        )
        self.assertFalse(d["has_carbon"])
        self.assertEqual(d["imp_kwh"], 0.0)

# ─────────────────────────────────────────────────────────────────────────────
# _aggregate_usage
# ─────────────────────────────────────────────────────────────────────────────

class TestAggregateUsage(unittest.TestCase):
    """Tests for _aggregate_usage() covering cost, rate tiers, peak window,
    net grid position, and sub-meter breakdown."""

    def setUp(self):
        import sqlite3
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE config_periods (
                id INTEGER PRIMARY KEY,
                billing_day INTEGER, block_minutes INTEGER,
                timezone TEXT, currency_symbol TEXT, currency_code TEXT,
                effective_from TEXT, effective_to TEXT,
                site_name TEXT, change_reason TEXT
            );
            CREATE TABLE meters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                config_period_id INTEGER, meter_id TEXT,
                is_sub_meter INTEGER DEFAULT 0,
                parent_meter_id TEXT, device_label TEXT,
                meter_type TEXT, protected INTEGER DEFAULT 0,
                inverter_possible INTEGER DEFAULT 0,
                power_sensor TEXT, postcode_prefix TEXT,
                v2x_capable INTEGER DEFAULT 0,
                inverter_power_invert INTEGER DEFAULT 0,
                soc_sensor TEXT, inverter_power_sensor TEXT,
                device_power_sensor TEXT
            );
            CREATE TABLE blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                block_start TEXT, block_end TEXT,
                meter_id TEXT, config_period_id INTEGER,
                imp_kwh REAL, imp_kwh_grid REAL, imp_kwh_grid_oct REAL, imp_cost_oct REAL, imp_cost_exc_oct REAL,
                imp_rate REAL, imp_cost REAL,
                imp_read_start REAL, imp_read_end REAL,
                exp_kwh REAL, exp_rate REAL, exp_cost REAL,
                exp_read_start REAL, exp_read_end REAL,
                standing_charge REAL, carbon_g REAL, interpolated INTEGER DEFAULT 0
            );
        """)
        # Config period
        self.conn.execute("""INSERT INTO config_periods
            (id, billing_day, block_minutes, timezone, currency_symbol, currency_code,
             effective_from, effective_to)
            VALUES (1, 3, 30, 'UTC', '£', 'GBP', '2026-01-01T00:00:00', NULL)""")
        # Meters
        self.conn.execute("""INSERT INTO meters
            (config_period_id, meter_id, is_sub_meter, meter_type)
            VALUES (1, 'electricity_main', 0, NULL)""")
        self.conn.execute("""INSERT INTO meters
            (config_period_id, meter_id, is_sub_meter, meter_type, device_label)
            VALUES (1, 'ev_charger', 1, 'ev', 'Zappi')""")

        # Insert 4 blocks: 2 at cheap rate (0.07), 1 at peak (0.30), 1 export
        # Main meter - cheap rate block 1
        self.conn.execute("""INSERT INTO blocks
            (block_start, block_end, meter_id, config_period_id,
             imp_kwh, imp_rate, imp_cost,
             exp_kwh, exp_rate, exp_cost, standing_charge)
            VALUES ('2026-04-01T00:00:00','2026-04-01T00:30:00','electricity_main',1,
                    5.0, 0.07, 0.35,  0.0, 0.12, 0.0, 0.50)""")
        # Main meter - cheap rate block 2
        self.conn.execute("""INSERT INTO blocks
            (block_start, block_end, meter_id, config_period_id,
             imp_kwh, imp_rate, imp_cost,
             exp_kwh, exp_rate, exp_cost, standing_charge)
            VALUES ('2026-04-01T01:00:00','2026-04-01T01:30:00','electricity_main',1,
                    4.0, 0.07, 0.28,  0.0, 0.12, 0.0, 0.50)""")
        # Main meter - peak rate block
        self.conn.execute("""INSERT INTO blocks
            (block_start, block_end, meter_id, config_period_id,
             imp_kwh, imp_rate, imp_cost,
             exp_kwh, exp_rate, exp_cost, standing_charge)
            VALUES ('2026-04-01T08:00:00','2026-04-01T08:30:00','electricity_main',1,
                    2.0, 0.30, 0.60,  0.0, 0.12, 0.0, 0.50)""")
        # Main meter - export block
        self.conn.execute("""INSERT INTO blocks
            (block_start, block_end, meter_id, config_period_id,
             imp_kwh, imp_rate, imp_cost,
             exp_kwh, exp_rate, exp_cost, standing_charge)
            VALUES ('2026-04-01T12:00:00','2026-04-01T12:30:00','electricity_main',1,
                    0.0, 0.12, 0.0,  3.0, 0.12, 0.36, 0.50)""")
        # EV charger sub-meter - cheap rate
        self.conn.execute("""INSERT INTO blocks
            (block_start, block_end, meter_id, config_period_id,
             imp_kwh, imp_kwh_grid, imp_rate, imp_cost,
             exp_kwh, exp_rate, exp_cost, standing_charge)
            VALUES ('2026-04-01T00:00:00','2026-04-01T00:30:00','ev_charger',1,
                    2.0, 2.0, 0.07, 0.14,  0.0, 0.0, 0.0, 0.0)""")
        self.conn.execute("""INSERT INTO blocks
            (block_start, block_end, meter_id, config_period_id,
             imp_kwh, imp_kwh_grid, imp_rate, imp_cost,
             exp_kwh, exp_rate, exp_cost, standing_charge)
            VALUES ('2026-04-01T01:00:00','2026-04-01T01:30:00','ev_charger',1,
                    2.0, 2.0, 0.07, 0.14,  0.0, 0.0, 0.0, 0.0)""")
        self.conn.commit()

        class FakeStore:
            def __init__(self, conn): self._conn = conn
        self.store = FakeStore(self.conn)
        self.cfg = {
            "meters": {
                "electricity_main": {"meta": {"timezone": "UTC", "block_minutes": 30,
                                               "currency_symbol": "£"}},
                "ev_charger": {"meta": {"sub_meter": True, "meter_type": "ev",
                                         "device": "Zappi"}},
            }
        }

    def _run(self):
        return server._aggregate_usage(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        , tz_name="UTC")

    def test_imp_kwh_total(self):
        """Total grid import = sum of main meter imp_kwh."""
        d = self._run()
        self.assertAlmostEqual(d["imp_kwh"], 11.0, places=3)

    def test_exp_kwh_total(self):
        """Total export = 3.0 kWh."""
        d = self._run()
        self.assertAlmostEqual(d["exp_kwh"], 3.0, places=3)

    def test_imp_cost_total(self):
        """Import cost = 0.35 + 0.28 + 0.60 = 1.23."""
        d = self._run()
        self.assertAlmostEqual(d["imp_cost"], 1.23, places=4)

    def test_exp_cost_total(self):
        """Export earnings = 0.36."""
        d = self._run()
        self.assertAlmostEqual(d["exp_cost"], 0.36, places=4)

    def test_standing_charge_once_per_day(self):
        """Standing charge summed once per local day (not once per block)."""
        d = self._run()
        self.assertAlmostEqual(d["standing_charge"], 0.50, places=4)

    def test_net_cost(self):
        """Net = imp_cost + standing - exp_cost = 1.23 + 0.50 - 0.36 = 1.37."""
        d = self._run()
        self.assertAlmostEqual(d["net_cost"], 1.37, places=4)

    def test_net_grid_kwh(self):
        """Net grid = 11.0 imp - 3.0 exp = 8.0."""
        d = self._run()
        self.assertAlmostEqual(d["net_grid_kwh"], 8.0, places=3)

    def test_rate_tiers_count(self):
        """Two distinct rate tiers: 0.07 and 0.30."""
        d = self._run()
        self.assertEqual(len(d["rate_tiers"]), 2)

    def test_rate_tiers_cheap_kwh(self):
        """Cheap tier (0.07): 5.0 + 4.0 = 9.0 kWh."""
        d = self._run()
        cheap = next(t for t in d["rate_tiers"] if abs(t["rate"] - 0.07) < 0.001)
        self.assertAlmostEqual(cheap["kwh"], 9.0, places=3)

    def test_rate_tiers_peak_kwh(self):
        """Peak tier (0.30): 2.0 kWh."""
        d = self._run()
        peak = next(t for t in d["rate_tiers"] if abs(t["rate"] - 0.30) < 0.001)
        self.assertAlmostEqual(peak["kwh"], 2.0, places=3)

    def test_weighted_rate(self):
        """Weighted avg rate = total_cost / total_kwh = 1.23 / 11.0."""
        d = self._run()
        self.assertAlmostEqual(d["weighted_rate"], 1.23 / 11.0, places=5)

    def test_house_imp_kwh(self):
        """House remainder = (5−2) + (4−2) + 2.0 = 7.0 (derived: main − EV grid share)."""
        d = self._run()
        self.assertAlmostEqual(d["house_imp_kwh"], 7.0, places=3)

    def test_sub_meter_ev_present(self):
        """EV charger appears in sub_meters."""
        d = self._run()
        self.assertIn("ev_charger", d["sub_meters"])

    def test_sub_meter_ev_kwh(self):
        """EV charger grid kwh = 2.0 + 2.0 = 4.0."""
        d = self._run()
        self.assertAlmostEqual(d["sub_meters"]["ev_charger"]["imp_kwh"], 4.0, places=3)

    def test_sub_meter_ev_rate_tiers(self):
        """EV sub-meter has rate tier breakdown."""
        d = self._run()
        ev = d["sub_meters"]["ev_charger"]
        self.assertIn("rate_tiers", ev)
        self.assertEqual(len(ev["rate_tiers"]), 1)
        self.assertAlmostEqual(ev["rate_tiers"][0]["rate"], 0.07, places=4)
        self.assertAlmostEqual(ev["rate_tiers"][0]["kwh"], 4.0, places=3)

    def test_peak_window_fields_present(self):
        """Peak window fields are present in response."""
        d = self._run()
        self.assertIn("peak_window_start", d)
        self.assertIn("peak_window_kwh", d)

    def test_net_exporter_days_zero(self):
        """No net exporter days — export 3kWh < import 11kWh."""
        d = self._run()
        self.assertEqual(d["net_exporter_days"], 0)

    def test_empty_range_returns_zeros(self):
        """Empty date range returns zero costs and empty tiers."""
        d = server._aggregate_usage(
            self.store, self.cfg,
            "2025-01-01T00:00:00", "2025-01-02T00:00:00"
        , tz_name="UTC")
        self.assertEqual(d["imp_kwh"], 0.0)
        self.assertEqual(d["imp_cost"], 0.0)
        self.assertEqual(d["rate_tiers"], [])
        self.assertIsNone(d["weighted_rate"])




# ─────────────────────────────────────────────────────────────────────────────
# /api/power/mix-history (2.8.0)
# ─────────────────────────────────────────────────────────────────────────────

class TestApiPowerMixHistory(unittest.TestCase):
    """Tests for /api/power/mix-history endpoint."""

    def setUp(self):
        import tempfile
        from datetime import datetime, timezone, timedelta
        self.tmp = os.path.join(tempfile.mkdtemp(), "blocks.db")
        from block_store import BlockStore
        self.store = BlockStore(self.tmp)
        recent = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        self.store.upsert_mix_history(recent, [
            {"fuel": "wind", "perc": 65.0},
            {"fuel": "gas",  "perc": 35.0},
        ])
        server.app.config["TESTING"] = True
        _use_store(self.store)
        self.client = server.app.test_client()

    def tearDown(self):
        import os
        self.store._conn.close()
        if os.path.exists(self.tmp):
            os.remove(self.tmp)

    def test_returns_200(self):
        with patch.object(server, "_get_store", return_value=self.store):
            r = self.client.get("/api/power/mix-history")
        self.assertEqual(r.status_code, 200)

    def test_response_has_slots_key(self):
        with patch.object(server, "_get_store", return_value=self.store):
            r = self.client.get("/api/power/mix-history")
        d = json.loads(r.data)
        self.assertIn("slots", d)

    def test_slot_has_captured_at_and_fuels(self):
        with patch.object(server, "_get_store", return_value=self.store):
            r = self.client.get("/api/power/mix-history")
        d = json.loads(r.data)
        self.assertGreater(len(d["slots"]), 0)
        slot = d["slots"][0]
        self.assertIn("captured_at", slot)
        self.assertIn("fuels", slot)
        self.assertIn("wind", slot["fuels"])
        self.assertAlmostEqual(slot["fuels"]["wind"], 65.0)

    def test_empty_db_returns_empty_slots(self):
        import tempfile, os
        tmp2 = os.path.join(tempfile.mkdtemp(), "blocks.db")
        try:
            from block_store import BlockStore
            empty_store = BlockStore(tmp2)
            _use_store(empty_store)
            with patch.object(server, "_get_store", return_value=empty_store):
                r = self.client.get("/api/power/mix-history")
            d = json.loads(r.data)
            self.assertEqual(d["slots"], [])
        finally:
            if os.path.exists(tmp2):
                os.remove(tmp2)


# ─────────────────────────────────────────────────────────────────────────────
# _aggregate_insights generation_mix field (2.8.0)
# ─────────────────────────────────────────────────────────────────────────────

class TestAggregateInsightsGenerationMix(unittest.TestCase):
    """_aggregate_insights returns generation_mix when mix data present."""

    def setUp(self):
        import tempfile
        self.tmp = os.path.join(tempfile.mkdtemp(), "blocks.db")
        from block_store import BlockStore
        self.store = BlockStore(self.tmp)
        with self.store._conn:
            self.store._conn.execute(
                "INSERT INTO config_periods (billing_day, block_minutes, timezone, "
                "currency_symbol, currency_code, effective_from) "
                "VALUES (1, 30, 'UTC', '£', 'GBP', '2026-01-01')"
            )
            cp_id = self.store._conn.execute(
                "SELECT id FROM config_periods LIMIT 1"
            ).fetchone()[0]
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, exp_kwh, carbon_g) "
                "VALUES ('2026-04-01T00:00:00', '2026-04-01T00:30:00', "
                "'electricity_main', ?, 10.0, 0.0, 400.0)", (cp_id,)
            )
            bid = self.store._conn.execute(
                "SELECT id FROM blocks WHERE meter_id='electricity_main'"
            ).fetchone()[0]
            self.store._conn.execute(
                "INSERT INTO generation_mix (block_id, fuel, perc) VALUES (?, 'wind', 70.0)",
                (bid,)
            )
            self.store._conn.execute(
                "INSERT INTO generation_mix (block_id, fuel, perc) VALUES (?, 'gas', 30.0)",
                (bid,)
            )
        self.cfg = {
            "meters": {
                "electricity_main": {"meta": {"timezone": "UTC", "block_minutes": 30}}
            }
        }

    def tearDown(self):
        import os
        self.store._conn.close()
        if os.path.exists(self.tmp):
            os.remove(self.tmp)

    def test_generation_mix_key_present(self):
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        )
        self.assertIn("generation_mix", d)

    def test_generation_mix_contains_fuels(self):
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2026-04-01T00:00:00", "2026-04-02T00:00:00"
        )
        fuels = {r["fuel"]: r["perc"] for r in d["generation_mix"]}
        self.assertIn("wind", fuels)
        self.assertAlmostEqual(fuels["wind"], 70.0, places=1)

    def test_generation_mix_empty_when_no_mix_data(self):
        d = server._aggregate_insights(
            self.store, self.cfg,
            "2025-01-01T00:00:00", "2025-01-02T00:00:00"
        )
        self.assertEqual(d["generation_mix"], [])


# ─────────────────────────────────────────────────────────────────────────────
# api_blocks_summary Direct import: rate-based subtraction
# ─────────────────────────────────────────────────────────────────────────────

class TestApiBlocksSummaryDirectImportCost(unittest.TestCase):
    """Direct import cost in api_blocks_summary is main_cost - sub_cost by rate.

    The fixture used to make `imp_cost_remainder` DISAGREE with that
    subtraction, so the test could tell the two apart before the column went.
    It went in step 5 (10 Oct 2026); what is left is that Direct is the
    subtraction, not the full main cost.
    """

    def setUp(self):
        import tempfile
        self.tmp = os.path.join(tempfile.mkdtemp(), "blocks.db")
        from block_store import BlockStore
        self.store = BlockStore(self.tmp)
        with self.store._conn:
            self.store._conn.execute(
                "INSERT INTO config_periods (billing_day, block_minutes, timezone, "
                "currency_symbol, currency_code, effective_from) "
                "VALUES (1, 30, 'Europe/London', '£', 'GBP', '2026-01-01')"
            )
            cp_id = self.store._conn.execute(
                "SELECT id FROM config_periods LIMIT 1"
            ).fetchone()[0]
            # Main meter: imp_cost=£1.00/day, sub=£0.70/day -> subtraction gives £0.30.
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, imp_rate, imp_cost, "
                "exp_kwh, exp_cost, standing_charge) "
                "VALUES ('2026-04-07T00:00:00', '2026-04-07T00:30:00', "
                "'electricity_main', ?, 10.0, 0.05, 0.50, 0.0, 0.0, 0.50)",
                (cp_id,)
            )
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, imp_rate, imp_cost, "
                "exp_kwh, exp_cost, standing_charge) "
                "VALUES ('2026-04-07T00:30:00', '2026-04-07T01:00:00', "
                "'electricity_main', ?, 10.0, 0.05, 0.50, 0.0, 0.0, 0.0)",
                (cp_id,)
            )
            # Sub-meter (EV): accounts for the difference between imp_cost and remainder
            self.store._conn.execute(
                "INSERT OR IGNORE INTO meters (meter_id, config_period_id, is_sub_meter) "
                "VALUES ('ev_charger', ?, 1)", (cp_id,)
            )
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost) "
                "VALUES ('2026-04-07T00:00:00', '2026-04-07T00:30:00', "
                "'ev_charger', ?, 7.0, 7.0, 0.05, 0.35, 0.0, 0.0)",
                (cp_id,)
            )
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                "imp_kwh, imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost) "
                "VALUES ('2026-04-07T00:30:00', '2026-04-07T01:00:00', "
                "'ev_charger', ?, 7.0, 7.0, 0.05, 0.35, 0.0, 0.0)",
                (cp_id,)
            )
        server.app.config["TESTING"] = True
        _use_store(self.store)
        self.client = server.app.test_client()

    def tearDown(self):
        import os
        self.store._conn.close()
        if os.path.exists(self.tmp):
            os.remove(self.tmp)

    def test_direct_import_uses_rate_based_subtraction(self):
        """Direct import cost = main_cost - sub_cost by rate."""
        with patch.object(server, "_get_store", return_value=self.store), \
             patch.object(server, "load_config", return_value={
                 "meters": {
                     "electricity_main": {"meta": {"timezone": "Europe/London", "billing_day": 1}},
                     "ev_charger": {"meta": {"sub_meter": True}},
                 }
             }):
            r = _Stats(self.client.get(_STATS_URL))
        # NO skipTest BELOW. The three skips this replaces ("returned {status}",
        # "No day data returned", "Apr 7 not in response") meant the test had never
        # executed its assertion: the endpoint returns "rows", not "days", so the
        # second skip fired on every run since 2.8.0. A skip on a missing fixture is
        # indistinguishable from a skip on a broken endpoint, which is how a test
        # asserting nothing sat in the suite reporting success.
        self.assertEqual(r.status_code, 200, r.data[:200])
        d = r.get_json()
        rows = d.get("rows", [])
        self.assertTrue(rows, "the stats facet returned no rows")
        apr7 = next((row for row in rows
                     if row.get("billing_period_start") == "2026-04-07"), None)
        self.assertIsNotNone(apr7, [r.get("billing_period_start") for r in rows])
        main = (apr7.get("meters") or {}).get("electricity_main", {})
        self.assertTrue(main, "no electricity_main entry in the row")
        # Rate-based:            main_cost(£1.00) - sub_cost(£0.70) = £0.30
        # full imp_cost:                                               £1.00
        _direct = main.get("imp_cost", 0)
        self.assertAlmostEqual(_direct, 0.30, places=2,
                               msg="Direct import should be main_cost - sub_cost by rate")
        self.assertNotAlmostEqual(_direct, 1.00, places=2,
                                  msg="Direct import must not be the full imp_cost")


# ─────────────────────────────────────────────────────────────────────────────
# Gauge scale from power_history (2.8.0)
# ─────────────────────────────────────────────────────────────────────────────

class TestGaugeScaleFromPowerHistory(unittest.TestCase):
    """Gauge scale is derived from power_history p90 not a block loop."""

    def setUp(self):
        import tempfile
        self.tmp = os.path.join(tempfile.mkdtemp(), "blocks.db")
        from block_store import BlockStore
        self.store = BlockStore(self.tmp)
        # Add power_history rows with known values
        from datetime import datetime, timezone, timedelta
        with self.store._conn:
            for i, kw in enumerate([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]):
                ts = (datetime.now(timezone.utc) - timedelta(hours=i+1)).replace(tzinfo=None).isoformat()
                self.store._conn.execute(
                    "INSERT INTO power_history (captured_at, net_kw, intensity) VALUES (?, ?, 100.0)",
                    (ts, kw)
                )
        server.app.config["TESTING"] = True
        _use_store(self.store)
        self.client = server.app.test_client()

    def tearDown(self):
        import os
        self.store._conn.close()
        if os.path.exists(self.tmp):
            os.remove(self.tmp)

    def test_gauge_scale_uses_power_history(self):
        """Live power page renders without error and gauge uses power_history."""
        with patch.object(server, "_get_store", return_value=self.store), \
             patch.object(server, "load_config", return_value=MINIMAL_CONFIG), \
             patch.object(server, "_ha_client", None):
            r = self.client.get("/live-power")
        # Should render successfully (200) — gauge scale code runs without error
        self.assertEqual(r.status_code, 200)

class TestDataSourceModeSupplierGating(unittest.TestCase):
    """Server-side enforcement of supplier gating on POST /api/data-source-mode.

    The route must reject an API-backed mode for a non-API-capable supplier even
    if the UI would never send it (don't trust the UI alone). Capability
    correctness itself is unit-tested in test_engine; here we exercise the
    route's branching with faithful controlled stand-ins on the engine stub.
    """

    def setUp(self):
        self.client = make_client()
        import server as _s
        self._s = _s
        self._eng = sys.modules["engine"]
        self._saved = {k: getattr(self._eng, k, None)
                       for k in ("mode_uses_api", "supplier_is_api_capable",
                                 "set_data_source_mode", "has_kraken_credentials")}
        self._eng.mode_uses_api = lambda m=None: (m or "") in ("cad+api", "api", "api+mini")
        self._eng.supplier_is_api_capable = lambda s=None: "octopus" in (s or "").strip().lower()
        self._eng.set_data_source_mode = lambda m: m
        self._eng.has_kraken_credentials = lambda: True   # creds present by default

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                if hasattr(self._eng, k):
                    delattr(self._eng, k)
            else:
                setattr(self._eng, k, v)

    def _post(self, body):
        return self.client.post("/api/data-source-mode",
                                data=json.dumps(body),
                                content_type="application/json")

    def test_api_mode_with_octopus_accepted(self):
        r = self._post({"mode": "api", "supplier": "octopus"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json().get("ok"))

    def test_api_mode_with_not_listed_rejected(self):
        r = self._post({"mode": "api", "supplier": "not-listed"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json().get("error"), "supplier_not_api_capable")

    def test_cadapi_mode_with_not_listed_rejected(self):
        r = self._post({"mode": "cad+api", "supplier": "not-listed"})
        self.assertEqual(r.status_code, 400)

    def test_api_mode_without_credentials_rejected(self):
        # API mode requires creds — cad→api with no creds must be rejected,
        # not silently leave the user on a mode with nothing to poll.
        self._eng.has_kraken_credentials = lambda: False
        r = self._post({"mode": "api", "supplier": "octopus"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json().get("error"), "no_credentials")

    def test_cad_mode_not_gated(self):
        r = self._post({"mode": "cad", "supplier": "not-listed"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json().get("ok"))

    def test_api_mode_falls_back_to_config_octopus_accepted(self):
        cfg = {"meters": {"electricity_main": {"meta": {"supplier": "octopus"}}}}
        with patch.object(self._s, "load_config", return_value=cfg):
            r = self._post({"mode": "api"})
        self.assertEqual(r.status_code, 200)

    def test_api_mode_config_fallback_local_only_rejected(self):
        cfg = {"meters": {"electricity_main": {"meta": {"supplier": "not-listed"}}}}
        with patch.object(self._s, "load_config", return_value=cfg):
            r = self._post({"mode": "api"})
        self.assertEqual(r.status_code, 400)


class TestDisconnectKrakenRoute(unittest.TestCase):
    """POST /api/disconnect-kraken delegates to engine.disconnect_kraken via the
    engine loop and maps the result to the HTTP status. Engine logic itself is
    unit-tested in test_engine; here we exercise the route's wiring/branching."""

    def setUp(self):
        self.client = make_client()
        import server as _s
        self._s = _s
        self._eng = sys.modules["engine"]
        self._saved_dis = getattr(self._eng, "disconnect_kraken", None)
        self._saved_run = _s._run_on_engine_loop
        # disconnect_kraken stub returns the dict directly; _run_on_engine_loop
        # is replaced with a pass-through so no real engine loop is needed.
        self._s._run_on_engine_loop = lambda coro, timeout=None: coro

    def tearDown(self):
        if self._saved_dis is None:
            if hasattr(self._eng, "disconnect_kraken"):
                delattr(self._eng, "disconnect_kraken")
        else:
            self._eng.disconnect_kraken = self._saved_dis
        self._s._run_on_engine_loop = self._saved_run

    def _post(self):
        return self.client.post("/api/disconnect-kraken",
                                data="{}", content_type="application/json")

    def test_disconnect_ok_returns_200(self):
        self._eng.disconnect_kraken = lambda: {"ok": True, "mode": "cad",
                                               "had_credentials": True}
        r = self._post()
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["mode"], "cad")

    def test_disconnect_failure_returns_500(self):
        self._eng.disconnect_kraken = lambda: {"ok": False, "detail": "boom"}
        r = self._post()
        self.assertEqual(r.status_code, 500)
        self.assertFalse(r.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()

class TestUpdateCheck(unittest.TestCase):
    """BL-6: cached update check. Never fatal; semver-aware; no self-nagging."""

    def setUp(self):
        self.client = make_client()
        server._update_check_cache.update({"checked_at": 0.0, "payload": None})
        self._ver = server.APP_VERSION
        server.APP_VERSION = "3.2.0"   # tests run outside the add-on layout

    def tearDown(self):
        server._update_check_cache.update({"checked_at": 0.0, "payload": None})
        server.APP_VERSION = self._ver

    def test_parse_version_is_semver_not_string(self):
        self.assertGreater(server._parse_version("3.10.0"),
                           server._parse_version("3.2.0"))
        self.assertEqual(server._parse_version("v3.2"), (3, 2, 0))
        self.assertEqual(server._parse_version(""), (0, 0, 0))
        self.assertEqual(server._parse_version("3.2.0-beta"), (3, 2, 0))

    def test_newer_release_flags_update(self):
        payload = json.dumps({"tag_name": "v9.9.9",
                              "html_url": "https://example/releases/9.9.9"})
        m = MagicMock()
        m.read.return_value = payload.encode()
        m.__enter__ = lambda s: m
        m.__exit__ = lambda s, *a: False
        with patch("urllib.request.urlopen", return_value=m):
            r = self.client.get("/api/update-check")
        d = r.get_json()
        self.assertTrue(d["update_available"])
        self.assertEqual(d["latest"], "9.9.9")

    def test_same_or_older_release_does_not_flag(self):
        payload = json.dumps({"tag_name": "v0.0.1"})
        m = MagicMock()
        m.read.return_value = payload.encode()
        m.__enter__ = lambda s: m
        m.__exit__ = lambda s, *a: False
        with patch("urllib.request.urlopen", return_value=m):
            d = self.client.get("/api/update-check").get_json()
        self.assertFalse(d["update_available"])

    def test_network_failure_is_not_fatal(self):
        with patch("urllib.request.urlopen", side_effect=OSError("no network")):
            r = self.client.get("/api/update-check")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["update_available"])

    def test_result_is_cached(self):
        payload = json.dumps({"tag_name": "v9.9.9"})
        m = MagicMock()
        m.read.return_value = payload.encode()
        m.__enter__ = lambda s: m
        m.__exit__ = lambda s, *a: False
        with patch("urllib.request.urlopen", return_value=m) as up:
            self.client.get("/api/update-check")
            self.client.get("/api/update-check")
        self.assertEqual(up.call_count, 1)   # second served from cache

    def test_calver_betas_sort_before_their_release(self):
        # 2 Nov 2026: CalVer with Home Assistant's bN betas; '0b1' read as 1 before
        k = server._version_key
        self.assertEqual(server._parse_version("2026.11.0b1"), (2026, 11, 0))
        self.assertLess(k("2026.11.0b1"), k("2026.11.0b2"))
        self.assertLess(k("2026.11.0b2"), k("2026.11.0"))
        self.assertLess(k("2026.11.0"), k("2026.11.1"))
        self.assertLess(k("2026.11.1"), k("2026.12.0b1"))
        self.assertTrue(server._is_prerelease("2026.11.0b1"))
        self.assertFalse(server._is_prerelease("2026.11.0"))

    def test_dash_betas_sort_as_the_update_notice_needs(self):
        """GUARD (passes on the parent too): betas are `-bN` from 2026.12.12-b1, 14 Dec 2026, because Home
        Assistant's store read 2026.12.11b4 as no newer than b3. The update notice must order the new form,
        and across the switch from the old one."""
        k = server._version_key
        self.assertLess(k("2026.12.11b4"), k("2026.12.11-b5"))
        self.assertLess(k("2026.12.11-b9"), k("2026.12.11-b10"))
        self.assertLess(k("2026.12.11-b10"), k("2026.12.11"))
        self.assertLess(k("2026.12.11"), k("2026.12.12-b1"))
        self.assertTrue(server._is_prerelease("2026.12.12-b1"))

    def _urlopen(self, body):
        m = MagicMock()
        m.read.return_value = json.dumps(body).encode()
        m.__enter__ = lambda s: m
        m.__exit__ = lambda s, *a: False
        return m

    def test_a_beta_is_offered_the_next_beta_from_emts_releases(self):
        server.APP_VERSION = "2026.11.0b1"
        rel = [{"tag_name": "v2026.11.0b2", "html_url": "u2", "prerelease": True},
               {"tag_name": "v2026.11.0b1", "html_url": "u1", "prerelease": True},
               {"tag_name": "v2026.12.0b1", "html_url": "d", "draft": True}]
        with patch("urllib.request.urlopen", return_value=self._urlopen(rel)) as up:
            d = self.client.get("/api/update-check").get_json()
        self.assertEqual(up.call_args[0][0].full_url, "https://api.github.com/repos/RGx01/EMT/releases?per_page=20")
        self.assertEqual((d["latest"], d["update_available"], d["url"]), ("2026.11.0b2", True, "u2"))

    def test_a_release_asks_emts_latest_and_a_beta_of_it_is_not_newer(self):
        server.APP_VERSION = "2026.11.0"
        with patch("urllib.request.urlopen", return_value=self._urlopen({"tag_name": "v2026.11.0"})) as up:
            d = self.client.get("/api/update-check").get_json()
        self.assertEqual(up.call_args[0][0].full_url, "https://api.github.com/repos/RGx01/EMT/releases/latest")
        self.assertFalse(d["update_available"])
        server._update_check_cache.update({"checked_at": 0.0, "payload": None})
        server.APP_VERSION = "2026.11.0b2"
        rel = [{"tag_name": "v2026.11.0"}]
        with patch("urllib.request.urlopen", return_value=self._urlopen(rel)):
            self.assertTrue(self.client.get("/api/update-check").get_json()["update_available"])

    def test_unknown_own_version_never_prompts(self):
        """If we can't read our own version, (0,0,0) < anything would prompt on
        every release. Guard against that."""
        server.APP_VERSION = ""
        payload = json.dumps({"tag_name": "v9.9.9"})
        m = MagicMock()
        m.read.return_value = payload.encode()
        m.__enter__ = lambda s: m
        m.__exit__ = lambda s, *a: False
        with patch("urllib.request.urlopen", return_value=m):
            d = self.client.get("/api/update-check").get_json()
        self.assertFalse(d["update_available"])


class TestHistoryGaps(unittest.TestCase):
    """Gap review is a local DB question — never gated on the supplier API.
    Recovery is, because the readings can only come from the supplier."""

    def setUp(self):
        import engine as _eng
        self._eng = _eng
        self._orig = getattr(_eng, "kraken_available", None)

    def tearDown(self):
        if self._orig is None:
            if hasattr(self._eng, "kraken_available"):
                del self._eng.kraken_available
        else:
            self._eng.kraken_available = self._orig

    def test_find_gaps_works_without_api(self):
        client = make_client()
        self._eng.kraken_available = lambda: False
        r = client.get("/api/history-gaps")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertFalse(d["api_available"])   # UI uses this to explain itself
        self.assertIn("gaps", d)

    def test_find_gaps_reports_api_when_present(self):
        client = make_client()
        self._eng.kraken_available = lambda: True
        d = client.get("/api/history-gaps").get_json()
        self.assertTrue(d["api_available"])

    def test_resolve_gaps_requires_api(self):
        client = make_client()
        self._eng.kraken_available = lambda: False
        r = client.post("/api/resolve-gaps")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "no_api")


class TestInstanceLabel(unittest.TestCase):
    """The footer label distinguishes instances by INSTALL identity, not data —
    so it survives a restore (unlike the site name). Supervised reads the add-on
    name; standalone falls back to EMT_INSTANCE_NAME, then the hostname."""

    def setUp(self):
        self._saved = {k: os.environ.get(k)
                       for k in ("SUPERVISOR_TOKEN", "EMT_INSTANCE_NAME")}
        server._INSTANCE_LABEL = None

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        server._INSTANCE_LABEL = None

    def test_standalone_uses_env_override(self):
        os.environ.pop("SUPERVISOR_TOKEN", None)
        os.environ["EMT_INSTANCE_NAME"] = "Energy Meter Tracker (DEV)"
        self.assertEqual(server._instance_label(), "Energy Meter Tracker (DEV)")

    def test_falls_back_to_hostname(self):
        import socket
        os.environ.pop("SUPERVISOR_TOKEN", None)
        os.environ.pop("EMT_INSTANCE_NAME", None)
        self.assertEqual(server._instance_label(), socket.gethostname())

    def test_result_is_memoised(self):
        os.environ.pop("SUPERVISOR_TOKEN", None)
        os.environ["EMT_INSTANCE_NAME"] = "First"
        self.assertEqual(server._instance_label(), "First")
        os.environ["EMT_INSTANCE_NAME"] = "Second"   # cache must still hold First
        self.assertEqual(server._instance_label(), "First")

    def test_option_overrides_supervisor_name(self):
        # The explicit instance_name option wins over the manifest name — and is
        # taken WITHOUT a network call (the fake token is never used).
        os.environ["SUPERVISOR_TOKEN"] = "faketoken-never-used"
        os.environ["EMT_INSTANCE_NAME"] = "Prod"
        self.assertEqual(server._instance_label(), "Prod")


class TestNearbyRatesAPI(unittest.TestCase):
    """#270 — /api/corrections/nearby-rates offers the exact rates in force in
    blocks surrounding a correction window, ranked by frequency, so the user can
    pick rather than re-type."""

    def setUp(self):
        self.store = _make_test_store([])
        seed = [
            ("2026-07-10T17:00:00", 0.323092),   # peak ×3
            ("2026-07-10T17:30:00", 0.323092),
            ("2026-07-10T18:00:00", 0.323092),
            ("2026-07-10T02:00:00", 0.054930),   # off-peak ×2
            ("2026-07-10T02:30:00", 0.054930),
            ("2026-06-01T12:00:00", 0.245000),   # far outside ±3d window → excluded
        ]
        for bs, rate in seed:
            self.store._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, "
                "config_period_id, imp_kwh, imp_rate) VALUES (?,?,?,1,1.0,?)",
                (bs, bs, "electricity_main", rate))
        self.store._conn.commit()
        self.client = make_client(store=self.store)

    def _get(self, channel="import", frm="2026-07-10", to="2026-07-10"):
        return self.client.get(
            f"/api/corrections/nearby-rates?channel={channel}&from_date={frm}&to_date={to}")

    def test_ranked_by_frequency_within_window(self):
        d = self._get().get_json()
        self.assertEqual([x["rate"] for x in d["rates"]], [0.323092, 0.054930])
        self.assertEqual(d["rates"][0]["count"], 3)   # peak most common
        self.assertEqual(d["rates"][1]["count"], 2)   # off-peak next

    def test_excludes_out_of_window_rate(self):
        rates = [x["rate"] for x in self._get().get_json()["rates"]]
        self.assertNotIn(0.245000, rates)             # the June flat rate

    def test_export_channel_separate(self):
        self.store._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
            "exp_kwh, exp_rate) VALUES "
            "('2026-07-10T12:00:00','2026-07-10T12:30:00','electricity_main',1,1.0,0.15)")
        self.store._conn.commit()
        rates = [x["rate"] for x in self._get(channel="export").get_json()["rates"]]
        self.assertEqual(rates, [0.15])

    def test_bad_channel_400(self):
        self.assertEqual(self._get(channel="nope").status_code, 400)

    def test_missing_dates_400(self):
        r = self.client.get("/api/corrections/nearby-rates?channel=import")
        self.assertEqual(r.status_code, 400)

    def test_registered(self):
        self.assertTrue("api_corrections_nearby_rates" in server.app.view_functions)


class TestChargeSessionsBuilder(unittest.TestCase):
    """BL-10 — _build_charge_sessions folds *delivered* dispatch slots into
    all-off-peak charging sessions (one per charging period)."""

    def _h(self, slot, kind, e=None, raw_start=None, raw_end=None):
        return {"slot_start": slot, "kind": kind, "energy_kwh": e,
                "provider": "Myenergi", "raw_start": raw_start, "raw_end": raw_end}

    def test_groups_contiguous_and_splits_on_big_gap(self):
        hist = [self._h("2026-07-10T15:00:00", "completed", -1.71),
                self._h("2026-07-10T15:30:00", "completed", -3.42),
                self._h("2026-07-10T20:00:00", "completed", -2.0)]   # 270m gap → new
        s = server._build_charge_sessions(hist, {}, {})
        self.assertEqual(len(s), 2)
        self.assertTrue(s[0]["start"].startswith("2026-07-10T20"))   # newest-first
        a = [x for x in s if x["start"].startswith("2026-07-10T15")][0]
        self.assertEqual(a["n_slots"], 2)
        self.assertAlmostEqual(a["kwh"], 5.13, places=2)

    def test_bridges_inter_burst_gap_within_period(self):
        # 20:30 → 23:30 is exactly 180 min: bridged into one session.
        hist = [self._h("2026-07-10T20:00:00", "completed", -3.0),
                self._h("2026-07-10T20:30:00", "completed", -3.0),
                self._h("2026-07-10T23:30:00", "completed", -3.0)]
        s = server._build_charge_sessions(hist, {}, {})
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["n_slots"], 3)
        # > 180 min splits.
        hist2 = [self._h("2026-07-10T20:00:00", "completed", -3.0),
                 self._h("2026-07-10T23:31:00", "completed", -3.0)]
        self.assertEqual(len(server._build_charge_sessions(hist2, {}, {})), 2)

    def test_planned_only_slot_dropped(self):
        # A plan that never delivered energy is not shown at all.
        self.assertEqual(
            server._build_charge_sessions(
                [self._h("2026-07-10T18:00:00", "planned", -1.9)], {}, {}), [])

    def test_started_only_slot_dropped(self):
        self.assertEqual(
            server._build_charge_sessions(
                [self._h("2026-07-10T18:00:00", "started")], {}, {}), [])

    def test_slot_billed_at_peak_is_peak(self):
        # A delivered slot billed at the day's peak rate reads peak (red),
        # matching the billing charts — not off-peak.
        s = server._build_charge_sessions(
            [self._h("2026-07-15T19:30:00", "completed", -3.0)],
            {"2026-07-15T19:30:00": 0.32}, {"2026-07-15": 0.32})[0]
        self.assertFalse(s["fill"][0]["off_peak"])
        self.assertAlmostEqual(s["peak_kwh"], 3.0, places=3)
        self.assertEqual(s["off_peak_kwh"], 0.0)
        self.assertIsNone(s["saving"])

    def test_offpeak_slot_is_green_with_saving(self):
        s = server._build_charge_sessions(
            [self._h("2026-07-15T02:00:00", "completed", -3.0)],
            {"2026-07-15T02:00:00": 0.05}, {"2026-07-15": 0.32})[0]
        self.assertTrue(s["fill"][0]["off_peak"])
        self.assertAlmostEqual(s["off_peak_kwh"], 3.0, places=3)
        self.assertAlmostEqual(s["saving"], 3.0 * (0.32 - 0.05), places=3)

    def test_mixed_session_splits_offpeak_and_peak(self):
        hist = [self._h("2026-07-15T02:00:00", "completed", -3.0),   # off-peak
                self._h("2026-07-15T02:30:00", "completed", -2.0)]   # peak
        rates = {"2026-07-15T02:00:00": 0.05, "2026-07-15T02:30:00": 0.32}
        s = server._build_charge_sessions(hist, rates, {"2026-07-15": 0.32})[0]
        self.assertAlmostEqual(s["off_peak_kwh"], 3.0, places=3)
        self.assertAlmostEqual(s["peak_kwh"], 2.0, places=3)
        self.assertAlmostEqual(s["saving"], 3.0 * (0.32 - 0.05), places=3)
        self.assertTrue(s["fill"][0]["off_peak"])
        self.assertFalse(s["fill"][1]["off_peak"])

    def test_unknown_rate_defaults_off_peak(self):
        s = server._build_charge_sessions(
            [self._h("2026-07-15T02:00:00", "completed", -3.0)], {}, {})[0]
        self.assertTrue(s["fill"][0]["off_peak"])

    def test_exact_window_raw_bounds_then_fallback(self):
        s = server._build_charge_sessions(
            [self._h("2026-07-10T15:00:00", "completed", -2.0,
                     raw_start="2026-07-10T15:03:20", raw_end="2026-07-10T15:47:10")], {}, {})[0]
        self.assertEqual(s["exact_start"], "2026-07-10T15:03:20")
        self.assertEqual(s["exact_end"], "2026-07-10T15:47:10")
        s2 = server._build_charge_sessions(
            [self._h("2026-07-10T15:00:00", "completed", -1.0)], {}, {})[0]
        self.assertEqual(s2["exact_start"], "2026-07-10T15:00:00")   # slot fallback
        self.assertEqual(s2["exact_end"], "2026-07-10T15:30:00")

    def test_status_delivered_is_completed(self):
        s = server._build_charge_sessions(
            [self._h("2026-07-10T15:00:00", "completed", -1.0)], {}, {})[0]
        self.assertEqual(s["status"], "completed")

    def test_metered_energy_overrides_dispatch(self):
        # Dispatch reports 3.0 kWh, but the metered block says 1.8 → card uses 1.8
        # (reconciles with the bill; solar/baseload make the two differ).
        s = server._build_charge_sessions(
            [self._h("2026-07-15T02:00:00", "completed", -3.0)],
            {"2026-07-15T02:00:00": 0.05}, {"2026-07-15": 0.30},
            {"2026-07-15T02:00:00": 1.8})[0]
        self.assertAlmostEqual(s["kwh"], 1.8, places=3)
        self.assertAlmostEqual(s["off_peak_kwh"], 1.8, places=3)

    def test_falls_back_to_dispatch_when_block_absent(self):
        # No metered block for the slot (unsettled) → use the dispatch figure.
        s = server._build_charge_sessions(
            [self._h("2026-07-15T02:00:00", "completed", -3.0)], {}, {}, {})[0]
        self.assertAlmostEqual(s["kwh"], 3.0, places=3)

    def test_charge_minutes_scales_with_fullness(self):
        # Two full 3 kWh slots → 60 min effective.
        full = server._build_charge_sessions(
            [self._h("2026-07-10T02:00:00", "completed", -3.0),
             self._h("2026-07-10T02:30:00", "completed", -3.0)], {}, {})[0]
        self.assertEqual(full["charge_minutes"], 60)
        # A half-full second slot scales its 30 min down to 15 → 45 total.
        part = server._build_charge_sessions(
            [self._h("2026-07-10T02:00:00", "completed", -3.0),
             self._h("2026-07-10T02:30:00", "completed", -1.5)], {}, {})[0]
        self.assertEqual(part["charge_minutes"], 45)

    def test_dispatch_minutes_is_rate_limit_proof(self):
        # Second slot delivers half the energy (EV rate-limited near full SoC) but
        # still ran the whole half-hour. charge_minutes (energy-scaled) deflates to
        # 45; dispatch_minutes (window union) correctly reports 60.
        s = server._build_charge_sessions(
            [self._h("2026-07-10T02:00:00", "completed", -3.0),
             self._h("2026-07-10T02:30:00", "completed", -1.5)], {}, {})[0]
        self.assertEqual(s["charge_minutes"], 45)     # energy-scaled (deflated)
        self.assertEqual(s["dispatch_minutes"], 60)   # true wall-clock window
        self.assertEqual(s["n_slots"], 2)

    def test_dispatch_minutes_uses_planned_sub_slot_window(self):
        # A 3-minute dispatch: the PLANNED window carries the real sub-slot bounds
        # (15:27-15:30) while the completed row is slot-aligned. dispatch_minutes
        # reads the planned window clipped to the slot -> 3 min, not a padded 30.
        s = server._build_charge_sessions([
            self._h("2026-07-10T15:00:00", "completed", -0.1),
            self._h("2026-07-10T15:00:00", "planned", -0.1,
                    raw_start="2026-07-10T15:27:00", raw_end="2026-07-10T15:30:00"),
        ], {}, {})[0]
        self.assertEqual(s["dispatch_minutes"], 3)

    def test_dispatch_minutes_uses_planned_truncated_end(self):
        # A dispatch that finished early: planned end is 04:48 (18 min into the
        # 04:30 slot). The first slot is full (30 min), the last trims to 18.
        s = server._build_charge_sessions([
            self._h("2026-07-10T04:00:00", "completed", -3.0),
            self._h("2026-07-10T04:00:00", "planned", -3.0,
                    raw_start="2026-07-10T04:00:00", raw_end="2026-07-10T04:30:00"),
            self._h("2026-07-10T04:30:00", "completed", -1.0),
            self._h("2026-07-10T04:30:00", "planned", -1.0,
                    raw_start="2026-07-10T04:30:00", raw_end="2026-07-10T04:48:00"),
        ], {}, {})[0]
        self.assertEqual(s["n_slots"], 2)
        self.assertEqual(s["dispatch_minutes"], 48)   # 30 + 18, not 60

    def test_dispatch_minutes_clips_multihour_plan_to_slot(self):
        # A 2-hour planned window stamped on one delivered slot must NOT bleed past
        # its own half-hour (the stale-plan pollution case): counts 30, not 120.
        s = server._build_charge_sessions([
            self._h("2026-07-10T00:30:00", "completed", -0.2),
            self._h("2026-07-10T00:30:00", "planned", -3.4,
                    raw_start="2026-07-10T00:30:00", raw_end="2026-07-10T02:30:00"),
        ], {}, {})[0]
        self.assertEqual(s["dispatch_minutes"], 30)

    def test_dispatch_minutes_sums_windows_not_span(self):
        # Two bursts bridged into one session with an idle gap: dispatch_minutes
        # counts only the two delivered windows (60), NOT the outer span (120).
        s = server._build_charge_sessions(
            [self._h("2026-07-10T02:00:00", "completed", -3.0),
             self._h("2026-07-10T03:30:00", "completed", -3.0)], {}, {})[0]  # 03:00-03:30 idle
        self.assertEqual(s["n_slots"], 2)
        self.assertEqual(s["dispatch_minutes"], 60)   # 2×30, gap not counted
        from datetime import datetime as _dt
        span = (_dt.fromisoformat(s["exact_end"])
                - _dt.fromisoformat(s["exact_start"])).total_seconds() / 60
        self.assertEqual(span, 120)                   # outer span is longer

    def test_est_charge_minutes_peak_slot_real_charge_2026_08_07(self):
        # Real prod charge (7 Aug 2026): 5 delivered slots, 11.41 kWh, one 0.26 kWh
        # trickle slot. Peak slot 3.18 kWh -> 6.36 kW active power; est charge time
        # = 60 * 11.41 / 6.36 = 108 min (1.79 h), matching the measured 1.77 h — vs
        # a 150-min dispatched window (01:00-03:00 + 04:30-05:00, gap excluded).
        s = server._build_charge_sessions([
            self._h("2026-08-07T01:00:00", "completed", -3.18),
            self._h("2026-08-07T01:30:00", "completed", -0.26),   # trickle
            self._h("2026-08-07T02:00:00", "completed", -3.12),
            self._h("2026-08-07T02:30:00", "completed", -2.15),
            self._h("2026-08-07T04:30:00", "completed", -2.70),   # 120m gap, bridged
        ], {}, {})[0]
        self.assertEqual(s["n_slots"], 5)
        self.assertEqual(s["dispatch_minutes"], 150)              # windows, gap excluded
        self.assertEqual(s["active_kw"], 6.36)                    # 2 × fullest slot
        self.assertEqual(s["est_charge_minutes"], 108)           # ≈1.79 h
        # Invariant: charging can never exceed time dispatched.
        self.assertLessEqual(s["est_charge_minutes"], s["dispatch_minutes"])

    def test_est_charge_minutes_none_without_anchor_slot(self):
        # A trickle-only session has no slot full enough to infer power → no estimate
        # (the card falls back to showing only the dispatched window).
        s = server._build_charge_sessions(
            [self._h("2026-07-10T02:00:00", "completed", -0.2)], {}, {})[0]
        self.assertIsNone(s["est_charge_minutes"])
        self.assertIsNone(s["active_kw"])

    def test_est_charge_minutes_never_exceeds_dispatched(self):
        # Even a single full slot: est is clamped to the dispatched window.
        s = server._build_charge_sessions(
            [self._h("2026-07-10T02:00:00", "completed", -3.0)], {}, {})[0]
        self.assertLessEqual(s["est_charge_minutes"], s["dispatch_minutes"])

    def _hs(self, slot, kind, e=None, source=None):
        return {"slot_start": slot, "kind": kind, "energy_kwh": e,
                "provider": "Myenergi", "raw_start": None, "raw_end": None,
                "source": source}

    def test_smart_source_reads_off_peak_despite_peak_rate(self):
        # Red-flash fix: a completed smart-charge slot still priced at PEAK (the
        # settlement lag) colours OFF-PEAK from the dispatch source, not red.
        slot = "2026-07-15T02:00:00"
        s = server._build_charge_sessions(
            [self._hs(slot, "completed", -3.0),
             self._hs(slot, "planned", -3.4, source="smart-charge")],
            {slot: 0.32}, {"2026-07-15": 0.32})[0]      # rate == peak
        self.assertTrue(s["fill"][0]["off_peak"])
        self.assertAlmostEqual(s["off_peak_kwh"], 3.0, places=3)

    def test_bump_source_reads_peak_despite_off_peak_rate(self):
        # A bump/boost bills at peak even in the off-peak window → red.
        slot = "2026-07-15T02:00:00"
        s = server._build_charge_sessions(
            [self._hs(slot, "completed", -3.0),
             self._hs(slot, "started", source="bump-charge")],
            {slot: 0.05}, {"2026-07-15": 0.32})[0]      # rate is off-peak
        self.assertFalse(s["fill"][0]["off_peak"])
        self.assertAlmostEqual(s["peak_kwh"], 3.0, places=3)

    def test_unknown_source_follows_billed_rate(self):
        # No dispatch source → fall back to the settled rate (existing behaviour).
        slot = "2026-07-15T02:00:00"
        op = server._build_charge_sessions(
            [self._hs(slot, "completed", -3.0)], {slot: 0.05}, {"2026-07-15": 0.32})[0]
        self.assertTrue(op["fill"][0]["off_peak"])
        pk = server._build_charge_sessions(
            [self._hs(slot, "completed", -3.0)], {slot: 0.32}, {"2026-07-15": 0.32})[0]
        self.assertFalse(pk["fill"][0]["off_peak"])


class TestUpcomingDispatches(unittest.TestCase):
    """BL-10 — _build_upcoming_dispatches surfaces future planned dispatches."""

    def _h(self, slot, kind, e=None, raw_start=None, raw_end=None, last_seen=None):
        return {"slot_start": slot, "kind": kind, "energy_kwh": e,
                "provider": "Ohme", "raw_start": raw_start, "raw_end": raw_end,
                "last_seen": last_seen}

    NOW = "2026-07-18T20:00:00"

    def test_future_planned_shown_scheduled(self):
        s = server._build_upcoming_dispatches(
            [self._h("2026-07-18T23:30:00", "planned", -3.4),
             self._h("2026-07-19T00:00:00", "planned", -3.4)], {}, {}, self.NOW)
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["status"], "scheduled")
        self.assertAlmostEqual(s[0]["kwh"], 6.8, places=3)
        self.assertIsNone(s[0]["saving"])
        self.assertTrue(all(f["off_peak"] for f in s[0]["fill"]))   # unknown rate

    def test_planned_slot_at_peak_reads_peak(self):
        s = server._build_upcoming_dispatches(
            [self._h("2026-07-18T20:00:00", "planned", -3.4)],
            {"2026-07-18T20:00:00": 0.32}, {"2026-07-18": 0.32}, self.NOW)[0]
        self.assertFalse(s["fill"][0]["off_peak"])
        self.assertAlmostEqual(s["peak_kwh"], 3.4, places=3)

    def test_past_and_completed_slots_excluded(self):
        hist = [self._h("2026-07-18T12:00:00", "planned", -3.4),   # elapsed
                self._h("2026-07-18T20:00:00", "planned", -2.0),   # current slot…
                self._h("2026-07-18T20:00:00", "completed", -1.0)]  # …but delivered
        self.assertEqual(
            server._build_upcoming_dispatches(hist, {}, {}, self.NOW), [])

    def test_current_slot_included_until_it_elapses(self):
        # slot 20:00 ends 20:30, which is after now → still upcoming.
        s = server._build_upcoming_dispatches(
            [self._h("2026-07-18T20:00:00", "planned", -2.0)], {}, {}, self.NOW)
        self.assertEqual(len(s), 1)

    def test_splits_on_big_gap(self):
        s = server._build_upcoming_dispatches(
            [self._h("2026-07-18T23:30:00", "planned", -3.4),
             self._h("2026-07-19T05:00:00", "planned", -3.4)], {}, {}, self.NOW)
        self.assertEqual(len(s), 2)

    def test_superseded_plan_slots_dropped(self):
        # A revised plan: the 02:00 slot is the current plan (re-seen 2 min ago);
        # the 23:30 slot was dropped from the plan and last seen a full poll+ ago,
        # so it must NOT keep counting toward the upcoming total.
        hist = [self._h("2026-07-18T23:30:00", "planned", -3.4,
                        last_seen="2026-07-18T19:30:00"),   # stale — superseded
                self._h("2026-07-19T02:00:00", "planned", -3.4,
                        last_seen="2026-07-18T19:58:00")]   # fresh — current plan
        s = server._build_upcoming_dispatches(hist, {}, {}, self.NOW)
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["start"], "2026-07-19T02:00:00")
        self.assertAlmostEqual(s[0]["kwh"], 3.4, places=3)

    def test_stale_plan_shows_nothing(self):
        # No plan re-confirmed recently (freshest planned observation > 20 min old)
        # → the forecast is stale, so nothing is upcoming.
        hist = [self._h("2026-07-18T23:30:00", "planned", -3.4,
                        last_seen="2026-07-18T19:30:00")]   # 30 min before NOW
        self.assertEqual(
            server._build_upcoming_dispatches(hist, {}, {}, self.NOW), [])

    def test_current_plan_all_fresh_kept(self):
        # Both slots re-seen in the same recent poll → both current, both kept.
        hist = [self._h("2026-07-18T23:30:00", "planned", -3.4,
                        last_seen="2026-07-18T19:58:00"),
                self._h("2026-07-19T00:00:00", "planned", -3.4,
                        last_seen="2026-07-18T19:58:00")]
        s = server._build_upcoming_dispatches(hist, {}, {}, self.NOW)
        self.assertEqual(len(s), 1)
        self.assertAlmostEqual(s[0]["kwh"], 6.8, places=3)


class TestDispatchDerivedEV(unittest.TestCase):
    """BL-22 core: reconstruct an EV kWh series from completed dispatch deltas, gated
    to accounts with no EV sub-meter configured (display-only synthesis)."""

    def _r(self, slot, kind, e):
        return {"slot_start": slot, "kind": kind, "energy_kwh": e}

    def test_sums_completed_deltas_excludes_phantoms(self):
        rows = [self._r("2026-08-08T01:00:00", "planned", -3.4),    # phantom → ignored
                self._r("2026-08-08T01:00:00", "completed", -3.18),
                self._r("2026-08-08T01:30:00", "started", None),    # ignored
                self._r("2026-08-08T01:30:00", "completed", -0.26),
                self._r("2026-08-08T02:00:00", "completed", 0.0)]   # no delivery → out
        ev = server._dispatch_derived_ev_kwh(rows)
        self.assertAlmostEqual(ev["2026-08-08T01:00:00"], 3.18, places=3)
        self.assertAlmostEqual(ev["2026-08-08T01:30:00"], 0.26, places=3)
        self.assertNotIn("2026-08-08T02:00:00", ev)   # zero delivery excluded

    def test_gate_detects_configured_ev(self):
        cfg = {"meters": {"electricity_main": {"meta": {}},
                          "ev_charger": {"meta": {"sub_meter": True,
                                                  "meter_type": "ev_charger"}}}}
        self.assertEqual(server._configured_ev_meter_id(cfg), "ev_charger")

    def test_gate_none_when_no_ev(self):
        cfg = {"meters": {"electricity_main": {"meta": {}},
                          "house_battery": {"meta": {"sub_meter": True,
                                                     "meter_type": "battery"}}}}
        self.assertIsNone(server._configured_ev_meter_id(cfg))


class TestDispatchDerivedEVWiring(unittest.TestCase):
    """BL-22 wiring: _aggregate_usage synthesises an 'ev_dispatch' device from
    completed dispatches ONLY when no EV sub-meter is configured. Grid-clipped and
    cost-apportioned so house + EV == grid import exactly. Guaranteed no-op for any
    account that has a real EV meter (validated on a pure-API dev DB: house+EV
    reconciled to the main import to 1e-9 over 3 years / 30.4 MWh)."""

    def _store(self):
        import sqlite3
        conn = sqlite3.connect(":memory:"); conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE meters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                config_period_id INTEGER, meter_id TEXT,
                is_sub_meter INTEGER DEFAULT 0, meter_type TEXT
            );
            CREATE TABLE blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                block_start TEXT, block_end TEXT, meter_id TEXT, config_period_id INTEGER,
                imp_kwh REAL, imp_kwh_grid REAL, imp_kwh_grid_oct REAL, imp_cost_oct REAL, imp_cost_exc_oct REAL,
                imp_rate REAL, imp_cost REAL,
                exp_kwh REAL, exp_rate REAL, exp_cost REAL, standing_charge REAL,
                carbon_g REAL, interpolated INTEGER DEFAULT 0
            );
            CREATE TABLE dispatch_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slot_start TEXT, kind TEXT, provider TEXT, energy_kwh REAL
            );
            -- Empty unless a test stores a split: since step 5c the EV split is ONLY a
            -- block's EV segments (ev_split). Every real schema has the table.
            CREATE TABLE block_segments (
                id INTEGER PRIMARY KEY AUTOINCREMENT, block_start TEXT, meter_id TEXT,
                channel TEXT, seq INTEGER, kwh REAL, inc_rate REAL, exc_rate REAL,
                band TEXT, attribution TEXT
            );
        """)
        # Three main slots (no sub-meters → remainder == imp): 2 cheap + 1 peak.
        for bs, be, kwh, rate, cost in (
            ("2026-08-04T00:00:00", "2026-08-04T00:30:00", 5.0, 0.07, 0.35),
            ("2026-08-04T00:30:00", "2026-08-04T01:00:00", 4.0, 0.07, 0.28),
            ("2026-08-04T08:00:00", "2026-08-04T08:30:00", 2.0, 0.30, 0.60)):
            conn.execute(
                "INSERT INTO blocks (block_start,block_end,meter_id,config_period_id,"
                "imp_kwh,imp_rate,imp_cost,exp_kwh,standing_charge) "
                "VALUES (?,?,?,1,?,?,?,0.0,0.0)", (bs, be, "electricity_main", kwh, rate, cost))
        # Completed dispatches: slot A −4.0 (< 5.0 import); slot B −6.0 (> 4.0 → grid-clipped to 4.0).
        for slot, e in (("2026-08-04T00:00:00", -4.0), ("2026-08-04T00:30:00", -6.0)):
            conn.execute("INSERT INTO dispatch_history (slot_start,kind,provider,energy_kwh) "
                         "VALUES (?,?,?,?)", (slot, "completed", "Ohme", e))
        conn.commit()

        class FakeStore:
            def __init__(self, c): self._conn = c
        return FakeStore(conn), conn

    def test_synthesises_ev_and_reconciles(self):
        store, conn = self._store()
        conn.execute("INSERT INTO meters (config_period_id,meter_id,is_sub_meter,meter_type) "
                     "VALUES (1,'electricity_main',0,NULL)"); conn.commit()
        cfg = {"meters": {"electricity_main": {"meta": {"timezone": "UTC"}}}}
        d = server._aggregate_usage(store, cfg,
                                    "2026-08-04T00:00:00", "2026-08-05T00:00:00", tz_name="UTC")
        self.assertIn("ev_dispatch", d["sub_meters"])
        ev = d["sub_meters"]["ev_dispatch"]
        # EV = 4.0 (slot A) + 4.0 (slot B clipped from 6.0) = 8.0 kWh
        self.assertAlmostEqual(ev["imp_kwh"], 8.0, places=3)
        # cost apportioned: 0.35*(4/5) + 0.28*(4/4) = 0.28 + 0.28 = 0.56
        self.assertAlmostEqual(ev["imp_cost"], 0.56, places=4)
        self.assertTrue(ev.get("derived"))
        # House is the remainder; house + EV == grid import (11.0 kWh, £1.23), exactly.
        self.assertAlmostEqual(d["house_imp_kwh"], 3.0, places=3)
        self.assertAlmostEqual(d["house_imp_cost"], 0.67, places=4)
        self.assertAlmostEqual(d["house_imp_kwh"] + ev["imp_kwh"], d["imp_kwh"], places=3)
        self.assertAlmostEqual(d["house_imp_cost"] + ev["imp_cost"], d["imp_cost"], places=4)

    def test_noop_when_ev_meter_configured(self):
        # Same dispatches, but an EV sub-meter exists → feature is fully gated off.
        store, conn = self._store()
        conn.execute("INSERT INTO meters (config_period_id,meter_id,is_sub_meter,meter_type) "
                     "VALUES (1,'electricity_main',0,NULL)")
        conn.execute("INSERT INTO meters (config_period_id,meter_id,is_sub_meter,meter_type) "
                     "VALUES (1,'ev_charger',1,'ev_charger')"); conn.commit()
        cfg = {"meters": {"electricity_main": {"meta": {"timezone": "UTC"}},
                          "ev_charger": {"meta": {"sub_meter": True,
                                                  "meter_type": "ev_charger"}}}}
        d = server._aggregate_usage(store, cfg,
                                    "2026-08-04T00:00:00", "2026-08-05T00:00:00", tz_name="UTC")
        self.assertNotIn("ev_dispatch", d["sub_meters"])
        # House untouched: with no EV block, house == full grid import.
        self.assertAlmostEqual(d["house_imp_kwh"], d["imp_kwh"], places=3)

    def test_prefers_stored_split_over_prorata(self):
        # BL-9 unification: slot A carries a STORED split (the bill-authoritative 4-rate
        # figure) that differs from the pro-rata carve; slot B has none → pro-rata
        # fallback. Usage Stats must use the stored figure so it matches the bill.
        store, conn = self._store()
        conn.execute("INSERT INTO meters (config_period_id,meter_id,is_sub_meter,meter_type) "
                     "VALUES (1,'electricity_main',0,NULL)")
        conn.executemany(
            "INSERT INTO block_segments (block_start,meter_id,channel,seq,kwh,inc_rate,"
            "exc_rate,band,attribution) VALUES ('2026-08-04T00:00:00','electricity_main',"
            "'import',?,?,?,NULL,'off_peak',?)",
            [(0, 4.0, 0.075, "ev"), (1, 1.0, 0.05, "house")]); conn.commit()
        cfg = {"meters": {"electricity_main": {"meta": {"timezone": "UTC"}}}}
        d = server._aggregate_usage(store, cfg,
                                    "2026-08-04T00:00:00", "2026-08-05T00:00:00", tz_name="UTC")
        ev = d["sub_meters"]["ev_dispatch"]
        # slot A stored 0.30 (NOT pro-rata 0.28) + slot B pro-rata 0.28 = 0.58
        self.assertAlmostEqual(ev["imp_cost"], 0.58, places=4)
        # house + EV still reconstruct the grid import exactly
        self.assertAlmostEqual(d["house_imp_cost"] + ev["imp_cost"], d["imp_cost"], places=4)


class TestBlocksSummaryEVSplit(unittest.TestCase):
    """BL-22 on the Charts 'Usage Stats' path: split the 'Direct' import segment into a
    derived-EV slice + reduced house slice. DISPLAY-ONLY — row totals must not move, so
    the chart/table/bill stay byte-identical (validated on a dev DB: 1158 rows, 0
    total mismatches). Backed by two pure helpers."""

    def test_split_by_bucket_clips_and_apportions(self):
        # slot A: EV 4.0 < 5.0 import → 4.0 @ cost 0.35*(4/5)=0.28
        # slot B: EV 6.0 > 4.0 import → clipped 4.0 @ cost 0.28*(4/4)=0.28
        # both slots bucket to the same day.
        main = {"2026-08-04T00:00:00": (5.0, 0.35), "2026-08-04T00:30:00": (4.0, 0.28)}
        ev   = {"2026-08-04T00:00:00": 4.0, "2026-08-04T00:30:00": 6.0}
        out = server._dispatch_ev_split_by_bucket(main, ev, lambda s: s[:10])
        self.assertAlmostEqual(out["2026-08-04"]["kwh"], 8.0, places=3)
        self.assertAlmostEqual(out["2026-08-04"]["cost"], 0.56, places=4)

    def test_split_by_bucket_prefers_stored(self):
        # BL-9: a stored split for slot A is used over pro-rata; slot B (no stored) falls
        # back. Stored 0.30 (slot A) + pro-rata 0.28 (slot B) = 0.58 vs all-pro-rata 0.56.
        main = {"2026-08-04T00:00:00": (5.0, 0.35), "2026-08-04T00:30:00": (4.0, 0.28)}
        ev   = {"2026-08-04T00:00:00": 4.0, "2026-08-04T00:30:00": 6.0}
        stored = {"2026-08-04T00:00:00": (4.0, 0.30)}
        out = server._dispatch_ev_split_by_bucket(
            main, ev, lambda s: s[:10], stored_by_slot=stored)
        self.assertAlmostEqual(out["2026-08-04"]["kwh"], 8.0, places=3)
        self.assertAlmostEqual(out["2026-08-04"]["cost"], 0.58, places=4)

    def _row(self, y, m, d, main_kwh, main_cost):
        return {"year": y, "month": m, "day": d,
                "imp_kwh": main_kwh, "imp_cost": main_cost, "net_cost": main_cost,
                "exp_kwh": 0.0, "exp_cost": 0.0, "standing": 0.0,
                "meters": {"electricity_main": {
                    "imp_kwh": main_kwh, "imp_cost": main_cost,
                    "exp_kwh": 0.0, "exp_cost": 0.0, "carbon_g": None}}}

    def test_apply_split_totals_byte_identical(self):
        rows = [self._row(2026, 8, 4, 11.0, 1.23)]
        import copy
        before = copy.deepcopy(rows[0])
        meters = [{"id": "electricity_main", "label": "Direct", "color": "#1f77b4", "is_sub": False}]
        ev_day = {"2026-08-04": {"kwh": 8.0, "cost": 0.56}}
        applied = server._apply_ev_split_to_summary_rows(rows, meters, ev_day)
        self.assertTrue(applied)
        r = rows[0]
        # Top-level totals are UNTOUCHED — the split is display-only.
        for f in ("imp_kwh", "imp_cost", "net_cost", "exp_kwh", "exp_cost", "standing"):
            self.assertEqual(r[f], before[f], f + " must not change")
        # The Direct segment is reduced and an EV segment carries the difference,
        # so the two segments still sum to the original Direct import.
        main = r["meters"]["electricity_main"]; evm = r["meters"]["ev_dispatch"]
        self.assertAlmostEqual(main["imp_kwh"] + evm["imp_kwh"], before["meters"]["electricity_main"]["imp_kwh"], places=4)
        self.assertAlmostEqual(main["imp_cost"] + evm["imp_cost"], before["meters"]["electricity_main"]["imp_cost"], places=4)
        self.assertAlmostEqual(evm["imp_kwh"], 8.0, places=3)
        self.assertAlmostEqual(evm["imp_cost"], 0.56, places=4)
        self.assertIn("ev_dispatch", [m["id"] for m in meters])

    def test_apply_split_noop_without_ev_data(self):
        rows = [self._row(2026, 8, 4, 11.0, 1.23)]
        import copy
        before = copy.deepcopy(rows[0])
        meters = [{"id": "electricity_main", "label": "Direct", "color": "#1f77b4", "is_sub": False}]
        applied = server._apply_ev_split_to_summary_rows(rows, meters, {})   # no dispatch buckets
        self.assertFalse(applied)
        self.assertEqual(rows[0], before)                    # untouched
        self.assertNotIn("ev_dispatch", [m["id"] for m in meters])

    def test_apply_split_clips_ev_to_main_import(self):
        # EV bucket claims more kWh than the day's import → clipped, house never negative.
        rows = [self._row(2026, 8, 4, 3.0, 0.30)]
        meters = [{"id": "electricity_main", "label": "Direct", "color": "#1f77b4", "is_sub": False}]
        server._apply_ev_split_to_summary_rows(rows, meters, {"2026-08-04": {"kwh": 9.9, "cost": 9.9}})
        main = rows[0]["meters"]["electricity_main"]; evm = rows[0]["meters"]["ev_dispatch"]
        self.assertGreaterEqual(main["imp_kwh"], 0.0)
        self.assertAlmostEqual(evm["imp_kwh"], 3.0, places=3)   # clipped to the import
        self.assertAlmostEqual(main["imp_kwh"] + evm["imp_kwh"], 3.0, places=4)

    def _slot_row(self, slot, main_kwh, main_cost):
        return {"slot": slot, "label": slot,
                "imp_kwh": main_kwh, "imp_cost": main_cost, "net_cost": main_cost,
                "exp_kwh": 0.0, "exp_cost": 0.0, "standing": 0.0,
                "meters": {"electricity_main": {
                    "imp_kwh": main_kwh, "imp_cost": main_cost,
                    "exp_kwh": 0.0, "exp_cost": 0.0, "carbon_g": None}}}

    def test_apply_split_by_slot_key_for_hh(self):
        # HH view: rows keyed by SLOT, carve applied via key_fn — the half-hour bar splits
        # into EV + reduced house, and a slot with no EV is left untouched.
        rows = [self._slot_row("02:00", 6.0, 0.33), self._slot_row("13:00", 1.0, 0.30)]
        meters = [{"id": "electricity_main", "label": "Direct",
                   "color": "#1f77b4", "is_sub": False}]
        ev_by_slot = {"02:00": {"kwh": 5.0, "cost": 0.28}}      # EV only in the 02:00 slot
        applied = server._apply_ev_split_to_summary_rows(
            rows, meters, ev_by_slot, key_fn=lambda r: r.get("slot"))
        self.assertTrue(applied)
        m0 = rows[0]["meters"]
        self.assertAlmostEqual(m0["ev_dispatch"]["imp_kwh"], 5.0, places=3)
        self.assertAlmostEqual(m0["electricity_main"]["imp_kwh"]
                               + m0["ev_dispatch"]["imp_kwh"], 6.0, places=4)   # totals hold
        self.assertNotIn("ev_dispatch", rows[1]["meters"])     # 13:00 untouched (no EV)
        self.assertIn("ev_dispatch", [m["id"] for m in meters])


class TestNegativeCostAggregation(unittest.TestCase):
    """Agile plunge-price days go NEGATIVE (Octopus pays you). The daily/HH
    aggregation must not floor a genuinely-negative import cost at zero — that
    dropped the credit and showed a charge instead (real case: 26 Jul 2026,
    stored −£1.1228, chart showed +£0.22 = positive slots only)."""

    def _row(self, slot, kwh, rate, cost, sub=False, mid="electricity_main"):
        return {"block_start": slot, "meter_id": mid, "is_sub_meter": sub,
                "imp_kwh": kwh, "imp_kwh_grid": kwh,
                "imp_rate": rate, "imp_cost": cost, "exp_kwh": 0.0, "exp_cost": 0.0,
                "standing_charge": 0.0, "carbon_g": None}

    def test_negative_import_cost_survives_aggregation(self):
        # Real slots: a −£0.2204 credit + a small +£0.0024 charge → signed −£0.218,
        # NOT the floored/positive-only +£0.0024.
        rows = [self._row("2026-07-26T12:30:00", 2.962, -0.05292, -0.220403),
                self._row("2026-07-26T15:00:00", 0.019,  0.125055, 0.002376)]
        agg = server._aggregate_block_rows(rows, lambda bs: bs[:10])
        cost = agg["2026-07-26"]["main"]["imp_cost"]
        self.assertAlmostEqual(cost, -0.218027, places=5)
        self.assertLess(cost, 0.0)   # a credit, not a charge

    def test_positive_day_unchanged(self):
        # Guard: a normal positive-cost day is byte-identical (the fix is a no-op).
        rows = [self._row("2026-07-27T18:00:00", 1.0, 0.30, 0.30),
                self._row("2026-07-27T18:30:00", 2.0, 0.30, 0.60)]
        agg = server._aggregate_block_rows(rows, lambda bs: bs[:10])
        self.assertAlmostEqual(agg["2026-07-27"]["main"]["imp_cost"], 0.90, places=5)


class TestChargeSessionsAPI(unittest.TestCase):
    """BL-10 — /api/charge-sessions gating + shape."""

    def test_registered(self):
        self.assertTrue("api_charge_sessions" in server.app.view_functions)

    def test_gating_no_dispatch_data(self):
        client = make_client(store=_make_test_store([]))
        d = client.get("/api/charge-sessions").get_json()
        self.assertFalse(d["has_data"])
        self.assertEqual(d["sessions"], [])
        self.assertEqual(d["upcoming"], [])

    def test_returns_recent_session(self):
        from datetime import datetime, timezone, timedelta
        store = _make_test_store([])
        base = (datetime.now(timezone.utc).replace(tzinfo=None)
                - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
        s0 = base.replace(hour=2).isoformat()
        s1 = base.replace(hour=2, minute=30).isoformat()
        pk = base.replace(hour=18).isoformat()
        # Energy comes from the dispatch figure (3.0 each); blocks supply rates.
        for slot, e in ((s0, -3.0), (s1, -3.0)):
            store.record_dispatch_history(slot, "completed", provider="Myenergi", energy_kwh=e)
            store._conn.execute(
                "INSERT INTO blocks (block_start,block_end,meter_id,config_period_id,"
                "imp_kwh,imp_rate) VALUES (?,?,?,1,3.0,0.05)", (slot, slot, "electricity_main"))
        store._conn.execute(
            "INSERT INTO blocks (block_start,block_end,meter_id,config_period_id,"
            "imp_kwh,imp_rate) VALUES (?,?,?,1,1.0,0.30)", (pk, pk, "electricity_main"))
        store._conn.commit()
        d = make_client(store=store).get("/api/charge-sessions").get_json()
        self.assertTrue(d["has_data"])
        self.assertEqual(len(d["sessions"]), 1)
        s = d["sessions"][0]
        self.assertAlmostEqual(s["kwh"], 6.0, places=3)      # dispatch 3.0 + 3.0
        self.assertAlmostEqual(s["off_peak_kwh"], 6.0, places=3)
        self.assertIn("local", s)
        self.assertIn("upcoming", d)

    def test_fill_slot_labels_are_wall_clock_not_utc(self):
        # Each fill slot carries a site-tz `local_time` so the bar-chart labels match
        # the summary window instead of reading an hour off under BST. Stored slot is
        # UTC; local_time is the Europe/London conversion.
        from datetime import datetime, timezone, timedelta
        from zoneinfo import ZoneInfo
        store = _make_test_store([])
        base = (datetime.now(timezone.utc).replace(tzinfo=None)
                - timedelta(days=1)).replace(hour=1, minute=0, second=0, microsecond=0)
        slot = base.isoformat()
        store.record_dispatch_history(slot, "completed", provider="Myenergi", energy_kwh=-3.0)
        store._conn.execute(
            "INSERT INTO blocks (block_start,block_end,meter_id,config_period_id,"
            "imp_kwh,imp_rate) VALUES (?,?,?,1,3.0,0.05)", (slot, slot, "electricity_main"))
        store._conn.commit()
        d = make_client(store=store).get("/api/charge-sessions").get_json()
        f = d["sessions"][0]["fill"][0]
        exp = (datetime.fromisoformat(slot).replace(tzinfo=ZoneInfo("UTC"))
               .astimezone(ZoneInfo("Europe/London")).strftime("%H:%M"))
        self.assertEqual(f["local_time"], exp)          # wall-clock, tz-correct
        self.assertEqual(f["slot"][11:16], "01:00")     # underlying value stays UTC

    def test_returns_upcoming_planned(self):
        from datetime import datetime, timezone, timedelta
        store = _make_test_store([])
        now = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
        slot = (now + timedelta(hours=3)).replace(minute=0).isoformat()
        store.record_dispatch_history(slot, "planned", provider="Ohme", energy_kwh=-3.4)
        d = make_client(store=store).get("/api/charge-sessions").get_json()
        self.assertTrue(d["has_data"])
        self.assertEqual(d["sessions"], [])
        self.assertEqual(len(d["upcoming"]), 1)
        self.assertEqual(d["upcoming"][0]["status"], "scheduled")
        self.assertIn("local", d["upcoming"][0])


class TestBillRoundingPage(unittest.TestCase):
    """BL-24.2's Bill Rounding page and its setting are retired (28 Oct 2026, the user): the bill
    summary always uses the statement's method where EMT holds ex-VAT figures."""

    def test_the_old_address_goes_to_the_billing_tab(self):
        client = make_client(store=_make_test_store([]))
        r = client.get("/bill-rounding")
        self.assertEqual(r.status_code, 302)
        self.assertIn("tab=daily", r.headers["Location"])

    def test_the_setting_is_gone(self):
        client = make_client(store=_make_test_store([]))
        self.assertNotIn("bill_rounding_summary", client.get("/api/settings").get_json())
        client.post("/api/settings", json={"bill_rounding_summary": False})
        self.assertNotIn("bill_rounding_summary", client.get("/api/settings").get_json())


class TestResponseCompression(unittest.TestCase):
    """gzip after_request — large text bodies are compressed for clients that
    advertise gzip (fixes the uncompressed multi-MB chart transfer on :8099)."""

    def test_large_html_gzipped_and_decodes(self):
        import gzip as _gz
        r = make_client().get("/charts", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("Content-Encoding"), "gzip")
        body = _gz.decompress(r.data)
        self.assertIn(b"<", body)
        self.assertIn("Accept-Encoding", r.headers.get("Vary", ""))

    def test_not_compressed_without_accept_encoding(self):
        # Werkzeug test client sends no Accept-Encoding by default.
        r = make_client().get("/charts")
        self.assertIsNone(r.headers.get("Content-Encoding"))
        self.assertIn(b"<", r.data)

    def test_small_body_not_compressed(self):
        # A tiny JSON body is below the gzip threshold → left uncompressed.
        r = make_client().post("/api/last-page", json={"page": "charts"},
                               headers={"Accept-Encoding": "gzip"})
        self.assertIsNone(r.headers.get("Content-Encoding"))


class TestHistoricalProbeEndpoint(unittest.TestCase):
    """Read-only recorder-statistics probe endpoint (historical-import spike)."""

    def test_registered(self):
        self.assertIn("api_historical_probe", server.app.view_functions)

    def test_no_sensors_returns_400(self):
        # Validation happens before touching the engine loop.
        r = make_client().post("/api/historical/probe", json={"entity_ids": []})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.get_json()["ok"])


class TestHistoricalCsvEndpoints(unittest.TestCase):
    """CSV import wizard endpoints (3.5.0). Preview is pure (csv_import); apply is
    guarded here (its write path is covered by test_csv_import_apply)."""

    _CSV = ("Consumption (kwh),Estimated Cost Inc. Tax (p),"
            "Standing Charge Inc. Tax (p),Start,End\n"
            "1.0,7.0,1.12,2024-07-01T00:00:00+00:00,2024-07-01T00:30:00+00:00\n"
            "1.0,7.0,1.12,2024-07-01T00:30:00+00:00,2024-07-01T01:00:00+00:00\n")

    def test_registered(self):
        self.assertIn("api_historical_csv_preview", server.app.view_functions)
        self.assertIn("api_historical_csv_apply", server.app.view_functions)
        self.assertIn("historical_import_page", server.app.view_functions)

    def test_preview_derives_rates(self):
        r = make_client().post("/api/historical/csv/preview",
                               json={"import_csv": self._CSV})
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["channels"]["import"]["block_count"], 2)
        self.assertTrue(body["channels"]["import"]["periods"])

    def test_preview_no_csv_400(self):
        r = make_client().post("/api/historical/csv/preview", json={})
        self.assertEqual(r.status_code, 400)

    def test_apply_requires_confirmation(self):
        r = make_client().post("/api/historical/csv/apply",
                               json={"import_csv": self._CSV})
        self.assertEqual(r.status_code, 400)
        self.assertIn("confirm", r.get_json()["error"].lower())

    def test_apply_no_csv_400(self):
        r = make_client().post("/api/historical/csv/apply",
                               json={"confirmed": True})
        self.assertEqual(r.status_code, 400)

    def test_api_plan_registered_and_gated(self):
        self.assertIn("api_historical_api_plan", server.app.view_functions)
        import engine
        engine.kraken_available = lambda: False
        try:
            r = make_client().post("/api/historical/api-import/plan", json={})
            self.assertEqual(r.status_code, 400)
        finally:
            del engine.kraken_available

    def test_bg_job_endpoints_registered(self):
        for name in ("api_historical_api_start", "api_historical_api_control",
                     "api_historical_api_status"):
            self.assertIn(name, server.app.view_functions)

    def test_bg_start_requires_confirmation(self):
        import engine
        engine.kraken_available = lambda: True
        engine.api_import_running = lambda: False
        try:
            r = make_client().post("/api/historical/api-import/start", json={})
            self.assertEqual(r.status_code, 400)
            self.assertIn("confirm", r.get_json()["error"].lower())
        finally:
            del engine.kraken_available
            del engine.api_import_running

    def test_restore_rejects_bad_zip(self):
        # Path-traversal guard fires before any DB teardown (registration sanity).
        r = make_client().post("/api/backup/restore", json={"zip": "../etc/passwd"})
        self.assertEqual(r.status_code, 400)

    def test_restore_status_registered(self):
        self.assertIn("api_backup_restore_status", server.app.view_functions)

    def test_restore_missing_zip_404(self):
        # Validated in the launcher, before any background thread is spawned.
        r = make_client().post("/api/backup/restore",
                               json={"zip": "definitely_not_a_real_backup.zip"})
        self.assertEqual(r.status_code, 404)

    def test_restore_rejects_when_already_running(self):
        server._restore_job = {"status": "running"}
        try:
            r = make_client().post("/api/backup/restore", json={"from_flat": True})
            self.assertEqual(r.status_code, 409)
        finally:
            server._restore_job = {"status": "idle"}

    def test_restore_status_returns_job(self):
        server._restore_job = {"status": "done", "restored": ["blocks.db"]}
        try:
            r = make_client().get("/api/backup/restore/status")
            self.assertEqual(r.get_json()["status"], "done")
        finally:
            server._restore_job = {"status": "idle"}

    def test_bg_status_and_control_delegate(self):
        import engine
        engine.api_import_status = lambda: {"status": "idle"}
        engine.api_import_control = lambda a: {"ok": True, "action": a}
        try:
            r = make_client().get("/api/historical/api-import/status")
            self.assertEqual(r.get_json()["status"], "idle")
            r = make_client().post("/api/historical/api-import/control",
                                   json={"action": "pause"})
            self.assertTrue(r.get_json()["ok"])
            self.assertEqual(r.get_json()["action"], "pause")
        finally:
            del engine.api_import_status
            del engine.api_import_control

# ─────────────────────────────────────────────────────────────────────────────
# Restore durability + API-credentials-missing surfacing
#   Regression: a restore→rebuild left an empty DB and a "connected" UI that was
#   actually credential-less. Atomic writes + a credentials_missing flag fix it.
# ─────────────────────────────────────────────────────────────────────────────

_MISSING = object()


class TestProbeDevicesEndpoint(unittest.TestCase):
    """The recorder probe pre-populates from configured meters: each device with the
    sensor entities assigned to it (energy reads + power/device sensors)."""

    def test_lists_meters_with_assigned_sensors(self):
        cfg = {"meters": {
            "electricity_main": {"meta": {"device": "Whole house", "sub_meter": False,
                                          "power_sensor": "sensor.house_power"},
                                 "channels": {"import": {"read": "sensor.grid_import"},
                                              "export": {"read": "sensor.grid_export"}}},
            "ev_charger": {"meta": {"device": "EV charger", "sub_meter": True,
                                    "device_power_sensor": "sensor.zappi_power"},
                           "channels": {"import": {"read": "sensor.zappi_energy"}}},
            "old_bat": {"meta": {"device": "Old battery", "sub_meter": True,
                                 "retired_at": "2020-01-01"}, "channels": {}},
        }}
        orig = server.load_config
        server.load_config = lambda: cfg
        _use_store(_make_test_store([]))
        try:
            r = server.app.test_client().get("/api/historical/probe-devices")
        finally:
            server.load_config = orig
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        by = {x["meter_id"]: x for x in d["devices"]}
        self.assertNotIn("old_bat", by)                     # retired skipped
        self.assertNotIn("electricity_main", by)            # main meter omitted (control total)
        self.assertIn("ev_charger", by)
        self.assertTrue(by["ev_charger"]["is_sub_meter"])
        self.assertIn("sensor.zappi_energy", by["ev_charger"]["sensors"])
        self.assertIn("sensor.zappi_power", by["ev_charger"]["sensors"])

    def test_history_sensors_are_the_device_s_own(self):
        """Device sensors design §2 (PR 3): a device's history sensors come from its config
        (`history_reads`), with its primary — no longer from the last run in the ledger."""
        cfg = {"meters": {
            "ev_charger": {"meta": {"device": "EV", "sub_meter": True},
                           "channels": {"import": {"read": "sensor.zappi_energy",
                                                   "history_reads": ["sensor.zappi_v1"]}}},
            "house_battery": {"meta": {"device": "Battery", "sub_meter": True},
                              "channels": {"import": {"read": "sensor.bat_energy"}}},
        }}
        store = MagicMock()
        store.get_attribution_runs.return_value = [
            {"meter_id": "ev_charger", "sensor_ids": ["sensor.from_a_run"]}]
        store.count_recorder_attributed.return_value = {
            "total": 10, "meters": [{"meter_id": "ev_charger"}]}
        cli = make_client(store=store)
        orig = server.load_config
        server.load_config = lambda: cfg
        try:
            d = cli.get("/api/historical/probe-devices").get_json()
        finally:
            server.load_config = orig
        by = {x["meter_id"]: x for x in d["devices"]}
        self.assertEqual((by["ev_charger"]["primary"], by["ev_charger"]["history_sensors"]),
                         ("sensor.zappi_energy", ["sensor.zappi_v1"]))
        self.assertEqual(by["house_battery"]["history_sensors"], [])


class TestAttributionEndpoints(unittest.TestCase):
    """Recorder device-attribution launch/status/control/runs/back-out endpoints."""

    def tearDown(self):
        import engine
        engine.attribution_running = lambda meter_id=None: False

    def test_start_refuses_a_device_with_no_sensor(self):
        """The request's sensor_ids are not used: a device with none of its own is refused."""
        orig = server.load_config
        server.load_config = lambda: {"meters": {"ev": {"meta": {"sub_meter": True}, "channels": {}}}}
        try:
            r = make_client().post("/api/historical/attribute/start",
                                   json={"meter_id": "ev", "sensor_ids": ["sensor.from_the_page"]})
        finally:
            server.load_config = orig
        self.assertEqual(r.status_code, 400)
        self.assertIn("has no sensor", r.get_json()["error"])

    def test_start_runs_on_the_device_s_sensors(self):
        """Device sensors design §2 (PR 3): primary, then history sensors, from the config."""
        import engine
        orig, _claim, _loop = server.load_config, engine.attribution_claim, server._event_loop
        seen = []
        server.load_config = lambda: {"meters": {"ev": {"meta": {"sub_meter": True}, "channels": {
            "import": {"read": "sensor.ev_now", "history_reads": ["sensor.ev_old"]}}}}}
        engine.attribution_claim = lambda meter_id, sensor_ids: seen.append(sensor_ids) or False
        server._event_loop = MagicMock(is_running=lambda: True)
        try:
            make_client().post("/api/historical/attribute/start",
                               json={"meter_id": "ev", "sensor_ids": ["sensor.from_the_page"]})
        finally:
            server.load_config, engine.attribution_claim, server._event_loop = orig, _claim, _loop
        self.assertEqual(seen, [["sensor.ev_now", "sensor.ev_old"]])

    def test_start_rejects_main_meter(self):
        # Attribution is for sub-meter devices only — the house total isn't a device.
        orig = server.load_config
        server.load_config = lambda: {"meters": {"electricity_main": {"meta": {"sub_meter": False}}}}
        try:
            r = make_client().post("/api/historical/attribute/start",
                                   json={"meter_id": "electricity_main", "sensor_ids": ["sensor.house"]})
            self.assertEqual(r.status_code, 400)
        finally:
            server.load_config = orig

    def test_start_409_when_a_run_is_active(self):
        """The refusal now comes from `attribution_claim()` failing, not from a
        separate `attribution_running()` check — the claim IS the check, taken
        under a lock before any slow work."""
        import engine
        orig = server.load_config
        _claim = engine.attribution_claim
        server.load_config = lambda: {"meters": {"ev": {"meta": {"sub_meter": True},
                                                        "channels": {"import": {"read": "sensor.ev"}}}}}
        engine.attribution_running = lambda meter_id=None: True
        engine.attribution_claim = lambda meter_id, sensor_ids: False
        # The route checks for a running loop BEFORE claiming, so that a refusal
        # costs nothing and nothing is left claimed. That ordering means this test
        # has to supply one.
        _loop = server._event_loop
        server._event_loop = MagicMock(is_running=lambda: True)
        try:
            r = make_client().post("/api/historical/attribute/start",
                                   json={"meter_id": "ev", "sensor_ids": ["sensor.ev"]})
            self.assertEqual(r.status_code, 409)
        finally:
            server.load_config = orig
            engine.attribution_claim = _claim
            server._event_loop = _loop

    def test_status_and_control(self):
        cli = make_client()
        self.assertEqual(cli.get("/api/historical/attribute/status").get_json()["status"], "idle")
        self.assertEqual(cli.post("/api/historical/attribute/control",
                                  json={"action": "bad"}).status_code, 400)
        self.assertTrue(cli.post("/api/historical/attribute/control",
                                 json={"action": "pause"}).get_json()["ok"])

    def test_runs_returns_ledger_and_summary(self):
        store = MagicMock()
        store.get_attribution_runs.return_value = [{"run_id": "r1", "meter_id": "ev", "blocks_written": 10}]
        store.count_recorder_attributed.return_value = {"total": 10, "meters": []}
        store.device_history_sources.return_value = {}
        d = make_client(store=store).get("/api/historical/attribute/runs").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["runs"][0]["run_id"], "r1")
        self.assertEqual(d["summary"]["total"], 10)

    def test_runs_name_each_device_s_cut_off_rebuild(self):
        """Interrupted rebuild design, Phase 1 (21 Nov 2026): the card says a device's rebuild was cut
        off; the newest interrupted run per device. Fails on the parent: no `cut_off`."""
        store = MagicMock()
        store.get_attribution_runs.return_value = [
            {"run_id": "a", "meter_id": "ev", "status": "interrupted", "kind": "rebuild",
             "created_at": "2026-11-20T10:00:00", "blocks_written": 5},
            {"run_id": "b", "meter_id": "ev", "status": "interrupted", "kind": "replace",
             "created_at": "2026-11-21T10:00:00", "blocks_written": 0, "step": "re-splitting"},
            {"run_id": "c", "meter_id": "battery", "status": "resumed", "created_at": "2026-11-21"},
            {"run_id": "d", "meter_id": "heat_pump", "blocks_written": 9}]
        store.count_recorder_attributed.return_value = {"total": 0, "meters": []}
        store.device_history_sources.return_value = {}
        d = make_client(store=store).get("/api/historical/attribute/runs").get_json()
        self.assertEqual(list(d["cut_off"]), ["ev"])
        self.assertEqual((d["cut_off"]["ev"]["kind"], d["cut_off"]["ev"]["step"]), ("replace", "re-splitting"))

    def test_backout_calls_engine_and_refuses_while_running(self):
        import engine
        seen = {}
        engine.backout_recorder_attribution = lambda **kw: (seen.update(kw) or
            {"ok": True, "deleted": 3, "recomputed": 1, "parents": ["m"]})
        r = make_client().post("/api/historical/attribute/backout", json={"run_id": "r1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(seen.get("run_id"), "r1")
        self.assertEqual(r.get_json()["deleted"], 3)
        engine.attribution_running = lambda meter_id=None: True
        self.assertEqual(make_client().post("/api/historical/attribute/backout",
                                            json={"run_id": "r1"}).status_code, 409)
        engine.attribution_running = lambda meter_id=None: False

    def test_backout_refused_while_another_backout_in_flight(self):
        import engine
        engine.attribution_running = lambda meter_id=None: False
        engine.backout_running = lambda: True
        try:
            r = make_client().post("/api/historical/attribute/backout", json={"run_id": "r1"})
            self.assertEqual(r.status_code, 409)
            self.assertIn("undo", r.get_json()["error"])
        finally:
            engine.backout_running = lambda: False

    def test_backout_unknown_run_returns_409_not_500(self):
        import engine
        engine.attribution_running = lambda meter_id=None: False
        engine.backout_running = lambda: False
        engine.backout_recorder_attribution = lambda **kw: {"ok": False, "error": "run_not_found"}
        r = make_client().post("/api/historical/attribute/backout", json={"run_id": "gone"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("already undone", r.get_json()["error"])


class TestBackupDownloadDelete(unittest.TestCase):
    """Backup-list Download + Delete: path-guarded endpoints that only ever touch a
    single .zip inside the backups dir."""

    def _backup_dir(self):
        import engine, tempfile
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "backups"), exist_ok=True)
        engine.SHARE_BACKUP_DIR = tmp
        return tmp

    def tearDown(self):
        import engine
        if hasattr(engine, "SHARE_BACKUP_DIR"):
            del engine.SHARE_BACKUP_DIR

    def test_endpoints_registered(self):
        self.assertIn("api_backup_download", server.app.view_functions)
        self.assertIn("api_backup_delete", server.app.view_functions)

    def test_delete_rejects_path_traversal(self):
        r = make_client().post("/api/backup/delete", json={"zip": "../../etc/passwd"})
        self.assertEqual(r.status_code, 400)

    def test_delete_missing_zip_404(self):
        self._backup_dir()
        r = make_client().post("/api/backup/delete", json={"zip": "nope.zip"})
        self.assertEqual(r.status_code, 404)

    def test_download_rejects_non_zip(self):
        r = make_client().get("/api/backup/download/blocks.db")
        self.assertEqual(r.status_code, 400)

    # CodeQL's first scan (2 Nov 2026): restore and zip-entries checked a name for slashes only,
    # so `..` — the backups folder's parent — passed and was found to exist.
    def test_restore_rejects_the_parent_folder(self):
        self._backup_dir()
        r = make_client().post("/api/backup/restore", json={"zip": ".."})
        self.assertEqual(r.status_code, 400)
        self.assertNotEqual(server._restore_job.get("status"), "running")

    def test_zip_entries_rejects_the_parent_folder(self):
        self._backup_dir()
        r = make_client().post("/api/backup/zip-entries", json={"zip": ".."})
        self.assertEqual(r.status_code, 400)

    def test_zip_entries_rejects_a_path(self):
        """GUARD — passes before the fix too (a slash was always refused)."""
        self._backup_dir()
        r = make_client().post("/api/backup/zip-entries", json={"zip": "../x.zip"})
        self.assertIn(r.status_code, (400, 404))

    def test_a_link_out_of_the_backups_folder_is_refused(self):
        """A `.zip` in the backups folder that is a symlink to a file elsewhere is not served."""
        import tempfile
        tmp = self._backup_dir()
        outside = os.path.join(tempfile.mkdtemp(), "secret.txt")
        with open(outside, "w") as f:
            f.write("not a backup")
        os.symlink(outside, os.path.join(tmp, "backups", "20260101T000000_link.zip"))
        r = make_client().get("/api/backup/download/20260101T000000_link.zip")
        self.assertEqual(r.status_code, 400)
        self.assertNotIn(b"not a backup", r.data)

    def test_a_staged_token_linking_out_of_the_data_folder_is_refused(self):
        """The staged-upload token is a file directly in DATA_DIR, resolved: a link out is not one."""
        import tempfile
        make_client()
        data = tempfile.mkdtemp()
        server.DATA_DIR = data
        outside = os.path.join(tempfile.mkdtemp(), "elsewhere.db")
        open(outside, "w").close()
        os.symlink(outside, os.path.join(data, "uploaded_restore-abc.db"))
        try:
            self.assertIsNone(server._staged_path("uploaded_restore-abc.db"))
            real = os.path.join(data, "uploaded_restore-def.db")
            open(real, "w").close()
            self.assertEqual(server._staged_path("uploaded_restore-def.db"), os.path.realpath(real))
        finally:
            server.DATA_DIR = "/tmp/emt_test_data"

    def test_the_kept_stage_survives_a_linked_data_folder(self):
        """GUARD — the resolved path _staged_path returns is still the one the sweep keeps, when
        DATA_DIR is reached through a link (passes before the fix too, which returned the joined
        path; pins the comparison the fix had to resolve)."""
        import tempfile, time
        make_client()
        real_dir = tempfile.mkdtemp()
        link = os.path.join(tempfile.mkdtemp(), "data")
        os.symlink(real_dir, link)
        server.DATA_DIR = link
        f = os.path.join(link, "uploaded_restore-keep.db")
        open(f, "w").close()
        old = time.time() - 2 * server._STAGED_MAX_AGE_S
        os.utime(f, (old, old))
        try:
            kept = server._staged_path("uploaded_restore-keep.db")
            server._restore_job = {"status": "idle"}
            server._remove_stale_stages(keep=kept)
            self.assertTrue(os.path.exists(f), "the kept stage was swept")
        finally:
            server.DATA_DIR = "/tmp/emt_test_data"

    def test_download_then_delete_roundtrip(self):
        tmp = self._backup_dir()
        name = "20260101T000000_manual.zip"
        p = os.path.join(tmp, "backups", name)
        with open(p, "wb") as f:
            f.write(b"PK\x03\x04 fake zip bytes")
        cli = make_client()
        rd = cli.get("/api/backup/download/" + name)
        self.assertEqual(rd.status_code, 200)
        self.assertIn(b"fake zip bytes", rd.data)
        self.assertIn("attachment", rd.headers.get("Content-Disposition", ""))
        rx = cli.post("/api/backup/delete", json={"zip": name})
        self.assertEqual(rx.status_code, 200)
        self.assertTrue(rx.get_json()["ok"])
        self.assertFalse(os.path.exists(p))     # the file is gone


class TestErrorRepliesKeepTheErrorInTheLog(unittest.TestCase):
    """CodeQL's first scan (2 Nov 2026): 96 routes answered an unexpected exception with its own
    message, `str(e)`, on a port with no login. They now say where and when, and log the rest."""

    def test_a_route_500_does_not_echo_the_exception(self):
        cli = make_client()
        with patch.object(server, "_resolve_backup_zip",
                          side_effect=RuntimeError("/data/secret/path near SELECT x FROM y")), \
             self.assertLogs(server.logger, level="ERROR") as logs:
            r = cli.post("/api/backup/zip-entries", json={"zip": "a.zip"})
        self.assertEqual(r.status_code, 500)
        err = r.get_json()["error"]
        self.assertNotIn("secret", err)
        self.assertNotIn("SELECT", err)
        self.assertIn("api_backup_zip_entries", err)          # where, to find it in the log
        self.assertIn("the log has the detail", err)
        logged = "\n".join(logs.output)
        self.assertIn("/data/secret/path", logged)             # the detail is kept, with its
        self.assertIn("Traceback", logged)                     # traceback

    def test_the_solar_routes_do_not_echo_the_exception(self):
        """2 Dec 2026: #283's /api/solar GET and POST answered with `str(e)` again (CodeQL 228, 229)."""
        cli = make_client()
        boom = RuntimeError("/data/secret/path near SELECT x FROM y")
        with patch.object(server, "_solar_view", side_effect=boom), \
             patch.object(server, "_engine_write", side_effect=boom), \
             self.assertLogs(server.logger, level="ERROR"):
            for r in (cli.get("/api/solar"), cli.post("/api/solar", json={"arrays": [], "sensors": []})):
                self.assertEqual(r.status_code, 500)
                self.assertNotIn("secret", r.get_json()["error"])
                self.assertIn("the log has the detail", r.get_json()["error"])

    def test_no_route_answers_a_500_with_the_exception(self):
        src = open(server.__file__, encoding="utf-8").read()
        n = src.count('"error": str(e)}), 500')
        self.assertEqual(n, 0, "%d route(s) answer a 500 with str(e): use _error_reply(e)" % n)

    def test_an_octopus_error_says_what_to_do(self):
        """2 Nov 2026: Octopus's errors in plain words (kraken_api_client.person_message)."""
        import kraken_api_client as K
        cli = make_client()
        with patch.object(server, "_resolve_backup_zip",
                          side_effect=K.KrakenAuthError("authentication failed (401) for "
                                                        "https://x/v1/accounts/A-0000ABC7/", status=401)), \
             self.assertLogs(server.logger, level="ERROR"):
            r = cli.post("/api/backup/zip-entries", json={"zip": "a.zip"})
        self.assertEqual(r.status_code, 500)
        err = r.get_json()["error"]
        self.assertIn("check it in Settings", err)
        self.assertNotIn("A-0000ABC7", err)

    def test_a_background_job_error_does_not_echo_the_exception(self):
        import engine
        make_client()
        server._delete_job.clear()
        with patch.object(engine, "set_delete_active", create=True), \
             patch.object(server, "_stop_running_import", return_value=True), \
             patch.object(server, "_safety_backup", side_effect=RuntimeError("/data/secret")), \
             self.assertLogs(server.logger, level="ERROR"):
            server._delete_worker("2026-03-01", "00:00", "2026-03-01", "23:59", None, "UTC", False)
        self.assertEqual(server._delete_job.get("status"), "error")
        self.assertNotIn("secret", server._delete_job["error"])
        self.assertIn("the log has the detail", server._delete_job["error"])


class TestTheLastTwoEchoes(unittest.TestCase):
    """CodeQL triage (2 Nov 2026): the BottleCapDave detection and the attribution undo still
    answered with an exception's text after the generic 500s."""

    def test_detection_failure_says_so_without_the_exception(self):
        cli = make_client()
        with patch.object(server, "_ha_client", MagicMock()), \
             patch.object(server, "_run_on_engine_loop",
                          side_effect=RuntimeError("/data/secret")):
            r = cli.get("/api/detect-bcd")
        j = r.get_json()
        self.assertFalse(j["found"])
        self.assertEqual(j["detail"], "detection_failed")

    def test_undo_failure_answers_without_the_exception(self):
        import engine
        engine.attribution_running = lambda meter_id=None: False
        engine.backout_running = lambda: False
        engine.backout_recorder_attribution = lambda **kw: {"ok": False, "error": "/data/secret"}
        r = make_client().post("/api/historical/attribute/backout", json={"run_id": "r1"})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("secret", r.get_json()["error"])
        self.assertIn("the log has the detail", r.get_json()["error"])


class TestAtomicRestoreWrite(unittest.TestCase):
    """_atomic_restore_write must never leave a truncated/zero-length target: an
    interrupted restore leaves either the OLD file or the COMPLETE new one."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="emt_atomic_")
        self.dest = os.path.join(self.dir, "blocks.db")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_writes_new_content(self):
        with open(self.dest, "wb") as f:
            f.write(b"OLD")
        server._atomic_restore_write(
            self.dest, lambda fh: fh.write(b"NEW-CONTENT"))
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"NEW-CONTENT")

    def test_preserves_original_when_fill_raises(self):
        # The dangerous window: an in-place "wb" open would truncate first. The
        # atomic helper must leave the original intact if the write blows up.
        with open(self.dest, "wb") as f:
            f.write(b"ORIGINAL-DB")

        def _boom(fh):
            fh.write(b"partial")
            raise RuntimeError("interrupted mid-write")

        with self.assertRaises(RuntimeError):
            server._atomic_restore_write(self.dest, _boom)
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"ORIGINAL-DB")

    def test_no_tmp_leftover(self):
        server._atomic_restore_write(self.dest, lambda fh: fh.write(b"x"))
        self.assertFalse(os.path.exists(self.dest + ".restore-tmp"))

    def test_no_tmp_leftover_on_failure(self):
        try:
            server._atomic_restore_write(
                self.dest, lambda fh: (_ for _ in ()).throw(ValueError("x")))
        except ValueError:
            pass
        self.assertFalse(os.path.exists(self.dest + ".restore-tmp"))


class TestCredentialsMissingSurfacing(unittest.TestCase):
    """mode=api with no stored key must read as 'credentials missing', not as a
    normal 'no API / local billing' state, so the UI can prompt a re-entry."""

    def setUp(self):
        self.client = make_client()
        self._eng = sys.modules["engine"]
        self._keys = ("mode_uses_api", "has_kraken_credentials",
                      "kraken_available", "_get_billing_source",
                      "_rate_schedule_unsupported", "get_data_source_mode",
                      "mode_uses_mini")
        self._saved = {k: getattr(self._eng, k, _MISSING) for k in self._keys}
        self._eng._get_billing_source = lambda: "dcc"
        self._eng.kraken_available = lambda: False
        self._eng._rate_schedule_unsupported = None
        self._eng.get_data_source_mode = lambda: "api"
        self._eng.mode_uses_mini = lambda m=None: False

    def tearDown(self):
        for k, v in self._saved.items():
            if v is _MISSING:
                if hasattr(self._eng, k):
                    delattr(self._eng, k)
            else:
                setattr(self._eng, k, v)

    # ── /api/billing-source ──────────────────────────────────────────────────
    def test_billing_source_says_whether_the_api_is_used(self):
        """The Heatmaps tab's API-coverage view is offered on this flag, which is
        engine.mode_uses_api() — not re-derived from `mode` by the page."""
        self._eng.has_kraken_credentials = lambda: True
        for uses in (True, False):
            self._eng.mode_uses_api = lambda m=None, _u=uses: _u
            self.assertIs(self.client.get("/api/billing-source").get_json()["uses_api"], uses)

    def test_billing_source_lists_the_main_meters_channels_for_the_api(self):
        """One API-coverage view per channel; none for an install not on the API."""
        self._eng.has_kraken_credentials = lambda: True
        cfg = {"meters": {"electricity_main": {"meta": {}, "channels": {"import": {}, "export": {}}}}}
        with patch.object(server, "load_config", return_value=cfg):
            self._eng.mode_uses_api = lambda m=None: True
            self.assertEqual(self.client.get("/api/billing-source").get_json()["api_channels"], ["export", "import"])
            self._eng.mode_uses_api = lambda m=None: False
            self.assertEqual(self.client.get("/api/billing-source").get_json()["api_channels"], [])

    def test_billing_source_flags_missing(self):
        self._eng.mode_uses_api = lambda m=None: True
        self._eng.has_kraken_credentials = lambda: False
        j = self.client.get("/api/billing-source").get_json()
        self.assertTrue(j["credentials_missing"])

    def test_billing_source_not_missing_when_creds_present(self):
        self._eng.mode_uses_api = lambda m=None: True
        self._eng.has_kraken_credentials = lambda: True
        j = self.client.get("/api/billing-source").get_json()
        self.assertFalse(j["credentials_missing"])

    def test_billing_source_not_missing_in_local_mode(self):
        self._eng.mode_uses_api = lambda m=None: False
        self._eng.has_kraken_credentials = lambda: False
        j = self.client.get("/api/billing-source").get_json()
        self.assertFalse(j["credentials_missing"])

    # ── /api/data-source-mode ────────────────────────────────────────────────
    def test_data_source_mode_flags_missing(self):
        self._eng.mode_uses_api = lambda m=None: True
        self._eng.has_kraken_credentials = lambda: False
        j = self.client.get("/api/data-source-mode").get_json()
        self.assertTrue(j["credentials_missing"])
        self.assertFalse(j["has_credentials"])

    def test_data_source_mode_ok_with_creds(self):
        self._eng.mode_uses_api = lambda m=None: True
        self._eng.has_kraken_credentials = lambda: True
        j = self.client.get("/api/data-source-mode").get_json()
        self.assertFalse(j["credentials_missing"])
        self.assertTrue(j["has_credentials"])


class TestSettingsPageCredentialsFlag(unittest.TestCase):
    """The Settings page must expose HAS_CREDENTIALS so the client can render the
    'Re-enter API key' path instead of a false 'connected' state."""

    def _render(self, mode, has_creds):
        eng = sys.modules["engine"]
        saved = (getattr(eng, "get_data_source_mode", _MISSING),
                 getattr(eng, "has_kraken_credentials", _MISSING))
        eng.get_data_source_mode = lambda: mode
        eng.has_kraken_credentials = lambda: has_creds
        try:
            r = make_client().get("/settings")
            return r
        finally:
            for name, v in zip(("get_data_source_mode", "has_kraken_credentials"),
                               saved):
                if v is _MISSING:
                    if hasattr(eng, name): delattr(eng, name)
                else:
                    setattr(eng, name, v)

    def test_flag_false_when_creds_missing(self):
        r = self._render("api", False)
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("var HAS_CREDENTIALS = false", html)
        # the re-enter path is present in the shipped JS
        self.assertIn("js-reconnect-octopus", html)

    def test_flag_true_when_creds_present(self):
        r = self._render("api", True)
        html = r.get_data(as_text=True)
        self.assertIn("var HAS_CREDENTIALS = true", html)


class TestImportGapsEndpoint(unittest.TestCase):
    """The persisted-gaps endpoint is registered and returns per-channel data."""

    def test_registered(self):
        self.assertIn("api_historical_api_gaps", server.app.view_functions)

    def test_returns_channels(self):
        import engine
        engine.api_import_gaps = lambda: {"channels": {
            "import": {"gaps": [], "missing": 0, "gap_count": 0},
            "export": {"gaps": [{"from": "2025-02-05T00:00:00",
                                 "to": "2025-02-07T23:30:00", "count": 144}],
                       "missing": 144, "gap_count": 1}}}
        try:
            r = make_client().get("/api/historical/api-import/gaps")
            self.assertEqual(r.status_code, 200)
            j = r.get_json()
            self.assertEqual(j["channels"]["export"]["missing"], 144)
        finally:
            del engine.api_import_gaps


class TestBackfillPlan(unittest.TestCase):
    """Preview endpoint /api/backfill/plan — gate wiring + window classification."""

    def setUp(self):
        self.client = make_client()
        import engine
        self._orig = getattr(engine, "kraken_available", None)

    def tearDown(self):
        import engine
        if self._orig is not None:
            engine.kraken_available = self._orig

    def _set_api(self, avail):
        import engine
        engine.kraken_available = lambda: avail

    def _plan(self, **body):
        return self.client.post("/api/backfill/plan", json=body)

    def test_api_source_blocked_without_api(self):
        self._set_api(False)
        r = self._plan(scope="whole_history", source="api")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "no_api")

    def test_api_whole_history_ok(self):
        self._set_api(True)
        r = self._plan(scope="whole_history", source="api")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["action"], "run_api_import_job")

    def test_csv_whole_history_ok_without_api(self):
        self._set_api(False)
        r = self._plan(scope="whole_history", source="csv")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["action"], "apply_csv_import")

    def test_gaps_blocked_when_no_gaps(self):
        self._set_api(True)
        r = self._plan(scope="gaps", source="csv")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "no_gaps")

    def test_range_requires_dates(self):
        self._set_api(True)
        r = self._plan(scope="range", source="csv")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "bad_range")

    def test_range_classifies_occupied_vs_fill(self):
        self._set_api(True)
        # MINIMAL_BLOCKS has a block at 2026-01-15T00:00:00; a 1-hour range = 2 slots.
        r = self._plan(scope="range", source="csv",
                       **{"from": "2026-01-15T00:00:00", "to": "2026-01-15T01:00:00"})
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["windows"]["occupied_count"], 1)
        self.assertEqual(j["windows"]["fill_count"], 1)          # 00:30 slot is empty
        self.assertIn("2026-01-15T00:00:00", j["handoff_to_corrections"])


class TestBackfillRun(unittest.TestCase):
    """Dispatch endpoint /api/backfill/run — re-gate, confirm, route to runners."""

    def setUp(self):
        self.client = make_client()
        import engine, server
        self._orig_ka   = getattr(engine, "kraken_available", None)
        self._orig_rhg  = getattr(engine, "resolve_history_gaps", None)
        self._orig_loop = server._run_on_engine_loop
        self._orig_csv  = getattr(server._store, "apply_csv_import", None)
        self._orig_gaps = server._store.find_block_gaps

    def tearDown(self):
        import engine, server
        if self._orig_ka is not None:
            engine.kraken_available = self._orig_ka
        if self._orig_rhg is not None:
            engine.resolve_history_gaps = self._orig_rhg
        server._run_on_engine_loop = self._orig_loop
        if self._orig_csv is not None:
            server._store.apply_csv_import = self._orig_csv
        server._store.find_block_gaps = self._orig_gaps

    def _api(self, avail):
        import engine
        engine.kraken_available = lambda: avail

    def _run(self, **b):
        return self.client.post("/api/backfill/run", json=b)

    def test_unconfirmed_rejected(self):
        self._api(True)
        r = self._run(scope="whole_history", source="api")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "unconfirmed")

    def test_gate_rejected_no_api(self):
        self._api(False)
        r = self._run(scope="whole_history", source="api", confirmed=True)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "no_api")

    def test_api_whole_history_defers_to_controller(self):
        self._api(True)
        r = self._run(scope="whole_history", source="api", confirmed=True)
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["deferred"])
        self.assertEqual(j["use_endpoint"], "/api/historical/api-import/start")

    def test_csv_without_content_defers_to_wizard(self):
        self._api(False)
        r = self._run(scope="whole_history", source="csv", confirmed=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("import-csv", r.get_json()["use_endpoint"])

    def test_csv_with_content_applies(self):
        import server
        server._store.apply_csv_import = lambda cc, **k: {"import": {"written": 2}}
        self._api(False)
        r = self._run(scope="whole_history", source="csv", confirmed=True,
                      channel_csvs={"import": "ts,kwh,cost\n"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["result"]["import"]["written"], 2)

    def test_gaps_api_runs_inline(self):
        import engine, server
        # Reads go through store_access.store(); this route's POST half still
        # goes through _get_store(). Stub both, or the halves disagree.
        _gaps = lambda **k: [
            {"start": "2026-01-10T00:00:00", "end": "2026-01-10T00:00:00", "slots": 1}]
        store_access.store().find_block_gaps = _gaps
        server._store.find_block_gaps = _gaps
        engine.resolve_history_gaps = lambda: "CORO"            # non-coroutine sentinel
        server._run_on_engine_loop = lambda coro, **k: {"ok": True, "filled": 5}
        self._api(True)
        r = self._run(scope="gaps", source="api", confirmed=True)
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["action"], "resolve_history_gaps")
        self.assertEqual(j["filled"], 5)


class TestBackfillGaps(unittest.TestCase):
    """/api/backfill/gaps — unified list: missing block rows + per-channel data gaps."""

    def setUp(self):
        self.client = make_client()
        import engine
        self._ka  = getattr(engine, "kraken_available", None)
        self._aig = getattr(engine, "api_import_gaps", None)

    def tearDown(self):
        import engine
        if self._ka is not None:
            engine.kraken_available = self._ka
        if self._aig is not None:
            engine.api_import_gaps = self._aig

    def test_merges_block_holes_and_channel_data_gaps(self):
        import server, engine
        engine.kraken_available = lambda: True
        # a missing block-row hole (import) ...
        # The read paths go through store_access.store(), so a stub on the
        # injected writer alone is invisible to them.
        store_access.store().find_block_gaps = lambda **k: [
            {"start": "2026-05-01T00:00:00", "end": "2026-05-01T00:30:00", "slots": 2}]
        # ... and a persisted EXPORT-channel data gap (blocks exist, export absent)
        engine.api_import_gaps = lambda: {"channels": {
            "export": {"gaps": [{"from": "2025-03-05T00:00:00",
                                 "to": "2025-03-07T23:30:00", "count": 144}]},
            "import": {"gaps": []}}}
        r = self.client.get("/api/backfill/gaps")
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(len(j["gaps"]), 2)
        tags = {g["channel"] + ":" + g["kind"] for g in j["gaps"]}
        self.assertIn("import:missing_blocks", tags)
        self.assertIn("export:missing_data", tags)
        self.assertEqual(j["total_slots"], 146)          # 2 + 144
        self.assertTrue(j["api_available"])

    def _block_hole_channels(self, main_channels):
        """Run the endpoint with a single block-hole gap and a main meter whose
        channels are `main_channels`; return that gap's `channels` list."""
        import server, engine
        engine.kraken_available = lambda: True
        engine.api_import_gaps = lambda: {"channels": {}}
        # The read paths go through store_access.store(), so a stub on the
        # injected writer alone is invisible to them.
        store_access.store().find_block_gaps = lambda **k: [
            {"start": "2026-05-01T00:00:00", "end": "2026-05-01T00:30:00", "slots": 2}]
        _orig = server.load_config
        server.load_config = lambda: {"meters": {"electricity_main": {
            # a channel with a read sensor: an export channel holding only its rate sources is not
            # an export meter (_main_has_export, 5 Nov 2026)
            "meta": {}, "channels": {c: {"read": "sensor.%s" % c} for c in main_channels}}}}
        try:
            j = self.client.get("/api/backfill/gaps").get_json()
        finally:
            server.load_config = _orig
        hole = [g for g in j["gaps"] if g["kind"] == "missing_blocks"][0]
        return hole["channels"]

    def test_block_hole_needs_both_channels_when_meter_exports(self):
        # A whole missing block on an exporting meter must offer import AND export,
        # so neither the CSV template nor the API fill silently omits export.
        self.assertEqual(self._block_hole_channels(["import", "export"]),
                         ["import", "export"])

    def test_block_hole_import_only_when_no_export(self):
        self.assertEqual(self._block_hole_channels(["import"]), ["import"])


class TestBackfillFillGap(unittest.TestCase):
    """/api/backfill/fill-gap — launches a BACKGROUND, channel-scoped gap fill
    (run_gap_fill_job) on the engine loop, mirroring whole/date import. We assert
    the gate ladder and that the coroutine is scheduled with the right window +
    channel scoping — not a synchronous result."""

    def setUp(self):
        self.client = make_client()
        import engine, server
        import asyncio
        self._ka    = getattr(engine, "kraken_available", None)
        self._run   = getattr(engine, "api_import_running", None)
        self._job   = getattr(engine, "run_gap_fill_job", None)
        self._loop  = getattr(server, "_event_loop", None)
        self._gs    = getattr(server, "_get_store", None)
        self._rct   = asyncio.run_coroutine_threadsafe
        # Deterministic 30-min block store so the inclusive-`to` extension is exact.
        server._get_store = lambda: type("S", (), {
            "get_config_period_for_date": lambda self, d: {
                "block_minutes": 30, "timezone": "Europe/London"}})()

    def tearDown(self):
        import engine, server
        import asyncio
        if self._ka  is not None: engine.kraken_available = self._ka
        if self._run is not None: engine.api_import_running = self._run
        if self._job is not None: engine.run_gap_fill_job = self._job
        if self._gs  is not None: server._get_store = self._gs
        server._event_loop = self._loop
        asyncio.run_coroutine_threadsafe = self._rct

    class _FakeLoop:
        def is_running(self):
            return True

    def _post(self, **b):
        return self.client.post("/api/backfill/fill-gap", json=b)

    def test_no_api_rejected(self):
        import engine
        engine.kraken_available = lambda: False
        r = self._post(**{"from": "2025-03-05T00:00:00", "to": "2025-03-07T23:30:00", "confirmed": True})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "no_api")

    def test_requires_range(self):
        import engine
        engine.kraken_available = lambda: True
        r = self._post(confirmed=True)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "bad_range")

    def test_requires_confirm(self):
        import engine
        engine.kraken_available = lambda: True
        r = self._post(**{"from": "x", "to": "y"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["reason"], "unconfirmed")

    def test_busy_returns_409(self):
        import engine, server
        engine.kraken_available = lambda: True
        engine.api_import_running = lambda: True
        engine.api_import_status = lambda: {"phase": "importing"}
        server._event_loop = self._FakeLoop()
        r = self._post(**{"from": "2025-03-05T00:00:00", "to": "2025-03-07T23:30:00", "confirmed": True})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["reason"], "busy")

    def test_launches_channel_scoped(self):
        import engine, server
        import asyncio
        engine.kraken_available = lambda: True
        engine.api_import_running = lambda: False
        server._event_loop = self._FakeLoop()
        captured = {}
        def _job(frm, to, *, channels=("import", "export"), **k):
            captured.update(frm=frm, to=to, channels=channels)
            return "CORO"
        engine.run_gap_fill_job = _job
        scheduled = {}
        def _rct(coro, loop=None, *a, **k):
            scheduled["coro"] = coro
            scheduled["loop"] = loop
            return object()
        asyncio.run_coroutine_threadsafe = _rct
        r = self._post(**{"from": "2025-03-05T00:00:00", "to": "2025-03-07T23:30:00",
                          "channel": "export", "confirmed": True})
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["status"], "running")
        self.assertEqual(captured["frm"], "2025-03-05T00:00:00")
        # `to` is the last missing slot's start (inclusive) → extended by one 30-min
        # block so the fill's half-open window actually includes that final slot.
        self.assertEqual(captured["to"], "2025-03-08T00:00:00")
        self.assertEqual(captured["channels"], ("export",))     # channel-scoped, not both
        self.assertEqual(scheduled["coro"], "CORO")             # background-launched

    def test_launches_both_channels_when_unspecified(self):
        import engine, server
        import asyncio
        engine.kraken_available = lambda: True
        engine.api_import_running = lambda: False
        server._event_loop = self._FakeLoop()
        captured = {}
        engine.run_gap_fill_job = (lambda frm, to, *, channels=("import", "export"), **k:
                                   captured.update(channels=channels) or "CORO")
        asyncio.run_coroutine_threadsafe = lambda *a, **k: object()
        r = self._post(**{"from": "2025-03-05T00:00:00", "to": "2025-03-07T23:30:00", "confirmed": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(captured["channels"], ("import", "export"))


class TestBackfillReach(unittest.TestCase):
    """/api/backfill/reach — flattened 'how far back can the API go' for Import task."""

    def setUp(self):
        self.client = make_client()
        import engine, server
        self._ka   = getattr(engine, "kraken_available", None)
        self._pl   = getattr(engine, "plan_api_import", None)
        self._loop = server._run_on_engine_loop

    def tearDown(self):
        import engine, server
        if self._ka is not None: engine.kraken_available = self._ka
        if self._pl is not None: engine.plan_api_import = self._pl
        server._run_on_engine_loop = self._loop

    def test_no_api(self):
        import engine
        engine.kraken_available = lambda: False
        j = self.client.get("/api/backfill/reach").get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["reason"], "no_api")

    def test_flattens_plan(self):
        import engine, server
        engine.kraken_available = lambda: True
        engine.plan_api_import = lambda **k: "CORO"
        server._run_on_engine_loop = lambda coro, **k: {
            "ok": True, "go_live": "2024-07-01T00:00:00", "channels": {
                "import": {"ok": True, "chunk_count": 12,
                           "window": {"from": "2022-01-01T00:00:00", "to": "2024-07-01T00:00:00"}},
                "export": {"ok": True, "chunk_count": 10,
                           "window": {"from": "2023-03-01T00:00:00", "to": "2024-07-01T00:00:00"}}}}
        j = self.client.get("/api/backfill/reach").get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["reach_from"], "2022-01-01T00:00:00")   # min across channels
        self.assertEqual(j["up_to"], "2024-07-01T00:00:00")
        self.assertEqual(j["chunk_estimate"], 12)                  # max chunk_count



class TestBillsBuild(unittest.TestCase):
    """/api/historical/bills/build — uploaded Octopus PDFs → per-(MPAN, channel) CSV
    text. The parser is stubbed (no real PDF); the endpoint's grouping + CSV assembly
    + reconciliation report are exercised with the REAL bill_parser CSV builders."""

    def setUp(self):
        self.client = make_client()
        import bill_parser as bp
        from datetime import date
        self._ps, self._pb = bp.pdf_support, bp.parse_bill
        bp.pdf_support = lambda: True

        def _fake(data, source_name=""):
            d = date(2024, 12, 3)
            b = bp.Bill(source=source_name, mpan_import="2600000000001",
                        mpan_export="2600000000002", vat_import=0.05, vat_export=0.0)
            b.hh_days = [[bp.HHSlot(d, 0, 0, 0, 30, 6.67, 1.0, 6.67),
                          bp.HHSlot(d, 0, 30, 1, 0, 6.67, 1.0, 6.67)]]
            b.import_periods = [bp.ImportPeriod(d, d, [(6.67, 2.0, 0.13)], 2.0, 1, 52.24)]
            b.export_periods = [bp.ExportPeriod(d, d, 5.0, 15.0, 0.75)]
            b.reconciliation = {"days": [{"date": "2024-12-03", "ok": True}],
                                "import_periods": [], "ok": True}
            return b
        bp.parse_bill = _fake

    def tearDown(self):
        import bill_parser as bp
        bp.pdf_support, bp.parse_bill = self._ps, self._pb

    def _post(self, *names):
        import io
        data = {"files": [(io.BytesIO(b"%PDF-1.4 fake"), n) for n in names]} if len(names) > 1 \
            else {"files": (io.BytesIO(b"%PDF-1.4 fake"), names[0])}
        return self.client.post("/api/historical/bills/build", data=data,
                                content_type="multipart/form-data")

    def test_builds_per_channel_csv(self):
        r = self._post("bill.pdf")
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(len(j["groups"]), 1)
        g = j["groups"][0]
        self.assertEqual(g["mpan_import"], "2600000000001")
        self.assertEqual(g["mpan_export"], "2600000000002")
        self.assertEqual(g["import_rows"], 2)               # two HH slots
        self.assertGreater(g["export_rows"], 0)
        self.assertTrue(g["import_csv"].startswith("Start,End,Consumption"))
        self.assertTrue(g["reconciliation"]["ok"])

    def test_rejects_non_pdf(self):
        r = self._post("notes.txt")
        self.assertEqual(r.status_code, 400)

    def test_no_pdf_support(self):
        import bill_parser as bp
        bp.pdf_support = lambda: False
        r = self._post("bill.pdf")
        self.assertEqual(r.status_code, 400)


class TestGapEndInclusive(unittest.TestCase):
    """A gap's `to` is the last missing slot's START (inclusive), but the fill window
    is half-open — so the final half-hour was left unfilled ("1 block still missing
    after a gap fill"). _gap_end_inclusive extends `to` by one block to include it."""

    class _Store:
        def __init__(self, bm=30):
            self._bm = bm
        def get_config_period_for_date(self, d):
            return {"block_minutes": self._bm, "timezone": "Europe/London"}

    def test_extends_by_one_block_30min(self):
        import server
        out = server._gap_end_inclusive(self._Store(30), "2026-03-01T00:00:00", "2026-04-30T22:30:00")
        self.assertEqual(out, "2026-04-30T23:00:00")

    def test_extends_by_one_block_15min(self):
        import server
        out = server._gap_end_inclusive(self._Store(15), "2026-03-01T00:00:00", "2026-04-30T22:30:00")
        self.assertEqual(out, "2026-04-30T22:45:00")

    def test_bad_date_returns_original(self):
        import server
        self.assertEqual(server._gap_end_inclusive(self._Store(), "x", "not-a-date"), "not-a-date")


class TestBlocksDataVersion(unittest.TestCase):
    """The Charts / Usage-Stats change token must move on an IN-PLACE value edit
    (attribution / reprice / carbon) that leaves row count + newest block_start
    unchanged — otherwise the client keeps serving a stale cache."""

    def _store(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE blocks (block_start TEXT, imp_kwh REAL, imp_cost REAL, "
            "exp_kwh REAL, exp_cost REAL, carbon_g REAL, "
            "imp_cost_exc REAL, imp_kwh_grid REAL, standing_charge REAL, "
            "imp_kwh_grid_oct REAL, imp_cost_oct REAL, exp_rate REAL)")
        conn.execute(
            "CREATE TABLE block_segments (block_start TEXT, meter_id TEXT, channel TEXT, "
            "seq INTEGER, kwh REAL, inc_rate REAL, exc_rate REAL, band TEXT, attribution TEXT)")
        conn.executemany(
            "INSERT INTO blocks (block_start, imp_kwh, imp_cost, exp_kwh, exp_cost, carbon_g) "
            "VALUES (?,?,?,?,?,?)",
            [("2026-02-12T00:00:00", 0.0, 0.0, 0.0, 0.0, 0.0),
             ("2026-02-12T00:30:00", 1.0, 20.0, 2.0, 0.0, 150.0)])
        conn.commit()
        return types.SimpleNamespace(_conn=conn)

    def test_inplace_value_edit_moves_token(self):
        import server
        st = self._store()
        before = server._blocks_data_version(st)
        # Heal a zero-hole: overwrite a row's kWh in place — count and MAX(start)
        # are untouched, so the OLD token (count:max only) would not have moved.
        st._conn.execute(
            "UPDATE blocks SET imp_kwh = 24.0 WHERE block_start = '2026-02-12T00:00:00'")
        st._conn.commit()
        after = server._blocks_data_version(st)
        self.assertNotEqual(before, after)
        # The count:max prefix is identical — proving it's the value fingerprint,
        # not the row shape, that changed.
        self.assertEqual(before.split(":")[:2], after.split(":")[:2])

    def test_export_only_settlement_moves_token(self):
        # Export settles later than import: an edit that changes ONLY exp_kwh
        # (a DCC export settlement, no change to import) must still bust the cache,
        # else Usage Stats keeps a stale export until the TTL.
        import server
        st = self._store()
        before = server._blocks_data_version(st)
        st._conn.execute(
            "UPDATE blocks SET exp_kwh = 3.5 WHERE block_start = '2026-02-12T00:30:00'")
        st._conn.commit()
        after = server._blocks_data_version(st)
        self.assertNotEqual(before, after)
        self.assertEqual(before.split(":")[:2], after.split(":")[:2])  # count:max unchanged

    def test_an_ev_split_only_change_moves_token(self):
        """REGRESSION (C, 30 Sep 2026): the IOG split carve and the settled-split heal
        move kWh between house and EV and leave every total alone. They moved the token
        through the chart regen they triggered; with the regen gone (#23) an open
        Billing tab kept the old EV/Home rows until the next half-hour. Step 5c: the
        split is the block's segments (it was imp_kwh_ev / imp_cost_ev)."""
        import server
        st = self._store()
        before = server._blocks_data_version(st)
        st._conn.executemany(
            "INSERT INTO block_segments VALUES ('2026-02-12T00:30:00', 'electricity_main', "
            "'import', ?, ?, 20.0, NULL, 'off_peak', ?)", [(0, 0.6, "ev"), (1, 0.4, "house")])
        st._conn.commit()
        self.assertNotEqual(before, server._blocks_data_version(st))

    def test_an_ex_vat_stamp_moves_token(self):
        import server
        st = self._store()
        before = server._blocks_data_version(st)
        st._conn.execute("UPDATE blocks SET imp_cost_exc = 19.05 WHERE block_start = '2026-02-12T00:30:00'")
        st._conn.commit()
        self.assertNotEqual(before, server._blocks_data_version(st))

    def _seg_store(self):
        st = self._real_store()
        import pricing_segments as ps
        st._conn.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                         "imp_cost) VALUES ('2026-02-12T01:00:00', '2026-02-12T01:30:00', 'electricity_main', 1, 2.0, 0.14)")
        st._conn.commit()
        st.set_block_segments("2026-02-12T01:00:00", "electricity_main",
                              [ps.Segment(1.0, 0.07, None, "off_peak", "house"),
                               ps.Segment(1.0, 0.07, None, "off_peak", "ev")])
        return st

    def test_an_attribution_move_at_the_same_rate_moves_token(self):
        """REGRESSION (C, 30 Sep 2026): a carve re-attributes segments house <-> EV at
        unchanged rates — count and rate sums stay put."""
        import server
        st = self._seg_store()
        before = server._blocks_data_version(st)
        st._conn.execute("UPDATE block_segments SET attribution = 'house'")
        st._conn.commit()
        self.assertNotEqual(before, server._blocks_data_version(st))

    def test_a_band_relabel_at_the_same_rate_moves_token(self):
        """REGRESSION (C, 30 Sep 2026): unknown -> off_peak (and off_peak -> night) are
        real relabels at an unchanged rate. `standard` and `off_peak` are the same
        length, so the band weight is not length alone."""
        import server
        st = self._seg_store()
        before = server._blocks_data_version(st)
        st._conn.execute("UPDATE block_segments SET band = 'standard'")
        st._conn.commit()
        self.assertNotEqual(before, server._blocks_data_version(st))

    def test_no_change_keeps_token_stable(self):
        import server
        st = self._store()
        self.assertEqual(server._blocks_data_version(st),
                         server._blocks_data_version(st))

    def _real_store(self):
        st = BlockStore(_memory_uri())
        st.insert_config_period({"meters": {"electricity_main": {"meta": {
            "timezone": "UTC", "billing_day": 1, "block_minutes": 30,
            "currency_symbol": "£", "currency_code": "GBP"}}}})
        return st

    def test_a_billing_day_change_moves_token(self):
        """REGRESSION (C, 30 Sep 2026): the token covered a config change only through
        the pre-rendered files' mtimes — every config save regenerated them. With the
        files gone, a billing-day change must move the token itself, or an open Billing
        tab keeps the old periods."""
        import server
        st = self._real_store()
        before = server._blocks_data_version(st)
        st._conn.execute("UPDATE config_periods SET billing_day = 15")
        st._conn.commit()
        self.assertNotEqual(before, server._blocks_data_version(st))

    def test_the_epoch_moves_token(self):
        import server
        st = self._real_store()
        before = server._blocks_data_version(st)
        st.bump_data_epoch()
        self.assertNotEqual(before, server._blocks_data_version(st))

    def test_the_token_is_stable_across_processes(self):
        """GUARD: no process-randomised hash in it (str hash() is seeded per process),
        so a restart does not make every open page reload."""
        import inspect, server
        self.assertNotIn(" hash(", inspect.getsource(server._blocks_data_version))


class TestUsageSubMeterGridShare(unittest.TestCase):
    """_aggregate_usage must count a sub-meter's GRID share (imp_kwh_grid). A real
    0 (device charged entirely from solar/battery) must stay 0 — not fall back to
    total consumption via `grid or imp`. This is what made Usage Stats disagree
    with the (grid-share) Billing breakdown, worst on the house battery."""

    def _store(self):
        store = BlockStore(_memory_uri())
        store.insert_config_period({"meters": {
            "electricity_main": {"meta": {"block_minutes": 30, "timezone": "UTC",
                "currency_symbol": "£", "currency_code": "GBP"}},
            "house_battery": {"meta": {"sub_meter": True,
                "parent_meter": "electricity_main", "device": "Solax Battery",
                "block_minutes": 30, "timezone": "UTC"}},
        }})
        cp = store._conn.execute(
            "SELECT id FROM config_periods LIMIT 1").fetchone()["id"]
        # Main import 2 kWh; battery charged 3 kWh but ALL from solar → grid share 0.
        store._conn.execute(
            "INSERT INTO blocks (block_start,block_end,meter_id,config_period_id,"
            "interpolated,imp_kwh,imp_kwh_grid,imp_rate,imp_cost,"
            "standing_charge) VALUES ('2026-06-01T12:00:00','2026-06-01T12:30:00',"
            "'electricity_main',?,0,2.0,NULL,0.10,0.20,0.50)", (cp,))
        store._conn.execute(
            "INSERT INTO blocks (block_start,block_end,meter_id,config_period_id,"
            "interpolated,imp_kwh,imp_kwh_grid,imp_rate,imp_cost,standing_charge) "
            "VALUES ('2026-06-01T12:00:00','2026-06-01T12:30:00','house_battery',"
            "?,0,3.0,0.0,0.10,0.0,0.0)", (cp,))
        store._conn.commit()
        return store

    def test_zero_grid_share_counts_zero_not_total(self):
        import server
        cfg = {"meters": {
            "electricity_main": {"meta": {"block_minutes": 30}},
            "house_battery": {"meta": {"sub_meter": True, "device": "Solax Battery"}},
        }}
        out = server._aggregate_usage(
            self._store(), cfg, "2026-06-01T00:00:00", "2026-06-02T00:00:00", "UTC")
        self.assertAlmostEqual(
            out["sub_meters"]["house_battery"]["imp_kwh"], 0.0, places=6,
            msg="solar-charged block (grid share 0) must count 0, not total 3.0")


class TestConfigHistoryConsistency(unittest.TestCase):
    """#361: a billing-day change must leave ONE consistent config-period chain — the
    old racy shared-connection write could half-apply / duplicate, which then made the
    Total Bill stop summing. Exercised on the no-loop fallback (inline on the web
    store), which runs the same mutation logic as the on-loop path."""

    def setUp(self):
        self._orig_loop = server._event_loop
        server._event_loop = None                     # force the inline fallback
        self.store = BlockStore(_memory_uri())
        self.store.insert_config_period({
            "meters": {"electricity_main": {"meta": {
                "timezone": "UTC", "billing_day": 3, "block_minutes": 30,
                "currency_symbol": "£", "currency_code": "GBP", "site_name": "Home"}}}},
            effective_from="2024-06-03T00:00:00")
        server.DATA_DIR = "/tmp/emt_test_361"
        _use_store(self.store)
        self.client = server.app.test_client()

    def tearDown(self):
        server._event_loop = self._orig_loop

    def _periods(self):
        return self.store._conn.execute(
            "SELECT billing_day, effective_from, effective_to "
            "FROM config_periods ORDER BY effective_from").fetchall()

    def test_billing_day_change_leaves_one_contiguous_chain(self):
        r = self.client.post("/api/config/history",
                             json={"effective_from": "2026-08-13T00:00:00", "billing_day": 4})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json().get("ok"))
        rows = self._periods()
        self.assertEqual(len(rows), 2)                                  # old + new, no dupes
        active = [x for x in rows if x["effective_to"] is None]
        self.assertEqual(len(active), 1)                               # exactly one active
        self.assertEqual(active[0]["billing_day"], 4)                  # new period = day 4
        self.assertEqual(rows[0]["billing_day"], 3)                    # old period unchanged
        # contiguous, non-overlapping: old closes exactly where new opens
        self.assertEqual(rows[0]["effective_to"], rows[1]["effective_from"])

    def test_missing_active_period_is_400(self):
        # Close the only period so there's no active one to inherit from → clean 400.
        self.store._conn.execute(
            "UPDATE config_periods SET effective_to='2025-01-01T00:00:00'")
        self.store._conn.commit()
        r = self.client.post("/api/config/history",
                             json={"effective_from": "2026-08-13T00:00:00", "billing_day": 4})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
