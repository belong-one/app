"""Signing in to an account with an email address and a password, or with Google (SPEC §2, "Signing in"; TRUST.md #123
to #125 and #129). OPEN SOURCE, published with the accounts.

Plain data in, plain data out; the HTTP routes are server.py's. Here:

  passwords   kept only as scrypt(HMAC-SHA256(account key, "pw:" + password)) with a random salt of their own
              (hash_password): n=2**15, r=8, p=1, 32 bytes. The account key is kept apart from the database, so a copy
              of the database alone can't be tried offline. Compared in constant time (check_password); an address no
              account has is checked against a fixed stand-in hash, so it costs the same work. At most SCRYPT_AT_ONCE
              run at once, so they can't be used to use up the server's memory.
  the rules   a password 10 to 128 characters, not one of the common ones (common_passwords.txt and a few shapes:
              one character repeated, a run of digits or letters, a keyboard row) and not containing the username or
              the email address's own part (password_problems); an email address as a sign-in name only, never
              confirmed (email_problems: one @, a dot in the domain, no spaces, at most 254 characters).
  keyed names the sign-in address and Google's account id are kept only as keyed hashes for looking them up
              (login_key, google_key); the address as typed is kept for the account's own page, and Google's id never.
  limits      SigninLimits, in memory only: wrong tries per address and connection, per connection, and per address
              across every connection (a looser ceiling, so nobody can lock someone else out from one connection);
              the answer for an address already in use, per connection per day; Google sign-ins started, per
              connection per minute. Connection addresses (IPv6 by its /64) are held only in memory, never stored.
  Google      google_claims: an ID token's claims, read strictly (RS256, Google's issuer, this client as its audience
              and authorized party, not expired, the nonce this sign-in sent): only Google's account id and, when Google
              says it is verified, the email address come back. pkce_pair for the code exchange.
  origins     account_origin_ok: a sign-in, sign-up or account change is taken only from Belong's own app or the
              website, by its exact Origin (login CSRF).

Standard library only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path

from .usernames import address_bucket

SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_LEN = 2 ** 15, 8, 1, 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
SCRYPT_AT_ONCE = 4
_SCRYPT_SLOTS = threading.BoundedSemaphore(SCRYPT_AT_ONCE)
PASSWORD_MIN, PASSWORD_MAX = 10, 128
EMAIL_MAX = 254

MISMATCH = "That email and password don't match."
PAUSED = "Too many tries. Wait, then try again."
EMAIL_TAKEN = "That email can't be used for a new account."
NOT_EMAIL = "That doesn't look like an email address."
SHORT = f"A password needs at least {PASSWORD_MIN} characters."
LONG = f"A password can have at most {PASSWORD_MAX} characters."
COMMON = "That password is too common. Choose another."
HAS_NAME = "A password can't contain your username or email address."
TWICE = "The two passwords aren't the same."

GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CLOCK_SKEW = 60  # seconds


class SigninError(ValueError):
    """A sign-in refused, with its one plain sentence."""


# -- passwords --------------------------------------------------------------------------------------------------------

def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _derive(password: str, key: bytes, salt: bytes) -> bytes:
    peppered = hmac.new(key, b"pw:" + password.encode("utf-8", "surrogatepass"), hashlib.sha256).digest()
    with _SCRYPT_SLOTS:
        return hashlib.scrypt(peppered, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=SCRYPT_MAXMEM,
                              dklen=SCRYPT_LEN)


def hash_password(password: str, key: bytes) -> str:
    """What is kept for a password: "scrypt$<log2 n>$<r>$<p>$<salt>$<hash>", the salt 16 random bytes."""
    if not isinstance(password, str):
        raise SigninError(SHORT)
    salt = secrets.token_bytes(16)
    return f"scrypt${SCRYPT_N.bit_length() - 1}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(_derive(password, key, salt))}"


# The stand-in an address with no password is checked against, so it takes the same work as a real one: a random salt
# and random "hash" bytes, in the stored shape, that no password derives to.
_DUMMY = (f"scrypt${SCRYPT_N.bit_length() - 1}${SCRYPT_R}${SCRYPT_P}${_b64(secrets.token_bytes(16))}$"
          f"{_b64(secrets.token_bytes(SCRYPT_LEN))}")


def _dummy() -> str:
    return _DUMMY


def check_password(password, stored, key: bytes) -> bool:
    """Whether the password is the one this stored hash was made from, compared in constant time. With no stored hash
    (or one not in the right shape) the stand-in is checked instead, the same work, and the answer is False."""
    real = isinstance(stored, str) and _parse(stored) is not None
    parsed = _parse(stored if real else _dummy())
    salt, want = parsed
    given = password if isinstance(password, str) and len(password) <= PASSWORD_MAX * 4 else ""
    got = _derive(given, key, salt)
    return hmac.compare_digest(got, want) and real and bool(given)


def _parse(stored):
    if not isinstance(stored, str):
        return None
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt" or parts[1:4] != [str(SCRYPT_N.bit_length() - 1), str(SCRYPT_R),
                                                                   str(SCRYPT_P)]:
        return None
    try:
        salt, want = _unb64(parts[4]), _unb64(parts[5])
    except (ValueError, TypeError):
        return None
    return (salt, want) if len(salt) == 16 and len(want) == SCRYPT_LEN else None


_COMMON: set = set()
_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm", "abcdefghijklmnopqrstuvwxyz")


def common_passwords() -> set:
    """The common passwords Belong refuses (common_passwords.txt, one a line, case folded)."""
    if not _COMMON:
        path = Path(__file__).with_name("common_passwords.txt")
        _COMMON.update(line.strip().casefold() for line in path.read_text(encoding="utf-8").splitlines()
                       if line.strip() and not line.startswith("#"))
    return _COMMON


def _shape_common(folded: str) -> bool:
    """One character over and over, or a run along a keyboard row, the alphabet or the digits (either way)."""
    if len(set(folded)) <= 2:
        return True
    core = re.sub(r"[^a-z0-9]", "", folded)
    for row in _ROWS:
        for text in (row, row[::-1]):
            if len(core) >= 6 and core in (text * 3):
                return True
    return False


def password_problems(password, email: str = "", username: str = "") -> list:
    """Why this password can't be used, in plain sentences (empty when it can)."""
    if not isinstance(password, str) or len(password) < PASSWORD_MIN:
        return [SHORT]
    if len(password) > PASSWORD_MAX:
        return [LONG]
    folded = unicodedata.normalize("NFKC", password).casefold()
    out = []
    if folded in common_passwords() or _shape_common(folded):
        out.append(COMMON)
    names = [str(username or "").casefold(), str(email or "").split("@")[0].casefold()]
    if any(len(n) >= 3 and n in folded for n in names):
        out.append(HAS_NAME)
    return out


