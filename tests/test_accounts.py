"""Accounts (SPEC §2): the doors in (doors.py, clients.py), unverified accounts with stated facts, the ID check that
makes one verified and the Warden's re-check of its listings, the numbers behind plans (plans.py), and the person on
the board as they were. Simulated: no text message is sent, no OAuth runs, no document is read, nothing is paid. No
network."""
from __future__ import annotations

import hashlib
import json
import unittest
from dataclasses import replace
from unittest import mock

from belong import doors, plans, server
from belong.clients import DEMO_CLIENT, DEMO_REDIRECT, REGISTERED_CLIENTS
from belong.demo import SMS_NOTE, DemoError, DemoSession
from belong.doors import DoorError, solve, zero_bits
from belong.matching.marketboard import Marketboard
from belong.schema import ID_CHECK, SHOWN
from belong.warden import EntryResult, Warden, account_problem
from tests.helpers import fld, listing, person, warden

NOW = "2026-10-12T09:00:00Z"


def easy(**changes) -> dict:
    """The numbers with an easy compute puzzle, so tests run fast (the rules are the same at any difficulty)."""
    return plans.validated({"pow_bits": 8, **changes})


def session(**numbers) -> DemoSession:
    s = DemoSession(seed=7, agent=None, people=40, matchmaker="rules")
    s.run_inline = True
    s.plan_numbers.update(easy(**numbers))
    return s


def puzzle(s, slot="A") -> dict:
    c = s.door_challenge(slot)
    return {"challenge": c["challenge"], "counter": solve(c["challenge"], c["bits"])}


def by_text(s, slot, number="+44 7700 900123", name="Odile", age=34, gender="woman"):
    code = s.sms_start(slot, number)["code"]
    s.sign_up(slot, "sms", name, age, gender, {"number": number, "code": code})


def live_listing(s, slot, name="Odile", band="30-34", gender=None):
    """A live listing of theirs that shows their age band (and, for dating, carries their gender)."""
    lid = s.new_listing(slot)
    fields = {"first_name": name, "country": "France", "city": "Lyon", "age_band": band,
              "seeking": "a kite repairer", "offering": "a kite owner"}
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]
    s.submit(slot, {"intent_text": "Looking for a kite repairer in Lyon.", "exactness": 0.6, "fields": rows}, lid)
    return lid


class ComputePuzzle(unittest.TestCase):
    def setUp(self):
        self.pow = doors.ProofOfWork(b"k" * 32, easy())

    def test_a_solved_puzzle_opens_one_account_and_only_once(self):
        c = self.pow.challenge(NOW)
        self.assertEqual(c["bits"], 8)
        counter = solve(c["challenge"], c["bits"])
        self.assertGreaterEqual(zero_bits(hashlib.sha256(f"{c['challenge']}:{counter}".encode()).digest()), 8)
        self.pow.check(c["challenge"], counter, NOW)
        with self.assertRaisesRegex(DoorError, "already used"):
            self.pow.check(c["challenge"], counter, NOW)

    def test_an_unsolved_changed_made_up_or_run_out_puzzle_is_refused(self):
        c = self.pow.challenge(NOW)
        body, signature = c["challenge"].rsplit(".", 1)
        version, nonce, bits, expires = body.split(".")
        counter = solve(c["challenge"], 8)
        wrong = next(str(n) for n in range(10_000) if zero_bits(hashlib.sha256(
            f"{c['challenge']}:{n}".encode()).digest()) < 8)
        for challenge, answer in ((c["challenge"], wrong),  # not solved
                                  (c["challenge"], f"{counter}x"), (c["challenge"], " " + counter),
                                  (c["challenge"], "1" * 21), (c["challenge"], 12),
                                  (f"{version}.{nonce}.9.{expires}.{signature}", None),  # harder, as if signed
                                  (f"{version}.{nonce}.{bits}.29991231T000000Z.{signature}", None),  # longer
                                  (f"{version}.{'0' * 32}.{bits}.{expires}.{signature}", None),
                                  (f"{body}.{'a' * 64}", counter), (body, counter), (None, counter), ("", counter)):
            answer = solve(challenge, 9) if answer is None and isinstance(challenge, str) else answer
            with self.assertRaises(DoorError, msg=(challenge, answer)):
                self.pow.check(challenge, answer, NOW)
        with self.assertRaisesRegex(DoorError, "run out"):
            self.pow.check(c["challenge"], counter, "2026-10-12T09:10:00Z")  # pow_minutes: 10
        self.pow.check(c["challenge"], counter, "2026-10-12T09:09:59Z")  # unused until now: still good

    def test_a_puzzle_handed_out_easier_than_the_difficulty_now_is_refused(self):
        numbers = easy()
        work = doors.ProofOfWork(b"k" * 32, numbers)
        c = work.challenge(NOW)
        numbers["pow_bits"] = 9  # the admin panel raised it
        with self.assertRaisesRegex(DoorError, "easier"):
            work.check(c["challenge"], solve(c["challenge"], 9), NOW)  # even solved harder than it asked
        harder = work.challenge(NOW)
        self.assertEqual(harder["bits"], 9)
        work.check(harder["challenge"], solve(harder["challenge"], 9), NOW)

    def test_only_used_puzzles_are_kept_and_only_until_they_run_out(self):
        for _ in range(50):
            self.pow.challenge(NOW)
        self.assertEqual(self.pow._spent, {})  # handing one out keeps nothing
        c = self.pow.challenge(NOW)
        self.pow.check(c["challenge"], solve(c["challenge"], 8), NOW)
        self.assertEqual(len(self.pow._spent), 1)
        d = self.pow.challenge("2026-10-12T10:00:00Z")
        self.pow.check(d["challenge"], solve(d["challenge"], 8), "2026-10-12T10:00:00Z")
        self.assertEqual(len(self.pow._spent), 1)  # the first one ran out and went

    def test_the_default_difficulty_is_real_work(self):
        self.assertEqual(plans.defaults()["pow_bits"], 20)  # about a million tries on average
        self.assertEqual(zero_bits(b"\x00\x00\x0f" + b"\xff" * 29), 20)
        self.assertEqual(zero_bits(b"\x80" + b"\x00" * 31), 0)


