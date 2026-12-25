"""AnimesUltra: a public JSON search and a GraphQL API give the player addresses."""
import re
from html import unescape
from urllib.parse import quote, urlparse

import requests

from . import UA, Season, SiteError, get

NAME = "AnimesUltra"
BASE = "https://ww.animesultra.space"
LANGUAGES = ("VF", "VOSTFR")


def match(url):
    return re.search(r"(^|\.)animesultra\.(space|org)$", urlparse(url).netloc) is not None


def search(query):
    found = get(f"{BASE}/api/search?q={quote(query)}").json().get("results") or []
    return [(r["title"].get("userPreferred") or r["title"].get("romaji") or r["url"], f"{BASE}/watch/{r['url']}")
            for r in found if r.get("url") and r.get("status") != "Upcoming"]


def parse_latest(html):
    """The two "Derniers épisodes" lists (VF and VOSTFR), most recent first."""
    found = re.findall(r'class="au-lang-link" aria-label="([^"]*)" href="/anime/([\w-]+)".*?dateTime="([^"]+)"', html, re.S)
    out = {}
    for title, slug, _ in sorted(found, key=lambda f: f[2], reverse=True):
        out.setdefault(slug, unescape(title).strip())
    return [(title, f"{BASE}/watch/{slug}") for slug, title in out.items()]


def latest():
    return parse_latest(get(BASE + "/").text)


def _anime(slug, fields):
    try:
        r = requests.post(f"{BASE}/v2/api/graphql", headers={"User-Agent": UA}, timeout=30,
                          json={"query": f"query($v:String){{anime(url:$v){{{fields}}}}}", "variables": {"v": slug}})
        anime = r.json()["data"]["anime"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        anime = None
    if not anime:
        raise SiteError(f"AnimesUltra ne répond pas pour « {slug} ». Vérifiez le lien ou essayez un autre site.")
    return anime


EPISODES = "episodes{episodeNumber servers{serverType serverUrl}}"  # one request says who has what


def numbers_in(episodes, lang):
    """A dub may stop early: only the episodes that have this language."""
    return sorted(e["episodeNumber"] for e in episodes if players_for(e.get("servers") or [], lang))


def choices(url):
    if "lang=" in url:
        return []
    slug = re.search(r"/watch/([\w-]+)", urlparse(url).path)
    found = list(LANGUAGES)
    if slug:
        episodes = _anime(slug[1], EPISODES)["episodes"]
        found = [lang for lang in LANGUAGES if numbers_in(episodes, lang.lower())] or found
    return [(lang, f"{url}{'&' if '?' in url else '?'}lang={lang.lower()}") for lang in found]


def players_for(servers, lang):
    return [s["serverUrl"] for s in servers if s["serverType"].lower() == lang and s["serverUrl"]]


def load(url):
    parts = urlparse(url)
    slug = re.search(r"/watch/([\w-]+)", parts.path)
    if not slug:
        raise SiteError(f"Lien AnimesUltra non reconnu : {url}")
    lang = "vf" if "lang=vf" in parts.query else "vostfr"
    wanted = re.search(r"\bep=(\d+)", parts.query)
    anime = _anime(slug[1], "title " + EPISODES)

    def sources(number):
        fields = f"episode(episodeNumber:{int(number)}){{servers{{serverType serverUrl}}}}"
        episode = _anime(slug[1], fields)["episode"] or {}
        found = players_for(episode.get("servers") or [], lang)
        if not found:
            raise SiteError(f"AnimesUltra n'a pas de vidéo {lang.upper()} pour l'épisode {number}.")
        return found

    return Season(f"{anime['title']} {lang.upper()}", numbers_in(anime["episodes"], lang),
                  sources, [int(wanted[1])] if wanted else [], referer=BASE + "/")
