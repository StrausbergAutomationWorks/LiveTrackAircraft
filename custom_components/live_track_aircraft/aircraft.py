"""What kind of aircraft this is, for a person and for the icon.

The type names (``lookup_aircraft``, ``lookup_manufacturer``, ``describe_aircraft``) live in saw-livetrack
(``saw_livetrack.aircraft_types``, 0.2.47): moved there 2026-12-17 so Live Track SALT reads the same table. This module
keeps the names Live Track Aircraft's code and tests import.
"""

from __future__ import annotations

from saw_livetrack.aircraft_types import (  # noqa: F401
    _AIRCRAFT_TYPES,
    _EXACT_MANUFACTURER,
    _MANUFACTURER_PREFIXES,
    describe_aircraft,
    lookup_aircraft,
    lookup_manufacturer,
)


# --------------------------------------------------------------------------
# Emitter category.
#
# ! THE FEED ALREADY KNOWS WHAT KIND OF AIRCRAFT THIS IS, and the integration
# was throwing it away. Measured 2026-09-11: emitter_category was present on
# 100% of aircraft and every single marker still rendered as mdi:airplane -
# including a Bell 407 and a Bell 429 belonging to the City of Chicago.
#
# ! THIS IS WHY "Aircraft" IS THE NAME. A7 is ROTORCRAFT, and the naming
# rationale in this integration's SSOT is built on rotorcraft not being an
# edge case. Drawing them all as aeroplanes contradicted the one decision the
# name was chosen to honour.
#
# ! icon_category and category_label are D4 DISPLAY HELPERS - a consumer MAY
# use them and MUST NOT require them. They exist because ha-map-card cannot
# compute on attributes; the physics is emitter_category and that is emitted
# unchanged beside them.
# --------------------------------------------------------------------------

_CATEGORY = {
    "A0": ("airplane", "Aircraft", "mdi:airplane"),
    "A1": ("airplane", "Light aircraft", "mdi:airplane"),
    "A2": ("airplane", "Small aircraft", "mdi:airplane"),
    "A3": ("airplane", "Large aircraft", "mdi:airplane"),
    "A4": ("airplane", "Large aircraft (high vortex)", "mdi:airplane"),
    "A5": ("airplane", "Heavy aircraft", "mdi:airplane"),
    "A6": ("airplane", "High performance", "mdi:airplane"),
    "A7": ("rotorcraft", "Rotorcraft", "mdi:helicopter"),
    "B1": ("glider", "Glider", "mdi:airplane"),
    "B2": ("balloon", "Balloon or airship", "mdi:airballoon"),
    "B3": ("parachutist", "Parachutist", "mdi:parachute"),
    "B4": ("ultralight", "Ultralight", "mdi:airplane"),
    "B6": ("uav", "Unmanned", "mdi:quadcopter"),
    "B7": ("space", "Space vehicle", "mdi:rocket-launch"),
    # C1-C3 are SURFACE vehicles and obstacles. They are filtered out at the
    # source, so reaching this table would be a bug - mapped anyway so it
    # would be visible rather than silent.
    "C1": ("surface", "Surface vehicle (emergency)", "mdi:truck"),
    "C2": ("surface", "Surface vehicle (service)", "mdi:truck"),
    "C3": ("obstacle", "Point obstacle", "mdi:tower-fire"),
}

# ! ROTORCRAFT IS DECIDED IN airframe.py, NOT HERE (Lee, 2026-09-25). This
# function used to trust the category first and a rotor type table second,
# while icons.pick() trusted the type first - so the tone and icon_category
# could disagree with the silhouette. The rotor tables moved to airframe.py;
# classify() now asks is_rotorcraft(), as pick() and map_layer do.
# The names stay importable from here for bin\prefix_test.py.
from .airframe import _ROTOR_PREFIXES, _ROTOR_TYPES, is_rotorcraft  # noqa: E402,F401

_ROTORCRAFT = _CATEGORY["A7"]


def classify(emitter_category: str | None, type_code: str | None):
    """(icon_category, category_label, icon) - never None."""
    if is_rotorcraft(emitter_category, type_code):
        return _ROTORCRAFT
    cat = (emitter_category or "").strip().upper()
    # A7 on a type the icon table knows as fixed-wing is not a rotorcraft:
    # the type wins (airframe.py, rule 1).
    if cat in _CATEGORY and cat != "A7":
        return _CATEGORY[cat]
    return ("airplane", "Aircraft", "mdi:airplane")
