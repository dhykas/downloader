"""Thin wrapper around the yt-dlp Python API: analyze links and download in best quality."""
from __future__ import annotations

import copy
import re
import shutil
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.common import PostProcessor

PLATFORMS = {
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com",),
    "facebook": ("facebook.com", "fb.watch", "fb.com"),
    "twitter": ("twitter.com", "x.com"),
}
COOKIE_PLATFORMS = (*PLATFORMS, "generic")
AUDIO_FORMATS = ("best", "m4a", "mp3", "opus", "flac", "wav")
BITRATES = ("320", "256", "192", "128")
GENERIC_HEIGHTS = [{"h": h, "size": None} for h in (2160, 1440, 1080, 720, 480, 360)]
VIDEO_SORT = ["res", "fps", "hdr:12", "vcodec", "acodec", "br"]
SKIP_EXT = {".part", ".ytdl", ".jpg", ".jpeg", ".png", ".webp", ".temp", ".json"}


class Collector:
    """yt-dlp logger that keeps the last lines for the job log."""

    def __init__(self):
        self.lines: deque[str] = deque(maxlen=200)

    def debug(self, msg):
        if not msg.startswith("[debug] "):
            self.lines.append(msg)

    info = debug

    def warning(self, msg):
        self.lines.append(f"WARNING: {msg}")

    def error(self, msg):
        self.lines.append(msg)

    def text(self) -> str:
        return "\n".join(self.lines)[-20000:]


class InjectMetaPP(PostProcessor):
    """Adds playlist fields (track number, album) so FFmpegMetadata writes them as tags."""

    def __init__(self, extra: dict):
        super().__init__(None)
        self.extra = extra

    def run(self, info):
        info.update({k: v for k, v in self.extra.items() if v is not None})
        return [], info


