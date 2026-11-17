"""A stand-in for Stripe's API, in memory (tests, `belong run` and the probe's sandbox; never product code, never
published). It answers stripe_api.Stripe's requests as Stripe's sandbox would, for the objects Belong uses, and lets a
test play the person on Stripe's own pages (pay, pass or fail the ID check, abandon it) and Stripe itself (a
subscription's status changing, a signed webhook). No network.
"""
from __future__ import annotations

import json
import secrets
import urllib.parse

from .stripe_api import STRIPE_VERSION, sign_event

KEY = "sk_test_" + "FakeSandboxKey0123456789"
WEBHOOK_SECRET = "whsec_" + "FakeWebhookSecret0123456789"


def _id(prefix: str) -> str:
    return prefix + secrets.token_hex(12)


class FakeStripe:
    """Call it as stripe_api's http: (method, url, body, headers, timeout) -> (status, raw body)."""

    def __init__(self, key: str = KEY, livemode: bool = False):
        self.key = key
        self.livemode = livemode  # an answer from live mode (the probe's "use a live key" attack)
        self.balance_livemode = livemode
        self.checkouts, self.subscriptions, self.customers, self.invoices = {}, {}, {}, {}
        self.sessions, self.reports = {}, {}
        self.calls = []  # (method, path, params dict) as received
        self.fail_next = 0  # answer the next n requests with a server error (a fetch that fails)
        self.idempotent = {}  # Idempotency-Key -> the answer first given

    # -- the HTTP layer -------------------------------------------------------------------------------------------

    def __call__(self, method, url, body, headers, timeout):
        assert url.startswith("https://api.stripe.com/v1/"), url
        assert headers.get("Authorization") == f"Bearer {self.key}"
        assert headers.get("Stripe-Version") == STRIPE_VERSION
        parts = urllib.parse.urlsplit(url)
        path = parts.path.removeprefix("/v1")
        raw = body.decode() if body else parts.query
        params = urllib.parse.parse_qs(raw, keep_blank_values=True)
        flat = {k: (v if k.endswith("[]") else v[-1]) for k, v in params.items()}
        self.calls.append((method, path, flat))
        if self.fail_next:
            self.fail_next -= 1
            return 500, json.dumps({"error": {"type": "api_error"}}).encode()
        key = headers.get("Idempotency-Key")
        if method == "POST" and key and key in self.idempotent:
            return 200, self.idempotent[key]
        status, obj = self._route(method, path, flat)
        out = json.dumps(obj).encode()
        if method == "POST" and key and status == 200:
            self.idempotent[key] = out
        return status, out

    def _missing(self):
        return 404, {"error": {"type": "invalid_request_error", "code": "resource_missing"}}

    def _route(self, method, path, p):
        seg = path.strip("/").split("/")
        if path == "/balance":
            return 200, {"object": "balance", "livemode": self.balance_livemode}
        if seg[0] == "checkout":
            if method == "POST" and len(seg) == 2:
                return 200, self._new_checkout(p)
            cs = self.checkouts.get(seg[2])
            if cs is None:
                return self._missing()
            if len(seg) == 4 and seg[3] == "expire":
                if cs["status"] != "open":
                    return 400, {"error": {"type": "invalid_request_error", "code": "checkout_session_not_open"}}
                cs["status"] = "expired"
            return 200, self._live(cs)
        if seg[0] == "subscriptions":
            sub = self.subscriptions.get(seg[1])
            if sub is None:
                return self._missing()
            if method == "DELETE":
                sub["status"] = "canceled"
            return 200, self._live(sub)
        if seg[0] == "customers":
            cus = self.customers.pop(seg[1], None)
            if cus is None:
                return self._missing()
            return 200, self._live({"id": seg[1], "object": "customer", "deleted": True})
        if seg[0] == "invoices":
            inv = self.invoices.get(seg[1])
            return (200, self._live(inv)) if inv else self._missing()
        if seg[0] == "identity" and seg[1] == "verification_sessions":
            if method == "POST" and len(seg) == 2:
                return 200, self._new_session(p)
            vs = self.sessions.get(seg[2])
            if vs is None:
                return self._missing()
            if len(seg) == 4 and seg[3] == "redact":
                if vs["status"] == "processing":
                    return 400, {"error": {"type": "invalid_request_error", "code": "session_processing"}}
                if vs["status"] == "requires_input":
                    vs["status"] = "canceled"
                vs["redaction"] = {"status": "processing"}
                vs["_redact_asked"] = True
                return 200, self._session_out(vs)
            return 200, self._session_out(vs)
        if seg[0] == "identity" and seg[1] == "verification_reports":
            vr = self.reports.get(seg[2])
            if vr is None:
                return self._missing()
            out = json.loads(json.dumps(vr))
            expand = p.get("expand[]") or []
            for field in ("dob", "sex", "number"):
                if f"document.{field}" not in expand:
                    out["document"].pop(field, None)
            return 200, self._live(out)
        return self._missing()

    def _live(self, obj: dict) -> dict:
        return {**{k: v for k, v in obj.items() if not k.startswith("_")}, "livemode": self.livemode}

    # -- objects ----------------------------------------------------------------------------------------------------

    def _new_checkout(self, p) -> dict:
        cs = {"id": _id("cs_test_"), "object": "checkout.session", "status": "open", "payment_status": "unpaid",
              "mode": p.get("mode"), "amount_total": int(p.get("line_items[0][price_data][unit_amount]", 0)),
              "currency": p.get("line_items[0][price_data][currency]"), "subscription": None, "customer": None,
              "client_reference_id": p.get("client_reference_id"),
              "metadata": {k[len("metadata["):-1]: v for k, v in p.items() if k.startswith("metadata[")},
              "_sub_metadata": {k[len("subscription_data[metadata]["):-1]: v for k, v in p.items()
                                if k.startswith("subscription_data[metadata][")},
              "success_url": p.get("success_url"), "cancel_url": p.get("cancel_url")}
        cs["url"] = "https://checkout.stripe.com/c/pay/" + cs["id"]
        self.checkouts[cs["id"]] = cs
        return self._live(cs)

    def _new_session(self, p) -> dict:
        vs = {"id": _id("vs_"), "object": "identity.verification_session", "status": "requires_input",
              "type": p.get("type"), "client_reference_id": p.get("client_reference_id"),
              "metadata": {k[len("metadata["):-1]: v for k, v in p.items() if k.startswith("metadata[")},
              "options": {"document": {
                  "require_matching_selfie": p.get("options[document][require_matching_selfie]") == "true",
                  "require_live_capture": p.get("options[document][require_live_capture]") == "true"}},
              "return_url": p.get("return_url"), "last_error": None, "last_verification_report": None,
              "redaction": None}
        self.sessions[vs["id"]] = vs
        return self._session_out(vs)

    def _session_out(self, vs) -> dict:
        out = self._live(vs)
        if vs["status"] == "requires_input":
            out["url"] = "https://verify.stripe.com/start/" + secrets.token_hex(8)  # a fresh one each time
        else:
            out["url"] = None
        return out

    # -- the person on Stripe's pages, and Stripe itself (tests and the probe) -----------------------------------------

    def pay(self, cs_id: str, amount: int = None) -> None:
        """The person pays on Checkout's page (amount: what Stripe charged, if not what was asked)."""
        cs = self.checkouts[cs_id]
        cs["status"], cs["payment_status"] = "complete", "paid"
        if amount is not None:
            cs["amount_total"] = amount
        cus = _id("cus_")
        self.customers[cus] = {"id": cus}
        cs["customer"] = cus
        if cs["mode"] == "subscription":
            sub = _id("sub_")
            self.subscriptions[sub] = {"id": sub, "object": "subscription", "status": "active", "customer": cus,
                                       "metadata": dict(cs["_sub_metadata"])}
            cs["subscription"] = sub

    def report(self, vs_id: str, dob=(1990, 5, 17), sex="female", number="X1234567", country="GB",
               kind="passport", document="verified", selfie="verified", session=None) -> str:
        vr = _id("vr_")
        self.reports[vr] = {
            "id": vr, "object": "identity.verification_report", "type": "document",
            "verification_session": session or vs_id,
            "document": {"status": document, "type": kind, "issuing_country": country,
                         "first_name": "Jenny", "last_name": "Rosen", "address": {"city": "Testville"},
                         "files": ["file_" + secrets.token_hex(6)],
                         **({"dob": {"year": dob[0], "month": dob[1], "day": dob[2]}} if dob else {}),
                         **({"sex": sex} if sex is not None else {}), **({"number": number} if number else {})},
            "selfie": {"status": selfie}}
        return vr

    def verify_identity(self, vs_id: str, **report) -> str:
        """The person passes the ID check on Stripe's page."""
        vs = self.sessions[vs_id]
        vr = self.report(vs_id, **report)
        vs["status"], vs["last_verification_report"], vs["last_error"] = "verified", vr, None
        return vr

    def fail_identity(self, vs_id: str, code: str = "document_expired") -> str:
        """A try that fails: the session comes back requires_input with an error and a new report."""
        vs = self.sessions[vs_id]
        vr = self.report(vs_id, document="unverified")
        vs["status"], vs["last_verification_report"], vs["last_error"] = "requires_input", vr, {"code": code}
        return vr

    def processing(self, vs_id: str) -> None:
        self.sessions[vs_id]["status"] = "processing"

    def finish_redactions(self) -> None:
        for vs in self.sessions.values():
            if vs.get("_redact_asked"):
                vs["redaction"] = {"status": "redacted"}

    def set_subscription(self, sub_id: str, status: str) -> None:
        self.subscriptions[sub_id]["status"] = status

    def failed_invoice(self, sub_id: str) -> str:
        inv = _id("in_")
        self.invoices[inv] = {"id": inv, "object": "invoice", "status": "open",
                              "parent": {"subscription_details": {"subscription": sub_id}}}
        return inv

    def event(self, kind: str, obj: dict, secret: str = WEBHOOK_SECRET, t: int = None, clock=None,
              livemode: bool = False):
        """A webhook as Stripe would send it: (raw body, Stripe-Signature header). obj: what the event's body carries
        as data.object (only its id is ever read by Belong)."""
        import time
        t = int((clock or time.time)()) if t is None else t
        raw = json.dumps({"id": _id("evt_"), "object": "event", "type": kind, "livemode": livemode,
                          "data": {"object": obj}}).encode()
        return raw, sign_event(secret, raw, t)
