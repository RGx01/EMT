# How EMT is built

*Reference — describes the code on `dev`. Why it is this way is in
[../history/](../history/); when this page and the code disagree, the code is right and this page is
fixed.*

## The pieces

| Layer | Modules | What it does |
|---|---|---|
| Entry | `main.py`, `run.sh` | `run.sh` picks the mode — supervised when a Supervisor token is present, else standalone (`HA_URL`, `HA_TOKEN` required) — and starts `main.py`, which opens the store, binds the readers (`store_access.bind`), and starts the engine loop and the web server. |
| Engine | `engine.py` | One asyncio loop: Home Assistant's WebSocket, finalising half-hours, the Octopus calls, the settle sweep, the asker, backups. |
| Domain | `settle.py`, `settlement_state.py`, `billing.py`, `iog_cap.py`, `kraken_rates.py`, `vat_calendar.py`, `pricing_segments.py`, `direct_import.py`, `statement_kwh.py`, `agile_bill.py`, `ev_split.py`, `car_first.py`, `carbon.py`, `overview_days.py`, `account_credits.py` | Pure rules: pricing a half-hour, its settlement state, the bill, the 6-hour cap, rate schedules, VAT, the house's Direct import, an Agile statement's kWh and which half-hours take it, the EV split and the car's share on the charts, carbon, the Overview's today-against-yesterday lines, the account's credits on the bill card. No store, no clock. |
| Storage | `block_store.py`, `store_access.py`, `store_types.py` | One SQLite database, `blocks.db`; the schema (`EMT_SCHEMA = 5`); typed readers. |
| Suppliers | `kraken_api_client.py`, `kraken_ingester.py`, `kraken_mini.py`, `agile_public.py`, `suppliers.py` | Kraken's GraphQL and REST APIs — Octopus with an API key, EDF with an email and password, each on its own host (`suppliers.py`); the Home Mini; public Agile prices. |
| Import | `v4import/` | Bringing a v4 database across: the gate, the carry, the transforms, the checks. See [v4-import-and-first-run.md](v4-import-and-first-run.md). |
| Web | `web/server.py`, `web/templates/` | Flask: Jinja pages (each an HTML shell), and JSON routes they fetch from. See [api.md](api.md). A request is ingress only from the Supervisor (`172.30.32.2`) on an add-on install; from anywhere else, or standalone, the ingress headers are dropped (`IngressMiddleware`), and the direct port asks for Home Assistant's sign-in (`web/signin.py`; [api.md](api.md#who-may-ask)). |
| Home Assistant | `ha_client.py` | Reads sensors, their history and live state. **EMT writes nothing to Home Assistant**: it creates no entities, and the client has no call that could. |

## Reading and writing the database

- **The engine's store.** The engine opens one `BlockStore` and is its only user: SQLite's default
  `check_same_thread` refuses it on any other thread.
- **Readers.** Every other thread reads through `store_access.store()`: a `ReadStore` per thread,
  opened `query_only`, exposing only the read methods (generated into `store_types.py` from
  `.build/store_split_baseline.json`). A restore swaps the file and bumps a generation, and each
  thread reopens on its next read.
- **Writes from a page** go to the engine's thread: `_engine_write` / `_engine_call` in
  `web/server.py` run the write on the loop and wait for it. Long background workers (a restore, a
  delete) open their own connection (`_own_store`).
- The database runs in WAL mode with `synchronous=NORMAL`. On an SD card a single commit can stall the
  loop: 2–6 s for about a minute after a restore or an update, and in normal running several times a
  day, mostly at a half-hour rollover, for up to ~26 s. Home Assistant may drop the WebSocket during
  one; EMT reconnects and re-subscribes, and re-runs its startup only if Home Assistant itself was
  down (a reconnect attempt was refused). A writer thread is designed for the stalls and held in
  reserve ([ROADMAP](../ROADMAP.md)).

## The job coordinator

`job_coordinator.py` keeps one manifest, `_MANIFEST`, of the jobs that rewrite history, each with
what it depends on and what it cannot run beside: `live_tick`, `import`, `prune_tombstones`,
`settle_sweep`, `carbon_backfill`, `measured_drain`, `attribution`, `gap_fill`, `iog_split_carve`,
`range_refetch`, `delete`, `restore`. A job is marked `@job(...)` where it is defined; asked to run,
it is admitted, deferred, made to wait or preempted. A paused engine's tick skips rather than queues,
and `drain_tick()` waits out one in flight. The one route that writes outside the coordinator is the
database vacuum (`api_db_vacuum`).

**The coordinator today, from the tools.** The suite asserts these lines against the tools that
produce them (`tests/test_b_design_figures.py`); a PR that moves one updates it here.

- **7 live engine jobs** (`.build/check_job_guards.py`): `run_api_import_job`,
  `_run_settle_history_sweep`, `_run_historical_carbon_backfill`, `run_measured_history_drain`,
  `run_gap_fill_job`, `run_iog_split_carve`, `run_attribution_job`.
