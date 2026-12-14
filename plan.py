"""Deadlines, prep runway and today's work, from the parsed preaching doc and the calendars.

Danny's rules (Nov 30, 2026):
- Rough drafts of all his sermons in a series are written as one batch, due 14 days before the series starts.
  Capacity in 6-hour prep days: 1 day = 2-3 drafts, 2 days = 3-4, 3 days = 4-5.
- Sermon review: the weekly "Sermon Review" meeting (Wednesday 9-10 on his calendar) about 11 days before the
  Sunday. A sermon not on a Sunday (Christmas Eve), or a Sunday with no review meeting on the calendar, is an
  open question for Danny: is there a review?
- Final draft: one 6-hour prep block per sermon (it includes graphics and publishing). It can't start before
  that sermon's review. Turn in by the Thursday noon before the Sunday.
- Prep blocks = timed events on the Sermon Prep calendar. 6-hour blocks are for drafting. Shorter blocks
  (4 hours or so) are buffers: used only when a deadline would otherwise be missed, and then flagged so
  Danny can extend that block.
- Stage comes from the preaching doc: no link = not started; link with [DRAFT] = rough draft written;
  link without [DRAFT] = final draft written. Past dates = preached.
- Guest sermons: remind Danny to comment by the day before their review; the doc comes from #sermon-review.
"""
import datetime as dt
from typing import Dict, List, Optional, Set

ROUGH_PER_DAY_FIRST = 2.5   # drafts in the first prep day of a batch (Danny: 2-3)
ROUGH_PER_DAY_NEXT = 1.0    # each extra day adds about one (2 days 3-4, 3 days 4-5)
DAY_HOURS = 6.0
FULL_BLOCK = 5.5            # a block this long or longer is a drafting day; shorter ones are buffers
MIN_BLOCK_HOURS = 2.5       # shorter than this doesn't count at all
NEXT_SERIES = "Next series"   # placeholder for whatever follows the last sermon in the doc
NEXT_SERIES_DAYS = 3          # a prep week (Mon, Wed, Thu) of 6-hour blocks
ROUGH_WINDOW_DAYS = 28      # a draft batch only counts blocks in the 4 weeks before it's due (no drafting months early)
COMING_DAYS = 30            # Coming up on This week: the next 30 days of prep (Danny, Nov 30, 2026)
STAGE_LABEL = {"not_started": "Not started", "rough": "Draft done", "final": "Final done",
               "preached": "Preached"}


def d(s: str) -> dt.date:
    return dt.date.fromisoformat(s[:10])


def rough_days(n: int) -> int:
    if n <= 0:
        return 0
    days, cap = 1, ROUGH_PER_DAY_FIRST
    while cap < n:
        days += 1
        cap += ROUGH_PER_DAY_NEXT
    return days


def expected_review(day: dt.date) -> dt.date:
    x = day - dt.timedelta(days=11)
    while x.weekday() != 2:  # Wednesday
        x -= dt.timedelta(days=1)
    return x


def turn_in(day: dt.date, title: str = "") -> dt.datetime:
    """Sunday sermons: noon the Thursday before. Christmas Eve (Danny, Nov 30, 2026: no graphics, so it can
    run late): end of the day before. Other non-Sunday sermons: noon three days before."""
    if "christmas eve" in title.lower():
        return dt.datetime.combine(day - dt.timedelta(days=1), dt.time(17, 0))
    if day.weekday() != 6:
        return dt.datetime.combine(day - dt.timedelta(days=3), dt.time(12, 0))
    x = day - dt.timedelta(days=1)
    while x.weekday() != 3:  # the Thursday before
        x -= dt.timedelta(days=1)
    return dt.datetime.combine(x, dt.time(12, 0))


def stage_of(s: Dict, today: dt.date) -> str:
    if d(s["date"]) < today:
        return "preached"
    if not s.get("link"):
        return "not_started"
    return "rough" if s.get("draft") else "final"


