"""
Four issues from one user (31 Dec 2026):

- **443: the logo flickers on every page change.** It was served "no-cache", so each page asked for it
  again before drawing it, and the menu moved down when it came. Its address now carries the version and
  the browser keeps it, and its size is reserved.
- **442: Add device offers no devices.** An ad blocker hid the buttons: EasyList hides `.ad-type` on
  every site. No class or id in a page may start "ad-".
- **441: a number runs into its arrows.**
- **440: the postcode's note runs on beside its box,** the supplier's note sits higher than the field
  beside it, and the timezone's note is in the next column.

Discriminating: every test fails on the parent, except those marked GUARD.
"""
import glob
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
_TPL = os.path.join(_ROOT, "web", "templates")


def _read(name):
    with open(os.path.join(_TPL, name), encoding="utf-8") as f:
        return f.read()


class TheLogo(unittest.TestCase):

    def setUp(self):
        from tests.test_server import make_client, server
        self.client, self.server = make_client(), server

    def _get(self, query):
        """The logo's answer, with a file standing in for the add-on's /app/logo.png."""
        real_exists, real_send = os.path.exists, self.server.send_file
        with tempfile.NamedTemporaryFile(suffix=".png") as png:
            png.write(b"\x89PNG")
            png.flush()
            with mock.patch("os.path.exists", lambda p: p == "/app/logo.png" or real_exists(p)), \
                    mock.patch.object(self.server, "send_file", lambda p, **kw: real_send(png.name, **kw)):
                r = self.client.get("/static/logo.png" + query)
                r.get_data()
                return r

    def test_the_browser_keeps_this_versions_logo(self):
        r = self._get("?v=" + self.server.APP_VERSION)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.cache_control.max_age, 31536000)
        self.assertTrue(r.cache_control.immutable)
        self.assertFalse(r.cache_control.no_cache)

    def test_an_address_without_this_version_is_not_kept(self):
        """GUARD: as before."""
        for query in ("", "?v=0.0.0"):
            r = self._get(query)
            self.assertEqual(r.status_code, 200)
            self.assertIsNone(r.cache_control.max_age)

    def test_each_page_asks_by_version_and_reserves_its_size(self):
        for path in ("/help", "/help/charts", "/settings"):
            html = self.client.get(path).get_data(as_text=True)
            img = re.search(r'<img class="logo"[^>]*>', html).group(0)
            self.assertIn('src="/static/logo.png?v=%s"' % self.server.APP_VERSION, img, path)
            self.assertIn('width="1563" height="625"', img, path)

    def test_the_size_is_the_files(self):
        """GUARD: a new logo of another shape must change the page too."""
        with open(os.path.join(_ROOT, "logo.png"), "rb") as f:
            head = f.read(24)
        self.assertEqual((int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")), (1563, 625))


class NothingAnAdBlockerHides(unittest.TestCase):

    def test_no_class_or_id_starts_ad(self):
        found = []
        for path in glob.glob(os.path.join(_TPL, "**", "*.html"), recursive=True):
            with open(path, encoding="utf-8") as f:
                for names in re.findall(r'\b(?:class|id)="([^"]*)"', f.read()):
                    found += [n for n in names.split() if re.match(r"(ad|ads|advert\w*)([-_]|$)", n)]
        self.assertEqual(found, [])


class TheFields(unittest.TestCase):

    def test_a_number_is_clear_of_its_arrows(self):
        self.assertRegex(_read("base.html"),
                         r"input\[type=number\]::-webkit-inner-spin-button \{ margin-left: \dpx; \}")

    def test_the_carbon_boxes_keep_their_width(self):
        """base.html's input[type=number] is as specific as input.setting-field, and comes first; it beat
        the bare class, which left the boxes too narrow for a number, a gap and the arrows."""
        self.assertIn("input.setting-field { width: 100px; }", _read("settings.html"))

    def test_the_carbon_boxes_start_in_line(self):
        """31 Dec 2026, the user: each box sat as far left as its unit was long."""
        self.assertRegex(_read("settings.html"), r"\.setting-input \{[^}]*flex-shrink:0; width:188px; \}")

    def test_a_fields_note_goes_under_it(self):
        self.assertRegex(_read("base.html"), r"\.form-group > small \{ display: block;")

    def test_the_timezones_note_is_in_its_own_field(self):
        page = _read("meter_config.html")
        tz = page[page.index("buildTzSelectForMeter(meterId, meta.timezone||'UTC') +"):]
        self.assertIn("<small", tz[:tz.index("</div>")])

    def test_the_suppliers_note_lines_up_with_the_site_name(self):
        self.assertIn('<div class="form-group"><label>Supplier</label><div', _read("meter_config.html"))


if __name__ == "__main__":
    unittest.main()
