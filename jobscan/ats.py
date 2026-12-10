"""Adapters for companies' own job systems (ATS).

Each adapter returns a list of postings:
    {ext_id, title, location, country, url, posted, description}
or raises FeedError when the feed cannot be read (so a dead feed is never
mistaken for "all roles closed").
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from .net import request
from .text import html_to_text, strip_tags


class FeedError(Exception):
    pass


FAST = {"retries": 1, "backoff": 5, "timeout": 30}


def _get_json(url, **kw):
    r = request(url, **{**FAST, **kw})
    if not r.ok:
        raise FeedError(f"HTTP {r.status} from {url}")
    try:
        return r.json()
    except json.JSONDecodeError as e:
        raise FeedError(f"not JSON from {url}: {e}")


def _date(v) -> str:
    if v in (None, ""):
        return ""
    if isinstance(v, (int, float)):  # epoch ms
        return datetime.fromtimestamp(v / 1000, tz=timezone.utc).date().isoformat()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(v))
    return m.group(1) if m else ""


def workable(slug: str, **_):
    """Workable's v3 board API (paged), falling back to the older widget API."""
    out, token = [], None
    try:
        for _page in range(20):
            body = {"query": "", "location": [], "department": [], "worktype": [], "remote": []}
            if token:
                body["token"] = token
            r = request(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", data=body, **FAST)
            if not r.ok:
                raise FeedError(f"HTTP {r.status} from Workable v3")
            d = r.json()
            for j in d.get("results", []):
                loc = j.get("location") or {}
                out.append({
                    "ext_id": j.get("shortcode"),
                    "title": j.get("title", ""),
                    "location": ", ".join(x for x in [loc.get("city"), loc.get("country")] if x),
                    "country": loc.get("countryCode") or loc.get("country") or "",
                    "url": f"https://apply.workable.com/{slug}/j/{j.get('shortcode')}",
                    "posted": _date(j.get("published")),
                    "description": "",
                })
            token = d.get("nextPage")
            if not token:
                return out
        return out
    except (FeedError, ValueError):
        pass
    d = _get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
    out = []
    for j in d.get("jobs", []):
        locs = j.get("locations") or [{}]
        out.append({
            "ext_id": j.get("shortcode"),
            "title": j.get("title", ""),
            "location": ", ".join(x for x in [j.get("city"), j.get("country")] if x),
            "country": (locs[0] or {}).get("countryCode") or j.get("country") or "",
            "url": f"https://apply.workable.com/{slug}/j/{j.get('shortcode')}",
            "posted": _date(j.get("published_on") or j.get("created_at")),
            "description": html_to_text(j.get("description", "")),
        })
    return out


def personio(slug: str, domain: str = "", **_):
    tlds = [domain] if domain else ["de", "com"]
    last = None
    for tld in tlds:
        r = request(f"https://{slug}.jobs.personio.{tld}/xml?language=en", **FAST)
        if r.ok and "<workzag-jobs" in r.text:
            root = ET.fromstring(r.text.encode())
            out = []
            for p in root.findall("position"):
                desc = " ".join(
                    (jd.findtext("name") or "") + "\n" + (jd.findtext("value") or "")
                    for jd in p.findall("jobDescriptions/jobDescription")
                )
                pid = p.findtext("id")
                out.append({
                    "ext_id": pid,
                    "title": p.findtext("name") or "",
                    "location": p.findtext("office") or "",
                    "country": "",
                    "url": f"https://{slug}.jobs.personio.{tld}/job/{pid}",
                    "posted": _date(p.findtext("createdAt")),
                    "description": html_to_text(desc),
                })
            return out
        last = r.status
    raise FeedError(f"Personio feed for {slug} not found (HTTP {last})")


def greenhouse(slug: str, **_):
    d = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    return [{
        "ext_id": str(j.get("id")),
        "title": j.get("title", ""),
        "location": (j.get("location") or {}).get("name", ""),
        "country": "",
        "url": j.get("absolute_url", ""),
        "posted": _date(j.get("first_published") or j.get("updated_at")),
        "description": html_to_text(j.get("content", "")),
    } for j in d.get("jobs", [])]


def lever(slug: str, eu: bool = False, **_):
    host = "api.eu.lever.co" if eu else "api.lever.co"
    d = _get_json(f"https://{host}/v0/postings/{slug}?mode=json")
    if not isinstance(d, list):
        raise FeedError(f"Lever feed for {slug}: unexpected answer")
    out = []
    for j in d:
        cats = j.get("categories") or {}
        lists = "\n".join(strip_tags(x.get("content", "")) for x in j.get("lists", []))
        out.append({
            "ext_id": j.get("id"),
            "title": j.get("text", ""),
            "location": cats.get("location", "") or ", ".join(cats.get("allLocations") or []),
            "country": j.get("country", ""),
            "url": j.get("hostedUrl", ""),
            "posted": _date(j.get("createdAt")),
            "description": (j.get("descriptionPlain") or "") + "\n" + lists,
        })
    return out


def ashby(slug: str, **_):
    d = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    out = []
    for j in d.get("jobs", []):
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        out.append({
            "ext_id": j.get("id"),
            "title": j.get("title", ""),
            "location": j.get("location", ""),
            "country": addr.get("addressCountry", ""),
            "url": j.get("jobUrl", ""),
            "posted": _date(j.get("publishedAt")),
            "description": (j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", ""))) + (f"\nCompensation: {comp}" if comp else ""),
        })
    return out


def smartrecruiters(slug: str, **_):
    out, offset = [], 0
    while True:
        d = _get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}")
        for j in d.get("content", []):
            loc = j.get("location") or {}
            out.append({
                "ext_id": j.get("id"),
                "title": j.get("name", ""),
                "location": ", ".join(x for x in [loc.get("city"), loc.get("country")] if x),
                "country": (loc.get("country") or "").upper(),
                "url": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}",
                "posted": _date(j.get("releasedDate")),
                "description": "",
            })
        offset += 100
        if offset >= d.get("totalFound", 0) or offset > 1000:
            break
    if not out and d.get("totalFound", 0) == 0:
        # An unknown company also answers 200 with zero postings.
        pass
    return out