class TextMessageDoor(unittest.TestCase):
    def setUp(self):
        self.sms = doors.SmsDoor(b"s" * 32, plans.defaults())

    def test_only_a_keyed_hash_of_the_number_is_kept(self):
        code = self.sms.start("+44 7700 900123", "A", NOW)
        key = self.sms.confirm("+44 (7700) 900-123", code, "A", NOW)  # the same number, written another way
        self.sms.bind(key, "demoA")
        kept = json.dumps({k: str(v) for k, v in vars(self.sms).items()})
        self.assertNotIn("7700", kept)
        self.assertNotIn("900123", kept)
        self.assertNotEqual(key, hashlib.sha256(b"447700900123").hexdigest())  # keyed, not a plain hash
        self.assertNotEqual(key, doors.SmsDoor(b"t" * 32, plans.defaults()).number_key("+44 7700 900123"))

    def test_one_account_per_number_said_only_to_whoever_has_its_code(self):
        key = self.sms.confirm("+447700900123", self.sms.start("+447700900123", "A", NOW), "A", NOW)
        self.sms.bind(key, "demoA")
        code = self.sms.start("00447700900123", "B", NOW)  # asking says nothing
        with self.assertRaisesRegex(DoorError, "already has an account"):
            self.sms.confirm("+447700900123", code, "B", NOW)

    def test_a_code_works_once_for_whoever_asked_until_it_runs_out(self):
        code = self.sms.start("+447700900123", "A", NOW)
        with self.assertRaisesRegex(DoorError, "Ask for a code first"):
            self.sms.confirm("+447700900123", code, "B", NOW)  # another phone
        with self.assertRaisesRegex(DoorError, "Ask for a code first"):
            self.sms.confirm("+447700900123", code, "A", "2026-10-12T09:10:00Z")  # sms_code_minutes: 10
        code = self.sms.start("+447700900123", "A", NOW)
        self.sms.confirm("+447700900123", code, "A", NOW)
        with self.assertRaisesRegex(DoorError, "Ask for a code first"):
            self.sms.confirm("+447700900123", code, "A", NOW)

    def test_wrong_codes_drop_the_code_and_are_limited_per_phone(self):
        code = self.sms.start("+447700900123", "A", NOW)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):  # sms_wrong_codes_per_number
            with self.assertRaisesRegex(DoorError, "isn't right"):
                self.sms.confirm("+447700900123", wrong, "A", NOW)
        with self.assertRaisesRegex(DoorError, "Ask for a code first"):
            self.sms.confirm("+447700900123", code, "A", NOW)  # dropped: the right one no longer works
        numbers = {**plans.defaults(), "sms_wrong_codes_per_account_per_day": 3, "sms_starts_per_account_per_day": 9}
        sms = doors.SmsDoor(b"s" * 32, numbers)
        for n in range(3):
            c = sms.start(f"+44770090012{n}", "A", NOW)
            with self.assertRaises(DoorError):
                sms.confirm(f"+44770090012{n}", "000000" if c != "000000" else "111111", "A", NOW)
        c = sms.start("+447700900129", "A", NOW)
        with self.assertRaisesRegex(DoorError, "Too many wrong codes"):
            sms.confirm("+447700900129", c, "A", NOW)  # even the right one, until tomorrow
        sms.confirm("+447700900129", sms.start("+447700900129", "A", "2026-10-13T09:01:00Z"), "A",
                    "2026-10-13T09:01:00Z")

    def test_codes_per_number_and_per_phone_are_limited_a_day(self):
        for n in range(10):  # sms_sends_per_number_per_day
            self.sms.start("+447700900123", f"phone{n}", NOW)
        with self.assertRaisesRegex(DoorError, "That number has had enough"):
            self.sms.start("+447700900123", "phone9", NOW)
        for n in range(3):  # sms_starts_per_account_per_day
            self.sms.start(f"+44770090010{n}", "A", NOW)
        with self.assertRaisesRegex(DoorError, "You've asked for enough"):
            self.sms.start("+447700900109", "A", NOW)
        self.sms.start("+447700900109", "A", "2026-10-13T09:01:00Z")

    def test_nobody_can_cancel_another_s_code_or_use_up_a_number_s_codes_alone(self):
        """Asking for a code to someone else's number leaves the code they are waiting on as it was, and one asker
        can't use up a number's codes for the day: it has more of them than one asker may ask for, always."""
        number = "+447700900123"
        theirs = self.sms.start(number, "victim", NOW)
        for _ in range(3):  # all the codes one asker may ask for in a day
            self.sms.start(number, "mallory", NOW)
        with self.assertRaisesRegex(DoorError, "You've asked for enough"):
            self.sms.start(number, "mallory", NOW)
        self.sms.confirm(number, theirs, "victim", NOW)  # still the code they were sent
        other = "+447700900124"
        for _ in range(3):
            self.sms.start(other, "eve", NOW)
        self.sms.confirm(other, self.sms.start(other, "victim", NOW), "victim", NOW)  # a fresh code still comes
        for bad in ({"sms_sends_per_number_per_day": 3}, {"sms_starts_per_account_per_day": 10},
                    {"sms_sends_per_number_per_day": 5, "sms_starts_per_account_per_day": 5}):
            with self.assertRaises(plans.PlanError, msg=bad):
                plans.validated(bad)
        plans.validated({"sms_sends_per_number_per_day": 4, "sms_starts_per_account_per_day": 3})

    def test_only_a_phone_number_is_one(self):
        for bad in ("", "12345", "call me", "+44 7700 900123 ext 4", None, 447700900123, "1" * 16, "+" * 9,
                    "+0447700900123", "0000447700900123"):
            with self.assertRaises(DoorError, msg=bad):
                self.sms.start(bad, "A", NOW)

    def test_a_number_is_one_key_however_it_is_written_and_only_with_its_country_code(self):
        """One handset, one key: "+" and the country code, or 00 in its place, with any spacing. A form that would need
        a guess (a national number with its leading 0, 011, no country code at all) is refused, never read as some
        other key."""
        key = self.sms.number_key("+33 6 12 34 56 78")
        for same in ("+33612345678", "0033612345678", "00 33 6-12-34-56-78", "(+33) 6.12.34.56.78"):
            self.assertEqual(self.sms.number_key(same), key, same)
        for unsure in ("0612345678", "011 33 6 12 34 56 78", "33612345678", "15551234567"):
            with self.assertRaisesRegex(DoorError, "country code", msg=unsure):
                self.sms.number_key(unsure)
        account = self.sms.confirm("+15551234567", self.sms.start("+15551234567", "A", NOW), "A", NOW)
        self.sms.bind(account, "demoA")
        code = self.sms.start("0015551234567", "B", NOW)
        with self.assertRaisesRegex(DoorError, "already has an account"):
            self.sms.confirm("0015551234567", code, "B", NOW)


