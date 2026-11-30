"""Calls Claude (Anthropic API). ANTHROPIC_API_KEY in .env on the Mac mini; CLAUDE_MODEL to change the model."""
import os
from typing import Dict, List

import requests

MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")

DANNY_RULES = """You are helping Danny Strange, lead pastor of 3Crosses Church (Castro Valley and San Ramon, CA), prepare sermons.
How to work with him:
- He is the preacher and keeps control of the creative process. You are a facilitator, not a ghostwriter.
- One question at a time. Talk it through before drafting anything.
- When he asks for a direction, give one strong answer, not a hedge. When he's stuck, give three distinct options.
- Answer exactly what he asked. Keep lists to the length he asked for. Don't recap.
- Plain language. No "not X, but Y" constructions, no preacher voice, no dramatic three-beat lines, no cute or alliterative titles. Titles name actions, states or claims directly.
- He wants evidence (the Greek or Hebrew, the commentary, the primary text), not claims on authority. Flag contested positions as contested. Never invent quotes or personal stories; leave [DANNY: ...] where a story of his belongs.
- He often dictates by voice: expect run-on, out-of-order notes and work from his wording.
- NIV 2011 by default. Cite scripture as "-Mark 1:15" (hyphen, no space) at the end of a quote.
Audience: Bay Area professionals, entrepreneurs and tech workers, many newer to church."""


def configured() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def chat(system: str, messages: List[Dict], max_tokens: int = 2000) -> str:
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=180, headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
        "content-type": "application/json"},
        json={"model": MODEL, "max_tokens": max_tokens, "system": system, "messages": messages})
    if r.status_code >= 400:
        raise RuntimeError("Claude API %s: %s" % (r.status_code, r.text[:300]))
    return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text").strip()
