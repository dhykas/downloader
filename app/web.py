import asyncio
import html
import os
import subprocess
import sys
import threading
import uuid
import zipfile
import re
from urllib.parse import quote, urlencode

import yt_dlp
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from zipstream import ZipStream

from . import media, pin, ytdl
from .core import broker, cache, cfg, db, disk_low, free_gb, get_defaults, limiter, manager, max_items, render
from .db import ACTIVE, ago_iso, now_iso
from .guard import check_url

router = APIRouter()
IN_DOCKER = os.environ.get("IN_DOCKER") == "1"


# ---------- helpers ----------
def ip_of(r: Request) -> str:
    return r.client.host if r.client else "-"


def htmx_only(r: Request):
    """Cheap CSRF protection: cross-site forms cannot send custom headers."""
    if r.headers.get("hx-request") != "true":
        raise HTTPException(400, "Bad request")


def flash(msg: str, status: int = 400) -> HTMLResponse:
    return HTMLResponse(render.render("partials/error.html", msg=msg), status_code=status,
                        headers={"HX-Retarget": "#flash", "HX-Reswap": "innerHTML"})


def html_page(name: str, http_status: int = 200, **ctx) -> HTMLResponse:
    return HTMLResponse(render.render(name, **ctx), status_code=http_status)


def admit(n: int):
    if disk_low():
        return flash(f"The server disk is almost full ({free_gb():.2f} GB free, "
                     f"MIN_FREE_GB is {cfg.min_free_gb}). Try again later.", 507)
    if manager.queue_size() + n > cfg.max_queue:
        return flash("The queue is full. Try again in a few minutes.", 503)
    return None


def content_disposition(name: str) -> str:
    ascii_name = name.encode("ascii", "ignore").decode().replace('"', "").strip() or "download"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


def parse_options(mode, quality, container, audio_format, bitrate) -> dict:
    if mode == "video":
        return {"quality": quality if quality == "best" or quality.isdigit() else "best",
                "container": container if container in ("mp4", "mkv") else "mp4"}
    if mode == "audio":
        return {"audio_format": audio_format if audio_format in ytdl.AUDIO_FORMATS else "best",
                "bitrate": bitrate if bitrate in ytdl.BITRATES else "320"}
    raise ValueError("Choose video or audio.")


def queue_items(cid: str) -> list[dict]:
    since = ago_iso(hours=24)
    jobs = db.all("SELECT * FROM jobs WHERE client_id=? AND group_id IS NULL AND created_at>=? "
                  "ORDER BY created_at DESC LIMIT 50", (cid, since))
    groups = db.all("SELECT * FROM groups WHERE client_id=? AND created_at>=? "
                    "ORDER BY created_at DESC LIMIT 20", (cid, since))
    items = [{"kind": "job", "job": j, "live": manager.live.get(j["id"]), "at": j["created_at"]} for j in jobs]
    for g in groups:
        items.append({"kind": "group", "group": g, "counts": db.group_counts(g["id"]), "at": g["created_at"],
                      "rows": [(j, manager.live.get(j["id"])) for j in db.group_jobs(g["id"])]})
    items.sort(key=lambda i: i["at"], reverse=True)
    return items


# ---------- main page ----------
@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    return html_page("index.html", items=queue_items(request.state.cid))


async def read_link(request: Request, url: str):
    """Shared by Fetch and the presets: returns (analysis, None) or (None, error response)."""
    if not limiter.hit(f"a:{ip_of(request)}", cfg.rate_analyze_per_min, 60):
        return None, flash("Too many links in a short time. Wait a minute.", 429)
    try:
        url = await run_in_threadpool(check_url, url)
        url = await run_in_threadpool(check_url, await run_in_threadpool(media.resolve_short, url))
    except ValueError as e:
        return None, flash(str(e))
    n = max_items()
    if media.photo_first(url):  # TikTok photo posts, Instagram posts: try the photo reader first
        try:
            return await run_in_threadpool(media.analyze, url, cfg.cookies_dir, n), None
        except media.NoImages:
            pass
    try:
        a = await run_in_threadpool(ytdl.analyze, url, cfg.cookies_dir, n)
    except Exception as e:  # noqa: BLE001 - no video here: maybe it's a photo post
        try:
            return await run_in_threadpool(media.analyze, url, cfg.cookies_dir, n), None
        except media.NoImages:
            return None, flash(ytdl.friendly(str(e)), 422)
    if a["kind"] == "playlist" and not a["entries"]:
        return None, flash("This playlist is empty or private.", 422)
    return a, None


