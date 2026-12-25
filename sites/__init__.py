"""Every module in this folder is a site. Drop a new file here and it is picked up.

A site module provides:
    NAME                      shown to the user
    match(url) -> bool        is this URL ours?
    search(query) -> [(title, url)]
    choices(url) -> [(label, url)]   seasons/languages; [] when url is already specific
    load(url) -> Season
"""
import importlib
import pkgutil
from dataclasses import dataclass, field
from typing import Callable

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")


class SiteError(Exception):
    """A message meant for the user."""


class NotFound(SiteError):
    """404: the page is absent, unlike a network failure."""


@dataclass
class Season:
    title: str                    # used for folder and file names
    numbers: list                 # available episode numbers
    sources: Callable             # number -> [player_url], called only for chosen episodes
    preselect: list = field(default_factory=list)  # episode named in the pasted URL
    referer: str = ""             # Referer the video players expect
    subtitles: Callable = None    # number -> [(language, url)], saved next to the video


def est_challenge(r):
    """A bot check, not an ordinary error: the status alone does not say which."""
    if r.status_code not in (403, 503):
        return False
    if r.headers.get("cf-mitigated") == "challenge":
        return True
    head = r.text[:2000]
    return any(m in head for m in ("Just a moment", "cf-chl", "__cf_chl", "Checking your browser", "Attention Required"))


def get(url, session=None, **kw):
    kw.setdefault("timeout", 30)
    kw["headers"] = {"User-Agent": UA, **kw.get("headers", {})}
    try:
        r = (session or requests).get(url, **kw)
    except requests.RequestException as e:
        raise SiteError(f"Erreur réseau sur {url} : {type(e).__name__}. Vérifiez la connexion.")
    if est_challenge(r):
        raise SiteError(f"{url} bloque les programmes (vérification Cloudflare). Essayez un autre site.")
    if r.status_code == 404:
        raise NotFound(f"Page introuvable (404) : {url}. Vérifiez le lien.")
    if not r.ok:
        raise SiteError(f"{url} a répondu HTTP {r.status_code}.")
    return r


def load_sites():
    return [importlib.import_module(f"{__name__}.{m.name}") for m in pkgutil.iter_modules(__path__)]