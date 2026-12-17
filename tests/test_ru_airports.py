"""Russian airport restrictions (backlog 373): the notices, how they age, how far back is read, and the proxy rule.

The notice texts are the channel's own wording, slips included. The pages are made here in the channel page's markup.
"""
import asyncio
import datetime as dt
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import load, source  # noqa: E402


class _ClientError(Exception):
    pass


class _ProxyError(_ClientError):
    def __init__(self, status):
        super().__init__("http://user:secret@proxy.example:8080")
        self.status = status


if "aiohttp" not in sys.modules:
    sys.modules["aiohttp"] = types.SimpleNamespace(
        ClientError=_ClientError, ClientHttpProxyError=_ProxyError, ClientTimeout=lambda total: total)

N = load("ru_notices")
A = load("ru_airports")
F = load("ru_channel")
UTC = dt.UTC
NOW = dt.datetime(2026, 12, 17, 6, 0, tzinfo=UTC)
SIGN = "\n\n✈ Говорит Росавиация | MАХ"
ON = "\n\n✈️ВВЕДЕНЫ временные ограничения на прием и выпуск воздушных судов.\n\nОграничения необходимы для обеспечения безопасности полетов." + SIGN
OFF = "\n\n✈️СНЯТЫ ограничения на прием и выпуск воздушных судов.\n\nОграничения вводили для обеспечения безопасности полетов." + SIGN
AGREE = "\n\nпринимает и отправляет рейсы по согласованию с соответствующими органами в связи с введением временных ограничений на использование воздушного пространства в районе авиагавани." + SIGN


def ago(**kw):
    return NOW - dt.timedelta(**kw)


def post(number, text, **kw):
    return N.Post(number, ago(**kw), text)


def page(*posts, quote=None):
    """The channel page's markup: a quoted post above the text, line ends as <br/>, emoji in <i>/<b>, names in <b>."""
    out = []
    for p in posts:
        body = p.text.replace("\n", "<br/>")
        q = ('<a class="tgme_widget_message_reply" href="#"><div class="tgme_widget_message_text js-message_reply_text" '
             'dir="auto">%s</div></a>' % quote) if quote else ""
        out.append(
            '<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="favt_info/%d">'
            '<div class="tgme_widget_message_bubble"><div class="tgme_widget_message_author"><span>Говорит</span></div>%s'
            '<div class="tgme_widget_message_text js-message_text" dir="auto"><i class="emoji"><b>⛔</b></i><b>%s</b></div>'
            '<div class="tgme_widget_message_footer"><span class="tgme_widget_message_meta"><a href="#"><time datetime="%s" '
            'class="time">05:38</time></a></span></div></div></div></div>' % (p.number, q, body, p.time.isoformat()))
    return "<html><body><img src='x'>" + "".join(out) + "</body></html>"