def analysis_page(a: dict, defaults: dict) -> HTMLResponse:
    token = cache.put(a)
    if a["kind"] == "images":
        return html_page("partials/analysis_images.html", a=a, token=token, defaults=defaults)
    if a["kind"] == "playlist":
        return html_page("partials/analysis_playlist.html", a=a, token=token, defaults=defaults,
                         heights=ytdl.GENERIC_HEIGHTS, max_items=max_items())
    return html_page("partials/analysis_single.html", a=a, token=token, defaults=defaults,
                     heights=a["heights"])


@router.post("/analyze", response_class=HTMLResponse)
async def analyze(request: Request, url: str = Form(...)):
    htmx_only(request)
    a, err = await read_link(request, url)
    return err or analysis_page(a, get_defaults())


def new_single_job(request: Request, a: dict, mode: str, options: dict):
    """Rate limit, admit and queue one download; returns (job id, None) or (None, error)."""
    if not limiter.hit(f"j:{ip_of(request)}", cfg.rate_jobs_per_hour, 3600):
        return None, flash("Hourly download limit reached. Try again later.", 429)
    if (resp := admit(1)) is not None:
        return None, resp
    jid = uuid.uuid4().hex
    db.insert("jobs", id=jid, client_id=request.state.cid, url=a["url"], platform=a["platform"],
              title=a["title"], thumbnail=a["thumbnail"], duration=a.get("duration"), mode=mode,
              options=options, status="queued", created_at=now_iso())
    if a.get("_info"):
        manager.prefetch(jid, a["_info"])
    manager.enqueue(jid)
    return jid, None


@router.post("/jobs", response_class=HTMLResponse)
def create_job(request: Request, token: str = Form(...), mode: str = Form("video"),
               quality: str = Form("best"), container: str = Form("mp4"),
               audio_format: str = Form("best"), bitrate: str = Form("320")):
    htmx_only(request)
    a = cache.get(token)
    if not a or a["kind"] != "single":
        return flash("This link expired. Fetch it again.", 410)
    try:
        options = parse_options(mode, quality, container, audio_format, bitrate)
    except ValueError as e:
        return flash(str(e))
    jid, err = new_single_job(request, a, mode, options)
    return err or html_page("partials/job_card.html", job=db.job(jid), live=None)


CLEAR_ANALYSIS = '<div id="analysis" hx-swap-oob="true"></div><p id="empty-msg" hx-swap-oob="delete"></p>'


@router.post("/quick", response_class=HTMLResponse)
async def quick(request: Request, url: str = Form(""), preset: str = Form("video")):
    """One-tap Video / Audio with the saved defaults. Playlists and photo posts still show the picker."""
    htmx_only(request)
    preset = preset if preset in ("video", "audio") else "video"
    a, err = await read_link(request, url)
    if err:
        return err
    d = dict(get_defaults(), mode=preset)
    if a["kind"] != "single":
        return analysis_page(a, d)
    mode = "audio" if preset == "audio" or not a.get("has_video", True) else "video"
    options = parse_options(mode, d["quality"], d["container"], d["audio_format"], d["bitrate"])
    jid, err = new_single_job(request, a, mode, options)
    if err:
        return err
    card = render.render("partials/job_card.html", job=db.job(jid), live=None)
    return HTMLResponse(card + CLEAR_ANALYSIS, headers={"HX-Retarget": "#queue", "HX-Reswap": "afterbegin"})


