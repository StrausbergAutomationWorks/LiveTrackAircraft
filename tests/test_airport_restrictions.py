"""Airport restrictions outside Russia (backlog 393): which notices are a closure, which were planned, and each source's reader.

Notices marked REAL are as published on 2026-12-18; the others are written here in the same forms.
"""
import asyncio
import datetime as dt
import json
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import load, source  # noqa: E402

if "aiohttp" not in sys.modules:
    sys.modules["aiohttp"] = types.SimpleNamespace(
        ClientError=type("ClientError", (Exception,), {}), ClientHttpProxyError=type("P", (Exception,), {}),
        ClientTimeout=lambda total: total)

R = load("notam_rules")
S = load("notam_sources")
M = load("notam_marker")
UTC = dt.UTC
NOW = dt.datetime(2026, 12, 18, 22, 0, tzinfo=UTC)


def at(**kw):
    return NOW + dt.timedelta(**kw)


def notice(text="AD CLSD", key="gb:C1/26", start=None, end=None, **kw):
    return R.Notice("gb", "gb", kw.pop("code", "EGPH"), key, text, start or at(hours=-1), end or at(hours=3), **kw)


FULL = [
    "AD CLSD", "AD CLSD.", "AIRPORT CLOSED", "AD AP CLSD", "AD IS TEMPORARILY CLOSED DUE TO DRONE ACTIVITY",
    "AD CLSD DUE TO MIL ACTIVITY", "AD CLSD TO ALL FLIGHTS DUE TO SECURITY", "AD CLSD TO ALL TFC", "AD CLSD FOR CIV TFC",
    "AD CLSD TO CIVIL ACFT", "AD CLSD TO ACFT MOV DUE DISABLED ACFT ON RWY", "DUE TO BALLOONS AD CLSD", "EPLB AD CLSD DUE TO STATE SECURITY",
    "AD CLSD EXC MEDEVAC", "AD CLSD EXC EMERG AND SAR FLT", "AD CLSD EXC MIL AND STATE ACFT", "JFK AD AP CLSD EXC EMERG ACFT",
    "AD CLOSED, HELIMED MAY STILL OPR FM THE HEL EMERG SERVICES BASES.", "AD CLSD DUE SNOW REMOVAL", "AD CLSD FOR SECURITY REASONS",
    # a ban on arrivals or departures (2026-12-20)
    "ARRIVAL FLIGHTS TO EYKA CTR/TMA PROHIBITED DUE TO UNIDENTIFIED OBJECTS FLIGHTS",  # REAL, Kaunas, 2026-12-19
    "ALL ARR AND DEP SUSPENDED DUE TO DRONE ACTIVITY", "DEPARTURES FROM EYVI AD ARE SUSPENDED", "ARR PROHIBITED EXC EMERG ACFT",
    "LANDINGS AT THE AD NOT PERMITTED DUE TO BALLOONS", "INBOUND TFC TO EPWA TMA SUSPENDED", "TKOF PROHIBITED",
]
PARTIAL = [
    "LAX AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR CTC ATLANTIC AVIATION 310-258-9884",  # REAL
    "HNL AD AP CLSD TO V-22 VTOL", "HNL AD AP CLSD TO F-35 VTOL",  # REAL
    "AD CLSD TO NON-SCHEDULED TFC. ATS SHALL BE TACTICALLY MANAGED TO ACCOMMODATE PLANNED MOVEMENTS.",  # REAL
    "AD CLSD TO FLT OPS, EXC IN CASES WHERE FLIGHT OPS ARE PERMITTED, SUBJECT TO OBTAINING PRIOR AUTHORIZATION BY PHONE",  # REAL
    "AD CLSD TO ACFT WITH WINGSPAN GREATER THAN 213FT", "AD CLSD FOR VFR FLT", "AD CLSD TO TRAINING FLIGHTS", "AD CLSD EXC PPR",
    "AD CLSD EXC SKED FLT", "AD CLSD EXC MIL ACFT WITH PPR", "AD CLSD BTN 2300-0500", "AD CLSD TO ACFT REQUIRING A LICENSED AD",
    "AD CLSD 24 DEC. AD CLSD 25 DEC.", "AD CLSD TO HEL", "AD CLSD TO SOMETHING NEW", "AD CLSD FOR ACFT ABOVE 5700KG MTOW",
    "ARRIVAL FLIGHTS TO EYKA CTR/TMA PROHIBITED FOR VFR FLIGHTS", "VFR ARR PROHIBITED", "GA DEP NOT PERMITTED",
    "ARR PROHIBITED EXC SKED FLT", "ARR PROHIBITED TO ACFT ABOVE 5700KG MTOW",
]
NOT_CLOSED = [
    "AD CONTROL TWR CLSD.", "TWY P CLSD.", "RWY 05/23 CLOSED.", "AD OPR HR: 24 0900-1500, 25 26 CLSD",  # REAL
    "AD NOT AVBL TO VISITING ACFT.", "FLOATPLANE RAMP NOT AVBL", "NO WINTER MAINT",  # REAL
    "DEP RWY 24 NOT AVBL", "ARR FM RWY 06 PROHIBITED", "LDG ON RWY 08 PROHIBITED", "TKOF FROM INTERSECTION B PROHIBITED",
    "ARR ROUTE KUN1A NOT AVBL", "DEPARTURE PROCEDURES SUSPENDED",
]


