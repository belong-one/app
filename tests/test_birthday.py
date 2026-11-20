"""Birthdays instead of ages (SPEC §2, TRUST.md #137): sign-up asks a birthday, the account keeps it as a private fact,
and only the age band worked out from it as of today's real date is ever used, so the band moves on when a birthday
passes, through the same Warden-checked path as any change of an account fact. The birthday is never on the board, never
sent to an agent or the Matchmaker AI, and only its own person's phone shows it; leaks A28 finds one anywhere else. No
network."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import tempfile
import unittest
from unittest import mock

from belong import accounts, leaks, payments, probe, server, stripe_api, stripe_fake
from belong.accounts import AccountStore
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoError, DemoSession, _Slot
from belong.schema import SHOWN, age_band_on, birthday_problem, calendar_date
from belong.warden import Clock
from tests.helpers import born
from tests.test_agent_llm import ScriptedPost, oa_text

DAY = "2026-11-18T09:00:00"
# Of someone 34 on DAY who turns 35 three days later: their band moves from 30-34 to 35-39.
TURNING = "1991-11-20"


class Post(ScriptedPost):
    def __call__(self, url, payload, headers):
        self.requests.append(json.loads(json.dumps(payload)))
        return oa_text("Thanks, noted.")


def kept(wall=None):
    store = AccountStore(":memory:")
    s = DemoSession(seed=3, agent=None, people=0, matchmaker="rules", store=store, verify=False,
                    account_key=secrets.token_bytes(32), wall=wall or Clock(DAY))
    s.run_inline = True
    s.plan_numbers["pow_bits"] = 8
    return s


def signed_up(s, name, birthday, gender="woman"):
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    p = s.signup_puzzle()
    s.sign_up(slot, "proof_of_work", name, birthday, gender, {"challenge": p["challenge"],
                                                              "counter": probe._solve_puzzle(p)}, front="app")
    return slot


def live(s, slot, name, band):
    lid = s.new_listing(slot)
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": "Lyon", "age_band": band,
             "seeking": "a chess partner", "offering": "a chess partner"}.items()]
    s.submit(slot, {"intent_text": "Looking for a chess partner in Lyon.", "exactness": 0.6, "fields": rows}, lid)
    return lid


def a28(s):
    return [f for f in s._leak_report()["findings"] if f["audit"] == "A28"]


class TheBand(unittest.TestCase):
    def test_the_band_of_a_birthday_on_a_day(self):
        self.assertEqual(age_band_on("1992-03-05", "2026-03-04"), "30-34")  # 33, the day before
        self.assertEqual(age_band_on("1991-03-05", "2026-03-04"), "30-34")  # 34
        self.assertEqual(age_band_on("1991-03-05", "2026-03-05"), "35-39")  # 35 on the day
        self.assertEqual(age_band_on("2008-01-01", "2026-01-01"), "18-24")
        self.assertIsNone(age_band_on("2008-01-02", "2026-01-01"))  # 17
        self.assertEqual(age_band_on("1900-06-01", "2026-06-01"), "50+")  # past 99 still the last band
        # 29 February: a year in the next band only from 1 March in a year without one
        self.assertEqual(age_band_on("2000-02-29", "2025-02-28"), "18-24")
        self.assertEqual(age_band_on("2000-02-29", "2025-03-01"), "25-29")
        self.assertIsNone(age_band_on("1990-02-30", "2026-01-01"))
        self.assertIsNone(age_band_on(30, "2026-01-01"))

    def test_only_a_real_date_of_someone_18_to_99_today_is_a_birthday(self):
        today = "2026-11-18"
        self.assertIsNone(birthday_problem("2008-11-18", today))  # 18 today
        self.assertIsNone(birthday_problem("1927-11-19", today))  # 98
        for bad in ("2008-11-19", "2030-01-01", "1926-11-18", "1990-13-01", "1990-02-29", "19900101", "30", 30, None,
                    "", "1990-1-1"):
            self.assertIsNotNone(birthday_problem(bad, today), bad)
        self.assertEqual(calendar_date("2000-02-29"), (2000, 2, 29))
        self.assertIsNone(calendar_date("1900-02-29"))


class SigningUp(unittest.TestCase):
    def test_sign_up_takes_a_birthday_and_keeps_it_on_the_account_alone(self):
        s = kept()
        try:
            a = signed_up(s, "Odile", "1993-04-07")
            st = s.slots[a]
            self.assertEqual(st.person.age_band, "30-34")
            self.assertEqual(st.birth_date, "1993-04-07")
            self.assertFalse(hasattr(st.person, "birth_date"))  # never on the person the board and the Warden read
            row = s.store.get(s.account_of[a])
            self.assertEqual((row["birth_date"], row["age_band"]), ("1993-04-07", "30-34"))
            self.assertEqual(s.phone_state(a)["birthday"], "1993-04-07")  # their own phone shows it
            for e in s.events:  # the log says what Belong received: the age band, never the birthday
                self.assertNotIn("1993-04-07", json.dumps(e))
        finally:
            s.store.close()

    def test_an_age_is_no_longer_a_birthday(self):
        s = kept()
        try:
            for bad in (34, "34", "2010-01-01", "2999-01-01", "1990-02-30", None):
                slot = s.new_slot_id()
                s.slots[slot] = _Slot(slot)
                p = s.signup_puzzle()
                with self.assertRaises(DemoError, msg=bad):
                    s.sign_up(slot, "proof_of_work", "Odile", bad, "woman",
                              {"challenge": p["challenge"], "counter": probe._solve_puzzle(p)})
                self.assertIsNone(s.slots[slot].person)
        finally:
            s.store.close()

    def test_the_website_sign_up_reads_birthday_and_not_age(self):
        s = probe._real_world(5)
        try:
            who = server.AccountBrowser(s, "", False, "198.51.100.40")
            with s.lock:
                p = s.signup_puzzle()
            proof = {"challenge": p["challenge"], "counter": probe._solve_puzzle(p)}
            body = {"email": "mira@example.org", "password": "tidewater lanterns 7",
                    "password_again": "tidewater lanterns 7", "name": "Mira", "age": 34, "gender": "woman",
                    "proof": proof}
            with mock.patch.object(server.signin, "hash_password", lambda pw, k: "scrypt$test"), \
                    mock.patch.object(server, "LIMITS", server.accounts.Limits()):
                with self.assertRaises(server.Refused):
                    server.auth_signup(s, who, body)  # an age alone is no birthday
                server.auth_signup(s, who, {**{k: v for k, v in body.items() if k != "age"}, "birthday": born(34)})
            self.assertEqual([st.birth_date for st in s.slots.values() if st.person], [born(34)])  # Mira's alone
        finally:
            s.store.close()

    def test_signing_in_again_never_changes_the_birthday(self):
        s = DemoSession(seed=7, agent=None, people=0, matchmaker="rules", verify=True)
        s.run_inline = True
        s.verify("A", "Ines", born(34), "woman")
        with self.assertRaises(DemoError):
            s.verify("A", "Ines", born(40), "woman")
        with self.assertRaises(DemoError):  # even one in the same band
            s.verify("A", "Ines", born(33), "woman")
        s.verify("A", "Ines", born(34), "woman")  # the same birthday signs in
        self.assertEqual(s.slots["A"].birth_date, born(34))

    def test_pages_ask_a_birthday_with_a_date_input(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel, field in (("site/signin.html", 'id="up-birthday" type="date"'),
                           ("belong/web/authorize.html", 'id="birthday" type="date"'),
                           ("belong/web/channel.html", 'id="id-birthday" type="date"'),
                           ("belong/web/demo.html", 'id="birthday-${slot}" type="date"')):
            with open(os.path.join(root, rel), encoding="utf-8") as f:
                page = f.read()
            self.assertIn(field, page, rel)
            self.assertIn(">Birthday</label>", page, rel)
            for old in ('id="up-age"', 'id="age"', 'id="id-age"', 'id="age-${slot}"', "age: F.age", "age: $("):
                self.assertNotIn(old, page, rel)


class TheBandMovesOn(unittest.TestCase):
    def test_a_birthday_moves_the_band_and_the_live_listing_is_rechecked(self):
        wall = Clock(DAY)
        s = kept(wall)
        try:
            a = signed_up(s, "Odile", TURNING)
            self.assertEqual(s.slots[a].person.age_band, "30-34")
            lid = live(s, a, "Odile", "30-34")
            self.assertIn(lid, s.board)
            s.run_matchmaker()
            self.assertEqual(s.board.listing(lid).get("age_band").value, "30-34")
            wall.advance(days=3)  # their 35th birthday has passed
            start = len(s.warden.receipts)
            s.run_matchmaker()
            st = s.slots[a]
            self.assertEqual(st.person.age_band, "35-39")
            self.assertIn(lid, s.board)
            self.assertEqual(s.board.listing(lid).get("age_band").value, "35-39")
            self.assertEqual(s.board.person(lid).age_band, "35-39")
            checks = [(r.check, r.result) for r in s.warden.receipts[start:]]  # through the Warden, receipted
            self.assertIn(("listing_schema", "pass"), checks)
            self.assertIn(("update_rate_limit", "pass"), checks)
            draft_band = next(f["value"] for f in st.listings[0].draft["fields"] if f["key"] == "age_band")
            self.assertEqual(draft_band, "35-39")
            s.persist_accounts()
            self.assertEqual(s.store.get(s.account_of[a])["age_band"], "35-39")
            self.assertEqual(s.phone_state(a)["age_band"], "35-39")
            self.assertEqual(s.refresh_age_bands(), 0)  # once a real day
            self.assertEqual(a28(s), [])
        finally:
            s.store.close()

    def test_a_kept_account_reads_its_band_from_its_birthday_when_seated(self):
        wall = Clock(DAY)
        s = kept(wall)
        try:
            a = signed_up(s, "Odile", TURNING)
            acc = s.account_of[a]
            s.store.new_session(acc, s._real_now())  # someone can sign back in, so the restart keeps it
            wall.advance(days=3)
            s2 = DemoSession(seed=3, agent=None, people=0, matchmaker="rules", store=s.store, verify=False,
                             account_key=s._account_key, wall=wall)
            slot = s2.seat(acc)
            self.assertEqual(s2.slots[slot].person.age_band, "35-39")
            self.assertEqual(s2.slots[slot].birth_date, TURNING)
        finally:
            s.store.close()

    def test_an_account_kept_before_birthdays_keeps_its_band(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "old.db")
        store = AccountStore(path)
        acc = store.create({"first_name": "Odile", "age_band": "40-49", "gender": "woman", "door": "sms",
                            "verified": False, "plan": "free", "settings": {}, "front": "app"}, DAY)
        store.new_session(acc, DAY)  # someone can sign back in, so the restart keeps it
        store.close()
        db = sqlite3.connect(path)  # as version 6 left it: no birth_date column anywhere
        db.executescript("UPDATE meta SET value='6' WHERE key='schema_version';"
                         "ALTER TABLE accounts DROP COLUMN birth_date; ALTER TABLE payments DROP COLUMN birth_date;")
        db.commit()
        db.close()
        store = AccountStore(path)
        try:
            with store._lock:
                cols = {r[1] for r in store._db.execute("PRAGMA table_info(accounts)")}
                pcols = {r[1] for r in store._db.execute("PRAGMA table_info(payments)")}
            self.assertIn("birth_date", cols)
            self.assertIn("birth_date", pcols)
            row = store.get(acc)
            self.assertEqual((row["birth_date"], row["age_band"]), (None, "40-49"))
            s = DemoSession(seed=3, agent=None, people=0, matchmaker="rules", store=store, verify=False,
                            account_key=secrets.token_bytes(32), wall=Clock(DAY))
            slot = s.seat(acc)
            self.assertEqual(s.slots[slot].person.age_band, "40-49")
            self.assertIsNone(s.phone_state(slot)["birthday"])
            self.assertEqual(s.refresh_age_bands(), 0)
        finally:
            store.close()

    def test_a_birthday_the_store_cant_read_is_refused(self):
        store = AccountStore(":memory:")
        try:
            with self.assertRaises(accounts.StoreError):
                store.create({"first_name": "Odile", "age_band": "40-49", "birth_date": "1980-02-30", "gender": "woman",
                              "door": "sms", "verified": False, "plan": "free", "settings": {}, "front": "app"}, DAY)
        finally:
            store.close()


class TheIdCheck(unittest.TestCase):
    def test_the_document_date_of_birth_becomes_the_birthday_and_leaves_the_payment_row(self):
        store = AccountStore(":memory:")
        fake = stripe_fake.FakeStripe()
        s = DemoSession(seed=1, agent=None, people=0, matchmaker="rules", store=store,
                        account_key=secrets.token_bytes(32), wall=Clock(DAY))
        s.run_inline = True
        s.payments = payments.Payments(stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=fake,
                                                         clock=lambda: 1_800_000_000), store, s)
        try:
            slot = s.new_slot_id()
            s.slots[slot] = _Slot(slot)
            code = s.sms_start(slot, "+12025550123", asker="pre:x")["code"]
            s.sign_up(slot, "sms", "Odile", "1992-01-10", "woman", {"number": "+12025550123", "code": code},
                      asker="pre:x")
            acc = s.account_of[slot]
            s.payments.start_verification(acc, "http://localhost:8000", "/")
            cs = list(fake.checkouts)[-1]
            fake.pay(cs)
            s.payments.confirm(store.payment_for_stripe(cs)["ref"], {acc}, "http://localhost:8000", "/")
            vs = list(fake.sessions)[-1]
            fake.verify_identity(vs, sex="female", dob=(1980, 2, 3))
            ref = store.payment_for_stripe(vs)["ref"]
            self.assertEqual(s.payments.confirm(ref, {acc}, "http://localhost:8000", "/"), {"done": "verified"})
            st = s.slots[slot]
            self.assertEqual((st.birth_date, st.person.age_band), ("1980-02-03", "40-49"))
            self.assertEqual(store.get(acc)["birth_date"], "1980-02-03")
            self.assertIsNone(store.payment(ref)["birth_date"])  # gone from the payment once applied
            self.assertEqual(a28(s), [])
            # Signing in again can't override the checked birthday.
        finally:
            store.close()

    def test_the_report_gives_its_date_of_birth(self):
        report = {"document": {"dob": {"year": 1985, "month": 7, "day": 9}, "sex": "male", "number": "X1234567",
                               "issuing_country": "GB", "type": "passport"}}
        from datetime import date
        band, gender, _, birthday = payments.facts_from_report(report, date(2026, 11, 18))
        self.assertEqual((band, gender, birthday), ("40-49", "man", "1985-07-09"))


class NeverSent(unittest.TestCase):
    def test_their_agent_is_told_the_band_and_never_the_birthday(self):
        s = probe._real_world(9)
        post = Post()
        s.llm = OpenAIAgent(api_key="test-not-a-key", model="gpt-test", post=post)
        s.ai_audit = True
        try:
            birthday = born(31)
            with s.lock:
                a = signed_up(s, "Odile", birthday)
                lid = s.new_listing(a)
            s.agent_message(a, "Looking for a chess partner in Lyon.", lid)
            s.info_message(a, "I teach maths.")
            s.main_message(a, "What's waiting for me?")
            self.assertGreaterEqual(len(post.requests), 3)
            sent = json.dumps(post.requests, ensure_ascii=False) + json.dumps(s.agent_sent, ensure_ascii=False)
            self.assertIn("30-34", sent)  # the band, as a known account fact
            y, m, d = birthday.split("-")
            for form in (birthday, f"{m}/{d}/{y}", f"{y}{m}{d}"):
                self.assertNotIn(form, sent)
            self.assertEqual(a28(s), [])
        finally:
            s.store.close()

    def test_never_on_the_board_in_an_introduction_or_in_what_the_matchmaker_reads(self):
        s = kept()
        try:
            a = signed_up(s, "Odile", "1990-05-06")
            b = signed_up(s, "Bea", "1991-07-08")
            live(s, a, "Odile", "35-39")
            live(s, b, "Bea", "35-39")
            s.run_matchmaker()
            s.persist_accounts()
            board = json.dumps([[f.value for f in l.fields] for l in s.board.listings()], default=str)
            people = json.dumps([s.board.person(l.person_id).__dict__ for l in s.board.listings()], default=str)
            out = json.dumps([i.to_dict() for i in s.intros.values()], default=str)
            for day in ("1990-05-06", "1991-07-08"):
                self.assertNotIn(day, board + people + out)
            self.assertNotIn("1990-05-06", json.dumps(s.phone_state(b)))  # nor anyone else's phone
            self.assertNotIn("1991-07-08", json.dumps(s.phone_state(a)))
            self.assertEqual(a28(s), [])
        finally:
            s.store.close()


class TheAudit(unittest.TestCase):
    """leaks A28 finds a birthday wherever it doesn't belong, however a date is written."""

    def pair(self):
        s = probe._real_world(11)
        s.ai_audit = True
        with s.lock:
            a = signed_up(s, "Odile", "1990-05-06")
            b = signed_up(s, "Bea", "1991-07-08")
        s.phone_state(a)
        s.phone_state(b)
        return s, a, b

    def test_a_clean_session_has_no_finding(self):
        s, a, b = self.pair()
        try:
            self.assertEqual(a28(s), [])
        finally:
            s.store.close()

    def test_another_persons_phone_with_a_birthday_is_found(self):
        s, a, b = self.pair()
        try:
            st = s.slots[b]
            s.keep_received(st, {"note": "Odile was born 05/06/1990"}, "planted")
            self.assertTrue(any("another account's birthday" in f["detail"] for f in a28(s)))
        finally:
            s.store.close()

    def test_a_presenter_line_with_a_birthday_in_words_is_found(self):
        s, a, b = self.pair()
        try:
            s._event("in", "Planted", "Born July 8, 1991.", slots=[b])
            self.assertTrue(any(f["detail"].startswith("presenter line") for f in a28(s)))
        finally:
            s.store.close()

    def test_a_code_path_that_hands_the_birthday_to_an_agent_is_found(self):
        """Remove the rule (an agent is told the band only): pass the birthday along to the agent, and A28 finds it."""
        s = probe._real_world(13)
        s.llm = OpenAIAgent(api_key="test-not-a-key", model="gpt-test", post=Post())
        s.ai_audit = True
        real = DemoSession._agent_call

        def leaky(self, st, fn, *args, **kw):
            return real(self, st, lambda *a, **k: fn(*a[:-1], **k), *args, st.birth_date, **kw)
        try:
            with s.lock:
                a = signed_up(s, "Odile", "1990-05-06")
                lid = s.new_listing(a)
            with mock.patch.object(DemoSession, "_agent_call", leaky):
                s.agent_message(a, "Looking for a chess partner in Lyon.", lid)
            self.assertTrue(any(f["detail"].startswith("agent request") for f in a28(s)))
        finally:
            s.store.close()

    def test_forms_of_a_date(self):
        forms = leaks._a28_forms("1990-05-06")
        for text in ("born 1990-05-06.", "19900506", "05/06/1990", "5/6/1990", "06.05.1990", "May 6, 1990",
                     "6 May 1990"):
            self.assertTrue(leaks._a28_found(text.casefold(), forms), text)
        for text in ("a19900506f", "1990-05-061", "2026-05-06", "05/06/19901"):
            self.assertFalse(leaks._a28_found(text.casefold(), forms), text)
        where = {"db": None, "lock": None, "people": {"p1": "1990-05-06"}}
        self.assertEqual(leaks._birthday_problems(where, {"receipt": [{"x": "fine"}]}, []), [])
        self.assertTrue(leaks._birthday_problems(where, {"receipt": [{"x": "06.05.1990"}]}, []))
        self.assertEqual(leaks._birthday_problems(where, {}, [{"person": "p1", "reply": {"birthday": "1990-05-06"}}]),
                         [])  # their own
        self.assertTrue(leaks._birthday_problems(where, {}, [{"person": "p2", "reply": {"b": "1990-05-06"}}]))


if __name__ == "__main__":
    unittest.main()
