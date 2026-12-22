# Fetchly

A self-hosted **video downloader** with a web UI. Paste a link from YouTube — or
[any of the 1000+ sites yt-dlp supports](https://github.com/yt-dlp/yt-dlp)
(france.tv, Vimeo, Dailymotion…) — and download it in the quality and format you
want. Follow channels, playlists, or your YouTube **Watch Later / subscriptions**
to auto-download new uploads straight to your NAS.

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) + FastAPI with a Next.js
dashboard. Ships as a single Docker image plus a small PO-token sidecar.

## Features

- **Download** any video / playlist / channel URL — preview, pick quality
  (Auto→4K, or audio-only) and format (MP4 / MKV / MP3 / M4A), and go.
- **Subscriptions** — follow channels/playlists; a scheduler auto-downloads new
  uploads, skipping anything already grabbed.
- **Mon YouTube** — connect your account (cookies) to grab your **Watch Later**,
  **liked videos** and **subscriptions** in one click.
- **Notifications** on finish / failure (Discord, Telegram, email, ntfy… via
  [Apprise](https://github.com/caronc/apprise)).
- **Jellyfin / Plex** metadata (`.nfo` + poster) and flexible file organization.
- **Disk guard**, bandwidth limit, subtitles, SponsorBlock, and more in Settings.

## Setup

The PO-token sidecar (`bgutil-provider`) is **required** — YouTube gates most
videos behind a proof-of-origin token it mints. Everything else (current yt-dlp,
the Deno JS runtime) is baked into the image, so it just works.

### Docker Compose (recommended)

```bash
git clone <repo-url> fetchly && cd fetchly
docker compose up -d
```

Open **http://localhost:6776**.

Created next to the compose file:

| Path           | Holds                                                |
| -------------- | ---------------------------------------------------- |
| `./downloads`  | your downloaded videos                               |
| `./config`     | settings, subscriptions, cookies, download archive   |

In `docker-compose.yml`, set `PUID` / `PGID` / `TZ` to your NAS user and zone so
files aren't owned by root.

### Plain Docker

Run the sidecar and the app on a shared network:

```bash
docker network create fetchly

docker run -d --name bgutil-provider --network fetchly --restart unless-stopped \
  brainicism/bgutil-ytdlp-pot-provider:latest

docker run -d --name fetchly --network fetchly -p 6776:6776 --restart unless-stopped \
  -v "$PWD/downloads:/downloads" \
  -v "$PWD/config:/config" \
  -e PUID=1000 -e PGID=1000 -e TZ=Europe/Paris \
  -e POT_PROVIDER_URL=http://bgutil-provider:4416 \
  ghcr.io/<owner>/fetchly:latest
```

Then open **http://localhost:6776**.

## Cookies (recommended for YouTube)

Some videos need a logged-in session. Export a `cookies.txt` (Netscape format)
from a browser with a "Get cookies.txt" extension, then paste it in **Settings →
Cookies YouTube** — no restart needed. Cookies are stored in `/config` and
auto-refreshed, so you rarely re-deposit them. They also unlock **Mon YouTube**
(Watch Later / liked / subscriptions) and clear the "confirm you're not a bot"
check. Tip: use a throwaway Google account.

## Security & exposure

Fetchly is a **single-user** app. Out of the box it has **no password**: anyone who
can reach it can read, add and delete your content.

- **Set a password** in *Réglages → Accès*, or with the `FETCHLY_PASSWORD`
  environment variable, which takes precedence. It covers the interface, the API and
  the media files. Podcast feeds stay reachable with the token in their link, since
  podcast apps can't log in.
- **Forgot it?** Delete `auth.json` from the config folder and restart the container.
- **Don't expose it directly to the internet**, even with a password. Reach it
  through a VPN (Tailscale, WireGuard), or put a reverse proxy (Caddy, Nginx,
  Traefik…) in front to add HTTPS, passing `X-Forwarded-Proto`. In that case, set
  `FETCHLY_PASSWORD` before the first start, so that nobody else can do it first.
- The container healthcheck must call `/api/health`, the one address that answers
  without a session. If your compose file still calls `/api/settings`, the container
  shows as unhealthy once a password is set.
- Model downloads (Whisper / embeddings) verify TLS by default. On a network with
  a TLS-intercepting proxy you can opt in to relaxed verification **for the
  download only** with `insecure_model_download` (config) or
  `FETCHLY_INSECURE_MODEL_DOWNLOAD=1` — leave it **off** otherwise.

## Development

```bash
pip install -r requirements-dev.txt
pytest            # pure-function + DB-integrity tests (no network, no models)
```

## Notes

- yt-dlp + YouTube is a moving target, and the copy baked into the image ages.
  The container therefore refreshes yt-dlp on every start; set
  `YTDLP_AUTO_UPDATE=0` to stay on the bundled version. If downloads still fail,
  `docker compose restart fetchly` picks up the newest nightly, and
  `docker logs fetchly` shows the `[yt-dlp] ERROR:` lines behind a failed job.
- Only download content you have the right to download.
