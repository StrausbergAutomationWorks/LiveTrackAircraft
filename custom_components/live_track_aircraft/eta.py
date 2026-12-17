"""Estimated arrival at the destination of the chosen leg: ``saw_livetrack.arrival`` (0.2.47).

Moved there 2026-12-17 so Live Track SALT estimates it the same way. This module keeps the names Live Track Aircraft's
code and tests import.
"""

from __future__ import annotations

from saw_livetrack.arrival import (  # noqa: F401
    CRUISE_FLOOR_KMH,
    CRUISE_KMH,
    CRUISE_UNKNOWN_KMH,
    cruise_kmh,
    estimated_arrival,
)
