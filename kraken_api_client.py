"""
kraken_api_client.py — Octopus Energy (Kraken platform) API client.

Chunk 3a: REST surface only — auth, account, consumption, unit rates,
standing charges, auto_discover, test_connection. GraphQL (token, telemetry,
rateLimitInfo) and BottlecapDave detection arrive in Chunk 3b.

Design notes
------------
- Async (aiohttp), to sit alongside the engine loop and the ingester task.
- HTTP Basic auth: the Octopus API key is the username, password empty.
  (Confirmed in Octopus's REST docs, then at docs.octopus.energy/rest — "Basic HTTP auth using your API key
  as the username, password blank".)
- Read-only. This module never writes to the user's account and never stores
  the API key anywhere; the key is held only for the lifetime of the client
  instance and used solely as the Basic-auth username.
- Response shapes follow the documented public REST API. Several details are
  flagged in DEVELOPMENT-3 as "verify against real account" — those are noted
  inline; the parsing here tolerates absence (uses .get()) so a shape surprise
  degrades to None/empty rather than raising.
- Privacy: identifiers are masked to the last 4 chars in any log line (mpan,
  serial, account number), matching the engine's existing mpan[-4:] practice.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import aiohttp

logger = logging.getLogger("kraken_api_client")

# Octopus moved its API to api.oegb-kraken.energy (its developer docs and announcements moved to
# developer.oegb-kraken.energy). Checked 21 Nov 2026: both hosts answer REST and GraphQL the same, with
# links naming the host asked; no shutdown date for api.octopus.energy was published. KRAKEN_BASE_URL
# still overrides the REST host.
DEFAULT_BASE_URL = "https://api.oegb-kraken.energy"
DEFAULT_GRAPHQL_URL = "https://api.oegb-kraken.energy/v1/graphql/"
# Octopus's app backend (the account credits design §2, 10 Dec 2026): the events an account joined —
# Saving Sessions, Power Ups, Weekend Happy Hours. It issues no token: the Kraken token is carried over,
# sent bare — `JWT <token>`, the Kraken form, is refused there (OE-0102).
BACKEND_GRAPHQL_URL = "https://api.backend.octopus.energy/v1/graphql/"
_DEFAULT_TIMEOUT = 30  # seconds per request
_PAGE_SIZE = 1500      # consumption rows per page (API max is large; keep sane)
# The longest consumption window asked at once: 28 days is 1,344 half-hours (1,346 across a clock
# change, plus the period_to half-hour), inside one page. A longer window goes in pieces
# (get_consumption): a second page is not to be trusted (EDF, 8 Dec 2026).
_CONSUMPTION_CHUNK = timedelta(days=28)
# An answer that still repeats a half-hour — a supplier paging smaller than _PAGE_SIZE, out of
# order — is asked again in pieces of this, which fit on any page (get_consumption).
_CONSUMPTION_RETRY_CHUNK = timedelta(days=1)

# GraphQL rate-limit error code (Kraken). Surfaced in the errors[] array of an
# otherwise-200 response. Verified against Octopus GraphQL guides.
_GQL_RATE_LIMIT_CODE = "KT-CT-1199"
# Two further documented usage-constraint codes (docs.octopus.energy/graphql/
# guides/basics — "Usage constraints"). Unlike KT-CT-1199 these are NOT fixed by
# waiting: the request itself is too big, so the fix is a SMALLER query (fewer
# fields / a narrower window), not a retry. We surface them distinctly so the
# import can react (shrink the window) and the log names the real cause.
_GQL_COMPLEXITY_CODE = "KT-CT-1188"   # request complexity > 200
_GQL_NODE_LIMIT_CODE = "KT-CT-1189"   # > 10,000 nodes requested in one query
# Kraken returns this code when a requested field has been disabled/removed —
# the definitive "the schema changed under us" signal (drift canary).
_GQL_DISABLED_FIELD_CODE = "KT-CT-1113"
# Bounded exponential backoff for retryable GraphQL failures (rate limit,
# HTTP 429/5xx, transient transport/timeout). Delays: 1, 2, 4, 8s (+jitter),
# capped, then give up. Non-retryable errors (auth, other 4xx, logic) raise at once.
_GQL_MAX_RETRIES = 4
_GQL_BACKOFF_BASE = 1.0   # seconds
_GQL_BACKOFF_CAP = 30.0   # seconds
# Circuit breaker for an edge/WAF 403 on the GraphQL endpoint. Unlike the
# retryable 429/5xx path, a 403 means an intermediary is *blocking* the endpoint;
# retrying every poll (the Mini polls ~every 10s) only prolongs the block and
# floods the log. After a 403 we OPEN the breaker and short-circuit GraphQL for a
# growing cooldown (first value, doubling, capped), resetting on the next success.
_GQL_BREAKER_BASE = 60.0    # first cooldown after an edge 403 (s)
_GQL_BREAKER_CAP = 900.0    # max cooldown — 15 min
# Refresh the JWT this many seconds before its exp claim, to avoid using a
# token that expires mid-flight.
_TOKEN_REFRESH_SKEW = 120
# A login token whose payload carries no exp claim is taken to last this long (login mode), so it
# is reused rather than replaced before every call. Whether EDF's tokens carry exp is still open
# (EDF support design §6); Octopus's do.
_TOKEN_ASSUMED_LIFETIME = 50 * 60
# Login mode: at most one unplanned sign-in (a token refused before its expiry) in this long, so a
# request the supplier refuses for another reason cannot sign in again on every poll.
_FORCED_LOGIN_FLOOR = 10 * 60
# GraphQL errors that say the token itself was refused: expired (KT-CT-1124) or failed
# authentication (KT-CT-1139). Kraken answers these with HTTP 200 and an `errors` entry.
_GQL_TOKEN_ERROR_CODES = frozenset({"KT-CT-1124", "KT-CT-1139"})


def _mask(value: Optional[str]) -> str:
    """Mask an identifier for logging — first and last character only, e.g.
    'A-0000ABC7' → 'A…7', '2600000000001' → '2…1'. Short/empty values fully
    masked."""
    if not value:
        return "<none>"
    s = str(value)
    if len(s) <= 2:
        return "…"
    return s[0] + "…" + s[-1]


def _iso_naive_utc(s) -> Optional[str]:
    """Offset-aware (or Z) ISO string → naive-UTC ISO string, or None.
    e.g. '2024-07-01T01:00:00+01:00' → '2024-07-01T00:00:00'."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0).isoformat()


def _consumption_windows(period_from, period_to, chunk=_CONSUMPTION_CHUNK) -> list:
    """get_consumption's asks: [(from, to)] as given, or — a bounded window longer than `chunk`
    — consecutive pieces of at most that, each starting where the last ended. An open or
    unreadable bound is asked as given."""
    lo, hi = _iso_naive_utc(period_from), _iso_naive_utc(period_to)
    if not (lo and hi):
        return [(period_from, period_to)]
    a, b = datetime.fromisoformat(lo), datetime.fromisoformat(hi)
    if b - a <= chunk:
        return [(period_from, period_to)]
    out = []
    while a < b:
        nxt = min(a + chunk, b)
        out.append((a.isoformat() + "Z", nxt.isoformat() + "Z"))
        a = nxt
    return out


def _repeats_a_half_hour(rows) -> int:
    """How many rows repeat a half-hour already in `rows` — none in a sound answer to one ask."""
    keys = [k for k in (_iso_naive_utc(r.get("interval_start")) for r in rows) if k]
    return len(keys) - len(set(keys))


def _one_row_a_half_hour(rows, newest_first=False) -> list:
    """Consumption rows with each half-hour once (the first row for it), in period order. A row
    without a readable interval_start is kept, after the rest."""
    seen, keyed, other = set(), [], []
    for r in rows:
        k = _iso_naive_utc(r.get("interval_start"))
        if k is None:
            other.append(r)
        elif k not in seen:
            seen.add(k)
            keyed.append((k, r))
    keyed.sort(key=lambda kr: kr[0], reverse=newest_first)
    return [r for _, r in keyed] + other


# SmartFlex device classification — the IOG-controllable charging devices whose
# manufacturer/provider drives dispatch behaviour (vs meters, batteries, heat pumps).
_CHARGING_DEVICE_TYPES = {"ELECTRIC_VEHICLES", "CHARGE_POINTS"}
_CHARGING_TYPENAMES = {"SmartFlexVehicle", "SmartFlexChargePoint"}
# A device's `status { currentState }` (enum SmartFlexDeviceState) once it has finished
# onboarding. It replaces the test on `status { current } == "LIVE"`: Octopus deprecated
# `current` (enum SmartFlexDeviceLifecycleStatus) on 2026-11-17, removal on or after
# 2027-05-17. LIVE meant "completed the onboarding process and is ready for control" and held
# until the device was RETIRED, whether or not the car was plugged in. These are the states with
# the same meaning, read from the schema's own descriptions: SETUP_COMPLETE ("test is complete
# … and device is live"), the four smart-control states, BOOSTING, LOST_CONNECTION (registered,
# awaiting re-auth) and PENDING_RETIREMENT (not retired yet). Left out, as LIVE left them out:
# AUTHENTICATION_* and TEST_CHARGE_* (ONBOARDING / ONBOARDING_TEST_IN_PROGRESS / PENDING_LIVE /
# FAILED_ONBOARDING_TEST) and RETIRED. A value Octopus adds later counts as not onboarded, as
# a missing `current` did; the field watch (`SmartFlexDeviceState`) flags any new value.
_ONBOARDED_DEVICE_STATES = {
    "SETUP_COMPLETE",
    "SMART_CONTROL_CAPABLE", "SMART_CONTROL_IN_PROGRESS",
    "SMART_CONTROL_OFF", "SMART_CONTROL_NOT_AVAILABLE",
    "BOOSTING", "LOST_CONNECTION", "PENDING_RETIREMENT",
}
# Smart-charge source/type vocabulary across API versions (legacy meta.source =
# 'smart-charge'; flex type = 'smart'). Used only for the flex-vs-legacy parity
# diagnostic; the engine owns the authoritative capture filter.
_SMART_SOURCES = {"smart-charge", "smart"}

# Fields EMT actually selects across its GraphQL queries (auth, device
# discovery, telemetry, dispatches, devices). The deprecation check
# (check_field_deprecations) introspects the live schema and warns if any of
# these is flagged isDeprecated — the warning PHASE, before the field is
# removed. That is distinct from the runtime drift logging in _graphql_once,
# which catches fields already REMOVED (KT-CT-1113 / "Cannot query field").
# Together: introspection = early warning, drift = last line.
# NB the match is by field NAME (introspection is type-keyed, but tracking exact
# Kraken type names here would rot); the warning log includes the type so a
# same-named field on a type EMT doesn't use can be adjudicated by the reader.
_EMT_GRAPHQL_FIELDS = {
    # auth
    "obtainKrakenToken", "token",
    # device discovery (account → agreements → meter point → meters → devices)
    "account", "electricityAgreements", "meterPoint", "meters",
    "smartDevices", "deviceId",
    # telemetry
    "smartMeterTelemetry", "readAt", "demand", "consumption",
    "consumptionDelta",
    # dispatches (flexPlannedDispatches keyed by charge-point id;
    # completedDispatches account-keyed — neither is deprecated)
    "flexPlannedDispatches", "completedDispatches",
    "start", "end", "delta", "energyAddedKwh", "type",
    "meta", "source", "location",
    # devices (charge-point discovery; the manufacturer is `make`). `provider` is no
    # longer selected: Octopus deprecated it (removal on or after 2027-04-15), and on
    # every account seen the charging device carries `make` — only the house meter
    # leaned on `provider`, and EMT never wanted the meter's.
    # `status { currentState }`: the deprecated `current` is not selected (see
    # _ONBOARDED_DEVICE_STATES).
    "devices", "deviceType", "status", "make", "model",
    # historical import — GraphQL Measurements API (get_measurements). These drive
    # the whole backfill (kWh + billed cost + off/peak label), so a silent upstream
    # deprecation must surface. (Relay-connection generics — edges/node/value/unit/
    # pageInfo — are deliberately left out here; they need type-scoped matching to
    # avoid false positives — tracked as a backlog item.)
    "properties", "measurements", "startAt", "endAt",
    "metaData", "statistics", "label", "costInclTax", "costExclTax",
    "estimatedAmount",
    # four-bucket device breakdown (get_device_breakdown): the applied unit rate on
    # each bucket's cost (value/edges/node are relay generics handled elsewhere).
    # Its `amount` is typed below: `amount` is a name on many types, and Octopus
    # deprecated Money.amount and TerminationFeeType.amount, neither of which EMT reads.
    "pricePerUnit",
    # rate-limit pacing (import back-off watches the points allowance) + IOG state
    "pointsAllowanceRateLimit", "usedPoints", "remainingPoints", "isBlocked",
    "currentState",
    # an agreement's rate read from the account, where the supplier does not publish its product
    # (get_agreement_unit_rates: EDF's export, 4 Dec 2026)
    "tariffCode", "unitRate", "preVatUnitRate",
    # the account's credits and Octopoints (get_account_credits, get_points_balance; the account credits
    # design, 10 Dec 2026). The joined events are read from Octopus's app backend, whose schema this
    # watch does not introspect: a change there shows as get_joined_events' warning instead.
    "transactions", "postedDate", "createdAt", "reasonCode", "isReversed", "amounts",
    "netDetails", "taxDetails", "grossDetails", "amountAsMinorUnits", "billingDocumentIdentifier",
    # the statements a credit is placed on (get_statements; the design §4a)
    "bills", "billType", "fromDate", "toDate", "issuedDate", "consumptionStartDate", "consumptionEndDate",
    "loyaltyPointsBalance", "loyaltyPoints", "totalMonetaryAmountDetails",
    # the joined events (get_joined_events), on Octopus's app backend: listed so every field EMT selects is
    # named here; the weekly watch introspects Kraken's schema, where these names do not match anything
    "savingSessions", "joinedEvents", "eventId", "eventType", "eventStatus", "resultsStatus",
    "rewardGivenInPence", "rewardGivenInOctoPoints", "energyUsedInKwh",
}
# Fields too GENERIC to match by bare name (e.g. `id` exists on nearly every
# type and is deprecated on many EMT never touches — ledgers, payments, …). We
# match these only on the specific type EMT reads them from. EMT reads `id` only
# on the charge-point device (for flexPlannedDispatches(deviceId:)).
_EMT_GRAPHQL_TYPED_FIELDS = {
    ("SmartFlexDevice", "id"),
    ("SmartFlexChargePoint", "id"),
    ("SmartFlexVehicle", "id"),
    # pricePerUnit { amount } on a measurement statistic's cost: a Decimal in pence.
    # Money.amount's successor, amountAsMinorUnits, is a whole number — a unit rate
    # read through it would lose its fraction of a penny.
    ("PricePerUnit", "amount"),
    # get_agreement_unit_rates: generic names, read from these types only
    ("ElectricityAgreementType", "validFrom"),
    ("ElectricityAgreementType", "validTo"),
    ("ElectricityAgreementType", "tariff"),
    ("ElectricityMeterPointType", "mpan"),
    # a credit's own (get_account_credits)
    ("Credit", "id"), ("Credit", "title"), ("Credit", "note"),
}
# Enum VALUES EMT passes or compares literally — a rename/removal silently
# breaks logic (telemetry grouping, onboarded-device test, charging-device match, and
# the historical-import Measurements filter: reading frequency + direction).
_EMT_GRAPHQL_ENUMS = _CHARGING_DEVICE_TYPES | _ONBOARDED_DEVICE_STATES | {
    "TEN_SECONDS",
    "THIRTY_MIN_INTERVAL", "CONSUMPTION", "GENERATION",
}

