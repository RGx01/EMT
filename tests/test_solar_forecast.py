"""The panels' forecast from Home Assistant (the solar yield design §6, 28 Dec 2026, the user: "show the forecast on
the solar yield HH chart and on the PV overview card"; "users could have multiple integrations?").

HA's shapes as read in its source and Solcast's on 28 Dec 2026; every figure here is invented.
Discriminating: every test fails on the parent tree (no solar_forecast module, route, line or list).
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "web"))
import solar_forecast as sf                   # noqa: E402

CHARTS = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
SETTINGS = open(os.path.join(_ROOT, "web", "templates", "meter_config.html"), encoding="utf-8").read()
LIVE = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()


def _entry(i, domain, title):
    return {"entry_id": i, "domain": domain, "title": title, "disabled_by": None}


class FakeHA:
    def __init__(self, entries=(), answer=None, states=(), fail=False):
        self.entries, self.answer, self.states, self.fail, self.asks = list(entries), answer or {}, list(states), fail, []

    async def ws_command(self, kind, *, timeout=45.0, **kw):
        self.asks.append(kind)
        if self.fail:
            raise RuntimeError("HA command failed")
        if kind == "energy/info":
            return {"solar_forecast_domains": sorted({e["domain"] for e in self.entries})}
        if kind == "config_entries/get":
            return [e for e in self.entries if e["domain"] == kw["domain"]]
        assert kind == "energy/solar_forecast", kind
        return self.answer

    async def get_all_states(self):
        self.asks.append("states")
        return self.states


SOLCAST = _entry("sc1", "solcast_solar", "Solcast Solar")
SOLCAST_STATE = {"entity_id": "sensor.solcast_pv_forecast_forecast_today", "attributes": {"detailedForecast": [
    {"period_start": "2026-06-01T12:00:00+01:00", "pv_estimate": 3.0},
    {"period_start": "2026-06-01T12:30:00+01:00", "pv_estimate": 2.0}]}}


def read(ha, **kw):
    sf._state.update(at=None, sources=[], error=None, ha=None)
    sf._lock = None
    return asyncio.run(sf.read(ha, **kw))


class HalfHours(unittest.TestCase):
    def test_solcasts_half_hours_are_taken_as_they_are_in_utc(self):
        got = sf.half_hours({"2026-06-01T12:00:00+01:00": 1500, "2026-06-01T12:30:00+01:00": 1000})
        self.assertEqual(got, {"2026-06-01T11:00:00": 1.5, "2026-06-01T11:30:00": 1.0})

    def test_an_hour_is_shared_between_its_halves(self):
        got = sf.half_hours({"2026-06-01T10:00:00+00:00": 1000, "2026-06-01T11:00:00+00:00": 2000})
        self.assertEqual(got, {"2026-06-01T10:00:00": 0.5, "2026-06-01T10:30:00": 0.5,
                               "2026-06-01T11:00:00": 1.0, "2026-06-01T11:30:00": 1.0})

    def test_quarter_hours_are_added_up(self):
        got = sf.half_hours({"2026-06-01T10:%02d:00Z" % m: 100 for m in (0, 15, 30, 45)})
        self.assertEqual({k: round(v, 6) for k, v in got.items()},
                         {"2026-06-01T10:00:00": 0.2, "2026-06-01T10:30:00": 0.2})

    def test_a_night_left_out_is_not_filled_and_the_total_holds(self):
        wh = {"2026-06-01T19:00:00Z": 200, "2026-06-01T20:00:00Z": 100,
              "2026-06-02T04:40:00Z": 50, "2026-06-02T05:00:00Z": 300, "2026-06-02T06:00:00Z": 400}
        got = sf.half_hours(wh)
        self.assertAlmostEqual(sum(got.values()), 1.05)
        self.assertNotIn("2026-06-01T21:00:00", got)
        self.assertAlmostEqual(got["2026-06-02T04:30:00"], 0.05)

    def test_a_time_with_no_offset_is_left_out(self):
        self.assertEqual(sf.half_hours({"2026-06-01T12:00:00": 1500}), {})


class Which(unittest.TestCase):
    A = {"wh_hours": {"2026-06-01T12:00:00Z": 1000, "2026-06-01T12:30:00Z": 1000}}

    def test_the_dashboards_is_used_without_being_asked(self):
        got = read(FakeHA([SOLCAST], {"sc1": self.A}))["sources"]
        self.assertEqual([(s["name"], s["dashboard"]) for s in sf.chosen(got)], [("Solcast Solar", True)])

    def test_solcast_without_the_dashboard_is_read_from_its_sensors(self):
        ha = FakeHA([SOLCAST], {}, [SOLCAST_STATE])
        got = sf.chosen(read(ha)["sources"])
        self.assertEqual(sf.combine(got), {"2026-06-01T11:00:00": 1.5, "2026-06-01T11:30:00": 1.0})
        self.assertEqual(got[0]["key"], "sc1")         # as on the dashboard: a choice outlives being put there

    def test_the_states_are_not_read_when_the_dashboard_has_it(self):
        ha = FakeHA([SOLCAST], {"sc1": self.A}, [SOLCAST_STATE])
        read(ha)
        self.assertNotIn("states", ha.asks)

    def test_two_faces_of_one_integration_add_up_but_two_integrations_do_not(self):
        faces = [_entry("f1", "forecast_solar", "East"), _entry("f2", "forecast_solar", "West")]
        got = read(FakeHA(faces + [SOLCAST], {"f1": self.A, "f2": self.A, "sc1": self.A}))["sources"]
        self.assertEqual([s["name"] for s in sf.chosen(got)], ["East", "West"])
        self.assertEqual(sf.combine(sf.chosen(got))["2026-06-01T12:00:00"], 2.0)
        self.assertEqual([s["key"] for s in sf.chosen(got, ["sc1"])], ["sc1"])
        self.assertEqual(len(sf.chosen(got, ["f1", "f2", "sc1"])), 3)
        self.assertEqual(sf.chosen(got, []), [])

    def test_one_installed_but_not_on_the_dashboard_is_listed_not_used(self):
        got = read(FakeHA([_entry("f1", "forecast_solar", "Roof")]))["sources"]
        self.assertEqual([(s["name"], s["hh"]) for s in got], [("Roof", None)])
        self.assertEqual(sf.chosen(got), [])

    def test_a_failure_keeps_the_last_answer_and_pages_share_one_ask(self):
        ha = FakeHA([SOLCAST], {"sc1": self.A})
        sf._state.update(at=None, sources=[], error=None, ha=None)
        sf._lock = None

        async def go():
            await sf.read(ha)
            n = len(ha.asks)
            await sf.read(ha)
            again = len(ha.asks) - n
            ha.fail = True
            return again, await sf.read(ha, force=True)
        again, got = asyncio.run(go())
        self.assertEqual(again, 0)
        self.assertTrue(got["error"])
        self.assertEqual(len(got["sources"]), 1)


class Summary(unittest.TestCase):
    TODAY, TOMORROW = ("2026-06-01T23:00:00", "2026-06-02T23:00:00"), ("2026-06-02T23:00:00", "2026-06-03T23:00:00")

    def test_what_is_left_counts_part_of_the_half_hour_now_is_in(self):
        hh = {"2026-06-02T11:00:00": 1.0, "2026-06-02T11:30:00": 1.0, "2026-06-02T12:00:00": 1.0,
              "2026-06-03T12:00:00": 4.0}
        got = sf.summary(hh, datetime(2026, 6, 2, 11, 45), self.TODAY, self.TOMORROW)
        self.assertEqual(got, {"left_kwh": 1.5, "tomorrow_kwh": 4.0})

    def test_a_day_the_forecast_does_not_reach_is_not_nought(self):
        got = sf.summary({"2026-06-02T11:00:00": 1.0}, datetime(2026, 6, 2, 20), self.TODAY, self.TOMORROW)
        self.assertEqual(got, {"left_kwh": 0.0, "tomorrow_kwh": None})


class Routes(unittest.TestCase):
    def setUp(self):
        import web.server as server
        from block_store import BlockStore
        self.server, self.st = server, BlockStore(":memory:")
        src = [{"key": "sc1", "name": "Solcast Solar", "domain": "solcast_solar", "dashboard": True,
                "hh": {"2026-06-01T11:00:00": 1.5, "2026-06-01T23:00:00": 9.0}},
               {"key": "f1", "name": "Roof", "domain": "forecast_solar", "dashboard": False, "hh": None}]
        for p in (mock.patch.object(server, "_solar_forecast_read", lambda force=False: {"sources": src, "error": None}),
                  mock.patch.object(server.store_access, "store", lambda: self.st),
                  mock.patch.object(server, "_engine_write", lambda op, timeout=30.0: op(self.st)),
                  mock.patch.object(server, "_config_timezone", lambda: "Europe/London")):
            p.start()
            self.addCleanup(p.stop)
        self.app = server.app

    def call(self, fn, path, **kw):
        with self.app.test_request_context(path, **kw):
            r = fn()
        return (r[0].get_json(), r[1]) if isinstance(r, tuple) else (r.get_json(), 200)

    def test_a_days_half_hours_are_the_local_days(self):
        d, _ = self.call(self.server.api_solar_forecast, "/api/solar/forecast?date=2026-06-01")
        self.assertEqual(d["slots"], {"2026-06-01T11:00:00": 1.5})       # 23:00 UTC is 2 June in London
        self.assertEqual(d["names"], ["Solcast Solar"])
        self.assertEqual(self.call(self.server.api_solar_forecast, "/api/solar/forecast?date=x")[1], 400)

    def test_the_choice_is_kept_and_automatic_comes_back(self):
        go = lambda v: self.call(self.server.api_solar_forecast_sources, "/", method="POST",     # noqa: E731
                                 json={"sources": v})[0]
        d = go([])
        self.assertEqual((d["automatic"], [s["used"] for s in d["sources"]]), (False, [False, False]))
        self.assertEqual(self.call(self.server.api_solar_forecast, "/")[0], {"found": False})
        d = go(None)
        self.assertEqual((d["automatic"], [s["used"] for s in d["sources"]]), (True, [True, False]))
        self.assertEqual([s["available"] for s in d["sources"]], [True, False])

    def test_a_bad_choice_is_refused_and_nothing_is_written(self):
        for body in ({}, {"sources": "sc1"}, {"sources": [1]}):
            _, code = self.call(self.server.api_solar_forecast_sources, "/", method="POST", json=body)
            self.assertEqual(code, 400)
        self.assertIsNone(self.st.get_meta(sf.META_KEY, None))


def _fn(page, name):
    i = page.index("function " + name + "(")
    line = page[i:page.index("\n", i)]
    return line + "\n" if line.count("{") == line.count("}") else page[i:page.index("\n}\n", i) + 2] + "\n"


@unittest.skipUnless(shutil.which("node"), "node not available")
class OnThePages(unittest.TestCase):
    def run_js(self, src):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(src)
        self.addCleanup(os.unlink, f.name)
        r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_line_has_the_slots_own_figures_and_gaps(self):
        js = "".join(_fn(CHARTS, n) for n in ("barSolarFcWanted", "barSolarFcHeld", "barSolarFcOn", "barSolarFcOf",
                                              "barSolarDatasets", "barLineStyle"))
        got = self.run_js("""
          var document={getElementById:function(){return null;}}, barPeriod='hh', barHHDate='2026-06-01', barBlockMinutes=30, barSolarShown;
          function barSolar(){return true;} function barSolarSegments(){return [];} function barSolarExport(){return false;}
          function barNetColor(){return '#fff';}
          var barSolarFc={date:'2026-06-01',slots:{'2026-06-01T11:00:00':1.5}};
          %s
          var rows=[{slot:'2026-06-01T11:00:00'},{slot:'2026-06-01T11:30:00'}];
          var a=barSolarDatasets(rows); barBlockMinutes=15;
          var q=barSolarFcOf({slot:'2026-06-01T11:15:00'}); barBlockMinutes=30; barPeriod='monthly';
          console.log(JSON.stringify([a.map(function(d){return [d.type,d.stack,d.data];}), q, barSolarDatasets(rows).length]));
        """ % js)
        self.assertEqual(got, [[["line", "forecast", [1.5, None]]], 0.75, 0])

    def test_the_card_says_made_left_and_tomorrow(self):
        got = self.run_js(_fn(LIVE, "_pvFcHtml") + """
          var d={found:true,made_kwh:4.21,left_kwh:3.1,tomorrow_kwh:12.4};
          console.log(JSON.stringify([_pvFcHtml(d,false).replace(/<\\/?b>/g,''), _pvFcHtml({found:false},false),
            _pvFcHtml({found:true,made_kwh:null,left_kwh:0,tomorrow_kwh:null},true).replace(/<\\/?b>/g,'')]));""")
        self.assertEqual(got, ["Today: 4.2 kWh made · 3.1 kWh still forecast<br>Tomorrow: 12.4 kWh forecast", "",
                               "All panels<br>Today: 0.0 kWh still forecast"])

    def test_settings_asks_and_lists_only_with_a_saved_inverter_in_use(self):
        """A home with no panels is not told of a forecast, and Home Assistant is not asked for one."""
        js = "".join(_fn(SETTINGS, n) for n in ("solarTops", "solarFcWanted", "solarFcHtml"))
        line = next(x for x in SETTINGS[SETTINGS.index("function solarRender()"):].splitlines() if "solarFcAsk()" in x)
        got = self.run_js("""
          var solar=null, solarFcBusy=false, asks=0, solarFc=null; function esc(s){return s;}
          function solarFcAsk(){asks++;} %s
          var none={sources:[],error:null};
          function go(arrays){solar={arrays:arrays}; asks=0; solarFc=null; (function(){%s})();
            solarFc=none; return [asks, solarFcHtml().indexOf('None found')>=0];}
          console.log(JSON.stringify([go([]), go([{key:'n',id:null}]), go([{key:'a',id:1,archived:true}]), go([{key:'a',id:1}])]));
        """ % (js, line.split("//")[0]))
        self.assertEqual(got, [[0, False], [0, False], [0, False], [1, True]])
        load = _fn(SETTINGS, "solarLoad")
        self.assertNotIn("solarFcAsk", load)

    def test_a_compact_row_is_gauges_only(self):
        self.assertIn(".ov-power-row.compact .pv-fc { display: none; }", LIVE)

    def test_every_view_without_the_line_hides_its_box(self):
        lists = re.findall(r"\[[^\]]*'bar-solar-exp-wrap'[^\]]*\]\.forEach", CHARTS)
        self.assertGreaterEqual(len(lists), 2)
        for x in lists:
            self.assertIn("'bar-solar-fc-wrap'", x)


if __name__ == "__main__":
    unittest.main()
