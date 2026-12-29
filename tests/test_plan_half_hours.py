"""
Usage Stats' HH view shows what is planned for the rest of today (29 Dec 2026, the user: "shall we put the plan on the HH
usage stats?", and "we can easily work out from predbat and the TOU of any particular tariff the cost/category of the load
type"): plan_hh's half-hours and prices, the engine's rates for half-hours to come, the route, and the page's own sums.

Discriminating: every test fails on the parent tree, where none of it existed.
"""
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
sys.path.insert(0, _ROOT)
import plan_hh as hh                      # noqa: E402

PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()


def _t(h, m=0, d=1):
    return datetime(2026, 6, d, h, m)


def _res(*pts):
    return {"results": {t.isoformat() + "+00:00": v for t, v in pts}}


NOW, END = _t(22, 10), _t(0, 0, 2)
# to 22:30 the house takes 0.2; 22:30-23:00 0.3; 23:00-23:30 a charge of 2.0 with 0.4 of house; then 1.0 exported
ATTRS = {"imp": _res((_t(22, 10), 5.0), (_t(22, 30), 5.2), (_t(23), 5.5), (_t(23, 30), 7.9), (END, 7.9)),
         "soc": _res((_t(22, 10), 1.0), (_t(23), 1.0), (_t(23, 30), 3.0), (END, 2.0)),
         "exp": _res((_t(22, 10), 0.0), (_t(23, 30), 0.0), (END, 1.0))}


def _r(got, t):
    return {k: round(v, 3) for k, v in got["slots"][t.isoformat()].items()}


class HalfHours(unittest.TestCase):

    def test_the_battery_the_rest_and_the_export_from_the_next_half_hour(self):
        got = hh.half_hours(ATTRS, [], False, NOW, END)
        self.assertEqual(sorted(got["slots"]), [_t(22, 30).isoformat(), _t(23).isoformat(), _t(23, 30).isoformat()])
        self.assertEqual(_r(got, _t(22, 30)), {"car": 0, "bat": 0, "house": 0.3, "exp": 0})
        self.assertEqual(_r(got, _t(23)), {"car": 0, "bat": 2.0, "house": 0.4, "exp": 0})
        self.assertEqual(_r(got, _t(23, 30)), {"car": 0, "bat": 0, "house": 0, "exp": 1.0})
        self.assertEqual(round(got["rest"]["house"], 3), 0.2)              # what is left of the one under way
        self.assertTrue(got["whole"])

    def test_charging_from_the_panels_is_not_the_grids(self):
        a = {"imp": _res((NOW, 5.0), (END, 5.0)), "soc": _res((NOW, 1.0), (END, 4.0))}
        self.assertEqual(_r(hh.half_hours(a, [], False, NOW, END), _t(23))["bat"], 0)

    def test_the_car_is_added_or_taken_out_of_predbats_import(self):
        w = [(_t(23), _t(23, 30), 1.5)]
        self.assertEqual(_r(hh.half_hours(ATTRS, w, True, NOW, END), _t(23)), {"car": 1.5, "bat": 2.0, "house": 0.4, "exp": 0})
        got = _r(hh.half_hours(ATTRS, w, False, NOW, END), _t(23))         # Predbat has it: the import stays 2.4
        self.assertEqual(got["car"], 1.5)
        self.assertAlmostEqual(got["car"] + got["bat"] + got["house"], 2.4, places=3)

    def test_without_predbat_the_car_alone(self):
        got = hh.half_hours({}, [(_t(23), _t(1, 0, 2), 7.0)], True, NOW, END)
        self.assertEqual((got["whole"], got["rest"]), (False, None))
        self.assertEqual({k: v["car"] for k, v in got["slots"].items()}, {_t(23).isoformat(): 1.75, _t(23, 30).isoformat(): 1.75})
        self.assertEqual(hh.half_hours({}, [], False, NOW, END)["slots"], {})
        got = hh.half_hours({}, [(_t(22), _t(23), 6.0)], True, NOW, END)              # charging now: what is left of it
        self.assertAlmostEqual(got["rest"]["car"], 2.0)


