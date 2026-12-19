"""Version 0.1.8: a route that does not fit, and an entity ID change.

Backlog 281 (2026-10-06, 2026-12-16): when no leg on file fits the aircraft, none of the leg is published;
`route_check: implausible`, which the map card shows as "New route < 24hrs old", is published only while the route
file was built less than 24 hours ago.
Backlog 322: the two entity classes take an entity ID change in place.

The coordinator and the platforms import Home Assistant, which is not installed here. They are loaded against small
stand-ins, so _record itself runs; what Home Assistant does with the result is checked on the box after a deploy.
"""
import datetime as dt
import importlib
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import load  # noqa: E402

routes = load("routes")
lookups = load("lookups")
route_check = load("route_check")

UTC = dt.UTC
ROUTE_KEYS = {"origin_icao", "destination_icao", "origin_name", "destination_name", "route_observations",
              "route_source", "route_check", "route_check_rule", "route_time_check", "route_candidates",
              "origin_tz", "destination_tz", "arrival_estimated_at"}


# ------------------------------------------------------------ stand-ins for Home Assistant

class _Entity:
    def async_entity_id_changed(self, old_entity_id):
        self.told = old_entity_id


def _modules():
    def mod(name, **kw):
        m = types.ModuleType(name)
        m.__dict__.update(kw)
        return m

    def same(f):
        return f

    ha = "homeassistant"
    return [
        mod(ha), mod(ha + ".components"), mod(ha + ".helpers"), mod(ha + ".util", dt=None),
        mod(ha + ".components.http"),
        mod(ha + ".components.http.auth", async_sign_path=None),
        mod(ha + ".components.geo_location", GeolocationEvent=type("GeolocationEvent", (_Entity,), {})),
        mod(ha + ".components.sensor", SensorEntity=type("SensorEntity", (_Entity,), {}),
            SensorStateClass=SimpleNamespace(MEASUREMENT="measurement")),
        mod(ha + ".config_entries", ConfigEntry=object),
        mod(ha + ".core", HomeAssistant=object, callback=same),
        mod(ha + ".helpers.aiohttp_client", async_get_clientsession=None, async_create_clientsession=None),
        mod(ha + ".helpers.entity_platform", AddEntitiesCallback=object),
        mod(ha + ".helpers.storage", Store=object),
        mod(ha + ".helpers.update_coordinator", DataUpdateCoordinator=object, UpdateFailed=Exception),
        mod(ha + ".util.location", distance=lambda a, b, c, d: 1000.0),
    ]


def _load_ha_bound():
    """coordinator, geo_location and sensor, loaded and then taken out of sys.modules with the stand-ins."""
    before = dict(sys.modules)
    try:
        for m in _modules():
            sys.modules[m.__name__] = m
        return tuple(importlib.import_module("lta." + n) for n in ("coordinator", "geo_location", "sensor"))
    finally:
        for n in set(sys.modules) - set(before):
            if n.startswith("homeassistant") or n in ("lta.coordinator", "lta.geo_location", "lta.sensor"):
                del sys.modules[n]
        for n, m in before.items():
            if n.startswith("homeassistant"):
                sys.modules[n] = m


coordinator, geo_location, sensor = _load_ha_bound()


# ------------------------------------------------------------ the route file's age

class FileAge(unittest.TestCase):
    NOW = dt.datetime.now(UTC)

    def store(self, built):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        os.mkdir(os.path.join(td.name, ".storage"))
        hass = SimpleNamespace(config=SimpleNamespace(path=lambda *p: os.path.join(td.name, *p)))
        if built != "absent":
            con = sqlite3.connect(routes.artifact_path(hass))
            con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
            con.execute("CREATE TABLE routes (acid TEXT, dep TEXT, arr TEXT, n INTEGER)")
            con.execute("INSERT INTO routes VALUES ('SWA1639', 'KSJC', 'KSAN', 4)")
            con.executemany("INSERT INTO meta VALUES (?, ?)", [
                ("built", built), ("expires", (self.NOW + dt.timedelta(days=5)).isoformat()),
                ("ladd_applied", (self.NOW - dt.timedelta(days=2)).date().isoformat())])
            con.commit()
            con.close()
        s = routes.RouteStore(hass)
        self.addCleanup(s.close)
        return s

    def ago(self, **kw):
        return (self.NOW - dt.timedelta(**kw)).isoformat()

    def test_24_hours_from_built(self):
        self.assertTrue(self.store(self.ago(minutes=40)).is_current(self.NOW))
        self.assertTrue(self.store(self.ago(hours=23, minutes=59)).is_current(self.NOW))
        self.assertFalse(self.store(self.ago(hours=24)).is_current(self.NOW))
        self.assertFalse(self.store(self.ago(hours=24, minutes=1)).is_current(self.NOW))
        self.assertFalse(self.store(self.ago(days=6)).is_current(self.NOW))

    def test_the_same_open_file_goes_out_of_date(self):
        s = self.store(self.ago(hours=20))
        self.assertTrue(s.is_current(self.NOW))
        self.assertFalse(s.is_current(self.NOW + dt.timedelta(hours=5)))

    def test_not_knowing_is_not_current(self):
        self.assertFalse(self.store("absent").is_current(self.NOW))
        self.assertFalse(self.store(None).is_current(self.NOW))
        self.assertFalse(self.store("yesterday").is_current(self.NOW))

    def test_an_old_file_still_gives_its_routes(self):
        s = self.store(self.ago(days=3))
        self.assertFalse(s.is_current(self.NOW))
        self.assertEqual(s.legs("SWA1639"), [("KSJC", "KSAN", 4)])

    def test_the_poll_carries_it(self):
        for built, want in ((self.ago(hours=1), True), (self.ago(hours=30), False)):
            lk = lookups.resolve(self.store(built), None, None, [])
            self.assertIs(lk.routes_current, want)
        self.assertIs(lookups.resolve(None, None, None, []).routes_current, False)
        self.assertIs(lookups.PollLookups().routes_current, False)

        class Broken:
            def is_current(self):
                raise RuntimeError("disk")
        self.assertIs(lookups.resolve(Broken(), None, None, []).routes_current, False)


