"""Live Track Aircraft - real-time ADS-B positions as geo_location entities."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval

from .registrations import REGISTRY
from .watch import WatchList
from .airport_download import TICK as AIRPORT_TICK, AirportDownloader
from .airport_restrictions import AirportCoordinator, async_forget
from .const import CONF_KIND, CONF_LATITUDE, CONF_LONGITUDE, DOMAIN, KIND_AIRPORTS, KIND_RU_AIRPORTS
from .coordinator import AircraftCoordinator
from .enforcement import TICK as LIST_TICK, async_refresh_list, async_setup_list, publish_federal
from saw_livetrack import adsb_poll, adsbdb
from .registrations import async_load_registry, async_refresh_registry
from .route_download import TICK as ROUTE_TICK, RouteDownloader
from .ru_restrictions import RestrictionCoordinator
from .shared_map_card import async_offer_map_card, async_withdraw_map_card
from .web import register as register_views

PLATFORMS: list[Platform] = [Platform.GEO_LOCATION, Platform.SENSOR]
HERE = Path(__file__).parent
_DL_KEY = f"{DOMAIN}_route_download"
_AIR_KEY = f"{DOMAIN}_airport_download"
# The worldwide watch list (watch.py): one per instance, like adsbdb, since
# adsb.fi limits per address and every entry reads the same answer.
_WATCH_KEY = f"{DOMAIN}_watch"


def _airports_recheck(hass: HomeAssistant) -> None:
    """After a new airport table is installed: every coordinator looks at it now."""
    for coordinator in hass.data.get(DOMAIN, {}).values():
        airports = getattr(coordinator, "airports", None)
        if airports is not None:
            airports.recheck()


def _routes_reopen(hass: HomeAssistant) -> None:
    """After a new route file is installed: every coordinator opens it now."""
    for coordinator in hass.data.get(DOMAIN, {}).values():
        routes = getattr(coordinator, "routes", None)
        if routes is not None:
            routes.reopen()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up from a config entry."""
    # Serves the rotated marker silhouettes, the user's own pictures and the
    # Planespotters photo lookup (backlog 361). Registered once per run: the
    # photo view holds the instance's lookups, so a second entry must not add
    # a second copy (web.register).
    register_views(hass)
    # LiveTrackMapCard, shipped in frontend/: served once per run, offered, and
    # the one dashboard resource row reconciled (backlog 291). Never raises.
    await async_offer_map_card(hass, DOMAIN, HERE / "frontend")

    # The other kinds of entry (backlog 373, 393): no aircraft, no registry, no downloads, only the airport notices.
    kind = entry.data.get(CONF_KIND)
    if kind in (KIND_RU_AIRPORTS, KIND_AIRPORTS):
        restrictions = (RestrictionCoordinator if kind == KIND_RU_AIRPORTS else AirportCoordinator)(hass, entry)
        await restrictions.async_config_entry_first_refresh()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = restrictions
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        entry.async_on_unload(entry.add_update_listener(_reload))
        return True

    coordinator = AircraftCoordinator(hass, entry)
    # adsbdb routes for callsigns FiledRoutesDB does not hold (backlog 292).
    # ONE client per instance, the library's (saw_livetrack.adsbdb, 0.2.47):
    # adsbdb limits by address, so every entry, and Live Track SALT beside it,
    # shares one budget, one queue and one in-memory cache. Set before the
    # first poll.
    coordinator.adsbdb = adsbdb.shared(hass.data)
    # The instance's ONE adsb.fi poll (saw_livetrack.adsb_poll, backlog 297),
    # shared with Live Track Enforcement Aircraft under its SAW-neutral key:
    # one 429 backoff for the house's IP, one union hex round a minute.
    coordinator.poll = adsb_poll.shared(hass.data)
    watch = hass.data.get(_WATCH_KEY)
    if watch is None:
        watch = hass.data[_WATCH_KEY] = WatchList(coordinator.poll)
    coordinator.watch = watch
    # The EnforcementAircraft list (enforcement.py, backlog 299): the cached
    # copy before the first poll, the release checked in the background, then
    # every hour (the reader holds a good check for 6 h).
    elist = coordinator.enforcement_list = await async_setup_list(hass)
    await coordinator.async_config_entry_first_refresh()
    hass.async_create_background_task(
        async_refresh_list(hass, elist), "live_track_aircraft_enforcement_list")

    async def _check_list(_now=None) -> None:
        await async_refresh_list(hass, elist)

    entry.async_on_unload(async_track_time_interval(hass, _check_list, LIST_TICK))

    # The government-aircraft table and the owner database. Load whatever
    # exists, then refresh in the background if it is stale.
    #
    # ! NOT SHARED WITH flights_above (corrected 2026-10-22). This read that
    # these were flights_above's own files, lifted verbatim. Since the
    # 2026-09-11 divergence the paths are SAW-neutral and ours -
    # .storage/saw_faa_gov_aircraft.json (saw_faa_gov_rotorcraft.json until
    # 2026-10-22) and .storage/saw_faa_owners.sqlite - while flights_above
    # keeps its own flights_above_gov_rotorcraft.json. Measured 2026-10-22:
    # no other component on the box names either SAW file.
    #
    # ! Dormant outside the US, and every failure path leaves tracking
    # untouched - the module degrades to None rather than raising.
    opts = {**entry.data, **entry.options}
    lat = opts.get(CONF_LATITUDE)
    lon = opts.get(CONF_LONGITUDE)
    await async_load_registry(hass, lat, lon)
    # The federal law-enforcement registrants, for Live Track Enforcement
    # Aircraft's nationwide watch (enforcement.publish_federal, backlog 297).
    publish_federal(hass)

    async def _refresh_registry(_now=None) -> None:
        if await async_refresh_registry(hass, lat, lon):
            publish_federal(hass)

    # Fire-and-forget at startup so a stale table is replaced without holding
    # setup up, then a daily tick that only checks the cache age - the real
    # cadence is REFRESH_DAYS.
    hass.async_create_background_task(
        _refresh_registry(), "live_track_aircraft_registry")
    entry.async_on_unload(
        async_track_time_interval(hass, _refresh_registry, timedelta(days=1))
    )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # The route artifact, downloaded from FiledRoutesDB's public release
    # (route_download.py). ONE downloader per instance, kept outside
    # hass.data[DOMAIN], which holds coordinators only; every entry's timer
    # asks it, and its own due() and lock keep that to one download.
    # Startup check in the background so setup is not held up by 4.6 MB.
    downloader = hass.data.get(_DL_KEY)
    if downloader is None:
        downloader = hass.data[_DL_KEY] = RouteDownloader(
            hass, lambda: _routes_reopen(hass))
    coordinator.route_download = downloader
    hass.async_create_background_task(
        downloader.async_check(startup=True), "live_track_aircraft_route_download")

    async def _check_routes(_now=None) -> None:
        await downloader.async_check()

    entry.async_on_unload(
        async_track_time_interval(hass, _check_routes, ROUTE_TICK))

    # The airport table, downloaded from AirportZones' public release
    # (airport_download.py, backlog 245). Same shape as the routes: one
    # downloader per instance, every entry's timer asks it, startup check in
    # the background.
    air = hass.data.get(_AIR_KEY)
    if air is None:
        air = hass.data[_AIR_KEY] = AirportDownloader(
            hass, lambda: _airports_recheck(hass))
    coordinator.airport_download = air
    hass.async_create_background_task(
        air.async_check(), "live_track_aircraft_airport_download")

    async def _check_airports(_now=None) -> None:
        await air.async_check()

    entry.async_on_unload(
        async_track_time_interval(hass, _check_airports, AIRPORT_TICK))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry. The map card is NOT withdrawn here: every restart
    and reload unloads, and that is not an uninstall (card SSOT 67.6);
    async_remove_entry does it."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        # Its claims go, so Live Track Enforcement Aircraft draws those aircraft again.
        poll = getattr(coordinator, "poll", None)
        if poll is not None:
            poll.release(coordinator.claim_key)
        # Its followed call signs go from the call-sign round (backlog 332); its followed hexes went with the poll's.
        watch = getattr(coordinator, "watch", None)
        if watch is not None:
            watch.release(coordinator.claim_key)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """An entry was deleted. The domain's LAST entry withdraws the map card."""
    if entry.data.get(CONF_KIND) == KIND_AIRPORTS:
        await async_forget(hass)
    if not [e for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id]:
        await async_withdraw_map_card(hass, DOMAIN)


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when options change.

    ! A config-entry reload does NOT re-import a Python module (D6a-0c).
    Changing code, or adding a platform, needs a FULL Home Assistant restart.
    This only re-reads the options.
    """
    await hass.config_entries.async_reload(entry.entry_id)
