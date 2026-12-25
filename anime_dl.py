#!/usr/bin/env python3
"""Anime episode downloader. Run `python anime_dl.py` for the guided mode."""
import argparse
import gc
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

try:
    import yt_dlp
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.markup import escape
    from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeRemainingColumn
    from rich.prompt import Confirm, Prompt
    from rich.table import Table
    from rich.text import Text
except ImportError as e:
    sys.exit(f"Missing library '{e.name}'. Run: python -m pip install -r requirements.txt")

import anilist
import players
import tvdb
from sites import Season, SiteError, anime_sama, franime, get, load_sites

CONFIG = Path.home() / ".anime_dl.json"
console = Console(width=min(80, shutil.get_terminal_size((80, 24)).columns))
STOP = threading.Event()  # set by Ctrl+C

GUIDE = """[bold cyan]Bienvenue ![/]

  1. Choisissez : nouveautés, recherche (nom ou lien) ou réglages.
  2. Choisissez l'anime, puis le site, la saison et la langue.
  3. Choisissez les épisodes : [bold]3[/], [bold]1-5[/], [bold]1,4,7-9[/] ou [bold]all[/] (tous).

Tapez [bold]b[/] pour revenir en arrière, Ctrl+C pour quitter.
Ne téléchargez que ce que vous avez le droit de télécharger.
"""


def info(msg):
    console.print(f"[cyan]>[/] {escape(msg)}")


def ok(msg):
    console.print(f"[green]OK[/] {escape(msg)}")


def warn(msg):
    console.print(f"[yellow]![/] {escape(msg)}")


def error(msg):
    console.print(f"[bold red]Erreur :[/] {escape(msg)}")


def load_config():
    try:
        return json.loads(CONFIG.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(config):
    try:
        CONFIG.write_text(json.dumps(config), "utf-8")
    except OSError as e:
        warn(f"Réglages non enregistrés : {e}")


def parse_episodes(text, available):
    """'1-3,7' or 'all' -> sorted episode numbers that exist."""
    if text.strip().lower() == "all":
        return list(available)
    wanted = set()
    for part in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?", part)
        if not m or float(m[2] or m[1]) < float(m[1]):
            raise ValueError(f"'{part}' n'est pas un numéro ni une plage comme 2-5")
        wanted.update(n for n in available if float(m[1]) <= n <= float(m[2] or m[1]))
    if not wanted:
        raise ValueError("aucun de ces épisodes n'existe")
    return sorted(wanted)


def safe_name(name, suffix=""):
    """Cut the title, never the episode tag."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")[:120] or "anime"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name += "_"
    return name + suffix


DEAD_HOSTS = {"sibnet"}
FILEMOON = players.FILEMOON  # set in players.py; demand captcha/proof-of-work
# Failed every time when tested (2026-12): unsupported player, Cloudflare check or dead domain.
BROKEN = {"hgcloud", "savefiles", "lplaygo", "vidsonic", "smoothpre", "oneupload", "guccihide", "vvide0", "embed4me",
          "yourupload", "getvid", "myvi", "vudeo", "younetu", "streamvid", "sblongvu", "vido", "upstream", "lvturbo",
          "likessb", "ahvsh", "up4fun", "streamhide"}
WORKING = {"ansembed", "vidmoly", "uqload", "gupload", "vid-cdn", "xin-cdn", "voembed", "mail", "brittanytotalunder",
           "minochinos"}
# Tried last, not dropped: they may be an episode's only source. vk works but is very slow.
LAST_HOSTS = FILEMOON | BROKEN | {"streamtape", "vidara", "vk"}


def order_sources(urls, preferred):
    """Preferred host first, the others stay as fallbacks. Dead hosts are dropped."""
    urls = [u for u in urls if players.host(u) not in DEAD_HOSTS]
    return sorted(urls, key=lambda u: (players.host(u) != preferred, players.host(u) in LAST_HOSTS))


class Quiet:
    """yt-dlp logger: our own messages explain failures."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def fix_extension(path):
    """HLS streams arrive as MPEG-TS whatever the name says."""
    with path.open("rb") as f:
        head = f.read(1)
    if head == b"G" and path.suffix != ".ts":
        return path.replace(path.with_suffix(".ts"))
    return path


def playable(path):
    """ffmpeg can exit 0 and still write a broken file: decode the start to make sure."""
    run = subprocess.run(["ffmpeg", "-v", "error", "-t", "30", "-i", str(path), "-f", "null", "-"],
                         capture_output=True)
    return run.returncode == 0 and len(run.stderr.splitlines()) < 20


def to_mp4(path):
    """Returns the mp4, or the original file if that is not possible."""
    if path.suffix == ".mp4":
        return path
    if not shutil.which("ffmpeg"):
        warn("ffmpeg introuvable, fichier d'origine conservé. Installation : winget install ffmpeg")
        return path
    target = path.with_suffix(".mp4")
    copy = ["-c", "copy", "-bsf:a", "aac_adtstoasc"]
    attempts = (
        copy + ["-bsf:v", "h264_metadata=aud=remove"],  # without this some builds corrupt h264
        copy,  # other codecs
        ["-c:v", "libx264", "-c:a", "aac"],  # last resort, slow
    )
    for codec in attempts:
        run = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
                              "-map", "0:v:0", "-map", "0:a?", *codec, str(target)], capture_output=True)
        if STOP.is_set() or run.returncode in (255, 130, -2, 3221225786):  # interrupted: do not try the next codec
            raise KeyboardInterrupt
        if run.returncode == 0 and playable(target):
            path.unlink()
            return target
    target.unlink(missing_ok=True)
    warn(f"Conversion impossible, {path.name} conservé")
    return path


