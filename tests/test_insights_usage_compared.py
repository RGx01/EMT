"""
Insights' Usage tab, compared with an earlier period (1 Jan 2027, the user): where the difference came from, as Compare
draws it, over the days both periods have.

What was wrong: a month or year still running was set against the whole of the earlier one; and the bullets gave the
import's difference with each device's and the house's beside it, which are parts of it, so the same pounds twice.

Checked in a browser on a copy of a real database too: years, months, a year one day old and one the history starts
inside; the steps and the devices each to the penny; a phone's width, both themes and the PDF.

Discriminating: every test but those marked GUARD fails on the parent, which has none of it.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "web"))

from block_store import BlockStore                   # noqa: E402

TZ = "Europe/London"


def _page(name):
    with open(os.path.join(_ROOT, "web", "templates", name), encoding="utf-8") as fh:
        return fh.read()


INS = _page("insights.html")
WF = _page("_where_from.html")


def _fn(src, name):
    i = src.index("function %s(" % name)
    depth, j = 0, src.index("{", src.index(")", i))
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and depth == 0:
            return src[i:j + 1]
        j += 1


def _d(s):
    return date.fromisoformat(s)


class TheSameDays(unittest.TestCase):
    """match_periods.matched, alone."""

    def m(self, now, then, first="2020-01-01T00:00", last="2030-01-01T00:00", yearly=False):
        from match_periods import matched
        return matched(tuple(map(_d, now)), tuple(map(_d, then)), datetime.fromisoformat(first),
                       datetime.fromisoformat(last), yearly)

    def test_two_whole_months(self):
        m = self.m(("2026-03-01", "2026-04-01"), ("2026-02-01", "2026-03-01"))
        self.assertTrue(m["whole"])
        self.assertEqual((m["then"]["start"], m["then"]["end"]), ("2026-02-01", "2026-02-28"))

    def test_a_year_a_few_hours_old(self):
        m = self.m(("2027-01-01", "2028-01-01"), ("2026-01-01", "2027-01-01"), last="2027-01-01T14:00", yearly=True)
        self.assertEqual(m["now"], {"start": "2027-01-01", "end": "2027-01-01", "until": "14:00"})
        self.assertEqual(m["then"], {"start": "2026-01-01", "end": "2026-01-01", "until": "14:00"})
        self.assertFalse(m["whole"] or m["cut"])

    def test_data_to_midnight_ends_the_day_before(self):
        m = self.m(("2027-01-01", "2027-02-01"), ("2026-12-01", "2027-01-01"), last="2027-01-06T00:00")
        self.assertEqual((m["now"]["end"], m["now"]["until"], m["then"]["end"]), ("2027-01-05", None, "2026-12-05"))

    def test_a_day_the_earlier_month_has_not(self):
        m = self.m(("2026-03-01", "2026-04-01"), ("2026-02-01", "2026-03-01"), last="2026-03-30T10:30")
        self.assertEqual((m["then"]["end"], m["then"]["until"]), ("2026-02-28", None))     # all of its last day

    def test_29_february(self):
        m = self.m(("2024-01-01", "2025-01-01"), ("2023-01-01", "2024-01-01"), last="2024-02-29T09:00", yearly=True)
        self.assertEqual((m["then"]["end"], m["then"]["until"]), ("2023-02-28", None))

    def test_a_history_that_starts_inside_the_earlier_one_cuts_both(self):
        m = self.m(("2024-01-01", "2025-01-01"), ("2023-01-01", "2024-01-01"), first="2023-06-05T13:00", yearly=True)
        self.assertEqual((m["then"]["start"], m["now"]["start"], m["cut"]), ("2023-06-06", "2024-06-06", True))

    def test_no_day_in_common(self):
        self.assertIsNone(self.m(("2027-01-01", "2027-02-01"), ("2026-12-01", "2027-01-01"), last="2026-12-20T00:00"))
        self.assertIsNone(self.m(("2026-03-01", "2026-04-01"), ("2026-02-01", "2026-03-01"), first="2026-03-10T00:00"))


class TheRoute(unittest.TestCase):
    """/api/energy?...&against=, on a store with December and two and a half days of January."""

    @classmethod
    def setUpClass(cls):
        import server
        cls.server = server
        st = cls.st = BlockStore(os.path.join(tempfile.mkdtemp(), "blocks.db"))
        st._conn.execute("PRAGMA foreign_keys=OFF")
        st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
                         "VALUES (1, '2020-01-01T00:00:00', 1, 30, ?)", (TZ,))
        st._conn.execute("INSERT INTO meters (meter_id, config_period_id, is_sub_meter) VALUES ('electricity_main', 1, 0)")
        t, end = datetime(2026, 12, 1), datetime(2027, 1, 3, 12, 0)
        while t < end:
            k = 1.0 if t < datetime(2027, 1, 1) else 2.0
            st._conn.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, imp_rate, imp_cost, "
                             "exp_kwh, exp_cost, standing_charge) VALUES (?,?,'electricity_main',1,?,0.1,?,0,0,0.5)",
                             (t.isoformat(), (t + timedelta(minutes=30)).isoformat(), k, k * 0.1))
            t += timedelta(minutes=30)
        st._conn.commit()

    def ask(self, url):
        import store_access
        from unittest import mock
        with mock.patch.object(store_access, "store", lambda *a: self.st), \
                mock.patch.object(self.server, "_config_timezone", lambda *a: TZ), \
                mock.patch.object(self.server, "load_config", lambda *a: {"meters": {"electricity_main": {"meta": {}}}}):
            r = self.server.app.test_client().get(url)
        return r.status_code, r.get_json()

    def test_a_month_so_far_against_the_same_days(self):
        code, j = self.ask("/api/energy?resolution=period&include=usage&kind=month&year=2027&month=1&against=prev")
        self.assertEqual(code, 200, j)
        a = j["against"]
        self.assertEqual(a["match"]["then"], {"start": "2026-12-01", "end": "2026-12-03", "until": "12:00"})
        self.assertAlmostEqual(a["then"]["imp_kwh"], 120.0)               # 2.5 days of December, not 31
        self.assertAlmostEqual(j["usage"]["imp_kwh"], 240.0)
        self.assertEqual(a["label"], "December 2026")
        self.assertNotIn("now", a)

    def test_nothing_to_compare_with(self):
        code, j = self.ask("/api/energy?resolution=period&include=usage&kind=month&year=2026&month=12&against=prev")
        self.assertEqual((code, j["against"]), (200, None))

    def test_not_asked_for_not_sent(self):
        """GUARD: every other reader of the period."""
        _, j = self.ask("/api/energy?resolution=period&include=usage&kind=month&year=2027&month=1")
        self.assertNotIn("against", j)
        self.assertNotIn("credits", j["usage"])                           # none held

    def test_a_range_that_stops_in_its_last_day(self):
        _, j = self.ask("/api/energy?resolution=period&include=usage&kind=range&start=2026-12-01&end=2026-12-02&until=06:00")
        self.assertAlmostEqual(j["usage"]["imp_kwh"], 60.0)
        for bad in ("25:00", "x"):
            self.assertEqual(self.ask("/api/energy?resolution=period&kind=range&start=2026-12-01&end=2026-12-02&until=" + bad)[0], 400)

    def test_the_credits_on_those_days(self):
        import usage_view
        from unittest import mock
        held = {"credits": [{"day": "2026-12-02", "free": True, "gbp": 1.5, "title": "a"},
                            {"day": "2026-12-03", "free": False, "gbp": 2.0, "title": "b"},
                            {"day": "2026-12-04", "free": False, "gbp": 4.0, "title": "c"}]}
        with mock.patch.object(self.st, "get_account_credits", lambda: [1]), \
                mock.patch.object(usage_view, "_credits_meta", lambda *a: held):
            got = usage_view.credits_between(self.st, TZ, "2026-12-01", "2026-12-03")
        self.assertEqual(got, {"all": 3.5, "free": 1.5, "kinds": True})


class TheCarbon(unittest.TestCase):
    """The Carbon tab's comparison, which set a month so far against the whole of the earlier one (1 Jan 2027, the
    user). Every test fails on the parent, which answers `against` for usage alone."""

    @classmethod
    def setUpClass(cls):
        TheRoute.setUpClass.__func__(cls)
        # 200 g/kWh from noon on 2 December: readings before it, as a history has before its carbon was fetched
        cls.st._conn.execute("UPDATE blocks SET carbon_g = imp_kwh * 200 WHERE block_start >= '2026-12-02T12:00:00'")
        cls.st._conn.commit()

    ask = TheRoute.ask
    URL = "/api/energy?resolution=period&include=carbon&kind=month&against=prev"

    def test_the_same_days_where_there_is_carbon(self):
        code, j = self.ask(self.URL + "&year=2027&month=1")
        self.assertEqual(code, 200, j)
        a = j["against"]
        # carbon starts on the 2nd at noon: both from the 3rd, to noon; the readings alone would start on the 1st
        self.assertEqual(a["match"]["then"], {"start": "2026-12-03", "end": "2026-12-03", "until": "12:00"})
        self.assertEqual(a["match"]["now"], {"start": "2027-01-03", "end": "2027-01-03", "until": "12:00"})
        self.assertAlmostEqual(a["then"]["carbon_g_net"], 24 * 200.0, places=3)        # not December's 29 days
        self.assertAlmostEqual(a["now"]["carbon_g_net"], 48 * 200.0, places=3)
        self.assertAlmostEqual(j["carbon"]["carbon_g_net"], 240 * 200.0, places=3)     # the cards' own: the month so far

    def test_usage_is_still_by_the_readings(self):
        """GUARD."""
        _, j = self.ask(self.URL.replace("carbon", "usage") + "&year=2027&month=1")
        self.assertEqual(j["against"]["match"]["then"]["start"], "2026-12-01")
        self.assertIn("net_cost", j["against"]["then"])

    def test_nothing_to_compare_with(self):
        _, j = self.ask(self.URL + "&year=2026&month=12")
        self.assertIn("against", j)
        self.assertIsNone(j["against"])

    def test_one_facet_at_a_time(self):
        self.assertEqual(self.ask(self.URL.replace("include=carbon", "include=usage,carbon") + "&year=2027&month=1")[0], 400)

    def test_the_page_uses_them_everywhere(self):
        r = _fn(INS, "renderInsights")
        self.assertIn("renderComparison(ag.now || d, _cmp, ag);", r)
        self.assertIn("!ag.match.whole ? insDiffSpan(ag.match.then)", r)                # the second mix bar's label
        self.assertIn("insDiffDays(ag.match)", _fn(INS, "renderComparison"))
        self.assertIn("insDiffDays(ag.match)", _fn(INS, "renderUsage"))


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheCard(unittest.TestCase):

    def js(self, expr, pre=""):
        names = ["insCreditMode", "insCreditOf", "insNetRate", "insPence", "_insMoney", "insDiffSpan", "insDiffDays", "insDiffRows", "insDiffBrackets", "insDiffHtml",
                 "insDiffUses", "insDiffUsesHtml", "uDeviceMeta", "escHtml", "insCreditChoice", "insCreditSave"]
        src = "\n".join([WF[WF.index("<script>") + len("<script>"):WF.index("</script>")]] + [_fn(INS, n) for n in names] +
                        [pre, "console.log(JSON.stringify(%s));" % expr])
        r = subprocess.run(["node", "-"], input=src, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    TARIFF = [{"direction": "import", "name": "IOG", "from": "2025-01-01", "to": None, "prices": [
        {"kind": "unit", "band": "off_peak", "from": "2025-01-01", "to": None, "inc": 7.0},
        {"kind": "unit", "band": "peak", "from": "2025-01-01", "to": None, "inc": 27.0}]}]

    def side(self, year, cheap, peak, exp, months, sc, credit):
        rows = [{"day": "%d-%02d-05" % (year, m), "b": {"meter": {"2": [cheap, cheap * .07], "10": [peak, peak * .27]},
                                                        "export": {"4": [exp, exp * .12]}}} for m in months]
        net = sum(cheap * .07 + peak * .27 - exp * .12 for _ in months) + sc
        return {"d": {"net_cost": net, "standing_charge": sc}, "br": {"rows": rows, "width_p": 2.5}, "credit": credit,
                "name": str(year), "tip": "t"}

    def steps(self, a, b, by_month=True):
        html = self.js("insDiffHtml(%s, %s, %s, %s, true)" % (json.dumps(a), json.dumps(b), json.dumps(self.TARIFF),
                                                              json.dumps(by_month)))
        out = []
        for row in html.split('<div class="bar-cmp-bridge-row')[1:]:
            what, amt = re.search(r"<span>(.*?)</span><span>(.*?)</span>", row).groups()
            v = re.sub(r"<small>.*", "", amt).replace("−", "-").replace("£", "").replace("+", "")
            out.append((re.sub(r" <small>.*", "", what), float(v)))
        return out

    def test_the_net_rate_is_compares_net_p_a_kwh(self):
        """1 Jan 2027, the user: what a kWh cost all told, beside the average import rate. Compare's own sum, on the
        same days, has to come to it."""
        charts = _page("charts.html")
        days = [{"imp_kwh": 10.0, "imp_cost": 1.004, "standing": 0.5, "exp_cost": 0.3, "net_cost": 1.2, "credit": c} for c in (0, 5.0)]
        d = {"imp_kwh": 20.0, "net_cost": 2.4}
        pre = ("var BAR_TRF_MIN_KWH = %s;" % re.search(r"var BAR_TRF_MIN_KWH = ([\d.]+);", charts).group(1) +
               "\n".join(_fn(charts, n) for n in ("barCmpPkwh", "barCmpVal", "barCmpSum")))
        for credit, rows in ((0, [dict(r, credit=0) for r in days]), (5.0, days)):
            ours, compares = self.js("[insNetRate(%s, %s), barCmpSum(%s, 'pk', {}).v]" % (json.dumps(d), credit, json.dumps(rows)), pre)
            self.assertAlmostEqual(ours, compares, places=9)
            self.assertAlmostEqual(ours, (2.4 - credit) * 5, places=9)          # 12p, then -13p

    def test_no_net_rate_on_next_to_nothing(self):
        self.assertEqual(self.js("[insNetRate({imp_kwh: 0.1, net_cost: 1}, 0), insPence(null), insPence(-0.001), insPence(-0.226)]"),
                         [None, "—", "0.00", "-0.23"])

    def test_the_net_rate_is_on_the_card(self):
        self.assertIn('id="u-net-rate"', INS)
        r = _fn(INS, "renderUsage")
        self.assertIn("var netRate = insNetRate(d, credit);", r)
        self.assertIn("insNetRate(cmpData, insCreditOf(cmpData, creditMode))", r)

    def test_the_days_compared_are_said_unless_both_are_whole(self):
        m = {"now": {"start": "2027-01-01", "end": "2027-01-01", "until": "14:00"},
             "then": {"start": "2026-01-01", "end": "2026-01-01", "until": "14:00"}, "cut": False, "whole": False}
        self.assertEqual(self.js("insDiffDays(%s)" % json.dumps(m)),
                         "Over the days both have: 1 Jan 2027 up to 14:00, against 1 Jan 2026 up to 14:00.")
        self.assertEqual(self.js("insDiffDays(%s)" % json.dumps(dict(m, whole=True))), "")

    def test_the_steps_make_the_difference(self):
        a, b = self.side(2025, 100, 10, 5, (1, 2, 3), 45.0, 2.0), self.side(2026, 150, 4, 9, (1, 2, 3), 48.0, 7.0)
        s = self.steps(a, b)
        self.assertEqual((s[0][0], s[-1][0]), ("Net, 2025", "Net, 2026"))
        self.assertAlmostEqual(s[0][1], round(a["d"]["net_cost"] - 2.0, 2), places=2)
        self.assertAlmostEqual(s[-1][1], round(b["d"]["net_cost"] - 7.0, 2), places=2)
        self.assertAlmostEqual(s[0][1] + sum(v for _, v in s[1:-1]), s[-1][1], delta=0.03)
        by = dict(s)
        self.assertEqual((by["Standing charge"], by["Credits"]), (3.0, -5.0))
        self.assertNotIn("Rounding", by)

    def test_as_it_was_not_at_an_average_day(self):
        # a part month of each: Compare scales them up to a whole one, this card must not
        a, b = self.side(2025, 100, 0, 0, (1,), 0, 0), self.side(2026, 200, 0, 0, (1,), 0, 0)
        self.assertEqual(dict(self.steps(a, b))["Used more or less from the grid"], 7.0)

    def test_a_month_only_one_of_them_has(self):
        a, b = self.side(2025, 100, 0, 0, (1,), 0, 0), self.side(2026, 100, 0, 0, (1, 2), 0, 0)
        s = self.steps(a, b)
        self.assertEqual((s[0][1], s[-1][1]), (7.0, 14.0))
        self.assertEqual(dict(s)["Used more or less from the grid"], 7.0)

    def test_two_months_of_different_names(self):
        a, b = self.side(2026, 100, 10, 0, (11,), 0, 0), self.side(2026, 80, 10, 0, (12,), 0, 0)
        s = self.steps(a, b, by_month=False)
        self.assertAlmostEqual(sum(v for _, v in s[1:-1]), -1.4, delta=0.02)

    def test_the_devices_and_the_house_make_the_import(self):
        then = {"imp_kwh": 100, "imp_cost": 10, "sub_meters": {"ev": {"imp_kwh": 60, "imp_cost": 4, "label": "Car", "meter_type": "ev"}}}
        now = {"imp_kwh": 130, "imp_cost": 12, "sub_meters": {"ev": {"imp_kwh": 50, "imp_cost": 3.5, "label": "Car", "meter_type": "ev"},
                                                             "hp": {"imp_kwh": 45, "imp_cost": 5, "label": "Heat", "meter_type": "heat_pump"}}}
        u = self.js("insDiffUses(%s, %s)" % (json.dumps(then), json.dumps(now)))
        self.assertEqual([o["name"].split(" ", 1)[1] for o in u], ["Heat", "Direct import", "Car", "grid import"])
        for i, d in enumerate((then, now)):
            self.assertAlmostEqual(sum(o["k"][i] for o in u[:-1]), d["imp_kwh"])
            self.assertAlmostEqual(sum(o["c"][i] for o in u[:-1]), d["imp_cost"])

    def test_the_house_has_a_card_before_the_devices(self):
        r = _fn(INS, "renderUsage")
        self.assertIn("if (cards.length) cards.unshift({mid: U_HOUSE, sm: uHouse(d), info: U_HOUSE_META});", r)
        self.assertIn("mid === U_HOUSE ? uHouse(cmpData) : cmpSubs[mid]", r)      # and its change, when comparing
        self.assertNotIn("Direct to", INS)

    def test_a_device_named_as_markup_is_text(self):
        u = [{"name": "<img src=x>", "k": [1, 2], "c": [1, 2]}]
        self.assertNotIn("<img", self.js("insDiffUsesHtml(%s)" % json.dumps(u)))

    def test_which_credits(self):
        for credit, c, want in (({"on": True, "kind": "free"}, {"kinds": True}, "free"), ({"on": True, "kind": "all"}, {"kinds": True}, "all"),
                                ({"on": True, "kind": "free"}, {"kinds": False}, "all"), ({"on": False, "kind": "all"}, {"kinds": True}, ""),
                                ({"on": True, "kind": "all"}, None, "")):
            self.assertEqual(self.js("insCreditMode(%s)" % json.dumps(c), "_insCredit = %s;" % json.dumps(credit)), want)

    def test_the_choice_is_usage_stats_own(self):
        pre = """var kept = {bar: '{"credits":true,"creditKind":"all","period":"hh"}'}, _insUsage = null, _insCredit = null;
