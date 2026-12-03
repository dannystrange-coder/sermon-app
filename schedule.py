"""The team's preaching schedule page (Danny, Dec 3, 2026): step one of replacing the Upcoming Preaching
Series doc. Read-only for now. Upcoming series on top, the archive below, search over titles, passages,
speakers and the YouTube transcripts.

Data: data/sermons.db (db.py) for every sermon; the preaching doc's upcoming section (data/cache.json lines)
for what the database doesn't hold yet: each series' intro text (big idea, flow line, theme verse) and the
full description under each upcoming sermon line.

Served at /schedule on Danny's site and at / on the team site (TEAM_HOST, see access.py).
"""
import datetime as dt
import re
import sqlite3
from typing import Dict, List, Optional

import db

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                         "september", "october", "november", "december"], 1)}
DATE_RE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
                     r"\s+(\d{1,2}),\s*(\d{4})", re.I)


def clean(t: str) -> str:
    """Doc markdown -> plain text: links to their text, no bold/italic marks or escapes."""
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = t.replace("\\[", "[").replace("\\]", "]").replace("\\", "")
    t = re.sub(r"\*\*|__|(?<!\w)\*(?!\s)|(?<!\s)\*(?!\w)", "", t)
    t = re.sub(r"<!--.*?-->", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _iso(line: str) -> Optional[str]:
    m = DATE_RE.search(line)
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
    except ValueError:
        return None


def doc_extras(lines: List[str]) -> Dict:
    """From the doc's UPCOMING part: {"series": {name: [paragraphs]}, "sermons": {date: [paragraphs]}}."""
    series: Dict[str, List[str]] = {}
    sermons: Dict[str, List[str]] = {}
    cur_series, cur_date, before_first = None, None, False
    for raw in lines:
        s = raw.strip()
        if s.startswith("### PAST SERIES"):
            break
        if s.startswith("####"):
            cur_series = clean(s.lstrip("#"))
            series[cur_series] = []
            cur_date, before_first = None, True
            continue
        date = _iso(s) if "|" in s else None
        if date:
            cur_date, before_first = date, False
            sermons.setdefault(date, [])
            continue
        txt = clean(re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "• " if re.match(r"^\s*[-*]\s", raw) else "", raw))
        if not txt or txt in ("•",):
            continue
        if before_first and cur_series:
            series[cur_series].append(txt)
        elif cur_date:
            sermons[cur_date].append(txt)
    return {"series": series, "sermons": sermons}


def _rows(con: sqlite3.Connection) -> List[Dict]:
    q = """SELECT s.id, s.date, s.title, s.passage, s.part, s.link, s.video, s.description, s.note, s.no_sermon,
                  s.unknown, s.draft, s.checked, s.series_id, r.name AS series, r.start_date, r.end_date,
                  (SELECT group_concat(sp.name, ', ') FROM (SELECT x.speaker_id, x.position FROM sermon_speakers x
                     WHERE x.sermon_id = s.id ORDER BY x.position) y JOIN speakers sp ON sp.id = y.speaker_id) AS speakers,
                  (SELECT group_concat(t.name, '|') FROM sermon_tags st JOIN tags t ON t.id = st.tag_id
                     WHERE st.sermon_id = s.id) AS tags,
                  EXISTS(SELECT 1 FROM manuscripts m WHERE m.sermon_id = s.id) AS transcript
           FROM sermons s LEFT JOIN series r ON r.id = s.series_id ORDER BY s.date, s.id"""
    out = []
    for r in con.execute(q).fetchall():
        d = dict(r)
        d["tags"] = [t for t in (d["tags"] or "").split("|") if t]
        d["transcript"] = bool(d["transcript"])
        d["no_sermon"], d["unknown"], d["draft"] = bool(d["no_sermon"]), bool(d["unknown"]), bool(d["draft"])
        out.append(d)
    return out


BOOKS = ["Genesis", "Exodus", "Leviticus", "Numbers", "Deuteronomy", "Joshua", "Judges", "Ruth", "1 Samuel", "2 Samuel",
         "1 Kings", "2 Kings", "1 Chronicles", "2 Chronicles", "Ezra", "Nehemiah", "Esther", "Job", "Psalms", "Proverbs",
         "Ecclesiastes", "Song of Songs", "Isaiah", "Jeremiah", "Lamentations", "Ezekiel", "Daniel", "Hosea", "Joel", "Amos",
         "Obadiah", "Jonah", "Micah", "Nahum", "Habakkuk", "Zephaniah", "Haggai", "Zechariah", "Malachi", "Matthew", "Mark",
         "Luke", "John", "Acts", "Romans", "1 Corinthians", "2 Corinthians", "Galatians", "Ephesians", "Philippians",
         "Colossians", "1 Thessalonians", "2 Thessalonians", "1 Timothy", "2 Timothy", "Titus", "Philemon", "Hebrews", "James",
         "1 Peter", "2 Peter", "1 John", "2 John", "3 John", "Jude", "Revelation"]
_ALIASES = {"Psalm": "Psalms", "Ps": "Psalms", "Song of Solomon": "Song of Songs", "Matt": "Matthew", "Rom": "Romans",
            "Eph": "Ephesians", "Phil": "Philippians", "Col": "Colossians", "Heb": "Hebrews", "Rev": "Revelation",
            "Judg": "Judges", "Gen": "Genesis", "Ex": "Exodus", "Ecc": "Ecclesiastes", "Isa": "Isaiah"}
