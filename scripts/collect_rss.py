#!/usr/bin/env python3
"""Collect articles from the Google Cloud Medium RSS feed into a rolling JSON archive.

Uses only Python 3 standard library modules. Enforces strict URL allow-listing,
bounded HTTP reads, and XML DOCTYPE/ENTITY rejection before parsing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import ssl
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

DEFAULT_FEED_URL = "https://medium.com/feed/google-cloud"
ALLOWED_FEED_HOSTS = {"medium.com"}
MAX_FEED_BYTES = 5 * 1024 * 1024
HTTP_TIMEOUT_SECONDS = 20
WORDS_PER_MINUTE = 220
EXCERPT_CHAR_LIMIT = 1200
WEEK_ID_PATTERN = re.compile(r"^\d{4}-W\d{2}$")
UNSAFE_XML_PATTERN = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

DC_CREATOR_TAG = "{http://purl.org/dc/elements/1.1/}creator"
CONTENT_ENCODED_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"

TRACK_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "AI & Agents",
        (
            "gemini",
            "vertex",
            "agent",
            "agents",
            "adk",
            "mcp",
            "llm",
            "rag",
            "ai",
            "gen-ai",
            "generative-ai",
            "langchain",
            "a2a",
            "model",
        ),
    ),
    (
        "Data & Databases",
        (
            "bigquery",
            "alloydb",
            "spanner",
            "cloud-sql",
            "firestore",
            "bigtable",
            "dataflow",
            "dataform",
            "dbt",
            "spark",
            "dataproc",
            "lakehouse",
            "analytics",
            "database",
            "sql",
            "data",
        ),
    ),
    (
        "GKE & Cloud Run",
        (
            "gke",
            "kubernetes",
            "cloud-run",
            "containers",
            "docker",
            "serverless",
            "anthos",
            "gateway",
            "istio",
            "mesh",
            "networking",
            "compute",
        ),
    ),
    (
        "Security & FinOps",
        (
            "security",
            "iam",
            "finops",
            "billing",
            "cost",
            "budget",
            "secops",
            "chronicle",
            "kms",
            "zero-trust",
            "compliance",
            "vpc",
            "identity",
            "audit",
        ),
    ),
)


class _ArticleHTMLParser(HTMLParser):
    """Extract normalized plain text and structural signals from RSS HTML content."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._text_parts: list[str] = []
        self.code_block_count = 0
        self.image_count = 0
        self.has_github = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in ("script", "style"):
            self._skip_depth += 1
            return
        if lower in ("pre", "code"):
            self.code_block_count += 1
        elif lower == "img":
            self.image_count += 1
        elif lower == "a":
            for attr_name, attr_val in attrs:
                if attr_name.lower() == "href" and attr_val and "github.com" in attr_val.lower():
                    self.has_github = True

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif lower in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "blockquote", "pre"):
            self._text_parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if "github.com" in data.lower():
            self.has_github = True
        self._text_parts.append(data)

    def plain_text(self) -> str:
        raw = "".join(self._text_parts)
        return re.sub(r"\s+", " ", raw).strip()


def validate_feed_url(feed_url: str) -> str:
    """Validate that the RSS feed URL uses HTTPS and an allow-listed host."""
    parsed = urllib.parse.urlparse(feed_url)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Feed URL must use https:// scheme, got: {feed_url}")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_FEED_HOSTS:
        raise ValueError(f"Feed host '{host}' is not in allow-list {sorted(ALLOWED_FEED_HOSTS)}")
    return feed_url


def build_ssl_context() -> ssl.SSLContext:
    """Build a strict TLS context, falling back to macOS system CA bundle if needed."""
    verify_paths = ssl.get_default_verify_paths()
    if verify_paths.cafile is None and Path("/etc/ssl/cert.pem").exists():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


def fetch_feed_xml(feed_url: str) -> bytes:
    """Fetch RSS XML bytes with a strict timeout and maximum response size."""
    validated_url = validate_feed_url(feed_url)
    req = urllib.request.Request(
        validated_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; GCPMediumCurator/1.0)"},
    )
    ssl_ctx = build_ssl_context()
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS, context=ssl_ctx) as resp:
        final_host = (urllib.parse.urlparse(resp.geturl()).hostname or "").lower()
        if final_host not in ALLOWED_FEED_HOSTS:
            raise ValueError(f"Redirected to untrusted host '{final_host}'")
        data = resp.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError(f"Feed response exceeded {MAX_FEED_BYTES} byte limit")
    return data


