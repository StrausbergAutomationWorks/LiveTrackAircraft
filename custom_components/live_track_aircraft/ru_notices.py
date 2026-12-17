"""Rosaviatsia's airport notices: from the channel's public web page to what is restricted now (backlog 373).

Rosaviatsia, Russia's civil aviation agency, announces every temporary restriction at an airport, and its end, in short posts
on its public Telegram channel. This module reads the page Telegram serves for that channel (ru_channel.py fetches it) and
answers one question: which airports are restricted now. It imports nothing from Home Assistant and does no I/O.

WHAT A NOTICE SAYS, measured on 760 posts, 2026-10-31 to 2026-12-17. Airport names first, then one of:
  "ВВЕДЕНЫ временные ограничения на прием и выпуск"           arrivals and departures suspended
  "СНЯТЫ ограничения на прием и выпуск"                       lifted
  "СНЯТЫ ограничения на выпуск", arrivals still restricted    departures only
  "принимает и отправляет рейсы по согласованию с ..."        only by agreement with the authorities
Typing slips are common ("временны ограничения", "ограниченияна прием") and allowed for. Posts about snow and delays name the
same airports and say "принимать и отправлять": they are not notices and do not match.

! THE LAST WORD ON AN AIRPORT COUNTS, AND IT AGES. Some restrictions end without a post: Zhukovsky's of 2026-12-13 was
never announced as lifted, and a post two days later has it handling flights. After NO_LIFT_AFTER the notice is shown as
having no lift announced, and after GONE_AFTER not at all (2026-12-17).

! POSTS ARE EDITED. One was corrected in place to "the airport is open" (9829). So a post is read again every time it is on
the page, and one that has gone from the page's range is forgotten.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from html.parser import HTMLParser
from typing import Any, NamedTuple

from .ru_airports import AIRPORTS, BY_NAME

CHANNEL = "favt_info"
NO_LIFT_AFTER = dt.timedelta(hours=24)
GONE_AFTER = dt.timedelta(hours=48)

CLOSED, LIMITED, NO_LIFT, LIFTED = "closed", "limited", "no_lift_announced", "lifted"
# scope: what exactly is restricted
BOTH, DEPARTURES_ONLY, ARRIVALS_ONLY, BY_AGREEMENT = (
    "arrivals_and_departures", "departures_only", "arrivals_only", "by_agreement")


class Post(NamedTuple):
    number: int
    time: dt.datetime
    text: str


class Notice(NamedTuple):
    """What one post says about its airports. `unplaced`: names the table does not hold."""
    status: str
    scope: str
    codes: tuple[str, ...]
    unplaced: tuple[str, ...]


class Restriction(NamedTuple):
    code: str
    status: str
    scope: str
    since: dt.datetime
    post: int


# ---------------------------------------------------------------- the page

class _Page(HTMLParser):
    """The posts on one page. Only <div> depth is counted: the page's other tags do not close reliably."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.posts: dict[int, dict[str, Any]] = {}
        self._cur: dict[str, Any] | None = None
        self._depth = 0
        self._text_at: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "div":
            self._depth += 1
            channel, _, number = (a.get("data-post") or "").partition("/")
            if channel.lower() == CHANNEL and number.isdigit():
                self._cur = self.posts.setdefault(int(number), {"text": [], "time": None})
            # js-message_text is the post; js-message_reply_text is the quoted post above it
            elif self._cur is not None and self._text_at is None and "js-message_text" in (a.get("class") or "").split():
                self._text_at = self._depth
        elif tag == "br" and self._text_at is not None:
            self._cur["text"].append("\n")
        elif tag == "time" and self._cur is not None and a.get("datetime"):
            self._cur["time"] = a["datetime"]

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            if self._text_at is not None and self._depth <= self._text_at:
                self._text_at = None
            self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._text_at is not None:
            self._cur["text"].append(data)


def parse_page(page: str) -> list[Post]:
    """Every post on the page that carries a time, oldest first. One without text (a photo) has an empty text."""
    p = _Page()
    p.feed(page)
    out = []
    for number, raw in sorted(p.posts.items()):
        try:
            time = dt.datetime.fromisoformat(raw["time"])
        except (TypeError, ValueError):
            continue
        if time.tzinfo is not None:
            out.append(Post(number, time.astimezone(dt.UTC), "".join(raw["text"])))
    return out


