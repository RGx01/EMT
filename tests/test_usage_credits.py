"""
The supplier's credits in Usage Stats (27 Dec 2026, the user: "a new category selectable on the charts just like
standing charges"): free electricity alone, or every credit, taken off the cost as a category of its own. Every
figure here is invented.

Server: account_credits.usage_credits gives each counted credit a day — its own date, kept inside the bill period the
Bill Summary lists it in — and day_stats serves them beside the rows, whose figures do not move. Client: charts.html.

Discriminating: every test fails on the parent tree except those marked GUARD.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import account_credits as ac                         # noqa: E402
import store_types                                   # noqa: E402
import usage_view                                    # noqa: E402
from block_store import BlockStore                   # noqa: E402

TZ = ZoneInfo("Europe/London")
PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
CFG = {"meters": {"electricity_main": {"meta": {"timezone": "Europe/London", "currency_symbol": "£",
                                                "billing_day": 3, "block_minutes": 30}}}}
PERIODS = [("2026-09-03", "2026-10-03"), ("2026-10-03", "2026-11-03"), ("2026-11-03", "2026-12-03")]


def _credit(i, posted, title, reason, gross, *, made=None, doc=None, rev=0):
    return {"id": str(i), "posted_date": posted, "created_at": (made or posted) + "T10:00:00", "title": title,
            "reason_code": reason, "net_p": gross, "tax_p": 0, "gross_p": gross, "note": None, "is_reversed": rev,
            "billing_document_id": doc}


def _statement(i, frm, to, issued):
    return {"id": i, "from_date": frm, "to_date": to, "issued_date": issued, "charged_from": None, "charged_to": None}


STATEMENTS = [_statement("S1", "2026-09-08", "2026-10-07", "2026-10-08"),
              _statement("S2", "2026-10-08", "2026-11-06", "2026-11-07")]
CREDITS = [
    _credit(1, "2026-09-14", "Weekend Happy Hour", "WEEKEND_HAPPY_HOUR", 60, made="2026-10-08", doc="S1"),
    _credit(2, "2026-10-04", "Weekend Happy Hour", "WEEKEND_HAPPY_HOUR", 80, made="2026-10-08", doc="S1"),
    _credit(3, "2026-10-20", "Credit for referring A-0000ABC7", "REFERRAL_REWARD", 5000, doc="S2"),
    _credit(4, "2026-10-21", "Electricity", "REVERSED_ACCOUNT_CHARGE", 900, doc="S2"),
    _credit(5, "2026-11-05", "Power perks free electricity", "POWER_PERKS_FREE_ELECTRICITY", 210, doc="S2"),
    _credit(6, "2026-12-01", "Weekend Happy Hour", "WEEKEND_HAPPY_HOUR", 70),
]


class TheDays(unittest.TestCase):

    def _days(self, credits=CREDITS, statements=STATEMENTS, periods=PERIODS, today="2026-12-01"):
        return ac.usage_credits(credits, statements, periods, TZ, today=today)

    def test_each_on_its_date_kept_in_the_bill_that_lists_it(self):
        self.assertEqual([(c["day"], c["gbp"]) for c in self._days()],
                         [("2026-09-14", 0.6), ("2026-10-02", 0.8), ("2026-10-20", 50.0),
                          ("2026-11-02", 2.1), ("2026-12-01", 0.7)])

    def test_every_bill_holds_what_its_card_counts(self):
        got = self._days()
        for a, b in PERIODS:
            rows = ac.card_rows(CREDITS, [], None, a, b, a, b, TZ, statements=STATEMENTS, today="2026-12-01")
            card = sum(float(r["value"]) for r in rows if r.get("cls") == "credit")
            self.assertAlmostEqual(sum(c["gbp"] for c in got if a <= c["day"] < b), card, places=2, msg=a)

    def test_one_not_on_a_statement_yet_waits_in_the_bill_it_is_dated_in(self):
        """1 Jan 2027, the user: until then it moved to the new bill the day that began. Once a statement has come
        without it, it is the current bill's."""
        ps = PERIODS + [("2026-12-03", "2027-01-03")]
        self.assertEqual(self._days(periods=ps, today="2026-12-05")[-1]["day"], "2026-12-01")
        late = [dict(CREDITS[-1], created_at="2026-12-20T10:00:00")]                # back-dated, made after S3
        st = STATEMENTS + [_statement("S3", "2026-11-07", "2026-12-07", "2026-12-08")]
        self.assertEqual([c["day"] for c in self._days(late, st, ps, "2026-12-21")], ["2026-12-03"])

    def test_free_electricity_is_told_from_the_rest_for_either_supplier(self):
        self.assertEqual([c["free"] for c in self._days()], [True, True, False, True, True])
        for reason, title, free in (("FREE_ELECTRICITY_REWARD", "Free Electricity Reward", True),
                                    ("SMART_CHARGING_SAVING", "Smart charging saving", False),
                                    ("POINTS_REDEEMED_FOR_ACCOUNT_CREDIT", "Points redeemed", False),
                                    ("SOMETHING_NEW", "Weekend Saver free energy", True), (None, None, False)):
            self.assertIs(ac.is_free_electricity({"reason_code": reason, "title": title}), free, reason)

    def test_no_correction_and_no_account_number(self):
        got = self._days()
        self.assertEqual(len(got), 5)
        self.assertNotIn("A-0000ABC7", json.dumps(got))


