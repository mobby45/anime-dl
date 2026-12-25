import json
import re
from html import unescape
from urllib.parse import quote, urlparse

from . import NotFound, Season, SiteError, get

NAME = "VoirAnime.cx"
UNTAGGED = "VOSTFR"  # its VF pages say so in the title
BASE = "https://voiranime.cx"


def match(url):
    return urlparse(url).netloc.removeprefix("www.") == "voiranime.cx"


def search(query):
    found = []
    for page in range(1, 6):  # 10 results a page, the main series is often not on the first
        try:
            html = get(f"{BASE}/page/{page}/?s={quote(query)}&post_type=wp-manga").text
        except NotFound:  # other errors must not shorten the list in silence
            if page == 1:
                raise
            break
        found += re.findall(rf'<h3[^>]*>\s*<a href="({BASE}/anime/[\w-]+/)">([^<]*)</a>', html)
        if f"/page/{page + 1}/" not in html:
            break
    return [(unescape(title).strip(), url) for url, title in found]


def latest():
    found = re.findall(rf'class="item-thumb[^"]*"[^>]*>\s*<a href="({BASE}/anime/[\w-]+/)" title="([^"]*)"',
                       get(BASE + "/").text)
    return [(unescape(title).strip(), url) for url, title in found]


def parse_episodes(html, slug):
    """{number: url}. The anime slug is stripped first: its own digits are a season, not an episode."""
    prefix = slug.removesuffix("-vf")
    out, others = {}, []
    for url, tail in re.findall(rf'href="({BASE}/anime/{slug}/([\w-]+)/)"', html):
        m = re.search(r"^(\d+)(?:-(\d))?(?:x\d+)*(?:-final)?-(?:vostfr|vf)$", tail.removeprefix(prefix + "-"))
        if not m:
            if tail != "feed":
                others.append(url)
            continue
        number = float(f"{m[1]}.{m[2]}") if m[2] else int(m[1])
        if out.setdefault(number, url) != url:
            raise SiteError(f"Deux pages pour l'épisode {number} de {slug} : je ne devine pas.")
    # episodes named unlike the series (meitantei-precure -> star-detective-precure-46-vostfr)
    if not out and len(set(others)) > 1:
        for url in dict.fromkeys(others):
            m = re.search(r"-(\d+)(?:-final)?-(?:vostfr|vf)/$", url)
            if m and out.setdefault(int(m[1]), url) != url:
                raise SiteError(f"Deux pages pour l'épisode {m[1]} de {slug} : je ne devine pas.")
    if not out and len(set(others)) == 1:  # a film: one page, no number
        out[1] = others[0]
    return out


def parse_players(html):
    m = re.search(r"thisChapterSources\s*=\s*(\{.*?\})\s*;", html, re.S)
    frames = json.loads(m[1]).values() if m else []
    return [s[1] for f in frames if (s := re.search(r'src="(https?://[^"]+)"', f))]


def choices(url):
    return []  # one page per season and language


def load(url):
    m = re.search(r"/anime/([\w-]+)(?:/([\w-]+))?", urlparse(url).path)
    if not m:
        raise SiteError(f"Lien VoirAnime.cx non reconnu : {url}")
    slug = m[1]
    episodes = parse_episodes(get(f"{BASE}/anime/{slug}/").text, slug)
    wanted = [n for n, u in episodes.items() if m[2] and u.rstrip("/").endswith("/" + m[2])]
    lang = "VF" if slug.endswith("-vf") else "VOSTFR"
    title = f"{slug.removesuffix('-vf').replace('-', ' ').title()} {lang}"
    return Season(title, sorted(episodes), lambda n: parse_players(get(episodes[n]).text),
                  wanted, referer=BASE + "/")
