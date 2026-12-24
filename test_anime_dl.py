"""Offline checks: python test_anime_dl.py"""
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
    assert "another source" in str(e)
else:
    raise AssertionError("Filemoon was not refused")

site, link = anime_dl.find_url("https://vidmoly.biz/embed-abc.html", [])
assert site is anime_dl.PlayerLink and site.load(link).title == "vidmoly embed-abc"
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
    assert said == ["E01 subtitles: en, fr", "E01 subtitles: en (no French)", "E01 subtitles: none"], said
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
# AniZone: only a 404 removes episodes from the count
from sites import NotFound, SiteError, anizone


def anizone_count(error):
    def fake(url, **kw):
        if url.endswith("/x"):
            return type("R", (), {"text": "100 Episodes"})
        if url.endswith("/100"):
            raise error("x")
        return None

    real, anizone.get = anizone.get, fake
    try:
        return anizone.load(anizone.BASE + "/anime/x").numbers[-1]
    except SiteError:
        return "error"
    finally:
        anizone.get = real


assert anizone_count(NotFound) == 99 and anizone_count(SiteError) == "error"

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

print("All checks passed.")
