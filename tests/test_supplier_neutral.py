"""
What an account with another supplier sees (7 Dec 2026, the user: "what happens to octopus specific
tariff cards when supplier is not octopus?").

- **Agile in your region.** Octopus publishes Agile's prices to anyone (checked without signing in,
  7 Dec), and the card (BL-103) is for every account. An EDF account's client signs in to EDF's host,
  which has no Agile, so the card stayed empty and EMT asked EDF for Octopus's products up to eight
  times a day. Now the prices come from Octopus's host with no credentials, and the card says
  "Octopus Agile".
- **The Home Mini** is Octopus's device: another supplier's account is not asked for one.
- **The supplier's name** where the page means "your supplier" (`supplier_short`, `EMT.supplierShort`):
  the settle pill, the banners, the heatmap, Data Management, Settings. Octopus-only features keep
  Octopus's name (the Mini, the 6-hour cap, Agile's rounding).

Discriminating: every test fails on the parent except those marked GUARD (an Octopus account's own
client and Mini, as before).
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import engine                                     # noqa: E402
import suppliers                                  # noqa: E402
import kraken_api_client as kc                    # noqa: E402
from block_store import BlockStore                # noqa: E402

PRODUCTS = [{"code": "AGILE-24-10-01", "direction": "IMPORT", "brand": "OCTOPUS_ENERGY",
             "available_to": None, "is_business": False, "is_prepay": False},
            {"code": "AGILE-OUTGOING-19-05-13", "direction": "EXPORT", "brand": "OCTOPUS_ENERGY",
             "available_to": None, "is_business": False, "is_prepay": False}]


class _Client:
    """An account's client, or the public one: records what it was asked."""
    made = []

    def __init__(self, base_url=suppliers.OCTOPUS_HOST, public=False):
        self.base_url, self.public = base_url, public
        self.products_asked, self.rates_asked, self.devices_asked, self.closed = 0, [], 0, False
        _Client.made.append(self)

    async def get_products(self):
        self.products_asked += 1
        return PRODUCTS

    async def get_unit_rates(self, product, tariff, period_from=None, period_to=None):
        self.rates_asked.append(tariff)
        t = datetime.fromisoformat(period_from[:19])
        out = []
        while t.isoformat() + "Z" < period_to:
            out.append({"valid_from": t.isoformat() + "Z", "value_inc_vat": 15.0})
            t += timedelta(minutes=30)
        return out

    async def get_device_id(self, account=None):
        self.devices_asked += 1
        return "DEVICE-1"

    async def close(self):
        self.closed = True


def _public_factory(*a, **k):
    return _Client(base_url=k.get("base_url"), public=k.get("public", False))


