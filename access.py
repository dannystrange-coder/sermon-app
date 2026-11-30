"""Cloudflare Access check: every request must carry a valid Access login token, except /healthz.

Cloudflare Access logs Danny in before a request reaches the Mac mini and adds a signed token
(header Cf-Access-Jwt-Assertion). Checking it here means a Cloudflare setting that slips can't open the site.
ACCESS_AUD defaults to the wealth app's Access application, so adding sermon.dannystrange.com to that
application's domains is all Cloudflare needs. A separate Access application needs its own ACCESS_AUD in .env.

Allowed without a token: /healthz (local check).
Settings (.env, optional): ACCESS_TEAM_DOMAIN, ACCESS_AUD, ACCESS_CHECK=off (emergency switch).
Signing certificates are fetched from Cloudflare, cached in data/access_certs.json and refreshed hourly;
if Cloudflare can't be reached the cached copy is used.
"""
import base64
import json
import os
import threading
import time
from typing import Dict, Optional, Tuple

import requests
from google.auth import crypt

HERE = os.path.dirname(os.path.abspath(__file__))
TEAM = os.environ.get("ACCESS_TEAM_DOMAIN", "dark-queen-e659.cloudflareaccess.com")
AUD = os.environ.get("ACCESS_AUD", "5d2d10fb269744a24a71bc3e8db065548b84ace1785aaba90504081d9b2a26c3")
ISS = "https://" + TEAM
CERTS_URL = ISS + "/cdn-cgi/access/certs"
CACHE = os.path.join(HERE, "data", "access_certs.json")
REFRESH = 3600
SKEW = 60

_lock = threading.Lock()
_certs: Dict[str, str] = {}
_fetched = 0.0
stats = {"allowed": 0, "denied": 0, "last_denied": None, "last_denied_reason": None, "certs_error": None}


def enabled() -> bool:
    return os.environ.get("ACCESS_CHECK", "on").strip().lower() not in ("off", "0", "no", "false")


OPEN = ("/healthz",)


def open_path(path: str) -> bool:
    return path in OPEN


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _load_certs(force: bool = False) -> Dict[str, str]:
    global _certs, _fetched
    with _lock:
        if not _certs and os.path.exists(CACHE):
            try:
                with open(CACHE) as f:
                    _certs = json.load(f)
            except Exception:
                _certs = {}
        if force or not _fetched or time.time() - _fetched > REFRESH:
            try:
                r = requests.get(CERTS_URL, timeout=10)
                r.raise_for_status()
                new = {c["kid"]: c["cert"] for c in r.json().get("public_certs", [])}
                if new:
                    _certs = new
                    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                    with open(CACHE, "w") as f:
                        json.dump(new, f)
                stats["certs_error"] = None
            except Exception as e:
                stats["certs_error"] = "%s: %s" % (type(e).__name__, str(e)[:150])
            _fetched = time.time()  # retry hourly either way; a new key id forces a refetch below
        return dict(_certs)


def verify(token: Optional[str]) -> Tuple[bool, str]:
    """(ok, reason). Checks signature, audience, issuer and expiry."""
    if not token:
        return False, "no token"
    try:
        h64, p64, s64 = token.split(".")
        header, payload, sig = json.loads(_b64(h64)), json.loads(_b64(p64)), _b64(s64)
    except Exception:
        return False, "malformed token"
    if header.get("alg") != "RS256":
        return False, "wrong algorithm"
    certs = _load_certs()
    kid = header.get("kid")
    if kid not in certs:
        certs = _load_certs(force=True)  # Cloudflare rotated its keys
    if kid not in certs:
        return False, "unknown key"
    try:
        good = crypt.RSAVerifier.from_string(certs[kid]).verify((h64 + "." + p64).encode(), sig)
    except Exception:
        good = False
    if not good:
        return False, "bad signature"
    aud = payload.get("aud")
    if AUD not in (aud if isinstance(aud, list) else [aud]):
        return False, "wrong audience"
    if payload.get("iss") != ISS:
        return False, "wrong issuer"
    now = time.time()
    if float(payload.get("exp", 0)) < now - SKEW:
        return False, "expired"
    if float(payload.get("nbf", payload.get("iat", 0))) > now + SKEW:
        return False, "not yet valid"
    return True, "ok"


def check(path: str, headers) -> Tuple[bool, str]:
    if not enabled() or open_path(path):
        return True, "open"
    ok, why = verify(headers.get("cf-access-jwt-assertion"))
    if ok:
        stats["allowed"] += 1
    else:
        stats["denied"] += 1
        stats["last_denied"] = time.strftime("%Y-%m-%d %H:%M:%S")
        stats["last_denied_reason"] = "%s (%s)" % (why, path[:80])
    return ok, why
