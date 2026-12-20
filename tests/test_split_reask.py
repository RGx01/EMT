"""
An IOG-SMB split with the car in it is asked once more at 5 days (19 Dec 2026, the user).

Octopus's first House/EV split for a night is not always its last. On the user's account, the split
EMT cached the day after a night's charge put the car at 3.419 kWh a half-hour; a day later Octopus
put it at 3.513, the half-hours' kWh unchanged, and EMT-Lite (asking Octopus each time) showed it.
A half-hour with a cached bill was never asked again ("bill cached"), so EMT kept the first answer
until the user re-fetched by hand. v4's #510 hold-back covers only a first answer with no car.

Now `_ask_queue` asks a half-hour once more ("reask") where the bill cached is an IOG-SMB split with
the car in it, fetched before the half-hour was `_SPLIT_REASK_DAYS` (5) days old, and it is that old
now; the answer's new fetched_at ends it. History back to the IOG-SMB agreement is asked the same way
(the user: "SMB only started July 2026 so all data since then"). The answer is stored and the
half-hour re-settled, as a split's is. Unanswered, it is not asked again and the first split stands, on a record of its own ("reask"):
the split's record drops every half-hour with a breakdown cached, and a re-asked one always has one.

The figures are made up apart from the shape of the user's night.

Discriminating: test_a_split_fetched_young_is_asked_again_at_5_days,
test_history_since_the_agreement_is_asked, test_the_second_answer_is_stored_and_re_settled,
and test_no_split_given_counts_on_the_re_ask_record
fail on the parent; the GUARDS pin what stays.
"""
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_engine  # noqa: F401  — installs stubs, imports engine
import engine
from block_store import BlockStore

MPAN = "2600000000001"
SMB = "E-1R-IOG-SMB-FIX-LOYAL-12M-26-09-28-A"
DISC = {"import": {"mpan": MPAN, "tariff_code": SMB,
                   "agreements": [{"tariff_code": SMB, "valid_from": "2026-07-01T23:00:00Z",
                                   "valid_to": "2027-07-01T23:00:00Z"}]}}
S = "2026-12-17T01:30:00"                 # a night's charging half-hour
FIRST = "2026-12-18T14:13:30.290955"      # the first answer, the day after
DAY5 = datetime(2026, 12, 22, 2, 0)       # past S + 5 days
DAY4 = datetime(2026, 12, 21, 2, 0)


class _Base(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")
        self.st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, "
                              "block_minutes, timezone) VALUES (1,'2020-01-01T00:00:00',1,30,'UTC')")
        self.st._conn.commit()
        self.smb = True
        self.p = [mock.patch.object(engine, "_store", self.st),
                  mock.patch.object(engine, "_reader", lambda: self.st),
                  mock.patch.object(engine, "_kraken_discovery", DISC),
                  mock.patch.object(engine, "tariff_kind_at", lambda bs: "intelligent"),
                  mock.patch.object(engine, "split_at", lambda bs: self.smb)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def _blk(self, bs, kwh=3.904):
        self.st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_kwh_api, rate_corrected) VALUES (?,?,?,1,?,?,0)",
            (bs, bs, "electricity_main", kwh, kwh))
        self.st._conn.commit()

    def _split(self, bs, ev=3.419, home=0.485, fetched=FIRST):
        self.st.upsert_measured_cost(bs, mpan=MPAN, cost_incl=0.2042, cost_excl=0.2042,
                                     label="OFF_PEAK", kwh=round(ev + home, 3), fetched_at=fetched)
        self.st.upsert_measured_breakdown(bs, mpan=MPAN, home_kwh=home, home_rate=0.0523,
                                          ev_kwh=ev, ev_rate=0.0523)

    def _cached(self, bs):
        return self.st._conn.execute(
            "SELECT ev_kwh, fetched_at FROM measured_cost WHERE slot_start = ? AND mpan = ?",
            (bs, MPAN)).fetchone()


class TheSelection(_Base):

    def test_a_split_fetched_young_is_asked_again_at_5_days(self):
        self._blk(S)
        self._split(S)
        self.assertEqual(engine._ask_selection(self.st, DAY5), {S: "reask"})

    def test_history_since_the_agreement_is_asked(self):
        old = "2026-08-04T01:30:00"
        self._blk(old)
        self._split(old, fetched="2026-08-05T09:00:00")
        self.assertEqual(engine._ask_selection(self.st, DAY5), {old: "reask"})

    def test_GUARD_before_5_days_it_is_not_asked(self):
        self._blk(S)
        self._split(S)
        self.assertEqual(engine._ask_selection(self.st, DAY4), {})

    def test_GUARD_an_answer_fetched_at_5_days_or_later_is_not_asked_again(self):
        self._blk(S)
        self._split(S, fetched="2026-12-22T01:30:00")
        self.assertEqual(engine._ask_selection(self.st, DAY5), {})

    def test_GUARD_a_split_without_the_car_is_not_asked_again(self):
        self._blk(S, kwh=0.124)
        self._split(S, ev=0.0, home=0.124)
        self.assertEqual(engine._ask_selection(self.st, DAY5), {})

    def test_GUARD_off_iog_smb_it_is_not_asked_again(self):
        self.smb = False
        self._blk(S)
        self._split(S)
        self.assertEqual(engine._ask_selection(self.st, DAY5), {})

    def test_GUARD_an_unanswered_re_ask_is_not_asked_again(self):
        # once more means once: unanswered, the first split stands (its own record says so)
        self._blk(S)
        self._split(S)
        self.st.ask_record_save("reask", {S: {"first": "2026-12-22T01:45:00",
                                              "last": "2026-12-22T01:45:00"}})
        self.assertEqual(engine._ask_selection(self.st, DAY5), {})


