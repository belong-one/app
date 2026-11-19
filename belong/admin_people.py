"""Belong staff's person tools (SPEC §2, "Plans and the admin panel"; TRUST.md #103 to #106).

Behind a password of their own (BELONG_ADMIN_PASSWORD: at least MIN_PASSWORD characters, not the demo's password), and
only with kept accounts. Without it set the admin panel shows numbers and counts alone, and every person route answers
OFF. With it, staff signed in here can:

  search    part of a username (2 to 20 letters, digits or _), case ignored, _ only ever itself: at most
            ADMIN_SEARCH_MAX usernames back and whether more match. Nothing else about anyone.
  open      one account, by its exact username: the one card DemoSession.admin_person builds and the Warden lets out
            (Warden.exit_admin_person: exactly ADMIN_PERSON_KEYS).
  verify    by hand (DemoSession.staff_verify), and remove verification (remove_verification): through the same
            Warden-checked path as the ID check; the person's own receipts and main chat say so.
  limit     the account's own daily allowance on Free, or back to Free's own (set_own_limit).

Every search, open and action is a receipt in the public log with no content (a search's text is never kept); none
names who used the tools (there is one shared password). Sign-in sessions live only in this process's memory (a token
in a cookie, only its SHA-256 kept here), end after SESSION_IDLE idle or SESSION_MAX at most, at most MAX_SESSIONS at
once (one more is refused, never an eviction), and all end on a restart. Failed sign-ins are capped per connection
address (IPv6 by its /64) and across the server; past either, sign-in pauses for everyone in that window. Searches,
opens and actions are capped per session, and searches and opens per day across every session. Addresses are held in
memory only, never stored or logged.

Plain data in, plain data out: the HTTP routes are server.py's; this module holds the rules and the counts, so the
probe can attack them without a network.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import date

from .usernames import address_bucket

MIN_PASSWORD = 16
OFF = "Person tools are off on this server."
SESSION_IDLE = 30 * 60  # seconds
SESSION_MAX = 8 * 3600
MAX_SESSIONS = 4
FAILS_PER_ADDRESS, FAILS_ADDRESS_WINDOW = 5, 15 * 60
FAILS_ALL, FAILS_ALL_WINDOW = 20, 3600
# action -> ((count, seconds) per session, ...), and per day across every session (None: no daily cap).
PER_SESSION = {"search": ((30, 60), (300, 3600)), "open": ((120, 3600),), "verify": ((30, 3600),),
               "limit": ((60, 3600),)}
PER_DAY = {"search": 1000, "open": 300}
SEARCH = re.compile(r"[A-Za-z0-9_]{2,20}")
USERNAME = re.compile(r"[A-Za-z0-9_]{3,20}")
TOO_MANY_SESSIONS = "Too many staff sessions are open. Sign out elsewhere, or wait 30 minutes."
TOO_MANY_TRIES = "Too many tries. Wait, then try again."
PAUSED_FOR_ALL = "Sign-in is paused for everyone after too many wrong tries. Wait, then try again."
WRONG = "That password isn't right."
SIGN_IN = "Sign in to the person tools first."


class Refused(Exception):
    """A person-tools request refused, with its status code and one plain sentence."""

    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code = code


def configured(environ=None):
    """The admin password when the person tools are on (set, at least MIN_PASSWORD characters, and not the demo's
    password), else None."""
    env = os.environ if environ is None else environ
    given = env.get("BELONG_ADMIN_PASSWORD") or ""
    return given if not why_off(env) else None


def why_off(environ=None) -> str:
    """Why the person tools are off, in words for the server's own output (never the password), or "" when on."""
    env = os.environ if environ is None else environ
    given = env.get("BELONG_ADMIN_PASSWORD") or ""
    if not given:
        return "BELONG_ADMIN_PASSWORD isn't set"
    if len(given) < MIN_PASSWORD:
        return f"BELONG_ADMIN_PASSWORD is shorter than {MIN_PASSWORD} characters"
    if given == (env.get("BELONG_PASSWORD") or ""):
        return "BELONG_ADMIN_PASSWORD is the same as the demo's password"
    return ""


