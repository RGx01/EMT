"""
Four strings on the Overview's Solar card (30 Dec 2026, the user: "what happens to the solar overview card when there
are more than 2 arrays?"). Every string's dial was on one row that never wrapped: at four they shrank to half and the
names overlapped. Four are now two rows of two, and a name too long for its dial is cut short.

Discriminating, except where labelled GUARD. The widths themselves are CSS, looked at in a browser.
"""
import json
import os
import re
import shutil
import subprocess
import unittest

LIVE = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "templates",
                         "live_power.html"), encoding="utf-8").read()


def _card(info):
    fn = re.search(r"^function buildSocCard\(.*?^}\n", LIVE, re.S | re.M).group(0)
    js = ("var TD_COL = {temp: '#f59e0b'};\nfunction socColour(){ return '#0f0'; }\n" + fn
          + "\nconsole.log(JSON.stringify(buildSocCard('solar_1', %s)));" % json.dumps(info))
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return json.loads(r.stdout)


def _strings(*names):
    return _card({"type": "solar", "label": "Roof", "pv_dials": [{"label": n, "kw": 1.0} for n in names]})


def _layout(html):
    return re.search(r'<div class="(dev-gauges[^"]*)">', html).group(1).split()


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TheDials(unittest.TestCase):

    def test_four_are_two_rows_of_two(self):
        self.assertIn("rows2", _layout(_strings("East", "South", "West", "Garage")))

    def test_more_are_threes(self):
        self.assertIn("rows3", _layout(_strings("1", "2", "3", "4", "5")))

    def test_two_and_three_stay_on_one_row(self):
        for names in (("East", "West"), ("East", "South", "West")):
            self.assertEqual(_layout(_strings(*names)), ["dev-gauges", "strings"])

    def test_a_name_is_whole_when_pointed_at(self):
        html = _strings('South "big" roof', "B & <C>")
        self.assertIn('title="South &quot;big&quot; roof"', html)
        self.assertIn('title="B &amp; &lt;C>"', html)

    def test_GUARD_a_single_dial_and_a_battery_are_as_they_were(self):
        for info in ({"type": "solar", "label": "Roof", "pv_entity": "sensor.pv"},
                     {"type": "battery", "label": "Battery", "power_entity": "sensor.p", "pv_entity": "sensor.pv"}):
            html = _card(info)
            self.assertEqual(_layout(html), ["dev-gauges"])
            self.assertNotIn(' title=""', html)


class TheirStyle(unittest.TestCase):

    def test_the_rows_and_the_cut_have_rules(self):
        self.assertRegex(LIVE, r"\.dev-gauges\.strings\.rows2 \{ display: grid; grid-template-columns: repeat\(2,")
        self.assertRegex(LIVE, r"\.dev-gauges\.strings\.rows3 \{ display: grid; grid-template-columns: repeat\(3,")
        self.assertRegex(LIVE, r"\.dev-gauges\.strings \.dev-gauge-label \{[^}]*text-overflow: ellipsis")


if __name__ == "__main__":
    unittest.main()
