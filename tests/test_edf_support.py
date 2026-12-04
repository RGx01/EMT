"""EDF, a second Kraken supplier (EDF support design, 3 Dec 2026;
docs/design/EMT-v5_edf_support_design.md).

EDF signs in with email and password, never an API key: its key is regenerated and cannot be read
back. The login's token goes on REST as `Authorization: JWT <token>`. A refused login is never
retried (§4), the password never reaches a reply or a log line (§5.4), and Octopus's API key path
is unchanged. Mocked HTTP, no network.
"""

import asyncio
import base64
import json
import logging
import os
import stat
import tempfile
import time
import unittest

import kraken_api_client as kc
from kraken_api_client import (
    KrakenAPIClient, KrakenAuthError, KrakenLoginRefusedError, KrakenRateLimitError,
)
import suppliers

EMAIL = "someone@example.com"
PASSWORD = "Pa55-w0rd-NEVER-SHOWN"
EDF = "https://api.edfgb-kraken.energy"


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def jwt(exp_in=3600):
    """A token whose payload carries an exp claim (unsigned: the client only reads exp)."""
    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return "%s.%s.sig" % (b64({"alg": "none"}), b64({"exp": int(time.time()) + exp_in}))


class Resp:
    def __init__(self, status=200, payload=None, text=""):
        self.status, self._payload, self._text = status, payload or {}, text

    async def json(self):
        return self._payload

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Session:
    """aiohttp.ClientSession stand-in: REST answers from `rest` (in order), GraphQL from `gql`
    (in order). Records every request with its credentials."""

    def __init__(self, rest=(), gql=()):
        self.rest, self.gql = list(rest), list(gql)
        self.gets, self.posts = [], []

    def get(self, url, params=None, **kw):
        self.gets.append((url, kw))
        return self.rest.pop(0) if self.rest else Resp(404)

    def post(self, url, json=None, headers=None, **kw):
        self.posts.append((url, json, headers))
        return self.gql.pop(0) if self.gql else Resp(200, {"errors": [{"message": "none queued"}]})

    async def close(self):
        pass


def token_ok(tok=None):
    return Resp(200, {"data": {"obtainKrakenToken": {"token": tok or jwt()}}})


def login_refused():
    return Resp(200, {"errors": [{"message": "Invalid data.",
                                  "extensions": {"errorCode": "KT-CT-1138"}}]})


def edf_client(session, **kw):
    c = KrakenAPIClient(None, "A-0000ABC7", email=EMAIL, password=PASSWORD, base_url=EDF, **kw)
    c._session, c._owns_session = session, False
    return c


class TestRegistry(unittest.TestCase):
    def test_edf_is_api_capable_and_signs_in_with_a_login(self):
        self.assertIn("edf", suppliers.API_CAPABLE)
        self.assertEqual(suppliers.auth("edf"), "login")
        self.assertEqual(suppliers.host("edf"), EDF)
        self.assertEqual(suppliers.auth("octopus"), "key")
        self.assertEqual(suppliers.host("octopus"), kc.DEFAULT_BASE_URL)

    def test_edf_named_as_a_word_only(self):
        self.assertEqual(suppliers.normalize("EDF"), "edf")
        self.assertEqual(suppliers.normalize("EDF Energy"), "edf")
        self.assertEqual(suppliers.normalize("needful power"), "not-listed")
        self.assertEqual(suppliers.normalize("Octopus Energy"), "octopus")
        self.assertEqual(suppliers.normalize(""), "")

    def test_the_engine_reads_suppliers_the_same_way(self):
        import engine
        for v in ("EDF", "needful power", "Octopus Energy", "British Gas", ""):
            self.assertEqual(engine.normalize_supplier(v), suppliers.normalize(v), v)
        self.assertTrue(engine.supplier_is_api_capable("EDF Energy"))

    def test_the_wizard_list_comes_from_the_registry(self):
        keys = [s["key"] for s in suppliers.wizard_list()]
        self.assertEqual(keys, ["octopus", "edf", "not-listed"])
        edf = next(s for s in suppliers.wizard_list() if s["key"] == "edf")
        self.assertTrue(edf["api"] and edf["login"])
        here = os.path.dirname(os.path.abspath(__file__))
        page = open(os.path.join(here, "..", "web", "templates", "meter_config.html")).read()
        self.assertIn("var WIZ_SUPPLIERS = {{ wiz_suppliers|tojson }} || [];", page)
        self.assertNotIn("{ key: 'octopus',    label: 'Octopus Energy', api: true  }", page)

    def test_a_host_names_its_supplier(self):
        self.assertEqual(suppliers.supplier_for_host(EDF + "/"), "edf")
        self.assertIsNone(suppliers.supplier_for_host("https://example.invalid"))