class Prices(unittest.TestCase):
    R = {"car": 2.0, "bat": 1.0, "house": 0.5, "exp": 1.0}
    IOG = {"imp": 0.30, "exp": 0.15, "lo": 0.07, "hi": 0.30}

    def _go(self, rates, r=None, **kw):
        return {k: v if v is None else round(v, 4) for k, v in hh.priced(_t(18).isoformat(), r or self.R, rates, **kw).items()}

    def test_the_clocks_rate_on_a_published_tariff(self):
        self.assertEqual(self._go({"imp": 0.2, "exp": 0.1}), {"car": 0.4, "bat": 0.2, "house": 0.1, "exp": 0.1})

    def test_a_planned_charge_puts_the_half_hour_off_peak(self):
        self.assertEqual(self._go(self.IOG), {"car": 0.14, "bat": 0.07, "house": 0.035, "exp": 0.15})
        self.assertEqual(self._go(self.IOG, dict(self.R, car=0.05))["house"], 0.15)        # below the draw that counts

    def test_past_the_six_hours_it_does_not(self):
        smb = dict(self.IOG, ev_lo=0.07, ev_hi=0.32)
        w = [(_t(12) + timedelta(minutes=30 * i), _t(12, 30) + timedelta(minutes=30 * i), 3.5) for i in range(14)]
        b = hh.boundary([], w, "Etc/UTC")                       # noon to 19:00: seven hours, the last past the cap
        go = lambda t, **k: hh.priced(t.isoformat(), self.R, dict(smb, **k), b, "Etc/UTC")       # noqa: E731
        self.assertAlmostEqual(go(_t(17, 30))["car"], 0.14)
        self.assertAlmostEqual(go(_t(18))["car"], 0.64)
        self.assertAlmostEqual(go(_t(18))["house"], 0.15)
        self.assertAlmostEqual(go(_t(18), imp=0.07)["house"], 0.035)                       # the night window's own

    def test_a_rate_not_out_yet_is_none(self):
        self.assertEqual(self._go({"imp": None, "exp": 0.1}), {"car": None, "bat": None, "house": None, "exp": 0.1})

    def test_nothing_planned_costs_nothing_whatever_the_price(self):
        """29 Dec 2026, the user: "the running total is short by an hour". Agile's prices stopped at 23:00, and an export of
        nothing had no cost, so neither the line nor the Total went on to midnight."""
        r = {"car": 0, "bat": 1.0, "house": 0.5, "exp": 0.0}
        self.assertEqual(self._go({"imp": 0.2, "exp": None}, r), {"car": 0, "bat": 0.2, "house": 0.1, "exp": 0})
        self.assertIsNone(self._go({"imp": 0.2, "exp": None})["exp"])                       # some export: not known
        nil = {"car": 0, "bat": 0, "house": 0.0002, "exp": 0}
        self.assertEqual(self._go({"imp": None, "exp": None}, nil), {"car": 0, "bat": 0, "house": 0, "exp": 0})

    def test_the_engines_rates(self):
        import engine
        bs = _t(18).isoformat()
        rate = {"import": 0.30, "export": None, "ev_device_off_peak": 0.07, "ev_device_peak": 0.32}
        with mock.patch.object(engine, "agile_prices", lambda: {"export": {"prices": [[bs, 12.5]]}}), \
             mock.patch.object(engine, "_kraken_rate_resolver", lambda ch, _b: rate[ch]), \
             mock.patch.object(engine, "_band_rates", lambda _b: (0.07, 0.30)), \
             mock.patch.object(engine, "_capped_schedules", lambda: True), \
             mock.patch.object(engine, "capped_at", lambda _b: True):
            with mock.patch.object(engine, "tariff_kind_at", lambda _b: "intelligent"):
                self.assertEqual(engine.planned_rates([bs])[bs], {"imp": 0.30, "exp": 0.125, "lo": 0.07, "hi": 0.30,
                                                                  "ev_lo": 0.07, "ev_hi": 0.32})
            with mock.patch.object(engine, "tariff_kind_at", lambda _b: "published"):
                self.assertEqual(engine.planned_rates([bs])[bs], {"imp": 0.30, "exp": 0.125})


