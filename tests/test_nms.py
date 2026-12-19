"""The NOTAM Management Service's reader, and the closures an airport announces about its own nights and holidays (backlog 393).

Notices marked REAL are as the service's test system held them on 2026-12-19; the others are written here in the same form.
"""
import asyncio
import datetime as dt
import gzip
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import load, source  # noqa: E402

if "aiohttp" not in sys.modules:
    sys.modules["aiohttp"] = types.SimpleNamespace(
        ClientError=type("ClientError", (Exception,), {}), ClientHttpProxyError=type("P", (Exception,), {}),
        ClientTimeout=lambda total: total)

R = load("notam_rules")
S = load("notam_sources")
M = load("notam_marker")
N = load("nms")
UTC = dt.UTC
NOW = dt.datetime(2026, 12, 19, 22, 0, tzinfo=UTC)
CODES = {"EPLB": "pl", "EPRZ": "pl", "ETNL": "de", "EKEB": "dk"}


def z(text):
    return dt.datetime.fromisoformat(text + ":00+00:00")


def bare(start, end, issued=None, longitude=21.0, text="AD CLSD", **kw):
    return R.Notice("nms", "pl", "EPLB", "nms:a", text, z(start), z(end), issued=z(issued) if issued else None,
                    longitude=longitude, **kw)


def feature(number, text="AD CLSD", code="EPLB", kind="N", ref="", account="EPWWYNYX", **more):
    head = "%s NOTAM%s%s" % (number, kind, " " + ref if ref else "")
    return {"type": "Feature", "properties": {"coreNOTAMData": {"notamEvent": {"scenario": "6000"}, "notam": {
        "id": "NMS_ID_1", "number": number, "type": kind, "issued": "2026-12-19T21:00:00Z", "location": code, "accountId": account,
        "effectiveStart": "2026-12-19T21:00:00Z", "effectiveEnd": "2026-12-20T02:00:00Z", "text": text, "icaoLocation": code,
        **more}, "notamTranslation": [{"type": "ICAO", "formattedText": head + "\nQ) EPWW/QFALC\nA) " + code}]}}}


class Nights(unittest.TestCase):
    def test_gibraltar(self):  # REAL
        n = bare("2026-12-19T20:52", "2026-12-20T08:45", "2026-12-19T20:10", longitude=-5.35)
        self.assertEqual(R.closure(n.text), R.FULL)
        self.assertTrue(R.planned(n))

    def test_a_sudden_closure_by_night_is_shown(self):
        night = ("2026-12-19T21:00", "2026-12-20T05:00")
        self.assertTrue(R.planned(bare(*night, "2026-12-19T20:00")))
        self.assertFalse(R.planned(bare(*night, "2026-12-19T20:55")), "issued as it began")
        self.assertFalse(R.planned(bare(*night)), "nobody says when it was issued")
        self.assertFalse(R.planned(bare(*night, "2026-12-19T20:00", estimated=True)), "nobody knows when it ends")
        for why in ("DUE TO STATE SECURITY", "DUE TO MIL ACT", "FOR SECURITY REASONS", "DUE TO DRONES IN THE VICINITY"):
            self.assertFalse(R.planned(bare(*night, "2026-12-19T20:00", text="AD CLSD " + why)), why)

    def test_only_from_evening_to_morning(self):
        for start, end in (("2026-12-20T01:30", "2026-12-20T07:00"),   # began in the small hours
                           ("2026-12-19T21:00", "2026-12-20T00:30"),   # over by midnight
                           ("2026-12-19T12:00", "2026-12-20T02:00"),   # began at noon
                           ("2026-12-19T21:00", "2026-12-20T13:00"),   # until the afternoon
                           ("2026-12-19T18:30", "2026-12-20T00:15"),   # six hours, over by two at night there
                           ("2026-12-19T23:00", "2026-12-20T03:00"),   # four hours
                           ("2026-12-19T20:00", "2026-12-21T05:00")):  # two nights
            self.assertFalse(R.planned(bare(start, end, "2026-12-19T11:00")), (start, end))

    def test_where_the_airport_is(self):
        hours = ("2026-12-19T06:00", "2026-12-19T14:00", "2026-12-19T05:00")  # evening to morning on the other side of the world
        self.assertFalse(R.planned(bare(*hours, longitude=10.0)))
        self.assertTrue(R.planned(bare(*hours, longitude=-135.0)))
        self.assertFalse(R.planned(bare(*hours, longitude=None)))


