"""Stripe over HTTP (server.py: _pay_post, _open_signup, _stripe_webhook, setup_stripe; TRUST.md #120, #121): a loopback
server over a session with kept accounts and payments on stripe_fake.FakeStripe. No network beyond loopback."""
from __future__ import annotations

import http.client
import json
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
from tests.test_signin import Browser
from tests.helpers import born


class Served(unittest.TestCase):
    def setUp(self):
        self.fake = stripe_fake.FakeStripe()
        self.session = DemoSession(seed=5, agent=None, people=30, matchmaker="rules", store=AccountStore(":memory:"),
                                   account_key=secrets.token_bytes(32), wall=Clock("2026-11-18T09:00:00"))
        self.session.run_inline = True
        self.clock = [1_800_000_000]
        client = stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=self.fake,
                                   clock=lambda: self.clock[0])
        self.session.payments = payments.Payments(client, self.session.store, self.session)
        # The demo's payment paths (with Stripe on a session only a test sets up; the server keeps Stripe for the account
        # site alone). Stripe's webhook is the account site's route: hook() and the webhook test point it here.
        self.patches = [mock.patch.object(server, "SESSION", self.session),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": "", "BELONG_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_REQUIRE_PASSWORD": ""}),
                        mock.patch.object(server, "LIMITS", accounts.Limits()),
                        mock.patch.object(server, "SIGNUP_STARTS", accounts.Limits(per_peer=accounts.SIGNUP_STARTS_PER_HOUR)),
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

    def hook(self, raw, header, cookie=None, ctype="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"127.0.0.1:{self.port}", "Content-Type": ctype, "Stripe-Signature": header}
        if cookie:
            h["Cookie"] = cookie
        with mock.patch.object(server, "APP", self.session):
            c.request("POST", server.STRIPE_WEBHOOK, raw, h)
            r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_get_verified_goes_to_stripe_and_back(self):
        b = Browser(self.port)
        b.sign_up("A")
        status, out = b.post("/api/get_verified", {"slot": "A"})
        self.assertEqual(status, 200, out)
        self.assertTrue(out["payment"]["redirect"].startswith("https://checkout.stripe.com/"))
        sent = self.fake.calls[-1][2]
        self.assertTrue(sent["success_url"].startswith(f"http://127.0.0.1:{self.port}/demo?pay="))  # the port kept
        cs = list(self.fake.checkouts)[-1]
        ref = self.session.store.payment_for_stripe(cs)["ref"]
        status, page = b.get(f"/demo?pay={ref}")  # the top-level return: the page only, nothing changes
        self.assertEqual(status, 200)
        self.assertEqual(self.session.store.payment(ref)["state"], "open")
        self.fake.pay(cs)
        self.assertEqual(self.session.store.payment(ref)["state"], "open")
        stranger = Browser(self.port)
        stranger.sign_up("A", "Mia")
        status, out = stranger.post("/api/pay_return", {"slot": "A", "ref": ref})
        self.assertEqual((status, out["error"]), (400, payments.NOTHING))
        status, out = b.post("/api/pay_return", {"slot": "A", "ref": ref})
        self.assertTrue(out["payment"]["redirect"].startswith("https://verify.stripe.com/"), out)
        vs = list(self.fake.sessions)[-1]
        self.fake.verify_identity(vs)
        status, out = b.post("/api/pay_return", {"slot": "A", "ref": self.session.store.payment_for_stripe(vs)["ref"]})
        self.assertEqual(out["payment"], {"done": "verified"})
        self.assertTrue(out["phones"]["A"]["id_verified"])
        self.assertNotIn("payment", b.get("/api/state")[1])

    def test_a_new_account_through_the_id_check(self):
        b = Browser(self.port)
        status, out = b.post("/api/verify", {"slot": "A", "name": "Odile", "birthday": born(34), "gender": "nonbinary",
                                             "username": "odile_zq12"})
        self.assertEqual(status, 200, out)
        self.assertIn("checkout.stripe.com", out["payment"]["redirect"])
        self.assertTrue(any(k.endswith("belong_signup") for k in b.jar))
        self.assertFalse(out["phones"]["A"]["account"])
        cs = list(self.fake.checkouts)[-1]
        self.fake.pay(cs)
        ref = self.session.store.payment_for_stripe(cs)["ref"]
        other = Browser(self.port)
        self.assertEqual(other.post("/api/pay_return", {"slot": "A", "ref": ref})[0], 400)
        out = b.post("/api/pay_return", {"slot": "A", "ref": ref})[1]
        vs = list(self.fake.sessions)[-1]
        self.fake.verify_identity(vs, sex="unknown")
        ident = self.session.store.payment_for_stripe(vs)["ref"]
        raw, header = self.fake.event("identity.verification_session.verified", {"id": vs}, t=self.clock[0])
        self.assertEqual(self.hook(raw, header), 200)
        self.assertEqual(self.session.store.count(), 0)  # a webhook never opens an account
        out = b.post("/api/pay_return", {"slot": "A", "ref": ident})[1]
        self.assertEqual(out["payment"], {"needs": "gender"})
        out = b.post("/api/pay_gender", {"slot": "A", "ref": ident, "gender": "nonbinary"})[1]
        self.assertEqual(out["payment"], {"done": "verified"}, out)
        phone = out["phones"]["A"]
        self.assertTrue(phone["account"] and phone["id_verified"] and phone["gender_stated"])
        self.assertEqual((phone["gender"], phone["name"]), ("nonbinary", "Odile"))

    def test_sign_up_starts_are_capped_per_address(self):
        """Each start writes a payments row, a Checkout and a hold before any account opens, so they count against the
        address: one caller looping can't fill the holds for everyone or flood Stripe."""
        b = Browser(self.port)
        form = {"slot": "A", "name": "Odile", "birthday": born(34), "gender": "woman", "username": "odile_zq12"}
        for _ in range(accounts.SIGNUP_STARTS_PER_HOUR):
            status, out = b.post("/api/verify", form)
            self.assertEqual(status, 200, out)
        checkouts = len(self.fake.checkouts)
        for browser in (b, Browser(self.port)):  # a fresh cookie doesn't get round it
            status, out = browser.post("/api/verify", form)
            self.assertEqual((status, out["error"]), (400, accounts.Limits.REFUSED))
        self.assertEqual(len(self.fake.checkouts), checkouts)
        self.assertEqual(len(self.session.payments.pending._held), accounts.SIGNUP_STARTS_PER_HOUR)

    def test_the_admin_panel_counts_payments_floored(self):
        b = Browser(self.port)
        b.sign_up("A")
        b.post("/api/subscribe", {"slot": "A"})
        cs = list(self.fake.checkouts)[-1]
        self.fake.pay(cs)
        b.post("/api/pay_return", {"slot": "A", "ref": self.session.store.payment_for_stripe(cs)["ref"]})
        self.assertEqual(self.session.store.payment_counts(), {"fees_paid": 0, "monthly_live": 1})
        self.assertEqual(server.admin_state()["payments"],
                         {"fees_paid": "fewer than 20", "monthly_live": "fewer than 20"})

    def signup_paid(self, b, gender="woman"):
        form = {"slot": "A", "name": "Odile", "birthday": born(34), "gender": gender, "username": "odile_zq" + str(len(gender))}
        b.post("/api/verify", form)
        cs = list(self.fake.checkouts)[-1]
        self.fake.pay(cs)
        b.post("/api/pay_return", {"slot": "A", "ref": self.session.store.payment_for_stripe(cs)["ref"]})
        vs = list(self.fake.sessions)[-1]
        return form, vs, self.session.store.payment_for_stripe(vs)["ref"]

    def test_a_new_account_still_processing_opens_once_stripe_has_verified(self):
        b = Browser(self.port)  # no webhook arrives: only the browser asks again
        form, vs, ident = self.signup_paid(b)
        self.fake.processing(vs)
        out = b.post("/api/pay_return", {"slot": "A", "ref": ident})[1]
        self.assertEqual(out["payment"], {"pending": True})
        self.fake.sessions[vs]["status"] = "requires_input"
        self.fake.verify_identity(vs)
        status, out = b.post("/api/verify", {**form, "pay_ref": ident})
        self.assertEqual((status, out["payment"]), (200, {"done": "verified"}), out)
        self.assertTrue(out["phones"]["A"]["account"] and out["phones"]["A"]["id_verified"])

    def test_a_new_account_needing_a_gender_after_a_restart_opens(self):
        b = Browser(self.port)
        form, vs, ident = self.signup_paid(b, gender="nonbinary")
        self.fake.verify_identity(vs, sex="unknown")
        self.session.payments.pending = payments.PendingSignups()  # a restart: the typed facts are gone
        out = b.post("/api/pay_return", {"slot": "A", "ref": ident})[1]
        self.assertEqual(out["payment"], {"signup_form": True})
        out = b.post("/api/verify", {**form, "pay_ref": ident})[1]
        self.assertEqual(out["payment"], {"needs": "gender"})
        out = b.post("/api/pay_gender", {"slot": "A", "ref": ident, "gender": "nonbinary"})[1]
        self.assertEqual(out["payment"], {"done": "verified"}, out)
        self.assertEqual(out["phones"]["A"]["name"], "Odile")

    def test_the_webhook_route(self):
        with mock.patch.object(server, "APP", self.session):
            self._webhook_route()

    def _webhook_route(self):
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
        with mock.patch.dict(os.environ, {"BELONG_PASSWORD": "tide-42"}):  # exempt from the demo's password only
            self.assertEqual(self.hook(raw, header), 200)
            self.assertEqual(Browser(self.port).post("/api/pay_return", {"slot": "A"})[0], 401)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)  # the Host is still checked
        c.request("POST", server.STRIPE_WEBHOOK, raw, {"Host": "evil.example", "Content-Type": "application/json",
                                                       "Stripe-Signature": header})
        self.assertEqual(c.getresponse().status, 421)
        c.close()
        no_secret = stripe_api.Stripe(stripe_fake.KEY, http=self.fake)
        with mock.patch.object(self.session.payments, "stripe", no_secret):
            self.assertEqual(self.hook(raw, header), 404)

    def test_a_redirect_only_to_stripe(self):
        b = Browser(self.port)
        b.sign_up("A")
        with mock.patch.object(payments.Payments, "start_verification",
                               lambda self, *a: {"redirect": "https://evil.example/steal"}):
            out = b.post("/api/get_verified", {"slot": "A"})[1]
        self.assertNotIn("redirect", out["payment"])


class ServeWithKeys(unittest.TestCase):
    def test_the_server_refuses_a_live_key(self):
        s = DemoSession(seed=5, agent=None, people=30, matchmaker="rules", store=AccountStore(":memory:"),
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
