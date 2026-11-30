# Sermon prep app

Live at https://sermon.dannystrange.com (Cloudflare Access, Danny only). Runs on Danny's Mac mini at ~/sermon-app as launchd job com.danny.sermon-app (uvicorn --reload, 127.0.0.1, port in .env, default 8790). Spec: the claude.ai doc "Sermon Prep App Spec".

Deploying: push to `main`. The Mac mini pulls every minute (com.danny.sermon-app-sync, scripts/sync.sh) and uvicorn reloads on .py changes; static/index.html is read on every request. First-time setup: scripts/setup.sh (install, launchd jobs, tunnel route).

## Rules
- Python 3.9 on the Mac mini: no `match`, no `X | None`, no `list[int]` annotations.
- Test before pushing: `python3 -m py_compile *.py`, run uvicorn with ACCESS_CHECK=off, hit /api/data.
- The Upcoming Preaching Series doc stays the team's source of truth. The app reads it. It never moves dates or swaps preachers unless Danny asks and confirms.
- Writing into a sermon's Google Doc: only the section Danny approved, only in that sermon's doc. Slack posts: draft only, Danny sends.
- Secrets (OAuth client secret, secrets/google_token.json) live on the Mac mini only (gitignored). Never send them to the browser.
- Do not touch ~/wealth-app, ~/health-app or ~/terminal-server on the Mac mini.
- Style for anything the assistant drafts: see the spec's "Style and accuracy rules". Plain labels, no editorial framing.

## Files
- preaching.py: Docs API JSON -> markdown-style lines -> series and sermons. Sermon line: `[Title](link) [DRAFT] | Passage | Month D, YYYY [Preacher] [tags]`. Preacher = first [tag] after the date. Danny = Danny / DS. Stops at "PAST SERIES". tests/doc_snapshot.md is the doc as of Nov 30, 2026 (used when Google isn't connected).
- plan.py: Danny's rules (Nov 30, 2026). Rough drafts for a series batched, due series start - 14 days; capacity 1 day 2-3, 2 days 3-4, 3 days 4-5 (rough_days). Review = Wednesday ~11 days before the Sunday, notes due Tuesday. Final draft 4 h after review, by the Thursday noon before. Graphics 3.5 h after the final. Stage: Danny's mark (data/progress.json) else inferred (past = done, linked doc = rough draft written). schedule(): earliest-deadline-first over Sermon Prep calendar blocks (one task per block, blocks under 2.5 h ignored). plan_schedule(): batches each series' rough drafts into one 7-day window of blocks (latest window before the due date that makes no other deadline worse), else falls back to EDF. Special Sundays (CNL) aren't part of a series' rough-draft batch. suggest_days(): Mon/Wed/Thu before a short deadline with under 1 h busy 9-3 on the main calendar. Guest sermons: reminder to comment by the day before review.
- data.py: reads Google (or the snapshot), caches data/cache.json, warmer thread every 5 minutes, builds /api/data.
- google_api.py: OAuth web client for danny@3crosses.church (scopes: calendar, documents, youtube.force-ssl). Sign-in at /auth/google, callback /auth/callback, refresh token in secrets/google_token.json.
- access.py: same Cloudflare Access check as the wealth app. ACCESS_AUD defaults to the wealth app's Access application; sermon.dannystrange.com is added to that application's domains.
- static/index.html: the whole site. Tabs: Today, Runway, My sermons, Sundays.

## Build phases (spec)
1. Planning core (this): Sundays, Today, Prep Runway. Sunday calendar events not written yet (Danny already makes them by hand; ask before turning on).
2. Devotional notes. 3. Commentary library and series checklist. 4. Writing assistant and preached sermon archive (YouTube captions via danny@3crosses.church). 5. Slack publish draft.
