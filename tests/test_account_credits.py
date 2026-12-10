"""
The account's credits and Octoplus events on the bill (docs/design/EMT-v5_account_credits_design.md,
10 Dec 2026, the user: "I'd like to see the credits on billing charts summary in the period for which they
were paid along with the dates of the weekends the credits were for").

- Each credit sits in the bill period it was paid in (`posted_date`, local); a Weekend Happy Hour credit
  names its hour, matched to the joined event with the same reward, oldest first; never guessed.
- Re-bill entries (REVERSED_ACCOUNT_CHARGE, a negative or reversed credit) are left out.
- Saving Sessions and Power Ups in the period are shown with their Octopoints, not netted.
- Fetched once a day where the supplier offers it (Octopus; EDF asked nothing); a failure keeps what is held.
- The joined events come from Octopus's app backend with the Kraken token sent bare.
- A support file drops a credit's note; the Billing tab's change token moves with a credit, not a re-fetch.

Figures are invented. Discriminating: every test here fails on the parent (none of it exists there).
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
       reversed_=False):
    return {"id": id_, "posted_date": posted, "created_at": created or posted + "T03:00:00+00:00",
            "title": title, "reason_code": reason, "net_p": gross, "tax_p": 0, "gross_p": gross, "note": note,
            "is_reversed": reversed_}


def _e(id_, start, pence=None, typ="WEEKEND_HAPPY_HOUR", points=None, kwh=10.0, results="SUCCESS"):
    h = int(start[11:13])
    return {"event_id": id_, "event_type": typ, "start_at": start, "end_at": start[:11] + "%02d:00:00" % (h + 1),
            "event_status": "DONE", "results_status": results, "reward_pence": pence, "reward_points": points,
            "energy_kwh": kwh}


class TheMatch(unittest.TestCase):

    def test_each_credit_takes_its_own_hour(self):
        """Two hours one Sunday, paid together a week later in either order: each to its own reward."""
        ev = [_e(1, "2026-09-27T10:00:00", 61), _e(2, "2026-09-27T11:00:00", 64), _e(3, "2026-10-04T10:00:00", 62)]
        cr = [_c("a", "2026-10-04", 64, created="2026-10-08T13:33:00+00:00"),
              _c("b", "2026-10-04", 61, created="2026-10-08T13:33:00+00:00"),
              _c("c", "2026-10-14", 62, created="2026-11-07T04:02:00+00:00")]
        m = AC.match_happy_hours(cr, ev)
        self.assertEqual({k: v["event_id"] for k, v in m.items()}, {"a": 2, "b": 1, "c": 3})

    def test_the_oldest_unpaid_hour_first(self):
        """The same reward twice: the earlier credit pays the earlier hour."""
        ev = [_e(1, "2026-09-13T10:00:00", 60), _e(2, "2026-09-20T10:00:00", 60)]
        cr = [_c("late", "2026-09-29", 60, created="2026-10-08T13:00:00+00:00"),
              _c("early", "2026-09-24", 60, created="2026-09-25T13:00:00+00:00")]
        m = AC.match_happy_hours(cr, ev)
        self.assertEqual((m["early"]["event_id"], m["late"]["event_id"]), (1, 2))

    def test_never_an_hour_after_the_credit_was_made(self):
        ev = [_e(1, "2026-10-11T10:00:00", 68)]
        self.assertEqual(AC.match_happy_hours([_c("x", "2026-10-04", 68, created="2026-10-08T00:00:00+00:00")], ev), {})

    def test_no_match_is_said_not_guessed(self):
        tz = LON
        rows = AC.card_rows([_c("x", "2026-10-04", 70)], [], None, "2026-10-01", "2026-11-01",
                            "2026-09-30T23:00:00", "2026-10-31T23:59:00", tz)
        self.assertIn("Weekend Happy Hour · paid 4 Oct · hour not found", rows[1]["text"])


class TheRows(unittest.TestCase):

    CR = [_c("w", "2026-12-02", 65, created="2026-12-03T23:36:00+00:00"),
          _c("g", "2026-12-04", 100, reason="CUSTOMER_SERVICE_GESTURE", title="Customer service gesture",
             note="-Customer charged at peak rate for 30 min period between 23:00-23:30"),
          _c("r", "2026-12-05", -5697, reason="REVERSED_ACCOUNT_CHARGE", title="Electricity"),
          _c("old", "2026-11-30", 55)]
    EV = [_e(9, "2026-11-29T12:00:00", 65, kwh=12.38),
          _e(10, "2026-12-01T17:00:00", typ="TURN_DOWN", points=232),
          _e(11, "2026-12-08T17:00:00", typ="TURN_DOWN", points=None, results="CALCULATING")]

    def _rows(self, total=20.0, points=None):
        # a bill period 1 Dec – 31 Dec, local
        return AC.card_rows(self.CR, self.EV, points, "2026-12-01", "2027-01-01",
                            "2026-12-01T00:00:00", "2027-01-01T00:00:00", LON, bill_total=total)

    def test_the_credits_paid_in_the_period(self):
        rows = self._rows()
        self.assertEqual(rows[0]["text"], "Credits paid in this period")
        texts = [r["text"] for r in rows if r.get("cls") == "credit"]
        self.assertEqual(texts[0], "Weekend Happy Hour · Sun 29 Nov, 12:00–13:00 · 12.4 kWh")
        self.assertEqual(texts[1], "Customer service gesture · 4 Dec — “Customer charged at peak rate for 30 min "
                                   "period between 23:…”")      # the note to 60 characters, its dash gone
        self.assertEqual(len(texts), 2)                     # not the re-bill entry, not November's

    def test_the_total_and_the_bill_after(self):
        rows = self._rows(total=20.0)
        by = {r["text"]: r.get("value") for r in rows}
        self.assertEqual(by["Credits"], "£1.65")
        self.assertEqual(by["Bill after credits"], "£18.35")

    def test_the_sessions_with_their_points(self):
        rows = self._rows(points={"points": 11532, "worth_p": 1441})
        oc = [r["text"] for r in rows if r.get("cls") == "octoplus"]
        self.assertEqual(oc, ["Saving Sessions in this period: 2 · 232 Octopoints, 1 to come",
                              "Octopoints held now: 11,532 (worth £14.41)"])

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

    def test_paid_by_its_local_date(self):
        """A credit posted 1 Oct is October's, whatever the UTC span."""
        rows = AC.card_rows([_c("x", "2026-10-01", 50)], [], None, "2026-10-01", "2026-11-01",
                            "2026-09-30T23:00:00", "2026-11-01T00:00:00", LON)
        self.assertEqual(len([r for r in rows if r.get("cls") == "credit"]), 1)


