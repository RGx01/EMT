"""
Tests for kraken_api_client.py (Chunk 3a) — mocked HTTP, no network.

A FakeSession stands in for aiohttp.ClientSession: it returns queued JSON
payloads (or raises) per URL, and records the requests made so we can assert
auth/paths. Fixtures use the documented public API shapes.
"""

import asyncio
import base64
import json
import unittest
from unittest.mock import patch, AsyncMock

import kraken_api_client as kc
from kraken_api_client import (
    KrakenAPIClient, KrakenAuthError, KrakenRateLimitError, KrakenAPIError,
    jwt_expires_at,
)


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── documented account fixture (single property, import + export MPAN) ───────
ACCOUNT_JSON = {
    "number": "A-ABCD1234",
    "properties": [{
        "id": 1234567,
        "moved_in_at": "2020-11-30T00:00:00Z",
        "moved_out_at": None,
        "postcode": "W1 1AA",
        "electricity_meter_points": [
            {
                "mpan": "1000000000001",
                "is_export": False,
                "meters": [{"serial_number": "11111111"}],
                "agreements": [
                    {"tariff_code": "E-1R-VAR-20-09-22-N",
                     "valid_from": "2020-12-17T00:00:00Z",
                     "valid_to": "2023-04-01T00:00:00+01:00"},
                    {"tariff_code": "E-1R-AGILE-FLEX-22-11-25-A",
                     "valid_from": "2023-04-01T00:00:00+01:00",
                     "valid_to": None},
                ],
            },
            {
                "mpan": "2000000000002",
                "is_export": True,
                "meters": [{"serial_number": "22222222"}],
                "agreements": [
                    {"tariff_code": "E-1R-OUTGOING-FIX-12M-19-05-13-A",
                     "valid_from": "2023-04-01T00:00:00+01:00",
                     "valid_to": None},
                ],
            },
        ],
    }],
}


class FakeResp:
    def __init__(self, status=200, payload=None, text=""):
        self.status = status
        self._payload = payload if payload is not None else {}
        self._text = text

    async def json(self):
        return self._payload

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """Minimal aiohttp.ClientSession stand-in.

    routes: dict mapping a URL substring → FakeResp (or a callable returning
    one). The first matching substring wins. Records (url, params) on .calls.

    gql_responses: optional list of FakeResp returned in order from post()
    (GraphQL). Each post records (url, json, headers) on .post_calls.
    """

    def __init__(self, routes=None, auth=None, gql_responses=None):
        self.routes = routes or {}
        self.auth = auth
        self.calls = []
        self.post_calls = []
        self.closed = False
        self._gql = list(gql_responses or [])

    def get(self, url, params=None, auth=None):
        self.calls.append((url, params, auth))
        for needle, resp in self.routes.items():
            if needle in url:
                return resp(url, params) if callable(resp) else resp
        return FakeResp(404, {}, "no route")

    def post(self, url, json=None, headers=None, auth=None):
        self.post_calls.append((url, json, headers, auth))
        if self._gql:
            return self._gql.pop(0)
        return FakeResp(200, {"data": {}})

    async def close(self):
        self.closed = True


class TestJwt(unittest.TestCase):
    def test_decode(self):
        tok = "h." + base64.urlsafe_b64encode(
            json.dumps({"exp": 1700000000}).encode()).decode().rstrip("=") + ".s"
        self.assertEqual(jwt_expires_at(tok), 1700000000.0)

    def test_malformed(self):
        self.assertIsNone(jwt_expires_at("nope"))
        self.assertIsNone(jwt_expires_at(""))

    def test_no_exp_claim(self):
        tok = "h." + base64.urlsafe_b64encode(
            json.dumps({"sub": "x"}).encode()).decode().rstrip("=") + ".s"
        self.assertIsNone(jwt_expires_at(tok))


class TestTariffParsing(unittest.TestCase):
    def test_agile(self):
        self.assertEqual(
            KrakenAPIClient._tariff_to_product_code("E-1R-AGILE-FLEX-22-11-25-A"),
            "AGILE-FLEX-22-11-25")

    def test_var(self):
        self.assertEqual(
            KrakenAPIClient._tariff_to_product_code("E-1R-VAR-22-11-01-N"),
            "VAR-22-11-01")

    def test_too_short(self):
        self.assertIsNone(KrakenAPIClient._tariff_to_product_code("E-1R"))

    def test_current_agreement_picks_live(self):
        live = KrakenAPIClient._current_agreement(
            ACCOUNT_JSON["properties"][0]["electricity_meter_points"][0]["agreements"])
        self.assertEqual(live["tariff_code"], "E-1R-AGILE-FLEX-22-11-25-A")

    def test_current_agreement_empty(self):
        self.assertIsNone(KrakenAPIClient._current_agreement([]))


class TestMasking(unittest.TestCase):
    def test_mask(self):
        self.assertEqual(kc._mask("1000000000001"), "1…1")
        self.assertEqual(kc._mask("A-0000ABC7"), "A…7")
        self.assertEqual(kc._mask(None), "<none>")
        self.assertEqual(kc._mask("ab"), "…")


