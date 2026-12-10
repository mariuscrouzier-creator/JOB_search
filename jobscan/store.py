"""roles.json, state.json and the config files."""

from __future__ import annotations

import json
import re
import tomllib
from datetime import date

from . import CONFIG, DATA, RUNS
from .text import norm_company, same_role

ROLES = DATA / "roles.json"
STATE = DATA / "state.json"
NOTES = DATA / "notes.json"
MARKET = DATA / "market.json"
POSTINGS = DATA / "postings"

TIERS = ("strong", "good", "stretch", "later")
USER_STATES = ("applied", "interviewing", "not_interested")


def today() -> str:
    return date.today().isoformat()


def _load(path, default):
    if path.exists():
        return json.loads(path.read_text())
    return default


def _save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


def load_roles() -> dict:
    return _load(ROLES, {})


def save_roles(roles: dict):
    _save(ROLES, roles)


def load_state() -> dict:
    return _load(STATE, {})


def save_state(state: dict):
    _save(STATE, state)


def load_notes() -> dict:
    return _load(NOTES, {})


def save_notes(notes: dict):
    _save(NOTES, notes)


def load_market() -> list:
    return _load(MARKET, [])


def save_market(m: list):
    _save(MARKET, m)


def run_dir(day: str | None = None):
    d = RUNS / (day or today())
    d.mkdir(parents=True, exist_ok=True)
    return d


def last_published() -> str:
    return load_state().get("last_published", "")


def runs_since(since: str) -> dict:
    """Merge the run reports of every fetch after `since` (the last publish).

    A week can hold several fetches (a retry, a manual run); the page and the
    summary report everything that happened since the page was last published.
    """
    merged = {"new": [], "closed": [], "reopened": [], "relisted": [], "flags": [],
              "discovered": {}, "feed_errors": {}, "linkedin": {}, "runs": []}
    if not RUNS.exists():
        return merged
    for d in sorted(p for p in RUNS.iterdir() if p.is_dir() and p.name > since):
        rep = _load(d / "run.json", None)
        if not rep:
            continue
        merged["runs"].append(d.name)
        for k in ("new", "closed", "reopened", "relisted"):
            merged[k] += [x for x in rep.get(k, []) if x not in merged[k]]
        merged["flags"] = rep.get("flags", merged["flags"])  # latest run's flags only
        for co, titles in rep.get("discovered", {}).items():
            merged["discovered"].setdefault(co, [])
            merged["discovered"][co] += [t for t in titles if t not in merged["discovered"][co]]
        merged["feed_errors"] = rep.get("feed_errors", {})
        merged["linkedin"] = rep.get("linkedin", {}) or merged["linkedin"]
    # A role closed and then reopened (or the reverse) counts once, by its final state.
    merged["closed"] = [x for x in merged["closed"] if x not in merged["reopened"]]
    return merged


def save_json(path, obj):
    _save(path, obj)


def load_json(path, default=None):
    return _load(path, default)


def load_search() -> dict:
    return tomllib.loads((CONFIG / "search.toml").read_text())


def load_companies() -> list[dict]:
    p = CONFIG / "companies.toml"
    if not p.exists():
        return []
    return tomllib.loads(p.read_text()).get("company", [])


def posting_path(role_id: str):
    return POSTINGS / (re.sub(r"[^A-Za-z0-9._-]+", "_", role_id) + ".txt")


def save_posting(role_id: str, text: str):
    if text:
        POSTINGS.mkdir(parents=True, exist_ok=True)
        posting_path(role_id).write_text(text)


def read_posting(role_id: str) -> str:
    p = posting_path(role_id)
    return p.read_text() if p.exists() else ""


class Index:
    """Lookup of known roles by LinkedIn id, ATS id, or company + title."""

    def __init__(self, roles: dict):
        self.roles = roles
        self.by_li = {}
        self.by_ats = {}
        for rid, r in roles.items():
            self.add(rid, r)

    def add(self, rid, r):
        if r.get("li", {}).get("id"):
            self.by_li[r["li"]["id"]] = rid
        a = r.get("ats")
        if a and a.get("ext_id"):
            self.by_ats[(norm_company(a.get("company", "")), a["ext_id"])] = rid

    def find(self, company: str, title: str, li_id: str = "", ats_key: tuple | None = None) -> str | None:
        if li_id and li_id in self.by_li:
            return self.by_li[li_id]
        if ats_key and ats_key in self.by_ats:
            return self.by_ats[ats_key]
        for rid, r in self.roles.items():
            if same_role(company, title, r.get("company", ""), r.get("title", "")):
                return rid
        return None
