"""Continue with Google (SPEC §2, "Signing in"; TRUST.md #125). OPEN SOURCE, published with the accounts.

OpenID Connect's authorization-code flow, with PKCE (S256), a state bound to a cookie of the browser that started it, and
a nonce. Belong asks Google only for "openid email", never for offline access (so there is no renewal token), and
prompts for the account to use. Back from Google, the code is exchanged at Google's token endpoint over https (fixed
address, no redirect followed, 10 s, at most 64 KB read), the ID token's signature is checked against Google's published
keys (jws.verify, RS256 only; the keys cached for at most a day, fetched again once for an unknown key id), and its
claims read strictly (signin.google_claims). What comes back is only Google's account id (the caller keeps it only as a
keyed hash, signin.google_key) and the email address when Google says it is verified. The access token Google sends is
dropped unread; nothing Google sends is logged or kept. Without GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET there is no
client (from_env gives None), no button, and the routes answer as unknown ones.

The one place a socket opens is _http; tests pass post= and get= stubs. Standard library and published modules only.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .jws import b64url_decode, verify as jws_verify
from .signin import SigninError, google_claims

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
SCOPE = "openid email"
TIMEOUT = 10
MAX_BYTES = 64 * 1024
KEYS_MAX_AGE = 24 * 3600
FAILED = "Google's answer couldn't be checked. Try again."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _http(method: str, url: str, body, headers: dict) -> tuple:
    """(status, raw body, Cache-Control) from one of Google's fixed https addresses; never follows a redirect."""
    if url not in (TOKEN_URL, CERTS_URL):
        raise SigninError(FAILED)
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read(MAX_BYTES + 1), resp.headers.get("Cache-Control", "")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read(MAX_BYTES + 1), ""
        finally:
            e.close()
    except (urllib.error.URLError, OSError):
        raise SigninError(FAILED)


def _json(raw) -> dict:
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_BYTES:
        raise SigninError(FAILED)
    try:
        out = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise SigninError(FAILED)
    if not isinstance(out, dict):
        raise SigninError(FAILED)
    return out


class GoogleClient:
    """Google as an identity provider for one OAuth client (its id and secret). post(url, form) and get(url) return
    (status, raw body, Cache-Control); the defaults call _http."""

    def __init__(self, client_id: str, secret: str, post=None, get=None, clock=time.time):
        self.client_id, self._secret = client_id, secret
        self._post = post or (lambda url, form: _http("POST", url, urllib.parse.urlencode(form).encode(),
                                                      {"Content-Type": "application/x-www-form-urlencoded",
                                                       "Accept": "application/json"}))
        self._get = get or (lambda url: _http("GET", url, None, {"Accept": "application/json"}))
        self._clock = clock
        self._keys, self._keys_until = None, 0.0

    def __repr__(self) -> str:  # never the secret
        return "GoogleClient(...)"

    def auth_url(self, redirect_uri: str, state: str, nonce: str, challenge: str) -> str:
        return AUTH_URL + "?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": self.client_id, "redirect_uri": redirect_uri, "scope": SCOPE,
            "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
            "prompt": "select_account"})

    def _jwks(self, refresh: bool = False) -> dict:
        now = self._clock()
        if self._keys is None or refresh or now >= self._keys_until:
            status, raw, cache = self._get(CERTS_URL)
            if status != 200:
                raise SigninError(FAILED)
            keys = _json(raw)
            age = re.search(r"max-age=(\d+)", cache or "")
            self._keys = keys
            self._keys_until = now + min(KEYS_MAX_AGE, int(age.group(1)) if age else 3600)
        return self._keys

    def exchange(self, code, verifier: str, redirect_uri: str, nonce: str) -> tuple:
        """(Google's account id, the verified email address or None) for this code, or SigninError."""
        if not isinstance(code, str) or not 1 <= len(code) <= 2048:
            raise SigninError(FAILED)
        status, raw, _ = self._post(TOKEN_URL, {"grant_type": "authorization_code", "code": code,
                                                "client_id": self.client_id, "client_secret": self._secret,
                                                "redirect_uri": redirect_uri, "code_verifier": verifier})
        if status != 200:
            raise SigninError(FAILED)
        token = _json(raw).get("id_token")  # the access token in the same answer is never read or kept
        if not isinstance(token, str) or token.count(".") != 2:
            raise SigninError(FAILED)
        try:
            header = json.loads(b64url_decode(token.split(".")[0]) or b"null")
        except (ValueError, UnicodeDecodeError):
            raise SigninError(FAILED)
        payload = jws_verify(token, self._jwks())
        if payload is None and isinstance(header, dict) and header.get("kid") is not None:
            payload = jws_verify(token, self._jwks(refresh=True))  # Google turned its keys over: once more
        if payload is None:
            raise SigninError(FAILED)
        return google_claims(payload, header, self.client_id, nonce, self._clock())


def from_env(environ=None, **kw):
    """A GoogleClient when both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set, else None."""
    env = os.environ if environ is None else environ
    cid, secret = (env.get("GOOGLE_CLIENT_ID") or "").strip(), (env.get("GOOGLE_CLIENT_SECRET") or "").strip()
    return GoogleClient(cid, secret, **kw) if cid and secret else None
