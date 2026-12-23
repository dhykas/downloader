# Deploying for free on ClawCloud Run (no credit card)

The pieces:
- **GitHub Actions** builds the Docker image and publishes it to GitHub's free registry (`ghcr.io`). It rebuilds every Monday so yt-dlp stays current.
- **ClawCloud Run** runs that image and gives it a free HTTPS address.

You need a GitHub account older than 180 days, which gives **$5 of free credit every month**.

## 1. Publish the image (one time)

1. Push this folder to a GitHub repository. Private is fine.
2. Open the repo's **Actions** tab and wait for the **Build image** run to turn green (about 4 minutes).
3. Make the image public, so ClawCloud can pull it without a password:
   1. Go to GitHub → your profile → **Packages** → **downloader** → **Package settings**.
   2. Under **Change visibility**, choose **Public**.

   The image contains no secrets: all secrets live in ClawCloud's environment variables.

The image name is `ghcr.io/<your-github-username>/downloader:latest`.

## 2. Create the app on ClawCloud Run

1. Go to **https://run.claw.cloud** and **sign in with GitHub**.
2. Pick a region close to you, for example *Singapore* or *Japan*.
3. Open **App Launchpad → Create App** and fill in these fields:

| Field | Value |
|---|---|
| Application name | `downloader` |
| Image | Public, `ghcr.io/<your-github-username>/downloader:latest` |
| Usage | Fixed, **1 instance** |
| CPU / Memory | **0.5 vCPU / 1 GB** (check that the price estimate stays under the free $5 a month) |
| Network | Container port **8000**, **Enable Internet Access** on. ClawCloud then gives you an `https://….clawcloudrun.com` address |
| Environment variables | see below |
| Local storage | Mount path **`/data`**, size **4 Gi** (keeps history and cookies, and holds files briefly while they're prepared) |

Environment variables:

```
BASE_PATH=/<random 12 characters, e.g. k3x9p2m7q1ab>
SETTINGS_PATH=settings-<random 10 characters>
MIN_FREE_GB=0.5
MAX_CONCURRENT=2
RATE_PLAYLISTS_PER_HOUR=5
```

4. Click **Deploy** and wait until the app shows *Running*.
5. Your app is at `https://<public-address>/<BASE_PATH>/`, and the settings page at `https://<public-address>/<BASE_PATH>/<SETTINGS_PATH>`. **Bookmark both.** With no login, the secret path works like a password, and the root address shows "not found".

## Updating
- **Code changes:** push to `main`, wait for the GitHub Action to finish, then click **Restart** on the app in ClawCloud. Use the `:latest` tag so a restart pulls the new image.
- **yt-dlp only:** use the **Update yt-dlp** button on the Settings page, or let the weekly automatic rebuild handle it and restart the app.

## Keeping inside the free 10 GB of traffic
- Every file you download counts once, as outbound traffic from ClawCloud. Fetching it from YouTube or TikTok counts as inbound. ClawCloud's network docs say only outbound is billed; check your usage page in the first week to confirm.
- Video size grows fast with resolution. **1080p** is a good balance; save **4K** for videos you really want.
- For music, use **Audio → Original best**. It's the highest quality and also the smallest file.
- Check usage under **Cost Center** in ClawCloud. Traffic beyond 10 GB is charged from your credit (about $0.05 per GB).

## If downloads get blocked ("confirm you're not a bot" or "login required")
ClawCloud runs in a datacenter, and platforms sometimes block datacenter IPs. Try these in order:
1. Go to Settings → **Update yt-dlp**.
2. Upload cookies on the Settings page.
   - Install the *Get cookies.txt LOCALLY* browser extension.
   - Log in to the platform with a **secondary** account.
   - Export the cookies and upload the file for that platform.

---

## Alternative: any Linux VPS (Oracle, Azure for Students…)
If you later get a VPS, run `deploy\deploy.ps1 -Server user@IP -Key <keyfile> -Domain <name>.duckdns.org -DuckToken <token>`. It installs Docker, sets up HTTPS with Caddy and a free DuckDNS domain, and starts everything. See `docker-compose.yml`.
