"""
The tab's icon as a file too (14 Dec 2026, the user: EMT's logo goes from Safari's tab on Logs and Help, and
comes back on any other page, in a private window as well).

Every page has the same head: the icon only as a data URI. Safari is known to be unreliable with those
(WebKit bug 236616), so each page names the icon file as well (`/static/icon.png`, the add-on's own), as an
icon and as the apple-touch-icon Safari falls back on, through `url_for` so it carries the ingress prefix.

Discriminating: the tests fail on the parent (no file icon in the head), except the one marked GUARD.
"""
import os
import re
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

PAGES = ["/logs", "/help", "/help/charts", "/settings", "/data-management"]


class TheTabIcon(unittest.TestCase):

    def setUp(self):
        from tests.test_server import make_client
        self.client = make_client()

    def _head(self, path, **kw):
        r = self.client.get(path, **kw)
        self.assertEqual(r.status_code, 200, path)
        html = r.get_data(as_text=True)
        return html[:html.index("</head>")]

    def test_every_page_names_the_icon_file(self):
        for path in PAGES:
            head = self._head(path)
            self.assertIn('<link rel="icon" type="image/png" sizes="512x512" href="/static/icon.png">', head, path)
            self.assertIn('<link rel="apple-touch-icon" href="/static/icon.png">', head, path)

    def test_the_file_comes_after_the_data_uri(self):
        head = self._head("/logs")
        self.assertLess(head.index('href="data:image/png'), head.index('href="/static/icon.png"'))

    def test_under_ingress_the_file_carries_the_prefix(self):
        from tests.test_server import server
        head = self._head("/help", environ_base={"REMOTE_ADDR": server.SUPERVISOR_ADDR},
                          headers={"X-Ingress-Path": "/api/hassio_ingress/abc"})
        self.assertIn('href="/api/hassio_ingress/abc/static/icon.png"', head)
        self.assertEqual(len(re.findall(r'href="/static/icon.png"', head)), 0)

    def test_the_data_uri_stays(self):
        """GUARD: the parent has it too."""
        self.assertIn('<link rel="icon" type="image/png" href="data:image/png;base64,', self._head("/help"))


if __name__ == "__main__":
    unittest.main()
