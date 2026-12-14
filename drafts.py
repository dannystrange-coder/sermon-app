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
("<Series>: draft notes") so his notes never live only on the Mac mini. Commentaries and passage text are copied too
(Danny, Dec 10, 2026), so Claude in other chats can read them through the Drive connector.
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

SERMON_NOTES = ("passage_text", "teaching", "theme", "character", "walkthrough", "no_commentary")
# no_commentary (Danny, Dec 5, 2026): "1" = this passage doesn't need a commentary; step 1 counts it done.
SERIES_NOTES = ("arc", "comm", "homiletic")
KINDS = ("resources", "brief", "final", "onepage", "draft")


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


def rough_draft_url(date: str) -> str:
    """The rough draft Google Doc the Drafts tab made for this Sunday, if any."""
    for ser in _load().get("series", {}).values():
        u = ((ser.get("sermons", {}).get(date) or {}).get("draft") or {}).get("url")
        if u:
            return u
    return ""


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


def doc_series(lines: List[str], today: dt.date, every: bool = False) -> List[Dict]:
    """Series in the doc with upcoming Danny sermons, with the doc's text.
    Default (the Drafts tab): his non-special sermons, and only series where at least one of them has no manuscript
    link yet (Danny, Dec 10, 2026: once the drafts are linked they're done in the Drafts tab and move to Finals).
    every=True (jobs and questions, also asked from the Finals tab): all his upcoming sermons, linked or not,
    Christmas Eve and Easter included."""
    doc = preaching.parse(lines, today)
    out = []
    for ser in doc["series"]:
        mine = [s for s in ser["sermons"] if s["danny"] and dt.date.fromisoformat(s["date"]) >= today
                and (every or not s["special"])]
        if not mine or (not every and all(s["link"] for s in mine)):
            continue
        out.append({"name": ser["name"], "start": ser["start"],
                    "sermons": [{"date": s["date"], "title": s["title"], "passage": s["passage"], "link": s["link"],
                                 "draft": s["draft"], "id": s["id"], "special": s["special"]} for s in mine],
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
                for q in x.get("qa", []):
                    if q.get("status") == "working" and (name, s["date"], "qa:" + q["id"]) not in _running:
                        q.update(status="error", error="Stopped when the app restarted. Ask again.")
            aj = store.get("jobs", {}).get("arc")
            if aj and aj.get("status") == "working" and (name, "", "arc") not in _running:
                aj.update(status="error", error="Stopped when the app restarted. Try again.")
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
            if field == "arc":
                s.pop("arc_from", None)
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
    _mirror_later(name)


# ---- Claude jobs ----
def start(name: str, date: str, kind: str, lines: List[str], today: dt.date) -> None:
    if kind == "arc":
        return start_arc(name, lines, today)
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
        ser = next(x for x in doc_series(lines, today, every=True) if x["name"] == name)
        sermon = next(s for s in ser["sermons"] if s["date"] == date)
        with _lock:
            st = _series(_load(), name)
        result = {"resources": _resources, "brief": _brief, "final": _final, "onepage": _onepage, "draft": _draft}[kind](ser, sermon, st)
        with _lock:
            d = _load()
            x = _sermon(_series(d, name), date)
            if kind in ("brief", "final"):  # both write the brief; the one before is kept as brief_prev
                if x.get("brief"):
                    x["brief_prev"] = x["brief"]
                for q in x.get("qa", []):
                    q["in_final"] = kind == "final" and q["id"] in result.get("answers", [])
                x["brief"] = dict(result, at=_now())
            else:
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


# ---- series arc starting draft (Danny, Dec 5, 2026: "write just a brief paragraph ... the initial fill ... that I
# can edit"). A series-level job: when the Series arc step opens with nothing written, the page starts it once;
# Claude reads the series intro, every Sunday's synopsis and Danny's briefs and notes, and writes one paragraph
# into the arc box (arc_from = "claude" until Danny saves his own). Status in series["jobs"]["arc"].
def start_arc(name: str, lines: List[str], today: dt.date, force: bool = False) -> None:
    key = (name, "", "arc")
    if key in _running:
        return
    with _lock:
        d = _load()
        st = _series(d, name)
        if (st.get("arc") or "").strip() and not force:
            return
        st.setdefault("jobs", {})["arc"] = {"status": "working", "at": _now()}
        _save(d)
    _running.add(key)
    threading.Thread(target=_run_arc, args=(name, lines, today, force), name="draft-arc", daemon=True).start()


def _run_arc(name: str, lines: List[str], today: dt.date, force: bool = False) -> None:
    try:
        import synopses
        ser = next(x for x in doc_series(lines, today, every=True) if x["name"] == name)
        with _lock:
            st = _series(_load(), name)
        rows = []
        for a in ser["all"]:
            desc = synopses.text(synopses.get("sermon", a["date"])) or next(
                (z.get("doc_text", "") for z in ser["sermons"] if z["date"] == a["date"]), "")
            x = st["sermons"].get(a["date"], {})
            idea = ((x.get("brief") or {}).get("data") or {}).get("big_idea", "")
            row = "%s: %s (%s) [%s]\nSynopsis: %s" % (a["date"], a["title"], a["passage"], a["preacher"], desc or "(none)")
            if idea:
                row += "\nStudy brief big idea: " + idea
            for k, label in (("teaching", "Danny's teaching notes"), ("theme", "Danny's theme notes")):
                if (x.get(k) or "").strip():
                    row += "\n%s: %s" % (label, x[k].strip()[:1500])
            rows.append(row)
        intro = synopses.text(synopses.get("series", name)) or ser.get("intro") or "(none)"
        system = claude_api.DANNY_RULES + """

Task: remind Danny of the arc of this sermon series, as a starting point he will edit. Write ONE paragraph of 4 to 7
plain sentences: where the series starts, how it moves Sunday by Sunday (name the sermons briefly), and where it
lands. Build it from his series intro, his synopses and his notes; don't add ideas he didn't write. Sundays other
people preach are part of the arc too. No heading, no list, no closing flourish, no editorial comment. Plain text only."""
        msg = "Series: %s\n\nSeries intro:\n%s\n\nSundays in order:\n\n%s" % (name, intro, "\n\n".join(rows))
        text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=1500, timeout=300).strip()
        with _lock:
            d = _load()
            st = _series(d, name)
            if force or not (st.get("arc") or "").strip() or st.get("arc_from") == "claude":
                st["arc"] = text
                st["arc_from"] = "claude"
                st.setdefault("saved", {})["arc"] = _now()
            st["jobs"]["arc"] = {"status": "done", "at": _now()}
            _save(d)
        _mirror_later(name)
    except Exception as e:
        with _lock:
            d = _load()
            _series(d, name).setdefault("jobs", {})["arc"] = {"status": "error", "at": _now(),
                                                              "error": "%s: %s" % (type(e).__name__, str(e)[:300])}
            _save(d)
    finally:
        _running.discard((name, "", "arc"))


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
    if x.get("brief"):
        parts.append(("Study brief", brief_md(x["brief"])))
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


# ---- study briefs (Danny, Dec 2, 2026: optimized for reading and getting his mind around the passage) ----
# A brief walks the passage in order, with what each commentator says folded in where it applies.
# Stored as JSON (brief["data"]); brief_md() turns it into text for the Google Doc copy and for later steps.
# Older briefs (Dec 1) are markdown in brief["text"].
BRIEF_SCHEMA = """Return only JSON in a ```json block:
{"big_idea": "2 or 3 plain sentences: what this passage is doing and why it matters in the book",
 "setting": "one short paragraph: what came before, where this sits in the book, anything needed to follow the story",
 "sections": [
   {"ref": "vv. 22-24a", "title": "a short plain label for this movement of the text",
    "summary": "what happens or what is said here, in plain language, 1 to 3 sentences",
    "notes": [{"who": "commentator's last name, or 'The text' for an observation from the text itself", "text": "what they say about these verses, 1 to 3 sentences"}],
    "words": [{"term": "the English word", "original": "the Hebrew or Greek in plain letters, only when it matters", "note": "what it means here, one sentence"}]}],
 "debates": [{"question": "the interpretive question, plainly", "views": [{"who": "name", "view": "their position, one or two sentences"}]}],
 "sources": [{"title": "author, short title (journal or site, year)", "text": "what it adds to this passage, one or two sentences"}],
 "questions": ["a decision Danny will have to make to preach it, one or two sentences"]}"""

BRIEF_RULES = """Writing rules for the brief:
- Walk the passage in order. 3 to 6 sections that follow the natural movements of the text, every verse covered once.
- Under each section, put each commentator's point where it applies, named. Most sections need 1 to 3 notes; skip a
  commentator who says nothing about those verses. Use "The text" for an observation anyone can see in the text.
- Words: only the 0 to 3 terms per section that change how the text reads. Transliterate in plain letters with no diacritics
  or special characters (abaq, nasal, hazaq); leave "original" empty when the English is enough.
- Debates: only real disagreements among the commentators or well-known interpretive cruxes; mark contested positions as contested. 0 to 4.
- Sources: the web resources listed, each named, only what bears on this passage. 0 to 6.
- Questions: 3 to 5.
- About 900 to 1,400 words in all. Plain sentences, plain labels. No introduction, no summary, no editorial framing,
  no telling Danny how to feel. Don't restate his synopsis back to him. No markdown inside the JSON strings.
- Use only what's in the commentaries and resources given and well-established facts about the text. Never invent
  quotes, page numbers or positions. If no commentaries were pasted, work from the text and resources and say in the
  first note of the first section that no commentaries were pasted."""


def _resources_text(x: Dict) -> str:
    res = (x.get("resources") or {}).get("items") or []
    if not res:
        return ""
    return "\n\nWeb resources found:\n" + "\n".join("- %s (%s, %s) %s: %s" % (r["title"], r["author"], r["source"], r["url"], r["insight"]) for r in res)


def _brief_out(text: str) -> Dict:
    data = _json_out(text)
    if not isinstance(data, dict) or not data.get("sections"):
        raise ValueError("Claude didn't return a brief")
    return data


def _brief(ser: Dict, s: Dict, st: Dict) -> Dict:
    x = st["sermons"].get(s["date"], {})
    system = claude_api.DANNY_RULES + """

Task: write Danny's study brief for one passage: what he reads before he writes his own notes on it, so he has his
mind around the passage. He reads it on his phone or printed.
""" + BRIEF_RULES + "\n\n" + BRIEF_SCHEMA
    msg = _sermon_context(ser, s, st, commentaries=True) + _resources_text(x)
    text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=8000, timeout=600)
    return {"data": _brief_out(text), "version": "first"}