class Words(unittest.TestCase):
    def test_full(self):
        for text in FULL:
            self.assertEqual(R.closure(text), R.FULL, text)

    def test_partial(self):
        for text in PARTIAL:
            self.assertEqual(R.closure(text), R.PARTIAL, text)

    def test_not_a_closure(self):
        for text in NOT_CLOSED:
            self.assertIsNone(R.closure(text), text)

    def test_the_kaunas_arrival_ban_is_drawn_red(self):  # REAL: A8818, missed by 0.1.15 and 0.1.16
        n = R.Notice("lt", "lt", "EYKA", "lt:A8818/26",
                     "ARRIVAL FLIGHTS TO EYKA CTR/TMA PROHIBITED DUE TO UNIDENTIFIED OBJECTS FLIGHTS",
                     dt.datetime(2026, 12, 19, 3, 49, tzinfo=UTC), dt.datetime(2026, 12, 19, 4, 44, tzinfo=UTC), estimated=True)
        self.assertFalse(R.planned(n))
        state = R.Ledger().sort([n], dt.datetime(2026, 12, 19, 4, 12, tzinfo=UTC))
        self.assertEqual(state["active"][("lt", "EYKA")].kind, R.CLOSURE)
        self.assertEqual((state["planned"], state["partial"]), ([], []))


