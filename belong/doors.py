"""The doors into Belong (SPEC §2): how an account is opened, and the simulated ID check that makes one verified.

Nobody needs the ID check to use Belong. An account is opened through one of three doors, each a weak gate whose cost
or key bounds how many accounts one actor can make; the door is kept on the account (Person.door) and never shown to
anyone:

  known_client    a registered AI client (clients.REGISTERED_CLIENTS), known by its id and where its sign-in comes
                  back to, never by the name it gives itself. One account per client user (a keyed hash of the client
                  id and its subject for that user).
  proof_of_work   any other client solves a compute puzzle first (hashcash): Belong hands out a challenge it signs
                  (random nonce, difficulty in bits, expiry; nothing kept), the client finds a counter so that
                  sha256(challenge + ":" + counter) starts with that many zero bits, and each solved challenge opens
                  one account only (kept as spent until it runs out). The difficulty is set in the admin panel
                  (plans.NUMBERS "pow_bits"); a challenge handed out easier than the difficulty now is refused.
  sms             Belong's own app and Belong by email: a code by text message. Belong keeps only a keyed hash of the
                  number (never the number), one account per number, and limits codes per number and per phone.

The ID check (IdCheck) makes an account verified: one verified account per identity document (a keyed hash of it).

Simulated in the demo: no text message is sent (the phone shows the code, labelled as such), no OAuth runs, and no
document is read; the compute puzzle and every limit here are real. Fixed rules only, standard library only.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .clients import REGISTERED_CLIENTS

POW_VERSION = "b1"
COUNTER_MAX = 20  # digits in a compute puzzle's answer
_STAMP = "%Y%m%dT%H%M%SZ"
_CHALLENGE = re.compile(rf"{POW_VERSION}\.([0-9a-f]{{32}})\.([0-9]{{1,2}})\.([0-9]{{8}}T[0-9]{{6}}Z)\.([0-9a-f]{{64}})")
_NUMBER = re.compile(r"\+?[0-9]{7,15}")
_NUMBER_JOINS = re.compile(r"[\s().-]")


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
    """A counter that solves this compute puzzle: what any client does (the connector page does it in the browser).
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
        self._spent = {s: e for s, e in self._spent.items() if e > t}
        if self._spent_before(signature):
            raise DoorError("That compute puzzle was already used.")
        self._spent[signature] = ends


class SmsDoor:
    """A code by text message (simulated: nothing is sent). Only a keyed hash of each number is kept."""

    def __init__(self, key: bytes, settings: dict):
        self._key = key
        self._settings = settings
        self._numbers: dict[str, str] = {}  # number's hash -> the person whose account it opened
        self._codes: dict[str, dict] = {}  # number's hash -> {code (hashed), asker, ends, wrong}
        self._sends: dict[str, list] = {}  # number's hash -> when codes went to it
        self._starts: dict[str, list] = {}  # asker -> when it asked for codes
        self._wrong: dict[str, list] = {}  # asker -> when it typed a wrong code

    def number_key(self, number) -> str:
        """The keyed hash Belong keeps instead of a number, or DoorError if it isn't a phone number."""
        plain = _NUMBER_JOINS.sub("", number) if isinstance(number, str) and len(number) <= 32 else ""
        if not _NUMBER.fullmatch(plain):
            raise DoorError("Please enter a phone number.")
        return hmac.new(self._key, f"sms|{plain.lstrip('+')}".encode(), hashlib.sha256).hexdigest()

    def _code_hash(self, key: str, code: str) -> str:
        return hmac.new(self._key, f"code|{key}|{code}".encode(), hashlib.sha256).hexdigest()

    def start(self, number, asker: str, now) -> str:
        """Send a code to this number for this asker (a phone, or a sign-up link): returns it, for the demo to show.
        At most sms_starts_per_account_per_day asks from one asker and sms_sends_per_number_per_day codes to one
        number a day. Whether the number already has an account is said only to whoever types its code (confirm)."""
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
        self._codes[key] = {"code": self._code_hash(key, code), "asker": asker, "wrong": 0,
                            "ends": t + timedelta(minutes=self._settings["sms_code_minutes"])}
        return code

    def _number_taken(self, key: str) -> bool:
        """Does this number already have an account?"""
        return key in self._numbers

    def confirm(self, number, code, asker: str, now) -> str:
        """The code typed by the asker it was sent for: returns the number's hash, or raises DoorError. A code works
        once, until it runs out, and is dropped after sms_wrong_codes_per_number wrong tries; an asker may type at
        most sms_wrong_codes_per_account_per_day wrong codes a day. One account per number."""
        key = self.number_key(number)
        t = _when(now)
        wrong = self._wrong[asker] = _within_a_day(self._wrong.get(asker, []), t)
        if len(wrong) >= self._settings["sms_wrong_codes_per_account_per_day"]:
            raise DoorError("Too many wrong codes today. Try again tomorrow.")
        pending = self._codes.get(key)
        if pending is None or pending["asker"] != asker or t >= pending["ends"]:
            raise DoorError("Ask for a code first.")
        if not (isinstance(code, str) and hmac.compare_digest(pending["code"], self._code_hash(key, code.strip()))):
            wrong.append(t)
            pending["wrong"] += 1
            if pending["wrong"] >= self._settings["sms_wrong_codes_per_number"]:
                del self._codes[key]
            raise DoorError("That code isn't right.")
        del self._codes[key]
        if self._number_taken(key):
            raise DoorError("That number already has an account.")
        return key

    def bind(self, key: str, person_id: str) -> None:
        self._numbers[key] = person_id


