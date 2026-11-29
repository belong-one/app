"""The ID check and payments through Stripe, in Stripe's sandbox (SPEC §2, "The ID check" and "Plans"). OPEN SOURCE.

A state machine over the account store's `payments` rows (accounts.py), one way, each step one compare-and-set:

  fee         creating -> open -> paid -> spent            (open -> expired / canceled; a $0 fee starts paid)
  monthly     creating -> open -> live -> ended            (open -> expired / canceled)
  signup_fee  creating -> open -> paid -> spent            (a new account's own fee, bound to its browser)
  identity    creating -> open -> verified -> applied      (or -> failed, also once ID_CHECK_DAYS old and still under
                                                           way; every end state is due for redaction)

What Stripe is sent: a random ref (32 hex characters, made for one payment), the amount from plans.py, Belong's return
addresses, and for the ID check: a document with a matching live selfie. Never an account id, a username, a first name,
an email address or a phone number. The person types their card and email into Stripe's page, and their document and
selfie into Stripe's ID page, never into Belong.

What Belong reads back, and only after checking the object is the row's own (its Stripe id, ref and metadata), in
sandbox mode, and paid or verified: of a Checkout, its status, payment status, mode, amount, currency, subscription
and customer; of an ID check, only the date of birth (kept as the account's birthday, which only ever gives its age band; 18 or
over), the sex on the document (female or
male; anything else and the person chooses their gender, kept as stated) and the document's number, country and type,
which become a keyed hash (one verified account per document) and are never kept (facts_from_report), except the
document's issuing country, kept on its own as an ISO 3166-1 alpha-2 code (document_country; accounts.py id_country) only
while the account is verified by the ID check, for the country step of Belong's proof check of public badge applications
(proof_check.py), and for nothing else, and the name printed on the document (document_name; accounts.py id_name), kept
only while the account is verified by the ID check, used only in that account's own public badge proof checks in place
of a photo of its identity document, and never shown to anyone. Then Stripe redacts the session, and the sweep checks
that it did.

Only Stripe's own word verifies or upgrades an account, once: a webhook only when its signature proves Stripe sent it
(stripe_api.verify_event), and even then Belong decides nothing from its body but the object's id, which it fetches
back from Stripe; a return page only for the row's own account, from a browser signed in to it (or, for a new
account, the browser that started it), and never on the URL's word (cancel=1 included); each row applies once, in one
transaction with its account (accounts.AccountStore.apply_payment). A new account's ID check is never finished by a
webhook: only its own browser opens the account. A gender the document doesn't give is set only by the person.

Calls to Stripe run off every lock; only the apply takes the session's lock (session.stripe_apply), then the store's.
Standard library only; it imports stripe_api, schema and plans.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
import unicodedata
from datetime import date

from .accounts import id_name_ok
from .schema import GENDERS, age_band_on
from .stripe_api import CHECKOUT_HOSTS, VERIFY_HOSTS, SandboxOnly, StripeError, stripe_url

IDENTITY_PER_DAY = 5  # ID check sessions one account (or one sign-up's browser) may start a day, whatever pays
PENDING_CHECK_EVERY = 10  # seconds between two return checks without a ref, per account
PENDING_SECONDS = 24 * 3600  # how long a new account's typed facts wait in memory for its ID check
PENDING_CAP = 1000
REDACT_POLL_DAYS = 1
# An ID check under way (open at Stripe, or verified and waiting for its last step: a new account opened from its own
# browser, or a gender its document didn't give) ends after this many days whatever happened: failed, its derived facts
# gone and its session redacted. Two calendar days: always past a new account's sign-up cookie and its typed facts in
# memory (a day each), so nothing can finish it any more.
ID_CHECK_DAYS = 2
_REF = re.compile(r"[0-9a-f]{32}")
_DOC_NUMBER = re.compile(r"[A-Z0-9]{3,32}")
_COUNTRY = re.compile(r"[A-Z]{2}")
DOCUMENT_TYPES = ("passport", "id_card", "driving_license")
# Fixed words for the person.
NOTHING = "Nothing to finish here."
UNDER_18 = "Belong is for people 18 and over."
TAKEN = "That identity document already verified another account."
CHECK_FAILED = "Your ID check didn't go through. Try again."
TRIES_USED = "You've used this fee's tries. Pay again to try once more."
TOO_MANY = "You've started enough ID checks today. Try again tomorrow."
UNREACHABLE = "Stripe can't be reached right now. Try again in a minute."
ALREADY = "Your account is already verified."
ON_MONTHLY = "You're already on Monthly."
NOT_MONTHLY = "You're on Free already."
PAYMENT_FAILED = "Your Monthly payment didn't go through. Stripe will try again."
VERIFIED_HOW = "Checked by the ID provider. Belong received only these three facts:"
CHECKOUT_NAMES = {"fee": "Belong ID check", "signup_fee": "Belong ID check", "monthly": "Belong Monthly"}


class PayError(Exception):
    """A refusal, in words the person can read."""


# What any ID check step gets while the ID check is off (switches.py on the server): no session is made or read, no fee
# is taken for one, and nothing verifies an account. Monthly and its payments go on as ever.
ID_CHECK_OFF = "That isn't something Belong can do."


# -- what Belong reads from an ID check ---------------------------------------------------------------------------------

def _age(dob, today: date):
    if not isinstance(dob, dict):
        return None
    y, m, d = dob.get("year"), dob.get("month"), dob.get("day")
    if not all(type(x) is int for x in (y, m, d)):
        return None
    try:
        born = date(y, m, d)
    except ValueError:
        return None
    if born > today:
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def plain_number(number) -> str | None:
    """A document number in one form (NFKC, upper case, spaces, dashes and dots taken out), or None."""
    if not isinstance(number, str) or len(number) > 64:
        return None
    text = re.sub(r"[\s.\-]", "", unicodedata.normalize("NFKC", number)).upper()
    return text if _DOC_NUMBER.fullmatch(text) else None


def facts_from_report(report: dict, today: date) -> tuple:
    """The only facts Belong takes from a verified report: (age band, gender or None, document text, birthday). The
    birthday is the document's date of birth (YYYY-MM-DD), kept as the account's own and never shown or sent (only the
    age band worked out from it is); the age band from it on today's real date (schema.age_band_on; under 18
    refused, over 99 counts as 99); the sex on the document (female -> woman, male -> man, anything else -> None: the person chooses); and the document's country, type and number in
    one form, which the caller turns into a keyed hash and never keeps. Address, files, place of birth and expiry are
    never read; the name only by document_name, for its own use. PayError when the report can't verify anyone."""
    doc = report.get("document") if isinstance(report, dict) else None
    if not isinstance(doc, dict):
        raise PayError(CHECK_FAILED)
    age = _age(doc.get("dob"), today)
    if age is None:
        raise PayError(CHECK_FAILED)
    if age < 18:
        raise PayError(UNDER_18)
    dob = doc["dob"]
    born = f"{dob['year']:04d}-{dob['month']:02d}-{dob['day']:02d}"
    band = age_band_on(born, today.isoformat())
    sex = doc.get("sex")
    gender = {"female": "woman", "male": "man"}.get(sex) if isinstance(sex, str) else None
    number = plain_number(doc.get("number"))
    country = doc.get("issuing_country")
    kind = doc.get("type")
    if number is None or not (isinstance(country, str) and _COUNTRY.fullmatch(country)) or kind not in DOCUMENT_TYPES:
        raise PayError(CHECK_FAILED)
    text = f"stripe|{country}|{kind}|{number}"
    return band, gender, text[:64], born


