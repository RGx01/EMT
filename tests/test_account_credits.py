"""
The account's credits and Octoplus events on the bill (docs/design/EMT-v5_account_credits_design.md,
10 Dec 2026, the user: "I'd like to see the credits on billing charts summary in the period for which they
were paid along with the dates of the weekends the credits were for"; revised the same evening, "we need to
compare the credits with bills as they don't match").

- A credit is placed on the statement it was issued on — its billing_document_id, else the first statement
  issued on or after the day it was made — and the statement in the bill it charges for (not its own days); the
  credits not on a statement yet in the period holding today. With no statement held, by posted date.
- A Weekend Happy Hour credit names its hour, matched to the joined event with the same reward, oldest first;
  never guessed.
- Corrections (REVERSED_ACCOUNT_CHARGE, a negative or reversed credit) are listed, not counted.
- Saving Sessions and Power Ups in the period are shown with their Octopoints, not netted.
- Fetched once a day where the supplier offers it (Octopus; EDF asked nothing); a failure keeps what is held.
- The joined events come from Octopus's app backend with the Kraken token sent bare.
- Another customer's account number (a referral credit's title) is never stored; a support file drops a
  credit's note; the Billing tab's change token moves with a credit or a statement, not a re-fetch.

Every figure here is invented. Discriminating: every test here fails on the parent, but those labelled GUARD.
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import account_credits as AC                        # noqa: E402
import engine                                       # noqa: E402
import suppliers                                    # noqa: E402
from block_store import BlockStore                  # noqa: E402

LON = ZoneInfo("Europe/London")


def _c(id_, posted, gross, reason="WEEKEND_HAPPY_HOUR", created=None, title="Weekend Happy Hour", note=None,
       reversed_=False, doc=None):
    return {"id": id_, "posted_date": posted, "created_at": created or posted + "T03:00:00+00:00",
            "title": title, "reason_code": reason, "net_p": gross, "tax_p": 0, "gross_p": gross, "note": note,
            "is_reversed": reversed_, "billing_document_id": doc}


def _e(id_, start, pence=None, typ="WEEKEND_HAPPY_HOUR", points=None, kwh=10.0, results="SUCCESS"):
    h = int(start[11:13])
    return {"event_id": id_, "event_type": typ, "start_at": start, "end_at": start[:11] + "%02d:00:00" % (h + 1),
            "event_status": "DONE", "results_status": results, "reward_pence": pence, "reward_points": points,
            "energy_kwh": kwh}


def _s(id_, frm, to, issued):
    """A statement charging for `frm` to `to`. Its own days run on past them, from the last statement's close
    to its own, as a supplier's do (10 Dec 2026: the first build took these for the bill's)."""
    from datetime import date, timedelta
    d = lambda x, n: (date.fromisoformat(x) + timedelta(days=n)).isoformat()      # noqa: E731
    return {"id": id_, "from_date": d(frm, 3), "to_date": d(issued, -1), "issued_date": issued,
            "charged_from": frm, "charged_to": to}


class TheMatch(unittest.TestCase):

    def test_each_credit_takes_its_own_hour(self):
        """Two hours one Sunday, paid together later in either order: each to its own reward."""
        ev = [_e(1, "2026-09-20T09:00:00", 71), _e(2, "2026-09-20T10:00:00", 74), _e(3, "2026-09-27T09:00:00", 72)]
        cr = [_c("a", "2026-09-27", 74, created="2026-10-09T05:00:00+00:00"),
              _c("b", "2026-09-27", 71, created="2026-10-09T05:00:00+00:00"),
              _c("c", "2026-10-07", 72, created="2026-11-09T05:00:00+00:00")]
        m = AC.match_happy_hours(cr, ev)
        self.assertEqual({k: v["event_id"] for k, v in m.items()}, {"a": 2, "b": 1, "c": 3})

    def test_the_oldest_unpaid_hour_first(self):
        """The same reward twice: the earlier credit pays the earlier hour."""
        ev = [_e(1, "2026-09-06T09:00:00", 70), _e(2, "2026-09-13T09:00:00", 70)]
        cr = [_c("late", "2026-09-22", 70, created="2026-10-09T13:00:00+00:00"),
              _c("early", "2026-09-17", 70, created="2026-09-18T13:00:00+00:00")]
        m = AC.match_happy_hours(cr, ev)
        self.assertEqual((m["early"]["event_id"], m["late"]["event_id"]), (1, 2))

    def test_never_an_hour_after_the_credit_was_made(self):
        ev = [_e(1, "2026-10-04T09:00:00", 78)]
        self.assertEqual(AC.match_happy_hours([_c("x", "2026-09-27", 78, created="2026-10-01T00:00:00+00:00")], ev),
                         {})

    def test_no_match_is_said_not_guessed(self):
        rows = AC.card_rows([_c("x", "2026-10-04", 70)], [], None, "2026-10-01", "2026-11-01",
                            "2026-09-30T23:00:00", "2026-10-31T23:59:00", LON)
        self.assertIn("Weekend Happy Hour · paid 4 Oct · hour not found", rows[1]["text"])


class TheStatement(unittest.TestCase):
    """The design §2a/§4a: a statement lists the credits made since the last one, each with a posted date that
    can be back-dated."""

    ST = [_s("s9", "2026-09-03", "2026-10-02", "2026-10-09"), _s("s10", "2026-10-03", "2026-11-02", "2026-11-08")]

    def test_the_first_statement_issued_after_it_was_made(self):
        c = _c("x", "2026-10-04", 70, created="2026-10-09T05:00:00+00:00")       # posted after s9's period
        self.assertEqual(AC.statement_of(c, self.ST)["id"], "s9")
        late = _c("y", "2026-10-04", 70, created="2026-10-10T05:00:00+00:00")
        self.assertEqual(AC.statement_of(late, self.ST)["id"], "s10")
        self.assertIsNone(AC.statement_of(_c("z", "2026-11-09", 70, created="2026-11-09T05:00:00+00:00"), self.ST))

    def test_the_billing_document_first(self):
        c = _c("x", "2026-10-04", 70, created="2026-10-09T05:00:00+00:00", doc="s10")
        self.assertEqual(AC.statement_of(c, self.ST)["id"], "s10")

    def test_a_credit_posted_after_the_period_sits_on_its_statement(self):
        """Posted 4 Oct, made 9 Oct, on the statement for 3 Sep – 2 Oct: September's bill, as the statement."""
        cr = [_c("x", "2026-10-04", 70, created="2026-10-09T05:00:00+00:00")]
        sep = AC.card_rows(cr, [], None, "2026-09-03", "2026-10-03", "2026-09-02T23:00:00", "2026-10-02T23:00:00",
                           LON, statements=self.ST, today="2026-12-10")
        octo = AC.card_rows(cr, [], None, "2026-10-03", "2026-11-03", "2026-10-02T23:00:00", "2026-11-03T00:00:00",
                            LON, statements=self.ST, today="2026-12-10")
        self.assertEqual(sep[0]["text"], "Credits on your statement of 9 Oct")
        self.assertEqual(octo, [])

    def _bill(self, cr, st, frm, to):
        rows = AC.card_rows(cr, [], None, frm, to, frm + "T00:00:00", to + "T00:00:00", LON, statements=st,
                            today="2026-12-10")
        return [r["text"] for r in rows if r.get("cls") == "credit"], rows

    def test_a_statement_belongs_to_the_bill_it_charges_for(self):
        """The user, 10 Dec 2026: the bill for 3 Oct – 2 Nov. Its statement's own days end on 7 Nov, in the next
        bill; placed by them, its credits were a bill late."""
        cr = [_c("x", "2026-10-14", 70, created="2026-11-08T04:00:00+00:00")]
        self.assertEqual(self.ST[1]["to_date"], "2026-11-07")
        self.assertEqual(len(self._bill(cr, self.ST, "2026-10-03", "2026-11-03")[0]), 1)
        self.assertEqual(self._bill(cr, self.ST, "2026-11-03", "2026-12-03")[1], [])

    def test_its_own_days_stand_in_where_the_charged_ones_are_not_given(self):
        """Octopus leaves them out of most statements (10 Dec 2026), so this is the usual way."""
        st = [dict(x, charged_from=None, charged_to=None) for x in self.ST]
        cr = [_c("x", "2026-10-14", 70, created="2026-11-08T04:00:00+00:00", doc="s10")]
        self.assertEqual(len(self._bill(cr, st, "2026-10-03", "2026-11-03")[0]), 1)
        self.assertEqual(self._bill(cr, st, "2026-11-03", "2026-12-03")[1], [])
        # a long one, closed late: six weeks from 4 Apr is still April's
        late = [dict(id="l", from_date="2026-04-04", to_date="2026-05-14", issued_date="2026-05-15")]
        cr = [_c("y", "2026-04-20", 70, created="2026-05-15T04:00:00+00:00", doc="l")]
        self.assertEqual(len(self._bill(cr, late, "2026-04-03", "2026-05-03")[0]), 1)

    def test_by_months_and_years_too(self):
        cr = [_c("x", "2026-10-14", 70, created="2026-11-08T04:00:00+00:00")]
        self.assertEqual(len(self._bill(cr, self.ST, "2026-10-01", "2026-11-01")[0]), 1)
        self.assertEqual(len(self._bill(cr, self.ST, "2026-01-01", "2027-01-01")[0]), 1)

    def test_an_earlier_month_billed_again_does_not_move_it(self):
        st = [dict(self.ST[1], charged_from="2026-09-03")]
        cr = [_c("x", "2026-10-14", 70, created="2026-11-08T04:00:00+00:00")]
        self.assertEqual(len(self._bill(cr, st, "2026-10-03", "2026-11-03")[0]), 1)

    def test_a_credit_older_than_every_statement_held(self):
        """Not on the oldest one, and not "not on a statement yet": by its own date."""
        cr = [_c("old", "2025-03-10", 70, created="2025-03-10T05:00:00+00:00")]
        self.assertEqual(self._bill(cr, self.ST, "2026-09-03", "2026-10-03")[1], [])
        self.assertEqual(self._bill(cr, self.ST, "2026-12-03", "2027-01-03")[1], [])
        self.assertEqual(self._bill(cr, self.ST, "2025-03-03", "2025-04-03")[1][0]["text"],
                         "Credits dated in this period")

    def test_the_day_it_was_made_is_the_local_one(self):
        """23:30 UTC in summer is the next day here: after the statement of the 9th."""
        st = [_s("a", "2026-08-03", "2026-09-02", "2026-09-09"), _s("b", "2026-09-03", "2026-10-02", "2026-10-09")]
        c = _c("x", "2026-09-06", 70, created="2026-09-09T23:30:00+00:00")
        self.assertEqual(AC.statement_of(c, st, LON)["id"], "b")

    def test_not_on_a_statement_yet_in_todays_period_only(self):
        cr = [_c("new", "2026-12-06", 70, created="2026-12-09T05:00:00+00:00")]
        now = AC.card_rows(cr, [], None, "2026-12-03", "2027-01-03", "2026-12-03T00:00:00", "2027-01-03T00:00:00",
                           LON, statements=self.ST, today="2026-12-10")
        self.assertEqual(now[0]["text"], "Not on a statement yet")
        self.assertEqual(AC.card_rows(cr, [], None, "2026-11-03", "2026-12-03", "2026-11-03T00:00:00",
                                      "2026-12-03T00:00:00", LON, statements=self.ST, today="2026-12-10"), [])

    def test_corrections_are_listed_not_counted(self):
        cr = [_c("w", "2026-09-20", 70, created="2026-10-01T05:00:00+00:00"),
              _c("r", "2026-09-21", -4000, reason="REVERSED_ACCOUNT_CHARGE", title="Electricity",
                 created="2026-10-01T05:00:00+00:00")]
        rows = AC.card_rows(cr, [], None, "2026-09-03", "2026-10-03", "2026-09-02T23:00:00", "2026-10-02T23:00:00",
                            LON, bill_total=30.0, statements=self.ST, today="2026-12-10")
        texts = [(r.get("cls"), r["text"], r.get("value")) for r in rows]
        self.assertIn(("credit-sub", "Corrections on this statement — not counted", ""), texts)
        self.assertIn(("correction", "Reversed account charge · 21 Sep", "-40.00"), texts)
        by = {r["text"]: r.get("value") for r in rows}
        self.assertEqual((by["Credits"], by["Bill after credits"]), ("£0.70", "£29.30"))

    def test_no_statement_held_places_by_posted_date_and_says_so(self):
        rows = AC.card_rows([_c("x", "2026-10-04", 70)], [], None, "2026-10-03", "2026-11-03",
                            "2026-10-02T23:00:00", "2026-11-03T00:00:00", LON, statements=[])
        self.assertEqual(rows[0]["text"], "Credits dated in this period (your statements are not read yet)")


