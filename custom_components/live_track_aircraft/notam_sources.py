"""Reading the notices: the FAA, NAV CANADA, the UK's NOTAM file and Finland's public bulletins (backlog 393). The countries in
KEYED are read by nms.py, with the user's own key.

Each parse function turns one source's answer into notam_rules.Notice rows and does no I/O; each Source fetches and knows how
often to ask. None of these needs a key. Measured 2026-12-18:

  us  nasstatus.faa.gov/api/airport-events   12 kB, `no-store`. The FAA's status page reads the same address.
  ca  plan.navcanada.ca/weather/api/alpha/   280 airports in six requests, about 900 notices.
  gb  pibs.nats.co.uk/.../PIB.xml            1.8 MB, rebuilt every hour, ETag.
  fi, ee, lv, lt  www.ais.fi/bulletins/      160-270 kB a country, Finland rebuilt every half hour, the others hourly, ETag.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import email.utils
import html
import json
import re
import xml.etree.ElementTree as ET
from typing import Any, Callable

from .notam_rules import GROUND_STOP, Notice
from .ru_channel import ReadFailed

UTC = dt.UTC
HEADERS = {"User-Agent": "LiveTrackAircraft (+https://github.com/StrausbergAutomationWorks/LiveTrackAircraft)"}
TIMEOUT_S = 60
MAX_BYTES = 16 * 1024 * 1024
# A file rebuilt every hour that has not been for this long is a source that stopped, not a quiet day.
FROZEN_AFTER = dt.timedelta(hours=3)
_MONTHS = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}


def _ten(digits: str | None) -> dt.datetime | None:
    """YYMMDDhhmm, as a NOTAM writes an instant (UTC)."""
    if not digits or not re.fullmatch(r"\d{10}", digits):
        return None
    try:
        return dt.datetime(2000 + int(digits[:2]), *(int(digits[i:i + 2]) for i in (2, 4, 6, 8)), tzinfo=UTC)
    except ValueError:
        return None


def _iso(text: Any) -> dt.datetime | None:
    try:
        value = dt.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _line(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


# ---------------------------------------------------------------- the FAA

def parse_faa(body: bytes) -> list[Notice]:
    """! `text` IS WHAT FOLLOWS "CLOSED": empty for a full closure, "TO NON SKED TRANSIENT GA ACFT" for a partial one. Full
    ones come under `airportClosure` and partial ones under `freeForm`, by the FAA page's own code; no full one was live to
    look at, so both are read and the words decide."""
    events = json.loads(body)
    if not isinstance(events, list):
        raise ValueError("not a list")
    out = []
    for e in events:
        code = str(e.get("airportId") or "").upper()
        for field in ("airportClosure", "freeForm"):
            c = e.get(field)
            if not isinstance(c, dict) or not code:
                continue
            said = _line(c.get("simpleText"))
            if not said:
                said = _line("AD CLSD " + (c.get("text") or ""))
            # the notice ends with its own times, "2605271826-2705281600": read already, and noise in a click box
            said = re.sub(r"^!\S+ \S+ ", "", re.sub(r"\s*\d{10}-(?:\d{10}(?:EST)?|PERM)\s*$", "", said))
            out.append(Notice("us", "us", code, "us:%s" % (c.get("id") or said), said, _iso(c.get("startTime")),
                              _iso(c.get("endTime")), issued=_iso(c.get("issuedDate"))))
        g = e.get("groundStop")
        if isinstance(g, dict) and code:
            out.append(Notice("us", "us", code, "us:%s" % (g.get("id") or code), _line(g.get("impactingCondition")).lower(),
                              _iso(g.get("startTime") or g.get("createdAt")), _iso(g.get("endTime")), estimated=True,
                              kind=GROUND_STOP))
    return out


# ---------------------------------------------------------------- NAV CANADA

_ICAO = re.compile(
    r"\((?P<id>[A-Z]\d{4}/\d\d) NOTAM(?P<type>[NRC])(?: (?P<old>[A-Z]\d{4}/\d\d))?.*?\bB\) ?(?P<b>\d{10})"
    r"(?: C\) ?(?P<c>\d{10}|PERM) ?(?P<est>EST)?)?(?: D\) ?(?P<d>.*?))? E\) ?(?P<e>.*)$")


def parse_canada(body: bytes) -> tuple[list[Notice], list[str]]:
    """(notices, airport codes the service does not know). ! One code it does not know empties the WHOLE answer, with HTTP
    200 and an error message inside: measured 2026-12-18, three batches of six came back empty that way and looked like quiet
    airports. So the caller drops the named codes and asks again."""
    answer = json.loads(body)
    unknown = [str(c) for m in (answer.get("meta") or {}).get("messages") or [] if m.get("type") == "error"
               for c in m.get("details") or ["?"]]
    out = []
    for row in answer["data"]:
        if row.get("type") != "notam":
            continue
        raw = _line(json.loads(row["text"]).get("raw"))
        m = _ICAO.search(raw)
        if m is None:
            continue
        # the French half repeats the English
        said = re.split(r" FR: ?", re.sub(r"\)$", "", m["e"]))[0]
        out.append(Notice("ca", "ca", str(row.get("location") or "").upper(), "ca:" + m["id"], said.strip(), _ten(m["b"]),
                          _ten(m["c"]), bool(m["est"]), m["c"] == "PERM", (m["d"] or "").strip(),
                          replaces="ca:" + m["old"] if m["old"] else ""))
    return out, unknown


# ---------------------------------------------------------------- the United Kingdom

def parse_uk(body: bytes) -> list[Notice]:
    root = ET.fromstring(body)
    if root.tag != "Pib":
        raise ValueError("not a bulletin")
    out: dict[str, Notice] = {}
    for n in root.iter("Notam"):
        codes = [(a.text or "").strip() for a in n.iter("ItemA")]
        if len(codes) != 1:
            continue  # an airspace notice, listed for several regions

        def get(tag: str, node: ET.Element = n) -> str:
            return (node.findtext(tag) or "").strip()

        key = "gb:%s%s/%s" % (get("Series"), get("Number"), get("Year"))
        old = "gb:%s%s/%s" % (get("ReferredSeries"), get("ReferredNumber"), get("ReferredYear")) if get("ReferredNumber") else ""
        stored, issued = get("NotamStoreDate"), None
        if re.fullmatch(r"\d{12}", stored):  # DDMMYYYYhhmm
            issued = _ten(stored[6:8] + stored[2:4] + stored[:2] + stored[8:])
        out[key] = Notice("gb", "gb", codes[0], key, _line(get("ItemE")), _ten(get("StartValidity")), _ten(get("EndValidity")),
                          bool(get("Estimation")), get("EndValidity") == "PERM", _line(get("ItemD")), issued, old)
    return list(out.values())


# ---------------------------------------------------------------- Finland's bulletins

_WHEN = r"\d\d[A-Z]{3}\d\d \d{4}"
_BULLETIN = re.compile(
    rf"^\W*(?P<e>.*?) ?FROM: ?(?P<b>{_WHEN}) ?TO: ?(?P<c>{_WHEN}|PERM)(?P<est> ?EST)? ?\((?P<id>[A-Z]\d{{4}}/\d\d)\)"
    r"(?: ?SCHEDULE: ?(?P<d>.*))?$")


def _day(text: str) -> dt.datetime | None:
    """17NOV26 1040. Not strptime: its month names follow the computer's language."""
    try:
        return dt.datetime(2000 + int(text[5:7]), _MONTHS[text[2:5]], int(text[:2]), int(text[8:10]), int(text[10:]), tzinfo=UTC)
    except (KeyError, ValueError):
        return None