class Notices(unittest.TestCase):
    def read(self, text):
        return N.read_notice(text)

    def test_closed_and_lifted(self):
        self.assertEqual(self.read("⛔️Аэропорт ПЕНЗА" + ON), N.Notice("closed", "arrivals_and_departures", ("PEZ",), ()))
        self.assertEqual(self.read("🟢Аэропорт ПЕНЗА" + OFF).status, "lifted")

    def test_several_airports_however_they_are_listed(self):
        self.assertEqual(self.read("⛔️Аэропорты\n\n— ПЕНЗА\n\n— САРАТОВ (Гагарин)" + ON).codes, ("PEZ", "GSV"))
        self.assertEqual(self.read("Аэропорты\n\n🔻КИРОВ (Победилово)\n\n🔻ПЕРМЬ (Большое Савино)\n\n🚫ВВЕДЕНЫ временные ограничения на прием и выпуск").codes, ("KVX", "PEE"))
        three = "Аэропорты ВНУКОВО, ДОМОДЕДОВО и ЖУКОВСКИЙ (Раменское)\n\nпринимают и отправляют рейсы по согласованию с соответствующими органами"
        self.assertEqual(self.read(three), N.Notice("limited", "by_agreement", ("VKO", "DME", "ZIA"), ()))

    def test_the_slips_seen(self):
        for line in ("ВВЕДЕНЫ временны ограничения на прием и выпуск", "ВВЕДЕНЫ временные ограниченияна прием и выпуск",
                     "ВВЕДЕНЫ дополнительные* временные ограничения на прием и выпуск", "ВВЕДЕНЫ\xa0временные ограничения на приём и выпуск"):
            self.assertEqual(self.read("Аэропорт ГЕЛЕНДЖИК\n\n" + line).status, "closed", line)
        for line in ("СНЯТЫ временные ограничения на прием и выпуск", "СНЯТЫ дополнительные временные ограничения* на прием и выпуск",
                     "СНЯТЫ ограниченияна прием и выпуск"):
            self.assertEqual(self.read("Аэропорт ГЕЛЕНДЖИК\n\n" + line).status, "lifted", line)
        self.assertEqual(self.read("Аэропорт ДОМОДЕДОВО\n\nпринимает и отправляет рейсыпо согласованию с органами").scope, "by_agreement")
        self.assertEqual(self.read("Аэропорт Астрахань (Нариманово)" + ON).codes, ("ASF",))

    def test_one_direction_is_still_a_restriction(self):
        for line, scope in (("СНЯТЫ ограничения на выпуск", "departures_only"), ("СНЯТЫ ограничения на прием", "arrivals_only"),
                            ("ВВЕДЕНЫ временные ограничения на прием", "departures_only"), ("ВВЕДЕНЫ временные ограничения на выпуск", "arrivals_only")):
            n = self.read("Аэропорт ВНУКОВО\n\n" + line + " воздушных судов.")
            self.assertEqual((n.status, n.scope), ("limited", scope), line)

    def test_an_edit_that_says_open_is_a_lift(self):
        self.assertEqual(self.read("Аэропорт ИЖЕВСК" + ON + "\n\nUPD: аэропорт открыт на прием и выпуск воздушных судов").status, "lifted")

    def test_weather_posts_are_not_notices(self):
        for text in ("❗️Аэропорты Внуково, Домодедово, Жуковский и Шереметьево продолжают принимать и отправлять рейсы в условиях продолжающегося снегопада.",
                     "Столичные аэропорты принимают и отправляют рейсы, несмотря на продолжающийся снегопад", ""):
            self.assertIsNone(self.read(text))
            self.assertFalse(N.looks_like_notice(text))

    def test_a_notice_it_cannot_read_is_reported_not_guessed(self):
        both = "Аэропорт ПЕНЗА\n\nСНЯТЫ ограничения на прием и выпуск\n\nАэропорт САМАРА\n\nВВЕДЕНЫ ограничения на прием и выпуск"
        self.assertIsNone(self.read(both))
        self.assertTrue(N.looks_like_notice(both))

    def test_an_unknown_name_is_listed(self):
        n = self.read("Аэропорты\n— ПЕНЗА\n— СИМФЕРОПОЛЬ" + ON)
        self.assertEqual((n.codes, n.unplaced), (("PEZ",), ("симферополь",)))

    def test_ulyanovsks_two_airports(self):
        self.assertEqual(self.read("Аэропорт УЛЬЯНОВСК (Баратаевка)" + ON).codes, ("ULV",))
        self.assertEqual(self.read("Аэропорт УЛЬЯНОВСК (Восточный)" + ON).codes, ("ULY",))

    def test_the_table(self):
        self.assertEqual(len(A.BY_NAME), sum(len(r[3]) for r in A.AIRPORTS.values()))
        for code, (english, lat, lon, names) in A.AIRPORTS.items():
            self.assertRegex(code, "^[A-Z]{3}$")
            self.assertTrue(english.endswith(" Airport") and 41 < lat < 73 and 19 < lon < 180 and names, code)
            for n in names:
                self.assertEqual(n, N._plain(n), "a name the reader could never match")


class Page(unittest.TestCase):
    def test_posts_times_and_the_quoted_post_left_out(self):
        p = post(9877, "Аэропорт МАХАЧКАЛА (Уйташ)" + OFF, hours=1)
        got = N.parse_page(page(p, post(9876, "", hours=2), quote="Аэропорт ГРОЗНЫЙ ВВЕДЕНЫ"))
        self.assertEqual([x.number for x in got], [9876, 9877])
        self.assertEqual(got[1].time, p.time)
        self.assertNotIn("ГРОЗНЫЙ", got[1].text)
        self.assertEqual(N.read_notice(got[1].text).codes, ("MCX",))

    def test_another_channel_or_rubbish(self):
        self.assertEqual(N.parse_page(page(post(1, "x", hours=1)).replace("favt_info/", "other/")), [])
        self.assertEqual(N.parse_page("<div><div data-post='favt_info/5'><time datetime='soon'>"), [])


