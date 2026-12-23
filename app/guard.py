"""Abuse protection without login: rate limits, SSRF guard, short-lived analysis cache."""
import ipaddress
import secrets
import socket
import threading
import time
from collections import OrderedDict, defaultdict, deque
from urllib.parse import urlparse


class RateLimiter:
    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def hit(self, key: str, limit: int, window: float) -> bool:
        """Record one hit; False if the limit for the window is already reached."""
        if limit <= 0:
            return True
        now = time.monotonic()
        with self.lock:
            dq = self.hits[key]
            while dq and dq[0] <= now - window:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True


def check_url(url: str) -> str:
    url = url.strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Paste a full link starting with http:// or https://")
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except socket.gaierror:
        raise ValueError("That domain does not exist.") from None
    for *_, sa in infos:
        ip = ipaddress.ip_address(str(sa[0]).split("%")[0])
        if not ip.is_global:
            raise ValueError("That address is not allowed.")
    return url


class TTLCache:
    """Keeps analysis results so the follow-up form only sends a token."""

    def __init__(self, ttl=1800, max_items=500):
        self.ttl, self.max = ttl, max_items
        self.d: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self.lock = threading.Lock()

    def put(self, value: dict) -> str:
        token = secrets.token_urlsafe(16)
        with self.lock:
            self.d[token] = (time.monotonic(), value)
            while len(self.d) > self.max:
                self.d.popitem(last=False)
        return token

    def get(self, token: str):
        with self.lock:
            item = self.d.get(token)
        if not item or time.monotonic() - item[0] > self.ttl:
            return None
        return item[1]
