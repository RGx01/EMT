"""
An expanded Overview card keeps up with its card (11 Dec 2026, the user: "when the battery card is expanded the view no
longer updates").

The expanded view is a copy of the card with its ids taken off, and the poll writes by id: the gauges, a battery's
level, Carbon Intensity and the Agile cards' prices stayed as they were when the view was opened. Whatever redraws a
card now copies it across (`_expandSync`), and Smart Charging's list is drawn again when its sessions arrive.

Also driven by hand in a browser on a copy of a real database with changing readings: the meter, the car, the battery
and Carbon Intensity (its bars at the view's own height).

Discriminating: every test fails on the parent.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(_ROOT, "web", "templates", "live_power.html"), encoding="utf-8").read()


def _fn(name):
    i = PAGE.index("function %s(" % name)
    return PAGE[i:PAGE.index("\n}\n", i) + 2]


# As much of a DOM as _expandMirror and _expandClone use
_DOM = """
function E(name, attrs, kids){
  var e = {nodeType: 1, nodeName: name, at: Object.assign({}, attrs), childNodes: kids || []};
  Object.defineProperty(e, 'attributes', {get: function(){ return Object.keys(e.at).map(function(k){ return {name: k, value: e.at[k]}; }); }});
  e.getAttribute = function(k){ return k in e.at ? e.at[k] : null; };
  e.hasAttribute = function(k){ return k in e.at; };
  e.setAttribute = function(k, v){ e.at[k] = v; };
  e.removeAttribute = function(k){ delete e.at[k]; };
  e.appendChild = function(n){ e.childNodes.push(n); };
  e.removeChild = function(n){ e.childNodes.splice(e.childNodes.indexOf(n), 1); };
  e.cloneNode = function(){ return E(name, e.at, e.childNodes.map(function(n){ return n.cloneNode(true); })); };
  e.querySelectorAll = function(){ var o = []; (function w(x){ x.childNodes.forEach(function(n){
    if (n.nodeType === 1) { if ('id' in n.at) o.push(n); w(n); } }); })(e); return o; };
  return e;
}
function T(v){ return {nodeType: 3, nodeName: '#text', nodeValue: v, cloneNode: function(){ return T(v); }}; }
function S(n){ return n.nodeType === 3 ? n.nodeValue : [n.nodeName, n.at, n.childNodes.map(S)]; }
"""


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheMirror(unittest.TestCase):

    def _js(self, code):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + _fn("_expandClone") + "\n" + _fn("_expandMirror") + "\n" + code)
        try:
            r = subprocess.run(["node", fh.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(fh.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_new_reading_reaches_the_copy_in_the_same_elements(self):
        got = self._js("""
            var card = E('div', {}, [E('div', {id: 'batt-fill-b', style: 'height:40%'}), E('div', {id: 'batt-pct-b'}, [T('40%')])]);
            var view = _expandClone(card), bar = view.childNodes[0];
            card.childNodes[0].at.style = 'height:41%'; card.childNodes[1].childNodes[0].nodeValue = '41%';
            _expandMirror(card, view);
            console.log(JSON.stringify({view: S(view), same: view.childNodes[0] === bar}));""")
        self.assertEqual(got["view"], ["div", {}, [["div", {"style": "height:41%"}, []], ["div", {}, ["41%"]]]])
        self.assertTrue(got["same"])     # the same bar, so it glides to its new level

    def test_an_attribute_taken_off_the_card_comes_off_the_copy_and_an_id_is_never_given(self):
        got = self._js("""
            var card = E('div', {id: 'x', title: 't'}), view = E('div', {id: 'view', title: 'old', hidden: ''});
            _expandMirror(card, view); console.log(JSON.stringify(S(view)));""")
        self.assertEqual(got, ["div", {"id": "view", "title": "t"}, []])

    def test_a_card_built_differently_is_copied_again_without_ids(self):
        got = self._js("""
            var card = E('div', {}, [E('div', {id: 'a'}), E('svg', {}, [E('path', {id: 'p'})])]), view = E('div', {}, [T('—')]);
            _expandMirror(card, view); console.log(JSON.stringify(S(view)));""")
        self.assertEqual(got, ["div", {}, [["div", {}, []], ["svg", {}, [["path", {}, []]]]]])


class ThePage(unittest.TestCase):

    def test_whatever_redraws_a_card_copies_it_across(self):
        for fn in ("updatePower", "processCarbonData", "_agileRender", "_phLoad"):
            with self.subTest(fn):
                self.assertIn("_expandSync();", _fn(fn))

    def test_smart_charging_expanded_is_drawn_again(self):
        body = _fn("loadChargeSessions")
        self.assertIn("classList.contains('active')) _renderChargeModalBody();", body)
        self.assertLess(body.index("_takeCharges(d);"), body.index("_renderChargeModalBody();"))

    def test_each_expanded_view_names_its_card_and_forgets_it_closed(self):
        self.assertIn("_expandSel = '#' + cardId;", _fn("_expandCard"))
        self.assertIn("_expandSel = '[data-ov-card=\"'", _fn("_expandPower"))
        self.assertIn("_expandSel = null;", _fn("_collapseAll"))


if __name__ == "__main__":
    unittest.main()