def review_of(s: Dict, review_days: Optional[Set[str]]) -> Dict:
    """-> {"date": iso or None, "question": text or None}. review_days None = calendar not read (use the rule)."""
    day = d(s["date"])
    if "christmas eve" in s["title"].lower():  # Danny, Dec 8, 2026: no sermon review for Christmas Eve
        return {"date": None, "question": None}
    if day.weekday() != 6:
        return {"date": None, "question": "%s is on a %s. Is there a sermon review for it?" % (
            s["title"], day.strftime("%A"))}
    rv = expected_review(day)
    if review_days is not None and rv.isoformat() not in review_days:
        return {"date": None, "question": "No Sermon Review meeting on the calendar for %s %d (the review for %s). Is there one?" % (
            rv.strftime("%b"), rv.day, s["title"])}
    return {"date": rv.isoformat(), "question": None}


def deadlines(doc: Dict, today: dt.date, review_days: Optional[Set[str]]) -> List[Dict]:
    """Every Danny sermon from today on, with its stage, review and dates."""
    out = []
    starts = {x["name"]: d(x["start"]) for x in doc["series"]}
    for s in doc["sermons"]:
        day = d(s["date"])
        if day < today or not s["danny"]:
            continue
        start = starts.get(s["series"], day)
        rv = review_of(s, review_days)
        st = stage_of(s, today)
        out.append(dict(s, stage=st, stage_label=STAGE_LABEL[st], series_start=start.isoformat(),
                        rough_due=(start - dt.timedelta(days=14)).isoformat(), review=rv["date"],
                        review_question=rv["question"], turn_in=turn_in(day, s["title"]).isoformat()))
    return out


def _rough_start(due: dt.date, now: dt.datetime) -> dt.datetime:
    return max(now - dt.timedelta(hours=12), dt.datetime.combine(due - dt.timedelta(days=ROUGH_WINDOW_DAYS), dt.time(0, 0)))


def tasks(dl: List[Dict], now: dt.datetime) -> List[Dict]:
    """Work still to do: rough-draft batches per series, and one final draft per sermon."""
    out = []
    by_series: Dict[str, List[Dict]] = {}
    for s in dl:
        if s["stage"] == "not_started" and not s.get("special"):
            by_series.setdefault(s["series"], []).append(s)
    for s in dl:  # Easter, Christmas Eve, Celebrate New Life: their own one-sermon draft, due 2 weeks before
        if s["stage"] == "not_started" and s.get("special"):
            out.append({"kind": "rough", "key": "rough:" + s["id"], "series": s["series"], "sermons": [s["id"]],
                        "label": "Draft: " + s["title"], "hours": DAY_HOURS, "days": 1,
                        "start": _rough_start(d(s["date"]) - dt.timedelta(days=14), now),
                        "due": dt.datetime.combine(d(s["date"]) - dt.timedelta(days=14), dt.time(17, 0)), "after": None})
    for name, ss in by_series.items():
        n = len(ss)
        days = rough_days(n)
        out.append({"kind": "rough", "key": "rough:" + name, "series": name, "sermons": [x["id"] for x in ss],
                    "label": "Drafts (%d sermon%s)" % (n, "" if n == 1 else "s"),
                    "hours": days * DAY_HOURS, "days": days, "start": _rough_start(d(ss[0]["rough_due"]), now),
                    "due": dt.datetime.combine(d(ss[0]["rough_due"]), dt.time(17, 0)), "after": None})
    for s in dl:
        if s["stage"] not in ("not_started", "rough"):
            continue
        day = d(s["date"])
        first = d(s["review"]) + dt.timedelta(days=1) if s["review"] else day - dt.timedelta(days=11)
        out.append({"kind": "final", "key": "final:" + s["id"], "series": s["series"], "sermons": [s["id"]],
                    "label": "Final draft: " + s["title"], "hours": DAY_HOURS,
                    "start": max(dt.datetime.combine(first, dt.time(0, 0)), now - dt.timedelta(hours=12)),
                    "due": dt.datetime.fromisoformat(s["turn_in"]),
                    "after": (("rough:" + s["id"]) if s.get("special") else ("rough:" + s["series"])) if s["stage"] == "not_started" else None})
    return out