class Planned(unittest.TestCase):
    def test_what_the_notice_says(self):
        for text in ("AD CLSD DUE COMMISSIONING AND TESTING OF NEW AD GND LGT SYSTEMS", "AD CLSD DUE TO WIP", "AD CLSD FOR MAINT",
                     "AD CLSD DUE TO RWY RESURFACING", "AD CLSD CHRISTMAS HOLIDAY", "AD CLSD DLY"):
            self.assertTrue(R.planned(notice(text)), text)
        for text in ("AD CLSD DUE TO WINTER STORM", "AD CLSD DUE SNOW REMOVAL", "AD CLSD DUE TO ACCIDENT", "AD CLSD DUE EMERG MAINT",
                     "AD CLSD DUE TO SECURITY EVENT", "AD CLSD"):
            self.assertFalse(R.planned(notice(text)), text)

    def test_an_airport_closing_for_the_night(self):  # REAL, announced 13 and 11 minutes before
        for text in ("BOURNEMOUTH CTR/ATZ DEACTIVATED. AD CLSD. NATIONAL POLICE AIR SERVICE FLIGHTS MAY TAKE PLACE",
                     "SOUTHEND CTA/CTR/ATZ DEACTIVATED. AD CLSD. ATS NOT AVBL."):
            self.assertEqual(R.closure(text), R.FULL)
            self.assertTrue(R.planned(notice(text, issued=at(hours=-1, minutes=-11))), text)

    def test_a_timetable_or_no_end_at_all(self):
        self.assertTrue(R.planned(notice(schedule="DAILY 2300-0500")))
        self.assertTrue(R.planned(notice(permanent=True)))

    def test_issued_a_day_ahead(self):
        self.assertTrue(R.planned(notice(issued=at(hours=-25), start=at(hours=-1))))
        self.assertFalse(R.planned(notice(issued=at(hours=-24), start=at(hours=-1))))

    def test_seen_a_day_ahead_is_remembered_over_a_restart(self):
        n = notice(start=at(hours=30), end=at(hours=40))
        ledger = R.Ledger()
        self.assertEqual(ledger.sort([n], NOW)["active"], {})
        self.assertTrue(ledger.changed)
        again = R.Ledger(json.loads(json.dumps(ledger.kept)))
        state = again.sort([n], at(hours=31))
        self.assertEqual((state["active"], state["planned"]), ({}, ["EGPH"]))

    def test_seen_a_few_hours_ahead_is_not_planned(self):
        n = notice(start=at(hours=10), end=at(hours=20))
        ledger = R.Ledger()
        ledger.sort([n], NOW)
        self.assertIn(("gb", "EGPH"), ledger.sort([n], at(hours=11))["active"])

    def test_the_replacement_of_a_planned_one_is_planned(self):
        ledger = R.Ledger()
        ledger.sort([notice("AD CLSD DUE WIP")], NOW)
        new = notice("AD CLSD", key="gb:C2/26", replaces="gb:C1/26")
        self.assertEqual(ledger.sort([new], NOW)["active"], {})
        self.assertIn("gb:C2/26", ledger.kept)

    def test_the_ledger_forgets(self):
        ledger = R.Ledger()
        ledger.sort([notice("AD CLSD DUE WIP")], NOW)
        ledger.sort([], at(days=8))
        self.assertEqual(ledger.kept, {})


class InForce(unittest.TestCase):
    def state(self, *notices, now=NOW):
        return R.Ledger().sort(list(notices), now)

    def test_only_now(self):
        self.assertEqual(self.state(notice(start=at(hours=1)))["active"], {})
        self.assertEqual(self.state(notice(end=NOW))["active"], {})
        self.assertEqual(len(self.state(notice())["active"]), 1)

    def test_an_estimated_end_holds_until_withdrawn_then_lapses(self):
        n = notice(end=at(hours=-2), estimated=True)
        self.assertEqual(len(self.state(n)["active"]), 1)
        self.assertEqual(self.state(n, now=at(hours=47))["active"], {})

    def test_partial_and_planned_are_counted_apart(self):
        s = self.state(notice("AD CLSD TO HEL"), notice("AD CLSD DUE WIP", key="x", code="EGFF"))
        self.assertEqual((s["active"], s["partial"], s["planned"]), ({}, ["EGPH"], ["EGFF"]))

    def test_a_closure_beats_a_ground_stop(self):
        stop = notice("thunderstorms", key="g", start=at(hours=-5), kind=R.GROUND_STOP)
        for order in ((stop, notice()), (notice(), stop)):
            self.assertEqual(self.state(*order)["active"][("gb", "EGPH")].kind, R.CLOSURE)


FAA = [  # LAX as published; the rest in the same shape, the keys the FAA page's own code reads
    {"airportId": "LAX", "groundStop": None, "airportClosure": None, "freeForm": {
        "id": "a1", "startTime": "2026-05-27T18:26:00Z", "endTime": "2027-05-28T16:00:00Z", "issuedDate": "2026-05-27T18:26:00Z",
        "simpleText": "!LAX 05/277 LAX AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR CTC ATLANTIC AVIATION 310-258-9884 OR "
                      "SIGNATURE AVIATION 310-410-9605 2605271826-2705281600", "text": "TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR"}},
    {"airportId": "DCA", "airportClosure": {"id": "b2", "startTime": "2026-12-18T20:00:00Z", "endTime": "2026-12-19T03:00:00Z",
                                            "issuedDate": "2026-12-18T19:58:00Z", "simpleText": None, "text": ""}},
    {"airportId": "EWR", "groundStop": {"id": "c3", "impactingCondition": "THUNDERSTORMS", "startTime": "2026-12-18T21:10:00Z",
                                        "endTime": "2026-12-18T23:30:00Z"}},
    {"airportId": "BUF", "deicing": {"id": "d4"}, "groundDelay": {"id": "e5"}},
]


