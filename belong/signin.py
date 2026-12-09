"""Signing in to an account, only with Google (SPEC §2, "Signing in"; TRUST.md #123 to #125 and #129). OPEN SOURCE,
published with the accounts.

Plain data in, plain data out; the HTTP routes are server.py's. Here:

  keyed names Google's account id and its verified email address are kept only as keyed hashes for looking them up
              (google_key, login_key); the address as Google gave it is kept for the account's own page, and Google's
              id never. An address another account already has is neither linked nor said (server.auth_signup).
  limits      SigninLimits, in memory only: Google sign-ins started, per connection per minute. Connection addresses
              (IPv6 by its /64) are held only in memory, never stored.
  Google      google_claims: an ID token's claims, read strictly (RS256, Google's issuer, this client as its audience
              and authorized party, not expired, the nonce this sign-in sent): only Google's account id and, when Google
              says it is verified, the email address come back. pkce_pair for the code exchange.
  origins     account_origin_ok: a sign-up or account change is taken only from Belong's own app or the website, by
              its exact Origin (login CSRF).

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

from .usernames import address_bucket

EMAIL_MAX = 254

PAUSED = "Too many tries. Wait, then try again."
EMAIL_TAKEN = "That email can't be used for a new account."
NOT_EMAIL = "That doesn't look like an email address."

GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CLOCK_SKEW = 60  # seconds


class SigninError(ValueError):
    """A sign-in refused, with its one plain sentence."""


# -- email addresses ---------------------------------------------------------------------------------------------------

_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s.]{2,}")


def normal_email(address) -> str:
    """The address as given, NFKC and trimmed ("" if it isn't text)."""
    return unicodedata.normalize("NFKC", address).strip() if isinstance(address, str) else ""


def email_problems(address) -> str:
    """Why this address isn't kept ("" when it is): one @, a dot in the domain, no spaces or control characters, at most
    EMAIL_MAX characters. Only an address Google says is verified gets here (google_claims)."""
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
    """Google sign-ins started, counted in memory only (thread-safe): GOOGLE_PER_MINUTE per connection a minute."""

    GOOGLE_PER_MINUTE = 10

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._google = {}

    def _trim(self, now: float) -> None:
        if len(self._google) < 20000:
            return
        for k in list(self._google):
            times = self._google[k]
            while times and now - times[0] >= 60:
                times.popleft()
            if not times:
                del self._google[k]

    def google_start(self, peer) -> bool:
        """May this connection start a Google sign-in (counted)? False past GOOGLE_PER_MINUTE a minute."""
        b = address_bucket(peer)
        with self._lock:
            now = self._clock()
            self._trim(now)
            times = self._google.setdefault(b, deque())
            while times and now - times[0] >= 60:
                times.popleft()
            if len(times) >= self.GOOGLE_PER_MINUTE:
                return False
            times.append(now)
            return True


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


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
