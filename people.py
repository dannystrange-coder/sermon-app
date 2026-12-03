"""Who the preacher tags in the preaching doc mean, and how to spot their #sermon-review posts.

Tag -> name and church email (Slack posts are matched by email, then by first name).
The list lives in speakers.json; add people and spellings there as new names show up in the doc.
"""
import json
import os
from typing import Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
SPEAKERS = json.load(open(os.path.join(_HERE, "speakers.json")))
BY_ID = {x["id"]: x for x in SPEAKERS["speakers"]}
# alias (lowercase) -> speaker. speakers.json is the one speaker list (Danny confirmed it Nov 30, 2026).
PEOPLE = {a.strip().lower(): x for x in SPEAKERS["speakers"] for a in x["aliases"]}


def person(tag: str, date: str = "") -> Optional[Dict]:
    """The speaker a doc tag means. date (YYYY-MM-DD) applies speakers.json date_overrides
    (e.g. "Austin" on Aug 28, 2022 is Austin Foxworthy, not Austin Payne)."""
    t = (tag or "").strip()
    over = SPEAKERS.get("date_overrides", {}).get(date or "", {})
    for k, sid in over.items():
        if k.lower() == t.lower():
            return BY_ID.get(sid)
    return PEOPLE.get(t.lower())


def first_name(tag: str) -> str:
    p = person(tag)
    if p:
        return p["name"].split()[0]
    t = (tag or "").strip()
    return t[:1].upper() + t[1:].lower() if t and not t.isupper() else t


def matches(tag: str, email: str, real_name: str) -> bool:
    p = person(tag)
    email = (email or "").lower()
    if p and email and p["email"].lower() == email:
        return True
    fn = first_name(tag).lower()
    return bool(fn) and (real_name or "").lower().split()[:1] == [fn]


def all_people() -> List[Dict]:
    """Everyone in speakers.json, staff first (the preacher picker on Sermons)."""
    ps = SPEAKERS["speakers"]
    return [p for p in ps if p.get("kind") == "staff"] + [p for p in ps if p.get("kind") != "staff"]