class TestClientRequests(unittest.TestCase):
    def _client(self, routes):
        c = KrakenAPIClient("test-key", "A-ABCD1234")
        c._session = FakeSession(routes)
        c._owns_session = True
        return c

    def test_requires_api_key(self):
        with self.assertRaises(ValueError):
            KrakenAPIClient("")

    def test_get_account(self):
        c = self._client({"/v1/accounts/": FakeResp(200, ACCOUNT_JSON)})
        acct = run(c.get_account())
        self.assertEqual(acct["number"], "A-ABCD1234")
        # path included the account number
        self.assertIn("A-ABCD1234", c._session.calls[0][0])
        # REST carries Basic auth per-request (API key as username).
        rest_auth = c._session.calls[0][2]
        self.assertIsNotNone(rest_auth)
        self.assertEqual(rest_auth.login, c._api_key)

    def test_auth_error(self):
        c = self._client({"/v1/accounts/": FakeResp(401, {}, "unauthorized")})
        with self.assertRaises(KrakenAuthError):
            run(c.get_account())

    def test_rate_limit_error(self):
        c = self._client({"/v1/accounts/": FakeResp(429, {}, "slow down")})
        with self.assertRaises(KrakenRateLimitError):
            run(c.get_account())

    def test_generic_http_error(self):
        c = self._client({"/v1/accounts/": FakeResp(500, {}, "boom")})
        with self.assertRaises(KrakenAPIError):
            run(c.get_account())

    def test_get_consumption_paginates(self):
        page2 = {"results": [{"consumption": 0.2,
                              "interval_start": "2026-05-01T00:30:00Z",
                              "interval_end": "2026-05-01T01:00:00Z"}],
                 "next": None}
        page1 = {"results": [{"consumption": 0.1,
                              "interval_start": "2026-05-01T00:00:00Z",
                              "interval_end": "2026-05-01T00:30:00Z"}],
                 "next": "https://api.oegb-kraken.energy/next-page"}

        def route(url, params):
            return FakeResp(200, page2 if "next-page" in url else page1)

        c = self._client({"/v1/electricity-meter-points/": route,
                          "next-page": route})
        rows = run(c.get_consumption("1000000000001", "11111111",
                                     period_from="2026-05-01T00:00:00Z"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["consumption"], 0.1)
        self.assertEqual(rows[1]["consumption"], 0.2)

    # ── a long window, asked in pieces that fit on one page (8 Dec 2026) ──
    # A supplier whose second page is unreliable: the EDF shape, a 53-day window's second page
    # repeating half-hours from the first and leaving others out, scattered across it.
    def _paging_supplier(self):
        from datetime import datetime, timedelta

        def z(dt):
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        def half_hours(lo, hi):          # REST includes the period_to half-hour
            a = datetime.fromisoformat(lo.replace("Z", ""))
            b = datetime.fromisoformat(hi.replace("Z", ""))
            out = []
            while a <= b:
                out.append({"consumption": 0.25, "interval_start": z(a),
                            "interval_end": z(a + timedelta(minutes=30))})
                a += timedelta(minutes=30)
            return out

        asked = []
        pending = {}

        def route(url, params):
            if "page2" in url:
                return FakeResp(200, {"results": pending.pop("page2"), "next": None})
            asked.append((params["period_from"], params["period_to"]))
            rows = half_hours(params["period_from"], params["period_to"])
            size = params["page_size"]
            if len(rows) <= size:
                return FakeResp(200, {"results": rows, "next": None})
            first, rest = rows[:size], rows[size:]
            # every 10th half-hour of the second page is swapped for a repeat from the first
            pending["page2"] = [first[i] if i % 10 == 0 else r for i, r in enumerate(rest)]
            return FakeResp(200, {"results": first,
                                  "next": "https://api.edfgb-kraken.energy/page2"})
        return route, asked, half_hours

    def test_long_window_every_half_hour_once(self):
        """Regression (8 Dec 2026): 22 Sep to 14 Nov is 2,517 half-hours over two pages; the
        unreliable second page lost 102 of them. Asked in one-page pieces, none is lost or
        repeated, and the rows stay in period order."""
        route, asked, half_hours = self._paging_supplier()
        c = self._client({"/v1/electricity-meter-points/": route, "page2": route})
        lo, hi = "2026-09-22T23:00:00Z", "2026-11-14T09:00:00Z"
        rows = run(c.get_consumption("2600000000001", "11111111",
                                     period_from=lo, period_to=hi))
        want = [r["interval_start"] for r in half_hours(lo, hi)]
        got = [r["interval_start"] for r in rows]
        self.assertEqual(len(want), 2517)
        self.assertEqual(got, want)

    def test_long_window_asks_fit_on_a_page(self):
        """Each ask is at most 28 days, the next starting where the last ended."""
        from datetime import datetime
        route, asked, _ = self._paging_supplier()
        c = self._client({"/v1/electricity-meter-points/": route, "page2": route})
        run(c.get_consumption("2600000000001", "11111111",
                              period_from="2026-09-22T23:00:00Z", period_to="2026-11-14T09:00:00Z"))
        self.assertEqual(len(asked), 2)
        self.assertEqual(asked[0][0], "2026-09-22T23:00:00Z")
        self.assertEqual(asked[-1][1], "2026-11-14T09:00:00Z")
        for (a, b), nxt in zip(asked, asked[1:] + [None]):
            span = (datetime.fromisoformat(b[:-1]) - datetime.fromisoformat(a[:-1]))
            self.assertLessEqual(span.days, 28)
            if nxt:
                self.assertEqual(nxt[0], b)

    def test_short_window_one_ask(self):
        """GUARD: a window inside the limit (a regular poll's 24 days) is asked once, as given."""
        route, asked, half_hours = self._paging_supplier()
        c = self._client({"/v1/electricity-meter-points/": route, "page2": route})
        lo, hi = "2026-11-14T09:10:03Z", "2026-12-08T09:10:03Z"
        rows = run(c.get_consumption("2600000000001", "11111111",
                                     period_from=lo, period_to=hi))
        self.assertEqual(asked, [(lo, hi)])
        self.assertEqual(len(rows), len(half_hours(lo, hi)))

    def test_newest_first_kept(self):
        """order_by='-period' returns newest first across pieces, each half-hour once."""
        route, asked, _ = self._paging_supplier()
        c = self._client({"/v1/electricity-meter-points/": route, "page2": route})
        rows = run(c.get_consumption("2600000000001", "11111111", order_by="-period",
                                     period_from="2026-09-01T00:00:00Z",
                                     period_to="2026-11-01T00:00:00Z"))
        starts = [r["interval_start"] for r in rows]
        self.assertEqual(starts, sorted(starts, reverse=True))
        self.assertEqual(len(starts), len(set(starts)))

    # ── a supplier paging smaller than asked: the repeat guard (8 Dec 2026) ──
    def _small_page_supplier(self, real_page=500):
        """Pages at `real_page` whatever page_size says; every page after the first swaps every
        10th row for a repeat of the page before's."""
        route0, _, half_hours = self._paging_supplier()
        asked, pending = [], []

        def route(url, params):
            if "pageN" in url:
                return FakeResp(200, pending.pop(0))
            asked.append((params["period_from"], params["period_to"]))
            rows = half_hours(params["period_from"], params["period_to"])
            pages = [rows[i:i + real_page] for i in range(0, len(rows), real_page)]
            for n in range(1, len(pages)):
                prev = pages[n - 1]
                pages[n] = [prev[i] if i % 10 == 0 else r for i, r in enumerate(pages[n])]
            for n, pg in enumerate(pages[1:], 1):
                pending.append({"results": pg, "next": "https://api.edfgb-kraken.energy/pageN"
                                if n < len(pages) - 1 else None})
            return FakeResp(200, {"results": pages[0], "next": "https://api.edfgb-kraken.energy/pageN"
                                  if len(pages) > 1 else None})
        return route, asked, half_hours

    def test_repeats_asked_again_by_day(self):
        """Regression (8 Dec 2026): a supplier paging at 500 rows, not the 1,500 asked, loses
        half-hours even inside a 28-day piece. The answer repeats half-hours, so the piece is asked
        again a day at a time, and every half-hour comes back once."""
        route, asked, half_hours = self._small_page_supplier()
        c = self._client({"/v1/electricity-meter-points/": route, "pageN": route})
        lo, hi = "2026-10-01T00:00:00Z", "2026-10-29T00:00:00Z"
        with self.assertLogs("kraken_api_client", level="WARNING") as cm:
            rows = run(c.get_consumption("2600000000001", "11111111",
                                         period_from=lo, period_to=hi))
        want = [r["interval_start"] for r in half_hours(lo, hi)]
        self.assertEqual([r["interval_start"] for r in rows], want)
        self.assertEqual(len(asked), 1 + 28)            # the piece, then its 28 days
        self.assertTrue(any("a day at a time" in m for m in cm.output))

    def test_sound_answer_no_extra_ask(self):
        """GUARD: an answer with no repeated half-hour is not asked again."""
        route, asked, half_hours = self._small_page_supplier(real_page=5000)
        c = self._client({"/v1/electricity-meter-points/": route, "pageN": route})
        lo, hi = "2026-10-01T00:00:00Z", "2026-10-29T00:00:00Z"
        rows = run(c.get_consumption("2600000000001", "11111111",
                                     period_from=lo, period_to=hi))
        self.assertEqual(asked, [(lo, hi)])
        self.assertEqual(len(rows), len(half_hours(lo, hi)))

    def test_get_unit_rates(self):
        payload = {"results": [{"value_inc_vat": 24.5,
                                "valid_from": "2026-05-01T00:00:00Z",
                                "valid_to": None}], "next": None}
        c = self._client({"/standard-unit-rates/": FakeResp(200, payload)})
        rates = run(c.get_unit_rates("AGILE-FLEX-22-11-25",
                                     "E-1R-AGILE-FLEX-22-11-25-A"))
        self.assertEqual(rates[0]["value_inc_vat"], 24.5)

    def test_get_standing_charges(self):
        payload = {"results": [{"value_inc_vat": 47.85,
                                "valid_from": "2026-05-01T00:00:00Z",
                                "valid_to": None}], "next": None}
        c = self._client({"/standing-charges/": FakeResp(200, payload)})
        sc = run(c.get_standing_charges("AGILE-FLEX-22-11-25",
                                        "E-1R-AGILE-FLEX-22-11-25-A"))
        self.assertEqual(sc[0]["value_inc_vat"], 47.85)


class TestAutoDiscover(unittest.TestCase):
    def _client(self, account_json):
        c = KrakenAPIClient("test-key", "A-ABCD1234")
        c._session = FakeSession({"/v1/accounts/": FakeResp(200, account_json)})
        c._owns_session = True
        return c

    def test_import_and_export_identified(self):
        c = self._client(ACCOUNT_JSON)
        d = run(c.auto_discover())
        self.assertEqual(d["account_number"], "A-ABCD1234")
        self.assertEqual(d["import"]["mpan"], "1000000000001")
        self.assertEqual(d["import"]["serial"], "11111111")
        self.assertEqual(d["import"]["product_code"], "AGILE-FLEX-22-11-25")
        self.assertEqual(d["export"]["mpan"], "2000000000002")
        self.assertEqual(d["properties"], 1)
        self.assertEqual(d["warnings"], [])

    def test_multi_property_warns(self):
        acct = json.loads(json.dumps(ACCOUNT_JSON))
        second = json.loads(json.dumps(acct["properties"][0]))
        second["id"] = 9999999
        acct["properties"].append(second)
        c = self._client(acct)
        d = run(c.auto_discover())
        self.assertEqual(d["properties"], 2)
        self.assertTrue(any("single" in w for w in d["warnings"]))

    def test_no_export_mpan(self):
        acct = json.loads(json.dumps(ACCOUNT_JSON))
        acct["properties"][0]["electricity_meter_points"] = [
            acct["properties"][0]["electricity_meter_points"][0]]
        c = self._client(acct)
        d = run(c.auto_discover())
        self.assertIsNone(d["export"])
        self.assertIsNotNone(d["import"])

    def test_moved_out_property_skipped(self):
        acct = json.loads(json.dumps(ACCOUNT_JSON))
        acct["properties"][0]["moved_out_at"] = "2024-01-01T00:00:00Z"
        # add an active property
        active = json.loads(json.dumps(ACCOUNT_JSON["properties"][0]))
        active["moved_out_at"] = None
        active["electricity_meter_points"][0]["mpan"] = "3000000000003"
        acct["properties"].append(active)
        c = self._client(acct)
        d = run(c.auto_discover())
        self.assertEqual(d["import"]["mpan"], "3000000000003")
        self.assertEqual(d["properties"], 1)


class TestTestConnection(unittest.TestCase):
    def _client(self, resp):
        c = KrakenAPIClient("test-key", "A-ABCD1234")
        c._session = FakeSession({"/v1/accounts/": resp})
        c._owns_session = True
        return c

    def test_ok(self):
        r = run(self._client(FakeResp(200, ACCOUNT_JSON)).test_connection())
        self.assertTrue(r["ok"])
        self.assertEqual(r["account_number"], "A-ABCD1234")

    def test_auth_fail(self):
        r = run(self._client(FakeResp(401, {}, "no")).test_connection())
        self.assertFalse(r["ok"])
        self.assertIn("auth", r["detail"])

    def test_rate_limited(self):
        r = run(self._client(FakeResp(429, {}, "no")).test_connection())
        self.assertFalse(r["ok"])
        self.assertIn("rate", r["detail"])


def _make_jwt(exp):
    """Build an unsigned JWT-shaped string carrying the given exp claim."""
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"header.{payload}.sig"


def _gql_data(data):
    return FakeResp(200, {"data": data})


def _gql_errors(errors):
    return FakeResp(200, {"errors": errors})


def _meas_node(start, kwh, tou_label, tou_incl, *, standing_incl="1.12"):
    """A measurements edge in the shape the live API returns."""
    return {"node": {
        "value": kwh, "unit": "kwh", "startAt": start, "endAt": start,
        "metaData": {"statistics": [
            {"type": "STANDING_CHARGE_COST", "label": None,
             "costInclTax": {"estimatedAmount": standing_incl},
             "costExclTax": {"estimatedAmount": "1.07"}},
            {"type": "TOU_BUCKET_COST", "label": tou_label,
             "costInclTax": {"estimatedAmount": tou_incl},
             "costExclTax": {"estimatedAmount": "0"}},
        ]}}}


def _meas_page(edges, *, has_next=False, cursor=None):
    return {"account": {"properties": [{"measurements": {
        "edges": edges,
        "pageInfo": {"hasNextPage": has_next, "endCursor": cursor}}}]}}


class TestGraphQLToken(unittest.TestCase):
    def _client(self, gql_responses):
        c = KrakenAPIClient("test-key", "A-ABCD1234")
        c._session = FakeSession(gql_responses=gql_responses)
        c._owns_session = True
        return c

    def test_obtain_and_cache(self):
        import time
        tok = _make_jwt(time.time() + 3600)
        c = self._client([_gql_data({"obtainKrakenToken": {"token": tok}})])
        t1 = run(c._get_gql_token())
        self.assertEqual(t1, tok)
        # The token mutation uses the typed-variable form with the API key under
        # the 'APIKey' field of the $input variable (matches Octopus's own
        # example repo). Verify both the query shape and the variable.
        _url, body, headers, auth = c._session.post_calls[0]
        self.assertIn("ObtainJSONWebTokenInput", body["query"])
        self.assertEqual(body["variables"]["input"]["APIKey"], c._api_key)
        # The token mutation must carry NO auth — neither Basic (which would
        # leak from a session-level default and is rejected by GraphQL) nor an
        # Authorization header. This was the root cause of the persistent
        # KT-CT-1143 failures.
        self.assertIsNone(auth)
        self.assertNotIn("Authorization", headers or {})
        # Second call uses cache — no further POST.
        t2 = run(c._get_gql_token())
        self.assertEqual(t2, tok)
        self.assertEqual(len(c._session.post_calls), 1)

    def test_refresh_when_expired(self):
        import time
        old = _make_jwt(time.time() + 10)   # within skew → must refresh
        new = _make_jwt(time.time() + 3600)
        c = self._client([
            _gql_data({"obtainKrakenToken": {"token": old}}),
            _gql_data({"obtainKrakenToken": {"token": new}}),
        ])
        run(c._get_gql_token())
        t2 = run(c._get_gql_token())
        self.assertEqual(t2, new)
        self.assertEqual(len(c._session.post_calls), 2)

    def test_token_request_is_unauthenticated(self):
        import time
        tok = _make_jwt(time.time() + 3600)
        c = self._client([_gql_data({"obtainKrakenToken": {"token": tok}})])
        run(c._get_gql_token())
        # The obtain-token POST must NOT carry an Authorization header.
        _, _, headers, _auth = c._session.post_calls[0]
        self.assertNotIn("Authorization", headers)

    def test_no_token_raises(self):
        c = self._client([_gql_data({"obtainKrakenToken": {}})])
        with self.assertRaises(KrakenAuthError):
            run(c._get_gql_token())


class TestGraphQLQueries(unittest.TestCase):
    def _client(self, gql_responses):
        import time
        c = KrakenAPIClient("test-key", "A-ABCD1234")
        c._session = FakeSession(gql_responses=gql_responses)
        c._owns_session = True
        # Pre-seed a valid cached token so query POSTs skip the token mutation.
        c._gql_token = _make_jwt(time.time() + 3600)
        c._gql_token_exp = time.time() + 3600
        return c

    def test_get_device_id(self):
        data = {"account": {"electricityAgreements": [
            {"meterPoint": {"meters": [
                {"smartDevices": [{"deviceId": "abc-123-device"}]}]}}]}}
        c = self._client([_gql_data(data)])
        did = run(c.get_device_id())
        self.assertEqual(did, "abc-123-device")
        # Authenticated query carries the 'JWT ' prefix (per working examples).
        _, _, headers, _auth = c._session.post_calls[0]
        self.assertEqual(headers["Authorization"], f"JWT {c._gql_token}")

    def test_get_device_id_none_when_no_mini(self):
        data = {"account": {"electricityAgreements": [
            {"meterPoint": {"meters": [{"smartDevices": []}]}}]}}
        c = self._client([_gql_data(data)])
        self.assertIsNone(run(c.get_device_id()))

    def test_get_telemetry(self):
        data = {"smartMeterTelemetry": [
            {"readAt": "2026-05-01T00:00:00Z", "demand": -250,
             "consumption": 1234567, "consumptionDelta": 0.0}]}
        c = self._client([_gql_data(data)])
        rows = run(c.get_telemetry("abc-123", "2026-05-01T00:00:00Z",
                                   "2026-05-01T00:30:00Z"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["demand"], -250)
        self.assertEqual(rows[0]["consumption"], 1234567)

    def test_telemetry_does_not_select_the_deprecated_cost_delta(self):
        # #375: Octopus deprecated SmartMeterTelemetryType.costDelta (removal on or after
        # 2027-12-01). EMT never read it; selecting it would fail the query once it is removed.
        import kraken_api_client as kac
        c = self._client([_gql_data({"smartMeterTelemetry": []})])
        run(c.get_telemetry("abc-123", "2026-05-01T00:00:00Z", "2026-05-01T00:30:00Z"))
        body = c._session.post_calls[0][1]
        query = body["query"]
        self.assertIn("consumption", query)
        self.assertNotIn("costDelta", query)
        self.assertNotIn("costDelta", kac._EMT_GRAPHQL_FIELDS)

    def test_get_measurements_parses_cost_and_label(self):
        resp = _meas_page([
            _meas_node("2024-07-01T01:00:00+01:00", "0.108", "OFF_PEAK",
                       "0.75603780000", standing_incl="1.12"),
            _meas_node("2024-07-01T05:30:00+01:00", "0.001", "STANDARD_RATE",
                       "0.02278395000", standing_incl="1.12"),
        ])
        c = self._client([_gql_data(resp)])
        rows = run(c.get_measurements("2600000000000", "2024-07-01T00:00:00Z",
                                      "2024-07-02T00:00:00Z"))
        self.assertEqual(len(rows), 2)
        # +01:00 01:00 → naive-UTC 00:00.
        self.assertEqual(rows[0]["start"], "2024-07-01T00:00:00")
        self.assertTrue(rows[0]["off_peak"])                     # OFF_PEAK label
        self.assertAlmostEqual(rows[0]["cost_incl"], 0.0075604, places=6)  # pence→£
        self.assertAlmostEqual(rows[0]["standing_incl"], 0.0112, places=6)
        self.assertEqual(rows[0]["kwh"], 0.108)
        self.assertFalse(rows[1]["off_peak"])                    # STANDARD_RATE

    def test_get_measurements_paginates(self):
        c = self._client([
            _gql_data(_meas_page(
                [_meas_node("2024-07-01T01:00:00+01:00", "0.1", "OFF_PEAK", "0.7")],
                has_next=True, cursor="c1")),
            _gql_data(_meas_page(
                [_meas_node("2024-07-01T01:30:00+01:00", "0.1", "OFF_PEAK", "0.7")],
                has_next=False)),
        ])
        rows = run(c.get_measurements("2600000000000", "s", "e"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(c._session.post_calls), 2)          # followed the cursor

    def test_recover_asks_the_local_day(self):
        # One query for the half-hour's local day, exactly — not padded, which Octopus answers
        # without costs (16 Nov 2026; test_measurement_day_windows.py).
        slot = "2026-01-15T02:00:00"
        c = self._client([_gql_data(_meas_page([
            _meas_node("2026-01-15T02:00:00+00:00", "6.326", "OFF_PEAK", "34.7")]))])
        rec = run(c.recover_measurement_costs("2600000000000", [slot], pace_s=0))
        self.assertIn(slot, rec)
        self.assertTrue(rec[slot]["off_peak"])
        self.assertEqual(len(c._session.post_calls), 1)
        _u, body, _h, _a = c._session.post_calls[0]
        self.assertEqual(body["variables"]["start"], "2026-01-15T00:00:00Z")
        self.assertEqual(body["variables"]["end"], "2026-01-16T00:00:00Z")

    def test_recover_keeps_the_days_standard(self):
        # The day's answer is the truth, STANDARD too: no second query to look for OFF_PEAK.
        slot = "2026-01-15T08:00:00"
        c = self._client([_gql_data(_meas_page([
            _meas_node("2026-01-15T08:00:00+00:00", "3.6", "STANDARD_RATE", "101.0")]))])
        rec = run(c.recover_measurement_costs("2600000000000", [slot], pace_s=0))
        self.assertFalse(rec[slot]["off_peak"])
        self.assertAlmostEqual(rec[slot]["cost_incl"], 1.01, places=4)
        self.assertEqual(len(c._session.post_calls), 1)

    def test_recover_omits_genuinely_empty(self):
        # The day, the month and noon to noon all come back empty (stripped/no cost) → the slot
        # is omitted so the caller keeps its fallback; a price is never invented.
        empty = lambda: _gql_data(_meas_page([
            {"node": {"value": "3.0", "unit": "kwh",
                      "startAt": "2026-01-15T02:00:00+00:00",
                      "endAt": "2026-01-15T02:30:00+00:00",
                      "metaData": {"statistics": []}}}]))
        c = self._client([empty(), empty(), empty()])
        rec = run(c.recover_measurement_costs(
            "2600000000000", ["2026-01-15T02:00:00"], pace_s=0, max_attempts=2))
        self.assertEqual(rec, {})
        self.assertEqual(len(c._session.post_calls), 3)   # the day, the month, noon to noon

    def test_recover_one_query_a_day(self):
        # Two half-hours of 15 Jan and one of 10 Jan: two queries, newest day first.
        s1a, s1b = "2026-01-15T07:30:00", "2026-01-15T08:00:00"
        s2 = "2026-01-10T22:30:00"
        sweep = _gql_data(_meas_page([
            _meas_node("2026-01-15T07:30:00+00:00", "3.6", "OFF_PEAK", "25.4"),
            _meas_node("2026-01-15T08:00:00+00:00", "3.5", "OFF_PEAK", "25.0")]))
        other = _gql_data(_meas_page([
            _meas_node("2026-01-10T22:30:00+00:00", "3.1", "OFF_PEAK", "21.8")]))
        c = self._client([sweep, other])
        rec = run(c.recover_measurement_costs(
            "2600000000000", [s1a, s1b, s2], pace_s=0))
        self.assertEqual(set(rec), {s1a, s1b, s2})
        self.assertEqual(len(c._session.post_calls), 2)   # one a day, not one a half-hour

    def test_query_too_large_raises_distinct_error(self):
        # KT-CT-1188 (complexity) / KT-CT-1189 (node count) must raise the
        # distinct too-large error, not a generic KrakenAPIError, so the caller
        # shrinks the window instead of pointlessly retrying.
        from kraken_api_client import KrakenQueryTooLargeError
        c = self._client([_gql_errors([
            {"message": "Query exceeds maximum allowed node count",
             "extensions": {"errorCode": "KT-CT-1189"}}])])
        with self.assertRaises(KrakenQueryTooLargeError):
            run(c.get_device_id())

    def test_parse_node_mixed_label_is_none(self):
        node = {"value": "1.0", "startAt": "2024-07-01T01:00:00+01:00",
                "endAt": "2024-07-01T01:30:00+01:00", "metaData": {"statistics": [
                    {"type": "TOU_BUCKET_COST", "label": "OFF_PEAK",
                     "costInclTax": {"estimatedAmount": "3.0"}},
                    {"type": "TOU_BUCKET_COST", "label": "STANDARD_RATE",
                     "costInclTax": {"estimatedAmount": "5.0"}}]}}
        p = KrakenAPIClient._parse_measurement_node(node)
        self.assertIsNone(p["off_peak"])                          # mixed buckets
        self.assertAlmostEqual(p["cost_incl"], 0.08, places=4)    # (3+5)p → £0.08

    def test_rate_limit_info(self):
        c = self._client([_gql_data({"rateLimitInfo": {"pointsAllowanceRateLimit": {
            "limit": 100, "remainingPoints": 20, "usedPoints": 80,
            "ttl": 3600, "isBlocked": False}}})])
        info = run(c.get_rate_limit())
        self.assertEqual(info["remaining"], 20)
        self.assertEqual(info["pointsLimit"], 100)
        self.assertFalse(info["isBlocked"])

    def test_rate_limit_info_absent(self):
        c = self._client([_gql_data({})])
        self.assertIsNone(run(c.get_rate_limit()))

    def test_rate_limit_unavailable_disables_after_first_failure(self):
        # A tenant whose rateLimitInfo type differs (HTTP 400) must not be
        # re-queried every chunk — one failure disables the check.
        c = self._client([])
        calls = {"n": 0}
        async def _boom(*a, **k):
            calls["n"] += 1
            raise KrakenAPIError("HTTP 400: Cannot query field 'pointsUsed'")
        c._graphql = _boom
        self.assertIsNone(run(c.get_rate_limit()))
        self.assertIsNone(run(c.get_rate_limit()))
        self.assertIsNone(run(c.get_rate_limit()))
        self.assertEqual(calls["n"], 1)     # queried once, then cached off

    def test_get_dispatches_normalises_fields(self):
        # Current API surface (post-3.0.3/3.0.4 migration):
        #   • provider comes from the polymorphic `devices` query (make first,
        #     then provider) for an onboarded charging device — replaces the deprecated
        #     registeredKrakenflexDevice.provider.
        #   • planned dispatches come from a SECOND query, flexPlannedDispatches,
        #     keyed by that device's id, carrying start/end + type + energyAddedKwh
        #     (normalised: type→source, energyAddedKwh→delta).
        #   • completedDispatches still hang off the first query with meta.source.
        dispatches_resp = {
            "completedDispatches": [
                {"start": "2026-06-06T02:00:00Z", "end": "2026-06-06T02:30:00Z",
                 "delta": "-2.9", "meta": {"source": None, "location": "AT_HOME"}}],
            "devices": [
                {"id": "cp-1", "make": "MYENERGI", "provider": "OCTOPUS_ENERGY",
                 "deviceType": "ELECTRIC_VEHICLES", "__typename": "SmartFlexVehicle",
                 "status": {"currentState": "SMART_CONTROL_CAPABLE"}}],
        }
        flex_resp = {
            "flexPlannedDispatches": [
                {"start": "2026-06-06T10:00:00Z", "end": "2026-06-06T10:30:00Z",
                 "type": "smart", "energyAddedKwh": "1.5"}],
        }
        c = self._client([_gql_data(dispatches_resp), _gql_data(flex_resp)])
        # Skip the one-shot schema-deprecation introspection (covered by its own
        # tests) so it doesn't consume a canned response before the two we queue.
        c._deprecation_checked = True
        res = run(c.get_dispatches("A-123"))
        # provider = device manufacturer (make), not the flex provider
        self.assertEqual(res["provider"], "MYENERGI")
        self.assertEqual(len(res["planned"]), 1)
        p = res["planned"][0]
        self.assertEqual(p["start"], "2026-06-06T10:00:00Z")
        self.assertEqual(p["end"], "2026-06-06T10:30:00Z")
        self.assertEqual(p["source"], "smart")     # normalised from `type`
        self.assertEqual(p["delta"], "1.5")        # normalised from energyAddedKwh
        self.assertEqual(res["completed"][0]["source"], None)

    def test_get_dispatches_reads_no_device_provider(self):
        # #118: Octopus deprecated the devices' `provider` (removal on or after
        # 2027-04-15). EMT no longer selects it, and a charging device without a make
        # is still the one whose planned dispatches are fetched.
        sent = []
        c = self._client([_gql_data({"completedDispatches": [], "devices": [
            {"id": "m-1", "make": None, "deviceType": "ELECTRICITY_METERS",
             "__typename": "SmartFlexDevice", "status": {"currentState": "SMART_CONTROL_CAPABLE"}},
            {"id": "cp-1", "make": None, "deviceType": "ELECTRIC_VEHICLES",
             "__typename": "SmartFlexChargePoint", "status": {"currentState": "SMART_CONTROL_CAPABLE"}}]}),
            _gql_data({"flexPlannedDispatches": []})])
        c._deprecation_checked = True
        orig = c._graphql
        async def _spy(query, variables=None, *a, **k):
            sent.append((query, variables))
            return await orig(query, variables, *a, **k)
        c._graphql = _spy
        res = run(c.get_dispatches("A-123"))
        self.assertNotIn("provider", sent[0][0])
        self.assertEqual(sent[1][1], {"devId": "cp-1"})
        self.assertIsNone(res["provider"])

    def test_get_dispatches_empty(self):
        c = self._client([_gql_data({"plannedDispatches": [],
                                     "completedDispatches": [],
                                     "registeredKrakenflexDevice": None})])
        res = run(c.get_dispatches("A-123"))
        self.assertEqual(res["planned"], [])
        self.assertEqual(res["completed"], [])
        self.assertIsNone(res["provider"])


    def test_graphql_rate_limit_error(self):
        # Retries exhausted → the rate-limit error finally surfaces.
        errs = [_gql_errors([{"message": "Too many requests",
                              "extensions": {"errorCode": "KT-CT-1199"}}])
                for _ in range(kc._GQL_MAX_RETRIES + 1)]
        c = self._client(errs)
        with patch("kraken_api_client.asyncio.sleep", new=AsyncMock()) as slept:
            with self.assertRaises(KrakenRateLimitError):
                run(c._graphql("query { x }", authenticated=False))
        self.assertEqual(slept.await_count, kc._GQL_MAX_RETRIES)        # slept each retry
        self.assertEqual(len(c._session.post_calls), kc._GQL_MAX_RETRIES + 1)

    def test_graphql_retries_then_succeeds(self):
        # One KT-CT-1199, then success → backoff retries and returns the data.
        c = self._client([
            _gql_errors([{"message": "rate", "extensions": {"errorCode": "KT-CT-1199"}}]),
            _gql_data({"ok": True}),
        ])
        with patch("kraken_api_client.asyncio.sleep", new=AsyncMock()) as slept:
            data = run(c._graphql("query { ok }", authenticated=False))
        self.assertEqual(data, {"ok": True})
        self.assertEqual(len(c._session.post_calls), 2)                 # retried once
        self.assertEqual(slept.await_count, 1)

    def test_graphql_5xx_retryable(self):
        # HTTP 5xx is transient → retried, then succeeds.
        c = self._client([FakeResp(503, {}, "busy"), _gql_data({"ok": True})])
        with patch("kraken_api_client.asyncio.sleep", new=AsyncMock()):
            data = run(c._graphql("query { ok }", authenticated=False))
        self.assertEqual(data, {"ok": True})
        self.assertEqual(len(c._session.post_calls), 2)

    def test_graphql_generic_error_not_retried(self):
        # A non-rate-limit GraphQL error is non-retryable → raises on first attempt.
        c = self._client([_gql_errors([{"message": "Something broke",
                          "extensions": {"errorCode": "KT-CT-9999"}}])])
        with patch("kraken_api_client.asyncio.sleep", new=AsyncMock()) as slept:
            with self.assertRaises(KrakenAPIError):
                run(c._graphql("query { x }", authenticated=False))
        self.assertEqual(slept.await_count, 0)                          # no retry
        self.assertEqual(len(c._session.post_calls), 1)


class TestBottlecapDaveDetection(unittest.TestCase):
    def _states(self, *eids_with_attrs):
        return [{"entity_id": e, "attributes": a}
                for e, a in eids_with_attrs]

    def test_empty(self):
        d = kc.detect_bottlecapdave([])
        self.assertFalse(d["found"])
        self.assertIsNone(d["import"])

    def test_import_only(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate",
             {"account_id": "A-ABCD1234"}),
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_previous_accumulative_consumption",
             {}),
        ))
        self.assertTrue(d["found"])
        self.assertEqual(d["import"]["mpan"], "1900000000001")
        self.assertEqual(d["import"]["serial"], "21L1234567")
        self.assertEqual(d["account_number"], "A-ABCD1234")
        self.assertIsNone(d["export"])
        self.assertFalse(d["mini_available"])

    def test_import_and_export(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1111111_1900000000001_current_rate", {}),
            ("sensor.octopus_energy_electricity_21L2222222_1900000000002_export_current_rate", {}),
        ))
        self.assertEqual(d["import"]["mpan"], "1900000000001")
        self.assertEqual(d["export"]["mpan"], "1900000000002")

    def test_mini_detected(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_accumulative_consumption", {}),
        ))
        self.assertTrue(d["mini_available"])

    def test_ignores_non_bcd_and_gas(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_gas_G4A1234567_1234567890_current_rate", {}),
            ("sensor.something_else", {}),
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate", {}),
        ))
        self.assertEqual(d["entity_count"], 1)  # gas + other ignored
        self.assertEqual(d["import"]["serial"], "21L1234567")

    def test_account_from_account_number_attr(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate",
             {"account_number": "A-ZZZZ9999"}),
        ))
        self.assertEqual(d["account_number"], "A-ZZZZ9999")

    def test_rate_and_standing_charge_sensors_captured(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate", {}),
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_standing_charge", {}),
        ))
        self.assertEqual(d["rate_sensor"],
            "sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate")
        self.assertEqual(d["standing_charge_sensor"],
            "sensor.octopus_energy_electricity_21L1234567_1900000000001_current_standing_charge")
        self.assertIsNone(d["export_rate_sensor"])

    def test_export_rate_sensor_separate_from_import(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1111111_1900000000001_current_rate", {}),
            ("sensor.octopus_energy_electricity_21L2222222_1900000000002_export_current_rate", {}),
        ))
        self.assertEqual(d["rate_sensor"],
            "sensor.octopus_energy_electricity_21L1111111_1900000000001_current_rate")
        self.assertEqual(d["export_rate_sensor"],
            "sensor.octopus_energy_electricity_21L2222222_1900000000002_export_current_rate")

    def test_not_found_has_null_sensors(self):
        # Pure-API path: no BCD → all pre-fill fields null/false.
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.something_else", {}),
        ))
        self.assertFalse(d["found"])
        self.assertIsNone(d["rate_sensor"])
        self.assertIsNone(d["standing_charge_sensor"])
        self.assertIsNone(d["demand_sensor"])

    def test_demand_sensor_captured_for_live_power(self):
        # current_demand (W) is the live-power sensor the wizard pre-fills so EMT
        # reads live power off BCD instead of polling the Mini (detection offload).
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate", {}),
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_demand", {}),
        ))
        self.assertEqual(d["demand_sensor"],
            "sensor.octopus_energy_electricity_21L1234567_1900000000001_current_demand")
        self.assertTrue(d["mini_available"])   # current_demand also implies Mini

    def test_demand_sensor_import_side_only(self):
        # An export-side demand sensor must NOT populate the (import) Live Power field.
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L2222222_1900000000002_export_current_demand", {}),
        ))
        self.assertIsNone(d["demand_sensor"])

    def test_no_demand_sensor_when_no_mini(self):
        d = kc.detect_bottlecapdave(self._states(
            ("sensor.octopus_energy_electricity_21L1234567_1900000000001_current_rate", {}),
        ))
        self.assertIsNone(d["demand_sensor"])


