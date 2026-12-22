"""A device's half-hours meet at the boundary: one ends on the register the next opens from.

Until 21 Dec 2026 a device's half-hour closed on the first read after the boundary, while the next
opened from the last read before it, so up to a minute of its energy was counted in both.

Tests marked GUARD pass on the unpatched tree too.
"""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine  # noqa: E402
from block_store import BlockStore  # noqa: E402

_META = {"block_minutes": 30, "timezone": "UTC", "billing_day": 1,
         "currency_symbol": "£", "currency_code": "GBP"}
_CFG = {"meters": {
    "electricity_main": {"meta": {"sub_meter": False, **_META},
                         "channels": {"import": {"read": "sensor.imp"}}},
    "ev_charger": {"meta": {"sub_meter": True, "parent_meter": "electricity_main", **_META},
                   "channels": {"import": {"read": "sensor.ev"}}}}}


def _r(ts, value):
    return {"ts": f"2026-05-01T{ts}", "value": value}


class DeviceHalfHoursMeet(unittest.TestCase):
    def setUp(self):
        self.store = BlockStore(":memory:")
        self.store.insert_config_period(_CFG)
        for p in (patch.object(engine, "_store", self.store),
                  patch.object(engine, "load_config", lambda: _CFG),
                  patch.object(engine, "load_json",
                               lambda path, default=None: _CFG if "config" in str(path) else default)):
            p.start()
            self.addCleanup(p.stop)

    def _block(self, start, end, ev, main):
        def ch(reads):
            return {"import": {"reads": reads, "rates": [_r(start, 0.10)]}}
        return {"start": f"2026-05-01T{start}", "end": f"2026-05-01T{end}", "meters": {
            "electricity_main": {"meta": _CFG["meters"]["electricity_main"]["meta"], "channels": ch(main)},
            "ev_charger": {"meta": _CFG["meters"]["ev_charger"]["meta"], "channels": ch(ev)}}}

    def _two(self, first, then):
        """Finalise 01:00–01:30 with the charger's *first* reads, then 01:30–02:00 with *then* added."""
        engine.finalise_block(MagicMock(), self._block(
            "01:00:00", "01:30:00", first, [_r("01:00:00", 100.0), _r("01:30:00", 110.0)]))
        cb = self.store.load_current_block()
        cb["meters"]["ev_charger"]["channels"]["import"]["reads"].extend(then)
        cb["meters"]["electricity_main"]["channels"]["import"]["reads"].append(_r("02:00:00", 120.0))
        engine.finalise_block(MagicMock(), cb)
        return [self.store.get_block_dict_by_start(f"2026-05-01T{s}")["meters"]["ev_charger"]
                ["channels"]["import"] for s in ("01:00:00", "01:30:00")]

    def test_the_energy_across_the_boundary_is_counted_once(self):
        a, b = self._two([_r("01:00:00", 0.0), _r("01:29:30", 3.0), _r("01:30:30", 3.2)],
                         [_r("02:00:00", 6.0)])
        self.assertAlmostEqual(a["kwh"] + b["kwh"], 6.0, places=6)      # 6.2 before the fix
        self.assertAlmostEqual(a["read_end"], b["read_start"], places=6)

    def test_it_is_shared_where_the_boundary_falls(self):
        a, b = self._two([_r("01:00:00", 0.0), _r("01:29:15", 3.0), _r("01:30:15", 3.2)],
                         [_r("02:00:00", 6.0)])
        self.assertAlmostEqual(a["kwh"], 3.15, places=6)
        self.assertAlmostEqual(b["kwh"], 2.85, places=6)

    def test_a_read_on_the_boundary_is_the_boundary(self):
        a, b = self._two([_r("01:00:00", 0.0), _r("01:29:00", 3.0), _r("01:30:00", 3.1)],
                         [_r("02:00:00", 6.0)])
        self.assertAlmostEqual(a["kwh"], 3.1, places=6)
        self.assertAlmostEqual(b["kwh"], 2.9, places=6)

    def test_several_reads_after_the_boundary_belong_to_the_next(self):
        a, b = self._two([_r("01:00:00", 0.0), _r("01:29:30", 3.0), _r("01:30:30", 3.2), _r("01:31:30", 3.4)],
                         [_r("02:00:00", 6.0)])
        self.assertAlmostEqual(a["kwh"], 3.1, places=6)
        self.assertAlmostEqual(b["kwh"], 2.9, places=6)

    def test_guard_a_reset_across_the_boundary_draws_no_line(self):
        """GUARD: a session sensor back to zero at the boundary books nothing for the fall."""
        a, b = self._two([_r("01:00:00", 5.0), _r("01:29:30", 6.0), _r("01:30:30", 0.0)],
                         [_r("02:00:00", 2.0)])
        self.assertAlmostEqual(a["kwh"], 1.0, places=6)
        self.assertAlmostEqual(b["kwh"], 2.0, places=6)

    def test_guard_no_read_after_the_boundary_leaves_the_seed(self):
        """GUARD: a silent device closes on its last read, and the next opens from it."""
        a, b = self._two([_r("01:00:00", 0.0), _r("01:29:30", 3.0)], [_r("02:00:00", 6.0)])
        self.assertAlmostEqual(a["kwh"], 3.0, places=6)
        self.assertAlmostEqual(b["kwh"], 3.0, places=6)


if __name__ == "__main__":
    unittest.main()
