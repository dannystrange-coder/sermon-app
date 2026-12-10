"""Finals tab (Danny, Dec 10, 2026): one page per sermon of his once its draft is linked, until it's preached.

"Once the drafts are completed and uploaded they're gonna disappear from the drafts tab. But I still need to work on
those sermons": sermon review, the team's comments, asking the commentaries, the final draft.

Per sermon (keyed by date), in data/finals.json:
  review      Danny's notes typed or dictated during the Wednesday sermon review
  comments    the team's comments on his draft Google Doc, pulled with the Drive API (needs drive.readonly and the
              Drive API on in the "Sermon prep" Google Cloud project)
  synthesis   Claude combines his review notes and the comments into the changes to make, checked against the draft
  editor      Claude's read of the doc before turn-in: accuracy against his commentaries, structure, clarity, length

Commentaries and questions are the Drafts tab's (drafts.json, keyed by series and date), so a question asked while
drafting shows here too and the other way round.
"""
import datetime as dt
import json
import os
import re
import threading
from typing import Dict, List, Optional

import claude_api
import drafts
import google_api
import preaching

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(HERE, "data", "finals.json")
_lock = threading.Lock()
_running = set()  # (date, kind)
KINDS = ("comments", "synthesis", "editor")
WPM = 130  # speaking pace used for the length estimate


# ---- storage ----
def _load() -> Dict:
    try:
        with open(STORE) as f:
            return json.load(f)
    except Exception:
        return {"sermons": {}}


def _save(d: Dict) -> None:
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, STORE)


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="minutes")


def _x(d: Dict, date: str) -> Dict:
    x = d.setdefault("sermons", {}).setdefault(date, {})
    x.setdefault("jobs", {})
    return x


# ---- which sermons ----
def sermons(lines: List[str], today: dt.date) -> List[Dict]:
    """Danny's upcoming sermons with a manuscript link (draft or final), soonest first."""
    doc = preaching.parse(lines, today)
    out = []
    for ser in doc["series"]:
        for s in ser["sermons"]:
            if s["danny"] and s["link"] and dt.date.fromisoformat(s["date"]) >= today:
                out.append({"date": s["date"], "title": s["title"], "passage": s["passage"], "series": ser["name"],
                            "link": s["link"], "draft": bool(s["draft"]), "special": s["special"]})
    return sorted(out, key=lambda s: s["date"])


def _find(lines: List[str], today: dt.date, date: str) -> Dict:
    s = next((s for s in sermons(lines, today) if s["date"] == date), None)
    if not s:
        raise ValueError("That sermon isn't in Finals.")
    return s


def doc_id(link: str) -> str:
    m = re.search(r"/document/d/([\w-]+)", link or "")
    if not m:
        raise ValueError("The manuscript link isn't a Google Doc.")
    return m.group(1)


def doc_text(link: str, date: str = "") -> str:
    doc = google_api.document(doc_id(link))
    if date:
        _remember_title(date, doc.get("title", ""))
    lines = preaching.docs_to_lines(doc)
    return "\n".join(l for l in lines if l.strip())


def _remember_title(date: str, title: str) -> None:
    """The manuscript doc's name, shown on the page so Danny sees which doc the app reads (Dec 10, 2026)."""
    if not title:
        return
    with _lock:
        d = _load()
        _x(d, date)["doc_title"] = title
        _save(d)


def _paragraphs(link: str, date: str) -> List[Dict]:
    """The doc as paragraphs with the heading each sits under: [{section, text}]."""
    doc = google_api.document(doc_id(link))
    _remember_title(date, doc.get("title", ""))
    out, section = [], ""
    for l in preaching.docs_to_lines(doc):
        t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", l).strip()
        if not t:
            continue
        m = re.match(r"^#+\s*(.*)$", t)
        if m:
            section = m.group(1).replace("**", "").strip()
            continue
        out.append({"section": section, "text": t})
    return out


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')).strip().lower()


def _place(quoted: str, paras: List[Dict]):
    """Index of the paragraph a comment's highlighted text sits in, or None."""
    q = _norm(quoted)
    if not q:
        return None
    for probe in (q, q[:60], q[-60:]):
        for i, p in enumerate(paras):
            if probe and probe in _norm(p["text"]):
                return i
    return None


# ---- what the page gets ----
def view(lines: List[str], today: dt.date) -> Dict:
    ss = sermons(lines, today)
    dstore = drafts._load()
    with _lock:
        d = _load()
        for s in ss:
            x = _x(d, s["date"])
            for kind, j in x["jobs"].items():
                if j.get("status") == "working" and (s["date"], kind) not in _running:
                    j.update(status="error", error="Stopped when the app restarted. Try again.")
        _save(d)
    out = []
    for s in ss:
        dx = ((dstore.get("series", {}).get(s["series"]) or {}).get("sermons") or {}).get(s["date"]) or {}
        qa = [dict(q, status="error", error="Stopped when the app restarted. Ask again.")
              if q.get("status") == "working" and (s["series"], s["date"], "qa:" + q["id"]) not in drafts._running else q
              for q in dx.get("qa", [])]
        out.append(dict(s, f=d["sermons"].get(s["date"], {}),
                        commentaries=[{"id": c["id"], "label": c["label"], "text": c["text"]} for c in dx.get("commentaries", [])],
                        resources=((dx.get("resources") or {}).get("items") or []),
                        qa=qa, brief=bool(dx.get("brief"))))
    return {"sermons": out, "claude": claude_api.configured(), "google": google_api.connected(),
            "comments_ok": google_api.has_scope("drive.readonly")}


