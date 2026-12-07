#!/usr/bin/env python3
"""Prepare a structured AI triage prompt and optionally call Gemini to shortlist articles.

Uses only Python 3 standard library modules. Never passes API keys in URL query strings;
reads GEMINI_API_KEY from the environment and sends it via the x-goog-api-key header.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

WEEK_ID_PATTERN = re.compile(r"^\d{4}-W\d{2}$")
MODEL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")
GEMINI_HOST = "generativelanguage.googleapis.com"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TRACK_ORDER = (
    "AI & Agents",
    "Data & Databases",
    "GKE & Cloud Run",
    "Security & FinOps",
    "Cloud & DevOps",
)


def scrub_em_dashes(text: str) -> str:
    """Replace Unicode em dashes with plain hyphens or commas."""
    text = text.replace(" \u2014 ", " - ")
    text = text.replace("\u2014", " - ")
    return text


def validate_week_id(week_id: str) -> str:
    """Validate strict YYYY-Www format to prevent path traversal."""
    if not WEEK_ID_PATTERN.fullmatch(week_id):
        raise ValueError(f"Invalid week format '{week_id}'. Expected YYYY-Www (for example, 2026-W50).")
    return week_id


def validate_model_name(model: str) -> str:
    """Validate Gemini model identifier against strict allow-list pattern."""
    if not MODEL_NAME_PATTERN.fullmatch(model):
        raise ValueError(f"Invalid model name '{model}'.")
    return model


def resolve_safe_output(out_dir: Path, filename: str) -> Path:
    """Ensure the output file path stays strictly inside out_dir."""
    base = out_dir.resolve()
    target = (base / filename).resolve()
    if target.parent != base:
        raise ValueError(f"Unsafe output path outside {base}: {target}")
    return target


def build_ssl_context() -> ssl.SSLContext:
    """Build a strict TLS context, falling back to macOS system CA bundle if needed."""
    verify_paths = ssl.get_default_verify_paths()
    if verify_paths.cafile is None and Path("/etc/ssl/cert.pem").exists():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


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


def load_filtered_articles(archive_path: Path, days: int, week: str | None) -> tuple[list[dict], str, str]:
    """Load articles from archive and filter by ISO week or trailing days."""
    if not archive_path.exists():
        raise FileNotFoundError(f"Archive not found: {archive_path}. Run scripts/collect_rss.py first.")

    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    all_articles = payload.get("articles", []) if isinstance(payload, dict) else payload

    if week:
        clean_week = validate_week_id(week)
        matched = [a for a in all_articles if a.get("week_id") == clean_week]
        label = clean_week
        scope = f"ISO week {clean_week}"
    else:
        if days < 1 or days > 365:
            raise ValueError("--days must be between 1 and 365")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        matched = [
            a
            for a in all_articles
            if datetime.fromisoformat(a["pub_date"].replace("Z", "+00:00")) >= cutoff
        ]
        label = f"last-{days}-days-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
        scope = f"Last {days} days (since {cutoff.strftime('%Y-%m-%d %H:%M UTC')})"

    matched.sort(key=lambda a: a["pub_date"], reverse=True)
    return matched, label, scope


def build_triage_prompt(articles: list[dict], label: str, scope: str) -> str:
    """Build the editorial triage prompt containing rubric, bursts, and candidate articles."""
    bursts = detect_bursts(articles)

    lines: list[str] = [
        f"# Editorial AI Triage Prompt ({label})",
        "",
        "You are helping the Editor of the Google Cloud Medium publication (`medium.com/google-cloud`) "
        "filter this week's articles into a high-signal shortlist.",
        "",
        "## Selection Rubric",
        "1. Prioritize real production engineering: working code, Terraform, architecture trade-offs, "
        "benchmarks, GitHub repos, and concrete war stories.",
        "2. Aim for track diversity across: AI & Agents, Data & Databases, GKE & Cloud Run, "
        "Security & FinOps, and Cloud & DevOps.",
        "3. Flag thin, generic, or promotional posts and skip them for the shortlist.",
        "4. Pay extra attention to Publishing Burst Warnings below: strong posts published within the same "
        "2-minute batch often get buried in Medium's feed and make great Hidden Gems.",
        "",
        "## Writing & Voice Rules (Strict)",
        "- Plain, warm developer English.",
        "- Zero em dashes anywhere (never use Unicode U+2014; use commas, periods, colons, or hyphens).",
        "- Zero hype or AI buzzwords (never use: game-changing, revolutionary, unlock, supercharge, "
        "seamless, robust, delve, cutting-edge).",
        "- Every summary must be 2 crisp sentences leading with the concrete problem solved.",
        "",
        "## Required Output Format",
        "1. **Top 12 Shortlist** grouped by track (`Title`, `Author`, `URL`, `Read Time`, 2-sentence summary, and why it stood out).",
        "2. **Recommended 5 Picks + 1 Hidden Gem** (with 1-sentence reason for each choice).",
        "3. **Ready-to-Edit `curated/weeks.json` Block** for the recommended 5 Picks + 1 Hidden Gem.",
        "",
        f"## Candidate Pool ({len(articles)} articles | {scope})",
    ]

    if bursts:
        lines.append("")
        lines.append("### Publishing Burst Warnings")
        for cluster in bursts:
            lines.append(
                f"- {len(cluster)} articles published between {cluster[0]['pub_date']} and {cluster[-1]['pub_date']}:"
            )
            for item in cluster:
                lines.append(f"  - {scrub_em_dashes(item['title'])} ({item['url']})")

    for track in TRACK_ORDER:
        track_items = [a for a in articles if a.get("track", "Cloud & DevOps") == track]
        if not track_items:
            continue
        lines.append("")
        lines.append(f"### {track} ({len(track_items)})")
        for idx, art in enumerate(track_items, start=1):
            tags = ", ".join(art.get("tags") or []) or "none"
            excerpt = scrub_em_dashes((art.get("excerpt") or "").replace("\n", " ").strip()[:800])
            title = scrub_em_dashes(art["title"])
            lines.extend(
                [
                    f"{idx}. **{title}**",
                    f"   - Author: {art['author']} | Published: {art['pub_date']} | Track: {art.get('track', 'Cloud & DevOps')}",
                    f"   - URL: {art['url']}",
                    f"   - Signals: {art.get('read_time_min', 1)} min read | has_code={art.get('has_code', False)} "
                    f"| has_github={art.get('has_github', False)} | images={art.get('image_count', 0)}",
                    f"   - Tags: {tags}",
                    f"   - Excerpt: {excerpt}",
                    "",
                ]
            )

    if not articles:
        lines.append("")
        lines.append("No articles matched this window.")

    return scrub_em_dashes("\n".join(lines).rstrip() + "\n")


def call_gemini(prompt_text: str, model: str) -> str:
    """Send triage prompt to Gemini API using header-based authentication."""
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Export GEMINI_API_KEY or run with --mode prompt."
        )

    clean_model = validate_model_name(model)
    url = f"https://{GEMINI_HOST}/v1beta/models/{urllib.parse.quote(clean_model)}:generateContent"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != GEMINI_HOST:
        raise ValueError(f"Unexpected Gemini endpoint: {url}")

    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {"temperature": 0.3},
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

    ssl_ctx = build_ssl_context()
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl_ctx) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Gemini API request failed with HTTP {exc.code}") from exc

    if len(raw) > MAX_RESPONSE_BYTES:
        raise RuntimeError("Gemini API response exceeded size limit")

    payload = json.loads(raw.decode("utf-8"))
    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini API returned no candidates")
    parts = candidates[0].get("content", {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise RuntimeError("Gemini API returned empty text")
    return scrub_em_dashes(text) + "\n"


def run_triage(
    archive_path: Path,
    out_dir: Path,
    days: int,
    week: str | None,
    mode: str,
    model: str,
) -> tuple[Path, Path | None, int]:
    """Generate triage prompt file and optionally Gemini shortlist file."""
    articles, label, scope = load_filtered_articles(archive_path, days=days, week=week)
    out_dir.mkdir(parents=True, exist_ok=True)

    prompt_text = build_triage_prompt(articles, label=label, scope=scope)
    prompt_path = resolve_safe_output(out_dir, f"triage-prompt-{label}.md")
    prompt_path.write_text(prompt_text, encoding="utf-8")

    effective_mode = mode
    if mode == "auto":
        effective_mode = "gemini" if (os.environ.get("GEMINI_API_KEY") or "").strip() else "prompt"

    shortlist_path: Path | None = None
    if effective_mode == "gemini":
        shortlist_text = call_gemini(prompt_text, model=model)
        shortlist_path = resolve_safe_output(out_dir, f"shortlist-{label}.md")
        shortlist_path.write_text(shortlist_text, encoding="utf-8")

    return prompt_path, shortlist_path, len(articles)


def main() -> None:
    default_model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    parser = argparse.ArgumentParser(description="Build AI triage prompt and optional Gemini shortlist.")
    parser.add_argument("--days", type=int, default=7, help="Trailing days to include (default: 7).")
    parser.add_argument("--week", default=None, help="Optional ISO week filter in YYYY-Www format.")
    parser.add_argument("--archive", default="data/articles.json", help="Path to master archive JSON.")
    parser.add_argument("--out-dir", default="work", help="Output directory for triage files.")
    parser.add_argument(
        "--mode",
        choices=("auto", "prompt", "gemini"),
        default="auto",
        help="prompt writes prompt file only; gemini calls API; auto uses gemini if GEMINI_API_KEY is set.",
    )
    parser.add_argument("--model", default=default_model, help="Gemini model name for gemini mode.")
    args = parser.parse_args()

    validate_model_name(args.model)
    prompt_path, shortlist_path, count = run_triage(
        archive_path=Path(args.archive),
        out_dir=Path(args.out_dir),
        days=args.days,
        week=args.week,
        mode=args.mode,
        model=args.model,
    )

    print(f"Prepared triage prompt for {count} article(s): {prompt_path}")
    if shortlist_path:
        print(f"Generated AI shortlist: {shortlist_path}")
    else:
        print(
            "Prompt-only mode: feed that prompt file to Antigravity (or set GEMINI_API_KEY and rerun with --mode gemini)."
        )


if __name__ == "__main__":
    main()
