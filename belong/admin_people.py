"""Belong staff's person tools (SPEC §2, "Plans and the admin panel"; TRUST.md #103 to #105 and #126).

Belong staff are accounts marked as staff on the server alone (accounts.AccountStore.set_staff, only through
python3 -m belong staff), signed in like any account (a password, Google or a passkey). Nobody marks themselves: no web
route, no setting and no field of any request writes the mark, and it is never shown to anyone. The staff page and its
routes (server.py, /staff) answer only a live session of a staff account, read from the store on every request, made at
most SESSION_MAX ago and, once it has used the tools, within SESSION_IDLE of its last use; anyone else gets exactly the
answer an unknown address gets. With kept accounts only. Staff can:

  search    part of a username (2 to 20 letters, digits or _), case ignored, _ only ever itself: at most
            ADMIN_SEARCH_MAX usernames back and whether more match. Nothing else about anyone.
  open      one account, by its exact username: the one card DemoSession.admin_person builds and the Warden lets out
            (Warden.exit_admin_person: exactly ADMIN_PERSON_KEYS).
  verify    by hand (DemoSession.staff_verify), and remove verification (remove_verification): through the same
            Warden-checked path as the ID check; the person's own receipts and main chat say so (only while text
            messages and the ID check are on).
  limit     the account's own daily allowance on Free, or back to Free's own (set_own_limit).

Every search, open and action is a receipt in the public log with no content (a search's text is never kept), naming
no staff account. Searches, opens and actions are capped per staff account, and searches and opens per day across all
staff. What this module keeps is in memory only: a keyed hash of each staff account (never its id) with its counts, and
when each staff session last acted.

Plain data in, plain data out: the HTTP routes are server.py's; this module holds the rules and the counts, so the
probe can attack them without a network.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from datetime import date

SESSION_IDLE = 30 * 60  # seconds
SESSION_MAX = 8 * 3600
# action -> ((count, seconds) per staff account, ...), and per day across all staff (None: no daily cap).
PER_SESSION = {"search": ((30, 60), (300, 3600)), "open": ((120, 3600),), "verify": ((30, 3600),),
               "limit": ((60, 3600),), "numbers": ((60, 3600),), "badges": ((60, 3600),), "banned": ((60, 3600),)}
PER_DAY = {"search": 1000, "open": 300}
SEARCH = re.compile(r"[A-Za-z0-9_]{2,20}")
USERNAME = re.compile(r"[A-Za-z0-9_]{3,20}")


class Refused(Exception):
    """A person-tools request refused, with its status code and one plain sentence."""

    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code = code


class Staff:
    """Staff sessions' last use and staff accounts' counts, in memory only. Thread-safe."""

    def __init__(self, clock=time.monotonic, today=None):
        self._clock = clock
        self._today = today or (lambda: date.today().isoformat())
        self._key = secrets.token_bytes(32)  # per process: what a staff account is counted under
        self._lock = threading.Lock()
        self._seen = {}  # SHA-256 of a session token -> when it last used the tools (monotonic)
        self._counts = {}  # keyed hash of a staff account -> {action: deque of times}
        self._daily = {"day": None}

    def _who(self, account_id: str) -> str:
        return hmac.new(self._key, str(account_id).encode(), hashlib.sha256).hexdigest()

    def fresh(self, token_hash: str, made_seconds_ago: float) -> bool:
        """May this staff session use the tools now: made less than SESSION_MAX ago, and, if it has used them, last
        within SESSION_IDLE. Counted as a use when it may."""
        with self._lock:
            now = self._clock()
            for k in [k for k, t in self._seen.items() if now - t >= SESSION_MAX]:
                del self._seen[k]
            if not 0 <= made_seconds_ago < SESSION_MAX:
                return False
            last = self._seen.get(token_hash)
            if last is not None and now - last >= SESSION_IDLE:
                return False
            self._seen[token_hash] = now
            return True

    def forget(self, token_hash: str) -> None:
        with self._lock:
            self._seen.pop(token_hash, None)

    def allow(self, account_id: str, action: str) -> None:
        """Count one action for this staff account, or Refused (429) past its caps or, for searches and opens, past the
        day's cap across all staff (reset at midnight server time and on a restart)."""
        with self._lock:
            now = self._clock()
            caps = PER_SESSION.get(action, ((60, 3600),))
            mine = self._counts.setdefault(self._who(account_id), {})
            times = mine.setdefault(action, deque())
            longest = max(seconds for _, seconds in caps)
            while times and now - times[0] >= longest:
                times.popleft()
            for count, seconds in caps:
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
