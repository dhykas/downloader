FROM denoland/deno:bin AS deno

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
# yt-dlp needs a JavaScript runtime for YouTube
COPY --from=deno /deno /usr/local/bin/deno

RUN useradd -m -u 1000 app && python -m venv /opt/venv
# MALLOC_ARENA_MAX: glibc otherwise gives every worker thread its own memory arena.
# XDG_CACHE_HOME on /data: yt-dlp's cache of solved YouTube challenges survives restarts,
# so Deno (which briefly needs ~225 MB) runs less often.
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    IN_DOCKER=1 DATA_DIR=/data HOME=/home/app \
    MALLOC_ARENA_MAX=2 XDG_CACHE_HOME=/data/.cache
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && chown -R app:app /opt/venv
COPY app ./app
COPY deploy/entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh

EXPOSE 8000
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -fs http://127.0.0.1:8000/health || exit 1
# Starts as root only to fix volume permissions, then runs as uid 1000 (see entrypoint.sh)
ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "3"]
