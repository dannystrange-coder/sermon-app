"""Loads the preaching doc, calendars and #sermon-review, caches them in data/, and builds what the pages show.

Without a Google sign-in the app runs on tests/doc_snapshot.md (the doc as of Nov 30, 2026) and no prep blocks.
"""
import datetime as dt
import json
import os
import threading
import time
from typing import Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

import db
import google_api
import people
import plan
import preaching
import upcoming
import slack
import youtube

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
CACHE = os.path.join(DATA, "cache.json")
TZ = ZoneInfo("America/Los_Angeles") if ZoneInfo else None
DOC_ID = os.environ.get("PREACHING_DOC_ID", "1rtC8msUuR-moONFT_uv7aRxD613eXLLrRIOsJ0FTIig")
PREP_CAL = os.environ.get("PREP_CALENDAR_ID",
                          "c_cab87d0088f48945fe3dd640722f686411a6caaa84d2f566456af3f1c9cbfb34@group.calendar.google.com")
MAIN_CAL = os.environ.get("MAIN_CALENDAR_ID", "primary")
REVIEW_TITLE = os.environ.get("REVIEW_EVENT_TITLE", "Sermon Review")
HORIZON_DAYS = 200
_lock = threading.Lock()
status: Dict = {"last_refresh": None, "error": None, "source": None, "busy_error": None, "slack_error": None}


def now() -> dt.datetime:
    n = dt.datetime.now(TZ) if TZ else dt.datetime.now()
    return n.replace(tzinfo=None)


def _rfc3339(x: dt.datetime) -> str:
    """Local naive time -> '2026-11-30T11:30:00-08:00' (whole seconds, real Pacific offset)."""
    x = x.replace(microsecond=0)
    if TZ:
        return x.replace(tzinfo=TZ).isoformat()
    return x.isoformat() + "-08:00"


def _local(s: str) -> str:
    """Calendar dateTime with offset -> Pacific local time without offset."""
    x = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if x.tzinfo and TZ:
        x = x.astimezone(TZ)
    return x.replace(tzinfo=None).isoformat(timespec="minutes")


def _read_json(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: str, value) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(value, f, indent=1)
    os.replace(tmp, path)


