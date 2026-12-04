"""The tour's Concierge (SPEC §6.2, TRUST.md #135): the person's own main agent answering about the tour's sample person.

The tour's sample lives only in the visitor's browser (the tour's own script), so each turn is handed the sample as that
browser has it now, runs the model agent with the main agent's own instructions and tools (main_agent.MAIN_SYSTEM,
MAIN_TOOLS), and gives back its reply and a list of changes for the browser to make to its own copy. A listing's profile
is still written by a listing agent, through build_draft (agent_llm.ClaudeAgent.respond, agent_openai.OpenAIAgent
.respond). Nothing is kept here: no account, no listing on the board, no other person and no log is read or touched, and
what comes back goes only to the browser that asked. Every id a tool names must be one of the sample's own, as its view
shows it; anything else, and anything the sample has no part of (opportunities, layout), is refused with a short reason.
"""
from __future__ import annotations

import copy
import inspect

from . import agent, main_agent, your_info
from .agent_llm import KEPT_IDEALLY, AgentUnavailable
from .schema import canonical

MAX_TEXT = 2000       # one message, as the real Concierge takes it
MAX_HISTORY = 40      # the chat lines the model is given back, the latest
MAX_LISTINGS = 30     # a sample with more is not the tour's
NOT_IN_TOUR = "That isn't part of this sample tour."
MAX_NEW = 3           # new listings in one turn
WENT_WRONG = "Something went wrong with that one."
UNREACHED = "Its agent couldn't be reached just now. Please try again in a moment."
# What the model is told on the tour, after the sample's own context: there is nobody real to reach and no card is
# drawn, so its answer_match answers the sample's match at once (and the reply may say so), and the tools the shared
# instructions describe as putting a card on screen are refused here.
TOUR_NOTE = ("This is a sample tour in the visitor's browser, with no real people and no cards: here answer_match "
             "answers the sample's match at once (nobody real is reached), so say it was answered; show_cards, "
             "start_matching and anything else the tour has no part of are refused, so say that plainly.")


class Refuse(Exception):
    """A tool call refused, with the short reason the model and the reply are given."""


def _text(v, n=MAX_TEXT) -> str:
    return " ".join(v.split())[:n] if isinstance(v, str) else ""


def _history(entries) -> list:
    """A chat as the model's own record of it: the person's lines (or, for a line the Concierge passed on, what they
    typed) and the agent's, in order, plain text only, the latest MAX_HISTORY, one role after the other."""
    conv = []
    for m in (entries if isinstance(entries, list) else [])[-MAX_HISTORY:]:
        if not isinstance(m, dict):
            continue
        who = m.get("from")
        role = "user" if who in ("me", "main") else "assistant" if who == "agent" else None
        text = _text(m.get("typed") if who == "main" and isinstance(m.get("typed"), str) else m.get("text"))
        if role is None or not text:
            continue
        if conv and conv[-1]["role"] == role:
            conv[-1]["content"] += "\n\n" + text
        else:
            conv.append({"role": role, "content": text})
    if conv and conv[-1]["role"] == "user":
        conv.pop()  # a line with no answer: the new message follows the last answer
    return conv


def _info_lines(info) -> str:
    """The sample's info, for its own agent (it is their agent: it may see their hidden items)."""
    rows = [r for r in info if isinstance(r, dict) and isinstance(r.get("values"), list)]
    if not rows:
        return "Their info is empty so far."
    return "Their info so far:\n" + "\n".join(
        f"- {_text(r.get('label'), 80)}: {_text(', '.join(str(v) for v in r['values']), 400)} "
        f"({'hidden' if r.get('visibility') == 'hidden' else 'shown'})" for r in rows)


