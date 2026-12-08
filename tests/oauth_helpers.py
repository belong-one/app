"""Helpers for the person's own AI (oauth.py, jws.py): RFC 7515's RS256 example key (its private exponent is
published, so tests can sign with it), a signer, and an in-process authorization server over a fresh account store.
No network: client documents come from a stub fetcher."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import weakref
from urllib.parse import parse_qs, urlsplit

from belong import jws, oauth
from belong.accounts import AccountStore

# RFC 7515, appendix A.2: the RSA key and the signature of its example (header {"alg":"RS256"}).
RFC_N = ("ofgWCuLjybRlzo0tZWJjNiuSfb4p4fAkd_wWJcyQoTbji9k0l8W26mPddxHmfHQp-Vaw-4qPCJrcS2mJPMEzP1Pt0Bm4d4QlL-yRT-SFd2lZS-pC"
         "gNMsD1W_YpRPEwOWvG6b32690r2jZ47soMZo9wGzjb_7OMg0LOL-bSf63kpaSHSXndS5z5rexMdbBYUsLA9e-KXBdQOS-UTo7WTBEMa2R2CapH"
         "g665xsmtdVMTBQY4uDZlxvb3qCo5ZwKh9kG4LT6_I5IhlJH7aGhyxXFvUK-DWNmoudF8NAco9_h9iaGNj8q2ethFkMLs91kzk2PAcDTW9gb54h4F"
         "RWyuXpoQ")
RFC_E = "AQAB"
RFC_D = ("Eq5xpGnNCivDflJsRQBXHx1hdR1k6Ulwe2JZD50LpXyWPEAeP88vLNO97IjlA7_GQ5sLKMgvfTeXZx9SE-7YwVol2NXOoAJe46sui395IW_GO-p"
         "WJ1O0BkTGoVEn2bKVRUCgu-GjBVaYLU6f3l9kJfFNS3E0QbVdxzubSu3Mkqzjkn439X0M_V51gfpRLI9JYanrC4D4qAdGcopV_0ZHHzQlBjudU2Q"
         "vXt4ehNYTCBr6XCLQUShb1juUO1ZdiYoFaFQT5Tw8bGUl_x_jTj3ccPDVZFD9pIuhLhBOneufuBiB4cS98l2SR_RQyGWSeWjnczT0QU91p1DhOVR"
         "uOopznQ")
RFC_TOKEN = ("eyJhbGciOiJSUzI1NiJ9.eyJpc3MiOiJqb2UiLA0KICJleHAiOjEzMDA4MTkzODAsDQogImh0dHA6Ly9leGFtcGxlLmNvbS9pc19yb290Ijp0"
             "cnVlfQ.cC4hiUPoj9Eetdgtv3hF80EGrhuB__dzERat0XF9g2VtQgr9PJbu3XOiZj5RZmh7AAuHIm4Bh-0Qc_lF5YKt_O8W2Fp5jujGbds9uJdb"
             "F9CUAr7t1dnZcAcQjbKBYNX4BAynRFdiuB--f_nZLgrnbyTyWzO75vRK5h6xBArLIARNPvkSjtQBMHlb1L07Qe7K0GarZRmB_eSN9383LcOLn6_d"
             "O--xi12jzDwusC-eOkHWEsqtFZESc6BfI7noOPqvhJ1phCnvWh6IeYI2w9QOYEUipUTI8np6LbgGY9Fs98rqVt5AXLIhWkWywlVmtVrBp0igcN_Io"
             "ypGlUPQGe77Rw")
RFC_JWK = {"kty": "RSA", "n": RFC_N, "e": RFC_E}
NOW = 1_800_000_000.0  # 2027-01-15
ISSUER = "https://belong.test"


def _int(text: str) -> int:
    return int.from_bytes(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)), "big")


def sign(header: dict, payload: dict, n: str = RFC_N, d: str = RFC_D) -> str:
    """A compact JWS signed with RS256 by this key (textbook PKCS#1 v1.5, as jws.py checks it)."""
    head = jws.b64url(json.dumps(header, separators=(",", ":")).encode())
    body = jws.b64url(json.dumps(payload, separators=(",", ":")).encode())
    nn = _int(n)
    k = (nn.bit_length() + 7) // 8
    em = jws._encoded(hashlib.sha256(f"{head}.{body}".encode()).digest(), k)
    sig = pow(int.from_bytes(em, "big"), _int(d), nn).to_bytes(k, "big")
    return f"{head}.{body}.{jws.b64url(sig)}"


def facts(name: str = "Ada") -> dict:
    return {"first_name": name, "age_band": "30-34", "gender": "woman", "door": "sms", "verified": False,
            "plan": "free", "settings": {}, "front": "ai"}


def verifier() -> tuple:
    v = secrets.token_urlsafe(48)
    return v, jws.b64url(hashlib.sha256(v.encode()).digest())


class Clock:
    def __init__(self, t: float = NOW):
        self.t = t

    def __call__(self) -> float:
        return self.t


class Server:
    """An authorization server over a fresh account store, its clock held still unless moved."""

    def __init__(self, documents: dict = None, known_ais=None):
        self.store = AccountStore(":memory:")
        weakref.finalize(self, self.store.close)
        self.clock = Clock()
        self.events = []
        self.documents = dict(documents or {})
        self.fetched = []
        self.oauth = oauth.OAuth(self.store, b"k" * 32, fetch=self.fetch, clock=self.clock,
                                 on_event=lambda kind, grant: self.events.append((kind, grant["id"])),
                                 known_ais=known_ais)
        self.account = self.store.create(facts(), "2027-01-15T00:00:00Z")

    def fetch(self, url, peer=None):
        self.fetched.append(url)
        if url not in self.documents:
            raise RuntimeError("no such document")
        return self.documents[url]

    def register(self, redirect="https://agent.example/cb", name="Agent"):
        return self.oauth.register({"redirect_uris": [redirect], "client_name": name})["client_id"]

    def authorize(self, client_id, redirect="https://agent.example/cb", issuer=ISSUER, **more):
        v, challenge = verifier()
        params = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
                  "code_challenge": challenge, "code_challenge_method": "S256", "state": "s1", **more}
        key, cookie = self.oauth.authorize({k: x for k, x in params.items() if x is not None}, issuer, "198.51.100.7")
        return key, cookie, v

    def code(self, client_id, redirect="https://agent.example/cb", issuer=ISSUER, account=None, **more):
        key, cookie, v = self.authorize(client_id, redirect, issuer, **more)
        self.oauth.bind(key, cookie, account or self.account)
        url, _ = self.oauth.approve(key, cookie, account or self.account)
        return parse_qs(urlsplit(url).query)["code"][0], v, url

    def token(self, client_id, redirect="https://agent.example/cb", issuer=ISSUER, peer=None, **form):
        code, v, _ = self.code(client_id, redirect, issuer)
        sent = {"grant_type": "authorization_code", "code": code, "client_id": client_id, "code_verifier": v, **form}
        return self.oauth.token({k: [x] for k, x in sent.items()}, issuer, peer)

    def refresh(self, client_id, refresh_token, issuer=ISSUER, peer=None, **form):
        sent = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id, **form}
        return self.oauth.token({k: [x] for k, x in sent.items()}, issuer, peer)


