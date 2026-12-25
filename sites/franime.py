"""FRAnime — https://franime.fr

Le site expose un catalogue JSON et un endpoint « lecteur » qui répond en
text/plain : une URL d'iframe `watch2` encodée, une URL nue, ou
`https://franime.fr` seul quand rien n'est disponible. Le module traduit ces
formes en URLs exploitables par yt-dlp, sans validation stricte — le front-end
du site ne fait pas mieux.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import time
import unicodedata
from collections import Counter
from functools import lru_cache
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

import requests

from . import UA, Season, SiteError

NAME = "FRAnime"
BASE = "https://franime.fr"
API = "https://api.franime.fr/api"
REFERER = "https://franime.fr/"
HEADERS = {
    "User-Agent": UA,
    "Origin": BASE,
    "Referer": REFERER,
}

MIN_INTERVAL = 2.0
MAX_RETRY_AFTER = 30.0
RETRIES = 5
EN_COURS = "EN COURS"

_LANGS = ("vf", "vo")
_LABELS = {"vf": "VF", "vo": "VOSTFR"}
_HEX = set("0123456789abcdefABCDEF")
_MATCHABLE = re.compile(r"[a-z0-9]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")

_LOCK = threading.Lock()
_LAST = 0.0


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def _wait():
    """Verrou global + horodatage : au moins MIN_INTERVAL entre deux appels."""
    global _LAST
    with _LOCK:
        delta = _LAST + MIN_INTERVAL - time.monotonic()
        if delta > 0:
            time.sleep(delta)
        _LAST = time.monotonic()


def _retry_after(response):
    raw = (getattr(response, "headers", None) or {}).get("Retry-After", "")
    try:
        delay = float(str(raw).strip())
    except (TypeError, ValueError):
        delay = 5.0
    return min(max(delay, 1.0), MAX_RETRY_AFTER)


def _call(path):
    """GET avec plafond de tentatives sur 429. Rend la réponse telle quelle."""
    url = path if path.startswith("http") else API + path
    cause = "réponse illisible"
    for attempt in range(1, RETRIES + 1):
        _wait()
        try:
            response = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException as exc:
            cause = f"réseau : {exc.__class__.__name__}"
            if attempt == RETRIES:
                raise SiteError(f"FRAnime injoignable ({cause})") from exc
            continue
        if response.status_code == 429:
            cause = "HTTP 429"
            if attempt == RETRIES:
                raise SiteError("FRAnime limite les requêtes (429, 5 tentatives)")
            time.sleep(_retry_after(response))
            continue
        return response
    raise SiteError(f"FRAnime injoignable ({cause})")


@lru_cache(maxsize=1)
def _catalogue():
    response = _call("/animes")
    if response.status_code != 200:
        raise SiteError(
            f"FRAnime : catalogue indisponible (HTTP {response.status_code})"
        )
    try:
        data = json.loads(response.text or "[]")
    except ValueError as exc:
        raise SiteError("FRAnime : catalogue illisible") from exc
    if not isinstance(data, list):
        raise SiteError("FRAnime : catalogue inattendu")
    return data


# --------------------------------------------------------------------------
# Identité du site
# --------------------------------------------------------------------------

def match(url):
    if not url:
        return False
    parsed = urlparse(url if "//" in url else "//" + url)
    host = (parsed.hostname or "").lower()
    return host == "franime.fr" or host.endswith(".franime.fr")


def _host(url):
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _fold(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", _fold(text)).strip("-") or "anime"


def _url(anime):
    slug = _slug(anime.get("title") or anime.get("titleO") or "")
    query = urlencode(
        {"anime_id": anime.get("id", ""), "title": anime.get("title") or ""}
    )
    return f"{BASE}/anime/{slug}?{query}"


def _with(url, **params):
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    query.update({key: [str(value)] for key, value in params.items()})
    return parsed._replace(query=urlencode(query, doseq=True)).geturl()


def _anime(url):
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    ident = (query.get("anime_id") or [""])[0].strip()
    catalogue = _catalogue()
    if ident:
        for anime in catalogue:
            if str(anime.get("id", "")).strip() == ident:
                return anime
        raise SiteError(f"FRAnime : aucun anime pour anime_id={ident}")
    slug = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    if slug:
        for anime in catalogue:
            if slug in (_slug(anime.get("title")), _slug(anime.get("titleO"))):
                return anime
    raise SiteError("FRAnime : URL sans anime_id ni slug reconnaissable")


# --------------------------------------------------------------------------
# Décodage des lecteurs
# --------------------------------------------------------------------------

def decode_watch(body):
    """Décode un corps `watch2` en URL de lecteur, ou None."""
    for _, value in parse_qsl(urlparse((body or "").strip()).query):
        value = value.replace(" ", "+")
        try:
            raw = base64.b64decode(value + "=" * (-len(value) % 4), validate=False)
        except (binascii.Error, ValueError):
            continue
        hexed = raw.decode("ascii", "ignore").strip()
        if not hexed or len(hexed) % 2 or not set(hexed) <= _HEX:
            continue
        blob = bytes.fromhex(hexed)
        for key in range(256):
            text = bytes(octet ^ key for octet in blob).decode("latin-1")
            if text.startswith("http") and text.isprintable():
                return text
    return None


def _link(body):
    """URL exploitable tirée d'un corps, ou None. Tolérant, jamais bloquant."""
    text = (body or "").strip()
    if not text:
        return None
    if text.startswith("http") and "franime.fr" not in _host(text):
        return text
    decoded = decode_watch(text)
    if decoded:
        return decoded
    # Un watch2 non décodable reste une iframe utilisable ; `franime.fr` seul, non.
    return text if "watch2" in text and text.startswith("http") else None


