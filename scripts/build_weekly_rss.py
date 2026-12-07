#!/usr/bin/env python3
"""Build a valid RSS 2.0 weekly digest feed and static landing page for Slack and Discord.

Uses only Python 3 standard library modules. Validates all HTTPS URLs, builds XML via
xml.etree.ElementTree, and generates static HTML with strict CSP and escaped output.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM_NS)

WEEK_ID_PATTERN = re.compile(r"^\d{4}-W\d{2}$")

STYLES_CSS = """\
:root {
  --bg: #f8fafc;
  --surface: #ffffff;
  --text: #0f172a;
  --muted: #475569;
  --border: #e2e8f0;
  --accent: #1d4ed8;
  --code-bg: #f1f5f9;
}

* {
  box-sizing: border-box;
}

body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.6;
  color: var(--text);
  background: var(--bg);
}

.container {
  max-width: 820px;
  margin: 0 auto;
  padding: 2rem 1.25rem 3.5rem;
}

header {
  margin-bottom: 2rem;
}

h1, h2, h3 {
  line-height: 1.3;
  margin-top: 0;
}

h1 {
  font-size: 1.85rem;
  margin-bottom: 0.5rem;
}

.subtitle {
  color: var(--muted);
  margin: 0;
}

.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1.25rem 1.5rem;
  margin-bottom: 1.25rem;
}

.rss-link {
  display: inline-block;
  margin-top: 0.25rem;
  font-weight: 600;
  color: var(--accent);
  word-break: break-all;
}

pre {
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.75rem 1rem;
  overflow-x: auto;
  font-size: 0.9rem;
}

.pick-list {
  padding-left: 1.25rem;
  margin: 0.75rem 0 0;
}

.pick-list li {
  margin-bottom: 0.9rem;
}

.meta {
  color: var(--muted);
  font-size: 0.9rem;
}

a {
  color: var(--accent);
}

.badge {
  display: inline-block;
  font-size: 0.75rem;
  font-weight: 600;
  padding: 0.1rem 0.45rem;
  border-radius: 4px;
  background: #eff6ff;
  color: var(--accent);
  border: 1px solid #bfdbfe;
  margin-right: 0.35rem;
}

footer {
  margin-top: 2rem;
  color: var(--muted);
  font-size: 0.9rem;
}
"""


def validate_https_url(url: str, field_name: str) -> str:
    """Strictly require an https:// URL with a network location."""
    cleaned = (url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"{field_name} must be a valid https:// URL, got: {url!r}")
    return cleaned


def parse_iso_date(date_str: str) -> datetime:
    """Parse YYYY-MM-DD or full ISO-8601 string into UTC datetime."""
    cleaned = date_str.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        return datetime.fromisoformat(cleaned).replace(hour=9, minute=0, second=0, tzinfo=timezone.utc)
    dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def validate_weeks_payload(data: dict) -> dict:
    """Validate curated weeks JSON structure and URLs."""
    feed_title = (data.get("feed_title") or "Google Cloud Medium - Top 5 Weekly Picks").strip()
    feed_description = (
        data.get("feed_description") or "5 hand-picked Google Cloud engineering articles every Friday."
    ).strip()
    site_url = validate_https_url(data.get("site_url") or "https://medium.com/google-cloud", "site_url")

    raw_weeks = data.get("weeks", [])
    if not isinstance(raw_weeks, list):
        raise ValueError("'weeks' must be a list")

    validated_weeks: list[dict] = []
    for week in raw_weeks:
        week_id = (week.get("week_id") or "").strip()
        if not WEEK_ID_PATTERN.fullmatch(week_id):
            raise ValueError(f"Invalid week_id: {week_id!r}. Expected YYYY-Www.")
        title = (week.get("title") or "").strip()
        if not title:
            raise ValueError(f"Week {week_id} is missing a title")
        pub_dt = parse_iso_date(week.get("pub_date") or "")
        digest_url = validate_https_url(week.get("digest_url") or site_url, f"digest_url ({week_id})")
        intro = (week.get("intro") or "").strip()

        picks: list[dict] = []
        for idx, pick in enumerate(week.get("picks", []), start=1):
            picks.append(
                {
                    "title": (pick.get("title") or "").strip(),
                    "author": (pick.get("author") or "Community Author").strip(),
                    "url": validate_https_url(pick.get("url") or "", f"pick {idx} url ({week_id})"),
                    "track": (pick.get("track") or "Cloud").strip(),
                    "read_time_min": int(pick.get("read_time_min") or 5),
                    "summary": (pick.get("summary") or "").strip(),
                }
            )

        hidden_gem = week.get("hidden_gem")
        clean_gem = None
        if isinstance(hidden_gem, dict) and hidden_gem.get("url"):
            clean_gem = {
                "title": (hidden_gem.get("title") or "").strip(),
                "author": (hidden_gem.get("author") or "Community Author").strip(),
                "url": validate_https_url(hidden_gem.get("url") or "", f"hidden_gem url ({week_id})"),
                "track": (hidden_gem.get("track") or "Hidden Gem").strip(),
                "read_time_min": int(hidden_gem.get("read_time_min") or 5),
                "summary": (hidden_gem.get("summary") or "").strip(),
            }

        validated_weeks.append(
            {
                "week_id": week_id,
                "title": title,
                "pub_dt": pub_dt,
                "pub_date_str": pub_dt.strftime("%Y-%m-%d"),
                "digest_url": digest_url,
                "intro": intro,
                "picks": picks,
                "hidden_gem": clean_gem,
            }
        )

    validated_weeks.sort(key=lambda w: w["pub_dt"], reverse=True)
    return {
        "feed_title": feed_title,
        "feed_description": feed_description,
        "site_url": site_url,
        "weeks": validated_weeks,
    }


