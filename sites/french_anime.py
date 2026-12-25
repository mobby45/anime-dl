import re
from functools import lru_cache
from html import unescape
from urllib.parse import urlparse

from . import Season, SiteError, get

NAME = "French-Anime"
BASE = "https://french-anime.com"  # redirects to the current subdomain


def match(url):
    return urlparse(url).netloc.endswith("french-anime.com")


@lru_cache(maxsize=1)
def _pages():
    """The search page refuses scripts, so match titles against the sitemap."""
    return re.findall(r"<loc>([^<]+/\d+-[\w-]+\.html)</loc>", get(f"{BASE}/sitemap.xml").text)


def search(query):
    words = re.findall(r"[a-z0-9]+", query.lower())
    out = []
    for url in _pages():
        section, slug = url.rsplit("/", 2)[-2:]
        name = slug.split("-", 1)[1].removesuffix(".html")
        if words and all(w in name for w in words):
            lang = {"animes-vf": "VF", "animes-vostfr": "VOSTFR"}.get(section, "")  # films mix both
            out.append((f"{name.replace('-', ' ').title()} {lang}".strip(), url))
    return out


def parse_latest(html):
    found = re.findall(r'<a class="mov-t[^"]*" href="([^"]+)">([^<]*)</a>(?:(?!class="mov-t).)*?class="block-sai">([^<]*)<',
                       html, re.S)
    return [(f"{unescape(title).strip()} {' '.join(unescape(season).split())}", url) for url, title, season in found]


def latest():
    return parse_latest(get(f"{BASE}/lastnews/").text)


def parse_episodes(html):
    """{number: [player_url]} from the 'N!url,url' lines."""
    block = re.search(r'class="eps"[^>]*>(.*?)</div>', html, re.S)
    out = {}
    for number, urls in re.findall(r"(\d+)!([^\r\n<]*)", block[1] if block else ""):
        links = [u.strip() for u in urls.split(",") if u.strip().startswith("http")]
        if links:
            out[int(number)] = links
    return out


def choices(url):
    return []  # one page per season and language


def load(url):
    html = get(url).text
    episodes = parse_episodes(html)
    if not episodes:
        raise SiteError(f"Aucun épisode sur cette page : {url}")
    name = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    version = re.search(r'Version:</div>\s*<div class="mov-desc"><span>([^<]*)', html)
    lang = {"FRENCH": "VF"}.get(version[1].strip(), version[1].strip()) if version else ""
    year = re.search(r'Date de sortie:</div>\s*<div class="mov-desc">(?:<span>)?\s*(\d{4})', html)
    lang = f"({year[1]}) {lang}" if year else lang  # sequels share the same name here
    title = f"{unescape(re.sub('<[^>]+>', '', name[1])).strip() if name else 'French-Anime'} {lang}".strip()
    return Season(title, sorted(episodes), lambda n: episodes[n], referer=BASE + "/")