def platform_from_url(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for name, hosts in PLATFORMS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name
    return None


def thumb_of(e: dict) -> str | None:
    t = e.get("thumbnail")
    if not t and e.get("thumbnails"):
        t = e["thumbnails"][-1].get("url")
    return t


def _base(url: str, cookies_dir: Path, logger: Collector) -> dict:
    o = {
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "logger": logger,
        "socket_timeout": 30,
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "concurrent_fragment_downloads": 4,
    }
    cf = Path(cookies_dir) / f"{platform_from_url(url) or 'generic'}.txt"
    if cf.is_file():
        o["cookiefile"] = str(cf)
    return o


def _size(f: dict):
    return f.get("filesize") or f.get("filesize_approx")


def analyze(url: str, cookies_dir: Path, max_items: int) -> dict:
    opts = _base(url, cookies_dir, Collector()) | {
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlistend": max_items,
    }
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    page_url = info.get("webpage_url") or url
    if info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None:
        entries = [e for e in (info.get("entries") or []) if e]
        items = []
        for i, e in enumerate(entries[:max_items], 1):
            if e.get("_type") == "url" or not e.get("formats"):
                item_url, index = e.get("url") or e.get("webpage_url"), None
            else:  # fully resolved entry (e.g. a post with several videos): select it by index
                item_url, index = page_url, i
            if not item_url:
                continue
            items.append({
                "position": i,
                "url": item_url,
                "index": index,
                "title": e.get("title") or e.get("id") or item_url,
                "duration": e.get("duration"),
                "thumbnail": thumb_of(e),
            })
        total = info.get("playlist_count") or len(entries)
        return {
            "kind": "playlist",
            "url": page_url,
            "title": info.get("title") or "Playlist",
            "uploader": info.get("uploader") or info.get("channel"),
            "platform": info.get("extractor_key"),
            "thumbnail": thumb_of(info) or (items[0]["thumbnail"] if items else None),
            "total": max(total, len(items)),
            "entries": items,
            "truncated": total > len(items),
        }

    fmts = info.get("formats") or []
    video = [f for f in fmts if f.get("vcodec") != "none" and f.get("height")]
    audio = [f for f in fmts if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio = max((_size(f) or 0 for f in audio), default=0)
    heights = []
    for h in sorted({f["height"] for f in video}, reverse=True):
        vs = max((_size(f) or 0 for f in video if f["height"] == h), default=0)
        heights.append({"h": h, "size": (vs + best_audio) if vs else None})
    return {
        "kind": "single",
        "url": page_url,
        "title": info.get("title") or page_url,
        "uploader": info.get("uploader") or info.get("channel"),
        "platform": info.get("extractor_key"),
        "duration": info.get("duration"),
        "thumbnail": thumb_of(info),
        "heights": heights,
        "audio_size": best_audio or None,
        "has_video": bool(video) or not audio,
        # Kept so the download can skip a second extraction (and, on YouTube, a second
        # JavaScript challenge run). Same path as yt-dlp's --load-info-json.
        "_info": YoutubeDL.sanitize_info(info),
    }


def _find_output(tmpdir: Path, info: dict) -> Path | None:
    for d in reversed(info.get("requested_downloads") or []):
        p = d.get("filepath")
        if p and Path(p).is_file():
            return Path(p)
    files = [f for f in tmpdir.rglob("*") if f.is_file() and f.suffix.lower() not in SKIP_EXT]
    return max(files, key=lambda f: f.stat().st_size, default=None)


def download(url, mode, o, tmpdir: Path, cookies_dir: Path, logger: Collector,
             progress_hook, pp_hook, extra=None, thumbs=True, sleep=False, item_index=None, info=None):
    """Download one item. With `info` (from analyze), the link is not extracted again."""
    opts = _base(url, cookies_dir, logger)
    opts.update({
        "outtmpl": "%(title).150B.%(ext)s",
        "paths": {"home": str(tmpdir), "temp": str(tmpdir)},
        "noplaylist": item_index is None,
        "windowsfilenames": True,
        "overwrites": True,
        "continuedl": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [pp_hook],
    })
    if item_index:
        opts["playlist_items"] = str(item_index)
    if sleep:
        opts.update(sleep_interval=1, max_sleep_interval=3)

    pps = []
    if mode == "video":
        q = str(o.get("quality") or "best")
        cont = o.get("container") or "mp4"
        sort = list(VIDEO_SORT)
        if q.isdigit():
            sort[0] = f"res:{q}"  # prefer <= q, fall back to the closest available
        opts["format"] = "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b" if cont == "mp4" else "bv*+ba/b"
        opts["format_sort"] = sort
        opts["merge_output_format"] = cont
    else:
        codec = o.get("audio_format") or "best"
        opts["format"] = "ba/b"
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": codec}
        if codec in ("mp3", "m4a", "opus"):
            pp["preferredquality"] = str(o.get("bitrate") or 320)
        pps.append(pp)
        if codec == "wav":
            thumbs = False
    pps.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": mode == "video"})
    if thumbs:
        opts["writethumbnail"] = True
        pps.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
        pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
    opts["postprocessors"] = pps

    with YoutubeDL(opts) as ydl:
        if extra:
            ydl.add_post_processor(InjectMetaPP(extra), when="pre_process")
        if info is not None:
            info = ydl.process_ie_result(copy.deepcopy(info), download=True)
        else:
            info = ydl.extract_info(url, download=True)
    if info.get("entries"):
        info = next((e for e in info["entries"] if e), info)

    tmpdir = Path(tmpdir)
    path = _find_output(tmpdir, info)
    if not path:
        raise RuntimeError("Download finished but no file was produced.")
    for f in tmpdir.iterdir():  # keep only the final file
        if f != path:
            shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink(missing_ok=True)
    return path, info


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def friendly(msg: str) -> str:
    m = msg.lower()
    if "http error 403" in m or "http error 410" in m:
        return "The platform refused the download (HTTP 403). Try again in a minute, or upload cookies in Settings."
    if "no space left" in m or "errno 28" in m or "disk quota" in m:
        return "The server ran out of disk space. Try a lower quality or a shorter video."
    if "confirm you" in m and "bot" in m:
        return "The platform is blocking this server (bot check). Upload cookies in Settings or update yt-dlp."
    if "unsupported url" in m:
        return "This site or link is not supported."
    if "private" in m:
        return "This content is private."
    if "age" in m and ("restrict" in m or "confirm your age" in m or "inappropriate" in m):
        return "Age-restricted content: upload cookies for this platform in Settings."
    if any(k in m for k in ("sign in", "log in", "login", "cookies", "rate-limit", "rate limit")):
        return "This content needs a login: upload cookies for this platform in Settings."
    if "geo" in m or "not available in your country" in m:
        return "Geo-blocked: not available from the server's country."
    if any(k in m for k in ("404", "not found", "unavailable", "has been removed", "does not exist")):
        return "Not found, removed or unavailable."
    clean = _ANSI.sub("", msg).replace("ERROR: ", "").strip()
    return clean[:300] or "Download failed."
