"""Deadlines, prep runway and today's work, from the parsed preaching doc and the Sermon Prep calendar.

Danny's rules (Nov 30, 2026):
- Rough drafts of all his sermons in a series are written as one batch, due 14 days before the series starts.
  Capacity in 6-hour prep days: 1 day = 2-3 drafts, 2 days = 3-4, 3 days = 4-5 (ROUGH_PER_DAY_FIRST / _NEXT).
- Sermon review: Wednesday morning about 11 days before the Sunday. Team notes due the day before (Tuesday).
  Guest preachers' sermons: remind Danny to comment by then.
- Final draft: one sermon per prep day (a ~4 hour block), after its review, turned in Thursday noon before the Sunday.
- Graphics and publish: a 3-4 hour block after the final draft, by the same Thursday. Done once the final is uploaded.
- A prep block is any timed event on the Sermon Prep calendar. Blocks under MIN_BLOCK_HOURS are ignored.
"""
import datetime as dt
import math
from typing import Dict, List, Optional

ROUGH_PER_DAY_FIRST = 2.5   # drafts in the first prep day of a batch (Danny: 2-3)
ROUGH_PER_DAY_NEXT = 1.0    # each extra day adds about one (2 days 3-4, 3 days 4-5)
DAY_HOURS = 6.0
FINAL_HOURS = 4.0
GRAPHICS_HOURS = 3.5
MIN_BLOCK_HOURS = 2.5
STAGES = ["not_started", "rough", "final", "done"]  # rough = rough draft written; final = final draft written; done = published
STAGE_LABEL = {"not_started": "Not started", "rough": "Rough draft done", "final": "Final draft done", "done": "Done"}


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


def review_date(sunday: dt.date) -> dt.date:
    x = sunday - dt.timedelta(days=11)
    while x.weekday() != 2:  # Wednesday
        x -= dt.timedelta(days=1)
    return x


def turn_in(sunday: dt.date) -> dt.datetime:
    x = sunday - dt.timedelta(days=1)
    while x.weekday() != 3:  # Thursday before
        x -= dt.timedelta(days=1)
    return dt.datetime.combine(x, dt.time(12, 0))


def stage_of(s: Dict, progress: Dict, today: dt.date) -> str:
    """Stage from Danny's marks in the app; otherwise inferred: past = done, linked doc = rough draft written."""
    if s["id"] in progress:
        return progress[s["id"]]
    if d(s["date"]) < today:
        return "done"
    if s.get("link"):
        return "rough"
    return "not_started"


def deadlines(doc: Dict, progress: Dict, today: dt.date) -> List[Dict]:
    """Every Danny sermon from today on, with its dates and stage."""
    out = []
    starts = {x["name"]: d(x["start"]) for x in doc["series"]}
    for s in doc["sermons"]:
        day = d(s["date"])
        if day < today or not s["danny"]:
            continue
        start = starts.get(s["series"], day)
        rv = review_date(day)
        out.append(dict(s, stage=stage_of(s, progress, today), stage_label=STAGE_LABEL[stage_of(s, progress, today)],
                        series_start=start.isoformat(), rough_due=(start - dt.timedelta(days=14)).isoformat(),
                        review=rv.isoformat(), notes_due=(rv - dt.timedelta(days=1)).isoformat(),
                        turn_in=turn_in(day).isoformat()))
    return out


def guest_reminders(doc: Dict, today: dt.date, horizon: int = 21) -> List[Dict]:
    out = []
    for s in doc["sermons"]:
        day = d(s["date"])
        if s["danny"] or day < today:
            continue
        rv = review_date(day)
        due = rv - dt.timedelta(days=1)
        if today <= rv and (due - today).days <= horizon:
            out.append({"title": s["title"], "preacher": s["preacher"], "date": s["date"], "link": s.get("link"),
                        "review": rv.isoformat(), "comment_by": due.isoformat(), "days": (due - today).days})
    return out