class TheRows(unittest.TestCase):

    CR = [_c("w", "2026-12-08", 75, created="2026-12-09T05:00:00+00:00"),
          _c("g", "2026-12-04", 120, reason="CUSTOMER_SERVICE_GESTURE", title="Customer service gesture",
             note="-An invented note about a late reply that runs on for well over sixty characters in all"),
          _c("old", "2026-11-30", 90)]
    EV = [_e(9, "2026-12-06T09:00:00", 75, kwh=11.5),
          _e(10, "2026-12-01T17:00:00", typ="TURN_DOWN", points=300),
          _e(11, "2026-12-08T17:00:00", typ="TURN_DOWN", points=None, results="CALCULATING")]

    def _rows(self, total=20.0, points=None):
        # a bill period 1 Dec – 31 Dec, local; no statement held: by posted date
        return AC.card_rows(self.CR, self.EV, points, "2026-12-01", "2027-01-01",
                            "2026-12-01T00:00:00", "2027-01-01T00:00:00", LON, bill_total=total)

    def test_the_credits_paid_in_the_period(self):
        rows = self._rows()
        self.assertEqual(rows[0]["text"], "Credits dated in this period (your statements are not read yet)")
        texts = [r["text"] for r in rows if r.get("cls") == "credit"]
        self.assertEqual(texts[0], "Customer service gesture · 4 Dec — “An invented note about a late reply that "
                                   "runs on for well…”")      # the note to 60 characters, its dash gone
        self.assertEqual(texts[1], "Weekend Happy Hour · Sun 6 Dec, 09:00–10:00 · 11.5 kWh")
        self.assertEqual(len(texts), 2)                     # not November's

    def test_the_total_and_the_bill_after(self):
        by = {r["text"]: r.get("value") for r in self._rows(total=20.0)}
        self.assertEqual(by["Credits"], "£1.95")
        self.assertEqual(by["Bill after credits"], "£18.05")

    def test_the_sessions_with_their_points(self):
        rows = self._rows(points={"points": 1234, "worth_p": 154})
        oc = [r["text"] for r in rows if r.get("cls") == "octoplus"]
        self.assertEqual(oc, ["Saving Sessions in this period: 2 · 300 Octopoints, 1 to come",
                              "Octopoints held now: 1,234 (worth £1.54)"])

    def test_points_all_to_come(self):
        rows = AC.card_rows([], [_e(11, "2026-12-08T17:00:00", typ="TURN_DOWN", results="CALCULATING")], None,
                            "2026-12-01", "2027-01-01", "2026-12-01T00:00:00", "2027-01-01T00:00:00", LON)
        self.assertEqual(rows[1]["text"], "Saving Sessions in this period: 1 · Octopoints to come")

    def test_a_period_with_nothing_draws_nothing(self):
        self.assertEqual(AC.card_rows(self.CR, self.EV, {"points": 5, "worth_p": 1}, "2026-06-01", "2026-07-01",
                                      "2026-05-31T23:00:00", "2026-06-30T23:00:00", LON), [])

    def test_sessions_alone_are_headed_octoplus(self):
        rows = AC.card_rows([], self.EV, None, "2026-12-01", "2027-01-01", "2026-12-01T00:00:00",
                            "2027-01-01T00:00:00", LON)
        self.assertEqual(rows[0]["text"], "Octoplus")

    def test_titles_as_the_statement_prints_them(self):
        rows = AC.card_rows([_c("r", "2026-12-05", 5000, reason="REFERRAL_REWARD",
                                title="Credit for referring A-1234ABCD")], [], None, "2026-12-01", "2027-01-01",
                            "2026-12-01T00:00:00", "2027-01-01T00:00:00", LON)
        self.assertEqual(rows[1]["text"], "Referral reward · 5 Dec")


