"""The "Airport restrictions" entry: airports closed now in the countries chosen, and US ground stops (backlog 393).

The third KIND of entry, one per instance. Russia keeps its own (ru_restrictions.py): it has one channel, a proxy, and its own
permanent names. notam_sources.py and nms.py read, notam_rules.py decides, this module polls and draws.

! THE SAME MARKER AS RUSSIA'S, and the same entity_id form, geo_location.airport_restriction_ewr, PERMANENT: the IATA code, or
the airport's own identifier where it has none. No unique_id (06_MAP_CONTRACT.md D1): they come and go like the aircraft.

! NO MARKER DOES NOT MEAN OPEN. A source that stops answering for STALE_AFTER loses its markers and says so on the sensor.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.components.geo_location import GeolocationEvent
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.location import distance as ha_distance

from .const import CONF_COUNTRIES, CONF_NMS_KEY, CONF_NMS_SECRET, CONF_NMS_SYSTEM, CONF_PARTIAL, DEFAULT_PARTIAL, DOMAIN
from .nms import Nms
from .notam_marker import Airport, attributes, name
from .notam_rules import AT_TIMES, CLOSURE, GROUND_STOP, PART, SOME, Ledger, Notice
from .notam_sources import COUNTRIES, CREDIT, KEYED, Source, make
from .ru_channel import ReadFailed

_LOGGER = logging.getLogger(__name__)

TICK = dt.timedelta(minutes=2)
STALE_AFTER = dt.timedelta(hours=1)
BACKOFF_MAX = dt.timedelta(minutes=30)
_STORE = f"{DOMAIN}_airport_restrictions"
_SESSION_KEY = f"{DOMAIN}_notam_session"
# NMS's board, so that a restart does not need the day's one full load again. Saved after a full load, then hourly: what
# happened since is in the updates, which reach back a day.
_NMS_STORE = f"{DOMAIN}_nms"
_NMS_SAVE = dt.timedelta(hours=1)


def _table() -> dict[tuple[str, str], Airport]:
    """Airports with airline service, by (country, the code the source uses)."""
    rows = json.loads((Path(__file__).parent / "restriction_airports.json").read_text(encoding="utf-8"))["airports"]
    return {(r[5], r[6]): Airport(r[1] or r[0], r[2], r[3], r[4]) for r in rows}


def notam_session(hass: HomeAssistant):
    """One session for every source, which keeps no cookies (NAV CANADA sets five a visit)."""
    import aiohttp  # noqa: PLC0415 - Home Assistant's own dependency

    session = hass.data.get(_SESSION_KEY)
    if session is None or session.closed:
        session = hass.data[_SESSION_KEY] = async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())
    return session


class _Feed:
    """A source and how its reads went. NMS's is one feed for several countries."""

    def __init__(self, source: Source | Nms) -> None:
        self.source = source
        self.read_at: dt.datetime | None = None
        self.due: dt.datetime | None = None
        self.fails = 0
        self.status = "not read yet"

    def fresh(self, now: dt.datetime) -> bool:
        return self.read_at is not None and now - self.read_at <= STALE_AFTER


