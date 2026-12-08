"""The person's own AI over HTTP (server.py; SPEC §2, "Your own AI"; TRUST.md #110 to #115): round trips on
127.0.0.1:0. The open paths without the demo's password (everything else still locked), the issuer from the allowed
name only, Belong's sign-in and consent page and its steps, the token endpoint, /mcp's challenge, Settings' Connected
AIs and Disconnect, cross-origin headers off by default. No network beyond this computer."""
from __future__ import annotations

import http.client
import json
import os
import re
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

import secrets

from belong import accounts, oauth, server
from belong.accounts import AccountStore
from belong.demo import DemoSession
from tests.oauth_helpers import verifier
from tests.test_signin import Browser, Served
from tests.helpers import born


class Http:
    """A plain HTTP client (an AI company's server): no cookies, no browser headers."""

    def __init__(self, port, host=None, headers=None):
        self.port, self.host, self.headers = port, host or f"localhost:{port}", headers or {}

    def request(self, method, path, body=None, headers=None, form=False):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": self.host, **self.headers, **(headers or {})}
        raw = None
        if body is not None:
            if form:
                raw = urlencode(body, doseq=True).encode()
                h.setdefault("Content-Type", "application/x-www-form-urlencoded")
            else:
                raw = json.dumps(body).encode()
                h.setdefault("Content-Type", "application/json")
        c.request(method, path, raw, h)
        r = c.getresponse()
        data = r.read()
        headers = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        try:
            return r.status, json.loads(data or b"{}"), headers
        except ValueError:
            return r.status, data.decode(), headers


class Flow(Served):
    """The person's own AI connects to the account site (server.APP, a session of real accounts over its own store)."""
    REDIRECT = "http://127.0.0.1:7777/cb"

    def setUp(self):
        super().setUp()
        demo_store = self.store
        self.addCleanup(demo_store.close)
        self.store = AccountStore(":memory:")
        self.session = DemoSession(seed=7, people=0, real=True, store=self.store, account_key=secrets.token_bytes(32))
        self.session.run_inline = True
        # In place of Served's own patch of APP, so tearDown puts the server's APP back as it found it.
        self.patches[0].stop()
        self.patches[0] = mock.patch.object(server, "APP", self.session)
        self.patches[0].start()

    def ai(self, **kw):
        return Http(self.port, **kw)

    def page(self, host=None):
        """A browser on localhost (where an AI can connect over plain http)."""
        return Browser(self.port, host=host or f"localhost:{self.port}")

    def register(self, redirect=None):
        status, out, _ = self.ai().request("POST", "/oauth/register", {"redirect_uris": [redirect or self.REDIRECT],
                                                                       "client_name": "Tester"})
        self.assertEqual(status, 201, out)
        return out["client_id"]

    def start(self, b, client_id, redirect=None, **more):
        v, challenge = verifier()
        q = urlencode({"client_id": client_id, "redirect_uri": redirect or self.REDIRECT, "response_type": "code",
                       "code_challenge": challenge, "code_challenge_method": "S256", "state": "st", **more})
        status, page = b.get("/oauth/authorize?" + q)
        self.assertEqual(status, 200, page)
        key = re.search(r'data-request="([^"]+)"', page).group(1)
        return key, v

    @staticmethod
    def back_from_google(b, email):
        """This browser back from Google with a new Google account to finish (the hold its callback leaves:
        tests/test_google.py runs the round trip itself)."""
        b.jar["belong_gp"] = server.google_pending_hold({"google_key": secrets.token_hex(32), "email": email})

    def sign_up(self, b, key, number="+447700900123", name="Ines", email=None):
        self.back_from_google(b, email or f"{name.lower()}.{number[-4:]}@example.org")
        status, out = b.post("/oauth/flow/sms_start", {"request": key, "number": number})
        self.assertEqual(status, 200, out)
        status, out = b.post("/oauth/flow/sign_up", {"request": key, "via": "google", "name": name, "birthday": born(30),
                                                     "gender": "woman", "number": number, "code": out["code"]})
        self.assertEqual(status, 200, out)

    def connect(self, b=None, client_id=None, number="+447700900123"):
        b = b or self.page()
        client_id = client_id or self.register()
        key, v = self.start(b, client_id)
        self.sign_up(b, key, number)
        status, out = b.post("/oauth/flow/approve", {"request": key})
        self.assertEqual(status, 200, out)
        code = parse_qs(urlsplit(out["redirect"]).query)["code"][0]
        status, tokens, headers = self.ai().request("POST", "/oauth/token", {
            "grant_type": "authorization_code", "code": code, "client_id": client_id, "code_verifier": v}, form=True)
        self.assertEqual(status, 200, tokens)
        self.assertEqual((headers["cache-control"], headers["pragma"]), ("no-store", "no-cache"))
        return b, client_id, tokens

    def mcp(self, token, message=None):
        return self.ai().request("POST", "/mcp", message or {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})