def save_review(date: str, value: str) -> None:
    with _lock:
        d = _load()
        x = _x(d, date)
        x["review"] = value
        x["review_at"] = _now()
        _save(d)


# ---- jobs ----
def start(date: str, kind: str, lines: List[str], today: dt.date) -> None:
    if kind not in KINDS:
        raise ValueError("Unknown step.")
    if kind != "comments" and not claude_api.configured():
        raise ValueError("Needs the Claude API key on the Mac mini.")
    if not google_api.connected():
        raise ValueError("Google isn't connected. Sign in at /auth/google.")
    s = _find(lines, today, date)
    if (date, kind) in _running:
        return
    with _lock:
        d = _load()
        _x(d, date)["jobs"][kind] = {"status": "working", "at": _now()}
        _save(d)
    _running.add((date, kind))
    threading.Thread(target=_run, args=(s, kind), name="final-" + kind, daemon=True).start()


def _run(s: Dict, kind: str) -> None:
    date = s["date"]
    try:
        result = {"comments": _comments, "synthesis": _synthesis, "editor": _editor}[kind](s)
        with _lock:
            d = _load()
            x = _x(d, date)
            x[kind] = dict(result, at=_now())
            x["jobs"][kind] = {"status": "done", "at": _now()}
            _save(d)
    except Exception as e:
        msg = "%s: %s" % (type(e).__name__, str(e)[:300])
        if kind == "comments":
            msg = _drive_error(e) or msg
        with _lock:
            d = _load()
            _x(d, date)["jobs"][kind] = {"status": "error", "at": _now(), "error": msg}
            _save(d)
    finally:
        _running.discard((date, kind))


def _drive_error(e: Exception) -> Optional[str]:
    body = ""
    r = getattr(e, "response", None)
    if r is not None:
        try:
            body = r.text
        except Exception:
            body = ""
    if "insufficient" in body.lower() or "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in body:
        return "Google needs a new sign-in to read comments. Open sermon.dannystrange.com/auth/google and sign in again."
    if "has not been used" in body or "disabled" in body.lower() or "SERVICE_DISABLED" in body:
        return "The Google Drive API is off in the Sermon prep Google Cloud project. Turn it on, then try again."
    if r is not None and r.status_code == 404:
        return "Google can't find the manuscript doc, or it isn't shared with danny@3crosses.church."
    return None


def _comments(s: Dict) -> Dict:
    fid = doc_id(s["link"])
    out, token = [], None
    for _ in range(10):
        params = {"pageSize": 100, "includeDeleted": "false",
                  "fields": "nextPageToken,comments(id,author/displayName,content,quotedFileContent/value,resolved,"
                            "createdTime,replies(author/displayName,content,createdTime,action))"}
        if token:
            params["pageToken"] = token
        r = google_api.get("https://www.googleapis.com/drive/v3/files/%s/comments" % fid, params)
        for c in r.get("comments", []):
            out.append({"id": c.get("id"), "author": (c.get("author") or {}).get("displayName", ""),
                        "text": c.get("content", ""), "quoted": (c.get("quotedFileContent") or {}).get("value", ""),
                        "resolved": bool(c.get("resolved")), "at": c.get("createdTime", ""),
                        "replies": [{"author": (p.get("author") or {}).get("displayName", ""), "text": p.get("content", "")}
                                    for p in c.get("replies", []) if p.get("content")]})
        token = r.get("nextPageToken")
        if not token:
            break
    # tie each comment to the paragraph and section it was made on, and put them in manuscript order
    paras = _paragraphs(s["link"], s["date"])
    for c in out:
        i = _place(c["quoted"], paras)
        c["pos"] = i if i is not None else 10 ** 6
        if i is not None:
            c["section"], c["para"] = paras[i]["section"], paras[i]["text"][:1500]
    out.sort(key=lambda c: (c["pos"], c["at"]))
    result = {"items": out}
    if out and claude_api.configured():
        try:
            result["summary"] = _comments_summary(s, out)
        except Exception as e:
            result["summary_error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
    return result


def _comments_summary(s: Dict, items: List[Dict]) -> str:
    system = claude_api.DANNY_RULES + """

Task: the sermon review team left comments on Danny's draft. Short comments like "Yes, love it" don't say what they
mean on their own. For each comment, using the words it was made on and the paragraph around them, say in plain words
what the person is reacting to and what they're asking for, if anything.
- Group by manuscript section, in manuscript order (## section name; "Other" for comments not tied to text).
- One bullet per comment: "Name: what they mean." e.g. "Lauren: likes the Leah story as the opening; no change."
  Quote at most a few words of the draft to locate it.
- Then "## What the comments say overall": two to four bullets on the patterns (what several people liked, what
  several people questioned). Don't decide what Danny should change; that comes after the review meeting.
- No introduction, no closing summary beyond that section."""
    parts = []
    for c in items:
        t = "%s%s%s: %s" % (c["author"], " (resolved)" if c["resolved"] else "",
                            " [section: %s]" % c["section"] if c.get("section") else "", c["text"])
        if c["quoted"]:
            t += "\n  Commented on: \"%s\"" % c["quoted"][:400]
        if c.get("para"):
            t += "\n  Paragraph: %s" % c["para"][:1200]
        for p in c["replies"]:
            t += "\n  Reply from %s: %s" % (p["author"], p["text"])
        parts.append(t)
    msg = "Sermon: %s, %s, %s\n\nComments, in manuscript order:\n\n%s" % (s["date"], s["title"], s["passage"], "\n\n".join(parts))
    return claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=3000, timeout=300)