# -- email addresses as sign-in names -------------------------------------------------------------------------------

_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s.]{2,}")


def normal_email(address) -> str:
    """The address as typed, NFKC and trimmed ("" if it isn't text)."""
    return unicodedata.normalize("NFKC", address).strip() if isinstance(address, str) else ""


def email_problems(address) -> str:
    """Why this can't be a sign-in name ("" when it can): one @, a dot in the domain, no spaces or control characters,
    at most EMAIL_MAX characters. It is never confirmed: it is the name the account signs in with."""
    a = normal_email(address)
    if not a or len(a) > EMAIL_MAX or any(unicodedata.category(c)[0] == "C" for c in a) or not _EMAIL.fullmatch(a):
        return NOT_EMAIL
    return ""


def login_key(key: bytes, address) -> str:
    """The keyed hash an address is looked up by (case and look-alike forms folded)."""
    return hmac.new(key, ("login:" + normal_email(address).casefold()).encode(), hashlib.sha256).hexdigest()


def google_key(key: bytes, sub: str) -> str:
    """The keyed hash a Google account id is looked up by. Google's id itself is never kept."""
    return hmac.new(key, ("google:" + sub).encode(), hashlib.sha256).hexdigest()


# -- limits -----------------------------------------------------------------------------------------------------------

