"""Devotional stage: a book's passage outline, Danny's notes on each passage, and a series-planning conversation.

Stored in data/devotional.json on the Mac mini. Every save also rewrites a Google Doc copy of the notes
("<Book> devotional notes", in Danny's Drive) so nothing lives only on the Mac mini.
"""
import datetime as dt
import json
import os
import re
import threading
from typing import Dict, List, Optional

import claude_api
import google_api
import people

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(HERE, "data", "devotional.json")
_lock = threading.Lock()
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
ENTRY_RE = re.compile(r"^(%s)[a-z]*\.?\s+(\d{1,2})(?:,\s*(\d{4}))?\s*(?:\(([^)]*)\))?\s*:?\s*(.*)$" % "|".join(MONTHS))
PASSAGE_RE = re.compile(r"^\d+:\d+[a-z]?(?:\s*[-–—]\s*\d+(?::\d+)?[a-z]?)?$")
def _load() -> Dict:
    try:
        with open(STORE) as f:
            d = json.load(f)
    except Exception:
        return {"plans": []}
    for p in d.get("plans", []):  # Sundays under a "Standalone" heading are standalones, however they were saved
        on = False
        for e in p.get("items") or []:
            if e["kind"] == "heading":
                on = _is_standalone_heading(e["title"])
            elif on:
                e["standalone"] = True
    return d


def _save(d: Dict) -> None:
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, STORE)


def parse_plan(text: str, start_year: int) -> List[Dict]:
    """Danny's series plan as he writes it:
        Stronger (Spring LG begins)                 <- section heading
        Apr 11, 2027: The Messiah (1:1–15)          <- a Sunday: title (passage)
        John comes to prepare...                    <- notes (any lines under it)
        May 9: His Compassion (2:18-22) [Mother's Day]
        May 30 (Memorial Day): 3:20–35              <- passage only, label in parentheses
        Aug 15: CNL, no sermon                      <- no passage
        Nov 7                                       <- date only
    The year carries forward and rolls over in January."""
    out: List[Dict] = []
    year, last_month = start_year, 0
    lines = [l.rstrip() for l in text.splitlines()]
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            if out and out[-1]["kind"] == "entry" and out[-1]["note"]:
                out[-1]["note"] += "\n"
            continue
        m = ENTRY_RE.match(line)
        if m:
            mon = MONTHS.index(m.group(1)) + 1
            if m.group(3):
                year = int(m.group(3))
            elif mon < last_month:
                year += 1
            last_month = mon
            labels = [x.strip() for x in (m.group(4) or "").split(",") if x.strip()]
            rest = m.group(5).strip()
            standalone = False
            sm = re.search(r"(?:^|\s)[-–—]?\s*standalone\b\s*:?", rest, re.I)
            if sm:
                standalone = True
                rest = (rest[:sm.start()] + " " + rest[sm.end():]).strip(" -–—:")
            lm = re.fullmatch(r"\(([^)]*)\)", rest)
            if lm and not re.search(r"\d+:\d+", lm.group(1)):
                labels += [x.strip() for x in lm.group(1).split(",") if x.strip()]
                rest = ""
            preacher = ""
            for tag in re.findall(r"\[([^\]]+)\]", rest):
                tag = tag.strip()
                if not preacher and (people.person(tag) or tag.lower() in ("danny", "ds")):
                    preacher = tag
                else:
                    labels.append(tag)
            rest = re.sub(r"\s*\[[^\]]+\]", "", rest).strip()
            title, passage = rest, ""
            pm = re.search(r"\(([^)]*\d+:\d+[^)]*)\)\s*$", rest)
            if pm:
                passage, title = pm.group(1).strip(), rest[:pm.start()].strip()
            elif PASSAGE_RE.match(rest):
                passage, title = rest, ""
            out.append({"kind": "entry", "date": "%04d-%02d-%02d" % (year, mon, int(m.group(2))), "title": title,
                        "passage": passage, "labels": labels, "preacher": preacher, "standalone": standalone,
                        "note": "", "updated": None})
            continue
        nxt = next((l.strip() for l in lines[i + 1:] if l.strip()), "")
        is_heading = len(line) < 70 and not line.endswith((".", "”", '"', "!", "?")) and (not out or out[-1]["kind"] != "entry" or not out[-1]["note"] or ENTRY_RE.match(nxt))
        if is_heading and (ENTRY_RE.match(nxt) or not nxt):
            out.append({"kind": "heading", "title": line})
        elif out and out[-1]["kind"] == "entry":
            e = out[-1]
            sep = "" if not e["note"] else ("\n" if e["note"].endswith("\n") else "\n")
            e["note"] = e["note"] + sep + line
        else:
            out.append({"kind": "heading", "title": line})
    under_standalone = False
    for e in out:
        if e["kind"] == "heading":
            under_standalone = _is_standalone_heading(e["title"])
        elif under_standalone:
            e["standalone"] = True  # a "Standalone" section: every Sunday in it stands alone
        if e["kind"] == "entry":
            e["note"] = re.sub(r"\n{3,}", "\n\n", e["note"]).strip()
    return out


