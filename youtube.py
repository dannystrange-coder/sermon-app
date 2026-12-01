"""Sermon videos and their captions from the 3Crosses YouTube channel (Danny asked, Dec 1, 2026).

What it does, at most once an hour (started from data.warmer):
  1. Checks which YouTube channel the app's Google sign-in speaks for. Caption downloads only work when
     that is the 3Crosses Church channel (danny@3crosses.church is a manager).
  2. Lists every upload on the channel (once a day): title, date, length, description.
  3. Matches videos to sermons by date and title (list_sermons() reads data/sermons.db). A video saved in
     verified.json always wins. "Full Sermon" uploads beat livestreams; "Going Deeper" and shorts are skipped.
  4. Downloads the English captions of matched videos, newest sermon first, as the sermon's manuscript
     (data/transcripts/<video id>.txt). Captions cost 250 quota units a video (list 50 + download 200),
     so a day's budget (DAILY_UNITS, under Google's 10,000) covers about 35 videos; the backlog fills in
     over several days on its own.
  5. Rewrites a Google Doc in Danny's Drive, "Sermon app: YouTube manuscripts", with what it matched,
     what needs checking, what has no video, and how many transcripts are left.
Everything it learns is in data/youtube.json; db.build() loads the matches (sermons.video, video_source)
and transcripts (manuscripts + manuscripts_fts) from there.
"""
import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time
from typing import Dict, List, Optional, Tuple

import requests

import google_api

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "data", "youtube.json")
TRANSCRIPTS = os.path.join(HERE, "data", "transcripts")
YT = "https://www.googleapis.com/youtube/v3"
CHANNEL_ID = os.environ.get("YOUTUBE_CHANNEL_ID", "UC9BGS0OJvXSv66OXl_zEZAw")  # 3Crosses Church (@3crosseschurch)
DAILY_UNITS = int(os.environ.get("YOUTUBE_DAILY_UNITS", "9000"))
RUN_EVERY = 3600
REPORT_TITLE = "Sermon app: YouTube manuscripts"
SKIP_TITLE = re.compile(r"going deeper|trailer|#shorts?\b|announcement|teaser|promo|worship set|baptism stor|"
                        r"3crosses ?u\b|devotional|worship service|exponential", re.I)
LATE_UPLOAD_DAYS = 150  # some 2021-22 sermons were uploaded weeks or months later; only a title match counts then
_lock = threading.Lock()
status: Dict = {"last_run": None, "error": None, "running": False}


class OutOfQuota(Exception):
    pass


# ---------- state ----------
def load() -> Dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(s: Dict) -> None:
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, STATE)


def transcript_path(video_id: str) -> str:
    return os.path.join(TRANSCRIPTS, video_id + ".txt")


