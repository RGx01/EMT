"""
Compare (docs/design/EMT-v5_compare_design.md, 11 Dec 2026, the user): a span cut into chapters where the home or a
tariff changed inside it, each a line over January to December of what a day averaged.

The model under node, on two years of days, 2024 and 2025: solar from 1 Jan 2024, a battery from 1 Jul 2024 replaced
on 1 Mar 2025, an export tariff switch on 10 Jul 2025, and an import tariff with a price change inside it.

Also driven by hand in a browser on a copy of a real database: 1,281 days in nine chapters, every day in one; the ticks,
each measure, both themes, a phone's width, the PDF, and every other view after it.

Discriminating: none of this exists on the parent.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8") as _f:
    CHARTS = _f.read()
with open(os.path.join(_ROOT, "web", "templates", "_where_from.html"), encoding="utf-8") as _f:      # Compare's working, shared with Insights
    CHARTS += _f.read()


def _js_fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and depth == 0:
            return src[i:j + 1]
        j += 1


FNS = ["barFlowYmd", "barAddDay", "barDayNo", "barTariffPriceStarts", "barTariffChangeDays", "barTariffVatOnly",
       "barTariffPricesMove", "barTariffPricesAt", "barTariffMoves", "barTariffMoveText", "barBillNet", "barTrfDays", "barTrfSum", "barCmpChanges", "barCmpChapters", "barCmpInPlace", "barCmpVal", "barCmpPkwh", "barCmpNets", "barCmpCredited", "barCreditSum", "barBrDayKey",
       "barCmpSum", "barCmpMonths", "barCmpShared", "barCmpMonthNames", "barCmpCut", "barCmpYears", "barCmpStarts", "barCmpHolding", "barTrfLastDay", "barTrfIso", "barCmpModel", "barCmpColor"]


def _prelude():
    kinds = CHARTS[CHARTS.index("var ERA_KINDS = {"):]
    return (kinds[:kinds.index("\n}\n", kinds.index("function eraIcon(")) + 3] +
            "var BAR_ACC_MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];"
            "var BAR_TARIFF_MOVING_DAYS = 7; var BAR_TRF_MIN_KWH = 0.5;" +
            "".join(re.findall(r"^var BAR_CMP_\w+ = [^;]+;", CHARTS, re.M)))


ERAS = [{"id": "s", "kind": "solar", "label": "Solar", "start": "2024-01-01"},
        {"id": "b1", "kind": "battery", "label": "Small", "start": "2024-07-01", "end": "2025-03-01"},
        {"id": "b2", "kind": "battery", "label": "Big", "start": "2025-03-01"},
        {"id": "m", "kind": "meter_change", "label": "New meter", "start": "2024-10-01"}]
TARIFFS = [
    {"direction": "import", "name": "Go", "from": "2023-06-01", "to": None,
     "prices": [{"kind": "unit", "band": "day", "from": "2023-06-01", "to": "2024-04-01", "exc": 20},
                {"kind": "unit", "band": "day", "from": "2024-04-01", "to": None, "exc": 25}]},
    {"direction": "export", "name": "Blip", "from": "2025-07-09", "to": "2025-07-09", "prices": []},
    {"direction": "export", "name": "Flat", "from": "2024-01-01", "to": "2025-07-10", "prices": []},
    {"direction": "export", "name": "Agile", "from": "2025-07-10", "to": None, "prices": []}]
WIN = {"id": "own:s", "from": "2024-01-01", "to": "2026-01-01", "label": "Solar"}


def _rows():
    out, d = [], date(2024, 1, 1)
    while d < date(2026, 1, 1):
        # £2 a day of import before the big battery, £1 after; the car charges on odd days from 1 Feb 2024
        r = {"year": d.year, "month": d.month, "day": d.day, "imp_kwh": 10.0 if d.day % 2 else 5.0,
             "imp_cost": 2.0 if d < date(2025, 3, 1) else 1.0, "exp_kwh": 1.0, "exp_cost": 0.1, "standing": 0.5,
             "carbon_g_net": None if d < date(2024, 6, 1) else 1000.0, "meters": {"electricity_main": {}}}
        if d >= date(2024, 2, 1) and d.day % 2:
            r["meters"]["car"] = {"imp_kwh": 4.0, "imp_cost": 0.4}
        out.append(r)
        d += timedelta(days=1)
    return out


def _run(expr, rows=None, eras=None, tariffs=None):
    data = (_rows() if rows is None else rows, ERAS if eras is None else eras, TARIFFS if tariffs is None else tariffs, WIN)
    src = "\n".join([_prelude()] + [_js_fn(CHARTS, f) for f in FNS] + [
        "var rows = %s, eras = %s, tariffs = %s, win = %s;" % tuple(json.dumps(x) for x in data),
        "function M(ticks, id, by) { return barCmpModel(win, rows, eras, tariffs, ticks || {}, id || 'net', '2026-01-01', by); }",
        "console.log(JSON.stringify(%s));" % expr])
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(src)
    try:
        r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(f.name)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


CH = ".chapters.map(function(c) { return [c.name, c.from, c.to, c.days]; })"


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheChapters(unittest.TestCase):

    def test_cut_at_each_change_inside_the_span(self):
        self.assertEqual(_run("M()" + CH), [
            ["Solar", "2024-01-01", "2024-07-01", 182], ["+ 🔋 Small", "2024-07-01", "2025-03-01", 243],
            ["+ 🔋 Big", "2025-03-01", "2025-07-10", 131], ["+ Agile", "2025-07-10", "2026-01-01", 175]])

    def test_every_day_and_pound_is_in_exactly_one(self):
        want = sum(r["imp_cost"] + 0.5 - 0.1 for r in _rows())
        for ticks in ({}, {"e:m": True, "ip:2023-06-01@2024-04-01": True}, {"e:b1": False, "x:2025-07-10": False}):
            got = _run("M(%s).chapters.map(function(c) { return [c.days, c.tot.net]; })" % json.dumps(ticks))
            with self.subTest(ticks=ticks):
                self.assertEqual(sum(g[0] for g in got), 731)
                self.assertAlmostEqual(sum(g[1] for g in got), want, places=6)

    def test_what_is_offered_and_what_is_ticked(self):
        got = _run("M().changes.map(function(c) { return [c.key, c.type, c.ticked, c.note]; })")
        self.assertEqual(got, [
            ["ip:2023-06-01@2024-04-01", "price", False, "import"], ["e:b1", "start", True, ""],
            ["e:m", "start", False, ""], ["e:b2", "start", True, "in place of Small"],
            ["x:2025-07-10", "tariff", True, "export tariff, after Flat"]])     # no blip, no "Small ended", no solar

    def test_a_tariff_renewed_under_its_name_is_offered_unticked(self):
        renewed = TARIFFS + [dict(TARIFFS[3], **{"from": "2025-11-01"})]
        renewed[3] = dict(TARIFFS[3], to="2025-11-01")
        got = _run("M().changes.slice(-1).map(function(c) { return [c.key, c.ticked, c.note]; })", tariffs=renewed)
        self.assertEqual(got, [["x:2025-11-01", False, "export tariff, renewed"]])

    def test_unticking_merges_the_chapters_either_side(self):
        self.assertEqual([c[1:3] for c in _run("M({'e:b2': false})" + CH)],
                         [["2024-01-01", "2024-07-01"], ["2024-07-01", "2025-07-10"], ["2025-07-10", "2026-01-01"]])

    def test_changes_a_few_days_apart_are_one_cut_at_the_last(self):
        near = TARIFFS[:2] + [dict(TARIFFS[2], to="2025-03-12"), dict(TARIFFS[3], **{"from": "2025-03-12"})]
        self.assertEqual(_run("M()" + CH, tariffs=near)[1:], [
            ["+ 🔋 Small", "2024-07-01", "2025-03-12", 254], ["+ 🔋 Big, + Agile", "2025-03-12", "2026-01-01", 295]])
        apart = near[:2] + [dict(near[2], to="2025-03-16"), dict(near[3], **{"from": "2025-03-16"})]      # 15 days
        self.assertEqual(len(_run("M()" + CH, tariffs=apart)), 4)

    def test_a_change_just_after_the_start_is_the_first_chapters(self):
        eras = [ERAS[0], {"id": "c", "kind": "ev", "label": "Car", "start": "2024-01-10"}]
        got = _run("M().chapters.slice(0, 1).map(function(c) { return [c.name, c.from, c.place]; })", eras=eras)
        self.assertEqual(got, [["Solar", "2024-01-01", ["☀️ Solar", "🚗 Car", "↓ Go", "↑ Flat"]]])

    def test_an_era_that_ended_cuts_too(self):
        pump = {"id": "h", "kind": "heat_pump", "label": "Pump", "start": "2020-01-01", "end": "2024-09-01"}
        got = _run("M()" + CH, eras=[ERAS[0], pump], tariffs=[])
        self.assertEqual([c[0] for c in got], ["Solar", "− ♨️ Pump"])


@unittest.skipUnless(shutil.which("node"), "node not available")
class ChaptersAsSpans(unittest.TestCase):
    """Chapters in Span's picker, and the way back to Compare."""

    def _js(self, expr, of="own:s", span=None, ticks=None, every=None):
        more = ["erasGroups", "barEraLabel", "barAccDateLabel", "barSpans", "barSpanList", "barSpanCurrent", "barSpansPending",
                "barCmpEverything", "barCmpParent", "barCmpSpanId", "barCmpSpans"]
        src = "\n".join([_prelude()] + [_js_fn(CHARTS, f) for f in FNS + more] + [
            "var barData = %s, barEras = %s, barTariffs = %s;" % tuple(json.dumps(x) for x in (_rows(), ERAS, TARIFFS)),
            "var barCmpOf = %s, barSpanId = %s, barCmpTicks = %s, barCmpAll = %s;" % tuple(
                json.dumps(x) for x in (of, span, ticks or {}, every)),
            "function barTodayStr() { return '2025-12-31'; }",
            "console.log(JSON.stringify(%s));" % expr])
        r = subprocess.run(["node", "-"], input=src, capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    LIST = "barSpanList().filter(function(o) { return /^ch:/.test(o.id); }).map(function(o) { return [o.id, o.group, o.label, o.to]; })"

    def test_the_span_last_compared_lists_its_chapters_first_newest_first(self):
        self.assertEqual(self._js(self.LIST), [
            ["ch:2025-07-10:now", "Chapters of ☀️ Solar", "4  + Agile", "2026-01-01"],
            ["ch:2025-03-01:2025-07-10", "Chapters of ☀️ Solar", "3  + 🔋 Big", "2025-07-10"],
            ["ch:2024-07-01:2025-03-01", "Chapters of ☀️ Solar", "2  + 🔋 Small", "2025-03-01"],
            ["ch:2024-01-01:2024-07-01", "Chapters of ☀️ Solar", "1  ☀️ Solar", "2024-07-01"]])
        self.assertEqual(self._js("barSpanList()[0].id"), "ch:2025-07-10:now")

    def test_its_ticks_cut_them_and_none_with_nothing_compared(self):
        off = {"own:s": {"e:b1": False, "e:b2": False, "x:2025-07-10": False}}
        self.assertEqual(self._js(self.LIST, ticks=off), [])                 # one chapter is the span itself
        self.assertEqual(self._js(self.LIST, of=None), [])
        self.assertEqual(len(self._js(self.LIST, of="@all")), 4)

    def test_the_span_shown_by_default_is_not_a_chapter(self):
        self.assertEqual(self._js("barSpanCurrent().id"), self._js("barSpans()[0].id"))

    def test_one_opened_is_kept_whatever_is_ticked_later(self):
        got = self._js("[barSpanCurrent().from, barSpanCurrent().to]", span="ch:2025-03-01:2025-07-10",
                       ticks={"own:s": {"e:b2": False}})
        self.assertEqual(got, ["2025-03-01", "2025-07-10"])

    def test_a_year_opened_is_called_by_it(self):
        for span, label in (("ch:2025-01-01:now", "2025"), ("ch:2024-01-01:2025-01-01", "2024"), ("ch:2025-03-05:2025-07-09", "Chapter")):
            self.assertEqual(self._js("barSpanCurrent().label", span=span), label)

    def test_one_outside_the_data_is_not_shown(self):
        self.assertEqual(self._js("barSpanCurrent().id", span="ch:2019-01-01:2020-01-01"), self._js("barSpans()[0].id"))

    def test_compare_comes_back_to_the_span_it_was_cut_from(self):
        self.assertEqual(self._js("barCmpParent().id", span="ch:2025-03-01:2025-07-10"), "own:s")
        self.assertEqual(self._js("barCmpParent().id", span="ch:2025-03-01:2025-07-10", of="@all"), "@all")
        self.assertEqual(self._js("barCmpParent().id", span="own:b2"), "own:b2")


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheMonths(unittest.TestCase):

    def test_a_month_is_what_a_day_averaged(self):
        got = _run("M().chapters.map(function(c) { return c.months.map(function(o) {"
                   " return o.v === null ? null : +o.v.toFixed(4); }); })")
        self.assertEqual(got[0], [2.4] * 6 + [None] * 6)                     # a month never held is a gap
        self.assertEqual(got[2], [None, None] + [1.4] * 5 + [None] * 5)

    def test_the_same_month_in_two_years_is_both_together(self):
        got = _run("M({'e:b1': false, 'e:b2': false, 'x:2025-07-10': false}).chapters[0].months[2]")
        self.assertEqual([[y["y"], y["n"], round(y["v"], 4)] for y in got["years"]], [[2024, 31, 2.4], [2025, 31, 1.4]])
        self.assertAlmostEqual(got["v"], 1.9, places=6)

    def test_part_of_a_month_is_marked(self):
        got = _run("M().chapters.map(function(c) { return c.months[6].n ? c.months[6].whole : null; })")
        self.assertEqual(got, [None, True, False, False])                    # July 2025 is split on the 10th

    def test_a_price_a_kwh_is_pounds_over_kwh_not_an_average_of_days(self):
        # June 2024: 15 days of 10 kWh and 15 of 5, at £2.40 net each
        self.assertAlmostEqual(_run("M({}, 'pk').chapters[0].months[5].v"), 30 * 2.4 * 100 / 225, places=6)

    def test_no_carbon_and_a_device_not_yet_there_are_gaps_not_noughts(self):
        self.assertEqual(_run("M({}, 'co2').chapters[0].months.slice(3, 6).map(function(o) { return o.v; })"), [None, None, 1])
        car = _run("M({}, 'dku:car').chapters[0].months.slice(0, 2).map(function(o) { return [o.v, o.n]; })")
        self.assertEqual(car[0], [None, 0])
        self.assertAlmostEqual(car[1][0], 15 * 4 / 29, places=6)             # days it did not charge are noughts
        self.assertEqual(car[1][1], 29)

    def test_against_the_one_before_over_the_months_both_hold(self):
        vs = ".map(function(c) { return c.vs && [c.vs.months, +c.vs.a.toFixed(4), +c.vs.b.toFixed(4)]; })"
        self.assertEqual(_run("M().chapters" + vs), [
            None, [[0, 1], 2.4, 2.4], None, None])       # July 2025, 9 days then 22, is whole in neither: no like for like
        both = _run("M({'e:b1': false, 'x:2025-07-10': false}).chapters" + vs)[1]
        self.assertEqual(both, [list(range(2, 12)), 2.4, 1.4])               # the second holds March to December

    def test_a_month_either_holds_only_part_of_does_not_count(self):
        self.assertIsNone(_run("barCmpShared([{v: 1, num: 30, den: 30, n: 30, of: 30, whole: false}], [{v: 1, num: 30, den: 30, n: 30, of: 30, whole: true}])"))
        self.assertEqual(_run("barCmpShared([{v: 1, num: 30, den: 30, n: 30, of: 30, whole: true}], [{v: 1, num: 30, den: 30, n: 30, of: 30, whole: true}])")["months"], [0])

    def test_a_price_a_kwh_over_several_months_is_pounds_over_kwh_too(self):
        # January and March, 31 days each: £30 for 300 kWh (10p) and £30 for 30 (100p). £60 over 330 kWh, not the 55p between
        a = ("[{v: 10, num: 3000, den: 300, n: 31, of: 31, whole: true}, {v: null},"
             " {v: 100, num: 3000, den: 30, n: 31, of: 31, whole: true}]")
        self.assertAlmostEqual(_run("barCmpShared(%s, %s).a" % (a, a)), 6000 / 330, places=6)
        # a month held twice counts once: two Januaries are the same
        b = a.replace("num: 3000, den: 300, n: 31,", "num: 6000, den: 600, n: 62,")
        self.assertAlmostEqual(_run("barCmpShared(%s, %s).b" % (a, b)), 6000 / 330, places=6)

    def _march(self, upto):
        # March 2024 whole at £2.40 a day, March 2025 at £1.40 up to a day of it
        rows = [r for r in _rows() if (r["year"], r["month"]) == (2024, 3) or
                ((r["year"], r["month"]) == (2025, 3) and r["day"] <= upto)]
        return _run("barCmpMonths(rows, 'net', {})[2]", rows=rows)

    def test_a_part_month_is_left_out_beside_a_whole_one(self):
        got = self._march(19)
        self.assertAlmostEqual(got["v"], 2.4, places=6)
        self.assertEqual((got["n"], got["whole"]), (31, True))
        self.assertEqual([(y["y"], y["n"], y["used"]) for y in got["years"]], [(2024, 31, True), (2025, 19, False)])

    def test_three_days_short_is_whole_and_four_is_not(self):
        self.assertEqual([self._march(d)["n"] for d in (28, 27)], [59, 31])

    def test_a_part_month_that_is_all_there_is_is_kept_and_marked(self):
        got = _run("barCmpMonths(rows, 'net', {})[2]", rows=[r for r in _rows() if r["month"] == 3 and r["day"] <= 10])
        self.assertEqual((got["n"], got["whole"]), (20, False))
        self.assertAlmostEqual(got["v"], 1.9, places=6)

    def test_the_months_named_in_runs(self):
        self.assertEqual(_run("barCmpMonthNames([0, 1, 2, 5, 10, 11])"), "Jan–Mar, Jun, Nov–Dec")


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheCredits(unittest.TestCase):
    """1 Jan 2027, the user: "credits should impact how much you paid per day". Invented: £3.10 of free electricity and
    £31 of a referral in March 2024, £6.20 free in March 2025."""

    DAYS = {"2024-03-05": [{"free": True, "gbp": 3.1}, {"free": False, "gbp": 31.0}], "2025-03-09": [{"free": True, "gbp": 6.2}]}

    def _m(self, mode, id_, what, by="years"):
        return _run("(function() { var m = barCmpModel(win, barCmpCredited(rows, %s, %s), eras, tariffs, {}, %s, '2026-01-01', %s);"
                    " return m.lines.map(function(c) { return %s; }); })()" % tuple(
                        [json.dumps(self.DAYS), json.dumps(mode), json.dumps(id_), json.dumps(by), what]))

    def test_they_come_off_what_a_day_cost(self):
        bare, free, every = (self._m(k, "net", "c.months[2].v") for k in ("", "free", "all"))
        self.assertAlmostEqual(bare[0] - free[0], 0.1)               # £3.10 over March's 31 days
        self.assertAlmostEqual(bare[1] - free[1], 0.2)
        self.assertAlmostEqual(bare[0] - every[0], 1.1)
        self.assertEqual(self._m("free", "net", "c.months[3].v"), self._m("", "net", "c.months[3].v"))   # no other month

    def test_and_off_the_price_a_kwh(self):
        bare, free = (self._m(k, "pk", "[c.months[2].v, c.months[2].den]") for k in ("", "free"))
        self.assertAlmostEqual(bare[0][0] - free[0][0], 310 / free[0][1])

    def test_the_table_still_adds_up(self):
        for c in self._m("all", "net", "c.tot"):
            self.assertAlmostEqual(c["net"], c["ic"] + c["sc"] - c["ec"] - c["cr"])
        self.assertAlmostEqual(sum(c["cr"] for c in self._m("all", "net", "c.tot", "chapters")), 40.3)     # each in one chapter

    def test_the_like_for_like_has_them(self):
        bare, free = (self._m(k, "net", "c.vs")[1] for k in ("", "free"))
        self.assertAlmostEqual((bare["a"] - free["a"]) * 366, 3.1, places=1)
        self.assertAlmostEqual((bare["b"] - free["b"]) * 365, 6.2, places=1)

    def test_a_measure_of_their_own(self):
        self.assertAlmostEqual(self._m("free", "cr", "c.months[2].v")[1], 0.2)
        self.assertEqual(self._m("free", "cr", "c.months[3].v"), [0, 0])

    def test_nothing_else_holds_one(self):
        for k in ("imp", "exp", "ik", "ek", "co2"):
            self.assertEqual(self._m("all", k, "c.months[2].v"), self._m("", k, "c.months[2].v"), k)
        f = _js_fn(CHARTS, "barCmpCreditMode")
        self.assertIn("id === 'cr' ? barCreditChoice() : barCmpNets(id) ? barCreditMode() : ''", f)

    def test_the_box_shows_with_the_net_and_says_so(self):
        self.assertIn("barCreditsUI(barCmpNets(now.id) || now.id === 'cr', now.id === 'cr');", _js_fn(CHARTS, "barCmpSyncUI"))
        self.assertIn("', after credits'", _js_fn(CHARTS, "barCmpWhat"))


@unittest.skipUnless(shutil.which("node"), "node not available")
class ALineAYear(unittest.TestCase):
    """11 Dec 2026, the user, of Tariffs' Month: what each month cost, year on year, and no month averaged with another."""

    def test_each_month_is_its_own_years_alone(self):
        got = _run("M({}, 'net', 'years').lines.map(function(c) { return [c.name, c.from, c.to, c.days,"
                   " c.months.map(function(o) { return +o.v.toFixed(4); })]; })")
        self.assertEqual(got, [["2024", "2024-01-01", "2025-01-01", 366, [2.4] * 12],
                               ["2025", "2025-01-01", "2026-01-01", 365, [2.4] * 2 + [1.4] * 10]])
        self.assertTrue(_run("M({}, 'net', 'years').lines.every(function(c) {"
                             " return c.months.every(function(o) { return o.years.length === 1; }); })"))

    def test_the_chapters_are_still_there_and_the_ticks_do_not_move_a_figure(self):
        self.assertEqual(_run("M({}, 'net', 'years')" + CH), _run("M()" + CH))
        one = "M(%s, 'pk', 'years').lines.map(function(c) { return c.months.map(function(o) { return o.v; }); })"
        self.assertEqual(_run(one % "{}"), _run(one % "{'e:b1': false, 'e:b2': false}"))

    def test_it_is_the_tariffs_views_month_to_the_penny(self):
        # net a kWh imported: both the month's £ over its kWh
        got = _run("M({}, 'pk', 'years').lines[0].months[5].v")
        self.assertAlmostEqual(got, 30 * 2.4 * 100 / 225, places=6)

    def test_a_span_starting_inside_a_year_has_its_part_of_it(self):
        got = _run("barCmpYears({from: '2024-07-14', to: '2025-03-10'}, rows).map(function(c) { return [c.name, c.from, c.to]; })")
        self.assertEqual(got, [["2024", "2024-07-14", "2025-01-01"], ["2025", "2025-01-01", "2025-03-10"]])

    def test_against_the_year_before(self):
        vs = _run("M({}, 'net', 'years').lines[1].vs")
        self.assertEqual(vs["months"], list(range(12)))
        self.assertAlmostEqual(vs["a"], 2.4, places=6)
        # each month at its length: the year's own figure, a leap year's too
        for id in ("net", "pk"):
            got = _run("(function(l) { return [l[1].vs.a, l[0].all.v, l[1].vs.b, l[1].all.v]; })(M({}, '%s', 'years').lines)" % id)
            self.assertAlmostEqual(got[0], got[1], places=6)
            self.assertAlmostEqual(got[2], got[3], places=6)

    def test_where_each_chapter_starts_and_what_a_month_holds(self):
        f = "barCmp%s(M().chapters, %d, %d).map(function(c) { return c.n; })"
        self.assertEqual([_run(f % ("Starts", 2025, m)) for m in (2, 3, 7)], [[], [3], [4]])
        self.assertEqual(_run(f % ("Starts", 2024, 1)), [])                  # the first is how the span began
        self.assertEqual([_run(f % ("Holding", 2025, m)) for m in (2, 3, 7, 8)], [[2], [3], [3, 4], [4]])


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheColours(unittest.TestCase):

    def _lines(self, n, dark):
        return _run("[%s].map(function(i) { return barCmpColor(i, %d, %s); })" % (",".join(map(str, range(n))), n, dark))

    def test_a_hue_each_up_to_eight(self):
        for dark in ("true", "false"):
            for n in (1, 5, 8):
                self.assertEqual(len({c["line"] for c in self._lines(n, dark)}), n)

    def test_past_eight_the_newest_have_them_and_the_older_are_grey(self):
        eight, ten = [c["line"] for c in self._lines(8, "true")], [c["line"] for c in self._lines(10, "true")]
        self.assertEqual(ten, ["#8a8f98"] * 2 + eight)

    def test_the_name_reads_on_its_colour(self):
        def lum(h):
            v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            return sum(w * (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for w, x in zip((0.2126, 0.7152, 0.0722), v))
        for dark in ("true", "false"):
            for c in self._lines(9, dark):
                a, b = sorted((lum(c["line"]), lum(c["ink"])))
                self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5, c)


def _split(expr, tariffs, rows, br):
    src = "\n".join([_prelude(), "var BAR_TARIFF_MOVING_DAYS = 7;"] + [_js_fn(CHARTS, f) for f in (
        "barFlowYmd", "barAddDay", "barDayNo", "barTariffPriceStarts", "barTariffPricesMove", "barTariffPricesAt",
        "barBillNet", "barCmpRatesOn", "barCmpSplitSide", "barCmpSplit", "barCmpParts", "barCmpPriceOn", "barCmpPricesBehind", "barCmpIsAverage", "barCmpPricesText", "barFmtDate", "barCmpPriceMove", "barCmpMonthsOf", "barCmpBridge")] + [
        "var BAR_ACC_MON = %s;" % json.dumps(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])] + [
        "var MONTHS_SHORT = BAR_ACC_MON;",
        "var tariffs = %s, rows = %s, br = %s;" % tuple(json.dumps(x) for x in (tariffs, rows, br)),
        "function side(f) { return barCmpSplitSide(rows.filter(f), br, tariffs, 2.5); }",
        "console.log(JSON.stringify(%s));" % expr])
    r = subprocess.run(["node", "-"], input=src, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def _price(kind, band, frm, to, inc):
    return {"kind": kind, "band": band, "from": frm, "to": to, "inc": inc, "exc": inc}


# Intelligent: 7p and 25p in March 2024, then 6p and 30p from 1 March 2025. Flat 24p from 1 June 2025.
IOG = {"direction": "import", "name": "IOG", "from": "2024-01-01", "to": "2025-06-01", "prices": [
    _price("unit", "off_peak", "2024-01-01", "2025-03-01", 7.0), _price("unit", "peak", "2024-01-01", "2025-03-01", 25.0),
    _price("unit", "off_peak", "2025-03-01", "2025-06-01", 6.0), _price("unit", "peak", "2025-03-01", "2025-06-01", 30.0)]}
FLAT = {"direction": "import", "name": "Flat", "from": "2025-06-01", "to": None, "prices": [
    _price("unit", "", "2025-06-01", None, 24.0)]}
AGILE = {"direction": "import", "name": "Agile", "from": "2025-06-01", "to": None, "prices": [
    _price("unit", "dynamic", "2025-06-01", None, None)]}


def _days(y, mo, n, cheap, std, exp=(0, 0), sc=0.5):
    """n days of one month: `cheap` and `std` each (kWh, £) a day, `exp` (kWh, £) a day."""
    rows, br = [], {}
    for d in range(1, n + 1):
        day = "%d-%02d-%02d" % (y, mo, d)
        rows.append({"year": y, "month": mo, "day": d, "exp_kwh": exp[0], "exp_cost": exp[1], "standing": sc})
        b = {}
        for k, c in (cheap, std):
            if k:
                n_ = int(c / k * 100 // 2.5)
                v = b.setdefault(str(n_), [0, 0, 0])
                v[0] += k; v[1] += c
        br[day] = {"meter": b}
    return rows, br


def _two(a, b):
    rows, br = [], {}
    for r, x in (a, b):
        rows += r; br.update(x)
    return rows, br


@unittest.skipUnless(shutil.which("node"), "node not available")
class WhereFrom(unittest.TestCase):
    """Design §7's second part: the difference in net cost, in parts that add up to it."""

    PARTS = ("usage", "when", "price", "paid", "sc", "exa", "exr", "cr")
    A = "function(r) { return r.year === 2024; }"
    B = "function(r) { return r.year === 2025; }"

    def _parts(self, tariffs, rows, br, months=(2,)):
        T = _split("barCmpSplit(side(%s), side(%s), %s)" % (self.A, self.B, json.dumps(list(months))), tariffs, rows, br)
        back = _split("barCmpSplit(side(%s), side(%s), %s)" % (self.B, self.A, json.dumps(list(months))), tariffs, rows, br)
        self.assertAlmostEqual(sum(T[k] for k in self.PARTS), T["net2"] - T["net1"], places=9)     # they add up
        for k in self.PARTS:
            self.assertAlmostEqual(back[k], -T[k], places=9)       # and the order does not matter
        return T

    def test_a_days_rates_from_its_tariff(self):
        got = _split("['2024-03-05', '2025-03-05', '2025-07-01'].map(function(d) { return barCmpRatesOn(tariffs, d); })",
                     [IOG, FLAT], [], {})
        self.assertEqual(got, [{"lo": 7, "hi": 25}, {"lo": 6, "hi": 30}, None])
        self.assertIsNone(_split("barCmpRatesOn(tariffs, '2025-07-01')", [IOG, AGILE], [], {}))

    def test_by_rate_not_by_the_clock(self):
        # a day's import at 7p is the cheap rate whenever it was: a car charged by Octopus in the afternoon is in it
        rows, br = _days(2024, 3, 31, (10, 0.70), (2, 0.50))
        s = _split("side(function() { return true; })[2]", [IOG], rows, br)
        self.assertEqual((s["n"], s["split"], s["one"]), (31, 31, 0))
        self.assertAlmostEqual(s["q"]["C"], 310); self.assertAlmostEqual(s["q"]["S"], 62)

    def test_more_at_the_cheap_rate_and_dearer_rates(self):
        # March 2024: 10 kWh cheap, 10 standard a day; March 2025: 15 cheap, 5 standard, and both rates moved
        rows, br = _two(_days(2024, 3, 31, (10, 0.70), (10, 2.50)), _days(2025, 3, 31, (15, 0.90), (5, 1.50)))
        T = self._parts([IOG], rows, br)
        self.assertAlmostEqual(T["usage"], 0, places=9)            # the same kWh
        self.assertLess(T["when"], 0)                              # more at the cheap rate saved
        self.assertGreater(T["price"], 0)                          # the dearer peak cost more
        self.assertEqual(T["paid"], 0)
        # by hand, a month of 31 days: when = 20 × Σ Δs × r̄ = 20 × 31 × (0.25 × 0.065 − 0.25 × 0.275)
        self.assertAlmostEqual(T["when"], 20 * 31 * (0.25 * 0.065 - 0.25 * 0.275), places=9)

    def test_a_rate_not_used_in_one_is_its_published_rate(self):
        rows, br = _two(_days(2024, 3, 31, (10, 0.70), (0, 0)), _days(2025, 3, 31, (10, 0.60), (5, 1.50)))
        T = self._parts([IOG], rows, br)
        self.assertGreater(T["when"], 0)                           # the standard rate came in

    def test_no_cheap_rate_on_either_side_is_the_price_paid(self):
        rows, br = _two(_days(2024, 6, 30, (10, 0.70), (2, 0.50)), _days(2025, 6, 30, (0, 0), (12, 2.88)))
        T = self._parts([IOG, AGILE], rows, br, months=(5,))
        self.assertEqual((T["when"], T["price"], T["split"], T["one"]), (0, 0, 0, 1))
        self.assertGreater(T["paid"], 0)

    def test_the_standing_charge_and_export(self):
        rows, br = _two(_days(2024, 3, 31, (10, 0.70), (0, 0), exp=(0, 0)),
                        _days(2025, 3, 31, (10, 0.70), (0, 0), exp=(6, 0.72), sc=0.6))
        T = self._parts([IOG], rows, br)
        self.assertAlmostEqual(T["sc"], 31 * 0.1, places=9)
        self.assertAlmostEqual(T["exa"], -31 * 0.72, places=9)     # all of it exported more: no rate before to change
        self.assertAlmostEqual(T["exr"], 0, places=9)

    def test_the_credits_are_a_part_of_their_own(self):
        rows, br = _two(_days(2024, 3, 31, (5, 0.35), (5, 1.25)), _days(2025, 3, 31, (5, 0.30), (5, 1.50)))
        rows[3]["credit"], rows[40]["credit"] = 2.0, 5.0
        T = self._parts([IOG], rows, br)
        self.assertAlmostEqual(T["cr"], -3.0)                       # £3 more given back: £3 off the net
        for r in rows:
            r.pop("credit", None)
        bare = self._parts([IOG], rows, br)
        self.assertEqual(bare["cr"], 0)
        self.assertAlmostEqual(T["net1"], bare["net1"] - 2.0)
        for k in self.PARTS[:-1]:
            self.assertAlmostEqual(T[k], bare[k])                    # no other part moves

    def test_the_prices_on_the_rate_lines(self):
        # the export rate fell inside the earlier line: its months are a year apart, so a rate moved though the later
        # line holds one price
        rows, br = _two(_days(2024, 3, 31, (10, 0.70), (10, 2.50), exp=(6, 0.90)),
                        _days(2025, 3, 31, (15, 0.90), (5, 1.50), exp=(8, 0.96)))
        got = _split("(function(T) { return [barCmpPriceMove(T.at, 'C', 'cheap '), barCmpPriceMove(T.at, 'S', 'standard '),"
                     " barCmpPriceMove(T.at, 'E', '')]; })(barCmpSplit(side(%s), side(%s), [2]))" % (self.A, self.B),
                     [IOG], rows, br)
        self.assertEqual(got, ["cheap 7.00p → 6.00p", "standard 25.00p → 30.00p", "15.00p → 12.00p"])
        same = _split("barCmpPriceMove({E: [10, 1.2, 20, 2.4]}, 'E', '')", [], [], {})
        self.assertEqual(same, "12.00p unchanged")

    def test_a_price_that_changed_is_called_an_average(self):
        """1 Jan 2027, the user, of a year whose cheap rate moved: "when did I pay 5.89p?\""""
        rows = [{"year": 2025, "month": m, "day": d} for m in (2, 3) for d in (1, 28)]
        got = _split("['C', 'S', 'P', 'E'].map(function(k) { var r = barCmpPricesBehind(tariffs, rows, k);"
                     " return [barCmpIsAverage(r), barCmpPricesText(r)]; })", [IOG], rows, {})
        self.assertEqual(got[0], [True, "7.00p 1 Feb 2025 – 28 Feb 2025; 6.00p 1 Mar 2025 – 28 Mar 2025"])
        self.assertEqual(got[1], [True, "25.00p 1 Feb 2025 – 28 Feb 2025; 30.00p 1 Mar 2025 – 28 Mar 2025"])
        self.assertEqual(got[2][1][:16], "7.00p and 25.00p")
        self.assertEqual(got[3], [True, "no tariff held"])
        self.assertEqual(_split("barCmpPriceMove({C: [10, 0.7, 10, 0.589]}, 'C', 'cheap ', true)", [], [], {}),
                         "cheap on average 7.00p → 5.89p")

    def test_a_price_that_did_not_is_not(self):
        rows = [{"year": 2025, "month": 3, "day": d} for d in (1, 15, 31)]
        out = dict(FLAT, direction="export", name="Out")
        was = {"direction": "export", "name": "Old", "from": "2024-01-01", "to": None, "prices": [_price("unit", "", "2024-01-01", None, 15.0)]}
        self.assertEqual(_split("(function(r) { return [barCmpIsAverage(r), barCmpPricesText(r)]; })(barCmpPricesBehind(tariffs, rows, 'C'))",
                                [IOG], rows, {}), [False, "6.00p"])
        june = [{"year": 2025, "month": 6, "day": d} for d in (1, 30)]
        self.assertEqual(_split("barCmpPricesText(barCmpPricesBehind(tariffs, rows, 'P'))", [IOG, FLAT], june, {}), "24.00p")
        # an export agreement left open beside the one that took its place: the later one's price
        self.assertEqual(_split("barCmpPricesText(barCmpPricesBehind(tariffs, rows, 'E'))", [was, out], june, {}), "24.00p")

    def test_agile_is_always_an_average(self):
        june = [{"year": 2025, "month": 6, "day": d} for d in (1, 30)]
        self.assertEqual(_split("(function(r) { return [barCmpIsAverage(r), barCmpPricesText(r)]; })(barCmpPricesBehind(tariffs, rows, 'P'))",
                                [IOG, AGILE], june, {}), [True, "Agile, whose price keeps changing"])

    def test_the_bridge_steps_from_one_net_to_the_other(self):
        B = _split("barCmpBridge(100, [10, -30, 5])", [], [], {})
        self.assertEqual([(s["a"], s["b"]) for s in B["steps"]], [(100, 110), (110, 80), (80, 85)])
        self.assertEqual(B["end"], 85)
        self.assertLess(B["lo"], 80); self.assertGreater(B["hi"], 110)
        self.assertGreater(B["lo"], 0)                             # not from zero: the parts would be slivers

    def test_the_months_each_side_holds_with_their_years(self):
        # a chapter over New Year: its autumn is one year and its winter the next, in time order
        c = {"months": {str(i): {"years": [{"y": 2025 if i >= 8 else 2026, "used": True}]} for i in (0, 1, 8, 9, 10, 11)}}
        self.assertEqual(_split("barCmpMonthsOf(%s, [0, 1, 8, 9, 10, 11])" % json.dumps(c), [], [], {}),
                         "Sep–Dec 2025, Jan–Feb 2026")
        # a month held in two years names both; a year left out (part month) is not named
        c = {"months": {"2": {"years": [{"y": 2024, "used": True}, {"y": 2025, "used": True}]},
                        "3": {"years": [{"y": 2024, "used": True}, {"y": 2025, "used": False}]}}}
        self.assertEqual(_split("barCmpMonthsOf(%s, [2, 3])" % json.dumps(c), [], [], {}), "Mar 2024–2025, Apr 2024")


class ThePage(unittest.TestCase):

    def test_a_view_beside_the_others(self):
        self.assertIn("barSetShow('compare',this)", CHARTS)
        self.assertIn("'devices','brackets','flow','running','tariffs','compare'", CHARTS)
        self.assertIn("if (barCmp()) { barCmpRender(); return; }", _js_fn(CHARTS, "barRender"))

    def test_the_tariffs_and_eras_are_asked_for_and_drawn_when_they_land(self):
        self.assertIn("barLoadTariffs(); barLoadEras();", _js_fn(CHARTS, "barCmpRender"))
        for f in ("barLoadTariffs", "barLoadEras"):
            self.assertIn("barCmp())", _js_fn(CHARTS, f))

    def test_the_choices_are_remembered(self):
        for k in ("cmpMeasure", "cmpAll", "cmpTicks", "cmpOf", "cmpBy"):
            self.assertIn(k + ":", _js_fn(CHARTS, "barStateNow"))
            self.assertIn("st." + k, _js_fn(CHARTS, "barLoadState"))

    def test_names_the_user_wrote_are_escaped(self):
        for f in ("barCmpCutsHtml", "barCmpStrip", "barCmpTable", "barCmpMenu"):
            self.assertIn("_eraEsc(c.name)", _js_fn(CHARTS, f))

    def test_the_pdfs_table_is_read_light_as_its_chart_is(self):
        # a chapter's colour differs in the dark: read after, the rows' dots were not their lines'
        f = _js_fn(CHARTS, "_doPdfExport")
        self.assertLess(f.index("barPdfLight = true"), f.index("tblHtml = tblEl.outerHTML"))
        self.assertLess(f.index("tblHtml = tblEl.outerHTML"), f.index("barPdfLight = false"))

    def test_where_from_opens_under_the_row(self):
        t = _js_fn(CHARTS, "barCmpTable")
        self.assertIn("barCmpSplitToggle(' + c.n + ', event)", t)
        self.assertIn("'<tr class=\"bar-cmp-split-row\"><td colspan=\"' + (mode ? 12 : 11) + '\">' + barCmpSplitHtml(m, c)", t)
        self.assertIn("barBrFetch('resolution=day&kind=all')", _js_fn(CHARTS, "barCmpBrReady"))

    def test_where_from_is_in_the_pdf(self):
        # the PDF is its own page with its own short stylesheet: without the bridge's rules its bars had no size
        f = _js_fn(CHARTS, "_doPdfExport")
        self.assertIn("barPdfRules(/bar-cmp-(split|bridge)/)", f)
        self.assertIn(".bar-cmp-split{position:static!important;width:auto!important;", f)
        self.assertIn(".bar-cmp-why{display:none;}", f)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_the_pdf_takes_the_pages_own_rules(self):
        js = _js_fn(CHARTS, "barPdfRules") + """
function R(sel) { return {selectorText: sel, cssText: sel + '{x:1}'}; }
var document = {styleSheets: [
  {cssRules: [R('.bar-cmp-split'), R('#bar-table td'), {cssText: '@media (max-width:600px){...}'}, R('.bar-cmp-bridge-step')]},
  {get cssRules() { throw new Error('another origin'); }}]};
console.log(JSON.stringify(barPdfRules(/bar-cmp-(split|bridge)/)));
"""
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), ".bar-cmp-split{x:1}.bar-cmp-bridge-step{x:1}")

    def test_where_from_says_which_years_it_compares(self):
        # "Oct–Nov against 2" read as the same months: they are a year apart
        f = _js_fn(CHARTS, "barCmpSplitHtml")
        self.assertIn("a = barCmpMonthsOf(prev, T.months), b = barCmpMonthsOf(c, T.months)", f)
        self.assertIn("came from</b>, ' + b +\n    ' against ' + a +", f)
        self.assertIn("['The export rate changed', T.exr, PE[0]", _js_fn(CHARTS, "barCmpParts"))

    def test_where_from_is_a_bridge_as_wide_as_the_table_shows(self):
        f = _js_fn(CHARTS, "barCmpSplitHtml")
        self.assertIn("barCmpBridgeHtml(P.rows, {", f)
        self.assertIn("barCmpBridge(o.net[0], rows.map(", _js_fn(CHARTS, "barCmpBridgeHtml"))
        self.assertIn("wrap.clientWidth - 48", f)
        self.assertNotIn("<table>", f)                             # the rows were a table 760 px wide

    def test_chapters_or_years_is_a_switch_on_the_page(self):
        self.assertIn('data-v="years">Years</button>', CHARTS)
        self.assertIn("barCmpBy);", _js_fn(CHARTS, "barCmpRender"))
        self.assertIn("add('A line for'", _js_fn(CHARTS, "barPdfSettings"))

    def test_a_part_month_is_joined_by_dots(self):
        self.assertIn("borderDash: function(s) { return s.p0.raw.o.whole && s.p1.raw.o.whole ? undefined : [2, 4]; }",
                      _js_fn(CHARTS, "barCmpChart"))

    def test_the_page_says_years_are_folded_and_what_a_tick_does(self):
        self.assertIn("folded onto one year", _js_fn(CHARTS, "barCmpStrip"))
        self.assertIn("barCmpDates(c)", _js_fn(CHARTS, "barCmpStrip"))
        self.assertIn("'Split at '", _js_fn(CHARTS, "barCmpCutsHtml"))
        self.assertIn("starts a new chapter", _js_fn(CHARTS, "barCmpCutsHtml"))
        self.assertIn("left out", _js_fn(CHARTS, "barCmpChart"))

    def test_a_line_is_never_known_by_its_shade_alone(self):
        self.assertIn("plugins: yr ? [barCmpEnds, barCmpStartMarks] : [barCmpEnds]", _js_fn(CHARTS, "barCmpChart"))
        self.assertIn("<b>' + c.n + '</b>", _js_fn(CHARTS, "barCmpStrip"))


