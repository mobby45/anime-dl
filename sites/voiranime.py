import re
from html import unescape
from urllib.parse import quote, urlparse

from . import Season, SiteError, get

NAME = "VoirAnime"
BASE = "https://voiranime.rip"
LANGS = ("vostfr", "vf")


def match(url):
    return urlparse(url).netloc.removeprefix("www.") == "voiranime.rip"


def search(query):
    html = get(f"{BASE}/search?q={quote(query)}").text
    found = re.findall(r'<a href="(/[\w-]+/)" class="card-base">.*?alt="([^"]*)"', html, re.S)
    return [(unescape(title), BASE + path) for path, title in found]


def parse_latest(html):
    found = re.findall(r'<a href="(/[\w-]+/([\w-]+)/episode-(\d+)/(vostfr|vf)/)">.*?class="xcard-title">([^<]*)<', html, re.S)
    return [(f"{unescape(title).strip()} - {season.replace('saison-', 'S').replace('-', ' ')} E{number} {lang.upper()}", BASE + path)
            for path, season, number, lang, title in found]


def latest():
    return parse_latest(get(BASE + "/").text)


def _parts(url):
    return urlparse(url).path.strip("/").split("/")


def _episodes(slug, season):
    """{number: path of one language} listed on the season page."""
    html = get(f"{BASE}/{slug}/{season}/").text
    return {int(n): p for p, n in re.findall(rf"(/{slug}/{season}/episode-(\d+)/\w+/)", html)}


def parse_players(html):
    return list(dict.fromkeys(re.findall(r'<option value="(https://[^"]+)" data-player-type', html)))


def lang_numbers(html, slug, season, lang):
    return sorted({int(n) for n in re.findall(rf"/{slug}/{season}/episode-(\d+)/{lang}/", html)})


def choices(url):
    parts = _parts(url)
    slug = parts[0]
    if len(parts) >= 3 and parts[-1] in LANGS:  # season/language or episode URL
        return []
    seasons = [parts[1]] if len(parts) >= 2 else list(dict.fromkeys(
        re.findall(rf'href="/{slug}/([\w-]+)/"', get(f"{BASE}/{slug}/").text)))
    out = []
    for season in seasons:
        episodes = _episodes(slug, season)
        if not episodes:
            continue
        first = get(BASE + episodes[min(episodes)]).text
        for lang in LANGS:
            if f"/{slug}/{season}/episode-{min(episodes)}/{lang}/" in first:
                out.append((f"{season.replace('-', ' ').title()} [{lang.upper()}]",
                            f"{BASE}/{slug}/{season}/{lang}/"))
    if not out:
        raise SiteError(f"Aucun épisode sur {url}.")
    return out


def load(url):
    parts = _parts(url)
    slug, season, lang = parts[0], parts[1], parts[-1]
    wanted = re.search(r"episode-(\d+)", url)

    def sources(number):
        return parse_players(get(f"{BASE}/{slug}/{season}/episode-{number}/{lang}/").text)

    # The season page lists every episode, even those missing in this language:
    # the episode page of a language only links the ones that exist.
    listed = _episodes(slug, season)
    if not listed:
        raise SiteError(f"Aucun épisode sur {url}.")
    first = get(f"{BASE}/{slug}/{season}/episode-{min(listed)}/{lang}/").text
    numbers = lang_numbers(first, slug, season, lang)
    title = f"{slug.replace('-', ' ').title()} {season.replace('-', ' ').title()} {lang.upper()}"
    return Season(title, numbers, sources,
                  [int(wanted[1])] if wanted else [], referer=BASE + "/")