def video_format(quality):
    """Original audio first. 'height<=?' also accepts streams that do not say their height."""
    cap = f"[height<=?{quality}]" if quality else ""
    best = f"bv*{cap}+ba[language=ja]/bv*{cap}+ba/b{cap}"
    return best + ("/bv*+ba/b" if cap else "")  # nothing small enough: take what exists


def fetch_one(url, referer, work, fast, hook, quality=None):
    if players.host(url) in FILEMOON:
        raise RuntimeError("Filemoon bloque les téléchargements, essayez un autre lecteur")
    stream, referer = players.resolve(url, referer)
    options = {
        "outtmpl": str(work / "video.%(ext)s"),
        "http_headers": {"Referer": referer},
        "progress_hooks": [hook],
        "logger": Quiet(), "quiet": True, "noprogress": True, "no_warnings": True,
        "format": video_format(quality),
        "hls_prefer_native": True,  # ffmpeg as downloader reports no progress and ignores Ctrl+C
        "socket_timeout": 30, "retries": 3, "fragment_retries": 5,
        "skip_unavailable_fragments": False,  # never save a video with holes
        "merge_output_format": "mkv",  # separate audio/video: mkv merges cleanly, to_mp4 follows
        "fixup": "never",  # yt-dlp's automatic remux produced broken mp4 files; to_mp4 does it
    }
    if fast and shutil.which("aria2c"):
        options["external_downloader"] = {"http": "aria2c"}
        options["external_downloader_args"] = {"aria2c": ["-x16", "-s16", "-k1M", "--quiet"]}
    threads = 32 if fast else 16
    for attempt in (threads, 1):  # parallel fragments sometimes crash; retry one by one
        try:
            with yt_dlp.YoutubeDL({**options, "concurrent_fragment_downloads": attempt}) as ydl:
                ydl.download([stream])
            break
        except Exception as e:
            if attempt == 1 or STOP.is_set() or "closed file" not in str(e):
                raise
    files = [f for f in work.iterdir() if f.suffix not in (".part", ".ytdl")]
    if not files or max(f.stat().st_size for f in files) < 100_000:
        raise RuntimeError("fichier téléchargé vide ou trop petit")
    if len(files) > 1:
        raise RuntimeError("image et son séparés : installez ffmpeg")
    path = fix_extension(files[0])
    if shutil.which("ffmpeg") and not playable(path):
        raise RuntimeError("la vidéo téléchargée ne se lit pas")
    return path


def save_subtitles(season, number, stem):
    """Video players load 'name.lang.ass' sitting next to the video by themselves."""
    seen, saved = {}, []
    tag = f"E{str(number).zfill(2)}"
    for lang, url in season.subtitles(number):
        base = lang
        seen[lang] = seen.get(lang, 0) + 1
        if seen[lang] > 1:  # e.g. dialogue and signs-only tracks share a language
            lang = f"{lang}.{seen[lang]}"
        ext = url.split("?")[0].rsplit(".", 1)[-1]
        try:
            Path(f"{stem}.{safe_name(lang)}.{safe_name(ext)}").write_bytes(get(url, headers={"Referer": season.referer}).content)
            saved.append(base.split("-")[0])
        except (SiteError, OSError) as e:
            warn(f"Sous-titres {lang} non enregistrés : {e}")
    if not saved:
        warn(f"{tag} sous-titres : aucun")
    else:
        found = ", ".join(dict.fromkeys(saved))
        (info if "fr" in saved else warn)(f"{tag} sous-titres : {found}" + ("" if "fr" in saved else " (pas de français)"))


def download_episode(season, number, folder, preferred, fast, mp4, progress, quality=None, name=None):
    tag = f"E{str(number).zfill(2)}"
    name = name or safe_name(season.title, f" - {tag}")
    done = [f for f in folder.glob("*") if f.stem == name and f.suffix in (".mp4", ".mkv", ".webm", ".ts")]
    if done:
        ok(f"{tag} déjà présent : {done[0].name}")
        return True
    task = progress.add_task(f"{tag} recherche des lecteurs", total=100)
    try:
        urls = order_sources(season.sources(number), preferred)
        if not urls:
            error(f"{tag} : le site ne propose aucun lecteur.")
            return False
        for i, url in enumerate(urls, 1):
            if STOP.is_set():
                return False
            label = f"{tag} {players.host(url)} ({i}/{len(urls)})"
            progress.reset(task, description=label)
            progress.update(task, total=None)

            def hook(d):
                if STOP.is_set():
                    raise KeyboardInterrupt
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if d.get("fragment_count"):
                    percent = 100 * d.get("fragment_index", 0) / d["fragment_count"]
                elif total:
                    percent = 100 * d.get("downloaded_bytes", 0) / total
                else:
                    percent = 0
                progress.update(task, total=100, completed=percent, speed_text=(d.get("_speed_str") or "").strip())

            # Fresh folder per source, so half files from two players never mix.
            # shortcut: no resume across runs; keep the folder per source if that matters.
            work = Path(tempfile.mkdtemp(dir=folder, prefix=".part-"))
            try:
                try:
                    got = fetch_one(url, season.referer, work, fast, hook, quality)
                    if mp4:  # convert inside the temp folder: no half file under the final name
                        progress.update(task, description=f"{tag} conversion")
                        got = to_mp4(got)
                    final = folder / (name + got.suffix)
                    shutil.move(got, final)
                except KeyboardInterrupt:
                    return False
                except Exception as e:
                    reason = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).splitlines()[0][:150] if str(e) else type(e).__name__
                    if "anti-bot" in str(e) or "Cloudflare" in str(e):  # yt-dlp's wording
                        reason = "ce lecteur bloque les programmes"
                    warn(f"{label} échec : {reason}")
                    continue
            finally:
                gc.collect()  # closes files an interrupted download left open (Windows)
                shutil.rmtree(work, ignore_errors=True)
            ok(f"Enregistré : {final}")
            if season.subtitles:
                save_subtitles(season, number, folder / name)
            return True
        error(f"{tag} : les {len(urls)} lecteurs ont échoué. Réessayez plus tard ou avec un autre site.")
        return False
    except SiteError as e:
        error(f"{tag}: {e}")
        return False
    except Exception as e:
        error(f"{tag}: {type(e).__name__}: {e}")
        return False
    finally:
        progress.remove_task(task)


