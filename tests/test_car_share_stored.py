"""The car's share, stored (the car's share stored design, 28 Nov 2026, the user).

On an account with an EV charger, settle() writes each device's share twice: the charger's view (the
charger's reading first, then the other devices from what is left) and, on a half-hour Octopus has
split, Octopus's view (Octopus's car, the other devices from what it leaves). The switch on the Charts
page chooses which a page reads; until Octopus splits a half-hour there is only the charger's.

One made-up half-hour at 5p/kWh: import 4.000 kWh; the charger read 1.900, the battery's grid charge
2.080; Octopus's breakdown gives the car 1.980 and the house 2.020.

Discriminating: every test fails on the parent (the columns and settle's second view are new) but those
labelled GUARD.
"""
import os
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import engine                                     # noqa: E402
import settle as _st                              # noqa: E402
from block_store import BlockStore                # noqa: E402

CONFIG = {"meters": {
    "electricity_main": {"meta": {"billing_day": 1, "block_minutes": 30, "timezone": "UTC",
                                  "currency_symbol": "£", "currency_code": "GBP"},
                         "channels": {"import": {}, "export": {}}},
    "ev_charger": {"meta": {"sub_meter": True, "meter_type": "ev_charger", "device": "Charger",
                            "parent_meter": "electricity_main"},
                   "channels": {"import": {}}},
    "house_battery": {"meta": {"sub_meter": True, "meter_type": "battery", "device": "Battery",
                               "parent_meter": "electricity_main"},
                      "channels": {"import": {}}},
}}
BS = "2026-08-01T01:00:00"
RATE = 0.05
MAIN, CHARGER, BATTERY, OCT_CAR = 4.0, 1.9, 2.08, 1.98


class _Sched:
    def is_empty(self): return False
    def day_rate_bounds(self, ts): return (RATE * 100, 30.0)
    def resolve(self, ts): return RATE * 100
    def is_off_peak(self, ts): return True


def _store(breakdown=True):
    st = BlockStore(":memory:")
    st.insert_config_period(CONFIG)
    cp = st.get_current_config_period_id()
    with st._conn:
        st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, imp_kwh_api, "
            "imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
            "VALUES (?, ?, 'electricity_main', ?, ?, ?, ?, ?, 0, 0, 0)",
            (BS, BS, cp, MAIN, MAIN, RATE, MAIN * RATE))
        for mid, k in (("ev_charger", CHARGER), ("house_battery", BATTERY)):
            st._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                "imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0)", (BS, BS, mid, cp, k, k, RATE, k * RATE))
    if breakdown == "today":
        # today: no bill yet, the dispatch Octopus reported as completed — EMT's own estimate of the
        # car, which the main's EV segments carry until Octopus splits the half-hour
        st._conn.execute("INSERT INTO dispatch_history (slot_start, kind, energy_kwh, first_seen, "
                         "last_seen) VALUES (?, 'completed', ?, 'x', 'x')", (BS, -OCT_CAR))
        st._conn.commit()
        return st
    st.upsert_measured_cost(BS, mpan="M", cost_incl=MAIN * RATE, label="OFF_PEAK", kwh=MAIN)
    if breakdown:
        st.upsert_measured_breakdown(BS, mpan="M", home_kwh=MAIN - OCT_CAR, home_rate=RATE,
                                     ev_kwh=OCT_CAR, ev_rate=RATE)
    return st


def _rows(st):
    return {r["meter_id"]: (r["imp_kwh_grid"], r["imp_cost"], r["imp_kwh_grid_oct"], r["imp_cost_oct"])
            for r in st._conn.execute(
                "SELECT meter_id, imp_kwh_grid, imp_cost, imp_kwh_grid_oct, imp_cost_oct FROM blocks "
                "WHERE block_start = ? AND meter_id != 'electricity_main'", (BS,))}


A, B = "2026-08-01T00:00:00", "2026-08-02T00:00:00"