def next_series(doc: Dict, now: dt.datetime) -> Optional[Dict]:
    """Danny, Nov 30, 2026: there's always a next series, planned or not. It starts the Sunday after the last
    dated sermon in the preaching doc; it needs a prep week of 6-hour blocks in the 4 weeks before its drafts
    are due (start - 14 days). Once a series is published, the next one moves out past it."""
    if not doc["sermons"]:
        return None
    last = max(d(s["date"]) for s in doc["sermons"])
    start = last + dt.timedelta(days=(6 - last.weekday()) or 7)
    due = start - dt.timedelta(days=14)
    if dt.datetime.combine(due, dt.time(17, 0)) < now:
        return None
    return {"kind": "rough", "key": "rough:" + NEXT_SERIES, "series": NEXT_SERIES, "sermons": [],
            "label": "Drafts: next series (prep week)", "hours": NEXT_SERIES_DAYS * DAY_HOURS,
            "days": NEXT_SERIES_DAYS, "start": _rough_start(due, now),
            "due": dt.datetime.combine(due, dt.time(17, 0)), "after": None, "series_start": start.isoformat()}


def cover_next(sched: Dict, nx: Dict, now: dt.datetime) -> None:
    """The next series only gets 6-hour blocks nothing real needs: free full blocks in its window, latest
    first, until it has a prep week. Adds its status (and the blocks' labels) to sched."""
    free = [b for b in sched["blocks"] if not b.get("task") and not b.get("buffer")
            and dt.datetime.fromisoformat(b["start"]) >= nx["start"] and dt.datetime.fromisoformat(b["end"]) <= nx["due"]]
    got, used = 0.0, []
    for b in sorted(free, key=lambda x: x["start"], reverse=True):
        if got >= nx["hours"] * 0.9:
            break
        used.append(b)
        got += b["hours"]
    for b in used:
        b.update(task=nx["key"], label=nx["label"], kind="rough", series=nx["series"], late=False,
                 short_block=False, sermon_ids=[])
    ok = got >= nx["hours"] * 0.9
    sched["status"].append({"key": nx["key"], "label": nx["label"], "kind": "rough", "series": nx["series"],
                            "sermons": [], "due": nx["due"].isoformat(), "start": nx["start"].isoformat(timespec="minutes"),
                            "hours": nx["hours"], "short_hours": round(max(0.0, nx["hours"] - got), 1),
                            "finished": None, "ok": ok, "uses_buffer": False,
                            "blocks": sorted(b["start"] for b in used), "series_start": nx["series_start"]})


def _hours(b: Dict) -> float:
    return (dt.datetime.fromisoformat(b["end"]) - dt.datetime.fromisoformat(b["start"])).total_seconds() / 3600


def _past_rough(b: Dict, task_list: List[Dict]) -> Optional[Dict]:
    """The draft batch a past block was labeled for on the calendar ("Drafts: A Praying Life", or
    "Draft: Dec 24 – Title" for a holiday), if it's in that batch's window and before it was due."""
    title = (b.get("title") or "").strip()
    bs, be = dt.datetime.fromisoformat(b["start"]), dt.datetime.fromisoformat(b["end"])
    for t in task_list:
        if t["kind"] != "rough" or be > t["due"]:
            continue
        if bs < dt.datetime.combine(t["due"].date() - dt.timedelta(days=ROUGH_WINDOW_DAYS), dt.time(0, 0)):
            continue
        if t["key"] == "rough:" + t["series"]:
            if title == "Drafts: " + t["series"]:
                return t
        elif title.startswith("Draft: ") and title.endswith(t["label"][len("Draft: "):]):
            return t
    return None


def _flag_at(catchup: Dict[str, Dict], key: str) -> Optional[dt.datetime]:
    f = catchup.get(key)
    return dt.datetime.fromisoformat(f["at"]) if f else None


