#!/usr/bin/env python3
"""Export a Markdown triage packet from the collected Medium article archive.

Groups matching articles by engineering track, surfaces quality signals
(read time, code blocks, GitHub links, image count), and flags publishing bursts.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

WEEK_ID_PATTERN = re.compile(r"^\d{4}-W\d{2}$")
TRACK_ORDER = (
    "AI & Agents",
    "Data & Databases",
    "GKE & Cloud Run",
    "Security & FinOps",
    "Cloud & DevOps",
)


def validate_week_id(week_id: str) -> str:
    """Validate strict YYYY-Www format to prevent path traversal."""
    if not WEEK_ID_PATTERN.fullmatch(week_id):
        raise ValueError(f"Invalid week format '{week_id}'. Expected YYYY-Www (for example, 2026-W50).")
    return week_id


def resolve_safe_output(out_dir: Path, filename: str) -> Path:
    """Ensure the output file path stays strictly inside out_dir."""
    base = out_dir.resolve()
    target = (base / filename).resolve()
    if target.parent != base:
        raise ValueError(f"Unsafe output path outside {base}: {target}")
    return target


def detect_bursts(articles: list[dict], window_minutes: int = 10, min_count: int = 3) -> list[list[dict]]:
    """Find clusters of min_count+ articles published within window_minutes."""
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
        if (j - i + 1) >= min_count:
            bursts.append(ordered[i : j + 1])
            i = j + 1
        else:
            i += 1
    return bursts


def format_signals(article: dict) -> str:
    """Format concise quality and effort badges for an article."""
    parts = [f"{article.get('read_time_min', 1)} min"]
    if article.get("has_code"):
        parts.append(f"Code ({article.get('code_block_count', 1)})")
    if article.get("has_github"):
        parts.append("GitHub")
    images = article.get("image_count", 0)
    if images:
        parts.append(f"{images} images")
    return " | ".join(parts)


def build_triage_markdown(articles: list[dict], label: str, scope_description: str) -> str:
    """Render grouped triage Markdown with zero em dashes."""
    ordered = sorted(articles, key=lambda a: a["pub_date"], reverse=True)
    track_counts = Counter(a.get("track", "Cloud & DevOps") for a in ordered)
    bursts = detect_bursts(ordered)

    lines: list[str] = [
        f"# Google Cloud Medium Triage Packet ({label})",
        "",
        f"- **Scope:** {scope_description}",
        f"- **Total articles:** {len(ordered)}",
        "- **Track breakdown:** "
        + (", ".join(f"{track}: {track_counts[track]}" for track in TRACK_ORDER if track_counts[track] > 0) or "None"),
    ]

    if ordered:
        newest = ordered[0]["pub_date"]
        oldest = ordered[-1]["pub_date"]
        lines.append(f"- **Date span (UTC):** {oldest} to {newest}")

    if bursts:
        lines.append("")
        lines.append("## Publishing Burst Warnings")
        lines.append("")
        lines.append(
            "Multiple articles went live within a few minutes of each other. "
            "Batch-published posts push each other out of the feed quickly and may have hidden gems."
        )
        lines.append("")
        for cluster in bursts:
            lines.append(
                f"- **{len(cluster)} articles** published between `{cluster[0]['pub_date']}` and `{cluster[-1]['pub_date']}`:"
            )
            for item in cluster:
                lines.append(f"  - [{item['title']}]({item['url']}) by {item['author']}")

    for track in TRACK_ORDER:
        track_items = [a for a in ordered if a.get("track", "Cloud & DevOps") == track]
        if not track_items:
            continue
        lines.append("")
        lines.append(f"## {track} ({len(track_items)})")
        lines.append("")
        for idx, article in enumerate(track_items, start=1):
            preview = (article.get("excerpt") or "").replace("\n", " ").strip()[:300]
            if len((article.get("excerpt") or "").strip()) > 300:
                preview = preview.rsplit(" ", 1)[0] + "..."
            tags = ", ".join(article.get("tags") or []) or "none"
            lines.append(f"### {idx}. [{article['title']}]({article['url']})")
            lines.append(
                f"- **Author:** {article['author']} | **Published:** {article['pub_date']} | **Signals:** {format_signals(article)}"
            )
            lines.append(f"- **Tags:** {tags}")
            lines.append(f"- **Preview:** {preview}")
            lines.append("")

    if not ordered:
        lines.append("")
        lines.append("No articles matched this filter.")

    return "\n".join(lines).rstrip() + "\n"


def export_packet(archive_path: Path, out_dir: Path, days: int, week: str | None) -> tuple[Path, int]:
    """Filter archive articles and write a Markdown triage packet inside out_dir."""
    if not archive_path.exists():
        raise FileNotFoundError(f"Archive not found: {archive_path}. Run scripts/collect_rss.py first.")

    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    all_articles = payload.get("articles", []) if isinstance(payload, dict) else payload

    if week:
        clean_week = validate_week_id(week)
        matched = [a for a in all_articles if a.get("week_id") == clean_week]
        label = clean_week
        scope_description = f"ISO week {clean_week}"
        filename = f"triage-{clean_week}.md"
    else:
        if days < 1 or days > 365:
            raise ValueError("--days must be between 1 and 365")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        matched = [
            a
            for a in all_articles
            if datetime.fromisoformat(a["pub_date"].replace("Z", "+00:00")) >= cutoff
        ]
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        label = f"last-{days}-days-{today_str}"
        scope_description = f"Last {days} days (since {cutoff.strftime('%Y-%m-%d %H:%M UTC')})"
        filename = f"triage-{label}.md"

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = resolve_safe_output(out_dir, filename)
    markdown = build_triage_markdown(matched, label=label, scope_description=scope_description)
    out_path.write_text(markdown, encoding="utf-8")
    return out_path, len(matched)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a Markdown triage packet from collected articles.")
    parser.add_argument("--days", type=int, default=7, help="Number of trailing days to include (default: 7).")
    parser.add_argument("--week", default=None, help="Optional ISO week filter in YYYY-Www format.")
    parser.add_argument("--archive", default="data/articles.json", help="Path to master archive JSON.")
    parser.add_argument("--out-dir", default="work", help="Output directory for triage Markdown.")
    args = parser.parse_args()

    out_path, count = export_packet(
        archive_path=Path(args.archive),
        out_dir=Path(args.out_dir),
        days=args.days,
        week=args.week,
    )
    print(f"Wrote {count} articles to {out_path}")


if __name__ == "__main__":
    main()
