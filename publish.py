"""Publish a finished section of a devotional plan to the Upcoming Preaching Series doc.

Flow (Danny, Nov 30, 2026): mark a section Ready -> the app drafts the doc block (Claude writes the
big idea, flow line, theme verse and a short description per Sunday from Danny's notes) -> Danny edits
it -> Publish inserts it into the doc. Placeholder lines for those dates ("April 11 -", "May 30
[Memorial Day]", lines with no "|" and no preacher) are removed; a placeholder heading
("New Series: Mark?") left with no placeholder lines under it is removed too. Nothing else in the doc
is touched, and no other preacher's lines are moved.

Block format, one line per paragraph:
    #### Series name
    Big idea paragraph
    *Flow → line*
    Theme Verse: "..." (Ref)
    1. Title | Mark 1:1–15 | April 11, 2027 [Danny] [labels]
       description          (indented lines = soft line breaks inside that numbered item)
"""
import datetime as dt
import re
from typing import Dict, List, Optional, Tuple

import claude_api
import google_api
import people
import preaching

MONTHS_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]


def section_entries(plan: Dict, title: str) -> List[Dict]:
    """A series section's Sundays (standalone Sundays left out), or one standalone Sunday for "standalone:<date>"."""
    if title.startswith("standalone:"):
        return [x for x in plan["items"] if x["kind"] == "entry" and x["date"] == title.split(":", 1)[1]]
    out, on = [], False
    for x in plan["items"]:
        if x["kind"] == "heading":
            on = x["title"] == title
            continue
        if on and not x.get("standalone"):
            out.append(x)
    return out


def _date_text(iso: str) -> str:
    x = dt.date.fromisoformat(iso)
    return "%s %d, %d" % (MONTHS_FULL[x.month - 1], x.day, x.year)