class TheAnswer(_Base):

    def _write(self, row):
        st = {"stored": 0, "held": 0}
        wait = engine._bill_split_wait(self.st)
        bills, splits = engine._bill_ask(self.st, MPAN), engine._split_ask(self.st)
        pairs = [(wait, engine._snapshot(wait)), (bills, engine._snapshot(bills)),
                 (splits, engine._snapshot(splits))]
        with mock.patch.object(engine, "parse_bill", lambda node, k, kwh: row), \
                mock.patch.object(engine, "apply_measured_to_block") as applied:
            engine._ask_write_page(self.st, MPAN, [S], {S: "reask"}, {S: ("breakdown", {})},
                                   {S: 3.904}, {S: 3.54}, 0, st, *pairs)
        return st, applied

    def test_the_second_answer_is_stored_and_re_settled(self):
        self._blk(S)
        self._split(S)
        row = {"cost_incl": 0.2042, "cost_excl": 0.2042, "label": "OFF_PEAK", "kwh": 3.904,
               "breakdown": (0.3915, 0.0523, 3.5125, 0.0523)}
        st, applied = self._write(row)
        ev, fetched = self._cached(S)
        self.assertEqual(ev, 3.5125)
        self.assertGreater(fetched, FIRST)
        self.assertEqual(st["stored"], 1)
        applied.assert_called_once()

    def test_no_split_given_counts_on_the_re_ask_record(self):
        self._blk(S)
        self._split(S)
        row = {"cost_incl": 0.2042, "cost_excl": 0.2042, "label": "OFF_PEAK", "kwh": 3.904}
        st, applied = self._write(row)
        self.assertEqual(tuple(self._cached(S)), (3.419, FIRST))     # the first answer stands
        self.assertIn(S, engine._reask_ask(self.st))         # on its own record: not asked again
        applied.assert_not_called()


class TheLog(_Base):
    """The asker's log lines count re-asks apart (20 Dec 2026, the user: b2's first pass logged
    every re-asked split as a bill cached, and the re-asks could not be told from bills).
    All three fail on the parent: it had no re-ask count, no `_ask_schedule_text`."""

    ROW = {"cost_incl": 0.2042, "cost_excl": 0.2042, "label": "OFF_PEAK", "kwh": 3.904,
           "breakdown": (0.3915, 0.0523, 3.5125, 0.0523)}

    def _drain(self, row):
        async def _yes():
            return True

        async def _nodes(mpan, page):
            return {s: ("breakdown", {}) for s in page}

        async def _none():
            return None

        with mock.patch.object(engine, "_kraken_client", object()), \
                mock.patch.object(engine, "_any_intelligent", lambda: True), \
                mock.patch.object(engine, "_ask_selection", lambda st, now=None: {S: "reask"}), \
                mock.patch.object(engine, "_ask_allowance_ok", _yes), \
                mock.patch.object(engine, "_fetch_bill_nodes", _nodes), \
                mock.patch.object(engine, "_apply_bills_paced", _none), \
                mock.patch.object(engine, "_MEASURED_HISTORY_DRAIN_PACE", 0), \
                mock.patch.object(engine, "parse_bill", lambda node, k, kwh: row), \
                mock.patch.object(engine, "apply_measured_to_block"), \
                self.assertLogs(engine.logger, level="INFO") as logs:
            import asyncio
            asyncio.run(engine.run_measured_history_drain())
        return [m for m in logs.output if "octopus asks:" in m]

    def test_a_changed_re_ask_is_counted_apart_from_bills(self):
        self._blk(S)
        self._split(S)
        line = self._drain(self.ROW)[-1]
        self.assertIn("1 of 1 asked, 0 bill(s) cached, 1 split(s) re-asked (1 changed), 0 held",
                      line)

    def test_an_unchanged_re_ask_is_not_counted_as_changed(self):
        self._blk(S)
        self._split(S, ev=3.5125, home=0.3915)
        line = self._drain(self.ROW)[-1]
        self.assertIn("1 split(s) re-asked (0 changed)", line)

    def test_the_scheduling_line_names_the_kinds(self):
        sel = {S: "reask", "2026-12-17T02:00:00": "reask", "2026-12-18T01:00:00": "bill"}
        with mock.patch.object(engine, "_ask_selection", lambda st, now=None: sel):
            self.assertEqual(engine._ask_schedule_text(),
                             "3 half-hour(s) to ask Octopus about (2 reask, 1 bill)")


if __name__ == "__main__":
    unittest.main()