# ---------------------------------------------------------------- one notice

_WHAT = r"на\s*(прием\s+и\s+выпуск|выпуск|прием)\b"
_EXTRA = r"(?:(?:дополнительны\w*|временн?ы?\w*)\*?\s+)*ограничения\s*\*?\s*"
_RULE = re.compile(
    rf"(?P<on>введены)\s+{_EXTRA}{_WHAT}"
    rf"|(?P<off>сняты)\s+{_EXTRA}{_WHAT}"
    r"|(?P<agree>принима(?:ет|ют)\s+и\s+отправля(?:ет|ют)\s+рейсы\s*по\s+согласованию)")
_OPEN_AGAIN = re.compile(r"аэропорт\w*\s+открыт\w*\s+на\s+прием\s+и\s+выпуск")
_SPLIT = re.compile(r"[\n,;—–]|\s+и\s+")
_HEAD_WORD = re.compile(r"^\W*аэропорт(?:ы|ов|а)?\b")
_LONGEST_NAME = 45


def _plain(text: str) -> str:
    """Lower case, one form per letter, no emoji, single spaces; line ends kept."""
    text = unicodedata.normalize("NFC", text).lower().replace("ё", "е").replace("\xa0", " ")
    text = re.sub(r"[^\w\s().,;:*—–-]", " ", text)
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n"))


def _place(name: str) -> str | None:
    """The IATA code for a name as written: "ульяновск (восточный)" whole first, then without its brackets."""
    whole = re.sub(r"\s+", " ", name).strip()
    return BY_NAME.get(whole) or BY_NAME.get(re.sub(r"\s*\(.*$", "", whole).strip())


def read_notice(text: str) -> Notice | None:
    """What the post says, or None when it is not a notice. More than one rule in a post is not read: none was in the
    sample, and guessing which names belong to which rule could show a closed airport as open."""
    plain = _plain(text)
    found = list(_RULE.finditer(plain))
    if len(found) != 1:
        return None
    m = found[0]
    names = [n.strip(" .:*-") for n in _SPLIT.split(_HEAD_WORD.sub("", plain[:m.start()].strip()))]
    names = [n for n in names if n and n != "_"]
    if not names or any(len(n) > _LONGEST_NAME for n in names):
        return None
    codes, unplaced = [], []
    for name in names:
        code = _place(name)
        if code is None:
            unplaced.append(name)
        elif code not in codes:
            codes.append(code)
    if m["agree"]:
        status, scope = LIMITED, BY_AGREEMENT
    else:
        what = re.sub(r"\s+", " ", m[2] or m[4])
        if what == "прием и выпуск":
            status, scope = (CLOSED if m["on"] else LIFTED), BOTH
        else:
            # one direction: still restricted in the other, whichever way it is put
            status = LIMITED
            scope = DEPARTURES_ONLY if (what == "выпуск") == bool(m["off"]) else ARRIVALS_ONLY
    if status != LIFTED and _OPEN_AGAIN.search(plain, m.end()):
        status, scope = LIFTED, BOTH
    return Notice(status, scope, tuple(codes), tuple(unplaced))


def looks_like_notice(text: str) -> bool:
    """A post read_notice could not read that may be one: for the sensor, so a change of wording is seen."""
    plain = _plain(text)
    return "ограничени" in plain and bool(re.search(r"\b(введены|сняты|согласованию)\b", plain))


# ---------------------------------------------------------------- the channel's last word