def _final(ser: Dict, s: Dict, st: Dict) -> Dict:
    """The final brief: the current brief rewritten with the answers Danny kept worked into the right places."""
    x = st["sermons"].get(s["date"], {})
    kept = [q for q in x.get("qa", []) if q.get("keep") and q.get("status") == "done"]
    if not kept:
        raise ValueError("No answers kept yet")
    system = claude_api.DANNY_RULES + """

Task: Danny read his study brief for this passage, asked questions, and kept some of the answers. Rewrite the brief
with what the kept answers established worked into the places they belong: a note under the section of verses it
explains, a word under that section, a debate, or a sharpened question to settle. Where an answer settles one of the
questions to settle, drop that question or replace it with what's still open. Keep everything else in the brief that
is still accurate. The answers' attributions carry over (name the commentator; anything not from his commentaries
keeps its "not in your commentaries" status by naming its source or "General knowledge").
""" + BRIEF_RULES.replace("About 900 to 1,400 words in all.", "It can run longer than the first brief by what the answers add.") + "\n\n" + BRIEF_SCHEMA
    msg = (_sermon_context(ser, s, st, commentaries=True) + _resources_text(x) +
           "\n\nThe current brief:\n" + brief_md(x.get("brief") or {}) +
           "\n\nAnswers Danny kept:\n" + "\n\n".join("Q: %s\nA: %s" % (q["q"], q["a"]) for q in kept))
    text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=10000, timeout=600)
    return {"data": _brief_out(text), "version": "final", "answers": [q["id"] for q in kept]}


