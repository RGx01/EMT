"""
Predbat's plan on the Overview's Live Power and battery cards (29 Dec 2026, the user): read from its entities'
`results`, carried on from EMT's own figures at the now line, and kept out of them.

Discriminating: every test fails on the parent tree (no predbat_plan module, route, setting or drawing).
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "web")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import predbat_plan as pp                      # noqa: E402

with open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8") as _f:
    PAGE = _f.read()

DAY0, DAY1 = datetime(2026, 6, 1), datetime(2026, 6, 2)
NOW = datetime(2026, 6, 1, 12, 2, 30)


def _r(**at):
    """{"h1200": 1.0} -> {"2026-06-01T12:00:00+0000": 1.0}; a leading n is the next day."""
    return {"2026-06-0%dT%s:%s:00+0000" % (2 if k[0] == "n" else 1, k[1:3], k[3:]): v for k, v in at.items()}


def _attrs(**kw):
    base = {"soc": {"results": _r(h1200=5.0, h1205=4.0, h1800=1.0, n0600=1.0), "soc_max": 10.0},
            "imp": {"results": _r(h1200=6.0, h2330=6.0, h2335=6.5, n0000=9.0, n0600=20.0)},
            "exp": {"results": _r(h1200=0.0, h1630=0.0, h1635=0.4, n0600=0.4)}}
    base.update(kw)
    return base


class ThePlan(unittest.TestCase):

    def test_from_now_to_midnight(self):
        p = pp.plan(_attrs(), NOW, DAY0, DAY1)
        self.assertEqual(p["imp"], [[722.5, 6.0], [1410.0, 6.0], [1415.0, 6.5], [1440.0, 9.0]])

    def test_a_level_stretch_is_filled_from_its_ends(self):
        self.assertEqual(pp.plan(_attrs(), NOW, DAY0, DAY1)["exp"][-1], [1440.0, 0.4])

    def test_the_charge_is_a_share_of_the_batterys_size(self):
        self.assertEqual(pp.plan(_attrs(), NOW, DAY0, DAY1)["soc"],
                         [[722.5, 45.0], [725.0, 40.0], [1080.0, 10.0], [1440.0, 10.0]])
        no_size = _attrs(soc={"results": _r(h1200=5.0, n0600=1.0)})
        self.assertEqual(pp.plan(no_size, NOW, DAY0, DAY1)["soc"], [])

    def test_the_batterys_energy_is_the_rises_and_falls_of_its_charge(self):
        p = pp.plan({"soc": {"results": _r(h1200=5.0, h1300=4.0, h1400=4.0, h1500=6.5, n0600=6.0), "soc_max": 10.0}},
                    datetime(2026, 6, 1, 12, 0), DAY0, DAY1)
        self.assertEqual(p["in"][:4], [[720.0, 0.0], [780.0, 0.0], [840.0, 0.0], [900.0, 2.5]])
        self.assertEqual(p["out"][:4], [[720.0, 0.0], [780.0, 1.0], [840.0, 1.0], [900.0, 1.0]])
        self.assertEqual(p["in"][-1], [1440.0, 2.5])

    def test_a_plan_from_a_predbat_that_stopped_is_not_shown(self):
        self.assertIsNone(pp.plan(_attrs(), NOW + timedelta(minutes=40), DAY0, DAY1))

    def test_a_plan_that_ends_today_stops_there(self):
        p = pp.plan({"imp": {"results": _r(h1200=1.0, h1500=2.0)}}, NOW, DAY0, DAY1)
        self.assertEqual(p["imp"][-1], [900.0, 2.0])

    def test_nothing_usable_is_no_plan(self):
        for a in ({}, {"imp": {}}, {"imp": {"results": "x"}}, {"imp": {"results": {"noon": 1, "2026-06-01T12:00:00": 2}}},
                  {"imp": {"results": _r(h1200=None, h1300="unknown")}}):
            self.assertIsNone(pp.plan(a, NOW, DAY0, DAY1))


class _HA:
    def __init__(self, states):
        self.states, self.all, self.one = states, 0, []

    async def get_all_states(self):
        self.all += 1
        return self.states

    async def get_entity_attributes(self, e):
        self.one.append(e)
        return next((s["attributes"] for s in self.states if s["entity_id"] == e), {})


class TheReading(unittest.TestCase):

    def setUp(self):
        pp._lock = None
        self.t = 1000.0
        p = mock.patch.object(pp.time, "monotonic", lambda: self.t)
        p.start()
        self.addCleanup(p.stop)

    def _read(self, ha):
        pp._lock = None                              # each asyncio.run has a loop of its own
        return asyncio.run(pp.read(ha))

    def test_found_once_then_asked_for_by_name_once_a_minute(self):
        ha = _HA([{"entity_id": "predbat.best_import_energy", "attributes": {"results": {}, "today": 1}},
                  {"entity_id": "sensor.other", "attributes": {"a": 1}}])
        self.assertEqual(list(self._read(ha)), ["imp"])
        self._read(ha)
        self.assertEqual((ha.all, ha.one), (1, []))
        self.t += 61
        self._read(ha)
        self.assertEqual((ha.all, ha.one), (1, ["predbat.best_import_energy"]))

    def test_a_home_without_predbat_is_looked_at_twice_an_hour(self):
        ha = _HA([{"entity_id": "sensor.other", "attributes": {"a": 1}}])
        self.assertEqual(self._read(ha), {})
        self.t += 1700
        self._read(ha)
        self.assertEqual((ha.all, ha.one), (1, []))      # and never asked by name: HA's 404 is a warning in the log
        self.t += 200
        self._read(ha)
        self.assertEqual(ha.all, 2)

    def test_one_lost_is_looked_for_again_sooner(self):
        ha = _HA([{"entity_id": "predbat.soc_kw_best", "attributes": {"soc_max": 1}}])
        self._read(ha)
        found, ha.states = ha.states, []
        self.t += 61
        self.assertEqual(self._read(ha), {})
        ha.states = found
        self.t += 301
        self.assertEqual(list(self._read(ha)), ["soc"])

    def test_a_failure_never_raises(self):
        class Bad:
            async def get_all_states(self):
                raise RuntimeError("gone")
        self.assertEqual(self._read(Bad()), {})


class TheRoute(unittest.TestCase):

    def _get(self, batteries):
        import web.server as server
        meters = {"electricity_main": {"meta": {}}}
        meters.update(batteries)

        async def read(_ha):
            return {}
        with mock.patch.object(server, "load_config", lambda: {"meters": meters}), \
             mock.patch.object(server, "_config_timezone", lambda: "Europe/London"), \
             mock.patch.object(server, "_ha_client", None), server.app.test_request_context("/api/overview/plan"):
            return server.api_overview_plan().get_json()

    def test_the_battery_is_the_homes_only_one(self):
        b = lambda **k: {"meta": dict({"sub_meter": True, "meter_type": "battery", "soc_sensor": "s"}, **k)}   # noqa: E731
        self.assertEqual(self._get({"b1": b()}), {"plan": None, "battery": "b1"})
        self.assertIsNone(self._get({"b1": b(), "b2": b()})["battery"])          # Predbat's charge is both together
        self.assertEqual(self._get({"b1": b(retired_at="2020-01-01"), "b2": b()})["battery"], "b2")

    def test_the_choice_is_a_setting(self):
        import web.server as server
        self.assertIs(server.SETTINGS_FLAGS["overview_hide_plan"], False)

    def test_the_soak_does_not_ask_it(self):
        with open(os.path.join(_ROOT, ".build", "soak.py"), encoding="utf-8") as f:
            self.assertIn('"/api/overview/plan": "Home Assistant state"', f.read())


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheDrawing(unittest.TestCase):

    def _js(self, expr):
        def fn(n):
            i = PAGE.index("function %s(" % n)
            return PAGE[i:PAGE.index("\n}\n", i) + 2]
        src = "\n".join(fn(n) for n in ("_tdAt", "_tdPlanPts", "_tdWithPlan"))
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(src + "\nconsole.log(JSON.stringify(%s));" % expr)
        try:
            r = subprocess.run(["node", fh.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(fh.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    MAIN = "{unit:'kWh',lines:[{name:'imp',today:[[0,0],[700,6.5]],yesterday:[[0,0],[1440,9]]}]}"
    PLAN = "{battery:'b',plan:{imp:[[700,6],[1410,6],[1440,8]],exp:[],soc:[[700,50],[1440,10]]}}"

    def test_the_plan_carries_on_from_the_meters_own_total(self):
        got = self._js("_tdWithPlan(%s,%s,'main','electricity_main',700)" % (self.MAIN, self.PLAN))["lines"][0]
        self.assertEqual(got["plan"], [[700, 6.5], [1410, 6.5], [1440, 8.5]])
        self.assertEqual(got["today"], [[0, 0], [700, 6.5]])                       # what was measured, untouched

    def test_the_charge_is_as_planned_and_on_its_own_battery(self):
        s = "{unit:'%',top:100,lines:[{name:'soc',today:[[690,52]],yesterday:[]}]}"
        self.assertEqual(self._js("_tdWithPlan(%s,%s,'device','b',700)" % (s, self.PLAN))["lines"][0]["plan"],
                         [[700, 52], [1440, 10]])
        self.assertNotIn("plan", self._js("_tdWithPlan(%s,%s,'device','c',700)" % (s, self.PLAN))["lines"][0])

    def test_no_plan_is_the_same_series(self):
        self.assertTrue(self._js("(function(){var s=%s;return _tdWithPlan(s,null,'main','m',700)===s"
                                 " && _tdWithPlan(s,{plan:null},'main','m',700)===s;})()" % self.MAIN))

    def test_the_batterys_energy_carries_on_too(self):
        e = "{unit:'kWh',lines:[{name:'in',today:[[0,0],[700,3]],yesterday:[]},{name:'out',today:[[0,0],[700,1]],yesterday:[]}]}"
        p = "{battery:'b',plan:{imp:[[700,6],[1440,8]],'in':[[700,0],[1440,2]],out:[[700,0.5],[1440,4]]}}"
        got = self._js("_tdWithPlan(%s,%s,'device','b',700)" % (e, p))["lines"]
        self.assertEqual([x["plan"] for x in got], [[[700, 3], [1440, 5]], [[700, 1], [1440, 4.5]]])

    def _drawn(self, hide):
        """_tdDraw on a recording canvas: every stroked line as [alpha, dashed, last x, its ys]."""
        i = PAGE.index("function _tdDraw(")
        src = PAGE[i:PAGE.index("\n}\n", i) + 2]
        return self._js("""(function(){
          var TD_COL={imp:'r'},TD_NEG={},window={},cur,dash=[],out=[];
          var _tdFmt=function(){return ''},_tdY2Range=null,_tdClock=null;
          var g={setTransform:function(){},clearRect:function(){},setLineDash:function(d){dash=d},beginPath:function(){cur=[]},
                 moveTo:function(x,y){cur.push([x,y])},lineTo:function(x,y){cur.push([x,y])},
                 stroke:function(){out.push([g.globalAlpha,dash.length>0,cur[cur.length-1][0],cur.map(function(q){return q[1]})])}};
          var cv={clientWidth:1444,clientHeight:100,getContext:function(){return g}};
          %s
          _tdDraw(cv,{unit:'kWh',hidePlan:%s,lines:[{name:'imp',today:[[0,0],[700,5]],yesterday:[[0,0],[1440,6]],
                      plan:[[700,5],[1440,12]]}]},1440,700);
          return out.slice(1);})()""" % (src, "true" if hide else "false"))

    def test_the_button_moves_only_the_plan(self):
        """The scale jumped, and yesterday's line was cut at now (29 Dec 2026, the user, on b8)."""
        on, off = self._drawn(False), self._drawn(True)
        self.assertEqual([x for x in on if not x[1]], off)          # yesterday and today, the same to the pixel
        self.assertEqual(len([x for x in on if x[1]]), 1)
        self.assertEqual(off[0][2], 1442)                           # yesterday's, to the end of the day


if __name__ == "__main__":
    unittest.main()
