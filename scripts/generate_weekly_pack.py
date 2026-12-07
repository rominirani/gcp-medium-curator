#!/usr/bin/env python3
"""Generate a complete weekly multi-format launch pack from curated/weeks.json.

Produces 6 ready-to-edit files inside <out-dir>/pack-<week_id>/:
1. 01-substack-friday-digest.md
2. 02-daily-picks-mon-fri.md (plain-text LinkedIn + strictly <=280-char X posts)
3. 03-wednesday-track-carousel.md
4. 04-substack-notes.md
5. 05-video-and-audio-script.md
6. 06-author-share-kits.md
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.parse
from pathlib import Path

WEEK_ID_PATTERN = re.compile(r"^\d{4}-W\d{2}$")
X_CHAR_LIMIT = 280
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
TRACK_HASHTAGS = {
    "AI & Agents": ("#AIAgents", "#Gemini"),
    "Data & Databases": ("#BigQuery", "#DataEngineering"),
    "GKE & Cloud Run": ("#CloudRun", "#Kubernetes"),
    "Security & FinOps": ("#CloudSecurity", "#FinOps"),
    "Cloud & DevOps": ("#DevOps", "#CloudArchitecture"),
}


def scrub_em_dashes(text: str) -> str:
    """Replace Unicode em dashes with plain hyphens so output never contains U+2014."""
    text = text.replace(" \u2014 ", " - ")
    text = text.replace("\u2014", " - ")
    return text


def validate_week_id(week_id: str) -> str:
    """Validate strict YYYY-Www format to prevent path traversal."""
    if not WEEK_ID_PATTERN.fullmatch(week_id):
        raise ValueError(f"Invalid week_id '{week_id}'. Expected YYYY-Www.")
    return week_id


def validate_https_url(url: str, field_name: str) -> str:
    """Require an https:// URL with a network location."""
    cleaned = (url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"{field_name} must be a valid https:// URL, got: {url!r}")
    return cleaned


def resolve_safe_pack_dir(out_dir: Path, week_id: str) -> Path:
    """Resolve work/pack-<week_id> strictly inside out_dir."""
    clean_week = validate_week_id(week_id)
    base = out_dir.resolve()
    target = (base / f"pack-{clean_week}").resolve()
    if target.parent != base:
        raise ValueError(f"Unsafe pack directory outside {base}: {target}")
    target.mkdir(parents=True, exist_ok=True)
    return target


def load_selected_week(input_path: Path, week_id: str | None) -> dict:
    """Load curated weeks JSON, validate URLs, and return the requested (or latest) week."""
    if not input_path.exists():
        raise FileNotFoundError(f"Curated file not found: {input_path}")
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    weeks = payload.get("weeks") or []
    if not weeks:
        raise ValueError(f"No weeks found in {input_path}. Add at least one week first.")

    if week_id:
        clean_week = validate_week_id(week_id)
        matches = [w for w in weeks if w.get("week_id") == clean_week]
        if not matches:
            raise ValueError(f"Week {clean_week} not found in {input_path}")
        selected = matches[0]
    else:
        selected = sorted(weeks, key=lambda w: w.get("pub_date", ""), reverse=True)[0]

    clean_week_id = validate_week_id((selected.get("week_id") or "").strip())
    validate_https_url(selected.get("digest_url") or payload.get("site_url") or "https://medium.com/google-cloud", "digest_url")

    picks: list[dict] = []
    for idx, pick in enumerate(selected.get("picks") or [], start=1):
        picks.append(
            {
                "title": scrub_em_dashes((pick.get("title") or "").strip()),
                "author": scrub_em_dashes((pick.get("author") or "Community Author").strip()),
                "url": validate_https_url(pick.get("url") or "", f"pick {idx} url"),
                "track": scrub_em_dashes((pick.get("track") or "Cloud & DevOps").strip()),
                "read_time_min": int(pick.get("read_time_min") or 5),
                "summary": scrub_em_dashes((pick.get("summary") or "").strip()),
                "is_hidden_gem": False,
            }
        )

    gem_raw = selected.get("hidden_gem")
    hidden_gem = None
    if isinstance(gem_raw, dict) and gem_raw.get("url"):
        hidden_gem = {
            "title": scrub_em_dashes((gem_raw.get("title") or "").strip()),
            "author": scrub_em_dashes((gem_raw.get("author") or "Community Author").strip()),
            "url": validate_https_url(gem_raw.get("url") or "", "hidden_gem url"),
            "track": scrub_em_dashes((gem_raw.get("track") or "Hidden Gem").strip()),
            "read_time_min": int(gem_raw.get("read_time_min") or 5),
            "summary": scrub_em_dashes((gem_raw.get("summary") or "").strip()),
            "is_hidden_gem": True,
        }

    return {
        "week_id": clean_week_id,
        "title": scrub_em_dashes((selected.get("title") or f"Top 5 Google Cloud Medium Picks ({clean_week_id})").strip()),
        "pub_date": (selected.get("pub_date") or "").strip(),
        "intro": scrub_em_dashes((selected.get("intro") or "").strip()),
        "picks": picks,
        "hidden_gem": hidden_gem,
    }


