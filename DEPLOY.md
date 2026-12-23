# Deploying for free on blitz.cloud (no credit card)

The pieces:
- **GitHub Actions** builds the Docker image every night and publishes it to GitHub's free registry (`ghcr.io`), so yt-dlp stays current.
- **blitz.cloud** runs that image and gives it an HTTPS address. Its free plan needs no card. Limits:
  - 512 MB memory shared by all your apps.
  - 10 GB storage.
  - No traffic quota, with speed capped at 50 Mbit/s.
  - Servers in the EU.

Use it as a **private tool for yourself**. blitz.cloud's terms forbid download services that make copyrighted works available to others.

## 1. Publish the image (one time)

1. Push this folder to a GitHub repository. Private is fine.
2. Open the repo's **Actions** tab and wait for the **Build image** run to turn green (about 2 minutes).
3. Make the image public, so blitz.cloud can pull it without a password:
   1. Go to GitHub â†’ your profile â†’ **Packages** â†’ **downloader** â†’ **Package settings**.
   2. Under **Danger Zone â†’ Change visibility**, choose **Public**.

   The image contains no secrets: all secrets live in blitz.cloud's Environment tab. The code repository stays private.

The image name is `ghcr.io/<your-github-username>/downloader:latest`.

## 2. Create the app on blitz.cloud

1. Sign up at **https://blitz.cloud**.
2. Click **Put an app online â†’ I have a Docker image**.
3. Type `ghcr.io/<your-github-username>/downloader` and pick the tag **latest**.
4. Give it a short name, for example `dl`. Your address becomes `https://dl.<account>.prod.page`.
5. On the check screen, confirm:
   - Port **8000**.
   - Kept folder **`/data`**. The image declares it as a volume, and it keeps history, settings and cookies.

   If either is missing, add it under **Advanced settings**.
6. Click **Put it online**.
7. Open the app's **Environment** tab, paste these variables, then click **Restart now**:

```
BASE_PATH=/<random 12+ characters, e.g. k3x9p2m7q1ab>
SETTINGS_PATH=<random 16+ characters>
SELF_UPDATE=0
PIN=<your PIN>
MIN_FREE_GB=0
MAX_CONCURRENT=1
RATE_PLAYLISTS_PER_HOUR=5
```

What they do:
- `SELF_UPDATE=0` hides the "Update yt-dlp" button. blitz.cloud resets the container on every restart, so an update made that way would be lost. Updates come from the nightly image instead.
- `MAX_CONCURRENT=1` keeps memory inside the free 512 MB.
- `PIN` asks for a code once per browser, which then stays unlocked for a year. Leave it out for no PIN. Changing it locks every browser out until the new PIN is entered. Wrong guesses are limited to 5 every 10 minutes.

8. Your app is at `https://<address>/<BASE_PATH>/`, and the settings page at `https://<address>/<BASE_PATH>/<SETTINGS_PATH>`. **Bookmark both.** With no login, the secret path works like a password, and the root address shows "not found".

**Sleep:** the app sleeps after 30 minutes without visitors. Opening it in your browser wakes it in about 10 seconds. If nobody opens it for 7 days, it is paused; restart it with one click in the dashboard.

## Install on your phone
- **Android (Chrome):** open the app, tap **⋮ → Add to Home screen → Install**. Then, in TikTok, YouTube or Instagram, tap **Share → Downloader**, and the link is fetched straight away.
- **iPhone (Safari):** tap **Share → Add to Home Screen**. iPhone doesn't allow websites in the share menu, so copy the link and use the **Paste** button.

## Updating
blitz.cloud checks the `latest` tag every night at about 04:00 UTC and installs a new image automatically. The GitHub build runs at 02:00 UTC, so both code changes and new yt-dlp versions arrive within a day. If a new version fails to start, blitz.cloud restores the previous one and switches automatic updates off. Use **Put this version back** in the dashboard if needed.

## Limits to keep in mind
- Files are prepared in `/data/tmp` and deleted as soon as you've downloaded them. The kept folder starts at 1 GB, so very large 4K videos may not fit. **1080p** is a good balance.
- For music, use **Audio â†’ Original best**. It's the highest quality and also the smallest file.
- If the app stops with exit code **137**, it ran out of memory. Keep `MAX_CONCURRENT=1` and avoid 4K.

## If downloads get blocked ("confirm you're not a bot" or "login required")
Cloud servers run in datacenters, and platforms sometimes block datacenter IPs. Upload cookies on the Settings page:
1. Install the *Get cookies.txt LOCALLY* browser extension.
2. Log in to the platform with a **secondary** account.
3. Export the cookies and upload the file for that platform.

---

## Alternative: any Linux VPS (Oracle, Azureâ€¦)
If you later get a VPS, run `deploy\deploy.ps1 -Server user@IP -Key <keyfile> -Domain <name>.duckdns.org -DuckToken <token>`. It installs Docker, sets up HTTPS with Caddy and a free DuckDNS domain, and starts everything. See `docker-compose.yml`.