BACK_WORDS = ("b", "back", "retour")
HISTORY, REPLAY = [], []  # answers given so far; answers being played again after "back"


class Back(Exception):
    pass


def ask(prompt, **kw):
    """A question that accepts 'b' to return to the previous one.

    Going back runs the questions again, answering them silently up to the one before.
    """
    if REPLAY:
        answer = REPLAY.pop(0)
        console.quiet = bool(REPLAY)
    else:
        if "choices" in kw:
            kw["choices"] = [*kw["choices"], "b"]
        answer = Prompt.ask(prompt, **kw)
        if (answer or "").strip().lower() in BACK_WORDS:
            raise Back
    HISTORY.append(answer)
    return answer


def forget():
    """Drop a refused answer, so 'b' does not stop on it."""
    del HISTORY[-1:]


def confirm(prompt, default):
    return ask(prompt, choices=["o", "n"], default="o" if default else "n") == "o"


def go_back():
    del HISTORY[-1:]
    REPLAY[:] = HISTORY
    HISTORY.clear()
    console.quiet = bool(REPLAY)


def step(title):
    console.print()
    console.rule(f"[bold magenta]{title}", style="magenta", align="left")


PAGE = 15


def matching(labels, words):
    """Rows holding every typed word: 'vf' is not 'vostfr', '2 vf' is season 2 in French."""
    words = set(re.findall(r"\w+", words.lower()))
    found = []
    for i, label in enumerate(labels):
        text = " ".join(map(str, label if isinstance(label, tuple) else (label,)))
        if words and words <= set(re.findall(r"\w+", text.lower())):
            found.append(i)
    return found


TRAIL = ("anime", "version", "épisodes", "options")


def trail(stage):
    console.print()
    console.print(" " + "  >  ".join(f"[bold magenta]{s.upper()}[/]" if s == stage else f"[dim]{s}[/]" for s in TRAIL))


def pick(question, labels, headers=None, stage=None, title=None):
    """labels: strings, or tuples shown as the columns named by headers. -> index"""
    if stage:
        trail(stage)
    console.print(f"\n [bold]{escape(title or question)}[/]")
    shown = 0

    def show_next():
        nonlocal shown
        table = Table(box=box.SQUARE, header_style="bold cyan")
        table.add_column("N°", justify="right", style="bold cyan")
        for name in headers or ["Choix"]:
            table.add_column(name)
        for i in range(shown, min(shown + PAGE, len(labels))):
            cells = labels[i] if isinstance(labels[i], tuple) else (labels[i],)
            table.add_row(str(i + 1), *(c if isinstance(c, Text) else escape(c) for c in cells))
        console.print(table)
        shown = min(shown + PAGE, len(labels))
        if shown < len(labels):
            console.print(f"[dim] {len(labels) - shown} de plus : tapez m[/]")

    show_next()
    while True:
        answer = ask(" Votre numéro (b = retour)", default="1").strip().lower()
        if answer == "m" and shown < len(labels):
            forget()
            show_next()
        elif answer.isdigit() and 1 <= int(answer) <= len(labels):
            return int(answer) - 1
        else:
            found = [] if answer.isdigit() else matching(labels, answer)
            if len(found) == 1:
                return found[0]
            forget()
            if found:
                warn(f"'{answer}' correspond aux lignes {', '.join(str(i + 1) for i in found)} : tapez un de ces numéros.")
            else:
                warn(f"Tapez un numéro de 1 à {len(labels)}.")


PLAYER_HOSTS = {"vidmoly", "ansembed", "voe", "uqload", "gupload", "mail", "vk", "sendvid", "voembed"}


class PlayerLink:
    """A video player address copied from the user's browser: one video, no site pages."""
    NAME = "player link"

    @staticmethod
    def choices(url):
        return []

    @staticmethod
    def load(url):
        name = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1].removesuffix(".html")
        return Season(f"{players.host(url)} {name}", [1], lambda n: [url],
                      referer="/".join(url.split("/")[:3]) + "/")


def language(site, title):
    """What the title says, else what the site offers."""
    if hasattr(site, "GROUP"):
        return "VO + subtitles"
    found = re.search(r"\b(vostfr|vf|french)\b", title, re.I)
    if found:
        return {"vostfr": "VOSTFR"}.get(found[1].lower(), "VF")
    return getattr(site, "UNTAGGED", "VF / VOSTFR")


LANGUAGE_COLORS = {"VF": "cyan", "VOSTFR": "yellow", "VF / VOSTFR": "green", "VO + subtitles": "magenta"}


def host_label(host):
    """Green: downloaded when tested. Yellow: slow or unknown. Red: blocked or broken."""
    color = "green" if host in WORKING else "red" if host in FILEMOON | BROKEN else "yellow"
    return Text(host, style=color)


def base_title(title):
    """'Konosuba Saison 2 (VF)' -> 'Konosuba', usable as a search on another site."""
    return re.sub(r"\(.*?\)|\[.*?\]|\b(saison|season)\s*\d*\b.*|\b(vostfr|vf)\b.*", "", title, flags=re.I).strip(" -:")