# Known same-NAME collisions: a deprecated field whose name is in the set above
# but which sits on a (type, position) EMT never selects. Kept at (type, field)
# granularity — NOT type-wide — so a real future deprecation of another field on
# the same type still fires. Seeded from observed introspection; extend as new
# collisions surface.
#   - DeviceStatusType.status   : EMT reads status{currentState} on the DEVICE, not
#                                 the status field of DeviceStatusType itself.
#   - HeatPumpDeviceType.deviceType : EMT reads deviceType at the device
#                                 interface level; it has no heat pump.
#   - TestCharge.status         : EMT never queries TestCharge.
_DEPRECATION_IGNORE = {
    ("DeviceStatusType", "status"),
    ("HeatPumpDeviceType", "deviceType"),
    ("TestCharge", "status"),
}


def _pick_charging_device(devices: list) -> Optional[dict]:
    """Return the device dict best representing the IOG-controllable charging
    device — an onboarded EV / charge point wins over non-charging or not-onboarded
    ones (onboarded: `status.currentState` in _ONBOARDED_DEVICE_STATES).

    Shared selection used by _pick_device_provider (reads make) and
    _pick_device_id (reads id for flexPlannedDispatches), so both always agree on
    WHICH device they describe. Returns None for an empty list.

    A device no longer needs a make or provider to be picked: `provider` is not
    selected any more (deprecated by Octopus), and while it was, it was never null,
    so every device was a candidate then too.
    """
    best_rank = -1
    best = None
    for dev in devices or []:
        if not dev:
            continue
        dtype = dev.get("deviceType") or ""
        typename = dev.get("__typename") or ""
        is_charging = (dtype in _CHARGING_DEVICE_TYPES
                       or typename in _CHARGING_TYPENAMES)
        state = ((dev.get("status") or {}).get("currentState") or "").upper()
        is_onboarded = state in _ONBOARDED_DEVICE_STATES
        rank = (2 if is_charging else 0) + (1 if is_onboarded else 0)
        if rank > best_rank:
            best_rank = rank
            best = dev
    return best


def _pick_device_provider(devices: list) -> Optional[str]:
    """Manufacturer/provider signal for the smart-charging device that drives
    dispatch behaviour, from the polymorphic `devices` query.

    The device manufacturer (Myenergi, Ohme, Tesla, …) is in ``make`` on the
    vehicle/charge-point types. EMT's per-provider logic — notably OHME detection
    via ``"OHME" in provider`` — keys on the manufacturer. The device's own
    ``provider`` (the control provider) is no longer read: Octopus deprecated it
    and points at ``capabilities``, which says what a device can do, not who made it.

    Ranks candidates so an onboarded charging device (EV / charge point) wins over a
    non-charging or not-onboarded one; returns None when the picked device has no make
    (a meter-only account).
    """
    dev = _pick_charging_device(devices)
    if not dev:
        return None
    return dev.get("make")


def _pick_device_id(devices: list) -> Optional[str]:
    """The charge-point device id for flexPlannedDispatches(deviceId:), taken from
    the SAME device _pick_device_provider describes — but ONLY when that device is
    a genuine charging device (EV / charge point). Returns None otherwise (e.g. an
    account with only a meter), in which case there are no planned dispatches to
    fetch and the caller skips the flex query entirely.
    """
    dev = _pick_charging_device(devices)
    if not dev:
        return None
    dtype = dev.get("deviceType") or ""
    typename = dev.get("__typename") or ""
    if not (dtype in _CHARGING_DEVICE_TYPES or typename in _CHARGING_TYPENAMES):
        return None
    return dev.get("id")


def _pick_active_meter(meters: list) -> Optional[dict]:
    """Choose the CURRENT meter for an MPAN that may list several — e.g. after a
    meter exchange, where the endpoint lists the old and new meters together.

    Issue #244: EMT took ``meters[0]`` unconditionally, which is the OLDEST meter.
    On an exchanged supply that is the swapped-out meter, so DCC consumption
    queries for its serial return nothing and import never settles (while a
    single-meter export point settled fine).

    Selection, in order of trust:
      1. Drop RETIRED meters. The Kraken meter payload marks a swapped-out meter
         with a non-null ``active_to`` — a live meter has it null. This is the
         authoritative signal (BottleCapDave's integration keys off exactly this
         field). A small set of other removal/active names is also honoured
         defensively, since the surface varies between REST/GraphQL shapes.
      2. Among the meters still live, prefer the one most recently ACTIVE — by the
         newest of ``latest_consumption`` / ``active_from``. An exchanged-out
         meter stops reporting (that was the #244 symptom: its consumption query
         came back empty), so the still-reporting / most-recently-activated meter
         is the current one.
      3. Only if no meter carries any of those signals, fall back to the LAST
         meter (Kraken lists oldest-first) — the pre-existing behaviour.
    Never returns the first meter of a multi-meter point by position alone.
    """
    if not meters:
        return None
    if len(meters) == 1:
        return meters[0]

    def _removed(m: dict) -> bool:
        # active_to / activeTo set → retired. This is the authoritative signal.
        for k in ("active_to", "activeTo"):
            if m.get(k):
                return True
        for k in ("removed_at", "removedAt", "deactivation_date",
                  "deactivationDate", "retirement_date", "retiredAt", "end_date"):
            if m.get(k):
                return True
        return False

    def _flagged_active(m: dict) -> bool:
        for k in ("is_active", "isActive", "active"):
            if m.get(k) is True:
                return True
        return False

    def _recency_key(m: dict) -> str:
        # Most recent activity signal for this meter. latest_consumption and
        # active_from are ISO dates, so lexical max == most recent. A meter that
        # is either still reporting OR most recently activated scores highest.
        vals = [str(m[k]) for k in ("latest_consumption", "latestConsumption",
                                    "active_from", "activeFrom")
                if m.get(k)]
        return max(vals) if vals else ""

    live = [m for m in meters if not _removed(m)] or meters
    active = [m for m in live if _flagged_active(m)]
    pool = active or live
    # Prefer the still-reporting / most-recently-activated meter. If no meter in
    # the pool carries any recency signal, this is a no-op and we keep list order.
    if any(_recency_key(m) for m in pool):
        return max(pool, key=_recency_key)
    return pool[-1]  # fallback: newest by list order (Kraken lists oldest-first)


def _operation_name(query: str) -> str:
    """Best-effort GraphQL operation name (e.g. 'dispatches') for log context."""
    for kw in ("query ", "mutation "):
        i = (query or "").find(kw)
        if i != -1:
            rest = query[i + len(kw):].lstrip()
            return (rest[:64].split("(")[0].split("{")[0].strip() or "?")
    return "?"


def _schema_drift_errors(errors: list) -> list:
    """GraphQL errors that mean the *schema* changed under us — a field EMT
    requests was renamed, removed, or disabled by Kraken. This is the signal a
    Kraken API change has broken a query, as distinct from auth, rate-limit, or
    resolution errors.

    Note: an auth failure (KT-CT-1139) is itself classed VALIDATION, so we do NOT
    key on the VALIDATION class. We rely on the disabled-field code (KT-CT-1113)
    and GraphQL's unknown-field validation messages, which are specific to drift.
    """
    out = []
    for e in errors or []:
        ext = (e or {}).get("extensions") or {}
        code = ext.get("errorCode") or ext.get("errorType") or ""
        msg = (e.get("message") or "")
        if (
            code == _GQL_DISABLED_FIELD_CODE
            or "Cannot query field" in msg
            or "Unknown field" in msg
            or "Unknown argument" in msg
            or "Unknown type" in msg
            or "isn't a defined" in msg
        ):
            out.append(e)
    return out


class KrakenAPIError(Exception):
    """Raised for non-retryable client errors (auth, 4xx other than 429)."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class KrakenAuthError(KrakenAPIError):
    """401/403 — bad or unauthorised API key."""


class KrakenLoginRefusedError(KrakenAuthError):
    """The supplier refused the email and password (login mode), or refused a fresh login's token.
    The client makes no further call until it is given new credentials: retrying a refused login
    could lock the customer's account (EDF support design §4)."""


class KrakenTokenRejectedError(KrakenAuthError):
    """A GraphQL request's token was refused (expired, or cancelled before its expiry). Login mode
    signs in once more and retries once (_graphql); key mode raises it as an auth error."""


class KrakenRateLimitError(KrakenAPIError):
    """429 — REST rate limit hit. Caller should back off."""


class KrakenQueryTooLargeError(KrakenAPIError):
    """GraphQL complexity (KT-CT-1188) or node-count (KT-CT-1189) limit exceeded.
    NOT fixed by waiting — the request is too big. The caller should retry with a
    SMALLER window / fewer fields. Distinct from KrakenRateLimitError so the
    import narrows the window instead of pointlessly backing off."""


class KrakenCooldownError(KrakenAPIError):
    """GraphQL is in a post-403 cooldown; the call was short-circuited WITHOUT
    hitting the network. Transient — callers log quietly (the breaker already
    logged once) and try again after the cooldown."""


class KrakenEdgeBlockError(KrakenAPIError):
    """An intermediary (edge/WAF/proxy) returned HTTP 403 with an HTML error page
    — the request never reached Kraken. This is NOT an authentication failure and
    the API key is unaffected; it is distinguished from a genuine auth 403 by the
    response body, so EMT never tells the user to 'check API key' for a block."""


def person_message(e) -> Optional[str]:
    """What to tell a person about an Octopus error, or None when `e` is not one.

    An error's own text is for the log: a REST error names the URL it asked
    (`/v1/accounts/<account>/`, `/v1/electricity-meter-points/<MPAN>/meters/<serial>/…`) and
    quotes Octopus's reply, and it reached job statuses and the Settings page as it was (2 Nov
    2026). This says what happened and what to do, from the error's type and status alone."""
    if not isinstance(e, KrakenAPIError):
        return None
    if isinstance(e, KrakenEdgeBlockError):
        return ("Octopus's servers refused the request (HTTP 403). This is not your API key; "
                "EMT tries again later.")
    if isinstance(e, KrakenAuthError):
        return "Octopus refused the API key — check it in Settings."
    if isinstance(e, KrakenCooldownError):
        return "Octopus's API is paused after a refusal; EMT tries again after the cooldown."
    if isinstance(e, KrakenRateLimitError):
        return "Octopus's rate limit was reached; EMT tries again later."
    if isinstance(e, KrakenQueryTooLargeError):
        return "Octopus said the request was too large."
    if e.status:
        return "Octopus answered with an error (HTTP %d)." % e.status
    if "network error" in str(e):
        return "Octopus could not be reached."
    return "Octopus answered with an error."


def _looks_like_edge_block(body: str) -> bool:
    """True if a 403 body is an HTML error page (edge/WAF) rather than a JSON API
    error (auth/permission). Octopus's app layer returns JSON; an Akamai-style
    denial returns '<!DOCTYPE HTML ...>'."""
    return (body or "").lstrip()[:1] == "<"


# ── Tariff band from a statistic label ────────────────────────────────────────────────
# Octopus's bucket labels are REGION-SUFFIXED on the newer tariffs: a Southern account
# sees CONSUMPTION_CHARGE_ECO7_DAY_H, an East-Midlands one CONSUMPTION_CHARGE_ECO7_DAY_B.
# The suffix is the GSP group letter (A-P, no I or O) and there are fourteen of them, so
# it must never be enumerated or matched exactly — test the BUCKET NAME as a substring and
# the suffix is simply never read. The legacy Intelligent-Octopus vocabulary carries no
# suffix at all (bare OFF_PEAK / STANDARD_RATE), and the same substring test covers it.
#
# Vocabulary seen in the wild (two real accounts, regions B and H):
#   legacy IOG : OFF_PEAK, STANDARD_RATE
#   flat/fixed : CONSUMPTION
#   IOG-SMB v1 : CONSUMPTION_CHARGE_ECO7_DAY_x, CONSUMPTION_CHARGE_ECO7_NIGHT_x,
#                CONSUMPTION_CHARGE_EV_DEVICE_OFF_PEAK_x, CONSUMPTION_CHARGE_EV_DEVICE_PEAK_x
#   IOG-SMB v2 : HOME LOW RATE, HOME STANDARD RATE, EV LOW RATE, EV STANDARD RATE
#   expected   : an EV boost bucket. Octopus added EV_BOOST to its rate-type enums on
#                2026-09-28 (the day of the v2 rename); no product carries it yet, and its
#                bucket spelling is unknown — EV_BOOST, EV BOOST RATE, ..._EV_DEVICE_BOOST_x.
# Note the SAME band has several spellings: home off-peak is NIGHT (v1) or LOW RATE (v2),
# EV off-peak is OFF_PEAK (v1) or LOW RATE (v2).
#
# v2 landed between 2026-09-27T22:21Z and 2026-09-28T13:33Z, RETROSPECTIVELY — the API now
# serves the v2 labels for historical slots that were fetched under v1. Both vocabularies
# must stay supported: v1 for any cached/replayed payload, v2 for anything fetched now.
_OFF_PEAK_WORDS = ("OFF_PEAK", "OFFPEAK", "NIGHT", "LOW RATE", "LOW_RATE")
_PEAK_WORDS = ("PEAK", "DAY", "STANDARD_RATE", "STANDARD")

# Distinct unrecognised bucket labels already reported, so a vocabulary change is logged
# once per label rather than on every slot of every poll.
_UNKNOWN_BUCKET_LABELS: set = set()
# Boost-labelled buckets already reported: the first one is news (Octopus has shipped EV_BOOST),
# logged once per label.
_BOOST_BUCKET_LABELS: set = set()
# Heat-pump buckets already reported, likewise: the first one means a heat-pump tariff's breakdown
# (Octopus's HP_DEVICE, in its band enums by 2 Nov 2026) has reached this account.
_HP_BUCKET_LABELS: set = set()


def _is_heat_pump_label(lab: str) -> bool:
    """A heat-pump bucket, however it is spelled: the enum's `HP_DEVICE` anywhere in the label
    (`HP_DEVICE`, `CONSUMPTION_CHARGE_HP_DEVICE_…`), a label starting `HP_` or `HP `, or one
    naming HEAT PUMP. `lab` is already upper-cased and stripped."""
    return ("HP_DEVICE" in lab or lab.startswith("HP_") or lab.startswith("HP ")
            or "HEAT PUMP" in lab)


