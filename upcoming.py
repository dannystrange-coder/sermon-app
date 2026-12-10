"""The app's own copy of the upcoming schedule (Danny, Dec 3, 2026: step 3 of retiring the Upcoming Preaching
Series doc).

data/upcoming.json = {"mode": "doc" | "app", "series": [{"name", "sermons": [{date, title, passage, preacher,
tags, link, draft}]}], "switched": iso time}. Intros and descriptions live in synopses.py.

- mode "doc" (until Danny switches): every doc read is copied in here, so the copy always matches the doc.
- mode "app": the app is the master. The doc isn't read any more; data.refresh() uses lines() (this copy
  rendered back into the doc's line format), so every part of the app that reads "lines" keeps working.
  Edits change this copy first; line-level changes (preacher, title, passage, labels, intro, description) are
  still pushed into the doc while it exists, best effort.
"""
import datetime as dt
import json
import os
import threading
from typing import Dict, List, Optional

import preaching
import synopses

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "upcoming.json")
_lock = threading.RLock()


def load() -> Dict:
    if os.path.exists(PATH):
        with open(PATH) as f:
            d = json.load(f)
    else:
        d = {}
    d.setdefault("mode", "doc")
    d.setdefault("series", [])
    return d


def save(d: Dict) -> None:
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, PATH)


def app_mode() -> bool:
    return load()["mode"] == "app"


def _record(s: Dict) -> Dict:
    return {"date": s["date"], "title": s.get("title", ""), "passage": s.get("passage", ""),
            "preacher": s.get("preacher", "") or "?",
            "tags": [t for t in s.get("tags", []) if t.strip() and t.strip().upper() != "DRAFT"],
            "link": s.get("link") or "", "draft": bool(s.get("draft"))}


def capture(lines: List[str]) -> None:
    """mode doc: copy the doc's upcoming part in."""
    with _lock:
        d = load()
        if d["mode"] != "doc":
            return
        parsed = preaching.parse(lines, dt.date.today())
        if not parsed["sermons"]:
            return  # an empty read is never copied over a good one
        new = [{"name": g["name"], "sermons": [_record(s) for s in g["sermons"]]} for g in parsed["series"]]
        if new != d["series"]:
            d["series"] = new
            save(d)


# --- the copy rendered back into the doc's line format -------------------------------------------------------

def _date_text(iso: str) -> str:
    x = dt.date.fromisoformat(iso)
    return "%s %d, %d" % (preaching.MONTHS[x.month - 1], x.day, x.year)


def sermon_line(s: Dict) -> str:
    title = s.get("title") or "Untitled"
    if s.get("link"):
        title = "[%s](%s)" % (title, s["link"])
    if s.get("draft"):
        title += " [DRAFT]"
    tags = "".join(" [%s]" % t for t in s.get("tags", []))
    return "%s | %s | %s [%s]%s" % (title, s.get("passage", ""), _date_text(s["date"]), s.get("preacher") or "?", tags)


def lines(d: Optional[Dict] = None) -> List[str]:
    d = d or load()
    syn = synopses.load()
    out = ["### UPCOMING SERIES"]
    for g in d["series"]:
        if g["name"] != "Standalone" or out[-1] != "### UPCOMING SERIES":
            out.append("#### " + g["name"])
            out += ["    " + p for p in syn["series"].get(g["name"], [])]
        for s in sorted(g["sermons"], key=lambda x: x["date"]):
            out.append(sermon_line(s))
            out += ["    " + p for p in syn["sermons"].get(s["date"], [])]
        out.append("")
    out.append("### PAST SERIES")
    return out


# --- edits (mode app) ----------------------------------------------------------------------------------------

def find(d: Dict, date: str):
    for g in d["series"]:
        for s in g["sermons"]:
            if s["date"] == date:
                return g, s
    return None, None


def series_names(d: Optional[Dict] = None) -> List[str]:
    return [g["name"] for g in (d or load())["series"]]


def _place(d: Dict, name: str, s: Dict) -> None:
    """Put a sermon in series `name` (made if new, placed by date). A standalone (Danny, Dec 10, 2026: Easter isn't
    part of a series) gets its own "Standalone" group in date order; _tidy merges standalones that end up next to
    each other."""
    g = None if name == "Standalone" else next((x for x in d["series"] if x["name"] == name), None)
    if not g:
        g = {"name": name, "sermons": []}
        i = 0
        while i < len(d["series"]) and min([x["date"] for x in d["series"][i]["sermons"]] or ["9999"]) <= s["date"]:
            i += 1
        d["series"].insert(i, g)
    g["sermons"].append(s)
    g["sermons"].sort(key=lambda x: x["date"])