def _is_standalone_heading(title: str) -> bool:
    return bool(re.fullmatch(r"\s*standalones?\s*", title, re.I))


def plan_text(plan: Dict) -> str:
    """The plan back as text, without notes (for Edit plan)."""
    lines, year, in_sa = [], None, False
    for e in plan["items"]:
        if e["kind"] == "heading":
            if lines:
                lines.append("")
            lines.append(e["title"])
            in_sa = _is_standalone_heading(e["title"])
            continue
        x = dt.date.fromisoformat(e["date"])
        head = "%s %d" % (MONTHS[x.month - 1], x.day) + (", %d" % x.year if x.year != year else "")
        year = x.year
        if e["labels"]:
            head += " (%s)" % ", ".join(e["labels"])
        body = e["title"] + (" (%s)" % e["passage"] if e["title"] and e["passage"] else e["passage"])
        if e.get("preacher"):
            body += " [%s]" % e["preacher"]
        if e.get("standalone") and not in_sa:
            body = (body + " - standalone").strip()
        body = body.strip()
        lines.append(head + ((" " + body if body.startswith("- ") else ": " + body) if body else ""))
    return "\n".join(lines)


def _norm_passage(p: str) -> str:
    """'2:1–2:17' == '2:1-17' == '2:1 - 17'."""
    p = re.sub(r"\s+", "", (p or "").lower())
    p = re.sub(r"[–—-]+", "-", p)
    m = re.fullmatch(r"(\d+):(\S+?)-(\d+):(\S+)", p)
    if m and m.group(1) == m.group(3):
        p = "%s:%s-%s" % (m.group(1), m.group(2), m.group(4))
    return p


def _carry_notes(plan: Dict, new: List[Dict]) -> None:
    """Move every written note onto the new plan. Match by passage (ignoring dash and spacing differences),
    then by date, then by title. A note never disappears: one whose Sunday is gone is kept in plan["loose_notes"]."""
    olds = [e for e in plan.get("items", []) if e["kind"] == "entry" and e["note"]]
    olds += [dict(e, kind="entry") for e in plan.get("loose_notes", [])]
    used = set()
    entries = [e for e in new if e["kind"] == "entry"]

    def place(key) -> None:
        for i, old in enumerate(olds):
            if i in used:
                continue
            for e in entries:
                if not e["note"] and key(old) and key(old) == key(e):
                    e["note"], e["updated"] = old["note"], old.get("updated")
                    used.add(i)
                    break

    place(lambda e: _norm_passage(e.get("passage", "")))
    place(lambda e: e.get("date", ""))
    place(lambda e: (e.get("title") or "").strip().lower())
    plan["loose_notes"] = [{"date": o.get("date", ""), "title": o.get("title", ""), "passage": o.get("passage", ""),
                            "note": o["note"], "updated": o.get("updated")} for i, o in enumerate(olds) if i not in used]


