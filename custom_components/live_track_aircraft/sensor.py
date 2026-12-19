"""The companion count sensor.

! The integration does not NEED this. Nothing in the map, the entity model or
the retirement path depends on it - it exists so a human can see what is
happening, and so some history survives once geo_location.* is excluded from
the recorder.

! THE STATE IS THE TRUE COUNT, UNCAPPED. A capped count cannot distinguish a
quiet sky from a clipped list. Publishing the true number beside the
published one makes truncation visible instead of invisible.

! THIS entity DOES get a unique_id, as the deliberate exception to the
integration's no-unique_id decision. That decision was forced by arithmetic -
917 bytes times tens of thousands of airframes. A singleton multiplies by
one, and this is the entity a user is most likely to rename or put on a
dashboard, which is exactly what a registry row is for.

! NO TIMESTAMP ATTRIBUTES. The recorder keys attribute blobs by CONTENT, so
an attribute unique on every write can never be shared and mints a new blob
each time. Measured on this instance: 69,418 distinct blobs holding 79.8 MB,
and one rich sensor on the same pattern cost 377 MB/week. `last_updated` on
the state already carries when this was written. The attributes below are
deliberately low-cardinality - radius never changes, source takes two values,
capped takes two, published_count perhaps fifty - so they de-duplicate to a
few hundred blobs shared across thousands of rows.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .airport_restrictions import RestrictedAirportCount
from .const import ATTRIBUTION, CONF_KIND, DOMAIN, KIND_AIRPORTS, KIND_RU_AIRPORTS
from .coordinator import AircraftCoordinator
from .ru_restrictions import RestrictedAirports


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    if entry.data.get(CONF_KIND) == KIND_RU_AIRPORTS:
        async_add_entities([RestrictedAirports(hass.data[DOMAIN][entry.entry_id], entry)])
        return
    if entry.data.get(CONF_KIND) == KIND_AIRPORTS:
        async_add_entities([RestrictedAirportCount(hass.data[DOMAIN][entry.entry_id], entry)])
        return
    coordinator: AircraftCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AircraftInRange(coordinator, entry)])


class AircraftInRange(SensorEntity):
    """How many aircraft are within the configured radius."""

    _attr_attribution = ATTRIBUTION
    _attr_should_poll = False
    _attr_icon = "mdi:airplane-search"
    _attr_name = "Aircraft in range"
    _attr_native_unit_of_measurement = "aircraft"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: AircraftCoordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_aircraft_in_range"

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success

    @property
    def native_value(self) -> int | None:
        data = self._coordinator.data
        return None if data is None else data["in_range"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self._coordinator.data
        if not data:
            return {}
        return {
            "radius_km": data["radius_km"],
            "published_count": data["published"],
            # True when the cap bit and markers are missing from the map.
            "capped": data["capped"],
            # Listed aircraft kept beyond the cap (cap.py): 0 unless it bites.
            "listed_over_cap": data.get("listed_over_cap", 0),
            # ! Which source answered. A rate-limited adsb.lol falls through
            # to adsb.fi silently, and without this there is no way to notice
            # you have been running on the backup feed for a week.
            "source": data["source"],
            # Sources skipped after HTTP 429, with the time each resumes.
            # One value per episode, not a countdown (backlog item 244).
            "source_backoff": data.get("source_backoff", {}),
            # Whether the shared route artifact is installed and current.
            # Low cardinality: a handful of distinct strings, so it
            # de-duplicates in the recorder like the rest.
            "route_artifact": self._coordinator.routes.status,
            # The last download check (route_download.py): current, installed,
            # or failed with the reason. Changes at most a few times a day.
            "route_download": getattr(self._coordinator.route_download, "status", None),
            # Same, for the shared airport table (airports.py).
            "airport_table": self._coordinator.airports.status,
            # The last airport-table download check (airport_download.py).
            "airport_download": getattr(self._coordinator.airport_download, "status", None),
            # adsbdb lookups for FiledRoutesDB misses (saw_livetrack.adsbdb, backlog 292):
            # idle, ok, the last failure, or a pause with the time it ends.
            # Changes only on a change of state, never with a count.
            "route_lookup": getattr(self._coordinator.adsbdb, "status", None),
            # The worldwide watch list (watch.py): how many watched aircraft
            # are outside the circle, and its last round.
            "watched_count": data.get("watched", 0),
            "watch_list": data.get("watch_status"),
            # Military watch areas (watch.py): how many military-flagged aircraft are inside
            # them now, each once, and how many in each circle, keyed "lat,lon,km".
            "military_in_areas": data.get("military_in_areas", 0),
            "military_by_area": data.get("military_by_area", {}),
            # A user's own watch list (follow.py, backlog 332): how many hexes and call signs are followed, how many
            # of them are in the air now, and the call-sign round's last result (None with no call signs).
            "followed_asked": data.get("followed_asked", 0),
            "followed_found": data.get("followed_found", 0),
            "follow_status": data.get("follow_status"),
            # The adsb.lol API key (backlog 336): "none", "set" or "refused" (wrong or expired: asked without it).
            # Never the key itself.
            "adsblol_key": self._coordinator.poll.key_status() if self._coordinator.poll is not None else "none",
            # The EnforcementAircraft list (enforcement.py): how many sourced
            # entries, its build time, and the last failure if the last check
            # failed. Changes with the list, never with the clock.
            "enforcement_list": getattr(self._coordinator.enforcement_list, "summary", None),
        }

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self._coordinator.async_add_listener(self.async_write_ha_state)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """An entity ID change happens in place (Home Assistant 2026.11, required by 2027.11; backlog 322).

        This is the entity a user may rename. Nothing here is keyed on the entity_id: the listener is the
        coordinator's. Defining this is what tells Home Assistant not to remove and re-add the entity.
        """
        super().async_entity_id_changed(old_entity_id)
