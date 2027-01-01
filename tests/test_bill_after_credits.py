"""
The totals quoted away from the Bill Summary are after the supplier's credits (28 Dec 2026, the user: "current EMT
billing charts does not use the billing figure 'Bill after credits' in any of the displays where it's quoted").

- The Billing tab's headings and period picker, and the Overview's This Bill and This Year, show the bill after
  credits, and say so, where the period has any; Today never does; a period without credits is as it was.
- `net_cost` and the card's Total Bill stay before credits: they are what EMT settles against the supplier's bill.
- The Overview's rows gain a Credits line, so they still make the total.
- A period's credits away from the card are the card's own "Credits" line, wherever each credit sits.

Every figure here is invented. Discriminating: every test fails on the parent, but the one labelled GUARD.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import account_credits as AC                                                # noqa: E402
import billing_view                                                         # noqa: E402
from tests.test_live_periods import CFG, TZ, TheLiveCards, _store           # noqa: E402

LON = ZoneInfo(TZ)
_LIVE = (TheLiveCards,)                             # in a tuple, so its own tests are not run again here
del TheLiveCards


def _c(i, posted, gross, *, made=None, doc=None, reason="WEEKEND_HAPPY_HOUR", rev=0):
    return {"id": str(i), "posted_date": posted, "created_at": (made or posted) + "T10:00:00", "title": "Credit",
            "reason_code": reason, "net_p": gross, "tax_p": 0, "gross_p": gross, "note": None, "is_reversed": rev,
            "billing_document_id": doc, "fetched_at": "2026-10-01T00:00:00"}


def _s(i, frm, to, issued):
    return {"id": i, "from_date": frm, "to_date": to, "issued_date": issued, "charged_from": frm,
            "charged_to": to, "fetched_at": "2026-10-01T00:00:00"}


class OnePlacement(unittest.TestCase):
    """The sum quoted elsewhere is the card's Credits line, period by period."""

    PERIODS = [("2026-07-03", "2026-08-03"), ("2026-08-03", "2026-09-03"), ("2026-09-03", "2026-10-03"),
               ("2026-10-03", "2026-11-03"), ("2026-01-01", "2027-01-01")]
    ST = [_s("s8", "2026-08-03", "2026-09-02", "2026-09-08"), _s("s9", "2026-09-03", "2026-10-02", "2026-10-08")]
    CR = [_c(1, "2026-07-10", 100),                                  # before every statement held
          _c(2, "2026-09-05", 200, doc="s8"),                        # dated in September, on August's statement
          _c(3, "2026-10-04", 400, made="2026-10-06"),               # on the first statement issued after it
          _c(4, "2026-10-20", 800),                                  # on no statement yet
          _c(5, "2026-09-06", 5000, reason="REVERSED_ACCOUNT_CHARGE"), _c(6, "2026-09-07", 5000, rev=1)]

    def _card(self, frm, to, st):
        rows = AC.card_rows(self.CR, [], None, frm, to, frm, to, LON, bill_total=0, statements=st, today="2026-10-25")
        return next((round(float(r["value"][1:]) * 100) for r in rows if r["text"] == "Credits"), 0)

    def test_each_period_has_its_cards_credits(self):
        for st, want in ((self.ST, [100, 200, 400, 800, 1500]), ([], [100, 0, 200, 1200, 1500])):
            got = AC.credits_by_period(self.CR, st, self.PERIODS, LON, today="2026-10-25")
            self.assertEqual(got, want)
            self.assertEqual(got, [self._card(f, t, st) for f, t in self.PERIODS])


