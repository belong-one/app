"""Accounts (SPEC §2): the door in (doors.py; schema.SIGN_UP_DOORS), the compute puzzle, unverified accounts with
stated facts, the ID check that makes one verified and the Warden's re-check of its listings, the numbers behind plans
(plans.py), and the person on the board as they were. Simulated: no text message is sent, no document is read, nothing
is paid. No network."""
from __future__ import annotations

import hashlib
import json
import unittest
from dataclasses import replace
from unittest import mock

from belong import doors, plans, server
from belong.clients import KNOWN_AIS
from belong.demo import SMS_NOTE, DemoError, DemoSession
from belong.doors import DoorError, solve, zero_bits
from belong.matching.marketboard import Marketboard
from belong.schema import DOORS, HIDDEN, ID_CHECK, SHOWN, SIGN_UP_DOORS
from belong.warden import EntryResult, Warden, account_problem
from tests.helpers import fld, listing, person, warden
from tests.helpers import born

NOW = "2026-10-12T09:00:00Z"


def easy(**changes) -> dict:
    """The numbers with an easy compute puzzle, so tests run fast (the rules are the same at any difficulty)."""
    return plans.validated({"pow_bits": 8, **changes})


def session(**numbers) -> DemoSession:
    s = DemoSession(seed=7, agent=None, people=40)
    s.run_inline = True
    s.plan_numbers.update(easy(**numbers))
    return s


def puzzle(s, slot="A") -> dict:
    """A solved compute puzzle (doors.ProofOfWork), as an AI that isn't a known one would hand in."""
    c = s.doors.pow.challenge(s._real_now())
    return {"challenge": c["challenge"], "counter": solve(c["challenge"], c["bits"])}


def by_text(s, slot, number="+44 7700 900123", name="Odile", age=34, gender="woman"):
    code = s.sms_start(slot, number)["code"]
    s.sign_up(slot, "sms", name, born(age), gender, {"number": number, "code": code})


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


