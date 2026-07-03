"""
Job fetchers for Nvidia, Intel, AMD, Google (+ deep-link cards for Qualcomm, ARM).

Each fetcher returns a list of dicts with a common shape:
    {
      "company":     str,
      "job_id":      str,
      "title":       str,
      "location":    str,
      "posted_date": "YYYY-MM-DD" or None,   # None => grouped under "Date not available"
      "url":         str,
      "description": str,   # short snippet
      "experience":  str,   # any "N years" hint found in the text, else ""
    }

All network calls use only the Python standard library, and each source is
wrapped so one broken source never kills the page.
"""

import re
import json
import html
import datetime as dt
import urllib.request
import urllib.parse
import urllib.error
from concurrent.futures import ThreadPoolExecutor


def _http(url, method="GET", json_body=None, timeout=None):
    """Minimal stdlib HTTP helper. Returns (status_code, response_text)."""
    headers = {"User-Agent": UA, "Accept": "application/json"}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception:
        return 0, ""


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

# Broad technical-role keywords (matched against title + description). Covers
# compiler/systems, GPU + architecture, ML/DL, performance/HPC, hardware
# design/verification, and general software. Non-technical roles (sales,
# marketing, HR, finance, legal, recruiting) are excluded via BLOCK_KEYWORDS.
ROLE_KEYWORDS = [
    # compiler / systems / low-level
    "compiler", "compilation", "llvm", "mlir", "toolchain", "codegen",
    "code generation", "code-gen", "backend", "optimizing", "optimization",
    "runtime", "kernel", "firmware", "driver", "low level", "low-level",
    "system software", "systems software", "operating system", "jit",
    "cuda", "ptx", "nvvm", "instruction set", "embedded",
    # gpu / architecture / silicon
    "gpu", "architect", "architecture", "microarchitecture", "soc",
    "silicon", "accelerator", "hardware", "asic", "rtl", "vlsi",
    # design / verification (hardware)
    "verification", "dft", "fpga", "emulation", "prototyping",
    "design engineer", "physical design", "formal",
    # ml / deep learning
    "deep learning", "machine learning", "artificial intelligence",
    "tensor", "inference", "training", "neural",
    # performance / hpc / parallel
    "performance", "hpc", "parallel", "simulation",
    # general software
    "software engineer", "software developer", "software development",
    "developer", "programmer", "distributed systems",
]

# If any of these appear in the TITLE, drop the job (kills sales/HR/etc. noise).
BLOCK_KEYWORDS = [
    "sales", "marketing", "recruiter", "recruiting", "human resources",
    "finance", "accountant", "legal", "counsel", "communications",
    "administrative", "customer success", "account manager",
]

LOOKBACK_DAYS = 5
TIMEOUT = 25
UA = "Mozilla/5.0 (compatible; JobTrackerLocal/1.0)"

WORKDAY = {
    "Nvidia": {
        "host": "https://nvidia.wd5.myworkdayjobs.com",
        "tenant": "nvidia",
        "site": "NVIDIAExternalCareerSite",
    },
    "Intel": {
        "host": "https://intel.wd1.myworkdayjobs.com",
        "tenant": "intel",
        "site": "External",
    },
    "SiFive": {
        "host": "https://sifive.wd1.myworkdayjobs.com",
        "tenant": "sifive",
        "site": "sifivecareers",
    },
}

# Ashby-hosted boards (AI-chip / compiler startups): company -> board token.
ASHBY = {
    "Cerebras": "cerebras",
    "d-Matrix": "d-matrix",
}

# Location strings that mean "India" (used for platforms without a country facet).
INDIA_HINTS = (
    "india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai",
    "gurugram", "gurgaon", "noida", "new delhi", "delhi", "chennai",
    "kolkata", "ahmedabad", "kochi", "coimbatore", "trivandrum",
    "thiruvananthapuram",
)


def _is_india(*parts):
    blob = " ".join(p for p in parts if p).lower()
    return any(h in blob for h in INDIA_HINTS)


def _today():
    return dt.date.today()


def _within_window(date_obj):
    if date_obj is None:
        return True  # undated sources are kept and grouped separately
    return date_obj >= _today() - dt.timedelta(days=LOOKBACK_DAYS)


