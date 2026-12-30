# language: Python 3.12+, file: app.py
# runtime: Flask 3 — Vercel zero-config Python entrypoint (root `app.py`), or local `python app.py`
# target: Link Vault — a URL vault that opens only after a YouTube-subscription screenshot
#         is confirmed by the Gemini API (Google AI Studio key).
#
# *Vercel's Python runtime is serverless: the local filesystem is read-only except /tmp and
#  /tmp is wiped on cold start. Links persist across deployments only when Upstash Redis
#  (Vercel Marketplace) env vars are present; otherwise the store falls back to a JSON file
#  (data/links.json locally, /tmp on Vercel).*

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, make_response, redirect, request, send_from_directory, url_for

try:  # local dev convenience; on Vercel env vars come from project settings
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except Exception:  # python-dotenv missing is fine — env vars still work
    pass


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT / "public"
IS_VERCEL = bool(os.getenv("VERCEL"))

COOKIE_NAME = "vault_pass"
MAX_IMAGE_BYTES = 4 * 1024 * 1024          # stays under Vercel's ~4.5 MB function body cap
MAX_REQUEST_BYTES = 5 * 1024 * 1024
ALLOWED_MIME = ("image/jpeg", "image/png", "image/webp")
DEFAULT_MODEL = "gemini-helium"            # current stable Gemini 4 flash-class model (Google AI Studio)
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# The one channel the gate accepts. Env vars override, but the default is locked
# to this channel so a screenshot from any other channel always fails.
DEFAULT_CHANNEL_NAME = "Uzzal X Cheats"
DEFAULT_CHANNEL_HANDLE = "@uzzalxcheats"
DEFAULT_CHANNEL_URL = "https://www.youtube.com/@uzzalxcheats"

# Short links: /s/<slug>. 32-char alphabet without 0/o/1/l/i so a shared code is unambiguous.
SLUG_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
SLUG_LEN = 6
SLUG_RE = re.compile(r"^[a-z0-9]{3,24}$")

# Setup-video task: every link can carry one YouTube video the visitor must like + comment on.
YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YT_URL_PATTERNS = (
    re.compile(r"(?:youtube\.com|youtube-nocookie\.com)/watch\?(?:[^#]*&)?v=([A-Za-z0-9_-]{11})"),
    re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/shorts/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/live/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/embed/([A-Za-z0-9_-]{11})"),
)
YT_WATCH_URL = "https://www.youtube.com/watch?v={vid}"
YT_THUMB_URL = "https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
YT_OEMBED_URL = "https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json"

# Visitor page: three.js CDN + the brijmohan.org ad units (which pull creatives from arbitrary
# https hosts, hence the https: entries for img/connect/frame and inline script tolerance).
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://brijmohan.org https://*.brijmohan.org; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://brijmohan.org https://*.brijmohan.org; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://i.ytimg.com https:; "
    "connect-src 'self' https:; "
    "frame-src 'self' https:; "
    "worker-src 'self' blob:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

# Admin panel: no ads, no third-party scripts.
ADMIN_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://i.ytimg.com; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

