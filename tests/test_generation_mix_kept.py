"""
Insights' "Grid generation mix this period" is the period's (1 Jan 2027, the user: "it doesn't change if you use month
or year and it disappears if you use a previous period").

A half-hour's mix hangs off its row's id, and settlement rewrites the row (INSERT OR REPLACE), so the mix went with the
old one: in a month of history only the unsettled last day had any. It is carried now, and the past is asked for.

Each test fails on the parent tree, but those labelled GUARD.
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import engine                                                                        # noqa: E402
from block_store import BlockStore                                                   # noqa: E402

A = [{"fuel": "wind", "perc": 60.0}, {"fuel": "gas", "perc": 40.0}, {"fuel": "coal", "perc": 0}]
B = [{"fuel": "wind", "perc": 100.0 / 5}, {"fuel": "solar", "perc": 80.0}]
NOW = datetime(2026, 12, 31, 12, 5)


class _Store(unittest.TestCase):

    def setUp(self):
        self.st = BlockStore(":memory:")
        with self.st._conn as c:
            c.execute("INSERT INTO config_periods (billing_day, block_minutes, timezone, currency_symbol, currency_code, "
                      "effective_from) VALUES (1, 30, 'UTC', '£', 'GBP', '2023-01-01')")
            self.cp = c.execute("SELECT id FROM config_periods").fetchone()[0]
            c.execute("INSERT INTO meters (meter_id, config_period_id, is_sub_meter, postcode_prefix) "
                      "VALUES ('electricity_main', ?, 0, 'SW1A')", (self.cp,))

    def block(self, start, kwh=1.0, mix=None):
        with self.st._conn as c:
            c.execute("INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, exp_kwh) "
                      "VALUES (?, ?, 'electricity_main', ?, ?, 0)", (start, start, self.cp, kwh))
        if mix:
            self.st.upsert_generation_mix(self.st.get_block_id(start), mix)

    def mix(self, start):
        return {m["fuel"]: m["perc"] for m in self.st.get_generation_mix(self.st.get_block_id(start))}


class TheMixIsKept(_Store):

    def test_a_rewritten_half_hour_keeps_its_mix(self):
        self.block("2026-12-30T10:00:00", mix=A)
        old = self.st.get_block_id("2026-12-30T10:00:00")
        self.st.append_block_replace(self.st.get_block_dict_by_start("2026-12-30T10:00:00"))
        self.assertNotEqual(self.st.get_block_id("2026-12-30T10:00:00"), old)          # it is a new row
        self.assertEqual(self.mix("2026-12-30T10:00:00"), {"wind": 60.0, "gas": 40.0})
        self.assertEqual(self.st._conn.execute("SELECT COUNT(*) FROM generation_mix").fetchone()[0], 2)

    def test_a_rewrite_gives_no_mix_to_one_without(self):
        """GUARD"""
        self.block("2026-12-30T10:00:00")
        self.st.append_block_replace(self.st.get_block_dict_by_start("2026-12-30T10:00:00"))
        self.assertEqual(self.mix("2026-12-30T10:00:00"), {})


class TheAverage(_Store):

    def test_a_fuel_absent_from_a_half_hour_counts_as_none_of_it(self):
        self.block("2026-12-30T10:00:00", 3.0, A)
        self.block("2026-12-30T10:30:00", 1.0, B)
        got = {m["fuel"]: m["perc"] for m in self.st.get_generation_mix_for_range("2026-12-30", "2026-12-31")}
        self.assertEqual(got, {"wind": 50.0, "gas": 30.0, "solar": 20.0})              # (60×3+20)/4, 40×3/4, 80/4

    def test_how_much_of_the_import_it_covers(self):
        self.block("2026-12-30T10:00:00", 3.0, A)
        self.block("2026-12-30T10:30:00", 1.0)
        self.assertEqual(self.st.get_generation_mix_coverage("2026-12-30", "2026-12-31"), (3.0, 4.0))
        self.assertEqual(self.st.get_generation_mix_coverage("2025-12-30", "2025-12-31"), (0.0, 0.0))


class ThePastIsFetched(_Store):

    def setUp(self):
        super().setUp()
        self.asked, self.have = [], lambda key: A
        for name, val in (("_store", self.st), ("_get_postcode", lambda: "SW1A"),
                          ("_fetch_generation_mix_range", self.fetch)):
            p = mock.patch.object(engine, name, val)
            p.start()
            self.addCleanup(p.stop)

    def fetch(self, oc, frm, to):
        self.asked.append((oc, frm, to))
        t, end = datetime.strptime(frm, "%Y-%m-%dT%H:%MZ"), datetime.strptime(to, "%Y-%m-%dT%H:%MZ")
        out = {}
        while t < end:
            k = t.strftime("%Y-%m-%dT%H:%M")
            if self.have(k):
                out[k] = self.have(k)
            t += timedelta(minutes=30)
        return out

    def tick(self, now=NOW):
        return asyncio.run(engine._backfill_generation_mix(now))

    def test_newest_first_a_few_requests_a_tick_to_the_first_half_hour(self):
        days = ["2026-12-30", "2026-12-01", "2026-06-01", "2025-06-01", "2024-06-01", "2023-06-10"]
        for d in days:
            self.block(d + "T10:00:00")
        self.assertEqual(self.tick(), 4)
        self.assertEqual(len(self.asked), 4)                                           # and then it waits for the next
        self.assertTrue(self.mix("2025-06-01T10:00:00"))
        self.assertFalse(self.mix("2024-06-01T10:00:00"))
        self.assertEqual(self.tick(), 2)
        self.assertEqual([to[:10] for _, _, to in self.asked], days)                   # nothing asked where none is missing
        for _, frm, to in self.asked:
            self.assertEqual(datetime.strptime(to, "%Y-%m-%dT%H:%MZ") - datetime.strptime(frm, "%Y-%m-%dT%H:%MZ"),
                             timedelta(days=13))
        self.tick()
        self.assertEqual(len(self.asked), 6)
        self.assertEqual(self.st.get_meta("mix_backfill")["left"], 0)

    def test_what_the_source_lacks_is_left_and_not_asked_for_again(self):
        self.block("2026-12-20T10:00:00")
        self.block("2026-12-20T10:30:00")
        self.have = lambda key: None if key == "2026-12-20T10:00" else A
        self.assertEqual(self.tick(), 1)
        self.assertEqual(self.st.get_meta("mix_backfill")["left"], 1)
        for h in (1, 30, 60):
            self.tick(NOW + timedelta(hours=h))
        self.assertEqual(len(self.asked), 1)
        self.block("2026-12-31T20:00:00")                                              # EMT was down: a new one lacks it
        self.assertEqual(self.tick(NOW + timedelta(hours=90)), 1)
        self.assertTrue(self.mix("2026-12-31T20:00:00"))

    def test_a_failed_request_is_made_again(self):
        self.block("2026-12-20T10:00:00")
        with mock.patch.object(engine, "_fetch_generation_mix_range", side_effect=OSError("down")):
            self.assertEqual(self.tick(), 0)
        self.assertEqual(self.tick(), 1)

    def test_only_half_hours_with_import_in_a_known_region(self):
        self.block("2026-12-20T10:00:00", kwh=0)
        self.block("2026-12-20T11:00:00", mix=B)
        self.tick()
        self.assertEqual(self.asked, [])
        self.assertEqual(self.mix("2026-12-20T11:00:00"), {"wind": 20.0, "solar": 80.0})  # one that has a mix keeps it

    def test_a_restore_while_it_asks_is_not_written_to(self):
        self.block("2026-12-20T10:00:00")
        other = BlockStore(":memory:")

        def swap(*a):
            engine._store = other
            return self.fetch(*a)
        with mock.patch.object(engine, "_fetch_generation_mix_range", swap):
            self.assertEqual(self.tick(), 0)
        self.assertEqual(other.get_meta("mix_backfill", {}), {})

    def test_a_new_region_looks_again(self):
        self.st.set_meta("mix_backfill", {"left": 5, "checked": NOW.isoformat()})
        self.st.rearm_carbon_backfill()
        self.assertEqual(self.st.get_meta("mix_backfill"), {})

    def test_what_a_beta_left_is_asked_for_again(self):
        """2027.1.1-b5 to b7 took a new year's half-hours as missing at the source, and were done with them."""
        self.block("2025-01-01T10:00:00")
        self.st.set_meta("mix_backfill_state", {"left": 1, "checked": NOW.isoformat()})
        self.assertEqual(self.tick(), 1)


