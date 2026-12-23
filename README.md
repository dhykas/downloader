# Social Media Downloader

A self-hosted web app that downloads from YouTube, TikTok, Instagram, Facebook, X and other sites supported by yt-dlp. It saves **best-quality video** or **audio only**, from single links or whole playlists.

- Files are deleted from the server as soon as your browser has them. History keeps only the links and their details.
- Built with FastAPI, HTMX (live progress over SSE), yt-dlp, FFmpeg and SQLite.
- Design: [SPEC.md](SPEC.md). Free deployment guide (ClawCloud Run, no card): [DEPLOY.md](DEPLOY.md).

## Run locally (Windows)

Requires Python 3.12 and FFmpeg on your PATH.

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
$env:MIN_FREE_GB = "1"
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000/. The settings page is at http://127.0.0.1:8000/settings.

Optionally set `BASE_PATH=/something` to serve the app under a secret path, as in production.

## Run with Docker

```powershell
copy .env.example .env      # edit DOMAIN / BASE_PATH / SETTINGS_PATH
docker compose up -d --build
```

## Layout

```
app/main.py      app setup, IP allow-list, client cookie, /health
app/web.py       all routes (analyze, jobs, playlists, SSE, file delivery, history, settings)
app/jobs.py      worker pool, cancel/retry, SSE broker
app/ytdl.py      yt-dlp wrapper: analyze + best-quality format rules
app/sweeper.py   deletes unfetched files after ORPHAN_TTL_MIN
app/guard.py     rate limits, SSRF check, analysis cache
deploy/          deploy.ps1 (Windows → VM over SSH), server-setup.sh
```
