"""Turn a player page into something yt-dlp can download.

Hosts yt-dlp already handles (vidmoly, ansembed, ...) go straight through.
"""
import base64
import json
import re
from urllib.parse import urljoin, urlparse

import requests

from sites import UA

FILEMOON = {"bysedikamoum", "bysesukior", "filemoon", "mfw09"}


def _page(url, referer):
    r = requests.get(url, headers={"User-Agent": UA, "Referer": referer}, timeout=20)
    r.raise_for_status()
    return r


VIDHIDE = {"bingezove", "minochinos", "callistanise"}  # same player software, rotating domains


def host(url):
    parts = urlparse(url).netloc.split(".")
    return parts[-2].lower() if len(parts) > 1 else url


def gupload_decode(html):
    """The player config is base64 XORed with a fixed key."""
    m = re.search(r"_cfg = _dp\('[0-9a-f]+~([^']+)'\)", html)
    if not m:
        return None
    raw = base64.b64decode(m[1].replace("\\/", "/"))
    key = b"G7#kP!2qZxV9mRwL"
    return json.loads(bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))).get("videoUrl")


def unpack(text):
    """Undo the common eval(function(p,a,c,k,e,d)...) JavaScript packer."""
    m = re.search(r"\}\('(.*)',\s*(\d+),\s*(\d+),\s*'(.*?)'\.split\('\|'\)", text, re.S)
    if not m:
        return text
    body, base, words = m[1], int(m[2]), m[4].split("|")
    digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

    def value(token):
        n = 0
        for c in token:
            if c not in digits[:base]:
                return None
            n = n * base + digits.index(c)
        return n

    def swap(t):
        n = value(t[0])
        return words[n] if n is not None and n < len(words) and words[n] else t[0]

    return re.sub(r"\b\w+\b", swap, body)


def voe_decode(payload):
    s = payload.translate(str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm"))
    for junk in ("@$", "^^", "~@", "%?", "*~", "!!", "#&"):
        s = s.replace(junk, "")
    s = base64.b64decode(s).decode()
    s = "".join(chr(ord(c) - 3) for c in s)[::-1]
    return json.loads(base64.b64decode(s))


def _find_stream(html):
    m = re.search(r'["\'](https?://[^"\'\s]+\.(?:m3u8|mp4)[^"\'\s]*)["\']', unpack(html))
    return m[1] if m else None


def vidhide_stream(html, page_url):
    """The stream sits in packed JavaScript, as a full address or a path on the player's host."""
    m = re.search(r"""["']((?:https?://|/)[^"'\s<>]+\.m3u8[^"'\s<>]*)["']""", unpack(html))
    return urljoin(page_url, m[1]) if m else None


def resolve(url, referer=""):
    """-> (url_to_download, referer). Falls back to the page itself for yt-dlp."""
    vk = re.search(r"vk\.com/video_ext\.php\?oid=(-?\d+)&id=(\d+)", url)
    if vk:  # yt-dlp reads the video page, not the embed player
        return f"https://vk.com/video{vk[1]}_{vk[2]}", referer
    try:
        if "gupload" in url:
            stream = gupload_decode(_page(url, referer).text)
            if stream:
                return stream, url
        elif "uqload" in url:
            # the embed only loads with the Referer of the site that shows it
            stream = _find_stream(_page(url, referer or url).text)
            if stream:
                return stream, url
        elif host(url) in VIDHIDE:
            r = _page(url, referer)
            stream = vidhide_stream(r.text, r.url)
            if stream:
                return stream, r.url
        elif re.search(r"/e/", url):
            r = _page(url, referer)
            jump = re.search(r"window\.location\.href\s*=\s*'(https?://[^']+)'", r.text)
            if jump:
                r = _page(jump[1], url)
            payload = re.search(r'<script type="application/json">\s*(\[.*?\])\s*</script>', r.text, re.S)
            if payload:  # VOE
                info = voe_decode(json.loads(payload[1])[0])
                stream = info.get("source") or info.get("direct_access_url")
                if stream:
                    return stream, r.url
    except Exception:
        pass  # let yt-dlp try; it reports a readable error
    return url, referer