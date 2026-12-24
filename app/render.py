import time
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

TEMPLATES = Path(__file__).parent / "templates"

LABELS = {
    "queued": "Queued", "downloading": "Downloading", "processing": "Processing",
    "ready": "Ready", "delivered": "Saved", "failed": "Failed", "canceled": "Canceled",
    "expired": "Expired", "running": "Running", "done": "Done", "partial": "Partly done",
}
MODE_ICONS = {"video": "video", "audio": "music", "image": "image"}

# One stroke icon set (24px grid, 2px stroke, round joins), drawn for this app.
ICONS = {
    "paste": '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>',
    "download": '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
    "video": '<rect x="2" y="6" width="14" height="12" rx="2"/><path d="m22 8-6 4 6 4z"/>',
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>',
    "list": '<path d="M3 6h12M3 12h12M3 18h8"/><path d="m16 14 5 3.5-5 3.5z"/>',
    "zip": '<rect x="3" y="3" width="18" height="5" rx="1"/><path d="M5 8v11a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/>',
    "files": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    "x": '<path d="M18 6 6 18M6 6l12 12"/>',
    "retry": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "trash": '<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="m19 6-1 14H6L5 6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    "lock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
    "zap": '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
}


def icon(name: str, cls: str = "") -> Markup:
    return Markup(f'<svg class="i {cls}" viewBox="0 0 24 24" aria-hidden="true">{ICONS.get(name, "")}</svg>')
AUDIO_LABELS = {"best": "Original best", "m4a": "M4A", "mp3": "MP3", "opus": "Opus", "flac": "FLAC", "wav": "WAV"}


def fmt_size(n):
    if not n:
        return ""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def fmt_duration(s):
    if not s:
        return ""
    s = int(s)
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def summary(mode, o):
    o = o or {}
    if mode == "image":
        return "Photos" if not o.get("ext") else f"{'Video' if o.get('is_video') else 'Photo'} · {o['ext'].upper()}"
    if mode == "video":
        q = str(o.get("quality") or "best")
        return f"Video · {'Best' if q == 'best' else q + 'p'} · {(o.get('container') or 'mp4').upper()}"
    af = o.get("audio_format") or "best"
    br = f" {o.get('bitrate')}k" if af in ("mp3", "m4a", "opus") else ""
    return f"Audio · {AUDIO_LABELS.get(af, af)}{br}"


class Renderer:
    def __init__(self, cfg):
        self.env = Environment(
            loader=FileSystemLoader(str(TEMPLATES)),
            autoescape=select_autoescape(["html"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.globals.update(base=cfg.base_path, settings_url=f"{cfg.base_path}/{cfg.settings_path}",
                                v=int(time.time()),  # cache-buster for static files
                                icon=icon, mode_icon=lambda m: MODE_ICONS.get(m, "files"))
        self.env.filters.update(size=fmt_size, duration=fmt_duration, summary=summary,
                                label=lambda s: LABELS.get(s, s))

    def render(self, name, **ctx) -> str:
        return self.env.get_template(name).render(**ctx)

    def job(self, job, live=None, group=None) -> str:
        if group:
            return self.render("partials/job_row.html", job=job, live=live, group_zip=group["delivery"] == "zip")
        return self.render("partials/job_inner.html", job=job, live=live)

    def group_head(self, group, counts) -> str:
        return self.render("partials/group_head.html", group=group, counts=counts)
