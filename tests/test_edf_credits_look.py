"""
What an EDF account's credits look like, on a beta (the account credits design §7a, 24 Dec 2026, the user:
"if they login as an edf user we could output to the logs and a support file could show us all we need to know").

EMT leaves EDF's credits off the bill until one account's answer has been seen. A beta asks for them once a day
and says, in the log and the support file, what they are called and how many there are — nothing personal, no
amount, nothing stored as a credit and nothing on the bill. Every name and figure here is invented.
Discriminating: every test here fails on the parent, but those labelled GUARD.
"""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import account_credits as AC                        # noqa: E402
import engine                                       # noqa: E402
import suppliers                                    # noqa: E402
from block_store import BlockStore                  # noqa: E402
from kraken_api_client import KrakenAPIClient       # noqa: E402

T0, DAY = 1_790_000_000.0, 24 * 3600
ACCOUNT, EMAIL = "A-0000ABC7", "someone@example.com"


def node(i, title, reason, gross, *, note="", doc="S1", reversed_=False):
    m = lambda v: {"amountAsMinorUnits": v}                                          # noqa: E731
    return {"node": {"__typename": "Credit", "id": i, "postedDate": "2026-12-04", "createdAt": None, "title": title,
                     "note": note, "reasonCode": reason, "isReversed": reversed_, "billingDocumentIdentifier": doc,
                     "amounts": {"netDetails": m(gross), "taxDetails": m(0), "grossDetails": m(gross)}}}


NODES = [
    node(1, "Power Perks Free Electricity", "PERKS", 7313),
    node(2, "Power Perks Free Electricity", "PERKS", 7313, doc=None),
    node(3, "Referral of A-0000DEF8 (2600000000001, pat@example.com)", "REFERRAL", 5151, note="rang Pat Example"),
    node(4, "Reversed account charge", "REVERSED_ACCOUNT_CHARGE", 9292),
    node(5, "Correction", "OTHER", -6464, reversed_=True),
    {"node": {"__typename": "Charge", "id": 90, "title": "Electricity"}},
]