class TestDetectOhmeChargeMode(unittest.TestCase):
    def _st(self, eid, state="", attrs=None):
        return {"entity_id": eid, "state": state, "attributes": attrs or {}}

    def test_empty(self):
        d = kc.detect_ohme_charge_mode([])
        self.assertFalse(d["found"])
        self.assertIsNone(d["integration"])

    def test_no_ohme_entities(self):
        d = kc.detect_ohme_charge_mode([
            self._st("select.thermostat_mode", "heat"),
            self._st("binary_sensor.front_door", "off"),
        ])
        self.assertFalse(d["found"])

    def test_official_smart_charge(self):
        d = kc.detect_ohme_charge_mode([
            self._st("select.ohme_epod_charge_mode", "Smart charge"),
        ])
        self.assertTrue(d["found"])
        self.assertEqual(d["integration"], "official")
        self.assertEqual(d["charge_mode_entity"], "select.ohme_epod_charge_mode")
        self.assertEqual(d["mode"], "Smart charge")
        self.assertIs(d["is_boost"], False)

    def test_official_max_charge_is_boost(self):
        d = kc.detect_ohme_charge_mode([
            self._st("select.ohme_home_pro_charge_mode", "Max charge"),
        ])
        self.assertTrue(d["found"])
        self.assertIs(d["is_boost"], True)

    def test_official_paused_not_boost(self):
        d = kc.detect_ohme_charge_mode([
            self._st("select.ohme_epod_charge_mode", "Paused"),
        ])
        self.assertIs(d["is_boost"], False)

    def test_official_detected_by_state_value_when_id_atypical(self):
        # id doesn't contain charge_mode, but the state is a known mode value.
        d = kc.detect_ohme_charge_mode([
            self._st("select.ohme_epod_setting", "Smart charge"),
        ])
        self.assertTrue(d["found"])
        self.assertEqual(d["integration"], "official")

    def test_danr_charge_slot_active_spotted_not_read(self):
        # dan-r's integration is no longer read (29 Nov 2026): spotted, for Settings and the log
        d = kc.detect_ohme_charge_mode([
            self._st("binary_sensor.ohme_epod_charge_slot_active", "on"),
        ])
        self.assertFalse(d["found"])
        self.assertIsNone(d["integration"])
        self.assertEqual(d["danr_entity"], "binary_sensor.ohme_epod_charge_slot_active")

    def test_official_read_beside_danr_regardless_of_order(self):
        danr = self._st("binary_sensor.ohme_epod_charge_slot_active", "on")
        official = self._st("select.ohme_epod_charge_mode", "Max charge")
        # danr first
        d1 = kc.detect_ohme_charge_mode([danr, official])
        self.assertEqual(d1["integration"], "official")
        self.assertIs(d1["is_boost"], True)
        # official first
        d2 = kc.detect_ohme_charge_mode([official, danr])
        self.assertEqual(d2["integration"], "official")
        self.assertEqual(d2["charge_mode_entity"], "select.ohme_epod_charge_mode")

    def test_status_sensor_captured(self):
        d = kc.detect_ohme_charge_mode([
            self._st("select.ohme_epod_charge_mode", "Smart charge"),
            self._st("sensor.ohme_epod_status", "Charging"),
        ])
        self.assertEqual(d["status_entity"], "sensor.ohme_epod_status")

    def test_non_ohme_select_with_modelike_value_ignored(self):
        # Teeth: a non-OHME select must not be picked up even if its state could
        # look mode-like — the "ohme" anchor is required.
        d = kc.detect_ohme_charge_mode([
            self._st("select.car_charger_charge_mode", "Smart charge"),
        ])
        self.assertFalse(d["found"])