def recruitee(slug: str, **_):
    d = _get_json(f"https://{slug}.recruitee.com/api/offers/")
    return [{
        "ext_id": str(j.get("id")),
        "title": j.get("title", ""),
        "location": j.get("location", ""),
        "country": j.get("country_code", "") or j.get("country", ""),
        "url": j.get("careers_url", ""),
        "posted": _date(j.get("published_at") or j.get("created_at")),
        "description": html_to_text((j.get("description") or "") + (j.get("requirements") or "")),
    } for j in d.get("offers", [])]


def hibob(slug: str, **_):
    d = _get_json(f"https://{slug}.careers.hibob.com/api/job-ad", headers={"companyidentifier": slug})
    return [{
        "ext_id": j.get("id"),
        "title": j.get("title", ""),
        "location": ", ".join(x for x in [j.get("site"), j.get("country")] if x),
        "country": j.get("country", ""),
        "url": f"https://{slug}.careers.hibob.com/jobs/{j.get('id')}",
        "posted": _date(j.get("publishedAt") or j.get("createdAt")),
        "description": html_to_text(j.get("description", "")),
    } for j in d.get("jobAdDetails", [])]


def bamboohr(slug: str, **_):
    d = _get_json(f"https://{slug}.bamboohr.com/careers/list")
    out = []
    for j in d.get("result", []):
        loc = j.get("location") or {}
        country = (j.get("atsLocation") or {}).get("country") or ""
        out.append({
            "ext_id": str(j.get("id")),
            "title": j.get("jobOpeningName", ""),
            "location": ", ".join(x for x in [loc.get("city"), loc.get("state"), country] if x),
            "country": country,
            "url": f"https://{slug}.bamboohr.com/careers/{j.get('id')}",
            "posted": "",
            "description": "",
        })
    return out


def workday(slug: str, host: str = "", site: str = "", search: list[str] | None = None, **_):
    """Workday boards are big; only postings matching `search` are pulled."""
    if not (host and site):
        raise FeedError("workday needs host and site")
    out, seen = [], set()
    for term in search or ["photonic"]:
        offset = 0
        while offset < 200:
            r = request(f"https://{host}/wday/cxs/{slug}/{site}/jobs", **FAST,
                        data={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": term})
            if not r.ok:
                raise FeedError(f"HTTP {r.status} from Workday {host}")
            d = r.json()
            posts = d.get("jobPostings", [])
            for j in posts:
                path = j.get("externalPath", "")
                if path in seen:
                    continue
                seen.add(path)
                out.append({
                    "ext_id": path.rsplit("_", 1)[-1] or path,
                    "title": j.get("title", ""),
                    "location": j.get("locationsText", ""),
                    "country": "",
                    "url": f"https://{host}/en-US/{site}{path}",
                    "posted": "",
                    "description": "",
                })
            offset += 20
            if len(posts) < 20:
                break
    return out


def html_page(slug: str = "", url: str = "", **_):
    """Plain careers page: every line of visible text is a possible title.

    Returned lines are filtered by the caller with the title terms. The page
    hash lets the run notice that the page changed even when no line matches.
    """
    if not url:
        raise FeedError("html source needs url")
    r = request(url, **FAST)
    if not r.ok:
        raise FeedError(f"HTTP {r.status} from {url}")
    text = html_to_text(r.text)
    if len(text) < 200:
        raise FeedError(f"{url} has almost no text (probably built by JavaScript)")
    lines = [l.strip(" -•\t") for l in text.splitlines()]
    out = []
    for l in lines:
        if 8 <= len(l) <= 120:
            out.append({
                "ext_id": hashlib.sha1(l.lower().encode()).hexdigest()[:12],
                "title": l, "location": "", "country": "", "url": url, "posted": "",
                "description": "",
            })
    out.append({"_page_hash": hashlib.sha1(text.encode()).hexdigest()[:16], "_text": text})
    return out


ADAPTERS = {
    "workable": workable,
    "personio": personio,
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "recruitee": recruitee,
    "hibob": hibob,
    "bamboohr": bamboohr,
    "workday": workday,
    "html": html_page,
}


def fetch_company(c: dict) -> list[dict]:
    kind = c.get("ats", "")
    if kind not in ADAPTERS:
        raise FeedError(f"no adapter for '{kind}'")
    opts = {k: v for k, v in c.items() if k not in ("name", "ats", "region")}
    return ADAPTERS[kind](**opts)
