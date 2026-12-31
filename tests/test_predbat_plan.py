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

import car_plan                                # noqa: E402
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
        self.states, self.all, self.pushed = states, 0, {}

    async def get_all_states(self):
        self.all += 1
        return self.states

    def get_attributes(self, e):
        return self.pushed.get(e) or {}


IMP, BCD = "predbat.best_import_energy", "binary_sensor.octopus_energy_abc_intelligent_dispatching"


class TheReading(unittest.TestCase):

    def setUp(self):
        self.t = 1000.0
        p = mock.patch.object(pp.time, "monotonic", lambda: self.t)
        p.start()
        self.addCleanup(p.stop)

    def _read(self, ha):
        pp._lock = None                              # each asyncio.run has a loop of its own
        return asyncio.run(pp.read(ha))

    def test_what_home_assistant_pushes_is_used_at_once(self):
        """b8 kept its answer for a minute, and the page asked once a minute (29 Dec 2026, the user)."""
        ha = _HA([{"entity_id": IMP, "attributes": {"results": {"a": 1}}}])
        self.assertEqual(self._read(ha)["plan"]["imp"]["results"], {"a": 1})
        ha.pushed[IMP] = {"results": {"a": 2}}
        self.assertEqual(self._read(ha)["plan"]["imp"]["results"], {"a": 2})
        self.assertEqual(ha.all, 1)

    def test_the_stamp_changes_with_each_plan(self):
        ha = _HA([])
        a = pp.stamp(ha)
        ha.pushed[IMP] = {"results": {"a": 1}}
        b = pp.stamp(ha)
        self.assertEqual(pp.stamp(ha), b)
        ha.pushed[IMP] = {"results": {"a": 1}}           # published again, whatever is in it
        self.assertEqual(len({a, b, pp.stamp(ha)}), 3)
        self.assertEqual(pp.stamp(None), 0)

    def test_a_home_without_either_is_looked_at_twice_an_hour(self):
        ha = _HA([{"entity_id": "sensor.other", "attributes": {"a": 1}}])
        self.assertEqual(self._read(ha), {"plan": {}, "cars": []})
        self.t += 1700
        self._read(ha)
        self.assertEqual(ha.all, 1)
        self.t += 200
        self._read(ha)
        self.assertEqual(ha.all, 2)

    def test_no_answer_is_asked_again_sooner_and_never_raises(self):
        class Bad(_HA):
            async def get_all_states(self):
                await super().get_all_states()
                raise RuntimeError("gone")
        ha = Bad([])
        self._read(ha)
        self.t += 301
        self.assertEqual(self._read(ha), {"plan": {}, "cars": []})
        self.assertEqual(ha.all, 2)

    def test_bottlecapdaves_sensor_is_found(self):
        ha = _HA([{"entity_id": BCD, "attributes": {"planned_dispatches": []}}])
        self.assertEqual(self._read(ha)["cars"], [{"planned_dispatches": []}])
        ha.pushed[BCD] = {"planned_dispatches": [1]}
        self.assertEqual(self._read(ha)["cars"], [{"planned_dispatches": [1]}])


class ThePower(unittest.TestCase):
    """For the Agile cards: the plan's average kW, a half-hour at a time (29 Dec 2026, the user)."""

    def _go(self, now, car=None):
        imp = _r(h1200=5.0, h1300=6.0, h1400=6.0, n0100=6.0, n0200=9.0)
        return pp.power({"imp": {"results": imp}}, now, car)

    def test_by_the_half_hour_past_midnight_to_the_plans_end(self):
        got = self._go(_t(12, 10))["imp"]
        self.assertEqual(got[:4], [["2026-06-01T12:10:00", 1.0], ["2026-06-01T12:30:00", 1.0],
                                   ["2026-06-01T13:00:00", 0.0], ["2026-06-01T13:30:00", 0.0]])
        self.assertEqual(got[-1], ["2026-06-02T01:30:00", 3.0])

    def test_a_last_few_minutes_are_left_out(self):
        self.assertEqual(self._go(_t(12, 27))["imp"][0][0], "2026-06-01T12:30:00")

    def test_the_car_goes_on_top_of_the_import(self):
        w = [(_t(13), _t(13, 30), 3.5)]
        got = dict(self._go(_t(12), lambda a, b: car_plan.between(w, a, b))["imp"])
        self.assertEqual((got["2026-06-01T12:30:00"], got["2026-06-01T13:00:00"], got["2026-06-01T13:30:00"]), (1.0, 7.0, 0.0))

    def test_an_old_plan_or_none_is_nothing(self):
        self.assertEqual(self._go(_t(13)), {})
        self.assertEqual(pp.power({}, _t(12)), {})