class Holidays(unittest.TestCase):
    def test_rostock_laage(self):  # REAL: issued after it began
        n = bare("2026-12-14T13:58", "2027-01-04T07:00", "2026-12-14T14:03", text="CIV PART OF AD CLSD. NO PPR POSSIBLE")
        self.assertEqual(R.closure(n.text), R.FULL)
        self.assertTrue(R.planned(n))

    def test_christmas_new_year_and_both_easters(self):
        for start, end in (("2026-12-24T18:00", "2026-12-26T06:00"), ("2026-12-31T16:00", "2027-01-01T13:00"),
                           ("2027-03-27T20:00", "2027-03-29T05:00"), ("2027-05-01T20:00", "2027-05-03T05:00")):
            self.assertTrue(R.planned(bare(start, end, start)), start)

    def test_not_a_holiday(self):
        self.assertFalse(R.planned(bare("2026-12-16T08:09", "2026-12-24T15:00", "2026-12-16T08:10")), "Jizan, REAL")
        self.assertFalse(R.planned(bare("2026-12-01T06:02", "2027-03-01T20:30", "2026-12-01T06:01")), "for months, not a holiday")
        self.assertFalse(R.planned(bare("2026-12-20T01:00", "2027-03-28T15:00", "2026-12-20T01:00")), "over Easter, begun in December")
        self.assertFalse(R.planned(bare("2026-12-25T08:00", "2026-12-25T15:00", "2026-12-25T08:00")), "seven hours")
        self.assertFalse(R.planned(bare("2026-12-24T18:00", "2026-12-26T06:00", "2026-12-24T18:00", text="AD CLSD DUE TO SNOW")))
        self.assertFalse(R.planned(bare("2026-12-24T18:00", "2026-12-26T06:00", "2026-12-24T18:00", estimated=True)))

    def test_easter(self):
        for year, west, east in ((2025, (4, 20), (4, 20)), (2026, (4, 5), (4, 12)), (2027, (3, 28), (5, 2)), (2030, (4, 21), (4, 28)),
                                 (2038, (4, 25), (4, 25))):
            self.assertEqual(R._easter(year, False), dt.date(year, *west))
            self.assertEqual(R._easter(year, True), dt.date(year, *east))


class Words(unittest.TestCase):
    def test_partial(self):
        for text in ("MIL PART OF AD CLSD",  # REAL, Rostock-Laage
                     "DRONE FLIGHT CAN BE EXPECTED DAILY. WHEN DRONE IS AIRBORNE, THE AD IS CLOSED. IN CASE OF TRAFFIC THE DRONE "
                     "WILL BE LANDED.",  # REAL, Esbjerg
                     "AD CLSD, PPR POSS."):
            self.assertEqual(R.closure(text), R.PARTIAL, text)

    def test_full(self):
        for text in ("AD ETMN: CIV PART OF AD CLSD",  # REAL
                     "AD CLSD. NO PPR POSSIBLE", "IF IN DOUBT CALL TWR. AD CLSD DUE TO STATE SECURITY"):
            self.assertEqual(R.closure(text), R.FULL, text)


ESBJERG = ("DRONE FLIGHT CAN BE EXPECTED DAILY FROM 2000 TO 0600. WHEN DRONE IS AIRBORNE, THE AD IS CLOSED. IN CASE OF TRAFFIC THE "
           "DRONE WILL BE LANDED.")  # REAL, shortened


