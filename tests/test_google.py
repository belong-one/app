"""Continue with Google (belong/google_signin.py, signin.google_claims, server.py's /auth/google/...; TRUST.md #125):
a stub stands in for Google (its token endpoint and its keys, signed with RFC 7515's published example key), so nothing
leaves this computer. What Google is asked, what comes back, and that only a keyed hash of Google's id is kept."""
from __future__ import annotations

import json
import os
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from belong import google_signin, server, signin
from tests.oauth_helpers import RFC_JWK, sign
from tests.test_account_site import SITE, Site
from tests.helpers import born

CLIENT = "client-a.apps.googleusercontent.com"


class FakeGoogle:
    """Google's token endpoint and keys: the token it hands back carries the nonce the sign-in sent."""

    def __init__(self, sub="10987654321", email="ada@example.org", verified=True):
        self.sub, self.email, self.verified = sub, email, verified
        self.nonce, self.posted, self.gets = None, [], 0

    def client(self):
        return google_signin.GoogleClient(CLIENT, "s3cret-not-shown", post=self.post, get=self.get)

    def get(self, url):
        self.gets += 1
        return 200, json.dumps({"keys": [{**RFC_JWK, "kid": "k1", "alg": "RS256"}]}).encode(), "max-age=600"

    def post(self, url, form):
        self.posted.append((url, dict(form)))
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "aud": CLIENT, "azp": CLIENT, "sub": self.sub, "iat": now,
                  "exp": now + 600, "nonce": self.nonce, "email": self.email, "email_verified": self.verified}
        return 200, json.dumps({"id_token": sign({"alg": "RS256", "kid": "k1"}, claims),
                                "access_token": "ya29.not-kept", "token_type": "Bearer"}).encode(), ""


class Claims(unittest.TestCase):
    def test_only_a_token_for_this_client_and_this_sign_in(self):
        now, nonce = 1_800_000_000, "n1"
        good = {"iss": "accounts.google.com", "aud": CLIENT, "sub": "42", "exp": now + 60, "iat": now, "nonce": nonce,
                "email": "ada@example.org", "email_verified": True}
        self.assertEqual(signin.google_claims(good, {"alg": "RS256"}, CLIENT, nonce, now), ("42", "ada@example.org"))
        self.assertEqual(signin.google_claims({**good, "email_verified": False}, {"alg": "RS256"}, CLIENT, nonce, now),
                         ("42", None))  # an address Google hasn't verified isn't taken
        for bad in ({**good, "aud": "other"}, {**good, "aud": [CLIENT, "other"]}, {**good, "azp": "other"},
                    {**good, "iss": "https://evil.example"}, {**good, "nonce": "n2"}, {**good, "exp": now - 120},
                    {**good, "iat": now + 120}, {**good, "sub": 42}, {**good, "sub": ""}):
            with self.assertRaises(signin.SigninError):
                signin.google_claims(bad, {"alg": "RS256"}, CLIENT, nonce, now)
        with self.assertRaises(signin.SigninError):
            signin.google_claims(good, {"alg": "HS256"}, CLIENT, nonce, now)

    def test_pkce_is_s256(self):
        import base64
        import hashlib
        verifier, challenge = signin.pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertEqual(challenge, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode())

    def test_no_keys_no_google(self):
        self.assertIsNone(google_signin.from_env({}))
        self.assertIsNone(google_signin.from_env({"GOOGLE_CLIENT_ID": "x"}))
        self.assertNotIn("s3cret", repr(google_signin.from_env({"GOOGLE_CLIENT_ID": "x", "GOOGLE_CLIENT_SECRET": "s3cret"})))
        with self.assertRaises(signin.SigninError):  # the one socket opens only to Google's two fixed addresses
            google_signin._http("GET", "https://evil.example/", None, {})