def load_also_published(archive_path: Path | None, week_id: str, featured_urls: set[str]) -> dict[str, list[dict]]:
    """Load non-featured articles from the same week grouped by track."""
    if not archive_path or not archive_path.exists():
        return {}
    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    all_articles = payload.get("articles", []) if isinstance(payload, dict) else payload

    grouped: dict[str, list[dict]] = {}
    for art in all_articles:
        if art.get("week_id") != week_id:
            continue
        url = (art.get("url") or "").strip()
        if not url or url in featured_urls:
            continue
        track = art.get("track") or "Cloud & DevOps"
        grouped.setdefault(track, []).append(
            {
                "title": scrub_em_dashes((art.get("title") or "").strip()),
                "author": scrub_em_dashes((art.get("author") or "Community Author").strip()),
                "url": url,
                "read_time_min": int(art.get("read_time_min") or 5),
            }
        )
    return grouped


def format_x_post(item: dict) -> str:
    """Build an X post guaranteed to be <= 280 characters without breaking the URL."""
    url = item["url"]
    tag_pair = TRACK_HASHTAGS.get(item["track"], ("#CloudEngineering",))
    hashtag = tag_pair[0]
    prefix = f"{item['title']} by {item['author']} ({item['read_time_min']} min)."
    suffix = f"\n\n{url} #GoogleCloud {hashtag}"

    candidate = f"{prefix} {item['summary']}{suffix}"
    if len(candidate) <= X_CHAR_LIMIT:
        return candidate

    available_for_body = X_CHAR_LIMIT - len(suffix)
    if available_for_body <= 20:
        return f"{url} #GoogleCloud"[:X_CHAR_LIMIT]

    if len(prefix) <= available_for_body:
        remaining = available_for_body - len(prefix) - 1
        if remaining >= 25:
            trimmed = item["summary"][: remaining - 3].rsplit(" ", 1)[0].rstrip(".,;:") + "..."
            out = f"{prefix} {trimmed}{suffix}"
            if len(out) <= X_CHAR_LIMIT:
                return out
        return f"{prefix}{suffix}"

    trimmed_prefix = prefix[: available_for_body - 3].rsplit(" ", 1)[0].rstrip(".,;:") + "..."
    return f"{trimmed_prefix}{suffix}"


