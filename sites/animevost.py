import json
import re
from functools import lru_cache
from html import unescape
from urllib.parse import urlparse

from . import Season, SiteError, get

NAME = "AnimeVOST"
BASE = "https://animevost.fr"


def match(url):
    return urlparse(url).netloc.removeprefix("www.") == "animevost.fr"


@lru_cache(maxsize=1)
def _slugs():
    """No search page: the sitemap lists every anime."""
    return re.findall(rf"<loc>{BASE}/anime/([^</]+)</loc>", get(f"{BASE}/sitemap.xml").text)


def search(query):
    words = re.findall(r"[a-z0-9]+", query.lower())
    return [(re.sub(r" \d{5,}$", "", s.replace("-", " ").title()), f"{BASE}/anime/{s}")  # ids in some slugs
            for s in _slugs() if words and all(w in s for w in words)]


def latest():
    found = re.findall(r'href="(/anime/[\w-]+/saison-\d+/episode-(\d+))">.*?<img alt="([^"]*)"', get(BASE + "/").text, re.S)
    return [(f"{unescape(title)} - E{number}", BASE + path) for path, number, title in found]


def parse_episodes(html):
    """{number: {language: [player_url]}} from the data embedded in an episode page."""
    text = html.replace('\\"', '"')
    if len(set(re.findall(r'"season_id":(\d+)', text))) > 1:
        raise SiteError("La page AnimeVOST mélange plusieurs saisons : non pris en charge, pour éviter le mauvais épisode.")
    out = {}
    for number, streams in re.findall(r'"episode_number":(\d+),[^\[\]]*?"streams":(\[[^\[\]]*\])', text):
        for s in json.loads(streams):
            urls = out.setdefault(int(number), {}).setdefault(s["language"], [])
            if s["video_url"] not in urls:
                urls.append(s["video_url"])
    return out


def _season(slug, season):
    listed = re.findall(rf"/anime/{slug}/saison-{season}/episode-(\d+)", get(f"{BASE}/anime/{slug}").text)
    first = min(map(int, listed), default=1)
    return parse_episodes(get(f"{BASE}/anime/{slug}/saison-{season}/episode-{first}").text)


def _parts(url):
    m = re.search(r"/anime/([\w-]+)(?:/saison-(\d+))?(?:/episode-(\d+))?", urlparse(url).path)
    if not m:
        raise SiteError(f"Lien AnimeVOST non reconnu : {url}")
    return m[1], m[2], m[3]


def choices(url):
    if "lang=" in url:
        return []
    slug, season, episode = _parts(url)
    seasons = [season] if season else sorted(set(re.findall(
        rf"/anime/{slug}/saison-(\d+)", get(f"{BASE}/anime/{slug}").text)), key=int)
    out = []
    for s in seasons:
        langs = sorted({lang for e in _season(slug, s).values() for lang in e}, reverse=True)
        tail = f"/episode-{episode}" if episode else ""
        out += [(f"Saison {s} [{lang}]", f"{BASE}/anime/{slug}/saison-{s}{tail}?lang={lang}") for lang in langs]
    if not out:
        raise SiteError(f"Aucun épisode sur {url}.")
    return out


def load(url):
    slug, season, episode = _parts(url)
    lang = url.split("lang=")[-1]
    episodes = _season(slug, season)
    numbers = sorted(n for n, langs in episodes.items() if lang in langs)
    name = re.sub(r" \d{5,}$", "", slug.replace("-", " ").title())  # ids in some slugs
    title = f"{name} Saison {season} {lang}"
    return Season(title, numbers, lambda n: episodes[n][lang],
                  [int(episode)] if episode else [], referer=BASE + "/")
