"""Job queue: worker threads run yt-dlp, publish live updates to the SSE broker."""
from __future__ import annotations

import asyncio
import logging
import queue
import shutil
import threading
import time

from yt_dlp.utils import DownloadCancelled

from . import media, ytdl
from .db import ACTIVE, now_iso

log = logging.getLogger("jobs")

MAX_WORKERS = 8
PRE_DOWNLOAD_PPS = {"InjectMeta", "FFmpegThumbnailsConvertor", "MetadataParser"}
PP_LABELS = {
    "FFmpegMerger": "merging",
    "Merger": "merging",
    "FFmpegExtractAudio": "converting audio",
    "FFmpegMetadata": "writing tags",
    "EmbedThumbnail": "embedding cover",
    "MoveFilesAfterDownload": "finishing",
}


class Cancelled(DownloadCancelled):
    msg = "Canceled by user"


class Broker:
    """Fan-out of (event, html) pairs to every open SSE connection."""

    def __init__(self):
        self.subs: set[asyncio.Queue] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self.subs.add(q)
        return q

    def unsubscribe(self, q):
        self.subs.discard(q)

    def publish(self, event: str, data: str):
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._fan, event, data)

    def _fan(self, event, data):
        for q in list(self.subs):
            try:
                q.put_nowait((event, data))
            except asyncio.QueueFull:
                pass


