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
from sites import Season, SiteError, get, load_sites

CONFIG = Path.home() / ".anime_dl.json"
console = Console()
STOP = threading.Event()  # set by Ctrl+C

GUIDE = """[bold cyan]Welcome![/] Four steps:

  1. Pick in the menu: new releases, search (name or pasted URL), or settings.
  2. Pick the result, then the season and language.
  3. Pick episodes: [bold]3[/], [bold]1-5[/], [bold]1,4,7-9[/] or [bold]all[/].
  4. Pick a video source (or Enter for automatic) and a folder.
Extras: [bold]-j 3[/] several episodes at once, [bold]--fast[/] heavy downloads, [bold]--mp4[/] convert.
Press Ctrl+C to quit at any time. Only download what you are allowed to.
"""


def info(msg):
    console.print(f"[cyan]>[/] {escape(msg)}")


def ok(msg):
    console.print(f"[green]OK[/] {escape(msg)}")


def warn(msg):
    console.print(f"[yellow]![/] {escape(msg)}")


def error(msg):
    console.print(f"[bold red]Error:[/] {escape(msg)}")


def load_config():
    try:
        return json.loads(CONFIG.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(config):
    try:
        CONFIG.write_text(json.dumps(config), "utf-8")
    except OSError as e:
        warn(f"Could not save settings: {e}")


def parse_episodes(text, available):
    """'1-3,7' or 'all' -> sorted episode numbers that exist."""
    if text.strip().lower() == "all":
        return list(available)
    wanted = set()
    for part in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?", part)
        if not m or float(m[2] or m[1]) < float(m[1]):
            raise ValueError(f"'{part}' is not a number or a range like 2-5")
        wanted.update(n for n in available if float(m[1]) <= n <= float(m[2] or m[1]))
    if not wanted:
        raise ValueError("none of these episodes exist")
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
        warn("ffmpeg not found, keeping the original file. Install: winget install ffmpeg | "
             "brew install ffmpeg | sudo apt install ffmpeg")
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
    warn(f"Conversion failed, kept {path.name}")
    return path


def video_format(quality):
    """Original audio first. 'height<=?' also accepts streams that do not say their height."""
    cap = f"[height<=?{quality}]" if quality else ""
    best = f"bv*{cap}+ba[language=ja]/bv*{cap}+ba/b{cap}"
    return best + ("/bv*+ba/b" if cap else "")  # nothing small enough: take what exists


def fetch_one(url, referer, work, fast, hook, quality=None):
    if players.host(url) in FILEMOON:
        raise RuntimeError("Filemoon blocks downloaders, try another source")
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
        raise RuntimeError("downloaded file is empty or too small")
    if len(files) > 1:
        raise RuntimeError("audio and video arrived separately: install ffmpeg")
    path = fix_extension(files[0])
    if shutil.which("ffmpeg") and not playable(path):
        raise RuntimeError("downloaded video does not play")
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
            warn(f"Subtitles {lang} not saved: {e}")
    if not saved:
        warn(f"{tag} subtitles: none")
    else:
        found = ", ".join(dict.fromkeys(saved))
        (info if "fr" in saved else warn)(f"{tag} subtitles: {found}" + ("" if "fr" in saved else " (no French)"))


def download_episode(season, number, folder, preferred, fast, mp4, progress, quality=None, name=None):
    tag = f"E{str(number).zfill(2)}"
    name = name or safe_name(season.title, f" - {tag}")
    done = [f for f in folder.glob("*") if f.stem == name and f.suffix in (".mp4", ".mkv", ".webm", ".ts")]
    if done:
        ok(f"{tag} already there, skipped: {done[0].name}")
        return True
    task = progress.add_task(f"{tag} finding sources", total=100)
    try:
        urls = order_sources(season.sources(number), preferred)
        if not urls:
            error(f"{tag}: the site lists no video source.")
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
                        progress.update(task, description=f"{tag} converting")
                        got = to_mp4(got)
                    final = folder / (name + got.suffix)
                    shutil.move(got, final)
                except KeyboardInterrupt:
                    return False
                except Exception as e:
                    reason = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).splitlines()[0][:150] if str(e) else type(e).__name__
                    if "anti-bot" in str(e) or "Cloudflare" in str(e):  # yt-dlp's wording
                        reason = "this player blocks programs (Cloudflare check), try another source"
                    warn(f"{label} failed: {reason}")
                    continue
            finally:
                gc.collect()  # closes files an interrupted download left open (Windows)
                shutil.rmtree(work, ignore_errors=True)
            ok(f"Saved {final}")
            if season.subtitles:
                save_subtitles(season, number, folder / name)
            return True
        error(f"{tag}: all {len(urls)} sources failed. Try again later or another language.")
        return False
    except SiteError as e:
        error(f"{tag}: {e}")
        return False
    except Exception as e:
        error(f"{tag}: {type(e).__name__}: {e}")
        return False
    finally:
        progress.remove_task(task)


