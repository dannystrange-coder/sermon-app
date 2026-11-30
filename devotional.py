"""Devotional stage: a book's passage outline, Danny's notes on each passage, and a series-planning conversation.

Stored in data/devotional.json on the Mac mini. Every save also rewrites a Google Doc copy of the notes
("<Book> devotional notes", in Danny's Drive) so nothing lives only on the Mac mini.
"""
import datetime as dt
import json
import os
import re
import threading
from typing import Dict, List, Optional

import claude_api
import google_api

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(HERE, "data", "devotional.json")
_lock = threading.Lock()
REF_RE = re.compile(r"^\s*(?:\d+[.)]\s*)?((?:[1-3]\s)?[A-Z][a-z]+\.?\s+\d+(?::\d+)?(?:\s*[-–—]\s*\d+(?::\d+)?)?(?:\s*;\s*\d+(?::\d+)?(?:\s*[-–—]\s*\d+(?::\d+)?)?)*)\s*[|:\-–—]?\s*(.*)$")


def _load() -> Dict:
    try:
        with open(STORE) as f:
            return json.load(f)
    except Exception:
        return {"plans": []}


def _save(d: Dict) -> None:
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, STORE)


def all_plans() -> Dict:
    return _load()


def parse_outline(text: str) -> List[Dict]:
    """One passage per line: 'Mark 1:1-13 The beginning' or 'Mark 1:1–13 | The beginning'."""
    out = []
    for line in text.splitlines():
        line = line.strip().lstrip("*-• ").strip()
        if not line:
            continue
        m = REF_RE.match(line)
        if m:
            out.append({"ref": m.group(1).strip(), "title": m.group(2).strip(" |-–—:"), "note": "", "updated": None})
        else:
            out.append({"ref": "", "title": line, "note": "", "updated": None, "heading": True})
    return out


def set_outline(name: str, text: str) -> Dict:
    with _lock:
        d = _load()
        new = parse_outline(text)
        plan = next((p for p in d["plans"] if p["name"].lower() == name.lower()), None)
        if plan:  # keep notes already written for the same passages
            old = {x["ref"]: x for x in plan["passages"] if x.get("ref")}
            for x in new:
                if x.get("ref") in old:
                    x["note"], x["updated"] = old[x["ref"]]["note"], old[x["ref"]]["updated"]
            plan["passages"] = new
        else:
            plan = {"name": name, "passages": new, "chat": [], "doc_id": None}
            d["plans"].append(plan)
        _save(d)
    _mirror_later(name)
    return plan


def save_note(name: str, idx: int, text: str) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        plan["passages"][idx]["note"] = text.strip()
        plan["passages"][idx]["updated"] = dt.datetime.now().isoformat(timespec="minutes")
        _save(d)
    _mirror_later(name)
    return plan


def _context(plan: Dict, preaching_lines: List[str]) -> str:
    notes = []
    for x in plan["passages"]:
        if x.get("heading"):
            notes.append("\n## " + x["title"])
        else:
            notes.append("- %s %s\n  Notes: %s" % (x["ref"], x["title"], x["note"] or "(none yet)"))
    upcoming = "\n".join(l for l in preaching_lines if l.strip())[-6000:]
    return ("Book: %s\n\nDanny's passage outline and devotional notes:\n%s\n\n"
            "The end of the Upcoming Preaching Series doc (how his series lines are written, and the dates "
            "already set):\n%s" % (plan["name"], "\n".join(notes), upcoming))


SERIES_TASK = """Stage: devotional and series development. Danny reads one passage a day for 20 minutes and writes a paragraph or two. When a stretch is done he turns it into miniseries with dates and puts them in the Upcoming Preaching Series doc.
Your job here: help him see the shape of the book from his own notes and plan the miniseries: where each one breaks, what each sermon's passage is, a working title, and dates.
Dates: Sundays only, following on from the last dated line in the preaching doc. Leave room for special Sundays he names. Ask before assuming who preaches; default every sermon to [Danny] only if he says so.
When he asks for doc lines, write them exactly in his format, one per line:
1. Title | Passage | Month D, YYYY [Preacher]
with a #### heading line for each miniseries. Nothing else around them."""


def chat(name: str, message: str, preaching_lines: List[str]) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        history = plan.get("chat", [])[-30:]
    msgs = [{"role": m["role"], "content": m["text"]} for m in history] + [{"role": "user", "content": message}]
    system = claude_api.DANNY_RULES + "\n\n" + SERIES_TASK + "\n\n" + _context(plan, preaching_lines)
    reply = claude_api.chat(system, msgs)
    now = dt.datetime.now().isoformat(timespec="minutes")
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        plan.setdefault("chat", []).extend([{"role": "user", "text": message, "at": now},
                                            {"role": "assistant", "text": reply, "at": now}])
        _save(d)
    return plan


def clear_chat(name: str) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        plan["chat"] = []
        _save(d)
    return plan


# ---- Google Doc copy of the notes ----
def _mirror_later(name: str) -> None:
    threading.Thread(target=_mirror, args=(name,), name="mirror", daemon=True).start()


def _mirror(name: str) -> None:
    if not (google_api.configured() and google_api.connected()):
        return
    try:
        with _lock:
            d = _load()
            plan = next(p for p in d["plans"] if p["name"] == name)
            doc_id: Optional[str] = plan.get("doc_id")
        lines = ["%s devotional notes" % name, ""]
        for x in plan["passages"]:
            if x.get("heading"):
                lines += [x["title"], ""]
                continue
            lines.append("%s %s" % (x["ref"], x["title"]))
            lines.append(x["note"] or "")
            lines.append("")
        text = "\n".join(lines)
        if not doc_id:
            doc_id = google_api.post("https://docs.googleapis.com/v1/documents",
                                     {"title": "%s devotional notes" % name})["documentId"]
            with _lock:
                d = _load()
                next(p for p in d["plans"] if p["name"] == name)["doc_id"] = doc_id
                _save(d)
        doc = google_api.document(doc_id)
        end = doc["body"]["content"][-1]["endIndex"]
        reqs = []
        if end > 2:
            reqs.append({"deleteContentRange": {"range": {"startIndex": 1, "endIndex": end - 1}}})
        reqs.append({"insertText": {"location": {"index": 1}, "text": text}})
        google_api.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id, {"requests": reqs})
    except Exception as e:  # the app copy is still saved; the doc catches up on the next save
        print("devotional mirror failed: %s" % e)
