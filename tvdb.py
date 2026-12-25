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
        raise TvdbError(f"Requête TVDB impossible ({type(e).__name__}). Vérifiez la clé et la connexion.")


def login(key):
    return {"Authorization": "Bearer " + _call("POST", "/login", json={"apikey": key})["token"]}


def search(auth, query):
    """[(label, id, name)]"""
    found = _call("GET", "/search", headers=auth, params={"query": query, "type": "series"}) or []
    found.sort(key=lambda s: s.get("primary_language") != "jpn")  # anime before live-action namesakes
    out = []
    for s in found[:10]:
        name = (s.get("translations") or {}).get("eng") or s["name"]
        year = f" ({s['year']})" if s.get("year") and f"({s['year']})" not in name else ""
        out.append((name + year, s["tvdb_id"], name))
    return out


def episodes(auth, series_id):
    """{(season, number): (absolute number or None, title)}, specials excluded."""
    out = {}
    for lang in ("", "/eng"):  # English replaces the original title where it exists
        for page in range(20):  # 500 episodes a page
            data = _call("GET", f"/series/{series_id}/episodes/default{lang}", headers=auth, params={"page": page})
            found = data.get("episodes") or []
            for e in found:
                key = (e.get("seasonNumber"), e.get("number"))
                if key[0] and (e.get("name") or key not in out):
                    absolute = e.get("absoluteNumber") or out.get(key, (None,))[0]
                    out[key] = (absolute, e.get("name") or "")
            if len(found) < 500:
                break
    return out


def match_numbers(listed, wanted, season, found):
    """{site number: (season, episode, title)}.

    Numbers running past the season (One Piece 1100) are absolute numbers.
    """
    in_season = {n: (s, n, t) for (s, n), (_, t) in found.items() if s == season}
    last = max(in_season, default=0)
    # From season 2 on, a few extra entries (specials) must not switch to absolute numbering.
    if (min(listed) if season > 1 and last else max(listed)) > last:
        table = {a: (s, n, t) for (s, n), (a, t) in found.items() if a}
    else:
        table = in_season
    return {n: table[n] for n in wanted if n in table}


def season_number(title):
    """The season the title names, or None: a silent default would mislabel sequels."""
    m = re.search(r"(?:saison|season|\bS(?=\d+\s+E\d))\s*(\d+)", title, re.I)  # "S2 E5": new releases
    if m:
        return int(m[1])
    bare = re.sub(r"\(.*?\)|\b(vostfr|vf|french)\b", "", title, flags=re.I).strip()
    m = re.search(r"(?<!\b[Nn][Oo])(?<!\b[Nn][Oo]\.)(?<!\b(?i:part))(?<!\b(?i:partie))\s([2-9])$", bare)
    return int(m[1]) if m else None