@router.post("/images", response_class=HTMLResponse)
def create_images(request: Request, token: str = Form(...), items: list[str] = Form(default=[]),
                  delivery: str = Form("zip")):
    htmx_only(request)
    a = cache.get(token)
    if not a or a["kind"] != "images":
        return flash("This link expired. Fetch it again.", 410)
    sel = {int(i) for i in items if i.isdigit()}
    chosen = [e for e in a["entries"] if e["position"] in sel]
    if not chosen:
        return flash("Select at least one photo.")
    opts = lambda e: {"media_url": e["media_url"], "ext": e["ext"], "is_video": e["is_video"]}  # noqa: E731
    thumb = lambda e: a["thumbnail"] if e["is_video"] else e["media_url"]  # noqa: E731
    if len(chosen) == 1:
        e = chosen[0]
        jid, err = new_single_job(request, dict(a, thumbnail=thumb(e)), "image", opts(e))
        return err or html_page("partials/job_card.html", job=db.job(jid), live=None)
    if not limiter.hit(f"j:{ip_of(request)}", cfg.rate_jobs_per_hour, 3600):
        return flash("Hourly download limit reached. Try again later.", 429)
    if (resp := admit(len(chosen))) is not None:
        return resp
    delivery = delivery if delivery in ("each", "zip") else "zip"
    gid, now = uuid.uuid4().hex, now_iso()
    db.insert("groups", id=gid, client_id=request.state.cid, url=a["url"], platform=a["platform"],
              title=a["title"], item_count=len(chosen), mode="image", options={}, delivery=delivery,
              status="running", created_at=now)
    for e in chosen:
        jid = uuid.uuid4().hex
        db.insert("jobs", id=jid, group_id=gid, client_id=request.state.cid, position=e["position"],
                  url=a["url"], platform=a["platform"], thumbnail=thumb(e),
                  title=f"{'Video' if e['is_video'] else 'Photo'} {e['position']}",
                  mode="image", options=opts(e), status="queued", created_at=now)
        manager.enqueue(jid)
    return html_page("partials/group_card.html", group=db.group(gid), counts=db.group_counts(gid),
                     rows=[(j, None) for j in db.group_jobs(gid)])


@router.post("/groups", response_class=HTMLResponse)
def create_group(request: Request, token: str = Form(...), items: list[str] = Form(default=[]),
                 mode: str = Form("video"), quality: str = Form("best"), container: str = Form("mp4"),
                 audio_format: str = Form("best"), bitrate: str = Form("320"), delivery: str = Form("zip")):
    htmx_only(request)
    a = cache.get(token)
    if not a or a["kind"] != "playlist":
        return flash("This link expired. Fetch it again.", 410)
    sel = {int(i) for i in items if i.isdigit()}
    chosen = [it for it in a["entries"] if it["position"] in sel]
    if not chosen:
        return flash("Select at least one item.")
    if not limiter.hit(f"p:{ip_of(request)}", cfg.rate_playlists_per_hour, 3600):
        return flash("Hourly playlist limit reached. Try again later.", 429)
    if (resp := admit(len(chosen))) is not None:
        return resp
    try:
        options = parse_options(mode, quality, container, audio_format, bitrate)
    except ValueError as e:
        return flash(str(e))
    delivery = delivery if delivery in ("each", "zip") else "zip"
    gid, now = uuid.uuid4().hex, now_iso()
    db.insert("groups", id=gid, client_id=request.state.cid, url=a["url"], platform=a["platform"],
              title=a["title"], item_count=len(chosen), mode=mode, options=options, delivery=delivery,
              status="running", created_at=now)
    for it in chosen:
        o = dict(options, item_index=it["index"]) if it["index"] else options
        jid = uuid.uuid4().hex
        db.insert("jobs", id=jid, group_id=gid, client_id=request.state.cid, position=it["position"],
                  url=it["url"], platform=a["platform"], title=it["title"], thumbnail=it["thumbnail"],
                  duration=it["duration"], mode=mode, options=o, status="queued", created_at=now)
        manager.enqueue(jid)
    g = db.group(gid)
    return html_page("partials/group_card.html", group=g, counts=db.group_counts(gid),
                     rows=[(j, None) for j in db.group_jobs(gid)])


# ---------- live updates ----------
@router.get("/events")
async def events(request: Request):
    q = broker.subscribe()

    async def gen():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event, data = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield ": ping\n\n"
                    continue
                payload = "\n".join(f"data: {line}" for line in data.splitlines()) or "data: "
                yield f"event: {event}\n{payload}\n\n"
        finally:
            broker.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- job / group control ----------
@router.post("/jobs/{jid}/cancel")
def job_cancel(request: Request, jid: str):
    htmx_only(request)
    manager.cancel(jid)
    return Response(status_code=204)