def brief_md(b: Dict) -> str:
    """A brief as plain markdown (Google Doc copy, context for later steps)."""
    if not b:
        return ""
    d = b.get("data")
    if not d:
        return b.get("text", "")
    out = []
    if d.get("big_idea"):
        out += ["## The big idea", d["big_idea"]]
    if d.get("setting"):
        out += ["## Setting", d["setting"]]
    for sec in d.get("sections", []):
        out.append("## %s: %s" % (sec.get("ref", ""), sec.get("title", "")))
        if sec.get("summary"):
            out.append(sec["summary"])
        for n in sec.get("notes", []):
            out.append("- **%s.** %s" % (n.get("who", ""), n.get("text", "")))
        for w in sec.get("words", []):
            orig = (" (%s)" % w["original"]) if w.get("original") else ""
            out.append("- **%s**%s: %s" % (w.get("term", ""), orig, w.get("note", "")))
    if d.get("debates"):
        out.append("## Where they disagree")
        for db in d["debates"]:
            out.append("**%s**" % db.get("question", ""))
            for v in db.get("views", []):
                out.append("- **%s.** %s" % (v.get("who", ""), v.get("view", "")))
    if d.get("sources"):
        out.append("## Other sources")
        for r in d["sources"]:
            out.append("- **%s.** %s" % (r.get("title", ""), r.get("text", "")))
    if d.get("questions"):
        out.append("## Questions to settle")
        out += ["%d. %s" % (i + 1, q) for i, q in enumerate(d["questions"])]
    return "\n".join(out)