def schedule(task_list: List[Dict], blocks: List[Dict], now: dt.datetime,
             reserved: Optional[Dict[str, str]] = None, buffers_for: Optional[Set[str]] = None,
             catchup: Optional[Dict[str, Dict]] = None, first: bool = True) -> Dict:
    """Earliest-deadline-first: each prep block goes to one task. Full blocks (6 h) only, except tasks in
    buffers_for may also use shorter buffer blocks. Blocks in `reserved` go to the rough-draft batch they're
    held for; a batch with reserved blocks takes no other full blocks. `catchup` = draft batches Danny marked
    "Drafts not finished" ({key: {"at", "days"}}, Danny, Dec 14, 2026): each needs that many more 6-hour days,
    its draft days before he marked it don't count, it may use short blocks without asking to extend them,
    and it goes first when `first`."""
    reserved = reserved or {}
    buffers_for = buffers_for or set()
    catchup = {k: v for k, v in (catchup or {}).items() if any(t["key"] == k for t in task_list)}
    held = set(reserved.values())
    rem = {t["key"]: (catchup[t["key"]]["days"] * DAY_HOURS if t["key"] in catchup else t["hours"]) for t in task_list}
    done_at: Dict[str, dt.datetime] = {}
    used: Dict[str, List[Dict]] = {t["key"]: [] for t in task_list}
    assigned = []
    by_key = {t["key"]: t for t in task_list}
    for b in sorted(blocks, key=lambda x: x["start"]):
        bs, be = dt.datetime.fromisoformat(b["start"]), dt.datetime.fromisoformat(b["end"])
        hrs = _hours(b)
        if hrs < MIN_BLOCK_HOURS:
            continue
        if be < now:
            # A draft day already spent (Danny, Dec 8, 2026): a past block the calendar showed as drafting for a
            # batch still counts toward it until the drafts are linked, so the app doesn't go looking for more time.
            t = _past_rough(b, task_list)
            if t and t["key"] in catchup and bs < _flag_at(catchup, t["key"]):
                pass  # spent before Danny said the drafts weren't finished
            elif t and rem[t["key"]] > 0.01 and hrs >= FULL_BLOCK:
                rem[t["key"]] -= hrs
                used[t["key"]].append(dict(b, hours=round(hrs, 1), buffer=False, past=True))
                if rem[t["key"]] <= 0.01:
                    done_at[t["key"]] = be
            continue
        buffer = hrs < FULL_BLOCK
        mine = reserved.get(b["start"])
        ok = []
        for t in task_list:
            if rem[t["key"]] <= 0.01 or be <= t["start"]:
                continue
            if t["kind"] == "rough" and be > t["due"]:
                continue  # drafts never take a block after they're due (Dec 8, 2026: they took the Dec 20 final's Monday)
            if buffer and t["key"] not in buffers_for and t["key"] not in catchup:
                continue
            if not buffer and mine and rem.get(mine, 0) > 0.01 and t["key"] != mine:
                continue
            if not buffer and t["key"] in held and t["key"] != mine:
                continue
            a = t["after"]
            if a and a in rem:
                if rem[a] > 0.01 and be <= by_key[a]["due"]:
                    continue  # its drafts can still be written first
                if done_at.get(a, bs) > bs:
                    continue
            ok.append(t)
        entry = dict(b, hours=round(hrs, 1), buffer=buffer, task=None, label=None)
        if ok:
            t = min(ok, key=lambda x: (0 if first and x["key"] in catchup else 1, x["due"],
                                       0 if x["kind"] == "rough" else 1))
            rem[t["key"]] -= hrs if t["kind"] == "rough" else t["hours"]
            if rem[t["key"]] <= 0.01:
                done_at[t["key"]] = be
            used[t["key"]].append(entry)
            entry.update(task=t["key"], label=t["label"], kind=t["kind"], series=t["series"], late=be > t["due"],
                         short_block=buffer and t["key"] not in catchup, sermon_ids=t["sermons"])
        assigned.append(entry)
    status = []
    for t in task_list:
        fin = done_at.get(t["key"])
        status.append({"key": t["key"], "label": t["label"], "kind": t["kind"], "series": t["series"],
                       "sermons": t["sermons"], "due": t["due"].isoformat(), "start": t["start"].isoformat(timespec="minutes"),
                       "hours": rem_start(t, catchup), "short_hours": round(max(0.0, rem[t["key"]]), 1),
                       "finished": fin.isoformat() if fin else None, "ok": fin is not None and fin <= t["due"],
                       "uses_buffer": any(x["buffer"] for x in used[t["key"]]),
                       "blocks": [x["start"] for x in used[t["key"]] if not x.get("past")],
                       "past_blocks": [x["start"] for x in used[t["key"]] if x.get("past")],
                       "series_start": t.get("series_start"), "unfinished": catchup.get(t["key"])})
    status.sort(key=lambda x: x["due"])
    return {"blocks": assigned, "status": status}


