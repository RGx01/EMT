"""
An export switch re-prices the export since it (10 Dec 2026, the user).

A switch to Agile Outgoing from midnight was seen at 13:00: the Billing chart's export rate stayed at the old
Outgoing rate until then, and stayed there for good — export has no bill to settle it, a settled export kWh
keeps the stored rate (`_resolve_block_rate` replaces only a zero), and a change of agreements' re-settle ran
settle(), which prices import alone. The export schedule was also the current tariff's alone, whose published
rates reach back before the switch. Now:

- the export schedule is stitched across the export agreements, as import's is, taking the running agreement's
  rates already fetched this cycle (`reuse`) — no new fetch of it;
- the re-settle's spans re-price export too (`_reprice_export` → `BlockStore.reprice_export`): where export is
  priced from the supplier (`_export_priced_by_api`) and the schedule covers the half-hour
  (`_export_priced_ok`); an imported or corrected half-hour, or one with no export kWh, is left;
- the per-day and global fingerprints carry the export rate, so a re-price that moves a winter morning's export
  cost by under a penny still redraws its rate line;
- a settling export half-hour looks its rate up again (the user: "won't it get fixed at reconcile time?") where
  the same conditions hold, so a switch no re-settle span covered is still put right;
- the current export tariff's rates are fetched from its own agreement's start once export is stitched (prod's
  Agile Outgoing was fetched from 2023 at every refresh: 61,680 half-hours, 42 requests), and a refresh asks
  only from the newest period it holds (the user: "we only need to refetch for periods that are missing"),
  whole once a day.

Discriminating: every test here fails on the parent, but the one labelled GUARD.
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine                                       # noqa: E402
import kraken_rates                                 # noqa: E402
from block_store import BlockStore                  # noqa: E402

DAY = "2026-12-10"


def _store():
    st = BlockStore(":memory:")
    st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
                     "VALUES (1, '2020-01-01T00:00:00', 1, 30, 'UTC')")
    return st


def _block(st, hhmm, exp_kwh=0.02, exp_rate=0.12, **cols):
    bs = "%sT%s:00" % (DAY, hhmm)
    row = dict(block_start=bs, block_end=bs, meter_id="electricity_main", config_period_id=1,
               imp_kwh=1.0, exp_kwh=exp_kwh, exp_rate=exp_rate,
               exp_cost=None if exp_kwh is None else round(exp_kwh * exp_rate, 6), **cols)
    st._conn.execute("INSERT INTO blocks (%s) VALUES (%s)" % (", ".join(row), ", ".join("?" * len(row))),
                     tuple(row.values()))
    st._conn.commit()
    return bs


def _exp(st, bs):
    r = st._conn.execute("SELECT exp_rate, exp_cost FROM blocks WHERE block_start = ?", (bs,)).fetchone()
    return r["exp_rate"], r["exp_cost"]


class TheStoreReprice(unittest.TestCase):

    def setUp(self):
        self.st = _store()

    def test_the_morning_takes_the_new_rate(self):
        a, b = _block(self.st, "06:00", 0.035), _block(self.st, "13:30", 0.018, 0.1427)
        n = self.st.reprice_export(DAY + "T00:00:00", DAY + "T16:00:00",
                                   lambda bs: 0.15 if bs < DAY + "T13:30:00" else 0.1427)
        self.assertEqual(n, 1)                                   # 13:30 already right
        self.assertEqual(_exp(self.st, a), (0.15, round(0.035 * 0.15, 6)))
        self.assertEqual(_exp(self.st, b), (0.1427, round(0.018 * 0.1427, 6)))

    def test_again_is_nothing(self):
        _block(self.st, "06:00")
        f = lambda bs: 0.15                                      # noqa: E731
        self.assertEqual(self.st.reprice_export(DAY + "T00:00:00", DAY + "T23:30:00", f), 1)
        self.assertEqual(self.st.reprice_export(DAY + "T00:00:00", DAY + "T23:30:00", f), 0)

    def test_imported_corrected_unmeasured_and_unpriced_are_left(self):
        imp = _block(self.st, "06:00", source="imported_csv")
        cor = _block(self.st, "06:30", rate_corrected=1)
        none = _block(self.st, "07:00", exp_kwh=None)
        unpriced = _block(self.st, "07:30")
        n = self.st.reprice_export(DAY + "T00:00:00", DAY + "T23:30:00",
                                   lambda bs: None if bs == unpriced else 0.15)
        self.assertEqual(n, 0)
        for bs in (imp, cor, unpriced):
            self.assertEqual(_exp(self.st, bs)[0], 0.12)
        self.assertEqual(_exp(self.st, none), (0.12, None))

    def test_outside_the_span_is_left(self):
        bs = _block(self.st, "06:00")
        self.st.reprice_export(DAY + "T07:00:00", DAY + "T23:30:00", lambda b: 0.15)
        self.assertEqual(_exp(self.st, bs)[0], 0.12)


class TheFingerprints(unittest.TestCase):
    """A rate-only move of the export redraws the day."""

    def test_the_export_rate_moves_the_days_fingerprint(self):
        st = _store()
        bs = _block(st, "06:00", exp_kwh=0.0)                    # no export: the cost cannot move
        before = st.day_fingerprints(DAY + "T00:00:00", DAY + "T23:59:00")
        st._conn.execute("UPDATE blocks SET exp_rate = 0.15 WHERE block_start = ?", (bs,))
        self.assertNotEqual(before, st.day_fingerprints(DAY + "T00:00:00", DAY + "T23:59:00"))

    def test_and_the_global_token(self):
        sys.path.insert(0, os.path.join(_ROOT, "web"))
        import server                                            # noqa: E402
        st = _store()
        bs = _block(st, "06:00", exp_kwh=0.0)
        before = server._blocks_data_version(st)
        st._conn.execute("UPDATE blocks SET exp_rate = 0.15 WHERE block_start = ?", (bs,))
        self.assertNotEqual(before, server._blocks_data_version(st))


class TheEngineReprice(unittest.TestCase):

    def setUp(self):
        self._save = (engine._store, engine._kraken_rate_schedules, engine._export_schedule_covers_history,
                      engine._kraken_current_export_from)
        engine._store = self.st = _store()
        # the stitch: the old Outgoing to midnight, Agile Outgoing (pence) from it
        engine._kraken_rate_schedules = {"export": kraken_rates.RateSchedule(
            [("2025-07-13T23:00:00", DAY + "T00:00:00", 12.0), (DAY + "T00:00:00", None, 15.0)])}
        engine._export_schedule_covers_history = True
        engine._kraken_current_export_from = DAY + "T00:00:00"

    def tearDown(self):
        (engine._store, engine._kraken_rate_schedules, engine._export_schedule_covers_history,
         engine._kraken_current_export_from) = self._save

    def test_a_span_reprices_the_export_since_the_switch(self):
        before, after = _block(self.st, "06:00"), None
        self.st._conn.execute("UPDATE blocks SET block_start = '2026-12-09T23:30:00' WHERE block_start = ?",
                              (_block(self.st, "05:00"),))
        with mock.patch.object(engine, "_export_priced_by_api", lambda: True):
            n = engine._reprice_export("2026-12-09T00:00:00", DAY + "T23:30:00")
        self.assertEqual(n, 1)                                    # 9 Dec 23:30 is the old tariff's: 12p
        self.assertEqual(_exp(self.st, before)[0], 0.15)

    def test_not_where_export_is_priced_by_a_sensor(self):
        bs = _block(self.st, "06:00")
        with mock.patch.object(engine, "_export_priced_by_api", lambda: False):
            self.assertEqual(engine._reprice_export(DAY + "T00:00:00", DAY + "T23:30:00"), 0)
        self.assertEqual(_exp(self.st, bs)[0], 0.12)

    def test_not_before_the_running_agreement_on_an_unstitched_schedule(self):
        """The stitch failed: the schedule is the current tariff's alone, whose published rates reach back."""
        engine._export_schedule_covers_history = False
        old = _block(self.st, "06:00")
        self.st._conn.execute("UPDATE blocks SET block_start = '2026-12-09T06:00:00' WHERE block_start = ?", (old,))
        new = _block(self.st, "07:00")
        with mock.patch.object(engine, "_export_priced_by_api", lambda: True):
            engine._reprice_export("2026-12-09T00:00:00", DAY + "T23:30:00")
        self.assertEqual(_exp(self.st, "2026-12-09T06:00:00")[0], 0.12)
        self.assertEqual(_exp(self.st, new)[0], 0.15)

    def test_the_spans_pass_reprices_export_each_day(self):
        self.st.set_meta(engine._SETTLE_SPANS_KEY, [["2026-12-09T00:00:00", DAY + "T12:00:00"]])
        days = []
        with mock.patch.object(engine, "settle_range", lambda st, lo, hi: {"written": 0}), \
             mock.patch.object(engine, "_reprice_export", lambda lo, hi: days.append((lo, hi)) or 0), \
             mock.patch.object(engine._coord, "admission", lambda name: (engine.ADMIT, None)), \
             mock.patch.object(engine, "_SETTLE_HISTORY_PACE_S", 0):
            asyncio.run(engine._settle_spans_pass())
        self.assertEqual(days, [("2026-12-09T00:00:00", DAY + "T00:00:00"), (DAY + "T00:00:00", DAY + "T12:00:00")])