class RegisteredClients(unittest.TestCase):
    def setUp(self):
        self.door = doors.ClientDoor(b"c" * 32, b"i" * 32)

    def token(self, client_id=DEMO_CLIENT, now=NOW) -> str:
        return self.door.sign_in(client_id, now)

    def test_the_list_is_the_four_makers_and_fixed_data(self):
        self.assertEqual({c["maker"] for c in REGISTERED_CLIENTS.values()}, {"Google", "Anthropic", "OpenAI", "xAI"})
        self.assertIn(DEMO_CLIENT, REGISTERED_CLIENTS)

    def test_a_client_is_known_by_its_id_and_where_it_comes_back_never_by_its_name(self):
        for client_id, uri in (("OpenAI", DEMO_REDIRECT), ("ChatGPT", DEMO_REDIRECT), ("unknown", DEMO_REDIRECT),
                               (DEMO_CLIENT, "https://chatgpt.example/cb"), (DEMO_CLIENT, "http://chatgpt.com/cb"),
                               (DEMO_CLIENT, "https://chatgpt.com:8443/cb"), (DEMO_CLIENT, "https://x@chatgpt.com/cb"),
                               (DEMO_CLIENT, "https://claude.ai/cb"), (DEMO_CLIENT, "https://evil.com/?chatgpt.com"),
                               (DEMO_CLIENT, "https://[::1/"), (DEMO_CLIENT, None), (None, DEMO_REDIRECT)):
            with self.assertRaisesRegex(DoorError, "registered AI client", msg=(client_id, uri)):
                self.door.check(client_id, uri, self.token(), NOW)
        for client_id, client in REGISTERED_CLIENTS.items():
            self.door.check(client_id, f"https://{client['redirect_hosts'][0]}/oauth/callback", self.token(client_id),
                            NOW)
        with self.assertRaisesRegex(DoorError, "registered AI client"):
            self.door.sign_in("OpenAI", NOW)

    def test_its_user_comes_only_from_a_token_its_sign_in_signed(self):
        """A caller can't name the user: a made-up subject, another client's token, a forged or changed signature and
        one run out are all refused."""
        good = self.token()
        body, signature = good.rsplit(".", 1)
        version, client, subject, expires = body.split(".")
        for bad in ("user-7", "", None, {"subject": "user-7"},
                    self.token("anthropic-claude"),  # signed for another client
                    f"{body}.{'0' * 64}",  # a signature made up
                    f"{version}.{client}.{'f' * 32}.{expires}.{signature}",  # another user, the signature kept
                    f"{version}.{client}.{subject}.29991231T000000Z.{signature}",  # never running out
                    doors.ClientDoor(b"c" * 32, b"j" * 32).sign_in(DEMO_CLIENT, NOW)):  # signed by another key
            with self.assertRaisesRegex(DoorError, "token", msg=bad):
                self.door.check(DEMO_CLIENT, DEMO_REDIRECT, bad, NOW)
        with self.assertRaisesRegex(DoorError, "token"):
            self.door.check(DEMO_CLIENT, DEMO_REDIRECT, good, "2026-10-12T09:10:00Z")  # CLIENT_TOKEN_MINUTES: 10
        self.door.check(DEMO_CLIENT, DEMO_REDIRECT, good, NOW)

    def test_one_account_per_client_user(self):
        mine = self.token()
        key = self.door.check(DEMO_CLIENT, DEMO_REDIRECT, mine, NOW)
        self.door.bind(key, "demoA")
        with self.assertRaisesRegex(DoorError, "already has an account"):
            self.door.check(DEMO_CLIENT, DEMO_REDIRECT, mine, NOW)
        self.door.check(DEMO_CLIENT, DEMO_REDIRECT, self.token(), NOW)  # another user of the same client


