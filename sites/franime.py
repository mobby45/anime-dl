import base64
import re
import string
import threading
import time
from functools import lru_cache
from urllib.parse import parse_qs, urlparse

import requests

from . import UA, Season, SiteError, get

NAME = "FRAnime"
API = "https://api.franime.fr/api"
HEADERS = {"User-Agent": "Mozilla/5.0", "Origin": "https://franime.fr", "Referer": "https://franime.fr/"}
LANGS = {"vo": "VOSTFR", "vf": "VF"}
_lock, _last = threading.Lock(), [0.0]


def match(url):
    return "franime." in urlparse(url).netloc


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


@lru_cache(maxsize=1)
def _catalogue():
    return get(f"{API}/animes", headers=HEADERS, timeout=90).json()


def _names(a):
    return [a.get("title"), a.get("titleO"), *(a.get("titles") or {}).values()]


def _url(a, **params):
    query = "&".join(f"{k}={v}" for k, v in {"anime_id": a["id"], **params}.items())
    return f"https://franime.fr/anime/{slugify(a.get('titleO') or a.get('title'))}?{query}"


def search(query):
    q = slugify(query)
    return [(a.get("title") or a.get("titleO"), _url(a)) for a in _catalogue()
            if q and any(q in slugify(n) for n in _names(a) if isinstance(n, str))]


def latest():
    """Airing anime, last updated first, straight from the catalogue."""
    airing = [a for a in _catalogue() if a.get("status") == "EN COURS" and not a.get("nsfw")
              and (a.get("title") or a.get("titleO"))]
    airing.sort(key=lambda a: max(a.get("updatedDate") or 0, a.get("updatedDateVF") or 0), reverse=True)
    return [(a.get("title") or a.get("titleO"), _url(a)) for a in airing]


def _anime(url):
    u = urlparse(url)
    anime_id = parse_qs(u.query).get("anime_id", [None])[0]
    slug = u.path.rstrip("/").rsplit("/", 1)[-1]
    for a in _catalogue():
        if (str(a["id"]) == anime_id if anime_id
                else slug in (slugify(n) for n in _names(a) if isinstance(n, str))):
            return a
    raise SiteError(f"FRAnime ne connaît pas cet anime : {url}")


def season_position(anime, number):
    """URLs carry the season number ("1", "1.1"); the API wants its position."""
    found = [re.findall(r"\d+(?:\.\d+)?", s["title"]) for s in anime["saisons"]]
    for pos, numbers in enumerate(found):
        if numbers and numbers[-1] == number:
            return pos
    if any(found) or not number.isdigit() or not 0 < int(number) <= len(found):
        return None
    return int(number) - 1  # no season title has a number: fall back to the position


def choices(url):
    q = parse_qs(urlparse(url).query)
    if ("s" in q or "pos" in q) and "lang" in q:
        return []
    anime = _anime(url)
    out = []
    wanted = season_position(anime, q["s"][0]) if "s" in q else None
    for pos, season in enumerate(anime["saisons"]):
        if "s" in q and pos != wanted:
            continue
        for lang, label in LANGS.items():
            if any(e["lang"][lang]["lecteurs"] for e in season["episodes"]):
                extra = {"pos": pos, "lang": lang}
                if "ep" in q:
                    extra["ep"] = q["ep"][0]
                out.append((f"{season['title']} [{label}]", _url(anime, **extra)))
    if not out:
        raise SiteError("FRAnime n'a aucun épisode pour cet anime ou cette saison.")
    return out


def decode_watch(watch_url):
    """The answer is a watch2 link; one query parameter is base64(hex(url XOR one byte))."""
    for values in parse_qs(urlparse(watch_url).query).values():
        try:
            raw = bytes.fromhex(base64.b64decode(values[0] + "=" * (-len(values[0]) % 4)).decode())
        except ValueError:
            continue
        for key in range(256):
            clear = bytes(b ^ key for b in raw)
            if clear.startswith(b"http") and all(chr(c) in string.printable for c in clear):
                return clear.decode()
    return None


def _call(url):
    """Paced: the API answers 429, then fake links, when hammered."""
    with _lock:
        for _ in range(5):
            time.sleep(max(0, _last[0] + 2 - time.time()))
            _last[0] = time.time()
            try:
                r = requests.get(url, headers=HEADERS, timeout=30)
            except requests.RequestException as e:
                raise SiteError(f"Erreur réseau FRAnime : {type(e).__name__}")
            if r.status_code != 429:
                return r
            wait = r.headers.get("Retry-After", "")
            time.sleep(min(int(wait) if wait.isdigit() else 10, 30) + 1)
    raise SiteError("FRAnime limite les requêtes. Attendez quelques minutes.")


def load(url):
    q = parse_qs(urlparse(url).query)
    anime = _anime(url)
    lang = q.get("lang", ["vo"])[0]
    pos = q.get("pos", [""])[0]
    pos = int(pos) if pos.isdigit() else season_position(anime, q.get("s", ["1"])[0])
    if lang not in LANGS or pos is None or not 0 <= pos < len(anime["saisons"]):
        raise SiteError(f"Saison ou langue incorrecte dans le lien : {url}")
    episodes = anime["saisons"][pos]["episodes"]
    numbers = [n for n, e in enumerate(episodes, 1) if e["lang"][lang]["lecteurs"]]

    @lru_cache(maxsize=None)  # the player menu and the download ask for the same episode
    def sources(number):
        out = []
        for i in range(len(episodes[number - 1]["lang"][lang]["lecteurs"])):
            r = _call(f"{API}/anime/{anime['id']}/{pos}/{number - 1}/{lang}/{i}")
            if r.status_code != 200:
                continue
            if not r.text.strip().startswith("https://franime.fr/watch2"):
                raise SiteError("FRAnime renvoie de faux liens (trop de requêtes). Attendez 15 minutes.")
            link = decode_watch(r.text.strip())
            if link:
                out.append(link)
        return out

    ep = q.get("ep", [""])[0]
    title = f"{anime.get('title') or anime.get('titleO')} {anime['saisons'][pos]['title']} {LANGS[lang]}"
    return Season(title, numbers, sources, [int(ep)] if ep.isdigit() else [],
                  referer="https://franime.fr/")
