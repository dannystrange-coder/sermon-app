"""Draft wizard (Danny, Dec 1, 2026): the steps from a published series to rough-draft Google Docs.

One series at a time; Danny's sermons in it are keyed by date. Steps:
  1 commentaries   paste the passage text and commentaries (label + text) per sermon
  2 resources      Claude searches the web for conservative evangelical resources per passage
  3 briefs         Claude writes a 1-2 page study brief per passage
  4 teaching       Danny's teaching notes (plot: structure, argument, what he's teaching)
  5 arc            Danny's note on the arc of the whole series
  6 theme          what it's about, what he's asserting
  7 character      primary listener + two secondary; before and after
  8 goals          one communication strategy, one homiletic goal for the series
  9 onepage        Claude's one-page brief per sermon (printable)
 10 walkthrough    Danny's summary after walking each text
 11 draft          Claude writes a rough-draft outline into a new Google Doc in his manuscript layout;
                   communication strategy in the footer, homiletic goal highlighted where it's woven in

Stored in data/drafts.json on the Mac mini. Every save of Danny's notes rewrites a Google Doc copy
("<Series>: draft notes") so his notes never live only on the Mac mini (commentaries aren't copied).
Claude work runs in background threads; the page polls while a job is working.
"""
import datetime as dt
import json
import os
import re
import threading
import uuid
from typing import Dict, List, Optional

import claude_api
import google_api
import preaching

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(HERE, "data", "drafts.json")
_lock = threading.Lock()
_running = set()  # (series, date, kind) jobs alive in this process

SERMON_NOTES = ("passage_text", "teaching", "theme", "character", "walkthrough")
SERIES_NOTES = ("arc", "comm", "homiletic")
KINDS = ("resources", "brief", "onepage", "draft")


# ---- storage ----
def _load() -> Dict:
    try:
        with open(STORE) as f:
            return json.load(f)
    except Exception:
        return {"series": {}}


def _save(d: Dict) -> None:
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, STORE)


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="minutes")


def _series(d: Dict, name: str) -> Dict:
    s = d.setdefault("series", {}).setdefault(name, {})
    s.setdefault("sermons", {})
    for k in SERIES_NOTES:
        s.setdefault(k, "")
    return s


def _sermon(s: Dict, date: str) -> Dict:
    x = s["sermons"].setdefault(date, {})
    x.setdefault("commentaries", [])
    x.setdefault("jobs", {})
    for k in SERMON_NOTES:
        x.setdefault(k, "")
    return x


# ---- the preaching doc: Danny's series and what the doc already says about each sermon ----
def _clean(raw: str) -> str:
    t = preaching._clean(raw).strip()
    if t.startswith("<!--"):
        return ""
    return re.sub(r"^(\d+\.|[-•])\s+", "", t)


def doc_series(lines: List[str], today: dt.date) -> List[Dict]:
    """Series in the doc with an upcoming Danny sermon (not CNL/Easter/Christmas), with the doc's text."""
    doc = preaching.parse(lines, today)
    out = []
    for ser in doc["series"]:
        mine = [s for s in ser["sermons"] if s["danny"] and not s["special"] and dt.date.fromisoformat(s["date"]) >= today]
        if not mine:
            continue
        out.append({"name": ser["name"], "start": ser["start"],
                    "sermons": [{"date": s["date"], "title": s["title"], "passage": s["passage"], "link": s["link"],
                                 "draft": s["draft"], "id": s["id"]} for s in mine],
                    "all": [{"date": s["date"], "title": s["title"], "passage": s["passage"],
                             "preacher": s["preacher"], "danny": s["danny"]} for s in ser["sermons"]]})
    _attach_doc_text(lines, today, out)
    return out