class JobManager:
    def __init__(self, db, cfg, broker, render):
        self.db, self.cfg, self.broker, self.render = db, cfg, broker, render
        self.q: queue.Queue[str] = queue.Queue()
        self.cancel_flags: set[str] = set()
        self.live: dict[str, dict] = {}
        self.prefetched: dict[str, tuple[float, dict]] = {}
        self.cond = threading.Condition()
        self.glock = threading.Lock()
        self.active = 0

    # ---------- helpers ----------
    def start(self):
        for i in range(MAX_WORKERS):
            threading.Thread(target=self._worker, daemon=True, name=f"worker-{i}").start()

    def limit(self) -> int:
        try:
            return min(MAX_WORKERS, max(1, int(self.db.setting("max_concurrent", self.cfg.max_concurrent))))
        except ValueError:
            return self.cfg.max_concurrent

    def queue_size(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE status IN (?,?,?)", ACTIVE)["n"]

    def tmp(self, jid):
        return self.cfg.tmp_dir / jid

    def file_of(self, jid):
        d = self.tmp(jid)
        if not d.is_dir():
            return None
        files = [f for f in d.iterdir() if f.is_file() and f.suffix not in (".part", ".ytdl")]
        return max(files, key=lambda f: f.stat().st_size, default=None)

    def remove_files(self, jid):
        shutil.rmtree(self.tmp(jid), ignore_errors=True)

    def enqueue(self, jid):
        self.q.put(jid)

    # Media links inside extracted info expire after a few hours (YouTube: ~6 h).
    PREFETCH_TTL = 2 * 3600

    def prefetch(self, jid, info: dict):
        """Keep the analysis result so the worker can skip re-extracting the link."""
        now = time.monotonic()
        with self.glock:
            for k in [k for k, (t, _) in self.prefetched.items() if now - t > self.PREFETCH_TTL]:
                del self.prefetched[k]
            self.prefetched[jid] = (now, info)

    def take_prefetched(self, jid):
        with self.glock:
            t, info = self.prefetched.pop(jid, (0, None))
        return info if info is not None and time.monotonic() - t < self.PREFETCH_TTL else None

    # ---------- publishing ----------
    def publish_job(self, jid, with_group=True):
        job = self.db.job(jid)
        if not job:
            return
        group = self.db.group(job["group_id"]) if job["group_id"] else None
        self.broker.publish(f"job-{jid}", self.render.job(job, self.live.get(jid), group))
        if group and with_group:
            self.publish_group(group["id"])

    def publish_group(self, gid):
        g = self.db.group(gid)
        if g:
            self.broker.publish(f"group-{gid}", self.render.group_head(g, self.db.group_counts(gid)))

    # ---------- worker ----------
    def _worker(self):
        while True:
            jid = self.q.get()
            with self.cond:
                while self.active >= self.limit():
                    self.cond.wait(timeout=2)
                self.active += 1
            try:
                self._run(jid)
            except Exception:
                log.exception("job %s crashed", jid)
                self.db.update("jobs", jid, status="failed", error="Internal error", finished_at=now_iso())
                self.publish_job(jid)
            finally:
                with self.cond:
                    self.active -= 1
                    self.cond.notify_all()

    def _run(self, jid):
        job = self.db.job(jid)
        if not job or job["status"] != "queued":
            return
        if jid in self.cancel_flags:
            self.cancel_flags.discard(jid)
            return
        group = self.db.group(job["group_id"]) if job["group_id"] else None
        tmp = self.tmp(jid)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        self.db.update("jobs", jid, status="downloading", progress=0, error=None, file_size=None)
        self.live[jid] = {"pct": None}
        self.publish_job(jid)

        logger = ytdl.Collector()
        st = {"last": 0.0, "files": [], "pp": False}

        def ph(d):
            if jid in self.cancel_flags:
                raise Cancelled()
            if d.get("status") != "downloading":
                return
            fn = d.get("filename")
            if fn and fn not in st["files"]:
                st["files"].append(fn)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            self.live[jid] = {
                "pct": min(done * 100 / total, 100) if total else None,
                "speed": d.get("speed"),
                "eta": d.get("eta"),
                "part": len(st["files"]),
            }
            t = time.monotonic()
            if t - st["last"] > 0.7:
                st["last"] = t
                self.publish_job(jid, with_group=False)

        def pph(d):
            if jid in self.cancel_flags:
                raise Cancelled()
            name = d.get("postprocessor") or ""
            if d.get("status") != "started" or name in PRE_DOWNLOAD_PPS:
                return
            self.live[jid] = {"pp": PP_LABELS.get(name, name)}
            if not st["pp"]:
                st["pp"] = True
                self.db.update("jobs", jid, status="processing")
            self.publish_job(jid, with_group=False)

        extra = {"track_number": job["position"], "album": group["title"]} if group else None
        opts = job["options"] or {}
        err, result = None, None
        if job["mode"] == "image":
            try:
                result = self._fetch_media(jid, job, opts, tmp, logger, group)
            except Exception as e:  # noqa: BLE001
                err = e
        # Attempts: the info saved at analysis (no second extraction), then a fresh
        # extraction, then a fresh one without the embedded thumbnail.
        pre = self.take_prefetched(jid)
        attempts = ([(pre, True)] if pre else []) + [(None, True), (None, False)]
        for i, (info, thumbs) in enumerate(attempts if job["mode"] != "image" else ()):
            try:
                result = ytdl.download(
                    job["url"], job["mode"], opts, tmp, self.cfg.cookies_dir, logger, ph, pph,
                    extra=extra, thumbs=thumbs, sleep=bool(group), item_index=opts.get("item_index"),
                    info=info,
                )
                err = None
                break
            except Exception as e:  # noqa: BLE001 - yt-dlp raises many types
                err = e
                if jid in self.cancel_flags:
                    break
                if info is not None:
                    logger.warning(f"Saved link info failed ({str(e)[:120]}); reading the link again")
                elif "thumbnail" in str(e).lower() and thumbs:
                    logger.warning("Retrying without embedded thumbnail")
                    if i + 1 < len(attempts) and attempts[i + 1][1]:
                        attempts[i + 1] = (None, False)
                else:
                    break
                shutil.rmtree(tmp, ignore_errors=True)
                tmp.mkdir(parents=True)

        self.live.pop(jid, None)
        if jid in self.cancel_flags:
            self.cancel_flags.discard(jid)
            self.remove_files(jid)
            self.db.update("jobs", jid, status="canceled", finished_at=now_iso(), log=logger.text())
        elif err is not None:
            self.remove_files(jid)
            log.info("job %s failed: %s", jid, err)
            self.db.update("jobs", jid, status="failed", error=ytdl.friendly(str(err)),
                           finished_at=now_iso(), log=logger.text())
        else:
            path, info = result
            self.db.update(
                "jobs", jid, status="ready", progress=100, file_size=path.stat().st_size,
                title=info.get("title") or job["title"],
                thumbnail=job["thumbnail"] or ytdl.thumb_of(info),
                duration=info.get("duration") or job["duration"],
                platform=info.get("extractor_key") or job["platform"],
                finished_at=now_iso(), log=logger.text(),
            )
        self.publish_job(jid, with_group=False)
        if group:
            self.update_group(group["id"])

    def _fetch_media(self, jid, job, opts, tmp, logger, group):
        """One photo/video file from a photo post, straight from the CDN."""
        st = {"last": 0.0}

        def progress(done, total):
            if jid in self.cancel_flags:
                raise Cancelled()
            self.live[jid] = {"pct": min(done * 100 / total, 100) if total else None}
            t = time.monotonic()
            if t - st["last"] > 0.7:
                st["last"] = t
                self.publish_job(jid, with_group=False)

        bad = '\\/:*?"<>|\r\n\t'
        base = "".join(c for c in ((group or job)["title"] or "photo") if c not in bad).strip()[:60] or "photo"
        name = f"{base} {job['position']}" if job["position"] else base
        dest = tmp / f"{name}.{opts.get('ext') or 'jpg'}"
        logger.info(f"Fetching {opts.get('media_url', '')[:120]}")
        path = media.download(opts["media_url"], dest, progress)
        return path, {}

    # ---------- state changes ----------
    def update_group(self, gid):
        with self.glock:
            g = self.db.group(gid)
            if not g:
                return
            c = self.db.group_counts(gid)
            pending = sum(c.get(s, 0) for s in ACTIVE)
            if g["status"] == "running" and pending == 0:
                ok = c.get("ready", 0) + c.get("delivered", 0)
                failed = c.get("failed", 0)
                if g["delivery"] == "zip" and c.get("ready", 0):
                    status = "ready"
                elif ok == 0:
                    status = "failed" if failed else "canceled"
                elif failed or c.get("canceled", 0):
                    status = "partial"
                else:
                    status = "done"
                self.db.update("groups", gid, status=status, finished_at=now_iso())
        self.publish_group(gid)

    def delivered(self, jid, publish=True):
        self.remove_files(jid)
        job = self.db.job(jid)
        if job and job["status"] == "ready":
            self.db.update("jobs", jid, status="delivered")
            if publish:
                self.publish_job(jid)

    def expire(self, jid):
        self.remove_files(jid)
        job = self.db.job(jid)
        if job and job["status"] == "ready":
            self.db.update("jobs", jid, status="expired")
            self.publish_job(jid)

    def cancel(self, jid):
        job = self.db.job(jid)
        if not job or job["status"] not in ACTIVE:
            return
        self.cancel_flags.add(jid)
        if job["status"] == "queued":
            self.db.update("jobs", jid, status="canceled", finished_at=now_iso())
            self.publish_job(jid)
            if job["group_id"]:
                self.update_group(job["group_id"])

    def cancel_group(self, gid):
        for j in self.db.group_jobs(gid):
            self.cancel(j["id"])

    def retry(self, jid, cid=None) -> bool:
        job = self.db.job(jid)
        if not job or job["status"] in ACTIVE:
            return False
        self.cancel_flags.discard(jid)
        self.remove_files(jid)
        f = dict(status="queued", progress=0, error=None, file_size=None, finished_at=None,
                 log=None, created_at=now_iso())
        if cid:
            f["client_id"] = cid
        self.db.update("jobs", jid, **f)
        if job["group_id"]:
            self.db.update("groups", job["group_id"], status="running", finished_at=None)
            self.publish_group(job["group_id"])
        self.enqueue(jid)
        self.publish_job(jid, with_group=False)
        return True

    def retry_failed(self, gid):
        for j in self.db.group_jobs(gid):
            if j["status"] in ("failed", "canceled"):
                self.retry(j["id"])

    def again_group(self, gid, cid):
        g = self.db.group(gid)
        if not g:
            return
        self.db.update("groups", gid, client_id=cid, created_at=now_iso(), status="running", finished_at=None)
        for j in self.db.group_jobs(gid):
            self.retry(j["id"], cid)
        self.update_group(gid)

    def recover(self):
        """After a restart: re-queue interrupted jobs, expire files that are gone."""
        shutil.rmtree(self.cfg.tmp_dir, ignore_errors=True)
        self.cfg.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.db.exec("UPDATE jobs SET status='queued', progress=0 WHERE status IN ('downloading','processing')")
        self.db.exec("UPDATE jobs SET status='expired' WHERE status='ready'")
        self.db.exec("UPDATE groups SET status='expired' WHERE status='ready'")
        for r in self.db.all("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at, position"):
            self.enqueue(r["id"])
        for g in self.db.all("SELECT id FROM groups WHERE status='running'"):
            self.update_group(g["id"])
