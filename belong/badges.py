"""Private badges (SPEC §2, "Badges"): kept in the account store, issued by Verified accounts. OPEN SOURCE.

A private badge is something an organization, group or developer issues and a person holds: it says what they are, and
a listing can ask for it ("holders only", SPEC §5). Everything about a badge lives here, in the same SQLite database as
the accounts (accounts.AccountStore: the folder 0700, the files 0600, deleted rows overwritten, the write-ahead log
emptied after every delete):

  badges         its number (random, 7 digits, never reused: a deleted badge leaves a row with only its number), its
                 name, short description and the organization name its issuer typed (never the issuer's own first
                 name), its version (one more on each edit), its status, its days, and the latest floored holder count
                 (one snapshot a day, no history). Its issuer only as a keyed hash of their account id.
  badge_invites  an invite's random id (the issuer's handle), the issuer's own label for it, its terms (single use, a
                 use limit, an expiry day, switched on or off) and how many times it was used; its code only as a keyed
                 hash (a 10-symbol code could be guessed offline from a plain hash).
  badge_holdings who holds it, only as a keyed hash of the badge number and their account id, so a copy of the database
                 can't join a holding to an account, or one person's badges to each other; the invite they used; its
                 state; the wording they agreed to (version); the day it went live.

Holding changes never take effect when they happen (SPEC §2, "Badges"): accepting, leaving and confirming new wording are
applied every TICK_MINUTES (tick), and an issuer's removals, ends, end dates and edits once a day at DAILY_HOUR UTC
(daily), so neither the public log nor anyone's matches tell when a person accepted or left. Belong revoking a whole
badge applies at once. What reaches the Marketboard is never a badge: only an opaque token per badge (token), made with a
key each session holds alone, on Person.held, put there by the Warden in its own batches (Warden.held_changed).

An issuer gets counts, never people: floored (floor_count) from the daily snapshot. Belong never tells an issuer which
account holds its badge. Store-less sessions (tests, the connector) keep the same tables in memory.

Standard library only (and accounts.py, schema.py).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
import unicodedata
from datetime import datetime, timedelta

from .accounts import AccountStore
from .banned import problems as banned_problems
from .banned import folded  # the look-alike reading the trust words use (kept under this name for badges)
from .schema import contact_problems, text_problems, vouching_problems

BANNED_WORDING = "that wording isn't allowed"  # a slur or hate number in a badge's text, never which

NAME_MAX = 40
DESCRIPTION_MAX = 200
ISSUER_NAME_MAX = 60
LABEL_MAX = 40
BADGES_PER_ISSUER = 100
INVITES_PER_BADGE = 200
EDITS_PER_MONTH = 3
TICK_MINUTES = 15
DAILY_HOUR = 4  # UTC: the daily update (issuer actions), then the count snapshot
NOTICE_DAYS = 30  # how long a holder's notice of a badge no longer held is kept for them
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O or U
CODE_LENGTH = 10  # 50 bits
NUMBER_DIGITS = 7
STATUSES = ("live", "ended", "revoked", "seeded", "deleted")
STATES = ("pending", "live", "paused", "leaving", "removing")
TOKEN = re.compile(r"b[0-9a-f]{16}")
ATTEMPTS_PER_HOUR = 10  # failed codes per account in an hour
ATTEMPTS_PER_ADDRESS = 30  # failed codes per connection address in an hour


def token(key: bytes, number: int) -> str:
    """The board token of a badge for one session: opaque, the same for every holder, nothing of the badge in it."""
    return "b" + hmac.new(key, f"badge|{int(number)}".encode(), hashlib.sha256).hexdigest()[:16]


def floor_count(n: int) -> str:
    """A holder or use count as an issuer sees it: "Fewer than 5", then down to a multiple of 5 below 100, of 10 below
    1000, of 100 above. So a count never moves by one person."""
    n = max(0, int(n))
    if n < 5:
        return "Fewer than 5"
    step = 5 if n < 100 else 10 if n < 1000 else 100
    return f"{n - n % step}+"


# The words that would make a badge look like Belong, the Warden or the ID check speaks for it, each read as a whole word
# after folding (folded): look-alike letters and digits, marks and widths read as the letters they stand for. The
# longer ones are also refused anywhere inside the text with spaces and punctuation taken out ("Bel ong team").
TRUST_WORDS = ("belong", "warden", "verified", "official", "identity", "kyc", "id")
_INSIDE_MIN = 6
_FOLDED_WORDS = {folded(w): w for w in TRUST_WORDS}


def badge_text_problems(text, limit: int, check_words: bool = True) -> list:
    """What an issuer writes (a badge's name, description, issuer name, an invite's label): plain short text with no
    contact details (schema.text_problems), no claim the ID check vouches for it (schema.vouching_problems), and none of
    the trust words however they are spelled. No person-name rule: a badge may carry a real company's name. check_words: also
    no slur or hate number (banned.problems, "badge": what others are shown; an invite's label is the issuer's own and
    isn't checked), said only as BANNED_WORDING, never repeating the text."""
    out = text_problems(text, limit)
    if out:
        return out
    if check_words and banned_problems(text, "badge"):
        out.append(BANNED_WORDING)
    out += vouching_problems(text)
    f = folded(text)
    words = set(re.findall(r"\w+", f))
    joined = "".join(re.findall(r"\w+", f))
    bad = [w for fw, w in _FOLDED_WORDS.items() if fw in words or (len(fw) >= _INSIDE_MIN and fw in joined)]
    if bad:
        out.append(f"{text!r} would look like Belong, the Warden or the ID check speaks for it")
    return out


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(text):
    """A typed or linked invite code in its one form (10 symbols of CODE_ALPHABET), or None: case, spaces and hyphens
    don't matter, and I, L and O read as 1, 1 and 0."""
    if not isinstance(text, str) or len(text) > 40:
        return None
    t = re.sub(r"[\s-]", "", text).upper().translate(str.maketrans({"I": "1", "L": "1", "O": "0"}))
    return t if len(t) == CODE_LENGTH and all(c in CODE_ALPHABET for c in t) else None


def shown_code(code: str) -> str:
    return f"{code[:5]}-{code[5:]}"


def code_hash(key: bytes, code: str) -> str:
    return hmac.new(key, f"invite|{code}".encode(), hashlib.sha256).hexdigest()


def seeded_holder(seed_key: bytes, person_id: str, share: int) -> bool:
    """Does a simulated person hold the demo's seeded badge: a keyed draw, one in `share`, that takes nothing from the
    simulation's own random numbers."""
    return int(hmac.new(seed_key, f"held|{person_id}".encode(), hashlib.sha256).hexdigest()[:8], 16) % share == 0


# The demo's seeded badge (SPEC §2, "Badges"): one per database, with no issuer account, held by about one simulated
# person in SEEDED_SHARE (from SEEDED_SINCE_DAYS before the board starts, so they are settled holders) so the presenter
# can show a holders-only listing matching. Its board token is made with a key derived from the simulation's seed, so
# the simulated people's records, and runs, come out the same whatever number the badge was given.
SEEDED_SHARE = 8
SEEDED_SINCE_DAYS = 30


def seed_key(seed) -> bytes:
    """The key the demo's seeded badge's board token and its simulated holders are drawn with, from the seed alone."""
    return hashlib.sha256(f"demo-badge|{seed}".encode()).digest()


def seeded_token(key: bytes) -> str:
    """The seeded badge's board token: opaque, the same shape as any badge's (token)."""
    return "b" + hmac.new(key, b"badge|seeded", hashlib.sha256).hexdigest()[:16]


def seeded_held(key: bytes, person_id: str, today: str) -> tuple:
    """Person.held for a simulated person: the seeded badge, from SEEDED_SINCE_DAYS before today, if the keyed draw
    (seeded_holder) gives it to them; else nothing."""
    if not seeded_holder(key, person_id, SEEDED_SHARE):
        return ()
    since = (datetime.fromisoformat(str(today)[:10]) - timedelta(days=SEEDED_SINCE_DAYS)).date().isoformat()
    return ((seeded_token(key), since),)


class Attempts:
    """Failed invite codes, in memory only (never stored): at most ATTEMPTS_PER_HOUR per account and
    ATTEMPTS_PER_ADDRESS per connection address in an hour; past either, a code isn't even looked up."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._failed: dict = {}

    def _recent(self, key) -> list:
        now = self._clock()
        kept = [t for t in self._failed.get(key, []) if now - t < 3600]
        self._failed[key] = kept
        return kept

    def allow(self, account, address=None) -> bool:
        return len(self._recent(("a", account))) < ATTEMPTS_PER_HOUR and \
            (address is None or len(self._recent(("c", address))) < ATTEMPTS_PER_ADDRESS)

    def failed(self, account, address=None) -> None:
        for key in (("a", account),) + ((("c", address),) if address is not None else ()):
            self._recent(key).append(self._clock())


def invite_open(i: dict, today: str) -> bool:
    """An invite's terms, for one that matched a code: switched on, its badge live (or the demo's seeded one) with no end
    day reached, not expired, its uses under its limit."""
    return bool(i["enabled"]) and i["b_status"] in ("live", "seeded") and not (i["b_ends"] and i["b_ends"] <= today) \
        and not (i["expires_on"] and i["expires_on"] <= today) \
        and (i["use_limit"] is None or i["uses"] < i["use_limit"])


def issued_by(badge_issuer, account_issuer_key: str) -> bool:
    """Is this account the badge's issuer (keyed hashes compared): then it can't hold it."""
    return badge_issuer is not None and hmac.compare_digest(badge_issuer, account_issuer_key)


class BadgeError(ValueError):
    """A badge action refused, in words for the person."""


NO_SUCH_BADGE = "No such badge."
CODE_FAILS = "That code doesn't work."


def _day(now) -> str:
    return str(now)[:10]


def _day_before(day: str, days: int) -> str:
    return (datetime.fromisoformat(day) - timedelta(days=days)).date().isoformat()


class BadgeBook:
    """The badges, invites and holdings of one account store (or of a store in memory, without one). Accounts are named
    by their id as the caller holds it (an account id, or "s|" + a person id without a store); only keyed hashes of it
    are written. Lock order: the session's lock, then the store's, never the reverse."""

    def __init__(self, store: AccountStore = None, key: bytes = None):
        self._store, self._own = store, store is None  # without a store, one in memory, made when first needed
        self._key = key if isinstance(key, bytes) and len(key) >= 32 else secrets.token_bytes(32)
        self.attempts = Attempts()

    @property
    def store(self) -> AccountStore:
        if self._store is None:
            self._store = AccountStore(":memory:")
        return self._store

    def close(self) -> None:
        """Close the store in memory this book made for itself (never a store it was given)."""
        if self._own and self._store is not None:
            self._store.close()
            self._store = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    # -- keyed hashes ------------------------------------------------------------------------------------------------

    def _h(self, *parts) -> str:
        return hmac.new(self._key, "|".join(str(p) for p in parts).encode(), hashlib.sha256).hexdigest()

    def issuer_key(self, account: str) -> str:
        return self._h("issuer", account)

    def holder_key(self, number: int, account: str) -> str:
        return self._h("holder", int(number), account)

    # -- the store ---------------------------------------------------------------------------------------------------

    def _rows(self, sql: str, args=()) -> list:
        with self.store._lock:
            return [dict(r) for r in self.store._db.execute(sql, args)]

    def _tx(self, fn, delete: bool = False):
        """fn(db) inside one write transaction on the store's lock; the write-ahead log emptied after a delete."""
        with self.store._lock:
            db = self.store._db
            db.execute("BEGIN IMMEDIATE")
            try:
                out = fn(db)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
            if delete:
                self.store._checkpoint()
            else:
                self.store._private()
            return out

    def _badge(self, number):
        if not isinstance(number, int) or isinstance(number, bool):
            return None
        rows = self._rows("SELECT * FROM badges WHERE number=?", (number,))
        return rows[0] if rows else None

    def _owned(self, issuer: str, number, now=None) -> dict:
        """The issuer's own badge, or BadgeError "No such badge." (another's and a missing one read the same). With now:
        an action that needs it live, its end day not come."""
        b = self._badge(number)
        if b is None or b["issuer_key"] is None or not hmac.compare_digest(b["issuer_key"], self.issuer_key(issuer)):
            raise BadgeError(NO_SUCH_BADGE)
        if now is not None and (b["status"] != "live" or (b["ends_on"] and b["ends_on"] <= _day(now))):
            raise BadgeError("That badge has ended.")
        return b

    def _texts(self, name, description, issuer_name) -> None:
        for text, limit, what in ((name, NAME_MAX, "name"), (description, DESCRIPTION_MAX, "description"),
                                  (issuer_name, ISSUER_NAME_MAX, "issuer name")):
            problems = badge_text_problems(text, limit)
            if problems:
                raise BadgeError(f"The badge's {what} can't be used: {problems[0]}.")

    @staticmethod
    def _end_day(ends_on, now):
        if ends_on in (None, ""):
            return None
        try:
            day = datetime.fromisoformat(str(ends_on)).date().isoformat()
        except ValueError:
            raise BadgeError("An end date is a day, like 2027-06-30.")
        if day <= _day(now):
            raise BadgeError("An end date is a day after today.")
        return day

    # -- the issuer's badges ------------------------------------------------------------------------------------------

    def create(self, issuer: str, name, description, issuer_name, now, ends_on=None) -> int:
        """A new live badge of this issuer's: its number."""
        self._texts(name, description, issuer_name)
        end = self._end_day(ends_on, now)
        ik = self.issuer_key(issuer)

        def make(db):
            if db.execute("SELECT COUNT(*) FROM badges WHERE issuer_key=?", (ik,)).fetchone()[0] >= BADGES_PER_ISSUER:
                raise BadgeError(f"At most {BADGES_PER_ISSUER} badges per issuer.")
            while True:
                number = secrets.randbelow(9 * 10 ** (NUMBER_DIGITS - 1)) + 10 ** (NUMBER_DIGITS - 1)
                if db.execute("SELECT 1 FROM badges WHERE number=?", (number,)).fetchone() is None:
                    break
            db.execute("INSERT INTO badges(number, issuer_key, name, description, issuer_name, version, status, "
                       "created_on, ends_on) VALUES (?, ?, ?, ?, ?, 1, 'live', ?, ?)",
                       (number, ik, name, description, issuer_name, _day(now), end))
            return number
        return self._tx(make)

    def edit(self, issuer: str, number, now, name=None, description=None, issuer_name=None) -> None:
        """New wording (any of the three): a new version at once, at most EDITS_PER_MONTH a month; every holding of the
        old wording pauses at the next daily update until its holder confirms the new one (confirm)."""
        b = self._owned(issuer, number, now)
        new = (b["name"] if name is None else name, b["description"] if description is None else description,
               b["issuer_name"] if issuer_name is None else issuer_name)
        self._texts(*new)
        if new == (b["name"], b["description"], b["issuer_name"]):
            return
        month = _day(now)[:7]
        edits = b["edits"] if b["edits_month"] == month else 0
        if edits >= EDITS_PER_MONTH:
            raise BadgeError(f"A badge can be edited at most {EDITS_PER_MONTH} times a month.")
        self._tx(lambda db: db.execute(
            "UPDATE badges SET name=?, description=?, issuer_name=?, version=version+1, edits_month=?, edits=? "
            "WHERE number=?", (*new, month, edits + 1, number)))

    def end(self, issuer: str, number, now) -> None:
        """End a badge: it takes no new holders now, and its holdings and invites go at the next daily update."""
        self._owned(issuer, number, now)
        self._tx(lambda db: db.execute("UPDATE badges SET ends_on=? WHERE number=?", (_day(now), number)))

    @staticmethod
    def _notice(db, how: str, day: str, where: str, args: tuple) -> None:
        """Before holdings are deleted: a notice kept for each of their holders, under the holding's own keyed hash (so
        it reaches them at their next sign-in, after a restart too), naming the badge and how it ended, never anyone
        else. Read by notices_of; gone after NOTICE_DAYS or with the account."""
        db.execute("INSERT INTO badge_notices(badge, holder_key, name, how, day) SELECT h.badge, h.holder_key, b.name, "
                   f"?, ? FROM badge_holdings h JOIN badges b ON b.number=h.badge WHERE {where}", (how, day, *args))

    def revoke(self, number, now) -> bool:
        """Belong removes a whole badge (the admin panel), at once: its holdings and invites deleted, the row kept as
        revoked. Whether there was a badge to revoke. Holders keep their accounts."""
        b = self._badge(number)
        if b is None or b["status"] not in ("live", "seeded"):
            return False

        def gone(db):
            self._notice(db, "removed by Belong", _day(now), "h.badge=?", (number,))
            db.execute("DELETE FROM badge_holdings WHERE badge=?", (number,))
            db.execute("DELETE FROM badge_invites WHERE badge=?", (number,))
            db.execute("UPDATE badges SET status='revoked', ended_on=? WHERE number=?", (_day(now), number))
        self._tx(gone, delete=True)
        return True

    def end_all_of(self, issuer: str, now) -> int:
        """An issuer's account is deleted: every badge of theirs ends at once (holdings and invites deleted) and its row
        keeps only its number (status deleted), so a number is never given again. How many badges."""
        ik = self.issuer_key(issuer)

        def gone(db):
            numbers = [r[0] for r in db.execute("SELECT number FROM badges WHERE issuer_key=?", (ik,))]
            for n in numbers:
                self._notice(db, "ended by its issuer", _day(now), "h.badge=?", (n,))
                db.execute("DELETE FROM badge_holdings WHERE badge=?", (n,))
                db.execute("DELETE FROM badge_invites WHERE badge=?", (n,))
                db.execute("UPDATE badges SET issuer_key=NULL, name='', description='', issuer_name='', "
                           "status='deleted', holders_text=NULL, ended_on=? WHERE number=?", (_day(now), n))
            return len(numbers)
        return self._tx(gone, delete=True)

    def issues_live(self, issuer: str) -> bool:
        """Does this account issue a badge that hasn't ended or been revoked (its holders would lose it with the
        account)?"""
        return bool(self._rows("SELECT number FROM badges WHERE issuer_key=? AND status='live' LIMIT 1",
                               (self.issuer_key(issuer),)))

    def badges_of(self, issuer: str) -> list:
        """The issuer's own badges and invites, for the dashboard: counts only as the daily snapshot floored them."""
        ik = self.issuer_key(issuer)
        out = []
        for b in self._rows("SELECT * FROM badges WHERE issuer_key=? ORDER BY created_on, number", (ik,)):
            invites = self._rows("SELECT id, label, use_limit, expires_on, enabled, uses_text FROM badge_invites "
                                 "WHERE badge=? ORDER BY created_on, id", (b["number"],))
            out.append({"number": b["number"], "name": b["name"], "description": b["description"],
                        "issuer_name": b["issuer_name"], "status": b["status"], "ends_on": b["ends_on"],
                        "holders": b["holders_text"] or "Fewer than 5", "counts_day": b["counts_day"],
                        "invites": [{"id": i["id"], "label": i["label"], "single_use": i["use_limit"] == 1,
                                     "use_limit": i["use_limit"], "expires_on": i["expires_on"],
                                     "enabled": bool(i["enabled"]),
                                     "uses": i["uses_text"] or ("Not used yet" if i["use_limit"] == 1
                                                                else "Fewer than 5")} for i in invites]})
        return out

    # -- invites -----------------------------------------------------------------------------------------------------

    def invite_new(self, issuer: str, number, label, now, single_use: bool = False, use_limit=None,
                   expires_on=None) -> tuple:
        """A new invite for one of the issuer's badges: (its id, its code), the code given once and kept only as a keyed
        hash."""
        self._owned(issuer, number, now)
        label = label.strip() if isinstance(label, str) else label
        if label:  # the memo is optional: without one the invite is named by its place, "Invite 3"
            problems = badge_text_problems(label, LABEL_MAX, check_words=False)
            if problems:
                raise BadgeError(f"The invite's memo can't be used: {problems[0]}.")
        elif label not in (None, ""):
            raise BadgeError("The invite's memo can't be used.")
        limit = 1 if single_use is True else use_limit
        if limit is not None and not (isinstance(limit, int) and not isinstance(limit, bool) and 1 <= limit <= 100_000):
            raise BadgeError("A use limit is a whole number from 1.")
        expires = self._end_day(expires_on, now)
        code = new_code()

        def make(db):
            made = db.execute("SELECT COUNT(*) FROM badge_invites WHERE badge=?", (number,)).fetchone()[0]
            if made >= INVITES_PER_BADGE:
                raise BadgeError(f"At most {INVITES_PER_BADGE} invites per badge.")
            iid = secrets.token_hex(8)
            db.execute("INSERT INTO badge_invites(id, badge, label, code_hash, use_limit, expires_on, enabled, "
                       "created_on) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                       (iid, number, label or f"Invite {made + 1}", code_hash(self._key, code), limit, expires, _day(now)))
            return iid
        return self._tx(make), code

    def _invite(self, number, invite) -> dict:
        rows = self._rows("SELECT * FROM badge_invites WHERE id=? AND badge=?", (str(invite), number))
        if not rows:
            raise BadgeError("No such invite.")
        return rows[0]

    def invite_enable(self, issuer: str, number, invite, on: bool, now) -> None:
        self._owned(issuer, number, now)
        self._invite(number, invite)
        self._tx(lambda db: db.execute("UPDATE badge_invites SET enabled=? WHERE id=?", (int(on is True), invite)))

    def invite_replace(self, issuer: str, number, invite, now) -> str:
        """A new code for an invite (the old one stops working at once): the new code, given once."""
        self._owned(issuer, number, now)
        self._invite(number, invite)
        code = new_code()
        self._tx(lambda db: db.execute("UPDATE badge_invites SET code_hash=? WHERE id=?",
                                       (code_hash(self._key, code), invite)))
        return code

    def remove_by_invite(self, issuer: str, number, invite, now) -> None:
        """Remove whoever holds the badge through this invite (a single-use invite stands for one person): at the next
        daily update. The reply never says how many."""
        self._owned(issuer, number)
        self._invite(number, invite)
        self._tx(lambda db: db.execute("UPDATE badge_holdings SET state='removing' WHERE badge=? AND invite=? "
                                       "AND state!='removing'", (number, invite)))

    def _usable(self, code, now):
        """The invite and its badge for a code that works now, or None: the code's form, its keyed hash, switched on,
        the badge live (or the demo's seeded one) with no end day reached, not expired, uses under its limit."""
        code = normalize_code(code)
        if code is None:
            return None
        rows = self._rows("SELECT i.*, b.status AS b_status, b.ends_on AS b_ends, b.issuer_key AS b_issuer, "
                          "b.version AS b_version, b.name AS b_name, b.description AS b_description, "
                          "b.issuer_name AS b_issuer_name FROM badge_invites i JOIN badges b ON b.number=i.badge "
                          "WHERE i.code_hash=?", (code_hash(self._key, code),))
        if not rows:
            return None
        return rows[0] if invite_open(rows[0], _day(now)) else None

    def preview(self, code, account: str, now, address=None) -> dict:
        """What the accept screen shows for a code: the badge's number, name, issuer name and description. BadgeError
        "That code doesn't work." for every failure, each one counted (Attempts); past the cap, the same words without
        a lookup."""
        if not self.attempts.allow(account, address):
            raise BadgeError(CODE_FAILS)
        i = self._usable(code, now)
        if i is None:
            self.attempts.failed(account, address)
            raise BadgeError(CODE_FAILS)
        return {"number": i["badge"], "name": i["b_name"], "issuer_name": i["b_issuer_name"],
                "description": i["b_description"]}

    def accept(self, code, account: str, now, address=None) -> int:
        """Accept the badge a code offers: a pending holding (it counts from the next tick) and one more use of the
        invite, in one transaction. Its number. Never the issuer's own account; never twice."""
        if not self.attempts.allow(account, address):
            raise BadgeError(CODE_FAILS)
        i = self._usable(code, now)
        if i is None:
            self.attempts.failed(account, address)
            raise BadgeError(CODE_FAILS)
        if issued_by(i["b_issuer"], self.issuer_key(account)):
            raise BadgeError("You issued this badge, so you can't hold it.")
        number, hk = i["badge"], self.holder_key(i["badge"], account)

        def take(db):
            if db.execute("SELECT 1 FROM badge_holdings WHERE badge=? AND holder_key=?", (number, hk)).fetchone():
                raise BadgeError("You already hold this badge.")
            cur = db.execute("UPDATE badge_invites SET uses=uses+1 WHERE id=? AND (use_limit IS NULL OR uses<use_limit)",
                             (i["id"],))
            if cur.rowcount != 1:
                raise BadgeError(CODE_FAILS)
            db.execute("INSERT INTO badge_holdings(badge, holder_key, invite, state, version) VALUES (?, ?, ?, "
                       "'pending', ?)", (number, hk, i["id"], i["b_version"]))
        self._tx(take)
        return number

    # -- the holder's own --------------------------------------------------------------------------------------------

    def _holding(self, number, account: str):
        if not isinstance(number, int) or isinstance(number, bool):
            return None
        rows = self._rows("SELECT * FROM badge_holdings WHERE badge=? AND holder_key=?",
                          (number, self.holder_key(number, account)))
        return rows[0] if rows else None

    def leave(self, number, account: str) -> None:
        """The holder leaves: their holding goes at the next tick."""
        if self._holding(number, account) is None:
            raise BadgeError(NO_SUCH_BADGE)
        self._tx(lambda db: db.execute("UPDATE badge_holdings SET state='leaving' WHERE badge=? AND holder_key=? AND "
                                       "state!='removing'", (number, self.holder_key(number, account))))

    def confirm(self, number, account: str) -> None:
        """The holder keeps a badge whose issuer changed its wording: their holding agrees to the wording as it is now
        and counts again from the next tick."""
        h, b = self._holding(number, account), self._badge(number)
        if h is None or b is None or h["state"] != "paused":
            raise BadgeError(NO_SUCH_BADGE)
        self._tx(lambda db: db.execute("UPDATE badge_holdings SET state='pending', version=? WHERE badge=? AND "
                                       "holder_key=?", (b["version"], number, h["holder_key"])))

    def holdings_of(self, account: str) -> list:
        """This account's own holdings, for its own phone only: number, name, issuer name, description and state
        ("pending", "live", "paused" or "leaving"; one being removed reads as live until it goes)."""
        out = []
        for b in self._rows("SELECT * FROM badges WHERE status IN ('live', 'seeded') ORDER BY number"):
            h = self._holding(b["number"], account)
            if h is None:
                continue
            state = "live" if h["state"] == "removing" else h["state"]
            out.append({"number": b["number"], "name": b["name"], "issuer_name": b["issuer_name"],
                        "description": b["description"], "state": state, "version": h["version"]})
        return out

    def notices_of(self, account: str) -> list:
        """This account's own notices of badges it no longer holds, oldest first: [{number, name, how, day}]. For its
        own phone only."""
        out = []
        for (n,) in [(r["number"],) for r in self._rows("SELECT number FROM badges")]:
            out += [({"number": n, "name": r["name"], "how": r["how"], "day": r["day"]}, r["rowid"]) for r in self._rows(
                "SELECT name, how, day, rowid FROM badge_notices WHERE badge=? AND holder_key=?",
                (n, self.holder_key(n, account)))]
        return [x for x, _ in sorted(out, key=lambda e: (e[0]["day"], e[1]))]  # in the order they were written

    def held_by(self, account: str) -> list:
        """The badges this account holds now and that count for matching: [(number, the day it went live)]: holdings
        that went live at a batch, until the batch that deletes them (being left counts until the next tick, being
        removed until the daily update)."""
        out = []
        for b in self._rows("SELECT number, version FROM badges WHERE status IN ('live', 'seeded') ORDER BY number"):
            h = self._holding(b["number"], account)
            if h is not None and h["state"] in ("live", "removing", "leaving") and h["held_on"]:
                out.append((b["number"], h["held_on"]))
        return out

    def forget_holder(self, account: str) -> int:
        """An account is deleted: every holding of it, gone at once (overwritten). How many."""
        numbers = [r["number"] for r in self._rows("SELECT number FROM badges")]
        keys = [(n, self.holder_key(n, account)) for n in numbers]

        def gone(db):
            db.executemany("DELETE FROM badge_notices WHERE badge=? AND holder_key=?", keys)
            return sum(db.execute("DELETE FROM badge_holdings WHERE badge=? AND holder_key=?", k).rowcount for k in keys)
        return self._tx(gone, delete=True)

    # -- the batches -------------------------------------------------------------------------------------------------

    def tick(self, now, day: str = None) -> None:
        """Every TICK_MINUTES (real time): accepted and confirmed holdings go live (from `day`, or today), and holdings
        their holders left are deleted."""
        live_from = day or _day(now)

        def run(db):
            db.execute("UPDATE badge_holdings SET state='live', held_on=COALESCE(held_on, ?) WHERE state='pending'",
                       (live_from,))
            self._notice(db, "you left", _day(now), "h.state='leaving'", ())
            db.execute("DELETE FROM badge_holdings WHERE state='leaving'")
        self._tx(run, delete=True)

    def daily(self, now) -> None:
        """Once a day at DAILY_HOUR UTC: the issuers' removals by invite, badges whose end day has come (their holdings
        and invites deleted, the row kept as ended), holdings of an older wording paused until confirmed; then the
        floored count snapshot (only the latest kept)."""
        today = _day(now)

        def run(db):
            # The day it ran, kept with the badges, so a restart or a reset never runs it again the same day.
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('badge_daily_on', ?)", (today,))
            db.execute("DELETE FROM badge_notices WHERE day<?", (_day_before(today, NOTICE_DAYS),))
            self._notice(db, "removed by its issuer", today, "h.state='removing'", ())
            db.execute("DELETE FROM badge_holdings WHERE state='removing'")
            for (n,) in db.execute("SELECT number FROM badges WHERE status='live' AND ends_on IS NOT NULL AND "
                                   "ends_on<=?", (today,)).fetchall():
                self._notice(db, "ended by its issuer", today, "h.badge=?", (n,))
                db.execute("DELETE FROM badge_holdings WHERE badge=?", (n,))
                db.execute("DELETE FROM badge_invites WHERE badge=?", (n,))
                db.execute("UPDATE badges SET status='ended', ended_on=? WHERE number=?", (today, n))
            db.execute("UPDATE badge_holdings SET state='paused' WHERE state IN ('live', 'pending') AND version < "
                       "(SELECT version FROM badges WHERE number=badge_holdings.badge)")
            for (n,) in db.execute("SELECT number FROM badges WHERE status IN ('live', 'seeded')").fetchall():
                held = db.execute("SELECT COUNT(*) FROM badge_holdings WHERE badge=? AND state IN ('live', 'paused')",
                                  (n,)).fetchone()[0]
                db.execute("UPDATE badges SET holders_text=?, counts_day=? WHERE number=?", (floor_count(held), today, n))
            for row in db.execute("SELECT id, use_limit, uses FROM badge_invites").fetchall():
                text = ("Used" if row[2] else "Not used yet") if row[1] == 1 else floor_count(row[2])
                db.execute("UPDATE badge_invites SET uses_text=? WHERE id=?", (text, row[0]))
        self._tx(run, delete=True)

    def last_daily(self):
        """The day the daily update last ran on this store, or None."""
        rows = self._rows("SELECT value FROM meta WHERE key='badge_daily_on'")
        return rows[0]["value"] if rows else None

    @staticmethod
    def daily_due(last_day, now) -> bool:
        """Is the daily update due: not yet run today and past DAILY_HOUR UTC."""
        t = datetime.fromisoformat(str(now).rstrip("Z"))
        return last_day != t.date().isoformat() and t.hour >= DAILY_HOUR

    @staticmethod
    def tick_due(last, now) -> bool:
        t = datetime.fromisoformat(str(now).rstrip("Z"))
        return last is None or t - datetime.fromisoformat(str(last).rstrip("Z")) >= timedelta(minutes=TICK_MINUTES)

    # -- Belong's own --------------------------------------------------------------------------------------------------

    def numbers(self) -> list:
        """Every live or seeded badge's number (the session's token map)."""
        return [r["number"] for r in self._rows("SELECT number FROM badges WHERE status IN ('live', 'seeded')")]

    def find(self, number):
        """For Belong's admin panel: a live (or seeded) badge's number, name and issuer name (what anyone it was offered
        to saw), or None. Never its holders."""
        b = self._badge(number)
        if b is None or b["status"] not in ("live", "seeded"):
            return None
        return {"number": b["number"], "name": b["name"], "issuer_name": b["issuer_name"], "status": b["status"]}

    def seed_demo(self, name: str, description: str, issuer_name: str, now):
        """The demo's seeded badge, made once per database (no issuer account, status seeded): its number, or None once
        Belong revoked it (it is never made again in that database)."""
        def make(db):
            row = db.execute("SELECT number, status FROM badges WHERE issuer_key IS NULL AND status IN ('seeded', "
                             "'revoked') AND name!='' ORDER BY status DESC LIMIT 1").fetchone()
            if row is not None:
                return row[0] if row[1] == "seeded" else None
            while True:
                number = secrets.randbelow(9 * 10 ** (NUMBER_DIGITS - 1)) + 10 ** (NUMBER_DIGITS - 1)
                if db.execute("SELECT 1 FROM badges WHERE number=?", (number,)).fetchone() is None:
                    break
            db.execute("INSERT INTO badges(number, issuer_key, name, description, issuer_name, version, status, "
                       "created_on) VALUES (?, NULL, ?, ?, ?, 1, 'seeded', ?)",
                       (number, name, description, issuer_name, _day(now)))
            return number
        return self._tx(make)

    def seeded_invite(self, number, label: str, now) -> str:
        """The seeded badge's one invite (many uses, no expiry), its code replaced each time the demo starts: the new
        code, given once (to the presenter's panel). BadgeError for a badge that isn't the seeded one."""
        b = self._badge(number)
        if b is None or b["status"] != "seeded":
            raise BadgeError(NO_SUCH_BADGE)
        code = new_code()

        def make(db):
            row = db.execute("SELECT id FROM badge_invites WHERE badge=? ORDER BY created_on, id LIMIT 1",
                             (number,)).fetchone()
            if row is None:
                db.execute("INSERT INTO badge_invites(id, badge, label, code_hash, use_limit, expires_on, enabled, "
                           "created_on) VALUES (?, ?, ?, ?, NULL, NULL, 1, ?)",
                           (secrets.token_hex(8), number, label, code_hash(self._key, code), _day(now)))
            else:
                db.execute("UPDATE badge_invites SET code_hash=?, enabled=1 WHERE id=?",
                           (code_hash(self._key, code), row[0]))
        self._tx(make)
        return code

    def counts(self) -> dict:
        """Exact counts for Belong's admin panel only: badges by status and holdings in all. Never a person."""
        by = {r["status"]: r["n"] for r in self._rows("SELECT status, COUNT(*) AS n FROM badges GROUP BY status")}
        held = self._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"]
        return {"live": by.get("live", 0) + by.get("seeded", 0), "ended": by.get("ended", 0),
                "revoked": by.get("revoked", 0), "holdings": held}