class PricedByTheSupplier(unittest.TestCase):

    def _with(self, export, mode="cad+api"):
        cfg = {"meters": {"electricity_main": {"meta": {}, "channels": {"import": {}, **(
            {"export": export} if export is not None else {})}},
                          "ev": {"meta": {"sub_meter": True}, "channels": {"export": {}}}}}
        with mock.patch.object(engine, "load_json", lambda path, default=None: cfg), \
             mock.patch.object(engine, "get_data_source_mode", lambda: mode):
            return engine._export_priced_by_api()

    def test_the_choices(self):
        self.assertTrue(self._with({"rate": "sensor.export_rate", "rate_source": "api"}))   # prod's
        self.assertTrue(self._with({}))                                                    # no sensor
        self.assertFalse(self._with({"rate": "sensor.export_rate"}))                       # the sensor's
        self.assertFalse(self._with({}, mode="cad"))                                       # no API


class TheStitch(unittest.TestCase):

    def setUp(self):
        kraken_rates._AGREEMENT_SCHED_CACHE.clear()

    def tearDown(self):
        kraken_rates._AGREEMENT_SCHED_CACHE.clear()

    def test_the_running_agreement_is_reused_not_fetched(self):
        asked = []

        class Client:
            async def get_unit_rates(self, product, tariff, rate_type="standard-unit-rates", **kw):
                asked.append(tariff)
                return [{"valid_from": "2025-07-13T23:00:00Z", "valid_to": None,
                         "value_inc_vat": 12.0, "value_exc_vat": 12.0}]

        running = kraken_rates.RateSchedule([("2026-01-01T00:00:00", None, 15.0)])
        ags = [{"tariff_code": "E-1R-OUTGOING-VAR-24-10-26-B", "valid_from": "2025-07-13T23:00:00Z",
                "valid_to": DAY + "T00:00:00Z"},
               {"tariff_code": "E-1R-AGILE-OUTGOING-19-05-13-B", "valid_from": DAY + "T00:00:00Z",
                "valid_to": "2027-12-10T00:00:00Z"}]
        segs = asyncio.run(kraken_rates.agreement_schedules(
            Client(), ags, kind="rate", product_of=lambda tc: "P",
            reuse={"E-1R-AGILE-OUTGOING-19-05-13-B": running}))
        self.assertEqual(asked, ["E-1R-OUTGOING-VAR-24-10-26-B"])
        self.assertIs(segs[-1][2], running)

    def test_the_refresh_stitches_export_with_its_own_guard(self):
        stitched = kraken_rates.RateSchedule([("2025-07-13T23:00:00", None, 12.0)])
        seen = {}

        async def build(client, ags, *, vat, on_built=None, reuse=None):
            seen.update(n=len(ags), reuse=reuse)
            return stitched
        cur = kraken_rates.RateSchedule([("2026-01-01T00:00:00", None, 15.0)])
        cache = {"export": cur}
        info = {"agreements": [{"tariff_code": "A", "valid_from": "2025-07-13T23:00:00", "valid_to": DAY + "T00:00:00"},
                               {"tariff_code": "B", "valid_from": DAY + "T00:00:00", "valid_to": None}]}
        save = (engine._kraken_discovery, engine._export_schedule_covers_history, engine._kraken_current_export_from)
        try:
            engine._kraken_discovery = {"export": {"tariff_code": "B"}}
            with mock.patch.object(engine, "_agreement_info", lambda ch: info if ch == "export" else {}), \
                 mock.patch.object(kraken_rates, "build_agreement_stitched_schedule", build):
                asyncio.run(engine._stitch_export(cache))
            self.assertIs(cache["export"], stitched)
            self.assertEqual(seen, {"n": 2, "reuse": {"B": cur}})
            self.assertTrue(engine._export_schedule_covers_history)
            self.assertEqual(engine._kraken_current_export_from, DAY + "T00:00:00")
        finally:
            engine._kraken_discovery, engine._export_schedule_covers_history, engine._kraken_current_export_from = save

    def test_the_refresh_asks_for_it(self):
        import inspect
        src = inspect.getsource(engine._refresh_kraken_rate_schedules)
        self.assertIn("await _stitch_export(new_cache)", src)
        self.assertIn("_note_export_agreements(False)", src)


