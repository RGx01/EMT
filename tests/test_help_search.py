"""
A search on the help (14 Dec 2026, the user: "can we add a search to the help?").

`/api/help/index` lists each help page's cards, and the subheadings inside them, as plain text
(`help_search.entries`); the box above the help's side list finds the parts holding every word you type,
at the start of a word, and a result opens its page at that part with the words marked. A part with no
id in the markup gets one from its title, on the page (`helpSlug`) and in the index (`help_search.slug`)
alike, so a result never lands at the top of the page.

Discriminating: every test fails on the parent (no index, no help_search, no search box or script).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
_HELP_DIR = os.path.join(_ROOT, "web", "templates", "help")
BASE = open(os.path.join(_ROOT, "web", "templates", "help_base.html"), encoding="utf-8").read()


def _fn(name):
    i = BASE.find("function %s(" % name)
    return "" if i < 0 else BASE[i:BASE.index("\n}\n", i) + 2]


class TheIndex(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from tests.test_server import make_client, server
        cls.server = server
        r = make_client().get("/api/help/index")
        assert r.status_code == 200, r.status_code
        cls.entries = r.get_json()["entries"]

    def test_every_help_page_is_in_it(self):
        self.assertEqual(sorted({e["page"] for e in self.entries}), sorted(s for s, _ in self.server.HELP_PAGES))
        labels = dict(self.server.HELP_PAGES)
        for e in self.entries:
            self.assertEqual(e["label"], labels[e["page"]])

    def test_every_card_is_in_it_under_its_page(self):
        for slug, _ in self.server.HELP_PAGES:
            src = open(os.path.join(_HELP_DIR, slug.replace("-", "_") + ".html"), encoding="utf-8").read()
            titles = [re.sub(r"\s+", " ", t.replace("&amp;", "&")).strip()
                      for t in re.findall(r'card-title">([^<]*)<', src)]
            self.assertTrue(titles, slug)
            got = {e["title"] for e in self.entries if e["page"] == slug}
            self.assertEqual(set(titles), got, slug)

    def test_a_subheading_is_a_part_of_its_own(self):
        adding = [e for e in self.entries if e["page"] == "charts" and e["sub"] == "Adding an era"]
        self.assertEqual(len(adding), 1)
        self.assertEqual(adding[0]["title"], "🏡 Eras and chapters")
        self.assertEqual(adding[0]["anchor"], "eras-and-chapters--adding-an-era")
        self.assertIn("+ Add an era", adding[0]["text"])
        self.assertNotIn("Split at", adding[0]["text"])          # the Chapters part's, after the next h3

    def test_the_markups_own_ids_are_kept(self):
        anchors = {(e["page"], e["anchor"]) for e in self.entries}
        for want in [("charts", "eras-and-chapters"), ("data-management", "csv-cost"), ("data-management", "fixing"),
                     ("how-emt-counts", "kept-and-billed"), ("settings", "device-sensors"),
                     ("settings", "fixing-a-sensor")]:
            self.assertIn(want, anchors)

    def test_a_card_without_an_id_gets_one_from_its_title(self):
        anchors = {(e["page"], e["anchor"]) for e in self.entries}
        self.assertIn(("charts", "h-bar-colours"), anchors)
        self.assertIn(("data-management", "h-backup-restore"), anchors)          # "🗄️ Backup &amp; restore"
        self.assertIn(("charts", "h-usage-stats--compare"), anchors)

    def test_anchors_are_unique_on_a_page(self):
        seen = [(e["page"], e["anchor"]) for e in self.entries]
        self.assertEqual(len(seen), len(set(seen)))


class Entries(unittest.TestCase):

    def test_list_items_do_not_run_together_and_styles_are_left_out(self):
        import help_search
        got = help_search.entries('<div class="card help-section"><div class="card-title">T</div>'
                                  '<style>.x{}</style><ul><li>one</li><li>two</li></ul>'
                                  '<p>a &amp; <strong>b</strong>.</p></div><p>outside</p>')
        self.assertEqual(got, [{"title": "T", "sub": None, "anchor": "h-t", "text": "one two a & b."}])

    def test_slug(self):
        import help_search
        self.assertEqual(help_search.slug("🗄️ Backup & restore"), "backup-restore")
        self.assertEqual(help_search.slug("🧩 EMT's charts in a dashboard"), "emt-s-charts-in-a-dashboard")


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheSearch(unittest.TestCase):

    def _js(self, code):
        src = "\n".join(_fn(n) for n in ("helpSlug", "helpNorm", "helpAt", "helpTerms", "helpSearch", "helpEsc",
                                         "helpMark", "helpSnippet", "helpLink", "helpResultsHtml"))
        src = "var HELP_URLS = {charts: '/help/charts', settings: '/help/settings'};\n" + src + "\n" + code
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(src)
        try:
            r = subprocess.run(["node", fh.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(fh.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    ENTRIES = [
        {"page": "settings", "label": "Settings", "title": "🔋 Devices", "sub": None, "anchor": "h-devices",
         "text": "A battery reports its grid import. The operator generates nothing."},
        {"page": "charts", "label": "Charts", "title": "🏡 Eras and chapters", "sub": "Adding an era",
         "anchor": "eras-and-chapters--adding-an-era", "text": "Click + Add an era for the battery <here>."},
        {"page": "charts", "label": "Charts", "title": "🎨 Bar colours", "sub": None, "anchor": "h-bar-colours",
         "text": "Each meter's colour."},
    ]

    def _found(self, q):
        return self._js("console.log(JSON.stringify(helpSearch(%s, %s).map(function(e) { return e.anchor; })));"
                        % (json.dumps(self.ENTRIES), json.dumps(q)))

    def test_every_word_must_be_there(self):
        self.assertEqual(self._found("battery era"), ["eras-and-chapters--adding-an-era"])

    def test_a_word_is_found_at_its_start_only(self):
        self.assertEqual(self._found("era"), ["eras-and-chapters--adding-an-era"])      # not "operator", "generates"
        self.assertEqual(self._found("colo"), ["h-bar-colours"])

    def test_a_heading_comes_first(self):
        self.assertEqual(self._found("devices battery")[0], "h-devices")
        self.assertEqual(self._found("adding")[0], "eras-and-chapters--adding-an-era")

    def test_curly_and_straight_apostrophes_match(self):
        self.assertEqual(self._found("meter’s"), ["h-bar-colours"])

    def test_nothing_typed_finds_nothing(self):
        self.assertEqual(self._found("   "), [])

    def test_the_results_link_to_the_part_and_escape_the_text(self):
        html = self._js("console.log(JSON.stringify(helpResultsHtml(%s, 'battery era')));" % json.dumps(self.ENTRIES))
        self.assertIn('href="/help/charts?q=battery%20era#eras-and-chapters--adding-an-era"', html)
        self.assertIn("&lt;here&gt;", html)
        self.assertNotIn("<here>", html)
        self.assertIn("<mark>battery</mark>", html)
        self.assertIn("1 part of the help", html)

    def test_no_match_says_so(self):
        html = self._js("console.log(JSON.stringify(helpResultsHtml(%s, 'zebra')));" % json.dumps(self.ENTRIES))
        self.assertIn("Nothing in the help matches", html)

    def test_the_page_and_the_index_make_the_same_anchor(self):
        import help_search
        titles = ["🗄️ Backup &amp; restore".replace("&amp;", "&"), "🧩 EMT's charts in a dashboard",
                  "A costed half-hour turning red after a re-fetch", "↕ Arranging the page", "⬇ PDF"]
        got = self._js("console.log(JSON.stringify(%s.map(helpSlug)));" % json.dumps(titles))
        self.assertEqual(got, [help_search.slug(t) for t in titles])


class ThePage(unittest.TestCase):

    def test_every_help_page_has_the_box(self):
        from tests.test_server import make_client, server
        c = make_client()
        for path in ["/help"] + ["/help/" + s for s, _ in server.HELP_PAGES]:
            html = c.get(path).get_data(as_text=True)
            self.assertIn('id="help-q"', html, path)
            self.assertIn('"charts": "/help/charts"', html, path)        # HELP_URLS, through url_for


if __name__ == "__main__":
    unittest.main()
