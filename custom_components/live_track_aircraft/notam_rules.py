"""Which aviation notices mean an airport is closed now, and which of those were planned (backlog 393).

Outside Russia a closure is a NOTAM, the same coded notice in every country. notam_sources.py turns each source into Notice
rows; this module decides. It imports nothing from Home Assistant and does no I/O.

RED IS A FULL CLOSURE, IN FORCE NOW (2026-12-18). Most notices that say "closed" are not one. On 2026-12-18 all five of the
FAA's were partial: Los Angeles "CLSD TO NON SKED TRANSIENT GA ACFT", Honolulu closed to two military types. Drawn as they
come, the map would have called LAX closed since May. So the words after "closed" are read, and one this module does not
know counts as partial: a missed closure is a gap, a false one is a lie.

! AN EXCEPTION FOR EMERGENCY, MEDICAL, RESCUE, POLICE, STATE OR MILITARY FLIGHTS LEAVES IT A FULL CLOSURE. No airline flies
either way, and an airport cleared for military aircraft is exactly the closure worth showing.

! PLANNED CLOSURES ARE LEFT OUT (2026-12-18): holiday hours, works, anything with a timetable or no end at all. Announced a
day or more ahead counts as planned. Measured on the UK's file of 2026-12-18, the three at airports with airline service were
Christmas hours twice (announced 201 and 152 hours ahead) and a test of runway lights (29). UK airports also close for the
night, some announcing it ten minutes before: Bournemouth and Southend that evening. Those notices hand the airspace back
("CTR/ATZ DEACTIVATED"), which is how they are told from a sudden closure. Not every source says when a
notice was issued, so one seen a day before it starts is remembered (Ledger), across restarts too.

! A CLOSURE OF PART OF AN AIRPORT, OR ONLY WHILE SOMETHING GOES ON, IS DRAWN TOO, BUT NEVER RED (2026-12-19): "MIL PART OF AD
CLSD" (Rostock-Laage), "WHEN DRONE IS AIRBORNE, THE AD IS CLOSED" (Esbjerg). `limit` tells those from a closure to some
aircraft only (Los Angeles, to unscheduled private ones, for a year), which the user has to ask for, and from a list of
opening hours, which is never drawn. Planned or not makes no difference to them, and they are drawn in the hours the notice
gives, where those can be read.

! OTHER COUNTRIES GIVE NO SUCH SIGN (2026-12-19). Gibraltar shut for the night with "AD CLSD" and nothing more, announced 42
minutes before; Rostock-Laage shut over Christmas and New Year with a notice issued the day it began. `_night` and
`_holiday` know those by when they run, and only where the notice gives NO REASON. A sudden closure keeps its marker if it
says why, or its end is an estimate, or (by night) it was issued as it began: that is how an airport shuts for drones.

! A BAN ON ARRIVALS OR ON DEPARTURES IS A CLOSURE, RED (2026-12-20). Kaunas shut that way for unidentified objects and
the map missed it: "ARRIVAL FLIGHTS TO EYKA CTR/TMA PROHIBITED DUE TO UNIDENTIFIED OBJECTS FLIGHTS" (19 Dec 03:49-04:44Z).
`_BAN` reads it; the words after it are weighed as after "closed", and a class of traffic before it ("VFR ARR PROHIBITED")
makes it partial. A runway's arrivals are not the airport's: "DEP RWY 24 NOT AVBL" is not read. Measured on the 2,439
notices saved 2026-12-18 to 20, the only one it reads is that one.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, NamedTuple

PLANNED_LEAD = dt.timedelta(hours=24)
# "Estimated" ends stay in force until the notice is withdrawn; one nobody withdrew is dropped after this long.
PAST_ESTIMATE = dt.timedelta(hours=48)
CLOSURE, GROUND_STOP = "closure", "ground_stop"
# What a partial closure is (`limit`), and a Notice's kind when one is drawn. HOURS never is.
PART, AT_TIMES, SOME, HOURS = "part", "at_times", "some", "hours"
FULL, PARTIAL = "full", "partial"


class Notice(NamedTuple):
    """One notice about one airport. `code` is the airport as the source writes it; `longitude` is the airport's, for telling
    its night, and is added by whoever has the table."""
    source: str
    country: str
    code: str
    key: str
    text: str
    start: dt.datetime | None
    end: dt.datetime | None = None
    estimated: bool = False
    permanent: bool = False
    schedule: str = ""
    issued: dt.datetime | None = None
    replaces: str = ""
    kind: str = CLOSURE
    longitude: float | None = None


# "AD CLSD", "AIRPORT IS TEMPORARILY CLOSED", the FAA's "AD AP CLSD". Not "AD CONTROL TWR CLSD".
_CLOSED = re.compile(
    r"\b(?:AD AP|AD|AP|ARPT|AIRPORT|AERODROME)(?: IS| WILL BE| TEMPO| TEMPORARILY| FULLY| COMPLETELY)* (?:CLSD|CLOSED)\b")
_ALL = re.compile(
    r"^(?:(?:ALL|ANY|CIV|CIVIL|COMMERCIAL|AIR)\b|(?:ACFT|TFC|TRAFFIC|FLT|FLTS|FLIGHTS?|AIRCRAFT)"
    r"(?: (?:MOV|MOVTS?|MOVEMENTS?|OPS|OPERATIONS))?(?= DUE\b| BECAUSE\b|[.,]|$)|IFR AND VFR\b|VFR AND IFR\b|ARR AND DEP\b|LDG AND TKOF\b)")
# A class of traffic airlines are not in, or a condition: after "TO" or "FOR" these make it partial.
_SOME = re.compile(
    r"\b(?:NON|NOT|GA|GENERAL AVIATION|TRANSIENT|VISITING|TRAINING|TRG|VFR|IFR|PPR|HEL|HELICOPTERS?|WINGSPAN|MTOW|TONNES|"
    r"CAT|CODE|JET|JETS|VTOL|GLIDERS?|UAS|RPAS|DRONES?|ULTRALIGHTS?|CARGO|DIVERSIONS?|DIVERTING|BASED|LICENSED|REQUIRING|"
    r"OVER|ABOVE|EXCEEDING|HEAVY|LARGER|PRIVATE|BUSINESS)\b")
_EXCEPT = re.compile(r"\b(?:EXC|EXCEPT|EXCEPTION|EXCEPTIONS|EXCLUDING|EXCL|UNLESS|ONLY|MAY STILL|EXEMPT)\b")
_SPECIAL = re.compile(
    r"\b(?:EMERG|EMERGENCY|EMERGENCIES|MEDEVAC|MEDICAL|MED|AMBULANCE|HEMS|HELIMED|HOSP|HOSPITAL|SAR|RESCUE|POLICE|STATE|"
    r"GOVERNMENT|GOV|MIL|MILITARY|FIREFIGHTING|FIRE|HUMANITARIAN|LIFE ?SAVING)\b")
_ORDINARY = re.compile(
    r"\b(?:PPR|PRIOR|PERMISSION|ARRANGEMENT|AUTHORI[SZ]ATION|SKED|SCHEDULED|AIRLINES?|PASSENGER|COMMERCIAL|BASED|HOME|PAX|"
    r"REQUEST|O/R)\b")
# The military half of an airport airlines share (Rostock-Laage), and a closure that holds only while something goes on
# ("WHEN DRONE IS AIRBORNE, THE AD IS CLOSED", Esbjerg).
_PART = re.compile(r"\bMIL(?:ITARY)? (?:PART|SIDE|AREA) OF (?:THE )?$")
_WHILE = re.compile(r"\b(?:WHEN|WHENEVER|WHILE|IF)\b")
_ON_REQUEST = re.compile(r"(?<!\bNO )\bPPR (?:POSS|POSSIBLE|AVBL|AVAILABLE|ONLY)\b")
# Arrivals or departures banned at the airport or in its CTR/TMA (Kaunas, 2026-12-19). Not a runway's: nothing may stand
# between the movement and the place but the words written here.
_MOVE = r"(?:ARR|ARRS|ARRIVALS?|ARRIVING|INBOUND|LDG|LANDINGS?|DEP|DEPS|DEPARTURES?|DEPARTING|OUTBOUND|TKOF|TAKE-?OFFS?)"
_BAN = re.compile(
    r"\b(?:ALL )?%s(?: (?:FLIGHTS?|FLTS?|TFC|TRAFFIC|ACFT|AIRCRAFT|OPS|OPERATIONS|MOVEMENTS?|MOVTS?))?"
    r"(?: (?:TO|FROM|AT|INTO|OUT OF|IN)(?: THE)?(?: [A-Z]{4})?"
    r"(?: (?:AD|AP|ARPT|AIRPORT|AERODROME|CTR/TMA|CTR AND TMA|CTR|TMA|ATZ))?)?"
    r"(?: (?:ARE|IS|WILL BE|TEMPO|TEMPORARILY|FULLY|COMPLETELY))* (?:PROHIBITED|FORBIDDEN|BANNED|SUSPENDED|NOT ALLOWED|"
    r"NOT PERMITTED|NOT AUTHORI[SZ]ED|NOT POSSIBLE|NOT AVBL|NOT AVAILABLE|CLSD|CLOSED|STOPPED|HALTED)\b" % _MOVE)
# "ALL ARR AND DEP SUSPENDED" needs no rule of its own: "DEP SUSPENDED" is read, and "ALL ARR AND" before it names no class.


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.upper().replace("(", " ").replace(")", " ")).strip()


def closure(text: str) -> str | None:
    """FULL, PARTIAL, or None when the notice does not say that the airport is closed."""
    said = _extent(text)
    return said if said in (None, FULL) else PARTIAL


def limit(text: str) -> str | None:
    """PART, AT_TIMES, SOME or HOURS for a partial closure, else None."""
    said = _extent(text)
    return None if said == FULL else said


def _extent(text: str) -> str | None:
    plain = _plain(text)
    m = _CLOSED.search(plain)
    if m is None:
        m = _BAN.search(plain)
        if m is None:
            return None
        if _SOME.search(re.split(r"\. |; ", plain[:m.start()])[-1]):
            return SOME  # "VFR ARR PROHIBITED": a class of traffic airlines are not in
    tail = plain[m.end():].lstrip()
    if len(_CLOSED.findall(plain)) > 1:
        return HOURS  # a list of hours or days: which one counts now is not for this module to guess
    if _PART.search(plain[:m.start()]):
        return PART
    if _WHILE.search(re.split(r"\. |; ", plain[:m.start()])[-1]) or _WHILE.match(tail):
        return AT_TIMES
    if _ON_REQUEST.search(tail):
        return SOME
    said = re.split(r"\. |; ", tail)[0]
    cut = _EXCEPT.search(said)
    who = (said[:cut.start()] if cut else said).strip(" .,")
    if who.startswith("TO ") and not _ALL.match(who[3:]):
        return SOME
    if who.startswith(("TO ", "FOR ")) and _SOME.search(who):
        return SOME
    if who.startswith(("BTN ", "BETWEEN ", "DRG ", "DURING ", "AT NIGHT", "HN")):
        return HOURS
    # every exception in the whole notice, since the words often follow in a second sentence
    for x in _EXCEPT.finditer(tail):
        around = tail[max(0, x.start() - 40):x.end() + 60]
        if not _SPECIAL.search(around) or _ORDINARY.search(around):
            return SOME
    return FULL


_DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_TIMETABLE = re.compile(r"(?:(DAILY|DLY|(?:(?:%s)(?:-(?:%s))?[ /]?)+) ?)?((?:\d{4}-\d{4} ?)+)" % (("|".join(_DAYS),) * 2))


def _weekdays(text: str | None) -> set[int]:
    if not text or text in ("DAILY", "DLY"):
        return set(range(7))
    out = set()
    for first, last in re.findall(r"([A-Z]{3})(?:-([A-Z]{3}))?", text):
        a, b = _DAYS.index(first), _DAYS.index(last or first)
        out |= {d % 7 for d in range(a, b + 1 if b >= a else b + 8)}
    return out


def timetable_now(schedule: str, now: dt.datetime) -> bool | None:
    """Whether a NOTAM's timetable ("MON-THU 1600-1710", "DAILY 2000-0600", UTC) is on now; None when it is in no such form.
    Hours past midnight belong to the day they began."""
    parts = [p for p in (x.strip() for x in _plain(schedule).split(",")) if p]
    found = [_TIMETABLE.fullmatch(p) for p in parts]
    if not parts or None in found:
        return None
    clock = now.strftime("%H%M")
    for m in found:
        days = _weekdays(m[1])
        for start, end in re.findall(r"(\d{4})-(\d{4})", m[2]):
            if start < end:
                on = start <= clock < end and now.weekday() in days
            else:
                on = (clock >= start and now.weekday() in days) or (clock < end and (now.weekday() - 1) % 7 in days)
            if on:
                return True
    return False


# Reasons that are always arranged beforehand. "EMERG MAINT" is not; nor is a storm, snow or an accident.
_ARRANGED = re.compile(
    r"\b(?:HOL|HOLS|HOLIDAYS?|CHRISTMAS|XMAS|NEW YEAR|EASTER|WIP|WORKS?|CONST|CONSTRUCTION|RESURFAC\w*|REPAV\w*|REHAB\w*|"
    r"RENOVATION|RECONSTRUCTION|COMMISSIONING|CALIBRATION|TEST|TESTS|TESTING|TRAINING|EXER|EXERCISE|AIRSHOW|AIR SHOW|"
    r"SEASONAL|FOR (?:THE )?(?:SEASON|WINTER)|OPR HR|OPR HOURS|OPERATING HOURS|OUT OF HOURS|HOURS OF|HR OF|AD HR|DLY|DAILY)\b"
    # an airport handing its airspace back for the night (UK)
    r"|\b(?:DEACTIVATED|REVERTS? TO CLASS G)\b"
    r"|(?<!EMERG )(?<!EMERGENCY )\b(?:MAINT|MAINTENANCE)\b")


# Any word of why. Without one the notice says only that the airport is shut, as an airport does about its own hours.
_WHY = re.compile(
    r"\b(?:DUE|DUE TO|BECAUSE|OWING|REASONS?|CAUSED?|FOLLOWING|SECURITY|SAFETY|MIL ACT\w*|MILITARY|ACTIVIT\w+|DRONES?|UAS|UAV|"
    r"UNMANNED|BALLOONS?|SNOW|ICE|WX|WEATHER|STORM|WIND|FLOOD\w*|ACCIDENT|INCIDENT|CRASH\w*|DISABLED|DAMAGED?|THREAT|ATTACK|"
    r"STRIKE|UNREST|FIRE IN|SMOKE|ASH|POWER|FAILURE|OUTAGE|U/S|UFN|TEMPO|TEMPORARILY)\b")
_HOUR = dt.timedelta(hours=1)


def _bare(n: Notice) -> bool:
    return n.start is not None and n.end is not None and not n.estimated and not _WHY.search(_plain(n.text))


def _night(n: Notice) -> bool:
    """From the evening to the morning where the airport is, announced beforehand, no reason given. By the sun, not the clock:
    the two differ by an hour or so, and the hours here allow for it."""
    if n.longitude is None or n.issued is None or not _bare(n) or n.start - n.issued < dt.timedelta(minutes=20):
        return False
    start, end = (t + n.longitude / 15 * _HOUR for t in (n.start, n.end))
    return (5 * _HOUR <= end - start <= 15 * _HOUR and (start.hour >= 19 or start.hour < 1)
            and dt.time(3, 30) <= end.time() <= dt.time(10, 45))


def _easter(year: int, orthodox: bool) -> dt.date:
    """Easter Sunday. The Orthodox one, Romania's and Moldova's, is the Julian calendar's, 13 days behind until 2099."""
    if orthodox:
        d = (19 * (year % 19) + 15) % 30
        e = (2 * (year % 4) + 4 * (year % 7) - d + 34) % 7
        return dt.date(year, 3, 22) + dt.timedelta(days=d + e + 13)
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    return dt.date(year, (h + k - 7 * m + 114) // 31, (h + k - 7 * m + 114) % 31 + 1)


def _holiday(n: Notice) -> bool:
    """Twelve hours or more, no reason given, across Christmas Day, New Year's Day or Easter Sunday. It begins no more
    than two weeks before the day and is over within three weeks of it: an airport shut for months is not on holiday."""
    if not _bare(n) or n.end - n.start < 12 * _HOUR:
        return False
    days = [d for y in (n.start.year, n.start.year + 1)
            for d in (dt.date(y, 12, 25), dt.date(y, 1, 1), _easter(y, False), _easter(y, True))]
    for day in days:
        noon = dt.datetime.combine(day, dt.time(12), tzinfo=dt.UTC)
        if noon - dt.timedelta(days=14) <= n.start <= noon < n.end <= noon + dt.timedelta(days=21):
            return True
    return False


def planned(n: Notice) -> bool:
    """Arranged beforehand, as far as the notice itself tells. What only time tells is the Ledger's."""
    if n.permanent or n.schedule.strip():
        return True
    if n.issued is not None and n.start is not None and n.start - n.issued >= PLANNED_LEAD:
        return True
    return bool(_ARRANGED.search(_plain(n.text))) or _night(n) or _holiday(n)


class Ledger:
    """The planned closures seen so far: {key: forget after, ISO}. A notice that replaces a planned one is planned too."""

    def __init__(self, kept: dict[str, str] | None = None) -> None:
        self.kept: dict[str, str] = dict(kept or {})
        self.changed = False

    def _add(self, n: Notice, now: dt.datetime) -> None:
        if n.key not in self.kept:
            until = (n.end or now + dt.timedelta(days=365)) + dt.timedelta(days=7)
            self.kept[n.key] = until.isoformat(timespec="seconds")
            self.changed = True

    def sort(self, notices: list[Notice], now: dt.datetime, show: tuple[str, ...] = ()) -> dict[str, Any]:
        """{'active': {(country, code): Notice}, 'planned': [codes], 'partial': [codes]}; the lists hold those in force now and
        not drawn. `show`: the kinds of partial closure to draw; one drawn has its kind in place of CLOSURE."""
        for key in [k for k, v in self.kept.items() if dt.datetime.fromisoformat(v) <= now]:
            del self.kept[key]
            self.changed = True
        active: dict[tuple[str, str], Notice] = {}
        left_out: dict[str, set[str]] = {"planned": set(), "partial": set()}
        for n in notices:
            if n.kind == CLOSURE:
                extent = closure(n.text)
                if extent is None:
                    continue
                if extent == FULL and (planned(n) or n.key in self.kept or (n.replaces and n.replaces in self.kept)
                                       or (n.start is not None and n.start - now >= PLANNED_LEAD)):
                    self._add(n, now)
                    extent = "planned"
                elif extent == PARTIAL and limit(n.text) in show:
                    if timetable_now(n.schedule, now) is False:
                        continue
                    n, extent = n._replace(kind=limit(n.text)), FULL
            else:
                extent = FULL
            if not in_force(n, now):
                continue
            if extent != FULL:
                left_out[extent].add(n.code)
                continue
            held = active.get((n.country, n.code))
            if held is None or _rank(n, now) < _rank(held, now):
                active[(n.country, n.code)] = n
        return {"active": active, "planned": sorted(left_out["planned"]), "partial": sorted(left_out["partial"])}


def in_force(n: Notice, now: dt.datetime) -> bool:
    if n.start is not None and n.start > now:
        return False
    return n.end is None or n.end + (PAST_ESTIMATE if n.estimated else dt.timedelta(0)) > now


def _rank(n: Notice, now: dt.datetime) -> tuple[int, dt.datetime]:
    """A closure before a ground stop, that before a partial closure, then the one that began first."""
    return ({CLOSURE: 0, GROUND_STOP: 1}.get(n.kind, 2), n.start or now)
