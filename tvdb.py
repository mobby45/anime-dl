"""Official series and episode names from TheTVDB, so Plex/Jellyfin recognise the files."""
import re

import requests

API = "https://api4.thetvdb.com/v4"


class TvdbError(Exception):
    pass


def _call(method, path, **kw):
    try:
        r = requests.request(method, API + path, timeout=20, **kw)
        r.raise_for_status()
        return r.json()["data"]
    except (requests.RequestException, ValueError, KeyError) as e:
        raise TvdbError(f"TVDB request failed ({type(e).__name__}). Check your key and connection.")


def login(key):
    return {"Authorization": "Bearer " + _call("POST", "/login", json={"apikey": key})["token"]}


def search(auth, query):
    """[(label, id, name)]"""
    found = _call("GET", "/search", headers=auth, params={"query": query, "type": "series"}) or []
    out = []
    for s in found[:8]:
        name = (s.get("translations") or {}).get("eng") or s["name"]
        out.append((f"{name} ({s.get('year', '?')})", s["tvdb_id"], name))
    return out


def episodes(auth, series_id, season):
    """{episode number: title} for one aired-order season."""
    titles = {}
    for lang in ("", "/eng"):  # English replaces the original title where it exists
        data = _call("GET", f"/series/{series_id}/episodes/default{lang}", headers=auth,
                     params={"season": season, "page": 0})
        for e in data.get("episodes") or []:
            if e.get("seasonNumber") == season and (e.get("name") or e["number"] not in titles):
                titles[e["number"]] = e.get("name") or ""
    return titles


def season_number(title):
    m = re.search(r"(?:saison|season)\s*(\d+)", title, re.I)
    return int(m[1]) if m else 1