# ------------------------------------------------------------ what one aircraft publishes

AIRPORTS = {
    "KSJC": {"ident": "KSJC", "name": "San Jose", "lat": 37.36, "lon": -121.93, "tz": "America/Los_Angeles"},
    "KSAN": {"ident": "KSAN", "name": "San Diego", "lat": 32.73, "lon": -117.19, "tz": "America/Los_Angeles"},
    "KALB": {"ident": "KALB", "name": "Albany", "lat": 42.75, "lon": -73.80, "tz": "America/New_York"},
    "KDEN": {"ident": "KDEN", "name": "Denver", "lat": 39.86, "lon": -104.67, "tz": "America/Denver"},
}


class Record(unittest.TestCase):
    """The case the backlog item came from: SWA1639 over Illinois, flying KALB-KDEN, with KSJC-KSAN on file."""

    def record(self, legs, current, airports=AIRPORTS):
        c = coordinator.AircraftCoordinator.__new__(coordinator.AircraftCoordinator)
        c.latitude, c.longitude = 41.5, -88.0
        c._fix, c._prev_fix, c._angle, c._last_rec, c._tilt_forward = {}, {}, {}, {}, {}
        c.adsbdb = c.enforcement_list = c.pictures = None
        c._lk = lookups.PollLookups()
        c._lk._legs["SWA1639"] = legs
        c._lk._airports.update(airports)
        c._lk.routes_current = current
        obs = coordinator.Observation(
            identity="a1b2c3", latitude=41.2, longitude=-88.5, observed_at=1_790_000_000, callsign="SWA1639",
            emitter_category="A3", altitude_m=11000.0, speed_kmh=800.0, course_deg=265.0)
        return c._record(obs)

    def routes_in(self, rec):
        return {k: v for k, v in rec.items() if k in ROUTE_KEYS}

    def test_no_leg_fits_and_the_file_is_current(self):
        got = self.routes_in(self.record([("KSJC", "KSAN", 900)], True))
        self.assertEqual(set(got), {"route_check", "route_check_rule", "route_candidates"})
        self.assertEqual(got["route_check"], "implausible")       # the word the map card keys on
        self.assertEqual(got["route_candidates"], 1)
        self.assertTrue(got["route_check_rule"])

    def test_no_leg_fits_and_the_file_is_old(self):
        rec = self.record([("KSJC", "KSAN", 900)], False)
        self.assertEqual(self.routes_in(rec), {})
        self.assertEqual(rec["callsign"], "SWA1639")              # still drawn, still named
        self.assertEqual(rec["marker_label"], "SWA1639")

    def test_a_leg_that_fits_is_published_whatever_the_age(self):
        legs = [("KSJC", "KSAN", 900), ("KALB", "KDEN", 1)]
        for current in (True, False):
            got = self.routes_in(self.record(legs, current))
            self.assertEqual((got["origin_icao"], got["destination_icao"]), ("KALB", "KDEN"))
            self.assertEqual(got["route_check"], "plausible")
            self.assertEqual(got["route_source"], "saw_filed_routes")
            self.assertIn("arrival_estimated_at", got)

    def test_an_unchecked_leg_is_still_published(self):
        for current in (True, False):
            got = self.routes_in(self.record([("KSJC", "KSAN", 900)], current, airports={}))
            self.assertEqual(got["route_check"], "unchecked")
            self.assertEqual(got["origin_icao"], "KSJC")

    def test_a_call_sign_with_no_leg_on_file_says_nothing(self):
        for current in (True, False):
            self.assertEqual(self.routes_in(self.record([], current)), {})

    def test_the_word_is_the_cards(self):
        with open(os.path.join(os.path.dirname(coordinator.__file__), "frontend", "live-track-map-card.js"),
                  encoding="utf-8") as fh:
            card = fh.read()
        self.assertIn("New route < 24hrs old", card)
        self.assertEqual(route_check.IMPLAUSIBLE, "implausible")


# ------------------------------------------------------------ an entity ID change (backlog 322)

def requires_readd(cls):
    """Home Assistant 2026.12.2's rule, helpers/entity.py _entity_class_requires_readd."""
    methods = ("async_prepare_to_add_to_hass", "async_added_to_hass", "async_will_remove_from_hass")
    mro = [c for c in cls.__mro__ if c.__module__ not in ("builtins", __name__)]
    owners = [c for c in mro if "async_entity_id_changed" in c.__dict__]
    return any(any(m in c.__dict__ for m in methods) and not any(issubclass(o, c) for o in owners) for c in mro)


class EntityIdChange(unittest.TestCase):
    def test_every_entity_class_changes_in_place_and_calls_super(self):
        classes = [c for m in (geo_location, sensor) for c in vars(m).values()
                   if isinstance(c, type) and issubclass(c, _Entity) and c.__module__ == m.__name__]
        self.assertEqual({c.__name__ for c in classes}, {"Aircraft", "AircraftInRange"})
        for cls in classes:
            with self.subTest(cls.__name__):
                self.assertIn("async_added_to_hass", cls.__dict__)   # or the rule below proves nothing
                self.assertFalse(requires_readd(cls))
                e = cls.__new__(cls)
                e.async_entity_id_changed("sensor.old")
                self.assertEqual(e.told, "sensor.old")


if __name__ == "__main__":
    unittest.main()
