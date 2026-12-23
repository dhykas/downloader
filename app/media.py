"""Photo posts (TikTok slideshows, Instagram carousels, X images…) via gallery-dl.

gallery-dl lists the files of a post; the chosen ones are then fetched straight
from the platform's CDN, one job per file.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .guard import check_url
from .ytdl import platform_from_url

IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif", "heic", "avif"}
VIDEO_EXT = {"mp4", "mov", "webm", "m4v"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SHORT_HOSTS = {"vm.tiktok.com", "vt.tiktok.com"}
# Links that are usually photo posts: ask gallery-dl first.
PHOTO_FIRST = re.compile(r"tiktok\.com/(@[^/]+/photo/|t/)|instagram\.com/(p|[^/]+/p)/", re.I)


class NoImages(Exception):
    pass


def resolve_short(url: str) -> str:
    """vm.tiktok.com/xyz → the full link, so we can tell photo posts from videos."""
    if (urlparse(url).hostname or "").lower() not in SHORT_HOSTS:
        return url
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.geturl() or url
    except Exception:  # noqa: BLE001
        return url


def photo_first(url: str) -> bool:
    return bool(PHOTO_FIRST.search(url))


def _kind(url: str, meta: dict) -> str | None:
    t = meta.get("type")
    if t in ("image", "photo"):
        return "image"
    if t == "video":
        return "video"
    if t == "audio":
        return None
    ext = (meta.get("extension") or Path(urlparse(url).path).suffix.lstrip(".")).lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return None


def analyze(url: str, cookies_dir: Path, max_items: int) -> dict:
    """Return an 'images' analysis, or raise NoImages if the post has no pictures."""
    cmd = [sys.executable, "-m", "gallery_dl", "-j", "--range", f"1-{max_items}"]
    cf = Path(cookies_dir) / f"{platform_from_url(url) or 'generic'}.txt"
    if cf.is_file():
        cmd += ["--cookies", str(cf)]
    try:
        r = subprocess.run(cmd + [url], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        data = json.loads(r.stdout or "[]")
    except (subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        raise NoImages(str(e)) from None

    title = uploader = None
    entries, err = [], None
    for msg in data:
        if not isinstance(msg, list) or not msg:
            continue
        if msg[0] == 2 and isinstance(msg[1], dict):  # directory/post metadata
            m = msg[1]
            title = title or m.get("desc") or m.get("description") or m.get("content") or m.get("title")
            a = m.get("author") or m.get("user") or m.get("owner") or {}
            uploader = uploader or (a.get("nickname") or a.get("name") or a.get("username")
                                    if isinstance(a, dict) else str(a)) or m.get("username")
        elif msg[0] == 3 and len(msg) > 2 and isinstance(msg[2], dict):
            murl, meta = msg[1], msg[2]
            kind = _kind(murl, meta)
            if not kind or not murl.startswith(("http://", "https://")):
                continue
            ext = (meta.get("extension") or ("jpg" if kind == "image" else "mp4")).lower()
            entries.append({
                "position": len(entries) + 1,
                "media_url": murl,
                "ext": "jpg" if ext == "jpeg" else ext,
                "is_video": kind == "video",
                "width": meta.get("width"),
                "height": meta.get("height"),
            })
        elif msg[0] == -1 and isinstance(msg[1], dict):  # extractor error
            err = msg[1].get("message")

    if not any(not e["is_video"] for e in entries):
        raise NoImages(err or (r.stderr or "")[-300:] or "no images")
    title = " ".join((title or "").split())[:150] or "Photos"
    return {
        "kind": "images",
        "url": url,
        "title": title,
        "uploader": uploader,
        "platform": (platform_from_url(url) or urlparse(url).hostname or "").title(),
        "thumbnail": next((e["media_url"] for e in entries if not e["is_video"]), None),
        "entries": entries,
    }


def download(media_url: str, dest: Path, progress, chunk: int = 256 * 1024) -> Path:
    """Fetch one file from the CDN. progress(done, total) may raise to cancel."""
    check_url(media_url)  # SSRF guard: public hosts only
    req = urllib.request.Request(media_url, headers={"User-Agent": UA, "Accept": "*/*"})
    part = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0) or None
        done = 0
        while True:
            buf = r.read(chunk)
            if not buf:
                break
            f.write(buf)
            done += len(buf)
            progress(done, total)
    part.replace(dest)
    return dest
