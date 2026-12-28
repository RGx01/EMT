"""
EDF's credits on the bill (the account credits design §7a, 26 Dec 2026): read as one EDF account's answer showed
them — each names its statement, and no statement says which days it charges for. Every figure here is invented.
Discriminating: every test here fails on the parent, which leaves EDF's credits out.
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import account_credits                              # noqa: E402
import billing_view                                 # noqa: E402
import engine                                       # noqa: E402
import suppliers                                    # noqa: E402
from block_store import BlockStore                  # noqa: E402
from kraken_api_client import KrakenAPIClient       # noqa: E402

ACCOUNT = "A-0000ABC7"


def credit(i, day, title, reason, gross, *, note="", doc="S1", reversed_=False):
    m = lambda v: {"amountAsMinorUnits": v}                                          # noqa: E731
    return {"node": {"__typename": "Credit", "id": i, "postedDate": day, "createdAt": day + "T06:00:00+00:00",
                     "title": title, "note": note, "reasonCode": reason, "isReversed": reversed_,
                     "billingDocumentIdentifier": doc,
                     "amounts": {"netDetails": m(gross), "taxDetails": m(0), "grossDetails": m(gross)}}}


def statement(i, frm, to, issued):
    return {"node": {"id": i, "billType": "STATEMENT", "fromDate": frm, "toDate": to, "issuedDate": issued,
                     "consumptionStartDate": None, "consumptionEndDate": None}}


NODES = [
    credit(1, "2026-11-04", "Power perks free electricity", "POWER_PERKS_FREE_ELECTRICITY", 210),
    credit(2, "2026-11-05", "Smart charging saving", "SMART_CHARGING_SAVING", 500, note="Smart charging October"),
    credit(3, "2026-11-05", "Referred account referral reward", "REFERRED_ACCOUNT_REFERRAL_REWARD", 1000,
           note="Joined with A-0000DEF8"),
    credit(4, "2026-12-05", "Smart charging saving", "SMART_CHARGING_SAVING", 500, doc="S2",
           note="SMART_CHARGING_SAVINGSNOVEMBER26"),
    credit(5, "2026-11-05", "Electricity charge reversed", "SOMETHING_OF_EDFS", -4000, reversed_=True),
    {"node": {"__typename": "Charge", "id": 90, "title": "Electricity"}},
]
STATEMENTS = [statement("S1", "2026-10-07", "2026-11-06", "2026-11-07"),
              statement("S2", "2026-11-07", "2026-12-06", "2026-12-07")]


class OnTheBill(unittest.TestCase):
    """EMT's own client signed in as EDF, only its network replaced, through to the bill card's rows."""

    def setUp(self):
        saved = {n: getattr(engine, n) for n in ("_store", "_kraken_client", "_kraken_account_number",
                                                 "_kraken_account_mismatch")}
        self.addCleanup(lambda: [setattr(engine, n, v) for n, v in saved.items()])
        self.st = engine._store = BlockStore(":memory:")
        engine._kraken_account_number, engine._kraken_account_mismatch = ACCOUNT, None
        self.asked = []

        async def graphql(q, v=None, **_kw):
            kind = "bills" if "bills(" in q else "transactions"
            self.asked.append(kind)
            return {"account": {kind: {"pageInfo": {"hasNextPage": False},
                                       "edges": NODES if kind == "transactions" else STATEMENTS}}}
        c = KrakenAPIClient(account_number=ACCOUNT, email="someone@example.com", password="not-a-real-password",
                            base_url=suppliers.EDF_HOST)
        c._graphql = graphql
        c.get_joined_events = c.get_points_balance = mock.AsyncMock(side_effect=AssertionError("Octopus's alone"))
        engine._kraken_client = c
        with mock.patch.object(engine, "_read_config_version", lambda: "2026.12.16"):
            self.out = asyncio.run(engine._maybe_fetch_credits(now=1_797_000_000.0))

    def rows(self, m1, m2):
        a, b = datetime(2026, m1, 7), datetime(2026, m2, 7)
        return billing_view.credit_rows(self.st, ZoneInfo("Europe/London"), a, b, a.isoformat(), b.isoformat(), "£",
                                        {"total_cost": 60.0, "bill_method": None})

    def test_a_release_reads_and_stores_them(self):
        self.assertEqual(self.out, {"credits": 5, "events": 0})
        self.assertEqual(self.asked, ["transactions", "bills"])

    def test_each_is_on_its_own_statements_bill(self):
        rows = self.rows(10, 11)
        said = [(r["text"], r.get("value")) for r in rows]
        self.assertEqual(rows[0]["text"], "Credits on your statement of 7 Nov")
        self.assertIn(("Power perks free electricity · 4 Nov", "2.10"), said)
        self.assertIn(("Credits", "£17.10"), said)
        self.assertIn(("Bill after credits", "£42.90"), said)
        later = self.rows(11, 12)
        self.assertEqual(later[0]["text"], "Credits on your statement of 7 Dec")
        self.assertEqual(later[-1]["value"], "£55.00")

    def test_a_note_that_is_a_code_is_left_out(self):
        # 28 Dec 2026, an EDF bill: 'Smart charging saving · 6 Dec — "SMART_CHARGING_SAVINGSDECEMBER26"'
        self.assertIn(("Smart charging saving · 5 Dec", "5.00"),
                      [(r["text"], r.get("value")) for r in self.rows(11, 12)])

    def test_a_note_in_words_still_shows(self):
        """GUARD: passes before the fix too."""
        self.assertIn("Smart charging saving · 5 Nov — “Smart charging October”", [r["text"] for r in self.rows(10, 11)])
        c = {"title": "Goodwill", "posted_date": "2026-11-05"}
        for note in ("GOODWILL", "SORRY FOR THE DELAY", "Ref AB_12 agreed"):
            self.assertIn(note, account_credits._credit_text(dict(c, note=note), None, None))

    def test_a_reversed_one_is_listed_not_counted(self):
        corr = [r for r in self.rows(10, 11) if r.get("cls") == "correction"]
        self.assertEqual([r["value"] for r in corr], ["-40.00"])

    def test_another_customers_account_number_is_never_stored(self):
        held = self.st.get_account_credits()
        self.assertTrue(any("Joined with" in (c.get("note") or "") for c in held))
        self.assertNotIn("A-0000DEF8", str(held))


if __name__ == "__main__":
    unittest.main()