def _attach_doc_text(lines: List[str], today: dt.date, series: List[Dict]) -> None:
    """The doc's series intro and the lines under each of Danny's sermons (description, assertion, outline)."""
    by_name = {x["name"]: x for x in series}
    cur, intro_for, sermon_for = None, None, None
    texts: Dict[str, List[str]] = {}
    intros: Dict[str, List[str]] = {}
    for raw in lines:
        if raw.lstrip().startswith("#"):
            name = preaching._clean(raw).strip().lstrip("#").strip()
            if "PAST SERIES" in name.upper():
                break
            cur = by_name.get(name)
            intro_for, sermon_for = (name if cur else None), None
            continue
        s = preaching.parse_line(raw, today)
        if s:
            intro_for = None
            sermon_for = s["date"] if cur and any(x["date"] == s["date"] for x in cur["sermons"]) else None
            continue
        t = _clean(raw)
        if not t:
            continue
        if sermon_for:
            texts.setdefault(sermon_for, []).append(t)
        elif intro_for:
            intros.setdefault(intro_for, []).append(t)
    for x in series:
        x["intro"] = "\n".join(intros.get(x["name"], []))[:4000]
        for s in x["sermons"]:
            s["doc_text"] = "\n".join(texts.get(s["date"], []))[:6000]


# ---- what the page gets ----
def view(name: str, lines: List[str], today: dt.date) -> Dict:
    series = doc_series(lines, today)
    names = [x["name"] for x in series]
    with _lock:
        d = _load()
        if name not in names:
            # default: the first series with a sermon not drafted yet (no manuscript link in the doc)
            todo = [x["name"] for x in series if any(not s["link"] for s in x["sermons"])]
            name = d.get("current") if d.get("current") in names else (todo or names or [""])[0]
        cur = next((x for x in series if x["name"] == name), None)
        store = _series(d, name) if cur else {}
        if cur:
            for s in cur["sermons"]:
                x = _sermon(store, s["date"])
                for kind, j in x["jobs"].items():  # a job that died with an app restart
                    if j.get("status") == "working" and (name, s["date"], kind) not in _running:
                        j.update(status="error", error="Stopped when the app restarted. Try again.")
            _save(d)
    return {"series_list": [{"name": x["name"], "start": x["start"], "count": len(x["sermons"])} for x in series],
            "current": cur, "store": store, "claude": claude_api.configured(), "google": google_api.connected()}


def pick(name: str) -> None:
    with _lock:
        d = _load()
        d["current"] = name
        _save(d)


def save_note(name: str, date: str, field: str, value: str) -> None:
    with _lock:
        d = _load()
        s = _series(d, name)
        if date:
            if field not in SERMON_NOTES:
                raise ValueError("unknown field")
            x = _sermon(s, date)
            x[field] = value
            x.setdefault("saved", {})[field] = _now()
        else:
            if field not in SERIES_NOTES:
                raise ValueError("unknown field")
            s[field] = value
            s.setdefault("saved", {})[field] = _now()
        _save(d)
    _mirror_later(name)


def save_commentary(name: str, date: str, cid: str, label: str, text: str, delete: bool = False) -> None:
    with _lock:
        d = _load()
        x = _sermon(_series(d, name), date)
        if delete:
            x["commentaries"] = [c for c in x["commentaries"] if c["id"] != cid]
        else:
            c = next((c for c in x["commentaries"] if cid and c["id"] == cid), None)
            if c is None:
                c = {"id": uuid.uuid4().hex[:10]}
                x["commentaries"].append(c)
            c.update(label=label.strip() or "Commentary", text=text, at=_now())
        _save(d)


# ---- Claude jobs ----
def start(name: str, date: str, kind: str, lines: List[str], today: dt.date) -> None:
    if kind not in KINDS:
        raise ValueError("unknown job")
    key = (name, date, kind)
    if key in _running:
        return
    with _lock:
        d = _load()
        _sermon(_series(d, name), date)["jobs"][kind] = {"status": "working", "at": _now()}
        _save(d)
    _running.add(key)
    threading.Thread(target=_run, args=(name, date, kind, lines, today), name="draft-" + kind, daemon=True).start()


def _run(name: str, date: str, kind: str, lines: List[str], today: dt.date) -> None:
    try:
        ser = next(x for x in doc_series(lines, today) if x["name"] == name)
        sermon = next(s for s in ser["sermons"] if s["date"] == date)
        with _lock:
            st = _series(_load(), name)
        result = {"resources": _resources, "brief": _brief, "onepage": _onepage, "draft": _draft}[kind](ser, sermon, st)
        with _lock:
            d = _load()
            x = _sermon(_series(d, name), date)
            x[kind] = dict(result, at=_now())
            x["jobs"][kind] = {"status": "done", "at": _now()}
            _save(d)
        _mirror_later(name)
    except Exception as e:
        with _lock:
            d = _load()
            _sermon(_series(d, name), date)["jobs"][kind] = {"status": "error", "at": _now(),
                                                            "error": "%s: %s" % (type(e).__name__, str(e)[:300])}
            _save(d)
    finally:
        _running.discard((name, date, kind))