@router.post("/jobs/{jid}/retry")
def job_retry(request: Request, jid: str):
    htmx_only(request)
    if (resp := admit(1)) is not None:
        return resp
    manager.retry(jid, request.state.cid)
    return Response(status_code=204)


@router.post("/groups/{gid}/cancel")
def group_cancel(request: Request, gid: str):
    htmx_only(request)
    manager.cancel_group(gid)
    return Response(status_code=204)


@router.post("/groups/{gid}/retry-failed")
def group_retry(request: Request, gid: str):
    htmx_only(request)
    manager.retry_failed(gid)
    return Response(status_code=204)


# ---------- delivery: stream, then delete ----------
def gone(kind: str, id: str) -> HTMLResponse:
    return html_page("gone.html", http_status=410, kind=kind, id=id)


@router.get("/files/{jid}")
def file_get(jid: str):
    job = db.job(jid)
    path = manager.file_of(jid) if job and job["status"] == "ready" else None
    if not path:
        return gone("job", jid)
    return FileResponse(path, filename=path.name, media_type="application/octet-stream",
                        background=BackgroundTask(manager.delivered, jid))


@router.get("/groups/{gid}/zip")
def group_zip(gid: str):
    g = db.group(gid)
    if not g or g["status"] != "ready":
        return gone("group", gid)
    files = [(j, manager.file_of(j["id"])) for j in db.group_jobs(gid) if j["status"] == "ready"]
    files = [(j, p) for j, p in files if p]
    if not files:
        return gone("group", gid)
    zs = ZipStream(compress_type=zipfile.ZIP_STORED, sized=True)
    width = len(str(max(j["position"] or 0 for j, _ in files)))
    for j, p in files:
        zs.add_path(str(p), arcname=f"{(j['position'] or 0):0{max(2, width)}d} - {p.name}")

    def after():
        for j, _ in files:
            manager.delivered(j["id"])
        db.update("groups", gid, status="delivered")
        manager.publish_group(gid)

    safe_title = "".join(c for c in (g["title"] or "playlist") if c not in '\\/:*?"<>|').strip()[:120]
    return StreamingResponse(iter(zs), media_type="application/zip", background=BackgroundTask(after),
                             headers={"Content-Disposition": content_disposition(f"{safe_title or 'playlist'}.zip"),
                                      "Content-Length": str(len(zs))})


# ---------- history ----------
HISTORY_UNION = """
SELECT 'job' AS kind, id, url, platform, title, thumbnail, mode, options, status, file_size,
       created_at, NULL AS item_count
  FROM jobs WHERE group_id IS NULL
UNION ALL
SELECT 'group', g.id, g.url, g.platform, g.title, NULL, g.mode, g.options, g.status,
       (SELECT SUM(file_size) FROM jobs j WHERE j.group_id = g.id), g.created_at, g.item_count
  FROM groups g
"""
HISTORY_WHERE = "WHERE (?='' OR title LIKE ? OR url LIKE ?) AND (?='' OR status=?) AND (?='' OR platform=?)"
STATUSES = ["queued", "downloading", "processing", "ready", "delivered", "failed", "canceled",
            "expired", "running", "done", "partial"]