class ClientDoor:
    """A registered AI client (clients.py): known by its id and where its sign-in comes back to."""

    def __init__(self, key: bytes):
        self._key = key
        self._users: dict[str, str] = {}  # hash of (client id, its subject for the user) -> the person

    @staticmethod
    def _registered(client_id, redirect_uri) -> bool:
        """Is this a registered client, coming back to one of its own hosts (https, no port, no user part)?"""
        client = REGISTERED_CLIENTS.get(client_id) if isinstance(client_id, str) else None
        if client is None or not isinstance(redirect_uri, str) or len(redirect_uri) > 512:
            return False
        try:
            parts = urlsplit(redirect_uri)
            port = parts.port
        except ValueError:
            return False
        return parts.scheme == "https" and port is None and "@" not in parts.netloc \
            and parts.hostname in client["redirect_hosts"]

    def _user_taken(self, key: str) -> bool:
        """Does this client's user already have an account?"""
        return key in self._users

    def check(self, client_id, redirect_uri, subject) -> str:
        if not self._registered(client_id, redirect_uri):
            raise DoorError("That isn't a registered AI client. Other clients solve a compute puzzle to sign up.")
        if not (isinstance(subject, str) and 0 < len(subject) <= 255 and subject.isprintable()):
            raise DoorError("The client didn't say who its user is.")
        key = hmac.new(self._key, f"client|{client_id}|{subject}".encode(), hashlib.sha256).hexdigest()
        if self._user_taken(key):
            raise DoorError("That client's user already has an account.")
        return key

    def bind(self, key: str, person_id: str) -> None:
        self._users[key] = person_id


class IdCheck:
    """The ID check (simulated: no document is read). One verified account per identity document."""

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
    """Every door and the ID check, each with its own key."""

    def __init__(self, key: bytes, settings: dict):
        sub = lambda name: hmac.new(key, name.encode(), hashlib.sha256).digest()
        self.settings = settings
        self.pow = ProofOfWork(sub("pow"), settings)
        self.sms = SmsDoor(sub("sms"), settings)
        self.clients = ClientDoor(sub("clients"))
        self.id_check = IdCheck(sub("id_check"))
        self.opened: dict[str, int] = {}  # door -> accounts opened through it (counts only, for the admin panel)

    def check(self, door: str, proof, asker: str, now):
        """Check (and for a compute puzzle, spend) the proof for a door: returns the key to bind once the account is
        made (bind), or None for a door without one. Raises DoorError."""
        proof = proof if isinstance(proof, dict) else {}
        if door == "proof_of_work":
            self.pow.check(proof.get("challenge"), proof.get("counter"), now)
            return None
        if door == "known_client":
            return self.clients.check(proof.get("client_id"), proof.get("redirect_uri"), proof.get("subject"))
        if door == "sms":
            return self.sms.confirm(proof.get("number"), proof.get("code"), asker, now)
        raise DoorError("Choose a way to sign up.")

    def bind(self, door: str, key, person_id: str) -> None:
        if door == "known_client":
            self.clients.bind(key, person_id)
        elif door == "sms":
            self.sms.bind(key, person_id)
        self.opened[door] = self.opened.get(door, 0) + 1