def _ref(s: Dict) -> str:
    # "Jacob at Peniel: Genesis 32:22–32" -> "Genesis 32:22–32"
    return re.sub(r"^[^:]*?[A-Za-z ]+:\s(?=\d?\s?[A-Z])", "", s["passage"] or "")


def _sermon_context(ser: Dict, s: Dict, st: Dict, commentaries: bool = False) -> str:
    x = st["sermons"].get(s["date"], {})
    out = ["Series: %s" % ser["name"],
           "Series intro in the preaching doc:\n%s" % (ser.get("intro") or "(none)"),
           "Sundays in the series: " + "; ".join("%s %s (%s) [%s]" % (a["date"], a["title"], a["passage"], a["preacher"]) for a in ser["all"]),
           "", "This sermon: %s, %s, %s" % (s["date"], s["title"], s["passage"]),
           "What the preaching doc says about it (Danny's synopsis):\n%s" % (s.get("doc_text") or "(nothing yet)")]
    if x.get("passage_text"):
        out.append("Passage text (NIV):\n%s" % x["passage_text"])
    if commentaries:
        for c in x.get("commentaries", []):
            out.append("=== Commentary: %s ===\n%s" % (c["label"], c["text"]))
    return "\n\n".join(out)


def _notes_context(ser: Dict, s: Dict, st: Dict) -> str:
    x = st["sermons"].get(s["date"], {})
    parts = [("Series arc (Danny)", st.get("arc")), ("Communication strategy for the series", st.get("comm")),
             ("Homiletic goal for the series", st.get("homiletic")), ("Teaching notes (Danny)", x.get("teaching")),
             ("Theme notes (Danny)", x.get("theme")), ("Character notes (Danny)", x.get("character")),
             ("Walk-through summary (Danny, after walking the text)", x.get("walkthrough"))]
    if (x.get("brief") or {}).get("text"):
        parts.append(("Study brief", x["brief"]["text"]))
    if (x.get("onepage") or {}).get("data"):
        parts.append(("One-page brief", json.dumps(x["onepage"]["data"], indent=1)))
    return "\n\n".join("%s:\n%s" % (k, v.strip()) for k, v in parts if v and v.strip())


def _json_out(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        return json.loads(m.group(1).strip())
    starts = [i for i in (text.find("["), text.find("{")) if i >= 0]
    if not starts:
        raise ValueError("Claude didn't return JSON")
    return json.loads(text[min(starts):].strip())


def _resources(ser: Dict, s: Dict, st: Dict) -> Dict:
    system = claude_api.DANNY_RULES + """

Task: find resources for Danny's study of one passage. Search the web. Only recommend sources from well-respected,
theologically conservative evangelical scholarship and ministry (for example: journals such as JETS, Themelios,
Bibliotheca Sacra, Trinity Journal, Westminster Theological Journal, Southern Baptist Journal of Theology; books
from Crossway, Baker, Zondervan, IVP, Eerdmans, B&H, P&R, Kregel; sites such as The Gospel Coalition, Desiring God,
Ligonier, 9Marks, Crossway's blog). Look for intriguing insights on this exact passage that help preach it: background,
word studies, structure, how it fits the book and the canon, how it bears on prayer in this series.
Every item must be something you actually found in a search result with a working URL. Never invent a title, author or link.
Give 4 to 7 items. Mix kinds where you can (journal article, book, blog post).
Finish with only a JSON array in a ```json block: [{"title", "author", "kind": "article|book|blog|journal", "source", "url",
"insight": "one or two plain sentences on what it adds to this passage"}]"""
    msg = _sermon_context(ser, s, st) + "\n\nFind resources for %s." % (_ref(s) or s["title"])
    text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=6000,
                           tools=[claude_api.WEB_SEARCH], timeout=600)
    items = _json_out(text)
    if not isinstance(items, list):
        raise ValueError("Claude didn't return a list")
    return {"items": [{k: str(i.get(k, "")) for k in ("title", "author", "kind", "source", "url", "insight")} for i in items]}


