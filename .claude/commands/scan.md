---
description: Weekly job-market scan. Fetch postings, rate new roles, re-check old ones, update the Device Design Shortlist page, alert on new Strong fits.
---

Run the weekly scan for photonic device-design roles. Work from the repository
root. Follow the steps in order; each `python3 -m jobscan` command prints what
it did. Today's run folder is `data/runs/<today>/` (local date, YYYY-MM-DD).

Read `profile.md` first: it is the user's profile and the rating rules.
Write to the user as "you" in every text that ends up on the page.

## 1. Read the marks the user made on the page

The page's database holds the user's Applied / Interviewing / Not interested
marks. The artifact slug is `artifact_slug` in `data/state.json`.

1. `mcp__claude-artifacts__db_list` with that slug, collection `status`, limit 1000
   (follow `nextCursor` if there is one). If the call fails or the tool is missing,
   skip this step and say so in the final report.
2. Write `data/runs/<today>/page_status.json` as `{"<doc id>": {"state": "...", "at": "..."}}`
   for every document, and run
   `python3 -m jobscan user-status data/runs/<today>/page_status.json --replace`.
   (Use `--replace` only when the listing succeeded: it clears marks that are
   no longer on the page.)

## 2. Fetch

Run `mkdir -p data/runs/<today> && caffeinate -i python3 -m jobscan fetch > data/runs/<today>/fetch.out 2> data/runs/<today>/fetch.log`
**in the background** (it takes 15–30 minutes because LinkedIn requests are
spaced out; `caffeinate` keeps the Mac awake meanwhile) and wait for it to
finish. Do not start a second copy. Then read `fetch.out` (a JSON summary) and
the last 40 lines of `fetch.log`.

If LinkedIn was unhealthy (`linkedin_healthy: false`), carry on: company feeds
were still read, and the page will say LinkedIn was only partly checked. The next
run automatically searches back to the last complete LinkedIn run, so nothing is
lost for long. Do not retry LinkedIn in a loop: repeated requests keep the
throttle on.

## 3. Rate the new roles

Run `python3 -m jobscan pending`. It prints one line per role to rate (and the
full data goes to `data/runs/<today>/to_rate.json`).

1. First pass, titles only: roles that are plainly out of scope from the title
   alone (packaging, reliability, manufacturing, software, electronics, sales,
   interns, PhD positions, roles outside the 12 regions) can be rated `reject`
   without reading the posting. Test / characterisation, applications and
   process / integration titles are NOT rejected by title: read them (they are
   `later` fallbacks, or better if the tasks include device design).
2. Second pass: read the rest with `python3 -m jobscan show <id> <id> ...`
   (a few at a time) and judge each against `profile.md`.

Give every role one tier: `strong`, `good`, `stretch`, `later` or `reject`.

- Base the tier on the actual tasks in the description: device design vs circuit vs
  test vs packaging vs process. Note tools, platform (Si, SiN, TFLN, BTO, InP),
  years required, language requirements, visa sponsorship, salary, applicants.
- A role needing fluent German, Dutch or a Nordic language is at best `stretch`.
- Internships, PhD positions, sales, packaging/manufacturing/fab-operator, software
  and electronics roles are `reject`. Photonic test / characterisation, applications
  and process / integration roles are `later` (fallback), see `profile.md`.
- If `description` is empty (a careers-page title only), open the posting URL
  with WebFetch if you have it. If you still can't read it, rate from the title
  only when it is clear-cut, otherwise rate `good`/`stretch` and say in `gap` that
  the full posting couldn't be read.
- Recruiter postings: try to identify the client from clues and say how in `gap`;
  otherwise tell the user to ask who the client is.
- Fix the `title` if it came in garbled (e.g. a page title with the company name).
- If a "new" role is really a role already on the list (same company, title
  reworded, or now found on the company's own board), don't rate it: run
  `python3 -m jobscan merge <listed id> <new id>` so the listed role keeps its
  rating and history and gains the new source (add `--title` to take the new title).

Write `data/runs/<today>/ratings.json` as a JSON list:

```json
[{"id": "li:4492500498", "tier": "strong",
  "why": "One or two sentences: what in your background matches (tasks, tools, platform).",
  "gap": "One or two sentences: the gap and how to handle it; visa, language, recruiter notes.",
  "facts": {"platform": "TFLN", "years": "2+", "language": "English",
            "visa": "not needed", "salary": {"text": "CHF 100–120k", "min": 100000,
            "max": 120000, "currency": "CHF", "period": "year"}}},
 {"id": "...", "tier": "reject", "reason": "Packaging role."}]
```

Leave out `salary` when no pay is published. Then run
`python3 -m jobscan rate data/runs/<today>/ratings.json`.

## 4. Verify roles that may have closed

For each line under TO VERIFY in the `pending` output (strong/good roles that
LinkedIn says are closed, or that are missing from the company's own job list, or
that could not be checked; also in `to_rate.json` under `verify`):
look at the company's careers page and the LinkedIn link (WebFetch, or a web
search for the title and company). Then run
`python3 -m jobscan set-status <id> open --note "..."` or `... closed --note "..."`.
Never close a strong role on LinkedIn's word alone. If you can't tell, leave it.

## 5. Discover companies

Run `python3 -m jobscan summary` and look at "Companies not on the watchlist".
Then do at most two web searches for new photonics start-ups or funding rounds in
the target regions this month (e.g. "integrated photonics startup seed round
<Month YYYY>", "photonic chip startup Series A Europe <Month YYYY>").

For each company that designs photonic devices or PICs in one of the 12 regions
(at most 5 per run), run
`python3 -m jobscan detect "<Name>" --url <homepage or careers URL> --region <XX> --add`.
Check that the postings it finds belong to that company. If detection fails,
leave it out.

## 6. Market snapshot and notes

1. `python3 -m jobscan stats`
2. `python3 -m jobscan summary` again, then edit `data/notes.json`:
   - `highlights`: 3–6 short bullets for the "What changed" box, most useful first
     (new Strong fits by name, closures of roles the user cared about, roles flagged
     as possibly pulled, applicant counts that jumped, companies added, salary
     markers). `**bold**` works for a lead-in. Say plainly if LinkedIn was only
     partly checked.
   - `highlights_date`: today's date.
   - Update `read_before` and `region_notes` only if something there is now wrong.

## 7. Publish the page

1. `python3 -m jobscan page`
2. `mcp__claude-artifacts__get_artifact` with the slug, for its live `version`.
3. `mcp__claude-artifacts__publish_files` with that `slug`, `base_version` = the
   version, and `files: [{"as": "index.html", "path": "<absolute path to site/index.html>"}]`.
   On a version conflict, get the version again and retry once.

## 8. Alert and record the publish

1. `python3 -m jobscan notify` (a macOS notification when there are new Strong fits).
2. Only if the publish in step 7 succeeded: `python3 -m jobscan published`. This
   sets what the next page counts as "new" and "what changed".

## 9. Report

End with a short report: new roles by tier (name the Strong ones), roles closed,
anything flagged, companies added, and whether LinkedIn and every company feed
worked. Include the page link: https://claude.ai/artifact/MqbZ38YovoCrV9J9hRZBon