def plain(title):
    """Comparable form: no season tag, article or punctuation."""
    t = re.sub(r"^(l['’]|the |le |la )", "", base_title(title).lower())
    return " ".join(re.findall(r"\w+", t))


def closeness(query, title):
    """Sort key: same start first, then spelling likeness, then the shorter title."""
    q, t = plain(query), plain(title)
    return (not (t and q and (t.startswith(q) or q.startswith(t))), -SequenceMatcher(None, q, t).ratio(), len(title))


def retry_queries(query, titles):
    """Other spellings for a site that found nothing: known titles first, then fewer words."""
    words = query.split()
    shorter = [" ".join(words[:n]) for n in (4, 2, 1) if n < len(words)]
    return list(dict.fromkeys(q for q in titles + shorter if len(q) >= 4 and q.lower() != query.lower()))


@lru_cache(maxsize=None)
def search_all(query, sites):
    def run(site, queries):
        for q in queries:
            try:
                found = site.search(q)
            except Exception as e:
                warn(f"{site.NAME}: {e}")
                return []
            if found:
                return found
        return []

    with ThreadPoolExecutor(len(sites)) as pool:
        found = dict(zip(sites, pool.map(lambda s: run(s, [query]), sites)))
        empty = [s for s in sites if not found[s]]
        if empty:
            # Anime-Sama tolerates typos and knows other names, so its titles go first
            known = sorted((s for s in sites if found[s]), key=lambda s: s.NAME != "Anime-Sama")
            titles = list(dict.fromkeys(
                base_title(min((t for t, _ in found[s]), key=lambda t: closeness(query, t))) for s in known))[:3]
            queries = retry_queries(query, titles)
            found.update(zip(empty, pool.map(lambda s: run(s, queries), empty)))
    return [(site, title, url) for site, rows in found.items()
            for title, url in sorted(rows, key=lambda r: closeness(query, r[0]))]


SETTINGS = {"folder": "Dossier", "quality": "Qualité", "jobs": "Épisodes à la fois", "fast": "Mode rapide",
            "mp4": "Conversion en mp4", "tvdb": "Noms TVDB", "english": "Titres anglais"}


def setting(config, key):
    defaults = {"folder": str(Path.home() / "Videos" / "Anime"), "quality": "best", "jobs": "2",
                "fast": False, "mp4": True, "tvdb": True, "english": True}
    return config.get(key, defaults[key])


def ask_quality(config):
    """-> "best", "1080", "720" or "480", asked in French."""
    now = setting(config, "quality")
    answer = ask(" Qualité (b = retour)", choices=["meilleure", "1080", "720", "480"],
                 default="meilleure" if now == "best" else now)
    return "best" if answer == "meilleure" else answer


def settings_menu(config):
    """Defaults offered by the questions, kept in the config file."""
    keys = list(SETTINGS)
    while True:
        shown = [setting(config, k) for k in keys]
        rows = [(SETTINGS[k], ("oui" if v else "non") if isinstance(v, bool) else "meilleure" if v == "best" else str(v))
                for k, v in zip(keys, shown)]
        i = pick("Réglages", [("Retour", "")] + rows, ["Réglage", "Valeur"])
        if not i:
            return
        key, value = keys[i - 1], shown[i - 1]
        if isinstance(value, bool):
            config[key] = not value
        elif key == "folder":
            config[key] = ask(" Dossier (b = retour)", default=value).strip() or value
        elif key == "quality":
            config[key] = ask_quality(config)
        else:
            config[key] = ask(" Épisodes à la fois (b = retour)", choices=["1", "2", "3", "4"], default=value)
        save_config(config)


def main_menu(config):
    """-> None for the new releases, else what to search or the pasted link."""
    while True:
        live = not REPLAY
        choice = pick("Que voulez-vous faire ?", ["Voir les nouveautés", "Rechercher un anime (nom ou lien)", "Réglages"],
                      stage="anime")
        if choice == 0:
            if live:
                newest.cache_clear()
            return None
        if choice == 2:
            mark = len(HISTORY) - 1
            try:
                settings_menu(config)
            except Back:
                pass
            del HISTORY[mark:]
            continue
        live = not REPLAY
        query = ask("\n [bold]Nom de l'anime ou lien[/] (b = retour)", default="", show_default=False).strip()
        if query:
            if live:
                search_all.cache_clear()
            return query


def series_name(title):
    """The title without its season or language mark. Films and years stay: they are other works."""
    title = re.sub(r"\s+-\s+(.{0,20}\s)?E\d+\b.*$", "", title)  # new releases carry the episode
    t = re.sub(r"\(\s*(vf|vostfr)\s*\)|\b(vf|vostfr|french)\b\s*$|\b(vf|vostfr)\b|\b(saison|season)\s*\d+", "", title, flags=re.I)
    t = re.sub(r"\s{2,}", " ", t).strip(" -:")
    if FILM.search(t):  # "Film 2" and "Film 3" are two films
        return t
    keep = r"(?<!\b[Nn][Oo])(?<!\b[Nn][Oo]\.)(?<!\b(?i:part))(?<!\b(?i:partie))"  # "No. 8", "Partie 2"
    return re.sub(keep + r"\s+(II|III|IV|[2-9]|(?i:ii|iii))\s*$", "", t).strip(" -:")


FILM = re.compile(r"\b(the\s+)?(movie|film)\b", re.I)


def squash(title):
    """Comparable form: 'Dai Sakusen' and 'Daisakusen' are one."""
    return "".join(re.findall(r"\w+", title.lower()))


