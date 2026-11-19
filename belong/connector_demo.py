"""The /connector demo's played AI (SPEC §6.4, "Your own AI"; README, "Use Belong from your own AI").

The /connector page is a real client of Belong's real connection: it registers, sends the person to Belong's own sign-in
page, swaps the code for tokens and calls /mcp with them, so the protocol, the tokens, the consent, the compute puzzle and
every Warden check are the real ones. Only the AI's thinking is played, here: a typed message becomes one tool call (a
tool name and its arguments, never a result), which the page then makes over MCP itself. A listing is drafted by
Belong's own agent from the person's own messages about it: the session's model agent when one is configured (its draft
is held to build_draft there), else the rule-based agent (agent.draft_from_message, with the shared list of details in
use as its only vocabulary, as on the phone); either way the call then goes through build_draft again like any AI's.

It reads no account and no session state but the shared list; it holds nothing between calls. Not published (a demo).
"""
from __future__ import annotations

import re

from . import agent
from .agent_llm import AgentUnavailable
from .schema import FIELD_REGISTRY, is_detail_key, split_key

TEXT_MAX = 1000
SAID_MAX = 12
YES = re.compile(r"^\s*(?:yes|yeah|yep|sure|ok|okay|say yes)\b", re.I)
NO = re.compile(r"^\s*(?:no|nope|not now|pass|say no)\b", re.I)
START = re.compile(r"\b(?:start|go live|begin)\b", re.I)
MATCHES = re.compile(r"\bmatch(?:es)?\b", re.I)
LISTINGS = re.compile(r"\bmy listings?\b", re.I)
ACCOUNT = re.compile(r"\bmy (?:account|plan)\b", re.I)
_SKIP = ("first_name", "age_band")


def words(session):
    """The rule-based agent's vocabulary: the shared list of details in use, as the phone's own agent reads it."""
    return agent.words_in_use(session.details_in_use())


def _clean(text) -> str:
    return text.strip()[:TEXT_MAX] if isinstance(text, str) else ""


def update_listing(draft: dict) -> dict:
    """The rule-based agent's draft as a full update_listing call (agent_llm.UPDATE_LISTING_TOOL): every field and
    detail it wrote, with its visibility, nothing it left empty or turned off."""
    fields, details = [], []
    for f in draft.get("fields") or []:
        value = f.get("value")
        if f.get("enabled", True) is False or value in (None, "", []) or f.get("key") in _SKIP:
            continue
        values = [str(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
        key = f.get("key")
        if is_detail_key(key):
            about, name = split_key(key)
            details.append({"name": name, "about": about, "compare": f.get("compare") or "same",
                            "steps": list(f.get("steps") or []), "values": values,
                            "visibility": f.get("visibility") or "shown", "required": f.get("required", True) is True,
                            "their_words": ""})
        elif key in FIELD_REGISTRY:
            fields.append({"key": key, "values": values, "visibility": f.get("visibility") or "shown"})
    return {"kind": draft.get("kind"), "intent_text": draft.get("intent_text") or "",
            "exactness": float(draft.get("exactness") or 0.6), "fields": fields, "details": details,
            "suggestions": [], "about_me": [], "singles_out": False}


def think(text, context, vocabulary=None, model=None, in_use=None) -> dict:
    """One typed message as one tool call: {"tool", "arguments"}, or {"say"} when the played AI asks something first
    ("keep": the message is about the listing, for the page to send again in context). context (from the page):
    {"listing_id": the listing it is working on, "pending": a match waiting for the person's answer, "said": the
    person's earlier messages about the listing}. model: the session's model agent, or None for the rule-based one;
    in_use: the shared list it is given as data, as on the phone."""
    text = _clean(text)
    context = context if isinstance(context, dict) else {}
    listing_id = context.get("listing_id") if isinstance(context.get("listing_id"), str) else None
    pending = context.get("pending") if isinstance(context.get("pending"), str) else None
    said = [_clean(x) for x in context.get("said") or [] if isinstance(x, str)][-SAID_MAX:]
    if not text:
        return {"say": "Tell me what you're looking for."}
    if pending and YES.search(text):
        return {"tool": "answer", "arguments": {"match_id": pending, "answer": "yes"}}
    if pending and NO.search(text):
        return {"tool": "answer", "arguments": {"match_id": pending, "answer": "no"}}
    if listing_id and START.search(text):
        return {"tool": "start_matching", "arguments": {"listing_id": listing_id}}
    if MATCHES.search(text):
        return {"tool": "matches", "arguments": {"listing_id": listing_id} if listing_id else {}}
    if LISTINGS.search(text):
        return {"tool": "listings", "arguments": {}}
    if ACCOUNT.search(text):
        return {"tool": "account", "arguments": {}}
    message = "\n".join([*said, text])[-TEXT_MAX:]
    draft, reply = None, None
    if model is not None:
        try:
            reply, draft = model.respond([], message, "", "", None, in_use=in_use)
        except AgentUnavailable:
            draft = reply = None
    if draft is None and reply:
        return {"say": reply, "keep": True}
    if draft is None:
        draft = agent.draft_from_message(message, "", "", words=vocabulary)
    if not draft.get("kind"):
        notes = [n for n in draft.get("notes") or [] if isinstance(n, str)]
        return {"say": notes[0] if notes else "What would you like to meet someone for?", "keep": True}
    arguments = {"person_message": message, "listing": update_listing(draft)}
    if listing_id:
        arguments["listing_id"] = listing_id
    return {"tool": "save_listing", "arguments": arguments, "keep": True}