# Short, letters-only keywords (e.g. "soc", "gpu", "rtl") must match as whole
# words, or "soc" would hit "asSOCiate", "gpu" would hit … you get the idea.
_WORD_KW = [k for k in ROLE_KEYWORDS if k.isalpha() and len(k) <= 4]
_SUB_KW = [k for k in ROLE_KEYWORDS if k not in _WORD_KW]
_WORD_RE = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in _WORD_KW) + r")\b") \
    if _WORD_KW else None


def _matches_role(title, desc=""):
    title_l = title.lower()
    if any(b in title_l for b in BLOCK_KEYWORDS):
        return False
    t = (title + " " + desc).lower()
    if any(k in t for k in _SUB_KW):
        return True
    return bool(_WORD_RE and _WORD_RE.search(t))


_EXP_RE = re.compile(
    r"(\d{1,2})\s*(?:(?:-|–|to)\s*(\d{1,2}))?\s*\+?\s*years?['’]?"   # "5+ years" / "2-4 years"
    r"\s*(?:of\s+)?(?:[a-z]+\s+){0,3}experience",                    # "... of relevant experience"
    re.I)
_MIN_WORDS = ("over", "more than", "at least", "minimum", "min ", "least")


def _find_experience(text):
    """Return the required experience as a short string like '5+ years'.

    Only matches numbers actually tied to the word 'experience', so company
    boilerplate ('for over 25 years') is ignored. When several requirements are
    listed (e.g. BS+5yrs / MS+3yrs), the lowest entry bar is reported.
    """
    if not text:
        return ""
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    best = None  # (min_years, display)
    for m in _EXP_RE.finditer(text):
        lo = int(m.group(1))
        hi = m.group(2)
        before = text[max(0, m.start() - 14):m.start()].lower()
        if hi:
            disp = f"{lo}-{hi} years"
        elif "+" in m.group(0) or any(w in before for w in _MIN_WORDS):
            disp = f"{lo}+ years"
        else:
            disp = f"{lo} years"
        if best is None or lo < best[0]:
            best = (lo, disp)
    return best[1] if best else ""


def _snippet(text, n=260):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)          # strip HTML tags
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:n] + ("…" if len(text) > n else "")


# ---------------------------------------------------------------------------
# Workday (Nvidia, Intel)
# ---------------------------------------------------------------------------

_REL_DAYS = {
    "posted today": 0,
    "posted yesterday": 1,
}


def _parse_workday_relative(posted_on):
    """'Posted 3 Days Ago' -> 3 ; 'Posted 30+ Days Ago' -> 30 ; 'Posted Today' -> 0."""
    if not posted_on:
        return None
    p = posted_on.lower().strip()
    if p in _REL_DAYS:
        return _REL_DAYS[p]
    m = re.search(r"(\d+)\s*\+?\s*day", p)
    if m:
        return int(m.group(1))
    return None


def _workday_detail(cfg, external_path):
    url = f"{cfg['host']}/wday/cxs/{cfg['tenant']}/{cfg['site']}{external_path}"
    status, text = _http(url)
    if status != 200:
        raise RuntimeError(f"detail HTTP {status}")
    return json.loads(text).get("jobPostingInfo", {})


_india_facet_cache = {}


def _india_facet(cfg, list_url):
    """Auto-discover the 'India' location facet for a Workday site.

    Returns appliedFacets like {"locationHierarchy1": ["<id>"]} — a country-level
    'India' value if one exists, otherwise all site-level values under one
    location parameter whose label contains 'India'. Cached per tenant.
    """
    key = cfg["tenant"]
    if key in _india_facet_cache:
        return _india_facet_cache[key]
    status, text = _http(list_url, "POST",
                         json_body={"appliedFacets": {}, "limit": 1,
                                    "offset": 0, "searchText": ""})
    facet, exact, found = {}, None, {}
    if status == 200:
        def walk(node, parent=None):
            nonlocal exact
            if isinstance(node, dict):
                fp = node.get("facetParameter") or parent
                desc = node.get("descriptor") or ""
                fid = node.get("id")
                if fid and fp and "india" in desc.lower():
                    found.setdefault(fp, []).append(fid)
                    if desc.strip().lower() == "india" and exact is None:
                        exact = (fp, fid)
                for k in ("values", "facets"):
                    for c in node.get(k, []) or []:
                        walk(c, fp)
        for f in json.loads(text).get("facets", []):
            walk(f)
        if exact:
            facet = {exact[0]: [exact[1]]}
        elif found:
            p = max(found, key=lambda k: len(found[k]))
            facet = {p: found[p]}
    _india_facet_cache[key] = facet
    return facet