def _brief(ser: Dict, s: Dict, st: Dict) -> Dict:
    x = st["sermons"].get(s["date"], {})
    res = (x.get("resources") or {}).get("items") or []
    system = claude_api.DANNY_RULES + """

Task: write Danny's study brief for one passage: what he reads before he writes his own notes on it, so he has his
mind around the passage. About 1 to 2 printed pages (700 to 1,100 words). Markdown with ## section labels, these sections in order:
## The passage at a glance  (setting, where it sits in the book, the flow of the passage in a few short lines)
## What your commentaries say  (synthesize the commentaries Danny pasted, organized by topic: structure, key words
   (Hebrew/Greek where it matters), interpretive questions. Name which commentator says what. Where they disagree, say so.)
## Additional insights  (from the web resources listed; name the source for each)
## Questions to settle  (3 to 5 decisions Danny will have to make to preach it)
Plain labels, no introduction, no closing summary, no editorial framing. Don't restate Danny's synopsis back to him.
Use only what's in the commentaries and resources given and well-established facts about the text; never invent quotes or page numbers.
If no commentaries were pasted, say so in one line under that heading and work from the text and resources."""
    msg = _sermon_context(ser, s, st, commentaries=True)
    if res:
        msg += "\n\nWeb resources found:\n" + "\n".join("- %s (%s, %s) %s: %s" % (r["title"], r["author"], r["source"], r["url"], r["insight"]) for r in res)
    text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=5000, timeout=600)
    return {"text": text}


def _onepage(ser: Dict, s: Dict, st: Dict) -> Dict:
    system = claude_api.DANNY_RULES + """

Task: synthesize Danny's notes so far into a one-page brief for this sermon that he can print and take with him to walk
through the text. Use his wording wherever he has it. Keep every field short; it must fit one page.
Return only JSON in a ```json block:
{"question": "the primary question the sermon answers",
 "about": "what the sermon is about (one sentence)",
 "assertion": "what he is asserting about it (one sentence, his theme statement)",
 "primary": {"who": "the primary listener in a phrase", "before": "where they are before the sermon", "after": "where they are after"},
 "secondary": [{"who", "before", "after"}, {"who", "before", "after"}],
 "chunks": [{"ref": "Genesis 32:22-24", "label": "a short plain label", "teach": "what he teaches in this chunk, one or two lines"}],
 "arc": "where this sermon sits in the series arc, one sentence",
 "goal": "how the series homiletic goal shows up in this sermon, one sentence"}
Break the passage into 3 to 6 chunks that follow his teaching notes. If a note is missing, work from the study brief and
leave nothing invented about Danny's life."""
    msg = _sermon_context(ser, s, st) + "\n\n" + _notes_context(ser, s, st)
    text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=3000, timeout=400)
    return {"data": _json_out(text)}


BEATS = """Introduction: Status Quo, Inciting Incident, Predicament, Lock-In
Scripture Reading (just the reference; Danny pastes the text)
Main Body, first half: First Obstacle, Raising the Stakes, First Culmination, Midpoint
Main Body, second half: Bad Guys, Crisis, Gospel Key, Eureka, Act Three Break
Conclusion: Twist, Moral, Transformed Hero, Resolution"""


def _draft_text(ser: Dict, s: Dict, st: Dict) -> str:
    system = claude_api.DANNY_RULES + """

Task: write Danny's rough draft for this sermon as a bulleted outline, in the layout of his manuscript docs. This is a
rough outline to work from, not a manuscript: short bullets in plain language, mostly his own words from his notes.
Use exactly this markdown:
## Introduction
### **Status Quo**: short label
- bullet
  - sub-bullet (two spaces)
(then Inciting Incident, Predicament, Lock-In the same way)
## Scripture Reading
- the reference only
## Main Body
(First half: First Obstacle, Raising the Stakes, First Culmination, Midpoint. Second half: Bad Guys, Crisis, Gospel Key,
Eureka, Act Three Break. Each as ### **Beat**: short label, with bullets.)
## Conclusion
(Twist, Moral, Transformed Hero, Resolution, the same way.)

Under each beat give 2 to 5 bullets: what he covers in the text, where the theme statement surfaces, and where the
primary character (listener) is in that moment. The Moral is his theme statement. The Gospel Key is the redemptive truth
within the passage itself that gets us out of the crisis with God's help, earned by the tension before it. The conclusion
fulfills; it adds nothing new. Act 1 and Act 4 mirror each other. Where a personal story of his belongs, write
[DANNY: story about ...]. Never invent his stories.
Work the series homiletic goal into the outline at the places it fits, and wrap each of those bullets' text in == == so
it can be highlighted (e.g. - ==Land the main point as a portable sentence here.==). Use == == only for that.
No title lines; start at ## Introduction. Nothing after the Resolution bullets."""
    msg = _sermon_context(ser, s, st) + "\n\n" + _notes_context(ser, s, st)
    return claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=5000, timeout=600)


