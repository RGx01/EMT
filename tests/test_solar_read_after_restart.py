"""
The first solar read after a restart, right on a half-hour (29 Dec 2026, the user: "the bar has not appeared after 9
minutes"). EMT read at 11:00:00, before Home Assistant had written 10:55's statistics, marked the half-hour done and
did not ask again until 11:32. A pass now counts only for the last half-hour HA has had time to compile.

And when each half-hour is read (30 Dec 2026, the user: "why does it take 3 minutes"): half a minute after it ends,
then each minute until it is held, for five minutes at most.

Drives engine.solar_yield_task itself on a clock its own sleeps move. Discriminating, except where labelled GUARD.
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime as _real, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine                                 # noqa: E402
import solar_yield                            # noqa: E402


class _Stop(BaseException):
    """Out of the task's endless loop, past its `except Exception`."""


def passes(start, minutes, role="primary", ready_s=10, reason=None):
    """The times (HH:MM:SS) the task reads the sensor, from `start`. Home Assistant has a half-hour `ready_s` seconds
    after it ends (None: never); `reason` is what each read answers."""
    clock, asked, held = [_real.fromisoformat(start)], [], [None]
    end = clock[0] + timedelta(minutes=minutes)

    class Clock(_real):
        @classmethod
        def now(cls, tz=None):
            return clock[0].replace(tzinfo=timezone.utc)

    async def sync(ha, store, sensor, now=None, yield_fn=None):
        asked.append(now.strftime("%H:%M:%S"))
        if ready_s is not None and reason is None:
            end_ = solar_yield.half_hour_floor(now - timedelta(seconds=ready_s))
            held[0] = (end_ - timedelta(minutes=30)).isoformat()
        return {"five_minute": 0, "hours": 0, "reason": reason}

    class Store:
        def solar_yield_latest(self, source, sensor=None):
            return held[0]

    async def sleep(s):
        clock[0] += timedelta(seconds=s)
        if clock[0] >= end:
            raise _Stop()

    async def ready():
        return None

    with mock.patch.object(engine, "datetime", Clock), mock.patch.object(solar_yield, "sync", sync), \
            mock.patch.object(engine, "_hold_sweep_after_startup", ready), mock.patch.object(engine, "_store", object()), \
            mock.patch.object(engine, "get_store", Store), mock.patch.object(engine, "_engine_ha", object()), \
            mock.patch.object(engine, "_engine_paused", False), \
            mock.patch.object(engine, "_solar_yield_sensors", lambda: [("sensor.pv", role)]), \
            mock.patch.object(asyncio, "sleep", sleep):
        try:
            asyncio.run(engine.solar_yield_task(None))
        except _Stop:
            pass
    return asked


class TheFirstRead(unittest.TestCase):

    def test_on_the_half_hour_is_read_again_once_it_is_ready(self):
        self.assertEqual(passes("2026-12-29T11:00:00", 40), ["11:00:00", "11:00:30", "11:30:30"])

    def test_seconds_in_too(self):
        self.assertEqual(passes("2026-12-29T11:00:20", 35), ["11:00:20", "11:00:30", "11:30:30"])

    def test_mid_half_hour_waits_for_the_next(self):
        self.assertEqual(passes("2026-12-29T10:45:00", 25), ["10:45:00", "11:00:30"])

    def test_GUARD_a_history_sensor_is_read_once_a_day(self):
        self.assertEqual(passes("2026-12-29T11:00:00", 60, "history"), ["11:00:00"])


class EachHalfHour(unittest.TestCase):

    def test_is_read_half_a_minute_after_it_ends_wherever_the_task_started(self):
        for start in ("2026-12-29T10:45:07", "2026-12-29T10:45:41"):
            self.assertEqual(passes(start, 50)[1:], ["11:00:30", "11:30:30"], start)

    def test_is_asked_for_each_minute_until_home_assistant_has_it(self):
        self.assertEqual(passes("2026-12-29T10:45:00", 30, ready_s=100), ["10:45:00", "11:00:30", "11:01:30", "11:02:30"])

    def test_is_given_up_after_five_minutes(self):
        self.assertEqual(passes("2026-12-29T10:45:00", 40, ready_s=None),
                         ["10:45:00"] + ["11:0%d:30" % m for m in range(6)])

    def test_a_sensor_without_statistics_is_asked_once(self):
        self.assertEqual(passes("2026-12-29T10:45:00", 40, reason="no_statistics"), ["10:45:00", "11:00:30"])


if __name__ == "__main__":
    unittest.main()
