"""The Overview's repeating refreshes do not fall due together (30 Dec 2026).

They all started as the page loaded, so once a minute ten requests went to the web server's four threads
at once, and each that waited logged "Task queue depth". The due times are computed here from the pages'
own calls; the helper itself is run in node."""
import json
import os
import re
import shutil
import subprocess
import unittest
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.join(HERE, "..", "web", "templates")


def _read(name):
    with open(os.path.join(T, name), encoding="utf-8") as f:
        return f.read()


BASE, LIVE = _read("base.html"), _read("live_power.html")
EVERY = re.compile(r"^\s*EMT\.every\((\w+), (\d+), (\d+)\);", re.M)


class TheTimersAreSpread(unittest.TestCase):

    def setUp(self):
        self.timers = [(f, int(ms), int(after)) for f, ms, after in EVERY.findall(BASE + "\n" + LIVE)]

    def test_each_keeps_its_interval(self):
        self.assertEqual(Counter((f, ms) for f, ms, _a in self.timers), Counter({
            ("check", 30000): 2, ("check", 60000): 1, ("check", 600000): 2,
            ("_tdLoad", 60000): 1, ("_tdPlanLoad", 60000): 1, ("loadChargeSessions", 60000): 1,
            ("_pvFcLoad", 60000): 1, ("checkBillingChanged", 60000): 1, ("_phLoad", 30000): 1,
            ("loadAgilePrices", 600000): 1}))

    def test_no_two_fall_due_together(self):
        due = sorted((after + k * ms, f) for f, ms, after in self.timers for k in range(1, 1200000 // ms + 1))
        close = [(a, b) for a, b in zip(due, due[1:]) if b[0] - a[0] < 1000]
        self.assertGreater(len(due), 100)
        self.assertEqual(close, [])

    def test_none_falls_on_the_power_poll(self):
        """Live power is asked for every 5 s from the load."""
        self.assertTrue(self.timers)
        for f, ms, after in self.timers:
            self.assertEqual(ms % 5000, 0)
            self.assertTrue(1000 <= after % 5000 <= 4000, (f, after))

    def test_only_the_power_poll_and_its_stand_in_start_at_once(self):
        """A new repeating refresh goes through EMT.every, with a time of its own. loadMix runs only
        on a page with no power poll."""
        self.assertEqual(re.findall(r"\bsetInterval\((\w+),", LIVE), ["updatePower", "loadMix"])
        self.assertEqual(re.findall(r"\bsetInterval\((\w+),", BASE), ["fn"])      # EMT.every's own

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_every_starts_late_and_repeats(self):
        i = BASE.index("EMT.every = function")
        body = BASE[i:BASE.index("\n    };", i) + 7]
        js = """var EMT = {}, now = 0, due = [], ran = [];
function setTimeout(f, ms) { due.push({at: now + ms, f: f}); }
function setInterval(f, ms) { due.push({at: now + ms, f: f, ms: ms}); }
""" + body + """
EMT.every(function () { ran.push(now); }, 60000, 17000);
while (true) {
  due.sort(function (a, b) { return a.at - b.at; });
  var d = due.shift();
  if (!d || d.at > 200000) break;
  now = d.at; d.f();
  if (d.ms) due.push({at: now + d.ms, f: d.f, ms: d.ms});
}
console.log(JSON.stringify(ran));"""
        p = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), [77000, 137000, 197000])


if __name__ == "__main__":
    unittest.main()