class KnownAIs(unittest.TestCase):
    """clients.py: pure data, each entry from its company's own documentation, and no AI known by a name, an id or a
    redirect alone (oauth.known_grant needs its company's signature; tests/test_oauth.py)."""

    def test_the_list_is_fixed_data_with_sources(self):
        self.assertEqual({e["maker"] for e in KNOWN_AIS.values()}, {"Anthropic", "OpenAI"})
        for key, entry in KNOWN_AIS.items():
            self.assertTrue(entry["source"].startswith("https://"), key)
            for uri in entry["redirect_uris"]:
                self.assertTrue(uri.startswith("https://"), uri)
            self.assertIsInstance(entry["signing_client_ids"], tuple)

    def test_each_egress_range_is_its_companys_own_with_its_source_and_day(self):
        import ipaddress
        for key, entry in KNOWN_AIS.items():
            self.assertTrue(entry["egress"], key)
            self.assertTrue(entry["egress_source"].startswith("https://"), key)
            self.assertRegex(entry["egress_read_on"], r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
            for r in entry["egress"]:
                net = ipaddress.ip_network(r, strict=True)
                self.assertTrue(net.is_global, r)  # never this computer's or a private network's
        self.assertEqual(KNOWN_AIS["anthropic-claude"]["egress"], ("160.79.104.0/21", "153.61.208.0/20"))
        self.assertEqual(len(KNOWN_AIS["openai-chatgpt"]["egress"]), 289)

    def test_no_signing_document_is_listed_until_its_company_publishes_one(self):
        self.assertEqual([e["signing_client_ids"] for e in KNOWN_AIS.values()], [(), ()])


class Plans(unittest.TestCase):
    def test_the_defaults_are_the_designs(self):
        d = plans.defaults()
        self.assertEqual((d["free_tokens_per_day"], d["warn_at_percent"], d["monthly_price_usd"],
                          d["monthly_tokens_per_day"], d["verification_fee_usd"]), (1_000_000, 90, 9, 2_000_000, 3))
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
    def test_the_door_opens_an_unverified_account_with_the_facts_as_stated(self):
        s = session()
        by_text(s, "A", name="Odile", age=34, gender="woman")
        by_text(s, "B", number="+44 7700 900456", name="Mads", age=51, gender="man")
        for slot, door, facts in (("A", "sms", ("30-34", "woman")), ("B", "sms", ("50+", "man"))):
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
        self.assertEqual(s.doors.opened, {"sms": 2})

    def test_a_puzzle_or_an_ai_client_never_opens_an_account(self):
        """Every account opens with a code by text message on Belong's own pages; the ways accounts were opened before
        stay in schema.DOORS (so those accounts still enter) but open none now."""
        self.assertEqual(SIGN_UP_DOORS, ("sms",))
        self.assertEqual(set(DOORS), {"known_client", "proof_of_work", "sms"})
        s = session()
        for door, proof in (("proof_of_work", puzzle(s)),
                            ("known_client", {"client_id": "openai-chatgpt", "token": "x",
                                              "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect"})):
            with self.assertRaisesRegex(DemoError, "Choose a way"):
                s.sign_up("A", door, "Ines", born(22), "nonbinary", proof)
        self.assertIsNone(s.slots["A"].person)
        self.assertFalse(hasattr(s, "client_sign_in") or hasattr(s, "door_challenge"))
        with self.assertRaises(DoorError):
            s.doors.check("proof_of_work", puzzle(s), "A", s._real_now())

    def test_an_account_opened_before_through_a_puzzle_still_enters(self):
        self.assertEqual(account_problem(person("ada", verified=False, door="proof_of_work")), "")
        self.assertEqual(account_problem(person("ada", verified=False, door="known_client")), "")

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
        code = s.sms_start("A", "+447700900123")["code"]
        proof = {"number": "+447700900123", "code": code}
        for name, birthday, gender in (("Odile", born(17), "woman"), ("", born(30), "woman"), ("Odile", "old", "woman"),
                                       ("Odile", born(30), "female"), ("Odile", born(100), "woman"),
                                       ("Odile", 30, "woman"), ("Odile", "1990-02-30", "woman"),
                                       ("Odile", "2999-01-01", "woman"), ("Odile", None, "woman")):
            with self.assertRaises(DemoError):
                s.sign_up("A", "sms", name, birthday, gender, proof)
        s.sign_up("A", "sms", "Odile", born(30), "woman", proof)  # the code wasn't used up
        self.assertIsNotNone(s.slots["A"].person)

    def test_one_account_a_phone_and_only_through_a_door(self):
        s = session()
        for door in ("", "id_check", ID_CHECK.upper(), None, "invite", "proof_of_work", "known_client"):
            with self.assertRaisesRegex(DemoError, "Choose a way"):
                s.sign_up("A", door, "Odile", born(30), "woman", puzzle(s))
        by_text(s, "A")
        with self.assertRaisesRegex(DemoError, "already has an account"):
            s.sign_up("A", "sms", "Odile", born(30), "woman", {"number": "+447700900123", "code": "000000"})
        with self.assertRaisesRegex(DemoError, "already has an account"):
            s.sms_start("A", "+447700900124")
        with self.assertRaises(DemoError):
            s.sign_up("B", "sms", "Ken", born(40), "man", {"number": "+447700900125", "code": "123456"})
        self.assertIsNone(s.slots["B"].person)
        with self.assertRaisesRegex(DemoError, "Sign up first"):
            s.new_listing("B")

    def test_matching_runs_between_asking_and_answering_never_run_a_code_or_puzzle_out(self):
        """Codes and puzzles run out in real time, never on the demo's clock, which every Matchmaker run moves on (the
        automatic one included, a few seconds after anyone does anything)."""
        s = session()
        s.verify("B", "Mads", born(51), "man")
        live_listing(s, "B", name="Mads", band="50+")
        code = s.sms_start("A", "+447700900123")["code"]
        solved, later = puzzle(s), puzzle(s)
        for _ in range(3):
            s.run_matchmaker(quiet=True)  # ten minutes of demo time each
        s.run_matchmaker()  # and an hour
        s.sign_up("A", "sms", "Odile", born(34), "woman", {"number": "+447700900123", "code": code})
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
            s.sign_up("A", "sms", "Odile", born(30), "woman", {"number": "+447700900123",
                                                         "code": "000000" if sent["code"] != "000000" else "1"})

    def test_the_demo_form_is_the_id_check_and_verified_at_once(self):
        s = session()
        s.verify("A", "Odile", born(34), "woman")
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
        s.get_verified("A", document="FR-123", birthday=born(41), gender="nonbinary")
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

    def test_a_relisted_listing_keeps_what_is_its_own(self):
        """Its replacement keeps the person's choices (a hidden one for a detail not written yet included: hidden stays
        hidden), its agent's conversation, what they said and told it about themselves, and the questions answered."""
        s = session()
        by_text(s, "A")
        lid = live_listing(s, "A")
        old = s.slots["A"].listing(lid)
        old.choices["me:shoe size"] = HIDDEN  # not on the draft yet
        old.agent_conversation.append({"role": "user", "content": "hi"})
        old.said_before, old.about_me, old.about_me_hidden = ["earlier words"], [{"k": 1}], [{"k": 2}]
        old.asked.add(("also_offer", "x"))
        refuse = lambda self, person, listing, board: EntryResult(False, ["listing_schema"], ["a reason"])
        with mock.patch.object(Warden, "recheck_account", refuse):
            with self.assertRaises(DemoError):
                s.get_verified("A", document="FR-9")
        mine = s.slots["A"].listings[0]
        self.assertNotEqual(mine.id, lid)
        self.assertEqual(mine.choices.get("me:shoe size"), HIDDEN)
        self.assertEqual(mine.agent_conversation, [{"role": "user", "content": "hi"}])
        self.assertEqual((mine.said_before, mine.about_me, mine.about_me_hidden), (["earlier words"], [{"k": 1}], [{"k": 2}]))
        self.assertIn(("also_offer", "x"), mine.asked)

    def test_a_turn_running_on_a_relisted_listing_writes_only_to_its_own_conversation(self):
        """The replacement gets a copy of the conversation, cut where the running turn began: the old turn's entries
        never reach it, and what either turn appends or rolls back never touches the other's list."""
        s = session()
        by_text(s, "A")
        lid = live_listing(s, "A")
        old = s.slots["A"].listing(lid)
        old.agent_conversation.append({"role": "user", "content": "settled"})
        old.agent_busy, old.agent_turn_start = True, len(old.agent_conversation)  # a turn begins here
        old.agent_conversation.append({"role": "user", "content": "half done"})
        refuse = lambda self, person, listing, board: EntryResult(False, ["listing_schema"], ["a reason"])
        with mock.patch.object(Warden, "recheck_account", refuse):
            with self.assertRaises(DemoError):
                s.get_verified("A", document="FR-9")
        mine = s.slots["A"].listings[0]
        self.assertNotEqual(mine.id, lid)
        self.assertIsNot(mine.agent_conversation, old.agent_conversation)
        self.assertEqual(mine.agent_conversation, [{"role": "user", "content": "settled"}])
        self.assertFalse(mine.agent_busy)
        old.agent_conversation.append({"role": "assistant", "content": "late reply"})
        del old.agent_conversation[1:]  # the old turn's rollback
        self.assertEqual(mine.agent_conversation, [{"role": "user", "content": "settled"}])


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

    def test_nobody_is_read_at_a_change_before_they_joined(self):
        """Before a person's first listing they weren't on the board: the audit never reads them then as they are
        later (verified since, say), so an output claiming that change is checked against nobody."""
        from belong.leaks import _verified_then
        w, board = warden(), Marketboard()
        self.assertTrue(w.admit(person("bea"), replace(listing("bea-1"), owner_id="bea"), board).accepted)
        before = board.changes
        ada = person("ada", verified=True)
        self.assertTrue(w.admit(ada, replace(listing("ada-1"), owner_id="ada"), board).accepted)
        with self.assertRaises(KeyError):
            board.person_as_of("ada-1", before)
        self.assertEqual(board.person_as_of("ada-1", board.changes), ada)
        self.assertFalse(_verified_then(board, "ada-1", before))
        self.assertTrue(_verified_then(board, "ada-1", board.changes))


class Endpoints(unittest.TestCase):
    def test_the_door_has_its_actions_and_the_old_ones_are_gone(self):
        for name in ("sms_start", "sign_up", "get_verified", "verify"):  # the session's, for the account site's routes
            self.assertTrue(callable(getattr(DemoSession, name)), name)
        for gone in ("door_challenge", "client_sign_in"):
            self.assertNotIn(gone, server.ACTIONS)
            self.assertFalse(hasattr(DemoSession, gone), gone)
        self.assertFalse(hasattr(server, "ANONYMOUS"))  # the retired demo's sign-up from a phone's title screen
        self.assertFalse(hasattr(server, "CHAT_ACTIONS"))  # the old connector mockup's own session is gone
        self.assertFalse(hasattr(server, "CHANNEL_POSTS"))  # the message channel and its sign-up link are gone

    def test_kept_accounts_take_only_made_up_numbers(self):
        """While texts are simulated (the code shows on screen), a server that keeps accounts takes only numbers set aside
        for fiction (doors.MADE_UP_NUMBERS), for the code and for the sign-up, so nobody can put a real person's number
        on an account or ask whether it has one (TRUST.md #82)."""
        import secrets
        from belong.accounts import AccountStore
        from belong.demo import _Slot
        s = DemoSession(seed=7, people=0, real=True, agent=None, store=AccountStore(":memory:"),
                        account_key=secrets.token_bytes(32))
        self.addCleanup(s.store.close)
        self.assertTrue(s.doors.sms.made_up_only)
        real, made_up = "+447911123456", "+15550100"
        with s.lock:
            slot = s.new_slot_id()
            s.slots[slot] = _Slot(slot)
            with self.assertRaisesRegex(DemoError, "made-up number"):
                s.sms_start(slot, real)
            with self.assertRaisesRegex(DemoError, "made-up number"):
                s.sign_up(slot, "sms", "Bea", born(30), "woman", {"number": real, "code": "123456"})
            self.assertEqual(s.store.count(), 0)
            code = s.sms_start(slot, made_up)["code"]  # the control: a number set aside for fiction opens one
            s.sign_up(slot, "sms", "Bea", born(30), "woman", {"number": made_up, "code": code})
        self.assertEqual(s.store.count(), 1)

    def test_the_actions_open_an_account_through_the_door(self):
        s = session()
        sent = s.sms_start("B", "+447700900123")
        s.sign_up("B", "sms", "Ken", born(40), "man", {"number": "+447700900123", "code": sent["code"]})
        s.get_verified("B")
        self.assertTrue(s.slots["B"].person.verified)


if __name__ == "__main__":
    unittest.main()
