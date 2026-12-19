"""The mechanical half of a run: collect, filter, match, re-check.

Writes roles.json (new roles arrive unrated) and data/runs/<date>/run.json.
Claude rates the unrated roles afterwards (see .claude/commands/scan.md).
"""

from __future__ import annotations

import concurrent.futures as cf
import sys
from datetime import date

from . import ats, store
from .linkedin import LinkedIn
from .text import Terms, clean_page_title, looks_like_title, norm_company, region_of, same_role


def log(*a):
    print(*a, file=sys.stderr, flush=True)


class Filters:
    def __init__(self, cfg: dict):
        f = cfg["filter"]
        self.title = Terms(f["title_terms"], prefix=True)
        self.exclude = Terms(f["exclude_title_terms"], prefix=False)
        self.generic = Terms(f["generic_title_terms"], prefix=True)
        self.non_design = Terms(f.get("non_design_title_terms", []), prefix=True)
        self.skip = Terms(f.get("skip_title_terms", []), prefix=False)
        self.design_title = Terms(f.get("design_title_terms", []), prefix=True)
        self.design = Terms(f["design_terms"], prefix=True)
        self.min_hits = f.get("min_design_hits", 2)
        self.min_hits_generic = f.get("min_design_hits_generic", 3)
        self.recruiters = [norm_company(r) for r in f.get("recruiters", [])]

    def excluded(self, title: str) -> bool:
        return self.exclude.any(title)

    def is_recruiter(self, company: str) -> bool:
        c = norm_company(company)
        return any(r and (r == c or r in c) for r in self.recruiters)


def watched(companies: list[dict], name: str) -> dict | None:
    n = norm_company(name)
    for c in companies:
        cn = norm_company(c["name"])
        if cn and n and (cn == n or n.startswith(cn + " ") or cn.startswith(n + " ")):
            return c
    return None


# ---------------------------------------------------------------- ATS feeds

def read_feeds(companies: list[dict], targets: set[str], flt: Filters, state: dict):
    """Returns {company name: postings-or-None}. None means the feed failed."""
    feeds: dict[str, list | None] = {}
    errors: dict[str, str] = {}

    def one(c):
        try:
            return c, ats.fetch_company(c), None
        except Exception as e:
            return c, None, str(e)[:200]

    with cf.ThreadPoolExecutor(8) as ex:
        for c, jobs, err in ex.map(one, companies):
            if jobs is None:
                feeds[c["name"]] = None
                errors[c["name"]] = err
                continue
            kept = []
            for j in jobs:
                if "_page_hash" in j:
                    state.setdefault("pages", {})[c["name"]] = j["_page_hash"]
                    continue
                if c.get("ats") == "html":
                    # A line of page text only counts if it reads like a job title.
                    j["title"] = clean_page_title(j["title"])
                    if not (looks_like_title(j["title"]) and flt.generic.any(j["title"]) and flt.title.any(j["title"])):
                        continue
                    j["region"] = c.get("region")
                else:
                    j["region"] = region_of(j.get("location", ""), j.get("country", ""), prefer=c.get("region"))
                    if j["region"] is None and not (j.get("location") or j.get("country")):
                        j["region"] = c.get("region")
                j["company"] = c["name"]
                j["kind"] = c.get("ats")
                kept.append(j)
            feeds[c["name"]] = kept
    return feeds, errors


def ats_relevant(j: dict, flt: Filters, targets: set[str]) -> bool:
    if j.get("region") not in targets or flt.excluded(j["title"]) or flt.skip.any(j["title"]):
        return False
    if flt.title.any(j["title"]):
        return True
    if j.get("kind") != "html" and flt.generic.any(j["title"]) and not flt.non_design.any(j["title"]):
        return len(flt.design.hits(j.get("description", ""))) >= flt.min_hits_generic
    return False


# ---------------------------------------------------------------- LinkedIn

def search_linkedin(cfg: dict, li: LinkedIn, days: int, only_regions: set[str] | None):
    searches = cfg["linkedin"]["search"]
    cards: dict[str, dict] = {}
    queries = []
    seconds = days * 86400
    for reg in cfg["region"]:
        if only_regions and reg["code"] not in only_regions:
            continue
        for s in searches:
            if li.gave_up:
                queries.append({"region": reg["code"], "search": s["name"], "ok": False, "hits": 0})
                continue
            got, ok = li.search(s["keywords"], reg["name"], seconds, s.get("pages", 3))
            queries.append({"region": reg["code"], "search": s["name"], "ok": ok, "hits": len(got)})
            for c in got:
                c = cards.setdefault(c["li_id"], {**c, "region": reg["code"], "precise": False, "queries": []})
                c["queries"].append(s["name"])
                if s.get("precise"):
                    c["precise"] = True
            log(f"  {reg['code']} {s['name']}: {len(got)}{'' if ok else ' (incomplete)'}")
    return cards, queries


