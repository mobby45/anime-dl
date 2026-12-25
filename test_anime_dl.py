"""Offline checks: python test_anime_dl.py"""
import argparse
import base64
import json
import pathlib
import tempfile

import anime_dl
import players
import tvdb
from sites import est_challenge, load_sites
from sites.anime_sama import episode_labels, parse_players, parse_seasons
from sites.animevost import parse_episodes as vost_episodes
from sites.anizone import js_json
from sites.franime import decode_watch, season_position
from sites.french_anime import parse_episodes as fa_episodes
from sites.voiranime import lang_numbers, parse_players as voir_players
from sites.voiranime_cx import parse_episodes as cx_episodes, parse_players as cx_players

assert anime_dl.parse_episodes("1-3, 7", range(1, 10)) == [1, 2, 3, 7]
assert anime_dl.parse_episodes("all", [2, 3]) == [2, 3]
for bad in ("", "3-1", "x", "99"):
    try:
        anime_dl.parse_episodes(bad, [1, 2])
    except ValueError:
        pass
    else:
        raise AssertionError(bad)

assert anime_dl.safe_name('Re:Zero / "S1"?') == "ReZero  S1"
assert anime_dl.safe_name("CON") == "CON_"
assert anime_dl.order_sources(["https://one.com/x", "https://two.com/y"], "two")[0] == "https://two.com/y"

html = '/* panneauAnime("x", "y/vf") */ panneauAnime("nom", "url"); panneauAnime("Saison 1", "saison1/vostfr");'
assert parse_seasons(html) == [("Saison 1", "saison1")]
assert parse_players('var eps1 = ["lien:4", \'https://h.com/a\'];') == {"eps1": ["lien:4", "https://h.com/a"]}

real = "https://video.sibnet.ru/shell.php?videoid=1"
secret = base64.b64encode(bytes(b ^ 0x5A for b in real.encode()).hex().encode()).decode()
assert decode_watch(f"https://franime.fr/watch2/?a=zz&b={secret}") == real

assert players.unpack("eval(function(p,a,c,k,e,d){}('0 1',36,2,'hello|world'.split('|')))") == "hello world"

assert {s.NAME for s in load_sites()} >= {"Anime-Sama", "FRAnime", "VoirAnime"}
for site in load_sites():
    assert all(hasattr(site, f) for f in ("NAME", "match", "search", "choices", "load")), site
assert parse_players('var eps1 = ["", "https://h.com/b"];')["eps1"] == ["", "https://h.com/b"]
assert episode_labels("resetListe(); finirListe(1);", 3) == [1, 2, 3]
assert episode_labels("resetListe(); finirListe(1); /* creerListe(a,b) */ resetListe(); creerListe(144, 146);", 3) == [144, 145, 146]
assert episode_labels("resetListe(); creerListe(1,2); newSP(\"OVA\"); newSP(\"OVA\"); finirListe(3);", 6) == [1, 2, 2.1, 2.2, 3, 4]
assert anime_dl.parse_episodes("2.1", [1, 2, 2.1, 3]) == [2.1]
assert anime_dl.safe_name("x" * 200, " - E02").endswith(" - E02")
assert season_position({"saisons": [{"title": "Saison 1"}, {"title": "Saison 1.1"}]}, "2") is None
assert season_position({"saisons": [{"title": "Film"}]}, "1") == 0
show = {"saisons": [{"title": "Saison 1"}, {"title": "Saison 1.1"}, {"title": "Saison 2"}]}
assert season_position(show, "2") == 2 and season_position(show, "1.1") == 1
assert anime_dl.order_sources(["https://video.sibnet.ru/x", "https://one.com/y"], None) == ["https://one.com/y"]
assert voir_players('<option value="https://a.com/e/1" data-player-type="iframe">') == ["https://a.com/e/1"]
page_json = r'{\"episode_number\":2,\"title\":\"x\",\"streams\":[{\"language\":\"VOSTFR\",\"video_url\":\"https://h/1\"}]}'
assert vost_episodes(page_json) == {2: {"VOSTFR": ["https://h/1"]}}
plain = base64.b64encode(bytes(b ^ b"G7#kP!2qZxV9mRwL"[i % 16] for i, b in enumerate(b'{"videoUrl":"https://v/1"}'))).decode()
assert players.gupload_decode(f"var _cfg = _dp('1b~{plain}');") == "https://v/1"
assert lang_numbers('/a/saison-1/episode-2/vf/ /a/saison-1/episode-3/vostfr/', "a", "saison-1", "vf") == [2]
assert fa_episodes('<div class="eps">1!https://a.com/x,https://b.com/y,\r\n2!\r\n</div>') == {1: ["https://a.com/x", "https://b.com/y"]}
cx = "https://voiranime.cx/anime/a-2-vf/"
cx_page = f'href="{cx}a-2-10-vf/" href="{cx}a-2-12-5-vf/" href="{cx}feed/"'
assert sorted(cx_episodes(cx_page, "a-2-vf")) == [10, 12.5]
assert cx_players('x thisChapterSources = {"A":"<iframe src=\\"https:\\/\\/h.com\\/e\\">","B":"none"};') == ["https://h.com/e"]
assert anime_dl.order_sources(["https://mfw09.org/e/1", "https://ok.com/2"], None)[0] == "https://ok.com/2"
film = "https://voiranime.cx/anime/x-red-2/"
assert cx_episodes(f'href="{film}film-vostfr-x-red/" href="{film}feed/"', "x-red-2") == {1: film + "film-vostfr-x-red/"}
assert players.resolve("https://vk.com/video_ext.php?oid=-5&id=7&hd=3")[0] == "https://vk.com/video-5_7"