def alias_table(catalogue):
    """{name: (anime id, english name)} from a catalogue listing every title of each anime."""
    full, short = {}, {}
    for anime in catalogue:
        titles = anime.get("titles") or {}
        entry = (anime["id"], titles.get("en"))
        for name in [anime.get("title"), anime.get("titleO"), *titles.values()]:
            if not isinstance(name, str) or len(squash(name)) < 5:
                continue
            full.setdefault(squash(name), entry)
            start = squash(name.split(":")[0])  # 'Frieren: Beyond...' is often just 'Frieren'
            if ":" in name and len(start) >= 5:
                short.setdefault(start, set()).add(entry)
    for start, entries in short.items():
        if len({i for i, _ in entries}) == 1:  # a franchise prefix shared by several works says nothing
            full.setdefault(start, next(iter(entries)))
    return full


@lru_cache(maxsize=1)
def known_names():
    """FRAnime's catalogue: no request limit, unlike AniList."""
    try:
        return alias_table(franime._catalogue())
    except Exception:
        return {}


def add_aliases(known, aliases):
    """known plus {title: other titles}: a name already known keeps its anime."""
    table = dict(known)
    for title, others in aliases.items():
        names = [squash(n) for n in (title, *others) if len(squash(n)) >= 5]
        entry = next((known[n] for n in names if n in known), (squash(title), None))
        for name in names:
            table.setdefault(name, entry)
    return table


def same_anime(results, english, known=None):
    """Rows of every site that are one anime. Seasons together, films apart, order kept."""
    groups = {}
    for site, name, url in results:
        series = series_name(name)
        film = bool(FILM.search(series))
        bare = re.sub(r"\((19|20)\d\d\)", "", FILM.sub("", series)).strip(" -:")
        # a film joins the other films of its series, whichever way a site names it
        found = None if film and squash(bare) in (known or {}) else (known or {}).get(squash(series))
        found = found or (known or {}).get(squash(bare))
        other = english.get(series) or english.get(bare) or bare
        same = (known or {}).get(squash(other))
        entry = found or same
        key = (entry[0] if entry else squash(FILM.sub("", other)), film)
        groups.setdefault(key, []).append((site, name, url))
    return list(groups.values())


@lru_cache(maxsize=None)
def choices_of(site, url):
    return tuple(site.choices(url))


@lru_cache(maxsize=None)
def load_season(site, url):
    season = site.load(url)
    season.sources = lru_cache(maxsize=None)(season.sources)  # menu and download ask twice
    return season


def season_of(entry, option=""):
    """'1', '2', 'film', or the site's own name for a part (Kai, Saga 11...)."""
    base = re.sub(r"\[.*?\]", "", option).strip()
    if base.upper() in ("VF", "VOSTFR"):
        base = ""
    if FILM.search(entry) or FILM.search(base):
        return "film"
    roman = re.search(r"\s(II|III|IV)\b", entry, re.I)
    marked = {"ii": 2, "iii": 3, "iv": 4}[roman[1].lower()] if roman else tvdb.season_number(entry)
    if base:
        m = re.fullmatch(r"(?i)(?:saison|season)\s*(\d+)", base)
        if not m:
            return base
        # some sites file a sequel as its own page with a "Saison 1"
        return str(marked if int(m[1]) == 1 and marked else int(m[1]))
    return str(marked or 1)


def lang_of(site, entry, option=""):
    """'VF', 'VOSTFR', 'VO' (original voices) or '?' when the site does not say."""
    if hasattr(site, "GROUP"):
        return "VO"
    for text in (option, entry):
        if re.search(r"\bvostfr\b", text, re.I):
            return "VOSTFR"
        if re.search(r"\b(vf|french)\b", text, re.I):
            return "VF"
    return getattr(site, "UNTAGGED", "?")


def versions_of(site, entries):
    """entries: [(title, url)] of one anime on one site -> [(season, language, url, label)]"""
    out = []
    for name, url in entries:
        for label, address in choices_of(site, url) or (("", url),):
            season, lang = season_of(name, label), lang_of(site, name, label)
            if any(v[2] == address for v in out):
                continue
            if any(v[:2] == (season, lang) for v in out):  # two pages with one name: tell them apart
                year = re.search(r"\((?:19|20)\d\d\)", name)
                season = f"{season} {year[0]}" if year else f"{season} ({address.rstrip('/').rsplit('/', 1)[-1]})"
            out.append((season, lang, address, label))
    return sorted(out, key=lambda v: (0, float(v[0])) if v[0].isdigit() else (1, 0))


def seasons_text(versions):
    seasons = list({v[0].lower(): v[0] for v in versions}.values())  # 'Oav' and 'OAV'
    numbers = [int(x) for x in seasons if x.isdigit()]
    if len(numbers) > 4 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        seasons = [f"{numbers[0]} à {numbers[-1]}"] + [x for x in seasons if not x.isdigit()]
    return ", ".join(seasons)


def languages_text(versions):
    found = {v[1] for v in versions}
    return " / ".join(x for x in ("VF", "VOSTFR", "VO") if x in found) or "non précisée"


LANGUAGE_TEXT = {"VF": "VF (voix françaises)", "VOSTFR": "VOSTFR (voix japonaises sous-titrées en français)",
                 "VO": "VO (voix japonaises)", "?": "non précisée"}


def season_text(season):
    return f"Saison {season}" if season[:1].isdigit() else season


