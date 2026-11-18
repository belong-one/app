"""The Stripe client (belong/stripe_api.py): sandbox only, api.stripe.com only, no redirects, a pinned version, nothing
secret in an error, and the webhook signature check. A stub HTTP layer only; no network."""
import json
import unittest

from belong import stripe_api, stripe_fake
from belong.stripe_api import SandboxOnly, Stripe, StripeError, from_env, sign_event

KEY = stripe_fake.KEY
WHSEC = stripe_fake.WEBHOOK_SECRET


class Recorder:
    """A stub HTTP layer: answers each request with the next of `answers` (status, dict), and records it."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, method, url, body, headers, timeout):
        self.requests.append({"method": method, "url": url, "body": body, "headers": dict(headers)})
        status, obj = self.answers.pop(0) if self.answers else (200, {"livemode": False})
        return status, (obj if isinstance(obj, bytes) else json.dumps(obj).encode())


def sandbox(*answers):
    rec = Recorder((200, {"object": "balance", "livemode": False}), *answers)
    return Stripe(KEY, WHSEC, http=rec, clock=lambda: 1_800_000_000), rec


class Keys(unittest.TestCase):
    def test_only_sandbox_keys_are_taken(self):
        for bad in ("sk_live_" + "a" * 24, "rk_test_" + "a" * 24, "pk_test_" + "a" * 24, "", "sk_test_short", None):
            with self.assertRaises(SandboxOnly):
                Stripe(bad, http=Recorder())
        with self.assertRaises(SandboxOnly):
            Stripe(KEY, "not-a-secret", http=Recorder())
        Stripe(KEY, WHSEC, http=Recorder())

    def test_no_part_of_a_key_in_an_error_or_a_repr(self):
        live = "sk_live_" + "Q7xZp2Lm9Rt4Vb8Nc1Kd"
        slices = lambda key: {key[i:i + 8] for i in range(len(key) - 7)}
        try:
            Stripe(live)
        except SandboxOnly as e:
            self.assertFalse(any(x in str(e) or x in repr(e) for x in slices(live)))
        client, rec = sandbox((402, {"error": {"type": "card_error", "code": "card_declined",
                                               "message": f"key {KEY} body secret"}}))
        with self.assertRaises(StripeError) as caught:
            client.get_checkout("cs_test_abc")
        text = str(caught.exception) + repr(caught.exception) + repr(client)
        self.assertFalse(any(x in text for x in slices(KEY) | slices(WHSEC)))
        self.assertNotIn("body secret", text)
        self.assertIn("card_declined", text)
        for method, path, pairs in client.sent:
            self.assertFalse(any(KEY in str(v) for _, v in pairs))

    def test_from_env(self):
        self.assertIsNone(from_env({}))
        client = from_env({"STRIPE_SECRET_KEY": KEY, "STRIPE_PUBLISHABLE_KEY": "pk_test_" + "a" * 24}, http=Recorder())
        self.assertFalse(client.webhooks)
        self.assertTrue(from_env({"STRIPE_SECRET_KEY": KEY, "STRIPE_WEBHOOK_SECRET": WHSEC}, http=Recorder()).webhooks)
        for env in ({"STRIPE_SECRET_KEY": "sk_live_" + "a" * 24},
                    {"STRIPE_SECRET_KEY": KEY, "STRIPE_PUBLISHABLE_KEY": "pk_live_" + "a" * 24},
                    {"STRIPE_SECRET_KEY": KEY, "STRIPE_WEBHOOK_SECRET": "whsec_short"}):
            with self.assertRaises(SandboxOnly):
                from_env(env, http=Recorder())


class Requests(unittest.TestCase):
    def test_nothing_goes_out_before_the_balance_says_sandbox(self):
        rec = Recorder((200, {"object": "balance", "livemode": True}))
        client = Stripe(KEY, http=rec)
        with self.assertRaises(SandboxOnly):
            client.get_checkout("cs_test_abc")
        self.assertEqual([r["url"] for r in rec.requests], ["https://api.stripe.com/v1/balance"])
        with self.assertRaises(SandboxOnly):  # disabled for good
            client.get_checkout("cs_test_abc")
        self.assertEqual(len(rec.requests), 1)

    def test_a_live_answer_later_stops_the_client(self):
        client, rec = sandbox((200, {"id": "cs_test_abc", "livemode": True}))
        with self.assertRaises(SandboxOnly):
            client.get_checkout("cs_test_abc")
        with self.assertRaises(SandboxOnly):
            client.get_checkout("cs_test_abc")
        self.assertEqual(len(rec.requests), 2)

    def test_what_a_request_looks_like(self):
        client, rec = sandbox((200, {"id": "cs_test_abc", "livemode": False}))
        client.create_checkout([("mode", "payment"), ("line_items[0][price_data][currency]", "usd"),
                                ("payment_method_types[]", "card")], "ref:checkout")
        r = rec.requests[-1]
        self.assertEqual(r["url"], "https://api.stripe.com/v1/checkout/sessions")
        self.assertEqual(r["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertEqual(r["headers"]["Stripe-Version"], stripe_api.STRIPE_VERSION)
        self.assertEqual(r["headers"]["Idempotency-Key"], "ref:checkout")
        self.assertEqual(r["headers"]["Content-Type"], "application/x-www-form-urlencoded")
        self.assertEqual(r["body"], b"mode=payment&line_items%5B0%5D%5Bprice_data%5D%5Bcurrency%5D=usd&"
                                    b"payment_method_types%5B%5D=card")
        client.get_report("vr_abc")
        self.assertTrue(rec.requests[-1]["url"].startswith("https://api.stripe.com/v1/identity/verification_reports/"
                                                           "vr_abc?expand%5B%5D=document.dob"))
        self.assertIsNone(rec.requests[-1]["body"])
        self.assertEqual(stripe_api.STRIPE_VERSION, "2026-10-28.endive")  # pinned: a change is a code change
        self.assertEqual(stripe_api.API_BASE, "https://api.stripe.com/v1")

    def test_a_redirect_is_an_error(self):
        client, _ = sandbox((302, {"error": {"type": "api_error"}}))
        with self.assertRaises(StripeError):
            client.get_checkout("cs_test_abc")
        handler = stripe_api._NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/"))

    def test_only_the_fixed_paths(self):
        client, rec = sandbox()
        for path in ("/checkout/sessions/../../charges", "/checkout/sessions/cs_test_a/b", "/customers",
                     "/subscriptions/cs_test_abc", "https://evil.example/v1", "/identity/verification_sessions/vs_a/x"):
            with self.assertRaises(StripeError):
                client.call("GET", path)
        with self.assertRaises(StripeError):
            client.get_checkout("cs_test_a/../x")
        self.assertEqual(len(rec.requests), 1)  # the balance only

    def test_an_answer_too_large_or_unreadable(self):
        client, _ = sandbox((200, b"x" * (stripe_api.MAX_RESPONSE_BYTES + 1)))
        with self.assertRaises(StripeError):
            client.get_checkout("cs_test_abc")
        client, _ = sandbox((200, b"[1, 2]"))
        with self.assertRaises(StripeError):
            client.get_checkout("cs_test_abc")


class Webhooks(unittest.TestCase):
    NOW = 1_800_000_000

    def event(self, **over):
        body = {"id": "evt_abc123", "type": "checkout.session.completed", "livemode": False,
                "data": {"object": {"id": "cs_test_abc"}}, **over}
        return json.dumps(body).encode()

    def client(self, whsec=WHSEC):
        return Stripe(KEY, whsec, http=Recorder(), clock=lambda: self.NOW)

    def test_a_signed_event(self):
        raw = self.event()
        self.assertEqual(self.client().verify_event(raw, sign_event(WHSEC, raw, self.NOW))["id"], "evt_abc123")

    def test_refused(self):
        raw = self.event()
        good = sign_event(WHSEC, raw, self.NOW)
        cases = [
            sign_event("whsec_" + "OtherSecret0123456789", raw, self.NOW),  # wrong secret
            sign_event(WHSEC, raw, self.NOW - stripe_api.TOLERANCE - 1),  # too old
            sign_event(WHSEC, raw, self.NOW + stripe_api.TOLERANCE + 1),  # from the future
            good.replace("v1=", "v0="),  # a v0 only
            "t=abc," + good.split(",")[1],  # a malformed timestamp
            good + ",t=1",  # t twice
            "garbage",
            good + "," + ",".join(["x=1"] * 20),  # too many pairs
            "t=1," + "v1=" + "a" * 64 + "," * 9000,  # too long
        ]
        for header in cases:
            with self.assertRaises(StripeError, msg=header[:40]):
                self.client().verify_event(raw, header)
        with self.assertRaises(StripeError):  # the body changed after signing
            self.client().verify_event(self.event(type="invoice.paid"), good)
        live = self.event(livemode=True)
        with self.assertRaises(StripeError):
            self.client().verify_event(live, sign_event(WHSEC, live, self.NOW))
        with self.assertRaises(StripeError):  # no webhook secret: always refused
            Stripe(KEY, http=Recorder(), clock=lambda: self.NOW).verify_event(raw, good)

    def test_one_right_signature_among_several(self):
        raw = self.event()
        good = sign_event(WHSEC, raw, self.NOW)
        header = f"t={self.NOW},v1={'0' * 64},{good.split(',')[1]},v0={'1' * 64}"
        self.assertEqual(self.client().verify_event(raw, header)["type"], "checkout.session.completed")


class Hosts(unittest.TestCase):
    def test_where_a_phone_may_be_sent(self):
        ok = stripe_api.stripe_url
        self.assertTrue(ok("https://checkout.stripe.com/c/pay/cs_test_a", stripe_api.CHECKOUT_HOSTS))
        self.assertTrue(ok("https://verify.stripe.com/start/abc", stripe_api.VERIFY_HOSTS))
        for bad in ("http://checkout.stripe.com/x", "https://checkout.stripe.com.evil.example/x",
                    "https://user@checkout.stripe.com/x", "https://checkout.stripe.com:8443/x", "javascript:alert(1)"):
            self.assertFalse(ok(bad, stripe_api.CHECKOUT_HOSTS), bad)


if __name__ == "__main__":
    unittest.main()