class TheAgileFetch(unittest.TestCase):

    def setUp(self):
        _Client.made = []
        self.st = BlockStore(":memory:")
        self.st._conn.execute("INSERT OR IGNORE INTO config_periods (id, effective_from, billing_day, "
                              "block_minutes, timezone) VALUES (1,'2020-01-01T00:00:00',1,30,'Europe/London')")
        self.st._conn.commit()
        self.disc = {"import": {"tariff_code": "E-1R-EDF_EV_FIX_GOELEC_18M_HH-N"},
                     "export": {"tariff_code": "E-1R-EDF_EXPORT_SEG_12M_V2-N"}}
        self.p = [mock.patch.object(engine, "_store", self.st),
                  mock.patch.object(engine, "_reader", lambda: self.st),
                  mock.patch.object(engine, "_kraken_discovery", self.disc),
                  mock.patch.object(kc, "KrakenAPIClient", _public_factory)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.st.close()

    def test_an_edf_account_asks_octopus_publicly_not_edf(self):
        edf = _Client(base_url=suppliers.EDF_HOST)
        with mock.patch.object(engine, "_kraken_client", edf):
            rec = asyncio.run(engine._fetch_agile_public())
        self.assertEqual(edf.products_asked, 0)
        self.assertEqual(edf.rates_asked, [])
        pub = [c for c in _Client.made if c.public]
        self.assertEqual(len(pub), 1)
        self.assertEqual(pub[0].base_url, suppliers.OCTOPUS_HOST)
        self.assertEqual(pub[0].products_asked, 1)
        self.assertIn("E-1R-AGILE-24-10-01-N", pub[0].rates_asked)
        self.assertTrue(pub[0].closed)                       # its own session, closed after
        self.assertGreater(len(rec["import"]["prices"]), 0)

    def test_GUARD_an_octopus_account_uses_its_own_client(self):
        octo = _Client(base_url=suppliers.OCTOPUS_HOST)
        with mock.patch.object(engine, "_kraken_client", octo):
            asyncio.run(engine._fetch_agile_public())
        self.assertEqual(octo.products_asked, 1)
        self.assertFalse(any(c.public for c in _Client.made))


class ThePublicClient(unittest.TestCase):

    def test_rest_carries_no_credentials(self):
        c = kc.KrakenAPIClient(public=True, base_url=suppliers.OCTOPUS_HOST)
        self.assertEqual(asyncio.run(c._rest_request_kwargs()), {})

    def test_graphql_is_refused(self):
        c = kc.KrakenAPIClient(public=True, base_url=suppliers.OCTOPUS_HOST)
        with self.assertRaises(kc.KrakenAuthError):
            asyncio.run(c._get_gql_token())

    def test_GUARD_no_credentials_and_not_public_is_still_refused(self):
        with self.assertRaises(ValueError):
            kc.KrakenAPIClient()


class TheMini(unittest.TestCase):

    def _setup(self, client):
        with mock.patch.object(engine, "_kraken_client", client), \
             mock.patch.object(engine, "_kraken_mini_reader", None), \
             mock.patch.object(engine, "_has_local_import_sensor", lambda: False), \
             mock.patch.object(engine, "mode_uses_api", lambda *a: True):
            asyncio.run(engine._maybe_setup_mini())
            return engine._kraken_mini_reader

    def test_an_edf_account_is_not_asked_for_a_mini(self):
        edf = _Client(base_url=suppliers.EDF_HOST)
        self.assertIsNone(self._setup(edf))
        self.assertEqual(edf.devices_asked, 0)

    def test_GUARD_an_octopus_account_is(self):
        octo = _Client(base_url=suppliers.OCTOPUS_HOST)
        self._setup(octo)
        self.assertEqual(octo.devices_asked, 1)


def _page(name):
    return open(os.path.join(_ROOT, "web", "templates", name), encoding="utf-8").read()


class ThePages(unittest.TestCase):

    def test_every_page_knows_the_supplier(self):
        base = _page("base.html")
        self.assertIn("EMT.supplierShort = {{ supplier_short|tojson }}", base)
        self.assertIn("EMT.supplierKey = {{ supplier_key|tojson }}", base)

    def test_the_pill_and_banners_name_it(self):
        self.assertIn("'\\u23f3 Asking ' + EMT.supplierShort + '\\u2026'", _page("_settle_pill.html"))
        self.assertNotIn("<strong>Asking Octopus for your bills", _page("base.html"))

    def test_the_heatmap_names_it(self):
        hm = _page("heatmap_module.html")
        self.assertIn("var SUP = (window.EMT && EMT.supplierShort) || 'Octopus';", hm)
        self.assertIn("no_agreement: 'not on an ' + SUP + ' agreement", hm)
        self.assertNotIn("Re-fetch from Octopus", hm)

    def test_another_suppliers_agile_card_says_octopus(self):
        self.assertIn("EMT.supplierKey !== 'octopus' ? '⚡ Octopus Agile '", _page("live_power.html"))

    def test_disconnect_names_it_and_no_key(self):
        mc = _page("meter_config.html")
        self.assertIn("Disconnect {{ supplier_short }} &amp; clear credentials?", mc)
        self.assertNotIn("re-entering your API key reconnects", mc)

    def test_no_api_no_promised_split(self):
        self.assertIn("With no supplier API there is no supplier\\u2019s split", _page("charts.html"))

    def test_GUARD_octopus_only_features_keep_octopus(self):
        lp = _page("live_power.html")
        self.assertIn("<strong>Octopus Mini</strong>", lp)
        self.assertIn("as Octopus bills Agile", lp)


class TheName(unittest.TestCase):
    """The server's supplier for the page."""

    def setUp(self):
        sys.path.insert(0, os.path.join(_ROOT, "web"))

    def _for(self, env, stamped=None):
        import web.server as srv                                  # noqa: F401
        st = mock.Mock()
        st.get_meta = lambda k: stamped
        with mock.patch.object(engine, "_kraken_env", lambda: env), \
             mock.patch.object(engine, "_store", st):
            return srv._supplier_for_page()

    def test_edf(self):
        out = self._for({"email": "a@example.com", "password": "x", "base_url": suppliers.EDF_HOST})
        self.assertEqual(out, {"supplier_key": "edf", "supplier_name": "EDF", "supplier_short": "EDF"})

    def test_octopus_drops_energy_in_running_text(self):
        out = self._for({"api_key": "k", "base_url": None}, stamped="Octopus Energy")
        self.assertEqual(out["supplier_short"], "Octopus")
        self.assertEqual(out["supplier_name"], "Octopus Energy")

    def test_no_api_is_your_supplier(self):
        out = self._for({})
        self.assertEqual(out, {"supplier_key": None, "supplier_name": "your supplier",
                               "supplier_short": "your supplier"})


if __name__ == "__main__":
    unittest.main()