# ---------------------------------------------------------------- the run

def new_id(src: str, j: dict) -> str:
    if src == "li":
        return f"li:{j['li_id']}"
    return f"{j['kind']}:{norm_company(j['company']).replace(' ', '-')}:{j['ext_id']}"


def run(no_linkedin=False, no_ats=False, days=None, regions=None, recheck=True):
    cfg = store.load_search()
    companies = store.load_companies()
    roles = store.load_roles()
    state = store.load_state()
    today = store.today()
    flt = Filters(cfg)
    targets = {r["code"] for r in cfg["region"]}
    only = set(regions.split(",")) if regions else None
    report = {"date": today, "new": [], "relisted": [], "closed": [], "reopened": [],
              "flags": [], "discovered": {}, "feed_errors": {}, "linkedin": {}}

    # 1. company feeds -------------------------------------------------------
    feeds: dict = {}
    if not no_ats and companies:
        log(f"Reading {len(companies)} company job feeds ...")
        feeds, errors = read_feeds(companies, targets, flt, state)
        report["feed_errors"] = errors
        log(f"  {sum(1 for v in feeds.values() if v is not None)} feeds read, {len(errors)} failed")

    # 2. LinkedIn search ----------------------------------------------------
    li = LinkedIn(cfg["linkedin"].get("delay_seconds", 6.0))
    cards: dict = {}
    if not no_linkedin:
        last = state.get("last_linkedin_run")
        if days is None:
            days = cfg["linkedin"]["first_run_days"] if not last else \
                min((date.fromisoformat(today) - date.fromisoformat(last)).days + 1, cfg["linkedin"]["max_window_days"])
            # One-off wider window, e.g. after the filters were widened: set
            # "li_widen_once_days" in state.json; it is used once and removed.
            widen = state.pop("li_widen_once_days", None)
            if widen:
                days = max(days, min(int(widen), cfg["linkedin"]["max_window_days"]))
        log(f"Searching LinkedIn, last {days} days ...")
        cards, queries = search_linkedin(cfg, li, days, only)
        failed = [q for q in queries if not q["ok"]]
        report["linkedin"] = {"window_days": days, "queries": len(queries), "failed_queries": failed,
                              "raw_hits": len(cards)}

    idx = store.Index(roles)

    def reopen(r):
        # Closed roles are not re-checked, so a role seen again in a search
        # result or a company feed is reopened here.
        if r.get("status") == "closed":
            r["status"] = "open"
            r.pop("closed_on", None)
            report["reopened"].append(r["id"])

    def link_li(rid, card):
        r = roles[rid]
        old = r.get("li")
        if old and old.get("id") != card["li_id"]:
            if old.get("closed"):
                report["relisted"].append(rid)
                r["li"] = {"id": card["li_id"], "url": card["url"]}
                idx.by_li[card["li_id"]] = rid
            else:
                return False  # a second, separate posting with the same title
        elif not old:
            r["li"] = {"id": card["li_id"], "url": card["url"]}
            idx.by_li[card["li_id"]] = rid
        r["last_seen"] = today
        reopen(r)
        return True

    # Hiring volume for the market snapshot: every photonics-titled posting
    # seen, whatever its kind (a company hiring testers is still growing).
    hiring: dict[str, set] = {}

    def count_hiring(company, key, title):
        if flt.title.any(title) and not flt.is_recruiter(company):
            hiring.setdefault(company, set()).add(key)

    # 3. match LinkedIn cards ------------------------------------------------
    pool = list(cards.values())
    if not no_linkedin:
        # Cards the previous run had no time to read come back first.
        for c in state.pop("li_deferred", []):
            if c["li_id"] not in cards:
                pool.append(c)
    li_new = []
    for card in pool:
        if flt.excluded(card["title"]):
            continue
        count_hiring(card["company"], "li:" + card["li_id"], card["title"])
        rid = idx.find(card["company"], card["title"], li_id=card["li_id"])
        if rid and link_li(rid, card):
            continue
        if flt.skip.any(card["title"]):
            continue  # packaging, manufacturing, fab...: never worth a throttled request
        if flt.title.any(card["title"]) or card["precise"]:
            li_new.append(card)
            co = card["company"]
            if not watched(companies, co) and not flt.is_recruiter(co) and flt.title.any(card["title"]):
                report["discovered"].setdefault(co, []).append(f"{card['title']} ({card['location']})")

    # Reading a posting is the slow, throttled part: read the most design-like
    # titles first and carry the rest over to the next run.
    def slim(c):
        return {k: c.get(k) for k in ("li_id", "title", "company", "location", "posted", "url", "region", "precise")}

    li_new.sort(key=lambda c: len(flt.design_title.hits(c["title"])) + (2 if c.get("precise") else 0), reverse=True)
    cap = cfg["linkedin"].get("max_new_details", 50)
    deferred = [slim(c) for c in li_new[cap:]]
    li_new = li_new[:cap]

    # 4. match company postings ----------------------------------------------
    ats_new = []
    for cname, postings in feeds.items():
        for j in postings or []:
            if j.get("region") in targets and not flt.excluded(j["title"]):
                count_hiring(cname, f"{j['kind']}:{j['ext_id']}", j["title"])
            if not ats_relevant(j, flt, targets):
                continue
            key = (norm_company(cname), j["ext_id"])
            rid = idx.find(cname, j["title"], ats_key=key)
            if rid:
                r = roles[rid]
                r["ats"] = {"company": cname, "kind": j["kind"], "ext_id": j["ext_id"], "url": j["url"],
                            "present": True, "checked": today}
                idx.by_ats[key] = rid
                r["last_seen"] = today
                reopen(r)
                continue
            ats_new.append(j)

    # 5. new roles: confirm LinkedIn ones on the full posting ------------------
    created = []
    if li_new:
        log(f"Reading {len(li_new)} new LinkedIn postings" + (f" ({len(deferred)} more next run)" if deferred else "") + " ...")
    for i, card in enumerate(li_new, 1):
        if li.gave_up:
            deferred += [slim(c) for c in li_new[i - 1:]]
            break
        if i % 10 == 0:
            log(f"  {i}/{len(li_new)} read")
        d = li.detail(card["li_id"])
        if d is None:
            deferred.append(slim(card))  # refused: try again next run
            continue
        if d.get("gone") or d.get("closed"):
            continue
        hits = flt.design.hits(d["description"] + " " + card["title"])
        if len(hits) < flt.min_hits:
            continue
        rid = new_id("li", card)
        roles[rid] = {
            "id": rid, "company": card["company"], "title": card["title"],
            "location": card["location"], "region": card["region"], "url": card["url"],
            "posted": card.get("posted", ""), "first_seen": today, "last_seen": today,
            "status": "open", "flags": [], "tier": None,
            "li": {"id": card["li_id"], "url": card["url"], "closed": False,
                   "applicants": d["applicants"], "checked": today},
            "applicants": [[today, d["applicants"]]] if d["applicants"] else [],
            "seniority": d.get("seniority", ""), "design_hits": hits,
        }
        store.save_posting(rid, d["description"])
        idx.add(rid, roles[rid])
        created.append(rid)

    for j in ats_new:
        # The same new role may also have come in from LinkedIn just now.
        rid = idx.find(j["company"], j["title"])
        if rid and rid in created:
            roles[rid]["ats"] = {"company": j["company"], "kind": j["kind"], "ext_id": j["ext_id"],
                                 "url": j["url"], "present": True, "checked": today}
            continue
        rid = new_id("ats", j)
        roles[rid] = {
            "id": rid, "company": j["company"], "title": j["title"],
            "location": j.get("location", ""), "region": j["region"], "url": j["url"],
            "posted": j.get("posted", ""), "first_seen": today, "last_seen": today,
            "status": "open", "flags": [], "tier": None, "applicants": [],
            "ats": {"company": j["company"], "kind": j["kind"], "ext_id": j["ext_id"], "url": j["url"],
                    "present": True, "checked": today},
            "design_hits": flt.design.hits(j.get("description", "")),
        }
        store.save_posting(rid, j.get("description", ""))
        idx.add(rid, roles[rid])
        created.append(rid)
    report["new"] = created
    log(f"{len(created)} new roles to rate")

    # 6. re-check what is already listed --------------------------------------
    if recheck:
        recheck_roles(roles, companies, feeds, li, today, report, skip=set(created), no_linkedin=no_linkedin)

    # 7. bookkeeping ------------------------------------------------------------
    li_ok = not no_linkedin and not li.gave_up and \
        len(report["linkedin"].get("failed_queries", [])) <= 0.2 * max(1, report["linkedin"].get("queries", 1))
    if deferred:
        seen = set()
        state["li_deferred"] = [c for c in deferred if not (c["li_id"] in seen or seen.add(c["li_id"]))]
    report["linkedin"]["deferred"] = len(state.get("li_deferred", []))
    report["hiring_seen"] = {co: len(keys) for co, keys in sorted(hiring.items(), key=lambda kv: -len(kv[1]))}
    report["linkedin"]["requests"] = li.requests
    report["linkedin"]["throttled"] = li.throttled
    report["linkedin"]["gave_up"] = li.gave_up
    report["linkedin"]["healthy"] = li_ok
    if li_ok and not only:
        state["last_linkedin_run"] = today
    state["last_run"] = today
    state["last_run_linkedin"] = li_ok
    store.save_roles(roles)
    store.save_state(state)
    store.save_json(store.run_dir(today) / "run.json", report)
    return report


