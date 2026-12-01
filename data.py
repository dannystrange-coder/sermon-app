"""Loads the preaching doc, calendars and #sermon-review, caches them in data/, and builds what the pages show.

Without a Google sign-in the app runs on tests/doc_snapshot.md (the doc as of Nov 30, 2026) and no prep blocks.
"""
import datetime as dt
import json
import re
import os
import threading
import time
from typing import Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

import google_api
import people
import plan
import preaching
import slack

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
                lines = preaching.docs_to_lines(google_api.document(DOC_ID))
                start = _rfc3339(n - dt.timedelta(days=1))
                end = _rfc3339(n + dt.timedelta(days=HORIZON_DAYS))
                ev = google_api.events(PREP_CAL, start, end)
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
                out.update(lines=f.read().split("\n"), blocks=_read_json(os.path.join(DATA, "sample_blocks.json"), []),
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
        time.sleep(300)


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
        if cur != "Sermon Prep" and cur != (b.get("app_title") or ""):
            continue  # Danny's own title
        want = block_title(b, by_id)
        if want == cur:
            continue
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
        if s["danny"] or day < today:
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


PREP_HOURS = {0: (9, 15), 2: (10, 16), 3: (9, 15)}  # Danny's usual blocks: Mon 9-3, Wed 10-4, Thu 9-3


def add_block(day: str) -> None:
    """Add a 6-hour 'Sermon Prep' block on the Sermon Prep calendar (Danny tapped Add on Runway)."""
    x = dt.date.fromisoformat(day)
    h0, h1 = PREP_HOURS.get(x.weekday(), (9, 15))
    google_api.create_event(PREP_CAL, "Sermon Prep", _rfc3339(dt.datetime.combine(x, dt.time(h0))),
                            _rfc3339(dt.datetime.combine(x, dt.time(h1))))
    refresh()


def add_planned(doc: Dict, today: dt.date, horizon_end: dt.date) -> None:
    """Danny's Sundays from Devotional plans that aren't in the preaching doc yet (Danny, Nov 30, 2026: flag a
    series coming up with no prep time blocked, even before it's published). A series counts once its last
    Sunday is inside the calendar window, so blocks past the window never read as missing. Sundays with no
    title or passage, "no sermon" Sundays, other preachers' Sundays and dates already in the doc are left out."""
    import devotional  # local: devotional imports people/claude_api, keep data importable without it
    import publish
    try:
        plans = devotional.all_plans()["plans"]
    except Exception:
        return
    taken = {s["date"] for s in doc["sermons"]}
    for p in plans:
        sections = p.get("sections") or {}
        groups: List[Dict] = []  # one per series name; standalones share "Standalone"
        head = None
        for x in p.get("items") or []:
            if x["kind"] == "heading":
                head = x["title"]
                continue
            if x.get("standalone"):
                key, name = "standalone:" + x["date"], "Standalone"
            else:
                key, name = head or p["name"], publish._series_name(head or p["name"])
            if (sections.get(key) or {}).get("status") == "published":
                continue
            if x["date"] in taken or plan.d(x["date"]) < today:
                continue
            if not (x.get("title") or x.get("passage")) or "no sermon" in (x.get("title") or "").lower():
                continue
            if x.get("preacher") and not preaching.is_danny(x["preacher"]):
                continue
            passage = ("%s %s" % (p["name"], x["passage"])) if x.get("passage") else ""
            title = x.get("title") or passage
            s = {"title": title, "passage": passage, "date": x["date"], "preacher": "Danny", "danny": True,
                 "tags": list(x.get("labels") or []), "draft": False, "link": None, "description": "",
                 "series": name, "planned": True,
                 "special": bool(x.get("standalone")) or any(k in title.lower() for k in ("celebrate new life", "easter", "christmas")),
                 "id": x["date"] + "-" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]}
            g = next((y for y in groups if y["name"] == name), None)
            if g is None:
                g = {"name": name, "sermons": [], "planned": True}
                groups.append(g)
            g["sermons"].append(s)
        for g in groups:
            inside = [x for x in g["sermons"] if plan.turn_in(plan.d(x["date"])).date() <= horizon_end]
            if g["name"] == "Standalone":
                g["sermons"] = inside  # each standalone is its own job
            elif len(inside) < len(g["sermons"]):
                continue  # a series counts once all of it is inside the window
            if not g["sermons"]:
                continue
            g["start"] = g["sermons"][0]["date"]
            doc["series"].append(g)
            doc["sermons"].extend(g["sermons"])
    doc["sermons"].sort(key=lambda s: s["date"])


def build() -> Dict:
    c = cached()
    n = now()
    doc = preaching.parse(c["lines"], n.date())
    add_planned(doc, n.date(), n.date() + dt.timedelta(days=HORIZON_DAYS))
    review_days = set(c["reviews"]) if c.get("reviews") is not None else None
    dl = plan.deadlines(doc, n.date(), review_days)
    tl = plan.tasks(dl, n)
    sched = plan.plan_schedule(tl, c.get("blocks", []), n)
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
            "sundays": sundays, "mine": dl, "series": plan.series_view(doc, dl, sched),
            "blocks": sched["blocks"], "alerts": plan.alerts(dl, sched, n),
            "week": plan.week_view(sched, dl, guests, n), "guests": guests,
            "slack": {"configured": slack.configured(), "error": status.get("slack_error")},
            "stages": plan.STAGE_LABEL}
