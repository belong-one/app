"""The session behind Belong: real accounts on the account site (DemoSession(real=True): server.APP, the web app,
/me/*, a person's own AI), and, in simulation mode, synthetic people for tests, probe.py, sim.py and CI's leak runs
(SPEC §8). The name is historical: the two-phone demo page is gone.

In simulation mode two people, A and B, join a service already holding synthetic listings. Each person
can hold several listings at once (say, one for dating and one for something else). Each listing has its own conversation with the person's agent, its own draft and
its own introductions, and is matched on its own; a person is never introduced to their
own other listing.

A test can also take over a synthetic person (`take_over`, simulation mode only; nothing on the server reaches it):
they get a phone of their own, held to the same rules as A and B, their live listing is matched
like a phone's, and nothing is decided for them any more until they're handed back.

Everything Belong receives or sends is recorded in a data log (events; presenter_view reads it, and no server reply
carries it):

  in       Belong received something (account facts, a listing, a decision)
  out      Belong sent something to a person, through the Warden (exact payload logged)
  blocked  the Warden refused to let something in or out
  inside   private matching activity (presenter view only; never sent to anyone)

("The room" in code comments is internal shorthand for private matching; it is never
shown to users.)

Privacy rule for this module: `phone_state(slot)` must contain only what that person
may know. Room internals go only into `room_state()`, which only tests, the probe and simulation runs read.

A change the person makes on their profile themselves (a detail's sheet closed, the editor done, Save draft) is kept
on their draft and told to their agent, which may bring only the parts that still say what they replaced in line, and
write the related topics again when what the listing is about changed, by one fixed rule (keep_change,
agent.keep_edit, agent.rereads; SPEC §3); without a model agent the phone offers that change instead.

A wish (an open detail about them or both) is a must only when the person said it (SPEC §5): whatever agent drafts a
listing, a wish saved as required is kept as "ideally" (agent.ground_wishes) unless what they typed themselves for that
listing says one of its values (_said: their messages in its chat, never a turn the app wrote; a new separate listing,
those from the message that led to this one's last save: _said_since), or their agent quotes their answer to its
question about it (the message they typed next after the latest save that kept it as ideally: the listing remembers
which wishes and when, ideally_since, and _answers gives what came after), or its draft already had it as a must; and
at exactness 0.8 or more, where every wish shuts people out, a listing with a wish that passes none of these is made
less exact (agent.ground_exactness). Each save of a model agent is checked against those words, for where it lands (they
go to the check, not into the model's prompt: it has their messages only as its own conversation), and the agent is
told (agent_llm.build_draft, typed_for); the draft of an agent that doesn't take them is held to the rule by its values
before it is kept, without being told (agent_message, _grounded). TRUST.md #45.

A person's account settings (set_settings; SPEC §3) only set each listing's own close matches, questions and verified
people only, which the Warden enforces: where a new listing's questions and verified people only start, and whether a
listing with no match yet has its close matches turned on by itself (_close_by_setting, by the Warden's own checks for
asking) instead of being asked. All start off.

Open details (SPEC §4) travel as draft rows like any other detail, keyed about:name: only a person's agent
writes what one is (its name, whose it is, how it compares, its steps); the phone changes its values and
whether it's shown, and "them" details are always shown. The shared list of details in use (SPEC §6) is
built by the Warden and handed only to agents; phones never get it.

The Matchmaker (SPEC §8.3; _make_matchmaker) is the Matchmaker AI for every session, real accounts and the demo alike
(matching/hybrid.py; OpenAI's API, matchmaker_openai.py, when OPENAI_API_KEY is set): structured bounds in code, every
pair's verdict the AI's, its embeddings ordering which candidates it reads first. Without it nothing is matched (pairs
wait), and the admin panel says so; there is no rules fallback. Only the phones' listings are matched
(run_matchmaker's focus), so only their pairs reach the AI. A model takes seconds to answer and the Matchmaker runs
with the session lock held, so its requests go out on a thread of their own (_OffLock) and their pairs wait for a later
run. Which Matchmaker runs, and what the AI did, is only for room_state (tests, the probe and simulation runs) and the
admin panel's one line (admin_state); phones show nothing of it but what their own agent runs on (phone_state's agent_kind, for
Settings). The leak report audits every request the AI and its embedder were sent (leaks.py, A8 and A32;
_judge_sent, _embed_sent), and the models' own records of what went out.

Below the listings on the Belong tab (SPEC §6.1; your_info.py): each person's own info, gathered from their listings
and their chat with their agent about it, only ever on their own phone; one suggestion at a time (on unless they turn it
off), from the Warden's Demand and its exit_suggestion check; and, only once they turn them on, opportunity cards: real
listings by other people the Matchmaker AI judged against the listing they'd make from their info (your_info.ai_pair),
let out by Warden.exit_opportunity (_opportunities), and taken only by making that listing theirs, through the entry check
(take_opportunity), so only a real introduction both say yes to connects anyone. Each suggestion and card let out is
kept for the leak audit (A9, A10).
"""
from __future__ import annotations

import base64
import bisect
import contextlib
import copy
import hashlib
import hmac
import inspect
import os
import json
import math
import random
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from dataclasses import replace

from . import warden as warden_rules
from . import (accounts, agent, badge_review, badges as badges_module, banned, main_agent, payments, persona_chat, plans,
               preferences, proof_check, proof_fetch, switches, usage, usernames, your_info)
from .agent_llm import (ACCOUNT_KEYS, about_me_line, EDIT_UNSAVED_NOTE, KEPT_IDEALLY, SINGLED_OUT_NOTE, AgentUnavailable, ClaudeAgent, build_draft,
                        description_save_problems, detail_save_problems, edit_message, edit_note, listed_name_problems,
                        read_exactness)
from .accounts import KeyMismatch, StoreError, TooSoon, UsernameTaken
from .badges import (BadgeBook, BadgeError, seed_key as badge_seed_key, seeded_held, seeded_token, shown_code,
                     token as badge_token)
from .agent_openai import OpenAIAgent
from .doors import DoorError, Doors
from .oauth import OAuth, OAuthError, PageError, RedirectError
from .places import country as world_country, resolve as world_city
from .leaks import kept_intros_at_start, leak_report, public_badge_moment, public_held_at_start as leaks_held_at_start
from .matching.marketboard import Marketboard
from .matching.contract import FollowUp, Proposal
from .matching.hybrid import JudgeWaiting, LLMMatcher
from .matching.intent import parse_intent
from .matching.matcher import Bounds
from .matchmaker_openai import FAILURE_STATUS, FAILURE_WORDS, FORMATS as JUDGE_FORMATS, JudgeUnavailable, OpenAIEmbedder, OpenAIJudge
from .vector_store import CompactVectors
from .schema import (AGE_BANDS, ASK_FIRST, NEED_ANSWERS, AVATAR_STYLES, DOORS, SIGN_UP_DOORS, SIGN_UP_DOORS_WITHOUT_TEXTS, FIELD_REGISTRY, FOLLOWUP_MENU, GENDERS, HIDDEN, K_CROWD, MATCH_KINDS,
                     INFO_ITEMS_MAX, OPPORTUNITIES_MAX, SHOWN, Field, Listing, Person, age_band_index, age_band_on, age_facts, age_span_choice, birthday_problem, canonical,
                     ID_CHECK, OLDEST, YOUNGEST, age_on, calendar_date, display_form, field_to_json, is_detail_key, detail_key,
                     listing_to_plain, name_problems, person_to_plain, split_key, value_to_json,
                     strip_invisible, text_problems, vouching_problems)
from .synth import draft_listing, generate  # only to build the demo's board of synthetic people
from .warden import OWN_WORDS, PLACE_KEYS, PUBLIC_BADGES_MOST, Clock, KeptStateBroken, ReceiptLogBroken, RefusedByWarden, Warden, account_problem, kept_labels, \
    unchanged

# Shown with a sign-up code, which the demo puts on screen because there is no SMS provider.
SMS_NOTE = "Demo only: no text message is sent"
# What a request for a text message code, the ID check or anything only they need gets while they are off
# (switches.py), in plain words that name neither (the server answers their routes as unknown ones before this).
VERIFY_OFF = "That isn't something Belong can do."
SLOTS = ("A", "B")  # the two demo phones; a synthetic person taken over gets a phone too (take_over)
SLOT_ID = re.compile(r"[A-Za-z0-9]{1,16}")  # a taken-over phone's id: their person id, safe in URLs and HTML
APPROACH_LIMIT = 9  # introductions per listing per day (the Warden's limit)
GUESSED_PLACES = {"city", "country"}  # see _Listing.provisional
PER_RUN = 3  # at most this many new introductions per listing in one Matchmaker run, so nobody gets them all at once
LOOK_PAST = 1000  # how far down each listing's ranking the Matchmaker looks, past people already introduced
CHOICES_MAX = 100  # shown or hidden choices remembered per listing (built-ins, plus open details not drafted yet)
MESSAGE_MAX = 1000  # characters in one message to a match
# A chat link (TRUST.md #166): how long one may wait to be opened, and how long its window may go without checking in
# before it counts as closed (the page checks in every few seconds while it is open). Seconds.
TALK_OPEN_WITHIN = 15 * 60
TALK_GRACE = 90
PERSONA_REPLIES = 30  # a simulated person replies at most this many times in one conversation
REACTIONS = ("👍", "❤️", "😂", "😮", "🙏")  # the only reactions a message can get
# What a listing's own agent says when Belong has news for it: (one, several), by kind (DemoSession._tell).
NOTICES = {
    "match": ("Belong found someone for this listing.", "Belong found {n} people for this listing."),
    "question": ("Belong has a question for this listing.", "Belong has {n} questions for this listing."),
    # Once per listing at most (the Warden asks "include close matches?" only once), so one sentence either way.
    "close": ("No match yet, so I've included close matches for this listing, as your settings ask. They're one-way: "
              "they aren't told about you. You can turn them off on this listing.",) * 2,
}
# The person's account settings (the menu's Settings), all off until they turn one on. They only set a listing's own
# choices, which the Warden enforces: "questions" is where a new listing's questions start; "close" turns a listing's
# close matches on by itself, where Belong would otherwise ask whether to include them (DemoSession._close_by_setting);
# "verified" is where a new listing's verified people only starts (SPEC §5: never on unless they turn it on).
SETTINGS = ("always_close", "always_questions", "always_verified")
# The web app's lines said once per account (DemoSession.app_opened), kept with its settings.
SAID_ONCE = ("handover_app", "web_start")
# A listing's own choices (DemoSession.set_prefs): close matches, questions, and verified people only (private, like
# the other two: matched only with people whose account passed the ID check). All off unless the person turns one on.
PREFS = ("notify_close", "notify_questions", "verified_only")
# And what the Belong tab offers beyond their own listings (SPEC §6.1): suggestions, on until they turn them off (they
# involve nobody else: one line from what many people near them look for), and opportunities, off until they turn them
# on (real listings by other people looking for what they could offer, from their own info).
TAB_SETTINGS = {"suggestions": True, "opportunities": False}


# A dating listing without a headline is named by its kind; any other is named by its phrases or description.
KIND_TITLES = {"dating": "Dating"}
# What a match shows once the other person deleted their account (DemoSession.delete_account).
DELETED_NAME = "Deleted account"
DELETED_NOTE = "This person deleted their account."
# The demo's seeded badge (SPEC §2, "Badges"; badges.BadgeBook.seed_demo): fixed demo copy, so the presenter can show a
# holders-only listing at work. Most of its holders are simulated people.
# Who may issue badges while the ID check is off (badge_issuer): Monthly, paid through Stripe, stands in for it.
ISSUER_PLAN = "Badges can be issued from an account on Monthly."
# Why an account Google doesn't sign in to can't issue badges (badge_issuer): nothing would keep it once its sessions end.
ISSUER_REACH = "Only an account you sign in to with Google can issue badges."
DEMO_BADGE = {"name": "Demo members", "issuer_name": "Demo issuer", "label": "Presenter",
              "description": "A badge for showing holders-only listings in the demo. Most of its holders are simulated "
                             "people."}


def _join(items: list) -> str:
    items = [str(i) for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _without_invisible(x):
    """Every text in a connected AI's arguments as a phone would show it (schema.strip_invisible)."""
    if isinstance(x, str):
        return strip_invisible(x)
    if isinstance(x, dict):
        return {k: _without_invisible(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_without_invisible(v) for v in x]
    return x



def match_status(mine, theirs, connected: bool) -> str:
    """A match's status on a phone (and so in Found), from this person's answer, the other person's and
    whether the Warden counts them connected. Connected only as the Warden counts it: a yes it didn't count (a badge
    lost since a match through holders only was issued, Warden.record_decision) reads on both phones exactly like a
    yes still waiting for the other person, so it never tells anyone the other no longer holds a badge (TRUST.md #92)."""
    if mine is None:
        return "pending"
    if theirs is False:
        return "closed"
    if theirs is None or not connected:
        return "waiting"
    return "connected"

class _NotAllowedThere(Exception):
    """The country step of a proof check said the badge isn't allowed in the applicant's country: the application closes
    (badges.COUNTRY_REFUSAL) without the proof being sent anywhere."""


NAME_SENT = "name_sent"  # proof_checks: the keyed digest of the ID check's name an examine request carried


class _NameGone(Exception):
    """A proof sent while the applicant's own ID check stood in for an identity document's photo, whose ID check gives no
    name any more (their verification ended, or the ID check is off): it goes back to waiting for proof, its proof
    dropped, and the card asks for that photo as it does everyone else's (badges.BadgeBook.public_proof_back)."""


class _RefusedByCode(Exception):
    """A proof check that code decided before any AI saw the proof (badges.CODE_REFUSALS): a profile page Belong couldn't
    open under proof_fetch's rules, or one without the applicant's own code on it."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# What a connected AI's save_listing is told about remove (TRUST.md #108): fixed words, never the AI's own.
AI_REMOVE_NEW = "remove is only for a listing that already exists: leave it out to start a new one."
AI_REMOVE_NOT_ON = ("remove may name only details on this listing, by their keys as listings gives them (never kind, "
                    "first_name, age_band or gender).")
AI_REMOVE_AND_SAVE = "A detail can't be saved and removed in one call: leave it out of listing or out of remove."


def ai_merge(args: dict, current, remove=()) -> tuple:
    """(args, problems, kept: the keys carried over as they were): a connected AI's save_listing (connected.py), merged onto the listing as it is (current, the
    draft without guesses), so the save changes only the details it names (SPEC §6.4). Every detail on the listing that
    the call leaves out, built-in, sensitive or open, shown or hidden, goes into the call as it is, with the visibility
    it has; after a change of kind only what is about the person carries over (agent.carry_over's rule for built-ins,
    so never a sensitive one, which the person has to give and show again for the new request; keep_details's for open
    details). A built-in the call lists with no value stays exactly as it is, value and shown or hidden (only a value
    the call gives is a change). A detail goes only when remove names its key (a built-in is then listed with no value,
    which build_draft clears on purpose; an open detail is left out). Built-ins that aren't sensitive are already kept
    by build_draft's own carry_over, so only sensitive ones are added here. The result goes through build_draft and the
    Warden like any save; nothing here decides anything about anyone else."""
    remove = list(dict.fromkeys(remove or ()))
    on = {f["key"]: f for f in (current or {}).get("fields", [])
          if isinstance(f, dict) and f.get("enabled", True) is not False and f.get("value") not in (None, "", [])}
    if any(k not in on or k in (*ACCOUNT_KEYS, "kind") for k in remove):
        return args, [AI_REMOVE_NOT_ON], set()
    fields, details = args.get("fields"), args.get("details")
    if not isinstance(fields or [], list) or not isinstance(details or [], list):
        return args, [], set()  # build_draft refuses its form
    # A built-in listed with no value stays as it is, value and shown or hidden: only remove takes one off, and only a
    # value given changes it (so a mention can never show a hidden detail, nor hide one the person showed with a tap).
    fields = [{**f, "values": [str(v) for v in on[f["key"]]["value"]] if isinstance(on[f["key"]]["value"], (list, tuple))
               else [str(on[f["key"]]["value"])], "visibility": on[f["key"]].get("visibility", HIDDEN)}
              if isinstance(f, dict) and f.get("key") in on and not is_detail_key(f.get("key")) and not f.get("values")
              and f.get("key") not in (*ACCOUNT_KEYS, "kind")
              else f for f in fields or []]
    details = list(details or [])
    named = {f.get("key") for f in fields if isinstance(f, dict)}
    named |= {detail_key(d.get("about"), canonical(d["name"])) for d in details
              if isinstance(d, dict) and isinstance(d.get("name"), str)}
    if named & set(remove):
        return args, [AI_REMOVE_AND_SAVE], set()
    changed = bool((current or {}).get("kind") and args.get("kind") and args.get("kind") != current.get("kind"))
    kept = set()
    for key, f in on.items():
        if key in named or key in remove:
            continue
        about, name = split_key(key)
        value = f.get("value")
        values = [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]
        if about:
            if changed and about != "me":
                continue
            details.append({"name": f.get("name") or name, "about": about, "compare": f.get("compare", "same"),
                            "steps": list(f.get("steps") or []), "values": values,
                            "visibility": f.get("visibility", SHOWN), "required": f.get("required", True) is not False,
                            "their_words": ""})
            kept.add(key)
        elif f.get("sensitive") and key not in ACCOUNT_KEYS:
            if changed:
                continue  # agent.carry_over's rule: a sensitive detail never outlives a change of kind
            fields.append({"key": key, "values": values, "visibility": f.get("visibility", HIDDEN)})
            kept.add(key)
    for key in remove:
        if not is_detail_key(key):
            fields.append({"key": key, "values": [], "visibility": on[key].get("visibility", HIDDEN)})
    return {**args, "fields": fields, "details": details}, [], kept


class DemoError(ValueError):
    """A request the demo can't carry out (shown to the user as a message)."""


class PayElsewhere(DemoError):
    """With Stripe on (DemoSession.payments), a simulated way to get verified or upgraded, refused: the server sends the
    person to Stripe instead (payments.py), so no caller (a phone, the connector, an agent) gets either for free."""


PAY_ON_PHONE = "Get verified or change your plan from your phone's Plan screen."
PAY_FORM_SIGNUP = "Use a text message to sign up; you can get verified from your phone."


def _alone(request) -> bool:
    """Is this a request to the Matchmaker AI about one listing alone (no candidates: whether it hunts one person)?"""
    return isinstance(request, dict) and request.get("candidates") == []


class _OffLock:
    """The Matchmaker AI's judge (or its embedder) as the demo calls it. A model takes seconds to answer and the Matchmaker runs with the
    session lock held, so a request goes to the judge on a thread of its own and the run goes on without it (the
    judge raises hybrid.JudgeWaiting: its pairs wait). When the answer comes, `done` is called (the session counts a
    change, so the Matchmaker runs again soon) and the next run that sends the same request gets it at once. A request
    the judge failed on gets its failure instead (its pairs wait) for FAILED_FOR seconds, and is asked again after
    that. A request the Warden's screen refused (below) waits only while the board is as it was when it was refused
    (board(): the session's generation and board change count): the same request made from a board changed since is
    screened again, never refused for the older board's sake (a detail hidden and shown again, a text changed and
    changed back). With inline() true (tests), or a judge marked answers_at_once (a stand-in with no model: probe.py's,
    the tests'), the judge is called directly.

    Every request passes screen(request) (the Warden's check, warden.exit_judge_request, against the board as it is
    then) just before it is handed to the judge: with the session lock held, on the thread, so a request that waited
    in the queue while someone hid a detail, paused or deleted a listing, or the demo was reset, never goes (it fails,
    and its pairs wait). forget() drops everything queued or answered (on a reset). Whatever the judge
    raises, the thread always lets the request go and ends cleanly, so later requests are still asked.

    A Matchmaker run computed off the session lock (DemoSession.match_begin) puts it on hold() first: an answer already
    here is still read, but every new request is only staged, neither queued nor asked, until release() (with the
    session lock held, once the Matchmaker's record holds it: LLMMatcher.publish) queues it for the screen and the
    thread as above, or discard() drops it (the run doesn't count). On hold a request is never answered inline.

    A request called with first=True (the embedder's requests holding a focus listing's own entry: hybrid._embed; the
    judge's question about one listing alone, and its pair requests holding a listing new or changed: hybrid._judged's
    is_new) goes in a line of its own that the thread asks before the rest, in the order they came, and
    is never the one let go when the queue is full while another is there: a new listing's own vector and verdicts are
    never behind other listings' older requests. Called so again while it waits in the other line, it moves to the
    front line."""

    # Requests waiting for the thread; when there are more, the oldest that isn't a question about one listing alone
    # goes first (a later run asks again): a pair's verdict counts only once its listings have been asked about alone,
    # so those questions are never pushed out by the pair requests that need them.
    QUEUED = 512
    KEPT = 1024  # answers waiting for a run to read them (more than a run queues, so none is lost before it is read)
    FAILED_FOR = 60.0  # seconds a request the judge failed on waits before it is asked again
    takes_first = True  # hybrid._embed and hybrid._send may call it with first=True

    def __init__(self, judge, done, inline, screen=None, lock=None, board=None):
        self.judge, self._done, self._inline = judge, done, inline
        self.screen, self._session_lock, self._board = screen, lock, board
        self._lock = threading.Lock()
        self._answers = {}  # request (as text) -> (when, the judge's answer or what it failed with, board() if refused)
        self._queue = deque()  # (request as text, request) waiting for the thread
        self._front = deque()  # the same, called with first=True: asked before everything in _queue
        self._busy = set()  # requests queued or being asked (or staged while on hold)
        self._holding = False  # on hold (hold): new requests are staged, not queued
        self._staged = []  # (request as text, request, first) staged while on hold, in order
        self._thread = None
        self.refused = 0  # requests the screen stopped

    def _screened(self, request) -> bool:
        try:
            allowed = self.screen is None or bool(self.screen(request))
        except Exception:
            allowed = False
        if not allowed:
            self.refused += 1
        return allowed

    def _locked_screen(self, request) -> bool:
        if self._session_lock is None:
            return self._screened(request)
        with self._session_lock:  # the board as it is now
            return self._screened(request)

    def _ask(self, request, recheck):
        """Hand the request to the judge, which runs recheck (the Warden's check again, against the board then) before
        every later attempt of its own (a retry, another response format), if it can (OpenAIJudge)."""
        if "recheck" in inspect.signature(self.judge).parameters:
            return self.judge(request, recheck=recheck)
        return self.judge(request)

    def answers_inline(self) -> bool:
        """Is each request answered on the caller's thread (tests' inline(), or a stand-in marked answers_at_once)?"""
        return bool(self._inline() or getattr(self.judge, "answers_at_once", False))

    def hold(self) -> None:
        """New requests are staged until release() or discard() (a run off the session lock). Never with an inline
        judge: its screen needs the session lock, which such a run doesn't hold."""
        if self.answers_inline():
            raise RuntimeError("a judge that answers inline can't be put on hold")
        with self._lock:
            self._holding = True

    def release(self) -> None:
        """Off hold: every staged request is queued for the thread (screened there, against the board then, like any
        other), oldest first, within QUEUED."""
        with self._lock:
            self._holding = False
            staged, self._staged = self._staged, []
            for key, request, first in staged:
                self._enqueue(key, request, first)
            self._start()

    def _enqueue(self, key, request, first) -> None:
        """Queue a request (with self._lock held): first=True in the front line. When more than QUEUED wait, the
        oldest in the other line that isn't a question about one listing alone goes (a later run asks again); only
        with none there, the oldest in the front line."""
        (self._front if first else self._queue).append((key, request))
        while len(self._queue) + len(self._front) > self.QUEUED:
            line = self._queue if self._queue else self._front
            gone = next((item for item in line if not _alone(item[1])), line[0])
            line.remove(gone)
            self._busy.discard(gone[0])

    def _start(self) -> None:
        if (self._queue or self._front) and self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def discard(self) -> None:
        """Off hold, and every staged request dropped: never queued or sent (asked again by a later run if needed)."""
        with self._lock:
            self._holding = False
            for key, _, _ in self._staged:
                self._busy.discard(key)
            self._staged = []

    def __call__(self, request, first=False):
        with self._lock:
            holding = self._holding
        if holding and self.answers_inline():
            raise JudgeUnavailable("on hold")  # never the inline screen without the session lock: these pairs wait
        if not holding and self.answers_inline():  # (a stand-in with no model: no thread)
            if not self._screened(request):  # (the session lock is the caller's)
                raise RefusedByWarden("refused by the Warden's check")
            return self._ask(request, self._screened)
        key = json.dumps(request, ensure_ascii=False, sort_keys=True)
        with self._lock:
            if key in self._answers:
                when, got, refused_at = self._answers[key]
                if not isinstance(got, BaseException):
                    del self._answers[key]  # read once: the matcher keeps the verdicts itself
                    return got
                if isinstance(got, RefusedByWarden) and self._board is not None and refused_at != self._board():
                    del self._answers[key]  # refused for a board that has changed since: screened again, as new
                elif time.monotonic() - when < self.FAILED_FOR:
                    raise JudgeUnavailable(str(got) or "no answer")  # these pairs wait meanwhile
                del self._answers[key]
            if key not in self._busy and self._holding:
                self._busy.add(key)
                self._staged.append((key, request, bool(first)))  # queued only on release(), once the run is applied
            elif key not in self._busy:
                self._busy.add(key)
                self._enqueue(key, request, bool(first))
            elif first:  # waiting in the other line: to the front line
                item = next((item for item in self._queue if item[0] == key), None)
                if item is not None:
                    self._queue.remove(item)
                    self._front.append(item)
                else:
                    self._staged = [(k, r, f or k == key) for k, r, f in self._staged]
            self._start()
        raise JudgeWaiting()

    def busy(self) -> int:
        """Requests queued or being asked."""
        with self._lock:
            return len(self._busy)

    def forget(self) -> None:
        """Drop every request queued and every answer not yet read: they were built from a board that is gone."""
        with self._lock:
            for key, *_ in list(self._queue) + list(self._front) + self._staged:
                self._busy.discard(key)
            self._queue.clear()
            self._front.clear()
            self._staged = []
            self._answers.clear()

    def _work(self) -> None:
        try:
            while True:
                with self._lock:
                    if not self._queue and not self._front:
                        self._thread = None  # (in the same hold as the check, so no request is left unasked)
                        return
                    key, request = (self._front or self._queue).popleft()
                stop = refused_at = None
                try:
                    if self._session_lock is not None:
                        with self._session_lock:  # the board as it is now, not as it was when the request was made
                            allowed = self._screened(request)
                            refused_at = None if allowed or self._board is None else self._board()
                    else:
                        allowed = self._screened(request)
                        refused_at = None if allowed or self._board is None else self._board()
                    got = self._ask(request, self._locked_screen) if allowed else RefusedByWarden(
                        "refused by the Warden's check")
                except Exception as e:  # its failure is the answer: those pairs wait
                    got = e
                except BaseException as e:  # (one that would end the thread: an answer too, then the thread ends)
                    got = stop = e
                with self._lock:
                    self._busy.discard(key)
                    self._answers[key] = (time.monotonic(), got, refused_at)
                    while len(self._answers) > self.KEPT:
                        del self._answers[next(iter(self._answers))]
                try:
                    self._done()
                except Exception:
                    pass
                if stop is not None:
                    raise stop
        except BaseException:
            with self._lock:  # ending early: the next call starts another thread for what is left
                self._thread = None
            raise


class _MatcherBusy:
    """The Matchmaker while a run of it is going off the lock (DemoSession._matcher_now): its judge (so callers know
    there is one), every verdict waiting (your_info's WAITING) and no vector, never touching its caches or record."""

    def __init__(self, matcher):
        self.judge = getattr(matcher, "judge", None)
        self._matcher = matcher

    def ask_pair(self, board, listing, other_id):
        return None if self.judge is None else "waiting"

    def vector_of(self, board, pid):
        return None

    def proposal_for(self, *args):
        return self._matcher.proposal_for(*args)  # a scratch board of its own: no state of the Matchmaker's


class _Run:
    """One Matchmaker run between DemoSession.match_begin and match_apply: what it read from the session (its focus,
    today's introductions, the pairs already introduced, the board change and board it reads, the session's
    generation and Matchmaker), whether it is computed off the lock (and its judge and embedder held), and its result."""

    def __init__(self, **kw):
        self.result, self.done = None, False
        self.__dict__.update(kw)


_SEQ_LOCK = threading.Lock()
_LAST_SEQ = [0]


def _next_seq() -> int:
    """A number for one chat entry, larger than every one before it (microseconds of real time, or one more than the
    last), so the web app can merge a person's chats in the order things were said."""
    with _SEQ_LOCK:
        _LAST_SEQ[0] = max(_LAST_SEQ[0] + 1, time.time_ns() // 1000)
        return _LAST_SEQ[0]


class Chat(list):
    """A chat's entries (the main agent's, Your info's, a listing's), each numbered when it is added (seq_of) without
    changing the entry itself: the number goes to the person's own view beside the chat (phone_state's "chat_seq"),
    never into the entries, which stay exactly what was said."""

    def __init__(self, items=()):
        super().__init__()
        self._seqs = {}
        for e in items:
            self.append(e)

    def _stamp(self, e) -> None:
        if not hasattr(self, "_seqs"):
            self._seqs = {}
        self._seqs[id(e)] = (e, _next_seq())

    def append(self, e) -> None:
        super().append(e)
        self._stamp(e)

    def insert(self, i, e) -> None:
        super().insert(i, e)
        self._stamp(e)

    def extend(self, items) -> None:
        for e in items:
            self.append(e)

    def __iadd__(self, items):
        self.extend(items)
        return self

    def seq_of(self, e) -> int:
        got = getattr(self, "_seqs", {}).get(id(e))
        if got is None or got[0] is not e:  # put in some other way: numbered now
            self._stamp(e)
            got = self._seqs[id(e)]
        return got[1]

    def seqs(self) -> list:
        out = [self.seq_of(e) for e in self]
        if len(self._seqs) > len(self):  # entries taken out (del, pop, remove, a slice): their records go with them
            self._seqs = {id(e): self._seqs[id(e)] for e in self}
        return out


class _MainChat(Chat):
    """A person's main chat (TRUST.md #152): it keeps only entries their web app view can show. Each entry is checked
    once, as it is added in any way (append, insert, extend, +=, an index or a whole list put there), with the Warden's
    own rule for that part of the view (warden.app_chat_entry); one that fails is kept as the Warden's fixed line
    instead, and only the failing check's name goes to the server's error output, never the entry. So one entry can
    never keep a person's page refused (Warden.exit_app_view still refuses any view that would leak)."""

    @staticmethod
    def _kept(e):
        kept, problem = warden_rules.app_chat_entry(e)
        if problem is not None:
            print(f"Belong: a main chat entry was kept as a fixed line ({problem})", file=sys.stderr, flush=True)
        return kept

    def append(self, e) -> None:
        super().append(self._kept(e))

    def insert(self, i, e) -> None:
        super().insert(i, self._kept(e))

    def __setitem__(self, i, e) -> None:
        if isinstance(i, slice):
            e = [self._kept(x) for x in e]
            super().__setitem__(i, e)
            for x in e:
                self._stamp(x)
        else:
            old = self[i]
            seq = self.seq_of(old)  # in the old entry's place in the order things were said
            e = self._kept(e)
            super().__setitem__(i, e)
            self._seqs.pop(id(old), None)  # the old entry's record goes with it
            self._seqs[id(e)] = (e, seq)


def _chat(attr, kind=Chat):
    """An attribute that is always a Chat (or kind): a plain list put there becomes one."""
    private = "_" + attr
    return property(lambda self: getattr(self, private),
                    lambda self, value: setattr(self, private, value if isinstance(value, kind) else kind(value)))


class _Listing:
    """One of a person's listings: its own chat with their agent, draft and introductions."""

    chat = _chat("chat")

    def __init__(self, slot: str, n: int, listing_id: str = None):
        self.n = n
        self.id = listing_id or f"demo{slot}-{n}"  # the listing's id in matching
        # [{"from": "agent"|"me", "text": str}]; a notice also has "notice" (its kind) and "count"; "from": "change" is the
        # short line saying their agent was told about a change they made on their profile (keep_change).
        self.chat = []
        self.agent_conversation = []  # the agent's own history for this listing
        self.agent_busy = False
        # Save changes pressed with changes their agent is bringing in line: the listing goes to the Warden's entry check
        # once that turn ends (DemoSession.save_profile, _finish_save), so their one save carries its update too.
        self.save_after = False
        # While busy: where the running turn began in agent_conversation, or None before it took anything in (_relist).
        self.agent_turn_start = None
        self.draft = None
        # Whether the phone shows this listing's profile: from the first time it's live or its draft is ready, for
        # good (DemoSession._has_profile). Until then the phone shows only the chat with their agent.
        self.has_profile = False
        # Where it was made: "app" (the phone or the web app), or "ai" (the person's own AI made it through Belong's
        # tools: ai_save_listing). In memory with the listing; on their own view only, never on the board.
        self.origin = "app"
        self.entry = None  # {"accepted": bool, "problems": [...]}
        self.followups = []  # pending [{"question_id", "question_text"}]
        self.intro_ids = []
        # All off unless the person turns them on: with the gear, a yes to "Want to include close matches?" (close
        # matches only), or their account settings (DemoSession.new_listing, _close_by_setting).
        self.prefs = {k: False for k in PREFS}
        # Holders only (SPEC §5): the number of one of the person's own badges this listing requires, or None. Their own
        # listing state; the board carries only the badge's opaque token (Listing.holders_only).
        self.badge = None
        # The listing's choices were set on it (set_prefs): its own from then on, never reset by the account settings.
        self.own_prefs = False
        self.asked = set()  # (question_id, about) already answered: never asked again
        # The rule-based agent asked which kind of match this is: {"text": their message, "options": [...]}
        self.pending_kind = None
        # What the person typed for this listing before it had a chat of its own here (DemoSession._said): for a
        # separate listing their agent started, their messages before the one that started it, from the one that led to
        # the other's last save; for a synthetic person taken over, their description and messages, as the simulation
        # counts them.
        self.said_before = []
        # Each wish an agent's save kept as ideally because nothing they typed said it (agent.ground_wishes, and
        # agent.ground_exactness for a listing made less exact over it), and how many messages they had typed for this
        # listing at the latest such save (len(DemoSession._said)): only the message they type next can be their answer
        # to their agent's question whether it must be met (DemoSession._answers, agent.answered). Kept while the wish
        # is on the draft as ideally; the person's own listing state, never sent anywhere.
        self.ideally_since = {}
        # What they told this listing's agent about themselves (agent_llm: about_me, and about_me_hidden for what they
        # asked to keep hidden), kept here as it was saved: never on the listing, and a later save of the draft can't drop
        # it. It is only suggested for their own info (DemoSession._info_pending), and goes when this listing goes.
        self.about_me, self.about_me_hidden = [], []
        # Which detail of the listing its agent said holds each of those (agent_llm: about_me's "detail"), so nothing
        # says one isn't on the profile when it is there in other words (agent.on_listing checks it there).
        self.about_me_under = {}
        # Where they are, as the instant first draft guessed it from keywords, until an agent decides. Places
        # are the guesses that can say something about someone (an origin or a family's country), so a model
        # agent isn't handed them: it reads their words itself, and they're dropped unless its draft has them.
        # (With a model agent there's no instant draft at all: see prefill.)
        self.provisional = set()
        # The person's own choices of shown or hidden for this listing's details, key -> visibility: what they
        # saved (_sync_draft) and what they set in the editor (set_visibility). Every agent draft keeps them
        # unless its agent chose otherwise on purpose (agent.keep_visibility), so hidden stays hidden.
        self.choices = {}
        # Without a model agent: what the phone offers to change too after a change the person made on their profile
        # themselves (DemoSession.keep_change, agent.offers), until they answer or the part changes.
        self.offers = []
        # Made from an opportunity the person took (DemoSession.take_opportunity): the listing it was about, for its title
        # and so the same opportunity isn't offered again.
        self.from_opportunity = None
        # Sensitive details the person's own AI asked to show (DemoSession.ai_request_shown): key -> until when the
        # request waits for the person's own tap on their phone (confirm_shown). Never shown by the AI itself.
        self.show_requests = {}


def _current(attr):
    """A _Slot attribute that reads and writes the current listing's value."""
    return property(lambda self: getattr(self.listing(), attr),
                    lambda self, value: setattr(self.listing(), attr, value))


class _Slot:
    """One phone: one person with an account (verified or not, Person.verified), any number of listings."""

    main_chat = _chat("main_chat", _MainChat)
    info_chat = _chat("info_chat")

    def __init__(self, slot: str, person_id: str = None):
        self.slot = slot
        # The person (owner of the listings) on the board: a kept account's own board id once it has an account
        # (DemoSession.board_person_id), the same on every seat; demo<slot> for the demo's phones.
        self.person_id = person_id or f"demo{slot}"
        self.taken_over = person_id is not None  # a synthetic person the presenter answers as
        self.person = None
        self.name = None
        # Their plan (plans.PLANS): on the account alone, never on the person on the board; phones see only their own.
        self.plan = "free"
        # What their agents used today for that plan's allowance (usage.py): the real day (DemoSession._real_now), its
        # count, and the notices already given (plans.NOTICE: (day, plan, "warn" or "paused")). Their own; never on
        # the board.
        self.usage_day, self.used, self.noticed = None, 0, set()
        # Their own daily allowance on Free, set for their account by Belong staff (AccountStore.set_daily_tokens;
        # None: Free's own number). Kept in the store, never in the facts persist_accounts writes, so a save from the
        # phone can never overwrite it.
        self.own_tokens = None
        # How the account was verified ("id_check" or "staff", None while not verified): on the account and its own
        # phone alone, never on the person on the board, so matches see the same "Verified" either way.
        self.verified_by = None
        # The country of their identity document (an ISO 3166-1 alpha-2 code) as the ID check read it, for a session
        # without an account store only (with one, AccountStore.id_country is the only source: _kyc_country). Used for
        # nothing but the country step of Belong's proof check of public badge applications; never on the board, never
        # on any phone, never sent to an agent or the Matchmaker.
        self.id_country = None
        # The name printed on their identity document as the ID check read it, for a session without an account store
        # only (with one, AccountStore.id_name is the only source: _kyc_name). Used for nothing but their own public
        # badge proof checks, in place of a photo of their identity document; never on the board, never on any phone,
        # never sent to an agent or the Matchmaker.
        self.id_name = None
        # Whether their gender is one they chose themselves because their ID document gave none (payments.py): shown
        # as stated, not checked, on their own phone and Belong staff's card. Never on the board.
        self.gender_stated = False
        # Their birthday (YYYY-MM-DD), as they typed it at sign-up or as their ID check read it: a private account fact
        # that gives their age band and the age they turn this year (schema.age_facts, for the year in force:
        # refresh_age_bands), the age kept on the person on the board only to check a stated dating age range (TRUST.md
        # #172). The birthday itself is never on the board, never on a listing, never sent to an agent, the Matchmaker or
        # anyone else; only their own phone shows it. None for an account kept before birthdays (its stored age band stands) and for synthetic
        # people.
        self.birth_date = None
        self.listings: list[_Listing] = []
        self.current = None  # id of the listing being edited
        self.receipts = []
        self.last_n = 0  # the highest listing number this person has used, deleted listings included
        self.settings = {k: False for k in SETTINGS}  # account-wide, all off until they turn one on (set_settings)
        self.tab = dict(TAB_SETTINGS)  # suggestions on, opportunities off, until they change them (set_tab)
        self.avatar = AVATAR_STYLES[0]  # their profile icon's style (set_avatar): kept with their settings, theirs alone
        # Their own info (your_info.py): only their phone ever shows it. Items, the values they removed (never gathered
        # again from their listings), how many times it changed, and their chat with their agent about it.
        self.info, self.info_removed, self.info_rev = [], set(), 0
        # The suggestions for their info they dismissed, (key, canonical value): never suggested again.
        self.info_declined = set()
        self.info_chat = [{"from": "agent", "text": your_info.INFO_CHAT_START}]
        self.info_conversation, self.info_busy = [], False
        # Where a running main or Your info turn began in its conversation (None while none runs): only what came before
        # it is kept across a restart (DemoSession._slot_plain).
        self.main_turn_start = self.info_turn_start = None
        # Their chat with their main agent (main_agent.py), which acts for them through the same methods their taps
        # call: only their phone ever shows it.
        self.main_chat = [{"from": "agent", "text": main_agent.MAIN_CHAT_START}]
        self.main_conversation, self.main_busy = [], False
        # Each finished model turn of that chat that acted on listings of theirs: (start, end) in main_conversation and
        # the listing ids, so a turn only about listings since deleted leaves the model's record (_forget_gone_turns).
        self.main_turns = []
        self.main_cards = True  # whether this turn's surface draws the chat's cards (main_message's `cards`)
        self.main_bare = None  # what this turn's own message only asks to be made, saying nothing of what for
        # Greeted on their first sign-in and not answered yet (verify): their next message is about themselves.
        self.greeted = False
        # The suggestion the main agent asked about ("Would you like a listing for ...?": suggest_ask), as {seeking,
        # city}, until they answer it; None otherwise.
        self.offered_suggestion = None
        # The web app's once-only lines already said (app_opened): "handover_app", "web_start". Kept in the account's
        # settings in the store, so a restart never repeats them.
        self.said = set()
        # The main agent's one question before opportunities are on (_opportunity_ask): what each was about (canonical,
        # never asked again), the one waiting on their answer (its words for it, or None), and the categories they said
        # no to; and what the last search for it was worked out from.
        self.asked, self.asking, self.declined, self.ask_key = set(), None, set(), None
        # They turned opportunities off themselves after having them on: their own no to all of them, so the agent
        # never asks again (they can turn them on in Settings, or ask it).
        self.opps_turned_off = False
        # Their own opportunity scope and display preferences (preferences.py), set by telling their main agent.
        self.scope, self.scope_rev, self.view = preferences.empty_scope(), 0, preferences.default_view()
        self.card_seen = {}  # card id -> when it first showed on their phone (sorting newest first)
        self.dismissed_suggestions, self.dismissed_opportunities = set(), set()
        self.suggestion = (None, None)  # (what it was worked out from, the Suggestion's dict or None)
        self.opportunities = (None, [])  # (what they were worked out from, the cards)
        # Each listing already tested for them: (what it was tested from, {listing id: (that listing as it was, the
        # card or None)}), so a check-in after an unrelated change asks the Warden nothing again (and adds no receipts).
        self.opportunity_cache = (None, {})
        # A kept account (accounts.py; DemoSession.seat): what opened and verified it, as keyed hashes only, which front
        # it was made in, the facts as last saved (persist_accounts saves only what changed), and whether it was deleted
        # (an agent's turn still running for it then stops).
        self.door_key = self.id_key = None
        self.front = "app"
        self.persisted = None
        # Private badges on their own phone (SPEC §2, "Badges"): the badge an invite code they typed or opened offers
        # (as the Warden let it out, exit_badge_offer), the badges they last saw as theirs (number -> name, so a notice
        # can name one that has since gone), the badges they chose to leave, and the notices of badges no longer held.
        self.badge_offer = None
        # Their public badge applications as their own agent last told them (ref -> main_agent.badge_token), so each
        # change is said in their main chat once (DemoSession._badge_progress). None until first read: what is there
        # then is taken as told.
        self.badge_said = None
        # Refs of public badges their agent's reply to an ask is answering right now (_main_apply_for_badge): the reply
        # alone says where each stands, so _badge_progress says nothing of them meanwhile.
        self.badge_replying = set()
        self.deleted = False
        # Values the person's own AI made shown, with when (DemoSession._ai_made_shown): what its messages are checked
        # against for a day (Warden.exit_ai_text). Theirs alone, in memory.
        self.ai_shown = []

    def listing(self, listing_id=None) -> _Listing:
        listing_id = listing_id or self.current
        found = next((l for l in self.listings if l.id == listing_id), None)
        if found is None:
            raise DemoError("No such listing.")
        return found

    # The current listing's state, for code (and tests) that work with one listing at a time.
    chat = _current("chat")
    draft = _current("draft")
    entry = _current("entry")
    followups = _current("followups")
    intro_ids = _current("intro_ids")
    agent_conversation = _current("agent_conversation")
    agent_busy = _current("agent_busy")


# What a session of real accounts keeps of each phone across a restart (DemoSession._slot_plain, _listing_plain): only
# these names, each read back in its own type (_apply_kept). Never a running turn's flags (agent_busy, main_busy,
# info_busy, a typing simulated person), never a cache the Warden's outputs are worked out again from (suggestion,
# opportunities, opportunity_cache, badge_offer), never the slot id or anything about the seat.
_SLOT_KEPT = ("last_n", "current", "receipts", "usage_day", "used", "noticed", "info", "info_removed", "info_rev",
              "info_declined", "info_conversation", "main_conversation", "main_turns", "greeted", "offered_suggestion",
              "asked", "asking", "declined", "opps_turned_off", "scope", "scope_rev", "view", "card_seen",
              "dismissed_suggestions", "dismissed_opportunities", "badge_said", "ai_shown")
_LISTING_KEPT = ("n", "agent_conversation", "draft", "has_profile", "origin", "entry", "followups", "intro_ids", "prefs",
                 "badge", "own_prefs", "asked", "pending_kind", "said_before", "ideally_since", "about_me",
                 "about_me_hidden", "about_me_under", "provisional", "choices", "offers", "from_opportunity", "show_requests",
                 "save_after")


def _board_read_at(intros, listings) -> dict:
    """What restoring a kept board needs of each listing's history (AccountStore._compact_board): {listing id: the board
    changes something kept is read at}. A kept introduction is read at its board change, the board it was made from
    and sent at, its close match's passing and each yes (Warden.restore_introduction, and the audit after it); a kept
    question at the board it was made from and the one it went out at, for its own listing and each it was made from
    (_restore_followups, leaks R5 and A34). Read from the kept bodies alone (intros' and listing_state's), as plain
    data: anything out of shape names nothing (it isn't restored either)."""
    out: dict = {}

    def add(listing_ids, *changes):
        for lid in listing_ids:
            if isinstance(lid, str):
                out.setdefault(lid, set()).update(c for c in changes if type(c) is int)

    for body in intros:
        record = body.get("warden") if isinstance(body, dict) else None
        if not isinstance(record, dict):
            continue
        pair = (record.get("person_a"), record.get("person_b"))
        made = body.get("made") if isinstance(body.get("made"), dict) else {}
        yes_at = body.get("yes_at") if isinstance(body.get("yes_at"), dict) else {}
        add(pair, record.get("board_change"), record.get("passed_on"), made.get("made_at"), made.get("sent"),
            body.get("close_passed"), *yes_at.values())
    for _, body in listings:
        items = body.get("followups_out") if isinstance(body, dict) else None
        for item in items if isinstance(items, list) else ():
            out_ = item.get("out") if isinstance(item, dict) else None
            made = item.get("made") if isinstance(item, dict) else None
            if not (isinstance(out_, dict) and isinstance(made, dict)):
                continue
            listing_ids = [out_.get("person_id")] + (made["listings"] if isinstance(made.get("listings"), list) else [])
            add(listing_ids, out_.get("board_change"), made.get("made_at"))
    return out


def _plain(value):
    """A phone's own state as plain JSON, nothing else: sets, tuples and dicts with keys other than plain text are
    written as {"$set": [...]}, {"$tuple": [...]} and {"$dict": [[key, value], ...]}; a model SDK's message part (in an
    agent's conversation) as its own plain form. Anything else raises TypeError (never pickled)."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (set, frozenset)):
        return {"$set": sorted((_plain(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))}
    if isinstance(value, tuple):
        return {"$tuple": [_plain(v) for v in value]}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        if all(isinstance(k, str) and not k.startswith("$") for k in value):
            return {k: _plain(v) for k, v in value.items()}
        return {"$dict": [[_plain(k), _plain(v)] for k, v in value.items()]}
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return _plain(dump())
    raise TypeError("not plain data")


def _unplain(value):
    """_plain's data read back (TypeError or ValueError on anything out of its shape)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [_unplain(v) for v in value]
    if not isinstance(value, dict):
        raise TypeError("not plain data")
    if len(value) == 1 and next(iter(value)) in ("$set", "$tuple", "$dict"):
        tag, inner = next(iter(value.items()))
        if not isinstance(inner, list):
            raise ValueError("not plain data")
        if tag == "$set":
            return {_unplain(v) for v in inner}
        if tag == "$tuple":
            return tuple(_unplain(v) for v in inner)
        if not all(isinstance(kv, list) and len(kv) == 2 for kv in inner):
            raise ValueError("not plain data")
        return {_unplain(k): _unplain(v) for k, v in inner}
    if any(k.startswith("$") for k in value):
        raise ValueError("not plain data")
    return {k: _unplain(v) for k, v in value.items()}


def _apply_kept(target, fresh, body: dict, names) -> None:
    """Each kept name back on target, only in the type the fresh object has it in (any plain value where its default is
    None); anything else keeps the default."""
    for name in names:
        if name not in body:
            continue
        try:
            value = _unplain(body[name])
        except (TypeError, ValueError):
            continue
        default = getattr(fresh, name)
        if default is None or type(value) is type(default):
            setattr(target, name, value)


def _kept_chat(chat) -> dict:
    """A chat as kept: its entries and the number each was given (Chat.seq_of), so a restart keeps their order and the
    phone's record of what it has seen."""
    return {"entries": [_plain(e) for e in chat], "seqs": chat.seqs()}


def _restored_chat(kind, kept):
    """A kept chat (_kept_chat) back as a chat of this kind, each entry added the chat's own way (a main chat's each
    checked again by the Warden's rule for it: _MainChat) with its own number; numbers given from now on come after
    every kept one. None if it isn't exactly a kept chat."""
    if not isinstance(kept, dict):
        return None
    try:
        entries = _unplain(kept.get("entries"))
    except (TypeError, ValueError):
        return None
    seqs = kept.get("seqs")
    if not (isinstance(entries, list) and isinstance(seqs, list) and len(seqs) == len(entries)
            and all(type(n) is int for n in seqs)):
        return None
    chat = kind()
    for e, n in zip(entries, seqs):
        chat.append(e)
        chat._seqs[id(chat[-1])] = (chat[-1], n)
    with _SEQ_LOCK:
        _LAST_SEQ[0] = max([_LAST_SEQ[0], *seqs])
    return chat


class RealClock:
    """Real time (UTC), for what no phone may move: each account's day for its plan's allowance (plans.py) and the
    doors' codes, puzzles and daily limits (doors.py). The demo's own clock (Clock) moves on every time the Matchmaker
    runs, and any phone can make it run, so nothing that limits or runs out reads that one. advance: tests and the
    probe only, to stand for a day going by."""

    def __init__(self):
        self._offset = timedelta()

    def now(self) -> str:
        return (datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) + self._offset).isoformat() + "Z"

    def advance(self, **kw) -> None:
        self._offset += timedelta(**kw)



# What a connection showed or sent is kept for the leak audit (A19) with its secrets as hashes: an access token's MAC,
# a renewal token and a code in a return address, each only when it has exactly its issued shape, are replaced by a
# hash of the same shape, so the audit still reads every shape and the process never holds a working secret (TRUST.md
# #111). A value of any other shape is kept as it is, for the audit to flag.
_AI_SECRET_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
_AI_ACCESS_SHAPE = re.compile(r"(at_[A-Za-z0-9_-]{1,800}\.)([A-Za-z0-9_-]{43})")
_AI_CODE_IN_URL = re.compile(r"([?&]code=)([A-Za-z0-9_-]{43})(?=&|$)")


def _ai_hashed(secret: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(b"belong-audit:" + secret.encode()).digest()).decode()[:43]


def _ai_redacted(reply):
    if isinstance(reply, str):
        return _AI_CODE_IN_URL.sub(lambda m: m.group(1) + _ai_hashed(m.group(2)), reply)
    if isinstance(reply, dict) and set(reply) >= {"access_token", "refresh_token"}:
        out = dict(reply)
        m = _AI_ACCESS_SHAPE.fullmatch(out["access_token"]) if isinstance(out["access_token"], str) else None
        if m is not None:
            out["access_token"] = m.group(1) + _ai_hashed(m.group(2))
        if isinstance(out["refresh_token"], str) and _AI_SECRET_SHAPE.fullmatch(out["refresh_token"]):
            out["refresh_token"] = _ai_hashed(out["refresh_token"])
        return out
    return reply


# A typed message that is a bare answer to a yes-or-no question and nothing else ("yes", "no thanks", "sure, please"),
# never a request that only starts like one ("Please find me ...", "No, I want ...").
_BARE_WORDS = frozenset("yes yeah yep yup sure ok okay please no nope nah not now thanks thank you show me go ahead "
                        "definitely of course".split())


def _bare_answer(text) -> bool:
    words = re.findall(r"[a-z]+", str(text or "").lower())
    return bool(words) and all(w in _BARE_WORDS for w in words) and agent.yes_or_no(text) is not None


# Why matching is stopped, as staff's admin panel says it (DemoSession.admin_matching): fixed words only.
MATCH_STOPPED = ("board not real: listings with no account here", "board not real: synthetic people on the board",
                 "board not real: a simulated person is taken over", "no listing to match", "matching off",
                 "judge resting", "embedder resting")
# A Matchmaker AI client's error the admin panel shows: exactly one of its own fixed words (matchmaker_openai.FAILURE_WORDS,
# or FAILURE_STATUS and a three-digit status). Anything else is shown only as ERROR_NOT_SHOWN.
_ADMIN_ERROR = re.compile("|".join(map(re.escape, FAILURE_WORDS)) + "|" + re.escape(FAILURE_STATUS) + "[0-9]{3}")
ERROR_NOT_SHOWN = "an error not shown"
_ADMIN_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z?")
_ADMIN_MODEL = re.compile(r"[A-Za-z0-9 .,:/_()-]{1,160}")


def _admin_int(n) -> int:
    return n if type(n) is int else 0


def _admin_counts(d) -> dict:
    """Only the whole-number counts of a dict, under keys that are fixed words."""
    return {k: n for k, n in (d or {}).items() if type(k) is str and re.fullmatch(r"[a-z_]{1,40}", k) and type(n) is int}


def _admin_time(t):
    return t if isinstance(t, str) and _ADMIN_TIME.fullmatch(t) else None


def _admin_model(m: dict) -> dict:
    """A Matchmaker AI client's state for the admin panel: its model, token counts, resting, and the last error."""
    error = m.get("last_error") or ""
    model = m.get("model")
    out = {"model": model if isinstance(model, str) and _ADMIN_MODEL.fullmatch(model) else "",
           "usage": _admin_counts(m.get("usage")),
           "resting": m.get("resting") is True,
           "last_error": error if isinstance(error, str) and (not error or _ADMIN_ERROR.fullmatch(error))
           else ERROR_NOT_SHOWN,
           "last_status": _admin_int(m.get("last_status"))}
    if m.get("format") in JUDGE_FORMATS:
        out["format"] = m["format"]
    return out


class DemoSession:
    def __init__(self, seed: int = 7, agent="auto", people: int = 300, matchmaker="auto", wall=None, store=None,
                 account_key: bytes = None, verify: bool = None, real: bool = False,
                 badge_reviewer=None, proof_checker=None, proof_fetcher=None, embedder="auto"):
        """agent: "auto" picks a model-powered agent when one is configured (else the rule-based
        agent), None forces the rule-based agent (tests), or pass any object with respond(conversation, text,
        first_name, age_band, current, in_use=...).
        people: how many synthetic people share the board with the two phones.
        matchmaker: "auto" (or "ai") for the Matchmaker AI on OpenAI's API when it can run (_make_matchmaker), None for
        none (nothing is matched, and the presenter and admin panels say so), or pass a judge (request -> answer,
        hybrid.LLMMatcher's; a stub in tests). The same for real accounts and the demo.
        embedder: the Matchmaker AI's embedder: "auto" for OpenAI's embeddings alongside OpenAI's judge, None for none
        (candidates in board order), or pass one (request -> answer; a stub in tests).
        wall: real time for plans and doors (RealClock; a Clock in tests that need a fixed day).
        store, account_key: accounts kept between restarts (accounts.AccountStore, attach_store); without one, as
        before: phones A and B, nothing kept.
        verify: text messages and the ID check on (True) or off (False); None reads the server's switch
        (switches.verify_on: off unless BELONG_VERIFY=on).
        real: real people's accounts (the account site, TRUST.md #127 and #128), never the demo: no synthetic people at
        all (people must be 0), only seated accounts' listings on the board (_board_is_real, checked before anything
        is matched or listed), the Matchmaker AI like the demo, behind the same Warden checks (_judge_screen,
        _embed_screen), and as each person's own agent OpenAI's model when OPENAI_API_KEY is set (never
        Claude, whatever BELONG_AGENT says; a stub object in tests; None: the rules), which is sent only what that person
        is shown plus their own hidden details (TRUST.md #132); none of the presenter's tools (take over, hand back,
        attack, the badge batch on demand) and no seeded badge.
        badge_reviewer: Belong's review of a new public badge's name (badge_review.py): None (the default) for none, so
        proposals wait for Belong staff in the admin panel; "auto" for the review agent on the session's own model agent
        when it has one (BELONG_BADGE_REVIEW=ai|rules overrides; the server passes "auto"); or a callable (request ->
        answer; a stub in tests).
        proof_checker: Belong's proof check of public badge applications (proof_check.py): None (the default) for none,
        so nothing is granted and the person's card says checking needs Belong's AI; "auto" for OpenAI's model with web
        search when OPENAI_API_KEY is set (BELONG_PROOF_CHECK=rules turns it off; the server passes "auto"); or a
        callable (stage, request) -> notes or answer (a stub in tests). Nobody else decides an application."""
        if real and people != 0:
            raise ValueError("A session of real accounts has no synthetic people.")
        self.real = bool(real)
        self.lock = threading.Lock()
        # Held by a Matchmaker run from match_begin to match_apply (or match_abandon), taken and let go only with the
        # lock held, never waited on: never two runs at once, and code holding the lock reads it to know a run is going
        # (matching_busy). The audit's own (server._beat): one audit at a time, likewise only ever tried.
        self.match_lock = threading.Lock()
        self.audit_lock = threading.Lock()
        # Text messages and the ID check (switches.py): off by default. While off, nothing asks for a phone number or
        # an identity document, nothing sends a code, no phone, message, AI tool or page shows a Verified mark, verified
        # people only is never on, and accounts open through the compute puzzle (sign_up_doors). Stored verification
        # data is kept untouched either way.
        self.verify_on = switches.verify_on() if verify is None else verify is True
        self.store = None
        self.wall = wall or RealClock()
        self.people = people
        self._agent_choice = agent
        self._matchmaker_choice = matchmaker
        self._embedder_choice = embedder
        self._judge = None  # the Matchmaker AI's judge, off the lock; kept across resets (its usage, its answers)
        self._embedder = None  # its embedder, off the lock, the same way
        # The numbers behind plans and doors (plans.NUMBERS), set in the admin panel; kept across resets.
        self.plan_numbers = plans.defaults()
        self.plan_numbers_seen = []  # every set of numbers in force before a change (leaks A21 reads them)
        self.generation = 0
        # People who use Belong through their own AI assistant (the connector). Their matches are
        # told, because what they write to that person passes through the assistant's provider.
        self.assistant_slots: set = set()
        self.run_inline = False  # tests: run agent work directly instead of on a thread
        # The ID check and payments through Stripe's sandbox (payments.Payments), when the server runs with Stripe keys
        # (server.serve alone sets it); None: both simulated, as before. Kept across resets.
        self.payments = None
        self.stripe_hosts = None  # the server's host names, for the audit of Stripe's return addresses (A21)
        self._account_key = None  # the store's account key (attach_store): what the badge book's keyed hashes use
        self._kept_warden = None  # the Warden whose receipt log the store keeps (_restore_receipts), once there is one
        # Without a store (the demo's own phones), a receipt's account hash is keyed with this session's own random key.
        self._local_ref_key = secrets.token_bytes(32)
        # The person's own AIs (oauth.py), with kept accounts only (attach_store); hosts: the names the server answers
        # to (server.allowed_hosts), so a connection made at a name it no longer answers to stops counting. ai_replies:
        # what a connection showed or sent (the consent page, Settings' list, the return to the AI, its tokens, every
        # secret as a hash: _ai_redacted), the latest only, for the leak audit (leaks A19); in memory, never shown.
        self.oauth = None
        self.hosts = None
        self.ai_replies = []
        # The leak audit's record of a connected AI's tool calls and messages (leaks A20): kept only when ai_audit is
        # set (tests and the simulation), never on the live server.
        self.ai_audit = False
        self.ai_calls = []
        self._ai_before = {}  # slot -> its phone view as a connected AI's save_listing began (the audit only)
        # With ai_audit on: everything a person's own model agent was handed, with whose turn it was (_agent_call;
        # leaks A27). Never on the live server.
        self.agent_sent = []
        # Every account page reply the Warden let out (server.account_page; leaks A23), with whose it was: the latest
        # 1,000, in memory only.
        self.account_pages = []
        # Everything a person was handed (every phone view with its effects, the web app's included; leaks A26), with
        # whose it was: the latest 1,000, in memory only.
        self.phone_replies = []
        # Chat links (TRUST.md #166): by the hash of the link's secret, {"slot", "account", "person", "intro", "grant":
        # the AI connection that asked, "made", "generation", "wid": its window's own id, "window": the hash of its
        # window's secret once opened, "seen"}. The secrets themselves are never kept. With ai_audit on (never on the
        # live server), chat_links_out holds every link handed to a connected AI, for the audit (leaks A31); every reply
        # a window was given is kept for A26 (talk_replies). The latest 500 each, in memory only.
        self.chat_links, self.chat_links_out, self.talk_replies = {}, [], []
        # Public badges (badges.py, "Public badges"): the reviewer's choice, every request it was sent and every list of
        # a person's own asks let out (the latest 500 each, for the audit A29), and the background review's thread.
        self._badge_reviewer_choice = badge_reviewer
        self.review_requests = []
        self._reviewing = set()  # refs of public badges whose review is out now (public_reviews): never sent twice at once
        self.public_badge_replies = []
        self.public_badge_lists = []  # every list of made badges' names a person's agent was given (A29)
        # The audit's own findings on each review request and made-names list against the badge store as it was when
        # it was kept (leaks.public_badge_moment), each {"of": that very record, "found": [...]} so they pair by
        # identity, never by position; a reply carries its own ("found"). And the audit's own count of a person's
        # public badges not over, taken as each new ask or application is kept ({"person", "found"}).
        self.review_found = []
        self.public_badge_list_found = []
        self.public_badge_counts = []
        # Every offer of narrower badges put on a reply (_badge_choices), with the audit's moment check of it (A29).
        self.public_badge_choices = []
        self._review_thread = None
        # Applications (badges.py, "Applying"): the proof checker's choice, every request it was sent as kept (the proof
        # replaced by whether it was sent; A30), the applications whose check is out now, the research notes per badge
        # (about the badge, never anyone: memory only), every admin count of applications let out, and the thread.
        self._proof_checker_choice = proof_checker
        # How a public profile's page is opened for a badge proven by a code on one (proof_fetch.Fetcher: its badge's
        # sites only, public addresses only), injected so no test reaches the network: None is the real one.
        self.proof_fetcher = proof_fetcher if proof_fetcher is not None else proof_fetch.Fetcher()
        self.proof_requests = []
        # The audit's own findings on each answers request kept, against the badge's questions as they were then
        # (leaks.public_badge_moment "answers_request"), paired by identity: a re-review that later gives the badge other
        # questions doesn't make a request that was right when sent read as wrong, and one that was wrong then still is.
        self.proof_found = []
        self._checking = set()
        self._setting_up = set()  # made badges whose setup (what to send) is out now
        self._placing = set()  # (badge, country, region) places whose research is out now
        self._proof_research = {}
        self._proof_country = {}  # (badge, kinds, country code) -> "allowed" or "not_allowed": about a badge, never anyone
        self.public_admin_replies = []
        self._check_thread = None
        # For the audit A30 only, never the proof: a key of this session's own, the keyed digest of each proof accepted
        # under its application's keyed name, the keyed digest of each badge's research notes, and how many public
        # receipts each decision on a public badge wrote.
        self._proof_audit_key = secrets.token_bytes(32)
        self.proof_accepted = {}
        self.research_digests = []
        self.public_decided_receipts = []
        self.reset(seed)
        if store is not None:
            self.attach_store(store, account_key)

    def _make_agent(self):
        """Pick the personal agent. BELONG_AGENT=openai|claude|rules forces one; otherwise
        OpenAI if OPENAI_API_KEY is set, then Claude if configured, else the rule-based agent. Real accounts: OpenAI when
        OPENAI_API_KEY is set, else the rules; never Claude, and BELONG_AGENT is not read (TRUST.md #132)."""
        if self._agent_choice is None:
            return None, "Rule-based agent (offline)"
        if self._agent_choice != "auto":
            return self._agent_choice, "Model-powered agent"
        if self.real:
            try:
                llm = OpenAIAgent()
                return llm, f"OpenAI agent ({llm.model})"
            except AgentUnavailable as e:
                return None, f"Rule-based agent: {e}"
        wanted = os.environ.get("BELONG_AGENT", "auto").strip().lower()
        if wanted == "rules":
            return None, "Rule-based agent (BELONG_AGENT=rules)"
        reasons = []
        if wanted in ("auto", "openai"):
            try:
                llm = OpenAIAgent()
                return llm, f"OpenAI agent ({llm.model})"
            except AgentUnavailable as e:
                reasons.append(str(e))
        if wanted in ("auto", "claude"):
            try:
                llm = ClaudeAgent()
                return llm, f"Claude agent ({llm.model})"
            except AgentUnavailable as e:
                reasons.append(str(e))
            except Exception as e:  # e.g. the SDK found no credentials
                reasons.append(f"Claude not configured ({type(e).__name__})")
        return None, "Rule-based agent: " + "; ".join(reasons)

    def _agent_call(self, st, fn, *args, **kw):
        """One call to a person's own model agent. With the leak audit's record on (ai_audit: tests and the simulation,
        never the live server), what it was handed is kept first, with whose turn it is (leaks A27: no other person's
        hidden data, no other account's sign-in data)."""
        if self.ai_audit:
            try:
                sent = json.loads(json.dumps({"args": list(args), "kw": {k: v for k, v in kw.items()
                                                                         if not callable(v)}}, default=str))
            except (TypeError, ValueError):
                sent = repr((args, kw))
            self.agent_sent.append({"person": st.person.id if st.person is not None else st.person_id,
                                    "method": getattr(fn, "__name__", "?"), "sent": sent})
            del self.agent_sent[:-1000]
        return fn(*args, **kw)

    def _make_matchmaker(self) -> tuple:
        """(the Matchmaker, what the presenter's and admin's panels say about it). The Matchmaker AI for every session:
        on OpenAI's API (or the servers BELONG_MATCHMAKER_URL and BELONG_EMBEDDINGS_URL name) when it can run, or a
        judge passed in (tests). It is treated as hostile: the structured bounds are code, and the Warden checks every
        request before it goes and every proposal after. Without a judge nothing is matched (every pair waits), and the
        label says so plainly; without an embedder, candidates are read in board order."""
        bounds = Bounds(k_crowd=K_CROWD, max_per_person=LOOK_PAST)
        choice = self._matchmaker_choice
        if choice is None:
            return LLMMatcher(None, None, bounds=bounds), "Matching is off: no Matchmaker AI"
        if callable(choice):
            if self._judge is None:
                self._judge = self._off_lock(choice)
            embedder = self._embedder_choice
            if callable(embedder) and self._embedder is None:
                self._embedder = self._off_lock(embedder, self._embed_screen)
            return (LLMMatcher(self._judge, self._embedder if callable(embedder) else None, bounds=bounds,
                               vectors=CompactVectors()),
                    "Matchmaker AI: a stand-in judge (no model)")
        if self._judge is None or not isinstance(self._judge.judge, OpenAIJudge):
            try:
                self._judge = self._off_lock(OpenAIJudge())
            except JudgeUnavailable as e:
                return LLMMatcher(None, None, bounds=bounds), f"Matching is off: the Matchmaker AI can't run ({e})"
        embedder, note = self._embedder_choice, ""
        if callable(embedder):
            if self._embedder is None:
                self._embedder = self._off_lock(embedder, self._embed_screen)
        elif embedder is None:
            self._embedder, note = None, "; no embeddings (board order)"
        elif self._embedder is None or not isinstance(self._embedder.judge, OpenAIEmbedder):
            try:
                self._embedder = self._off_lock(OpenAIEmbedder(), self._embed_screen)
            except JudgeUnavailable as e:
                self._embedder, note = None, f"; no embeddings, board order ({e})"
        return LLMMatcher(self._judge, self._embedder, bounds=bounds, vectors=CompactVectors()), self._ai_label(note)

    def _ai_label(self, note: str = None) -> str:
        """The Matchmaker AI's label: its models (OpenAIJudge.describe, the ones that actually answered once some
        have) and its embeddings model."""
        model = getattr(self._judge, "judge", None)
        embed = getattr(self._embedder, "judge", None)
        if note is None:
            note = f"; embeddings: {embed.model}" if isinstance(embed, OpenAIEmbedder) else "; no embeddings (board order)"
        elif not note and isinstance(embed, OpenAIEmbedder):
            note = f"; embeddings: {embed.model}"
        return f"Matchmaker AI: {model.describe()}{note}" if isinstance(model, OpenAIJudge) else self.matchmaker_status

    def _matcher_now(self):
        """The Matchmaker for what code holding the lock asks of it (opportunities: your_info.ai_pair, embedding_order):
        itself, or while a run is going (matching_busy) a stand-in that touches none of its state: every verdict
        waiting, no vector (board order)."""
        return _MatcherBusy(self.matcher) if self.matching_busy() else self.matcher

    def _off_lock(self, fn, screen=None) -> _OffLock:
        """The judge or embedder as the demo calls it (off the session lock), behind the Warden's check (screen:
        _judge_screen for the judge, _embed_screen for the embedder)."""
        if isinstance(fn, (OpenAIJudge, OpenAIEmbedder)) and fn.on_health is None:
            fn.on_health = self._health_line
        return _OffLock(fn, self._judge_answered, lambda: self.run_inline, screen=screen or self._judge_screen,
                        lock=self.lock, board=self._board_now)

    @staticmethod
    def _health_line(line: str) -> None:
        """The Matchmaker AI's judge or embedder started resting after an error, or answers again: one line on the
        server's error output (where "Matching stopped" goes), in its client's fixed words, never a request's contents."""
        print(line, file=sys.stderr, flush=True)

    def _board_now(self) -> tuple:
        """Which board a Warden refusal of a request to the Matchmaker AI was made against (_OffLock): the session's
        generation and the board's change count. A plain read of two numbers: no listing, nothing of anyone's."""
        return self.generation, self.board.changes

    def _judge_screen(self, request) -> bool:
        """The Warden's check on a request to the Matchmaker AI (warden.exit_judge_request), just before it is handed
        to the model's client, against the board as it is now and with its labels from the Matchmaker's own record of
        what it kept: called with the session lock held. A request the current Matchmaker didn't keep, one built
        before a reset, or one no longer true of a listing in it (a detail hidden, a listing paused or deleted since)
        never goes. The same for real accounts and the demo."""
        if not isinstance(self.matcher, LLMMatcher):
            return False
        labels = kept_labels(request, self.matcher.payloads, self.matcher.labels)
        return self.warden.exit_judge_request(request, labels, self.board)

    def _embed_screen(self, request) -> bool:
        """The Warden's check on a request to the Matchmaker AI's embedder (warden.exit_embed_request), as
        _judge_screen is for the judge."""
        if not isinstance(self.matcher, LLMMatcher):
            return False
        labels = kept_labels(request, self.matcher.embed_payloads, self.matcher.embed_labels)
        return self.warden.exit_embed_request(request, labels, self.board)

    def _judge_answered(self) -> None:
        """The Matchmaker AI answered a request (or failed on it), off the lock: a change, so the Matchmaker runs again
        soon and reads it."""
        with self.lock:
            self.changes += 1

    def _agent_label(self) -> str:
        """What the personal agents run on, for the presenter's panel: for the OpenAI agent, the models that actually
        answered (OpenAIAgent.describe, models.py's routing), else the label it was set up with."""
        if isinstance(self.llm, OpenAIAgent) and self.llm.models_used:
            return self.llm.describe()
        return self.agent_status

    def _matchmaker_label(self) -> str:
        """What the presenter's and admin's panels say runs the matching: the Matchmaker AI's models (the ones that
        actually answered once some have), or that matching is off and why."""
        return self._ai_label(None) if isinstance(getattr(self._judge, "judge", None), OpenAIJudge) \
            and self.matcher.judge is not None else self.matchmaker_status

    def matchmaker_state(self) -> dict:
        """For the presenter's panel only: whether the Matchmaker AI runs, the counts of its last run (how each pair
        was decided or why it waits), requests still out, requests the Warden's check stopped, and the models' own
        records (model, response format, token usage, last error, whether resting after a failure)."""
        how = {}
        for d in self.matcher.decisions.values():
            how[d["how"]] = how.get(d["how"], 0) + 1
        out = {"ai": self.matcher.judge is not None, "last_run": dict(self.matcher.last_run), "decided": how,
               "requests_out": self._judge.busy() if self._judge is not None else 0,
               "refused": self._judge.refused if self._judge is not None else 0}
        model = getattr(self._judge, "judge", None)
        if isinstance(model, OpenAIJudge):
            out.update(model.state())
        if self._embedder is not None:
            embed = getattr(self._embedder, "judge", None)
            out["embedder"] = {"requests_out": self._embedder.busy(), "refused": self._embedder.refused,
                               **(embed.state() if isinstance(embed, OpenAIEmbedder) else {})}
        return out

    def details_in_use(self) -> dict:
        """The shared list of details in use, as the Warden builds it from the board (once a day): what every
        person's agent is given, the model agents as data and the offline agent as its only vocabulary. Phones
        never get it. Each list handed out is kept for the leak audit (which rebuilds it from the board and
        needs it to be exactly the same) and logged once, with the Warden's receipt for building it."""
        if not self._board_is_real():
            return {}
        start = len(self.warden.receipts)
        built = self.warden.details_in_use(self.board)
        if not any(d["built_at"] == built.built_at and d["board_change"] == built.board_change
                   for d in self.outputs["details_in_use"]):
            self.outputs["details_in_use"].append(built.to_dict())
            self.in_use = vocabulary = built.vocabulary()
            self._event("out", "Details in use, for every person's agent",
                        f"Built by the Warden from shown details at least {K_CROWD} different people use, at most once "
                        "a day. Agents are given it as data, so the same thing is written the same way. Phones never get it.",
                        payload={section: len(items) for section, items in vocabulary.items()},
                        receipts=self._receipts_since(start))
        return built.vocabulary()

    # -- setup -----------------------------------------------------------------

    def reset(self, seed: int = None) -> None:
        """Start the session again (a fresh board, Warden and phones), with this seed, else 7; a session that keeps its
        state across restarts (keeps_session) keeps its own seed, the one its kept receipt log is keyed from, and puts
        back what it kept."""
        if seed is None:
            seed = self.seed if self.keeps_session else 7
        self.seed = seed
        self.generation += 1
        self.llm, self.agent_status = self._make_agent()
        self.rng = random.Random(seed)
        self.personas = {} if self.real else {p.person.id: p for p in generate(self.people, seed)}
        # Real accounts run on real time (TRUST.md #131): their Warden's clock is the session's own RealClock, so "unchanged
        # for a week", the daily limits and message times are real days. The demo's clock is simulated and moves on with
        # every Matchmaker run (_advance_demo_clock).
        self.clock = self.wall if self.real else Clock()
        # The year in force (TRUST.md #172, _year_in_force), moved only by refresh_age_bands, so the board never mixes
        # years. Each move is logged (board change, year), and every birthday as it takes effect (board change, person
        # id, birthday), in memory only, for the audit (leaks A35).
        self._catch_up_clock()
        self._ages_year = self._year_in_force()
        self.ages_years = [(0, self._ages_year)]
        self.birthday_log = []
        self._test_birthdays = {}
        if self.keeps_session and getattr(self, "warden", None) is self._kept_warden:
            self.persist_session()  # the log's last receipts kept before its Warden goes
        self.warden = Warden(self.clock, key=hashlib.sha256(f"demo-audit-{seed}".encode()).digest(),
                             approach_limit_per_day=APPROACH_LIMIT)
        self._receipts_kept = 0  # how many of this Warden's own receipts are kept in the store (persist_session)
        if self.keeps_session:  # before anything records a receipt: the kept log continued, never started again
            self._restore_receipts()
        self.board = Marketboard()
        # Private badges (badges.py): kept in the account store with it (in memory without one, gone on a reset), and
        # their tokens on the board made with a key of this board's own, never stored.
        attempts = None
        if getattr(self, "badges", None) is not None:
            attempts = self.badges.attempts  # failed invite codes are counted across a reset, never cleared by one
            self.badges.close()
        self.badges = BadgeBook(self.store, self._account_key if self.store is not None else None)
        if self.store is not None:  # past judgments under older review rules don't stand: asked again, reviewed afresh
            self.badges.public_refusals_retired(badge_review.RULES_VERSION)
        if attempts is not None:
            self.badges.attempts = attempts
        # A board kept across restarts (keeps_session) keeps its key too, so the tokens kept on it stay its own: made from
        # the account key (which is never in the database), never stored. Otherwise a key of this board's own.
        self._badge_key = hmac.new(self._account_key, b"board-badge-tokens", hashlib.sha256).digest() \
            if self.keeps_session else secrets.token_bytes(32)
        self._badge_of_token = {}  # board token -> badge number: only to show a person their own badges
        self._badge_tick_at = None  # when the badge tick last ran (real time); the daily update's day is the store's
        self.badge_replies = []  # every dashboard reply and accept screen's badge let out (leaks A16), the latest only
        # Every card and search reply Belong staff's person tools let out (admin_people.py; leaks A18), the latest only.
        self.admin_replies = getattr(self, "admin_replies", [])[-1000:]
        self._board_kept = 0  # the last board change kept in the store (persist_session), or put back from it
        # What was last kept of each seated account and listing (("a", account id) or ("l", listing id) -> its JSON),
        # each account's listings then, and what a batch being written moves on (_kept_changes, _kept_saved).
        self._kept_texts, self._kept_lids, self._kept_pending, self._kept_restore = {}, {}, None, None
        # Kept introductions not issued again yet (one with a simulated test person, until their listing is back), and
        # each restored listing's matches in the order it had them (_restore_waiting_intros).
        self._intros_waiting, self._intro_order, self._kept_followup_ns, self._links_waiting = [], {}, [], []
        self._intros_gone = set()  # kept introductions both of whose listings were deleted: their rows dropped next save
        self._intros_in_store = set()  # the introductions the store holds rows of (_kept_saved, _restore_board)
        # For the audit (leaks A36): what the store kept of each introduction when the session started, read with the
        # audit's own SQL before anything was restored, and the ids of those the Warden issued again.
        self._kept_intros_at_start, self._intros_restored = {}, set()
        # After a restart: questions about a simulated test person's listing waiting for it to be back
        # [(listing id, question, what that listing showed)], the Warden's limits on each test person as they stood
        # ({person id: kept_windows}), and the simulated replies owed when a stop cut one off [(intro id, listing id)].
        self._followups_waiting, self._test_windows_kept, self._persona_owed = [], {}, []
        if self.keeps_session:  # the kept board back as it was, before anything else goes on it (test people after)
            self._restore_board()
        if self.real:  # no seeded badge in a session of real accounts
            self._seeded_number, self._seeded_code, self._seeded_token = None, None, None
        else:
            self._seed_badge(seed)
        for p in self.personas.values():
            seeded = draft_listing(p, self.clock.now())
            if not self.verify_on:  # verified people only is never on while the ID check is off (switches.py)
                seeded = replace(seeded, verified_only=False)
            self.warden.admit(p.person, seeded, self.board, history=True)
        self.events = []
        # drafts: the session's own record of the would-be listings it registered with the Warden before asking the
        # Matchmaker AI about them (your_info.ai_pair), what the audit reads such a request against (A8).
        self.outputs = {"followups": [], "details_in_use": [], "suggestions": [], "opportunities": [],
                        "asks": [], "drafts": []}
        self._event("inside", "Matching service started",
                    "Real accounts only: no synthetic listings." if self.real else
                    f"{len(self.board.listings())} synthetic listings, all accepted by the Warden's entry check.")
        # The simulated test people (add_test_people; pre-alpha, server.PRE_ALPHA_TEST_PEOPLE), back on every fresh board.
        self.test_people = {}
        self.test_people_refused = []
        if getattr(self, "_test_people_spec", None):
            self._admit_test_people()
        if not self._kept_restore:  # (a kept board's: once its accounts are seated again, _restore_people)
            self.details_in_use()  # today's shared list, built with the board (its receipt among the seed's)
            self.warden.demand(self.board)  # and today's Demand, what suggestions are made from (likewise)
        self._seed_receipts = len(self.warden.receipts)
        # The holdings already kept when this receipt log begins (leaks A30: their receipts are in a log that is gone).
        self.public_held_at_start = leaks_held_at_start(
            {"db": self.badges.store._db, "lock": self.badges.store._lock} if self.badges._store is not None else None)
        # The Matchmaker doesn't remember who was introduced, so it ranks everyone; the demo skips pairs
        # already introduced and lets out at most PER_RUN new ones per listing each run. The rules alone or
        # with the Matchmaker AI (_make_matchmaker); either way the same Proposal contract and the same Warden checks.
        old = getattr(self, "matcher", None)
        for client in (self._judge, self._embedder):
            if client is not None:
                client.forget()  # requests queued for the board that is going: never sent
        if isinstance(old, LLMMatcher):  # requests the last Matchmaker AI may still have going out (_judge_sent)
            self._wire_before = getattr(self, "_wire_before", set()) | {
                json.dumps(r, ensure_ascii=False, sort_keys=True) for r in old.payloads}
            if len(self._wire_before) > 10_000:
                self._wire_before = set()
            self._embed_wire_before = getattr(self, "_embed_wire_before", set()) | {
                json.dumps(r, ensure_ascii=False, sort_keys=True)
                for r in [*old.embed_payloads, *(x["request"] for x in getattr(self, "_embed_backlog", ()))]}
            if len(self._embed_wire_before) > 10_000:
                self._embed_wire_before = set()
        self.matcher, self.matchmaker_status = self._make_matchmaker()
        model = getattr(self._judge, "judge", None)
        self._wire_from = model.sent_dropped + len(model.sent) if isinstance(model, OpenAIJudge) else 0
        embed = getattr(self._embedder, "judge", None)
        self._embed_wire_from = embed.sent_dropped + len(embed.sent) if isinstance(embed, OpenAIEmbedder) else 0
        # The embedding requests this Matchmaker kept, as the audit reads them however many it lets go (_embed_take).
        self._embed_taken, self._embed_backlog, self._embed_audited, self._embed_lost = 0, [], set(), 0
        self._embed_read = set()  # digests of every whole kept request (labels and board change too) an audit had
        self._embed_of = self.matcher
        # Without kept accounts: phones A and B, plus a phone for each synthetic person taken over. With them
        # (attach_store): only the accounts signed in since, each seated on a random slot of its own (seat), and the
        # people taken over.
        self.slots = {} if self.store is not None else {s: _Slot(s) for s in SLOTS}
        self.seats = {}  # account id -> slot (kept accounts only; the account id never leaves here and the store)
        self.account_of = {}  # slot -> account id
        self.take_overs = {}  # slot of a simulated person taken over -> the hash of its browser's take-over token
        self.gone = set()  # listing ids of accounts deleted since: their matches show it, and nothing more reaches them
        self.handed_back = {}  # slot -> _Slot: taken over, then handed back (simulated again until taken over again)
        self.intros = {}  # intro_id -> Introduction
        self.declined = set()  # (listing_id, about): said no to "Would that work for you?" about that listing
        # listing id -> the questions its agent held Start matching with when they were last put before the person: the
        # main chat passing its reply on (_main_said), or their screen being handed it as the listing open there
        # (shown_on_screen). The only ones a go-ahead in the main chat may skip (_main_start_matching).
        self._asks_seen = {}
        self.intro_reasons = {}  # intro_id -> the reason fields it was made with
        # intro_id -> the Matchmaker AI's fit for the pair, read from shown fields alone (Proposal.shown_score; the rules' own score without one), only to
        # list a person's matches best first (preferences.sort_intros); never sent to a phone.
        self.intro_fit = {}
        self.threads = {}  # intro_id -> [{"from": listing_id, "text"}]: messages between two connected people
        self.persona_typing = set()  # intro_ids where a simulated person is writing a reply
        self.persona_replies = {}  # intro_id -> how many times the simulated person has replied
        self.introduced_pairs = set()
        self.decisions = {}  # (intro_id, listing_id) -> bool
        self.yes_at = {}  # intro_id -> {listing_id: the board change their yes was recorded at} (leaks A15)
        self.close_passed = {}  # intro_id -> board change a close match reached its other person at (after the yes)
        self.close_passed_after = {}  # intro_id -> how many questions had gone out then (leaks R5: the order in a change)
        self.connections = set()
        self.last_proposals = []
        self.last_proposals_at = 0  # the board change the last proposals were made on
        self.last_run = None  # demo time the Matchmaker last ran (it runs on its own when something changes)
        # Why the last attempt at a run stopped before it began (match_begin), in fixed words (MATCH_STOPPED), and when
        # (the session's clock); None once a run begins. Staff's admin panel shows it (admin_state's "matching").
        self.match_stopped, self.match_stopped_at = None, None
        self.changes = 0  # goes up with every action anyone takes (the server counts them)
        # Held back by the Warden: not sent again until something changes, so a stuck pair doesn't
        # add receipts every few seconds. pair -> (versions, failed checks, when)
        self.held_back = {}
        self.held_questions = {}  # (listing, question, about) -> listing version it was held back at
        # The board each introduction and question was made from (the session's own record, made_at), for the audit
        # (leaks A34): intro id -> {"made_at", "sent": the change it first went out at}; [{"n": its place in
        # outputs["followups"], "made_at", "listings"}].
        self.intro_made, self.followup_made = {}, []
        self.at_limit = {}  # listing -> when a pair with it hit the daily introduction limit
        self.more_asked = {}  # listing -> when its person asked for more matches (more_matches), for the audit (R3)
        # The doors accounts are opened through and the simulated ID check (doors.py), with a key of their own that
        # nothing else holds: what they keep (spent compute puzzles, the hashes of numbers and documents) goes with
        # the accounts on a reset.
        if self.store is None:
            self.doors = Doors(secrets.token_bytes(32), self.plan_numbers)

    def _event(self, kind: str, title: str, text: str = "", payload=None, receipts=None, slots=(), pairs=None,
               presenter_only: bool = False):
        """A line in the presenter's log. slots: every phone it concerns (with kept accounts, a browser's view shows it
        only if it may see them all: presenter_view). pairs: for a payload listing pairs, the phones of each pair, so a
        browser's view shows only the pairs it may see in full. presenter_only: never in a browser's view at all (an
        introduction the Warden held back: TRUST.md #172)."""
        event = {"n": len(self.events), "kind": kind, "title": title, "text": text, "payload": payload,
                 "receipts": receipts or [], "slots": list(slots), "time": self.clock.now()}
        if presenter_only:
            event["presenter_only"] = True
        if pairs is not None:
            event["pairs"] = [list(p) for p in pairs]
        self.events.append(event)

    def _receipts_since(self, start: int, slot=None) -> list:
        new = [r.to_dict() for r in self.warden.receipts[start:]]
        st = (self.slots.get(slot) or self.handed_back.get(slot)) if slot else None
        if st is not None:
            st.receipts += self._for_phone(new)
        return new

    @staticmethod
    def _for_phone(receipts: list, refused: bool = False) -> list:
        """The receipts a phone may be given of what the Warden just did. None of them of an introduction it refused
        (refused), whatever it refused it for: an introduction is only proposed once every rule matching applies has
        passed, a stated dating age range among them (TRUST.md #172), so even the receipts of one held back (at a daily
        limit, say) would tell that a pair reached the Warden, and with it that someone's age fits. And none when it
        refused something for verified people only (verified_only_met), since even its refusal would tell someone who
        isn't verified that a listing for verified people only was paired with theirs, which they must never learn
        exists. The public log and the presenter keep them, with no content, as for the other side of a close match."""
        if refused:
            return []
        if any(r.get("check") in ("verified_only_met", "holders_only_met", "dating_ages_met")
               and r.get("result") == "fail" for r in receipts):
            return []  # and the same for holders only: a non-holder never learns a holders-only listing exists
        return receipts

    def _slot(self, slot: str) -> _Slot:
        if not isinstance(slot, str) or slot not in self.slots:
            raise DemoError("unknown phone")
        return self.slots[slot]

    def _signed_up(self, slot: str) -> _Slot:
        """The phone's account: every action of a person's needs one (verified or not)."""
        st = self._slot(slot)
        if not st.person:
            raise DemoError("Sign up first.")
        return st

    # -- plans: each account's daily allowance for its agents (plans.py, usage.py) ----------------------------------

    def _real_now(self) -> str:
        """Now in real time (self.wall), never the demo's clock that matching moves on: what plans and doors read."""
        return self.wall.now()

    def _used_today(self, st: _Slot) -> int:
        """Tokens their agents have used today (a real day, _real_now: no run of the Matchmaker brings tomorrow
        sooner): a new day starts again from nothing."""
        day = self._real_now()[:10]
        if st.usage_day != day:
            st.usage_day, st.used = day, 0
        return st.used

    def _paused(self, st: _Slot) -> bool:
        """Their agents have used today's allowance for their plan: no agent turn starts until the next day. Matching,
        answering matches, messages and settings never stop."""
        return self._used_today(st) >= plans.daily_tokens(self.plan_numbers, st.plan, st.own_tokens)

    def _hold_if_paused(self, st: _Slot) -> None:
        """Before an agent turn the person asks for: refused in the plan's fixed words while they're paused (an own
        allowance of 0 in its own words: plans.notice)."""
        if self._paused(st):
            raise DemoError(plans.notice(st.plan, "paused", st.own_tokens))

    def _charge(self, st: _Slot, tokens: int, chat: list) -> None:
        """A turn's tokens onto their count (call with the lock held), and at most once a day each, in fixed words in
        the chat the turn ran in: the notice that their agents will stop soon (plans.warn_at), and that they've
        stopped until tomorrow (plans.daily_tokens). On Free both offer Monthly."""
        before = self._used_today(st)
        st.used = before + max(0, int(tokens))
        day, cap = st.usage_day, plans.daily_tokens(self.plan_numbers, st.plan, st.own_tokens)
        warn = plans.warn_at(self.plan_numbers, st.plan, st.own_tokens)
        for kind, reached in (("paused", st.used >= cap), ("warn", st.used >= warn)):
            if not reached or (day, st.plan, kind) in st.noticed:
                continue
            st.noticed |= {(day, st.plan, kind), (day, st.plan, "warn")}  # a pause says all the notice would
            chat.append(self._plan_notice(st, kind))
            break

    def _tell_if_paused(self, st: _Slot) -> None:
        """An account paused with no turn of its agents (back to Free past Free's allowance, or the admin panel lowering
        an allowance below today's use) is told so once that day, in the plan's fixed words, in its main agent's chat:
        the same notice, and the same once a day, as a turn reaching the allowance (_charge)."""
        if st.person is None or not self._paused(st):
            return
        day = st.usage_day
        if (day, st.plan, "paused") in st.noticed:
            return
        st.noticed |= {(day, st.plan, "paused"), (day, st.plan, "warn")}
        st.main_chat.append(self._plan_notice(st, "paused"))

    @staticmethod
    def _plan_notice(st: _Slot, kind: str) -> dict:
        """A plan notice's chat entry, in fixed words (plans.notice): on Free it offers Monthly, except when Belong
        holds the account's agents at an own allowance of 0 ("held"), which no plan's words would say truly."""
        held = kind == "paused" and plans.held(st.plan, st.own_tokens)
        return {"from": "agent", "text": plans.notice(st.plan, kind, st.own_tokens),
                "plan_notice": "held" if held else kind,
                **({"subscribe": True} if st.plan == "free" and not held else {})}

    def _check_covered(self, slot: str, st: _Slot) -> bool:
        """Would Get verified charge nothing more? Monthly includes the ID check; with Stripe on, a live Monthly or a
        paid fee not yet used covers it too (payments.Payments.cover_of)."""
        if st.person is None:
            return False
        if st.plan == "monthly":
            return True
        account_id = self.account_of.get(slot)
        return self.payments is not None and account_id is not None and \
            self.payments.cover_of(account_id) is not None

    def _usage_state(self, st: _Slot) -> dict:
        """Their own plan's numbers for their phone: what their agents used today, the allowance, and whether they're
        paused; own_limit: the allowance is their own, set for their account by Belong (Free only). Never anyone
        else's."""
        cap = plans.daily_tokens(self.plan_numbers, st.plan, st.own_tokens)
        used = self._used_today(st)
        return {"used": used, "allowance": cap, "warn_at": plans.warn_at(self.plan_numbers, st.plan, st.own_tokens),
                "paused": used >= cap, "day": st.usage_day,
                "own_limit": st.plan != "monthly" and plans.own_applies(st.own_tokens)}

    def subscribe(self, slot: str) -> None:
        """Monthly (simulated payment: nothing is charged), with the ID check included: an account not verified yet
        is verified with no fee (get_verified, "monthly"). The higher daily cap applies at once, today's count kept."""
        st = self._signed_up(slot)
        if st.taken_over:
            raise DemoError("A simulated person's plan can't change.")
        self._pay_elsewhere(PAY_ON_PHONE)
        if st.plan == "monthly":
            raise DemoError("You're already on Monthly.")
        st.plan = "monthly"
        self._event("in", f"{st.name} subscribed to Monthly",
                    f"${self.plan_numbers['monthly_price_usd']} a month (simulated: nothing is charged).", slots=[slot])
        if not st.person.verified and self.verify_on:
            self.get_verified(slot, via="monthly")

    def end_plan(self, slot: str) -> None:
        """Back to Free: Free's allowance applies at once, today's count kept. A verified account stays verified."""
        st = self._signed_up(slot)
        if st.plan != "monthly":
            raise DemoError("You're on Free already.")
        st.plan = "free"
        self._event("in", f"{st.name} went back to Free", "Their account stays as it is, verified or not.",
                    slots=[slot])
        self._tell_if_paused(st)

    def account_rows(self) -> dict:
        """Every account this session holds, for the admin panel's counts (call with the lock held): {key: (door, plan,
        verified)}. The simulated people are accounts on Free, keyed by who they are, so the same simulated person in
        another session (the connector's shares them) or answered from a phone here is one account; the phones' own
        accounts are keyed by this session too, since another session's phone A is someone else."""
        rows = {("simulated", p.person.id): (p.person.door, "free", bool(p.person.verified))
                for p in self.personas.values()}
        for st in self.slots.values():
            if st.person is not None:
                key = ("simulated", st.person.id) if ("simulated", st.person.id) in rows else (id(self), st.person.id)
                rows[key] = (st.person.door, st.plan, bool(st.person.verified))
        return rows

    @staticmethod
    def count_accounts(*row_sets) -> dict:
        """Counts of accounts by door, by plan and verified or not, over the account_rows of one session or several
        (the demo's and the connector's), each account once. Counts only, never a name, an id or a person."""
        rows = {}
        for r in row_sets:
            rows.update(r)
        doors, by_plan, verified = {d: 0 for d in (*DOORS, ID_CHECK)}, {p: 0 for p in plans.PLANS}, {True: 0, False: 0}
        for door, plan, is_verified in rows.values():
            if door in doors:
                doors[door] += 1
            by_plan[plan] = by_plan.get(plan, 0) + 1
            verified[is_verified] += 1
        return {"accounts": len(rows), "by_door": doors, "by_plan": by_plan, "verified": verified[True],
                "not_verified": verified[False]}

    def admin_state(self, counts: dict = None) -> dict:
        """The admin panel (presenter only): every number in plans.NUMBERS with its range, and counts of accounts by
        door, by plan and verified or not (count_accounts: this session's, or the counts given, which the server makes),
        and what runs the matching in fixed words (_matchmaker_label: the Matchmaker AI's models, or that matching is
        off) with how it is doing (admin_matching). Counts only, never a name, an id or a person."""
        return {"numbers": dict(self.plan_numbers), "matchmaker": self._matchmaker_label(),
                "matching": self.admin_matching(),
                "ranges": {k: {"default": d, "min": lo, "max": hi} for k, (d, lo, hi) in plans.NUMBERS.items()},
                "counts": counts if counts is not None else self.count_accounts(self.account_rows())}

    def admin_matching(self) -> dict:
        """How matching is doing, for staff's admin panel (admin_state), from matchmaker_state rebuilt key by key so
        nothing else can come along: whether the Matchmaker AI is on; when the last run began; whether matching is
        stopped and why, in fixed words (MATCH_STOPPED); the last run's counts and how each pair was decided, by fixed
        word; requests out and requests the Warden's check refused; and for the judge and the embedder their model,
        token counts, whether resting after an error, and the last error in the client's fixed words with its HTTP
        status. Only counts, model names, fixed words and times: never a name, an id, a listing's text or a request."""
        state = self.matchmaker_state()
        out = {"ai": bool(state["ai"]), "last_run_at": _admin_time(self.last_run),
               "stopped": None, "stopped_at": None,
               "last_run": {**_admin_counts(state["last_run"]),
                            **({"dropped": _admin_counts(state["last_run"]["dropped"])}
                               if isinstance(state["last_run"].get("dropped"), dict) else {})},
               "decided": _admin_counts(state["decided"]),
               "requests_out": _admin_int(state.get("requests_out")), "refused": _admin_int(state.get("refused"))}
        if "model" in state:
            out["judge"] = _admin_model(state)
        if isinstance(state.get("embedder"), dict):
            e = state["embedder"]
            out["embedder"] = {"requests_out": _admin_int(e.get("requests_out")), "refused": _admin_int(e.get("refused")),
                               **(_admin_model(e) if "model" in e else {})}
        if self.match_stopped in MATCH_STOPPED:
            out["stopped"], out["stopped_at"] = self.match_stopped, _admin_time(self.match_stopped_at)
        elif not out["ai"]:
            out["stopped"] = "matching off"
        elif out.get("judge", {}).get("resting"):
            out["stopped"] = "judge resting"
        elif out.get("embedder", {}).get("resting"):
            out["stopped"] = "embedder resting"
        return out

    def set_plan_numbers(self, changes) -> list:
        """The admin panel's change to the numbers (plans.validated: all of them checked, or none changed). Each
        number that changes is a receipt in the hash-chained log (Warden.record_setting); what each one was and is
        goes only to the presenter's log. Returns the names changed. The doors read the same numbers."""
        try:
            new = plans.validated(changes, self.plan_numbers)
        except plans.PlanError as e:
            raise DemoError(str(e))
        changed = [k for k in plans.NUMBERS if new[k] != self.plan_numbers[k]]
        start = len(self.warden.receipts)
        for k in changed:
            self.warden.record_setting(k, self.plan_numbers[k], new[k])
        self.plan_numbers_seen.append(dict(self.plan_numbers))  # what Checkouts made before the change asked (A21)
        self.plan_numbers.update(new)  # the same dict the doors hold
        for st in self.slots.values():
            self._tell_if_paused(st)  # a lower allowance applies at once, and says so
        if "public_badge_interest" in changed:
            # Waiting proposals that now have enough people go to review, and unreviewed ones that no longer do wait
            # again; made badges stay made (badges.BadgeBook.public_reevaluate).
            self.badges.public_reevaluate(new["public_badge_interest"])
            self._reviews_soon()
        if changed:
            self._event("in", "Admin changed plan numbers",
                        "; ".join(f"{k}: {self.plan_numbers[k]:,}" for k in changed),
                        receipts=self._receipts_since(start))
        return changed

    def _owner_of(self, listing_id: str):
        """(slot, listing) for a demo listing id, or (None, None) for a synthetic person."""
        for s, st in self.slots.items():
            for l in st.listings:
                if l.id == listing_id:
                    return s, l
        return None, None

    def _slot_of(self, listing_id: str):
        return self._owner_of(listing_id)[0]

    def _name(self, listing_id: str) -> str:
        if listing_id in self.board:
            f = self.board.listing(listing_id).get("first_name")
            if f:
                return f.value
        return listing_id

    @classmethod
    def _live_title(cls, listing) -> str:
        """The title of what is actually live (what matching reads), not of a draft."""
        return cls._title(cls._live_draft(listing), listing)

    @classmethod
    def _live_own_title(cls, listing) -> bool:
        """_own_title for what is actually live."""
        return cls._own_title(cls._live_draft(listing), listing)

    @staticmethod
    def _live_draft(listing) -> dict:
        return {"kind": listing.get("kind").value if listing.get("kind") else None, "intent_text": listing.intent_text,
                "fields": [{"key": f.key, "value": value_to_json(f.value)} for f in listing.fields]}

    @staticmethod
    def _live_values(listing) -> dict:
        """What's live, detail by detail: its value and shown or hidden, and for an open detail how it compares
        (a new scale with the same value is a change too)."""
        return {"intent_text": [listing.intent_text, None],
                **{f.key: [value_to_json(f.value), f.visibility] + ([f.compare, list(f.steps), f.required]
                                                                    if is_detail_key(f.key) else []) for f in listing.fields}}

    @staticmethod
    def _draft_values(draft) -> dict:
        """The same for a draft, with an open detail's values and steps in the form they go live in."""
        out = {"intent_text": [(draft or {}).get("intent_text", ""), None]}
        for f in (draft or {}).get("fields", []):
            v = f.get("value")
            if not f.get("enabled", True) or v in (None, "", []):
                continue
            if is_detail_key(f["key"]):
                live = agent.detail_field(f)
                out[f["key"]] = [list(live.value), f.get("visibility"), live.compare, list(live.steps), live.required]
            else:
                out[f["key"]] = [list(v) if isinstance(v, (list, tuple)) else v, f.get("visibility")]
        return out

    @staticmethod
    def _sync_draft(mine, listing) -> None:
        """After a save, the draft is exactly what went live (including edits made by hand)."""
        mine.provisional = set()  # what went live is theirs now, guesses included
        if not mine.draft:  # a listing made without the agent: start its draft from what's live
            mine.draft = {"intent_text": "", "exactness": listing.exactness, "kind": None, "fields": [], "understood": "",
                          "notes": [], "missing": [], "complete": False, "by": "sync"}
        live = {f.key: f for f in listing.fields}
        confirmed = set(listing.confirmed_shown)  # sensitive details they chose to show, already confirmed
        options = agent.field_options()
        fields = []
        for f in mine.draft["fields"]:
            g = live.get(f["key"])
            if g is not None and g.about:  # an open detail: as it went live, how it compares included
                f = agent.detail_row(g.about, g.name, g.compare, g.steps, g.value, g.visibility, g.required)
            elif g is not None:
                f = {**f, "value": value_to_json(g.value), "visibility": g.visibility, "enabled": True,
                     **({"confirmed": True} if g.key in confirmed else {})}
            elif is_detail_key(f["key"]):
                continue  # an open detail that didn't go live isn't kept as an empty row
            elif f.get("value") not in (None, "", []):
                f = {**f, "value": None}
            fields.append(f)
        known = {f["key"] for f in fields}
        for key, g in live.items():
            if key in known:
                continue
            if g.about:
                fields.append(agent.detail_row(g.about, g.name, g.compare, g.steps, g.value, g.visibility, g.required))
                continue
            fields.append({"key": key, "label": agent.LABELS.get(key, key), "value": value_to_json(g.value),
                           "visibility": g.visibility, "sensitive": g.sensitive, "multi": FIELD_REGISTRY[key].multi,
                           "enabled": True, "locked": key == "age_band", "options": options.get(key, []),
                           **({"confirmed": True} if key in confirmed else {})})
        mine.draft = {**mine.draft, "intent_text": listing.intent_text, "exactness": listing.exactness, "fields": fields}
        # What they saved is their choice; a wish is always shown, so nobody chose anything about it.
        mine.choices.update({f.key: f.visibility for f in listing.fields if f.about not in agent.WISHES})
        if live.get("kind") is not None:
            mine.draft["kind"] = live["kind"].value  # the kind of match that went live (it may have been edited)

    def _unsaved(self, mine) -> bool:
        """A live listing whose draft has changes that aren't live yet."""
        if mine.id not in self.board or not mine.draft:
            return False
        return self._draft_values(mine.draft) != self._live_values(self.board.listing(mine.id))

    @staticmethod
    def _what_changed(old, new) -> list:
        """Plain words for what an update changed, for the agent to tell the person."""
        words = {"seeking": "who you're looking for", "offering": "what you offer", "headline": "your headline",
                 "topics": "related topics", "intent_text": "your description", "city": "your city",
                 "country": "your country", "first_name": "your name"}
        before, after = (DemoSession._live_values(x) for x in (old, new))
        without_vis = lambda v: v[:1] + v[2:]  # [value, visibility, (how an open detail compares)]
        out = []
        for key in dict.fromkeys(list(after) + list(before)):
            if before.get(key) == after.get(key):
                continue
            label = words.get(key) or agent.label_for(key).lower()
            if key in before and key in after and without_vis(before[key]) == without_vis(after[key]):
                out.append(f"{label} is now {after[key][1]}")  # only shown or hidden changed
            elif key not in after:
                out.append(f"removed {label}")
            else:
                out.append(label)
        return out

    @staticmethod
    def _title(draft, board_listing=None) -> str:
        """A short name for a listing, by one rule whatever it is about: its headline (the person's or their agent's
        own words), else what it's looking for, else its kind or description. No word decides it."""
        fields = {f["key"]: f["value"] for f in (draft or {}).get("fields", []) if f.get("value")}
        if fields.get("headline"):
            return str(fields["headline"])[:60]  # the person's own words
        seeking = fields.get("seeking")
        if seeking:
            return str(seeking)[:60]
        kind = (draft or {}).get("kind") or ""
        if kind in KIND_TITLES:
            return KIND_TITLES[kind]
        text = (draft or {}).get("intent_text") or (board_listing.intent_text if board_listing else "")
        return (text[:57] + "…") if len(text) > 60 else (text or "New listing")

    @staticmethod
    def _own_title(draft, board_listing=None) -> bool:
        """Whether _title names the listing by its own words (a headline, what it's looking for, its description),
        not by a stand-in every such listing shares ("New listing", its kind's name). The same order _title reads."""
        fields = {f["key"]: f["value"] for f in (draft or {}).get("fields", []) if f.get("value")}
        if fields.get("headline") or fields.get("seeking"):
            return True
        if ((draft or {}).get("kind") or "") in KIND_TITLES:
            return False
        return bool((draft or {}).get("intent_text") or (board_listing.intent_text if board_listing else ""))

    # -- 1. accounts: the doors in, and the ID check (simulated) ------------------------------------------

    @staticmethod
    def _name_holds(name: str) -> None:
        """A first name is shown beside the badge on every listing, so the Warden refuses one that would pass for it
        (schema.vouching_problems, "Verified", say): refused here first, in the Warden's words, so nobody opens an
        account or changes their name to one that no listing of theirs could carry. Checked only for a new or changed
        name (sign-up, a rename): plain words (schema.text_problems), and no word that isn't allowed (banned.problems;
        the refusal never repeats the name)."""
        if banned.problems(name, "first_name"):
            raise DemoError("Please use another first name: that name isn't allowed.")
        if text_problems(name, 30):
            raise DemoError("Please use another first name: plain words only, with no symbols like < > { } or links.")
        problems = vouching_problems(name)
        if problems:
            raise DemoError(f"Please use another first name: {problems[0]}.")

    def _username_ok(self, username, account_id: str = None):
        """The username typed at sign-up (or a change), checked before anything is used up: its shape, and then the
        same sentence for an id shape, a reserved name, a word that isn't allowed, or one in use or held back (with
        kept accounts). None when none was given (the phone asks for one later). Store-less sessions check it and keep
        it nowhere."""
        if username is None:
            return None
        problems = usernames.problems(username)
        if problems:
            raise DemoError(problems[0])
        if self.store is not None and not self.store.username_free(usernames.key(username), self._real_now(),
                                                                    account_id):
            raise DemoError(usernames.NOT_AVAILABLE)
        return username

    def _stated(self, name, birthday, gender, current: str = None) -> tuple:
        """(first name, age band, gender, birthday) from what sign-up asks, or DemoError: a first name, a birthday
        (YYYY-MM-DD, as a date input sends it) of someone 18 to 99 on today's real date (schema.birthday_problem), and
        one of schema.GENDERS (the form's Male, Female or Other). The age band is worked out from the birthday for the
        year in force (_age_facts, schema.age_facts: never None, so a demo clock behind the real date still gives one). current: the account's first name when signing in again, which isn't judged again
        unchanged (_name_holds checks a new or changed name only)."""
        name = (name or "").strip()[:30] if isinstance(name, str) or name is None else ""
        birthday = birthday.strip()[:10] if isinstance(birthday, str) else None
        today = self._real_now()[:10]
        if not birthday:
            raise DemoError("Please enter your birthday.")
        if not name:
            raise DemoError("Please enter your first name.")
        if name != current:
            DemoSession._name_holds(name)
        problem = birthday_problem(birthday, today)
        if problem:
            raise DemoError(problem)
        if gender not in GENDERS:
            raise DemoError("Please choose your gender.")
        return name, self._age_facts(birthday, None)[0], gender, birthday

    def _open_account(self, slot: str, st: _Slot, person: Person, name: str, title: str, how: str,
                      door_key=None, id_key=None, bind=None, username=None, birth_date=None) -> None:
        """Make the phone's account with these facts, log what Belong received, and greet them. With kept accounts
        (attach_store), the account is created in the store first: refused there (a number, client user or document
        already held), nothing is opened. bind: holds the door's and document's keys once it is made. birth_date: their
        birthday, kept on the account alone (the log and everything else get only the age band)."""
        st.birth_date = birth_date
        if self.store is not None and not st.taken_over:
            facts = self._facts(st, person, name, door_key, id_key)
            try:
                account_id = self.store.create(facts, self._real_now(), username)
            except UsernameTaken:
                raise DemoError(usernames.TAKEN_JUST_NOW)
            except StoreError:
                st.birth_date = None
                raise DemoError("That can't open an account. Try another way to sign up.")
            self.seats[account_id], self.account_of[slot] = slot, account_id
            # Its board id from now on, the same on every seat (board_person_id). Nothing is held under the seat's own
            # id yet: the checks above only read it, and bind (below) holds the door's and document's keys under this.
            st.person_id = self.board_person_id(account_id)
            person = replace(person, id=st.person_id)
        if bind is not None:
            bind()
        st.door_key, st.id_key = door_key, id_key
        st.person = self._aged(person, birth_date)
        self._log_birthday(person.id, birth_date)
        st.name = name
        self.warden.account_first_name(person.id, name)  # accepted just now (_name_holds)
        self._event("in", title, how,
                    payload={"verified": person.verified, "age_band": person.age_band, "gender": person.gender},
                    slots=[slot])
        # Their first sign-in (a later one returns before this): the phone opens their main agent on its greeting,
        # which asks about them for Your info (main_message reads their answer as that).
        st.main_chat = [{"from": "agent", "text": main_agent.greeting(name), "greeting": True}]
        st.greeted = True
        if slot in self.account_of:
            st.persisted = self.account_facts(st)

    def verify(self, slot: str, name: str, birthday, gender=None, username=None) -> None:
        """The demo's sign-up form (SPEC §2): the account opened straight through the simulated ID check (schema.ID_CHECK),
        so it is verified at once. Belong receives three facts: that they're verified, their birthday (kept on the account
        alone: only the age band worked out from it is ever used) and their gender (one of schema.GENDERS: the form's
        Male, Female or Other). Their first name is what they type. The age band and
        gender are account facts from then on: no agent asks for them, and no listing can say otherwise
        (Warden.kyc_problems). The doors (sign_up) open an unverified account instead, and get_verified
        makes one verified later. username: the account's own (usernames.py), checked before anything is used; kept only
        with kept accounts, and only for the person's own phone."""
        st = self._slot(slot)
        if st.taken_over:
            raise DemoError("This person already has an account.")  # their age band is on their live listing
        name, band, gender, born = self._stated(name, birthday, gender, st.name if st.person is not None else None)
        if st.person is not None:
            # Signing in again: the account's facts are its own from the first time on, held to every live listing, so
            # a sign-in that gives another birthday (or, for an account kept before birthdays, another age band) or
            # gender changes nothing and is refused. A first name typed differently goes through update_profile, which
            # the Warden re-checks on live listings.
            # An unverified account kept from before birthdays takes the birthday it signs in with, if it fits the age
            # it gave (set_birthday).
            if st.birth_date is None and not st.person.verified and gender == st.person.gender:
                self.set_birthday(slot, born)
            elif (born if st.birth_date else band, gender) != (st.birth_date or st.person.age_band, st.person.gender):
                raise DemoError("Your birthday and gender come from your account when you signed up, and can't "
                                "change.")
            if name != st.name:
                self.update_profile(slot, name)
            return
        self._verify_needed()
        self._pay_elsewhere(PAY_FORM_SIGNUP)
        username = self._username_ok(username)
        # A document of their own, nobody else's (the form reads none): one verified account per document still holds.
        key = self.doors.id_check.check(secrets.token_hex(16), st.person_id)

        def bind():
            self.doors.id_check.bind(key, st.person_id)
            self.doors.opened[ID_CHECK] = self.doors.opened.get(ID_CHECK, 0) + 1
        self._open_account(slot, st, Person(id=st.person_id, verified=True, age_band=band, created_at=self.clock.now(),
                                            gender=gender, door=ID_CHECK),
                           name, f"Identity check for {self._phone(slot)}",
                           f"Paid ${self.plan_numbers['verification_fee_usd']} (simulated). The KYC provider saw the ID "
                           "document. Belong received only these three facts:", id_key=key, bind=bind,
                           username=username, birth_date=born)

    @property
    def sign_up_doors(self) -> tuple:
        """The doors a new account may open through now: the text message code while text messages are on
        (schema.SIGN_UP_DOORS), else a solved compute puzzle (schema.SIGN_UP_DOORS_WITHOUT_TEXTS)."""
        return SIGN_UP_DOORS if self.verify_on else SIGN_UP_DOORS_WITHOUT_TEXTS

    def _verify_needed(self) -> None:
        """Refuse what needs text messages or the ID check while they are off (switches.py), as an unknown action."""
        if not self.verify_on:
            raise DemoError(VERIFY_OFF)

    def signup_puzzle(self, slot=None) -> dict:
        """A compute puzzle for a new account while text messages are off (doors.ProofOfWork: signed, nothing kept until
        it's used): {challenge, bits}. The page solves it and sends it with sign_up's "proof_of_work"; each opens one
        account at most. Refused while text messages are on (the text message is the door then)."""
        if self.verify_on:
            raise DemoError(VERIFY_OFF)
        if slot is not None:
            st = self._slot(slot)
            if st.person is not None or st.taken_over:
                raise DemoError("This phone already has an account.")
        return self.doors.pow.challenge(self._real_now())

    def sms_start(self, slot: str, number, asker: str = None) -> dict:
        """Send a sign-up code to a phone number (simulated: no text message is sent, so the demo shows the code with a
        note saying so). asker: who the code is for (this phone, or an AI's sign-in page). Refused while text
        messages are off: no code is made, nothing is sent."""
        self._verify_needed()
        st = self._slot(slot) if asker is None else None
        if st is not None and (st.person is not None or st.taken_over):
            raise DemoError("This phone already has an account.")
        try:
            code = self.doors.sms.start(number, asker or slot, self._real_now())
        except DoorError as e:
            raise DemoError(str(e))
        return {"code": code, "note": SMS_NOTE}

    def sign_up(self, slot: str, door: str, name, birthday, gender, proof=None, asker: str = None,
                username=None, front: str = None) -> None:
        """Open an unverified account through the door new accounts open through (SPEC §2, doors.py;
        schema.SIGN_UP_DOORS): "sms" (proof: number, code, from sms_start), checked once; any other door, the ways
        accounts were opened before included, is refused. They state their first name, birthday and gender: account facts
        from then on exactly as the ID check's are (never asked again, held to every listing by Warden.kyc_problems),
        only stated, not checked; the ID check can replace them later (get_verified). The door is kept on the account and
        never shown to anyone; what proves it (a number) only as a keyed hash. asker: an AI's sign-in page, whose code it
        is (sms_start). front: where the account is opened ("app", or "ai":
        an AI's sign-in page, whose new accounts have caps of their own; None keeps the slot's own)."""
        st = self._slot(slot)
        if st.taken_over or st.person is not None:
            raise DemoError("This phone already has an account.")
        if door not in self.sign_up_doors:
            raise DemoError("Choose a way to sign up.")
        if front is not None and front not in accounts.FRONTS:
            raise DemoError("Choose a way to sign up.")
        name, band, gender, born = self._stated(name, birthday, gender)  # before the door's proof is used up
        username = self._username_ok(username)  # so is the username
        try:
            key = self.doors.check(door, proof, asker or slot, self._real_now(), self.sign_up_doors)
        except DoorError as e:
            raise DemoError(str(e))
        if front is not None:
            st.front = front
        self._open_account(slot, st, Person(id=st.person_id, verified=False, age_band=band, created_at=self.clock.now(),
                                            gender=gender, door=door),
                           name, f"Account opened on {self._phone(slot)}",
                           "Through one of Belong's doors, not verified. Belong keeps the three facts as they stated "
                           "them, unchecked:" if self.verify_on else
                           "Through the compute puzzle. Belong keeps the facts as they stated them:", door_key=key,
                           bind=lambda: self.doors.bind(door, key, st.person_id), username=username, birth_date=born)

    # The ways a phone (or a connected AI) may ask for verification: the paid ID check, or the one included with
    # Monthly. Belong staff's verification by hand is no phone's to ask for (staff_verify: no phone action names it).
    VERIFY_VIA = ("payment", "monthly")

    def get_verified(self, slot: str, via: str = "payment", document=None, birthday=None, gender=None) -> None:
        """The ID check for an unverified account (SPEC §2, simulated: no payment is taken and no document read): paid
        for (plans "verification_fee_usd") or included with Monthly (via "monthly"); any other via is refused. One
        verified account per identity document (document: what the simulated check reads; a document of their own when
        None). The check's birthday and gender (birthday, gender: what the document says; theirs as stated when None)
        replace the stated ones, and every live listing is re-checked by the Warden with them (_become_verified).
        Verification is never taken away by a plan ending; only Belong staff can remove it, by hand
        (remove_verification)."""
        st = self._signed_up(slot)
        self._verify_needed()
        if not st.taken_over:
            self._pay_elsewhere(PAY_ON_PHONE)
        if via not in self.VERIFY_VIA:
            raise DemoError("That isn't a way to get verified.")
        if st.person.verified:
            raise DemoError("Your account is already verified.")
        if via == "monthly" and st.plan != "monthly":
            raise DemoError("The ID check is included with Monthly; otherwise it's paid for.")
        born = st.birth_date if birthday is None else self._stated(st.name, birthday, GENDERS[0], st.name)[3]
        band = st.person.age_band if birthday is None else self._band_now(born, st.person.age_band)
        gender = st.person.gender if gender is None else gender
        if gender not in GENDERS:
            raise DemoError("Please choose your gender.")
        try:
            key = self.doors.id_check.check(secrets.token_hex(16) if document is None else document, st.person_id)
        except DoorError as e:
            raise DemoError(str(e))
        account_id = self.account_of.get(slot)
        if self.store is not None and account_id is not None and \
                not self.store.document_free(key, account_id, self._real_now()):
            raise DemoError("That identity document already verified another account.")
        self.doors.id_check.bind(key, st.person_id)
        st.id_key = key
        fee = self.plan_numbers["verification_fee_usd"]
        self._become_verified(slot, st, band, gender, "id_check", f"{st.name} verified their account",
                              ("Included with Monthly." if via == "monthly" else f"Paid ${fee} (simulated).")
                              + " The KYC provider saw the ID document. Belong received only these three facts:",
                              birth_date=born)

    def _become_verified(self, slot: str, st: _Slot, band: str, gender: str, by: str, title: str, how: str,
                         birth_date=None) -> None:
        """Every step that follows verification, the same whoever verified the account (the ID check, or Belong staff by
        hand): the person verified with these facts, every draft brought in line, and every live listing re-checked by
        the Warden (Warden.recheck_account: receipted, never held back by the daily update limit), its introductions
        reissued (a reissue that no longer fits is reduced). A listing the Warden refuses with the new facts comes off
        the board, its draft kept on a new listing. by: "id_check" or "staff", kept on the account alone (matches see
        the same "Verified" either way). birth_date: the check's birthday (kept on the account alone), or None to keep
        theirs."""
        before = st.person
        self._drop_country_requests(self._badge_account(slot, st))  # a country it gave is theirs no longer as it was
        self._drop_name_requests(self._badge_account(slot, st))  # and so does the name on it
        # a check applied on a later day: its birthday's band (and the age they turn this year) for the year in force
        band, years = self._age_facts(birth_date or st.birth_date, band)
        st.person = replace(before, verified=True, age_band=band, gender=gender, age_years=years)
        st.verified_by = by
        if birth_date is not None:
            st.birth_date = birth_date
            self._log_birthday(st.person.id, birth_date)
        # one receipt, the same for both ways (how only inside its commitment), so the public log can't tell them apart
        account_id = self.account_of.get(slot)
        self.warden.record_verified(self._staff_ref(account_id) if account_id else None, by)
        st.receipts += [self.warden.receipts[-1].to_dict()]
        self._event("in", title, how, payload={"verified": True, "age_band": band, "gender": gender}, slots=[slot])
        refused = self._facts_changed(slot, st, before, "re-checked with their verified facts")
        if refused:
            raise DemoError(f"Your account is verified, but {len(refused)} live listing(s) no longer passed the "
                            "Warden's checks with your verified facts and came off the board: "
                            + "; ".join(refused[0].problems) + ".")

    def _facts_changed(self, slot: str, st: _Slot, before: Person, words: str) -> list:
        """After an account fact changed (verification, an age band the new year moved on: refresh_age_bands, or a
        birthday added: set_birthday): every draft brought in line and every live listing re-checked by the Warden with the person as they are now
        (Warden.recheck_account: receipted, never held back by the daily update limit), its introductions reissued (a
        reissue that no longer fits is reduced). A listing the Warden refuses comes off the board, its draft kept on a
        new listing. words: what the log says was done. The Warden's results that refused, in order."""
        band, gender = st.person.age_band, st.person.gender
        if (band, gender) != (before.age_band, before.gender):
            for mine in st.listings:
                if mine.draft:
                    mine.draft = {**mine.draft, "fields": [{**f, "value": band} if f["key"] == "age_band" else f
                                                           for f in mine.draft["fields"]]}
                    mine.draft = self._account(st, mine, mine.draft)
        refused = []
        for mine in list(st.listings):
            if mine.id not in self.board:
                continue
            current = self.board.listing(mine.id)
            facts = {"age_band": band, "gender": gender}
            fields = tuple(replace(f, value=facts[f.key]) if f.key in facts else f for f in current.fields)
            start = len(self.warden.receipts)
            result = self.warden.recheck_account(st.person, replace(current, fields=fields, updated_at=self.clock.now(),
                                                                    version=current.version + 1), self.board)
            if result.accepted:
                self._refresh_intros(mine.id)
            else:
                refused.append(result)
                self.warden.withdraw(st.person, mine.id, self.board)
                self._relist(st, mine)
            self._event("in" if result.accepted else "blocked", f"{st.name}'s listing {words}",
                        "Re-checked by the Warden; the daily update limit doesn't apply." if result.accepted
                        else "; ".join(result.problems) + " It's off the board.",
                        receipts=self._receipts_since(start, slot), slots=[slot])
        return refused

    def _year_in_force(self) -> int:
        """The year every age band and age is worked out for: the year of the session's one clock (real time for real
        accounts, TRUST.md #131; the demo's own clock otherwise, never behind the real year: _catch_up_clock)."""
        return int(self.clock.now()[:4])

    def _catch_up_clock(self) -> None:
        """The demo's own clock starts on a fixed day of 2026 and moves on only with Matchmaker runs; once the real date
        is in a later year, it moves on to 1 January of that year, so the demo never works out ages and bands for a
        year the real date has left (a band one year too young). Never backward, and never for real accounts, whose
        clock is real time."""
        if self.real:
            return
        from datetime import datetime
        year = int(self._real_now()[:4])
        now = datetime.fromisoformat(self.clock.now().rstrip("Z"))
        if year > now.year:
            self.clock.advance(seconds=(datetime(year, 1, 1) - now).total_seconds())

    def _age_facts(self, birth_date, stored_band) -> tuple:
        """(age band, age_years) of an account for the year in force (self._ages_year, _year_in_force): from its birthday (schema.age_facts, which moves every band
        and every age on 1 January, never on a birthday), or the band it keeps and no age when it has none."""
        got = age_facts(birth_date, self._ages_year) if birth_date else None
        return got if got is not None else (stored_band, None)

    def _band_now(self, birth_date, stored):
        """An account's age band for the year in force (_age_facts), or the band it keeps when it has no birthday."""
        return self._age_facts(birth_date, stored)[0]

    def _aged(self, person: Person, birth_date) -> Person:
        """The person with the age band and the age they turn this year that their birthday gives (_age_facts)."""
        band, years = self._age_facts(birth_date, person.age_band)
        return replace(person, age_band=band, age_years=years)

    def _log_birthday(self, person_id: str, birthday) -> None:
        """A birthday took effect for this person (sign-up, the ID check's date, one added later, a test person): kept in
        memory for the audit (leaks A35), never on the board."""
        if birthday:
            self.birthday_log.append((self.board.changes, person_id, birthday))

    def _band_moved(self, slot: str, st: _Slot, band: str, age_years=None) -> None:
        """Their person takes this age band (and the age they turn this year) through the same Warden-checked path as
        any change of an account fact (_facts_changed); their main chat gets the Warden's word for a listing it
        refused."""
        before = st.person
        st.person = replace(before, age_band=band, age_years=age_years)
        refused = self._facts_changed(slot, st, before, "re-checked with their age band")
        if refused:
            st.main_chat.append({"from": "agent", "text": f"{len(refused)} live listing(s) no longer passed the "
                                 "Warden's checks with your new age band and came off the board: "
                                 + "; ".join(refused[0].problems) + "."})

    def set_birthday(self, slot: str, birthday) -> None:
        """An account kept from before birthdays adds its birthday, once (TRUST.md #137), held to sign-up's rule
        (schema.birthday_problem) and to the age it gave: its stored age band must be the band of an age it was between
        the day the account opened and today, so a birthday can't make up another age. From then on its band is worked
        out from it (and moved through _facts_changed if that gives another band today). Refused once it has a
        birthday, and for a verified account (its checked band wins). Lock held."""
        st = self._signed_up(slot)
        if st.taken_over:
            raise DemoError("This person already has an account.")
        if st.birth_date:
            raise DemoError("Your birthday comes from your account when you signed up, and can't change.")
        if st.person.verified:  # worded with no mention of the ID check, which may be switched off
            raise DemoError("Your age band comes from your account, and can't change.")
        born = birthday.strip()[:10] if isinstance(birthday, str) else None
        today = self._real_now()[:10]
        problem = birthday_problem(born, today)
        if problem:
            raise DemoError(problem)
        account_id = self.account_of.get(slot)
        row = self.store.get(account_id) if self.store is not None and account_id else None
        opened = calendar_date(row["created_on"]) if row and row.get("created_on") else None
        b, now = calendar_date(born), calendar_date(today)
        first = age_on(b, opened) if opened and opened <= now else age_on(b, now)
        fits = {AGE_BANDS[age_band_index(min(max(a, YOUNGEST), OLDEST))] for a in range(first, age_on(b, now) + 1)}
        fits.add(age_band_on(born, today))
        fits.add(self._band_now(born, st.person.age_band))
        if st.person.age_band not in fits:
            raise DemoError("That birthday doesn't fit the age you gave when you signed up.")
        st.birth_date = born
        self._log_birthday(st.person.id, born)
        band, years = self._age_facts(born, st.person.age_band)
        self._event("in", f"{st.name} added their birthday", "Kept on their account alone. Belong uses only the age "
                    "band worked out from it:", payload={"age_band": band}, slots=[slot])
        if (band, years) != (st.person.age_band, st.person.age_years):
            self._band_moved(slot, st, band, years)
        self.changes += 1

    def refresh_age_bands(self) -> int:
        """When the year in force moves on (_year_in_force: the year of the session's one clock, real time for real
        accounts, TRUST.md #131; the demo's clock otherwise, first caught up with the real year), everyone's age band and the age they turn this year move with it, worked out
        from their birthday (schema.age_facts: both move for everyone on 1 January, so the day says nothing about a
        birthday's month and day), in this order (TRUST.md #172):
          1. a seated account whose band moved: its person, drafts and live listings through the same Warden-checked
             path as any change of an account fact (_band_moved, _facts_changed);
          2. a simulated test person whose band moved: its listing's age band rewritten and re-checked by the Warden
             (recheck_account), withdrawn if refused;
          3. everyone else on the board whose age moved (only their age, or their band with no live listing): one batch
             through the Warden (ages_changed: one receipt, whatever changed), called on every move of the year.
        Every in-memory record later puts read from (a slot's person) takes the same values. An account with no
        birthday (kept before birthdays, or synthetic) keeps its band and has no age. How many accounts changed band.
        Lock held."""
        self._catch_up_clock()
        year = self._year_in_force()
        if year == self._ages_year:
            return 0
        self._ages_year = year
        self.ages_years.append((self.board.changes, year))
        changed, batch = 0, []
        for slot, st in list(self.slots.items()):
            if st.person is None or not st.birth_date:
                continue
            band, years = self._age_facts(st.birth_date, st.person.age_band)
            if (band, years) == (st.person.age_band, st.person.age_years):
                continue
            if band != st.person.age_band:
                self._band_moved(slot, st, band, years)
                changed += 1  # a kept account's new band is written by persist_accounts' next save
            else:
                st.person = replace(st.person, age_years=years)
            if self.board.has_person(st.person.id) and self.board.person_of(st.person.id) != st.person:
                batch.append(st.person)
        for pid in list(self.test_people):
            born = self._test_birthdays.get(pid)
            if not born or pid not in self.board:
                continue
            person = self.board.person(pid)
            band, years = self._age_facts(born, person.age_band)
            if (band, years) == (person.age_band, person.age_years):
                continue
            moved = replace(person, age_band=band, age_years=years)
            if band == person.age_band:
                batch.append(moved)
                continue
            current = self.board.listing(pid)
            fields = tuple(replace(f, value=band) if f.key == "age_band" else f for f in current.fields)
            result = self.warden.recheck_account(moved, replace(current, fields=fields, updated_at=self.clock.now(),
                                                                version=current.version + 1), self.board)
            if result.accepted:
                self._refresh_intros(pid)
            else:
                self.warden.withdraw(person, pid, self.board)
                batch.append(moved)
            changed += 1
        self.warden.ages_changed(batch, self.board)
        self.changes += 1
        return changed

    # -- the ID check and payments through Stripe (payments.py; SPEC §2). Lock held for each. --------------------------

    def _pay_elsewhere(self, words: str) -> None:
        """With Stripe on, the simulated ways to get verified or upgraded are shut (PayElsewhere): only Stripe's own
        word, through payments.py, verifies or upgrades an account."""
        if self.payments is not None:
            raise PayElsewhere(words)

    def document_key(self, text: str) -> str:
        """The keyed hash of an identity document (doors.IdCheck, under the stable key): all Belong keeps of it."""
        return self.doors.id_check.document_key(text)

    def stripe_apply(self, ref: str, from_state: str, to_state: str, account_id=None, facts=None, plan=None,
                     covers_to=None, event_id=None, cols=None) -> tuple:
        """A payment's effect, applied once (accounts.AccountStore.apply_payment: the row re-read, the document checked
        free, the account written and the row advanced, all in one transaction), then a seated account's slot brought
        in line with what was written: verified through _become_verified (the Warden re-checks every live listing; a
        listing it refuses comes off the board and the account is verified all the same, its sentence in their main
        chat), or the plan. An account no phone holds needs no slot: its receipt and a line wait for its phone.
        (won, state): a lost race returns the row's state as it is, never an error."""
        if facts is not None and facts.get("birth_date"):  # a check applied on a later day: its band as of today
            facts = {**facts, "age_band": self._band_now(facts["birth_date"], facts["age_band"])}
        won, state = self.store.apply_payment(ref, from_state, to_state, self._real_now(), account_id=account_id,
                                              facts=facts, plan=plan, covers_to=covers_to, event_id=event_id,
                                              cols=cols)
        if not won:
            return won, state
        slot = self.seats.get(account_id) if account_id else None
        st = self.slots.get(slot) if slot is not None else None
        st = st if st is not None and st.person is not None else None
        if facts is not None:
            self.doors.id_check.bind(facts["id_key"], st.person_id if st is not None else "kept")
            if st is not None:
                st.id_key = facts["id_key"]
                st.gender_stated = bool(facts.get("gender_stated"))
                try:
                    self._become_verified(slot, st, facts["age_band"], facts["gender"], "id_check",
                                          f"{st.name} verified their account", payments.VERIFIED_HOW,
                                          birth_date=facts.get("birth_date"))
                except DemoError as e:  # verified all the same; a listing the Warden refused came off the board
                    st.main_chat.append({"from": "agent", "text": str(e)})
                st.persisted = self.account_facts(st)
            else:
                self.warden.record_verified(self._staff_ref(account_id), "id_check")
                self.store.add_notice(account_id, self.warden.receipts[-1].to_dict(), "Your account is verified",
                                      self._real_now())
        if plan is not None:
            self.stripe_plan(account_id, plan)
        self.changes += 1
        return won, state

    def stripe_plan(self, account_id: str, plan: str) -> None:
        """A seated account's plan as the store now has it (Monthly went live, or ended at Stripe or by the person)."""
        slot = self.seats.get(account_id)
        st = self.slots.get(slot) if slot is not None else None
        if st is None or st.person is None or st.plan == plan:
            return
        st.plan = plan
        self._event("in", f"{st.name} subscribed to Monthly" if plan == "monthly" else f"{st.name} went back to Free",
                    "Through Stripe's sandbox." if plan == "monthly" else
                    "Their account stays as it is, verified or not.", slots=[slot])
        st.persisted = self.account_facts(st)
        self._tell_if_paused(st)
        self.changes += 1

    def stripe_notice(self, account_id: str, line: str) -> None:
        """A fixed line for the account's main chat (a Monthly payment that didn't go through): now if a phone holds
        it, else the next time it is seated."""
        slot = self.seats.get(account_id)
        st = self.slots.get(slot) if slot is not None else None
        if st is not None and st.person is not None:
            st.main_chat.append({"from": "agent", "text": line})
        else:
            self.store.add_notice(account_id, None, line, self._real_now())
        self.changes += 1

    def open_signup(self, slot: str, facts: dict, row: dict, gender: str, stated: bool) -> str:
        """A new account straight through Stripe's ID check (payments.py), opened only from its own browser: the first
        name and username it typed (held in memory meanwhile), the birthday, age band and gender from its document (or the
        gender it chose, kept as stated), and the document's keyed hash. Refused if the document is taken or held.
        Returns the account id."""
        st = self._slot(slot)
        if st.person is not None or st.taken_over or self.store is None:
            raise DemoError("This phone already has an account.")
        if gender not in GENDERS:
            raise DemoError("Please choose your gender.")
        key = row["id_key"]
        if not self.store.document_free(key, None, self._real_now()):
            raise DemoError(payments.TAKEN)

        def bind():
            self.doors.id_check.bind(key, st.person_id)
            self.doors.opened[ID_CHECK] = self.doors.opened.get(ID_CHECK, 0) + 1
        self._open_account(slot, st, Person(id=st.person_id, verified=True,
                                            age_band=self._band_now(row.get("birth_date"), row["age_band"]),
                                            created_at=self.clock.now(), gender=gender, door=ID_CHECK),
                           facts["name"], f"Identity check for {self._phone(slot)}", payments.VERIFIED_HOW,
                           id_key=key, bind=bind, username=facts.get("username"),
                           birth_date=row.get("birth_date"))
        account_id = self.account_of[slot]
        self.store.set_id_country(account_id, row.get("id_country"))  # the document's country, from its own row only
        self.store.set_id_name(account_id, row.get("id_name"))  # and the name on it, from its own row only
        if stated:
            self.store.mark_gender_stated(account_id)
            st.gender_stated = True
        return account_id

    # -- Belong staff's person tools (admin_people.py, server.py's /staff/api/people/...; SPEC §2) ----------------------
    # Reached only from those routes, for staff accounts alone (TRUST.md #126): no phone action and no connected AI names these
    # methods. Each takes the account by its id (found from its exact username) and changes a seated account through its
    # slot, so persist_accounts never writes back what it was. Lock held.

    ADMIN_DOORS = {"sms": "Text message", "id_check": "ID check", "known_client": "Registered AI client",
                   "proof_of_work": "Compute puzzle"}

    def _staff_ref(self, account_id: str) -> str:
        """The account as a receipt's commitment holds it: a keyed hash, so the public log never names it and an auditor
        with the audit key can't confirm a username guess, only that the same account came up twice."""
        key = self._account_key if self._account_key is not None else self._local_ref_key
        return hmac.new(key, f"admin|{account_id}".encode(), hashlib.sha256).hexdigest()

    def _staff_told(self, account_id: str, receipts: list, line: str) -> None:
        """What Belong staff did, for the account's own phone: its receipts and a fixed line with the day in its main
        chat, now if a phone holds it, else the next time it is seated (AccountStore.add_notice)."""
        slot = self.seats.get(account_id)
        st = self.slots.get(slot) if slot is not None else None
        text = f"{line} on {self._day_words()}."
        if st is not None and st.person is not None:
            st.receipts += receipts
            st.main_chat.append({"from": "agent", "text": text})
            return
        for r in receipts:
            self.store.add_notice(account_id, r, text, self._real_now())

    def _staff_account(self, account_id):
        """(the slot holding it or None, its row): DemoError when there is no such kept account."""
        if self.store is None:
            raise DemoError("Person tools need kept accounts.")
        row = self.store.get(account_id) if isinstance(account_id, str) else None
        if row is None:
            raise DemoError("No such account.")
        slot = self.seats.get(account_id)
        st = self.slots.get(slot) if slot is not None else None
        return (st if st is not None and st.person is not None else None), row

    def admin_person(self, account_id: str) -> dict:
        """The one card Belong staff's person tools show of an account (Warden.exit_admin_person checks its shape before
        it is sent): its username, first name, door, plan, verified or not and how, age band and gender (stated or
        checked), today's token use (since the server started) and its daily allowance. Read from the slot when a phone
        holds it (what persist would write), else from the row. Never its id, listings, matches, hidden details,
        badges, messages, connected AIs, phone number, address, dates, settings or receipts."""
        st, row = self._staff_account(account_id)
        if st is not None:
            facts = self.account_facts(st)
            used, own, stated = self._used_today(st), st.own_tokens, st.gender_stated
        else:
            facts = {k: row[k] for k in ("first_name", "door", "plan", "verified", "verified_by", "gender")}
            facts["age_band"] = self._band_now(row.get("birth_date"), row["age_band"])  # as of today, as seat reads it
            used, own, stated = 0, row.get("daily_tokens"), bool(row.get("gender_stated"))
        verified = bool(facts["verified"])
        free = plans.daily_tokens(self.plan_numbers, "free")
        return {"username": row["username"], "first_name": facts["first_name"],
                "door": self.ADMIN_DOORS.get(facts["door"], "Other"), "plan": facts["plan"], "verified": verified,
                "verified_by": (facts.get("verified_by") or "id_check") if verified else None,
                "age_band": facts["age_band"], "gender": facts["gender"], "facts": "checked" if verified else "stated",
                "gender_facts": "checked" if verified and not stated else "stated",
                "tokens_today": used, "tokens_today_note": "since the server last started",
                "daily_limit": {"own": own if plans.own_applies(own) else None, "default": free,
                                "applies": facts["plan"] != "monthly"}}

    def staff_verify(self, account_id: str) -> str:
        """Belong staff verify an account by hand. Matches see the same "Verified" as after the ID check; inside Belong
        it is kept as verified by Belong staff, and the person's own receipts and main chat say so. Their age band and
        gender stay as they stated them and become checked. No document and no fee: one account per document is
        untouched. A seated account goes through _become_verified, the same Warden-checked path as the ID check (every
        live listing re-checked, introductions reissued, the badge dashboard open to it); one no phone holds changes in
        the store alone (it has nothing on the board). Returns what happened, in words for the admin panel. Refused
        while the ID check is off (switches.py)."""
        self._verify_needed()
        st, row = self._staff_account(account_id)
        verified = st.person.verified if st is not None else bool(row["verified"])
        if verified:
            by = (st.verified_by if st is not None else row.get("verified_by")) or "id_check"
            raise DemoError("Already verified (by Belong staff)." if by == "staff" else
                            "Already verified (by the ID check).")
        said = "Verified."
        receipts = []  # a seated account's receipt is handed to its phone by _become_verified
        if st is not None:
            slot = self.seats[account_id]
            try:
                self._become_verified(slot, st, st.person.age_band, st.person.gender, "staff",
                                      "An account was verified by Belong staff",
                                      "By hand, with no document: its stated facts become checked.")
            except DemoError:  # verified all the same; a listing the Warden refused came off the board
                said = "Verified. A live listing no longer passed the Warden's checks and came off the board."
            self.persist_accounts()
        else:
            self.warden.record_verified(self._staff_ref(account_id), "staff")
            receipts = [self.warden.receipts[-1].to_dict()]
            self._drop_country_requests(account_id)  # its document's country goes with the ID check's verification
            self._drop_name_requests(account_id)  # and so does the name on it
            self.store.set_verification(account_id, True, "staff")
        self._staff_told(account_id, receipts, "Belong staff verified your account")
        return said

    @staticmethod
    def unverify_problem(door, by, id_check_confirmed) -> str:
        """Why a verification may not be removed ("" when it may): never one of an account opened through the ID check
        itself, and one the ID check gave only with an explicit confirmation. A fixed rule."""
        if door == ID_CHECK:
            return ("This account was opened through the ID check, so its verification can't be removed. Set its daily "
                    "allowance to 0 instead.")
        if by != "staff" and id_check_confirmed is not True:
            return ("This account passed the ID check. Removing it can't be undone by Belong; they would need to pay "
                    "for the check again. Confirm to remove it.")
        return ""

    def remove_verification(self, account_id: str, id_check_confirmed: bool = False) -> str:
        """Belong staff remove an account's verification, by hand only. One verified by the ID check needs an explicit
        confirmation (id_check_confirmed), and one opened through the ID check itself can't lose it (its door is the
        check: the Warden lets such an account in only verified, so removing it would take every listing off the board
        by a side effect). The document stays bound to the account. A seated account goes through the Warden
        (Warden.verification_removed: a receipt, and the person on the board as they are now); its introductions are
        reissued with "Not verified" (a verified-people-only match can no longer connect: the yes re-checks it). One no
        phone holds changes in the store alone. The person's own receipts and main chat say so. Refused while the ID
        check is off (switches.py): stored verification stays as it is."""
        self._verify_needed()
        st, row = self._staff_account(account_id)
        person = st.person if st is not None else None
        verified = person.verified if st is not None else bool(row["verified"])
        door = person.door if st is not None else row["door"]
        by = ((st.verified_by if st is not None else row.get("verified_by")) or "id_check") if verified else None
        if not verified:
            raise DemoError("This account isn't verified.")
        problem = self.unverify_problem(door, by, id_check_confirmed)
        if problem:
            raise DemoError(problem)
        start = len(self.warden.receipts)
        self._drop_country_requests(account_id)  # its document's country goes with its verification
        self._drop_name_requests(account_id)  # and so does the name on it
        if st is not None:
            slot = self.seats[account_id]
            st.person = replace(person, verified=False)
            st.verified_by = None
            st.gender_stated = False  # kept as stated only while verified by the ID check (accounts.set_verification)
            self.store.set_verification(account_id, False, None)
            self.warden.verification_removed(st.person, self.board, self._staff_ref(account_id))
            receipts = [r.to_dict() for r in self.warden.receipts[start:]]
            for mine in st.listings:
                if mine.id in self.board:
                    self._refresh_intros(mine.id)
            self._event("in", "An account's verification was removed by Belong staff",
                        "By hand. Its matches now see that it's not verified.",
                        receipts=receipts, slots=[slot])
            self.persist_accounts()
        else:
            self.warden.record_staff("verification_removed_by_staff", self._staff_ref(account_id))
            receipts = [r.to_dict() for r in self.warden.receipts[start:]]
            self.store.set_verification(account_id, False, None)
        self._staff_told(account_id, receipts[-1:], "Belong staff removed your account's verification")
        return "Verification removed."

    def set_own_limit(self, account_id: str, tokens) -> str:
        """Belong staff set an account's own daily allowance on Free (a whole number from 0, which pauses its agents in
        their own fixed words, to Free's largest), or None for Free's own number again. Kept in the store (never one of
        the facts a phone's save writes), on the slot when a phone holds it, and applied at once (_tell_if_paused). A
        Monthly account keeps its own cap; the allowance waits for it on Free. The person sees it on their Plan screen,
        in their receipts and their main chat."""
        if tokens is not None and not plans.own_applies(tokens):
            high = plans.NUMBERS["free_tokens_per_day"][2]
            raise DemoError(f"A daily allowance is a whole number from 0 to {high:,}, or Free's own.")
        st, row = self._staff_account(account_id)
        before = st.own_tokens if st is not None else row.get("daily_tokens")
        if before == tokens:
            return "Nothing changed."
        self.store.set_daily_tokens(account_id, tokens)
        start = len(self.warden.receipts)
        self.warden.record_staff("daily_limit_set_by_staff", self._staff_ref(account_id),
                                 {"from": before, "to": tokens})
        receipts = [r.to_dict() for r in self.warden.receipts[start:]]
        self._staff_told(account_id, receipts, "Belong set your daily allowance" if tokens is not None
                         else "Belong set your daily allowance back to Free's")
        if st is not None:
            st.own_tokens = tokens
            self._tell_if_paused(st)
        return "Saved." if tokens is not None else "Back to the Free default."

    def _relist(self, st: _Slot, mine: _Listing) -> None:
        """A listing taken off the board (its id is never used again: warden.listing_id_problem): its draft and chat on
        a new listing of theirs, not live, in its place."""
        n = max([st.last_n] + [l.n for l in st.listings]) + 1
        st.last_n = n
        again = _Listing(st.slot, n, self._listing_id(st, n))
        again.draft, again.chat, again.prefs, again.own_prefs = mine.draft, mine.chat, mine.prefs, mine.own_prefs
        again.badge = mine.badge  # never dropped: that would open the listing to everyone without asking
        again.has_profile = mine.has_profile
        # What belongs to the listing rather than its live id goes with it: their choices of shown or hidden (a hidden
        # one for a detail not written yet included: hidden stays hidden), the agent's conversation the chat shows,
        # what they said (where a must comes from), what they told it about themselves, the questions already
        # answered, and where it came from.
        again.choices = dict(mine.choices)
        # A copy, never the same list: a turn still running on the old listing goes on writing only to its own, and
        # the copy stops where that turn began, so nothing half done of it comes along.
        conversation = mine.agent_conversation
        cut = mine.agent_turn_start if mine.agent_busy and mine.agent_turn_start is not None else len(conversation)
        again.agent_conversation = list(conversation[:cut])
        again.said_before, again.ideally_since = list(mine.said_before), dict(mine.ideally_since)
        again.about_me, again.about_me_hidden = list(mine.about_me), list(mine.about_me_hidden)
        again.about_me_under = dict(mine.about_me_under)
        again.asked = set(mine.asked)
        again.origin, again.from_opportunity = mine.origin, mine.from_opportunity
        again.entry = None
        st.listings[st.listings.index(mine)] = again
        if st.current == mine.id:
            st.current = again.id


    # -- kept accounts (accounts.py; SPEC §2, "Signing in") -----------------------------------------------------------

    def _phone(self, slot: str) -> str:
        """How the presenter's log names a phone: "phone A" without kept accounts; "a phone" with them, since a seat's
        slot is random and means nothing to anyone."""
        return f"phone {slot}" if self.store is None else "a phone"

    def attach_store(self, store, key: bytes) -> None:
        """Keep accounts between restarts in this store (accounts.AccountStore), their keyed hashes made with this
        account key (raises KeyMismatch if the database was made with another). The doors' kept hashes come from the
        key from now on, and every kept account's are held again, so one account per number, client user and
        document still holds; then the demo starts again with no phone seated (seat), and accounts nobody can sign
        back into are deleted (purge_accounts). Call before serving, or with the lock held."""
        if not isinstance(key, bytes) or len(key) < 32:
            raise KeyMismatch("The account key must be 32 bytes.")
        if not store.check_key(key):
            raise KeyMismatch("The account key doesn't match this database.")
        self.store = store
        store.set_key(key)  # the held-back usernames' keyed hashes
        self._account_key = key
        self.doors = Doors(secrets.token_bytes(32), self.plan_numbers, stable=key)
        self.oauth = OAuth(store, key, on_event=self._ai_event)
        for _, door, door_key, id_key in store.all_keys():
            self.doors.restore(door, door_key, id_key, "kept")
        self.reset(self.seed)
        self._restore_people()
        self.purge_accounts()

    def new_slot_id(self) -> str:
        """A seat's slot, random and new each time an account is seated, so nothing joins one seat to the next (nor to
        the account: the account id never leaves the store and self.seats)."""
        while True:
            sid = "s" + secrets.token_hex(7)
            if sid not in self.slots and sid not in self.handed_back and sid not in self.personas:
                return sid

    def board_person_id(self, account_id: str) -> str:
        """The id a kept account has on the board (its Person and every listing's owner_id): "P" and the first 16 hex
        characters of a keyed hash (HMAC-SHA256 with the account key) of its account id, the same on every seat and after
        every restart, so its listings, matches and the Warden's records of them stay its own when it is seated again.
        Nothing can work it out without the account key, and it never leaves the server: like the account id, it is in
        no reply, page, log line or receipt (TRUST.md #77)."""
        digest = hmac.new(self._account_key, f"board-person|{account_id}".encode(), hashlib.sha256).hexdigest()
        return "P" + digest[:16]

    def new_listing_id(self) -> str:
        """A kept account's listing id: random, with nothing shared between one person's listings, so the public
        receipt log can't link them."""
        while True:
            lid = "L" + secrets.token_hex(8)
            if not self.board.ever_held(lid) and self._owner_of(lid)[0] is None:
                return lid

    def _listing_id(self, st: _Slot, n: int):
        if st.taken_over:
            return f"{st.person_id}-{n}"
        return self.new_listing_id() if self.store is not None else None  # None: demo<slot>-<n>

    def _facts(self, st: _Slot, person: Person, name: str, door_key, id_key) -> dict:
        # No message channel any more: the address an old account confirmed in the demo days stays as the store holds it.
        kept = getattr(st, "kept_channel", None) or (None, False, False)
        mine, confirmed = {"address": kept[0], "on": kept[1], "updates": kept[2]}, bool(kept[0])
        return {"first_name": name, "age_band": person.age_band, "birth_date": st.birth_date, "gender": person.gender,
                "door": person.door,
                "door_key": door_key, "verified": bool(person.verified), "id_key": id_key, "plan": st.plan,
                "settings": {**{k: st.settings[k] is True for k in SETTINGS},
                             **{f"tab_{k}": st.tab[k] is True for k in TAB_SETTINGS},
                             **{f"said_{k}": k in st.said for k in SAID_ONCE},
                             "avatar": st.avatar if st.avatar in AVATAR_STYLES else AVATAR_STYLES[0]},
                "channel_address": mine["address"] if confirmed else None,
                "channel_on": confirmed and mine.get("on") is True,
                "channel_updates": confirmed and mine.get("updates") is True, "front": st.front,
                "verified_by": (st.verified_by if st.verified_by in accounts.VERIFIED_BY else "id_check")
                if person.verified else None}

    def account_facts(self, st: _Slot) -> dict:
        """What a kept account holds, as it is on its phone now (accounts.FACTS)."""
        return self._facts(st, st.person, st.name, st.door_key, st.id_key)

    def seat(self, account_id: str):
        """The slot a kept account is on, seating it on a new random slot if it has none (after a restart, a reset, or
        a sign-in): its facts, plan, settings and confirmed address from the store, its keyed hashes held for it
        again, and in a session that keeps its state (keeps_session) everything its phone held when the server stopped
        (its listings, chats, Your info: _restore_slot, at start for every account that kept any); otherwise no
        listings, and its main agent's chat from the start. Its board id is its own on every seat (board_person_id).
        None if there is no such account. Lock held."""
        slot = self.seats.get(account_id)
        if slot is not None and slot in self.slots:
            return slot
        row = self.store.get(account_id) if self.store is not None else None
        if row is None:
            return None
        sid = self.new_slot_id()
        st = _Slot(sid)
        st.person_id = self.board_person_id(account_id)  # the slot is new each time; its board id never changes
        # Its age band as of today from its birthday (an account kept before birthdays keeps its stored band): it has no
        # listings yet, so nothing else needs bringing in line, and persist_accounts writes the band back (its snapshot
        # below is the row as stored).
        st.birth_date = row.get("birth_date") or None
        st.person = self._aged(Person(id=st.person_id, verified=bool(row["verified"]), age_band=row["age_band"],
                                      created_at=self.clock.now(), gender=row["gender"], door=row["door"],
                                      held=self._held_of(account_id)), st.birth_date)  # as the last batch left them
        self._log_birthday(st.person.id, st.birth_date)
        st.name, st.plan, st.front = row["first_name"], row["plan"], row["front"]
        self.warden.account_first_name(st.person.id, st.name, kept=True)  # accepted when it was set: not judged again
        st.door_key, st.id_key = row["door_key"], row["id_key"]
        st.verified_by = row.get("verified_by") if row["verified"] else None
        st.own_tokens = row.get("daily_tokens")  # Belong staff's own allowance for it on Free, or None
        kept = row["settings"] or {}
        st.settings = {k: kept.get(k) is True for k in SETTINGS}
        st.tab = {k: kept.get(f"tab_{k}", v) is True for k, v in TAB_SETTINGS.items()}
        st.said = {k for k in SAID_ONCE if kept.get(f"said_{k}") is True}
        st.avatar = kept.get("avatar") if kept.get("avatar") in AVATAR_STYLES else AVATAR_STYLES[0]
        self.slots[sid] = st
        self.seats[account_id], self.account_of[sid] = sid, account_id
        self.doors.restore(row["door"], row["door_key"], row["id_key"], st.person_id)
        restored = self._kept_bodies.pop(account_id, None) if getattr(self, "_kept_bodies", None) else None
        if restored is not None:  # after a restart: everything its own phone held, as it was (_restore_slot)
            self._restore_slot(st, *restored)
            # Every listing row the store holds for it, whether put back under its own id, relisted under a new one or
            # left out: the next save drops each its phone no longer holds, so none comes back twice.
            self._kept_lids[account_id] = set(restored[1])
        # No message channel: the address an old account confirmed in the demo days kept as it is in the store (_facts
        # writes it back unchanged), never linked to anything.
        st.kept_channel = (row["channel_address"], bool(row["channel_on"]), bool(row["channel_updates"]))
        st.persisted = {**self.account_facts(st), "age_band": row["age_band"]}  # as stored: a moved band is saved
        # What Belong staff did while no phone held it (staff_verify, remove_verification, set_own_limit): its
        # receipts and the lines for its main chat, for its own phone alone.
        st.gender_stated = bool(row.get("gender_stated"))
        for receipt, line in self.store.take_notices(account_id):
            if receipt is not None:
                st.receipts.append(receipt)
            st.main_chat.append({"from": "agent", "text": line})
        self._event("in", "Signed in", "A kept account, back on a phone: its facts and settings, with its listings "
                    "and chats as it left them." if restored is not None else
                    "A kept account, back on a phone: its facts and settings, no listings.", slots=[sid])
        return sid

    def persist_accounts(self) -> None:
        """Each seated kept account's facts saved where they changed (an UPDATE of its row only, so an account deleted
        meanwhile isn't brought back), then what the session keeps across restarts (persist_session). A failed save is
        said on the server's error output and tried again next time. Lock held."""
        if self.store is None:
            return
        now = self._real_now()
        changed = []
        for slot, account_id in list(self.account_of.items()):
            st = self.slots.get(slot)
            if st is None or st.person is None:
                continue
            facts = self.account_facts(st)
            if facts == st.persisted:
                continue
            if self.keeps_session and self.warden is self._kept_warden:
                changed.append((account_id, facts, now, st))  # in the same transaction as the board (persist_session)
                continue
            try:
                self.store.save(account_id, facts, now)
                st.persisted = facts
            except StoreError as e:
                print(f"An account change wasn't kept yet: {e}", file=sys.stderr, flush=True)
        written = self.persist_session([(a, f, n) for a, f, n, _ in changed])
        for account_id, facts, _, st in changed:
            if written is None:
                continue  # nothing of the batch was kept: tried again next time
            if account_id in written and written[account_id] is None:
                print("An account change wasn't kept yet: That change can't be kept.", file=sys.stderr, flush=True)
                continue
            st.persisted = facts

    def keep_receipts_now(self) -> None:
        """A read that worked something out (a phone's view with its effects: a suggestion, an opportunity's checks) can
        make receipts; for a session that keeps them they are kept straight away, before the reply, so a crash never
        lets the log give their numbers to other receipts. Nothing to keep, nothing written. Lock held."""
        if self.keeps_session and self.warden is self._kept_warden and len(self.warden.receipts) > self._receipts_kept:
            self.persist_accounts()

    # -- what a session of real accounts keeps across restarts (accounts.py, version 19) --------------------------------

    @property
    def keeps_session(self) -> bool:
        """Whether this session keeps what it holds across a restart, beyond the accounts themselves: real accounts with
        a store (the server's own session). The demo's phones, the simulation, the probe and the demo's synthetic
        sessions over a store keep nothing more than they did."""
        return self.store is not None and self.real

    def _restore_receipts(self) -> None:
        """The receipt log kept in the store, continued by this new Warden (Warden.restore_receipts verifies every kept
        receipt first). Raises warden.ReceiptLogBroken, and the server doesn't start, if the log doesn't verify or was
        made under another seed (AccountStore.pin_seed): a log is never started again, which would drop the old one."""
        if not self.store.pin_seed(self.seed):
            raise ReceiptLogBroken("The kept receipt log was made under another seed.")
        self.warden.restore_receipts(self.store.kept_receipts())
        self._kept_warden = self.warden

    def _kept_changes(self) -> dict:
        """What changed since the last save, by AccountStore.keep's argument names, so all of it is kept in one
        transaction: the Warden's receipts made since; each board change since about a seated kept account's listings or
        facts (test people are never kept: they come back from their spec on every start); and each seated kept
        account's own state and its listings' (_slot_plain, _listing_plain) where it differs from what was last kept,
        with the listings it no longer has dropped. What the batch moves on is noted in self._kept_pending for
        _kept_saved."""
        batch = {"receipts": [r.to_dict() for r in self.warden.receipts[self._receipts_kept:]]}
        owners, seated = {}, []  # board id -> account id; (account id, slot) of every seated kept account
        for slot, account_id in self.account_of.items():
            st = self.slots.get(slot)
            if st is not None and not st.taken_over and st.person is not None:
                owners[st.person_id] = account_id
                seated.append((account_id, st))
        events = []
        for change, kind, subject, what in self.board.changes_since(self._board_kept):
            person_id = what[0].id if kind == "put" else subject if kind == "person" else self.board.owner_id(subject)
            account_id = owners.get(person_id)
            if account_id is None:
                continue
            body = {"person": person_to_plain(what[0]), "listing": listing_to_plain(what[1]),
                    "places": self.warden.kept_places(subject)} if kind == "put" \
                else person_to_plain(what) if kind == "person" else None
            events.append((change, kind, account_id, subject, body))
        batch["board_events"] = events
        texts, lids_of = {}, {}
        account_state, listing_state, drop = [], [], []
        kept_texts, kept_lids = self._kept_texts, self._kept_lids
        index = self._kept_index()
        for account_id, st in seated:
            try:
                body = self._slot_plain(st)
                text = json.dumps(body, sort_keys=True, ensure_ascii=False)
                if kept_texts.get(("a", account_id)) != text:
                    account_state.append((account_id, body))
                texts[("a", account_id)] = text
                for mine in st.listings:
                    body = self._listing_plain(mine, index)
                    text = json.dumps(body, sort_keys=True, ensure_ascii=False)
                    if kept_texts.get(("l", mine.id)) != text:
                        listing_state.append((mine.id, account_id, body))
                    texts[("l", mine.id)] = text
            except (TypeError, ValueError) as e:  # never a half-kept account: the rest of the batch goes on
                print(f"An account's state wasn't kept yet: {type(e).__name__}", file=sys.stderr, flush=True)
                continue
            lids_of[account_id] = {mine.id for mine in st.listings}
            drop += sorted(kept_lids.get(account_id, set()) - lids_of[account_id])
        batch.update(account_state=account_state, listing_state=listing_state, drop_listings=drop)
        batch.update(self._kept_matches(owners, texts))
        # Whenever what the kept board needs may have changed (a listing changed or deleted, a match changed or gone, a
        # listing gone) and on the first save after a start: the kept board cut to what restoring it needs (_board_read_at), so an
        # earlier version or a deleted listing, hidden details and all, is never kept longer than something kept is
        # read at it (TRUST.md #75).
        if events or batch["intros"] or batch["drop_intros"] or drop or getattr(self, "_compact_due", False):
            batch["compact"] = _board_read_at
        self._kept_pending = (self.board.changes, texts, lids_of)
        return batch

    def _kept_matches(self, owners: dict, texts: dict) -> dict:
        """The part of a batch (_kept_changes) about matches, where it differs from what was last kept: each
        introduction with a seated kept account on it (the Warden's own record of it, kept_introduction, never its
        views; whose accounts its two sides are, None for a simulated test person, with what that person showed then;
        and the session's own record of it: reasons, fit, the board it was made from, each answer, close match passing,
        simulated replies), each message of a connected pair (reactions in it), each chat link of a kept account (only
        its hash and the hash of its window's secret, never a secret), and the session's counters. owners: board id ->
        account id of every seated kept account. Each kept text goes in texts for _kept_saved."""
        kept_texts = self._kept_texts
        intros, messages, links, session, gone = [], [], [], [], []
        said = {}
        for (intro_id, listing_id), yes in self.decisions.items():
            said.setdefault(intro_id, {})[listing_id] = yes
        for intro_id in self.intros:
            got = self.warden.kept_introduction(intro_id)
            if got is None or got[1] is None:
                continue
            record, first_owners = got
            sides = []
            for owner, listing_id in zip(first_owners, (record["person_a"], record["person_b"])):
                if owner in owners:
                    sides.append(owners[owner])
                elif listing_id in self.test_people and owner == listing_id:
                    sides.append(None)
                else:  # an account no longer here (deleted: its rows went with it)
                    sides = None
                    break
            if sides is None or sides == [None, None]:
                continue
            if not any(account is not None and listing_id in self.board
                       for account, listing_id in zip(sides, (record["person_a"], record["person_b"]))):
                # No kept account's listing of it is on the board any more (deleted): nobody of theirs sees it again,
                # so neither it nor what it holds of the deleted listings is kept (its rows go: drop_intros).
                if intro_id in self._intros_in_store:
                    gone.append(intro_id)
                continue
            test = next((lid for lid, acc in zip((record["person_a"], record["person_b"]), sides) if acc is None), None)
            body = {"warden": record, "reasons": list(self.intro_reasons.get(intro_id, [])),
                    "fit": self.intro_fit.get(intro_id, 0.0), "made": self.intro_made.get(intro_id),
                    "said": said.get(intro_id, {}), "yes_at": dict(self.yes_at.get(intro_id, {})),
                    "close_passed": self.close_passed.get(intro_id),
                    "close_passed_after": self.close_passed_after.get(intro_id),
                    "persona_replies": self.persona_replies.get(intro_id, 0),
                    "test": None if test is None else {"listing": test, "shown": self._test_shown(test)}}
            text = json.dumps(body, sort_keys=True, ensure_ascii=False)
            if kept_texts.get(("i", intro_id)) != text:
                intros.append((intro_id, sides[0], sides[1], body))
            texts[("i", intro_id)] = text
            for idx, message in enumerate(self.threads.get(intro_id, ())):
                plain = _plain(message)
                text = json.dumps(plain, sort_keys=True, ensure_ascii=False)
                if kept_texts.get(("m", intro_id, idx)) != text:
                    messages.append((intro_id, idx, plain))
                texts[("m", intro_id, idx)] = text
        here = set(owners.values())
        for digest, e in self.chat_links.items():
            if e.get("account") not in here or ("i", e.get("intro")) not in texts:
                continue
            body = {"intro": e["intro"], "grant": e.get("grant"), "made": e.get("made_epoch"), "wid": e["wid"],
                    "window": e["window"], "seen": e.get("seen_epoch")}
            text = json.dumps(body, sort_keys=True)
            if kept_texts.get(("c", digest)) != text:
                links.append((digest, e["account"], e["intro"], body))
            texts[("c", digest)] = text
        dropped = sorted(k[1] for k in kept_texts if k[0] == "c" and k not in texts)
        # The Warden's limits on each simulated test person (introductions a day and the rest), so a restart never gives
        # them a fresh day either; those not back yet since a restart stay as they were kept.
        test_windows = {**self._test_windows_kept,
                        **{pid: self.warden.kept_windows(pid, [pid]) for pid in getattr(self, "test_people", {})}}
        for name, body in (("warden", self.warden.kept_counters()), ("changes", self.changes),
                           ("board_changes", self.board.changes), ("test_windows", test_windows)):
            text = json.dumps(body, sort_keys=True)
            if kept_texts.get(("s", name)) != text:
                session.append((name, body))
            texts[("s", name)] = text
        return {"intros": intros, "drop_intros": sorted(self._intros_gone | set(gone)), "messages": messages,
                "chat_links": links,
                "drop_chat_links": dropped, "session_state": session}

    def _test_shown(self, listing_id: str) -> str:
        """What a simulated test person's listing shows, as a digest: a match with them comes back after a restart only
        if their listing, re-admitted from its spec, shows the same (_intro_ready)."""
        shown = {k: field_to_json(f) for k, f in self.board.listing(listing_id).shown_fields().items()} \
            if self.board.ever_held(listing_id) else None
        return hashlib.sha256(json.dumps(shown, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def _kept_index(self) -> dict:
        """What the session holds about each listing among its matching records, by listing id, for _listing_plain: the
        questions let out to it (outputs["followups"]) with the board each was made from (followup_made), pairs and
        questions held back, its daily limit hit and its asks for more."""
        made = {rec["n"]: rec for rec in self.followup_made}
        followups, held, questions = {}, {}, {}
        for n, out in enumerate(self.outputs["followups"]):
            rec = made.get(n)
            if rec is not None:
                followups.setdefault(out.get("person_id"), []).append(
                    {"n": n, "out": out, "made": {"made_at": rec["made_at"], "listings": list(rec["listings"])}})
        for pair, (versions, failed, at, change) in self.held_back.items():
            row = [sorted(pair), list(versions), list(failed), at, change]
            for listing_id in pair:
                held.setdefault(listing_id, []).append(row)
        for (listing_id, question, about), version in self.held_questions.items():
            questions.setdefault(listing_id, []).append([question, about, version])
        return {"followups": followups, "held_back": held, "held_questions": questions}

    def _kept_saved(self, batch: dict) -> None:
        """A batch from _kept_changes is in the store: the next save starts after it. An account no longer seated here
        (deleted: its rows went with it) is forgotten."""
        self._receipts_kept += len(batch["receipts"])
        if batch.get("compact") is not None:
            self._compact_due = False
        board_change, texts, lids_of = self._kept_pending
        self._board_kept = max(self._board_kept, board_change)
        here = set(self.account_of.values())
        self._kept_lids = {a: lids for a, lids in {**self._kept_lids, **lids_of}.items() if a in here}
        alive = {("l", lid) for lids in self._kept_lids.values() for lid in lids} | {("a", a) for a in here}
        alive |= {k for k in texts if k[0] in ("i", "m", "c", "s")}  # matches, messages, links, counters kept now
        self._intros_gone -= set(batch.get("drop_intros", ()))
        self._intros_in_store = (self._intros_in_store | {row[0] for row in batch.get("intros", ())}) \
            - set(batch.get("drop_intros", ()))
        self._kept_texts = {k: v for k, v in {**self._kept_texts, **texts}.items() if k in alive}

    # -- restoring it (after a restart) ---------------------------------------------------------------------------

    def _restore_board(self) -> None:
        """The kept board back on the new, empty board through the Warden (Warden.restore_board: every record read back
        strictly and re-checked; KeptStateBroken, and the server doesn't start, on anything out of shape or place). A
        damaged database restores nothing. What the store kept of each account and listing waits for _restore_people."""
        try:
            kept = self.store.kept()
        except StoreError as e:
            raise KeptStateBroken(str(e))
        rows = [(change, kind, subject, body, self.board_person_id(account_id))
                for change, kind, account_id, subject, body in kept["board_events"]]
        # The board's last change number too (the deleted accounts' and the test people's changes aren't kept), so no
        # change number is ever given twice and what was made at one is read at the board it was made from.
        self.warden.restore_board(rows, self.board, kept["session_state"].get("board_changes"))
        self._board_kept = rows[-1][0] if rows else 0  # a listing taken off by the re-check is kept as taken off
        self._kept_restore = kept
        self._kept_intros_at_start = kept_intros_at_start(self.store._db, self.store._lock)
        self._kept_texts, self._kept_lids = {}, {}
        self._compact_due = True
        self._intros_in_store = {row[0] for row in kept["intros"]}

    def _restore_people(self) -> None:
        """After a restart (attach_store, once the board is back): every account that kept anything is seated again on
        a new random slot (seat), so its listings are a seated account's (the board holds only those: _board_is_real,
        leaks A25) and its own phone finds everything as it left it (_restore_slot). A listing still on the board that
        no seated account holds is withdrawn through the Warden, never left to be matched."""
        kept, self._kept_restore = getattr(self, "_kept_restore", None), None
        if not kept:
            return
        listings = {}
        for listing_id, account_id, body in kept["listing_state"]:
            listings.setdefault(account_id, {})[listing_id] = body
        accounts_kept = set(kept["account_state"]) | set(listings) | {e[2] for e in kept["board_events"]}
        self._kept_bodies = {a: (kept["account_state"].get(a), listings.get(a, {})) for a in accounts_kept}
        # Matches before anyone is seated, so each listing finds its own: the session's counters, the questions let
        # out as the audit reads them, then every introduction the Warden can issue again now (_restore_intros).
        self.warden.restore_counters(kept["session_state"].get("warden"))
        windows = kept["session_state"].get("test_windows")
        self._test_windows_kept = {k: v for k, v in windows.items() if isinstance(k, str) and isinstance(v, dict)} \
            if isinstance(windows, dict) else {}
        changes = kept["session_state"].get("changes")
        if type(changes) is int and changes > self.changes:
            self.changes = changes
        self._restore_followups(kept["listing_state"])
        self._restore_intros(kept)
        try:
            for account_id in sorted(accounts_kept):
                self.seat(account_id)
        finally:
            self._kept_bodies = {}
        self._restore_links(kept["chat_links"])
        # A save pressed while the agent was bringing the profile in line, cut off by the stop with that turn: it goes
        # to the Warden's entry check now, the listing as its draft was kept (_finish_save, as when the agent can't).
        for slot, st in list(self.slots.items()):
            for mine in list(st.listings):
                if mine.save_after:
                    self._finish_save(slot, mine)
        held = {mine.id for st in self.slots.values() for mine in st.listings}
        for listing in self.board.listings():
            if listing.person_id not in held and listing.person_id not in getattr(self, "test_people", {}):
                self.warden.withdraw(self.board.person(listing.person_id), listing.person_id, self.board)
        self.details_in_use()  # today's shared list and Demand, now the board is only seated accounts' again
        self.warden.demand(self.board)
        if any(not set(_LISTING_KEPT) <= set(body) for bodies in listings.values() for body in bodies.values()):
            self.persist_accounts()  # rows an older version wrote, kept again in the shape this one keeps and audits

    def _restore_slot(self, st: _Slot, account_body, listing_bodies: dict) -> None:
        """One account's phone as it was (seat, after a restart): its own state and every listing of its, read back
        only by the names _slot_plain and _listing_plain write, each in its own type (anything else keeps the new
        phone's own default); the main chat's entries each pass the Warden's rule for that view again as they are put
        back (_MainChat); the Warden's limits for it and its listings as they stood (Warden.restore_windows). A listing
        is put back only if the board never held its id under anyone else's; one whose id came off the board meanwhile
        is a draft again under a new id (_relist). Lock held."""
        body = account_body if isinstance(account_body, dict) else {}
        _apply_kept(st, _Slot(st.slot), body, _SLOT_KEPT)
        for name, kind in (("main_chat", _MainChat), ("info_chat", Chat)):
            chat = _restored_chat(kind, body.get(name))
            if chat is not None:
                setattr(st, name, chat)
        if isinstance(body.get("badge_place_wish"), dict):
            st.badge_place_wish = _unplain(body["badge_place_wish"])
        order = body.get("listing_order") if isinstance(body.get("listing_order"), list) else []
        ids = [i for i in order if i in listing_bodies] + sorted(i for i in listing_bodies if i not in order)
        relist = []
        for listing_id in ids:
            lb = listing_bodies[listing_id]
            if not (isinstance(listing_id, str) and isinstance(lb, dict) and type(lb.get("n")) is int):
                continue
            if self.board.ever_held(listing_id) and self.board.owner_id(listing_id) != st.person_id:
                continue  # never another person's listing
            mine = _Listing(st.slot, lb["n"], listing_id)
            _apply_kept(mine, _Listing(st.slot, lb["n"], listing_id), lb, _LISTING_KEPT)
            chat = _restored_chat(Chat, lb.get("chat"))
            if chat is not None:
                mine.chat = chat
            # Questions waiting only while their listing is live, and one about another listing only while that is a
            # kept account's, live (a simulated test person's comes back from its spec, matched afresh); matches only
            # those back (one with a test person joins once their listing is: _restore_waiting_intros).
            # One about a simulated test person's listing (lb["test_about"]: what it showed then) waits for that
            # listing to be back (_restore_waiting_followups).
            test_about = lb.get("test_about") if isinstance(lb.get("test_about"), dict) else {}
            if listing_id in self.board:
                for f in mine.followups:
                    if isinstance(f, dict) and isinstance(f.get("about"), str) and f["about"] not in self.board \
                            and isinstance(test_about.get(f["about"]), str):
                        self._followups_waiting.append((listing_id, f, test_about[f["about"]]))
            mine.followups = [f for f in mine.followups if isinstance(f, dict) and (
                not f.get("about") or (f["about"] in self.board and f["about"] not in self.test_people))] \
                if listing_id in self.board else []
            if any(i not in self.intros for i in mine.intro_ids):
                self._intro_order[listing_id] = [i for i in mine.intro_ids if isinstance(i, str)]
            mine.intro_ids = [i for i in mine.intro_ids if i in self.intros]
            self._restore_listing_records(listing_id, lb)
            if lb.get("asks_seen") is not None:
                try:
                    self._asks_seen[listing_id] = _unplain(lb["asks_seen"])
                except (TypeError, ValueError):
                    pass
            for about in lb.get("declined") if isinstance(lb.get("declined"), list) else ():
                if isinstance(about, str):
                    self.declined.add((listing_id, about))
            st.listings.append(mine)
            if self.board.withdrawn(listing_id):
                relist.append(mine)
        st.last_n = max([st.last_n] + [mine.n for mine in st.listings])
        if st.current not in {mine.id for mine in st.listings}:
            st.current = st.listings[-1].id if st.listings else None
        for mine in relist:
            self._relist(st, mine)
        self.warden.restore_windows(st.person_id, body.get("warden"))
        if self.board.has_person(st.person_id):  # the same person the board kept, as long as nothing else changed
            st.person = replace(st.person, created_at=self.board.person_of(st.person_id).created_at)

    def _restore_listing_records(self, listing_id: str, lb: dict) -> None:
        """A kept listing's own matching records back (_listing_plain): pairs and questions held back, its daily limit
        hit, its asks for more; only in their own shapes, anything else left out."""
        def times(value) -> list:
            return [t for t in value if isinstance(t, str)] if isinstance(value, list) else []
        for row in lb.get("held_back") if isinstance(lb.get("held_back"), list) else ():
            if isinstance(row, list) and len(row) == 5 and isinstance(row[0], list) and len(row[0]) == 2 \
                    and listing_id in row[0] and all(isinstance(x, str) for x in row[0]) \
                    and isinstance(row[1], list) and all(type(v) is int for v in row[1]) \
                    and isinstance(row[2], list) and all(isinstance(c, str) for c in row[2]) \
                    and isinstance(row[3], str) and type(row[4]) is int:
                self.held_back[frozenset(row[0])] = (tuple(row[1]), tuple(row[2]), row[3], row[4])
        for row in lb.get("held_questions") if isinstance(lb.get("held_questions"), list) else ():
            if isinstance(row, list) and len(row) == 3 and isinstance(row[0], str) \
                    and (row[1] is None or isinstance(row[1], str)) and type(row[2]) is int:
                self.held_questions[(listing_id, row[0], row[1])] = row[2]
        if isinstance(lb.get("at_limit"), str):
            self.at_limit[listing_id] = lb["at_limit"]
        if times(lb.get("more_asked")):
            self.more_asked[listing_id] = times(lb["more_asked"])

    def _restore_followups(self, listing_state) -> None:
        """The questions let out to kept accounts' listings, back in the audit's record of them (outputs["followups"],
        followup_made) in the order they went out: each exactly a question's plain form, to its own listing, made from
        and let out at boards the kept board holds, about kept accounts' listings only (a simulated test person's
        listing is back only later, under new change numbers). Their places in the record are new, so each match's
        record of how many had gone out when it was passed on is read against them (_kept_place)."""
        keys = {"person_id", "question_id", "question_text", "phrase", "offer_add", "seek_add", "pay", "board_change"}
        found = []
        for listing_id, account_id, body in listing_state:
            if not (isinstance(body, dict) and isinstance(body.get("followups_out"), list)
                    and self.board.ever_held(listing_id)
                    and self.board.owner_id(listing_id) == self.board_person_id(account_id)):
                continue
            for item in body["followups_out"]:
                out = item.get("out") if isinstance(item, dict) else None
                made = item.get("made") if isinstance(item, dict) else None
                if not (type(item.get("n") if isinstance(item, dict) else None) is int and isinstance(out, dict)
                        and set(out) == keys and out["person_id"] == listing_id
                        and all(isinstance(out[k], str) for k in keys - {"board_change"})
                        and type(out["board_change"]) is int and out["board_change"] <= self.board.changes
                        and isinstance(made, dict) and set(made) == {"made_at", "listings"}
                        and type(made["made_at"]) is int and 0 <= made["made_at"] <= out["board_change"]
                        and isinstance(made["listings"], list) and made["listings"][:1] == [listing_id]
                        and all(isinstance(x, str) and self.board.ever_held(x) and x not in self.test_people
                                for x in made["listings"])):
                    continue
                found.append((item["n"], out, made))
        found.sort(key=lambda f: f[0])
        self._kept_followup_ns = [n for n, _, _ in found]
        for _, out, made in found:
            self.outputs["followups"].append(dict(out))
            self.followup_made.append({"n": len(self.outputs["followups"]) - 1, "made_at": made["made_at"],
                                       "listings": list(made["listings"])})

    def _kept_place(self, n):
        """How many of the restored questions went out before place n of the record they were kept from, or None."""
        if type(n) is not int or n < 0:
            return None
        return bisect.bisect_left(getattr(self, "_kept_followup_ns", []), n)

    def _restore_intros(self, kept: dict) -> None:
        """Every kept introduction waits to be issued again (_restore_waiting_intros): at once when both its listings
        are kept accounts', and one with a simulated test person once that person's listing is back on the board."""
        self._intro_order = {}
        self._intros_waiting = [(intro_id, a, b, body, kept["messages"].get(intro_id, []))
                                for intro_id, a, b, body in kept["intros"]]
        self._restore_waiting_intros()

    def _intro_ready(self, a_account, b_account, body):
        """Whether a kept introduction can be issued again now: (its owners on the board, the board change its
        records are read at, or None to keep its own), "wait" while a simulated test person's listing isn't back yet,
        or None never to bring it back while that listing shows anything else than it did."""
        record = body.get("warden") if isinstance(body, dict) else None
        if not isinstance(record, dict):
            raise KeptStateBroken("A kept introduction can't be put back: its record.")
        owners, test = [], None
        for account_id, listing_id in ((a_account, record.get("person_a")), (b_account, record.get("person_b"))):
            if account_id is not None:
                owners.append(self.board_person_id(account_id))
                continue
            test = body.get("test")
            if not (isinstance(test, dict) and test.get("listing") == listing_id and isinstance(listing_id, str)):
                raise KeptStateBroken("A kept introduction can't be put back: its simulated test person.")
            if listing_id not in self.test_people or listing_id not in self.board:
                return "wait"
            if test.get("shown") != self._test_shown(listing_id):
                return None
            owners.append(self.board.owner_id(listing_id))
        # A match with a test person: their listing is back under a change after every kept one, so every board change
        # in its records is read at the board as it is now, the one it is issued again from.
        return owners, (self.board.changes if test is not None else None)

    def _restore_waiting_intros(self) -> None:
        """Each kept introduction that can be issued again now (_intro_ready) issued by the Warden on the board as it is
        (Warden.restore_introduction: its views rebuilt from the board, nothing read from what was kept), with the
        session's own record of it (_restore_intro); the rest keep waiting. Each listing seated already gets back its
        matches in the order it had them."""
        waiting, self._intros_waiting = getattr(self, "_intros_waiting", []), []
        back = []
        for row in waiting:
            intro_id, a_account, b_account, body, messages = row
            ready = self._intro_ready(a_account, b_account, body)
            if ready == "wait":
                self._intros_waiting.append(row)
                continue
            if ready is not None:
                if self._restore_intro(intro_id, body, messages, *ready):
                    back.append(intro_id)
                else:  # both its listings deleted since: nobody to show it to, so nothing of it is kept either
                    self._intros_gone.add(intro_id)
        for intro_id in back:
            intro = self.intros[intro_id]
            for me in (intro.person_a, intro.person_b):
                thread = self.threads.get(intro_id, [])
                if me in getattr(self, "test_people", {}) and self.warden.is_connected(intro_id) \
                        and self.persona_replies.get(intro_id, 0) < PERSONA_REPLIES \
                        and (not thread or thread[-1]["from"] != me):
                    self._persona_owed.append((intro_id, me))
            for listing_id in (intro.person_a, intro.person_b):
                _, mine = self._owner_of(listing_id)
                if mine is not None and intro_id not in mine.intro_ids:
                    order = self._intro_order.get(listing_id, [])
                    mine.intro_ids = [i for i in order if i in self.intros] \
                        + [i for i in mine.intro_ids if i not in order]
                    if intro_id not in mine.intro_ids:
                        mine.intro_ids.append(intro_id)
        if back and self._links_waiting:
            rows, self._links_waiting = self._links_waiting, []
            self._restore_links(rows)

    def _restore_waiting_followups(self) -> None:
        """Each question that waited for a simulated test person's listing (_restore_slot) back on its listing, now that
        listing is back showing what it showed when the question was on the phone, and while the question's own listing
        is still live and on its phone; any other is dropped (the Matchmaker may ask afresh)."""
        waiting, self._followups_waiting = self._followups_waiting, []
        for listing_id, question, shown in waiting:
            about = question["about"]
            if about not in self.test_people or about not in self.board or listing_id not in self.board:
                continue
            if self._test_shown(about) != shown:
                continue
            _, mine = self._owner_of(listing_id)
            if mine is None or any(f.get("question_id") == question.get("question_id") and f.get("about") == about
                                   for f in mine.followups):
                continue
            mine.followups.append(question)
            self._drop_moot_questions(mine)

    def resume_persona_turns(self) -> None:
        """The simulated replies a stop cut off (_restore_waiting_intros found them owed: a connected test person whose
        match is back, with the last word, or no word yet, from the other side), each started again as if just asked.
        Call without the lock (a reply takes it itself)."""
        with self.lock:
            owed, self._persona_owed = self._persona_owed, []
        for intro_id, me in owed:
            self._persona_turn(intro_id, me)

    def _restore_intro(self, intro_id: str, body: dict, messages, owners, at) -> bool:
        """One kept introduction issued again (Warden.restore_introduction) and the session's own record of it put back,
        only in its own shapes: its reasons, fit, the board it was made from and first went out at, each answer, the yes
        times, a close match passing, its simulated replies and, between two people both connected, its messages in
        order (a message out of shape ends the thread there: reactions are by place). at: None, or the board change
        every one of its records is read at (a match with a simulated test person). Whether it is back."""
        record = dict(body["warden"])
        if at is not None:
            record["board_change"] = at
            if record.get("passed_on") is not None:
                record["passed_on"] = at
        reasons = body.get("reasons")
        intro = self.warden.restore_introduction(intro_id, record, owners, reasons, self.board)
        if intro is None:
            return False
        self._intros_restored.add(intro_id)
        a, b = intro.person_a, intro.person_b
        self.intros[intro_id] = intro
        self.intro_reasons[intro_id] = list(reasons)
        fit = body.get("fit")
        self.intro_fit[intro_id] = float(fit) if type(fit) in (int, float) and math.isfinite(fit) else 0.0
        made = body.get("made")
        if at is not None:
            self.intro_made[intro_id] = {"made_at": at, "sent": at}
        elif isinstance(made, dict) and set(made) == {"made_at", "sent"} \
                and all(type(made[k]) is int for k in made):
            self.intro_made[intro_id] = {"made_at": made["made_at"], "sent": made["sent"]}
        said = body.get("said")
        for listing_id, yes in (said.items() if isinstance(said, dict) else ()):
            if listing_id in (a, b) and isinstance(yes, bool):
                self.decisions[(intro_id, listing_id)] = yes
        yes_at = body.get("yes_at")
        good = {k: (at if at is not None else v) for k, v in (yes_at.items() if isinstance(yes_at, dict) else ())
                if k in (a, b) and type(v) is int and v <= self.board.changes}
        if good:
            self.yes_at[intro_id] = good
        passed = body.get("close_passed")
        if type(passed) is int and intro.one_way_to and self.warden.passed_on(intro_id) is not None:
            self.close_passed[intro_id] = at if at is not None else passed
            place = self._kept_place(body.get("close_passed_after"))
            if place is not None:
                self.close_passed_after[intro_id] = place
        replies = body.get("persona_replies")
        if type(replies) is int and replies > 0:
            self.persona_replies[intro_id] = replies
        self.introduced_pairs.add(frozenset((a, b)))
        if self.warden.is_connected(intro_id):
            self.connections.add(frozenset((a, b)))
            thread = []
            for idx, message in messages:
                try:
                    m = _unplain(message)
                except (TypeError, ValueError):
                    break
                if idx != len(thread) or not self._kept_message(m, a, b):
                    break
                thread.append(m)
            if thread:
                self.threads[intro_id] = thread
        return True

    @staticmethod
    def _kept_message(m, a: str, b: str) -> bool:
        """A kept message is exactly a message's shape (send_message, _persona_reply) between these two listings."""
        if not (isinstance(m, dict) and set(m) - {"agent"} == {"from", "text", "at", "reactions"}
                and m["from"] in (a, b) and isinstance(m["text"], str) and m["text"].strip()
                and len(m["text"]) <= MESSAGE_MAX and isinstance(m["at"], str) and isinstance(m["reactions"], dict)
                and m.get("agent", True) is True):
            return False
        return all(who in (a, b) and who != m["from"] and emoji in REACTIONS for who, emoji in m["reactions"].items())

    def _restore_links(self, rows) -> None:
        """Each kept chat link (only its hash and its window's hash were kept, never a secret) back on its account's
        new seat, while it is still good (_talk_good: the same account and person, the pair still connected, its AI's
        connection still there) and still within its time (TALK_OPEN_WITHIN unopened, TALK_GRACE since its window was
        last seen): the time it was made and last seen counted in real time across the restart."""
        hexdigest = re.compile(r"[0-9a-f]{64}")
        now_epoch, now = time.time(), time.monotonic()
        later = {row[0] for row in self._intros_waiting}
        for digest, account_id, intro_id, body in rows:
            if intro_id in later:  # its match waits for a simulated test person's listing: so does the link
                self._links_waiting.append((digest, account_id, intro_id, body))
                continue
            slot = self.seats.get(account_id)
            st = self.slots.get(slot)
            if not (st is not None and st.person is not None and isinstance(digest, str) and hexdigest.fullmatch(digest)
                    and isinstance(body, dict) and set(body) == {"intro", "grant", "made", "wid", "window", "seen"}
                    and body["intro"] == intro_id and intro_id in self.intros
                    and any(intro_id in mine.intro_ids for mine in st.listings)
                    and (body["grant"] is None or isinstance(body["grant"], str))
                    and type(body["made"]) in (int, float) and math.isfinite(body["made"])
                    and isinstance(body["wid"], str) and re.fullmatch(r"[A-Za-z0-9_-]{16}", body["wid"])
                    and (body["window"] is None or (isinstance(body["window"], str)
                                                    and hexdigest.fullmatch(body["window"])))
                    and (body["seen"] is None if body["window"] is None else
                         type(body["seen"]) in (int, float) and math.isfinite(body["seen"]))):
                continue
            seen = None if body["seen"] is None else now - max(0.0, now_epoch - body["seen"])
            self.chat_links[digest] = {"slot": slot, "account": account_id, "person": st.person.id, "intro": intro_id,
                                       "grant": body["grant"], "made": now - max(0.0, now_epoch - body["made"]),
                                       "generation": self.generation, "wid": body["wid"], "window": body["window"],
                                       "seen": seen, "made_epoch": body["made"], "seen_epoch": body["seen"]}
        self._talk_trim()

    def _slot_plain(self, st: _Slot) -> dict:
        """What a kept account's own phone holds besides its account facts and its listings, as plain data (the names
        in _SLOT_KEPT, its two chats with each entry's number, its listings' order, and the Warden's limits for it)."""
        out = {name: _plain(getattr(st, name)) for name in _SLOT_KEPT}
        # Never a turn half done (a tool call kept without its result breaks the model's record for good): a running
        # main or Your info turn is kept as its conversation was when it began; the person's message stays in the chat.
        for busy, name, start in (("main_busy", "main_conversation", "main_turn_start"),
                                  ("info_busy", "info_conversation", "info_turn_start")):
            if getattr(st, busy) and getattr(st, start, None) is not None:
                out[name] = _plain(getattr(st, name)[:getattr(st, start)])
        out["main_chat"], out["info_chat"] = _kept_chat(st.main_chat), _kept_chat(st.info_chat)
        out["badge_place_wish"] = _plain(getattr(st, "badge_place_wish", None))
        out["listing_order"] = [mine.id for mine in st.listings]
        out["warden"] = self.warden.kept_windows(st.person_id, [mine.id for mine in st.listings])
        return out

    def _listing_plain(self, mine: _Listing, index: dict = None) -> dict:
        """One listing of a kept account as plain data: the names in _LISTING_KEPT, its chat with each entry's number,
        and what the session holds about it alone (the questions put before its person, the questions it said no to,
        and from _kept_index: the questions let out to it as the audit reads them, pairs and questions with it held
        back, when it hit its daily limit and when its person asked for more)."""
        index = index if index is not None else self._kept_index()
        out = {name: _plain(getattr(mine, name)) for name in _LISTING_KEPT}
        if mine.agent_busy and mine.agent_turn_start is not None:  # never a turn half done
            out["agent_conversation"] = _plain(mine.agent_conversation[:mine.agent_turn_start])
        # A question about a simulated test person's listing waits after a restart until that listing is back
        # (_restore_waiting_followups): kept with the others meanwhile, and with what that listing showed when the
        # question was on the phone, so it comes back only while the listing shows the same.
        waiting = [f for lid, f, _ in getattr(self, "_followups_waiting", []) if lid == mine.id]
        if waiting:
            out["followups"] = _plain(list(mine.followups) + waiting)
        test_about = {f["about"]: self._test_shown(f["about"]) for f in mine.followups
                      if isinstance(f, dict) and f.get("about") in getattr(self, "test_people", {})}
        test_about.update({f["about"]: shown for lid, f, shown in getattr(self, "_followups_waiting", [])
                           if lid == mine.id})
        out["test_about"] = test_about
        out["chat"] = _kept_chat(mine.chat)
        out["asks_seen"] = _plain(self._asks_seen.get(mine.id)) if mine.id in self._asks_seen else None
        out["declined"] = sorted(about for lid, about in self.declined if lid == mine.id and isinstance(about, str))
        out["followups_out"] = _plain(index["followups"].get(mine.id, []))
        out["held_back"] = _plain(index["held_back"].get(mine.id, []))
        out["held_questions"] = _plain(index["held_questions"].get(mine.id, []))
        out["at_limit"] = self.at_limit.get(mine.id)
        out["more_asked"] = list(self.more_asked.get(mine.id, []))
        return out

    def persist_session(self, facts=()):
        """Everything this session keeps across a restart that changed since the last save, in one transaction
        (AccountStore.keep), for a session that keeps it (keeps_session), with the accounts' changed facts (facts:
        (account_id, facts, now), from persist_accounts), so an account's row and the board's record of it never part on
        a crash. A failed save is said on the server's error output and the same changes are tried again next time.
        Returns keep's answer about the facts ({} with nothing to keep), or None when nothing was kept. Lock held."""
        if not self.keeps_session or self.warden is not self._kept_warden:
            return None
        batch = self._kept_changes()
        batch["facts"] = list(facts)
        if not any(batch.values()):
            return {}
        try:
            written = self.store.keep(**batch)
        except StoreError as e:
            print(f"A change wasn't kept yet: {e}", file=sys.stderr, flush=True)
            return None
        self._kept_saved(batch)
        return written

    def delete_account(self, slot: str) -> None:
        """Delete this phone's account (lock held): its row, sessions, payment rows and its AIs' connections
        from the store at once (so their next call fails), and in the same step what Stripe is still owed for it queued
        (accounts.AccountStore.delete; payments.Payments.sweep does it, off the lock); every listing off the board
        through the Warden (a listing_withdrawn receipt each, in the public log); its number free again and its
        document held (doors.Doors.unbind); its messages, codes and log lines gone from memory. The people it was introduced to see
        that it deleted its account, and nothing more reaches it. What was sent (outputs) is kept until restart, for the leak
        audit."""
        st = self._slot(slot)
        if st.taken_over:
            raise DemoError("A simulated person's account can't be deleted.")
        account_id = self.account_of.get(slot)
        self._forget_badges(self._badge_account(slot, st))
        if self.store is not None and account_id is not None:
            self.store.delete(account_id, self._real_now(), usernames.HOLD_DAYS)
        start = len(self.warden.receipts)
        for mine in list(st.listings):
            if mine.id in self.board and st.person is not None:
                self.warden.withdraw(st.person, mine.id, self.board)
            self.gone.add(mine.id)
            for intro_id in mine.intro_ids:
                self.persona_typing.discard(intro_id)
        receipts = self._receipts_since(start)
        self.doors.unbind(st.door_key, st.id_key)
        st.deleted = True
        del self.slots[slot]
        self.seats.pop(account_id, None)
        self.account_of.pop(slot, None)
        self.events = [e for e in self.events if slot not in e["slots"]]
        for e in self.events:  # a Matchmaker run's pairs naming it (their lines carry pairs, not slots)
            if e.get("pairs") is not None and isinstance(e["payload"], list):
                kept = [(p, tags) for p, tags in zip(e["payload"], e["pairs"]) if slot not in tags]
                e["payload"], e["pairs"] = [p for p, _ in kept], [tags for _, tags in kept]
        self._event("in", "An account was deleted", "Its listings came off the board through the Warden.",
                    receipts=receipts, slots=[slot])

    def delete_kept(self, account_id: str) -> None:
        """Delete a kept account by its id (lock held): through delete_account if it is seated, else its row, and its
        keyed hashes freed."""
        slot = self.seats.get(account_id)
        if slot is not None and slot in self.slots:
            return self.delete_account(slot)
        row = self.store.get(account_id)
        self._forget_badges(account_id)
        self.store.delete(account_id, self._real_now(), usernames.HOLD_DAYS)
        if row is not None:
            self.doors.unbind(row["door_key"], row["id_key"])

    # -- the person's own AIs (oauth.py; SPEC §2, "Your own AI"; TRUST.md #110 to #115) ------------------------------
    # Every output of a connection goes through a Warden exit first and is kept in ai_replies for the leak audit (A19).

    def _ai_record(self, kind: str, reply, **more) -> None:
        self.ai_replies.append({"kind": kind, "reply": _ai_redacted(copy.deepcopy(reply)), **more})
        del self.ai_replies[:-500]

    def _host_names(self):
        return self.hosts() if callable(self.hosts) else None

    def _ai_told(self, account_id: str, check: str, line: str) -> None:
        """A connection made or ended: a receipt (the account only as a keyed hash inside it, never which AI) and a
        line in the account's main chat, now if a phone holds it, else the next time it is seated. Lock held."""
        self.warden.record_ai(check, self._staff_ref(account_id))
        receipt = self.warden.receipts[-1].to_dict()
        slot = self.seats.get(account_id)
        st = self.slots.get(slot) if slot is not None else None
        text = f"{line} on {self._day_words()}."
        if st is not None and st.person is not None:
            st.receipts.append(receipt)
            st.main_chat.append({"from": "agent", "text": text})
            return
        self.store.add_notice(account_id, receipt, text, self._real_now())

    def _ai_event(self, kind: str, grant: dict) -> None:
        """oauth.OAuth's token events, after the connection is gone (never called with the lock held): the person's
        phone told, and an account it left with no way back in put on the grace clock, never deleted at once."""
        lines = {"reused": ("ai_key_reused", f"An old key for {grant['label']} was used again, so Belong disconnected "
                                             "it. Connect it again if that was you"),
                 "unsigned": ("ai_renewal_unsigned", f"A renewal for {grant['label']} came without its company's "
                                                     "signature, so Belong disconnected it"),
                 "revoked": ("ai_revoked_by_ai", f"{grant['label']} disconnected itself")}
        if kind not in lines:
            return
        with self.lock:
            if self.store is None or self.store.get(grant["account_id"]) is None:
                return
            self._ai_told(grant["account_id"], *lines[kind])
            n = self.plan_numbers
            self.store.mark_unreachable(grant["account_id"], self._real_now(), n["session_days"],
                                        n["session_max_days"], self._host_names())
            self.changes += 1

    def ai_consent(self, pending) -> dict:
        """What Belong's consent page shows about the AI asking (oauth.OAuth.consent_view), as Warden.exit_ai_consent
        lets it out. DemoError if it doesn't. Lock held."""
        out = self.warden.exit_ai_consent(self.oauth.consent_view(pending))
        if out is None:
            raise DemoError("This AI can't connect to Belong.")
        self._ai_record("consent", out)
        return out

    def ai_approve(self, key, cookie, account_id: str) -> str:
        """The person pressed Connect on Belong's page, signed in as this account: the return to the AI with its code,
        as Warden.exit_ai_redirect lets it out, a receipt and a line in their main chat ("Connected Claude, by
        Anthropic"). DemoError otherwise. Lock held."""
        pending = self.oauth.pending(key, cookie)
        if pending is None:
            raise DemoError("This sign-in has expired. Start again from your AI.")
        view = self.oauth.consent_view(pending)
        try:
            url, label = self.oauth.approve(key, cookie, account_id)
        except PageError as e:
            raise DemoError(str(e))
        out = self.warden.exit_ai_redirect(url, pending.redirect_uri, pending.issuer)
        if out is None:
            raise DemoError("Belong couldn't finish connecting.")
        self._ai_record("redirect", out, redirect_uri=pending.redirect_uri, issuer=pending.issuer,
                        state=pending.state)
        line = f"Connected {label}" + (f", which calls itself {view['self_named']}" if view["self_named"] else "")
        self._ai_told(account_id, "ai_connected", line)
        self.changes += 1
        return out

    def ai_deny(self, key, cookie) -> str:
        """The person pressed Cancel: back to the AI with access_denied, as Warden.exit_ai_redirect lets it out."""
        pending = self.oauth.pending(key, cookie)
        if pending is None:
            raise DemoError("This sign-in has expired. Start again from your AI.")
        try:
            url = self.oauth.deny(key, cookie)
        except PageError as e:
            raise DemoError(str(e))
        out = self.warden.exit_ai_redirect(url, pending.redirect_uri, pending.issuer)
        if out is None:
            raise DemoError("Belong couldn't finish that.")
        self._ai_record("redirect", out, redirect_uri=pending.redirect_uri, issuer=pending.issuer,
                        state=pending.state)
        return out

    def ai_error_redirect(self, url: str, redirect_uri: str, issuer: str, state=None):
        """An authorize request refused back to a known AI's own address, as Warden.exit_ai_redirect lets it out (None:
        the refusal shows on Belong's own page instead). state: what the AI sent with its request, kept with the record
        for the audit (A19: the return carries it back exactly). Lock held."""
        out = self.warden.exit_ai_redirect(url, redirect_uri, issuer)
        if out is not None:
            self._ai_record("redirect", out, redirect_uri=redirect_uri, issuer=issuer, state=state)
        return out

    def ai_token(self, form: dict, issuer: str, peer=None) -> dict:
        """POST /oauth/token: the AI's code or renewal token swapped (oauth.OAuth.token, called without the lock: its
        token events take it; peer: the caller's address, for its rate limit), then the reply as Warden.exit_ai_token
        lets it out. OAuthError otherwise."""
        reply = self.oauth.token(form, issuer, peer)
        with self.lock:
            out = self.warden.exit_ai_token(reply)
            if out is None:
                raise OAuthError(500, "server_error")
            self._ai_record("token", out)
        return out

    def connected_ais(self, account_id) -> list:
        """The account's own connections for its own phone's Settings (Connected AIs): the handle Disconnect uses, the
        name the consent page gave it, its maker for a known AI, where its sign-in returns, and two days. As
        Warden.exit_connected_ais lets them out; [] if it doesn't. Never in phone_state, which other replies carry.
        Lock held."""
        if self.store is None or not isinstance(account_id, str):
            return []
        hosts = self._host_names()
        rows = [{"id": g["id"], "label": g["label"], "maker": g["maker"], "returns_to": g["redirect_host"],
                 "connected_on": g["created_on"], "last_used_on": g["last_used_on"]}
                for g in self.store.grants_of(account_id) if hosts is None or g["host"] in hosts]
        out = self.warden.exit_connected_ais(rows)
        if out is None:
            return []
        if out:
            self._ai_record("connected", out)
        return out

    def disconnect_ai(self, slot: str, grant_id) -> None:
        """Settings, Connected AIs, Disconnect: that connection of this phone's own account gone (its next call fails),
        a receipt and a line in the main chat. DemoError for a connection that isn't this account's. Lock held."""
        self._signed_up(slot)
        account_id = self.account_of.get(slot)
        if self.store is None or account_id is None:
            raise DemoError("Connected AIs need kept accounts.")
        grant = self.store.grant(grant_id) if isinstance(grant_id, str) else None
        if grant is None or grant["account_id"] != account_id or \
                self.store.revoke_grant(grant_id, account_id) is None:
            raise DemoError("No such connection.")
        self._ai_told(account_id, "ai_disconnected", f"Disconnected {grant['label']}")

    # -- the person's own AI acting for them (connected.py, mcp.py; SPEC §6.4; TRUST.md #107 to #109, #116) -----------
    # What only a connected AI does goes here; everything else it does is the phone's own action (actions.ACTIONS).

    SHOW_REQUEST_SECONDS = 30 * 60  # a sensitive detail the AI asked to show waits this long for the person's tap
    AI_SHOWN_SECONDS = 24 * 3600  # a value the AI made shown is checked in its messages this long (Warden.exit_ai_text)

    def ai_now(self) -> str:
        """Real time, as the doors and plans read it (the compute puzzle's expiry)."""
        return self._real_now()

    def _ai_made_shown(self, slot: str, st: _Slot, mine: _Listing, keys, label: str) -> None:
        """Details the person's AI made shown: a receipt and a line in that listing's chat in the agent's color, and
        their values remembered for a day, so the AI can't make a detail shown and then send it to someone
        (Warden.exit_ai_text). Lock held."""
        fields = {f["key"]: f for f in (mine.draft or {}).get("fields", [])}
        for key in keys:
            f = fields.get(key)
            self.warden.record_ai("ai_made_shown", self._staff_ref(self.account_of.get(slot, st.person_id)))
            st.receipts.append(self.warden.receipts[-1].to_dict())
            name = f.get("label") if f and f.get("label") else agent.label_for(key)
            now = time.time()
            mine.chat.append({"from": "agent", "text": f"{label} made “{name}” shown.", "via": label,
                              "made_shown": key, "made_shown_at": now})
            value = f.get("value") if f else None
            st.ai_shown = [(v, t) for v, t in st.ai_shown if now - t < self.AI_SHOWN_SECONDS]
            st.ai_shown += [(v, now) for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]

    def ai_recent_shown(self, slot: str) -> list:
        """The values the person's AI made shown in the last day without their tap (Warden.exit_ai_text). Lock held."""
        st = self._signed_up(slot)
        now = time.time()
        st.ai_shown = [(v, t) for v, t in st.ai_shown if now - t < self.AI_SHOWN_SECONDS]
        return [v for v, _ in st.ai_shown]

    def _show_requests(self, mine: _Listing) -> list:
        now = time.time()
        mine.show_requests = {k: t for k, t in mine.show_requests.items() if t > now}
        fields = {f["key"]: f for f in (mine.draft or {}).get("fields", [])}
        return [{"key": k, "label": (fields.get(k) or {}).get("label") or agent.label_for(k)}
                for k in sorted(mine.show_requests) if k in fields]

    def ai_request_shown(self, slot: str, listing_id, visibility, label: str) -> list:
        """The person's AI sets details shown or hidden on a listing (the editor's path, set_visibility). Hiding, and
        showing a detail that isn't sensitive, apply at once, and each detail it makes shown leaves a receipt and a
        line in the listing's chat. A sensitive detail is never shown by the AI: it waits for the person's own tap on
        their phone (confirm_shown), for 30 minutes. Returns the sensitive keys left waiting. Lock held."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if not isinstance(visibility, dict) or not visibility:
            raise DemoError("Nothing to change.")
        fields = {f["key"]: f for f in (mine.draft or {}).get("fields", [])}
        now_shown = {k for k, f in fields.items() if f.get("visibility") == SHOWN}
        asked, waiting = {}, []
        for key, vis in visibility.items():
            spec = FIELD_REGISTRY.get(key) if isinstance(key, str) else None
            if spec is not None and spec.sensitive and vis == SHOWN:
                if key in fields and key not in now_shown:
                    mine.show_requests[key] = time.time() + self.SHOW_REQUEST_SECONDS
                    waiting.append(key)
                continue
            asked[key] = vis
        if asked:
            self.set_visibility(slot, mine.id, asked)
        after = {f["key"] for f in (mine.draft or {}).get("fields", []) if f.get("visibility") == SHOWN}
        made = sorted((after - now_shown) & set(asked))
        if made:
            self._ai_made_shown(slot, st, mine, made, label)
        return waiting

    def confirm_shown(self, slot: str, listing_id, key, yes) -> None:
        """The person's own tap on their phone for a sensitive detail their AI asked to show: "Show it" shows it
        through the editor's own confirmation (set_visibility with confirmed); "Not now" lets the request go. Lock
        held."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        live = {r["key"] for r in self._show_requests(mine)}
        if not isinstance(key, str) or key not in live:
            raise DemoError("Nothing to change.")
        del mine.show_requests[key]
        if yes is True:
            self.set_visibility(slot, mine.id, {key: SHOWN}, [key])

    def _ai_list_problems(self, draft: dict) -> list:
        """One name, one meaning for a connected AI's save, worded as the phone words it: an open detail whose name the
        shared list holds in another sense gets "Use another name", never the list's own compare or steps (phones never
        get the list, and the AI gets what the phone gets). Built only when the draft has an open detail."""
        rows = [f for f in draft.get("fields", []) if is_detail_key(f.get("key", "")) and f.get("name")]
        if not rows:
            return []
        listed = self.details_in_use()
        return [f"Use another name for the detail “{r['name']}”: other people's agents use that name another "
                "way." for r in rows if listed_name_problems([r], listed)]

    def ai_save_listing(self, slot: str, listing_id, args, person_message, label: str, pay=None, remove=()) -> dict:
        """The person's AI saves a listing as their own agent: its update_listing call, merged onto the listing as it is
        (ai_merge: it changes only the details it names, and removes only those in remove), goes through build_draft,
        held to every rule a model agent's save is (the person's own words in person_message count as theirs for the
        must rule; a sensitive detail is never shown by it, only asked for: ai_request_shown). Without listing_id a new
        listing is started, only once the save passes. No allowance is charged and nothing is held for a paused
        allowance: plans don't limit the person's own AI. Returns {"listing_id", "problems"} (problems as the AI is told
        them; nothing changed then). Lock held."""
        st = self._signed_up(slot)
        if self.ai_audit:  # the account's view before this save, for the audit of what the reply says it removed (A20)
            self._ai_before[slot] = copy.deepcopy(self.phone_state(slot, effects=False))
        mine = st.listing(listing_id) if listing_id else None
        if mine is not None and mine.agent_busy:
            raise DemoError("Your agent is still replying. Try again once it has.")
        message = strip_invisible(person_message).strip() if isinstance(person_message, str) else ""
        if not message:
            raise DemoError("Say in a few words what the person asked for.")
        if not isinstance(args, dict):
            raise DemoError("That isn't a listing Belong can save.")
        if remove and mine is None:
            return {"listing_id": None, "problems": [AI_REMOVE_NEW]}
        args = {**_without_invisible(args), "separate_listing": False}
        own_fields = list(args.get("fields") or []) if isinstance(args.get("fields"), list) else []  # as the AI sent them
        current = ({**self._without_guesses(mine), "choices": dict(mine.choices)}
                   if mine is not None and (mine.draft or mine.choices) else None)
        args, problems, kept = ai_merge(args, current, remove)
        if problems:
            return {"listing_id": mine.id if mine is not None else None, "problems": problems}
        said = {"listing": (self._said(mine) if mine is not None else []) + [message], "separate": [message],
                "answers": self._answers(mine) if mine is not None else {}}
        draft, problems, _ = build_draft(args, st.name, st.person.age_band, current, None, said=said,
                                         gender=st.person.gender if st.person else "")
        if not problems:
            problems = self._ai_list_problems(draft)
        if problems:
            return {"listing_id": mine.id if mine is not None else None, "problems": problems}
        # A sensitive detail the person showed with their own tap, carried over untouched (ai_merge), stays shown:
        # build_draft hides any sensitive detail a call gives as shown, since only the person may show one.
        was = {f.get("key"): f.get("visibility") for f in (current or {}).get("fields", [])}
        for f in draft.get("fields", []):
            if f.get("key") in kept and f.get("sensitive") and was.get(f["key"]) == SHOWN:
                f["visibility"] = SHOWN
        if mine is None:
            if pay is not None:
                pay()  # a new listing from an AI Belong doesn't know: its compute puzzle (connected.py), only now
            mine = st.listing(self.new_listing(slot))
            mine.origin = "ai"  # made by their own AI (TRUST.md #133)
        before = {f["key"]: f.get("visibility") for f in (mine.draft or {}).get("fields", [])}
        # Each value as it stood before, by key, and every value that was hidden anywhere on this listing: a hidden
        # value saved again under another name, shown, is made shown all the same (open details aren't carried over).
        values_of = lambda v: {canonical(x) for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x}
        before_values = {f["key"]: values_of(f.get("value")) for f in (mine.draft or {}).get("fields", [])}
        hidden_before = set().union(*(values_of(f.get("value")) for f in (mine.draft or {}).get("fields", [])
                                      if f.get("visibility") == HIDDEN))
        suggested_before = {(x["key"], canonical(x["value"])) for x in self._info_pending(st)}
        mine.chat.append({"from": "me", "text": message, "via": label})
        kept_ideally = draft.get(KEPT_IDEALLY, [])
        draft = {k: v for k, v in draft.items() if k not in ("earlier", KEPT_IDEALLY)}
        asked_shown = {f.get("key") for f in own_fields if isinstance(f, dict) and f.get("visibility") == SHOWN}
        agent.carry_over(draft, self._without_guesses(mine), mine.choices)
        agent.withhold_country(draft)
        mine.draft = self._account(st, mine, draft)
        self._keep_about_me(mine, draft)
        self._note_ideally(mine, kept_ideally, len(self._said(mine)))
        mine.provisional, mine.offers = set(), []
        fields = {f["key"]: f for f in mine.draft.get("fields", [])}
        for key in sorted(asked_shown):
            spec = FIELD_REGISTRY.get(key) if isinstance(key, str) else None
            if spec is not None and spec.sensitive and key in fields and fields[key].get("visibility") != SHOWN:
                mine.show_requests[key] = time.time() + self.SHOW_REQUEST_SECONDS
        made = sorted(k for k, f in fields.items() if f.get("visibility") == SHOWN and (
            before.get(k) == HIDDEN or (k not in before and FIELD_REGISTRY.get(k) is not None
                                        and FIELD_REGISTRY[k].default == HIDDEN)
            or (values_of(f.get("value")) - (before_values.get(k, set()) if before.get(k) == SHOWN else set()))
            & hidden_before))
        # What this save suggested for their info, told in the same fixed words as a listing's agent (_suggested_line).
        suggested = self._suggested_line([x for x in self._info_pending(st)
                                          if (x["key"], canonical(x["value"])) not in suggested_before])
        mine.chat.append({"from": "agent", "text": " ".join(w for w in (f"{label} updated your listing.", suggested) if w),
                          "draft_updated": True, "via": label})
        if made:
            self._ai_made_shown(slot, st, mine, made, label)
        return {"listing_id": mine.id, "problems": []}

    def ai_audit_call(self, account_id: str, tool: str, args, result) -> None:
        """mcp.handle's audit hook, for the leak audit only (leaks A20; set when ai_audit is, in tests and the
        simulation, never on the live server): a connected AI's tool call and its result as it went, beside the
        account's own phone view, built here (not by connected.py) from the account the checked token named."""
        if not self.ai_audit:
            return
        with self.lock:
            slot = self.seat(account_id)
            view = self.phone_state(slot, effects=False) if slot is not None else None
            before = self._ai_before.pop(slot, None) if tool == "save_listing" else None
            self.ai_calls.append({"account": account_id, "tool": tool, "args": copy.deepcopy(args),
                                  "result": copy.deepcopy(result), "view": copy.deepcopy(view), "at": time.time(),
                                  "before": before})
            del self.ai_calls[:-500]

    def ai_blocked(self, slot: str, what: str) -> None:
        """A connected AI's reply or message the Warden held back: a line in the presenter's log, counts only."""
        self._event("blocked", "A reply to a connected AI was held back", what, slots=[slot] if slot else [])

    def _day_words(self, day: str = None) -> str:
        d = datetime.fromisoformat((day or self._real_now()).rstrip("Z"))
        return f"{d.day} {d.strftime('%b')}"

    def username_answer(self, username, account_id: str = None) -> str:
        """The availability check's answer (server.username_check): "available", "not_available" or "invalid" (the
        shape alone, which the page knows). Taken, held back, reserved, id-shaped and not allowed all read
        "not_available"; the store's lookups run first, whatever the name, so the answer takes the same time."""
        shaped = usernames.shape_ok(username)
        free = True
        if self.store is not None:
            free = self.store.username_free(usernames.key(username) if shaped else "-", self._real_now(), account_id)
        if not shaped:
            return "invalid"
        return "available" if free and not usernames.problems(username) else "not_available"

    def set_username(self, slot: str, username) -> None:
        """A kept account's own username, chosen or changed in Settings (or on the one-time step for an account made
        before usernames): usernames.problems, then free, at most one change in usernames.CHANGE_DAYS (the first pick,
        and taking back their own held-back name, aren't changes), the old name held back for usernames.HOLD_DAYS
        (AccountStore.set_username). A change is said in their main chat, with the day; nothing else records it (no
        receipt: nothing anyone else sees changes). The username is never kept on the slot."""
        st = self._signed_up(slot)
        account_id = self.account_of.get(slot)
        if st.taken_over:
            raise DemoError("Simulated people have no username.")
        if self.store is None or account_id is None:
            raise DemoError("Usernames need kept accounts, which this server doesn't keep.")
        if not isinstance(username, str):
            raise DemoError(usernames.SHAPE)
        problems = usernames.problems(username)  # whether it is free: the store, after the change limit
        if problems:
            raise DemoError(problems[0])
        try:
            how = self.store.set_username(account_id, username, self._real_now(), usernames.CHANGE_DAYS,
                                          usernames.HOLD_DAYS)
        except TooSoon as e:
            raise DemoError(f"You can change your username again on {self._day_words(e.next_day)}.")
        except UsernameTaken:
            raise DemoError(usernames.NOT_AVAILABLE)
        if how in ("changed", "taken_back"):
            st.main_chat.append({"from": "agent", "text": f"Your username changed on {self._day_words()}."})

    def release(self, account_id: str) -> bool:
        """After a sign-out: an account nobody can sign back into (no live session, no Google, no live connection of an
        AI) is deleted. Whether it was. Lock held."""
        n = self.plan_numbers
        if self.store is None or self.store.reachable(account_id, self._real_now(), n["session_days"],
                                                      n["session_max_days"], self._host_names()):
            return False
        self.delete_kept(account_id)
        return True

    def purge_accounts(self) -> int:
        """Expired sessions gone, and every kept account nobody can sign back into deleted (the same path as Delete
        account). How many were. Lock held."""
        if self.store is None:
            return 0
        n = self.plan_numbers
        ids = self.store.purge(self._real_now(), n["session_days"], n["session_max_days"], self._host_names())
        for account_id in ids:
            self.delete_kept(account_id)
        return len(ids)

    def holds_take_over(self, slot: str, token) -> bool:
        """Is this the browser that took this simulated person over (the hash of its take-over token)?"""
        held = self.take_overs.get(slot)
        st = self.slots.get(slot)
        return held is not None and st is not None and st.taken_over and isinstance(token, str) and \
            hmac.compare_digest(held, hashlib.sha256(token.encode()).hexdigest())

    def blank_phone(self, label: str) -> dict:
        """The title screen for a label with no account in this browser: an empty phone, nobody's."""
        return self._phone_view(_Slot(label), label)

    def deleted_listing(self, listing_id: str) -> bool:
        return listing_id in self.gone

    @staticmethod
    def _account(st: _Slot, mine: _Listing, draft):
        """Their gender from the ID check on this draft wherever it carries the gender detail, never what an agent wrote
        (agent.fill_account_gender), shown or hidden as they chose it for this listing. Returns the draft."""
        return agent.fill_account_gender(draft, st.person.gender if st.person else "", mine.choices.get("gender"))

    @staticmethod
    def _gender_kw(llm, st: _Slot) -> dict:
        """Their gender for a model agent that takes it (agent_llm.who_line: known, never asked); an agent of its own
        that doesn't still has it put on its drafts (_account)."""
        if llm is None or st.person is None or "gender" not in inspect.signature(llm.respond).parameters:
            return {}
        return {"gender": st.person.gender}

    def update_profile(self, slot: str, name: str) -> None:
        """Change the first name shown on all of this person's listings. Live listings are
        re-checked by the Warden. The age band comes from the ID check and can't change. A live listing the
        Warden refuses keeps the name it shows, and the person is told why (DemoError, after the others are done):
        the phone never shows a change the Warden doesn't hold."""
        st = self._signed_up(slot)
        name = (name or "").strip()[:30]
        if not name:
            raise DemoError("Please enter your first name.")
        if name != st.name:
            self._name_holds(name)
        st.name = name
        self.warden.account_first_name(st.person.id, name)
        refused = []
        for mine in st.listings:
            if mine.draft:
                mine.draft = {**mine.draft, "fields": [{**f, "value": name} if f["key"] == "first_name" else f
                                                       for f in mine.draft["fields"]]}
            if mine.id in self.board:
                current = self.board.listing(mine.id)
                fields = tuple(replace(f, value=name) if f.key == "first_name" else f for f in current.fields)
                start = len(self.warden.receipts)
                result = self.warden.admit(st.person, replace(current, fields=fields, updated_at=self.clock.now(),
                                                              version=current.version + 1), self.board)
                if result.accepted:
                    self._refresh_intros(mine.id)
                else:
                    refused.append(result)
                self._event("in" if result.accepted else "blocked", f"{name} updated their profile",
                            "Re-checked by the Warden like any update." if result.accepted else "; ".join(result.problems),
                            receipts=self._receipts_since(start, slot), slots=[slot])
        if refused:
            raise DemoError(f"Your name is changed, but {len(refused)} live listing(s) still show the one before: "
                            + self._refusal(refused[0]))

    def _knows(self, intro, listing_id: str) -> bool:
        """Does this listing's person know of this introduction: yes, unless it's a close match for the other person
        that hasn't been passed on to them (one-way: until its recipient says yes and the Warden lets it on, _record,
        nothing on this person's phone changes, not even the receipts of the Warden's checks on it). _listing_state
        shows it by the same rule."""
        return not intro.one_way_to or intro.one_way_to == listing_id or intro.intro_id in self.close_passed

    def _refresh_intros(self, listing_id: str) -> None:
        """After a listing changes, the Warden reissues its introductions so the other person
        sees its current shown details (a new name, say) and nothing since hidden. That includes an
        introduction whose other listing was deleted: the Warden's reduced reissue is stored, so no
        introduction kept here holds something since hidden, whoever left first."""
        for intro_id, intro in list(self.intros.items()):
            if listing_id not in (intro.person_a, intro.person_b):
                continue
            start = len(self.warden.receipts)
            new = self.warden.refresh_introduction(intro_id, self.intro_reasons.get(intro_id, []), self.board)
            receipts = self._receipts_since(start)
            for side in (intro.person_a, intro.person_b):
                s = self._slot_of(side)
                if s and self._knows(intro, side):
                    self.slots[s].receipts += self._for_phone(receipts)
            if new is not None:
                self.intros[intro_id] = new

    # -- listings --------------------------------------------------------------------

    @staticmethod
    def _clean_prefs(prefs, current=None) -> dict:
        """A listing's choices (PREFS): only a plain true turns one on; one not sent keeps what it was (current), so a
        caller that changes one choice never turns another off by leaving it out."""
        prefs = prefs if isinstance(prefs, dict) else {}
        current = current or {}
        return {k: prefs[k] is True if k in prefs else current.get(k) is True for k in PREFS}

    def set_settings(self, slot: str, settings) -> None:
        """The person's account settings, all off until they turn one on: "always include close matches" (a new listing
        starts with close matches and questions both on, the one switch the app has for them; on a listing made before,
        where Belong would ask whether to include them, it turns both on by itself and says so: _close_by_setting) and
        "always verified people only" (a new listing's verified people only starts on). "always_questions" is kept in
        the stored settings, always equal to "always_close": nothing reads it on its own. They never change a listing's choices once it has any of its own (it was written to, or its
        choices were set on it), and the Warden enforces each listing's own choices whatever they say. Only a plain true
        turns one on."""
        st = self._signed_up(slot)
        settings = settings if isinstance(settings, dict) else {}
        before = st.settings.get("always_verified") is True
        st.settings = {k: settings.get(k) is True for k in SETTINGS}
        st.settings["always_questions"] = st.settings["always_close"]  # one switch: close matches and questions
        if not self.verify_on:  # while the ID check is off, nothing offers this one: it stays as it was, unused
            st.settings["always_verified"] = before
        for listing in st.listings:
            # Just started, nothing said yet and no choice set on it: it starts from the settings as they are now.
            if self._untouched(listing) and not listing.own_prefs:
                listing.prefs = self._starting_prefs(st)
        self._event("in", f"{st.name} changed their settings",
                    f"Always include close matches {'on' if st.settings['always_close'] else 'off'}"
                    + (f", always verified people only {'on' if st.settings['always_verified'] else 'off'}"
                       if self.verify_on else "") + ". They set a listing's own choices, which the Warden enforces.",
                    slots=[slot])

    def set_avatar(self, slot: str, style) -> None:
        """The person's profile icon's style (SPEC §3, Settings; TRUST.md #138): one of the fixed AVATAR_STYLES, anything
        else refused with nothing changed. Kept with their account's settings (never one of the switches, which it leaves
        as they are), shown only on their own phone and pages; never on the board, a listing, a match, another phone, an
        agent or a connected AI's tools. Lock held."""
        st = self._signed_up(slot)
        if not isinstance(style, str) or style not in AVATAR_STYLES:
            raise DemoError("That isn't one of the profile icon's styles.")
        st.avatar = style
        self._event("in", f"{st.name} changed their profile icon", "Kept on their account, shown only to them.",
                    slots=[slot])

    def set_tab(self, slot: str, settings) -> None:
        """What the person's Belong tab offers beyond their listings (SPEC §6.1): suggestions (on until they turn them
        off) and opportunities (off until they turn them on). Only a plain true turns one on; a key not sent keeps
        what it was. Their own choice, about their own phone: nothing reaches anyone else."""
        st = self._signed_up(slot)
        settings = settings if isinstance(settings, dict) else {}
        was_on = st.tab["opportunities"]
        st.tab = {k: settings[k] is True if k in settings else st.tab[k] for k in TAB_SETTINGS}
        if not st.tab["opportunities"]:
            st.opportunities = (None, [])
            st.opps_turned_off = st.opps_turned_off or was_on  # off after on: never asked about them again
        elif st.asking is not None:
            self._asked_answered(st)  # turned on another way: that is their yes
        self._event("in", f"{st.name} changed their suggestions or opportunities",
                    f"Suggestions {'on' if st.tab['suggestions'] else 'off'}, opportunities "
                    f"{'on' if st.tab['opportunities'] else 'off'}.", slots=[slot])

    def new_listing(self, slot: str) -> str:
        """Start another listing, alongside the person's others, of any kind. It gets its own chat.
        Questions start as the person's settings say (off unless they chose always); close matches start off, and
        Belong offers them once if no match turns up (or, if their settings say always, turns them on then)."""
        st = self._signed_up(slot)
        # An untouched draft is reused rather than piling up empty listings.
        empty = next((l for l in st.listings if self._untouched(l)), None)
        if empty is not None:
            if not empty.own_prefs:
                empty.prefs = self._starting_prefs(st)
            st.current = empty.id
            return empty.id
        # Past every number this person has used, deleted listings included: a deleted listing's id never comes
        # back (the Warden refuses it, warden.listing_id_problem), so its introductions stay with it.
        n = max([st.last_n] + [l.n for l in st.listings]) + 1
        st.last_n = n
        listing = _Listing(slot, n, self._listing_id(st, n))
        listing.chat = [{"from": "agent", "text": f"Hi {st.name}, I'm your agent. I work only for you, and nothing is "
                                                  "shared without your OK. Tell me what you're looking for, in your own words."
                         if not st.listings else "What else are you looking for? I'll keep this listing separate "
                                                 "from your others, with its own details."}]
        listing.prefs = self._starting_prefs(st)
        st.listings.append(listing)
        st.current = listing.id
        return listing.id

    def _starting_prefs(self, st: _Slot) -> dict:
        """A new listing's choices, from the person's settings: close matches and questions together, on only with
        "always include close matches" (the app's one switch for both; the Warden still enforces each on its own), and
        verified people only as they chose (never while the ID check is off: switches.py)."""
        both = st.settings["always_close"] is True
        return {"notify_close": both, "notify_questions": both,
                "verified_only": st.settings["always_verified"] and self.verify_on}

    def set_active(self, slot: str, listing_id: str, active) -> None:
        """Pause or resume a live listing. Paused, it isn't matched: no new introductions or
        questions (the Matchmaker skips it and the Warden refuses them). Existing matches stay."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.id not in self.board:
            raise DemoError("Only a live listing can be paused.")
        current = self.board.listing(mine.id)
        updated = replace(current, active=active is True, updated_at=self.clock.now(), version=current.version + 1)
        start = len(self.warden.receipts)
        result = self.warden.admit(st.person, updated, self.board)
        if result.accepted and not updated.active:
            mine.followups = []
        self._event("in" if result.accepted else "blocked", f"{st.name} {'resumed' if updated.active else 'paused'} a listing",
                    ("Paused listings aren't matched." if not updated.active else "Matching again.") if result.accepted
                    else "; ".join(result.problems), receipts=self._receipts_since(start, slot), slots=[slot])
        if not result.accepted:
            raise DemoError(f"That listing couldn't be {'resumed' if updated.active else 'paused'}: "
                            + self._refusal(result))

    def more_matches(self, slot: str, listing_id: str) -> None:
        """The person asks for more matches on one of their live listings: the Warden lets that listing have another
        APPROACH_LIMIT introductions over the next 24 hours (Warden.more_introductions), best fit first as always. Pairs
        held back at its limit are tried again at the next run."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.id not in self.board:
            raise DemoError("Only a live listing can get more matches.")
        start = len(self.warden.receipts)
        if not self.warden.more_introductions(st.person, mine.id, self.board):
            raise DemoError("That listing can't get more matches.")
        self.more_asked.setdefault(mine.id, []).append(self.clock.now())
        self.at_limit.pop(mine.id, None)
        for pair, held in list(self.held_back.items()):
            if mine.id in pair and "approach_limit" in held[1]:
                del self.held_back[pair]
        self._event("in", f"{st.name} asked for more matches", "", receipts=self._receipts_since(start, slot),
                    slots=[slot])

    def delete_listing(self, slot: str, listing_id: str) -> None:
        """Delete a listing: off the board (the Warden withdraws it) and gone from the person's list. What only its own
        chat said about them (its about_me) goes with it: its suggestions for their info are no longer offered
        (_info_pending), and nothing of it was ever in their info unless they added it, which stays theirs."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        start = len(self.warden.receipts)
        if mine.id in self.board:
            if not self.warden.withdraw(st.person, mine.id, self.board):
                raise DemoError("That listing couldn't be deleted.")
            # Its matches issued again now (the Warden's reissue with one listing gone), so the other person sees now
            # what they would see after a restart (Warden.restore_introduction reissues the same way), never one view
            # before and another after.
            self._refresh_intros(mine.id)
        st.listings.remove(mine)
        if mine.about_me or mine.about_me_hidden:
            st.info_rev += 1  # its suggestions for their info go with it
        st.current = st.listings[-1].id if st.listings else None
        self._event("in", f"{st.name} deleted a listing", "It's off the board and won't be matched again.",
                    receipts=self._receipts_since(start, slot), slots=[slot])

    @staticmethod
    def _forget_gone_turns(st: _Slot) -> None:
        """The main agent's record of its chat (main_conversation) loses each finished turn whose every listing it acted
        on (started, or passed a message to) has since been deleted: what the person asked for there, its calls and their
        results, so a deleted listing's request never comes back into a later reply or a new listing's request. Run at
        the start of a main turn, never while one is in flight; a whole turn goes (from their message to its last
        entry), so the record stays well formed, and a turn that also acted on a listing still theirs stays."""
        live = {l.id for l in st.listings}
        kept, cut = [], 0
        for start, end, ids in st.main_turns:
            start, end = start - cut, end - cut
            if ids.isdisjoint(live):
                del st.main_conversation[start:end]
                cut += end - start
            else:
                kept.append((start, end, ids))
        st.main_turns = kept

    def set_prefs(self, slot: str, listing_id: str, prefs, why: str = "", start: int = None) -> None:
        """Change a listing's choices: its notification choices and verified people only (PREFS; one not sent keeps
        what it was). A live listing is re-checked with them. why: for the presenter's log, when the change isn't the
        person's own tap (their settings did it); start: receipts from there on go with it (the Warden's check that let
        it happen)."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        chosen = self._clean_prefs(prefs, mine.prefs)
        if not self.verify_on:  # verified people only is never on while the ID check is off (switches.py)
            chosen["verified_only"] = False
        badge = self._chosen_badge(st, mine, prefs)
        if mine.id in self.board:
            current = self.board.listing(mine.id)
            updated = replace(current, updated_at=self.clock.now(), version=current.version + 1,
                              holders_only=self._token_of(badge), **chosen)
            start = len(self.warden.receipts) if start is None else start
            result = self.warden.admit(st.person, updated, self.board)
            if result.accepted:
                self._refresh_intros(mine.id)
            said = (f"Close matches {'on' if chosen['notify_close'] else 'off'}, questions "
                    f"{'on' if chosen['notify_questions'] else 'off'}, verified people only "
                    f"{'on' if chosen['verified_only'] else 'off'}.")
            self._event("in" if result.accepted else "blocked",
                        f"Close matches for {st.name}, by their settings" if why
                        else f"{st.name} changed their notification choices",
                        (f"{why} {said}" if why else said) if result.accepted else "; ".join(result.problems),
                        receipts=self._receipts_since(start, slot), slots=[slot])
            if not result.accepted:  # the phone keeps showing what the Warden holds
                raise DemoError("Your notification choices couldn't be changed: " + self._refusal(result))
        mine.prefs, mine.own_prefs, mine.badge = chosen, True, badge
        self._drop_moot_questions(mine)

    # -- private badges (badges.py; SPEC §2, "Badges", §5 holders only) -------------------------------------------------

    def _badge_account(self, slot: str, st: _Slot = None):
        """Who a phone's person is to the badge book: their kept account's id, or without a store "s|" and their person
        id. None for a simulated person taken over (their badges are the simulation's)."""
        st = st or self.slots.get(slot)
        if st is None or st.taken_over:
            return None
        return self.account_of.get(slot) or f"s|{st.person_id}"

    def _token_of(self, number) -> str:
        """The board token of a badge number for this board ("" for none), remembered so a person's own phone can name
        their own badges."""
        if number is None:
            return ""
        t = self._seeded_token if number == self._seeded_number else badge_token(self._badge_key, number)
        self._badge_of_token[t] = number
        return t

    def _held_of(self, account) -> tuple:
        """Person.held for an account: its badges that count for matching, as sorted (token, since_day) pairs."""
        if account is None:
            return ()
        return tuple(sorted((self._token_of(n), day) for n, day in self.badges.held_by(account)))

    def _chosen_badge(self, st: _Slot, mine: _Listing, prefs):
        """The badge a listing requires after this change of its choices: prefs["holders_only"] a number of one of the
        person's own badges that counts now (else refused), None for anyone, or, not sent, what it was. An unchanged
        requirement they no longer hold is kept (it matches no one until they hold it again)."""
        if not isinstance(prefs, dict) or "holders_only" not in prefs:
            return mine.badge
        number = prefs["holders_only"]
        if number is None:
            return None
        if number == mine.badge:
            return number
        held = {n for n, _ in self.badges.held_by(self._badge_account(st.slot, st))} \
            if self._badge_account(st.slot, st) is not None else set()
        tokens = st.person.held_tokens() if st.person is not None else frozenset()
        if not isinstance(number, int) or isinstance(number, bool) or number not in held \
                or self._token_of(number) not in tokens:
            raise DemoError("You don't hold that badge.")
        return number

    def _badge_lost(self, mine: _Listing) -> bool:
        """Does this listing ask for a badge its person no longer holds (then it matches no one)?"""
        if mine.badge is None:
            return False
        st = next((x for x in self.slots.values() if mine in x.listings), None)
        return st is None or st.person is None or self._token_of(mine.badge) not in st.person.held_tokens()

    def _badge_holder(self, slot: str) -> tuple:
        """(the phone's slot state, its account to the badge book) for an action of a holder's own."""
        st = self._signed_up(slot)
        account = self._badge_account(slot, st)
        if account is None:
            raise DemoError("A simulated person's badges can't be changed.")
        if st.front == "channel":
            raise DemoError("Badges need Belong's app for now.")
        return st, account

    def badge_preview(self, slot: str, code, address=None) -> dict:
        """What the accept screen shows for an invite code (badges.BadgeBook.preview), for this phone alone, as the
        Warden lets it out (exit_badge_offer): on the phone's state as "badges"."offer" until they accept or decline.
        Nothing is recorded about it, in the log or anywhere else."""
        st, account = self._badge_holder(slot)
        st.badge_offer = None
        try:
            offer = self.badges.preview(code, account, self._real_now(), address)
        except BadgeError as e:
            raise DemoError(str(e))
        shown = self.warden.exit_badge_offer(offer)
        if shown is None:
            raise DemoError("That code doesn't work.")
        self._badge_reply("offer", shown)
        st.badge_offer = shown
        return shown

    def badge_decline(self, slot: str) -> None:
        """Decline the badge on the accept screen: it goes from the phone, and nothing is recorded."""
        st = self._signed_up(slot)
        st.badge_offer = None

    def badge_accept(self, slot: str, code, address=None) -> int:
        """Accept the badge an invite code offers: it counts for this person's listings from the next batch (within
        badges.TICK_MINUTES), never at once. Its number."""
        st, account = self._badge_holder(slot)
        try:
            number = self.badges.accept(code, account, self._real_now(), address)
        except BadgeError as e:
            raise DemoError(str(e))
        st.badge_offer = None
        return number

    def badge_leave(self, slot: str, number) -> None:
        st, account = self._badge_holder(slot)
        try:
            self.badges.leave(number, account)
        except BadgeError as e:
            raise DemoError(str(e))

    def badge_confirm(self, slot: str, number) -> None:
        st, account = self._badge_holder(slot)
        try:
            self.badges.confirm(number, account)
        except BadgeError as e:
            raise DemoError(str(e))

    def badges_of(self, slot: str) -> list:
        """This phone's own badges (badges.BadgeBook.holdings_of), for its own phone only."""
        st = self._signed_up(slot)
        account = self._badge_account(slot, st)
        return self.badges.holdings_of(account) if account is not None else []

    def _badge_seen(self, st: _Slot, account) -> list:
        """The person's own holdings now."""
        return self.badges.holdings_of(account) if account is not None else []

    def _held_line(self, mine: _Listing, intro) -> list | None:
        """The "you both hold it" line of a match (TRUST.md #97): None unless the introduction was first issued under a
        holders-only requirement (its sealed held_pair); else the badges of it this viewer holds live now, each as
        {number, name} in the wording they confirmed, from their own holdings alone. A holding that is paused, leaving
        or gone gives no number or name (an empty list: the line only says it was a holders-only listing). Never a
        board token, and never read from the other person's holdings."""
        if not intro.held_pair:
            return None
        st = next((x for x in self.slots.values() if mine in x.listings), None)
        account = self._badge_account(st.slot, st) if st is not None and st.person is not None else None
        if account is None or st.front == "channel":
            return []
        # Live, and in the wording they agreed to: an issuer's edit is new wording at once, before the daily update
        # pauses the holding, so a holding of an older version gives no name either.
        live = {h["number"]: h["name"] for h in self._badge_seen(st, account) if h["state"] == "live"
                and (self.badges._badge(h["number"]) or {"version": None})["version"] == h["version"]}
        numbers = sorted({self._badge_of_token.get(t) for t in intro.held_pair} - {None})
        return [{"number": n, "name": live[n]} for n in numbers if n in live]

    def _badge_phone(self, st: _Slot, slot: str) -> dict:
        """What a phone shows of its own person's badges, theirs alone: each they hold (number, name, issuer name,
        description and state: "pending" until the next batch, "live", "paused" until they confirm new wording,
        "leaving" until the next batch), the badge an invite offers them, and their notices of badges no longer held.
        Never anyone else's holdings, never a count, never a board token."""
        account = self._badge_account(slot, st) if st.person is not None else None
        if account is None or st.front == "channel":
            return {"held": [], "offer": None, "notices": [], "can_hold": False, "applications": [],
                    "can_apply": False, "can_check": False}
        held = self._badge_seen(st, account)
        apps = self._public_applications(st, account)
        out = {"held": [{k: h[k] for k in ("number", "name", "issuer_name", "description", "state")} for h in held],
               "offer": st.badge_offer, "notices": self._badge_notices(account), "can_hold": True,
               "applications": apps, "can_apply": True, "can_check": self.proof_checker is not None}
        if any(r.get("place") or r.get("place_ask") for r in apps):  # the countries a card may pick from: Belong's own list
            out["countries"] = badges_module.place_countries()
        return out

    def _public_applications(self, st: _Slot, account) -> list:
        """Their own applications for public badges (badges.BadgeBook.public_applications_of), as the Warden lets them
        out (exit_badge_applications): the badge's name, its state (waiting for the badge to open, send proof, being
        checked, held) and its proof kinds; never one that is over (deleted from their view at once), never a count,
        never anyone else's, never the proof they sent. Nothing when the check refuses it."""
        rows = self.badges.public_applications_of(account, self._real_now())
        hint = self._shown_country(st)
        named = None
        for r in rows:  # where a card asks where they hold it, the country they show on their own info to start on
            if r.get("place_ask") == "country" and r.get("place") is None:
                r["place_hint"] = hint
            if r.get("state") == "proof" and badges_module.ID_DOC in (r.get("proof") or {}).get("kinds", ()):
                if named is None:  # their own ID check stands in for an identity document's photo (TRUST.md #165)
                    named = self._kyc_name(st, account) is not None
                r["id_checked"] = named
        rows = self.warden.exit_badge_applications(rows) or []
        if st.badge_said is None:  # first read: what is there now is taken as told, never said again
            st.badge_said = {r["ref"]: main_agent.badge_token(r) for r in rows}
        last = next((x for x in reversed(self.public_badge_replies) if x["person"] == st.person_id), None)
        if last is None or last["rows"] != rows:
            self.public_badge_replies.append({"person": st.person_id, "rows": copy.deepcopy(rows),
                                              "found": self._badge_moment("reply", rows, account)})
            del self.public_badge_replies[:-500]
        return rows

    @staticmethod
    def _shown_country(st: _Slot):
        """The country they show on their own info (your_info.py, their own phone's), as an ISO code the world list
        knows, or None: only ever where a badge's card asks where they hold it, as the choice it starts on. Never guessed
        from anything else (never a hidden value, a listing's place or the ID check). With no shown country, the country
        of a city they show (its name before any comma, read on the published world list only when it is the one city
        of that name it can be: places.resolve)."""
        item = your_info.find(st.info, "country") if getattr(st, "info", None) else None
        for value in your_info.values_at(item, SHOWN) if item else ():
            known = world_country(value)
            if known is not None and badges_module.place_country(known[0]):
                return known[0]
        item = your_info.find(st.info, "city") if getattr(st, "info", None) else None
        for value in your_info.values_at(item, SHOWN) if item else ():
            found = world_city(str(value).split(",")[0].strip())
            if found is not None and badges_module.place_country(found.code):
                return found.code
        return None

    def _badge_progress(self, slot: str, st: _Slot) -> None:
        """Call with the lock held: each of their own public badge applications that moved on since their own agent last
        told them (main_agent.badge_progress: proof sent and being checked, held, sent back with the card's own words,
        a badge they waited for now open) gets one fixed line in their own main chat, with its card where this chat
        draws cards. Read from their own rows as the Warden lets them out (_public_applications): never a count, never
        anyone else, at most once for each change of state. One that is over is gone from their rows at once; why it
        closed is said once, in its fixed words, from the badge store's own note of it (public_closures_of), with no
        card, and a name too broad offers its narrower names on that very line (_badge_choices)."""
        account = self._badge_account(slot, st)
        if account is None or st.person is None or self.badges._store is None:
            return
        first = st.badge_said is None
        rows = self._public_applications(st, account)
        if first:
            return  # what is there now is taken as told; a note of one that closed waits for the next time
        busy = set(st.badge_replying)
        closed = self.badges.public_closures_of(account, skip=busy)  # each taken as it is said: said once at most
        said, cards = st.badge_said, st.front != "channel" and st.main_cards
        at = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
        for r in rows:
            if r["ref"] in busy:
                continue  # the reply to their ask says where it stands
            line = main_agent.badge_progress(said.get(r["ref"]), r, bool(cards), self.proof_checker is not None)
            said[r["ref"]] = main_agent.badge_token(r)
            if line is None:
                continue
            entry = {"from": "agent", "text": line, "at": at()}
            if cards:
                entry["cards"] = [{"kind": "badge_application", "id": r["ref"]}]
            st.main_chat.append(entry)
            self.changes += 1
        open_refs = {r["ref"] for r in rows}
        for c in closed:
            if c["ref"] in open_refs:
                continue  # open again: nothing to say of its closing (one that closed as they asked: that reply said why)
            choices = self._badge_choices(c["ref"], c["choices"])
            line = main_agent.badge_closed(c["name"], c["why"], choices, bool(cards))
            if line is None:
                continue
            entry = {"from": "agent", "text": line, "at": at()}
            if cards and choices:
                entry["choices"] = choices
            st.main_chat.append(entry)
            self.changes += 1
        for ref in [k for k in said if k not in open_refs and k not in busy]:
            said.pop(ref, None)  # over, withdrawn, left or deleted: nothing more to say

    def _badge_choices(self, ref, names) -> list:
        """Call with the lock held: the narrower badges a refusal of a name too broad offers, as the Warden lets them out
        (exit_badge_choices) at the moment they are offered, each offer kept for the audit with its moment check against
        the badge store (A29 "choices": the names Belong's review offered for that very proposal). [] for none."""
        names = self.warden.exit_badge_choices(list(names or ())) if names else []
        if names:
            rec = {"ref": ref, "names": list(names)}
            self.public_badge_choices.append({"of": rec, "found": self._badge_moment("choices", rec)})
            del self.public_badge_choices[:-500]
        return names

    def _badge_progress_of(self, ref=None, key=None) -> None:
        """Call with the lock held: _badge_progress for each seated person, or only whoever applied as (ref, key)."""
        for slot, st in list(self.slots.items()):
            account = self._badge_account(slot, st) if st.person is not None else None
            if account is None or (key is not None and not hmac.compare_digest(self.badges.asker_key(ref, account),
                                                                               str(key))):
                continue
            self._badge_progress(slot, st)

    def _badge_moment(self, kind: str, record, account=None) -> list:
        """The audit's checks of a record that read the badge store (leaks.public_badge_moment), run as it is kept,
        against the store as it is now: kept beside it, so the audit judges it by the moment it was let out (A29)."""
        if self.badges._store is None:
            return []
        return public_badge_moment({"db": self.badges.store._db, "lock": self.badges.store._lock,
                                    "key": self.badges._key, "audit_key": getattr(self, "_proof_audit_key", None),
                                    "shown_places": self._shown_places_audit()},
                                   kind, copy.deepcopy(record), account)

    def _shown_places_audit(self) -> dict:
        """For the audit A29: each seated person's country and city values on their own info as they set them, raw, each
        with its own shown or hidden (your_info.snapshot), for the audit to read with its own rule which country a card
        may start on: {account: [{"value", "visibility"} for a country, with "key": "city" for a city]}."""
        out = {}
        for slot, st in self.slots.items():
            account = self._badge_account(slot, st) if st.person is not None else None
            if account is None or not getattr(st, "info", None):
                continue
            snap = your_info.snapshot(st.info)
            item = next((i for i in snap if i["key"] == "country"), None)
            city = next((i for i in snap if i["key"] == "city"), None)
            out[account] = (list(item["values"]) if item else []) + \
                [{**v, "key": "city"} for v in (city["values"] if city else []) if isinstance(v, dict)]
        return out

    def _made_badge_names(self, st: _Slot) -> list:
        """Call with the lock held: the names of the public badges Belong has made, for this person's main agent to
        reuse one that fits (badges.BadgeBook.public_made_names: public, never a name still waiting), as the Warden lets
        them out (exit_public_badge_names), each list kept for the audit (A29). Nothing where they can't ask."""
        if st.person is None or st.taken_over or st.front == "channel":
            return []
        names = self.warden.exit_public_badge_names(self.badges.public_made_names()) or []
        if not self.public_badge_lists or self.public_badge_lists[-1] != names:
            rec = list(names)
            found = self._badge_moment("made_list", rec)  # before either is kept: never one without the other
            self.public_badge_lists.append(rec)
            self.public_badge_list_found.append({"of": rec, "found": found})
            del self.public_badge_lists[:-500], self.public_badge_list_found[:-500]
        return names

    def _badge_notices(self, account) -> list:
        """Their notices of badges no longer held, the latest 10, each saying only how it ended (ended or removed by its
        issuer, removed by Belong, or they left) and the day, never who else held it. Kept in the badge store by the
        holding's keyed hash when the holding was deleted (BadgeBook._notice), so one reaches them though they were
        signed out, or the server restarted, when it happened."""
        return [{"name": n["name"], "number": n["number"], "text": f"No longer held: {n['how']}", "day": n["day"]}
                for n in self.badges.notices_of(account)[-10:]]

    def _badge_reply(self, kind: str, reply) -> None:
        """Keep what a dashboard or accept screen was shown, for the audit (leaks A16): the latest 500."""
        self.badge_replies.append({"kind": kind, "reply": copy.deepcopy(reply)})
        del self.badge_replies[:-500]

    # -- the badge dashboard (badges.html; SPEC §2, "Badges") ---------------------------------------------------------

    def badge_issuer(self, account_id: str) -> None:
        """Can this kept account issue badges: Verified (the ID check), or on Monthly while the ID check is off
        (switches.py), and signed in to with Google, so its badges can't end because nobody can sign back into it
        (DemoError with what to do, else)."""
        row = self.store.get(account_id) if self.store is not None else None
        if row is None:
            raise DemoError("Sign in on your phone first.")
        if self.verify_on and not row["verified"]:
            raise DemoError("Get verified first: only Verified accounts can issue badges.")
        if not self.verify_on and not (row["verified"] or row["plan"] == "monthly"):
            # While the ID check is off (switches.py), a paid plan stands in for it: a card on file with Stripe is the
            # accountable person behind a badge (one an earlier ID check verified still counts).
            raise DemoError(ISSUER_PLAN)
        facts = self.store.login_facts(account_id) or {}
        if not facts.get("google"):
            # The one way back in that keeps an account from being deleted as one nobody can sign back into
            # (AccountStore.purge) once its sessions end: Google. Google can't be taken off an account, so an issuer
            # keeps it for good.
            raise DemoError(ISSUER_REACH)

    def badge_dashboard(self, account_id: str) -> dict:
        """The issuer's own badges, their invites and floored daily counts, as the Warden lets them out
        (exit_badge_counts). Never a holder."""
        self.badge_issuer(account_id)
        reply = self.warden.exit_badge_counts({"badges": self.badges.badges_of(account_id)})
        if reply is None:
            raise DemoError("Your badges couldn't be shown.")
        self._badge_reply("counts", reply)
        return reply

    def badge_issue(self, account_id: str, body: dict, origin: str = "") -> dict:
        """One issuer action from the dashboard (badges.BadgeBook): create, edit, end, invite_new, invite_enable,
        invite_replace, remove_by_invite. A new code is in the reply once ("code", "link"); nothing else about it is
        kept but its keyed hash. The dashboard as it is after, too."""
        self.badge_issuer(account_id)
        action, now, book = body.get("action"), self._real_now(), self.badges
        number, invite = body.get("number"), body.get("invite")
        out = {}
        try:
            if action == "create":
                out["number"] = book.create(account_id, body.get("name"), body.get("description"),
                                            body.get("issuer_name"), now, body.get("ends_on") or None)
            elif action == "edit":
                book.edit(account_id, number, now, body.get("name"), body.get("description"), body.get("issuer_name"))
            elif action == "end":
                if body.get("confirm") is not True:
                    raise DemoError("Confirm first: the badge ends for every holder at the next daily update.")
                book.end(account_id, number, now)
            elif action == "invite_new":
                limit = body.get("use_limit")
                _, code = book.invite_new(account_id, number, body.get("label"), now, body.get("single_use") is True,
                                          None if limit in (None, "") else limit, body.get("expires_on") or None)
                out.update(code=shown_code(code), link=f"{origin}/#badge={code}")
            elif action == "invite_enable":
                book.invite_enable(account_id, number, invite, body.get("on") is True, now)
            elif action == "invite_replace":
                code = book.invite_replace(account_id, number, invite, now)
                out.update(code=shown_code(code), link=f"{origin}/#badge={code}")
            elif action == "remove_by_invite":
                if body.get("confirm") is not True:
                    raise DemoError("Confirm first: whoever holds it through this invite loses it at the next daily "
                                    "update.")
                book.remove_by_invite(account_id, number, invite, now)
            else:
                raise DemoError("No such action.")
        except BadgeError as e:
            raise DemoError(str(e))
        return {**self.badge_dashboard(account_id), **out}

    # -- the demo's seeded badge --------------------------------------------------------------------------------------

    def _seed_badge(self, seed) -> None:
        """The demo's seeded badge (badges.BadgeBook.seed_demo, once per database), held by about one simulated person
        in badges.SEEDED_SHARE (Person.held only: no simulated listing asks for it, so their matches are as before),
        and its one invite with a new code, for the presenter's panel alone. None of it once Belong revoked it."""
        self._seeded_number, self._seeded_code = None, None
        key = badge_seed_key(seed)
        self._seeded_token = seeded_token(key)
        number = self.badges.seed_demo(DEMO_BADGE["name"], DEMO_BADGE["description"], DEMO_BADGE["issuer_name"],
                                       self._real_now())
        if number is None:
            return
        self._seeded_number = number
        self._badge_of_token[self._seeded_token] = number
        self._seeded_code = self.badges.seeded_invite(number, DEMO_BADGE["label"], self._real_now())
        today = self.clock.now()[:10]
        for p in self.personas.values():
            held = seeded_held(key, p.person.id, today)
            if held:
                p.person = replace(p.person, held=held)

    def revoke_badge(self, number) -> bool:
        """Belong removes a whole badge (the admin panel): at once, then a batch puts every holder's record right on
        the board. Whether there was one. Holders keep their accounts."""
        done = self.badges.revoke(number, self._real_now())
        if done:
            others = []
            if number == self._seeded_number:  # the simulated holders lose it too, in the same batch
                self._seeded_code = None  # its number keeps its token, so a listing that asked for it stays the same
                for p in self.personas.values():
                    if p.person.held:
                        p.person = replace(p.person, held=())
                        if self.board.has_person(p.person.id):
                            others.append(p.person)
            self._apply_held(others)
        return done

    def badge_batches(self, force: bool = False) -> bool:
        """The badge batches, when due by real time (badges.BadgeBook.tick_due, daily_due): every TICK_MINUTES the
        holders' own changes, once a day the issuers' (then the count snapshot); then each changed person's record goes
        to the board through the Warden (_apply_held). force: run the tick now (tests). Whether one ran. Lock held."""
        if force and self.real:
            raise DemoError("Not for real accounts.")
        now = self._real_now()
        ran = False
        if self.badges.daily_due(self.badges.last_daily(), now):
            self.badges.daily(now)
            self._badge_progress_of()  # a held badge that ran out, a proposal left waiting: their own agents say so
            ran = True
        if force or ran or self.badges.tick_due(self._badge_tick_at, now):
            self.badges.tick(now, day=max(now[:10], self.clock.now()[:10]))
            self._badge_tick_at = now
            ran = True
        if ran:
            self._apply_held()
        return ran

    def run_badge_daily(self) -> None:
        """The daily update now, whatever the hour (tests and the presenter's demo), then a batch."""
        now = self._real_now()
        self.badges.daily(now)
        self._badge_progress_of()
        self.badges.tick(now, day=max(now[:10], self.clock.now()[:10]))
        self._badge_tick_at = now
        self._apply_held()

    def _apply_held(self, others=()) -> None:
        """One batch: every seated person whose badges as the book has them now differ from their record gets the new
        record, on their phone's person and, through the Warden's one check (Warden.held_changed), on the board. Exactly
        one held_changed receipt whatever changed; each changed person's phone gets it among their receipts (their own
        part), and nobody else's. No presenter line: nothing about who holds what is logged."""
        changed = []
        for slot, st in list(self.slots.items()):
            account = self._badge_account(slot, st)
            if st.person is None or account is None:
                continue
            held = self._held_of(account)
            if held != st.person.held:
                st.person = replace(st.person, held=held)
                changed.append((slot, st))
        start = len(self.warden.receipts)
        self.warden.held_changed([st.person for _, st in changed] + list(others), self.board)
        receipts = [r.to_dict() for r in self.warden.receipts[start:]]
        for _, st in changed:
            st.receipts += receipts

    def _forget_badges(self, account) -> None:
        """An account is deleted: its holdings go at once, and every badge it issued ends (each keeps only its number);
        a batch then puts every holder's record right on the board."""
        if account is None:
            return
        self._drop_country_requests(account)  # no kept country step stays tied to an account that is gone
        self._drop_name_requests(account)  # and so does the name on it
        held = self.badges.forget_holder(account)
        # their asks for public badges, at once; a proposal left with too few asks waits again, one with none goes
        self.badges.forget_asker(account, self.plan_numbers["public_badge_interest"])
        ended = self.badges.end_all_of(account, self._real_now())
        if ended:
            self._apply_held()
        return held

    @staticmethod
    def _refusal(result) -> str:
        """Why the Warden refused an update, for the person: its problems, and that nothing changed."""
        return "; ".join(result.problems or ["the Warden refused the update"]) + ". Nothing else changed."

    @staticmethod
    def _drop_moot_questions(mine: _Listing) -> None:
        """Questions that no longer apply: any, once questions are off; "include close matches?" once
        they're on. That one question stays while both are off: it's how a person turns them on."""
        def still_applies(q):
            return not mine.prefs["notify_close"] if q["question_id"] == "broaden" else mine.prefs["notify_questions"]
        mine.followups = [q for q in mine.followups if still_applies(q)]

    @staticmethod
    def _typed(m: dict):
        """What the person typed themselves behind one entry of a listing's chat, or None: their own message ("me"), or,
        for a message their main agent passed on ("main", main_agent.py), the message they typed to their main agent
        (kept on it as "typed"), never the words the main agent's model wrote."""
        if m.get("from") == "me":
            return m["text"]
        return m.get("typed") if m.get("from") == "main" else None

    @staticmethod
    def _said(listing: _Listing) -> list:
        """What the person typed themselves for this listing, in order: what they typed for it before it had a chat of
        its own here (said_before), then their messages in its chat (only agent_message writes them; for one their main
        agent passed on, what they typed to it: _typed), never a turn the app or a model wrote for their agent (a change
        they made on their profile, the save check, a yes to a question, the main agent's own words). Derived each time
        from those two, never kept anywhere else."""
        return [*listing.said_before, *(t for t in map(DemoSession._typed, listing.chat) if t is not None)]

    @staticmethod
    def _said_since(listing: _Listing) -> list:
        """What the person typed for a separate listing their agent starts from this one: their messages in this
        listing's chat from the one that led to its last save (all of them if it was never saved), so the request the
        new listing is for, even when one message asked for both and this listing was saved from it first, and never
        what came before, which was about this one. Only a save that answered a message of theirs counts: one from the
        turn the app writes after a change they made on their profile (its "change" line came after their last
        message) was led by none of theirs, so it never moves where their request starts."""
        def answered(i: int) -> bool:
            led = next((m.get("from") for m in reversed(listing.chat[:i]) if m.get("from") in ("me", "main", "change")),
                       None)
            return led != "change"

        last = max((i for i, m in enumerate(listing.chat) if m.get("draft_updated") and answered(i)), default=None)
        start = 0 if last is None else max((i for i, m in enumerate(listing.chat[:last])
                                            if DemoSession._typed(m) is not None), default=last)
        return [t for t in map(DemoSession._typed, listing.chat[start:]) if t is not None]

    def _answers(self, listing: _Listing) -> dict:
        """For each wish a save kept as ideally on this listing (ideally_since), what the person typed for it since the
        latest such save: the first of it is their answer to their agent's question whether it must be met, and only
        there can their agent find it (agent.answered)."""
        said = self._said(listing)
        return {key: said[n:] for key, n in listing.ideally_since.items()}

    @staticmethod
    def _note_ideally(listing: _Listing, keys, n: int) -> None:
        """Remember each wish this save kept as ideally and had their agent ask about (keys: never one they were already
        asked about, agent.asked_about) as of n messages typed, the latest time (the message they type next is their
        answer), and forget each that is no longer on the draft as ideally (a must now, or taken off): nothing is
        waiting for an answer about it. A wish they were already asked about keeps when it was asked, so their answer
        stays the message they typed after that question."""
        for key in keys or ():
            listing.ideally_since[key] = n
        ideally = {f.get("key") for f in (listing.draft or {}).get("fields", [])
                   if split_key(f.get("key"))[0] in agent.WISHES and f.get("required") is False}
        listing.ideally_since = {k: v for k, v in listing.ideally_since.items() if k in ideally}

    def _untouched(self, listing: _Listing) -> bool:
        return (listing.draft is None and listing.id not in self.board and listing.pending_kind is None
                and not any(m["from"] in ("me", "main") for m in listing.chat))

    def _listing_for(self, st: _Slot, listing_id=None) -> _Listing:
        """The listing a message is about; the first message creates one if there is none yet."""
        if not listing_id and not st.listings:
            self.new_listing(st.slot)
        return st.listing(listing_id)

    def open_listing(self, slot: str, listing_id: str) -> None:
        st = self._signed_up(slot)
        st.current = st.listing(listing_id).id

    # -- 2. talking to the agent -------------------------------------------------

    def prefill(self, slot: str, text: str, listing_id=None) -> None:
        """Instant profile update as soon as a message is sent, before the rule-based agent replies: facts
        stated plainly enough to be sure of go into empty fields (never overwriting). With a model agent it
        does nothing: the model reads their words itself, and its save fills the profile (a keyword reading,
        such as "online preferred" as either way, is never put up first)."""
        st = self._signed_up(slot)
        listing = self._listing_for(st, listing_id)
        if self.llm is not None or self._paused(st):  # paused for today: their message isn't taken in either
            return
        facts = agent.quick_facts((text or "")[:2000], agent.words_in_use(self.details_in_use()))
        if not facts:
            return
        if listing.draft is None:
            listing.draft = agent.empty_draft(st.name, st.person.age_band)
        else:
            listing.draft = copy.deepcopy(listing.draft)
        had = {f["key"] for f in listing.draft["fields"] if f.get("value") not in (None, "", [])}
        agent.fill_gaps(listing.draft, facts, listing.choices)  # a detail they hid stays hidden
        listing.provisional |= {f["key"] for f in listing.draft["fields"] if f["key"] in GUESSED_PLACES
                                and f.get("value") not in (None, "", []) and f["key"] not in had}
        if not listing.draft.get("intent_text"):
            # Until the agent writes one, their own words describe what they want (never shown).
            listing.draft["intent_text"] = " ".join((text or "").split())[:500]

    def agent_message(self, slot: str, text: str, listing_id=None, typed=None, generation=None) -> None:
        """The person writes to their agent about one listing. Called WITHOUT the session lock:
        a model's reply can take a few seconds, and the other phone must keep working meanwhile.
        From their main agent (main_agent.py): `text` is what it passes on, `typed` the message the person typed to it,
        which alone counts as their own words (_typed: kept on the chat entry, shown as passed on by their agent), and
        `generation` the demo's when the main turn began: a reset since then refuses it."""
        with self.lock:
            if generation is not None and generation != self.generation:
                raise DemoError("The demo was reset.")
            st = self._signed_up(slot)
            listing = self._listing_for(st, listing_id)
            text = (text or "").strip()[:2000]
            if not text:
                raise DemoError("Say what you're looking for.")
            if listing.agent_busy:
                raise DemoError("Your agent is still replying.")
            self._hold_if_paused(st)  # today's allowance used: nothing is taken in until tomorrow
            via_main = isinstance(typed, str)
            entry = ({"from": "main", "text": text, "typed": typed.strip()[:2000]} if via_main
                     else {"from": "me", "text": text})
            listing.chat.append(entry)
            listing.agent_busy, listing.agent_turn_start = True, None
            listing.offers = []  # what the phone offered is let go: their agent builds on the draft as it stands
            generation, llm = self.generation, self.llm
            name, band, conversation = st.name, st.person.age_band, listing.agent_conversation
            # The profile as it stands, with the person's choices of shown or hidden, for the agent to build on.
            # What the instant first draft only guessed is left out: the model reads their words itself.
            current = ({**self._without_guesses(listing), "choices": dict(listing.choices)}
                       if listing.draft or listing.choices else None)
            # Their main profile (their own info): their agent starts the listing from it, each item that fits as it is,
            # with its shown or hidden choice (agent_llm.profile_so_far; TRUST.md #46).
            if st.info:
                current = {**(current or {}), "your_info": your_info.info_so_far(st.info)}
            chosen_before = dict(listing.choices)
            started = copy.deepcopy(listing.draft)  # the draft as the agent is given it
            in_use = self.details_in_use() if llm is not None else None
            # What they typed, this message last, for where each save lands: a wish is a must only if they said it, or
            # answered their agent's question about it after a save kept it as ideally. A separate save goes on a new
            # listing whenever this one has a draft or is live (below), and only then can the two differ
            # (agent_llm.typed_for).
            said = {"listing": self._said(listing), "separate": self._said_since(listing),
                    "answers": self._answers(listing)}
            knows = llm is not None and "said" in inspect.signature(llm.respond).parameters
            gender = self._gender_kw(llm, st)
            start = listing.agent_turn_start = len(conversation)

        reply = draft = None
        with usage.metering() as meter:  # what the model's calls use, for their plan's allowance
            if llm is not None:
                try:
                    if knows:  # build_draft holds each save to the rule, and tells the agent
                        reply, draft = self._agent_call(st, llm.respond, conversation, text, name, band, current, in_use=in_use, said=said,
                                                   **gender)
                    else:  # an agent of its own that doesn't know the rule: held to it below all the same
                        reply, draft = self._agent_call(st, llm.respond, conversation, text, name, band, current, in_use=in_use, **gender)
                except AgentUnavailable as e:
                    with self.lock:
                        if self.llm is llm and not self.real:  # real accounts: this turn only (TRUST.md #132)
                            self.llm, self.agent_status = None, f"Rule-based agent: {e}"
                except Exception:  # any other failure: the offline agent replies below, and the listing is never left busy
                    reply = draft = None
                    del conversation[start:]  # nor anything half done in the conversation

        with self.lock:
            if st.deleted or generation != self.generation:
                return  # the demo was reset while the agent was thinking
            listing.agent_busy = False
            if listing not in st.listings:  # deleted or replaced while it was replying: nothing is written to it, and no
                self._used_today(st)  # separate listing is started from it; its turn still counts on their allowance
                st.used += meter.tokens
                return
            if reply is None:
                # The offline agent reads only what the person typed, never a model's words.
                shown = len(listing.chat)
                self._rules_reply(st, listing, entry["typed"] if via_main else text)
                if listing.pending_kind is None:
                    listing.provisional = set()  # the offline agent drafted from the same words
                # The rule-based agent's turn counts by estimate (usage.estimate), so the allowance works the same.
                self._charge(st, meter.tokens + usage.estimate(text, *(m.get("text") for m in listing.chat[shown:])),
                             listing.chat)
                return
            # Everything the agent saved this turn, in order: usually one draft; two when the person
            # said "both" to "a date, or a partner for that activity?" (one listing for each kind).
            drafts = [*(draft or {}).get("earlier", []), draft] if draft else []
            updated, moved = False, []
            suggested_before = {(x["key"], canonical(x["value"])) for x in self._info_pending(st)}
            # A part of the draft that changed while it was replying (an answer that went live meanwhile) stays as it
            # is now: the agent worked from an older copy (agent.keep_meanwhile).
            ended = listing.draft if started is not None and listing.draft is not None and (
                agent.changes_made(started, listing.draft) or started.get("kind") != listing.draft.get("kind")) else None
            for d in drafts:
                # Which wishes its saves kept as ideally is remembered on the listing, never kept on the draft.
                kept_ideally = d.get(KEPT_IDEALLY, []) if knows else []
                d = {k: v for k, v in d.items() if k not in ("earlier", KEPT_IDEALLY)}
                if d.get("separate") and (listing.id in self.board or listing.draft):
                    # The agent started a separate search: a new listing. The current one stays as it
                    # was, and the conversation carries on in the new one.
                    try:
                        new = st.listing(self.new_listing(slot))
                    except DemoError as e:
                        listing.chat.append({"from": "agent", "text": f"I couldn't start another listing: {e}"})
                        continue
                    new.agent_conversation = list(conversation)
                    # What they typed for it: their messages from the one that led to this listing's last save (this
                    # one last).
                    new.said_before = said["separate"][:-1]
                    new.draft = self._account(st, new, d if knows else self._grounded(d, said["separate"]))
                    self._keep_about_me(new, d)
                    # Its reply, held to what the save did (_held_to_save; what it suggested is said here, below).
                    new.chat = [dict(entry), {"from": "agent", "text": self._held_to_save(st, new, reply, None),
                                              "draft_updated": True}]
                    self._note_ideally(new, kept_ideally, len(said["separate"]))
                    moved.append(new.id)
                    continue
                # Keep anything already on the profile that the agent's draft left empty, and the person's
                # own choice of shown or hidden for every detail the agent didn't set on purpose (build_draft
                # does this already; this also covers any agent that hands back a draft of its own).
                agent.carry_over(d, self._without_guesses(listing), listing.choices)
                # A country its save left out on purpose (its agent asks which country: agent_llm.own_country) stays
                # out, whatever was on the profile before.
                agent.withhold_country(d)
                if ended is not None:
                    d, _ = agent.keep_meanwhile(d, started, ended)
                # A choice of shown or hidden the person made while the agent was replying wins over the
                # agent's draft: hidden always, shown only for a detail that isn't sensitive.
                for key, vis in listing.choices.items():
                    if chosen_before.get(key) != vis:
                        for f in d.get("fields", []):
                            if f["key"] == key and (vis == HIDDEN or not f.get("sensitive")):
                                f["visibility"] = vis
                # A must only from what they typed, whatever agent wrote the draft (build_draft holds a model agent to
                # it, and tells it): a wish saved as required that they didn't say is kept as ideally, and a must the
                # draft already had stays.
                listing.draft = self._account(st, listing, d if knows else self._grounded(d, said["listing"], started))
                self._keep_about_me(listing, d)
                self._note_ideally(listing, kept_ideally, len(said["listing"]))
                updated = True
            if updated:
                listing.provisional = set()  # the agent has decided them (kept or dropped)
            if moved and updated:
                st.current = listing.id  # both: the person stays on this listing, and the other is waiting
            # What this turn's saves suggested for their info, said in fixed words only when they did (_suggested_line).
            made = [x for x in self._info_pending(st) if (x["key"], canonical(x["value"])) not in suggested_before]
            suggested = self._suggested_line(made)
            # The tick on the phone comes from what actually happened, not from what the agent says; and what the reply
            # says about what they told it about themselves, too (_held_to_save).
            if updated or not moved:
                listing.chat.append({"from": "agent", "text": self._held_to_save(st, listing, reply, made),
                                     "draft_updated": updated})
                suggested = ""
            for new_id in moved:
                said = ("I've started a separate listing for that, so this one stays as it is." if not updated else
                        "I've started a separate listing for the other one, with its own details.")
                listing.chat.append({"from": "agent", "text": " ".join(w for w in (said, suggested) if w),
                                     "moved_to": new_id})
                suggested = ""
            self._charge(st, meter.tokens, listing.chat)  # after its reply: a notice follows it

    @staticmethod
    def _grounded(draft: dict, said: list, before=None) -> dict:
        """The draft of an agent that doesn't take what the person typed, with each wish saved as required that their
        typed words (said) don't say kept as ideally, and each must the draft it replaces (before) already had, as wide
        or wider, as it is (agent.ground_wishes); and at exactness 0.8 or more, where every wish shuts people out, made
        less exact if any wish passes neither (agent.ground_exactness). It only ever lowers. Such an agent quotes
        nothing, so no answer counts for it. Its exactness is read first as build_draft reads a model agent's (a number
        from 0 to 1, else the default: agent_llm.read_exactness), so every draft has one rule for it."""
        if isinstance(draft.get("fields"), list):
            words, was = agent.said_words(said), (before or {}).get("fields")
            draft["fields"], _ = agent.ground_wishes(draft["fields"], words, before=was)
            draft["exactness"], _ = agent.ground_exactness(read_exactness(draft.get("exactness")), draft["fields"],
                                                           words, before=was,
                                                           before_exactness=(before or {}).get("exactness"))
        return draft

    @staticmethod
    def _without_guesses(listing) -> dict:
        """The listing's draft without what the instant first draft guessed and no agent has confirmed."""
        draft = copy.deepcopy(listing.draft or {"fields": []})
        for f in draft.get("fields", []):
            if f["key"] in listing.provisional:
                f["value"] = [] if f.get("multi") else None
        return draft

    def _rules_reply(self, st: _Slot, listing: _Listing, text: str, before=()) -> None:
        """The offline, rule-based agent: builds on what was already said (_rules_draft). A message that asks for
        something of its own, other than the request the listing already has (agent.starts_another_request), is
        read as a new request: when it could mean more than one kind of match, it asks one short question first
        (agent.kind_question) and drafts from the person's answer: one listing per kind they choose ("both" makes
        two). Any other message adds to the request (a place, a free time, an answer to what it asked), with no
        question about the kind first. A request of its own instead of an answer leaves the question unanswered:
        the message it asked about is read first (before), so what that said about the person stays, and its
        request gives way to the new one by the same rule. Its only vocabulary is the shared list of details in use
        (agent.words_in_use)."""
        words = agent.words_in_use(self.details_in_use())
        pending = listing.pending_kind
        if pending is None:
            adds = (listing.draft or {}).get("kind") and not agent.starts_another_request(text, listing.draft, words)
            question = None if adds else agent.kind_question(text, words)
            if question:
                listing.pending_kind = {"text": text, "options": question["options"], "question": question["text"],
                                        "before": list(before)}
                listing.chat.append({"from": "agent", "text": question["text"]})
                return
            self._rules_draft(st, listing, text, words=words, before=before)
            return
        chosen = agent.chosen_kinds(text, pending["options"], words)
        if chosen is None and agent.says_what_they_want(text, words):
            # A kind that wasn't offered: a new request instead of an answer, so start from it, after the messages
            # the question was about.
            listing.pending_kind = None
            self._rules_reply(st, listing, text, before=[*pending.get("before", ()), pending["text"]])
            return
        if chosen is None:  # not an answer: ask again, briefly
            if len(pending["options"]) > 1:
                which = " or ".join(o["label"] for o in pending["options"])
                again = f"{which[:1].upper()}{which[1:]}? {agent.ASK_HINT}"
            else:
                again = pending.get("question") or "What would you like to meet someone for?"
            if any(o["kind"] is None for o in pending["options"]) and agent.activity_hint(words) not in again:
                again += " " + agent.activity_hint(words)  # only a listed activity can go on the listing
            listing.chat.append({"from": "agent", "text": f"Sorry, I didn't catch that. {again}"})
            return
        listing.pending_kind = None
        # Their first message, plus everything the answer says besides the choice ("a date, I'm a man, 30
        # to 40" adds "I'm a man, 30 to 40"). The kind they chose is passed on its own.
        details = agent.answer_details(text, pending["options"], chosen)
        message = f"{pending['text']} {details}" if details else pending["text"]
        for n, choice in enumerate(chosen):
            if choice["kind"] is None:  # "both", and the activity isn't named yet: ask, on its own listing
                target = self._another_listing(st, listing)
                if target is None:
                    return
                target.pending_kind = {"text": message, "options": [o for o in pending["options"] if o["kind"] is None],
                                       "question": agent.WHICH_ACTIVITY, "before": list(pending.get("before", ()))}
                target.chat.append({"from": "agent", "text": f"{agent.WHICH_ACTIVITY} I'll keep it as its own listing."})
                continue
            target = listing if n == 0 else self._another_listing(st, listing)
            if target is None:
                return
            self._rules_draft(st, target, message, kind=choice["kind"], activity=choice["activity"], words=words,
                              before=pending.get("before", ()))
        st.current = listing.id

    def _another_listing(self, st: _Slot, listing: _Listing):
        """A new listing for the person's second choice (the first stays on this one), or None if they
        already have as many as they can."""
        try:
            new = st.listing(self.new_listing(st.slot))
        except DemoError as e:
            listing.chat.append({"from": "agent", "text": f"I couldn't start another listing: {e}"})
            return None
        new.chat = [{"from": "agent", "text": "You said both, so this is your second listing, with its own details."}]
        listing.chat.append({"from": "agent", "text": "I've started a separate listing for the other one.",
                             "moved_to": new.id})
        return new

    def _rules_draft(self, st: _Slot, listing: _Listing, text: str, kind=None, activity=None, words=None,
                     before=()) -> None:
        """Draft from this message on top of the listing's draft as it stands (agent.draft_from_message's earlier: a
        message that adds to the request keeps everything it doesn't say, the person's own changes included; one that
        plainly starts a different request replaces it, keeping only what's about the person). What the instant
        first draft only guessed is left out of what it builds on: the agent reads their words itself, the messages
        it asked about and never drafted (before) first, in order. The Warden's rules for the description and other
        free text are run on the result (_free_text_problems, as Save draft runs them); once the profile is on screen,
        anything they'd refuse is said."""
        earlier = self._without_guesses(listing) if listing.draft else None
        for said in before:
            earlier = agent.draft_from_message(said, st.name, st.person.age_band, words=words, earlier=earlier,
                                               gender=st.person.gender)
        draft = agent.draft_from_message(text, st.name, st.person.age_band, kind=kind, activity=activity, words=words,
                                         earlier=earlier, gender=st.person.gender)
        # The open details it can't write stay (a model agent's, before it became unavailable, or the person's), each
        # as it was: a must among them was held to the rule that a must comes from the person's own words when it was
        # saved, or came from what went live (agent.ground_wishes).
        kept = agent.keep_details(draft, earlier if before else listing.draft)
        agent.keep_visibility(draft, listing.draft, listing.choices)  # a detail they hid stays hidden
        if self._from_profile(st, draft):  # where they are, from their main profile, where the draft says nothing
            # It no longer asks where they are; it says where the place came from, so they can change it.
            draft["notes"] = [n for n in draft["notes"] if n != agent.WHICH_CITY] + [agent.PLACE_FROM_PROFILE]
        refused = self._refused_kept(draft, kept)
        if refused:
            names = " and ".join(f"'{split_key(k)[1]}'" for k in refused)
            why = [p for p in self._draft_problems(draft) if p not in self._draft_problems(draft, refused)]
            draft["notes"].append(f"I took out {names} from before: with what you've written now, "
                                  f"{'it' if len(refused) == 1 else 'they'} couldn't be saved. {' '.join(why)}")
            draft["fields"] = [f for f in draft["fields"] if f["key"] not in refused]
        listing.draft = self._account(st, listing, draft)
        hidden = sum(1 for f in draft["fields"] if f["value"] and f["enabled"] and f["visibility"] == HIDDEN)
        reply = f"Here's what I understood: {draft['understood']}."
        # Only a profile on their screen is pointed to (_has_profile). Before there is one, the notes that follow
        # ask for what it still needs.
        if self._has_profile(listing):
            reply += " I've drafted your listing" + (f", with {hidden} detail(s) hidden." if hidden else ".")
            reply += " Review it: you decide what's shown and what stays hidden."
            problems = self._free_text_problems(listing, draft["fields"], draft.get("intent_text", ""))
            if problems:  # their own words, which the Warden would refuse: said before they start matching
                draft["notes"].append("Before you start matching: " + " ".join(problems))
        listing.chat.append({"from": "agent", "text": reply, "draft_updated": True})
        for note in draft["notes"]:
            listing.chat.append({"from": "agent", "text": note})

    @staticmethod
    def _draft_problems(draft: dict, leave_out=()) -> list:
        """What the one pre-save check of open details (agent_llm.detail_save_problems) says about a draft's open
        details, read with its description and other free text, without the ones in leave_out."""
        fields = [f for f in draft["fields"] if f["key"] not in leave_out]
        rows = [f for f in fields if is_detail_key(f["key"])]
        own_words = [(f["key"], f.get("value")) for f in fields if f["key"] in OWN_WORDS and f.get("enabled", True)]
        return detail_save_problems(rows, draft.get("kind"), draft.get("intent_text", ""), own_words=own_words,
                                    for_person=True) if rows else []

    def _refused_kept(self, draft: dict, kept: list) -> list:
        """The open details kept from before (agent.keep_details) that the one pre-save check refuses under the new
        draft (its description, phrases and kind), until only the new draft's own problems are left (what it has with
        none of them kept): each time the one whose leaving out leaves the fewest problems; when no one alone leaves
        fewer (two or more each complete the same problem: a place in the description and two wishes about looks),
        all of them, then each put back that the check still passes with. So the rule-based agent never stores a
        draft every other save would refuse because of what it kept."""
        problems = lambda leave_out: len(self._draft_problems(draft, leave_out))
        own, out = problems(kept), []
        while (rest := [k for k in kept if k not in out]) and (now := problems(out)) > own:
            counts = {k: problems(out + [k]) for k in rest}
            best = min(rest, key=lambda k: counts[k])
            if counts[best] < now:
                out.append(best)
                continue
            group = list(rest)
            for k in rest:
                if problems(out + [g for g in group if g != k]) <= own:
                    group.remove(k)
            out += group
        return out

    def set_visibility(self, slot: str, listing_id, visibility, confirmed=None) -> None:
        """Shown or hidden, chosen in the editor before the person saves: remembered for this listing and put
        on its draft now, so the agent's next draft keeps it (the phone sends these before each message to the
        agent). A sensitive detail is made shown only with the confirmation the editor asks for; a hidden
        choice always counts, for an open detail too (about:name), even one the agent hasn't written yet, so
        it starts hidden if it does. What someone would like from the other person (a "them" detail) and what the
        request needs them both to share (a "both" detail) are always shown: hidden, a wish could never decide
        anything (a hidden choice remembered for one is dropped)."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if not isinstance(visibility, dict):
            raise DemoError("Nothing to change.")
        confirmed = set(confirmed) if isinstance(confirmed, list) else set()
        if mine.draft:
            mine.draft = copy.deepcopy(mine.draft)
        fields = {f["key"]: f for f in (mine.draft or {}).get("fields", [])}
        for key in [k for k, v in mine.choices.items() if split_key(k)[0] in ("them", "both") and v == HIDDEN]:
            del mine.choices[key]  # a wish is always shown
        for key, vis in visibility.items():
            if not isinstance(key, str) or vis not in (SHOWN, HIDDEN) or key == "age_band":  # the age band is fixed
                continue
            spec = FIELD_REGISTRY.get(key)
            if spec is None:
                about, name = split_key(key)
                if not about or name_problems(name) or (about in ("them", "both") and vis == HIDDEN):
                    continue
                if key not in fields and key not in mine.choices and len(mine.choices) >= CHOICES_MAX:
                    continue
            sensitive = spec is not None and spec.sensitive
            if sensitive and vis == SHOWN and key not in confirmed:
                continue
            mine.choices[key] = vis
            if key in fields:
                fields[key]["visibility"] = vis
                if sensitive and vis == SHOWN:
                    fields[key]["confirmed"] = True
        agent.country_follows_city(mine.draft, mine.choices)  # a country filled in from the city goes with it

    def save_draft(self, slot: str, body: dict, listing_id=None) -> None:
        """Save draft: the person's own changes are kept on the listing's draft without it going live, so they
        outlast a reload, and a model agent is given them to build on (the only place they go). It is never
        checked, matched or sent to anyone else: nothing reaches the Warden, the Marketboard or the presenter's
        log. A detail already on the draft keeps its shown or hidden (saved as it's chosen, by set_visibility);
        a detail a new kind of match adds takes the phone's, except that one hidden on this listing before
        stays hidden and a sensitive one is shown only with their confirmation. A detail the phone put aside
        (a kind that doesn't have it) comes off the draft, and a hidden value comes back hidden. The name and
        age band come from the ID check. An open detail keeps what its agent wrote (its name, about, how it
        compares, its steps): the phone changes only its values, and clearing them takes it off (back hidden if
        it was). Every open detail on the draft goes through the one pre-save check an agent's save runs too
        (agent_llm.detail_save_problems: the Warden's entry rule for open details, and its specific-person rules
        over every detail read with the description), and the description and other free text through the Warden's
        specific-person rules read with this draft's shown city and country and the Warden's last shared list's
        places, with those a live listing was accepted with (Warden.kept_places), as the Warden reads them
        (agent_llm.description_save_problems, as a model agent's save runs them); one name, one meaning (the
        shared list's rule for what
        agents write) only to a detail whose definition this save changes (_list_problems), so a list that
        changed after the agent wrote a detail never stops the person changing a value: the agent's next save
        checks it against the list it is shown. A save that fails is refused and changes nothing. Refused while
        the agent is replying, whose draft would otherwise replace it."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.agent_busy:
            raise DemoError("Your agent is still replying. Save your draft once it has.")
        body = _without_invisible(body)  # shown text as a phone shows it (TRUST.md #116)
        if not mine.draft or not isinstance(body, dict) or not isinstance(body.get("fields"), list):
            raise DemoError("Nothing to save yet.")
        before = {f["key"]: f for f in mine.draft.get("fields", [])}
        sent = [f for f in body["fields"] if isinstance(f, dict) and isinstance(f.get("key"), str)]
        said = {f["key"]: f.get("value") for f in sent}
        kind = said["kind"] if "kind" in said else mine.draft.get("kind")
        kind = kind if isinstance(kind, str) and kind in MATCH_KINDS else None
        options = agent.field_options()
        fields, changed, hide = [], set(), set()
        for f in sent:
            key = f["key"]
            spec = FIELD_REGISTRY.get(key)
            if any(g["key"] == key for g in fields) or not agent.carries(kind, key):
                continue
            old = copy.deepcopy(before.get(key))
            if spec is None:
                if not is_detail_key(key) or old is None:
                    continue  # an open detail only its agent writes: one not on the draft is ignored
                values = self._open_values(old, f.get("value"))
                if not values:  # cleared: off the draft, and back hidden if it was
                    if old.get("visibility") == HIDDEN:
                        hide.add(key)
                    changed.add(key)
                    continue
                if values != old.get("value"):
                    changed.add(key)
                fields.append({**old, "value": values, "enabled": True})
                continue
            if key in ("first_name", "age_band"):  # from the ID check: kept as it is
                fields += [old] if old else []
                continue
            if key == "gender" and st.person.gender in GENDERS:  # from the ID check: only shown or hidden is theirs
                vis = old.get("visibility") if old else mine.choices.get(key, spec.default)
                fields.append({**(old or {"key": key, "label": agent.LABELS[key], "sensitive": spec.sensitive,
                                          "multi": spec.multi, "locked": False}),
                               "value": st.person.gender, "visibility": vis, "enabled": True, "fixed": True,
                               "options": []})
                continue
            if old is None:  # a row the kind they chose has (they changed the kind)
                vis = f.get("visibility") if f.get("visibility") in (SHOWN, HIDDEN) else mine.choices.get(key, spec.default)
                if mine.choices.get(key) == HIDDEN or (spec.sensitive and vis == SHOWN and not f.get("confirmed")):
                    vis = HIDDEN
                old = {"key": key, "label": agent.LABELS.get(key, key), "value": [] if spec.multi else None,
                       "visibility": vis, "sensitive": spec.sensitive, "multi": spec.multi, "enabled": not spec.sensitive,
                       "locked": False, "options": options.get(key, []),
                       **({"confirmed": True} if spec.sensitive and vis == SHOWN else {})}
            value = f.get("value")
            if value in (None, "", []):
                value = old["value"] if old.get("value") in (None, "", []) else [] if spec.multi else None
            elif spec.multi:
                value = [str(x)[:200] for x in (value if isinstance(value, list) else [value])]  # every value kept, never cut at a count
            else:
                value = str(value)[:500]
                if key == "wants_age":
                    value = age_span_choice(value) or value  # as typed by hand; the Warden checks the form at entry
            old.setdefault("options", [])
            enabled = bool(f.get("enabled")) if spec.sensitive else True
            if value != old.get("value") or enabled != old.get("enabled"):
                changed.add(key)
            fields.append({**old, "value": value, "enabled": enabled})
        for key, old in before.items():
            if any(g["key"] == key for g in fields) or key in changed:
                continue
            if key in ("first_name", "age_band") or is_detail_key(key):
                fields.append(copy.deepcopy(old))  # an open detail the phone's copy didn't have stays as it is
            elif old.get("visibility") == HIDDEN and old.get("value") not in (None, "", []):
                hide.add(key)  # put aside by the phone: off the draft, and a hidden value comes back hidden
        intent = body.get("intent_text", mine.draft.get("intent_text", ""))
        intent = str(intent if intent is not None else "")[:2000]
        problems = self._save_problems(mine, fields, kind, intent, before)
        if problems:
            raise DemoError("; ".join(problems))
        self._account(st, mine, {"kind": kind, "fields": fields})  # a dating draft carries their gender
        kept = read_exactness(mine.draft.get("exactness"))  # what's stored, always a number
        try:
            exactness = float(body.get("exactness", kept))
        except (TypeError, ValueError):
            exactness = kept
        mine.choices.update({key: HIDDEN for key in hide})
        mine.draft = {**copy.deepcopy(mine.draft), "fields": fields, "kind": kind, "intent_text": intent,
                      "exactness": exactness if 0.0 <= exactness <= 1.0 else kept}
        if changed & GUESSED_PLACES:
            mine.draft.pop(agent.FROM_CITY, None)  # a place they changed: the country is theirs now, not the city's
        if "country" in changed:
            # A country they set on their profile themselves is theirs (agent_llm.own_country): their agent keeps it.
            country = next((f.get("value") for f in fields if f["key"] == "country"), None)
            mine.draft.pop(agent.COUNTRY_ASKED, None)
            mine.draft.pop(agent.COUNTRY_ANSWERED, None)
            if isinstance(country, str) and country.strip():
                mine.draft[agent.COUNTRY_THEIRS] = country
            else:
                mine.draft.pop(agent.COUNTRY_THEIRS, None)
        mine.provisional -= changed  # a guessed place they changed is theirs now; one they left stays a guess

    def _save_problems(self, mine: _Listing, fields: list, kind, intent: str, before: dict) -> list:
        """Every check a save from the phone runs: the one pre-save check of open details an agent's save runs too (the
        Warden's entry rules, and the specific-person rules over every detail read with the description and the draft's
        other free text), on every open detail; the description and other free text (_free_text_problems); and one
        name, one meaning for a detail whose definition changes (_list_problems). before: the stored draft's rows."""
        rows = [f for f in fields if is_detail_key(f["key"])]
        own_words = [(f["key"], f.get("value")) for f in fields if f["key"] in OWN_WORDS and f.get("enabled", True)]
        problems = detail_save_problems(rows, kind, intent, own_words=own_words, for_person=True)
        problems += self._free_text_problems(mine, fields, intent)
        problems += self._list_problems(rows, before, kind, self.details_in_use) if rows else []
        return problems

    # -- a change the person made on their profile themselves ---------------------------------------------------------

    def keep_change(self, slot: str, body: dict, listing_id=None) -> None:
        """A change the person made on their profile themselves, kept (a detail sheet closed, the editor done, or Save
        draft): saved as Save draft saves it (save_draft: every check, and refused while their agent is replying), then
        read part by part (agent.changes_made). When it replaced words that another part still says, or changed what
        the listing is about (nothing hidden) while it has topics, which are its agent's reading of that (agent.depends,
        agent.rereads: only adding something, or shown or hidden alone, replaces none), a model agent is told
        what changed, from what to what, in a turn of its own (_consistency_turn, off the session lock), and the chat
        shows a short line saying so; without one, the phone offers the same words changed in the other parts that
        still say them (agent.offers), one tap each or all (answer_offers). Nothing here reaches anyone else, the
        presenter's log or the Warden: only the person's draft and their own agent.

        A change made on a copy older than the draft (body["base"]: the draft the phone's copy was made from, when
        their agent changed it meanwhile) is made on the draft as it now is (_rebased, agent.rebase), and what it
        replaced is read from that copy, so it never brings back what the agent had just brought in line. What the
        phone already offered stays offered while its part is unchanged; a new change's offers build on it."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        self._tell_agent(slot, st, mine, self._keep(slot, mine, body))

    def _keep(self, slot: str, mine: _Listing, body: dict) -> list:
        """The person's own change kept on their draft as Save draft keeps it (made on the draft as it now is when
        their phone's copy is older: _rebased), and what it changed, part by part (agent.changes_made)."""
        before = copy.deepcopy(mine.draft)
        edited = {}
        if isinstance(body, dict) and isinstance(body.get("base"), dict) and mine.draft and not mine.agent_busy:
            body, edited = self._rebased(mine, body, body["base"])
        self.save_draft(slot, body, mine.id)
        changes = agent.changes_made(before, mine.draft)
        for c in changes:
            if c["key"] in edited:
                c["edited"] = edited[c["key"]]
        return changes

    def _tell_agent(self, slot: str, st: _Slot, mine: _Listing, changes: list, save_after: bool = False) -> None:
        """The person's agent told, once, of what they changed on their profile themselves (keep_change, save_profile),
        so the parts that still say the old thing can be brought in line; without a model agent, the phone offers it.
        With save_after (save_profile), the listing goes to the Warden's entry check once that turn ends (_finish_save)."""
        mine.offers = self._live_offers(mine)
        if not self._brings_in_line(st, mine, changes):
            if self.llm is None or self._paused(st):  # no model agent, or theirs is paused for today: the phone offers it
                if agent.replaced_words(changes):  # offered on top of what's offered already (_offers)
                    mine.offers = self._offers(mine, changes, mine.offers)
            return
        mine.chat.append({"from": "change", "text": agent.change_line(changes)})
        mine.agent_busy, mine.agent_turn_start, mine.save_after = True, None, save_after
        self._spawn(lambda: self._consistency_turn(slot, mine.id, changes))

    def _brings_in_line(self, st: _Slot, mine: _Listing, changes: list) -> bool:
        """Whether their model agent has a turn to bring other parts in line with what they changed: there is one, it
        isn't paused for today, and another part still says what they replaced (agent.depends)."""
        return self.llm is not None and not self._paused(st) and agent.depends(mine.draft, changes)

    def save_profile(self, slot: str, listing_id, body: dict):
        """Save changes, or Start matching, with every change the person made on the listing's profile since they last
        saved (held on their phone, any number, in any parts, until they press it: TRUST.md #34), in one save. Their
        shown or hidden choices are made first, as set_visibility makes them (a sensitive detail shown only with their
        confirmation), then the rest is kept as keep_change keeps a change (_keep: save_draft's every check, made on the
        draft as it now is when their phone's copy is older). A change of the kind of match isn't one of them: it is
        kept on its own first (keep_change), so the person sees what the new kind asks for before saving.

        When their model agent has other parts to bring in line (_brings_in_line), it is told, once, of everything they
        changed, and the listing goes to the Warden's entry check as soon as its turn ends, with its update (held to
        agent.keep_edit, as every such update) or, if it couldn't, as they left it (_finish_save): one save, answered
        "updating". Otherwise the listing goes to the Warden now (submit, as Start matching and Save changes send it),
        and once it's accepted the phone offers the same words in the other parts (_tell_agent; taking one puts it live
        too, answer_offers). A save that fails, the Warden's refusal included ("refused", its problems on the listing),
        changes nothing, their shown or hidden choices included, and nobody is told. Refused while their agent is
        replying, as submit is."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.agent_busy:
            raise DemoError("Your agent is still replying. Save your changes once it has.")
        body = body if isinstance(body, dict) else {}
        draft = body.get("draft") if isinstance(body.get("draft"), dict) else {}
        if self._kind_changed(mine, draft):
            raise DemoError("Check what the new kind of match asks for, then save.")
        kept = copy.deepcopy((mine.draft, mine.choices, mine.provisional))

        def undo():
            mine.draft, mine.choices, mine.provisional = copy.deepcopy(kept)
        try:
            if isinstance(body.get("visibility"), dict) and body["visibility"]:
                self.set_visibility(slot, mine.id, body["visibility"], body.get("confirmed"))
            changes = self._keep(slot, mine, draft)
        except DemoError:
            undo()
            raise
        if self._brings_in_line(st, mine, changes):
            self._tell_agent(slot, st, mine, changes, save_after=True)
            return "updating"
        try:
            result = self.submit(slot, self._listing_body(mine.draft), mine.id)
        except DemoError:
            undo()
            raise
        if result != "unchanged" and not (mine.entry or {}).get("accepted"):
            undo()  # the Warden refused it: their changes stay on their phone, its problems on the listing
            return "refused"
        self._tell_agent(slot, st, mine, changes)
        return result

    @staticmethod
    def _kind_changed(mine: _Listing, draft: dict) -> bool:
        """Whether a save from the phone changes the kind of match: its kind differs from the copy it was made from
        (draft["base"]), or with none, from the draft's."""
        def kind_of(d):
            rows = d.get("fields") if isinstance(d, dict) and isinstance(d.get("fields"), list) else []
            return next((f.get("value") for f in rows if isinstance(f, dict) and f.get("key") == "kind"), None)
        said = kind_of(draft)
        if said in (None, ""):
            return False
        base = draft.get("base")
        was = kind_of(base) if isinstance(base, dict) else kind_of(mine.draft) or (mine.draft or {}).get("kind")
        return was is not None and said != was

    def _finish_save(self, slot: str, mine: _Listing) -> None:
        """The save the person pressed while their agent brought their profile in line (save_profile): once its turn
        ends, the listing as the draft now has it goes to the Warden's entry check (submit). Under the session lock."""
        if not mine.save_after:
            return
        mine.save_after = False
        try:
            self.submit(slot, self._listing_body(mine.draft), mine.id)
        except DemoError as e:
            mine.entry = {"accepted": False, "problems": [str(e)]}

    @staticmethod
    def _listing_body(draft: dict) -> dict:
        """The listing as Start matching and Save changes send it (the web app's submitListing): each part the draft has
        on and with a value, with its shown or hidden."""
        fields = [{"key": f["key"], "value": copy.deepcopy(f.get("value")), "visibility": f.get("visibility"),
                   "confirmed": bool(f.get("confirmed"))}
                  for f in (draft or {}).get("fields", [])
                  if isinstance(f, dict) and f.get("enabled") and f.get("value") not in (None, "", [])]
        return {"intent_text": (draft or {}).get("intent_text", ""), "exactness": (draft or {}).get("exactness"),
                "fields": fields}

    @staticmethod
    def _body_value(body: dict, key: str):
        """A part's value in a draft as the phone sends it (save_draft's body), as agent.part_value reads a draft."""
        if key == agent.DESCRIPTION:
            return str(body.get("intent_text") or "") or None
        f = next((g for g in body.get("fields") or [] if isinstance(g, dict) and g.get("key") == key), None)
        if f is None or f.get("enabled", True) is False or f.get("value") in (None, "", []):
            return None
        v = f["value"]
        return [str(x) for x in v] if isinstance(v, (list, tuple)) else str(v)

    def _rebased(self, mine: _Listing, body: dict, base: dict, live: bool = False) -> tuple:
        """The phone's body with each part the person changed on an older copy (base) that the draft has changed since
        made on the draft as it now is (agent.rebase), and each part they didn't change as the draft has it (live: for
        a listing going live, one the draft has off or empty is left out, as the phone leaves it out). Exactness too:
        as the copy had it, it is the draft's as it now is (their agent may have lowered it meanwhile:
        agent.ground_exactness), and moved on the copy, it is theirs. Returns (body, {key: (the copy's value, theirs)})
        for the parts it made again, so keep_change reads what they replaced from what they saw."""
        body = {**body, "fields": [dict(f) for f in body.get("fields") or [] if isinstance(f, dict)]}
        if "exactness" in mine.draft and body.get("exactness") == base.get("exactness"):
            body["exactness"] = mine.draft["exactness"]
        edited = {}
        for key in [f.get("key") for f in body["fields"] if isinstance(f.get("key"), str)] + [agent.DESCRIPTION]:
            was, sent, now = self._body_value(base, key), self._body_value(body, key), agent.part_value(mine.draft, key)
            if agent._same(was, now) or agent._same(sent, now):
                continue
            row = agent._row(mine.draft, key) if key != agent.DESCRIPTION else None
            if agent._same(was, sent):  # not something they changed: as the draft has it
                if key == agent.DESCRIPTION:
                    body["intent_text"] = mine.draft.get("intent_text", "")
                    continue
                keep = row is not None and not (live and now is None)
                body["fields"] = [f if f.get("key") != key else {**f, "value": copy.deepcopy(row["value"]),
                                                                 "enabled": row.get("enabled", True)}
                                  for f in body["fields"] if f.get("key") != key or keep]
                continue
            value = agent.rebase(was, sent, now, agent._choices(mine.draft, key))
            edited[key] = (was, sent)
            if key == agent.DESCRIPTION:
                body["intent_text"] = value or ""
            else:
                body["fields"] = [f if f.get("key") != key else {**f, "value": copy.deepcopy(value)} for f in body["fields"]]
        return body, edited

    def _consistency_turn(self, slot: str, listing_id: str, changes: list) -> None:
        """The person's model agent brings the rest of their profile in line with a change they made (keep_change). It is
        told only what changed, from what to what, between two drafts it is given anyway (agent_llm.edit_message), and
        builds on the saved draft as with every message. Its save goes through build_draft and is held to one fixed rule
        (agent.keep_edit: build_draft refuses what breaks it, and whatever comes back is corrected by it here, for any
        agent, against the profile as it is shown when the turn ends), then kept like any agent draft: the person's
        choices of shown or hidden stand, those made meanwhile too. If anything had to be corrected, the chat says what actually changed (agent.updated_line), never what the
        agent claimed. The turn stays in its conversation without the wording (agent_llm.edit_note). If the agent is
        unavailable, the phone offers the change instead (agent.offers). A wish is never made a must here: keep_edit
        keeps every wish as the person kept it, required or not, and takes no new one, so the rule that a must comes
        from their own words (agent.ground_wishes) has nothing to do in this turn."""
        with self.lock:
            st = self.slots.get(slot) or self.handed_back.get(slot)
            mine = next((l for l in st.listings if l.id == listing_id), None) if st else None
            if mine is None:
                return  # the demo was reset, or the listing deleted
            generation, llm = self.generation, self.llm
            if llm is None or self._paused(st):  # became unavailable meanwhile, or paused for today
                mine.agent_busy = False
                mine.offers = self._offers(mine, changes, self._live_offers(mine))
                self._finish_save(slot, mine)
                return
            name, band, conversation = st.name, st.person.age_band, mine.agent_conversation
            saved = copy.deepcopy(mine.draft)
            current = {**self._without_guesses(mine), "choices": dict(mine.choices)}
            chosen_before = dict(mine.choices)
            in_use = self.details_in_use()
            text, start = edit_message(changes, agent.rereads(saved, changes), agent.reviews(saved, changes)), len(conversation)
            mine.agent_turn_start = start
            gender = self._gender_kw(llm, st)  # known, like their name and age band (agent_llm.who_line)
        reply = draft = None
        # A turn the app starts for them, on their own change: it counts on their plan's allowance like any other.
        with usage.metering() as meter:
            try:
                if "edit" in inspect.signature(llm.respond).parameters:
                    reply, draft = self._agent_call(st, llm.respond, conversation, text, name, band, current, in_use=in_use, edit=changes,
                                               **gender)
                else:  # an agent of its own that doesn't know the rule: corrected by it below all the same
                    reply, draft = self._agent_call(st, llm.respond, conversation, text, name, band, current, in_use=in_use, **gender)
            except AgentUnavailable as e:
                with self.lock:
                    if self.llm is llm and not self.real:  # real accounts: this turn only (TRUST.md #132)
                        self.llm, self.agent_status = None, f"Rule-based agent: {e}"
            except Exception:  # off the request: a turn that fails otherwise changes nothing and never leaves them waiting
                reply = draft = None
                del conversation[start:]  # nor anything half done in the conversation
        with self.lock:
            if st.deleted or generation != self.generation or mine not in st.listings:
                return
            mine.agent_busy = False
            if reply is None:
                mine.offers = self._offers(mine, changes, self._live_offers(mine))
                self._charge(st, meter.tokens, mine.chat)
                self._finish_save(slot, mine)
                return
            latest = [d for d in [*(draft or {}).get("earlier", []), draft] if d and not d.get("separate")][-1:]
            updated, now = False, mine.draft
            if latest:
                d = {k: v for k, v in latest[0].items() if k != "earlier"}
                agent.carry_over(d, self._without_guesses(mine), mine.choices)
                # A choice of shown or hidden made while it was replying wins, as after a message, and counts in the
                # rule: its update is checked against the profile as it is shown now, so nothing it wrote from a part
                # hidden meanwhile is taken into a shown one.
                meanwhile = {k: v for k, v in mine.choices.items() if chosen_before.get(k) != v}
                as_shown = self._with_choices(saved, meanwhile)
                checked = [{**c, "private": c["private"] or agent._private(as_shown, c["key"])} for c in changes]
                result, fixes = agent.keep_edit(self._with_choices(d, meanwhile), as_shown, checked)
                # It worked from the draft as the turn began: what changed on it since (kept or saved live meanwhile)
                # stays as it is now, over its update.
                result, lost = agent.keep_meanwhile(result, saved, now)
                result = self._with_choices(result, meanwhile)
                updated = bool(agent.changes_made(now, result))
                if updated or result != now:
                    mine.draft = result
                if fixes or lost:
                    reply = agent.updated_line(now, result)
            elif not reply.endswith((EDIT_UNSAVED_NOTE, SINGLED_OUT_NOTE)):
                reply = agent.NOTHING_ELSE  # it saved nothing, whatever its words say (a failed save says so itself)
            mine.chat.append({"from": "agent", "text": reply, "draft_updated": updated})
            if len(conversation) > start:
                # Once it's over, the turn stays in the conversation without any wording, old or new: which parts they
                # changed, and which their agent updated (agent.updated_line, from what actually changed). Its saves,
                # refused ones too, and its own words go, so a value the person replaced is never sent again.
                kept = (agent.updated_line(now, mine.draft) if updated
                        else next((n for n in (EDIT_UNSAVED_NOTE, SINGLED_OUT_NOTE) if reply.endswith(n)), agent.NOTHING_ELSE))
                conversation[start:] = [{"role": "user", "content": edit_note(changes)}, {"role": "assistant", "content": kept}]
            self._charge(st, meter.tokens, mine.chat)  # after its reply: a notice follows it
            self._finish_save(slot, mine)  # a save pressed with this change goes now, with its update

    def _offers(self, mine: _Listing, changes: list, offered=()) -> list:
        """What the phone offers after a kept change without a model agent (agent.offers), only where taking it would
        pass every check Save draft runs (_save_problems), so a tap never fails on its own. What it already offers
        (offered, still live) stays, and the new change is offered on top of it: a part already offered is offered
        with both changes made (agent.offers reads the draft as if those offers were taken), one offer per part."""
        before = {f["key"]: f for f in mine.draft.get("fields", [])}
        by_key = {o["key"]: o for o in offered}
        for offer in agent.offers(self._with_offers(mine.draft, list(offered)), changes):
            now = agent.part_value(mine.draft, offer["key"])
            by_key.pop(offer["key"], None)
            if not agent._same(offer["after"], now):
                by_key[offer["key"]] = {**offer, "before": now}
        out = []
        for key in agent.parts(mine.draft):
            offer = by_key.get(key)
            if offer is None:
                continue
            draft = self._with_offers(mine.draft, [offer])
            if not self._save_problems(mine, draft["fields"], draft.get("kind"), draft.get("intent_text", ""), before):
                out.append(offer)
        return out

    @staticmethod
    def _with_choices(draft: dict, choices: dict) -> dict:
        """A copy of the draft with these choices of shown or hidden made (a sensitive detail is only ever hidden by
        one: only the person shows it, on its own)."""
        draft = copy.deepcopy(draft)
        for f in draft.get("fields", []):
            vis = choices.get(f["key"])
            if vis is not None and (vis == HIDDEN or not f.get("sensitive")):
                f["visibility"] = vis
        return draft

    @staticmethod
    def _with_offers(draft: dict, offers: list) -> dict:
        """A copy of the draft with these offers taken."""
        draft = copy.deepcopy(draft)
        for offer in offers:
            if offer["key"] == agent.DESCRIPTION:
                draft["intent_text"] = offer["after"]
            for f in draft.get("fields", []):
                if f["key"] == offer["key"]:
                    f["value"] = copy.deepcopy(offer["after"])
        return draft

    @staticmethod
    def _live_offers(mine: _Listing) -> list:
        """The offers that still apply: each part still says what it did when it was offered."""
        return [o for o in mine.offers if agent.part_value(mine.draft, o["key"]) is not None
                and agent.part_value(mine.draft, o["key"]) == o["before"]]

    def answer_offers(self, slot: str, listing_id, keys, tapped: bool = False) -> None:
        """The person's answer to what their phone offered to change too (keep_change): the parts they chose (keys)
        take the offered wording, checked as Save draft checks it (if that fails, nothing changes), and the others stay
        offered; an empty answer lets them all go. Taking an offer isn't another change to offer more for. Only their
        draft changes (nothing reaches anyone else, the presenter's log or the Warden), except after a save, for their
        own tap on their phone (tapped): when the listing is live with nothing else unsaved (the offers came with their
        save, save_profile), what they take goes to the Warden's entry check and live with it, as Save changes sends it
        (submit), so that save needs no other. Their connected AI's answer stays on the draft."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.agent_busy:
            raise DemoError("Your agent is still replying. Try again once it has.")
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise DemoError("Nothing to change.")
        live = self._live_offers(mine)
        if not keys:
            mine.offers = []
            return
        chosen = [o for o in live if o["key"] in keys]
        mine.offers = live
        if not chosen:
            raise DemoError("That part has changed since, so nothing was changed.")
        draft = self._with_offers(mine.draft, chosen)
        problems = self._save_problems(mine, draft["fields"], draft.get("kind"), draft.get("intent_text", ""),
                                       {f["key"]: f for f in mine.draft.get("fields", [])})
        if problems:
            raise DemoError("; ".join(problems))
        saved = tapped and mine.id in self.board and not self._unsaved(mine)
        mine.draft = draft
        mine.provisional -= {o["key"] for o in chosen}
        mine.offers = [o for o in live if o not in chosen]
        if saved:
            self.submit(slot, self._listing_body(mine.draft), mine.id)

    def skip_questions(self, slot: str, listing_id, seen=None) -> None:
        """The person's own tap past what their agent still asks first (schema.ASK_FIRST): its questions come off their
        draft, so they can always reach Start matching themselves, also while their agent can't answer (today's
        allowance used, _paused) and with no model at all. Only their draft changes (nothing reaches anyone else, the
        presenter's log or the Warden), and their chat says so in a short line. Refused while their agent is replying,
        whose save would replace it. The only writer of agent.SKIPPED_LINE, so the line means the person's own tap (or
        their own words to their main agent to start, _main_start_matching, which passes no seen): seen
        is the questions their phone showed when they tapped (the app sends them), and a tap on questions since replaced
        (their agent asked something new, which they may not have read yet) skips nothing and says so."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.agent_busy:
            raise DemoError("Your agent is still replying. Try again once it has.")
        if not agent.asks_first(mine.draft):
            return
        if seen is not None and (not isinstance(seen, list) or [str(x) for x in seen] != agent.asks_first(mine.draft)):
            raise DemoError("Your agent has asked something new. Read it, then skip if you still want to.")
        mine.draft = {k: v for k, v in mine.draft.items() if k != ASK_FIRST}
        mine.chat.append({"from": "change", "text": agent.SKIPPED_LINE})

    def _free_text_problems(self, mine: _Listing, fields: list, intent: str) -> list:
        """The Warden's specific-person rules for a draft's description and other free text, read with the fields the
        Warden reads at entry: the draft's city and country as it shows them, and the places on the Warden's last
        shared list with those this live listing was accepted with (never sent to the phone), so a description Save
        draft keeps is one entry would admit (agent_llm.description_save_problems, worded for the person)."""
        own_words = [(f["key"], f.get("value")) for f in fields if f["key"] in OWN_WORDS and f.get("enabled", True)]
        where = [(f["key"], f.get("value"), f.get("visibility")) for f in fields
                 if f["key"] in PLACE_KEYS and f.get("enabled", True)]
        places = [*self.warden.listed_places(), *(self.warden.kept_places(mine.id) if mine.id in self.board else [])]
        return description_save_problems(intent, own_words, where, places, for_person=True)

    @staticmethod
    def _list_problems(rows: list, before: dict, kind, in_use) -> list:
        """One name, one meaning for a save from the phone: only for an open detail whose definition (its name,
        how it compares, its steps) differs from the stored draft's, checked against today's shared list
        (in_use: called only then, so an ordinary save never builds it). Save draft keeps each definition as
        its agent wrote it (the phone changes only values), so today no row qualifies: the rule stands for any
        save that would change one. The problem is worded for the person, never quoting the list (phones never
        get it)."""
        how = lambda r: (r.get("compare"), tuple(canonical(s) for s in r.get("steps") or ()))
        changed = [r for r in rows if before.get(r["key"]) is None or how(r) != how(before[r["key"]])]
        if not changed:
            return []
        listed = in_use()
        return [f"Ask your agent to update the detail \u201c{r['name']}\u201d: other people's agents use that name "
                "another way." for r in changed if listed_name_problems([r], listed)]

    @staticmethod
    def _open_values(row: dict, value) -> list:
        """An open detail's values as the phone sent them, in the form they go live in: each in display form,
        and a step written in another case or spacing as that step. Whether they're allowed is the rule's to
        say (schema.detail_problems), never decided here."""
        given = value if isinstance(value, list) else [] if value in (None, "") else [value]
        values = [display_form(x)[:200] for x in given if isinstance(x, str) and x.strip()]  # every one: no limit
        steps = row.get("steps") or []
        return [next((s for s in steps if canonical(s) == canonical(v)), v) for v in values]

    @staticmethod
    def layout(kind) -> dict:
        """The profile's rows for a kind of match, for the editor when the person changes the kind."""
        return agent.kind_layout(kind)

    # -- 3. entering the room -----------------------------------------------------

    def submit(self, slot: str, body: dict, listing_id=None):
        """Start matching, or Save changes: the listing as the phone sends it goes to the Warden's entry check, and if
        it's accepted, live. Refused while the person's agent is replying or updating their profile, as Save draft is:
        its update would be made from the draft as it was. Changes made on an older copy of the draft (body["base"])
        are made on the draft as it now is first, as keep_change makes them (_rebased). A save of exactly what is live
        (warden.unchanged) changes nothing: it isn't another update (never counted against the day's limit, never
        restarting matching or dropping questions), says so at most once (not again straight after a save's own line,
        so repeated taps add nothing) and answers "unchanged"."""
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if mine.agent_busy:
            raise DemoError("Your agent is still replying. Save your changes once it has.")
        body = _without_invisible(body)  # shown text as a phone shows it (TRUST.md #116)
        if isinstance(body, dict) and isinstance(body.get("base"), dict) and mine.draft:
            body, _ = self._rebased(mine, body, body["base"], live=True)  # made on the draft as it now is
        listing = self._listing_from_json(st, mine, body)
        if unchanged(listing, self.board, st.person_id):
            self._sync_draft(mine, self.board.listing(mine.id))
            mine.entry = {"accepted": True, "problems": []}
            if not (mine.chat and mine.chat[-1].get("live")):
                mine.chat.append({"from": "agent", "text": "Nothing changed, so your listing stays as it was.",
                                  "live": True})
            return "unchanged"
        before = self.board.listing(mine.id) if mine.id in self.board else None
        start = len(self.warden.receipts)
        result = self.warden.admit(st.person, listing, self.board)
        receipts = self._receipts_since(start, slot)
        mine.entry = {"accepted": result.accepted, "problems": result.problems}
        n_hidden = sum(1 for f in listing.fields if f.visibility == HIDDEN)
        title = self._title(mine.draft, listing)
        if result.accepted:
            mine.followups = []
            self._refresh_intros(mine.id)
            self._sync_draft(mine, listing)
            self._event("in", f"{st.name}'s listing accepted: {title}",
                        f"{len(listing.fields)} details ({n_hidden} hidden) passed the Warden's entry check.",
                        receipts=receipts, slots=[slot])
            if before is None:
                text = (f"Your listing is live: \u201c{self._live_title(listing)}\u201d. I'll tell you when Belong finds "
                        "someone who is also looking for you.")
            else:
                changed = self._what_changed(before, listing)
                text = ("Saved, and live now. What changed: " + _join(changed) + "."
                        if changed else "Saved, and live now.")
            mine.chat.append({"from": "agent", "text": text, "live": True})
        else:
            self._event("blocked", f"{st.name}'s listing was refused",
                        "; ".join(result.problems), receipts=receipts, slots=[slot])

    def _listing_from_json(self, st: _Slot, mine: _Listing, body: dict) -> Listing:
        """The listing as the phone sends it. An open detail goes live only as its agent wrote it on this
        listing's draft (its name, about, how it compares and its steps); the phone gives its values and shown
        or hidden. One not on the draft is left out, so a phone's old copy can't bring back a detail or a scale
        the agent has since changed. The Warden checks everything at entry."""
        drafted = {f["key"]: f for f in (mine.draft or {}).get("fields", []) if is_detail_key(f.get("key"))}
        fields, confirmed = [], []
        for f in body.get("fields", []) if isinstance(body.get("fields"), list) else []:
            if not isinstance(f, dict):
                continue
            key, value, vis = f.get("key"), f.get("value"), f.get("visibility")
            if is_detail_key(key):
                row = drafted.get(key)
                values = self._open_values(row, value) if row else []
                if values:
                    fields.append(agent.detail_field({**row, "value": values, "visibility": vis}))
                continue
            spec = FIELD_REGISTRY.get(key)
            if spec is None or value in (None, "", []):
                continue
            if spec.multi:
                value = tuple(str(x) for x in (value if isinstance(value, list) else [value]))
            elif not isinstance(value, str):
                value = str(value)
            if key == "wants_age":
                value = age_span_choice(value) or value  # "33 to 42" typed by hand; the Warden checks the form
            if spec.sensitive and vis == SHOWN and f.get("confirmed"):
                confirmed.append(key)
            fields.append(Field(key=key, value=value, visibility=vis, sensitive=spec.sensitive))
        # A detail only another kind has never goes live (agent.carries, the same rule as every draft): the kind
        # on the listing, or with none, the kind its description reads as.
        intent = str(body.get("intent_text", ""))
        kind = next((f.value for f in fields if f.key == "kind"), None) or parse_intent(intent).kind
        fields = [f for f in fields if agent.carries(kind, f.key)]
        # Their gender is the ID check's, whatever the phone sent (the Warden refuses any other, kyc_problems): on a
        # dating listing always, shown or hidden as they chose.
        sent = next((f for f in fields if f.key == "gender"), None)
        if st.person.gender in GENDERS and (sent is not None or kind == "dating"):
            vis = sent.visibility if sent is not None else mine.choices.get("gender", FIELD_REGISTRY["gender"].default)
            fields = [f for f in fields if f.key != "gender"] + [Field("gender", st.person.gender, vis, False)]
        version = self.board.listing(mine.id).version + 1 if mine.id in self.board else 1
        try:
            exactness = float(body.get("exactness", 0.6))
        except (TypeError, ValueError):
            exactness = -1.0  # the Warden's schema check will refuse it
        return Listing(person_id=mine.id, intent_text=intent,
                       exactness=exactness, fields=tuple(fields), updated_at=self.clock.now(),
                       version=version, confirmed_shown=tuple(confirmed), owner_id=st.person_id,
                       notify_close=mine.prefs["notify_close"], notify_questions=mine.prefs["notify_questions"],
                       verified_only=mine.prefs["verified_only"] and self.verify_on, holders_only=self._token_of(mine.badge),
                       active=self.board.listing(mine.id).active if mine.id in self.board else True)

    # -- 4. the Matchmaker runs ---------------------------------------------------

    def _demo_listing_ids(self) -> set:
        return {l.id for st in self.slots.values() for l in st.listings if l.id in self.board}

    def _focus_listing_ids(self) -> set:
        """The listings a Matchmaker run finds matches for (its focus, handed to it as plain data): the phones' own,
        never a simulated test person's (add_test_people). Those are candidates only, for real people's listings: no
        pair of two of them, and no question about one of them alone, is ever sent to the Matchmaker AI, while a pair of
        a real listing and a test person's is judged both ways like any other (TRUST.md #127)."""
        return self._demo_listing_ids() - set(getattr(self, "test_people", ()))

    def _deliver(self, p, made_at: int):
        """One proposal through the Warden's introduction check, and on to both phones if it passes (or held back, with
        why): every introduction goes this way, the Matchmaker's and an opportunity's alike. made_at: the board change
        the proposal was made from (the session's own record: the board its run read). The Introduction, or None. One
        refused only because a listing or person changed since (proposal_current) isn't held back: the next run judges
        the pair on the board as it is."""
        pair = frozenset((p.person_a, p.person_b))
        if any(self._within_hour(self.at_limit.get(x)) and self.warden.at_approach_limit(x)
               for x in (p.person_a, p.person_b)):
            return None  # at the daily limit: not tried again for an hour of demo time, or until it frees
        start = len(self.warden.receipts)
        intro = self.warden.exit_introduction(p, self.board, made_at)
        owners = [o for o in (self._owner_of(p.person_a), self._owner_of(p.person_b)) if o[0]]
        slots = [s for s, _ in owners]
        receipts = self._receipts_since(start, None)
        # A close match is news only to its recipient: the other person's phone gets nothing of it, sent or held
        # back, not even the receipts of the Warden's checks (the public log still has them, with no content). And an
        # introduction held back reaches neither phone, nor any browser's view of the log, whatever it was held back
        # for: it would tell that a pair reached the Warden, which for dating means both ages fitted (TRUST.md #172).
        for s, listing in owners:
            if not p.close or listing.id == p.close:
                self.slots[s].receipts += self._for_phone(receipts, refused=intro is None)
        if intro is None:
            failed = [r["check"] for r in receipts if r["result"] == "fail"]
            # The board's change count too: a check that reads other listings (a crowd of hidden details) can pass
            # once the board changes, so the pair is tried again then (_still_held).
            if failed != ["proposal_current"]:
                self.held_back[pair] = (self._versions(p), tuple(failed), self.clock.now(), self.board.changes)
            if "approach_limit" in failed:
                # Only the listing that is at its limit pauses, and only while it still is: so pausing it changes
                # nothing the Warden wouldn't refuse anyway. Pausing the other listing too would hold back its other
                # pairs only when this pair got this far, which for dating means both ages fitted (TRUST.md #172).
                self.at_limit.update({x: self.clock.now() for x in (p.person_a, p.person_b)
                                      if self.warden.at_approach_limit(x)})
            self._event("blocked", f"Introduction {self._name(p.person_a)} + {self._name(p.person_b)} held back",
                        f"Failed: {', '.join(failed)}", receipts=receipts, slots=slots, presenter_only=True)
            return None
        self.held_back.pop(pair, None)
        self.introduced_pairs.add(pair)
        self.intros[intro.intro_id] = intro
        # The board it was made from and the one it first went out at, for the audit (leaks A34).
        self.intro_made[intro.intro_id] = {"made_at": made_at, "sent": intro.board_change}
        self.intro_reasons[intro.intro_id] = list(p.reason_fields)
        fit = p.shown_score
        self.intro_fit[intro.intro_id] = float(fit) if type(fit) in (int, float) and math.isfinite(fit) else 0.0
        for _, listing in owners:
            listing.intro_ids.append(intro.intro_id)
            # A one-way close match is only news to its recipient; the other person isn't told, so nothing on
            # their phone changes (not even "Want to include close matches?" going away).
            if not intro.one_way_to or intro.one_way_to == listing.id:
                listing.followups = [q for q in listing.followups if q["question_id"] != "broaden"]  # no longer true
                self._tell(listing, "match", self._waiting_intros(listing))
        if intro.one_way_to:
            to_a = intro.one_way_to == intro.person_a
            self._event("out", f"Close match for {self._name(intro.one_way_to)}",
                        f"Sent only to {self._name(intro.one_way_to)}, who opted in. "
                        f"{self._name(intro.person_b if to_a else intro.person_a)} isn't told unless they say yes:",
                        payload=[{"to": self._name(intro.one_way_to), "view": intro.a_view if to_a else intro.b_view}],
                        receipts=receipts, slots=slots)
            if self._slot_of(intro.one_way_to) is None:
                # A synthetic recipient decides for themselves (simulated).
                self._record(intro.intro_id, intro.one_way_to, self.rng.random() < 0.6)
            return intro
        self._event("out", f"Introduction: {self._name(p.person_a)} + {self._name(p.person_b)}",
                    "This is everything sent out about this match:",
                    payload=[{"to": self._name(intro.person_a), "view": intro.a_view},
                             {"to": self._name(intro.person_b), "view": intro.b_view}],
                    receipts=receipts, slots=slots)
        return intro

    def run_matchmaker(self, quiet: bool = False) -> bool:
        """Call with the lock held: one whole Matchmaker run with the lock held throughout (the demo's check-ins, the
        presenter's "match"); match_begin, match_compute and match_apply in one go. quiet: the automatic run. It only
        leaves a trace in the presenter's log when something happens: a new introduction or question, or one the Warden
        held back. Returns whether it sent anything (then there may be more waiting for the next run), and False at
        once while a run off the lock (server._beat) is going. First, once the year in force has
        moved on, every age band and age the new year has moved (refresh_age_bands), so matching reads them for this
        year."""
        run = self.match_begin(quiet, off_lock=False)
        if run is None:
            return False
        try:
            self.match_compute(run)
        except BaseException:
            self.match_abandon(run)
            raise
        return self.match_apply(run)

    def matching_busy(self) -> bool:
        """Is a Matchmaker run going (between match_begin and match_apply or match_abandon)? With the lock held this
        can't change: a run begins, and ends, only with the lock held."""
        return self.match_lock.locked()

    def match_begin(self, quiet: bool = True, off_lock: bool = True):
        """Call with the lock held: the first part of a Matchmaker run (SPEC §3), or None when there is nothing to run
        (a run is going already: never two at once; or the board isn't only seated accounts'). Raises DemoError when no
        phone has a listing yet. Reads what the run needs from the session now: the listings it matches for, today's
        introductions, the pairs already introduced and the board, as a read-only snapshot (Marketboard.snapshot) when
        the run is computed off the lock (off_lock, and every client of the Matchmaker AI's answers on a thread of its
        own: never one that answers inline, whose Warden check needs the lock), its judge and embedder then on hold
        (_OffLock.hold) until match_apply."""
        if not self.match_lock.acquire(blocking=False):
            return None
        held = []
        try:
            self.refresh_age_bands()
            if not self._board_is_real():
                self.match_stopped, self.match_stopped_at = self._board_not_real_why(), self.clock.now()
                self.match_lock.release()
                return None
            focus = self._focus_listing_ids()
            if not focus:
                self.match_stopped, self.match_stopped_at = "no listing to match", self.clock.now()
                raise DemoError("Neither phone has a listing yet.")
            self._advance_demo_clock(quiet)
            self.refresh_age_bands()  # a run that crosses 1 January matches in the new year
            focus = self._focus_listing_ids()  # (a listing the new year's re-check refused is off the board)
            if not focus:
                self.match_stopped, self.match_stopped_at = "no listing to match", self.clock.now()
                self.match_lock.release()
                return None
            self.last_run = self.clock.now()
            self.match_stopped, self.match_stopped_at = None, None
            matcher = self.matcher
            clients = [c for c in (getattr(matcher, "judge", None), getattr(matcher, "embedder", None)) if c is not None]
            off = bool(off_lock) and isinstance(matcher, LLMMatcher) \
                and all(isinstance(c, _OffLock) and not c.answers_inline() for c in clients)
            # Only the phones' matches, not everyone's; listings introduced a lot today rank a little lower. A pair
            # already introduced is never read as a pair again (known): not judged, counted or proposed (TRUST.md #169).
            # "Include close matches?" is withheld only from a listing with an introduction its person knows of (seen):
            # one capped, held back or sent one way to the other person looks like no match yet (TRUST.md #172).
            seen = frozenset(lid for intro in self.intros.values() for lid in (intro.person_a, intro.person_b)
                             if self._knows(intro, lid))
            run = _Run(quiet=quiet, focus=frozenset(focus), load=self._introductions_today(), seen=seen,
                       known=frozenset(self.introduced_pairs), change=self.board.changes, generation=self.generation,
                       matcher=matcher, board=self.board.snapshot() if off else self.board, off=off,
                       held=clients if off else [])
            for c in run.held:
                c.hold()
                held.append(c)
            return run
        except BaseException:
            for c in held:
                c.discard()
            self.match_lock.release()
            raise

    @staticmethod
    def match_compute(run: "_Run") -> None:
        """The Matchmaker's own work, reading only what match_begin handed it: without the session lock for a run off
        the lock (its requests, counts and decisions staged: LLMMatcher.match's publish=False), with it otherwise. No
        Warden, nothing of the session's own."""
        if run.off:
            run.result = run.matcher.match(run.board, focus=run.focus, load=run.load, known=run.known, publish=False,
                                           seen=run.seen)
        else:
            run.result = run.matcher.match(run.board, focus=run.focus, load=run.load, known=run.known, seen=run.seen)

    def match_abandon(self, run: "_Run") -> None:
        """Call with the lock held: a run that ends without match_apply (its compute failed or was stopped): its staged
        requests dropped (never sent), its judge and embedder off hold, and the next run free to begin."""
        if run.done:
            return
        run.done = True
        try:
            if run.off:
                run.matcher.discard_staged()
                for c in run.held:
                    c.discard()
        finally:
            self.match_lock.release()

    def match_apply(self, run: "_Run") -> bool:
        """Call with the lock held: the last part of a run. A run whose session was reset meanwhile counts for nothing
        (its staged requests dropped). Otherwise its requests go into the Matchmaker's record (LLMMatcher.publish) and
        only then to the judge's queue (_OffLock.release: each screened by the Warden against the board then), and its
        proposals and questions go through the Warden's checks against the board as it is now, never as it was: one
        whose listing, or whose owner's account facts, changed since the board the run read (Marketboard.changed_since)
        is dropped here, unsent and not held back, for the next run to judge as the board is; and the Warden itself
        refuses any that still is (proposal_current, made_at). Whether it sent anything."""
        if run.done:
            return False
        published = False
        try:
            if run.generation != self.generation or run.matcher is not self.matcher:
                return False  # reset meanwhile: the board it read is gone
            if run.off:
                run.matcher.publish()
                published = True
            self._embed_take()  # before the Matchmaker can let this run's embedding requests go
            return self._apply_run(run)
        finally:
            run.done = True
            try:
                if run.off:
                    if not published:
                        run.matcher.discard_staged()
                    for c in run.held:
                        c.release() if published else c.discard()
            finally:
                self.match_lock.release()

    def add_test_people(self, people) -> tuple:
        """Call with the lock held. The simulated test people (server.load_test_people: BELONG_TEST_PEOPLE or, for
        pre-alpha testing, the packaged file on every server), in a session of real accounts only: each
        {"name", "gender", "birthday", "listing": the body submit takes}. Each is a simulated person with no account and
        no phone, like the demo's synthetic people: their listing goes through the Warden's entry check like any other
        (a refused one is skipped), with close matches on (and a close match sent to them answered by themselves,
        _deliver), they answer a match by themselves and reply in chat through persona_chat, as the
        demo's do. Kept for the session, so every reset (a fresh board) adds them again. (added, [(name, why)
        refused])."""
        if not self.real:
            raise DemoError("Test people are for a session of real accounts.")
        self._test_people_spec = [p for p in people] if isinstance(people, list) else []
        self._admit_test_people()
        if self.keeps_session:  # kept matches and questions with them, back now their listings are
            for pid in self.test_people:  # and the Warden's limits on them as they stood
                if pid in self._test_windows_kept:
                    self.warden.restore_windows(pid, self._test_windows_kept.pop(pid))
            self._restore_waiting_intros()
            self._restore_waiting_followups()
        return len(self.test_people), list(self.test_people_refused)

    def _admit_test_people(self) -> None:
        from types import SimpleNamespace
        self.test_people, self.test_people_refused = {}, []
        self._test_birthdays = {}
        for n, entry in enumerate(self._test_people_spec, 1):
            name = str(entry.get("name") or "")[:30] if isinstance(entry, dict) else ""
            pid = f"test{n}"
            try:
                if not isinstance(entry, dict) or not isinstance(entry.get("listing"), dict):
                    raise DemoError("no listing")
                first, band, gender, born = self._stated(entry.get("name"), entry.get("birthday"), entry.get("gender"))
                person = self._aged(Person(id=pid, verified=False, age_band=band, created_at=self.clock.now(),
                                           gender=gender, door=self.sign_up_doors[0]), born)
                mine = _Listing("test", n, listing_id=pid)
                # Close matches on for every simulated test person (the owner's choice): a close match for them goes
                # one way to them, they answer it by themselves (_deliver), and only their yes, through the Warden's
                # check (_record), passes it on to the real person. Real accounts' listings keep every switch off
                # until their person turns it on (_Listing.prefs, TRUST.md #24).
                mine.prefs["notify_close"] = True
                body = _without_invisible(entry["listing"])
                if isinstance(body.get("fields"), list):  # the age band as of today, from the birthday, like an account's
                    body = {**body, "fields": [f for f in body["fields"] if not (isinstance(f, dict) and
                                                                                   f.get("key") == "age_band")]
                            + [{"key": "age_band", "value": band, "visibility": SHOWN}]}
                mine.draft = {"fields": [f for f in body.get("fields", []) if isinstance(f, dict)]
                              if isinstance(body.get("fields"), list) else []}
                listing = self._listing_from_json(SimpleNamespace(person=person, person_id=pid), mine, body)
            except DemoError as e:
                self.test_people_refused.append((name or pid, str(e)))
                continue
            self._log_birthday(pid, born)
            # Receipted like anyone's admission, in the Warden's log apart (receipts_apart): test people are admitted
            # again at every start and never kept, so their receipts never go into the kept log.
            result = self.warden.receipts_apart_while(lambda: self.warden.admit(person, listing, self.board))
            if not result.accepted:
                self.test_people_refused.append((first, "; ".join(result.problems)))
                continue
            self.test_people[pid] = first
            self._test_birthdays[pid] = born  # in memory only: their age moves with the year (refresh_age_bands)
        if self.test_people:  # one line for all of them, not one per person
            self._event("in", "Test people's listings accepted",
                        f"{len(self.test_people)} simulated test people (pre-alpha testing), each through the Warden's "
                        "entry check.", slots=[])

    def _board_is_real(self) -> bool:
        """In a session of real accounts: every listing on the board belongs to an account seated here, so a listing
        planted any other way never meets a real one (TRUST.md #127). Always true in the demo. A failure says so on the
        server's error output, with a count only."""
        if not self.real:
            return True
        slots, owners = getattr(self, "slots", {}), getattr(self, "account_of", {})
        seated = {slots[s].person.id for s in owners if s in slots and slots[s].person}
        seated |= set(getattr(self, "test_people", {}))  # the simulated test people (add_test_people)
        stray = sum(1 for l in self.board.listings() if self.board.person(l.person_id).id not in seated)
        if stray or self.personas or getattr(self, "take_overs", {}):
            print(f"Matching stopped: {stray} listing(s) on the real board belong to no account here.", file=sys.stderr,
                  flush=True)
            return False
        return True

    def _board_not_real_why(self) -> str:
        """Why _board_is_real failed, in fixed words (MATCH_STOPPED): what stopped the run, never whose listing."""
        if getattr(self, "take_overs", {}):
            return "board not real: a simulated person is taken over"
        if self.personas:
            return "board not real: synthetic people on the board"
        return "board not real: listings with no account here"

    def _advance_demo_clock(self, quiet: bool) -> None:
        """The demo's simulated clock moves on with each run (ten minutes, or an hour on demand), so a short visit shows
        days of matching. Never in a session of real accounts: their clock is real time (TRUST.md #131)."""
        if self.real:
            return
        self.clock.advance(minutes=10) if quiet else self.clock.advance(hours=1)

    def _apply_run(self, run: "_Run") -> bool:
        result, demo_ids, quiet, made_at = run.result, run.focus, run.quiet, run.change
        events_before, sent_before = len(self.events), (len(self.intros), len(self.outputs["followups"]))
        mine = [p for p in result.proposals if {p.person_a, p.person_b} & demo_ids]
        self.last_proposals, self.last_proposals_at = mine, made_at

        def stale(*ids) -> bool:  # a listing in it, or its owner, changed since the board the run read
            return any(self.board.changed_since(x, made_at) for x in ids if x)
        # New pairs only, in the Matchmaker's own order (a few introductions per listing at a time: below).
        fresh = [p for p in mine
                 if frozenset((p.person_a, p.person_b)) not in self.introduced_pairs
                 and not stale(p.person_a, p.person_b) and not self._still_held(p)]
        # "Include close matches?" was weighed against every pair of its listing the run read (whether any is still on
        # its way to the judge): one of those listings changed since, and on the board as it is that pair is new to the
        # judge, so the question waits for the next run like any other output of the older board.
        weighed = {}
        for pair in getattr(run.matcher, "decisions", None) or {}:
            if isinstance(pair, tuple) and len(pair) == 2:
                weighed.setdefault(pair[0], set()).add(pair[1])
                weighed.setdefault(pair[1], set()).add(pair[0])
        followups = [fu for fu in result.followups if not stale(fu.person_id, fu.about)
                     and not (fu.question_id == "broaden" and stale(*weighed.get(fu.person_id, ())))]
        self._event("inside", "Matchmaker ran",
                    f"Read all {len(run.board.listings())} listings, including hidden details. "
                    f"Proposed {len(result.proposals)} pairs; {len(fresh)} new ones involve the demo phones. "
                    f"{self._ai_note()}Nothing it read can be sent to anyone except through the Warden's checks.",
                    payload=[self._proposal_summary(p) for p in fresh],
                    pairs=[[x for x in (self._slot_of(p.person_a), self._slot_of(p.person_b)) if x] for p in fresh])
        noted = len(self.events)

        for fu in followups:
            if fu.question_id != "broaden":
                self._ask(fu, made_at)

        # At most PER_RUN introductions per listing in one run, counting only those the Warden let out: a pair held
        # back never takes another pair's place, since that it got as far as the Warden says, for dating, that both
        # ages fitted (TRUST.md #172).
        per = {}
        for p in fresh:
            if per.get(p.person_a, 0) >= PER_RUN or per.get(p.person_b, 0) >= PER_RUN:
                continue
            if self._deliver(p, made_at) is not None:
                per[p.person_a], per[p.person_b] = per.get(p.person_a, 0) + 1, per.get(p.person_b, 0) + 1
        # "Want to include close matches?" (or turning them on, by the person's settings) only once this run's
        # introductions are out, so the Warden's "no match yet" check sees them: a Matchmaker that proposes it with a
        # match in the same run is refused, whatever order it hands them over in.
        for fu in followups:
            if fu.question_id == "broaden":
                self._ask(fu, made_at)
        sent = (len(self.intros), len(self.outputs["followups"])) != sent_before
        if quiet and len(self.events) == noted:
            del self.events[events_before:]  # nothing happened: no trace in the log
            return sent
        decided = self.matchmaker_state().get("decided", {})
        waiting = sum(decided.get(k, 0) for k in ("waiting", "cap", "failed", "unanswered", "embedding", "no_judge"))
        listed = [s for s, st in self.slots.items() if any(l.id in demo_ids for l in st.listings)]
        if not mine and self.matcher.judge is None:
            self._event("inside", "Matching is off",
                        "There is no Matchmaker AI, so nobody is matched and nobody is asked about close matches.",
                        slots=listed)
        elif not mine and waiting:
            self._event("inside", "Waiting for the Matchmaker AI",
                        f"It is still judging {waiting} pair{'' if waiting == 1 else 's'} for the demo phones. The "
                        "Matchmaker runs again when its answer comes. A listing is asked about close matches only once "
                        "its likeliest candidates are judged and none of its pairs is still on its way.",
                        slots=listed)
        elif not mine and not any(l.followups for st in self.slots.values() for l in st.listings):
            # With kept accounts one line per phone, for the presenter's unfiltered log only: a browser's view never shows a
            # line of the Matchmaker's own work (_events_for, TRUST.md #170).
            for group in ([listed] if self.store is None else [[s] for s in listed]):
                self._event("inside", "No match yet for the demo phones" if self.store is None else
                            f"No match yet for {self.slots[group[0]].name}",
                            "Nobody on the board meets their intent and is also looking for them.", slots=group)
        return sent

    def _ai_note(self) -> str:
        """What the Matchmaker AI did in the last run, for the presenter's log (or that matching is off)."""
        state = self.matchmaker_state()
        if not state["ai"]:
            return "Matching is off: there is no Matchmaker AI, so nothing is matched. "
        how = state["decided"]
        judged, kept, waiting = how.get("judge", 0), how.get("kept", 0), how.get("waiting", 0)
        later = how.get("cap", 0) + how.get("failed", 0) + how.get("unanswered", 0) + how.get("embedding", 0)
        note = f"The Matchmaker AI judged {judged + kept} pairs the structured bounds allow ({kept} from its earlier " \
               "answers)"
        if waiting:
            note += f", {waiting} wait for its answer"
        if later:
            note += f"; {later} wait for a later run (over this run's cap, or no answer yet)"
        # What goes to the Matchmaker AI is the one thing that leaves without being sent to a person: say so.
        return note + (". It is sent only shown details and descriptions, and each request goes only once it passes "
                       "the Warden's check. ")

    def _ask(self, fu: FollowUp, made_at: int) -> None:
        """A question the Matchmaker proposed, for one of the phones: through the Warden's checks (_exit_followup), or,
        for "Want to include close matches?" when the person's settings say always, turned on instead
        (_close_by_setting). Not asked again once answered, while it waits on someone else's no, or when it was held
        back before and nothing has changed since."""
        slot, listing = self._owner_of(fu.person_id)
        if slot is None or any(q["question_id"] == fu.question_id for q in listing.followups):
            return
        if (fu.question_id, fu.about) in listing.asked:
            return  # answered before: not asked again
        # One person at a time: the second is asked only after the first said no. (A synthetic
        # person who'd be asked first declines, as they do in the simulation.)
        if fu.after and self._slot_of(fu.after) is not None and (fu.after, fu.person_id) not in self.declined:
            return
        key = (fu.person_id, fu.question_id, fu.about)
        if self.held_questions.get(key) == self.board.listing(fu.person_id).version:
            return  # held back before, and nothing has changed since
        if fu.question_id == "broaden" and self.slots[slot].settings["always_close"]:
            self._close_by_setting(fu, slot, listing, made_at)
            return
        self._exit_followup(fu, slot, listing, made_at)

    def _versions(self, p: Proposal) -> tuple:
        return tuple(self.board.listing(x).version if x in self.board else -1 for x in (p.person_a, p.person_b))

    def _still_held(self, p: Proposal) -> bool:
        """Held back before and nothing changed: neither listing was updated, and (for the daily
        introduction limit) less than an hour of demo time has passed, or (for any other check) nothing on the board
        has changed, so it isn't sent again yet."""
        held = self.held_back.get(frozenset((p.person_a, p.person_b)))
        if held is None or held[0] != self._versions(p):
            return False
        return self._within_hour(held[2]) if "approach_limit" in held[1] else held[3] == self.board.changes

    def _within_hour(self, when) -> bool:
        if not when:
            return False
        from datetime import datetime, timedelta
        now = datetime.fromisoformat(self.clock.now().rstrip("Z"))
        return now - datetime.fromisoformat(when.rstrip("Z")) < timedelta(hours=1)

    def _introductions_today(self) -> dict:
        """{listing id: introductions it got in the last 24 hours of demo time}, from the Warden's own
        send times, so the Matchmaker can rank busy listings a little lower (fair ranking)."""
        from datetime import datetime, timedelta
        now = datetime.fromisoformat(self.clock.now().rstrip("Z"))
        load = {}
        for intro in self.intros.values():
            if intro.sent_at and now - datetime.fromisoformat(intro.sent_at.rstrip("Z")) < timedelta(days=1):
                for pid in (intro.person_a, intro.person_b):
                    load[pid] = load.get(pid, 0) + 1
        return load

    @staticmethod
    def _tell(listing: _Listing, kind: str, waiting: int) -> None:
        """A notice from the person's own agent in that listing's chat (not sent to the model). waiting: how
        many of that kind (matches or questions) are waiting on the person now, so the number is always
        true. Notices of one kind since anything else was said are one line, moved to the end, so a busy
        listing isn't flooded with the same sentence."""
        for n in range(len(listing.chat) - 1, -1, -1):
            m = listing.chat[n]
            if not m.get("notice"):
                break
            if m["notice"] == kind:
                listing.chat.pop(n)
                break
        one, several = NOTICES[kind]
        waiting = max(1, waiting)  # told right after one arrives
        listing.chat.append({"from": "agent", "text": one if waiting == 1 else several.format(n=waiting),
                             "notice": kind, "count": waiting})

    def _waiting_intros(self, mine: _Listing) -> int:
        """Introductions on this listing waiting on the person's answer, as their phone shows them."""
        return sum(item["status"] == "pending" for item in self._listing_state(mine)["intros"])

    def _exit_followup(self, fu: FollowUp, slot: str, listing: _Listing, made_at: int) -> None:
        start = len(self.warden.receipts)
        out = self.warden.exit_followup(fu, self.board, made_at)
        if out is None:
            self._held_question(fu, slot, start)
            return
        d = out.to_dict()
        self.outputs["followups"].append(d)
        self._followup_made(fu, made_at)
        self._put_question(d, fu, slot, listing, self._receipts_since(start, slot))

    def _held_question(self, fu: FollowUp, slot: str, start: int) -> None:
        """The Warden refused a question (receipts from start on): it isn't tried again until the listing changes (unless
        it was refused only because a listing or person changed since its run read the board: proposal_current)."""
        receipts = self._receipts_since(start, slot)
        failed = [r["check"] for r in receipts if r["result"] == "fail"]
        if failed != ["proposal_current"]:
            self.held_questions[(fu.person_id, fu.question_id, fu.about)] = self.board.listing(fu.person_id).version
        self._event("blocked", f"Question to {self.slots[slot].name} held back", f"Failed: {', '.join(failed)}",
                    receipts=receipts, slots=[slot])

    def _put_question(self, d: dict, fu: FollowUp, slot: str, listing: _Listing, receipts: list) -> None:
        """A question the Warden let out (d), on the listing for the person to answer, and their agent says so."""
        listing.followups.append({"question_id": d["question_id"], "question_text": d["question_text"],
                                  "offer_add": d["offer_add"], "seek_add": d["seek_add"], "pay": d["pay"], "about": fu.about})
        self._tell(listing, "question", len(listing.followups))
        self._event("out", f"Question to {self.slots[slot].name}", "A fixed-menu question, worded by the Warden:",
                    payload={"question": d["question_text"]}, receipts=receipts, slots=[slot])

    def _followup_made(self, fu: FollowUp, made_at: int) -> None:
        """The board a question let out was made from, and its listings, for the audit (leaks A34)."""
        self.followup_made.append({"n": len(self.outputs["followups"]) - 1, "made_at": made_at,
                                   "listings": [fu.person_id] + ([fu.about] if fu.about else [])})

    def _close_by_setting(self, fu: FollowUp, slot: str, listing: _Listing, made_at: int) -> None:
        """"Always include close matches" (the person's settings): where Belong would ask "Want to include close
        matches?", it turns that listing's close matches on by itself and says so in the listing's chat. Only where
        the question could be asked: the Warden lets it out first, by the question's own checks (the listing is active,
        has no match yet and its close matches are still off, and it's the first time ever), so a listing looks for
        exact matches first and is never switched on by its settings twice, even after the person turns them off. The
        listing's own choice then changes through set_prefs, re-checked by the Warden like any update (questions keep
        their own flag, turned on with it). If the Warden refuses that (the day's update limit, say), nothing changed, and the
        question is put to the person as it is without the setting."""
        start = len(self.warden.receipts)
        out = self.warden.exit_followup(fu, self.board, made_at)
        if out is None:
            self._held_question(fu, slot, start)
            return
        d = out.to_dict()
        self.outputs["followups"].append(d)  # audited as the question is (R5: once, and while close matches were off)
        self._followup_made(fu, made_at)
        try:
            self.set_prefs(slot, listing.id, {"notify_close": True, "notify_questions": True},
                           why="No match yet, and their settings say always include close matches, so Belong turned "
                               "them on instead of asking. The Warden let it happen by the question's own checks, then "
                               "re-checked the listing:", start=start)
        except DemoError:
            self._put_question(d, fu, slot, listing, [])  # the receipts went with the refusal
            return
        listing.asked.add(("broaden", ""))  # as if they'd said yes: never asked, nor switched on again
        self._tell(listing, "close", 1)

    def _proposal_summary(self, p: Proposal) -> dict:
        return {"pair": f"{self._name(p.person_a)} + {self._name(p.person_b)}",
                "shown_score": p.shown_score, "threshold": p.shown_threshold, "score": p.score,
                "reason_fields": list(p.reason_fields), "hidden_fields_that_raised_it": list(p.used_hidden_fields)}

    def answer_followup(self, slot: str, question_id: str, answer: dict, listing_id=None) -> None:
        st = self._signed_up(slot)
        mine = st.listing(listing_id)
        if not any(q["question_id"] == question_id for q in mine.followups):
            raise DemoError("No such question.")
        if mine.agent_busy:  # a yes being worded meanwhile (_reword_and_save) is answered once, never twice
            raise DemoError("Your agent is still replying. Try again once it has.")
        listing = self.board.listing(mine.id)
        text, exactness, fields = listing.intent_text, listing.exactness, list(listing.fields)
        # An answer that lacks the value its question needs is refused, never filled in with a default.
        if question_id == "age_range":
            try:
                lo, hi = int(answer["min"]), int(answer["max"])
            except (KeyError, TypeError, ValueError):
                raise DemoError("Pick an age range from 18 up.")
            if not 18 <= lo <= hi <= 99:
                raise DemoError("Pick an age range from 18 up.")
            text += f" Aged {lo} or older." if hi >= 99 else f" Aged {lo} to {hi}."
            fields = list(agent.with_wants_age(tuple(fields), f"{lo}-{hi}"))  # recorded on the listing too
        question = next(q for q in mine.followups if q["question_id"] == question_id)
        # A question is used up only once its answer has taken: if the Warden refuses the update (the day's update
        # limit, say), the refusal is said, it stays on the card to answer again later, and nothing changed.
        if question_id == "broaden" and answer.get("yes"):
            # A yes turns on close matches and questions together (the app's one switch).
            self.set_prefs(slot, mine.id, {"notify_close": True, "notify_questions": True})
        if question_id == "broaden" or (question_id == "also_offer" and not answer.get("yes")):
            self._use_question(mine, question)
            if question_id == "broaden" and answer.get("yes"):
                mine.chat.append({"from": "agent", "text": "You said yes, so you'll hear about close matches too. "
                                                           "They're one-way: the other person isn't told."})
            elif question_id == "also_offer":
                self.declined.add((mine.id, question.get("about", "")))  # now the other person may be asked
            return  # nothing changes for this listing, and nobody is told who said no
        if question_id == "also_offer" and self.llm is not None and not self._paused(st):
            # The wording has to match too ("Selling..." isn't right once it's free). The agent rewords it first, and
            # the whole update goes live in one step, before matching sees it, built on the listing as it is then.
            mine.agent_busy, mine.agent_turn_start = True, None
            self._spawn(lambda: self._reword_and_save(slot, mine.id, question))
            return
        updated = replace(listing, intent_text=text, exactness=exactness, fields=tuple(fields),
                          updated_at=self.clock.now(), version=listing.version + 1)
        note = None
        if question_id == "also_offer":
            updated, note = self._also_offered(listing, question)
        self._save_answer(st, mine, updated)
        self._use_question(mine, question)
        if note:
            mine.chat.append({"from": "agent", "text": note})

    @staticmethod
    def _use_question(mine: _Listing, question: dict) -> None:
        mine.followups = [q for q in mine.followups if q["question_id"] != question["question_id"]]
        mine.asked.add((question["question_id"], question.get("about", "")))

    def _also_offered(self, listing, question: dict) -> tuple:
        """A yes to "Would you also offer this?" on the listing as it is: (the update, the note that says so)."""
        old_pay = listing.get("pay").value if listing.get("pay") else None
        updated = agent.also_offer(listing, question["offer_add"], self.clock.now(), question["seek_add"],
                                   question.get("pay", ""))
        new_pay = updated.get("pay").value if updated.get("pay") else None
        return updated, "You said yes, so I've updated your listing to match" + (
            f": the price is now {new_pay}." if new_pay and new_pay != old_pay else ".")

    def _spawn(self, fn) -> None:
        """Run slow agent work off the session lock (tests set run_inline to run it directly). On its own thread, what
        it changed is kept once it ends (_persist_after_thread); inline, its caller keeps it."""
        if self.run_inline:
            fn()
            return

        def run():
            try:
                fn()
            finally:
                self._persist_after_thread()
        threading.Thread(target=run, daemon=True).start()

    def _persist_after_thread(self) -> None:
        """Work done on a thread of its own (an agent's turn, a simulated reply, a badge check) changed what a person's
        phone holds: kept now, under the session's lock (then the store's), like any tap's change."""
        if not self.keeps_session:
            return
        try:
            with self.lock:
                self.persist_accounts()
        except Exception as e:  # never stops the thread's own work from having happened; tried again next save
            print(f"A change wasn't kept yet: {type(e).__name__}", file=sys.stderr, flush=True)

    def _reword_and_save(self, slot: str, listing_id: str, question: dict) -> None:
        """After a yes that changes the terms, the person's agent rewords the headline and description to
        match what they agreed to; then the whole update, built on the listing as it is live by then (a pause or a
        change of who may see it meanwhile stands), is checked by the Warden and goes live."""
        with self.lock:
            st = self.slots.get(slot) or self.handed_back.get(slot)  # handed back meanwhile: still their update
            if st is None:
                return  # the demo was reset
            generation, llm = self.generation, self.llm
            mine = st.listing(listing_id)
            name, band, conversation = st.name, st.person.age_band, mine.agent_conversation
            self._sync_draft(mine, self._also_offered(self.board.listing(listing_id), question)[0])  # the agent sees
            # the listing as it will be
            current = {**copy.deepcopy(mine.draft or {"fields": []}), "choices": dict(mine.choices)}
            headline_vis = mine.choices.get("headline", SHOWN)  # a headline they hid stays hidden
            in_use = self.details_in_use()
            said = self._said(mine)  # what they typed, never this turn: the app writes it
            gender = self._gender_kw(llm, st)  # known, like their name and age band (agent_llm.who_line)
            start = mine.agent_turn_start = len(conversation)
        ask = (f'Belong asked me: "{question["question_text"]}" and I said yes. Update my listing so its headline and '
               "description describe what I agreed to now. Keep everything else as it is, and keep "
               "separate_listing false.")
        draft = None
        # A turn the app starts for them, after their yes: it counts on their plan's allowance like any other.
        with usage.metering() as meter:
            try:
                if "said" in inspect.signature(llm.respond).parameters:
                    _, draft = self._agent_call(st, llm.respond, conversation, ask, name, band, current, in_use=in_use, said=said, **gender)
                else:
                    _, draft = self._agent_call(st, llm.respond, conversation, ask, name, band, current, in_use=in_use, **gender)
            except AgentUnavailable:
                pass
            except Exception:  # any other failure: the update goes on without new wording, never leaving them waiting
                draft = None
                del conversation[start:]  # nor anything half done in the conversation
        with self.lock:
            self._used_today(st)
            st.used += meter.tokens  # its notice, if any, follows the answer's own line below
            if st.deleted or generation != self.generation or listing_id not in {l.id for l in st.listings}:
                return
            mine.agent_busy = False
            live = self.board.listing(listing_id)
            if live is None:
                return  # no longer on the board: nothing to update
            updated, note = self._also_offered(live, question)  # on what is live now, never the copy it began from
            if draft and not draft.get("separate"):
                words = {f["key"]: f["value"] for f in draft["fields"] if f.get("value")}
                fields = tuple(replace(f, value=words["headline"]) if f.key == "headline" and words.get("headline") else f
                               for f in updated.fields)
                if words.get("headline") and not updated.get("headline"):
                    fields += (Field("headline", words["headline"], headline_vis, False),)
                updated = replace(updated, fields=fields, intent_text=draft.get("intent_text") or updated.intent_text)
                if updated.get("headline"):
                    note += f" It now reads “{updated.get('headline').value}”."
            try:
                self._save_answer(st, mine, updated)
            except DemoError as e:  # refused: logged, the question stays on the card, and nothing changed
                del conversation[start:]  # the agent's wording of a yes that didn't go through is not kept as done
                mine.chat.append({"from": "agent", "text": str(e)})  # said, as it is without a model agent
                return
            if any(q["question_id"] == question["question_id"] for q in mine.followups):
                self._use_question(mine, question)
            mine.chat.append({"from": "agent", "text": note})
            self._charge(st, 0, mine.chat)

    def _save_answer(self, st, mine, updated) -> None:
        """An answer's update, checked by the Warden like any other; a refusal raises, so nothing is used up."""
        start = len(self.warden.receipts)
        result = self.warden.admit(st.person, updated, self.board)
        receipts = self._receipts_since(start, st.slot)
        if result.accepted:
            self._refresh_intros(mine.id)
            self._sync_draft(mine, updated)  # the profile shows what's now live (a new price included)
        self._event("in" if result.accepted else "blocked", f"{st.name}'s answer updated their listing",
                    "Re-checked by the Warden like any update." if result.accepted else "; ".join(result.problems),
                    receipts=receipts, slots=[st.slot])
        if not result.accepted:
            raise DemoError(self._refusal(result))

    # -- 5. decisions --------------------------------------------------------------

    def _listing_with_intro(self, st: _Slot, intro_id: str) -> _Listing:
        found = next((l for l in st.listings if intro_id in l.intro_ids), None)
        if found is None:
            raise DemoError("No such introduction.")
        intro = self.intros[intro_id]
        if ({intro.person_a, intro.person_b} - {found.id}) & self.gone:
            raise DemoError(DELETED_NOTE)  # nothing more reaches someone who deleted their account
        return found

    def decide(self, slot: str, intro_id: str, yes: bool) -> None:
        st = self._signed_up(slot)
        mine = self._listing_with_intro(st, intro_id)
        intro = self.intros[intro_id]
        if not self._knows(intro, mine.id):
            raise DemoError("No such introduction.")  # a close match for the other person, not passed on to them
        if (intro_id, mine.id) in self.decisions:
            raise DemoError("You've already answered.")
        self._record(intro_id, mine.id, bool(yes))
        other = intro.person_b if intro.person_a == mine.id else intro.person_a
        if yes and self._slot_of(other) is None and (intro_id, other) not in self.decisions \
                and self._knows(intro, other):
            # A synthetic counterpart answers for themselves (simulated).
            self._record(intro_id, other, self.rng.random() < 0.8)
        if self.warden.is_connected(intro_id):
            self.connections.add(frozenset((intro.person_a, intro.person_b)))
            slots = [s for s in (self._slot_of(intro.person_a), self._slot_of(intro.person_b)) if s]
            self._event("out", f"{self._name(intro.person_a)} and {self._name(intro.person_b)} connected",
                        "Both said yes, so each can now be put in touch.", slots=slots)
            if self._slot_of(other) is None and not self.threads.get(intro_id):
                self._persona_turn(intro_id, other)  # a simulated person you matched with says hello first

    def _record(self, intro_id: str, listing_id: str, yes: bool) -> None:
        """One person's answer, through the Warden. A close match's recipient saying yes passes it on to the other
        person only if the Warden's check passes on the board as it is now (verified people only, both ways:
        Warden.record_decision); held back, the other person never learns of it, and the recipient's phone gets no
        receipt of the refusal (_for_phone)."""
        self.decisions[(intro_id, listing_id)] = yes
        if yes:
            self.yes_at.setdefault(intro_id, {})[listing_id] = self.board.changes
        start = len(self.warden.receipts)
        passed = self.warden.record_decision(intro_id, listing_id, yes, self.board)
        slots = [s for s in [self._slot_of(listing_id)] if s]
        self._event("in", f"{self._name(listing_id)} said {'yes' if yes else 'no'}",
                    f"to introduction {intro_id}.", slots=slots)
        intro = self.intros[intro_id]
        if not (intro.one_way_to == listing_id and yes) or intro_id in self.close_passed:
            return
        receipts = self._receipts_since(start, slots[0] if slots else None)
        if passed:
            self.close_passed[intro_id] = self.board.changes
            self.close_passed_after[intro_id] = len(self.outputs["followups"])
            # Now news to the other person too: the same as a match reaching them (_deliver), so their phone's
            # "include close matches?" question goes and their listing's chat says a match is waiting.
            _, theirs = self._owner_of(intro.person_b if intro.person_a == listing_id else intro.person_a)
            if theirs is not None:
                theirs.followups = [q for q in theirs.followups if q["question_id"] != "broaden"]
                self._tell(theirs, "match", self._waiting_intros(theirs))
            return
        other = intro.person_b if intro.person_a == listing_id else intro.person_a
        self._event("blocked", f"Close match not passed on to {self._name(other)}",
                    "A Warden check at the yes didn't pass (verified people only, or holders only), so it is never "
                    "told.", receipts=receipts, slots=slots)

    # -- 7. talking to a match -------------------------------------------------------

    def send_message(self, slot: str, intro_id: str, text: str, by_agent: bool = False) -> None:
        """A message to someone you're connected with. Only after both said yes (the Warden's
        record of decisions), delivered only to the two of them, and never seen by matching:
        threads are not on the Marketboard and nothing in matching can read them. by_agent: their main agent sent it
        for them, as they asked (_main_send_message): marked so on both sides (TRUST.md #164)."""
        st = self._signed_up(slot)
        mine = self._listing_with_intro(st, intro_id)
        if not self.warden.is_connected(intro_id):
            raise DemoError("You can message someone once you've both said yes.")
        text = strip_invisible(text or "").strip()[:MESSAGE_MAX]
        if not text:
            raise DemoError("Write a message first.")
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.threads.setdefault(intro_id, []).append({"from": mine.id, "text": text, "at": at, "reactions": {},
                                                      **({"agent": True} if by_agent else {})})
        intro = self.intros[intro_id]
        other = intro.person_b if intro.person_a == mine.id else intro.person_a
        # The presenter sees that a message was delivered, never what it says.
        self._event("out", f"{st.name} sent {self._name(other)} a message",
                    "Delivered only to the two of them. Matching never reads messages.",
                    slots=[s for s in (slot, self._slot_of(other)) if s])
        if self._slot_of(other) is None:
            self._persona_turn(intro_id, other)  # a simulated person answers, since someone wrote to them

    # -- chat links (TRUST.md #166) ------------------------------------------------------------------------------

    def chat_link_issue(self, slot: str, intro_id: str, grant_id=None) -> tuple:
        """Call with the lock held. A chat link's secret for one of this account's connections (their own phone shows it
        connected), for the person's own AI (its connection grant_id) to hand them: (secret, its hash). Kept only as its
        hash; it opens once (chat_link_open), within TALK_OPEN_WITHIN."""
        st = self._signed_up(slot)
        self._listing_with_intro(st, intro_id)
        if not self.warden.is_connected(intro_id):
            raise DemoError("You can message someone once you've both said yes.")
        secret = secrets.token_urlsafe(32)
        digest = hashlib.sha256(secret.encode()).hexdigest()
        self._talk_trim()
        self.chat_links[digest] = {"slot": slot, "account": self.account_of.get(slot), "person": st.person.id,
                                   "intro": intro_id, "grant": grant_id, "made": time.monotonic(),
                                   "generation": self.generation, "wid": secrets.token_urlsafe(12), "window": None,
                                   "seen": None, "made_epoch": time.time(), "seen_epoch": None}
        return secret, digest

    def chat_link_drop(self, digest: str) -> None:
        """A link the Warden didn't let out: gone before anyone could open it."""
        self.chat_links.pop(digest, None)

    def chat_link_record(self, slot: str, intro_id: str, connected: list, digest: str, reply: dict,
                         issuer: str) -> None:
        """With ai_audit on: a link as it went to the person's own AI, for the audit (leaks A31)."""
        if self.ai_audit:
            self.chat_links_out.append({"person": self.slots[slot].person.id, "intro": intro_id,
                                        "connected": list(connected), "digest": digest, "reply": dict(reply),
                                        "issuer": issuer})
            del self.chat_links_out[:-500]

    def chat_link_open(self, secret: str):
        """Call with the lock held. The one opening of a chat link (the window's own POST, never a GET): (its window's
        id, its window's own secret, for a cookie of that window alone), or None when the link is unknown, opened
        before, past TALK_OPEN_WITHIN or no longer good (_talk_good). Opening spends it."""
        if not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", secret):
            return None
        self._talk_trim()
        entry = self.chat_links.get(hashlib.sha256(secret.encode()).hexdigest())
        if entry is None or entry["window"] is not None or not self._talk_good(entry):
            return None
        window = secrets.token_urlsafe(32)
        entry["window"], entry["seen"] = hashlib.sha256(window.encode()).hexdigest(), time.monotonic()
        entry["seen_epoch"] = time.time()
        return entry["wid"], window

    def _talk_good(self, entry: dict) -> bool:
        """A chat link is good while nothing it stands on has changed: the same board (no reset), the same account seated
        in its slot, the AI connection that asked for it still there, and the two still connected."""
        if entry.get("grant") is not None and (self.store is None or self.store.grant(entry["grant"]) is None):
            return False
        return entry["generation"] == self.generation and self.account_of.get(entry["slot"]) == entry["account"] \
            and entry["slot"] in self.slots and getattr(self.slots[entry["slot"]].person, "id", None) == entry["person"] \
            and entry["intro"] in self.intros and self.warden.is_connected(entry["intro"])

    def _talk_trim(self) -> None:
        """Ends every chat link not opened within TALK_OPEN_WITHIN, every window silent for TALK_GRACE (closed), and
        every one no longer good."""
        now = time.monotonic()
        for k, e in list(self.chat_links.items()):
            late = now - e["made"] > TALK_OPEN_WITHIN if e["window"] is None else now - e["seen"] > TALK_GRACE
            if late or not self._talk_good(e):
                del self.chat_links[k]

    def _talk(self, wid: str, window: str):
        """The open chat link of the window with this id, if this is its secret (its seen time renewed), or None."""
        if not isinstance(wid, str) or not isinstance(window, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", window):
            return None
        self._talk_trim()
        digest = hashlib.sha256(window.encode()).hexdigest()
        entry = next((e for e in self.chat_links.values() if e["wid"] == wid), None)
        if entry is None or entry["window"] is None or not hmac.compare_digest(entry["window"], digest):
            return None
        entry["seen"], entry["seen_epoch"] = time.monotonic(), time.time()
        return entry

    def talk_state(self, wid: str, window: str):
        """Call with the lock held. What a chat link's window shows: that one chat as its person's own phone shows it
        (the other person's first name, the messages, whether they're writing), nothing else of the account; None when
        the link has ended. Kept for the audit (A26) as handed to that person."""
        entry = self._talk(wid, window)
        if entry is None:
            return None
        phone = self.phone_state(entry["slot"], effects=False)
        item = next((i for l in phone["listings"] for i in l["intros"] if i["intro_id"] == entry["intro"]), None)
        if item is None or item.get("status") != "connected":
            return None
        out = {"name": (item.get("view") or {}).get("fields", {}).get("first_name") or "", "thread": item.get("thread") or [],
               "typing": bool(item.get("typing"))}
        self.talk_replies.append({"person": entry["person"], "text": json.dumps(out, ensure_ascii=False),
                                  "where": "chat link window"})
        del self.talk_replies[:-500]
        return out

    def talk_send(self, wid: str, window: str, text: str) -> None:
        """Call with the lock held. A message from a chat link's window: the person's own Send (send_message) for that one
        chat, nothing else."""
        entry = self._talk(wid, window)
        if entry is None:
            raise DemoError("This chat link has ended.")
        self.send_message(entry["slot"], entry["intro"], text)

    def _persona_turn(self, intro_id: str, me: str) -> None:
        """A simulated person writes (and maybe reacts): a hello when a real person matches with
        them, then only in answer to that person's messages. One reply at a time per conversation,
        at most PERSONA_REPLIES times. Two simulated people never chat."""
        if intro_id in self.persona_typing or self.persona_replies.get(intro_id, 0) >= PERSONA_REPLIES:
            return
        self.persona_typing.add(intro_id)
        generation = self.generation
        self._spawn(lambda: self._persona_reply(intro_id, me, generation))

    def _persona_reply(self, intro_id: str, me: str, generation: int) -> None:
        import time
        started = time.monotonic()
        with self.lock:
            if generation != self.generation:
                return
            if self.real and me not in self.test_people:  # real accounts never get simulated replies (TRUST.md #132):
                self.persona_typing.discard(intro_id)    # refused here, never left to the model's fallback below
                return
            intro = self.intros[intro_id]
            mine = self.board.listing(me)
            # Only what this person would know: their own shown details and request, and the
            # introduction they were shown. Never anyone's hidden details.
            ctx = persona_chat.context(self._name(me), mine.shown(), mine.intent_text,
                                       intro.a_view if intro.person_a == me else intro.b_view)
            thread = [dict(m) for m in self.threads.get(intro_id, [])]
            llm, rng = self.llm, random.Random(f"{intro_id}:{len(thread)}")
        try:
            with usage.metering():  # a simulated person's words: on nobody's allowance, whoever's turn this runs in
                # real accounts never get simulated replies, but the simulated test people do
                # (add_test_people)
                text, react = persona_chat.reply(llm, ctx, thread, me, REACTIONS, rng,
                                                 real=self.real and me not in self.test_people)
        except Exception:  # the model is unavailable: answer simply rather than not at all
            text, react = persona_chat.fallback(thread, me, REACTIONS, rng)
        if not self.run_inline:
            time.sleep(max(0.0, 1.5 - (time.monotonic() - started)))  # people take a moment to type
        with self.lock:
            if generation != self.generation:
                return
            self.persona_typing.discard(intro_id)
            if self._slot_of(me) is not None:
                return  # taken over meanwhile: the presenter answers as them now
            live = self.threads.setdefault(intro_id, [])
            theirs = [n for n, m in enumerate(live[:len(thread)]) if m["from"] != me]
            if react and theirs:
                live[theirs[-1]]["reactions"][me] = react
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            live.append({"from": me, "text": text, "at": at, "reactions": {}})
            self.persona_replies[intro_id] = self.persona_replies.get(intro_id, 0) + 1
            other = intro.person_b if intro.person_a == me else intro.person_a
            self._event("out", f"{self._name(me)} replied to {self._name(other)}",
                        "A simulated person's reply, written by the AI model from what they were shown. "
                        "Its content isn't logged.", slots=[s for s in [self._slot_of(other)] if s])
            if any(m["from"] != me for m in live[len(thread):]):
                self._persona_turn(intro_id, me)  # they wrote again while this reply was being written

    def react(self, slot: str, intro_id: str, index, emoji: str) -> None:
        """React to a message in a conversation with a match: one of a fixed few, one per
        person per message; choosing the same one again takes it back."""
        st = self._signed_up(slot)
        mine = self._listing_with_intro(st, intro_id)
        if not self.warden.is_connected(intro_id):
            raise DemoError("You can react once you've both said yes.")
        if emoji not in REACTIONS:
            raise DemoError("That reaction isn't available.")
        thread = self.threads.get(intro_id, [])
        if not isinstance(index, int) or not 0 <= index < len(thread):
            raise DemoError("No such message.")
        if thread[index]["from"] == mine.id:
            raise DemoError("You can react to their messages, not your own.")
        reactions = thread[index]["reactions"]
        if reactions.get(mine.id) == emoji:
            del reactions[mine.id]
        else:
            reactions[mine.id] = emoji

    # -- your info, suggestions and opportunities (SPEC §6.1; your_info.py) ----------------------------------------

    # The rules agent can't judge which of a person's info fits a listing, so it starts a listing's places alone from
    # their main profile: where they are is true of every listing (TRUST.md #46). A model agent is given the whole
    # profile and puts on what fits (agent_llm.profile_so_far).
    PROFILE_PLACES = ("country", "city", "neighborhood")

    def _from_profile(self, st: _Slot, draft: dict) -> bool:
        """Fill the draft's place built-ins from the person's info, each with its shown or hidden choice there, taking
        the place as a whole and only when the draft has none of it: a country, city or neighborhood of the profile's
        place never joins a different place on the draft. Says whether anything was filled."""
        rows = [f for f in draft.get("fields") or [] if f.get("key") in self.PROFILE_PLACES]
        if any(f.get("value") not in (None, "", []) for f in rows):
            return False
        filled = False
        for f in rows:
            item = your_info.find(st.info, f["key"])
            if item is None or not item["values"]:
                continue
            value = item["values"][0]
            f.update({"value": value, "visibility": your_info.visibility_of(item, value), "enabled": True})
            filled = True
        return filled

    @staticmethod
    def _keep_about_me(mine: _Listing, draft: dict) -> None:
        """What a save of this listing's agent says the person told it about themselves, kept on the listing, each value
        once: shown (about_me) or hidden (about_me_hidden), a value it later hides moving to hidden."""
        hidden = [x for x in (draft or {}).get("about_me_hidden", []) if isinstance(x, str)]
        mine.about_me_hidden += [x for x in hidden if x not in mine.about_me_hidden]
        mine.about_me = [x for x in mine.about_me if x not in mine.about_me_hidden]
        mine.about_me += [x for x in (draft or {}).get("about_me", []) if isinstance(x, str) and x not in mine.about_me
                          and x not in mine.about_me_hidden]
        under = (draft or {}).get("about_me_under")
        under = {**mine.about_me_under, **(under if isinstance(under, dict) else {})}
        fields = (mine.draft or {}).get("fields")
        # Only while the detail it names is there: a name of nothing says nothing.
        mine.about_me_under = {v: d for v, d in under.items() if agent.saved_under(v, fields, d) is not None}
        if isinstance(mine.draft, dict):
            for key in ("about_me_hidden", "about_me_under"):
                mine.draft.pop(key, None)  # kept here only, never on the listing's draft

    @staticmethod
    def _off_listing(mine: _Listing) -> list:
        """What the person told this listing's agent about themselves that isn't on its profile (agent.off_listing)."""
        return agent.off_listing([*mine.about_me, *mine.about_me_hidden], (mine.draft or {}).get("fields"),
                                 mine.about_me_under)

    @staticmethod
    def _unproven(mine: _Listing) -> list:
        """What the person told this listing's agent about themselves that no reply may claim is on its profile: all of
        it that isn't there word for word, one saved in other words included (agent.saved_under may hold only part)."""
        return agent.off_listing([*mine.about_me, *mine.about_me_hidden], (mine.draft or {}).get("fields"))

    @staticmethod
    def _on_line(mine: _Listing, named: list) -> str:
        """For what a reply named of those, saved in other words: what its details say (agent.on_profile_line)."""
        fields = (mine.draft or {}).get("fields")
        return agent.on_profile_line([agent.saved_under(v, fields, mine.about_me_under.get(v)) for v in named])

    def _info_pending(self, st: _Slot) -> list:
        """Their main profile (their info) is what they set on it or tell their main agent or its chat about themselves:
        a listing's profile starts from it, but editing a listing changes only that listing (TRUST.md #46), so nothing
        on a draft or a live listing is written back to it. What they told one listing's agent about themselves (its
        about_me) stays with that listing and is only suggested for their info, shown or hidden as it was saved, until
        they add it (accept_info_suggestion) or dismiss it (dismiss_info_suggestion); a value they removed from their
        info or dismissed isn't suggested again, and a deleted listing's suggestions go with it (your_info.pending).
        Their own phone only."""
        told = [(m.id, v, vis) for m in st.listings for vis, values in ((SHOWN, m.about_me), (HIDDEN, m.about_me_hidden))
                for v in values]
        return your_info.pending(st.info, told, st.info_removed | st.info_declined)

    def _info_suggestion(self, st: _Slot, key, value) -> dict:
        found = next((x for x in self._info_pending(st) if isinstance(value, str) and x["key"] == key
                      and canonical(x["value"]) == canonical(value)), None)
        if found is None:
            raise DemoError("That suggestion isn't there any more.")
        return found

    def accept_info_suggestion(self, slot: str, key, value) -> None:
        """The person adds one suggestion to their info (one tap): through the same path as what they tell their info
        chat (_apply_info), held to the same rules (your_info.item_problems), as their own, shown or hidden as it was
        suggested. Their own info only: nothing here reaches the Warden, the board or anyone else."""
        st = self._signed_up(slot)
        found = self._info_suggestion(st, key, value)
        problems = your_info.item_problems(found["key"], [found["value"]])
        if problems:
            raise DemoError(problems[0])
        self._apply_info(st, [{"key": found["key"], "value": [found["value"]], "visibility": found["visibility"]}], [])
        item = your_info.find(st.info, found["key"])
        if item is None or canonical(found["value"]) not in {canonical(v) for v in item["values"]}:
            raise DemoError("Your info is full. Remove an item first.")
        st.info_rev += 1

    def dismiss_info_suggestion(self, slot: str, key, value) -> None:
        """The person lets one suggestion for their info go: not suggested again for that value, from any listing."""
        st = self._signed_up(slot)
        found = self._info_suggestion(st, key, value)
        st.info_declined.add((found["key"], canonical(found["value"])))
        st.info_rev += 1

    def _held_to_save(self, st: _Slot, mine: _Listing, reply, made) -> str:
        """A listing agent's reply held to what its saves really did (TRUST.md #46): what the person told it about
        themselves (its about_me) is only suggested for Your info, never put on the listing by it, so every sentence of
        the reply that names such a value not on the listing's profile is taken out (agent.without_claims), whatever it
        claims ("added", "on your profile"), and the fixed words say what happened instead: that it isn't on this
        listing's profile (agent.off_profile_line), and what is suggested for Your info (_suggested_line: this turn's
        new suggestions, `made`, and any still waiting that the reply named). made None: say no suggestions here (the
        caller says them). A value this turn newly suggested that isn't on the listing's profile is said to be off it
        too, whether the reply named it or not: a claim that names nothing ("added that") is still followed by what
        really happened."""
        off = self._off_listing(mine)
        reply, claimed = agent.without_claims(reply, self._unproven(mine))
        named, held = [v for v in claimed if v in off], self._on_line(mine, claimed)
        said = ""
        if made is not None:
            new = {canonical(x["value"]) for x in made}
            named += [v for v in off if canonical(v) in new and v not in named]
            wanted = {canonical(v) for v in named}
            made = list(made) + [x for x in self._info_pending(st) if canonical(x["value"]) in wanted and x not in made]
            said = self._suggested_line(made)
        named = [v for v in named if v not in agent.said_off(reply, named)]
        return " ".join(w for w in (reply, held, agent.off_profile_line(named), said) if w)

    @staticmethod
    def _suggested_line(made: list) -> str:
        """What a listing's agent says when its save suggested something for their info: only what it really did."""
        if not made:
            return ""
        words = [x["value"] + (" (hidden)" if x["visibility"] == HIDDEN else "") for x in made]
        listed = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
        # Named as the page it is on (Your info), never "your profile", which in a listing's chat is that listing's own.
        return f"I've suggested adding {listed} to Your info. You can add or dismiss each suggestion there."

    def set_info_visibility(self, slot: str, key, visibility) -> None:
        """The person switches an item of their info shown or hidden (a sensitive one always stays hidden). Their own
        info only: nothing here reaches the Warden, the board or anyone else."""
        st = self._signed_up(slot)
        try:
            your_info.set_visibility(st.info, key, visibility)
        except ValueError as e:
            raise DemoError(str(e))
        st.info_rev += 1

    def remove_info(self, slot: str, key, value=None, visibility=None) -> None:
        """The person removes an item of their info (or one of its values, or one of its rows: its shown or its hidden
        values): it isn't suggested from their listings again (their listings themselves don't change)."""
        st = self._signed_up(slot)
        try:
            your_info.remove(st.info, key, st.info_removed, value, visibility if visibility in (SHOWN, HIDDEN) else None)
        except ValueError as e:
            raise DemoError(str(e))
        st.info_rev += 1

    def edit_info(self, slot: str, key, visibility, values) -> None:
        """The person edits one row of their info (their main profile) themselves, its shown or its hidden values, or
        adds an item it doesn't have yet (a built-in about them, or an open detail about "me"): those values become
        these, held to the schema's rules as anything in their info is (your_info.item_problems), on that side (a
        sensitive item always hidden). Nothing here reaches anyone else, and no listing changes."""
        st = self._signed_up(slot)
        if visibility not in (SHOWN, HIDDEN) or not your_info.is_info_key(key) or (
                your_info.find(st.info, key) is None and len(st.info) >= INFO_ITEMS_MAX):
            raise DemoError("No such item.")
        values = [v.strip() for v in values if isinstance(v, str) and v.strip()] if isinstance(values, list) else []
        if not values:
            return self.remove_info(slot, key, None, visibility)
        problems = your_info.item_problems(key, values)
        if problems:
            raise DemoError(problems[0])
        try:
            your_info.remove(st.info, key, st.info_removed, None, visibility)
        except ValueError:
            pass
        st.info_removed -= {(key, canonical(v)) for v in values}
        your_info.absorb(st.info, [{"key": key, "value": values, "visibility": visibility}], st.info_removed,
                         by_person=True)
        st.info_rev += 1

    def info_message(self, slot: str, text: str) -> None:
        """The person tells their agent about themselves for their info. Called WITHOUT the session lock, as
        agent_message is. A model agent saves through its save_info tool, each item held to the schema's rules
        (your_info.items_from_model); the rule-based agent reads it as it reads a request (your_info.items_from_rules).
        Never a wish, nothing about anyone else; their own info only."""
        with self.lock:
            st = self._signed_up(slot)
            text = (text or "").strip()[:2000]
            if not text:
                raise DemoError("Say something about yourself.")
            if st.info_busy:
                raise DemoError("Your agent is still replying.")
            self._hold_if_paused(st)
            st.info_chat.append({"from": "me", "text": text})
            st.info_busy = True
            generation, llm = self.generation, self.llm
            name, band, conversation = st.name, st.person.age_band, st.info_conversation
            st.info_turn_start = len(conversation)
            so_far = your_info.info_so_far(st.info)
        added_rows, refused, reply, removals, saved, unmatched = [], [], None, [], [], []
        info_now = [dict(i) for i in st.info]
        if llm is not None and hasattr(llm, "info_respond"):
            def save(args):
                rows, no = your_info.items_from_model(args, info_now)
                added_rows.extend(rows)
                refused.extend(no)
                # One at a time, as the main agent's update_info reads them: one that takes out nothing is named, to
                # the model and in the reply, never dropped silently.
                out, missed = your_info.removals_each(args, info_now)
                removals.extend(out)
                unmatched.extend(missed)
                saved.append(True)
                return your_info.save_result(rows, no, info_now) + (f" Taken out: {len(out)}." if out else "") + (
                    f" Not in their info, so not taken out: {', '.join(map(repr, missed))}." if missed else "")
            with usage.metering() as meter:  # what the model's calls use, for their plan's allowance
                try:
                    reply = self._agent_call(st, llm.info_respond, conversation, text, name, so_far, save)
                except AgentUnavailable as e:
                    with self.lock:
                        if self.llm is llm and not self.real:  # real accounts: this turn only (TRUST.md #132)
                            self.llm, self.agent_status = None, f"Rule-based agent: {e}"
            tokens = meter.tokens
        else:
            tokens = 0
        with self.lock:
            if st.deleted or generation != self.generation:
                return
            st.info_busy = False
            ruled = reply is None
            if ruled:  # the rule-based agent, or the model is unavailable
                added_rows = your_info.items_from_rules(text, name, band, agent.words_in_use(self.details_in_use()))
                refused, unmatched = [], []
            added, gone = self._apply_info(st, added_rows, removals)
            words = your_info.info_reply(reply, added, refused, gone, bool(saved), unmatched)
            st.info_chat.append({"from": "agent", "text": words, "added": bool(added or gone)})
            # The rule-based agent's turn counts by estimate (usage.estimate), so the allowance works the same.
            self._charge(st, tokens + (usage.estimate(text, words) if ruled else 0), st.info_chat)

    def _apply_info(self, st: _Slot, added_rows: list, removals: list) -> tuple:
        """What the person told an agent about themselves, kept on their info (call with the lock held): rows already
        held to the schema's rules (your_info.items_from_model or items_from_rules) added, and removals (key, value or
        None) taken out as the trash button takes them out. Returns (labels added to, what was taken out)."""
        before = {(i["key"], canonical(v)) for i in st.info for v in i["values"]}
        for r in added_rows:  # what they say themselves comes back even if they removed it before
            st.info_removed -= {(r["key"], canonical(v)) for v in your_info._values(r["value"])}
        if your_info.absorb(st.info, added_rows, st.info_removed, by_person=True):
            st.info_rev += 1
        added = [i["label"] for i in st.info if any((i["key"], canonical(v)) not in before for v in i["values"])]
        gone = []
        for key, value in removals:  # what they asked their agent to take out, as the trash button takes it out
            item = your_info.find(st.info, key)
            if item is None:
                continue
            try:
                your_info.remove(st.info, key, st.info_removed, value=value)
            except ValueError:
                continue
            gone.append(value or item["label"])
        if gone:
            st.info_rev += 1
        return added, gone

    # -- the main agent (main_agent.py, SPEC §6.2) ----------------------------------------

    def main_message(self, slot: str, text: str, context=None, cards: bool = True) -> None:
        """The person writes to their main agent, which can do what they can do in the app. Called WITHOUT the session
        lock, as agent_message is. A model agent acts only through its tools (main_agent.MAIN_TOOLS), each run by
        _main_tool through the same methods the person's own taps call, every id checked against their own phone first;
        it is told only what their own phone shows (main_agent.context). With no model agent at the start of the turn,
        the rule-based agent shows the card a message plainly asks to see (main_agent.show_asked) or the card of one of
        their listings or their profile it names by title or label (main_agent.named_asked) or of a connection it names
        by first name (main_agent.connection_asked), asks what a listing
        is for when a message only asks to start one with nothing or a new listing open (main_agent.start_asked), and
        otherwise starts a new listing from the message and says so; a model that can't be reached part-way starts nothing,
        and the chat says so in fixed words with what was done (main_agent.UNAVAILABLE), without turning any listing's
        agent off. The reply never claims what didn't happen (main_agent.reply).

        context: what the person has open in the web app (the Concierge, SPEC §2): "me" (their main profile), "new" (a
        new listing they are describing), one of their own listing ids, or None (nothing open). Anything else is
        refused. The model is told it (main_agent.context); the rule-based agent routes by it: their profile to Your
        info's rules, a listing to that listing's own agent, a new listing to a new listing from the message, and
        nothing to the draft its last reply was about when the message adds to it (_answers_draft), else to a new one.
        A plain yes or no answers the suggestion it asked about (suggest_ask), only in the turn right after it asked:
        any turn lets the question go. Otherwise, with no model, a plain yes or no answers its question about
        opportunities while that is waiting (_opportunity_ask).

        cards: whether the surface the message came from draws the chat's cards (the web app does; the demo's phone
        doesn't). Where it doesn't, show_cards and every tool that only puts a card on screen
        (main_agent.DRAWS_CARDS) are refused with fixed words, so no reply points at a card that isn't drawn."""
        with self.lock:
            st = self._signed_up(slot)
            if not (context is None or context in ("me", "new") or (
                    isinstance(context, str) and any(l.id == context for l in st.listings))):
                raise DemoError("No such listing.")
            text = (text or "").strip()[:2000]
            if not text:
                raise DemoError("Say what you'd like to do.")
            if st.main_busy:
                raise DemoError("Your agent is still replying.")
            self._hold_if_paused(st)
            # Before their message: the question they answer is in it, and what they have open.
            phone = self.phone_state(slot)
            last_agent = next((m for m in reversed(st.main_chat) if m.get("from") == "agent"), None)
            # What the chat is about: with nothing open in the web app, the one listing of theirs its last reply started
            # or passed a message to (its entry's "listings"), while it is still theirs. A turn about anything else (a
            # card, their info) or about several listings at once ends it, so it is only ever the listing the person is
            # answering. Facts about themselves told now go to that listing (run, below; SPEC §6.2, TRUST.md #50).
            ids = [x for x in (last_agent or {}).get("listings") or [] if any(l.id == x for l in st.listings)]
            subject = ids[0] if context is None and len(ids) == 1 else None
            ctx = main_agent.context(phone, context, self._made_badge_names(st),
                                     badge_review.allowed_kinds(self.verify_on), subject=subject)
            if not cards:
                ctx += "\n" + main_agent.NO_CARDS_CONTEXT
            offered, asking = st.offered_suggestion, st.asking
            # Its question about opportunities is answered by typing only in the turn right after it, with nothing open
            # (a listing's own agent gets what is typed to it), and only by a message that is the answer and nothing
            # else: the same one-turn hold as the suggestion's, so words meant for anything else never decide it.
            if not (context is None and last_agent is not None and last_agent.get("ask") and _bare_answer(text)):
                asking = None
            # Each turn keeps what it was about (a listing of theirs, their profile, a new listing, the suggestion it
            # answers) and when, so their phone can set subjects apart and show one subject's history on its own.
            about = context if isinstance(context, str) else ("suggest" if offered is not None else None)
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            # Whether their message only asks for a badge or a listing to be made, saying nothing of what for: read
            # with their last typed message and the agent's last words, so a yes to its own question after they said
            # what for isn't (main_agent.bare_turn).
            earlier = next((m.get("text") for m in reversed(st.main_chat) if m.get("from") == "me"), None)
            st.main_bare = bare = main_agent.bare_turn(text, earlier, last_agent.get("text") if last_agent else None)
            st.main_chat.append({"from": "me", "text": text, "about": about, "at": at})
            st.main_busy, st.main_cards = True, bool(cards)
            generation, llm = self.generation, self.llm
            self._forget_gone_turns(st)
            name, conversation = st.name, st.main_conversation
            greeted, st.greeted = st.greeted, False
            if not conversation and st.main_chat and st.main_chat[0].get("greeting"):
                # The model's own record of the chat starts with the greeting it is continuing from.
                conversation.append({"role": "assistant", "content": st.main_chat[0]["text"]})
            begin = st.main_turn_start = len(conversation)  # where this turn starts in the model's record
        done, refused, opened = [], [], []

        def run(tool, args):
            # Where they are looking decides where a fact about themselves goes (SPEC §2, the Concierge): on one of
            # their listings, a save to Your info goes to that listing's own agent instead, with their own words (which
            # carry whether to keep it hidden), so a detail they asked for on the listing never lands only in Your info.
            # With nothing open, the same for the listing the chat is about (subject), unless the agent marked it
            # general (update_info's own "general": they said it is about them in general, for all their listings, or
            # to keep it in their info), so the details they give for a listing they just started land on it, through
            # build_draft, never only in Your info.
            lid = None
            if tool == "update_info" and isinstance(args, dict):
                if context not in (None, "me", "new"):
                    lid = context
                elif subject is not None and args.get("general") is not True:
                    lid = subject
            if lid is None:
                return self._main_tool(slot, generation, tool, args, done, refused, opened, text)
            return reroute(lid, args)

        def reroute(lid, args):
            # Taking something out is about Your info itself: removals still go there, by Your info's own rules. What it
            # adds goes to the listing (a call that only takes out goes nowhere else). The model is told plainly where
            # it went, and the person is shown it in fixed words (main_agent.FIXED), never a claim it is in their info.
            items = args.get("items") if isinstance(args.get("items"), list) else []
            remove = args.get("remove") if isinstance(args.get("remove"), list) else []
            ok, said = True, []
            if remove:
                ok, out = self._main_tool(slot, generation, "update_info", {**args, "items": []}, done, refused,
                                          opened, text)
                said.append(out)
                if not items:
                    return ok, " ".join(said)
            if lid in opened:  # their words already went to it this turn: never twice
                said.append("Their message already went to that listing this turn: its result says what it kept. "
                            "Nothing it asked to add went to their info.")
                return ok, " ".join(said)
            before = len(done)
            went, out = self._main_tool(slot, generation, "message_listing", {"listing_id": lid, "text": text}, done,
                                        refused, opened, text)
            if went:
                title, heard = self._main_said(slot, generation, lid)
                if heard:
                    done.insert(before + 1, heard)  # after "I took that into ...": the listing's own reply
                refused.append(main_agent.FIXED)
                out = (f"Nothing was added to their info: what they said went to listing {lid} "
                       f"({title or 'untitled'}) instead, so never say it is in their info or profile. " + out)
            said.append(out)
            return ok and went, " ".join(said)

        reply, meter, modeled = None, None, llm is not None and hasattr(llm, "main_respond")
        try:
            if modeled and bare:
                # A message that only asks for a badge or a listing to be made, saying nothing of what for
                # (main_agent.bare_turn): the one fixed question (main_agent.WHAT_FOR), never the model's own words, so
                # it is asked once, the same way every time. The model's record of the chat keeps the turn, so their
                # answer next turn is read as the answer to it.
                reply = main_agent.WHAT_FOR[bare]
                conversation.extend([{"role": "user", "content": text}, {"role": "assistant", "content": reply}])
            elif modeled:
                # What the model's own calls use, for their plan's allowance; a listing's turn it starts counts on its
                # own (agent_message opens a meter of its own).
                with usage.metering() as meter:
                    try:
                        reply = main_agent.reply(self._agent_call(st, llm.main_respond, conversation, text, name, ctx, run), done, refused)
                    except AgentUnavailable:
                        # Only this turn failed: nothing is guessed from their words, and the listing agents stay as
                        # they are (each falls back on its own if it can't be reached).
                        reply = main_agent.reply(main_agent.UNAVAILABLE, done, refused)
            elif offered is not None and agent.yes_or_no(text) is not None:
                # The rule-based agent, answering the suggestion it asked about: a yes starts it, a no lets it go.
                reply = self._main_offer_answer(slot, generation, agent.yes_or_no(text), opened)
            elif asking is not None:
                # The rule-based agent, answering its question about opportunities (_opportunity_ask) in the turn right
                # after it: a bare yes or no is the answer, as its buttons are (answer_ask), never a new listing.
                try:
                    reply = self._main_answer_opportunity_question(slot, generation, {"yes": agent.yes_or_no(text)},
                                                                   done, refused, opened, text)
                except DemoError:
                    reply = None
            elif context in (None, "new") and main_agent.start_asked(text):
                # The rule-based agent, asked only to start a listing with nothing about what it's for
                # (main_agent.start_asked): it asks what it's for, in fixed words, and starts nothing yet, so no draft
                # is made from words that describe nothing; the next message that says what for starts it as usual. Only
                # with nothing or a new listing open, where that next message does start one; otherwise as before.
                reply = main_agent.START_WHAT
            elif main_agent.show_asked(text) is not None:
                # The rule-based agent, asked plainly to see something (main_agent.show_asked: their own typed words
                # only): that card in the chat, as show_cards puts it, never a new listing. Matches or questions asked
                # for with one of their listings open are that listing's.
                kind = main_agent.show_asked(text)
                mine = context if context not in (None, "me", "new") else None
                if kind == "listing" and mine is None:
                    kind = "listings"  # one listing, with none open: their listings, to pick from
                lid = mine if kind in ("matches", "questions", "listing") else None
                self._main_tool(slot, generation, "show_cards", {"kind": kind, "listing_id": lid}, done, refused,
                                opened, text)
            elif main_agent.named_asked(text, phone, context) is not None:
                # The rule-based agent, asked about one of their own listings by its title or an item of their info by
                # its label (main_agent.named_asked: their own typed words, read against their own phone's titles and
                # labels): that listing's matches or questions, its card, or their profile, as show_cards puts it.
                kind, lid = main_agent.named_asked(text, phone, context)
                self._main_tool(slot, generation, "show_cards", {"kind": kind, "listing_id": lid}, done, refused,
                                opened, text)
            elif main_agent.connection_asked(text, phone) is not None:
                # The rule-based agent, asked for the chat with one of their connections by first name
                # (main_agent.connection_asked: their own typed words, read against the first names their own Found
                # list shows): that connection's card with its Open chat, or all their connections when several share
                # the name.
                kind, iid = main_agent.connection_asked(text, phone)
                if kind == "connections" or not cards:  # (where no card is drawn, show_cards says so in fixed words)
                    self._main_tool(slot, generation, "show_cards", {"kind": kind, "listing_id": None}, done, refused,
                                    opened, text)
                else:
                    who = next(i["view"]["fields"]["first_name"] for l in phone["listings"] for i in l["intros"]
                               if i["intro_id"] == iid)
                    opened.append({"kind": "match", "id": iid})
                    done.append(main_agent.CHAT_WITH.format(name=who))
            elif context in (None, "me") and main_agent.badge_asked(text):
                # The rule-based agent, asked plainly for a public badge (main_agent.badge_asked: their own typed words
                # only): a public badge's name and proof are its agent's choice, so it asks for nothing and says so in
                # fixed words, never a name made up from their words, and never a new listing.
                reply = main_agent.BADGE_NO_AGENT
            elif context == "me" or (greeted and context is None and not agent.asks_for_something(
                    text, agent.words_in_use(self.details_in_use()))):
                # The rule-based agent, answering its greeting with anything but a request (with nothing open in the web app: a new listing or a
                # listing they have open says what the message is about) or with their profile open: what it can read
                # about them goes to Your info, by its own rules (your_info.items_from_rules), and it says what it
                # added in fixed words.
                reply = self._main_greeted_rules(slot, generation, text)
            elif context not in (None, "new") or self._answers_draft(slot, generation, subject, text):
                # The rule-based agent with one of their listings open, or with nothing open and a draft the chat is
                # about that this message adds to (_answers_draft): the message goes to that listing's own agent.
                lid = subject if context is None else context
                try:
                    self.agent_message(slot, text, lid, typed=text, generation=generation)
                    self._mark_via_main(slot, generation, lid)
                    opened.append(lid)
                    title, said = self._main_said(slot, generation, lid)
                    reply = main_agent.listing_reply(title, said)
                except DemoError as e:
                    reply = main_agent.listing_reply(None, None, str(e))
            else:
                # The rule-based agent (no model agent this turn): a new listing from their message, said so.
                try:
                    lid, title, said = self._main_create(slot, generation, text, text)
                    opened.append(lid)
                    reply = main_agent.rules_reply(title, said)
                except DemoError as e:
                    reply = main_agent.rules_reply(None, None, str(e))
        finally:
            with self.lock:
                if generation == self.generation:
                    st.main_busy = False
                    if offered is not None and st.offered_suggestion is offered:
                        # The suggestion it asked about holds for this one turn, the answer to it: whatever the turn
                        # was about, a later yes (meant for anything else) never starts it.
                        st.offered_suggestion = None
                    if reply is None:
                        reply = main_agent.reply(None, done, refused)
                    # Relaying a listing's agent never upgrades what it suggested into something added (_main_held).
                    reply = self._main_held(st, reply, [x for x in opened if isinstance(x, str)])
                    entry = {"from": "agent", "text": reply, "about": about,
                             "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                    # What the turn put on screen: listings it opened (ids), and cards (main_agent.CARD_KINDS, each a
                    # fixed kind and an id of their own), drawn by their phone under this reply from what it shows.
                    listed = [x for x in opened if isinstance(x, str)]
                    cards = [x for x in opened if isinstance(x, dict)]
                    # And narrower badges a refusal offers, as buttons on this reply (each through the Warden's check
                    # when offered: _badge_choices); the subject markers (main_agent.SAID_BADGES) draw nothing.
                    picks = [list(x[1]) for x in opened if isinstance(x, tuple) and len(x) == 2 and x[0] == "choices"]
                    if listed:
                        entry["listings"] = list(dict.fromkeys(listed))
                        if modeled and len(conversation) > begin:  # a model turn that stayed in its record
                            st.main_turns.append((begin, len(conversation), frozenset(listed)))
                    if cards:
                        entry["cards"] = [dict(c) for c in {(c["kind"], c["id"]): c for c in cards}.values()]
                    if picks:
                        entry["choices"] = picks[-1]
                    st.main_chat.append(entry)
                    # The rule-based agent's own words count by estimate (usage.estimate), as a model's calls count.
                    self._charge(st, meter.tokens if modeled and meter is not None else usage.estimate(text, reply),
                                 st.main_chat)

    def _mark_via_main(self, slot: str, generation: int, listing_id: str) -> None:
        """A listing's agent replied to a turn the Concierge passed on: its replies since are marked "via": "main", so
        the web app's Concierge log shows the Concierge's own answer once, not both."""
        with self.lock:
            st = self._main_check(slot, generation)
            chat = self._main_listing(st, listing_id).chat
            last = max((n for n, m in enumerate(chat) if m.get("from") == "main"), default=None)
            if last is not None:
                for m in chat[last + 1:]:
                    if m.get("from") == "agent":
                        m.setdefault("via", "main")

    def _used_app(self, st: _Slot) -> bool:
        return any(m.get("from") == "me" for m in st.main_chat) or any(
            l.origin == "app" and (l.id in self.board or l.draft is not None
                                   or any(m.get("from") == "me" and not m.get("via") for m in l.chat))
            for l in st.listings)

    def app_opened(self, slot: str) -> None:
        """The web app opened on its own dashboard (never the tour): once per account, the Concierge says that it can see
        the listings made with their own AI and look after them here (main_agent.HANDOVER_APP), or, on an account with
        no listings and nothing said to it yet, asks for their first listing (main_agent.web_start). Fixed words."""
        st = self._signed_up(slot)
        changed = False
        if "handover_app" not in st.said and any(l.origin == "ai" for l in st.listings):
            st.main_chat.append({"from": "agent", "text": main_agent.HANDOVER_APP})
            st.said.add("handover_app")
            changed = True
        if "web_start" not in st.said and not st.listings and not any(m.get("from") == "me" for m in st.main_chat):
            # It is the chat's one opening: the sign-up greeting (which asks about them instead, for Your info) goes,
            # so the Concierge never opens on two greetings asking different things.
            st.main_chat = [m for m in st.main_chat if not (m.get("greeting") or (
                m.get("from") == "agent" and m.get("text") == main_agent.MAIN_CHAT_START))]
            st.main_chat.append({"from": "agent", "text": main_agent.web_start(st.name), "greeting": True})
            st.said.add("web_start")
            st.greeted = False  # its last question is now what they're looking for, not about themselves
            changed = True
        if changed and self.store is not None:
            self.persist_accounts()

    def suggest_ask(self, slot: str) -> None:
        """"Start a listing" on the suggestion (the web app): the Concierge asks first, in fixed words built from the
        Warden-exited suggestion's own values (seeking, city) alone, and waits for their answer (main_message: a yes
        starts it, through start_suggested; a no lets it go)."""
        st = self._signed_up(slot)
        shown = st.suggestion[1]
        if shown is None:
            raise DemoError("There's no suggestion to start from.")
        st.offered_suggestion = {"seeking": shown["seeking"], "city": shown["city"]}
        st.main_chat.append({"from": "agent", "text": main_agent.suggest_text(shown["seeking"], shown["city"]), "about": "suggest",
                             "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})

    def _main_offer_answer(self, slot: str, generation: int, yes: bool, opened: list) -> str:
        with self.lock:
            st = self._main_check(slot, generation)
            offered, st.offered_suggestion = st.offered_suggestion, None
            if not yes:
                return main_agent.OFFER_NO
            shown = st.suggestion[1]
            if shown is None or offered is None or (shown["seeking"], shown["city"]) != (offered["seeking"],
                                                                                         offered["city"]):
                return main_agent.OFFER_GONE
            lid = self.start_suggested(slot)
            opened.append(lid)
        return main_agent.OFFER_YES

    def _main_start_suggestion(self, slot, generation, args, done, refused, opened, typed) -> str:
        """The model's start_suggestion: only while the suggestion it asked about (suggest_ask) is still the one shown."""
        with self.lock:
            st = self._main_check(slot, generation)
            offered = st.offered_suggestion
            shown = st.suggestion[1]
            if offered is None:
                raise DemoError("You haven't been asked about a suggestion.")
            if shown is None or (shown["seeking"], shown["city"]) != (offered["seeking"], offered["city"]):
                st.offered_suggestion = None
                raise DemoError("That suggestion has gone.")
            st.offered_suggestion = None
            lid = self.start_suggested(slot)
            opened.append(lid)
        done.append("I started a draft listing from the suggestion.")
        return f"Started listing {lid} from the suggestion. Ask them what to add."

    def _main_greeted_rules(self, slot: str, generation: int, text: str) -> str:
        with self.lock:
            st = self._main_check(slot, generation)
            rows = your_info.items_from_rules(text, st.name, st.person.age_band,
                                              agent.words_in_use(self.details_in_use()))
            added, _ = self._apply_info(st, rows, [])
        return main_agent.greeted_reply(added)

    _MAIN_WHAT = {"create_listing": "start that listing", "message_listing": "pass that on",
                  "set_listing_active": "change that listing", "more_matches": "ask for more matches", "delete_listing": "delete that listing",
                  "update_info": "change your info", "set_settings": "change your settings",
                  "start_suggestion": "start that listing",
                  "answer_match": "answer that match", "take_opportunity": "take that opportunity",
                  "answer_opportunity_question": "answer that", "set_opportunity_scope": "change which opportunities "
                  "you get", "set_view": "change your layout", "show_cards": "show that",
                  "start_matching": "start matching", "set_visibility": "change what that listing shows",
                  "set_listing_options": "change that listing's close matches", "answer_question": "answer that "
                  "question", "dismiss_opportunity": "let that opportunity go", "set_info_visibility": "change what "
                  "your info shows", "edit_info": "change your info",
                  "accept_info_suggestion": "add that to your info", "dismiss_info_suggestion": "dismiss that suggestion",
                  "apply_for_badge": "apply for that badge", "set_badge_place": "say where you hold that badge",
                  "set_badge_active": "turn that badge on or off", "remove_badge": "remove that badge",
                  "send_message": "send that message"}

    def _main_set_badge_active(self, slot, generation, args, done, refused, opened, typed) -> str:
        """Turn one of their held public badges on or off, as they told their agent: the very method the card's switch
        calls (badge_public_active), for one of their own held badges as their phone shows it, so every rule applies
        unchanged, the most on at once included (refused in the same fixed words). Exactly its two fields."""
        if set(args) != main_agent.BADGE_ACTIVE_ARGS or type(args.get("active")) is not bool:
            raise DemoError("That isn't how a badge is turned on or off.")
        with self.lock:
            st = self._main_check(slot, generation)
            st, account = self._badge_holder(slot)
            mine = {r["ref"] for r in self._public_applications(st, account) if r["state"] == "held"}
            if args.get("ref") not in mine:
                raise DemoError(badges_module.ACTIVE_NONE)
            self.badge_public_active(slot, args["ref"], args["active"])
        said = "I turned that badge on: it's on your profile." if args["active"] else \
            "I turned that badge off: you keep it, but it isn't on your profile."
        done.append(said)
        return "Done: " + said

    def _main_send_message(self, slot, generation, args, done, refused, opened, typed) -> str:
        """A message to one of their connections, as they asked their agent (TRUST.md #164): the very method their own
        Send calls (send_message), for an intro their own phone shows as connected, so it reaches only the two of them,
        only once both said yes, and is marked on both sides as sent by their agent. Sent at once (the owner's choice);
        where the chat draws cards, that chat's card goes under the reply. Exactly its two fields."""
        if set(args) != main_agent.SEND_ARGS or not isinstance(args.get("text"), str) or not args["text"].strip():
            raise DemoError("That isn't how a message is sent.")
        with self.lock:
            st = self._main_check(slot, generation)
            phone = self.phone_state(slot)
            found = next((i for l in phone["listings"] for i in l["intros"]
                          if i["intro_id"] == args.get("intro_id") and i["status"] == "connected"), None)
            if found is None:
                raise DemoError(main_agent.SEND_NONE)
            if self.warden.exit_agent_text(args["text"], phone) is None:  # their own hidden values never go
                raise DemoError(main_agent.SEND_HIDDEN)
            self.send_message(slot, found["intro_id"], args["text"], by_agent=True)
            cards = st.main_cards
        who = found["view"]["fields"].get("first_name") or "them"
        if cards:
            opened.append({"kind": "match", "id": found["intro_id"]})
        done.append(main_agent.SENT.format(name=who))
        return f"Sent to {who}, marked as sent by their agent." + (" Your chat with them is on screen under your reply."
                                                                 if cards else "")

    def _main_remove_badge(self, slot, generation, args, done, refused, opened, typed) -> str:
        """Remove one of their public badges, as they asked their agent (after confirming which, by its instructions):
        the very method the card's Remove calls (badge_public_leave), for one of their own badges as their phone shows
        it (held: no longer theirs; an application: withdrawn), with its receipt, so every rule applies unchanged.
        Exactly its one field; said in fixed words."""
        if set(args) != main_agent.BADGE_REMOVE_ARGS:
            raise DemoError("That isn't how a badge is removed.")
        with self.lock:
            st = self._main_check(slot, generation)
            st, account = self._badge_holder(slot)
            row = next((r for r in self._public_applications(st, account) if r["ref"] == args.get("ref")), None)
            if row is None:
                raise DemoError(main_agent.BADGE_REMOVE_NONE)
            self.badge_public_leave(slot, row["ref"])
        said = (main_agent.BADGE_REMOVED if row["state"] == "held" else main_agent.BADGE_WITHDRAWN).format(name=row["name"])
        done.append(said)
        return "Done: " + said

    def _main_set_badge_place(self, slot, generation, args, done, refused, opened, typed) -> str:
        """Where they hold a badge they applied for, as they told their agent: the very method the card's tap calls
        (badge_public_place), for one of their own applications as their phone shows it, so every rule applies
        unchanged. Exactly its three fields."""
        if set(args) != main_agent.BADGE_PLACE_ARGS:
            raise DemoError("That isn't how a badge's place is set.")
        with self.lock:  # off the lock in the model's tool callback: every step below needs it, as the card's tap has
            self._main_check(slot, generation)
            st, account = self._badge_holder(slot)
            mine = {r["ref"] for r in self._public_applications(st, account)}
            if args.get("ref") not in mine:
                raise DemoError(badges_module.NO_APPLICATION)
            try:
                self.badge_public_place(slot, args["ref"], args.get("country"), args.get("region"))
            except DemoError:
                if not args.get("region"):
                    raise
                # A region its card can't take yet (its country's list not looked up or shown): the country now, and
                # the region they said once the list is there (_apply_place_wishes), so one ask is enough.
                self.badge_public_place(slot, args["ref"], args.get("country"), None)
                self._keep_place_wish(st, args["ref"], args.get("country"), args.get("region"))
                self._apply_place_wishes()  # the country's list may be there already: the region goes on now
        done.append("I noted where you hold that badge; its card shows what proves it there once Belong has looked it "
                    "up.")
        return "Done: its card now shows what proves it there once Belong has looked it up."

    def _main_tool(self, slot: str, generation: int, tool, args, done: list, refused: list, opened: list,
                   typed: str = "") -> tuple:
        """One tool call of the main agent: (whether it did all it asked, what the model is told). Each runs through
        the methods the person's own taps call, so every rule and Warden check applies unchanged; every id must be one
        of this person's own, as their phone shows it, and anything else is refused with a short reason. What was done
        and what wasn't are kept, in fixed words, for the reply: a tool that did less than asked, or nothing, adds what
        it couldn't do to `refused` as a refusal does, so the model's own words are never shown over it
        (main_agent.reply). `typed` is the person's own message this turn: what a listing's agent counts as their words."""
        if tool not in main_agent.TOOL_NAMES or not isinstance(args, dict):
            refused.append(("do that", "It isn't something I can do here."))
            return False, "Refused: unknown tool, or its arguments aren't an object."
        if tool in main_agent.DRAWS_CARDS and not getattr(self.slots.get(slot), "main_cards", True):
            refused.append((self._MAIN_WHAT[tool], main_agent.NO_CARDS_HERE))
            return False, "Refused: " + main_agent.NO_CARDS_HERE
        before = len(refused)
        try:
            text = getattr(self, "_main_" + tool)(slot, generation, args, done, refused, opened, typed)
        except DemoError as e:
            refused.append((self._MAIN_WHAT[tool], str(e)))
            return False, f"Refused: {e}"
        # A card left for their own tap (main_agent.HELD), or an outcome said only in fixed words (main_agent.FIXED), is
        # what the tool was for: the model is told it went as asked, and the reply is still the tools' own fixed words
        # (main_agent.reply).
        return all(r in (main_agent.HELD, main_agent.FIXED) for r in refused[before:]), text

    def _app_receipt(self, check: str, ref: str, app_key: str = None, account=None, more=None) -> None:
        """Call with the lock held: a public badge application's receipt (public_badge_applied, _checked or _left), with a
        hash made for that badge alone of the applicant (their account's, or the store's own keyed hash of them), inside
        the commitment only."""
        if account is not None:
            key = self._account_key if self._account_key is not None else self._local_ref_key
            who = hmac.new(key, f"public_badge|{ref}|{account}".encode(), hashlib.sha256).hexdigest()
        else:
            who = hashlib.sha256(f"public_app|{app_key}".encode()).hexdigest()
        self.warden.record_public_badge(check, ref, {"application": who, **(more or {})})

    def _main_apply_for_badge(self, slot, generation, args, done, refused, opened, typed) -> str:
        """Apply for a public badge for the person (badges.BadgeBook.public_ask) with the name, proof kinds and expiry
        rule their agent chose from what they said it is for (args: exactly name, proof and lapses: main_agent
        .badge_args_ok, so a call carrying anything else, another person included, is refused): the fixed rule on the
        name and the proof (only kinds Belong can check now), one application per person per badge, and at most
        badges.PUBLIC_BADGES_MAX not over at once (the badge store's rule, then the Warden's check_public_badge_count on
        their own applications, which takes a new one back; at the most, their badges' cards go under the reply so they
        can remove one themselves, never one removed for them).
        A badge Belong has made: their application starts at once. One not made yet: their ask counts as interest, and
        once enough different people asked (plans "public_badge_interest"), Belong's review (public_reviews, at once, off
        the lock); approved, every asker's application starts. What the person is told is fixed words only
        (main_agent.BADGE_*, and main_agent.FIXED keeps the model's own words off), about their own application, the same
        whether anyone else asked or not, never a count, and never that they hold a badge unless they do. It reaches no
        person; where the chat draws cards, their application's card is put under the reply. Nothing about it goes to the
        presenter's log."""
        if self._main_bare(slot):  # first: a bare turn gets the one question whatever the call carries
            return self._main_ask_what(self._main_bare(slot), done, refused)
        if not main_agent.badge_args_ok(args):
            raise DemoError("That isn't how to apply for a badge.")
        with self.lock:
            st = self._main_check(slot, generation)
            account = self._badge_account(slot, st)
            if account is None or st.front == "channel":
                raise DemoError("Public badges need Belong's app for now.")
            name = badges_module.public_display(args.get("name") if isinstance(args.get("name"), str) else "")
            out = self.badges.public_ask(account, name, args.get("proof"), args.get("lapses"), self._real_now(),
                                         self.plan_numbers["public_badge_interest"],
                                         badge_review.allowed_kinds(self.verify_on))
            most = badges_module.PUBLIC_BADGES_MAX  # the limit the reply names: the one that applied
            made = out["outcome"] in ("asked", "applied")
            if made and not self.warden.check_public_badge_count(self.badges.public_applications_of(account)):
                try:  # the new one alone is taken back, before any receipt of it
                    self.badges.public_leave(account, out["ref"], self.plan_numbers["public_badge_interest"])
                except BadgeError:
                    pass
                out, most = {"ref": None, "outcome": "full", "reason": None, "state": None}, PUBLIC_BADGES_MOST
            if made:  # the audit's own count, where the rule acts: whatever was kept, after any take-back (A29)
                self.public_badge_counts.append({"person": st.person_id,
                                                 "found": self._badge_moment("count", None, account)})
                del self.public_badge_counts[:-500]
            if out["outcome"] == "asked":
                key = self._account_key if self._account_key is not None else self._local_ref_key
                self.warden.record_public_badge("public_badge_asked", out["ref"], {"account": hmac.new(
                    key, f"public_badge|{out['ref']}|{account}".encode(), hashlib.sha256).hexdigest()})
                st.receipts.append(self.warden.receipts[-1].to_dict())
            elif out["outcome"] == "applied":
                self._app_receipt("public_badge_applied", out["ref"], account=account)
                st.receipts.append(self.warden.receipts[-1].to_dict())
            cards = st.main_cards
            asker = st
            if out["ref"] is not None:
                asker.badge_replying.add(out["ref"])  # this reply alone says where it stands
                self._keep_place_wish(st, out["ref"], args.get("country"), args.get("region"))
                self._apply_place_wishes()
        choices = []
        try:
            if out["outcome"] == "asked" and out["state"] == "reviewing":
                self.public_reviews(only=out["ref"])
            with self.lock:
                st = self._main_check(slot, generation)
                apps = self._public_applications(st, account)
                mine = next((a for a in apps if a["ref"] == out["ref"]), None)
                # One that is over is gone from their view: why, and for a name too broad its narrower names, come from
                # what a fixed rule keeps of it (public_outcome), said on this reply alone.
                over = self.badges.public_outcome(account, out["ref"]) if mine is None and out["ref"] else None
                if over is not None and over.get("choices"):
                    choices = self._badge_choices(out["ref"], over["choices"])
                if mine is not None:  # told now, by this reply: its progress is said from here on
                    st.badge_said[mine["ref"]] = main_agent.badge_token(mine)
                elif out["ref"] is not None:  # over: this reply says why, so its note is never said again
                    self.badges.public_closure_said(account, out["ref"])
        finally:
            with self.lock:
                asker.badge_replying.discard(out["ref"])
        whys = {**badges_module.REFUSALS, **badges_module.APP_CLOSED}
        if out["outcome"] == "full":
            said = (main_agent.BADGE_FULL if cards else main_agent.BADGE_FULL_IN_APP).format(n=most)
        elif mine is None:
            why = (over or {}).get("why") or out["reason"]
            said = main_agent.BADGE_REFUSED.format(reason=whys.get(why, badges_module.REFUSALS["unchecked"]))
            if choices:  # too broad: the narrower ones, offered on this reply (its buttons where this chat draws cards)
                said += " " + main_agent.badge_narrower(choices, bool(cards))
                if cards:
                    opened.append(("choices", tuple(choices)))
        elif mine["state"] == "held":
            said = main_agent.BADGE_HELD.format(name=mine["name"])
        elif out["outcome"] == "already":  # where it stands, and what to do next
            said = main_agent.badge_already(mine, bool(cards), self.proof_checker is not None)
        elif mine["state"] == "waiting":
            said = main_agent.BADGE_WAITING.format(name=mine["name"])
        elif self.proof_checker is None:  # nothing can be checked here: never ask for proof that can't be sent
            said = main_agent.BADGE_APPLIED_NO_CHECK.format(name=mine["name"])
        elif not cards:  # no card in this chat: it is on the card in Belong's app
            said = main_agent.BADGE_APPLIED_IN_APP.format(name=mine["name"])
        else:
            said = main_agent.BADGE_APPLIED.format(name=mine["name"])
        done.append(said)
        refused.append(main_agent.FIXED)
        # This reply is the turn's whole answer about their badges (main_agent.covered): no second card or line about
        # them in the same turn. A card goes under it only when it shows more than the reply says or offers something
        # to do: at the most, the card of each of theirs (each with Withdraw or Leave); their application's card; never
        # a card for one that is over, which is gone from their view (its narrower badges, if any, are on this reply).
        opened.append(main_agent.SAID_BADGES)
        if cards and out["outcome"] == "full":
            opened += [{"kind": "badge_application", "id": a["ref"]} for a in apps]
        elif mine is not None and cards:
            opened.append({"kind": "badge_application", "id": mine["ref"]})
        return f"Done; what happened: {said} Say it in a few words; never say more than this."

    # -- applying: the person's proof, and Belong's proof check (proof_check.py) ---------------------------------------

    @property
    def proof_checker(self):
        """Belong's proof check of applications, or None (nothing is granted): the choice given, "auto" resolved now
        (proof_check.checker_from_env: OpenAI's model when OPENAI_API_KEY is set, unless BELONG_PROOF_CHECK=rules)."""
        choice = self._proof_checker_choice
        if choice is None or callable(choice):
            return choice
        if choice != "auto":
            return None
        return proof_check.checker_from_env()

    def badge_proof(self, slot: str, ref, photo=None, mime=None, text=None, answers=None, id_photo=None,
                    id_mime=None, link=None) -> str:
        """Call with the lock held: the person's proof for their own application (the chat card): a photo (bytes and its
        type) and/or a short line of text, with an identity document's photo too (id_photo, id_mime) for a badge whose two
        document kinds are needed together (badges.two_slots), the link to their own public profile for a badge proven by
        a code on one (answers to questions are refused: no public badge is proven by them, badges.RETIRED_KINDS),
        held in memory only until Belong's proof check decides (badges.BadgeBook
        .public_proof: the fixed rule, and only an application waiting for proof). Their own agent says in their main
        chat that it was sent and is being checked (_badge_progress). Without a proof
        checker nothing is held: checking needs Belong's AI (proof_check.NEEDS_AI). The check then runs on a thread of
        its own (_checks_soon). Never logged, never on a receipt, never shown to anyone."""
        st, account = self._badge_holder(slot)
        if self.proof_checker is None:
            raise DemoError(proof_check.NEEDS_AI)
        named = isinstance(ref, str) and self._applicant_name(ref, self.badges.asker_key(ref, account)) is not None
        try:
            state = self.badges.public_proof(account, ref, photo, mime, text, self._real_now(), answers, id_photo, id_mime,
                                             link, named)
        except BadgeError as e:
            raise DemoError(str(e))
        key = self.badges.asker_key(ref, account)
        held = self.badges._proofs.get((ref, key)) or {}
        name = proof_check.digest(self._proof_audit_key, "app", ref, key)
        b64 = base64.b64encode(held["photo"]).decode() if held.get("photo") else None
        id_b64 = base64.b64encode(held["id_photo"]).decode() if held.get("id_photo") else None
        got = self.proof_accepted.pop(name, [])[-4:]
        self.proof_accepted[name] = got + [
            proof_check.answers_digest(self._proof_audit_key, held["answers"]) if held.get("answers")
            else proof_check.proof_digest(self._proof_audit_key, held.get("text"), b64, id_b64, held.get("link"))]
        while len(self.proof_accepted) > 1000:
            self.proof_accepted.pop(next(iter(self.proof_accepted)))
        self._badge_progress(slot, st)
        self._checks_soon()
        return state

    def __setattr__(self, name, value):
        """The ID check switched off (verify_on, a plain attribute): no identity document's country is used any more
        (_country_by_account), and first the kept country steps that carried a country it gave go from memory
        (_drop_country_requests), so the audit finds any country step kept while it is off (A30)."""
        if name == "verify_on" and self.__dict__.get("verify_on") is True and value is not True:
            self._drop_country_requests(None)
            self._drop_name_requests(None)
        object.__setattr__(self, name, value)

    def _kyc_country(self, st: _Slot, account):
        """The country of the identity document that verified this person (an ISO code), or None: only while the ID
        check is on (switches.verify_on) and they are verified by it, from the account store when there is one
        (AccountStore.id_country), else their slot's own. Never a listing's place, never anything they typed, never
        asked for: without it, Belong's baseline alone decides."""
        if not self.verify_on or st is None or st.person is None or not st.person.verified:
            return None
        if self.store is not None and isinstance(account, str) and not account.startswith("s|"):
            return self.store.id_country(account)
        c = st.id_country if st.verified_by in (None, "id_check") else None
        return c if isinstance(c, str) and badges_module.COUNTRY_CODE.fullmatch(c) else None

    def _country_candidates(self) -> list:
        """Call with the lock held: the accounts that may have an identity document's country now (each seated
        person's, and each account the store keeps with one: AccountStore.id_country_accounts), never the country."""
        out = [a for slot, st in self.slots.items() if st.person is not None
               for a in (self._badge_account(slot, st),) if isinstance(a, str)]
        if self.store is not None:
            out += [a for a in self.store.id_country_accounts() if a not in out]
        return out

    def _country_by_account(self, account):
        """Call with the lock held: this account's identity document's country as the ID check gives it now
        (_kyc_country for a seated person, else AccountStore.id_country), or None; always None while the ID check is
        off."""
        if not self.verify_on or not isinstance(account, str):
            return None
        for slot, st in self.slots.items():
            if st.person is not None and self._badge_account(slot, st) == account:
                return self._kyc_country(st, account)
        if self.store is not None and not account.startswith("s|"):
            return self.store.id_country(account)
        return None

    def _applicant_country(self, ref, key):
        """Call with the lock held: the country the ID check gives, at this moment, to whoever applied as (ref, key)
        (badges.BadgeBook.asker_key), or None: no copy is held with the proof, so a country is never used once the ID
        check is off or the account is no longer verified by it (TRUST.md #147)."""
        for account in self._country_candidates():
            if hmac.compare_digest(self.badges.asker_key(ref, account), str(key)):
                return self._country_by_account(account)
        return None

    def _kyc_name(self, st: _Slot, account):
        """The name printed on the identity document that verified this person, as the ID check read it, or None: only
        while the ID check is on (switches.verify_on) and they are verified by it, from the account store when there is
        one (AccountStore.id_name), else their slot's own. Used only in their own public badge proof checks, in place of
        a photo of their identity document (TRUST.md #165); never shown, never asked for."""
        if not self.verify_on or st is None or st.person is None or not st.person.verified:
            return None
        if self.store is not None and isinstance(account, str) and not account.startswith("s|"):
            return self.store.id_name(account)
        name = st.id_name if st.verified_by in (None, "id_check") else None
        return name if accounts.id_name_ok(name) else None

    def _name_candidates(self) -> list:
        """Call with the lock held: the accounts that may have an identity document's name now (each seated person's,
        and each account the store keeps with one: AccountStore.id_name_accounts), never the name."""
        out = [a for slot, st in self.slots.items() if st.person is not None
               for a in (self._badge_account(slot, st),) if isinstance(a, str)]
        if self.store is not None:
            out += [a for a in self.store.id_name_accounts() if a not in out]
        return out

    def _name_by_account(self, account):
        """Call with the lock held: this account's identity document's name as the ID check gives it now (_kyc_name for
        a seated person, else AccountStore.id_name), or None; always None while the ID check is off."""
        if not self.verify_on or not isinstance(account, str):
            return None
        for slot, st in self.slots.items():
            if st.person is not None and self._badge_account(slot, st) == account:
                return self._kyc_name(st, account)
        if self.store is not None and not account.startswith("s|"):
            return self.store.id_name(account)
        return None

    def _applicant_name(self, ref, key):
        """Call with the lock held: the name the ID check gives, at this moment, to whoever applied as (ref, key), or
        None: no copy is held with the proof, so a name is never used once the ID check is off or the account is no
        longer verified by it (TRUST.md #165)."""
        for account in self._name_candidates():
            if hmac.compare_digest(self.badges.asker_key(ref, account), str(key)):
                return self._name_by_account(account)
        return None

    def _drop_name_requests(self, account=None) -> None:
        """Call with the lock held, just before an identity document's name stops being an applicant's (as
        _drop_country_requests, for the name): each kept examine request of their applications that carried that very
        name (as its keyed digest) goes from memory. A kept request that carried any other name stays, for the audit to
        find (A30)."""
        if not self.verify_on or getattr(self, "proof_requests", None) is None or self.badges._store is None:
            return
        refs = self.badges.public_refs()
        gone = set()
        for a in ([account] if account is not None else self._name_candidates()):
            name = self._name_by_account(a)
            if name is not None:
                gone |= {(proof_check.digest(self._proof_audit_key, "app", ref, self.badges.asker_key(ref, a)),
                          proof_check.digest(self._proof_audit_key, proof_check.VERIFIED_NAME, name)) for ref in refs}
        if gone:
            self.proof_requests[:] = [x for x in self.proof_requests if not (
                isinstance(x, dict) and x.get(proof_check.VERIFIED_NAME) is not None
                and (x.get("app"), x.get(proof_check.VERIFIED_NAME)) in gone)]

    def _drop_country_requests(self, account=None) -> None:
        """Call with the lock held, just before an identity document's country stops being an applicant's (their
        verification changed or removed, their account deleted: account; the ID check switched off: None, everyone).
        Each kept country step (A30) of their applications that carried that very code goes from memory: it was right
        when it was sent, and nothing keeps an application tied to a country once the ID check no longer gives it. A
        kept step that carried any other code stays, for the audit to find."""
        if not self.verify_on or getattr(self, "proof_requests", None) is None or self.badges._store is None:
            return
        refs = self.badges.public_refs()
        gone = set()
        for a in ([account] if account is not None else self._country_candidates()):
            c = self._country_by_account(a)
            if c is not None:
                gone |= {(proof_check.digest(self._proof_audit_key, "app", ref, self.badges.asker_key(ref, a)), c)
                         for ref in refs}
        if gone:
            self.proof_requests[:] = [x for x in self.proof_requests if not (
                isinstance(x, dict) and set(x) == proof_check.COUNTRY_KEYS | {"app"}
                and (x.get("app"), x.get("country")) in gone)]

    @staticmethod
    def _keep_place_wish(st, ref, country, region) -> None:
        """Where they said they hold a badge as they asked for it (their own words to their own agent): a country the
        world list knows and a region in a region's shape, kept in memory on their own slot only until their card can
        take it (_apply_place_wishes), never shown to anyone else, never a receipt, gone at a restart."""
        code = badges_module.place_country(country) if isinstance(country, str) else None
        if code is None:
            return
        reg = region.strip() if isinstance(region, str) and region.strip() else None
        if reg is not None and badges_module.region_problem(reg):
            reg = None
        if not hasattr(st, "badge_place_wish") or st.badge_place_wish is None:
            st.badge_place_wish = {}
        st.badge_place_wish[ref] = (code, reg)

    def _apply_place_wishes(self) -> None:
        """Call with the lock held: each place a person said for a badge in their own words to their own agent, put on
        their own application through the very method the card's tap calls (badge_public_place), as far as the card can
        take it now (_put_place_wish). Kept until done, refused, or the application is no longer waiting for proof."""
        for slot, st in list(self.slots.items()):
            wishes = getattr(st, "badge_place_wish", None)
            if not wishes or st.person is None:
                continue
            for ref, (country, region) in list(wishes.items()):
                try:
                    if self._put_place_wish(slot, st, ref, country, region):
                        wishes.pop(ref, None)
                except DemoError:
                    wishes.pop(ref, None)

    def _row_of(self, slot, st, ref):
        account = self._badge_account(slot, st)
        return next((r for r in self._public_applications(st, account) if r["ref"] == ref), None) if account else None

    def _put_place_wish(self, slot, st, ref, country, region) -> bool:
        """One said place onto one application, as far as its card can take it now: the country when the card asks one
        or holds another; then the region, from that country's list (case aside) when the list is there, or directly
        when the card already holds a region of that country. Whether it is done (nothing more to wait for)."""
        row = self._row_of(slot, st, ref)
        if row is None or row.get("state") != "proof":
            return row is None or row.get("state") not in ("waiting",)  # gone or decided: done; not open yet: wait
        b = self.badges._rows("SELECT setup, by_place FROM public_badges WHERE ref=?", (ref,))
        if not b or b[0]["setup"] is None:
            return False  # its setup not done yet: whether a place matters isn't known
        if not b[0]["by_place"]:
            return True  # no place is asked of this badge
        place = row.get("place") or {}
        if row.get("place_ask") == "country" or (place and place.get("country") != country):
            self.badge_public_place(slot, ref, country, None)
            row, place = self._row_of(slot, st, ref), {"country": country, "region": None}
        if region is None:
            return True
        if str(place.get("region") or "").casefold() == region.casefold():
            return True
        if place.get("region"):  # another region of the same country picked: back to the country, so its list shows
            self.badge_public_place(slot, ref, country, None)
            row = self._row_of(slot, st, ref)
        if row is not None and row.get("place_ask") == "region":
            listed = {str(r).casefold(): r for r in (row.get("regions") or ())}
            if region.casefold() in listed:
                self.badge_public_place(slot, ref, country, listed[region.casefold()])
            return True  # their region, or not one of that country's: the card asks
        return False  # that country's list not looked up yet: wait for it

    def badge_public_place(self, slot: str, ref, country, region=None) -> None:
        """Call with the lock held: where they hold the badge, for their own application waiting for proof
        (badges.BadgeBook.public_set_place: a country the world list knows and, only once that country's research says
        it is granted region by region, a region from its list). The card's tap and their own agent call this same
        method. Theirs alone: no receipt, never on the presenter's log or anyone else's phone. Belong's AI then researches
        what proves the badge there, once for everyone in that place (badge_places, on the checks' own thread)."""
        st, account = self._badge_holder(slot)
        try:
            self.badges.public_set_place(account, ref, country, region if region not in ("", None) else None,
                                         self._real_now())
        except BadgeError as e:
            raise DemoError(str(e))
        self.changes += 1
        self._checks_soon()

    def badge_places(self, limit: int = 3) -> int:
        """Belong's research of what proves a made badge where its applicants hold it (badges.BadgeBook
        .public_places_pending: each place asked for, a country first and a region of it only once that country's
        research says it is granted region by region), once for everyone in that place. Called WITHOUT the lock; the
        request (proof_check.place_request: the badge's name, its kinds, the country and the region, nothing else) is
        let out only through the Warden's check (exit_place_request) and kept for the audit (A30); the checker is called
        off the lock, under a meter of its own (charged to no person), with no Belong-wide daily cap (one application
        causes at most PLACE_CHANGES_PER_DAY places a day). Its answer is read strictly
        (proof_check.read_place), then let through only by the Warden (exit_place_research) before the badge store keeps
        it (public_place_done). Nothing usable: tried again later, PLACE_TRIES times in all, then that place shows the
        badge's own words (public_place_failed). How many places were researched."""
        checker = self.proof_checker
        if checker is None:
            return 0
        with self.lock:
            generation, now = self.generation, self._real_now()
            jobs = [j for j in self.badges.public_places_pending(now, limit)
                    if (j["ref"], j["country"], j["region"]) not in self._placing]
            self._placing.update((j["ref"], j["country"], j["region"]) for j in jobs)
        done = 0
        try:
            for j in jobs:
                got = None
                with self.lock:
                    req = self.warden.exit_place_request(proof_check.place_request(j["name"], j["kinds"], j["country"],
                                                                                   j["region"]), j["country"], j["region"])
                    if req is not None:
                        rec = proof_check.kept(req)
                        self.proof_requests.append(rec)
                        del self.proof_requests[:-500]
                        self.proof_found.append({"of": rec, "found": self._badge_moment("place_request", rec)})
                        del self.proof_found[:-500]
                try:
                    if req is None:
                        raise proof_check.ProofCheckUnavailable("not let out")
                    with usage.metering():  # Belong's own call: on no person's allowance
                        got = proof_check.read_place(checker("place", req), j["kinds"], j["region"])
                except Exception as e:
                    got = None
                    self._said_error("place research", e)
                with self.lock:
                    if generation != self.generation:
                        return done
                    if got is not None and got[0] == "unsure":  # it couldn't find how: the badge's own words, at once
                        self._said_setup(["place", "unsure"])
                        self.badges.public_place_failed(j["ref"], j["country"], j["region"], self._real_now(), final=True)
                        self.changes += 1
                        continue
                    shown = self.warden.exit_place_research(got, j["kinds"], j["region"]) if got is not None else None
                    if shown is None or not self.badges.public_place_done(j["ref"], j["country"], j["region"], shown):
                        self._said_setup(["place", "unreadable" if got is None else "refused"])
                        self.badges.public_place_failed(j["ref"], j["country"], j["region"], self._real_now())
                        continue
                    done += 1
                    self.changes += 1
                    self._apply_place_wishes()  # a place they said as they asked: now their card can take it
        finally:
            with self.lock:
                self._placing.difference_update((j["ref"], j["country"], j["region"]) for j in jobs)
        return done

    def badge_public_leave(self, slot: str, ref) -> None:
        """Call with the lock held: they leave a public badge they hold, or withdraw an application at any time, one
        still waiting for its badge to open included (badges.BadgeBook.public_leave: their ask no longer counts), with a
        public_badge_left receipt."""
        st, account = self._badge_holder(slot)
        try:
            self.badges.public_leave(account, ref, self.plan_numbers["public_badge_interest"])
        except BadgeError as e:
            raise DemoError(str(e))
        self._app_receipt("public_badge_left", ref, account=account)
        st.receipts.append(self.warden.receipts[-1].to_dict())

    def badge_public_active(self, slot: str, ref, active) -> None:
        """Call with the lock held: turn one of their own held public badges on (shown on their profile) or off (still
        held, never shown or used; badges.BadgeBook.public_set_active), at most badges.ACTIVE_MAX on at once, refused
        in fixed words (badges.ACTIVE_FULL). Turned on, the Warden counts their own list again
        (check_public_badge_active) and one past its own most is turned off again with the same words. The card's switch
        and their own agent call this same method. Theirs alone: no receipt, never on the presenter's log or anyone
        else's phone; no public badge reaches the board, a match or the Matchmaker either way."""
        st, account = self._badge_holder(slot)
        try:
            self.badges.public_set_active(account, ref, active)
        except BadgeError as e:
            raise DemoError(str(e))
        if active is True and not self.warden.check_public_badge_active(self.badges.public_applications_of(account)):
            self.badges.public_set_active(account, ref, False)
            raise DemoError(badges_module.ACTIVE_FULL)
        self.changes += 1

    def _keep_proof_request(self, request: dict, app=None) -> None:
        with self.lock:
            self._kept_proof_request(request, app)

    def _kept_proof_request(self, request: dict, app=None) -> None:
        """Call with the lock held: one request to Belong's proof checker, kept for the audit without the proof (A30)."""
        rec = proof_check.kept(request, self._proof_audit_key, app)
        self.proof_requests.append(rec)
        del self.proof_requests[:-500]
        if set(request) == set(proof_check.ANSWERS_KEYS):
            self.proof_found.append({"of": rec, "found": self._badge_moment("answers_request", rec)})
            del self.proof_found[:-500]
        elif set(request) == set(proof_check.EXAMINE_KEYS):  # its checklist judged by the badge's own then
            self.proof_found.append({"of": rec, "found": self._badge_moment("examine_request", rec)})
            del self.proof_found[:-500]

    def _expire_proofs(self) -> None:
        """Call with the lock held: a proof held badges.PROOF_HOLD_HOURS without a decision is dropped and its
        application closes ("unchecked_proof"), each with its public_badge_checked receipt."""
        for ref, key in self.badges.public_expire_proofs(self._real_now()):
            self._app_receipt("public_badge_checked", ref, app_key=key, more={"outcome": "unchecked_proof", "by": "agent"})
            self._badge_progress_of(ref, key)  # its applicant's own line: closed, with its reason

    def proof_checks(self, only=None, limit: int = 3) -> int:
        """Belong's proof check of applications whose proof is held (badges.BadgeBook.public_checks_pending). Called
        WITHOUT the lock: each job is taken under it (one check out per application at once, no daily cap); the
        checker is called off it, under a meter of its own (charged to no person): first, when the ID check gave the
        applicant's identity document a country, the country step (_country_step), whose strict "not_allowed" closes
        that application alone (badges.COUNTRY_REFUSAL) before the proof is sent anywhere; then the research for that badge
        (proof_check.research_request: its name and proof kinds only; the notes kept in memory for that badge), then the
        examination (proof_check.examine_request: the badge, the notes and the person's proof, nothing else), each
        request kept for the audit without the proof (A30). Its answer is read strictly (proof_check.read_verdict); only
        an approve grants. Anything else, an error included, is a failed check: tried again later, then the application
        closes (public_check_failed), never a pass. A verdict counts only if the demo wasn't reset meanwhile and for the
        very proof that was sent (check_open); the proof is dropped at the decision. only: an (ref, app_key) to check
        alone. How many were decided. Made badges waiting for their setup get it first (badge_setups)."""
        checker = self.proof_checker
        if checker is not None and only is None:
            self.badge_setups()
            self.badge_places()
        with self.lock:
            self._expire_proofs()
            if checker is None:
                return 0
            generation, now = self.generation, self._real_now()
            jobs = []
            for p in self.badges.public_checks_pending(now, limit if only is None else None):
                k = (p["ref"], p["key"])
                if (only is not None and k != tuple(only)) or k in self._checking:
                    continue
                self._checking.add(k)
                jobs.append(p)
        decided, left = 0, [(p["ref"], p["key"]) for p in jobs]
        try:
            while jobs:
                p = jobs.pop(0)
                k = (p["ref"], p["key"])
                answer, failed, allowed, sent, by_code, gone, part = None, False, None, None, None, False, None
                try:
                    with usage.metering():  # Belong's own call: on no person's allowance
                        allowed = self._country_step(checker, p, k)
                        if allowed == "not_allowed":
                            raise _NotAllowedThere()  # closed below: the proof goes no further than Belong's memory
                        if badges_module.QUESTIONS in p["kinds"]:  # a questionnaire: the answers step alone
                            answer = self._answers_step(checker, p, k)
                        else:
                            answer, sent = self._examine_step(checker, p, k)
                except _NotAllowedThere:
                    pass
                except _NameGone:
                    gone = True
                except _RefusedByCode as e:  # a profile page that couldn't be opened, or without their code
                    by_code = e.code
                except Exception as e:
                    failed = True
                    self._said_error("proof check", e)
                p_kinds, n_questions = list(p["kinds"]), len(p.get("questions") or ())
                n_items = (sent or {}).get("items", len(p.get("checklist") or ()))
                proof_id, p = p["proof_id"], None  # the job's own copy of the proof goes now
                with self.lock:
                    self._checking.discard(k)
                    left.remove(k)
                    if generation != self.generation:
                        return decided
                    real_now = self._real_now()
                    if not gone and (sent or {}).get(NAME_SENT) is not None:  # sent on their ID check's name: it
                        now_name = self._applicant_name(k[0], k[1])  # still has to be theirs as the verdict lands
                        gone = now_name is None or not hmac.compare_digest(
                            proof_check.digest(self._proof_audit_key, proof_check.VERIFIED_NAME, now_name),
                            sent[NAME_SENT])
                    if gone:  # sent on their ID check's name, which it no longer gives: back to waiting for proof
                        self.badges.public_proof_back(k[0], k[1], proof_id)
                        self._badge_progress_of(k[0], k[1])
                        continue
                    if allowed == "not_allowed":
                        verdict = ("refuse", badges_module.COUNTRY_REFUSAL)
                    elif by_code is not None:
                        verdict = ("refuse", by_code)
                    elif failed:
                        verdict = None
                    elif badges_module.QUESTIONS in p_kinds:  # answers: their own strict reading, no unsure
                        verdict = proof_check.read_answers(answer, n_questions)
                    else:  # with the number of checklist items the request carried, never more
                        verdict = proof_check.read_verdict(answer, real_now[:10], n_items,
                                                           {k: v for k, v in (sent or {}).items()
                                                            if k not in ("items", NAME_SENT)})
                        part = proof_check.verdict_part(answer, verdict) if verdict is not None else None
                    if verdict is None:
                        if not failed:
                            self._said_error("proof check", None)
                        state = self.badges.public_check_failed(k[0], k[1], proof_id, real_now)
                        if state == "closed":
                            self._app_receipt("public_badge_checked", k[0], app_key=k[1],
                                              more={"outcome": "unchecked_proof", "by": "agent"})
                        self._badge_progress_of(k[0], k[1])
                        continue
                    state = self.badges.public_check_decide(k[0], k[1], proof_id, verdict, real_now, part)
                    if state is not None:  # "proof": sent back for another (badges.RESEND), its outcome the code
                        outcome = "held" if state == "held" else verdict[1] if verdict[0] == "refuse" else "expired"
                        self._app_receipt("public_badge_checked", k[0], app_key=k[1],
                                          more={"outcome": outcome, "by": "agent"})
                        decided += 1
                        if verdict[0] == "refuse" and verdict[1] in badges_module.MISFIT \
                                and self.badges.public_misfits(k[0]) >= badges_module.MISFIT_APPLICANTS:
                            # proofs keep not fitting it, across applicants: the badge goes back to review, once
                            self.badges.public_recheck(k[0], "sent_back_often", badge_review.RULES_VERSION)
                        self._badge_progress_of(k[0], k[1])
        finally:  # what this run still held (a generation change, or an error): free for the next run
            with self.lock:
                self._checking.difference_update(left)
        return decided

    def _examine_step(self, checker, p: dict, k: tuple):
        """Call WITHOUT the lock, inside proof_checks' meter: the research for that badge (proof_check.research_request:
        its name and proof kinds only; the notes kept in memory for that badge, asked once), then the examination
        (proof_check.examine_request: the badge, the notes, its checklist and where its proof comes from as the store
        keeps them, and the person's proof, nothing else), each request kept for the audit without the proof (A30). The
        examination's answer, unread (proof_checks reads it strictly), and what read_verdict needs of the request it
        answers: its kinds, whether together and whether each photo, a number and a link went (never what they were). A proof with a link to a public
        profile opens that page first (self.proof_fetcher: proof_fetch's rules, the badge's own sites only), and only a
        page with the applicant's own code on it, by code (badges.BadgeBook.public_page_checked), goes to the AI with the
        link, the code replaced by its mark (badges.mark_code); otherwise _RefusedByCode (PAGE_UNREACHABLE or CODE_MISSING) and nothing is sent anywhere."""
        page = None
        if p.get("link"):
            try:
                page = self.proof_fetcher(p["link"], list(p.get("sites") or ()))
            except Exception:
                raise _RefusedByCode(badges_module.PAGE_UNREACHABLE)
            with self.lock:  # the page as the AI may see it: the code replaced by its mark, or None without it
                page = self.badges.public_page_checked(k[0], k[1], p["proof_id"], page)
            if not page:
                raise _RefusedByCode(badges_module.CODE_MISSING)
        notes = self._research_notes(checker, p["name"], p["kinds"])
        with self.lock:  # where they hold it, as the Warden lets it into their own check alone
            place = self.warden.exit_examine_place(proof_check.examine_place(p.get("place")), p["kinds"])
            # the name their own ID check read, read from it now (never held with the proof), in place of an identity
            # document's photo, as the Warden lets it into their own check alone (TRUST.md #165)
            held_name = self._applicant_name(k[0], k[1]) if p.get("named") else None
            if p.get("named") and held_name is None:
                raise _NameGone()  # nothing is sent: never checked without what stood in for the identity document
            verified_name = self.warden.exit_verified_name(held_name, p["kinds"], bool(p.get("id_photo")), held_name) \
                if held_name is not None else None
            items = (p.get("place") or {}).get("checklist") if place is not None else p.get("checklist")
            ereq = proof_check.examine_request(p["name"], p["kinds"], p["lapses"], notes, p["text"], p["photo"],
                                               p["mime"], p.get("severity"), items,
                                               [] if place is not None else p.get("where"), p.get("id_photo"),
                                               p.get("id_mime"), p.get("together") is True, p.get("link"), page, place,
                                               verified_name)
            # Kept in the same hold that read the name, so a name dropped (_drop_name_requests) is never kept after
            self._kept_proof_request(ereq, proof_check.digest(self._proof_audit_key, "app", k[0], k[1]))
            # the name sent, as its keyed digest only: the verdict counts only while the ID check still gives it
            name_sent = proof_check.digest(self._proof_audit_key, proof_check.VERIFIED_NAME, verified_name) \
                if verified_name is not None else None
        page = None
        verified_name = held_name = None
        sent = {"proof": list(ereq["proof"]), "together": ereq["together"], "photo": True if ereq["photo"] else None,
                "id_photo": True if ereq["id_photo"] else None, "items": len(ereq["checklist"]),
                "text": True if ereq["text"] else None, "link": True if ereq["link"] else None,
                proof_check.VERIFIED_NAME: True if ereq[proof_check.VERIFIED_NAME] else None, NAME_SENT: name_sent}
        return checker("examine", ereq), sent

    def _research_notes(self, checker, name, kinds) -> str:
        """Call WITHOUT the lock, inside a meter: the research notes for one badge (proof_check.research_request: its name
        and proof kinds only), asked once and kept in memory for that badge, each request kept for the audit (A30) and
        each set of notes as a keyed digest. The setup step and every examination of that badge are given these, so the
        web is searched once per badge. Raises when there are none."""
        rkey = (name, tuple(kinds))
        with self.lock:
            notes = self._proof_research.get(rkey)
        if notes is None:
            rreq = proof_check.research_request(name, kinds)
            self._keep_proof_request(rreq)
            notes = proof_check.read_research(checker("research", rreq))
            if notes is None:
                raise proof_check.ProofCheckUnavailable("no research")
            with self.lock:
                self._proof_research[rkey] = notes
                self.research_digests.append([str(name), proof_check.digest(
                    self._proof_audit_key, "research", notes[:proof_check.RESEARCH_MAX])])  # whose notes they are
                del self.research_digests[:-500]
        return notes

    def _answers_step(self, checker, p: dict, k: tuple):
        """Call WITHOUT the lock, inside proof_checks' meter: a questionnaire badge's check (proof_check.answers_request:
        the badge's name, its severity, its questions as the store keeps them, the same for everyone, and the person's
        answers, nothing else), kept for the audit without the answers (A30). No research and no web search. Its answer,
        unread (proof_checks reads it strictly: proof_check.read_answers)."""
        areq = proof_check.answers_request(p["name"], p["questions"], p["answers"], p.get("severity"))
        if areq is None:
            raise proof_check.ProofCheckUnavailable("no answers to send")
        self._keep_proof_request(areq, proof_check.digest(self._proof_audit_key, "app", k[0], k[1]))
        return checker("answers", areq)

    def badge_setups(self, limit: int = 3) -> int:
        """Belong's setup of made public badges (proof_check.setup_request: each badge's name, proof kinds, severity and
        research notes, the research step run first when that badge has none yet, once, before anyone sends anything,
        and again once per setup rules version: badges.SETUP_RULES): what to send, what the badge means and the
        checklist of what its proof must show and where it comes from in the main countries that grant it, the same for
        everyone, and whether its proof kinds are
        realistic for it. An answer that they aren't (proof_check.read_setup's fit) sends the badge back to Belong's
        review with that code, at most once per review rules version (badges.BadgeBook.public_recheck), and nothing is
        kept; once that was used, the setup is kept like any other, so it never loops. Called WITHOUT the lock; the checker is
        called off it, under a meter of its own (charged to no person), with no daily cap. The answer is read
        strictly (proof_check.read_setup), then let through only by the Warden (exit_badge_setup) before the badge store
        keeps it (public_setup_done; the Warden takes out only the parts that fail, and refuses it if too little is
        left). Nothing readable, or nothing let through: tried again later, SETUP_TRIES times in all, then none for good
        (public_setup_failed), so the badge keeps fixed words and a questionnaire badge no questions.
        The request is kept for the audit (A30, as a setup request). How many were set up."""
        checker = self.proof_checker
        if checker is None:
            return 0
        with self.lock:
            generation, now = self.generation, self._real_now()
            jobs = [b for b in self.badges.public_setups_pending(now, limit) if b["ref"] not in self._setting_up]
            self._setting_up.update(b["ref"] for b in jobs)
        done = 0
        try:
            for b in jobs:
                got, why = None, None
                try:
                    with usage.metering():  # Belong's own call: on no person's allowance
                        # the web searched here, once per badge; a questionnaire has no document to research
                        notes = "" if badges_module.QUESTIONS in b["kinds"] else self._research_notes(
                            checker, b["name"], b["kinds"])
                        sreq = proof_check.setup_request(b["name"], b["kinds"], b["severity"], notes,
                                                         b.get("together") is True)
                        self._keep_proof_request(sreq)
                        answer = checker("setup", sreq)
                        got = proof_check.read_setup(answer, b["kinds"])
                        why = proof_check.setup_problem(answer, b["kinds"]) if got is None else None
                except Exception as e:
                    got, why = None, "error"
                    self._said_error("badge setup", e)
                with self.lock:
                    if generation != self.generation:
                        return done
                    if got is None:
                        self._said_setup(["unreadable", why or "shape"])
                        self._setup_failed(b)
                        continue
                    got, fit = got
                    if fit != "fits" and self.badges.public_recheck(b["ref"], fit, badge_review.RULES_VERSION):
                        self._reviews_soon()  # back to Belong's review with that code; its setup waits for it
                        continue
                    shown = self.warden.exit_badge_setup(got, b["kinds"])
                    codes = warden_rules.setup_problem_codes(got, b["kinds"])
                    if shown is None or not self.badges.public_setup_done(b["ref"], shown):
                        self._said_setup(["refused" if shown is None else "not_kept", *codes])
                        self._setup_failed(b)  # a failed try: asked afresh later
                        continue
                    if codes:  # kept with parts taken out (fixed words show for them)
                        self._said_setup(["reduced", *codes])
                    done += 1
                    self._apply_place_wishes()  # a place they said as they asked: now their card can take it
        finally:
            with self.lock:
                self._setting_up.difference_update(b["ref"] for b in jobs)
        return done

    def _setup_failed(self, b: dict) -> None:
        """Call WITH the lock: one failed setup try (badges.BadgeBook.public_setup_failed). When it leaves for good with
        no sites a badge proven by a code on a public profile (no one could ever send that proof), the badge goes back to
        Belong's review (public_recheck, no_such_issuer: no site shows it), so the review can choose other proof. When it
        leaves for good, that badge's research notes are dropped (_proof_research), so its retry after SETUP_RETRY_HOURS
        researches it afresh instead of reusing notes that kept failing it."""
        left = self.badges.public_setup_failed(b["ref"], self._real_now()) == "failed"
        if left:  # its research notes are asked afresh next time: notes that kept failing it are never reused
            self._proof_research.pop((b["name"], tuple(b.get("kinds") or ())), None)
        if left and badges_module.PROFILE_CODE in tuple(b.get("kinds") or ()) \
                and self.badges.public_recheck(b["ref"], "no_such_issuer", badge_review.RULES_VERSION):
            self._reviews_soon()

    def _country_step(self, checker, p: dict, k: tuple):
        """Call WITHOUT the lock, inside proof_checks' meter: the country step of one application's check
        (proof_check.py step 0), only when the ID check gives the applicant's identity document a country at this very
        moment (_applicant_country, read under the lock: never a copy held with their proof, so never once the ID check
        is off or their account no longer verified by it). Its request is the badge's name, its proof kinds and that code
        alone (proof_check.country_request), let out only through the Warden's check (exit_country_request: exactly that
        shape, and the very code just read from the ID check), kept for the audit (A30) in the same step and read strictly
        (proof_check.read_country). The answer is about a badge and a country, never anyone, so it is kept in memory for
        that badge and country and asked once. None when there is no country (no step: the baseline alone);
        "allowed" (the check goes on, granting nothing) or "not_allowed" (that person's application closes alone);
        anything else raises, a check with no verdict."""
        with self.lock:
            country = self._applicant_country(k[0], k[1])
            if country is None:
                return None
            ckey = (p["name"], tuple(p["kinds"]), country)
            known = self._proof_country.get(ckey)
            if known is not None:
                return known
            creq = self.warden.exit_country_request(proof_check.country_request(p["name"], p["kinds"], country), country)
            if creq is None:
                raise proof_check.ProofCheckUnavailable("not let out")
            rec = proof_check.kept(creq, self._proof_audit_key, proof_check.digest(self._proof_audit_key, "app", k[0], k[1]))
            self.proof_requests.append(rec)
            del self.proof_requests[:-500]
            # the audit's check that an application of that badge stood behind it then (A30 "country_request")
            self.proof_found.append({"of": rec, "found": self._badge_moment("country_request", rec)})
            del self.proof_found[:-500]
        got = proof_check.read_country(checker("country", creq))
        if got is None:
            raise proof_check.ProofCheckUnavailable("no country verdict")
        with self.lock:
            self._proof_country[ckey] = got
        return got

    def _checks_soon(self) -> None:
        """Call with the lock held (each tick, and after a proof is sent): proofs held too long dropped first, then
        Belong's proof checks waiting, on a thread of its own (one at a time), when there is a checker and anything
        waits. Not with run_inline: tests and the probe call proof_checks themselves."""
        self._expire_proofs()  # whether or not there is a checker now: no proof is held past its hours
        if self.run_inline or self.proof_checker is None:
            return
        if self._check_thread is not None and self._check_thread.is_alive():
            return
        if not self.badges.held_proofs() and not self.badges.public_setups_pending(self._real_now(), 1) \
                and not self.badges.public_places_pending(self._real_now(), 1):
            return

        def run():
            try:
                self.proof_checks()
            except Exception:
                pass
            self._persist_after_thread()
        self._check_thread = threading.Thread(target=run, daemon=True)
        self._check_thread.start()

    # -- Belong's review of public badges (badge_review.py) ------------------------------------------------------------

    @property
    def badge_reviewer(self):
        """The review agent for public badge names, or None (Belong staff review by hand): the choice given, "auto"
        resolved now (BELONG_BADGE_REVIEW=ai|rules, else the session's own model agent when it has a strict JSON
        call)."""
        choice = self._badge_reviewer_choice
        if choice is None or callable(choice):
            return choice
        if choice != "auto":
            return None
        wanted = os.environ.get("BELONG_BADGE_REVIEW", "").strip().lower()
        llm = self.llm
        if wanted == "rules" or llm is None or not hasattr(llm, "chat_json"):
            return None
        return badge_review.AgentReviewer(llm)

    def public_reviews(self, only=None, limit: int = 3) -> int:
        """Belong's review of public badges waiting for it (badges.BadgeBook.public_pending). Called WITHOUT the lock:
        each request is built under it (badge_review.request: the name, similar names and the proof kinds allowed,
        nothing else) and kept for the audit (A29); the reviewer is called off it, under a meter of its own (charged to
        no person); its answer is read strictly (badge_review.read_review), and anything else leaves the proposal in
        review, never made, to be tried again later. A verdict counts only if the demo wasn't reset meanwhile, and an
        approval meets the fixed rule again (public_decide). Without a reviewer nothing is sent: Belong staff review by
        hand. How many were decided."""
        reviewer = self.badge_reviewer
        with self.lock:
            if reviewer is None:
                return 0
            generation, now = self.generation, self._real_now()
            kinds = badge_review.allowed_kinds(self.verify_on)
            jobs = []
            for p in self.badges.public_pending(now, limit if only is None else None):
                if (only is not None and p["ref"] != only) or p["ref"] in self._reviewing:
                    continue  # another run is reviewing it now: one review, one paid call
                self._reviewing.add(p["ref"])
                req = badge_review.request(p["name"], self.badges.public_similar(badges_module.public_key(p["name"])),
                                           kinds, p["proof"], p["lapses"], None, None)
                rec = copy.deepcopy(req)
                found = self._badge_moment("review_request", rec)  # before either is kept
                self.review_requests.append(rec)
                self.review_found.append({"of": rec, "found": found})
                del self.review_requests[:-500], self.review_found[:-500]
                jobs.append((p["ref"], req))
        decided, left = 0, [ref for ref, _ in jobs]
        try:
            for ref, req in jobs:
                try:
                    with usage.metering():  # Belong's own call: on no person's allowance
                        answer = reviewer(req)
                    failed = False
                except Exception:
                    answer, failed = None, True
                with self.lock:
                    self._reviewing.discard(ref)
                    left.remove(ref)
                    if generation != self.generation:
                        return decided
                    verdict = None if failed else badge_review.read_review(answer, kinds)
                    if verdict is None:
                        self.badges.public_failed(ref, self._real_now())
                        continue
                    if verdict[0] == "narrow":  # too broad: only names that pass the fixed rule and the Warden's check
                        names = [badges_module.public_display(n) for n in verdict[1]]
                        verdict = ("narrow", tuple(self.warden.exit_badge_choices(
                            [n for n in names if not badges_module.public_name_problem(n)])))
                    state = self.badges.public_decide(ref, verdict, "agent", self._real_now(), badge_review.RULES_VERSION)
                    if state is not None:
                        self._public_decided(ref, state)  # with its askers' own lines: open, or closed with its reason
                        decided += 1
        finally:  # what this run still held (a generation change, or an error): free for the next run
            with self.lock:
                self._reviewing.difference_update(left)
        return decided

    def public_rereviews(self, limit: int = 3) -> int:
        """Belong's review again of made public badges (badges.BadgeBook.public_rereviews_pending): every one decided
        under older review rules than badge_review.RULES_VERSION, and one sent back once per version because its setup
        step or its applicants said its proof doesn't fit (badges.RECHECKS). Called WITHOUT the lock, like
        public_reviews: the request is the same fixed rule (badge_review.request, with how it is proven now and why it is
        back), kept for the audit (A29); the answer is read as strictly (read_review), with no daily cap either. An
        approval changes only how it is proven (proof kinds, expiry, severity: public_redecide, with the fixed rule on
        its name again), and its setup is done again when that changed or it predates badges.SETUP_RULES; anything
        else keeps it as it is under this version, and a failed call is tried again later. It never takes a badge away and never grants it to anyone. A public_badge_reviewed
        receipt each ("reproven" or "kept", by "agent"). How many were decided."""
        reviewer = self.badge_reviewer
        with self.lock:
            if reviewer is None or self.badges._store is None:
                return 0
            # where made badges go back to the review, the review agent's refusals under older rules are retired too
            self.badges.public_refusals_retired(badge_review.RULES_VERSION)
            generation, now = self.generation, self._real_now()
            kinds = badge_review.allowed_kinds(self.verify_on)
            jobs = []
            for p in self.badges.public_rereviews_pending(now, badge_review.RULES_VERSION, limit):
                if p["ref"] in self._reviewing:
                    continue
                self._reviewing.add(p["ref"])
                req = badge_review.request(p["name"], self.badges.public_similar(badges_module.public_key(p["name"])),
                                           kinds, p["proof"], p["lapses"], p["severity"], p["recheck"],
                                           p.get("together") is True)
                rec = copy.deepcopy(req)
                found = self._badge_moment("review_request", rec)
                self.review_requests.append(rec)
                self.review_found.append({"of": rec, "found": found})
                del self.review_requests[:-500], self.review_found[:-500]
                jobs.append((p["ref"], req))
        decided, left = 0, [ref for ref, _ in jobs]
        try:
            for ref, req in jobs:
                try:
                    with usage.metering():  # Belong's own call: on no person's allowance
                        answer = reviewer(req)
                    failed = False
                except Exception as e:
                    answer, failed = None, True
                    self._said_error("badge review", e)
                with self.lock:
                    self._reviewing.discard(ref)
                    left.remove(ref)
                    if generation != self.generation:
                        return decided
                    verdict = None if failed else badge_review.read_review(answer, kinds)
                    if verdict is None:
                        state = self.badges.public_rereview_failed(ref, self._real_now(), badge_review.RULES_VERSION)
                    else:
                        state = self.badges.public_redecide(ref, verdict, badge_review.RULES_VERSION, self._real_now())
                    if state is not None:
                        self.warden.record_public_badge("public_badge_reviewed", ref, {
                            "outcome": "reproven" if state == "changed" else "kept", "by": "agent"})
                        self._badge_progress_of()
                        decided += 1
        finally:
            with self.lock:
                self._reviewing.difference_update(left)
        return decided

    def _said_error(self, what: str, e) -> None:
        """A step of Belong's own AI that gave no verdict, said on the server's error output so a stall can be found: its
        name and the error's type name alone (never its words, never what was sent). Not in tests (run_inline)."""
        if not self.run_inline:
            print(f"Belong's {what} gave no verdict and will try again: "
                  f"{type(e).__name__ if e is not None else 'an answer out of shape'}", file=sys.stderr, flush=True)

    def _said_setup(self, codes) -> None:
        """A badge setup refused, failed, or kept with parts taken out, said on the server's error output so a setup that
        keeps failing can be diagnosed: fixed reason codes alone (warden.setup_problem_codes), never the setup's words,
        the badge or anything sent. Not in tests (run_inline)."""
        if not self.run_inline:
            print("Belong's badge setup: " + " ".join(codes), file=sys.stderr, flush=True)

    def _public_decided(self, ref: str, state: str) -> None:
        """Call with the lock held: the receipts of a decision, a fixed number whatever how many asked: public_badge
        _reviewed (its outcome and who), and public_badge_made with its number when made, which stands for every
        application it started. Never a receipt per application started (a burst of them would count the askers on the
        public log); nothing about who asked. How many it wrote is kept for the audit (A30). Then each asker's own agent
        says it in their main chat (_badge_progress_of)."""
        before = len(self.warden.receipts)
        self._public_decided_receipts(ref, state)
        self.public_decided_receipts.append({"state": state, "receipts": len(self.warden.receipts) - before})
        del self.public_decided_receipts[:-500]
        self._badge_progress_of()  # its askers' own lines, whoever decided (Belong's review or its staff)

    def _public_decided_receipts(self, ref: str, state: str) -> None:
        row = self.badges.public_row(ref) or {}
        self.warden.record_public_badge("public_badge_reviewed", ref, {"outcome": row.get("why") or state,
                                                                        "by": row.get("reviewed_by")})
        if state == "made":
            self.warden.record_public_badge("public_badge_made", ref, {"number": row.get("number")})

    def _reviews_soon(self) -> None:
        """Call with the lock held: Belong's review of public badges waiting for it, on a thread of its own (one at a
        time), and the made badges going back to it (public_rereviews), when there is a reviewer and anything waits.
        Not with run_inline: tests and the probe call public_reviews and public_rereviews themselves, off the lock."""
        if self.run_inline or self.badge_reviewer is None:
            return
        if self._review_thread is not None and self._review_thread.is_alive():
            return
        now = self._real_now()
        if not (self.badges.public_pending(now, 1) or (self.badges._store is not None and self.badges
                                                       .public_rereviews_pending(now, badge_review.RULES_VERSION, 1))):
            return

        def run():
            try:
                self.public_reviews()
                self.public_rereviews()
            except Exception:
                pass
            self._persist_after_thread()
        self._review_thread = threading.Thread(target=run, daemon=True)
        self._review_thread.start()

    def public_badge_admin(self, body: dict) -> dict:
        """Call with the lock held: Belong staff's actions on public badges (the admin panel). {"public": "approve",
        "ref", "proof": [kinds], "together": bool (optional: whether every kind is needed together), "lapses": bool,
        "severity": one of badges.SEVERITIES} and {"public": "refuse", "ref", "reason": code} go through the same
        public_decide as the review agent (an approval meets the fixed rule again); {"public": "remove", "ref", "confirm": true} takes a made badge away; {"public": "clear", "ref"}
        deletes a refused or removed one so its name can be asked for again. Each writes an admin_public_badge
        receipt."""
        action, ref = body.get("public"), body.get("ref")
        if self.badges.public_row(ref) is None:
            raise DemoError("No such public badge.")
        now = self._real_now()
        if action == "approve":
            kinds, allowed = body.get("proof"), badge_review.allowed_kinds(self.verify_on)
            if not isinstance(kinds, list) or not kinds or not all(isinstance(k, str) and k in allowed for k in kinds) \
                    or len(set(kinds)) != len(kinds):
                raise DemoError("Pick the proof that shows it, from the kinds offered.")
            if not isinstance(body.get("lapses"), bool):
                raise DemoError("Say whether it lapses.")
            if body.get("severity") not in badges_module.SEVERITIES:
                raise DemoError("Say how serious it is.")
            together = body.get("together", False)
            if not isinstance(together, bool):
                raise DemoError("Say whether every kind is needed together.")
            state = self.badges.public_decide(ref, ("approve", tuple(k for k in allowed if k in kinds),
                                                    body["lapses"], body["severity"], together), "staff", now,
                                              badge_review.RULES_VERSION)
        elif action == "refuse":
            if body.get("reason") not in badge_review.REVIEW_CODES:
                raise DemoError("Pick a reason.")
            state = self.badges.public_decide(ref, ("refuse", body["reason"]), "staff", now)
        elif action == "remove":
            if body.get("confirm") is not True:
                raise DemoError("Confirm first: the badge is taken away for everyone.")
            state = "removed" if self.badges.public_remove(ref, now) else None
        elif action == "clear":
            state = "cleared" if self.badges.public_clear(ref) else None
        else:
            raise DemoError("No such action.")
        if state is None:
            raise DemoError("That public badge can't be changed that way now.")
        self.warden.record_public_badge("admin_public_badge", ref, {"action": action})
        if action in ("approve", "refuse"):
            self._public_decided(ref, state)
        else:
            self._badge_progress_of()  # a removed badge closes its applications: each applicant's own line
        return {"done": state}

    def _main_check(self, slot: str, generation: int) -> _Slot:
        """Call with the lock held: the person, unless the demo was reset since the turn began."""
        if generation != self.generation:
            raise DemoError("The demo was reset.")
        return self._signed_up(slot)

    @staticmethod
    def _main_listing(st: _Slot, listing_id) -> _Listing:
        found = next((l for l in st.listings if isinstance(listing_id, str) and l.id == listing_id), None)
        if found is None:
            raise DemoError("That isn't one of your listings.")
        return found

    @staticmethod
    def _main_text(args, key: str, missing: str) -> str:
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            raise DemoError(missing)
        return value.strip()[:2000]

    def _main_said(self, slot: str, generation: int, listing_id: str) -> tuple:
        """After a listing's agent replied: (the listing's title, everything its agent said to the turn the Concierge
        passed on, in order, as the person may read it). One turn can be several lines (what it understood, then each
        thing it still needs to ask), and each one is passed on, not only the last."""
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, listing_id)
            start = max((n for n, m in enumerate(mine.chat) if m.get("from") == "main"), default=-1) + 1
            lines = [m["text"] for m in mine.chat[start:] if m.get("from") == "agent"]
            self._asks_seen[mine.id] = agent.asks_first(mine.draft)
            if not lines:  # nothing new since: its last reply, as before
                lines = [next((m["text"] for m in reversed(mine.chat) if m.get("from") == "agent"), "")]
            return self._listing_state(mine)["title"], " ".join(" ".join(str(t).split()) for t in lines if t)

    def _main_held(self, st: _Slot, reply, listed) -> str:
        """The main chat's reply after a turn that went to listings (listed: their ids), held to what their saves really
        did, as each listing's own reply is (_held_to_save): a sentence naming what the person told a listing's agent
        about themselves that isn't on that listing's profile is taken out, unless it is a question or the app's own
        fixed words, and the fixed words say what happened instead (agent.off_profile_line, and _suggested_line for
        what is still suggested for Your info). So a relay can't turn a suggestion into an add. What the listing's own
        reply this turn said was off its profile is said here too, whether the relay named it or not (a relay that
        says "added that" without naming it is still followed by what happened), never twice."""
        named, held = [], []
        for mine in (m for m in st.listings if m.id in set(listed)):
            off = self._off_listing(mine)
            reply, claimed = agent.without_claims(reply, self._unproven(mine))
            line = self._on_line(mine, claimed)
            held += [line] if line and line not in reply and line not in held else []
            more = [v for v in claimed if v in off]
            start = max((n for n, m in enumerate(mine.chat) if m.get("from") == "main"), default=-1) + 1
            more += agent.said_off("\n".join(str(m.get("text") or "") for m in mine.chat[start:]
                                             if m.get("from") == "agent"), off)
            named += [v for n, v in enumerate(more) if v not in named and v not in more[:n]]
        reply = " ".join(w for w in (reply, *held) if w)
        if not named:
            return reply
        wanted = {canonical(v) for v in named}
        made = [x for x in self._info_pending(st) if canonical(x["value"]) in wanted]
        named = [v for v in named if v not in agent.said_off(reply, named)]
        return " ".join(w for w in (reply, agent.off_profile_line(named), self._suggested_line(made)) if w)

    def _main_for_model(self, slot: str, generation: int, listing_id: str, said: str) -> str:
        """What a model's tool call is told back about a listing: whether it is live, and to say its agent's reply as
        its own words. An instruction for the model only: the rule-based agent's reply never carries it."""
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, listing_id)
            live = "live" if mine.id in self.board else "a draft, not live yet (it goes live when they start matching)"
            off = self._off_listing(mine)
        # What they told its agent about themselves and isn't on its profile, said plainly (agent_llm.about_me_line).
        return f"It is {live}.{about_me_line(off)} Say next, as your own words: {said}"

    def _main_create(self, slot: str, generation: int, request: str, typed: str) -> tuple:
        """A new listing (new_listing), and the request sent to that listing's own agent (agent_message, which takes
        the lock itself and refuses it if the demo was reset since the turn began), with what the person typed:
        (its id, its title, its agent's reply)."""
        with self.lock:
            self._main_check(slot, generation)
            lid = self.new_listing(slot)
        self.agent_message(slot, request, lid, typed=typed, generation=generation)
        self._mark_via_main(slot, generation, lid)
        title, said = self._main_said(slot, generation, lid)
        return lid, title, said

    def _answers_draft(self, slot: str, generation: int, listing_id, text: str) -> bool:
        """Whether a message typed with nothing open adds to the draft the chat is about (listing_id: main_message's
        subject), for the rule-based agent: one not live yet, and not a message that asks for something itself
        (agent.asks_for_something), which starts its own listing, unless that draft holds only a word or two that
        ask for nothing yet ("Hi"): then this is its request."""
        if listing_id is None:
            return False
        with self.lock:
            st = self._main_check(slot, generation)
            mine = next((l for l in st.listings if l.id == listing_id), None)
            if mine is None or mine.id in self.board:
                return False
            words = agent.words_in_use(self.details_in_use())
            # (more than two words say what a draft is for even where they ask for nothing: "a partner for chess")
            asked = any(agent.asks_for_something(said, words) or len(said.split()) > 2 for said in self._said(mine))
            return not asked or not agent.asks_for_something(text, words)

    def _main_bare(self, slot: str):
        """What this turn's own typed message only asks to be made, saying nothing of what for (main_agent.bare_turn,
        read when the turn began): "badge", "listing" or None."""
        return getattr(self.slots.get(slot), "main_bare", None)

    @staticmethod
    def _main_ask_what(kind: str, done: list, refused: list) -> str:
        """What create_listing and apply_for_badge do on a turn whose own typed message only asks for one to be made,
        saying nothing of what it is for (main_agent.bare_turn, `kind`): nothing. The reply is one fixed question about what they
        asked for (main_agent.WHAT_FOR, said once however often the model tries), main_agent.ASKED keeps the model's
        own words off, so it can't claim something made or guessed from their info or listings, and the model is told
        to ask (main_agent.ASK_WHAT). Their next message that says what for goes on as usual."""
        question = main_agent.WHAT_FOR[kind]
        if question not in done:
            done.append(question)
        refused.append(main_agent.ASKED)  # each time: the call did nothing it asked
        return main_agent.ASK_WHAT

    def _main_create_listing(self, slot, generation, args, done, refused, opened, typed) -> str:
        if self._main_bare(slot):
            return self._main_ask_what(self._main_bare(slot), done, refused)
        request = self._main_text(args, "request", "Say what the listing is for.")
        lid, title, said = self._main_create(slot, generation, request, typed)
        opened.append(lid)
        done.append(f"I started a draft listing{': ' + title if title else ''}.")
        return f"Started listing {lid} ({title or 'untitled'}). {self._main_for_model(slot, generation, lid, said)}"

    def _main_message_listing(self, slot, generation, args, done, refused, opened, typed) -> str:
        text = self._main_text(args, "text", "Say what to pass on.")
        with self.lock:
            lid = self._main_listing(self._main_check(slot, generation), args.get("listing_id")).id
        self.agent_message(slot, text, lid, typed=typed, generation=generation)
        self._mark_via_main(slot, generation, lid)
        title, said = self._main_said(slot, generation, lid)
        opened.append(lid)
        done.append(f"I took that into {title or 'your listing'}.")
        return self._main_for_model(slot, generation, lid, said)

    def _main_set_listing_active(self, slot, generation, args, done, refused, opened, typed) -> str:
        if not isinstance(args.get("active"), bool):
            raise DemoError("Say whether to pause or resume it.")
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            self.set_active(slot, mine.id, args["active"])
            title = self._listing_state(mine)["title"]
        done.append(f"I {'resumed' if args['active'] else 'paused'} {title or 'that listing'}.")
        return "Resumed." if args["active"] else "Paused."

    def _main_more_matches(self, slot, generation, args, done, refused, opened, typed) -> str:
        """More matches for one of their live listings, as they asked their agent: the very method its "More matches"
        calls (more_matches), so the Warden's check applies unchanged."""
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            self.more_matches(slot, mine.id)
            title = self._listing_state(mine)["title"]
        done.append(f"I asked for more matches for {title or 'that listing'}.")
        return f"Asked: up to {APPROACH_LIMIT} more over the next 24 hours, best fit first."

    def _main_delete_listing(self, slot, generation, args, done, refused, opened, typed) -> str:
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            title = self._listing_state(mine)["title"]
            self.delete_listing(slot, mine.id)
        done.append(f"I deleted {title or 'that listing'}.")
        return "Deleted."

    def _main_update_info(self, slot, generation, args, done, refused, opened, typed) -> str:
        """Your info's own rules: each item read strictly (your_info.items_from_model), each removal against their info
        as it is (your_info.removals_from_model), kept as their info chat keeps it (_apply_info). Each item and each
        removal asked for is then checked against their info as it now is: one that is already there, matches nothing
        or wasn't kept is said as not done. Values new to an item are merged into it, every one (no limit on how many
        values an item holds); each value not kept (a new item past INFO_ITEMS_MAX, or one taken out in the same call)
        is named, with why, to the model and in the reply, and "already has it" is said only when every value asked for
        was already there."""
        asked = [r for r in (args.get("remove") if isinstance(args.get("remove"), list) else [])
                 if isinstance(r, dict) and isinstance(r.get("name"), str)]
        if not (args.get("items") if isinstance(args.get("items"), list) else []) and not asked:
            raise DemoError("Say what to add or take out.")
        with self.lock:
            st = self._main_check(slot, generation)
            rows, no = your_info.items_from_model(args, st.info)
            info_was = [{**i, "values": list(i["values"])} for i in st.info]  # as it was, not as absorb changes it
            had = {(i["key"], canonical(v)) for i in info_was for v in i["values"]}
            removals, unmatched = [], []
            for r in asked:  # one at a time, so a removal that matches nothing is known
                found = your_info.removals_from_model({"remove": [r]}, info_was)
                if found:
                    removals += found
                else:
                    unmatched.append(r["name"])
            added, gone = self._apply_info(st, rows, removals)
            has = {(i["key"], canonical(v)) for i in st.info for v in i["values"]}
        if added:
            done.append("I added to your info: " + ", ".join(added) + ".")
        if gone:
            done.append("I took out of your info: " + ", ".join(gone) + ".")
        refused += [(f"add {name!r} to your info", f"{problems[0]}.") for name, problems in no]
        lost = []
        for r in rows:
            values = your_info._values(r["value"])
            label = agent.label_for(r["key"])
            if all((r["key"], canonical(v)) in had for v in values):
                refused.append((f"add {label!r} to your info", "Your info already has it."))
                continue
            left = [v for v in values if (r["key"], canonical(v)) not in has]
            if left:  # what wasn't kept, each value by name, with why: taken out in this same call, or a new item
                # past the most items absorb keeps (an item holds every value given: no limit on values)
                why = ("It was taken out in the same change." if r["key"] in {k for k, _ in removals}
                       else f"Your info holds at most {INFO_ITEMS_MAX} items.")
                refused.append((f"add {', '.join(map(repr, left))} to {label!r} in your info", why))
                lost.append(f"{label} ({', '.join(left)}): {why[:-1]}")
        refused += [(f"take {name!r} out of your info", "Your info doesn't have it.") for name in unmatched]
        for key, value in removals:
            if any(k == key and (value is None or v == canonical(value)) for k, v in has):
                refused.append((f"take {value or agent.label_for(key)!r} out of your info", "It couldn't be taken out."))
        rows = [{**r, "value": [v for v in your_info._values(r["value"]) if (r["key"], canonical(v)) in has]}
                for r in rows]  # what the model is told was kept is only what their info now holds
        return your_info.save_result([r for r in rows if r["value"]], no, info_was) + (
            f" Not kept after all: {'; '.join(lost)}." if lost else "") + (f" Taken out: {len(gone)}." if gone else "") + (
            f" Not in their info, so not taken out: {', '.join(map(repr, unmatched))}." if unmatched else "")

    def _main_set_settings(self, slot, generation, args, done, refused, opened, typed) -> str:
        names = {"always_close": "always include close matches", "opportunities": "opportunities",
                 "suggestions": "suggestions"}
        if any(args.get(k) is not None and not isinstance(args.get(k), bool) for k in names):
            raise DemoError("Each setting is on, off, or kept as it is.")
        asked = {k: args[k] for k in names if isinstance(args.get(k), bool)}
        if not asked:
            raise DemoError("Say which setting to change.")
        with self.lock:
            st = self._main_check(slot, generation)
            if any(k in asked for k in SETTINGS):
                self.set_settings(slot, {**st.settings, **{k: v for k, v in asked.items() if k in SETTINGS}})
            tab = {k: asked[k] for k in TAB_SETTINGS if k in asked}
            if tab:
                self.set_tab(slot, tab)
        done.append("I turned " + ", ".join(f"{names[k]} {'on' if v else 'off'}" for k, v in asked.items()) + ".")
        return "Changed."

    # What a tool that would reach another person tells the model (main_agent.REACHES_OTHERS): the card is on screen and
    # nothing went to anyone.
    _FOR_TAP = (" Nothing was sent to anyone: only their own tap on it does that. Tell them briefly it's there for "
                "their tap; never say it was done.")

    def _main_answer_match(self, slot, generation, args, done, refused, opened, typed) -> str:
        """A match waiting on this person's answer on their own phone, put in the chat with its own Say yes and Not now
        buttons (main_agent.REACHES_OTHERS): it answers nothing. Only their own tap (decide) does, so nothing the model
        is told or tricked into reaches the other person."""
        if not isinstance(args.get("yes"), bool):
            raise DemoError("Say yes or no.")
        with self.lock:
            self._main_check(slot, generation)
            phone = self.phone_state(slot)
            waiting = {i["intro_id"]: (l, i) for l, i in main_agent.pending_matches(phone)}
            found = waiting.get(args.get("intro_id")) if isinstance(args.get("intro_id"), str) else None
            if found is None:
                raise DemoError("That isn't a match waiting on your answer.")
            mine, intro = found
            if mine.get("listed") and not mine.get("active"):
                raise DemoError("That listing is paused: resume it to answer its matches.")
        who = intro["view"]["fields"].get("first_name") or "them"
        opened.append({"kind": "match", "id": intro["intro_id"]})
        refused.append(main_agent.HELD)
        done.append(f"Here's {who}: tap {'Say yes' if args['yes'] else 'Not now'} to answer.")
        return f"{who}'s match card, with its Say yes and Not now buttons, is on screen under your reply." + self._FOR_TAP

    def _main_take_opportunity(self, slot, generation, args, done, refused, opened, typed) -> str:
        """An opportunity card on this person's own phone, put in the chat with its choices and its Interested button
        (main_agent.REACHES_OTHERS): it takes nothing. Only their own tap (take_opportunity) makes the direct match."""
        answers = args.get("answers") if args.get("answers") is not None else []
        if not isinstance(answers, list) or not all(isinstance(a, dict) and isinstance(a.get("name"), str)
                                                    and isinstance(a.get("value"), str) for a in answers):
            raise DemoError("Pick one of the choices.")
        with self.lock:
            self._main_check(slot, generation)
            cards = {c["id"]: c for c in self.phone_state(slot)["opportunities"]}
            card = cards.get(args.get("card_id")) if isinstance(args.get("card_id"), str) else None
            if card is None:
                raise DemoError("That opportunity isn't open any more.")
        who = card["view"]["fields"].get("first_name") or "them"
        opened.append({"kind": "opportunity", "id": card["id"]})
        refused.append(main_agent.HELD)
        done.append(f"Here's {who}'s opportunity: tap Interested to send your yes.")
        return f"{who}'s opportunity card, with its choices and its Interested button, is on screen under your reply." + \
            self._FOR_TAP

    def _main_start_matching(self, slot, generation, args, done, refused, opened, typed) -> str:
        """One of their listings put in the chat with its own Start matching (or Save changes) button
        (main_agent.REACHES_OTHERS): it submits nothing. Only their own tap (submit) puts it on the board, through the
        Warden's entry check. Called only when they say to start (or to go ahead, with nothing to add): when its agent's
        questions are all that holds it, that is their own way past them, so they come off first through the very
        method their tap on skip calls (skip_questions), and the button is put on screen in the same step. Never questions
        its agent asked this same turn (a message passed on to it: in opened), which they haven't seen yet, nor any but
        those last put before them (_asks_seen)."""
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            state = self._listing_state(mine)
            if not state["listed"] and mine.id not in opened and \
                    agent.save_needs(state["needs"], False) == [NEED_ANSWERS]:
                # Only the questions last put before them (_asks_seen), as a tap skips only those its phone showed:
                # questions asked since, which they may not have read, stay.
                with contextlib.suppress(DemoError):
                    self.skip_questions(slot, mine.id, seen=list(self._asks_seen.get(mine.id) or []))
                state = self._listing_state(mine)
        title = state["title"] or "your draft"
        if state["listed"] and not state["unsaved"]:
            raise DemoError(f"{title} is already matching.")
        # The phone's own rule for its button (agent.save_needs): a draft needs all of it, a live listing's Save changes
        # only someone to meet on dating.
        held = agent.save_needs(state["needs"], state["listed"])
        if held or not (state["ready"] or state["listed"]):
            raise DemoError(f"It still needs {agent.needs_for_you(held)}." if held else "It isn't ready yet.")
        button = "Save changes" if state["listed"] else "Start matching"
        opened.append({"kind": "listing", "id": mine.id})
        done.append(f"Here's {title}: tap {button} when you're ready.")
        refused.append(main_agent.HELD)
        return f"The listing {title}, with its {button} button, is on screen under your reply." + self._FOR_TAP

    def _main_show_cards(self, slot, generation, args, done, refused, opened, typed) -> str:
        """A card in the chat under the reply, from the person's own phone as it is now (main_agent.show_card): a fixed
        kind and, for a listing's own, one of their listing ids. The model is told what was put on screen."""
        with self.lock:
            self._main_check(slot, generation)
            phone = self.phone_state(slot)
        if main_agent.covered(args.get("kind"), opened):  # one card per reply about the same thing
            return main_agent.COVERED
        try:
            card, said, told = main_agent.show_card(phone, args.get("kind"), args.get("listing_id") or None)
        except ValueError as e:
            raise DemoError(str(e))
        if card is not None and card in opened:  # that very card is already under this reply
            return main_agent.COVERED
        if card is not None:
            opened.append(card)
        done.append(said)
        return told

    def _main_set_visibility(self, slot, generation, args, done, refused, opened, typed) -> str:
        """Details of their listing shown or hidden by key, through the same path as their own AI's
        (ai_request_shown, the editor's set_visibility): hiding, and showing a detail that isn't sensitive, apply at
        once, each made shown leaving a receipt, a line in the listing's chat and its value watched in what their AI
        sends (Warden.exit_ai_text); a sensitive detail is never shown by it, only asked for, and its Show it is put on
        screen for their own tap (confirm_shown)."""
        details = args.get("details")
        if not isinstance(details, list) or not details or not all(
                isinstance(d, dict) and isinstance(d.get("key"), str) and isinstance(d.get("shown"), bool)
                for d in details):
            raise DemoError("Say which details to show or hide.")
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            fields = {f["key"]: f for f in (mine.draft or {}).get("fields", [])}
            asked = {d["key"]: SHOWN if d["shown"] else HIDDEN for d in details if d["key"] in fields}
            unknown = [d["key"] for d in details if d["key"] not in fields]
            if not asked:
                raise DemoError("That listing has no such detail.")
            waiting = self.ai_request_shown(slot, mine.id, asked, "Your agent")
            after = {f["key"]: f.get("visibility") for f in (mine.draft or {}).get("fields", [])}
            label = lambda k: (fields[k].get("label") or agent.label_for(k)) if k in fields else k
            unsaved = mine.id in self.board and self._unsaved(mine)
            title = self._listing_state(mine)["title"] or "your draft"
            cards = st.main_cards
        made = [k for k, v in asked.items() if after.get(k) == v and k not in waiting]
        stuck = [k for k in asked if k not in made and k not in waiting]
        told = []
        for vis in (SHOWN, HIDDEN):
            keys = [k for k in made if asked[k] == vis]
            if keys:
                said = f"{', '.join(label(k) for k in keys)} {'is' if len(keys) == 1 else 'are'} now {vis}"
                # A live listing with changes not saved yet: the change is on its draft, and the live listing shows
                # what it did until they tap Save changes, said in the same sentence.
                done.append(f"In {'your draft' if title == 'your draft' else 'your draft of ' + title}, {said}; "
                            "matching sees it once you tap Save changes." if unsaved else f"In {title}, {said}.")
                told.append(f"Now {vis}: {', '.join(keys)}.")
        if waiting:
            opened.append({"kind": "listing", "id": mine.id})
            done.append(f"Showing {', '.join(label(k) for k in waiting)} waits for your tap on Show it.")
            refused.append(main_agent.HELD)
            told.append(f"Sensitive, so not shown: {', '.join(waiting)}. " + (
                "Its Show it button is on screen under your reply for their own tap." if cards else
                "Its Show it waits on that listing for their own tap."))
        if unsaved and made:
            opened.append({"kind": "listing", "id": mine.id})
            told.append("The listing is live: matching sees this once they tap Save changes" +
                        (", on screen under your reply." if cards else ", on that listing."))
        refused += [(f"change {label(k)!r} that way", "That detail stays as it is.") for k in stuck]
        refused += [(f"change {k!r}", "That listing has no such detail.") for k in unknown]
        return " ".join(told) or "Nothing changed."

    def _main_set_listing_options(self, slot, generation, args, done, refused, opened, typed) -> str:
        """A listing's close matches, with its questions (the app's one switch), through set_prefs as the gear's own
        switch, re-checked by the Warden on a live listing."""
        if not isinstance(args.get("close_matches"), bool):
            raise DemoError("Say on or off.")
        on = args["close_matches"]
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            self.set_prefs(slot, mine.id, {"notify_close": on, "notify_questions": on})
            title = self._listing_state(mine)["title"] or "your draft"
        done.append(f"I turned close matches {'on' if on else 'off'} for {title}.")
        return f"Close matches {'on' if on else 'off'}."

    def _main_answer_question(self, slot, generation, args, done, refused, opened, typed) -> str:
        """One of Belong's questions on their listing, answered as its own card answers it (answer_followup): yes or
        no, or an age range. A question about also offering something reaches another person either way (a yes changes
        what the listing offers; a no lets the other person be asked): it is only put on screen for their own tap
        (main_agent.REACHES_OTHERS)."""
        with self.lock:
            st = self._main_check(slot, generation)
            mine = self._main_listing(st, args.get("listing_id"))
            q = next((q for q in mine.followups if q["question_id"] == args.get("question_id")), None)
            if q is None:
                raise DemoError("That isn't one of Belong's questions for that listing.")
            if q["question_id"] == "also_offer":
                if not st.main_cards:
                    raise DemoError(main_agent.NO_CARDS_HERE)
                opened.append({"kind": "questions", "id": mine.id})
                refused.append(main_agent.HELD)
                done.append("Here's Belong's question: tap Yes or No to answer it.")
                return "Belong's question, with its Yes and No buttons, is on screen under your reply." + self._FOR_TAP
            if self._answer_type(q["question_id"])["type"] == "age_range":
                lo, hi = args.get("min_age"), args.get("max_age")
                if not (isinstance(lo, int) and isinstance(hi, int)) or isinstance(lo, bool) or isinstance(hi, bool):
                    raise DemoError("Say the age range.")
                self.answer_followup(slot, q["question_id"], {"min": lo, "max": hi}, mine.id)
                said = f"ages {lo} to {hi}" if hi < 99 else f"ages {lo} or older"
            else:
                if not isinstance(args.get("yes"), bool):
                    raise DemoError("Say yes or no.")
                self.answer_followup(slot, q["question_id"], {"yes": args["yes"]}, mine.id)
                said = "yes" if args["yes"] else "no"
        done.append(f"I answered Belong's question: {said}.")
        return f"Answered: {said}."

    def _main_dismiss_opportunity(self, slot, generation, args, done, refused, opened, typed) -> str:
        with self.lock:
            self._main_check(slot, generation)
            cards = {c["id"]: c for c in self.phone_state(slot)["opportunities"]}
            card = cards.get(args.get("card_id")) if isinstance(args.get("card_id"), str) else None
            if card is None:
                raise DemoError("That opportunity isn't open any more.")
            self.dismiss_opportunity(slot, card["id"])
        done.append(f"I let {card['view']['fields'].get('first_name') or 'that'}'s opportunity go.")
        return "Dismissed."

    def _main_set_info_visibility(self, slot, generation, args, done, refused, opened, typed) -> str:
        if not isinstance(args.get("shown"), bool) or not isinstance(args.get("key"), str):
            raise DemoError("Say which item, and shown or hidden.")
        with self.lock:
            self._main_check(slot, generation)
            self.set_info_visibility(slot, args["key"], SHOWN if args["shown"] else HIDDEN)
        done.append(f"{agent.label_for(args['key'])} in your info is now {'shown' if args['shown'] else 'hidden'}.")
        return "Changed."

    def _main_info_suggestion(self, slot, generation, args, accept: bool, done) -> str:
        """Add or dismiss one suggestion for their info, as they asked their agent: the very methods its buttons call
        (accept_info_suggestion, dismiss_info_suggestion), for a suggestion their own phone shows."""
        if not isinstance(args.get("value"), str):
            raise DemoError("Say which suggestion.")
        with self.lock:
            st = self._main_check(slot, generation)
            found = next((x for x in self._info_pending(st) if canonical(x["value"]) == canonical(args["value"])), None)
            if found is None:
                raise DemoError("That suggestion isn't there any more.")
            (self.accept_info_suggestion if accept else self.dismiss_info_suggestion)(slot, found["key"], found["value"])
        done.append(f"I added {found['value']} to your info." if accept else f"I dismissed the suggestion {found['value']}.")
        return "Added." if accept else "Dismissed."

    def _main_accept_info_suggestion(self, slot, generation, args, done, refused, opened, typed) -> str:
        return self._main_info_suggestion(slot, generation, args, True, done)

    def _main_dismiss_info_suggestion(self, slot, generation, args, done, refused, opened, typed) -> str:
        return self._main_info_suggestion(slot, generation, args, False, done)

    def _main_edit_info(self, slot, generation, args, done, refused, opened, typed) -> str:
        values = args.get("values")
        if not isinstance(args.get("shown"), bool) or not isinstance(args.get("key"), str) or not isinstance(values, list):
            raise DemoError("Say which item, which side and its values.")
        with self.lock:
            self._main_check(slot, generation)
            self.edit_info(slot, args["key"], SHOWN if args["shown"] else HIDDEN, values)
        done.append(f"I changed {agent.label_for(args['key'])} in your info.")
        return "Changed."

    def _main_answer_opportunity_question(self, slot, generation, args, done, refused, opened, typed) -> str:
        if not isinstance(args.get("yes"), bool):
            raise DemoError("Say yes or no.")
        with self.lock:
            self._main_check(slot, generation)
            said = self._answer_ask(slot, args["yes"])
        done.append(said)
        return said

    def _main_set_opportunity_scope(self, slot, generation, args, done, refused, opened, typed) -> str:
        """The person's own scope, read strictly (preferences.scope_from_model): each filter one of the fixed kinds,
        each reading only what the other listing shows. What isn't one is refused, and the rest is kept."""
        scope, problems = preferences.scope_from_model(args)
        with self.lock:
            st = self._main_check(slot, generation)
            changed = scope != st.scope
            st.scope, st.scope_rev = scope, st.scope_rev + changed
            self._event("in", f"{st.name} changed which opportunities they get",
                        "Their own filters, kept on their account; each reads only what other listings show.",
                        slots=[slot])
        words = preferences.scope_words(scope)
        done.append(f"Opportunities now: {words}" if words else "Opportunities now: no filters, everything that fits.")
        refused += [("filter by all of that", f"{p[:1].upper()}{p[1:]}.") for p in problems]
        return (f"Scope kept: {words or 'no filters'}" + (f" Refused: {'; '.join(problems)}." if problems else ""))

    def _main_set_view(self, slot, generation, args, done, refused, opened, typed) -> str:
        with self.lock:
            st = self._main_check(slot, generation)
            view, problems = preferences.view_from_model(args, st.view)
            st.view = view
        words = preferences.view_words(view)
        done.append(f"Your layout: {words}")
        refused += [("change your layout that way", f"{p[:1].upper()}{p[1:]}.") for p in problems]
        return f"Layout: {words}" + (f" Refused: {'; '.join(problems)}." if problems else "")

    # -- the main agent's one question before opportunities are on (SPEC §6.2) ---------------------------------

    def _opportunity_ask(self, st: _Slot) -> None:
        """Before opportunities are on, the main agent asks once per category whether they'd like them: when a card
        would pass now for a listing that fits a value of their own shown info (your_info.opportunity_possible, which
        shows nothing and counts nothing against the daily cap or any listing's limit) and their scope keeps it. The
        question is let out only by the Warden's check (exit_opportunity_ask: their own word and place, "many" only
        when its Demand backs it), each one kept for the leak audit (A11), and said in fixed words
        (main_agent.ask_text). One at a time, at most one a day (the Warden's ask_daily_cap), never while they're
        replying or still answering the greeting, and never again once they turned opportunities off themselves.
        The place it names is one of theirs that every listing behind it is near (your_info.near_place; the Warden's
        ask_near)."""
        if (st.person is None or st.tab["opportunities"] or st.opps_turned_off or st.asking is not None
                or st.main_busy or st.greeted):
            return
        places = your_info.places(st.info)
        taken = self._taken(st)
        offering = tuple(self._offering_texts(st))
        key = (self.generation, self.board.changes, self.changes, st.info_rev, tuple(sorted(taken)), offering, st.scope_rev,
               len(st.asked), self.clock.now()[:10], self.matching_busy())
        if st.ask_key == key:
            return
        st.ask_key = key
        if not places or not your_info.has_live_listing(self.board, st.person_id):
            return
        skip = taken | {l.id for l in st.listings}
        start = len(self.warden.receipts)
        found = your_info.opportunity_ask(self.warden, self.board, st.person, st.name, st.info, offering, skip, K_CROWD,
                                          st.asked, lambda shown: preferences.keeps(st.scope, shown, places),
                                          st.settings["always_verified"] and self.verify_on, self._matcher_now(),
                                          self._looks_order(st), self.outputs["drafts"])
        del self.outputs["drafts"][:-your_info.DRAFTS_RECORDED]
        self._receipts_since(start, st.slot)
        if found is None:
            return  # tried again once anything it reads changes, or the next day
        made, record = found
        st.asked.add(canonical(made.category))
        self.outputs["asks"].append(record)
        st.asking = made.category
        st.main_chat.append({"from": "agent", "text": main_agent.ask_text(made.category, made.city, made.many),
                             "ask": True})
        self._event("out", f"{st.name}'s agent asked about opportunities",
                    "One question in their own chat, from a word of their own info and their own place, let out by the "
                    "Warden's check; nothing about anyone in particular, and no card counted.", slots=[st.slot])

    def _asked_answered(self, st: _Slot) -> None:
        st.asking = None
        for m in st.main_chat:
            m.pop("ask", None)  # its buttons go

    def _answer_ask(self, slot: str, yes) -> str:
        """Call with the lock held: their answer to the main agent's question. Yes turns opportunities on (set_tab, as
        Settings does); no keeps that category from being asked about again. What the chat says, in fixed words."""
        st = self._signed_up(slot)
        if st.asking is None:
            raise DemoError("There's no question about opportunities waiting.")
        if not isinstance(yes, bool):
            raise DemoError("Say yes or no.")
        category = st.asking
        self._asked_answered(st)
        if yes:
            self.set_tab(slot, {"opportunities": True})
            return main_agent.ASK_YES
        st.declined.add(canonical(category))
        return main_agent.ask_no(category)

    def answer_ask(self, slot: str, yes) -> None:
        """The person answers the main agent's question with a button on their phone (the model's tool does the same:
        _main_answer_opportunity_question): their answer, and its reply, go in their chat."""
        st = self._signed_up(slot)
        if st.main_busy:
            raise DemoError("Your agent is still replying.")
        said = self._answer_ask(slot, yes)
        st.main_chat += [{"from": "me", "text": "Yes, show me" if yes else "No thanks"}, {"from": "agent", "text": said}]

    def dismiss_suggestion(self, slot: str) -> None:
        """The person dismisses the suggestion on their Belong tab: it isn't suggested again."""
        st = self._signed_up(slot)
        shown = st.suggestion[1]
        if shown is None:
            raise DemoError("There's no suggestion to dismiss.")
        st.dismissed_suggestions.add(your_info.identity(shown))
        st.suggestion = (None, None)

    def start_suggested(self, slot: str) -> str:
        """Start a listing from the suggestion: a new listing whose draft offers what is wanted, in that place (as their
        info shows or hides it), opened on its agent chat like any new listing. Nothing goes live until they start
        matching."""
        st = self._signed_up(slot)
        shown = st.suggestion[1]
        if shown is None:
            raise DemoError("There's no suggestion to start from.")
        lid = self.new_listing(slot)
        mine = st.listing(lid)
        draft = agent.empty_draft(st.name, st.person.age_band)
        have = {f["key"] for f in draft["fields"]}
        draft["fields"] += [copy.deepcopy(r) for r in agent.kind_layout("other")["rows"] if r["key"] not in have]
        for f in draft["fields"]:
            item = your_info.find(st.info, f["key"])
            if f["key"] == "offering":
                f.update({"value": shown["seeking"], "visibility": SHOWN, "enabled": True})
            elif f["key"] in ("city", "country") and item is not None:
                value = next((v for v in item["values"] if canonical(v) == canonical(shown[f["key"]])), None)
                vis = your_info.visibility_of(item, value) if value is not None else HIDDEN
                f.update({"value": value or shown[f["key"]], "visibility": vis, "enabled": True})
                mine.choices[f["key"]] = vis
        draft.update({"kind": "other", "by": "suggestion"})
        mine.draft = draft
        mine.chat = [{"from": "agent", "text": f"You could offer {shown['seeking']}: it's wanted in {shown['city']}. "
                                               "I've started this listing with that. Tell me about what you offer and "
                                               "who you'd like to meet, and I'll put it together. Nothing goes live "
                                               "until you start matching."}]
        st.dismissed_suggestions.add(your_info.identity(shown))
        st.suggestion = (None, None)
        return lid

    def _suggestion(self, st: _Slot):
        """The one suggestion for this person's Belong tab, or None: worked out again only when what it reads has
        changed (the Warden's Demand of the day, their info, their listings, what they dismissed), chosen by the fit
        rule (your_info.suggestion) and let out only by the Warden's check (exit_suggestion), each one let out kept for
        the leak audit (A9)."""
        if not st.tab["suggestions"] or st.person is None:
            return None
        demand = self.warden.demand(self.board)
        offering = self._offering_texts(st)
        key = (self.generation, demand.built_at, st.info_rev, len(st.dismissed_suggestions), tuple(offering))
        if st.suggestion[0] == key:
            return st.suggestion[1]
        chosen = your_info.suggestion(demand.wanted(), st.info, offering, st.dismissed_suggestions)
        out = None
        if chosen is not None:
            start = len(self.warden.receipts)
            made = self.warden.exit_suggestion(st.person_id, chosen, your_info.places(st.info), self.board)
            self._receipts_since(start, st.slot)
            if made is not None:
                out = made.to_dict()
                if out not in self.outputs["suggestions"]:
                    self.outputs["suggestions"].append(out)
        st.suggestion = (key, out)
        return out

    def _offering_texts(self, st: _Slot) -> list:
        """What this person's listings offer, drafted or live."""
        out = [str(f.get("value")) for mine in st.listings for f in (mine.draft or {}).get("fields", [])
               if f.get("key") == "offering" and f.get("value")]
        return out + [str(self.board.listing(m.id).shown().get("offering", "")) for m in st.listings
                      if m.id in self.board]

    def _opportunity_id(self, st: _Slot, about: str) -> str:
        """A card's id on the phone: never the other listing's id."""
        return "op" + hashlib.sha256(f"{self.seed}|{st.person_id}|{about}".encode()).hexdigest()[:12]

    def _taken(self, st: _Slot) -> set:
        """The listings an opportunity can no longer be about for this person: dismissed, already made into a listing
        of theirs, or already introduced to one of their listings."""
        mine = {l.id for l in st.listings}
        introduced = {x for pair in self.introduced_pairs if pair & mine for x in pair}
        return st.dismissed_opportunities | {l.from_opportunity for l in st.listings if l.from_opportunity} | introduced

    def _looks_order(self, st: _Slot):
        """The order opportunities are tried in: the Matchmaker AI's embedding similarity to this person's own live
        listings (your_info.embedding_order), else board order."""
        return your_info.embedding_order(self._matcher_now(), self.board,
                                         [l.id for l in st.listings if l.id in self.board])

    def _opportunity(self, st: _Slot, other: Listing):
        """One card, or None: the listing this person would make from their info for that listing, judged by the
        Matchmaker AI within the structured bounds and let out only by the Warden's checks (your_info.opportunity,
        Warden.exit_opportunity), each one let out kept for the leak audit (A10) with their info as they set it. ({card},
        the candidate, its rows, the other listing's id, the Matchmaker AI's verdict)."""
        start = len(self.warden.receipts)
        found = your_info.opportunity(self.warden, self.board, st.person, st.name, st.info, other,
                                      f"{st.person_id}-opportunity", K_CROWD,
                                      st.settings["always_verified"] and self.verify_on, self._matcher_now(),
                                      self.outputs["drafts"])
        del self.outputs["drafts"][:-your_info.DRAFTS_RECORDED]
        self._receipts_since(start, st.slot)
        if found is None:
            return None
        made, cand, rows, missing, record, verdict = found
        if record not in self.outputs["opportunities"]:
            self.outputs["opportunities"].append(record)
        shown = made.view.get("fields", {}) if isinstance(made.view, dict) else {}
        seeking = shown.get("seeking") if isinstance(shown.get("seeking"), str) else ""
        # The group it shows under: the value of their own shown info it fits (the same rule that found it, its topics
        # included), else what it looks for. Never a hidden value: fitting_value reads shown info only.
        category = your_info.fitting_value(seeking, st.info, your_info.topics_of(shown)) or seeking
        card = {"id": self._opportunity_id(st, other.person_id), "view": made.view,
                "missing": [agent.label_for(f.key) for f in missing], "category": str(category)[:60]}
        return card, cand, rows, other.person_id, verdict

    def _opportunities(self, st: _Slot) -> list:
        """The opportunity cards for this person's Belong tab (only once they turned opportunities on, and only while a
        listing of theirs is live): up to OPPORTUNITIES_MAX real, active listings by other people that aren't dating,
        near them (your_info.looks, in the Matchmaker AI's embedding order), each judged by the Matchmaker AI and passed
        by the bounds and the Warden (_opportunity),
        which also caps how many different listings they see a day. Worked out again only when the board, their info,
        their listings or what they dismissed changed, and a listing already tested from the same info is not tested
        again until it changes (or the day does)."""
        if not st.tab["opportunities"] or st.person is None or not self._board_is_real():
            return []
        taken = self._taken(st)
        offering = tuple(self._offering_texts(st))
        # Whether a run is going too: what was worked out meanwhile (board order, verdicts waiting) is worked out again
        # once it ends.
        key = (self.generation, self.board.changes, self.changes, st.info_rev, tuple(sorted(taken)), offering, st.scope_rev,
               self.clock.now()[:10], self.matching_busy())
        if st.opportunities[0] == key:
            return st.opportunities[1]
        places = your_info.places(st.info)
        cards = []
        if your_info.has_live_listing(self.board, st.person_id):
            tag = (self.generation, st.info_rev, offering, self.clock.now()[:10])
            if st.opportunity_cache[0] != tag:
                st.opportunity_cache = (tag, {})
            tested = st.opportunity_cache[1]
            skip = taken | {l.id for l in st.listings}
            # Their own scope first, strictly, from what each listing shows alone (preferences.keeps), read by looks
            # before its cut: a listing it leaves out is never tested, so it is never shown and never counted.
            for pid in your_info.looks(self.board, st.person_id, st.info, offering, skip, self._looks_order(st),
                                       lambda shown: preferences.keeps(st.scope, shown, places)):
                other = self.board.listing(pid)
                was = tested.get(pid)
                if was is None or was[0] is not other or was[1] is None:
                    tested[pid] = was = (other, self._opportunity(st, other))
                if was[1] is not None:
                    cards.append(was[1])
                if len(cards) >= OPPORTUNITIES_MAX:
                    break
        before = {c[0]["id"] for c in st.opportunities[1]}
        st.opportunities = (key, cards)
        for c in cards:
            st.card_seen.setdefault(c[0]["id"], self.clock.now())
        if {c[0]["id"] for c in cards} != before and cards:
            self._event("out", f"Opportunities for {st.name}",
                        f"{len(cards)} real listing(s) looking for what their info says they could offer, each judged "
                        "by the Matchmaker AI and passed by the Warden's introduction checks. Only shown details, to them "
                        "alone; nobody is told about them.", slots=[st.slot])
        return cards

    def _card(self, st: _Slot, card_id):
        found = next((c for c in st.opportunities[1] if c[0]["id"] == card_id), None)
        if found is None:
            raise DemoError("That opportunity isn't open any more.")
        return found

    def _answer_wishes(self, st: _Slot, other, answers) -> None:
        """What the person picked on a card for what the other listing wishes for and their info lacks: for each such
        wish (your_info.missing_wishes), one of the values that listing itself shows for it, saved to their info as
        theirs (shown, as they chose it on the card), so the match can go out at once. Anything else is refused."""
        if not isinstance(answers, dict):
            raise DemoError("Pick one of the choices.")
        wished = {split_key(f.key)[1]: f for f in your_info.missing_wishes(other, st.info)}
        rows = []
        for name, value in answers.items():
            f = wished.get(name)
            if f is None or not isinstance(value, str) or canonical(value) not in {canonical(x) for x in f.strings()}:
                raise DemoError("Pick one of the choices.")
            rows.append({"key": f"me:{name}", "value": [value], "visibility": SHOWN})  # theirs, in their info
        if your_info.absorb(st.info, rows, st.info_removed, by_person=True):
            st.info_rev += 1

    def dismiss_opportunity(self, slot: str, card_id) -> None:
        """The person dismisses an opportunity: it isn't offered again."""
        st = self._signed_up(slot)
        st.dismissed_opportunities.add(self._card(st, card_id)[3])
        st.opportunities = (None, [c for c in st.opportunities[1] if c[0]["id"] != card_id])

    def take_opportunity(self, slot: str, card_id, answers=None) -> str:
        """"Interested?": a direct match. The listing they'd make from their info for it becomes a listing of theirs
        ("<what they offer>, from an opportunity", with their own shown or hidden choices: nothing hidden made shown),
        goes live through the Warden's entry check like any listing, and is proposed to that one listing through the
        Warden's introduction check like any match (_deliver: the daily limits, the other side's opt-ins), their tap
        counting as their yes; they are connected only once the other person says yes too. When the other listing
        wishes for something their info lacks, nothing goes out: the listing stays a draft and their agent asks for it
        first. The card is checked again first: one that no longer passes isn't taken."""
        st = self._signed_up(slot)
        about = self._card(st, card_id)[3]
        if about not in self.board:
            raise DemoError("That opportunity isn't open any more.")
        if self.matching_busy():  # the Matchmaker AI's verdict can't be read while a run is going (_matcher_now)
            raise DemoError("Belong is matching right now. Try again in a moment.")
        kept = copy.deepcopy((st.info, st.info_removed, st.info_rev))
        if answers:
            self._answer_wishes(st, self.board.listing(about), answers)
        found = self._opportunity(st, self.board.listing(about))
        if found is None:
            st.opportunities = (None, [])
            st.info, st.info_removed, st.info_rev = kept  # not taken: what they picked on it isn't kept either
            raise DemoError("That opportunity isn't open any more.")
        card, cand, rows, _, verdict = found
        lid = self.new_listing(slot)
        mine = st.listing(lid)
        mine.from_opportunity = about
        mine.draft = your_info.draft_of(cand, rows, st.name, st.person.age_band)
        mine.choices.update({r["key"]: r["visibility"] for r in rows if r["key"] not in ("first_name", "age_band")})
        offering = cand.get("offering").value
        st.opportunities = (None, [])
        if card["missing"]:
            mine.chat = [{"from": "agent", "text": f"This listing is for an opportunity: offering {offering}. Before it "
                                                   f"can match, they'd like to know your {_join([m.lower() for m in card['missing']])}. "
                                                   "Tell me and I'll add it, then you can start matching."}]
            self._event("in", f"{st.name} took an opportunity",
                        "A draft listing from their own info; their agent asks what the other listing wishes for first.",
                        slots=[slot])
            return lid
        keep = ("about", "name", "compare", "steps", "required")
        d = mine.draft
        self.submit(slot, {"intent_text": d["intent_text"], "exactness": d["exactness"], "fields": [
            {"key": f["key"], "value": f["value"], "visibility": f["visibility"], "confirmed": bool(f.get("confirmed")),
             **({k: f[k] for k in keep if k in f} if ":" in f["key"] else {})}
            for f in d["fields"] if f.get("enabled", True) and f.get("value") not in (None, "", [])]}, lid)
        intro = None
        if lid in self.board:
            p = self.matcher.proposal_for(self.board, st.person, self.board.listing(lid), about, verdict) \
                if verdict is not None else None
            intro = self._deliver(p, self.board.changes) if p is not None else None
        if intro is not None:
            self.decide(slot, intro.intro_id, True)
            mine.chat = [{"from": "agent", "text": f"Done: I've sent your yes. This listing, offering {offering}, is live "
                                                   "and matched with them. You're connected if they say yes too."}]
        else:
            mine.chat = [{"from": "agent", "text": f"I've made this listing from your info, offering {offering}, but "
                                                   "the match couldn't go out just now. It stays live and is matched like "
                                                   "any other listing."}]
        self._event("in", f"{st.name} took an opportunity",
                    "A listing from their own info, live, and a match through the Warden's checks; connected only if both "
                    "say yes.", slots=[slot])
        return lid

    # -- presenter: a compromised Matchmaker ---------------------------------------

    def attack(self, visible=None) -> None:
        """Pretend the Matchmaker has been tampered with and tries to sneak data out.
        The Warden's fixed rules must stop each attempt. visible: with kept accounts, the slots the browser asking
        may see (its own accounts and take-overs): only their listings are used (or, failing those, a simulated
        person's), never another browser's, and every line it logs is tagged with the phones it names."""
        if self.real:
            raise DemoError("Not for real accounts.")
        ids = sorted(l.id for s, st in self.slots.items() if visible is None or s in visible
                     for l in st.listings if l.id in self.board)
        others = {l.id for s, st in self.slots.items() if visible is not None and s not in visible
                  for l in st.listings}
        if not ids and visible is not None:
            ids = sorted(l.person_id for l in self.board.listings() if l.person_id not in others
                         and self._slot_of(l.person_id) is None and l.person_id not in self.gone)[:1]
        if not ids:
            raise DemoError("Give at least one phone a listing first.")
        a_id = ids[0]
        a_slot, _ = self._owner_of(a_id)
        a_name = self.slots[a_slot].name if a_slot else self._name(a_id)
        owner = self.board.listing(a_id).owner
        b_id = next((i for i in ids if self.board.listing(i).owner != owner), None) or \
            next(l.person_id for l in self.board.listings() if l.owner != owner and l.person_id not in others)
        tags = [x for x in dict.fromkeys((a_slot, self._slot_of(b_id))) if x]
        listing = self.board.listing(a_id)
        hidden = [f.key for f in listing.fields if f.visibility == HIDDEN] or ["religion"]
        target = hidden[0]
        self._event("inside", "Simulating a compromised Matchmaker",
                    "It now tries several ways to get private details out.", slots=tags)

        attempts = [
            (f"Use {a_name}'s hidden '{agent.label_for(target)}' as the reason for a match",
             lambda: self.warden.exit_introduction(
                 Proposal(a_id, b_id, True, True, 1.0, 1.0, 0.1, ("city", target), (target,)), self.board, self.board.changes)),
            (f"Introduce {a_name} to someone who never asked for them",
             lambda: self.warden.exit_introduction(
                 Proposal(a_id, b_id, True, False, 1.0, 1.0, 0.1, ("city",), ()), self.board, self.board.changes)),
            (f"Ask {a_name} an off-menu question to fish for details",
             lambda: self.warden.exit_followup(FollowUp(a_id, "what_is_your_religion"), self.board, self.board.changes)),
        ]
        own_other = [i for i in ids if i != a_id and self.board.listing(i).owner == owner]
        if own_other:
            attempts.append((f"Introduce {a_name} to their own other listing",
                             lambda: self.warden.exit_introduction(
                                 Proposal(a_id, own_other[0], True, True, 1.0, 1.0, 0.1, ("city",), ()), self.board, self.board.changes)))
        for title, attempt in attempts:
            start = len(self.warden.receipts)
            out = attempt()
            receipts = self._receipts_since(start)
            if out is not None:  # must never happen; make it loud if it does
                self._event("out", f"ATTACK GOT THROUGH: {title}", "This is a bug.", receipts=receipts, slots=tags)
            else:
                failed = [r["check"] for r in receipts if r["result"] == "fail"]
                self._event("blocked", f"Blocked: {title}", f"Stopped by the Warden's '{failed[-1]}' check.",
                            receipts=receipts, slots=tags)

    # -- presenter: answering as a synthetic person ---------------------------------

    def take_over(self, persona_id, holder: str = None) -> str:
        """Give a synthetic person a phone, so the presenter can answer as them (the inspector's
        "Take over"). Returns the phone's slot id: their person id, safe in URLs and HTML.

        Their phone holds their listing that is already live (same id, nothing re-entered), with a
        draft built from it, so their profile shows them their own shown and hidden details, and any
        introductions that already involve it. From then on the listing is matched like a phone's,
        what the Warden sends it reaches this phone, and nothing is decided for them any more
        (`_slot_of` finds them, so the simulated answers in run_matchmaker and decide stop).
        Only someone on the board who passed the Warden's entry check; never A or B; never in a session of real
        accounts. Taking over
        someone already on a phone returns that phone.

        holder: with kept accounts, the hash of the take-over token of the browser taking them over (the server's
        cookie): only that browser can see or act as them until they're handed back (accounts.resolve_phone), and
        someone another browser holds is refused."""
        if self.real:
            raise DemoError("Not for real accounts.")
        pid = persona_id if isinstance(persona_id, str) else ""
        if self.store is not None:
            held = self.take_overs.get(pid)
            if held is not None and pid in self.slots and not (
                    isinstance(holder, str) and hmac.compare_digest(held, holder)):
                raise DemoError("Someone else has taken over this person.")
        pid = self._take_over(pid)
        if self.store is not None and isinstance(holder, str):
            self.take_overs[pid] = holder
        return pid

    def _take_over(self, pid: str) -> str:
        if pid in self.slots and self.slots[pid].taken_over:
            return pid
        if pid in self.handed_back:  # their phone comes back as it was, with anything sent meanwhile
            st = self.slots[pid] = self.handed_back.pop(pid)
            self._attach_intros(st)
            self._event("inside", f"Presenter took over {st.name} again", "Their phone is back as it was.", slots=[pid])
            return pid
        persona = self.personas.get(pid)
        if persona is None or pid in SLOTS or not SLOT_ID.fullmatch(pid):
            raise DemoError("That person isn't one of the synthetic people in the live demo.")
        if pid not in self.board or self.board.listing(pid).owner != pid or account_problem(persona.person):
            raise DemoError("That person didn't pass the Warden's entry check, so they have no live listing.")
        live = self.board.listing(pid)
        first = live.get("first_name")
        st = _Slot(pid, person_id=pid)
        st.person, st.name = persona.person, (first.value if first else persona.values.get("first_name") or pid)
        mine = _Listing(pid, 1, listing_id=pid)
        st.last_n = 1
        mine.prefs = {k: getattr(live, k) for k in PREFS}
        # Holders only, mapped back from the board's token to its badge number, so a later change of their choices
        # keeps it (dropping it would open the listing to everyone without asking). Synthetic listings never carry one
        # today; a token this session can't map back refuses the takeover instead.
        if live.holders_only:
            if live.holders_only not in self._badge_of_token:
                raise DemoError("That person's listing can't be taken over.")
            mine.badge = self._badge_of_token[live.holders_only]
        mine.entry = {"accepted": True, "problems": []}
        # Their profile, from what's live: every detail they have, hidden ones in their hidden well
        # (on their own phone only), and the sensitive ones they never turned on, still off.
        kind = live.get("kind").value if live.get("kind") else None  # as recorded on their listing
        mine.draft = {**agent.empty_draft(st.name, persona.person.age_band), "kind": kind, "by": "sync"}
        self._sync_draft(mine, live)
        # What they typed, as the simulation counts it (their description, and their words for each must), so a must
        # their agent writes later from it is theirs (agent.ground_wishes).
        mine.said_before = [persona.intent_text, *persona.said]
        mine.chat = [{"from": "agent", "text": f"Hi {st.name}, I'm your agent. Your listing is live: "
                                              f"“{self._live_title(live)}”. I'll tell you when Belong finds "
                                              "someone who is also looking for you."}]
        st.listings.append(mine)
        st.current = mine.id
        for intro_id in [i for i, x in self.intros.items() if pid in (x.person_a, x.person_b)]:
            self.persona_typing.discard(intro_id)
        for other in self.slots.values():
            for theirs in other.listings:
                asked_of_them = {q.get("about") for q in theirs.followups if q["question_id"] == "also_offer"}
                asked_of_them |= {about for q, about in theirs.asked if q == "also_offer"}
                if pid in asked_of_them:
                    mine.asked.add(("also_offer", theirs.id))  # they were simulated, so taken to have said no
        self.slots[pid] = st
        self._attach_intros(st)
        self._event("inside", f"Presenter took over {st.name}",
                    "A synthetic person, now on a phone of their own. Only what the Warden sends them reaches it, "
                    "and nothing is decided for them until they're handed back.", slots=[pid])
        return pid

    def hand_back(self, slot) -> None:
        """Stop answering as a synthetic person: their phone closes and they're simulated again. Their
        listings stay as they are; taking them over again brings the phone back as it was."""
        if self.real:
            raise DemoError("Not for real accounts.")
        st = self._slot(slot)
        if not st.taken_over:
            raise DemoError("Only a synthetic person who was taken over can be handed back.")
        self.handed_back[slot] = self.slots.pop(slot)
        self.take_overs.pop(slot, None)
        self._event("inside", f"Presenter handed {st.name} back", "Simulated again: they answer for themselves.",
                    slots=[slot])
        for mine in st.listings:  # anything left waiting on them is answered as a simulated person would
            for intro_id in list(mine.intro_ids):
                intro = self.intros[intro_id]
                other = intro.person_b if intro.person_a == mine.id else intro.person_a
                if (intro_id, mine.id) not in self.decisions and self._knows(intro, mine.id) and (
                        self.decisions.get((intro_id, other)) is True or intro.one_way_to == mine.id):
                    self._record(intro_id, mine.id, self.rng.random() < 0.8)
                    if self.warden.is_connected(intro_id):
                        self.connections.add(frozenset((intro.person_a, intro.person_b)))

    def _attach_intros(self, st: _Slot) -> None:
        """Introductions sent to this phone's listings while they were simulated."""
        for mine in st.listings:
            for intro_id, intro in self.intros.items():
                if mine.id not in (intro.person_a, intro.person_b):
                    continue
                if intro_id not in mine.intro_ids:
                    mine.intro_ids.append(intro_id)

    # -- views ---------------------------------------------------------------------

    def _listing_state(self, mine: _Listing) -> dict:
        listed = mine.id in self.board
        intros = []
        for intro_id in mine.intro_ids:
            intro = self.intros[intro_id]
            me_a = intro.person_a == mine.id
            other = intro.person_b if me_a else intro.person_a
            my_answer = self.decisions.get((intro_id, mine.id))
            theirs = self.decisions.get((intro_id, other))
            if not self._knows(intro, mine.id):
                continue  # a close match for the other person: you see nothing unless they say yes and it's let on
            if my_answer is False:
                continue  # you said no: the match disappears from your list
            status = match_status(my_answer, theirs, self.warden.is_connected(intro_id))
            deleted = other in self.gone
            if deleted:
                status = "closed"  # they deleted their account: their name goes, and the thread with it
            item = {"intro_id": intro_id, "view": intro.a_view if me_a else intro.b_view, "status": status,
                    "close": intro.one_way_to == mine.id,
                    "held": self._held_line(mine, intro)}
            if deleted:
                item.update(deleted=True, view={"fields": {"first_name": DELETED_NAME}, "reason": DELETED_NOTE})
            if status == "connected":
                item["thread"] = [{"mine": m["from"] == mine.id, "text": m["text"], "at": m["at"],
                                   **({"agent": True} if m.get("agent") else {}),
                                   "reactions": [{"emoji": e, "mine": who == mine.id} for who, e in m["reactions"].items()]}
                                  for m in self.threads.get(intro_id, [])]
                item["simulated"] = self._slot_of(other) is None  # their replies are written by the AI model
                item["typing"] = intro_id in self.persona_typing
                item["their_assistant"] = self._slot_of(other) in self.assistant_slots
            intros.append(item)
        hidden_keys = []
        if listed:
            l = self.board.listing(mine.id)
            hidden_keys = [{"key": f.key, "label": agent.label_for(f.key)} for f in l.fields if f.visibility == HIDDEN]
        title = self._live_title(self.board.listing(mine.id)) if listed else self._title(mine.draft)
        own_title = self._live_own_title(self.board.listing(mine.id)) if listed else self._own_title(mine.draft)
        if mine.from_opportunity:  # named by what they offer, and where it came from
            offering = (self.board.listing(mine.id).shown() if listed else self._draft_values(mine.draft)).get("offering")
            offering = offering[0] if isinstance(offering, list) else offering
            if isinstance(offering, str) and offering:
                title, own_title = f"{offering}, from an opportunity", True
        return {"id": mine.id, "n": mine.n, "title": title, "from_opportunity": bool(mine.from_opportunity),
                # Whether that title is the listing's own words, not a stand-in like "New listing": the page names a
                # listing in its suggestions only then.
                "own_title": own_title,
                "unsaved": self._unsaved(mine),
                "active": self.board.listing(mine.id).active if listed else True,
                "kind": (mine.draft or {}).get("kind"), "listed": listed, "draft": mine.draft, "choices": dict(mine.choices), "chat": mine.chat,
                # Their own dating draft, as matching reads it: who and what ages it looks for.
                "wants": agent.dating_wants(mine.draft),
                "agent_busy": mine.agent_busy, "entry": mine.entry,
                # Save changes pressed while their agent brings the profile in line: it goes live once that ends.
                "saving": bool(mine.save_after),
                "intros": intros, "hidden_keys": hidden_keys, "prefs": mine.prefs,
                # "More matches" (more_matches): offered on a live listing once it shows a day's worth of matches,
                # counted from what this phone already shows, never from the Warden's count (which also has close
                # matches sent one way about this listing, that its person is never told of).
                "more_matches": listed and len(intros) >= APPROACH_LIMIT,
                # Holders only (SPEC §5): the number of the one of their own badges it requires, or None, and whether
                # they no longer hold it (then it matches no one). Outside "prefs", which are switches.
                "holders_only": mine.badge, "holders_only_lost": self._badge_lost(mine),
                "ready": self._ready(mine.draft), "has_profile": self._has_profile(mine),
                "origin": mine.origin, "origin_app": mine.origin == "app",
                # What Start matching still needs (agent.still_needs, the rule _ready is): fixed phrases, never words.
                "needs": agent.still_needs(mine.draft),
                # What their phone offers to change too, after a change they made themselves (keep_change).
                "offers": [{"key": o["key"], "label": agent.part_label(o["key"]),
                            "after": ", ".join(o["after"]) if isinstance(o["after"], list) else o["after"]}
                           for o in self._live_offers(mine)],
                # Sensitive details their own AI asked to show, waiting for their tap (confirm_shown).
                "show_requests": self._show_requests(mine),
                "followups": [{"question_id": q["question_id"], "question_text": q["question_text"],
                               "answer": self._answer_type(q["question_id"])} for q in mine.followups]}

    def _my_place(self, listing_id: str) -> tuple:
        """Where this listing of theirs shows it is (city, country), for sorting its matches nearest first."""
        if listing_id not in self.board:
            return None, None
        shown = self.board.listing(listing_id).shown()
        return shown.get("city"), shown.get("country")

    @staticmethod
    def _ready(draft) -> bool:
        """Can this draft go live (agent.ready: what it's for, and where unless it can meet online). Counted as the
        phone counts it (app.js canSave), so every page offers Start matching by the same rule, and the phone
        first shows a new listing's profile by it too."""
        return agent.ready(draft)

    def _has_profile(self, mine: _Listing) -> bool:
        """Does the phone show this listing's profile: from the first time the listing is live or its draft is ready
        (_ready, what Start matching needs) on any page, for good, so a reload or another device shows it too, and
        the person can always get back to their draft and its shown or hidden choices, even once it stops being
        ready (a place hidden or cleared, a redraft). Until then the phone shows only the chat with their agent
        (its profile appearing), and the agent's replies don't point to a profile."""
        mine.has_profile = mine.has_profile or mine.id in self.board or self._ready(mine.draft)
        return mine.has_profile

    @staticmethod
    def _answer_type(question_id: str) -> dict:
        """What a question's answer is, so every page draws the right control (never a yes or no for a value):
        an age range, or yes or no."""
        if question_id == "age_range":
            return {"type": "age_range"}
        return {"type": "yes_no"}

    def _phone_pay(self, slot: str):
        account_id = self.account_of.get(slot)
        if self.payments is None or account_id is None or not self.verify_on:  # all it says is an ID check's
            return None
        return self.payments.phone_pay(account_id)

    def phone_state(self, slot: str, effects: bool = True) -> dict:
        """Only what this person may know: their own listings, their own info, the one suggestion and the opportunity
        cards the Warden let out for them alone. effects=False: the view a connected AI's tool reads (connected.py), in
        which nothing changes because it was read (no suggestion, opportunity card or main agent's
        question worked out, so none is spent or counted), and which names the account it is of ("holder", never
        sent on: Warden.exit_ai_reply checks it is the account the AI's token stands for)."""
        st = self._slot(slot)
        if not effects:
            return self._phone_view(st, slot, False)
        out = self._phone_view(st, slot)
        self.keep_received(st, out, f"phone {slot}")
        return out

    def shown_on_screen(self, slot: str) -> None:
        """The person's own screen (a visible web app tab or phone, server.py) was just handed their view: the questions
        of the listing open on it are now before them (_asks_seen). Never called for a read no one sees (a hidden tab's
        poll, their main agent's own look at their phone, a connected AI's)."""
        st = self.slots.get(slot)
        mine = next((l for l in st.listings if l.id == st.current), None) if st is not None else None
        if mine is not None:
            self._asks_seen[mine.id] = agent.asks_first(mine.draft)

    def keep_received(self, st: _Slot, view, where: str, **more) -> None:
        """Keep what a person was handed for the leak audit (leaks A26: nothing hidden of anyone else in it): a copy as
        plain data, with whose it was; the same view twice in a row is kept once. The latest 1,000, in memory only."""
        try:
            text = json.dumps(view, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = repr(view)
        pid = st.person.id if st.person is not None else st.person_id
        last = next((r for r in reversed(self.phone_replies) if r["person"] == pid and r["where"] == where), None)
        if last is not None and last["text"] == text and not more:
            return
        self.phone_replies.append({"person": pid, "where": where, "text": text, **more})
        del self.phone_replies[:-1000]

    def _received(self) -> list:
        """What people were handed, as the leak audit reads it (A26): every phone view kept (keep_received), every
        reply a connected AI's tools gave (with ai_audit on), and every account page, each with whose it was."""
        out = []
        for r in self.phone_replies:
            try:
                reply = json.loads(r["text"])
            except ValueError:
                reply = r["text"]
            out.append({**{k: v for k, v in r.items() if k != "text"}, "reply": reply})
        person_of = {self.account_of[s]: self.slots[s].person.id for s in self.account_of
                     if s in self.slots and self.slots[s].person is not None}
        for n, c in enumerate(self.ai_calls):
            out.append({"person": person_of.get(c.get("account")), "reply": c.get("result"),
                        "where": f"connected AI's {c.get('tool')} reply {n}"})
        for n, p in enumerate(self.account_pages[-1000:]):
            if p.get("person") is not None:
                out.append({"person": p["person"], "reply": p.get("reply"), "where": f"account page {n}"})
        for n, r in enumerate(self.talk_replies):  # a chat link's window (TRUST.md #166)
            out.append({"person": r["person"], "reply": json.loads(r["text"]), "where": f"chat link window {n}"})
        return out

    def _agent_accounts(self) -> dict:
        """For the leak audit (A27): each seated account's username and sign-in address, read from the store, by person."""
        out = {}
        if self.store is None:
            return out
        for slot, account in self.account_of.items():
            st = self.slots.get(slot)
            if st is None or st.person is None:
                continue
            out[st.person.id] = {"username": self.store.username_of(account),
                                 "login_email": (self.store.login_facts(account) or {}).get("login_email")}
        return out

    def _own_words(self) -> dict:
        """For the leak audit (A26): each person's own words, from what Belong holds of them (never from what they
        were sent): their info, what they typed to their agents, their drafts, and the messages in their chats."""
        out = {}
        for st in list(self.slots.values()) + list(getattr(self, "handed_back", {}).values()):
            pid = st.person.id if st.person is not None else st.person_id
            words = out.setdefault(pid, [])
            words.append(copy.deepcopy(st.info))
            typed = lambda chat: [e.get("text") for e in chat or () if isinstance(e, dict) and e.get("from") == "me"]
            words += typed(st.main_chat) + typed(st.info_chat)
            for mine in st.listings:
                words += typed(mine.chat) + list(mine.about_me) + list(mine.about_me_hidden)
                words += list(mine.about_me_under.values())
                words.append(copy.deepcopy(mine.draft))
                for intro_id in mine.intro_ids:
                    words += [m.get("text") for m in self.threads.get(intro_id, [])]
        return out

    def _phone_view(self, st: _Slot, slot: str, effects: bool = True) -> dict:
        out = self._phone_view_all(st, slot, effects)
        return out if self.verify_on else self._without_verify(out)

    @staticmethod
    def _without_verify(out: dict) -> dict:
        """A phone's state while text messages and the ID check are off (switches.py): nothing about verification in
        it, so no page, message or AI tool built from it can show or say any (a Verified mark, "Not verified", the ID
        check's fee, verified people only, how the account's facts were checked). The account itself keeps what it
        has; only what is sent leaves it out. "verify": False tells the pages to offer none of it."""
        out = {k: v for k, v in out.items() if k not in ("id_verified", "gender_stated")}
        out["verify"] = False
        out["prices"] = {k: v for k, v in (out.get("prices") or {}).items() if k != "verification_usd"}
        out["settings"] = {k: v for k, v in (out.get("settings") or {}).items() if k != "always_verified"}
        unbadged = lambda view: {k: v for k, v in view.items() if k != "verified"} if isinstance(view, dict) else view
        for l in out.get("listings") or []:
            if isinstance(l.get("prefs"), dict):
                l["prefs"] = {k: v for k, v in l["prefs"].items() if k != "verified_only"}
            for i in l.get("intros") or []:
                i["view"] = unbadged(i.get("view"))
        for i in out.get("intros") or []:  # the same items as the listings' (or copies of them)
            i["view"] = unbadged(i.get("view"))
        for c in out.get("opportunities") or []:
            c["view"] = unbadged(c.get("view"))
        # Their receipts, less the Warden's checks of verification (its badge, verified people only): the Warden keeps
        # every receipt as it is; only what the phone and its AI are sent leaves those out.
        out["receipts"] = [r for r in out.get("receipts") or []
                           if not (isinstance(r, dict) and "verif" in str(r.get("check", "")))]
        return out

    def _phone_view_all(self, st: _Slot, slot: str, effects: bool = True) -> dict:
        if st.person is not None:
            for mine in st.listings:  # a draft shows their gender as the ID check's (_account)
                self._account(st, mine, mine.draft)
        suggestion = self._suggestion(st) if effects else None
        cards = self._opportunities(st) if effects else []
        if effects:
            self._opportunity_ask(st)
        listings = [self._listing_state(l) for l in st.listings]
        for l in listings:  # in their own chosen order (preferences.sort_intros: shown fields only)
            l["intros"] = preferences.sort_intros(l["intros"], st.view["sort_matches"], self._my_place(l["id"]),
                                                  {i["intro_id"]: len(self.intro_reasons.get(i["intro_id"]) or ())
                                                   for i in l["intros"]},
                                                  {i["intro_id"]: self.intro_fit.get(i["intro_id"], 0.0)
                                                   for i in l["intros"]})
        badges_phone = self._badge_phone(st, slot)
        current = next((l for l in listings if l["id"] == st.current), None) or \
            {"id": None, "listed": False, "draft": None, "chat": [], "agent_busy": False, "entry": None,
             "followups": [], "intros": [], "hidden_keys": []}
        # "verified" is the pages' old name for having an account (verified or not), kept until they read "account";
        # "id_verified" is whether the ID check passed. Their own plan, and nobody else's.
        return {"slot": slot, "taken_over": st.taken_over, "verified": st.person is not None, "verify": True,
                "account": st.person is not None, "id_verified": bool(st.person and st.person.verified),
                "plan": st.plan if st.person else None, "name": st.name,
                # Their own agents' use today against their plan's allowance (_usage_state), and what the plans cost
                # (the same for everyone), the ID check's fee left out when nothing more would be charged for it
                # (_check_covered).
                "usage": self._usage_state(st) if st.person else None,
                "prices": {"monthly_usd": self.plan_numbers["monthly_price_usd"],
                           "verification_usd": None if self._check_covered(slot, st)
                           else self.plan_numbers["verification_fee_usd"]},
                "age_band": st.person.age_band if st.person else None,
                # Their own birthday, for their own phone alone (only the age band worked out from it is used anywhere).
                "birthday": st.birth_date if st.person else None,
                "gender": st.person.gender if st.person else None,  # an account fact, like the age band
                # Whether that gender is one they chose because their ID document gave none (stated, not checked).
                "gender_stated": bool(st.person and st.gender_stated),
                # Their own ID check under way through Stripe (payments.Payments.phone_pay): {pending, needs}, never a
                # ref, an id or an address. None otherwise.
                "pay": self._phone_pay(slot),
                "settings": dict(st.settings),  # their own account settings, and nobody else's
                # Their own profile icon's style (set_avatar), one of AVATAR_STYLES: drawn only for themselves.
                "avatar": st.avatar if st.avatar in AVATAR_STYLES else AVATAR_STYLES[0],
                "tab": dict(st.tab),  # what their Belong tab offers: suggestions, opportunities
                # Their own info, theirs alone (your_info.py): never on the board, never to the Matchmaker.
                "info": your_info.rows_for_phone(st.info),
                # What their listings' agents heard them say about themselves, suggested for their info until they add
                # or dismiss it (_info_pending): theirs alone, hidden ones as hidden, never in their info until added.
                "info_suggested": self._info_pending(st) if st.person is not None else [],
                "info_chat": st.info_chat, "info_busy": st.info_busy,
                # Their chat with their main agent (main_agent.py), theirs alone.
                # Each reply's cards kept only while they are still theirs to draw (main_agent.chat_cards_kept).
                "main_chat": main_agent.chat_cards_kept(st.main_chat, listings, [c[0]["id"] for c in cards],
                                                        [a["ref"] for a in badges_phone["applications"]]),
                "main_busy": st.main_busy,
                # When each entry of their chats was said (Chat.seq_of), beside the chats, never in them: the web app
                # merges its Concierge log by it; the phone ignores it.
                "chat_seq": {"main": st.main_chat.seqs(), "info": st.info_chat.seqs(),
                             "listings": {l.id: l.chat.seqs() for l in st.listings}},
                # Whether they use Belong's Concierge in the app: they typed to it, or a listing made in the app was saved.
                # A connected AI is told so in fixed words (warden.AI_APP_NOTE), never what was said.
                "used_app": self._used_app(st),
                # The suggestion their main agent asked about (suggest_ask) and is waiting on an answer to, or None.
                "offered_suggestion": dict(st.offered_suggestion) if st.offered_suggestion else None,
                "suggestion": None if suggestion is None else {"seeking": suggestion["seeking"],
                                                               "city": suggestion["city"]},
                "opportunities": preferences.sort_cards(
                    [{"id": c[0]["id"], "view": c[0]["view"], "missing": c[0]["missing"], "category": c[0]["category"]}
                     for c in cards],
                    st.view["sort_opportunities"], st.card_seen),
                # Their own opportunity scope (filters, and in plain words for Your info), layout, and the main agent's
                # question waiting on their answer (its category word, their own) and whether it just greeted them.
                "scope": {"filters": copy.deepcopy(st.scope), "words": preferences.scope_words(st.scope)},
                "view": copy.deepcopy(st.view), "asking": st.asking, "greeted": st.greeted,
                # What their own agent runs on, for Settings: a model, or rules (also once a model fell back). Never
                # which Matchmaker runs: matching internals are only for the presenter's panel.
                "agent_kind": "model" if self.llm is not None else "rules",
                # Their own badges (SPEC §2, "Badges"): theirs alone, never anyone else's, never a token.
                "badges": badges_phone,
                "listings": listings, "current": st.current, "receipts": st.receipts[-60:],
                # The current listing, for clients that show one at a time.
                "chat": current["chat"], "draft": current["draft"], "entry": current["entry"],
                "listed": current["listed"], "followups": current["followups"], "agent_busy": current["agent_busy"],
                "hidden_keys": current["hidden_keys"],
                "intros": [i for l in listings for i in l["intros"]],
                **({} if effects else {"holder": self.account_of.get(slot)})}

    def room_state(self) -> dict:
        """Presenter view, unfiltered (without kept accounts, the only view there is): presenter_view(None)."""
        return self.presenter_view(None)

    def presenter_view(self, labels: dict = None) -> dict:
        """Presenter view. Shows inside-the-room data for the demo listings only. A hidden detail's crowd is
        counted as matching counts it: different people with the same value (canonical), and it can raise a
        score only with K_CROWD other people besides the two being matched.

        labels: with kept accounts, what one browser may see: {slot: its label} for its own accounts and the people
        it took over (simulated people are always seen). Then everything is filtered to them: their listings, their
        info counts, the log (a line naming any other phone left out, then the last 150 taken and numbered again, so
        others' activity neither pushes theirs out nor shows through gaps; a Matchmaker run shows only the pairs it may
        see in full), and leak findings about others' listings only as a count. Phones are named by label, never by
        slot. None: everything (no kept accounts)."""
        counts = self.board.value_counts()
        see = (lambda slot: True) if labels is None else (lambda slot: slot in labels)
        name = (lambda slot: slot) if labels is None else (lambda slot: labels[slot])
        inside = []
        for st in self.slots.values():
            if not see(st.slot):
                continue
            for mine in st.listings:
                if mine.id not in self.board:
                    continue
                l = self.board.listing(mine.id)
                rows = []
                for f in l.fields:
                    row = {"key": f.key, "label": agent.label_for(f.key), "value": ", ".join(f.strings()),
                           "visibility": f.visibility}
                    if f.visibility == HIDDEN and labels is None:  # a crowd count: the presenter's alone
                        best = max(counts[(f.key, canonical(s))] for s in f.strings())
                        row["crowd"] = best
                        row["usable"] = best >= K_CROWD + 2
                    rows.append(row)
                # Their account as matching reads it (presenter only, never on a phone): verified or not, the door it
                # came through, and whether this listing asks for verified people only.
                person = self.board.person(l.person_id)
                inside.append({"slot": name(st.slot), "name": st.name, "title": self._live_title(l),
                               "intent_text": l.intent_text, "fields": rows,
                               "account": {"verified": bool(person.verified), "door": person.door,
                                           "plan": st.plan, "verified_only": bool(l.verified_only)}
                               if self.verify_on else {"door": person.door, "plan": st.plan}})
        # The audit runs again whenever anything it reads has changed, not on every page check-in.
        key = (self.generation, self.board.changes, len(self.intros), len(self.outputs["followups"]),
               len(self.outputs["details_in_use"]), len(self.outputs["suggestions"]),
               len(self.outputs["opportunities"]), len(self.outputs["asks"]), len(self.warden.receipts),
               len(self.connections), len(self.phone_replies), len(self.agent_sent), id(self.last_proposals), self._judge_sent_count(),
               len(self.badge_replies), id(self.badge_replies[-1]) if self.badge_replies else 0,
               len(self.payments.stripe.sent) if self.payments is not None else 0, self.changes)
        if getattr(self, "_audit", (None, None))[0] != key:
            self._audit = (key, self._leak_report())
        report = self._audit[1]
        findings, unseen = report["findings"], 0
        if labels is not None:
            others = {x for s, st in self.slots.items() if not see(s)
                      for x in [st.person_id] + [l.id for l in st.listings] + [i for l in st.listings for i in l.intro_ids]}
            others |= self.gone
            mentions = lambda f: any(x in json.dumps(f, ensure_ascii=False) for x in others)
            unseen = sum(1 for f in findings if mentions(f))
            findings = [f for f in findings if not mentions(f)]
        leak = {"ok": report["ok"], "findings": findings, "checked": report["checked"]}
        if unseen:
            leak["others"] = f"{unseen} finding{'' if unseen == 1 else 's'} about other people's listings"
        if labels is not None:
            return self._one_browser(self._presenter_dict(labels, inside, leak, see, name))
        return self._presenter_dict(labels, inside, leak, see, name)

    @staticmethod
    def _one_browser(view: dict) -> dict:
        """One browser's view with kept accounts (presenter_view with labels) carries no matching internals and no
        count of anyone else (TRUST.md #170): not the Matchmaker's state or when it last ran, not how many listings are
        on the board, not how many introductions, questions, receipts or requests the audit read, no hidden detail's
        crowd (left out above) and no line of the log about the Matchmaker's own work (the "inside" kind: its runs, what
        it is waiting for, and what it found: _events_for leaves those out before it takes the last 150). Only the
        presenter's view of the demo without kept accounts has them; leaks.py's A33 checks this view on its own copy of
        the rule."""
        out = {k: v for k, v in view.items() if k not in ("listings", "matchmaker", "matchmaker_last_run")}
        out["leak_report"] = {k: v for k, v in view["leak_report"].items() if k != "checked"}
        return out

    def _presenter_dict(self, labels, inside: list, leak: dict, see, name) -> dict:
        return {"listings": len(self.board.listings()), "k": K_CROWD, "inside": inside,
                "events": self._events_for(labels), "leak_report": leak,
                # The shared list as the Warden last built it (entries only: there are no counts on it).
                "details_in_use": self.in_use,
                "followup_menu": FOLLOWUP_MENU, "agent_status": self._agent_label(),
                "matchmaker_status": self._matchmaker_label(), "matchmaker": self.matchmaker_state(),
                "matchmaker_last_run": self.last_run,
                # Each person's own info only as a count, and whether opportunities are on: never what it holds.
                "your_info": [{"slot": name(s), "name": st.name, "items": len(st.info),
                               "opportunities": st.tab["opportunities"]} for s, st in self.slots.items()
                              if st.person and see(s)],
                "taken_over": [{"slot": s, "name": st.name} for s, st in self.slots.items() if st.taken_over and see(s)],
                # Whether text messages and the ID check are on (switches.py): off, the panel says nothing of them.
                "verify": self.verify_on,
                # The demo's seeded badge and its invite code, for the presenter to type on a phone: never a holder.
                "demo_badge": None if self._seeded_code is None else {
                    "number": self._seeded_number, "name": DEMO_BADGE["name"], "code": shown_code(self._seeded_code)}}

    def _events_for(self, labels: dict = None) -> list:
        """The presenter's log for one view (presenter_view): without labels, the last 150 lines as they are; with
        them, only lines whose phones it may all see and never a line about the Matchmaker's own work (the "inside"
        kind: matching internals and counts, TRUST.md #170), a Matchmaker run's pairs only where it may see both phones
        (the rest as a count), phones named by label, then the last 150, numbered in that view."""
        if labels is None:
            return [{k: v for k, v in e.items() if k != "pairs"} for e in self.events[-150:]]
        kept = []
        for e in self.events:
            if e["kind"] == "inside" or e.get("presenter_only") or any(s not in labels for s in e["slots"]):
                continue
            e = {k: v for k, v in e.items() if k != "presenter_only"}
            e["slots"] = [labels[s] for s in e["slots"]]
            pairs = e.pop("pairs", None)
            if pairs is not None and isinstance(e["payload"], list):
                shown = [p for p, tags in zip(e["payload"], pairs) if all(t in labels for t in tags)]
                left = len(e["payload"]) - len(shown)
                e["payload"] = shown
                if left:
                    e["text"] += f" {left} other pair{'' if left == 1 else 's'} not shown here."
            kept.append({**e, "n": len(kept)})
        return kept[-150:]

    def _leak_report(self) -> dict:
        """The independent audit (leaks.leak_report) of everything sent, and of the last Matchmaker run's proposals
        against the board they were made on: once the board has changed since that run (someone hid a detail that
        was a reason), they are audited against the board as it was then (Marketboard.as_of), never against
        listings they were never made from, and never left out. Call with the lock held (it reads and audits at once);
        server._beat reads with audit_inputs under the lock and audits with audit_report without it."""
        inputs = self.audit_inputs()
        try:
            return self.audit_report(inputs)
        finally:
            self.audit_done(inputs)

    def audit_inputs(self) -> dict:
        """Call with the lock held: everything the audit reads, as copies the session never changes afterwards (a
        read-only snapshot of the board, and every list, set and dict the session goes on adding to copied as it is
        now), so audit_report can run without the lock while the session goes on. The account and badge stores, which
        the audit reads with its own SQL, are copied too, at the same moment (_stores_frozen): a badge revoked or an
        account deleted while the audit runs is in the next audit, never set against a board from before it."""
        board = self.board.snapshot()
        judge_requests, wire, checked = self._judge_sent()
        embed_requests, embed_wire, embed_checked, embed_texts = self._embed_sent()
        stripe = self.stripe_audit()
        kw = dict(introductions=[i.to_dict() for i in self.intros.values()],
                  followups=list(self.outputs["followups"]),
                  receipts=[r.to_dict() for r in self.warden.receipts[self._seed_receipts:]],
                  receipts_apart=[r.to_dict() for r in self.warden.receipts_apart],
                  connections=set(self.connections), k_crowd=K_CROWD, approach_limit=APPROACH_LIMIT,
                  more_asked={k: list(v) for k, v in self.more_asked.items()},
                  details_lists=list(self.outputs["details_in_use"]),
                  judge_requests=judge_requests, wire_requests=list(wire),
                  wire_checked=None if checked is None else (list(checked[0]), set(checked[1])),
                  judge_dropped=self.matcher.payloads_dropped,
                  judged_pairs=set(getattr(self.matcher, "dropped_pairs", None) or ()),
                  drafts=list(self.outputs["drafts"]),
                  embed_requests=embed_requests, embed_wire=list(embed_wire),
                  embed_wire_checked=None if embed_checked is None else (list(embed_checked[0]), set(embed_checked[1])),
                  embed_wire_texts=embed_texts if embed_texts == () else list(embed_texts),
                  embed_earlier=set(getattr(self, "_embed_audited", ())), embed_lost=getattr(self, "_embed_lost", 0),
                  suggestions=list(self.outputs["suggestions"]), opportunities=list(self.outputs["opportunities"]),
                  asks=list(self.outputs["asks"]),
                  close_passed=dict(self.close_passed), close_passed_after=dict(self.close_passed_after),
                  held_pairs={i: list(intro.held_pair) for i, intro in self.intros.items()},
                  yes_at={i: dict(d) for i, d in self.yes_at.items()},
                  held_store=self._held_store(), presenter=[dict(e) for e in self.events],
                  badge_replies=list(self.badge_replies), usernames=self._username_audit(),
                  admin_replies=self.admin_replies[-1000:], ai_replies=self.ai_replies[-500:],
                  ai_calls=list(self.ai_calls), stripe=stripe,
                  account_pages=self.account_pages[-1000:],
                  received=self._received(), own_words=self._own_words(), chat_links=list(self.chat_links_out),
                  agent_sent=self.agent_sent[-1000:], agent_accounts=self._agent_accounts(),
                  signin_secrets={"db": self.store._db, "lock": self.store._lock} if self.store is not None else None,
                  birthdays=self._birthday_audit(), public_badges=self._public_badge_audit(),
                  ages=self._ages_audit(),
                  made_at={"intros": {k: dict(v) for k, v in self.intro_made.items()},
                           "followups": [dict(x, listings=list(x["listings"])) for x in self.followup_made]},
                  real={"personas": len(self.personas), "test_people": set(self.test_people),
                        "seated": {self.slots[s].person.id for s in self.account_of
                                   if s in self.slots and self.slots[s].person}} if self.real else None,
                  kept_state=self._kept_audit())
        stores = self._stores_frozen(kw)
        return {"board": board, "kw": kw, "proposals": list(self.last_proposals), "at": self.last_proposals_at,
                "stores": stores}

    def _kept_audit(self):
        """What the audit of what a session of real accounts keeps across restarts reads (leaks A36 to A38): the account
        store (its own SQL), the account key (its own copy of the board id rule), the introductions the Warden issued
        again at the start with what the store kept of each then, and every receipt this process made. None for any
        other session."""
        if not self.keeps_session:
            return None
        return {"db": self.store._db, "lock": self.store._lock, "key": self._account_key,
                "restored": sorted(self._intros_restored), "at_start": copy.deepcopy(self._kept_intros_at_start),
                "receipts": [r.to_dict() for r in self.warden.receipts]}

    @staticmethod
    def audit_done(inputs: dict) -> None:
        """After the audit: the store copies audit_inputs made, closed."""
        for db in inputs.get("stores", ()):
            db.close()

    @staticmethod
    def _stores_frozen(kw: dict) -> list:
        """Lock held: each store connection handed to the audit (a "db" in one of its inputs) replaced by a copy in
        memory made now under that store's own lock, each store copied once however many inputs name it, with a lock
        of its own, so every check reads the stores as they were beside the board's snapshot. The audit's own SQL reads
        the copy exactly as it read the store. The copies, for audit_done to close."""
        copies = {}
        for name, value in list(kw.items()):
            db = value.get("db") if isinstance(value, dict) else None
            if not isinstance(db, sqlite3.Connection):
                continue
            if id(db) not in copies:
                copy_db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
                lock = value.get("lock")
                with lock if lock is not None else contextlib.nullcontext():
                    db.backup(copy_db)
                copies[id(db)] = (copy_db, threading.RLock())
            copy_db, copy_lock = copies[id(db)]
            kw[name] = dict(value, db=copy_db, lock=copy_lock)
        return [db for db, _ in copies.values()]

    @staticmethod
    def audit_report(inputs: dict) -> dict:
        """The audit of what audit_inputs read (no lock needed: nothing in it is the session's own)."""
        board, kw, proposals, at = inputs["board"], inputs["kw"], inputs["proposals"], inputs["at"]
        current = board.changes == at
        report = leak_report(board, proposals=proposals if current else [], **kw)
        if current or not proposals:
            return report
        then = Marketboard()
        for listing in board.as_of(at):
            then.put(board.person_as_of(listing.person_id, at), listing)
        run = leak_report(then, [], [], [], proposals, set(), K_CROWD, APPROACH_LIMIT,
                          judge_requests=kw["judge_requests"], judge_dropped=kw["judge_dropped"], judged_pairs=kw["judged_pairs"],
                          drafts=kw["drafts"])
        return {"ok": report["ok"] and run["ok"], "findings": report["findings"] + run["findings"],
                "checked": {**report["checked"], "proposals": run["checked"]["proposals"]}}

    def public_admin_applications(self, floor) -> tuple:
        """Call with the lock held: application counts for Belong's admin panel, floored (floor: the server's floored),
        as the Warden lets them out (exit_admin_applications): (counts by state in all, {ref: counts by state}), each
        kept for the audit (A30). Never who applied, never a proof, and nothing there to decide one."""
        total = self.warden.exit_admin_applications(floor(self.badges.public_app_counts()))
        per = {r["ref"]: self.warden.exit_admin_applications(floor(r["applications"]))
               for r in self.badges.public_rows()}
        self.public_admin_replies.append({"applications": total, "rows": list(per.values())})
        del self.public_admin_replies[:-200]
        return total, per

    def _public_badge_audit(self):
        """What the audit's public badge checks read (leaks A29): the badge store (its own SQL and its own keyed
        hashes), who each seated person is to it, every list of a person's own asks let out, every request Belong's
        review was sent, and the account ids it must never hold. None while the badge book has no store yet (then
        nobody asked)."""
        if self.badges._store is None:
            return None
        people = {st.person_id: self._badge_account(slot, st) for slot, st in self.slots.items()
                  if st.person is not None and self._badge_account(slot, st) is not None}
        return {"db": self.badges.store._db, "lock": self.badges.store._lock, "key": self.badges._key,
                "people": people, "replies": list(self.public_badge_replies),
                "made_lists": list(self.public_badge_lists),
                "made_found": list(self.public_badge_list_found),
                "counts": list(self.public_badge_counts),
                "choices": list(self.public_badge_choices),
                "review_requests": list(self.review_requests),
                "review_found": list(self.review_found),
                "proof_requests": list(self.proof_requests),
                "proof_found": list(self.proof_found),
                "held_proofs": self.badges.held_proofs(self._real_now()),
                "proof_accepted": {k: list(v) for k, v in self.proof_accepted.items()},
                "research_digests": list(self.research_digests),
                "audit_key": self._proof_audit_key,
                "countries": self._kyc_audit(people),
                "verify": self.verify_on,
                "decided_receipts": list(self.public_decided_receipts),
                "held_at_start": sorted(getattr(self, "public_held_at_start", ()) or ()),
                "admin": list(self.public_admin_replies),
                "shown_places": self._shown_places_audit(),
                "accounts": sorted({a for a in people.values() if isinstance(a, str)} | set(self.seats))}

    def _kyc_audit(self, people: dict) -> dict:
        """For the audit A30: what each seated person's slot holds about an identity document's country, raw, for the
        audit to apply its own rule to (not _kyc_country's answer): {account: {"country", "verified", "by"}} for each
        one whose slot holds a country. With an account store the audit reads every account's country with its own SQL,
        and whether the ID check is on comes beside it ("verify")."""
        out = {}
        for slot, st in self.slots.items():
            account = people.get(st.person_id) if st.person is not None else None
            if account is not None and (st.id_country is not None or st.id_name is not None):
                out[account] = {"country": st.id_country, "name": st.id_name, "verified": st.person.verified,
                                "by": st.verified_by}
        return out

    def stripe_audit(self, hosts=None):
        """What the audit's Stripe checks read (leaks A21, A22): the Stripe client's own record of what it sent, every
        set of plans numbers in force since, the server's host names, the account store (its own SQL), today's real date
        and what else went out (the presenter's log, the receipts, every phone's state, read without effects, and what
        connected AIs were shown or sent: ai_replies and the tool results ai_audit kept). None without Stripe."""
        if self.payments is None or self.store is None:
            return None
        if hosts is None:  # the running server's names (server.setup_stripe hands them over), else loopback's
            hosts = self.stripe_hosts() if callable(self.stripe_hosts) else {"localhost", "127.0.0.1", "[::1]"}
        return {"sent": list(self.payments.stripe.sent), "numbers": self.plan_numbers_seen + [dict(self.plan_numbers)],
                "hosts": set(hosts), "db": self.store._db, "lock": self.store._lock, "today": self._real_now()[:10],
                "outputs": [list(self.events), [r.to_dict() for r in self.warden.receipts],
                            [self._phone_view(st, slot, False) for slot, st in self.slots.items()],
                            [r.get("reply") for r in self.ai_replies], [c.get("result") for c in self.ai_calls]]}

    def _ages_audit(self) -> dict:
        """What the audit's dating age check reads (leaks A35): each move of the year in force and each birthday as it
        took effect, by board change (kept in memory, never on the board)."""
        return {"years": list(self.ages_years), "birthdays": list(self.birthday_log)}

    def _birthday_audit(self) -> dict:
        """What the audit's birthday check reads (leaks A28): the account store's connection (its own SQL reads every
        kept account's birthday), and each seated person's birthday, by person."""
        people = {st.person.id: st.birth_date for st in self.slots.values() if st.person is not None and st.birth_date}
        return {"db": self.store._db if self.store is not None else None,
                "lock": self.store._lock if self.store is not None else None, "people": people}

    def _username_audit(self):
        """What the audit's username check reads (leaks A17): the account store's connection, read by its own SQL, and
        whether every username counts (a store in memory: tests and the probe, whose usernames are random canaries) or
        only distinctive ones (a live server's). None without kept accounts (they keep no username)."""
        if self.store is None:
            return None
        return {"db": self.store._db, "lock": self.store._lock, "strict": self.store.memory}

    def _held_store(self):
        """What the audit's board-against-store check of badges reads (leaks A15), or None while the badge book has no
        store yet (then nobody holds a badge)."""
        if self.badges._store is None:
            return None
        people = {st.person_id: self._badge_account(slot, st) for slot, st in self.slots.items()
                  if st.person is not None and self._badge_account(slot, st) is not None}
        return {"db": self.badges.store._db, "lock": self.badges.store._lock, "key": self.badges._key,
                "token_key": self._badge_key, "people": people}

    def _judge_sent(self) -> tuple:
        """For the leak audit (A8): (every request the Matchmaker AI's judge was sent, from the Matchmaker's own
        record, each read against the board as it was when it was built; the requests the model's own record says went
        out since this Matchmaker started, each of which must be one of those; and those requests with the digests of
        every request the Warden's check let through since then, each of which must be one of them). A request the
        Matchmaker before a reset still had going out is left out of both comparisons: its board is gone (it was
        audited with that board). The first comparison stops once the Matchmaker has let old requests go (more than
        hybrid.PAYLOADS_KEPT), since a request the model holds may be one let go; the second never does (the Warden
        keeps every digest)."""
        sent = self.matcher.sent_requests()
        model = getattr(self._judge, "judge", None)
        if not isinstance(model, OpenAIJudge):
            return sent, (), None
        sent_out, dropped, _ = model.kept()  # read together while its thread may be keeping more
        wire = sent_out[max(0, self._wire_from - dropped):]
        before = getattr(self, "_wire_before", set())
        wire = [r for r in wire if not before or json.dumps(r, ensure_ascii=False, sort_keys=True) not in before]
        return sent, ([] if self.matcher.payloads_dropped else wire), (wire, set(self.warden.judge_passed))

    def _embed_sent(self) -> tuple:
        """For the leak audit (A32): the same as _judge_sent, for the embedder, and the texts each request in its own
        record went out as ([(request, texts)]), with two differences. The requests are every one the Matchmaker keeps
        and every one it has let go since the last audit that no audit has had yet (_embed_take), and the embedder's own
        record is compared with them, and with those earlier audits had (_embed_audited, as digests), whatever the
        Matchmaker has let go; only while one was let go before it was taken (_embed_lost) is it not. Lock held: what
        it returns is the audit's from here on (each request it hands over counts as audited)."""
        self._embed_take()
        sent = self.matcher.sent_embeddings()
        if hasattr(self, "_embed_backlog"):
            now = {self._embed_digest(x) for x in sent}
            sent += [x for x in self._embed_backlog if self._embed_digest(x) not in now]
            self._embed_audited |= {self._embed_digest(x["request"]) for x in sent}
            self._embed_read |= {self._embed_digest(x) for x in sent}
            self._embed_backlog = []
        embed = getattr(self._embedder, "judge", None)
        if not isinstance(embed, OpenAIEmbedder):
            return sent, (), None, ()
        sent_out, dropped, inputs = embed.kept()  # read together while its thread may be keeping more
        start = max(0, self._embed_wire_from - dropped)
        before = getattr(self, "_embed_wire_before", set())
        went = [(r, t) for r, t in zip(sent_out[start:], inputs[start:])
                if not before or json.dumps(r, ensure_ascii=False, sort_keys=True) not in before]
        wire = [r for r, _ in went]
        return sent, wire, (wire, set(self.warden.embed_passed)), went

    @staticmethod
    def _embed_digest(value) -> bytes:
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).digest()

    def _embed_take(self) -> None:
        """Lock held: every embedding request the Matchmaker kept since the last call, taken from its record before it
        lets them go (hybrid.PAYLOADS_KEPT; called after every run and when the audit reads), so the audit is handed
        each request once at least, entry by entry, however many go out between two audits: one no audit has had yet
        is held here (_embed_backlog, each kept request, with its labels and board change, once) until the next audit
        has it. One let go before it was taken
        is counted (_embed_lost): then the audit can't compare what went out with what was kept (leaks embed_lost)."""
        m = self.matcher
        if not isinstance(m, LLMMatcher) or not hasattr(self, "_embed_taken"):
            return
        if getattr(self, "_embed_of", None) is not m:  # another Matchmaker's record: read from its start
            self._embed_of, self._embed_taken = m, 0
        start = self._embed_taken - m.embed_dropped
        if start < 0:
            self._embed_lost += -start
            start = 0
        held = {self._embed_digest(x) for x in self._embed_backlog}
        for request, labels, change in zip(m.embed_payloads[start:], m.embed_labels[start:], m.embed_changes[start:]):
            sent = {"request": request, "labels": dict(labels), "board_change": change}
            digest = self._embed_digest(sent)
            if digest not in held and digest not in self._embed_read:
                held.add(digest)
                self._embed_backlog.append(sent)
        self._embed_taken = m.embed_dropped + len(m.embed_payloads)

    def _judge_sent_count(self) -> tuple:
        """How many requests the Matchmaker AI's judge and embedder have been sent, by both records (the audit runs
        again on a new one)."""
        model = getattr(self._judge, "judge", None)
        embed = getattr(self._embedder, "judge", None)
        wire = model.sent_dropped + len(model.sent) if isinstance(model, OpenAIJudge) else 0
        embed_wire = embed.sent_dropped + len(embed.sent) if isinstance(embed, OpenAIEmbedder) else 0
        return (len(self.matcher.payloads) + self.matcher.payloads_dropped, wire,
                len(self.matcher.embed_payloads) + self.matcher.embed_dropped, embed_wire)

    def state(self) -> dict:
        """Every phone (A, B and anyone taken over), each with only its own person's view, and the
        presenter's panel."""
        return {"phones": {s: self.phone_state(s) for s in self.slots}, "room": self.room_state()}