def build_item_description_html(week: dict) -> str:
    """Build clean escaped HTML summary for one weekly RSS <item>."""
    parts: list[str] = []
    if week["intro"]:
        parts.append(f"<p>{html.escape(week['intro'], quote=True)}</p>")

    if week["picks"]:
        parts.append("<ol>")
        for pick in week["picks"]:
            parts.append(
                "<li>"
                f"<strong><a href=\"{html.escape(pick['url'], quote=True)}\">{html.escape(pick['title'], quote=True)}</a></strong> "
                f"({html.escape(pick['track'], quote=True)}, {pick['read_time_min']} min, by {html.escape(pick['author'], quote=True)})"
                f"<br/>{html.escape(pick['summary'], quote=True)}"
                "</li>"
            )
        parts.append("</ol>")

    gem = week.get("hidden_gem")
    if gem:
        parts.append(
            "<p><strong>Hidden Gem:</strong> "
            f"<a href=\"{html.escape(gem['url'], quote=True)}\">{html.escape(gem['title'], quote=True)}</a> "
            f"({gem['read_time_min']} min, by {html.escape(gem['author'], quote=True)}) - "
            f"{html.escape(gem['summary'], quote=True)}</p>"
        )

    parts.append(
        f"<p>Full digest: <a href=\"{html.escape(week['digest_url'], quote=True)}\">{html.escape(week['digest_url'], quote=True)}</a></p>"
    )
    return "\n".join(parts)