class TestPickActiveMeter(unittest.TestCase):
    """Issue #244: an MPAN with several meters (after an exchange) must resolve to
    the CURRENT meter, not meters[0] (the swapped-out one), or DCC import
    settlement queries the wrong serial and never settles."""

    def test_empty(self):
        self.assertIsNone(kc._pick_active_meter([]))
        self.assertIsNone(kc._pick_active_meter(None))

    def test_single_meter(self):
        m = {"serial_number": "Z9990001"}
        self.assertEqual(kc._pick_active_meter([m]), m)

    def test_multi_meter_picks_last_not_first(self):
        # reporter's shape: three meters "0","1","2" with the last being current
        ms = [{"serial_number": "OLD-0"}, {"serial_number": "OLD-1"},
              {"serial_number": "CUR-2"}]
        self.assertEqual(kc._pick_active_meter(ms)["serial_number"], "CUR-2")

    def test_removal_signal_excludes_old_meter(self):
        ms = [{"serial_number": "NEW", "removed_at": None},
              {"serial_number": "GONE", "removed_at": "2025-01-01"}]
        # GONE is last but flagged removed -> pick the live NEW
        self.assertEqual(kc._pick_active_meter(ms)["serial_number"], "NEW")

    def test_active_flag_preferred(self):
        ms = [{"serial_number": "A", "is_active": True},
              {"serial_number": "B", "is_active": False}]
        self.assertEqual(kc._pick_active_meter(ms)["serial_number"], "A")

    def test_active_to_excludes_retired_meter(self):
        # Kraken's authoritative signal (per BCD): active_to set == retired.
        # OLD is listed last but is retired -> pick the live NEW despite order.
        ms = [{"serial_number": "NEW", "active_to": None,
               "active_from": "2026-06-01"},
              {"serial_number": "OLD", "active_to": "2026-06-01",
               "active_from": "2024-01-01"}]
        self.assertEqual(kc._pick_active_meter(ms)["serial_number"], "NEW")
        # camelCase variant too
        ms2 = [{"serial_number": "NEW", "activeTo": None},
               {"serial_number": "OLD", "activeTo": "2026-06-01"}]
        self.assertEqual(kc._pick_active_meter(ms2)["serial_number"], "NEW")

    def test_overlap_both_live_picks_most_recent(self):
        # Brief exchange overlap: both still active_to=None. The still-reporting /
        # most-recently-activated meter wins, regardless of list order.
        ms = [{"serial_number": "NEW", "active_to": None,
               "active_from": "2026-06-01", "latest_consumption": "2026-06-05"},
              {"serial_number": "OLD", "active_to": None,
               "active_from": "2024-01-01", "latest_consumption": "2026-05-30"}]
        self.assertEqual(kc._pick_active_meter(ms)["serial_number"], "NEW")
        # even if the newer meter is listed FIRST (order can't be relied on)
        self.assertEqual(kc._pick_active_meter(list(reversed(ms)))["serial_number"], "NEW")

    def test_no_signals_falls_back_to_last(self):
        # bare payload with no active_to / consumption / active flags -> list order
        ms = [{"serial_number": "OLD-0"}, {"serial_number": "CUR-1"}]
        self.assertEqual(kc._pick_active_meter(ms)["serial_number"], "CUR-1")


