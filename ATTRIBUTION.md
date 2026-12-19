# Attribution

## Aircraft position data

Live positions are fetched at runtime from two services. Nothing from either is
shipped in this repository.

**adsb.lol** - https://adsb.lol. The API and all data adsb.lol makes public are
licensed under the Open Database License (ODbL) 1.0,
https://opendatacommons.org/licenses/odbl/ (stated in the API's own
description at https://api.adsb.lol/docs, read 2026-09-22).

**adsb.fi** - https://adsb.fi. Terms, as stated in
https://github.com/adsbfi/opendata (read 2026-09-22; that README last changed
2026-05-17): the open data is for personal, non-commercial use only; it may
not be licensed, sold, rented or leased; it is provided as-is; users must cite
adsb.fi and link to its home page. This file, the Data sources section of
`README.md`, and the attribution shown on every entity are that citation.

## Flight routes outside FiledRoutesDB

When FiledRoutesDB, which holds US-filed flights only, has no route for a
callsign, the integration asks **adsbdb** - https://www.adsbdb.com - for that
callsign at runtime. Nothing from adsbdb is shipped in this repository, and
nothing it returns is written to a file: answers are held in memory and
forgotten at restart.

adsbdb's README (https://github.com/mrjackwills/adsbdb, read 19 October 2026)
says its flight route data was compiled by David Taylor (Edinburgh) and Jim
Mason (Glasgow), and that copying it, publishing it or adding it to another
database needs David Taylor's explicit permission. Every aircraft showing an
adsbdb route credits adsbdb and both compilers in its attribution.

## Airport restrictions: FAA, NAV CANADA, NATS, Fintraffic ANS and the NOTAM Management Service

Only when a user adds the "Airport restrictions" entry, the integration reads
the notices of the countries that user chose, at runtime. Each Home Assistant
asks for its own user, and the requests carry a User-Agent naming this
integration and its repository. No notice and no key is shipped in this
repository. Two things are written to files on the user's own Home Assistant:
the number and the end of each planned closure, so that it stays left out after
a restart, and the closures received from the NOTAM Management Service, so that
a restart does not need its full load again. Deleting the entry deletes both.

* **United States:** the **Federal Aviation Administration**'s airport status,
  https://nasstatus.faa.gov.
* **Canada:** **NAV CANADA**, https://www.navcanada.ca. Source: NAV CANADA. Its
  terms of use (https://www.navcanada.ca/en/terms-of-use.aspx, read 18 December
  2026) let aeronautical information posted for the public be reproduced for
  personal or public non-commercial use, when its accuracy is looked after,
  NAV CANADA is named as the source, and the copy is not presented as official
  or as made with its endorsement.
* **United Kingdom:** **NATS**, https://nats.aero/ais, the public file of UK
  NOTAMs at https://pibs.nats.co.uk/operational/pibs/PIB.xml.
* **Finland, Estonia, Latvia and Lithuania:** the bulletins of **Fintraffic
  ANS**, https://www.ais.fi/en/pre-flight-information-bulletins.
* **Poland, Germany, Denmark, Romania, Moldova and Israel:** the **NOTAM
  Management Service** in the United States, https://nms.aim.faa.gov/, with a
  key and a secret that each user asks the service for. None is shared or
  shipped. Its terms of service (read 19 December 2026) let the data be
  redistributed, but not described as FAA data. The service says it is not the
  authoritative source for notices from outside the United States and does not
  receive all of them. Its rate limits are one request every three minutes and
  one full load a day, and the integration stays inside them.

What is shown is the airport, whether it is closed, in whole or in part, or
has a ground stop, the times, and the words of the notice. Every marker names its source, links to it,
and says that it is not an official version and not for flight planning. None of
these organizations made or endorsed this integration.

The list of airports with airline service in
`custom_components/live_track_aircraft/restriction_airports.json` holds each
airport's codes, name and position. It comes from **OurAirports** -
https://ourairports.com - whose data is in the public domain, as of 14 December
2026.

## Russian airport restrictions: Rosaviatsia's Telegram channel

Only when a user adds the "Russian airport restrictions" entry, the integration
reads the public web page of the Telegram channel of **Rosaviatsia**, the
Federal Air Transport Agency (Russia) - https://t.me/favt_info - at runtime,
every 2 minutes, without an account. Each Home Assistant asks for its own user.
Nothing from the channel is shipped in this repository, and nothing it returns
is written to a file: the notices of the last two days are held in memory and
forgotten at restart.

What is shown is the airport, whether it is closed or limited, and the time of
the notice, in this integration's own words. Every marker names Rosaviatsia and
links to the notice it comes from. Using the entry means using Telegram, whose
terms apply to the user.

The table of airports in `custom_components/live_track_aircraft/ru_airports.py`
holds each airport's code, name and position. The positions come from
**OurAirports** - https://ourairports.com - whose data is in the public domain.

## Aircraft photos: Planespotters.net

