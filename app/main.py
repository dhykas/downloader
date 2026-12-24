import asyncio
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import pin, sweeper
from .core import broker, cfg, manager
from .web import router


class JsonFormatter(logging.Formatter):
    def format(self, r):
        d = {"t": self.formatTime(r), "lvl": r.levelname, "log": r.name, "msg": r.getMessage()}
        if r.exc_info:
            d["exc"] = self.formatException(r.exc_info)
        return json.dumps(d, ensure_ascii=False)


_h = logging.StreamHandler()
_h.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[_h], force=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    broker.loop = asyncio.get_running_loop()
    manager.recover()
    manager.start()
    task = asyncio.create_task(sweeper.run_forever())
    logging.getLogger("app").info("ready at %s/", cfg.base_path or "")
    yield
    task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
CID_RE = re.compile(r"[0-9a-f]{32}")


@app.middleware("http")
async def guard_and_client_id(request: Request, call_next):
    allowed = cfg.allowed_ip_list
    if allowed and (request.client.host if request.client else "") not in allowed:
        return PlainTextResponse("Not found", status_code=404)
    if pin.enabled() and not pin.ok(request.cookies.get(pin.COOKIE)):
        if (locked := pin_wall(request)) is not None:
            return locked
    cid = request.cookies.get("cid", "")
    new = not CID_RE.fullmatch(cid)
    if new:
        cid = uuid.uuid4().hex
    request.state.cid = cid
    resp = await call_next(request)
    if new:
        resp.set_cookie("cid", cid, max_age=365 * 86400, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https", path=cfg.base_path or "/")
    return resp


PIN_FREE = ("/static/", "/manifest.webmanifest", "/sw.js", "/pin")


def pin_wall(request: Request):
    """Send visitors without the PIN cookie to the PIN page (None = let through)."""
    base, path = cfg.base_path, request.url.path
    if base and not (path == base or path.startswith(base + "/")):
        return None  # outside the app: 404 / health / robots as usual
    rel = path[len(base):] or "/"
    if rel.startswith(PIN_FREE) or (not base and rel in ("/health", "/robots.txt")):
        return None
    nxt = path + (f"?{request.url.query}" if request.url.query else "")
    to = f"{base}/pin?next={quote(nxt, safe='')}"
    if request.headers.get("hx-request") == "true":
        return PlainTextResponse("PIN required", status_code=401, headers={"HX-Redirect": to})
    if request.method == "GET" and rel != "/events":
        return RedirectResponse(to, status_code=303)
    return PlainTextResponse("PIN required", status_code=401)


@app.get("/health")
def health():
    return JSONResponse({"ok": True})


@app.get("/robots.txt")
def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


class LongCache:
    """Static links carry ?v=<start time>, so browsers may keep them until the next deploy."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        versioned = scope["type"] == "http" and b"v=" in scope.get("query_string", b"")

        async def send_wrapper(msg):
            if versioned and msg["type"] == "http.response.start":
                msg.setdefault("headers", []).append((b"cache-control", b"public, max-age=31536000, immutable"))
            await send(msg)

        await self.app(scope, receive, send_wrapper)


app.include_router(router, prefix=cfg.base_path)
# Compress only CSS/JS here: media downloads and the event stream must pass through untouched.
app.mount(f"{cfg.base_path}/static",
          LongCache(GZipMiddleware(StaticFiles(directory=Path(__file__).parent / "static"), minimum_size=1000)),
          name="static")