class TestGraphQLEdge403Breaker(unittest.TestCase):
    """A GraphQL edge/WAF 403 opens a circuit breaker that short-circuits further
    GraphQL calls (so the Mini/dispatch stop hammering) until a success clears it."""

    def _client(self, gql_responses):
        c = KrakenAPIClient(api_key="k", account_number="A-1")
        c._session = FakeSession(gql_responses=gql_responses)
        c._owns_session = False
        return c

    def test_403_opens_breaker_then_short_circuits(self):
        from kraken_api_client import KrakenCooldownError
        c = self._client([FakeResp(403, text='<!DOCTYPE HTML><TITLE>ERROR')])
        # First call hits the network, gets 403 → KrakenAPIError, breaker opens.
        with self.assertRaises(KrakenAPIError):
            run(c._graphql("query { x }", authenticated=False))
        self.assertGreater(c._gql_cooldown_remaining(), 0)
        self.assertEqual(c._gql_cooldown_backoff, kc._GQL_BREAKER_BASE)
        # Second call short-circuits WITHOUT touching the network.
        posts_before = len(c._session.post_calls)
        with self.assertRaises(KrakenCooldownError):
            run(c._graphql("query { x }", authenticated=False))
        self.assertEqual(len(c._session.post_calls), posts_before)

    def test_success_resets_breaker(self):
        c = self._client([FakeResp(200, {"data": {"ok": 1}})])
        # Simulate a prior cooldown that has since expired.
        c._gql_cooldown_backoff = kc._GQL_BREAKER_BASE
        c._gql_cooldown_until = 0.0
        c._gql_cooldown_logged = True
        data = run(c._graphql("query { x }", authenticated=False))
        self.assertEqual(data, {"ok": 1})
        self.assertEqual(c._gql_cooldown_backoff, 0.0)
        self.assertEqual(c._gql_cooldown_remaining(), 0.0)

    def test_backoff_doubles_on_repeated_403(self):
        c = self._client([FakeResp(403, text="<HTML>"),
                          FakeResp(403, text="<HTML>")])
        with self.assertRaises(KrakenAPIError):
            run(c._graphql("q", authenticated=False))
        first = c._gql_cooldown_backoff
        c._gql_cooldown_until = 0.0            # force expiry so the next call runs
        with self.assertRaises(KrakenAPIError):
            run(c._graphql("q", authenticated=False))
        self.assertEqual(c._gql_cooldown_backoff, first * 2)

    def test_non_403_4xx_does_not_open_breaker(self):
        c = self._client([FakeResp(400, text="bad request")])
        with self.assertRaises(KrakenAPIError):
            run(c._graphql("q", authenticated=False))
        self.assertEqual(c._gql_cooldown_remaining(), 0.0)   # only 403 trips it