def restore_seed_notes() -> None:
    """One-time repair (Dec 1, 2026): an Edit plan save dropped the Apr 11, 2027 note (The Messiah).
    Put back any note from seeds/<book>.txt whose Sunday is now empty. Runs once per book."""
    folder = os.path.join(HERE, "seeds")
    if not os.path.isdir(folder):
        return
    restored = []
    with _lock:
        d = _load()
        for f in sorted(os.listdir(folder)):
            if not f.endswith(".txt"):
                continue
            plan = next((p for p in d["plans"] if p["name"].lower() == f[:-4].lower() and p.get("items")), None)
            if not plan or plan.get("seed_notes_restored"):
                continue
            with open(os.path.join(folder, f)) as fh:
                seeded = [e for e in parse_plan(fh.read(), dt.date.today().year) if e["kind"] == "entry" and e["note"]]
            have = {_norm_passage(e["passage"]) for e in plan["items"] if e["kind"] == "entry" and e["note"] and e["passage"]}
            for s in seeded:
                if _norm_passage(s["passage"]) in have:
                    continue
                e = next((x for x in plan["items"] if x["kind"] == "entry" and not x["note"] and
                          (_norm_passage(x["passage"]) == _norm_passage(s["passage"]) or x["date"] == s["date"])), None)
                if e:
                    e["note"], e["updated"] = s["note"], dt.datetime.now().isoformat(timespec="minutes")
            plan["seed_notes_restored"] = True
            restored.append(plan["name"])
        if restored:
            _save(d)
    for name in restored:
        _mirror_later(name)


def set_plan(name: str, text: str) -> Dict:
    """Replace a book's plan from text. Notes already written stay with their passage (or date)."""
    with _lock:
        d = _load()
        plan = next((p for p in d["plans"] if p["name"].lower() == name.lower()), None)
        start_year = dt.date.today().year
        if plan and plan.get("items"):
            start_year = int(next(e["date"][:4] for e in plan["items"] if e["kind"] == "entry"))
        new = parse_plan(text, start_year)
        if plan:
            _carry_notes(plan, new)
            plan["items"] = new
        else:
            plan = {"name": name, "items": new, "chat": [], "doc_id": None}
            d["plans"].append(plan)
        _save(d)
    _mirror_later(name)
    return plan


def save_note(name: str, idx: int, text: str) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        plan["items"][idx]["note"] = text.strip()
        plan["items"][idx]["updated"] = dt.datetime.now().isoformat(timespec="minutes")
        _save(d)
    _mirror_later(name)
    return plan


# ---- Editing Sundays in the app: details, split, combine ----
# A Sunday's date and labels (Mother's Day, LG begins) stay put. Its content (title, passage, preacher, note)
# can move. Series headings travel with the first passage under them. Split and combine ripple the
# passages after it one Sunday at a time, as far as the next open Sunday (no passage, title, note or
# label), which fills in (split) or opens up (combine). A Sunday a split filled is marked "filled", and
# combine gives that Sunday back first, headings and standalone flag included. Sundays with a title or label but no passage
# (CNL, Thanksgiving) are skipped and stay where they are.
CONTENT = ("title", "passage", "preacher", "note", "updated")


def _content(e: Dict) -> Dict:
    return {k: e.get(k) or ("" if k != "updated" else None) for k in CONTENT}


def _split_ref(p: str):
    """'1:29–45' -> (1, '29', 1, '45'); '2:1–2:17' -> (2, '1', 2, '17'); '4:35–5:20' -> (4, '35', 5, '20')."""
    m = re.fullmatch(r"\s*(\d+):(\d+[a-z]?)\s*(?:[-–—]\s*(?:(\d+):)?(\d+[a-z]?))?\s*", p or "")
    if not m:
        return None
    c1, v1 = int(m.group(1)), m.group(2)
    c2 = int(m.group(3)) if m.group(3) else c1
    v2 = m.group(4) or v1
    return c1, v1, c2, v2