class TheNewYear(unittest.TestCase):
    """1 Jan 2027, the user: December's credits, on no statement yet, were in the December bill and in 2027's total."""

    BILLS = [("2026-11-03", "2026-12-03"), ("2026-12-03", "2027-01-03"), ("2027-01-03", "2027-02-03")]
    CAL = [("2026-12-01", "2027-01-01"), ("2026-01-01", "2027-01-01"), ("2027-01-01", "2027-02-01"), ("2027-01-01", "2028-01-01")]
    ST = [_s("nov", "2026-11-03", "2026-12-02", "2026-12-08")]
    CR = [_c(1, "2026-12-16", 125, made="2026-12-17", doc="dec"), _c(2, "2026-12-24", 1000, doc="dec")]

    def _sums(self, st, today, periods):
        return AC.credits_by_period(self.CR, st, periods, LON, today=today, bills=self.BILLS)

    def test_before_and_after_the_bill_ends_and_when_its_statement_comes(self):
        dec = self.ST + [_s("dec", "2026-12-03", "2027-01-02", "2027-01-08")]
        for st, today in ((self.ST, "2026-12-30"), (self.ST, "2027-01-01"), (self.ST, "2027-01-04"), (dec, "2027-01-09")):
            with self.subTest(today=today):
                self.assertEqual(self._sums(st, today, self.BILLS), [0, 1125, 0])
                self.assertEqual(self._sums(st, today, self.CAL), [1125, 1125, 0, 0])

    def test_the_card_of_a_bill_a_month_or_a_year_lists_what_it_counts(self):
        for today in ("2027-01-01", "2027-01-04"):
            for (frm, to), want in zip(self.BILLS + self.CAL, [0, 2, 0, 2, 2, 0, 0]):
                rows = AC.card_rows(self.CR, [], None, frm, to, frm, to, LON, bill_total=0, statements=self.ST,
                                    today=today, bills=self.BILLS)
                self.assertEqual(sum(r.get("cls") == "credit" for r in rows), want, (today, frm, to))
                self.assertEqual([r["text"] for r in rows if r["type"] == "title"], ["Not on a statement yet"] if want else [])

    def test_a_year_takes_the_days_of_it_from_a_bill_across_it(self):
        cr = self.CR + [_c(3, "2027-01-02", 50, doc="dec")]
        st = self.ST + [_s("dec", "2026-12-03", "2027-01-02", "2027-01-08")]
        got = AC.credits_by_period(cr, st, [self.BILLS[1], self.CAL[1], self.CAL[3]], LON, today="2027-01-09", bills=self.BILLS)
        self.assertEqual(got, [1175, 1125, 50])


class _Served(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        _LIVE[0].setUpClass.__func__(cls)
        cls.st.upsert_account_statements([_s("s9", "2026-09-03", "2026-10-02", "2026-10-08")])

    _get = _LIVE[0]._get
    _live = _LIVE[0]._live

    def _with(self, credits):
        self.st = _store()
        self.addCleanup(self.st.close)
        self.st.upsert_account_statements([_s("s7", "2026-07-03", "2026-08-02", "2026-08-08"),
                                           _s("s9", "2026-09-03", "2026-10-02", "2026-10-08")])
        self.st.upsert_account_credits(credits)


CREDITS = [_c(1, "2026-09-20", 60, doc="s9"), _c(2, "2026-07-20", 100, doc="s7")]


class TheOverview(_Served):

    def test_this_bill_and_this_year_are_after_credits(self):
        self._with(CREDITS)
        p = self._live()
        self.assertEqual((p["bill"]["credits"], p["year"]["credits"]), (0.6, 1.6))
        for k in ("bill", "year"):
            self.assertEqual(p[k]["after_credits"], round(p[k]["net_cost"] - p[k]["credits"], 2))
            self.assertEqual(p[k]["rows"][-1], {"label": "Credits", "cost": -p[k]["credits"]})

    def test_today_is_not_and_net_cost_does_not_move(self):
        self._with([])
        bare = self._live()
        self._with(CREDITS)
        p = self._live()
        self.assertEqual({k: v["net_cost"] for k, v in p.items()}, {k: v["net_cost"] for k, v in bare.items()})
        self.assertEqual(p["today"], bare["today"])
        self.assertIn("credits", p["bill"])

    def test_without_credits_nothing_changes(self):
        """GUARD"""
        self._with([])
        for p in self._live().values():
            self.assertNotIn("after_credits", p)
            self.assertNotIn("Credits", [r["label"] for r in p["rows"]])
            self.assertNotIn("headline_text", p)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_the_card_takes_it_and_says_so(self):
        page = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()
        body = re.search(r"BILL_CARDS\.forEach\(function\(c\) \{.*?\n      \}\);", page, re.S).group(0)
        src = """var drawn = [], BILL_CURRENCY = '£', BILL_CARDS = [['today', 'today'], ['month', 'bill']];
var P = {today: {net_cost: 2, label: 'Today', rows: []},
         bill: {net_cost: 1, after_credits: 0, label: 'Sep', rows: []}};      // nothing left to pay is still a figure
function updateBillingCard(id, total, rows, period) { drawn.push([id, total, period]); }
%s
console.log(JSON.stringify(drawn));""" % body
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "t.js")
            with open(f, "w", encoding="utf-8") as h:
                h.write(src)
            out = subprocess.run(["node", f], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [["today", 2, "Today"], ["month", 0, "Sep · after credits"]])