def document_country(report):
    """The issuing country of a verified report's document as an ISO 3166-1 alpha-2 code (two capital letters), or
    None. All Belong keeps of where anyone is from: nothing else of the document is read for it."""
    doc = report.get("document") if isinstance(report, dict) else None
    country = doc.get("issuing_country") if isinstance(doc, dict) else None
    return country if isinstance(country, str) and _COUNTRY.fullmatch(country) else None


def document_name(report):
    """The name printed on a verified report's document (its first and last names, joined by a space, NFKC and with
    runs of spaces made one), or None when it isn't one the store keeps (accounts.id_name_ok). Kept only while the
    account is verified by the ID check, read only for that account's own public badge proof checks (in place of a photo
    of its identity document), never shown to anyone."""
    doc = report.get("document") if isinstance(report, dict) else None
    if not isinstance(doc, dict):
        return None
    parts = [doc.get("first_name"), doc.get("last_name")]
    if not all(isinstance(p, str) for p in parts):
        return None
    name = " ".join(unicodedata.normalize("NFKC", " ".join(parts)).split())
    return name if id_name_ok(name) else None


# -- a new account's typed facts, in memory only -------------------------------------------------------------------------

class PendingSignups:
    """A new account's typed facts (first name, age band, gender, username, channel address) while its fee and ID check run: in
    memory only, never on disk, keyed by its fee's ref and bound to its browser (a hash of its own sign-up cookie), for
    PENDING_SECONDS. At PENDING_CAP, new ones are refused, never old ones dropped."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._held = {}  # ref -> (browser hash, facts, until)

    def _trim(self, now):
        for ref in [r for r, (_, _, until) in self._held.items() if until <= now]:
            del self._held[ref]

    def hold(self, ref: str, browser_hash: str, facts: dict) -> bool:
        with self._lock:
            now = self._clock()
            self._trim(now)
            if len(self._held) >= PENDING_CAP:
                return False
            self._held[ref] = (browser_hash, dict(facts), now + PENDING_SECONDS)
            return True

    def get(self, ref, browser_hash) -> dict | None:
        with self._lock:
            self._trim(self._clock())
            held = self._held.get(ref)
            return dict(held[1]) if held is not None and held[0] == browser_hash else None

    def drop(self, ref) -> None:
        with self._lock:
            self._held.pop(ref, None)


def browser_hash(token: str) -> str:
    return hashlib.sha256(f"signup|{token}".encode()).hexdigest()


# -- the flows ------------------------------------------------------------------------------------------------------------

class Payments:
    """The flows, over one Stripe client (stripe_api.Stripe), the account store and the demo session (duck-typed: its
    lock, plan_numbers, _real_now, document_key, stripe_apply, stripe_notice)."""

    def __init__(self, stripe, store, session):
        self.stripe, self.store, self.session = stripe, store, session
        self.pending = PendingSignups()
        self._checked = {}  # account id -> when its last return check without a ref ran (monotonic)
        self._checked_lock = threading.Lock()
        self.webhook_failures = 0  # a counter only, never a body
        self._sweeping = threading.Lock()  # one sweep at a time
        self._input = set()  # refs of ID checks Stripe last said wait for the person (memory only, asked again)

    # -- small helpers -------------------------------------------------------------------------------------------------

    def _now(self) -> str:
        return self.session._real_now()

    def _today(self) -> date:
        return date.fromisoformat(self._now()[:10])

    def _numbers(self) -> dict:
        return self.session.plan_numbers

    @staticmethod
    def _url(origin: str, back: str, ref: str, cancel: bool = False) -> str:
        return f"{origin}{back}{'&' if '?' in back else '?'}pay={ref}" + ("&cancel=1" if cancel else "")

    @staticmethod
    def _mine(obj: dict, row: dict) -> bool:
        """Is this Stripe object the row's own: its id, the ref on it twice, and sandbox mode?"""
        meta = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
        return (obj.get("id") == row["stripe_id"] and obj.get("livemode") is False
                and obj.get("client_reference_id") == row["ref"] and meta.get("belong_ref") == row["ref"])

    def _call(self, fn, *args):
        try:
            return fn(*args)
        except SandboxOnly:
            raise
        except StripeError:
            raise PayError(UNREACHABLE) from None

    # -- starting ------------------------------------------------------------------------------------------------------

    def _checkout(self, kind: str, ref: str, origin: str, back: str) -> str:
        n = self._numbers()
        dollars = n["monthly_price_usd"] if kind == "monthly" else n["verification_fee_usd"]
        params = [("mode", "subscription" if kind == "monthly" else "payment"),
                  ("line_items[0][price_data][currency]", "usd"),
                  ("line_items[0][price_data][unit_amount]", str(100 * dollars)),
                  ("line_items[0][price_data][product_data][name]", CHECKOUT_NAMES[kind]),
                  ("line_items[0][quantity]", "1")]
        if kind == "monthly":
            params.append(("line_items[0][price_data][recurring][interval]", "month"))
        params += [("client_reference_id", ref), ("metadata[belong_ref]", ref),
                   ("success_url", self._url(origin, back, ref)), ("cancel_url", self._url(origin, back, ref, True)),
                   ("payment_method_types[]", "card"), ("adaptive_pricing[enabled]", "false")]
        if kind == "monthly":
            params.append(("subscription_data[metadata][belong_ref]", ref))
        else:
            params.append(("customer_creation", "if_required"))
        cs = self._call(self.stripe.create_checkout, params, f"{ref}:checkout")
        if not (isinstance(cs.get("id"), str) and cs["id"].startswith("cs_test_") and stripe_url(cs.get("url"),
                                                                                                    CHECKOUT_HOSTS)):
            raise PayError(UNREACHABLE)
        self.store.advance(ref, "creating", "open", self._now(), stripe_id=cs["id"])
        return cs["url"]

    def start_verification(self, account_id: str, origin: str, back: str) -> dict:
        """Get verified (the Plan screen's button, or Monthly's included check): the ID check a paid fee or a live
        Monthly covers, else a Checkout for the fee (a $0 fee: a paid row straight away). Its reply carries where
        the phone goes next."""
        self._id_check_on()
        row = self.store.get(account_id)
        if row is None:
            raise PayError(NOTHING)
        if row["verified"]:
            raise PayError(ALREADY)
        open_row = self.store.open_identity_for(account_id)
        if open_row is not None:
            return self._identity_state(open_row, "go")
        cover = self.cover_of(account_id)
        if cover is not None:
            return self._identity_for_cover(cover, origin, back)
        fee = self._numbers()["verification_fee_usd"]
        if fee == 0:
            ref = self.store.new_payment("fee", "paid", self._now(), account_id=account_id, amount_cents=0,
                                         currency="usd")
            return self._identity_for_cover(self.store.payment(ref), origin, back)
        ref = self.store.new_payment("fee", "creating", self._now(), account_id=account_id, amount_cents=100 * fee,
                                     currency="usd")
        return {"redirect": self._checkout("fee", ref, origin, back)}

    def cover_of(self, account_id) -> dict | None:
        """The live Monthly or paid fee that covers this account's next ID check, if any (then Get verified costs
        nothing more)."""
        for p in reversed(self.store.payments_of(account_id)):
            if (p["kind"] == "monthly" and p["state"] == "live") or (p["kind"] == "fee" and p["state"] == "paid"):
                ident = self.store.identity_for(p["ref"])
                if ident is None or ident["state"] not in ("failed", "canceled", "expired", "applied"):
                    return p
        return None

    def start_monthly(self, account_id: str, origin: str, back: str) -> dict:
        row = self.store.get(account_id)
        if row is None:
            raise PayError(NOTHING)
        if row["plan"] == "monthly":
            raise PayError(ON_MONTHLY)
        price = self._numbers()["monthly_price_usd"]
        ref = self.store.new_payment("monthly", "creating", self._now(), account_id=account_id,
                                     amount_cents=100 * price, currency="usd")
        return {"redirect": self._checkout("monthly", ref, origin, back)}

    def end_monthly(self, account_id: str) -> dict:
        """Back to Free: the subscription canceled at Stripe at once, then Free. The later deleted event is a no-op."""
        row = self.store.get(account_id)
        if row is None or row["plan"] != "monthly":
            raise PayError(NOT_MONTHLY)
        live = [p for p in self.store.payments_of(account_id) if p["kind"] == "monthly" and p["state"] == "live"]
        for p in live:
            try:
                self.stripe.cancel_subscription(p["stripe_id"])
            except StripeError as e:
                if e.status != 404:
                    raise PayError(UNREACHABLE) from None
            self._end_row(p)
        if not live:  # an account put on Monthly some other way (the simulated path before Stripe was set up)
            with self.session.lock:
                self.session.stripe_plan(account_id, "free")
        return {"done": "free"}

    def _end_row(self, p: dict) -> None:
        with self.session.lock:
            if self.store.end_plan_row(p["ref"], self._now()):
                self.session.stripe_plan(p["account_id"], "free")

    def start_signup(self, token: str, facts: dict, origin: str, back: str) -> dict:
        """A new account straight through the ID check: its typed facts held in memory (PendingSignups), bound to its
        browser's own sign-up cookie (token), its fee paid on Checkout (a $0 fee: paid straight away)."""
        self._id_check_on()
        bh = browser_hash(token)
        fee = self._numbers()["verification_fee_usd"]
        ref = self.store.new_payment("signup_fee", "paid" if fee == 0 else "creating", self._now(), browser_hash=bh,
                                     amount_cents=100 * fee, currency="usd")
        if not self.pending.hold(ref, bh, facts):
            self.store.advance(ref, "paid" if fee == 0 else "creating", "canceled", self._now())
            raise PayError("Belong isn't opening new accounts right now. Try again later.")
        if fee == 0:
            return self._identity_for_cover(self.store.payment(ref), origin, back)
        return {"redirect": self._checkout("signup_fee", ref, origin, back)}

    # -- the ID check ----------------------------------------------------------------------------------------------------

    def _verify_on(self) -> bool:
        """Is the ID check on (DemoSession.verify_on, the server's switch)?"""
        return getattr(self.session, "verify_on", True) is not False

    def _id_check_on(self) -> None:
        if not self._verify_on():
            raise PayError(ID_CHECK_OFF)

    def _identity_for_cover(self, cover: dict, origin: str, back: str) -> dict:
        self._id_check_on()
        try:
            ref, _ = self.store.begin_identity(cover["ref"], IDENTITY_PER_DAY, self._now())
        except Exception as e:  # StoreError: nothing pays, or the daily cap
            raise PayError(TOO_MANY if "today" in str(e) else NOTHING) from None
        row = self.store.payment(ref)
        if row["state"] == "creating":
            params = [("type", "document"), ("options[document][require_matching_selfie]", "true"),
                      ("options[document][require_live_capture]", "true"),
                      ("options[document][allowed_types][]", "passport"),
                      ("options[document][allowed_types][]", "id_card"),
                      ("options[document][allowed_types][]", "driving_license"),
                      ("client_reference_id", ref), ("metadata[belong_ref]", ref),
                      ("return_url", self._url(origin, back, ref))]
            vs = self._call(self.stripe.create_identity, params, f"{ref}:identity")
            if not (isinstance(vs.get("id"), str) and vs["id"].startswith("vs_")):
                raise PayError(UNREACHABLE)
            self.store.advance(ref, "creating", "open", self._now(), stripe_id=vs["id"])
            if stripe_url(vs.get("url"), VERIFY_HOSTS):
                return {"redirect": vs["url"]}
            row = self.store.payment(ref)
        return self._identity_state(row, "go")

    def _identity_state(self, row: dict, how: str, event_id=None) -> dict:
        """Read the identity row's session back from Stripe and act on it, the same for every caller. Only what the
        reply says next differs, by how it was asked: "go" (the person asked to verify: a session waiting for them sends
        them back to Stripe's page), "back" (Stripe's return page: a failed try is said once, nothing sends them away),
        "poll" (the phone's background check: never an address, never a refusal said again) and "hook" (a webhook or
        the sweep: nothing for a person). While the ID check is off, nothing is read or applied: {}."""
        if not self._verify_on():
            return {}
        if row["state"] == "verified":
            if row["account_id"] is None:
                return {"signup": True}  # a new account's: only its browser opens it (and asks for a gender it needs)
            return {"needs": "gender"} if row["gender"] is None else self._finish_verified(row, event_id)
        if row["state"] != "open":
            return self._final(row)
        vs = self._call(self.stripe.get_identity, row["stripe_id"])
        if not self._session_ok(vs, row):
            raise PayError(NOTHING)
        status = vs.get("status")
        if status == "requires_input":
            self._input.add(row["ref"])
        else:
            self._input.discard(row["ref"])
        if status == "processing":
            return {"pending": True}
        if status == "canceled":
            self._fail(row, None)
            return {"error": CHECK_FAILED}
        if status == "requires_input":
            err = vs.get("last_error") if isinstance(vs.get("last_error"), dict) else None
            vr = vs.get("last_verification_report")
            if err is not None and err.get("code") == "under_supported_age":
                self._fail(row, UNDER_18)
                return {"error": UNDER_18}
            if err is not None and isinstance(vr, str) and vr.startswith("vr_"):
                cap = self._numbers().get("id_check_tries", 3)
                tries = self.store.count_try(row["ref"], vr, cap)
                if tries is not None and tries >= cap:
                    self._fail(row, TRIES_USED)
                    return {"error": TRIES_USED}
                if how == "back":
                    return {"error": CHECK_FAILED, "retry": True}
            if how == "go" and stripe_url(vs.get("url"), VERIFY_HOSTS):
                return {"redirect": vs["url"]}
            return {}
        if status != "verified":
            raise PayError(NOTHING)
        vr = vs.get("last_verification_report")
        if not (isinstance(vr, str) and vr.startswith("vr_")):
            raise PayError(NOTHING)
        report = self._call(self.stripe.get_report, vr)
        doc = None
        if not self._report_ok(report, vr, row):
            self._fail(row, CHECK_FAILED)
            return {"error": CHECK_FAILED}
        try:
            band, gender, text, born = facts_from_report(report, self._today())
            country = document_country(report)
            name = document_name(report)
        except PayError as e:
            self._fail(row, str(e))
            return {"error": str(e)}
        finally:
            report = doc = None  # the raw answer goes no further than this function
        id_key = self.session.document_key(text)
        text = None
        if not self.store.document_free(id_key, row["account_id"], self._now()):
            self._fail(row, TAKEN)
            return {"error": TAKEN}
        # The derived facts only, on a row that can't be applied yet (a new account's, or no sex on the document).
        if row["account_id"] is None or gender is None:
            self.store.advance(row["ref"], "open", "verified", self._now(), age_band=band, birth_date=born,
                               gender=gender, id_key=id_key, id_country=country, id_name=name)
            row = self.store.payment(row["ref"])
            return {"signup": True} if row["account_id"] is None else {"needs": "gender"}
        return self._apply_identity(row, "open", {"age_band": band, "birth_date": born, "gender": gender,
                                                  "gender_stated": False,
                                                  "id_key": id_key, "id_country": country, "id_name": name},
                                 event_id)

    @classmethod
    def _session_ok(cls, vs: dict, row: dict) -> bool:
        """The row's own ID check session, of a document with a matching selfie, in sandbox mode."""
        options = vs.get("options") if isinstance(vs.get("options"), dict) else {}
        document = options.get("document") if isinstance(options.get("document"), dict) else {}
        return cls._mine(vs, row) and vs.get("type") == "document" and document.get("require_matching_selfie") is True

    @staticmethod
    def _report_ok(report: dict, vr: str, row: dict) -> bool:
        """The session's own last report, in sandbox mode, with its document and its selfie both verified."""
        doc = report.get("document") if isinstance(report.get("document"), dict) else {}
        selfie = report.get("selfie") if isinstance(report.get("selfie"), dict) else {}
        return (report.get("id") == vr and report.get("verification_session") == row["stripe_id"]
                and report.get("livemode") is False and doc.get("status") == "verified"
                and selfie.get("status") == "verified")

    def _apply_identity(self, row: dict, from_state: str, facts: dict, event_id=None) -> dict:
        with self.session.lock:
            won, state = self.session.stripe_apply(row["ref"], from_state, "applied", account_id=row["account_id"],
                                                   facts=facts, covers_to="spent", event_id=event_id)
        if state == "document":
            return {"error": TAKEN}
        return {"done": "verified"} if won or state == "applied" else self._final(self.store.payment(row["ref"]))

    def _finish_verified(self, row: dict, event_id=None) -> dict:
        """A verified row whose facts are complete but not applied yet: a new account's (only its browser opens it)."""
        if row["account_id"] is None:
            return {"signup": True}
        return self._apply_identity(row, "verified", {"age_band": row["age_band"], "birth_date": row.get("birth_date"),
                                                      "gender": row["gender"],
                                                      "gender_stated": False, "id_key": row["id_key"],
                                                      "id_country": row.get("id_country"),
                                                      "id_name": row.get("id_name")}, event_id)

    def _fail(self, row: dict, why) -> None:
        """An identity row that can't verify anyone (final): failed, due for redaction, and its fee spent."""
        self._input.discard(row["ref"])
        self.store.advance(row["ref"], row["state"], "failed", self._now())
        cover = self.store.payment(row["covers"]) if row["covers"] else None
        if cover is not None and cover["state"] == "paid":
            self.store.advance(cover["ref"], "paid", "spent", self._now())

    @staticmethod
    def _final(row) -> dict:
        if row is None:
            return {}
        if row["state"] == "applied":
            return {"done": "verified"}
        if row["state"] == "failed":
            return {"error": CHECK_FAILED}
        return {}

    def set_gender(self, account_id, gender, ref=None, token=None) -> dict:
        """The person's own choice of gender when their document gave none (only theirs: a webhook never sets one):
        applied with the gender kept as stated. A new account's goes through open_signup instead."""
        if gender not in GENDERS:
            raise PayError("Please choose your gender.")
        row = self.store.open_identity_for(account_id) if account_id else None
        if row is None or row["state"] != "verified" or row["gender"] is not None:
            raise PayError(NOTHING)
        return self._apply_identity(row, "verified", {"age_band": row["age_band"], "birth_date": row.get("birth_date"),
                                                      "gender": gender,
                                                      "gender_stated": True, "id_key": row["id_key"],
                                                      "id_country": row.get("id_country"),
                                                      "id_name": row.get("id_name")})

    # -- the return page ---------------------------------------------------------------------------------------------

    def confirm(self, ref, account_ids, origin: str, back: str, token=None, cancel: bool = False) -> dict:
        """The return page's check (pay_return with a ref): the row must exist and be one of this browser's own
        accounts (account_ids), or a new account's started by this browser (token: its sign-up cookie); anything else
        is NOTHING. Then the row's own Stripe object is fetched and the same checks as a webhook's applied."""
        row = self.store.payment(ref) if isinstance(ref, str) and _REF.fullmatch(ref) else None
        if row is None or not self._owns(row, account_ids, token):
            raise PayError(NOTHING)
        reply = self._confirm_row(row, cancel, True, origin=origin, back=back)
        self.sweep_later()  # the person's reply doesn't wait on it
        return reply

    @classmethod
    def _owns(cls, row: dict, account_ids, token) -> bool:
        """Is this row this browser's: one of the accounts it is signed in to, or a new account it started?"""
        if row["account_id"] is not None:
            return row["account_id"] in set(account_ids or ())
        return cls._browser_ok(row, token)

    @staticmethod
    def _browser_ok(row: dict, token) -> bool:
        """A new account's row, and this browser's own sign-up cookie is the one it was started with."""
        return row["account_id"] is None and isinstance(token, str) and isinstance(row.get("browser_hash"), str) \
            and row["browser_hash"] == browser_hash(token)

    def confirm_pending(self, account_id) -> dict:
        """The return check without a ref (a reload, another device, a session still processing): the account's own
        open identity row, at most once every PENDING_CHECK_EVERY seconds per account. Nothing while the ID check is
        off."""
        if not self._verify_on():
            return {}
        row = self.store.open_identity_for(account_id)
        if row is None:
            return {}
        with self._checked_lock:
            now = time.monotonic()
            if now - self._checked.get(account_id, -1e9) < PENDING_CHECK_EVERY:
                return {"pending": True} if row["state"] == "open" else {"needs": "gender"}
            self._checked[account_id] = now
        return self._identity_state(row, "poll")

    def _confirm_row(self, row: dict, cancel: bool, person: bool, event_id=None, origin: str = "",
                     back: str = "/") -> dict:
        if row["kind"] == "identity":
            return self._identity_state(row, "back" if person else "hook", event_id)
        if row["state"] == "open":
            if cancel and not self._cancel(row):
                return {"done": "canceled"}
            cs = self._call(self.stripe.get_checkout, row["stripe_id"])
            if not self._mine(cs, row):
                raise PayError(NOTHING)
            if cs.get("status") == "expired":
                self.store.advance(row["ref"], "open", "canceled" if cancel else "expired", self._now())
                return {"done": "canceled"}
            if not self._paid(cs, row):
                return {}
            if row["kind"] == "monthly":
                sub_id = cs.get("subscription")
                sub = self._call(self.stripe.get_subscription, sub_id) if isinstance(sub_id, str) and \
                    sub_id.startswith("sub_") else {}
                meta = sub.get("metadata") if isinstance(sub.get("metadata"), dict) else {}
                if not (sub.get("id") == sub_id and sub.get("livemode") is False
                        and sub.get("status") in ("active", "trialing") and meta.get("belong_ref") == row["ref"]):
                    return {}
                customer = cs.get("customer") if isinstance(cs.get("customer"), str) and \
                    cs["customer"].startswith("cus_") else None
                with self.session.lock:
                    self.session.stripe_apply(row["ref"], "open", "live", account_id=row["account_id"],
                                              plan="monthly", event_id=event_id,
                                              cols={"stripe_id": sub_id, "customer_id": customer})
            else:
                customer = cs.get("customer") if isinstance(cs.get("customer"), str) and \
                    cs["customer"].startswith("cus_") else None
                self.store.advance(row["ref"], "open", "paid", self._now(), customer_id=customer)
            row = self.store.payment(row["ref"])
        # Act on the row as it is now (a lost race is not an error).
        if row["kind"] in ("fee", "signup_fee") and row["state"] == "paid":
            if not person or not self._verify_on():
                return {"done": "paid"}
            return self._identity_for_cover(row, origin, back)
        if row["kind"] == "monthly" and row["state"] == "live":
            account = self.store.get(row["account_id"]) if row["account_id"] else None
            if person and account is not None and not account["verified"] and self._verify_on():
                ident = self.store.identity_for(row["ref"])
                if ident is None or ident["state"] not in ("failed", "canceled", "expired", "applied"):
                    return {"done": "monthly", **self._identity_for_cover(row, origin, back)}
            return {"done": "monthly"}
        if row["state"] in ("canceled", "expired"):
            return {"done": "canceled"}
        return {}

    def _cancel(self, row: dict) -> bool:
        """cancel=1 on the return address is never taken on its word: the Checkout is expired at Stripe (which refuses
        that for a complete one), and the caller then fetches it and decides on what Stripe says. True: fetch."""
        try:
            self.stripe.expire_checkout(row["stripe_id"], f"{row['ref']}:expire")
        except StripeError:
            pass
        return True

    @classmethod
    def _paid(cls, cs: dict, row: dict) -> bool:
        """Complete and paid, in the row's mode, for exactly the row's amount and currency."""
        mode = "subscription" if row["kind"] == "monthly" else "payment"
        return (cs.get("status") == "complete" and cs.get("payment_status") == "paid" and cs.get("mode") == mode
                and cls._amount_ok(cs, row))

    @staticmethod
    def _amount_ok(cs: dict, row: dict) -> bool:
        return cs.get("amount_total") == row["amount_cents"] and cs.get("currency") == row["currency"]

    # -- a new account straight through the ID check ---------------------------------------------------------------------

    def signup_ready(self, ref, token) -> dict | None:
        """The verified identity row of this browser's new account, ready to open (its derived facts complete, or
        waiting for the person's gender), or None."""
        row = self.store.payment(ref) if isinstance(ref, str) and _REF.fullmatch(ref) else None
        if row is None or row["kind"] != "identity" or row["account_id"] is not None or row["state"] != "verified" \
                or not self._browser_ok(row, token):
            return None
        return row

    def pending_facts(self, row: dict, token) -> dict | None:
        return self.pending.get(row["covers"], browser_hash(token)) if row.get("covers") else None

    def signup_opened(self, row: dict, account_id: str) -> bool:
        """After the session opened the account (lock held): the row applied to it, its fee row joined to it (so its
        Stripe customer goes with it), and the typed facts dropped. Whether this call won."""
        won = self.store.advance(row["ref"], "verified", "applied", self._now(), account_id=account_id)
        if won and row["covers"]:
            self.store.set_payment(row["covers"], account_id=account_id)
            self.store.advance(row["covers"], "paid", "spent", self._now())
            self.pending.drop(row["covers"])
        return won

    # -- webhooks ----------------------------------------------------------------------------------------------------

    HANDLED = ("checkout.session.completed", "checkout.session.expired", "customer.subscription.updated",
               "customer.subscription.deleted", "invoice.payment_failed", "identity.verification_session.verified",
               "identity.verification_session.requires_input", "identity.verification_session.canceled",
               "identity.verification_session.redacted", "identity.verification_session.processing")

    def handle_event(self, raw: bytes, header) -> int:
        """POST /api/stripe/webhook: 400 unless its signature checks; 200 for an event already handled or one Belong
        ignores; 500 when Stripe can't be reached to confirm (Stripe retries, and the event isn't recorded). Only its
        type and its object's id are read: the object is fetched back from Stripe and decided on that answer alone."""
        try:
            event = self.stripe.verify_event(raw, header)
        except StripeError:
            self.webhook_failures += 1
            return 400
        evt, kind, obj_id = event["id"], event["type"], event["data"]["object"]["id"]
        if self.store.event_seen(evt):
            return 200
        try:
            self._handle(kind, obj_id, evt)
        except (StripeError, PayError):
            return 500
        self.store.record_event(evt, self._now())
        self.sweep_later()  # Stripe's 200 doesn't wait on it
        return 200

    def _handle(self, kind: str, obj_id: str, evt: str) -> None:
        if kind not in self.HANDLED:
            return
        if kind.startswith("checkout.session."):
            row = self.store.payment_for_stripe(obj_id) if obj_id.startswith("cs_test_") else None
            if row is not None and row["state"] == "open":
                self._confirm_row(row, False, person=False, event_id=evt)
            return
        if kind.startswith("customer.subscription."):
            row = self.store.payment_for_stripe(obj_id) if obj_id.startswith("sub_") else None
            if row is None or row["state"] != "live":
                return
            sub = self.stripe.get_subscription(obj_id)
            if sub.get("id") != obj_id:
                return
            status = sub.get("status")
            if status in ("canceled", "incomplete_expired"):
                self._end_row(row)
            elif status in ("unpaid", "paused"):
                try:  # so Stripe and Belong agree: an unpaid subscription could otherwise come back and charge on Free
                    self.stripe.cancel_subscription(obj_id)
                except StripeError as e:
                    if e.status != 404:
                        raise
                self._end_row(row)
            return
        if kind == "invoice.payment_failed":
            if not obj_id.startswith("in_"):
                return
            inv = self.stripe.get_invoice(obj_id)
            parent = inv.get("parent") if isinstance(inv.get("parent"), dict) else {}
            details = parent.get("subscription_details") if isinstance(parent.get("subscription_details"),
                                                                       dict) else {}
            sub = details.get("subscription")
            row = self.store.payment_for_stripe(sub) if isinstance(sub, str) and sub.startswith("sub_") else None
            if inv.get("id") == obj_id and row is not None and row["state"] == "live" and row["account_id"]:
                with self.session.lock:
                    self.session.stripe_notice(row["account_id"], PAYMENT_FAILED)
            return
        if kind.startswith("identity.verification_session."):
            row = self.store.payment_for_stripe(obj_id) if obj_id.startswith("vs_") else None
            if row is None:
                return
            if kind.endswith(".redacted"):
                self.store.set_payment(row["ref"], redact_next=None)
                return
            if row["state"] == "open":
                self._identity_state(row, "hook", event_id=evt)

    # -- the sweep: Stripe work owed, off every lock --------------------------------------------------------------------

    def sweep_later(self) -> None:
        """The sweep after a reply, on a thread of its own (inline when the session runs work inline: tests)."""
        def run():
            try:
                self.sweep()
            except Exception:  # tried again on the next sweep
                pass
        if getattr(self.session, "run_inline", False):
            run()
        else:
            threading.Thread(target=run, daemon=True).start()

    def sweep(self) -> None:
        """ID checks past ID_CHECK_DAYS ended, redactions asked for and checked, subscriptions canceled and customers
        deleted for deleted accounts, stale Checkouts expired. Each item at most once a day when Stripe can't be reached
        or hasn't finished. One sweep at a time: one already running makes this one a no-op."""
        if not self._sweeping.acquire(blocking=False):
            return
        try:
            self._sweep()
        finally:
            self._sweeping.release()

    def _end_stale_identities(self, now) -> None:
        """Each ID check still under way ID_CHECK_DAYS after it began: asked of Stripe once more (a verified session of
        an existing account still applies), then, if still under way, failed: its derived facts gone, due for redaction."""
        for row in self.store.stale_identities(now, ID_CHECK_DAYS):
            if row["state"] == "open" and row["stripe_id"] and self._verify_on():
                try:
                    self._identity_state(row, "hook")
                except (StripeError, PayError):
                    pass
            row = self.store.payment(row["ref"])
            if row is not None and row["state"] in ("creating", "open", "verified"):
                self._fail(row, None)

    def _owed_after_checkout(self, cs_id: str, today: str) -> None:
        """A deleted account's Checkout that Stripe would no longer expire (paid there before Belong heard, so its row
        still said open): what it made at Stripe is queued too, its subscription canceled and its customer deleted.
        A failed fetch raises, so the expire is tried again later."""
        cs = self.stripe.get_checkout(cs_id)
        if cs.get("id") != cs_id or cs.get("livemode") is not False or cs.get("status") != "complete":
            return
        sub, customer = cs.get("subscription"), cs.get("customer")
        if isinstance(sub, str) and sub.startswith("sub_"):
            self.store.queue_due(sub, "cancel", today)
        if isinstance(customer, str) and customer.startswith("cus_"):
            self.store.queue_due(customer, "delete_customer", today)

    def _sweep(self) -> None:
        now, today = self._now(), self._today()
        tomorrow = date.fromordinal(today.toordinal() + REDACT_POLL_DAYS).isoformat()
        self._end_stale_identities(now)
        for row in self.store.redactions_due(now):
            vs = row["stripe_id"]
            try:
                if row["redact_due"] == 1:
                    self.stripe.redact_identity(vs, f"{row['ref']}:redact")
                    self.store.set_payment(row["ref"], redact_due=2)
                got = self.stripe.get_identity(vs)
                if (got.get("redaction") or {}).get("status") == "redacted":
                    self.store.set_payment(row["ref"], redact_due=0, stripe_id=None, redact_next=None)
                else:
                    self.store.set_payment(row["ref"], redact_next=tomorrow)
            except StripeError as e:
                if e.status == 404:
                    self.store.set_payment(row["ref"], redact_due=0, stripe_id=None, redact_next=None)
                else:
                    self.store.set_payment(row["ref"], redact_next=tomorrow)
        for stripe_id, action in self.store.stripe_due(now):
            try:
                if action == "redact":
                    self.stripe.redact_identity(stripe_id, f"{stripe_id}:redact")
                    self.store.due_later(stripe_id, "redact_poll", today.isoformat())
                    action = "redact_poll"
                if action == "redact_poll":
                    got = self.stripe.get_identity(stripe_id)
                    if (got.get("redaction") or {}).get("status") == "redacted":
                        self.store.due_done(stripe_id)
                    else:
                        self.store.due_later(stripe_id, action, tomorrow)
                elif action == "cancel":
                    self.stripe.cancel_subscription(stripe_id)
                    self.store.due_done(stripe_id)
                elif action == "delete_customer":
                    self.stripe.delete_customer(stripe_id)
                    self.store.due_done(stripe_id)
                elif action == "expire":
                    try:
                        self.stripe.expire_checkout(stripe_id, f"{stripe_id}:expire")
                    except StripeError as e:
                        if e.status != 400:
                            raise
                        self._owed_after_checkout(stripe_id, today.isoformat())
                    self.store.due_done(stripe_id)
            except StripeError as e:
                if e.status == 404:
                    self.store.due_done(stripe_id)
                else:
                    self.store.due_later(stripe_id, action, tomorrow)
        for row in self.store.stale_checkouts(now):
            try:
                self.stripe.expire_checkout(row["stripe_id"], f"{row['ref']}:expire")
            except StripeError:
                pass
            try:
                cs = self.stripe.get_checkout(row["stripe_id"])
            except StripeError:
                continue
            if self._mine(cs, row) and cs.get("status") == "expired":
                self.store.advance(row["ref"], "open", "expired", now)

    # -- what the phone may know ---------------------------------------------------------------------------------------

    def phone_pay(self, account_id) -> dict | None:
        """phone_state's "pay": {pending: true} while the account's ID check is under way, with needs "gender" while it
        waits for the person's choice, or {input: true} when Stripe last said it waits for them (Get verified takes them
        back to it). Never a ref, an id or an address."""
        row = self.store.open_identity_for(account_id) if account_id else None
        if row is None:
            return None
        if row["state"] == "verified" and row["gender"] is None:
            return {"pending": True, "needs": "gender"}
        if row["state"] == "open" and row["ref"] in self._input:
            return {"input": True}
        return {"pending": True}