def choose_site(found, title):
    """found: [(site, title, url)] of one anime -> (site, versions)"""
    sites = list(dict.fromkeys(site for site, _, _ in found))
    info("Recherche des saisons et langues...")

    def run(site):
        try:
            return versions_of(site, [(n, u) for other, n, u in found if other is site]), None
        except Exception as e:
            return [], e

    with ThreadPoolExecutor(len(sites)) as pool:
        answers = list(pool.map(run, sites))
    if len(sites) == 1:
        versions, problem = answers[0]
        if problem:
            raise SiteError(f"{sites[0].NAME} ne répond pas : {problem}")
        return sites[0], versions
    rows = [(s.NAME, seasons_text(v), languages_text(v)) if v else (s.NAME, "-", "le site ne répond pas")
            for s, (v, _) in zip(sites, answers)]
    while True:
        i = pick("Sur quel site ?", rows, ["Site", "Saisons", "Langues"], stage="anime", title=title)
        if answers[i][0]:
            return sites[i], answers[i][0]
        warn(f"{sites[i].NAME} ne répond pas, choisissez-en un autre.")


def choose_version(versions):
    """Season first, then language. A question with one answer is skipped."""
    seasons = list(dict.fromkeys(v[0] for v in versions))
    season = seasons[pick("Quelle saison ?", [season_text(x) for x in seasons], stage="version") if len(seasons) > 1 else 0]
    rows = [v for v in versions if v[0] == season]
    if len(rows) == 1:
        return rows[0]
    return rows[pick("Quelle langue ?", [LANGUAGE_TEXT[v[1]] for v in rows], stage="version")]


def pick_from(results, query=None):
    """results: [(site, title, url)] -> (site, versions) of the chosen anime."""
    # AniList knows 'Youjo Senki' and 'Saga of Tanya the Evil' are the same
    names = [series_name(name) for _, name, _ in results]
    known = known_names()
    english = {n: known[squash(n)][1] for n in names
               if squash(n) in known and known[squash(n)][1] and squash(known[squash(n)][1]) != squash(n)}
    wanted = [FILM.sub("", n).strip(" -:") for n in names] + names
    english.update(anilist.english_titles([n for n in wanted if squash(n) not in known]))
    shown = setting(load_config(), "english")
    groups = same_anime(results, english, add_aliases(known, anime_sama.ALIASES))
    if query:
        groups.sort(key=lambda g: min(closeness(query, t) for _, n, _ in g for t in (n, english.get(series_name(n), n))))
    labels = []
    for found in groups:
        name = series_name(found[0][1])
        label = f"{name} ({english[name]})" if shown and name in english else name
        labels.append((label, ", ".join(dict.fromkeys(site.NAME for site, _, _ in found))))
    heading = f"Résultats pour « {query} »" if query else "Nouveautés"
    i = pick("Quel anime ?", labels, ["Anime", "Sites"], stage="anime", title=heading)
    return choose_site(groups[i], labels[i][0])


@lru_cache(maxsize=None)
def newest(sites, per_site=8):
    """What the home pages show right now, one site after the other."""
    def run(site):
        try:
            found = site.latest()[:per_site]
        except Exception as e:
            warn(f"{site.NAME}: {e}")
            return []
        if not found:
            warn(f"{site.NAME}: no new release found, the page may have changed.")
        return [(site, title, url) for title, url in found]

    listing = [s for s in sites if hasattr(s, "latest")]
    with ThreadPoolExecutor(len(listing) or 1) as pool:
        return [row for rows in pool.map(run, listing) for row in rows]


def find_url(query, sites):
    """Name or URL -> (site, versions)."""
    if "://" in query:
        for site in sites:
            if site.match(query):
                info("Recherche des saisons et langues...")
                return site, versions_of(site, [("", query)])
        if players.host(query) in PLAYER_HOSTS | FILEMOON or re.search(r"/(e|embed)[/-]", query):
            return PlayerLink, versions_of(PlayerLink, [("", query)])
        raise SiteError("Ce lien n'est ni d'un site pris en charge (" + ", ".join(s.NAME for s in sites)
                        + ") ni d'un lecteur vidéo.")
    results = search_all(query, tuple(sites))
    if not results:
        raise SiteError(f"Rien trouvé pour « {query} ». Vérifiez l'orthographe ou collez le lien.")
    group = lambda r: getattr(r[0], "GROUP", "VF / VOSTFR")
    seen = {}
    rank = [seen.setdefault(r[0].NAME, []).append(r) or len(seen[r[0].NAME]) for r in results]
    # French first; then every site's best match before anyone's long tail
    results = [r for _, r in sorted(zip(rank, results), key=lambda x: (group(x[1]) != "VF / VOSTFR", x[0], x[1][0].NAME))]
    return pick_from(results, query)


def remove_if_empty(folder):
    """rmdir refuses a folder with anything in it, so finished episodes are safe."""
    try:
        folder.rmdir()
    except OSError:
        pass


