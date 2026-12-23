"""Deletes files nobody fetched (closed tab, aborted download) after ORPHAN_TTL_MIN."""
import asyncio
import logging
import shutil
import time

from starlette.concurrency import run_in_threadpool

from .core import cfg, db, manager
from .db import ago_iso

log = logging.getLogger("sweeper")


def sweep_once():
    cutoff = ago_iso(minutes=cfg.orphan_ttl_min)
    for j in db.all("SELECT id FROM jobs WHERE status='ready' AND finished_at < ?", (cutoff,)):
        log.info("expiring unfetched file of job %s", j["id"])
        manager.expire(j["id"])
    for g in db.all("SELECT id FROM groups WHERE status='ready' AND finished_at < ?", (cutoff,)):
        db.update("groups", g["id"], status="expired")
        manager.publish_group(g["id"])

    keep = {r["id"] for r in db.all(
        "SELECT id FROM jobs WHERE status IN ('queued','downloading','processing','ready')")}
    for d in cfg.tmp_dir.iterdir():
        if d.name not in keep and time.time() - d.stat().st_mtime > 120:
            shutil.rmtree(d, ignore_errors=True)


async def run_forever(interval=300):
    while True:
        try:
            await run_in_threadpool(sweep_once)
        except Exception:
            log.exception("sweep failed")
        await asyncio.sleep(interval)
