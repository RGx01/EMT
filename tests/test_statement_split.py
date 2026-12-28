"""The bill's EV and Home lines appear only where the supplier's statement has them (27 Dec 2026).

An EDF tester: the total was right, but the bill split each rate into EV and Home, which EDF's
statement doesn't. Only IOG-SMB's does. The split came from the dispatch-made `ev` segments, on any
Intelligent tariff. Figures here are made up.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from block_store import BlockStore                    # noqa: E402
from store_types import ReadStore                     # noqa: E402
import bill_card                                      # noqa: E402
import billing_view                                   # noqa: E402

TZ, ACC = "Europe/London", "A-0000ABC7"
SMB = "E-1R-IOG-SMB-FIX-12M-26-03-17-A"
INTELLI = "E-1R-INTELLI-VAR-22-10-14-A"
EDF = "E-1R-EDF_EV_FIX_GOELEC_18M_HH-N"
START, END = "2026-09-10T00:00:00", "2026-09-10T02:00:00"
SLOTS = ["2026-09-10T00:00:00", "2026-09-10T00:30:00", "2026-09-10T01:00:00", "2026-09-10T01:30:00"]
MOVE = SLOTS[2]
OFF, PEAK = 0.07, 0.30


def _card(agreements, bill_split=(), exc=True, rates=(OFF, OFF, OFF, PEAK)):
    """The summary and card of four half-hours, 3 kWh each, 2 of it the car's."""
    path = os.path.join(tempfile.mkdtemp(), "blocks.db")
    st = BlockStore(path)
    c = st._conn
    c.execute("PRAGMA foreign_keys=OFF")
    c.execute("INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
              "VALUES (1, '2026-01-01T00:00:00', 5, 30, ?)", (TZ,))
    c.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter) VALUES (1, 'electricity_main', 0)")
    for bs, r in zip(SLOTS, rates):
        c.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, imp_rate, "
                  "imp_cost, imp_cost_exc, standing_charge) VALUES (?,?,'electricity_main',1,3,?,?,?,0.5)",
                  (bs, bs, r, 3 * r, 3 * r / 1.05 if exc else None))
        for seq, (k, who) in enumerate(((2.0, "ev"), (1.0, "house"))):
            c.execute("INSERT INTO block_segments (block_start, meter_id, channel, seq, kwh, inc_rate, exc_rate, "
                      "band, attribution) VALUES (?,'electricity_main','import',?,?,?,?,'off_peak',?)",
                      (bs, seq, k, r, r / 1.05 if exc else None, who))
    for bs in bill_split:
        c.execute("INSERT INTO measured_cost (slot_start, mpan, direction, home_kwh, ev_kwh, fetched_at) "
                  "VALUES (?, '2600000000001', 'CONSUMPTION', 1, 2, '2026-09-12')", (bs,))
    for code, vf, vt in agreements:
        c.execute("INSERT INTO tariff_agreements (account, mpan, direction, tariff_code, product_code, valid_from, "
                  "valid_to, fetched_at) VALUES (?, '2600000000001', 'import', ?, '', ?, ?, '2026-09-12')",
                  (ACC, code, vf, vt))
    c.commit()
    st.set_kraken_state("kraken_account_number", ACC)
    cfg = st.config_from_db(1)
    st.close()
    st = ReadStore(path)                 # what the web pages read through
    try:
        sm, _ctx, _b = billing_view.period_summary_raw(st, cfg, TZ, START, END)
    finally:
        st.close()
    # the import section's rows only: the breakdown by meter repeats the kWh below it
    rows = bill_card.card(sm)["rows"]
    first = next(i for i, r in enumerate(rows) if r.get("text") == "Import — total grid")
    out = []
    for r in rows[first:]:
        if r["type"] in ("total", "total_exc"):
            break
        if r["type"] in ("rate", "split"):
            out.append((r.get("label", ""), r["kwh"]))
    return out, bill_card.bill_total(sm)


PLAIN = [("", "9.000"), ("", "3.000")]
SPLIT = [("EV", "6.000"), ("Home", "3.000"), ("EV", "2.000"), ("Home", "1.000")]
SINCE = "2026-01-01T00:00:00"


class WhereTheStatementSplits(unittest.TestCase):

    def test_edf_and_the_older_intelligent_have_a_line_per_rate(self):
        for code in (EDF, INTELLI):
            for exc in (True, False):
                self.assertEqual(_card([(code, SINCE, None)], exc=exc)[0], PLAIN, (code, exc))

    def test_GUARD_iog_smb_keeps_its_ev_and_home_lines(self):
        for exc in (True, False):
            self.assertEqual(_card([(SMB, SINCE, None)], exc=exc)[0], SPLIT, exc)

    def test_a_move_to_iog_smb_splits_only_its_half_hours(self):
        got = _card([(INTELLI, SINCE, MOVE), (SMB, MOVE, None)])[0]
        self.assertEqual(got, [("", "6.000"), ("EV", "2.000"), ("Home", "1.000"), ("EV", "2.000"), ("Home", "1.000")])

    def test_an_earlier_suppliers_iog_smb_is_known_by_its_split(self):
        """Octopus IOG-SMB, then EDF: only EDF's agreement is held. The first bill's split starts it,
        so a half-hour after it the breakdown is missing for stays split; EDF's own are not."""
        got = _card([(EDF, MOVE, None)], bill_split=SLOTS[:1])[0]
        self.assertEqual(got, [("", "3.000"), ("", "3.000"), ("EV", "4.000"), ("Home", "2.000")])

    def test_no_agreement_and_no_suppliers_split(self):
        self.assertEqual(_card([])[0], PLAIN)

    def test_a_zero_length_agreement_covers_nothing(self):
        self.assertEqual(_card([(SMB, SINCE, SINCE), (EDF, SINCE, None)])[0], PLAIN)

    def test_many_rates_before_the_move_are_one_average_row(self):
        s = {"ev_by_rate": {OFF: {"kwh": 2.0, "cost": 0.14}}, "home_by_rate": {},
             "unsplit_by_rate": {0.10 + i / 100: {"kwh": 1.0, "cost": 0.10 + i / 100} for i in range(8)}}
        rows = bill_card.split_rows(s)
        self.assertEqual([(r["label"], r["kwh"], r["note"]) for r in rows],
                         [("", "8.000", {"avg": 8}), ("EV", "2.000", None)])

    def test_GUARD_the_total_is_the_same_either_way(self):
        self.assertEqual(_card([(EDF, SINCE, None)])[1], _card([(SMB, SINCE, None)])[1])


if __name__ == "__main__":
    unittest.main()