def parse_safe_xml(xml_bytes: bytes) -> ET.Element:
    """Reject DOCTYPE/ENTITY declarations and parse XML safely."""
    text = xml_bytes.decode("utf-8", errors="replace")
    if UNSAFE_XML_PATTERN.search(text):
        raise ValueError("Unsafe XML rejected: DOCTYPE or ENTITY declarations are not allowed")
    return ET.fromstring(text)


def clean_article_url(raw_url: str) -> str:
    """Strip tracking query parameters and validate HTTPS scheme."""
    parsed = urllib.parse.urlparse(raw_url.strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"Invalid article URL: {raw_url}")
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def derive_article_id(guid: str, clean_url: str) -> str:
    """Derive a stable canonical article ID from Medium GUID or clean URL."""
    if guid:
        path = urllib.parse.urlparse(guid.strip()).path.rstrip("/")
        last_segment = path.split("/")[-1] if path else ""
        if last_segment and re.fullmatch(r"[A-Za-z0-9_-]+", last_segment):
            return last_segment
    return hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:16]


def parse_pub_date(raw_date: str) -> datetime:
    """Parse RFC 2822 pubDate and convert to UTC."""
    dt = parsedate_to_datetime(raw_date.strip())
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def assign_track(title: str, tags: list[str]) -> str:
    """Assign a single rough engineering track based on title and tag keywords."""
    tokens = set(re.findall(r"[a-z0-9-]+", title.lower()))
    for tag in tags:
        tokens.add(tag.lower())
        tokens.update(re.findall(r"[a-z0-9-]+", tag.lower()))

    best_track = "Cloud & DevOps"
    best_score = 0
    for track_name, keywords in TRACK_KEYWORDS:
        score = sum(1 for kw in keywords if kw in tokens)
        if score > best_score:
            best_score = score
            best_track = track_name
    return best_track


def parse_feed_items(root: ET.Element, now_iso: str) -> list[dict]:
    """Extract normalized article dictionaries from parsed RSS XML."""
    articles: list[dict] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        raw_link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or "").strip()
        raw_pub_date = (item.findtext("pubDate") or "").strip()
        author = (item.findtext(DC_CREATOR_TAG) or "Unknown").strip()
        tags = sorted(
            {(cat.text or "").strip().lower() for cat in item.findall("category") if (cat.text or "").strip()}
        )

        if not title or not raw_link or not raw_pub_date:
            continue

        clean_url = clean_article_url(raw_link)
        article_id = derive_article_id(guid, clean_url)
        pub_dt = parse_pub_date(raw_pub_date)
        iso_year, iso_week, _ = pub_dt.isocalendar()
        week_id = f"{iso_year:04d}-W{iso_week:02d}"

        raw_html = item.findtext(CONTENT_ENCODED_TAG) or item.findtext("description") or ""
        parser = _ArticleHTMLParser()
        parser.feed(raw_html)
        parser.close()
        plain_text = parser.plain_text()

        word_count = len(plain_text.split()) if plain_text else 0
        read_time_min = max(1, round(word_count / WORDS_PER_MINUTE))
        excerpt = plain_text[:EXCERPT_CHAR_LIMIT]
        if len(plain_text) > EXCERPT_CHAR_LIMIT:
            excerpt = excerpt.rsplit(" ", 1)[0] + "..."

        articles.append(
            {
                "article_id": article_id,
                "guid": guid or clean_url,
                "title": title,
                "url": clean_url,
                "author": author,
                "tags": tags,
                "pub_date": pub_dt.isoformat().replace("+00:00", "Z"),
                "week_id": week_id,
                "track": assign_track(title, tags),
                "word_count": word_count,
                "read_time_min": read_time_min,
                "has_code": parser.code_block_count > 0,
                "code_block_count": parser.code_block_count,
                "has_github": parser.has_github,
                "image_count": parser.image_count,
                "excerpt": excerpt,
                "first_seen_at": now_iso,
            }
        )
    return articles