def _long_date(iso: str) -> str:
    x = dt.date.fromisoformat(iso)
    return "%s %d, %d" % (preaching.MONTHS[x.month - 1], x.day, x.year)


def _draft(ser: Dict, s: Dict, st: Dict) -> Dict:
    body = _draft_text(ser, s, st)
    title_line = "%s (%s)" % (s["title"], _ref(s)) if _ref(s) else s["title"]
    md = "# Rough Draft\n## %s\n%s | %s Series\n%s" % (title_line, _long_date(s["date"]), ser["name"], body.strip())
    x = st["sermons"].get(s["date"], {})
    old = (x.get("draft") or {}).get("doc_id")
    doc_id = old or google_api.post("https://docs.googleapis.com/v1/documents",
                                    {"title": "Rough draft: %s" % title_line})["documentId"]
    write_doc(doc_id, md, footer=("Communication: " + st["comm"].strip()) if st.get("comm", "").strip() else "")
    return {"doc_id": doc_id, "url": "https://docs.google.com/document/d/%s/edit" % doc_id, "text": md}


# ---- markdown -> Google Doc ----
def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def parse_md(md: str) -> List[Dict]:
    """Lines -> paragraphs: {"text", "style" (TITLE/HEADING_1..3/NORMAL_TEXT), "bullet" (None/0/1),
    "bold": [(a, b)], "mark": [(a, b)]} with ranges in the cleaned text (UTF-16 units)."""
    out = []
    for raw in md.splitlines():
        if not raw.strip():
            continue
        style, bullet, line = "NORMAL_TEXT", None, raw.rstrip()
        m = re.match(r"^(#{1,3})\s+(.*)$", line.strip())
        bm = re.match(r"^(\s*)[-*•]\s+(.*)$", line)
        if m:
            style, line = "HEADING_%d" % len(m.group(1)), m.group(2)
        elif bm:
            bullet, line = (1 if len(bm.group(1).replace("\t", "  ")) >= 2 else 0), bm.group(2)
        else:
            line = line.strip()
        text, bold, mark = "", [], []
        pos, b_on, m_on = 0, None, None
        for tok in re.split(r"(\*\*|==)", line):
            if tok == "**":
                if b_on is None:
                    b_on = pos
                else:
                    bold.append((b_on, pos))
                    b_on = None
            elif tok == "==":
                if m_on is None:
                    m_on = pos
                else:
                    mark.append((m_on, pos))
                    m_on = None
            else:
                text += tok
                pos += _u16(tok)
        out.append({"text": text, "style": style, "bullet": bullet, "bold": bold, "mark": mark})
    return out