class OverHttp(Site):
    def setUp(self):
        super().setUp()
        self.google = FakeGoogle()
        patch = mock.patch.object(server, "GOOGLE", self.google.client())
        patch.start()
        self.addCleanup(patch.stop)

    def go(self, b=None):
        """The browser through Google: start, then back with the code (the stub's token carries the nonce)."""
        b = b or self.page()
        status, _ = b.get("/auth/google/start?to=dashboard")
        self.assertEqual(status, 302)
        url = urlsplit(b.last_headers["Location"])
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", google_signin.AUTH_URL)
        self.assertEqual((q["scope"], q["code_challenge_method"], q["response_type"]), ("openid email", "S256", "code"))
        self.assertNotIn("access_type", q)  # no offline access: no renewal token
        self.google.nonce = q["nonce"]
        status, _ = b.get(f"/auth/google/callback?code=abc&state={q['state']}")
        return b, status, b.last_headers.get("Location")

    def test_a_new_person_finishes_on_the_website_then_signs_in_with_google(self):
        b, status, where = self.go()
        self.assertEqual((status, where), (303, SITE + "/signin.html#finish"))
        site = self.site()
        site.jar = dict(b.jar)
        self.assertEqual(site.post("/auth/pending", {})[1], {"pending": True})
        status, p = site.post("/auth/puzzle", {"for": "signup"})
        from tests.test_account_site import solve
        status, out = site.post("/auth/signup", {"via": "google", "name": "Ada", "birthday": born(31), "gender": "woman",
                                                 "proof": solve(p["puzzle"])})
        self.assertEqual((status, out), (200, {"next": "/"}))
        posted = self.google.posted[-1][1]
        self.assertEqual((posted["grant_type"], posted["client_id"]), ("authorization_code", CLIENT))
        self.assertIn("code_verifier", posted)
        page = self.page(site.jar).get("/me/state")[1]["account"]
        self.assertEqual((page["google"], page["login_email"], page["password_set"]), (True, "ada@example.org", False))
        dump = "\n".join(self.store._db.iterdump())
        for never in (self.google.sub, "ya29", "s3cret"):
            self.assertNotIn(never, dump)
        again, status, where = self.go()
        self.assertEqual((status, where), (303, server.site_origin() + "/"))  # the same Google account: signed in, back
        # to the website, whose menu is now the account's
        self.assertTrue(self.page(again.jar).get("/auth/whoami")[1]["signed_in"])
        self.assertEqual(self.store.count(), 1)

    def test_someone_elses_typed_address_is_neither_linked_nor_refused(self):
        self.sign_up(email="ada@example.org", name="Eve")  # someone typed Ada's address first
        b, status, where = self.go()
        site = self.site()
        site.jar = dict(b.jar)
        status, p = site.post("/auth/puzzle", {"for": "signup"})
        from tests.test_account_site import solve
        status, out = site.post("/auth/signup", {"via": "google", "name": "Ada", "birthday": born(31), "gender": "woman",
                                                 "proof": solve(p["puzzle"])})
        self.assertEqual(status, 200, out)
        page = self.page(site.jar).get("/me/state")[1]["account"]
        self.assertEqual((page["first_name"], page["login_email"]), ("Ada", None))
        self.assertEqual(self.store.count(), 2)

    def test_a_return_without_its_cookie_or_state_or_twice_signs_nobody_in(self):
        b = self.page()
        b.get("/auth/google/start?to=dashboard")
        q = {k: v[0] for k, v in parse_qs(urlsplit(b.last_headers["Location"]).query).items()}
        self.google.nonce = q["nonce"]
        stranger = self.page()  # the attacker's own state, in a browser that never started it
        stranger.get(f"/auth/google/callback?code=abc&state={q['state']}")
        self.assertEqual(stranger.last_headers["Location"], SITE + "/signin.html#google-failed")
        b.get("/auth/google/callback?code=abc&state=wrong")
        self.assertEqual(b.last_headers["Location"], SITE + "/signin.html#google-failed")
        self.assertEqual(self.google.posted, [])  # no code was exchanged
        cross = self.page()
        self.assertEqual(cross.request("GET", "/auth/google/start", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_without_keys_there_is_no_google(self):
        with mock.patch.object(server, "GOOGLE", None):
            self.assertFalse(self.site().get("/auth/whoami")[1]["google"])
            self.assertEqual(self.page().get("/auth/google/start")[0], 404)
            self.assertEqual(self.page().get("/auth/google/callback?code=x&state=y")[0], 404)
        self.assertTrue(self.site().get("/auth/whoami")[1]["google"])


if __name__ == "__main__":
    unittest.main()
