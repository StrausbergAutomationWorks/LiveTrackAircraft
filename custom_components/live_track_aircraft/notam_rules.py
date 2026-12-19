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
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, NamedTuple

PLANNED_LEAD = dt.timedelta(hours=24)
# "Estimated" ends stay in force until the notice is withdrawn; one nobody withdrew is dropped after this long.
PAST_ESTIMATE = dt.timedelta(hours=48)
CLOSURE, GROUND_STOP = "closure", "ground_stop"
FULL, PARTIAL = "full", "partial"


class Notice(NamedTuple):
    """One notice about one airport. `code` is the airport as the source writes it."""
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


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.upper().replace("(", " ").replace(")", " ")).strip()


def closure(text: str) -> str | None:
    """FULL, PARTIAL, or None when the notice does not say that the airport is closed."""
    plain = _plain(text)
    m = _CLOSED.search(plain)
    if m is None:
        return None
    tail = plain[m.end():].lstrip()
    if len(_CLOSED.findall(plain)) > 1:
        return PARTIAL  # a list of hours or days: which one counts now is not for this module to guess
    said = re.split(r"\. |; ", tail)[0]
    cut = _EXCEPT.search(said)
    who = (said[:cut.start()] if cut else said).strip(" .,")
    if who.startswith("TO ") and not _ALL.match(who[3:]):
        return PARTIAL
    if who.startswith(("TO ", "FOR ", "BTN ", "BETWEEN ")) and _SOME.search(who):
        return PARTIAL
    if who.startswith(("BTN ", "BETWEEN ", "DRG ", "DURING ", "AT NIGHT", "HN")):
        return PARTIAL
    # every exception in the whole notice, since the words often follow in a second sentence
    for x in _EXCEPT.finditer(tail):
        around = tail[max(0, x.start() - 40):x.end() + 60]
        if not _SPECIAL.search(around) or _ORDINARY.search(around):
            return PARTIAL
    return FULL


# Reasons that are always arranged beforehand. "EMERG MAINT" is not; nor is a storm, snow or an accident.
_ARRANGED = re.compile(
    r"\b(?:HOL|HOLS|HOLIDAYS?|CHRISTMAS|XMAS|NEW YEAR|EASTER|WIP|WORKS?|CONST|CONSTRUCTION|RESURFAC\w*|REPAV\w*|REHAB\w*|"
    r"RENOVATION|RECONSTRUCTION|COMMISSIONING|CALIBRATION|TEST|TESTS|TESTING|TRAINING|EXER|EXERCISE|AIRSHOW|AIR SHOW|"
    r"SEASONAL|FOR (?:THE )?(?:SEASON|WINTER)|OPR HR|OPR HOURS|OPERATING HOURS|OUT OF HOURS|HOURS OF|HR OF|AD HR|DLY|DAILY)\b"
    # an airport handing its airspace back for the night (UK)
    r"|\b(?:DEACTIVATED|REVERTS? TO CLASS G)\b"
    r"|(?<!EMERG )(?<!EMERGENCY )\b(?:MAINT|MAINTENANCE)\b")


def planned(n: Notice) -> bool:
    """Arranged beforehand, as far as the notice itself tells. What only time tells is the Ledger's."""
    if n.permanent or n.schedule.strip():
        return True
    if n.issued is not None and n.start is not None and n.start - n.issued >= PLANNED_LEAD:
        return True
    return bool(_ARRANGED.search(_plain(n.text)))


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

    def sort(self, notices: list[Notice], now: dt.datetime) -> dict[str, Any]:
        """{'active': {(country, code): Notice}, 'planned': [codes], 'partial': [codes]}; the lists hold those in force now."""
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
    """A closure before a ground stop, then the one that began first."""
    return (0 if n.kind == CLOSURE else 1, n.start or now)
