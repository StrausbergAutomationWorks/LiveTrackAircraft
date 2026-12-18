"""Coordinator: poll a source, hold two DISTINCT fixes per aircraft.

Contract: 10_SEED/05_SHARED_LESSONS.md section D.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.location import distance as _distance

from .const import (
    CONF_ADSBLOL_KEY,
    CONF_FOLLOW_CALLSIGNS,
    CONF_FOLLOW_HEXES,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MAX_AIRCRAFT,
    CONF_MILITARY_AREAS,
    CONF_RADIUS_KM,
    CONF_SCAN_INTERVAL,
    DEFAULT_MAX_AIRCRAFT,
    DEFAULT_RADIUS_KM,
    DEFAULT_SCAN_INTERVAL,
    MAX_SEGMENT_S,
    MAX_TRANSIENT_FAILURES,
    SLOW_GROUND_SPEED_KMH,
)
from .sources.adsb import fetch, short_floor
from .sources.base import Observation, SourceError
from . import icons
from .aircraft import classify, describe_aircraft, lookup_manufacturer
from .pictures import DIR_NAME as PICTURES_DIR, Overrides, apply as apply_picture
from .airframe import map_layer
from .map_keys import object_ids, registry_registration
from .airlines import airline_short, lookup_operator
from .registrations import from_feed_flags, lookup_government, lookup_owner, prettify_owner
from .routes import RouteStore
from .airports import AirportStore
from .route_check import (FILED, IMPLAUSIBLE, choose_leg, doubtful_fields, no_fit_fields, set_loop_safe,
                          why_doubtful)
from .lookups import PollLookups, resolve as resolve_lookups
from .airport_display import shown_code, shown_name
from .eta import estimated_arrival
from .areas import label as area_label, parse_areas
from .follow import parse_callsigns, parse_hexes
from .watch import PRESIDENTIAL, WHY_FOLLOWED, WHY_MILITARY_AREA
from .cap import apply_cap
from saw_livetrack.adsb_poll import km_between
from saw_livetrack.adsbdb import ROUTE_SOURCE as ADSBDB_SOURCE, choose as adsbdb_choose
from saw_livetrack.enforcement_list import (CHARTER, CHARTER_FLIGHT_LABEL, CHARTER_LABEL, WATCHED,
                                            ice_air_callsign)

_LOGGER = logging.getLogger(__name__)

Fix = tuple[float, float, int]  # lat, lon, observed_at


def _iso(epoch_s: int) -> str:
    """Epoch seconds -> ISO 8601 UTC, the D0 form for an instant.

    ! Fixes stay integer epoch seconds INTERNALLY - the new/duplicate test
    and segment_duration_s are integer arithmetic on them. Only the emitted
    attribute is converted, here, at the boundary.
    """
    return datetime.fromtimestamp(epoch_s, UTC).isoformat()


class AircraftCoordinator(DataUpdateCoordinator):
    """Poll an ADS-B source and expose one record per aircraft."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        opts = {**entry.data, **entry.options}
        self.latitude = float(opts.get(CONF_LATITUDE, hass.config.latitude))
        self.longitude = float(opts.get(CONF_LONGITUDE, hass.config.longitude))
        self.radius_km = float(opts.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM))
        self.max_aircraft = int(opts.get(CONF_MAX_AIRCRAFT, DEFAULT_MAX_AIRCRAFT))
        # Military watch areas (areas.py). The dialog refuses a bad field, so [] here only means none.
        self.military_areas = parse_areas(opts.get(CONF_MILITARY_AREAS))[0]
        # A user's own watch list (follow.py, backlog 332). The dialog refuses a bad field, so [] here only means none.
        self.follow_hexes = parse_hexes(opts.get(CONF_FOLLOW_HEXES))[0]
        self.follow_callsigns = parse_callsigns(opts.get(CONF_FOLLOW_CALLSIGNS))[0]
        # The user's own adsb.lol API key (backlog 336); "" means keyless.
        self.adsblol_key = str(opts.get(CONF_ADSBLOL_KEY) or "").strip()

        super().__init__(
            hass,
            _LOGGER,
            name="Live Track Aircraft",
            update_interval=timedelta(
                seconds=int(opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            ),
        )
        self._session = async_get_clientsession(hass)

        # TWO fixes per aircraft, keyed on the ICAO hex.
        #
        # ! They must be DISTINCT observations, not merely consecutive ones.
        # Measured on Live Track South Shore 2026-09-11: when the poll
        # interval and the publish interval are close, they ALIAS and roughly
        # one poll in three returns an observation identical to the last.
        # Storing those duplicates collapses the segment to zero length, so
        # course_deg and the previous_* fields appear and vanish on alternate
        # updates - which the map renders as a stutter. Every individual
        # omission is correct, which is what makes it hard to see; only the
        # sequence is wrong.
        #
        # ! This integration is exposed to it. The scan floor is 15 s and the
        # measured p50 update gap is 10 s, but slow and stationary aircraft
        # sit at p50 15 s and p95 80 s - so duplicates are certain for part
        # of the population.
        self._fix: dict[str, Fix] = {}
        self._prev_fix: dict[str, Fix] = {}
        # Last bearing actually used for a marker, per aircraft. A slow
        # aircraft's course is noise, and this is what is held instead.
        self._angle: dict[str, float] = {}
        # The last record actually published, per aircraft. An observation
        # OLDER than the retained fix re-publishes this unchanged - see
        # _record. SSOT "2026-09-22 EVENING - THE STALE BOUNCE".
        self._last_rec: dict[str, dict[str, Any]] = {}

        self._consecutive_failures = 0
        self._last_good: dict[str, Any] | None = None
        # How many aircraft the last good poll carried, before any filter:
        # what the short-answer guard in sources/adsb.py compares against.
        self._last_obs_count: int | None = None
        # Tiltrotor picture per aircraft (cruise or hover), for the speed gap.
        self._tilt_forward: dict[str, bool] = {}

        # The shared route artifact. Absent or stale means no route fields
        # and nothing else changes - see routes.py.
        self.routes = RouteStore(hass)
        # The instance's RouteDownloader (route_download.py), set by
        # __init__.py; read only for the count sensor's status attribute.
        self.route_download = None
        # The instance's EnforcementAircraft reader (enforcement.py, backlog
        # 299), set by __init__.py before the first poll.
        self.enforcement_list = None
        # The instance's AirportDownloader (airport_download.py), set by
        # __init__.py; only its status is read here.
        self.airport_download = None
        # The instance's adsbdb client (saw_livetrack.adsbdb, backlog 292), set by
        # __init__.py: routes for callsigns FiledRoutesDB does not hold.
        # None means filed routes only.
        self.adsbdb = None
        # The shared airport table: coordinates and time zones per airport.
        # Absent means every route reports route_check "unchecked" and
        # nothing else changes - see airports.py.
        self.airports = AirportStore(hass)
        # ! NOTHING ABOVE IS READ ON THE EVENT LOOP (hacs/default#14501 items 2
        # and 3): each poll resolves what _record needs from these stores and
        # the owner table in ONE executor job (lookups.py) and _record reads
        # only that; route_check builds no time zone on the loop.
        self._lk = PollLookups()
        set_loop_safe(True)
        # The user's own pictures, by hex (pictures.py, Lee 2026-10-21). The
        # view needs a sign-in since 0.1.3 (hacs/default#14501 item 1), so each
        # URL is signed as Home Assistant's own content user, not as whoever's
        # request happened to set the entry up (that user's token can be
        # revoked, and with it every URL signed under it).
        self.pictures = Overrides(
            hass.config.path(PICTURES_DIR),
            signer=lambda url, seconds: async_sign_path(
                hass, url, timedelta(seconds=seconds), use_content_user=True))
        # The worldwide watch list (watch.py), set by __init__.py; None
        # means the circle only.
        self.watch = None
        # The instance's shared adsb.fi poll (saw_livetrack.adsb_poll, backlog
        # 297), set by __init__.py: the circle is asked through it, and the
        # hexes drawn here are claimed in it so Live Track Enforcement
        # Aircraft skips them (decision A: inside this circle every aircraft
        # is this integration's).
        self.poll = None
        # One claim per entry, so two entries' circles do not overwrite each other.
        self.claim_key = "live_track_aircraft/%s" % entry.entry_id

    def _backoff_status(self) -> dict[str, str]:
        return self.poll.backoff.status() if self.poll is not None else {}

    async def _async_update_data(self) -> dict[str, Any]:
        now = time.time()
        # The user's own adsb.lol API key (backlog 336), given to the shared poll before any request, so the
        # circle's fallback carries it too; poll.release drops it when the entry unloads.
        if self.poll is not None:
            self.poll.set_key(self.claim_key, self.adsblol_key)
        try:
            # ! A 200 carrying under half the last good count is a SHORT
            # answer, not an empty sky (measured 2026-09-25, sources/adsb.py).
            source_name, observations = await fetch(
                self._session, self.latitude, self.longitude, self.radius_km, now,
                min_expected=short_floor(self._last_obs_count), poll=self.poll,
                consumer=self.claim_key,
            )
        except SourceError as err:
            self._consecutive_failures += 1
            if (self._consecutive_failures <= MAX_TRANSIENT_FAILURES
                    and self._last_good is not None):
                # ! Serve the previous result rather than blanking the map.
                # A rate-limited coordinator that returns nothing looks
                # EXACTLY like an empty sky - no error, no log line, aircraft
                # simply gone. The count sensor's source attribute and the
                # entity ages are what make this visible as stale rather than
                # absent.
                _LOGGER.debug(
                    "All sources failed (%s consecutive): %s; serving the "
                    "previous result", self._consecutive_failures, err)
                # The aircraft are the last good ones; the backoff is NOW.
                return {**self._last_good, "source_backoff": self._backoff_status()}
            raise UpdateFailed(
                f"all sources failed ({self._consecutive_failures} consecutive): {err}"
            ) from err
        self._consecutive_failures = 0
        self._last_obs_count = len(observations)

        # The pictures folder, listed at most once a minute, off the loop.
        if self.pictures.due(now):
            await self.hass.async_add_executor_job(self.pictures.scan)

        # ! EVERY OBSERVATION THIS POLL DRAWS IS GATHERED BEFORE ANY RECORD IS BUILT (hacs/default#14501 item 2),
        # so ONE executor job resolves everything _record reads from disk: legs and leg times per call sign, the
        # airports they name, the owner per hex, and their time zones (lookups.py). So the watch list's round is
        # asked here, ahead of the circle's records; what it finds is still DRAWN after the cap, below.
        # ! A USER'S OWN WATCH LIST (follow.py, backlog 332) is named before the round, per entry: the hexes join the
        # shared poll's union round under this entry's key (poll.release drops them on unload), the call signs the
        # watch list's call-sign round. Set every poll, so an options change is in the next round.
        if self.poll is not None:
            self.poll.set_hexes(self.claim_key, self.follow_hexes)
        if self.watch is not None:
            self.watch.set_callsigns(self.claim_key, self.follow_callsigns)
        if self.watch is not None and self.watch.due():
            await self.watch.async_fetch(self._session, now)
        watch_found = list(self.watch.observations()) if self.watch is not None else []
        # Military-flagged aircraft in this entry's watch areas, from the watch list's military request.
        military_found, military_counts = (
            self.watch.in_areas(self.military_areas)
            if self.watch is not None and self.military_areas else ([], []))
        # Each followed hex and each aircraft broadcasting a followed call sign, from requests already made.
        followed: dict[str, Observation] = {}
        if self.poll is not None and self.follow_hexes:
            followed.update((o.identity, o) for o in self.poll.hex_observations(self.claim_key))
        if self.watch is not None and self.follow_callsigns:
            for o in self.watch.callsign_observations(self.follow_callsigns):
                followed.setdefault(o.identity, o)
        self._lk = await self._async_lookups(
            [*observations, *watch_found, *military_found, *followed.values()], now)

        aircraft: dict[str, dict[str, Any]] = {}
        for obs in observations:
            rec = self._record(obs)
            if rec is not None:
                aircraft[obs.identity] = rec

        # adsbdb lookups queued by _record for FiledRoutesDB misses (backlog
        # 292) are worked in the BACKGROUND, so a slow answer never holds a
        # poll up; the next poll reads them from the cache. One drain at a
        # time: a second start returns at once.
        if self.adsbdb is not None and self.adsbdb.pending:
            self.hass.async_create_background_task(
                self.adsbdb.async_drain(self._session), "live_track_aircraft_adsbdb")

        # The TRUE number in radius, before any cap. A capped count cannot
        # distinguish a quiet sky from a clipped list.
        in_range = len(aircraft)

        # ! The cap is a GUARD RAIL, not a display control, and if it ever
        # bites it says so. Silent truncation is indistinguishable from a
        # dead feed - measured on Live Track Ships, a cap of 50 truncated 36%
        # of samples. Nearest first, so what survives is what is overhead.
        # ! Listed aircraft (sourced, detected_unconfirmed and, since backlog
        # 313, ice_air_charter: every status but cleared) are exempt and kept
        # wherever they are in the circle (cap.py, Lee 2026-10-25, 2026-10-29).
        elist = self.enforcement_list
        # ! An ICE Air flight (its call sign; backlog 313 part 2) is kept past the cap too, listed or not.
        before_cap = aircraft
        listed = ((lambda h: elist.status(h) in WATCHED or bool(before_cap[h].get("ice_air_flight")))
                  if elist is not None else (lambda h: bool(before_cap[h].get("ice_air_flight"))))
        aircraft, capped, listed_over_cap = apply_cap(aircraft, self.max_aircraft, listed)
        if capped:
            _LOGGER.warning(
                "Live Track Aircraft: %s aircraft in radius, publishing the "
                "nearest %s and %s listed beyond them. Raise max_aircraft if "
                "this is not what you want.",
                in_range, self.max_aircraft, listed_over_cap)

        # ! THE WATCH LIST, ADDED AFTER THE CAP (watch.py, Lee 2026-10-21):
        # the presidential airframes, the 89th Airlift Wing and escorts,
        # wherever they are, through the shared poll's hex round. The
        # nationwide enforcement watch moved to Live Track Enforcement
        # Aircraft (backlog 297). An aircraft already in the circle is only
        # tagged, never built twice; the cap never drops a watched one.
        watched = 0
        # (The round was asked, and its observations gathered, before the circle's records: see above.)
        if self.watch is not None:
            for obs in watch_found:
                why = self.watch.why(obs.identity)
                if obs.identity in aircraft:
                    aircraft[obs.identity]["watch"] = why
                    continue
                rec = self._record(obs)
                if rec is None:
                    continue
                rec["watch"] = why
                rec["outside_radius"] = True
                aircraft[obs.identity] = rec
                watched += 1

        # ! MILITARY WATCH AREAS, ALSO AFTER THE CAP (Lee 2026-11-02 22:59): every military-flagged aircraft inside the
        # circles this entry names, from the watch list's military request, so they cost no request of their own. In
        # this entry's circle but past the cap is still drawn; already drawn is only tagged, never built twice.
        # (military_found was gathered before the circle's records: see above.)
        for obs in military_found:
            if obs.identity in aircraft:
                aircraft[obs.identity].setdefault("watch", WHY_MILITARY_AREA)
                continue
            rec = self._record(obs)
            if rec is None:
                continue
            rec["watch"] = WHY_MILITARY_AREA
            rec["outside_radius"] = km_between(self.latitude, self.longitude, obs.latitude,
                                               obs.longitude) > self.radius_km
            aircraft[obs.identity] = rec

        # ! A USER'S OWN WATCH LIST, ALSO AFTER THE CAP (backlog 332): each followed hex and each aircraft broadcasting
        # a followed call sign, wherever it is, from requests already made (hex round, call-sign round). In the circle
        # it is only tagged, keeping any earlier reason (presidential, military area); never built twice.
        # (followed was gathered before the circle's records: see above.)
        for obs in followed.values():
            if obs.identity in aircraft:
                aircraft[obs.identity].setdefault("watch", WHY_FOLLOWED)
                continue
            rec = self._record(obs)
            if rec is None:
                continue
            rec["watch"] = WHY_FOLLOWED
            rec["outside_radius"] = km_between(self.latitude, self.longitude, obs.latitude,
                                               obs.longitude) > self.radius_km
            aircraft[obs.identity] = rec

        # Forget fixes for aircraft no longer in the feed, so one returning
        # tomorrow starts a fresh segment rather than interpolating across a
        # gap of hours.
        for gone in [k for k in self._fix if k not in aircraft]:
            del self._fix[gone]
            self._prev_fix.pop(gone, None)
            self._angle.pop(gone, None)
            self._last_rec.pop(gone, None)
            self._tilt_forward.pop(gone, None)

        # ! WHAT THIS INTEGRATION DRAWS IS CLAIMED in the shared poll, so Live
        # Track Enforcement Aircraft skips it: one aircraft, one marker
        # (decision A, Lee 2026-10-24 01:29).
        if self.poll is not None:
            self.poll.claim(self.claim_key, aircraft)

        result = {
            "aircraft": aircraft,
            "in_range": in_range,
            "published": len(aircraft),
            "capped": capped,
            "listed_over_cap": listed_over_cap,
            "source": source_name,
            # {source: resume time} for sources skipped after HTTP 429;
            # empty when none is. Backlog item 244.
            "source_backoff": self._backoff_status(),
            "radius_km": self.radius_km,
            # Watched aircraft outside the circle (watch.py), and the watch
            # list's last round: idle, ok, waiting, or the failure.
            "watched": watched,
            "watch_status": getattr(self.watch, "status", None),
            # Military-flagged aircraft inside this entry's watch areas: all of them, and per circle.
            "military_in_areas": len(military_found),
            "military_by_area": {area_label(a): n for a, n in zip(self.military_areas, military_counts)},
            # A user's own watch list (backlog 332): how many hexes and call signs this entry follows, how many
            # aircraft of them are in the air now, and the call-sign round's last result (None with no call signs).
            "followed_asked": len(self.follow_hexes) + len(self.follow_callsigns),
            "followed_found": len(followed),
            "follow_status": (getattr(self.watch, "callsign_status", None)
                              if self.follow_callsigns else None),
        }
        self._last_good = result
        return result

    async def _async_lookups(self, observations: list[Observation], now: float) -> PollLookups:
        """What _record reads from disk for every observation this poll draws, in ONE executor job.

        hacs/default#14501 item 2 (Frenck 2026-11-19). The airports of adsbdb's routes are resolved too: peek()
        reads adsbdb's in-memory cache and changes nothing, so the route() _record asks for later finds its
        airports here (one that arrives in between waits a poll, lookups.py).
        """
        extra: list[str] = []
        if self.adsbdb is not None:
            for obs in observations:
                route = self.adsbdb.peek(obs.callsign, now)
                if route:
                    extra += [route.get("origin_icao"), route.get("destination_icao")]
        return await self.hass.async_add_executor_job(
            resolve_lookups, self.routes, self.airports, lookup_owner, observations, extra)

    def _record(self, obs: Observation) -> dict[str, Any] | None:
        """One Observation to the record the entities read. Reads no disk: self._lk."""
        here = (round(obs.latitude, 6), round(obs.longitude, 6))

        # Advance only on a genuinely NEW observation - see the note on
        # _fix above. A duplicate poll re-emits the same segment instead of
        # destroying it.
        #
        # ! AND NEVER GO BACKWARDS. A regressing observed_at produces a
        # negative segment, which fails the 0 < seg guard below and drops the
        # previous_* fields - the same visible stutter as a duplicate.
        # Measured 2026-09-11 before the source was moved onto the feed's own
        # clock; belt and braces now that it is, because a source that
        # reorders records must not be able to reintroduce it.
        cur = self._fix.get(obs.identity)

        # ! DROP A STALE OBSERVATION ENTIRELY. An observation OLDER than the
        # fix already held is not news; it is the other feed not having caught
        # up on this aircraft yet. Until 2026-09-22 the fix correctly refused
        # to advance, but the record was still built from THIS observation -
        # its position, course, speed and altitude, under the NEWER
        # observed_at - so the marker was thrown back along its own track and
        # forward again on the next poll: an exact A-B-A. Measured: 15 of 27
        # reversals in a 10-minute capture, while adsb.lol and adsb.fi
        # alternated on every poll. Every field of a stale observation is
        # stale, so none of it is used - not even for the held bearing.
        # Re-publish what was already published instead. Dropping the
        # aircraft from the result would be worse: the forget loop would
        # discard both fixes and it would return as a fresh segment.
        #
        # ! EQUAL IS NOT NEWER EITHER. The same capture found 10 events where
        # the two feeds reported the SAME whole second at positions 1-67 m
        # apart (0.0-1.9 s of travel) - two decodes of one second. Treated as
        # new, each one made a zero-length segment, dropped previous_* and
        # flicked the marker back and forth. Within ONE feed, the same second
        # at a different position cannot occur 15 s apart: observed_at is
        # feed now minus seen_pos, so a repeat second is a repeat fix.
        # SSOT "2026-09-22 EVENING - THE STALE BOUNCE".
        if cur is not None and obs.observed_at <= cur[2]:
            held = self._last_rec.get(obs.identity)
            if held is not None:
                return held

        is_new = cur is None or (
            obs.observed_at > cur[2] or
            (obs.observed_at == cur[2] and (cur[0], cur[1]) != here)
        )
        if is_new:
            if cur is not None:
                self._prev_fix[obs.identity] = cur
            self._fix[obs.identity] = (here[0], here[1], obs.observed_at)

        latest = self._fix[obs.identity]
        prev = self._prev_fix.get(obs.identity)

        metres = _distance(self.latitude, self.longitude, here[0], here[1])
        if metres is None:
            return None

        rec: dict[str, Any] = {
            "identity": obs.identity,
            "latitude": here[0],
            "longitude": here[1],
            "observed_at": _iso(latest[2]),
            "last_seen": _iso(latest[2]),
            "distance_km": metres / 1000,
        }

        # Absent values are OMITTED, never sentinels (D0): a wrong value is
        # worse than a missing one because the consumer cannot tell.
        for key, value in (
            ("callsign", obs.callsign),
            ("registration", obs.registration),
            ("emitter_category", obs.emitter_category),
            ("squawk", obs.squawk),
            ("altitude_m", obs.altitude_m),
            ("speed_kmh", obs.speed_kmh),
            ("vertical_rate_ms", obs.vertical_rate_ms),
            # ! Two different fields. heading_deg is where it POINTS and is
            # measured at roughly 1% of AIRBORNE aircraft - it is a ground
            # field. course_deg is where it is GOING.
            ("heading_deg", obs.heading_deg),
            ("course_deg", obs.course_deg),
        ):
            if value is not None:
                rec[key] = value

        rec.update(self._describe(obs))
        # The presidential airframes are named by hex (watch.PRESIDENTIAL),
        # never by callsign: a callsign proves nothing about who is aboard.
        if obs.identity in PRESIDENTIAL:
            rec["presidential_airframe"] = PRESIDENTIAL[obs.identity]

        # ! THE MARKER LABEL IS DECIDED LAST, because it depends on what the
        # lookups returned. The map renders this attribute and nothing else.
        rec["marker_label"] = _marker_label(obs, rec)

        # --- route ------------------------------------------------------
        # ! Read from the shared artifact, never resolved live. No artifact
        # means no route keys at all - the aircraft is still tracked.
        #
        # ! EVERY LEG IS TESTED, since 2026-09-22. The artifact holds every
        # leg a callsign has been seen on; choose_leg tests each against this
        # aircraft's position (route_check.py) using airport coordinates from
        # the shared airport table, and prefers a plausible leg whose
        # destination lies AHEAD on the course - which is what separates A-B
        # from B-A. Before this, the most-observed leg was published unchecked.
        #
        # ! A ROUTE THAT DOES NOT FIT IS NOT PUBLISHED (backlog 281,
        # 2026-10-06; until 0.1.8 it was flagged and shown). Only
        # `route_check: implausible` is, which the map card turns into
        # "New route < 24hrs old", and only while the route file is itself
        # under 24 hours old (2026-12-16) - route_check.no_fit_fields.
        #
        # ! FILED routes are judged with the FILED profile (Lee, 2026-09-22):
        # filed flight plans are current, so they carry more weight than a
        # schedule snapshot like adsbdb. See route_check.PROFILES. Every
        # rejecting threshold there is relative, so it holds worldwide.
        #
        # ! WHICH LEG uses TIMES and FLIGHT PHASE, since 2026-09-23 (Lee):
        # the leg whose typical departure-to-arrival window holds the time of
        # this fix outranks history, and a low aircraft's climb or descent
        # says which END of the leg is near. See route_check "WHICH LEG".
        # Times are optional; without them the ranking falls back.
        # ! FROM THIS POLL'S LOOKUPS ONLY (lookups.py, hacs/default#14501 item 2): resolved in the poll's
        # executor job, so no SQLite, stat or tzdata read happens here on the event loop.
        lk = self._lk
        leg, verdict, considered = choose_leg(
            lk.legs(obs.callsign), lk.airport,
            here[0], here[1],
            None if obs.altitude_m is None else obs.altitude_m * 3.28084,
            obs.course_deg, profile=FILED,
            vertical_rate_ms=obs.vertical_rate_ms,
            now=latest[2],
            times=lk.leg_times(obs.callsign))
        source = "saw_filed_routes"
        # A filed leg that fits and is still probably wrong is not published
        # either, nor any for an aircraft flying under its own registration
        # (backlog 392, route_check.why_doubtful). Like an implausible one it
        # does not fall through to adsbdb.
        doubt = (why_doubtful(leg, verdict, lk.legs(obs.callsign), lk.airport, here[0], here[1],
                              obs.callsign, obs.registration) if leg else None)
        # ! ADSBDB ONLY WHEN FiledRoutesDB HAS NO ROUTE AT ALL (backlog 292).
        # FiledRoutesDB is US-filed flights only, so abroad it is always a
        # miss. Lee 2026-10-19: every miss falls through, in the US too. A
        # filed leg judged implausible does NOT fall through: filed carries
        # more weight. The answer comes from the in-memory cache; a callsign
        # not asked yet is queued and gets its route on a later poll. Judged
        # with the strict schedule rules and published only when it fits
        # (saw_livetrack.adsbdb.choose).
        if not leg and self.adsbdb is not None:
            leg, verdict, considered = adsbdb_choose(
                self.adsbdb.route(obs.callsign, latest[2]), lk.airport,
                here[0], here[1],
                None if obs.altitude_m is None else obs.altitude_m * 3.28084)
            source = ADSBDB_SOURCE
        if doubt:
            rec.update(doubtful_fields(leg, doubt, considered))
        elif leg and verdict == IMPLAUSIBLE:
            rec.update(no_fit_fields(leg, considered, lk.routes_current))
        elif leg:
            # ! The codes and names are what is SHOWN (airport_display.py,
            # Lee 2026-10-19: KDJT/DJT published as KPBI/PBI, named Palm Beach
            # International Airport). Everything above used the codes as
            # reported; this changes only what is published.
            for end in ("origin", "destination"):
                reported = leg[end + "_icao"]
                rec[end + "_icao"] = shown_code(reported)
                found = lk.airport(reported)
                name = shown_name(reported, (found or {}).get("ident"), (found or {}).get("name"))
                if name:
                    rec[end + "_name"] = name
            # How often FiledRoutesDB saw the leg; adsbdb has no such count,
            # and an absent value is omitted, never a sentinel (D0).
            if leg.get("route_observations") is not None:
                rec["route_observations"] = leg["route_observations"]
            rec["route_source"] = source
            rec["route_check"] = verdict
            rec["route_check_rule"] = leg["route_check_rule"]
            rec["route_time_check"] = leg["route_time_check"]
            rec["route_candidates"] = considered
            for key in ("origin_tz", "destination_tz"):
                if leg.get(key):
                    rec[key] = leg[key]
            # An ETA by Flights Above's method (eta.py, 2026-10-03), for every
            # leg that gets this far.
            eta = estimated_arrival(leg, here[0], here[1], obs.speed_kmh,
                                    obs.emitter_category, latest[2])
            if eta is not None:
                rec["arrival_estimated_at"] = _iso(round(eta))

        # ! previous_* let the map INTERPOLATE between two MEASURED fixes.
        # There is no max_extrapolation_s here and that is deliberate: this
        # integration PASSES the D3b eligibility test and declines. 73.5% of
        # update events carry course and motion together, so extrapolation is
        # permitted - but interpolation covers 100% of aircraft, animates
        # only between observed points, and cannot be wrong during a turn, a
        # hold or an approach. "No extrapolation" is NOT "no motion".
        if prev is not None:
            segment = latest[2] - prev[2]
            if 0 < segment <= MAX_SEGMENT_S:
                rec["previous_latitude"] = prev[0]
                rec["previous_longitude"] = prev[1]
                rec["previous_observed_at"] = _iso(prev[2])
                rec["segment_duration_s"] = segment

        self._last_rec[obs.identity] = rec
        return rec

    # ------------------------------------------------------------------
    # Enrichment. Nothing in the ADS-B feed names an aircraft or an
    # operator: `r` is an N-number and `t` is a four-letter designator.
    # ! A watcher gets nothing from "N746SK". These lookups are the whole
    # difference between a dot and "SkyWest CRJ-700".
    #
    # ! ALL FOUR MODULES ARE LIFTED VERBATIM and every one degrades to None
    # on any failure path, so enrichment can never break tracking.
    # ------------------------------------------------------------------
    # ! NO LONGER A STATICMETHOD, deliberately. It was pure while every
    # enrichment was a lookup. It now needs two pieces of instance state: the
    # last bearing used for this aircraft, so a slow one can hold it, and
    # whether the map card is doing the rotating.
    def _describe(self, obs: Observation) -> dict[str, Any]:
        out: dict[str, Any] = {}

        # --- type -------------------------------------------------------
        if obs.type_code:
            out["aircraft_type"] = obs.type_code
            name = describe_aircraft(obs.type_code)
            if name:
                out["aircraft_name"] = name
            maker = lookup_manufacturer(obs.type_code)
            if maker:
                out["aircraft_manufacturer"] = maker

        # --- what KIND of aircraft, and what to draw --------------------
        # ! From emitter_category, which the feed supplies on effectively
        # every aircraft. A7 is rotorcraft, and this integration is called
        # Aircraft precisely because rotorcraft are not an edge case here.
        icon_category, category_label, icon = classify(
            obs.emitter_category, obs.type_code)
        out["icon_category"] = icon_category
        out["category_label"] = category_label
        out["icon"] = icon
        # ! THE LAYER, from the same decider as the silhouette and the tone
        # (airframe.is_rotorcraft), so they cannot disagree: air_low for a
        # rotorcraft, air otherwise. The card owns the offsets (D10).
        out["map_layer"] = map_layer(obs.emitter_category, obs.type_code)

        # --- the marker silhouette, pointing where it is going ----------
        # ! ROTATE BY HEADING, FALL BACK TO COURSE - 05_SHARED_LESSONS D2.
        # heading_deg is where the aircraft POINTS and course_deg is where it
        # is GOING; in still air they agree and in a crosswind they do not.
        # Measured 2026-09-11, heading is a GROUND field here: present on
        # roughly 1% of AIRBORNE aircraft, so course does nearly all the work
        # - which is exactly what D2 calls the documented fallback.
        key = icons.pick(obs.emitter_category, obs.type_code, icon_category,
                         out.get("aircraft_name"))
        # One airframe's own icon, by hex (icons.HEX_KEYS: the VC-25As).
        key = icons.HEX_KEYS.get(obs.identity, key)
        if key == "tiltrotor":
            fwd = icons.tiltrotor_forward(
                self._tilt_forward.get(obs.identity), obs.speed_kmh)
            self._tilt_forward[obs.identity] = fwd
            if fwd:
                key = "tiltrotorfwd"
        bearing = obs.heading_deg if obs.heading_deg is not None else obs.course_deg
        basis = "heading" if obs.heading_deg is not None else "course"

        # ! A SLOW AIRCRAFT HAS NO USEFUL COURSE. Course over ground is the
        # direction of TRAVEL, so it is undefined when there is no travel. A
        # hovering or pedal-turning helicopter reports a different value every
        # cycle and the marker spins on the spot while the aircraft sits
        # still. Rotorcraft are not an edge case in this integration.
        #
        # Below the floor the LAST GOOD BEARING IS HELD rather than followed,
        # and the basis says so. Heading is different: it is where the
        # airframe POINTS, it stays meaningful at zero groundspeed, and it is
        # therefore never held.
        if (basis == "course" and obs.speed_kmh is not None
                and obs.speed_kmh < SLOW_GROUND_SPEED_KMH):
            held = self._angle.get(obs.identity)
            if held is not None:
                bearing = held
                basis = "held"

        rotatable = icons.is_rotatable(key)
        angle = icons.quantise(bearing) if rotatable else None
        if bearing is not None and basis != "held":
            self._angle[obs.identity] = bearing

        out["icon_rotatable"] = rotatable
        if angle is not None:
            out["icon_rotation_deg"] = angle
            out["icon_rotation_basis"] = basis

        # ! COLOUR AND SIZE ARE DECIDED HERE, and both carry meaning. The
        # silhouette used to be black on a near-black disc - ha-map-card
        # fills every picture marker with var(--card-background-color), and
        # .marker.dark hardcodes #1c1c1c. We now paint the badge ourselves,
        # so the fill is free to say something instead of merely being
        # visible. Weight comes from emitter_category because the artwork
        # does not carry size - measured 2026-09-12.
        #
        # ! is_government is resolved BELOW this point in the original
        # order, so it is looked up here rather than read from `out`.
        gov_row = lookup_government(obs.identity)
        gov_now = gov_row is not None
        # The feed's flags (dbFlags): military, and PIA. registrations.py.
        military, gov_cat, feed_extra = from_feed_flags(
            obs.db_flags, obs.own_op, gov_row)
        # ! THE PICTURE IS NEVER ROTATED AND NEVER ON A DISC (Lee,
        # 2026-09-25): the card turns the marker from icon_rotation_deg, and
        # an angle in the image as well would double the turn.
        lights = icons.lights_for(gov_cat)
        # ! EVERY SOURCED LISTED AIRCRAFT FLASHES RED/BLUE (backlog 299, Lee
        # 2026-10-24 02:13): the glow over the owner-class fill, so a listed
        # state or local police aircraft loses the wig-wag. Police not on the
        # list keep it; a detected_unconfirmed entry is left to the owner
        # rules (Lee 17:00).
        elist = self.enforcement_list
        # ! ICE AIR'S CALL SIGN ON THIS FLIGHT (backlog 313 part 2, Lee 2026-10-29 22:25-23:10): VELUX, TYSON or
        # TYS on a US hex is an ICE Air flight (saw-livetrack 0.2.18). Per flight; nothing is remembered here.
        flight = ice_air_callsign(obs.callsign, obs.identity)
        if flight is not None:
            out["ice_air_flight"] = flight
        listed_status = elist.status(obs.identity) if elist is not None else None
        if elist is not None and elist.is_sourced(obs.identity):
            lights = icons.LIGHTS_GLOW
        # ! AN ICE AIR CHARTER (backlog 313, Lee 2026-10-29 00:37): the steady
        # charter glow, never the flash; and (01:18) the list's label in place
        # of the callsign, which _marker_label reads from enforcement_status.
        elif listed_status == CHARTER:
            lights = icons.LIGHTS_CHARTER
            out["enforcement_status"] = CHARTER
            # The hover's " · ICE Air Charter?" (Lee 2026-10-29 13:45; D4b rule 12).
            out["operator_short"] = CHARTER_FLIGHT_LABEL if flight is not None else CHARTER_LABEL
        # A tail the list does not draw (unknown, or cleared) and not a government registrant, flying ICE Air's
        # call sign: a charter for this flight (Lee 22:56: "If it's a charter... charter glow").
        elif flight is not None and not gov_now and listed_status in (None, "cleared"):
            lights = icons.LIGHTS_CHARTER
            out["ice_air_charter_flight"] = True
            out["operator_short"] = CHARTER_FLIGHT_LABEL
        out["entity_picture"] = icons.picture_url(
            key, icons.tone_for(gov_now, icon_category, gov_cat, military),
            icons.weight_for(obs.emitter_category),
            lights=lights)
        # ! The user's own picture for this hex wins, drawn upright.
        own = getattr(self, "pictures", None)
        apply_picture(out, own.url(obs.identity) if own is not None else None)

        # --- operator ---------------------------------------------------
        # ("UAL", "United Airlines") a known airline
        # ("ZZZ", None)              looks like a designator, not in the table
        # (None,  "Private")         flying under a US registration
        # (None,  None)              no usable callsign
        operator_code, operator = lookup_operator(obs.callsign)
        if operator_code:
            out["operator_code"] = operator_code
        if operator:
            out["operator"] = operator
        # ! The hover's first line (Lee 2026-10-29): "United 1678", not "UAL1678"; the card composes it.
        short_name = airline_short(obs.callsign)
        if short_name:
            out["airline_short"] = short_name

        # --- government -------------------------------------------------
        # ! The single strongest reason the table exists: police, fire and
        # air-ambulance rotorcraft read "Private" without it.
        #
        # ! The returned keys are registration / operator / operator_category
        # / operator_state, and `operator` is ALREADY prettified by the
        # registry. Written first against owner/name/category, which exist
        # nowhere in this module - it would have produced no government names
        # at all, silently, because every miss degrades to None.
        gov = lookup_government(obs.identity)
        if gov:
            out["is_government"] = True
            if gov.get("operator"):
                # A real airline designator still wins; this beats a
                # registry title holder.
                out["operator"] = out.get("operator") or gov["operator"]
                out["operator_name_source"] = "government"
            if gov.get("operator_category"):
                out["operator_category"] = gov["operator_category"]
            if gov.get("operator_state"):
                out["operator_state"] = gov["operator_state"]
            for k in ("operator_short", "identified_by"):
                if gov.get(k):
                    out[k] = gov[k]
            if gov.get("registration") and not out.get("registration"):
                out["registration"] = gov["registration"]
        else:
            out["is_government"] = False

        # --- the feed's own flags (dbFlags) -----------------------------
        # A real airline designator still wins over the feed's owner text.
        for k, v in feed_extra.items():
            if k in ("operator", "operator_name_source") and out.get("operator") not in (None, "Private"):
                continue
            out[k] = v

        # ! THE LIST'S AGENCY WHEN THE REGISTRY GIVES NONE (backlog 300, Lee 2026-10-25 01:42: the agency in
        # the hover "in either integration"): a sourced listed aircraft whose FAA owner is not law enforcement
        # (Florida State Guard's 12 and one FHP aircraft, measured 2026-10-25; a front company) still names
        # its agency, as in Live Track Enforcement Aircraft. The registry's short name wins when it has one.
        if not out.get("operator_short") and elist is not None and elist.is_sourced(obs.identity):
            listed = elist.entry(obs.identity)
            if listed is not None and listed.agency:
                out["operator_short"] = listed.agency

        # --- identifiers for the shared map (D11) -----------------------
        # ! icao24 is our identity; registration ONLY as the FAA registry
        # states it for this Mode S code, never the feed's `r` (map_keys.py).
        # ! The owner row was read in the poll's executor job (lookups.py, hacs/default#14501 item 2): the owner
        # table is SQLite, and this runs on the event loop for every aircraft.
        owner_row = self._lk.owner(obs.identity)
        ids = object_ids(obs.identity, registry_registration(owner_row, gov))
        if ids:
            out["object_ids"] = ids

        # --- registered owner -------------------------------------------
        # ! THE TITLE HOLDER, NOT THE OPERATOR. N964AV is "Avianca" to
        # adsbdb and "Bank of Utah Trustee" to the FAA, so this must never
        # displace a real operator name - it is the fallback that always
        # works. Order: airline designator -> government table -> registry.
        if not out.get("operator") or out.get("operator") == "Private":
            owner = owner_row
            if owner:
                name = owner.get("owner") if isinstance(owner, dict) else owner
                if name:
                    out["operator"] = prettify_owner(name)
                    out["operator_name_source"] = "registry"
                if isinstance(owner, dict) and owner.get("category"):
                    out.setdefault("operator_category", owner["category"])

        # --- climb ------------------------------------------------------
        # Derived, not measured: a label for a rate we already publish.
        if obs.vertical_rate_ms is not None:
            if obs.vertical_rate_ms > 0.5:
                out["climb_status"] = "climbing"
            elif obs.vertical_rate_ms < -0.5:
                out["climb_status"] = "descending"
            else:
                out["climb_status"] = "level"

        return out


# --------------------------------------------------------------------------
# The marker label.
#
# ! THIS ATTRIBUTE IS THE ENTIRE MAP DISPLAY. The map card renders
# marker_label beside each marker at size 28 and nothing else, so it is a
# short answer to "what is that", not a description.
#
# ! THE RULE CHANGED 2026-09-11, and the reason is worth keeping. It was
# callsign -> type code -> hex, decided when phase 1 had no operator lookup at
# all. With enrichment in, the callsign is the BEST label for an airliner and
# the WORST for general aviation: measured on 68 live aircraft, 25 markers -
# 36.8% - read as a bare N-number while ALL 25 held an operator name, 21 of
# them from the registry. The map was showing tail numbers while "Lewis
# University" sat one tap away.
#
# ! An airline callsign IS the identity. AAL1782 is exactly what belongs on
# that marker. A registration is not an identity to a watcher - nobody
# recognises N674MA, and everybody recognises the flight school.
# --------------------------------------------------------------------------

# A callsign that is really a registration: US N-numbers, and the common
# foreign hyphenated forms (C-GEPW, G-ABCD, D-EFGH).
_LOOKS_LIKE_REGISTRATION = re.compile(
    r"^(N\d[A-Z0-9]*|[A-Z]{1,2}-[A-Z0-9]{3,5})$")

# Long enough to be useful, short enough for a busy map.
MAX_LABEL_CHARS = 22


def _marker_label(obs: Observation, rec: dict[str, Any]) -> str:
    """Never blank. Measured 2026-09-10: 9.5% of aircraft carry no callsign."""
    # ! AN ICE AIR CHARTER (backlog 313, Lee 2026-10-29 01:18): "ICE Air
    # Charter?" in place of the callsign, as Live Track SALT labels it.
    if rec.get("enforcement_status") == CHARTER or rec.get("ice_air_charter_flight"):
        return CHARTER_FLIGHT_LABEL if rec.get("ice_air_flight") else CHARTER_LABEL

    callsign = (obs.callsign or "").strip()

    if callsign and not _LOOKS_LIKE_REGISTRATION.match(callsign.upper()):
        # An airline or military callsign. This is the identity.
        return callsign

    if rec.get("presidential_airframe"):
        return rec["presidential_airframe"]

    # ! A PRIVACY ICAO ADDRESS (PIA) is a temporary hex; the operator chose
    # not to be identified (Lee 2026-10-21: shown as "identity hidden").
    if rec.get("identity_hidden"):
        return "Identity hidden"

    # ! LAW ENFORCEMENT BY AGENCY (Lee 2026-10-21): DHS, CBP, FBI, USMS, ICE
    # rather than a truncated name; a state or local force by its shortened
    # name (registrations.operator_short).
    short = rec.get("operator_short")
    if short:
        return _shorten(short)

    # A registration, or nothing at all. Say something a watcher can use.
    operator = rec.get("operator")
    if operator and operator != "Private":
        return _shorten(operator)

    name = rec.get("aircraft_name")
    if name:
        return _shorten(name)

    # ! The tail number is the LAST resort, not the first - and the hex
    # behind it, so a marker is never unlabelled.
    return callsign or obs.type_code or obs.identity.upper()


def _shorten(text: str) -> str:
    """Trim a company name to something a 28px label can carry."""
    out = text.strip()
    if len(out) <= MAX_LABEL_CHARS:
        return out
    # Drop a trailing corporate form before truncating mid-word.
    for tail in (" Llc", " Inc", " Corp", " Co", " Ltd", " Trustee", " Trust"):
        if out.endswith(tail):
            out = out[: -len(tail)].rstrip()
            break
    if len(out) <= MAX_LABEL_CHARS:
        return out
    return out[: MAX_LABEL_CHARS - 1].rstrip() + "\u2026"
