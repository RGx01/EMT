# Pricing and settlement

*Reference — describes the code on `dev`. When this page and the code disagree, the code is right and
this page is fixed.*

## Signing in to the supplier

Octopus and EDF both run Kraken, each on its own host (`suppliers.py`). Octopus signs in with an API
key: REST takes it as the Basic username, GraphQL's token comes from `obtainKrakenToken {APIKey}`. EDF
signs in with email and password, because it regenerates its API key and the new one cannot be read
back: `obtainKrakenToken {email, password}` gives a token sent as `Authorization: JWT <token>` on REST
and GraphQL alike, kept across restarts (`kraken_login_token.json`, for that login only).

- The token is renewed before a call when it has under 2 minutes left, so it does not run out partway
  through a reconcile. A token with no expiry in it is reused for 50 minutes.
- A token refused before its expiry — a 401 on REST, `KT-CT-1124`/`KT-CT-1139` on GraphQL — is dropped;
  EDF signs in once more and retries once. If the fresh login is refused, that is a refused login (below).
  If it is accepted and the request is still refused, that call fails alone. Such unplanned sign-ins
  happen at most once in 10 minutes.
- **A refused login is never retried** — not by the hourly discovery retry, not by a restart: the
  credentials file records it (`login_refused`) and the client makes no call. Retrying could lock the
  customer's EDF account. Saving credentials again clears it.
- A rate limit, the GraphQL cooldown, the edge block or a network failure on the login is not a refusal.
- Either supplier's refused credentials show a banner on every page, with no Dismiss, linking to
  Settings' reconnect form (`credentials_refused` on `GET /api/kraken-config`).
- The credentials file (0600, `kraken_credentials.json`) holds the key, or the email and password. It is
  not in EMT's backups or a support file; Home Assistant's own add-on backup copies the data folder,
  so it is in those.

EDF's settled data uses Octopus's older band labels (`OFF_PEAK`, `STANDARD_RATE`), which EMT already
reads. EDF's GoElectric (`…GOELEC…`) is its Intelligent tariff and goes through the same rules as
Octopus's IOG before the cap: `engine._is_intelligent_code` matches `IOG`, `INTELLI` or `GOELEC`, so a
dispatch re-bands a half-hour and EDF's own cost is asked for and settles it. It is not IOG-SMB, so no
6-hour cap. EDF's costs price a planned daytime dispatch off-peak (seen on one account, Dec 2026).

EDF does not publish every product: its export (`EDF_EXPORT_SEG_12M_V2`) answers 404 on the products
API. A 404 on a rate fetch (`kraken_rates.rate_not_published`) reads the rate the account states for that
meter's agreements instead (`build_account_rate_schedule`, one GraphQL call: `electricityAgreements` →
`tariff` → `StandardTariff.unitRate`), and logs once that it did, with no figure. Any other failed fetch
keeps the last-known schedule.