class Ageing(unittest.TestCase):
    def board(self, *posts):
        b = N.Board()
        b.take(list(posts), NOW)
        return b

    def held(self, *posts, now=NOW):
        return {c: r.status for c, r in self.board(*posts).state(now)["restrictions"].items()}

    def test_the_last_word_counts(self):
        self.assertEqual(self.held(post(1, "Аэропорт ПЕНЗА" + ON, hours=3), post(2, "Аэропорт ПЕНЗА" + OFF, hours=1)), {})
        self.assertEqual(self.held(post(1, "Аэропорт ВНУКОВО" + ON, hours=3), post(2, "Аэропорт ВНУКОВО" + AGREE, hours=1)), {"VKO": "limited"})

    def test_24_and_48_hours(self):
        p = "Аэропорт ПЕНЗА" + ON
        self.assertEqual(self.held(post(1, p, hours=23, minutes=59)), {"PEZ": "closed"})
        self.assertEqual(self.held(post(1, p, hours=24)), {"PEZ": "no_lift_announced"})
        self.assertEqual(self.held(post(1, p, hours=47, minutes=59)), {"PEZ": "no_lift_announced"})
        self.assertEqual(self.held(post(1, p, hours=48)), {})

    def test_it_ages_without_a_new_page(self):
        b = self.board(post(1, "Аэропорт ПЕНЗА" + ON, hours=1))
        self.assertEqual(b.state(NOW + dt.timedelta(hours=23))["restrictions"]["PEZ"].status, "no_lift_announced")
        self.assertEqual(b.state(NOW + dt.timedelta(hours=47))["restrictions"], {})

    def test_an_edited_and_a_deleted_post(self):
        b = self.board(post(1, "Аэропорт САМАРА" + ON, hours=3), post(2, "Аэропорт ПЕНЗА" + ON, hours=2), post(3, "Аэропорт УФА" + ON, hours=1))
        b.take([post(1, "Аэропорт САМАРА" + ON + "\nUPD: аэропорт открыт на прием и выпуск", hours=3), post(3, "Аэропорт УФА" + ON, hours=1)], NOW)
        self.assertEqual(set(b.state(NOW)["restrictions"]), {"UFA"})

    def test_a_post_older_than_the_page_is_kept(self):
        b = self.board(post(1, "Аэропорт САМАРА" + ON, hours=3))
        b.take([post(5, "Аэропорт УФА" + ON, hours=1)], NOW)
        self.assertEqual(set(b.state(NOW)["restrictions"]), {"KUF", "UFA"})

    def test_unread_and_unplaced_are_reported(self):
        s = self.board(post(1, "Ограничения для полетов в/из Калининграда СНЯТЫ.", hours=1), post(2, "Аэропорт НИГДЕ" + ON, hours=1)).state(NOW)
        self.assertEqual((s["unread"], s["unplaced"], s["restrictions"]), ([1], ["нигде"], {}))


class Marker(unittest.TestCase):
    CST = dt.timezone(dt.timedelta(hours=-6))

    def marker(self, status="closed", scope="arrivals_and_departures"):
        return N.Restriction("PEZ", status, scope, dt.datetime(2026, 12, 16, 18, 40, 21, tzinfo=UTC), 9868)

    def test_the_click_text_lee_approved(self):
        self.assertEqual(N.click_text(self.marker(), self.CST), {
            "title": "Penza Airport (PEZ)",
            "text": "Arrivals and departures suspended\nSince 12:40 on 16 December\n\nAnnounced by Rosaviatsia, Russia's aviation "
                    "agency. It gives no reason beyond flight safety."})

    def test_grey_does_not_say_closed_now(self):
        text = N.click_text(self.marker("no_lift_announced"), self.CST)["text"]
        self.assertIn("No lift announced", text)
        self.assertIn("Announced at 12:40 on 16 December: arrivals and departures suspended. ", text)
        self.assertNotIn("Since", text)
        self.assertIn("may be open", text)

    def test_every_status_and_scope_has_words_and_colours(self):
        for scope in ("arrivals_and_departures", "departures_only", "arrivals_only", "by_agreement"):
            for status in ("closed", "limited", "no_lift_announced"):
                a = N.attributes(self.marker(status, scope), self.CST)
                self.assertRegex(a["marker_color"], "^#[0-9A-F]{6}$")
                self.assertRegex(a["marker_label_color"], "^#[0-9A-F]{6}$")
                self.assertTrue(a["marker_info"]["text"] and N.name(self.marker(status, scope)))

    def test_the_contract(self):
        a = N.attributes(self.marker(), self.CST)
        self.assertEqual((a["marker_shape"], a["marker_label"], a["map_layer"], a["marker_group"]), ("pill", "PEZ", "fixed", "airport_restrictions"))
        self.assertNotIsInstance(a["marker_ring_width"], bool)
        self.assertEqual(a["marker_links"], [{"label": "Notice on Telegram", "url": "https://t.me/favt_info/9868"}])
        self.assertNotIn("icon_rotation_deg", a)
        self.assertTrue(N.ATTRIBUTION.endswith("https://t.me/favt_info"))

    def test_three_colours(self):
        self.assertEqual([N.COLORS[s][0] for s in ("closed", "limited", "no_lift_announced")], ["#C62828", "#F9A825", "#616161"])


