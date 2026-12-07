#!/usr/bin/env python3
"""Google Cloud Medium Explorer (v2) server for Cloud Run and local development.

Pure Python 3.12 standard library web server providing:
- Static frontend UI (strict CSP, zero inline JS/CSS)
- Filterable JSON article catalog synced from GitHub raw JSON (with local fallback)
- Gemini-powered natural-language article finder (with smart keyword fallback)
- Safe /go/<article_id> click redirector with structured Cloud Logging output
"""

from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()
DEFAULT_LOCAL_ARTICLES = (BASE_DIR.parent / "data" / "articles.json").resolve()
DEFAULT_LOCAL_WEEKS = (BASE_DIR.parent / "curated" / "weeks.json").resolve()

DEFAULT_ARTICLES_URL = "https://raw.githubusercontent.com/rominirani/gcp-medium-curator/main/data/articles.json"
DEFAULT_WEEKS_URL = "https://raw.githubusercontent.com/rominirani/gcp-medium-curator/main/curated/weeks.json"
ALLOWED_DATA_HOSTS = {"raw.githubusercontent.com"}
GEMINI_HOST = "generativelanguage.googleapis.com"

MAX_REMOTE_BYTES = 5 * 1024 * 1024
MAX_ASK_BODY_BYTES = 4096
CACHE_TTL_SECONDS = 300
HTTP_TIMEOUT_SECONDS = 15

ARTICLE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
TAG_PARAM_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")
MODEL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")
ALLOWED_STATIC_FILES = {
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'none'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self';"
)

STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your",
    "how", "what", "when", "where", "which", "who", "why", "are", "can",
    "you", "about", "using", "use", "build", "today", "some", "best",
}


def scrub_em_dashes(text: str) -> str:
    """Replace Unicode em dashes with plain hyphens."""
    return text.replace(" \u2014 ", " - ").replace("\u2014", " - ")


def build_ssl_context() -> ssl.SSLContext:
    """Build strict TLS context with macOS system CA bundle fallback if needed."""
    verify_paths = ssl.get_default_verify_paths()
    if verify_paths.cafile is None and Path("/etc/ssl/cert.pem").exists():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


def validate_https_url(url: str, allowed_hosts: set[str] | None = None) -> str:
    """Require valid HTTPS URL, optionally scoped to an allow-list of hosts."""
    cleaned = (url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"Invalid HTTPS URL: {url!r}")
    if allowed_hosts is not None:
        host = (parsed.hostname or "").lower()
        if host not in allowed_hosts:
            raise ValueError(f"Host '{host}' is not in allow-list {sorted(allowed_hosts)}")
    return cleaned


def clean_tag_param(value: str | None, default: str) -> str:
    """Validate optional tracking label against strict alphanumeric pattern."""
    cleaned = (value or "").strip().lower()
    if cleaned and TAG_PARAM_PATTERN.fullmatch(cleaned):
        return cleaned
    return default


