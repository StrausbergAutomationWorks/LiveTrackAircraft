"""Reading the NOTAM Management Service (NMS), the US service that also relays other countries' notices (backlog 393).

For the countries in KEYED, whose own notice services have no free public file. Each user has a key and a secret of their own,
sent only to NMS. One answer serves every such country. Imports nothing from Home Assistant.

! ITS LIMITS, read 2026-12-19: one request every 3 minutes, filtered ones included, and one full load a day, counted per
address. So the full load is read once, and after that what changed since the last answer. A restart goes on from the saved
board, however the day was spent.

! WHAT MEASURING ITS TEST SYSTEM SHOWED, 2026-12-19:
  - the full load is a snapshot some minutes old, so the first update asks from the snapshot's own time (in its file name);
  - 47,906 notices, 15 MB packed, 88 MB unpacked, one on each line: read line by line, and only our airports' lines parsed;
  - a replaced or cancelled notice is often NOT in the answer that brings its replacement: the reference is followed;
  - a cancelling notice repeats the closure's words ("AD CLOSED. NOTAM CANCELLED.") and stays for three days;
  - a search by phrase missed 48 of 133 closures, so none is used;
  - nothing is sent when a notice runs out: notam_rules.in_force sees to that.

! ITS TERMS: the data may be passed on but not called the FAA's, so no text here does (notam_sources.CREDIT).
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import gzip
import io
import json
import re
import time
import zlib
from typing import Any, Iterable

from .notam_rules import Notice, closure
from .notam_sources import HEADERS, _iso, _line, _parsed
from .ru_channel import ReadFailed

UTC = dt.UTC
# Asked in this order for a new key: one for the test system is refused by the real one, and the other way round.
SYSTEMS = {"production": "https://api-nms.aim.faa.gov", "test": "https://api-staging.cgifederal-aim.com"}
EVERY = dt.timedelta(minutes=3)
LOAD_EVERY = dt.timedelta(hours=24)
LOAD_AGAIN = dt.timedelta(hours=1)
OVERLAP = dt.timedelta(seconds=90)
# The service refuses to look back 24 hours or more.
LOOK_BACK = dt.timedelta(hours=23, minutes=50)
TIMEOUT_S = 120
MAX_BYTES = 64 * 1024 * 1024
MAX_UNPACKED = 1024 * 1024 * 1024
# The world has tens of thousands of notices in force. A full load with fewer than this is a broken one, not a quiet day.
LEAST_LINES = 5000


class Refused(ReadFailed):
    """NMS does not accept the key and secret."""


_CODE = re.compile(rb'"icaoLocation":\s*"([A-Z0-9]{4})"')
_REF = re.compile(r"NOTAM[RC] ([A-Z]\d{4}/\d\d)")


def _core(feature: Any) -> dict[str, Any]:
    """The part of a notice this module reads. ! ONE THAT IS NOT IN THE SHAPE MEASURED IS AN ERROR HERE, in the parsing, where
    it makes the read a failed one."""
    core = feature["properties"]["coreNOTAMData"]
    if not isinstance(core["notam"]["number"], str):
        raise ValueError("a notice with no number")
    return core


def _unpacked(body: bytes) -> Iterable[bytes]:
    read = 0
    try:
        with gzip.open(io.BytesIO(body)) as lines:
            for line in lines:
                read += len(line)
                if read > MAX_UNPACKED:
                    raise ValueError("too large")
                yield line.strip()
    except (OSError, EOFError, zlib.error) as err:
        raise ValueError("not a whole packed file") from err


def parse_load(body: bytes, codes: Iterable[str]) -> list[dict[str, Any]]:
    """Our airports' notices from the full load. ! A file cut short is a failed read: it would read as airports reopened."""
    ours = {c.encode() for c in codes}
    out, lines, last = [], 0, b""
    for line in _unpacked(body):
        if not line:
            continue
        lines, last = lines + 1, line
        m = _CODE.search(line)
        if m is not None and m[1] in ours:
            out.append(_core(json.loads(line.rstrip(b","))))
    if lines < LEAST_LINES or last != b"]":
        raise ValueError("not a full load")
    return out