class Plans(unittest.TestCase):
    def test_the_defaults_are_the_designs(self):
        d = plans.defaults()
        self.assertEqual((d["free_tokens_per_day"], d["warn_at_percent"], d["monthly_price_usd"],
                          d["monthly_tokens_per_day"], d["verification_fee_usd"]), (50_000, 90, 9, 2_000_000, 3))
        self.assertEqual(plans.PLANS, ("free", "monthly"))
        d["pow_bits"] = 30
        self.assertEqual(plans.defaults()["pow_bits"], 20)  # a fresh copy each time

    def test_every_change_is_checked_and_a_refused_one_changes_nothing(self):
        current = plans.defaults()
        for bad in ({"pow_bits": 7}, {"pow_bits": 33}, {"pow_bits": 20.0}, {"pow_bits": True}, {"pow_bits": "20"},
                    {"nonsense": 1}, {"monthly_tokens_per_day": 10_000}, "pow_bits=9", None):
            with self.assertRaises(plans.PlanError, msg=bad):
                plans.validated(bad, current)
        self.assertEqual(current, plans.defaults())
        self.assertEqual(plans.validated({"pow_bits": 22}, current)["pow_bits"], 22)
        self.assertEqual(current["pow_bits"], 20)


class SigningUp(unittest.TestCase):
    def test_each_door_opens_an_unverified_account_with_the_facts_as_stated(self):
        s = session()
        by_text(s, "A", name="Odile", age=34, gender="woman")
        token = s.client_sign_in("B", DEMO_CLIENT)["token"]
        s.sign_up("B", "known_client", "Mads", 51, "man",
                  {"client_id": DEMO_CLIENT, "redirect_uri": DEMO_REDIRECT, "token": token})
        for slot, door, facts in (("A", "sms", ("30-34", "woman")), ("B", "known_client", ("50+", "man"))):
            p = s.slots[slot].person
            self.assertEqual((p.verified, p.door, (p.age_band, p.gender)), (False, door, facts))
            state = s.phone_state(slot)
            self.assertEqual((state["account"], state["id_verified"], state["verified"], state["plan"]),
                             (True, False, True, "free"))
            self.assertNotIn(door, json.dumps(state))  # the door is never shown, not even to them
            event = next(e for e in s.room_state()["events"] if e["title"] == f"Account opened on phone {slot}")
            self.assertEqual(event["payload"], {"verified": False, "age_band": facts[0], "gender": facts[1]})
            self.assertIn("stated", event["text"])
            self.assertNotIn(door, json.dumps(event))
        self.assertEqual(s.doors.opened, {"sms": 1, "known_client": 1})
        s = session()
        s.sign_up("A", "proof_of_work", "Ines", 22, "nonbinary", puzzle(s))
        self.assertEqual((s.slots["A"].person.door, s.slots["A"].person.age_band), ("proof_of_work", "18-24"))

    def test_an_unverified_account_goes_live_like_anyone(self):
        s = session()
        by_text(s, "A")
        start = len(s.warden.receipts)
        lid = live_listing(s, "A")
        self.assertIn(lid, s.board)
        self.assertEqual(s.board.person(lid).verified, False)
        self.assertIn(("account", "pass"), [(r.check, r.result) for r in s.warden.receipts[start:]])

    def test_the_facts_are_checked_before_the_door_is_used(self):
        s = session()
        solved = puzzle(s)
        for name, age, gender in (("Odile", 17, "woman"), ("", 30, "woman"), ("Odile", "old", "woman"),
                                  ("Odile", 30, "female"), ("Odile", 100, "woman")):
            with self.assertRaises(DemoError):
                s.sign_up("A", "proof_of_work", name, age, gender, solved)
        s.sign_up("A", "proof_of_work", "Odile", 30, "woman", solved)  # the puzzle wasn't used up
        self.assertIsNotNone(s.slots["A"].person)

    def test_one_account_a_phone_and_only_through_a_door(self):
        s = session()
        for door in ("", "id_check", ID_CHECK.upper(), None, "invite"):
            with self.assertRaisesRegex(DemoError, "Choose a way"):
                s.sign_up("A", door, "Odile", 30, "woman", puzzle(s))
        by_text(s, "A")
        with self.assertRaisesRegex(DemoError, "already has an account"):
            s.sign_up("A", "proof_of_work", "Odile", 30, "woman", puzzle(s))
        with self.assertRaisesRegex(DemoError, "already has an account"):
            s.sms_start("A", "+447700900124")
        with self.assertRaises(DemoError):
            s.sign_up("B", "proof_of_work", "Ken", 40, "man", {"challenge": "b1.x", "counter": "1"})
        self.assertIsNone(s.slots["B"].person)
        with self.assertRaisesRegex(DemoError, "Sign up first"):
            s.new_listing("B")

    def test_matching_runs_between_asking_and_answering_never_run_a_code_or_puzzle_out(self):
        """Codes and puzzles run out in real time, never on the demo's clock, which every Matchmaker run moves on (the
        automatic one included, a few seconds after anyone does anything)."""
        s = session()
        s.verify("B", "Mads", 51, "man")
        live_listing(s, "B", name="Mads", band="50+")
        code = s.sms_start("A", "+447700900123")["code"]
        solved, later = puzzle(s), puzzle(s)
        for _ in range(3):
            s.run_matchmaker(quiet=True)  # ten minutes of demo time each
        s.run_matchmaker()  # and an hour
        s.sign_up("A", "sms", "Odile", 34, "woman", {"number": "+447700900123", "code": code})
        self.assertIsNotNone(s.slots["A"].person)
        s.doors.pow.check(solved["challenge"], solved["counter"], s._real_now())  # still good to use
        # ...and they do run out in real time.
        s.wall.advance(minutes=s.plan_numbers["pow_minutes"])
        with self.assertRaisesRegex(DoorError, "run out"):
            s.doors.pow.check(later["challenge"], later["counter"], s._real_now())

    def test_the_sign_up_code_says_it_is_simulated(self):
        s = session()
        sent = s.sms_start("A", "+447700900123")
        self.assertEqual(sent["note"], SMS_NOTE)
        self.assertEqual(SMS_NOTE, "Demo only: no text message is sent")
        self.assertRegex(sent["code"], r"^\d{6}$")
        with self.assertRaisesRegex(DemoError, "isn't right"):
            s.sign_up("A", "sms", "Odile", 30, "woman", {"number": "+447700900123",
                                                         "code": "000000" if sent["code"] != "000000" else "1"})

    def test_the_demo_form_is_the_id_check_and_verified_at_once(self):
        s = session()
        s.verify("A", "Odile", 34, "woman")
        p = s.slots["A"].person
        self.assertEqual((p.verified, p.door), (True, ID_CHECK))
        self.assertEqual(s.phone_state("A")["id_verified"], True)
        self.assertEqual(account_problem(p), "")