- **13 members**, 12/13 registered with the coordinator (`.build/check_job_membership.py`), the live
  tick among them; the one outside is the vacuum.
- **1 bulk route handler** writing on the request thread (`.build/write_inventory.py`):
  `api_db_vacuum`. It rewrites the whole file and takes minutes on a Pi, so it pauses the engine
  rather than hop onto its thread.
- **7 of the 7 live jobs write `blocks`** (`.build/write_scope.py`), so a rule by table would be one
  global lock: conflicts are declared job by job instead.
- **Two jobs take a scope** — a span or a device: `run_attribution_job` and `run_gap_fill_job`. The
  others' `max_blocks`, `limit` and `force` are budgets, not scopes.

How the coordinator came to be, and the figures as they stood then:
[the coordinator record](../history/design/EMT-v5_B_coordinator_design.md).

## The tables

| Table | Holds |
|---|---|
| `blocks` | One row per meter per half-hour: import and export kWh (live and Octopus's settled `imp_kwh_api` / `exp_kwh_api`), the device's grid share (`imp_kwh_grid`), rate, cost, ex-VAT cost, standing charge, carbon, provenance (`source`, `rate_source`). |
| `block_segments` | Each half-hour's priced legs: kWh, rate, band and attribution (house / EV). |
| `measured_cost` | Octopus's bills: each half-hour's cost, label and kWh, and on IOG-SMB the house/EV buckets. |
| `octopus_ask` | What has been asked of Octopus and its state — the asker's record, the hold-back, the re-asked splits left unanswered. |
| `ha_reads` | What Home Assistant reported for each device: live half-hours, and recorder hours kept as hours. A live half-hour ends on the register at its boundary (a straight line between the reads either side) and the next opens from it. |
| `device_sensors` | Each device's primary sensor and its history sensors. |
| `tariff_agreements`, `tariff_prices` | The account's agreements as Octopus states them; their prices, for display. |
| `deleted_ranges` | Tombstones over deleted spans, so nothing refills them unasked. |
| `account_credits`, `account_statements`, `octoplus_events` | The supplier's credits to the account, the statements they were issued on, and the Octoplus events it joined (Saving Sessions, Power Ups, Weekend Happy Hours), fetched once a day — shown under the bill card's Total Bill as the statements list them, never in a half-hour's cost. |
| `solar_yield` | The panels' yield each half-hour, each sensor's kept apart, from Home Assistant's statistics — read by Usage Stats alone, never consumption. |
| `solar_arrays`, `solar_sensors` | The Site's panels as inverters and their strings, each with its yield sensor, history sensors (newest first, an optional use-until) and PV power sensor; an inverter's battery for Live Power, and an archived inverter's date and reason. |
| `config_periods`, `meters`, `meter_channels` | The configuration over time: the site, billing day, timezone, supplier; the meters and their channels, each channel with its chart style (bar colour, rate line, and whether the line starts hidden on the Billing charts). |
| `generation_mix`, `mix_history` | How the region's electricity was made. `generation_mix` is each main-meter half-hour's, kept as long as the half-hour and carried when it is rewritten, a fuel at 0% having no row: Insights weighs it by import. `_backfill_generation_mix` asks for past half-hours with import and none, newest first, four requests a carbon tick (`mix_backfill_state`). `mix_history` is the last 48 hours', for the Overview. |
| `dispatch_slots`, `dispatch_history` | Intelligent Octopus Go's dispatches, as captured. |
| `store_meta`, `kraken_state` | Small keyed state: `written_by`, `emt_schema`, the import audit, home eras, the EV's style, the credits' colour (`credits_style`), the carbon backfill's cursor and the half-hours it has stopped asking for (`carbon_unavailable`: empty from the Carbon Intensity API on three passes at least 12 hours apart, a week old or more; they keep no carbon, and a region change asks again); Octopus's account and discovery state. |

## Checks that keep it this way

`.build/` holds tools the suite runs against committed baselines: the store's read/write split
(`classify_store_methods.py`), the job guards and membership, the write inventory and scope, the
query budgets, reachability (`check_reachability.py`, whose headline the architecture record states),
the GraphQL deprecation and field watch. A change that moves one of these updates its baseline in the
same PR.

**Reachability today: 10 of 1,917 definitions unreachable** (`check_reachability.py`). The suite
asserts this line (`tests/test_b_design_figures.py`): a PR that adds or removes a definition updates it.
The history of the figure is in the [architecture record](../history/design/EMT-v5_architecture.md) §4.

The 10 are kept on purpose (19 Nov 2026, when 30 were removed): `store_access.bind_object_for_tests`
is the tests' one way into the store boundary, and nine `BlockStore` methods are how tests set up or read
back the database around the live code they test — `add_deleted_range`, `append_blocks`,
`get_all_blocks`, `get_blocks_for_utc_range`, `count_meter_rows`, `count_backfilled_blocks`,
`get_measured_cost`, `list_historical_derivations`, and `get_generation_mix`, which the reachability
tool's own tests use as a known-dead case. A new unreachable definition is not one of these.
