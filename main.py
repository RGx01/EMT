"""
main.py
=======
Add-on entry point.

Starts:
  1. HAClient  — connects to HA WebSocket, authenticates
  2. engine_startup() — registers triggers, detects gaps, generates charts
  3. engine_loop_task() — 10-second tick loop (forever)
  4. ha_client.listen() — WebSocket listener (forever)
"""

import asyncio
import logging
import os
import sys

from ha_client import HAClient
from engine import engine_startup, engine_loop_task, kraken_poll_task, setup, DATA_DIR
import web.server as server

# ── Logging setup ─────────────────────────────────────────────────────────────
# run.sh resolves the add-on's `log_level` option into LOG_LEVEL for both Supervised and
# standalone startup, but nothing ever read it — the documented option did nothing. Honour
# it here so "debug mode" means what it says (it also gates operator-only UI affordances;
# see engine.debug_mode).
_LEVEL = getattr(logging, (os.environ.get("LOG_LEVEL") or "info").strip().upper(), None)
logging.basicConfig(
    level=_LEVEL if isinstance(_LEVEL, int) else logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("main")


# A startup completed this recently is not re-run on a reconnect, whatever the cause.
RECONNECT_STARTUP_COOLDOWN_S = 300


def startup_rerun_wanted(ha_was_down: bool, since_startup_s: float) -> bool:
    """Whether a reconnect to Home Assistant re-runs engine_startup.

    Only when HA itself was down (a reconnect attempt was refused) and the last startup
    is not recent. A drop where HA stayed up needs nothing: the listen loop re-subscribes
    state_changed on every reconnect. Re-running the whole startup there (WAL checkpoint,
    discovery, poll) is what hurt: on an SD card a 20 s commit stall held the loop, HA
    dropped the socket, the reconnect re-ran startup, and that stalled the loop ~25 s
    again (soak log, 23 Nov 2026). The cooldown still covers a reconnect storm right
    after a startup (the chart render that used to start them is gone since C, 30 Sep
    2026; a heavy startup remains)."""
    return ha_was_down and since_startup_s >= RECONNECT_STARTUP_COOLDOWN_S


async def main():
    logger.info("Energy Meter Tracker add-on starting")

    # 1 — Initialise engine (dirs, locks)
    setup()

    # 1a — Bind the storage read/write split (workstream A §3.1, §5b).
    # BEFORE both engine_startup() and server.init(): the engine loop starts
    # unconditionally but is inert until configured (ensure_correct_block's
    # first-run gate), so on a fresh install -- or after a main-meter reset --
    # the web server serving the setup wizard is the ONLY reader, and it needs
    # store() from the first request. Runs on the engine thread, which is what
    # establishes the writer's thread affinity. Depends only on DATA_DIR, which
    # setup() has just ensured exists.
    #
    # NB `os` is a LOCAL name in main() -- it is imported inside this function
    # twice further down, so the module-level `os` is shadowed for the whole
    # body and referencing it here would raise UnboundLocalError. Use a
    # distinct name rather than relying on statement order.
    import os as _os
    import store_access
    store_access.bind(_os.path.join(DATA_DIR, "blocks.db"))

    # In standalone mode, also log to file so the UI logs page can read it
    import os
    if os.environ.get("EMT_MODE") == "standalone":
        file_handler = logging.FileHandler(f"{DATA_DIR}/addon.log")
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S"
        ))
        logging.getLogger().addHandler(file_handler)

    # 2 — Connect to HA
    # In supervised mode, check if ha_url/ha_token are set in add-on options
    # (allows supervised users to override the default Supervisor endpoints)
    import os
    if not os.environ.get("EMT_MODE"):
        os.environ["EMT_MODE"] = "supervised"

    ha = HAClient()
    try:
        await ha.connect()
    except Exception as e:
        logger.critical("Failed to connect to Home Assistant: %s", e)
        sys.exit(1)

    # 3 — Run startup sequence (register triggers, gap detection, charts)
    await engine_startup(ha)

    # Register reconnect handler — re-runs startup only when HA itself was down.
    import engine as _eng
    async def on_reconnect(ha_was_down: bool = False):
        since = _eng.seconds_since_startup()
        if not startup_rerun_wanted(ha_was_down, since):
            logger.info("main: HA reconnected (%s, %.0fs since startup) — skipping startup "
                        "re-run (WS re-subscribed)",
                        "HA was down" if ha_was_down else "HA stayed up", since)
            return
        logger.info("main: HA reconnected after an outage — re-running engine startup")
        await engine_startup(ha)
    ha._on_reconnect = on_reconnect

    # 4 — Start Flask config UI + chart server in background thread
    try:
        logger.info("main: initialising web server")
        server.init(DATA_DIR, ha)
        logger.info("main: starting web server")
        server.start()
        logger.info("main: web server started OK")
    except Exception as e:
        logger.critical("main: web server failed to start: %s", e, exc_info=True)
        sys.exit(1)

    # 5 — Run engine loop + WebSocket listener concurrently
    logger.info("Starting engine loop and WebSocket listener")
    import engine as _eng
    try:
        # Launch the poll task as an INDEPENDENTLY-MANAGED background task — NOT
        # awaited in the gather below. engine_startup cancels and relaunches this
        # handle on every config save (to tear down an in-flight backfill before
        # reopening the store). If the task were inside the gather, that cancel
        # would propagate CancelledError to the gather and shut the whole add-on
        # down — observed when a config save (e.g. completing the setup wizard)
        # happens on a running instance in an API mode, where the poll task is a
        # live long-running loop rather than an already-idle no-op. Tracking it
        # via the handle keeps it alive and lets the engine own its lifecycle.
        poll_task = asyncio.ensure_future(kraken_poll_task(ha))
        _eng._kraken_poll_task_handle = poll_task
        # Once per process, like the poll task: engine_startup re-runs on restore.
        lag_task = asyncio.ensure_future(_eng.engine_loop_lag_monitor())
        # The panels' yield from HA's statistics (the solar yield design): idle without a Site sensor
        solar_task = asyncio.ensure_future(_eng.solar_yield_task(ha))
        await asyncio.gather(
            engine_loop_task(ha),
            ha.listen(),
        )
    except asyncio.CancelledError:
        logger.info("Tasks cancelled — shutting down")
    finally:
        # Cancel the independently-managed poll task on shutdown (it's not in the
        # gather above, so it won't be torn down automatically).
        try:
            h = _eng._kraken_poll_task_handle
            if h is not None and not h.done():
                h.cancel()
        except Exception:
            pass
        for _t in (lag_task, solar_task):
            try:
                if not _t.done():
                    _t.cancel()
            except Exception:
                pass
        await ha.close()
        logger.info("Energy Meter Tracker add-on stopped")


if __name__ == "__main__":
    # Redirect stderr to stdout so any silent crashes are captured by the
    # addon log handler rather than disappearing into the void.
    sys.stderr = sys.stdout
    asyncio.run(main())