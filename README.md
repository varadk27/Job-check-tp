# Compiler / Systems Job Tracker — India

A tiny local dashboard that pulls **compiler / systems** job openings for **India**
from Nvidia, Intel, AMD and Google, filtered to the **last 5 days**, grouped by
posting date (newest on top). Qualcomm and ARM are shown as deep-link cards because
their career APIs are locked down.

## Run it

No installs needed — it uses only the Python standard library.

```bash
cd "Personal Project"
python3 app.py
```

Then open **http://localhost:8000** in your browser.

- Data is fetched live on startup and cached for 10 minutes.
- Click **⟳ force refresh** in the header (or visit `/?refresh=1`) to re-fetch.
- Stop the server with **Ctrl+C**.

## Files

| File | Purpose |
|------|---------|
| `app.py` | Built-in HTTP server + HTML rendering (no Flask needed) |
| `fetchers.py` | One fetcher per source; run `python3 fetchers.py` to test data only |

## How each source works

- **Nvidia, Intel** — Workday JSON API (list call pre-filters by "Posted N days",
  then a detail call gives the exact date, location and description).
- **AMD** — Phenom JSON API (`careers.amd.com/api/jobs`), full data incl. ISO dates.
- **Google** — parses the server-rendered results page (id + title + link; Google's
  list has no reliable date, so those land in a "Date not available" group).
- **Qualcomm** (Eightfold) / **ARM** (iCIMS) — APIs are auth-gated / closed, so the
  page shows a labelled card that deep-links into their portal with the search
  pre-filled.

## Tuning

- Role keywords: edit `ROLE_KEYWORDS` in `fetchers.py`.
- Time window: edit `LOOKBACK_DAYS` (default 5).
- Port: edit `PORT` in `app.py`.
