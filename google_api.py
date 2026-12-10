"""Google sign-in (danny@3crosses.church) and the Docs, Calendar and YouTube calls the app makes.

One OAuth web client (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env). Danny signs in once at
/auth/google; the refresh token is kept in secrets/google_token.json (chmod 600, gitignored).
Redirect URI registered on the client: https://sermon.dannystrange.com/auth/callback
"""
import json
import os
import secrets as _secrets
import time
import urllib.parse
from typing import Dict, List, Optional

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = os.path.join(HERE, "secrets", "google_token.json")
# A second sign-in just for YouTube, as the 3Crosses Church channel (a brand account Danny manages). The main
# sign-in stays danny@3crosses.church for Docs and Calendar; a brand-account token can't read his docs.
YT_TOKEN = os.path.join(HERE, "secrets", "youtube_token.json")
YT_SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]
SCOPES = [
    "https://www.googleapis.com/auth/calendar",          # read prep blocks, free/busy; write Sunday events
    "https://www.googleapis.com/auth/documents",         # read the preaching doc and manuscripts; later, write drafts
    "https://www.googleapis.com/auth/youtube.force-ssl",  # caption downloads (preached sermon archive)
    "https://www.googleapis.com/auth/drive.readonly",    # comments on his draft docs (Finals tab, Dec 10, 2026)
    "openid", "email",
]
_state = {"value": None, "access": None, "expires": 0.0}
_yt = {"access": None, "expires": 0.0}


def client() -> Dict[str, str]:
    return {"id": os.environ.get("GOOGLE_CLIENT_ID", ""), "secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
            "redirect": os.environ.get("GOOGLE_REDIRECT", "https://sermon.dannystrange.com/auth/callback")}


def configured() -> bool:
    c = client()
    return bool(c["id"] and c["secret"])


def connected() -> bool:
    return os.path.exists(TOKEN)


def account() -> Optional[str]:
    try:
        with open(TOKEN) as f:
            return json.load(f).get("email")
    except Exception:
        return None


def youtube_connected() -> bool:
    return os.path.exists(YT_TOKEN)


def youtube_account() -> Optional[str]:
    try:
        with open(YT_TOKEN) as f:
            return json.load(f).get("channel")
    except Exception:
        return None


def has_scope(scope: str) -> bool:
    """Was the main sign-in granted this scope? (A sign-in from before a scope was added wasn't.)"""
    try:
        with open(TOKEN) as f:
            return scope in (json.load(f).get("scopes") or "")
    except Exception:
        return False


def auth_url(kind: str = "main") -> str:
    """kind "main" = danny@3crosses.church for Docs and Calendar; "youtube" = the 3Crosses Church channel."""
    c = client()
    _state["value"] = kind + "." + _secrets.token_urlsafe(24)
    q = {"client_id": c["id"], "redirect_uri": c["redirect"], "response_type": "code",
         "scope": " ".join(SCOPES if kind == "main" else YT_SCOPES),
         "access_type": "offline", "prompt": "consent" if kind == "main" else "consent select_account",
         "state": _state["value"], "login_hint": os.environ.get("GOOGLE_ACCOUNT", "danny@3crosses.church")}
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(q)


def finish(code: str, state: str) -> str:
    if not state or state != _state["value"]:
        raise ValueError("Sign-in expired. Start again.")
    if state.startswith("youtube."):
        return _finish_youtube(code)
    c = client()
    r = requests.post("https://oauth2.googleapis.com/token", timeout=20, data={
        "code": code, "client_id": c["id"], "client_secret": c["secret"], "redirect_uri": c["redirect"],
        "grant_type": "authorization_code"})
    r.raise_for_status()
    tok = r.json()
    if not tok.get("refresh_token"):
        raise ValueError("Google sent no refresh token. Remove the app's access at myaccount.google.com and sign in again.")
    email = None
    try:
        info = requests.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=20,
                            headers={"Authorization": "Bearer " + tok["access_token"]}).json()
        email = info.get("email")
    except Exception:
        pass
    os.makedirs(os.path.dirname(TOKEN), exist_ok=True)
    with open(TOKEN, "w") as f:
        json.dump({"refresh_token": tok["refresh_token"], "email": email, "scopes": tok.get("scope")}, f)
    os.chmod(TOKEN, 0o600)
    _state.update(access=tok["access_token"], expires=time.time() + int(tok.get("expires_in", 3600)) - 60)
    return email or ""


