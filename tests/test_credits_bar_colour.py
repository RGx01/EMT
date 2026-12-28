"""
The credits' colour in Bar colours (27 Dec 2026, the user: "the credits bar colour needs to be in settings bar
colours"): a row of its own where the account has credits, a colour and no rate line, kept in the store's meta
(`credits_style`), served with the credits and carried in the eras and colours file.

Discriminating: every test fails on the parent tree except the one marked GUARD.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
import customisations as cz                        # noqa: E402
import usage_view                                  # noqa: E402
from block_store import BlockStore                # noqa: E402

PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
CREDIT = {"id": "1", "posted_date": "2026-10-20", "created_at": "2026-10-20T10:00:00", "title": "Weekend Happy Hour",
          "reason_code": "WEEKEND_HAPPY_HOUR", "net_p": 60, "tax_p": 0, "gross_p": 60, "note": None, "is_reversed": 0,
          "billing_document_id": None, "fetched_at": "2026-12-01T00:00:00"}
TEAL = "#14b8a6"


def _store(credits=True):
    st = BlockStore(":memory:")
    c = st._conn
    c.execute("INSERT OR IGNORE INTO config_periods (id, effective_from, billing_day, block_minutes, timezone) "
              "VALUES (1,'2020-01-01T00:00:00',1,30,'UTC')")
    c.execute("INSERT INTO meters (config_period_id, meter_id, is_sub_meter) VALUES (1,'electricity_main',0)")
    pk = c.execute("SELECT id FROM meters").fetchone()[0]
    for ch in ("import", "export"):
        c.execute("INSERT INTO meter_channels (meter_id, channel, read_sensor) VALUES (?, ?, 'sensor.x')", (pk, ch))
    c.commit()
    if credits:
        st.upsert_account_credits([dict(CREDIT)])
    return st


class TheRoutes(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("server_credcol", os.path.join(_ROOT, "web", "server.py"))
        cls.srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.srv)

    def _use(self, st):
        import energy_charts
        self.st, cfg = st, st.config_from_db(1)
        self.addCleanup(st.close)
        for x in (mock.patch.object(self.srv, "load_config", lambda: cfg),
                  mock.patch.object(self.srv.store_access, "store", lambda: self.st),
                  mock.patch.object(self.srv, "_engine_write", lambda op: op(self.st)),
                  mock.patch.object(energy_charts, "has_had_ev", lambda s: False)):
            x.start()
            self.addCleanup(x.stop)
        return self.srv.app.test_client()

    def _row(self, c):
        return next((s for s in c.get("/api/chart-styles").get_json()["styles"] if s["key"] == "credits"), None)

    def _served(self):
        return usage_view._credits_meta(self.st, [("2026-10-01", "2026-11-01")], ZoneInfo("UTC"))["credits_color"]

    def test_a_row_with_a_colour_and_no_rate_line(self):
        self.assertEqual(self._row(self._use(_store())), {
            "key": "credits", "label": "Credits", "bar": TEAL, "def": TEAL, "line": False, "chosen": False})

    def test_no_row_without_credits(self):
        """GUARD."""
        self.assertIsNone(self._row(self._use(_store(credits=False))))

    def test_chosen_served_seen_by_the_poll_and_cleared(self):
        c = self._use(_store())
        was = self.srv._config_token(self.st)
        self.assertEqual(self._served(), TEAL)
        for clear in ("", 'red"><script>'):
            c.post("/api/chart-styles", json={"styles": [{"key": "credits", "bar_color": "#AB12CD", "rate_line": "solid"}]})
            self.assertEqual((self._row(c)["bar"], self._row(c)["chosen"], self._served()), ("#ab12cd", True, "#ab12cd"))
            self.assertNotEqual(self.srv._config_token(self.st), was)
            c.post("/api/chart-styles", json={"styles": [{"key": "credits", "bar_color": clear}]})
            self.assertEqual((self._row(c)["bar"], self._row(c)["chosen"], self._served()), (TEAL, False, TEAL))
        self.assertEqual(self.srv._config_token(self.st), was)

    def test_the_import_route_offers_it(self):
        c = self._use(_store())
        f = {"format": cz.FORMAT, "version": 1, "styles": [{"role": "credits", "label": "Credits", "bar_color": "#010203"}]}
        r = c.post("/api/customisations/import", json={"file": f, "apply": True}).get_json()
        self.assertEqual([s["to"] for s in r["styles"]], ["Credits"])
        self.assertEqual(self.st.get_meta("credits_style"), {"bar_color": "#010203"})


class TheFile(unittest.TestCase):

    def test_carried_from_one_to_another_and_skipped_where_there_are_none(self):
        src, tgt = _store(), _store()
        src.set_meta("credits_style", {"bar_color": "#ab12cd"})
        data = cz.collect(src, src.config_from_db(1), False)
        self.assertEqual(data["styles"][-1], {"role": "credits", "label": "Credits", "bar_color": "#ab12cd"})
        parsed, cfg = cz.parse(data), tgt.config_from_db(1)
        cz.apply(tgt, parsed, cz.plan(parsed, cz.targets(cfg, False, True)), 1)
        self.assertEqual(tgt.get_meta("credits_style"), {"bar_color": "#ab12cd"})
        self.assertEqual([s["label"] for s in cz.plan(parsed, cz.targets(cfg, False))["skipped"]], ["Credits"])


class ThePage(unittest.TestCase):

    def test_drawn_in_the_colour_served(self):
        i = PAGE.index("function _applyBarJson(")
        self.assertIn("BAR_CREDIT_COL = json.credits_color", PAGE[i:PAGE.index("\n}\n", i)])

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_its_row_has_no_rate_line_and_its_default_is_shown(self):
        def fn(n):
            i = re.search(r"^function " + n + r"\(", PAGE, re.M).start()
            return PAGE[i:PAGE.index("\n}\n", i) + 2]
        js = """var el = {}, document = {getElementById: function() { return el; }}; function _eraEsc(s) { return s; }
        var _colours = [{key: 'credits', label: 'Credits', bar: '#ab12cd', def: '#14b8a6', line: false, chosen: true},
                        {key: 'm', label: 'Pump', bar: '#111111', dashed: false, chosen: false}],
            _coloursPalette = [], _coloursMix = 0.3, _coloursEdit = {};
        """ + "\n".join(fn(n) for n in ("_colRate", "_colNow", "coloursRender", "_colShownSwitch", "coloursSet")) + """
        coloursSet('credits', 'bar', '');
        var rows = el.innerHTML.split('class="col-row"').slice(1);
        console.log(JSON.stringify(rows.map(function(r) {
          return [r.indexOf('Rate line') >= 0, r.indexOf('<i ') >= 0, r.indexOf('#14b8a6') >= 0]; })));"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stdout.strip(), "[[false,false,true],[true,true,false]]", r.stderr[-300:])


if __name__ == "__main__":
    unittest.main()