def join_passages(a: str, b: str) -> str:
    ra, rb = _split_ref(a), _split_ref(b)
    if not ra or not rb:
        return "%s; %s" % (a, b) if a and b else (a or b)
    c1, v1, c2, v2 = ra[0], ra[1], rb[2], rb[3]
    return "%d:%s–%s" % (c1, v1, v2 if c1 == c2 else "%d:%s" % (c2, v2))


def _rebuild(slots: List[Dict], contents: List[Dict], defer: Optional[range] = None) -> List[Dict]:
    """contents[i] goes on slots[i]. A content's "_heads" (series headings) come right before it. A slot's
    "_ownheads" (headings over a fixed or open Sunday: Buffer, Standalone) stay with that Sunday, except
    inside `defer` (the run a split just moved through), where they go after the run so they don't cut
    the series in two. Headings left with nothing under them are dropped."""
    out: List[Dict] = []
    held: List[Dict] = []
    for i, (slot, c) in enumerate(zip(slots, contents)):
        if held and (defer is None or i not in defer):
            out += held
            held = []
        out += c.get("_heads", [])
        own = slot.get("_ownheads", [])
        if defer is not None and i in defer:
            held += own
        else:
            out += own
        e = {k: v for k, v in slot.items() if k != "_ownheads"}
        e.update({k: c.get(k, "" if k != "updated" else None) for k in CONTENT})
        if c.get("_moving") and e["passage"]:
            e["standalone"] = False
        out.append(e)
    out += held
    return [x for k, x in enumerate(out)
            if x["kind"] != "heading" or (k + 1 < len(out) and out[k + 1]["kind"] == "entry")]


def _explode(items: List[Dict]):
    """Entries in order as (slot, content). Headings right before a series passage travel with its content;
    headings before any other Sunday stay with the Sunday. Returns slots, contents, trailing headings."""
    slots, contents, pending = [], [], []
    for x in items:
        if x["kind"] == "heading":
            pending.append(dict(x))
            continue
        slot = {k: v for k, v in x.items() if k not in CONTENT}
        c = _content(x)
        if x.get("passage") and not x.get("standalone"):
            c["_heads"] = pending
        else:
            slot["_ownheads"] = pending
        pending = []
        slots.append(slot)
        contents.append(c)
    return slots, contents, pending


def _empty() -> Dict:
    return {"title": "", "passage": "", "preacher": "", "note": "", "updated": None}


def _ripple(slots, contents, start: int):
    """The series passage Sundays from start on, up to the next open Sunday. Returns (indexes, open index or None)."""
    chain = []
    for j in range(start, len(slots)):
        c = contents[j]
        if not (c["passage"] or c["title"] or c["note"] or slots[j].get("labels")):
            return chain, j
        if c["passage"] and not slots[j].get("standalone"):
            chain.append(j)
    return chain, None


def _edit(name: str, fn) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        msg = fn(plan) or ""
        _save(d)
    _mirror_later(name)
    plan["message"] = msg
    return plan


def edit_sunday(name: str, idx: int, title: str, passage: str, labels: List[str], preacher: str) -> Dict:
    def fn(plan):
        e = plan["items"][idx]
        e["title"], e["passage"], e["preacher"] = title.strip(), passage.strip(), preacher.strip()
        e["labels"] = [x.strip() for x in labels if x.strip()]
    return _edit(name, fn)


