"""Belong staff's person tools (belong/admin_people.py, the person routes in belong/server.py, DemoSession.admin_person,
staff_verify, remove_verification, set_own_limit; SPEC §2, "Plans and the admin panel"; TRUST.md #103 to #106). Sessions
over stores in memory (or a temporary file, for a restart), rules only, no network beyond loopback."""
from __future__ import annotations

import inspect
import json
import os
import re
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from belong import accounts, admin_people, leaks, plans, server
from belong.accounts import AccountStore
from belong.demo import DemoError, DemoSession, _Slot
from belong.schema import SHOWN
from belong.warden import ADMIN_PERSON_KEYS, admin_person_problems

from tests.test_signin import Browser

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "staff-" + "x" * 20


def session(store=None, key=None):
    store = store or AccountStore(":memory:")
    s = DemoSession(seed=5, agent=None, people=30, matchmaker="rules", store=store,
                    account_key=key or secrets.token_bytes(32))
    s.run_inline = True
    return s


def opened(s, name="Odile", username=None, age=34):
    """An account through the text-message door, seated on a slot of its own: the slot."""
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    number = f"+1{200 + secrets.randbelow(800)}55501{secrets.randbelow(100):02d}"
    code = s.sms_start(slot, number, asker="pre:test")["code"]
    s.sign_up(slot, "sms", name, age, "woman", {"number": number, "code": code}, asker="pre:test",
              username=username or "qz7_" + "".join(secrets.choice("ghjkmnpqrstvwxyz") for _ in range(10)))
    return slot


def listed(s, slot, name, verified_only=False):
    lid = s.new_listing(slot)
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "Portugal", "city": "Braga", "seeking": "a bell ringing partner",
             "offering": "a bell ringing partner"}.items()]
    s.submit(slot, {"intent_text": "Looking for someone to ring the church bells with on Sundays.",
                    "exactness": 0.6, "fields": rows}, lid)
    if verified_only:
        s.set_prefs(slot, lid, {"verified_only": True})
    return lid


class Plans(unittest.TestCase):
    def test_own_allowance_on_free_only(self):
        n = plans.defaults()
        self.assertEqual(plans.daily_tokens(n, "free", 20_000), 20_000)
        self.assertEqual(plans.daily_tokens(n, "free", 0), 0)
        self.assertEqual(plans.daily_tokens(n, "free", None), n["free_tokens_per_day"])
        self.assertEqual(plans.daily_tokens(n, "monthly", 5), n["monthly_tokens_per_day"])  # Monthly keeps its cap
        self.assertEqual(plans.daily_tokens(n, "free", True), n["free_tokens_per_day"])  # never a bool
        self.assertEqual(plans.warn_at(n, "free", 1000), 900)
        self.assertEqual(plans.notice("free", "paused", 0), plans.NOTICE[("free", "held")])
        self.assertNotIn("tomorrow", plans.NOTICE[("free", "held")])
        self.assertNotIn("Monthly", plans.NOTICE[("free", "held")])


