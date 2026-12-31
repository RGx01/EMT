"""
An Other era's icon (31 Dec 2026, the user: "Adding an era in the 'Other' category should allow for an emoji icon to
be added that would appear on charts").

`emoji` on an era of the kind Other: one emoji, checked by `home_eras.clean_one`, and `eraIcon` is what every chart,
list and picker draws. The other kinds keep their own icon. Without one, Other is a dot, as before.

Discriminating: every test fails on the parent tree but those labelled GUARD.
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
import home_eras as H                            # noqa: E402

PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
WINDOW, FAMILY = "\U0001fa9f", "\U0001f468\u200d\U0001f469\u200d\U0001f467\u200d\U0001f466"


def _era(**kw):
    e = {"label": "New windows", "kind": "other", "start": "2025-03-14"}
    e.update(kw)
    return e


def _fn(name):
    i = PAGE.index("function " + name + "(")
    line = PAGE[i:PAGE.index("\n", i)]
    if line.count("{") == line.count("}"):
        return line + "\n"
    return PAGE[i:PAGE.index("\n}\n", i) + 3]


def _kinds():
    i = PAGE.index("var ERA_KINDS = {")
    return PAGE[i:PAGE.index("\n};\n", i) + 4]


class TheRule(unittest.TestCase):

    def test_one_emoji_is_kept(self):
        for x in (WINDOW, "\U0001f321\ufe0f", "\U0001f469\U0001f3fd\u200d\U0001f4bb", FAMILY, "\U0001f1ec\U0001f1e7",
                  "3\ufe0f\u20e3", "\u2b50",
                  "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f"):
            self.assertEqual(H.clean_one(_era(emoji=" %s " % x)).get("emoji"), x)

    def test_anything_else_is_refused_with_why(self):
        for x in ("a", "12", "<b>", "\U0001f1ec", WINDOW * 2, WINDOW + " hi", "\u2022",
                  "\u200d".join(["\U0001f468"] * 9)):
            with self.assertRaises(H.EraError) as c:
                H.clean_one(_era(emoji=x))
            self.assertIn("one emoji", str(c.exception))

    def test_none_is_no_field(self):
        """GUARD: an era without one is kept as it was."""
        for x in (None, "", "  "):
            self.assertNotIn("emoji", H.clean_one(_era(emoji=x)))

    def test_another_kind_keeps_its_own(self):
        """GUARD: the parent drops it from every kind."""
        self.assertNotIn("emoji", H.clean_one(_era(kind="solar", emoji=WINDOW)))

    def test_those_offered_are_kept(self):
        line = re.search(r"var ERA_EMOJI = \[(.*?)\]", PAGE).group(1)
        offered = re.findall(r"'([^']+)'", line)
        self.assertGreater(len(offered), 5)
        for x in offered:
            self.assertEqual(H.clean_one(_era(emoji=x))["emoji"], x)


@unittest.skipUnless(shutil.which("node"), "node not available")
class ThePage(unittest.TestCase):

    def _run(self, js):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.js")
            with open(p, "w", encoding="utf-8") as f:
                f.write(_kinds() + _fn("eraIcon") + js)
            r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_icon(self):
        eras = [_era(emoji=WINDOW), _era(), _era(kind="solar", emoji=WINDOW), _era(kind="pool", emoji=WINDOW)]
        out = self._run("console.log(JSON.stringify(%s.map(eraIcon)));" % json.dumps(eras))
        self.assertEqual(out, [WINDOW, "\u2022", "\u2600\ufe0f", WINDOW])

    def test_span_and_compare_have_it(self):
        eras = [_era(id="a", emoji=WINDOW, end="2025-06-01")]
        js = _fn("barEraLabel") + _fn("barCmpInPlace") + _fn("barCmpChanges") + """
          var eras = %s, out;
          function barTariffSpans() { return []; }
          console.log(JSON.stringify({label: barEraLabel(eras[0]), place: barCmpInPlace(eras, [], '2025-04-01'),
            icons: barCmpChanges({from: '2025-01-01', to: '2026-01-01'}, eras, [], '2026-01-01').map(function (c) { return c.icon; })}));
        """ % json.dumps(eras)
        self.assertEqual(self._run(js), {"label": WINDOW + " New windows", "place": [WINDOW + " New windows"],
                                         "icons": [WINDOW, WINDOW]})

    def test_the_form_sends_it_for_other_only(self):
        js = _fn("erasSave") + """
          var _eras = [], sent = [], err = {};
          var document = {getElementById: function () { return err; }};
          function erasCancel() {}
          function _erasPost(list) { sent.push(list[0].emoji || null); return {catch: function () {}}; }
          ['other', 'solar'].forEach(function (kind) {
            var f = {dataset: {}};
            ['era_id', 'end', 'manufacturer', 'model', 'notes', 'site', 'kw', 'kwh'].forEach(function (n) { f[n] = {value: ''}; });
            f.kind = {value: kind}; f.label = {value: 'New windows'}; f.start = {value: '2025-03-14'}; f.emoji = {value: ' %s '};
            erasSave({preventDefault: function () {}, target: f});
          });
          console.log(JSON.stringify(sent));
        """ % WINDOW
        self.assertEqual(self._run(js), [WINDOW, None])

    def test_every_drawing_asks_for_it(self):
        """The bars' chip and its hover, the Lifetime line's chip, the spiral's, and the eras list."""
        self.assertEqual(len(re.findall(r"fillText\(eraIcon\(m\.e\)", PAGE)), 2)
        self.assertIn("head.textContent = eraIcon(era)", _fn("barEraShow"))
        self.assertIn("it.textContent = eraIcon(e);", PAGE)
        self.assertIn("_eraEsc(eraIcon(e))", _fn("erasRow"))


if __name__ == "__main__":
    unittest.main()
