"""
A charger's register tick no longer spikes the Billing day chart's EV rate line (#277, 2 Dec 2026).

On a capped (IOG-SMB) day the EV line idles at the off-peak baseline outside a dispatch, and keeps
the EV meter's own stored rate only where the car drew. "Drew" was any kWh above 1e-9, so a
charger whose register ticks while no car charges (a Zappi's 0.01 kWh step, or the sliver of it
left after the grid clip) lifted the line to the house's peak for that half-hour — at scattered
times, with the car unplugged. The reporter's chart showed two such spikes in one day. Idle is now
below the engine's "no evidence of a charge" floor (0.05 kWh); the bars and costs are unchanged.

Discriminating: test_a_register_tick_idles_off_peak fails on the parent (and the floor test, whose constant is new). GUARDs:
a real out-of-dispatch charge keeps its peak tick, and the tick keeps its kWh and cost.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import energy_charts as ec

MAIN, EV = "electricity_main", "sub_meter_1700000000000"
OFF, PEAK = 0.07, 0.30
DAYSTR = "2026-11-10"
TICK, SLIVER, REAL, CHARGE = 16, 22, 30, 46     # 08:00, 11:00, 15:00, 23:00 (a dispatch)


def _block(hh, ev_kwh, house_kwh, rate, *, dispatch=False):
    segs = [{"kwh": house_kwh, "inc_rate": rate, "exc_rate": None,
             "band": "off_peak" if rate == OFF else "peak", "attribution": "house"}]
    if dispatch:            # only a dispatch carries an EV segment; a tick outside one does not
        segs.append({"kwh": ev_kwh, "inc_rate": OFF, "exc_rate": None,
                     "band": "off_peak", "attribution": "ev"})
    else:
        segs[0]["kwh"] = house_kwh + ev_kwh
    kwh = house_kwh + ev_kwh
    cost = house_kwh * rate + ev_kwh * rate
    start = "%sT%02d:%02d:00" % (DAYSTR, *divmod(hh * 30, 60))
    return (hh, {"start": start, "meters": {
        MAIN: {"meta": {}, "standing_charge": 0.0,
               "channels": {"import": {"kwh": kwh, "cost": round(cost, 6),
                                       "rate": round(cost / kwh, 6), "segments": segs}}},
        EV: {"meta": {"sub_meter": True, "meter_type": "ev"},
             "channels": {"import": {"kwh": ev_kwh, "kwh_grid": ev_kwh,
                                     "cost": round(ev_kwh * rate, 6), "rate": rate}}}}})


def _ev_line():
    blocks = [_block(TICK, 0.01, 0.02, PEAK), _block(SLIVER, 0.002, 0.0, PEAK),
              _block(REAL, 0.2, 0.1, PEAK), _block(CHARGE, 3.0, 0.2, OFF, dispatch=True)]
    d = ec.day_chart_data(DAYSTR, blocks, {MAIN: "#1f77b4", EV: "#bcbd22"},
                          cap_from=[[DAYSTR, None]], import_schedule=None, timezone_name="UTC",
                          block_minutes=30, currency="£", ev_fold_meter=EV, ev_label="EV",
                          car="meter")
    return d["chart"]["meters"][EV]


class ARegisterTickIsIdle(unittest.TestCase):

    def test_a_register_tick_idles_off_peak(self):
        ev = _ev_line()
        self.assertAlmostEqual(ev["rate"][TICK], OFF, places=4)
        self.assertAlmostEqual(ev["rate"][SLIVER], OFF, places=4)

    def test_the_tick_keeps_its_kwh_and_cost(self):
        """GUARD: only the line moves; the bar still carries the tick at the rate it was charged."""
        ev = _ev_line()
        self.assertAlmostEqual(ev["y"][TICK], 0.01, places=6)
        self.assertAlmostEqual(ev["cost"][TICK], 0.01 * PEAK, places=6)

    def test_a_real_out_of_dispatch_charge_keeps_its_peak_tick(self):
        """GUARD: a charge above the floor outside a dispatch still plots the peak it paid."""
        ev = _ev_line()
        self.assertAlmostEqual(ev["rate"][REAL], PEAK, places=4)
        self.assertAlmostEqual(ev["rate"][CHARGE], OFF, places=4)

    def test_the_floor_is_the_engines(self):
        """GUARD: the chart's idle floor is the engine's "no evidence of a charge"."""
        import engine
        self.assertEqual(ec._EV_IDLE_KWH, engine._BILL_SPLIT_EMT_MIN_KWH)


if __name__ == "__main__":
    unittest.main()