**Agile in your region** (the Overview's card, `agile_public.py`) is Octopus's public prices, for an account
with any supplier: an Octopus account fetches them with its own client, another supplier's with a
credential-free one on Octopus's host (`engine._agile_client`), and its card reads "Octopus Agile". The Home
Mini is looked for on Octopus accounts only. Pages name the supplier where they mean "your supplier"
(`supplier_short` in templates, `EMT.supplierShort` in scripts; "your supplier" with no API).

A direction the account **is on Agile for** shows its own rate schedule on that card, which only the
six-hourly poll rebuilds. So that tomorrow's prices, out about 4pm, reach the card without waiting for the
poll, the same paced ask (from 16:30, 90 minutes apart, four tries) fetches that direction's own tariff from
where its prices stop to 23:00 tomorrow, built with the schedule's VAT, and keeps them in the record's `own`
(a day back at most). `engine.agile_prices` shows them past the schedule's end. Display only: nothing that
prices a half-hour reads them, and the poll's schedule is not changed.

## One rule prices every half-hour

`settle.settle(Facts)` prices a main-meter half-hour from its facts and reads no stored rate or cost.
`engine.settle_half_hour` gathers the facts (`settle_facts`) and writes only the parts that differ:
every block write, the carve, the reconcile, a bill applied and the settle sweep all go through it. A
half-hour you corrected is skipped.

- **The kWh** is Octopus's settled figure once it has one (`imp_kwh_api`), else the live reading; an
  imported half-hour's own.
- **The tariff kind** comes from the half-hour's own agreement (`tariff_kind_at`): *intelligent*,
  *published* or *none*. Published is one leg at the schedule's rate; none is `no_agreement`, priced at
  the configured rate. A config period labelled with a supplier other than the one EMT signs in to
  (`settlement_state.other_supplier`; Octopus where there is no API) is `no_agreement` too, and never
  asked: on an EDF account an EDF-labelled period is the account's own. Where the history was
  recorded with another supplier (a v4 import's, Octopus), a period labelled with the account's
  supplier before its first agreement takes that supplier's label, split at the agreement's start on a
  local midnight (`_close_label_at_first_agreement`; a zero-length agreement is not the first), and
  the account's own half-hourly kWh is read once from its first agreement to where the poll reaches,
  that span re-settled (`_maybe_reread_since_agreement`, marked in `kraken_state`
  `agreement_history_read`). A half-hourly kWh window longer than 28 days is asked in pieces that each
  fit on one page (`get_consumption`, `_CONSUMPTION_CHUNK`), each half-hour kept once: EDF's second page
  repeated half-hours and left others out. A piece whose answer still repeats a half-hour is asked
  again a day at a time (`_CONSUMPTION_RETRY_CHUNK`), with a warning: a supplier paging smaller than
  asked would lose rows inside a piece too. Rates come from the stitched schedule of each agreement —
  import's, and export's where it has more than one agreement (`_stitch_export`: the running agreement
  takes the schedule just fetched, `agreement_schedules(reuse=…)`, so only a closed one is a fetch, once a
  process). An export half-hour is re-priced from it only where the schedule covers it
  (`_export_priced_ok`, as `_agreement_priced_ok` for import). The current tariff's own schedule
  (an account with one agreement, the standing charge) is fetched from a day before the earlier
  of the channel's first agreement and the first half-hour stored (`_rate_history_from`) — not from the
  product's launch, which on Agile is years of half-hours. Export with more than one agreement fetches
  its running tariff's rates from that agreement's start: the stitch has the rest. A refresh asks a
  tariff's unit rates only from the start of the newest period it holds and merges the answer in
  (`kraken_rates._unit_rates`), asking whole once a day and on a new client: a published period does
  not change, only the newest takes its end.
- **The standing charge is matched to its agreement too** (`_standing_by_agreement`, 1 Jan 2027): the running
  tariff's published charge counts from its agreement's start, and each earlier agreement's own, from the
  stored prices (`tariff_prices`), before it. A tariff is on sale before an account joins it, so the published
  charge alone also covered the old tariff's last days, and a half-hour settling just after a switch took the
  new charge. No request is made for it. Where no price is stored the half-hour keeps the charge it has.
  Days already stored wrong are put right by themselves (`_put_standing_days_right`): each poll cycle, once per
  schedule (`standing_checked`), every stored day is compared with its own tariff's charge, and corrected
  where what it holds is another of the account's own tariffs' charges or two days' added together
  (`_standing_mistaken`). Any other figure, and a day with none, is left for the re-fetch. What was corrected
  is kept in `kraken_state` (`standing_corrected`: day, old, new).
- **Fetching an agreement's rates** (`kraken_rates.agreement_schedules`): a closed agreement is cached
  for the process once fetched, and so is one Octopus **refuses** with a 4xx (not 401/403 or 429) — an
  empty schedule, not asked again until a restart. The running agreement
  is fetched at every refresh (v4 #513). An API import builds its segments once a job
  (`import_api_history(segs=…)`), not on every retry of a chunk. An import or a gap fill asks 30
  days at a time (`api_import.CHUNK_DAYS`). A chunk Octopus does not answer halves that for an import
  — 15, then 7, one page of measurements — for the rest of the job (`_import_chunk_after`), so a slow account's import keeps each part that lands.
  Each channel keeps its own top from its first call (`api_import_top_<channel>` in kraken_state,
  cleared on a restart): until a chunk lands a channel has no checkpoint, and the oldest block of any
  source — the other channel's rows — must not become its ceiling.
- **When Octopus's rates feed changes** (21 Nov 2026). The REST products API has no schema to watch, so a
  refresh watches its answers. Records none of which builds a period log `kraken_rest_drift` with the
  fields the first one carries (`kraken_rates._flag_unreadable`). A refresh that answers no rates, or no
  standing charge, for the tariff whose last schedule had periods logs `kraken_rest_drift` once until it
  answers again, and keeps the last-known schedule, as a failed fetch does (`engine._rest_went_empty`);
  the "tariff unsupported" banner is left as it was. A tariff code not priced before still raises it.
- **Economy 7** (BL-102): a two-rate tariff (`E-2R-…`) has no standard rates — Octopus answers 400 —
  so its `day-unit-rates` and `night-unit-rates` are fetched and placed by Octopus's smart-meter rule,
  night **00:30–07:30 UTC** all year (01:30–08:30 in summer; `kraken_rates._E7_*`, the IOG synthesis
  with its window and zone passed). No API gives the times; every account EMT reads half-hourly from
  Octopus has a smart meter. After an API import `check_e7_window` compares the rule with what Octopus
  charged and logs the result; it changes nothing.
- **Dispatches** are asked for every 5 minutes only while the import tariff is Intelligent
  (`_tick_dispatch_capture`); on another tariff the account has no device to ask about.
- **Cost** = Σ legs kWh × rate; `imp_rate` is the blend. Ex-VAT is from the VAT calendar
  (`vat_calendar.py`). Devices are priced on their grid shares at the legs their kWh sits in.

## The band, on an Intelligent tariff

In order — the first that answers wins:

1. **Octopus's settled band** (`settled_band`): on IOG-SMB the carrying bucket's unit rate against the
   day's two rates; elsewhere the bill's label. An `IMPORTED` bill (an import's own cost) is banded by
   its cost ÷ kWh.
2. **v4's sensor rate** for history v4 recorded before it had Octopus's API (`_sensor_band`).
3. **EMT's prediction** (`predicted_band`): a dispatch slot moves the half-hour off-peak above 0.1 kWh;
   then, on a live half-hour, the dispatch lifecycle decides — a completed dispatch with no plan or
   start while EMT was recording is a bump, and peak (under 0.4 kWh completed, it did not run), decided as its completed lands. A
   half-hour with a plan but no start waits 6 hours for its completed (`_RECONCILE_SETTLE_HOURS`); a bump
   has none to wait for, since no plan or start ever arrived after a completed.

The bill wins over the prediction; where they disagree the detail panel notes it (`band_note`).

## The 6-hour cap (IOG-SMB)

- Applies to a half-hour whose **own agreement** is IOG-SMB with the EV-device rates loaded
  (`capped_at`).
- Counts **actual completed charging** per noon→noon cap-day (`iog_cap.cap_usage`): a slot's charge time
  is its energy ÷ the charge power, taken as twice the cap-day's fullest half-hour, so a part-filled
  slot counts the part it charged and the 6 hours can run out mid-slot.
- **Left out of the count** (`cap_excluded`): a bump or boost by its source — including a boost the
  charger itself reports: Ohme's charge-mode select reading Max charge while the charger charges, which
  the capture records as a `boost` row in `dispatch_history` (`_ohme_boost_slot`; settle prices that
  half-hour's EV leg at peak by the same row); a charge whose EV bucket
  Octopus billed at peak; a lifecycle-peak charge outside the guaranteed window, which is a bump — also when
  Octopus bills it off-peak, as it has since IOG-SMB: the bill sets its cost, not what it used of the cap, and
  Octopus planned a full 6 hours after one (26 Dec 2026). Billed off-peak with a plan or a start, it is a smart
  charge and counts. A charge past the 6 hours not yet billed still counts. A charge left out adds no time but still
  sets the charge power (it is passed with `counted` False): taken from what was left, a trickle after a
  bump was the fullest half-hour and counted 30 minutes (29 Nov 2026).
- On a capped half-hour with EV, the cap's four rates price the legs (EV off-peak within the allowance,
  EV peak past it, the house's).
- **Shown** on the Smart Charging card per cap-day, and on the Overview's EV card for today's: the minutes
  counted so far, the minutes Octopus's current plan would charge before the next noon (planned kWh over the
  plan's fullest half-hour), and what is left or over (`server._ev_cap_now`). Both count with
  `server._cap_rows`.

## "Settled" is two events

- **The kWh settles** when Octopus's smart-meter figure arrives (`imp_kwh_api`), a day or two later.
- **The bill settles** when Octopus's cost for the half-hour is applied (`apply_measured_to_block`,
  `rate_source='settled'`), which needs the settled kWh first. The cost is then kWh × Octopus's band
  rate; Octopus's cost decides the band, and a disagreement shows red.
- On a **published** tariff the settled kWh × the agreement's published rate is the bill, at any age
  (`settlement_state._published`).

## Asking Octopus for bills

- **One asker**, `run_measured_history_drain`, fed by `_ask_queue`: settled, not corrected,
  Intelligent, older than 6 hours, within Octopus's two years. Kinds: a bill, a split (an IOG-SMB
  breakdown, where the cached bill is cost-only and a completed dispatch drew — or the half-hour is an
  API import's, which has no dispatch to say), an imported half-hour's own (asked after everything else),
  and a re-ask (below).
  A half-hour with use is one with kWh on the meter **or a settled kWh**: a poll's settled kWh reaches
  `imp_kwh` only at its PASS 2 re-run, seconds after the poll's own ask, so a half-hour the meter had
  at 0 is asked in the same pass (`ask_candidate_facts`), and its answer is held against the settled
  kWh (`get_imp_kwh`). The re-run then settles it from the cached bill.
- Newest first, a page at a time (3 local days of costs, or 48 breakdown half-hours); it stops when
  under 25% of the API allowance is left. Runs with the hourly reconcile (on the 5-minute dispatch tick,
  at most once an hour), after an import, and at the end of every poll cycle — the 6-hourly one and the
  pill's *Retry settlement* — which waits for it (`_drain_after_poll`), so the bills for the kWh it has
  just settled are asked at once.
- **Costs are asked** a local day at a time, then the local month for what the day leaves, then noon
  to noon for what the month leaves (`recover_measurement_costs`). Octopus answers some windows
  that start at a day's midnight with no costs at all, and the same half-hours in a window that
  starts at noon. Breakdowns are asked in runs of under 12 half-hours (`recover_device_breakdown`).
- **Unanswered**: hourly for 2 days, then daily; given up 30 days after the first unanswered ask
  (`abandoned`, red hatched).
- **Hold-back**: a breakdown with no EV where the car is known to have drawn is held and asked again on the
  same backoff; after 28 days EMT's split is kept. Known where a completed dispatch covers the half-hour,
  whatever its figure (Octopus's own record; at a charge's tail it can be a few Wh), or where the largest of
  EMT's split, a bill already cached and an EV meter's grid kWh under a completed dispatch (`emt_ev_at`) is
  over 0.05 kWh — the minimum that keeps a charger register's tick from counting (#277).
- **Re-ask** (19 Dec 2026): Octopus's first IOG-SMB split is not always its last — a night's car can move
  between the half-hours days later, their kWh unchanged — and a cached bill is otherwise not asked again.
  A half-hour whose cached bill is a split with the car in it, fetched before the half-hour was 5 days
  old (`_SPLIT_REASK_DAYS`), is asked once more when it is (kind `reask`); the answer is stored and the
  half-hour re-settled, and its new `fetched_at` ends it. History back to the IOG-SMB agreement is asked
  the same way. Unanswered, it is not asked again and the first split stands (its own record in
  `octopus_ask`, kind `reask`); an answer with no car where the car drew is held, as above.
  The pass's log line counts re-asks apart from bills, with how many came back with a different car
  share (`… N split(s) re-asked (M changed) …`), and the scheduling line counts the pass by kind.

## The Import bill's states (Data Management's heatmap)

From `settlement_state.classify`, drawn by `heatmap_module.html`:

| State | Colour | Means |
|---|---|---|
| `applied` | green | final: Octopus's cost, or settled kWh × a published rate |
| `applied_emt_split` | teal | Octopus's cost, EMT's house/EV split |
| `estimate_dcc` | light amber | settled kWh × rate, Octopus's cost not in yet |
| `estimate_cad` | amber | kWh not settled yet |
| `split_pending` | light amber | an API-imported IOG-SMB half-hour: Octopus's cost is cached, waiting for its House/EV breakdown to settle the band and apply it |
| `overdue`, `differs`, `flagged` | red | not final 9 days after the half-hour (7 after its kWh); Octopus's figures disagreeing; or a flag (the bill's kWh, its VAT, a missing split, devices costing more than the meter) |
| `abandoned` | red, hatched yellow | asked 30 days, no cost — kWh × rate |
| `corrected` | blue | your correction |
| `imported`, `no_agreement`, `none` | grey | imported history (or past Octopus's two years); no Octopus agreement; nothing imported |
| missing | black, hatched | no block for the half-hour, or one with no `imp_kwh` (`block_store._HAS_IMPORT`) |

**Export** has no bill: kWh × the export rate is final once the export kWh settles. A change of
agreements' re-settle re-prices the export of its spans beside settle()'s import (`_reprice_export` →
`BlockStore.reprice_export`, 10 Dec 2026): a switch seen hours after it starts left the export
between at the old tariff's rate for good. Only where export is priced from the supplier
(`_export_priced_by_api`: the API mode, and the channel's "use the supplier API" choice or no rate
sensor); not an imported or corrected half-hour. A settling export half-hour looks its rate up again
on the same terms (`_export_rate_at_reconcile`): elsewhere its stored rate stands, repaired only where
zero. Its states — `applied`,
`waiting`, `overdue`, `no_data` (no export figure, hatched), `no_agreement`, `none`. An imported
half-hour with no export figure is `waiting` until a live one would be `overdue` (7 days + the 2-day
lag), then `no_data`: an import run before Octopus settles the latest export brings those days in with
none, and the settlement poll fills them later.

## The re-fetch

User-driven, on a selection (`run_refetch_preview`, then apply): fetches the span's kWh and bills into
memory (at most 31 days a time), lists only what differs, and on apply — after a `pre-refetch` backup —
writes those half-hours through the asker's own path (`_store_bill` → `apply_measured_to_block`). A
half-hour Octopus does not answer is left as it was: a re-fetch never clears a cost. It asks half-hours
the asker has given up on, and on an Intelligent tariff replaces a correction. Bills are asked for the
half-hours that imported by the settled kWh the same re-fetch read, EMT's own where it read none — so a
half-hour the CAD saw nothing in and Octopus metered 0.001 kWh in is asked at once, and one the CAD saw
0.001 in and Octopus none is not. A half-hour whose
settled kWh the apply writes takes its bill at its PASS 2 re-run, seconds later (the block refuses it
until the kWh is carried in): the apply counts it apart (`after_kwh`), logs it at INFO, and the
heatmap redraws the range 20 s on; only a bill the block refuses for any other reason is
`not_settled`, warned with the reason.

A span that holds a whole day also has each local day's **standing charge** compared with that day's own tariff
(`_refetch_standing`, 1 Jan 2027), from the schedule matched to the agreements — no request, and nothing
compared where the agreements are not known. It is a day's charge, so it is listed a line a day and written
to the whole day; a day whose first charged half-hour is right, which is what the bill reads, is left alone.

## A CSV or PDF bill's cost

A CSV import (PDF bills build CSVs) fills missing half-hours, and leaves held ones — except that a
settled Intelligent half-hour with no bill and no correction, whose CSV kWh is its settled kWh, takes
the CSV's cost as an `IMPORTED` bill, its block untouched; it is then banded from it and reads grey.

## What is stored, and what the bill card shows

A half-hour is stored as it happened: the meter's kWh (Octopus reads to 0.001 kWh) and its cost — the
bill's (`rate_source='measured'`) or `settle()`'s kWh × rate. Every surface but the bill card reads the
stored figures. The bill card (`period_summary` → `_bill_method_breakdown`, and `bill_card.bill_total` for
the Overview's This Bill) is the statement's method: ex VAT summed raw, each line rounded once, VAT on
top — and, on **Agile**, each half-hour's kWh rounded to 0.01 **half to even** before pricing
(`statement_kwh`, 26 Nov 2026). The Agile agreements (the AGILE family by tariff code, Agile Outgoing
included) are read in `billing_context` (`agile_bill`); the import is rounded in `_bill_method_breakdown`, the main
meter's export in `billing._summarise` (`statement_export`). `main_export_raw` and the stored figures stay
the meter's.

Why: a beta tester's Agile statement priced every half-hour at its rate × that kWh — the rule reproduced
all 1,440 of a month's half-hours and its totals — and a battery home's hundreds of few-watt-hour
half-hours a month are charged nothing, so the card read above the statement. An Intelligent
statement prints its kWh rounded half up but charges Octopus's own cost, which EMT stores as it is: the
user's own Mar–Aug 2026 statements match EMT's stored costs within 1p a month, and rounding would move
them away. The help page *How EMT counts* explains the difference to users (`#kept-and-billed`).
The Billing tab's picker labels take the same rounding by the day, and the Overview's This Bill, whose
rows are the meter's, shows a **?** on Agile ([api.md](api.md)); Today and This Year are what was used.

### EV and Home lines on the bill card

The import section shows EV and Home at each rate only for the half-hours the supplier's statement does
(`ev_split.statement_split`, 27 Dec 2026): those on an **IOG-SMB** agreement. The statement of every other
Intelligent tariff, EDF's or Octopus's, has one line per rate, and the `ev` segments EMT holds there are its own,
from the dispatches. `billing._summarise` puts those half-hours whole in `unsplit_by_rate`; with nothing split, the
card prints its plain rate rows. In a period with both, the unsplit rows come first, with no label.

`tariff_agreements` holds the current account's agreements only, so after a change of supplier the old one's
IOG-SMB bills have none. There, the first half-hour outside every agreement with a supplier's House/EV split in
`measured_cost` starts a split run, up to the next agreement held. The totals, the breakdown by meter, the charts
and Usage Stats don't read this.

### Credits and Octoplus events on the bill card

Under the Total Bill, the bill card lists the supplier's credits (`account_credits.card_rows`, added in
`billing_view.credit_rows`; the account credits design, 10 Dec 2026) **as the statements list them**: a
statement lists the credits made since the one before, each with a posted date that can be back-dated, so a
credit is placed on the statement it was issued on — the transaction's `billingDocumentIdentifier` where it
names a statement held, else the first statement issued on or after the day it was made
(`statement_of`; right for 45 of the 46 credits it was tried on, the other made when two were issued on one day) —
and the statement in the bill it **charges for** (`charged_day`, from its `consumptionStartDate` and
`consumptionEndDate`), headed with its issue date. Not by its own `fromDate` and `toDate`: those run from the
last statement to this one and end a few days into the next bill. Octopus leaves the charged dates out of most
statements, so the own dates then stand in, taken the same way: a fortnight before the last day, or the first. A credit on no statement yet sits in the bill
it is dated in, or in the current one once a statement issued after that bill ended is held without it; one older than every statement held, by its posted date; and with no statement held, all by
posted date, which the heading says. Their total and the bill after credits follow; the Total Bill
itself is unchanged — it is what EMT settles against the supplier's bill. The totals quoted away from the card — the
Billing tab's headings and period picker, the Overview's This Bill and This Year — are after credits where the period
has any, and say so (28 Dec 2026). `credit_day` gives a credit one day for all of them, the card, Insights and Usage Stats:
its posted date, kept inside its bill. So a month, quarter or year counts the credits dated in it (1 Jan 2027: until then
one on no statement yet counted on today's date, and December's moved into the new year).
**Corrections** a statement lists —
`REVERSED_ACCOUNT_CHARGE`, a negative or reversed credit — are shown with their sign and not counted: they
correct an earlier statement, and EMT's bill for that period is already right. Titles are the statement's where
Octopus's own differ (`STATEMENT_TITLES`: "Referral reward", "Reversed account charge"), and no account number
is stored (a referral title names the other customer's; `without_account_numbers`, also applied to a database
from 2026.12.7b1 when it is opened). A Weekend Happy Hour credit names its hour: matched, oldest first, to the
oldest joined `WEEKEND_HAPPY_HOUR` event not yet paid with the same reward that ended before the credit was made
(`match_happy_hours`); no match, "hour not found", never a guess. Saving Sessions and Power Ups that took place
in the period are listed with their Octopoints, not netted; the points held now beneath.

**In Usage Stats** (27 Dec 2026) the counted credits are a category of their own, as the standing charge is: "Inc.
credits", Free electricity or All, drawn below the axis and taken off the net in the bars, the table and Running total.
`account_credits.usage_credits` gives each one its `credit_day`, so a bill's bars and its card hold the same credits. Free electricity is told
by the reason code or title (`is_free_electricity`). They are not in a half-hour's cost, a device's or a day row's net:
showing the free hours at 0p was considered and dropped the same day, as EDF's hours cannot be read reliably and the two
suppliers are kept alike.

Fetched once a day (`engine._maybe_fetch_credits`, after the agreements' daily check) into `account_credits`,
`account_statements` and `octoplus_events`, the points into `store_meta` `octoplus_points`: the credits from
`account.transactions` (from a month before the latest held; the first fetch from the first agreement), the
statements from `account.bills` (`STATEMENT`s only; from a month before the first credit held, then from a month
before the latest issued), the events from Octopus's app backend (`kraken_api_client.BACKEND_GRAPHQL_URL`, the Kraken token sent
bare). Each is asked only where the supplier offers it (`suppliers.offers`: Octopus both; EDF its credits and
statements alone, so its free electricity credits come without their hours). An update that asks for more (`_CREDITS_ASK`) asks at once and in full, not a day later. A
failure keeps what is held and warns once until it answers again. A support
file drops a credit's `note`. The bill leaves out a note that is the supplier's own code (EDF's `SMART_CHARGING_SAVINGS…`).

## The car's share on the charts

Octopus splits each Intelligent half-hour's grid import between the car and the house, a day or two
later (IOG-SMB's breakdown, cached in `measured_cost`); the bill card's breakdown always shows that
split. Each device's share of the import is stored by settle() (`settle.device_grid_shares`, written
with the main in one transaction):

- **an account with no EV charger**: the car is reserved first — Octopus's EV once it has split the
  half-hour, else the completed dispatch — and every device shares what is left. That is Octopus's view;
  the pages place the car beside the devices from the main's EV split (`_dispatch_ev_slot_map`,
  `_ev_slot_share`), and there is no switch;
- **an account with an EV charger**: the charger's reading first, then the other devices from what is
  left (`imp_kwh_grid`, the charger's view) — and, on a half-hour Octopus has split (`Facts.split`: its
  breakdown held, the agreement IOG-SMB), Octopus's view beside it (`imp_kwh_grid_oct`, `imp_cost_oct`,
  `imp_cost_exc_oct`): the car at Octopus's EV, the other devices by the same rule with Octopus's car
  reserved (`settle._devices_octopus`). Where the battery charged from the grid beside the car and the two
  meters overlap, the battery is cut, in proportion, to what Octopus's car leaves.

The **EV Split** switch on the Charts page (`car=meter` when off; [api.md](api.md)) chooses which the
Billing day charts and Usage Stats (Devices, HH, Rate brackets, Flow) read: on (the default),
`COALESCE(imp_kwh_grid_oct, imp_kwh_grid)`; off, `imp_kwh_grid` (`usage_view._dev_cols`,
`energy_charts.day_chart_data`). Before Octopus splits a half-hour there is no Octopus view, so the switch
moves nothing on today's half-hours: the main's EV segments then hold EMT's dispatch estimate, which no
page reads for an account with a charger. The Overview card and Insights have no switch and read it on.
Direct import is the main less the devices in whichever view is read (`direct_import`); the half-hour's
kWh and £ are the same in both. In the rate brackets the car in Octopus's view goes over the main's EV
legs' rates, and a device that overshoots one of the main's brackets gives it up from the half-hour's
others (`usage_view._house_brackets`). Where a charger account's sensor history does not reach a
half-hour (no charger row there), the car is the main's EV split — Octopus's, or the dispatch's before it
splits — under the charger's series on every page, as settle() reserved it there
(`usage_view._split_without_charger`).

The settle sweep (version 3) writes Octopus's view over history: on an upgrade, a restored backup and
an imported v4 database. A whole-row rewrite of a device row (a device history rebuild) is re-settled
straight after it (`_settle_written`), which writes both views again. The design and why it is stored,
not worked out on read: [the car's share stored design](../design/EMT-v5_car_share_stored_design.md).
