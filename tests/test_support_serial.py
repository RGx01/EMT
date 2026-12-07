"""
A meter serial the database does not hold is still redacted (7 Dec 2026, an EDF tester's support file).

The support file redacted the serials it found in `meter_channels.mpan` (`serial-MPAN`). An install fed by
a supplier integration's sensors holds no serial there, yet its sensor names carry one —
`sensor.<brand>_electricity_<serial>_<mpan>_current_rate`, lower-cased by Home Assistant — and the
tester's file named the serial in full in its config, while the MPAN beside it was redacted (it is held
in the stored agreements). Now the serials and MPANs discovery knows, and those named in the summary's
and the log's entity ids, are redacted too, a serial in either case.

Discriminating: every test fails on the parent; the one labelled GUARD fails there only because
`meters_in_text` is new.
"""
import json
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_support_file as T            # noqa: E402  (a database with identifiers, its directory)
sf = T.sf

SERIAL2, MPAN2 = "21E8888888", "2600000000002"          # held nowhere in the database
ENTITY = "sensor.edf_energy_electricity_%s_%s_current_rate" % (SERIAL2.lower(), MPAN2)


class TheEntityIds(unittest.TestCase):

    def test_a_meter_named_in_an_entity_id(self):
        self.assertEqual(sf.meters_in_text("rate=" + ENTITY),
                         {"SERIAL": [SERIAL2.lower()], "MPAN": [MPAN2]})

    def test_GUARD_an_ordinary_sensor_names_none(self):
        self.assertEqual(sf.meters_in_text("sensor.glow_smart_meter_electricity_import 2026-12-07"),
                         {"SERIAL": [], "MPAN": []})


class TheZip(T._Dir):

    def _text(self, **kw):
        out = os.path.join(self.dir, "s.zip")
        sf.build(self.src, out, **kw)
        z = zipfile.ZipFile(out)
        return z.read("support.json").decode() + z.read("emt.log").decode()

    def test_an_entity_ids_serial_and_mpan_in_the_summary(self):
        text = self._text(summary={"config": {"rate": ENTITY}}, log_text="")
        for v in (SERIAL2, SERIAL2.lower(), MPAN2):
            self.assertNotIn(v, text)
        self.assertIn("sensor.edf_energy_electricity_SERIAL-", text)

    def test_discoverys_serial_in_either_case(self):
        text = self._text(summary={}, log_text="meter %s / %s" % (SERIAL2, SERIAL2.lower()),
                          identifier_extra={"SERIAL": [SERIAL2], "MPAN": [""]})
        self.assertNotIn(SERIAL2, text)
        self.assertNotIn(SERIAL2.lower(), text)

    def test_a_serial_the_database_holds_in_lower_case(self):
        text = self._text(summary={"config": {"x": T.SERIAL.lower()}}, log_text="")
        self.assertNotIn(T.SERIAL.lower(), text)
        self.assertIn("SERIAL-1", text)


class TheRoute(unittest.TestCase):
    setUp, tearDown = T.TheRoutes.setUp, T.TheRoutes.tearDown

    def test_discoverys_meters_are_passed(self):
        import engine as eng
        disc = {"import": {"mpan": MPAN2, "serial": SERIAL2}, "export": None}
        seen = {}
        real = sf.build

        def spy(*a, **k):
            seen.update(k.get("identifier_extra") or {})
            return real(*a, **k)
        from unittest import mock
        with mock.patch.object(eng, "_kraken_discovery", disc, create=True), \
             mock.patch.object(sf, "build", spy):
            self.server._support_worker(None, None, True, {})
        self.assertIn(SERIAL2, seen.get("SERIAL", []))
        self.assertIn(MPAN2, seen.get("MPAN", []))
