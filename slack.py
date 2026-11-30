"""Reads #sermon-review for sermon doc links (SLACK_TOKEN in .env: a Slack app token with channels:history,
users:read and users:read.email). Without a token the app works and just doesn't know which guest
sermons have been posted.
"""
import os
import re
import time
from typing import Dict, List

import requests

CHANNEL = os.environ.get("SERMON_REVIEW_CHANNEL", "C01JFGKTRDZ")  # #sermon-review
DOC_RE = re.compile(r"https://docs\.google\.com/document/d/[A-Za-z0-9_-]+[^\s|>]*")
_users: Dict[str, Dict] = {}


def configured() -> bool:
    return bool(os.environ.get("SLACK_TOKEN"))


def _get(method: str, **params) -> Dict:
    r = requests.get("https://slack.com/api/" + method, params=params, timeout=20,
                     headers={"Authorization": "Bearer " + os.environ["SLACK_TOKEN"]})
    r.raise_for_status()
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError("Slack %s: %s" % (method, data.get("error")))
    return data


def _user(uid: str) -> Dict:
    if uid not in _users:
        try:
            u = _get("users.info", user=uid)["user"]
            _users[uid] = {"email": u.get("profile", {}).get("email", ""), "name": u.get("real_name", "")}
        except Exception:
            _users[uid] = {"email": "", "name": ""}
    return _users[uid]


def doc_posts(days: int = 45) -> List[Dict]:
    """Every Google Doc link posted in #sermon-review in the last `days` days, newest first."""
    data = _get("conversations.history", channel=CHANNEL, oldest=str(time.time() - days * 86400), limit=200)
    out = []
    for m in data.get("messages", []):
        urls = DOC_RE.findall(m.get("text", ""))
        if not urls or not m.get("user"):
            continue
        u = _user(m["user"])
        out.append({"url": urls[0], "email": u["email"], "name": u["name"], "ts": float(m["ts"])})
    return out
