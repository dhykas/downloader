import time
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATES = Path(__file__).parent / "templates"

LABELS = {
    "queued": "Queued", "downloading": "Downloading", "processing": "Processing",
    "ready": "Ready", "delivered": "Delivered ✓", "failed": "Failed", "canceled": "Canceled",
    "expired": "Expired", "running": "Running", "done": "Done", "partial": "Partly done",
}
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
                                v=int(time.time()))  # cache-buster for static files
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