def tasks(dl: List[Dict], now: dt.datetime) -> List[Dict]:
    """Work still to do, each with hours, earliest start and due time."""
    today = now.date()
    out = []
    by_series: Dict[str, List[Dict]] = {}
    for s in dl:
        if s["stage"] == "not_started" and not s.get("special"):
            by_series.setdefault(s["series"], []).append(s)
    for name, ss in by_series.items():
        n = len(ss)
        days = rough_days(n)
        due = dt.datetime.combine(d(ss[0]["rough_due"]), dt.time(17, 0))
        # if the batch is already past due, the real deadline is the first review
        hard = dt.datetime.combine(min(d(x["review"]) for x in ss), dt.time(8, 0))
        out.append({"kind": "rough", "key": "rough:" + name, "series": name, "sermons": [x["id"] for x in ss],
                    "label": "Rough drafts: %s (%d sermon%s)" % (name, n, "" if n == 1 else "s"),
                    "hours": days * DAY_HOURS, "days": days, "start": now - dt.timedelta(hours=12), "due": due, "hard_due": hard,
                    "after": None, "late": due < now})
    for s in dl:
        due = dt.datetime.fromisoformat(s["turn_in"])
        rv = d(s["review"])
        start = dt.datetime.combine(rv + dt.timedelta(days=1), dt.time(0, 0))
        if s["stage"] in ("not_started", "rough"):
            out.append({"kind": "final", "key": "final:" + s["id"], "sermon": s["id"],
                        "label": "Final draft: " + s["title"], "hours": FINAL_HOURS, "start": max(start, now - dt.timedelta(hours=12)),
                        "due": due, "hard_due": due,
                        "after": ("rough:" + s["series"]) if s["stage"] == "not_started" and not s.get("special") else None})
        if s["stage"] in ("not_started", "rough", "final"):
            out.append({"kind": "graphics", "key": "graphics:" + s["id"], "sermon": s["id"],
                        "label": "Graphics and publish: " + s["title"], "hours": GRAPHICS_HOURS,
                        "start": max(start, now - dt.timedelta(hours=12)), "due": due + dt.timedelta(days=2),
                        "hard_due": due + dt.timedelta(days=2),
                        "after": "final:" + s["id"] if s["stage"] != "final" else None})
    return out


def _usable(blocks: List[Dict], now: dt.datetime) -> List[Dict]:
    out = []
    for b in sorted(blocks, key=lambda x: x["start"]):
        bs, be = dt.datetime.fromisoformat(b["start"]), dt.datetime.fromisoformat(b["end"])
        if be >= now and (be - bs).total_seconds() / 3600 >= MIN_BLOCK_HOURS:
            out.append(b)
    return out


def _hours(b: Dict) -> float:
    return (dt.datetime.fromisoformat(b["end"]) - dt.datetime.fromisoformat(b["start"])).total_seconds() / 3600


def _score(res: Dict) -> tuple:
    short = sum(s["short_hours"] for s in res["status"])
    late = sum(1 for s in res["status"] if not s["ok"])
    return (round(short, 1), late)


def plan_schedule(task_list: List[Dict], blocks: List[Dict], now: dt.datetime) -> Dict:
    """Danny batches a series' rough drafts into one week or consecutive prep days. For each rough-draft
    batch (earliest due first), try the 7-day windows before it's due, latest first, and reserve the blocks
    in the first window that covers it without making any other deadline worse. Falls back to plain
    earliest-deadline-first when no window works."""
    usable = _usable(blocks, now)
    reserved: Dict[str, str] = {}
    best = schedule(task_list, blocks, now, reserved)
    for t in sorted([t for t in task_list if t["kind"] == "rough"], key=lambda x: x["due"]):
        need = t["hours"] * 0.9
        cand = [b for b in usable if b["start"] not in reserved and dt.datetime.fromisoformat(b["end"]) <= t["due"]]
        if not cand:
            continue
        last = dt.datetime.fromisoformat(cand[-1]["start"]).date()
        first = max(now.date(), dt.datetime.fromisoformat(cand[0]["start"]).date())
        day = last - dt.timedelta(days=6)
        choice = None
        while day >= first - dt.timedelta(days=6):
            win = [b for b in cand if day <= dt.datetime.fromisoformat(b["start"]).date() <= day + dt.timedelta(days=6)]
            pick, got = [], 0.0
            for b in reversed(win):
                if got >= need:
                    break
                pick.append(b)
                got += _hours(b)
            if got >= need:
                trial = dict(reserved, **{b["start"]: t["key"] for b in pick})
                res = schedule(task_list, blocks, now, trial)
                if _score(res) <= _score(best):
                    choice, best = trial, res
                    break
            day -= dt.timedelta(days=1)
        if choice:
            reserved = choice
    return best