class TheRoute(unittest.TestCase):

    def test_the_half_hours_their_costs_and_the_one_under_way(self):
        import engine
        import web.server as server
        now, end = _t(22, 10), END
        reads = [{"ts": "x", "value": 100.0}, {"ts": "y", "value": 100.5}]
        used = lambda v: {"meta": {"sub_meter": True}, "channels": {"import": {"reads": [{"value": 0}, {"value": v}]}}}   # noqa: E731
        store = mock.Mock()
        store.load_current_block.return_value = {"start": _t(22).isoformat(), "meters": {
            "b": used(0.4), "e1": used(0.3), "electricity_main": {"meta": {}, "channels": {"import": {"reads": reads}}}}}
        q = {"got": {"plan": ATTRS, "cars": []}, "now": now, "t0": _t(0), "t1": end, "t2": _t(0, 0, 3), "day": "2026-06-01", "hist": [],
             "battery": [("b", False)], "ev": ["e1", "e2"], "windows": [], "alone": False}
        with mock.patch.object(server, "_plan_inputs", lambda: q), mock.patch.object(server, "_config_timezone", lambda: "Etc/UTC"), \
             mock.patch.object(server.store_access, "store", lambda: store), \
             mock.patch.object(engine, "planned_rates", lambda s: {b: {"imp": 0.2, "exp": 0.1} for b in s}), \
             server.app.test_request_context("/api/plan/half-hours"):
            got = server.api_plan_half_hours().get_json()
        self.assertEqual((got["date"], got["battery"], got["ev"], got["whole"]), ("2026-06-01", "b", None, True))
        self.assertEqual(got["next"], end.isoformat())
        self.assertEqual(got["slots"][_t(23).isoformat()]["cost"], {"car": 0, "bat": 0.4, "house": 0.08, "exp": 0})
        self.assertEqual(got["now"]["slot"], _t(22).isoformat())
        # 0.5 counted, 0.4 of it the battery's, and 0.2 to come; two cars are nobody's, so Direct import's
        self.assertEqual(got["now"]["kwh"], {"house": 0.3, "bat": 0.4, "car": 0, "exp": 0})

        q.update(ev=["e1"])                                                # one car: it comes first, then the battery
        with mock.patch.object(server, "_plan_inputs", lambda: q), mock.patch.object(server, "_config_timezone", lambda: "Etc/UTC"), \
             mock.patch.object(server.store_access, "store", lambda: store), \
             mock.patch.object(engine, "planned_rates", lambda s: {b: {"imp": 0.2, "exp": 0.1} for b in s}), \
             server.app.test_request_context("/api/plan/half-hours"):
            got = server.api_plan_half_hours().get_json()
        self.assertEqual(got["now"]["kwh"], {"house": 0.2, "bat": 0.2, "car": 0.3, "exp": 0})

    def test_the_soak_leaves_it_out(self):
        with open(os.path.join(_ROOT, ".build", "soak.py"), encoding="utf-8") as f:
            self.assertIn('"/api/plan/half-hours": "Home Assistant state"', f.read())


def _fn(n):
    i = PAGE.index("function " + n + "(")
    return PAGE[i:PAGE.index("\n}\n", i) + 2]