class _Engine(unittest.TestCase):
    SPLIT = True

    def setUp(self):
        self.p = [mock.patch.object(engine, "_kraken_rate_schedules", {"import": _Sched()}),
                  mock.patch.object(engine, "tariff_kind_at", lambda bs: "intelligent"),
                  mock.patch.object(engine, "split_at", lambda bs: self.SPLIT),
                  mock.patch.object(engine, "_agreement_priced_ok", lambda bs: True),
                  mock.patch.object(engine, "capped_at", lambda bs: False)]
        for x in self.p:
            x.start()
        self.addCleanup(lambda: [x.stop() for x in self.p])


class SettleWritesBothViews(_Engine):

    def test_octopus_view_beside_the_chargers(self):
        st = _store()
        engine.settle_half_hour(st, BS)
        r = {m: tuple(round(x, 4) for x in v) for m, v in _rows(st).items()}
        self.assertEqual(r["ev_charger"], (1.9, 0.095, 1.98, 0.099))
        self.assertEqual(r["house_battery"], (2.08, 0.104, 2.02, 0.101))

    def test_the_sweep_refills_a_row_rewritten_whole(self):
        st = _store()
        engine.settle_half_hour(st, BS)
        st._conn.execute("UPDATE blocks SET imp_kwh_grid_oct = NULL, imp_cost_oct = NULL, "
                         "imp_cost_exc_oct = NULL WHERE block_start = ?", (BS,))
        got = engine.settle_half_hour(st, BS)
        self.assertTrue(got["written"])
        self.assertIn("octopus view", got["parts"])
        self.assertEqual(round(_rows(st)["house_battery"][2], 4), 2.02)

    def test_GUARD_nothing_to_write_twice(self):
        st = _store()
        engine.settle_half_hour(st, BS)
        self.assertFalse(engine.settle_half_hour(st, BS)["written"])


class ADeviceAddedLater(_Engine):
    """A device added later, its history brought from HA: each half-hour it is written into is
    re-settled (`_write_device_into_block` → `append_block_replace` → `_settle_written`), which
    writes both views again with the new device among them (28 Nov 2026, the user asked)."""

    def test_the_new_device_has_octopus_view(self):
        st = _store()
        st._conn.execute("DELETE FROM blocks WHERE meter_id = 'house_battery'")
        engine.settle_half_hour(st, BS)
        self.assertEqual(round(_rows(st)["ev_charger"][2], 4), 1.98)
        cp = st.get_current_config_period_id()
        st._conn.execute(
            "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
            "imp_kwh_grid, imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge) "
            "VALUES (?, ?, 'house_battery', ?, ?, ?, ?, ?, 0, 0, 0)",
            (BS, BS, cp, BATTERY, BATTERY, RATE, BATTERY * RATE))
        engine.settle_half_hour(st, BS)              # what _settle_written does after the write
        r = {m: tuple(round(x, 4) for x in v) for m, v in _rows(st).items()}
        self.assertEqual(r["house_battery"], (2.08, 0.104, 2.02, 0.101))
        self.assertEqual(r["ev_charger"], (1.9, 0.095, 1.98, 0.099))


class BeforeOctopusSplits(_Engine):
    """No breakdown (today's half-hours), or an agreement Octopus does not split: no Octopus view."""

    def test_no_breakdown_no_octopus_view(self):
        st = _store(breakdown=False)
        engine.settle_half_hour(st, BS)
        for m, v in _rows(st).items():
            self.assertEqual((v[2], v[3]), (None, None), m)


class NotSplitAgreement(_Engine):
    SPLIT = False

    def test_no_octopus_view(self):
        st = _store()
        engine.settle_half_hour(st, BS)
        for m, v in _rows(st).items():
            self.assertEqual((v[2], v[3]), (None, None), m)