def step(title):
    console.print()
    console.rule(f"[bold magenta]{title}", style="magenta", align="left")


PAGE = 15


def pick(title, labels, headers=None):
    """labels: strings, or tuples shown as the columns named by headers."""
    step(title)
    shown = 0

    def show_next():
        nonlocal shown
        table = Table(box=box.ROUNDED if headers else box.SIMPLE, show_header=bool(headers),
                      header_style="bold magenta", pad_edge=bool(headers))
        table.add_column("#", justify="right", style="bold cyan")
        for name in headers or [""]:
            table.add_column(name)
        for i in range(shown, min(shown + PAGE, len(labels))):
            cells = labels[i] if headers else (labels[i],)
            table.add_row(str(i + 1), *(c if isinstance(c, Text) else escape(c) for c in cells))
        console.print(table)
        shown = min(shown + PAGE, len(labels))
        if shown < len(labels):
            console.print(f"[dim]{len(labels) - shown} more: type m[/]")

    show_next()
    while True:
        answer = Prompt.ask(title, default="1").strip().lower()
        if answer == "m" and shown < len(labels):
            show_next()
        elif answer.isdigit() and 1 <= int(answer) <= len(labels):
            return int(answer) - 1
        else:
            warn(f"Type a number from 1 to {len(labels)}.")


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
    return re.sub(r"\(.*?\)|\[.*?\]|\b(saison|season|vostfr|vf)\b.*", "", title, flags=re.I).strip(" -:")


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


SETTINGS = {"folder": "Save into", "quality": "Quality", "jobs": "Episodes at once", "fast": "Fast mode",
            "mp4": "Convert to mp4", "tvdb": "TVDB names", "english": "English titles"}


def setting(config, key):
    defaults = {"folder": str(Path.home() / "Videos" / "Anime"), "quality": "best", "jobs": "2",
                "fast": False, "mp4": True, "tvdb": True, "english": True}
    return config.get(key, defaults[key])


def settings_menu(config):
    """Defaults offered by the questions, kept in the config file."""
    keys = list(SETTINGS)
    while True:
        shown = [setting(config, k) for k in keys]
        rows = [f"{SETTINGS[k]}: {('yes' if v else 'no') if isinstance(v, bool) else v}" for k, v in zip(keys, shown)]
        i = pick("Settings", ["back"] + rows)
        if not i:
            return
        key, value = keys[i - 1], shown[i - 1]
        if isinstance(value, bool):
            config[key] = not value
        elif key == "folder":
            config[key] = Prompt.ask(SETTINGS[key], default=value).strip() or value
        else:
            choices = ["best", "1080", "720", "480"] if key == "quality" else ["1", "2", "3", "4"]
            config[key] = Prompt.ask(SETTINGS[key], choices=choices, default=value)
        save_config(config)


def main_menu(config):
    """-> None for the new releases, else what to search or the pasted link."""
    while True:
        choice = pick("Menu", ["New releases", "Search, or paste a link", "Settings"])
        if choice == 0:
            return None
        if choice == 2:
            settings_menu(config)
            continue
        query = Prompt.ask("[bold]Anime name or URL[/]", default="", show_default=False).strip()
        if query:
            return query


