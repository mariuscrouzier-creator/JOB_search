"""Market snapshot per run, and the plain-text summary of a run."""

from __future__ import annotations

from collections import Counter

from . import store
from .text import norm_company


def _open(roles):
    return [r for r in roles.values() if r.get("status") != "closed"]


def snapshot() -> dict:
    roles = store.load_roles()
    state = store.load_state()
    rep = store.runs_since(store.last_published())
    day = state.get("last_run") or store.today()
    open_roles = _open(roles)
    shortlist = [r for r in open_roles if r.get("tier") in store.TIERS]
    # Hiring volume: every photonics-titled posting the last fetch saw, of any
    # kind (a company hiring testers is still a company growing). Falls back to
    # the known open roles when the run did not record it.
    last = store.load_json(store.RUNS / day / "run.json", {}) or {}
    if last.get("hiring_seen"):
        by_company = Counter(last["hiring_seen"])
    else:
        by_company = Counter(r["company"] for r in open_roles if r.get("tier") is not None
                             and not r["company"].lower().startswith(("ic resources", "langham", "microtech", "abgi")))
    salaries = []
    for r in roles.values():
        s = (r.get("facts") or {}).get("salary")
        if s and s.get("text"):
            salaries.append({"id": r["id"], "company": r["company"], "title": r["title"], "region": r.get("region"),
                             "tier": r.get("tier"), "status": r.get("status"), **s})
    snap = {
        "date": day,
        "linkedin_checked": bool(state.get("last_run_linkedin")),
        "open_shortlist": len(shortlist),
        "open_photonics_roles": len([r for r in open_roles if r.get("tier") is not None]),
        "by_region": dict(Counter(r.get("region") for r in shortlist)),
        "by_tier": dict(Counter(r["tier"] for r in shortlist)),
        "new": len(rep.get("new", [])),
        "closed": len(rep.get("closed", [])),
        "hiring_by_company": dict(by_company.most_common(15)),
        "salaries": salaries,
    }
    market = [m for m in store.load_market() if m.get("date") != day]
    market.append(snap)
    store.save_market(market)
    return snap


def summary() -> str:
    roles = store.load_roles()
    state = store.load_state()
    since = store.last_published()
    rep = store.runs_since(since)
    L = [f"Since the page was last published ({since or 'never'}): runs {', '.join(rep['runs']) or 'none'}"]
    li = rep.get("linkedin", {})
    if li:
        L.append(f"LinkedIn: {'OK' if li.get('healthy') else 'INCOMPLETE'} - {li.get('queries', 0)} searches over "
                 f"{li.get('window_days')} days, {len(li.get('failed_queries', []))} failed, {li.get('requests', 0)} requests")
    else:
        L.append("LinkedIn: not searched this run")
    if rep.get("feed_errors"):
        L.append("Company feeds that failed: " + ", ".join(f"{k} ({v[:60]})" for k, v in rep["feed_errors"].items()))

    def line(rid):
        r = roles.get(rid, {})
        apps = (r.get("applicants") or [[None, ""]])[-1][1]
        return f"  - [{r.get('tier') or 'unrated'}] {r.get('company')}: {r.get('title')} ({r.get('region')})" + (f", {apps} applicants" if apps else "") + f"  <{rid}>"

    shown_new = [i for i in rep.get("new", []) if roles.get(i, {}).get("tier") not in ("reject",)]
    rejected = [i for i in rep.get("new", []) if roles.get(i, {}).get("tier") == "reject"]
    L.append(f"New roles: {len(shown_new)} kept, {len(rejected)} rejected")
    L += [line(i) for i in shown_new]
    for key, label in (("closed", "Closed"), ("reopened", "Reopened"), ("relisted", "Relisted with a new link")):
        if rep.get(key):
            L.append(f"{label}: {len(rep[key])}")
            L += [line(i) for i in rep[key]]
    if rep.get("flags"):
        L.append("Flags:")
        for f in rep["flags"]:
            r = roles.get(f["id"], {})
            L.append(f"  - {r.get('company')}: {r.get('title')} -> {', '.join(f['flags'])}  <{f['id']}>")
    # applicant jumps on listed roles
    jumps = []
    for r in roles.values():
        h = r.get("applicants") or []
        if r.get("tier") in store.TIERS and len(h) >= 2 and h[-1][0] > since and h[-1][1] != h[-2][1]:
            jumps.append(f"  - {r['company']}: {r['title']}: {h[-2][1]} -> {h[-1][1]}")
    if jumps:
        L.append("Applicant counts that moved:")
        L += jumps
    if rep.get("discovered"):
        L.append("Companies not on the watchlist with photonics postings:")
        for co, titles in sorted(rep["discovered"].items()):
            L.append(f"  - {co}: {'; '.join(titles[:3])}")
    pend = [r for r in roles.values() if r.get("tier") is None and r.get("status") != "closed"]
    ver = [r for r in roles.values() if r.get("status") == "verify"]
    if pend:
        L.append(f"Still unrated: {len(pend)}")
    if ver:
        L.append(f"Waiting for verification: {len(ver)}")
    return "\n".join(L)
