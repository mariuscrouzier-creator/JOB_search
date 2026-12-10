"""Build site/index.html from roles.json, notes.json and market.json."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import SITE, store

TEMPLATE = Path(__file__).with_name("page_template.html")
FIRST_SEARCH = "2026-10-20"


def doc_id(role_id: str) -> str:
    """Role id as a database document id (allowed: letters, digits, _ - . ~ : @ +)."""
    return re.sub(r"[^A-Za-z0-9_.~:@+-]", "_", role_id)[:190]


def _link(r: dict) -> dict:
    links = {}
    a = r.get("ats") or {}
    if a.get("url") and a.get("present", True) and a.get("kind") != "html":
        links["company"] = a["url"]
    elif r.get("url") and "linkedin.com" not in r["url"]:
        links["company"] = r["url"]
    li = r.get("li") or {}
    if li.get("url"):
        links["linkedin"] = li["url"]
    if not links and r.get("url"):
        links["company"] = r["url"]
    return links


def build() -> str:
    roles = store.load_roles()
    state = store.load_state()
    notes = store.load_notes()
    market = store.load_market()
    run_date = state.get("last_run", store.today())
    since = state.get("last_published", "")
    rep = store.runs_since(since)

    shown = []
    for r in roles.values():
        if r.get("tier") not in store.TIERS or r.get("status") == "closed":
            continue
        apps = [a[1] for a in r.get("applicants", []) if a[1]]
        trend = []
        for a in apps:
            if not trend or trend[-1] != a:
                trend.append(a)
        shown.append({
            "id": r["id"], "doc": doc_id(r["id"]), "tier": r["tier"], "region": r.get("region"),
            "co": r["company"], "role": r["title"], "loc": r.get("location", ""),
            "posted": r.get("posted_note") or r.get("posted") or "", "apps": trend[-3:],
            "why": r.get("why", ""), "gap": r.get("gap", ""), "links": _link(r),
            "isNew": r.get("first_seen", "") > since, "flags": r.get("flags", []), "status": r.get("status"),
            "statusNote": r.get("status_note", ""), "salary": ((r.get("facts") or {}).get("salary") or {}).get("text", ""),
            "user": (r.get("user") or {}).get("state", ""), "firstSeen": r.get("first_seen", ""),
        })
    order = {t: i for i, t in enumerate(store.TIERS)}
    shown.sort(key=lambda x: (order[x["tier"]], not x["isNew"], x["co"].lower()))

    def brief(rid):
        r = roles.get(rid, {})
        return {"co": r.get("company", ""), "role": r.get("title", ""), "tier": r.get("tier")}

    closed = [brief(i) for i in rep.get("closed", []) if roles.get(i, {}).get("tier") in store.TIERS]
    data = {
        "meta": {
            "runDate": run_date, "since": since, "firstSearch": FIRST_SEARCH,
            "linkedinChecked": bool(state.get("last_run_linkedin")),
            "lastLinkedin": state.get("last_linkedin_run", ""),
        },
        "roles": shown,
        "changes": {
            "highlights": notes.get("highlights", []) if notes.get("highlights_date", "") > since else [],
            "newCount": sum(1 for x in shown if x["isNew"]),
            "closed": closed,
            "reopened": [brief(i) for i in rep.get("reopened", [])],
        },
        "notes": {k: notes.get(k) for k in ("read_before", "region_notes", "footer")},
        "market": market[-12:],
    }
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = TEMPLATE.read_text().replace("__DATA__", blob)
    SITE.mkdir(parents=True, exist_ok=True)
    out = SITE / "index.html"
    out.write_text(html)
    return f"{out} ({len(shown)} roles, {len(html) // 1024} KB)"