def split_sunday(name: str, idx: int, first: Dict, second: Dict) -> Dict:
    """This Sunday keeps the first part (and the note); the second part goes on the next series Sunday and
    the passages after it move down one Sunday each until the next open Sunday, which fills in."""
    def fn(plan):
        items = plan["items"]
        slots, contents, tail = _explode(items)
        k = sum(1 for x in items[:idx] if x["kind"] == "entry")
        contents[k]["title"] = (first.get("title") or "").strip()
        contents[k]["passage"] = (first.get("passage") or "").strip()
        new = dict(_empty(), title=(second.get("title") or "").strip(), passage=(second.get("passage") or "").strip(),
                   preacher=contents[k]["preacher"])
        chain, o = _ripple(slots, contents, k + 1)
        msg = ""
        if o is None:
            last = dt.date.fromisoformat(slots[-1]["date"])
            slots.append({"kind": "entry", "date": (last + dt.timedelta(days=7)).isoformat(), "labels": [],
                          "standalone": False})
            contents.append(_empty())
            o = len(slots) - 1
            msg = "There was no open Sunday after this one, so %s was added at the end." % _nice(slots[o]["date"])
        else:
            msg = "%s is filled now." % _nice(slots[o]["date"])
        moving = [new] + [contents[j] for j in chain]
        for j, c in zip(chain + [o], moving):
            c["_moving"] = True
            contents[j] = c
        # remember what the open Sunday was, so combining gives that same Sunday back
        seq = 1 + max([x["filled"].get("seq", 0) for x in slots if x.get("filled")] or [0])
        slots[o]["filled"] = {"seq": seq, "standalone": bool(slots[o].get("standalone")),
                              "heads": [h for j in range(k + 1, o + 1) for h in slots[j].get("_ownheads", [])]}
        plan["items"] = _rebuild(slots, contents, range(k + 1, o + 1)) + tail
        return msg
    return _edit(name, fn)


def combine_sunday(name: str, idx: int) -> Dict:
    """This Sunday and the next series passage become one. The passages after them move up one Sunday each
    (skipping CNL and other fixed Sundays). If a split filled an open Sunday further on, the latest one opens
    up again (so combine undoes split); otherwise the last passage before the next open Sunday opens up."""
    def fn(plan):
        items = plan["items"]
        slots, contents, tail = _explode(items)
        k = sum(1 for x in items[:idx] if x["kind"] == "entry")
        chain, o = _ripple(slots, contents, k + 1)
        marked = [j for j in chain if slots[j].get("filled")]
        filled = max(marked, key=lambda j: slots[j]["filled"].get("seq", 0)) if marked else None
        if filled is not None:  # the latest split filled this Sunday: pull back to it and open it again
            chain = [j for j in chain if j <= filled]
        if not chain:
            raise ValueError("There's no passage after this one to combine with.")
        a, b = contents[k], contents[chain[0]]
        a["passage"] = join_passages(a["passage"], b["passage"])
        a["title"] = a["title"] or b["title"]
        if b["note"]:
            a["note"] = (a["note"] + "\n\n" + b["note"]).strip()
            a["updated"] = dt.datetime.now().isoformat(timespec="minutes")
        rest = [contents[j] for j in chain[1:]]
        if rest and b.get("_heads"):
            rest[0]["_heads"] = b["_heads"] + rest[0].get("_heads", [])
        for j, c in zip(chain, rest):
            c["_moving"] = True
            contents[j] = c
        f = chain[-1]
        contents[f] = _empty()
        back = slots[f].pop("filled", None) if f == filled else None
        if back:
            slots[f]["standalone"] = back["standalone"]
            start = f  # the headings go back over the run of non-series Sundays that ends here
            while start - 1 > k and (not contents[start - 1]["passage"] or slots[start - 1].get("standalone")):
                start -= 1
            slots[start]["_ownheads"] = back["heads"] + slots[start].get("_ownheads", [])
        items_new = _rebuild(slots, contents) + tail
        if back and back["heads"]:  # a heading the split kept after the run: don't have it twice
            titles = {h["title"] for h in back["heads"]}
            pos = next(i for i, x in enumerate(items_new) if x["kind"] == "entry" and x["date"] == slots[f]["date"])
            i = pos + 1
            while i < len(items_new) and items_new[i]["kind"] == "heading":
                if items_new[i]["title"] in titles:
                    del items_new[i]
                else:
                    i += 1
        plan["items"] = items_new
        return "%s is open now." % _nice(slots[f]["date"])
    return _edit(name, fn)


