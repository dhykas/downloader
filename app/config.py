from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    domain: str = "localhost"
    base_path: str = ""  # e.g. "/k3x9p2m7q1ab" - the unlisted path the app lives under
    settings_path: str = "settings"  # secret sub-path for the settings page
    data_dir: Path = Path("data")
    tmp_path: Path | None = None  # env TMP_PATH; default <data_dir>/tmp
    # Settings-page "Update yt-dlp" button. Turn off on hosts that reset the
    # container filesystem on restart (the update would be lost).
    self_update: bool = True
    pin: str = ""  # env PIN: ask for this code once per browser; empty = no PIN
    rate_pin_per_10min: int = 5

    max_concurrent: int = 2
    max_playlist_items: int = 100
    max_queue: int = 200
    orphan_ttl_min: int = 30
    min_free_gb: float = 5.0
    allowed_ips: str = ""  # comma separated; empty = everyone

    rate_analyze_per_min: int = 10
    rate_jobs_per_hour: int = 30
    rate_playlists_per_hour: int = 2

    @field_validator("base_path")
    @classmethod
    def _norm_base(cls, v: str) -> str:
        v = v.strip().strip("/")
        return f"/{v}" if v else ""

    @field_validator("settings_path")
    @classmethod
    def _norm_settings(cls, v: str) -> str:
        return v.strip().strip("/") or "settings"

    @property
    def tmp_dir(self) -> Path:
        return self.tmp_path or self.data_dir / "tmp"

    @property
    def cookies_dir(self) -> Path:
        return self.data_dir / "cookies"

    @property
    def allowed_ip_list(self) -> set[str]:
        return {ip.strip() for ip in self.allowed_ips.split(",") if ip.strip()}