class Partial(unittest.TestCase):
    SHOW = (R.PART, R.AT_TIMES)

    def sort(self, *notices, now=NOW, show=SHOW):
        return R.Ledger().sort(list(notices), now, show)

    def test_which_kind(self):
        for text, kind in (("MIL PART OF AD CLSD", R.PART), (ESBJERG, R.AT_TIMES), ("AD CLSD WHEN LASER SHOW IN PROGRESS", R.AT_TIMES),
                           ("LAX AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR", R.SOME), ("AD CLSD, PPR POSS", R.SOME),
                           ("AD CLSD EXC SKED FLT", R.SOME), ("AD CLSD BTN 2300-0500", R.HOURS),
                           ("AD OPR HR: DEC 25 AD CLSD, 26 0715-1500, JAN 01 AD CLSD", R.HOURS), ("AD CLSD", None), ("TWY P CLSD", None),
                           ("CIV PART OF AD CLSD. NO PPR POSSIBLE", None)):
            self.assertEqual(R.limit(text), kind, text)

    def test_drawn_by_its_kind_and_then_not_listed_as_left_out(self):
        n = bare("2026-12-19T21:00", "2026-12-20T02:00", text="MIL PART OF AD CLSD")
        s = self.sort(n)
        self.assertEqual((s["active"]["pl", "EPLB"].kind, s["partial"]), (R.PART, []))
        self.assertEqual((self.sort(n, show=())["active"], self.sort(n, show=())["partial"]), ({}, ["EPLB"]))
        some = n._replace(text="AD CLSD TO HEL")
        self.assertEqual(self.sort(some)["partial"], ["EPLB"])
        self.assertEqual(self.sort(some, show=(R.SOME,))["active"]["pl", "EPLB"].kind, R.SOME)

    def test_planned_makes_no_difference_to_it_and_hours_are_never_drawn(self):
        long_ago = bare("2026-12-19T21:00", "2026-12-20T02:00", "2026-11-01T00:00", text="MIL PART OF AD CLSD DUE WIP")
        self.assertEqual(len(self.sort(long_ago)["active"]), 1)
        hours = bare("2026-12-19T21:00", "2026-12-20T02:00", text="AD CLSD BTN 2300-0500")
        self.assertEqual(self.sort(hours, show=(*self.SHOW, R.SOME))["active"], {})

    def test_the_worst_one_is_drawn(self):
        part = bare("2026-12-19T01:00", "2026-12-20T02:00", text="MIL PART OF AD CLSD")
        stop = bare("2026-12-19T20:00", "2026-12-20T02:00", text="snow", kind=R.GROUND_STOP)
        full = bare("2026-12-19T21:00", "2026-12-20T02:00", text="AD CLSD DUE TO DRONES")
        for some, kind in (([part, stop, full], R.CLOSURE), ([part, stop], R.GROUND_STOP)):
            for order in (some, some[::-1]):
                self.assertEqual(self.sort(*order)["active"]["pl", "EPLB"].kind, kind)

    def test_only_in_its_hours(self):
        n = bare("2026-11-22T12:57", "2026-12-31T06:00", text=ESBJERG, schedule="DAILY 2000-0600")
        for now, drawn in (("2026-12-19T19:59", 0), ("2026-12-19T20:00", 1), ("2026-12-20T05:59", 1), ("2026-12-20T06:00", 0)):
            s = self.sort(n, now=z(now))
            self.assertEqual((len(s["active"]), s["partial"]), (drawn, []), now)

    def test_timetables(self):  # 2026-12-19 is a Saturday
        for text, now, want in (("MON-THU 1600-1710", "2026-12-17T16:30", True), ("MON-THU 1600-1710", "2026-12-18T16:30", False),
                                ("MON-THU 2200-0500", "2026-12-18T04:00", True), ("MON-THU 2200-0500", "2026-12-19T04:00", False),
                                ("SAT-MON 0800-0900", "2026-12-20T08:30", True), ("SAT SUN 0800-0900", "2026-12-20T08:30", True),
                                ("MON-FRI 2300-0600, SAT-SUN 2359-0600", "2026-12-19T23:30", False), ("0800-0900 1000-1100", "2026-12-19T10:30", True),
                                ("0800-0900", "2026-12-19T09:00", False), ("DEC 24 1800-2359", "2026-12-19T19:00", None), ("DAILY SR-SS", "2026-12-19T12:00", None), ("", "2026-12-19T12:00", None)):
            self.assertIs(R.timetable_now(text, z(now)), want, (text, now))
        odd = bare("2026-12-19T21:00", "2026-12-20T02:00", text=ESBJERG, schedule="DAILY SR-SS")
        self.assertEqual(len(self.sort(odd)["active"]), 1, "hours that cannot be read are left to the reader")

    def test_what_the_map_says(self):
        airport = M.Airport("EBJ", "Esbjerg Airport", 55.5259, 8.5534)
        n = bare("2026-11-22T12:57", "2026-12-31T06:00", text=ESBJERG, schedule="DAILY 2000-0600")._replace(kind=R.AT_TIMES)
        a = M.attributes(airport, n, UTC)
        self.assertEqual((a["marker_color"], a["restriction"], a["restriction_scope"]), ("#F9A825", "limited", "at_times"))
        self.assertEqual(M.name(airport, n), "Esbjerg Airport: closed at times")
        text = a["marker_info"]["text"]
        self.assertTrue(text.startswith("Closed at times, as the notice says\nSince "), text)
        self.assertIn("\nHours (UTC): DAILY 2000-0600\n\nThe notice: DRONE FLIGHT", text)
        for kind, scope in ((R.PART, "part_of_airport"), (R.SOME, "some_aircraft")):
            self.assertEqual(M.attributes(airport, n._replace(kind=kind), UTC)["restriction_scope"], scope)

    def test_the_dialogs_choices_are_the_ones_stored(self):
        C = load("const")
        self.assertEqual(tuple(json.loads(source("strings.json"))["selector"]["restriction_partial"]["options"]), C.PARTIAL_SHOWN)
        self.assertEqual(C.DEFAULT_PARTIAL, ["part"])