def _nice(iso: str) -> str:
    x = dt.date.fromisoformat(iso)
    return "%s %d" % (MONTHS[x.month - 1], x.day)


def seed() -> None:
    """First run: load seeds/<book>.txt (Danny's plan as of Nov 30, 2026) if that book isn't in the app yet."""
    # plans saved before standalones were understood: re-read their own text once
    for p in _load()["plans"]:
        if p.get("items") and any(e["kind"] == "entry" and "standalone" not in e for e in p["items"]):
            set_plan(p["name"], plan_text(p))
    restore_seed_notes()
    folder = os.path.join(HERE, "seeds")
    if not os.path.isdir(folder):
        return
    have ={p["name"].lower() for p in _load()["plans"] if p.get("items")}  # an older outline-only copy gets replaced
    for f in sorted(os.listdir(folder)):
        name = f.rsplit(".", 1)[0].capitalize()
        if f.endswith(".txt") and name.lower() not in have:
            with open(os.path.join(folder, f)) as fh:
                set_plan(name, fh.read())


def all_plans() -> Dict:
    d = _load()
    d["plans"] = [p for p in d["plans"] if p.get("items") is not None]
    for p in d["plans"]:
        p["text"] = plan_text(p)
    return d


def _context(plan: Dict, preaching_lines: List[str]) -> str:
    notes = []
    for x in plan["items"]:
        if x["kind"] == "heading":
            notes.append("\n## " + x["title"])
        else:
            notes.append("- %s%s %s %s%s\n  Notes: %s" % (x["date"], " (" + ", ".join(x["labels"]) + ")" if x["labels"] else "",
                                                     x["title"], plan["name"] + " " + x["passage"] if x["passage"] else "",
                                                     " [standalone]" if x.get("standalone") else "", x["note"] or "(none yet)"))
    upcoming = "\n".join(l for l in preaching_lines if l.strip())[-6000:]
    return ("Book: %s\n\nDanny's dated series plan and devotional notes:\n%s\n\n"
            "The end of the Upcoming Preaching Series doc (how his series lines are written, and the dates "
            "already set):\n%s" % (plan["name"], "\n".join(notes), upcoming))


SERIES_TASK = """Stage: devotional and series development. The plan below is Danny's working plan: miniseries headings, Sundays with dates, passages, and his notes. Danny reads one passage a day for 20 minutes and writes a paragraph or two. When a stretch is done he turns it into miniseries with dates and puts them in the Upcoming Preaching Series doc.
Your job here: help him see the shape of the book from his own notes and plan the miniseries: where each one breaks, what each sermon's passage is, a working title, and dates.
Dates: Sundays only, following on from the last dated line in the preaching doc. Leave room for special Sundays he names. Ask before assuming who preaches; default every sermon to [Danny] only if he says so.
When he asks for doc lines, write them exactly in his format, one per line:
1. Title | Passage | Month D, YYYY [Preacher]
with a #### heading line for each miniseries. Nothing else around them."""


def chat(name: str, message: str, preaching_lines: List[str]) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        history = plan.get("chat", [])[-30:]
    msgs = [{"role": m["role"], "content": m["text"]} for m in history] + [{"role": "user", "content": message}]
    system = claude_api.DANNY_RULES + "\n\n" + SERIES_TASK + "\n\n" + _context(plan, preaching_lines)
    reply = claude_api.chat(system, msgs)
    now = dt.datetime.now().isoformat(timespec="minutes")
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        plan.setdefault("chat", []).extend([{"role": "user", "text": message, "at": now},
                                            {"role": "assistant", "text": reply, "at": now}])
        _save(d)
    return plan


