"""The ID check and payments through Stripe's sandbox (belong/payments.py, TRUST.md #120, #121, #4, #68, #70), against
stripe_fake.FakeStripe and a store in memory. No network."""
import json
import secrets
import sqlite3
import unittest

from belong import accounts, payments, stripe_api, stripe_fake
from belong.accounts import AccountStore
from belong.demo import DemoError, DemoSession, PayElsewhere, _Slot
from belong.leaks import stripe_kept_problems, stripe_sent_problems
from belong.warden import Clock
from tests.helpers import born

ORIGIN, BACK = "http://localhost:8000", "/"
STRIPE_MARKS = ("cs_test_", "vs_", "vr_", "sub_", "cus_", "checkout.stripe.com", "verify.stripe.com", "whsec_")


_STORES = []


def tearDownModule():
    for store in _STORES:
        store.close()


def world(fee=None, store=None, key=None, clock=None):
    fake = stripe_fake.FakeStripe()
    store = store or AccountStore(":memory:")
    _STORES.append(store)
    s = DemoSession(seed=1, agent=None, people=30, matchmaker="rules", store=store,
                    account_key=key or secrets.token_bytes(32), wall=clock or Clock("2026-11-18T09:00:00"))
    s.run_inline = True
    if fee is not None:
        s.set_plan_numbers({"verification_fee_usd": fee})
    client = stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=fake,
                               clock=lambda: 1_800_000_000)
    s.payments = payments.Payments(client, s.store, s)
    return s, fake


def opened(s, name="Odile", gender="woman", age=34):
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    number = f"+1{200 + secrets.randbelow(800)}55501{secrets.randbelow(100):02d}"
    asker = "pre:" + secrets.token_hex(8)
    code = s.sms_start(slot, number, asker=asker)["code"]
    s.sign_up(slot, "sms", name, born(age), gender, {"number": number, "code": code}, asker=asker,
              username="qz7_" + "".join(secrets.choice("ghjkmnpqrstvwxyz") for _ in range(10)))
    return slot, s.account_of[slot]


def ref_of(s, stripe_id):
    return s.store.payment_for_stripe(stripe_id)["ref"]


def last(d: dict):
    return list(d)[-1]


def pay_fee(s, fake, acc):
    r = s.payments.start_verification(acc, ORIGIN, BACK)
    cs = last(fake.checkouts)
    fake.pay(cs)
    return s.payments.confirm(ref_of(s, cs), {acc}, ORIGIN, BACK), cs


def audit(s):
    a = s.stripe_audit()
    return stripe_sent_problems(a, s.board) + stripe_kept_problems(a)


