"""
Favourite charts (29 Dec 2026, the user: "return to the chart with all its settings ... from the charts menu", stored
"in the db ... exportable/importable via JSON ... order-able in a UI", and not a list per user).

`favourites.py` keeps the list; the page decides what of a view a favourite holds (`barFavState`), what it opens with
(`barFavOpenState`) and whether the chart on screen is one (`barFavOnScreen`), run here in node.

Folders and the padlock, 31 Dec 2026, the user: "could the users favourites be organised into folders? could we put a
padlock like on the overview card so users can drag favourites into different order or into a new folder?".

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


class _AList(unittest.TestCase):

    def setUp(self):
        import favourites
        self.f, self.st = favourites, BlockStore(":memory:")

    def _save(self, *a, **k):
        return self.f.change(self.st, {"op": "save", "favourite": _fav(*a, **k)})["id"]

    def _names(self):
        return [f["name"] for f in self.f.load(self.st)]


class TheList(_AList):

    def test_added_at_the_end_and_changed_in_place(self):
        a, b = self._save("A"), self._save("B")
        out = self.f.change(self.st, {"op": "save", "favourite": dict(_fav("A2", metric="cost"), id=a)})
        self.assertEqual(out["id"], a)
        self.assertEqual(self._names(), ["A2", "B"])
        self.assertEqual(self.f.load(self.st)[0]["state"]["metric"], "cost")
        self.assertNotEqual(a, b)

    def test_a_move_from_a_page_that_had_not_seen_one_loses_nothing(self):
        a, b = self._save("A"), self._save("B")
        self._save("C")                                   # added in another browser since
        self.f.change(self.st, {"op": "move", "id": b, "folder": None, "before": a})
        self.assertEqual(self._names(), ["B", "A", "C"])
        self.f.change(self.st, {"op": "move", "id": "ffffffffffff", "folder": None, "before": a})      # removed there
        self.f.change(self.st, {"op": "move", "id": b, "folder": "ffffffffffff", "before": None})
        self.assertEqual(self._names(), ["B", "A", "C"])
        self.f.change(self.st, {"op": "delete", "id": a})
        self.assertEqual(self._names(), ["B", "C"])

    def test_a_file_adds_what_is_not_here(self):
        self._save("A")
        self._save("B", when="fixed", hhDate="2026-06-01")
        file = json.loads(json.dumps(self.f.to_file(self.f.menu(self.st))))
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


class Folders(_AList):

    def _do(self, op, **k):
        return self.f.change(self.st, dict({"op": op}, **k))

    def _menu(self, st=None):
        return [(x["name"], [f["name"] for f in x["favourites"]]) if "favourites" in x else x["name"] for x in self.f.menu(st or self.st)]

    def _some(self):
        a, b, c = self._save("A"), self._save("B"), self._save("C")
        return a, b, c, self._do("folder", name=" Solar ")["id"]

    def test_into_a_folder_out_of_it_and_the_folder_itself(self):
        a, b, c, s = self._some()
        self.assertEqual(self._menu(), ["A", "B", "C", ("Solar", [])])                 # an empty one is kept
        self._do("move", id=a, folder=s, before=None)
        self._do("move", id=c, folder=s, before=a)
        out = self._do("move", id=s, folder=None, before=b)
        self.assertEqual(self._menu(), [("Solar", ["C", "A"]), "B"])
        self.assertEqual(out["menu"], [{"id": s, "name": "Solar", "ids": [c, a]}, b])
        self.assertEqual(self._names(), ["C", "A", "B"])                               # an EMT without folders keeps the order
        self._do("move", id=c, folder=None, before=None)
        self.assertEqual(self._menu(), [("Solar", ["A"]), "B", "C"])

    def test_a_folder_goes_in_no_folder(self):
        a, b, c, s = self._some()
        t = self._do("folder", name="Costs")["id"]
        self._do("move", id=s, folder=t, before=None)
        self._do("move", id=s, folder=s, before=None)
        self.assertEqual(self._menu(), ["A", "B", "C", ("Solar", []), ("Costs", [])])

    def test_removing_a_folder_leaves_its_favourites_in_its_place(self):
        a, b, c, s = self._some()
        self._do("save", favourite=dict(_fav("B"), id=b), folder=s)
        self._do("move", id=s, folder=None, before=c)
        self._do("delete", id=s)                                                       # a favourite's removal is not a folder's
        self.assertEqual(self._menu(), ["A", ("Solar", ["B"]), "C"])
        self._do("unfolder", id=s)
        self.assertEqual(self._menu(), ["A", "B", "C"])

    def test_the_box_puts_one_in_a_folder_and_update_leaves_it_there(self):
        a, b, c, s = self._some()
        new = self._do("save", favourite=_fav("D"), folder={"name": "Costs"})["id"]
        self._do("save", favourite=dict(_fav("A"), id=a), folder={"name": "solar"})    # one there already, by its name
        self._do("save", favourite=dict(_fav("D", metric="cost"), id=new))             # Update: no word of a folder
        self.assertEqual(self._menu(), ["B", "C", ("Solar", ["A"]), ("Costs", ["D"])])
        self._do("save", favourite=dict(_fav("A"), id=a), folder=None)
        self.assertEqual(self._menu(), ["B", "C", ("Solar", []), ("Costs", ["D"]), "A"])

    def test_names_and_what_is_refused(self):
        a, b, c, s = self._some()
        t = self._do("folder", name="Costs")["id"]
        self._do("folder", id=s, name="SOLAR")
        before = self._menu()
        self.assertIn(("SOLAR", []), before)
        for bad in ({"op": "folder", "name": " "}, {"op": "folder", "name": "costs"}, {"op": "folder", "id": s, "name": "Costs"},
                    {"op": "folder", "id": "ffffffffffff", "name": "X"}, {"op": "save", "favourite": _fav("E"), "folder": "ffffffffffff"},
                    {"op": "save", "favourite": _fav("E"), "folder": {"name": ""}}, {"op": "save", "favourite": _fav("E"), "folder": []}):
            with self.assertRaises(self.f.FavouriteError, msg=str(bad)):
                self.f.change(self.st, bad)
        self.assertEqual(self._menu(), before)
        self.assertNotEqual(s, t)
        for i in range(self.f.MAX_FOLDERS - 2):
            self._do("folder", name="F%d" % i)
        with self.assertRaises(self.f.FavouriteError):
            self._do("folder", name="One more")

    def test_a_file_carries_them(self):
        a, b, c, s = self._some()
        self._do("save", favourite=dict(_fav("A", n=1), id=a), folder=s)
        self._do("save", favourite=dict(_fav("B", n=2), id=b), folder=s)
        self._do("save", favourite=dict(_fav("C", n=3), id=c))
        file = json.loads(json.dumps(self.f.to_file(self.f.menu(self.st))))
        other = BlockStore(":memory:")
        self.f.change(other, {"op": "save", "favourite": _fav("Mine", n=2), "folder": {"name": "solar"}})
        self.assertEqual(self.f.change(other, {"op": "import", "file": file})["added"], 2)       # B is Mine already
        self.assertEqual(self._menu(other), [("solar", ["Mine", "A"]), "C"])

    def test_the_two_records_cannot_disagree(self):
        """An older EMT, gone back to and left again, knows the favourites alone."""
        a, b, c, s = self._some()
        self._do("move", id=a, folder=s, before=None)
        favs = [f for f in self.f.load(self.st) if f["id"] != a] + [dict(_fav("New"), id="aaaaaaaaaaaa")]
        self.st.set_meta(self.f.META_KEY, favs)
        self.assertEqual(self._menu(), ["B", "C", ("Solar", []), "New"])
        for junk in (None, "x", [3, {"id": "x"}, {"id": s, "name": "S", "ids": [b, b, 4]}, b]):
            self.assertEqual(sorted(f["name"] for f in self.f.flat(self.f.arrange(favs, junk))), ["B", "C", "New"])


class ThePage(unittest.TestCase):

    def test_the_padlock_is_on_charts_and_a_line_is_no_link_while_it_is_open(self):
        self.assertIn('id="nav-favs-head"', BASE)
        self.assertNotIn("nav-favs-lock", BASE)
        self.assertIn("head.appendChild(b)", PAGE)
        draw = _one("barFavNavRender")
        self.assertIn("favArranging ? '<div class=\"nav-item\"", draw)
        self.assertIn("favWire(nav); else navFoldersSet();", draw)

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
        src = "\n".join(_one(n) for n in ("barFavStr", "barFavPick", "barFavState", "barCmpNets", "barFavBare", "barFavById", "barFavOnScreen",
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

    def test_compares_credits_only_where_ticked(self):
        """A favourite of Compare from before it had credits names none: it must still match, and open without them."""
        got = self._run("""
          function c(o) { return barFavState(st(Object.assign({show: 'compare'}, o)), Y); }
          var old = c({}), on = c({credits: true, creditKind: 'all'});
          return ['credits' in old, [on.credits, on.creditKind], 'credits' in c({cmpMeasure: 'ik', credits: true}),
                  c({cmpMeasure: 'cr', credits: true, creditKind: 'all'}).creditKind,
                  barFavOpenState({when: 'fixed', state: old}, st({credits: true})).credits,
                  barFavOpenState({when: 'fixed', state: on}, st({})).credits];""")
        self.assertEqual(got, [False, [True, "all"], False, "all", False, True])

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

    def test_where_a_drag_can_go(self):
        """Over a stand-in for the menu, 20 px a line: A, the folder F (its line, then B and C), an empty folder E, D."""
        got = self._run("\n".join(_one(n) for n in ("favItems", "favSlots", "favSlotNow")) + """
          function item(id, top, h, more) {
            return Object.assign({id: id, children: [], hasAttribute: function() { return true; }, querySelector: function() { return null; },
              getBoundingClientRect: function() { return {top: top, bottom: top + h}; }}, more);
          }
          function list(name, its) { var l = {name: name, children: its}; its.forEach(function(c) { c.parentNode = l; }); return l; }
          function folder(id, top, its) {
            var head = item('head', top, 20), within = list(id, its), h = 20 + 20 * Math.max(1, its.length);
            return item(id, top, h, {querySelector: function(q) { return q === '.fav-in' ? within : head; }});
          }
          var A = item('A', 0, 20), B = item('B', 40, 20), C = item('C', 60, 20), F = folder('F', 20, [B, C]), E = folder('E', 80, []), D = item('D', 120, 20);
          var root = list('menu', [A, F, E, D]);
          function at(el, y) { var s = favSlots(root, el).filter(function(s) { return y < s.y; })[0]; return s.list.name + '<' + (s.before ? s.before.id : ''); }
          return [[5, 25, 35, 55, 72, 85, 95, 125, 500].map(function(y) { return at(A, y); }), [5, 35, 70, 95, 125, 500].map(function(y) { return at(E, y); }),
                  [A, B, C, E, D].map(function(el) { var s = favSlots(root, el), n = favSlotNow(s, el); return n.list.name + '<' + (n.before ? n.before.id : ''); }),
                  favSlots(root, D).length];""")
        self.assertEqual(got[0], ["menu<F", "menu<F", "F<B", "F<C", "F<", "menu<E", "E<", "menu<D", "menu<"])
        self.assertEqual(got[1], ["menu<A", "menu<F", "menu<D", "menu<D", "menu<D", "menu<"])      # a folder, among the menu's own
        self.assertEqual(got[2], ["menu<F", "F<C", "F<", "menu<D", "menu<"])                       # where each is now
        self.assertEqual(got[3], 8)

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
