"""adsbdb routes come from the library's one client (saw_livetrack.adsbdb, 0.2.47; backlog 292), shared with Live
Track SALT. Its own tests are in the library; these hold this integration to it.
"""
import random
import unittest

from _load import load, source

from saw_livetrack import adsbdb

rc = load("route_check")


class OneClient(unittest.TestCase):
    def test_the_librarys_client_under_its_neutral_key(self):
        init = source("__init__.py")
        self.assertIn("coordinator.adsbdb = adsbdb.shared(hass.data)", init)
        for name in ("__init__.py", "coordinator.py", "geo_location.py", "sensor.py"):
            self.assertNotIn("from .adsbdb", source(name), name)
        with self.assertRaises(ModuleNotFoundError):
            load("adsbdb")

    def test_the_credit_and_the_route_source_are_the_librarys(self):
        geo = source("geo_location.py")
        self.assertIn('get("route_source") == ADSBDB_SOURCE', geo)
        self.assertIn('return ATTRIBUTION + "; " + ADSBDB_ATTRIBUTION', geo)
        self.assertEqual(adsbdb.ROUTE_SOURCE, "adsbdb")                 # what the map card calls it (D4b)


class SameRules(unittest.TestCase):
    """The library carries the strict schedule rules; route_check keeps them beside the filed ones. They must agree."""

    def test_the_numbers(self):
        for n in ("MIN_CROSS_TRACK_KM", "CROSS_TRACK_FRACTION", "TERMINAL_ALT_FT", "TERMINAL_RANGE_KM",
                  "PAST_END_FACTOR"):
            self.assertEqual(getattr(adsbdb, n), getattr(rc, n), n)

    def test_the_verdicts(self):
        rnd, seen = random.Random(292), {}
        for _ in range(20000):
            o = (rnd.uniform(-80, 80), rnd.uniform(-180, 180))
            d = (max(-85, min(85, o[0] + rnd.gauss(0, 12))), o[1] + rnd.gauss(0, 20)) if rnd.random() < .98 else o
            f = rnd.uniform(-.2, 1.2)
            at = (max(-89, min(89, o[0] + (d[0] - o[0]) * f + rnd.gauss(0, 1.5))),
                  o[1] + (d[1] - o[1]) * f + rnd.gauss(0, 1.5))
            alt = rnd.choice((None, 800, 9999, 10000, 35000))
            route = {"origin_icao": "AAAA", "destination_icao": "BBBB", "origin_lat": o[0], "origin_lon": o[1],
                     "destination_lat": d[0], "destination_lon": d[1]}
            leg, verdict, _ = rc.choose_leg([("AAAA", "BBBB", None)], lambda c: {
                "lat": route[("origin" if c == "AAAA" else "destination") + "_lat"],
                "lon": route[("origin" if c == "AAAA" else "destination") + "_lon"], "tz": None},
                at[0], at[1], alt, 90.0, profile=rc.SCHEDULE)
            got = adsbdb.choose(route, None, at[0], at[1], alt)
            self.assertEqual(got[1] == adsbdb.PLAUSIBLE, verdict == rc.PLAUSIBLE, (route, at, alt))
            seen[leg["route_check_rule"]] = seen.get(leg["route_check_rule"], 0) + 1
            if got[0]:
                self.assertEqual(got[0]["route_check_rule"], leg["route_check_rule"])
                self.assertEqual(got[0]["route_time_check"], leg["route_time_check"])
        for rule in ("near_an_end", "off_great_circle", "past_end", "low_far_from_ends", "on_route", "same_airport"):
            self.assertGreater(seen.get(rule, 0), 50, seen)             # every rule was exercised


if __name__ == "__main__":
    unittest.main()