def doc_requests(paras: List[Dict], start: int = 1) -> List[Dict]:
    full = "".join(("\t" if p["bullet"] == 1 else "") + p["text"] + "\n" for p in paras)
    reqs: List[Dict] = [{"insertText": {"location": {"index": start}, "text": full}}]
    styles, bullets = [], []
    i = start
    for p in paras:
        lead = 1 if p["bullet"] == 1 else 0
        a, z = i, i + lead + _u16(p["text"]) + 1
        styles.append({"updateParagraphStyle": {"range": {"startIndex": a, "endIndex": z},
                                                "paragraphStyle": {"namedStyleType": p["style"]}, "fields": "namedStyleType"}})
        for (x, y) in p["bold"]:
            if y > x:
                styles.append({"updateTextStyle": {"range": {"startIndex": a + lead + x, "endIndex": a + lead + y},
                                                   "textStyle": {"bold": True}, "fields": "bold"}})
        for (x, y) in p["mark"]:
            if y > x:
                styles.append({"updateTextStyle": {"range": {"startIndex": a + lead + x, "endIndex": a + lead + y},
                                                   "textStyle": {"backgroundColor": {"color": {"rgbColor": {"red": 1, "green": 0.95, "blue": 0.4}}}},
                                                   "fields": "backgroundColor"}})
        if p["bullet"] is not None:
            bullets.append((a, z))
        i = z
    reqs += styles
    # bullets last and from the bottom up: creating them removes the leading tabs, which shifts later indexes
    for a, z in reversed(_runs(bullets)):
        reqs.append({"createParagraphBullets": {"range": {"startIndex": a, "endIndex": z},
                                                "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}})
    return reqs


def _runs(ranges):
    out = []
    for a, z in ranges:
        if out and out[-1][1] == a:
            out[-1] = (out[-1][0], z)
        else:
            out.append((a, z))
    return out


def write_doc(doc_id: str, md: str, footer: str = "") -> None:
    url = "https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id
    doc = google_api.document(doc_id)
    end = doc["body"]["content"][-1]["endIndex"]
    if end > 2:
        google_api.post(url, {"requests": [{"deleteContentRange": {"range": {"startIndex": 1, "endIndex": end - 1}}}]})
    google_api.post(url, {"requests": doc_requests(parse_md(md))})
    if footer:
        doc = google_api.document(doc_id)
        fid = (doc.get("documentStyle") or {}).get("defaultFooterId")
        if not fid:
            fid = google_api.post(url, {"requests": [{"createFooter": {"type": "DEFAULT"}}]})["replies"][0]["createFooter"]["footerId"]
            doc = google_api.document(doc_id)
        content = (doc.get("footers") or {}).get(fid, {}).get("content") or []
        fend = content[-1]["endIndex"] if content else 1
        reqs = []
        if fend > 1:
            reqs.append({"deleteContentRange": {"range": {"segmentId": fid, "startIndex": 0, "endIndex": fend - 1}}})
        reqs.append({"insertText": {"location": {"segmentId": fid, "index": 0}, "text": footer}})
        try:
            google_api.post(url, {"requests": reqs})
        except Exception:  # footer start index differs between docs; retry without clearing
            google_api.post(url, {"requests": [{"insertText": {"location": {"segmentId": fid, "index": 0}, "text": footer}}]})


# ---- Google Doc copy of Danny's notes ----
def _mirror_later(name: str) -> None:
    threading.Thread(target=_mirror, args=(name,), name="drafts-mirror", daemon=True).start()


_mirror_lock = threading.Lock()


def _mirror(name: str) -> None:
    if not (google_api.configured() and google_api.connected()):
        return
    with _mirror_lock:
        try:
            with _lock:
                d = _load()
                st = _series(d, name)
                doc_id = st.get("notes_doc")
            lines = ["# %s: draft notes" % name]
            for k, label in (("arc", "Series arc"), ("comm", "Communication strategy"), ("homiletic", "Homiletic goal")):
                if st.get(k):
                    lines += ["## " + label] + st[k].splitlines()
            for date in sorted(st["sermons"]):
                x = st["sermons"][date]
                lines.append("## " + date)
                for k, label in (("teaching", "Teaching notes"), ("theme", "Theme notes"), ("character", "Character notes"),
                                 ("walkthrough", "Walk-through summary")):
                    if x.get(k):
                        lines += ["### " + label] + x[k].splitlines()
                if (x.get("brief") or {}).get("text"):
                    lines += ["### Study brief"] + [l.replace("## ", "") for l in x["brief"]["text"].splitlines()]
                if (x.get("draft") or {}).get("url"):
                    lines += ["Rough draft: " + x["draft"]["url"]]
            md = "\n".join(l for l in lines)
            if not doc_id:
                doc_id = google_api.post("https://docs.googleapis.com/v1/documents", {"title": "%s: draft notes" % name})["documentId"]
                with _lock:
                    d = _load()
                    _series(d, name)["notes_doc"] = doc_id
                    _save(d)
            write_doc(doc_id, md)
        except Exception as e:
            print("drafts mirror failed: %s" % e)
