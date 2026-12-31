"""
Favourite charts (29 Dec 2026, the user: "return to the chart with all its settings ... from the charts menu", stored
"in the db ... exportable/importable via JSON ... order-able in a UI", and not a list per user).

`favourites.py` keeps the list; the page decides what of a view a favourite holds (`barFavState`), what it opens with
(`barFavOpenState`) and whether the chart on screen is one (`barFavOnScreen`), run here in node.

Discriminating: every test fails on the parent tree, where none of it existed.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
from block_store import BlockStore                # noqa: E402

PAGE = open(os.path.join(_ROOT, "web", "templates", "charts.html"), encoding="utf-8").read()
BASE = open(os.path.join(_ROOT, "web", "templates", "base.html"), encoding="utf-8").read()


def _fav(name="Devices", when="today", **state):
    return {"name": name, "when": when, "state": dict({"show": "devices", "period": "hh"}, **state)}


class TheList(unittest.TestCase):

    def setUp(self):
        import favourites
        self.f, self.st = favourites, BlockStore(":memory:")

    def _save(self, *a, **k):
        return self.f.change(self.st, {"op": "save", "favourite": _fav(*a, **k)})["id"]

    def _names(self):
        return [f["name"] for f in self.f.load(self.st)]

    def test_added_at_the_end_and_changed_in_place(self):
        a, b = self._save("A"), self._save("B")
        out = self.f.change(self.st, {"op": "save", "favourite": dict(_fav("A2", metric="cost"), id=a)})
        self.assertEqual(out["id"], a)
        self.assertEqual(self._names(), ["A2", "B"])
        self.assertEqual(self.f.load(self.st)[0]["state"]["metric"], "cost")
        self.assertNotEqual(a, b)

    def test_an_order_from_a_page_that_had_not_seen_one_loses_nothing(self):
        a, b = self._save("A"), self._save("B")
        self._save("C")                                   # added in another browser since
        self.f.change(self.st, {"op": "order", "ids": [b, a, "ffffffffffff"]})
        self.assertEqual(self._names(), ["B", "A", "C"])
        self.f.change(self.st, {"op": "delete", "id": a})
        self.assertEqual(self._names(), ["B", "C"])

    def test_a_file_adds_what_is_not_here(self):
        self._save("A")
        self._save("B", when="fixed", hhDate="2026-06-01")
        file = json.loads(json.dumps(self.f.to_file(self.f.load(self.st))))
        self.assertNotIn("id", file["favourites"][0])
        self.assertEqual(self.f.change(self.st, {"op": "import", "file": file})["added"], 0)
        other = BlockStore(":memory:")
        self.f.change(other, {"op": "save", "favourite": _fav("Mine", metric="kwh")})
        self.assertEqual(self.f.change(other, {"op": "import", "file": file})["added"], 2)
        self.assertEqual([f["name"] for f in self.f.load(other)], ["Mine", "A", "B"])

    def test_what_is_refused_changes_nothing(self):
        self._save("A")
        bad = [{"op": "save", "favourite": _fav("  ")}, {"op": "save", "favourite": {"name": "x"}},
               {"op": "save", "favourite": _fav(x="<img src=x>")}, {"op": "save", "favourite": _fav(x="' onclick='")},
               {"op": "save", "favourite": _fav(x=["y" * 100] * 90)}, {"op": "import", "file": {"eras": []}},
               {"op": "import", "file": None}, {"op": "nope"}, {},
               {"op": "import", "file": {"emt_favourites": 1, "favourites": [_fav(str(i), n=i) for i in range(self.f.MAX)]}}]
        for b in bad:
            with self.assertRaises(self.f.FavouriteError, msg=str(b)[:80]):
                self.f.change(self.st, b)
        self.assertEqual(self._names(), ["A"])

    def test_ids_are_made_here_and_a_date_choice_not_known_is_fixed(self):
        i = self.f.change(self.st, {"op": "save", "favourite": dict(_fav(when="someday"), id="');x('")})["id"]
        self.assertRegex(i, r"^[0-9a-f]{12}$")
        self.assertEqual(self.f.load(self.st)[0]["when"], "fixed")


class ThePage(unittest.TestCase):

    def test_the_menu_and_its_links(self):
        self.assertIn("url_for('charts_page', fav=f.id)", BASE)
        for t in ("daily", "heatmap", "bar"):
            self.assertIn("url_for('charts_page', tab='%s')" % t, BASE)
        self.assertIn(".sidebar nav a:not([data-sub])", BASE)      # the last page kept is Charts, not a favourite's address

    def test_the_menu_can_be_widened_and_scrolls(self):
        """The user, with nine favourites: "can we make the side panel width flexible?". The names were cut short, and
        the list ran off the bottom."""
        self.assertLess(BASE.index("localStorage.getItem('emt_nav_w')"), BASE.index("<body"))     # no jump as a page opens
        self.assertEqual(BASE.count("min(var(--nav-w), 50vw)"), 2)                                # the menu, and what is beside it
        self.assertIn('id="nav-grip" role="separator"', BASE)
        self.assertIn("overflow-y: auto;", BASE[BASE.index("    nav {"):BASE.index("    nav a {")])

    def test_the_star_follows_every_save_and_draw(self):
        for fn in ("barSaveState", "barRender"):
            self.assertIn("barFavSyncSoon();", _fn(fn))

    def test_the_table_s_order_is_kept_with_the_view(self):
        """In the saved state since it is in a favourite: a click that did not save it would be undone at the next refresh."""
        self.assertIn("desc:        barSortDesc,", _fn("barStateNow"))
        self.assertIn("barSaveState();", _fn("barToggleSort"))


def _fn(name):
    return re.search(r"^function %s\(.*?^}" % name, PAGE, re.S | re.M).group(0) if "\n}" in PAGE else ""


def _one(name):
    """A function whole, on one line or many."""
    m = re.search(r"^function %s\(.*(?:}$|(?:\n(?!}).*)*\n})" % name, PAGE, re.M)
    line = m.group(0).split("\n")[0]
    return line if line.count("{") == line.count("}") else m.group(0)


@unittest.skipUnless(shutil.which("node"), "node not available")
class WhatAFavouriteHolds(unittest.TestCase):

    def _run(self, js):
        src = "\n".join(_one(n) for n in ("barFavStr", "barFavPick", "barFavState", "barFavBare", "barFavById", "barFavOnScreen",
                                          "barFavOpenState"))
        src += """
        var barFavs = [], barFavId = null;
        function barTodayStr() { return '2026-06-15'; } function barFavYesterday() { return '2026-06-14'; }
        var Y = [2024, 2025, 2026], ALL = {show: 'devices', period: 'daily', metric: 'cost', net: false, run: false, order: 'date',
          spanRes: null, calendar: false, hhDate: '2026-06-01', bKey: '2026-05-15', years: Y, standing: true, credits: false,
          creditKind: 'free', tariffs: false, eras: true, brSeries: 'meter', brPct: false, accSeries: 'net', accMode: 'lifetime',
          accView: 'line', accStart: 'jan', accStanding: false, span: null, solarBy: 'strings', plan: true, desc: true, trfMetric: 'day',
          cmpBy: 'years', cmpMeasure: 'net', cmpAll: false, cmpOf: 'own:a', cmpTicks: {'own:a': {x: true}, 'own:b': {y: false}}};
        function st(o) { return Object.assign({}, ALL, o); }
        """
        r = subprocess.run(["node", "-e", src + "\nconsole.log(JSON.stringify((function() {" + js + "})()));"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_only_what_the_view_reads(self):
        got = self._run("return [st({}), st({period: 'hh'}), st({show: 'brackets'}), st({show: 'running'}), "
                        "st({show: 'flow', period: 'monthly'})].map(function(s) { return barFavState(s, Y); });")
        for s in got:
            self.assertNotIn("hhDate", s)
            self.assertNotIn("bKey", s)
            self.assertNotIn("cmpBy", s)
        day, hh, br, run, flow = got
        self.assertIn("run", day)
        self.assertNotIn("run", hh)                       # its box is not there on HH
        self.assertIn("plan", hh)
        self.assertNotIn("plan", day)
        self.assertNotIn("brSeries", day)
        self.assertEqual(br["brSeries"], "meter")
        self.assertNotIn("metric", run)
        self.assertEqual(flow["years"], "all")

    def test_years_all_the_latest_or_those_ticked(self):
        got = self._run("return [Y, [2026], [2025], [2026, 2024], []].map(function(y) { "
                        "return barFavState(st({period: 'yearly', years: y}), Y).years; });")
        self.assertEqual(got, ["all", "latest", [2025], [2024, 2026], "all"])

    def test_opening_moves_the_date_on_and_leaves_the_other_views_alone(self):
        got = self._run("""
          var f = {when: 'today', state: {show: 'devices', period: 'hh'}}, m = {when: 'latest', state: {show: 'devices', period: 'daily', calendar: true}},
              x = {when: 'fixed', state: {show: 'devices', period: 'hh', hhDate: '2026-02-03'}},
              c = {when: 'fixed', state: {show: 'compare', cmpOf: 'own:a', cmpTicks: {}}};
          return [f, m, x, c].map(function(g) { return barFavOpenState(g, st({})); });""")
        self.assertEqual((got[0]["hhDate"], got[0]["period"], got[0]["brSeries"]), ("2026-06-15", "hh", "meter"))
        self.assertEqual(got[1]["bKey"], "2026-06-01")
        self.assertEqual(got[2]["hhDate"], "2026-02-03")
        self.assertEqual(got[3]["cmpTicks"], {"own:b": {"y": False}})      # its own span's, and the others' as they were

    def test_on_screen_changed_or_neither(self):
        got = self._run("""
          var a = barFavState(st({period: 'hh'}), Y);
          barFavs = [{id: 'a', state: Object.assign({hhDate: '2026-02-03'}, JSON.parse(barFavStr(a)))}];
          function at(s, id) { barFavId = id; var r = barFavOnScreen(barFavState(st(s), Y), {when: null, hhDate: '2026-04-04'}); return r && [r.fav.id, r.changed]; }
          return [at({period: 'hh'}, null), at({period: 'hh', hhDate: '2026-03-03'}, 'a'), at({period: 'hh', net: true}, 'a'),
                  at({period: 'hh', net: true}, null), at({show: 'flow'}, 'a')];""")
        self.assertEqual(got, [["a", False], ["a", False], ["a", True], None, None])

    def test_the_same_chart_for_today_and_for_tomorrow(self):
        """29 Dec 2026, the user on b16: "It won't let me add a favourite HH cost chart for today and another for tomorrow".
        Fails on b16, where the first was taken as both."""
        got = self._run("""
          var a = barFavState(st({period: 'hh'}), Y), T = {when: 'today', hhDate: '2026-06-15'}, M = {when: 'tomorrow', hhDate: '2026-06-16'};
          function at(id, day) { barFavId = id; var r = barFavOnScreen(a, day); return r && [r.fav.id, r.changed, !!r.add]; }
          barFavs = [{id: 't', when: 'today', state: a}];
          var out = [at('t', T), at('t', M), at('t', {when: null, hhDate: '2026-06-01'})];
          barFavs.push({id: 'm', when: 'tomorrow', state: a}, {id: 'x', when: 'fixed', state: Object.assign({hhDate: '2026-02-03'}, a)});
          return out.concat([at('t', T), at('t', M), at(null, M), at('m', T), at('t', {when: null, hhDate: '2026-02-03'})]);""")
        self.assertEqual(got, [["t", False, False], ["t", False, True], ["t", False, False],
                               ["t", False, False], ["m", False, False], ["m", False, False], ["t", False, False], ["x", False, False]])

    def _undo(self, js):
        """The page's own Update, Undo and star, over a server that keeps what it is sent."""
        return self._run("\n".join(_one(n) for n in ("barFavDated", "barFavSync", "favUpdate", "favUndoFor", "favUndo") if "function %s(" % n in PAGE) + """
          var _favUndo = null, barFavCheck = null, cur = st({period: 'monthly'}), el = {innerHTML: ''}, document = {getElementById: function() { return el; }};
          function barFavNow() { return barFavState(cur, Y); } function barFavDay() { return {when: null, bKey: cur.bKey}; }
          function barFavSetId(id) { barFavId = id; } function barFavNavSync() {} function _eraEsc(s) { return s; }
          function favPost(body, err, done) {
            var f = JSON.parse(JSON.stringify(body.favourite));
            barFavs = barFavs.map(function(h) { return h.id === f.id ? f : h; }); if (done) done({}); barFavSync();
          }
          function shown() { return ['Undo', 'Update', 'Save as new'].filter(function(b) { return el.innerHTML.indexOf(b + '</button>') >= 0; }).join(','); }
          var first = {id: 'a', name: 'A', when: 'fixed', state: barFavNow()}, other = {id: 'b', name: 'B', when: 'fixed', state: barFavState(st({show: 'flow'}), Y)};
          barFavs = [first, other]; barFavId = 'a'; barFavSync();
          var out = [shown()];
          cur = st({period: 'monthly', net: true}); barFavSync(); out.push(shown());
          favUpdate(); out.push(shown());
          """ + js)

    def test_an_update_can_be_undone(self):
        """31 Dec 2026, the user: Update "needs an undo if user accidentally presses it before moving onto another chart"."""
        got = self._undo("""
          out.push(barFavById('a').state.net); favUndo();
          out.push(shown(), barFavStr(barFavById('a')) === barFavStr(first), cur.net); return out;""")
        self.assertEqual(got, ["", "Update,Save as new", "Undo", True, "Update,Save as new", True, True])

    def test_undo_stays_while_the_chart_is_changed_again(self):
        got = self._undo("cur = st({period: 'monthly', net: true, run: true}); barFavSync(); out.push(shown()); favUndo(); return out.concat([shown(), barFavById('a').state.net]);")
        self.assertEqual(got[3:], ["Undo,Update,Save as new", "Update,Save as new", False])

    def test_undo_goes_with_the_chart(self):
        got = self._undo("""
          cur = st({show: 'flow'}); barFavSync(); out.push(barFavId, shown());
          cur = st({period: 'monthly', net: true}); barFavSync(); out.push(barFavId, shown()); return out;""")
        self.assertEqual(got[2:], ["Undo", "b", "", "a", ""])

    def test_undo_never_loses_a_later_change(self):
        """Renamed, or changed in another browser, or removed."""
        got = self._undo("""
          var kept = barFavs, u = _favUndo;
          barFavs = [Object.assign({}, kept[0], {name: 'New name'}), other]; barFavSync(); out.push(shown());
          barFavs = kept; _favUndo = u; barFavSync(); out.push(shown());
          barFavs = [other]; barFavSync(); out.push(shown(), _favUndo); return out;""")
        self.assertEqual(got[2:], ["Undo", "", "Undo", "", None])


if __name__ == "__main__":
    unittest.main()