def build_substack_digest(week: dict, also_published: dict[str, list[dict]], rss_url: str) -> str:
    """Build 01-substack-friday-digest.md for the Google Cloud Medium Weekly section."""
    lines: list[str] = [
        f"# {week['title']}",
        "",
        f"Welcome to this week's **Google Cloud Medium Weekly** inside GCP Tech Nuggets ({week['week_id']}).",
        "",
    ]
    if week["intro"]:
        lines.extend([week["intro"], ""])

    lines.extend(["## Top Picks This Week", ""])
    for idx, pick in enumerate(week["picks"], start=1):
        lines.extend(
            [
                f"### {idx}. [{pick['title']}]({pick['url']})",
                f"**Track:** {pick['track']} | **Author:** {pick['author']} | **Read time:** {pick['read_time_min']} min",
                "",
                pick["summary"],
                "",
            ]
        )

    if week["hidden_gem"]:
        gem = week["hidden_gem"]
        lines.extend(
            [
                "## Hidden Gem of the Week",
                "",
                "Each week, strong technical posts get buried when several articles go live minutes apart. This one deserves a closer look:",
                "",
                f"* **[{gem['title']}]({gem['url']})** by {gem['author']} ({gem['read_time_min']} min, {gem['track']}): {gem['summary']}",
                "",
            ]
        )

    if also_published:
        lines.extend(["## Also Published This Week", ""])
        for track in sorted(also_published):
            lines.append(f"**{track}**")
            for art in also_published[track]:
                lines.append(f"* [{art['title']}]({art['url']}) by {art['author']} ({art['read_time_min']} min)")
            lines.append("")

    lines.extend(
        [
            "## Add This Digest to Your Team's Slack or Discord",
            "",
            "Want just these 5 Friday picks posted once a week in your engineering channel (not 50 raw notifications)?",
            "",
            f"* **Slack:** `/feed subscribe {rss_url}`",
            f"* **Discord:** Point MonitoRSS or FeedCord to `{rss_url}`",
            "",
            "## Quick Poll: What Should Next Week's Reading Path Cover?",
            "",
            "Reply or vote in Substack: Production ADK Agents | BigQuery Cost Tuning | Cloud Run + AlloyDB Patterns | GKE Security",
            "",
            "Want to share what you built on Google Cloud? Join as a writer on [medium.com/google-cloud](https://medium.com/google-cloud).",
        ]
    )
    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def build_daily_picks(week: dict) -> str:
    """Build 02-daily-picks-mon-fri.md with plain-text LinkedIn posts and <=280-char X posts."""
    items = list(week["picks"])
    if week["hidden_gem"] and len(items) < 5:
        items.append(week["hidden_gem"])

    lines: list[str] = [
        f"# Daily 1 Pick Posts (Mon-Fri) for {week['week_id']}",
        "",
        "Rule: LinkedIn posts use plain text (zero `**` Markdown asterisks). X posts are strictly <= 280 characters.",
        "",
    ]

    for idx, item in enumerate(items[:5]):
        day = DAY_NAMES[idx]
        extra_tags = " ".join(TRACK_HASHTAGS.get(item["track"], ("#CloudArchitecture", "#DevOps")))
        gem_note = " (Hidden Gem Pick)" if item.get("is_hidden_gem") else ""
        x_post = format_x_post(item)
        assert len(x_post) <= X_CHAR_LIMIT

        lines.extend(
            [
                f"## {day}: {item['title']}{gem_note}",
                "",
                "### LinkedIn (Copy-Paste Plain Text)",
                "",
                "```text",
                f"1 Google Cloud read worth your {item['read_time_min']} minutes today ({item['track']}):",
                "",
                item["title"],
                "",
                item["summary"],
                "",
                f"Written by {item['author']} on Google Cloud Medium (tag author here).",
                "",
                f"Read it here: {item['url']}",
                "",
                f"#GoogleCloud #CloudEngineering {extra_tags}",
                "```",
                "",
                f"### X / Twitter ({len(x_post)}/{X_CHAR_LIMIT} chars)",
                "",
                "```text",
                x_post,
                "```",
                "",
            ]
        )

    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def build_wednesday_carousel(week: dict) -> str:
    """Build 03-wednesday-track-carousel.md for a 6-slide LinkedIn PDF carousel."""
    items = list(week["picks"])
    if week["hidden_gem"]:
        items.append(week["hidden_gem"])

    lines: list[str] = [
        f"# Wednesday Track Carousel ({week['week_id']})",
        "",
        "Export these 6 slides as a clean PDF carousel for LinkedIn.",
        "",
        "## Slide 1 (Cover)",
        "- **Headline:** Too many Google Cloud articles this week? Pick your track.",
        f"- **Subhead:** {len(items)} high-signal reads from medium.com/google-cloud ({week['week_id']})",
        "",
    ]

    for slide_num, item in enumerate(items[:4], start=2):
        lines.extend(
            [
                f"## Slide {slide_num}: {item['track']}",
                f"- **Article:** {item['title']}",
                f"- **Why read it:** {item['summary']}",
                f"- **Details:** {item['author']} | {item['read_time_min']} min read",
                "",
            ]
        )

    lines.extend(
        [
            "## Slide 6 (Call to Action)",
            "- **Headline:** Read all picks via the links in this post.",
            "- **Footer:** Subscribe to Google Cloud Medium Weekly on Substack for the Friday 5-Pick digest.",
            "",
            "## LinkedIn Companion Post (Plain Text)",
            "",
            "```text",
            "Dozens of articles land on Google Cloud Medium every week. Instead of scrolling past all of them, pick the one track that matches your work right now:",
            "",
        ]
    )
    for item in items[:4]:
        lines.append(f"- {item['track']}: {item['title']} ({item['read_time_min']} min) -> {item['url']}")
    lines.extend(
        [
            "",
            "Which track are you focusing on this week?",
            "",
            "#GoogleCloud #CloudEngineering #BigQuery #AIAgents #CloudRun",
            "```",
        ]
    )
    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def build_substack_notes(week: dict) -> str:
    """Build 04-substack-notes.md with 5 short Mon-Fri Notes."""
    items = list(week["picks"])
    if week["hidden_gem"] and len(items) < 5:
        items.append(week["hidden_gem"])

    lines: list[str] = [
        f"# Substack Notes (Mon-Fri) for {week['week_id']}",
        "",
        "Post one Note per weekday inside the Substack app (does not trigger subscriber emails).",
        "",
    ]
    for idx, item in enumerate(items[:5]):
        day = DAY_NAMES[idx]
        lines.extend(
            [
                f"## {day} Note",
                "",
                "```text",
                f"Today's Google Cloud Medium pick ({item['track']}, {item['read_time_min']} min):",
                "",
                f"{item['title']} by {item['author']}.",
                "",
                item["summary"],
                "",
                item["url"],
                "```",
                "",
            ]
        )
    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def build_video_audio_script(week: dict) -> str:
    """Build 05-video-and-audio-script.md for YouTube, podcast, NotebookLM, and 60s trailers."""
    items = list(week["picks"])
    lines: list[str] = [
        f"# 5-Minute Weekly Video & Audio Script ({week['week_id']})",
        "",
        "Record once as a 5-minute screen walkthrough for YouTube, then export the audio track for Spotify and Apple Podcasts.",
        "",
        "## Spoken Script (~5 Minutes)",
        "",
        "### [0:00 - 0:30] Intro",
        "[SCREEN CUE: Show medium.com/google-cloud homepage and this week's Substack issue.]",
        f"Hi everyone, I'm Romin. Dozens of engineering articles went live on Google Cloud Medium this week ({week['week_id']}). "
        "To save you the scrolling, here are the standout community reads worth your time, with all links in the description below.",
        "",
    ]

    for idx, item in enumerate(items, start=1):
        lines.extend(
            [
                f"### Pick {idx}: {item['title']} ({item['track']}, {item['read_time_min']} min)",
                "[SCREEN CUE: Open the Medium article, scroll to its architecture diagram or code snippet.]",
                f"Number {idx} is by {item['author']} in the {item['track']} track. {item['summary']} "
                "If that hits a problem you are dealing with, grab the full walkthrough and code from link "
                f"{idx} below.",
                "",
            ]
        )

    if week["hidden_gem"]:
        gem = week["hidden_gem"]
        lines.extend(
            [
                "### Hidden Gem of the Week",
                "[SCREEN CUE: Show the Hidden Gem article.]",
                f"And this week's Hidden Gem is \"{gem['title']}\" by {gem['author']}. {gem['summary']}",
                "",
            ]
        )

    lines.extend(
        [
            "### Outro (Last 20 Seconds)",
            "Every link is right at the top of the description. Subscribe to the Google Cloud Medium Weekly section "
            "on GCP Tech Nuggets if you want these 5 picks in your inbox every Friday.",
            "",
            "## YouTube Description & Podcast Show Notes",
            "",
            "```text",
            f"This week's top community engineering articles from Google Cloud Medium ({week['week_id']}):",
            "",
        ]
    )
    for idx, item in enumerate(items, start=1):
        lines.append(f"{idx}. {item['title']} ({item['author']}, {item['read_time_min']} min): {item['url']}")
    if week["hidden_gem"]:
        gem = week["hidden_gem"]
        lines.append(f"Hidden Gem: {gem['title']} ({gem['author']}, {gem['read_time_min']} min): {gem['url']}")
    lines.extend(
        [
            "",
            "Subscribe to the weekly Friday digest on Substack (Google Cloud Medium Weekly).",
            "```",
            "",
            "## NotebookLM Audio Brief Input (Optional)",
            "",
            "Paste the block below into NotebookLM if you want a conversational 6-minute audio overview (add a 20-second human intro):",
            "",
            "```text",
            f"Episode focus: Summarize these curated Google Cloud Medium articles for {week['week_id']} in plain English. "
            "Highlight the concrete engineering problem each author solved and remind listeners that full code and steps are linked in the show notes.",
            "",
        ]
    )
    for item in items + ([week["hidden_gem"]] if week["hidden_gem"] else []):
        lines.append(f"- {item['title']} by {item['author']} ({item['track']}): {item['summary']}")
    lines.extend(["```", "", "## Two 60-Second Vertical Article Trailers (YouTube Shorts / LinkedIn Video)", ""])

    for idx, item in enumerate(items[:2], start=1):
        lines.extend(
            [
                f"### Trailer {idx}: {item['title']}",
                "- **0-5s (Hook):** Still running into trouble with " + item["track"] + "? Look at what " + item["author"] + " tested this week.",
                f"- **5-45s (Visual + Core Insight):** [Show diagram/code on screen] {item['summary']}",
                f"- **45-60s (CTA):** Full code and config are in {item['author']}'s post on Google Cloud Medium. Link is in the post.",
                "",
            ]
        )

    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def build_author_share_kits(week: dict) -> str:
    """Build 06-author-share-kits.md so featured authors amplify their own picks."""
    all_featured = list(week["picks"])
    if week["hidden_gem"]:
        all_featured.append(week["hidden_gem"])

    lines: list[str] = [
        f"# Author Share Kits ({week['week_id']})",
        "",
        "Send a quick note to each featured author (via Medium private note, LinkedIn, or email) with a ready-to-share blurb.",
        "",
    ]

    for idx, item in enumerate(all_featured, start=1):
        label = "Hidden Gem" if item.get("is_hidden_gem") else f"Pick #{idx}"
        lines.extend(
            [
                f"## {label}: {item['author']} ({item['title']})",
                "",
                "**Message to Author:**",
                "```text",
                f"Hi {item['author']}, thanks for contributing to Google Cloud Medium! "
                f"I selected \"{item['title']}\" as one of our featured picks for {week['week_id']} "
                "in Google Cloud Medium Weekly (going out to subscribers on Friday). "
                "Feel free to adapt the short blurb below if you want to share it with your network.",
                "```",
                "",
                "**Ready-to-Adapt Share Blurb (Plain Text):**",
                "```text",
                f"Glad to see my article \"{item['title']}\" featured in this week's Google Cloud Medium Weekly picks.",
                "",
                item["summary"],
                "",
                f"Read it here: {item['url']}",
                "#GoogleCloud #CloudEngineering",
                "```",
                "",
            ]
        )
    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def generate_pack(
    input_path: Path,
    out_dir: Path,
    week_id: str | None = None,
    archive_path: Path | None = None,
    rss_url: str = "https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml",
) -> Path:
    """Generate all 6 weekly launch pack files inside out_dir/pack-<week_id>."""
    week = load_selected_week(input_path, week_id)
    pack_dir = resolve_safe_pack_dir(out_dir, week["week_id"])

    featured_urls = {p["url"] for p in week["picks"]}
    if week["hidden_gem"]:
        featured_urls.add(week["hidden_gem"]["url"])

    also_published = load_also_published(archive_path, week["week_id"], featured_urls)

    files = {
        "01-substack-friday-digest.md": build_substack_digest(week, also_published, rss_url),
        "02-daily-picks-mon-fri.md": build_daily_picks(week),
        "03-wednesday-track-carousel.md": build_wednesday_carousel(week),
        "04-substack-notes.md": build_substack_notes(week),
        "05-video-and-audio-script.md": build_video_audio_script(week),
        "06-author-share-kits.md": build_author_share_kits(week),
    }

    for filename, content in files.items():
        (pack_dir / filename).write_text(content, encoding="utf-8")

    return pack_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate weekly multi-format launch pack from curated weeks.")
    parser.add_argument("--input", default="curated/weeks.json", help="Path to curated weeks JSON.")
    parser.add_argument("--week", default=None, help="Optional week_id (YYYY-Www); defaults to latest week.")
    parser.add_argument("--archive", default="data/articles.json", help="Optional RSS archive for Also Published list.")
    parser.add_argument("--out-dir", default="work", help="Output base directory (creates pack-<week_id>/).")
    parser.add_argument(
        "--rss-url",
        default="https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml",
        help="Published Top 5 Weekly RSS URL for Slack/Discord instructions.",
    )
    args = parser.parse_args()

    archive_path = Path(args.archive) if args.archive else None
    pack_dir = generate_pack(
        input_path=Path(args.input),
        out_dir=Path(args.out_dir),
        week_id=args.week,
        archive_path=archive_path,
        rss_url=args.rss_url,
    )
    print(f"Generated 6-file weekly launch pack in {pack_dir}")


if __name__ == "__main__":
    main()