class Board(unittest.TestCase):
    def board(self, *features):
        b = N.Board(CODES)
        b.take([N._core(f) for f in features])
        return b

    def test_a_notice(self):
        (n,) = self.board(feature("A1234/26", "AD CLSD DUE TO\nMIL ACT", estimated="true")).notices()
        self.assertEqual((n.source, n.country, n.code, n.text, n.estimated), ("nms", "pl", "EPLB", "AD CLSD DUE TO MIL ACT", True))
        self.assertEqual((n.start, n.end, n.issued), (z("2026-12-19T21:00"), z("2026-12-20T02:00"), z("2026-12-19T21:00")))
        self.assertIn(("pl", "EPLB"), R.Ledger().sort([n], NOW)["active"])

    def test_only_closures_at_our_airports(self):
        self.assertEqual(self.board(feature("A1/26", "RWY 07/25 CLSD"), feature("A2/26", code="LXGB")).rows, {})

    def test_a_cancelling_notice_says_closed_and_is_not(self):  # REAL wording, Bournemouth
        b = self.board(feature("A1234/26"))
        b.take([N._core(feature("A1250/26", "AD CLOSED. NOTAM CANCELLED", kind="C", ref="A1234/26"))])
        self.assertEqual(b.rows, {})

    def test_a_replaced_one_goes_also_when_it_comes_after_its_replacement(self):
        for order in (1, -1):
            b = self.board(*[feature("A1234/26"), feature("A1240/26", kind="R", ref="A1234/26")][::order])
            (n,) = b.notices()
            self.assertEqual((n.key, n.replaces), ("nms:EPWWYNYX|A1240/26", "nms:EPWWYNYX|A1234/26"))

    def test_replaced_by_something_else(self):
        b = self.board(feature("A1234/26"))
        b.take([N._core(feature("A1240/26", "RWY 07/25 CLSD", kind="R", ref="A1234/26"))])
        self.assertEqual(b.rows, {})

    def test_another_countrys_notice_of_the_same_number_is_left_alone(self):
        b = self.board(feature("A1234/26"), feature("A1234/26", code="EKEB", account="EKCHYNYX"))
        b.take([N._core(feature("A1250/26", "X", code="EKEB", kind="C", ref="A1234/26", account="EKCHYNYX"))])
        self.assertEqual([n.code for n in b.notices()], ["EPLB"])

    def test_one_with_a_cancel_date_goes(self):
        b = self.board(feature("A1234/26"))
        b.take([N._core(feature("A1234/26", cancelationDate="2026-12-19T21:57:00.000Z"))])
        self.assertEqual(b.rows, {})

    def test_saved_and_read_back(self):
        b = self.board(feature("A1234/26", effectiveEnd="PERM"))
        b.at = b.loaded = NOW
        again = N.Board(CODES, json.loads(json.dumps(b.save())))
        self.assertEqual((again.notices(), again.at, again.loaded), (b.notices(), NOW, NOW))
        self.assertTrue(again.notices()[0].permanent)


def packed(*features, filler=N.LEAST_LINES, end="\n]"):
    rows = [json.dumps(f, separators=(",", ":")) for f in features]
    rows += ['{"type":"Feature","properties":{"coreNOTAMData":{"notam":{"icaoLocation":"KJFK"}}}}'] * filler
    return gzip.compress(("[\n" + ",\n".join(rows) + end).encode())


