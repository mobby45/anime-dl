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

import challenge

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")


class SiteError(Exception):
    """A message meant for the user."""


@dataclass
class Season:
    title: str                    # used for folder and file names
    numbers: list                 # available episode numbers
    sources: Callable             # number -> [player_url], called only for chosen episodes
    preselect: list = field(default_factory=list)  # episode named in the pasted URL
    referer: str = ""             # Referer the video players expect
    subtitles: Callable = None    # number -> [(language, url)], saved next to the video


def get(url, session=None, **kw):
    kw.setdefault("timeout", 30)
    kw["headers"] = {"User-Agent": UA, **kw.get("headers", {})}
    kw["headers"] = challenge.headers_pour(url, kw["headers"])
    try:
        r = (session or requests).get(url, **kw)
    except requests.RequestException as e:
        raise SiteError(f"Network error on {url}: {type(e).__name__}. Check your connection.")
    if challenge.est_challenge(r):
        r = challenge.recover(url, r, kw["headers"].get("Referer", ""))
    if r.status_code == 404:
        raise SiteError(f"Page not found (404): {url}. Check the URL.")
    if not r.ok:
        raise SiteError(f"{url} answered HTTP {r.status_code}.")
    return r


def load_sites():
    return [importlib.import_module(f"{__name__}.{m.name}") for m in pkgutil.iter_modules(__path__)]