import json
import re
from html import unescape
from urllib.parse import quote, urlparse

from . import NotFound, Season, SiteError, get

NAME = "AniZone"
GROUP = "original audio + subtitles"  # other sites are French (VF/VOSTFR)
BASE = "https://anizone.to"


def match(url):
    return urlparse(url).netloc.removeprefix("www.") == "anizone.to"


def js_json(text):
    """The argument of JSON.parse('...'): \\uXXXX escapes, then plain JSON."""
    decoded = re.sub(r"\\u([0-9a-fA-F]{4})|\\(.)", lambda m: chr(int(m[1], 16)) if m[1] else m[2], text)
    return json.loads(decoded)


def _blocks(html, start):
    return [js_json(m) for m in re.findall(start + r"JSON\.parse\('(.*?)'\)", html, re.S)]


def search(query):
    html = unescape(get(f"{BASE}/anime?search={quote(query)}").text)
    lists = _blocks(html, r"items: ")
    return [(a["main_title"], f"{BASE}/anime/{a['slug']}") for a in (lists[0] if lists else [])]


def latest():
    lists = _blocks(unescape(get(BASE + "/").text), r"latestEpisodes: ")
    return [(f"{e['anime']['main_title']} - E{e['slug']}", e["url"]) for e in (lists[0] if lists else [])]


def choices(url):
    return []


def _player(slug, number):
    found = _blocks(unescape(get(f"{BASE}/anime/{slug}/{number}").text), r"vidstackPlayer\(")
    if not found:
        raise SiteError(f"AniZone: no video for episode {number}.")
    return found[0]


def load(url):
    m = re.search(r"/anime/(\w+)(?:/(\d+))?", urlparse(url).path)
    if not m:
        raise SiteError(f"Not an AniZone anime URL: {url}")
    slug = m[1]
    html = get(f"{BASE}/anime/{slug}").text
    count = re.search(r"(\d+)\s*Episodes", html)
    if not count:
        raise SiteError("AniZone: episode count not found, the site may have changed.")
    last = int(count[1])
    for _ in range(20):  # the count includes entries that have no page (One Piece: 1184 for 1180)
        try:
            get(f"{BASE}/anime/{slug}/{last}")
            break
        except NotFound:  # a network error must not hide episodes
            last -= 1
    title = re.search(r"<title>(.*?)(?: — AniZone)?</title>", html, re.S)
    cache = {}

    def player(n):
        if n not in cache:
            cache[n] = _player(slug, n)
        return cache[n]

    def subtitles(n):
        return [(s["language"], s["file"]) for s in player(n).get("subtitles", [])
                if s["language"].split("-")[0] in ("fr", "en")]

    return Season(unescape(title[1]).strip() if title else slug, list(range(1, last + 1)),
                  lambda n: [player(n)["src"]], [int(m[2])] if m[2] else [], referer=BASE + "/",
                  subtitles=subtitles)
