"""Series intros and sermon descriptions, kept by the app (Danny, Dec 3, 2026: step 1 of retiring the
Upcoming Preaching Series doc).

data/synopses.json is the store: {"series": {series name: [paragraphs]}, "sermons": {YYYY-MM-DD: [paragraphs]}}.
- First start: filled from seeds/synopses.json (the doc's PAST SERIES text as of Dec 3, 2026, matched to
  verified.json's dates and series).
- Every doc read: the doc's UPCOMING text is copied in for each upcoming series and Sunday, so when a Sunday
  passes (or the doc goes away) its text stays. Past entries are never touched by the doc.
db.build loads the store into series.intro and sermons.description.
"""
import datetime as dt
import json
import os
import re
import threading
from typing import Dict, List, Optional

import preaching

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "synopses.json")
SEED = os.path.join(HERE, "seeds", "synopses.json")
_lock = threading.Lock()


def load() -> Dict:
    for p in (PATH, SEED):
        if os.path.exists(p):
            with open(p) as f:
                d = json.load(f)
            d.setdefault("series", {})
            d.setdefault("sermons", {})
            d.setdefault("pending", {})
            return d
    return {"series": {}, "sermons": {}}


def save(d: Dict) -> None:
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, PATH)


def capture(extras: Dict) -> Dict:
    """extras = schedule.doc_extras(lines). Copies the doc's upcoming text into the store; returns the store."""
    with _lock:
        d = load()
        changed = not os.path.exists(PATH)
        pend = d.setdefault("pending", {})
        for kind, src in (("series", extras.get("series") or {}), ("sermons", extras.get("sermons") or {})):
            for key, paras in src.items():
                k = ("series:" if kind == "series" else "sermon:") + key
                if k in pend:
                    if pend[k] == paras:
                        continue  # the doc hasn't caught up with Danny's edit yet
                    pend.pop(k)
                    changed = True
                if paras and d[kind].get(key) != paras:
                    d[kind][key] = paras
                    changed = True
        if changed:
            save(d)
        return d


def text(paras: List[str]) -> str:
    return "\n".join(p for p in paras if p.strip())


def paras(t: str) -> List[str]:
    return [p.strip() for p in (t or "").split("\n") if p.strip()]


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


PLACEHOLDER_RE = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|November|December|"
                            r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+\d{1,2}\b", re.I)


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
        sl = preaching.parse_line(raw, dt.date.today())  # any sermon line, short forms too ("March 28 - Easter [Danny]")
        date = sl["date"] if sl else (_iso(s) if "|" in s else None)
        if date:
            cur_date, before_first = date, False
            sermons.setdefault(date, [])
            continue
        txt = clean(re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "• " if re.match(r"^\s*[-*]\s", raw) else "", raw))
        if not txt or txt in ("•",):
            continue
        if not raw.startswith(" ") and (PLACEHOLDER_RE.match(txt) or txt.lower().startswith("new series")):
            cur_date, before_first = None, False  # a placeholder date line or "New Series: Mark?" ends the Sunday above
            continue
        if before_first and cur_series:
            series[cur_series].append(txt)
        elif cur_date:
            sermons[cur_date].append(txt)
    return {"series": series, "sermons": sermons}


def get(kind: str, key: str) -> List[str]:
    d = load()
    return list((d["series"] if kind == "series" else d["sermons"]).get(key) or [])


def put(kind: str, key: str, ps: List[str], doc_text: Optional[List[str]] = None) -> None:
    """Danny's edit in the app. doc_text = what the doc still says when writing it there failed: capture()
    leaves this entry alone until the doc's text changes (then the doc wins again)."""
    with _lock:
        d = load()
        (d["series"] if kind == "series" else d["sermons"])[key] = [p.strip() for p in ps if p.strip()]
        pend = d.setdefault("pending", {})
        k = kind + ":" + key
        if doc_text is None:
            pend.pop(k, None)
        else:
            pend[k] = doc_text
        save(d)


def move_sermon(old: str, new: str) -> None:
    with _lock:
        d = load()
        if old in d["sermons"]:
            d["sermons"][new] = d["sermons"].pop(old)
            save(d)


def rename_series(old: str, new: str) -> None:
    with _lock:
        d = load()
        if old in d["series"]:
            d["series"][new] = d["series"].pop(old)
            save(d)
