"""Sermon prep web app: FastAPI + uvicorn, bound to 127.0.0.1, behind Cloudflare Access at sermon.dannystrange.com.

Endpoints
  GET  /                the page (static/index.html)
  GET  /api/data        Sundays, Danny's sermons with deadlines, prep runway, today's work
  POST /api/refresh     re-read the preaching doc and calendars now
  POST /api/add_block   {"date": "YYYY-MM-DD"}: add a 6-hour Sermon Prep block that day, then re-read
  POST /api/review_post {"date": "YYYY-MM-DD", "sent": true|false}: mark my draft as posted to #sermon-review
  POST /api/sunday      {"date", "preacher"?, "title"?, "passage"?, "labels"?}: change that Sunday's line in the preaching doc
  GET  /api/devotional  books with passage outlines, notes and the series-planning conversation
  POST /api/devotional/plan    {"name", "text"}   set or replace a book's dated plan (keeps notes)
  POST /api/devotional/note    {"name", "idx", "text"}
  POST /api/devotional/sunday  {"name", "idx", "title", "passage", "labels", "preacher"}  edit one Sunday
  POST /api/devotional/split   {"name", "idx", "first": {title, passage}, "second": {title, passage}}
  POST /api/devotional/combine {"name", "idx"}  this Sunday + the next passage; later passages move up
  POST /api/devotional/chat    {"name", "message"}  ask Claude about the series (ANTHROPIC_API_KEY)
  POST /api/devotional/clear   {"name"}  start the conversation over
  POST /api/devotional/section {"name", "title", "status": planning|ready}
  POST /api/devotional/draft   {"name", "title"}  draft the preaching doc block for a section (+ where it goes)
  POST /api/devotional/publish {"name", "title", "block"}  insert it into the preaching doc
  GET  /api/drafts?series=NAME   Draft wizard: Danny's series, his notes, commentaries, Claude's work
  POST /api/drafts/pick        {"series"}  which series the wizard is on
  POST /api/drafts/note        {"series", "date" (empty = series note), "field", "value"}
  POST /api/drafts/commentary  {"series", "date", "id" (empty = new), "label", "text", "delete"}
  POST /api/drafts/run         {"series", "date", "kind": resources|brief|final|onepage|draft|arc (series-level, "force")}  starts a Claude job
  POST /api/drafts/ask         {"series", "date", "question"}  a question about the study brief (answered in the background)
  POST /api/drafts/qa          {"series", "date", "id", "keep": true|false | "delete": true}
  GET  /api/finals             Finals tab: Danny's upcoming sermons with a manuscript link, review notes, comments, Claude's work
  POST /api/finals/review      {"date", "value"}  notes from the sermon review meeting
  POST /api/finals/run         {"date", "kind": comments|synthesis|editor}
  POST /api/finals/ask         {"date", "question"}  a question for the commentaries and resources (stored with the Drafts tab's)
  POST /api/finals/qa          {"date", "id", "delete": true}
  POST /api/finals/commentary  {"date", "id" (empty = new), "label", "text", "delete"}
  GET  /api/status      what the server is doing (no secrets)
  GET  /auth/google     start the Google sign-in (danny@3crosses.church)
  GET  /auth/youtube    second sign-in, as the 3Crosses Church channel (caption downloads)
  GET  /auth/callback   Google returns here
  GET  /healthz         simple check
"""
import datetime as dt
import os
import re
from typing import Dict, Optional


HERE = os.path.dirname(os.path.abspath(__file__))


def _load_env(path: str) -> None:
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), os.path.expanduser(v.strip().strip('"').strip("'")))


_load_env(os.path.join(HERE, ".env"))

from fastapi import Body, FastAPI, Request  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402

import access  # noqa: E402
import claude_api  # noqa: E402
import devotional  # noqa: E402
import drafts  # noqa: E402
import finals  # noqa: E402
import publish  # noqa: E402
import docline  # noqa: E402
import synopses  # noqa: E402
import upcoming  # noqa: E402
import data  # noqa: E402
import google_api  # noqa: E402
import youtube  # noqa: E402
import schedule  # noqa: E402

