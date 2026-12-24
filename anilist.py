"""English titles from AniList, shown next to the sites' Japanese ones. No key needed."""
import re
from difflib import SequenceMatcher

import requests

API = "https://graphql.anilist.co"


def clean(title):
    """'X Season 2 - S1 E12 VOSTFR' -> 'X Season 2'."""
    title = re.sub(r"\s+-\s+(S\d+\s+)?E\d+.*$|\b(vostfr|vf|va)\b|\(.*?\)|\[.*?\]", "", title, flags=re.I)
    return re.sub(r"\bsaison\b", "season", title, flags=re.I).strip(" -:")


def _plain(text):
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def pick_english(title, media):
    """The English name, only if AniList's answer really is this anime and it adds something."""
    asked = _plain(clean(title))
    names = [media["title"].get("romaji"), media["title"].get("english"), *(media.get("synonyms") or [])]
    english = media["title"].get("english")
    if not english or _plain(english) in asked:
        return None
    return english if any(SequenceMatcher(None, asked, _plain(n)).ratio() >= 0.75 for n in names if n) else None


def english_titles(titles):
    """{title: english} for the ones found; {} if AniList does not answer: names are a bonus."""
    # shortcut: AniList allows 30 lookups a minute, so later rows keep their name
    titles = list(dict.fromkeys(titles))[:30]
    if not titles:
        return {}
    params = ",".join(f"$s{i}:String" for i in range(len(titles)))
    fields = " ".join(f"a{i}:Page(perPage:1){{media(search:$s{i},type:ANIME){{title{{romaji english}} synonyms}}}}"
                      for i in range(len(titles)))
    try:
        r = requests.post(API, timeout=10, json={"query": f"query({params}){{{fields}}}",
                                                 "variables": {f"s{i}": clean(t) for i, t in enumerate(titles)}})
        data = r.json()["data"]
        found = {t: pick_english(t, data[f"a{i}"]["media"][0]) for i, t in enumerate(titles) if data[f"a{i}"]["media"]}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return {}
    return {t: e for t, e in found.items() if e}
