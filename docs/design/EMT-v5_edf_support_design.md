# EDF, and E.ON Next later: a second Kraken supplier

*Design — 3 Dec 2026, decided; built 4 Dec 2026 on `feat/edf-support` (§8 says what the build found). For beta
2026.12.3b1.*

## 1. Why

EMT supports Octopus only. EDF and E.ON Next run on Kraken too, Octopus's own platform, each on a
host of its own. The user, 3 Dec 2026:

> Currently we only support Octopus. I want to provide limited support for Eon Next and EDF. That means
> logging in changes and possibly tariff mappings as EDF provide IOG which behaves like the pre smb era
> octopus IOG. EDF also provide pdf bills.

A v4 user on EDF sent notes on a fork of v4 they had made work with EDF (written with Claude, for
4.5.21–4.5.22, sent by hand). Their code is not taken: v4's shape differs from EMT's, and this is
written to EMT's. Their findings were checked against a real EDF account and are used here as
evidence; each is marked where EMT has yet to confirm it.

## 2. What we know

### 2.1 From the EDF user's notes (a real EDF account, not yet confirmed by EMT)

| check | result |
|---|---|
| REST with the API key as the Basic username | works, until EDF regenerates the key |
| GraphQL `obtainKrakenToken` with `{APIKey}` | works |
| GraphQL `obtainKrakenToken` with `{email, password}` | works |
| REST `/v1/accounts/{acct}/` with `Authorization: JWT <token>` | 200 |
| the same with `Authorization: Bearer <token>` | 200 |
| GraphQL `viewer { liveSecretKey }` | masked (ends `****`): the key cannot be read back |
| that masked key on REST | 401 |

- **EDF regenerates the API key**, and the new one cannot be read by a program. A stored key stops
  working with no warning and no way back.
- **The login token is accepted on REST as well as GraphQL.** A login is all EMT needs.
- **Minting a key** (`regenerateSecretKey`, as one EDF Home Assistant integration does at setup)
  cancels every key already issued on the account, so two tools that each mint knock each other out.
  The notes suspect this is behind some "EDF keeps changing my key" reports.
- Host: `https://api.edfgb-kraken.energy`.
- Band labels in settled data are Octopus's older ones, `OFF_PEAK` and `STANDARD_RATE`.
- Settled data arrives in about one to two days, as Octopus's does.
- Their tariff was an EV fixed tariff (`EDF_EV_FIX_GOELEC_18M_V3_HH`), not IOG; dispatches were picked up
  by capability (an Indra charger) but none had happened when they looked.
- Two gaps they hit, both worth checking in EMT (§5.6):
  - An export MPAN listed with no export data yet leaves every half-hour waiting on export settlement.
  - Rates for older agreements fail with HTTP 400, "period_from: Must not be greater than period_to".

### 2.2 From the user (3 Dec 2026)

- An EDF tester is on IOG and has PDF bills. He will not share either, but the user has seen the
  bills: **they look identical to Octopus's.**
- EDF's IOG behaves like Octopus's IOG **before SMB**.

### 2.3 In EMT today (checked 3 Dec 2026)

- `suppliers.py`: `API_CAPABLE = frozenset({"octopus"})`. `engine.normalize_supplier` maps any free text
  containing "octopus" to `octopus`, an exact registry key to itself, and anything else to
  `not-listed`. `tests/test_bl73_supplier_stamp.py:46` asserts "EDF" is `not-listed`.
