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
- plan.py: Danny's rules (Nov 30, 2026). Rough drafts for a series batched, due series start - 14 days; capacity 1 day 2-3, 2 days 3-4, 3 days 4-5 (rough_days). Review = the weekly "Sermon Review" meeting on his main calendar (Wed 9-10) about 11 days before the Sunday; a non-Sunday sermon (Christmas Eve) or a Sunday with no meeting on the calendar becomes an open question. Final draft = one 6-hour block (includes graphics and publishing), never before its review, by the Thursday noon before (non-Sunday: noon 3 days before). Blocks under 5.5 h are buffers: used only when a deadline would be missed, then flagged "extend this block". Stage comes only from the preaching doc: no link = not started, link + [DRAFT] = rough draft written, link without [DRAFT] = final written (no manual stage buttons, Danny's call). plan_schedule(): batches each series' rough drafts into one 7-day window of 6-hour blocks, falls back to EDF, then lets uncovered tasks use buffers. alerts(): turn-in due/past, uncovered deadlines, buffer blocks to extend, review questions (top of Today).
- people.py: preacher tags -> names and church emails (AP = Austin Payne ap@, LV = Larry Vold larry@, Pattie, Ryan...). Guest cards read "Comment on Austin's sermon".
- slack.py: #sermon-review (C01JFGKTRDZ). Guests post their Google Doc link there when it's ready for comments; the app matches the poster's email/first name to the preacher and takes the latest link in the 14 days before the review. Needs SLACK_TOKEN in .env (channels:history, users:read, users:read.email).
- data.py: reads Google (or the snapshot), caches data/cache.json, warmer thread every 5 minutes, builds /api/data.
- google_api.py: OAuth web client for danny@3crosses.church (scopes: calendar, documents, youtube.force-ssl). Sign-in at /auth/google, callback /auth/callback, refresh token in secrets/google_token.json.
- access.py: same Cloudflare Access check as the wealth app. ACCESS_AUD defaults to the wealth app's Access application; sermon.dannystrange.com is added to that application's domains.
- static/index.html: the whole site. Tabs: This week, Runway, My sermons, Devotional, Sundays. This week (alerts, guest comments due this week, this week's prep blocks with what each is for, Coming up = blocks in the next 2 weeks), Runway (one card per series: drafts batch + each final; the pill shows the scheduled date(s); Not covered shows + day buttons that add a 6-hour Sermon Prep block via POST /api/add_block, Mon/Thu 9-3, Wed 10-4, then re-read), My sermons (Draft / Review / Final scheduled dates + Turn in deadline), Sundays (Danny's Sundays in normal ink, others faded). No explanatory fine print on pages (Danny).

- devotional.py + claude_api.py (phase 2, Nov 30, 2026): Devotional tab. A book's dated series plan in Danny's own format (devotional.parse_plan: 'Apr 18: His Authority (1:16–28)', labels in parentheses after the date or [brackets], lines without a date are section headings, lines under a Sunday are its notes; year carries forward). seeds/mark.txt is his Mark plan with notes as of Nov 30, 2026, loaded on first start. Edit plan = the plan as text without notes (plan_text); saving keeps notes with their passage, else their date. Tap any Sunday to read/edit its note (NIV link to BibleGateway, iOS dictation); the next passage without notes sits on top. and "Plan the series": a conversation with Claude (ANTHROPIC_API_KEY in .env, CLAUDE_MODEL default claude-opus-5-5) given his rules, outline, notes and the end of the preaching doc; it writes doc lines in his format on request. Stored in data/devotional.json; every save rewrites a Google Doc copy "<Book> devotional notes" in his Drive (doc_id kept in the plan).
- scripts/set_env.sh KEY VALUE: put a setting in .env and restart the app.

## Build phases (spec)
1. Planning core (this): Sundays, Today, Prep Runway. Sunday calendar events not written yet (Danny already makes them by hand; ask before turning on).
2. Devotional notes and series planning (built). 3. Commentary library and series checklist. 4. Writing assistant and preached sermon archive (YouTube captions via danny@3crosses.church). 5. Slack publish draft.