class Faa(unittest.TestCase):
    def setUp(self):
        self.n = {x.code: x for x in S.parse_faa(json.dumps(FAA).encode())}

    def test_lax_is_not_closed(self):
        self.assertEqual(R.closure(self.n["LAX"].text), R.PARTIAL)
        self.assertNotIn("2605271826", self.n["LAX"].text)
        self.assertTrue(self.n["LAX"].text.startswith("LAX AD AP CLSD TO NON SKED"))
        self.assertEqual(self.n["LAX"].end.year, 2027)

    def test_a_full_closure_and_a_ground_stop(self):
        s = R.Ledger().sort(list(self.n.values()), NOW)
        self.assertEqual({k[1]: v.kind for k, v in s["active"].items()}, {"DCA": R.CLOSURE, "EWR": R.GROUND_STOP})
        self.assertEqual(self.n["EWR"].text, "thunderstorms")

    def test_delays_and_deicing_are_nothing(self):
        self.assertNotIn("BUF", self.n)

    def test_another_shape_is_an_error(self):
        with self.assertRaises(ValueError):
            S.parse_faa(b'{"error": "down"}')


def ca(location, raw):
    return {"type": "notam", "pk": "1", "location": location, "text": json.dumps({"raw": raw, "english": None, "french": None})}


class Canada(unittest.TestCase):
    RAW = ("(D5695/26 NOTAMR D5690/26\nQ) CZYZ/QFALC/IV/NBO/A/000/999/4341N07938W005\nA) CYYZ B) 2612182144 C) 2612191930EST\n"
           "E) AD CLSD DUE FREEZING RAIN\nFR:\nAD FERME)")

    def parse(self, *rows, messages=()):
        return S.parse_canada(json.dumps({"meta": {"messages": list(messages)}, "data": list(rows)}).encode())

    def test_a_notice(self):
        (n,), unknown = self.parse(ca("CYYZ", self.RAW))
        self.assertEqual((n.code, n.text, n.estimated, n.key, n.replaces, unknown),
                         ("CYYZ", "AD CLSD DUE FREEZING RAIN", True, "ca:D5695/26", "ca:D5690/26", []))
        self.assertEqual(n.start, dt.datetime(2026, 12, 18, 21, 44, tzinfo=UTC))

    def test_no_end_and_a_schedule(self):
        (n,), _ = self.parse(ca("CYTZ", "(F0001/26 NOTAMN\nQ) CZYZ/QFALT/IV/B/A/0/9/4X\nA) CYTZ B) 2612071623\nE) FLOATPLANE RAMP NOT AVBL)"))
        self.assertIsNone(n.end)
        (n,), _ = self.parse(ca("CYTZ", "(F0002/26 NOTAMN\nQ) X\nA) CYTZ B) 2612071623 C) 2612081623\nD) 0300-1100 DLY\nE) AD CLSD)"))
        self.assertEqual((n.schedule, n.text), ("0300-1100 DLY", "AD CLSD"))

    def test_an_unknown_code_empties_the_batch_and_is_asked_again_without_it(self):
        asked = []

        async def get(session, url, headers=None):
            asked.append(url)
            if "CRHA" in url:
                body = {"meta": {"messages": [{"type": "error", "message": "alpha.geomInvalid", "details": ["CRHA"]}]}, "data": []}
            else:
                body = {"meta": {"messages": []}, "data": [ca("CYYZ", self.RAW)]}
            return 200, json.dumps(body).encode(), {}

        async def run(fn, *args):
            return fn(*args)

        old, S._get = S._get, get
        try:
            feed = S.make("ca", ["CRHA", "CYYZ"])
            asyncio.run(feed.read(None, run, NOW))
        finally:
            S._get = old
        self.assertEqual((len(asked), len(feed.notices)), (2, 1))
        self.assertNotIn("CRHA", asked[1])


