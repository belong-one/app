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

Public badges (SPEC §2, "Badges", "Public badges"): owned by no one, checked by Belong. Anyone asks for one through their
main agent (DemoSession._main_ask_for_badge): the person says what they want a badge for, in their own words, and their
agent chooses the badge's name and the proof it proposes (fixed PROOF_KINDS, and whether it lapses). Every ask first meets
a fixed rule (public_name_problem: Belong's trust words, official wording, contact details, a slur, more than
PUBLIC_NAME_WORDS words, letters mixed with digits or with another script inside a word, a sensitive category; and
public_proof_problem: proof only of the kinds Belong can check now), and asks with the same key
(public_key: case, widths, accents, other scripts' look-alikes and a plural read as one) are one proposal. Interest is
the number of different accounts that asked, each kept only as a keyed hash of the proposal's ref and the account
(asker_key), so a copy of the database can't tell who asked, or join one person's asks; every ask counts against
ASKS_PER_DAY, under a keyed hash of the account and the day. Once interest reaches the admin panel's number
(plans.NUMBERS "public_badge_interest") the proposal waits for Belong's review (badge_review.py, or Belong staff in the
admin panel without one), which may keep the proposed proof, correct it or refuse; approved, the fixed rule runs again
and the badge is made with its proof written down once for everyone, as fixed kinds (PROOF_KINDS) and whether it lapses,
never anyone's free text. Nobody but Belong's review makes a badge: an agent's choice is only a proposal. A person sees
only their own asks and three states (asked, made, refused), never a count. Applying for and holding a public badge
come later.

  public_badges       its random ref, its name (the first ask's wording, tidied: public_display) and key, its state
                      (waiting, reviewing, made, refused, removed), its days, who reviewed it ("agent", "staff" or
                      "rules"), a refusal's code (REFUSALS), the proof kinds and expiry rule its first ask proposed
                      (asked_proof, asked_lapses), Belong's own once made (proof, lapses), its number once made, and
                      when a review last failed.
  public_badge_asks   the ref, the asker's keyed hash, the name and proof their agent asked with, and the day.
  public_badge_quota  the day's ask count under a keyed hash of the account and the day.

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
from .banned import base as banned_base
from .banned import problems as banned_problems
from .banned import folded  # the look-alike reading the trust words use (kept under this name for badges)
from .schema import contact_problems, sensitive_categories, text_problems, vouching_problems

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
        out.append(f"{text!r} would look like Belong or the Warden speaks for it")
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
            self._public_daily(db, today)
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

    # -- public badges (the module docstring's "Public badges") ------------------------------------------------------

    def asker_key(self, ref: str, account: str) -> str:
        return self._h("ask", ref, account)

    def _quota_key(self, account: str, day: str) -> str:
        return self._h("ask-quota", account, day)

    def public_ask(self, account: str, name, proof, lapses, now, threshold: int, kinds=None) -> dict:
        """One ask for a public badge, with the name and proof the person's agent chose: {"ref", "outcome", "reason",
        "state"}. outcome: "limit" (ASKS_PER_DAY reached: nothing looked up), "refused" (the fixed rule on the name or
        the proof, kinds being those Belong can check now, a badge Belong removed, or one this account's own ask already saw
        refused: the same words either way, the reason a REFUSALS code; ref None for the fixed rule, which stores nothing
        but the count; a name someone else asked for and Belong refused starts a new proposal, read like any new name), "made" (it exists
        already), "already" (this account asked before) or "asked" (counted: a new proposal and one others asked for read
        the same). Every ask counts against the day's limit."""
        day = _day(now)
        qk = self._quota_key(account, day)
        name = public_display(name)

        def run(db):
            row = db.execute("SELECT n FROM public_badge_quota WHERE key=?", (qk,)).fetchone()
            n = row[0] if row else 0
            if n >= ASKS_PER_DAY:
                return {"ref": None, "outcome": "limit", "reason": None, "state": None}
            db.execute("INSERT OR REPLACE INTO public_badge_quota(key, day, n) VALUES (?, ?, ?)", (qk, day, n + 1))
            code = public_name_problem(name) or public_proof_problem(proof, lapses, PROOF_KINDS if kinds is None else kinds)
            if code:
                return {"ref": None, "outcome": "refused", "reason": code, "state": None}
            asked = ",".join(k for k in PROOF_KINDS if k in proof)
            key = public_key(name)
            got = db.execute("SELECT * FROM public_badges WHERE name_key=?", (key,)).fetchone()
            for old in db.execute("SELECT ref, why FROM public_badges WHERE state='refused' AND (name_key=? OR "
                                  "substr(name_key, 1, ?)=?)", (key, len(key) + 1, key + "|")).fetchall():
                if got is not None and got["state"] == "made":
                    break
                if db.execute("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?",
                              (old["ref"], self.asker_key(old["ref"], account))).fetchone():
                    # their own ask was refused: the same answer again, whatever others asked since
                    return {"ref": old["ref"], "outcome": "refused", "reason": old["why"] or "unchecked",
                            "state": "refused"}
            if got is not None and got["state"] == "made":
                return {"ref": got["ref"], "outcome": "made", "reason": None, "state": "made"}
            if got is not None and got["state"] == "refused":
                # Someone else's refused proposal is never told apart from a new name (it would say that someone asked
                # for it): the refused one keeps its answer for its own askers under a key no name has, and this ask
                # starts a new proposal that Belong's review sees afresh.
                db.execute("UPDATE public_badges SET name_key=? WHERE ref=?", (f"{key}|{got['ref']}", got["ref"]))
                got = None
            elif got is not None and got["state"] == "removed":  # a badge Belong made and removed: public
                return {"ref": got["ref"], "outcome": "refused", "reason": got["why"] or "unchecked",
                        "state": "refused"}
            if got is None:
                ref = secrets.token_hex(6)
                db.execute("INSERT INTO public_badges(ref, name, name_key, state, proposed_on, asked_proof, asked_lapses) "
                           "VALUES (?, ?, ?, 'waiting', ?, ?, ?)", (ref, name, key, day, asked, int(lapses)))
                state = "waiting"
            else:
                ref, state = got["ref"], got["state"]
            ak = self.asker_key(ref, account)
            if db.execute("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, ak)).fetchone():
                return {"ref": ref, "outcome": "already", "reason": None, "state": state}
            db.execute("INSERT INTO public_badge_asks(ref, asker_key, wording, proof, lapses, asked_on) VALUES (?, ?, ?, "
                       "?, ?, ?)", (ref, ak, name, asked, int(lapses), day))
            if state == "waiting" and self._interest(db, ref) >= threshold:
                db.execute("UPDATE public_badges SET state='reviewing' WHERE ref=?", (ref,))
                state = "reviewing"
            return {"ref": ref, "outcome": "asked", "reason": None, "state": state}
        return self._tx(run)

    @staticmethod
    def _interest(db, ref: str) -> int:
        return db.execute("SELECT COUNT(*) FROM public_badge_asks WHERE ref=?", (ref,)).fetchone()[0]

    def public_asks_of(self, account: str) -> list:
        """This account's own asks, for its own phone only: [{ref, name (the name their agent asked with until it is
        made, then the badge's name), state ("asked", "made" or "refused"), proof ({kinds, lapses}: what their agent
        proposed while asked, Belong's own once made, None once refused), why (a REFUSALS code once refused)}]. Never a
        count, never anyone else's."""
        out = []
        for b in self._rows("SELECT * FROM public_badges WHERE state IN ('waiting', 'reviewing', 'made', 'refused') "
                            "ORDER BY proposed_on, ref"):
            mine = self._rows("SELECT wording, proof, lapses FROM public_badge_asks WHERE ref=? AND asker_key=?",
                              (b["ref"], self.asker_key(b["ref"], account)))
            if not mine:
                continue
            state = {"waiting": "asked", "reviewing": "asked"}.get(b["state"], b["state"])
            src = b if state == "made" else mine[0]
            out.append({"ref": b["ref"], "name": b["name"] if state == "made" else mine[0]["wording"], "state": state,
                        "proof": {"kinds": [k for k in (src["proof"] or "").split(",") if k in PROOF_KINDS],
                                  "lapses": bool(src["lapses"])} if state != "refused" else None,
                        "why": (b["why"] if b["why"] in REFUSALS else "unchecked") if state == "refused" else None})
        return out[-200:]

    def public_reevaluate(self, threshold: int) -> None:
        """The admin panel changed the number of people who must ask: waiting proposals that now have enough go to
        review, and ones in review not yet reviewed that no longer have enough wait again. Made, refused and removed
        ones stay as they are."""
        def run(db):
            for ref, state in db.execute("SELECT ref, state FROM public_badges WHERE state IN ('waiting', 'reviewing') "
                                         "AND reviewed_on IS NULL").fetchall():
                n = self._interest(db, ref)
                if state == "waiting" and n >= threshold:
                    db.execute("UPDATE public_badges SET state='reviewing' WHERE ref=?", (ref,))
                elif state == "reviewing" and n < threshold:
                    db.execute("UPDATE public_badges SET state='waiting' WHERE ref=?", (ref,))
        self._tx(run)

    def _reviews_today(self, day: str) -> int:
        rows = self._rows("SELECT value FROM meta WHERE key='public_reviews'")
        if not rows or not str(rows[0]["value"]).startswith(day + "|"):
            return 0
        return int(str(rows[0]["value"]).split("|")[1])

    def public_spend(self, now) -> bool:
        """One of Belong's reviews today, under REVIEWS_PER_DAY: whether it may run (and it is counted)."""
        day = _day(now)

        def run(db):
            row = db.execute("SELECT value FROM meta WHERE key='public_reviews'").fetchone()
            n = int(str(row[0]).split("|")[1]) if row and str(row[0]).startswith(day + "|") else 0
            if n >= REVIEWS_PER_DAY:
                return False
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('public_reviews', ?)", (f"{day}|{n + 1}",))
            return True
        return self._tx(run)

    def public_pending(self, now, limit: int = 3) -> list:
        """Proposals waiting for Belong's review, not failed in the last REVIEW_RETRY_MINUTES, at most limit and what
        is left of today's REVIEWS_PER_DAY: [{ref, name, proof, lapses}], with the proof its first ask proposed."""
        left = max(0, min(limit, REVIEWS_PER_DAY - self._reviews_today(_day(now))))
        out = []
        for r in self._rows("SELECT ref, name, asked_proof, asked_lapses, review_failed_at FROM public_badges WHERE "
                            "state='reviewing' AND reviewed_on IS NULL ORDER BY proposed_on, ref"):
            if len(out) >= left:
                break
            if r["review_failed_at"] and _minutes_since(r["review_failed_at"], now) < REVIEW_RETRY_MINUTES:
                continue
            out.append({"ref": r["ref"], "name": r["name"], "lapses": bool(r["asked_lapses"]),
                        "proof": [k for k in (r["asked_proof"] or "").split(",") if k in PROOF_KINDS]})
        return out

    def public_similar(self, key: str) -> list:
        """The names of made and asked-for public badges whose key is within 2 edits of this one (itself left out), at
        most 10: what Belong's review compares a new name against for look-alikes."""
        out = []
        for r in self._rows("SELECT name, name_key FROM public_badges WHERE state IN ('made', 'waiting', 'reviewing') "
                            "ORDER BY state='made' DESC, proposed_on LIMIT 5000"):
            if r["name_key"] != key and _edits(r["name_key"], key, 2) <= 2:
                out.append(r["name"])
            if len(out) >= 10:
                break
        return out

    def public_made_names(self, limit: int = None) -> list:
        """The names of the public badges Belong has made (public: anyone may know them), the oldest first, at most
        limit: what a person's agent is given to reuse a name that fits, so asks for one badge come together. Never a
        name still waiting for interest or review."""
        return [r["name"] for r in self._rows("SELECT name FROM public_badges WHERE state='made' ORDER BY made_on, ref "
                                              "LIMIT ?", (int(limit or MADE_NAMES_MAX),))]

    def public_row(self, ref):
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            return None
        rows = self._rows("SELECT * FROM public_badges WHERE ref=?", (ref,))
        return rows[0] if rows else None

    def public_decide(self, ref, verdict, by: str, now):
        """Belong's decision on a proposal in review (its review agent's verdict as badge_review.read_review read it, or
        Belong staff's): ("approve", proof kinds, lapses) or ("refuse", code). Taken only while it is still in review;
        an approval meets the fixed rule again first (a word added to the list since it was asked refuses it, by
        "rules"), then the badge is made with its proof kinds, its expiry rule and a new number. Returns the state it
        ends in ("made" or "refused"), or None if nothing changed."""
        if by not in ("agent", "staff") or not isinstance(verdict, tuple) or not verdict:
            return None
        day = _day(now)
        if verdict[0] == "approve" and len(verdict) == 3:
            _, kinds, lapses = verdict
            if not (isinstance(kinds, tuple) and 1 <= len(kinds) <= len(PROOF_KINDS)
                    and len(set(kinds)) == len(kinds) and all(k in PROOF_KINDS for k in kinds)
                    and isinstance(lapses, bool)):
                return None
        elif not (verdict[0] == "refuse" and len(verdict) == 2 and verdict[1] in REFUSALS):
            return None

        def run(db):
            row = db.execute("SELECT * FROM public_badges WHERE ref=?", (ref,)).fetchone()
            if row is None or row["state"] != "reviewing":
                return None
            if verdict[0] == "approve":
                code = public_name_problem(row["name"])
                if code:
                    db.execute("UPDATE public_badges SET state='refused', why=?, reviewed_on=?, reviewed_by='rules' "
                               "WHERE ref=?", (code, day, ref))
                    return "refused"
                while True:
                    number = secrets.randbelow(9 * 10 ** (NUMBER_DIGITS - 1)) + 10 ** (NUMBER_DIGITS - 1)
                    if db.execute("SELECT 1 FROM badges WHERE number=? UNION ALL SELECT 1 FROM public_badges WHERE "
                                  "number=?", (number, number)).fetchone() is None:
                        break
                db.execute("UPDATE public_badges SET state='made', why=NULL, proof=?, lapses=?, number=?, reviewed_on=?, "
                           "made_on=?, reviewed_by=? WHERE ref=?",
                           (",".join(k for k in PROOF_KINDS if k in verdict[1]), int(verdict[2]), number, day, day, by,
                            ref))
                return "made"
            db.execute("UPDATE public_badges SET state='refused', why=?, reviewed_on=?, reviewed_by=? WHERE ref=?",
                       (verdict[1], day, by, ref))
            return "refused"
        return self._tx(run)

    def public_failed(self, ref, now) -> None:
        """A review that failed (the reviewer couldn't be reached, or its answer wasn't one): it stays in review and is
        tried again after REVIEW_RETRY_MINUTES."""
        self._tx(lambda db: db.execute("UPDATE public_badges SET review_failed_at=? WHERE ref=? AND state='reviewing'",
                                       (str(now), ref)))

    def public_remove(self, ref) -> bool:
        """Belong takes a made public badge away (the admin panel): it reads as removed, and its name can't be asked
        for again until Belong clears it."""
        return bool(self._tx(lambda db: db.execute("UPDATE public_badges SET state='removed' WHERE ref=? AND "
                                                   "state='made'", (ref,)).rowcount))

    def public_clear(self, ref) -> bool:
        """Belong deletes a refused or removed proposal (and its asks), so its name can be asked for again."""
        return bool(self._tx(lambda db: db.execute("DELETE FROM public_badges WHERE ref=? AND state IN ('refused', "
                                                   "'removed')", (ref,)).rowcount, delete=True))

    def public_rows(self, limit: int = 200) -> list:
        """For Belong's admin panel: each proposal's ref, name, state, exact interest (the caller floors it), days,
        proof and refusal code. Never who asked."""
        out = []
        for r in self._rows("SELECT * FROM public_badges ORDER BY state='reviewing' DESC, proposed_on DESC LIMIT ?",
                            (int(limit),)):
            out.append({"ref": r["ref"], "name": r["name"], "state": r["state"],
                        "asks": self._rows("SELECT COUNT(*) AS n FROM public_badge_asks WHERE ref=?",
                                           (r["ref"],))[0]["n"],
                        "proposed_on": r["proposed_on"], "made_on": r["made_on"],
                        "asked": {"kinds": [k for k in (r["asked_proof"] or "").split(",") if k in PROOF_KINDS],
                                  "lapses": bool(r["asked_lapses"])},
                        "proof": {"kinds": [k for k in (r["proof"] or "").split(",") if k in PROOF_KINDS],
                                  "lapses": bool(r["lapses"])} if r["state"] in ("made", "removed") else None,
                        "why": r["why"] if r["state"] == "refused" else None})
        return out

    def public_counts(self) -> dict:
        """Exact counts of proposals by state, for Belong's admin panel only (the caller floors them)."""
        by = {r["state"]: r["n"] for r in self._rows("SELECT state, COUNT(*) AS n FROM public_badges GROUP BY state")}
        return {s: by.get(s, 0) for s in PUBLIC_STATES}

    def forget_asker(self, account: str, threshold: int | None = None) -> int:
        """An account is deleted: its asks of every public badge, gone at once (overwritten), and in the same
        transaction every proposal not yet reviewed that has no ask left (the name their agent chose and the proof it
        proposed go with it); with the threshold, one in review that no longer has enough asks waits again
        (public_reevaluate's rule). How many asks."""
        keys = [(r["ref"], self.asker_key(r["ref"], account)) for r in self._rows("SELECT ref FROM public_badges")]

        def run(db):
            n = sum(db.execute("DELETE FROM public_badge_asks WHERE ref=? AND asker_key=?", k).rowcount for k in keys)
            db.execute("DELETE FROM public_badges WHERE state IN ('waiting', 'reviewing') AND reviewed_on IS NULL AND "
                       "ref NOT IN (SELECT ref FROM public_badge_asks)")
            if threshold is not None:
                for (ref,) in db.execute("SELECT ref FROM public_badges WHERE state='reviewing' AND reviewed_on IS "
                                         "NULL").fetchall():
                    if self._interest(db, ref) < threshold:
                        db.execute("UPDATE public_badges SET state='waiting' WHERE ref=?", (ref,))
            return n
        return self._tx(run, delete=True)

    def _public_daily(self, db, today: str) -> None:
        """Part of the daily update: asks of a made or refused badge after ASKS_KEPT_DAYS, proposals still waiting after
        PUBLIC_WAITING_DAYS, proposals not yet reviewed with no ask left, and earlier days' ask counts, deleted."""
        old = _day_before(today, ASKS_KEPT_DAYS)
        db.execute("DELETE FROM public_badge_asks WHERE asked_on<? AND ref IN (SELECT ref FROM public_badges WHERE "
                   "state IN ('made', 'refused', 'removed'))", (old,))
        db.execute("DELETE FROM public_badges WHERE state='waiting' AND (proposed_on<? OR ref NOT IN (SELECT ref FROM "
                   "public_badge_asks))", (_day_before(today, PUBLIC_WAITING_DAYS),))
        db.execute("DELETE FROM public_badges WHERE state='reviewing' AND reviewed_on IS NULL AND ref NOT IN (SELECT ref "
                   "FROM public_badge_asks)")
        db.execute("DELETE FROM public_badge_quota WHERE day<?", (today,))


# -- public badges (SPEC §2, "Badges", "Public badges") ------------------------------------------------------------------

ASKS_PER_DAY = 5  # asks per account a day, a new badge or one already asked for alike
REVIEWS_PER_DAY = 50  # Belong's own reviews a day across the whole store (a cost cap)
REVIEW_RETRY_MINUTES = 30  # a failed review is tried again after this
PUBLIC_NAME_WORDS = 5
PUBLIC_WAITING_DAYS = 180  # a proposal still waiting for interest is dropped after this
ASKS_KEPT_DAYS = NOTICE_DAYS  # asks of a made or refused badge are deleted after this
MADE_NAMES_MAX = 200  # made badges' names a person's agent is given at most
PUBLIC_STATES = ("waiting", "reviewing", "made", "refused", "removed")
PROOF_KINDS = ("identity_document", "email_code", "public_register", "issuer_confirms")
# Why Belong can't make a public badge, in fixed words (the chat says "Belong can't make that badge: <words>."). The
# first five come from the fixed rule at once; the rest from Belong's review (badge_review.REVIEW_CODES).
REFUSALS = {
    "trust": "it would look like Belong speaks for it",
    "official": "it would look official",
    "wording": "that wording isn't allowed",
    "contact": "it looks like contact details",
    "shape": f"a name is 1 to {PUBLIC_NAME_WORDS} plain words",
    "look_alike": "a word in it mixes letters with digits or with another alphabet",
    "sensitive": "it says something sensitive about people",
    "impersonation": "it would speak for a person or an organization",
    "singles_out": "it would single out one person",
    "small_group": "a badge for one group or organization is a private badge, made on the badge dashboard",
    "unchecked": "Belong couldn't check it",
    "proof": "Belong can't check it with that proof",
}
RULE_CODES = ("trust", "official", "wording", "contact", "shape", "look_alike", "sensitive", "proof")
_REF = re.compile(r"[0-9a-f]{12}")
_JOINERS = "'’-"


def public_display(text) -> str:
    """A public badge's name as it is kept and shown: trimmed, single spaces, no full stop or other end punctuation,
    the first letter upper case."""
    t = " ".join(str(text or "").split()).rstrip(".!?,;:")
    return t[:1].upper() + t[1:]


def public_key(text) -> str:
    """The one key every way of writing one public badge's name reads as: case, widths, accents and other scripts'
    look-alike letters folded (banned.base), its words joined by one space, and its last word (the name's head noun),
    if it has more than 3 letters and ends in one "s", read without it (the plural reading schema.name_problems uses);
    other words stay as written. i and l stay apart ("mail" and "mall" are two names)."""
    words = re.findall(r"[^\W_]+", banned_base(str(text or "")))
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def _script(c: str) -> str:
    try:
        return unicodedata.name(c).split()[0]
    except ValueError:
        return "?"


def public_name_problem(name):
    """The fixed rule every ask for a public badge meets first: a REFUSALS code, or None. Never repeats the text.
    Impersonation, singling someone out and whether it can be checked are left to Belong's review: no fixed rule can
    tell them for every name."""
    if not isinstance(name, str) or not name.strip():
        return "shape"
    if contact_problems(name):
        return "contact"
    if text_problems(name, NAME_MAX):
        return "shape"
    if banned_problems(name, "badge"):
        return "wording"
    if vouching_problems(name):
        return "official"
    f = folded(name)
    words = set(re.findall(r"\w+", f))
    joined = "".join(re.findall(r"\w+", f))
    bad = {w for fw, w in _FOLDED_WORDS.items() if fw in words or (len(fw) >= _INSIDE_MIN and fw in joined)}
    if bad:
        return "official" if bad <= {"official", "verified"} else "trust"
    parts = name.split()
    if not 1 <= len(parts) <= PUBLIC_NAME_WORDS:
        return "shape"
    for w in parts:
        core = w.strip(_JOINERS)
        if not core:
            return "shape"
        letters = [c for c in core if c not in _JOINERS]
        if all(c.isdigit() for c in letters):
            continue
        if not all(c.isalpha() for c in letters):
            return "look_alike"
        if len({_script(c) for c in letters}) > 1:
            return "look_alike"
    if sensitive_categories(name, in_detail=True):
        return "sensitive"
    return None


def public_proof_problem(proof, lapses, kinds=PROOF_KINDS):
    """The fixed rule on the proof a person's agent proposes for a public badge: one to len(PROOF_KINDS) different kinds,
    each one Belong can check now (kinds: PROOF_KINDS, less an identity document while the ID check is off), and
    lapses true or false. "proof", or None."""
    if not (type(proof) in (list, tuple) and 1 <= len(proof) <= len(PROOF_KINDS) and len(set(map(str, proof))) == len(proof)
            and all(type(k) is str and k in PROOF_KINDS and k in tuple(kinds) for k in proof) and type(lapses) is bool):
        return "proof"
    return None


def _edits(a: str, b: str, most: int) -> int:
    """Edit distance, stopping once it passes most."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > most:
            return most + 1
        prev = cur
    return prev[-1]


def _minutes_since(then, now) -> float:
    a = datetime.fromisoformat(str(then).rstrip("Z"))
    b = datetime.fromisoformat(str(now).rstrip("Z"))
    return (b - a).total_seconds() / 60
