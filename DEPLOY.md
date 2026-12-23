# Deploying for free on Railway (no credit card)

The pieces:
- **GitHub Actions** builds the Docker image and publishes it to GitHub's free registry (`ghcr.io`). It rebuilds every Monday so yt-dlp stays current.
- **Railway** runs that image and gives it a free HTTPS address.

Railway's free plan needs no card. It gives **$5 of usage credit every month**, with at most 0.5 GB RAM per service and a 0.5 GB volume. New accounts start with a 30-day trial that allows up to 1 GB RAM. When the $5 runs out, the app stops until the next month. Railway decides how much of the trial you get from the age and activity of your GitHub account.

## 1. Publish the image (one time)

1. Push this folder to a GitHub repository. Private is fine.
2. Open the repo's **Actions** tab and wait for the **Build image** run to turn green (about 2 minutes).
3. Make the image public, so Railway can pull it without a password:
   1. Go to GitHub → your profile → **Packages** → **downloader** → **Package settings**.
   2. Under **Danger Zone → Change visibility**, choose **Public**.

   The image contains no secrets: all secrets live in Railway's variables. The code repository stays private.

The image name is `ghcr.io/<your-github-username>/downloader:latest`.

## 2. Create the app on Railway

1. Go to **https://railway.com** and **sign in with GitHub**.
2. Click **New Project → Docker Image** and enter `ghcr.io/<your-github-username>/downloader:latest`.
3. Open the new service and set these:

| Where | Value |
|---|---|
| **Variables** | see below |
| **Volume** (right-click the service → *Attach volume*) | Mount path **`/data`**. Keeps history, settings and cookies. |
| **Settings → Networking → Generate Domain** | Port **8000**. Railway then gives you an `https://….up.railway.app` address. |
| **Settings → Region** | The one closest to you, for example *Southeast Asia*. |

Variables:

```
BASE_PATH=/<random 12+ characters, e.g. k3x9p2m7q1ab>
SETTINGS_PATH=<random 16+ characters>
TMP_PATH=/tmp/dl
MIN_FREE_GB=0.5
MAX_CONCURRENT=1
RATE_PLAYLISTS_PER_HOUR=5
```

`TMP_PATH` puts files being prepared on the container's own disk, because the 0.5 GB volume is too small for large videos. `MAX_CONCURRENT=1` keeps memory under 0.5 GB.

4. Click **Deploy** and wait until the service shows *Active*.
5. Your app is at `https://<public-address>/<BASE_PATH>/`, and the settings page at `https://<public-address>/<BASE_PATH>/<SETTINGS_PATH>`. **Bookmark both.** With no login, the secret path works like a password, and the root address shows "not found".

The app sleeps after 5 to 10 minutes with no activity and wakes on the next visit. The first page load after a sleep takes a few seconds.

## Updating
- **Code changes:** push to `main`, wait for the GitHub Action to finish, then click **Redeploy** on the service in Railway. It pulls the new `:latest` image.
- **yt-dlp only:** use the **Update yt-dlp** button on the Settings page, or let the weekly automatic rebuild handle it and redeploy.

## Staying inside the free $5
- Outbound traffic costs $0.05 per GB, so 10 GB of downloads a month is about $0.50. Memory and CPU use the rest of the credit while the app is awake.
- Video size grows fast with resolution. **1080p** is a good balance; save **4K** for videos you really want.
- For music, use **Audio → Original best**. It's the highest quality and also the smallest file.
- Check usage under **Workspace → Usage** in Railway during the first week.

## If downloads get blocked ("confirm you're not a bot" or "login required")
Railway runs in a datacenter, and platforms sometimes block datacenter IPs. Try these in order:
1. Go to Settings → **Update yt-dlp**.
2. Upload cookies on the Settings page.
   - Install the *Get cookies.txt LOCALLY* browser extension.
   - Log in to the platform with a **secondary** account.
   - Export the cookies and upload the file for that platform.

---

## Alternative: any Linux VPS (Oracle, Azure for Students…)
If you later get a VPS, run `deploy\deploy.ps1 -Server user@IP -Key <keyfile> -Domain <name>.duckdns.org -DuckToken <token>`. It installs Docker, sets up HTTPS with Caddy and a free DuckDNS domain, and starts everything. See `docker-compose.yml`.