class TestRestEdge403VsAuth(unittest.TestCase):
    """A REST edge/WAF 403 (HTML body) must NOT be reported as an auth failure —
    otherwise a transient block tells the user to rotate a working API key."""

    def _client(self, resp):
        c = KrakenAPIClient(api_key="k", account_number="A-1")
        c._session = FakeSession(routes={"/v1/foo": resp})
        c._owns_session = False
        return c

    def test_401_is_auth_error(self):
        with self.assertRaises(KrakenAuthError):
            run(self._client(FakeResp(401, text="unauthorized"))._get("/v1/foo"))

    def test_403_html_is_edge_block_not_auth(self):
        from kraken_api_client import KrakenEdgeBlockError
        c = self._client(FakeResp(403, text='<!DOCTYPE HTML><TITLE>ERROR'))
        with self.assertRaises(KrakenEdgeBlockError):
            run(c._get("/v1/foo"))
        # Crucially, it is NOT a KrakenAuthError, so no "check API key".
        c2 = self._client(FakeResp(403, text='<HTML>'))
        try:
            run(c2._get("/v1/foo"))
            self.fail("expected an error")
        except KrakenAuthError:
            self.fail("edge 403 must not be a KrakenAuthError")
        except KrakenEdgeBlockError:
            pass

    def test_403_json_body_is_auth_error(self):
        c = self._client(FakeResp(403, text='{"detail":"forbidden"}'))
        with self.assertRaises(KrakenAuthError):
            run(c._get("/v1/foo"))