GOOGLE_CLIENT = "client-a.apps.googleusercontent.com"


class FakeGoogle:
    """Google's token endpoint and keys (no network): the token it hands back carries the nonce the sign-in sent, and
    the sub and email set on it (email None: an address Google hasn't verified)."""

    def __init__(self, sub="10987654321", email="ada@example.org", verified=True):
        self.sub, self.email, self.verified = sub, email, verified
        self.nonce, self.posted, self.gets = None, [], 0

    def client(self):
        from belong import google_signin
        return google_signin.GoogleClient(GOOGLE_CLIENT, "s3cret-not-shown", post=self.post, get=self.get)

    def get(self, url):
        self.gets += 1
        return 200, json.dumps({"keys": [{**RFC_JWK, "kid": "k1", "alg": "RS256"}]}).encode(), "max-age=600"

    def post(self, url, form):
        import time
        self.posted.append((url, dict(form)))
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "aud": GOOGLE_CLIENT, "azp": GOOGLE_CLIENT, "sub": self.sub,
                  "iat": now, "exp": now + 600, "nonce": self.nonce, "email": self.email or "unverified@example.org",
                  "email_verified": self.verified and self.email is not None}
        return 200, json.dumps({"id_token": sign({"alg": "RS256", "kid": "k1"}, claims),
                                "access_token": "ya29.not-kept", "token_type": "Bearer"}).encode(), ""