def _t(h, m=0, d=1):
    return datetime(2026, 6, d, h, m)


class TheCar(unittest.TestCase):

    def test_emts_own_plan_is_cut_to_octopuss_times(self):
        s = [{"exact_start": "2026-06-01T23:10:00", "exact_end": "2026-06-02T00:20:00",
              "fill": [{"slot": "2026-06-01T23:00:00", "kwh": 2.0}, {"slot": "2026-06-01T23:30:00", "kwh": 3.0},
                       {"slot": "2026-06-02T00:00:00", "kwh": 1.0}]}]
        self.assertEqual(car_plan.from_sessions(s),
                         [(_t(23, 10), _t(23, 30), 2.0), (_t(23, 30), _t(0, 0, 2), 3.0), (_t(0, 0, 2), _t(0, 20, 2), 1.0)])

    def test_bottlecapdaves_with_an_energy_or_the_chargers_power(self):
        d = {"start": "2026-06-01T23:00:00+00:00", "end": "2026-06-02T01:00:00+00:00"}
        go = lambda x, **a: car_plan.from_bottlecapdave([dict({"planned_dispatches": [x]}, **a)])     # noqa: E731
        self.assertEqual(go(dict(d, charge_in_kwh=-9.5))[0][2], 9.5)
        self.assertEqual(go(d, charge_point_power_in_kw=7.0)[0][2], 14.0)
        self.assertEqual(go(d), [])                                          # neither: nothing to draw
        self.assertEqual(go({"start": None, "end": "x"}), [])

    def test_its_line_runs_from_now_to_midnight(self):
        w = [(_t(23), _t(1, 0, 2), 14.0)]
        self.assertEqual(car_plan.points(w, _t(12), DAY0, DAY1), [[720.0, 0.0], [1380.0, 0.0], [1440.0, 7.0]])
        self.assertEqual(car_plan.points(w, _t(23, 30), DAY0, DAY1), [[1410.0, 0.0], [1440.0, 3.5]])     # under way

    def test_its_line_is_level_with_nothing_more_today(self):
        """b9 drew nothing with the charge after midnight, which read as no plan (29 Dec 2026, the user)."""
        flat = [[720.0, 0.0], [1440.0, 0.0]]
        self.assertEqual(car_plan.points([(_t(1, 0, 2), _t(2, 0, 2), 7.0)], _t(12), DAY0, DAY1), flat)
        self.assertEqual(car_plan.points([], _t(12), DAY0, DAY1), flat)

    def _attrs(self, imp, load, soc=0.0):
        r = lambda a, b: {"results": _r(h1200=a, h2300=a, n0100=b, n0600=b)}                   # noqa: E731
        return {"imp": r(5.0, 5.0 + imp), "load": r(3.0, 3.0 + load), "soc": r(1.0, 1.0 + soc)}

    def test_whether_predbat_has_the_car_is_read_from_its_figures(self):
        w = [(_t(23), _t(1, 0, 2), 14.0)]
        has = lambda *a: car_plan.predbat_has_it(self._attrs(*a), w, _t(12))                   # noqa: E731
        self.assertFalse(has(1.0, 1.0))                      # the house alone
        self.assertFalse(has(11.0, 1.0, 9.5))                # the battery filling at the same time is not the car
        self.assertTrue(has(15.0, 1.0))                      # in its import
        self.assertTrue(has(5.0, 15.0, -10.0))               # in its load, some of it from the battery
        self.assertFalse(car_plan.predbat_has_it({}, w, _t(12)))

    def test_added_to_the_planned_import(self):
        self.assertEqual(car_plan.added([[720.0, 5.0], [1440.0, 6.0]], [[720.0, 0.0], [1380.0, 0.0], [1440.0, 7.0]]),
                         [[720.0, 5.0], [1380.0, 5.917], [1440.0, 13.0]])
        self.assertEqual(car_plan.added([], [[720.0, 0.0]]), [])