class AtReconcile(unittest.TestCase):

    def setUp(self):
        self._save = (engine._export_schedule_covers_history, engine._kraken_current_export_from)
        engine._export_schedule_covers_history = True

    def tearDown(self):
        engine._export_schedule_covers_history, engine._kraken_current_export_from = self._save

    def _rate(self, main=None, by_api=True, resolved=0.15):
        with mock.patch.object(engine, "_export_priced_by_api", lambda: by_api):
            return engine._export_rate_at_reconcile({"rate": 0.12}, main or {}, DAY + "T06:00:00",
                                                    lambda ch, bs: resolved)

    def test_the_schedule_rate_is_taken(self):
        self.assertEqual(self._rate(), (0.15, True))

    def test_unchanged_is_not_a_repair(self):
        self.assertEqual(self._rate(resolved=0.12), (0.12, False))

    def test_a_sensor_rate_imported_or_corrected_is_kept(self):
        self.assertEqual(self._rate(by_api=False), (0.12, False))
        self.assertEqual(self._rate(main={"source": "imported_v4"}), (0.12, False))
        self.assertEqual(self._rate(main={"rate_corrected": 1}), (0.12, False))

    def test_an_uncovered_half_hour_is_kept(self):
        engine._export_schedule_covers_history = False
        engine._kraken_current_export_from = DAY + "T12:00:00"
        self.assertEqual(self._rate(), (0.12, False))

    def test_the_rerun_asks_it(self):
        import inspect
        self.assertIn("_export_rate_at_reconcile(exp_ch, main,", inspect.getsource(engine._rerun_pass2_for_settled_block))


