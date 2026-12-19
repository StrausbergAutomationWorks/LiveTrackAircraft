"""What an airport restriction looks like on the map and says when clicked (backlog 393), by the shared map's contract
(06_MAP_CONTRACT.md D4a-pill, D4e, D4f, D4g, D10). The pill, its colours and its group are the Russian entry's, so the map
needs no new rule. Imports nothing from Home Assistant.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, NamedTuple

from .notam_rules import AT_TIMES, CLOSURE, GROUND_STOP, PART, SOME, Notice
from .notam_sources import CREDIT
from .ru_notices import CLOSED, COLORS, LIMITED

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
           "December")
_LONGEST = 600
# kind: (after the airport's name in the hover box, the click box's first line, restriction_scope)
_SAYS = {
    CLOSURE: ("closed", "Closed", "arrivals_and_departures"),
    GROUND_STOP: ("ground stop", "Ground stop: flights to this airport are held before departure", "ground_stop"),
    PART: ("partly closed", "Partly closed: the military side only", "part_of_airport"),
    AT_TIMES: ("closed at times", "Closed at times, as the notice says", "at_times"),
    SOME: ("closed to some aircraft", "Closed to some aircraft, open to others", "some_aircraft"),
}


class Airport(NamedTuple):
    label: str
    name: str
    latitude: float
    longitude: float


def _when(instant: dt.datetime, tz: dt.tzinfo) -> str:
    local = instant.astimezone(tz)
    return f"{local:%H:%M} on {local.day} {_MONTHS[local.month - 1]}"


def name(airport: Airport, n: Notice) -> str:
    """The entity's name, which the map's hover box shows."""
    return f"{airport.name}: {_SAYS[n.kind][0]}"


def click_text(airport: Airport, n: Notice, tz: dt.tzinfo) -> dict[str, str]:
    lines = [_SAYS[n.kind][1]]
    if n.start is not None:
        lines.append(f"Since {_when(n.start, tz)}")
    if n.end is not None:
        lines.append(f"Until {_when(n.end, tz)}{' (estimated)' if n.estimated else ''}")
    elif n.kind != GROUND_STOP:
        lines.append("No end announced")
    if n.schedule and n.kind != CLOSURE:
        lines.append(f"Hours (UTC): {n.schedule}")
    if n.text:
        said = n.text if len(n.text) <= _LONGEST else n.text[:_LONGEST - 1].rstrip() + "…"
        lines += ["", f"Reason: {said}" if n.kind == GROUND_STOP else f"The notice: {said}"]
    lines += ["", f"From {CREDIT[n.country][1]}. Not an official version, and not for flight planning."]
    return {"title": f"{airport.name} ({airport.label})", "text": "\n".join(lines)}


def attributes(airport: Airport, n: Notice, tz: dt.tzinfo) -> dict[str, Any]:
    closed = n.kind == CLOSURE
    fill, label = COLORS[CLOSED if closed else LIMITED]
    out = {
        "map_layer": "fixed", "identity": airport.label,
        "marker_label": airport.label, "marker_shape": "pill", "marker_color": fill, "marker_label_color": label,
        "marker_label_outline_color": "none", "marker_ring_color": "#FFFFFF", "marker_ring_width": 2,
        "marker_group": "airport_restrictions", "marker_group_label": "Airport restrictions", "marker_group_order": 90,
        "marker_info": click_text(airport, n, tz),
        "marker_links": [{"label": CREDIT[n.country][2], "url": CREDIT[n.country][3]}],
        "restriction": CLOSED if closed else LIMITED,
        "restriction_scope": _SAYS[n.kind][2],
        "country": n.country.upper(),
    }
    if n.start is not None:
        out["last_seen"] = n.start.isoformat(timespec="seconds")
    if n.end is not None:
        out["restriction_ends"] = n.end.isoformat(timespec="seconds")
    return out
