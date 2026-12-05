"""Passkeys over HTTP on the account site (belong/server.py: /me/passkey/... and /auth/passkey/..., passkey_action;
belong/passkeys.py, belong/accounts.py; SPEC §2, "Passkeys"; TRUST.md #79, #80, #101): adding one, signing in with it
from another browser, after a restart, every refusal, a secure context only, a second one only after a confirmation,
removing one, each change written in the main chat, deleting the account, and only the account's own passkeys on its
page. Ported from the retired demo's tests/test_signin.py, each on the real routes. On localhost (a secure context for
passkeys), played by a software authenticator; run where the cryptography package is installed (CI installs it)."""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from belong import server
from belong.accounts import AccountStore
from belong.demo import DemoSession
from tests.test_account_site import Site
from tests.test_signin import Browser

try:
    from tests.passkey_helpers import HAVE_CRYPTOGRAPHY, Authenticator
except ImportError:  # pragma: no cover
    HAVE_CRYPTOGRAPHY = False


@unittest.skipUnless(HAVE_CRYPTOGRAPHY, "the cryptography package isn't installed here (CI installs it)")
class Passkeys(Site):
    @property
    def origin(self):
        return f"http://localhost:{self.port}"

    def me(self, email="ada@example.org", name="Ada"):
        b, status, out = self.sign_up(email=email, name=name)
        self.assertEqual(status, 200, out)
        return self.page(b.jar)

    def account(self, me):
        return self.store.session(me.jar["belong_id"], self.app._real_now(), 30, 180)[0]

    def add(self, me, auth, **kw):
        status, out = me.post("/me/passkey/register/options", {})
        self.assertEqual(status, 200, out)
        return me.post("/me/passkey/register/finish", {**auth.register(out["passkey"], self.origin, **kw),
                                                       "label": "Laptop"})

    def confirm(self, me, auth):
        status, out = me.post("/me/passkey/confirm/options", {})
        self.assertEqual(status, 200, out)
        status, out = me.post("/me/passkey/confirm/finish", auth.assert_(out["passkey"], self.origin))
        self.assertEqual(status, 200, out)
        return out

    def sign_in(self, b, auth, **kw):
        status, out = b.post("/auth/passkey/options", {})
        self.assertEqual(status, 200, out)
        return b.post("/auth/passkey/finish", auth.assert_(out["passkey"], self.origin, **kw))

    def test_register_and_sign_in_from_another_browser(self):
        me = self.me()
        status, out = me.post("/me/passkey/register/options", {})
        self.assertEqual(status, 200, out)
        opts = out["passkey"]
        self.assertEqual((opts["rp"]["id"], opts["attestation"]), ("localhost", "none"))
        self.assertEqual(opts["authenticatorSelection"]["userVerification"], "required")
        self.assertEqual(opts["user"]["name"], "Belong account")  # never the first name
        self.assertEqual(opts["user"]["displayName"], "Belong account")
        self.assertNotIn("Ada", json.dumps(opts))
        auth = Authenticator()
        status, out = me.post("/me/passkey/register/finish", {**auth.register(opts, self.origin), "label": "Laptop"})
        self.assertEqual(status, 200, out)
        keys = out["account"]["passkeys"]
        self.assertEqual([k["label"] for k in keys], ["Laptop"])
        # Another browser, another device's window: signs in with the passkey and gets the account.
        other = self.site()
        self.assertFalse(other.get("/auth/whoami")[1]["signed_in"])
        status, out = self.sign_in(other, auth)
        self.assertEqual((status, out), (200, {"next": "/"}))
        self.assertEqual(self.page(other.jar).get("/me/state")[1]["account"]["first_name"], "Ada")
        self.assertNotEqual(other.jar["belong_id"], me.jar["belong_id"])  # a fresh token, never one reused
        self.assertEqual(self.store.passkey(keys[0]["id"])["sign_count"], 1)

    def test_passkey_sign_in_after_restart(self):
        key = secrets.token_bytes(32)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "belong.db"
            first = DemoSession(seed=7, people=0, real=True, verify=False, store=AccountStore(path), account_key=key)
            first.run_inline = True
            first.plan_numbers["pow_bits"] = 8
            auth = Authenticator(alg=-8)
            with mock.patch.object(server, "APP", first):
                me = self.me()
                self.assertEqual(self.add(me, auth)[0], 200)
                first.persist_accounts()
            first.store.close()
            again = DemoSession(seed=7, people=0, real=True, verify=False, store=AccountStore(path), account_key=key)
            again.run_inline = True
            with mock.patch.object(server, "APP", again):
                b = self.site()
                status, out = self.sign_in(b, auth)
                self.assertEqual(status, 200, out)
                self.assertEqual(self.page(b.jar).get("/me/state")[1]["account"]["first_name"], "Ada")
            again.store.close()

    def test_refusals_over_http(self):
        me = self.me()
        auth = Authenticator()
        # Wrong rpId, no user verification: refused.
        for kw in ({"rp_id": "elsewhere.test"}, {"flags": 0x41}):
            status, out = self.add(me, auth, **kw)
            self.assertEqual(status, 400, kw)
        # Wrong origin: refused, and the challenge is used up by that answer.
        status, out = me.post("/me/passkey/register/options", {})
        answer = auth.register(out["passkey"], "http://elsewhere.test")
        self.assertEqual(me.post("/me/passkey/register/finish", answer)[0], 400)
        good = auth.register(out["passkey"], self.origin)
        status, out = me.post("/me/passkey/register/finish", good)
        self.assertEqual((status, out["error"]), (400, server.EXPIRED))  # one answer per challenge, right or wrong
        self.assertEqual(self.add(me, auth)[0], 200)
        # Signing in: an unknown passkey, a replayed answer, a bad signature, a counter going back.
        other = self.site()
        status, out = self.sign_in(other, Authenticator())
        self.assertEqual((status, out["error"]), (400, server.UNKNOWN_PASSKEY))
        status, opts = other.post("/auth/passkey/options", {})
        answer = auth.assert_(opts["passkey"], self.origin)
        self.assertEqual(other.post("/auth/passkey/finish", answer)[0], 200)
        status, out = other.post("/auth/passkey/finish", answer)
        self.assertEqual((status, out["error"]), (400, server.EXPIRED))
        self.assertEqual(self.sign_in(self.site(), auth, tamper=True)[0], 400)
        status, out = self.sign_in(self.site(), auth, count=1)
        self.assertEqual(status, 400)
        self.assertIn("copy", out["error"])
        # Another browser's challenge can't be answered from this one.
        status, opts = self.site().post("/auth/passkey/options", {})
        thief = self.site()
        status, out = thief.post("/auth/passkey/finish", auth.assert_(opts["passkey"], self.origin))
        self.assertEqual((status, out["error"]), (400, server.EXPIRED))
        self.assertFalse(thief.get("/auth/whoami")[1]["signed_in"])

    def test_passkeys_need_a_secure_context(self):
        b, *_ = self.sign_up(Browser(self.port, headers={"Origin": "http://localhost:8100",
                                                         "Sec-Fetch-Site": "same-site"}))
        me = Browser(self.port)  # an IP address (127.0.0.1), never an rpId
        me.jar = dict(b.jar)
        status, out = me.post("/me/passkey/register/options", {})
        self.assertEqual((status, out["error"]), (400, server.PASSKEYS_NEED))
        self.assertFalse(me.get("/me/state")[1]["account"]["passkeys_here"])
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "app.belong.test"}):
            plain = Browser(self.port, host="app.belong.test", headers={"Origin": "http://app.belong.test"})  # a name, but plain http: not a secure context
            self.assertEqual(plain.post("/auth/passkey/options", {})[1]["error"], server.PASSKEYS_NEED)
            with mock.patch.dict(os.environ, {"BELONG_BEHIND_PROXY": "1"}):
                https = Browser(self.port, host="app.belong.test",
                                headers={"X-Forwarded-Proto": "https", "Origin": "https://app.belong.test"})
                status, out = https.post("/auth/passkey/options", {})
                self.assertEqual(status, 200, out)
                self.assertEqual(out["passkey"]["rpId"], "app.belong.test")

    def test_adding_second_passkey_needs_confirmation(self):
        me = self.me()
        first, second = Authenticator(), Authenticator(alg=-8)
        self.assertEqual(self.add(me, first)[0], 200)
        status, out = me.post("/me/passkey/register/options", {})
        self.assertEqual((status, out["error"]), (403, server.CONFIRM_FIRST))
        self.confirm(me, first)
        self.assertEqual(self.add(me, second)[0], 200)
        self.assertEqual(len(self.store.passkeys_of(self.account(me))), 2)
        # A confirmation is for its own session: another browser signed in to the account isn't confirmed by it.
        other = self.site()
        self.assertEqual(self.sign_in(other, second)[0], 200)
        self.assertEqual(self.page(other.jar).post("/me/passkey/register/options", {})[0], 403)

    def test_remove_and_rename(self):
        me = self.me()
        auth = Authenticator()
        out = self.add(me, auth)[1]
        cred = out["account"]["passkeys"][0]["id"]
        self.assertEqual(out["account"]["passkeys"][0]["label"], "Laptop")
        self.assertEqual(me.post("/me/passkey/remove", {"id": cred})[0], 403)  # only after a confirmation
        # Another account can't remove it, confirmed or not.
        other = self.me(email="bea@example.org", name="Bea")
        theirs = Authenticator()
        self.assertEqual(self.add(other, theirs)[0], 200)
        self.confirm(other, theirs)
        self.assertEqual(other.post("/me/passkey/remove", {"id": cred})[0], 404)
        self.assertEqual(len(self.store.passkeys_of(self.account(me))), 1)
        self.confirm(me, auth)
        status, out = me.post("/me/passkey/remove", {"id": cred})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["account"]["passkeys"], [])

    def test_passkey_change_written_to_main_chat(self):
        me = self.me()
        auth = Authenticator()
        out = self.add(me, auth)[1]
        chat = [m["text"] for m in me.get("/me/phone")[1]["phone"]["main_chat"]]
        self.assertTrue(any(t.startswith("A passkey was added on ") for t in chat), chat)
        self.confirm(me, auth)
        me.post("/me/passkey/remove", {"id": out["account"]["passkeys"][0]["id"]})
        chat = [m["text"] for m in me.get("/me/phone")[1]["phone"]["main_chat"]]
        self.assertTrue(any(t.startswith("A passkey was removed on ") for t in chat), chat)

    def test_delete_with_passkey_after_confirmation(self):
        me = self.me()
        auth = Authenticator()
        self.add(me, auth)
        aid = self.account(me)
        with mock.patch.object(server, "FRESH_SECONDS", 0):  # a session signed in a while ago
            self.assertEqual(me.post("/me/delete", {"confirm": True})[0], 403)
            self.confirm(me, auth)
            status, out = me.post("/me/delete", {"confirm": True})
        self.assertEqual((status, out.get("deleted")), (200, True), out)
        self.assertIsNone(self.store.get(aid))
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM passkeys").fetchone()[0], 0)
        self.assertEqual(self.app.challenges.outstanding(), 0)
        self.assertEqual(self.sign_in(self.site(), auth)[1]["error"], server.UNKNOWN_PASSKEY)

    def test_sign_in_replaces_the_browsers_old_session(self):
        me = self.me()
        auth = Authenticator()
        self.add(me, auth)
        b, *_ = self.sign_up(email="bea@example.org", name="Bea")
        old = b.jar["belong_id"]
        status, out = self.sign_in(b, auth)
        self.assertEqual(status, 200, out)
        self.assertEqual(self.page(b.jar).get("/me/state")[1]["account"]["first_name"], "Ada")
        self.assertIsNone(self.store.session(old, self.app._real_now(), 30, 180)[0])

    def test_only_a_phones_own_passkeys_are_listed(self):
        one = self.me()
        two = self.me(email="bea@example.org", name="Bea")
        self.add(one, Authenticator())
        self.assertEqual(two.get("/me/state")[1]["account"]["passkeys"], [])
        self.assertNotIn("Laptop", json.dumps(two.get("/me/phone")[1]))


if __name__ == "__main__":
    unittest.main()