def clear_chat(name: str) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        plan["chat"] = []
        _save(d)
    return plan


# ---- Google Doc copy of the notes ----
def _mirror_later(name: str) -> None:
    threading.Thread(target=_mirror, args=(name,), name="mirror", daemon=True).start()


def _mirror(name: str) -> None:
    if not (google_api.configured() and google_api.connected()):
        return
    try:
        with _lock:
            d = _load()
            plan = next(p for p in d["plans"] if p["name"] == name)
            doc_id: Optional[str] = plan.get("doc_id")
        lines = ["%s devotional notes" % name, ""]
        for x in plan["items"]:
            if x["kind"] == "heading":
                lines += [x["title"], ""]
                continue
            lines.append("%s  %s%s%s" % (x["date"], x["title"], " (" + name + " " + x["passage"] + ")" if x["passage"] else "",
                                          " [" + ", ".join(x["labels"]) + "]" if x["labels"] else ""))
            if x["note"]:
                lines.append(x["note"])
            lines.append("")
        if plan.get("loose_notes"):
            lines += ["Notes from Sundays no longer in the plan", ""]
            for x in plan["loose_notes"]:
                lines += ["%s  %s%s" % (x["date"], x["title"], " (" + name + " " + x["passage"] + ")" if x["passage"] else ""),
                          x["note"], ""]
        text = "\n".join(lines)
        if not doc_id:
            doc_id = google_api.post("https://docs.googleapis.com/v1/documents",
                                     {"title": "%s devotional notes" % name})["documentId"]
            with _lock:
                d = _load()
                next(p for p in d["plans"] if p["name"] == name)["doc_id"] = doc_id
                _save(d)
        doc = google_api.document(doc_id)
        end = doc["body"]["content"][-1]["endIndex"]
        reqs = []
        if end > 2:
            reqs.append({"deleteContentRange": {"range": {"startIndex": 1, "endIndex": end - 1}}})
        reqs.append({"insertText": {"location": {"index": 1}, "text": text}})
        google_api.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % doc_id, {"requests": reqs})
    except Exception as e:  # the app copy is still saved; the doc catches up on the next save
        print("devotional mirror failed: %s" % e)


def set_section(name: str, title: str, status: str, extra: Optional[Dict] = None) -> Dict:
    with _lock:
        d = _load()
        plan = next(p for p in d["plans"] if p["name"] == name)
        sec = plan.setdefault("sections", {}).setdefault(title, {})
        sec.update(status=status, at=dt.datetime.now().isoformat(timespec="minutes"), **(extra or {}))
        _save(d)
    return plan


def get_plan(name: str) -> Dict:
    return next(p for p in _load()["plans"] if p["name"] == name)


def set_preacher_by_date(date: str, preacher: str) -> None:
    """The Sermons tab changed who preaches a Sunday: keep any plan entry for that date in step ('?' = blank)."""
    who = "" if preaching_unassigned(preacher) else preacher.strip()
    with _lock:
        d = _load()
        hit = False
        for plan in d["plans"]:
            for e in plan["items"]:
                if e["kind"] == "entry" and e["date"] == date and e.get("preacher", "") != who:
                    e["preacher"] = who
                    hit = True
        if hit:
            _save(d)


def preaching_unassigned(p: str) -> bool:
    import preaching
    return preaching.unassigned(p)


def published(plan: Dict, idx: int) -> bool:
    """Is this Sunday's section (or the Sunday itself, if standalone) already in the preaching doc?"""
    e = plan["items"][idx]
    if e.get("standalone"):
        key = "standalone:" + e["date"]
    else:
        key = next((x["title"] for x in reversed(plan["items"][:idx]) if x["kind"] == "heading"), "")
    return (plan.get("sections", {}).get(key) or {}).get("status") == "published"
