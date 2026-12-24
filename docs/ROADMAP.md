# Roadmap

*What is open, as of 2026.12.7 (10 Dec 2026). Each item says what is wrong or
missing and where it stands; the done history, with every decision's story, is in
[history/ROADMAP-done.md](history/ROADMAP-done.md), and what users see is in the
[changelog](../CHANGELOG.md). Numbers like BL-80 carry over from that record. A PR number written
`EMT-archive#NNN` is in the private pre-release archive.*

*Checked against the code on 9 Dec 2026: an item is here only if the code shows it open.*

## Open

- **EV_BOOST, when Octopus bills it.** Octopus added `EV_BOOST` to its band enums on 28 Sep 2026.
  `bucket_side` books any boost bucket to the EV and logs the first one it sees
  (kraken_api_client.py `bucket_side`), but no reader knows a `boost` band: when one appears in a bill,
  the EV band word and the readers that test an EV band by name (`energy_charts`'s `peak` / `mixed`)
  are the work.
- **`HP_DEVICE`, when Octopus bills it.** Added to the same enums by 2 Nov 2026. Since 21 Nov 2026
  `bucket_side` books any heat-pump bucket (`HP_DEVICE`, `HP_…`, `HP …`, `HEAT PUMP`) to the house,
  before the boost test, and logs the first one it sees; the house's rate and band come from its own
  buckets, the heat pump's only when no other house bucket carried energy (kraken_api_client.py
  `bucket_side`, `_parse_breakdown_node`). Before, a bare `HP_DEVICE` refused the whole half-hour's
  breakdown. Still unseen: whether a heat-pump tariff's bill should price the heat-pump device apart
  from the house, the work when the first log line appears.
- **`timeOfUseUsage`, unprobed** (BL-77 item 3). Kraken added per-band usage
  (`TimeOfUseBandUsageType`, 5 Oct 2026). Whether a domestic IOG account may query it, whether it is
  populated, and whether its band totals match the bill would make it a settlement cross-check. Needs
  an authenticated query on a real account.
- **EDF without a stored password.** EDF signs in with an email and password, which EMT keeps. Kraken runs an OAuth 2.0 server per brand (`auth.edfgb-kraken.energy`,
  `auth.oegb-kraken.energy`) offering the device-code grant, which would let EMT sign in without the
  password — but it is not self-serve: the supplier issues the `client_id`. A request to EDF is drafted;
  nothing to build until one is issued.
- **Credits for EDF, and the hours on the charts.** The bill card's credits (2026.12.7) are Octopus's alone: EDF's
  are very likely read the same way, but stay off (`suppliers.offers`) until one EDF account's answer has been seen
  in a support file from a beta, which looks at them once a day. And Weekend Happy Hours and Saving Sessions, whose hours EMT now holds,
  could be marked on the day charts ([design](design/EMT-v5_account_credits_design.md) §7a, §9).
- **Comparing eras.** Home eras mark the home's changes on the charts; usage, cost and carbon *per
  era*, compared like for like, is not built (history G.1). Designed as *Compare*: a span broken into its
  chapters, laid over January to December ([design](design/EMT-v5_compare_design.md)).
- **The writer thread, held in reserve** (A.1). On an SD card single commits stall the loop 2–6 s for
  about a minute after a restore or an update, and — the soak of 21–23 Nov 2026 showed — in normal
  running too: several a day, mostly at a half-hour rollover, up to ~26 s. Nothing is lost; a
  reconnect no longer re-runs startup on top of one unless Home Assistant was down. A writer thread is
  designed ([design/EMT-v5_A1_writer_thread_design.md](design/EMT-v5_A1_writer_thread_design.md)), not
  built; the stall was accepted on 5 Oct 2026, and again for the first release.

## Built, waiting on real data

Each is built and tested against fixtures; the first real account or support file to exercise it is the
check.

- **Economy 7** (BL-102): no tester is on it yet; the first account's import log (`Economy 7: …`) shows
  whether the 00:30–07:30 UTC night matches what Octopus charged.
- **Ohme** (#266): boosts are recorded from the official integration's charge-mode select; not yet seen
  on a real charger.
- **EDF's long consumption reads** (#301, #302): a read that repeats a half-hour is asked again a day at
  a time, with a warning. A production support file showed EDF's second page was the cause and the
  repeat guard has not fired; a later one should still show no `repeated` warning.
- **The "now" line** (#312, #313): seen live only on 2026.12.5b1, where Span placed it past the month's
  bar (fixed in #313, not yet seen live); the daily bar and the Billing tab's chart for today checked only
  with a faked clock.

## Open questions

- **Per-request reads or a summary?** Is computing each view from the half-hours on request cheap
  enough on a Pi, or should the writer keep a period summary? Measured so far: a month's bill 0.42 s, a
  year's 4.8 s at p50 on the Pi under load (4 Oct 2026); no summary built.
- **The test suite's shape.** It was carried from v4 and has grown to ~6,200 tests; whether to rebuild
  parts of it against the API rather than the store is undecided.