def schedule(task_list: List[Dict], blocks: List[Dict], now: dt.datetime, reserved: Optional[Dict[str, str]] = None) -> Dict:
    """Earliest-deadline-first: each prep block goes to one task. Blocks in `reserved` go to the rough-draft
    batch they're held for; a batch with reserved blocks takes no others. Returns assignments and shortfalls."""
    reserved = reserved or {}
    held = set(reserved.values())
    rem = {t["key"]: t["hours"] for t in task_list}
    done_at: Dict[str, dt.datetime] = {}
    by_key = {t["key"]: t for t in task_list}
    assigned = []
    for b in sorted(blocks, key=lambda x: x["start"]):
        bs, be = dt.datetime.fromisoformat(b["start"]), dt.datetime.fromisoformat(b["end"])
        hrs = (be - bs).total_seconds() / 3600
        if be < now or hrs < MIN_BLOCK_HOURS:
            continue
        ok = []
        mine = reserved.get(b["start"])
        for t in task_list:
            if mine and rem.get(mine, 0) > 0.01 and t["key"] != mine:
                continue
            if t["key"] in held and t["key"] != mine:
                continue
            if rem[t["key"]] <= 0.01 or be <= t["start"]:
                continue
            if t["after"] and t["after"] in rem and (rem[t["after"]] > 0.01 or done_at.get(t["after"], bs) > bs):
                continue
            if t["kind"] == "final" and hrs < FINAL_HOURS - 1:
                continue
            ok.append(t)
        if not ok:
            assigned.append(dict(b, hours=round(hrs, 1), task=None, label="Open: get ahead (devotional notes, study)"))
            continue
        t = min(ok, key=lambda x: (x["due"], {"rough": 0, "final": 1, "graphics": 2}[x["kind"]]))
        rem[t["key"]] -= hrs if t["kind"] == "rough" else t["hours"]
        if rem[t["key"]] <= 0.01:
            done_at[t["key"]] = be
        assigned.append(dict(b, hours=round(hrs, 1), task=t["key"], label=t["label"], kind=t["kind"],
                             late=be > t["due"]))
    status = []
    for t in task_list:
        fin = done_at.get(t["key"])
        short = max(0.0, rem[t["key"]])
        ok = fin is not None and fin <= t["due"]
        status.append({"key": t["key"], "label": t["label"], "kind": t["kind"], "due": t["due"].isoformat(),
                       "hours": t["hours"], "short_hours": round(short, 1), "finished": fin.isoformat() if fin else None,
                       "start": t["start"].isoformat(timespec="minutes"), "ok": ok, "late_but_done": fin is not None and fin > t["due"], "already_late": t.get("late", False),
                       "sermons": t.get("sermons") or ([t["sermon"]] if t.get("sermon") else [])})
    status.sort(key=lambda x: x["due"])
    return {"blocks": assigned, "status": status}


def weeks(blocks: List[Dict], status: List[Dict], now: dt.datetime, n: int = 16) -> List[Dict]:
    """Prep hours on the calendar vs hours of work due, per week (Mon-Sun)."""
    monday = (now - dt.timedelta(days=now.weekday())).date()
    out = []
    for i in range(n):
        ws = monday + dt.timedelta(weeks=i)
        we = ws + dt.timedelta(days=7)
        have = sum(b["hours"] for b in blocks if ws <= d(b["start"]) < we)
        need = sum(s["hours"] for s in status if ws <= d(s["due"]) < we)
        out.append({"week": ws.isoformat(), "prep_hours": round(have, 1), "due_hours": round(need, 1)})
    return out


def suggest_days(short: List[Dict], busy: List[Dict], blocks: List[Dict], now: dt.datetime, limit: int = 4) -> Dict[str, List[str]]:
    """For each short task: Mondays, Wednesdays and Thursdays before its due date with no prep block and
    under an hour busy between 9 and 3 (from the main calendar's free/busy)."""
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


def today_view(sched: Dict, dl: List[Dict], guests: List[Dict], now: dt.datetime) -> Dict:
    today = now.date()
    todays = [b for b in sched["blocks"] if d(b["start"]) == today]
    upcoming = [b for b in sched["blocks"] if d(b["start"]) > today][:5]
    by_id = {s["id"]: s for s in dl}
    for b in todays + upcoming:
        key = b.get("task") or ""
        ids = []
        for st in sched["status"]:
            if st["key"] == key:
                ids = st["sermons"]
        b["sermon_list"] = [by_id[i] for i in ids if i in by_id]
    reviews = [s for s in dl if today <= d(s["review"]) <= today + dt.timedelta(days=9)]
    return {"date": today.isoformat(), "blocks_today": todays, "next_blocks": upcoming,
            "guest_comments": [g for g in guests if g["days"] <= 3], "reviews": reviews}