import sites.french_anime as fa

orig_pages = fa._pages
fa._pages = lambda: ["https://french-anime.com/films-vf-vostfr/1-naruto-french.html"]
try:
    assert fa.search("naruto")[0][0] == "Naruto French"
finally:
    fa._pages = orig_pages

try:
    anime_dl.fetch_one("https://mfw09.org/e/1", "", None, False, None)
except RuntimeError as e:
    assert "autre lecteur" in str(e)
else:
    raise AssertionError("Filemoon was not refused")

site, versions = anime_dl.find_url("https://vidmoly.biz/embed-abc.html", [])
assert site is anime_dl.PlayerLink and site.load(versions[0][2]).title == "vidmoly embed-abc"
assert js_json(r"{\u0022a\u0022:\u0022x\\\/y\u0022}") == {"a": "x/y"}
assert anime_dl.base_title("Konosuba Saison 2 (VF)") == "Konosuba"
assert anime_dl.retry_queries("kono subarashii sekai ni", ["Konosuba"]) == ["Konosuba", "kono subarashii", "kono"]
assert min(["Attaque des Titans Junior High", "L'Attaque des Titans"], key=lambda t: anime_dl.closeness("attaque des titans", t)) == "L'Attaque des Titans"
assert anime_dl.language(None, "One Piece French VF") == "VF" and anime_dl.language(None, "X VOSTFR") == "VOSTFR"
assert anime_dl.video_format(720).startswith("bv*[height<=?720]+ba") and anime_dl.video_format(None) == "bv*+ba[language=ja]/bv*+ba/b"

with tempfile.TemporaryDirectory() as tmp:
    full, empty = pathlib.Path(tmp, "full"), pathlib.Path(tmp, "empty")
    full.mkdir(), empty.mkdir(), (full / "E01.mp4").write_bytes(b"x")
    anime_dl.remove_if_empty(full), anime_dl.remove_if_empty(empty)
    assert full.exists() and not empty.exists()

assert tvdb.season_number("X Saison 2 (VF)") == 2 and tvdb.season_number("X") is None and tvdb.season_number("Sousou No Frieren 2 VOSTFR") == 2 and tvdb.season_number("Frieren (2026) VF") is None

orig_tvdb = (tvdb.login, tvdb.search, tvdb.episodes, anime_dl.Prompt.ask)
tvdb.login = lambda key: {}
tvdb.search = lambda auth, q: [("Show (2023)", "1", "Show: A")]
tvdb.episodes = lambda auth, i: {(1, 1): (1, "What?")}
answers = iter(["2", "1"])
anime_dl.Prompt.ask = lambda *a, **kw: next(answers)
try:
    fake = anime_dl.Season("Show Saison 1", [1, 2], lambda n: [])
    assert anime_dl.tvdb_names(fake, [1, 2], "k")[:3] == ("Show (2023) {tvdb-1}", 1, {1: (1, "Show A - S01E01 - What")})