def _finish_youtube(code: str) -> str:
    c = client()
    r = requests.post("https://oauth2.googleapis.com/token", timeout=20, data={
        "code": code, "client_id": c["id"], "client_secret": c["secret"], "redirect_uri": c["redirect"],
        "grant_type": "authorization_code"})
    r.raise_for_status()
    tok = r.json()
    if not tok.get("refresh_token"):
        raise ValueError("Google sent no refresh token. Remove the app's access at myaccount.google.com and sign in again.")
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels", timeout=20,
                      params={"part": "id,snippet", "mine": "true"},
                      headers={"Authorization": "Bearer " + tok["access_token"]}).json().get("items") or [{}]
    title, cid = (ch[0].get("snippet") or {}).get("title"), ch[0].get("id")
    os.makedirs(os.path.dirname(YT_TOKEN), exist_ok=True)
    with open(YT_TOKEN, "w") as f:
        json.dump({"refresh_token": tok["refresh_token"], "channel": title, "channel_id": cid}, f)
    os.chmod(YT_TOKEN, 0o600)
    _yt.update(access=tok["access_token"], expires=time.time() + int(tok.get("expires_in", 3600)) - 60)
    return title or "no channel"


def youtube_access() -> str:
    """Access token for YouTube calls: the channel sign-in if there is one, else the main one."""
    if not youtube_connected():
        return _access()
    if _yt["access"] and time.time() < _yt["expires"]:
        return _yt["access"]
    with open(YT_TOKEN) as f:
        rt = json.load(f)["refresh_token"]
    c = client()
    r = requests.post("https://oauth2.googleapis.com/token", timeout=20, data={
        "refresh_token": rt, "client_id": c["id"], "client_secret": c["secret"], "grant_type": "refresh_token"})
    r.raise_for_status()
    tok = r.json()
    _yt.update(access=tok["access_token"], expires=time.time() + int(tok.get("expires_in", 3600)) - 60)
    return _yt["access"]


def youtube_get(url: str, params: Optional[Dict] = None) -> Dict:
    r = requests.get(url, params=params, timeout=30, headers={"Authorization": "Bearer " + youtube_access()})
    r.raise_for_status()
    return r.json()


def _access() -> str:
    if _state["access"] and time.time() < _state["expires"]:
        return _state["access"]
    with open(TOKEN) as f:
        rt = json.load(f)["refresh_token"]
    c = client()
    r = requests.post("https://oauth2.googleapis.com/token", timeout=20, data={
        "refresh_token": rt, "client_id": c["id"], "client_secret": c["secret"], "grant_type": "refresh_token"})
    r.raise_for_status()
    tok = r.json()
    _state.update(access=tok["access_token"], expires=time.time() + int(tok.get("expires_in", 3600)) - 60)
    return _state["access"]


def get(url: str, params: Optional[Dict] = None) -> Dict:
    r = requests.get(url, params=params, timeout=30, headers={"Authorization": "Bearer " + _access()})
    r.raise_for_status()
    return r.json()


def post(url: str, body: Dict) -> Dict:
    r = requests.post(url, json=body, timeout=30, headers={"Authorization": "Bearer " + _access()})
    r.raise_for_status()
    return r.json()


def patch(url: str, body: Dict) -> Dict:
    r = requests.patch(url, json=body, timeout=30, headers={"Authorization": "Bearer " + _access()})
    r.raise_for_status()
    return r.json()


# ---- Docs ----
def document(doc_id: str) -> Dict:
    return get("https://docs.googleapis.com/v1/documents/" + doc_id)


# ---- Calendar ----
CAL = "https://www.googleapis.com/calendar/v3"


def events(calendar_id: str, start: str, end: str, q: Optional[str] = None) -> List[Dict]:
    out, page = [], None
    while True:
        p = {"timeMin": start, "timeMax": end, "singleEvents": "true", "orderBy": "startTime", "maxResults": 250}
        if q:
            p["q"] = q
        if page:
            p["pageToken"] = page
        data = get(CAL + "/calendars/%s/events" % urllib.parse.quote(calendar_id), p)
        out += data.get("items", [])
        page = data.get("nextPageToken")
        if not page:
            return out


def busy(calendar_id: str, start: str, end: str) -> List[Dict]:
    """Free/busy in 50-day pieces (Google rejects long ranges with 400 Bad Request)."""
    import datetime as dt
    a, z = dt.datetime.fromisoformat(start), dt.datetime.fromisoformat(end)
    out = []
    while a < z:
        b = min(z, a + dt.timedelta(days=50))
        data = post(CAL + "/freeBusy", {"timeMin": a.isoformat(), "timeMax": b.isoformat(), "items": [{"id": calendar_id}]})
        out += data.get("calendars", {}).get(calendar_id, {}).get("busy", [])
        a = b
    return out


def create_event(calendar_id: str, summary: str, start: str, end: str) -> Dict:
    return post(CAL + "/calendars/%s/events" % urllib.parse.quote(calendar_id),
                {"summary": summary, "start": {"dateTime": start, "timeZone": "America/Los_Angeles"},
                 "end": {"dateTime": end, "timeZone": "America/Los_Angeles"}})


def update_event(calendar_id: str, event_id: str, fields: Dict) -> Dict:
    return patch(CAL + "/calendars/%s/events/%s" % (urllib.parse.quote(calendar_id), urllib.parse.quote(event_id)), fields)