class Board:
    """The posts of the last GONE_AFTER and what they add up to."""

    def __init__(self) -> None:
        self._posts: dict[int, Post] = {}

    @property
    def newest(self) -> int | None:
        return max(self._posts, default=None)

    def take(self, page: list[Post], now: dt.datetime) -> None:
        """Read a page in: its posts replace what was held, and a held post missing from its range was deleted."""
        if page:
            numbers = {p.number for p in page}
            low, high = min(numbers), max(numbers)
            for n in [n for n in self._posts if low <= n <= high and n not in numbers]:
                del self._posts[n]
            self._posts.update((p.number, p) for p in page)
        for n in [n for n, p in self._posts.items() if now - p.time >= GONE_AFTER]:
            del self._posts[n]

    def state(self, now: dt.datetime) -> dict[str, Any]:
        """{'restrictions': {code: Restriction}, 'unplaced': [names], 'unread': [post numbers]}."""
        last: dict[str, Restriction] = {}
        unplaced: set[str] = set()
        unread: list[int] = []
        for n in sorted(self._posts):
            post = self._posts[n]
            notice = read_notice(post.text)
            if notice is None:
                if looks_like_notice(post.text):
                    unread.append(n)
                continue
            unplaced.update(notice.unplaced)
            for code in notice.codes:
                last[code] = Restriction(code, notice.status, notice.scope, post.time, n)
        out = {}
        for code, r in sorted(last.items()):
            age = now - r.since
            if r.status == LIFTED or age >= GONE_AFTER:
                continue
            out[code] = r._replace(status=NO_LIFT) if age >= NO_LIFT_AFTER else r
        return {"restrictions": out, "unplaced": sorted(unplaced), "unread": unread}


# ---------------------------------------------------------------- the marker

# fill, label: closed red, limited amber, no lift announced grey (2026-12-17)
COLORS = {CLOSED: ("#C62828", "#FFFFFF"), LIMITED: ("#F9A825", "#1C1400"), NO_LIFT: ("#616161", "#FFFFFF")}
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
           "December")
_NOW = {BOTH: "Arrivals and departures suspended", DEPARTURES_ONLY: "Departures only, arrivals suspended",
        ARRIVALS_ONLY: "Arrivals only, departures suspended",
        BY_AGREEMENT: "Flights only by agreement with the authorities"}
_SHORT = {CLOSED: "closed", LIMITED: "open with limits", NO_LIFT: "no lift announced"}
# the whole address: the card links a bare domain to its front page (06_MAP_CONTRACT.md D4d)
ATTRIBUTION = "Airport restrictions: Rosaviatsia, https://t.me/favt_info"


def _when(instant: dt.datetime, tz: dt.tzinfo) -> tuple[str, str]:
    local = instant.astimezone(tz)
    return f"{local:%H:%M}", f"{local.day} {_MONTHS[local.month - 1]}"


def click_text(r: Restriction, tz: dt.tzinfo) -> dict[str, str]:
    clock, day = _when(r.since, tz)
    if r.status == NO_LIFT:
        # ! What was announced and when, not "suspended since": a partial reopening is the last word on an airport whose
        # arrivals stopped earlier than that notice.
        said = _NOW[r.scope]
        text = (f"No lift announced\n\nAnnounced at {clock} on {day}: {said[0].lower()}{said[1:]}. Rosaviatsia, Russia's "
                "aviation agency, has not announced an end since. The airport may be open.")
    else:
        text = (f"{_NOW[r.scope]}\nSince {clock} on {day}\n\nAnnounced by Rosaviatsia, Russia's aviation agency. "
                "It gives no reason beyond flight safety.")
    return {"title": f"{AIRPORTS[r.code][0]} ({r.code})", "text": text}


def name(r: Restriction) -> str:
    """The entity's name, which the map's hover box shows."""
    return f"{AIRPORTS[r.code][0]}: {_SHORT[r.status]}"


def attributes(r: Restriction, tz: dt.tzinfo) -> dict[str, Any]:
    """The marker, by the shared map's contract (06_MAP_CONTRACT.md D4a, D4a-pill, D4e, D4f, D4g, D10)."""
    fill, label = COLORS[r.status]
    return {
        "map_layer": "fixed", "identity": r.code,
        "marker_label": r.code, "marker_shape": "pill", "marker_color": fill, "marker_label_color": label,
        "marker_label_outline_color": "none", "marker_ring_color": "#FFFFFF", "marker_ring_width": 2,
        "marker_group": "airport_restrictions", "marker_group_label": "Airport restrictions", "marker_group_order": 90,
        "marker_info": click_text(r, tz),
        "marker_links": [{"label": "Notice on Telegram", "url": f"https://t.me/{CHANNEL}/{r.post}"}],
        "restriction": r.status, "restriction_scope": r.scope, "last_seen": r.since.isoformat(timespec="seconds"),
    }