When a viewer points at an aircraft on the map, the integration asks the
Planespotters.net photo API (https://www.planespotters.net/photo/api) at
runtime for a photo of that aircraft, by its hex code. Each Home Assistant asks
for its own users and answers for its own use; the requests carry a User-Agent
naming the shared `saw-livetrack` library and its repository. Nothing from
Planespotters.net is shipped in this repository, and no photo is copied into
it.

Planespotters.net's terms are on that page (read 21 November 2026). What the
code does to keep them, wherever a user cannot change it:

* the photographer is named beside every photo, and the photo links to its
  page on Planespotters.net by the address the API returns, unchanged, in a
  plain link;
* an answer is kept for at most 24 hours: 12 hours in Home Assistant's memory,
  and at most 12 hours more in the page showing the map;
* the viewer's browser loads each image straight from the address the API
  returns; the integration does not download, store, proxy or re-host any
  image;
* a photo is asked for only when a viewer points at an aircraft, one request
  at a time for each aircraft; HTTP 429 pauses every lookup, and HTTP 403 stops
  them for a day.

Each photo belongs to its photographer. The photos are not covered by the MIT
licence in `LICENSE`, which applies to the code in this repository. If you show
the map to others, keep the photographer's name and the link with each photo.

## Aircraft marker icons

The marker icons ship in the shared library saw-livetrack, in
`saw_livetrack/aircraft_icons/icons/` (since 24 October 2026, backlog 298),
with this attribution beside them. 40 of its 64 SVG files are by
**ADS-B Radar** — https://adsb-radar.com

Source: https://adsb-radar.com/help/icons.html

Terms, as stated on that page (read 2026-09-21): the icons are free to use
for personal and commercial projects, and the only requirement is a
backlink to ADS-B Radar in the project, website or documentation. This
file, and the Icons section of `README.md`, are that backlink.

The icons belong to their author. They are not covered by the MIT licence
in `LICENSE`, which applies to the code in this repository.

The exceptions were drawn for this project in the style of the set and
donated to ADS-B Radar, so they are under its terms too; the MIT licence
covers the code only: `kingair.svg` (offered to the set's
author), `lowwing.svg` (a low-wing single), and `tiltrotor.svg` /
`tiltrotorfwd.svg` (a tiltrotor hovering and in cruise, after an AgustaWestland
AW609 three-view), and, added 26 September 2026: `tandem.svg` (CH-47 Chinook),
`coaxial.svg` (Kamov), `kmax.svg` (Kaman K-MAX), `gyro.svg` (autogyro),
`flyingwing.svg` (B-2), `fighter.svg` (F-16 planform), `biplane.svg` (Stearman),
`canard.svg` (Rutan Long-EZ), `p180.svg` (Piaggio P.180 Avanti) and `cheyenne.svg`
(Piper PA-42 Cheyenne 400), each drawn to the type's published dimensions; and
`pc6.svg`, `pc7.svg`, `pc9.svg`, `pc12.svg`, `pc21.svg` and `pc24.svg`, whose
outlines are traced from the top views in Pilatus Aircraft Ltd's model building
plans (https://www.pilatus-aircraft.com) and scaled to Pilatus's published spans.
Added 6 October 2026, drawn to each type's published dimensions: `be12.svg`
(Beriev Be-12), `be200.svg` (Beriev Be-200) and `us2.svg` (ShinMaywa US-2).
Their propellers and rotors are animated.
Added 22 October 2026: `vc25a.svg` (Boeing VC-25A, a 747-200B), drawn to the
type's published span and length in its own light blue and white; chords and
engine stations are estimated. It is the one icon drawn in its own colours
rather than a single tone, and it is used for the two VC-25As by Mode S
address. It stays in this integration's own
`custom_components/live_track_aircraft/icons/` folder, with `af83f3.svg`.
Added 24 October 2026: `kingair350.svg` (Beechcraft King Air 350), drawn to
the type's published span, length, tailplane and propeller diameter, with its
shapes read from NASA photograph ED08-0141-21 (public domain, via Wikimedia
Commons). It takes the aircraft's tone and keeps its own black windscreen and
window band. The table sends B350 to it; the other King Airs stay on his
`beechcraft.svg`.

### Which icon each aircraft type gets

The type-to-icon table in the library's `aircraft_icons/__init__.py` is the default lists from the ADS-B
Radar app, shared by its author, Jos Nutbroek, in September 2026, in the
version he sent on 25 September 2026. `beechcraft.svg` (a light twin, used
for the King Airs, Barons and their kind) is his, sent the same week; the file
he sent is named `beachcraft.svg` and ships unchanged under the name its list
key uses. Since his list files the King Airs under it, `kingair.svg` is no
longer used by the table. On 28 September 2026 he sent two more icons and
their lists: `heavytransport.svg` (his file `heavyfreighter.svg`, shipped
unchanged under the name its list key uses) and `amphibian.svg`.

### Changes made by this integration

The files ship as downloaded except three. `a7.svg` (the helicopter): its two
rotor blades are grouped and animated so the rotor spins; the shapes are
unchanged. `cessna.svg` and `beechcraft.svg`: his outline is kept byte for
byte, a clip hides the propeller band beside each spinner, and the propeller
is redrawn from his own outline in a group that animates it (26 September
2026). A note in each file says so. The type list is followed except where the library's `aircraft_icons/__init__.py` overrides it: EN28
(Enstrom 280), CH7A/CH7B (Helisport CH-7) and MM24 (Magni M24 gyrocopter)
are drawn as helicopters rather than light aircraft; V22 and B609 use the
tiltrotor; the low-wing singles on the Cessna line use `lowwing.svg`; P68,
listed under two icons, uses the twin; and the types in `_ROUND3` in the library's `aircraft_icons/__init__.py`
(twins, canards, biplanes, fighters, gyroplanes, the Chinook, the Kamovs,
the K-MAX, the B-2, the Avanti and the Cheyenne 400), in `_PILATUS` (the
Pilatus types) and in `_ROUND4` (the amphibians and the Beriev A-50) use the
icons above. At
runtime the integration serves altered copies: editor metadata is removed
so browsers parse them strictly, the hardcoded fill is replaced, a dark
outline is drawn round the silhouette, and each icon is scaled by aircraft
category. Icons are served pointing north; the map card turns them to the
direction of travel.
