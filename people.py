"""Who the preacher tags in the preaching doc mean, and how to spot their #sermon-review posts.

Tag -> name and church email (Slack posts are matched by email, then by first name).
Add people here as new names show up in the doc.
"""
from typing import Dict, Optional

PEOPLE = {
    "ap": {"name": "Austin Payne", "email": "ap@3crosses.church"},
    "austin": {"name": "Austin Payne", "email": "ap@3crosses.church"},
    "lv": {"name": "Larry Vold", "email": "larry@3crosses.church"},
    "larry": {"name": "Larry Vold", "email": "larry@3crosses.church"},
    "pattie": {"name": "Pattie Krohn", "email": "pattie@3crosses.church"},
    "ryan": {"name": "Ryan Suzuki", "email": "ryan@3crosses.church"},
    "lauren": {"name": "Lauren Korbas", "email": "lauren@3crosses.church"},
    "aj": {"name": "AJ Vanegas", "email": "aj@3crosses.church"},
    "nash": {"name": "Nash Manker", "email": "nash@3crosses.church"},
    "paige": {"name": "Paige", "email": "paige@3crosses.church"},
    "danny": {"name": "Danny Strange", "email": "danny@3crosses.church"},
    "ds": {"name": "Danny Strange", "email": "danny@3crosses.church"},
}


def person(tag: str) -> Optional[Dict]:
    return PEOPLE.get((tag or "").strip().lower())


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
