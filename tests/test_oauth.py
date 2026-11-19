"""oauth.py and the store's connections (SPEC §2, "Your own AI"; TRUST.md #1, #110 to #115): metadata per address,
registration, every authorize check, codes, tokens bound to their address, renewal with rotation and reuse, expiry,
revocation, a known AI only with its company's signature, and accounts a connection keeps reachable. No network."""
from __future__ import annotations

import time
import unittest
from urllib.parse import parse_qs, urlsplit

from belong import accounts, oauth, warden as warden_module
from belong.oauth import OAuthError, PageError, RedirectError
from tests.oauth_helpers import ISSUER, NOW, RFC_JWK, Server, facts, sign, verifier

CHATGPT = "https://chatgpt.com/connector_platform_oauth_redirect"
SIGNING_ID = "https://claude.ai/oauth/test/confidential_client"
CLAUDE_CB = "https://claude.ai/api/mcp/auth_callback"
# A sandbox list with a signing document, as a company would publish one (no real company's id is guessed).
KNOWN = {"anthropic-claude": {"maker": "Anthropic", "name": "Claude", "redirect_uris": (CLAUDE_CB,),
                              "redirect_patterns": (), "client_ids": (), "signing_client_ids": (SIGNING_ID,),
                              "source": "https://claude.com/docs/connectors/building/authentication"},
         "openai-chatgpt": oauth.KNOWN_AIS["openai-chatgpt"]}
SIGNING_DOC = {"client_id": SIGNING_ID, "client_name": "Claude", "redirect_uris": [CLAUDE_CB],
               "token_endpoint_auth_method": "private_key_jwt", "jwks": {"keys": [dict(RFC_JWK, kid="c1")]}}


def assertion(issuer=ISSUER, **claims):
    body = {"iss": SIGNING_ID, "sub": SIGNING_ID, "aud": issuer + "/oauth/token", "iat": int(NOW), "exp": int(NOW) + 60,
            "jti": str(time.perf_counter_ns()), **claims}
    return sign({"alg": "RS256", "kid": "c1"}, body)


def signed(**claims) -> dict:
    return {"client_assertion_type": oauth.ASSERTION_TYPE, "client_assertion": assertion(**claims)}


class Metadata(unittest.TestCase):
    def test_per_address_and_as_the_specifications_ask(self):
        r = oauth.resource_metadata("https://belong.one")
        self.assertEqual((r["resource"], r["authorization_servers"]), ("https://belong.one/mcp", ["https://belong.one"]))
        self.assertNotIn("offline_access", r["scopes_supported"])
        self.assertEqual(oauth.resource_metadata("https://belong.one", trailing=True)["resource"],
                         "https://belong.one/mcp/")
        m = oauth.server_metadata("https://34-66-86-34.sslip.io")
        self.assertEqual(m["issuer"], "https://34-66-86-34.sslip.io")
        self.assertTrue(all(m[k].startswith("https://34-66-86-34.sslip.io/oauth/") for k in
                            ("authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint")))
        self.assertEqual(m["code_challenge_methods_supported"], ["S256"])
        self.assertIn("none", m["token_endpoint_auth_methods_supported"])
        self.assertTrue(m["client_id_metadata_document_supported"])
        self.assertTrue(m["authorization_response_iss_parameter_supported"])
        self.assertIn("offline_access", m["scopes_supported"])
        self.assertNotIn("account:manage", m["scopes_supported"])

    def test_the_consent_lines_are_the_wardens(self):
        self.assertEqual([line for _, line in oauth.SCOPE_LINES], list(warden_module.AI_CONSENT_LINES))
        self.assertEqual(set(oauth.SCOPES) | {oauth.OFFLINE}, set(warden_module.AI_SCOPE_WORDS))


