"""A v4 database at the floor (4.5.23) gets the car's share stored (the car's share stored design §3.5,
28 Nov 2026).

v4 has no Octopus view of the devices. The import carries what v4 has — the blocks, the cached bills
with IOG-SMB's breakdown — and the settle sweep that runs after it (version 3, `force`) writes Octopus's
view wherever the breakdown is held. Here: one half-hour v4 settled itself, an EV charger and a battery
whose meters overlap Octopus's car; and one from v4's imported API history, which has no breakdown.

Discriminating: fails on the parent (no Octopus view is written there).
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import engine                                     # noqa: E402
import v4import                                   # noqa: E402
from v4import import gate as G                    # noqa: E402
from block_store import BlockStore                # noqa: E402

MAIN = "electricity_main"
SPLIT, IMPORTED = "2026-09-20T01:00:00", "2026-09-21T01:00:00"
RATE = 0.07


class _Sched:
    def is_empty(self): return False
    def day_rate_bounds(self, ts): return (RATE * 100, 30.0)
    def resolve(self, ts): return RATE * 100
    def is_off_peak(self, ts): return True


def _v4(path):
    st = BlockStore(path)
    c = st._conn
    c.execute("DELETE FROM store_meta WHERE key = 'emt_schema'")
    from tests.v4_shape import strip_v5_only
    strip_v5_only(c)
    for col in ("imp_kwh_remainder REAL", "imp_cost_remainder REAL",
                "rate_reconciled INTEGER NOT NULL DEFAULT 0",
                "imp_rate_exc REAL", "standing_charge_exc REAL", "exc_source TEXT",
                "imp_kwh_ev REAL", "imp_cost_ev REAL", "imp_rate_ev REAL",
                "imp_ev_band TEXT", "imp_home_band TEXT"):
        c.execute("ALTER TABLE blocks ADD COLUMN " + col)
    st.set_meta("written_by", G.FLOOR_VERSION)
    c.execute("INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
              "VALUES (1, '2020-01-01', 1, 30, 'UTC')")
    for mid, sub, mt in ((MAIN, 0, ""), ("ev_charger", 1, "ev_charger"), ("house_battery", 1, "battery")):
        c.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter, meter_type, "
                  "parent_meter_id) VALUES (1, ?, ?, ?, ?)", (mid, sub, mt, MAIN if sub else None))
    for bs, src in ((SPLIT, None), (IMPORTED, "imported_api")):
        be = bs[:14] + "30:00"
        c.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                  "imp_kwh_api, imp_rate, imp_cost, rate_source, source) "
                  "VALUES (?, ?, ?, 1, 4.0, 4.0, ?, ?, 'measured', ?)", (bs, be, MAIN, RATE, 4 * RATE, src))
        for mid, k in (("ev_charger", 1.9), ("house_battery", 2.08)):
            c.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                      "imp_kwh_grid, imp_rate, imp_cost) VALUES (?, ?, ?, 1, ?, ?, ?, ?)",
                      (bs, be, mid, k, k, RATE, k * RATE))
    # v4 settled SPLIT with IOG-SMB's four buckets (C2, 4.5.7): the car 1.98, the house 2.02
    c.execute("INSERT INTO measured_cost (slot_start, mpan, direction, cost_incl, cost_excl, label, kwh, "
              "home_kwh, home_rate, ev_kwh, ev_rate) VALUES (?, 'M1', 'CONSUMPTION', ?, ?, 'OFF_PEAK', "
              "4.0, 2.02, ?, 1.98, ?)", (SPLIT, 4 * RATE, round(4 * RATE / 1.05, 6), RATE, RATE))
    c.commit()
    st.close()
    return path


class TheFloorImport(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        target = os.path.join(self.dir, "target.db")
        v4import.import_v4(_v4(os.path.join(self.dir, "src.db")), target)
        self.st = BlockStore(target)
        self.addCleanup(self.st.close)
        p = [mock.patch.object(engine, "_kraken_rate_schedules", {"import": _Sched()}),
             mock.patch.object(engine, "tariff_kind_at", lambda bs: "intelligent"),
             mock.patch.object(engine, "split_at", lambda bs: True),
             mock.patch.object(engine, "_agreement_priced_ok", lambda bs: True),
             mock.patch.object(engine, "capped_at", lambda bs: False)]
        for x in p:
            x.start()
            self.addCleanup(x.stop)
        for bs in (SPLIT, IMPORTED):                # what the sweep does, a half-hour at a time
            engine.settle_half_hour(self.st, bs)

    def _oct(self, bs):
        return {r[0]: (r[1], r[2]) for r in self.st._conn.execute(
            "SELECT meter_id, ROUND(imp_kwh_grid_oct, 4), ROUND(imp_kwh_grid, 4) FROM blocks "
            "WHERE block_start = ? AND meter_id != ?", (bs, MAIN))}

    def test_octopus_view_where_v4_held_the_breakdown(self):
        self.assertEqual(self._oct(SPLIT), {"ev_charger": (1.98, 1.9), "house_battery": (2.02, 2.08)})

    def test_GUARD_no_breakdown_no_octopus_view(self):
        """v4's imported API history: an IMPORTED bill with no split, so the charger's view only."""
        self.assertEqual(self._oct(IMPORTED), {"ev_charger": (None, 1.9), "house_battery": (None, 2.08)})

    def test_every_page_reads_it(self):
        import usage_view as uv
        cfg = self.st.config_from_db(self.st.get_current_config_period_id())
        a, b = "2026-09-20T00:00:00", "2026-09-21T00:00:00"
        row = uv.day_stats(self.st, cfg, "UTC", a, b)["rows"][0]["meters"]
        self.assertEqual((round(row["ev_charger"]["imp_kwh"], 4), round(row["house_battery"]["imp_kwh"], 4)),
                         (1.98, 2.02))
        lv = self.st.get_day_live_rollups(a, b, "UTC", "ev_charger")["meters"]["2026-09-20"]
        self.assertEqual(round(lv["house_battery"]["grid_kwh"], 4), 2.02)


if __name__ == "__main__":
    unittest.main()
