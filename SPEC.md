# Social Media Downloader — Spec v1.1

A self-hosted web app with no login. Paste a link from YouTube, TikTok, Instagram, Facebook, X or other sites, or a **playlist** link, then download it as **best-quality HD video** or **audio only**.
The server keeps **no media files**: each file is deleted as soon as it has been sent to your browser. Only the link and its details (metadata) are stored, in History.

## 1. Decisions made

| Topic | Decision |
|---|---|
| App type | Web app, self-hosted |
| Access | **No password, no login.** Protected by an unlisted URL path, rate limits and caps (§4) |
| Engine | Python 3.12 + **yt-dlp** (Python API) + **FFmpeg** + **Deno** (yt-dlp needs a JS runtime for YouTube) |
| Backend | FastAPI |
| Frontend | Jinja2 templates + **HTMX** (with the SSE extension for live progress) + Pico.css. No JS build step |
| Queue | In-process worker pool (no Redis), job state kept in **SQLite** |
| Delivery | The server prepares the file, the browser downloads it, and the file is **deleted right after the transfer** |
| Storage | Only the link and its details are stored (title, platform, format and so on), never the media |
| Playlists | **In v1**: pick some or all items, then download each file or **all as one ZIP** |
| Hosting | Oracle Cloud Always Free VM + Docker + a **free DuckDNS subdomain** (see §8) |
| v1 features | Format/quality picker, playlists, queue with concurrent downloads, history |

## 2. User flow

### Single link
1. Open the site and paste a URL. Click **Fetch**.
2. The app shows a preview card with the thumbnail, title, uploader, duration and platform.
3. Choose a mode:
   - **Video**: resolution (Best / 2160p / 1440p / 1080p / 720p / 480p) and container (MP4 / MKV).
   - **Audio**: format (Original best / M4A / MP3 / Opus / FLAC / WAV) and bitrate for lossy re-encodes (320 / 256 / 192 / 128 kbps).
4. Click **Download**. The job card shows the status, a progress %, speed and ETA, updated live.
5. When the file is ready, **the browser starts downloading it automatically**. A **Save file** button is also shown as a backup. Once the transfer finishes, the server deletes the file.

### Playlist link
1. Paste a playlist, channel tab or album URL and click **Fetch**.
2. The app shows the playlist title and item count, then a checklist of items with thumbnails, titles and durations. Every item is ticked by default, and there are **Select all** and **Select none** buttons.
3. Choose one mode and quality for the whole batch.
4. Choose how to receive the files:
   - **One by one**: each file downloads to the browser as soon as it is ready.
   - **As ZIP**: the files are collected, streamed as one ZIP when the last item finishes, then deleted.
5. A group card shows the overall progress ("12 / 40 done"), with a row per item. Items that fail are skipped, and the group still finishes with a "3 failed" note and a **Retry failed** button.

### History
- Lists the links and their details only: title, URL, platform, mode, quality, size, date and status.
- The **Download again** button re-queues the same link with the same options, because no file is kept.

## 3. Functional requirements

### 3.1 URL analysis
- `POST /analyze` runs `extract_info(url, download=False)`.
  - For a single item, it returns the title, thumbnail, duration, uploader and extractor (the platform), plus the list of available formats. The quality dropdown shows only the resolutions that actually exist, with approximate sizes.
  - For a playlist (`_type == "playlist"`), it uses `extract_flat: "in_playlist"` so the item list loads quickly, without resolving each item's formats. The quality options are generic, and each item falls back to its own best below the chosen cap.
- Caps: a maximum of `MAX_PLAYLIST_ITEMS = 100` per request. Larger playlists show the first 100, with a note.
- Errors are shown clearly: unsupported URL, private or age-restricted content, content that needs login, geo-blocking, or the platform's bot check.

### 3.2 Quality rules ("best quality")

| Choice | yt-dlp `format` | Post-processing |
|---|---|---|
| Video, Best, MKV | `bv*+ba/b` | Merge only (no re-encode). Keeps VP9/AV1 + Opus at the highest resolution |
| Video, Best, MP4 | `bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b` | `merge_output_format: mp4` |
| Video, ≤ N p | `bv*[height<=N]+ba/b[height<=N]` | Same as the matching row above |
| Audio, Original best | `ba/b` | Extract the audio **without re-encoding** (Opus or M4A). Best quality |
| Audio, M4A / MP3 / Opus | `ba/b` | `FFmpegExtractAudio`, codec as chosen, `preferredquality` = chosen bitrate (MP3 default 320k) |
| Audio, FLAC / WAV | `ba/b` | `FFmpegExtractAudio`. The file is lossless *in container only*: it cannot be better than the source |