class Look(unittest.TestCase):
    """EMT's own client signed in as EDF, only its network replaced, so the queries and their reading are real."""

    def setUp(self):
        self._save = (engine._store, engine._kraken_client, engine._kraken_account_number,
                      engine._kraken_account_mismatch)
        self.st = engine._store = BlockStore(":memory:")
        engine._kraken_account_number, engine._kraken_account_mismatch = ACCOUNT, None
        self.asked, self.nodes, self.broken = [], list(NODES), set()
        self.version = "2026.12.16-b3"
        p = mock.patch.object(engine, "_read_config_version", lambda: self.version)
        p.start(); self.addCleanup(p.stop)
        self.sign_in(suppliers.EDF_HOST)

    def tearDown(self):
        (engine._store, engine._kraken_client, engine._kraken_account_number,
         engine._kraken_account_mismatch) = self._save

    def sign_in(self, host):
        async def graphql(q, v=None, **_kw):
            kind = "bills" if "bills(" in q else "transactions"
            self.asked.append(kind)
            if kind in self.broken:
                raise RuntimeError("No access to %s for %s" % (ACCOUNT, EMAIL))
            nodes = self.nodes if kind == "transactions" else [
                {"node": {"id": "S1", "billType": "STATEMENT", "fromDate": "2026-11-05", "toDate": "2026-12-05",
                          "issuedDate": "2026-12-06", "consumptionStartDate": None, "consumptionEndDate": None}}]
            return {"account": {kind: {"pageInfo": {"hasNextPage": False}, "edges": nodes}}}
        c = KrakenAPIClient(account_number=ACCOUNT, email=EMAIL, password="not-a-real-password", base_url=host)
        c._graphql = graphql
        engine._kraken_client = c

    def run_at(self, now):
        """The log lines of one poll's pass."""
        with self.assertLogs("engine", level="INFO") as lg:
            engine.logger.info("start")
            asyncio.run(engine._maybe_fetch_credits(now=now))
        return [m for m in lg.output if "supplier credits" in m]

    def test_the_log_says_what_they_are_called(self):
        log = "\n".join(self.run_at(T0))
        self.assertIn("transactions 6 (6 distinct): Charge 1, Credit 5", log)
        self.assertIn("2 x 'Power Perks Free Electricity', reason PERKS: counted 2, corrections 0", log)
        self.assertIn("naming a statement 1 (held: 1)", log)
        self.assertRegex(log, "reason REVERSED_ACCOUNT_CHARGE: counted 0, corrections 1")
        self.assertRegex(log, "reason OTHER: counted 0, corrections 1, negative 1")
        self.assertIn("statements 1, saying which days they charge for 0", log)

    def test_nothing_personal_and_no_amount(self):
        said = "\n".join(self.run_at(T0)) + json.dumps(self.st.get_meta(engine._CREDITS_LOOK_KEY))
        self.assertIn("reason REFERRAL", said)
        for x in (ACCOUNT, EMAIL, "A-0000DEF8", "2600000000001", "pat@example.com", "Pat Example", "2026-12-04",
                  "7313", "5151", "9292", "6464", "73.13", "51.51", "92.92", "64.64", "£"):
            self.assertNotIn(x, said)

    def test_nothing_reaches_the_bill(self):
        self.run_at(T0)
        self.assertEqual(self.asked, ["transactions", "bills"])
        self.assertEqual(self.st.get_account_credits(), [])
        self.assertEqual(self.st.get_account_statements(), [])

    def test_once_a_day_and_said_again_only_when_it_changes(self):
        self.run_at(T0)
        self.assertEqual(self.run_at(T0 + 3600), [])
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(self.run_at(T0 + DAY + 1), [])
        self.assertEqual(len(self.asked), 4)
        self.nodes.append(node(6, "Weekend Saver", "SAVER", 100))
        self.assertIn("Weekend Saver", "\n".join(self.run_at(T0 + 2 * DAY + 2)))

    def test_a_refusal_is_said_and_does_not_hide_the_other(self):
        self.broken = {"transactions"}
        log = "\n".join(self.run_at(T0))
        self.assertIn("credits not read: RuntimeError", log)
        self.assertIn("statements 1", log)
        self.assertNotIn(ACCOUNT, log)
        self.assertNotIn(EMAIL, log)
        self.run_at(T0 + 3600)
        self.assertEqual(len(self.asked), 2)                    # not tried again within the day

    def test_a_later_refusal_keeps_the_earlier_answer(self):
        self.run_at(T0)
        self.broken = {"transactions", "bills"}
        self.assertEqual(len(self.run_at(T0 + DAY + 1)), 2)     # the two refusals, once
        self.assertEqual(self.run_at(T0 + 2 * DAY + 2), [])
        look = self.st.get_meta(engine._CREDITS_LOOK_KEY)
        self.assertIn("Power Perks Free Electricity", "\n".join(look["lines"]))
        self.assertEqual(len(look["not_read"]), 2)

    def test_the_support_file_carries_it(self):
        self.run_at(T0)
        from web import server
        with mock.patch.object(server, "_supervisor_info", lambda: {}):
            look = server._support_summary(self.st)["supplier_credits_look"]
        self.assertEqual(look["supplier"], "edf")
        self.assertIn("Power Perks Free Electricity", "\n".join(look["lines"]))

    def test_a_release_asks_nothing(self):                                           # GUARD
        self.version = "2026.12.16"
        self.assertEqual(self.run_at(T0), [])
        self.assertEqual(self.asked, [])

    def test_octopus_is_not_looked_at(self):                                         # GUARD
        self.sign_in(suppliers.OCTOPUS_HOST)
        self.assertEqual(self.run_at(T0), [])
        self.assertEqual(len(self.st.get_account_credits()), 5)


class Masked(unittest.TestCase):
    def test_masks_and_leaves_a_year(self):
        self.assertEqual(AC.masked("Referral A-0000ABC7, call 07700 900123"), "Referral A-…, call <number>")
        self.assertEqual(AC.masked("Christmas 2026 Free Electricity"), "Christmas 2026 Free Electricity")


if __name__ == "__main__":
    unittest.main()