def parse_changes(body: bytes) -> list[dict[str, Any]]:
    answer = json.loads(body)
    if answer["status"] != "Success":
        raise ValueError("not a success")
    return [_core(f) for f in (answer.get("data") or {}).get("geojson") or []]


class Board:
    """The notices that speak of a closure at our airports. `rows` is {"account|number|airport": [...]}, plain enough to save:
    NMS's own ids are not used, because the numbers are what one notice calls another by."""

    def __init__(self, codes: dict[str, str], kept: dict[str, Any] | None = None) -> None:
        self.codes = codes  # {airport: country}
        kept = kept or {}
        self.rows: dict[str, list] = dict(kept.get("rows") or {})
        self.at = _iso(kept.get("at"))          # what NMS knew at this time is on the board
        self.loaded = _iso(kept.get("loaded"))  # the last full load

    def save(self) -> dict[str, Any]:
        return {"rows": self.rows, "at": self.at and self.at.isoformat(), "loaded": self.loaded and self.loaded.isoformat()}

    def take(self, cores: list[dict[str, Any]]) -> None:
        """! REFERENCES LAST: an answer can hold the old notice after the one that replaces it."""
        gone = set()
        for core in cores:
            n = core["notam"]
            code = n.get("icaoLocation") or ""
            account, number = n.get("accountId") or "", n["number"]
            key = "%s|%s|%s" % (account, number, code)
            said = next((t.get("formattedText") or "" for t in core.get("notamTranslation") or [] if t.get("type") == "ICAO"), "")
            old = _REF.search(said.split("\n", 1)[0])
            if old:
                gone.add("%s|%s|" % (account, old[1]))
            text = _line(n.get("text"))
            if code not in self.codes or n.get("type") == "C" or n.get("cancelationDate") or closure(text) is None:
                self.rows.pop(key, None)
                continue
            self.rows[key] = [text, n.get("effectiveStart"), n.get("effectiveEnd"), n.get("estimated") in (True, "true"),
                              _line(n.get("schedule")), n.get("issued"), "%s|%s" % (account, old[1]) if old else ""]
        for key in [k for k in self.rows if k[:k.rindex("|") + 1] in gone]:
            del self.rows[key]

    def notices(self) -> list[Notice]:
        out = []
        for key, (text, start, end, estimated, schedule, issued, replaces) in self.rows.items():
            name, code = key.rsplit("|", 1)
            if code in self.codes:
                out.append(Notice("nms", self.codes[code], code, "nms:" + name, text, _iso(start), _iso(end), estimated,
                                  end == "PERM", schedule, _iso(issued), "nms:" + replaces if replaces else ""))
        return out


async def _ask(session, method: str, url: str, headers: dict[str, str], **more) -> tuple[int, bytes, Any]:
    """! NO REDIRECT IS FOLLOWED: the headers carry the user's key or token. ! Only the KIND of an error is passed on."""
    import aiohttp  # noqa: PLC0415 - Home Assistant's own dependency; kept out of the pure part

    try:
        async with session.request(method, url, headers={**HEADERS, **headers}, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=TIMEOUT_S), **more) as resp:
            body = bytearray()
            async for chunk in resp.content.iter_chunked(1 << 16):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ReadFailed("answer larger than %d bytes" % MAX_BYTES)
            return resp.status, bytes(body), resp.headers
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ReadFailed("no answer (%s)" % type(err).__name__) from None


async def _login(session, host: str, key: str, secret: str) -> tuple[str, float]:
    """(a token, how many seconds it lasts)."""
    pair = base64.b64encode(("%s:%s" % (key, secret)).encode()).decode()
    status, body, _ = await _ask(session, "POST", host + "/v1/auth/token", {"Authorization": "Basic " + pair},
                                 data={"grant_type": "client_credentials"})
    if status in (400, 401):
        raise Refused("the key and secret were refused")
    if status != 200:
        raise ReadFailed("HTTP %d at the login" % status)
    try:
        answer = json.loads(body)
        return str(answer["access_token"]), float(answer["expires_in"])
    except (ValueError, KeyError, TypeError):
        raise ReadFailed("login not understood") from None