class TestConnectionMessageForEdgeBlock(unittest.TestCase):
    """The Settings 'Test' button distinguishes an edge block from a key problem."""

    def _client(self, resp):
        c = KrakenAPIClient(api_key="k", account_number="A-1")
        c._session = FakeSession(routes={"/v1/accounts": resp})
        c._owns_session = False
        return c

    def test_edge_block_not_reported_as_key_problem(self):
        res = run(self._client(FakeResp(403, text="<HTML>ERROR")).test_connection())
        self.assertFalse(res["ok"])
        self.assertIn("not an API key problem", res["detail"])

    def test_genuine_401_reports_check_key(self):
        res = run(self._client(FakeResp(401, text="nope")).test_connection())
        self.assertFalse(res["ok"])
        self.assertIn("check API key", res["detail"])


def _dev(dev_id, state, dtype="ELECTRIC_VEHICLES", typename="SmartFlexVehicle", make=None):
    return {"id": dev_id, "deviceType": dtype, "__typename": typename, "make": make,
            "status": {"currentState": state}}


class TestPickChargingDeviceByCurrentState(unittest.TestCase):
    """Octopus deprecated `status { current }` (SmartFlexDeviceLifecycleStatus; removal on or
    after 2027-05-17) for `status { currentState }` (SmartFlexDeviceState). The charging device
    is chosen as it was under `current == "LIVE"`: an onboarded one wins, and onboarded does not
    mean plugged in — SMART_CONTROL_NOT_AVAILABLE (away or unplugged) is still the account's
    charger, as LIVE was."""

    # Every SmartFlexDeviceState value in the live schema (20 Nov 2026), split by whether the
    # device has finished onboarding — what LIVE said.
    ONBOARDED = ["SETUP_COMPLETE", "SMART_CONTROL_CAPABLE", "SMART_CONTROL_IN_PROGRESS",
                 "SMART_CONTROL_OFF", "SMART_CONTROL_NOT_AVAILABLE", "BOOSTING",
                 "LOST_CONNECTION", "PENDING_RETIREMENT"]
    NOT_ONBOARDED = ["AUTHENTICATION_PENDING", "AUTHENTICATION_FAILED", "AUTHENTICATION_COMPLETE",
                     "TEST_CHARGE_IN_PROGRESS", "TEST_CHARGE_FAILED", "TEST_CHARGE_NOT_AVAILABLE",
                     "RETIRED", None]

    def test_the_split_covers_the_schema_enum(self):
        self.assertEqual(kc._ONBOARDED_DEVICE_STATES, set(self.ONBOARDED))
        self.assertFalse(kc._ONBOARDED_DEVICE_STATES & set(self.NOT_ONBOARDED))

    def test_an_onboarded_charger_wins_over_one_still_onboarding_listed_first(self):
        # A second car being added: the new one is mid-test, the old one is the live charger.
        for new_state in self.NOT_ONBOARDED:
            for live_state in self.ONBOARDED:
                with self.subTest(new=new_state, live=live_state):
                    devices = [_dev("new-car", new_state), _dev("old-car", live_state)]
                    self.assertEqual(kc._pick_device_id(devices), "old-car")

    def test_an_unplugged_charger_is_still_the_live_one(self):
        # The soak's account shape: meter + charger. Unplugged is NOT_AVAILABLE, which is not
        # what the deprecated LIVE meant by "not live"; a retired charger listed first loses.
        devices = [_dev("m-1", "SMART_CONTROL_CAPABLE", "ELECTRICITY_METERS", "SmartFlexDevice"),
                   _dev("cp-old", "RETIRED", "CHARGE_POINTS", "SmartFlexChargePoint", "OHME"),
                   _dev("cp-1", "SMART_CONTROL_NOT_AVAILABLE", "CHARGE_POINTS",
                        "SmartFlexChargePoint", "MYENERGI")]
        self.assertEqual(kc._pick_device_id(devices), "cp-1")
        self.assertEqual(kc._pick_device_provider(devices), "MYENERGI")

    def test_the_deprecated_field_alone_no_longer_makes_a_device_live(self):
        # A response still carrying `current` (it is no longer selected) does not rank.
        devices = [_dev("a", "TEST_CHARGE_IN_PROGRESS"), _dev("b", "SETUP_COMPLETE")]
        devices[0]["status"]["current"] = "LIVE"
        self.assertEqual(kc._pick_device_id(devices), "b")

    def test_a_charger_beats_an_onboarded_meter_whatever_its_state(self):   # guard: passes before and after
        for state in self.NOT_ONBOARDED:
            with self.subTest(state=state):
                devices = [_dev("m-1", "SMART_CONTROL_CAPABLE", "ELECTRICITY_METERS",
                                "SmartFlexDevice"), _dev("cp-1", state)]
                self.assertEqual(kc._pick_device_id(devices), "cp-1")

    def test_a_meter_only_account_has_no_charging_device(self):   # guard: passes before and after
        devices = [_dev("m-1", "SMART_CONTROL_CAPABLE", "ELECTRICITY_METERS", "SmartFlexDevice")]
        self.assertIsNone(kc._pick_device_id(devices))

    def test_get_dispatches_selects_current_state_not_current(self):
        sent = []
        c = KrakenAPIClient("test-key", "A-0000ABC7")
        async def _fake(query, variables=None, *a, **k):
            sent.append((query, variables))
            if "flexPlannedDispatches" in query:
                return {"flexPlannedDispatches": []}
            return {"completedDispatches": [], "devices": [
                _dev("new-car", "AUTHENTICATION_COMPLETE"),
                _dev("cp-1", "SMART_CONTROL_IN_PROGRESS", "CHARGE_POINTS",
                     "SmartFlexChargePoint", "OHME")]}
        c._graphql = _fake
        c._deprecation_checked = True
        res = run(c.get_dispatches("A-0000ABC7"))
        import re
        devices_q = sent[0][0]
        self.assertIn("status { currentState }", devices_q)
        self.assertIsNone(re.search(r"\bcurrent\b", devices_q))
        self.assertEqual(sent[1][1], {"devId": "cp-1"})
        self.assertEqual(res["provider"], "OHME")
        self.assertEqual(len(sent), 2)        # no call added: devices + flexPlanned, as before


