"""Loads the preaching doc and calendars, caches them in data/, and builds what the pages show.

Without a Google sign-in the app runs on tests/doc_snapshot.md (the doc as of Nov 30, 2026) and no prep blocks.
"""
import datetime as dt
import json
import os
import threading
import time
from typing import Dict, List

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

import google_api
import plan
import preaching

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
CACHE = os.path.join(DATA, "cache.json")
PROGRESS = os.path.join(DATA, "progress.json")
TZ = ZoneInfo("America/Los_Angeles") if ZoneInfo else None
DOC_ID = os.environ.get("PREACHING_DOC_ID", "1rtC8msUuR-moONFT_uv7aRxD613eXLLrRIOsJ0FTIig")
PREP_CAL = os.environ.get("PREP_CALENDAR_ID",
                          "c_cab87d0088f48945fe3dd640722f686411a6caaa84d2f566456af3f1c9cbfb34@group.calendar.google.com")
MAIN_CAL = os.environ.get("MAIN_CALENDAR_ID", "primary")
HORIZON_DAYS = 200
_lock = threading.Lock()
status: Dict = {"last_refresh": None, "error": None, "source": None}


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
    """Re-read Google (or the snapshot) and save the cache."""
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
                           "end": _local(e["end"]["dateTime"])}
                          for e in ev if "dateTime" in e.get("start", {}) and e.get("status") != "cancelled"]
                try:  # free/busy only feeds the "open days" suggestions; never let it block the rest
                    busy = [{"start": _local(b["start"]), "end": _local(b["end"])}
                            for b in google_api.busy(MAIN_CAL, start, end)]
                except Exception as e:
                    busy = []
                    status["busy_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
                out.update(lines=lines, blocks=blocks, busy=busy, source="google")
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
                           busy=[], source="snapshot")
            status["source"] = "snapshot"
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
        time.sleep(300)


def progress() -> Dict:
    return _read_json(PROGRESS, {})


def set_stage(sermon_id: str, stage: str) -> None:
    if stage not in plan.STAGES and stage != "auto":
        raise ValueError("unknown stage")
    p = progress()
    if stage == "auto":
        p.pop(sermon_id, None)
    else:
        p[sermon_id] = stage
    _write_json(PROGRESS, p)


def build() -> Dict:
    c = cached()
    n = now()
    doc = preaching.parse(c["lines"], n.date())
    prog = progress()
    dl = plan.deadlines(doc, prog, n.date())
    tl = plan.tasks(dl, n)
    sched = plan.plan_schedule(tl, c.get("blocks", []), n)
    short = [s for s in sched["status"] if not s["ok"]]
    sugg = plan.suggest_days(short, c.get("busy", []), c.get("blocks", []), n)
    for s in sched["status"]:
        s["suggest"] = sugg.get(s["key"], [])
    guests = plan.guest_reminders(doc, n.date())
    sundays = []
    for s in doc["sermons"]:
        if plan.d(s["date"]) >= n.date() - dt.timedelta(days=7):
            sundays.append(dict(s, stage=plan.stage_of(s, prog, n.date()) if s["danny"] else None))
    return {"now": n.isoformat(timespec="minutes"), "source": c.get("source"), "fetched": c.get("fetched"),
            "sundays": sundays, "series": [{"name": x["name"], "start": x["start"]} for x in doc["series"]],
            "mine": dl, "runway": sched["status"], "blocks": sched["blocks"],
            "weeks": plan.weeks(sched["blocks"], sched["status"], n),
            "today": plan.today_view(sched, dl, guests, n), "guests": guests,
            "short_count": len(short), "stages": plan.STAGE_LABEL}
