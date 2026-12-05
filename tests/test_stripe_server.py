"""Stripe over HTTP (server.py: _pay_post, _stripe_webhook, setup_stripe; TRUST.md #120, #121): the account site's
/me/plan/... and Stripe's webhook on a loopback server over a session of real accounts with payments on
stripe_fake.FakeStripe. New accounts open only through /auth/signup, never through Stripe. No network beyond loopback."""
from __future__ import annotations

import http.client
import os
import secrets
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from belong import accounts, payments, server, stripe_api, stripe_fake
from belong.accounts import AccountStore
from belong.demo import DemoSession
from belong.warden import Clock
from tests.test_admin_people import opened
from tests.test_signin import Browser


class Served(unittest.TestCase):
    def setUp(self):
        self.fake = stripe_fake.FakeStripe()
        self.session = DemoSession(seed=5, agent=None, people=0, real=True, store=AccountStore(":memory:"),
                                   account_key=secrets.token_bytes(32), wall=Clock("2026-11-18T09:00:00"))
        self.session.run_inline = True
        self.clock = [1_800_000_000]
        client = stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=self.fake,
                                   clock=lambda: self.clock[0])
        self.session.payments = payments.Payments(client, self.session.store, self.session)
        self.patches = [mock.patch.object(server, "APP", self.session),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": "", "BELONG_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_REQUIRE_PASSWORD": ""}),
                        mock.patch.object(server, "LIMITS", accounts.Limits()),
                        mock.patch.object(server, "sweep_soon", lambda session: None)]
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
        self.session.store.close()

    def signed_in(self, name="Odile"):
        """A browser signed in to a new account of its own (a session cookie, as signing in gives)."""
        with self.session.lock:
            slot = opened(self.session, name)
            account = self.session.account_of[slot]
        b = Browser(self.port)
        b.jar["belong_id"] = self.session.store.new_session(account, self.session._real_now())
        return b

    def hook(self, raw, header, cookie=None, ctype="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"127.0.0.1:{self.port}", "Content-Type": ctype, "Stripe-Signature": header}
        if cookie:
            h["Cookie"] = cookie
        c.request("POST", server.STRIPE_WEBHOOK, raw, h)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_get_verified_goes_to_stripe_and_back(self):
        b = self.signed_in()
        status, out = b.post("/me/plan/verify", {})
        self.assertEqual(status, 200, out)
        self.assertTrue(out["payment"]["redirect"].startswith("https://checkout.stripe.com/"))
        sent = self.fake.calls[-1][2]
        self.assertTrue(sent["success_url"].startswith(f"http://127.0.0.1:{self.port}/account?pay="))  # the port kept
        cs = list(self.fake.checkouts)[-1]
        ref = self.session.store.payment_for_stripe(cs)["ref"]
        status, _ = b.get(f"/account?pay={ref}")  # the top-level return: on to the account page, nothing changes
        self.assertEqual(status, 303)
        self.assertEqual(self.session.store.payment(ref)["state"], "open")
        self.fake.pay(cs)
        self.assertEqual(self.session.store.payment(ref)["state"], "open")
        stranger = self.signed_in("Mia")
        status, out = stranger.post("/me/plan/return", {"ref": ref})
        self.assertEqual((status, out["error"]), (400, payments.NOTHING))
        status, out = b.post("/me/plan/return", {"ref": ref})
        self.assertTrue(out["payment"]["redirect"].startswith("https://verify.stripe.com/"), out)
        vs = list(self.fake.sessions)[-1]
        self.fake.verify_identity(vs)
        status, out = b.post("/me/plan/return", {"ref": self.session.store.payment_for_stripe(vs)["ref"]})
        self.assertEqual(out["payment"], {"done": "verified"})
        self.assertTrue(out["account"]["verified"])
        self.assertNotIn("payment", b.get("/me/state")[1])
        self.assertEqual(Browser(self.port).post("/me/plan/verify", {})[0], 401)  # signed out: nothing starts

    def test_the_admin_panel_counts_payments_floored(self):
        b = self.signed_in()
        b.post("/me/plan/subscribe", {})
        cs = list(self.fake.checkouts)[-1]
        self.fake.pay(cs)
        b.post("/me/plan/return", {"ref": self.session.store.payment_for_stripe(cs)["ref"]})
        self.assertEqual(self.session.store.payment_counts(), {"fees_paid": 0, "monthly_live": 1})
        self.assertEqual(server.admin_state(self.session)["payments"],
                         {"fees_paid": "fewer than 20", "monthly_live": "fewer than 20"})

    def test_the_webhook_route(self):
        raw, header = self.fake.event("charge.refunded", {"id": "ch_1"}, t=self.clock[0])
        self.assertEqual(self.hook(raw, header), 200)
        self.assertEqual(self.hook(raw, "t=1,v1=" + "0" * 64), 400)
        self.assertEqual(self.hook(raw, header, cookie="belong_pre=" + "x" * 30), 403)
        self.assertEqual(self.hook(raw, header, ctype="text/plain"), 415)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)  # a body over the cap isn't read
        c.putrequest("POST", server.STRIPE_WEBHOOK, skip_host=True)
        for k, v in (("Host", f"127.0.0.1:{self.port}"), ("Content-Type", "application/json"),
                     ("Stripe-Signature", header), ("Content-Length", str(server.MAX_BODY + 1))):
            c.putheader(k, v)
        c.endheaders()
        self.assertEqual(c.getresponse().status, 413)
        c.close()
        self.assertEqual(Browser(self.port).get(server.STRIPE_WEBHOOK)[0], 404)
        self.assertEqual(server.route_kind(server.STRIPE_WEBHOOK), "product")  # the one /api/ path that is
        with mock.patch.dict(os.environ, {"BELONG_PASSWORD": "tide-42"}):  # never behind the demo's password
            self.assertEqual(self.hook(raw, header), 200)
            self.assertEqual(Browser(self.port).get("/api/state")[0], 401)  # what is left of the demo still asks
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)  # the Host is still checked
        c.request("POST", server.STRIPE_WEBHOOK, raw, {"Host": "evil.example", "Content-Type": "application/json",
                                                       "Stripe-Signature": header})
        self.assertEqual(c.getresponse().status, 421)
        c.close()
        no_secret = stripe_api.Stripe(stripe_fake.KEY, http=self.fake)
        with mock.patch.object(self.session.payments, "stripe", no_secret):
            self.assertEqual(self.hook(raw, header), 404)

    def test_a_redirect_only_to_stripe(self):
        b = self.signed_in()
        with mock.patch.object(payments.Payments, "start_verification",
                               lambda self, *a: {"redirect": "https://evil.example/steal"}):
            out = b.post("/me/plan/verify", {})[1]
        self.assertNotIn("redirect", out["payment"])
        with mock.patch.object(payments.Payments, "start_monthly",
                               lambda self, *a: {"redirect": "https://evil.example/steal"}):
            out = b.post("/me/plan/subscribe", {})[1]
        self.assertNotIn("redirect", out["payment"])

    def test_no_new_account_opens_through_stripe(self):
        """The demo's sign-up through Stripe's ID check (an anonymous phone's "verify") is gone with it: new accounts
        open only through /auth/signup (TRUST.md #120, #121)."""
        b = Browser(self.port)
        for path in ("/api/verify", "/api/pay_gender", "/api/pay_return", "/api/get_verified", "/api/subscribe"):
            self.assertEqual(b.post(path, {"slot": "A", "name": "Odile"})[0], 404, path)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.session.store.count(), 0)
        self.assertFalse(hasattr(server, "SIGNUP_STARTS"))


class ServeWithKeys(unittest.TestCase):
    def test_the_server_refuses_a_live_key(self):
        s = DemoSession(seed=5, agent=None, people=30, store=AccountStore(":memory:"),
                        account_key=secrets.token_bytes(32))
        for env, fake in (({"STRIPE_SECRET_KEY": "sk_live_" + "a" * 24}, stripe_fake.FakeStripe()),
                          ({"STRIPE_SECRET_KEY": stripe_fake.KEY}, stripe_fake.FakeStripe(livemode=True))):
            with self.assertRaises(SystemExit) as caught:
                server.setup_stripe(s, env, http=fake)
            self.assertEqual(caught.exception.code, 78)
            self.assertIsNone(s.payments)
        server.setup_stripe(s, {}, http=stripe_fake.FakeStripe())
        self.assertIsNone(s.payments)  # no key: simulated
        with mock.patch.object(server, "sweep_soon", lambda session: None):
            server.setup_stripe(s, {"STRIPE_SECRET_KEY": stripe_fake.KEY}, http=stripe_fake.FakeStripe())
        self.assertIsNotNone(s.payments)
        s.store.close()


if __name__ == "__main__":
    unittest.main()
