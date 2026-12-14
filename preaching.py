"""Reads the Upcoming Preaching Series doc into series and sermons.

The doc is turned into markdown-style lines (docs_to_lines for the Google Docs API, or a markdown
export for tests). A sermon line looks like
    [Title](link) [DRAFT] | Passage | December 20, 2026 [Danny] [Special tag]
    Celebrate New Life! | January 24, 2027 | [AP] [CNL]
Series headings are heading lines (#### Waiting: The Story of Christmas). Reading stops at "PAST SERIES".
"""
import datetime as dt
import html
import re
from typing import Dict, List, Optional

MONTHS = ("January February March April May June July August September October "
          "November December").split()
DATE_RE = re.compile(r"(%s)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(\d{4}))?" % "|".join(MONTHS))
TAG_RE = re.compile(r"\[([^\[\]]+)\](?!\()")
LINK_RE = re.compile(r"\[([^\[\]]*)\]\((https?://[^)\s]+)\)")
DANNY = ("danny", "ds", "danny strange")


def _clean(s: str) -> str:
    s = html.unescape(s.replace("&#10;", "\n"))
    s = s.replace("\\", "").replace("*", "")
    return s


def docs_to_lines(doc: Dict) -> List[str]:
    """Google Docs API documents.get JSON -> markdown-style lines (headings as #, links as [text](url))."""
    lines = []
    for el in doc.get("body", {}).get("content", []):
        p = el.get("paragraph")
        if not p:
            continue
        parts = []
        for e in p.get("elements", []):
            tr = e.get("textRun")
            if not tr:
                continue
            text = tr.get("content", "")
            url = (tr.get("textStyle", {}).get("link") or {}).get("url")
            if url and text.strip():
                parts.append("[%s](%s)" % (text.strip(), url) + (" " if text.endswith(" ") else ""))
            else:
                parts.append(text)
        text = "".join(parts).rstrip("\n")
        style = p.get("paragraphStyle", {}).get("namedStyleType", "")
        m = re.match(r"HEADING_(\d)", style)
        if m:
            text = "#" * int(m.group(1)) + " " + text
        elif style == "TITLE":
            text = "# " + text
        for i, ln in enumerate(text.split("\v")):  # soft line breaks inside a paragraph
            lines.append(ln if i == 0 else "    " + ln)
    return lines


def _date(m, today: dt.date) -> dt.date:
    mon = MONTHS.index(m.group(1)) + 1
    day = int(m.group(2))
    if m.group(3):
        return dt.date(int(m.group(3)), mon, day)
    d = dt.date(today.year, mon, day)
    if d < today - dt.timedelta(days=60):
        d = dt.date(today.year + 1, mon, day)
    return d


# No preacher assigned yet (Danny, Dec 3, 2026: new series go in with [?]; preachers are assigned later).
UNASSIGNED = {"", "?", "??", "???", "tbd", "tba"}


def unassigned(preacher: str) -> bool:
    return (preacher or "").strip().lower() in UNASSIGNED


def is_danny(preacher: str) -> bool:
    return preacher.strip().lower() in DANNY


def parse_line(raw: str, today: dt.date) -> Optional[Dict]:
    line = _clean(raw).strip()
    line = re.sub(r"^(\d+\.|[-•])\s+", "", line)
    first = line.split("\n")[0]
    m = DATE_RE.search(first)
    if not m or "[" not in first[m.end():] + first:
        return None
    if "|" not in first:
        # short form: "March 28 - Easter [Danny]"
        lead = first[:m.start()].strip()
        rest = first[m.end():]
        tags = TAG_RE.findall(rest)
        if lead or not tags:
            return None
        title = TAG_RE.sub("", rest).strip(" -–—:|")
        if not title:
            return None
        preacher = tags[0].strip()
        others = [t.strip() for t in tags[1:]]
        date = _date(m, today)
        return {"title": title, "passage": "", "date": date.isoformat(), "preacher": preacher,
                "danny": is_danny(preacher), "tags": others, "draft": any(t.upper() == "DRAFT" for t in others),
                "link": None, "description": ""}
    date = _date(m, today)
    link = None
    lm = LINK_RE.search(first)
    if lm:
        link = lm.group(2)
        first = first[:lm.start()] + lm.group(1) + first[lm.end():]
        m = DATE_RE.search(first)
    before, after = first[:m.start()], first[m.end():]
    after_tags = TAG_RE.findall(after)
    before_tags = TAG_RE.findall(before)
    preacher = after_tags[0].strip() if after_tags else (before_tags[-1].strip() if before_tags else "")
    tags = [t.strip() for t in before_tags + after_tags[1:] if t.strip() and t.strip() != preacher]
    if not after_tags and before_tags:
        tags = [t.strip() for t in before_tags[:-1]]
    parts = [p.strip() for p in TAG_RE.sub("", before).split("|")]
    parts = [p for p in parts if p]
    title = parts[0] if parts else ""
    passage = parts[1] if len(parts) > 1 else ""
    desc = "\n".join(x.strip() for x in _clean(raw).split("\n")[1:] if x.strip())
    return {"title": title.strip(" |"), "passage": passage.strip(" |"), "date": date.isoformat(),
            "preacher": preacher, "danny": is_danny(preacher), "tags": tags,
            "draft": any(t.upper() == "DRAFT" for t in tags), "link": link, "description": desc}


def parse(lines: List[str], today: Optional[dt.date] = None) -> Dict:
    """-> {"series": [{"name", "sermons": [...]}], "sermons": [...]} for the UPCOMING part of the doc."""
    today = today or dt.date.today()
    series: List[Dict] = []
    cur = None
    sermons: List[Dict] = []
    last = None
    for raw in lines:
        txt = _clean(raw).strip()
        if raw.lstrip().startswith("#"):
            name = txt.lstrip("#").strip()
            if "PAST SERIES" in name.upper():
                break
            if "UPCOMING SERIES" in name.upper() or not name:
                continue
            cur = {"name": name, "sermons": []}
            series.append(cur)
            last = None
            continue
        s = parse_line(raw, today)
        if s:
            if cur is None:
                cur = {"name": "Standalone", "sermons": []}
                series.append(cur)
            s["series"] = cur["name"]
            special = any(k in s["title"].lower() for k in ("celebrate new life", "standalone", "easter", "christmas")) or \
                any(t.upper().startswith("CNL") for t in s["tags"]) or s["date"][5:] == "12-24"
            s["special"] = special
            s["id"] = s["date"] + "-" + re.sub(r"[^a-z0-9]+", "-", s["title"].lower()).strip("-")[:40]
            cur["sermons"].append(s)
            sermons.append(s)
            last = s
            continue
        # description lines under a sermon (indented in the doc)
        if last is not None and txt and (raw.startswith(" ") or raw.startswith("\t")) and not last["description"]:
            last["description"] = txt
    series = [x for x in series if x["sermons"]]
    for x in series:
        x["start"] = min(s["date"] for s in x["sermons"])
    sermons.sort(key=lambda s: s["date"])
    return {"series": series, "sermons": sermons}
