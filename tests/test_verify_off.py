"""Text messages and the ID check off (belong/switches.py; TRUST.md #122). Off is the default: unset, or anything but
BELONG_VERIFY=on, leaves them off, and then nothing asks for a phone number, opening an account asks for no identity document (a
public badge's proof may still be a photo of one: #157), nothing makes or
sends a code, nothing reaches Stripe Identity, and no phone, channel message, AI tool, match card, admin panel, presenter or trust
page shows a Verified mark or offers verification. Accounts open with the server's compute puzzle instead, under the
same caps on new accounts; badges are issued from accounts on Monthly; verified people only is never on; stored
verification is kept untouched. The rest of the suite runs with the switch on (tests/__init__.py); each test here turns
it off itself, and checks the same surface with it on where that is the contrast. No network."""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from belong import connected, doors, payments, server, stripe_api, stripe_fake, switches
from belong.accounts import AccountStore
from belong.demo import ISSUER_PLAN, DemoError, DemoSession, _Slot
from belong.leaks import leak_report
from belong.schema import BADGE, K_CROWD, SHOWN
from belong.warden import AI_NOTE, AI_NOTE_PLAIN, Clock
from tests.test_tiers_on_pages import CARD, CHANNEL_PAGE, PRIMARY, OnThePhone, go_live, node, state
from tests.helpers import born

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from build_site import build  # noqa: E402
WEB = ROOT / "belong" / "web"
_STORES = []


def tearDownModule():
    for store in _STORES:
        store.close()


def session(verify=False, store=False, people=60) -> DemoSession:
    kw = {}
    if store:
        kw = {"store": AccountStore(":memory:"), "account_key": secrets.token_bytes(32)}
        _STORES.append(kw["store"])
    s = DemoSession(seed=7, agent=None, people=people, matchmaker="rules", verify=verify,
                    wall=Clock("2026-11-18T09:00:00"), **kw)
    s.run_inline = True
    s.plan_numbers["pow_bits"] = 8
    return s


def puzzle_up(s: DemoSession, slot: str, name: str, age=34, gender="woman") -> None:
    """An account through the compute puzzle, the way every page opens one while text messages are off."""
    c = s.signup_puzzle(slot)
    s.sign_up(slot, "proof_of_work", name, born(age), gender, {"challenge": c["challenge"],
                                                         "counter": doors.solve(c["challenge"], c["bits"])})


def seat(s: DemoSession, slot: str = None) -> str:
    """A phone of its own: A or B, or with kept accounts a fresh seat."""
    if slot is None:
        slot = s.new_slot_id()
        s.slots[slot] = _Slot(slot)
    return slot


def kayakers(s: DemoSession, a: str = "A", b: str = "B") -> dict:
    """Two accounts through the compute puzzle, matched with each other: phone a's match."""
    puzzle_up(s, a, "Ines")
    go_live(s, a, "Ines")
    puzzle_up(s, b, "Noor")
    go_live(s, b, "Noor")
    s.run_matchmaker()
    return [i for l in s.phone_state(a)["listings"] for i in l["intros"]][0]


def has_verification(obj) -> list:
    """Every place in a phone's state (or anything sent from it) that speaks of verification."""
    text = json.dumps(obj)
    return [w for w in ('"id_verified"', '"verification_usd"', '"verified_only"', '"always_verified"',
                        '"staff_verified"', '"gender_stated"', '"Verified"', '"Not verified"')
            if w in text]