def _lecteurs(episode, lang):
    entry = (episode.get("lang") or {}).get(lang) or {}
    return [str(name) for name in (entry.get("lecteurs") or []) if name]


def _saison_lecteurs(saison, lang=None):
    langs = (lang,) if lang else _LANGS
    return sum(
        len(_lecteurs(episode, code))
        for episode in saison.get("episodes") or []
        for code in langs
    )


def _collect(anime, pos_saison, index_episode, lang):
    saison = (anime.get("saisons") or [])[pos_saison]
    episode = (saison.get("episodes") or [])[index_episode]
    noms = _lecteurs(episode, lang)
    ident = anime.get("id")

    links = []
    observed = Counter()
    for index_lecteur, nom in enumerate(noms):
        path = f"/anime/{ident}/{pos_saison}/{index_episode}/{lang}/{index_lecteur}"
        response = _call(path)
        if response.status_code != 200:
            observed[f"{nom} (HTTP {response.status_code})"] += 1
            continue
        link = _link(response.text)
        if not link:
            observed["franime.fr"] += 1
            continue
        links.append(link)
        if len(links) >= 2 and any("sibnet" not in _host(u) for u in links):
            break

    links.sort(key=lambda u: "sibnet" in _host(u))

    if not links:
        detail = ", ".join(
            f"{count} × {host}" for host, count in observed.items()
        ) or "aucune réponse"
        raise SiteError(f"FRAnime répond sans lien ({detail})")
    return links


# --------------------------------------------------------------------------
# Saisons
# --------------------------------------------------------------------------

def _nombre(value):
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def _season_number(saison):
    title = saison.get("title") if isinstance(saison, dict) else saison
    found = _NUMBER.search(str(title or ""))
    return float(found.group(0).replace(",", ".")) if found else None


def season_position(anime, valeur):
    """Position de la saison demandée, ou None.

    Les titres numérotés font foi (`Saison 2`, `1.1`). Sans aucun titre
    numéroté, la valeur est lue comme une position à partir de 1.
    """
    saisons = (anime or {}).get("saisons") or []
    texte = str(valeur if valeur is not None else "").strip()
    if not saisons or not texte:
        return None
    wanted = _nombre(texte)
    numbers = [_season_number(saison) for saison in saisons]
    if wanted is not None and any(number is not None for number in numbers):
        for pos, number in enumerate(numbers):
            if number is not None and abs(number - wanted) < 1e-9:
                return pos
        return None
    position = _nombre(texte)
    if position is None:
        return None
    pos = int(position) - 1
    return pos if 0 <= pos < len(saisons) else None


def _int(values, default):
    if not values:
        return default
    try:
        return int(str(values[0]).strip())
    except (TypeError, ValueError):
        return default


