"""Stripe's REST API, in its sandbox only (SPEC §2, "The ID check" and "Plans"). OPEN SOURCE.

The one client Belong uses for Stripe Identity (the ID check) and Stripe Checkout (the verification fee and Monthly),
standard library only (urllib; no `stripe` package):

  - the key goes only to API_HOST: API_BASE is a constant no setting changes, every path must fullmatch one of PATHS
    (fixed shapes, so an id taken from an answer can never point a request elsewhere), and a redirect is never
    followed (_NoRedirect): its answer is an error like any other;
  - sandbox only, twice: a key that isn't shaped like a sandbox key (sk_test_, pk_test_, whsec_) is refused (SandboxOnly)
    before anything is sent, and no flow call goes out until GET /v1/balance has said livemode false
    (confirm_sandbox); any later answer with livemode true is refused too, and the client then stops for good;
  - a pinned Stripe-Version (STRIPE_VERSION): changing it is a code change with its test;
  - nothing secret in an error, a repr or the record of what was sent: StripeError carries the HTTP status and Stripe's
    error type and code only (never the body), SandboxOnly's words are fixed, and `sent` keeps each request without
    its Authorization header (leaks.py audits it, A19);
  - webhooks (verify_event): the Stripe-Signature header read strictly, the timestamp within TOLERANCE, HMAC-SHA256 of
    "{t}.{raw body}" under the endpoint secret compared in constant time with every v1 value, then the body read as an
    event in Stripe's sandbox. A caller decides nothing from an event's body but its type and data.object.id
    (payments.py fetches that object back from Stripe).

Tests and the probe never open a socket: they pass http= (a stub, or stripe_fake.FakeStripe).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API_HOST = "api.stripe.com"  # the only host a key is ever sent to; no setting changes it
API_BASE = "https://api.stripe.com/v1"
STRIPE_VERSION = "2026-10-28.endive"  # pinned
TIMEOUT = 20  # seconds
MAX_RESPONSE_BYTES = 256 * 1024
TOLERANCE = 300  # seconds either way, a webhook's timestamp
HEADER_MAX = 8 * 1024
HEADER_PAIRS_MAX = 16
SECRET_KEY = re.compile(r"sk_test_[A-Za-z0-9]{16,247}")
PUBLISHABLE_KEY = re.compile(r"pk_test_[A-Za-z0-9]{16,247}")
WEBHOOK_SECRET = re.compile(r"whsec_[A-Za-z0-9]{16,247}")
CHECKOUT_HOSTS = ("checkout.stripe.com",)  # where a phone may be sent to pay
VERIFY_HOSTS = ("verify.stripe.com",)  # and for the ID check
# Every path a request may take (after API_BASE), as fixed shapes.
_ID = r"[A-Za-z0-9]{1,200}"
PATHS = tuple(re.compile(p) for p in (
    r"/balance",
    r"/checkout/sessions",
    rf"/checkout/sessions/cs_test_{_ID}(?:/expire)?",
    rf"/subscriptions/sub_{_ID}",
    rf"/customers/cus_{_ID}",
    rf"/invoices/in_{_ID}",
    r"/identity/verification_sessions",
    rf"/identity/verification_sessions/vs_{_ID}(?:/redact)?",
    rf"/identity/verification_reports/vr_{_ID}",
))
_V1 = re.compile(r"[0-9a-f]{64}")
_EVENT_ID = re.compile(r"evt_[A-Za-z0-9]{1,200}")
LIVE_REFUSED = "STRIPE_SECRET_KEY isn't a sandbox key (sk_test_). Belong runs Stripe in its sandbox only."


class SandboxOnly(Exception):
    """A key that isn't a sandbox key, or an answer from live mode. Its words are fixed: never any part of a key."""

    def __init__(self, what: str = LIVE_REFUSED):
        super().__init__(what)


class StripeError(Exception):
    """A call that failed: the HTTP status and Stripe's error type and code at most, never the body."""

    def __init__(self, what: str, status: int = 0, kind: str = "", code: str = ""):
        super().__init__(" ".join(x for x in (what, str(status) if status else "", kind, code) if x))
        self.status, self.kind, self.code = status, kind, code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is never followed: urllib would follow it to any address, carrying the key."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _http(method: str, url: str, body, headers: dict, timeout) -> tuple:
    """The one place a socket opens: (status, raw body). An HTTP error answer is returned, not raised; a redirect is
    one (never followed). Tests and the probe pass http= instead."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read(MAX_RESPONSE_BYTES + 1)
        finally:
            e.close()
    except (urllib.error.URLError, OSError) as e:
        raise StripeError("unreachable") from None


def live(answer: dict) -> bool:
    """Did this answer come from live mode? Anything from it stops the client for good."""
    return answer.get("livemode") is True


def sandbox_answer(answer: dict) -> bool:
    """Does the balance say sandbox, exactly (livemode false, not missing)? Nothing else goes out until it has."""
    return answer.get("livemode") is False


def encode(params) -> str:
    """Stripe's form encoding of (key, value) pairs, keys as given (nested and array keys already bracketed)."""
    return urllib.parse.urlencode([(str(k), str(v)) for k, v in params])