class GettingVerified(unittest.TestCase):
    def test_the_id_check_makes_the_account_verified_and_rechecks_its_listings_past_the_update_limit(self):
        s = session()
        by_text(s, "A", age=34, gender="woman")
        lid = live_listing(s, "A", band="30-34")
        for _ in range(6):  # the day's updates used up
            live = s.board.listing(lid)
            s.warden.admit(s.slots["A"].person, replace(live, version=live.version + 1), s.board)
        live = s.board.listing(lid)
        self.assertFalse(s.warden.admit(s.slots["A"].person, replace(live, version=live.version + 1), s.board).accepted)
        before = s.board.changes
        listing_before = s.board.listing(lid)
        s.get_verified("A", document="FR-123", age=41, gender="nonbinary")
        p = s.slots["A"].person
        self.assertEqual((p.verified, p.age_band, p.gender, p.door), (True, "40-49", "nonbinary", "sms"))
        now = s.board.listing(lid)
        self.assertEqual(now.get("age_band").value, "40-49")
        self.assertEqual(now.version, listing_before.version + 1)
        self.assertEqual(s.board.person(lid), p)
        self.assertEqual(s.board.person_as_of(lid, before).verified, False)  # the audit reads them as they were
        draft_band = next(f["value"] for f in s.slots["A"].listings[0].draft["fields"] if f["key"] == "age_band")
        self.assertEqual(draft_band, "40-49")
        state = s.phone_state("A")
        self.assertEqual((state["id_verified"], state["age_band"], state["gender"]), (True, "40-49", "nonbinary"))
        event = next(e for e in s.room_state()["events"] if e["title"] == "Odile verified their account")
        self.assertEqual(event["payload"], {"verified": True, "age_band": "40-49", "gender": "nonbinary"})
        self.assertIn("simulated", event["text"])
        with self.assertRaisesRegex(DemoError, "already verified"):
            s.get_verified("A")

    def test_one_verified_account_per_identity_document(self):
        s = session()
        by_text(s, "A", number="+447700900123")
        by_text(s, "B", number="+447700900124", name="Ken", age=40, gender="man")
        s.get_verified("A", document="FR-123")
        with self.assertRaisesRegex(DemoError, "already verified another account"):
            s.get_verified("B", document="FR-123")
        self.assertFalse(s.slots["B"].person.verified)
        s.get_verified("B", document="FR-124")
        self.assertTrue(s.slots["B"].person.verified)

    def test_included_with_monthly_only_on_monthly(self):
        s = session()
        by_text(s, "A")
        with self.assertRaisesRegex(DemoError, "included with Monthly"):
            s.get_verified("A", via="monthly")
        with self.assertRaises(DemoError):
            s.get_verified("A", via="free please")
        s.slots["A"].plan = "monthly"
        s.get_verified("A", via="monthly")
        self.assertTrue(s.slots["A"].person.verified)

    def test_a_listing_the_warden_refuses_with_the_new_facts_comes_off_the_board_and_its_draft_stays(self):
        s = session()
        by_text(s, "A")
        lid = live_listing(s, "A")
        refuse = lambda self, person, listing, board: EntryResult(False, ["listing_schema"], ["a reason"])
        with mock.patch.object(Warden, "recheck_account", refuse):
            with self.assertRaisesRegex(DemoError, "came off the board"):
                s.get_verified("A", document="FR-9")
        self.assertTrue(s.slots["A"].person.verified)  # never taken away
        self.assertNotIn(lid, s.board)
        self.assertTrue(s.board.withdrawn(lid))
        mine = s.slots["A"].listings[0]
        self.assertNotEqual(mine.id, lid)
        self.assertTrue(mine.draft)
        self.assertNotIn(mine.id, s.board)