class TheAnswerRead(unittest.TestCase):

    def test_the_mix_by_half_hour_without_the_models_glitches(self):
        raw = [{"from": "2023-06-10T00:00Z", "intensity": {"forecast": 80, "index": "low"}, "generationmix": A},
               {"from": "2023-06-10T00:30Z", "intensity": {"forecast": 0, "index": "low"},
                "generationmix": [{"fuel": "solar", "perc": 97.0}]},
               {"from": "2023-06-10T01:00Z", "intensity": {"forecast": 80, "index": "low"}, "generationmix": []}]
        with mock.patch.object(engine, "_fetch_carbon_range_entries", return_value=raw):
            self.assertEqual(engine._fetch_generation_mix_range("SW1A", "a", "b"), {"2023-06-10T00:00": A})


class OverANewYear(unittest.TestCase):
    """The API answers a request that runs into the next year only up to 31 December 23:00, and begins an answer a
    half-hour before its start: both seen on 1 Jan 2027, and stood in for here."""

    def api(self, postcode, frm, to):
        self.asked.append((frm, to))
        a, b = (datetime.strptime(x, "%Y-%m-%dT%H:%MZ") for x in (frm, to))
        if a == b:
            raise OSError("HTTP 400")
        b = min(b, datetime(a.year, 12, 31, 23, 29))
        t, out = a - timedelta(minutes=30), []
        while t <= b:
            out.append({"from": t.strftime("%Y-%m-%dT%H:%MZ"), "intensity": {"forecast": 80, "actual": 80}, "generationmix": A})
            t += timedelta(minutes=30)
        return out

    def ask(self, frm, to, fetch=None):
        self.asked = []
        import io
        import json

        def urlopen(req, timeout=0):
            p = req.full_url.split("/regional/intensity/")[1].split("/")
            return io.BytesIO(json.dumps({"data": {"data": self.api(p[3], p[0], p[1])}}).encode())
        with mock.patch("urllib.request.urlopen", urlopen):
            return (fetch or engine._fetch_generation_mix_range)("SW1A", frm, to)

    def test_every_half_hour_either_side(self):
        for fetch in (engine._fetch_generation_mix_range, engine._fetch_carbon_intensity_range):
            got = self.ask("2024-12-20T00:00Z", "2025-01-02T00:00Z", fetch)
            t = datetime(2024, 12, 20)
            while t < datetime(2025, 1, 2):
                self.assertIn(t.strftime("%Y-%m-%dT%H:%M"), got)
                t += timedelta(minutes=30)

    def test_the_last_half_hour_of_a_year(self):
        self.assertIn("2025-12-31T23:30", self.ask("2025-12-19T00:00Z", "2026-01-01T00:00Z"))

    def test_one_request_inside_a_year(self):
        """GUARD: as before."""
        self.ask("2024-06-01T00:00Z", "2024-06-14T00:00Z")
        self.assertEqual(self.asked, [("2024-06-01T00:00Z", "2024-06-14T00:00Z")])


class ThePage(unittest.TestCase):

    def setUp(self):
        with open(os.path.join(_ROOT, "web", "templates", "insights.html"), encoding="utf-8") as f:
            self.page = f.read()

    def test_every_fuel_is_named(self):
        """The list was cut at six, in an order with gas seventh, so a period with every fuel would not name gas."""
        self.assertNotIn("sorted.slice(0, 6)", self.page)

    def test_it_says_how_much_it_covers(self):
        self.assertIn("covEl.style.display = cov != null && cov < 99 ? '' : 'none';", self.page)

    def test_a_part_filled_period_is_not_compared_in_words(self):
        self.assertIn("Math.min(d.mix_coverage_pct || 0, c.mix_coverage_pct || 0) >= 90", self.page)

    def test_the_period_compared_has_its_figures(self):
        self.assertIn("_renderMixBar(cmpData.generation_mix, 'mix-bar-cmp', 'mix-bar-cmp-legend');", self.page)
        self.assertIn('id="mix-bar-cmp-legend"', self.page)


if __name__ == "__main__":
    unittest.main()