def _position(query, anime):
    saisons = anime.get("saisons") or []
    if query.get("pos"):
        pos = _int(query.get("pos"), 0)
        return pos if 0 <= pos < len(saisons) else None
    wanted = query.get("s") or query.get("saison")  # "s" is what franime.fr links carry
    if wanted:
        return season_position(anime, wanted[0])
    return 0 if saisons else None


# --------------------------------------------------------------------------
# Contrat du module
# --------------------------------------------------------------------------

def search(query):
    tokens = [t for t in _fold(query).split() if _MATCHABLE.search(t)]
    if not tokens:
        return []
    results = []
    for anime in _catalogue():
        haystack = _fold(
            " ".join(
                filter(
                    None,
                    [
                        anime.get("title"),
                        anime.get("titleO"),
                        *(anime.get("titles") or {}).values(),
                    ],
                )
            )
        )
        if all(token in haystack for token in tokens):
            results.append(
                (anime.get("title") or anime.get("titleO") or "?", _url(anime))
            )
    return results


def _stamp(anime):
    values = []
    for key in ("updatedDate", "updatedDateVF"):
        value = _nombre(anime.get(key))
        values.append(value if value is not None else 0.0)
    return max(values)


def latest(limit=30):
    airing = [
        anime
        for anime in _catalogue()
        if str(anime.get("status") or "").strip().upper() == EN_COURS
        and not anime.get("nsfw") and (anime.get("title") or anime.get("titleO"))
    ]
    ordered = sorted(airing, key=_stamp, reverse=True)
    return [
        (anime.get("title") or anime.get("titleO") or "?", _url(anime))
        for anime in ordered[:limit]
    ]


def choices(url):
    query = parse_qs(urlparse(url).query)
    anime = _anime(url)
    saisons = anime.get("saisons") or []
    lang = ((query.get("lang") or [""])[0] or "").strip().lower()
    if lang and lang not in _LANGS:
        lang = ""
    has_season = bool(query.get("pos") or query.get("s") or query.get("saison"))
    if has_season and lang:
        return []

    if has_season:
        pos = _position(query, anime)
        if pos is None:
            raise SiteError("FRAnime : saison demandée hors catalogue")
        targets = [pos]
    else:
        targets = list(range(len(saisons)))

    out = []
    for pos in targets:
        saison = saisons[pos]
        label = saison.get("title") or f"Saison {pos + 1}"
        for code in ([lang] if lang else list(_LANGS)):
            if not _saison_lecteurs(saison, code):
                continue
            out.append((f"{label} [{_LABELS[code]}]", _with(url, pos=pos, lang=code)))
    if not out:
        raise SiteError("FRAnime n'a aucun épisode pour cet anime ou cette saison.")
    return out


def load(url):
    query = parse_qs(urlparse(url).query)
    anime = _anime(url)
    saisons = anime.get("saisons") or []
    if not saisons:
        raise SiteError("FRAnime : cet anime n'a aucune saison")

    lang = ((query.get("lang") or ["vo"])[0] or "vo").strip().lower()
    if lang not in _LANGS:
        raise SiteError(f"FRAnime : langue inconnue ({lang})")

    pos = _position(query, anime)
    if pos is None:
        raise SiteError("FRAnime : saison demandée hors catalogue")

    saison = saisons[pos]
    indexed = [
        (index, index + 1)
        for index, episode in enumerate(saison.get("episodes") or [])
        if _lecteurs(episode, lang)
    ]
    if not indexed:
        raise SiteError(
            f"FRAnime : aucun épisode en {lang.upper()} dans "
            f"« {saison.get('title') or pos + 1} »"
        )
    numbers = [number for _, number in indexed]
    by_number = {number: index for index, number in indexed}

    @lru_cache(maxsize=None)
    def sources(numero):
        if numero not in by_number:
            raise SiteError(f"FRAnime : épisode {numero} absent")
        return _collect(anime, pos, by_number[numero], lang)

    preselect = []
    for value in query.get("ep") or query.get("episode") or []:
        for chunk in str(value).split(","):
            chunk = chunk.strip()
            if chunk.isdigit() and int(chunk) in by_number:
                if int(chunk) not in preselect:
                    preselect.append(int(chunk))

    title = (
        f"{anime.get('title') or anime.get('titleO') or 'FRAnime'}"
        f" {saison.get('title') or pos + 1} {_LABELS[lang]}"  # VF and VOSTFR need their own folder
    )
    return Season(title, numbers, sources, preselect, REFERER, None)