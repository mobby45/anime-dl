import os
import re
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import urljoin, urlparse

import requests

from . import UA, NotFound, Season, SiteError, get

NAME = "Anime-Sama"
# The site moves often: override with the ANIME_SAMA_DOMAIN environment variable.
DOMAIN = os.environ.get("ANIME_SAMA_DOMAIN", "anime-sama.tv")


def match(url):
    return "anime-sama." in urlparse(url).netloc


def _fix(url):
    """Old bookmarks point to old domains; keep only the path."""
    return f"https://{DOMAIN}{urlparse(url).path.rstrip('/')}/"


ALIASES = {}  # title -> other titles, as listed beside each search result


def parse_search(html):
    """[(title, url)]; remembers the other titles of each."""
    out = []
    for href, body in re.findall(r'<a href="([^"]+)" class="asn-search-result">(.*?)</a>', html, re.S):
        title = re.search(r"<h3[^>]*>(.*?)</h3>", body, re.S)
        if not title:
            continue
        name = unescape(re.sub(r"<[^>]+>", "", title[1])).strip()
        others = re.search(r'class="asn-search-result-subtitle">(.*?)</p>', body, re.S)
        if others:
            ALIASES[name] = [x.strip() for x in unescape(others[1]).split(",") if x.strip()]
        out.append((name, urljoin(f"https://{DOMAIN}/", href)))
    return out


def search(query):
    try:
        r = requests.post(f"https://{DOMAIN}/template-php/defaut/fetch.php",
                          data={"query": query}, headers={"User-Agent": UA}, timeout=20)
        r.raise_for_status()
    except requests.RequestException as e:
        raise SiteError(f"Recherche Anime-Sama impossible ({type(e).__name__}). L'adresse du site a peut-être changé.")
    return parse_search(r.text)


def parse_latest(html):
    block = html.partition('id="containerAjoutsAnimes"')[2].partition('id="containerAjoutsScans"')[0]
    found = re.findall(r'data-nom="([^"]*)".*?class="as-carte-lien" href="([^"]+)"', block, re.S)
    return [(f"{unescape(name)} {url.rstrip('/').rsplit('/', 1)[-1].upper()}", urljoin(f"https://{DOMAIN}/", url))
            for name, url in found if url.rstrip("/").endswith(("vf", "vostfr"))]


def latest():
    return parse_latest(get(f"https://{DOMAIN}/").text)


def parse_seasons(html):
    """[(name, 'saison1'), ...] from the catalogue page."""
    html = re.sub(r"/\*.*?\*/", "", html, flags=re.S)  # the template example is commented out
    out = []
    for name, path in re.findall(r'panneauAnime\("([^"]*)",\s*"([^"]*)"\)', html):
        if name != "nom" and path != "url":
            out.append((name, path.strip("/").rsplit("/", 1)[0]))
    return out


def choices(url):
    url = _fix(url)
    parts = urlparse(url).path.strip("/").split("/")
    if len(parts) >= 4:  # catalogue/<anime>/<season>/<language>
        return []
    base = f"https://{DOMAIN}/{'/'.join(parts[:2])}/"
    seasons = [(parts[2], parts[2])] if len(parts) == 3 else parse_seasons(get(base).text)
    if not seasons:
        raise SiteError(f"Aucune saison sur {base} (scans seulement, ou mauvais lien ?).")

    def probe(item):
        name, path, lang = item
        u = f"{base}{path}/{lang}/"
        try:
            return (f"{name} [{lang.upper()}]", u) if "var eps" in get(u).text else None
        except NotFound:  # a network error must not hide a season or language
            return None

    wanted = [(n, p, lang) for n, p in seasons for lang in ("vostfr", "vf")]
    with ThreadPoolExecutor(8) as pool:
        out = [c for c in pool.map(probe, wanted) if c]
    if not out:
        raise SiteError(f"Aucun épisode trouvé sous {base}.")
    return out


def parse_players(html):
    """{'eps1': ['lien:12' or 'https://...', ...], ...}"""
    return {name: re.findall(r'["\']([^"\']*)["\']', body)  # keep blanks: position = episode
            for name, body in re.findall(r"var (eps\d+)\s*=\s*\[(.*?)\];", html, re.S)}


def episode_labels(html, count):
    """The numbers the site shows, e.g. a season starting at 144 or with specials."""
    html = re.sub(r"/\*.*?\*/|^\s*//[^\n]*", "", html, flags=re.S | re.M)
    labels, extra = [], 0
    for name, args in re.findall(r"\b(resetListe|creerListe|finirListe|newSPF?)\(([^()]*)\)", html):
        values = [a.strip().strip("'\"") for a in args.split(",")]
        if name == "resetListe":
            labels, extra = [], 0
        elif name == "creerListe" and all(v.isdigit() for v in values[:2]):
            labels += range(int(values[0]), int(values[1]) + 1)
        elif name == "finirListe" and values[0].isdigit():
            start = int(values[0])
            labels += range(start, count - extra + 1)  # same loop as the site's script
        elif name.startswith("newSP") and values[0]:
            extra += 1
            # named specials get a half number so they stay selectable
            special = int(values[0]) if values[0].isdigit() else None
            if special is None or special in labels:  # named specials: a free decimal after the last one
                special = round((labels[-1] if labels else 0) + 0.1, 1)
                while special in labels:
                    special = round(special + 0.1, 1)
            labels.append(special)
    labels = labels[:count]
    while len(labels) < count:
        labels.append(int(labels[-1]) + 1 if labels else 1)
    return labels if len(set(labels)) == count else list(range(1, count + 1))


def load(url):
    url = _fix(url)
    parts = urlparse(url).path.strip("/").split("/")
    session = requests.Session()

    def page():
        html = get(url, session).text
        players = parse_players(html)
        # Older pages keep the lists in a separate file.
        if not players and "episodes.js" in html:
            players = parse_players(get(url + "episodes.js", session).text)
        token = re.search(r'epsJeton\s*=\s*"([^"]+)"', html)
        return players, token.group(1) if token else "", html

    state = list(page())
    count = max((len(v) for v in state[0].values()), default=0)
    if not count:
        raise SiteError(f"Aucun épisode sur {url}.")

    def resolve(ref):
        if not ref.startswith("lien:"):
            return ref if ref.startswith("http") else None
        for attempt in (1, 2):
            try:
                r = session.get(f"https://{DOMAIN}/api/lien.php", params={"j": state[1], "l": ref[5:]},
                                headers={"User-Agent": UA, "Referer": url}, timeout=20)
                link = r.json().get("u")
            except (requests.RequestException, ValueError):
                link = None
            if link:
                return link
            if attempt == 1:  # token expired: reload the page
                state[:] = page()
        return None

    labels = episode_labels(state[2], count)

    def sources(label):
        number = labels.index(label) + 1
        out = []
        for key in sorted(state[0], key=lambda k: int(k[3:])):
            refs = state[0].get(key, [])
            if number <= len(refs):
                link = resolve(refs[number - 1])
                if link:
                    out.append(link)
        return out

    title = " ".join(p.replace("-", " ").title() for p in parts[1:3]) + f" {parts[3].upper()}"
    return Season(title, labels, sources, referer=f"https://{DOMAIN}/")
