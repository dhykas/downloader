"""Optional PIN lock (env PIN). The browser keeps a signed cookie for a year."""
import hashlib
import hmac
import secrets

from .core import cfg, db

COOKIE = "pin"
MAX_AGE = 365 * 86400


def enabled() -> bool:
    return bool(cfg.pin)


def _secret() -> str:
    s = db.setting("pin_secret", "")
    if not s:
        s = secrets.token_hex(32)
        db.set_setting("pin_secret", s)
    return s


def token() -> str:
    """Changes whenever the PIN changes, so a new PIN logs every browser out."""
    return hmac.new(_secret().encode(), cfg.pin.encode(), hashlib.sha256).hexdigest()


def ok(cookie_value: str | None) -> bool:
    return not enabled() or hmac.compare_digest(cookie_value or "", token())


def matches(entered: str) -> bool:
    return hmac.compare_digest(entered.strip().encode(), cfg.pin.encode())


def safe_next(nxt: str) -> str:
    """Only allow redirects back into this app."""
    base = cfg.base_path or ""
    if nxt.startswith(base + "/") and not nxt.startswith("//") and "\\" not in nxt:
        return nxt
    return base + "/"