class TheSwitch(unittest.TestCase):
    def test_off_unless_exactly_on(self):
        self.assertFalse(switches.verify_on({}))
        for value in ("", "off", "1", "true", "yes", "enabled", "onn"):
            self.assertFalse(switches.verify_on({"BELONG_VERIFY": value}), value)
        for value in ("on", "ON", " On \n"):
            self.assertTrue(switches.verify_on({"BELONG_VERIFY": value}), value)

    def test_a_session_and_the_website_default_to_off(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("BELONG_VERIFY", None)
            s = DemoSession(seed=7, agent=None, people=30, matchmaker="rules")
            self.assertFalse(s.verify_on)
            self.assertEqual(s.sign_up_doors, ("proof_of_work",))
            with tempfile.TemporaryDirectory() as out:
                build(Path(out))
                signin = (Path(out) / "signin.html").read_text()
        self.assertNotIn('id="up-number"', signin)
        self.assertTrue(DemoSession(seed=7, agent=None, people=30, matchmaker="rules", verify=True).verify_on)

    def test_markers(self):
        text = "a<!--#verify-->B<!--#/verify--><!--#noverify-->C<!--#/noverify-->d /*#verify*/E/*#/verify*/f"
        self.assertEqual(switches.strip_verify(text, True), "aBd Ef")
        self.assertEqual(switches.strip_verify(text, False), "aCd f")


class SigningUp(unittest.TestCase):
    def test_an_account_opens_with_the_compute_puzzle_and_nothing_else(self):
        s = session()
        puzzle_up(s, "A", "Ines")
        person = s.slots["A"].person
        self.assertEqual((person.door, person.verified), ("proof_of_work", False))
        with self.assertRaises(DemoError):
            s.sms_start("B", "+447700900123")  # no code is made, nothing is sent
        with self.assertRaises(DemoError):
            s.sign_up("B", "sms", "Noor", born(30), "woman", {"number": "+447700900123", "code": "123456"})
        with self.assertRaises(DemoError):
            s.verify("B", "Noor", born(30), "woman")  # straight through the ID check
        self.assertIsNone(s.slots["B"].person)

    def test_one_puzzle_opens_one_account_and_an_unsolved_one_none(self):
        s = session()
        c = s.signup_puzzle("A")
        with self.assertRaises(DemoError):
            s.sign_up("A", "proof_of_work", "Ines", born(34), "woman", {"challenge": c["challenge"], "counter": "x"})
        proof = {"challenge": c["challenge"], "counter": doors.solve(c["challenge"], c["bits"])}
        s.sign_up("A", "proof_of_work", "Ines", born(34), "woman", proof)
        with self.assertRaises(DemoError):
            s.sign_up("B", "proof_of_work", "Noor", born(30), "woman", dict(proof))

    def test_with_the_switch_on_the_text_message_is_the_door_and_no_puzzle_is_handed_out(self):
        s = session(verify=True)
        with self.assertRaises(DemoError):
            s.signup_puzzle("A")
        c = s.doors.pow.challenge(s._real_now())
        with self.assertRaises(DemoError):
            s.sign_up("A", "proof_of_work", "Ines", born(34), "woman",
                      {"challenge": c["challenge"], "counter": doors.solve(c["challenge"], c["bits"])})

    def test_nothing_verifies_an_account_and_stored_verification_is_kept(self):
        s = session()
        puzzle_up(s, "A", "Ines")
        for via in ("payment", "monthly"):
            with self.assertRaises(DemoError):
                s.get_verified("A", via=via)
        s.subscribe("A")  # Monthly no longer includes an ID check to run
        self.assertEqual((s.slots["A"].plan, s.slots["A"].person.verified), ("monthly", False))
        # An account an earlier ID check verified keeps it, untouched; nothing shows it.
        from dataclasses import replace
        s.slots["A"].person = replace(s.slots["A"].person, verified=True)
        self.assertTrue(s.slots["A"].person.verified)
        self.assertEqual(has_verification(s.phone_state("A")), [])

    def test_staff_verification_is_refused_and_leaves_the_store_as_it_was(self):
        s = session(store=True)
        slot = seat(s)
        puzzle_up(s, slot, "Ines")
        account = s.account_of[slot]
        with self.assertRaises(DemoError):
            s.staff_verify(account)
        s.store.set_verification(account, True, "staff")  # as it was stored before the switch went off
        with self.assertRaises(DemoError):
            s.remove_verification(account)
        self.assertTrue(s.store.get(account)["verified"])


class VerifiedPeopleOnly(unittest.TestCase):
    def test_never_on_while_off_and_the_setting_is_kept_for_later(self):
        s = session()
        puzzle_up(s, "A", "Ines")
        s.slots["A"].settings["always_verified"] = True  # turned on before the switch went off
        s.set_settings("A", {"always_questions": True})  # a phone that no longer offers it
        self.assertTrue(s.slots["A"].settings["always_verified"])
        lid = s.new_listing("A")
        self.assertFalse(s.slots["A"].listing(lid).prefs["verified_only"])
        s.set_prefs("A", lid, {"verified_only": True})
        self.assertFalse(s.slots["A"].listing(lid).prefs["verified_only"])

    def test_no_seeded_listing_goes_on_the_board_with_it_while_off(self):
        off, on = session(people=300), session(verify=True, people=300)
        self.assertEqual([l.id for l in off.board.listings() if l.verified_only], [])
        self.assertTrue(any(l.verified_only for l in on.board.listings()))  # the seed asks for it; only off drops it
        # A synthetic person taken over keeps it off, and their phone says nothing of it.
        pid = next(l.owner for l in off.board.listings() if l.owner not in ("A", "B"))
        slot = off.take_over(pid)
        self.assertFalse(off.slots[slot].listings[0].prefs["verified_only"])
        self.assertEqual(has_verification(off.phone_state(slot)), [])

    def test_with_it_on_the_listing_may_ask_for_it(self):
        s = session(verify=True)
        s.verify("A", "Ines", born(34), "woman")
        lid = s.new_listing("A")
        s.set_prefs("A", lid, {"verified_only": True})
        self.assertTrue(s.slots["A"].listing(lid).prefs["verified_only"])


class WhatAPhoneIsSent(unittest.TestCase):
    def test_no_badge_no_fee_no_choice_and_the_warden_still_stamps_its_own(self):
        s = session()
        intro = kayakers(s)
        phone = s.phone_state("A")
        self.assertEqual(has_verification(phone), [])
        self.assertIs(phone["verify"], False)
        self.assertNotIn("verified", intro["view"])
        self.assertEqual(phone["prices"], {"monthly_usd": s.plan_numbers["monthly_price_usd"]})
        # Inside Belong nothing changed: the Warden's own view still carries the badge for whoever reads it there.
        sealed = s.intros[intro["intro_id"]]
        self.assertIn(sealed.a_view["verified"], BADGE.values())
        self.assertTrue(s.room_state()["leak_report"]["ok"], s.room_state()["leak_report"]["findings"])

    def test_receipts_leave_out_the_checks_of_verification_and_the_warden_keeps_them(self):
        s = session()
        kayakers(s)
        sent = [r["check"] for r in s.phone_state("A")["receipts"]]
        self.assertTrue(sent)
        self.assertEqual([c for c in sent if "verif" in c], [])
        self.assertTrue(any(r["check"] == "verified_badge" for r in s.slots["A"].receipts))
        on = session(verify=True)
        on.verify("A", "Ines", born(34), "woman")
        go_live(on, "A", "Ines")
        on.verify("B", "Noor", born(34), "woman")
        go_live(on, "B", "Noor")
        on.run_matchmaker()
        self.assertTrue(any(r["check"] == "verified_badge" for r in on.phone_state("A")["receipts"]))

    def test_the_wardens_refusal_of_a_claim_names_no_id_check(self):
        from belong.badges import badge_text_problems
        from belong.schema import name_problems, vouching_problems
        for problems in (vouching_problems("ID verified"), name_problems("verified"),
                         badge_text_problems("Official Belong", 40)):
            self.assertTrue(problems)
            self.assertNotIn("ID check", " ".join(problems))

    def test_with_it_on_the_phone_shows_them(self):
        s = session(verify=True)
        s.verify("A", "Ines", born(34), "woman")
        go_live(s, "A", "Ines")
        s.verify("B", "Noor", born(34), "woman")
        go_live(s, "B", "Noor")
        s.run_matchmaker()
        phone = s.phone_state("A")
        self.assertIs(phone["verify"], True)
        self.assertEqual(phone["intros"][0]["view"]["verified"], BADGE[True])
        self.assertIn("verification_usd", phone["prices"])


class TheAiTools(unittest.TestCase):
    def test_the_table_offers_no_verification(self):
        off = connected.table_for(False)
        self.assertNotIn("verif", json.dumps(off).lower())
        self.assertEqual({t["name"] for t in off}, {t["name"] for t in connected.TABLE})
        self.assertIs(connected.table_for(True), connected.TABLE)
        self.assertIn("verified_only", json.dumps(connected.TABLE))

    def test_replies_carry_none_and_the_warden_lets_them_out(self):
        s = session(store=True)
        a, b = seat(s), seat(s)
        kayakers(s, a, b)
        account = s.account_of[a]
        view = s.phone_state(a, effects=False)
        for tool, args in (("account", {}), ("matches", {}), ("settings", {}), ("listings", {})):
            reply = connected.project(tool, view, args)
            self.assertEqual(has_verification(reply), [], tool)
            self.assertIsNotNone(s.warden.exit_ai_reply(account, tool, view, reply), tool)
        self.assertEqual(connected.project("account", view, {})["note"], AI_NOTE_PLAIN)
        self.assertNotIn("ID check", AI_NOTE_PLAIN)
        self.assertIn("ID check", AI_NOTE)
        tools = connected.Tools(s, server.ACTIONS, "https://belong.example")
        self.assertNotIn("verif", json.dumps(tools.table).lower())

    def test_the_match_card_shows_only_the_wardens_verified(self):
        self.assertIn('if (m.verified === BADGE_WORDS[0])', CARD)  # nothing to show when a match carries none


class ByChannel(unittest.TestCase):
    def test_sign_up_through_the_channel_and_its_match_message_without_either(self):
        from tests.test_demo import fill
        from tests.test_channel import REN, REN_SAYS, YUKI_SAYS, inbox, link_in, reply_address, send
        from belong import channel as M
        s = session(people=300)
        puzzle_up(s, "A", "Yuki", 27, "woman")
        s.agent_message("A", YUKI_SAYS)
        s.submit("A", fill(s.slots["A"].draft))
        self.assertTrue(s.slots["A"].entry["accepted"])
        self.assertEqual(send(s, M.BELONG_ADDRESS, REN_SAYS), "signup")
        first = inbox(s)[-1]["body"]
        for word in ("text message", "ID check", "verified"):
            self.assertNotIn(word, first)
        token = link_in(s)
        with self.assertRaises(M.ChannelError):
            s.channel.sms_start(token, "+447700900123")
        s.channel.puzzle_for(token)
        c = s.signup_puzzle()
        slot = s.channel.signup(token, "Ren", born(29), "man",
                             proof={"challenge": c["challenge"], "counter": doors.solve(c["challenge"], c["bits"])})
        self.assertEqual(s.slots[slot].person.door, "proof_of_work")
        send(s, reply_address(s, REN, "l"), "start")
        s.run_matchmaker()
        intro_messages = [m for m in s.channel.audit_input()["messages"] if m["kind"] == "intro"]
        self.assertTrue(intro_messages)
        for m in intro_messages:
            self.assertNotIn(M.BADGE_LINE, m["body"])
        report = s.room_state()["leak_report"]
        self.assertTrue(report["ok"], report["findings"])

    def test_the_audit_finds_a_badge_in_a_channel_message_while_off(self):
        """Test the test: an intro message with a badge, read as sent while the ID check is off, is a finding."""
        from tests.test_channel import MatchesByChannel
        case = MatchesByChannel("test_the_intro_message_carries_the_badge_their_phone_shows")
        case.setUp()
        s = case.s
        data = s.channel.audit_input()
        good = next(m for m in data["messages"] if m["kind"] == "intro")

        def findings(badges):
            d = {**data, "badges": badges, "messages": data["messages"] + [{**good, "n": 999}]}
            report = leak_report(s.board, [i.to_dict() for i in s.intros.values()], [], [], [], s.connections, K_CROWD, 15, details_lists=s.outputs["details_in_use"], channel=d)
            return [f["detail"] for f in report["findings"] if f["audit"] == "A13"]
        self.assertEqual(findings(True), [])  # the control: its badge, while on
        self.assertTrue(any("while the ID check is off" in f for f in findings(False)))


class Payments(unittest.TestCase):
    def test_stripe_is_never_asked_for_an_id_check_and_monthly_still_works(self):
        s = session(store=True)
        fake = stripe_fake.FakeStripe()
        client = stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=fake, clock=lambda: 1_800_000_000)
        s.payments = payments.Payments(client, s.store, s)
        slot = seat(s)
        puzzle_up(s, slot, "Ines")
        account = s.account_of[slot]
        with self.assertRaises(payments.PayError):
            s.payments.start_verification(account, "https://belong.example", "/")
        with self.assertRaises(payments.PayError):
            s.payments.start_signup(secrets.token_urlsafe(32), {}, "https://belong.example", "/")
        out = s.payments.start_monthly(account, "https://belong.example", "/")
        self.assertIn("redirect", out)
        cs = list(fake.checkouts)[-1]
        fake.pay(cs)
        ref = s.store.payment_for_stripe(cs)["ref"]
        done = s.payments.confirm(ref, {account}, "https://belong.example", "/")
        self.assertEqual(done, {"done": "monthly"})  # no ID check started after it
        self.assertEqual(s.slots[slot].plan, "monthly")
        self.assertFalse(s.store.get(account)["verified"])
        self.assertEqual(getattr(fake, "identities", {}) or {}, {})
        self.assertIsNone(s.phone_state(slot)["pay"])


