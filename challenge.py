"""FlareSolverr fallback: only used when a page answers like a bot check.

Nothing here runs on the normal path. GPL-3.0-or-later, like the rest.
"""
import html
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

URL = os.environ.get("FLARESOLVERR_URL", "http://localhost:8191/v1")
JAR = Path.home() / ".anime_dl_cookies.json"
TTL = 30 * 60
MARKS = ("Just a moment", "cf-chl", "__cf_chl", "Checking your browser", "Attention Required")

_cookies = {}
_down_until = 0.0


class FlareSolverrError(RuntimeError):
    pass


def est_challenge(r):
    """A bot check, not an ordinary error: the status alone does not say which."""
    if r.status_code not in (403, 503):
        return False
    if r.headers.get("cf-mitigated") == "challenge":
        return True
    head = r.text[:2000]
    return any(m in head for m in MARKS)


def conteneur_disponible():
    """Cheap probe, remembered a minute so a stopped container costs nothing."""
    global _down_until
    if time.monotonic() < _down_until:
        return False
    try:
        r = requests.post(URL, json={"cmd": "sessions.list"}, timeout=5)
        available = r.status_code == 200 and r.json().get("status") == "ok"
    except (requests.RequestException, ValueError):
        available = False
    if not available:
        _down_until = time.monotonic() + 60
    return available


def resoudre(url, referer=""):
    """(html, userAgent). The UA must be reused: cf_clearance is bound to it."""
    try:
        r = requests.post(URL, json={"cmd": "request.get", "url": url, "maxTimeout": 60000}, timeout=80)
    except requests.RequestException as e:
        raise FlareSolverrError(f"FlareSolverr unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        raise FlareSolverrError("FlareSolverr sent no JSON")
    if data.get("status") != "ok":
        raise FlareSolverrError(data.get("message") or "challenge not solved")
    solution = data["solution"]
    _remember(url, solution.get("cookies") or [], solution.get("userAgent") or "")
    return _unwrap(solution["response"]), solution["userAgent"]


def _unwrap(page):
    """Chrome shows JSON and plain text inside <pre>: give callers the body itself."""
    m = re.match(r"\s*<html[^>]*><head>.*?</head><body><pre[^>]*>(.*?)</pre>", page, re.S)
    return html.unescape(m[1]) if m else page


def headers_pour(url, headers):
    """Reuse a solved check, so the next request does not need the browser again."""
    entry = _entry(url)
    if not entry or not entry["cookies"]:
        return headers
    cookie = "; ".join(f"{c['name']}={c['value']}" for c in entry["cookies"])
    return {**headers, "User-Agent": entry["ua"], "Cookie": cookie}


def recover(url, original, referer=""):
    """A 200 built from FlareSolverr, or the original response when it cannot help."""
    if not conteneur_disponible():
        return original
    url = getattr(original, "url", None) or url  # keeps the query string
    try:
        html, ua = resoudre(url, referer)
    except FlareSolverrError:
        return original
    r = requests.models.Response()
    r.status_code = 200
    r.url = url
    r.encoding = "utf-8"
    r._content = html.encode("utf-8", "replace")
    r.headers["User-Agent"] = ua
    return r


def _key(url):
    """eTLD+1: cf_clearance is only valid for the domain that issued it."""
    parts = urlsplit(url).hostname.split(".")
    return ".".join(parts[-2:]) if len(parts) > 1 else url


def _load():
    if not _cookies:
        try:
            _cookies.update(json.loads(JAR.read_text("utf-8")))
        except (OSError, ValueError):
            pass
    return _cookies


def _remember(url, cookies, ua):
    jar = _load()
    jar[_key(url)] = {"cookies": cookies, "ua": ua, "at": time.time()}
    try:
        tmp = JAR.with_suffix(".tmp")
        tmp.write_text(json.dumps(jar), "utf-8")
        os.replace(tmp, JAR)
    except OSError:
        pass


def _entry(url):
    entry = _load().get(_key(url))
    return entry if entry and time.time() - entry["at"] <= TTL else None


def ua_pour(url):
    entry = _entry(url)
    return entry["ua"] if entry else None


def cookiefile_pour(url, folder):
    """Netscape jar for yt-dlp, written in the temp folder so it is cleaned with it."""
    entry = _entry(url)
    if not entry or not entry["cookies"]:
        return None
    path = folder / "cookies.txt"
    lines = ["# Netscape HTTP Cookie File"]
    for c in entry["cookies"]:
        domain = c.get("domain") or ""
        lines.append("\t".join([domain, "TRUE" if domain.startswith(".") else "FALSE",
                                c.get("path") or "/", "TRUE" if c.get("secure") else "FALSE",
                                str(int(c.get("expiry") or 0)), c.get("name", ""), c.get("value", "")]))
    path.write_text("\n".join(lines) + "\n", "utf-8")
    return path