def bucket_side(label) -> Optional[str]:
    """'ev' | 'home' | None — which side of the Home/EV split a bucket belongs to.

    Recognises BOTH IOG-SMB vocabularies (v1 enum names, v2 display labels) and the
    pre-SMB single-bucket labels, which are all house. Returns None for anything else so
    the caller can REFUSE to classify rather than silently booking EV energy as home —
    the v2 rename did exactly that, and the `else: # home` catch-all it replaced made an
    account-wide loss of the EV split invisible (no flag, no log, no figure out of range).
    ORDER MATTERS: the EV test runs first because 'EV STANDARD RATE' also matches the
    home band words.

    An EV BOOST bucket is EV, however it is spelled (10 Oct 2026): any label starting `EV_` or
    `EV ` or carrying BOOST. Before, the enum's own spelling `EV_BOOST` matched nothing and
    was refused — that half-hour's EV split lost — and `EV_BOOST_PEAK` fell to the pre-SMB
    catch-all and was booked to the HOUSE. Its band is left to label_band (no band word in
    `EV_BOOST`: None, so the rate is resolved by time of day; a boost is a charge outside a
    dispatch, at the EV's standard rate). The first boost label seen is logged once.

    A heat-pump bucket is the HOUSE's (21 Nov 2026): Octopus's split is house/EV, and a heat pump
    is part of the house there; EMT's own device rows meter it. Before, a bare `HP_DEVICE` (or any
    spelling without a band word) matched nothing and refused the whole half-hour — its EV split
    withheld — while `HP_DEVICE_PEAK` reached the house only by its band word, unlogged. Tested
    before BOOST, so a heat-pump boost is not booked to the car. The first one seen is logged once."""
    lab = (label or "").upper().strip()
    if not lab:
        return None
    if _is_heat_pump_label(lab):
        if lab not in _HP_BUCKET_LABELS:
            _HP_BUCKET_LABELS.add(lab)
            logger.info("bucket_side: first heat-pump bucket %r — Octopus's HP_DEVICE is in use; "
                        "booked to the house", label)
        return "home"
    if "BOOST" in lab:
        if lab not in _BOOST_BUCKET_LABELS:
            _BOOST_BUCKET_LABELS.add(lab)
            logger.info("bucket_side: first boost-labelled bucket %r — Octopus's EV_BOOST "
                        "(28 Sep 2026) is in use; booked to the EV", label)
        return "ev"
    if "EV_DEVICE" in lab or lab.startswith("EV ") or lab.startswith("EV_"):
        return "ev"
    if "ECO7" in lab or lab.startswith("HOME "):
        return "home"
    # pre-SMB / flat: one un-prefixed bucket, all of it house.
    if any(w in lab for w in ("OFF_PEAK", "OFFPEAK", "NIGHT", "STANDARD_RATE",
                              "STANDARD", "PEAK", "DAY", "CONSUMPTION")):
        return "home"
    return None


def label_band(label) -> Optional[bool]:
    """True = off-peak, False = peak, None = the label carries no band signal.

    ORDER MATTERS: "PEAK" is a substring of "OFF_PEAK", so off-peak is tested first.
    A flat tariff's bare CONSUMPTION label returns None deliberately — it has no band,
    and None lets _tariff_rate_for resolve by time of day rather than forcing the
    day's high rate. STANDARD_RATE must stay False: export slots arrive labelled that
    way and a published-rate import's schedule lookup depends on False, not None."""
    lab = (label or "").upper()
    if not lab:
        return None
    if any(w in lab for w in _OFF_PEAK_WORDS):
        return True
    if any(w in lab for w in _PEAK_WORDS):
        return False
    return None


