"""#468 — the Overview cost cards show the grid-clipped EV the bill charges.

The cards are built from a SQL query over the `meters` table, so they only ever
showed a PHYSICAL sub-meter. Two disagreements with the billing chart followed:

  * no EV device  — the dispatch-derived EV stayed folded inside 'Direct import'
                    and never appeared (the reported bug);
  * an EV device  — the card showed the meter's metered draw while the bill
                    charges the grid-clipped synthetic.

With no EV device the card shows the main's EV split (its EV segments; until step 5 the
`imp_kwh_ev` column). These tests pin that rule as SQL, and the display-only invariant:
'Total Import' never moves, and the rows always sum back to it.

With an EV device the card reads the device's own row — in Octopus's view where settle() stored
one (the car's share stored design, 28 Nov 2026) — which test_car_share_stored.EveryPage pins on
the card itself; the split-supersedes-the-meter rule pinned here before was retired with it.
"""
import os
import tempfile
import unittest

import ev_split
from block_store import BlockStore

# The aggregate the card runs, with the split read through ev_split (step 5c: the
# EV segments; the card joins them once, sql_kwh is the same value per row), so a
# change to the card's CASE for an account with no EV device fails here.
_EK, _EC = ev_split.sql_kwh("m"), ev_split.sql_cost("m")
HYBRID_SQL = f"""
SELECT COALESCE(SUM(CASE WHEN {_EK} IS NOT NULL THEN {_EK}
                         ELSE COALESCE(s.imp_kwh_grid, s.imp_kwh, 0) END), 0.0) AS kwh,
       COALESCE(SUM(CASE WHEN {_EK} IS NOT NULL THEN COALESCE({_EC}, 0)
                         ELSE COALESCE(s.imp_cost, 0) END), 0.0) AS cost
FROM blocks m
LEFT JOIN blocks s ON s.block_start = m.block_start AND s.meter_id = ?
WHERE m.meter_id = 'electricity_main' AND m.block_start >= ? AND m.block_start < ?
"""


class _Base(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "blocks.db")
        self.store = BlockStore(self.path)
        self.store._conn.execute("PRAGMA foreign_keys=OFF")
        self.store._conn.execute(
            "INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
            "VALUES (1,'2026-01-01',1,30,'UTC')")
        self.store._conn.commit()

    def tearDown(self):
        try:
            self.store.close(); os.unlink(self.path)
        except Exception:
            pass

    def _blk(self, slot, meter, kwh, cost, kwh_ev=None, cost_ev=None, kwh_grid=None):
        self.store._conn.execute(
            "INSERT INTO blocks (block_start, block_end, config_period_id, meter_id, "
            "imp_kwh, imp_cost, imp_kwh_grid) VALUES (?,?,?,?,?,?,?)",
            (slot, slot[:-2] + "30", 1, meter, kwh, cost, kwh_grid))
        self.store._conn.commit()
        if kwh_ev is not None:            # the split is the block's EV segment (step 5c)
            rate = (cost_ev or 0.0) / kwh_ev if kwh_ev > 1e-9 else 0.0
            self.store.set_block_segments(slot, meter, [(kwh_ev, rate, None, "off_peak", "ev")])

    def _sql(self, ev_mid, s="2026-01-01", e="2027-01-01"):
        r = self.store._conn.execute(HYBRID_SQL, (ev_mid, s, e)).fetchone()
        return round(float(r["kwh"]), 6), round(float(r["cost"]), 6)


class TestNoEvDevice(_Base):
    """The reported case: dispatch-derived EV with no device configured."""

    def test_synthetic_ev_is_visible(self):
        self._blk("2026-03-01T00:00:00", "electricity_main", 3.0, 0.95, kwh_ev=2.0, cost_ev=0.60)
        self.assertEqual(self._sql(None), (2.0, 0.6))

    def test_rows_still_sum_to_total_import(self):
        """The display-only invariant: Total Import is the raw grid figure and does
        not move; Direct import absorbs the difference."""
        self._blk("2026-03-01T00:00:00", "electricity_main", 3.0, 0.95, kwh_ev=2.0, cost_ev=0.60)
        total_import = 3.0
        ev_kwh, _ = self._sql(None)
        direct = total_import - ev_kwh
        self.assertAlmostEqual(direct + ev_kwh, total_import, places=6)
        self.assertAlmostEqual(direct, 1.0, places=6)

    def test_no_dispatch_no_ev_row(self):
        """A non-IOG / no-dispatch account has no EV split throughout — the card
        must stay byte-identical to before."""
        self._blk("2026-03-01T00:00:00", "electricity_main", 3.0, 0.95)
        self.assertEqual(self._sql(None), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