class Staff:
    """The person tools' sign-in sessions and counts, in memory only. Thread-safe."""

    def __init__(self, clock=time.monotonic, today=None):
        self._clock = clock
        self._today = today or (lambda: date.today().isoformat())
        self._key = secrets.token_bytes(32)  # per process: the password compare's key
        self._lock = threading.Lock()
        self._sessions = {}  # SHA-256 of a token -> {"created", "seen", action: deque of times}
        self._fails_by = {}  # address bucket -> deque of failure times
        self._fails_all = deque()
        self._daily = {"day": None}

    # -- signing in --------------------------------------------------------------------------------------------------

    def password_ok(self, given, password) -> bool:
        """Whether the given password is the admin password, compared as keyed hashes of each so passwords of different
        lengths take the same time."""
        if not isinstance(given, str) or not isinstance(password, str) or not password:
            return False
        mac = lambda text: hmac.new(self._key, text.encode("utf-8", "replace"), hashlib.sha256).digest()
        return hmac.compare_digest(mac(given), mac(password))

    def _trim(self, now: float) -> None:
        while self._fails_all and now - self._fails_all[0] >= FAILS_ALL_WINDOW:
            self._fails_all.popleft()
        for bucket in list(self._fails_by):
            times = self._fails_by[bucket]
            while times and now - times[0] >= FAILS_ADDRESS_WINDOW:
                times.popleft()
            if not times:
                del self._fails_by[bucket]
        for sid in list(self._sessions):
            if not self._live(self._sessions[sid], now):
                del self._sessions[sid]

    @staticmethod
    def _live(s: dict, now: float) -> bool:
        return now - s["seen"] < SESSION_IDLE and now - s["created"] < SESSION_MAX

    def sign_in(self, given, password, peer) -> str:
        """A new staff session's token (for its cookie; only its SHA-256 kept), or Refused: tools off (404), sign-in
        paused after too many failures from this address or across the server (429, even with the right password), the
        wrong password (401), or MAX_SESSIONS already open (429)."""
        if not password:
            raise Refused(404, OFF)
        bucket = address_bucket(peer)
        with self._lock:
            now = self._clock()
            self._trim(now)
            if len(self._fails_all) >= FAILS_ALL:
                raise Refused(429, PAUSED_FOR_ALL)
            if len(self._fails_by.get(bucket, ())) >= FAILS_PER_ADDRESS:
                raise Refused(429, TOO_MANY_TRIES)
            if not self.password_ok(given, password):
                self._fails_all.append(now)
                self._fails_by.setdefault(bucket, deque()).append(now)
                raise Refused(401, WRONG)
            if len(self._sessions) >= MAX_SESSIONS:
                raise Refused(429, TOO_MANY_SESSIONS)
            token = secrets.token_urlsafe(32)
            self._sessions[self._sid(token)] = {"created": now, "seen": now}
            return token

    @staticmethod
    def _sid(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def session(self, token):
        """The live session this token is for (its id: the token's SHA-256), touched; else None."""
        if not isinstance(token, str) or not token:
            return None
        sid = self._sid(token)
        with self._lock:
            now = self._clock()
            self._trim(now)
            s = self._sessions.get(sid)
            if s is None:
                return None
            s["seen"] = now
            return sid

    def sign_out(self, token) -> None:
        if isinstance(token, str):
            with self._lock:
                self._sessions.pop(self._sid(token), None)

    def live_sessions(self) -> int:
        with self._lock:
            self._trim(self._clock())
            return len(self._sessions)

    # -- rate limits -------------------------------------------------------------------------------------------------

    def allow(self, sid: str, action: str) -> None:
        """Count one action for this session, or Refused (429) past its caps per session or, for searches and opens,
        per day across every session (reset at midnight server time and on a restart)."""
        with self._lock:
            now = self._clock()
            s = self._sessions.get(sid)
            if s is None or not self._live(s, now):
                raise Refused(401, SIGN_IN)
            times = s.setdefault(action, deque())
            longest = max(seconds for _, seconds in PER_SESSION[action])
            while times and now - times[0] >= longest:
                times.popleft()
            for count, seconds in PER_SESSION[action]:
                if sum(1 for t in times if now - t < seconds) >= count:
                    raise Refused(429, "Too many of those for now. Wait, then try again.")
            day = self._today()
            if self._daily.get("day") != day:
                self._daily = {"day": day}
            cap = PER_DAY.get(action)
            if cap is not None and self._daily.get(action, 0) >= cap:
                raise Refused(429, "That's the most for today across all staff. Try again tomorrow.")
            times.append(now)
            if cap is not None:
                self._daily[action] = self._daily.get(action, 0) + 1


# -- the tools (call with the session's lock held) -----------------------------------------------------------------

def search(session, q) -> dict:
    """Usernames containing this fragment (case ignored, _ only ever itself), at most ADMIN_SEARCH_MAX, and whether more
    match: as the Warden lets it out (exit_admin_search). A receipt with the number of results only."""
    from .warden import ADMIN_SEARCH_MAX
    if not isinstance(q, str) or not SEARCH.fullmatch(q):
        raise Refused(400, "Type at least 2 letters, digits or _.")
    names, more = session.store.search_usernames(q, ADMIN_SEARCH_MAX)
    reply = session.warden.exit_admin_search({"usernames": list(names), "more": bool(more)})
    if reply is None:
        raise Refused(500, "That search can't be shown.")
    session.warden.record_staff("admin_people_search", None, {"results": len(reply["usernames"])})
    _kept(session, {"kind": "search", "reply": reply})
    return reply


def account_of(session, username):
    """The account id with exactly this username (case ignored), or Refused (404)."""
    if not isinstance(username, str) or not USERNAME.fullmatch(username):
        raise Refused(400, "Give a username.")
    account_id = session.store.find_by_username(username.casefold())
    if account_id is None:
        raise Refused(404, "No account has that username.")
    return account_id


def open_card(session, username, receipt: bool = True) -> dict:
    """The account's card, as the Warden lets it out (exit_admin_person), with an admin_people_open receipt (a keyed
    hash of the account inside its commitment). Not on the person's own phone: the public log counts it. receipt False:
    the card again right after an action on it, whose own receipt it already has."""
    account_id = account_of(session, username)
    card = session.warden.exit_admin_person(session.admin_person(account_id))
    if receipt:
        session.warden.record_staff("admin_people_open", session._staff_ref(account_id))
    if card is None:
        raise Refused(500, "That account can't be shown.")
    _kept(session, {"kind": "card", "reply": card})
    return card


def _kept(session, reply: dict) -> None:
    """Every reply let out, for the leak audit (leaks A18): the latest 1,000."""
    session.admin_replies.append(reply)
    del session.admin_replies[:-1000]