class TheRoute(unittest.TestCase):

    def _get(self, devices, attrs=None, history=()):
        import web.server as server
        meters = {"electricity_main": {"meta": {}}}
        meters.update(devices)

        async def read(_ha):
            return {"plan": attrs or {}, "cars": []}
        store = mock.Mock()
        store.get_dispatch_history.return_value = list(history)
        with mock.patch.object(server, "load_config", lambda: {"meters": meters}), \
             mock.patch.object(server, "_config_timezone", lambda: "Etc/UTC"), \
             mock.patch.object(server.store_access, "store", lambda: store), \
             mock.patch.object(pp, "read", read), \
             mock.patch.object(server, "_run_on_engine_loop", lambda c, timeout=0: asyncio.run(c)), \
             mock.patch.object(server, "_ha_client", object()), server.app.test_request_context("/api/overview/plan"):
            return server.api_overview_plan().get_json()

    def test_the_battery_is_the_homes_only_one(self):
        b = lambda **k: {"meta": dict({"sub_meter": True, "meter_type": "battery", "soc_sensor": "s"}, **k)}   # noqa: E731
        self.assertEqual(self._get({"b1": b()}), {"plan": None, "battery": "b1", "ev": None})
        self.assertIsNone(self._get({"b1": b(), "b2": b()})["battery"])          # Predbat's charge is both together
        self.assertEqual(self._get({"b1": b(retired_at="2020-01-01"), "b2": b()})["battery"], "b2")

    def test_the_cars_plan_is_on_its_card_and_on_the_import(self):
        from datetime import timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
        if now.hour == 23 and now.minute >= 25:
            self.skipTest("too near midnight for a plan today")
        slot = now.replace(minute=0 if now.minute < 30 else 30)
        end = now.replace(hour=0, minute=0) + timedelta(days=1)
        hist = []
        while slot < end:                                          # 1 kWh each half-hour to midnight, seen just now
            hist.append({"slot_start": slot.isoformat(), "kind": "planned", "energy_kwh": -1.0, "provider": "X",
                         "last_seen": now.isoformat(), "raw_start": None, "raw_end": None})
            slot += timedelta(minutes=30)
        iso = lambda t: t.isoformat() + "+00:00"                   # noqa: E731
        flat = {"results": {iso(now): 5.0, iso(end + timedelta(hours=6)): 5.0}}
        ev = {"e": {"meta": {"sub_meter": True, "meter_type": "ev"}}}
        got = self._get(ev, {"imp": flat, "load": flat}, hist)
        car = got["plan"]["car"][-1][1]
        self.assertEqual(got["ev"], "e")
        self.assertGreater(car, 0)
        self.assertAlmostEqual(got["plan"]["imp"][-1][1], 5.0 + car, places=2)
        self.assertNotIn("imp", self._get(ev, None, hist)["plan"])          # no Predbat: the car's card alone

    def test_an_empty_plan_is_drawn_only_where_emt_would_know_of_a_charge(self):
        import engine
        ev = {"e": {"meta": {"sub_meter": True, "meter_type": "ev"}}}
        for client, kind, drawn in ((object(), "intelligent", True), (object(), "agile", False),
                                    (None, "intelligent", False)):
            with mock.patch.object(engine, "_kraken_client", client), \
                 mock.patch.object(engine, "tariff_kind_at", lambda _t, k=kind: k):
                got = self._get(ev)["plan"]
            self.assertEqual(got is not None, drawn, (client, kind))
            if drawn:
                self.assertEqual([p[1] for p in got["car"]], [0.0, 0.0])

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

    def test_the_cars_card_has_the_cars_plan(self):
        e = "{unit:'kWh',lines:[{name:'in',today:[[0,0],[700,3]],yesterday:[]}]}"
        p = "{battery:'b',ev:'c',plan:{'in':[[700,0],[1440,9]],car:[[700,0],[1380,0],[1440,7]]}}"
        self.assertEqual(self._js("_tdWithPlan(%s,%s,'device','c',700)" % (e, p))["lines"][0]["plan"],
                         [[700, 3], [1380, 3], [1440, 10]])

    def test_a_new_stamp_fetches_the_plan(self):
        i = PAGE.index("function updatePower(")
        self.assertIn("if (_tdPlanStamp !== null && d.plan_stamp !== _tdPlanStamp) _tdPlanLoad();",
                      PAGE[i:PAGE.index("\n}\n", i)])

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