app = FastAPI(title="Sermon prep", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def _require_access(request: Request, call_next):
    host = request.headers.get("host", "")
    ok, _why = await run_in_threadpool(access.check, request.url.path, request.headers, host)
    if not ok:
        if access.is_team(host):
            return PlainTextResponse("Sign in with your 3crosses.church Google account.", status_code=403)
        return PlainTextResponse("Please sign in at https://sermon.dannystrange.com", status_code=403)
    return await call_next(request)


@app.on_event("startup")
def _start() -> None:
    import threading
    threading.Thread(target=data.warmer, name="warmer", daemon=True).start()
    threading.Thread(target=drafts.mirror_commentaries_once, name="drafts-backfill", daemon=True).start()
    try:
        devotional.seed()
    except Exception as e:
        print("devotional seed failed: %s" % e)


@app.get("/healthz")
def healthz() -> Dict[str, str]:
    return {"ok": "yes"}


@app.get("/")
def index(request: Request) -> FileResponse:
    page = "schedule.html" if access.is_team(request.headers.get("host", "")) else "index.html"
    return FileResponse(os.path.join(HERE, "static", page), headers={"Cache-Control": "no-store"})


@app.get("/schedule")
def schedule_page() -> FileResponse:
    """Danny's preview of the team page (the team site serves it at /)."""
    return FileResponse(os.path.join(HERE, "static", "schedule.html"), headers={"Cache-Control": "no-store"})


@app.get("/api/schedule")
def api_schedule() -> JSONResponse:
    return JSONResponse(schedule.build(), headers={"Cache-Control": "no-store"})


@app.get("/api/schedule/search")
def api_schedule_search(q: str = "") -> JSONResponse:
    return JSONResponse(schedule.search(q))


@app.get("/api/schedule/transcript/{sermon_id}")
def api_schedule_transcript(sermon_id: int) -> JSONResponse:
    return JSONResponse(schedule.transcript(sermon_id))


@app.get("/api/data")
def api_data() -> JSONResponse:
    out = data.build()
    out["google"] = {"configured": google_api.configured(), "connected": google_api.connected(),
                     "account": google_api.account(), "error": data.status.get("error")}
    return JSONResponse(out)


@app.post("/api/refresh")
def api_refresh() -> JSONResponse:
    try:
        data.refresh()
    except Exception as e:
        data.status["error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
    return api_data()


@app.post("/api/add_block")
def api_add_block(body: Dict = Body(...)) -> JSONResponse:
    if not google_api.connected():
        return JSONResponse({"error": "Not signed in to Google"}, status_code=400)
    try:
        data.add_block(str(body.get("date", "")))
    except Exception as e:
        return JSONResponse({"error": "%s: %s" % (type(e).__name__, str(e)[:200])}, status_code=500)
    return api_data()


@app.post("/api/new_due")
def api_new_due(body: Dict = Body(...)) -> JSONResponse:
    """Danny, Dec 14, 2026: past-due work gets the due date he sets. {key: "rough:<series>", date: YYYY-MM-DD | ""}"""
    key, date = str(body.get("key", "")), str(body.get("date", ""))
    if not key.startswith("rough:") or not (date == "" or re.match(r"^\d{4}-\d{2}-\d{2}$", date)):
        return JSONResponse({"error": "bad request"}, status_code=400)
    data.set_new_due(key, date)
    data.refresh()
    try:
        data.sync_calendar()
    except Exception:
        pass
    return api_data()


@app.post("/api/review_answer")
def api_review_answer(body: Dict = Body(...)) -> JSONResponse:
    """Danny, Dec 14, 2026: answer "Is there a sermon review?" in the app. {date, review: "none" | YYYY-MM-DD | ""}"""
    date, review = str(body.get("date", "")), str(body.get("review", ""))
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date) or not (review in ("", "none") or re.match(r"^\d{4}-\d{2}-\d{2}$", review)):
        return JSONResponse({"error": "bad date"}, status_code=400)
    data.answer_review(date, review)
    data.refresh()
    try:
        data.sync_calendar()
    except Exception:
        pass
    return api_data()


@app.post("/api/mark_done")
def api_mark_done(body: Dict = Body(...)) -> JSONResponse:
    """Danny, Dec 14, 2026: work isn't done until he says so; marking it done reruns the plan.
    {date, what: "draft"|"final", link?}. Draft done = the Sunday gets its draft link (the one given, the one it
    has, or the rough draft doc the Drafts tab made) with Draft ticked. Final done = Draft unticked."""
    bad = _app_only()
    if bad:
        return bad
    date, what = str(body.get("date", "")), str(body.get("what", ""))
    _, s = upcoming.find(upcoming.load(), date)
    if not s:
        return JSONResponse({"error": "No Sunday on %s." % date}, status_code=400)
    link = str(body.get("link") or "").strip() or s.get("link") or ""
    if what == "draft" and not link:
        link = drafts.rough_draft_url(date)
    if what not in ("draft", "final"):
        return JSONResponse({"error": "what must be draft or final"}, status_code=400)
    if not link:
        return JSONResponse({"error": "need_link"}, status_code=400)
    # Undo (Danny, Dec 14, 2026: an accidental tap "just disappeared forever"): keep how it was before.
    data.save_undo(date, {"link": s.get("link") or "", "draft": bool(s.get("draft")), "what": what})
    upcoming.edit(date, {"link": link, "draft": what == "draft"})
    data.refresh()
    try:
        data.sync_calendar()
    except Exception:
        pass
    return api_data()


@app.post("/api/guest_link")
def api_guest_link(body: Dict = Body(...)) -> JSONResponse:
    """Danny, Dec 16, 2026: Ryan posted his doc in #sermon-review but the app said "Not posted yet" (no SLACK_TOKEN,
    so the app can't read Slack). {date, link}: the guest's doc link goes on that Sunday (Draft ticked: it's for
    review, not the final). Empty link clears it."""
    bad = _app_only()
    if bad:
        return bad
    date, link = str(body.get("date", "")), str(body.get("link") or "").strip()
    if link and not link.startswith("http"):
        return JSONResponse({"error": "Paste the Google Doc link (starts with https://)."}, status_code=400)
    try:
        upcoming.edit(date, {"link": link, "draft": bool(link)})
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    data.refresh()
    return api_data()


@app.post("/api/undo_done")
def api_undo_done(body: Dict = Body(...)) -> JSONResponse:
    """Put a Sunday's link and Draft mark back to how they were before Draft done / Final done."""
    bad = _app_only()
    if bad:
        return bad
    date, what = str(body.get("date", "")), str(body.get("what", ""))
    prev = data.undo_info().get(date)
    if prev and (not what or prev.get("what") == what):
        upcoming.edit(date, {"link": prev["link"], "draft": prev["draft"]})
        data.save_undo(date, None)
    elif what == "draft":  # no record (marked before Undo existed, or linked in Edit): back to not started
        upcoming.edit(date, {"link": "", "draft": False})
    elif what == "final":
        upcoming.edit(date, {"draft": True})
    else:
        return JSONResponse({"error": "Nothing to undo."}, status_code=400)
    data.refresh()
    try:
        data.sync_calendar()
    except Exception:
        pass
    return api_data()


@app.get("/api/done_link")
def api_done_link(date: str) -> JSONResponse:
    """The link Draft done / Final done would use: the Sunday's own link, else the Drafts tab's rough draft doc."""
    _, s = upcoming.find(upcoming.load(), date)
    link = (s or {}).get("link") or ""
    return JSONResponse({"link": link, "from": "sunday" if link else ("rough" if drafts.rough_draft_url(date) else ""),
                         "rough": drafts.rough_draft_url(date)})


@app.post("/api/review_post")
def api_review_post(body: Dict = Body(...)) -> JSONResponse:
    try:
        data.mark_review_post(str(body.get("date", "")), bool(body.get("sent")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return api_data()


def _dev(extra: Dict = None) -> JSONResponse:
    out = devotional.all_plans()
    out["claude"] = claude_api.configured()
    out.update(extra or {})
    return JSONResponse(out)


@app.get("/api/devotional")
def api_devotional() -> JSONResponse:
    return _dev()


@app.post("/api/devotional/plan")
def api_dev_plan(body: Dict = Body(...)) -> JSONResponse:
    name = str(body.get("name", "")).strip()
    if not name:
        return JSONResponse({"error": "Name the book"}, status_code=400)
    devotional.set_plan(name, str(body.get("text", "")))
    return _dev()


@app.post("/api/devotional/note")
def api_dev_note(body: Dict = Body(...)) -> JSONResponse:
    devotional.save_note(str(body["name"]), int(body["idx"]), str(body.get("text", "")))
    return _dev()


def _dev_edit(fn) -> JSONResponse:
    try:
        plan = fn()
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _dev({"message": plan.get("message", "")})


@app.post("/api/devotional/sunday")
def api_dev_sunday(body: Dict = Body(...)) -> JSONResponse:
    """Edit one Sunday. If its series is already in the preaching doc, the doc line changes too (Danny, Dec 3, 2026:
    the app is primary and pushes to the doc)."""
    name, idx = str(body["name"]), int(body["idx"])

    def fn():
        plan = devotional.edit_sunday(name, idx, str(body.get("title", "")), str(body.get("passage", "")),
                                      [str(x) for x in body.get("labels", [])], str(body.get("preacher", "")))
        e = plan["items"][idx]
        if devotional.published(plan, idx) and (google_api.connected() or upcoming.app_mode()):
            try:
                r = push_line(e["date"], title=e["title"] or None,
                                   passage=(plan["name"] + " " + e["passage"]) if e["passage"] else None,
                                   preacher=e["preacher"] or "?", labels=e["labels"])
                if r["changed"]:
                    data.refresh()
                    plan["message"] = ("Updated the schedule (%s)." if upcoming.app_mode() else
                                       "Updated the preaching doc (%s).") % ", ".join(r["changed"])
                elif not r["found"]:
                    plan["message"] = "Saved. The preaching doc has no line for this Sunday, so it wasn't changed."
            except Exception as ex:
                plan["message"] = "Saved here, but the preaching doc wasn't updated: %s" % str(ex)[:200]
        return plan
    return _dev_edit(fn)


def push_line(date: str, title=None, passage=None, preacher=None, labels=None) -> Dict:
    """One Sunday's line changed in the app. Mode doc: written into the preaching doc (docline). Mode app
    (upcoming.py): the app's copy changes, then the doc line too while the doc exists (best effort).
    -> {"found", "changed", "doc_error"}."""
    if upcoming.app_mode():
        _, cur = upcoming.find(upcoming.load(), date)
        if not cur:
            return {"found": False, "changed": []}
        f = {}
        if title:
            f["title"] = title
        if passage:
            f["passage"] = passage
        if preacher is not None:
            f["preacher"] = preacher or "?"
        if labels is not None:
            f["tags"] = labels
        upcoming.edit(date, f)
        return {"found": True, "changed": list(f), "doc_error": None}
    return docline.update(data.DOC_ID, date, title=title, passage=passage, preacher=preacher, labels=labels)


def _app_only() -> Optional[JSONResponse]:
    if not upcoming.app_mode():
        return JSONResponse({"error": "Make the app the master copy first (bottom of Sermons)."}, status_code=400)
    return None


@app.post("/api/sermon/edit")
def api_sermon_edit(body: Dict = Body(...)) -> JSONResponse:
    """Mode app: change any part of an upcoming Sunday: new_date, title, passage, preacher, tags, link, draft, series."""
    bad = _app_only()
    if bad:
        return bad
    date = str(body.get("date", ""))
    try:
        s = upcoming.edit(date, body)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if "preacher" in body:
        devotional.set_preacher_by_date(s["date"], str(body["preacher"] or "?"))
    data.refresh()
    return api_data()


@app.post("/api/sermon/add")
def api_sermon_add(body: Dict = Body(...)) -> JSONResponse:
    bad = _app_only()
    if bad:
        return bad
    try:
        upcoming.add(body)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    data.refresh()
    return api_data()


@app.post("/api/sermon/delete")
def api_sermon_delete(body: Dict = Body(...)) -> JSONResponse:
    bad = _app_only()
    if bad:
        return bad
    try:
        upcoming.delete(str(body.get("date", "")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    data.refresh()
    return api_data()


@app.post("/api/series/rename")
def api_series_rename(body: Dict = Body(...)) -> JSONResponse:
    bad = _app_only()
    if bad:
        return bad
    try:
        upcoming.rename_series(str(body.get("old", "")), str(body.get("new", "")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    data.refresh()
    return api_data()


@app.post("/api/master")
def api_master(body: Dict = Body(...)) -> JSONResponse:
    """Danny's switch: mode "app" makes the app's copy the master (the doc stops being read); "doc" goes back."""
    try:
        if body.get("mode") == "app":
            data.refresh()  # take the doc's latest first
        upcoming.switch(str(body.get("mode", "")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    data.refresh()
    return api_data()


@app.post("/api/sunday")
def api_sunday(body: Dict = Body(...)) -> JSONResponse:
    """Change who preaches a Sunday (and optionally title, passage, labels) in the preaching doc."""
    date = str(body.get("date", ""))
    if not google_api.connected() and not upcoming.app_mode():
        return JSONResponse({"error": "Not signed in to Google"}, status_code=400)
    try:
        dt.date.fromisoformat(date)
        r = push_line(date, title=body.get("title"), passage=body.get("passage"),
                      preacher=body.get("preacher"), labels=body.get("labels"))
    except Exception as e:
        return JSONResponse({"error": "The preaching doc wasn't changed: %s" % str(e)[:300]}, status_code=500)
    if not r["found"]:
        return JSONResponse({"error": "The preaching doc has no line for that Sunday."}, status_code=400)
    if body.get("preacher") is not None:
        devotional.set_preacher_by_date(date, str(body["preacher"]))
    data.refresh()
    return api_data()


@app.get("/api/synopsis")
def api_synopsis_get(kind: str, key: str) -> JSONResponse:
    return JSONResponse({"kind": kind, "key": key, "paras": synopses.get(kind, key)})


@app.post("/api/synopsis")
def api_synopsis(body: Dict = Body(...)) -> JSONResponse:
    """Edit a series intro (kind "series", key = name) or a sermon description (kind "sermon", key = date).
    Saved in the app; for upcoming ones also written into the preaching doc."""
    kind, key = str(body.get("kind", "")), str(body.get("key", ""))
    if kind not in ("series", "sermon") or not key:
        return JSONResponse({"error": "kind and key needed"}, status_code=400)
    paras = [str(x) for x in body.get("paras") or []]
    old = synopses.get(kind, key)
    msg = "Saved."
    try:
        upcoming_one = (kind == "series" or key >= dt.date.today().isoformat()) and not upcoming.app_mode()
        if upcoming_one and not google_api.connected():
            synopses.put(kind, key, paras, doc_text=old)
            msg = "Saved here. Not signed in to Google, so the preaching doc wasn't updated."
        else:
            if upcoming_one:
                if docline.write_synopsis(data.DOC_ID, kind, key, paras):
                    msg = "Saved and updated the preaching doc."
                else:
                    msg = "Saved. The preaching doc has no place for it, so it wasn't changed."
            synopses.put(kind, key, paras)
    except Exception as e:
        synopses.put(kind, key, paras, doc_text=old)
        msg = "Saved here, but the preaching doc wasn't updated: %s" % str(e)[:200]
    data.refresh()
    return JSONResponse({"message": msg, "paras": synopses.get(kind, key)})


@app.post("/api/devotional/split")
def api_dev_split(body: Dict = Body(...)) -> JSONResponse:
    return _dev_edit(lambda: devotional.split_sunday(str(body["name"]), int(body["idx"]),
                                                    dict(body.get("first") or {}), dict(body.get("second") or {})))


@app.post("/api/devotional/combine")
def api_dev_combine(body: Dict = Body(...)) -> JSONResponse:
    return _dev_edit(lambda: devotional.combine_sunday(str(body["name"]), int(body["idx"])))


@app.post("/api/devotional/chat")
def api_dev_chat(body: Dict = Body(...)) -> JSONResponse:
    if not claude_api.configured():
        return JSONResponse({"error": "ANTHROPIC_API_KEY isn't set on the Mac mini yet"}, status_code=400)
    try:
        lines = data.cached().get("lines", [])
        devotional.chat(str(body["name"]), str(body.get("message", "")), lines)
    except Exception as e:
        return JSONResponse({"error": "%s: %s" % (type(e).__name__, str(e)[:300])}, status_code=500)
    return _dev()


@app.post("/api/devotional/clear")
def api_dev_clear(body: Dict = Body(...)) -> JSONResponse:
    devotional.clear_chat(str(body["name"]))
    return _dev()


@app.post("/api/devotional/section")
def api_dev_section(body: Dict = Body(...)) -> JSONResponse:
    st = str(body.get("status", ""))
    if st not in ("planning", "ready"):
        return JSONResponse({"error": "bad status"}, status_code=400)
    devotional.set_section(str(body["name"]), str(body["title"]), st)
    return _dev()


@app.post("/api/devotional/draft")
def api_dev_draft(body: Dict = Body(...)) -> JSONResponse:
    name, title = str(body["name"]), str(body["title"])
    try:
        plan = devotional.get_plan(name)
        block = publish.draft(plan, title)
        where = (publish.preview(data.DOC_ID, plan, title) if google_api.connected() and not upcoming.app_mode()
                 else {"where": "", "removes": []})
        devotional.set_section(name, title, "ready", {"block": block, "where": where["where"], "removes": where["removes"]})
    except Exception as e:
        return JSONResponse({"error": "%s: %s" % (type(e).__name__, str(e)[:300])}, status_code=500)
    return _dev()


@app.post("/api/devotional/publish")
def api_dev_publish(body: Dict = Body(...)) -> JSONResponse:
    name, title, block = str(body["name"]), str(body["title"]), str(body.get("block", ""))
    if upcoming.app_mode():  # the app's copy is the master: the block goes in there; the doc too, best effort
        try:
            missing = publish.check_block(devotional.get_plan(name), title, block)
            if missing:
                raise ValueError("The block has no line for %s. Add it or make the draft again before publishing." %
                                 ", ".join(publish._date_text(x) for x in missing))
            upcoming.insert_block(block)
            res = {"where": "app", "removed": []}
            devotional.set_section(name, title, "published", {"block": block, "where": res["where"], "removes": res["removed"]})
            data.refresh()
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return _dev()
    if not google_api.connected():
        return JSONResponse({"error": "Not signed in to Google"}, status_code=400)
    try:
        res = publish.publish(data.DOC_ID, devotional.get_plan(name), title, block)
        devotional.set_section(name, title, "published", {"block": block, "where": res["where"], "removes": res["removed"]})
        data.refresh()
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        return JSONResponse({"error": "%s: %s" % (type(e).__name__, str(e)[:300])}, status_code=500)
    return _dev()


def _drafts(name: str) -> JSONResponse:
    c = data.cached()
    return JSONResponse(drafts.view(name, c.get("lines", []), data.now().date()))


@app.get("/api/drafts")
def api_drafts(series: str = "") -> JSONResponse:
    return _drafts(series)


@app.post("/api/drafts/pick")
def api_drafts_pick(body: Dict = Body(...)) -> JSONResponse:
    drafts.pick(str(body.get("series", "")))
    return _drafts(str(body.get("series", "")))


@app.post("/api/drafts/note")
def api_drafts_note(body: Dict = Body(...)) -> JSONResponse:
    name = str(body.get("series", ""))
    try:
        drafts.save_note(name, str(body.get("date", "")), str(body.get("field", "")), str(body.get("value", "")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _drafts(name)


@app.post("/api/drafts/commentary")
def api_drafts_commentary(body: Dict = Body(...)) -> JSONResponse:
    name = str(body.get("series", ""))
    drafts.save_commentary(name, str(body.get("date", "")), str(body.get("id", "")), str(body.get("label", "")),
                           str(body.get("text", "")), bool(body.get("delete")))
    return _drafts(name)


@app.post("/api/drafts/run")
def api_drafts_run(body: Dict = Body(...)) -> JSONResponse:
    name, kind = str(body.get("series", "")), str(body.get("kind", ""))
    if not claude_api.configured():
        return JSONResponse({"error": "ANTHROPIC_API_KEY isn't set on the Mac mini yet"}, status_code=400)
    if kind == "draft" and not google_api.connected():
        return JSONResponse({"error": "Not signed in to Google"}, status_code=400)
    try:
        if kind == "arc":
            drafts.start_arc(name, data.cached().get("lines", []), data.now().date(), force=bool(body.get("force")))
        else:
            drafts.start(name, str(body.get("date", "")), kind, data.cached().get("lines", []), data.now().date())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _drafts(name)


@app.post("/api/drafts/ask")
def api_drafts_ask(body: Dict = Body(...)) -> JSONResponse:
    name = str(body.get("series", ""))
    if not claude_api.configured():
        return JSONResponse({"error": "ANTHROPIC_API_KEY isn't set on the Mac mini yet"}, status_code=400)
    try:
        drafts.ask(name, str(body.get("date", "")), str(body.get("question", "")), data.cached().get("lines", []),
                   data.now().date())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _drafts(name)


@app.post("/api/drafts/qa")
def api_drafts_qa(body: Dict = Body(...)) -> JSONResponse:
    name = str(body.get("series", ""))
    keep = body.get("keep")
    drafts.qa_set(name, str(body.get("date", "")), str(body.get("id", "")),
                  keep=None if keep is None else bool(keep), delete=bool(body.get("delete")))
    return _drafts(name)


# ---- Finals tab (Danny, Dec 10, 2026): review notes, team comments, synthesis, questions, editor's read ----
def _finals() -> JSONResponse:
    return JSONResponse(finals.view(data.cached().get("lines", []), data.now().date()))


def _finals_series(date: str) -> str:
    return finals._find(data.cached().get("lines", []), data.now().date(), date)["series"]


@app.get("/api/finals")
def api_finals() -> JSONResponse:
    return _finals()


@app.post("/api/finals/review")
def api_finals_review(body: Dict = Body(...)) -> JSONResponse:
    finals.save_review(str(body.get("date", "")), str(body.get("value", "")))
    return _finals()


@app.post("/api/finals/run")
def api_finals_run(body: Dict = Body(...)) -> JSONResponse:
    try:
        finals.start(str(body.get("date", "")), str(body.get("kind", "")), data.cached().get("lines", []), data.now().date())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _finals()


@app.post("/api/finals/ask")
def api_finals_ask(body: Dict = Body(...)) -> JSONResponse:
    if not claude_api.configured():
        return JSONResponse({"error": "ANTHROPIC_API_KEY isn't set on the Mac mini yet"}, status_code=400)
    date = str(body.get("date", ""))
    try:
        drafts.ask(_finals_series(date), date, str(body.get("question", "")), data.cached().get("lines", []),
                   data.now().date())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _finals()


@app.post("/api/finals/qa")
def api_finals_qa(body: Dict = Body(...)) -> JSONResponse:
    date = str(body.get("date", ""))
    try:
        drafts.qa_set(_finals_series(date), date, str(body.get("id", "")), delete=bool(body.get("delete")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _finals()


@app.post("/api/finals/commentary")
def api_finals_commentary(body: Dict = Body(...)) -> JSONResponse:
    date = str(body.get("date", ""))
    try:
        drafts.save_commentary(_finals_series(date), date, str(body.get("id", "")), str(body.get("label", "")),
                               str(body.get("text", "")), delete=bool(body.get("delete")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return _finals()


@app.get("/api/status")
def api_status() -> JSONResponse:
    import subprocess
    import threading
    try:
        commit = subprocess.run(["git", "log", "-1", "--format=%h %ci %s"], cwd=HERE, capture_output=True,
                                text=True, timeout=5).stdout.strip()
    except Exception as e:
        commit = "unknown (%s)" % type(e).__name__
    return JSONResponse({"commit": commit, "threads": sorted(t.name for t in threading.enumerate()),
                         "data": data.status, "google_configured": google_api.configured(),
                         "google_connected": google_api.connected(), "google_account": google_api.account(),
                         "youtube_account": google_api.youtube_account(), "youtube": youtube.status,
                         "access_check": dict(access.stats, on=access.enabled())})


@app.get("/auth/google")
def auth_google():
    if not google_api.configured():
        return PlainTextResponse("Google client ID and secret aren't in .env yet.", status_code=400)
    return RedirectResponse(google_api.auth_url())


@app.get("/auth/youtube")
def auth_youtube():
    """Second sign-in, as the 3Crosses Church YouTube channel, for caption downloads."""
    if not google_api.configured():
        return PlainTextResponse("Google client ID and secret aren't in .env yet.", status_code=400)
    return RedirectResponse(google_api.auth_url("youtube"))


@app.get("/auth/callback")
def auth_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse("<p>Google sign-in was cancelled (%s). <a href='/'>Back</a></p>" % error)
    try:
        youtube_signin = state.startswith("youtube.")
        email = google_api.finish(code, state)
        if youtube_signin:
            import threading
            threading.Thread(target=youtube.run, kwargs={"force": True}, name="youtube-now", daemon=True).start()
            return HTMLResponse("<p>YouTube connected as <b>%s</b>. Transcripts start downloading now; the report doc "
                                "\"Sermon app: YouTube manuscripts\" in your Drive updates as they come in.</p>"
                                "<p><a href='/'>Back to the app</a></p>" % (email or "no channel"))
        data.refresh()
    except Exception as e:
        return HTMLResponse("<p>Sign-in didn't finish: %s</p><p><a href='/auth/google'>Try again</a></p>" % e)
    return RedirectResponse("/?connected=" + (email or "yes"))


STATIC = {"manifest.webmanifest": "application/manifest+json", "icon.svg": "image/svg+xml",
          "apple-touch-icon.png": "image/png", "icon-192.png": "image/png", "icon-512.png": "image/png"}


@app.get("/{name}")
def static_file(name: str):
    if name not in STATIC:
        return PlainTextResponse("Not found", status_code=404)
    return FileResponse(os.path.join(HERE, "static", name), media_type=STATIC[name])