# ---- questions after reading the brief (Danny, Dec 2, 2026) ----
# Each sermon has qa: [{id, q, a, status working|done|error, at, keep, in_final}]. Answers draw on his pasted
# commentaries first (named), then the web resources, then general knowledge, labeled. Kept answers go into the
# final brief (job "final").
def ask(name: str, date: str, question: str, lines: List[str], today: dt.date) -> None:
    question = question.strip()
    if not question:
        raise ValueError("Type a question first.")
    qid = uuid.uuid4().hex[:10]
    with _lock:
        d = _load()
        x = _sermon(_series(d, name), date)
        x.setdefault("qa", []).append({"id": qid, "q": question, "a": "", "status": "working", "at": _now(), "keep": False})
        _save(d)
    _running.add((name, date, "qa:" + qid))
    threading.Thread(target=_answer, args=(name, date, qid, lines, today), name="draft-qa", daemon=True).start()


def _answer(name: str, date: str, qid: str, lines: List[str], today: dt.date) -> None:
    try:
        ser = next(x for x in doc_series(lines, today, every=True) if x["name"] == name)
        s = next(z for z in ser["sermons"] if z["date"] == date)
        with _lock:
            st = _series(_load(), name)
        x = st["sermons"].get(date, {})
        qa = x.get("qa", [])
        item = next(q for q in qa if q["id"] == qid)
        earlier = [q for q in qa if q["status"] == "done" and q["id"] != qid]
        system = claude_api.DANNY_RULES + """

Task: Danny is working on this sermon (studying, writing notes, drafting or finishing the final) and has a question
about the passage. Answer it from his commentaries.
- Start with what his pasted commentaries say, naming each commentator ("Waltke says…"). Give the substance, with the
  Hebrew or Greek when it decides the question.
- Then anything the web resources listed add, named.
- If the commentaries and resources don't settle it, you may add what is well established in evangelical scholarship,
  under a line that starts "Not in your commentaries:" and name the scholar or say it is general knowledge.
- If his commentaries don't address the question at all, say so in the first sentence.
- Where commentators disagree, say who holds what. Never invent quotes, page numbers or positions.
- Answer exactly what he asked, as briefly as the question allows (usually 80 to 250 words). Short paragraphs.
  You may use **bold** for a commentator's name at the start of a paragraph. No headings, no closing summary."""
        msg = (_sermon_context(ser, s, st, commentaries=True) + _resources_text(x) +
               ("\n\nHis study brief:\n" + brief_md(x["brief"]) if x.get("brief") else ""))
        if earlier:
            msg += "\n\nEarlier questions and answers:\n" + "\n\n".join("Q: %s\nA: %s" % (q["q"], q["a"]) for q in earlier[-6:])
        msg += "\n\nDanny's question: " + item["q"]
        text = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=2500, timeout=400)
        _qa_update(name, date, qid, a=text, status="done", at=_now())
        _mirror_later(name)
    except Exception as e:
        _qa_update(name, date, qid, status="error", error="%s: %s" % (type(e).__name__, str(e)[:300]), at=_now())
    finally:
        _running.discard((name, date, "qa:" + qid))


