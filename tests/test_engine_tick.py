"""
The engine's main loop, run (1 Jan 2027).

`_engine_tick` reads the meters, closes each half-hour, and fills what an outage left. Until now the suite read its
source and ran what it calls, never the loop itself: a coverage measurement found none of its lines run.

Here: the real `engine_startup`, database and tick, every ten seconds of a clock the test holds, with a Home Assistant
whose registers are known exactly at every second (`House`). So each half-hour is compared with what was really used,
and the whole with what the registers moved. Nothing reaches the network: a request fails the test.

`AnOrdinaryDay` and the tests so labelled are GUARDs. Those of an outage found the loop losing energy the registers
moved, and hold its mending (1 Jan 2027). `TheseTestsCanFail` breaks the loop on purpose and checks that the comparison
notices.
"""
import asyncio
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import block_store                                # noqa: E402
import engine                                     # noqa: E402
import instance                                   # noqa: E402
from block_store import BlockStore                # noqa: E402

T0 = datetime(2026, 11, 3, 10, 0, 0)
HALF = timedelta(minutes=30)
MAIN, CAR, BATTERY = "electricity_main", "ev_charger", "house_battery"


class _Clock(datetime):
    """`datetime`, whose now() is the test's."""
    at = T0

    @classmethod
    def now(cls, tz=None):
        t = cls.at if tz is None else cls.at.replace(tzinfo=tz)
        return cls(t.year, t.month, t.day, t.hour, t.minute, t.second, t.microsecond, tzinfo=t.tzinfo)

    @classmethod
    def utcnow(cls):
        return cls.now()


def _meta(**kw):
    return dict({"block_minutes": 30, "timezone": "Europe/London", "billing_day": 1, "currency_symbol": "£",
                 "currency_code": "GBP"}, **kw)


CONFIG = {"meters": {
    MAIN: {"meta": _meta(sub_meter=False, site="Test House", power_sensor="sensor.power"),
           "channels": {"import": {"read": "sensor.imp", "rate": "sensor.rate", "standing_charge_sensor": "sensor.sc"},
                        "export": {"read": "sensor.exp", "rate": "sensor.exp_rate"}}},
    CAR: {"meta": _meta(sub_meter=True, parent_meter=MAIN, device="Car", meter_type="ev",
                        device_power_sensor="sensor.car_power"),
          "channels": {"import": {"read": "sensor.car"}}},
    BATTERY: {"meta": _meta(sub_meter=True, parent_meter=MAIN, device="Battery", meter_type="battery",
                            soc_sensor="sensor.soc", inverter_power_sensor="sensor.inverter"),
              "channels": {"import": {"read": "sensor.batt"}}}}}