class TestClientLogin(unittest.TestCase):
    def test_needs_a_key_or_a_whole_login(self):
        with self.assertRaises(ValueError):
            KrakenAPIClient(None, email=EMAIL)
        self.assertTrue(KrakenAPIClient(None, email=EMAIL, password=PASSWORD).uses_login)
        self.assertFalse(KrakenAPIClient("k").uses_login)

    def test_graphql_follows_the_host(self):
        self.assertEqual(KrakenAPIClient("k").graphql_url, kc.DEFAULT_GRAPHQL_URL)
        self.assertEqual(KrakenAPIClient("k", base_url=EDF).graphql_url, EDF + "/v1/graphql/")

    def test_login_mutation_takes_email_and_password(self):
        s = Session(rest=[Resp(200, {"number": "A-0000ABC7"})], gql=[token_ok()])
        run(edf_client(s).get_account())
        url, body, _ = s.posts[0]
        self.assertEqual(url, EDF + "/v1/graphql/")
        self.assertEqual(body["variables"]["input"], {"email": EMAIL, "password": PASSWORD})

    def test_key_mode_mutation_unchanged(self):
        """GUARD: Octopus's API key path, unchanged by the login (passes before and after)."""
        s = Session(gql=[token_ok()])
        c = KrakenAPIClient("sk_test", "A-0000ABC7")
        c._session, c._owns_session = s, False
        run(c._get_gql_token())
        self.assertEqual(s.posts[0][1]["variables"]["input"], {"APIKey": "sk_test"})

    def test_rest_sends_the_login_token_not_basic_auth(self):
        tok = jwt()
        s = Session(rest=[Resp(200, {"number": "A-0000ABC7"})], gql=[token_ok(tok)])
        run(edf_client(s).get_account())
        url, kw = s.gets[0]
        self.assertTrue(url.startswith(EDF))
        self.assertEqual(kw.get("headers"), {"Authorization": "JWT " + tok})
        self.assertNotIn("auth", kw)

    def test_key_mode_rest_unchanged(self):
        """GUARD: Octopus's API key path, unchanged by the login (passes before and after)."""
        s = Session(rest=[Resp(200, {"number": "A-0000ABC7"})])
        c = KrakenAPIClient("sk_test", "A-0000ABC7")
        c._session, c._owns_session = s, False
        run(c.get_account())
        kw = s.gets[0][1]
        self.assertIn("auth", kw)
        self.assertNotIn("headers", kw)
        self.assertEqual(s.posts, [])                       # no login for REST in key mode

    def test_a_401_signs_in_once_more_and_retries_once(self):
        s = Session(rest=[Resp(401), Resp(200, {"number": "A-0000ABC7"})],
                    gql=[token_ok(), token_ok()])
        c = edf_client(s)
        self.assertEqual(run(c.get_account())["number"], "A-0000ABC7")
        self.assertEqual(len(s.posts), 2)                   # two logins
        self.assertEqual(len(s.gets), 2)                    # one retry
        self.assertFalse(c.auth_rejected)

    def test_a_second_401_is_a_refusal_and_stops_there(self):
        s = Session(rest=[Resp(401), Resp(401)], gql=[token_ok(), token_ok()])
        c = edf_client(s)
        with self.assertRaises(KrakenAuthError):
            run(c.get_account())
        self.assertTrue(c.auth_rejected)
        self.assertEqual(len(s.gets), 2)

    def test_a_refused_login_is_never_tried_again(self):
        s = Session(gql=[login_refused()])
        refused = []

        class Store:
            def load(self):
                return None

            def save(self, t):
                pass

            def refused(self):
                refused.append(True)

        c = edf_client(s, token_store=Store())
        with self.assertRaises(KrakenLoginRefusedError):
            run(c.get_account())
        self.assertTrue(c.login_refused and c.auth_rejected)
        self.assertEqual(refused, [True])
        n_posts, n_gets = len(s.posts), len(s.gets)
        for _ in range(3):
            with self.assertRaises(KrakenLoginRefusedError):
                run(c.get_account())
            with self.assertRaises(KrakenLoginRefusedError):
                run(c._graphql("query { viewer { id } }"))
        self.assertEqual((len(s.posts), len(s.gets)), (n_posts, n_gets))   # no network at all

    def test_a_rate_limit_on_the_login_is_not_a_refusal(self):
        s = Session(gql=[Resp(429, text="slow down")] * 10)
        c = edf_client(s)
        kc_retries = kc._GQL_MAX_RETRIES
        kc._GQL_MAX_RETRIES = 0
        try:
            with self.assertRaises(KrakenRateLimitError):
                run(c._get_gql_token())
        finally:
            kc._GQL_MAX_RETRIES = kc_retries
        self.assertFalse(c.login_refused)

    def test_connection_check_names_the_login(self):
        c = edf_client(Session(gql=[login_refused()]))
        r = run(c.test_connection())
        self.assertFalse(r["ok"])
        self.assertIn("email and password", r["detail"])
        self.assertNotIn(PASSWORD, json.dumps(r))

    def test_a_kept_token_spares_a_login(self):
        tok = jwt()
        saved = []

        class Store:
            def load(self):
                return tok

            def save(self, t):
                saved.append(t)

        s = Session(rest=[Resp(200, {"number": "A-0000ABC7"})])
        run(edf_client(s, token_store=Store()).get_account())
        self.assertEqual(s.posts, [])                       # no login: the kept token was good
        self.assertEqual(s.gets[0][1]["headers"]["Authorization"], "JWT " + tok)

    def test_an_expired_kept_token_is_replaced_and_kept(self):
        saved = []

        class Store:
            def load(self):
                return jwt(exp_in=-60)

            def save(self, t):
                saved.append(t)

        fresh = jwt()
        s = Session(rest=[Resp(200, {"number": "A-0000ABC7"})], gql=[token_ok(fresh)])
        run(edf_client(s, token_store=Store()).get_account())
        self.assertEqual(len(s.posts), 1)
        self.assertEqual(saved, [fresh])

    def test_the_password_never_reaches_the_log(self):
        s = Session(gql=[login_refused()])
        c = edf_client(s)
        with self.assertLogs("kraken_api_client", level=logging.DEBUG) as cap:
            logging.getLogger("kraken_api_client").debug("start")
            try:
                run(c.get_account())
            except KrakenLoginRefusedError as e:
                self.assertNotIn(PASSWORD, str(e))
        text = "\n".join(cap.output)
        self.assertIn("login refused", text)
        self.assertNotIn(PASSWORD, text)
        self.assertNotIn(EMAIL, text)