def pick_from(results, title="Which one"):
    """results: [(site, title, url)] -> the chosen (site, url)."""
    rows = []
    english = anilist.english_titles([name for _, name, _ in results]) if setting(load_config(), "english") else {}
    for site, name, _ in results:
        lang = language(site, name)
        rows.append((f"{name} ({english[name]})" if name in english else name, Text(lang, style=LANGUAGE_COLORS.get(lang, "")), site.NAME))
    i = pick(title, rows, ["Title", "Language", "Site"])
    return results[i][0], results[i][2]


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
    """Name or URL -> (site, url)."""
    if "://" in query:
        for site in sites:
            if site.match(query):
                return site, query
        if players.host(query) in PLAYER_HOSTS | FILEMOON or re.search(r"/(e|embed)[/-]", query):
            return PlayerLink, query
        raise SiteError("This URL is not from a supported site (" + ", ".join(s.NAME for s in sites)
                        + ") or a video player.")
    results = search_all(query, sites)
    if not results:
        raise SiteError(f"Nothing found for '{query}'. Check the spelling, or paste the URL.")
    group = lambda r: getattr(r[0], "GROUP", "VF / VOSTFR")
    seen = {}
    rank = [seen.setdefault(r[0].NAME, []).append(r) or len(seen[r[0].NAME]) for r in results]
    # French first; then every site's best match before anyone's long tail
    results = [r for _, r in sorted(zip(rank, results), key=lambda x: (group(x[1]) != "VF / VOSTFR", x[0], x[1][0].NAME))]
    return pick_from(results)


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
    def ask(auth):
        found = tvdb.search(auth, re.sub(r"\s+[2-9]$", "", base_title(season.title)))
        if not found:
            warn("TVDB found no series: keeping the site's names.")
            return None
        i = pick("TVDB series", ["keep the site's names"] + [label for label, _, _ in found])
        if not i:
            return False
        label, series_id, series = found[i - 1]
        eps = tvdb.episodes(auth, series_id)
        sizes = {}
        for s, _ in eps:
            sizes[s] = sizes.get(s, 0) + 1
        info("TVDB seasons: " + ", ".join(f"{s} ({sizes[s]} ep.)" for s in sorted(sizes)))
        number = tvdb.season_number(season.title)
        answer = ""
        while not answer.isdigit() or int(answer) not in sizes:
            answer = Prompt.ask("TVDB season (0 keeps the site's names)", default=str(number) if number else None)
            answer = (answer or "").strip()
            if answer == "0":
                return False
        return [label, series_id, series, int(answer)], eps

    try:
        auth = tvdb.login(key)
        if known:
            choice, eps = known, tvdb.episodes(auth, known[1])
        else:
            asked = ask(auth)
            if not asked:
                return asked
            choice, eps = asked
        label, series_id, series, number = choice
        matched = tvdb.match_numbers(season.numbers, numbers, number, eps)
    except tvdb.TvdbError as e:
        if known:
            raise SiteError(f"{e} Nothing downloaded, to avoid saving episodes twice under other names.")
        warn(str(e))
        return None
    names = {}
    for n, (s, e, title) in matched.items():
        code = f" - S{s:02d}E{e:02d}"
        # short parts: Windows paths stop at 260 characters and the series name appears twice
        names[n] = (s, safe_name(series[:50], code + f" - {safe_name(title[:50])}" if title else code))
    if any(s != number or e != n for n, (s, e, _) in matched.items()):
        info("Episode numbers run across seasons: converted with TVDB absolute numbering.")
    missing = [str(n) for n in numbers if n not in names]
    if missing:
        warn(f"TVDB has no episode {', '.join(missing)}: site names used for these.")
    # Plex reads the {tvdb-ID} hint in the folder name
    return safe_name(label.removesuffix(" (?)")[:70], f" {{tvdb-{series_id}}}"), number, names, choice