class EveryPageHasTheSame(_Served):

    def test_the_bill_periods_reach_both(self):
        self._with([_c(1, "2026-09-20", 60, doc="s9"), _c(2, "2026-09-02", 30, doc="s9")])
        st, tz = self.st, LON
        bills = billing_view._bill_days(st, tz)
        self.assertTrue(bills)
        cal = [("2026-09-01", "2026-10-01"), ("2026-01-01", "2027-01-01")]
        got = billing_view.period_credits(st, tz, bills + cal)
        import usage_view
        from datetime import date, timedelta
        for (frm, to), v in zip(bills + cal, got):
            last = (date.fromisoformat(to) - timedelta(days=1)).isoformat()
            self.assertEqual(v, (usage_view.credits_between(st, TZ, frm, last) or {}).get("all"), (frm, to))


class TheBillingTab(_Served):

    def test_the_picker_says_after_credits_only_where_there_are_some(self):
        self._with(CREDITS)
        # September's bill has a credit; October, the calendar month its half-hours are in, has none
        d = [p for k in ("billing", "month") for p in self._get("kind=%s&include=net_cost" % k).get_json()["periods"]]
        seen = {True: 0, False: 0}
        for p in d:
            has = "credits" in p
            seen[has] += 1
            want = "£%.2f after credits" % (p["net_cost"] - p["credits"]) if has else None
            self.assertEqual(p.get("headline_text"), want)
        self.assertTrue(seen[True] and seen[False], seen)

    def _card(self):
        return billing_view.period_billing(self.st, CFG, TZ, "2026-09-02T23:00:00", "2026-10-02T23:00:00",
                                           {"kind": "billing"})["card"]

    def test_the_cards_headline_is_its_last_line_and_its_total_stays(self):
        self._with([])
        bare = self._card()
        self.assertNotIn("headline", bare)
        self._with(CREDITS)
        card = self._card()
        after = next(r["value"] for r in card["rows"] if r.get("cls") == "after-credits")
        self.assertEqual((card["headline"], card["total"]), (after + " after credits", bare["total"]))
        self.assertAlmostEqual(float(after[1:]), float(card["total"][1:]) - 0.6, places=2)

    def test_the_page_prints_them(self):
        src = open(os.path.join(_ROOT, "web", "templates", "billing_module.html"), encoding="utf-8").read()
        self.assertIn("p.headline_text || p.net_cost_text", src)
        self.assertIn("total = bill.card.headline || bill.card.total", src)


class AMinusBeforeThePound(unittest.TestCase):
    """28 Dec 2026, the user: a bill in your favour read "£-10.22" in Billing, "-£20.06" on the Overview."""

    def test_money(self):
        import bill_card
        self.assertEqual([bill_card.money(v) for v in (-10.22, 10.22, 0, -0.001)],
                         ["-£10.22", "£10.22", "£0.00", "£0.00"])

    def test_the_bill_after_credits(self):
        rows = AC.card_rows([_c(1, "2026-09-20", 500)], [], None, "2026-09-03", "2026-10-03", "", "", LON, bill_total=2)
        self.assertEqual([r["value"] for r in rows if r.get("cls") == "after-credits"], ["-£3.00"])

    def test_the_card_the_heading_and_the_list(self):
        for credits in ([], [_c(1, "2026-09-20", 60, doc="s9")]):
            st = _store()
            self.addCleanup(st.close)
            st._conn.execute("UPDATE blocks SET exp_cost = 9 WHERE meter_id = 'electricity_main' AND exp_kwh > 0")
            st._conn.commit()
            st.upsert_account_statements([_s("s9", "2026-09-03", "2026-10-02", "2026-10-08")])
            st.upsert_account_credits(credits)
            card = billing_view.period_billing(st, CFG, TZ, "2026-09-02T23:00:00", "2026-10-02T23:00:00",
                                               {"kind": "billing"})["card"]
            self.assertRegex(card["total"], r"^-£\d+\.\d\d$")
            if credits:
                self.assertRegex(card["headline"], r"^-£\d+\.\d\d after credits$")
            t = _Served("run")
            _Served.setUpClass()
            t.st = st
            p = next(p for p in t._get("kind=billing&include=net_cost").get_json()["periods"] if p["has_data"])
            self.assertRegex(p["net_cost_text"], r"^-£\d+\.\d\d$")
            if credits:
                self.assertRegex(p["headline_text"], r"^-£\d+\.\d\d after credits$")


if __name__ == "__main__":
    unittest.main()
