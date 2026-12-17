"""The sermon database (step 4 of replacing the preaching doc; Danny, Nov 30, 2026).

A SQLite file, data/sermons.db, rebuilt from scratch from three sources:
  - speakers.json   the speaker list (ids, names, aliases)
  - verified.json   every past Sunday Danny has checked (Sep 12, 2021 - Nov 22, 2026), checked = 1
  - the preaching doc's upcoming part (Google, or tests/doc_snapshot.md), after the last checked date, checked = 0
The app does not read from it yet (that's step 5). Rebuilding is safe: nothing is entered here by hand.
Manuscript text and full-text search (manuscripts, manuscripts_fts) are set up but empty until the
manuscript import step.

Run: python3 scripts/build_db.py   (prints a report; data.refresh() also rebuilds it after each doc read)
"""
import datetime as dt
import json
import os
import re
import sqlite3
import threading
from typing import Dict, List, Optional

import people
import preaching
import synopses
import youtube

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "sermons.db")
_build_lock = threading.Lock()  # refresh and the YouTube pass can both rebuild

SCHEMA = """
CREATE TABLE speakers (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT, email TEXT, note TEXT);
CREATE TABLE speaker_aliases (
  alias TEXT NOT NULL, speaker_id TEXT NOT NULL REFERENCES speakers(id), PRIMARY KEY (alias, speaker_id));
CREATE TABLE series (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
  start_date TEXT, end_date TEXT, note TEXT, checked INTEGER NOT NULL DEFAULT 0,
  intro TEXT NOT NULL DEFAULT '');      -- series intro (big idea, flow line, theme verse), synopses.py
CREATE TABLE sermons (
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,                 -- YYYY-MM-DD
  title TEXT NOT NULL DEFAULT '',
  passage TEXT NOT NULL DEFAULT '',
  series_id INTEGER REFERENCES series(id),   -- NULL = standalone
  part TEXT,                          -- block / part / section label inside a series
  link TEXT NOT NULL DEFAULT '',      -- manuscript (Google Doc, handout, slides)
  video TEXT NOT NULL DEFAULT '',     -- YouTube (Danny's, else the app's match)
  video_checked TEXT NOT NULL DEFAULT '',  -- the video from verified.json, if Danny set one
  video_source TEXT NOT NULL DEFAULT '',   -- checked | auto | check (a possible match, not used until Danny confirms)
  video_candidate TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  no_sermon INTEGER NOT NULL DEFAULT 0,   -- a Sunday with no sermon (Serve Day)
  unknown INTEGER NOT NULL DEFAULT 0,     -- a Sunday not filled in yet
  draft INTEGER NOT NULL DEFAULT 0,       -- upcoming only: doc line has [DRAFT]
  checked INTEGER NOT NULL DEFAULT 0,     -- 1 = from verified.json (Danny checked it)
  source TEXT NOT NULL);                  -- verified | doc
CREATE INDEX sermons_date ON sermons(date);
CREATE TABLE sermon_speakers (
  sermon_id INTEGER NOT NULL REFERENCES sermons(id), speaker_id TEXT NOT NULL REFERENCES speakers(id),
  position INTEGER NOT NULL, PRIMARY KEY (sermon_id, speaker_id));
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE sermon_tags (
  sermon_id INTEGER NOT NULL REFERENCES sermons(id), tag_id INTEGER NOT NULL REFERENCES tags(id),
  PRIMARY KEY (sermon_id, tag_id));
CREATE TABLE manuscripts (
  sermon_id INTEGER PRIMARY KEY REFERENCES sermons(id), text TEXT NOT NULL, source TEXT, fetched TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""
FTS = "CREATE VIRTUAL TABLE manuscripts_fts USING fts5(title, passage, text)"  # text stored, so search can show snippets

# One spelling per tag. Anything not listed keeps the doc's wording.
TAG_NAMES = {"cnl": "Celebrate New Life", "cnl sunday": "Celebrate New Life", "cnl service": "Celebrate New Life",
             "celebrate new life": "Celebrate New Life", "live at campuses": "Live at Campuses",
             "lg kickoff": "LG Kickoff"}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def tag_name(t: str) -> str:
    t = t.strip()
    return TAG_NAMES.get(t.lower(), t)


def _split_tags(tags: List[str]) -> List[str]:
    out: List[str] = []
    for t in tags:
        if t.strip().upper() == "DRAFT":
            continue
        for p in re.split(r"\s*&\s*", t):
            n = tag_name(p)
            if n and n not in out:
                out.append(n)
    return out


def _speaker_ids(tag: str, date: str) -> List[str]:
    """A doc preacher tag -> speaker ids ("Danny and Buz", "Lauren / Randy / Danny")."""
    p = people.person(tag, date)
    if p:
        return [p["id"]]
    ids = []
    for part in re.split(r"\s*(?:/|&|,|\band\b)\s*", tag or "", flags=re.I):
        q = people.person(part, date)
        if q and q["id"] not in ids:
            ids.append(q["id"])
    return ids


def doc_lines() -> List[str]:
    """The preaching doc as the app last read it (data/cache.json), else the snapshot."""
    try:
        with open(os.path.join(HERE, "data", "cache.json")) as f:
            lines = json.load(f).get("lines")
        if lines:
            return lines
    except (OSError, ValueError):
        pass
    with open(os.path.join(HERE, "tests", "doc_snapshot.md")) as f:
        return f.read().split("\n")


def build(path: str = DB_PATH, lines: Optional[List[str]] = None, today: Optional[dt.date] = None) -> Dict:
    """Rebuild the database. Returns a report (counts and anything that needs Danny)."""
    with _build_lock:
        return _build(path, lines, today)


def _build(path: str, lines: Optional[List[str]], today: Optional[dt.date]) -> Dict:
    today = today or dt.date.today()
    with open(os.path.join(HERE, "verified.json")) as f:
        verified = json.load(f)
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    try:
        con.execute(FTS)
        fts = True
    except sqlite3.OperationalError:
        fts = False
    report: Dict = {"problems": []}

    for sp in people.SPEAKERS["speakers"]:
        con.execute("INSERT INTO speakers VALUES (?,?,?,?,?)",
                    (sp["id"], sp["name"], sp.get("kind"), sp.get("email") or None, sp.get("note")))
        for a in set(x.strip().lower() for x in sp["aliases"] + [sp["name"]]):
            con.execute("INSERT OR IGNORE INTO speaker_aliases VALUES (?,?)", (a, sp["id"]))

    tag_ids: Dict[str, int] = {}

    def add_tags(sid: int, names: List[str]) -> None:
        for n in names:
            n = tag_name(n)
            if n not in tag_ids:
                tag_ids[n] = con.execute("INSERT INTO tags(name) VALUES (?)", (n,)).lastrowid
            con.execute("INSERT OR IGNORE INTO sermon_tags VALUES (?,?)", (sid, tag_ids[n]))

    def add_speakers(sid: int, ids: List[str], where: str) -> None:
        for i, spk in enumerate(ids):
            if spk not in people.BY_ID:
                report["problems"].append("%s: speaker id %r not in speakers.json" % (where, spk))
                continue
            con.execute("INSERT INTO sermon_speakers VALUES (?,?,?)", (sid, spk, i))

    def add_series(name: str, dates: List[str], note: str, checked: int) -> int:
        s, n = slug(name), 1
        while con.execute("SELECT 1 FROM series WHERE slug=?", (s,)).fetchone():
            n += 1
            s = "%s-%d" % (slug(name), n)
        return con.execute("INSERT INTO series(name,slug,start_date,end_date,note,checked) VALUES (?,?,?,?,?,?)",
                           (name, s, min(dates), max(dates), note or None, checked)).lastrowid

    # 1. checked past Sundays
    last_checked = ""
    for grp in verified["series"]:
        standalone = grp["name"] == "Standalone"
        ser = None if standalone else add_series(grp["name"], [x["date"] for x in grp["sermons"]],
                                                  grp.get("note", ""), 1)
        for x in grp["sermons"]:
            sid = con.execute(
                "INSERT INTO sermons(date,title,passage,series_id,part,link,video,video_checked,note,no_sermon,unknown,checked,source)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,'verified')",
                (x["date"], x.get("title", ""), x.get("passage", ""), ser, x.get("part"), x.get("link", ""),
                 x.get("video", ""), x.get("video", ""), x.get("note", ""), int(bool(x.get("no_sermon"))),
                 int(bool(x.get("unknown")) or (not x.get("title") and not x.get("no_sermon"))))).lastrowid
            add_speakers(sid, x.get("speakers", []), x["date"])
            add_tags(sid, x.get("tags", []))
            last_checked = max(last_checked, x["date"])

    # 2. the doc's upcoming part, after the last checked Sunday
    lines = lines if lines is not None else doc_lines()
    parsed = preaching.parse(lines, today)
    for grp in parsed["series"]:
        rows = [s for s in grp["sermons"] if s["date"] > last_checked]
        if not rows:
            continue
        def holiday(s: Dict) -> bool:  # Easter and Palm Sunday are standalones (Danny: every past one, and Easter 2027)
            low = s["title"].lower()
            return low.startswith("easter") or "palm sunday" in low or \
                any(t.strip().lower() in ("easter", "palm sunday") for t in s["tags"])
        # the app's "Standalone" groups are standalones, not a series named "Standalone" (Danny, Dec 17, 2026)
        in_series = [] if grp["name"] == "Standalone" else [s for s in rows if not holiday(s)]
        ser = add_series(grp["name"], [s["date"] for s in in_series], "", 0) if in_series else None
        for s in rows:
            title = re.sub(r"^standalone:\s*", "", s["title"], flags=re.I)
            sid = con.execute(
                "INSERT INTO sermons(date,title,passage,series_id,link,description,draft,checked,source)"
                " VALUES (?,?,?,?,?,?,?,0,'doc')",
                (s["date"], title, s["passage"], None if ser is None or holiday(s) or title.lower().startswith("standalone") or
                 s["title"].lower().startswith("standalone") else ser, s.get("link") or "", s.get("description", ""),
                 int(s.get("draft", False)))).lastrowid
            ids = [] if preaching.unassigned(s["preacher"]) else _speaker_ids(s["preacher"], s["date"])
            if not ids and not preaching.unassigned(s["preacher"]):
                report["problems"].append("%s %s: preacher %r not in speakers.json" % (s["date"], title, s["preacher"]))
            add_speakers(sid, ids, s["date"])
            tags = _split_tags(s["tags"])
            low = title.lower()
            if "christmas eve" in low:
                tags.append("Christmas Eve")
            if low.startswith("easter") or low == "easter":
                tags.append("Easter")
            if "celebrate new life" in low:
                tags.append("Celebrate New Life")
            add_tags(sid, tags)

    # 2b. series intros and sermon descriptions (synopses.py keeps them; the doc's upcoming text is copied in)
    store = synopses.capture(synopses.doc_extras(lines))
    for name, ps in store["series"].items():
        con.execute("UPDATE series SET intro=? WHERE name=?", (synopses.text(ps), name))
    for date, ps in store["sermons"].items():
        con.execute("UPDATE sermons SET description=? WHERE date=?", (synopses.text(ps), date))
    report["synopses"] = {"series": con.execute("SELECT COUNT(*) FROM series WHERE intro!=''").fetchone()[0],
                          "sermons": con.execute("SELECT COUNT(*) FROM sermons WHERE description!=''").fetchone()[0]}

    # 3. YouTube: matched videos and caption transcripts (youtube.py keeps them in data/youtube.json)
    yt = youtube.load()
    for date, m in (yt.get("matches") or {}).items():
        url = "https://www.youtube.com/watch?v=" + m["video"]
        if m["how"] == "check":
            con.execute("UPDATE sermons SET video_candidate=?, video_source='check' WHERE date=? AND video=''", (url, date))
            continue
        con.execute("UPDATE sermons SET video=CASE WHEN video='' THEN ? ELSE video END, video_source=? WHERE date=?",
                    (url, m["how"], date))
        tp = youtube.transcript_path(m["video"])
        if os.path.exists(tp):
            with open(tp) as f:
                text = f.read()
            kind = ((yt.get("captions") or {}).get(m["video"]) or {}).get("kind") or ""
            for r in con.execute("SELECT id, title, passage FROM sermons WHERE date=? AND no_sermon=0", (date,)).fetchall():
                con.execute("INSERT OR REPLACE INTO manuscripts VALUES (?,?,?,?)",
                            (r[0], text, "youtube captions" + (" (%s)" % kind if kind else ""),
                             ((yt.get("captions") or {}).get(m["video"]) or {}).get("fetched")))
                if fts:
                    con.execute("INSERT INTO manuscripts_fts(rowid, title, passage, text) VALUES (?,?,?,?)",
                                (r[0], r[1], r[2], text))
    con.execute("INSERT INTO meta VALUES ('built', ?)", (dt.datetime.now().isoformat(timespec="seconds"),))
    con.execute("INSERT INTO meta VALUES ('last_checked', ?)", (last_checked,))
    con.execute("INSERT INTO meta VALUES ('fts', ?)", ("1" if fts else "0",))
    con.commit()

    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    report.update(
        built=dt.datetime.now().isoformat(timespec="seconds"), last_checked=last_checked, fts=fts,
        series=q("SELECT COUNT(*) FROM series"), sermons=q("SELECT COUNT(*) FROM sermons"),
        checked=q("SELECT COUNT(*) FROM sermons WHERE checked=1"), upcoming=q("SELECT COUNT(*) FROM sermons WHERE checked=0"),
        standalones=q("SELECT COUNT(*) FROM sermons WHERE series_id IS NULL"),
        no_sermon=q("SELECT COUNT(*) FROM sermons WHERE no_sermon=1"),
        unknown=[r[0] for r in con.execute("SELECT date FROM sermons WHERE unknown=1 ORDER BY date")],
        speakers=q("SELECT COUNT(*) FROM speakers"), tags=q("SELECT COUNT(*) FROM tags"),
        with_link=q("SELECT COUNT(*) FROM sermons WHERE link<>''"),
        with_video=q("SELECT COUNT(*) FROM sermons WHERE video<>''"),
        video_to_check=q("SELECT COUNT(*) FROM sermons WHERE video_source='check'"),
        manuscripts=q("SELECT COUNT(*) FROM manuscripts"),
        missing_sundays=_missing_sundays(con, "2021-09-12", last_checked))
    con.close()
    os.replace(tmp, path)
    return report


def _missing_sundays(con, start: str, end: str) -> List[str]:
    have = {r[0] for r in con.execute("SELECT date FROM sermons")}
    d, out = dt.date.fromisoformat(start), []
    while end and d.isoformat() <= end:
        if d.isoformat() not in have:
            out.append(d.isoformat())
        d += dt.timedelta(days=7)
    return out


def connect(path: str = DB_PATH) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con
