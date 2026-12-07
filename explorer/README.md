# Google Cloud Medium Explorer (v2)

Searchable, filterable discovery front door and click tracker for [medium.com/google-cloud](https://medium.com/google-cloud), built with Python 3.12's standard library (zero third-party packages) and ready for Cloud Run.

## Features

- **Synced automatically from GitHub:** Fetches `data/articles.json` and `curated/weeks.json` from `rominirani/gcp-medium-curator` (cached for 5 minutes), with automatic local fallback when running inside the repo.
- **"What are you building today?" Finder (`/api/ask`):** Uses Gemini (`gemini-2.5-flash` via `GEMINI_API_KEY`) to recommend the top 3 matching community articles with 1-sentence reasons, and automatically falls back to a weighted keyword/tag scorer when no API key is configured.
- **Built-in Click Redirector (`/go/<article_id>?src=...&fmt=...`):** Logs structured JSON click events (`event: "medium_click"`) to Cloud Logging before issuing a `302` redirect to Medium.

## Run Locally

From the repository root:

```bash
USE_LOCAL_DATA=1 python3 explorer/server.py
```

Then open `http://127.0.0.1:8080` in your browser.

To test Gemini AI search locally, export `GEMINI_API_KEY` before starting the server:

```bash
export GEMINI_API_KEY="your-key"
USE_LOCAL_DATA=1 python3 explorer/server.py
```

## Run Automated Tests

```bash
python3 explorer/test_server.py
```

## Deploy to Google Cloud Run

Deploy directly from source without storing any secrets in the repo:

```bash
gcloud run deploy gcp-medium-explorer \
  --source explorer \
  --region us-central1 \
  --project YOUR_PROJECT_ID \
  --allow-unauthenticated
```

To enable Gemini natural-language search in Cloud Run, store your key in Secret Manager (`gemini-api-key`) and attach it with `--set-secrets`:

```bash
gcloud run deploy gcp-medium-explorer \
  --source explorer \
  --region us-central1 \
  --project YOUR_PROJECT_ID \
  --allow-unauthenticated \
  --set-secrets GEMINI_API_KEY=gemini-api-key:latest
```

## Viewing Click Tracking Data in Cloud Logging

Every click through `/go/<article_id>?src=youtube&fmt=weekly_briefing` emits a structured JSON log entry (`jsonPayload.event="medium_click"`) with `article_id`, `title`, `track`, `src`, and `fmt`. You can query it directly in Cloud Logging or route it to BigQuery via a Cloud Logging sink.