class Badges(unittest.TestCase):
    def test_monthly_stands_in_for_the_id_check(self):
        s = session(store=True)
        slot = seat(s)
        puzzle_up(s, slot, "Ines")
        account = s.account_of[slot]
        with self.assertRaises(DemoError) as e:
            s.badge_issuer(account)
        self.assertEqual(str(e.exception), ISSUER_PLAN)
        s.subscribe(slot)
        s.persist_accounts()
        with self.assertRaises(DemoError) as e:
            s.badge_issuer(account)  # Monthly, but no way back in yet
        self.assertIn("passkey", str(e.exception))


class AdminPanel(unittest.TestCase):
    def test_no_numbers_counts_or_doors_of_theirs(self):
        state = server.without_verify({"numbers": {"pow_bits": 20, "verification_fee_usd": 3, "sms_code_minutes": 10},
                                       "ranges": {"pow_bits": {}, "id_check_tries": {}},
                                       "counts": {"accounts": 2, "by_door": {"sms": 1, "id_check": 1, "proof_of_work": 0},
                                                  "verified": 1, "not_verified": 1, "by_plan": {}},
                                       "payments": {"fees_paid": 1, "monthly_live": 2}})
        self.assertEqual(state["numbers"], {"pow_bits": 20})
        self.assertEqual(state["ranges"], {"pow_bits": {}})
        self.assertEqual(state["counts"], {"accounts": 2, "by_door": {"proof_of_work": 0}, "by_plan": {}})
        self.assertEqual(state["payments"], {"monthly_live": 2})
        self.assertIs(state["verify"], False)
        with mock.patch.object(server.SESSION, "verify_on", False):
            live = server.admin_state()
        self.assertNotIn("verification_fee_usd", live["numbers"])
        self.assertNotIn("verified", live["counts"])

    def test_a_persons_card_is_sent_without_verification(self):
        card = {"username": "ines_k", "door": "Compute puzzle", "verified": True, "verified_by": "staff",
                "facts": "Checked", "gender_facts": "Checked", "plan": "Free"}
        with mock.patch.object(server.SESSION, "verify_on", False):
            self.assertEqual(server.staff_card(server.SESSION, card),
                             {"username": "ines_k", "door": "Compute puzzle", "plan": "Free"})
        with mock.patch.object(server.SESSION, "verify_on", True):
            self.assertEqual(server.staff_card(server.SESSION, card), card)

    def test_the_admin_page_and_script(self):
        page = (WEB / "admin.html").read_text()
        self.assertNotIn("ID check", switches.strip_verify(page, False))
        self.assertIn("the ID check and text messages are simulated", switches.strip_verify(page, True))
        self.assertNotIn("verify it by hand", switches.strip_verify(page, False))
        self.assertIn("verify it by hand", switches.strip_verify(page, True))
        script = (WEB / "admin.js").read_text()
        self.assertIn("if (!verifyShown) {", script)
        self.assertIn('rows.filter(([name]) => name in state.numbers)', script)


