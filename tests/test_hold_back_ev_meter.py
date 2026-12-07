"""
The 4.5.23 hold-back takes an EV meter's reading as evidence the car drew (7 Dec 2026, the beta).

2 Dec 2026 00:30: the tail of a smart charge. Octopus's completed dispatch said 0.03 kWh — under
the hold-back's 0.05 kWh — and the charger's meter read 0.13 kWh. Octopus's first breakdown put the
half-hour wholly on the house; the beta cached it, and its split showed no car. Prod, whose first
ask had no answer, cached Octopus's later one: car 0.2269 kWh. Now an EV meter's grid kWh counts
beside EMT's split and a cached bill — where a completed dispatch covers the half-hour, so a car
charged outside Octopus's control (which its breakdown may well leave on the house) is not held
for 28 days.

And with no charger meter (the second commit): a completed dispatch holds the answer whatever its
figure. The 0.05 kWh minimum stays for EMT's own split and a meter (a charger register's 0.01 kWh
tick, #277); a completed dispatch is Octopus's record, and across both test installs every settled
breakdown for one had the car, save 00:30's provisional answer.

Discriminating (fail on the parent), except the guards named.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_range_refetch as R                  # noqa: E402  (its stubs, and the harness borrowed)
import test_bill_split_wait as W                # noqa: E402  (the one asker's harness, borrowed)
import engine                                   # noqa: E402
from block_store import BlockStore              # noqa: E402

SLOT = R.SLOT
MAIN_KWH = 2.615


def _ev_meter(st, kwh, *, grid=None, meter_id="ev_charger", meter_type="ev", slot=SLOT):
    if not st._conn.execute("SELECT 1 FROM meters WHERE meter_id = ?", (meter_id,)).fetchone():
        st._conn.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter, "
                         "parent_meter_id, meter_type) VALUES (1, ?, 1, 'electricity_main', ?)",
                         (meter_id, meter_type))
    st._conn.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, "
                     "imp_kwh, imp_kwh_grid) VALUES (?, '2026-09-01T02:30:00', ?, 1, ?, ?)",
                     (slot, meter_id, kwh, grid))
    st._conn.commit()


def _completed(st, kwh=-0.03, slot=SLOT):
    st.record_dispatch_history(slot, "completed", provider="Myenergi", source="unknown",
                               energy_kwh=kwh)
    st._conn.commit()


class TheStore(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")
        self.st.insert_config_period(R.CFG)

    def test_an_ev_meters_grid_kwh_under_a_completed_dispatch(self):
        _ev_meter(self.st, 0.13, grid=0.12)
        _completed(self.st)
        self.assertEqual(self.st.get_ev_meter_dispatched_kwh([SLOT, "X"]), {SLOT: 0.12})

    def test_its_raw_kwh_where_no_grid_share_is_held(self):
        _ev_meter(self.st, 0.13)
        _completed(self.st)
        self.assertEqual(self.st.get_ev_meter_dispatched_kwh([SLOT]), {SLOT: 0.13})

    def test_none_without_a_completed_dispatch(self):
        _ev_meter(self.st, 0.13)
        self.st.record_dispatch_history(SLOT, "planned", provider="Myenergi",
                                        source="smart-charge", energy_kwh=-3.33)
        self.assertEqual(self.st.get_ev_meter_dispatched_kwh([SLOT]), {})

    def test_a_battery_is_no_evidence(self):
        _ev_meter(self.st, 2.4, meter_id="house_battery", meter_type="battery")
        _completed(self.st)
        self.assertEqual(self.st.get_ev_meter_dispatched_kwh([SLOT]), {})


class TheReference(unittest.TestCase):
    """The one asker reads `emt_ev_at`; the drain path's hold is `_bill_drops_ev` of it."""

    def setUp(self):
        self.st = BlockStore(":memory:")
        self.st.insert_config_period(R.CFG)
        self.st.set_block_segments(SLOT, "electricity_main", [
            (0.03, 0.052314, 0.052314, "off_peak", "ev"),
            (MAIN_KWH - 0.03, 0.052314, 0.052314, "off_peak", "house")])
        _completed(self.st)

    def test_the_meter_outweighs_a_dispatch_under_the_minimum(self):
        _ev_meter(self.st, 0.13)
        ref = engine.emt_ev_at(self.st, [SLOT])[SLOT]
        self.assertAlmostEqual(ref, 0.13)
        self.assertTrue(engine._bill_drops_ev(ref, 0.0))

    def test_guard_the_split_alone_is_not_held(self):
        """GUARD (passes on the parent): with no EV meter, 0.03 kWh is no evidence, as before."""
        ref = engine.emt_ev_at(self.st, [SLOT])[SLOT]
        self.assertAlmostEqual(ref, 0.03)
        self.assertFalse(engine._bill_drops_ev(ref, 0.0))

    def test_the_reference_takes_the_meter(self):
        self.assertEqual(engine.emt_ev_reference(0.03, None, 0.13), 0.13)
        self.assertEqual(engine.emt_ev_reference(0.03, 0.2269, 0.13), 0.2269)