_BOOK_RE = re.compile(r"\b((?:[123]\s?)?(?:%s))\b" % "|".join(
    sorted([re.escape(b.split(" ", 1)[-1] if b[0].isdigit() else b) for b in BOOKS] + [re.escape(a) for a in _ALIASES],
           key=len, reverse=True)))


def books(passage: str) -> List[str]:
    """'Genesis 3:8–15; 1 John 4' -> ['Genesis', '1 John'], in Bible order."""
    found = set()
    for m in _BOOK_RE.finditer(passage or ""):
        name = re.sub(r"^([123])\s?", r"\1 ", m.group(1))
        num = name[0] if name[0].isdigit() else ""
        base = _ALIASES.get(name.split(" ", 1)[-1] if num else name, name.split(" ", 1)[-1] if num else name)
        full = (num + " " + base) if num else base
        if full in BOOKS:
            found.add(full)
    return sorted(found, key=BOOKS.index)


def _sermon(d: Dict, desc: Optional[List[str]] = None) -> Dict:
    return {"id": d["id"], "date": d["date"], "title": d["title"] or ("No sermon" if d["no_sermon"] else "Untitled"),
            "passage": d["passage"], "speakers": d["speakers"] or "", "tags": d["tags"], "part": d["part"],
            "speaker_list": [x for x in (d["speakers"] or "").split(", ") if x], "books": books(d["passage"]),
            "series": d.get("series") or "",
            "link": d["link"], "video": d["video"], "transcript": d["transcript"], "no_sermon": d["no_sermon"],
            "unknown": d["unknown"], "draft": d["draft"],
            "description": desc if desc is not None else ([d["description"]] if d.get("description") else [])}


def build(lines: Optional[List[str]] = None, today: Optional[dt.date] = None) -> Dict:
    today_s = (today or dt.date.today()).isoformat()
    extras = doc_extras(lines if lines is not None else db.doc_lines())
    con = db.connect()
    rows = _rows(con)
    con.close()
    groups: List[Dict] = []
    by_series: Dict[int, Dict] = {}
    for d in rows:  # date order: a series sits where its first sermon falls, standalones on their own
        if d["series_id"] is None:
            groups.append({"kind": "standalone", "name": "", "sermons": [d]})
            continue
        g = by_series.get(d["series_id"])
        if not g:
            g = by_series[d["series_id"]] = {"kind": "series", "name": d["series"], "sermons": []}
            groups.append(g)
        g["sermons"].append(d)
    upcoming, archive = [], []
    for g in groups:
        last = max(x["date"] for x in g["sermons"])
        first = min(x["date"] for x in g["sermons"])
        current = last >= today_s
        out = {"kind": g["kind"], "name": g["name"], "start": first, "end": last,
               "intro": extras["series"].get(g["name"], []) if current else [],
               "sermons": [_sermon(x, extras["sermons"].get(x["date"]) if current else None) for x in g["sermons"]]}
        (upcoming if current else archive).append(out)
    archive.reverse()
    return {"today": today_s, "upcoming": upcoming, "archive": archive, "books": BOOKS,
            "counts": {"sermons": sum(1 for d in rows if not d["no_sermon"]),
                       "transcripts": sum(1 for d in rows if d["transcript"])}}


def _fts_query(q: str) -> str:
    words = re.findall(r"[\w']+", q)
    return " ".join('"%s"' % w.replace('"', "") for w in words)


def search(q: str, limit: int = 60) -> Dict:
    q = (q or "").strip()
    if len(q) < 2:
        return {"q": q, "results": []}
    con = db.connect()
    found: Dict[int, Dict] = {}
    like = "%" + q + "%"
    for r in con.execute(
            """SELECT DISTINCT s.id FROM sermons s LEFT JOIN series r ON r.id = s.series_id
               LEFT JOIN sermon_speakers x ON x.sermon_id = s.id LEFT JOIN speakers sp ON sp.id = x.speaker_id
               WHERE s.title LIKE ? OR s.passage LIKE ? OR r.name LIKE ? OR sp.name LIKE ?""",
            (like, like, like, like)).fetchall():
        found[r["id"]] = {"where": "title"}
    fq = _fts_query(q)
    if fq:
        try:
            for r in con.execute(
                    "SELECT rowid, snippet(manuscripts_fts, 2, '[[', ']]', ' … ', 18) AS snip FROM manuscripts_fts "
                    "WHERE manuscripts_fts MATCH ? ORDER BY rank LIMIT ?", ("text : (%s)" % fq, limit)).fetchall():
                found.setdefault(r["rowid"], {"where": "transcript"})["snippet"] = r["snip"]
        except sqlite3.OperationalError:
            pass
    rows = {d["id"]: d for d in _rows(con) if d["id"] in found}
    con.close()
    res = []
    for sid, f in found.items():
        d = rows.get(sid)
        if not d:
            continue
        s = _sermon(d)
        s["snippet"] = f.get("snippet", "")
        res.append(s)
    res.sort(key=lambda s: (not s["snippet"] and False, s["date"]), reverse=True)
    return {"q": q, "results": res[:limit]}


def transcript(sermon_id: int) -> Dict:
    con = db.connect()
    r = con.execute("SELECT m.text, m.source, s.title, s.date, s.video FROM manuscripts m JOIN sermons s ON s.id = m.sermon_id "
                    "WHERE m.sermon_id = ?", (sermon_id,)).fetchone()
    con.close()
    return dict(r) if r else {}
