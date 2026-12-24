"""AnimesUltra: a public JSON search and a GraphQL API give the player addresses."""
import re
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


def _anime(slug, fields):
    try:
        r = requests.post(f"{BASE}/v2/api/graphql", headers={"User-Agent": UA}, timeout=30,
                          json={"query": f"query($v:String){{anime(url:$v){{{fields}}}}}", "variables": {"v": slug}})
        anime = r.json()["data"]["anime"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        anime = None
    if not anime:
        raise SiteError(f"AnimesUltra did not answer for '{slug}'. Check the URL or try another site.")
    return anime


def choices(url):
    if "lang=" in url:
        return []
    return [(lang, f"{url}{'&' if '?' in url else '?'}lang={lang.lower()}") for lang in LANGUAGES]


def players_for(servers, lang):
    return [s["serverUrl"] for s in servers if s["serverType"].lower() == lang and s["serverUrl"]]


def load(url):
    parts = urlparse(url)
    slug = re.search(r"/watch/([\w-]+)", parts.path)
    if not slug:
        raise SiteError(f"Not an AnimesUltra watch URL: {url}")
    lang = "vf" if "lang=vf" in parts.query else "vostfr"
    wanted = re.search(r"\bep=(\d+)", parts.query)
    anime = _anime(slug[1], "title episodes{episodeNumber}")

    def sources(number):
        fields = f"episode(episodeNumber:{int(number)}){{servers{{serverType serverUrl}}}}"
        episode = _anime(slug[1], fields)["episode"] or {}
        found = players_for(episode.get("servers") or [], lang)
        if not found:
            raise SiteError(f"AnimesUltra has no {lang.upper()} video for episode {number}.")
        return found

    return Season(f"{anime['title']} {lang.upper()}", sorted(e["episodeNumber"] for e in anime["episodes"]),
                  sources, [int(wanted[1])] if wanted else [], referer=BASE + "/")
