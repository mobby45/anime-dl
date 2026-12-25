import re
from html import unescape
from urllib.parse import urlparse

from . import Season, SiteError, get

NAME = "Vostfree"
BASE = "https://vostfree.ws"  # redirects to the current subdomain

# How the site's own script (anime.js) turns a player id into an address. Unknown players are skipped.
PLAYERS = {"sibnet": "https://video.sibnet.ru/shell.php?videoid={}", "ok": "https://www.ok.ru/videoembed/{}",
           "uqload": "https://uqload.io/embed-{}.html", "mp4": "https://www.mp4upload.com/embed-{}.html",
           "mail": "https://videoapi.my.mail.ru/videos/embed/mail/{}", "vip": "{}", "vid": "{}",
           "myvi": "https://myvi.ru/player/embed/html/{}"}


def match(url):
    return urlparse(url).netloc.endswith("vostfree.ws")


def clean(title):
    return re.sub(r"\bFRENCH\b", "VF", unescape(title)).strip()  # the name the rest of the app knows


def parse_results(html):
    found = re.findall(r'class="search-result">.*?<div class="title"><a href="([^"]+)">([^<]*)</a>', html, re.S)
    return [(clean(title), url) for url, title in found]


def search(query):
    return parse_results(get(f"{BASE}/index.php", params={"do": "search", "subaction": "search", "story": query}).text)


def parse_latest(html):
    """The "new episodes" blocks of the home page, in page order."""
    found = re.findall(r'class="new-episode">.*?<div class="title"><a href="([^"]+)">([^<]*)</a>'
                       r'.*?<div class="episode">\s*(\d+)', html, re.S)
    return list(dict((url, (f"{clean(title)} - E{int(n)}", url)) for url, title, n in found).values())


def latest():
    return parse_latest(get(f"{BASE}/").text)


def parse_episodes(html):
    """{number: [player_url]} from the episode list, its player buttons and their hidden ids."""
    ids = dict(re.findall(r'id="content_(player_\d+)"[^>]*>([^<]+)<', html))
    labels = dict(re.findall(r'<option value="(buttons_\d+)">\D*(\d+)', html))
    out = {}
    for box, buttons in re.findall(r'id="(buttons_\d+)" class="button_box">((?:<div [^>]*>[^<]*</div>)*)', html):
        links = [PLAYERS[kind].format(ids[player].strip())
                 for player, kind in re.findall(r'id="(player_\d+)" class="new_player_(\w+)', buttons)
                 if kind in PLAYERS and player in ids]
        links = [u for u in links if u.startswith("http")]
        if links:
            out[int(labels.get(box, box.split("_")[1]))] = links
    return out


def choices(url):
    return []  # one page per season and language


def load(url):
    html = get(url).text
    episodes = parse_episodes(html)
    if not episodes:
        raise SiteError(f"Aucun épisode sur cette page : {url}")
    name = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    title = clean(re.sub("<[^>]+>", "", name[1])) if name else NAME
    season = re.search(r"Saison:(?:&nbsp;|\s)*<b>0*(\d+)", html)
    if season and int(season[1]) > 1 and not re.search(rf"(?i)saison|\b{season[1]}\b", title):
        title += f" Saison {season[1]}"
    return Season(title, sorted(episodes), lambda n: episodes[n], referer=BASE + "/")
