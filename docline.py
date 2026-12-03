"""Edit one Sunday's line in the Upcoming Preaching Series doc from the app (Danny, Dec 3, 2026: "the app is the
primary. The app should push to the doc").

A sermon line's first line is `Title | Passage | Month D, YYYY [Preacher] [labels]` (title may carry a link and
[DRAFT]; "Standalone: " may lead). update() finds the line for a date and replaces only the parts that changed, in
place, right to left, keeping the rest of the paragraph (description, sub-points, styling) as it is:
  - preacher: the first [tag] after the date (added if there isn't one)
  - labels: the [tags] after the preacher (highlighted yellow, like the doc's own labels)
  - passage and title: only on three-part lines (title | passage | date); the title keeps its bold and link.
Short lines ("March 28 - Easter [Danny]") and CNL lines ("Celebrate New Life! | date | [AP] [CNL]") get preacher
and label changes only.
"""
import datetime as dt
import re
from typing import Dict, List, Optional

import google_api
import preaching

YELLOW = {"color": {"rgbColor": {"red": 1, "green": 1}}}


def _u16(t: str) -> int:
    return len(t.encode("utf-16-le")) // 2


def _paragraphs(doc: Dict) -> List[Dict]:
    out = []
    for el in doc.get("body", {}).get("content", []):
        p = el.get("paragraph")
        if not p:
            continue
        els = p.get("elements", [])
        text = "".join((e.get("textRun") or {}).get("content", "") for e in els)
        out.append({"start": el["startIndex"], "text": text, "elements": els})
    return out


def find(doc: Dict, date: str) -> Optional[Dict]:
    """The paragraph whose first line carries this Sunday's date, above PAST SERIES."""
    target = dt.date.fromisoformat(date)
    for p in _paragraphs(doc):
        if "PAST SERIES" in p["text"].upper():
            break
        first = re.split(r"[\v\n]", p["text"])[0]
        m = preaching.DATE_RE.search(first)
        if m and preaching._date(m, target - dt.timedelta(days=60)) == target:
            return dict(p, first=first, m=m)
    return None


def _style_at(p: Dict, k: int) -> Dict:
    """textStyle of the run covering character k of the paragraph."""
    pos = 0
    for e in p["elements"]:
        t = (e.get("textRun") or {}).get("content", "")
        if pos <= k < pos + len(t):
            return e["textRun"].get("textStyle", {})
        pos += len(t)
    return {}


def current(p: Dict) -> Dict:
    first, m = p["first"], p["m"]
    tags = list(preaching.TAG_RE.finditer(first, m.end()))
    out = {"preacher": tags[0].group(1).strip() if tags else "", "labels": [t.group(1).strip() for t in tags[1:]],
           "title": None, "passage": None}
    parts = _parts(first, m)
    if parts:
        out["title"] = first[parts["title"][0]:parts["title"][1]]
        out["passage"] = first[parts["passage"][0]:parts["passage"][1]]
    return out


def _parts(first: str, m) -> Optional[Dict]:
    """Character spans of title and passage on a three-part line, else None."""
    p1 = first.find("|")
    p2 = first.find("|", p1 + 1) if p1 >= 0 else -1
    if p1 < 0 or p2 < 0 or m.start() < p2:
        return None
    a = len(first) - len(first.lstrip())
    lead = re.match(r"\s*(\d+\.\s+|standalone:\s*)", first[:p1], re.I)
    if lead:
        a = lead.end()
    zone = first[a:p1]
    tag = re.search(r"\s*\[[^\]]*\]\s*$", zone)  # [DRAFT] after the title
    b = a + (tag.start() if tag else len(zone.rstrip()))
    pa = p1 + 1 + (len(first[p1 + 1:p2]) - len(first[p1 + 1:p2].lstrip()))
    pb = p1 + 1 + len(first[p1 + 1:p2].rstrip())
    return {"title": (a, b), "passage": (pa, pb)}


