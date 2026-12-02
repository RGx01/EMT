"""
What a test needs to turn a v5-created database into a v4-shaped one: v5's marker removed (the
callers do that) and what v5 ADDED that v4 never had — a real v4 database has none of it, and the
importer refuses anything its rules do not name. One list, so a new v5-only table or column is
added here once.
"""

# v5-only, by the change that added it
V5_ONLY_TABLES = ("device_sensors", "ha_reads",                       # device sensors design §2; soft delete §2
                  "sensor_rates",                                      # sensor rate fact design §3
                  "tariff_agreements",                                 # G1 design §2
                  "tariff_prices")                                     # G2 design §3
V5_ONLY_COLUMNS = (("blocks", "imp_sensor_id"), ("blocks", "exp_sensor_id"),   # ... §7
                   ("meter_channels", "bar_color"), ("meter_channels", "rate_line"),   # chart_style.py
                   ("meter_channels", "rate_hidden"),                                # rate line visibility
                   ("blocks", "imp_kwh_grid_oct"), ("blocks", "imp_cost_oct"),   # the car's share
                   ("blocks", "imp_cost_exc_oct"))                                # stored design


# v4's tables v5 no longer has: `reads` (retired 20 Oct 2026), which every v4 database carries.
V4_ONLY_DDL = ("CREATE TABLE IF NOT EXISTS reads (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "captured_at TEXT NOT NULL, meter_id TEXT NOT NULL, channel TEXT NOT NULL, "
               "reading_kwh REAL NOT NULL, rate REAL, block_id INTEGER, "
               "FOREIGN KEY (block_id) REFERENCES blocks(id))",)


def strip_v5_only(conn) -> None:
    for t in V5_ONLY_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {t}")
    for ddl in V4_ONLY_DDL:
        conn.execute(ddl)
    for t, col in V5_ONLY_COLUMNS:
        if col in {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}:
            conn.execute(f"ALTER TABLE {t} DROP COLUMN {col}")