class TheWardensRecheck(unittest.TestCase):
    """Warden.recheck_account: only bringing a listing in line with the ID check's facts skips the update limit."""

    def setUp(self):
        self.w, self.board = warden(updates_per_day=3), Marketboard()
        self.stated = person(verified=False, door="sms", age_band="25-29", gender="woman")
        self.mine = listing(fields=[fld("city", "Lyon"), fld("age_band", "25-29"), fld("gender", "woman")])
        for v in (1, 2, 3):
            self.assertTrue(self.w.admit(self.stated, replace(self.mine, version=v), self.board).accepted)
        self.assertFalse(self.w.admit(self.stated, replace(self.mine, version=4), self.board).accepted)
        self.verified = replace(self.stated, verified=True, age_band="30-34", gender="nonbinary")

    def in_line(self, **changes):
        live = self.board.listing("p1")
        facts = {"age_band": self.verified.age_band, "gender": self.verified.gender}
        return replace(live, fields=tuple(replace(f, value=facts[f.key]) if f.key in facts else f
                                          for f in live.fields), version=live.version + 1, **changes)

    def test_bringing_a_listing_in_line_goes_in_once_past_the_limit_and_counts_nothing(self):
        start = len(self.w.receipts)
        self.assertTrue(self.w.recheck_account(self.verified, self.in_line(), self.board).accepted)
        self.assertEqual([r.check for r in self.w.receipts[start:]][-1], "update_rate_limit")
        self.assertEqual(self.board.listing("p1").get("gender").value, "nonbinary")
        self.assertFalse(self.w.recheck_account(self.verified, self.in_line(), self.board).accepted)  # once
        self.assertFalse(self.w.admit(self.verified, self.in_line(), self.board).accepted)  # an ordinary update

    def test_anything_more_is_an_ordinary_update_and_limited(self):
        for more in (self.in_line(intent_text="Something else."), self.in_line(notify_close=True),
                     replace(self.in_line(), fields=self.in_line().fields + (fld("headline", "Kites"),)),
                     replace(self.in_line(), fields=tuple(replace(f, value="Paris") if f.key == "city" else f
                                                          for f in self.in_line().fields)),
                     replace(self.in_line(), version=self.board.listing("p1").version),  # not newer
                     replace(self.in_line(), updated_at="2026-01-01T00:00:00Z")):  # backdated
            self.assertFalse(self.w.recheck_account(self.verified, more, self.board).accepted, more)
        self.assertTrue(self.w.recheck_account(self.verified, self.in_line(), self.board).accepted)

    def test_only_the_id_check_changes_the_facts(self):
        unverified = replace(self.verified, verified=False)  # an unverified person can't restate theirs
        self.assertFalse(self.w.recheck_account(unverified, self.in_line(), self.board).accepted)
        other = replace(self.verified, id="p2")
        self.assertFalse(self.w.recheck_account(other, self.in_line(), self.board).accepted)
        wrong = replace(self.verified, age_band="50+")  # a listing that isn't in line is refused at listing_schema
        r = self.w.recheck_account(wrong, self.in_line(), self.board)
        self.assertFalse(r.accepted)
        self.assertIn("listing_schema", r.failed_checks)

    def test_verifying_with_the_same_facts_still_rechecks_once(self):
        same = replace(self.stated, verified=True)
        live = self.board.listing("p1")
        self.assertTrue(self.w.recheck_account(same, replace(live, version=live.version + 1), self.board).accepted)
        self.assertTrue(self.board.person("p1").verified)
        live = self.board.listing("p1")
        self.assertFalse(self.w.recheck_account(same, replace(live, version=live.version + 1), self.board).accepted)


