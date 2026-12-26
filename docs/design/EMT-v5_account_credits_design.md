# Credits and Octoplus events on the bill

*Design — 10 Dec 2026, asked for by the user the same day, and built the same day (#332). Revised the same
evening against the user's statements (§2a): a credit is placed on the **statement** it was issued on, not by
the date it was posted. The Billing tab's Bill Summary shows the credits Octopus gave in each bill period,
each Weekend Happy Hour credit with the weekend hour it was for, and the Saving Sessions taken part in.*

## 1. Why

The user, 10 Dec 2026:

> Can we see credits made to users accounts for things like octopoints converted to credits, free
> electricity awards etc? … I'd like to see the credits on billing charts summary in the period for which
> they were paid along with the dates of the weekends the credits were for.

EMT prices every half-hour and settles it against Octopus's bill, but the bill is not what the account pays:
Octopus credits the account for Weekend Happy Hours, gestures, Octopoints turned into money and the like,
and none of it reaches EMT. A Weekend Happy Hour is also the user's own choice of hour, and a credit arrives a
week or two later with nothing on it to say which hour it paid for.

## 2. What Octopus gives (a read-only probe, 10 Dec 2026)

`.build/probe_account_credits.py` asked the user's account, signed in with the API key as EMT is. What it
found:

| Question | Host | With an API key | What it holds |
|---|---|---|---|
| `account.transactions` | Kraken (`api.oegb-kraken.energy`) | **yes** | every charge, credit and payment: posted date, created, title, note, reason code, net / tax / gross pence |
| `loyaltyPointsBalance` | Kraken | **yes** | the Octopoints held now and their worth |
| `loyaltyPointLedgers` | Kraken | **refused** (Unauthorized) | points earned and spent — not readable |
| `account.campaigns`, `customerFlexibilityCampaignEvents` | Kraken | yes | campaigns (mostly marketing); no Weekend Happy Hour events |
| `savingSessions.account.joinedEvents` | **Octopus's backend** (`api.backend.octopus.energy`) | **yes**, the Kraken token carried over **bare** — `JWT <token>`, EMT's own form, is refused (`OE-0102`) | every event joined: `TURN_DOWN` (Saving Sessions), `TURN_UP` (Power Ups), `WEEKEND_HAPPY_HOUR` — start, end, status, `rewardGivenInPence`, `rewardGivenInOctoPoints`, `energyUsedInKwh` |

On the user's account (figures not kept here): 18 credits in 400 days — 16 `WEEKEND_HAPPY_HOUR`, one
`CUSTOMER_SERVICE_GESTURE` (its note says why), one `REVERSED_ACCOUNT_CHARGE` (a re-bill entry, negative); and
80 joined events, 16 of them Weekend Happy Hours whose `rewardGivenInPence` match the 16 credits one for one,
to the penny, and total the same. A credit is posted some days to two weeks after its hour (`postedDate` can
be earlier than `createdAt`), sometimes two on one date.

The backend is Octopus's app API, not its documented one — the Home Assistant integration and Predbat read
it the same way. It can change without notice (§7).

## 2a. Seen against the statements (10 Dec 2026)

The first beta fetch (2026.12.7b1) read 47 credits back to September 2024 and the 80 events. The user: "we need
to compare the credits with bills as they don't match". Their statements (Aug 2024 – Nov 2026, kept locally)
showed why:

- **A statement lists the credits made since the last one**, under "We have credited you", each with its posted
  date — and a posted date is often back-dated. The Sept 2026 statement, issued 8 Oct, lists six Weekend Happy
  Hour credits posted 8 Sep – 4 Oct: the two posted 4 Oct were made on 8 Oct, the statement's day. Placed by
  posted date (§3 as first built), those two fell in October's bill period instead.
- **The rule that matches every statement**: a credit is on the first statement issued on or after the day it
  was made. Tried on the four statements Aug – Nov 2026, it gives each one's credits exactly — 2, 6, 6 and 2
  Weekend Happy Hour credits, to the penny.
- **Statements list corrections among the credits.** A "Reversed account charge" with a plus, and a "Reversed
  electricity charge" with a minus — an earlier month's export credit, reversed and billed again:
  `REVERSED_ACCOUNT_CHARGE`, which the first build left out entirely.
- **A referral credit's title carries the other customer's account number** ("Credit for referring A-…"); the
  statement prints "Referral reward".
- **Free electricity sessions are not in the joined events** (no `TURN_UP` on this account): their 22
  `FREE_ELECTRICITY_REWARD` credits show by date, without an hour.

## 2b. What a statement's dates are (10 Dec 2026, after 2026.12.7b2)

The user, on b2: the bill for 3 Oct – 2 Nov had eight credits where the statement has six. Two mistakes:

- **No statements were held.** The daily ask is one gate for everything, and b1 had used the day, so b2 placed
  credits by posted date until the next. An update that asks for more now asks at once, and in full
  (`_CREDITS_ASK`): the daily ask reaches back a month, so an older credit would never have had its
  `billing_document_id`, nor a credit older than the latest 24 bills its statement.
- **`fromDate` and `toDate` are not what a statement charges for.** They run from the last statement to this one,
  ending a few days into the next bill: placed by `to_date` (§4a as first written) every credit would have been a
  bill late. The schema says the two "may differ", and has `consumptionStartDate` and `consumptionEndDate`. The
  check on four statements missed it because the charged dates were typed in as the statement's own.

A statement now belongs to the bill holding a fortnight before the last day it charges for (`charged_day`) — inside
the bill whether the page shows bills, months or years, and not moved by an earlier month billed again. Checked on
every statement from September 2024 to November 2026, with both pairs of dates as printed: all 27 bills right, the
date rule for the statement itself right for 45 of 46 credits (the other: two statements issued on one day, which
`billing_document_id` is for).

**Against the real answers** (the probe's `--statements`, the same evening): every credit names its statement, so the
date rule is only a fallback; `toDate` is the statement's own close, as feared; and the charged dates are **null on
most statements** (given on 4 of 36), so the statement's own days usually place it. With the API's dates exactly as
given, 26 of the 28 bills from August 2024 match the printed statements. The two that do not are one event: a bill
charged again in September 2024, whose correction (listed, not counted) shows in September rather than August, and a
credit on a short statement between the two that there is no PDF for.

## 3. Decided

- **Credits are placed on the statement they were issued on** (revised, §2a — first built by `postedDate`),
  and the statement in the bill period holding its end date: so the bill card's credits are the statement's.
  A credit not on a statement yet sits in the bill period holding today, "not on a statement yet". Not by the
  hour it was for: that hour is shown beside it.
- **Corrections are listed, not counted**: a `REVERSED_ACCOUNT_CHARGE` (or any negative or reversed credit) is
  shown as the statement shows it, under "Corrections on this statement", and kept out of the credits' total
  and the bill after credits — it corrects an earlier statement, and EMT's own bill for that period is already
  the corrected one.
- **A Weekend Happy Hour credit names its hour** — matched to a joined `WEEKEND_HAPPY_HOUR` event (§5).
- **The bill is shown net of credits** as well as before them: the bill EMT settles is Octopus's charge; the
  credits are what Octopus gave back.
- **Saving Sessions are shown, not netted**: they pay in Octopoints, not money. The points become money only
  when the user turns them into a credit, which then appears as a credit.
- **Credits are any Kraken supplier's; the events are Octopus's** (the user, 10 Dec 2026: "do we need to
  consider EDF who may do similar things?"). `account.transactions` is Kraken's own, so the fetch and the
  section are written for any supplier, behind a switch per supplier (§7a): **on for Octopus, and for EDF**
  since an EDF account's answer was seen (26 Dec 2026). The joined events are Octopus's app backend, with no EDF
  counterpart known: Octopus only.
- **Not on the half-hours.** A Weekend Happy Hour's import is still priced and settled as Octopus billed it;
  the credit is a separate line. Marking the hours on the day charts is later (§9).

## 4. The data

Two tables, created where absent as `solar_yield` was (no schema revision), carried by a backup and its
restore; both are Octopus's answers, written only by the fetch.

**`account_credits`** — one row per Credit transaction:
`id` (Octopus's, the key), `posted_date`, `created_at`, `title`, `reason_code`, `net_p`, `tax_p`, `gross_p`,
`note`, `is_reversed`, `fetched_at`.

**`octoplus_events`** — one row per joined event: `event_id` (the key), `event_type` (`TURN_DOWN` | `TURN_UP` |
`WEEKEND_HAPPY_HOUR`), `start_at`, `end_at` (naive UTC), `event_status`, `results_status`, `reward_pence`,
`reward_points`, `energy_kwh`, `fetched_at`. A row is replaced when Octopus's answer changes it (a session
`CALCULATING` becomes `SUCCESS` with its points).

**The points balance** — `store_meta` `octoplus_points`: `{points, worth_p, at}`.

### 4a. Statements (revised, §2a)

**`account_statements`** — one row per statement: `id` (Octopus's), `from_date`, `to_date` (the statement's
own days), `charged_from`, `charged_to` (what it charges for, local, the end inclusive — §2b), `issued_date`,
`fetched_at`. And `account_credits` gains
`billing_document_id` — the transaction's `billingDocumentIdentifier`, the latest document it is on — added to
a database from the first build when it is opened.

**A credit's statement**: the one its `billing_document_id` names, where it is a statement held; else the first
statement issued on or after the day the credit was made (`created_at`, else `posted_date`) — the rule that
matched every statement (§2a); else none: not on a statement yet. **A statement's bill period**: the one it
charges for (§2b; first written as the one holding its `to_date`). On an account whose billing day is not the statements' own, a statement's credits still sit in
one bill period, the one its period ends in, and the section names the statement's own dates (§6).

**A title is written as the statement prints it** where Octopus's title differs or names someone else:
`REFERRAL_REWARD` → "Referral reward" (the title names the other customer's account number, which is never
stored), `REVERSED_ACCOUNT_CHARGE` → "Reversed account charge". And any `A-` account number left in a title or
note is replaced before it is stored.

## 5. Matching a Weekend Happy Hour credit to its hour

Each `WEEKEND_HAPPY_HOUR` credit, oldest first (`created_at`, then `posted_date`, then id), takes the
**unmatched** event with the same `reward_pence`, ending before the credit was created, and of those the
oldest — Octopus pays them in order. (Written "the latest" at first; changed when built, as the latest
could take a newer hour's place from an older credit.) A pure function of the two tables, worked out when the page asks — nothing stored, so a late event
or credit re-pairs by itself.

- No event matches (the backend not answering, an event older than its answers, a reward restated): the
  credit is shown by its paid date with "hour not found". **Never guessed** — the matching from EMT's own
  import costs (§8) is not used.
- An event with no credit yet is not shown in a bill period: it has not been paid.

## 6. What the Bill Summary shows

Under the bill's own total, for the bill period (billing day to billing day, as the summary is) — revised (§2a):

```
Credits on your statement of 7 Dec
  Weekend Happy Hour   Sun 1 Nov, 11:00–12:00 · 12.0 kWh             £0.60
  Weekend Happy Hour   Sun 22 Nov, 10:00–11:00 · 11.0 kWh            £0.55
                                                     Credits          £1.15
                                         Bill after credits         £xx.xx
Corrections on this statement
  Reversed electricity charge · 21 Nov                              −£40.00
Not on a statement yet                       (the bill period holding today only)
  Free Electricity Reward · 9 Dec                                     £0.40
Saving Sessions in this period: 6 · 1,500 Octopoints   (1,234 held, worth £1.54)
```

- **The statement's issue date** heads the section (§2b: not its own days, which are not the bill's). More than one statement ending in a bill period: a heading each.
- **Corrections** are listed with their sign and not counted (§3). **Not on a statement yet**: credits with no
  statement, in the bill period holding today, counted with the rest — they will be on the next statement.

- **Times are local** (the event's UTC start, shown in the site's timezone), with the weekday.
- **A credit's gross** (with VAT, as the bill's total is). The VAT calendar is Octopus's own here: its credits
  carry the tax they were posted with.
- **Counted:** credits with a positive gross that are not reversed and are not `REVERSED_ACCOUNT_CHARGE`.
  **Listed, not counted:** those — under Corrections (revised, §2a; first built, they were left out).
- **Saving Sessions** by the date they took place, with their points; still calculating ones counted, their
  points "to come". The balance is today's, not the period's.
- **No credits and no sessions in the period:** the section is not drawn.
- **PDF and the bill's copy** carry it as the summary does.
- **The vs Prev / vs Last Year comparisons** compare bills before credits, as now.

## 7. Fetching, sparingly

What is asked of whom is §7a's switch; for Octopus, all three below.

- **Once a day**, in the poll cycle after the agreements' daily check — never on the live path.
  1. `account.transactions` from 31 days before the latest `posted_date` held (a credit is posted back up to
     two weeks; a month covers it), paged 100 at a time; the first fetch from the account's first agreement.
     Only `Credit` nodes are kept.
  2. `savingSessions.account.joinedEvents` on the backend: the whole list in one answer (80 events here).
  3. `loyaltyPointsBalance`.
  4. `account.bills` (revised, §2a): the statements issued, their periods and issue dates — the last 24 the first
     time, then those issued since a month before the latest held.
  Four requests a day; the first fetch a few more. The credits ask also reads `billingDocumentIdentifier`.
- **The backend's token**: the Kraken token the client already holds, sent bare. Its URL beside the client's
  own, not configurable.
- **Failures are quiet and kept apart.** A refused or changed backend answer (`OE-…`, a missing field) keeps
  the events already held, logs a warning once per kind until it answers again, and leaves the credits
  showing with "hour not found" for new ones. A failed transactions fetch keeps the credits held. Nothing is
  retried within the day.
- **The GraphQL watches**: the fields read go into `_EMT_GRAPHQL_FIELDS` / the field watch baseline, so a
  deprecation is caught — the backend's too, its schema being public.

## 7a. Suppliers

Two capabilities in `suppliers.py`, beside the others there:

| Capability | Octopus | EDF |
|---|---|---|
| `account_credits` — the transactions fetch and the Bill Summary's credits | on | on, since 26 Dec 2026 |
| `octoplus_events` — the backend's joined events and the points balance | on | off |

- **Why EDF waited.** Its Kraken very likely answers `account.transactions` the same way — the transaction types
  and their fields are Kraken's — but it has not been seen: whether an EDF login (email and password) may
  read it, what its credits are titled and coded, and what its re-bill entries look like. A wrong guess at
  the last would put money on the bill that never came back.
- **Nothing Octopus-specific in the credits.** A credit is shown by its title, paid date and amount
  whatever its reason; only `WEEKEND_HAPPY_HOUR` is matched to an hour (§5), and the re-bill rule (§6:
  negative or reversed) reads no reason code. An EDF credit would read "Goodwill credit · 4 Feb · £5.00" with
  no EDF code written.
- **A beta looked** (2026.12.16-b3 alone; removed once it had answered. 24 Dec 2026, the user: the log and a support
  file, not commands to run). Once a day, with an EDF login, it read the credits and statements and put what they were
  like in the log and in `support.json`: each title and reason code with how many there were, how EMT would take
  them, and whether each named its statement. No amount, date, note, account number or email; no credit was
  stored and nothing reached the bill.
- **What it found** (an EDF tester's support file, 26 Dec 2026): `SMART_CHARGING_SAVING`, `POWER_PERKS_FREE_ELECTRICITY` and `REFERRED_ACCOUNT_REFERRAL_REWARD` credits, each positive,
  not reversed, without VAT, and naming a statement held; no statement says which days it charges for, as most of
  Octopus's do not (§2b).
  So the rules here hold as they are, and the switch is on. The smart charging saving is taken to be EDF's monthly
  reward for staying on smart charging, not a refund: EDF's half-hourly costs already price a planned daytime dispatch
  off-peak. **Not seen:** an EDF correction. A negative or reversed one is listed and not counted; a positive one
  under a code of EDF's own would be counted, so the first is to be checked.
- **What EDF pays, by its own terms** (read 24 Dec 2026): the free hours' kWh × the unit rate, as a credit to the
  account afterwards — so the half-hours keep their price, as with Octopus (§3). *Power Perks*, which its EV tariffs
  get, shows as "Power Perks Free Electricity", in the first week of the next month; *Weekend Saver*, which those
  tariffs may not join, by the middle of it.
- **The hours are not in EDF's Kraken.** Weekend Saver's booked hours and the one-off events are on two undocumented
  screens of EDF's own app; Power Perks is announced by text message alone. So EDF's credits would come without
  their hours.

## 8. Not done, and why

- **Matching credits to hours from EMT's own import costs.** It worked on the user's account — every credit
  equal to one Sunday hour's import cost to a penny — only because the rest of those Sundays imported
  nothing. The backend says it outright.
- **Points history.** `loyaltyPointLedgers` refuses an API key; the balance and each session's points are
  what is readable.
- **Power Ups and free electricity sessions** are shown as they arrive in `joinedEvents` (`TURN_UP`) — none on
  the user's account to see them by yet; their reward fields are taken as the backend gives them.

## 9. Later

- Marking Weekend Happy Hours, Saving Sessions and Power Ups on the Billing tab's day charts and Usage Stats.
- Credits on the Tariffs view's net.

## 10. Privacy and support files

A credit's `note` is free text from Octopus's staff. A support file keeps the tables' figures and dates and
drops `note`, as it drops other free text; the account number never enters either table. **Another customer's
account number** (a referral credit's title, §4a) is replaced before it is stored, so it reaches neither the
page nor a support file.

## 11. PRs

1. This design, and the probe kept as `.build/probe_account_credits.py`.
2. The fetch and the two tables (with tests on fake clients: the bare token, the quiet failure, the
   31-day window, the credits kept), the two capabilities (§7a: EDF asked nothing), the matching (§5,
   tests), the Bill Summary section, the help page (#332).
3. By statement (§2a, §4a): the statements fetched and stored, `billing_document_id`, a credit's statement and
   its bill period, corrections listed not counted, "not on a statement yet", the statement-printed titles
   and the masked account number. Tested against the four statements Aug – Nov 2026 (their credits, invented
   amounts in the suite). For 2026.12.7b2.

## 12. Open

- **EDF's corrections**: none seen yet (§7a).

- **Where in the Bill Summary**: under its total as sketched, or a card of its own beside it — decided on a
  first build with the user's data.
