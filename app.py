"""
Local job-openings dashboard.

Run:
    cd "Personal Project"
    python3 app.py
Then open http://localhost:8000 in your browser.

No database, no external dependencies — just Python's standard library.
The whole page is rendered on the server (plain HTML, no JavaScript).
Data is fetched live on startup and cached in memory for 10 minutes;
visit /?refresh=1 to force a fresh fetch.
"""

import html
import time
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import fetchers

PORT = 8000
CACHE_TTL = 600  # seconds
_cache = {"time": 0, "jobs": None, "errors": None}

COMPANY_COLORS = {
    "Nvidia": "#76b900", "Intel": "#0068b5", "AMD": "#ed1c24",
    "Google": "#4285f4", "Qualcomm": "#3253dc", "ARM": "#0091bd",
    "SiFive": "#6b4fbb", "Cerebras": "#ff6a3d", "d-Matrix": "#00a39c",
    "Quadric": "#e0a80d",
}


def get_data(force=False):
    now = time.time()
    if force or _cache["jobs"] is None or now - _cache["time"] > CACHE_TTL:
        jobs, errors = fetchers.fetch_all()
        _cache.update(time=now, jobs=jobs, errors=errors)
    return _cache["jobs"], _cache["errors"]


def group_by_date(jobs):
    """Return list of (date_label, [jobs]) sorted newest first, undated last."""
    dated, undated = {}, []
    for j in jobs:
        if j["posted_date"]:
            dated.setdefault(j["posted_date"], []).append(j)
        else:
            undated.append(j)
    groups = []
    for d in sorted(dated.keys(), reverse=True):
        groups.append((d, sorted(dated[d], key=lambda x: x["company"])))
    if undated:
        groups.append(("Date not available", sorted(undated, key=lambda x: x["company"])))
    return groups


def esc(s):
    return html.escape(str(s or ""))


def render_page(jobs, errors):
    total = len(jobs)
    groups = group_by_date(jobs)
    fetched_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    rows = []
    for label, items in groups:
        if label == "Date not available":
            heading = "🔎 Date not available (verify on portal)"
        else:
            d = dt.date.fromisoformat(label)
            days_ago = (dt.date.today() - d).days
            ago = "today" if days_ago == 0 else \
                  "yesterday" if days_ago == 1 else f"{days_ago} days ago"
            heading = f"📅 {d.strftime('%A, %d %b %Y')} · {ago} · {len(items)} job(s)"
        rows.append(f'<h2 class="date-head">{esc(heading)}</h2>')
        rows.append('<div class="cards">')
        for j in items:
            color = COMPANY_COLORS.get(j["company"], "#666")
            exp = f'<span class="exp">🧭 {esc(j["experience"])}</span>' if j["experience"] else ""
            desc = f'<p class="desc">{esc(j["description"])}</p>' if j["description"] else ""
            rows.append(f"""
            <div class="card">
              <div class="card-top">
                <span class="badge" style="background:{color}">{esc(j['company'])}</span>
                <span class="jid">ID: {esc(j['job_id'])}</span>
                {exp}
              </div>
              <a class="title" href="{esc(j['url'])}" target="_blank" rel="noopener">{esc(j['title'])}</a>
              <div class="loc">📍 {esc(j['location'])}</div>
              {desc}
              <a class="apply" href="{esc(j['url'])}" target="_blank" rel="noopener">Open job page →</a>
            </div>""")
        rows.append('</div>')

    err_html = ""
    if errors:
        items = "".join(f"<li><b>{esc(k)}</b>: {esc(v)}</li>" for k, v in errors.items())
        err_html = f'<div class="errors"><b>Some sources failed this run:</b><ul>{items}</ul></div>'

    body = "\n".join(rows) if groups else '<p class="empty">No matching jobs in the last 5 days.</p>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Compiler / Systems Jobs — India</title>
<style>
  body {{ font-family: system-ui, Arial, sans-serif; margin: 0; background:#f4f5f7; color:#1a1a1a; }}
  header {{ background:#111827; color:#fff; padding:18px 28px; }}
  header h1 {{ margin:0; font-size:20px; }}
  header .sub {{ color:#9ca3af; font-size:13px; margin-top:4px; }}
  header a.refresh {{ color:#76b900; text-decoration:none; font-size:13px; }}
  main {{ max-width:1000px; margin:0 auto; padding:20px 28px 60px; }}
  .date-head {{ font-size:16px; margin:28px 0 10px; padding-bottom:6px;
               border-bottom:2px solid #d1d5db; }}
  .cards {{ display:flex; flex-direction:column; gap:12px; }}
  .card {{ background:#fff; border:1px solid #e5e7eb; border-radius:8px;
           padding:14px 16px; box-shadow:0 1px 2px rgba(0,0,0,.04); }}
  .card-top {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:6px; }}
  .badge {{ color:#fff; font-size:11px; font-weight:700; padding:2px 8px;
            border-radius:10px; letter-spacing:.3px; }}
  .jid {{ font-size:12px; color:#6b7280; }}
  .exp {{ font-size:12px; color:#b45309; background:#fef3c7; padding:1px 7px; border-radius:8px; }}
  a.title {{ display:inline-block; font-size:15px; font-weight:600; color:#1d4ed8;
             text-decoration:none; margin:2px 0; }}
  a.title:hover {{ text-decoration:underline; }}
  .loc {{ font-size:13px; color:#374151; margin:2px 0 6px; }}
  .desc {{ font-size:13px; color:#4b5563; margin:6px 0; line-height:1.45; }}
  a.apply {{ font-size:13px; color:#059669; text-decoration:none; }}
  .errors {{ background:#fef2f2; border:1px solid #fecaca; padding:10px 14px;
             border-radius:8px; font-size:13px; margin-bottom:10px; }}
  .empty {{ color:#6b7280; }}
</style>
</head>
<body>
<header>
  <h1>Compiler / Systems Job Openings — India</h1>
  <div class="sub">Nvidia · Intel · AMD · Google · Qualcomm · ARM · SiFive · Cerebras · d-Matrix · Quadric &nbsp;|&nbsp;
    {total} openings · last {fetchers.LOOKBACK_DAYS} days · fetched {fetched_at} &nbsp;|&nbsp;
    <a class="refresh" href="/?refresh=1">⟳ force refresh</a></div>
</header>
<main>
  {err_html}
  {body}
</main>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path not in ("/", "/index.html"):
            self.send_error(404, "Not found")
            return
        force = parse_qs(parsed.query).get("refresh", ["0"])[0] == "1"
        try:
            jobs, errors = get_data(force=force)
            page = render_page(jobs, errors)
        except Exception as e:
            page = f"<h1>Fetch failed</h1><pre>{html.escape(str(e))}</pre>"
        data = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass  # keep the console quiet


if __name__ == "__main__":
    print("Fetching jobs on startup (about 15-20s)…")
    get_data(force=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Serving on http://localhost:{PORT}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