class BesideTheRows(unittest.TestCase):

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "blocks.db")
        st = self.st = BlockStore(self.path)
        st._conn.execute("PRAGMA foreign_keys=OFF")
        st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
                         "VALUES (1, '2026-09-02T23:00:00', 3, 30, 'Europe/London')")
        st._conn.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter) VALUES (1, 'electricity_main', 0)")
        t = datetime(2026, 10, 18, 23, 0)
        while t < datetime(2026, 10, 21, 23, 0):
            st._conn.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, imp_cost, "
                             "standing_charge, is_provisional, interpolated) VALUES (?,?,'electricity_main',1,1,0.25,0.5,0,0)",
                             (t.isoformat(), (t + timedelta(minutes=30)).isoformat()))
            t += timedelta(minutes=30)
        st._conn.commit()

    def _stats(self):
        # through the pages' own read store, which holds only the methods it was generated with
        return usage_view.day_stats(store_types.ReadStore(self.path), CFG, "Europe/London", "2026-10-18T23:00:00", "2026-10-21T23:00:00")

    def test_served_whole_and_no_row_moves(self):
        before = self._stats()
        self.assertNotIn("credits", before)
        self.st.upsert_account_credits([dict(c, fetched_at="2026-12-01T00:00:00") for c in CREDITS])
        after = self._stats()
        self.assertEqual(after["rows"], before["rows"])
        self.assertEqual(sum(1 for c in after["credits"] if c["free"]), 4)
        self.assertEqual({k: v for k, v in after.items() if k not in ("credits", "credits_color")}, before)


def _fn(name):
    m = re.search(r"^(?:async )?function " + name + r"\(", PAGE, re.M)
    i = m.start()
    line = PAGE[i:PAGE.index("\n", i)]
    if line.count("{") == line.count("}"):
        return line + "\n"
    return PAGE[i:PAGE.index("\n}\n", i) + 2]


FNS = ("barBrDayKey", "barCreditsByDay", "barCreditKinds", "barCreditChoice", "barCreditMode", "barCreditSum",
       "barCreditVal", "barCreditLines", "barIncStanding", "barStandingVal", "barNetVal", "barNetRaw", "barAggRows",
       "barAccInc", "barAccKinds", "barAccSeriesList")
PRE = """
var EL = {'bar-credits-cb': {checked: true}, 'bar-credits-kind': {value: 'free'}, 'bar-standing-cb': {checked: false}};
var document = {getElementById: function(i) { return EL[i] || null; }};
var barMetric = 'cost', barPeriod = 'monthly', barCurrency = '£', barBrDays = null, barHasPostcode = false;
var barMeters = [], barAccSeries = 'net', barAccIncStanding = false;
function row(d, net) { return {year: 2026, month: 10, day: d, billing_period_start: '2026-10-03',
  billing_period_end: '2026-11-03', net_cost: net, standing: 0.5, imp_kwh: 4, exp_kwh: 0, imp_cost: net - 0.5, exp_cost: 0, meters: {}}; }
var barData = [row(5, 3), row(6, 4), row(9, 5)];
var barCredits = [{day: '2026-10-06', free: true, gbp: 0.6, title: 'Weekend Happy Hour'},
  {day: '2026-10-06', free: true, gbp: 0.8, title: 'Weekend Happy Hour'},
  {day: '2026-10-08', free: false, gbp: 1.5, title: 'Referral reward'},
  {day: '2026-08-01', free: true, gbp: 9, title: 'Free Electricity Reward'}];
"""