def rem_start(t: Dict, catchup: Dict[str, Dict]) -> float:
    return catchup[t["key"]]["days"] * DAY_HOURS if t["key"] in catchup else t["hours"]


def _score(res: Dict) -> tuple:
    return (round(sum(s["short_hours"] for s in res["status"]), 1), sum(1 for s in res["status"] if not s["ok"]))


def plan_schedule(task_list: List[Dict], blocks: List[Dict], now: dt.datetime,
                  unfinished: Optional[Dict[str, Dict]] = None) -> Dict:
    """1. For each rough-draft batch (earliest due first) try the 7-day windows before it's due, latest first,
    and hold the full blocks of the first window that covers it without making another deadline worse.
    2. Anything still not covered may use buffer blocks; those show in red."""
    full = [b for b in sorted(blocks, key=lambda x: x["start"])
            if dt.datetime.fromisoformat(b["end"]) >= now and _hours(b) >= FULL_BLOCK]
    reserved: Dict[str, str] = {}
    cu = unfinished or {}
    first = True
    best = schedule(task_list, blocks, now, reserved, catchup=cu)
    if cu:  # catch-up drafts go first unless that makes another deadline worse
        alt = schedule(task_list, blocks, now, reserved, catchup=cu, first=False)
        if _score(alt) < _score(best):
            best, first = alt, False
    for t in sorted([t for t in task_list if t["kind"] == "rough" and t["key"] not in cu], key=lambda x: x["due"]):
        need = t["hours"] * 0.9
        cand = [b for b in full if b["start"] not in reserved and dt.datetime.fromisoformat(b["end"]) <= t["due"]]
        if not cand:
            continue
        last = d(cand[-1]["start"])
        first = max(now.date(), d(cand[0]["start"]))
        day = last - dt.timedelta(days=6)
        while day >= first - dt.timedelta(days=6):
            win = [b for b in cand if day <= d(b["start"]) <= day + dt.timedelta(days=6)]
            pick, got = [], 0.0
            for b in reversed(win):
                if got >= need:
                    break
                pick.append(b)
                got += _hours(b)
            if got >= need:
                trial = dict(reserved, **{b["start"]: t["key"] for b in pick})
                res = schedule(task_list, blocks, now, trial, catchup=cu, first=first)
                if _score(res) <= _score(best):
                    reserved, best = trial, res
                    break
            day -= dt.timedelta(days=1)
    short = {s["key"] for s in best["status"] if not s["ok"]}
    if short:
        res = schedule(task_list, blocks, now, reserved, buffers_for=short, catchup=cu, first=first)
        if _score(res) <= _score(best):
            best = res
    return best


def suggest_days(short: List[Dict], busy: List[Dict], blocks: List[Dict], now: dt.datetime, limit: int = 3) -> Dict[str, List[str]]:
    """For each uncovered task: Mondays, Wednesdays and Thursdays in its window with no prep block and under an
    hour busy between 9 and 3 on the main calendar."""
    taken = {b["start"][:10] for b in blocks}
    out = {}
    for s in short:
        due = dt.datetime.fromisoformat(s["due"])
        days = []
        x = max(now.date() + dt.timedelta(days=1), dt.datetime.fromisoformat(s["start"]).date())
        while x < due.date() and len(days) < limit:
            if x.weekday() in (0, 2, 3) and x.isoformat() not in taken:
                ws, we = dt.datetime.combine(x, dt.time(9)), dt.datetime.combine(x, dt.time(15))
                b = 0.0
                for e in busy:
                    s0, e0 = dt.datetime.fromisoformat(e["start"]), dt.datetime.fromisoformat(e["end"])
                    o = (min(e0, we) - max(s0, ws)).total_seconds()
                    if o > 0:
                        b += o / 3600
                if b < 1:
                    days.append(x.isoformat())
            x += dt.timedelta(days=1)
        out[s["key"]] = days
    return out