@unittest.skipUnless(shutil.which("node"), "node not available")
class ThePage(unittest.TestCase):
    PLAN = {"date": "2026-06-01", "whole": True, "battery": "b", "ev": None,
            "now": {"slot": "2026-06-01T22:00:00", "kwh": {"house": 0.7, "bat": 0, "car": 0, "exp": 0}},
            "slots": {"2026-06-01T22:30:00": {"kwh": {"house": 0.3, "bat": 0, "car": 1.0, "exp": 0},
                                              "cost": {"house": None, "bat": None, "car": None, "exp": 0}},
                      "2026-06-01T23:00:00": {"kwh": {"house": 0.4, "bat": 2.0, "car": 0, "exp": 1.0},
                                              "cost": {"house": 0.1, "bat": 0.5, "car": 0, "exp": 0.2}}}}

    def _run(self, expr, plan=None, metric="kwh", block=30):
        js = ("var barHHDate='2026-06-01';var barMetric='%s',barBlockMinutes=%d,barPeriod='hh',barPlan={date:'2026-06-01',d:%s};" % (metric, block, json.dumps(plan or self.PLAN)) +
              "var barMeters=[{id:'electricity_main',is_sub:false},{id:'b',is_sub:true}];"
              "function barStandingVal(){return 0;} function barIncStanding(){return false;} function barCreditVal(){return 0;} function barSolar(){return false;}" +
              "\n".join(_fn(n) for n in ("barNetRaw", "barNetVal", "barNetSeries", "barPlanRow", "barPlanOf", "barPlanShare", "barPlanRun", "barPlanRunOn",
                                         "barPlanNext", "barPlanHas", "barHHMax", "barLoadState")) +
              "var at=Date.parse('2026-06-01T22:10:00Z');"
              "var rows=['21:30','22:00','22:30','23:00','23:30'].map(function(t,i){return {slot:'2026-06-01T'+t+':00',"
              "imp_kwh:i?0:4,exp_kwh:0,imp_cost:i?0:1,exp_cost:0};});"
              "console.log(JSON.stringify(" + expr + "));")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(js)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_device_not_on_the_chart_is_direct_import(self):
        self.assertEqual(self._run("barPlanOf('2026-06-01T22:30:00',at)"), {"electricity_main": 1.3, "b": 0, "exp": 0, "imp": 1.3})
        self.assertEqual(self._run("barPlanOf('2026-06-01T23:00:00',at)"), {"electricity_main": 0.4, "b": 2, "exp": 1, "imp": 2.4})

    def test_the_half_hour_under_way_is_drawn_while_it_is_that_half_hours(self):
        self.assertEqual(self._run("barPlanOf('2026-06-01T22:00:00',at)")["imp"], 0.7)
        self.assertIsNone(self._run("barPlanOf('2026-06-01T21:30:00',at)"))
        self.assertIsNone(self._run("barPlanOf('2026-06-01T22:00:00',Date.parse('2026-06-01T22:31:00Z'))"))

    def test_a_past_half_hour_is_never_drawn_from_an_old_plan(self):
        self.assertIsNone(self._run("barPlanOf('2026-06-01T22:30:00',Date.parse('2026-06-01T22:31:00Z'))"))

    def test_a_shorter_block_takes_its_share(self):
        self.assertEqual(self._run("barPlanOf('2026-06-01T23:15:00',at)", block=15)["b"], 1)

    def test_the_running_total_goes_over_the_half_hour_under_way(self):
        got = self._run("barPlanRun(rows,at)")
        self.assertEqual([v if v is None else round(v, 3) for v in got], [4, 4.7, 6, 7.4, None])
        self.assertEqual(self._run("barPlanRun(rows,at)", dict(self.PLAN, whole=False)), [None] * 5)

    def test_it_stops_where_there_is_no_price(self):
        p = dict(self.PLAN, now=None)
        self.assertEqual(self._run("barPlanRun(rows,at)", p, metric="cost"), [1, 1, None, None, None])

    COLS = "[{key:'imp_electricity_main',mid:'electricity_main'},{key:'imp_b',mid:'b'},{key:'imp_hp',mid:'hp'},{key:'imp_total'},{key:'exp'}]"

    def test_a_planned_row_of_the_table(self):
        self.assertEqual(self._run("barPlanRow(barPlanOf('2026-06-01T23:00:00',at)," + self.COLS + ",0)"),
                         {"total": 1.4, "imp_electricity_main": 0.4, "imp_b": 2, "imp_hp": None, "imp_total": 2.4, "exp": -1})
        self.assertEqual(self._run("barPlanRow(barPlanOf('2026-06-01T22:30:00',at),[{key:'imp_total'},{key:'exp'}],0)", metric="cost"),
                         {"total": None, "imp_total": None, "exp": 0})

    def test_totals_stay_what_was_used_with_the_plan_in_its_own_row(self):
        table = _fn("barBuildTable")
        plan, used = table.index("if (plan) {"), table.index("colTotals[c.key] = (colTotals[c.key] || 0) + vr;")
        self.assertLess(plan, used)
        self.assertIn("      return;\n    }", table[plan:used])                # a planned row never reaches the totals' sums
        self.assertIn("if (planAny && barPlan.d.whole && !(planNext", table)
        self.assertIn("With plan", table)

    NEXT = {"date": "2026-06-01", "whole": True, "battery": None, "ev": None, "now": None, "next": "2026-06-02T00:00:00",
            "slots": {"2026-06-02T00:00:00": {"kwh": {"house": 0.3, "bat": 0, "car": 1.0, "exp": 0}, "cost": {}},
                      "2026-06-02T00:30:00": {"kwh": {"house": 0.2, "bat": 0, "car": 0, "exp": 1.0}, "cost": {}}}}

    def test_tomorrows_running_total_is_its_own_and_ends_with_the_plan(self):
        got = self._run("(barHHDate='2026-06-02', barPlanRun(['00:00','00:30','01:00'].map(function(t){"
                        "return {slot:'2026-06-02T'+t+':00'};}),at))", self.NEXT)
        self.assertEqual([v if v is None else round(v, 3) for v in got], [1.3, 0.5, None])

    def test_tomorrow_is_offered_only_where_the_plan_reaches_it(self):
        today = "(barTodayStr=function(){return '2026-06-01';}, [barPlanHas(false),barPlanHas(true)])"
        self.assertEqual(self._run(today, self.NEXT), [False, True])
        self.assertEqual(self._run(today, dict(self.PLAN, next="2026-06-02T00:00:00")), [True, False])
        self.assertEqual(self._run(today.replace("2026-06-01", "2026-06-02"), self.NEXT), [False, False])    # a day old
        self.assertIn("barPlanWanted() && barPlanHas(true);", _fn("barHHMax"))

    def test_a_refresh_leaves_tomorrow_on_screen(self):
        """29 Dec 2026, the user on 2026.12.17-b14: "when the tomorrow HH chart updates it flips back to today". Each refresh
        of the days restores the saved view (_applyBarJson, barLoadState), which took any later day back to today."""
        go = ("(function(){barTodayStr=function(){return '2026-06-01';}; barTomorrowStr=function(){return '2026-06-02';};"
              "barPlanWanted=function(){return %s;}; barShow='devices'; EMT={lsKey:function(k){return k;}};"
              "barShowFromUrl=barFromSpiral=function(){};"
              "localStorage={getItem:function(){return JSON.stringify({period:'hh',metric:'kwh',hhDate:'2026-06-02'});}};"
              "barHHDate='2026-06-02'; %s barLoadState([2026]); return barHHDate;})()")
        self.assertEqual(self._run(go % ("true", ""), self.NEXT), "2026-06-02")
        self.assertEqual(self._run(go % ("true", "barPlan={date:null,d:null};"), self.NEXT), "2026-06-01")   # a page just opened
        self.assertEqual(self._run(go % ("false", ""), self.NEXT), "2026-06-01")                             # Plan off

    def test_the_tomorrow_button(self):
        sub = _fn("barBuildSubBar")
        self.assertIn("if (barHHMax() > today) {", sub)
        self.assertIn("tomBtn.onclick = function() { barHHSelect(barTomorrowStr()); };", sub)
        self.assertIn("next.disabled = (barHHDate >= barHHMax());", sub)
        # Plan turned off, or another view chosen, goes back to today
        self.assertIn("if (barHHDate > barHHMax()) { barHHDate = barTodayStr(); barSaveState(); }", _fn("barRender"))

    def test_the_other_views_have_no_plan(self):
        self.assertIn("barPeriod === 'hh' && barShow === 'devices' && barMetric !== 'co2' && (barHHDate === barTodayStr()",
                      _fn("barPlanView"))


if __name__ == "__main__":
    unittest.main()