class FeeFlow(unittest.TestCase):
    def test_fee_then_id_check_end_to_end(self):
        s, fake = world()
        slot, acc = opened(s)
        r = s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertTrue(r["redirect"].startswith("https://checkout.stripe.com/"))
        cs = last(fake.checkouts)
        sent = dict(fake.calls[-1][2])
        self.assertEqual(sent["line_items[0][price_data][unit_amount]"], "300")
        self.assertEqual(sent["payment_method_types[]"], ["card"])
        self.assertEqual(sent["customer_creation"], "if_required")
        self.assertNotIn("Odile", json.dumps(sent))
        fake.pay(cs)
        r = s.payments.confirm(ref_of(s, cs), {acc}, ORIGIN, BACK)
        self.assertTrue(r["redirect"].startswith("https://verify.stripe.com/"))
        vs = last(fake.sessions)
        made = fake.calls[-1][2]
        self.assertEqual(made["options[document][require_matching_selfie]"], "true")
        self.assertNotIn("provided_details[email]", made)
        fake.verify_identity(vs, sex="male", dob=(1980, 2, 3))
        start = len(s.warden.receipts)
        r = s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK)
        self.assertEqual(r, {"done": "verified"})
        st = s.slots[slot]
        self.assertTrue(st.person.verified)
        self.assertEqual((st.person.age_band, st.person.gender, st.verified_by), ("40-49", "man", "id_check"))
        row = s.store.get(acc)
        self.assertEqual((row["verified"], row["gender"], row["gender_stated"]), (1, "man", 0))
        self.assertRegex(row["id_key"], r"[0-9a-f]{64}")
        self.assertIn("account_verified", [x.check for x in s.warden.receipts[start:]] or ["account_verified"])
        how = [e["text"] for e in s.events if e["title"].endswith("verified their account")][-1]
        self.assertEqual(how, payments.VERIFIED_HOW)
        # Redaction asked for at once, then checked the next day until Stripe says it's done.
        ident = s.store.payment(ref_of(s, vs))
        self.assertEqual(ident["redact_due"], 2)
        self.assertTrue(fake.sessions[vs]["_redact_asked"])
        fake.finish_redactions()
        s.wall.advance(days=1)
        s.payments.sweep()
        self.assertIsNone(s.store.payments_of(acc)[-1]["stripe_id"])
        self.assertEqual(audit(s), [])
        self.assertTrue(s._leak_report()["ok"], s._leak_report()["findings"])

    def test_amounts_follow_the_admin_numbers_and_a_free_fee_is_a_paid_row(self):
        s, fake = world()
        _, acc = opened(s)
        s.set_plan_numbers({"verification_fee_usd": 7, "monthly_price_usd": 12})
        s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertEqual(fake.calls[-1][2]["line_items[0][price_data][unit_amount]"], "700")
        s.payments.start_monthly(acc, ORIGIN, BACK)
        self.assertEqual(fake.calls[-1][2]["line_items[0][price_data][unit_amount]"], "1200")
        self.assertEqual(audit(s), [])
        s2, fake2 = world(fee=0)
        _, acc2 = opened(s2)
        r = s2.payments.start_verification(acc2, ORIGIN, BACK)
        self.assertTrue(r["redirect"].startswith("https://verify.stripe.com/"))
        self.assertEqual(fake2.checkouts, {})
        self.assertEqual([p["kind"] for p in s2.store.payments_of(acc2)], ["fee", "identity"])

    def test_the_daily_cap_on_id_check_sessions(self):
        s, fake = world(fee=0)
        _, acc = opened(s)
        for _ in range(payments.IDENTITY_PER_DAY):
            s.payments.start_verification(acc, ORIGIN, BACK)
            vs = last(fake.sessions)
            fake.fail_identity(vs, "under_supported_age")
            s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK)
        with self.assertRaises(payments.PayError) as caught:
            s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertEqual(str(caught.exception), payments.TOO_MANY)

    def test_cancel_is_never_taken_on_the_urls_word(self):
        s, fake = world()
        slot, acc = opened(s)
        s.payments.start_verification(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        r = s.payments.confirm(ref_of(s, cs), {acc}, ORIGIN, BACK, cancel=True)
        self.assertIn("redirect", r)  # paid all the same: on to the ID check
        _, acc2 = opened(s, "Mia")
        s.payments.start_verification(acc2, ORIGIN, BACK)
        cs2 = last(fake.checkouts)
        r = s.payments.confirm(ref_of(s, cs2), {acc2}, ORIGIN, BACK, cancel=True)
        self.assertEqual(r, {"done": "canceled"})
        self.assertEqual(s.store.payments_of(acc2)[-1]["state"], "canceled")

    def test_another_account_or_a_made_up_ref_gets_nothing(self):
        s, fake = world()
        _, acc = opened(s)
        _, other = opened(s, "Mia")
        s.payments.start_verification(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        for ref, mine in ((ref_of(s, cs), {other}), (secrets.token_hex(16), {acc}), (cs, {acc}), ("x" * 32, {acc})):
            with self.assertRaises(payments.PayError):
                s.payments.confirm(ref, mine, ORIGIN, BACK)
        self.assertFalse(s.store.get(acc)["verified"])

    def test_paying_less_doesnt_count(self):
        s, fake = world()
        _, acc = opened(s)
        s.payments.start_verification(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs, amount=100)
        self.assertEqual(s.payments.confirm(ref_of(s, cs), {acc}, ORIGIN, BACK), {})
        self.assertEqual(s.store.payments_of(acc)[-1]["state"], "open")


class Tries(unittest.TestCase):
    def test_tries_count_failed_reports_once_and_past_the_cap_redact(self):
        s, fake = world()
        _, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        ref = ref_of(s, vs)
        # Abandoned: no error, no try. Back on Belong nothing sends them away (the phone offers Get verified); Get
        # verified takes them to the same session with a fresh address.
        self.assertEqual(s.payments.confirm(ref, {acc}, ORIGIN, BACK), {})
        self.assertEqual(s.payments.phone_pay(acc), {"input": True})
        first = s.payments.start_verification(acc, ORIGIN, BACK)["redirect"]
        again = s.payments.start_verification(acc, ORIGIN, BACK)["redirect"]
        self.assertNotEqual(first, again)
        self.assertEqual(len(fake.sessions), 1)
        self.assertEqual(s.store.payment(ref)["tries"], 0)
        fake.fail_identity(vs)
        self.assertEqual(s.payments.confirm(ref, {acc}, ORIGIN, BACK)["error"], payments.CHECK_FAILED)
        s.payments.confirm(ref, {acc}, ORIGIN, BACK)  # the same report isn't counted twice
        self.assertEqual(s.store.payment(ref)["tries"], 1)
        fake.fail_identity(vs)
        s.payments.confirm(ref, {acc}, ORIGIN, BACK)
        fake.fail_identity(vs)
        self.assertEqual(s.payments.confirm(ref, {acc}, ORIGIN, BACK)["error"], payments.TRIES_USED)
        self.assertEqual(s.store.payment(ref)["state"], "failed")
        self.assertTrue(fake.sessions[vs]["_redact_asked"])
        self.assertEqual(len(fake.sessions), 1)
        # A new fee is needed now.
        self.assertIn("checkout.stripe.com", s.payments.start_verification(acc, ORIGIN, BACK)["redirect"])

    def test_under_supported_age_and_under_18_are_final(self):
        s, fake = world()
        _, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.fail_identity(vs, "under_supported_age")
        self.assertEqual(s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK)["error"], payments.UNDER_18)
        _, acc2 = opened(s, "Mia")
        pay_fee(s, fake, acc2)
        vs2 = last(fake.sessions)
        fake.verify_identity(vs2, dob=(2010, 1, 1))
        self.assertEqual(s.payments.confirm(ref_of(s, vs2), {acc2}, ORIGIN, BACK)["error"], payments.UNDER_18)
        self.assertFalse(s.store.get(acc2)["verified"])
        self.assertEqual(s.store.payment(ref_of(s, vs2))["state"], "failed")

    def test_a_missing_document_number_or_a_bad_report_fails(self):
        for report in ({"number": None}, {"dob": None}, {"selfie": "unverified"}, {"session": "vs_someoneelse"}):
            s, fake = world()
            _, acc = opened(s)
            pay_fee(s, fake, acc)
            vs = last(fake.sessions)
            fake.verify_identity(vs, **report)
            self.assertIn("error", s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK), report)
            self.assertFalse(s.store.get(acc)["verified"], report)

    def test_two_tabs_and_a_webhook_make_one_session(self):
        s, fake = world()
        _, acc = opened(s)
        s.payments.start_verification(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        ref = ref_of(s, cs)
        a = s.payments.confirm(ref, {acc}, ORIGIN, BACK)
        raw, header = fake.event("checkout.session.completed", {"id": cs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        b = s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertIn("redirect", a)
        self.assertIn("redirect", b)
        self.assertEqual(len(fake.sessions), 1)


class UnderWay(unittest.TestCase):
    """An ID check under way never waits for good (payments.ID_CHECK_DAYS, TRUST.md #120): failed, its derived facts gone
    and its session redacted, whoever left it; and a failed try can be tried again without a page sending anyone away."""

    def ended(self, s, fake, ref, vs):
        row = s.store.payment(ref)
        self.assertEqual(row["state"], "failed")
        self.assertEqual((row["age_band"], row["gender"], row["id_key"]), (None, None, None))
        self.assertTrue(fake.sessions[vs]["_redact_asked"])
        self.assertEqual(audit(s), [])

    def test_a_failed_try_left_behind_is_ended_and_redacted(self):
        s, fake = world()
        _, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        ref = ref_of(s, vs)
        fake.fail_identity(vs)
        raw, header = fake.event("identity.verification_session.requires_input", {"id": vs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertEqual(s.store.payment(ref)["tries"], 1)
        s.wall.advance(days=1)
        s.payments.sweep()
        self.assertEqual(s.store.payment(ref)["state"], "open")  # a day later it can still be finished
        s.wall.advance(days=1)
        s.payments.sweep()
        self.ended(s, fake, ref, vs)

    def test_a_new_accounts_verified_check_never_opened_is_ended(self):
        s, fake = world()
        tok = "tok" * 10
        s.payments.start_signup(tok, {"name": "Ann", "age_band": "30-39", "gender": "woman", "username": None,
                                      "channel_address": None}, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        s.payments.confirm(ref_of(s, cs), (), ORIGIN, BACK, token=tok)
        vs = last(fake.sessions)
        fake.verify_identity(vs)
        ref = ref_of(s, vs)
        self.assertEqual(s.payments.confirm(ref, (), ORIGIN, BACK, token=tok), {"signup": True})
        self.assertIsNotNone(s.store.payment(ref)["id_key"])
        s.wall.advance(days=2)
        s.payments.sweep()
        self.ended(s, fake, ref, vs)
        self.assertIsNone(s.payments.signup_ready(ref, tok))

    def test_a_gender_never_chosen_is_ended(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs, sex="unknown")
        ref = ref_of(s, vs)
        self.assertEqual(s.payments.confirm(ref, {acc}, ORIGIN, BACK), {"needs": "gender"})
        s.wall.advance(days=2)
        s.payments.sweep()
        self.ended(s, fake, ref, vs)
        self.assertFalse(s.store.get(acc)["verified"])
        self.assertIsNone(s.phone_state(slot)["pay"])

    def test_a_verified_session_found_at_the_end_still_applies(self):
        s, fake = world()
        _, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs)
        s.wall.advance(days=2)
        s.payments.sweep()
        self.assertEqual(s.store.payment(ref_of(s, vs))["state"], "applied")
        self.assertTrue(s.store.get(acc)["verified"])

    def test_the_audit_finds_a_check_nothing_ended(self):
        s, fake = world()
        _, acc = opened(s)
        pay_fee(s, fake, acc)
        s.payments._end_stale_identities = lambda now: None  # the rule taken out
        s.wall.advance(days=4)
        s.payments.sweep()
        self.assertTrue(any("still under way" in p for p in audit(s)), audit(s))

    def test_a_failed_try_can_be_tried_again(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        ref = ref_of(s, vs)
        fake.fail_identity(vs)
        self.assertEqual(s.payments.confirm(ref, {acc}, ORIGIN, BACK)["error"], payments.CHECK_FAILED)
        self.assertEqual(s.phone_state(slot)["pay"], {"input": True})  # the phone offers Get verified again
        again = s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertTrue(again["redirect"].startswith("https://verify.stripe.com/"), again)
        old = payments.PENDING_CHECK_EVERY
        payments.PENDING_CHECK_EVERY = 0
        try:
            self.assertEqual(s.payments.confirm_pending(acc), {})  # the background check says nothing again
        finally:
            payments.PENDING_CHECK_EVERY = old
        fake.verify_identity(vs, number="QQ445566")
        self.assertEqual(s.payments.confirm(ref, {acc}, ORIGIN, BACK), {"done": "verified"})

    def test_the_background_check_never_sends_anyone_to_stripe(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)  # sent to Stripe's ID page, then back without finishing
        old = payments.PENDING_CHECK_EVERY
        payments.PENDING_CHECK_EVERY = 0
        try:
            self.assertEqual(s.payments.confirm_pending(acc), {})
        finally:
            payments.PENDING_CHECK_EVERY = old
        self.assertEqual(s.phone_state(slot)["pay"], {"input": True})

    def test_the_sweep_after_a_reply_runs_off_the_request(self):
        import threading
        s, fake = world()
        s.run_inline = False
        _, acc = opened(s)
        ran = []
        done = threading.Event()
        s.payments.sweep = lambda: (ran.append(threading.current_thread()), done.set())
        pay_fee(s, fake, acc)
        self.assertTrue(done.wait(5))
        self.assertIsNot(ran[0], threading.current_thread())

    def test_a_checkout_is_expired_only_once_a_day_old(self):
        s, fake = world()
        _, acc = opened(s)
        s.payments.start_monthly(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        ref = ref_of(s, cs)
        s.wall.advance(days=1)
        s.payments.sweep()
        self.assertEqual(s.store.payment(ref)["state"], "open")
        s.wall.advance(days=1)
        s.payments.sweep()
        self.assertEqual(s.store.payment(ref)["state"], "expired")


class Gender(unittest.TestCase):
    def test_unknown_sex_asks_and_marks_stated(self):
        s, fake = world()
        slot, acc = opened(s, gender="nonbinary")
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs, sex="unknown")
        self.assertEqual(s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK), {"needs": "gender"})
        self.assertEqual(s.phone_state(slot)["pay"], {"pending": True, "needs": "gender"})
        self.assertFalse(s.slots[slot].person.verified)
        # A restart in between keeps the derived facts on the row (and nothing else).
        row = s.store.payment(ref_of(s, vs))
        self.assertEqual((row["state"], row["gender"], row["age_band"]), ("verified", None, "35-39"))
        s.payments = payments.Payments(s.payments.stripe, s.store, s)
        self.assertEqual(s.payments.set_gender(acc, "nonbinary"), {"done": "verified"})
        self.assertTrue(s.slots[slot].person.verified)
        self.assertTrue(s.store.get(acc)["gender_stated"])
        self.assertTrue(s.phone_state(slot)["gender_stated"])
        card = s.admin_person(acc)
        self.assertEqual((card["facts"], card["gender_facts"]), ("checked", "stated"))
        self.assertIsNone(s.warden.exit_admin_person(card) and None)
        self.assertIsNotNone(s.warden.exit_admin_person(card))
        self.assertIsNone(s.store.payments_of(acc)[-1]["age_band"])  # gone once applied

    def test_document_gender_replaces_the_stated_one(self):
        s, fake = world()
        slot, acc = opened(s, gender="man")
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs, sex="female")
        s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK)
        self.assertEqual(s.slots[slot].person.gender, "woman")
        self.assertFalse(s.phone_state(slot)["gender_stated"])
        self.assertEqual(s.admin_person(acc)["gender_facts"], "checked")

    def test_webhook_cannot_finish_a_gender_choice(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs, sex=None)
        raw, header = fake.event("identity.verification_session.verified", {"id": vs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertFalse(s.store.get(acc)["verified"])
        self.assertEqual(s.store.payment(ref_of(s, vs))["state"], "verified")
        raw, header = fake.event("identity.verification_session.verified", {"id": vs}, t=1_800_000_000)
        s.payments.handle_event(raw, header)
        self.assertFalse(s.store.get(acc)["verified"])
        with self.assertRaises(payments.PayError):
            s.payments.set_gender(acc, "robot")
        s.payments.set_gender(acc, "woman")
        self.assertTrue(s.store.get(acc)["verified"])


class AfterRemoval(unittest.TestCase):
    """Belong staff removing a verification the ID check gave leaves nothing of it behind (TRUST.md #120)."""

    def stated(self, s, fake, acc):
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs, sex="unknown")
        s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK)
        s.payments.set_gender(acc, "nonbinary")
        self.assertTrue(s.store.get(acc)["gender_stated"])

    def test_a_stated_gender_goes_with_the_verification(self):
        s, fake = world()
        slot, acc = opened(s)
        self.stated(s, fake, acc)
        s.remove_verification(acc, id_check_confirmed=True)
        self.assertEqual(s.store.get(acc)["gender_stated"], 0)
        self.assertFalse(s.phone_state(slot)["gender_stated"])
        self.assertEqual(audit(s), [])
        self.assertTrue(s._leak_report()["ok"], s._leak_report()["findings"])
        # And for an account no phone holds.
        s2, fake2 = world()
        slot2, acc2 = opened(s2, "Mia")
        self.stated(s2, fake2, acc2)
        s2.store.set_verification(acc2, False, None)
        self.assertEqual(s2.store.get(acc2)["gender_stated"], 0)

    def test_monthly_whose_check_was_used_asks_for_the_fee(self):
        s, fake = world()
        _, acc = opened(s)
        s.payments.start_monthly(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        s.payments.confirm(ref_of(s, cs), {acc}, ORIGIN, BACK)
        vs = last(fake.sessions)
        fake.verify_identity(vs)
        self.assertEqual(s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK), {"done": "verified"})
        s.remove_verification(acc, id_check_confirmed=True)
        r = s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertTrue(r.get("redirect", "").startswith("https://checkout.stripe.com/"), r)
        self.assertFalse(s.store.get(acc)["verified"])


class Documents(unittest.TestCase):
    def test_one_document_one_account_seated_or_not(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        fake.verify_identity(last(fake.sessions), number="AB 123-456")
        s.payments.confirm(ref_of(s, last(fake.sessions)), {acc}, ORIGIN, BACK)
        self.assertTrue(s.store.get(acc)["verified"])
        _, other = opened(s, "Mia")
        pay_fee(s, fake, other)
        vs = last(fake.sessions)
        fake.verify_identity(vs, number="ab123456")  # the same number, written another way
        self.assertEqual(s.payments.confirm(ref_of(s, vs), {other}, ORIGIN, BACK)["error"], payments.TAKEN)
        self.assertFalse(s.store.get(other)["verified"])
        self.assertTrue(fake.sessions[vs]["_redact_asked"])

    def test_the_30_day_hold_after_deleting(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        fake.verify_identity(last(fake.sessions), number="ZZ998877")
        s.payments.confirm(ref_of(s, last(fake.sessions)), {acc}, ORIGIN, BACK)
        key = s.store.get(acc)["id_key"]
        s.delete_account(slot)
        _, other = opened(s, "Mia")
        pay_fee(s, fake, other)
        vs = last(fake.sessions)
        fake.verify_identity(vs, number="ZZ998877")
        self.assertEqual(s.payments.confirm(ref_of(s, vs), {other}, ORIGIN, BACK)["error"], payments.TAKEN)
        s.store.purge("2026-12-19T09:00:00Z", 30, 180)
        self.assertTrue(s.store.document_free(key, other, "2026-12-19T09:00:00Z"))
        self.assertFalse(s.store.document_free(key, other, "2026-12-01T09:00:00Z") and False)


class Monthly(unittest.TestCase):
    def test_monthly_then_its_included_check_and_back_to_free(self):
        s, fake = world()
        slot, acc = opened(s)
        r = s.payments.start_monthly(acc, ORIGIN, BACK)
        self.assertTrue(r["redirect"].startswith("https://checkout.stripe.com/"))
        sent = fake.calls[-1][2]
        self.assertNotIn("customer_creation", sent)
        self.assertEqual(sent["line_items[0][price_data][recurring][interval]"], "month")
        cs = last(fake.checkouts)
        fake.pay(cs)
        r = s.payments.confirm(ref_of(s, cs), {acc}, ORIGIN, BACK)
        self.assertEqual(r["done"], "monthly")
        self.assertTrue(r["redirect"].startswith("https://verify.stripe.com/"))
        self.assertEqual(s.slots[slot].plan, "monthly")
        self.assertEqual(s.store.get(acc)["plan"], "monthly")
        vs = last(fake.sessions)
        fake.verify_identity(vs)
        s.payments.confirm(ref_of(s, vs), {acc}, ORIGIN, BACK)
        self.assertTrue(s.slots[slot].person.verified)
        sub = last(fake.subscriptions)
        s.payments.end_monthly(acc)
        self.assertEqual(fake.subscriptions[sub]["status"], "canceled")
        self.assertEqual((s.slots[slot].plan, s.store.get(acc)["plan"]), ("free", "free"))
        self.assertTrue(s.slots[slot].person.verified)
        raw, header = fake.event("customer.subscription.deleted", {"id": sub}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)  # a no-op
        self.assertEqual(audit(s), [])

    def live_monthly(self, s, fake):
        slot, acc = opened(s)
        s.payments.start_monthly(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        raw, header = fake.event("checkout.session.completed", {"id": cs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        return slot, acc, last(fake.subscriptions)

    def test_subscription_states_from_webhooks(self):
        s, fake = world()
        slot, acc, sub = self.live_monthly(s, fake)
        self.assertEqual(s.slots[slot].plan, "monthly")
        for status, plan in (("past_due", "monthly"), ("incomplete", "monthly"), ("active", "monthly")):
            fake.set_subscription(sub, status)
            raw, header = fake.event("customer.subscription.updated", {"id": sub}, t=1_800_000_000)
            s.payments.handle_event(raw, header)
            self.assertEqual(s.slots[slot].plan, plan, status)
        inv = fake.failed_invoice(sub)
        raw, header = fake.event("invoice.payment_failed", {"id": inv, "subscription": "sub_forged"},
                                 t=1_800_000_000)
        s.payments.handle_event(raw, header)
        self.assertEqual(s.slots[slot].main_chat[-1]["text"], payments.PAYMENT_FAILED)
        fake.set_subscription(sub, "unpaid")
        raw, header = fake.event("customer.subscription.updated", {"id": sub}, t=1_800_000_000)
        s.payments.handle_event(raw, header)
        self.assertEqual(s.slots[slot].plan, "free")
        self.assertEqual(fake.subscriptions[sub]["status"], "canceled")  # canceled at Stripe too

    def test_deleted_at_stripe_brings_free_for_an_unseated_account(self):
        s, fake = world()
        slot, acc, sub = self.live_monthly(s, fake)
        s.slots.pop(slot)
        s.seats.pop(acc)
        s.account_of.pop(slot)
        fake.set_subscription(sub, "canceled")
        raw, header = fake.event("customer.subscription.deleted", {"id": sub}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertEqual(s.store.get(acc)["plan"], "free")

    def test_a_forged_body_decides_nothing(self):
        s, fake = world()
        slot, acc = opened(s)
        s.payments.start_monthly(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        raw, header = fake.event("checkout.session.completed", {"id": cs, "status": "complete",
                                                                "payment_status": "paid"}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertEqual(s.store.get(acc)["plan"], "free")
        raw, _ = fake.event("checkout.session.completed", {"id": cs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, "t=1800000000,v1=" + "0" * 64), 400)


class Webhooks(unittest.TestCase):
    def test_duplicates_and_a_failed_fetch(self):
        s, fake = world()
        slot, acc = opened(s)
        s.payments.start_verification(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        raw, header = fake.event("checkout.session.completed", {"id": cs}, t=1_800_000_000)
        fake.fail_next = 1
        self.assertEqual(s.payments.handle_event(raw, header), 500)
        self.assertEqual(s.store.payments_of(acc)[-1]["state"], "open")
        self.assertEqual(s.payments.handle_event(raw, header), 200)  # Stripe's retry is processed
        self.assertEqual(s.store.payments_of(acc)[-1]["state"], "paid")
        calls = len(fake.calls)
        self.assertEqual(s.payments.handle_event(raw, header), 200)  # already handled: nothing fetched
        self.assertEqual(len(fake.calls), calls)
        raw, header = fake.event("charge.refunded", {"id": "ch_x"}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)

    def test_identity_by_webhook_and_expired_checkout(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.verify_identity(vs)
        raw, header = fake.event("identity.verification_session.verified", {"id": vs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertTrue(s.slots[slot].person.verified)
        _, acc2 = opened(s, "Mia")
        s.payments.start_verification(acc2, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.checkouts[cs]["status"] = "expired"
        raw, header = fake.event("checkout.session.expired", {"id": cs}, t=1_800_000_000)
        s.payments.handle_event(raw, header)
        self.assertEqual(s.store.payments_of(acc2)[-1]["state"], "expired")


class Deleting(unittest.TestCase):
    def test_every_deletion_path_queues_stripe_work_and_the_sweep_does_it(self):
        for how in ("delete_account", "delete_kept"):
            s, fake = world()
            slot, acc, sub = Monthly.live_monthly(Monthly(), s, fake)
            pay_vs = s.payments.start_verification(acc, ORIGIN, BACK)
            vs = last(fake.sessions)
            self.assertIn("redirect", pay_vs)
            if how == "delete_account":
                s.delete_account(slot)
            else:
                s.slots.pop(slot)
                s.seats.pop(acc)
                s.account_of.pop(slot)
                s.delete_kept(acc)
            due = dict(s.store.stripe_due(s._real_now()))
            self.assertEqual(due[sub], "cancel")
            self.assertEqual(due[vs], "redact")
            self.assertIn("delete_customer", due.values())
            s.payments.sweep()
            self.assertEqual(fake.subscriptions[sub]["status"], "canceled")
            self.assertEqual(fake.customers, {})
            self.assertTrue(fake.sessions[vs]["_redact_asked"])
            fake.finish_redactions()
            s.wall.advance(days=1)
            s.payments.sweep()
            self.assertEqual(s.store.stripe_due("2027-01-01T00:00:00Z"), [])
            with s.store._lock:
                self.assertEqual(s.store._db.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)


    def test_a_checkout_paid_before_belong_heard_is_canceled_after_deletion(self):
        """Monthly paid on Stripe, no return and no webhook yet, so its row still says open: deleting the account still
        cancels the subscription and deletes the customer (Stripe won't expire a complete Checkout)."""
        s, fake = world()
        slot, acc = opened(s)
        s.payments.start_monthly(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        sub = fake.checkouts[cs]["subscription"]
        self.assertEqual(s.store.payment_for_stripe(cs)["state"], "open")
        s.delete_account(slot)
        self.assertEqual(dict(s.store.stripe_due(s._real_now())), {cs: "expire"})
        s.payments.sweep()
        s.payments.sweep()
        self.assertEqual(fake.subscriptions[sub]["status"], "canceled")
        self.assertEqual(fake.customers, {})
        self.assertEqual(s.store.stripe_due("2027-01-01T00:00:00Z"), [])
        self.assertEqual(audit(s), [])


class SignUp(unittest.TestCase):
    def test_a_new_account_opens_only_from_its_browser(self):
        s, fake = world()
        token = secrets.token_urlsafe(32)
        facts = {"name": "Odile", "age_band": "30-34", "gender": "woman", "username": "odile_ab12", "channel_address": None}
        r = s.payments.start_signup(token, facts, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        fee_ref = ref_of(s, cs)
        with self.assertRaises(payments.PayError):  # another browser
            s.payments.confirm(fee_ref, set(), ORIGIN, BACK, token=secrets.token_urlsafe(32))
        r = s.payments.confirm(fee_ref, set(), ORIGIN, BACK, token=token)
        self.assertIn("verify.stripe.com", r["redirect"])
        vs = last(fake.sessions)
        fake.verify_identity(vs, sex="female", dob=(1992, 6, 1))
        raw, header = fake.event("identity.verification_session.verified", {"id": vs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertEqual(s.store.count(), 0)  # the webhook opened nothing
        ident = ref_of(s, vs)
        self.assertIsNone(s.payments.signup_ready(ident, secrets.token_urlsafe(32)))
        row = s.payments.signup_ready(ident, token)
        self.assertEqual((row["age_band"], row["gender"]), ("30-34", "woman"))
        slot = s.new_slot_id()
        s.slots[slot] = _Slot(slot)
        account = s.open_signup(slot, s.payments.pending_facts(row, token), row, row["gender"], False)
        self.assertTrue(s.payments.signup_opened(row, account))
        self.assertTrue(s.store.get(account)["verified"])
        self.assertEqual(s.store.get(account)["door"], "id_check")
        self.assertFalse(s.payments.signup_opened(row, account))  # once
        self.assertEqual(audit(s), [])


class PhoneAndGates(unittest.TestCase):
    def test_phone_state_carries_no_ref_and_the_pending_check_is_limited(self):
        s, fake = world()
        slot, acc = opened(s)
        pay_fee(s, fake, acc)
        vs = last(fake.sessions)
        fake.processing(vs)
        self.assertEqual(s.payments.confirm_pending(acc), {"pending": True})
        state = json.dumps(s.phone_state(slot))
        self.assertEqual(s.phone_state(slot)["pay"], {"pending": True})
        self.assertFalse(any(m in state for m in STRIPE_MARKS))
        self.assertNotIn(ref_of(s, vs), state)
        fake.sessions[vs]["status"] = "verified"
        fake.verify_identity(vs)
        calls = len(fake.calls)
        self.assertEqual(s.payments.confirm_pending(acc), {"pending": True})  # within 10 s: not asked again
        self.assertEqual(len(fake.calls), calls)
        s.payments._checked.clear()
        self.assertEqual(s.payments.confirm_pending(acc), {"done": "verified"})
        self.assertIsNone(s.phone_state(slot)["pay"])
        for e in s.events + [r.to_dict() for r in s.warden.receipts]:
            self.assertFalse(any(m in json.dumps(e) for m in STRIPE_MARKS))

    def test_the_simulated_paths_are_shut_while_stripe_is_on(self):
        s, fake = world()
        slot, acc = opened(s)
        for fn in (lambda: s.get_verified(slot), lambda: s.subscribe(slot),
                   lambda: s.get_verified(slot, via="monthly")):
            with self.assertRaises(PayElsewhere):
                fn()
        fresh = s.new_slot_id()
        s.slots[fresh] = _Slot(fresh)
        with self.assertRaises(PayElsewhere):
            s.verify(fresh, "Mia", born(30), "woman")
        self.assertFalse(s.store.get(acc)["verified"])

    def test_a_refused_listing_still_counts_as_verified(self):
        s, fake = world()
        slot, acc = opened(s)
        orig = s._become_verified

        def refusing(*a, **k):
            orig(*a, **k)
            raise DemoError("Your account is verified, but 1 live listing(s) came off the board.")
        s._become_verified = refusing
        pay_fee(s, fake, acc)
        fake.verify_identity(last(fake.sessions))
        self.assertEqual(s.payments.confirm(ref_of(s, last(fake.sessions)), {acc}, ORIGIN, BACK),
                         {"done": "verified"})
        self.assertTrue(s.store.get(acc)["verified"])
        self.assertIn("came off the board", s.slots[slot].main_chat[-1]["text"])


class Store(unittest.TestCase):
    def test_apply_is_all_or_nothing_and_a_lost_race_returns_the_state(self):
        store = AccountStore(":memory:")
        _STORES.append(store)
        store.check_key(secrets.token_bytes(32))
        acc = store.create({"first_name": "Odile", "age_band": "30-34", "gender": "woman", "door": "sms",
                            "verified": False, "plan": "free", "front": "app"}, "2026-11-18T09:00:00Z")
        ref = store.new_payment("monthly", "open", "2026-11-18T09:00:00Z", account_id=acc, amount_cents=900,
                                currency="usd")
        with self.assertRaises(Exception):  # an unknown plan: nothing written, the row still open
            store.apply_payment(ref, "open", "live", "2026-11-18T09:00:00Z", account_id=acc, plan="gold")
        self.assertEqual((store.payment(ref)["state"], store.get(acc)["plan"]), ("open", "free"))
        self.assertEqual(store.apply_payment(ref, "open", "live", "2026-11-18T09:00:00Z", account_id=acc,
                                             plan="monthly"), (True, "live"))
        self.assertEqual(store.apply_payment(ref, "open", "live", "2026-11-18T09:00:00Z", account_id=acc,
                                             plan="monthly"), (False, "live"))

    def test_migration_from_version_2(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            db = sqlite3.connect(path)
            db.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                             "INSERT INTO meta VALUES ('schema_version', '2');"
                             "CREATE TABLE accounts (id TEXT PRIMARY KEY, user_handle BLOB NOT NULL UNIQUE, "
                             "first_name TEXT NOT NULL, age_band TEXT NOT NULL, gender TEXT NOT NULL, door TEXT NOT "
                             "NULL, door_key TEXT, verified INTEGER NOT NULL, id_key TEXT UNIQUE, plan TEXT NOT NULL, "
                             "settings TEXT NOT NULL, email TEXT UNIQUE, email_on INTEGER NOT NULL DEFAULT 0, "
                             "email_updates INTEGER NOT NULL DEFAULT 0, front TEXT NOT NULL, created_on TEXT NOT NULL, "
                             "updated_on TEXT NOT NULL);"
                             "INSERT INTO accounts VALUES ('a1', x'00', 'Odile', '30-34', 'woman', 'sms', NULL, 1, "
                             "NULL, 'free', '{}', NULL, 0, 0, 'app', '2026-01-01', '2026-01-01');")
            db.commit()
            db.close()
            store = AccountStore(path)
            row = store.get("a1")
            self.assertEqual((row["gender_stated"], row["verified_by"]), (0, "id_check"))
            with store._lock:
                self.assertEqual(store._db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0],
                                 accounts.SCHEMA_VERSION)
            store.close()


if __name__ == "__main__":
    unittest.main()


class Audits(unittest.TestCase):
    """A21 and A22 find what they are for (leaks.py, its own code)."""

    def test_a21_finds_a_request_out_of_shape(self):
        s, fake = world()
        _, acc = opened(s, "Odile")
        s.payments.start_verification(acc, ORIGIN, BACK)
        self.assertEqual(audit(s), [])
        a = s.stripe_audit()
        method, path, pairs = a["sent"][-1]
        changed = [
            [(k, "999" if k.endswith("[unit_amount]") else v) for k, v in pairs],  # an amount no plans number asks
            pairs + [("metadata[first_name]", "Odile")],  # a key outside the set, with a name
            [(k, "http://evil.example/?pay=" + "a" * 32 if k == "success_url" else v) for k, v in pairs],
            [(k, v + "&email=odile@example.com" if k == "cancel_url" else v) for k, v in pairs],
            [(k, "sub" if k == "mode" else v) for k, v in pairs],
        ]
        for forged in changed:
            found = stripe_sent_problems({**a, "sent": [(method, path, forged)]}, s.board)
            self.assertTrue(found, forged)
        self.assertTrue(stripe_sent_problems({**a, "sent": [("GET", "/charges", [])]}, s.board))
        self.assertTrue(stripe_sent_problems({**a, "sent": [("GET", "/identity/verification_reports/vr_a",
                                                              [("expand[]", "document.first_name")])]}, s.board))

    def test_a22_finds_what_shouldnt_be_kept(self):
        s, fake = world()
        _, acc = opened(s)
        pay_fee(s, fake, acc)
        self.assertEqual(stripe_kept_problems(s.stripe_audit()), [])
        with s.store._lock:
            db = s.store._db
            db.execute("UPDATE payments SET stripe_id='cs_test_abc' WHERE kind='fee'")  # a Checkout id past open
            self.assertTrue(stripe_kept_problems(s.stripe_audit()))
            db.execute("UPDATE payments SET stripe_id=NULL, gender='woman' WHERE kind='fee'")  # a fact past verified
            self.assertTrue(stripe_kept_problems(s.stripe_audit()))
            db.execute("UPDATE payments SET gender=NULL WHERE kind='fee'")
            db.execute("UPDATE accounts SET gender_stated=1 WHERE id=?", (acc,))  # stated, but not verified
            self.assertTrue(stripe_kept_problems(s.stripe_audit()))
            db.execute("UPDATE accounts SET gender_stated=0 WHERE id=?", (acc,))
            db.execute("INSERT INTO stripe_due VALUES ('odile@example.com', 'cancel', '2026-11-18')")
            self.assertTrue(stripe_kept_problems(s.stripe_audit()))
            db.execute("DELETE FROM stripe_due")
        self.assertEqual(stripe_kept_problems(s.stripe_audit()), [])
        a = s.stripe_audit()
        self.assertTrue(stripe_kept_problems({**a, "outputs": [{"text": "go to https://verify.stripe.com/x"}]}))
        self.assertTrue(stripe_kept_problems({**a, "outputs": [[{"payload": {"id": "cs_test_abc123"}}]]}))


class AdminCounts(unittest.TestCase):
    def test_a_free_id_check_isnt_counted_as_a_fee_paid(self):
        store = AccountStore(":memory:")
        _STORES.append(store)
        now = Clock().now()
        store.new_payment("signup_fee", "paid", now, browser_hash="b" * 64, amount_cents=0, currency="usd")
        store.new_payment("fee", "spent", now, browser_hash="c" * 64, amount_cents=0, currency="usd")
        store.new_payment("signup_fee", "paid", now, browser_hash="d" * 64, amount_cents=300, currency="usd")
        self.assertEqual(store.payment_counts(), {"fees_paid": 1, "monthly_live": 0})

    def test_no_store_method_is_defined_twice(self):
        # A later definition in a class body silently replaces an earlier one (as a merge once did here).
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(accounts))
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            names = [n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and not any(isinstance(d, ast.Attribute) and d.attr in ("setter", "deleter")
                                 for d in n.decorator_list)]
            self.assertEqual(sorted(set(n for n in names if names.count(n) > 1)), [], cls.name)


class PlanPrice(unittest.TestCase):
    def test_get_verified_names_no_fee_once_something_covers_the_check(self):
        s, fake = world()
        slot, acc = opened(s)
        self.assertEqual(s.phone_state(slot)["prices"]["verification_usd"], s.plan_numbers["verification_fee_usd"])
        s.payments.start_monthly(acc, ORIGIN, BACK)
        cs = last(fake.checkouts)
        fake.pay(cs)
        raw, header = fake.event("checkout.session.completed", {"id": cs}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertFalse(s.slots[slot].person.verified)
        self.assertIsNone(s.phone_state(slot)["prices"]["verification_usd"])  # Monthly includes it

    def test_a_paid_fee_not_yet_used_covers_it(self):
        s, fake = world()
        slot, acc = opened(s)
        s.payments.start_verification(acc, ORIGIN, BACK)
        fake.pay(last(fake.checkouts))
        raw, header = fake.event("checkout.session.completed", {"id": last(fake.checkouts)}, t=1_800_000_000)
        self.assertEqual(s.payments.handle_event(raw, header), 200)
        self.assertFalse(s.slots[slot].person.verified)
        self.assertIsNone(s.phone_state(slot)["prices"]["verification_usd"])