class Routes(unittest.TestCase):
    """Every route that only text messages and the ID check need answers 404 while they are off, as an unknown route
    does; the compute puzzle's own routes answer only then."""

    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.env = mock.patch.dict(os.environ, {"BELONG_PASSWORD": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_routes_off_and_on(self):
        unknown = self.call("/api/no_such_action", {"slot": "A"})[0]
        self.assertEqual(unknown, 404)
        off_only = [("/api/signup_puzzle", {"slot": "A"}), ("/api/channel/puzzle", {"token": "x"})]
        on_only = [("/api/sms_start", {"slot": "A", "number": "+447700900123"}),
                   ("/api/verify", {"slot": "A", "name": "Ines", "birthday": born(34), "gender": "woman"}),
                   ("/api/get_verified", {"slot": "A"}), ("/api/pay_gender", {"slot": "A", "gender": "woman"}),
                   ("/api/channel/sms", {"token": "x", "number": "+447700900123"}),
                   ("/oauth/flow/sms_start", {"request": "x", "number": "+447700900123"}),
                   ("/staff/api/people/verify", {"username": "x", "confirm": True}),
                   ("/staff/api/people/unverify", {"username": "x", "confirm": True})]
        with mock.patch.object(server.SESSION, "verify_on", False), mock.patch.object(server.APP, "verify_on", False):
            for path, body in on_only:
                self.assertEqual(self.call(path, body)[0], 404, path)
            status, text = self.call("/api/signup_puzzle", {"slot": "A"})
            self.assertEqual(status, 200, text)
            self.assertRegex(json.loads(text)["puzzle"]["challenge"], r"^b1\.")
            demo = json.loads(self.call("/api/demo")[1])
            self.assertIs(demo["verify"], False)
            trust = self.call("/demo/trust")[1]
            for words in ("Getting verified is optional", "verified people only", "a code by text message"):
                self.assertNotIn(words, trust)
            self.assertNotRegex(trust, r"(<!--|/\*)#/?(no)?verify")
            self.assertNotIn("verify it by hand", self.call("/demo/admin")[1])
        with mock.patch.object(server.SESSION, "verify_on", True), mock.patch.object(server.APP, "verify_on", True):
            for path, body in off_only:
                self.assertEqual(self.call(path, body)[0], 404, path)
            self.assertNotEqual(self.call("/api/sms_start", {"slot": "A", "number": "+447700900123"})[0], 404)
            self.assertIn("Getting verified is optional", self.call("/demo/trust")[1])

    def test_the_ai_sign_in_page_asks_no_number(self):
        page = (WEB / "authorize.html").read_text()
        off, on = switches.strip_verify(page, False), switches.strip_verify(page, True)
        self.assertNotIn('id="number"', off)
        self.assertIn(">Create account</button>", off)
        self.assertIn('id="number"', on)
        self.assertIn(">Send code</button>", on)
        script = (WEB / "authorize.js").read_text()
        self.assertIn('step("puzzle")', script)


class OnThePhoneOff(OnThePhone):
    """The phone with the switch off: no number at sign-up (Create account solves the puzzle), no Get verified, no
    Verified or Not verified, no verified people only."""

    STUB = OnThePhone.STUB.replace("confirm: () => true,",
                                   "confirm: () => true, crypto: require('crypto').webcrypto, TextEncoder,")

    def test_sign_up_asks_no_number_and_solves_the_puzzle(self):
        s = session()
        st = state(s)
        self.assertIs(st["phones"]["A"]["verify"], False)
        answer = {**st, "puzzle": {"challenge": "b1." + "0" * 32 + ".4.20261118T091000Z." + "0" * 64, "bits": 4}}
        out = self.phone(st, """
local.A.signin = true; Object.assign(local.A.form, { name: "Ines", birthday: "1992-04-07", gender: "woman" }); renderPhone("A");
var out = phone("A");
await createAccount("A");""", answer)
        page = out["out"]
        self.assertNotIn('id="number-A"', page)
        self.assertNotIn("Get verified", page)
        self.assertNotIn("text message", page)
        self.assertEqual(PRIMARY.findall(page), ["Create account"])
        urls = [u for u, _ in out["calls"]]
        self.assertEqual(urls, ["/api/signup_puzzle", "/api/sign_up"])
        sent = out["calls"][1][1]
        self.assertEqual((sent["door"], sent["proof"]["challenge"]), ("proof_of_work", answer["puzzle"]["challenge"]))
        import hashlib
        digest = hashlib.sha256(f"{sent['proof']['challenge']}:{sent['proof']['counter']}".encode()).digest()
        self.assertGreaterEqual(doors.zero_bits(digest), 4)

    def test_plan_profile_settings_gear_and_matches_show_none_of_it(self):
        s = session()
        intro = kayakers(s)
        st = state(s)
        lid = s.slots["A"].listings[0].id
        out = self.phone(st, f"""
var out = [];
for (const v of ["plan", "me", "settings"]) {{ menuGo("A", v); out.push(phone("A")); }}
go("A", "belong"); out.push(phone("A"));
toggleGear("A", "{lid}"); out.push(phone("A"));""")
        for page in out["out"]:
            for words in ("Verified", "Not verified", "Get verified", "ID check", "verified people only",
                          "Verified people only", "Verification included"):
                self.assertNotIn(words, page)
        self.assertIn("Noor", out["out"][3])  # the match is there, without a badge


class OnTheChannelPage(unittest.TestCase):
    def test_the_sign_up_link_page_offers_neither(self):
        block = re.findall(r"<script>(.*?)</script>", CHANNEL_PAGE, flags=re.S)[0]
        st = re.search(r"\nlet signupWay = .*?;\n", CHANNEL_PAGE).group(0)
        form = CHANNEL_PAGE[CHANNEL_PAGE.index("function idcheckHtml() {"):CHANNEL_PAGE.index("// What's typed on the sign-up page so far")]
        out = node(block + "\nlet idcheck = null, box = null;" + st + form + """
idcheck = "t"; box = { verify: false, prices: {} }; const off = idcheckHtml();
box = { verify: true, prices: { verification_usd: 3 } }; const on = idcheckHtml();
process.stdout.write(JSON.stringify([off, on]));""")
        off, on = out
        for words in ("Text message", "Get verified", 'id="id-number"', "verified"):
            self.assertNotIn(words, off)
        self.assertIn(">Create account</button>", off)
        self.assertIn('data-way="verified">Get verified</button>', on)


class TheAttestation(unittest.TestCase):
    def test_the_published_policy_says_what_is_in_force(self):
        from belong import attest
        off = attest.attestation("n")["policy"]
        text = json.dumps({"accounts": off["accounts"], "actions": off["person_tools"]["actions"]}).lower()
        self.assertNotIn("text message code, checked", text)
        self.assertNotIn("after the id check", text)
        self.assertNotIn("verify by hand", text)
        self.assertIn("compute puzzle", off["accounts"]["doors"][0])
        on = attest.attestation("n", verify=True)["policy"]
        self.assertIn("text message", on["accounts"]["doors"][0])
        self.assertIn("verify by hand", on["person_tools"]["actions"])
        self.assertNotEqual(attest.measurements()["policy"], attest.measurements(verify=True)["policy"])


class Pages(unittest.TestCase):
    def test_the_trust_page_promises_no_id_check_while_off(self):
        page = (WEB / "trust.html").read_text()
        off, on = switches.strip_verify(page, False), switches.strip_verify(page, True)
        for words in ("Getting verified is optional", "A listing can ask for verified people only",
                      "Only a Verified account", "Every match shows whether the other person is verified",
                      "a code to a phone number", "Verified by hand"):
            self.assertNotIn(words, off)
            self.assertIn(words, on)
        self.assertIn("Opening an account never asks for a phone number or an identity document", off)
        self.assertNotIn("Opening an account never asks for a phone number or an identity document", on)
        self.assertNotIn("Belong never asks for a phone number or an identity document", off)  # badges take an ID photo

    def test_the_inspector_and_presenter_say_nothing_of_it_while_off(self):
        inspector = (WEB / "index.html").read_text()
        self.assertIn("const verifyShown = () => !(DEMO && DEMO.verify === false);", inspector)
        page = (WEB / "demo.html").read_text()
        self.assertIn('const off = S.room && S.room.verify === false;', page)
        self.assertIn('${off ? "" : `${a.verified ? "Verified"', page)
        self.assertIn("verifyShown() && p.verified_only", inspector)
        self.assertIn('!off && a.verified_only ? " · verified people only"', page)
        s = session()
        self.assertIs(s.room_state()["verify"], False)
        kayakers(s)
        accounts = [r["account"] for r in s.room_state()["inside"]]
        self.assertTrue(accounts)
        for a in accounts:
            self.assertEqual(set(a), {"door", "plan"})
        on = session(verify=True)
        on.verify("A", "Ines", born(34), "woman")
        go_live(on, "A", "Ines")
        self.assertIn("verified_only", on.room_state()["inside"][0]["account"])

    def test_the_website_off_and_on(self):
        with tempfile.TemporaryDirectory() as d:
            off, on = Path(d) / "off", Path(d) / "on"
            build(off, verify=False)
            build(on, verify=True)
            read = lambda root: {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*")
                                 if p.suffix in (".html", ".md", ".txt")}
            off_pages, on_pages = read(off), read(on)
        for name, text in off_pages.items():
            self.assertNotRegex(text, r"#/?(no)?verify", name)
            for words in ("Get verified", "ID check", "Verified account", "verified or not", "verified people only",
                          'id="up-number"', "phone number or code", "text you a code", "SMS"):
                self.assertNotIn(words, text, (name, words))
        self.assertIn('id="up-number"', on_pages["signin.html"])
        # The account page, on the website: its Get verified only in the build with the ID check on.
        self.assertIn("Get verified", on_pages["account.html"])
        self.assertNotIn("Get verified", off_pages["account.html"])
        self.assertIn("verified or not", on_pages["use.md"])
        # Email is no longer a way to use Belong (owner, 2026-11-19): neither state offers it.
        for pages in (on_pages, off_pages):
            self.assertNotIn("Email or SMS", pages["use.html"])
            self.assertNotIn("<h2>Email</h2>", pages["use.html"])


if __name__ == "__main__":
    unittest.main()
