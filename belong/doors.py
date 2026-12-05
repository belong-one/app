"""The doors into Belong (SPEC §2): how an account is opened, and the simulated ID check that makes one verified.

Nobody needs the ID check to use Belong. Every new account is opened through one door, whichever app or AI the person
comes from, on Belong's own pages (schema.SIGN_UP_DOORS); the door is kept on the account (Person.door) and never shown
to anyone:

  sms             a code by text message, checked once. Belong keeps only a keyed hash of the number (never the
                  number), one account per number, and limits codes per number and per phone. With kept accounts,
                  while texts are simulated, only numbers set aside for fiction (TRUST.md #82). A number is never a
                  way to sign in.

Accounts opened before through a registered AI client ("known_client") or a solved compute puzzle ("proof_of_work")
keep their door (schema.DOORS). While text messages and the ID check are off (switches.verify_on, the default), no
code is sent and new accounts open through the compute puzzle instead (schema.SIGN_UP_DOORS_WITHOUT_TEXTS), each
puzzle once, under the same caps on new accounts; with them on, only the text message opens one.

The compute puzzle (ProofOfWork, hashcash) stays as a gate of its own: Belong hands out a challenge it signs (random
nonce, difficulty in bits, expiry; nothing kept), the solver finds a counter so that sha256(challenge + ":" + counter)
starts with that many zero bits, and each solved challenge is accepted once (kept as spent until it runs out). The
difficulty is set in the admin panel (plans.NUMBERS "pow_bits"); a challenge handed out easier than the difficulty now
is refused. No door opens an account with one any more; it is kept for the check an AI that isn't a known one
(clients.py) will pay before each listing it creates.

The ID check (IdCheck) makes an account verified: one verified account per identity document (a keyed hash of it).

Simulated in the demo: no text message is sent (the phone shows the code, labeled as such) and no document is read;
the compute puzzle and every limit here are real. Fixed rules only, standard library only.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta

POW_VERSION = "b1"
COUNTER_MAX = 20  # digits in a compute puzzle's answer
_STAMP = "%Y%m%dT%H%M%SZ"
_CHALLENGE = re.compile(rf"{POW_VERSION}\.([0-9a-f]{{32}})\.([0-9]{{1,2}})\.([0-9]{{8}}T[0-9]{{6}}Z)\.([0-9a-f]{{64}})")
# A number in one form only (E.164): "+", a country code (never starting with 0) and at most 15 digits in all, so that
# one handset is one key however it is written. "00" in place of the "+" is read as it; any other form (a national
# number with its leading 0, 011, no country code) is refused, never guessed at.
_NUMBER = re.compile(r"\+[1-9][0-9]{6,14}")
_NUMBER_JOINS = re.compile(r"[\s().-]")
# The numbers set aside for fiction, which no real handset holds: North America's 555-0100 to 555-0199 (after any
# area code, or none), the UK's 07700 900000 to 900999, and the Australian mobile numbers its regulator reserves for
# drama. While text messages are simulated (the demo shows the code on screen) and accounts are kept, only these are
# accepted, so nobody can put a real person's number on an account or ask whether one has an account
# (SmsDoor.made_up_only).
MADE_UP_NUMBERS = re.compile(r"\+1(?:[2-9][0-9]{2})?55501[0-9]{2}|\+447700900[0-9]{3}"
                             r"|\+61491570(?:006|110|156|157|158|159|313|737)")
MADE_UP_ONLY = "Use a made-up number, like +44 7700 900123: this demo shows the code on screen."
# What a number that already has an account is told when its code is typed: no more than that it can't be used.
NUMBER_REFUSED = "That number already has an account."


class DoorError(ValueError):
    """A door refused: the reason, in words the person can read."""


def _when(now) -> datetime:
    return datetime.fromisoformat(str(now).rstrip("Z"))


def _within_a_day(times: list, now: datetime) -> list:
    return [t for t in times if now - t < timedelta(days=1)]


def zero_bits(digest: bytes) -> int:
    """How many zero bits a digest starts with."""
    n = int.from_bytes(digest, "big")
    return len(digest) * 8 - n.bit_length()


def solve(challenge: str, bits: int) -> str:
    """A counter that solves this compute puzzle: what any solver does (a person's browser, or an AI that runs code).
    Each bit doubles the work."""
    n = 0
    while zero_bits(hashlib.sha256(f"{challenge}:{n}".encode()).digest()) < bits:
        n += 1
    return str(n)


class ProofOfWork:
    """The compute puzzle (hashcash). Nothing is kept for a challenge handed out, only for one used, until it runs
    out."""

    def __init__(self, key: bytes, settings: dict):
        self._key = key
        self._settings = settings  # plans numbers, read at each call, so the admin panel's change counts at once
        self._spent: dict[str, datetime] = {}  # a used challenge's signature -> when it runs out
        self._claimed: dict[str, datetime] = {}  # claim -> when its challenge runs out (claim, redeem)

    @property
    def bits(self) -> int:
        return self._settings["pow_bits"]

    def challenge(self, now) -> dict:
        expires = (_when(now) + timedelta(minutes=self._settings["pow_minutes"])).strftime(_STAMP)
        body = f"{POW_VERSION}.{secrets.token_hex(16)}.{self.bits}.{expires}"
        return {"challenge": f"{body}.{self._sign(body)}", "bits": self.bits}

    def _sign(self, body: str) -> str:
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def _signed(self, body: str, signature: str) -> bool:
        """Did Belong hand out this challenge, exactly as it is (its difficulty and expiry included)?"""
        return hmac.compare_digest(self._sign(body), signature)

    def _hard_enough(self, bits: int) -> bool:
        """Is a challenge of this many bits at least as hard as Belong asks for now?"""
        return bits >= self.bits

    def _spent_before(self, signature: str) -> bool:
        """Was this challenge already used to open an account?"""
        return signature in self._spent

    def check(self, challenge, counter, now) -> None:
        """Accept a solved challenge once, or raise DoorError: handed out by Belong (signed), not run out, at least the
        difficulty asked now, solved, and never used before. Using it spends it."""
        signature, ends, t = self._solved(challenge, counter, now)
        self._spent = {s: e for s, e in self._spent.items() if e > t}
        if self._spent_before(signature):
            raise DoorError("That compute puzzle was already used.")
        self._spent[signature] = ends

    def claim(self, challenge, counter, now) -> str:
        """Spend a solved challenge now (check) and return a claim: a random token, never sent anywhere, that redeem
        takes once in its place. So a sign-up spends its puzzle before its slow work (the password's scrypt) and still
        opens the account through this door (Doors.check, proof {"claim": ...}); no puzzle runs that work twice."""
        signature, ends, t = self._solved(challenge, counter, now)
        self.check(challenge, counter, now)
        self._claimed = {c: e for c, e in self._claimed.items() if e > t}
        token = secrets.token_urlsafe(32)
        self._claimed[token] = ends
        return token

    def redeem(self, token, now) -> None:
        """Take a claim once (claim), or raise DoorError."""
        ends = self._claimed.pop(token, None) if isinstance(token, str) else None
        if ends is None or _when(now) >= ends:
            raise DoorError("That compute puzzle was already used.")

    def drop(self, token) -> None:
        """A claim not redeemed (its sign-up refused): forgotten; its challenge stays spent."""
        self._claimed.pop(token, None)

    def valid(self, challenge, counter, now) -> None:
        """The same checks as check, without spending it (raise DoorError otherwise): so a sign-up checks its puzzle
        before anything about the account it asks for, and spends it only when the account opens."""
        signature, _, t = self._solved(challenge, counter, now)
        if self._spent.get(signature) is not None and self._spent[signature] > t:
            raise DoorError("That compute puzzle was already used.")

    def _solved(self, challenge, counter, now) -> tuple:
        found = _CHALLENGE.fullmatch(challenge) if isinstance(challenge, str) else None
        if found is None:
            raise DoorError("That isn't one of Belong's compute puzzles.")
        nonce, bits, expires, signature = found.groups()
        if not self._signed(challenge[:-len(signature) - 1], signature):
            raise DoorError("That compute puzzle wasn't handed out by Belong.")
        t = _when(now)
        try:
            ends = datetime.strptime(expires, _STAMP)
        except ValueError:
            raise DoorError("That isn't one of Belong's compute puzzles.")
        if t >= ends:
            raise DoorError("That compute puzzle has run out. Ask for a new one.")
        if not self._hard_enough(int(bits)):
            raise DoorError("That compute puzzle is easier than Belong asks for now. Ask for a new one.")
        if not (isinstance(counter, str) and counter.isascii() and counter.isdigit() and len(counter) <= COUNTER_MAX):
            raise DoorError("That answer doesn't solve the compute puzzle.")
        if zero_bits(hashlib.sha256(f"{challenge}:{counter}".encode()).digest()) < int(bits):
            raise DoorError("That answer doesn't solve the compute puzzle.")
        return signature, ends, t


class SmsDoor:
    """A code by text message (simulated: nothing is sent). Only a keyed hash of each number is kept."""

    def __init__(self, key: bytes, settings: dict):
        self._key = key
        self._settings = settings
        self._numbers: dict[str, str] = {}  # number's hash -> the person whose account it opened
        self._codes: dict[tuple, dict] = {}  # (number's hash, asker) -> {code (hashed), ends, wrong}
        self._sends: dict[str, list] = {}  # number's hash -> when codes went to it
        self._starts: dict[str, list] = {}  # asker -> when it asked for codes
        self._wrong: dict[str, list] = {}  # asker -> when it typed a wrong code
        self.made_up_only = False  # with kept accounts: only MADE_UP_NUMBERS (Doors, stable key)

    def plain(self, number) -> str:
        """The number in its one form (_NUMBER), or DoorError: the same number written with spaces, dashes, brackets or
        00 for the "+" is the same number. With made_up_only, a number outside MADE_UP_NUMBERS is refused too."""
        plain = _NUMBER_JOINS.sub("", number) if isinstance(number, str) and len(number) <= 32 else ""
        if plain.startswith("00"):
            plain = "+" + plain[2:]
        if not _NUMBER.fullmatch(plain):
            raise DoorError("Please enter your phone number with its country code, starting with +.")
        if self.made_up_only and not MADE_UP_NUMBERS.fullmatch(plain):
            raise DoorError(MADE_UP_ONLY)
        return plain

    def number_key(self, number) -> str:
        """The keyed hash Belong keeps instead of a number, or DoorError if it isn't a phone number in its one form
        (plain): the same number written with spaces, dashes, brackets or 00 for the "+" is the same key."""
        plain = self.plain(number)
        return hmac.new(self._key, f"sms|{plain[1:]}".encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _pending_key(key: str, asker: str) -> tuple:
        """Where a code waits: one per number and asker, so asking for a code never replaces a code someone else is
        waiting on (nobody can cancel another's sign-up by asking for a code to their number)."""
        return (key, asker)

    def _code_hash(self, key: str, code: str) -> str:
        return hmac.new(self._key, f"code|{key}|{code}".encode(), hashlib.sha256).hexdigest()

    def start(self, number, asker: str, now) -> str:
        """Send a code to this number for this asker (a phone, or a sign-up link): returns it, for the demo to show.
        At most sms_starts_per_account_per_day asks from one asker and sms_sends_per_number_per_day codes to one
        number a day, the second always more than the first (plans.validated), so no one asker can use up a number's
        codes for the day. A new code replaces only this asker's own code for the number. Whether the number already
        has an account is said only to whoever types its code (confirm)."""
        key = self.number_key(number)
        t = _when(now)
        starts = self._starts[asker] = _within_a_day(self._starts.get(asker, []), t)
        sends = self._sends[key] = _within_a_day(self._sends.get(key, []), t)
        if len(starts) >= self._settings["sms_starts_per_account_per_day"]:
            raise DoorError("You've asked for enough codes today. Try again tomorrow.")
        if len(sends) >= self._settings["sms_sends_per_number_per_day"]:
            raise DoorError("That number has had enough codes today. Try again tomorrow.")
        starts.append(t)
        sends.append(t)
        code = f"{secrets.randbelow(10 ** 6):06d}"
        self._codes[self._pending_key(key, asker)] = {
            "code": self._code_hash(key, code), "asker": asker, "wrong": 0,
            "ends": t + timedelta(minutes=self._settings["sms_code_minutes"])}
        return code

    def _number_taken(self, key: str) -> bool:
        """Does this number already have an account?"""
        return key in self._numbers

    def confirm(self, number, code, asker: str, now) -> str:
        """The code typed by the asker it was sent for: returns the number's hash, or raises DoorError. A code works
        once, until it runs out, and is dropped after sms_wrong_codes_per_number wrong tries; an asker may type at
        most sms_wrong_codes_per_account_per_day wrong codes a day. One account per number."""
        key, where = self._typed(number, code, asker, now)
        del self._codes[where]
        if self._number_taken(key):
            raise DoorError(NUMBER_REFUSED)
        return key

    def valid(self, number, code, asker: str, now) -> None:
        """The same checks as confirm (a wrong code counts the same), without using the code up: so a sign-up checks
        its code before anything about the account it asks for, and confirm uses it when the account opens."""
        key, _ = self._typed(number, code, asker, now)
        if self._number_taken(key):
            raise DoorError(NUMBER_REFUSED)

    def _typed(self, number, code, asker: str, now) -> tuple:
        """The typed code checked (confirm, valid): (the number's hash, where its code waits), or DoorError."""
        key = self.number_key(number)
        t = _when(now)
        wrong = self._wrong[asker] = _within_a_day(self._wrong.get(asker, []), t)
        if len(wrong) >= self._settings["sms_wrong_codes_per_account_per_day"]:
            raise DoorError("Too many wrong codes today. Try again tomorrow.")
        where = self._pending_key(key, asker)
        pending = self._codes.get(where)
        if pending is None or pending["asker"] != asker or t >= pending["ends"]:
            raise DoorError("Ask for a code first.")
        if not (isinstance(code, str) and hmac.compare_digest(pending["code"], self._code_hash(key, code.strip()))):
            wrong.append(t)
            pending["wrong"] += 1
            if pending["wrong"] >= self._settings["sms_wrong_codes_per_number"]:
                del self._codes[where]
            raise DoorError("That code isn't right.")
        return key, where

    def bind(self, key: str, person_id: str) -> None:
        self._numbers[key] = person_id


DOCUMENT_HELD = "held"  # a deleted account's document, which verifies nobody else for a while (Doors.unbind)


class IdCheck:
    """The ID check (simulated when Belong runs without Stripe keys: no document is read; with them, payments.py reads
    Stripe Identity's answer and only the document's keyed hash comes here). One verified account per identity
    document."""

    def __init__(self, key: bytes):
        self._key = key
        self._documents: dict[str, str] = {}  # document's hash -> the person it verified

    def document_key(self, document) -> str:
        if not (isinstance(document, str) and 0 < len(document) <= 64):
            raise DoorError("The ID check needs a document.")
        return hmac.new(self._key, f"document|{document}".encode(), hashlib.sha256).hexdigest()

    def _document_taken(self, key: str, person_id: str) -> bool:
        """Did this document already verify someone else's account?"""
        return self._documents.get(key, person_id) != person_id

    def check(self, document, person_id: str) -> str:
        key = self.document_key(document)
        if self._document_taken(key, person_id):
            raise DoorError("That identity document already verified another account.")
        return key

    def bind(self, key: str, person_id: str) -> None:
        self._documents[key] = person_id


class Doors:
    """The door, the compute puzzle and the ID check, each with its own key. stable: the account key, when accounts are
    kept between restarts (accounts.py): the keyed hashes that are kept with an account (a number's, a document's) come
    from it, so they can be compared after a restart; what is never kept (the compute puzzles' signatures) still comes
    from `key`, which is new on each start."""

    def __init__(self, key: bytes, settings: dict, stable: bytes = None):
        sub = lambda name, k=key: hmac.new(k, name.encode(), hashlib.sha256).digest()
        kept = lambda name: sub(name, stable if stable is not None else key)
        self.settings = settings
        self.pow = ProofOfWork(sub("pow"), settings)
        self.sms = SmsDoor(kept("sms"), settings)
        self.sms.made_up_only = stable is not None  # kept accounts: made-up numbers only while texts are simulated
        self.id_check = IdCheck(kept("id_check"))
        self.opened: dict[str, int] = {}  # door -> accounts opened through it (counts only, for the admin panel)

    def restore(self, door: str, door_key, id_key, owner: str) -> None:
        """A kept account's keyed hashes held again (after a restart, or when it signs in: owner is who holds them
        now), so one account per number and document still holds. Counts nothing as opened."""
        if door_key and door == "sms":
            self.sms._numbers[door_key] = owner
        if id_key:
            self.id_check._documents[id_key] = owner

    def unbind(self, door_key=None, id_key=None) -> None:
        """A deleted account's number free again. Its identity document stays held (DOCUMENT_HELD), so verify, delete,
        verify again can't shed what the first account did: with kept accounts the store holds it for
        usernames.HOLD_DAYS (accounts.AccountStore.delete's id_holds), and here until the server restarts."""
        if door_key:
            self.sms._numbers.pop(door_key, None)
        if id_key:
            self.id_check._documents[id_key] = DOCUMENT_HELD

    def check(self, door: str, proof, asker: str, now, allowed: tuple = ("sms",)):
        """Check the proof for a door new accounts may open through now (allowed: schema.SIGN_UP_DOORS, the text message
        code, while text messages are on; schema.SIGN_UP_DOORS_WITHOUT_TEXTS, a solved compute puzzle, while they are
        off: switches.verify_on): returns the key to bind once the account is made (bind; None for the compute puzzle,
        which binds nothing). Raises DoorError for anything else, the doors accounts were opened through before
        included."""
        proof = proof if isinstance(proof, dict) else {}
        if door == "sms" and door in allowed:
            return self.sms.confirm(proof.get("number"), proof.get("code"), asker, now)
        if door == "proof_of_work" and door in allowed:
            if "claim" in proof:  # spent already, by its own caller (ProofOfWork.claim)
                self.pow.redeem(proof["claim"], now)
            else:
                self.pow.check(proof.get("challenge"), proof.get("counter"), now)
            return None
        raise DoorError("Choose a way to sign up.")

    def bind(self, door: str, key, person_id: str) -> None:
        if door == "sms":
            self.sms.bind(key, person_id)
        self.opened[door] = self.opened.get(door, 0) + 1