UK = """<?xml version="1.0"?><Pib><Notam><Series>C</Series><Number>7001</Number><Year>26</Year><Type>N</Type>
<ItemA>{a}</ItemA>{more}<StartValidity>2612242100</StartValidity><EndValidity>2612260500</EndValidity>
<ItemD>24 2100-2359</ItemD><ItemE>AD CLSD, AUTO MET OBS
UNVERIFIED.</ItemE><NotamStoreDate>161220261203</NotamStoreDate></Notam></Pib>"""


class Uk(unittest.TestCase):
    def test_a_notice(self):
        (n,) = S.parse_uk(UK.format(a="EGFF", more="").encode())
        self.assertEqual((n.code, n.key, n.text), ("EGFF", "gb:C7001/26", "AD CLSD, AUTO MET OBS UNVERIFIED."))
        self.assertEqual(n.issued, dt.datetime(2026, 12, 16, 12, 3, tzinfo=UTC))
        self.assertTrue(R.planned(n))

    def test_one_for_several_places_is_not_an_airports(self):
        self.assertEqual(S.parse_uk(UK.format(a="EGPX", more="<ItemA>EGTT</ItemA>").encode()), [])

    def test_another_page_is_an_error(self):
        with self.assertRaises(ValueError):
            S.parse_uk(b"<html><body>Maintenance</body></html>")


ROW = ('<table class="x" border="0"><tbody><tr><td><p>+</p></td><td><span><p>{e}</p></span><div><p><b><span>FROM: </span></b>'
       '<span>{b}</span><span><b> \n TO:\n </b>{c}\n ({id})\n </span>{d}</p></div></td></tr></tbody></table>')


def bulletin(*rows):
    return ('<h3><span><a name="EYVI"></a>EYVI\n - \n VILNIUS/INTERNATIONAL</span></h3>' + "".join(rows)
            + '<h3><span><a name="EYZA"></a>EYZA - ZARASAI</span></h3>NIL<a name="EN-ROUTE"></a><h2><span>EN-ROUTE</span></h2>'
            + ROW.format(e="AD CLSD IN THE EN-ROUTE PART", b="18DEC26 2000", c="18DEC26 2300", id="A0009/26", d="")).encode("iso-8859-1")


class Bulletin(unittest.TestCase):
    parse = staticmethod(S.parse_bulletin("lt"))

    def test_a_notice(self):
        (n,) = self.parse(bulletin(ROW.format(e="AD CLSD DUE TO</p><p>BALLOONS. CTC FROM: +370 5 273", b="18DEC26 1719", c="18DEC26 2359 EST", id="A7500/26", d="")))
        self.assertEqual((n.code, n.key, n.estimated), ("EYVI", "lt:A7500/26", True))
        self.assertEqual(n.text, "AD CLSD DUE TO BALLOONS. CTC FROM: +370 5 273")
        self.assertEqual(n.start, dt.datetime(2026, 12, 18, 17, 19, tzinfo=UTC))

    def test_a_schedule_and_a_permanent_one(self):
        (a, b) = self.parse(bulletin(ROW.format(e="AD CLSD", b="25OCT26 1000", c="28MAR27 1400", id="A0001/26", d=" SCHEDULE: DAILY 1000-1400"),
                                     ROW.format(e="AD CLSD", b="25OCT26 1000", c="PERM", id="A0002/26", d="")))
        self.assertEqual(a.schedule, "DAILY 1000-1400")
        self.assertTrue(b.permanent)

    def test_the_en_route_part_is_not_the_last_airports(self):
        self.assertEqual(self.parse(bulletin()), [])

    def test_another_page_is_an_error(self):
        with self.assertRaises(ValueError):
            self.parse(b"<html>Service unavailable</html>")