class AirportCoordinator(DataUpdateCoordinator):
    """Asks each source as often as it is worth asking, and holds what is closed now."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name="Airport restrictions", update_interval=TICK, config_entry=entry)
        self._options = {**entry.data, **entry.options}
        chosen = self._options.get(CONF_COUNTRIES) or []
        self.countries = [c for c in COUNTRIES if c in chosen]
        partial = self._options.get(CONF_PARTIAL, DEFAULT_PARTIAL)
        self.show = ((PART, AT_TIMES) if "part" in partial else ()) + ((SOME,) if "some" in partial else ())
        self.airports: dict[tuple[str, str], Airport] = {}
        self.feeds: dict[str, _Feed] = {}
        self._store: Store = Store(hass, 1, _STORE)
        self._ledger = Ledger()
        self._nms: _Feed | None = None
        self._nms_store: Store = Store(hass, 1, _NMS_STORE)
        self._nms_saved: tuple[int, dt.datetime | None] = (0, None)

    async def _async_setup(self) -> None:
        self.airports = await self.hass.async_add_executor_job(_table)
        self.feeds = {c: _Feed(make(c, [code for land, code in self.airports if land == c]))
                      for c in self.countries if c not in KEYED}
        keyed = [c for c in self.countries if c in KEYED]
        if keyed:
            # ! EVERY KEYED COUNTRY'S AIRPORTS, chosen or not: ticking another one must not need a second full load that day
            source = Nms({code: land for land, code in self.airports if land in KEYED}, self._options.get(CONF_NMS_KEY) or "",
                         self._options.get(CONF_NMS_SECRET) or "", self._options.get(CONF_NMS_SYSTEM) or "",
                         await self._nms_store.async_load())
            self._nms = _Feed(source)
            self.feeds.update((c, self._nms) for c in keyed)
        self._ledger = Ledger((await self._store.async_load() or {}).get("planned"))

    async def _read(self, feed: _Feed, now: dt.datetime) -> None:
        if feed.due is not None and now < feed.due:
            return
        try:
            await feed.source.read(notam_session(self.hass), self.hass.async_add_executor_job, now)
        except ReadFailed as err:
            feed.fails += 1
            wait = min(feed.source.every * 2 ** min(feed.fails - 1, 5), max(BACKOFF_MAX, feed.source.every))
            if err.retry_after is not None:
                wait = max(wait, dt.timedelta(seconds=min(err.retry_after, 3600)))
            feed.due, feed.status = now + wait, "failed: %s" % err
        else:
            feed.read_at, feed.fails, feed.status = now, 0, "ok"
            # a little under the tick, so that a source asked every two minutes is not skipped for a second's drift
            feed.due = now + feed.source.every - dt.timedelta(seconds=20)

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        feeds = list(dict.fromkeys(self.feeds.values()))
        await asyncio.gather(*(self._read(f, now) for f in feeds))
        await self._save_nms(now)
        live = [f for f in feeds if f.fresh(now)]
        if not live:
            raise UpdateFailed("; ".join("%s %s" % (c, f.status) for c, f in self.feeds.items()) or "no country chosen")
        notices: list[Notice] = [
            n._replace(longitude=self.airports[n.country, n.code].longitude) for f in live for n in f.source.notices
            if n.country in self.countries and (n.country, n.code) in self.airports]
        state = self._ledger.sort(notices, now, self.show)
        if self._ledger.changed:
            self._ledger.changed = False
            self._store.async_delay_save(lambda: {"planned": dict(self._ledger.kept)}, 30)
        found = {self.airports[k].label.lower(): (self.airports[k], n) for k, n in state["active"].items()}

        def codes(listed: list[str]) -> list[str]:
            return sorted({a.label for (_, code), a in self.airports.items() if code in listed})

        return {"found": found, "planned": codes(state["planned"]), "partial": codes(state["partial"])}

    async def _save_nms(self, now: dt.datetime) -> None:
        if self._nms is None or self._nms.read_at != now:
            return
        loads, saved = self._nms_saved
        if self._nms.source.loads != loads or saved is None or now - saved >= _NMS_SAVE:
            self._nms_saved = (self._nms.source.loads, now)
            await self._nms_store.async_save(self._nms.source.save())

    def held(self, key: str) -> tuple[Airport, Notice] | None:
        return ((self.data or {}).get("found") or {}).get(key)


class AirportMarker(GeolocationEvent):
    """One airport that is closed, wholly or in part, or under a ground stop."""

    _attr_should_poll = False
    _attr_source = DOMAIN
    _attr_unit_of_measurement = "km"
    _attr_icon = "mdi:airplane-alert"
    _unrecorded_attributes = frozenset({"marker_info", "marker_links"})

    def __init__(self, coordinator: AirportCoordinator, key: str, airport: Airport, country: str) -> None:
        self._coordinator, self.key, self._airport = coordinator, key, airport
        self._attr_latitude, self._attr_longitude = airport.latitude, airport.longitude
        self._attr_attribution = CREDIT[country][0]
        self.entity_id = f"geo_location.airport_restriction_{key}"

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success and self._coordinator.held(self.key) is not None

    @property
    def name(self) -> str:
        held = self._coordinator.held(self.key)
        return name(*held) if held else self._airport.name

    @property
    def distance(self) -> float | None:
        metres = ha_distance(self.hass.config.latitude, self.hass.config.longitude, self._attr_latitude, self._attr_longitude)
        return None if metres is None else round(metres / 1000)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        held = self._coordinator.held(self.key)
        return attributes(*held, dt_util.get_default_time_zone()) if held else {}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.async_add_listener(self.async_write_ha_state))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """An entity ID change happens in place (Home Assistant 2026.11, required by 2027.11; backlog 322)."""
        super().async_entity_id_changed(old_entity_id)


class RestrictedAirportCount(SensorEntity):
    """How many airports are marked now, why, and what was left out."""

    _attr_attribution = "FAA; NAV CANADA; NATS; Fintraffic ANS; NOTAM Management Service"
    _attr_should_poll = False
    _attr_icon = "mdi:airplane-alert"
    _attr_name = "Airport restrictions"
    _attr_native_unit_of_measurement = "airports"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: AirportCoordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_airport_restrictions"

    def _labels(self, *kinds: str) -> list[str]:
        found = (self._coordinator.data or {}).get("found") or {}
        return sorted(a.label for a, n in found.values() if n.kind in kinds)

    @property
    def available(self) -> bool:
        return self._coordinator.last_update_success

    @property
    def native_value(self) -> int:
        return len((self._coordinator.data or {}).get("found") or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self._coordinator.data or {}
        return {"closed": self._labels(CLOSURE), "ground_stops": self._labels(GROUND_STOP),
                "partly_closed": self._labels(PART, AT_TIMES, SOME),
                "planned_not_shown": data.get("planned", []), "partial_not_shown": data.get("partial", []),
                "sources": {c: f.status for c, f in self._coordinator.feeds.items()}}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.async_add_listener(self.async_write_ha_state))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """An entity ID change happens in place (Home Assistant 2026.11, required by 2027.11; backlog 322)."""
        super().async_entity_id_changed(old_entity_id)


def add_airport_markers(hass: HomeAssistant, entry: ConfigEntry, async_add_entities) -> None:
    """Markers for the airports restricted now, added and removed as that changes."""
    coordinator: AirportCoordinator = hass.data[DOMAIN][entry.entry_id]
    live: dict[str, AirportMarker] = {}

    @callback
    def _sync() -> None:
        if not coordinator.last_update_success:
            return  # unavailable, not removed: the answer may be back in two minutes
        found = (coordinator.data or {}).get("found") or {}
        new = [AirportMarker(coordinator, k, a, n.country) for k, (a, n) in found.items() if k not in live]
        live.update((e.key, e) for e in new)
        if new:
            async_add_entities(new)
        for gone in [k for k in live if k not in found]:
            hass.async_create_task(live.pop(gone).async_remove(force_remove=True))

    _sync()
    entry.async_on_unload(coordinator.async_add_listener(_sync))


async def async_forget(hass: HomeAssistant) -> None:
    """The entry was deleted: so are the list of planned closures and NMS's board."""
    await Store(hass, 1, _STORE).async_remove()
    await Store(hass, 1, _NMS_STORE).async_remove()