class Gate(unittest.TestCase):
    """admin_people.Staff and configured: the password, sessions, failures and caps, in memory."""

    def test_off_without_admin_password(self):
        self.assertIsNone(admin_people.configured({}))
        self.assertIsNone(admin_people.configured({"BELONG_ADMIN_PASSWORD": "short-one"}))
        self.assertIsNone(admin_people.configured({"BELONG_ADMIN_PASSWORD": PASSWORD, "BELONG_PASSWORD": PASSWORD}))
        self.assertEqual(admin_people.configured({"BELONG_ADMIN_PASSWORD": PASSWORD}), PASSWORD)
        for env in ({}, {"BELONG_ADMIN_PASSWORD": "qzv8"}):
            self.assertNotIn(env.get("BELONG_ADMIN_PASSWORD", "-"), admin_people.why_off(env))  # never the value

    def test_password_compare_is_length_blind(self):
        staff = admin_people.Staff()
        self.assertTrue(staff.password_ok(PASSWORD, PASSWORD))
        for wrong in ("", "s", PASSWORD[:-1], PASSWORD + "x", None, 7):
            self.assertFalse(staff.password_ok(wrong, PASSWORD))
        source = inspect.getsource(admin_people.Staff.password_ok)
        self.assertIn("hmac.compare_digest(mac(given), mac(password))", source)  # equal-length digests compared

    def test_failures_lock_out(self):
        staff = admin_people.Staff()
        for _ in range(admin_people.FAILS_PER_ADDRESS):
            with self.assertRaises(admin_people.Refused) as e:
                staff.sign_in("wrong", PASSWORD, "203.0.113.5")
            self.assertEqual(e.exception.code, 401)
        with self.assertRaises(admin_people.Refused) as e:  # even with the right password
            staff.sign_in(PASSWORD, PASSWORD, "203.0.113.5")
        self.assertEqual(e.exception.code, 429)
        self.assertTrue(staff.sign_in(PASSWORD, PASSWORD, "203.0.113.6"))  # another address
        with self.assertRaises(admin_people.Refused):  # IPv6 by its /64
            for _ in range(admin_people.FAILS_PER_ADDRESS + 1):
                staff.sign_in("wrong", PASSWORD, f"2001:db8::{secrets.randbelow(9000) + 1}")
        many = admin_people.Staff()
        for n in range(admin_people.FAILS_ALL):
            with self.assertRaises(admin_people.Refused):
                many.sign_in("wrong", PASSWORD, f"198.51.100.{n}")
        with self.assertRaises(admin_people.Refused) as e:
            many.sign_in(PASSWORD, PASSWORD, "192.0.2.1")
        self.assertEqual(str(e.exception), admin_people.PAUSED_FOR_ALL)

    def test_fifth_session_refused(self):
        staff = admin_people.Staff()
        tokens = [staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1") for _ in range(admin_people.MAX_SESSIONS)]
        with self.assertRaises(admin_people.Refused) as e:
            staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1")
        self.assertEqual(str(e.exception), admin_people.TOO_MANY_SESSIONS)
        self.assertTrue(all(staff.session(t) for t in tokens))  # nobody was pushed out
        staff.sign_out(tokens[0])
        self.assertIsNone(staff.session(tokens[0]))
        self.assertTrue(staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1"))

    def test_session_expires_and_dies_on_restart(self):
        now = [1000.0]
        staff = admin_people.Staff(clock=lambda: now[0])
        token = staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1")
        now[0] += admin_people.SESSION_IDLE - 1
        self.assertTrue(staff.session(token))
        now[0] += admin_people.SESSION_IDLE
        self.assertIsNone(staff.session(token))  # idle too long
        token = staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1")
        for _ in range(admin_people.SESSION_MAX // (admin_people.SESSION_IDLE - 60) + 1):
            now[0] += admin_people.SESSION_IDLE - 60
            staff.session(token)
        self.assertIsNone(staff.session(token))  # 8 hours at most
        token = staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1")
        self.assertIsNone(admin_people.Staff().session(token))  # a restart ends every session
        self.assertNotIn(token, json.dumps(list(staff._sessions)))  # only its hash is kept

    def test_rate_limits_and_daily_caps(self):
        now, day = [0.0], ["2026-11-18"]
        staff = admin_people.Staff(clock=lambda: now[0], today=lambda: day[0])
        sid = staff.session(staff.sign_in(PASSWORD, PASSWORD, "127.0.0.1"))
        for _ in range(30):
            staff.allow(sid, "search")
        with self.assertRaises(admin_people.Refused):
            staff.allow(sid, "search")  # 30 a minute
        now[0] += 61
        staff.allow(sid, "search")
        caps = admin_people.Staff(clock=lambda: now[0], today=lambda: day[0])
        opened_ = 0
        for _ in range(admin_people.PER_DAY["open"] // 120 + 1):
            sid = caps.session(caps.sign_in(PASSWORD, PASSWORD, "127.0.0.1"))
            for _ in range(120):
                try:
                    caps.allow(sid, "open")
                    opened_ += 1
                except admin_people.Refused:
                    break
            caps._sessions.clear()  # a new session each round: the daily cap is across all of them
        self.assertEqual(opened_, admin_people.PER_DAY["open"])  # across all sessions
        day[0] = "2026-11-19"
        sid = caps.session(caps.sign_in(PASSWORD, PASSWORD, "127.0.0.1"))
        caps.allow(sid, "open")  # a new day


class Tools(unittest.TestCase):
    """The session's side: the card, verifying by hand and removing it, the own allowance."""

    def setUp(self):
        self.s = session()

    def tearDown(self):
        self.s.store.close()

    def test_search_is_partial_case_insensitive_and_capped(self):
        for n in range(23):
            self.s.store.create({"first_name": "Ana", "age_band": "30-34", "gender": "woman", "door": "sms",
                                 "verified": False, "plan": "free", "settings": {}, "front": "app"},
                                "2026-11-18T09:00:00Z", f"Robin_{n:02d}")
        self.s.store.create({"first_name": "Ana", "age_band": "30-34", "gender": "woman", "door": "sms",
                             "verified": False, "plan": "free", "settings": {}, "front": "app"},
                            "2026-11-18T09:00:00Z", "robinXmas")
        out = admin_people.search(self.s, "ROBIN")
        self.assertEqual(len(out["usernames"]), 20)
        self.assertTrue(out["more"])
        self.assertEqual(admin_people.search(self.s, "n_2")["usernames"], ["Robin_20", "Robin_21", "Robin_22"])
        self.assertEqual(admin_people.search(self.s, "n_")["usernames"][:1], ["Robin_00"])
        self.assertNotIn("robinXmas", admin_people.search(self.s, "n_")["usernames"])  # _ is never a wildcard
        for bad in ("r", "", "robin%", "a" * 21, None, ["ro"]):
            with self.assertRaises(admin_people.Refused):
                admin_people.search(self.s, bad)

    def test_search_text_never_in_a_receipt(self):
        start = len(self.s.warden.receipts)
        opened(self.s, username="Quimby_77")
        admin_people.search(self.s, "imby_7")
        admin_people.open_card(self.s, "quimby_77")
        new = [r.to_dict() for r in self.s.warden.receipts[start:]]
        self.assertIn("admin_people_search", [r["check"] for r in new])
        self.assertIn("admin_people_open", [r["check"] for r in new])
        blob = json.dumps(new + self.s.events).lower()
        self.assertNotIn("imby", blob)

    def test_the_card_has_exactly_its_fields(self):
        slot = opened(self.s, name="Odile", username="Odile_9")
        st = self.s.slots[slot]
        self.s.set_email(slot, "odile@example.com")
        card = admin_people.open_card(self.s, "odile_9")
        self.assertEqual(set(card), set(ADMIN_PERSON_KEYS))
        self.assertEqual(card["username"], "Odile_9")
        self.assertEqual((card["door"], card["plan"], card["verified"], card["facts"]),
                         ("Text message", "free", False, "stated"))
        blob = json.dumps(card)
        for never in (self.s.account_of[slot], st.person_id, "example.com", st.door_key or "-"):
            self.assertNotIn(never, blob)
        self.assertEqual(admin_person_problems({**card, "email": "x@example.com"}), ["not exactly the card's fields"])
        self.assertTrue(admin_person_problems({**card, "first_name": "call +1 555 0100 222"}))
        self.assertIsNone(self.s.warden.exit_admin_person({**card, "listings": []}))
        # Unseated: read from the row.
        aid = self.s.store.create({"first_name": "Bea", "age_band": "40-49", "gender": "man", "door": "id_check",
                                   "verified": True, "plan": "monthly", "settings": {}, "front": "app"},
                                  "2026-11-18T09:00:00Z", "Bea_40")
        card = admin_people.open_card(self.s, "BEA_40")
        self.assertEqual((card["door"], card["verified_by"], card["daily_limit"]["applies"]), ("ID check", "id_check",
                                                                                                 False))
        self.assertTrue(aid)

    def test_a_phone_cant_verify_as_staff(self):
        slot = opened(self.s)
        for via in ("staff", "STAFF", None, ""):
            with self.assertRaises(DemoError):
                self.s.get_verified(slot, via)
        self.assertFalse(self.s.slots[slot].person.verified)
        tools = ("staff_verify", "remove_verification", "set_own_limit", "admin_person", "_staff")
        for table in (server.ACTIONS,):
            for name, fn in table.items():
                src = inspect.getsource(fn)
                self.assertFalse(any(t in src for t in tools), name)
        self.assertFalse(set(server.CHAT_ACTIONS) - set(server.ACTIONS))  # the connector reaches only these
        src = inspect.getsource(server.ACTIONS["get_verified"])
        self.assertIn('b.get("via")', src)
        self.assertEqual(DemoSession.VERIFY_VIA, ("payment", "monthly"))

    def test_staff_verify_matches_see_verified_and_listings_are_rechecked(self):
        a, b = opened(self.s, "Odile"), opened(self.s, "Mia")
        listed(self.s, a, "Odile")
        listed(self.s, b, "Mia")
        self.s.run_matchmaker()
        mine = self.s.slots[a].listings[0].id
        intro = next(i for i in self.s.intros.values() if mine in (i.person_a, i.person_b))
        # The view of Odile's listing, which her match sees.
        view_of_a = lambda: (lambda i: i.b_view if i.person_a == mine else i.a_view)(self.s.intros[intro.intro_id])
        self.assertEqual(view_of_a()["verified"], "Not verified")
        start = len(self.s.warden.receipts)
        aid = self.s.account_of[a]
        self.assertEqual(self.s.staff_verify(aid), "Verified.")
        checks = [(r.check, r.result) for r in self.s.warden.receipts[start:]]
        self.assertIn(("account_verified", "pass"), checks)
        self.assertIn(("update_rate_limit", "pass"), checks)  # re-checked past the daily update limit
        self.assertEqual(view_of_a()["verified"], "Verified")  # the same badge as after the ID check
        self.assertEqual(self.s.slots[a].verified_by, "staff")
        self.assertEqual(self.s.store.get(aid)["verified_by"], "staff")
        self.assertNotIn("verified_by", json.dumps([vars(p) for p in [self.s.board.person_of(self.s.slots[a].person_id)]]))
        self.assertEqual(self.s.slots[a].main_chat[-1]["text"], f"Belong staff verified your account on "
                                                                f"{self.s._day_words()}.")
        self.assertIn("account_verified", [r["check"] for r in self.s.slots[a].receipts])
        self.assertEqual(self.s.slots[a].person.age_band, "30-34")  # stated facts become checked, unchanged
        with self.assertRaises(DemoError):
            self.s.staff_verify(aid)  # already verified (by Belong staff)
        # Removing it: matches see "Not verified" again, the board says so, and the person is told.
        self.assertEqual(self.s.remove_verification(aid), "Verification removed.")
        self.assertEqual(view_of_a()["verified"], "Not verified")
        self.assertFalse(self.s.board.person_of(self.s.slots[a].person_id).verified)
        self.assertEqual(self.s.slots[a].receipts[-1]["check"], "verification_removed_by_staff")
        self.assertIn("removed your account's verification", self.s.slots[a].main_chat[-1]["text"])
        self.assertIsNone(self.s.store.get(aid)["verified_by"])
        self.assertTrue(self.s._leak_report()["ok"], self.s._leak_report()["findings"])

    def test_the_public_log_shows_the_same_trace_either_way(self):
        # Verified by hand or by the ID check: the same receipts in the same order, how only inside a commitment.
        def trace(by_staff):
            s = session()
            a, b = opened(s, "Odile"), opened(s, "Mia")
            listed(s, a, "Odile")
            listed(s, b, "Mia")
            s.run_matchmaker()
            start = len(s.warden.receipts)
            if by_staff:
                s.staff_verify(s.account_of[a])
            else:
                s.get_verified(a, "payment")
            out = [(r.check, r.result) for r in s.warden.receipts[start:]]
            s.store.close()
            return out
        self.assertEqual(trace(True), trace(False))
        self.assertIn(("account_verified", "pass"), trace(True))

    def test_unverify_breaks_a_verified_only_connection_at_the_yes(self):
        a, b = opened(self.s, "Odile"), opened(self.s, "Mia")
        aid = self.s.account_of[a]
        self.s.staff_verify(aid)
        self.s.staff_verify(self.s.account_of[b])
        la, lb = listed(self.s, a, "Odile"), listed(self.s, b, "Mia", verified_only=True)
        self.s.run_matchmaker()
        intro = next((i for i in self.s.intros.values() if {i.person_a, i.person_b} == {la, lb}), None)
        self.assertIsNotNone(intro)
        self.s.remove_verification(aid)
        self.s.decide(a, intro.intro_id, True)
        self.s.decide(b, intro.intro_id, True)
        self.assertNotIn(frozenset({la, lb}), self.s.connections)

    def test_unverify_id_check_needs_confirming(self):
        slot = opened(self.s)
        aid = self.s.account_of[slot]
        self.s.get_verified(slot, "payment")
        self.assertEqual(self.s.slots[slot].verified_by, "id_check")
        with self.assertRaises(DemoError) as e:
            self.s.remove_verification(aid)
        self.assertIn("passed the ID check", str(e.exception))
        self.assertTrue(self.s.slots[slot].person.verified)
        self.s.remove_verification(aid, id_check_confirmed=True)
        self.assertFalse(self.s.slots[slot].person.verified)
        self.assertTrue(self.s.slots[slot].id_key)  # the document stays bound to this account
        # Opened through the ID check itself: never removed (the Warden lets such an account in only verified).
        vslot = self.s.new_slot_id()
        self.s.slots[vslot] = _Slot(vslot)
        self.s.verify(vslot, "Ines", 41, "woman", username="Ines_41")
        with self.assertRaises(DemoError):
            self.s.remove_verification(self.s.account_of[vslot], id_check_confirmed=True)
        self.assertTrue(self.s.slots[vslot].person.verified)

    def test_unseated_account_gets_its_receipt_on_sign_in(self):
        aid = self.s.store.create({"first_name": "Zuri", "age_band": "25-29", "gender": "woman", "door": "sms",
                                   "verified": False, "plan": "free", "settings": {}, "front": "app"},
                                  "2026-11-18T09:00:00Z", "Zuri_25")
        self.s.staff_verify(aid)
        self.s.set_own_limit(aid, 12_000)
        row = self.s.store.get(aid)
        self.assertEqual((row["verified"], row["verified_by"], row["daily_tokens"]), (1, "staff", 12_000))
        slot = self.s.seat(aid)
        st = self.s.slots[slot]
        self.assertEqual([r["check"] for r in st.receipts], ["account_verified", "daily_limit_set_by_staff"])
        self.assertIn("Belong staff verified your account", st.main_chat[-2]["text"])
        self.assertEqual((st.person.verified, st.verified_by, st.own_tokens), (True, "staff", 12_000))
        self.assertEqual(self.s.store.take_notices(aid), [])  # handed over once

    def test_persist_never_overwrites_an_admin_change(self):
        slot = opened(self.s, "Odile")
        aid = self.s.account_of[slot]
        self.s.set_own_limit(aid, 4_000)
        self.s.staff_verify(aid)
        self.s.update_profile(slot, "Odette")
        self.s.persist_accounts()
        row = self.s.store.get(aid)
        self.assertEqual((row["first_name"], row["daily_tokens"], row["verified_by"]), ("Odette", 4_000, "staff"))

    def test_own_limit_drives_notice_and_pause(self):
        slot = opened(self.s)
        st, aid = self.s.slots[slot], self.s.account_of[slot]
        self.s.set_own_limit(aid, 1_000)
        chat = []
        self.s._charge(st, 900, chat)
        self.assertEqual([m["plan_notice"] for m in chat], ["warn"])  # 90% of their own number
        self.s._charge(st, 100, chat)
        self.assertEqual(chat[-1]["plan_notice"], "paused")
        self.assertTrue(self.s._paused(st))
        usage = self.s.phone_state(slot)["usage"]
        self.assertEqual((usage["allowance"], usage["own_limit"]), (1_000, True))
        self.s.set_own_limit(aid, None)
        self.assertFalse(self.s._paused(st))
        self.assertFalse(self.s.phone_state(slot)["usage"]["own_limit"])
        with self.assertRaises(DemoError):
            self.s.set_own_limit(aid, -1)
        with self.assertRaises(DemoError):
            self.s.set_own_limit(aid, True)

    def test_zero_pauses_with_its_own_words(self):
        slot = opened(self.s)
        st = self.s.slots[slot]
        self.s.set_own_limit(self.s.account_of[slot], 0)
        held = st.main_chat[-1]
        self.assertEqual((held["text"], held["plan_notice"]), (plans.NOTICE[("free", "held")], "held"))
        self.assertNotIn("subscribe", held)
        with self.assertRaises(DemoError) as e:
            self.s._hold_if_paused(st)
        self.assertEqual(str(e.exception), plans.NOTICE[("free", "held")])

    def test_monthly_ignores_it(self):
        slot = opened(self.s)
        st = self.s.slots[slot]
        self.s.subscribe(slot)
        self.s.set_own_limit(self.s.account_of[slot], 0)
        self.assertFalse(self.s._paused(st))
        self.assertFalse(self.s.admin_person(self.s.account_of[slot])["daily_limit"]["applies"])
        self.s.end_plan(slot)
        self.assertTrue(self.s._paused(st))

    def test_own_limit_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path, key = Path(d) / "belong.db", secrets.token_bytes(32)
            s = session(AccountStore(path), key)
            slot = opened(s, username="Keep_me")
            aid = s.account_of[slot]
            s.set_own_limit(aid, 7_000)
            s.staff_verify(aid)
            s.store.new_session(aid, s._real_now())  # someone can sign back in, so the restart keeps it
            s.store.close()
            t = session(AccountStore(path), key)
            st = t.slots[t.seat(aid)]
            self.assertEqual((st.own_tokens, st.verified_by, st.person.verified), (7_000, "staff", True))
            self.assertEqual(t._usage_state(st)["allowance"], 7_000)
            t.store.close()


class Audit(unittest.TestCase):
    """leaks A18: every card and search reply, in its fixed shape (its own copy, independent of the Warden)."""

    def test_a18_finds_a_card_out_of_shape(self):
        card = {"username": "Odile_9", "first_name": "Odile", "door": "Text message", "plan": "free", "verified": False,
                "verified_by": None, "age_band": "30-34", "gender": "woman", "facts": "stated",
                "gender_facts": "stated", "tokens_today": 0,
                "tokens_today_note": "since the server last started",
                "daily_limit": {"own": None, "default": 50_000, "applies": True}}
        ok = leaks._admin_reply_problems([{"kind": "card", "reply": card},
                                          {"kind": "search", "reply": {"usernames": ["Odile_9"], "more": False}}])
        self.assertEqual(ok, [])
        for bad in ({**card, "email": "o@example.com"}, {**card, "first_name": "o@example.com"},
                    {**card, "first_name": "Odile L" + "a" * 16}, {**card, "verified_by": "staff"},
                    {**card, "first_name": "+1 555 010 0222"}, {**card, "door": "+15550100222"},
                    {**card, "gender_facts": "checked"}):  # a gender is checked only on a verified account
            self.assertTrue(leaks._admin_reply_problems([{"kind": "card", "reply": bad}]), bad)
        self.assertTrue(leaks._admin_reply_problems([{"kind": "search", "reply": {"usernames": ["x"] * 21,
                                                                                  "more": True}}]))
        report = leaks.leak_report(session().board, [], [], [], [], [], set(), {}, 20, 15,
                                   admin_replies=[{"kind": "card", "reply": {**card, "phone": "+15550100222"}}])
        self.assertFalse(report["ok"])
        self.assertTrue(any("A18" in json.dumps(f) for f in report["findings"]))

    def test_leaks_stays_independent(self):
        source = (ROOT / "belong" / "leaks.py").read_text()
        self.assertNotIn("from .warden", source)
        self.assertNotIn("admin_people", source)


class Served(unittest.TestCase):
    """The person routes over HTTP: a server over a fresh session with kept accounts."""

    def setUp(self):
        self.session = session()
        self.patches = [mock.patch.object(server, "SESSION", self.session),
                        mock.patch.object(server, "STAFF", admin_people.Staff()),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": "", "BELONG_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_REQUIRE_PASSWORD": "",
                                                     "BELONG_ADMIN_PASSWORD": PASSWORD}),
                        mock.patch.object(server, "LIMITS", accounts.Limits())]
        for p in self.patches:
            p.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        with self.session.lock:
            self.slot = opened(self.session, "Odile", "Odile_7")

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in reversed(self.patches):
            p.stop()
        self.session.store.close()

    def staff(self):
        b = Browser(self.port)
        status, out = b.post("/api/admin/signin", {"password": PASSWORD})
        self.assertEqual(status, 200, out)
        return b

    def test_off_without_admin_password(self):
        with mock.patch.dict(os.environ, {"BELONG_ADMIN_PASSWORD": ""}):
            b = Browser(self.port)
            self.assertFalse(b.get("/api/admin")[1]["people"]["on"])
            for path in server.ADMIN_PEOPLE_POSTS:
                status, out = b.post(path, {"password": PASSWORD, "q": "odi", "username": "Odile_7"})
                self.assertEqual((status, out["error"]), (404, admin_people.OFF), path)
        with mock.patch.object(server, "SESSION", DemoSession(seed=5, agent=None, people=30, matchmaker="rules")):
            self.assertEqual(Browser(self.port).post("/api/admin/signin", {"password": PASSWORD})[0], 404)

    def test_demo_password_alone_is_refused(self):
        with mock.patch.dict(os.environ, {"BELONG_PASSWORD": "tide-42"}):
            b = Browser(self.port)
            self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"})[0], 401)  # not even the demo's
            b.jar[server.COOKIE] = server._session_token("tide-42")
            status, out = b.post("/api/admin/people/search", {"q": "odi"})
            self.assertEqual((status, out["error"]), (401, admin_people.SIGN_IN))
            self.assertEqual(b.post("/api/admin/signin", {"password": "tide-42"})[0], 401)
            b.jar["belong_admin"] = secrets.token_urlsafe(32)  # a forged session cookie
            self.assertEqual(b.post("/api/admin/people/open", {"username": "Odile_7"})[0], 401)
            status, _ = b.post("/api/admin/signin", {"password": PASSWORD})
            self.assertEqual(status, 200)
            self.assertFalse(b.get("/api/admin")[1]["people"]["signed_in"] is False)
            self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"})[1]["usernames"], ["Odile_7"])

    def test_phone_link_is_refused(self):
        b = self.staff()
        self.assertEqual(b.post("/api/admin/people/search?phone=A", {"q": "odi"})[0], 403)
        self.assertEqual(b.post("/api/admin/signin?phone=A", {"password": PASSWORD})[0], 403)

    def test_cross_site_is_refused(self):
        b = self.staff()
        self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"},
                                headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        # With neither Sec-Fetch-Site nor Origin, a person route is refused, cookie or not.
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("POST", "/api/admin/people/search", json.dumps({"q": "odi"}),
                  {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 403)
        c.close()
        self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"},
                                headers={"Sec-Fetch-Site": "same-origin"})[0], 200)

    def test_sign_in_cookie_search_open_and_actions(self):
        b = Browser(self.port)
        status, _ = b.post("/api/admin/signin", {"password": PASSWORD})
        cookie = b.set_cookies[0]
        self.assertTrue(cookie.startswith("belong_admin="))
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, cookie)
        self.assertTrue(b.get("/api/admin")[1]["people"]["signed_in"])
        status, out = b.post("/api/admin/people/search", {"q": "ILE_"})
        self.assertEqual((status, out), (200, {"usernames": ["Odile_7"], "more": False}))
        self.assertEqual(b.post("/api/admin/people/search", {"q": "o"})[0], 400)
        status, out = b.post("/api/admin/people/open", {"username": "odile_7"})
        self.assertEqual(set(out["card"]), set(ADMIN_PERSON_KEYS))
        self.assertEqual(b.post("/api/admin/people/open", {"username": "nobody_here"})[0], 404)
        self.assertEqual(b.post("/api/admin/people/verify", {"username": "Odile_7"})[0], 400)  # confirm first
        status, out = b.post("/api/admin/people/verify", {"username": "Odile_7", "confirm": True})
        self.assertEqual((status, out["card"]["verified_by"]), (200, "staff"))
        status, out = b.post("/api/admin/people/limit", {"username": "Odile_7", "tokens": True})
        self.assertEqual(status, 400)
        status, out = b.post("/api/admin/people/limit", {"username": "Odile_7", "tokens": 0})
        self.assertEqual((status, out["card"]["daily_limit"]["own"]), (200, 0))
        status, out = b.post("/api/admin/people/unverify", {"username": "Odile_7", "confirm": True})
        self.assertEqual((status, out["card"]["verified"]), (200, False))
        b.post("/api/admin/signout")
        self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"})[0], 401)
        self.assertTrue(self.session._leak_report()["ok"])
        checks = [r.check for r in self.session.warden.receipts]
        for c in ("admin_people_search", "admin_people_open", "account_verified", "daily_limit_set_by_staff",
                  "verification_removed_by_staff"):
            self.assertIn(c, checks)
        self.assertNotIn("ile_", json.dumps([r.to_dict() for r in self.session.warden.receipts]).lower())

    def test_admin_card_draws_markup_as_text(self):
        markup = '<svg onload="alert(1)">'
        aid = self.session.store.create({"first_name": markup, "age_band": "30-34", "gender": "woman", "door": "sms",
                                         "verified": False, "plan": "free", "settings": {}, "front": "app"},
                                        "2026-11-18T09:00:00Z", "Old_row")
        self.assertTrue(aid)
        b = self.staff()
        status, out = b.post("/api/admin/people/open", {"username": "Old_row"})
        self.assertEqual((status, out["card"]["first_name"]), (200, markup))  # data, as it is
        script = (ROOT / "belong" / "web" / "admin.js").read_text()
        tools = script[script.index("Belong staff's person tools"):]
        self.assertNotIn("innerHTML", tools)
        self.assertNotIn("insertAdjacentHTML", tools)
        self.assertIn("textContent", tools)
        b.get("/admin")
        csp = b.last_headers.get("Content-Security-Policy", "")
        self.assertIn("script-src 'self';", csp)
        self.assertNotIn("unsafe-inline'; style", csp.split("script-src")[1][:30])

    def test_no_remove_button_for_an_account_opened_through_the_id_check(self):
        # the server never removes that verification (unverify_problem), so the card offers no button for it
        script = (ROOT / "belong" / "web" / "admin.js").read_text()
        door = re.search(r'const ID_CHECK_DOOR = "([^"]+)"', script).group(1)
        self.assertEqual(door, DemoSession.ADMIN_DOORS["id_check"])
        self.assertIn("} else if (c.door === ID_CHECK_DOOR) {", script)
        self.assertLess(script.index("c.door === ID_CHECK_DOOR"), script.index('"Remove verification")'))

    def test_the_person_tools_are_rate_limited(self):
        b = self.staff()
        for _ in range(30):
            self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"})[0], 200)
        self.assertEqual(b.post("/api/admin/people/search", {"q": "odi"})[0], 429)


if __name__ == "__main__":
    unittest.main()