async def check(session, key: str, secret: str) -> str:
    """Which system the key is for. Raises Refused when neither takes it, ReadFailed when that cannot be told."""
    silent: ReadFailed | None = None
    for name, host in SYSTEMS.items():
        try:
            await _login(session, host, key, secret)
        except Refused:
            continue
        except ReadFailed as err:
            silent = err
            continue
        return name
    raise silent or Refused("the key and secret were refused")


class Nms:
    """A source like notam_sources.Source, for every country in KEYED at once."""

    name, every = "nms", EVERY

    def __init__(self, codes: dict[str, str], key: str, secret: str, system: str, kept: dict[str, Any] | None = None) -> None:
        self.system = system if system in SYSTEMS else "production"
        # a board from the other system is not this one's
        self.board = Board(codes, kept if kept and kept.get("system") == self.system else None)
        self.loads = 0
        self._key, self._secret = key, secret
        self._token, self._until = "", 0.0
        self._load_after: dt.datetime | None = None

    @property
    def notices(self) -> list[Notice]:
        return self.board.notices()

    def save(self) -> dict[str, Any]:
        return {"system": self.system, **self.board.save()}

    async def _get(self, session, path: str, params: dict[str, str] | None = None) -> tuple[bytes, Any]:
        for again in (True, False):
            if not self._token or time.monotonic() >= self._until:
                self._token, lasts = await _login(session, SYSTEMS[self.system], self._key, self._secret)
                self._until = time.monotonic() + max(lasts - 120, 0)
            status, body, headers = await _ask(
                session, "GET", SYSTEMS[self.system] + "/nmsapi" + path,
                {"Authorization": "Bearer " + self._token, "nmsResponseFormat": "GEOJSON"}, params=params)
            if status == 401 and again:
                self._token = ""
                continue
            if status != 200:
                wait = headers.get("Retry-After", "") if status == 429 else ""
                raise ReadFailed("HTTP %d" % status, float(wait) if wait.isdigit() else None)
            return body, headers
        raise ReadFailed("HTTP 401")  # not reached

    async def _load(self, session, run, now: dt.datetime) -> None:
        body, _ = await self._get(session, "/v1/notams", {"classification": "INTERNATIONAL", "allowRedirect": "false"})
        try:
            path = json.loads(body)["data"]["url"]
        except (ValueError, KeyError, TypeError):
            raise ReadFailed("answer not understood (no full load)") from None
        path = re.sub(r"^/nmsapi", "", str(path))
        if not path.startswith("/v1/content/"):
            raise ReadFailed("the full load is somewhere else")
        await asyncio.sleep(2)  # its test system allows one request a second
        body, headers = await self._get(session, path)
        found = await _parsed(run, lambda b: parse_load(b, self.board.codes), body)
        fresh = Board(self.board.codes)
        fresh.take(found)
        # "INTL_active_20261219T220004Z.gz": when the snapshot was made. Without it, an hour is allowed for.
        m = re.search(r"(\d{8}T\d{6})Z", headers.get("Content-Disposition") or "")
        made = dt.datetime.strptime(m[1], "%Y%m%dT%H%M%S").replace(tzinfo=UTC) if m else now - dt.timedelta(hours=1)
        fresh.at, fresh.loaded = min(made, now), now
        self.board, self.loads = fresh, self.loads + 1

    async def _changes(self, session, run, now: dt.datetime) -> None:
        since = max(self.board.at - OVERLAP, now - LOOK_BACK)
        body, _ = await self._get(session, "/v1/notams", {
            "classification": "INTERNATIONAL", "lastUpdatedDate": since.strftime("%Y-%m-%dT%H:%M:%SZ")})
        self.board.take(await _parsed(run, parse_changes, body))
        self.board.at = now

    async def read(self, session, run, now: dt.datetime) -> None:
        b = self.board
        lost = b.at is None or b.loaded is None or now - b.at >= LOOK_BACK
        due = not lost and now - b.loaded >= LOAD_EVERY and (self._load_after is None or now >= self._load_after)
        if not lost and not due:
            await self._changes(session, run, now)
            return
        try:
            await self._load(session, run, now)
        except ReadFailed:
            # the updates go on from the board we have; the daily load is tried again in an hour
            self._load_after = now + LOAD_AGAIN
            raise