class ThePersonOnTheBoard(unittest.TestCase):
    def test_one_person_per_owner_and_every_version_kept(self):
        w, board = warden(), Marketboard()
        stated = person("ada", verified=False, door="proof_of_work")
        for lid in ("ada-1", "ada-2"):
            self.assertTrue(w.admit(stated, replace(listing(lid), owner_id="ada"), board).accepted)
        at = board.changes
        verified = replace(stated, verified=True)
        live = board.listing("ada-1")
        self.assertTrue(w.recheck_account(verified, replace(live, version=live.version + 1), board).accepted)
        # Both listings read the same person at once: one fact per person, never mixed across their listings.
        self.assertEqual((board.person("ada-1"), board.person("ada-2")), (verified, verified))
        self.assertEqual((board.person_as_of("ada-1", at), board.person_as_of("ada-2", at)), (stated, stated))
        self.assertTrue(w.withdraw(verified, "ada-2", board))
        self.assertEqual(board.person("ada-2"), verified)  # still readable for the audit once withdrawn


class Endpoints(unittest.TestCase):
    def test_every_door_has_an_action_and_the_connector_has_its_own(self):
        for name in ("door_challenge", "client_sign_in", "sms_start", "sign_up", "get_verified", "verify"):
            self.assertIn(name, server.ACTIONS)
        self.assertTrue(server.CHAT_ACTIONS <= set(server.ACTIONS))
        self.assertTrue({"door_challenge", "client_sign_in", "sign_up", "get_verified"} <= server.CHAT_ACTIONS)
        self.assertIn("sms", server.MAIL_POSTS)

    def test_the_actions_open_an_account_through_a_door(self):
        s = session()
        c = server.ACTIONS["door_challenge"](s, {"slot": "A"})
        server.ACTIONS["sign_up"](s, {"slot": "A", "door": "proof_of_work", "name": "Odile", "age": 30,
                                      "gender": "woman", "proof": {"challenge": c["challenge"],
                                                                   "counter": solve(c["challenge"], c["bits"])}})
        self.assertEqual(s.slots["A"].person.door, "proof_of_work")
        sent = server.ACTIONS["sms_start"](s, {"slot": "B", "number": "+447700900123"})
        server.ACTIONS["sign_up"](s, {"slot": "B", "door": "sms", "name": "Ken", "age": 40, "gender": "man",
                                      "proof": {"number": "+447700900123", "code": sent["code"]}})
        server.ACTIONS["get_verified"](s, {"slot": "B"})
        self.assertTrue(s.slots["B"].person.verified)
        s = session()
        signed = server.ACTIONS["client_sign_in"](s, {"slot": "A", "client_id": DEMO_CLIENT})
        server.ACTIONS["sign_up"](s, {"slot": "A", "door": "known_client", "name": "Mads", "age": 51, "gender": "man",
                                      "proof": {"client_id": DEMO_CLIENT, "redirect_uri": DEMO_REDIRECT,
                                                "token": signed["token"]}})
        self.assertEqual(s.slots["A"].person.door, "known_client")
        with self.assertRaisesRegex(DemoError, "registered AI client"):
            server.ACTIONS["client_sign_in"](s, {"slot": "B", "client_id": "OpenAI"})