def detect_bursts(articles: list[dict], window_minutes: int = 10, min_count: int = 3) -> list[list[dict]]:
    """Detect clusters of min_count+ articles published within window_minutes."""
    if len(articles) < min_count:
        return []
    ordered = sorted(articles, key=lambda a: a["pub_date"])
    times = [datetime.fromisoformat(a["pub_date"].replace("Z", "+00:00")) for a in ordered]

    bursts: list[list[dict]] = []
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and (times[j + 1] - times[i]) <= timedelta(minutes=window_minutes):
            j += 1
        cluster_len = j - i + 1
        if cluster_len >= min_count:
            bursts.append(ordered[i : j + 1])
            i = j + 1
        else:
            i += 1
    return bursts


def resolve_safe_child(base_dir: Path, filename: str) -> Path:
    """Ensure a child filename resolves strictly inside base_dir."""
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / filename).resolve()
    if candidate.parent != base_resolved:
        raise ValueError(f"Unsafe path outside {base_resolved}: {candidate}")
    return candidate


def load_archive(archive_path: Path) -> list[dict]:
    """Load existing archived articles list if present."""
    if not archive_path.exists():
        return []
    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("articles"), list):
        return payload["articles"]
    if isinstance(payload, list):
        return payload
    return []


def save_archive_and_weekly(
    articles_by_id: dict[str, dict],
    archive_path: Path,
    weekly_dir: Path,
    now_iso: str,
) -> list[dict]:
    """Sort articles newest-first and write both master archive and per-week JSON files."""
    sorted_articles = sorted(
        articles_by_id.values(),
        key=lambda item: item["pub_date"],
        reverse=True,
    )
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    archive_payload = {
        "source_feed": DEFAULT_FEED_URL,
        "updated_at": now_iso,
        "article_count": len(sorted_articles),
        "articles": sorted_articles,
    }
    archive_path.write_text(
        json.dumps(archive_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    weekly_dir.mkdir(parents=True, exist_ok=True)
    by_week: dict[str, list[dict]] = {}
    for article in sorted_articles:
        week_id = article["week_id"]
        if not WEEK_ID_PATTERN.fullmatch(week_id):
            raise ValueError(f"Invalid week_id '{week_id}'")
        by_week.setdefault(week_id, []).append(article)

    for week_id, week_articles in by_week.items():
        week_file = resolve_safe_child(weekly_dir, f"{week_id}.json")
        week_payload = {
            "week_id": week_id,
            "updated_at": now_iso,
            "article_count": len(week_articles),
            "articles": week_articles,
        }
        week_file.write_text(
            json.dumps(week_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return sorted_articles


def run_collection(feed_url: str, archive_path: Path, weekly_dir: Path) -> dict:
    """Fetch, parse, merge, and persist Google Cloud Medium RSS items."""
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    xml_bytes = fetch_feed_xml(feed_url)
    root = parse_safe_xml(xml_bytes)
    fetched = parse_feed_items(root, now_iso)

    existing = load_archive(archive_path)
    articles_by_id: dict[str, dict] = {
        item["article_id"]: item for item in existing if isinstance(item, dict) and item.get("article_id")
    }

    newly_added = 0
    for article in fetched:
        aid = article["article_id"]
        if aid in articles_by_id:
            article["first_seen_at"] = articles_by_id[aid].get("first_seen_at", now_iso)
        else:
            newly_added += 1
        articles_by_id[aid] = article

    sorted_articles = save_archive_and_weekly(articles_by_id, archive_path, weekly_dir, now_iso)
    bursts = detect_bursts(fetched)
    return {
        "fetched_count": len(fetched),
        "newly_added": newly_added,
        "total_archived": len(sorted_articles),
        "bursts": bursts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect Google Cloud Medium RSS articles into JSON.")
    parser.add_argument("--feed-url", default=DEFAULT_FEED_URL, help="Medium RSS URL to poll.")
    parser.add_argument("--archive", default="data/articles.json", help="Path to master archive JSON.")
    parser.add_argument("--weekly-dir", default="data/weekly", help="Directory for per-week JSON files.")
    args = parser.parse_args()

    stats = run_collection(
        feed_url=args.feed_url,
        archive_path=Path(args.archive),
        weekly_dir=Path(args.weekly_dir),
    )

    print(
        f"Fetched {stats['fetched_count']} articles | "
        f"Newly added: {stats['newly_added']} | "
        f"Total archived: {stats['total_archived']}"
    )
    for cluster in stats["bursts"]:
        first_ts = cluster[0]["pub_date"]
        last_ts = cluster[-1]["pub_date"]
        print(
            f"Burst detected: {len(cluster)} articles published between {first_ts} and {last_ts}"
        )


if __name__ == "__main__":
    main()