def build_rss_xml(validated: dict, feed_base_url: str | None = None) -> bytes:
    """Construct valid RSS 2.0 XML bytes via ElementTree."""
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = validated["feed_title"]
    ET.SubElement(channel, "link").text = validated["site_url"]
    ET.SubElement(channel, "description").text = validated["feed_description"]
    ET.SubElement(channel, "language").text = "en-us"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    if feed_base_url:
        clean_self = validate_https_url(feed_base_url.rstrip("/") + "/top5-weekly.xml", "feed_base_url")
        ET.SubElement(
            channel,
            f"{{{ATOM_NS}}}link",
            {"href": clean_self, "rel": "self", "type": "application/rss+xml"},
        )

    for week in validated["weeks"]:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = week["title"]
        ET.SubElement(item, "link").text = week["digest_url"]
        guid = ET.SubElement(item, "guid", {"isPermaLink": "false"})
        guid.text = f"gcp-medium-weekly-{week['week_id']}"
        ET.SubElement(item, "pubDate").text = format_datetime(week["pub_dt"])
        ET.SubElement(item, "description").text = build_item_description_html(week)

    ET.indent(rss, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8") + b"\n"


def build_index_html(validated: dict, feed_base_url: str | None = None) -> str:
    """Build a static HTML landing page with strict CSP and escaped data."""
    escaped_title = html.escape(validated["feed_title"], quote=True)
    escaped_desc = html.escape(validated["feed_description"], quote=True)
    escaped_site_url = html.escape(validated["site_url"], quote=True)
    rss_href = (
        html.escape(validate_https_url(feed_base_url.rstrip("/") + "/top5-weekly.xml", "feed_base_url"), quote=True)
        if feed_base_url
        else "top5-weekly.xml"
    )
    rss_display = (
        rss_href
        if feed_base_url
        else "https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml"
    )

    issue_blocks: list[str] = []
    if not validated["weeks"]:
        issue_blocks.append(
            "<section class=\"card\">"
            "<h2>Weekly Issues</h2>"
            "<p>No curated issues published yet. Add your first week to <code>curated/weeks.json</code> "
            "and push to update this feed automatically.</p>"
            "</section>"
        )
    else:
        for week in validated["weeks"]:
            items_html: list[str] = []
            for pick in week["picks"]:
                items_html.append(
                    "<li>"
                    f"<span class=\"badge\">{html.escape(pick['track'], quote=True)}</span>"
                    f"<a href=\"{html.escape(pick['url'], quote=True)}\" target=\"_blank\" rel=\"noopener noreferrer\">"
                    f"{html.escape(pick['title'], quote=True)}</a>"
                    f"<div class=\"meta\">By {html.escape(pick['author'], quote=True)} | {pick['read_time_min']} min read</div>"
                    f"<div>{html.escape(pick['summary'], quote=True)}</div>"
                    "</li>"
                )
            gem = week.get("hidden_gem")
            gem_html = ""
            if gem:
                gem_html = (
                    "<p><strong>Hidden Gem:</strong> "
                    f"<a href=\"{html.escape(gem['url'], quote=True)}\" target=\"_blank\" rel=\"noopener noreferrer\">"
                    f"{html.escape(gem['title'], quote=True)}</a> "
                    f"({gem['read_time_min']} min, by {html.escape(gem['author'], quote=True)}): "
                    f"{html.escape(gem['summary'], quote=True)}</p>"
                )
            intro_html = f"<p>{html.escape(week['intro'], quote=True)}</p>" if week["intro"] else ""
            issue_blocks.append(
                "<section class=\"card\">"
                f"<h2><a href=\"{html.escape(week['digest_url'], quote=True)}\" target=\"_blank\" rel=\"noopener noreferrer\">"
                f"{html.escape(week['title'], quote=True)}</a></h2>"
                f"<div class=\"meta\">Week {html.escape(week['week_id'], quote=True)} | Published {html.escape(week['pub_date_str'], quote=True)}</div>"
                f"{intro_html}"
                f"<ol class=\"pick-list\">{''.join(items_html)}</ol>"
                f"{gem_html}"
                "</section>"
            )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; img-src 'none'; script-src 'none'; base-uri 'none'; form-action 'none';" />
  <title>{escaped_title}</title>
  <link rel="stylesheet" href="styles.css" />
  <link rel="alternate" type="application/rss+xml" title="{escaped_title}" href="top5-weekly.xml" />
</head>
<body>
  <main class="container">
    <header>
      <h1>{escaped_title}</h1>
      <p class="subtitle">{escaped_desc}</p>
    </header>

    <section class="card">
      <h2>Subscribe via RSS (Slack &amp; Discord Friendly)</h2>
      <p>This feed publishes one combined digest item every Friday so engineering channels get signal without alert fatigue.</p>
      <p>Feed file: <a class="rss-link" href="{rss_href}">{rss_href}</a></p>
      <h3>Add to Slack</h3>
      <pre>/feed subscribe {rss_display}</pre>
      <h3>Add to Discord</h3>
      <p>Use an RSS bot such as MonitoRSS or FeedCord, select your channel, and paste the feed URL above.</p>
    </section>

    {"".join(issue_blocks)}

    <footer>
      Full articles live on <a href="{escaped_site_url}" target="_blank" rel="noopener noreferrer">{escaped_site_url}</a>.
    </footer>
  </main>
</body>
</html>
"""


def build_outputs(input_path: Path, out_dir: Path, feed_base_url: str | None = None) -> tuple[Path, Path, int]:
    """Read curated JSON and write top5-weekly.xml, index.html, and styles.css."""
    raw_data = json.loads(input_path.read_text(encoding="utf-8"))
    validated = validate_weeks_payload(raw_data)

    out_dir.mkdir(parents=True, exist_ok=True)
    xml_path = out_dir / "top5-weekly.xml"
    html_path = out_dir / "index.html"
    css_path = out_dir / "styles.css"

    xml_path.write_bytes(build_rss_xml(validated, feed_base_url=feed_base_url))
    html_path.write_text(build_index_html(validated, feed_base_url=feed_base_url), encoding="utf-8")
    css_path.write_text(STYLES_CSS, encoding="utf-8")
    return xml_path, html_path, len(validated["weeks"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Build weekly Top 5 RSS feed and static GitHub Pages site.")
    parser.add_argument("--input", default="curated/weeks.json", help="Path to curated weeks JSON.")
    parser.add_argument("--out-dir", default="docs", help="Output directory for RSS XML and HTML.")
    parser.add_argument("--feed-base-url", default=None, help="Optional HTTPS base URL for atom:link self URL.")
    args = parser.parse_args()

    xml_path, html_path, week_count = build_outputs(
        input_path=Path(args.input),
        out_dir=Path(args.out_dir),
        feed_base_url=args.feed_base_url,
    )
    print(f"Built {xml_path} and {html_path} with {week_count} weekly issue(s)")


if __name__ == "__main__":
    main()