# ------------------------------------------------------------ the request

class _Resp:
    def __init__(self, status=200, body="", headers=None):
        self.status, self.headers, self._body = status, headers or {}, body.encode()
        self.content = self

    async def iter_chunked(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    """Answers by the ?before= asked; keeps every request."""

    def __init__(self, pages, error=None):
        self.pages, self.error, self.asked = pages, error, []

    def get(self, url, **kw):
        self.asked.append((url, kw))
        if self.error:
            raise self.error
        key = int(url.split("before=")[1]) if "before=" in url else None
        got = self.pages[key]
        return got if isinstance(got, _Resp) else _Resp(body=got)


async def run(fn, *args):
    return fn(*args)


PROXY = F.Proxy("http://proxy.example:8080", "user", "se:cret")


class Request(unittest.TestCase):
    def refresh(self, board, session, proxy=None, now=NOW):
        asyncio.run(F.refresh(board, session, proxy, run, now))

    def test_it_says_nothing_about_who_asks(self):
        s = _Session({None: page(post(5, "Аэропорт УФА" + ON, hours=1), post(1, "", hours=50))})
        self.refresh(N.Board(), s)
        (url, kw), = s.asked
        self.assertEqual(url, "https://t.me/s/favt_info")
        told = (url + str(kw)).lower()
        for word in ("strausberg", "live", "homeassistant", "home assistant", "github", "recordwise", "saw"):
            self.assertNotIn(word, told)
        self.assertIn("Mozilla/5.0", kw["headers"]["User-Agent"])
        self.assertFalse(kw["allow_redirects"])
        self.assertNotIn("proxy", kw)

    def test_the_proxy_gets_the_password_and_telegram_does_not(self):
        s = _Session({None: page(post(1, "", hours=50))})
        self.refresh(N.Board(), s, PROXY)
        kw = s.asked[0][1]
        self.assertEqual(kw["proxy"], "http://proxy.example:8080")
        self.assertEqual(kw["proxy_headers"], {"Proxy-Authorization": "Basic dXNlcjpzZTpjcmV0"})
        self.assertNotIn("Proxy-Authorization", kw["headers"])

    def test_a_failing_proxy_is_never_gone_around(self):
        for err in (_ProxyError(407), sys.modules["aiohttp"].ClientError("http://user:se:cret@proxy.example"), asyncio.TimeoutError(), OSError()):
            if isinstance(err, _ProxyError) and sys.modules["aiohttp"].ClientHttpProxyError is not _ProxyError:
                continue
            s = _Session({}, err)
            with self.assertRaises(F.ReadFailed) as got:
                self.refresh(N.Board(), s, PROXY)
            self.assertTrue(s.asked and all(kw.get("proxy") == PROXY.url for _, kw in s.asked))
            self.assertNotIn("cret", str(got.exception))
            self.assertNotIn("proxy.example", str(got.exception))

    def test_reads_back_two_days_the_first_time(self):
        s = _Session({None: page(post(60, "Аэропорт УФА" + ON, hours=5), post(59, "Аэропорт ПЕНЗА" + OFF, hours=6)),
                      59: page(post(58, "Аэропорт ПЕНЗА" + ON, hours=20), post(57, "Аэропорт САМАРА" + ON, hours=30)),
                      57: page(post(56, "Аэропорт КАЗАНЬ" + ON, hours=49))})
        b = N.Board()
        self.refresh(b, s)
        self.assertEqual(len(s.asked), 3)
        self.assertEqual({c: r.status for c, r in b.state(NOW)["restrictions"].items()}, {"UFA": "closed", "KUF": "no_lift_announced"})

    def test_then_only_the_newest_page_unless_there_is_a_gap(self):
        b = N.Board()
        b.take([post(50, "Аэропорт УФА" + ON, hours=5)], NOW)
        s = _Session({None: page(post(50, "Аэропорт УФА" + ON, hours=5), post(51, "Аэропорт ПЕНЗА" + ON, hours=1))})
        self.refresh(b, s)
        self.assertEqual(len(s.asked), 1)
        s = _Session({None: page(post(80, "", hours=0)), 80: page(post(70, "Аэропорт УФА" + OFF, hours=0), post(51, "Аэропорт ПЕНЗА" + ON, hours=1))})
        self.refresh(b, s)
        self.assertEqual(len(s.asked), 2)
        self.assertEqual(set(b.state(NOW)["restrictions"]), {"PEZ"})

    def test_a_failure_half_way_changes_nothing(self):
        b = N.Board()
        b.take([post(50, "Аэропорт УФА" + ON, hours=5)], NOW)
        s = _Session({None: page(post(80, "Аэропорт ПЕНЗА" + ON, hours=0)), 80: _Resp(status=500)})
        with self.assertRaises(F.ReadFailed):
            self.refresh(b, s)
        self.assertEqual((set(b.state(NOW)["restrictions"]), b.newest), ({"UFA"}, 50))

    def test_it_stops(self):
        class Endless(dict):
            def __missing__(self, k):
                return page(post((k or 100000) - 1, "", hours=1))
        s = _Session(Endless())
        self.refresh(N.Board(), s)
        self.assertEqual(len(s.asked), F.MAX_PAGES)

    def test_bad_answers(self):
        for got, after in ((_Resp(status=302), None), (_Resp(status=429, headers={"Retry-After": "120"}), 120.0),
                           (_Resp(status=429, headers={"Retry-After": "soon"}), None), (_Resp(body="<html>"), None),
                           (_Resp(body=page(post(1, "", hours=50)) + " " * F.MAX_BYTES), None)):
            with self.assertRaises(F.ReadFailed) as e:
                self.refresh(N.Board(), _Session({None: got}))
            self.assertEqual(e.exception.retry_after, after)

    def test_the_dialogs_verdict(self):
        ok = _Session({None: page(post(1, "", hours=1))})
        self.assertEqual(asyncio.run(F.check(ok, None, run)), "ok")
        self.assertEqual(asyncio.run(F.check(_Session({}, OSError()), None, run)), "cannot_connect")
        self.assertEqual(asyncio.run(F.check(_Session({}, OSError()), PROXY, run)), "proxy_failed")

    def test_proxy_addresses(self):
        self.assertEqual(F.parse_proxy(" http://user:se%3Acret@proxy.example:8080/ "), PROXY)
        self.assertEqual(F.parse_proxy("http://[2001:db8::1]:3128"), F.Proxy("http://[2001:db8::1]:3128", None, None))
        for text in ("", None, "proxy.example:8080", "https://proxy.example:8080", "socks5://proxy.example:1080", "http://proxy.example",
                     "http://proxy.example:port", "http://proxy.example:8080/path", "http://:8080", 5):
            self.assertIsNone(F.parse_proxy(text), text)


class Wiring(unittest.TestCase):
    def test_a_proxy_that_cannot_be_read_asks_nothing(self):
        code = source("ru_restrictions.py")
        self.assertIn("self._broken_proxy = bool(text) and self._proxy is None", code)
        self.assertLess(code.index("if self._broken_proxy:"), code.index("await refresh("))

    def test_permanent_names(self):
        code = source("ru_restrictions.py")
        self.assertIn('f"geo_location.airport_restriction_{code.lower()}"', code)
        self.assertIn('f"{entry.entry_id}_airport_restrictions"', code)
        c = load("const")
        self.assertEqual((c.CONF_KIND, c.KIND_RU_AIRPORTS, c.CONF_PROXY), ("kind", "ru_airports", "proxy"))


if __name__ == "__main__":
    unittest.main()