def series_view(doc: Dict, dl: List[Dict], sched: Dict) -> List[Dict]:
    """Runway, one series at a time: the rough-draft batch and each final draft, covered or not."""
    by_key = {s["key"]: s for s in sched["status"]}
    out = []
    for x in doc["series"]:
        mine = [s for s in dl if s["series"] == x["name"]]
        if not mine:
            continue
        items = [{"sermon": s, "final": by_key.get("final:" + s["id"]),
                  "draft": by_key.get("rough:" + s["id"]) if s.get("special") else None} for s in mine]
        out.append({"name": x["name"], "start": x["start"], "rough": by_key.get("rough:" + x["name"]),
                    "rough_due": mine[0]["rough_due"], "items": items})
    nx = by_key.get("rough:" + NEXT_SERIES)
    if nx:
        out.append({"name": NEXT_SERIES, "start": nx.get("series_start"), "rough": nx, "next": True,
                    "rough_due": nx["due"][:10], "items": []})
    return out


def attach_schedule(dl: List[Dict], sched: Dict) -> None:
    """Each sermon gets the blocks its rough draft and final draft are scheduled in."""
    by_key = {s["key"]: s for s in sched["status"]}
    for s in dl:
        r = by_key.get(("rough:" + s["id"]) if s.get("special") else ("rough:" + s["series"])) if s["stage"] == "not_started" else None
        f = by_key.get("final:" + s["id"])
        s["rough_blocks"] = r["blocks"] if r else []
        s["rough_ok"] = r["ok"] if r else None
        s["final_blocks"] = f["blocks"] if f else []
        s["final_ok"] = f["ok"] if f else None
        s["final_buffer"] = f["uses_buffer"] if f else False


def _md(x: dt.date) -> str:
    return "%s %d" % (x.strftime("%b"), x.day)