- `kraken_api_client.py` already takes `base_url` and `graphql_url` as separate arguments, defaulting to
  `https://api.oegb-kraken.energy` (Octopus's newer host). Its token comes from `obtainKrakenToken` with
  `{"APIKey": ...}`, cached until shortly before it expires (`_get_gql_token`).
- Credentials: `kraken_credentials.json` in the data folder (`engine.save_kraken_credentials`,
  `_kraken_env`), holding the key, the account number and an optional `base_url`. Not in the database,
  not in EMT's own backups (they carry the database and `meters_config.json`), not in support files.
  **Home Assistant's own add-on backup copies the whole data folder, so the file is in those** — as
  the Octopus key is today.
- The setup wizard's supplier list: `WIZ_SUPPLIERS` in `web/templates/meter_config.html`.
- IOG is recognised by the tariff code: `"IOG" in code or "INTELLI" in code` (`engine.py`), and the
  capped SMB rules by `"IOG-SMB"` in it. Pre-SMB IOG is what Octopus's `INTELLI-` tariffs were.
- The PDF bill reader (`bill_parser.py`) matches the statement's layout, not the brand, with one
  exception: the export product line is found by `Outgoing Octopus` (`bill_parser.py:323`).

## 3. Decided

- **Limited support** for EDF in 2026.12.3b1, behind a tester. E.ON Next when someone with an account
  can confirm its host and login (§6).
- **EDF signs in with email and password**, never an API key: it gets a token and sends
  `Authorization: JWT <token>` on REST and GraphQL alike. EMT never mints a key, so it cannot cancel
  anyone else's. Octopus keeps its API key, its requests unchanged.
- **A key reset does not touch EMT** (the user's worry, 3 Dec): there is no key to reset.

## 4. Coping with the login (the user, 3 Dec: "the key being reset at any time, how will we cope?")

| what happens | what EMT does |
|---|---|
| the token expires (about hourly — to confirm) | signs in again, or renews with the refresh token if EDF issues one that works (to confirm) |
| a request is refused, 401 | signs in once and retries |
| that retry is refused too, or the login itself is refused | **stops every EDF call** — never retries a refused login, which could lock the customer's EDF account — and shows a banner on every page: EDF refused the login; enter the password again. Live metering from Home Assistant goes on; settlement catches up on the next sweep once signed in |
| the password is changed | the row above |
| EDF adds two-factor sign-in | the row above, every time. The fallback, not built now: sign in once, mint a key, keep only the key, with the same banner when it is reset |
| too many logins | the token is kept in memory and across restarts; EMT signs in only when it has none that works (the rule for new Octopus calls: few, paced, kept across restarts) |

The banner is for Octopus too: a revoked key today fails quietly.

Rate-limit, cooldown and edge-block errors from `obtainKrakenToken` must stay what they are, never read
as a refused login.

## 5. Design

### 5.1 The registry

- `suppliers.py`: `API_CAPABLE` gains `edf`, and a host for each supplier — `octopus` →
  `DEFAULT_BASE_URL` (unchanged), `edf` → `https://api.edfgb-kraken.energy` — with how it signs in
  (`key` or `login`).
- `normalize_supplier`: free text naming EDF becomes `edf`, matched as a word (`edf` not inside another
  word), so "needful power" stays `not-listed`. `test_bl73_supplier_stamp` changes with it.
- `WIZ_SUPPLIERS` gains EDF, with the same host and sign-in, from one place the server hands the page,
  so the two lists cannot drift.

### 5.2 The host

The client takes `base_url` from the credentials file, else from the supplier's entry. `graphql_url`
follows `base_url` unless set. The wizard sends the host with its connect request: during first setup no
supplier is stamped yet, and without it discovery would ask Octopus's host and be refused (the notes'
own bug).

### 5.3 The client

- Login mode: `email` and `password` in place of `api_key`. `obtainKrakenToken` takes
  `{email, password}`; REST sends `Authorization: JWT <token>`. Key mode is byte-for-byte as now.
- On a 401 in login mode: drop the token, sign in once, retry once. A second refusal raises
  `KrakenAuthError` and sets `auth_rejected`, which stops the client (§4) until new credentials arrive.
- A refused login is told apart from rate limits and the edge block, which keep their own handling.

### 5.4 Credentials

- `kraken_credentials.json` gains `email` and `password`, written only together; the file stays 0600.
- The password **never** appears in a log line, an error reply, a support file, an API response or the
  page. `GET /api/kraken-config` returns the host, the sign-in mode, the email address and whether
  credentials were refused — never the password or a key. A test reads every route's reply and every log
  line of a refused login for the password.
- The reconnect form shows the stored email and an empty password box; leaving it empty keeps the
  stored one.

### 5.5 Tariffs

- EDF's IOG goes through the pre-SMB rules if its tariff code matches EMT's IOG test (§2.3). If it does
  not, the code test gains EDF's form — from the tester's log, not guessed.
- Band labels: `OFF_PEAK` / `STANDARD_RATE` are already understood.
- To watch on the tester's account: whether a daytime dispatch is billed off-peak, as on Octopus before
  SMB, and what EDF's dispatch data looks like.

### 5.6 The two gaps from the notes

Checked in EMT before building, each with a test that fails first if the gap is real:
- an export MPAN with no export data holding every half-hour in "awaiting settlement"
  (`block_store._export_settlement_expected` reads discovery's flag);
- rates for older agreements asked with the dates reversed.

### 5.7 PDF bills

- The reader accepts an EDF statement where the layout matches; the export product line matches EDF's
  name as well as Octopus's.
- Where a statement does not read, the log says which page and which pattern failed — **no figures** —
  so the tester's log is enough to fix it without the bill.
- A test bill: the Octopus test statement with EDF's name, so the reader's brand-independence is pinned.

### 5.8 What the page says

Text that names Octopus where it means "your supplier" says the stamped supplier's name. Octopus-only
features stay labelled Octopus.

## 6. Open

- **E.ON Next:** host and login to confirm on a real account. Believed to be Kraken, with a login and no
  customer API key.
- Token lifetime and the refresh token on EDF (§4).
- EDF's IOG tariff code, and how its dispatches are billed (§5.5).
- A v4 database from the EDF user's fork: stamped `edf`, which this build's import gate reads as unknown.
  Refuse with the way on, as for any unlisted supplier, unless the user decides otherwise.

## 7. The tester's checklist (for the beta's notes)

1. Connect with email and password; the log says which host it reached.
2. A few days of running, with at least one restart: no banner, no login refused.
3. A daytime dispatch: what EMT priced it at, and what the bill says.
4. Import his PDF bills; send the bill reader's log lines.
5. Change the password on EDF's site: the banner appears, and EMT makes no more attempts until it is
   entered again.
6. Side by side (added 7 Dec 2026, with EMT-Lite's EDF sign-in, RGx01/EMT-lite `docs/suppliers-design.md`):
   while EMT is running, sign in to EMT-Lite with the same email and password, and use EDF's app or
   website: EMT carries on with no banner and no refused login. Each `obtainKrakenToken` should be a
   session of its own — only `regenerateSecretKey`, which neither EMT nor EMT-Lite sends, cancels
   others — but this is not yet seen on EDF.

## 8. What the build found (4 Dec 2026)

- **§5.6, both gaps are already closed in EMT.** Export waits on settlement only while an export
  *agreement* covers now (`engine._export_agreement_now`, 17 Oct 2026), not because an export MPAN is
  listed; and an agreement whose window is empty or reversed is skipped before its rates are asked for
  (`kraken_rates.agreement_schedules`, #53). Nothing changed for either. An export agreement in force
  with no export data yet would still wait; that is left to show itself on the tester's account rather
  than guessed at.
- **§5.7, the export line.** `bill_parser._tariff_name` falls back to any `Outgoing …` line, so EDF's
  export product is found without naming EDF. The reader's change is its log line alone
  (`bill reader: …`: counts and yes/no, no figure, MPAN or file name).
- **§6, a v4 database stamped `edf`.** The import spec already decides it: gate 3 admits any
  API-capable supplier (§3, "`'octopus'` (any API-capable key)"), so with EDF in the registry it is
  admitted. The restore page asks for credentials only where the supplier signs in with a key; an EDF
  backup restores without asking and connects in Settings. In practice the EDF fork was built on 4.5.22,
  below the 4.5.23 floor, so gate 2 refuses it first.
- **The refusal outlives the client.** The hourly discovery retry builds a new client each time, so a
  refusal held by the client alone would sign in again every hour. It is written to the credentials file
  (`login_refused`) — by discovery's connection check, or by the client's token store when a later
  login is refused mid-run — and cleared only by saving credentials.
- **The token is kept** in `kraken_login_token.json` (0600), marked with the email and host it was
  issued for; saving credentials removes it. The refresh token is not used: whether EDF issues one that
  works is still open (§6).
- The wizard's supplier list is `suppliers.wizard_list()`, handed to the page (`wiz_suppliers`).
- **A token refused mid-run** (the user, 4 Dec: "if the token expires whilst emt is reconciling to edf
  what happens?"). Normal expiry never reaches a call: the token is renewed when it has under 2 minutes
  left, and a reconcile writes each half-hour as it arrives, so a failed call loses nothing. Two gaps
  were closed. GraphQL (bills, costs, dispatches) now signs in once more on a refused token
  (`KT-CT-1124`, `KT-CT-1139`), as REST's 401 did; a refused fresh login is a refused login, while an
  accepted one whose request is still refused fails that call alone, since the credentials are good.
  Unplanned sign-ins on either path happen at most once in 10 minutes. A token with no `exp` is reused
  for 50 minutes rather than replaced before every call, and the log says so once.
- **GoElectric is EDF's IOG** (the user, 4 Dec 2026, after the tester's first log). The tester's tariff is
  `E-1R-EDF_EV_FIX_GOELEC_18M_HH-N`: two rates, 23:00–05:00 off-peak. EMT's Intelligent test matched
  only `IOG` and `INTELLI`, so it was priced by the clock, published, and EDF's costs were never asked for.
  `GOELEC` joins the test (§5.5's "the code test gains EDF's form"). The off-peak window comes from the
  rates themselves, so EDF's 23:00–05:00 holds, not Octopus's 23:30–05:30.
- **EDF does not publish its export product.** `EDF_EXPORT_SEG_12M_V2`'s `standard-unit-rates` answers 404,
  so the export had no rate. Checked without signing in (4 Dec): EDF's public product list holds 34
  products, all import; the export's predecessor `EDF_EXPORT_SEG_12M` answers by its code (one open rate,
  tariff code `…_HH-N`), `_V2` does not in any form tried. EDF's GraphQL schema, introspected without
  signing in, has `StandardTariff.unitRate` on each agreement's tariff. A 404 now reads that, for the
  meter's own agreements, one call per refresh. Whether EDF fills it in for an export agreement is for the
  tester's log (`… not published by the supplier; rate read from the account: found`).
- **A failed rate fetch dropped the last-known schedule** for that channel whenever another answered: the
  refresh replaces the whole cache. Found writing the export test; the schedule is carried now.
- **Octopus's cards on another supplier** (the user, 7 Dec: "what happens to octopus specific tariff cards
  when supplier is not octopus?"). No card was gated on the supplier. The Agile card (BL-103, for every
  account) showed for EDF, whose codes end in a region letter too, and stayed empty: the fetch asked the
  signed-in client, on EDF's host, for Octopus's products, up to eight times a day. Octopus publishes Agile
  to anyone (checked without signing in), so another supplier's account now fetches it from Octopus's host
  with a credential-free client (`KrakenAPIClient(public=True)`, `engine._agile_client`) and the card says
  "Octopus Agile". The Home Mini is asked for on Octopus accounts only. Text meaning "your supplier" reads
  the supplier (`supplier_short` / `EMT.supplierShort`, from `web/server.py _supplier_for_page`); the Mini,
  the cap and Agile's rounding stay Octopus's (§5.8). A host not in the registry keeps the old behaviour.
- **Every EDF half-hour read as another supplier's** (the tester's support file, 7 Dec, on b3: no
  `octopus asks:` line, and no bill cached in a month). `settlement_state.other_supplier` (G1c) treated any
  period not labelled Octopus as another supplier's, so on an EDF account, whose periods are labelled `edf`,
  the one asker skipped every half-hour and the heatmap read each `no_agreement`. A label is now compared
  with the supplier EMT signs in to (`engine._api_supplier`; Octopus with none), and the label check that
  logs a period its agreements miss (`own_labelled_outside`, was `octopus_labelled_outside`) reads it too.
  No stored data changes: the asker reaches back over the GoElectric agreements on its own pace.
- **The same support file named the meter serial in full**, inside the integration's sensor names in its
  config (`sensor.edf_energy_electricity_<serial>_<mpan>_…`, lower-cased), while the MPAN beside it was
  redacted: the database held the MPAN (the stored agreements) but no serial (`meter_channels.mpan` is
  empty on a sensor-fed install). The support file now adds discovery's serials and MPANs and those named
  in entity ids, a serial in either case (`support_file.meters_in_text`, `_with_cases`).
- **The export's 404 still warned at every refresh** — `build_rate_schedule`'s own "fetch failed" — before
  the refresh found the rate on the account. Raised to its caller it is a debug line now; the refresh's
  once-only line is a warning where the account gives no rate either.
