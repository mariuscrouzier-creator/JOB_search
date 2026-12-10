"""Find which job system (ATS) a company uses.

1. Look for ATS links/embeds on the company's careers page or homepage.
2. Otherwise guess slugs from the name and try the public APIs.
Prints a ready-to-paste companies.toml entry.
"""

from __future__ import annotations

import re
import urllib.parse

from . import ats
from .net import request
from .text import ascii_fold

MARKERS = [
    ("workable", r"apply\.workable\.com/(?:api/v\d/widget/accounts/)?([\w-]+)"),
    ("workable", r"([\w-]+)\.workable\.com"),
    ("personio", r"([\w-]+)\.jobs\.personio\.(de|com)"),
    ("greenhouse", r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([\w-]+)"),
    ("lever", r"jobs\.(eu\.)?lever\.co/([\w-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([\w.-]+)"),
    ("smartrecruiters", r"(?:careers|jobs)\.smartrecruiters\.com/([\w-]+)"),
    ("recruitee", r"([\w-]+)\.recruitee\.com"),
    ("hibob", r"([\w-]+)\.careers\.hibob\.com"),
    ("workday", r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)"),
    ("teamtailor", r"([\w-]+)\.teamtailor\.com"),
    ("bamboohr", r"([\w-]+)\.bamboohr\.com"),  # has an adapter
    ("join", r"join\.com/companies/([\w-]+)"),
    ("sesame", r"app\.sesametime\.com/jobs/([\w-]+)"),
]
_SKIP_SLUGS = {"www", "api", "jobs", "careers", "apply", "boards", "embed", "static", "assets", "cdn", "j"}


def slug_guesses(name: str) -> list[str]:
    base = ascii_fold(name).lower()
    base = re.sub(r"\b(gmbh|ag|sa|sas|ltd|limited|inc|bv|oy|ab|as)\b\.?", "", base).strip()
    words = re.findall(r"[a-z0-9]+", base)
    g = ["".join(words), "-".join(words)]
    if len(words) > 1:
        g.append(words[0])
    g += [x + "-gmbh" for x in g[:2]]
    seen, out = set(), []
    for s in g:
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _try(entry: dict) -> int | None:
    """Number of postings the feed returns, or None if it does not work."""
    try:
        jobs = ats.fetch_company(entry)
    except Exception:
        return None
    return len(jobs)


def scan_page(url: str) -> list[dict]:
    r = request(url, retries=0, timeout=10, quiet=True)
    if not r.ok:
        return []
    found = []
    text = r.text + " " + r.url
    for kind, pat in MARKERS:
        for m in re.finditer(pat, text):
            if kind == "personio":
                found.append({"ats": "personio", "slug": m.group(1), "domain": m.group(2)})
            elif kind == "lever":
                found.append({"ats": "lever", "slug": m.group(2), "eu": bool(m.group(1))})
            elif kind == "workday":
                found.append({"ats": "workday", "slug": m.group(1), "host": f"{m.group(1)}.{m.group(2)}.myworkdayjobs.com", "site": m.group(3)})
            else:
                s = m.group(1)
                if s.lower() not in _SKIP_SLUGS:
                    found.append({"ats": kind, "slug": s})
    uniq, seen = [], set()
    for f in found:
        k = (f["ats"], f["slug"].lower())
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


def detect(name: str, urls: list[str] | None = None) -> dict | None:
    # Probing: fail fast and never wait on retries. Detection runs as its own
    # command, so changing the shared setting here does not slow a scan.
    ats.FAST.update(retries=0, timeout=10)
    urls = list(urls or [])
    # Try common careers sub-pages of a homepage too.
    for u in list(urls):
        p = urllib.parse.urlparse(u)
        if p.path in ("", "/"):
            for sub in ("careers", "jobs"):
                urls.append(f"{p.scheme}://{p.netloc}/{sub}")
    for u in urls:
        for cand in scan_page(u):
            if cand["ats"] in ats.ADAPTERS:
                entry = {"name": name, **cand}
                if cand["ats"] == "workday":
                    entry["search"] = ["photonic", "optical", "optics"]
                n = _try(entry)
                if n is not None:
                    entry["_postings"] = n
                    entry["_found_on"] = u
                    return entry
            else:
                # Known ATS without an adapter: watch the page itself.
                return {"name": name, "ats": "html", "url": u, "_note": f"uses {cand['ats']} ({cand['slug']}), no adapter"}
    # Guessing a slug from the name easily lands on another company with the
    # same word ("bright", "applied"), so a guess only counts when its postings
    # mention photonics/optics or the company's own name.
    first = re.findall(r"[a-z0-9]+", ascii_fold(name).lower())[:1]
    plausible = re.compile(r"photon|optic|laser|waveguide" + (r"|\b" + re.escape(first[0]) + r"\b" if first else ""), re.I)
    for slug in slug_guesses(name):
        for kind in ("workable", "greenhouse", "lever", "ashby", "personio", "recruitee", "hibob", "bamboohr"):
            entry = {"name": name, "ats": kind, "slug": slug}
            try:
                jobs = ats.fetch_company(entry)
            except Exception:
                continue
            text = " ".join(j.get("title", "") + " " + j.get("description", "")[:3000] for j in jobs)
            if jobs and len(plausible.findall(text)) >= 2:
                entry["_postings"] = len(jobs)
                entry["_found_on"] = "slug guess (check the postings are this company's)"
                return entry
    for u in urls[:1]:
        r = request(u, retries=0, timeout=10, quiet=True)
        if r.ok:
            return {"name": name, "ats": "html", "url": u, "_note": "no ATS found; watching the page text"}
    return None


def to_toml(e: dict, region: str = "") -> str:
    lines = ["[[company]]", f'name = "{e["name"]}"']
    if region:
        lines.append(f'region = "{region}"')
    for k in ("ats", "slug", "domain", "host", "site", "url"):
        if e.get(k):
            lines.append(f'{k} = "{e[k]}"')
    if e.get("eu"):
        lines.append("eu = true")
    if e.get("search"):
        lines.append("search = [" + ", ".join(f'"{s}"' for s in e["search"]) + "]")
    note = e.get("_note") or (f"{e.get('_postings')} postings, found via {e.get('_found_on')}" if "_postings" in e else "")
    if note:
        lines.append(f"# {note}")
    return "\n".join(lines)