def tvdb_names(season, numbers, key, known=None):
    """(series folder, season number, {episode: file name}, choice).

    False: the user keeps the site's names. None: TVDB gave nothing.
    known: the choice of an earlier run, used without asking.
    """
    def choose(auth):
        found = tvdb.search(auth, series_name(base_title(season.title)))
        if not found:
            warn("TVDB ne trouve pas la série : noms du site conservés.")
            return None
        i = pick("Quelle série TVDB ?", ["garder les noms du site"] + [label for label, _, _ in found], stage="options")
        if not i:
            return False
        label, series_id, series = found[i - 1]
        eps = tvdb.episodes(auth, series_id)
        sizes = {}
        for s, _ in eps:
            sizes[s] = sizes.get(s, 0) + 1
        info("Saisons TVDB : " + ", ".join(f"{s} ({sizes[s]} ép.)" for s in sorted(sizes)))
        number = tvdb.season_number(season.title)
        answer = ""
        while not answer.isdigit() or int(answer) not in sizes:
            answer = ask("Saison TVDB (0 = noms du site, b = retour)", default=str(number) if number else None)
            answer = (answer or "").strip()
            if answer == "0":
                return False
            if not answer.isdigit() or int(answer) not in sizes:
                forget()
        return [label, series_id, series, int(answer)], eps

    try:
        auth = tvdb.login(key)
        if known:
            choice, eps = known, tvdb.episodes(auth, known[1])
        else:
            asked = choose(auth)
            if not asked:
                return asked
            choice, eps = asked
        label, series_id, series, number = choice
        matched = tvdb.match_numbers(season.numbers, numbers, number, eps)
    except tvdb.TvdbError as e:
        if known:
            raise SiteError(f"{e} Rien n'est téléchargé, pour éviter les doublons.")
        warn(str(e))
        return None
    names = {}
    for n, (s, e, title) in matched.items():
        code = f" - S{s:02d}E{e:02d}"
        # short parts: Windows paths stop at 260 characters and the series name appears twice
        names[n] = (s, safe_name(series[:50], code + f" - {safe_name(title[:50])}" if title else code))
    if any(s != number or e != n for n, (s, e, _) in matched.items()):
        info("Numérotation continue convertie avec TVDB.")
    missing = [str(n) for n in numbers if n not in names]
    if missing:
        warn(f"TVDB ne connaît pas : {', '.join(missing)}. Noms du site utilisés.")
    # Plex reads the {tvdb-ID} hint in the folder name
    return safe_name(label.removesuffix(" (?)")[:70], f" {{tvdb-{series_id}}}"), number, names, choice


def show_card(site, season, language_code, season_name):
    """What was chosen, before the episode question."""
    grid = Table.grid(padding=(0, 3))
    grid.add_column(style="bold cyan")
    grid.add_column()
    for name, value in (("Site", site.NAME), ("Saison", season_name), ("Langue", LANGUAGE_TEXT[language_code]),
                        ("Épisodes", str(len(season.numbers)))):
        grid.add_row(name, escape(value))
    card = Table(box=box.DOUBLE_EDGE, width=min(66, console.width))
    card.add_column(escape(base_title(season.title) or season.title), header_style="bold")
    card.add_row(grid)
    trail("épisodes")
    console.print(card)