class KrakenAPIClient:
    """Async REST client for the Octopus/Kraken public API.

    Usage:
        async with KrakenAPIClient(api_key, account_number) as client:
            account = await client.get_account()

    Or manage the session yourself by passing one in; the client will not
    close a session it did not create.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        account_number: Optional[str] = None,
        *,
        email: Optional[str] = None,
        password: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        graphql_url: Optional[str] = None,
        session: Optional[aiohttp.ClientSession] = None,
        timeout: int = _DEFAULT_TIMEOUT,
        token_store=None,
        public: bool = False,
    ):
        # Two ways in (EDF support design, 3 Dec 2026): an API key (Octopus), or an email and
        # password (EDF, whose key is regenerated and cannot be read back). Given both, the login
        # wins: it survives a key reset.
        self._login = (email, password) if (email and password) else None
        # `public`: no credentials at all, for what Octopus publishes to anyone (Agile's prices for
        # an account with another supplier). REST only; GraphQL needs a sign-in and refuses.
        self.public = bool(public) and not api_key and not self._login
        if not api_key and not self._login and not self.public:
            raise ValueError("api_key is required")
        self._api_key = None if self._login else api_key
        self.account_number = account_number
        self.base_url = base_url.rstrip("/")
        # GraphQL lives on the same host as REST; for Octopus's default host this is exactly
        # DEFAULT_GRAPHQL_URL.
        self.graphql_url = graphql_url or f"{self.base_url}/v1/graphql/"
        # Set when the supplier refuses the credentials: a 401 that a fresh login (login mode) did
        # not cure, or the login itself. Cleared by any success. The page's banner reads it.
        self.auth_rejected = False
        # Login mode only: the login was refused, so no further call is made — never a retry.
        self.login_refused = False
        self._login_refused_logged = False
        # Login mode: where the token is kept across restarts ({load() -> str|None, save(str)}),
        # so a restart does not sign in again while the last token is good.
        self._token_store = token_store if self._login else None
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session = session
        self._owns_session = session is None
        self._closed = False               # set by close(); a closed client opens no new session
        # GraphQL token cache (obtained lazily, refreshed before exp).
        self._gql_token: Optional[str] = None
        self._gql_token_exp: Optional[float] = None
        # Login mode: when the last unplanned sign-in happened (time.time()), for _FORCED_LOGIN_FLOOR.
        self._forced_login_at: Optional[float] = None
        self._no_exp_logged = False
        # One-shot: deprecation introspection runs once per process (first
        # get_dispatches). See check_field_deprecations. last_deprecations is
        # None until the first successful check, then a (possibly empty) list of
        # {kind,type,name,reason} dicts the engine surfaces to HA.
        self._deprecation_checked = False
        self.last_deprecations: Optional[list] = None
        # GraphQL edge-403 circuit breaker (see _GQL_BREAKER_* and _graphql).
        self._gql_cooldown_until = 0.0      # time.monotonic() deadline
        self._gql_cooldown_backoff = 0.0    # current cooldown length (s)
        self._gql_cooldown_logged = False   # log the block once per episode

    # ── GraphQL edge-403 circuit breaker ─────────────────────────────────
    def _gql_cooldown_remaining(self) -> float:
        """Seconds until GraphQL may be tried again (0 if not cooling down)."""
        return max(0.0, self._gql_cooldown_until - time.monotonic())

    def _open_gql_cooldown(self, body: str = "") -> None:
        """Enter/extend the GraphQL cooldown after an edge 403 (exponential)."""
        self._gql_cooldown_backoff = min(
            _GQL_BREAKER_CAP,
            self._gql_cooldown_backoff * 2 if self._gql_cooldown_backoff
            else _GQL_BREAKER_BASE)
        self._gql_cooldown_until = time.monotonic() + self._gql_cooldown_backoff
        if not self._gql_cooldown_logged:
            edge = "edge/WAF " if _looks_like_edge_block(body) else ""
            logger.warning(
                "GraphQL %s403 — pausing GraphQL (Mini + dispatch) for %.0fs. "
                "Retrying every poll only prolongs the block; if this persists, "
                "this instance's Octopus GraphQL session is likely throttled.",
                edge, self._gql_cooldown_backoff)
            self._gql_cooldown_logged = True

    def _reset_gql_cooldown(self) -> None:
        """Clear the cooldown after a successful GraphQL call."""
        if self._gql_cooldown_backoff or self._gql_cooldown_until:
            logger.info("GraphQL recovered — clearing 403 cooldown")
        self._gql_cooldown_until = 0.0
        self._gql_cooldown_backoff = 0.0
        self._gql_cooldown_logged = False

    # ── session lifecycle ────────────────────────────────────────────────
    async def __aenter__(self) -> "KrakenAPIClient":
        self._closed = False
        if self._session is None:
            # NB: do NOT set session-level auth. The REST surface uses Basic
            # auth (API key as username) applied PER-REQUEST; GraphQL uses a JWT.
            # A session-level BasicAuth would attach to GraphQL calls too and be
            # rejected ("Authorization header is not a valid credential").
            self._session = aiohttp.ClientSession(timeout=self._timeout)
            self._owns_session = True
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def close(self) -> None:
        # A closed client stays closed (28 Oct 2026): a task still holding it — the ask, when a
        # restart replaced the engine's client under it — had `_ensure_session` open a NEW
        # session on it, which nothing ever closed ("Unclosed client session", dev, ~hourly).
        self._closed = True
        if self._session is not None and self._owns_session:
            await self._session.close()
            self._session = None

    def _ensure_session(self) -> aiohttp.ClientSession:
        if self._closed:
            raise KrakenAPIError("Kraken client closed (replaced by a reconnect or a restart)")
        if self._session is None:
            # Lazily create even outside the context manager. No session-level
            # auth — REST applies Basic auth per-request (see _rest_auth).
            self._session = aiohttp.ClientSession(timeout=self._timeout)
            self._owns_session = True
        return self._session

    @property
    def uses_login(self) -> bool:
        """True when this client signs in with email and password (EDF), not an API key."""
        return self._login is not None

    @property
    def _rest_auth(self) -> "aiohttp.BasicAuth":
        """Basic auth for the REST surface — API key as username, empty
        password. Applied PER-REQUEST so it never leaks onto GraphQL calls."""
        return aiohttp.BasicAuth(self._api_key, "")

    async def _rest_request_kwargs(self, *, force: bool = False) -> dict:
        """The REST request's credentials. Key mode: Basic auth, as it always was. Login mode: the
        login's token as `Authorization: JWT <token>` (an EDF account accepts it on REST)."""
        if self._login:
            token = await self._get_gql_token(force=force)
            return {"headers": {"Authorization": f"JWT {token}"}}
        if self.public:
            return {}
        return {"auth": self._rest_auth}

    def _forced_login_allowed(self) -> bool:
        """Login mode: may a refused token be answered by signing in again now? Once per
        _FORCED_LOGIN_FLOOR, so a request refused for some other reason cannot sign in on every
        poll (design §4: few sign-ins)."""
        now = time.time()
        if self._forced_login_at is not None and now - self._forced_login_at < _FORCED_LOGIN_FLOOR:
            return False
        self._forced_login_at = now
        return True

    def _refuse_if_login_refused(self) -> None:
        """No network once a login was refused (design §4): every call raises at once."""
        if self.login_refused:
            raise KrakenLoginRefusedError(
                "the supplier refused the login — enter the password again in Settings",
                status=401)

    # ── low-level GET with paging ────────────────────────────────────────
    async def _get(self, path: str, params: Optional[dict] = None,
                   *, _retried: bool = False) -> dict:
        """GET a single JSON object from an absolute path or full URL.

        Login mode: a 401 drops the token and signs in once more, then retries once; a second 401
        is a refusal (auth_rejected)."""
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        self._refuse_if_login_refused()
        session = self._ensure_session()
        req = await self._rest_request_kwargs(force=_retried)
        try:
            async with session.get(url, params=params, **req) as resp:
                if resp.status == 401:
                    if self._login and not _retried and self._forced_login_allowed():
                        relogin = True
                    else:
                        self.auth_rejected = True
                        raise KrakenAuthError(
                            "authentication failed (401) — check %s"
                            % ("email and password" if self._login else "API key"), status=401)
                else:
                    relogin = False
                    if resp.status == 403:
                        text = await resp.text()
                        if _looks_like_edge_block(text):
                            # HTML 403 = an edge/WAF is blocking us; the request never
                            # reached Kraken. NOT a key problem — say so, so the user
                            # doesn't rotate a working key.
                            raise KrakenEdgeBlockError(
                                "REST blocked by supplier edge/WAF (HTTP 403) — the "
                                "endpoint is refusing requests; this is NOT an API key "
                                "problem", status=403)
                        raise KrakenAuthError(
                            "authentication failed (403) — check API key / permissions",
                            status=403)
                    if resp.status == 429:
                        raise KrakenRateLimitError(
                            "REST rate limit hit (429)", status=resp.status)
                    if resp.status >= 400:
                        text = await resp.text()
                        raise KrakenAPIError(
                            f"HTTP {resp.status} for {url}: {text[:200]}",
                            status=resp.status)
                    out = await resp.json()
                    self.auth_rejected = False
                    return out
        except aiohttp.ClientError as e:
            # Network-level failure — distinct from an HTTP error response.
            raise KrakenAPIError(f"network error for {url}: {e}") from e
        # Login mode, first 401: the token may have been revoked before its expiry. Drop it, sign
        # in once more (forced), and retry once.
        if relogin:
            self._gql_token = None
            self._gql_token_exp = None
            return await self._get(path, params, _retried=True)
        raise KrakenAPIError(f"no response for {url}")   # unreachable

    async def _get_paginated(self, path: str,
                             params: Optional[dict] = None) -> list[dict]:
        """Follow `next` cursors, accumulating `results`. Bounded to avoid
        runaway loops on a misbehaving endpoint."""
        params = dict(params or {})
        params.setdefault("page_size", _PAGE_SIZE)
        results: list[dict] = []
        url: Optional[str] = path
        guard = 0
        while url and guard < 500:
            guard += 1
            page = await self._get(url, params if guard == 1 else None)
            results.extend(page.get("results", []) or [])
            url = page.get("next")  # absolute URL or None
        return results

    # ── account ───────────────────────────────────────────────────────────
    async def get_account(self, account_number: Optional[str] = None) -> dict:
        """GET /v1/accounts/<account>/ — MPAN(s), serials, tariff history."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number is required for get_account")
        logger.info("get_account: fetching account %s", _mask(acct))
        return await self._get(f"/v1/accounts/{acct}/")

    # ── consumption ────────────────────────────────────────────────────────
    async def get_consumption(
        self, mpan: str, serial: str,
        *, period_from: Optional[str] = None, period_to: Optional[str] = None,
        order_by: str = "period",
    ) -> list[dict]:
        """Half-hourly consumption for an electricity meter.

        Returns the raw results list: dicts of
        {consumption, interval_start, interval_end}. For an export MPAN the
        same shape is returned but `consumption` is the exported kWh.

        order_by='period' returns earliest-first (what the ingester wants for
        sequential block writes).

        A bounded window longer than _CONSUMPTION_CHUNK is asked in pieces that each fit on one
        page, and the rows joined: one half-hour once, in order. EDF's second page of a 53-day
        window repeated some half-hours and left out others, scattered across it (8 Dec 2026:
        2,516 rows, 145 half-hours missing, each returned by a one-day ask), so no answer here
        rests on a second page. REST includes the period_to half-hour, so the pieces' shared
        boundary comes back twice and is kept once. A piece whose answer still repeats a
        half-hour (a supplier paging smaller than it says, out of order) is asked again a day at a
        time, with a warning; a sound answer costs no extra ask.
        """
        path = (f"/v1/electricity-meter-points/{mpan}"
                f"/meters/{serial}/consumption/")
        windows = _consumption_windows(period_from, period_to)
        rows: list[dict] = []
        extra = 0
        for lo, hi in windows:
            params: dict[str, Any] = {"order_by": order_by}
            if lo:
                params["period_from"] = lo
            if hi:
                params["period_to"] = hi
            got = await self._get_paginated(path, params)
            dup = _repeats_a_half_hour(got)
            days = _consumption_windows(lo, hi, _CONSUMPTION_RETRY_CHUNK) if dup else []
            if len(days) > 1:
                # the answer repeats half-hours, so it is missing others: a page the supplier
                # did not keep in order. Each day fits on any page — ask them one at a time.
                logger.warning("get_consumption: mpan=%s %s..%s repeated %d half-hour(s) — "
                               "asking it again a day at a time (%d asks)",
                               _mask(mpan), lo, hi, dup, len(days))
                got = []
                for dlo, dhi in days:
                    got.extend(await self._get_paginated(
                        path, {"order_by": order_by, "period_from": dlo, "period_to": dhi}))
                extra += len(days)
            elif dup:
                logger.warning("get_consumption: mpan=%s %s..%s repeated %d half-hour(s)",
                               _mask(mpan), lo, hi, dup)
            rows.extend(got)
        rows = _one_row_a_half_hour(rows, newest_first=order_by.startswith("-"))
        logger.info("get_consumption: mpan=%s serial=%s → %d rows%s",
                    _mask(mpan), _mask(serial), len(rows),
                    " (%d asks)" % (len(windows) + extra) if len(windows) + extra > 1 else "")
        return rows

    async def get_unit_rates(
        self, product_code: str, tariff_code: str,
        *, rate_type: str = "standard-unit-rates",
        period_from: Optional[str] = None, period_to: Optional[str] = None,
    ) -> list[dict]:
        """Unit rates for a tariff. `rate_type` selects the REST rate bucket:
        the classic `standard-unit-rates`, or — for the new IOG time-of-use /
        6-hour-cap tariff (IOG-SMB-TOU) which drops `standard-unit-rates` — one
        of `day-unit-rates`, `night-unit-rates`, `ev-device-peak-unit-rates`,
        `ev-device-off-peak-unit-rates`. Returns results list of
        {value_exc_vat, value_inc_vat, valid_from, valid_to}."""
        path = (f"/v1/products/{product_code}/electricity-tariffs/"
                f"{tariff_code}/{rate_type}/")
        params: dict[str, Any] = {}
        if period_from:
            params["period_from"] = period_from
        if period_to:
            params["period_to"] = period_to
        return await self._get_paginated(path, params)

    async def get_products(self) -> list[dict]:
        """BL-103: Octopus's product list (public), for the current Agile products. Each
        {code, direction, display_name, available_from, available_to, is_business, is_prepay, ...}."""
        return await self._get_paginated("/v1/products/", {"brand": "OCTOPUS_ENERGY"})

    async def get_standing_charges(
        self, product_code: str, tariff_code: str,
        *, period_from: Optional[str] = None, period_to: Optional[str] = None,
    ) -> list[dict]:
        """standing-charges for a tariff. Same result shape as unit rates."""
        path = (f"/v1/products/{product_code}/electricity-tariffs/"
                f"{tariff_code}/standing-charges/")
        params: dict[str, Any] = {}
        if period_from:
            params["period_from"] = period_from
        if period_to:
            params["period_to"] = period_to
        return await self._get_paginated(path, params)

    # ── discovery ─────────────────────────────────────────────────────────
    @staticmethod
    def _tariff_to_product_code(tariff_code: str) -> Optional[str]:
        """Derive the product code from a tariff code.

        Tariff codes look like 'E-1R-VAR-22-11-01-N' or
        'E-1R-AGILE-FLEX-22-11-25-A'. The product code is the middle, with the
        leading 'E-1R-' (energy / register count) and the trailing region
        letter stripped: 'VAR-22-11-01' / 'AGILE-FLEX-22-11-25'.

        Returns None if the code doesn't match the expected shape.
        """
        parts = tariff_code.split("-")
        if len(parts) < 4:
            return None
        # Strip leading E/G + register marker (first 2 parts) and trailing
        # single-letter region (last part).
        middle = parts[2:-1]
        return "-".join(middle) if middle else None

    @staticmethod
    def _current_agreement(agreements: list[dict], now=None) -> Optional[dict]:
        """The agreement in force `now` (UTC; the clock's by default): started, and not ended — an open
        one, or a fixed-term one whose `valid_to` is to come. A zero-length agreement (`valid_to` at
        or before `valid_from`, a blip Octopus lists) is never in force; of several in force, the
        latest start. With none in force, the latest started one, blips left out; else the latest.

        It was "the one with no valid_to, else the latest start" (4 Nov 2026, a beta tester): every
        agreement of a fixed-term tariff has a valid_to, and a zero-length Agile blip two days after
        the IOG-SMB loyalty fixed started was "the latest" — discovery's current tariff, and the live
        half-hours took its standing charge. An open renewal starting in the future was taken over
        the agreement running too."""
        if not agreements:
            return None
        from datetime import datetime, timezone

        def _t(v):
            if not v:
                return None
            try:
                d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            except ValueError:
                return None
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        rows = [(a, _t(a.get("valid_from")), _t(a.get("valid_to"))) for a in agreements]
        real = [r for r in rows if r[1] is not None and (r[2] is None or r[2] > r[1])]
        on = [r for r in real if r[1] <= now and (r[2] is None or now < r[2])]
        if on:
            return max(on, key=lambda r: r[1])[0]
        started = [r for r in real if r[1] <= now]
        if started:
            return max(started, key=lambda r: r[1])[0]
        return sorted(agreements, key=lambda a: a.get("valid_from") or "")[-1]

    async def auto_discover(self, account_number: Optional[str] = None) -> dict:
        """Inspect the account and return the meter identifiers EMT needs.

        Returns:
            {
              "account_number": str,
              "import": {"mpan","serial","tariff_code","product_code",
                         "agreements"} | None,
              "export": {...} | None,            # present if an is_export MPAN
              "properties": int,                 # property count seen
              "warnings": [str, ...],
            }

        Single-property is the supported scope. If multiple active properties
        are present a warning is added and the first move-in (not moved_out)
        property is used. The caller (Settings UI) surfaces warnings.

        Open-question notes (verify live):
          - Q3 export MPAN: identified here via the `is_export` flag on the
            electricity_meter_point. If a separate export MPAN isn't flagged,
            export stays None and REST export settlement is unavailable.
        """
        account = await self.get_account(account_number)
        acct_no = account.get("number")
        all_props = account.get("properties", []) or []
        warnings: list[str] = []

        # Active properties: not moved out.
        active = [p for p in all_props if not p.get("moved_out_at")] or all_props
        if len(active) > 1:
            warnings.append(
                f"{len(active)} active properties found; EMT supports a single "
                "property. Using the first. Configure manually if this is wrong.")
        prop = active[0] if active else None

        result: dict[str, Any] = {
            "account_number": acct_no,
            "import": None,
            "export": None,
            "properties": len(active),
            "warnings": warnings,
        }
        if prop is None:
            warnings.append("no property found on account")
            return result

        for emp in prop.get("electricity_meter_points", []) or []:
            mpan = emp.get("mpan")
            meters = emp.get("meters", []) or []
            _active_meter = _pick_active_meter(meters)
            serial = _active_meter.get("serial_number") if _active_meter else None
            agreement = self._current_agreement(emp.get("agreements", []) or [])
            tariff_code = agreement.get("tariff_code") if agreement else None
            product_code = (self._tariff_to_product_code(tariff_code)
                            if tariff_code else None)
            entry = {
                "mpan": mpan,
                "serial": serial,
                "tariff_code": tariff_code,
                "product_code": product_code,
                "agreements": emp.get("agreements", []) or [],
            }
            if emp.get("is_export"):
                if result["export"] is None:
                    result["export"] = entry
            else:
                if result["import"] is None:
                    result["import"] = entry

        if result["import"] is None:
            warnings.append("no import MPAN found on property")
        if len(meters_with_multiple := [
                emp for emp in (prop.get("electricity_meter_points", []) or [])
                if len(emp.get("meters", []) or []) > 1]) > 0:
            warnings.append(
                "a meter point has multiple meters (e.g. after an exchange); "
                "selected the current (newest) meter for settlement. If DCC "
                "import settlement stays stuck, your active serial may differ — "
                "verify against your latest meter.")

        logger.info(
            "auto_discover: account=%s import_mpan=%s export_mpan=%s props=%d",
            _mask(acct_no),
            _mask(result["import"]["mpan"]) if result["import"] else "<none>",
            _mask(result["export"]["mpan"]) if result["export"] else "<none>",
            result["properties"])
        return result

    async def test_connection(self, account_number: Optional[str] = None) -> dict:
        """Lightweight credential check for the Settings 'Test' button.

        Returns {"ok": bool, "detail": str, "account_number": str|None}.
        Never raises — converts errors into a structured result so the UI can
        show a clean message.
        """
        try:
            account = await self.get_account(account_number)
            return {
                "ok": True,
                "detail": "connected",
                "account_number": account.get("number"),
            }
        except KrakenEdgeBlockError:
            return {"ok": False,
                    "detail": "temporarily blocked by the supplier (edge/WAF) — "
                              "not an API key problem; try again shortly",
                    "account_number": None}
        except KrakenAuthError as e:
            return {"ok": False,
                    "detail": "auth failed — check %s"
                              % ("email and password" if self._login else "API key"),
                    "account_number": None}
        except KrakenRateLimitError:
            return {"ok": False, "detail": "rate limited — try again shortly",
                    "account_number": None}
        except KrakenAPIError as e:
            return {"ok": False, "detail": str(e), "account_number": None}
        except Exception as e:  # noqa: BLE001 — UI must never see a stack trace
            return {"ok": False, "detail": f"unexpected error: {e}",
                    "account_number": None}

    # ── GraphQL ───────────────────────────────────────────────────────────
    async def _graphql(self, query: str, variables: Optional[dict] = None,
                       *, authenticated: bool = True) -> dict:
        """POST a GraphQL query/mutation with bounded exponential backoff.

        Retries the documented rate-limit code (KT-CT-1199), HTTP 429/5xx, and
        transient transport/timeout errors with exponential delays plus jitter,
        up to _GQL_MAX_RETRIES. Non-retryable errors (auth, other 4xx, GraphQL
        logic errors) propagate immediately. Returns the `data` object.

        Circuit breaker: while a post-403 cooldown is active the call is
        short-circuited with KrakenCooldownError (no network); a successful call
        clears the cooldown.
        """
        remaining = self._gql_cooldown_remaining()
        if remaining > 0:
            raise KrakenCooldownError(
                f"GraphQL cooling down after 403 ({remaining:.0f}s remaining)",
                status=403)
        last_exc: Optional[Exception] = None
        for attempt in range(_GQL_MAX_RETRIES + 1):
            try:
                data = await self._graphql_attempt(
                    query, variables, authenticated=authenticated)
                self._reset_gql_cooldown()
                return data
            except KrakenRateLimitError as e:
                last_exc = e
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                last_exc = e  # transient transport / timeout
            if attempt >= _GQL_MAX_RETRIES:
                break
            delay = min(_GQL_BACKOFF_CAP, _GQL_BACKOFF_BASE * (2 ** attempt))
            delay += random.uniform(0.0, delay * 0.25)  # jitter, avoid thundering herd
            logger.warning("GraphQL retry %d/%d in %.1fs after %s",
                           attempt + 1, _GQL_MAX_RETRIES, delay,
                           type(last_exc).__name__)
            await asyncio.sleep(delay)
        # Retries exhausted — surface a uniform error to callers.
        if isinstance(last_exc, KrakenRateLimitError):
            raise last_exc
        raise KrakenAPIError(
            f"GraphQL network error after retries: {last_exc}") from last_exc

    async def _graphql_attempt(self, query: str, variables: Optional[dict] = None,
                               *, authenticated: bool = True) -> dict:
        """One GraphQL attempt; in login mode a refused token signs in once more and retries once,
        as REST's 401 does (_get).

        The fresh login is _get_gql_token's: if the supplier refuses *it*, that is a refused login
        (banner, no further calls). If the login is accepted and the request is still refused, the
        credentials are good and the request is the problem: it raises for this call alone."""
        try:
            return await self._graphql_once(query, variables, authenticated=authenticated)
        except KrakenTokenRejectedError:
            if not (authenticated and self._login and self._forced_login_allowed()):
                raise
        logger.warning("kraken: %s refused the login token before its expiry; signing in again "
                       "once", self.base_url)
        self._gql_token = None
        self._gql_token_exp = None
        await self._get_gql_token(force=True)
        return await self._graphql_once(query, variables, authenticated=authenticated)

    async def _graphql_once(self, query: str, variables: Optional[dict] = None,
                            *, authenticated: bool = True) -> dict:
        """A single GraphQL attempt (retry policy lives in _graphql).

        The Octopus GraphQL API always returns HTTP 200; errors arrive in the
        response `errors` array. We translate the documented rate-limit code
        (KT-CT-1199) and HTTP 429/5xx to KrakenRateLimitError (retryable), and
        any other error to KrakenAPIError. Transport/timeout errors propagate so
        the wrapper can retry them.
        """
        headers = {"Content-Type": "application/json"}
        if authenticated:
            token = await self._get_gql_token()
            # Authorization header uses the 'JWT ' prefix — confirmed by working
            # examples (Octopus mobile app + livehybrid gist both send
            # "authorization: JWT <token>"). The token alone is rejected.
            headers["Authorization"] = f"JWT {token}"
        session = self._ensure_session()
        body = {"query": query, "variables": variables or {}}
        # The session carries NO default auth (REST applies Basic per-request),
        # so GraphQL requests send only our explicit headers. Transport errors
        # (aiohttp.ClientError / asyncio.TimeoutError) are left to propagate.
        async with session.post(self.graphql_url, json=body,
                                headers=headers) as resp:
            # 200 expected even on error; still guard transport-level codes.
            if resp.status == 429 or resp.status >= 500:
                text = await resp.text()
                raise KrakenRateLimitError(
                    f"GraphQL retryable HTTP {resp.status}: {text[:200]}",
                    status=resp.status)
            if resp.status >= 400:
                text = await resp.text()
                if resp.status == 403:
                    # Edge/WAF block — open the circuit breaker so we stop
                    # hammering (and flooding the log) until it clears.
                    self._open_gql_cooldown(text)
                raise KrakenAPIError(
                    f"GraphQL HTTP {resp.status}: {text[:200]}",
                    status=resp.status)
            payload = await resp.json()

        errors = payload.get("errors")
        if errors:
            codes = [self._error_code(e) for e in errors]
            if _GQL_RATE_LIMIT_CODE in codes:
                raise KrakenRateLimitError(
                    "GraphQL rate limit (KT-CT-1199)", status=429)
            # Complexity / node-count limits: the request is too big. Waiting
            # won't help — surface distinctly so the caller shrinks the window.
            if _GQL_COMPLEXITY_CODE in codes or _GQL_NODE_LIMIT_CODE in codes:
                which = ("complexity (>200)" if _GQL_COMPLEXITY_CODE in codes
                         else "node count (>10,000)")
                logger.warning(
                    "kraken_query_too_large: GraphQL %s limit exceeded on "
                    "operation=%s — this needs a SMALLER window, not a retry.",
                    which, _operation_name(query))
                raise KrakenQueryTooLargeError(
                    f"GraphQL query too large: {which} limit exceeded")
            # Schema-drift canary: a renamed/removed/disabled field is how a Kraken
            # API change first reaches us. Surface it LOUDLY and with a greppable
            # token so it stands out from generic "unavailable" lines — this turns
            # every running instance into a passive drift detector, no extra creds.
            drift = _schema_drift_errors(errors)
            if drift:
                logger.error(
                    "kraken_schema_drift: Octopus/Kraken rejected fields this query "
                    "depends on — a schema change has likely broken it. Check "
                    "https://developer.oegb-kraken.energy/announcements and migrate. "
                    "operation=%s errors=%s",
                    _operation_name(query),
                    [d.get("message") for d in drift])
            msg = "; ".join(str(e.get("message", e)) for e in errors)
            if authenticated and any(c in _GQL_TOKEN_ERROR_CODES for c in codes):
                raise KrakenTokenRejectedError(f"GraphQL token refused: {msg}", status=401)
            raise KrakenAPIError(f"GraphQL error: {msg}")
        return payload.get("data", {}) or {}

    @staticmethod
    def _error_code(err: dict) -> Optional[str]:
        """Extract a Kraken error code from a GraphQL error object.

        Code can appear as err['extensions']['errorCode'] or err['extensions']
        ['errorType']; tolerate both and a bare 'code'.
        """
        ext = err.get("extensions", {}) or {}
        return ext.get("errorCode") or ext.get("errorType") or err.get("code")

    async def _get_gql_token(self, *, force: bool = False) -> str:
        """Return a valid JWT, obtaining/refreshing via obtainKrakenToken.

        Cached and reused until within _TOKEN_REFRESH_SKEW seconds of its exp
        claim. Network-cheap: one mutation per ~hour of token lifetime.

        Login mode (EDF): the mutation takes {email, password}; a token kept by the token store is
        used first, so a restart does not sign in again while it is good. A refused login sets
        login_refused and is never retried (design §4); rate limits, the cooldown, the edge block
        and transport errors keep their own handling and are never read as a refusal.
        """
        import time
        self._refuse_if_login_refused()
        if self.public:
            raise KrakenAuthError("a public client has no sign-in", status=401)
        if (not force and self._gql_token
                and self._gql_token_exp
                and time.time() < self._gql_token_exp - _TOKEN_REFRESH_SKEW):
            return self._gql_token
        if not force and self._token_store is not None and not self._gql_token:
            try:
                kept = self._token_store.load()
            except Exception:
                kept = None
            exp = jwt_expires_at(kept) if kept else None
            if kept and exp and time.time() < exp - _TOKEN_REFRESH_SKEW:
                self._gql_token, self._gql_token_exp = kept, exp
                logger.info("_get_gql_token: using the kept login token (exp=%s)", exp)
                return kept

        # Use the typed-variable mutation form that Octopus's own example repo
        # (octoenergy/oejp-api-example) and working community integrations use:
        # the input is a single $input variable of type ObtainJSONWebTokenInput!,
        # with the API key under the 'APIKey' field. This is more robust than
        # inlining {APIKey: $apiKey} and matches the canonical shape.
        mutation = (
            "mutation getToken($input: ObtainJSONWebTokenInput!) {"
            "  obtainKrakenToken(input: $input) { token } }"
        )
        if self._login:
            email, password = self._login
            creds = {"email": email, "password": password}
        else:
            creds = {"APIKey": self._api_key}
        try:
            data = await self._graphql(mutation, {"input": creds}, authenticated=False)
        except (KrakenRateLimitError, KrakenQueryTooLargeError, KrakenCooldownError):
            raise
        except KrakenAPIError as e:
            # A GraphQL error on the login (no HTTP status: Kraken answers 200 with `errors`) is
            # the supplier refusing it. An HTTP error or a network failure is not.
            if self._login and e.status is None and not str(e).startswith("GraphQL network"):
                self._refuse_login()
            raise
        token = (data.get("obtainKrakenToken") or {}).get("token")
        if not token:
            if self._login:
                self._refuse_login()
            raise KrakenAuthError("obtainKrakenToken returned no token")
        self._gql_token = token
        self._gql_token_exp = jwt_expires_at(token)
        if self._gql_token_exp is None and self._login:
            # No exp claim: assume a lifetime rather than sign in again before every call.
            self._gql_token_exp = time.time() + _TOKEN_ASSUMED_LIFETIME
            if not self._no_exp_logged:
                logger.info("_get_gql_token: the login token carries no expiry; reusing it for "
                            "%d minutes", _TOKEN_ASSUMED_LIFETIME // 60)
                self._no_exp_logged = True
        if self._token_store is not None:
            try:
                self._token_store.save(token)
            except Exception as e:  # noqa: BLE001 — keeping it is a saving, not a need
                logger.warning("_get_gql_token: could not keep the login token: %s",
                               type(e).__name__)
        logger.info("_get_gql_token: obtained token (exp=%s)",
                    self._gql_token_exp)
        return token

    def _refuse_login(self) -> None:
        """The supplier refused the login: stop every call until new credentials arrive, and say
        so once. Never names the email or the password."""
        self.login_refused = True
        self.auth_rejected = True
        self._gql_token = None
        self._gql_token_exp = None
        if self._token_store is not None:
            # The store forgets the token and records the refusal where a new client (the hourly
            # discovery retry, a restart) will see it.
            for step in (lambda: self._token_store.save(None),
                         getattr(self._token_store, "refused", None)):
                if step is None:
                    continue
                try:
                    step()
                except Exception:
                    pass
        if not self._login_refused_logged:
            logger.warning("kraken login refused by %s — EMT makes no further calls until the "
                           "password is entered again in Settings", self.base_url)
            self._login_refused_logged = True
        raise KrakenLoginRefusedError(
            "the supplier refused the login — check the email and password", status=401)

    async def get_agreement_unit_rates(self, account_number: Optional[str] = None) -> list[dict]:
        """Each electricity agreement's unit rate as the account states it, for a product the
        supplier does not publish (EDF's export, whose `standard-unit-rates` answers 404; EDF support
        design §8). One GraphQL call. Single-rate (StandardTariff) agreements only: a multi-rate one
        is published on every account seen. Returns [{mpan, tariff_code, valid_from, valid_to,
        unit_rate, pre_vat_unit_rate}] in pence; a rate the account leaves empty is None."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_agreement_unit_rates")
        query = (
            "query agreementRates($acc: String!) {"
            "  account(accountNumber: $acc) {"
            "    electricityAgreements {"
            "      validFrom validTo meterPoint { mpan }"
            "      tariff { ... on StandardTariff { tariffCode unitRate preVatUnitRate } } } } }"
        )
        data = await self._graphql(query, {"acc": acct})
        out = []
        for agr in ((data.get("account") or {}).get("electricityAgreements") or []):
            tariff = agr.get("tariff") or {}
            if not tariff.get("tariffCode"):
                continue                      # not a single-rate tariff
            out.append({"mpan": (agr.get("meterPoint") or {}).get("mpan"),
                        "tariff_code": tariff.get("tariffCode"),
                        "valid_from": agr.get("validFrom"), "valid_to": agr.get("validTo"),
                        "unit_rate": tariff.get("unitRate"),
                        "pre_vat_unit_rate": tariff.get("preVatUnitRate")})
        return out

    async def get_device_id(self, account_number: Optional[str] = None
                            ) -> Optional[str]:
        """Discover the Octopus Mini deviceId via GraphQL, or None if absent.

        account → electricityAgreements(active) → meterPoint → meters →
        smartDevices → deviceId. Returns the first deviceId found.
        """
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_device_id")
        query = (
            "query devices($acc: String!) {"
            "  account(accountNumber: $acc) {"
            "    electricityAgreements(active: true) {"
            "      meterPoint { meters(includeInactive: false) {"
            "        smartDevices { deviceId } } } } } }"
        )
        data = await self._graphql(query, {"acc": acct})
        account = data.get("account") or {}
        for agr in account.get("electricityAgreements", []) or []:
            mp = agr.get("meterPoint") or {}
            for meter in mp.get("meters", []) or []:
                for dev in meter.get("smartDevices", []) or []:
                    did = dev.get("deviceId")
                    if did:
                        logger.info("get_device_id: found device %s",
                                    _mask(did))
                        return did
        # No device found. Log the shape we got (keys only, no values) so a
        # wrong query path is diagnosable from logs without leaking data — this
        # GraphQL surface is unverified against live hardware (open question Q4).
        try:
            agr_count = len(account.get("electricityAgreements") or [])
            logger.info("get_device_id: no smart device (Mini) found — "
                        "account keys=%s, electricityAgreements=%d",
                        sorted((account or {}).keys()), agr_count)
        except Exception:
            logger.info("get_device_id: no smart device (Mini) found on account")
        return None

    async def get_telemetry(
        self, device_id: str, start: str, end: str,
        *, grouping: str = "TEN_SECONDS",
    ) -> list[dict]:
        """smartMeterTelemetry for a Mini device over [start, end].

        Returns the list of telemetry points; each dict has (per the schema):
        readAt, demand, consumption, consumptionDelta. The Mini
        boundary logic (Chunk 7) picks the reading nearest the boundary. `costDelta`
        is not selected: EMT never read it, and Octopus deprecated it (removal on or
        after 2027-12-01, #375).
        """
        query = (
            "query telemetry($id: String!, $start: DateTime!, $end: DateTime!, "
            "$grouping: TelemetryGrouping!) {"
            "  smartMeterTelemetry(deviceId: $id, grouping: $grouping, "
            "    start: $start, end: $end) {"
            "    readAt demand consumption consumptionDelta } }"
        )
        data = await self._graphql(query, {
            "id": device_id, "start": start, "end": end, "grouping": grouping})
        return data.get("smartMeterTelemetry", []) or []

    # ── the account's credits and Octoplus events (the account credits design, 10 Dec 2026) ──

    _CREDITS_QUERY = (
        "query accountCredits($acc: String!, $from: Date!, $after: String) {"
        "  account(accountNumber: $acc) {"
        "    transactions(fromDate: $from, first: 100, after: $after) {"
        "      pageInfo { hasNextPage endCursor }"
        "      edges { node { __typename id postedDate createdAt title note reasonCode isReversed"
        "        billingDocumentIdentifier"
        "        amounts { netDetails { amountAsMinorUnits } taxDetails { amountAsMinorUnits }"
        "                  grossDetails { amountAsMinorUnits } } } }"
        "    }"
        "  }"
        "}")

    async def get_account_credits(self, from_date: str, account_number: Optional[str] = None,
                                  *, max_pages: int = 20, seen: Optional[list] = None) -> list:
        """The account's Credit transactions posted on or after `from_date` (YYYY-MM-DD) — the filter
        takes charge categories, not "credit", so every transaction is read and the credits kept.
        [{id, posted_date, created_at, title, note, reason_code, is_reversed, net_p, tax_p, gross_p}].
        `seen`, a list, gains (type, id) of every transaction read, the credits among them."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_account_credits")

        def p(node, k):
            try:
                return int(node["amounts"][k]["amountAsMinorUnits"])
            except (KeyError, TypeError, ValueError):
                return None
        out, after = [], None
        for _ in range(max_pages):
            data = await self._graphql(self._CREDITS_QUERY, {"acc": acct, "from": from_date, "after": after})
            t = ((data.get("account") or {}).get("transactions")) or {}
            for e in t.get("edges") or []:
                n = (e or {}).get("node") or {}
                if seen is not None and n:
                    seen.append((n.get("__typename"), n.get("id")))
                if n.get("__typename") != "Credit" or not n.get("id") or not n.get("postedDate"):
                    continue
                out.append({"id": str(n["id"]), "posted_date": n["postedDate"], "created_at": n.get("createdAt"),
                            "title": n.get("title"), "note": n.get("note"), "reason_code": n.get("reasonCode"),
                            "is_reversed": bool(n.get("isReversed")), "net_p": p(n, "netDetails"),
                            "tax_p": p(n, "taxDetails"), "gross_p": p(n, "grossDetails"),
                            "billing_document_id": n.get("billingDocumentIdentifier")})
            info = t.get("pageInfo") or {}
            if not info.get("hasNextPage") or not info.get("endCursor"):
                break
            after = info["endCursor"]
        return out

    _STATEMENTS_QUERY = (
        "query accountStatements($acc: String!, $from: Date, $after: String) {"
        "  account(accountNumber: $acc) {"
        "    bills(issuedFromDate: $from, first: 24, after: $after) {"
        "      pageInfo { hasNextPage endCursor }"
        "      edges { node { id billType fromDate toDate issuedDate"
        "        ... on StatementType { consumptionStartDate consumptionEndDate } } }"
        "    }"
        "  }"
        "}")

    async def get_statements(self, issued_from: Optional[str] = None, account_number: Optional[str] = None,
                             *, max_pages: int = 4) -> list:
        """The statements issued on or after `issued_from` (YYYY-MM-DD; None: the latest 24, a page) — the
        account credits design §4a: a credit is placed on the statement it was issued on.
        [{id, from_date, to_date, issued_date, charged_from, charged_to}], statements only. `from_date` and
        `to_date` are the statement's own days (from the last one to this), not the bill's: what it charges
        for is `charged_from` to `charged_to` (the schema says the two may differ, and they do)."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_statements")
        out, after = [], None
        for _ in range(max_pages if issued_from else 1):
            data = await self._graphql(self._STATEMENTS_QUERY, {"acc": acct, "from": issued_from, "after": after})
            b = ((data.get("account") or {}).get("bills")) or {}
            for e in b.get("edges") or []:
                n = (e or {}).get("node") or {}
                if n.get("billType") != "STATEMENT" or not n.get("id") or not n.get("issuedDate"):
                    continue
                out.append({"id": str(n["id"]), "from_date": n.get("fromDate"), "to_date": n.get("toDate"),
                            "issued_date": n["issuedDate"], "charged_from": n.get("consumptionStartDate"),
                            "charged_to": n.get("consumptionEndDate")})
            info = b.get("pageInfo") or {}
            if not info.get("hasNextPage") or not info.get("endCursor"):
                break
            after = info["endCursor"]
        return out

    async def get_points_balance(self, account_number: Optional[str] = None) -> "dict | None":
        """The Octopoints held now: {points, worth_p}, or None where the account has none."""
        acct = account_number or self.account_number
        data = await self._graphql(
            "query pointsBalance($acc: String!) { loyaltyPointsBalance(input: {accountNumber: $acc}) {"
            " loyaltyPoints totalMonetaryAmountDetails { amountAsMinorUnits } } }", {"acc": acct})
        b = (data or {}).get("loyaltyPointsBalance") or None
        if not b:
            return None
        try:
            worth = int(((b.get("totalMonetaryAmountDetails") or {}).get("amountAsMinorUnits")))
        except (TypeError, ValueError):
            worth = None
        return {"points": b.get("loyaltyPoints"), "worth_p": worth}

    _JOINED_QUERY = (
        "query joinedEvents($acc: String!) { savingSessions { account(accountNumber: $acc) {"
        "  joinedEvents { eventId eventType startAt endAt eventStatus resultsStatus rewardGivenInPence"
        "                 rewardGivenInOctoPoints energyUsedInKwh } } } }")

    async def get_joined_events(self, account_number: Optional[str] = None) -> list:
        """The events the account joined, from Octopus's app backend (BACKEND_GRAPHQL_URL) with the
        Kraken token sent bare. Raises KrakenAPIError on a refusal or an answer without the list.
        [{event_id, event_type, start_at, end_at (naive UTC), event_status, results_status, reward_pence,
        reward_points, energy_kwh}]."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_joined_events")
        token = await self._get_gql_token()
        session = self._ensure_session()
        async with session.post(BACKEND_GRAPHQL_URL, json={"query": self._JOINED_QUERY, "variables": {"acc": acct}},
                                headers={"Authorization": token}) as resp:
            if resp.status >= 400:
                raise KrakenAPIError("backend HTTP %s" % resp.status, status=resp.status)
            payload = await resp.json(content_type=None)
        if payload.get("errors"):
            codes = sorted({str(self._error_code(e) or "") for e in payload["errors"]})
            raise KrakenAPIError("backend refused: %s" % ",".join(c for c in codes if c) or "error")
        acc = (((payload.get("data") or {}).get("savingSessions") or {}).get("account"))
        if acc is None or "joinedEvents" not in acc:
            raise KrakenAPIError("backend answer without joinedEvents")
        from kraken_ingester import normalise_to_naive_utc as _nn
        out = []
        for e in acc.get("joinedEvents") or []:
            try:
                start = _nn(e["startAt"])
                end = _nn(e["endAt"]) if e.get("endAt") else None
            except (KeyError, TypeError, ValueError):
                continue
            if e.get("eventId") is None or not e.get("eventType"):
                continue
            out.append({"event_id": int(e["eventId"]), "event_type": e["eventType"], "start_at": start,
                        "end_at": end, "event_status": e.get("eventStatus"),
                        "results_status": e.get("resultsStatus"), "reward_pence": e.get("rewardGivenInPence"),
                        "reward_points": e.get("rewardGivenInOctoPoints"), "energy_kwh": e.get("energyUsedInKwh")})
        return out

    async def get_measurements(
        self, mpan: str, start: str, end: str, *,
        account_number: Optional[str] = None, direction: str = "CONSUMPTION",
        timezone_name: str = "Europe/London", page_size: int = 500,
        max_pages: int = 400, quiet: bool = False,
    ) -> list[dict]:
        """Half-hourly consumption WITH cost + TOU bucket from the GraphQL
        Measurements API (paginated). Unlike REST /consumption/ this carries the
        billed cost per interval AND Octopus's own OFF_PEAK / STANDARD_RATE label —
        the authoritative, dispatch-aware off/peak split (a dispatched peak slot is
        labelled OFF_PEAK). Amounts are pence in the API; returned as £.

        `direction` = CONSUMPTION (import) | GENERATION (export). Returns a list of
        normalised dicts (see _parse_measurement_node): start/end (naive-UTC iso),
        kwh, cost_incl/excl (£, energy), standing_incl/excl (£, per interval),
        off_peak (bool|None), buckets."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_measurements")
        _dir = "GENERATION" if str(direction).upper() == "GENERATION" else "CONSUMPTION"
        query = (
            "query meas($acc: String!, $mpan: String!, $start: DateTime!, "
            "$end: DateTime!, $first: Int!, $after: String) {"
            "  account(accountNumber: $acc) {"
            "    properties {"
            "      measurements(first: $first, after: $after, startAt: $start, "
            "        endAt: $end, timezone: \"" + timezone_name + "\", "
            "        utilityFilters: [{ electricityFilters: { "
            "          readingFrequencyType: THIRTY_MIN_INTERVAL, "
            "          marketSupplyPointId: $mpan, readingDirection: " + _dir + " } }]) {"
            "        edges { node { value unit "
            "          ... on IntervalMeasurementType { startAt endAt "
            "            metaData { statistics { type label "
            "              costInclTax { estimatedAmount } "
            "              costExclTax { estimatedAmount } } } } } }"
            "        pageInfo { hasNextPage endCursor } } } } }"
        )
        out: list[dict] = []
        after: Optional[str] = None
        for _ in range(max(1, max_pages)):
            data = await self._graphql(query, {
                "acc": acct, "mpan": mpan, "start": start, "end": end,
                "first": page_size, "after": after})
            props = ((data.get("account") or {}).get("properties")) or []
            conn = None
            for p in props:
                m = p.get("measurements")
                if m and (m.get("edges") or m.get("pageInfo")):
                    conn = m
                    break
            if conn is None:
                break
            for edge in (conn.get("edges") or []):
                parsed = self._parse_measurement_node(edge.get("node") or {})
                if parsed is not None:
                    out.append(parsed)
            page = conn.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                break
            after = page.get("endCursor")
            if not after:
                break
        out.sort(key=lambda r: r["start"])
        if not quiet:
            logger.info("get_measurements: mpan=%s %s..%s dir=%s → %d intervals",
                        _mask(mpan), start, end, _dir, len(out))
        return out

    async def recover_measurement_costs(
        self, mpan: str, starts, *, account_number: Optional[str] = None,
        direction: str = "CONSUMPTION", timezone_name: str = "Europe/London",
        pace_s: float = 0.4, max_attempts: int = 2,
    ) -> dict:
        """The billed cost and Octopus's off-peak / standard label for each half-hour in `starts`,
        asked a LOCAL DAY at a time, then a month at a time for what a day leaves uncosted, then
        noon to noon for what the month leaves.
        Returns {start: parsed_node} for the half-hours recovered WITH a cost; the rest are
        omitted, so the caller keeps its fallback. `starts` are naive-UTC iso strings. Read-only,
        paced.

        The window is the answer's shape (22 Oct 2026, .build/probe_window_shapes.py against the
        user's March 2025 statement). Until then each half-hour was asked a narrow window — 30 min
        before it to 2 h, then 3 h, after — on the belief that Octopus labels a smart charge
        outside the night window off-peak only once the window reaches ~2 h past it. Asked that
        way, the middle of a long evening charge came back STANDARD_RATE at the day rate (6 Mar
        2025 19:30, £0.9223), where the statement billed it off-peak (£0.2542); asked as its local
        day, at page sizes 500, 48 or 10, or as 60 days, all 48 half-hours of the day matched the
        statement, none came back without a cost. The label wants the whole charge in view, not
        only the time after the half-hour.

        A day's window is exactly the local day, local midnight to local midnight, and a month's
        exactly the local month. Not padded (16 Nov 2026): from 22 Oct each was widened to 30 min
        before and 3 h after, to keep a charge running past midnight in view, and Octopus answers
        such a window with no cost at all. .build/probe_window_shapes.py --costs on 1 Jan and
        1 Apr 2025, 34 half-hours: the padded day costed 0; the exact day, the month, 60 days and
        the narrow ladder each costed all 34, with the same labels — the evening charge off-peak
        too. EMT's import asks whole local days and never had the fault. A half-hour a day leaves
        without a cost (Octopus has stripped a half-hour's statistics — kWh, no cost — seen on the
        Pi, 15 Oct 2026, for half-hours of a few Wh) is asked its local month.

        What the month leaves is asked noon to noon (18 Nov 2026): local noon the day before to
        local noon for a half-hour before noon, else that noon to the next. On some days Octopus
        costs nothing in a window that STARTS at the day's midnight, whatever its end, and
        everything in one that starts later. .build/probe_window_shapes.py on 24 Apr 2026: every
        window from 00:00 costed 0 (00:00-03:00, 6 half-hours of no charging, included), every one
        from 03:00 or later, or from noon the day before, costed all it held; on 5 and 9 Apr too,
        57 of 72 half-hours of four days that the day and the month had left. What is at that
        midnight is not in the meter's kWh (20 and 22 Apr, charging across midnight, cost by the
        day) — perhaps a dispatch in force; the padded day's 23:30 start (above) may be the same
        fault. Noon is away from the night, and one night a window keeps a night Octopus cannot
        price from taking its neighbours with it. 1 Apr 2026, a charge across the 1 Apr rate change,
        was one such night until Octopus costed it: no window priced it through November; on 4 Dec
        prod's daily ask got local 00:00-08:30, and on 7 Dec a re-fetch got all 23 half-hours by
        the local day, at the same off-peak and standard rates."""
        from datetime import datetime as _dt, timedelta as _td
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(timezone_name or "Europe/London")
        except Exception:
            tz = timezone.utc
        recovered: dict = {}
        pending: set = set()
        for s in dict.fromkeys(starts or []):
            if not s:
                continue
            try:
                _dt.fromisoformat(s)
            except (TypeError, ValueError):
                continue
            pending.add(s)
        total = len(pending)

        def _local(s):
            return _dt.fromisoformat(s).replace(tzinfo=timezone.utc).astimezone(tz)

        def _utc(local_midnight):
            return local_midnight.astimezone(timezone.utc).replace(tzinfo=None)

        def _day(s):
            d = _local(s).date()
            a = _dt(d.year, d.month, d.day, tzinfo=tz)
            return (_utc(a), _utc(_dt.combine(d + _td(days=1), _dt.min.time(), tzinfo=tz)))

        def _month(s):
            d = _local(s).date()
            n = (d.replace(day=1) + _td(days=32)).replace(day=1)
            return (_utc(_dt(d.year, d.month, 1, tzinfo=tz)), _utc(_dt(n.year, n.month, 1, tzinfo=tz)))

        async def _ask(windows):
            # newest first; every pending half-hour a window costs is claimed, whatever its label
            failed = set()
            for a, b in sorted(windows, reverse=True):
                if not pending:
                    break
                ws = a.strftime("%Y-%m-%dT%H:%M:%S") + "Z"
                we = b.strftime("%Y-%m-%dT%H:%M:%S") + "Z"
                try:
                    rows = await self.get_measurements(
                        mpan, ws, we, account_number=account_number,
                        direction=direction, timezone_name=timezone_name, quiet=True)
                except KrakenAPIError:
                    failed.add((a, b))
                    rows = []
                for r in rows:
                    p = r.get("start")
                    if p in pending and r.get("cost_incl") is not None:
                        recovered[p] = r
                        pending.discard(p)
                if pace_s:
                    await asyncio.sleep(pace_s)
            return failed

        days = {_day(s) for s in pending}
        self.last_fetch_failures = 0
        for attempt in range(1, max(1, max_attempts) + 1):
            failed = await _ask(days)
            days = {w for w in failed if any(_day(p) == w for p in pending)}   # only an error again
            if not days or attempt == max(1, max_attempts):
                # windows that still raised: an error, not "Octopus has no bill" (engine step 3c)
                self.last_fetch_failures = len(days)
                break
            if pace_s:
                await asyncio.sleep(pace_s * attempt)
        def _noon(s):
            loc = _local(s)
            d = loc.date() if loc.hour >= 12 else loc.date() - _td(days=1)
            a = _dt(d.year, d.month, d.day, 12, tzinfo=tz)
            n = d + _td(days=1)
            return (_utc(a), _utc(_dt(n.year, n.month, n.day, 12, tzinfo=tz)))

        n_day = len(recovered)
        if pending:
            await _ask({_month(s) for s in pending})
        n_month = len(recovered) - n_day
        if pending:
            await _ask({_noon(s) for s in pending})
        n_noon = len(recovered) - n_day - n_month
        if total:
            logger.info(
                "recover_measurement_costs: mpan=%s recovered %d/%d slot(s) by the day %d, "
                "the month %d, noon to noon %d (%d still missing)",
                _mask(mpan), len(recovered), total, n_day, n_month, n_noon,
                total - len(recovered))
        return recovered

    async def get_device_breakdown(
        self, mpan: str, start: str, end: str, *,
        account_number: Optional[str] = None, timezone_name: str = "Europe/London",
        page_size: int = 500, max_pages: int = 400, quiet: bool = False,
    ) -> dict:
        """Per-slot Home/EV SETTLED split + per-bucket rate from the four IOG-SMB
        device buckets (design §4). Same Measurements connection as
        get_measurements, but reads each statistic's `value` (kWh in that bucket) and
        `pricePerUnit` — recovering the split and applied unit rate that the summed
        cost discards. Returns {start: parsed_breakdown}. Amounts pence → £."""
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_device_breakdown")
        query = (
            "query breakdown($acc: String!, $mpan: String!, $start: DateTime!, "
            "$end: DateTime!, $first: Int!, $after: String) {"
            "  account(accountNumber: $acc) {"
            "    properties {"
            "      measurements(first: $first, after: $after, startAt: $start, "
            "        endAt: $end, timezone: \"" + timezone_name + "\", "
            "        utilityFilters: [{ electricityFilters: { "
            "          readingFrequencyType: THIRTY_MIN_INTERVAL, "
            "          marketSupplyPointId: $mpan, readingDirection: CONSUMPTION } }]) {"
            "        edges { node { value "
            "          ... on IntervalMeasurementType { startAt endAt "
            "            metaData { statistics { type label value "
            "              costInclTax { estimatedAmount pricePerUnit { amount } } "
            "              costExclTax { estimatedAmount pricePerUnit { amount } } } } } } }"
            "        pageInfo { hasNextPage endCursor } } } } }"
        )
        out: dict = {}
        after: Optional[str] = None
        for _ in range(max(1, max_pages)):
            data = await self._graphql(query, {
                "acc": acct, "mpan": mpan, "start": start, "end": end,
                "first": page_size, "after": after})
            props = ((data.get("account") or {}).get("properties")) or []
            conn = None
            for p in props:
                m = p.get("measurements")
                if m and (m.get("edges") or m.get("pageInfo")):
                    conn = m
                    break
            if conn is None:
                break
            for edge in (conn.get("edges") or []):
                parsed = self._parse_breakdown_node(edge.get("node") or {})
                if parsed is not None:
                    out[parsed["start"]] = parsed
            page = conn.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                break
            after = page.get("endCursor")
            if not after:
                break
        if not quiet:
            logger.info("get_device_breakdown: mpan=%s %s..%s → %d interval(s)",
                        _mask(mpan), start, end, len(out))
        return out

    async def recover_device_breakdown(
        self, mpan: str, starts, *, account_number: Optional[str] = None,
        timezone_name: str = "Europe/London", chunk_slots: int = 12, pace_s: float = 0.4,
    ) -> dict:
        """Fetch the four-bucket Home/EV split for a set of SETTLED slots. Chunks the
        request into small windows (<= `chunk_slots` half-hours) to dodge the
        Measurements complexity-strip (see recover_measurement_costs §1), newest
        chunk first. Returns {start: parsed_breakdown} for the requested slots only.
        `starts` are naive-UTC iso strings. Read-only, paced."""
        from datetime import datetime as _dt, timedelta as _td
        want = []
        for s in dict.fromkeys(starts or []):
            try:
                _dt.fromisoformat(s)
            except (TypeError, ValueError):
                continue
            want.append(s)
        if not want:
            return {}
        want.sort()
        recovered: dict = {}
        # group consecutive-ish starts into <=chunk_slots windows
        chunks: list = []
        cur: list = []
        for s in want:
            if cur and (_dt.fromisoformat(s) - _dt.fromisoformat(cur[0])) >= _td(minutes=30 * chunk_slots):
                chunks.append(cur); cur = []
            cur.append(s)
        if cur:
            chunks.append(cur)
        self.last_fetch_failures = 0
        for ch in reversed(chunks):                     # newest chunk first
            ws = (_dt.fromisoformat(ch[0]) - _td(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S") + "Z"
            we = (_dt.fromisoformat(ch[-1]) + _td(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S") + "Z"
            try:
                by_start = await self.get_device_breakdown(
                    mpan, ws, we, account_number=account_number,
                    timezone_name=timezone_name, quiet=True)
            except KrakenAPIError:
                by_start = {}
                self.last_fetch_failures += 1  # an error, not "no breakdown" (engine step 3c)
            for s in ch:
                hit = by_start.get(s)
                if hit is not None:
                    recovered[s] = hit
            if pace_s:
                await asyncio.sleep(pace_s)
        logger.info("recover_device_breakdown: mpan=%s recovered %d/%d slot(s)",
                    _mask(mpan), len(recovered), len(want))
        return recovered

    @staticmethod
    def _parse_breakdown_node(node: dict) -> Optional[dict]:
        """One measurements node → four-bucket Home/EV split + per-bucket rate.
        Home = Σ ECO7_* buckets, EV = Σ EV_DEVICE_* buckets; band and applied rate
        come from the bucket that CARRIES the consumption (non-zero `value`) — read,
        never inferred (design §4). This is what the summed-cost measurement read
        (`_parse_measurement_node`) discards. Pence → £. None for a non-interval node."""
        st = node.get("startAt")
        if not st:
            return None

        def _amt(block):
            try:
                return float((block or {}).get("estimatedAmount"))
            except (TypeError, ValueError):
                return 0.0

        def _ppu(block):
            ppu = (block or {}).get("pricePerUnit") or {}
            try:
                return float(ppu.get("amount"))
            except (TypeError, ValueError):
                return None

        home_kwh = ev_kwh = home_cost = ev_cost = 0.0
        home_rate = ev_rate = None
        home_band = ev_band = None
        home_rate_x = ev_rate_x = None
        # A heat-pump bucket adds to the house's kWh and cost, but its rate and band stand for the
        # house only when no other house bucket carried energy: a heat-pump tariff may price the
        # heat pump apart, and the house's rate must not depend on the order of the buckets.
        hp_rate = hp_rate_x = hp_band = None
        home_own = False
        saw = False
        for s2 in (((node.get("metaData") or {}).get("statistics")) or []):
            if s2.get("type") == "STANDING_CHARGE_COST":
                continue
            saw = True
            lab = (s2.get("label") or "").upper()
            try:
                val = float(s2.get("value"))
            except (TypeError, ValueError):
                val = 0.0
            ci = s2.get("costInclTax") or {}
            ce = s2.get("costExclTax") or {}
            side = bucket_side(lab)
            if side is None:
                # Unknown vocabulary. Do NOT fall through to home — that is what turned the
                # 2026-09-28 label rename into a silent, account-wide loss of the EV split.
                # Refuse the whole node so nothing is cached and the slot stays a candidate;
                # the predicted carve stands until a parser that understands the label runs.
                if lab not in _UNKNOWN_BUCKET_LABELS:
                    _UNKNOWN_BUCKET_LABELS.add(lab)
                    logger.error(
                        "device breakdown: UNRECOGNISED bucket label %r — refusing to "
                        "classify this slot (EV/Home split withheld rather than guessed). "
                        "The supplier's bucket vocabulary has changed; update bucket_side().",
                        s2.get("label"))
                return None
            if side == "ev":
                ev_kwh += val; ev_cost += _amt(ci)
                if val > 1e-9:
                    if _ppu(ci) is not None:
                        ev_rate = _ppu(ci); ev_rate_x = _ppu(ce)
                    ev_band = "off_peak" if label_band(lab) else "peak"
            else:                                        # ECO7_* / HOME * / HP_* / pre-SMB
                home_kwh += val; home_cost += _amt(ci)
                if val > 1e-9:
                    if _is_heat_pump_label(lab):
                        if _ppu(ci) is not None:
                            hp_rate = _ppu(ci); hp_rate_x = _ppu(ce)
                        hp_band = "off_peak" if label_band(lab) else "peak"
                        continue
                    home_own = True
                    if _ppu(ci) is not None:
                        home_rate = _ppu(ci); home_rate_x = _ppu(ce)
                    home_band = "off_peak" if label_band(lab) else "peak"
        if not saw:
            return None
        if not home_own and hp_band is not None:
            home_rate, home_rate_x, home_band = hp_rate, hp_rate_x, hp_band
        _p = lambda v: round(v / 100.0, 6) if v is not None else None
        return {
            "start": _iso_naive_utc(st),
            "home_kwh": round(home_kwh, 6), "ev_kwh": round(ev_kwh, 6),
            "home_rate": _p(home_rate), "ev_rate": _p(ev_rate),
            "home_rate_exc": _p(home_rate_x), "ev_rate_exc": _p(ev_rate_x),
            "home_cost": round(home_cost / 100.0, 6), "ev_cost": round(ev_cost / 100.0, 6),
            "home_band": home_band, "ev_band": ev_band,
        }

    @staticmethod
    def _parse_measurement_node(node: dict) -> Optional[dict]:
        """One measurements edge node → normalised dict, or None for a non-interval
        node. Energy cost sums the TOU_BUCKET_COST statistic(s); off_peak comes from
        the bucket(s) that CARRY the charge, classified by `label_band` (region-suffix
        agnostic). Standing sums STANDING_CHARGE_COST. Pence → £."""
        st = node.get("startAt")
        if not st:
            return None

        def _amt(block):
            try:
                return float((block or {}).get("estimatedAmount"))
            except (TypeError, ValueError):
                return 0.0

        energy_incl = energy_excl = standing_incl = standing_excl = 0.0
        saw_energy = saw_standing = False
        labels: set = set()
        bands: set = set()
        for s in (((node.get("metaData") or {}).get("statistics")) or []):
            if s.get("type") == "STANDING_CHARGE_COST":
                standing_incl += _amt(s.get("costInclTax"))
                standing_excl += _amt(s.get("costExclTax"))
                saw_standing = True
            else:                                   # TOU_BUCKET_COST / any energy line
                _inc = _amt(s.get("costInclTax"))
                energy_incl += _inc
                energy_excl += _amt(s.get("costExclTax"))
                saw_energy = True
                if s.get("label"):
                    labels.add(s.get("label"))
                # The band comes from the bucket that CARRIES the charge, not from the
                # set of buckets present. On the 4-bucket IOG-SMB tariff Octopus returns
                # ALL FOUR labels on EVERY slot, zero-valued where unused, so a label-SET
                # test can never separate off-peak from peak (it silently resolved every
                # SMB slot to peak). Prefer per-bucket `value` (kWh - the settlement read
                # asks for it); fall back to a non-zero cost for the summed-cost read,
                # which does not.
                carries = None
                _v = s.get("value")
                if _v is not None:
                    try:
                        carries = abs(float(_v)) > 1e-9
                    except (TypeError, ValueError):
                        carries = None
                if carries is None:
                    carries = abs(_inc) > 1e-9
                if carries:
                    b = label_band(s.get("label"))
                    if b is not None:
                        bands.add(b)
        # Exactly one carrying band -> that band. Both (home + EV in the same half-hour)
        # or none identifiable -> None, which _tariff_rate_for resolves by time of day.
        off_peak = bands.pop() if len(bands) == 1 else None
        try:
            kwh = float(node.get("value") or 0)
        except (TypeError, ValueError):
            kwh = 0.0
        return {
            "start": _iso_naive_utc(st),
            "end": _iso_naive_utc(node.get("endAt")),
            "kwh": kwh,
            "cost_incl": round(energy_incl / 100.0, 6) if saw_energy else None,
            "cost_excl": round(energy_excl / 100.0, 6) if saw_energy else None,
            "standing_incl": round(standing_incl / 100.0, 6) if saw_standing else None,
            "standing_excl": round(standing_excl / 100.0, 6) if saw_standing else None,
            "off_peak": off_peak,
            "buckets": sorted(labels),
        }

    async def check_field_deprecations(self) -> None:
        """Introspect the live schema and WARN for any field/enum EMT uses that
        Kraken has flagged deprecated — the grace-window warning BEFORE removal.

        Pull-not-push: this replaces relying on the (unreliable) developer-portal
        notification email. A deprecated field still WORKS; the flag is the cue to
        migrate before its removal date (often in deprecationReason). Complements
        the runtime drift logging, which only fires once a field is actually gone.

        Fail-safe: introspection is frequently DISABLED on production GraphQL
        endpoints. On any error (disabled, auth, transport) this logs once at INFO
        and returns — it must never break the dispatch poll it rides along with.
        """
        # Standard introspection: every type's fields + enum values, deprecated
        # ones included (they are hidden by default).
        query = (
            "query introspectDeprecations {"
            "  __schema { types {"
            "    name"
            "    fields(includeDeprecated: true) {"
            "      name isDeprecated deprecationReason }"
            "    enumValues(includeDeprecated: true) {"
            "      name isDeprecated deprecationReason }"
            "  } } }"
        )
        try:
            data = await self._graphql(query)
        except Exception as e:  # disabled / auth / transport — all non-fatal
            logger.info(
                "kraken_deprecation_check: introspection unavailable (%s: %s) — "
                "relying on runtime drift detection instead",
                type(e).__name__, str(e)[:120])
            return

        types = ((data or {}).get("__schema") or {}).get("types") or []
        hits = []  # list of {kind, type, name, reason}
        ignored = 0
        for t in types:
            tname = t.get("name") or "?"
            for f in (t.get("fields") or []):
                fname = f.get("name")
                if f.get("isDeprecated") and (
                        fname in _EMT_GRAPHQL_FIELDS
                        or (tname, fname) in _EMT_GRAPHQL_TYPED_FIELDS):
                    if (tname, fname) in _DEPRECATION_IGNORE:
                        ignored += 1
                        logger.debug("kraken_deprecation_check: ignoring known "
                                     "name-collision %s.%s", tname, fname)
                        continue
                    hits.append({"kind": "field", "type": tname,
                                 "name": fname,
                                 "reason": f.get("deprecationReason")})
            for ev in (t.get("enumValues") or []):
                if ev.get("isDeprecated") and ev.get("name") in _EMT_GRAPHQL_ENUMS:
                    if (tname, ev.get("name")) in _DEPRECATION_IGNORE:
                        ignored += 1
                        continue
                    hits.append({"kind": "enum", "type": tname,
                                 "name": ev.get("name"),
                                 "reason": ev.get("deprecationReason")})

        # Retained on the client (logged locally as kraken_field_deprecated
        # WARNINGs above; the HA sensor/notification surface was removed in 3.4.0,
        # BL-17 — the CI GraphQL-deprecation check is the signal now). Kept for a
        # possible future in-app surface. None = never checked; [] = all clear.
        self.last_deprecations = hits
        _ign = f" ({ignored} known name-collision(s) ignored)" if ignored else ""
        if not hits:
            logger.info(
                "kraken_deprecation_check: no deprecations among the %d fields / "
                "%d enum values EMT uses%s",
                len(_EMT_GRAPHQL_FIELDS), len(_EMT_GRAPHQL_ENUMS), _ign)
            return
        logger.warning("kraken_deprecation_check: %d deprecated field(s) EMT "
                       "uses%s", len(hits), _ign)
        for h in hits:
            logger.warning(
                "kraken_field_deprecated: %s %s.%s is deprecated — migrate "
                "before it is removed. reason=%s",
                h["kind"], h["type"], h["name"], h["reason"] or "(no reason given)")

    async def get_dispatches(self, account_number: Optional[str] = None
                             ) -> Optional[dict]:
        """Fetch Intelligent dispatch data for the account, or None if absent.

        Returns a dict:
            {
              "provider": str | None,        # e.g. 'TESLA', 'OHME', 'MYENERGI'
              "planned":   [ {start, end, source?, type?, meta?}, ... ],
              "completed": [ {start, end, delta?, meta?}, ... ],
            }

        Step 1 of the dispatch overlay is OBSERVE-ONLY: this method fetches and
        the caller logs; NO rate changes are made. The 'provider' drives the
        per-provider branch (planned-dispatch providers like Tesla/myenergi Zappi
        vs OHME) once the overlay is built.

        This GraphQL surface is UNVERIFIED against live hardware — on an empty or
        unexpected response we log the shape (keys only) so the real schema can be
        confirmed from logs without leaking data, mirroring get_device_id.
        """
        acct = account_number or self.account_number
        if not acct:
            raise ValueError("account_number required for get_dispatches")
        # Once per process, ride this first authenticated poll to introspect the
        # schema for deprecations among the fields EMT uses (no extra key, no CI,
        # no engine.py wiring). Guarded + fail-safe so it can never affect the
        # dispatch fetch below.
        if not self._deprecation_checked:
            self._deprecation_checked = True
            try:
                await self.check_field_deprecations()
            except Exception as e:
                logger.info("kraken_deprecation_check: skipped (%s: %s)",
                            type(e).__name__, str(e)[:120])
        # completedDispatches + the registered device (which carries the provider)
        # hang off the account; PLANNED dispatches come from flexPlannedDispatches,
        # keyed by the charge-point device id (see below).
        #  - completed slots use start/end + delta + meta{source location};
        #    flexPlannedDispatches uses start/end + type + energyAddedKwh
        #    (normalised in _norm). meta.source / type carry the smart-vs-bump
        #    signal (smart-charge/smart vs bump-charge/boost).
        #  - provider comes from the `devices` query (polymorphic list; we read the
        #    interface-level deviceType/status{currentState} and the make). This REPLACES the
        #    deprecated registeredKrakenflexDevice. Shape confirmed against the
        #    Octopus GraphQL reference + the BottlecapDave integration.
        query = (
            "query dispatches($acc: String!) {"
            "  completedDispatches(accountNumber: $acc) {"
            "    start end delta meta { source location } }"
            "  devices(accountNumber: $acc) {"
            "    id deviceType status { currentState } __typename"
            "    ... on SmartFlexVehicle { make model }"
            "    ... on SmartFlexChargePoint { make model } } }"
        )
        try:
            data = await self._graphql(query, {"acc": acct})
        except KrakenCooldownError:
            # In a 403 cooldown — the breaker already logged once; stay quiet.
            logger.debug("get_dispatches: skipped (GraphQL cooldown)")
            return None
        except KrakenAPIError as e:
            logger.warning("get_dispatches: unavailable (%s)", e)
            return None

        completed_raw = data.get("completedDispatches") or []
        devices = data.get("devices") or []
        # Diagnostic: log the devices list (categories/brands only — no IDs/PII) so
        # the chosen charging device + provider signal is verifiable from logs.
        if devices:
            logger.info("get_dispatches: devices=%s", [
                {"type": d.get("deviceType"), "make": d.get("make"),
                 "kind": d.get("__typename"),
                 "status": (d.get("status") or {}).get("currentState")}
                for d in devices if d])
        provider = _pick_device_provider(devices)
        device_id = _pick_device_id(devices)

        def _norm(d: dict) -> dict:
            # Normalise both dispatch shapes to stable keys:
            #   completedDispatches   : start/end, delta, meta{source location}
            #   flexPlannedDispatches : start/end, energyAddedKwh (→delta),
            #                           type (→source); no location.
            meta = d.get("meta") or {}
            delta = d.get("delta")
            if delta is None:
                delta = d.get("energyAddedKwh")
            return {
                "start":  d.get("start"),
                "end":    d.get("end"),
                "delta":  delta,
                "source": meta.get("source") or d.get("type"),
                "location": meta.get("location"),
            }

        # PLANNED dispatches come from flexPlannedDispatches, keyed by the
        # charge-point device id. With no charging device, or if the flex query
        # errors, there are simply no planned slots this poll — it recovers on the
        # next poll, and a persistent failure surfaces via kraken_schema_drift.
        planned_raw = []
        if device_id:
            try:
                flex_data = await self._graphql(
                    "query flexPlanned($devId: String!) {"
                    "  flexPlannedDispatches(deviceId: $devId) {"
                    "    start end type energyAddedKwh } }",
                    {"devId": device_id})
                planned_raw = (flex_data or {}).get("flexPlannedDispatches") or []
            except KrakenAPIError as e:
                logger.warning("get_dispatches: flexPlannedDispatches failed (%s) "
                               "— no planned slots this poll", e)

        planned = [_norm(d) for d in planned_raw]
        completed = [_norm(d) for d in completed_raw]

        def _smart(items):
            return sum(1 for d in items
                       if str(d.get("source") or "").lower() in _SMART_SOURCES)
        logger.info(
            "get_dispatches: planned via flex (device=%s) planned=%d (smart=%d)",
            _mask(device_id) if device_id else "none", len(planned), _smart(planned))

        if not planned and not completed and not provider:
            # Nothing came back — log the shape (keys only) for schema diagnosis.
            # NOTE: empty planned dispatches BEFORE ~5PM is NORMAL (Octopus only
            # populates upcoming slots after the daily schedule is computed), and
            # only when a vehicle is plugged in — so an empty result is not
            # necessarily an error.
            try:
                logger.info("get_dispatches: empty result — response keys=%s",
                            sorted((data or {}).keys()))
            except Exception:
                logger.info("get_dispatches: empty result")
            return {"provider": provider, "planned": [], "completed": []}

        logger.info("get_dispatches: provider=%s planned=%d completed=%d",
                    provider, len(planned), len(completed))
        return {"provider": provider, "planned": planned, "completed": completed}

    async def get_intelligent_state(self, account_number: Optional[str] = None
                                    ) -> Optional[str]:
        """Best-effort fetch of the charging device's intelligent control state
        — SMART_CONTROL_IN_PROGRESS (scheduled/charging), SMART_CONTROL_CAPABLE
        (plugged, no schedule), or SMART_CONTROL_NOT_AVAILABLE (unplugged/away).
        Used to derive `started` dispatches (design §11.2), the smart-vs-bump
        discriminator.

        ISOLATED from get_dispatches on purpose: the exact field path
        (`status { currentState }`) is our best read of the Kraken schema, and if
        it's wrong a field error must NOT break planned/completed capture. Any
        error → None, and `started` derivation simply doesn't fire. If a live
        charge shows this returning None while dispatches are active, the field
        path below is the single line to adjust.
        """
        acct = account_number or self._account_number
        if not acct:
            return None
        query = (
            "query intelligentState($acc: String!) {"
            "  devices(accountNumber: $acc) {"
            "    deviceType __typename status { currentState } } }"
        )
        try:
            data = await self._graphql(query, {"acc": acct})
        except Exception as e:
            logger.info("get_intelligent_state: fetch failed (field path may "
                        "need adjustment vs live schema): %s", e)
            return None
        devices = (data or {}).get("devices") or []

        def _state(d):
            return (d.get("status") or {}).get("currentState")
        # prefer the charging device's state, else any device that reports one
        for d in devices:
            if d.get("__typename") in _CHARGING_TYPENAMES and _state(d):
                logger.info("get_intelligent_state: %s (%s)",
                            _state(d), d.get("__typename"))
                return _state(d)
        for d in devices:
            if _state(d):
                return _state(d)
        return None

    async def get_rate_limit(self) -> Optional[dict]:
        """rateLimitInfo — points used / limit. Returns None if the field is
        unavailable on this account (field names vary by Kraken tenant).

        Once a call fails (e.g. the tenant's rateLimitInfo type differs), we
        DISABLE further checks for this client's lifetime — otherwise every
        import chunk fires a doomed query and spams the log. Callers treat None
        as "headroom unknown" and fall back to pacing + reactive KT-CT-1199
        backoff. Per spec: back off when remaining < 20.
        """
        if getattr(self, "_rate_limit_unavailable", False):
            return None
        # The points budget lives under rateLimitInfo.pointsAllowanceRateLimit;
        # fields are limit / remainingPoints / usedPoints / ttl / isBlocked
        # (verified via introspection — the type is PointsAllowanceRateLimitInformation).
        query = ("query { rateLimitInfo { pointsAllowanceRateLimit { "
                 "limit remainingPoints usedPoints ttl isBlocked } } }")
        try:
            data = await self._graphql(query)
        except KrakenAPIError as e:
            self._rate_limit_unavailable = True
            logger.warning("get_rate_limit: unavailable — disabling headroom "
                           "checks for this session (%s)", str(e)[:140])
            return None
        info = ((data.get("rateLimitInfo") or {})
                .get("pointsAllowanceRateLimit")) or {}
        if not info:
            return None
        used = info.get("usedPoints")
        limit = info.get("limit")
        remaining = info.get("remainingPoints")
        if remaining is None and used is not None and limit is not None:
            remaining = limit - used
        return {"pointsUsed": used, "pointsLimit": limit, "remaining": remaining,
                "ttl": info.get("ttl"), "isBlocked": bool(info.get("isBlocked"))}


# ── JWT helper (used by GraphQL token handling in Chunk 3b; defined here so
#    the decode logic lives with the client) ──────────────────────────────────
def jwt_expires_at(token: str) -> Optional[float]:
    """Return the `exp` (epoch seconds) from a JWT without verifying signature.

    Returns None if the token is malformed or has no exp claim. Per the spec's
    decode recipe, with base64 padding restored.
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = __import__("json").loads(base64.urlsafe_b64decode(payload))
        exp = claims.get("exp")
        return float(exp) if exp is not None else None
    except Exception:
        return None


# ── BottlecapDave (HomeAssistant-OctopusEnergy) detection (Chunk 3c) ──────────
import re as _re

# BCD electricity entity id:
#   sensor.octopus_energy_electricity_{SERIAL}_{MPAN}_<suffix>
# Export sensors carry '_export_' in the suffix region. The account id is not in
# the id but appears in entity attributes. MPAN is 13 digits; serial is
# alphanumeric. We anchor on the documented prefix and pull serial + mpan.
_BCD_ELEC_RE = _re.compile(
    r"^sensor\.octopus_energy_electricity_"
    r"(?P<serial>[A-Za-z0-9]+)_"
    r"(?P<mpan>\d{8,15})_"
    r"(?P<suffix>.+)$"
)
# Presence of these suffixes signals an Octopus Mini/Pro is configured (live
# accumulative data only exists then) — used to suggest api+mini is available.
_BCD_MINI_SUFFIXES = (
    "current_accumulative_consumption",
    "current_demand",
    "data_last_retrieved",
)


def detect_bottlecapdave(states: list[dict]) -> dict:
    """Inspect a HA states list for BottlecapDave Octopus entities.

    Pure function: takes the output of ha_client.get_all_states() and returns
    what EMT can pre-populate, so the Settings UI doesn't require hand-typing.

    Returns:
        {
          "found": bool,                 # any BCD electricity entity present
          "account_number": str | None,  # from entity attributes if exposed
          "import": {"mpan","serial"} | None,
          "export": {"mpan","serial"} | None,
          "mini_available": bool,        # Mini/Pro live sensors present
          "entity_count": int,
        }

    Detection is by entity_id pattern (stable) cross-checked with attributes
    (best-effort, since many are runtime-populated). Import vs export is decided
    by the '_export_' marker in the suffix, NOT by attributes.
    """
    result: dict[str, Any] = {
        "found": False,
        "account_number": None,
        "import": None,
        "export": None,
        "mini_available": False,
        "entity_count": 0,
        # Sensor entity IDs the wizard can pre-fill (import side). Best-effort:
        # populated when BCD exposes the corresponding sensor.
        "rate_sensor": None,
        "standing_charge_sensor": None,
        "export_rate_sensor": None,
        # Live demand sensor (W) exposed when a Mini/Pro is present — the wizard
        # pre-fills the optional Live Power field with this so EMT can read live
        # power off BCD instead of polling the Mini itself (detection offload).
        "demand_sensor": None,
    }
    if not states:
        return result

    for s in states:
        eid = s.get("entity_id", "") or ""
        m = _BCD_ELEC_RE.match(eid)
        if not m:
            continue
        result["found"] = True
        result["entity_count"] += 1
        serial = m.group("serial")
        mpan = m.group("mpan")
        suffix = m.group("suffix")
        attrs = s.get("attributes", {}) or {}

        # Account number — exposed as an attribute on most BCD sensors.
        if result["account_number"] is None:
            acc = (attrs.get("account_id") or attrs.get("account_number"))
            if acc:
                result["account_number"] = str(acc)

        # Rate / standing-charge sensors — pre-fillable in the wizard. BCD names
        # them with stable suffixes. Export rate carries the '_export_' marker.
        is_export = "export" in suffix
        if suffix.endswith("current_rate"):
            if is_export:
                result["export_rate_sensor"] = result["export_rate_sensor"] or eid
            else:
                result["rate_sensor"] = result["rate_sensor"] or eid
        elif suffix.endswith("current_standing_charge") and not is_export:
            result["standing_charge_sensor"] = result["standing_charge_sensor"] or eid

        # Mini/Pro live sensors → near-real-time import available.
        if any(suffix.startswith(ms) or suffix == ms
               for ms in _BCD_MINI_SUFFIXES):
            result["mini_available"] = True

        # Live demand (W) — the wizard pre-fills the Live Power field with this.
        # Import side only (no '_export_' marker); first match wins.
        if suffix.endswith("current_demand") and not is_export:
            result["demand_sensor"] = result["demand_sensor"] or eid

        entry = {"mpan": mpan, "serial": serial}
        if is_export:
            if result["export"] is None:
                result["export"] = entry
        else:
            # Prefer an attribute confirmation of import when present, but the
            # absence of '_export_' is sufficient to classify as import.
            if result["import"] is None:
                result["import"] = entry

    if result["found"]:
        logger.info(
            "detect_bottlecapdave: found=%d import_mpan=%s export_mpan=%s "
            "mini=%s account=%s",
            result["entity_count"],
            _mask(result["import"]["mpan"]) if result["import"] else "<none>",
            _mask(result["export"]["mpan"]) if result["export"] else "<none>",
            result["mini_available"],
            _mask(result["account_number"]))
    return result

# ── OHME charger detection (charge-mode smart-vs-boost signal) ────────────────
# OHME is structurally different from Zappi: Ohme controls the charge, not
# Octopus, so Octopus dispatch data can't reliably separate a genuine smart
# charge from a user boost (completed dispatches report source=null in practice).
# The official `ohme` integration (in Home Assistant since 2025.1) exposes a signal that CAN, which
# EMT consults to turn the optimistic off-peak default into a VERIFIED one when present: a
# charge-mode SELECT whose state is one of {"Smart charge","Max charge","Paused"} ("Max charge" =
# boost/full-speed). The unofficial dan-r/HomeAssistant-Ohme (archived March 2025) is no longer read
# (29 Nov 2026, the user): its sensor is only spotted, so Settings and the log can say to switch.
# Canonical charge-mode state values from the official HA `ohme` integration
# select: the STATE is the underscore slug (smart_charge / max_charge / paused);
# only the DISPLAY is "Smart charge" etc. We normalise space↔underscore before
# matching so both the slug and any display/legacy form resolve. (#286: the select
# state is `smart_charge`, and matching only "smart charge" left it always idle.)
_OHME_MODE_VALUES  = {"smart_charge", "max_charge", "paused"}
_OHME_BOOST_VALUES = {"max_charge"}


def _norm_ohme_state(state) -> str:
    """Normalise an OHME select/status state for matching: lowercase, strip, and
    treat spaces and underscores as equivalent ('Smart charge' → 'smart_charge')."""
    return str(state or "").strip().lower().replace(" ", "_")


def detect_ohme_charge_mode(states: list[dict]) -> dict:
    """Inspect a HA states list for an OHME charge-mode signal.

    Pure function over ha_client.get_all_states(). Drives the VERIFIED OHME
    smart-vs-boost path (and the config-state line recording which path is live).
    The signal is real-time charge STATE, independent of the Octopus planned
    superset, so it closes BOTH OHME residuals the dispatch feed can't: boost
    mislabelled off-peak, and a smart charge outside the captured superset.

    Returns:
        {
          "found": bool,                  # any OHME charge-mode signal present
          "integration": "official"|None,
          "charge_mode_entity": str|None, # the select entity_id
          "mode": str|None,               # current raw state
          "is_boost": bool|None,          # True=boost(Max); False=smart; None=unknown
          "status_entity": str|None,      # official Status sensor if present
          "slot_list_entity": str|None,   # official Charge slot list sensor if present
          "danr_entity": str|None,        # dan-r's Charge Slot Active, spotted but NOT read
          "ohme_entities": int,           # entities with "ohme" in their id (a rename check)
        }

    Detection is by entity_id pattern cross-checked with the select's state.
    Conservative: returns found=False rather than guess.
    """
    result: dict[str, Any] = {
        "found": False, "integration": None, "charge_mode_entity": None,
        "mode": None, "is_boost": None, "status_entity": None,
        "slot_list_entity": None, "danr_entity": None, "ohme_entities": 0,
    }
    if not states:
        return result
    for s in states:
        eid = (s.get("entity_id", "") or "")
        leid = eid.lower()
        state = s.get("state", "") or ""
        sl = _norm_ohme_state(state)   # space↔underscore normalised (#286)
        if "ohme" not in leid:
            continue
        result["ohme_entities"] += 1
        # Official ohme: a charge-mode SELECT (or any select reporting a known
        # charge-mode value). Distinguishes smart vs boost directly.
        if leid.startswith("select.") and (
                ("charge" in leid and "mode" in leid) or sl in _OHME_MODE_VALUES):
            result["found"] = True
            result["integration"] = "official"
            result["charge_mode_entity"] = eid
            result["mode"] = state
            result["is_boost"] = (sl in _OHME_BOOST_VALUES) if sl in _OHME_MODE_VALUES else None
        # Official Status sensor — informational only.
        elif (leid.startswith("sensor.") and leid.endswith("status")
              and result["status_entity"] is None):
            result["status_entity"] = eid
        # dan-r's "Charge Slot Active" binary sensor: spotted, never read (archived March 2025)
        elif (leid.startswith("binary_sensor.")
              and ("charge_slot_active" in leid or "slot_active" in leid)):
            result["danr_entity"] = result["danr_entity"] or eid
        # Ohme's OWN plan (BL-31 card upgrade): the official `slot_list` sensor
        # (state = "HH:MM-HH:MM, ..."). Recorded independently of found — it feeds the
        # card/lifecycle, not the veto.
        elif (leid.startswith("sensor.") and "slot_list" in leid
              and result["slot_list_entity"] is None):
            result["slot_list_entity"] = eid
    return result