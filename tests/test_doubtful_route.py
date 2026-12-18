"""A filed route that fits and is still probably wrong is not published (backlog 392, 2026-12-17).

Three signs, route_check.why_doubtful: the aircraft flies under its own registration, or the call sign has four or more destinations on file and the flight is in no
published time window, or flying by way of the aircraft is over 12% longer than the leg. The aircraft then carries
`route_check: doubtful` and the reason, never `implausible` (the word behind "New route < 24hrs old").
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_new_route as nr  # noqa: E402
from _load import load  # noqa: E402

rc = load("route_check")
LEGS4 = [("KDEN", "KALB", 9), ("KALB", "KDEN", 5), ("KDEN", "KSAN", 3), ("KDEN", "KSJC", 2)]


def port(ident, lat, lon, tz="UTC"):
    return {"ident": ident, "name": ident, "lat": lat, "lon": lon, "tz": tz}


# AAAA to BBBB is 20 degrees along the equator, 2,224 km. DDDD2 is a second code of DDDD's airport.
PORTS = {"AAAA": port("AAAA", 0.0, 0.0), "BBBB": port("BBBB", 0.0, 20.0), "CCCC": port("CCCC", 5.0, 20.0),
         "DDDD": port("DDDD", 9.0, 20.0), "DDDD2": port("DDDD", 9.0, 20.0), "EEEE": port("EEEE", 14.0, 20.0)}


def pick(legs, lat, lon, course=90.0, times=None, now=None, ports=PORTS, callsign="ABC123", registration="N1AB"):
    """choose_leg, then why_doubtful on its answer, as the coordinator does."""
    leg, verdict, _ = rc.choose_leg(legs, ports.get, lat, lon, 35000.0, course, profile=rc.FILED, now=now, times=times)
    return leg, verdict, rc.why_doubtful(leg, verdict, legs, ports.get, lat, lon, callsign, registration)


class ManyDestinations(unittest.TestCase):
    THREE = [("AAAA", "BBBB", 9), ("AAAA", "CCCC", 5), ("AAAA", "DDDD", 3)]
    FOUR = THREE + [("AAAA", "EEEE", 1)]
    NOON = 1_797_422_400                                                   # 2026-12-16 12:00 UTC
    WINDOW = {("AAAA", "BBBB"): {"d": [600, 90, "s", 9], "a": [760, 90, "s", 9]}}   # 10:00-11:30, 12:40-14:10
    GONE = {("AAAA", "BBBB"): {"d": [60, 90, "s", 9], "a": [220, 90, "s", 9]}}      # 01:00-02:30, 03:40-05:10

    def test_three_are_few_and_four_are_many(self):
        self.assertIsNone(pick(self.THREE, 0.0, 10.0)[2])
        self.assertEqual(pick(self.FOUR, 0.0, 10.0)[2], rc.MANY_DESTINATIONS)

    def test_a_published_window_settles_it(self):
        leg, _, why = pick(self.FOUR, 0.0, 10.0, times=self.WINDOW, now=self.NOON)
        self.assertEqual((leg["destination_icao"], leg["route_time_check"]), ("BBBB", rc.IN_WINDOW))
        self.assertIsNone(why)

    def test_outside_the_window_does_not(self):
        leg, _, why = pick(self.FOUR, 0.0, 10.0, times=self.GONE, now=self.NOON)
        self.assertEqual(leg["route_time_check"], rc.OUTSIDE_WINDOW)
        self.assertEqual(why, rc.MANY_DESTINATIONS)

    def test_destinations_are_counted_not_legs(self):
        legs = [(dep, "BBBB", 2) for dep in ("AAAA", "CCCC", "DDDD", "EEEE")] + [("BBBB", "AAAA", 1)]
        self.assertIsNone(pick(legs, 0.0, 10.0)[2])

    def test_two_codes_of_one_airport_are_one_destination(self):
        self.assertIsNone(pick(self.THREE + [("AAAA", "DDDD2", 1)], 0.0, 10.0)[2])

    def test_an_unknown_airport_counts_by_its_code(self):
        self.assertEqual(pick(self.THREE + [("AAAA", "ZZZZ", 1)], 0.0, 10.0)[2], rc.MANY_DESTINATIONS)

    def test_it_holds_near_an_end_too(self):
        leg, _, why = pick(self.FOUR, 0.0, 0.5)
        self.assertEqual((leg["route_check_rule"], why), ("near_an_end", rc.MANY_DESTINATIONS))


class LongWayRound(unittest.TestCase):
    ONE = [("AAAA", "BBBB", 9)]

    def test_the_limit_is_12_percent(self):
        for lat, want in ((0.0, None), (4.1, None), (4.4, rc.LONG_WAY_ROUND)):
            with self.subTest(lat):
                leg, verdict, why = pick(self.ONE, lat, 4.0)
                self.assertEqual((verdict, leg["route_check_rule"]), (rc.PLAUSIBLE, "on_route"))   # inside the 25% limit, all three
                extra = (rc._hav_km(0, 0, lat, 4) + rc._hav_km(lat, 4, 0, 20)) / rc._hav_km(0, 0, 0, 20) - 1
                self.assertEqual(extra > 0.12, want is not None)
                self.assertLess(abs(extra - 0.12), 0.01 if lat else 1)                             # and close to the limit
                self.assertEqual(why, want)

    def test_near_an_end_it_says_nothing(self):
        ports = {"AAAA": port("AAAA", 0.0, 0.0), "BBBB": port("BBBB", 0.0, 2.0)}
        leg, _, why = pick(self.ONE, 0.8, 1.0, ports=ports)                     # 222 km leg, 28% further by way of it
        self.assertEqual(leg["route_check_rule"], "near_an_end")
        self.assertIsNone(why)

    def test_a_window_does_not_excuse_it(self):
        _, _, why = pick(self.ONE, 4.4, 4.0, times=ManyDestinations.WINDOW, now=ManyDestinations.NOON)
        self.assertEqual(why, rc.LONG_WAY_ROUND)

    def test_the_flight_it_came_from(self):
        """IFL521, 2026-12-17: shown El Paso to Pontiac while over upper Michigan."""
        ports = {"KELP": port("KELP", 31.807, -106.378), "KPTK": port("KPTK", 42.666, -83.420)}
        leg, verdict, why = pick([("KELP", "KPTK", 218)], 45.481, -87.628, course=116.7, ports=ports)
        self.assertEqual((verdict, leg["route_check_rule"], why), (rc.PLAUSIBLE, "on_route", rc.LONG_WAY_ROUND))

    def test_no_coordinates_is_no_test(self):
        leg, verdict, why = pick(self.ONE, 4.4, 4.0, ports={})
        self.assertEqual((verdict, why), (rc.UNCHECKED, None))


class TailNumber(unittest.TestCase):
    ONE = [("AAAA", "BBBB", 9)]

    def test_what_is_a_tail_number(self):
        for cs, reg in (("N5623E", None), ("N1", None), ("N12345", "N12345"), ("n870ae", None), (" N20BQ ", None), ("LN265CM", "N265CM"),
                        ("TN321LN", None), ("CFKCA", "C-FKCA"), ("C-FKCA", "C-FKCA"), ("GABCD", "G-ABCD")):
            with self.subTest(cs):
                self.assertTrue(rc.is_tail_number(cs, reg))

    def test_what_is_not(self):
        for cs, reg in (("AAL2158", "N732US"), ("EJA868", "N868QS"), ("NASH21", "N319NV"), ("RCH691", "05-5140"), ("TROY329", "N123AB"), ("CFKCA", None),
                        ("CFKCA", "C-GEPW"), ("NKS123", "N1AB"), ("N0123", None), ("N12ABC", None), ("N9HBHS", None), ("VFR", "N1AB"), ("", ""), (None, None), ("", None)):
            with self.subTest(cs):
                self.assertFalse(rc.is_tail_number(cs, reg))

    def test_it_never_has_a_filed_route(self):
        self.assertIsNone(pick(self.ONE, 0.0, 10.0)[2])
        self.assertEqual(pick(self.ONE, 0.0, 10.0, callsign="N5623E")[2], rc.TAIL_NUMBER)
        self.assertEqual(pick(self.ONE, 0.0, 10.0, callsign="CFKCA", registration="C-FKCA")[2], rc.TAIL_NUMBER)

    def test_not_in_a_window_nor_to_one_airport_nor_first_for_another_reason(self):
        day = {"times": ManyDestinations.WINDOW, "now": ManyDestinations.NOON}
        self.assertEqual(pick(self.ONE, 0.0, 10.0, callsign="N5623E", **day)[2], rc.TAIL_NUMBER)
        self.assertEqual(pick([("AAAA", "AAAA", 50)], 0.0, 0.5, callsign="N5623E")[2], rc.TAIL_NUMBER)
        self.assertEqual(pick(ManyDestinations.FOUR, 0.0, 10.0, callsign="N5623E")[2], rc.TAIL_NUMBER)

    def test_one_that_does_not_fit_is_not_new_either(self):
        leg, verdict, why = pick(self.ONE, 30.0, 10.0, callsign="N5623E")
        self.assertEqual((verdict, why), (rc.IMPLAUSIBLE, rc.TAIL_NUMBER))
        self.assertIsNone(pick(self.ONE, 30.0, 10.0)[2])                       # an airline's still says "New route"


class Published(unittest.TestCase):
    """_record itself, for SWA1639 over Illinois (test_new_route.Record)."""

    record, routes_in = nr.Record.record, nr.Record.routes_in

    def test_a_doubtful_route_leaves_only_why(self):
        for current in (True, False):
            rec = self.record(LEGS4, current)
            self.assertEqual(self.routes_in(rec), {"route_check": "doubtful", "route_check_rule": "many_destinations",
                                                   "route_time_check": "no_times", "route_candidates": 4})
            self.assertEqual(rec["callsign"], "SWA1639")

    def test_a_tail_number_leaves_only_why(self):
        """Through _record: the observation's own call sign and registration reach the rule."""
        real = nr.coordinator.Observation
        fits, far = [("KALB", "KDEN", 1)], [("KSJC", "KSAN", 900)]
        for reg, legs, want in (("SWA-1639", fits, "tail_number"), ("SWA-1639", far, "tail_number"), ("N8652B", fits, None), ("N8652B", far, None)):
            nr.coordinator.Observation = lambda reg=reg, **kw: real(registration=reg, **kw)
            try:
                got = self.routes_in(self.record(legs, True))
            finally:
                nr.coordinator.Observation = real
            with self.subTest(reg=reg, legs=legs):
                if want:
                    self.assertEqual(got, {"route_check": "doubtful", "route_check_rule": want, "route_time_check": "no_times",
                                           "route_candidates": 1})
                else:
                    self.assertEqual(got["route_check"], "plausible" if legs is fits else "implausible")

    def test_it_never_says_new_route(self):
        self.assertNotEqual(rc.DOUBTFUL, rc.IMPLAUSIBLE)
        self.assertNotEqual(self.record(LEGS4, True)["route_check"], "implausible")

    def test_no_leg_that_fits_still_says_new_route(self):
        far = [("KSJC", "KSAN", 9), ("KSAN", "KSJC", 5), ("KSJC", "KPHX", 2), ("KSAN", "KLAS", 1), ("KSJC", "KLAX", 1)]
        more = {"KPHX": port("KPHX", 33.43, -112.01), "KLAS": port("KLAS", 36.08, -115.15), "KLAX": port("KLAX", 33.94, -118.41)}
        self.assertEqual(self.record(far, True, airports={**nr.AIRPORTS, **more})["route_check"], "implausible")

    def test_adsbdb_is_not_asked_in_its_place(self):
        asked = []

        class Client:
            def route(self, callsign, _now):
                asked.append(callsign)

        class WithClient(nr.coordinator.AircraftCoordinator):
            def __setattr__(self, name, value):
                object.__setattr__(self, name, Client() if name == "adsbdb" else value)

        real, nr.coordinator.AircraftCoordinator = nr.coordinator.AircraftCoordinator, WithClient
        try:
            self.assertEqual(self.record(LEGS4, True)["route_check"], "doubtful")
            self.assertEqual(asked, [])
            self.record([], True)
            self.assertEqual(asked, ["SWA1639"])                               # the stand-in works
        finally:
            nr.coordinator.AircraftCoordinator = real


if __name__ == "__main__":
    unittest.main()