class EveryPage(_Engine):
    """The settled half-hour on every page that shows the car (28 Nov 2026: each page worked Octopus's
    view out for itself, and four of them disagreed)."""

    def _pages(self, car, breakdown=True, charger_row=True):
        import usage_view as uv
        import billing_view as bv
        sys.path.insert(0, os.path.dirname(__file__))
        import test_server as TS
        st = _store(breakdown)
        if not charger_row:
            st._conn.execute("DELETE FROM blocks WHERE meter_id = 'ev_charger'")
        engine.settle_half_hour(st, BS)
        cfg = st.config_from_db(st.get_current_config_period_id())
        i = 2                                                     # 01:00
        day = bv.day_billing(st, cfg, "UTC", A, B, car)["days"][0]["chart"]["meters"]
        out = {"day chart": {m: round(v["y"][i], 4) for m, v in day.items() if not m.endswith("_export")}}
        out["usage day"] = {m: round(v["imp_kwh"], 4)
                            for m, v in uv.day_stats(st, cfg, "UTC", A, B, car)["rows"][0]["meters"].items()}
        hh = next(r for r in uv.slot_stats(st, cfg, "UTC", A, B, car)["rows"] if r["slot"] == BS)
        out["usage half-hour"] = {m: round(v["imp_kwh"], 4) for m, v in hh["meters"].items()}
        br = uv.day_brackets(st, "UTC", A, B, car)["rows"][0]["b"]
        out["brackets"] = {m: round(sum(v[0] for v in nb.values()), 4) for m, nb in br.items()
                           if m in ("ev_charger", "house_battery", "electricity_main")}
        out["brackets"].setdefault("electricity_main", 0.0)
        if car == "octopus":                                      # no switch: always on
            lv = st.get_day_live_rollups(A, B, "UTC", "ev_charger")
            d = A[:10]
            out["overview"] = {"ev_charger": round(lv["ev"][d]["kwh"], 4),
                               "house_battery": round(lv["meters"][d]["house_battery"]["grid_kwh"], 4),
                               "electricity_main": round(lv["direct"][d]["kwh"], 4)}
            sm = TS.server._aggregate_usage(st, cfg, A, B, "UTC")["sub_meters"]
            out["insights"] = {"ev_charger": round(sm["ev_dispatch"]["imp_kwh"], 4),
                               "house_battery": round(sm["house_battery"]["imp_kwh"], 4)}
        return out

    def _check(self, pages, want):
        for page, got in pages.items():
            with self.subTest(page=page):
                for m, k in want.items():
                    if m in got or page != "insights":
                        self.assertEqual(got.get(m), k, m)

    def test_switch_on_octopus_car_battery_cut(self):
        self._check(self._pages("octopus"),
                    {"ev_charger": 1.98, "house_battery": 2.02, "electricity_main": 0.0})

    def test_GUARD_switch_off_the_chargers_view(self):
        self._check(self._pages("meter"),
                    {"ev_charger": 1.9, "house_battery": 2.08, "electricity_main": 0.02})

    def test_a_half_hour_with_no_charger_row(self):
        """The charger set up after Intelligent began, its history not brought from HA: settle()
        reserves the car as with no charger, and every page places it from the main's split, under
        the charger's series, either way the switch is set (the design §7, 28 Nov 2026: the day chart
        and Usage Stats showed it in Direct import while the Overview showed the car)."""
        for car in ("octopus", "meter"):
            pages = self._pages(car, charger_row=False)
            with self.subTest(car=car):
                self._check(pages, {"ev_charger": 1.98, "house_battery": 2.02, "electricity_main": 0.0})

    def test_before_octopus_splits_the_switch_moves_nothing(self):
        """Today: the main's EV segments are the completed dispatch's estimate (1.98), not Octopus's
        split, so the switch on shows the charger's reading, as off does (28 Nov 2026, the user: the
        switch moved today's figures)."""
        pages = self._pages("octopus", breakdown="today")
        segs = {m: v for m, v in pages.items()}
        self._check(segs, {"ev_charger": 1.9, "house_battery": 2.08, "electricity_main": 0.02})


