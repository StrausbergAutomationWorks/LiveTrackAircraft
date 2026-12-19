"""Config flow for Live Track Aircraft."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import (
    LocationSelector, LocationSelectorConfig, SelectSelector, SelectSelectorConfig, SelectSelectorMode, TextSelector, TextSelectorConfig, TextSelectorType,
)

from .areas import parse_areas
from .centre import from_form, to_form
from .follow import parse_callsigns, parse_hexes
from .const import (
    CONF_ADSBLOL_KEY,
    CONF_COUNTRIES,
    CONF_FOLLOW_CALLSIGNS,
    CONF_FOLLOW_HEXES,
    CONF_KIND,
    CONF_LATITUDE,
    CONF_LOCATION,
    CONF_LONGITUDE,
    CONF_MAX_AIRCRAFT,
    CONF_MILITARY_AREAS,
    CONF_NMS_KEY,
    CONF_NMS_SECRET,
    CONF_NMS_SYSTEM,
    CONF_PARTIAL,
    CONF_PROXY,
    CONF_RADIUS_KM,
    CONF_SCAN_INTERVAL,
    DEFAULT_MAX_AIRCRAFT,
    DEFAULT_PARTIAL,
    DEFAULT_RADIUS_KM,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    ISSUES_URL,
    KIND_AIRPORTS,
    KIND_RU_AIRPORTS,
    MAX_MAX_AIRCRAFT,
    MAX_RADIUS_KM,
    MAX_SCAN_INTERVAL,
    MIN_MAX_AIRCRAFT,
    MIN_RADIUS_KM,
    MIN_SCAN_INTERVAL,
    PARTIAL_SHOWN,
)
from .airport_restrictions import notam_session
from .nms import Refused, check as check_nms
from .notam_sources import COUNTRIES, KEYED, NMS_URL
from .ru_channel import ReadFailed, check as check_channel, parse_proxy
from .ru_restrictions import channel_session

RU_TITLE = "Russian airport restrictions"
AIRPORTS_TITLE = "Airport restrictions"
_PROXY_EXAMPLE = "http://user:password@host:port"


def _title(cfg: dict[str, Any]) -> str:
    """What the integration card shows: where, and how far.

    e.g. "39.817, -84.050 - 56 km". Four decimal places is about 11 m, which
    is more than a radius of kilometres needs; three is about 110 m and reads
    without clutter.
    """
    return "%.3f, %.3f - %.0f km" % (
        float(cfg[CONF_LATITUDE]), float(cfg[CONF_LONGITUDE]),
        float(cfg[CONF_RADIUS_KM]))


def _from_dialog(user_input: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """The submitted dialog as stored, or the errors by field. The areas are stored as typed, and "" means none:
    the merged data-then-options read would otherwise bring back what a cleared field held."""
    values, error = from_form(user_input)
    if error is not None:
        return None, {CONF_LOCATION: error}
    text = (values.get(CONF_MILITARY_AREAS) or "").strip()
    error = parse_areas(text)[1]
    if error is not None:
        return None, {CONF_MILITARY_AREAS: error}
    values[CONF_MILITARY_AREAS] = text
    # A user's own watch list (follow.py, backlog 332): stored as typed, "" meaning none, as the areas.
    for key, parse in ((CONF_FOLLOW_HEXES, parse_hexes), (CONF_FOLLOW_CALLSIGNS, parse_callsigns)):
        text = (values.get(key) or "").strip()
        error = parse(text)[1]
        if error is not None:
            return None, {key: error}
        values[key] = text
    # The user's own adsb.lol API key (backlog 336): stored without surrounding spaces, "" meaning none.
    values[CONF_ADSBLOL_KEY] = (values.get(CONF_ADSBLOL_KEY) or "").strip()
    return values, {}


def _schema(defaults: dict[str, Any], hass) -> vol.Schema:
    # ! THE CENTRE IS THE USER'S CHOICE, NOT THE INSTANCE'S LOCATION.
    # It defaults to Home Assistant's own coordinates because that is what
    # most people want, but it is a FIELD, not an assumption. Somebody in
    # Germany may well want to watch O'Hare, and an integration that reads
    # hass.config and never asks makes that impossible. Added 2026-09-11
    # after exactly that was pointed out.
    #
    # ! A MAP MARKER, NOT TWO NUMBER FIELDS (backlog 192, option A, Lee
    # 2026-10-18). No radius circle: the radius stays a number in km below,
    # so it is exact and its limits are visible. The marker is converted back
    # to CONF_LATITUDE and CONF_LONGITUDE by centre.from_form before anything
    # is stored, and the range check lives there (the selector has none).
    return vol.Schema(
        {
            vol.Required(
                CONF_LOCATION,
                default=to_form(defaults, hass.config.latitude,
                                hass.config.longitude),
            ): LocationSelector(
                LocationSelectorConfig(radius=False, icon="mdi:airplane")),
            vol.Required(
                CONF_RADIUS_KM, default=defaults.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)
            ): vol.All(vol.Coerce(float), vol.Range(min=MIN_RADIUS_KM, max=MAX_RADIUS_KM)),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): vol.All(
                vol.Coerce(int),
                # ! The 15 s floor is MEASURED, not chosen. At 5 s, 196 of
                # 360 requests returned HTTP 429.
                vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
            ),
            vol.Required(
                CONF_MAX_AIRCRAFT,
                default=defaults.get(CONF_MAX_AIRCRAFT, DEFAULT_MAX_AIRCRAFT),
            ): vol.All(
                vol.Coerce(int),
                # ! A guard rail, not a display control. Thinning belongs to
                # the card. A ceiling is not a count (A2).
                vol.Range(min=MIN_MAX_AIRCRAFT, max=MAX_MAX_AIRCRAFT),
            ),
            # ! suggested_value, NOT default: with a default, clearing the field in the
            # dialog sends nothing and voluptuous would put the old value back.
            vol.Optional(
                CONF_MILITARY_AREAS,
                description={"suggested_value": defaults.get(CONF_MILITARY_AREAS, "")},
            ): str,
            # A user's own watch list (backlog 332): two fields, suggested_value for the same reason.
            vol.Optional(
                CONF_FOLLOW_HEXES,
                description={"suggested_value": defaults.get(CONF_FOLLOW_HEXES, "")},
            ): str,
            vol.Optional(
                CONF_FOLLOW_CALLSIGNS,
                description={"suggested_value": defaults.get(CONF_FOLLOW_CALLSIGNS, "")},
            ): str,
            # The user's own adsb.lol API key (backlog 336), masked; suggested_value so clearing it removes it.
            vol.Optional(
                CONF_ADSBLOL_KEY,
                description={"suggested_value": defaults.get(CONF_ADSBLOL_KEY, "")},
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            # ! NO ICON OPTIONS since 2026-09-25 (Lee): the icon is always
            # unrotated and disc-less, and the card turns it (icons.py).
        }
    )


def _proxy_schema(stored: str) -> vol.Schema:
    """One masked field; suggested_value so that clearing it removes the proxy."""
    return vol.Schema({vol.Optional(CONF_PROXY, description={"suggested_value": stored}):
                       TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))})


async def _check_proxy(hass, user_input: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """(the proxy as stored, "" meaning none; errors). The channel is read once, the way the entry would read it. A
    proxy that cannot be read as one is refused before anything is asked."""
    text = (user_input.get(CONF_PROXY) or "").strip()
    proxy = parse_proxy(text)
    if text and proxy is None:
        return text, {CONF_PROXY: "proxy_invalid"}
    verdict = await check_channel(channel_session(hass), proxy, hass.async_add_executor_job)
    if verdict != "ok":
        return text, {CONF_PROXY if proxy else "base": verdict}
    return text, {}


def _countries_schema(values: dict[str, Any]) -> vol.Schema:
    """A checkbox per country and per kind of partial closure, and the user's own NMS key and secret, masked (backlog 393). suggested_value, so that
    clearing them removes them."""
    secret = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
    return vol.Schema({
        vol.Required(CONF_COUNTRIES, default=values.get(CONF_COUNTRIES) or []): SelectSelector(SelectSelectorConfig(
            options=list(COUNTRIES), multiple=True, mode=SelectSelectorMode.LIST, translation_key="restriction_country")),
        vol.Optional(CONF_PARTIAL, default=values.get(CONF_PARTIAL, DEFAULT_PARTIAL)): SelectSelector(SelectSelectorConfig(
            options=list(PARTIAL_SHOWN), multiple=True, mode=SelectSelectorMode.LIST, translation_key="restriction_partial")),
        vol.Optional(CONF_NMS_KEY, description={"suggested_value": values.get(CONF_NMS_KEY, "")}): secret,
        vol.Optional(CONF_NMS_SECRET, description={"suggested_value": values.get(CONF_NMS_SECRET, "")}): secret,
    })


async def _check_countries(hass, user_input: dict[str, Any], stored: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """(what to store, errors). A new key is tried once, which also tells which of NMS's two systems it is for. While NMS does
    not answer, a key already accepted is kept, so that the countries can still be changed."""
    values = {CONF_COUNTRIES: [c for c in COUNTRIES if c in (user_input.get(CONF_COUNTRIES) or [])],
              CONF_PARTIAL: [p for p in PARTIAL_SHOWN if p in user_input.get(CONF_PARTIAL, DEFAULT_PARTIAL)],
              CONF_NMS_KEY: (user_input.get(CONF_NMS_KEY) or "").strip(),
              CONF_NMS_SECRET: (user_input.get(CONF_NMS_SECRET) or "").strip(), CONF_NMS_SYSTEM: ""}
    if not values[CONF_COUNTRIES]:
        return values, {CONF_COUNTRIES: "no_country"}
    if not values[CONF_NMS_KEY] and not values[CONF_NMS_SECRET]:
        needed = any(c in KEYED for c in values[CONF_COUNTRIES])
        return values, {CONF_NMS_KEY: "nms_needed"} if needed else {}
    for field in (CONF_NMS_KEY, CONF_NMS_SECRET):
        if not values[field]:
            return values, {field: "nms_both"}
    try:
        values[CONF_NMS_SYSTEM] = await check_nms(notam_session(hass), values[CONF_NMS_KEY], values[CONF_NMS_SECRET])
    except Refused:
        return values, {CONF_NMS_KEY: "nms_refused"}
    except ReadFailed:
        if not stored.get(CONF_NMS_SYSTEM) or any(stored.get(f) != values[f] for f in (CONF_NMS_KEY, CONF_NMS_SECRET)):
            return values, {"base": "nms_no_answer"}
        values[CONF_NMS_SYSTEM] = stored[CONF_NMS_SYSTEM]
    return values, {}


class LiveTrackAircraftConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the initial setup."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """What to add: an area of aircraft, airport restrictions (backlog 393), or the Russian ones (373)."""
        return self.async_show_menu(step_id="user", menu_options=["area", KIND_AIRPORTS, KIND_RU_AIRPORTS])

    async def async_step_airport_restrictions(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        # One per instance, so that no airport is drawn twice. Every country that needs no key is ticked to begin with.
        await self.async_set_unique_id(KIND_AIRPORTS)
        self._abort_if_unique_id_configured(error="airports_configured")
        values: dict[str, Any] = {CONF_COUNTRIES: [c for c in COUNTRIES if c not in KEYED]}
        errors: dict[str, str] = {}
        if user_input is not None:
            values, errors = await _check_countries(self.hass, user_input, {})
            if not errors:
                return self.async_create_entry(title=AIRPORTS_TITLE, data={CONF_KIND: KIND_AIRPORTS, **values})
        return self.async_show_form(
            step_id=KIND_AIRPORTS, data_schema=_countries_schema(values), errors=errors,
            description_placeholders={"issues_url": ISSUES_URL, "nms_url": NMS_URL})

    async def async_step_ru_airports(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        # One per instance: there is one channel.
        await self.async_set_unique_id(KIND_RU_AIRPORTS)
        self._abort_if_unique_id_configured(error="ru_airports_configured")
        errors: dict[str, str] = {}
        stored = ""
        if user_input is not None:
            stored, errors = await _check_proxy(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title=RU_TITLE, data={CONF_KIND: KIND_RU_AIRPORTS, CONF_PROXY: stored})
        return self.async_show_form(
            step_id=KIND_RU_AIRPORTS, data_schema=_proxy_schema(stored), errors=errors,
            description_placeholders={"issues_url": ISSUES_URL, "proxy_example": _PROXY_EXAMPLE})

    async def async_step_area(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            values, errors = _from_dialog(user_input)
            if not errors:
                # One entry per centre and radius.
                await self.async_set_unique_id(
                    "%.4f_%.4f_%s" % (values[CONF_LATITUDE],
                                      values[CONF_LONGITUDE],
                                      values[CONF_RADIUS_KM])
                )
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    # ! The title IS the integration card. It carries the three
                    # things that distinguish one entry from another - where,
                    # how far, and therefore what you are watching. "Aircraft
                    # within 56 km" said nothing about WHERE, which matters now
                    # that the centre is a free choice anywhere on earth.
                    title=_title(values),
                    data=values,
                )
        return self.async_show_form(
            step_id="area", data_schema=_schema({}, self.hass), errors=errors,
            description_placeholders={"issues_url": ISSUES_URL})

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        if entry.data.get(CONF_KIND) == KIND_RU_AIRPORTS:
            return RussianAirportsOptionsFlow(entry)
        if entry.data.get(CONF_KIND) == KIND_AIRPORTS:
            return AirportsOptionsFlow(entry)
        return LiveTrackAircraftOptionsFlow(entry)


class AirportsOptionsFlow(OptionsFlow):
    """The countries and the NMS key can be changed after setup."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return await self.async_step_airport_restrictions()

    async def async_step_airport_restrictions(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        stored = {**self._entry.data, **self._entry.options}
        values, errors = stored, {}
        if user_input is not None:
            values, errors = await _check_countries(self.hass, user_input, stored)
            if not errors:
                return self.async_create_entry(title="", data=values)
        return self.async_show_form(
            step_id=KIND_AIRPORTS, data_schema=_countries_schema(values), errors=errors,
            description_placeholders={"nms_url": NMS_URL})


class RussianAirportsOptionsFlow(OptionsFlow):
    """The proxy can be set, changed or removed after setup."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return await self.async_step_ru_airports()

    async def async_step_ru_airports(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        stored = {**self._entry.data, **self._entry.options}.get(CONF_PROXY) or ""
        if user_input is not None:
            stored, errors = await _check_proxy(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title="", data={CONF_PROXY: stored})
        return self.async_show_form(
            step_id=KIND_RU_AIRPORTS, data_schema=_proxy_schema(stored), errors=errors,
            description_placeholders={"proxy_example": _PROXY_EXAMPLE})


class LiveTrackAircraftOptionsFlow(OptionsFlow):
    """Allow the centre, radius, interval and cap to be changed after setup."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            values, errors = _from_dialog(user_input)
            if errors:
                user_input = None
        if user_input is not None:
            # ! Keep the card honest. Changing the centre or the radius
            # changes what this entry IS, so the title has to follow - a card
            # reading "39.817, -84.050 - 56 km" while pointed at Frankfurt
            # would be worse than no coordinates at all.
            #
            # ! Only on an explicit save. Home Assistant lets a user rename an
            # entry by hand, and doing this at setup would stomp that name on
            # every restart.
            #
            # ! TITLE AND OPTIONS IN ONE CALL. async_update_entry fires the
            # update listeners on ANY change, a title alone included, and our
            # listener reloads the entry. A title-only update here reloaded it
            # BEFORE Home Assistant stored the new options, and the entry kept
            # observing the old radius: measured 2026-09-19, options 156 km,
            # coordinator 155 km. Setting both together fires the listener once
            # with the new options in place; the options write Home Assistant
            # makes when this flow finishes then changes nothing and fires
            # nothing.
            #
            # ! STORED AS BEFORE: latitude and longitude as two keys (centre.py).
            self.hass.config_entries.async_update_entry(
                self._entry, title=_title(values), options=values)
            return self.async_create_entry(title="", data=values)
        return self.async_show_form(
            step_id="init",
            data_schema=_schema({**self._entry.data, **self._entry.options},
                                self.hass),
            errors=errors,
        )
