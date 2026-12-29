"""
The theme and the browser (29 Dec 2026, the user): Safari's Adaptive Dark Mode darkened the light theme, and not its
charts, because no page said which theme it was; and the Overview's canvases kept the old theme's colours after a
change of theme (the Solar card's forecast line stayed white in the light theme).

`only light` is what opts a page out; a plain `light` does not. Safari's mode cannot be switched on in a test, so these
read the styles.

Discriminating: each fails on the parent.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*p):
    with open(os.path.join(_ROOT, *p), encoding="utf-8") as f:
        return f.read()


class TheBrowserIsToldTheTheme(unittest.TestCase):

    def test_each_theme_says_which_it_is(self):
        base = _read("web", "templates", "base.html")
        self.assertRegex(base, r'\[data-theme="light"\] \{\s*color-scheme: only light;')
        self.assertRegex(base, r'\[data-theme="dark"\] \{\s*color-scheme: dark;')

    def test_a_plain_button_has_a_background_of_its_own(self):
        """The browser's dark grey left Settings' Archive and Clear history at under 2:1."""
        rule = re.search(r"^    \.btn \{([^}]*)\}", _read("web", "templates", "base.html"), re.M).group(1)
        self.assertIn("background: var(--bg);", rule)

    def test_no_page_says_a_plain_light_or_overrides_the_theme(self):
        """The PDF pages are white whatever the theme; a date picker follows the page's, not the device's."""
        charts, insights = _read("web", "templates", "charts.html"), _read("web", "templates", "insights.html")
        self.assertEqual(set(re.findall(r"color-scheme:\s*([a-z ]+);", charts)), {"only light"})
        self.assertEqual(len(re.findall(r"color-scheme:\s*only light;", charts)), 3)
        self.assertEqual(re.findall(r"color-scheme:\s*([a-z ]+);", insights), ["only light"])

    def test_the_sign_in_page_supports_both(self):
        self.assertIn(":root{color-scheme:light dark;", _read("web", "signin.py"))


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheOverviewRedraws(unittest.TestCase):

    def test_a_change_of_theme_redraws_every_chart(self):
        page = _read("web", "templates", "live_power.html")
        m = re.search(r"function _ovThemeRedraw\(\) \{.*?\n\}\nnew MutationObserver\(.*?\);\n", page, re.S)
        self.assertIsNotNone(m, "the Overview has no redraw on a change of theme")
        js = """
var drawn = [], cb, opts, document = {documentElement: {}};
function MutationObserver(f) { cb = f; this.observe = function(el, o) { opts = o; }; }
function _pvFcRender() { drawn.push('solar'); }
function _tdRenderAll() { drawn.push('cards'); }
function _agileDraw(ch) { drawn.push(ch); }
var _AGILE_CHS = ['import', 'export'];
""" + m.group(0) + "\ncb([]); console.log(opts.attributeFilter.join() + ' ' + drawn.join());"
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(js)
        try:
            r = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(f.name)
        self.assertEqual(r.stdout.strip(), "data-theme solar,cards,import,export", r.stderr)

    def test_it_is_on_every_overview(self):
        """Not inside the power history's block, which a home with no power sensor and no postcode does not have."""
        page = _read("web", "templates", "live_power.html")
        at = page.find("new MutationObserver(_ovThemeRedraw)")
        self.assertGreater(at, 0)
        depth = 0
        for tag in re.findall(r"\{%-?\s*(if|endif)\b", page[:at]):
            depth += 1 if tag == "if" else -1
        self.assertEqual(depth, 0)


if __name__ == "__main__":
    unittest.main()