@router.get("/history", response_class=HTMLResponse)
def history(q: str = "", status: str = "", platform: str = "", page: int = Query(1, ge=1)):
    per, like = 25, f"%{q}%"
    params = (q, like, like, status, status, platform, platform)
    total = db.one(f"SELECT COUNT(*) AS n FROM ({HISTORY_UNION}) {HISTORY_WHERE}", params)["n"]
    rows = db.all(f"SELECT * FROM ({HISTORY_UNION}) {HISTORY_WHERE} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                  (*params, per, (page - 1) * per))
    platforms = [r["platform"] for r in db.all(
        "SELECT DISTINCT platform FROM jobs WHERE platform IS NOT NULL "
        "UNION SELECT DISTINCT platform FROM groups WHERE platform IS NOT NULL ORDER BY 1")]
    return html_page("history.html", rows=rows, q=q, status=status, platform=platform, page=page,
                     pages=max(1, -(-total // per)), total=total, platforms=platforms, statuses=STATUSES)


@router.get("/history/group/{gid}", response_class=HTMLResponse)
def history_group(gid: str):
    return html_page("partials/history_items.html", jobs=db.group_jobs(gid))


@router.post("/history/{kind}/{id}/again")
def history_again(request: Request, kind: str, id: str):
    htmx_only(request)
    if not limiter.hit(f"j:{ip_of(request)}", cfg.rate_jobs_per_hour, 3600):
        return flash("Hourly download limit reached. Try again later.", 429)
    if kind == "group":
        n = len(db.group_jobs(id))
        if (resp := admit(n)) is not None:
            return resp
        manager.again_group(id, request.state.cid)
    else:
        if (resp := admit(1)) is not None:
            return resp
        manager.retry(id, request.state.cid)
    return Response(status_code=204, headers={"HX-Redirect": f"{cfg.base_path}/"})


@router.delete("/history/{kind}/{id}", response_class=HTMLResponse)
def history_delete(request: Request, kind: str, id: str):
    htmx_only(request)
    jobs = db.group_jobs(id) if kind == "group" else [j for j in [db.job(id)] if j]
    if any(j["status"] in ACTIVE for j in jobs):
        return flash("Cancel the running download first.", 409)
    for j in jobs:
        manager.remove_files(j["id"])
    if kind == "group":
        db.exec("DELETE FROM groups WHERE id=?", (id,))
    else:
        db.exec("DELETE FROM jobs WHERE id=?", (id,))
    return HTMLResponse("")


@router.delete("/history")
def history_clear(request: Request):
    htmx_only(request)
    for j in db.all("SELECT id FROM jobs WHERE status NOT IN (?,?,?)", ACTIVE):
        manager.remove_files(j["id"])
    db.exec("DELETE FROM groups WHERE id NOT IN (SELECT group_id FROM jobs "
            "WHERE group_id IS NOT NULL AND status IN (?,?,?))", ACTIVE)
    db.exec("DELETE FROM jobs WHERE group_id IS NULL AND status NOT IN (?,?,?)", ACTIVE)
    return Response(status_code=204, headers={"HX-Refresh": "true"})


# ---------- settings (secret path) ----------
S = f"/{cfg.settings_path}"


@router.get(S, response_class=HTMLResponse)
def settings_page():
    cookies = {p: (cfg.cookies_dir / f"{p}.txt").is_file() for p in ytdl.COOKIE_PLATFORMS}
    return html_page("settings.html", d=get_defaults(), conc=manager.limit(), maxi=max_items(),
                     cookies=cookies, ver=yt_dlp.version.__version__, in_docker=IN_DOCKER, self_update=cfg.self_update,
                     audio_formats=ytdl.AUDIO_FORMATS, bitrates=ytdl.BITRATES)


@router.post(S, response_class=HTMLResponse)
def settings_save(request: Request, max_concurrent: int = Form(2), max_playlist_items: int = Form(100),
                  default_mode: str = Form("video"), default_quality: str = Form("best"),
                  default_container: str = Form("mp4"), default_audio_format: str = Form("best"),
                  default_bitrate: str = Form("320"), default_delivery: str = Form("zip")):
    htmx_only(request)
    db.set_setting("max_concurrent", min(max(1, max_concurrent), 8))
    db.set_setting("max_playlist_items", min(max(1, max_playlist_items), 500))
    db.set_setting("default_mode", default_mode if default_mode in ("video", "audio") else "video")
    db.set_setting("default_quality", default_quality if default_quality == "best" or default_quality.isdigit() else "best")
    db.set_setting("default_container", default_container if default_container in ("mp4", "mkv") else "mp4")
    db.set_setting("default_audio_format", default_audio_format if default_audio_format in ytdl.AUDIO_FORMATS else "best")
    db.set_setting("default_bitrate", default_bitrate if default_bitrate in ytdl.BITRATES else "320")
    db.set_setting("default_delivery", default_delivery if default_delivery in ("each", "zip") else "zip")
    with manager.cond:
        manager.cond.notify_all()
    return HTMLResponse('<p class="ok">Saved ✓</p>')


@router.post(S + "/cookies")
async def cookies_upload(request: Request, platform: str = Form(...), file: UploadFile = File(...)):
    htmx_only(request)
    if platform not in ytdl.COOKIE_PLATFORMS:
        return flash("Unknown platform.")
    data = await file.read(1_000_001)
    if len(data) > 1_000_000:
        return flash("File too large (max 1 MB).")
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    if "\t" not in text:
        return flash("That is not a Netscape-format cookies.txt file.")
    if "HTTP Cookie File" not in text.split("\n", 1)[0]:
        text = "# Netscape HTTP Cookie File\n" + text
    path = cfg.cookies_dir / f"{platform}.txt"
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)
    return Response(status_code=204, headers={"HX-Refresh": "true"})


@router.post(S + "/cookies/{platform}/delete")
def cookies_delete(request: Request, platform: str):
    htmx_only(request)
    if platform in ytdl.COOKIE_PLATFORMS:
        (cfg.cookies_dir / f"{platform}.txt").unlink(missing_ok=True)
    return Response(status_code=204, headers={"HX-Refresh": "true"})


@router.post(S + "/update-ytdlp", response_class=HTMLResponse)
async def update_ytdlp(request: Request):
    htmx_only(request)
    if not cfg.self_update:
        return flash("Updates come with the new image on this host.", 409)
    if manager.queue_size():
        return flash("Wait until all downloads have finished.", 409)
    r = await run_in_threadpool(
        subprocess.run, [sys.executable, "-m", "pip", "install", "-U", "--no-cache-dir", "yt-dlp[default]"],
        capture_output=True, text=True, timeout=300)
    if r.returncode:
        return flash("Update failed: " + (r.stderr or r.stdout)[-300:], 500)
    if IN_DOCKER:
        threading.Timer(1.0, os._exit, args=(0,)).start()  # Docker restarts the container
        msg = "Updated. Restarting the app… reload this page in about 10 seconds."
    else:
        msg = "Updated. Restart the server to load the new version."
    return HTMLResponse(f"<p class='ok'>{html.escape(msg)}</p>")


# ---------- phone: install + share target ----------
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+")


@router.get("/share")
def share(url: str = "", text: str = "", title: str = ""):
    """Android share menu → Downloader. Apps put the link in url, text or title."""
    m = URL_IN_TEXT.search(" ".join((url, text, title)))
    target = f"{cfg.base_path}/"
    if m:
        target += "?" + urlencode({"u": m.group(0).rstrip(".,;)")})
    return RedirectResponse(target, status_code=303)


@router.get("/manifest.webmanifest")
def manifest():
    b = cfg.base_path
    data = {
        "name": "Downloader",
        "short_name": "Downloader",
        "start_url": f"{b}/",
        "scope": f"{b}/",
        "display": "standalone",
        "background_color": "#13171f",
        "theme_color": "#13171f",
        "icons": [
            {"src": f"{b}/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": f"{b}/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": f"{b}/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "share_target": {
            "action": f"{b}/share",
            "method": "GET",
            "params": {"title": "title", "text": "text", "url": "url"},
        },
    }
    return JSONResponse(data, media_type="application/manifest+json")


SERVICE_WORKER = """// Needed so the browser offers "Install app" and the share menu entry.
// It caches nothing: the app always talks to the server.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
"""


@router.get("/sw.js")
def service_worker():
    return Response(SERVICE_WORKER, media_type="text/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": f"{cfg.base_path}/"})


# ---------- PIN ----------
@router.get("/pin", response_class=HTMLResponse)
def pin_page(next: str = ""):
    if not pin.enabled():
        return RedirectResponse(f"{cfg.base_path}/", status_code=303)
    return html_page("pin.html", next=pin.safe_next(next), error=None)


@router.post("/pin", response_class=HTMLResponse)
def pin_submit(request: Request, code: str = Form(""), next: str = Form("")):
    nxt = pin.safe_next(next)
    if not pin.enabled():
        return RedirectResponse(nxt, status_code=303)
    if not limiter.hit(f"pin:{ip_of(request)}", cfg.rate_pin_per_10min, 600):
        return html_page("pin.html", http_status=429, next=nxt, error="Too many tries. Wait 10 minutes.")
    if not pin.matches(code):
        return html_page("pin.html", http_status=401, next=nxt, error="Wrong PIN.")
    resp = RedirectResponse(nxt, status_code=303)
    resp.set_cookie(pin.COOKIE, pin.token(), max_age=pin.MAX_AGE, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", path=cfg.base_path or "/")
    return resp