def _penny_rows(year, n=40):
    """Days whose parts come to a fraction of a penny: added up unrounded they drift from the bill. `net_cost` as the
    day rows carry it."""
    import sys
    sys.path.insert(0, _ROOT)
    from billing import bill_net_from_day_rollups
    out = []
    for i in range(n):
        d = date(year, 1, 1) + timedelta(days=i)
        r = {"year": d.year, "month": d.month, "day": d.day, "imp_kwh": 10.0, "imp_cost": 1.0 + (0.004 if year == 2025 else 0.003),
             "exp_kwh": 2.0, "exp_cost": 0.3, "standing": 0.5, "meters": {}}
        r["net_cost"] = bill_net_from_day_rollups([{"meter_id": "electricity_main", "imp_cost": r["imp_cost"],
                                                    "exp_cost": r["exp_cost"], "standing_charge": r["standing"]}])
        out.append(r)
    return out


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheBillsNet(unittest.TestCase):
    """1 Jan 2027, the user: 2026 in Compare was some pence off Insights. Insights, Billing and the other views round
    each day to the penny and add those up, as the bill does; Compare and Tariffs added up the unrounded days."""

    ROWS = _penny_rows(2024) + _penny_rows(2025)
    WANT = 40 * 1.20           # a year: each day £1.203 or £1.204, £1.20 on the bill; unrounded, £48.12 and £48.16

    def test_a_years_net(self):
        got = _run("M({}, 'net', 'years').lines.map(function(c) { return [c.tot.net, c.all.v]; })", rows=self.ROWS)
        self.assertEqual(len(got), 2)
        for net, a_day in got:
            self.assertAlmostEqual(net, self.WANT, places=6)
            self.assertAlmostEqual(a_day, 1.20, places=6)

    def test_credits_come_off_it(self):
        rows = [dict(r, credit=0.1) for r in self.ROWS]
        for net, a_day in _run("M({}, 'net', 'years').lines.map(function(c) { return [c.tot.net, c.all.v]; })", rows=rows):
            self.assertAlmostEqual(net, self.WANT - 4.0, places=6)
            self.assertAlmostEqual(a_day, 1.10, places=6)

    def test_net_p_a_kwh(self):
        got = _run("M({}, 'pk', 'years').lines.map(function(c) { return c.all.v; })", rows=self.ROWS)
        for v in got:
            self.assertAlmostEqual(v, 12.0, places=6)

    def test_import_p_a_kwh(self):
        """1 Jan 2027, the user: Insights' average import rate, which the net p/kWh is not. No standing charge, export
        or credits in it."""
        rows = [dict(r, credit=0.1) for r in self.ROWS]
        got = _run("M({}, 'ip', 'years').lines.map(function(c) { return [c.all.v, c.months[0].v]; })", rows=rows)
        for v, want in zip(got, (10.03, 10.04)):
            self.assertAlmostEqual(v[0], want, places=6)
            self.assertAlmostEqual(v[1], want, places=6)
        self.assertEqual(_run("[barCmpNets('pk'), barCmpNets('ip'), barCmpPkwh('ip'), barCmpPkwh('net')]"), [True, False, True, False])
        # under half a kWh: no price, as the net has none
        self.assertEqual(_run("barCmpSum([{imp_kwh: 0.1, imp_cost: 1}], 'ip', {}).v"), None)

    def test_import_p_a_kwh_is_offered_and_reads_as_pence(self):
        self.assertIn("{id: 'ip', label: 'Import p/kWh'}", _js_fn(CHARTS, "barCmpMeasures"))
        self.assertIn("barCmpPkwh(id) ? 'p'", _js_fn(CHARTS, "barCmpFmt"))
        self.assertIn("o.id === 'ip' ? '' : ' a day'", _js_fn(CHARTS, "barCmpWhat"))

    def test_the_steps_end_at_it_with_the_pennies_a_step(self):
        br = {"%d-%02d-%02d" % (r["year"], r["month"], r["day"]): {"meter": {"4": [10.0, r["imp_cost"], 0]}} for r in self.ROWS}
        rows = [r for r in self.ROWS if r["month"] == 1]
        T, P = _split("""(function() { var T = barCmpSplit(side(function(r) { return r.year === 2024; }),
            side(function(r) { return r.year === 2025; }), [0]);
            return [T, barCmpParts(T, tariffs, function() { return rows; }, ['a', 'b'], [T.bill1, T.bill2]).rows]; })()""",
                      [FLAT], rows, br)
        self.assertAlmostEqual(T["bill1"], 31 * 1.20, places=6)
        self.assertAlmostEqual(T["bill2"], 31 * 1.20, places=6)
        by = {p[0]: p[1] for p in P}
        self.assertAlmostEqual(by["Rounding"], -0.031, places=6)          # the import rose 0.1p a day, the bill did not
        self.assertAlmostEqual(sum(by.values()), T["bill2"] - T["bill1"], places=6)

    def test_where_from_shows_the_bills(self):
        f = _js_fn(CHARTS, "barCmpSplitHtml")
        self.assertIn("net: [T.bill1, T.bill2], money: barTrfMoney", f)
        self.assertIn("[prev.name, c.name], [T.bill1, T.bill2]);", f)


if __name__ == "__main__":
    unittest.main()
