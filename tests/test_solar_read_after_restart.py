"""
The first solar read after a restart, right on a half-hour (29 Dec 2026, the user: "the bar has not appeared after 9
minutes"). EMT read at 11:00:00, before Home Assistant had written 10:55's statistics, marked the half-hour done and
did not ask again until 11:32. A pass now counts only for the last half-hour HA has had time to compile.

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


def passes(start, minutes, role="primary"):
    """The times (HH:MM) the task reads the sensor, from `start`, a minute a turn."""
    clock, asked = [_real.fromisoformat(start)], []
    end = clock[0] + timedelta(minutes=minutes)

    class Clock(_real):
        @classmethod
        def now(cls, tz=None):
            return clock[0].replace(tzinfo=timezone.utc)

    async def sync(ha, store, sensor, now=None, yield_fn=None):
        asked.append(now.strftime("%H:%M"))
        return {"five_minute": 0, "hours": 0, "reason": None}

    async def sleep(s):
        clock[0] += timedelta(seconds=s)
        if clock[0] >= end:
            raise _Stop()

    async def ready():
        return None

    with mock.patch.object(engine, "datetime", Clock), mock.patch.object(solar_yield, "sync", sync), \
            mock.patch.object(engine, "_hold_sweep_after_startup", ready), mock.patch.object(engine, "_store", object()), \
            mock.patch.object(engine, "get_store", lambda: None), mock.patch.object(engine, "_engine_ha", object()), \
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
        self.assertEqual(passes("2026-12-29T11:00:00", 40), ["11:00", "11:03", "11:33"])

    def test_two_minutes_in_too(self):
        self.assertEqual(passes("2026-12-29T11:02:00", 35), ["11:02", "11:03", "11:33"])

    def test_GUARD_mid_half_hour_waits_for_the_next(self):
        self.assertEqual(passes("2026-12-29T10:45:00", 25), ["10:45", "11:03"])

    def test_GUARD_a_history_sensor_is_read_once_a_day(self):
        self.assertEqual(passes("2026-12-29T11:00:00", 60, "history"), ["11:00"])


if __name__ == "__main__":
    unittest.main()