class TheExportFetch(unittest.TestCase):

    def test_from_the_running_agreement_once_stitched(self):
        info = {"agreements": [{"tariff_code": "A", "valid_from": "2025-07-13T23:00:00", "valid_to": DAY + "T00:00:00"},
                               {"tariff_code": "B", "valid_from": DAY + "T00:00:00", "valid_to": "2027-12-10T00:00:00"}]}
        with mock.patch.object(engine, "_agreement_info", lambda ch: info if ch == "export" else {}):
            self.assertEqual(engine._rate_history_from("export"), "2026-12-09T00:00:00Z")

    def test_GUARD_one_agreement_from_the_history_as_before(self):
        info = {"agreements": [{"tariff_code": "B", "valid_from": DAY + "T00:00:00", "valid_to": None}]}
        st = _store()
        _block(st, "06:00")
        st._conn.execute("UPDATE blocks SET block_start = '2023-06-05T23:00:00'")
        save = engine._store
        try:
            engine._store = st
            with mock.patch.object(engine, "_agreement_info", lambda ch: info if ch == "export" else {}), \
                 mock.patch.object(engine, "_agreement_windows", lambda ch: [("B", DAY + "T00:00:00", None)]), \
                 mock.patch.object(engine, "_reader", lambda: st):
                self.assertEqual(engine._rate_history_from("export"), "2023-06-04T23:00:00Z")
        finally:
            engine._store = save