def _tidy(d: Dict) -> None:
    out = []
    for g in d["series"]:
        if not g["sermons"]:
            continue
        if out and g["name"] == "Standalone" and out[-1]["name"] == "Standalone":
            out[-1]["sermons"] = sorted(out[-1]["sermons"] + g["sermons"], key=lambda x: x["date"])
            continue
        out.append(g)
    d["series"] = out


def edit(date: str, fields: Dict) -> Dict:
    """fields: any of new_date, title, passage, preacher, tags, link, draft, series. -> the sermon after."""
    with _lock:
        d = load()
        g, s = find(d, date)
        if not s:
            raise ValueError("No Sunday on %s." % date)
        new_date = fields.get("new_date") or date
        dt.date.fromisoformat(new_date)
        if new_date != date and find(d, new_date)[1]:
            raise ValueError("%s already has a sermon." % _date_text(new_date))
        for k in ("title", "passage", "preacher", "link"):
            if k in fields and fields[k] is not None:
                s[k] = str(fields[k]).strip()
        if not s.get("preacher"):
            s["preacher"] = "?"
        if fields.get("tags") is not None:
            s["tags"] = [str(t).strip() for t in fields["tags"] if str(t).strip() and str(t).strip().upper() != "DRAFT"]
        if fields.get("draft") is not None:
            s["draft"] = bool(fields["draft"])
        s["date"] = new_date
        name = (fields.get("series") or "").strip() or g["name"]
        if name != g["name"] or new_date != date:
            g["sermons"].remove(s)
            _place(d, name, s)
        _tidy(d)
        save(d)
    if new_date != date:
        synopses.move_sermon(date, new_date)
    return s


def add(fields: Dict) -> Dict:
    with _lock:
        d = load()
        date = fields.get("date") or ""
        dt.date.fromisoformat(date)
        if find(d, date)[1]:
            raise ValueError("%s already has a sermon." % _date_text(date))
        s = _record({"date": date, "title": fields.get("title", ""), "passage": fields.get("passage", ""),
                     "preacher": fields.get("preacher") or "?", "tags": fields.get("tags") or [],
                     "link": fields.get("link", ""), "draft": fields.get("draft", False)})
        _place(d, (fields.get("series") or "").strip() or "Standalone", s)
        save(d)
        return s


def delete(date: str) -> None:
    with _lock:
        d = load()
        g, s = find(d, date)
        if not s:
            raise ValueError("No Sunday on %s." % date)
        g["sermons"].remove(s)
        _tidy(d)
        save(d)


def rename_series(old: str, new: str) -> None:
    new = new.strip()
    with _lock:
        d = load()
        g = next((x for x in d["series"] if x["name"] == old), None)
        if not g or not new:
            raise ValueError("No series named %s." % old)
        if any(x["name"] == new for x in d["series"] if x is not g):
            raise ValueError("There's already a series named %s." % new)
        g["name"] = new
        save(d)
    synopses.rename_series(old, new)


def insert_block(block: str) -> List[str]:
    """Publish in mode app: a doc block (#### heading, intro, numbered Sunday lines with descriptions) goes into
    the copy. Sundays on the same dates are replaced. -> the dates added."""
    blines = ["### UPCOMING SERIES"] + block.split("\n") + ["### PAST SERIES"]
    parsed = preaching.parse(blines, dt.date.today())
    extras = synopses.doc_extras(blines)
    dates = []
    with _lock:
        d = load()
        for g in parsed["series"]:
            for s in g["sermons"]:
                og, old = find(d, s["date"])
                if old:
                    og["sermons"].remove(old)
                _place(d, g["name"], _record(s))
                dates.append(s["date"])
        _tidy(d)
        save(d)
    for name, ps in extras["series"].items():
        if ps:
            synopses.put("series", name, ps)
    for date, ps in extras["sermons"].items():
        if ps:
            synopses.put("sermon", date, ps)
    return dates


def switch(mode: str) -> Dict:
    with _lock:
        d = load()
        if mode not in ("doc", "app"):
            raise ValueError("mode is doc or app")
        if mode == "app" and not d["series"]:
            raise ValueError("The app has no copy of the schedule yet.")
        d["mode"] = mode
        d["switched"] = dt.datetime.now().isoformat(timespec="seconds")
        save(d)
        return d