class ByEmail(unittest.TestCase):
    def test_the_sign_up_link_opens_an_account_through_the_text_message_door(self):
        from belong import mail as M
        s = session()
        s.mail.receive({"from": "ren@mail.example", "to": M.BELONG_ADDRESS, "subject": "", "body": "Hello",
                        "auth": M.simulated_auth("ren@mail.example", "pass")})
        token = s.mail.pending["ren@mail.example"]["token"]
        with self.assertRaises(M.MailError):
            s.mail.sms_start("f" * 32, "+447700900123")  # only for a link Belong gave out
        code = s.mail.sms_start(token, "+447700900123")["code"]
        with self.assertRaises(DemoError):
            s.mail.signup(token, "Ren", 29, "man", "+447700900123", "000000" if code != "000000" else "1")
        self.assertEqual(set(s.slots), {"A", "B"})  # nothing made
        slot = s.mail.signup(token, "Ren", 29, "man", "+447700900123", code)
        p = s.slots[slot].person
        self.assertEqual((p.verified, p.door, p.age_band, p.gender), (False, "sms", "25-29", "man"))
        self.assertEqual(s.mail.accounts["ren@mail.example"], slot)
        # The same number can't open another account, in the app or by email.
        with self.assertRaisesRegex(DemoError, "already has an account"):
            by_text(s, "A", number="+447700900123")


if __name__ == "__main__":
    unittest.main()