class OnlyWhatIsMissing(unittest.TestCase):
    """A refresh asks from the newest period held; whole after a day, or on a new client."""

    class Client:
        def __init__(self):
            self.asked = []
            self.data = [{"valid_from": "2026-12-10T00:00:00Z", "valid_to": "2026-12-10T00:30:00Z",
                          "value_inc_vat": 15.0, "value_exc_vat": 15.0, "payment_method": None},
                         {"valid_from": "2026-12-10T00:30:00Z", "valid_to": "2026-12-10T01:00:00Z",
                          "value_inc_vat": 16.0, "value_exc_vat": 16.0, "payment_method": None}]

        async def get_unit_rates(self, product, tariff, rate_type="standard-unit-rates", period_from=None,
                                 period_to=None):
            self.asked.append(period_from)
            return [r for r in self.data if not period_from or (r["valid_to"] or "9") > period_from]

    def _ask(self, c, now):
        return asyncio.run(kraken_rates._unit_rates(c, "P", "T", period_from="2026-12-09T00:00:00Z", now=now))

    def test_the_second_asks_from_the_newest_and_merges(self):
        c = self.Client()
        self.assertEqual(len(self._ask(c, 1000)), 2)
        c.data.append({"valid_from": "2026-12-10T01:00:00Z", "valid_to": "2026-12-10T01:30:00Z",
                       "value_inc_vat": 17.0, "value_exc_vat": 17.0, "payment_method": None})
        got = self._ask(c, 2000)
        self.assertEqual(c.asked, ["2026-12-09T00:00:00Z", "2026-12-10T00:30:00Z"])
        self.assertEqual(sorted(r["value_inc_vat"] for r in got), [15.0, 16.0, 17.0])

    def test_whole_once_a_day(self):
        c = self.Client()
        self._ask(c, 1000)
        self._ask(c, 1000 + kraken_rates._RATES_WHOLE_S + 1)
        self.assertEqual(c.asked, ["2026-12-09T00:00:00Z", "2026-12-09T00:00:00Z"])

    def test_a_new_client_asks_whole(self):
        a, b = self.Client(), self.Client()
        self._ask(a, 1000)
        self._ask(b, 1001)
        self.assertEqual(b.asked, ["2026-12-09T00:00:00Z"])

    def test_the_schedule_builder_uses_it(self):
        c = self.Client()
        for _ in range(2):
            asyncio.run(kraken_rates.build_rate_schedule(c, "P", "E-1R-AGILE-OUTGOING-19-05-13-B",
                                                         vat=kraken_rates.NO_VAT, period_from="2026-12-09T00:00:00Z"))
        self.assertEqual(c.asked, ["2026-12-09T00:00:00Z", "2026-12-10T00:30:00Z"])


if __name__ == "__main__":
    unittest.main()