def _qa_update(name: str, date: str, qid: str, **kw) -> None:
    with _lock:
        d = _load()
        for q in _sermon(_series(d, name), date).get("qa", []):
            if q["id"] == qid:
                q.update(kw)
        _save(d)


def qa_set(name: str, date: str, qid: str, keep: Optional[bool] = None, delete: bool = False) -> None:
    with _lock:
        d = _load()
        x = _sermon(_series(d, name), date)
        if delete:
            x["qa"] = [q for q in x.get("qa", []) if q["id"] != qid]
        elif keep is not None:
            for q in x.get("qa", []):
                if q["id"] == qid:
                    q["keep"] = bool(keep)
        _save(d)
    _mirror_later(name)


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


def _draft_text(ser: Dict, s: Dict, st: Dict) -> str:
    """Danny, Dec 14, 2026: "I'm the one who writes the sermons. You're just facilitating ... I gave you a walkthrough of
    the text. Your job is to just move that onto a Google Doc, flesh it out a little bit with some of the commentary
    information that would be helpful at each point ... I do not need you to structure it ... I don't need you to decide
    what's Acts 1, 2, and 3, status quo, midpoint." So: his walkthrough, in his order and words, with commentary notes."""
    x = st["sermons"].get(s["date"], {})
    walk = (x.get("walkthrough") or "").strip()
    if not walk:
        raise ValueError("Write your walkthrough first (the Initial draft step).")
    system = claude_api.DANNY_RULES + """

Task: put Danny's walkthrough of the text into a Google Doc he can open and pick up right where he left off. Danny writes
the sermon. You don't.
- Keep his walkthrough in his order and in his words. Each point he makes is a bullet in his words, cleaned up only where
  dictation garbled it (punctuation, obvious mis-hearings). Don't reword, reorder, merge, cut or add points. Don't add an
  introduction, conclusion, transitions, illustrations, applications or headings he didn't give. If he used his own
  section labels, keep them exactly as he wrote them.
- Under a point, add sub-bullets only where something from his commentaries, his study brief, his resources or his
  answered questions helps with what he is saying there: the fact, the explanation, the word study or a short quote,
  with the source named at the start (for example "Waltke: ..."). One or two lines each. Leave a point without
  sub-bullets if nothing helps.
- Where he raises a question in the walkthrough, add a sub-bullet starting "Answer:" from his sources, naming them; if
  they don't answer it, say so in that sub-bullet.
- Never invent his stories, quotes, page numbers or positions.
- No story structure: no acts, beats or labels like Status Quo, Midpoint, Crisis or Resolution. No highlighting.
Markdown only: "- " for his points, two-space indented "- " for the notes under them, "### label" for a section label he
wrote himself. Nothing before the first point and nothing after the last."""
    qa = [q for q in x.get("qa", []) if q.get("a") and q.get("status") == "done"]
    msg = (_sermon_context(ser, s, st, commentaries=True) + _resources_text(x) +
           ("\n\nStudy brief:\n" + brief_md(x["brief"]) if x.get("brief") else "") +
           ("\n\nHis questions and the answers:\n" + "\n\n".join("Q: %s\nA: %s" % (q["q"], q["a"]) for q in qa) if qa else "") +
           "\n\nDanny's walkthrough (the draft is this, in this order):\n" + walk)
    return claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=6000, timeout=600)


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
    write_doc(doc_id, md)
    return {"doc_id": doc_id, "url": "https://docs.google.com/document/d/%s/edit" % doc_id, "text": md}