def recheck_roles(roles, companies, feeds, li, today, report, skip, no_linkedin):
    todo = [r for r in roles.values()
            if r["id"] not in skip and r.get("status") != "closed" and r.get("tier") != "reject"
            and (r.get("user") or {}).get("state") != "not_interested"]
    log(f"Re-checking {len(todo)} listed roles ...")
    for n, r in enumerate(todo, 1):
        if n % 10 == 0:
            log(f"  {n}/{len(todo)} re-checked")
        flags = set(r.get("flags", [])) - {"not_on_company_site", "closed_on_linkedin_open_on_site",
                                            "linkedin_closed_unverified", "unchecked"}
        before = r.get("status")
        lio = r.get("li")
        li_state = None  # "open" / "closed" / None (not checked)
        a0 = r.get("ats") or {}
        company_confirms = bool(a0) and feeds.get(a0.get("company")) is not None and a0.get("kind") != "html"
        # LinkedIn requests are the scarce resource. Spend them where they add
        # something: applicant counts on roles worth applying to, and roles no
        # company feed can confirm.
        want_li = r.get("tier") in ("strong", "good", None) or not company_confirms
        if lio and want_li and not no_linkedin and not li.gave_up:
            d = li.detail(lio["id"])
            if d is not None:
                lio["checked"] = today
                lio["closed"] = bool(d.get("closed"))
                li_state = "closed" if lio["closed"] else "open"
                if d.get("applicants"):
                    lio["applicants"] = d["applicants"]
                    hist = r.setdefault("applicants", [])
                    if not hist or hist[-1][1] != d["applicants"]:
                        hist.append([today, d["applicants"]])
                if d.get("description") and not store.read_posting(r["id"]):
                    store.save_posting(r["id"], d["description"])

        a = r.get("ats")
        feed_state = None  # "present" / "absent" / None (no feed, or feed failed)
        wc = watched(companies, (a or {}).get("company") or r["company"])
        if a and feeds.get(a["company"]) is not None:
            ids = {j["ext_id"] for j in feeds[a["company"]]}
            titles = [j["title"] for j in feeds[a["company"]]]
            present = a["ext_id"] in ids or any(same_role(a["company"], t, a["company"], r["title"]) for t in titles)
            a["present"], a["checked"] = present, today
            feed_state = "present" if present else "absent"
        elif not a and wc and wc.get("ats") != "html" and feeds.get(wc["name"]) is not None:
            # Company feed read fine and this title is not on it. (Plain html
            # pages are too loose to prove a role is missing.)
            feed_state = "absent"

        important = r.get("tier") in ("strong", "good")
        if feed_state == "present":
            status = "open"
            if li_state == "closed":
                flags.add("closed_on_linkedin_open_on_site")
        elif feed_state == "absent":
            if li_state == "open":
                status = "open"
                flags.add("not_on_company_site")
            elif li_state == "closed":
                status = "closed"
            else:
                status = "verify" if important else "closed"
        elif li_state == "open":
            status = "open"
        elif li_state == "closed":
            # Never trust a LinkedIn "closed" alone for a role worth applying to.
            status = "verify" if important else "closed"
            if important:
                flags.add("linkedin_closed_unverified")
        else:
            status = before or "open"
            flags.add("unchecked")

        r["status"] = status
        r["flags"] = sorted(flags)
        if status != "closed":
            r["last_seen"] = today if li_state == "open" or feed_state == "present" else r.get("last_seen", today)
        if status == "closed" and before != "closed":
            r["closed_on"] = today
            report["closed"].append(r["id"])
        if before == "closed" and status == "open":
            report["reopened"].append(r["id"])
        if flags & {"not_on_company_site", "closed_on_linkedin_open_on_site", "linkedin_closed_unverified"}:
            report["flags"].append({"id": r["id"], "flags": sorted(flags)})