def from_env(environ, http=None, clock=time.time):
    """The only way product code builds a client (server.serve and nothing else calls it): None without
    STRIPE_SECRET_KEY; SandboxOnly for a key that isn't a sandbox key, a STRIPE_PUBLISHABLE_KEY that isn't pk_test_,
    or a malformed STRIPE_WEBHOOK_SECRET. Nothing is sent here (confirm_sandbox does that)."""
    key = (environ.get("STRIPE_SECRET_KEY") or "").strip()
    if not key:
        return None
    publishable = (environ.get("STRIPE_PUBLISHABLE_KEY") or "").strip()
    if publishable and not PUBLISHABLE_KEY.fullmatch(publishable):
        raise SandboxOnly("STRIPE_PUBLISHABLE_KEY isn't a sandbox key (pk_test_). Belong runs Stripe in its sandbox "
                          "only.")
    whsec = (environ.get("STRIPE_WEBHOOK_SECRET") or "").strip() or None
    return Stripe(key, whsec, http=http, clock=clock)


class Stripe:
    """The client. Build it with from_env in product code; tests and the probe build it with a stub http."""

    def __init__(self, secret_key, webhook_secret=None, http=None, clock=time.time):
        if not (isinstance(secret_key, str) and SECRET_KEY.fullmatch(secret_key)):
            raise SandboxOnly()
        if webhook_secret is not None and not (isinstance(webhook_secret, str)
                                               and WEBHOOK_SECRET.fullmatch(webhook_secret)):
            raise SandboxOnly("STRIPE_WEBHOOK_SECRET isn't a webhook signing secret (whsec_).")
        self._key, self._whsec, self._http, self._clock = secret_key, webhook_secret, http, clock
        self._sandbox_confirmed = False
        self._disabled = False
        self.sent = []  # every request as it went: (method, path, [(key, value), ...]); never a key (audit A19)

    def __repr__(self) -> str:
        return f"<Stripe sandbox client, webhooks {'on' if self._whsec else 'off'}>"

    @property
    def webhooks(self) -> bool:
        return self._whsec is not None

    # -- calls ------------------------------------------------------------------------------------------------------

    def confirm_sandbox(self) -> None:
        """GET /v1/balance: its livemode must be exactly False, else SandboxOnly and the client stops for good."""
        if self._disabled:
            raise SandboxOnly()
        answer = self._request("GET", "/balance", ())
        if not sandbox_answer(answer):
            self._disabled = True
            raise SandboxOnly()
        self._sandbox_confirmed = True

    def call(self, method: str, path: str, params=(), idempotency_key=None) -> dict:
        """One flow call: the sandbox confirmed first; path one of PATHS; params (key, value) string pairs."""
        if self._disabled:
            raise SandboxOnly()
        if not self._sandbox_confirmed:
            self.confirm_sandbox()
        return self._request(method, path, params, idempotency_key)

    def _request(self, method: str, path: str, params, idempotency_key=None) -> dict:
        if method not in ("GET", "POST", "DELETE"):
            raise StripeError("method")
        if not isinstance(path, str) or not any(p.fullmatch(path) for p in PATHS):
            raise StripeError("path")
        pairs = [(str(k), str(v)) for k, v in params]
        query = encode(pairs)
        url = API_BASE + path + ("?" + query if query and method != "POST" else "")
        body = query.encode() if method == "POST" else None
        headers = {"Authorization": f"Bearer {self._key}", "Stripe-Version": STRIPE_VERSION, "User-Agent": "Belong"}
        if method == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Idempotency-Key"] = str(idempotency_key or "")[:255] or hashlib.sha256(
                f"{path}|{query}".encode()).hexdigest()
        self.sent.append((method, path, pairs))
        status, raw = (self._http or _http)(method, url, body, headers, TIMEOUT)  # _http looked up now
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RESPONSE_BYTES:
            raise StripeError("answer too large", status)
        if 300 <= status < 400:
            raise StripeError("redirect refused", status)
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise StripeError("answer unreadable", status) from None
        if not isinstance(answer, dict):
            raise StripeError("answer unreadable", status)
        if status >= 400 or status < 200:
            err = answer.get("error") if isinstance(answer.get("error"), dict) else {}
            kind = err.get("type") if isinstance(err.get("type"), str) and re.fullmatch(r"[a-z_]{1,64}",
                                                                                        err.get("type")) else ""
            code = err.get("code") if isinstance(err.get("code"), str) and re.fullmatch(r"[a-z_]{1,64}",
                                                                                        err.get("code")) else ""
            raise StripeError("refused", status, kind, code)
        if live(answer):
            self._disabled = True
            raise SandboxOnly()
        return answer

    # -- typed helpers: plain values only --------------------------------------------------------------------------

    def create_checkout(self, params, idempotency_key) -> dict:
        return self.call("POST", "/checkout/sessions", params, idempotency_key)

    def get_checkout(self, cs: str) -> dict:
        return self.call("GET", f"/checkout/sessions/{cs}")

    def expire_checkout(self, cs: str, idempotency_key) -> dict:
        return self.call("POST", f"/checkout/sessions/{cs}/expire", (), idempotency_key)

    def get_subscription(self, sub: str) -> dict:
        return self.call("GET", f"/subscriptions/{sub}")

    def cancel_subscription(self, sub: str) -> dict:
        return self.call("DELETE", f"/subscriptions/{sub}")

    def delete_customer(self, cus: str) -> dict:
        return self.call("DELETE", f"/customers/{cus}")

    def get_invoice(self, inv: str) -> dict:
        return self.call("GET", f"/invoices/{inv}")

    def create_identity(self, params, idempotency_key) -> dict:
        return self.call("POST", "/identity/verification_sessions", params, idempotency_key)

    def get_identity(self, vs: str) -> dict:
        return self.call("GET", f"/identity/verification_sessions/{vs}")

    def get_report(self, vr: str) -> dict:
        return self.call("GET", f"/identity/verification_reports/{vr}",
                         (("expand[]", "document.dob"), ("expand[]", "document.sex"), ("expand[]", "document.number")))

    def redact_identity(self, vs: str, idempotency_key) -> dict:
        return self.call("POST", f"/identity/verification_sessions/{vs}/redact", (), idempotency_key)

    # -- webhooks ---------------------------------------------------------------------------------------------------

    def verify_event(self, raw: bytes, header) -> dict:
        """A webhook's event, once its signature proves Stripe sent it to this endpoint: StripeError("signature")
        otherwise, and always without a webhook secret."""
        if self._whsec is None or not isinstance(raw, (bytes, bytearray)) or not isinstance(header, str):
            raise StripeError("signature")
        if len(header) > HEADER_MAX:
            raise StripeError("signature")
        parts = header.split(",")
        if len(parts) > HEADER_PAIRS_MAX:
            raise StripeError("signature")
        stamps, signatures = [], []
        for part in parts:
            name, eq, value = part.strip().partition("=")
            if not eq:
                raise StripeError("signature")
            if name == "t":
                stamps.append(value)
            elif name == "v1":
                if not _V1.fullmatch(value):
                    raise StripeError("signature")
                signatures.append(value)
        if len(stamps) != 1 or not stamps[0].isascii() or not stamps[0].isdigit() or len(stamps[0]) > 12 \
                or not signatures:
            raise StripeError("signature")
        t = int(stamps[0])
        if abs(self._clock() - t) > TOLERANCE:
            raise StripeError("signature")
        expected = hmac.new(self._whsec.encode(), f"{t}.".encode() + bytes(raw), hashlib.sha256).hexdigest()
        if not any(hmac.compare_digest(expected, s) for s in signatures):
            raise StripeError("signature")
        try:
            event = json.loads(bytes(raw).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise StripeError("signature") from None
        obj = (event.get("data") or {}).get("object") if isinstance(event, dict) and \
            isinstance(event.get("data"), dict) else None
        if not (isinstance(event, dict) and isinstance(event.get("id"), str) and _EVENT_ID.fullmatch(event["id"])
                and isinstance(event.get("type"), str) and event.get("livemode") is False and isinstance(obj, dict)
                and isinstance(obj.get("id"), str)):
            raise StripeError("signature")
        return event


def sign_event(secret: str, raw: bytes, t: int) -> str:
    """The Stripe-Signature header Stripe would send for this body at time t (tests, the probe and stripe_fake)."""
    return f"t={t},v1=" + hmac.new(secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()


def stripe_url(url, hosts) -> bool:
    """Is this an https address on one of these Stripe hosts (no port, no user part)? Where a phone may be sent."""
    if not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and port is None and "@" not in parts.netloc and parts.hostname in hosts