class House:
    """Home Assistant over a house whose use is known: each half-hour has its own kWh, drawn evenly through it."""
    START = {"sensor.imp": 1000.0, "sensor.exp": 500.0, "sensor.car": 300.0, "sensor.batt": 200.0}
    SENSOR = {MAIN: "sensor.imp", CAR: "sensor.car", BATTERY: "sensor.batt"}
    SHARE = {"sensor.imp": 1.0, "sensor.exp": 0.25, "sensor.car": 0.5, "sensor.batt": 0.2}

    def __init__(self):
        self.down = set()             # entities Home Assistant does not have at present
        self.fixed = {"sensor.sc": "0.5", "sensor.exp_rate": "0.15", "sensor.power": "1500", "sensor.car_power": "7.2",
                      "sensor.soc": "55.5", "sensor.inverter": "-800"}
        self.units = {"sensor.power": "W", "sensor.car_power": "kW", "sensor.inverter": "W"}
        self.replaced = None          # (when, register) of a new import meter

    @staticmethod
    def used(i):
        """The grid kWh of the i-th half-hour from T0."""
        return 1.0 + (i * 7 % 5) * 0.5

    @classmethod
    def between(cls, a, b):
        total, t = 0.0, a
        while t < b:
            i = int((t - T0) // HALF)
            edge = min(b, T0 + (i + 1) * HALF)
            total += cls.used(i) * ((edge - t) / HALF)
            t = edge
        return total

    def register(self, eid, at):
        if eid == "sensor.imp" and self.replaced and at >= self.replaced[0]:
            return self.replaced[1] + self.between(self.replaced[0], at)
        return self.START[eid] + self.SHARE[eid] * self.between(T0, at)

    @staticmethod
    def rate(at):
        return 0.07 if at.hour >= 12 else 0.28

    def get_state(self, eid):
        if eid in self.down:
            return None
        if eid in self.START:
            return "%.6f" % self.register(eid, _Clock.at)
        return "%.4f" % self.rate(_Clock.at) if eid == "sensor.rate" else self.fixed.get(eid)

    def get_attributes(self, eid):
        return {"unit_of_measurement": self.units.get(eid, "kWh")}

    async def get_entity_attributes(self, eid):
        return {"unit_of_measurement": "GBP/kWh"}

    def subscribe_state(self, *a, **k):
        pass

    def __getattr__(self, name):
        async def _none(*a, **k):
            return None
        return _none


def _no_network(*a, **k):
    raise AssertionError("the main loop's tests must not reach the network: %r" % (a[:1],))


class LoopCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        share = os.path.join(self.dir, "share")
        os.makedirs(share)
        _Clock.at = T0
        d = lambda n: os.path.join(self.dir, n)                                       # noqa: E731
        for target, name, value in (
                (engine, "datetime", _Clock), (block_store, "datetime", _Clock),
                (engine, "DATA_DIR", self.dir), (engine, "CONFIG_PATH", d("meters_config.json")),
                (engine, "KRAKEN_CREDS_PATH", d("kraken_credentials.json")), (engine, "BLOCKS_PATH", d("blocks.json")),
                (engine, "BLOCKS_DB_PATH", d("blocks.db")),
                (engine, "SHARE_BACKUP_DIR", os.path.join(share, "energy_meter_tracker_backup")),
                (engine, "_store", None), (engine, "_kraken_client", None), (engine, "_kraken_discovery", None),
                (engine, "_kraken_mini_reader", None), (engine, "_kraken_rate_schedules", {}),
                (engine, "_stored_agreements", None), (engine, "_detected_integrations", {}),
                (engine, "_read_queue", []), (engine, "_last_known_sensor_values", {}), (engine, "_last_ci_fetch", None),
                (engine, "_current_slot_mix", {}), (engine, "_engine_paused", False), (engine, "_engine_ha", None),
                (engine, "_cold_start_complete", False), (engine, "_meter_reset_detected", False),
                (engine, "_battery_check_at", None),
                (instance, "DATA_DIR", self.dir), (instance, "_SHARE_ROOT", share),
                (instance, "LEGACY_SHARE_BACKUP_DIR", os.path.join(share, "energy_meter_tracker_backup")),
                (instance, "get_instance_id", lambda data_dir=None: "engine-tick-test")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("urllib.request.urlopen", _no_network)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        st = BlockStore(engine.BLOCKS_DB_PATH)
        st.insert_config_period(CONFIG, effective_from="2026-01-01T00:00:00")
        st.close()
        self.loop = asyncio.new_event_loop()
        self.addCleanup(self._close)
        self.ha = House()

    def _close(self):
        for t in asyncio.all_tasks(self.loop):
            t.cancel()
        self.loop.run_until_complete(asyncio.sleep(0))
        if engine._store is not None:
            engine._store.close()
        self.loop.close()

    # ── the clock and the process ─────────────────────────────────────────────
    def start(self, at):
        """EMT starts, or starts again: a new process remembers nothing but its database."""
        _Clock.at = at
        engine._cold_start_complete = False
        engine._read_queue.clear()
        engine._last_known_sensor_values.clear()
        engine.setup()
        self.loop.run_until_complete(asyncio.wait_for(engine.engine_startup(self.ha), 30))

    def run_to(self, end, every=10):
        """Tick every ten seconds from the clock to `end`."""
        async def go():
            while _Clock.at + timedelta(seconds=every) <= end:
                _Clock.at += timedelta(seconds=every)
                await engine._engine_tick(self.ha)
        self.loop.run_until_complete(go())

    # ── what was stored ───────────────────────────────────────────────────────
    def rows(self, meter=MAIN):
        return [dict(r) for r in engine._store._conn.execute(
            "SELECT * FROM blocks WHERE meter_id=? ORDER BY block_start", (meter,))]

    def assertWhole(self, first, last, each=0.05, missing=(), total=0.02, meters=(MAIN, CAR, BATTERY)):
        """From `first` up to `last` every half-hour is there once, with what was used in it to `each` kWh (a dict gives
        some their own), and together they are what the registers moved."""
        want, t = [], first
        while t < last:
            if t not in missing:
                want.append(t)
            t += HALF
        for meter in meters:
            eid = self.ha.SENSOR[meter]
            rows = [r for r in self.rows(meter) if r["block_start"] >= first.isoformat()]
            self.assertEqual([r["block_start"] for r in rows], [w.isoformat() for w in want], meter)
            truth = [self.ha.SHARE[eid] * House.between(w, w + HALF) for w in want]
            for r, w, k in zip(rows, want, truth):
                d = each.get(w, 0.05) if isinstance(each, dict) else each
                self.assertAlmostEqual(r["imp_kwh"], k, delta=d, msg="%s %s" % (meter, w))
            self.assertAlmostEqual(sum(r["imp_kwh"] for r in rows), sum(truth), delta=total, msg=meter + ", in all")

    def gap(self, *starts):
        """Half-hours shared out of an outage by a straight line: each is a guess, the sum is not."""
        return {t: 1.5 for t in starts}


def at(h, m=0, s=0, day=0):
    return T0.replace(hour=h, minute=m, second=s) + timedelta(days=day)


class AnOrdinaryDay(LoopCase):

    def setUp(self):
        super().setUp()
        self.start(at(10, 0, 3))

    def test_each_half_hour_has_what_was_used_in_it(self):
        self.run_to(at(16, 3))
        self.assertWhole(at(10, 30), at(16))
        for meter in (MAIN, CAR, BATTERY):
            rows = self.rows(meter)
            for a, b in zip(rows, rows[1:]):            # one ends where the next begins: nothing twice, nothing lost
                self.assertAlmostEqual(a["imp_read_end"], b["imp_read_start"], places=6)

    def test_each_half_hour_is_at_its_own_rate(self):
        self.run_to(at(13, 3))
        for meter in (MAIN, CAR, BATTERY):
            for r in self.rows(meter):
                rate = 0.07 if r["block_start"] >= at(12).isoformat() else 0.28        # cheap from noon
                self.assertAlmostEqual(r["imp_rate"], rate, msg=r["block_start"])
                self.assertAlmostEqual(r["imp_cost"], r["imp_kwh"] * rate, places=5)
        for r in self.rows():
            self.assertAlmostEqual(r["exp_cost"], r["exp_kwh"] * 0.15, places=5)
            self.assertEqual(r["standing_charge"], 0.5)

    def test_a_half_hour_closes_within_two_minutes(self):
        self.run_to(at(10, 29, 55))
        self.assertEqual(self.rows(), [])
        self.run_to(at(10, 32))
        self.assertEqual([r["block_start"] for r in self.rows()], [at(10).isoformat()])

    def test_the_power_the_charge_and_the_devices_are_kept(self):
        self.run_to(at(10, 5))
        q = engine._store._conn.execute
        self.assertEqual({tuple(r) for r in q("SELECT net_kw FROM power_history")}, {(1.5,)})     # the sensor is in W
        self.assertGreater(q("SELECT COUNT(*) FROM power_history").fetchone()[0], 25)             # every tick
        self.assertEqual({tuple(r) for r in q("SELECT meter_id, soc_pct, inverter_kw FROM sub_meter_history")},
                         {(CAR, None, 7.2), (BATTERY, 55.5, -0.8)})

    def test_a_paused_engine_does_nothing(self):
        self.run_to(at(10, 10))
        before = engine._store.load_current_block()
        with mock.patch.object(engine, "_engine_paused", True):
            self.run_to(at(10, 50))
        self.assertEqual(engine._store.load_current_block(), before)
        self.assertEqual(self.rows(), [])
        self.run_to(at(11, 33))                         # and carries on where it was
        self.assertWhole(at(10, 30), at(11, 30), each=self.gap(at(10, 30)), total=1.5)

    def test_one_part_failing_does_not_stop_the_half_hours(self):
        async def _async_boom(*a, **k):
            raise RuntimeError("on purpose")

        def _boom(*a, **k):
            raise RuntimeError("on purpose")
        with mock.patch.multiple(engine, _maybe_daily_share_backup=_boom, _drain_pass2_queue=_boom,
                                 _amend_provisional_sub_meter_blocks=_boom, _tick_carbon_intensity=_async_boom,
                                 _tick_dispatch_capture=_async_boom), \
                mock.patch.object(BlockStore, "append_power_history", _boom), \
                mock.patch.object(BlockStore, "append_sub_meter_history", _boom):
            self.run_to(at(12, 3))
        self.assertWhole(at(10, 30), at(12))


METER = ("sensor.imp", "sensor.exp")
EVERY_METER = METER + ("sensor.car", "sensor.batt")
TWO_HOURS = (at(11), at(11, 30), at(12), at(12, 30), at(13))


class ASensorAway(LoopCase):

    def setUp(self):
        super().setUp()
        self.start(at(10, 0, 3))
        self.run_to(at(11, 20))

    def away(self, until, then, which=EVERY_METER):
        self.ha.down = set(which)
        self.run_to(until)
        self.ha.down = set()
        self.run_to(then)

    def test_within_a_half_hour_nothing_is_lost(self):
        self.away(at(11, 28), at(13, 3))
        self.assertWhole(at(10, 30), at(13))

    def test_over_a_boundary_nothing_is_lost(self):
        """The half-hour closed on the last read before the outage and the next opened where a straight line across the
        outage puts the boundary: what the meter took between the two was in neither."""
        self.away(at(11, 40), at(13, 3))
        self.assertWhole(at(10, 30), at(13), each=self.gap(at(11), at(11, 30)))

    def test_for_two_hours_nothing_is_lost(self):
        """The gap filler took the read carried over from before the outage for the first one after it, filled with
        nothing and cleared its marker; the half-hours that followed were stored as 0 kWh."""
        self.away(at(13, 20), at(15, 3))
        self.assertWhole(at(10, 30), at(15), each=self.gap(*TWO_HOURS))
        for r in self.rows():
            self.assertAlmostEqual(r["imp_rate"], House.rate(datetime.fromisoformat(r["block_start"])), msg=r["block_start"])

    def test_the_meter_alone_away_leaves_the_devices_their_own(self):
        self.away(at(13, 20), at(15, 3), METER)
        self.assertWhole(at(10, 30), at(15), each=self.gap(*TWO_HOURS), meters=(MAIN,))
        self.assertWhole(at(10, 30), at(15), meters=(CAR, BATTERY))         # read all the while: each half-hour its own

    def test_the_log_says_so_once_a_half_hour_and_not_before_two_minutes(self):
        """An ordinary half-hour, waiting a few seconds for its next read, logged the same warning (b2, 2 Jan 2027)."""
        with self.assertLogs("engine", "WARNING") as got:
            engine.logger.warning("assertLogs needs one")
            self.run_to(at(13, 10))
            waits = lambda: [m for m in got.output if "waits for the meter's sensor" in m]      # noqa: E731
            self.assertEqual(waits(), [])
            self.ha.down = set(METER)
            self.run_to(at(13, 31, 50))
            self.assertEqual(waits(), [])
            self.run_to(at(14, 20))
            self.assertEqual(len(waits()), 2)
            self.assertIn(at(13).isoformat(), waits()[0])

    def test_a_restart_while_the_meter_is_away(self):
        """A device Home Assistant has at the start must not fill the meter's gap with nothing."""
        self.ha.down = set(METER)
        self.run_to(at(12, 10))
        self.start(at(12, 12, 3))
        self.away(at(13, 20), at(15, 3), METER)
        self.assertWhole(at(10, 30), at(15), each=self.gap(*TWO_HOURS))

    def test_the_wait_ends_after_twelve_hours(self):
        """The half-hours then close without the meter, and the devices keep theirs."""
        self.ha.down = set(METER)
        self.run_to(at(22, 40))
        self.assertEqual(self.rows()[-1]["block_start"], at(10, 30).isoformat())
        self.run_to(at(0, 3, day=1))
        self.assertGreaterEqual(self.rows()[-1]["block_start"], at(23).isoformat())
        self.assertWhole(at(10, 30), at(0, day=1), meters=(CAR, BATTERY))

    def test_what_is_kept_while_it_waits_stays_small(self):
        self.away(at(17), at(17, 0, 10), METER)
        reads = engine._store.load_current_block()["meters"][CAR]["channels"]["import"]["reads"]
        self.assertLess(len(reads), 70)                                      # of some 340: the last half-hour's are whole

    def test_a_meter_changed_while_away_is_not_booked(self):
        """GUARD: the register fell, so no line is drawn across the outage."""
        self.ha.replaced = (at(12), 5.0)
        self.away(at(13, 20), at(15, 3))
        for r in self.rows():
            self.assertTrue(0 <= r["imp_kwh"] < 4, (r["block_start"], r["imp_kwh"]))

    def test_one_device_away_leaves_the_meter_alone(self):
        self.ha.down = {"sensor.car"}
        self.run_to(at(11, 40))
        self.ha.down = set()
        self.run_to(at(13, 3))
        for r in self.rows():
            if r["block_start"] >= at(10, 30).isoformat():
                t = datetime.fromisoformat(r["block_start"])
                self.assertAlmostEqual(r["imp_kwh"], House.between(t, t + HALF), delta=0.05)
        car = [r["imp_kwh"] for r in self.rows(CAR) if r["block_start"] >= at(10, 30).isoformat()]
        self.assertAlmostEqual(sum(car), 0.5 * House.between(at(10, 30), at(13)), delta=0.02)


class ARestart(LoopCase):

    def setUp(self):
        super().setUp()
        self.start(at(10, 0, 3))

    def test_within_a_half_hour(self):
        self.run_to(at(11, 10))
        self.start(at(11, 15, 3))
        self.run_to(at(13, 3))
        self.assertWhole(at(10, 30), at(13))

    def test_over_a_boundary(self):
        self.run_to(at(11, 27))
        self.start(at(11, 34, 3))
        self.run_to(at(13, 3))
        self.assertWhole(at(10, 30), at(13), each=self.gap(at(11), at(11, 30)))

    def test_in_the_seconds_after_a_boundary(self):
        self.run_to(at(11, 30, 5))
        self.start(at(11, 30, 40))
        self.run_to(at(13, 3))
        self.assertWhole(at(10, 30), at(13))

    MISSED = (at(11), at(11, 30), at(12), at(12, 30), at(13))

    def test_after_missed_half_hours(self):
        self.run_to(at(11, 10))
        self.start(at(13, 40, 3))
        self.run_to(at(15, 3))
        self.assertWhole(at(10, 30), at(15), each=self.gap(at(13, 30), *self.MISSED))
        for meter in (MAIN, CAR, BATTERY):
            self.assertEqual([r["block_start"] for r in self.rows(meter) if r["interpolated"]],
                             [t.isoformat() for t in self.MISSED])

    def test_twice_running_does_not_fill_twice(self):
        self.run_to(at(11, 10))
        self.start(at(13, 40, 3))
        filled = [(r["block_start"], r["imp_kwh"]) for r in self.rows()]
        self.assertEqual(len(filled), 7)
        self.start(at(13, 41, 3))
        self.assertEqual([(r["block_start"], r["imp_kwh"]) for r in self.rows()], filled)

    def test_before_home_assistant_has_the_sensors(self):
        self.run_to(at(11, 10))
        self.ha.down = set(EVERY_METER)
        self.start(at(12, 40, 3))
        self.run_to(at(12, 45))
        self.ha.down = set()
        self.run_to(at(14, 3))
        self.assertWhole(at(10, 30), at(14), each=self.gap(at(11), at(11, 30), at(12), at(12, 30)))

    def test_after_more_than_twelve_hours_the_gap_is_left_empty(self):
        self.run_to(at(11, 10))
        self.start(at(1, 10, 3, day=1))
        self.run_to(at(3, 3, day=1))
        rows = [r for r in self.rows() if r["block_start"] >= at(11).isoformat()]
        self.assertEqual([r["block_start"] for r in rows],
                         [at(1, day=1).isoformat(), at(1, 30, day=1).isoformat(), at(2, day=1).isoformat(),
                          at(2, 30, day=1).isoformat()])
        for r in rows:                                  # none of them holds what the outage used
            t = datetime.fromisoformat(r["block_start"])
            self.assertLessEqual(r["imp_kwh"], House.between(t, t + HALF) + 0.05)
        self.assertFalse(engine._meter_reset_detected)

    def test_a_new_meter_is_noticed(self):
        self.run_to(at(11, 10))
        self.ha.replaced = (at(20), 5.0)
        self.start(at(1, 10, 3, day=1))
        self.run_to(at(2, 3, day=1))
        self.assertTrue(engine._meter_reset_detected)
        for r in self.rows():
            self.assertTrue(0 <= r["imp_kwh"] < 4, (r["block_start"], r["imp_kwh"]))


class TheLoopHeldUp(LoopCase):
    """No restart: the loop itself stood still, as when a computer sleeps."""

    def test_for_two_hours_nothing_is_lost(self):
        self.start(at(10, 0, 3))
        self.run_to(at(11, 10))
        _Clock.at = at(13, 10, 3)
        self.run_to(at(15, 3))
        self.assertWhole(at(10, 30), at(15),
                         each=self.gap(at(11), at(11, 30), at(12), at(12, 30), at(13)))


class TheseTestsCanFail(LoopCase):
    """The loop broken on purpose: `assertWhole` has to notice."""

    def _a_day(self):
        self.start(at(10, 0, 3))
        self.run_to(at(11, 10))
        self.start(at(12, 40, 3))
        self.run_to(at(13, 33))

    def _whole(self):
        self.assertWhole(at(10, 30), at(13, 30), each=self.gap(at(11), at(11, 30), at(12), at(12, 30)), total=0.05,
                         meters=(MAIN,))

    def test_unbroken_it_holds(self):
        self._a_day()
        self._whole()

    def test_a_gap_not_filled(self):
        with mock.patch.object(engine, "build_gap_blocks", lambda *a, **k: []):
            self._a_day()
        self.assertRaises(AssertionError, self._whole)

    def test_a_boundary_not_shared(self):
        with mock.patch.object(engine, "interpolate_value", lambda a, b, when: a):
            self._a_day()
        self.assertRaises(AssertionError, self._whole)

    def test_a_read_dropped(self):
        real = engine.capture_samples
        with mock.patch.object(engine, "capture_samples",
                               lambda ha, b, now: None if 25 <= now.minute < 59 else real(ha, b, now)):
            self._a_day()
        self.assertRaises(AssertionError, self._whole)


class WhoWaitsForTheMeter(unittest.TestCase):
    PRE = {MAIN: {"import": {"ts": at(11).isoformat(), "value": 1003.0}}}

    def ask(self, read="sensor.imp", pre=None, post=None, now=at(12)):
        config = {"meters": {MAIN: {"meta": {}, "channels": {"import": {"read": read} if read else {}}}}}
        with mock.patch.object(engine, "load_config", lambda: config):
            return engine._meter_still_to_read(self.PRE if pre is None else pre, post or {}, config, now)

    def test_a_home_whose_sensor_has_not_read_since(self):
        self.assertTrue(self.ask())

    def test_not_one_without_a_sensor(self):
        self.assertFalse(self.ask(read=None))                       # the supplier's figures or the Mini are its meter

    def test_not_once_it_has_read_nor_with_nothing_to_start_from_nor_after_twelve_hours(self):
        self.assertFalse(self.ask(post={MAIN: {"import": {"ts": at(12).isoformat(), "value": 1004.0}}}))
        self.assertFalse(self.ask(pre={MAIN: {}}))
        self.assertFalse(self.ask(now=at(23, 1)))


if __name__ == "__main__":
    unittest.main()