def _series_name(title: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()


def sermon_line(book: str, x: Dict, n: int) -> str:
    who = x.get("preacher") or "Danny"
    tags = "".join(" [%s]" % l for l in x["labels"])
    passage = (book + " " + x["passage"]) if x["passage"] else ""
    return "%d. %s | %s | %s [%s]%s" % (n, x["title"] or passage, passage, _date_text(x["date"]), who, tags)


def _standalone(title: str) -> bool:
    return title.strip().lower().startswith("standalone")


def template(plan: Dict, title: str) -> str:
    es = [x for x in section_entries(plan, title) if x["passage"] or x["title"]]
    if _standalone(title):  # "Standalone: Title | Passage | Date [Danny]", one line each, no heading
        return "\n".join("Standalone: " + sermon_line(plan["name"], x, 1)[3:] for x in es)
    lines = ["#### " + _series_name(title), "Series big idea", ""]
    for n, x in enumerate(es, 1):
        lines.append(sermon_line(plan["name"], x, n))
        first = (x["note"] or "").strip().split("\n")[0]
        if first:
            lines.append("   " + first)
    return "\n".join(lines)


DRAFT_TASK = """Write the block Danny will publish to his Upcoming Preaching Series doc for one miniseries.
Output only the block, exactly in this format, nothing before or after:
#### {name}
<Series big idea: 2-4 plain sentences on what this miniseries is about and what it asks of the listener, from his notes>
*<flow line: the sermons' movement as short phrases joined with →>*
Theme Verse: "<verse text, NIV>" (<reference>)
<then each sermon line exactly as given below, each followed by 1-3 indented lines (three spaces) describing that sermon in his own words from his notes; shorten, don't add ideas he didn't write; if he has no notes for a Sunday, write one plain sentence from the passage and nothing more>
Sermon lines (keep them character for character):
{lines}"""


def draft(plan: Dict, title: str) -> str:
    es = [x for x in section_entries(plan, title) if x["passage"] or x["title"]]
    if not claude_api.configured() or _standalone(title):
        return template(plan, title)
    lines = "\n".join(sermon_line(plan["name"], x, n) for n, x in enumerate(es, 1))
    notes = "\n\n".join("%s (%s %s): %s" % (x["title"] or "untitled", plan["name"], x["passage"], x["note"] or "(no notes)")
                        for x in es)
    system = claude_api.DANNY_RULES + "\n\n" + DRAFT_TASK.format(name=_series_name(title), lines=lines)
    out = claude_api.chat(system, [{"role": "user", "content": "His notes for this miniseries:\n\n" + notes}], 2500)
    return out.strip().strip("`").strip()


# ---- writing to the doc ----
def _paragraphs(doc: Dict) -> List[Dict]:
    out = []
    for el in doc.get("body", {}).get("content", []):
        p = el.get("paragraph")
        if not p:
            continue
        text = "".join((e.get("textRun") or {}).get("content", "") for e in p.get("elements", []))
        out.append({"start": el["startIndex"], "end": el["endIndex"], "text": text.rstrip("\n"),
                    "style": p.get("paragraphStyle", {}).get("namedStyleType", "")})
    return out


def _is_placeholder(text: str) -> bool:
    t = text.replace("*", "").strip()
    m = preaching.DATE_RE.match(t)
    if not m or "|" in t:
        return False
    for tag in re.findall(r"\[([^\]]+)\]", t):
        if preaching.is_danny(tag) or people.person(tag) or tag.isupper() and len(tag) <= 3:
            return False
    rest = re.sub(r"\[[^\]]+\]", "", t[m.end():]).strip(" -–—:")
    return rest == ""


def plan_changes(doc: Dict, start: str, end: str) -> Tuple[int, List[Tuple[int, int, str]], str]:
    """-> (insert index, [(start, end, text) to delete], where it goes in words)."""
    ps = _paragraphs(doc)
    stop = next((i for i, p in enumerate(ps) if "PAST SERIES" in p["text"].upper()), len(ps))
    first = dt.date.fromisoformat(start)
    last = dt.date.fromisoformat(end)
    year = first.year
    anchor = None
    deletes = []
    for i in range(stop):
        t = ps[i]["text"].replace("*", "").replace("\\", "").strip()
        m = preaching.DATE_RE.search(t)
        if not m:
            continue
        x = preaching._date(m, first - dt.timedelta(days=30))
        if x < first:
            continue
        if anchor is None:
            anchor = i
        if first <= x <= last and _is_placeholder(t):
            deletes.append(i)
    if anchor is None:
        anchor = stop
    # a placeholder heading right above the anchor ("New Series: Mark?")
    j = anchor - 1
    while j >= 0 and not ps[j]["text"].strip():
        j -= 1
    if 0 <= j < stop:
        ht = ps[j]["text"].replace("*", "").strip()
        if ht and not preaching.DATE_RE.search(ht) and "|" not in ht and (ht.endswith("?") or ht.lower().startswith("new series")):
            under, k = [], j + 1
            while k < stop and "PAST SERIES" not in ps[k]["text"].upper():
                kt = ps[k]["text"].replace("*", "").strip()
                if kt and not preaching.DATE_RE.search(kt):
                    break
                if kt:
                    under.append(k)
                k += 1
            if all(u in deletes for u in under):
                deletes.append(j)
            anchor = j
    where = "before \"%s\"" % ps[anchor]["text"].replace("*", "").strip()[:60] if anchor < len(ps) else "at the end"
    dels = sorted({(ps[i]["start"], ps[i]["end"], ps[i]["text"].replace("*", "").strip()) for i in deletes}, reverse=True)
    return ps[anchor]["start"] if anchor < len(ps) else ps[-1]["end"] - 1, dels, where


def _requests(block: str, at: int, dels: List[Tuple[int, int, str]]) -> List[Dict]:
    """Delete placeholders (highest first), insert the block at `at`, then style it."""
    paras = []  # (text, kind)
    for line in block.splitlines():
        if not line.strip():
            continue
        if line.startswith("   ") and paras and paras[-1][1] == "item":
            paras[-1] = (paras[-1][0] + "\v" + line.strip(), "item")
        elif line.startswith("#### "):
            paras.append((line[5:].strip(), "heading"))
        elif re.match(r"^\d+\.\s", line):
            paras.append((re.sub(r"^\d+\.\s+", "", line).strip(), "item"))
        elif line.strip().startswith("*") and line.strip().endswith("*") and len(line.strip()) > 2:
            paras.append((line.strip().strip("*").strip(), "italic"))
        else:
            paras.append((line.strip(), "text"))
    paras.append(("", "text"))
    text = "\n".join(p[0] for p in paras) + "\n"
    reqs: List[Dict] = []
    for s, e, _ in dels:
        reqs.append({"deleteContentRange": {"range": {"startIndex": s, "endIndex": e}}})
    reqs.append({"insertText": {"location": {"index": at}, "text": text}})
    end = at + len(text)
    reqs.append({"updateTextStyle": {"range": {"startIndex": at, "endIndex": end}, "textStyle": {},
                                     "fields": "bold,italic,underline,link"}})
    reqs.append({"updateParagraphStyle": {"range": {"startIndex": at, "endIndex": end},
                                          "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "fields": "namedStyleType"}})
    reqs.append({"deleteParagraphBullets": {"range": {"startIndex": at, "endIndex": end}}})
    pos = at
    items = []
    for t, kind in paras:
        ln = len(t) + 1
        if kind == "heading":
            reqs.append({"updateParagraphStyle": {"range": {"startIndex": pos, "endIndex": pos + ln},
                                                  "paragraphStyle": {"namedStyleType": "HEADING_4"}, "fields": "namedStyleType"}})
        elif kind == "item":
            items.append((pos, pos + ln))
            title_end = pos + (t.find("|") if "|" in t else len(t.split("\v")[0]))
            reqs.append({"updateTextStyle": {"range": {"startIndex": pos, "endIndex": title_end}, "textStyle": {"bold": True},
                                             "fields": "bold"}})
        elif kind == "italic":
            reqs.append({"updateTextStyle": {"range": {"startIndex": pos, "endIndex": pos + ln - 1}, "textStyle": {"italic": True},
                                             "fields": "italic"}})
        pos += ln
    if items:
        reqs.append({"createParagraphBullets": {"range": {"startIndex": items[0][0], "endIndex": items[-1][1]},
                                                "bulletPreset": "NUMBERED_DECIMAL_ALPHA_ROMAN"}})
    return reqs


def preview(doc_id: str, plan: Dict, title: str) -> Dict:
    es = [x for x in section_entries(plan, title) if x["kind"] == "entry"]
    doc = google_api.document(doc_id)
    at, dels, where = plan_changes(doc, es[0]["date"], es[-1]["date"])
    return {"where": where, "removes": [t for _, _, t in sorted(dels)]}


def publish(doc_id: str, plan: Dict, title: str, block: str) -> Dict:
    es = [x for x in section_entries(plan, title) if x["kind"] == "entry"]
    doc = google_api.document(doc_id)
    at, dels, where = plan_changes(doc, es[0]["date"], es[-1]["date"])
    reqs = _requests(block, at, dels)
    google_api.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id, {"requests": reqs})
    return {"where": where, "removed": [t for _, _, t in sorted(dels)]}