finally:
    tvdb.login, tvdb.search, tvdb.episodes, anime_dl.Prompt.ask = orig_tvdb

eps = {(1, 1): (1, "a"), (2, 1): (2, "b"), (2, 2): (3, "c")}
assert tvdb.match_numbers([1, 2, 3], [1], 2, eps) == {1: (2, 1, "b")}  # an extra entry stays in the season
assert tvdb.match_numbers([1, 2, 3], [3], 1, eps) == {3: (2, 2, "c")}  # continuous numbering
assert tvdb.match_numbers([1, 2], [2], 2, eps) == {2: (2, 2, "c")}  # per-season numbering

said = []
orig_dl = (anime_dl.info, anime_dl.warn, anime_dl.get)
anime_dl.info = anime_dl.warn = said.append
anime_dl.get = lambda url, **kw: type("R", (), {"content": b"x"})
try:
    with tempfile.TemporaryDirectory() as tmp:
        for langs in (["en", "fr", "fr"], ["en"], []):
            subs = anime_dl.Season("t", [1], None, subtitles=lambda n, langs=langs: [(l, "u.ass") for l in langs])
            anime_dl.save_subtitles(subs, 1, pathlib.Path(tmp, "x"))
    assert said == ["E01 sous-titres : en, fr", "E01 sous-titres : en (pas de français)", "E01 sous-titres : aucun"], said
finally:
    anime_dl.info, anime_dl.warn, anime_dl.get = orig_dl

assert anime_dl.host_label("vidmoly").style == "green" and anime_dl.host_label("vk").style == "yellow"
assert anime_dl.host_label(players.host("https://Smoothpre.com/x")).style == "red"