def _comments_text(items: List[Dict]) -> str:
    parts = []
    for c in items:
        t = "%s%s: %s" % (c["author"], " (resolved)" if c["resolved"] else "", c["text"])
        if c.get("section"):
            t += "\n  Section: %s" % c["section"]
        if c["quoted"]:
            t += "\n  On the text: \"%s\"" % c["quoted"][:400]
        for p in c["replies"]:
            t += "\n  Reply from %s: %s" % (p["author"], p["text"])
        parts.append(t)
    return "\n\n".join(parts)


def _synthesis(s: Dict) -> Dict:
    with _lock:
        x = dict(_load().get("sermons", {}).get(s["date"], {}))
    review = (x.get("review") or "").strip()
    items = (x.get("comments") or {}).get("items") or []
    if not review and not items:
        raise ValueError("No review notes or comments yet.")
    system = claude_api.DANNY_RULES + """

Task: Danny's draft went to the sermon review team. Combine his notes from the review meeting and the team's comments
on the Google Doc into the changes to make for the final draft, checked against the draft itself.
- Group by where the change goes in the manuscript, in manuscript order, using his section names when the draft has
  them (Introduction, Main Body, Conclusion and the sequence names under them).
- For each change: what to change, in one or two plain sentences, and who raised it (names; "review notes" for his
  own notes). Quote at most a few words of the draft to locate it.
- When several people said the same thing, say so once with all their names. When people disagree, list it under
  "Where the team disagreed" with who holds what; don't pick a side.
- Comments that are only praise or already resolved and done in the draft go under "Already handled or no change"
  in one short line each.
- Markdown: ## for the groups, - for each change. Plain labels, no introduction, no summary at the end."""
    summ = (x.get("comments") or {}).get("summary") or ""
    msg = "Sermon: %s, %s, %s (series: %s)\n\nHis notes from the review meeting:\n%s\n\nComments on the Google Doc:\n%s\n\nWhat the comments mean (read before the meeting):\n%s\n\nThe draft:\n%s" % (
        s["date"], s["title"], s["passage"], s["series"], review or "(none)", _comments_text(items) or "(none)", summ or "(none)",
        doc_text(s["link"], s["date"])[:80000])
    return {"text": claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=4000, timeout=400)}


def _editor(s: Dict) -> Dict:
    text = doc_text(s["link"], s["date"])
    words = len(text.split())
    with _lock:
        x = dict(_load().get("sermons", {}).get(s["date"], {}))
    dx = ((drafts._load().get("series", {}).get(s["series"]) or {}).get("sermons") or {}).get(s["date"]) or {}
    comm = "\n\n".join("=== Commentary: %s ===\n%s" % (c["label"], c["text"]) for c in dx.get("commentaries", []))
    system = claude_api.DANNY_RULES + """

Task: Danny's final manuscript is almost ready to turn in. Read it as his editor and flag what needs fixing.
Sections, in this order, each only if there is something to say:
## Accuracy: claims about the text, the original languages, history or what a commentator says that his commentaries
   (given below) or the text don't support, or that are contested and stated as settled. Name the commentary.
## Changes from review: items in the review synthesis (given below) that the manuscript doesn't address yet.
## Structure: places where the movement through the sermon stalls or jumps, using his own section names.
## Clarity: sentences a listener would lose on first hearing; jargon a Bay Area professional new to church wouldn't
   know. Quote a few words to locate each one.
## Typos and scripture references.
- One line per item, - bullets, most important first in each section. Quote at most a few words to locate it.
- Don't rewrite his sermon and don't suggest new illustrations. No praise, no introduction, no closing summary.
- If a section has nothing, leave it out."""
    msg = "Sermon: %s, %s, %s (series: %s). About %d words.\n\nReview synthesis:\n%s\n\nHis commentaries:\n%s\n\nThe manuscript:\n%s" % (
        s["date"], s["title"], s["passage"], s["series"], words, ((x.get("synthesis") or {}).get("text") or "(none)"),
        comm[:120000] or "(none pasted)", text[:80000])
    out = claude_api.chat(system, [{"role": "user", "content": msg}], max_tokens=4000, timeout=400)
    return {"text": out, "words": words, "minutes": round(words / float(WPM))}