def requests(p: Dict, title: Optional[str] = None, passage: Optional[str] = None, preacher: Optional[str] = None,
             labels: Optional[List[str]] = None) -> List[Dict]:
    first, m = p["first"], p["m"]
    cur = current(p)
    tags = list(preaching.TAG_RE.finditer(first, m.end()))
    base = p["start"]
    at = lambda k: base + _u16(p["text"][:k])  # noqa: E731
    edits = []  # (start char, end char, new text, kind)
    if labels is not None and tags and [x.strip() for x in labels if x.strip()] != cur["labels"]:
        new = "".join(" [%s]" % x.strip() for x in labels if x.strip())
        edits.append((tags[0].end(), len(first.rstrip()), new, "labels"))
    if preacher is not None and (preacher.strip() or "?") != cur["preacher"]:
        who = preacher.strip() or "?"
        if tags:
            edits.append((tags[0].start(1), tags[0].end(1), who, "preacher"))
        else:
            edits.append((m.end(), m.end(), " [%s]" % who, "preacher"))
            if labels:
                edits.append((m.end(), m.end(), "".join(" [%s]" % x.strip() for x in labels if x.strip()), "labels"))
    parts = _parts(first, m)
    if parts and passage is not None and passage.strip() and passage.strip() != cur["passage"]:
        edits.append((parts["passage"][0], parts["passage"][1], passage.strip(), "passage"))
    if parts and title is not None and title.strip() and title.strip() != cur["title"]:
        edits.append((parts["title"][0], parts["title"][1], title.strip(), "title"))
    reqs: List[Dict] = []
    for a, b, new, kind in sorted(edits, key=lambda e: (-e[0], e[3] != "labels")):
        keep = _style_at(p, a) if kind == "title" else {}
        s, e = at(a), at(b)
        if e > s:
            reqs.append({"deleteContentRange": {"range": {"startIndex": s, "endIndex": e}}})
        if not new:
            continue
        reqs.append({"insertText": {"location": {"index": s}, "text": new}})
        rng = {"startIndex": s, "endIndex": s + _u16(new)}
        if kind == "title":
            st = {"bold": bool(keep.get("bold"))}
            fields = "bold,backgroundColor"
            if keep.get("link"):
                st["link"] = keep["link"]
                fields += ",link"
            reqs.append({"updateTextStyle": {"range": rng, "textStyle": st, "fields": fields}})
        elif kind == "labels":
            reqs.append({"updateTextStyle": {"range": rng, "textStyle": {"bold": False}, "fields": "bold,backgroundColor,link"}})
            pos = s
            for x in [x.strip() for x in labels or [] if x.strip()]:
                pos += 1  # the space
                n = _u16("[%s]" % x)
                reqs.append({"updateTextStyle": {"range": {"startIndex": pos, "endIndex": pos + n},
                                                 "textStyle": {"backgroundColor": YELLOW}, "fields": "backgroundColor"}})
                pos += n
        # preacher and passage take the style of the text around them
    return reqs


def update(doc_id: str, date: str, title: Optional[str] = None, passage: Optional[str] = None,
           preacher: Optional[str] = None, labels: Optional[List[str]] = None) -> Dict:
    """-> {"found": bool, "changed": [kinds], "line": the first line before}."""
    doc = google_api.document(doc_id)
    p = find(doc, date)
    if not p:
        return {"found": False, "changed": []}
    reqs = requests(p, title, passage, preacher, labels)
    if reqs:
        google_api.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id,
                        {"requests": reqs, "writeControl": {"requiredRevisionId": doc["revisionId"]}})
    return {"found": True, "changed": [r for r in ("title", "passage", "preacher", "labels") if _changed(p, r, title, passage, preacher, labels)],
            "line": p["first"]}


def _changed(p: Dict, kind: str, title, passage, preacher, labels) -> bool:
    cur = current(p)
    if kind == "preacher":
        return preacher is not None and (preacher.strip() or "?") != cur["preacher"]
    if kind == "labels":
        return labels is not None and [x.strip() for x in labels if x.strip()] != cur["labels"]
    if kind == "passage":
        return cur["passage"] is not None and passage is not None and bool(passage.strip()) and passage.strip() != cur["passage"]
    return cur["title"] is not None and title is not None and bool(title.strip()) and title.strip() != cur["title"]


# --- Descriptions and series intros (Danny, Dec 3, 2026: edit synopses in the app, pushed to the doc) ---

def _blocks(doc: Dict) -> List[Dict]:
    """Body paragraphs with text, start/end index and named style, down to PAST SERIES."""
    out = []
    for el in doc.get("body", {}).get("content", []):
        p = el.get("paragraph")
        if not p:
            continue
        text = "".join((e.get("textRun") or {}).get("content", "") for e in p.get("elements", []))
        if "PAST SERIES" in text.upper():
            break
        out.append({"start": el["startIndex"], "end": el["endIndex"], "text": text,
                    "style": (p.get("paragraphStyle") or {}).get("namedStyleType", ""),
                    "dated": bool(preaching.DATE_RE.search(re.split(r"[\v\n]", text)[0])) and "|" in text.split("\v")[0]})
    return out