def token_refused(code="KT-CT-1124"):
    return Resp(200, {"errors": [{"message": "Signature of the JWT has expired.",
                                  "extensions": {"errorCode": code}}]})


VIEWER = "query { viewer { id } }"


def viewer_ok():
    return Resp(200, {"data": {"viewer": {"id": "1"}}})


class TestTokenMidRun(unittest.TestCase):
    """A token refused while EMT is reconciling (the user, 4 Dec: "if the token expires whilst emt
    is reconciling to edf what happens?")."""

    def test_graphql_signs_in_once_more_when_its_token_is_refused(self):
        s = Session(gql=[token_ok(), token_refused(), token_ok(), viewer_ok()])
        c = edf_client(s)
        self.assertEqual(run(c._graphql(VIEWER)), {"viewer": {"id": "1"}})
        logins = [p for p in s.posts if "obtainKrakenToken" in p[1]["query"]]
        self.assertEqual(len(logins), 2)
        self.assertFalse(c.login_refused or c.auth_rejected)

    def test_a_failed_auth_code_is_a_refused_token_too(self):
        s = Session(gql=[token_ok(), token_refused("KT-CT-1139"), token_ok(), viewer_ok()])
        self.assertEqual(run(edf_client(s)._graphql(VIEWER)), {"viewer": {"id": "1"}})

    def test_a_refused_fresh_login_is_a_refused_login(self):
        s = Session(gql=[token_ok(), token_refused(), login_refused()])
        c = edf_client(s)
        with self.assertRaises(KrakenLoginRefusedError):
            run(c._graphql(VIEWER))
        self.assertTrue(c.login_refused)

    def test_an_accepted_login_whose_request_is_still_refused_fails_that_call_only(self):
        s = Session(gql=[token_ok(), token_refused(), token_ok(), token_refused()])
        c = edf_client(s)
        with self.assertRaises(KrakenAuthError) as cm:
            run(c._graphql(VIEWER))
        self.assertNotIsInstance(cm.exception, KrakenLoginRefusedError)
        self.assertFalse(c.login_refused)
        self.assertEqual(len(s.posts), 4)                  # two logins, two tries: no more

    def test_unplanned_logins_are_spaced(self):
        s = Session(gql=[token_ok(), token_refused(), token_ok(), viewer_ok(), token_refused()])
        c = edf_client(s)
        run(c._graphql(VIEWER))
        with self.assertRaises(KrakenAuthError):
            run(c._graphql(VIEWER))                         # within the floor: no third login
        self.assertEqual(len(s.posts), 5)
        self.assertFalse(c.login_refused)

    def test_rest_unplanned_logins_are_spaced(self):
        s = Session(rest=[Resp(401), Resp(200, {"number": "A-0000ABC7"}), Resp(401)],
                    gql=[token_ok(), token_ok()])
        c = edf_client(s)
        run(c.get_account())
        with self.assertRaises(KrakenAuthError):
            run(c.get_account())
        self.assertEqual(len(s.posts), 2)                  # the second 401 signed in no more
        self.assertEqual(len(s.gets), 3)

    def test_key_mode_refused_token_is_an_auth_error(self):
        s = Session(gql=[token_ok(), token_refused()])
        c = KrakenAPIClient("sk_live_placeholder", "A-0000ABC7")
        c._session, c._owns_session = s, False
        with self.assertRaises(KrakenAuthError):
            run(c._graphql(VIEWER))
        self.assertEqual(len(s.posts), 2)                  # key mode: no second login

    def test_a_token_with_no_expiry_is_reused(self):
        s = Session(gql=[token_ok("opaque-token"), viewer_ok(), viewer_ok(), viewer_ok()])
        c = edf_client(s)
        for _ in range(3):
            run(c._graphql(VIEWER))
        logins = [p for p in s.posts if "obtainKrakenToken" in p[1]["query"]]
        self.assertEqual(len(logins), 1)


