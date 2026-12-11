"""python3 -m jobscan <command>

  fetch        collect postings, match, re-check (the long step)
  pending      list the roles waiting for Claude (also data/runs/<date>/to_rate.json)
  show ID...   print stored postings, to read before rating
  rate FILE    apply Claude's ratings (JSON list) to roles.json
  set-status   ID open|closed [--note TEXT]   result of a manual verification
  merge KEEP DUP [--title]   the same role found twice: keep one record
  user-status FILE   apply Applied / Interviewing / Not interested from the page
  stats        add this run to data/market.json
  summary      print what changed in this run
  page         build site/index.html
  notify       macOS notification for new Strong fits since the last alert
  published    record that the page was published (sets what counts as "new")
  detect NAME --url URL [--region XX] [--add]   find a company's job feed
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from . import CONFIG, store


def cmd_fetch(a):
    from .fetch import run
    report = run(no_linkedin=a.no_linkedin, no_ats=a.no_ats, days=a.days, regions=a.regions,
                 recheck=not a.no_recheck)
    li = report.get("linkedin", {})
    print(json.dumps({
        "new_roles": len(report["new"]), "closed": len(report["closed"]), "reopened": len(report["reopened"]),
        "relisted": len(report["relisted"]), "flagged": len(report["flags"]),
        "linkedin_healthy": li.get("healthy"), "linkedin_requests": li.get("requests"),
        "failed_queries": len(li.get("failed_queries", [])), "feed_errors": len(report["feed_errors"]),
        "discovered_companies": len(report["discovered"]),
    }, indent=1))


def cmd_pending(a):
    roles = store.load_roles()
    day = store.today()
    to_rate, verify = [], []
    for r in roles.values():
        if r.get("status") == "closed":
            continue
        if r.get("tier") is None:
            to_rate.append({
                "id": r["id"], "company": r["company"], "title": r["title"], "location": r.get("location", ""),
                "region": r.get("region"), "posted": r.get("posted", ""), "url": r.get("url"),
                "applicants": (r.get("applicants") or [[None, ""]])[-1][1], "seniority": r.get("seniority", ""),
                "source": "linkedin" if r.get("li") else (r.get("ats") or {}).get("kind", ""),
                "description": store.read_posting(r["id"])[:7000],
            })
        elif r.get("tier") in ("strong", "good") and (
                r.get("status") == "verify" or "unchecked" in r.get("flags", [])):
            verify.append({"id": r["id"], "company": r["company"], "title": r["title"], "tier": r["tier"],
                           "status": r["status"], "flags": r.get("flags", []), "url": r.get("url"),
                           "linkedin": (r.get("li") or {}).get("url"), "company_page": (r.get("ats") or {}).get("url")})
    out = store.run_dir(day) / "to_rate.json"
    store.save_json(out, {"to_rate": to_rate, "verify": verify})
    print(f"{len(to_rate)} roles to rate, {len(verify)} to verify -> {out}\n")
    print("TO RATE (id | company | title | region | source | description length)")
    for x in sorted(to_rate, key=lambda x: (x["company"].lower(), x["title"])):
        print(f"{x['id']} | {x['company']} | {x['title']} | {x['region']} | {x['source']} | {len(x['description'])}")
    if verify:
        print("\nTO VERIFY (id | company | title | tier | status | flags | links)")
        for v in verify:
            print(f"{v['id']} | {v['company']} | {v['title']} | {v['tier']} | {v['status']} | {','.join(v['flags'])} | "
                  f"{v.get('company_page') or v.get('url')} {v.get('linkedin') or ''}")


def cmd_show(a):
    roles = store.load_roles()
    for rid in a.ids:
        r = roles.get(rid)
        if not r:
            print(f"== {rid}: unknown")
            continue
        apps = (r.get("applicants") or [[None, ""]])[-1][1]
        print(f"== {rid}\n{r['company']} | {r['title']} | {r.get('location', '')} | posted {r.get('posted', '')} | "
              f"applicants {apps or '?'} | seniority {r.get('seniority', '?')}\n{r.get('url')}\n")
        print(store.read_posting(rid)[: a.chars] or "(no description stored)")
        print()


def cmd_rate(a):
    roles = store.load_roles()
    ratings = json.loads(open(a.file).read())
    if isinstance(ratings, dict):
        ratings = ratings.get("ratings", [])
    ok, bad = 0, []
    for x in ratings:
        r = roles.get(x.get("id"))
        tier = x.get("tier")
        if not r or tier not in store.TIERS + ("reject",):
            bad.append(x.get("id"))
            continue
        r["tier"] = tier
        for k in ("why", "gap", "reason"):
            if x.get(k):
                r[k] = x[k]
        if x.get("facts"):
            r.setdefault("facts", {}).update(x["facts"])
        for k in ("company", "title", "location"):  # Claude may tidy these (e.g. name a recruiter's client)
            if x.get(k):
                r[k] = x[k]
        r["rated_on"] = store.today()
        ok += 1
    store.save_roles(roles)
    print(f"rated {ok}" + (f"; unknown id or tier: {bad}" if bad else ""))


def cmd_set_status(a):
    roles = store.load_roles()
    r = roles.get(a.id)
    if not r:
        sys.exit(f"no role {a.id}")
    before = r.get("status")
    r["status"] = a.status
    r["flags"] = [f for f in r.get("flags", []) if f not in ("unchecked", "linkedin_closed_unverified")]
    if a.note:
        r["status_note"] = a.note
    if a.url:
        r["url"] = a.url
    if a.status == "closed" and before != "closed":
        r["closed_on"] = store.today()
        rep_path = store.RUNS / (store.load_state().get("last_run") or store.today()) / "run.json"
        rep = store.load_json(rep_path, {}) or {}
        rep.setdefault("closed", []).append(a.id)
        store.save_json(rep_path, rep)
    if a.status == "open":
        r["last_seen"] = store.today()
    store.save_roles(roles)
    print(f"{a.id}: {before} -> {a.status}")


def cmd_merge(a):
    """Same role found twice (new source, new title): fold DUP into KEEP."""
    roles = store.load_roles()
    keep, dup = roles.get(a.keep), roles.get(a.dup)
    if not keep or not dup:
        sys.exit("unknown id")
    for k in ("li", "ats"):
        if dup.get(k) and not keep.get(k):
            keep[k] = dup[k]
    if a.title:
        keep["title"] = dup["title"]
    if dup.get("ats", {}).get("url") and dup["ats"].get("kind") != "html":
        keep["url"] = dup["ats"]["url"]
    keep["applicants"] = sorted(keep.get("applicants", []) + [x for x in dup.get("applicants", []) if x not in keep.get("applicants", [])])
    keep["first_seen"] = min(keep.get("first_seen", "9"), dup.get("first_seen", "9"))
    keep["last_seen"] = max(keep.get("last_seen", ""), dup.get("last_seen", ""))
    if dup.get("status") == "open":
        keep["status"] = "open"
        keep["flags"] = [f for f in keep.get("flags", []) if f not in ("unchecked", "linkedin_closed_unverified", "not_on_company_site")]
        keep.pop("closed_on", None)
    if not store.read_posting(a.keep) and store.read_posting(a.dup):
        store.save_posting(a.keep, store.read_posting(a.dup))
    del roles[a.dup]
    store.save_roles(roles)
    print(f"merged {a.dup} into {a.keep} ({keep['status']})")


def cmd_user_status(a):
    """Accepts {role_id: state} or a list of {id, data: {state}} rows."""
    from .page import doc_id
    roles = store.load_roles()
    by_doc = {doc_id(rid): rid for rid in roles}
    raw = json.loads(open(a.file).read())
    pairs = raw.items() if isinstance(raw, dict) else ((x.get("id"), x.get("data") or x) for x in raw)
    seen, unknown = set(), []
    for key, v in pairs:
        rid = by_doc.get(key, key)
        state = v.get("state") if isinstance(v, dict) else v
        at = v.get("at", "") if isinstance(v, dict) else ""
        if rid not in roles:
            unknown.append(key)
            continue
        if state in store.USER_STATES:
            roles[rid]["user"] = {"state": state, "at": at}
            seen.add(rid)
    if a.replace:
        # The page's database is the record: a mark removed there is removed here.
        for rid, r in roles.items():
            if rid not in seen:
                r.pop("user", None)
    store.save_roles(roles)
    print(f"{len(seen)} marks applied" + (f"; unknown ids: {unknown}" if unknown else ""))


def cmd_stats(a):
    from .stats import snapshot
    snap = snapshot()
    print(json.dumps({k: snap[k] for k in ("date", "open_shortlist", "by_region", "new", "closed")}, indent=1))


def cmd_summary(a):
    from .stats import summary
    print(summary())


def cmd_page(a):
    from .page import build
    print(build())


def cmd_notify(a):
    roles = store.load_roles()
    state = store.load_state()
    since = state.get("last_notified") or store.last_published()
    strong = [r for r in roles.values() if r.get("tier") == "strong" and r.get("first_seen", "") > since
              and r.get("status") != "closed"]
    if not strong:
        print("no new Strong fits")
        return
    title = f"{len(strong)} new Strong fit{'s' if len(strong) > 1 else ''}"
    body = "; ".join(f"{r['company']}: {r['title']}" for r in strong)[:200]
    script = f'display notification {json.dumps(body)} with title {json.dumps(title)} sound name "Glass"'
    subprocess.run(["osascript", "-e", script], check=False)
    state["last_notified"] = state.get("last_run") or store.today()
    store.save_state(state)
    print(f"notified: {title} - {body}")


def cmd_published(a):
    """Record that the page now shows everything up to the last run."""
    state = store.load_state()
    state["last_published"] = state.get("last_run") or store.today()
    store.save_state(state)
    print(f"last_published = {state['last_published']}")


def cmd_detect(a):
    from .detect import detect, to_toml
    e = detect(a.name, a.url or [])
    if not e:
        sys.exit(f"nothing found for {a.name}")
    block = to_toml(e, a.region or "")
    print(block)
    if a.add:
        p = CONFIG / "companies.toml"
        text = p.read_text()
        marker = "\n# ---- No readable feed"
        i = text.find(marker)
        text = (text[:i] + "\n" + block + "\n" + text[i:]) if i >= 0 else (text + "\n" + block + "\n")
        p.write_text(text)
        print("added to config/companies.toml")


def main(argv=None):
    p = argparse.ArgumentParser(prog="jobscan", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--no-linkedin", action="store_true")
    f.add_argument("--no-ats", action="store_true")
    f.add_argument("--no-recheck", action="store_true")
    f.add_argument("--days", type=int)
    f.add_argument("--regions", help="comma-separated region codes, for testing")
    f.set_defaults(fn=cmd_fetch)
    sub.add_parser("pending").set_defaults(fn=cmd_pending)
    sh = sub.add_parser("show")
    sh.add_argument("ids", nargs="+")
    sh.add_argument("--chars", type=int, default=5000)
    sh.set_defaults(fn=cmd_show)
    r = sub.add_parser("rate")
    r.add_argument("file")
    r.set_defaults(fn=cmd_rate)
    s = sub.add_parser("set-status")
    s.add_argument("id")
    s.add_argument("status", choices=["open", "closed"])
    s.add_argument("--note")
    s.add_argument("--url")
    s.set_defaults(fn=cmd_set_status)
    m = sub.add_parser("merge")
    m.add_argument("keep")
    m.add_argument("dup")
    m.add_argument("--title", action="store_true", help="take the duplicate's (newer) title")
    m.set_defaults(fn=cmd_merge)
    u = sub.add_parser("user-status")
    u.add_argument("file")
    u.add_argument("--replace", action="store_true", help="file holds every mark (clears the others)")
    u.set_defaults(fn=cmd_user_status)
    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    sub.add_parser("summary").set_defaults(fn=cmd_summary)
    sub.add_parser("page").set_defaults(fn=cmd_page)
    sub.add_parser("notify").set_defaults(fn=cmd_notify)
    sub.add_parser("published").set_defaults(fn=cmd_published)
    d = sub.add_parser("detect")
    d.add_argument("name")
    d.add_argument("--url", action="append")
    d.add_argument("--region")
    d.add_argument("--add", action="store_true")
    d.set_defaults(fn=cmd_detect)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