def _plain(reqs: List[Dict], s: int, text: str) -> None:
    reqs.append({"insertText": {"location": {"index": s}, "text": text}})
    reqs.append({"updateTextStyle": {"range": {"startIndex": s, "endIndex": s + _u16(text)},
                                     "textStyle": {}, "fields": "bold,italic,underline,backgroundColor,link"}})


def description_requests(doc: Dict, date: str, paras: List[str]) -> Optional[List[Dict]]:
    """Replace the text under a Sunday's line (after its first line, through any following paragraphs up to the
    next Sunday or heading) with paras, as soft line breaks in the Sunday's own paragraph. None = no line."""
    p = find(doc, date)
    if not p:
        return None
    bl = _blocks(doc)
    i = next(k for k, b in enumerate(bl) if b["start"] == p["start"])
    j = i
    while j + 1 < len(bl) and not bl[j + 1]["dated"] and not bl[j + 1]["style"].startswith("HEADING"):
        j += 1
    while j > i and not bl[j]["text"].strip():
        j -= 1
    first = p["first"]
    rest = p["text"][len(first):]
    sep = re.match(r"\v*", rest).group(0) or "\v"
    a = p["start"] + _u16(first)
    b = bl[j]["end"] - 1
    reqs: List[Dict] = []
    if b > a:
        reqs.append({"deleteContentRange": {"range": {"startIndex": a, "endIndex": b}}})
    text = sep.join(x.strip() for x in paras if x.strip())
    if text:
        _plain(reqs, a, sep + text)
    return reqs


def intro_requests(doc: Dict, series: str, paras: List[str]) -> Optional[List[Dict]]:
    """Replace the paragraphs between a series heading and its first Sunday. Theme Verse is underlined and a
    flow line (with →) italic, like publish.py writes them. None = heading not found."""
    import synopses
    bl = _blocks(doc)
    want = synopses.clean(series).lower()
    i = next((k for k, b in enumerate(bl) if b["style"].startswith("HEADING") and
              synopses.clean(b["text"]).lower() == want), None)
    if i is None:
        return None
    j = i + 1
    while j < len(bl) and not bl[j]["dated"] and not bl[j]["style"].startswith("HEADING"):
        j += 1
    region = bl[i + 1:j]
    while len(region) > 1 and not region[-1]["text"].strip():
        region = region[:-1]
    paras = [x.strip() for x in paras if x.strip()]
    reqs: List[Dict] = []
    if region:
        joiner = "\n\n" if any(not x["text"].strip() for x in region) else "\n"
        base, end = region[0]["start"], region[-1]["end"] - 1
        if end > base:
            reqs.append({"deleteContentRange": {"range": {"startIndex": base, "endIndex": end}}})
        if not paras:
            return reqs
        _plain(reqs, base, joiner.join(paras))
    else:
        if not paras:
            return []
        joiner = "\n"
        base = bl[i]["end"]  # where the first Sunday's paragraph starts: new paragraphs go in front of it
        text = joiner.join(paras) + "\n"
        rng = {"startIndex": base, "endIndex": base + _u16(text)}
        reqs.append({"insertText": {"location": {"index": base}, "text": text}})
        reqs.append({"updateParagraphStyle": {"range": rng, "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                                              "fields": "namedStyleType"}})
        reqs.append({"deleteParagraphBullets": {"range": rng}})
        reqs.append({"updateTextStyle": {"range": rng, "textStyle": {}, "fields": "bold,italic,underline,backgroundColor,link"}})
    pos = base  # light formatting: Theme Verse underlined, a flow line (with →) italic
    for para in paras:
        if para.lower().startswith("theme verse"):
            reqs.append({"updateTextStyle": {"range": {"startIndex": pos, "endIndex": pos + _u16("Theme Verse")},
                                             "textStyle": {"underline": True}, "fields": "underline"}})
        elif "→" in para:
            reqs.append({"updateTextStyle": {"range": {"startIndex": pos, "endIndex": pos + _u16(para)},
                                             "textStyle": {"italic": True}, "fields": "italic"}})
        pos += _u16(para) + _u16(joiner)
    return reqs


def write_synopsis(doc_id: str, kind: str, key: str, paras: List[str]) -> bool:
    """kind 'sermon' (key = date) or 'series' (key = series name). -> False when the doc has no place for it."""
    doc = google_api.document(doc_id)
    reqs = description_requests(doc, key, paras) if kind == "sermon" else intro_requests(doc, key, paras)
    if reqs is None:
        return False
    if reqs:
        google_api.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id,
                        {"requests": reqs, "writeControl": {"requiredRevisionId": doc["revisionId"]}})
    return True
