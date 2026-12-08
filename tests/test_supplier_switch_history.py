"""
A history recorded with another supplier, on an account that has since moved (8 Dec 2026, an EDF
tester's full support file).

The tester was on Octopus until 22 Sep 2026; v4, signed in to Octopus, recorded the history, and
after the switch settled 132 half-hours from 2 Oct to 4 Nov from the meter's own reading. EMT,
signed in to EDF from 4 Dec, re-reads 30 days only, so those stayed red on Data Management's
heatmap, and every config period was labelled EDF back to 2024, so the label check warned daily of
31,477 half-hours "labelled EDF on no EDF agreement".

- The label: a period labelled with the account's supplier before its first agreement takes the
  history's supplier (the v4 import's), split at the agreement's start where it runs past it.
- The kWh: the account's own half-hourly figures are read once from its first agreement to where
  the poll reaches, and that span re-settled.

Discriminating: every test here fails on the parent (the functions are new), but those labelled
GUARD, which pin what must not change.
"""
import asyncio
import inspect
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ask_dry_run as D                     # noqa: E402  (store, discovery, a block helper)
import suppliers                                 # noqa: E402
engine = D.engine

FIRST = "2025-01-01T00:00:00"                    # the first EDF agreement (a UTC site: midnight)
WINS = [("E-1R-EDF_STANDARD_VARIABLE-N", "2024-07-01T00:00:00", "2024-07-01T00:00:00"),   # a blip
        ("E-1R-EDF_EV_FIX_GOELEC_18M_HH-N", FIRST, None)]


class _Client:
    def __init__(self, host):
        self.base_url = host


class _Base(D._Base):

    def setUp(self):
        super().setUp()
        self.st._conn.execute("UPDATE config_periods SET supplier = 'edf'")
        self.st._conn.commit()
        self.st.set_meta("import_audit", {"source": {"supplier": "octopus", "supplier_inferred": True}})
        self.q = [mock.patch.object(engine, "_agreement_windows", lambda d: WINS),
                  mock.patch.object(engine, "_kraken_client", _Client(suppliers.EDF_HOST))]
        for x in self.q:
            x.start()

    def tearDown(self):
        for x in self.q:
            x.stop()
        super().tearDown()

    def periods(self):
        return [(p["effective_from"], p["effective_to"], p["supplier"])
                for p in self.st.config_period_labels()]


class TheFirstAgreement(_Base):

    def test_a_zero_length_agreement_is_not_the_first(self):
        self.assertEqual(engine._first_agreement_start("import"), FIRST)

    def test_the_history_supplier_is_the_v4_imports(self):
        self.assertEqual(engine._history_supplier("edf"), "octopus")

    def test_GUARD_the_accounts_own_supplier_is_no_history_supplier(self):
        self.assertIsNone(engine._history_supplier("octopus"))