class FullLoad(unittest.TestCase):
    def test_our_airports_only(self):
        got = N.parse_load(packed(feature("A1/26"), feature("A2/26", code="LXGB")), CODES)
        self.assertEqual([c["notam"]["number"] for c in got], ["A1/26"])

    def test_a_broken_one_is_an_error(self):
        whole = packed(feature("A1/26"))
        for body in (whole[:-2000], whole[:40], b"<html>Maintenance</html>", b"", packed(filler=10), packed(end="")):
            with self.assertRaises(ValueError):
                N.parse_load(body, CODES)


class Changes(unittest.TestCase):
    def test_a_refusal_is_not_an_empty_answer(self):
        self.assertEqual(N.parse_changes(b'{"status": "Success", "data": {}}'), [])
        with self.assertRaises(ValueError):
            N.parse_changes(b'{"status": "Failure", "errors": [{"code": "7.1"}]}')


class Service:
    """Stands in for NMS: `_ask` as the reader calls it."""

    def __init__(self):
        self.asked, self.load, self.changes, self.status = [], packed(feature("A0001/26")), [], 200
        self.made, self.token_ok, self.keys = "20261219T215500Z", True, {N.SYSTEMS["test"]: ("k", "s")}

    async def ask(self, session, method, url, headers, **more):
        host, path = url[:url.index("/", 8)], url[url.index("/", 8):]
        self.asked.append((host, path, more.get("params")))
        if path == "/v1/auth/token":
            want = self.keys.get(host)
            import base64
            if want is None or headers["Authorization"] != "Basic " + base64.b64encode(("%s:%s" % want).encode()).decode():
                return 401, b'{"ErrorCode" : "invalid_client", "Error" :"ClientId is Invalid"}', {}
            return 200, b'{"access_token": "t%d", "expires_in": "1799"}' % len(self.asked), {}
        if not self.token_ok:
            self.token_ok = True
            return 401, b"{}", {}
        if self.status != 200:
            return self.status, b"", {"Retry-After": "600"}
        if path.startswith("/nmsapi/v1/content/"):
            return 200, self.load, {"Content-Disposition": 'attachment; filename="INTL_active_%s.gz"' % self.made}
        if "lastUpdatedDate" in more["params"]:
            return 200, json.dumps({"status": "Success", "data": {"geojson": self.changes}}).encode(), {}
        return 200, b'{"status":"Success","data":{"url":"/nmsapi/v1/content/abc"}}', {}


async def run(fn, *args):
    return fn(*args)