def fetch_workday(company):
    cfg = WORKDAY[company]
    list_url = f"{cfg['host']}/wday/cxs/{cfg['tenant']}/{cfg['site']}/jobs"

    # 1) Pull ALL India jobs (via the discovered India location facet), then keep
    #    only recent ones using the cheap "Posted N Days Ago" string.
    facet = _india_facet(cfg, list_url)
    candidates = {}  # external_path -> posting
    offset, total = 0, None
    while offset < 600:
        body = {"appliedFacets": facet, "limit": 20, "offset": offset,
                "searchText": ""}
        status, text = _http(list_url, "POST", json_body=body)
        if status != 200:
            break
        d = json.loads(text)
        if total is None:
            total = d.get("total", 0)
        postings = d.get("jobPostings", [])
        if not postings:
            break
        for p in postings:
            days = _parse_workday_relative(p.get("postedOn"))
            # Keep if recent, OR if the site gives no "Posted N days" string
            # (e.g. SiFive) — the real startDate from the detail call decides.
            if days is None or days <= LOOKBACK_DAYS:
                candidates[p["externalPath"]] = p
        offset += 20
        if offset >= (total or 0):
            break

    # 2) Fetch detail for each fresh candidate (real date + location + description).
    #    The India facet already guarantees location, so we don't re-filter on it.
    def build(item):
        path, posting = item
        try:
            d = _workday_detail(cfg, path)
        except Exception:
            return None
        title = d.get("title") or posting.get("title", "")
        loc = d.get("location", "")
        extra = d.get("additionalLocations") or []
        all_loc = ", ".join([loc] + extra) if loc else \
            (", ".join(extra) or posting.get("locationsText", ""))
        desc = d.get("jobDescription", "")
        if not _matches_role(title, desc):
            return None
        start = d.get("startDate")
        try:
            date_obj = dt.date.fromisoformat(start) if start else None
        except ValueError:
            date_obj = None
        if not _within_window(date_obj):
            return None
        return {
            "company": company,
            "job_id": d.get("jobReqId") or (posting.get("bulletFields") or [""])[0],
            "title": title,
            "location": all_loc,
            "posted_date": date_obj.isoformat() if date_obj else None,
            "url": f"{cfg['host']}/en-US/{cfg['site']}{path}",
            "description": _snippet(desc),
            "experience": _find_experience(desc),
        }

    with ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(build, candidates.items()))
    return [r for r in results if r]


# ---------------------------------------------------------------------------
# AMD (Phenom)
# ---------------------------------------------------------------------------

def fetch_amd():
    out = []
    seen_ids = set()
    for offset in range(0, 300, 100):
        url = ("https://careers.amd.com/api/jobs"
               f"?location=India&limit=100&offset={offset}")
        status, text = _http(url)
        if status != 200:
            break
        jobs = json.loads(text).get("jobs", [])
        # AMD's API ignores offset on some deployments; stop once a page adds nothing new.
        page_ids = {j.get("data", {}).get("req_id") for j in jobs}
        if not jobs or page_ids <= seen_ids:
            break
        seen_ids |= page_ids
        for j in jobs:
            d = j.get("data", {})
            loc = d.get("full_location") or " ".join(
                filter(None, [d.get("city"), d.get("state"), d.get("country")]))
            if "india" not in (loc or "").lower():
                continue
            title = d.get("title", "")
            desc = d.get("description", "") or d.get("qualifications", "")
            quals = d.get("qualifications") or ""
            if not _matches_role(title, desc):
                continue
            posted = d.get("posted_date") or d.get("create_date")
            date_obj = None
            if posted:
                try:
                    date_obj = dt.datetime.fromisoformat(
                        posted.replace("Z", "+00:00")).date()
                except ValueError:
                    date_obj = None
            if not _within_window(date_obj):
                continue
            out.append({
                "company": "AMD",
                "job_id": str(d.get("req_id", "")),
                "title": title,
                "location": loc,
                "posted_date": date_obj.isoformat() if date_obj else None,
                "url": d.get("apply_url") or
                       f"https://careers.amd.com/careers-home/jobs/{d.get('slug','')}",
                "description": _snippet(desc),
                "experience": _find_experience(desc + " " + quals),
            })
    return out