class TheRefetch(unittest.TestCase):
    """The re-fetch's preview holds the same answer back."""

    setUp = R._Harness.setUp
    tearDown = R._Harness.tearDown
    _preview = R._Harness._preview

    def _night(self, *, meter=True, dispatch=True):
        self.st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_kwh_api, imp_rate, imp_cost, imp_cost_exc, rate_source) "
            "VALUES (?,?,?,1,?,?,?,?,?,'settled')",
            (SLOT, "2026-09-01T02:30:00", "electricity_main", MAIN_KWH, MAIN_KWH, R.OFF,
             round(MAIN_KWH * R.OFF, 6), round(MAIN_KWH * R.OFF, 6)))
        self.st.set_block_segments(SLOT, "electricity_main", [
            (0.03, R.OFF, R.OFF, "off_peak", "ev"),
            (MAIN_KWH - 0.03, R.OFF, R.OFF, "off_peak", "house")])
        if dispatch:
            _completed(self.st)
        if meter:
            _ev_meter(self.st, 0.13)
        self.st._conn.commit()

    def _octopus(self):
        return R._Octopus(kwh=MAIN_KWH, node=R._node(MAIN_KWH, 0.0))

    def test_an_answer_with_no_car_is_held(self):
        self._night()
        st = self._preview(self._octopus())
        self.assertEqual(st["status"], "done", st)
        # held, and the £ agrees: nothing to apply (on the parent, a row taking the car off)
        self.assertEqual(st["rows"], [])

    def test_guard_without_a_completed_dispatch_it_is_taken(self):
        """GUARD (passes on the parent): a charge Octopus did not dispatch is no evidence."""
        self._night(dispatch=False)
        st = self._preview(self._octopus())
        (row,) = st["rows"]
        self.assertFalse(row["bill"]["held"])


class TheRule(unittest.TestCase):

    def test_a_completed_dispatch_holds_whatever_its_figure(self):
        self.assertTrue(engine._bill_drops_ev(0.03, 0.0, dispatched=True))
        self.assertTrue(engine._bill_drops_ev(0.0, 0.0, dispatched=True))

    def test_guard_the_minimum_stays_for_the_split_alone(self):
        """GUARD (passes on the parent): a register's tick, with no dispatch, holds nothing."""
        self.assertFalse(engine._bill_drops_ev(0.03, 0.0))
        self.assertTrue(engine._bill_drops_ev(0.13, 0.0))

    def test_guard_an_answer_with_the_car_is_never_held(self):
        """GUARD: fails on the parent only for the new `dispatched` keyword."""
        self.assertFalse(engine._bill_drops_ev(0.03, 0.2269, dispatched=True))

    def test_the_store_reads_completed_dispatches(self):
        st = BlockStore(":memory:")
        _completed(st)
        st.record_dispatch_history("P", "planned", provider="Myenergi", source="smart-charge",
                                   energy_kwh=-3.33)
        _completed(st, kwh=0.0, slot="Z")
        self.assertEqual(st.get_completed_dispatch_slots([SLOT, "P", "Z", "X"]), {SLOT})


class TheAskerWithNoChargerMeter(unittest.TestCase):
    """The one asker, 00:30's figures: EMT's split 0.03 kWh (the dispatch's), no EV meter."""

    setUp = W._Harness.setUp
    tearDown = W._Harness.tearDown
    _block = W._Harness._block
    _cached = W._Harness._cached
    KWH = MAIN_KWH

    def _ask(self, slot, *, dispatch=True):
        self._block(slot, ev=0.03)
        if dispatch:
            _completed(self.st, slot=slot)
        engine._kraken_client = W._Client(W._node(self.KWH, 0.0))
        return W._run(engine.run_measured_history_drain())

    def test_an_answer_with_no_car_is_held(self):
        slot = W._slot(1)
        res = self._ask(slot)
        self.assertEqual(res["held"], 1)
        self.assertIsNone(self._cached(slot), "the house-only answer was cached")
        self.assertIn(slot, engine._bill_split_wait(self.st))

    def test_guard_without_a_completed_dispatch_it_is_cached(self):
        """GUARD (passes on the parent): a split of 0.03 kWh alone is no evidence."""
        slot = W._slot(1)
        res = self._ask(slot, dispatch=False)
        self.assertEqual((res["stored"], res.get("held", 0)), (1, 0))


class TheRefetchWithNoChargerMeter(TheRefetch):
    """The re-fetch, the same: no meter, a completed dispatch of 0.03 kWh."""

    def test_an_answer_with_no_car_is_held(self):
        self._night(meter=False)
        st = self._preview(self._octopus())
        self.assertEqual(st["rows"], [])

    def test_guard_without_a_completed_dispatch_it_is_taken(self):
        """GUARD (passes on the parent)."""
        self._night(meter=False, dispatch=False)
        (row,) = self._preview(self._octopus())["rows"]
        self.assertFalse(row["bill"]["held"])


if __name__ == "__main__":
    unittest.main()
