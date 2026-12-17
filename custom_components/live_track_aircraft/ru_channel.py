"""Reading the channel's public web page (backlog 373): the request, the optional proxy, and how far back to read.

The page is Telegram's own, https://t.me/s/favt_info: no key, no account, 20 posts, older ones with ?before=<number>.
Measured 2026-12-17: about 10 kB as sent, and `Cache-Control: no-store`, so there is nothing to ask conditionally.

! THE REQUEST SAYS NOTHING ABOUT WHO IS ASKING. An ordinary browser's User-Agent, no cookies kept (the page sets one per
visit), no header naming Home Assistant, this integration or its repository. The channel belongs to a Russian state agency,
and a user may have good reason not to be known as its reader.

! WITH A PROXY SET, ONLY THE PROXY. A proxy that does not answer is a failed read. Nothing here ever falls back to asking
directly: that would undo the one thing the user set it for. The proxy's address is never logged, nor put on an entity.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
from typing import Any, NamedTuple
from urllib.parse import unquote, urlsplit

from .ru_notices import CHANNEL, GONE_AFTER, Board, Post, parse_page

URL = f"https://t.me/s/{CHANNEL}"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT_S = 30
MAX_BYTES = 4 * 1024 * 1024           # the page is ~145 kB unpacked; a cap, not a size
# Two days of posts were 2 to 5 pages in the sample. The cap keeps a flood, or a page that never gets older, from looping.
MAX_PAGES = 15


class ReadFailed(Exception):
    """No usable page. `retry_after`: the seconds Telegram asked for, after HTTP 429."""

    def __init__(self, why: str, retry_after: float | None = None) -> None:
        super().__init__(why)
        self.retry_after = retry_after


class Proxy(NamedTuple):
    url: str
    user: str | None
    password: str | None


def parse_proxy(text: str | None) -> Proxy | None:
    """`http://[user:password@]host:port`, or None when it is anything else."""
    if not text or not isinstance(text, str):
        return None
    try:
        u = urlsplit(text.strip())
        port = u.port
    except ValueError:
        return None
    if u.scheme != "http" or not u.hostname or not port or u.path not in ("", "/") or u.query or u.fragment:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return Proxy(f"http://{host}:{port}", unquote(u.username) if u.username else None,
                 unquote(u.password) if u.password is not None else None)


def _via(proxy: Proxy | None) -> dict[str, Any]:
    """aiohttp's arguments for the proxy. The password goes in a header sent with the CONNECT that opens the tunnel, so
    it reaches the proxy and not Telegram."""
    if proxy is None:
        return {}
    if not proxy.user:
        return {"proxy": proxy.url}
    token = base64.b64encode(f"{proxy.user}:{proxy.password or ''}".encode()).decode("ascii")
    return {"proxy": proxy.url, "proxy_headers": {"Proxy-Authorization": "Basic " + token}}


async def fetch(session, proxy: Proxy | None, before: int | None = None) -> str:
    """One page as text. Raises ReadFailed, whose message never holds the proxy's address."""
    import aiohttp  # noqa: PLC0415 - Home Assistant's own dependency; kept out of the pure part

    url = URL if before is None else f"{URL}?before={before}"
    try:
        # A redirect is how Telegram says a channel has no web page: not followed, so nothing else is ever asked.
        async with session.get(url, headers=HEADERS, allow_redirects=False,
                               timeout=aiohttp.ClientTimeout(total=TIMEOUT_S), **_via(proxy)) as resp:
            if resp.status != 200:
                wait = resp.headers.get("Retry-After", "") if resp.status == 429 else ""
                raise ReadFailed("HTTP %d" % resp.status, float(wait) if wait.isdigit() else None)
            body = bytearray()
            async for chunk in resp.content.iter_chunked(1 << 16):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ReadFailed("page larger than %d bytes" % MAX_BYTES)
            return bytes(body).decode("utf-8", "replace")
    except aiohttp.ClientHttpProxyError as err:
        raise ReadFailed("the proxy refused: HTTP %s" % err.status) from None
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ReadFailed("no answer%s (%s)" % (" through the proxy" if proxy else "", type(err).__name__)) from None


async def read_page(session, proxy: Proxy | None, run, before: int | None = None) -> list[Post]:
    """One page's posts. `run(fn, *args)` runs the parse off the event loop."""
    posts = await run(parse_page, await fetch(session, proxy, before))
    if not posts and before is None:
        raise ReadFailed("the page holds no posts")
    return posts


async def refresh(board: Board, session, proxy: Proxy | None, run, now: dt.datetime) -> None:
    """Bring the board up to date: the newest page, then older ones until they meet what is held or are too old to count.

    ! ALL OR NOTHING. The pages are read first and taken together, so a failure half way leaves the board as it was,
    never with a hole in it that a lift may have fallen through."""
    held = board.newest
    pages: list[list[Post]] = []
    before: int | None = None
    for _ in range(MAX_PAGES):
        page = await read_page(session, proxy, run, before)
        if not page:
            break
        pages.append(page)
        oldest = page[0]
        if (held is not None and oldest.number <= held) or now - oldest.time >= GONE_AFTER:
            break
        before = oldest.number
    for page in reversed(pages):
        board.take(page, now)


async def check(session, proxy: Proxy | None, run) -> str:
    """The setup dialog's verdict: "ok", "proxy_failed" or "cannot_connect"."""
    try:
        await read_page(session, proxy, run)
    except ReadFailed:
        return "proxy_failed" if proxy else "cannot_connect"
    return "ok"
