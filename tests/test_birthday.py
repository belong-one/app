"""Birthdays instead of ages (SPEC §2, TRUST.md #137): sign-up asks a birthday, the account keeps it as a private fact,
and only the age band worked out from it as of today's real date is ever used: the band of their age on 1 January, so
it moves on with the years, for everyone on that one day (never on a birthday, which would tell a match the month and
day), through the same Warden-checked path as any change of an account fact. The birthday is never on the board, never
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
# Of someone 34 on DAY who turns 35 two days later: their band stays 30-34 through that birthday and moves to 35-39 on
# the next 1 January, 44 days after DAY.
TURNING = "1991-11-20"
TO_NEW_YEAR = 44


class Post(ScriptedPost):
    def __call__(self, url, payload, headers):
        self.requests.append(json.loads(json.dumps(payload)))
        return oa_text("Thanks, noted.")


def kept(wall=None):
    store = AccountStore(":memory:")
    # A session of real accounts: its board runs on real time (the wall clock), the year its ages are worked out for.
    s = DemoSession(seed=3, agent=None, people=0, store=store, verify=False, real=True,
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
        # The band of their age on 1 January of today's year: a birthday during the year moves nothing.
        self.assertEqual(age_band_on("1991-03-05", "2026-03-04"), "30-34")  # 34
        self.assertEqual(age_band_on("1991-03-05", "2026-03-05"), "30-34")  # 35 today, 34 on 1 January
        self.assertEqual(age_band_on("1991-03-05", "2026-12-31"), "30-34")
        self.assertEqual(age_band_on("1991-03-05", "2027-01-01"), "35-39")  # 35 on 1 January
        # Born on 1 January: the band of their age on 31 December last year, like everyone born that year, so a band
        # never sets 1 January apart (TRUST.md #171).
        self.assertEqual(age_band_on("1991-01-01", "2026-01-01"), "30-34")
        self.assertEqual(age_band_on("2008-01-01", "2026-01-01"), "18-24")
        self.assertIsNone(age_band_on("2008-01-02", "2026-01-01"))  # 17
        self.assertEqual(age_band_on("2008-06-01", "2026-06-01"), "18-24")  # 18 today, 17 on 1 January: the first band
        self.assertIsNone(age_band_on("2008-06-02", "2026-06-01"))  # 17 today
        self.assertEqual(age_band_on("1900-06-01", "2026-06-01"), "50+")  # past 99 still the last band
        self.assertEqual(age_band_on("2000-02-29", "2025-02-28"), "18-24")  # 24 on 1 January 2025
        self.assertEqual(age_band_on("2000-02-29", "2026-01-01"), "25-29")
        self.assertIsNone(age_band_on("1990-02-30", "2026-01-01"))
        self.assertIsNone(age_band_on(30, "2026-01-01"))

    def test_every_birthday_in_a_year_moves_its_band_on_the_same_day(self):
        """The day a band changes says nothing about a birthday's month and day: for every birthday of a year, the
        days its band changes over the next two years are exactly the 1 Januaries."""
        from datetime import date, timedelta
        start = date(2026, 1, 1)
        days = [(start + timedelta(days=i)).isoformat() for i in range(731)]
        for n in range(365):
            birthday = (date(1991, 1, 1) + timedelta(days=n)).isoformat()
            moved = {d for prev, d in zip(days, days[1:]) if age_band_on(birthday, prev) != age_band_on(birthday, d)}
            self.assertLessEqual(moved, {"2027-01-01"}, birthday)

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
        s = DemoSession(seed=7, agent=None, people=0, verify=True)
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
    def test_the_new_year_moves_the_band_and_the_live_listing_is_rechecked(self):
        wall = Clock(DAY)
        s = kept(wall)
        try:
            a = signed_up(s, "Odile", TURNING)
            self.assertEqual(s.slots[a].person.age_band, "30-34")
            lid = live(s, a, "Odile", "30-34")
            self.assertIn(lid, s.board)
            s.run_matchmaker()
            self.assertEqual(s.board.listing(lid).get("age_band").value, "30-34")
            for _ in range(TO_NEW_YEAR - 1):  # their 35th birthday passes: nothing moves
                wall.advance(days=1)
                s.run_matchmaker()
                self.assertEqual(s.board.listing(lid).get("age_band").value, "30-34")
            wall.advance(days=1)  # 1 January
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

    def test_the_demo_works_out_ages_for_the_real_year(self):
        """The demo's own clock starts on a fixed day of 2026, but never stays behind the real year: from 2027 it starts
        on 1 January of that year, so a sign-up's band is that year's, never one band too young, and it still moves on
        with each 1 January a run crosses."""
        wall = Clock("2027-02-01T10:00:00")
        s = DemoSession(seed=7, agent=None, people=0, wall=wall)
        self.assertEqual((s._ages_year, s.clock.now()[:10]), (2027, "2027-01-01"))
        s.verify("A", "Odile", "2001-12-31", "woman")  # 25 on 31 December 2026
        self.assertEqual((s.slots["A"].person.age_band, s.slots["A"].person.age_years), ("25-29", 26))
        self.assertEqual(s.refresh_age_bands(), 0)
        s.clock.advance(days=366)  # the demo's clock crosses 1 January
        s.refresh_age_bands()
        self.assertEqual((s._ages_year, s.slots["A"].person.age_band), (2028, "25-29"))
        self.assertEqual(s.slots["A"].person.age_years, 27)

    def test_born_gives_an_underage_birthday_on_every_day_of_the_year(self):
        """tests.helpers.born and probe.born: under 18 stays under 18 on 31 December too, and an adult's birthday gives
        their age all year but 31 December, and their age band all year."""
        from datetime import date

        from belong.schema import age_on
        for helper in (born, probe.born):
            year = int(helper(30)[:4]) + 31
            for day in (date(year, 1, 1), date(year, 6, 30), date(year, 12, 31)):
                today = day.isoformat()
                self.assertIsNotNone(birthday_problem(helper(17), today), (helper, today))
                self.assertLess(age_on(calendar_date(helper(17)), calendar_date(today)), 18)
                self.assertEqual(age_band_on(helper(30), today), "30-34")
                if day != date(year, 12, 31):
                    self.assertEqual(age_on(calendar_date(helper(30)), calendar_date(today)), 30)

    def test_a_match_cant_tell_a_birthday_from_the_day_the_band_moved(self):
        """Introduced to someone whose 35th birthday falls on 31 December: what their match sees of their age band
        doesn't change on the birthday, only on 1 January, the day every band moves, so its timing gives no month and
        day away."""
        import re
        from tests.helpers import fill
        wall = Clock("2026-12-29T09:00:00")
        s = DemoSession(seed=7, agent=None, wall=wall)
        s.run_inline = True
        s.clock.advance(days=78)  # the demo's own clock (the year its ages are worked out for) to 29 December too
        for slot, name, birthday, gender, said in (
                ("A", "Yuki", "1991-12-31", "woman", "Looking for a language exchange partner in Osaka: I speak "
                 "English natively and want to practice Japanese. Online works for me."),
                ("B", "Ren", "1997-03-03", "man", "Looking for a language exchange partner in Osaka, in person: I "
                 "speak Japanese natively and want to practice English.")):
            s.verify(slot, name, birthday, gender)
            s.prefill(slot, said)
            s.agent_message(slot, said)
            s.submit(slot, fill(s.slots[slot].draft))
        for _ in range(5):
            s.run_matchmaker(quiet=True)

        def seen():  # every age band B's phone shows in its introductions
            return {b for l in s.phone_state("B")["listings"] for i in l.get("intros", [])
                    for b in re.findall(r'"(\d\d-\d\d)"', json.dumps(i))}
        self.assertEqual(seen(), {"30-34"}, "the two are introduced, Yuki's band shown")
        days = {}
        for _ in range(4):  # 30 and 31 December (the birthday), 1 and 2 January
            s.clock.advance(days=1)
            s.run_matchmaker(quiet=True)
            days[s.clock.now()[:10]] = seen()
        self.assertEqual(days, {"2026-12-30": {"30-34"}, "2026-12-31": {"30-34"}, "2027-01-01": {"35-39"},
                                "2027-01-02": {"35-39"}})
        self.assertEqual(a28(s), [])

    def test_a_kept_account_reads_its_band_from_its_birthday_when_seated(self):
        wall = Clock("2026-12-30T09:00:00")  # two days before the band moves
        s = kept(wall)
        try:
            a = signed_up(s, "Odile", TURNING)
            acc = s.account_of[a]
            s.store.new_session(acc, s._real_now())  # someone can sign back in, so the restart keeps it
            wall.advance(days=3)
            s2 = DemoSession(seed=3, agent=None, people=0, store=s.store, verify=False, real=True,
                             account_key=s._account_key, wall=wall)
            self.assertEqual(s2.admin_person(acc)["age_band"], "35-39")  # Belong staff's card while no phone holds it
            slot = s2.seat(acc)
            self.assertEqual(s2.slots[slot].person.age_band, "35-39")
            self.assertEqual(s2.slots[slot].birth_date, TURNING)
            s2.refresh_age_bands()
            s2.persist_accounts()
            self.assertEqual(s.store.get(acc)["age_band"], "35-39")  # the moved band is written back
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
            s = DemoSession(seed=3, agent=None, people=0, store=store, verify=False,
                            account_key=secrets.token_bytes(32), wall=Clock(DAY))
            slot = s.seat(acc)
            self.assertEqual(s.slots[slot].person.age_band, "40-49")
            self.assertIsNone(s.phone_state(slot)["birthday"])
            self.assertEqual(s.refresh_age_bands(), 0)
            # It can add its birthday once, if it fits the age it gave; from then on its band keeps up.
            for bad in ("1950-01-01", "1990-02-30", "2010-01-01"):  # another age, not a date, under 18
                with self.assertRaises(DemoError, msg=bad):
                    s.set_birthday(slot, bad)
            self.assertIn("set_birthday", server.APP_PHONE_ACTIONS)  # the web app's own profile offers it
            server.ACTIONS["set_birthday"](s, {"slot": slot, "birthday": "1984-05-06"})  # 42 on DAY
            self.assertEqual(s.slots[slot].birth_date, "1984-05-06")
            self.assertEqual(s.slots[slot].person.age_band, "40-49")
            self.assertEqual(s.phone_state(slot)["birthday"], "1984-05-06")
            s.persist_accounts()
            self.assertEqual(store.get(acc)["birth_date"], "1984-05-06")
            with self.assertRaises(DemoError):  # once
                s.set_birthday(slot, "1984-05-07")
            self.assertEqual(a28(s), [])
        finally:
            store.close()

    def test_an_old_account_signing_in_again_adds_its_birthday(self):
        s = DemoSession(seed=7, agent=None, people=0, verify=False, wall=Clock(DAY))
        s.run_inline = True
        a = s.new_slot_id()
        s.slots[a] = _Slot(a)
        p = s.signup_puzzle()
        s.sign_up(a, "proof_of_work", "Ines", "1990-03-03", "woman",
                  {"challenge": p["challenge"], "counter": probe._solve_puzzle(p)})
        st = s.slots[a]
        st.birth_date = None  # as an account kept before birthdays has it
        with self.assertRaises(DemoError):  # another gender is still refused
            s.verify(a, "Ines", "1990-03-03", "man")
        self.assertIsNone(st.birth_date)
        s.verify(a, "Ines", "1990-03-03", "woman")
        self.assertEqual(st.birth_date, "1990-03-03")
        with self.assertRaises(DemoError):  # and from then on it can't change
            s.verify(a, "Ines", "1990-03-04", "woman")

    def test_a_verified_account_without_a_birthday_cant_add_one(self):
        s = DemoSession(seed=7, agent=None, people=0, verify=True, wall=Clock(DAY))
        s.run_inline = True
        s.verify("A", "Ines", "1990-03-03", "woman")
        s.slots["A"].birth_date = None
        with self.assertRaises(DemoError):
            s.set_birthday("A", "1990-03-03")
        self.assertIsNone(s.slots["A"].birth_date)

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
        s = DemoSession(seed=1, agent=None, people=0, store=store,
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


def a34(s):
    return [f for f in s._leak_report()["findings"] if f["audit"] == "A34"]


class TheAgeThisYear(unittest.TestCase):
    """The age each person turns this year (Person.age_years, TRUST.md #171): from the birthday their band comes from,
    for the year of the board's one clock, moving with it on 1 January; never on a phone, a view or the presenter's
    panel; and A34 rebuilds it on its own."""

    def test_age_and_band_come_from_the_birth_year_alone(self):
        from datetime import date, timedelta
        from belong.schema import age_facts
        for n in range(365):
            b = (date(1991, 1, 1) + timedelta(days=n)).isoformat()
            self.assertEqual(age_facts(b, 2026), ("30-34", 35), b)
            self.assertEqual(age_facts(b, 2027), ("35-39", 36), b)

    def test_it_moves_on_1_january_with_the_band_and_alone_and_edits_keep_it(self):
        wall = Clock("2026-12-31T09:00:00")
        s = kept(wall)
        try:
            a = signed_up(s, "Odile", TURNING)  # 35 this year, band 30-34; next year 36, band 35-39
            b = signed_up(s, "Ines", "1990-05-05", "woman")  # 36 this year, band 35-39; next year 37, the same band
            la, lb = live(s, a, "Odile", "30-34"), live(s, b, "Ines", "35-39")
            self.assertEqual((s.board.person(la).age_years, s.board.person(lb).age_years), (35, 36))
            wall.advance(days=1)
            s.run_matchmaker()
            self.assertEqual((s.board.person(la).age_band, s.board.person(la).age_years), ("35-39", 36))
            self.assertEqual((s.board.person(lb).age_band, s.board.person(lb).age_years), ("35-39", 37))
            self.assertEqual(s.slots[b].person.age_years, 37)  # the in-memory record later puts read from
            receipts = [r.check for r in s.warden.receipts]
            self.assertEqual(receipts.count("ages_changed"), 1)
            body = {"intent_text": "Looking for a chess partner in Lyon, evenings.", "exactness": 0.6,
                    "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                               {"first_name": "Ines", "country": "France", "city": "Lyon", "age_band": "35-39",
                                "seeking": "a chess partner", "offering": "a chess partner"}.items()]}
            s.submit(b, body, lb)
            self.assertEqual(s.board.person(lb).age_years, 37)  # an edit never writes the old age back
            self.assertEqual(a34(s), [])
            self.assertNotIn("age_years", json.dumps([s.phone_state(a), s.phone_state(b), s.presenter_view()],
                                                     default=str))
        finally:
            s.store.close()

    def test_a_demo_clock_behind_the_real_date_still_gives_a_band(self):
        """Someone 18 by the real date may be 17 by the demo's clock, behind it: they still get a band and an age. (The
        demo's clock is never a year behind: with the real date in 2027 it starts on 1 January 2027.)"""
        s = DemoSession(seed=7, agent=None, people=0, verify=True, wall=Clock("2027-03-01T09:00:00"))
        s.run_inline = True
        self.assertEqual(s.clock.now()[:10], "2027-01-01")
        s.verify("A", "Ines", "2009-01-15", "woman")  # 18 on 15 January 2027
        person = s.slots["A"].person
        self.assertEqual((person.age_band, person.age_years), ("18-24", 18))
        lid = live(s, "A", "Ines", "18-24")
        self.assertIn(lid, s.board)
        self.assertEqual(a34(s), [])  # the demo's clock behind the real date

    def test_the_id_checks_birthday_wins_and_the_audit_reads_the_one_in_force(self):
        s = DemoSession(seed=7, agent=None, people=0, verify=True, wall=Clock(DAY))
        s.run_inline = True
        code = s.sms_start("A", "+33612345601")["code"]
        s.sign_up("A", "sms", "Odile", "1990-03-03", "woman", {"number": "+33612345601", "code": code})
        lid = live(s, "A", "Odile", "35-39")
        self.assertEqual(s.board.person(lid).age_years, 36)
        s.get_verified("A", birthday="1988-03-03")
        self.assertEqual(s.board.person(lid).age_years, 38)
        self.assertEqual(a34(s), [])

    def test_a_planted_age_is_found_and_no_finding_carries_an_age(self):
        s = DemoSession(seed=7, agent=None, people=0, verify=True, wall=Clock(DAY))
        s.run_inline = True
        s.verify("A", "Ines", "1990-03-03", "woman")
        lid = live(s, "A", "Ines", "35-39")
        person = s.board.person(lid)
        s.board.set_person(type(person)(**{**person.__dict__, "age_years": 39}))  # planted past the Warden
        found = a34(s)
        self.assertTrue(found)
        view = json.dumps(s.presenter_view({"A": "you"}), default=str)
        for told in ("39", "1990", "2026", "36"):
            self.assertNotIn(told, json.dumps(found))
        self.assertNotIn("age_years", view)
        self.assertNotIn("1990-03-03", view)