class TestEngineCredentials(unittest.TestCase):
    def setUp(self):
        import engine
        self.engine = engine
        self.dir = tempfile.mkdtemp()
        self.saved = (engine.KRAKEN_CREDS_PATH, engine.KRAKEN_TOKEN_PATH, engine.DATA_DIR,
                      engine._kraken_client)
        engine.KRAKEN_CREDS_PATH = os.path.join(self.dir, "kraken_credentials.json")
        engine.KRAKEN_TOKEN_PATH = os.path.join(self.dir, "kraken_login_token.json")
        engine.DATA_DIR = self.dir
        engine._kraken_client = None
        self._env = {k: os.environ.pop(k, None)
                     for k in ("KRAKEN_API_KEY", "KRAKEN_ACCOUNT_NUMBER", "KRAKEN_BASE_URL")}

    def tearDown(self):
        e = self.engine
        e.KRAKEN_CREDS_PATH, e.KRAKEN_TOKEN_PATH, e.DATA_DIR, e._kraken_client = self.saved
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v

    def test_a_login_is_stored_privately_and_read_back(self):
        e = self.engine
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD)
        mode = stat.S_IMODE(os.stat(e.KRAKEN_CREDS_PATH).st_mode)
        self.assertEqual(mode, 0o600)
        env = e._kraken_env()
        self.assertEqual((env["email"], env["password"], env["base_url"]), (EMAIL, PASSWORD, EDF))
        self.assertIsNone(env["api_key"])
        self.assertTrue(e.has_kraken_credentials())

    def test_an_email_without_a_password_is_not_a_login(self):
        e = self.engine
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, None)
        self.assertFalse(os.path.exists(e.KRAKEN_CREDS_PATH))
        self.assertFalse(e.has_kraken_credentials())

    def test_a_refusal_is_recorded_and_saving_clears_it(self):
        e = self.engine
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD)
        self.assertFalse(e.kraken_login_refused())
        e.mark_kraken_login_refused()
        self.assertTrue(e._kraken_env()["login_refused"])
        self.assertTrue(e.kraken_login_refused())
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD + "2")
        self.assertFalse(e.kraken_login_refused())

    def test_a_refused_login_is_not_tried_by_discovery(self):
        e = self.engine
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD)
        e.mark_kraken_login_refused()
        built = []
        real = kc.KrakenAPIClient
        kc.KrakenAPIClient = lambda *a, **k: built.append(k) or real(*a, **k)
        try:
            run(e._kraken_startup_discovery(force=True))
        finally:
            kc.KrakenAPIClient = real
        self.assertEqual(built, [])                         # no client, so no login

    def test_the_kept_token_belongs_to_its_login(self):
        e = self.engine
        store = e._KrakenTokenFile(EMAIL, EDF)
        tok = jwt()
        store.save(tok)
        self.assertEqual(store.load(), tok)
        self.assertIsNone(e._KrakenTokenFile("other@example.com", EDF).load())
        self.assertEqual(stat.S_IMODE(os.stat(e.KRAKEN_TOKEN_PATH).st_mode), 0o600)
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD)
        self.assertIsNone(store.load())                     # new credentials drop the old token

    def test_the_token_store_records_a_refusal(self):
        e = self.engine
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD)
        e._KrakenTokenFile(EMAIL, EDF).refused()
        self.assertTrue(e._kraken_env()["login_refused"])

    def test_disconnect_removes_both_files(self):
        e = self.engine
        e.save_kraken_credentials(None, "A-0000ABC7", EDF, EMAIL, PASSWORD)
        e._KrakenTokenFile(EMAIL, EDF).save(jwt())
        e.save_kraken_credentials(None, None)
        self.assertFalse(os.path.exists(e.KRAKEN_CREDS_PATH))
        self.assertFalse(os.path.exists(e.KRAKEN_TOKEN_PATH))

    def test_octopus_key_stored_as_before(self):
        """GUARD: Octopus's API key path, unchanged by the login (passes before and after)."""
        e = self.engine
        e.save_kraken_credentials("sk_test", "A-0000ABC7")
        with open(e.KRAKEN_CREDS_PATH) as f:
            d = json.load(f)
        self.assertEqual(d, {"api_key": "sk_test", "account_number": "A-0000ABC7",
                             "base_url": None})