@unittest.skipUnless(shutil.which("node"), "node not available")
class OnThePage(unittest.TestCase):

    def _run(self, body):
        js = PRE + "\n".join(_fn(n) for n in FNS) + "\nvar barCreditDays = barCreditsByDay(barData, barCredits);\n" \
            + "var all = barAggRows(function() { return true; });\nconsole.log(JSON.stringify((function() {" + body + "})()));"
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(js)
        try:
            r = subprocess.run(["node", fh.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(fh.name)
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    def test_free_electricity_or_all_come_off_the_net(self):
        self.assertEqual(self._run("""var out = [barNetVal(all)]; EL['bar-credits-kind'].value = 'all'; out.push(barNetVal(all));
            EL['bar-credits-cb'].checked = false; out.push(barNetVal(all)); return out;"""), [9.1, 7.6, 10.5])

    def test_a_day_without_a_row_goes_to_the_nearest_in_its_bill_and_none_before_the_data(self):
        self.assertEqual(self._run("""return Object.keys(barCreditDays).map(function(k) {
            return [k, barCreditDays[k].length]; });"""), [["2026-10-06", 2], ["2026-10-09", 1]])

    def test_nothing_in_kwh_or_a_half_hour(self):
        self.assertEqual(self._run("""barMetric = 'kwh'; var a = [barCreditVal(all), barNetVal(all)];
            barMetric = 'cost'; barPeriod = 'hh'; return a.concat(barCreditVal(all));"""), [0, 12, 0])

    def test_the_hover_lists_them_by_title(self):
        self.assertEqual(self._run("EL['bar-credits-kind'].value = 'all'; return barCreditLines(all);"),
                         ["   Weekend Happy Hour \u00d7 2: £1.40", "   Referral reward: £1.50"])

    def test_running_total_takes_them_off_and_has_them_as_a_series(self):
        self.assertEqual(self._run("""var sum = function(k) { return Math.round(barData.reduce(function(t, r) {
              return t + barAccInc(r, k); }, 0) * 100) / 100; };
            var out = [sum('cost'), barAccSeriesList().some(function(s) { return s.id === 'credits'; })];
            EL['bar-credits-cb'].checked = false; out.push(sum('cost'));
            barAccSeries = 'credits'; out.push(barAccKinds()[0].title, sum('credits')); return out;"""),
                         [9.1, True, 10.5, "Free electricity credits", 1.4])

    def test_no_choice_where_only_one_kind_is_held(self):
        """An account with no free electricity gets its credits, not an empty choice."""
        self.assertEqual(self._run("barCredits = [barCredits[2]]; return [barCreditKinds(), barCreditMode()];"),
                         [False, "all"])

    def test_the_kept_rows_are_refreshed_when_only_a_credit_moved(self):
        i = PAGE.index("window.EMTDayRows = (function () {")
        mod = PAGE[i:PAGE.index("\n})();", i) + 6]
        js = """var window = global, mem = {}, asked = [], tok = 'a';
        var localStorage = {getItem: function(k) { return mem[k] || null; }, setItem: function(k, v) { mem[k] = v; },
                            removeItem: function(k) { delete mem[k]; }};
        var EMT = {carFigure: function() { return 'octopus'; }, lsKey: function(n) { return n; }, carQ: function() { return ''; }, appVersion: '1'};
        function apiUrl(u) { return u; }
        var R = {year: 2026, month: 10, day: 5};
        async function fetch(u) { asked.push(u);
          var j = u.indexOf('fields=days') > 0 ? {fingerprint: {history: 'h', epoch: 1, config: 'c', credits: tok, days: {'2026-10-05': 'x'}}}
                                               : {stats: {rows: [R], credits: [{gbp: tok === 'a' ? 1 : 2}]}};
          return {status: 200, json: async function() { return j; }}; }
        """ + mod + """
        (async function() { await EMTDayRows.get('1'); var n = asked.length; await EMTDayRows.get('2'); var same = asked.length - n;
          tok = 'b'; var p = await EMTDayRows.get('3');
          console.log(JSON.stringify([same, p.credits[0].gbp, p.rows.length])); })();"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout), [1, 2, 1])


if __name__ == "__main__":
    unittest.main()
