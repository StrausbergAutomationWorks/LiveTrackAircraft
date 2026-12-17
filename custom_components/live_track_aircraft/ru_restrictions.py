"""The "Russian airport restrictions" entry: its poll, its markers and its count sensor (backlog 373).

A second KIND of entry, added on its own and off until it is (2026-12-17), so it works with no area of aircraft set up
and beside any other aircraft tracker. __init__, geo_location, sensor and config_flow send an entry of this kind here; an
entry without CONF_KIND is an area of aircraft, as every entry before it.

! ONE MARKER PER RESTRICTED AIRPORT, AND NONE FOR THE OTHERS. The channel announces restrictions and their end, never that an
airport is open, so a marker saying "normal" would be a guess.

! NO unique_id on the markers (06_MAP_CONTRACT.md D1): they come and go like the aircraft. The entity_id is fixed by the
airport's code, geo_location.airport_restriction_pez, and PERMANENT. The sensor has a unique_id.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from homeassistant.components.geo_location import GeolocationEvent
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.location import distance as ha_distance

from .const import CONF_PROXY, DOMAIN
from .ru_airports import AIRPORTS
from .ru_channel import ReadFailed, parse_proxy, refresh
from .ru_notices import ATTRIBUTION, CLOSED, LIMITED, NO_LIFT, Board, Restriction, attributes, name

_LOGGER = logging.getLogger(__name__)

POLL = dt.timedelta(minutes=2)
# A failed read keeps the last answer this long; then the markers go, because "still closed" is no longer known.
STALE_AFTER = dt.timedelta(hours=1)
BACKOFF_MIN_S, BACKOFF_MAX_S = 60.0, 3600.0


_SESSION_KEY = f"{DOMAIN}_ru_session"


def channel_session(hass: HomeAssistant):
    """The one session for the channel, which keeps no cookies. Home Assistant closes it, with the entry that made it or
    at shutdown; a closed one is replaced (release_session.py has why one is kept rather than one made per use)."""
    import aiohttp  # noqa: PLC0415 - Home Assistant's own dependency

    session = hass.data.get(_SESSION_KEY)
    if session is None or session.closed:
        session = hass.data[_SESSION_KEY] = async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())
    return session


class RestrictionCoordinator(DataUpdateCoordinator):
    """Polls the channel and holds what is restricted now."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name="Russian airport restrictions", update_interval=POLL, config_entry=entry)
        text = {**entry.data, **entry.options}.get(CONF_PROXY) or ""
        self._proxy = parse_proxy(text)
        # ! A proxy was set and cannot be read: nothing is asked. Going on without it would ask directly.
        self._broken_proxy = bool(text) and self._proxy is None
        self._board = Board()
        self._read_at: dt.datetime | None = None
        self._not_before: dt.datetime | None = None
        self._logged: set[str] = set()
        self.status = "not read yet"

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        if self._broken_proxy:
            self.status = "the proxy's address is not valid"
            raise UpdateFailed(self.status)
        if self._not_before is None or now >= self._not_before:
            try:
                await refresh(self._board, channel_session(self.hass), self._proxy, self.hass.async_add_executor_job, now)
            except ReadFailed as err:
                self.status = "failed: %s" % err
                if err.retry_after is not None:
                    wait = min(max(err.retry_after, BACKOFF_MIN_S), BACKOFF_MAX_S)
                    self._not_before = now + dt.timedelta(seconds=wait)
            else:
                self._read_at, self._not_before, self.status = now, None, "ok"
        if self._read_at is None or now - self._read_at > STALE_AFTER:
            raise UpdateFailed(self.status)
        state = self._board.state(now)
        for new in set(state["unplaced"]) - self._logged:
            self._logged.add(new)
            _LOGGER.warning("Rosaviatsia named an airport this version cannot place: %s", new)
        return state

    def restriction(self, code: str) -> Restriction | None:
        return ((self.data or {}).get("restrictions") or {}).get(code)


class AirportRestriction(GeolocationEvent):
    """One restricted airport on the shared map."""

    _attr_should_poll = False
    _attr_source = DOMAIN
    _attr_unit_of_measurement = "km"
    _attr_icon = "mdi:airplane-alert"
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"marker_info", "marker_links"})

    def __init__(self, coordinator: RestrictionCoordinator, code: str) -> None:
        self._coordinator = coordinator
        self._code = code
        _, self._attr_latitude, self._attr_longitude, _ = AIRPORTS[code]
        self.entity_id = f"geo_location.airport_restriction_{code.lower()}"

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success and self._coordinator.restriction(self._code) is not None

    @property
    def name(self) -> str:
        r = self._coordinator.restriction(self._code)
        return name(r) if r else f"{AIRPORTS[self._code][0]}"

    @property
    def distance(self) -> float | None:
        """Kilometres from home, the entity's state; whole ones, since an airport does not move."""
        metres = ha_distance(self.hass.config.latitude, self.hass.config.longitude, self._attr_latitude,
                             self._attr_longitude)
        return None if metres is None else round(metres / 1000)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self._coordinator.restriction(self._code)
        return attributes(r, dt_util.get_default_time_zone()) if r else {}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.async_add_listener(self.async_write_ha_state))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """An entity ID change happens in place (Home Assistant 2026.11, required by 2027.11; backlog 322)."""
        super().async_entity_id_changed(old_entity_id)


class RestrictedAirports(SensorEntity):
    """How many airports are restricted now. Those with no lift announced are listed apart and not counted."""

    _attr_attribution = ATTRIBUTION
    _attr_should_poll = False
    _attr_icon = "mdi:airplane-alert"
    _attr_name = "Russian airport restrictions"
    _attr_native_unit_of_measurement = "airports"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: RestrictionCoordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_airport_restrictions"

    def _codes(self, status: str) -> list[str]:
        held = (self._coordinator.data or {}).get("restrictions") or {}
        return [code for code, r in held.items() if r.status == status]

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success

    @property
    def native_value(self) -> int:
        return len(self._codes(CLOSED)) + len(self._codes(LIMITED))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self._coordinator.data or {}
        return {"closed": self._codes(CLOSED), "limited": self._codes(LIMITED), "no_lift_announced": self._codes(NO_LIFT),
                "unplaced": data.get("unplaced", []), "unread_notices": data.get("unread", []),
                "channel": self._coordinator.status}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.async_add_listener(self.async_write_ha_state))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """An entity ID change happens in place (Home Assistant 2026.11, required by 2027.11; backlog 322)."""
        super().async_entity_id_changed(old_entity_id)


def add_markers(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    """Markers for the airports restricted now, added and removed as that changes."""
    coordinator: RestrictionCoordinator = hass.data[DOMAIN][entry.entry_id]
    live: dict[str, AirportRestriction] = {}

    @callback
    def _sync() -> None:
        # A failed poll keeps the markers (unavailable) rather than removing them: the answer may be back in two minutes.
        if not coordinator.last_update_success:
            return
        current = (coordinator.data or {}).get("restrictions") or {}
        new = [AirportRestriction(coordinator, code) for code in current if code not in live]
        live.update((e._code, e) for e in new)  # noqa: SLF001 - this module's own class
        if new:
            async_add_entities(new)
        for gone in [code for code in live if code not in current]:
            hass.async_create_task(live.pop(gone).async_remove(force_remove=True))

    _sync()
    entry.async_on_unload(coordinator.async_add_listener(_sync))