class TheLabel(_Base):

    def test_a_period_across_the_first_agreement_is_split_and_its_earlier_part_relabelled(self):
        self._blk("2024-12-01T18:00:00")
        self._blk("2025-06-01T18:00:00")
        self.assertEqual(engine._close_label_at_first_agreement(), 1)
        self.assertEqual(self.periods(), [("2020-01-01T00:00:00", FIRST, "octopus"),
                                          (FIRST, None, "edf")])
        pid = {r[0]: r[1] for r in self.st._conn.execute(
            "SELECT block_start, config_period_id FROM blocks")}
        self.assertNotEqual(pid["2024-12-01T18:00:00"], pid["2025-06-01T18:00:00"])

    def test_a_period_ending_at_the_first_agreement_is_relabelled_whole(self):
        self.st._conn.execute("UPDATE config_periods SET effective_to = ? WHERE id = 1", (FIRST,))
        self.st._conn.execute("INSERT INTO config_periods (id, effective_from, billing_day, block_minutes, "
                              "timezone, supplier) VALUES (2, ?, 1, 30, 'UTC', 'edf')", (FIRST,))
        self.st._conn.commit()
        self.assertEqual(engine._close_label_at_first_agreement(), 1)
        self.assertEqual(self.periods(), [("2020-01-01T00:00:00", FIRST, "octopus"),
                                          (FIRST, None, "edf")])

    def test_the_label_check_no_longer_warns(self):
        self._blk("2024-12-01T18:00:00")
        engine._close_label_at_first_agreement()
        with self.assertNoLogs(engine.logger, "WARNING"):
            engine._log_label_mismatch()

    def test_the_agreements_store_relabels(self):
        self.assertIn("_close_label_at_first_agreement()", inspect.getsource(engine._store_agreements))

    def test_GUARD_an_unknown_history_supplier_leaves_the_label(self):
        self.st._conn.execute("DELETE FROM store_meta WHERE key = 'import_audit'")
        self.st._conn.commit()
        self.assertEqual(engine._close_label_at_first_agreement(), 0)
        self.assertEqual(self.periods(), [("2020-01-01T00:00:00", None, "edf")])

    def test_GUARD_an_octopus_account_on_octopus_history_is_left(self):
        self.st._conn.execute("UPDATE config_periods SET supplier = 'octopus'")
        self.st._conn.commit()
        with mock.patch.object(engine, "_kraken_client", _Client(suppliers.OCTOPUS_HOST)):
            self.assertEqual(engine._close_label_at_first_agreement(), 0)
        self.assertEqual(self.periods(), [("2020-01-01T00:00:00", None, "octopus")])

    def test_GUARD_a_split_off_local_midnight_is_not_made(self):
        self.st._conn.execute("UPDATE config_periods SET timezone = 'Asia/Kolkata'")
        self.st._conn.commit()
        self.assertEqual(engine._close_label_at_first_agreement(), 0)
        self.assertEqual(len(self.periods()), 1)


class _Ingester:
    backfill_days = 30

    def __init__(self, errors=()):
        self.calls = []
        self.errors = list(errors)

    async def poll(self, *, window=None, advance_cursor=True, **kw):
        self.calls.append((window, advance_cursor))
        return {"window": window, "stored": 3, "export_stored": 2, "backfilled": 0,
                "errors": list(self.errors)}


class TheHistoryRead(_Base):

    def setUp(self):
        super().setUp()
        self._blk("2024-12-01T18:00:00")
        self.r = mock.patch.object(engine, "rebuild_devices_after_backfill", mock.AsyncMock())
        self.r.start()

    def tearDown(self):
        self.r.stop()
        super().tearDown()

    def _go(self, ing):
        return asyncio.run(engine._maybe_reread_since_agreement(ing))

    def test_read_once_from_the_first_agreement_cursor_untouched(self):
        ing = _Ingester()
        self._go(ing)
        self.assertEqual(len(ing.calls), 1)
        (lo, hi), advance = ing.calls[0]
        self.assertEqual((lo, advance), (FIRST + "Z", False))
        self.assertEqual(self.st.get_meta(engine._SETTLE_SPANS_KEY)[0][0], FIRST)
        self._go(ing)
        self.assertEqual(len(ing.calls), 1)

    def test_a_failed_read_is_asked_again(self):
        ing = _Ingester(errors=["HTTP 500"])
        self._go(ing)
        self._go(ing)
        self.assertEqual(len(ing.calls), 2)
        self.assertIsNone(self.st.get_kraken_state(engine._AGREEMENT_REREAD_KEY))

    def test_the_poll_reads_it_before_its_own_window(self):
        src = inspect.getsource(engine.kraken_poll_task)
        self.assertLess(src.index("_maybe_reread_since_agreement(ingester)"),
                        src.index("summary = await ingester.poll()"))

    def test_GUARD_an_octopus_account_on_octopus_history_reads_nothing(self):
        ing = _Ingester()
        with mock.patch.object(engine, "_kraken_client", _Client(suppliers.OCTOPUS_HOST)):
            self._go(ing)
        self.assertEqual(ing.calls, [])

    def test_GUARD_a_first_agreement_inside_the_polls_reach_reads_nothing(self):
        ing = _Ingester()
        ing.backfill_days = 4000
        self._go(ing)
        self.assertEqual(ing.calls, [])


if __name__ == "__main__":
    unittest.main()