class TheStore(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")

    def test_round_trip_and_replace(self):
        r = dict(_c("a", "2026-10-04", 64), fetched_at="2026-12-10T00:00:00")
        self.assertEqual(self.st.upsert_account_credits([r, dict(r, gross_p=65)]), 2)
        got = self.st.get_account_credits()
        self.assertEqual((len(got), got[0]["gross_p"]), (1, 65))
        self.assertEqual(self.st.latest_credit_posted(), "2026-10-04")
        self.st.upsert_octoplus_events([dict(_e(1, "2026-09-27T10:00:00", 61), fetched_at="x")])
        self.assertEqual(self.st.get_octoplus_events()[0]["reward_pence"], 61)

    def test_the_token_moves_with_a_credit_not_a_refetch(self):
        r = dict(_c("a", "2026-10-04", 64), fetched_at="2026-12-10T00:00:00")
        self.st.upsert_account_credits([r])
        t = self.st.credits_token()
        self.st.upsert_account_credits([dict(r, fetched_at="2026-12-11T00:00:00")])
        self.assertEqual(self.st.credits_token(), t)
        self.st.upsert_account_credits([dict(r, id="b")])
        self.assertNotEqual(self.st.credits_token(), t)

    def test_the_billing_token_carries_it(self):
        sys.path.insert(0, os.path.join(_ROOT, "web"))
        import server                                            # noqa: E402
        before = server._blocks_data_version(self.st)
        self.st.upsert_account_credits([dict(_c("a", "2026-10-04", 64), fetched_at="x")])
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
                          "reasonCode": "WEEKEND_HAPPY_HOUR", "isReversed": False,
                          "amounts": {"netDetails": {"amountAsMinorUnits": "61"}, "taxDetails": {"amountAsMinorUnits": "3"},
                                      "grossDetails": {"amountAsMinorUnits": "64"}}}}]}}},
            {"account": {"transactions": {"pageInfo": {"hasNextPage": False}, "edges": [
                {"node": {"__typename": "Payment", "id": "3", "postedDate": "2026-10-05"}}]}}}]
        asked = []

        async def gql(q, v=None, **kw):
            asked.append(v)
            return pages[len(asked) - 1]
        with mock.patch.object(c, "_graphql", gql):
            got = asyncio.run(c.get_account_credits("2026-09-01"))
        self.assertEqual([(g["id"], g["gross_p"], g["net_p"]) for g in got], [("2", 64, 61)])
        self.assertEqual([a["after"] for a in asked], [None, "p1"])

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
            {"eventId": 7, "eventType": "WEEKEND_HAPPY_HOUR", "startAt": "2026-11-29T12:00:00+00:00",
             "endAt": "2026-11-29T13:00:00+00:00", "rewardGivenInPence": 65, "energyUsedInKwh": 12.38}]}}}})
        self.assertEqual(seen["url"], "https://api.backend.octopus.energy/v1/graphql/")
        self.assertEqual(seen["headers"], {"Authorization": "abc.def"})
        self.assertEqual((got[0]["start_at"], got[0]["end_at"], got[0]["reward_pence"]),
                         ("2026-11-29T12:00:00", "2026-11-29T13:00:00", 65))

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
                return [_c("a", "2026-10-04", 64)]

            async def get_joined_events(self, acct):
                test.asked.append(("events",))
                if "events" in self.fail:
                    raise RuntimeError("OE-0102")
                return [_e(1, "2026-09-27T10:00:00", 64)]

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
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(self.st.get_meta(engine._POINTS_KEY)["points"], 10)
        asyncio.run(engine._maybe_fetch_credits(now=T0 + 24 * 3600 + 1))
        self.assertEqual(len(self.asked), 6)

    def test_from_a_month_before_the_latest_held(self):
        asyncio.run(engine._maybe_fetch_credits(now=T0))
        asyncio.run(engine._maybe_fetch_credits(now=T0 + 24 * 3600 + 1))
        self.assertEqual(self.asked[3], ("credits", "2026-09-03"))

    def test_edf_is_asked_nothing(self):
        self.client.base_url = suppliers.EDF_HOST
        self.assertEqual(asyncio.run(engine._maybe_fetch_credits(now=T0)), {})
        self.assertEqual(self.asked, [])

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

    def test_the_billing_view_adds_the_rows(self):
        import billing_view
        st = BlockStore(":memory:")
        st.upsert_account_credits([dict(_c("w", "2026-12-02", 65), fetched_at="x")])
        from datetime import datetime
        rows = billing_view.credit_rows(st, LON, datetime(2026, 12, 1), datetime(2027, 1, 1),
                                        "2026-12-01T00:00:00", "2027-01-01T00:00:00", "£",
                                        {"total_cost": 10.0, "bill_method": None})
        self.assertEqual([r["text"] for r in rows][-1], "Bill after credits")
        self.assertEqual(rows[-1]["value"], "£9.35")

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
        st.upsert_account_credits([dict(_c("g", "2026-02-04", 100, note="free text"), fetched_at="x")])
        st._conn.close()
        support_file.cut(src, dst)
        r = sqlite3.connect(dst).execute("SELECT note, gross_p FROM account_credits").fetchone()
        self.assertEqual(r, (None, 100))


class TheSuppliers(unittest.TestCase):

    def test_octopus_on_edf_off(self):
        self.assertTrue(suppliers.offers("octopus", "account_credits"))
        self.assertTrue(suppliers.offers("octopus", "octoplus_events"))
        self.assertFalse(suppliers.offers("edf", "account_credits"))
        self.assertFalse(suppliers.offers("edf", "octoplus_events"))
        self.assertFalse(suppliers.offers(None, "account_credits"))


if __name__ == "__main__":
    unittest.main()
