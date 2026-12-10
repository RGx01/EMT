# Credits and Octoplus events on the bill

*Design — 10 Dec 2026, asked for by the user the same day, and built the same day. The Billing tab's Bill Summary shows the credits
Octopus paid in each bill period, each Weekend Happy Hour credit with the weekend hour it was for, and the
Saving Sessions taken part in.*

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

## 3. Decided

- **Credits are placed by the date they were paid** (`postedDate`), in the bill period holding it — the
  user's "the period for which they were paid". Not by the hour they were for: that hour is shown beside it.
- **A Weekend Happy Hour credit names its hour** — matched to a joined `WEEKEND_HAPPY_HOUR` event (§5).
- **The bill is shown net of credits** as well as before them: the bill EMT settles is Octopus's charge; the
  credits are what Octopus gave back.
- **Saving Sessions are shown, not netted**: they pay in Octopoints, not money. The points become money only
  when the user turns them into a credit, which then appears as a credit.
- **Credits are any Kraken supplier's; the events are Octopus's** (the user, 10 Dec 2026: "do we need to
  consider EDF who may do similar things?"). `account.transactions` is Kraken's own, so the fetch and the
  section are written for any supplier, behind a switch per supplier (§7a): **on for Octopus, off for EDF**
  until an EDF account's answer has been seen. The joined events are Octopus's app backend, with no EDF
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

Under the bill's own total, for the bill period (billing day to billing day, as the summary is):

```
Credits paid in this period
  Weekend Happy Hour   Sun 29 Nov, 12:00–13:00 · 12.4 kWh            £0.65
  Weekend Happy Hour   Sun 1 Nov, 11:00–12:00 · 13.0 kWh             £0.69
  Customer service gesture   4 Feb — "charged at peak rate …"         £1.00
                                                     Credits          £2.34
                                         Bill after credits         £xx.xx
Saving Sessions in this period: 6 · 1,520 Octopoints   (11,532 held, worth £14.41)
```

- **Times are local** (the event's UTC start, shown in the site's timezone), with the weekday.
- **A credit's gross** (with VAT, as the bill's total is). The VAT calendar is Octopus's own here: its credits
  carry the tax they were posted with.
- **Shown:** credits with a positive gross that are not reversed. **Left out:** re-bill entries —
  `REVERSED_ACCOUNT_CHARGE`, and any negative or reversed credit — which correct the bill rather than give
  anything back; logged once each.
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
  Three requests a day; the first fetch a few more.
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
| `account_credits` — the transactions fetch and the Bill Summary's credits | on | **off** until seen |
| `octoplus_events` — the backend's joined events and the points balance | on | off |

- **Why EDF waits.** Its Kraken very likely answers `account.transactions` the same way — the transaction types
  and their fields are Kraken's — but it has not been seen: whether an EDF login (email and password) may
  read it, what its credits are titled and coded, and what its re-bill entries look like. A wrong guess at
  the last would put money on the bill that never came back.
- **Nothing Octopus-specific in the credits.** A credit is shown by its title, paid date and amount
  whatever its reason; only `WEEKEND_HAPPY_HOUR` is matched to an hour (§5), and the re-bill rule (§6:
  negative or reversed) reads no reason code. An EDF credit would read "Goodwill credit · 4 Feb · £5.00" with
  no EDF code written.
- **Turning EDF on** is the switch, after one run of `.build/probe_account_credits.py` against an EDF account
  (its `--host` for EDF's Kraken, added when that run is due) — from any EDF user willing, not asked of the
  current tester.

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
drops `note`, as it drops other free text; the account number never enters either table.

## 11. PRs

1. This design, and the probe kept as `.build/probe_account_credits.py`.
2. The fetch and the two tables (with tests on fake clients: the bare token, the quiet failure, the
   31-day window, the credits kept), the two capabilities (§7a: EDF asked nothing), the matching (§5,
   tests), the Bill Summary section, the help page.

## 12. Open

- **EDF's credits**: switched on once an EDF account's answer is seen (§7a).

- **Where in the Bill Summary**: under its total as sketched, or a card of its own beside it — decided on a
  first build with the user's data.
