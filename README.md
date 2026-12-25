# anime-dl

Download anime episodes from Anime-Sama, FRAnime, VoirAnime (voiranime.rip), VoirAnime.cx, French-Anime, AnimesUltra, AniZone (original audio, subtitles saved beside the video), Vostfree and AnimeVOST (animevost.fr) from the terminal. The menu offers new releases, search (or a pasted link) and settings; --latest takes only the last episode. English titles (from AniList) are shown in parentheses.
Only download what you have the right to: these sites may host unlicensed content.

## Install

Needs Python 3.11+ (3.10 works but yt-dlp deprecates it). ffmpeg is strongly recommended (mp4 conversion, clean video files).

| OS | ffmpeg |
|----|--------|
| Windows | `winget install ffmpeg` |
| macOS | `brew install ffmpeg` |
| Linux | `sudo apt install ffmpeg` |

```
python -m pip install -r requirements.txt
python anime_dl.py
```

Use `python3` on macOS and Linux.

## Usage

```
python anime_dl.py                       # guided mode
python anime_dl.py "frieren"             # search
python anime_dl.py <URL> -e 1-5 -j 3 --mp4 -o ~/Anime
```

| Option | Effect |
|--------|--------|
| `-e` | episodes (`3`, `1-5`, `1,4`, `all`); skips the download questions (your settings apply); a search or a season choice still asks |
| `-o` | output folder |
| `-s` | preferred host (`ansembed`, `vidmoly`, ...); others remain fallbacks |
| `-j` | episodes at once |
| `--fast` | more connections; uses `aria2c` for plain mp4 files if installed |
| `--mp4` | convert to mp4 |
| `--guide` | show the first-run guide again |

Without `--mp4`, streamed videos are saved as `.ts` (VLC plays them).

If a source fails, the next one of the same language is tried. Existing episodes are skipped.

## Site notes

- `-q 720` (or 1080, 480) limits the video height for smaller files. In guided mode the app asks, then offers another anime.
- Each anime gets its own folder inside the one you choose. If nothing gets downloaded (Ctrl+C, failures), that new folder is removed.
- TVDB names (chosen in guided mode, then reused by `-e` for the same season): put `tvdb_api_key` in `~/.anime_dl.json` to save as `Series (Year) {tvdb-ID}/Season 01/Series - S01E01 - Title`, the layout Plex and Jellyfin expect. Continuous numbering (One Piece 1100) is converted to the right season.
- You can also paste a video player address (the iframe link) copied from your browser.
- Sibnet sources are ignored: the host no longer works.
- Filemoon (and clones) demands captcha/proof-of-work, so it is tried last and refused with a message asking for another source.
- VK works but is throttled (about 250 KB/s when tested), so it is tried last too.
- **Anime-Sama** changes domain often. Set `ANIME_SAMA_DOMAIN=new.domain` if it moved.
- **FRAnime** limits request rates. Ask for fewer episodes if it reports throttling.

## Licence and credits

GPL-3.0-or-later. The site API and player decoding logic is adapted from
[SertraFurr/FrenchAnime-Downloader](https://github.com/SertraFurr/FrenchAnime-Downloader) (GPL).

## Add a site

Create `sites/mysite.py`. It is found automatically.

```python
from . import Season, get

NAME = "MySite"

def match(url):
    return "mysite.com" in url

def search(query):
    return [("Title", "https://mysite.com/anime/title")]

def choices(url):
    return []  # or [("Season 1 VF", url), ...]

def load(url):
    def sources(number):
        return ["https://player.example/embed/abc"]  # best first
    return Season("Title S1", [1, 2, 3], sources)
```

Raise `SiteError("message")` for errors the user should read. A new video host that
`yt-dlp` cannot read goes in `players.py`.