def alerts(dl: List[Dict], sched: Dict, now: dt.datetime) -> List[Dict]:
    """Red items for the top of Today: overdue turn-ins, uncovered deadlines, buffer blocks that need extending,
    and open review questions."""
    out = []
    for s in dl:
        ti = d(s["turn_in"])
        if s["stage"] in ("not_started", "rough") and now.date() >= ti:
            out.append({"level": "urgent", "text": "Final draft of %s %s (turn in %s %d)." % (
                s["title"], "is due today" if now.date() == ti else "is past due", ti.strftime("%a %b"), ti.day),
                "link": "#sermons"})
    short = [s for s in sched["status"] if not s["ok"]]
    by_id = {s["id"]: s for s in dl}
    for s in short:  # each series' drafts by name (Danny, Nov 30, 2026)
        if s["kind"] != "rough":
            continue
        due = d(s["due"])
        n = len(s["sermons"])
        first = by_id.get(s["sermons"][0]) if s["sermons"] else None
        if s["series"] == NEXT_SERIES:
            st = d(s["series_start"])
            out.append({"level": "warn", "text": "No prep blocks yet for the next series (starts %s). Block a prep week by %s %s." % (
                _md(st), due.strftime("%a"), _md(due)), "link": "#sermons"})
            continue
        if s.get("unfinished"):
            what = "the rest of the %s drafts" % (s["series"] if s["key"] == "rough:" + s["series"] else s["label"][len("Draft: "):])
        elif s["key"] == "rough:" + s["series"]:
            what = "%s drafts (%d sermon%s, starts %s)" % (s["series"], n, "" if n == 1 else "s",
                                                           _md(d(first["series_start"])) if first else "")
        else:
            what = "Draft for %s" % ((first or {}).get("title") or s["label"])
        got = round(s["hours"] - s["short_hours"], 1)
        if got > 0.01:
            text = "Not enough prep time for %s: %g of %g hours blocked. Due %s %s." % (
                what, got, s["hours"], due.strftime("%a"), _md(due))
        else:
            text = "No prep time blocked for %s. Due %s %s." % (what, due.strftime("%a"), _md(due))
        out.append({"level": "warn", "text": text, "link": "#sermons"})
    finals = [s for s in short if s["kind"] == "final"]
    if finals:
        out.append({"level": "warn", "text": "%d final draft%s no prep block." % (
            len(finals), " has" if len(finals) == 1 else "s have"), "link": "#sermons"})
    for b in sched["blocks"]:
        if b.get("short_block") and b.get("task"):
            bd = d(b["start"])
            out.append({"level": "warn", "text": "%s needs the %g-hour block on %s %d. Extend it to 6 hours." % (
                b["label"], b["hours"], bd.strftime("%a %b"), bd.day), "link": "#sermons"})
    for s in sched["status"]:  # draft days all spent, drafts not linked yet (Danny, Dec 8, 2026)
        if s["kind"] == "rough" and s["series"] != NEXT_SERIES and s["ok"] and s["finished"] \
                and dt.datetime.fromisoformat(s["finished"]) <= now:
            what = s["series"] if s["key"] == "rough:" + s["series"] else s["label"][len("Draft: "):]
            # Danny, Dec 14, 2026: "I need a way to say, oh no, I didn't finish the drafts"
            out.append({"level": "warn", "text": "Draft days for %s are done. Add each draft's link on Sermons (Edit, tick Draft)." % what,
                        "link": "#sermons", "unfinished": s["key"], "what": what})
    for s in dl:
        if s.get("review_question"):
            out.append({"level": "question", "text": s["review_question"], "link": "#sermons"})
    return out


def week_view(sched: Dict, dl: List[Dict], guests: List[Dict], now: dt.datetime) -> Dict:
    """This week (Mon-Sun): prep blocks and what each is for, guest sermons to comment on.
    Coming up: prep blocks after this week, through the next 30 days."""
    today = now.date()
    mon = today - dt.timedelta(days=today.weekday())
    sun = mon + dt.timedelta(days=6)
    by_id = {s["id"]: s for s in dl}
    stat = {s["key"]: s for s in sched["status"]}
    # Buffers aren't their own items (Danny, Nov 30, 2026): a free short block between a final and its
    # turn-in is listed under that final ("Buffer if you need it: Wed, Dec 16"); other free buffers are hidden.
    finals = [b for b in sched["blocks"] if b.get("kind") == "final" and b.get("task") and b.get("sermon_ids")]
    for f in finals:
        f["buffers"] = []
    for b in sched["blocks"]:
        if b.get("task") or not b.get("buffer"):
            continue
        bs = dt.datetime.fromisoformat(b["start"])
        fit = [f for f in finals if f["start"] <= b["start"] and f["sermon_ids"][0] in by_id
               and bs < dt.datetime.fromisoformat(by_id[f["sermon_ids"][0]]["turn_in"])]
        if fit:
            max(fit, key=lambda f: f["start"])["buffers"].append(b["start"])
    shown = [b for b in sched["blocks"] if b.get("task") or not b.get("buffer")]
    week = [b for b in shown if mon <= d(b["start"]) <= sun]
    coming = [b for b in shown if sun < d(b["start"]) <= today + dt.timedelta(days=COMING_DAYS)]
    for b in week + coming:
        st = stat.get(b.get("task") or "")
        b["sermon_list"] = [by_id[i] for i in (st["sermons"] if st else []) if i in by_id]
    gc = [g for g in guests if d(g["comment_by"]) <= sun]
    return {"date": today.isoformat(), "week_start": mon.isoformat(), "week_end": sun.isoformat(),
            "blocks": week, "coming": coming, "guest_comments": gc}