class SigninLimits:
    """Wrong tries and answers, counted in memory only (thread-safe):
      per (address, connection): PER_PAIR wrong tries in WINDOW, then that address pauses from that connection;
      per connection: PER_BUCKET wrong tries in WINDOW, then it pauses for every address;
      per address across every connection: PER_KEY_CEILING in an hour, then the address pauses everywhere (a looser
      ceiling, so one connection can't lock someone else out);
      "That email can't be used" answers: TAKEN_PER_DAY per connection a day;
      Google sign-ins started: GOOGLE_PER_MINUTE per connection a minute."""

    WINDOW = 15 * 60
    PER_PAIR, PER_BUCKET, PER_KEY_CEILING = 5, 20, 50
    TAKEN_PER_DAY = 20
    GOOGLE_PER_MINUTE = 10

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._pair, self._bucket, self._key, self._taken, self._google = {}, {}, {}, {}, {}

    @staticmethod
    def _recent(table: dict, k, now: float, window: float) -> deque:
        times = table.get(k)
        if times is None:
            return deque()
        while times and now - times[0] >= window:
            times.popleft()
        if not times:
            del table[k]
            return deque()
        return times

    def _trim(self, now: float) -> None:
        if sum(map(len, (self._pair, self._bucket, self._key, self._taken, self._google))) < 20000:
            return
        for table, window in ((self._pair, self.WINDOW), (self._bucket, self.WINDOW), (self._key, 3600),
                              (self._taken, 86400), (self._google, 60)):
            for k in list(table):
                self._recent(table, k, now, window)

    def paused(self, key_hash: str, peer) -> bool:
        """Is this address paused from this connection (by any of the three counts)?"""
        b = address_bucket(peer)
        with self._lock:
            now = self._clock()
            return (len(self._recent(self._pair, (key_hash, b), now, self.WINDOW)) >= self.PER_PAIR
                    or len(self._recent(self._bucket, b, now, self.WINDOW)) >= self.PER_BUCKET
                    or len(self._recent(self._key, key_hash, now, 3600)) >= self.PER_KEY_CEILING)

    def failed(self, key_hash: str, peer) -> None:
        b = address_bucket(peer)
        with self._lock:
            now = self._clock()
            self._trim(now)
            for table, k in ((self._pair, (key_hash, b)), (self._bucket, b), (self._key, key_hash)):
                table.setdefault(k, deque()).append(now)

    def succeeded(self, key_hash: str, peer) -> None:
        """A right password clears that address's count from that connection (never the others)."""
        with self._lock:
            self._pair.pop((key_hash, address_bucket(peer)), None)

    def _capped(self, table: dict, peer, window: float, cap: int) -> bool:
        b = address_bucket(peer)
        with self._lock:
            now = self._clock()
            self._trim(now)
            times = self._recent(table, b, now, window)
            if len(times) >= cap:
                return False
            table.setdefault(b, times).append(now)
            return True

    def taken_answer(self, peer) -> bool:
        """May this connection be told an address is in use (counted)? False past TAKEN_PER_DAY a day."""
        return self._capped(self._taken, peer, 86400, self.TAKEN_PER_DAY)

    def google_start(self, peer) -> bool:
        """May this connection start a Google sign-in (counted)? False past GOOGLE_PER_MINUTE a minute."""
        return self._capped(self._google, peer, 60, self.GOOGLE_PER_MINUTE)


# -- Google -----------------------------------------------------------------------------------------------------------

def google_claims(payload, header, client_id: str, nonce: str, now: float) -> tuple:
    """(Google's account id, the email address if Google says it is verified, else None) from an ID token whose
    signature jws.verify already checked, or SigninError. Read strictly: alg RS256; iss Google's; aud exactly this
    client (a list must hold it, and then azp must be this client); azp, when there, this client; not expired (a minute's
    grace); not issued in the future; nonce exactly the one this sign-in sent; sub a string of 1 to 255 characters."""
    refuse = SigninError("Google's answer couldn't be checked. Try again.")
    if not isinstance(payload, dict) or not isinstance(header, dict) or header.get("alg") != "RS256":
        raise refuse
    if not isinstance(client_id, str) or not client_id or not isinstance(nonce, str) or not nonce:
        raise refuse
    if payload.get("iss") not in GOOGLE_ISSUERS:
        raise refuse
    aud, azp = payload.get("aud"), payload.get("azp")
    if isinstance(aud, list):
        if client_id not in aud or azp != client_id:
            raise refuse
    elif aud != client_id:
        raise refuse
    if azp is not None and azp != client_id:
        raise refuse
    exp, iat = payload.get("exp"), payload.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= now - CLOCK_SKEW:
        raise refuse
    if isinstance(iat, bool) or not isinstance(iat, (int, float)) or iat > now + CLOCK_SKEW:
        raise refuse
    got = payload.get("nonce")
    if not isinstance(got, str) or not hmac.compare_digest(got.encode(), nonce.encode()):
        raise refuse
    sub = payload.get("sub")
    if not isinstance(sub, str) or not 1 <= len(sub) <= 255:
        raise refuse
    email = payload.get("email")
    verified = payload.get("email_verified") is True or payload.get("email_verified") == "true"
    email = normal_email(email) if verified and isinstance(email, str) and not email_problems(email) else None
    return sub, email


def pkce_pair() -> tuple:
    """(code verifier of 64 characters, its S256 challenge)."""
    verifier = secrets.token_urlsafe(48)
    return verifier, _b64(hashlib.sha256(verifier.encode()).digest())


# -- where a sign-in may come from ------------------------------------------------------------------------------------

def account_origin_ok(origin, fetch_site, own: str, site: str) -> bool:
    """Whether a sign-in, sign-up or account request may be taken: its Origin must be there and be exactly Belong's own
    app (own) or the website (site), and Sec-Fetch-Site, when sent, same-origin or same-site. A request with neither
    header, or from anywhere else, is refused."""
    if not isinstance(origin, str) or origin.strip() not in {o for o in (own, site) if o}:
        return False
    if fetch_site is not None and fetch_site.strip().lower() not in ("same-origin", "same-site"):
        return False
    return True