class FakeResponse:
    def __init__(self, status_code, text, headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.ok = 200 <= status_code < 400


page = lambda status, text, **h: FakeResponse(status, text, h)

assert est_challenge(page(403, "<title>Just a moment...</title>"))
assert est_challenge(page(503, "", **{"cf-mitigated": "challenge"}))
assert not est_challenge(page(200, '{"title": "Just a moment"}'))
assert not est_challenge(page(403, "Forbidden")) and not est_challenge(page(200, "<p>page</p>"))

from sites import animesultra
servers = [{"serverType": "VF", "serverUrl": "a"}, {"serverType": "vostfr", "serverUrl": "b"}, {"serverType": "vf", "serverUrl": ""}]
assert animesultra.players_for(servers, "vf") == ["a"] and animesultra.players_for(servers, "vostfr") == ["b"]
assert animesultra.match("https://ww.animesultra.org/watch/x") and not animesultra.match("https://animesultra.example/watch/x")
import anilist
assert anilist.clean("X Saison 2 - S1 E12 VOSTFR") == "X season 2"
media = {"title": {"romaji": "Shingeki no Kyojin", "english": "Attack on Titan"}}
assert anilist.pick_english("Shingeki no Kyojin VF", media) == "Attack on Titan"
assert anilist.pick_english("Attack on Titan", media) is None and anilist.pick_english("Naruto", media) is None
# AniZone: the episode list comes from an episode page, the site's count is the fallback
from sites import NotFound, SiteError, anizone


def anizone_numbers(listing):
    def fake(url, **kw):
        if url.endswith("/x"):
            return type("R", (), {"text": "100 Episodes"})
        if listing is None:
            raise SiteError("timeout")
        return type("R", (), {"text": listing})

    real, anizone.get = anizone.get, fake
    try:
        return anizone.load(anizone.BASE + "/anime/x").numbers
    finally:
        anizone.get = real


assert anizone_numbers('href="https://anizone.to/anime/x/2" href="https://anizone.to/anime/x/1"') == [1, 2]
assert len(anizone_numbers(None)) == 100

# Anime-Sama: a network error must not hide a language
from sites import anime_sama


def seasons(error):
    def fake(url, *a, **kw):
        if "/vf/" in url:
            raise error("x")
        return type("R", (), {"text": 'var eps1 panneauAnime("Saison 1", "saison1/vostfr");'})

    real, anime_sama.get = anime_sama.get, fake
    try:
        return len(anime_sama.choices("https://anime-sama.tv/catalogue/x/"))
    except SiteError:
        return "error"
    finally:
        anime_sama.get = real


assert seasons(NotFound) == 1 and seasons(SiteError) == "error"

# FRAnime: a query with no Latin letter or digit must not match the whole catalogue
from sites import franime

real, franime._catalogue = franime._catalogue, lambda: [{"id": 1, "title": "Frieren"}]
assert franime.search("!!") == [] and len(franime.search("frie")) == 1
franime._catalogue = real

# TVDB: a remembered choice gives the same names without asking
import anime_dl
from sites import Season

real = anime_dl.tvdb.login, anime_dl.tvdb.episodes
anime_dl.tvdb.login = lambda key: {}
anime_dl.tvdb.episodes = lambda auth, sid: {(1, 1): (1, "Start")}
got = anime_dl.tvdb_names(Season("X", [1], None), [1], "k", ["X (2020)", "7", "X", 1])
assert got[0] == "X (2020) {tvdb-7}" and got[2][1] == (1, "X - S01E01 - Start")
anime_dl.tvdb.login, anime_dl.tvdb.episodes = real

# VidHide: stream given as a path on the player's host
import players

assert players.vidhide_stream('x={"a":"/stream/k/master.m3u8"}', "https://h.com/v/1") == "https://h.com/stream/k/master.m3u8"
assert players.vidhide_stream("<html>Loading</html>", "https://h.com/v/1") is None

# VoirAnime.cx: episode pages named differently from the series
from sites import voiranime_cx

links = "".join(f'href="{voiranime_cx.BASE}/anime/meitantei/star-{n}-vostfr/"' for n in (2, 1))
assert sorted(voiranime_cx.parse_episodes(links, "meitantei")) == [1, 2]

double = f'href="{voiranime_cx.BASE}/anime/naruto/naruto-214x215-vostfr/"'
assert list(voiranime_cx.parse_episodes(double * 1 + f'href="{voiranime_cx.BASE}/anime/naruto/naruto-216-vostfr/"', "naruto")) == [214, 216]

# menus accept words as well as numbers
rows = ["Saison 1 [VOSTFR]", "Saison 1 [VF]", "Saison 2 [VOSTFR]", "Saison 2 [VF]"]
assert anime_dl.matching(rows, "vf") == [1, 3] and anime_dl.matching(rows, "2 vf") == [3]
assert anime_dl.matching(rows, "xyz") == [] and anime_dl.matching(rows, "") == []

# season, then language; single answers are not asked
asked, real_pick = [], anime_dl.pick
anime_dl.pick = lambda question, labels, headers=None, **kw: asked.append(labels) or len(labels) - 1
found = [("1", "VOSTFR", "a", ""), ("1", "VF", "b", ""), ("2", "VF", "c", "")]
assert anime_dl.choose_version(found) == found[2] and asked == [["Saison 1", "Saison 2"]]
asked.clear()
assert anime_dl.choose_version(found[:1]) == found[0] and not asked
anime_dl.pick = real_pick
assert anime_dl.season_of("Youjo Senki 2 (VF)") == "2" and anime_dl.season_of("Youjo Senki II", "Saison 1 [VF]") == "2"
assert anime_dl.season_of("X", "Kai [VF]") == "Kai" and anime_dl.season_of("X - Film", "VF") == "film"
assert anime_dl.lang_of(None, "X", "Saison 1 [VOSTFR]") == "VOSTFR" and anime_dl.lang_of(None, "X") == "?"
assert anime_dl.seasons_text([(str(n),) for n in range(1, 7)]) == "1 à 6"

# 'b' goes back one question; earlier answers are played again without asking
anime_dl.HISTORY.clear()  # earlier tests answered questions
typed, shown = iter(["1", "b", "2", "3"]), []
real_ask = anime_dl.Prompt.ask
anime_dl.Prompt.ask = lambda p, **kw: shown.append(p) or next(typed)
got = None
while got is None:
    try:
        got = [anime_dl.ask("A"), anime_dl.ask("B")]
    except anime_dl.Back:
        anime_dl.go_back()
assert shown == ["A", "B", "A", "B"] and got == ["2", "3"]  # back from B asks A again
anime_dl.Prompt.ask = real_ask
anime_dl.HISTORY.clear()

# "No. 8" is part of the title; a refused answer is not a step for 'b'
assert anime_dl.series_name("Kaiju No. 8") == "Kaiju No. 8" and anime_dl.series_name("Kaiju No. 8 2") == "Kaiju No. 8"
assert tvdb.season_number("Kaiju No. 8 VOSTFR") is None and tvdb.season_number("Kaiju No 8") is None
typed = iter(["99", "1"])
anime_dl.Prompt.ask = lambda p, **kw: next(typed)
assert anime_dl.pick("?", ["a", "b"]) == 0 and anime_dl.HISTORY == ["1"]
anime_dl.HISTORY.clear()

assert anime_dl.series_name("Kizumonogatari Film 2") != anime_dl.series_name("Kizumonogatari Film 3")
assert anime_dl.series_name("Re:Zero Saison 2 Partie 2") == "Re:Zero Partie 2" and tvdb.season_number("X Part 2") is None
assert anime_dl.series_name(anime_dl.base_title("Kaiju No. 8 Saison 2")) == "Kaiju No. 8"

assert tvdb.season_number("X - S2 E5 VF") == 2 and tvdb.season_number("Title S2") is None


# a linked episode that is missing has no default; a first episode without video does not stop the rest
def sources(number):
    if number == 1:
        raise anime_dl.SiteError("no video")
    return ["https://vidmoly.net/a", "https://uqload.cx/b"]


class Fake:
    NAME = "Fake"


real = anime_dl.find_url, anime_dl.load_season, anime_dl.download_episode
anime_dl.find_url = lambda q, s: (Fake, [("1", "VF", "u", "Saison 1")])
anime_dl.load_season = lambda s, u: anime_dl.Season("T", [1, 2], sources, preselect=[9])
got, asked = [], []
anime_dl.download_episode = lambda season, n, *a: got.append(n) or True
typed = iter(["1-2", "1"])
anime_dl.Prompt.ask = lambda p, **kw: asked.append(kw) or next(typed)
with tempfile.TemporaryDirectory() as out:
    args = argparse.Namespace(query="x", latest=False, episodes=None, source=None, output=out, jobs=1, fast=True,
                              mp4=True, quality=720)
    assert anime_dl.session(args, {}, []) == 0 and sorted(got) == [1, 2] and "default" not in asked[0]
anime_dl.find_url, anime_dl.load_season, anime_dl.download_episode = real
anime_dl.Prompt.ask = real_ask
anime_dl.HISTORY.clear()

# a search typed again is run again, so a site that was down gets another chance
class Flaky:
    NAME, calls = "Flaky", 0

    @classmethod
    def search(cls, query):
        cls.calls += 1
        if cls.calls == 1:
            raise OSError("down")
        return [("Naruto", "u")]


assert anime_dl.search_all("naruto", (Flaky,)) == []
typed = iter(["2", "naruto"])
anime_dl.Prompt.ask = lambda p, **kw: next(typed)
assert anime_dl.main_menu({}) == "naruto" and len(anime_dl.search_all("naruto", (Flaky,))) == 1
anime_dl.Prompt.ask = real_ask
anime_dl.HISTORY.clear()

# every title of an anime counts, films stay apart
table = anime_dl.alias_table([{"id": 7, "title": "Youjo Senki", "titles": {"en": "Saga of Tanya the Evil"}},
                              {"id": 8, "title": "Sousou no Frieren", "titles": {"en": "Frieren: Beyond Journey's End"}}])
rows = [(1, "Youjo Senki", "a"), (2, "Saga of Tanya the Evil", "b"), (3, "Youjo Senki (2019) - Film", "c"),
        (4, "Frieren", "d"), (5, "Sousou no Frieren", "e")]
table.update(anime_dl.alias_table([{"id": 9, "title": "Saga of Tanya the Evil Movie"}]))
rows.insert(3, (6, "Saga of Tanya the Evil Movie", "f"))
got = anime_dl.same_anime(rows, {}, table)
assert [[u for _, _, u in g] for g in got] == [["a", "b"], ["c", "f"], ["d", "e"]]

# Anime-Sama lists other titles beside each search result
from sites import anime_sama

page = ('<a href="/catalogue/youjo-senki/" class="asn-search-result"><h3 class="x">Youjo Senki</h3>'
        '<p class="asn-search-result-subtitle">Saga of Tanya the Evil, Yojo Senki</p></a>')
assert anime_sama.parse_search(page)[0][0] == "Youjo Senki"
table = anime_dl.add_aliases({}, anime_sama.ALIASES)
rows = [(1, "Youjo Senki", "a"), (2, "Saga of Tanya the Evil", "b")]
assert len(anime_dl.same_anime(rows, {}, table)) == 1
anime_sama.ALIASES.clear()

# FRAnime new releases: airing only, last update first
from sites import franime

real, franime._catalogue = franime._catalogue, lambda: [
    {"id": 1, "title": "Old", "status": "EN COURS", "updatedDate": 1},
    {"id": 2, "title": "Done", "status": "TERMINÉ", "updatedDate": 9},
    {"id": 3, "title": "New", "status": "EN COURS", "updatedDate": 2, "updatedDateVF": 5}]
assert [t for t, _ in franime.latest()] == ["New", "Old"]
franime._catalogue = real

n = anime_dl.series_name
assert n("Sasaki to Pii-chan - S1 E12 VOSTFR") == n("Sasaki to Pii-chan - E12") == "Sasaki to Pii-chan"

# new releases of French-Anime and AnimesUltra
from sites import animesultra, french_anime

fa = ('<a class="mov-t nowrap" href="https://x/1-a.html">Show</a> <div><span class="block-sai">Saison 02 VOSTFR</span></div>')
assert french_anime.parse_latest(fa) == [("Show Saison 02 VOSTFR", "https://x/1-a.html")]
au = "".join(f'<a class="au-lang-link" aria-label="{n}" href="/anime/{s}"><time dateTime="{d}">' for n, s, d in
             (("Old", "old", "2026-01-01"), ("New", "new", "2026-02-01"), ("Old", "old", "2026-01-01")))
assert [t for t, _ in animesultra.parse_latest(au)] == ["New", "Old"]

assert anime_dl.series_name("The Ramparts of Ice  FRENCH") == "The Ramparts of Ice"
assert anime_dl.series_name("The French Connection") == "The French Connection"

assert anime_dl.base_title("Frieren Saison1 VOSTFR") == "Frieren"
dub = [{"episodeNumber": n, "servers": [{"serverType": t, "serverUrl": "u"} for t in kinds]}
       for n, kinds in ((1, ("VF", "VOSTFR")), (2, ("VOSTFR",)))]
assert animesultra.numbers_in(dub, "vf") == [1] and animesultra.numbers_in(dub, "vostfr") == [1, 2]

# FRAnime: one API request per player and episode, however often it is asked
class Reply:
    status_code, text = 200, "https://franime.fr/watch2?x=1"


real_catalogue, real_call, calls = franime._catalogue, franime._call, []
franime._catalogue = lambda: [{"id": 1, "title": "Show", "saisons": [
    {"title": "Saison 1", "episodes": [{"lang": {"vo": {"lecteurs": ["a", "b"]}, "vf": {"lecteurs": []}}}]}]}]
franime._call = lambda url: calls.append(url) or Reply()
season = franime.load("https://franime.fr/anime/show?anime_id=1&pos=0&lang=vo")
season.sources(1), season.sources(1)
assert len(calls) == 2
franime._catalogue, franime._call = real_catalogue, real_call

# FRAnime: un lecteur par index, arrêt à deux liens
class FrOk:
    status_code, text = 200, "https://video.sibnet.ru/shell.php?videoid=1"


class FrBad:
    status_code, text = 200, "https://franime.fr"


fr_calls, fr_real = [], (franime._catalogue, franime._call)


def fr_anime(lecteurs):
    return [{"id": 1, "title": "Show", "saisons": [
        {"title": "Saison 1", "episodes": [{"lang": {"vf": {"lecteurs": list(lecteurs)}}}]}]}]


def fr_season(lecteurs, replies):
    franime._catalogue = lambda: fr_anime(lecteurs)
    franime._call = lambda url: fr_calls.append(url) or next(replies)
    return franime.load("https://franime.fr/anime/show?anime_id=1&pos=0&lang=vf")


assert len(fr_season(["s"] * 9, iter(FrOk() for _ in range(9))).sources(1)) == 9
assert len(fr_calls) == 9

fr_calls.clear()
season = fr_season(["a", "b", "c"], iter(FrBad() for _ in range(3)))
try:
    season.sources(1)
except SiteError as error:
    assert "sans lien" in str(error) and "3 × franime.fr" in str(error), error
else:
    raise AssertionError("corps dégradés acceptés")

# un lien franime.fr collé garde sa saison, sa langue et son épisode
franime._catalogue = lambda: fr_anime(["a"])
pasted = "https://franime.fr/anime/show?anime_id=1&s=1&ep=1&lang=vf"
assert franime.choices(pasted) == []
assert franime.load(pasted).preselect == [1] and franime.load(pasted).title == "Show Saison 1 VF"
assert franime.choices("https://franime.fr/anime/show?anime_id=1")[0][0] == "Saison 1 [VF]"

# une URL nue se passe de décodage
fr_calls.clear()
franime._catalogue = lambda: fr_anime(["u"])
franime._call = lambda url: fr_calls.append(url) or type(
    "R", (), {"status_code": 200, "text": "https://uqload.cx/x"})
assert franime.load("https://franime.fr/anime/show?anime_id=1&pos=0&lang=vf").sources(1) == ["https://uqload.cx/x"]

# un corps indécodable n'empêche pas le suivant ; un 404 non plus
fr_secret = base64.b64encode(bytes(b ^ 7 for b in b"https://filemoon.sx/e/z").hex().encode()).decode()
fr_calls.clear()
franime._catalogue = lambda: fr_anime(["a", "b"])
franime._call = lambda url: fr_calls.append(url) or type("R", (), {
    "status_code": 200,
    "text": "pas une url" if len(fr_calls) == 1 else f"https://franime.fr/watch2/?b={fr_secret}"})
assert franime.load("https://franime.fr/anime/show?anime_id=1&pos=0&lang=vf").sources(1) == ["https://filemoon.sx/e/z"]
assert len(fr_calls) == 2

fr_calls.clear()
franime._call = lambda url: fr_calls.append(url) or type("R", (), {
    "status_code": 404 if len(fr_calls) == 1 else 200, "text": "https://uqload.cx/y"})
assert franime.load("https://franime.fr/anime/show?anime_id=1&pos=0&lang=vf").sources(1) == ["https://uqload.cx/y"]

# sibnet passe derrière, même arrivé en premier
fr_calls.clear()
franime._catalogue = lambda: fr_anime(["s", "u"])
franime._call = lambda url: fr_calls.append(url) or type("R", (), {
    "status_code": 200,
    "text": "https://video.sibnet.ru/x" if len(fr_calls) == 1 else "https://uqload.cx/z"})
assert franime.load("https://franime.fr/anime/show?anime_id=1&pos=0&lang=vf").sources(1) == [
    "https://uqload.cx/z", "https://video.sibnet.ru/x"]

# le même épisode n'est demandé qu'une fois
fr_calls.clear()
season = fr_season(["a", "b"], iter([FrOk(), FrOk()]))
season.sources(1), season.sources(1)
assert len(fr_calls) == 2

# décodage tolérant et repli de saison
assert decode_watch("https://franime.fr/watch2/?x=%%%") is None
assert decode_watch("https://franime.fr/watch2/?x=" + base64.b64encode(b"zzzz").decode()) is None
assert season_position({"saisons": [{"title": "Saison 1"}, {"title": "Saison 2"}]}, "1") == 0
assert season_position({"saisons": [{"title": "Saison 1"}, {"title": "Saison 2"}]}, "3") is None

franime._catalogue, franime._call = fr_real
fr_calls.clear()

# Vostfree: player ids become addresses, unknown players are skipped
from sites import vostfree

page = ('<option value="buttons_1">Episode 012</option><div id="buttons_1" class="button_box">'
        '<div id="player_1" class="new_player_sibnet">Sibnet</div><div id="player_2" class="new_player_kaztube">K</div>'
        '<div id="player_3" class="new_player_ok">OK</div></div>'
        '<div id="content_player_1" class="player_box">11</div><div id="content_player_2" class="player_box">22</div>'
        '<div id="content_player_3" class="player_box">33</div>')
assert vostfree.parse_episodes(page) == {12: ["https://video.sibnet.ru/shell.php?videoid=11",
                                             "https://www.ok.ru/videoembed/33"]}
assert vostfree.parse_results('<div class="search-result"><div class="title"><a href="https://x/1.html">A &amp; B</a>') == [("A & B", "https://x/1.html")]

block = ('<div class="new-episode"> <span></span><div class="title"><a href="https://x/2.html">Show FRENCH</a></div>'
         '</div> <div class="episode">09</div>')
assert vostfree.parse_latest(block * 2) == [("Show VF - E9", "https://x/2.html")]

print("All checks passed.")
