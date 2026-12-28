"""ASLAM Tools — private video-downloader backend (Railway).

Only download videos you own or have the rights/permission to download.
Private prototype: every API call needs the X-App-Token header matching
the APP_TOKEN environment variable. If APP_TOKEN is not set the API
refuses to run (except /health), unless ALLOW_NO_AUTH=1 is set
explicitly for local development only. Never set ALLOW_NO_AUTH in
production.

Environment variables:
  APP_TOKEN       shared secret; the Cloudflare Pages Function adds it
                  server-side, it never appears in browser code.
  ALLOWED_ORIGIN  comma-separated browser origins allowed by CORS,
                  e.g. https://tools.pages.dev
  PUBLIC_BASE_URL optional public URL of this backend, used to build
                  signed file-download links (otherwise derived from
                  the request Host header).
  YTDLP_COOKIES   optional Netscape cookies.txt content (plain text or
                  base64-encoded) for sites requiring cookies (e.g.
                  YouTube bot-check on datacenter IPs). Never commit.
  PORT            port to listen on (Railway sets this).
  ALLOW_NO_AUTH   "1" = local dev only, skip token checks.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

MAX_DURATION_SECONDS = 30 * 60
MAX_FILE_BYTES = 500 * 1024 * 1024
MAX_BODY_BYTES = 16 * 1024
SIGNED_URL_TTL_SECONDS = 10 * 60
JOB_TTL_SECONDS = 30 * 60
RATE_LIMITS = {"/api/info": (30, 3600), "/api/jobs": (10, 3600)}  # per IP

APP_TOKEN = os.environ.get("APP_TOKEN", "").strip()
ALLOW_NO_AUTH = os.environ.get("ALLOW_NO_AUTH", "").strip() == "1"
ALLOWED_ORIGINS = {
    o.strip() for o in os.environ.get("ALLOWED_ORIGIN", "").split(",") if o.strip()
}
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
YTDLP_COOKIES_RAW = os.environ.get("YTDLP_COOKIES", "")


def _decode_cookies(raw: str) -> bytes:
    text = (raw or "").strip()
    if not text:
        return b""
    # Plain Netscape cookies.txt (tab-separated fields or header comment)
    if "\t" in text or text.startswith("# Netscape"):
        return text.replace("\r\n", "\n").encode("utf-8")
    # Otherwise try base64-encoded cookies.txt
    try:
        decoded = base64.b64decode(text, validate=True)
        if b"\t" in decoded or decoded.startswith(b"# Netscape"):
            return decoded.replace(b"\r\n", b"\n")
    except Exception:
        pass
    return b""


YTDLP_COOKIES_BYTES = _decode_cookies(YTDLP_COOKIES_RAW)


def _create_temp_cookiefile() -> str | None:
    if not YTDLP_COOKIES_BYTES:
        return None
    fd, path = tempfile.mkstemp(prefix="ytdlp-cookies-", suffix=".txt")
    try:
        os.write(fd, YTDLP_COOKIES_BYTES)
    finally:
        os.close(fd)
    return path


def _remove_file_quiet(path: str | None) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass

FORMATS = {
    "144": "bestvideo[height<=144]+bestaudio/best[height<=144]/best",
    "240": "bestvideo[height<=240]+bestaudio/best[height<=240]/best",
    "360": "bestvideo[height<=360]+bestaudio/best[height<=360]/best",
    "480": "bestvideo[height<=480]+bestaudio/best[height<=480]/best",
    "720": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
    "1080": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
    "audio": "bestaudio/best",
    "audio_48": "bestaudio/best",
    "audio_128": "bestaudio/best",
    "audio_256": "bestaudio/best",
    "audio_128_m4a": "bestaudio[ext=m4a]/bestaudio/best",
}

AUDIO_POSTPROCESSORS = {
    "audio": ("mp3", "192"),
    "audio_48": ("mp3", "48"),
    "audio_128": ("mp3", "128"),
    "audio_256": ("mp3", "256"),
    "audio_128_m4a": ("m4a", "128"),
}

_jobs: dict = {}
_jobs_lock = threading.Lock()
_download_semaphore = threading.Semaphore(1)  # one download at a time
_rate: dict = {}
_rate_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
def _signing_key() -> bytes:
    return (APP_TOKEN or "dev-no-auth-local-only").encode()


def make_signature(job_id: str, expires: int) -> str:
    msg = f"{job_id}.{expires}".encode()
    return hmac.new(_signing_key(), msg, hashlib.sha256).hexdigest()


def signature_ok(job_id: str, expires: str, sig: str) -> bool:
    try:
        exp = int(expires)
    except (TypeError, ValueError):
        return False
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(make_signature(job_id, exp), sig or "")


def validate_url(url: str) -> str:
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Sahi http/https video link dein.")
    return url


def check_duration(info: dict) -> None:
    duration = info.get("duration")
    if duration and duration > MAX_DURATION_SECONDS:
        raise ValueError("Video 30 minute se lambi hai — prototype limit hai.")


def rate_limited(ip: str, path: str) -> bool:
    limit, window = RATE_LIMITS[path]
    now = time.time()
    with _rate_lock:
        hits = [t for t in _rate.get((ip, path), []) if now - t < window]
        if len(hits) >= limit:
            _rate[(ip, path)] = hits
            return True
        hits.append(now)
        _rate[(ip, path)] = hits
        return False


def cleanup_expired_jobs() -> None:
    now = time.time()
    with _jobs_lock:
        expired = [jid for jid, j in _jobs.items() if now - j["created"] > JOB_TTL_SECONDS]
        for jid in expired:
            job = _jobs.pop(jid)
            if job.get("tmp"):
                shutil.rmtree(job["tmp"], ignore_errors=True)


def _estimate_bytes(duration: int | float | None, kbps: int) -> int | None:
    if not duration or duration <= 0:
        return None
    return int(duration * (kbps * 1000 / 8))


def _best_video_size(formats: list, height: int, duration: int | float | None) -> int | None:
    audio_bytes = None
    best_video = None
    for f in formats or []:
        sz = f.get("filesize") or f.get("filesize_approx")
        vcodec = f.get("vcodec") or "none"
        acodec = f.get("acodec") or "none"
        if vcodec == "none" and acodec != "none" and sz:
            if audio_bytes is None or sz > audio_bytes:
                audio_bytes = int(sz)
        elif vcodec != "none" and (f.get("height") or 0) <= height and sz:
            if best_video is None or (f.get("height") or 0) > best_video[0] or (
                (f.get("height") or 0) == best_video[0] and sz > best_video[1]
            ):
                best_video = (f.get("height") or 0, int(sz))
    if best_video:
        return best_video[1] + (audio_bytes or 0)
    fallback_kbps = {144: 180, 240: 360, 360: 700, 480: 1200, 720: 2500, 1080: 4500}.get(height)
    return _estimate_bytes(duration, fallback_kbps) if fallback_kbps else None


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:80]


# ---------------------------------------------------------------- yt-dlp
def _log_download_error(exc: Exception) -> None:
    # Server-side diagnosis only: strip URLs so links/tokens never log.
    msg = re.sub(r"https?://\S+", "<url>", str(exc))[:300]
    print(f"yt-dlp error: {type(exc).__name__}: {msg}", flush=True)


def get_info(url: str) -> dict:
    cookiefile = _create_temp_cookiefile()
    try:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "socket_timeout": 30,
            "js_runtimes": {"node": {}},
            "remote_components": ["ejs:github"],
        }
        if cookiefile:
            opts["cookiefile"] = cookiefile
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    finally:
        _remove_file_quiet(cookiefile)
    if info.get("_type") == "playlist":
        raise ValueError("Playlist support nahi hai — ek video ka link dein.")
    check_duration(info)
    duration = info.get("duration")
    formats = info.get("formats") or []
    sizes = {
        "audio_128_m4a": _estimate_bytes(duration, 128),
        "audio_128": _estimate_bytes(duration, 128),
        "audio_48": _estimate_bytes(duration, 48),
        "audio_256": _estimate_bytes(duration, 256),
        "144": _best_video_size(formats, 144, duration),
        "240": _best_video_size(formats, 240, duration),
        "360": _best_video_size(formats, 360, duration),
        "480": _best_video_size(formats, 480, duration),
        "720": _best_video_size(formats, 720, duration),
        "1080": _best_video_size(formats, 1080, duration),
    }
    return {
        "title": info.get("title"),
        "uploader": info.get("uploader"),
        "duration": duration,
        "thumbnail": info.get("thumbnail"),
        "sizes": sizes,
    }


def run_job(job_id: str, url: str, quality: str, custom_name: str = "") -> None:
    with _download_semaphore:  # queue: one download at a time
        tmp = Path(tempfile.mkdtemp(prefix="aslam-dl-"))
        cookiefile = _create_temp_cookiefile()
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is None:
                _remove_file_quiet(cookiefile)
                shutil.rmtree(tmp, ignore_errors=True)
                return
            job.update(status="downloading", tmp=str(tmp))

        def hook(d):
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                if total:
                    with _jobs_lock:
                        if job_id in _jobs:
                            _jobs[job_id]["progress"] = min(99, round(done * 100 / total))

        try:
            safe_stem = _sanitize_filename(custom_name)
            outtmpl = str(tmp / (f"{safe_stem}.%(ext)s" if safe_stem else "%(title).80s.%(ext)s"))
            opts = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "format": FORMATS[quality],
                "outtmpl": outtmpl,
                "max_filesize": MAX_FILE_BYTES,
                "merge_output_format": "mp4",
                "socket_timeout": 30,
                "retries": 2,
                "js_runtimes": {"node": {}},
                "remote_components": ["ejs:github"],
                "progress_hooks": [hook],
            }
            if cookiefile:
                opts["cookiefile"] = cookiefile
            if quality in AUDIO_POSTPROCESSORS:
                codec, bitrate = AUDIO_POSTPROCESSORS[quality]
                opts.pop("merge_output_format", None)
                opts["postprocessors"] = [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": codec,
                    "preferredquality": bitrate,
                }]
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if info.get("_type") == "playlist":
                    raise ValueError("Playlist support nahi hai — ek video ka link dein.")
                check_duration(info)
                ydl.download([url])
            files = [p for p in tmp.iterdir() if p.is_file()]
            if not files:
                raise RuntimeError("Download ke baad file nahi mili.")
            path = max(files, key=lambda p: p.stat().st_size)
            with _jobs_lock:
                if job_id in _jobs:
                    _jobs[job_id].update(
                        status="ready", progress=100,
                        file_path=str(path), file_name=path.name,
                    )
        except ValueError as exc:
            _fail_job(job_id, str(exc), tmp)
        except DownloadError as exc:
            _log_download_error(exc)
            _fail_job(job_id, "Site se video nahi mil saki. Link check karein, "
                              "ya site server ko block kar rahi ho sakti hai.", tmp)
        except Exception:
            _fail_job(job_id, "Server error — dobara try karein.", tmp)
        finally:
            _remove_file_quiet(cookiefile)


def _fail_job(job_id: str, message: str, tmp: Path) -> None:
    shutil.rmtree(tmp, ignore_errors=True)
    with _jobs_lock:
        if job_id in _jobs:
            _jobs[job_id].update(status="error", error=message, tmp=None)


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    # -- plumbing
    def _cors_origin(self):
        origin = self.headers.get("Origin", "")
        return origin if origin in ALLOWED_ORIGINS else None

    def _send_json(self, code: int, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _client_ip(self) -> str:
        fwd = self.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[0].strip() if fwd else self.client_address[0]

    def _auth_ok(self) -> bool:
        if ALLOW_NO_AUTH:
            return True
        if not APP_TOKEN:
            return False
        return hmac.compare_digest(
            self.headers.get("X-App-Token", ""), APP_TOKEN)

    def _require_auth(self) -> bool:
        if not APP_TOKEN and not ALLOW_NO_AUTH:
            self._send_json(503, {"error": "Server configured nahi hai "
                                           "(APP_TOKEN set nahi)."})
            return False
        if not self._auth_ok():
            self._send_json(401, {"error": "Unauthorized — token ghalat ya missing hai."})
            return False
        return True

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise ValueError("Request bohat bari hai.")
        return json.loads(self.rfile.read(length) or b"{}")

    def _base_url(self) -> str:
        if PUBLIC_BASE_URL:
            return PUBLIC_BASE_URL
        host = self.headers.get("Host", "localhost")
        proto = self.headers.get("X-Forwarded-Proto") or (
            "http" if host.startswith(("localhost", "127.")) else "https")
        return f"{proto}://{host}"

    # -- routes
    def do_OPTIONS(self):  # noqa: N802
        origin = self._cors_origin()
        self.send_response(204)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-App-Token")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        cleanup_expired_jobs()
        m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]+)", path)
        if m:
            self._job_status(m.group(1))
            return
        m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]+)/file", path)
        if m:
            self._job_file(m.group(1), parse_qs(parsed.query))
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        cleanup_expired_jobs()
        try:
            if path not in RATE_LIMITS:
                self._send_json(404, {"error": "Not found"})
                return
            if not self._require_auth():
                return
            if rate_limited(self._client_ip(), path):
                self._send_json(429, {"error": "Bohat zyada requests — "
                                               "thodi dair baad try karein."})
                return
            payload = self._read_json()
            url = validate_url(payload.get("url", ""))
            if path == "/api/info":
                self._send_json(200, get_info(url))
            else:  # /api/jobs
                quality = str(payload.get("quality", "720"))
                if quality not in FORMATS:
                    raise ValueError("Invalid quality option selected.")
                custom_name = str(payload.get("filename", "") or "")
                job_id = secrets.token_urlsafe(16)
                with _jobs_lock:
                    _jobs[job_id] = {"status": "queued", "progress": 0,
                                     "created": time.time(), "error": None,
                                     "tmp": None, "file_path": None,
                                     "file_name": None}
                threading.Thread(target=run_job, args=(job_id, url, quality, custom_name),
                                 daemon=True).start()
                self._send_json(202, {"job_id": job_id, "status": "queued"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except DownloadError as exc:
            _log_download_error(exc)
            # 422 (not 502): a 502 body gets replaced by Cloudflare's own
            # error page, hiding this JSON message from the frontend.
            self._send_json(422, {"error": "Site se video nahi mil saki. Link "
                                           "check karein, ya site server ko "
                                           "block kar rahi ho sakti hai."})
        except Exception:
            self._send_json(500, {"error": "Server error — dobara try karein."})

    def _job_status(self, job_id: str) -> None:
        if not self._require_auth():
            return
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is None:
                self._send_json(404, {"error": "Job nahi mila — shayad expire ho gaya."})
                return
            data = {"job_id": job_id, "status": job["status"],
                    "progress": job["progress"], "error": job["error"]}
            if job["status"] == "ready":
                expires = int(time.time()) + SIGNED_URL_TTL_SECONDS
                sig = make_signature(job_id, expires)
                data["download_url"] = (
                    f"{self._base_url()}/api/jobs/{job_id}/file"
                    f"?exp={expires}&sig={sig}")
                data["file_name"] = job["file_name"]
        self._send_json(200, data)

    def _job_file(self, job_id: str, query: dict) -> None:
        # Browser downloads directly from Railway with a signed link,
        # so this route checks the signature instead of the app token.
        exp = (query.get("exp") or [""])[0]
        sig = (query.get("sig") or [""])[0]
        if not signature_ok(job_id, exp, sig):
            self._send_json(403, {"error": "Download link ghalat ya expire ho gaya hai."})
            return
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is None or job["status"] != "ready" or not job["file_path"]:
                self._send_json(404, {"error": "File tayyar nahi ya expire ho gayi."})
                return
            path = Path(job["file_path"])
            tmp = job["tmp"]
        if not path.is_file():
            self._send_json(404, {"error": "File nahi mili — dobara download karein."})
            return
        safe_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", path.name) or "video"
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition",
                             f'attachment; filename="{safe_name}"')
            self.send_header("Content-Length", str(path.stat().st_size))
            self.end_headers()
            with path.open("rb") as fh:
                shutil.copyfileobj(fh, self.wfile)
        finally:
            # One-time delivery: delete temp files and forget the job.
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            with _jobs_lock:
                _jobs.pop(job_id, None)

    def log_message(self, *args):  # keep logs clean, no URLs/tokens
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    mode = "DEV NO-AUTH" if ALLOW_NO_AUTH else ("token auth" if APP_TOKEN else "UNCONFIGURED")
    print(f"ASLAM Tools backend on 0.0.0.0:{port} ({mode})")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