class NoCharger(_Engine):
    """No EV charger set up: settle() stores Octopus's view already (its car — or, before it splits,
    the completed dispatch — reserved, the battery in what is left), and every page shows it. GUARD:
    the parent stored it so too; written because the 28 Nov check, with shares written by hand,
    claimed the pages cut the car."""

    def _pages(self, breakdown):
        import copy
        import usage_view as uv
        import billing_view as bv
        cfg0 = copy.deepcopy(CONFIG)
        cfg0["meters"].pop("ev_charger")
        with mock.patch.dict(globals(), {"CONFIG": cfg0}):
            st = _store(breakdown)
        st._conn.execute("DELETE FROM blocks WHERE meter_id = 'ev_charger'")
        engine.settle_half_hour(st, BS)
        cfg = st.config_from_db(st.get_current_config_period_id())
        day = bv.day_billing(st, cfg, "UTC", A, B)["days"][0]["chart"]["meters"]
        out = {"day chart": {m: round(v["y"][2], 4) for m, v in day.items() if not m.endswith("_export")}}
        out["usage day"] = {m: round(v["imp_kwh"], 4)
                            for m, v in uv.day_stats(st, cfg, "UTC", A, B)["rows"][0]["meters"].items()}
        hh = next(r for r in uv.slot_stats(st, cfg, "UTC", A, B)["rows"] if r["slot"] == BS)
        out["usage half-hour"] = {m: round(v["imp_kwh"], 4) for m, v in hh["meters"].items()}
        br = uv.day_brackets(st, "UTC", A, B)["rows"][0]["b"]
        out["brackets"] = {m: round(sum(v[0] for v in nb.values()), 4) for m, nb in br.items() if m != "meter"}
        out["brackets"].setdefault("electricity_main", 0.0)
        lv = st.get_day_live_rollups(A, B, "UTC", None)
        out["overview"] = {"ev_dispatch": round(lv["ev"][A[:10]]["kwh"], 4),
                           "house_battery": round(lv["meters"][A[:10]]["house_battery"]["grid_kwh"], 4),
                           "electricity_main": round(lv["direct"][A[:10]]["kwh"], 4)}
        return out

    def test_GUARD_every_page_octopus_car_battery_cut(self):
        for bd in (True, "today"):
            for page, got in self._pages(bd).items():
                with self.subTest(breakdown=bd, page=page):
                    self.assertEqual(got, {"ev_dispatch": 1.98, "house_battery": 2.02,
                                           "electricity_main": 0.0})


class TheRule(unittest.TestCase):

    def _settle(self, devices, split=True):
        return _st.settle(_st.Facts(start=BS, end=BS, kwh=MAIN, kind="intelligent", vat=0.05, lo=RATE,
                                    hi=0.30, settled="off_peak", ev_kwh=OCT_CAR, split=split,
                                    devices=devices))

    def test_the_battery_is_cut_not_the_car(self):
        s = self._settle([_st.Device("ev", CHARGER, True), _st.Device("bat", BATTERY, False)])
        got = {d.meter_id: (round(d.kwh_grid, 4), round(d.cost, 4)) for d in s.devices_oct}
        self.assertEqual(got, {"ev": (1.98, 0.099), "bat": (2.02, 0.101)})
        self.assertAlmostEqual(sum(d.cost for d in s.devices_oct), s.imp_cost, places=6)

    def test_two_chargers_share_octopus_car_by_their_readings(self):
        s = self._settle([_st.Device("a", 1.5, True), _st.Device("b", 0.5, True)])
        got = {d.meter_id: round(d.kwh_grid, 4) for d in s.devices_oct}
        self.assertEqual(got, {"a": 1.485, "b": 0.495})

    def test_GUARD_no_ev_meter_no_octopus_view(self):
        """An account without an EV meter stores Octopus's view already (the car reserved first)."""
        s = self._settle([_st.Device("bat", BATTERY, False)])
        self.assertIsNone(s.devices_oct)
        self.assertEqual(round(s.devices[0].kwh_grid, 4), 2.02)


class TheDayRedraws(_Engine):
    """The sweep fills Octopus's view and moves nothing else; a day kept in the browser is checked
    against its fingerprint, so the fingerprint must move with it, or the day keeps the old figures."""

    def test_the_fingerprints_move(self):
        sys.path.insert(0, os.path.dirname(__file__))
        import test_server as TS
        st = _store()
        engine.settle_half_hour(st, BS)
        before = (st.day_fingerprints(A, B), st.history_token(B), TS.server._blocks_data_version(st))
        st._conn.execute("UPDATE blocks SET imp_kwh_grid_oct = NULL, imp_cost_oct = NULL WHERE "
                         "block_start = ?", (BS,))
        after = (st.day_fingerprints(A, B), st.history_token(B), TS.server._blocks_data_version(st))
        for name, x, y in zip(("day", "history", "data version"), before, after):
            with self.subTest(name):
                self.assertNotEqual(x, y)


if __name__ == "__main__":
    unittest.main()
