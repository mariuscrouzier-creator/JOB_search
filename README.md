# JOB_search

A weekly agent that scans the job market for **photonic device-design roles** in
Switzerland, Germany, the Netherlands, Belgium, France, the UK, Spain, the Nordics,
Finland and Canada. It rates each new role against [profile.md](profile.md) and
publishes the result to the *Device Design Shortlist* page.

## How a run works

Python does the mechanical work; Claude does the judgement.

| Step | Who | What |
|---|---|---|
| Read your marks | Claude | Applied / Interviewing / Not interested, from the page's buttons |
| Fetch | `python3 -m jobscan fetch` | LinkedIn's logged-out job search (one broad and one tool-name OR-query per country, spaced out), plus ~40 companies' own job feeds ([config/companies.toml](config/companies.toml)) |
| Filter and match | script | Title and description filters ([config/search.toml](config/search.toml)); match against roles already known |
| Re-check | script | Every listed role: still open on LinkedIn? still on the company's own site? applicant count |
| Rate | Claude | New roles get a tier (strong / good / stretch / later / reject) plus "why you" and "watch out" |
| Verify | Claude | Strong/good roles that look closed are checked on the company site before removal |
| Discover | Claude | Unknown companies seen in results and new start-ups get added to the watchlist |
| Market | `python3 -m jobscan stats` | Open roles by region, who is hiring, published pay, per run |
| Publish | Claude | Rebuilds the page and publishes it at the same link |
| Alert | `python3 -m jobscan notify` | macOS notification when a new Strong fit appears |

The whole sequence is the `/scan` command ([.claude/commands/scan.md](.claude/commands/scan.md)),
scheduled every Friday at 18:00 in the Claude desktop app. Your Mac has to be on and
awake: LinkedIn blocks cloud servers, which is why the run is local.

## Files

- `profile.md`: what you're looking for and how roles are rated. Edit when your target changes.
- `config/search.toml`: keywords, regions, filters, known recruiters.
- `config/companies.toml`: the company watchlist and how each one's job feed is read.
- `data/roles.json`: every role ever seen, with history (first/last seen, applicant counts, status, your mark).
- `data/notes.json`: the page's text boxes (what changed, read before applying, region notes).
- `data/market.json`: one market snapshot per run.
- `data/runs/<date>/`: what each run found, rated and changed.
- `site/index.html`: the generated page (published as the artifact).

## Running it by hand

```bash
python3 -m jobscan fetch            # 10–20 min with LinkedIn
python3 -m jobscan fetch --no-linkedin   # company feeds only, ~1 min
python3 -m jobscan summary          # what changed
python3 -m jobscan detect "Company" --url https://company.com --region CH --add
```

Or ask Claude Code in this folder to run `/scan`.

Standard library only (Python 3.11+): nothing to install.

## Limits

- LinkedIn's logged-out endpoints are unofficial and its terms forbid automated
  access. The scanner keeps volume low (24 searches plus about 50 posting checks a
  week, one request every 8–12 s) and uses no account. LinkedIn throttles bursts
  (HTTP 429): the client backs off for minutes, and after repeated refusals it
  stops and the run continues with company feeds; the page then says LinkedIn
  was only partly checked.
- Careers pages built by JavaScript can't be read by the script; those companies are
  covered by LinkedIn and web search (listed at the end of `companies.toml`).
- Ratings are Claude's judgement from the posting text, not the employer's.