class Reading(unittest.TestCase):
    def setUp(self):
        self.service = Service()
        self.nap = mock.AsyncMock()
        for target, new in (("_ask", self.service.ask), ("asyncio.sleep", self.nap)):
            p = mock.patch.object(N, target, new) if "." not in target else mock.patch.object(N.asyncio, "sleep", new)
            p.start()
            self.addCleanup(p.stop)

    def read(self, nms, now):
        asyncio.run(nms.read(None, run, now))

    def paths(self):
        return [p.replace("/nmsapi/v1", "") + ("?" + p2["lastUpdatedDate"] if p2 and "lastUpdatedDate" in p2 else "")
                for _h, p, p2 in self.service.asked if p != "/v1/auth/token"]

    def test_one_full_load_then_only_what_changed(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        self.assertEqual([n.code for n in nms.notices], ["EPLB"])
        self.service.changes = [feature("A9/26", code="EPRZ"), feature("A0008/26", "X", kind="C", ref="A0001/26")]
        self.read(nms, NOW + dt.timedelta(minutes=4))
        self.assertEqual([n.code for n in nms.notices], ["EPRZ"])
        self.read(nms, NOW + dt.timedelta(minutes=8))
        # ! the first update goes back to when the snapshot was made, 21:55, not to when it was asked for, 22:00
        self.assertEqual(self.paths(), ["/notams", "/content/abc", "/notams?2026-12-19T21:53:30Z", "/notams?2026-12-19T22:02:30Z"])
        self.assertEqual(sum(p == "/v1/auth/token" for _h, p, _q in self.service.asked), 1)
        self.assertEqual({h for h, _p, _q in self.service.asked}, {N.SYSTEMS["test"]})

    def test_a_restart_goes_on_from_the_saved_board(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        kept = json.loads(json.dumps(nms.save()))
        self.service.asked.clear()
        again = N.Nms(CODES, "k", "s", "test", kept)
        self.read(again, NOW + dt.timedelta(hours=20))
        self.assertEqual((self.paths(), again.loads), (["/notams?2026-12-19T21:53:30Z"], 0))
        self.assertIsNone(N.Nms(CODES, "k", "s", "production", kept).board.at, "the other system's board")

    def test_after_a_day_away_everything_is_read_again(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        self.service.load = packed(feature("A7/26", code="EPRZ"))
        self.read(nms, NOW + dt.timedelta(hours=30))
        self.assertEqual(([n.code for n in nms.notices], nms.loads), (["EPRZ"], 2))

    def test_a_board_a_day_old_is_never_updated_from(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        whole, self.service.load = self.service.load, b"broken"
        with self.assertRaises(N.ReadFailed):
            self.read(nms, NOW + dt.timedelta(hours=24))
        self.service.load = whole
        self.service.asked.clear()
        self.read(nms, NOW + dt.timedelta(hours=24, minutes=4))  # the service looks back 24 hours at most
        self.assertEqual(self.paths(), ["/notams", "/content/abc"])

    def test_the_daily_load_failing_does_not_stop_the_updates(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        for h in range(1, 24):
            self.read(nms, NOW + dt.timedelta(hours=h))
        self.service.load = b"broken"
        with self.assertRaises(N.ReadFailed):
            self.read(nms, NOW + dt.timedelta(hours=24))
        self.assertEqual(len(nms.notices), 1, "the board is kept")
        self.service.asked.clear()
        self.read(nms, NOW + dt.timedelta(hours=24, minutes=4))
        self.assertEqual(len(self.paths()), 1)
        self.assertIn("?", self.paths()[0])
        self.service.load = packed()
        self.read(nms, NOW + dt.timedelta(hours=25, minutes=1))
        self.assertEqual((nms.loads, nms.notices), (2, []))

    def test_an_expired_token_is_renewed_once(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        self.service.token_ok = False
        self.read(nms, NOW + dt.timedelta(minutes=4))
        self.assertEqual(sum(p == "/v1/auth/token" for _h, p, _q in self.service.asked), 2)

    def test_failures_say_what_and_never_the_key(self):
        nms = N.Nms(CODES, "not-the-key", "not-the-secret", "test")
        with self.assertRaises(N.Refused) as e:
            self.read(nms, NOW)
        self.assertNotIn("not-the", str(e.exception))
        nms = N.Nms(CODES, "k", "s", "test")
        self.service.status = 429
        with self.assertRaises(N.ReadFailed) as e:
            self.read(nms, NOW)
        self.assertEqual(e.exception.retry_after, 600)

    def test_another_answer_is_a_failed_read(self):
        nms = N.Nms(CODES, "k", "s", "test")
        self.read(nms, NOW)
        self.service.changes = "nope"
        with self.assertRaises(N.ReadFailed):
            self.read(nms, NOW + dt.timedelta(minutes=4))
        self.assertEqual(nms.board.at, z("2026-12-19T21:55"), "asked again from the same time")

    def test_which_system_a_key_is_for(self):
        self.assertEqual(asyncio.run(N.check(None, "k", "s")), "test")
        self.service.keys = {N.SYSTEMS["production"]: ("k", "s")}
        self.service.asked.clear()
        self.assertEqual(asyncio.run(N.check(None, "k", "s")), "production")
        self.assertEqual(len(self.service.asked), 1)
        with self.assertRaises(N.Refused):
            asyncio.run(N.check(None, "x", "y"))


class Wording(unittest.TestCase):
    def test_never_called_the_faas(self):
        for c in S.KEYED:
            self.assertNotIn("FAA", " ".join(S.CREDIT[c][:3]))
        text = M.click_text(M.Airport("LUZ", "Lublin Airport", 51.24, 22.71), bare("2026-12-19T21:00", "2026-12-20T02:00"), UTC)["text"]
        self.assertIn("From the NOTAM Management Service in the US, which is not the authority on notices from other countries.", text)

    def test_the_dialog_marks_the_countries_that_need_a_key(self):
        names = json.loads(source("strings.json"))["selector"]["restriction_country"]["options"]
        self.assertEqual({c for c, name in names.items() if "needs a key" in name}, set(S.KEYED))


if __name__ == "__main__":
    unittest.main()