def session(args, config, sites):
    query = args.query.strip() if args.query else main_menu(config)
    if query:
        site, versions = find_url(query, sites)
    else:
        info("Lecture des nouveautés...")
        found = newest(tuple(sites))
        if not found:
            raise SiteError("Aucune nouveauté trouvée.")
        site, versions = pick_from(found)
    season_name, lang, url, label = choose_version(versions)
    season = load_season(site, url)
    if not season.numbers:
        raise SiteError("Aucun épisode pour cette saison et cette langue.")
    if not label and season_name == "1":  # a pasted link: the page's own title says more
        season_name = season_of(season.title)
    if not label:  # one page, one language: its own title knows better than the link
        found = lang_of(site, season.title)
        lang = lang if found == "?" else found
    show_card(site, season, lang, season_name)
    missing = [n for n in season.preselect if n not in season.numbers]
    if missing:  # no default then: Enter must not start the whole season
        warn(f"L'épisode {missing[0]} du lien n'existe pas ici.")
        default = {}
    else:
        default = {"default": ",".join(map(str, season.preselect)) or "all"}
    while True:
        if args.latest:
            numbers = [max(season.numbers)]
            info(f"Dernier épisode : {numbers[0]}")
            break
        if not args.episodes:
            console.print(f"\n   Un seul : 3        Une plage : 1-5        Tous : all   "
                          f"[dim](de {season.numbers[0]} à {season.numbers[-1]})[/]\n")
        try:
            numbers = parse_episodes(args.episodes or ask(" Quels épisodes ? (b = retour)", **default), season.numbers)
            break
        except ValueError as e:
            warn(str(e))
            if args.episodes:
                return 1
            forget()

    preferred = args.source
    if preferred is None and not args.episodes:
        hosts = []
        for n in numbers[:3]:  # one episode without video must not stop the others; 3 keeps requests low
            try:
                hosts = list(dict.fromkeys(players.host(u) for u in order_sources(season.sources(n), None)))
                break
            except SiteError:
                pass  # the download reports it, episode by episode
        if len(hosts) > 1:
            state = {"green": "fonctionne", "yellow": "lent ou inconnu", "red": "bloqué ou en panne"}
            labels = [(host_label(h), Text(state[host_label(h).style], style=host_label(h).style)) for h in hosts]
            i = pick("Quel lecteur vidéo ?", [("automatique", "recommandé")] + labels, ["Lecteur", "État"], stage="options")
            preferred = hosts[i - 1] if i else None

    chosen = args.output or (setting(config, "folder") if args.episodes else None)
    if not chosen:
        trail("options")
        console.print()
    while True:
        folder = Path(chosen or ask(" Dossier (b = retour)", default=setting(config, "folder"))).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            break
        except OSError as e:
            error(f"Dossier inutilisable : {e}")
            if chosen:  # given by -o or the settings: nothing to ask again
                return 1
            forget()
    if not args.output:  # -o is for this run only
        config["folder"] = str(folder)
        save_config(config)

    jobs, fast, mp4, quality = args.jobs, args.fast, args.mp4, args.quality
    if args.episodes:  # no questions: the settings fill what the command line left out
        if quality is None and setting(config, "quality") != "best":
            quality = int(setting(config, "quality"))
        jobs = jobs or int(setting(config, "jobs"))
        fast = fast or setting(config, "fast")
        mp4 = mp4 or setting(config, "mp4")
    else:  # guided mode asks for what was not given on the command line
        if quality is None:
            answer = ask_quality(config)
            quality = None if answer == "best" else int(answer)
        if jobs is None and len(numbers) > 1:
            jobs = int(ask(" Épisodes à la fois (b = retour)", choices=["1", "2", "3", "4"], default=setting(config, "jobs")))
        fast = fast or confirm(" Mode rapide (plus de connexions) ?", default=setting(config, "fast"))
        mp4 = mp4 or confirm(" Convertir en mp4 ?", default=setting(config, "mp4"))

    official = None
    key = config.get("tvdb_api_key")
    seen, remembered = f"{site.NAME}|{season.title}", config.get("tvdb_series", {})
    if key and not args.episodes:
        official = confirm(" Utiliser les noms TVDB ?", default=setting(config, "tvdb")) and tvdb_names(season, numbers, key)
        if official:
            remembered[seen] = official[3]
        elif official is False:  # a deliberate no; a TVDB failure keeps the earlier choice
            remembered.pop(seen, None)
        config["tvdb_series"] = remembered
        save_config(config)
    elif key and setting(config, "tvdb") and seen in remembered:
        official = tvdb_names(season, numbers, key, remembered[seen])
    if official:
        series, season_no, names, _ = official
        folder = folder / series
        targets = {n: folder / f"Season {names.get(n, (season_no,))[0]:02d}" for n in numbers}
    else:
        names = {}
        folder = folder / safe_name(season.title)  # one folder per anime
        targets = dict.fromkeys(numbers, folder)
    needed = list(dict.fromkeys([*targets.values(), folder]))  # deepest first
    new = [p for p in needed if not p.exists()]
    for p in needed:
        p.mkdir(parents=True, exist_ok=True)
    try:
        console.print()
        console.rule("[bold magenta]Téléchargement", style="magenta")
        columns = (SpinnerColumn(), TextColumn("{task.description}", markup=False), BarColumn(bar_width=None), TextColumn("{task.percentage:>3.0f}%"),
                   TextColumn("{task.fields[speed_text]}", markup=False), TimeRemainingColumn())
        with Progress(*columns, console=console) as progress:
            add = progress.add_task
            progress.add_task = lambda *a, **kw: add(*a, speed_text="", **kw)
            pool = ThreadPoolExecutor(max(1, min(jobs or 1, 8)))
            try:
                futures = [pool.submit(download_episode, season, n, targets[n], preferred, fast, mp4, progress, quality,
                                       names[n][1] if n in names else None) for n in numbers]
                while not all(f.done() for f in futures):
                    time.sleep(0.3)  # a plain wait cannot be interrupted on Windows
                good = sum(f.result() for f in futures)
                failed = ",".join(str(n) for n, f in zip(numbers, futures) if not f.result())
            except KeyboardInterrupt:
                STOP.set()
                raise
            finally:
                pool.shutdown(wait=True, cancel_futures=True)  # let workers delete their temp folders
    finally:
        for p in new:
            remove_if_empty(p)  # cancelled or all failed: leave nothing behind
    color = "green" if good == len(numbers) else "yellow"
    summary = f"{good} épisode(s) sur {len(numbers)} dans {folder}"
    if failed:
        summary += f"\nÉchecs : {failed}. Relancez avec ces numéros pour réessayer."
    console.print(Panel(escape(summary), title="Terminé", border_style=color))
    return 0 if good == len(numbers) else 1


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # old Windows consoles
    ap = argparse.ArgumentParser(description="Télécharge des épisodes d'anime.")
    ap.add_argument("query", nargs="?", help="nom de l'anime ou lien")
    ap.add_argument("-e", "--episodes", help="ex : 1-5,8 ou all (sans les questions)")
    ap.add_argument("--latest", action="store_true", help="dernier épisode seulement")
    ap.add_argument("-o", "--output", help="dossier d'enregistrement")
    ap.add_argument("-s", "--source", help="lecteur préféré, ex : ansembed, vidmoly")
    ap.add_argument("-j", "--jobs", type=int, help="épisodes en même temps (1-8)")
    ap.add_argument("--fast", action="store_true", help="plus de connexions (aria2c si installé)")
    ap.add_argument("-q", "--quality", type=int, choices=[1080, 720, 480], help="hauteur maximale de la vidéo")
    ap.add_argument("--mp4", action="store_true", help="convertir en mp4 (ffmpeg)")
    ap.add_argument("--guide", action="store_true", help="afficher le guide")
    args = ap.parse_args()

    sites = load_sites()
    config = load_config()
    console.print(Panel(", ".join(s.NAME for s in sites), title="[bold cyan]Anime Downloader[/]",
                        subtitle="b = retour, Ctrl+C = quitter", border_style="cyan", padding=(1, 2)))
    if args.guide or not config.get("seen_guide"):
        console.print(GUIDE)
        config["seen_guide"] = True
        save_config(config)
    guided = not args.query and not args.episodes
    try:
        while True:
            try:
                code = session(args, config, sites)
            except Back:
                go_back()
                continue
            except SiteError as e:
                error(str(e))
                code = 1
            except EOFError:
                raise
            except Exception as e:  # a site changed its pages: say so instead of a traceback
                error(f"Problème inattendu ({type(e).__name__} : {e}). Le site a peut-être changé.")
                code = 1
            console.quiet = False
            HISTORY.clear()
            REPLAY.clear()
            if not guided or not Prompt.ask("\n Un autre anime ?", choices=["o", "n"], default="n") == "o":
                return code
    except (KeyboardInterrupt, EOFError):
        warn("Arrêté.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