class Reading(unittest.TestCase):
    def read(self, feed, status, body, headers, now=NOW):
        async def get(session, url, sent=None):
            self.sent = sent
            return status, body, headers

        async def run(fn, *args):
            return fn(*args)

        old, S._get = S._get, get
        try:
            asyncio.run(feed.read(None, run, now))
        finally:
            S._get = old

    def test_unchanged_keeps_the_answer_and_a_frozen_file_fails(self):
        feed = S.make("lt", ["EYVI"])
        page = bulletin(ROW.format(e="AD CLSD", b="18DEC26 1719", c="18DEC26 2359", id="A0001/26", d=""))
        head = {"Last-Modified": "Fri, 18 Dec 2026 21:02:26 GMT", "ETag": '"x"'}
        self.read(feed, 200, page, head)
        self.read(feed, 304, b"", head)
        self.assertEqual((self.sent, len(feed.notices)), ({"If-None-Match": '"x"'}, 1))
        with self.assertRaises(S.ReadFailed):
            self.read(feed, 304, b"", head, now=at(hours=3))

    def test_a_changed_page_is_a_failed_read_not_an_empty_one(self):
        for country, body in (("us", b"<html>"), ("ca", b"{}"), ("gb", b"nope"), ("fi", b"nope")):
            with self.assertRaises(S.ReadFailed, msg=country):
                self.read(S.make(country, ["X"]), 200, body, {})


class Marker(unittest.TestCase):
    AIRPORT = M.Airport("EWR", "Newark Liberty International Airport", 40.6925, -74.1687)

    def test_closed_is_red_and_a_ground_stop_amber(self):
        stop = R.Notice("us", "us", "EWR", "k", "thunderstorms", at(hours=-1), at(hours=1), estimated=True, kind=R.GROUND_STOP)
        a, b = M.attributes(self.AIRPORT, notice(), UTC), M.attributes(self.AIRPORT, stop, UTC)
        self.assertEqual((a["marker_color"], a["restriction"]), ("#C62828", "closed"))
        self.assertEqual((b["marker_color"], b["restriction_scope"]), ("#F9A825", "ground_stop"))
        self.assertEqual(M.name(self.AIRPORT, stop), "Newark Liberty International Airport: ground stop")

    def test_the_map_contract_and_the_russian_entry_agree(self):
        ru = source("ru_notices.py")
        for key in ("map_layer", "marker_group", "marker_group_label", "marker_shape", "marker_ring_color"):
            self.assertIn('"%s": "%s"' % (key, M.attributes(self.AIRPORT, notice(), UTC)[key]), ru)

    def test_the_click_text(self):
        t = M.click_text(self.AIRPORT, notice("AD CLSD DUE X", estimated=True), UTC)["text"]
        self.assertEqual(t, "Closed\nSince 21:00 on 18 December\nUntil 01:00 on 19 December (estimated)\n\nThe notice: AD CLSD DUE X\n\n"
                            "From NATS, the UK's notice service. Not an official version, and not for flight planning.")

    def test_every_country_has_credit_and_links_that_are_https(self):
        self.assertEqual(S.COUNTRIES, ("us", "ca", "gb", "fi", "ee", "lv", "lt", "pl", "de", "dk", "ro", "md", "il"))
        for credit in S.CREDIT.values():
            self.assertIn("https://", credit[0])
            self.assertTrue(credit[3].startswith("https://"))


class Table(unittest.TestCase):
    def test_one_row_per_airport_and_none_of_russias(self):
        rows = json.loads(source("restriction_airports.json"))["airports"]
        labels = [(r[1] or r[0]).lower() for r in rows]
        self.assertEqual(len(set(labels)), len(labels))
        self.assertEqual({r[5] for r in rows}, set(S.COUNTRIES))
        self.assertFalse({x.upper() for x in labels} & set(load("ru_airports").AIRPORTS))
        self.assertTrue({"LAX", "EWR", "YYZ", "LHR", "HEL", "TLL", "RIX", "VNO", "LUZ", "RZE", "FRA", "CPH", "OTP", "RMO", "TLV"} <= {r[1] for r in rows})

    def test_the_dialog_names_every_country(self):
        names = json.loads(source("strings.json"))["selector"]["restriction_country"]["options"]
        self.assertEqual(tuple(names), S.COUNTRIES)


if __name__ == "__main__":
    unittest.main()
