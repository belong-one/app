"""The test browser and server harness, and the message channel's kept accounts over HTTP (belong/server.py's channel
routes on SESSION, belong/channel.py; SPEC §6.3; TRUST.md #82, #136), until the channel moves (PR4). Signing in on the
account site, its cookie, its hosts, logging out and passkeys are in tests/test_account_http.py and
tests/test_account_passkeys.py. Each browser is a cookie jar of its own; the server's channel session is patched to one
over a store in memory (or in a temporary folder, for a restart). No network beyond loopback."""
from __future__ import annotations

import http.client
import json
import os
import re
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from belong import accounts, server, usernames
from belong.accounts import AccountStore
from belong.demo import DemoError, DemoSession, _Slot
from tests.helpers import born


class Browser:
    """One browser: its own cookie jar, sending what a page's fetch sends (Sec-Fetch-Site: same-origin)."""

    def __init__(self, port, host=None, headers=None):
        self.port, self.jar = port, {}
        self.host = host or f"127.0.0.1:{port}"
        self.headers = headers or {}
        self.set_cookies = []

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": self.host, "Content-Type": "application/json", **self.headers, **(headers or {})}
        if method == "POST":
            h.setdefault("Sec-Fetch-Site", "same-origin")
        if self.jar:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.jar.items())
        c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        self.set_cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
        for cookie in self.set_cookies:
            name, _, rest = cookie.partition("=")
            value = rest.split(";")[0]
            if "Max-Age=0" in cookie:
                self.jar.pop(name, None)
            else:
                self.jar[name] = value
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = raw.decode()
        self.last_headers = dict(r.getheaders())
        c.close()
        return r.status, data

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body or {}, **kw)


class Served(unittest.TestCase):
    """A server whose channel session (server.SESSION) is a fresh one with kept accounts, for each test."""

    def setUp(self):
        self.store = AccountStore(":memory:")
        self.key = secrets.token_bytes(32)
        self.session = DemoSession(seed=7, agent=None, store=self.store, account_key=self.key)
        self.session.run_inline = True
        self.patches = [mock.patch.object(server, "SESSION", self.session),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": "", "BELONG_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_REQUIRE_PASSWORD": ""}),
                        mock.patch.object(server, "LIMITS", accounts.Limits()),
                        mock.patch.object(server, "AI_LIMITS", accounts.Limits())]
        for p in self.patches:
            p.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in reversed(self.patches):
            p.stop()
        self.store.close()

    def browser(self, **kw):
        return Browser(self.port, **kw)


