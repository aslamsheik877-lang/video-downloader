# Personal Video Downloader

Private, lightweight video downloader web app (max 30 min / 500 MB per video).

## Architecture

- `frontend/` — Static HTML/CSS/JS UI + Cloudflare Pages Function proxy (`functions/api/[[path]].js`)
- `backend/` — Python `ThreadingHTTPServer` + `yt-dlp` + `ffmpeg` (Docker, Railway)

## Environment Variables

| Variable | Where | Purpose |
| --- | --- | --- |
| `APP_TOKEN` | Railway + Cloudflare Pages | Shared secret header (`X-App-Token`) added server-side by the proxy |
| `ALLOWED_ORIGIN` | Railway | Allowed frontend origin (e.g. `https://your-site.pages.dev`) |
| `PUBLIC_BASE_URL` | Railway (optional) | Public backend URL for signed download links |
| `BACKEND_URL` | Cloudflare Pages | Railway backend base URL |
| `ALLOW_NO_AUTH` | Local dev only | `1` disables token check for local testing |