var EMT = {lsKey: function(k) { return k === 'emt_bar_state' ? 'bar' : k; }};
var localStorage = {getItem: function(k) { return kept[k] || null; }, setItem: function(k, v) { kept[k] = v; }};
var document = {getElementById: function(id) { return id === 'u-credits-cb' ? {checked: false} : {value: 'free'}; }};
function _insSaveState() {}
var was = insCreditChoice(); insCreditSave();"""
        was, now = self.js("[was, JSON.parse(kept.bar)]", pre)
        self.assertEqual(was, {"on": True, "kind": "all"})
        self.assertEqual(now, {"credits": False, "creditKind": "free", "period": "hh"})     # and the rest of it kept


class ThePages(unittest.TestCase):

    def test_one_copy_for_both(self):
        charts = _page("charts.html")
        for page in (charts, INS):
            self.assertIn("{% include '_where_from.html' %}", page)
            self.assertNotIn("function barCmpSplit(", page)
        self.assertIn("barCmpBridgeHtml(", _fn(charts, "barCmpSplitHtml"))
        self.assertIn("barCmpBridgeHtml(", _fn(INS, "insDiffHtml"))

    def test_the_old_bullets_are_gone(self):
        self.assertNotIn("generateUsageNarrative", INS)

    def test_the_pdf_has_the_cards_rules(self):
        f = _fn(INS, "insExportPdf")
        self.assertIn("['wf-style', 'u-diff-style']", f)
        self.assertIn('id="wf-style"', WF)
        self.assertIn('id="u-diff-style"', INS)


if __name__ == "__main__":
    unittest.main()
