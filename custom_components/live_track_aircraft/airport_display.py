"""What is SHOWN for an airport where it differs from the data: ``saw_livetrack.airport_display`` (0.2.47).

Moved there 2026-12-17 so Live Track SALT shows the same code and name (2026-10-19, for every install: KDJT and
DJT are shown as KPBI and PBI, "Palm Beach International Airport"). Still applied when the attributes are published,
after the leg is chosen. This module keeps the names Live Track Aircraft's code and tests import.
"""

from __future__ import annotations

from saw_livetrack.airport_display import SHOWN_CODE, SHOWN_NAME, shown_code, shown_name  # noqa: F401
