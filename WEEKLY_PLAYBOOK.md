# Google Cloud Medium Weekly Playbook (1-Page Desk Reference)

**Goal:** Turn 40 to 50 weekly articles on [medium.com/google-cloud](https://medium.com/google-cloud) into a clear, multi-channel filter that drives readers back to the best community engineering posts.

**Time Budget:** ~2.5 to 3 hours/week total (batch most work on Thursday + Friday morning).

---

## Always-On Automation (0 min/week)

* **Every 4 hours (GitHub Actions):** `collect-rss.yml` archives all new Medium posts into `data/articles.json` so nothing falls off Medium's 10-item RSS window.
* **On push to `curated/weeks.json`:** `publish-feed.yml` rebuilds `https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml` for company Slack and Discord channels.

---

## The 5 Weekly Touchpoints

### 1. Thursday (60 min) - Curate, Generate & Schedule (Anchor Block)
1. **Refresh & shortlist (15 min):** Open `/Users/romin/agy2-projects/gcp-medium-curator` in Antigravity and say:
   `"Run gcp-medium-weekly-curator for the last 7 days"`
   *(Or run manually: `git pull && python3 scripts/collect_rss.py && python3 scripts/export_triage_packet.py --days 7 && python3 scripts/ai_triage.py --days 7 --mode prompt`)*
2. **Pick your winners (15 min):** Skim the Top 12 shortlist and Publishing Burst Warnings. Choose **5 Picks + 1 Hidden Gem** (prioritize working code, benchmarks, GitHub repos, and track balance).
3. **Build & publish RSS (5 min):** Let Antigravity update `curated/weeks.json`, run `build_weekly_rss.py` + `generate_weekly_pack.py`, then push:
   `git add curated/ docs/ && git commit -m "feat: publish week YYYY-Www picks" && git push`
4. **Schedule social & ping authors (25 min):** Using `work/pack-YYYY-Www/`:
   * Schedule Mon-Fri LinkedIn + X Daily Picks (`02-daily-picks-mon-fri.md`)
   * Schedule Wednesday's 6-slide Track Carousel (`03-wednesday-track-carousel.md`)
   * Schedule Mon-Fri Substack Notes (`04-short-notes.md`)
   * Send Author Share Kits (`06-author-share-kits.md`) to the 5+1 featured authors

### 2. Friday Morning (30-45 min) - Substack Digest + 5-Min Briefing
* **Substack Email:** Paste `01-substack-friday-digest.md` into the **Google Cloud Medium Weekly** section on `gcptechnuggets.substack.com` and publish.
* **Video & Audio (`05-video-and-audio-script.md`):** Record one 5-minute screen walkthrough for YouTube (put all 5 Medium links at the top of the description) and strip/publish the audio to Substack Podcast/Spotify/Apple (or run the NotebookLM brief + a 20-second human intro).

### 3. Mon - Fri (5-10 min/day) - Daily "1 Pick" + Substack Note
* Confirm the day's scheduled LinkedIn plain-text post, `<= 280`-char X post, and Substack Note are live. Tag the author and reply to early comments.

### 4. Wednesday (15 min) - Mid-Week Track Menu Carousel
* Publish the 6-slide LinkedIn PDF carousel (`03-wednesday-track-carousel.md`) so busy engineers jump straight to their track (`AI & Agents`, `Data & Databases`, `GKE & Cloud Run`, `Security & FinOps`).

### 5. Tue & Thu (10 min each) - 60-Second Vertical Article Trailers
* Post the two 60-second vertical clips from `05-video-and-audio-script.md` (0-5s pain point, 5-45s diagram/code, 45-60s CTA to Medium link) on YouTube Shorts, LinkedIn native video, and X.

---

## Friday 5-Minute Scorecard (Check Every Week)

1. **Substack Friday open rate & top-clicked Medium article** (from Substack link analytics).
2. **LinkedIn impressions & clicks:** Daily Picks vs. Wednesday Track Carousel.
3. **Medium Read Ratio (Reads / Views)** on your 5 Featured Picks vs. publication average.
4. **Submission bursts in `work/triage-*.md`:** Stagger Medium approvals across the day instead of approving 8 to 10 submissions at once.

---

## Quick Links & Commands

* **GitHub Repo:** `https://github.com/rominirani/gcp-medium-curator`
* **Slack / Discord RSS URL:** `https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml`
* **Substack Publication:** `https://gcptechnuggets.substack.com`
* **Medium Publication:** `https://medium.com/google-cloud`
* **Slack subscribe command:** `/feed subscribe https://rominirani.github.io/gcp-medium-curator/top5-weekly.xml`