def refresh() -> Dict:
    """Re-read Google, Slack (or the snapshot) and save the cache."""
    with _lock:
        n = now()
        out: Dict = {"fetched": n.isoformat(timespec="seconds")}
        if google_api.configured() and google_api.connected():
            try:
                if upcoming.app_mode():  # the app is the master copy: the doc isn't read
                    lines = upcoming.lines()
                else:
                    lines = preaching.docs_to_lines(google_api.document(DOC_ID))
                    upcoming.capture(lines)
                start = _rfc3339(n - dt.timedelta(days=1))
                end = _rfc3339(n + dt.timedelta(days=HORIZON_DAYS))
                # prep blocks from 4 weeks back, so draft days already spent count toward their batch
                ev = google_api.events(PREP_CAL, _rfc3339(n - dt.timedelta(days=plan.ROUGH_WINDOW_DAYS)), end)
                blocks = [{"title": e.get("summary", "Prep"), "start": _local(e["start"]["dateTime"]),
                           "end": _local(e["end"]["dateTime"]), "id": e.get("id"),
                           "app_title": ((e.get("extendedProperties") or {}).get("private") or {}).get("sermonAppTitle")}
                          for e in ev if "dateTime" in e.get("start", {}) and e.get("status") != "cancelled"]
                rv = google_api.events(MAIN_CAL, _rfc3339(n - dt.timedelta(days=14)), end, q=REVIEW_TITLE)
                reviews = sorted({_local(e["start"]["dateTime"])[:10] for e in rv
                                  if "dateTime" in e.get("start", {}) and e.get("status") != "cancelled"
                                  and REVIEW_TITLE.lower() in (e.get("summary") or "").lower()})
                try:  # free/busy only feeds the "open days" suggestions; never let it block the rest
                    busy = [{"start": _local(b["start"]), "end": _local(b["end"])}
                            for b in google_api.busy(MAIN_CAL, start, end)]
                    status["busy_error"] = None
                except Exception as e:
                    busy = []
                    status["busy_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
                out.update(lines=lines, blocks=blocks, busy=busy, reviews=reviews, source="google")
                status.update(error=None, source="google")
            except Exception as e:
                status["error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
                old = _read_json(CACHE, None)
                if old:
                    return old
                raise
        else:
            with open(os.path.join(HERE, "tests", "doc_snapshot.md")) as f:
                snap = f.read().split("\n")
            if upcoming.app_mode():
                snap = upcoming.lines()
            out.update(lines=snap, blocks=_read_json(os.path.join(DATA, "sample_blocks.json"), []),
                       busy=[], reviews=_read_json(os.path.join(DATA, "sample_reviews.json"), None), source="snapshot")
            status["source"] = "snapshot"
        if slack.configured():
            try:
                out["slack_posts"] = slack.doc_posts()
                status["slack_error"] = None
            except Exception as e:
                status["slack_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
                out["slack_posts"] = (_read_json(CACHE, {}) or {}).get("slack_posts", [])
        _write_json(CACHE, out)
        try:  # the sermon database is rebuilt from verified.json + this doc read; never let it block the app
            status["db"] = {k: v for k, v in db.build(lines=out["lines"]).items() if k != "missing_sundays"}
            status["db_error"] = None
        except Exception as e:
            status["db_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
        status["last_refresh"] = out["fetched"]
        return out


def cached(max_age: int = 300) -> Dict:
    c = _read_json(CACHE, None)
    if c is None:
        return refresh()
    age = (now() - dt.datetime.fromisoformat(c["fetched"])).total_seconds()
    if age > max_age and not _lock.locked():
        threading.Thread(target=_safe_refresh, name="refresh", daemon=True).start()
    return c


def _safe_refresh() -> None:
    try:
        refresh()
    except Exception as e:
        status["error"] = "%s: %s" % (type(e).__name__, str(e)[:300])


def warmer() -> None:
    while True:
        _safe_refresh()
        try:
            sync_calendar()
        except Exception as e:
            status["calendar_sync_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
        if not youtube.status["running"]:  # sermon videos and captions, at most hourly, in its own thread
            threading.Thread(target=_youtube, name="youtube", daemon=True).start()
        time.sleep(300)


def _youtube() -> None:
    try:
        r = youtube.run()
        status["youtube"] = r
        if r.get("fetched"):
            db.build(lines=(_read_json(CACHE, {}) or {}).get("lines"))
    except Exception as e:
        status["youtube_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])


def block_title(b: Dict, by_id: Dict[str, Dict]) -> str:
    """What a prep block is for, as its calendar title."""
    if not b.get("task"):
        return "Sermon Prep"
    ss = [by_id[i] for i in b.get("sermon_ids", []) if i in by_id]
    if b["kind"] == "rough" and b["task"] == "rough:" + b["series"]:
        return "Drafts: " + b["series"]
    if ss:
        x = plan.d(ss[0]["date"])
        word = "Draft" if b["kind"] == "rough" else "Final"
        return "%s: %s %d \u2013 %s" % (word, x.strftime("%b"), x.day, ss[0]["title"])
    return b.get("label") or "Sermon Prep"


def sync_calendar() -> int:
    """Rename Sermon Prep blocks to what the app has them doing ("Drafts: A Praying Life", "Final: Dec 20 – ...").
    Never adds or moves blocks. A block Danny renamed himself (not "Sermon Prep" and not the app's last title)
    is left alone. Returns how many events changed."""
    if not (google_api.configured() and google_api.connected()):
        return 0
    out = build()
    by_id = {s["id"]: s for s in out["mine"]}
    changed = 0
    for b in out["blocks"]:
        if not b.get("id"):
            continue
        cur = b.get("title") or ""
        want = block_title(b, by_id)
        if want == cur:
            if b.get("app_title") != want:  # same as the app's plan: the app keeps this block from now on
                google_api.update_event(PREP_CAL, b["id"], {"extendedProperties": {"private": {"sermonAppTitle": want}}})
                changed += 1
            continue
        if cur != "Sermon Prep" and cur != (b.get("app_title") or ""):
            continue  # Danny's own title
        google_api.update_event(PREP_CAL, b["id"], {"summary": want,
                                                    "extendedProperties": {"private": {"sermonAppTitle": want}}})
        changed += 1
    if changed:
        _safe_refresh()
    status["calendar_sync"] = {"at": now().isoformat(timespec="minutes"), "changed": changed}
    return changed


def guest_reminders(doc: Dict, review_days, posts: Optional[List[Dict]], today: dt.date, horizon: int = 21) -> List[Dict]:
    """Guest sermons whose review is coming: comment by the day before. The doc is the latest link the preacher
    posted in #sermon-review in the 14 days before the review (or the doc's own link)."""
    out = []
    for s in doc["sermons"]:
        day = plan.d(s["date"])
        if s["danny"] or day < today or preaching.unassigned(s["preacher"]):
            continue
        rv = plan.review_of(s, review_days)
        if not rv["date"]:
            continue
        rvd = plan.d(rv["date"])
        due = rvd - dt.timedelta(days=1)
        if not (today <= rvd and (due - today).days <= horizon):
            continue
        link, posted = s.get("link"), None
        lo = time.mktime((rvd - dt.timedelta(days=14)).timetuple())
        hi = time.mktime((rvd + dt.timedelta(days=1)).timetuple())
        for p in (posts or []):
            if lo <= p["ts"] <= hi and people.matches(s["preacher"], p["email"], p["name"]):
                link, posted = p["url"], dt.datetime.fromtimestamp(p["ts"]).date().isoformat()
                break
        name = people.first_name(s["preacher"]) if s["preacher"] else ""
        out.append({"title": s["title"], "preacher": s["preacher"], "who": name, "date": s["date"], "link": link,
                    "posted": posted, "slack": posts is not None, "review": rv["date"],
                    "comment_by": due.isoformat(), "days": (due - today).days})
    return out


# ---- undo for Draft done / Final done (Danny, Dec 14, 2026) ----
UNDO = os.path.join(DATA, "done_undo.json")


def undo_info() -> Dict:
    """{date: {link, draft, what}}: how a Sunday was before its last Draft done / Final done."""
    try:
        with open(UNDO) as f:
            return json.load(f)
    except Exception:
        return {}


def save_undo(date: str, prev: Optional[Dict]) -> None:
    x = undo_info()
    if prev is None:
        x.pop(date, None)
    else:
        x[date] = prev
    os.makedirs(DATA, exist_ok=True)
    with open(UNDO, "w") as f:
        json.dump(x, f, indent=1)


# ---- new due dates for past-due work (Danny, Dec 14, 2026: "I have to tell you the due date") ----
NEW_DUES = os.path.join(DATA, "new_dues.json")


def new_dues() -> Dict[str, str]:
    """{task key ("rough:<series>"): YYYY-MM-DD}: the due date Danny set after the first one passed."""
    try:
        with open(NEW_DUES) as f:
            return json.load(f)
    except Exception:
        return {}


def set_new_due(key: str, date: str) -> None:
    x = new_dues()
    if date:
        x[key] = date
    else:
        x.pop(key, None)
    os.makedirs(DATA, exist_ok=True)
    with open(NEW_DUES, "w") as f:
        json.dump(x, f, indent=1)


# ---- answers to review questions (Danny, Dec 14, 2026) ----
REVIEW_ANSWERS = os.path.join(DATA, "review_answers.json")


def review_answers() -> Dict[str, str]:
    """{sermon date: "none" or the review date}: Danny's answers to "Is there a sermon review?" in the app."""
    try:
        with open(REVIEW_ANSWERS) as f:
            return json.load(f)
    except Exception:
        return {}


def answer_review(date: str, review: str) -> None:
    """review = "none", a date (YYYY-MM-DD), or "" to clear the answer."""
    x = review_answers()
    if review:
        x[date] = review
    else:
        x.pop(date, None)
    os.makedirs(DATA, exist_ok=True)
    with open(REVIEW_ANSWERS, "w") as f:
        json.dump(x, f, indent=1)


# ---- upload my draft to the sermon review team (Danny, Dec 3, 2026) ----
# Once the review before his sermon's is over and his draft is written (link with [DRAFT]), This week shows
# "Upload draft to sermon review team" with a button that copies a message (title, passage, link) and opens
# #sermon-review in Slack; he pastes and sends. Tapping it records the date in data/review_posts.json.
REVIEW_POSTS = os.path.join(DATA, "review_posts.json")
SLACK_REVIEW_URL = os.environ.get("SLACK_REVIEW_URL", "https://3crosseshub.slack.com/archives/C01JFGKTRDZ")


def _posts_sent() -> Dict:
    try:
        with open(REVIEW_POSTS) as f:
            return json.load(f)
    except Exception:
        return {}


def mark_review_post(date: str, sent: bool) -> None:
    dt.date.fromisoformat(date)
    x = _posts_sent()
    if sent:
        x[date] = now().date().isoformat()
    else:
        x.pop(date, None)
    os.makedirs(DATA, exist_ok=True)
    with open(REVIEW_POSTS, "w") as f:
        json.dump(x, f, indent=1)


def _long(x: dt.date) -> str:
    return "%s, %s %d" % (x.strftime("%A"), x.strftime("%B"), x.day)


def review_uploads(dl: List[Dict], today: dt.date) -> List[Dict]:
    sent = _posts_sent()
    out = []
    for s in dl:
        if s["stage"] != "rough" or not s.get("review") or not s.get("link"):
            continue
        rvd = plan.d(s["review"])
        if not (rvd - dt.timedelta(days=6) <= today <= rvd):  # after the previous week's review, through this one
            continue
        day = plan.d(s["date"])
        notes = rvd - dt.timedelta(days=1)
        msg = "Here's my draft for %s: %s%s. Notes by %s, please.\n%s" % (
            _long(day), s["title"], (" (%s)" % s["passage"]) if s.get("passage") else "", _long(notes), s["link"])
        out.append({"date": s["date"], "title": s["title"], "passage": s.get("passage", ""), "link": s["link"],
                    "review": s["review"], "message": msg, "slack_url": SLACK_REVIEW_URL, "sent": sent.get(s["date"])})
    return out


PREP_HOURS = {0: (9, 15), 2: (10, 16), 3: (9, 15)}  # Danny's usual blocks: Mon 9-3, Wed 10-4, Thu 9-3


def add_block(day: str) -> None:
    """Add a 6-hour 'Sermon Prep' block on the Sermon Prep calendar (Danny tapped Add on Runway)."""
    x = dt.date.fromisoformat(day)
    h0, h1 = PREP_HOURS.get(x.weekday(), (9, 15))
    google_api.create_event(PREP_CAL, "Sermon Prep", _rfc3339(dt.datetime.combine(x, dt.time(h0))),
                            _rfc3339(dt.datetime.combine(x, dt.time(h1))))
    refresh()


def build() -> Dict:
    c = cached()
    n = now()
    doc = preaching.parse(c["lines"], n.date())
    review_days = set(c["reviews"]) if c.get("reviews") is not None else None
    dl = plan.deadlines(doc, n.date(), review_days, review_answers())
    tl = plan.tasks(dl, n, new_dues())
    sched = plan.plan_schedule(tl, c.get("blocks", []), n)
    nx = plan.next_series(doc, n)
    if nx:
        plan.cover_next(sched, nx, n)
    short = [s for s in sched["status"] if not s["ok"]]
    sugg = plan.suggest_days(short, c.get("busy", []), c.get("blocks", []), n)
    for s in sched["status"]:
        s["suggest"] = sugg.get(s["key"], [])
    plan.attach_schedule(dl, sched)
    guests = guest_reminders(doc, review_days, c.get("slack_posts"), n.date())
    sundays = []
    for s in doc["sermons"]:
        if plan.d(s["date"]) >= n.date() - dt.timedelta(days=7):
            sundays.append(dict(s, who=people.first_name(s["preacher"]),
                                stage=plan.stage_of(s, n.date()) if s["danny"] else None))
    return {"now": n.isoformat(timespec="minutes"), "source": c.get("source"), "fetched": c.get("fetched"),
            "sundays": sundays, "mine": dl, "undo": {k: v.get("what") for k, v in undo_info().items()}, "series": plan.series_view(doc, dl, sched),
            "blocks": sched["blocks"], "alerts": plan.alerts(dl, sched, n),
            "week": plan.week_view(sched, dl, guests, n), "guests": guests,
            "uploads": review_uploads(dl, n.date()),
            "speakers": [{"name": p["name"], "tag": p["aliases"][0], "kind": p["kind"]} for p in people.all_people()],
            "slack": {"configured": slack.configured(), "error": status.get("slack_error")},
            "stages": plan.STAGE_LABEL,
            "master": upcoming.load()["mode"], "series_names": upcoming.series_names()}