class OpenPaths(Flow):
    def test_the_ai_paths_are_open_and_the_retired_demo_is_gone(self):
        """The AI paths are open; the retired demo, its password and the message channel answer 404."""
        ai = self.ai()
        for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource",
                     "/.well-known/oauth-authorization-server"):
            status, out, _ = ai.request("GET", path)
            self.assertEqual(status, 200, path)
        self.register()
        status, _, headers = ai.request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(status, 401)
        self.assertIn("resource_metadata=", headers["www-authenticate"])
        b = self.page()
        status, page = b.get("/oauth/authorize?client_id=nope")
        self.assertEqual(status, 400)
        self.assertIn("This AI can", page)
        for path in ("/demo/admin", "/demo", "/demo/inspector", "/api/demo", "/api/state", "/demo/channel",
                     "/demo/login"):  # the retired demo is gone
            self.assertEqual(b.get(path)[0], 404, path)
        self.assertEqual(b.get("/connector")[0], 404)  # the connector demo is off

    def test_the_issuer_is_the_allowed_name_never_the_raw_header(self):
        status, out, _ = self.ai().request("GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(out["issuer"], f"http://localhost:{self.port}")
        status, _, _ = self.ai(host="evil.example").request("GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(status, 421)
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "belong.test", "BELONG_BEHIND_PROXY": "1"}):
            proxied = self.ai(host="belong.test", headers={"X-Forwarded-Proto": "https"})
            status, out, _ = proxied.request("GET", "/.well-known/oauth-protected-resource/mcp")
            self.assertEqual(out["resource"], "https://belong.test/mcp")
            # the same name over plain http (not from the proxy): no AI can connect there
            status, _, _ = self.ai(host="belong.test").request("GET", "/.well-known/oauth-authorization-server")
            self.assertEqual(status, 404)
            status, _, _ = self.ai(host="belong.test").request("POST", "/oauth/register", {"redirect_uris": ["x"]})
            self.assertEqual(status, 404)

    def test_mcp_answers_405_to_get_and_delete_and_no_cors_by_default(self):
        for method in ("GET", "DELETE"):
            status, _, headers = self.ai().request(method, "/mcp")
            self.assertEqual((status, headers.get("allow")), (405, "POST"))
        status, _, headers = self.ai(headers={"Origin": "http://localhost:6274"}).request(
            "GET", "/.well-known/oauth-authorization-server")
        self.assertNotIn("access-control-allow-origin", headers)
        status, _, _ = self.ai(headers={"Origin": "http://localhost:6274"}).request("OPTIONS", "/oauth/token")
        self.assertEqual(status, 403)
        with mock.patch.dict(os.environ, {"BELONG_MCP_ORIGINS": "http://localhost:6274"}):
            ai = self.ai(headers={"Origin": "http://localhost:6274"})
            status, _, headers = ai.request("GET", "/.well-known/oauth-authorization-server")
            self.assertEqual(headers["access-control-allow-origin"], "http://localhost:6274")
            self.assertEqual(headers["access-control-expose-headers"], "WWW-Authenticate")
            status, _, headers = ai.request("OPTIONS", "/mcp")
            self.assertEqual(status, 204)
            self.assertIn("Authorization", headers["access-control-allow-headers"])
            status, _, headers = self.ai(headers={"Origin": "http://evil.example"}).request(
                "GET", "/.well-known/oauth-authorization-server")
            self.assertNotIn("access-control-allow-origin", headers)

    def test_mcp_refuses_another_origin(self):
        status, _, _ = self.ai(headers={"Origin": "http://evil.example"}).request(
            "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(status, 403)


class ThePage(Flow):
    def test_never_framed_no_inline_script_and_a_flow_cookie_of_its_own(self):
        b = self.page()
        self.start(b, self.register())
        csp = b.last_headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("script-src 'self';", csp)
        self.assertNotIn("unsafe-inline';", csp.split("style-src")[0])
        self.assertEqual(b.last_headers["X-Frame-Options"], "DENY")
        flow = [c for c in b.set_cookies if c.startswith("belong_flow_")]
        self.assertEqual(len(flow), 1)
        self.assertIn("SameSite=Lax", flow[0])
        self.assertIn("HttpOnly", flow[0])
        page = (server.WEB / "authorize.html").read_text()
        self.assertNotRegex(page, r"<script>(?!</script>)|<script\s+(?!src=)|\son[a-z]+=")

    def test_two_sign_ins_at_once_keep_their_own_cookies_and_old_ones_go(self):
        b = self.page()
        cid = self.register()
        first, _ = self.start(b, cid)
        second, _ = self.start(b, cid)
        for key in (first, second):
            status, out = b.post("/oauth/flow/start", {"request": key})
            self.assertEqual(status, 200, out)
        for _ in range(oauth.FLOW_COOKIES_MAX + 2):
            self.start(b, cid, state="again")
        self.assertLessEqual(len([n for n in b.jar if n.startswith("belong_flow_")]), oauth.FLOW_COOKIES_MAX)

    def test_a_step_needs_this_browsers_flow_cookie(self):
        b = self.page()
        key, _ = self.start(b, self.register())
        other = self.page()
        status, out = other.post("/oauth/flow/start", {"request": key})
        self.assertEqual((status, out["error"]), (400, oauth.EXPIRED))
        b2 = Browser(self.port, host=f"localhost:{self.port}", headers={})
        b2.jar = dict(b.jar)
        status, _ = b2.request("POST", "/oauth/flow/start", {"request": key}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)

    def test_approve_needs_same_origin_headers_and_the_signed_in_account(self):
        b = self.page()
        key, _ = self.start(b, self.register())
        status, out = b.post("/oauth/flow/approve", {"request": key})
        self.assertEqual(status, 401, out)  # nobody signed in yet
        self.sign_up(b, key)
        bare = Browser(self.port, host=f"localhost:{self.port}")
        bare.jar = dict(b.jar)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("POST", "/oauth/flow/approve", json.dumps({"request": key}).encode(),
                  {"Host": f"localhost:{self.port}", "Content-Type": "application/json",
                   "Cookie": "; ".join(f"{k}={v}" for k, v in bare.jar.items())})
        r = c.getresponse()
        r.read()
        self.assertEqual(r.status, 403)  # neither Sec-Fetch-Site nor Origin, and cookies: refused
        status, out = b.post("/oauth/flow/approve", {"request": key})
        self.assertEqual(status, 200, out)
        self.assertEqual(set(out), {"redirect"})

    def test_start_names_the_ai_and_never_returns_a_secret(self):
        b = self.page()
        key, _ = self.start(b, self.register())
        status, out = b.post("/oauth/flow/start", {"request": key})
        self.assertEqual(out["consent"]["who"], "A program on this computer")
        self.assertEqual(out["consent"]["self_named"], "Tester")
        self.assertFalse(out["signed_in"])
        self.sign_up(b, key)
        status, out = b.post("/oauth/flow/start", {"request": key})
        self.assertTrue(out["signed_in"])
        blob = json.dumps(out)
        self.assertNotIn("+447700900123", blob)
        self.assertNotRegex(blob, r"[0-9a-f]{32}")

    def test_an_existing_session_continues(self):
        b = self.page()
        first, _ = self.start(b, self.register())
        self.sign_up(b, first, name="Odile")
        key, _ = self.start(b, self.register())
        status, out = b.post("/oauth/flow/start", {"request": key})
        self.assertEqual([a["first_name"] for a in out["accounts"]], ["Odile"])
        status, out = b.post("/oauth/flow/continue", {"request": key, "label": "B"})
        self.assertEqual(status, 401)
        status, out = b.post("/oauth/flow/continue", {"request": key, "label": "me"})
        self.assertEqual(status, 200, out)
        status, out = b.post("/oauth/flow/approve", {"request": key})
        self.assertEqual(status, 200, out)

    def test_a_number_is_never_a_way_in(self):
        b = self.page()
        key, _ = self.start(b, self.register())
        self.sign_up(b, key, number="+447700900155")
        b2 = self.page()
        key2, _ = self.start(b2, self.register())
        self.back_from_google(b2, "other@example.org")
        status, out = b2.post("/oauth/flow/sms_start", {"request": key2, "number": "+447700900155"})
        status, out = b2.post("/oauth/flow/sign_up", {"request": key2, "via": "google", "name": "Ines",
                                                      "birthday": born(30), "gender": "woman",
                                                      "number": "+447700900155", "code": out["code"]})
        self.assertEqual((status, out["error"]), (400, "That number already has an account."))
        status, out = b2.post("/oauth/flow/approve", {"request": key2})
        self.assertEqual(status, 401)

    def test_a_wrong_text_code_is_refused_before_the_address_is_looked_at(self):
        b = self.page()
        key, _ = self.start(b, self.register())
        self.sign_up(b, key, number="+447700900156", email="taken@example.org")
        b2 = self.page()
        key2, _ = self.start(b2, self.register())
        self.back_from_google(b2, "taken@example.org")
        b2.post("/oauth/flow/sms_start", {"request": key2, "number": "+447700900157"})
        status, out = b2.post("/oauth/flow/sign_up", {"request": key2, "via": "google", "name": "Ines",
                                                      "birthday": born(30), "gender": "woman",
                                                      "number": "+447700900157", "code": "x"})
        self.assertEqual((status, out["error"]), (400, "That code isn't right."))

    def test_the_ai_page_opens_no_account_without_google(self):
        """TRUST #124: an email address and a password, or the details alone, open no account here either, and the
        page offers no email or password field to sign up with."""
        b = self.page()
        key, _ = self.start(b, self.register())
        status, out = b.post("/oauth/flow/sms_start", {"request": key, "number": "+447700900159"})
        status, out = b.post("/oauth/flow/sign_up", {"request": key, "name": "Ines", "birthday": born(30),
                                                     "gender": "woman", "number": "+447700900159", "code": out["code"],
                                                     "email": "ines@example.org", "password": "harbour lights 42",
                                                     "password_again": "harbour lights 42"})
        self.assertEqual((status, out["error"]), (400, server.GOOGLE_ONLY))
        status, out = b.post("/oauth/flow/sign_up", {"request": key, "via": "google", "name": "Ines",
                                                     "birthday": born(30), "gender": "woman"})
        self.assertEqual((status, out["error"]), (400, "That Google sign-in ran out. Start again."))
        self.assertEqual(self.store.count(), 0)
        page = (server.WEB / "authorize.html").read_text()
        up = page[page.index('id="up"'):page.index('id="signin-err"')]
        self.assertNotRegex(up, r'type="(?:email|password)"')

    def test_a_google_sign_up_refused_on_a_field_keeps_its_google_sign_in(self):
        b = self.page()
        key, _ = self.start(b, self.register())
        b.jar["belong_gp"] = server.google_pending_hold({"google_key": "g" * 64, "email": "ines.g@example.org"})
        status, out = b.post("/oauth/flow/sms_start", {"request": key, "number": "+447700900158"})
        body = {"request": key, "via": "google", "name": "Ines", "birthday": born(16), "gender": "woman",
                "number": "+447700900158", "code": out["code"]}
        status, out = b.post("/oauth/flow/sign_up", body)
        self.assertEqual(status, 400, out)  # under 18: a field to fix, not a Google sign-in to redo
        status, out = b.post("/oauth/flow/sign_up", {**body, "birthday": born(30)})
        self.assertEqual(status, 200, out)
        self.assertNotIn("belong_gp", b.jar)  # taken once the account opened
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        self.assertTrue(self.store.login_facts(account)["google"])

    def test_ai_page_sign_ups_have_their_own_caps(self):
        self.session.set_plan_numbers({"ai_accounts_per_hour": 1})
        with mock.patch.object(server, "AI_LIMITS", accounts.Limits()):
            self.connect()
            b = self.page()
            key, _ = self.start(b, self.register())
            self.back_from_google(b, "third@example.org")
            status, out = b.post("/oauth/flow/sms_start", {"request": key, "number": "+447700900124"})
            status, out = b.post("/oauth/flow/sign_up", {"request": key, "via": "google", "name": "Ines",
                                                         "birthday": born(30), "gender": "woman",
                                                         "number": "+447700900124", "code": out["code"]})
            self.assertEqual((status, out["error"]), (400, accounts.Limits.REFUSED))
            # the app's own sign-up (the website's /auth/signup) still works: its caps are its own
            site = Browser(self.port, host=f"localhost:{self.port}", headers={"Origin": f"http://localhost:{self.port}"})
            self.back_from_google(site, "app@example.org")
            status, out = site.post("/auth/sms_start", {"number": "+447700900125"})
            self.assertEqual(status, 200, out)
            status, out = site.post("/auth/signup", {"via": "google", "name": "Mia", "birthday": born(30),
                                                     "gender": "woman", "number": "+447700900125",
                                                     "code": out["code"]})
            self.assertEqual(status, 200, out)
        self.assertEqual(self.store.count(ai=True), 1)
        self.assertEqual(self.store.count(ai=False), 1)


class Tokens(Flow):
    def test_the_whole_way_and_mcp_with_the_token(self):
        b, client_id, tokens = self.connect()
        self.assertEqual(tokens["token_type"], "Bearer")
        status, out, _ = self.mcp(tokens["access_token"])
        self.assertEqual(status, 200)
        self.assertEqual([t["name"] for t in out["result"]["tools"]][:3], ["account", "receipts", "listings"])
        status, out, _ = self.mcp(tokens["access_token"], {"jsonrpc": "2.0", "id": 2, "method": "initialize",
                                                           "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(out["result"]["protocolVersion"], "2025-06-18")
        status, _, _ = self.mcp(tokens["access_token"], {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(status, 202)
        status, _, headers = self.mcp("at_nope.x")
        self.assertEqual(status, 401)
        self.assertIn('error="invalid_token"', headers["www-authenticate"])
        # a token for another address never works here
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "belong.test", "BELONG_BEHIND_PROXY": "1"}):
            status, _, _ = self.ai(host="belong.test", headers={
                "X-Forwarded-Proto": "https", "Authorization": f"Bearer {tokens['access_token']}"}).request(
                "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(status, 401)
        status, refreshed, _ = self.ai().request("POST", "/oauth/token", {
            "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client_id}, form=True)
        self.assertEqual(status, 200, refreshed)
        self.assertNotEqual(refreshed["refresh_token"], tokens["refresh_token"])

    def test_a_tool_call_over_http_wakes_the_ticker_and_never_runs_matching(self):
        """A tool call only wakes the real accounts' ticker (server._nudge), which runs matching on its own beat
        (_beat), never inside the call (TRUST.md #131)."""
        b, client_id, tokens = self.connect()
        ran, matched = [], []
        real = server._nudge

        def counted(session=None):
            ran.append(session.lock._is_owned() if hasattr(session.lock, "_is_owned") else True)
            return real(session)
        with mock.patch.object(server, "_nudge", counted), \
                mock.patch.object(type(self.session), "run_matchmaker", lambda *a, **k: matched.append(a)), \
                mock.patch.object(server, "_beat", lambda s: matched.append(s)), \
                mock.patch.object(type(self.session), "match_begin", lambda *a, **k: matched.append(a)):
            status, out, _ = self.mcp(tokens["access_token"], {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                               "params": {"name": "account", "arguments": {}}})
            self.assertFalse(out["result"].get("isError"), out)
            self.mcp(tokens["access_token"])  # a list of tools isn't a tool call: nothing runs
            self.mcp("at_nope.x", {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                   "params": {"name": "account", "arguments": {}}})  # nor does a call with no token
        self.assertEqual(ran, [True])
        self.assertEqual(matched, [])

    def test_the_token_endpoint_reads_a_form_strictly(self):
        ai = self.ai()
        status, out, _ = ai.request("POST", "/oauth/token", {"grant_type": "authorization_code"})
        self.assertEqual((status, out["error"]), (400, "invalid_request"))
        status, out, _ = ai.request("POST", "/oauth/token", {"grant_type": ["refresh_token", "refresh_token"]},
                                    form=True)
        self.assertEqual((status, out["error"]), (400, "invalid_request"))
        status, out, _ = ai.request("POST", "/oauth/token", {"grant_type": "password"}, form=True)
        self.assertEqual((status, out["error"]), (400, "unsupported_grant_type"))
        status, out, _ = ai.request("POST", "/oauth/revoke", {"token": "nonsense"}, form=True)
        self.assertEqual(status, 200)

    def test_the_ai_never_reads_a_cookie(self):
        b, client_id, tokens = self.connect()
        cookies = "; ".join(f"{k}={v}" for k, v in b.jar.items())
        status, _, _ = self.ai(headers={"Cookie": cookies}).request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1,
                                                                                     "method": "ping"})
        self.assertEqual(status, 401)


class Settings(Flow):
    """Connected AIs on the account page (GET /me/state, POST /me/disconnect_ai)."""

    def page_state(self, b):
        status, out = b.get("/me/state")
        self.assertEqual(status, 200, out)
        return out["account"]

    def test_connected_ais_on_the_persons_own_phone_and_disconnect(self):
        b, client_id, tokens = self.connect()
        page = self.page_state(b)
        rows = page["connected_ais"]
        self.assertEqual([(r["label"], r["returns_to"]) for r in rows], [("A program on this computer",
                                                                           "this computer")])
        self.assertEqual(page["connector"], f"http://localhost:{self.port}/mcp")
        with self.session.lock:  # never in phone_state, which other replies carry
            slot = next(iter(self.session.seats.values()))
            self.assertNotIn("connected_ais", self.session.phone_state(slot))
            st = self.session.slots[slot]
            self.assertTrue(any("Connected A program on this computer, which calls itself Tester" in m["text"]
                                for m in st.main_chat))
            self.assertIn("ai_connected", [r["check"] for r in st.receipts])
        status, out = b.post("/me/disconnect_ai", {"id": "g" + "0" * 24})
        self.assertEqual(status, 400)
        status, out = b.post("/me/disconnect_ai", {"id": rows[0]["id"]})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["account"]["connected_ais"], [])
        status, _, _ = self.mcp(tokens["access_token"])
        self.assertEqual(status, 401)

    def test_another_account_cannot_disconnect_it(self):
        b, client_id, tokens = self.connect()
        rows = self.page_state(b)["connected_ais"]
        other, _, _ = self.connect(self.page(), number="+447700900177")
        status, out = other.post("/me/disconnect_ai", {"id": rows[0]["id"]})
        self.assertEqual(status, 400)
        status, _, _ = self.mcp(tokens["access_token"])
        self.assertEqual(status, 200)

    def test_log_out_everywhere_disconnects_and_a_connection_keeps_the_account_after_log_out(self):
        b, client_id, tokens = self.connect()
        status, out = b.post("/me/logout", {})
        self.assertEqual((status, out["account"]), (200, None))
        self.assertEqual(self.store.count(ai=True), 1)  # logging out never deletes an account
        status, _, _ = self.mcp(tokens["access_token"])
        self.assertEqual(status, 200)
        b, client_id, tokens = self.connect(self.page(), number="+447700900199")
        status, out = b.post("/me/logout_all", {})
        self.assertEqual(status, 200)
        self.assertEqual(self.store.count(ai=True), 2)  # it signs in with its password again
        status, _, _ = self.mcp(tokens["access_token"])
        self.assertEqual(status, 401)

    def test_an_ai_revoking_leaves_the_account_on_the_grace_clock(self):
        b, client_id, tokens = self.connect()
        b.post("/me/logout", {})
        account = next(r["id"] for r in self.store._db.execute("SELECT id FROM accounts WHERE front='ai'"))
        self.ai().request("POST", "/oauth/revoke", {"token": tokens["refresh_token"]}, form=True)
        with self.session.lock:
            self.session.purge_accounts()
        self.assertIsNotNone(self.store.get(account))  # it has a password: never purged


try:
    from tests.passkey_helpers import HAVE_CRYPTOGRAPHY, Authenticator
except ImportError:  # pragma: no cover
    HAVE_CRYPTOGRAPHY = False


class PasskeySignIn(Flow):
    """Signing in on Belong's page with a passkey (run with the cryptography package: .venv/bin/python)."""

    def setUp(self):
        if not HAVE_CRYPTOGRAPHY:
            self.skipTest("the cryptography package isn't installed")
        super().setUp()

    def test_a_passkey_signs_in_and_connects_and_another_accounts_passkey_doesnt(self):
        home = self.page()
        first, _ = self.start(home, self.register())
        self.sign_up(home, first, name="Odile")
        auth = Authenticator()
        origin = f"http://localhost:{self.port}"
        status, out = home.post("/me/passkey/register/options", {})
        status, out = home.post("/me/passkey/register/finish", {**auth.register(out["passkey"], origin),
                                                               "label": "Laptop"})
        self.assertEqual(status, 200, out)
        b = self.page()  # another browser: no session here
        key, v = self.start(b, self.register())
        status, out = b.post("/oauth/flow/passkey/options", {"request": key})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["passkey"]["allowCredentials"], [])
        status, out = b.post("/oauth/flow/passkey/finish", {"request": key, **auth.assert_(out["passkey"], origin)})
        self.assertEqual(status, 200, out)
        status, out = b.post("/oauth/flow/approve", {"request": key})
        self.assertEqual(status, 200, out)
        # a passkey answer for another sign-in's challenge, or one replayed, is refused
        key2, _ = self.start(b, self.register())
        status, opts = b.post("/oauth/flow/passkey/options", {"request": key})
        self.assertEqual(status, 400)  # that sign-in is finished
        status, opts = b.post("/oauth/flow/passkey/options", {"request": key2})
        answer = auth.assert_(opts["passkey"], origin)
        other = self.page()
        key3, _ = self.start(other, self.register())
        status, out = other.post("/oauth/flow/passkey/finish", {"request": key3, **answer})
        self.assertEqual(status, 400, out)


    def test_username_sign_in_refuses_another_accounts_passkey(self):
        """TRUST #101: with a username, the options are the same as without (no credential hint, for a real name and an
        unknown one alike), and only a passkey of that account signs in; a username alone never does."""
        origin = f"http://localhost:{self.port}"
        auths = {}
        for name, number, username in (("Odile", "+447700900123", "odile_rings"), ("Mia", "+447700900124", "mia_rings")):
            home = self.page()
            key, _ = self.start(home, self.register())
            self.sign_up(home, key, number=number, name=name)
            status, out = home.post("/me/username", {"username": username})
            self.assertEqual(status, 200, out)
            auths[name] = Authenticator()
            status, out = home.post("/me/passkey/register/options", {})
            status, out = home.post("/me/passkey/register/finish", {**auths[name].register(out["passkey"], origin),
                                                                   "label": "Laptop"})
            self.assertEqual(status, 200, out)
        other = self.page()
        replies = []
        for name in ("odile_rings", "nobody_here", "mia_rings"):
            key, _ = self.start(other, self.register())
            status, out = other.post("/oauth/flow/passkey/options", {"request": key, "username": name})
            self.assertEqual(status, 200, out)
            replies.append({k: v for k, v in out["passkey"].items() if k != "challenge"})
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(replies[0]["allowCredentials"], [])
        # Odile's username with Mia's passkey: refused, and nothing is signed in for the AI.
        key, _ = self.start(other, self.register())
        status, out = other.post("/oauth/flow/passkey/options", {"request": key, "username": "odile_rings"})
        status, out = other.post("/oauth/flow/passkey/finish", {"request": key,
                                                               **auths["Mia"].assert_(out["passkey"], origin)})
        self.assertEqual((status, out["error"]), (400, server.UNKNOWN_PASSKEY))
        self.assertEqual(other.post("/oauth/flow/approve", {"request": key})[0], 401)
        # An unknown username: no passkey answers it.
        status, out = other.post("/oauth/flow/passkey/options", {"request": key, "username": "nobody_here"})
        status, out = other.post("/oauth/flow/passkey/finish", {"request": key,
                                                               **auths["Odile"].assert_(out["passkey"], origin)})
        self.assertEqual(status, 400)
        # Her own passkey with her username signs in.
        status, out = other.post("/oauth/flow/passkey/options", {"request": key, "username": "odile_rings"})
        status, out = other.post("/oauth/flow/passkey/finish", {"request": key,
                                                               **auths["Odile"].assert_(out["passkey"], origin)})
        self.assertEqual((status, out), (200, {"signed_in": True}))
        self.assertEqual(self.page().get("/me/state")[0], 401)
        mine = Browser(self.port, host=f"localhost:{self.port}")
        mine.jar = dict(other.jar)
        self.assertEqual(mine.get("/me/state")[1]["account"]["username"], "odile_rings")


class ToolsOverHttp(Flow):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(server, "AI_LIMITS", accounts.Limits())  # the AI page's caps, fresh for this test
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, token, tool, args=None):
        status, out, _ = self.mcp(token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                          "params": {"name": tool, "arguments": args or {}}})
        self.assertEqual(status, 200, out)
        return out["result"]

    def test_a_tool_over_http_and_the_puzzle_solved_in_the_persons_browser(self):
        b, client_id, tokens = self.connect()
        token = tokens["access_token"]
        self.assertEqual(self.call(token, "account")["structuredContent"]["first_name"], "Ines")
        self.session.plan_numbers["pow_bits"] = 8
        args = {"person_message": "A kiln share for weekend firings, please.",
                "listing": {"kind": "other", "intent_text": "Sharing a kiln for weekend firings.", "exactness": 0.5,
                            "fields": [{"key": "city", "values": ["Porto"], "visibility": "shown"},
                                       {"key": "country", "values": ["Portugal"], "visibility": "shown"},
                                       {"key": "seeking", "values": ["a kiln share"], "visibility": "shown"},
                                       {"key": "offering", "values": ["a kiln share"], "visibility": "shown"}],
                            "details": [], "suggestions": [], "about_me": [], "singles_out": False}}
        out = self.call(token, "save_listing", args)
        self.assertTrue(out["isError"])
        puzzle = json.loads(out["content"][0]["text"])
        url = urlsplit(puzzle["solve_url"])
        self.assertEqual(f"{url.scheme}://{url.netloc}", f"http://localhost:{self.port}")
        browser = self.page()
        status, page = browser.get(f"{url.path}?{url.query}")
        self.assertEqual(status, 200)
        self.assertEqual(browser.last_headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", browser.last_headers["Content-Security-Policy"])
        self.assertNotIn("<script>", page)
        self.assertIn(f'data-challenge="{puzzle["challenge"]}"', page)
        from belong.doors import zero_bits
        import hashlib
        n = 0
        while zero_bits(hashlib.sha256(f"{puzzle['challenge']}:{n}".encode()).digest()) < puzzle["bits"]:
            n += 1
        ticket = url.query.split("t=")[1]
        status, out = browser.post("/puzzle/solve", {"t": ticket, "challenge": puzzle["challenge"],
                                                     "counter": str(n)}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        status, out = browser.post("/puzzle/solve", {"t": ticket, "challenge": puzzle["challenge"],
                                                     "counter": str(n)})
        self.assertEqual((status, out), (200, {"done": True}))
        out = self.call(token, "save_listing", {**args, "puzzle": puzzle["challenge"]})
        self.assertFalse(out.get("isError"), out)
        listing_id = out["structuredContent"]["listing"]["listing_id"]
        # The person's own phone sees it (the app is the backup for every front end).
        with self.session.lock:
            slot = self.session.seats[self.session.oauth.check_access(token, f"http://localhost:{self.port}")[
                "account_id"]]
            self.assertIn(listing_id, [l.id for l in self.session.slots[slot].listings])
        status, page = self.page().get("/puzzle?t=nope")
        self.assertEqual(status, 404)
        self.assertIn("This check has expired", page)