# ---- markdown -> Google Doc ----
def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


RAW = "\x01"  # line prefix in parse_md input: copy the line as plain text


def _plain(t: str) -> str:
    return "".join(ch for ch in t if ch == "\t" or ord(ch) >= 32)


def parse_md(md: str) -> List[Dict]:
    """Lines -> paragraphs: {"text", "style" (TITLE/HEADING_1..3/NORMAL_TEXT), "bullet" (None/0/1),
    "bold": [(a, b)], "mark": [(a, b)]} with ranges in the cleaned text (UTF-16 units)."""
    out = []
    for raw in md.splitlines():
        if not raw.strip():
            continue
        if raw.startswith(RAW):  # pasted text (commentaries): plain paragraph, no markdown
            text = _plain(raw[len(RAW):].strip())
            if text:
                out.append({"text": text, "style": "NORMAL_TEXT", "bullet": None, "bold": [], "mark": []})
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
    fid0 = (doc.get("documentStyle") or {}).get("defaultFooterId")
    if not footer and fid0:  # rough drafts no longer carry a footer (Dec 14, 2026); remove an old one on Remake
        try:
            google_api.post(url, {"requests": [{"deleteFooter": {"footerId": fid0}}]})
        except Exception:
            pass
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
def mirror_commentaries_once() -> None:
    """Dec 10, 2026: commentaries started going into the draft notes docs. Rewrite each series' doc once so the
    commentaries already pasted are in it."""
    with _lock:
        d = _load()
        if d.get("commentaries_mirrored"):
            return
        names = [n for n, st in d.get("series", {}).items()
                 if any(x.get("commentaries") or x.get("passage_text") for x in st.get("sermons", {}).values())]
    if not (google_api.configured() and google_api.connected()):
        return
    if not all([_mirror(n) for n in names]):
        return
    with _lock:
        d = _load()
        d["commentaries_mirrored"] = _now()
        _save(d)


def _mirror_later(name: str) -> None:
    threading.Thread(target=_mirror, args=(name,), name="drafts-mirror", daemon=True).start()


_mirror_lock = threading.Lock()


def _mirror(name: str) -> bool:
    if not (google_api.configured() and google_api.connected()):
        return False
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
                if x.get("passage_text"):
                    lines += ["### Passage"] + [RAW + l for l in x["passage_text"].splitlines()]
                for c in x.get("commentaries", []):
                    lines += ["### Commentary: " + _plain(c.get("label") or "Commentary")]
                    lines += [RAW + l for l in (c.get("text") or "").splitlines()]
                for k, label in (("teaching", "Teaching notes"), ("theme", "Theme notes"), ("character", "Character notes"),
                                 ("walkthrough", "Walk-through summary")):
                    if x.get(k):
                        lines += ["### " + label] + x[k].splitlines()
                if x.get("brief"):
                    label = "Study brief (final)" if x["brief"].get("version") == "final" else "Study brief"
                    lines += ["### " + label] + [("**%s**" % l[3:]) if l.startswith("## ") else l
                                                 for l in brief_md(x["brief"]).splitlines()]
                done = [q for q in x.get("qa", []) if q.get("status") == "done"]
                if done:
                    lines.append("### Questions and answers")
                    for q in done:
                        lines += ["**Q: %s**%s" % (q["q"], " (kept)" if q.get("keep") else "")] + q["a"].splitlines()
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
            return True
        except Exception as e:
            print("drafts mirror failed: %s" % e)
            return False