class RateLimiter:
    """Thread-safe sliding-window per-IP rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._hits[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(now)
            return True


def _fetch_remote_json(url: str) -> dict:
    validate_https_url(url, ALLOWED_DATA_HOSTS)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "GCPMediumExplorer/2.0"},
    )
    ssl_ctx = build_ssl_context()
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS, context=ssl_ctx) as resp:
        final_host = (urllib.parse.urlparse(resp.geturl()).hostname or "").lower()
        if final_host not in ALLOWED_DATA_HOSTS:
            raise ValueError(f"Redirected to untrusted host '{final_host}'")
        raw = resp.read(MAX_REMOTE_BYTES + 1)
    if len(raw) > MAX_REMOTE_BYTES:
        raise ValueError("Remote JSON exceeded max byte limit")
    return json.loads(raw.decode("utf-8"))


class ArchiveStore:
    """In-memory cached store of archived Medium articles and curated weekly picks."""

    def __init__(
        self,
        *,
        articles_url: str = DEFAULT_ARTICLES_URL,
        weeks_url: str = DEFAULT_WEEKS_URL,
        local_articles_path: Path = DEFAULT_LOCAL_ARTICLES,
        local_weeks_path: Path = DEFAULT_LOCAL_WEEKS,
        use_local_only: bool = False,
        cache_ttl: int = CACHE_TTL_SECONDS,
    ) -> None:
        self.articles_url = articles_url
        self.weeks_url = weeks_url
        self.local_articles_path = local_articles_path
        self.local_weeks_path = local_weeks_path
        self.use_local_only = use_local_only
        self.cache_ttl = cache_ttl
        self._lock = threading.Lock()
        self._loaded_at = 0.0
        self._articles: list[dict] = []
        self._by_id: dict[str, dict] = {}
        self._updated_at = ""

    def _load_raw(self) -> tuple[dict, dict]:
        if self.use_local_only:
            articles_data = json.loads(self.local_articles_path.read_text(encoding="utf-8"))
            weeks_data = (
                json.loads(self.local_weeks_path.read_text(encoding="utf-8"))
                if self.local_weeks_path.exists()
                else {"weeks": []}
            )
            return articles_data, weeks_data

        try:
            articles_data = _fetch_remote_json(self.articles_url)
            try:
                weeks_data = _fetch_remote_json(self.weeks_url)
            except Exception:
                weeks_data = {"weeks": []}
            return articles_data, weeks_data
        except Exception:
            if self.local_articles_path.exists():
                articles_data = json.loads(self.local_articles_path.read_text(encoding="utf-8"))
                weeks_data = (
                    json.loads(self.local_weeks_path.read_text(encoding="utf-8"))
                    if self.local_weeks_path.exists()
                    else {"weeks": []}
                )
                return articles_data, weeks_data
            raise

    def _normalize(self, articles_data: dict, weeks_data: dict) -> tuple[list[dict], dict[str, dict], str]:
        pick_urls: set[str] = set()
        gem_urls: set[str] = set()
        for week in weeks_data.get("weeks") or []:
            for pick in week.get("picks") or []:
                if pick.get("url"):
                    pick_urls.add(pick["url"].strip())
            gem = week.get("hidden_gem")
            if isinstance(gem, dict) and gem.get("url"):
                gem_urls.add(gem["url"].strip())

        raw_articles = articles_data.get("articles", []) if isinstance(articles_data, dict) else articles_data
        updated_at = articles_data.get("updated_at", "") if isinstance(articles_data, dict) else ""

        normalized: list[dict] = []
        by_id: dict[str, dict] = {}
        for art in raw_articles:
            aid = (art.get("article_id") or "").strip()
            url = (art.get("url") or "").strip()
            if not aid or not ARTICLE_ID_PATTERN.fullmatch(aid):
                continue
            try:
                validate_https_url(url)
            except ValueError:
                continue

            entry = {
                "article_id": aid,
                "title": scrub_em_dashes((art.get("title") or "").strip()),
                "url": url,
                "go_path": f"/go/{aid}",
                "author": scrub_em_dashes((art.get("author") or "Community Author").strip()),
                "tags": [str(t).strip().lower() for t in (art.get("tags") or []) if str(t).strip()],
                "pub_date": (art.get("pub_date") or "").strip(),
                "week_id": (art.get("week_id") or "").strip(),
                "track": scrub_em_dashes((art.get("track") or "Cloud & DevOps").strip()),
                "read_time_min": int(art.get("read_time_min") or 5),
                "has_code": bool(art.get("has_code")),
                "has_github": bool(art.get("has_github")),
                "image_count": int(art.get("image_count") or 0),
                "excerpt": scrub_em_dashes((art.get("excerpt") or "").strip()),
                "is_editors_pick": url in pick_urls,
                "is_hidden_gem": url in gem_urls,
            }
            normalized.append(entry)
            by_id[aid] = entry

        normalized.sort(key=lambda item: item["pub_date"], reverse=True)
        return normalized, by_id, updated_at

    def get_snapshot(self) -> tuple[list[dict], dict[str, dict], str]:
        now = time.monotonic()
        with self._lock:
            if self._articles and (now - self._loaded_at) < self.cache_ttl:
                return self._articles, self._by_id, self._updated_at

        articles_data, weeks_data = self._load_raw()
        normalized, by_id, updated_at = self._normalize(articles_data, weeks_data)
        with self._lock:
            self._articles = normalized
            self._by_id = by_id
            self._updated_at = updated_at
            self._loaded_at = time.monotonic()
            return self._articles, self._by_id, self._updated_at


def filter_articles(articles: list[dict], params: dict[str, list[str]]) -> list[dict]:
    """Apply track, read_time, code, GitHub, editor-pick, and keyword filters."""
    track = (params.get("track", [""])[0] or "").strip()
    read_time = (params.get("read_time", [""])[0] or "").strip().lower()
    has_code = (params.get("has_code", [""])[0] or "").strip() in ("1", "true", "yes")
    has_github = (params.get("has_github", [""])[0] or "").strip() in ("1", "true", "yes")
    editors_pick = (params.get("editors_pick", [""])[0] or "").strip() in ("1", "true", "yes")
    query = (params.get("q", [""])[0] or "").strip().lower()

    results: list[dict] = []
    for art in articles:
        if track and track.lower() != "all" and art["track"] != track:
            continue
        rt = art["read_time_min"]
        if read_time == "short" and rt > 5:
            continue
        if read_time == "medium" and (rt < 6 or rt > 10):
            continue
        if read_time == "deep" and rt < 11:
            continue
        if has_code and not art["has_code"]:
            continue
        if has_github and not art["has_github"]:
            continue
        if editors_pick and not (art["is_editors_pick"] or art["is_hidden_gem"]):
            continue
        if query:
            haystack = " ".join(
                [art["title"], art["author"], art["track"], " ".join(art["tags"]), art["excerpt"]]
            ).lower()
            if query not in haystack:
                continue
        results.append(art)
    return results


def keyword_search_top3(query: str, articles: list[dict]) -> list[dict]:
    """Score articles with weighted keyword matching across title, tags, track, and excerpt."""
    raw_tokens = re.findall(r"[a-z0-9-]+", query.lower())
    tokens = [t for t in raw_tokens if len(t) >= 2 and t not in STOP_WORDS]
    if not tokens:
        tokens = [t for t in raw_tokens if len(t) >= 2]

    scored: list[tuple[float, dict, list[str]]] = []
    for art in articles:
        title_words = set(re.findall(r"[a-z0-9-]+", art["title"].lower()))
        tag_words = set(re.findall(r"[a-z0-9-]+", " ".join(art["tags"]).lower()))
        track_words = set(re.findall(r"[a-z0-9-]+", art["track"].lower()))
        excerpt_words = set(re.findall(r"[a-z0-9-]+", art["excerpt"].lower()))

        score = 0.0
        matched: list[str] = []
        for tok in tokens:
            hit = False
            if tok in title_words:
                score += 4.0
                hit = True
            if tok in tag_words:
                score += 3.0
                hit = True
            if tok in track_words:
                score += 2.0
                hit = True
            if tok in excerpt_words:
                score += 1.0
                hit = True
            if hit:
                matched.append(tok)

        if score > 0:
            # Reward matching multiple distinct query terms over repeating one term.
            score += len(set(matched)) * 3.0
            if art["is_editors_pick"] or art["is_hidden_gem"]:
                score += 0.5
            scored.append((score, art, matched))

    scored.sort(key=lambda row: (row[0], row[1]["pub_date"]), reverse=True)
    results: list[dict] = []
    for _, art, matched in scored[:3]:
        unique_terms = list(dict.fromkeys(matched))[:4]
        reason = (
            f"Matches {', '.join(unique_terms)} in {art['track']} ({art['read_time_min']} min read)."
            if unique_terms
            else f"Relevant guide in {art['track']}."
        )
        results.append(
            {
                "article_id": art["article_id"],
                "title": art["title"],
                "author": art["author"],
                "track": art["track"],
                "read_time_min": art["read_time_min"],
                "has_code": art["has_code"],
                "has_github": art["has_github"],
                "go_path": art["go_path"],
                "reason": scrub_em_dashes(reason),
            }
        )
    return results


def gemini_search_top3(query: str, articles: list[dict], by_id: dict[str, dict]) -> list[dict] | None:
    """Use Gemini to pick the top 3 matching articles; returns None if unavailable or invalid."""
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or not articles:
        return None

    model = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash").strip()
    if not MODEL_NAME_PATTERN.fullmatch(model):
        return None

    catalog = [
        {
            "article_id": a["article_id"],
            "title": a["title"],
            "author": a["author"],
            "track": a["track"],
            "read_time_min": a["read_time_min"],
            "has_code": a["has_code"],
            "has_github": a["has_github"],
            "tags": a["tags"][:6],
            "excerpt": a["excerpt"][:260],
        }
        for a in articles[:80]
    ]

    prompt = (
        "You help developers find relevant Google Cloud Medium community articles.\n"
        f"User question: {query}\n\n"
        "Select up to 3 best-matching articles strictly from the JSON catalog below. "
        "For each match, write one short plain-English sentence (no em dashes, no hype) explaining why it helps.\n"
        "Return JSON with shape: {\"matches\": [{\"article_id\": \"...\", \"reason\": \"...\"}]}\n\n"
        f"Catalog:\n{json.dumps(catalog, ensure_ascii=False)}"
    )

    url = f"https://{GEMINI_HOST}/v1beta/models/{urllib.parse.quote(model)}:generateContent"
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=20, context=build_ssl_context()) as resp:
            raw = resp.read(512 * 1024)
        payload = json.loads(raw.decode("utf-8"))
        parts = payload["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
        parsed = json.loads(text)
    except Exception:
        return None

    results: list[dict] = []
    seen: set[str] = set()
    for match in (parsed.get("matches") or [])[:3]:
        aid = str(match.get("article_id") or "").strip()
        if not aid or aid in seen or aid not in by_id:
            continue
        seen.add(aid)
        art = by_id[aid]
        reason = scrub_em_dashes(str(match.get("reason") or f"Recommended read in {art['track']}.").strip())
        results.append(
            {
                "article_id": art["article_id"],
                "title": art["title"],
                "author": art["author"],
                "track": art["track"],
                "read_time_min": art["read_time_min"],
                "has_code": art["has_code"],
                "has_github": art["has_github"],
                "go_path": art["go_path"],
                "reason": reason[:240],
            }
        )
    return results or None


def make_handler(
    store: ArchiveStore,
    ask_limiter: RateLimiter,
    general_limiter: RateLimiter,
) -> type[BaseHTTPRequestHandler]:
    """Create HTTP handler bound to shared store and rate limiters."""

    class ExplorerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            # Suppress noisy raw request logs; click events are logged as structured JSON.
            return

        def _client_ip(self) -> str:
            forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            return forwarded or (self.client_address[0] if self.client_address else "unknown")

        def _send_security_headers(self, no_store: bool = False) -> None:
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            if no_store:
                self.send_header("Cache-Control", "no-store")

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_security_headers(no_store=True)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path, content_type: str) -> None:
            data = file_path.read_bytes()
            self.send_response(200)
            self._send_security_headers(no_store=False)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _method_not_allowed(self) -> None:
            body = json.dumps({"error": "Method not allowed"}).encode("utf-8")
            self.send_response(405)
            self._send_security_headers(no_store=True)
            self.send_header("Allow", "GET, POST")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_PUT(self) -> None:
            self._method_not_allowed()

        def do_DELETE(self) -> None:
            self._method_not_allowed()

        def do_PATCH(self) -> None:
            self._method_not_allowed()

        def do_OPTIONS(self) -> None:
            self._method_not_allowed()

        def do_TRACE(self) -> None:
            self._method_not_allowed()

        def do_HEAD(self) -> None:
            self._method_not_allowed()

        def do_GET(self) -> None:
            if not general_limiter.allow(self._client_ip()):
                self._send_json(429, {"error": "Rate limit exceeded. Try again shortly."})
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/":
                index_file = (STATIC_DIR / "index.html").resolve()
                if index_file.parent != STATIC_DIR or not index_file.exists():
                    self._send_json(404, {"error": "Not found"})
                    return
                self._send_file(index_file, "text/html; charset=utf-8")
                return

            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                if rel not in ALLOWED_STATIC_FILES:
                    self._send_json(404, {"error": "Not found"})
                    return
                target = (STATIC_DIR / rel).resolve()
                if target.parent != STATIC_DIR or not target.exists():
                    self._send_json(404, {"error": "Not found"})
                    return
                self._send_file(target, ALLOWED_STATIC_FILES[rel])
                return

            if path == "/api/health":
                try:
                    articles, _, updated_at = store.get_snapshot()
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "article_count": len(articles),
                            "gemini_enabled": bool((os.environ.get("GEMINI_API_KEY") or "").strip()),
                            "updated_at": updated_at,
                        },
                    )
                except Exception:
                    self._send_json(503, {"status": "error", "error": "Archive temporarily unavailable"})
                return

            if path == "/api/articles":
                try:
                    articles, _, updated_at = store.get_snapshot()
                except Exception:
                    self._send_json(503, {"error": "Archive temporarily unavailable"})
                    return

                params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
                filtered = filter_articles(articles, params)

                track_counts: dict[str, int] = defaultdict(int)
                for art in articles:
                    track_counts[art["track"]] += 1

                self._send_json(
                    200,
                    {
                        "total": len(filtered),
                        "archive_total": len(articles),
                        "updated_at": updated_at,
                        "gemini_enabled": bool((os.environ.get("GEMINI_API_KEY") or "").strip()),
                        "tracks": dict(sorted(track_counts.items())),
                        "articles": filtered,
                    },
                )
                return

            if path.startswith("/go/"):
                article_id = path[len("/go/") :]
                if not ARTICLE_ID_PATTERN.fullmatch(article_id):
                    self._send_json(404, {"error": "Article not found"})
                    return
                try:
                    _, by_id, _ = store.get_snapshot()
                except Exception:
                    self._send_json(503, {"error": "Archive temporarily unavailable"})
                    return

                target_article = by_id.get(article_id)
                if not target_article:
                    self._send_json(404, {"error": "Article not found"})
                    return

                params = urllib.parse.parse_qs(parsed.query)
                src = clean_tag_param(params.get("src", [None])[0], "direct")
                fmt = clean_tag_param(params.get("fmt", [None])[0], "browse")

                click_event = {
                    "severity": "INFO",
                    "event": "medium_click",
                    "article_id": article_id,
                    "title": target_article["title"],
                    "track": target_article["track"],
                    "src": src,
                    "fmt": fmt,
                    "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                }
                print(json.dumps(click_event, ensure_ascii=False), flush=True)

                self.send_response(302)
                self._send_security_headers(no_store=True)
                self.send_header("Location", target_article["url"])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/ask":
                self._send_json(404, {"error": "Not found"})
                return

            if not ask_limiter.allow(self._client_ip()):
                self._send_json(429, {"error": "Too many AI search requests. Please wait a minute."})
                return

            try:
                content_len = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length"})
                return

            if content_len <= 0 or content_len > MAX_ASK_BODY_BYTES:
                self._send_json(400, {"error": "Request body size out of bounds"})
                return

            raw_body = self.rfile.read(content_len)
            try:
                data = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self._send_json(400, {"error": "Invalid JSON body"})
                return

            query = str(data.get("query") or "").strip() if isinstance(data, dict) else ""
            if len(query) < 2 or len(query) > 250:
                self._send_json(400, {"error": "Query must be between 2 and 250 characters"})
                return

            try:
                articles, by_id, _ = store.get_snapshot()
            except Exception:
                self._send_json(503, {"error": "Archive temporarily unavailable"})
                return

            gemini_results = gemini_search_top3(query, articles, by_id)
            if gemini_results is not None:
                self._send_json(
                    200,
                    {
                        "mode": "gemini",
                        "query": scrub_em_dashes(query),
                        "results": gemini_results,
                    },
                )
                return

            kw_results = keyword_search_top3(query, articles)
            self._send_json(
                200,
                {
                    "mode": "keyword",
                    "query": scrub_em_dashes(query),
                    "results": kw_results,
                },
            )

    return ExplorerHandler


def create_server(
    host: str,
    port: int,
    use_local_only: bool = False,
    ask_limit: int = 15,
    general_limit: int = 120,
) -> ThreadingHTTPServer:
    """Instantiate configured ThreadingHTTPServer."""
    store = ArchiveStore(use_local_only=use_local_only)
    ask_limiter = RateLimiter(max_requests=ask_limit, window_seconds=60)
    general_limiter = RateLimiter(max_requests=general_limit, window_seconds=60)
    handler_cls = make_handler(store, ask_limiter, general_limiter)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> None:
    host = os.environ.get("HOST") or ("0.0.0.0" if os.environ.get("K_SERVICE") else "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    use_local = os.environ.get("USE_LOCAL_DATA", "").strip() in ("1", "true", "yes")
    server = create_server(host=host, port=port, use_local_only=use_local)
    print(f"Google Cloud Medium Explorer listening on http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