def session(args, config, sites):
    query = args.query.strip() if args.query else main_menu(config)
    if query:
        site, url = find_url(query, sites)
    else:
        found = newest(sites)
        if not found:
            raise SiteError("No new release found on any site.")
        site, url = pick_from(found, "New releases")
    info(f"Loading from {site.NAME}...")
    options = site.choices(url)
    if options:
        url = options[pick("Season / language", [label for label, _ in options])][1]
    season = site.load(url)
    season.sources = lru_cache(maxsize=None)(season.sources)  # menu and download ask twice
    if not season.numbers:
        raise SiteError("No episode available for this season and language.")
    ok(f"{season.title}: {len(season.numbers)} episodes ({season.numbers[0]}-{season.numbers[-1]})")

    step("Episodes")
    default = ",".join(map(str, season.preselect)) or "all"
    while True:
        if args.latest:
            numbers = [max(season.numbers)]
            info(f"Latest episode: {numbers[0]}")
            break
        try:
            numbers = parse_episodes(args.episodes or Prompt.ask("Episodes", default=default), season.numbers)
            break
        except ValueError as e:
            warn(str(e))
            if args.episodes:
                return 1

    preferred = args.source
    if preferred is None and not args.episodes:
        hosts = list(dict.fromkeys(players.host(u) for u in order_sources(season.sources(numbers[0]), None)))
        if len(hosts) > 1:
            console.print("[green]green[/] works   [yellow]yellow[/] slow or unknown   [red]red[/] blocked or broken")
            i = pick("Video source", ["automatic"] + [host_label(h) for h in hosts])
            preferred = hosts[i - 1] if i else None

    chosen = args.output or (setting(config, "folder") if args.episodes else None)
    if not chosen:
        step("Options")
    folder = Path(chosen or Prompt.ask("Save into", default=setting(config, "folder"))).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        error(f"Cannot use this folder: {e}")
        return 1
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
            answer = Prompt.ask("Quality", choices=["best", "1080", "720", "480"], default=setting(config, "quality"))
            quality = None if answer == "best" else int(answer)
        if jobs is None and len(numbers) > 1:
            jobs = int(Prompt.ask("Episodes at once", choices=["1", "2", "3", "4"], default=setting(config, "jobs")))
        fast = fast or Confirm.ask("Fast mode (more connections)?", default=setting(config, "fast"))
        mp4 = mp4 or Confirm.ask("Convert to mp4?", default=setting(config, "mp4"))

    official = None
    key = config.get("tvdb_api_key")
    seen, remembered = f"{site.NAME}|{season.title}", config.get("tvdb_series", {})
    if key and not args.episodes:
        official = Confirm.ask("Use TVDB names?", default=setting(config, "tvdb")) and tvdb_names(season, numbers, key)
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
        step("Downloading")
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
    summary = f"{good}/{len(numbers)} episodes in {folder}"
    if failed:
        summary += f"\nFailed: {failed}. Run again with these numbers to retry."
    console.print(Panel(escape(summary), title="Done", border_style=color))
    return 0 if good == len(numbers) else 1


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # old Windows consoles
    ap = argparse.ArgumentParser(description="Download anime episodes.")
    ap.add_argument("query", nargs="?", help="anime name or page URL")
    ap.add_argument("-e", "--episodes", help="e.g. 1-5,8 or all (skips the questions)")
    ap.add_argument("--latest", action="store_true", help="only the last episode")
    ap.add_argument("-o", "--output", help="folder to save into")
    ap.add_argument("-s", "--source", help="preferred video host, e.g. ansembed, vidmoly")
    ap.add_argument("-j", "--jobs", type=int, help="episodes downloaded at once (1-8)")
    ap.add_argument("--fast", action="store_true", help="more parallel connections (aria2c used if installed)")
    ap.add_argument("-q", "--quality", type=int, choices=[1080, 720, 480], help="maximum video height (default: best)")
    ap.add_argument("--mp4", action="store_true", help="convert to mp4 (needs ffmpeg)")
    ap.add_argument("--guide", action="store_true", help="show the beginner guide")
    args = ap.parse_args()

    sites = load_sites()
    config = load_config()
    console.print(Panel(", ".join(s.NAME for s in sites), title="[bold cyan]Anime Downloader[/]",
                        subtitle="Ctrl+C to quit", border_style="cyan", padding=(1, 2)))
    if args.guide or not config.get("seen_guide"):
        console.print(GUIDE)
        config["seen_guide"] = True
        save_config(config)
    guided = not args.query and not args.episodes
    try:
        while True:
            try:
                code = session(args, config, sites)
            except SiteError as e:
                error(str(e))
                code = 1
            except EOFError:
                raise
            except Exception as e:  # a site changed its pages: say so instead of a traceback
                error(f"Unexpected problem ({type(e).__name__}: {e}). The site may have changed.")
                code = 1
            if not guided or not Confirm.ask("\nAnother anime?", default=False):
                return code
    except (KeyboardInterrupt, EOFError):
        warn("Stopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