def parse_bulletin(country: str) -> Callable[[bytes], list[Notice]]:
    def parse(body: bytes) -> list[Notice]:
        page = body.decode("iso-8859-1")
        # each airport's part runs from its heading's anchor to the next heading of any level: the en-route part, which
        # follows the last airport, is an <h2>
        parts = re.split(r'<a name="([A-Z]{4})"></a>', page)
        if len(parts) < 3:
            raise ValueError("no airports on the page")
        out = []
        for code, part in zip(parts[1::2], parts[2::2]):
            for table in re.findall(r"<table\b.*?</table>", re.split(r"<h\d", part, maxsplit=1)[0], re.S):
                m = _BULLETIN.match(_line(html.unescape(re.sub(r"<[^>]+>", " ", table))))
                if m is None:
                    continue  # a SNOWTAM: no times, and it closes nothing
                out.append(Notice(country, country, code, "%s:%s" % (country, m["id"]), m["e"].strip(), _day(m["b"]),
                                  _day(m["c"]), bool(m["est"]), m["c"] == "PERM", (m["d"] or "").strip()))
        return out
    return parse


# ---------------------------------------------------------------- fetching

async def _get(session, url: str, headers: dict[str, str] | None = None) -> tuple[int, bytes, Any]:
    import aiohttp  # noqa: PLC0415 - Home Assistant's own dependency; kept out of the pure part

    try:
        async with session.get(url, headers={**HEADERS, **(headers or {})},
                               timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
            if resp.status == 304:
                return 304, b"", resp.headers
            if resp.status != 200:
                wait = resp.headers.get("Retry-After", "") if resp.status == 429 else ""
                raise ReadFailed("HTTP %d" % resp.status, float(wait) if wait.isdigit() else None)
            body = bytearray()
            async for chunk in resp.content.iter_chunked(1 << 16):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ReadFailed("answer larger than %d bytes" % MAX_BYTES)
            return 200, bytes(body), resp.headers
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ReadFailed("no answer (%s)" % type(err).__name__) from None


async def _parsed(run, parse, body: bytes):
    """! A page that changed shape is a failed read, never "nothing is closed"."""
    try:
        return await run(parse, body)
    except (ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as err:
        raise ReadFailed("answer not understood (%s)" % type(err).__name__) from None


class Source:
    """One address, asked every `every`. `notices` is its last good answer."""

    def __init__(self, name: str, url: str, parse, every: dt.timedelta, dated: bool = False) -> None:
        self.name, self.url, self.parse, self.every, self.dated = name, url, parse, every, dated
        self.notices: list[Notice] = []
        self._etag: str | None = None

    async def read(self, session, run, now: dt.datetime) -> None:
        status, body, headers = await _get(session, self.url, {"If-None-Match": self._etag} if self._etag else None)
        if self.dated:
            made = email.utils.parsedate_to_datetime(headers["Last-Modified"]) if headers.get("Last-Modified") else None
            if made is not None and now - made > FROZEN_AFTER:
                raise ReadFailed("not rebuilt since %s" % made.strftime("%d %b %H:%M UTC"))
        if status == 200:
            self.notices = await _parsed(run, self.parse, body)
            self._etag = headers.get("ETag")


class Canada(Source):
    BATCH = 50

    def __init__(self, codes: list[str]) -> None:
        super().__init__("ca", "https://plan.navcanada.ca/weather/api/alpha/", parse_canada, dt.timedelta(minutes=15))
        self._codes = list(codes)

    async def read(self, session, run, now: dt.datetime) -> None:
        """! All or nothing: a batch that failed must not read as airports with no notices."""
        found: list[Notice] = []
        for i in range(0, len(self._codes), self.BATCH):
            batch = self._codes[i:i + self.BATCH]
            for _ in range(3):
                url = "%s?%s&alpha=notam" % (self.url, "&".join("site=" + c for c in batch))
                _, body, _ = await _get(session, url)
                notices, unknown = await _parsed(run, self.parse, body)
                if not unknown:
                    break
                batch = [c for c in batch if c not in unknown]
            else:
                raise ReadFailed("the service refused the airports asked for")
            found += notices
        self.notices = found


_FI = "https://www.ais.fi/bulletins/%s.htm"
PAGES = {"fi": "efinen", "ee": "eettvfr", "lv": "evrrvfr", "lt": "eyvlvfr"}


def make(country: str, codes: list[str]) -> Source:
    if country == "us":
        return Source("us", "https://nasstatus.faa.gov/api/airport-events", parse_faa, dt.timedelta(minutes=2))
    if country == "ca":
        return Canada(codes)
    if country == "gb":
        return Source("gb", "https://pibs.nats.co.uk/operational/pibs/PIB.xml", parse_uk, dt.timedelta(minutes=10), dated=True)
    return Source(country, _FI % PAGES[country], parse_bulletin(country), dt.timedelta(minutes=10), dated=True)


# Read from the NOTAM Management Service, with a key of the user's own (nms.py). Its terms: not to be called the FAA's data; it
# asks that people are told it is not the authority on notices from outside the US.
KEYED = ("pl", "de", "dk", "ro", "md", "il")
NMS_URL = "https://nms.aim.faa.gov/"

# who to credit, and where a person can look: [credit on the map, name in the text, link's label, link]
CREDIT = {
    "us": ("Airport restrictions: FAA, https://nasstatus.faa.gov", "the FAA", "FAA airport status", "https://nasstatus.faa.gov/"),
    "ca": ("Airport restrictions: NAV CANADA, https://www.navcanada.ca", "NAV CANADA", "NAV CANADA notices",
           "https://plan.navcanada.ca/wxrecall/"),
    "gb": ("Airport restrictions: NATS, https://nats.aero/ais", "NATS, the UK's notice service", "UK notices", "https://nats.aero/ais"),
    **{c: ("Airport restrictions: Fintraffic ANS, https://www.ais.fi", "Fintraffic ANS, Finland's notice service", "Bulletin",
           (_FI % (p + "-fr"))) for c, p in PAGES.items()},
    **{c: ("Airport restrictions: NOTAM Management Service, https://nms.aim.faa.gov",
           "the NOTAM Management Service in the US, which is not the authority on notices from other countries",
           "NOTAM Management Service", NMS_URL) for c in KEYED},
}
COUNTRIES = tuple(CREDIT)