app = Flask(__name__, static_folder=str(PUBLIC_DIR), static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
app.config["JSON_SORT_KEYS"] = False


# ---------------------------------------------------------------------------
# Settings (read per request so env changes / tests apply without a restart)
# ---------------------------------------------------------------------------

def env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None or value == "" else value


def get_settings() -> dict:
    channel_name = env("CHANNEL_NAME", DEFAULT_CHANNEL_NAME).strip() or DEFAULT_CHANNEL_NAME
    channel_handle = env("CHANNEL_HANDLE", DEFAULT_CHANNEL_HANDLE).strip() or DEFAULT_CHANNEL_HANDLE
    channel_url = env("CHANNEL_URL", DEFAULT_CHANNEL_URL).strip() or DEFAULT_CHANNEL_URL
    channel_configured = bool(channel_name or channel_handle)
    want_match = env("REQUIRE_CHANNEL_MATCH", "1").strip() != "0"
    try:
        min_conf = int(env("MIN_CONFIDENCE", "70"))
    except ValueError:
        min_conf = 70
    min_conf = max(0, min(100, min_conf))
    try:
        session_hours = float(env("SESSION_HOURS", "24"))
    except ValueError:
        session_hours = 24.0
    session_hours = max(0.1, min(24 * 30, session_hours))
    return {
        "site_name": env("SITE_NAME", "Uzzal X Cheats").strip() or "Uzzal X Cheats",
        "channel_name": channel_name,
        "channel_handle": channel_handle,
        "channel_url": channel_url,
        "channel_configured": channel_configured,
        "require_channel_match": channel_configured and want_match,
        "min_confidence": min_conf,
        "session_hours": session_hours,
        "model": env("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
    }


def signing_secret() -> str:
    """HMAC key for visitor unlock tokens. On Vercel a real SECRET_KEY is mandatory."""
    configured = env("SECRET_KEY")
    if configured:
        return configured
    return "local-dev-insecure-secret-set-SECRET_KEY" if not IS_VERCEL else ""


def secrets_ready() -> bool:
    """Allow local dev without SECRET_KEY; refuse to sign tokens on Vercel without one."""
    return bool(env("SECRET_KEY")) or not IS_VERCEL


# ---------------------------------------------------------------------------
# In-memory sliding-window counter (best effort on serverless: per instance)
# ---------------------------------------------------------------------------

class WindowCounter:
    def __init__(self) -> None:
        self._events: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def count(self, key: str, window: float) -> int:
        now = time.time()
        with self._lock:
            fresh = [t for t in self._events.get(key, []) if now - t < window]
            if fresh:
                self._events[key] = fresh
            else:
                self._events.pop(key, None)
            return len(fresh)

    def record(self, key: str) -> None:
        now = time.time()
        with self._lock:
            self._events.setdefault(key, []).append(now)
            if len(self._events) > 4000:  # prune stale keys so memory cannot grow unbounded
                cutoff = now - 3600
                self._events = {k: v for k, v in self._events.items() if v and v[-1] > cutoff}


COUNTER = WindowCounter()


def client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.headers.get("X-Real-IP") or request.remote_addr or "unknown"


# ---------------------------------------------------------------------------
# Signed tokens (visitor unlock cookie)
# ---------------------------------------------------------------------------

def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(scope: str, ttl_seconds: int, extra: dict | None = None) -> str:
    secret = signing_secret()
    payload = {"s": scope, "exp": int(time.time()) + int(ttl_seconds), "n": uuid.uuid4().hex[:8]}
    if extra:
        payload.update(extra)
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest()
    return f"{_b64e(raw)}.{_b64e(sig)}"


def read_token(token: str, scope: str) -> dict | None:
    secret = signing_secret()
    if not token or not secret or "." not in token:
        return None
    body_part, sig_part = token.rsplit(".", 1)
    try:
        raw = _b64d(body_part)
        sig = _b64d(sig_part)
    except Exception:
        return None
    expected = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("s") != scope:
        return None
    try:
        if int(payload.get("exp", 0)) < time.time():
            return None
    except (TypeError, ValueError):
        return None
    return payload


def _cookie_secure() -> bool:
    proto = request.headers.get("X-Forwarded-Proto", "")
    return bool(IS_VERCEL) or env("COOKIE_SECURE", "").strip() == "1" or request.is_secure or proto == "https"


# ---------------------------------------------------------------------------
# Link storage: Upstash Redis REST (persistent on Vercel) or a local JSON file
# ---------------------------------------------------------------------------

class StorageError(RuntimeError):
    """Storage backend could not be reached or answered with an error."""


def upstash_creds() -> tuple[str, str]:
    url = env("UPSTASH_REDIS_REST_URL") or env("KV_REST_API_URL")
    token = env("UPSTASH_REDIS_REST_TOKEN") or env("KV_REST_API_TOKEN")
    if url and token:
        return url.rstrip("/"), token
    return "", ""


def parse_youtube_video_id(url: str) -> str | None:
    """Pull the 11-char video id out of a YouTube watch / shorts / live / embed / youtu.be URL."""
    text = str(url or "").strip()
    if not text:
        return None
    if YT_ID_RE.match(text):
        return text
    for pattern in YT_URL_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def resolve_video(video_url: str) -> dict:
    """Canonical video info for a setup-video URL. oEmbed (no API key) fills title/author/thumb;
    if the lookup fails the link still saves and the video id alone drives the AI check."""
    vid = parse_youtube_video_id(video_url)
    if not vid:
        return {"video_url": "", "video_id": "", "video_title": "", "video_author": "", "video_thumbnail": ""}
    info = {
        "video_url": YT_WATCH_URL.format(vid=vid),
        "video_id": vid,
        "video_title": "",
        "video_author": "",
        "video_thumbnail": YT_THUMB_URL.format(vid=vid),
    }
    try:
        req = urllib.request.Request(
            YT_OEMBED_URL.format(vid=vid),
            headers={"User-Agent": "Mozilla/5.0 (compatible; UzzalXCheatsVault/1.0)", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=6) as res:
            data = json.loads(res.read().decode("utf-8", "replace"))
        if isinstance(data, dict):
            info["video_title"] = str(data.get("title") or "").strip()[:180]
            info["video_author"] = str(data.get("author_name") or "").strip()[:120]
            thumb = str(data.get("thumbnail_url") or "").strip()
            if thumb.startswith("https://"):
                info["video_thumbnail"] = thumb[:400]
    except Exception:  # offline / oEmbed hiccup — the id is still enough for the task
        pass
    return info


def new_slug(taken: set[str]) -> str:
    """A fresh short code that is not in `taken`."""
    while True:
        code = "".join(secrets.choice(SLUG_ALPHABET) for _ in range(SLUG_LEN))
        if code not in taken:
            return code


def _clean_link(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()[:140]
    url = str(raw.get("url") or "").strip()[:2000]
    if not title or not url:
        return None
    link_id = str(raw.get("id") or uuid.uuid4().hex[:10])
    slug = str(raw.get("slug") or "").strip().lower()
    if not SLUG_RE.match(slug):
        # legacy/seeded entries without a slug: derive one from the id (stable across reads)
        slug = re.sub(r"[^a-z0-9]", "", link_id.lower())[:24]
        if len(slug) < 3:
            slug = uuid.uuid4().hex[:6]
    video_url = str(raw.get("video_url") or "").strip()[:500]
    video_id = str(raw.get("video_id") or "").strip()
    if not YT_ID_RE.match(video_id):
        video_id = parse_youtube_video_id(video_url) or ""
    if video_id:
        video_url = YT_WATCH_URL.format(vid=video_id)
    else:
        video_url = ""
    return {
        "id": link_id,
        "slug": slug,
        "title": title,
        "url": url,
        "description": str(raw.get("description") or "").strip()[:600],
        "tag": str(raw.get("tag") or "").strip()[:30],
        "added_at": str(raw.get("added_at") or ""),
        "video_url": video_url,
        "video_id": video_id,
        "video_title": str(raw.get("video_title") or "").strip()[:180] if video_id else "",
        "video_author": str(raw.get("video_author") or "").strip()[:120] if video_id else "",
        "video_thumbnail": (str(raw.get("video_thumbnail") or "").strip()[:400] or YT_THUMB_URL.format(vid=video_id))
        if video_id
        else "",
    }


def _clean_links(raw_list: list) -> list[dict]:
    out = []
    for item in raw_list:
        cleaned = _clean_link(item)
        if cleaned:
            out.append(cleaned)
    return out


class LinkStore:
    KEY = "linkvault:links:v1"

    def __init__(self) -> None:
        self.url, self.token = upstash_creds()

    @property
    def backend(self) -> str:
        return "upstash" if self.url else "file"

    def persistent(self) -> bool:
        return bool(self.url) or not IS_VERCEL

    # -- low level ---------------------------------------------------------
    def _upstash(self, *command: str):
        """Run one Redis command via Upstash REST: POST <base> with a JSON array body."""
        body = json.dumps(list(command)).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                payload = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise StorageError(f"upstash http {exc.code}: {detail}") from exc
        except Exception as exc:  # network failures, timeouts, bad JSON
            raise StorageError(f"upstash unreachable: {exc}") from exc
        if isinstance(payload, dict) and payload.get("error"):
            raise StorageError(f"upstash error: {payload['error']}")
        return payload.get("result") if isinstance(payload, dict) else None

    def _file_path(self) -> Path:
        override = env("LINKS_FILE")
        if override:
            return Path(override)
        if IS_VERCEL:
            return Path("/tmp/linkvault-links.json")
        return ROOT / "data" / "links.json"

    def _seed(self) -> list[dict]:
        raw = env("DEFAULT_LINKS_JSON")
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        return _clean_links(data) if isinstance(data, list) else []

    def _load(self) -> list[dict]:
        if self.url:
            raw = self._upstash("GET", self.KEY)
        else:
            path = self._file_path()
            raw = path.read_text(encoding="utf-8") if path.exists() else None
        if not raw:
            return self._seed()
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return self._seed()
        return _clean_links(data) if isinstance(data, list) else self._seed()

    def _save(self, links: list[dict]) -> None:
        raw = json.dumps(links, ensure_ascii=False)
        if self.url:
            self._upstash("SET", self.KEY, raw)
            return
        path = self._file_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(raw, encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            raise StorageError(f"cannot write {path}: {exc}") from exc

    # -- public API --------------------------------------------------------
    def list_links(self) -> list[dict]:
        return self._load()

    def add_link(self, fields: dict) -> dict:
        links = self._load()
        taken = {str(item.get("slug") or "") for item in links}
        video = resolve_video(fields.get("video_url", ""))
        item = {
            "id": uuid.uuid4().hex[:10],
            "slug": new_slug(taken),
            "title": fields["title"],
            "url": fields["url"],
            "description": fields.get("description", ""),
            "tag": fields.get("tag", ""),
            "added_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            **video,
        }
        links.insert(0, item)
        self._save(links)
        return item

    def update_link(self, link_id: str, fields: dict) -> dict | None:
        links = self._load()
        for i, item in enumerate(links):
            if item.get("id") == link_id:
                for key in ("title", "url", "description", "tag"):
                    if key in fields and fields[key] is not None:
                        item[key] = fields[key]
                if "video_url" in fields and fields["video_url"] is not None:
                    item.update(resolve_video(fields["video_url"]))
                links[i] = item
                self._save(links)
                return item
        return None

    def delete_link(self, link_id: str) -> bool:
        links = self._load()
        kept = [item for item in links if item.get("id") != link_id]
        if len(kept) == len(links):
            return False
        self._save(kept)
        return True


def store() -> LinkStore:
    return LinkStore()


def decorate_link(item: dict) -> dict:
    """Attach the shareable short URL (/s/<slug>) to a stored link."""
    slug = str(item.get("slug") or item.get("id") or "")
    path = f"/s/{slug}"
    base = env("PUBLIC_BASE_URL").strip().rstrip("/")
    if not base:
        base = request.host_url.rstrip("/")
    out = dict(item)
    out["short_path"] = path
    out["short_url"] = f"{base}{path}" if base else path
    return out


def public_link(item: dict) -> dict:
    """Visitor view of a link: the destination URL is never exposed — only the task
    (setup video) and the gated short link that unlocks it."""
    out = decorate_link(item)
    out.pop("url", None)
    out.pop("video_thumbnail", None)
    return out


def reveal_details(target: dict) -> dict:
    """Full view shown ONLY after a visitor passes the task for this exact link:
    destination URL, description, tag and the setup video task."""
    video = None
    if target.get("video_id"):
        vid = target["video_id"]
        video = {
            "url": target.get("video_url") or YT_WATCH_URL.format(vid=vid),
            "id": vid,
            "title": target.get("video_title") or "",
            "author": target.get("video_author") or "",
            "thumbnail": target.get("video_thumbnail") or YT_THUMB_URL.format(vid=vid),
        }
    return {
        "url": target.get("url") or "",
        "description": target.get("description") or "",
        "tag": target.get("tag") or "",
        "video": video,
    }


def find_link_by_slug(slug: str) -> dict | None:
    code = str(slug or "").strip().lower()
    if not SLUG_RE.match(code):
        return None
    links = store().list_links()
    target = next((item for item in links if item.get("slug") == code), None)
    if target is None:  # legacy entries addressed by id
        target = next((item for item in links if item.get("id") == code), None)
    return target


def _short_missing_page(slug: str):
    safe = html.escape(slug)
    page = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex,nofollow\">"
        "<title>Link not found</title><style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#05060f;color:#eef1ff;"
        "font:16px/1.5 system-ui,'Segoe UI',sans-serif;text-align:center;padding:24px}"
        "main{max-width:420px}code{font-family:ui-monospace,Consolas,monospace;color:#7fd9ff}"
        "a{display:inline-block;margin-top:18px;padding:.7rem 1.2rem;border-radius:12px;"
        "border:1px solid rgba(140,160,255,.35);color:#eef1ff;text-decoration:none;font-weight:600}"
        "a:hover{background:rgba(140,160,255,.12)}</style></head><body><main>"
        "<h1>Link not found</h1>"
        f"<p>No saved link matches <code>/s/{safe}</code>. It may have been deleted or the code is mistyped.</p>"
        "<a href=\"/\">Back to the site</a></main></body></html>"
    )
    resp = make_response(page, 404)
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    return resp


# ---------------------------------------------------------------------------
# Link payload validation
# ---------------------------------------------------------------------------

URL_RE = re.compile(r"^https?://[^\s<>\"']{3,2000}$", re.IGNORECASE)


def clean_link_payload(data, partial: bool = False) -> tuple[dict | None, str | None]:
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."
    out: dict[str, str] = {}
    errors: list[str] = []

    if not partial or "title" in data:
        title = str(data.get("title") or "").strip()
        if not (1 <= len(title) <= 140):
            errors.append("title must be 1–140 characters")
        out["title"] = title

    if not partial or "url" in data:
        url = str(data.get("url") or "").strip()
        if len(url) > 2000 or not URL_RE.match(url):
            errors.append("url must start with http:// or https:// and be under 2000 characters")
        out["url"] = url

    if not partial or "description" in data:
        description = str(data.get("description") or "").strip()
        if len(description) > 600:
            errors.append("description must be 600 characters or fewer")
        out["description"] = description

    if not partial or "tag" in data:
        tag = str(data.get("tag") or "").strip()
        if len(tag) > 30:
            errors.append("tag must be 30 characters or fewer")
        out["tag"] = tag

    if not partial or "video_url" in data:
        video_url = str(data.get("video_url") or "").strip()
        if video_url:
            if len(video_url) > 500 or parse_youtube_video_id(video_url) is None:
                errors.append("video_url must be a YouTube video link (watch, shorts, youtu.be, live or embed)")
            else:
                out["video_url"] = video_url
        else:
            out["video_url"] = ""

    if errors:
        return None, "; ".join(errors)
    return out, None


# ---------------------------------------------------------------------------
# Gemini (Google AI Studio) screenshot verification
# ---------------------------------------------------------------------------

class AiUnavailable(RuntimeError):
    """The verification model could not produce a usable verdict."""


VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "is_youtube_screenshot": {
            "type": "boolean",
            "description": "True only if the image is a screenshot of the YouTube app or youtube.com.",
        },
        "subscribed": {
            "type": "boolean",
            "description": "True only if the screenshot clearly shows the TARGET channel in a subscribed state.",
        },
        "channel_matched": {
            "type": "boolean",
            "description": "True only if the channel shown in the screenshot is the TARGET channel.",
        },
        "confidence": {
            "type": "integer",
            "description": "Integer 0-100: how certain the verdict is, from visible evidence only.",
        },
        "visible_channel": {
            "type": "string",
            "description": "Channel name or @handle legible in the screenshot, or an empty string.",
        },
        "video_matched": {
            "type": "boolean",
            "description": "Task mode: true only if the screenshot shows the TARGET video (title, thumbnail, channel or URL).",
        },
        "liked": {
            "type": "boolean",
            "description": "Task mode: true only if the TARGET video's Like button is clearly in the pressed/liked state.",
        },
        "commented": {
            "type": "boolean",
            "description": "Task mode: true only if a posted comment on the TARGET video is clearly visible.",
        },
        "channel_subscribe_state": {
            "type": "string",
            "enum": ["subscribed", "not_subscribed", "not_visible"],
            "description": "Task mode: state of the TARGET channel's subscribe button if visible in the screenshot.",
        },
        "evidence": {
            "type": "string",
            "description": "One short sentence quoting the on-screen text or UI element that decided the verdict.",
        },
        "reason": {
            "type": "string",
            "description": "One short, friendly English sentence explaining the outcome to the visitor.",
        },
    },
    "required": [
        "is_youtube_screenshot",
        "subscribed",
        "channel_matched",
        "confidence",
        "visible_channel",
        "video_matched",
        "liked",
        "commented",
        "channel_subscribe_state",
        "evidence",
        "reason",
    ],
}

SYSTEM_INSTRUCTION = """You are a strict screenshot inspector for a YouTube subscription gate.
A visitor uploaded ONE screenshot as proof that they subscribed to the target YouTube channel.
Decide using only what is visible in the image. Never assume, never guess.

SUBSCRIPTION EVIDENCE (subscribed = true) — at least one must be clearly visible:
- The YouTube app or youtube.com page of the TARGET channel with the button in the "Subscribed" state:
  the text "Subscribed" or its localized equivalent (e.g. Bangla "সাবস্ক্রাইব করা হয়েছে", Hindi "सदस्यता ली गई",
  Arabic "تم الاشتراك", Spanish "Suscrito", Indonesian "Berlangganan"), a checkmark button, or a bell icon
  sitting where the red "Subscribe" button normally sits.
- A subscriptions list, channel list, feed or "Subscriptions" settings page where the TARGET channel appears
  with a subscribed / bell indicator.
- YouTube's "Subscribed" confirmation toast for the TARGET channel.

NOT EVIDENCE (subscribed = false):
- The channel page still shows the red "Subscribe" button — that means NOT subscribed.
- The screenshot is not from YouTube at all.
- The screenshot shows a different channel than the target. Subscribing to ANY other channel does NOT
  count, even if its name, thumbnail or @handle looks similar to the target, and even if the "Subscribed"
  button is clearly visible on that other channel.
- Blurry, cropped, obviously edited or ambiguous screenshots where the subscribed state cannot be confirmed.
  If you are unsure, return subscribed=false with a low confidence.

CHANNEL MATCH (channel_matched):
- true ONLY when the TARGET channel's name AND/OR @handle (or channel URL) is legible in the screenshot
  and belongs to the target channel (ignore case, spacing and small spelling differences; read any
  language or script). The visible @handle is the strongest signal — compare it character by character
  with the target handle.
- false when the channel identity is not legible, OR when the screenshot belongs to any other channel
  (a different @handle, a different channel name, a different channel page).
- If channel_matched is false, subscribed MUST also be false and the reason must tell the visitor this
  screenshot is from a different channel and they must subscribe to the target channel instead.

CONFIDENCE: integer 0-100 measuring how certain you are of the overall verdict from visible evidence only.
EVIDENCE: one short sentence quoting the exact on-screen text or element you relied on, or what was missing.
REASON: one short, friendly English sentence the visitor will read to understand the outcome.
Return ONLY the JSON object described by the response schema."""


TASK_INSTRUCTION = """You are a strict screenshot inspector for a YouTube LIKE + COMMENT task gate.
A visitor uploaded ONE screenshot as proof that they completed a task on a specific YouTube video:
they must have LIKED the video and POSTED A COMMENT on it. Decide using only what is visible in
the image. Never assume, never guess. Everything below refers to the TARGET VIDEO given by the user.

YOUTUBE SCREENSHOT (is_youtube_screenshot):
- true only if the image is clearly a YouTube app or youtube.com screenshot showing the target video page.

VIDEO MATCH (video_matched):
- true only if the screenshot shows the TARGET VIDEO: its title, thumbnail, channel name or URL is legible
  and matches the target video (ignore case, spacing and small spelling differences; read any language or
  script). A video URL with the target video id in the address bar is the strongest signal.
- false if a different video is shown, or if the video cannot be identified as the target.

LIKED (liked):
- true only if the target video's Like button is clearly in the pressed / liked state: a filled or
  highlighted thumbs-up icon (e.g. filled white/bright in dark mode, filled blue/black in light mode),
  often with the like count or the word "Liked" beside it.
- false if the thumbs-up is only an outline, or the Like/share row is not visible.
- A pressed DISLIKE button is not a like.

COMMENTED (commented):
- true only if a comment that has been POSTED under the target video is visible: the comment text appears
  in the comments list (usually with the commenter's avatar / @handle and a timestamp such as "Just now",
  "1 second ago" or "now"), or YouTube shows its "Comment added" / "Comment posted" confirmation.
- false if only the empty comment box or text still sitting unsent in the input box is visible, or if no
  comment is shown at all.

CHANNEL SUBSCRIBE STATE (channel_subscribe_state):
- "subscribed" if the target channel's button in the screenshot reads Subscribed / shows a bell icon.
- "not_subscribed" if the target channel's button is the red/black Subscribe button (or clearly says Subscribe).
- "not_visible" if the channel row / subscribe button is cropped out or not shown.
- Set subscribed=true only for "subscribed", otherwise false.

CONFIDENCE: integer 0-100 measuring how certain you are of the overall verdict from visible evidence only.
VISIBLE_CHANNEL: channel name or @handle legible in the screenshot, or an empty string.
EVIDENCE: one short sentence quoting the exact on-screen text or element you relied on, or what was missing.
REASON: one short, friendly English sentence the visitor will read to understand the outcome. If something
is missing, tell them exactly what (e.g. "Like the video and post a comment, then upload a fresh screenshot.").
Return ONLY the JSON object described by the response schema."""


def build_verify_prompts(s: dict, link: dict | None = None) -> tuple[str, str]:
    """Pick the checker for the gate in front of the visitor:
    a link with a setup video → LIKE + COMMENT task; otherwise the channel-subscription gate."""
    channel_block = (
        "TARGET CHANNEL\n"
        f'- name: "{s["channel_name"]}"\n'
        f'- handle: "{s["channel_handle"] or "(not specified)"}"\n'
        f'- url: "{s["channel_url"]}"\n'
    )
    if link and link.get("video_id"):
        title = link.get("video_title") or "(title not fetched — match by thumbnail, author or id)"
        author = link.get("video_author") or s["channel_name"]
        user_text = (
            "TASK: the visitor must have LIKED and COMMENTED on this exact video.\n\n"
            "TARGET VIDEO\n"
            f'- title: "{title}"\n'
            f'- channel: "{author}"\n'
            f'- url: "{link.get("video_url") or YT_WATCH_URL.format(vid=link["video_id"])}"\n'
            f'- video id: "{link["video_id"]}"\n\n'
            + channel_block
            + "\nThe visitor's screenshot is attached. Inspect it and return the JSON verdict."
        )
        return TASK_INSTRUCTION, user_text
    if s["channel_configured"]:
        user_text = (
            channel_block
            + "\nThe visitor's screenshot is attached. Inspect it and return the JSON verdict."
        )
    else:
        user_text = (
            "TARGET CHANNEL: not configured by the site owner — treat channel_matched=true whenever a "
            "subscribed state on any YouTube channel is clearly visible.\n\n"
            "The visitor's screenshot is attached. Inspect it and return the JSON verdict."
        )
    return SYSTEM_INSTRUCTION, user_text


def sniff_image_mime(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _extract_text(payload: dict) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        feedback = payload.get("promptFeedback") or {}
        block = feedback.get("blockReason")
        raise AiUnavailable(f"no candidates returned (blockReason={block})")
    content = (candidates[0] or {}).get("content") or {}
    parts = content.get("parts") or []
    chunks = []
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("text"), str) and not part.get("thought"):
            chunks.append(part["text"])
    text = "".join(chunks).strip()
    if not text:
        finish = (candidates[0] or {}).get("finishReason")
        raise AiUnavailable(f"empty model text (finishReason={finish})")
    return text


def call_gemini_verify(image_bytes: bytes, mime: str, link: dict | None = None) -> dict:
    api_key = env("GEMINI_API_KEY")
    if not api_key:
        raise AiUnavailable("GEMINI_API_KEY is not set on the server")
    s = get_settings()
    system_text, user_text = build_verify_prompts(s, link)
    encoded = base64.b64encode(image_bytes).decode("ascii")
    body = {
        "systemInstruction": {"parts": [{"text": system_text}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"inlineData": {"mimeType": mime, "data": encoded}},
                    {"text": user_text},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
            "responseSchema": VERIFY_SCHEMA,
        },
    }
    url = GEMINI_ENDPOINT.format(model=urllib.parse.quote(s["model"], safe=""))
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as res:
            payload = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise AiUnavailable(f"gemini http {exc.code}: {detail}") from exc
    except Exception as exc:  # timeout, DNS, bad JSON
        raise AiUnavailable(f"gemini request failed: {exc}") from exc

    text = _extract_text(payload)
    try:
        verdict = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AiUnavailable(f"gemini returned non-JSON: {text[:160]!r}") from exc
    if not isinstance(verdict, dict):
        raise AiUnavailable("gemini returned a non-object JSON value")
    return verdict


HANDLE_RE = re.compile(r"@([A-Za-z0-9._-]{3,})")


def visible_handles(text: str) -> list[str]:
    """Every @handle legible in the model's visible_channel string, lowercased, without '@'."""
    return sorted({m.group(1).lower() for m in HANDLE_RE.finditer(text or "")})


def apply_channel_guard(verdict: dict, s: dict) -> dict:
    """Deterministic backstop: if the screenshot plainly shows a different @handle than the
    target, the verdict cannot pass on channel match no matter what the model claimed."""
    if not s["require_channel_match"]:
        return verdict
    target = (s["channel_handle"] or "").lstrip("@").lower()
    seen = visible_handles(verdict["visible_channel"])
    if target and seen and target not in seen:
        verdict["channel_matched"] = False
        verdict["subscribed"] = False
        verdict["evidence"] = (
            f"Handle in screenshot: {', '.join('@' + h for h in seen)} — "
            f"target channel is {s['channel_name']} ({s['channel_handle']})."
        )
        verdict["reason"] = (
            f"This screenshot is from a different channel — subscribe to {s['channel_name']} "
            f"({s['channel_handle']}) and upload a fresh screenshot."
        )
    return verdict


def coerce_verdict(raw: dict) -> dict:
    def as_bool(value) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "1")
        return bool(value)

    try:
        confidence = int(round(float(raw.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0
    confidence = max(0, min(100, confidence))
    subscribe_state = str(raw.get("channel_subscribe_state") or "").strip().lower()
    if subscribe_state not in ("subscribed", "not_subscribed", "not_visible"):
        subscribe_state = "not_visible"
    return {
        "is_youtube_screenshot": as_bool(raw.get("is_youtube_screenshot")),
        "subscribed": as_bool(raw.get("subscribed")),
        "channel_matched": as_bool(raw.get("channel_matched")),
        "confidence": confidence,
        "visible_channel": str(raw.get("visible_channel") or "")[:120],
        "video_matched": as_bool(raw.get("video_matched")),
        "liked": as_bool(raw.get("liked")),
        "commented": as_bool(raw.get("commented")),
        "channel_subscribe_state": subscribe_state,
        "evidence": str(raw.get("evidence") or "")[:400],
        "reason": str(raw.get("reason") or "")[:400],
    }


# ---------------------------------------------------------------------------
# Routes: public config + verification + links
# ---------------------------------------------------------------------------

@app.route("/", methods=["GET"])
def index():
    page = PUBLIC_DIR / "index.html"
    if page.exists():
        return send_from_directory(str(PUBLIC_DIR), "index.html")
    return jsonify(error="frontend_missing", message="public/index.html not found"), 404


@app.route("/admin", methods=["GET"])
def admin_redirect():
    return redirect("/admin.html", code=302)


@app.route("/favicon.ico", methods=["GET"])
def favicon():
    for name, mime in (("favicon.ico", "image/x-icon"), ("favicon-32.png", "image/png")):
        if (PUBLIC_DIR / name).exists():
            return send_from_directory(str(PUBLIC_DIR), name, mimetype=mime)
    return ("", 204)


def _link_unlocked_for(payload: dict | None, link: dict) -> bool:
    """A link with a setup video only opens for a token issued for that exact slug
    (the like+comment task passed). Legacy links without a video use the plain channel token."""
    if not payload:
        return False
    if link.get("video_id"):
        return payload.get("slug") == link.get("slug")
    return True


@app.route("/s/<slug>", methods=["GET"])
def short_redirect(slug: str):
    """Shareable short link.

    Task passed for this slug (token carries the slug) → straight to the saved destination.
    Otherwise → open the gate at /?s=<slug>; after the like+comment screenshot passes,
    the gate page comes back here and this route forwards to the destination.
    """
    code = str(slug or "").strip().lower()
    if not SLUG_RE.match(code):
        return _short_missing_page(code)
    try:
        target = find_link_by_slug(code)
    except StorageError as exc:
        app.logger.error("store unavailable on short link: %s", exc)
        return _short_missing_page(code)
    if target is None:
        return _short_missing_page(code)

    payload = read_token(request.cookies.get(COOKIE_NAME, ""), "unlock")
    if not _link_unlocked_for(payload, target):
        resp = redirect(f"/?s={code}", code=302)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    resp = redirect(target["url"], code=302)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.route("/api/gate/<slug>", methods=["GET"])
def api_gate(slug: str):
    """Public task brief for a short link: the setup video to like + comment on.
    Never exposes the destination URL."""
    code = str(slug or "").strip().lower()
    if not SLUG_RE.match(code):
        return jsonify(error="link_not_found", message="No saved link matches this short code."), 404
    try:
        target = find_link_by_slug(code)
    except StorageError as exc:
        app.logger.error("store unavailable on gate: %s", exc)
        return jsonify(error="storage_unavailable", message="Link storage is unavailable right now."), 503
    if target is None:
        return jsonify(error="link_not_found", message="No saved link matches this short code."), 404
    payload = read_token(request.cookies.get(COOKIE_NAME, ""), "unlock")
    has_video = bool(target.get("video_id"))
    already_verified = _link_unlocked_for(payload, target)
    body = dict(
        slug=str(target.get("slug") or code),
        link_title=target.get("title") or "",
        mode="task" if has_video else "channel",
        already_verified=already_verified,
        video=(
            {
                "url": target.get("video_url") or YT_WATCH_URL.format(vid=target["video_id"]),
                "id": target["video_id"],
                "title": target.get("video_title") or "",
                "author": target.get("video_author") or "",
                "thumbnail": target.get("video_thumbnail") or YT_THUMB_URL.format(vid=target["video_id"]),
            }
            if has_video
            else None
        ),
    )
    # Destination URL + link details are revealed only after this exact link's task passed.
    if already_verified:
        body["target_url"] = target.get("url") or ""
        body["details"] = reveal_details(target)
    return jsonify(body)


@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify(ok=True, time=int(time.time()))


@app.route("/api/config", methods=["GET"])
def api_config():
    s = get_settings()
    st = store()
    return jsonify(
        site_name=s["site_name"],
        channel={
            "name": s["channel_name"],
            "handle": s["channel_handle"],
            "url": s["channel_url"],
            "configured": s["channel_configured"],
        },
        min_confidence=s["min_confidence"],
        session_hours=s["session_hours"],
        require_channel_match=s["require_channel_match"],
        ai_configured=bool(env("GEMINI_API_KEY")),
        model=s["model"],
        admin_configured=bool(env("ADMIN_TOKEN")),
        secret_configured=secrets_ready(),
        storage=st.backend,
        storage_persistent=st.persistent(),
    )


@app.route("/api/session", methods=["GET"])
def api_session():
    payload = read_token(request.cookies.get(COOKIE_NAME, ""), "unlock")
    return jsonify(
        verified=bool(payload),
        expires_at=int(payload["exp"]) if payload else None,
        slug=(payload.get("slug") or "") if payload else "",
    )


@app.route("/api/session/clear", methods=["POST"])
def api_session_clear():
    resp = make_response(jsonify(ok=True))
    resp.delete_cookie(COOKIE_NAME, path="/", secure=_cookie_secure(), httponly=True, samesite="Lax")
    return resp


@app.route("/api/verify", methods=["POST"])
def api_verify():
    ip = client_ip()
    if COUNTER.count(f"verify:{ip}", 600) >= 8:
        return (
            jsonify(
                error="rate_limited",
                message="Too many verification attempts from this connection. Wait about 10 minutes and try again.",
            ),
            429,
        )

    if not env("GEMINI_API_KEY"):
        return (
            jsonify(
                error="ai_not_configured",
                message="The site owner has not configured GEMINI_API_KEY on the server yet.",
            ),
            503,
        )
    if not secrets_ready():
        return (
            jsonify(error="server_not_configured", message="SECRET_KEY is not set on the server."),
            503,
        )

    slug = (request.form.get("slug") or request.args.get("slug") or "").strip().lower()
    link = None
    if slug:
        try:
            link = find_link_by_slug(slug)
        except StorageError as exc:
            app.logger.error("store unavailable on verify: %s", exc)
            return jsonify(error="storage_unavailable", message="Link storage is unavailable right now."), 503
        if link is None:
            return jsonify(error="link_not_found", message="This short link no longer exists."), 404
    task_mode = bool(link and link.get("video_id"))

    upload = request.files.get("screenshot") or request.files.get("image")
    if upload is None:
        return (
            jsonify(error="no_file", message="Attach a screenshot using the 'screenshot' multipart field."),
            400,
        )

    data = upload.read(MAX_IMAGE_BYTES + 1)
    if not data:
        return jsonify(error="empty_file", message="The uploaded file is empty."), 400
    if len(data) > MAX_IMAGE_BYTES:
        return (
            jsonify(error="too_large", message="Image is larger than 4 MB. Pick a smaller or lighter screenshot."),
            413,
        )
    mime = sniff_image_mime(data)
    if mime not in ALLOWED_MIME:
        return (
            jsonify(error="bad_type", message="Only JPEG, PNG or WebP screenshots are accepted."),
            415,
        )

    COUNTER.record(f"verify:{ip}")

    try:
        raw = call_gemini_verify(data, mime, link if task_mode else None)
    except AiUnavailable as exc:
        app.logger.error("verify failed at AI layer: %s", exc)
        return (
            jsonify(
                error="ai_unavailable",
                message="The AI inspector could not read this screenshot right now. Try again in a moment.",
            ),
            502,
        )

    s = get_settings()
    if task_mode:
        # Like + comment task for one specific link (short-link gate).
        verdict = coerce_verdict(raw)
        channel_state = verdict["channel_subscribe_state"]
        passed = (
            verdict["is_youtube_screenshot"]
            and verdict["video_matched"]
            and verdict["liked"]
            and verdict["commented"]
            and channel_state != "not_subscribed"
            and verdict["confidence"] >= s["min_confidence"]
        )
        payload = {
            "verified": passed,
            "mode": "task",
            "confidence": verdict["confidence"],
            "min_confidence": s["min_confidence"],
            "video_title": link.get("video_title") or "",
            "visible_channel": verdict["visible_channel"],
            "evidence": verdict["evidence"],
            "reason": verdict["reason"],
            "checks": {
                "mode": "task",
                "youtube_ui": verdict["is_youtube_screenshot"],
                "video_matched": verdict["video_matched"],
                "liked": verdict["liked"],
                "commented": verdict["commented"],
                "channel_subscribe_state": channel_state,
                "confidence": verdict["confidence"],
                "min_confidence": s["min_confidence"],
            },
        }
        unlock_slug = str(link.get("slug") or "")
        if link:
            payload["link_title"] = link.get("title") or ""
    else:
        # Channel subscription gate (vault landing page, or legacy links without a video).
        verdict = apply_channel_guard(coerce_verdict(raw), s)
        passes_channel = verdict["channel_matched"] or not s["require_channel_match"]
        passed = (
            verdict["is_youtube_screenshot"]
            and verdict["subscribed"]
            and passes_channel
            and verdict["confidence"] >= s["min_confidence"]
        )
        payload = {
            "verified": passed,
            "mode": "channel",
            "confidence": verdict["confidence"],
            "min_confidence": s["min_confidence"],
            "visible_channel": verdict["visible_channel"],
            "evidence": verdict["evidence"],
            "reason": verdict["reason"],
            "checks": {
                "mode": "channel",
                "youtube_ui": verdict["is_youtube_screenshot"],
                "subscribed": verdict["subscribed"],
                "channel_matched": verdict["channel_matched"],
                "require_channel_match": s["require_channel_match"],
                "confidence": verdict["confidence"],
                "min_confidence": s["min_confidence"],
            },
        }
        unlock_slug = str(link.get("slug") or "") if link else ""
        if link:
            payload["link_title"] = link.get("title") or ""

    if not passed:
        payload["message"] = "Verification failed — check the reasons below and try again."
        return jsonify(payload), 200

    # Destination URL + full link details only after the task/channel gate passed.
    if link:
        payload["target_url"] = link.get("url") or ""
        payload["details"] = reveal_details(link)

    ttl_seconds = int(s["session_hours"] * 3600)
    token = make_token("unlock", ttl_seconds, {"slug": unlock_slug})
    payload["message"] = "Verified. Link unlocked." if link else "Verified."
    payload["expires_at"] = int(time.time()) + ttl_seconds
    resp = make_response(jsonify(payload), 200)
    resp.set_cookie(
        COOKIE_NAME,
        token,
        max_age=ttl_seconds,
        httponly=True,
        secure=_cookie_secure(),
        samesite="Lax",
        path="/",
    )
    return resp


@app.route("/api/links", methods=["GET"])
def api_links():
    """Only the single short link whose task was completed for this token is returned.
    A plain unlock token (no short-link slug) gets an empty list — there is no public listing."""
    payload = read_token(request.cookies.get(COOKIE_NAME, ""), "unlock")
    if not payload:
        return (
            jsonify(error="verification_required", message="Complete the task on a shared short link first."),
            401,
        )
    slug = str(payload.get("slug") or "").strip().lower()
    if not slug:
        return jsonify(links=[], count=0, expires_at=int(payload["exp"]))
    try:
        target = find_link_by_slug(slug)
    except StorageError as exc:
        app.logger.error("store unavailable: %s", exc)
        return jsonify(error="storage_unavailable", message="Link storage is unavailable right now."), 503
    if target is None or not _link_unlocked_for(payload, target):
        return jsonify(links=[], count=0, expires_at=int(payload["exp"]))
    return jsonify(
        links=[public_link(target)],
        count=1,
        expires_at=int(payload["exp"]),
    )


# ---------------------------------------------------------------------------
# Routes: admin (X-Admin-Token)
# ---------------------------------------------------------------------------

def admin_guard():
    """Return an error response tuple when the caller is not an authenticated admin."""
    expected = env("ADMIN_TOKEN")
    if not expected:
        return jsonify(error="admin_not_configured", message="ADMIN_TOKEN is not set on the server."), 503
    ip = client_ip()
    if COUNTER.count(f"admin_fail:{ip}", 600) >= 20:
        return jsonify(error="rate_limited", message="Too many wrong admin tokens. Wait a few minutes."), 429
    supplied = request.headers.get("X-Admin-Token", "")
    if not supplied:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
    if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        COUNTER.record(f"admin_fail:{ip}")
        return jsonify(error="unauthorized", message="Wrong admin token."), 401
    return None


@app.route("/api/admin/links", methods=["GET"])
def admin_list_links():
    blocked = admin_guard()
    if blocked:
        return blocked
    try:
        links = store().list_links()
    except StorageError as exc:
        app.logger.error("store unavailable: %s", exc)
        return jsonify(error="storage_unavailable", message="Link storage is unavailable right now."), 503
    return jsonify(links=[decorate_link(item) for item in links], count=len(links), backend=store().backend)


@app.route("/api/admin/links", methods=["POST"])
def admin_add_link():
    blocked = admin_guard()
    if blocked:
        return blocked
    fields, error = clean_link_payload(request.get_json(silent=True))
    if error:
        return jsonify(error="invalid_link", message=error), 400
    try:
        item = store().add_link(fields)
    except StorageError as exc:
        app.logger.error("store write failed: %s", exc)
        return jsonify(error="storage_unavailable", message="Could not save the link right now."), 503
    return jsonify(link=decorate_link(item)), 201


@app.route("/api/admin/links/<link_id>", methods=["PUT", "PATCH"])
def admin_update_link(link_id: str):
    blocked = admin_guard()
    if blocked:
        return blocked
    fields, error = clean_link_payload(request.get_json(silent=True), partial=True)
    if error:
        return jsonify(error="invalid_link", message=error), 400
    if not fields:
        return jsonify(error="invalid_link", message="No editable fields were supplied."), 400
    try:
        item = store().update_link(link_id, fields)
    except StorageError as exc:
        app.logger.error("store write failed: %s", exc)
        return jsonify(error="storage_unavailable", message="Could not update the link right now."), 503
    if item is None:
        return jsonify(error="not_found", message="No link with that id."), 404
    return jsonify(link=decorate_link(item))


@app.route("/api/admin/links/<link_id>", methods=["DELETE"])
def admin_delete_link(link_id: str):
    blocked = admin_guard()
    if blocked:
        return blocked
    try:
        removed = store().delete_link(link_id)
    except StorageError as exc:
        app.logger.error("store write failed: %s", exc)
        return jsonify(error="storage_unavailable", message="Could not delete the link right now."), 503
    if not removed:
        return jsonify(error="not_found", message="No link with that id."), 404
    return jsonify(ok=True, id=link_id)


# ---------------------------------------------------------------------------
# Response headers & error handlers
# ---------------------------------------------------------------------------

@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    if request.path in ("/", "/index.html"):
        resp.headers.setdefault("Content-Security-Policy", CSP)
    elif request.path == "/admin.html":
        resp.headers.setdefault("Content-Security-Policy", ADMIN_CSP)
    return resp


@app.errorhandler(413)
def handle_too_large(_err):
    return jsonify(error="too_large", message="Request body is too large (max 5 MB)."), 413


@app.errorhandler(404)
def handle_not_found(_err):
    if request.path.startswith("/api/"):
        return jsonify(error="not_found", message="No such API route."), 404
    return jsonify(error="not_found", message="Not found."), 404


@app.errorhandler(405)
def handle_method(_err):
    return jsonify(error="method_not_allowed", message="Method not allowed on this route."), 405


@app.errorhandler(500)
def handle_server_error(_err):
    return jsonify(error="server_error", message="Unexpected server error."), 500


if __name__ == "__main__":
    # Local dev entrypoint only — on Vercel the WSGI app object is served directly.
    port = int(os.getenv("PORT", "5000"))
    app.run(host="127.0.0.1", port=port, debug=os.getenv("FLASK_DEBUG", "0") == "1")