class TestGraphqlDeprecationSetCompleteness(unittest.TestCase):
    """Guard against the field sets that drive the weekly GraphQL-deprecation
    check (_EMT_GRAPHQL_FIELDS / _EMT_GRAPHQL_TYPED_FIELDS) silently drifting from
    the queries. Every output field EMT selects in a GraphQL query must be either
    registered for the deprecation check, explicitly ignored, or in the documented
    generic/connection allowlist below — so a new query field can never slip in
    unmonitored (which is exactly how the whole Measurements API went uncovered).
    """

    # Relay-connection + generic scalar fields deliberately NOT bare-name matched
    # (they'd false-positive against unrelated types). Tracked for type-scoped
    # matching via _EMT_GRAPHQL_TYPED_FIELDS — see ROADMAP.
    GENERIC_ALLOWLIST = {
        "edges", "node", "pageInfo", "hasNextPage", "endCursor",
        "value", "unit", "limit", "ttl",
    }

    @staticmethod
    def _str_of(node):
        import ast
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return (TestGraphqlDeprecationSetCompleteness._str_of(node.left) or "") + \
                   (TestGraphqlDeprecationSetCompleteness._str_of(node.right) or "")
        return None

    @classmethod
    def _query_strings(cls, src):
        import ast, re
        out = []
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Assign):
                s = cls._str_of(node.value)
                if s and re.search(r"\b(query|mutation)\b", s) and "{" in s:
                    out.append(s)
        return out

    @staticmethod
    def _fields_in_query(q):
        """Output-selection field names in a GraphQL query string. Drops balanced
        (...) argument groups (args + INPUT fields), $variables, @directives, the
        operation/fragment name, `... on Type` conditions, and __introspection."""
        import re
        buf, depth = [], 0
        for ch in q:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif depth == 0:
                buf.append(ch)
        body = "".join(buf)
        body = re.sub(r"\$[A-Za-z_]\w*", " ", body)
        body = re.sub(r"@[A-Za-z_]\w*", " ", body)
        fields, skip = set(), False
        for t in re.findall(r"[A-Za-z_]\w*", body):
            if t in ("query", "mutation", "fragment") or t == "on":
                skip = True
                continue
            if skip:
                skip = False
                continue
            if t in ("true", "false", "null") or t.startswith("__"):
                continue
            fields.add(t)
        return fields

    def test_every_selected_field_is_registered_or_allowlisted(self):
        import os
        src_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "kraken_api_client.py")
        src = open(src_path).read()
        covered = (set(kc._EMT_GRAPHQL_FIELDS)
                   | {f for _t, f in kc._EMT_GRAPHQL_TYPED_FIELDS}
                   | {f for _t, f in kc._DEPRECATION_IGNORE}
                   | self.GENERIC_ALLOWLIST)
        selected = set()
        for q in self._query_strings(src):
            if "__schema" in q:      # the introspection query is meta, not data
                continue
            selected |= self._fields_in_query(q)
        missing = sorted(selected - covered)
        self.assertEqual(
            missing, [],
            "GraphQL fields selected by a query but not registered for the "
            "deprecation check (add to _EMT_GRAPHQL_FIELDS / _EMT_GRAPHQL_TYPED_FIELDS, "
            f"or the test's GENERIC_ALLOWLIST): {missing}")


if __name__ == "__main__":
    unittest.main()