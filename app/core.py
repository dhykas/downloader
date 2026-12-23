"""Process-wide singletons."""
import shutil

from .config import Settings
from .db import DB
from .guard import RateLimiter, TTLCache
from .jobs import Broker, JobManager
from .render import Renderer

cfg = Settings()
for _d in (cfg.data_dir, cfg.tmp_dir, cfg.cookies_dir):
    _d.mkdir(parents=True, exist_ok=True)

db = DB(cfg.data_dir / "app.db")
broker = Broker()
render = Renderer(cfg)
manager = JobManager(db, cfg, broker, render)
cache = TTLCache()
limiter = RateLimiter()

DEFAULTS = {
    "default_mode": "video",
    "default_quality": "best",
    "default_container": "mp4",
    "default_audio_format": "best",
    "default_bitrate": "320",
    "default_delivery": "zip",
}


def get_defaults() -> dict:
    return {k.removeprefix("default_"): db.setting(k, v) for k, v in DEFAULTS.items()}


def max_items() -> int:
    try:
        return max(1, int(db.setting("max_playlist_items", cfg.max_playlist_items)))
    except ValueError:
        return cfg.max_playlist_items


def free_gb() -> float:
    return shutil.disk_usage(cfg.tmp_dir).free / 1e9


def disk_low() -> bool:
    # MIN_FREE_GB=0 turns the check off (some hosts report free space wrongly)
    return cfg.min_free_gb > 0 and free_gb() < cfg.min_free_gb