Always:
- Use `format_sort: ["res", "fps", "hdr:12", "vcodec", "acodec", "br"]` so ties go to the higher fps, HDR and bitrate.
- Embed metadata and the thumbnail in MP4/M4A/MP3/MKV.
- For playlist items, add the track number (`playlist_index`) and the album (playlist title) to the metadata.
- The UI must state plainly that converting to MP3 is lossy and that **Original best** gives the highest audio quality.

Platform notes:
- **TikTok**: prefer the format without a watermark (yt-dlp's default when one is available).
- **Instagram / Facebook / X**: stories, private posts and some reels need logged-in cookies (see §3.6).

### 3.3 Queue
- A worker pool runs `MAX_CONCURRENT = 2` jobs at a time (configurable). Playlist items are queued as separate jobs linked by a `group_id`.
- Job states: `queued → downloading → processing → ready → delivered | failed | canceled | expired`.
- **Cancel**: works on one job or on a whole group, and deletes partial files.
- **Retry**: works on one job, or on all failed jobs in a group.
- yt-dlp progress and post-processor hooks update each job. The UI receives the updates over SSE.
- At startup (for example after a restart or a yt-dlp update):
  - Jobs that were `queued`, `downloading` or `processing` are **re-queued**.
  - `ready` jobs are marked `expired`, because their files are gone.
  - The temp folder is emptied.

### 3.4 History (metadata only)
- Every job is kept in SQLite with: id, group_id, url, platform, title, thumbnail URL, duration, mode, options (JSON), status, error, file size, created_at and finished_at. **No file path is kept after delivery.**
- Playlists appear as one collapsible row with their items listed under it.
- The History page is paginated, searchable by title or URL, and filterable by status and platform.
- **Download again**: re-queues the job. **Delete**: removes the row. **Clear history**: removes all rows.

### 3.5 File delivery and immediate deletion
- The working file is saved to `/data/tmp/<job_id>/<sanitized title>.<ext>` with `windowsfilenames: true`.
- `GET /files/{job_id}`:
  1. Streams the file with `Content-Disposition: attachment` (RFC 5987 filename encoding).
  2. Starlette `BackgroundTask` → **deletes the file and its folder as soon as the response is complete**.
  3. Sets the job to `delivered`.
  4. Later requests get *410 Gone* with a **Download again** button.
- `GET /groups/{group_id}/zip` streams a ZIP built on the fly with `zipstream-ng`, using store mode with no compression, because the media is already compressed. Every file is deleted once the stream ends.
- **Safety sweep**: if a file is never fetched, for example because the tab was closed, a task running every 5 minutes deletes files older than `ORPHAN_TTL_MIN = 30` and marks their jobs `expired`.
- **Disk guard**: when free disk space falls below `MIN_FREE_GB = 5`, new jobs are refused.

### 3.6 Cookies (optional)
- The Settings page lets you upload a Netscape-format `cookies.txt` for each platform. The files are stored on the server as `/data/cookies/<platform>.txt` with file mode 600.
- Jobs pass the matching file through the `cookiefile` option.
- Use cookies from a secondary account, not your main one.

### 3.7 Settings page
- Concurrent jobs, maximum playlist items, default mode, default quality, default audio format, default playlist delivery (one by one or ZIP).
- yt-dlp version, plus an **Update yt-dlp** button that runs `pip install -U yt-dlp` and restarts the worker.

## 4. Non-functional requirements

### Access protection without login
Because there is no password, these keep strangers and bots from using the server:
- **Unlisted base path**: the app is served at `https://<name>.duckdns.org/<random-12-char-slug>/`, set with the `BASE_PATH` env var. The root `/` returns 404, so scanners find nothing.
- `robots.txt` set to disallow everything, plus a `noindex` meta tag on every page.
- **Rate limits** per IP with `slowapi`:
  - 10 analyses per minute.
  - 30 jobs per hour.
  - 2 playlist requests per hour.
- A global cap of `MAX_QUEUE = 200` waiting jobs.
- If strangers start using it anyway, an optional `ALLOWED_IPS` env var restricts access to the listed IPs (empty means everyone).

### Security
- A URL scheme allow-list (`http` and `https` only) that rejects `file://`, localhost and private IP ranges, to block SSRF.
- User input is never passed to a shell: the app calls the yt-dlp Python API.
- The Settings page is behind its own slug (`SETTINGS_PATH`), because uploading cookies is sensitive.
- Pages are served over HTTPS only, through Caddy with an automatic Let's Encrypt certificate.

### Performance and reliability
- Analysis takes under 5 s for a single link and under 15 s for a 100-item playlist.
- FFmpeg merges without re-encoding unless audio conversion was requested.
- yt-dlp `retries: 10`, `fragment_retries: 10`, `concurrent_fragment_downloads: 4`.
- Playlist items wait `sleep_interval` 1–3 s between each other, to avoid platform rate limits.

### Logging
- JSON logs to stdout.
- Each job's yt-dlp log can be viewed from its card until the history row is deleted.

## 5. Architecture

```
Browser (HTMX + SSE)
      │ HTTPS  https://<name>.duckdns.org/<slug>/
Caddy (TLS, reverse proxy)
      │
FastAPI app ───── SQLite (/data/app.db)   ← metadata only
  ├─ routes: /analyze, /jobs, /groups, /events, /files, /history, /settings
  ├─ JobManager (asyncio queue + ThreadPoolExecutor, MAX_CONCURRENT workers)
  │     └─ yt-dlp → FFmpeg → /data/tmp/<job_id>/  (temporary)
  ├─ Delivery: stream → delete on completion
  └─ Sweeper (every 5 min): orphan files > 30 min
```

## 6. API / routes (all under `BASE_PATH`)

| Method | Path | Purpose | Returns |
|---|---|---|---|
| GET | `/` | Main page: URL input + active queue | HTML |
| POST | `/analyze` | `url` → preview card (single) or item checklist (playlist) | HTML fragment |
| POST | `/jobs` | Single job: `url, mode, quality, container, audio_format, bitrate` | job card fragment |
| POST | `/groups` | Playlist: `url, item_ids[], options, delivery` → creates a group and its jobs | group card fragment |
| GET | `/events` | One SSE stream for all active jobs and groups in this browser | `text/event-stream` |
| POST | `/jobs/{id}/cancel`, `/jobs/{id}/retry` | Job control | card fragment |
| POST | `/groups/{id}/cancel`, `/groups/{id}/retry-failed` | Group control | card fragment |
| GET | `/files/{job_id}` | Stream the file, then delete it | file / 410 |
| GET | `/groups/{id}/zip` | Stream a ZIP of the finished items, then delete them | zip / 410 |
| GET | `/history` | Paginated history (`q`, `status`, `platform`, `page`) | HTML |
| POST | `/history/{id}/again` | Re-queue a job or group from history | card fragment |
| DELETE | `/history/{id}`, `/history` | Delete one row / clear all | fragment |
| GET/POST | `/<SETTINGS_PATH>` | Settings, cookie upload, yt-dlp update | HTML |
| GET | `/health` | Health check, outside `BASE_PATH` | `{"ok":true}` |

## 7. Data model (SQLite)

```sql
CREATE TABLE groups (
  id           TEXT PRIMARY KEY,          -- uuid4
  url          TEXT NOT NULL,
  platform     TEXT,
  title        TEXT,
  item_count   INTEGER,
  mode         TEXT NOT NULL,
  options      TEXT NOT NULL,             -- JSON
  delivery     TEXT NOT NULL,             -- 'each' | 'zip'
  status       TEXT NOT NULL,             -- running|done|partial|canceled
  created_at   TEXT NOT NULL,
  finished_at  TEXT
);

CREATE TABLE jobs (
  id            TEXT PRIMARY KEY,         -- uuid4
  group_id      TEXT REFERENCES groups(id) ON DELETE CASCADE,
  position      INTEGER,                  -- playlist_index
  url           TEXT NOT NULL,
  platform      TEXT,
  title         TEXT,
  thumbnail     TEXT,                     -- remote URL only, not stored locally
  duration      INTEGER,
  mode          TEXT NOT NULL,            -- 'video' | 'audio'
  options       TEXT NOT NULL,            -- JSON
  status        TEXT NOT NULL,            -- queued|downloading|processing|ready|delivered|failed|canceled|expired
  progress      REAL DEFAULT 0,
  error         TEXT,
  file_size     INTEGER,                  -- kept for history; file itself is gone
  created_at    TEXT NOT NULL,
  finished_at   TEXT
);
CREATE INDEX idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX idx_jobs_group   ON jobs(group_id, position);

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
```

The temporary file path is computed from `job_id` and is never stored.

## 8. Free hosting + free domain

**Server: Oracle Cloud "Always Free" ARM VM (Ampere A1)**
- 4 OCPU, 24 GB RAM and 200 GB disk, free for good. Docker, FFmpeg and long-running workers all work.
- A credit card is needed to verify the signup, but you are not charged on the Always Free tier. If you see "out of capacity", retry later or pick another region when you sign up.
- In both Oracle's firewall (the security list) and the VM's own firewall (iptables), open only ports 80 and 443.

**Domain: DuckDNS (free)**
1. Sign in at duckdns.org and create `<yourname>.duckdns.org`, pointing to the VM's public IP.
2. Caddy gets a Let's Encrypt HTTPS certificate for it automatically. No extra setup is needed.
3. Alternatives: FreeDNS (afraid.org), or a free `*.is-a.dev` or `*.eu.org` domain if you want a nicer name.

**Known risk:** YouTube often blocks datacenter IPs with "Sign in to confirm you're not a bot". Fixes, in order:
1. Keep yt-dlp up to date.
2. Install Deno, which yt-dlp needs for YouTube.
3. Upload YouTube cookies.

**Fallback: your PC + Cloudflare Tunnel.** Cloudflare Tunnel is free and gives you a home IP that YouTube rarely blocks. It needs a domain on Cloudflare, or you can use a quick `trycloudflare.com` URL, which changes each time the tunnel restarts.

**Not recommended:** Render, Railway, Koyeb, Vercel and Hugging Face free tiers. They have small RAM, disks that are wiped on restart, sleep timers and request timeouts, and some ban downloader apps in their terms.

## 9. Project structure

```
downloader/
├─ app/
│  ├─ main.py            # FastAPI app, BASE_PATH mount, startup/shutdown
│  ├─ web.py             # all routes, incl. stream-then-delete and ZIP streaming
│  ├─ core.py            # shared singletons (config, db, queue, cache)
│  ├─ render.py          # Jinja2 environment + filters
│  ├─ jobs.py            # JobManager, worker pool, SSE broadcasting
│  ├─ ytdl.py            # analyze() for single + playlist, download() with best-quality rules
│  ├─ sweeper.py         # orphan cleanup
│  ├─ guard.py           # rate limits, SSRF check, IP allow-list
│  ├─ db.py              # SQLite access
│  ├─ config.py          # env settings (pydantic-settings)
│  └─ templates/         # base.html, index.html, partials/*.html, history.html, settings.html
├─ static/               # pico.css, htmx.min.js, htmx-sse.js
├─ Dockerfile            # python:3.12-slim + ffmpeg + deno
├─ docker-compose.yml    # app + caddy, volume ./data
├─ Caddyfile             # {$DOMAIN} → app:8000
├─ requirements.txt      # fastapi, uvicorn, jinja2, yt-dlp, slowapi, zipstream-ng, pydantic-settings
└─ .env.example          # DOMAIN, BASE_PATH, SETTINGS_PATH, MAX_CONCURRENT, MAX_PLAYLIST_ITEMS, ALLOWED_IPS
```

## 10. Milestones

1. **Core**: `ytdl.py` with analyze (single + playlist) and download for both modes, tested from a script on each platform.
2. **Web**: HTMX pages, analyze card, playlist checklist, SSE progress, stream-then-delete delivery.
3. **Queue, groups and history**: worker pool, cancel and retry, ZIP delivery, metadata history, sweeper.
4. **Protection**: `BASE_PATH`, rate limits, SSRF guard, settings page, cookie upload, yt-dlp update.
5. **Deploy**: Docker + Caddy on Oracle Free, DuckDNS domain, smoke test on every platform.

## 11. Acceptance criteria
- A YouTube 4K video downloads at 2160p (MKV, Opus audio). MP4 output plays in the Windows media player and in VLC.
- "Audio, Original best" gives an Opus or M4A file with no re-encoding. "MP3" gives a 320 kbps file with tags and cover art.
- Public TikTok, Instagram reel, Facebook and X videos each download. TikTok has no watermark when the source offers that.
- A 20-item YouTube playlist in "Audio MP3, ZIP" mode gives one ZIP of 20 tagged and numbered MP3s. In "One by one" mode, 20 browser downloads start as the items finish.
- **No media file is left in `/data/tmp`** after its download completes. An unfetched file is gone within 35 minutes.
- History shows the link and its details after the file is gone, and **Download again** works.
- The root `/` returns 404. Going over the rate limits returns 429.

## 12. Out of scope for v1 (future)
- Subtitles and time-range clipping
- Multiple user accounts
- A browser extension or "share to" from a phone

## 13. Legal note
Download only content you own, have permission to download, or that the license allows. Downloading can break a platform's terms of service. Keep the URL private.
