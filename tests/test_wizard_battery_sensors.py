"""
The setup wizard keeps a battery's sensors (4 Nov 2026, the user, a scratch setup), and the Site's solar ones.

The wizard's Device Sensors step draws a "Solar / PV Power Sensor" field for a battery
(`wiz-sub-battery-pv-power`), and its finish writes `sd.pv_power` to the device's
`pv_power_sensor` — but `wizCollectStep` never read the field back, so `sd.pv_power` was never set
and the sensor was dropped: the device's card in Setup showed it empty.

This runs the page's real `wizCollectStep` and `wizApplyAndClose` under node, with the step's fields
filled, and reads the device the finish writes. Skipped where node is unavailable.

Discriminating: test_the_pv_sensor_is_kept failed on its parent; the GUARD pins the battery's other
sensors, which were already read back. Since 29 Nov 2026 (the solar yield design) the PV sensor is the Site's, set
on the Site tab, and the battery step has no PV field: test_the_battery_step_has_no_pv_field fails on the parent
(the step drew one); test_the_sites_solar_sensors_survive_the_wizard is a GUARD (the finish's merge kept them).
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "web", "templates", "meter_config.html")

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const TEMPLATE = process.argv[2];
let html = fs.readFileSync(TEMPLATE, 'utf8');
let js = (html.match(/<script[^>]*>([\s\S]*?)<\/script>/g) || [])
  .map(s => s.replace(/<\/?script[^>]*>/g, '')).join('\n');
js = js.replace(/\{\{[\s\S]*?\}\}/g, 'null').replace(/\{%[\s\S]*?%\}/g, '');
const SEED = JSON.stringify({ meters: {
  electricity_main: { meta:{type:'electricity',sub_meter:false,billing_day:1,block_minutes:30,
    pv_power_sensor:'sensor.pv_power', solar_yield_sensor:'sensor.pv_yield'},
    channels:{import:{read:'sensor.imp',rate:''},export:{read:'sensor.exp',rate:''}} } }});
js = js.replace('let config   = null;', 'let config = ' + SEED + ';');
js = js.replace('var DATA_SOURCE_MODE = null;', 'var DATA_SOURCE_MODE = "cad";');

// the Device Sensors step as the user filled it
const FIELDS = {
  'wiz-sub-battery-name': 'Battery',
  'wiz-sub-battery-read': 'sensor.battery_grid_import',
  'wiz-sub-battery-soc': 'sensor.battery_soc',
  'wiz-sub-battery-inverter-power': 'sensor.inverter_power',
};
const noop = () => {};
function fakeEl(id){ return { value: FIELDS[id] || '', checked:false, disabled:false, innerHTML:'',
  textContent:'', style:{}, dataset:{}, classList:{add:noop,remove:noop,toggle:noop,contains:()=>false},
  addEventListener:noop, removeEventListener:noop, appendChild:noop, removeChild:noop,
  setAttribute:noop, getAttribute:()=>null, focus:noop, querySelector:()=>fakeEl(),
  querySelectorAll:()=>[], closest:()=>null, remove:noop, click:noop, insertAdjacentHTML:noop }; }
const sandbox = { console,
  document:{ getElementById:(id)=>fakeEl(id), querySelector:()=>fakeEl(), querySelectorAll:()=>[],
    addEventListener:noop, createElement:()=>fakeEl(), body:{appendChild:noop} },
  fetch: async()=>({ json: async()=>({ok:true}) }),
  sessionStorage:{ getItem:()=>null, setItem:noop, removeItem:noop },
  alert:noop, setTimeout:noop, clearTimeout:noop, location:{href:'', hash:'', reload:noop},
  addEventListener:noop, removeEventListener:noop, history:{replaceState:noop} };
sandbox.window = sandbox;
const prelude = ['renderWizStep','renderAll','closeWizard','show','showError',
  'attachEntityPickers','wizApplyEntityPickers'].map(n=>`function ${n}(){}`).join('\n')
  + '\nvar apiUrl=function(u){return u;};\n';
const ctx = vm.createContext(sandbox);
try { vm.runInContext(prelude + js, ctx, {filename:'wiz.js'}); }
catch(e){ console.log('LOAD ERROR:', e.message); process.exit(2); }

(async()=>{
  // the page's own renderers draw cards this stub DOM cannot hold; the test reads the config
  vm.runInContext("renderAll = function(){}; closeWizard = function(){};", ctx);
  vm.runInContext("WIZ_STEPS = ['sub_sensors']; wiz.step = 0; wiz.devices = ['battery'];" +
                  "wiz.data = {mainId:'electricity_main', subMeters:{}, mode:'cad'};", ctx);
  vm.runInContext('wizCollectStep();', ctx);
  await vm.runInContext('wizApplyAndClose();', ctx);
  const config = vm.runInContext('config', ctx);
  const id = Object.keys(config.meters).find(k => (config.meters[k].meta||{}).meter_type === 'battery');
  console.log(JSON.stringify({battery: id ? config.meters[id].meta : null,
                              site: config.meters.electricity_main.meta}));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node not available")
class TheBatterySensors(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(HARNESS)
            path = fh.name
        try:
            res = subprocess.run(["node", path, TEMPLATE], capture_output=True, text=True,
                                 cwd=HERE, timeout=60)
        finally:
            os.unlink(path)
        assert res.returncode == 0, f"harness failed:\n{res.stdout}\n{res.stderr}"
        out = json.loads(res.stdout.strip().splitlines()[-1])
        cls.meta, cls.site = out["battery"], out["site"]

    def test_the_sites_solar_sensors_survive_the_wizard(self):
        # the Site's since 29 Nov 2026 (the solar yield design), set on the Site tab; the wizard's battery step has no
        # PV field (the user: "the battery wizard shouldn't be the place"), and a re-run keeps what the Site holds
        self.assertEqual((self.site.get("pv_power_sensor"), self.site.get("solar_yield_sensor")),
                         ("sensor.pv_power", "sensor.pv_yield"))
        self.assertNotIn("pv_power_sensor", self.meta)

    def test_the_battery_step_has_no_pv_field(self):
        src = open(TEMPLATE, encoding="utf-8").read()
        self.assertNotIn("-pv-power", src)

    def test_GUARD_the_other_sensors_are_kept(self):
        self.assertEqual(self.meta.get("soc_sensor"), "sensor.battery_soc")
        self.assertEqual(self.meta.get("inverter_power_sensor"), "sensor.inverter_power")
        self.assertEqual(self.meta.get("device"), "Battery")


if __name__ == "__main__":
    unittest.main()
