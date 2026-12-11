"""LinkedIn's public (logged-out) job endpoints.

These only answer from a residential connection such as your Mac; cloud IPs
get blocked. LinkedIn rate-limits per connection like a token bucket: faster
than roughly one request per 6 s and every other request gets HTTP 429, while
a retry a few seconds later goes through (seen the same from a real browser).
So the client paces itself adaptively:
  - keeps LinkedIn's session cookies like a browser would,
  - on 429: slows its pace by 1.5x (up to 40 s) and retries after that pace,
  - on success: speeds back up by 10% toward the configured delay,
  - gives up on LinkedIn only after three requests each failed 6 retries.
"""

from __future__ import annotations

import http.cookiejar
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from .net import UA, Throttle, _decode
from .text import html_to_text, strip_tags

SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{id}"
WARMUP = "https://www.linkedin.com/jobs/search?keywords=photonics&location=Switzerland"
HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip, deflate",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


class LinkedIn:
    def __init__(self, delay: float = 8.0, retries: int = 6, max_delay: float = 40.0):
        self.base = delay
        self.max_delay = max_delay
        self.retries = retries
        self.throttle = Throttle(delay)
        self.requests = 0
        self.throttled = 0
        self.failures = 0
        self.gave_up = False
        self._strikes = 0
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self._warm = False

    def _slower(self):
        self.throttle.seconds = min(self.throttle.seconds * 1.5, self.max_delay)

    def _faster(self):
        self.throttle.seconds = max(self.base, self.throttle.seconds * 0.9)

    def _raw(self, url: str) -> tuple[int, str]:
        self.throttle.wait()
        self.requests += 1
        try:
            with self.opener.open(urllib.request.Request(url, headers=HEADERS), timeout=30) as r:
                return r.status, _decode(r.read(), r.headers.get("Content-Encoding"))
        except urllib.error.HTTPError as e:
            return e.code, ""
        except Exception:
            return 0, ""

    def _get(self, url: str):
        if self.gave_up:
            return None
        if not self._warm:
            self._warm = True
            self._raw(WARMUP)  # picks up session cookies
        for attempt in range(self.retries + 1):
            status, text = self._raw(url)  # _raw waits for the current pace first
            if status in (200, 404, 410):
                self._strikes = 0
                self._faster()
                return status, text
            if status not in (429, 999, 0, 500, 502, 503, 504):
                self.failures += 1
                return None
            self.throttled += 1
            self._slower()
            if attempt >= 2:
                log(f"  .. LinkedIn refused {attempt + 1}x in a row; pace now {self.throttle.seconds:.0f}s")
        self.failures += 1
        self._strikes += 1
        time.sleep(60 + random.uniform(0, 30))  # let the bucket refill before moving on
        if self._strikes >= 3:
            log("  !! LinkedIn keeps refusing; skipping the rest of the LinkedIn work")
            self.gave_up = True
        return None

    def search(self, keywords: str, location: str, seconds: int, pages: int = 4) -> tuple[list[dict], bool]:
        """Return (cards, ok). ok is False when a page could not be fetched."""
        cards: list[dict] = []
        for page in range(pages):
            q = urllib.parse.urlencode({
                "keywords": keywords, "location": location,
                "f_TPR": f"r{seconds}", "start": page * 10,
            })
            got = self._get(f"{SEARCH}?{q}")
            if got is None:
                return cards, False
            status, text = got
            found = parse_search(text) if status == 200 else []
            cards.extend(found)
            if len(found) < 10:
                break
        return cards, True

    def detail(self, job_id: str) -> dict | None:
        """Full posting. Returns {'gone': True} when LinkedIn has removed it."""
        got = self._get(DETAIL.format(id=job_id))
        if got is None:
            return None
        status, text = got
        if status in (404, 410):
            return {"gone": True, "closed": True}
        return parse_detail(text)


def _first(pattern: str, s: str, flags=re.S) -> str:
    m = re.search(pattern, s, flags)
    return strip_tags(m.group(1)) if m else ""


def parse_search(page: str) -> list[dict]:
    out = []
    for block in re.split(r"<li>", page)[1:]:
        m = re.search(r"urn:li:jobPosting:(\d+)", block)
        if not m:
            continue
        jid = m.group(1)
        out.append({
            "li_id": jid,
            "title": _first(r'class="base-search-card__title"[^>]*>(.*?)</h3>', block),
            "company": _first(r'class="base-search-card__subtitle"[^>]*>(.*?)</h4>', block),
            "location": _first(r'class="job-search-card__location"[^>]*>(.*?)</span>', block),
            "posted": (re.search(r'<time[^>]*datetime="([\d-]+)"', block) or [None, ""])[1],
            "url": f"https://www.linkedin.com/jobs/view/{jid}",
        })
    return out


def applicants_label(caption: str) -> str:
    c = caption.lower()
    if not c:
        return ""
    if "first 25" in c:
        return "<25"
    m = re.search(r"over\s+([\d,]+)", c)
    if m:
        return m.group(1).replace(",", "") + "+"
    m = re.search(r"([\d,]+)\s+applicant", c)
    if m:
        return m.group(1).replace(",", "")
    return caption.strip()


def parse_detail(page: str) -> dict:
    criteria = dict(
        (strip_tags(k), strip_tags(v))
        for k, v in re.findall(
            r'description__job-criteria-subheader">(.*?)</h3>\s*<span[^>]*>(.*?)</span>', page, re.S
        )
    )
    desc_m = re.search(r'class="show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>', page, re.S)
    caption = _first(r'num-applicants__caption[^>]*>(.*?)</', page)
    return {
        "gone": False,
        "closed": bool(re.search(r"closed-job__flavor--closed|No longer accepting applications", page)),
        "applicants": applicants_label(caption),
        "title": _first(r'class="top-card-layout__title[^"]*"[^>]*>(.*?)</h2>', page),
        "company": _first(r'class="topcard__org-name-link[^"]*"[^>]*>(.*?)</a>', page),
        "location": _first(r'class="topcard__flavor topcard__flavor--bullet"[^>]*>(.*?)</span>', page),
        "posted_ago": _first(r'class="posted-time-ago__text[^"]*"[^>]*>(.*?)</span>', page),
        "seniority": criteria.get("Seniority level", ""),
        "employment_type": criteria.get("Employment type", ""),
        "description": html_to_text(desc_m.group(1)) if desc_m else "",
    }