def _strs(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _row_ok(r) -> bool:
    return (isinstance(r, dict) and isinstance(r.get("key"), str) and isinstance(r.get("label"), str)
            and _strs(r.get("values")) and r.get("visibility") in ("shown", "hidden"))


def _draft_ok(d) -> bool:
    return isinstance(d, dict) and isinstance(d.get("fields"), list) and all(
        isinstance(f, dict) and isinstance(f.get("key"), str) for f in d["fields"])


def sample_of(raw) -> dict | None:
    """The sample as the browser sent it, held to the shape main_agent.context and the tools read (anything else left
    out), or None when it isn't a sample at all."""
    if not isinstance(raw, dict) or not isinstance(raw.get("listings"), list) or len(raw["listings"]) > MAX_LISTINGS:
        return None
    s = copy.deepcopy(raw)
    keep = []
    for l in s["listings"]:
        if not isinstance(l, dict) or not isinstance(l.get("id"), str):
            continue
        l["intros"] = [i for i in l.get("intros") if isinstance(i, dict) and isinstance(i.get("intro_id"), str)] \
            if isinstance(l.get("intros"), list) else []
        l["chat"] = [m for m in l.get("chat") if isinstance(m, dict)] if isinstance(l.get("chat"), list) else []
        l["followups"] = [q for q in l.get("followups") if isinstance(q, dict)] if isinstance(l.get("followups"), list) else []
        l["draft"] = l.get("draft") if _draft_ok(l.get("draft")) else None
        l["choices"] = l.get("choices") if isinstance(l.get("choices"), dict) else {}
        l["title"] = l.get("title") if isinstance(l.get("title"), str) else ""
        keep.append(l)
    s["listings"] = keep
    s["info"] = [r for r in s.get("info") if _row_ok(r)] if isinstance(s.get("info"), list) else []
    s["main_chat"] = [m for m in s.get("main_chat") if isinstance(m, dict)] if isinstance(s.get("main_chat"), list) else []
    for k in ("settings", "tab"):
        if not isinstance(s.get(k), dict):
            s[k] = {}
    for k in ("name", "age_band", "gender"):
        if not isinstance(s.get(k), str):
            s[k] = ""
    o = s.get("offered_suggestion")
    s["offered_suggestion"] = o if isinstance(o, dict) and isinstance(o.get("seeking"), str) else None
    for k in ("asking", "greeted", "scope", "view"):
        s.pop(k, None)  # nothing the tour has
    return s


def _title(draft) -> str:
    from .demo import DemoSession  # its one rule for a listing's name
    return DemoSession._title(draft)


def _own_title(draft) -> bool:
    from .demo import DemoSession
    return DemoSession._own_title(draft)


def _blank(lid: str, n: int) -> dict:
    return {"id": lid, "n": n, "title": "New listing", "own_title": False, "listed": False, "active": True, "has_profile": False,
            "kind": None, "draft": None, "chat": [], "intros": [], "followups": [],
            "prefs": {"notify_close": False, "notify_questions": False}, "offers": [], "show_requests": [],
            "entry": None, "unsaved": False, "agent_busy": False, "wants": None, "choices": {}}


class _Turn:
    """One turn: the working copy of the sample (each change made to it too, so a later tool call in the same turn sees
    it), the changes for the browser, and what was done and refused (main_agent.reply). call(fn, *args) makes each
    model call (the server records what it was handed, as DemoSession._agent_call does); check() gives a reason to
    start no more listing turns (today's allowance used), or None."""

    def __init__(self, llm, sample: dict, typed: str, call=None, check=None, looking=None):
        self.llm, self.s, self.typed, self.looking = llm, sample, typed, looking
        self.call = call or (lambda fn, *a, **kw: fn(*a, **kw))
        self.check = check or (lambda: None)
        self.effects, self.done, self.refused, self.opened = [], [], [], []
        self.name = _text(sample.get("name"), 30) or "there"
        self.band = _text(sample.get("age_band"), 10)
        self.gender = _text(sample.get("gender"), 20)
        self.made = 0

    def listing(self, lid):
        l = next((x for x in self.s["listings"] if x["id"] == lid), None) if isinstance(lid, str) else None
        if l is None:
            raise Refuse("There's no such listing.")
        return l

    def new_id(self) -> str:
        if self.made >= MAX_NEW or len(self.s["listings"]) >= MAX_LISTINGS:
            raise Refuse(f"You can start up to {MAX_NEW} listings at once here.")
        taken, n = {l["id"] for l in self.s["listings"]}, 0
        while True:
            n += 1
            if f"t-new-{n}" not in taken:
                self.made += 1
                return f"t-new-{n}"

    def finish(self, l, draft):
        if l.get("draft"):
            agent.carry_over(draft, l["draft"], l.get("choices") or {})
        agent.withhold_country(draft)
        return agent.fill_account_gender(draft, self.gender, (l.get("choices") or {}).get("gender"))

    def put(self, l, text, reply, draft, fresh):
        """The listing as its agent left it, on the working copy and as changes for the browser."""
        if draft is not None:
            l["draft"] = draft
            if l.get("listed"):
                l["unsaved"] = True
        l["chat"] += [{"from": "main", "text": text, "typed": self.typed}, *([{"from": "agent", "text": reply}] if reply else [])]
        if not l.get("listed") and l.get("draft"):
            l["title"], l["own_title"] = _title(l["draft"]), _own_title(l["draft"])
        if fresh:
            self.s["listings"].append(l)
            self.effects.append({"op": "new", "id": l["id"], "listing": {**copy.deepcopy(l), "chat": []}})
        self.effects.append({"op": "listing", "id": l["id"], "title": l["title"], "draft": draft, "said": text,
                             "reply": reply, "ready": agent.ready(l["draft"])})
        self.opened.append(l["id"])

    def write(self, l, text: str, fresh: bool = False):
        """The listing's own agent writes it (build_draft), from its draft and chat so far and the sample's info. A
        separate search it starts goes on a listing of its own, as DemoSession.agent_message puts it."""
        why = self.check()
        if why:
            raise Refuse(why)
        params = inspect.signature(self.llm.respond).parameters
        current = {**l["draft"], "choices": dict(l.get("choices") or {})} if l.get("draft") else {}
        current["your_info"] = _info_lines(self.s["info"])
        said = [t for t in (_text(m.get("typed") if m.get("from") == "main" else m.get("text"))
                            for m in l["chat"] if m.get("from") in ("me", "main")) if t] + [self.typed]
        kw = {}
        if "said" in params:
            kw["said"] = {"listing": said, "separate": said, "answers": {}}
        if "gender" in params:
            kw["gender"] = self.gender
        try:
            reply, draft = self.call(self.llm.respond, _history(l["chat"]), text, self.name, self.band, current, **kw)
        except AgentUnavailable:
            raise Refuse(UNREACHED)
        reply = _text(reply, 1500)
        had = bool(l.get("draft")) or bool(l.get("listed"))
        own, apart = None, []
        for d in ([*(draft.get("earlier") or []), draft] if isinstance(draft, dict) else []):
            if not isinstance(d, dict):
                continue
            separate = bool(d.get("separate"))
            d = {k: v for k, v in d.items() if k not in ("earlier", KEPT_IDEALLY, "separate")}
            if separate and had:
                apart.append(d)
            else:
                own = d
        self.put(l, text, reply, self.finish(l, own) if own is not None else None, fresh)
        for d in apart:
            try:
                other = _blank(self.new_id(), len(self.s["listings"]) + 1)
            except Refuse as e:
                self.refused.append(("start another listing", str(e)))
                break
            self.put(other, text, reply, self.finish(other, d), True)
            self.done.append(f"I started another draft listing: {other['title']}.")
        live = "live" if l.get("listed") else "a draft, not live yet (it goes live when they start matching)"
        return l["title"], f"It is {live}. Say next, as your own words: {reply}"

    def create(self, request: str):
        l = _blank(self.new_id(), len(self.s["listings"]) + 1)
        title, out = self.write(l, request, fresh=True)
        self.done.append(f"I started a draft listing{': ' + title if title else ''}.")
        return f"Started listing {l['id']} ({title or 'untitled'}). {out}"

    def run(self, tool: str, args: dict):
        # As the live Concierge (DemoSession.main_message): on one of their listings, a save to Your info goes to that
        # listing with their own words instead.
        if tool == "update_info" and self.looking not in (None, "me", "new"):
            tool, args = "message_listing", {"listing_id": self.looking, "text": self.typed}
        what = main_agent_what(tool)
        try:
            return True, self._run(tool, args if isinstance(args, dict) else {})
        except Refuse as e:
            self.refused.append((what, str(e)))
            return False, str(e)
        except AgentUnavailable:
            raise
        except Exception:  # never the exception's own words
            self.refused.append((what, WENT_WRONG))
            return False, WENT_WRONG

    def info(self, a):
        """Your info's own rules on the sample: each item read strictly (items_from_model), added to the row of its key
        and shown or hidden (a value already there, either way, is not added twice), each removal matched as the
        person's info matches it (canonical)."""
        rows, bad = your_info.items_from_model(a, self.s["info"])
        gone = your_info.removals_from_model(a, self.s["info"])
        info, added, removed = copy.deepcopy(self.s["info"]), [], []
        for r in rows:
            have = {canonical(v) for x in info if x["key"] == r["key"] for v in x["values"]}
            new = [v for v in r["value"] if canonical(v) not in have]
            if not new:
                continue
            row = next((x for x in info if x["key"] == r["key"] and x["visibility"] == r["visibility"]), None)
            if row is None:
                row = {"key": r["key"], "label": agent.label_for(r["key"]), "values": [],
                       "visibility": r["visibility"], "sensitive": your_info._sensitive(r["key"])}
                info.append(row)
            row["values"] += new
            added.append(row["label"])
        for key, value in gone:
            for x in info:
                if x["key"] == key:
                    keep = [] if value is None else [v for v in x["values"] if canonical(v) != canonical(value)]
                    if len(keep) != len(x["values"]):
                        removed.append(value or x["label"])
                    x["values"] = keep
        info = [x for x in info if x["values"]]
        self.refused += [(f"add {n!r} to your info", f"{p[0]}") for n, p in bad if p]
        if not added and not removed:
            raise Refuse("Your info already has that." if rows or gone else "There was nothing to change.")
        self.s["info"] = info
        self.effects.append({"op": "info", "info": copy.deepcopy(info)})
        parts = ([f"added to your info: {', '.join(dict.fromkeys(added))}"] if added else []) + (
            [f"took out {', '.join(removed)}"] if removed else [])
        self.done.append("I " + " and ".join(parts) + ".")
        return "Saved."

    def _run(self, tool, a):
        if tool == "create_listing":
            request = _text(a.get("request"))
            if not request:
                raise Refuse("Say what the listing is for.")
            return self.create(request)
        if tool == "start_suggestion":
            offered = self.s.get("offered_suggestion")
            if not offered:
                raise Refuse("You haven't been asked about a suggestion.")
            out = self.create(_text(f"{offered.get('seeking')} in {offered.get('city') or ''}".strip(), 300))
            self.s["offered_suggestion"] = None
            self.effects.append({"op": "suggestion_done"})
            return out
        if tool == "message_listing":
            text = _text(a.get("text"))
            if not text:
                raise Refuse("Say what to pass on.")
            l = self.listing(a.get("listing_id"))
            title, out = self.write(l, text)
            self.done.append(f"I took that into {title or 'your listing'}.")
            return out
        if tool == "set_listing_active":
            l = self.listing(a.get("listing_id"))
            if not isinstance(a.get("active"), bool):
                raise Refuse("Say whether to pause or resume it.")
            if not l.get("listed"):
                raise Refuse("Only a live listing can be paused or resumed.")
            l["active"] = a["active"]
            self.effects.append({"op": "active", "id": l["id"], "active": a["active"]})
            self.done.append(f"I {'resumed' if a['active'] else 'paused'} {l.get('title') or 'that listing'}.")
            return "Resumed." if a["active"] else "Paused."
        if tool == "delete_listing":
            l = self.listing(a.get("listing_id"))
            self.s["listings"].remove(l)
            self.effects.append({"op": "delete", "id": l["id"]})
            self.done.append(f"I deleted {l.get('title') or 'that listing'}.")
            return "Deleted."
        if tool == "update_info":
            return self.info(a)
        if tool == "set_settings":
            close, opp = a.get("always_close"), a.get("opportunities")
            if close is not None and not isinstance(close, bool) or opp is not None and not isinstance(opp, bool):
                raise Refuse("Say on or off.")
            if isinstance(close, bool):
                self.s["settings"]["always_close"] = close
                self.effects.append({"op": "settings", "settings": {"always_close": close}})
                self.done.append(f"I turned {'on' if close else 'off'} including close matches on new listings.")
            if isinstance(opp, bool):
                self.refused.append(("change which opportunities you get", NOT_IN_TOUR))
                if not isinstance(close, bool):
                    raise Refuse(NOT_IN_TOUR)
                return "Close matches changed. Opportunities: " + NOT_IN_TOUR
            if not isinstance(close, bool):
                raise Refuse("There was nothing to change.")
            return "Done."
        if tool == "answer_match":
            iid, yes = a.get("intro_id"), a.get("yes")
            if not isinstance(yes, bool):
                raise Refuse("Say yes or no.")
            found = next((i for l in self.s["listings"] for i in l["intros"]
                          if i.get("intro_id") == iid and i.get("status") == "pending"), None)
            if found is None:
                raise Refuse("There's no such match waiting on you.")
            found["status"] = "waiting" if yes else "declined"
            self.effects.append({"op": "answer", "intro_id": iid, "yes": yes})
            self.done.append("I said yes to that match." if yes else "I said not now to that match.")
            return "Answered at once: this is the sample tour, so nobody real is reached. Say it was answered."
        raise Refuse(NOT_IN_TOUR)


def main_agent_what(tool: str) -> str:
    from .demo import DemoSession  # the same words the real Concierge uses for what it couldn't do
    return DemoSession._MAIN_WHAT.get(tool, "do that")


def turn(llm, raw_sample, text, context=None, call=None, check=None) -> dict:
    """One Concierge turn on the tour's sample: {"reply": its words, "effects": the changes, "opened": listing ids}, or
    {"reply": None} when there's no model agent to answer (the tour then answers in its own fixed words). The sample's
    main chat, as sent, is the conversation so far; text is the person's new message (not yet in it). call and check:
    as _Turn takes them. ValueError for a request that isn't a sample and a message."""
    sample = sample_of(raw_sample)
    text = _text(text)
    if sample is None or not text:
        raise ValueError("Bad request.")
    if llm is None or not hasattr(llm, "main_respond"):
        return {"reply": None, "effects": [], "opened": []}
    ids = {l["id"] for l in sample["listings"]}
    if not (context is None or context in ("me", "new") or context in ids):
        context = None
    try:
        ctx = main_agent.context(sample, context) + "\n" + TOUR_NOTE
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ValueError("Bad request.")
    t = _Turn(llm, sample, text, call, check, looking=context)
    try:
        said = t.call(llm.main_respond, _history(sample["main_chat"]), text, t.name, ctx, t.run)
    except AgentUnavailable:
        said = main_agent.UNAVAILABLE
    return {"reply": main_agent.reply(said, t.done, t.refused), "effects": t.effects,
            "opened": list(dict.fromkeys(t.opened))}