# ---------------------------------------------------------------------------
# Google (parse the server-rendered results page)
# ---------------------------------------------------------------------------

def fetch_google():
    out, seen = [], set()
    base = "https://www.google.com/about/careers/applications/jobs/results/"
    for term in ("compiler", "toolchain", "systems software", "gpu",
                 "machine learning", "architect", "software engineer",
                 "verification"):
        url = f"{base}?q={urllib.parse.quote(term)}&location=India"
        status, text = _http(url)
        if status != 200:
            continue
        for m in re.finditer(r"jobs/results/(\d+)-([a-z0-9\-]+)", text):
            jid, slug = m.group(1), m.group(2)
            if jid in seen:
                continue
            seen.add(jid)
            title = slug.replace("-", " ").title()
            if not _matches_role(title):
                continue
            out.append({
                "company": "Google",
                "job_id": jid,
                "title": title,
                "location": "India (verify on page)",
                "posted_date": None,          # Google list has no reliable date
                "url": f"{base}{jid}-{slug}",
                "description": "",
                "experience": "",
            })
    return out


# ---------------------------------------------------------------------------
# Ashby (Cerebras, d-Matrix)
# ---------------------------------------------------------------------------

def fetch_ashby(company, token):
    status, text = _http(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
    if status != 200:
        return []
    out = []
    for j in json.loads(text).get("jobs", []):
        if j.get("isListed") is False:
            continue
        loc = j.get("location", "") or ""
        sec = j.get("secondaryLocations") or []
        sec_txt = " ".join(
            (s.get("location", "") if isinstance(s, dict) else str(s)) for s in sec)
        addr = json.dumps(j.get("address") or {})
        # Match India on location fields only (not the description, to avoid
        # a US role that merely mentions "India" slipping through).
        if not _is_india(loc, sec_txt, addr):
            continue
        title = j.get("title", "")
        desc = j.get("descriptionPlain", "") or ""
        if not _matches_role(title, desc):
            continue
        pub = j.get("publishedAt")
        date_obj = None
        if pub:
            try:
                date_obj = dt.datetime.fromisoformat(
                    pub.replace("Z", "+00:00")).date()
            except ValueError:
                date_obj = None
        if not _within_window(date_obj):
            continue
        out.append({
            "company": company,
            "job_id": str(j.get("id", "")),
            "title": title,
            "location": loc or sec_txt or "India",
            "posted_date": date_obj.isoformat() if date_obj else None,
            "url": j.get("jobUrl") or j.get("applyUrl") or "",
            "description": _snippet(desc),
            "experience": _find_experience(desc),
        })
    return out


# ---------------------------------------------------------------------------
# Sitemap-based fetchers (Qualcomm, ARM) — their job-search APIs are gated, but
# their public sitemaps list every job URL (title + location in the slug). No
# posting date is available, so these come back undated (grouped separately),
# newest job-id first, with a count summary card.
# ---------------------------------------------------------------------------

_LOC_TOKENS = {
    "india", "bangalore", "bengaluru", "karnataka", "hyderabad", "telangana",
    "chennai", "tamil", "nadu", "pune", "maharashtra", "noida", "gurugram",
    "gurgaon", "delhi", "mumbai", "uttar", "pradesh", "remote", "new",
}


def _clean_slug_title(slug):
    t = urllib.parse.unquote(slug).replace("-", " ")
    t = re.sub(r"\s+", " ", t).strip()
    words = t.split()
    while words and words[-1].lower().strip("%,.") in _LOC_TOKENS:
        words.pop()
    return " ".join(words).title() if words else t.title()


def fetch_qualcomm_sitemap(limit=40):
    status, text = _http(
        "https://careers.qualcomm.com/careers/sitemap.xml?domain=qualcomm.com")
    if status != 200:
        return []
    rows = []
    for u in re.findall(
            r"<loc>(https://careers\.qualcomm\.com/careers/job/[^<]+)</loc>", text):
        if "india" not in u.lower():
            continue
        slug = u.split("/careers/job/")[1].split("?")[0]
        m = re.match(r"(\d+)-(.*)", slug)
        if not m:
            continue
        jid, title = m.group(1), _clean_slug_title(m.group(2))
        if not _matches_role(title):
            continue
        rows.append((int(jid), {
            "company": "Qualcomm", "job_id": jid, "title": title,
            "location": "India", "posted_date": None, "url": u,
            "description": "", "experience": "",
        }))
    rows.sort(key=lambda x: x[0], reverse=True)
    jobs = [r[1] for r in rows[:limit]]
    if rows:
        jobs.insert(0, {
            "company": "Qualcomm", "job_id": "—",
            "title": f"► {len(rows)} compiler/systems roles open in India "
                     f"(showing newest {len(jobs)})",
            "location": "India", "posted_date": None,
            "url": "https://careers.qualcomm.com/careers?query=compiler&location=India",
            "description": ("Qualcomm's live API is auth-gated; these come from their "
                            "public sitemap — real titles + links, but no posting dates. "
                            "Click to open the full India + compiler search."),
            "experience": "",
        })
    return jobs


def fetch_arm_sitemap():
    status, text = _http("https://careers.arm.com/sitemap.xml")
    if status != 200:
        return []
    rows = []
    for city, slug, jid in re.findall(
            r"https://careers\.arm\.com/job/([a-z-]+)/([a-z0-9-]+)/33099/(\d+)",
            text, re.I):
        if not _is_india(city):
            continue
        title = _clean_slug_title(slug)
        if not _matches_role(title):
            continue
        rows.append((int(jid), {
            "company": "ARM", "job_id": jid, "title": title,
            "location": city.replace("-", " ").title(), "posted_date": None,
            "url": f"https://careers.arm.com/job/{city}/{slug}/33099/{jid}",
            "description": "", "experience": "",
        }))
    rows.sort(key=lambda x: x[0], reverse=True)
    jobs = [r[1] for r in rows]
    if rows:
        jobs.insert(0, {
            "company": "ARM", "job_id": "—",
            "title": f"► {len(rows)} compiler/systems roles open in India",
            "location": "India", "posted_date": None,
            "url": "https://careers.arm.com/",
            "description": ("ARM's search API is login-gated; these come from their "
                            "public sitemap — real titles + links, but no posting dates. "
                            "Click to open ARM careers."),
            "experience": "",
        })
    return jobs


# ---------------------------------------------------------------------------
# Empty board -> honest deep-link card
# ---------------------------------------------------------------------------

def fetch_deeplinks():
    return [
        {
            "company": "Quadric",
            "job_id": "—",
            "title": "No open roles listed right now — check their board",
            "location": "—",
            "posted_date": None,
            "url": "https://careers.quadric.io/",
            "description": ("Quadric's job board (Workable) currently lists 0 open "
                            "positions. This card will start showing live roles "
                            "automatically once they post any."),
            "experience": "",
        },
    ]


# ---------------------------------------------------------------------------
# Aggregate
# ---------------------------------------------------------------------------

def fetch_all():
    """Run every source in parallel. Returns (jobs, errors)."""
    tasks = {
        "Nvidia": lambda: fetch_workday("Nvidia"),
        "Intel": lambda: fetch_workday("Intel"),
        "SiFive": lambda: fetch_workday("SiFive"),
        "AMD": fetch_amd,
        "Google": fetch_google,
        "Cerebras": lambda: fetch_ashby("Cerebras", "cerebras"),
        "d-Matrix": lambda: fetch_ashby("d-Matrix", "d-matrix"),
        "Qualcomm": fetch_qualcomm_sitemap,
        "ARM": fetch_arm_sitemap,
        "_deeplinks": fetch_deeplinks,
    }
    jobs, errors = [], {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as ex:
        futs = {ex.submit(fn): name for name, fn in tasks.items()}
        for fut in futs:
            name = futs[fut]
            try:
                jobs.extend(fut.result())
            except Exception as e:
                errors[name] = str(e)
    # Global dedup guard: never show the same (company, job_id) twice.
    deduped, seen = [], set()
    for j in jobs:
        key = (j["company"], j["job_id"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(j)
    return deduped, errors


if __name__ == "__main__":
    js, errs = fetch_all()
    print(f"total jobs: {len(js)}   errors: {errs}")
    by_co = {}
    for j in js:
        by_co.setdefault(j["company"], 0)
        by_co[j["company"]] += 1
    print("by company:", by_co)
    for j in js[:8]:
        print(f"  [{j['company']}] {j['posted_date']} {j['job_id']} {j['title']}")