def video_id(url: str) -> Optional[str]:
    m = re.search(r"(?:v=|youtu\.be/|/live/|/shorts/|/embed/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


# ---------- API with a daily budget ----------
def _spend(s: Dict, units: int) -> None:
    today = dt.date.today().isoformat()
    q = s.setdefault("quota", {})
    if q.get("day") != today:
        q.update(day=today, used=0)
    if q["used"] + units > DAILY_UNITS:
        raise OutOfQuota()
    q["used"] += units


def _get(s: Dict, path: str, params: Dict, units: int = 1) -> Dict:
    _spend(s, units)
    try:
        return google_api.youtube_get(YT + path, params)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 403 and "quota" in e.response.text.lower():
            s["quota"]["used"] = DAILY_UNITS
            raise OutOfQuota()
        raise


def _download(s: Dict, caption_id: str) -> str:
    _spend(s, 200)
    r = requests.get(YT + "/captions/" + caption_id, params={"tfmt": "srt"}, timeout=60,
                     headers={"Authorization": "Bearer " + google_api.youtube_access()})
    if r.status_code == 403 and "quota" in r.text.lower():
        s["quota"]["used"] = DAILY_UNITS
        raise OutOfQuota()
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


# ---------- 1. which channel the sign-in speaks for ----------
def check_channel(s: Dict) -> None:
    data = _get(s, "/channels", {"part": "id,snippet", "mine": "true"})
    items = data.get("items", [])
    s["signed_in_channel"] = {"id": items[0]["id"] if items else None,
                              "title": items[0]["snippet"]["title"] if items else None,
                              "checked": dt.datetime.now().isoformat(timespec="minutes")}


def can_download(s: Dict) -> bool:
    """Signed in as the channel, or a test download worked today (an Owner in YouTube Studio permissions
    signs in as their own channel but may still be allowed the 3Crosses captions)."""
    return (s.get("signed_in_channel") or {}).get("id") == CHANNEL_ID or \
        (s.get("probe") or {}).get("ok", False)


def probe(s: Dict) -> None:
    """Once a day while not signed in as the channel: try one matched video's captions."""
    day = dt.date.today().isoformat()
    if (s.get("probe") or {}).get("day") == day:
        return
    m = next((v for d, v in sorted((s.get("matches") or {}).items(), reverse=True) if v["how"] in ("auto", "checked")), None)
    if not m:
        return
    try:
        data = _get(s, "/captions", {"part": "snippet", "videoId": m["video"]}, units=50)
        ids = [t["id"] for t in data.get("items", [])]
        if ids:
            _download(s, ids[0])
        s["probe"] = {"day": day, "ok": True, "video": m["video"]}
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else 0
        s["probe"] = {"day": day, "ok": False, "video": m["video"], "error": "HTTP %s %s" % (
            code, (e.response.text[:200] if e.response is not None else ""))}


# ---------- 2. every upload on the channel ----------
def _seconds(iso: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + se


def _pacific_date(iso: str) -> str:
    """'2026-11-29T18:30:00Z' -> the Pacific date (UTC-8; close enough for matching by day)."""
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (t - dt.timedelta(hours=8)).date().isoformat()


def list_videos(s: Dict) -> None:
    uploads = "UU" + CHANNEL_ID[2:]
    ids: List[str] = []
    snip: Dict[str, Dict] = {}
    page = None
    while True:
        p = {"part": "snippet,contentDetails", "playlistId": uploads, "maxResults": 50}
        if page:
            p["pageToken"] = page
        data = _get(s, "/playlistItems", p)
        for it in data.get("items", []):
            vid = it["contentDetails"]["videoId"]
            ids.append(vid)
            snip[vid] = it["snippet"]
        page = data.get("nextPageToken")
        if not page:
            break
    videos: Dict[str, Dict] = {}
    for i in range(0, len(ids), 50):
        data = _get(s, "/videos", {"part": "snippet,contentDetails,liveStreamingDetails", "id": ",".join(ids[i:i + 50])})
        for v in data.get("items", []):
            live = v.get("liveStreamingDetails") or {}
            when = live.get("actualStartTime") or v["snippet"]["publishedAt"]
            videos[v["id"]] = {"title": v["snippet"]["title"], "published": when, "date": _pacific_date(when),
                               "seconds": _seconds(v["contentDetails"].get("duration", "")), "live": bool(live),
                               "description": (v["snippet"].get("description") or "")[:600]}
    s["videos"] = videos
    s["videos_listed"] = dt.datetime.now().isoformat(timespec="minutes")


# ---------- 3. match videos to sermons ----------
def _words(t: str) -> set:
    t = (t or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    t = re.sub(r"\(?full sermon\)?|\(easter\)|\|.*$|3crosses( church)?|sermon", " ", t)
    t = re.sub(r"(\w)'s?\b", r"\1", t)  # angels' / angel's / angels -> angel(s)
    return {w for w in re.findall(r"[a-z0-9']+", t) if len(w) > 2 and w not in ("the", "and", "for", "with", "you", "your")}


def _similar(a: str, b: str) -> float:
    x, y = _words(a), _words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _contained(a: str, b: str) -> bool:
    """Every word of sermon title a is in video title b ("Tamar" in "A Sacred Scandal: Tamar")."""
    x, y = _words(a), _words(b)
    return bool(x) and x <= y


def list_sermons() -> List[Dict]:
    """Sermons up to today from data/sermons.db (built by db.py), with any video already checked by Danny."""
    con = sqlite3.connect(os.path.join(HERE, "data", "sermons.db"))
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT s.id, s.date, s.title, s.checked, s.no_sermon, s.unknown, s.video_checked, "
                       "(SELECT group_concat(sp.name, ', ') FROM sermon_speakers x JOIN speakers sp ON sp.id = x.speaker_id "
                       " WHERE x.sermon_id = s.id ORDER BY x.position) AS speakers "
                       "FROM sermons s WHERE s.date <= ? ORDER BY s.date", (dt.date.today().isoformat(),)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def match(s: Dict, sermons: List[Dict]) -> None:
    videos = s.get("videos", {})
    taken = {}
    out: Dict[str, Dict] = {}
    for x in sermons:  # Danny's own links first
        vid = video_id(x.get("video_checked") or "")
        if vid:
            out[x["date"]] = {"video": vid, "how": "checked", "title": videos.get(vid, {}).get("title", "")}
            taken[vid] = x["date"]
    options: List[Tuple[float, str, str]] = []
    for x in sermons:
        if x["date"] in out or x["no_sermon"]:
            continue
        d = dt.date.fromisoformat(x["date"])
        for vid, v in videos.items():
            if vid in taken or SKIP_TITLE.search(v["title"]) or v["seconds"] and v["seconds"] < 8 * 60:
                continue
            gap = (dt.date.fromisoformat(v["date"]) - d).days
            sim = _similar(x["title"], v["title"])
            inside = _contained(x["title"], v["title"])
            if gap < -1 or gap > (LATE_UPLOAD_DAYS if sim >= 0.6 or inside else 9):
                continue
            if inside and gap <= 9:
                sim = max(sim, 0.6)
            score = 3.0 * sim - 0.25 * min(max(gap, 0), 9) - 0.01 * max(gap - 9, 0) - (1.0 if gap < 0 else 0)
            if "full sermon" in v["title"].lower():
                score += 2.0
            if v["seconds"] > 75 * 60 or v["live"]:
                score -= 1.0  # a whole service; the sermon is somewhere inside
            first = (x.get("speakers") or "").split(",")[0].split(" ")[0].lower()
            if first and first in (v["title"] + " " + v["description"]).lower():
                score += 0.5
            options.append((score, x["date"], vid))
    for score, date, vid in sorted(options, reverse=True):
        if date in out or vid in taken:
            continue
        v = videos[vid]
        sermon = next(x for x in sermons if x["date"] == date)
        whole = v["seconds"] > 75 * 60 or v["live"]
        gap = (dt.date.fromisoformat(v["date"]) - dt.date.fromisoformat(date)).days
        sim = _similar(sermon["title"], v["title"])
        if _contained(sermon["title"], v["title"]) and gap <= 9:
            sim = max(sim, 0.6)
        if sim >= 0.5 and not sermon["unknown"]:
            how = "auto"      # same title
        elif 0 <= gap <= 1 and not whole and not sermon["unknown"] and 12 * 60 <= v["seconds"] <= 70 * 60:
            how = "date"      # the sermon-length upload from that Sunday, under another title
        else:
            how = "check"     # not used until Danny confirms
        out[date] = {"video": vid, "how": how, "title": v["title"], "score": round(score, 2), "whole_service": whole}
        taken[vid] = date
    s["matches"] = out


# ---------- 4. captions -> manuscript text ----------
def srt_to_text(srt: str) -> str:
    """SRT captions -> plain paragraphs (a new paragraph after a pause of 2.5 s or more)."""
    paras: List[List[str]] = [[]]
    last_end = None
    for block in re.split(r"\r?\n\s*\r?\n", srt.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        t = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if t is None:
            continue
        a, b = [x.strip() for x in lines[t].split("-->")[:2]]
        start, end = _secs(a), _secs(b)
        text = re.sub(r"<[^>]+>", "", " ".join(lines[t + 1:])).strip()
        if not text:
            continue
        if last_end is not None and start - last_end >= 2.5 and paras[-1]:
            paras.append([])
        if not paras[-1] or paras[-1][-1] != text:
            paras[-1].append(text)
        last_end = end
    return "\n\n".join(" ".join(p) for p in paras if p).strip() + "\n"


def _secs(stamp: str) -> float:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", stamp)
    if not m:
        return 0.0
    h, mi, se, ms = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + se + ms / 1000.0


def fetch_captions(s: Dict, vid: str) -> Dict:
    data = _get(s, "/captions", {"part": "snippet", "videoId": vid}, units=50)
    tracks = [t for t in data.get("items", []) if (t["snippet"].get("language") or "").startswith("en")
              and t["snippet"].get("trackKind") != "forced"]
    if not tracks:
        return {"status": "none", "checked": dt.date.today().isoformat()}
    tracks.sort(key=lambda t: t["snippet"].get("trackKind") == "asr")  # a real caption track beats auto captions
    track = tracks[0]
    text = srt_to_text(_download(s, track["id"]))
    os.makedirs(TRANSCRIPTS, exist_ok=True)
    with open(transcript_path(vid), "w") as f:
        f.write(text)
    return {"status": "ok", "kind": track["snippet"].get("trackKind"), "words": len(text.split()),
            "fetched": dt.datetime.now().isoformat(timespec="minutes")}


# ---------- 5. the report doc ----------
def report_lines(s: Dict, sermons: List[Dict]) -> List[str]:
    m, caps, videos = s.get("matches", {}), s.get("captions", {}), s.get("videos", {})
    ch = s.get("signed_in_channel") or {}
    lines = [REPORT_TITLE, "Updated %s" % dt.datetime.now().strftime("%b %-d, %Y %-I:%M %p"), ""]
    lines.append("Signed in to YouTube as: %s" % (ch.get("title") or "no channel"))
    pr = s.get("probe") or {}
    if pr.get("ok") and ch.get("id") != CHANNEL_ID:
        lines.append("Caption test download worked on %s, so transcripts are downloading." % pr.get("day"))
    if not can_download(s):
        lines.append("Captions download only when the app's YouTube sign-in can read the 3Crosses Church channel's captions.")
        if pr.get("error"):
            lines.append("Test download on %s: %s" % (pr.get("day"), pr["error"]))
    lines.append("Videos on the channel: %d" % len(videos))
    preached = [x for x in sermons if not x["no_sermon"]]
    have = [x for x in preached if x["date"] in m]
    sure = [x for x in have if m[x["date"]]["how"] != "check"]
    done = [x for x in sure if (caps.get(m[x["date"]]["video"]) or {}).get("status") == "ok"]
    nocap = [x for x in sure if (caps.get(m[x["date"]]["video"]) or {}).get("status") == "none"]
    left = len(sure) - len(done) - len(nocap)
    lines += ["Sermons up to today: %d" % len(preached), "With a video: %d" % len(have),
              "Transcripts downloaded: %d" % len(done), "Videos with no English captions: %d" % len(nocap),
              "Transcripts still to download: %d (about %d a day)" % (left, max(1, DAILY_UNITS // 250)),
              "Quota used today: %s of %d" % ((s.get("quota") or {}).get("used", 0), DAILY_UNITS), ""]
    check = [x for x in have if m[x["date"]]["how"] == "check"]
    lines.append("Matches to check (%d)" % len(check))
    for x in check:
        v = m[x["date"]]
        lines.append("%s  %s (%s)  ->  %s  [%s]%s" % (x["date"], x["title"] or "Untitled", x["speakers"] or "no speaker",
                                                   v["title"], videos.get(v["video"], {}).get("date", "?"),
                                                   "  whole service" if v.get("whole_service") else ""))
        lines.append("    https://www.youtube.com/watch?v=" + v["video"])
    differ = [x for x in have if m[x["date"]]["how"] == "date"]
    lines += ["", "Matched by date, YouTube title differs (%d)" % len(differ)]
    for x in differ:
        v = m[x["date"]]
        lines.append("%s  %s (%s)  ->  YouTube: %s" % (x["date"], x["title"] or "Untitled", x["speakers"] or "no speaker", v["title"]))
    lines += ["", "No video found (%d)" % (len(preached) - len(have))]
    for x in preached:
        if x["date"] not in m:
            lines.append("%s  %s (%s)" % (x["date"], x["title"] or "Untitled", x["speakers"] or "no speaker"))
    lines += ["", "Matched by title (%d)" % (len(have) - len(check) - len(differ))]
    for x in have:
        v = m[x["date"]]
        if v["how"] == "auto" or v["how"] == "checked":
            st = (caps.get(v["video"]) or {}).get("status")
            lines.append("%s  %s  ->  %s  [%s]" % (x["date"], x["title"] or "Untitled", v["title"],
                                                  {"ok": "transcript", "none": "no captions"}.get(st or "", "transcript pending")))
    used = set(v["video"] for v in m.values())
    extra = [(v["date"], k, v) for k, v in videos.items() if k not in used and not SKIP_TITLE.search(v["title"])
             and v["seconds"] >= 8 * 60]
    lines += ["", "Channel videos not matched to a sermon, 8 minutes or longer (%d)" % len(extra)]
    for d, k, v in sorted(extra, reverse=True)[:150]:
        lines.append("%s  %s  (%d min)  https://www.youtube.com/watch?v=%s" % (d, v["title"], v["seconds"] // 60, k))
    if s.get("errors"):
        lines += ["", "Errors"] + s["errors"][-10:]
    return lines


def write_report(s: Dict, sermons: List[Dict]) -> None:
    text = "\n".join(report_lines(s, sermons)) + "\n"
    doc_id = s.get("report_doc")
    if not doc_id:
        doc_id = google_api.post("https://docs.googleapis.com/v1/documents", {"title": REPORT_TITLE})["documentId"]
        s["report_doc"] = doc_id
    doc = google_api.document(doc_id)
    end = doc["body"]["content"][-1]["endIndex"]
    reqs = []
    if end > 2:
        reqs.append({"deleteContentRange": {"range": {"startIndex": 1, "endIndex": end - 1}}})
    reqs.append({"insertText": {"location": {"index": 1}, "text": text}})
    google_api.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id, {"requests": reqs})


# ---------- the run ----------
def run(force: bool = False) -> Dict:
    """One pass. Safe to call often: it does nothing if it ran in the last hour (unless force)."""
    if not (google_api.configured() and google_api.connected()):
        return {"skipped": "Google not connected"}
    if not _lock.acquire(blocking=False):
        return {"skipped": "already running"}
    status["running"] = True
    try:
        s = load()
        untested = not can_download(s) and (s.get("probe") or {}).get("day") != dt.date.today().isoformat()
        if not force and not untested and s.get("last_run") and time.time() - s["last_run"] < RUN_EVERY:
            return {"skipped": "ran recently"}
        s["last_run"] = time.time()
        errors = s.setdefault("errors", [])
        fetched = 0
        try:
            day = dt.date.today().isoformat()
            if (s.get("signed_in_channel") or {}).get("checked", "")[:10] != day or not can_download(s):
                check_channel(s)
            if (s.get("videos_listed") or "")[:10] != day:
                list_videos(s)
            sermons = list_sermons()
            match(s, sermons)
            _save(s)
            if (s.get("signed_in_channel") or {}).get("id") != CHANNEL_ID:
                probe(s)
                _save(s)
            if can_download(s):
                caps = s.setdefault("captions", {})
                for x in sorted(sermons, key=lambda x: x["date"], reverse=True):
                    m = s["matches"].get(x["date"])
                    if not m or m["how"] == "check":
                        continue
                    c = caps.get(m["video"]) or {}
                    if c.get("status") == "ok" or c.get("checked", "") == day or (
                            c.get("status") == "none" and c.get("checked", "") >= (dt.date.today() - dt.timedelta(days=30)).isoformat()):
                        continue  # captions not there yet: look again in a month
                    try:
                        caps[m["video"]] = fetch_captions(s, m["video"])
                        fetched += 1
                    except OutOfQuota:
                        raise
                    except requests.HTTPError as e:
                        code = e.response.status_code if e.response is not None else 0
                        caps[m["video"]] = {"status": "error", "error": "HTTP %s" % code, "checked": day}
                        errors.append("%s %s: captions HTTP %s" % (day, m["video"], code))
                        if code in (401, 403):
                            break
                    _save(s)
        except OutOfQuota:
            pass
        except Exception as e:
            errors.append("%s %s: %s" % (dt.datetime.now().isoformat(timespec="minutes"), type(e).__name__, str(e)[:300]))
            status["error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
        del errors[:-30]
        _save(s)
        try:
            write_report(s, list_sermons())
            _save(s)
        except Exception as e:
            status["error"] = "report: %s: %s" % (type(e).__name__, str(e)[:300])
        status["last_run"] = dt.datetime.now().isoformat(timespec="minutes")
        return {"fetched": fetched, "matches": len(s.get("matches", {})), "videos": len(s.get("videos", {})),
                "quota_used": (s.get("quota") or {}).get("used"), "can_download": can_download(s),
                "signed_in_channel": s.get("signed_in_channel"), "report_doc": s.get("report_doc")}
    finally:
        status["running"] = False
        _lock.release()