class Registration(unittest.TestCase):
    def test_stateless_ids_that_carry_their_redirects_under_a_mac(self):
        s = Server()
        out = s.oauth.register({"redirect_uris": ["https://agent.example/cb"], "client_name": "Agent"})
        self.assertEqual(out["token_endpoint_auth_method"], "none")
        self.assertNotIn("client_secret", out)
        client = s.oauth.dcr_client(out["client_id"])
        self.assertEqual((client.redirect_uris, client.name), (("https://agent.example/cb",), "Agent"))
        self.assertEqual(s.store._db.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0], 0)
        s.clock.t += 400 * 86400
        self.assertIsNotNone(s.oauth.dcr_client(out["client_id"]))  # never runs out: it stores nothing

    def test_a_forged_or_changed_id_is_refused(self):
        s = Server()
        cid = s.register()
        body, mac = cid[3:].split(".")
        forged = oauth.b64url(b'{"n":"Agent","r":["https://evil.example/cb"],"t":1}')
        for bad in (f"cl_{forged}.{mac}", f"cl_{body}.{'A' * 32}", cid + "x", "cl_", "agent", None):
            self.assertIsNone(s.oauth.dcr_client(bad), bad)
        other = oauth.OAuth(s.store, b"j" * 32)
        self.assertIsNone(other.dcr_client(cid))

    def test_the_rules_of_a_registration(self):
        s = Server()
        for body in ({"redirect_uris": []}, {"redirect_uris": ["http://agent.example/cb"]},
                     {"redirect_uris": ["https://agent.example/cb#x"]}, {"redirect_uris": ["https://*.example/cb"]},
                     {"redirect_uris": ["https://u@agent.example/cb"]}, {"redirect_uris": ["x"] * 11},
                     {"redirect_uris": ["https://a.example/cb"], "client_name": "Belong helper"},
                     {"redirect_uris": ["https://a.example/cb"], "client_name": "B3l0ng"},
                     {"redirect_uris": ["https://a.example/cb"], "grant_types": ["client_credentials"]}, [], "x"):
            with self.assertRaises(OAuthError, msg=body):
                s.oauth.register(body)
        for ok in ("http://127.0.0.1/cb", "http://localhost:33418/cb", "http://[::1]/cb"):
            s.oauth.register({"redirect_uris": [ok]})

    def test_another_auth_method_asked_for_is_registered_as_public(self):
        s = Server()
        for method in ("client_secret_post", "client_secret_basic", "private_key_jwt"):
            out = s.oauth.register({"redirect_uris": ["https://a.example/cb"], "client_name": "Claude",
                                    "token_endpoint_auth_method": method})
            self.assertEqual(out["token_endpoint_auth_method"], "none")
            self.assertNotIn("client_secret", out)
            self.assertEqual(s.oauth.dcr_client(out["client_id"]).auth_method, "none")

    def test_one_address_never_uses_up_everyones_allowance(self):
        s = Server()
        for _ in range(oauth.REGISTER_PER_PEER_PER_MINUTE):
            s.oauth.register({"redirect_uris": ["https://a.example/cb"]}, "203.0.113.9")
        with self.assertRaises(OAuthError) as e:
            s.oauth.register({"redirect_uris": ["https://a.example/cb"]}, "203.0.113.9")
        self.assertEqual(e.exception.status, 429)
        s.oauth.register({"redirect_uris": ["https://a.example/cb"]}, "198.51.100.4")
        junk = {"grant_type": ["nope"]}
        for n in range(oauth.TOKEN_PER_MINUTE // 10 + 1):  # far past one address's limit (and the old shared one)
            with self.assertRaises(OAuthError) as e:
                s.oauth.token(junk, ISSUER, "203.0.113.9")
            self.assertEqual(e.exception.status, 429 if n >= oauth.TOKEN_PER_PEER_PER_MINUTE else 400)
        cid = s.register()
        code, v, _ = s.code(cid)
        sent = {"grant_type": "authorization_code", "code": code, "client_id": cid, "code_verifier": v}
        self.assertIn("access_token", s.oauth.token({k: [x] for k, x in sent.items()}, ISSUER, "198.51.100.4"))
        self.assertGreater(oauth.TOKEN_PER_MINUTE, 10 * oauth.TOKEN_PER_PEER_PER_MINUTE)


class Authorize(unittest.TestCase):
    def setUp(self):
        self.s = Server()
        self.cid = self.s.register()

    def test_a_good_request_waits_for_the_person_bound_to_its_browser(self):
        key, cookie, _ = self.s.authorize(self.cid)
        p = self.s.oauth.pending(key, cookie)
        self.assertEqual((p.resource, p.scopes, p.state), (ISSUER + "/mcp", oauth.SCOPES, "s1"))
        self.assertIsNone(self.s.oauth.pending(key, cookie + "x"))
        self.assertIsNone(self.s.oauth.pending(key, None))
        self.s.clock.t += oauth.PENDING_SECONDS + 1
        self.assertIsNone(self.s.oauth.pending(key, cookie))

    def test_an_unknown_client_or_redirect_shows_on_belongs_page(self):
        for cid, redirect in (("nope", "https://agent.example/cb"), (self.cid, "https://agent.example/cb2"),
                              (self.cid, "https://agent.example/cb/"), (self.cid, "https://agent.example/cb?x=1"),
                              (self.cid, "https://agent.example:8443/cb"), (self.cid, "https://AGENT.example/cb"),
                              (self.cid, None), ("https://unfetched.example/c.json", "https://unfetched.example/cb")):
            with self.assertRaises(PageError, msg=(cid, redirect)):
                self.s.authorize(cid, redirect)

    def test_errors_never_redirect_to_an_address_anyone_registered(self):
        for more in ({"response_type": "token"}, {"code_challenge_method": "plain"}, {"code_challenge_method": None},
                     {"code_challenge": "short"}, {"resource": "https://other.example/mcp"},
                     {"scope": "account:manage"}, {"scope": "listings:read nope"}, {"state": "x" * 513}):
            with self.assertRaises(PageError, msg=more):
                self.s.authorize(self.cid, **more)

    def test_a_known_ais_own_address_gets_its_errors_back_with_iss(self):
        cid = self.s.register(CHATGPT, "ChatGPT")
        with self.assertRaises(RedirectError) as e:
            self.s.authorize(cid, CHATGPT, response_type="token")
        q = parse_qs(urlsplit(e.exception.url).query)
        self.assertEqual((q["error"], q["state"], q["iss"]), (["unsupported_response_type"], ["s1"], [ISSUER]))
        self.assertEqual(warden_module.ai_redirect_problems(e.exception.url, CHATGPT, ISSUER), [])

    def test_resource_scope_and_loopback_rules(self):
        for resource in (ISSUER + "/mcp", ISSUER + "/mcp/", "HTTPS://BELONG.TEST/mcp"):
            self.s.authorize(self.cid, resource=resource)
        key, cookie, _ = self.s.authorize(self.cid, scope="listings:read offline_access")
        p = self.s.oauth.pending(key, cookie)
        self.assertEqual((p.scopes, p.offline), (("listings:read",), True))
        loop = self.s.register("http://127.0.0.1:5000/callback")
        for redirect in ("http://127.0.0.1:61234/callback", "http://localhost:9/callback", "http://127.0.0.1/callback"):
            self.s.authorize(loop, redirect)
        for redirect in ("http://127.0.0.1:61234/other", "https://127.0.0.1/callback", "http://127.0.0.2/callback"):
            with self.assertRaises(PageError, msg=redirect):
                self.s.authorize(loop, redirect)

    def test_patterns_match_whole_and_a_per_callback_id_only_its_own_callback(self):
        cb = "https://chatgpt.com/connector/oauth/abc_1"
        cid = self.s.register(cb)
        self.assertEqual(oauth.redirect_known(self.s.oauth.dcr_client(cid), cb), "OpenAI")
        for trick in ("https://evil.example/?https://chatgpt.com/connector/oauth/abc", "https://chatgpt.com.evil/x",
                      "https://chatgpt.com/connector/oauth/abc/../../x", "https://chatgpt.com/connector/oauth/"):
            evil = self.s.oauth.dcr_client(self.s.register(trick))
            self.assertIsNone(oauth.redirect_known(evil, trick), trick)
        doc_id = "https://chatgpt.com/oauth/xyz/client.json"
        mismatched = oauth.Client(doc_id, "cimd", "ChatGPT", (cb,))
        self.assertIsNone(oauth.redirect_known(mismatched, cb))
        own = oauth.Client("https://chatgpt.com/oauth/abc_1/client.json", "cimd", "ChatGPT", (cb,))
        self.assertEqual(oauth.redirect_known(own, cb), "OpenAI")

    def test_per_browser_limit_and_cap(self):
        for _ in range(oauth.PENDING_PER_PEER_PER_HOUR):
            self.s.authorize(self.cid)
        with self.assertRaisesRegex(PageError, "Too many"):
            self.s.authorize(self.cid)


class ClientDocuments(unittest.TestCase):
    def test_a_document_is_its_own_address_with_redirects_on_its_origin(self):
        url = "https://agent.example/client.json"
        doc = {"client_id": url, "client_name": "Agent", "redirect_uris": ["https://agent.example/cb",
                                                                             "http://127.0.0.1/cb"]}
        self.assertIsNotNone(oauth.client_from_document(url, doc))
        for bad in (dict(doc, client_id="https://agent.example/other.json"),
                    dict(doc, redirect_uris=["https://other.example/cb"]),
                    dict(doc, redirect_uris=["https://agent.example:444/cb"]),
                    dict(doc, client_name="Belong"), dict(doc, client_name=""), dict(doc, client_name="x" * 61),
                    dict(doc, token_endpoint_auth_method="client_secret_post"),
                    dict(doc, token_endpoint_auth_method="private_key_jwt", jwks={"keys": [RFC_JWK]}), [], None):
            self.assertIsNone(oauth.client_from_document(url, bad), bad)

    def test_a_known_ais_published_id_with_its_own_redirect(self):
        url = "https://chatgpt.com/oauth/client.json"
        doc = {"client_id": url, "client_name": "ChatGPT", "redirect_uris": [CHATGPT]}
        client = oauth.client_from_document(url, doc)
        self.assertEqual(oauth.redirect_known(client, CHATGPT), "OpenAI")

    def test_the_document_is_fetched_with_the_persons_address(self):
        url = "https://agent.example/client.json"
        s = Server({url: {"client_id": url, "client_name": "Agent", "redirect_uris": ["https://agent.example/cb"]}})
        key, cookie, _ = s.authorize(url)
        self.assertEqual(s.fetched, [url])
        view = s.oauth.consent_view(s.oauth.pending(key, cookie))
        self.assertEqual((view["who"], view["self_named"], view["returns_to"]), ("agent.example", "Agent",
                                                                                  "agent.example"))
        s.documents = {}
        with self.assertRaisesRegex(PageError, "couldn't be checked"):
            s.authorize(url)


class Consent(unittest.TestCase):
    def test_a_known_ai_by_name_any_other_by_address_and_where_it_returns(self):
        s = Server()
        key, cookie, _ = s.authorize(s.register(CHATGPT, "ChatGPT"), CHATGPT)
        view = s.oauth.consent_view(s.oauth.pending(key, cookie))
        self.assertEqual((view["who"], view["maker"], view["self_named"], view["returns_to"]),
                         ("ChatGPT", "OpenAI", None, "chatgpt.com"))
        key, cookie, _ = s.authorize(s.register(name="Claude"))
        view = s.oauth.consent_view(s.oauth.pending(key, cookie))
        self.assertEqual((view["who"], view["maker"], view["self_named"]), ("agent.example", None, "Claude"))
        loop = s.register("http://127.0.0.1/cb", "Inspector")
        key, cookie, _ = s.authorize(loop, "http://127.0.0.1:4000/cb")
        view = s.oauth.consent_view(s.oauth.pending(key, cookie))
        self.assertEqual((view["returns_to"], view["this_computer"]), ("this computer", True))
        self.assertEqual(warden_module.ai_consent_problems(view), [])

    def test_lines_for_exactly_the_scopes_asked(self):
        s = Server()
        key, cookie, _ = s.authorize(s.register(), scope="matches:read")
        self.assertEqual(s.oauth.consent_view(s.oauth.pending(key, cookie))["can"], ["See your matches"])
        key, cookie, _ = s.authorize(s.register(), scope="messages:read listings:read account:read")
        self.assertEqual(s.oauth.consent_view(s.oauth.pending(key, cookie))["can"],
                         ["See your listings, hidden details included", "Read your messages", "See your account"])
        key, cookie, _ = s.authorize(s.register(), scope="messages:send matches:read matches:answer")
        self.assertEqual(s.oauth.consent_view(s.oauth.pending(key, cookie))["can"],
                         ["See your matches and answer them", "Send messages"])
        key, cookie, _ = s.authorize(s.register(), scope=" ".join(oauth.SCOPES))
        self.assertEqual(s.oauth.consent_view(s.oauth.pending(key, cookie))["can"],
                         ["See and change your listings, hidden details included", "See your matches and answer them",
                          "Read and send your messages", "See your account and change your settings"])


class Codes(unittest.TestCase):
    def setUp(self):
        self.s = Server()
        self.cid = self.s.register()

    def test_the_return_carries_only_code_state_and_iss(self):
        _, _, url = self.s.code(self.cid)
        q = parse_qs(urlsplit(url).query)
        self.assertEqual(set(q), {"code", "state", "iss"})
        self.assertEqual(warden_module.ai_redirect_problems(url, "https://agent.example/cb", ISSUER), [])

    def test_approve_needs_the_same_browser_and_account(self):
        key, cookie, _ = self.s.authorize(self.cid)
        with self.assertRaises(PageError):
            self.s.oauth.approve(key, cookie, self.s.account)  # not signed in yet
        self.s.oauth.bind(key, cookie, self.s.account)
        with self.assertRaises(PageError):
            self.s.oauth.approve(key, cookie + "x", self.s.account)
        with self.assertRaises(PageError):
            self.s.oauth.approve(key, cookie, "another")
        self.s.oauth.approve(key, cookie, self.s.account)
        with self.assertRaises(PageError):
            self.s.oauth.approve(key, cookie, self.s.account)  # once

    def test_a_code_works_once_for_60_seconds_with_its_verifier(self):
        code, v, _ = self.s.code(self.cid)
        form = {"grant_type": ["authorization_code"], "code": [code], "client_id": [self.cid], "code_verifier": [v]}
        for bad in ({"code_verifier": ["x" * 43]}, {"client_id": [self.s.register(name="Other")]},
                    {"redirect_uri": ["https://agent.example/cb2"]}, {"resource": ["https://x.example/mcp"]}):
            fresh, fv, _ = self.s.code(self.cid)
            with self.assertRaises(OAuthError, msg=bad):
                self.s.oauth.token({**form, "code": [fresh], "code_verifier": [fv], **bad}, ISSUER)
        fresh, fv, _ = self.s.code(self.cid)
        with self.assertRaises(OAuthError):
            self.s.oauth.token({**form, "code": [fresh], "code_verifier": [fv]}, "https://other.test")
        out = self.s.oauth.token(form, ISSUER)
        self.assertEqual(warden_module.ai_token_problems(out), [])
        late, lv, _ = self.s.code(self.cid)
        self.s.clock.t += oauth.CODE_SECONDS + 1
        with self.assertRaises(OAuthError) as e:
            self.s.oauth.token({**form, "code": [late], "code_verifier": [lv]}, ISSUER)
        self.assertEqual(e.exception.error, "invalid_grant")

    def test_a_code_used_again_revokes_its_connection(self):
        code, v, _ = self.s.code(self.cid)
        form = {"grant_type": ["authorization_code"], "code": [code], "client_id": [self.cid], "code_verifier": [v]}
        out = self.s.oauth.token(form, ISSUER)
        self.assertIsNotNone(self.s.oauth.check_access(out["access_token"], ISSUER))
        with self.assertRaises(OAuthError):
            self.s.oauth.token(form, ISSUER)
        self.assertIsNone(self.s.oauth.check_access(out["access_token"], ISSUER))
        self.assertEqual([k for k, _ in self.s.events], ["reused"])

    def test_requests_are_read_strictly_with_rfc_codes(self):
        cases = (({"grant_type": ["password"]}, "unsupported_grant_type"),
                 ({"grant_type": ["authorization_code", "authorization_code"]}, "invalid_request"),
                 ({"grant_type": ["authorization_code"]}, "invalid_request"),
                 ({"grant_type": ["authorization_code"], "code": ["x"], "client_id": [self.cid],
                   "code_verifier": ["v" * 43]}, "invalid_grant"))
        for form, error in cases:
            with self.assertRaises(OAuthError, msg=form) as e:
                self.s.oauth.token(form, ISSUER)
            self.assertEqual(e.exception.error, error, form)

    def test_a_public_client_sending_an_assertion_is_refused(self):
        with self.assertRaises(OAuthError) as e:
            self.s.token(self.cid, **signed())
        self.assertEqual(e.exception.error, "invalid_client")


class AccessTokens(unittest.TestCase):
    def setUp(self):
        self.s = Server()
        self.cid = self.s.register()
        self.out = self.s.token(self.cid)

    def test_fifteen_minutes_never_stored_and_checked_against_the_connection(self):
        token = self.out["access_token"]
        self.assertEqual(self.out["expires_in"], 900)
        dump = "\n".join(self.s.store._db.iterdump())
        self.assertNotIn(token, dump)
        self.assertNotIn(self.out["refresh_token"], dump)
        grant = self.s.oauth.check_access(token, ISSUER)
        self.assertEqual(grant["account_id"], self.s.account)
        self.s.clock.t += 901
        self.assertIsNone(self.s.oauth.check_access(token, ISSUER))

    def test_only_at_the_address_that_issued_it(self):
        token = self.out["access_token"]
        for issuer in ("https://other.test", "http://belong.test", "https://belong.test:8443"):
            self.assertIsNone(self.s.oauth.check_access(token, issuer), issuer)
        self.assertIsNone(self.s.oauth.check_access(token[:-2] + "AA", ISSUER))
        session_token = self.s.store.new_session(self.s.account, "2027-01-15T00:00:00Z")
        self.assertIsNone(self.s.oauth.check_access(session_token, ISSUER))

    def test_it_survives_a_restart_but_not_a_disconnect(self):
        again = oauth.OAuth(self.s.store, b"k" * 32, clock=self.s.clock)
        grant = again.check_access(self.out["access_token"], ISSUER)
        self.assertIsNotNone(grant)
        self.s.store.revoke_grant(grant["id"])
        self.assertIsNone(again.check_access(self.out["access_token"], ISSUER))

    def test_revoking_an_access_token_alone(self):
        self.s.oauth.revoke({"token": [self.out["access_token"]]})
        self.assertIsNone(self.s.oauth.check_access(self.out["access_token"], ISSUER))
        self.assertIsNotNone(self.s.refresh(self.cid, self.out["refresh_token"]))  # the connection stays


class Renewal(unittest.TestCase):
    def setUp(self):
        self.s = Server()
        self.cid = self.s.register()
        self.out = self.s.token(self.cid)

    def test_a_new_renewal_token_every_time_and_only_hashes_kept(self):
        first = self.out["refresh_token"]
        second = self.s.refresh(self.cid, first)["refresh_token"]
        self.assertNotEqual(first, second)
        grant = self.s.store.grant_by_refresh(accounts.token_hash(second))
        self.assertEqual(grant["rotations"], 1)
        self.assertIsNotNone(self.s.store.spent_grant(accounts.token_hash(first)))

    def test_a_narrowed_renewal_gives_a_narrower_token(self):
        less = self.s.refresh(self.cid, self.out["refresh_token"], scope="account:read")
        self.assertEqual(less["scope"], "account:read")
        self.assertEqual(self.s.oauth.check_access(less["access_token"], ISSUER)["scopes"], "account:read")
        # the renewal token keeps the connection's scopes (RFC 6749 6): renewing without scope gives them all again
        full = self.s.refresh(self.cid, less["refresh_token"])
        self.assertEqual(set(self.s.oauth.check_access(full["access_token"], ISSUER)["scopes"].split()),
                         set(oauth.SCOPES))
        self.assertEqual(set(self.s.oauth.check_access(self.out["access_token"], ISSUER)["scopes"].split()),
                         set(oauth.SCOPES))

    def test_reusing_any_spent_token_disconnects_and_tells_the_person(self):
        for back in (1, 2, 3):
            s = Server()
            cid = s.register()
            tokens = [s.token(cid)["refresh_token"]]
            for _ in range(back):
                tokens.append(s.refresh(cid, tokens[-1])["refresh_token"])
            with self.assertRaises(OAuthError) as e:
                s.refresh(cid, tokens[-1 - back])
            self.assertEqual(e.exception.error, "invalid_grant")
            with self.assertRaises(OAuthError):
                s.refresh(cid, tokens[-1])  # the connection is gone
            self.assertEqual([k for k, _ in s.events], ["reused"], back)

    def test_the_same_client_address_and_narrower_scopes_only(self):
        token = self.out["refresh_token"]
        with self.assertRaises(OAuthError) as e:
            self.s.refresh(self.s.register(name="Other"), token)
        self.assertEqual(e.exception.error, "invalid_client")
        s = Server()
        cid = s.register()
        t = s.token(cid)["refresh_token"]
        with self.assertRaises(OAuthError):
            s.refresh(cid, t, issuer="https://other.test")
        s = Server()
        cid = s.register()
        t = s.token(cid)["refresh_token"]
        out = s.refresh(cid, t, scope="matches:read")
        self.assertEqual(out["scope"], "matches:read")
        with self.assertRaises(OAuthError) as e:
            s.refresh(cid, out["refresh_token"], scope="account:manage")
        self.assertEqual(e.exception.error, "invalid_scope")

    def test_ends_after_90_days_unused_or_a_year(self):
        self.s.clock.t += 91 * 86400
        with self.assertRaises(OAuthError):
            self.s.refresh(self.cid, self.out["refresh_token"])
        s = Server()
        cid = s.register()
        t = s.token(cid)["refresh_token"]
        for _ in range(4):
            s.clock.t += 80 * 86400
            t = s.refresh(cid, t)["refresh_token"]
        s.clock.t += 80 * 86400
        with self.assertRaises(OAuthError):
            s.refresh(cid, t)  # over a year after it was made

    def test_revoking_a_renewal_token_ends_the_connection(self):
        self.s.oauth.revoke({"token": [self.out["refresh_token"]]})
        self.assertIsNone(self.s.oauth.check_access(self.out["access_token"], ISSUER))
        self.assertEqual([k for k, _ in self.s.events], ["revoked"])
        self.s.oauth.revoke({"token": ["nonsense"]})  # always fine
        self.s.oauth.revoke({})

    def test_rate_limited_per_connection(self):
        t = self.out["refresh_token"]
        for _ in range(oauth.REFRESH_PER_HOUR):
            t = self.s.refresh(self.cid, t)["refresh_token"]
        with self.assertRaises(OAuthError) as e:
            self.s.refresh(self.cid, t)
        self.assertEqual(e.exception.status, 429)


class KnownAIs(unittest.TestCase):
    """Known by signature: the client is a known AI's signing document and every token request is signed with its
    company's published key (the other way, by where, is KnownByWhere)."""

    def server(self):
        return Server({SIGNING_ID: SIGNING_DOC}, known_ais=KNOWN)

    def test_with_its_companys_signature_it_is_known(self):
        s = self.server()
        out = s.token(SIGNING_ID, CLAUDE_CB, **signed())
        grant = s.oauth.check_access(out["access_token"], ISSUER)
        self.assertEqual((grant["known"], grant["maker"], grant["label"]), (1, "Anthropic", "Claude, by Anthropic"))
        out = s.refresh(SIGNING_ID, out["refresh_token"], **signed())
        self.assertEqual(s.oauth.check_access(out["access_token"], ISSUER)["known"], 1)

    def test_a_renewal_without_its_signature_disconnects(self):
        s = self.server()
        out = s.token(SIGNING_ID, CLAUDE_CB, **signed())
        with self.assertRaises(OAuthError) as e:
            s.refresh(SIGNING_ID, out["refresh_token"])
        self.assertEqual(e.exception.error, "invalid_client")
        self.assertEqual([k for k, _ in s.events], ["unsigned"])

    def test_bad_assertions_are_refused(self):
        tries = ({"client_assertion_type": oauth.ASSERTION_TYPE,
                  "client_assertion": sign({"alg": "RS256", "kid": "c1"}, {"iss": SIGNING_ID})},
                 signed(aud="https://other.test/oauth/token"), signed(iss="https://evil.example/x"),
                 signed(exp=int(NOW) - 1), signed(exp=int(NOW) + 600), signed(jti=None),
                 {"client_assertion_type": "urn:other", "client_assertion": assertion()},
                 {"client_assertion_type": oauth.ASSERTION_TYPE,
                  "client_assertion": sign({"alg": "RS256", "kid": "c1", "jwk": RFC_JWK},
                                           {"iss": SIGNING_ID, "sub": SIGNING_ID})}, {})
        for form in tries:
            s = self.server()
            with self.assertRaises(OAuthError, msg=form) as e:
                s.token(SIGNING_ID, CLAUDE_CB, **form)
            self.assertEqual(e.exception.error, "invalid_client", form)

    def test_a_replayed_assertion_is_refused(self):
        s = self.server()
        form = signed(jti="same")
        s.token(SIGNING_ID, CLAUDE_CB, **form)
        with self.assertRaises(OAuthError):
            s.token(SIGNING_ID, CLAUDE_CB, **form)

    def test_a_name_an_id_or_a_redirect_alone_is_never_known(self):
        """A registration calling itself Claude; one returning to Claude's own callback, its code copied from the
        attacker's own browser with their own verifier; ChatGPT's public id with its own redirect: none is known."""
        s = Server({"https://chatgpt.com/oauth/client.json": {
            "client_id": "https://chatgpt.com/oauth/client.json", "client_name": "ChatGPT", "redirect_uris": [CHATGPT]}},
            known_ais=KNOWN)
        for cid, redirect in ((s.register(name="Claude"), "https://agent.example/cb"),
                              (s.register(CLAUDE_CB, "Claude"), CLAUDE_CB),
                              ("https://chatgpt.com/oauth/client.json", CHATGPT)):
            out = s.token(cid, redirect)
            self.assertEqual(s.oauth.check_access(out["access_token"], ISSUER)["known"], 0, cid)

    def test_no_real_ai_is_known_by_signature_or_from_an_unknown_address(self):
        """clients.py lists no signing document yet, so the real list makes no connection known without the address."""
        s = Server()
        for peer in (None, "203.0.113.9", "not an address", "127.0.0.1"):
            out = s.token(s.register(CLAUDE_CB, "Claude"), CLAUDE_CB, peer=peer)
            self.assertEqual(s.oauth.check_access(out["access_token"], ISSUER)["known"], 0, peer)


class KnownByWhere(unittest.TestCase):
    """The second way to be known (clients.py "egress"): the sign-in returns to the AI's own address AND every token
    request comes from inside its company's own published egress ranges. Checked against the real list."""
    CLAUDE_IP, CHATGPT_IP, ELSEWHERE = "160.79.105.17", "52.190.137.20", "198.51.100.7"

    def known(self, s, out) -> int:
        return s.oauth.check_access(out["access_token"], ISSUER)["known"]

    def test_claude_and_chatgpt_from_their_companys_ranges_are_known(self):
        s = Server({"https://chatgpt.com/oauth/client.json": {
            "client_id": "https://chatgpt.com/oauth/client.json", "client_name": "ChatGPT", "redirect_uris": [CHATGPT]}})
        out = s.token(s.register(CLAUDE_CB, "Claude"), CLAUDE_CB, peer=self.CLAUDE_IP)
        self.assertEqual(self.known(s, out), 1)
        self.assertEqual(s.store.grant(s.oauth.check_access(out["access_token"], ISSUER)["id"])["maker"], "Anthropic")
        out = s.token("https://chatgpt.com/oauth/client.json", CHATGPT, peer=self.CHATGPT_IP)
        self.assertEqual(self.known(s, out), 1)
        self.assertEqual(self.known(s, s.token(s.register(CLAUDE_CB), CLAUDE_CB, peer="::ffff:" + self.CLAUDE_IP)), 1)

    def test_each_company_only_from_its_own_ranges(self):
        s = Server()
        self.assertEqual(self.known(s, s.token(s.register(CLAUDE_CB), CLAUDE_CB, peer=self.CHATGPT_IP)), 0)
        cb = "https://chatgpt.com/connector/oauth/abc"
        self.assertEqual(self.known(s, s.token(s.register(cb), cb, peer=self.CLAUDE_IP)), 0)

    def test_a_copied_code_swapped_from_elsewhere_or_another_redirect_is_unknown(self):
        s = Server()
        self.assertEqual(self.known(s, s.token(s.register(CLAUDE_CB, "Claude"), CLAUDE_CB, peer=self.ELSEWHERE)), 0)
        self.assertEqual(self.known(s, s.token(s.register(name="Claude"), peer=self.CLAUDE_IP)), 0)
        self.assertEqual(self.known(s, s.token(s.register("http://127.0.0.1/cb", "Claude Code"), "http://127.0.0.1/cb",
                                               peer=self.CLAUDE_IP)), 0)

    def test_a_renewal_from_outside_makes_it_unknown_for_good(self):
        s = Server()
        cid = s.register(CLAUDE_CB, "Claude")
        out = s.token(cid, CLAUDE_CB, peer=self.CLAUDE_IP)
        out = s.refresh(cid, out["refresh_token"], peer="160.79.111.250")
        self.assertEqual(self.known(s, out), 1)
        out = s.refresh(cid, out["refresh_token"], peer=self.ELSEWHERE)
        self.assertEqual(self.known(s, out), 0)
        out = s.refresh(cid, out["refresh_token"], peer=self.CLAUDE_IP)
        self.assertEqual(self.known(s, out), 0)  # never known again
        self.assertEqual(s.events, [])  # not a disconnection: it only pays the puzzle from now on

    def test_the_lists_ranges_are_networks_and_the_address_reader_is_strict(self):
        for entry in oauth.KNOWN_AIS.values():
            self.assertEqual(len(oauth._egress_nets(tuple(entry["egress"]))), len(entry["egress"]))
        for bad in (None, "", "160.79.105.17, 1.2.3.4", "160.79.105.17:443", "x" * 80, 3):
            self.assertIsNone(oauth.caller_address(bad), bad)
            self.assertFalse(oauth.from_egress("Anthropic", bad))
        self.assertFalse(oauth.from_egress(None, self.CLAUDE_IP))


class StoreAndReachability(unittest.TestCase):
    DAYS = (30, 180)

    def test_a_live_connection_keeps_an_account_reachable_and_out_of_the_purge(self):
        s = Server()
        s.token(s.register())
        now = "2027-01-15T00:00:00Z"
        self.assertTrue(s.store.reachable(s.account, now, *self.DAYS))
        self.assertEqual(s.store.purge(now, *self.DAYS), [])
        self.assertFalse(s.store.reachable(s.account, now, *self.DAYS, hosts={"other.test"}))

    def test_a_token_event_starts_the_30_day_clock_never_deletes_at_once(self):
        s = Server()
        out = s.token(s.register())
        s.oauth.revoke({"token": [out["refresh_token"]]})
        now = "2027-01-15T00:00:00Z"
        self.assertTrue(s.store.mark_unreachable(s.account, now, *self.DAYS))
        self.assertEqual(s.store.purge(now, *self.DAYS), [])
        self.assertEqual(s.store.purge("2027-02-13T00:00:00Z", *self.DAYS), [])
        self.assertEqual(s.store.purge("2027-02-14T00:00:00Z", *self.DAYS), [s.account])

    def test_becoming_reachable_again_clears_the_clock(self):
        s = Server()
        out = s.token(s.register())
        s.oauth.revoke({"token": [out["refresh_token"]]})
        s.store.mark_unreachable(s.account, "2027-01-15T00:00:00Z", *self.DAYS)
        s.store.new_session(s.account, "2027-01-20T00:00:00Z")
        self.assertIsNone(s.store.get(s.account)["unreachable_since"])

    def test_a_connection_running_out_starts_the_clock(self):
        s = Server()
        s.token(s.register())
        later = "2027-04-20T00:00:00Z"  # more than 90 days on
        self.assertEqual(s.store.purge(later, *self.DAYS), [])
        self.assertEqual(s.store.grants_of(s.account), [])
        self.assertEqual(s.store.get(s.account)["unreachable_since"], "2027-04-20")

    def test_an_account_with_no_connection_is_purged_as_before(self):
        s = Server()
        self.assertEqual(s.store.purge("2027-01-15T00:00:00Z", *self.DAYS), [s.account])

    def test_log_out_everywhere_and_delete_end_every_connection(self):
        s = Server()
        out = s.token(s.register())
        s.store.end_all(s.account)
        self.assertIsNone(s.oauth.check_access(out["access_token"], ISSUER))
        s = Server()
        out = s.token(s.register())
        s.oauth.refresh = None
        s.store.delete(s.account, "2027-01-15T00:00:00Z")
        self.assertEqual(s.store._db.execute("SELECT COUNT(*) FROM oauth_grants").fetchone()[0], 0)
        self.assertEqual(s.store._db.execute("SELECT COUNT(*) FROM oauth_spent").fetchone()[0], 0)

    def test_ai_accounts_counted_apart(self):
        s = Server()
        s.store.create(dict(facts("Bo"), front="app"), "2027-01-15T00:00:00Z")
        self.assertEqual((s.store.count(), s.store.count(ai=True), s.store.count(ai=False)), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