class TestImportGate(unittest.TestCase):
    """The import spec's gate 3 admits any API-capable supplier and prompts for its credentials;
    EDF signs in with a login, so the restore page asks nothing and the user connects in Settings."""

    def test_an_edf_stamp_is_admitted(self):
        import sqlite3
        from v4import import gate
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO store_meta VALUES ('supplier', ?)", (json.dumps("edf"),))
        self.assertIsNone(gate.check_supplier(conn))
        conn.execute("UPDATE store_meta SET value = ? WHERE key = 'supplier'",
                     (json.dumps("british-gas"),))
        self.assertIsNotNone(gate.check_supplier(conn))


class TestBillReaderReport(unittest.TestCase):
    """A tester whose bills cannot be shared sends the reader's log line (design §5.7): it says
    which parts of the layout matched, by counts and yes/no — never a figure or an MPAN."""

    def test_the_log_line_says_what_matched_and_holds_no_figures(self):
        import bill_parser as bp
        mpan = "2600000000001"
        page = ("Electricity supply\nMPAN %s\nVAT 5%%\n"
                "Your energy charges 01 Jan 2026 - 31 Jan 2026\n123.45 kWh\n" % mpan)
        real = bp._read_pages
        bp._read_pages = lambda src: [page, "Tuesday 6 January 2026\n00:00 00:30 0.123 0.456 0.789 0.21"]
        try:
            with self.assertLogs("bill_parser", level=logging.INFO) as cap:
                bp.parse_bill(b"%PDF-fake", source_name="statement.pdf")
        finally:
            bp._read_pages = real
        line = next(l for l in cap.output if "bill reader:" in l)
        self.assertIn("2 page(s)", line)
        self.assertIn("half-hourly day page(s)", line)
        for leak in (mpan, "123.45", "0.123", "statement.pdf"):
            self.assertNotIn(leak, line)


if __name__ == "__main__":
    unittest.main()
