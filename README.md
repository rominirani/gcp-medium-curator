# Google Cloud Medium Curator

Automated RSS collector, AI-assisted weekly triage workflow, multi-format launch pack generator, and static Top 5 Weekly RSS publisher for the [Google Cloud Medium publication](https://medium.com/google-cloud).

## Why This Exists

Medium's publication RSS feed only exposes the latest 10 articles at any moment. Because Google Cloud Medium publishes 40 to 50 articles per week (often in multi-article bursts), a weekly check misses most posts.

This repository provides a complete weekly curation pipeline using pure Python 3 standard library scripts (no `pip install` needed) and free GitHub Actions:

1. **Automated 4-Hour RSS Archive (`scripts/collect_rss.py`):** Polls `https://medium.com/feed/google-cloud` every 4 hours via GitHub Actions and merges every article into `data/articles.json` and `data/weekly/YYYY-Www.json`.
2. **Weekly Triage Packet (`scripts/export_triage_packet.py`):** Exports a clean Markdown packet grouped by track (`AI & Agents`, `Data & Databases`, `GKE & Cloud Run`, `Security & FinOps`, `Cloud & DevOps`) with read-time estimates, code/GitHub signals, and publishing burst warnings.
3. **AI Triage Shortlist (`scripts/ai_triage.py`):** Generates a structured editorial triage prompt (`work/triage-prompt-*.md`) and optionally calls Gemini (`GEMINI_API_KEY`) to nominate a Top 12 Shortlist plus a recommended 5 Picks + 1 Hidden Gem.
4. **Static Slack & Discord RSS Feed (`scripts/build_weekly_rss.py`):** Reads `curated/weeks.json` and builds `docs/top5-weekly.xml` (valid RSS 2.0 with one combined weekly digest item) plus `docs/index.html` for GitHub Pages.
5. **Multi-Format Launch Pack (`scripts/generate_weekly_pack.py`):** Turns your approved week in `curated/weeks.json` into 6 ready-to-publish files under `work/pack-YYYY-Www/`:
   - `01-substack-friday-digest.md` (for the Google Cloud Medium Weekly section in GCP Tech Nuggets)
   - `02-daily-picks-mon-fri.md` (plain-text LinkedIn posts + strictly <= 280-char X posts)
   - `03-wednesday-track-carousel.md` (6-slide LinkedIn PDF carousel + companion post)
   - `04-substack-notes.md` (5 weekday Substack Notes)
   - `05-video-and-audio-script.md` (5-min video/podcast script, YouTube/podcast show notes, NotebookLM brief, and two 60-sec trailers)
   - `06-author-share-kits.md` (thank-you notes + ready-to-adapt share blurbs for each featured author)

## Weekly Thursday-to-Friday Workflow

If you use Antigravity with the `romin-devrel-kit` plugin installed, simply ask Antigravity to run **`gcp-medium-weekly-curator`** on this workspace. Or run the steps manually from the terminal:

### 1. Refresh the archive and export the triage packet

```bash
python3 scripts/collect_rss.py
python3 scripts/export_triage_packet.py --days 7
```

### 2. Run AI first-pass triage (prompt-only or Gemini API)

```bash
# Writes work/triage-prompt-*.md for Antigravity or Gemini Web
python3 scripts/ai_triage.py --days 7 --mode prompt

# Or call Gemini directly when GEMINI_API_KEY is exported
python3 scripts/ai_triage.py --days 7 --mode gemini
```

Review the Top 12 shortlist, pick your final **5 Picks + 1 Hidden Gem**, and add the week entry to `curated/weeks.json` (use `curated/weeks.example.json` as a reference).

### 3. Rebuild the Slack/Discord RSS feed and generate the launch pack

```bash
python3 scripts/build_weekly_rss.py
python3 scripts/generate_weekly_pack.py --input curated/weeks.json
```

## 5-Minute GitHub Setup

1. Create a new repository on GitHub (for example, `gcp-medium-curator`) and push this folder to `main`.
2. Open the **Actions** tab and confirm workflows are enabled.
   - `Collect Google Cloud Medium RSS` runs automatically every 4 hours (`0 */4 * * *`) and can also be run manually with **Run workflow**.
   - `Publish Weekly Top 5 RSS Feed` rebuilds `docs/` whenever `curated/weeks.json` changes.
3. Open **Settings -> Pages**:
   - Source: **Deploy from a branch**
   - Branch: `main`, Folder: `/docs`
   - Click **Save**.
4. Your live RSS feed for Slack and Discord channels will be available at:
   `https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml`

### Sharing With Teams (Slack & Discord)

- **Slack:** Install Slack's RSS app, open a channel such as `#gcp`, and run:
  `/feed subscribe https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml`
- **Discord:** Add an RSS bot such as MonitoRSS or FeedCord to your server and point it to the same `.xml` URL.