class TheStore(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")

    def test_round_trip_and_replace(self):
        r = dict(_c("a", "2026-10-04", 74, doc="s9"), fetched_at="2026-12-10T00:00:00")
        self.assertEqual(self.st.upsert_account_credits([r, dict(r, gross_p=75)]), 2)
        got = self.st.get_account_credits()
        self.assertEqual((len(got), got[0]["gross_p"], got[0]["billing_document_id"]), (1, 75, "s9"))
        self.assertEqual(self.st.latest_credit_posted(), "2026-10-04")
        self.st.upsert_octoplus_events([dict(_e(1, "2026-09-20T09:00:00", 71), fetched_at="x")])
        self.assertEqual(self.st.get_octoplus_events()[0]["reward_pence"], 71)
        self.st.upsert_account_statements([dict(_s("s9", "2026-09-03", "2026-10-02", "2026-10-09"), fetched_at="x")])
        self.assertEqual((self.st.get_account_statements()[0]["to_date"], self.st.latest_statement_issued()),
                         ("2026-10-08", "2026-10-09"))
        self.assertEqual(self.st.get_account_statements()[0]["charged_to"], "2026-10-02")

    def test_no_account_number_is_stored(self):
        self.st.upsert_account_credits([dict(_c("r", "2026-12-05", 5000, reason="REFERRAL_REWARD",
                                                title="Credit for referring A-1234ABCD", note="see A-1234ABCD"),
                                             fetched_at="x")])
        r = self.st._conn.execute("SELECT title, note FROM account_credits").fetchone()
        self.assertEqual(tuple(r), ("Credit for referring A-…", "see A-…"))

    def test_a_first_build_database_is_upgraded_on_open(self):
        """2026.12.7b1 stored a referral title as given, and had no billing_document_id."""
        d = tempfile.mkdtemp()
        path = os.path.join(d, "b.db")
        BlockStore(path)._conn.close()
        c = sqlite3.connect(path)
        c.execute("DROP TABLE account_credits")
        c.execute("CREATE TABLE account_credits (id TEXT PRIMARY KEY, posted_date TEXT NOT NULL, created_at TEXT, "
                  "title TEXT, reason_code TEXT, net_p INTEGER, tax_p INTEGER, gross_p INTEGER, note TEXT, "
                  "is_reversed INTEGER NOT NULL DEFAULT 0, fetched_at TEXT NOT NULL)")
        c.execute("INSERT INTO account_credits (id, posted_date, title, reason_code, gross_p, fetched_at) VALUES "
                  "('r', '2026-12-05', 'Credit for referring A-1234ABCD', 'REFERRAL_REWARD', 5000, 'x')")
        c.commit()
        c.close()
        st = BlockStore(path)
        got = st.get_account_credits()[0]
        self.assertEqual((got["title"], got["billing_document_id"]), ("Credit for referring A-…", None))

    def test_the_token_moves_with_a_credit_not_a_refetch(self):
        r = dict(_c("a", "2026-10-04", 74), fetched_at="2026-12-10T00:00:00")
        self.st.upsert_account_credits([r])
        t = self.st.credits_token()
        self.st.upsert_account_credits([dict(r, fetched_at="2026-12-11T00:00:00")])
        self.assertEqual(self.st.credits_token(), t)
        self.st.upsert_account_credits([dict(r, billing_document_id="s9")])
        t2 = self.st.credits_token()
        self.assertNotEqual(t2, t)
        self.st.upsert_account_statements([dict(_s("s9", "2026-09-03", "2026-10-02", "2026-10-09"), fetched_at="x")])
        self.assertNotEqual(self.st.credits_token(), t2)

    def test_the_billing_token_carries_it(self):
        sys.path.insert(0, os.path.join(_ROOT, "web"))
        import server                                            # noqa: E402
        before = server._blocks_data_version(self.st)
        self.st.upsert_account_credits([dict(_c("a", "2026-10-04", 74), fetched_at="x")])
        self.assertNotEqual(before, server._blocks_data_version(self.st))


class TheClient(unittest.TestCase):

    def _client(self):
        from kraken_api_client import KrakenAPIClient
        return KrakenAPIClient("sk_test", "A-0000ABC7")

    def test_credits_are_kept_by_type_across_pages(self):
        c = self._client()
        pages = [
            {"account": {"transactions": {"pageInfo": {"hasNextPage": True, "endCursor": "p1"}, "edges": [
                {"node": {"__typename": "Charge", "id": "1", "postedDate": "2026-10-01"}},
                {"node": {"__typename": "Credit", "id": "2", "postedDate": "2026-10-04", "title": "Weekend Happy Hour",
                          "reasonCode": "WEEKEND_HAPPY_HOUR", "isReversed": False, "billingDocumentIdentifier": "s9",
                          "amounts": {"netDetails": {"amountAsMinorUnits": "70"}, "taxDetails": {"amountAsMinorUnits": "4"},
                                      "grossDetails": {"amountAsMinorUnits": "74"}}}}]}}},
            {"account": {"transactions": {"pageInfo": {"hasNextPage": False}, "edges": [
                {"node": {"__typename": "Payment", "id": "3", "postedDate": "2026-10-05"}}]}}}]
        asked = []

        async def gql(q, v=None, **kw):
            asked.append(v)
            return pages[len(asked) - 1]
        with mock.patch.object(c, "_graphql", gql):
            got = asyncio.run(c.get_account_credits("2026-09-01"))
        self.assertEqual([(g["id"], g["gross_p"], g["net_p"], g["billing_document_id"]) for g in got],
                         [("2", 74, 70, "s9")])
        self.assertEqual([a["after"] for a in asked], [None, "p1"])

    def test_statements_only(self):
        c = self._client()

        async def gql(q, v=None, **kw):
            return {"account": {"bills": {"pageInfo": {"hasNextPage": False}, "edges": [
                {"node": {"id": "s9", "billType": "STATEMENT", "fromDate": "2026-09-06", "toDate": "2026-10-08",
                          "issuedDate": "2026-10-09", "consumptionStartDate": "2026-09-03",
                          "consumptionEndDate": "2026-10-02"}},
                {"node": {"id": "i1", "billType": "INVOICE", "issuedDate": "2026-10-09"}}]}}}
        with mock.patch.object(c, "_graphql", gql):
            got = asyncio.run(c.get_statements())
        self.assertEqual(got, [_s("s9", "2026-09-03", "2026-10-02", "2026-10-09")])

    def _backend(self, payload):
        """get_joined_events against a fake session: (seen, the answer or the exception raised)."""
        c, seen = self._client(), {}

        class Resp:
            status = 200

            async def json(self, content_type=None):
                return payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class Session:
            def post(self, url, json=None, headers=None):
                seen.update(url=url, headers=headers)
                return Resp()

        async def tok(**kw):
            return "abc.def"
        with mock.patch.object(c, "_get_gql_token", tok), mock.patch.object(c, "_ensure_session", lambda: Session()):
            try:
                return seen, asyncio.run(c.get_joined_events())
            except Exception as e:
                return seen, e

    def test_the_backend_with_the_token_bare(self):
        seen, got = self._backend({"data": {"savingSessions": {"account": {"joinedEvents": [
            {"eventId": 7, "eventType": "WEEKEND_HAPPY_HOUR", "startAt": "2026-12-06T09:00:00+00:00",
             "endAt": "2026-12-06T10:00:00+00:00", "rewardGivenInPence": 75, "energyUsedInKwh": 11.5}]}}}})
        self.assertEqual(seen["url"], "https://api.backend.octopus.energy/v1/graphql/")
        self.assertEqual(seen["headers"], {"Authorization": "abc.def"})
        self.assertEqual((got[0]["start_at"], got[0]["end_at"], got[0]["reward_pence"]),
                         ("2026-12-06T09:00:00", "2026-12-06T10:00:00", 75))

    def test_a_refusal_raises(self):
        from kraken_api_client import KrakenAPIError
        seen, got = self._backend({"errors": [{"message": "bad", "extensions": {"errorCode": "OE-0102"}}]})
        self.assertIsInstance(got, KrakenAPIError)
        self.assertIn("OE-0102", str(got))


T0 = 1_800_000_000.0          # an epoch: "never fetched" is 0, a day before it and more


class TheDailyFetch(unittest.TestCase):

    def setUp(self):
        self._save = (engine._store, engine._kraken_client, engine._kraken_account_number,
                      engine._kraken_account_mismatch)
        engine._store = self.st = BlockStore(":memory:")
        engine._kraken_account_number = "A-0000ABC7"
        engine._kraken_account_mismatch = None
        engine._credits_warned.clear()
        self.asked = []
        test = self

        class Client:
            base_url = suppliers.OCTOPUS_HOST
            fail = set()

            async def get_account_credits(self, frm, acct):
                test.asked.append(("credits", frm))
                if "credits" in self.fail:
                    raise RuntimeError("down")
                return [_c("a", "2026-10-04", 74)]

            async def get_statements(self, frm, acct):
                test.asked.append(("statements", frm))
                return [_s("s9", "2026-09-03", "2026-10-02", "2026-10-09")]

            async def get_joined_events(self, acct):
                test.asked.append(("events",))
                if "events" in self.fail:
                    raise RuntimeError("OE-0102")
                return [_e(1, "2026-09-20T09:00:00", 74)]

            async def get_points_balance(self, acct):
                test.asked.append(("points",))
                return {"points": 10, "worth_p": 1}
        engine._kraken_client = self.client = Client()

    def tearDown(self):
        (engine._store, engine._kraken_client, engine._kraken_account_number,
         engine._kraken_account_mismatch) = self._save

    def test_once_a_day(self):
        out = asyncio.run(engine._maybe_fetch_credits(now=T0))
        self.assertEqual(out, {"credits": 1, "events": 1})
        self.assertEqual(asyncio.run(engine._maybe_fetch_credits(now=T0 + 3600)), {})
        self.assertEqual(len(self.asked), 4)
        self.assertEqual(self.st.get_meta(engine._POINTS_KEY)["points"], 10)
        self.assertEqual(len(self.st.get_account_statements()), 1)
        asyncio.run(engine._maybe_fetch_credits(now=T0 + 24 * 3600 + 1))
        self.assertEqual(len(self.asked), 8)

    def test_from_a_month_before_the_latest_held(self):
        asyncio.run(engine._maybe_fetch_credits(now=T0))
        asyncio.run(engine._maybe_fetch_credits(now=T0 + 24 * 3600 + 1))
        self.assertIn(("credits", "2026-09-03"), self.asked[4:])
        self.assertIn(("statements", "2026-09-03"), self.asked[:4])   # the first: from before the first credit
        self.assertIn(("statements", "2026-09-08"), self.asked[4:])   # then a month before the latest held

    def test_an_update_that_asks_for_more_asks_at_once_and_in_full(self):
        """2026.12.7b2 waited out the day 7b1 had used: no statements, and credits in the wrong bill."""
        self.st.set_meta(engine._CREDITS_FETCHED_KEY, T0)                 # as 7b1 left it, an hour ago
        self.st.upsert_account_credits([dict(_c("a", "2026-10-04", 74), fetched_at="x"),
                                        dict(_c("0", "2024-09-10", 50), fetched_at="x")])
        with mock.patch.object(engine, "_first_agreement_start", lambda *_a: "2023-06-01T00:00:00"):
            asyncio.run(engine._maybe_fetch_credits(now=T0 + 3600))
        self.assertIn(("credits", "2023-06-01"), self.asked)              # so each has its statement's id
        self.assertIn(("statements", "2024-08-10"), self.asked)           # so the first credit has one
        n = len(self.asked)
        asyncio.run(engine._maybe_fetch_credits(now=T0 + 7200))
        self.assertEqual(len(self.asked), n)                              # once

    def test_edf_is_asked_its_credits_and_not_octopuss_events(self):
        self.client.base_url = suppliers.EDF_HOST
        self.assertEqual(asyncio.run(engine._maybe_fetch_credits(now=T0)), {"credits": 1, "events": 0})
        self.assertEqual([a[0] for a in self.asked], ["credits", "statements"])
        self.assertEqual(len(self.st.get_account_statements()), 1)
        self.assertIsNone(self.st.get_meta(engine._POINTS_KEY))

    def test_a_failure_keeps_what_is_held_and_warns_once(self):
        asyncio.run(engine._maybe_fetch_credits(now=T0))
        self.client.fail = {"events"}
        with self.assertLogs("engine", level="WARNING") as lg:
            asyncio.run(engine._maybe_fetch_credits(now=T0 + 24 * 3600 + 1))
            asyncio.run(engine._maybe_fetch_credits(now=T0 + 48 * 3600 + 2))
            engine.logger.warning("end")
        self.assertEqual(sum("events not read" in m for m in lg.output), 1)
        self.assertEqual(len(self.st.get_octoplus_events()), 1)

    def test_the_poll_asks_after_the_agreements(self):
        import inspect
        src = inspect.getsource(engine)
        i = src.index("            await _maybe_rediscover()\n")
        self.assertIn("await _maybe_fetch_credits()", src[i:i + 200])


class TheBill(unittest.TestCase):

    def test_the_billing_view_places_by_statement(self):
        import billing_view
        from datetime import datetime
        st = BlockStore(":memory:")
        st.upsert_account_credits([dict(_c("w", "2026-12-04", 75, created="2026-12-08T05:00:00+00:00"),
                                        fetched_at="x")])
        st.upsert_account_statements([dict(_s("s11", "2026-11-03", "2026-12-02", "2026-12-08"), fetched_at="x")])
        rows = billing_view.credit_rows(st, LON, datetime(2026, 11, 3), datetime(2026, 12, 3),
                                        "2026-11-03T00:00:00", "2026-12-03T00:00:00", "£",
                                        {"total_cost": 10.0, "bill_method": None})
        self.assertEqual(rows[0]["text"], "Credits on your statement of 8 Dec")
        self.assertEqual(rows[-1]["value"], "£9.25")

    def test_nothing_held_adds_nothing(self):
        import billing_view
        from datetime import datetime
        self.assertEqual(billing_view.credit_rows(BlockStore(":memory:"), LON, datetime(2026, 12, 1),
                                                  datetime(2027, 1, 1), "a", "b", "£", {}), [])


class TheSupportFile(unittest.TestCase):

    def test_a_note_is_dropped(self):
        import support_file
        d = tempfile.mkdtemp()
        src, dst = os.path.join(d, "a.db"), os.path.join(d, "b.db")
        st = BlockStore(src)
        st.upsert_account_credits([dict(_c("g", "2026-02-04", 120, note="free text"), fetched_at="x")])
        st._conn.close()
        support_file.cut(src, dst)
        r = sqlite3.connect(dst).execute("SELECT note, gross_p FROM account_credits").fetchone()
        self.assertEqual(r, (None, 120))


class TheSuppliers(unittest.TestCase):

    def test_credits_for_both_events_for_octopus(self):
        self.assertTrue(suppliers.offers("octopus", "account_credits"))
        self.assertTrue(suppliers.offers("octopus", "octoplus_events"))
        self.assertTrue(suppliers.offers("edf", "account_credits"))
        self.assertFalse(suppliers.offers("edf", "octoplus_events"))
        self.assertFalse(suppliers.offers(None, "account_credits"))


if __name__ == "__main__":
    unittest.main()