class Channel(Served):
    def signup_by_email(self, b, address):
        """The message channel's sign-up through the ID check: the account and its channel label in this browser."""
        b.post("/api/channel/send", {"from": address, "to": "hello@belong.example", "subject": "Hi", "body": "Hello",
                                  "auth": "pass"})
        token = server.SESSION.channel.pending[address]["token"]
        status, out = b.post("/api/channel/signup", {"token": token, "name": "Maud", "birthday": born(41), "gender": "woman"})
        self.assertEqual(status, 200, out)
        return out

    def test_channel_account_is_stored_and_reached_through_it_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "belong.db"
            first = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            first.run_inline = True
            b = self.browser()
            with mock.patch.object(server, "SESSION", first):
                out = self.signup_by_email(b, "maud@example.com")
                self.assertEqual(out["slot"], "c1")
                self.assertEqual(b.get("/api/state?phone=c1")[1]["phones"]["c1"]["name"], "Maud")
                first.persist_accounts()
            first.store.close()
            again = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            again.run_inline = True
            self.assertEqual(again.store.count(), 1)  # kept: it has a confirmed address
            with mock.patch.object(server, "SESSION", again):
                result = again.channel.receive({"from": "maud@example.com", "to": "hello@belong.example",
                                             "subject": "Hi", "body": "Start a listing: a kite repairer in Lyon",
                                             "auth": {"spf": "pass", "dkim": "pass", "dmarc": "pass",
                                                      "domain": "example.com"}})
                self.assertEqual(result, "done")
                self.assertEqual(b.get("/api/state?phone=c1")[1]["phones"]["c1"]["name"], "Maud")
            again.store.close()

    def test_inbox_of_an_account_answers_like_a_free_one(self):
        b = self.browser()
        self.signup_by_email(b, "maud@example.com")
        mine = b.get("/api/channel?address=maud@example.com")[1]
        self.assertEqual(mine["slot"], "c1")
        self.assertTrue(mine["messages"])
        other = self.browser()
        theirs = other.get("/api/channel?address=maud@example.com")[1]
        free = other.get("/api/channel?address=nobody@example.com")[1]
        self.assertEqual({k: v for k, v in theirs.items() if k != "address"},
                         {k: v for k, v in free.items() if k != "address"})
        sent = len(self.session.channel.sent)
        held = other.post("/api/channel/send", {"from": "maud@example.com", "to": "hello@belong.example",
                                             "subject": "x", "body": "delete everything", "auth": "pass"})
        self.assertEqual(len(self.session.channel.sent), sent)  # nothing done or sent for anyone
        free = other.post("/api/channel/send", {"from": "nobody@example.com", "to": "hello@belong.example",
                                             "subject": "x", "body": "delete everything", "auth": "pass"})
        self.assertEqual(self.same_but_address(held, "maud@example.com"),
                         self.same_but_address(free, "nobody@example.com"))  # a held address answers as a free one
        self.assertEqual(held[1]["result"], "signup")
        # The stand-in link opens nothing, and the account's own inbox never shows what the other browser wrote.
        token = re.search(r"/signup/([0-9a-f]{32})", held[1]["messages"][-1]["body"]).group(1)
        self.assertEqual(other.post("/api/channel/signup", {"token": token, "name": "Eve", "birthday": born(30),
                                                         "gender": "woman"})[0], 400)
        self.assertNotIn("delete everything", json.dumps(b.get("/api/channel?address=maud@example.com")[1]))

    @staticmethod
    def same_but_address(reply, address):
        """A mail reply with its address and any sign-up link's token taken out."""
        text = json.dumps(reply).replace(address, "ADDRESS")
        return re.sub(r"/signup/[0-9a-f]{32}", "/signup/TOKEN", text)

    def test_a_sign_up_link_and_code_reach_only_the_browser_that_asked(self):
        victim, other = self.browser(), self.browser()
        victim.post("/api/channel/send", {"from": "vera@example.com", "to": "hello@belong.example", "subject": "Hi",
                                       "body": "Hello", "auth": "pass"})
        self.assertEqual(len(victim.get("/api/channel?address=vera@example.com")[1]["messages"]), 2)
        seen = other.get("/api/channel?address=vera@example.com")[1]
        self.assertEqual(seen["messages"], [])  # as for an address nobody wrote from
        token = self.session.channel.pending["vera@example.com"]["token"]
        status, out = other.post("/api/channel/signup", {"token": token, "name": "Eve", "birthday": born(30), "gender": "woman"})
        self.assertEqual(status, 400, out)  # the link works only in the browser that wrote for it
        self.assertEqual(other.post("/api/channel/sms", {"token": token, "number": "+447700900321"})[0], 400)
        # Writing from that address in another browser takes nothing over: the stand-in answer only.
        status, out = other.post("/api/channel/send", {"from": "vera@example.com", "to": "hello@belong.example",
                                                    "subject": "Hi", "body": "Hello", "auth": "pass"})
        self.assertEqual(out["result"], "signup")
        self.assertNotIn(token, json.dumps(out))
        self.assertNotIn(token, json.dumps(other.get("/api/channel?address=vera@example.com")[1]))
        self.assertEqual(self.session.channel.pending["vera@example.com"], {**self.session.channel.pending[
            "vera@example.com"], "token": token, "held": ["Hello"]})  # nothing of theirs is kept for Vera's agent
        self.assertEqual(len(victim.get("/api/channel?address=vera@example.com")[1]["messages"]), 2)
        status, out = victim.post("/api/channel/signup", {"token": token, "name": "Vera", "birthday": born(30), "gender": "woman"})
        self.assertEqual(status, 200, out)
        # A code an account asked for reaches only that account's browser.
        self.assertEqual(out["slot"], "c1")
        self.assertEqual(victim.post("/api/channel_address", {"slot": "c1", "address": "odile@example.com"})[0], 200)
        self.assertEqual(len(victim.get("/api/channel?address=odile@example.com")[1]["messages"]), 1)
        self.assertEqual(other.get("/api/channel?address=odile@example.com")[1]["messages"], [])

    def test_only_made_up_addresses_and_numbers(self):
        b = self.browser()
        status, out = b.post("/api/channel/send", {"from": "vera@realmail.com", "to": "hello@belong.example",
                                                "subject": "Hi", "body": "Hello", "auth": "pass"})
        self.assertEqual((status, out["error"]), (400, server.TEST_ONLY))
        self.assertEqual(self.session.channel.pending, {})
        self.signup_by_email(b, "maud@example.com")
        claims = dict(self.session.channel.claims)
        status, out = b.post("/api/channel_address", {"slot": "c1", "address": "realperson@gmail.com"})
        self.assertEqual((status, out["error"]), (400, server.TEST_ONLY))
        self.assertEqual(self.session.channel.claims, claims)
        self.assertTrue(b.get("/api/state?phone=c1")[1]["phones"]["c1"]["signin"]["made_up_only"])
        # The text-message door takes only numbers set aside for fiction (doors.MADE_UP_NUMBERS), a sign-up's code
        # as its account (DemoSession.sms_start, sign_up; the sign-up link's own in Channel.sms_start).
        real = "+447911123456"
        with self.session.lock:
            slot = self.session.new_slot_id()
            self.session.slots[slot] = _Slot(slot)
            with self.assertRaisesRegex(DemoError, "made-up number"):
                self.session.sms_start(slot, real)
            with self.assertRaisesRegex(DemoError, "made-up number"):
                self.session.sign_up(slot, "sms", "Bea", born(30), "woman", {"number": real, "code": "123456"})
        self.assertEqual(self.store.count(), 1)

    def test_a_phone_link_alone_cannot_act_or_see_an_account(self):
        """The channel page's reads (/api/state?phone=) and phone actions (/api/channel_*) act only for an account
        phone this browser holds: another browser naming its seat, its label or anything else gets 404 "No such
        phone.", and a label it holds itself is only its own title screen (401 to act); nothing of the account leaks
        and nothing of it changes (TRUST.md #77, #82)."""
        b = self.browser()
        self.signup_by_email(b, "maud@example.com")
        slot = next(iter(self.session.slots))
        claims = dict(self.session.channel.claims)
        other = self.browser()
        status, out = other.get("/api/state?phone=A")
        self.assertEqual((status, out["phones"]["A"]["account"]), (200, False))  # its own title screen
        for label in (slot, "c1", "Z"):
            self.assertEqual(other.get(f"/api/state?phone={label}")[0], 404, label)
            for name, extra in (("channel_address", {"address": "eve@example.com"}), ("channel_confirm", {"code": "1"}),
                                ("channel_settings", {"settings": {}})):
                status, out = other.post(f"/api/{name}", {"slot": label, **extra})
                self.assertEqual((status, out["error"]), (404, "No such phone."), (name, label))
                self.assertNotIn("Maud", json.dumps(out))
                status, out = other.post(f"/api/{name}?phone={label}", {"slot": label, **extra})
                self.assertEqual(status, 404, (name, label))
        self.assertEqual(other.post("/api/channel_address", {"slot": "A", "address": "eve@example.com"})[0], 401)
        self.assertEqual(self.session.channel.claims, claims)  # Maud's address is still hers alone
        self.assertEqual(other.get("/api/channel?address=eve@example.com")[1]["messages"], [])
        for reply in (other.get("/api/state")[1], other.get("/api/state?phone=A")[1]):
            self.assertNotIn("Maud", json.dumps(reply))
            self.assertNotIn("maud@example.com", json.dumps(reply))
        self.assertEqual(b.get("/api/state?phone=c1")[1]["phones"]["c1"]["name"], "Maud")  # her own browser still can

    def test_the_username_check_needs_a_phone_and_is_rate_limited(self):
        """/api/username/check (the channel's sign-up page): only for a phone this browser holds (A or B with no
        account, or its own account's), a live sign-up link of this browser's, or the connector's sign-up; anything
        else 404 (or 400 for a link), and within the limit per browser and address (TRUST.md #99)."""
        b = self.browser()
        self.signup_by_email(b, "maud@example.com")
        slot = next(iter(self.session.slots))
        other = self.browser()
        for label in ("zz9", slot, "c1", None):
            status, out = other.post("/api/username/check", {"slot": label, "username": "free_name"})
            self.assertEqual((status, out), (404, {"error": "No such phone."}), label)
        status, _ = other.post("/api/username/check", {"token": "0" * 32, "username": "free_name"})
        self.assertEqual(status, 400)
        self.assertEqual(b.post("/api/username/check", {"slot": "c1", "username": "free_name"}),
                         (200, {"username": "available"}))
        with mock.patch.object(server, "CHECKS", usernames.Checks()):
            for _ in range(usernames.Checks.PER_BROWSER):
                self.assertEqual(other.post("/api/username/check", {"slot": "A", "username": "free_name"})[0], 200)
            status, out = other.post("/api/username/check", {"slot": "A", "username": "free_name"})
            self.assertEqual((status, out["error"]), (429, usernames.Checks.REFUSED))
            self.assertEqual(b.post("/api/username/check", {"slot": "c1", "username": "free_name"})[0], 200)

    def test_channel_phone_param_goes_through_resolve(self):
        b = self.browser()
        self.signup_by_email(b, "maud@example.com")
        slot = next(iter(self.session.slots))
        other = self.browser()
        self.assertEqual(other.get(f"/api/channel?phone={slot}")[0], 404)
        self.assertEqual(other.get("/api/channel?phone=c1")[0], 404)
        self.assertEqual(b.get("/api/channel?phone=c1")[0], 200)
        status, _ = other.post("/api/channel/send?phone=c1", {"from": "maud@example.com", "to": "hello@belong.example",
                                                           "subject": "x", "body": "y", "auth": "pass"})
        self.assertEqual(status, 400)




if __name__ == "__main__":
    unittest.main()
