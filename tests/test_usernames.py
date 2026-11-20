"""Usernames (belong/usernames.py, accounts.py, demo.py, server.py; SPEC §2, "Usernames"; TRUST.md #98 to #102): the
shape and reserved names, the store (unique ignoring case, held-back names as keyed hashes, the change rule, the
migration), sign-up on every door, the availability check and its rate limit, only the person's own phone ever gets
it, and the audit (leaks A17). No network beyond loopback."""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from belong import accounts, badges, demo, leaks, server, usernames
from belong.accounts import AccountStore, TooSoon, UsernameTaken
from belong.demo import DemoError, DemoSession, _Slot
from belong.schema import SHOWN
from tests.test_signin import Served
from tests.helpers import born

NOW = "2026-11-18T10:00:00Z"


def canary() -> str:
    """A random username no text of the demo could hold by chance."""
    return "qz7_" + "".join(secrets.choice("ghjkmnpqrstvwxyz") for _ in range(10))


def kept_session(**kw):
    store = AccountStore(":memory:")
    s = DemoSession(seed=7, agent=None, people=30, matchmaker="rules", store=store,
                    account_key=secrets.token_bytes(32), **kw)
    s.run_inline = True
    return s


def open_sms(s, name="Odile", username=None, number=None):
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    number = number or f"+1{200 + secrets.randbelow(800)}55501{secrets.randbelow(100):02d}"
    code = s.sms_start(slot, number, asker="pre:t")["code"]
    try:
        s.sign_up(slot, "sms", name, born(34), "woman", {"number": number, "code": code}, asker="pre:t", username=username)
    except DemoError:
        if slot not in s.account_of:
            s.slots.pop(slot, None)
        raise
    return slot


class Rules(unittest.TestCase):
    def test_shape(self):
        for good in ("Robin_22", "abc", "a" * 20, "___", "x_y"):
            self.assertTrue(usernames.shape_ok(good), good)
        for bad in ("ab", "a" * 21, "rob in", "röbin", "rob-in", "rob.in", "", None, 12345):
            self.assertFalse(usernames.shape_ok(bad), bad)
            if isinstance(bad, str) or bad is None:
                self.assertEqual(usernames.problems(bad), [usernames.SHAPE])

    def test_internal_id_shapes_and_long_digit_runs(self):
        for name in ("L0123456789abcdef", "b0123456789abcdef", "s0123456789abcd", "demoA", "p001", "i0001",
                     "0123456789abcdef", "deadbeefdeadbeef12", "robin_5551234", "1234567"):
            self.assertEqual(usernames.problems(name), [usernames.NOT_AVAILABLE], name)
        for name in ("robin_555", "demolition", "p00l_fan", "i_0001x"):
            self.assertEqual(usernames.problems(name), [], name)

    def test_each_modules_ids_fit_a_shape(self):
        s = kept_session()
        try:
            ids = [s.new_listing_id(), s.new_slot_id(), badges.token(b"k" * 32, 1234567), "demoA", "p001", "i0001",
                   secrets.token_hex(16)[:20]]
        finally:
            s.store.close()
        for i in ids:
            self.assertTrue(any(p.fullmatch(i) for p in usernames.INTERNAL_ID_SHAPES), i)

    def test_reserved_names_with_look_alikes(self):
        refused = ["belong", "Belong_HQ", "BelongHQ", "x_be1ong_x", "B_E_L_O_N_G", "BELLONG", "W4rden",
                   "matchmaker_1", "superfoundry", "admin", "admin1", "Adm1n_", "aadmin", "Root_Beer", "r00t",
                   "moderat0r", "support", "SUPPORT_", "staff", "kyc", "noreply", "sysadmin_x", "support_team",
                   "safety_team", "belong_billing", "verified_mod", "trust", "team", "help", "_api_", "info2", "test",
                   "anonymous", "S_U_P_P_O_R_T", "Bel_ong", "Be_long_HQ", "War_Den", "Match_Maker_7", "BeLong",
                   "Super_Foundry", "Mark_Ward_En"]  # the last: two words that spell a brand word alone, as Bel_ong
        for name in refused:
            self.assertEqual(usernames.problems(name), [usernames.NOT_AVAILABLE], name)
        passed = ["systematic_sam", "adminton", "DreamTeam", "LegalEagle", "TrustFund", "team_rocket", "help_me_find",
                  "capital_info", "api_lover", "Robin_22", "rot_fan", "Scott", "Anna_B", "modern_mo", "rooted_tree",
                  "supportive_sam", "Isabel_Ong", "AnnabelOng", "Rosabel_Ong", "Mabel_Onga", "Howard_Enfield",
                  "HowardEnright", "Edward_Enns", "Steward_Eng", "Abel_Onwu"]
        for name in passed:
            self.assertEqual(usernames.problems(name), [], name)

    def test_ordinary_usernames_pass(self):
        from belong import banned
        words, _, _ = banned.ordinary_sample()
        names = [w for w in words if usernames.shape_ok(w)][:5000]
        refused = [n for n in names if usernames.problems(n) and not usernames.reserved(n)
                   and not usernames.id_shaped(n)]
        self.assertEqual(refused, [])


class Store(unittest.TestCase):
    def setUp(self):
        self.store = AccountStore(":memory:")
        self.store.set_key(secrets.token_bytes(32))

    def tearDown(self):
        self.store.close()

    def make(self, username=None, number=1):
        facts = {"first_name": "Odile", "age_band": "30-34", "gender": "woman", "door": "sms",
                 "door_key": f"k{number}", "verified": False, "id_key": None, "plan": "free", "settings": {},
                 "channel_address": None, "front": "app"}
        return self.store.create(facts, NOW, username)

    def test_unique_ignoring_case_capitals_kept(self):
        a = self.make("Robin_22")
        self.make("someone_else", 3)
        self.assertEqual(self.store.username_of(a), "Robin_22")
        with self.assertRaises(UsernameTaken):
            self.make("robin_22", 2)
        self.assertEqual(self.store.find_by_username("robin_22"), a)
        with self.assertRaises(sqlite3.IntegrityError):  # the index is the authority
            self.store._db.execute("UPDATE accounts SET username_key='robin_22' WHERE id!=?", (a,))

    def test_change_once_in_30_days(self):
        a = self.make()
        self.assertEqual(self.store.set_username(a, "first_pick", NOW, 30, 30), "first")  # from none: not a change
        self.assertEqual(self.store.set_username(a, "second", NOW, 30, 30), "changed")
        with self.assertRaises(TooSoon) as e:
            self.store.set_username(a, "third", "2026-12-10T00:00:00Z", 30, 30)
        self.assertEqual(e.exception.next_day, "2026-12-18")
        self.assertEqual(self.store.set_username(a, "third", "2026-12-18T00:00:00Z", 30, 30), "changed")
        self.assertEqual(self.store.set_username(a, "THIRD", "2026-12-19T00:00:00Z", 30, 30), "changed")  # capitals only

    def test_old_name_held_back_and_a_take_back_isnt_a_change(self):
        a, b = self.make("oldname"), self.make(number=2)
        self.store.set_username(a, "newname", NOW, 30, 30)
        self.assertFalse(self.store.username_free("oldname", NOW))
        with self.assertRaises(UsernameTaken):
            self.store.set_username(b, "oldname", NOW, 30, 30)
        self.assertEqual(self.store.set_username(a, "oldname", "2026-11-20T00:00:00Z", 30, 30), "taken_back")
        self.assertFalse(self.store.username_free("newname", "2026-12-19T00:00:00Z"))  # held from the 20 Nov change
        self.assertTrue(self.store.username_free("newname", "2026-12-20T00:00:00Z"))

    def test_inside_the_window_every_other_name_reads_too_soon(self):
        # the change limit comes before the lookup, so a taken, a held-back and a free name all read the same
        a, b, c = self.make("aname"), self.make("taken_one", 2), self.make("was_held", 3)
        self.store.set_username(c, "now_else", NOW, 30, 30)  # was_held is held back for c
        self.store.set_username(a, "changed_once", NOW, 30, 30)
        for name in ("taken_one", "was_held", "free_one"):
            with self.assertRaises(TooSoon, msg=name):
                self.store.set_username(a, name, "2026-11-20T00:00:00Z", 30, 30)
        # its own held-back name is still its own to take back
        self.assertEqual(self.store.set_username(a, "aname", "2026-11-20T00:00:00Z", 30, 30), "taken_back")

    def test_hold_is_a_keyed_hash(self):
        a = self.make("Secretive_9")
        self.store.set_username(a, "other_9", NOW, 30, 30)
        dump = "\n".join(self.store._db.iterdump())
        self.assertNotIn("secretive_9", dump.lower())
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM username_holds").fetchone()[0], 1)

    def test_deleted_name_held_then_free(self):
        a = self.make("gone_soon")
        self.store.delete(a, NOW, 30)
        self.assertNotIn("gone_soon", "\n".join(self.store._db.iterdump()))
        self.assertFalse(self.store.username_free("gone_soon", "2026-12-17T00:00:00Z"))
        self.assertTrue(self.store.username_free("gone_soon", "2026-12-18T00:00:00Z"))
        self.store.purge("2026-12-18T00:00:00Z", 30, 180)
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM username_holds").fetchone()[0], 0)

    def test_check_key_sees_holds(self):
        a = self.make("held_one")
        self.store.check_key(b"x" * 32)
        self.store.delete(a, NOW, 30)
        self.assertFalse(self.store.check_key(b"y" * 32))

    def test_underscore_is_not_a_wildcard_in_search(self):
        self.make("ab_cd"), self.make("abxcd", 2)
        self.assertEqual(self.store.search_usernames("b_c", 20), (["ab_cd"], False))

    def test_migration_from_schema_1(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "accounts.db")
            old = re.sub(r",\s*username\s.*?daily_tokens\s+INTEGER", "", accounts._SCHEMA, flags=re.S)
            old = re.sub(r"CREATE TABLE IF NOT EXISTS username_holds \(.*?\);", "", old, flags=re.S)
            db = sqlite3.connect(path)
            db.executescript(old)
            db.execute("INSERT INTO meta VALUES ('schema_version', '1')")
            db.execute("INSERT INTO accounts(id, user_handle, first_name, age_band, gender, door, verified, plan, "
                       "settings, front, created_on, updated_on) VALUES ('a', x'00', 'Odile', '30-34', 'woman', "
                       "'id_check', 1, 'free', '{}', 'app', '2026-01-01', '2026-01-01')")
            db.commit()
            db.close()
            store = AccountStore(path)
            try:
                cols = {r["name"] for r in store._db.execute("PRAGMA table_info(accounts)")}
                self.assertTrue({"username", "username_key", "username_changed_on", "verified_by",
                                 "daily_tokens"} <= cols)
                self.assertEqual(store.get("a")["verified_by"], "id_check")
                self.assertIsNone(store.username_of("a"))
                self.assertEqual(store._db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0],
                                 accounts.SCHEMA_VERSION)
            finally:
                store.close()


class Session(unittest.TestCase):
    def setUp(self):
        self.s = kept_session()

    def tearDown(self):
        self.s.store.close()

    def test_every_door_asks_and_keeps_it_for_the_account(self):
        name = canary()
        slot = open_sms(self.s, username=name)
        self.assertEqual(self.s.store.username_of(self.s.account_of[slot]), name)
        slot2 = self.s.new_slot_id()
        self.s.slots[slot2] = _Slot(slot2)
        other = canary()
        self.s.verify(slot2, "Ines", born(30), "woman", username=other)
        self.assertEqual(self.s.store.username_of(self.s.account_of[slot2]), other)

    def test_checked_before_the_doors_proof_is_used(self):
        open_sms(self.s, username="taken_one")
        slot = self.s.new_slot_id()
        self.s.slots[slot] = _Slot(slot)
        number = "+12025550199"
        code = self.s.sms_start(slot, number, asker="pre:t")["code"]
        with self.assertRaises(DemoError) as e:
            self.s.sign_up(slot, "sms", "Mia", born(30), "woman", {"number": number, "code": code}, asker="pre:t",
                           username="TAKEN_ONE")
        self.assertEqual(str(e.exception), usernames.NOT_AVAILABLE)
        # the code wasn't used up: the same code still opens the account with another name
        self.s.sign_up(slot, "sms", "Mia", born(30), "woman", {"number": number, "code": code}, asker="pre:t",
                       username="free_one")

    def test_every_refusal_reads_the_same(self):
        open_sms(self.s, username="in_use_1")
        for name in ("in_use_1", "belong_team", "p001", "1234567x"):
            with self.assertRaises(DemoError) as e:
                self.s._username_ok(name)
            self.assertEqual(str(e.exception), usernames.NOT_AVAILABLE, name)

    def test_set_username_and_its_chat_line(self):
        slot = open_sms(self.s)
        self.s.set_username(slot, "Robin_22")  # the first pick
        self.assertFalse(any("username" in m["text"] for m in self.s.slots[slot].main_chat))
        self.s.set_username(slot, "Robin_23")
        self.assertTrue(self.s.slots[slot].main_chat[-1]["text"].startswith("Your username changed on "))
        with self.assertRaises(DemoError) as e:
            self.s.set_username(slot, "Robin_24")
        self.assertTrue(str(e.exception).startswith("You can change your username again on "))

    def test_taken_over_phones_have_none(self):
        pid = next(p for p in sorted(self.s.personas) if p in self.s.board)
        slot = self.s.take_over(pid, "h" * 64)
        with self.assertRaises(DemoError):
            self.s.set_username(slot, "sim_person_1")

    def test_phone_state_never_carries_it(self):
        name = canary()
        slot = open_sms(self.s, username=name)
        self.assertNotIn(name, json.dumps(self.s.phone_state(slot)))
        self.assertNotIn("username", self.s.phone_state(slot))
        self.assertNotIn(name, json.dumps(self.s.state()))
        self.assertFalse(any(name in json.dumps(v) for v in vars(self.s.slots[slot]).values()
                             if isinstance(v, (str, dict, list))))

    def test_store_less_sessions_keep_none(self):
        s = DemoSession(seed=7, agent=None, people=30, matchmaker="rules")
        s.verify("A", "Ines", born(30), "woman", username="nowhere_kept_1")
        self.assertNotIn("nowhere_kept_1", json.dumps(s.state(), default=str))
        with self.assertRaises(DemoError):  # checked even so
            s.verify("B", "Mia", born(30), "woman", username="admin")

    def test_never_on_the_board_in_a_view_the_log_receipts_or_channel(self):
        """A17 over a full flow: two accounts with canary usernames list, match and connect; the audit reads the
        store itself and must pass, and none of the canaries is in anything sent or logged."""
        a_name, b_name = canary(), canary()
        a, b = open_sms(self.s, "Odile", a_name), open_sms(self.s, "Mia", b_name)
        for slot, who in ((a, "Odile"), (b, "Mia")):
            lid = self.s.new_listing(slot)
            rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                    {"first_name": who, "country": "Portugal", "city": "Braga",
                     "seeking": "a bell ringing partner", "offering": "a bell ringing partner"}.items()]
            self.s.submit(slot, {"intent_text": "Looking for someone to ring the church bells with on Sundays.",
                                 "exactness": 0.6, "fields": rows}, lid)
        self.s.run_matchmaker()
        report = self.s._leak_report()
        self.assertTrue(report["ok"], report["findings"])
        # and every phone's shared state, its own included, read by the audit (leaks A17)
        phones = leaks.leak_report(self.s.board, [], [], [], [], set(), 20, 15,
                                   usernames=self.s._username_audit(),
                                   phones=[self.s.phone_state(x) for x in self.s.slots])
        self.assertTrue(phones["ok"], phones["findings"])
        blob = json.dumps([self.s.board.history(), self.s.events, [r.to_dict() for r in self.s.warden.receipts],
                           self.s.presenter_view(), self.s.channel.audit_input(),
                           [i.to_dict() for i in self.s.intros.values()]], default=str)
        for name in (a_name, b_name):
            self.assertNotIn(name, blob)

    def test_a17_finds_a_username_put_in_an_output(self):
        name = canary()
        slot = open_sms(self.s, username=name)
        self.s._event("in", f"Hello {name}", slots=[slot])
        findings = [f for f in self.s._leak_report()["findings"] if f["audit"] == "A17"]
        self.assertTrue(findings)
        self.assertNotIn(name, json.dumps(findings))

    def test_a17_on_live_data_counts_only_distinctive_names(self):
        out = leaks._username_problems({"db": None, "lock": None, "strict": False, "canaries": []},
                                       {"x": [(1, "hello there")]}, set())
        self.assertEqual(out, [])


class OverHTTP(Served):
    def check(self, b, body, status=200):
        code, out = b.post("/api/username/check", body)
        self.assertEqual(code, status, out)
        return out

    def test_sign_up_takes_a_username_and_only_its_own_phone_gets_it(self):
        a, other = self.browser(), self.browser()
        name = canary()
        number = "+12025550142"
        code, out = a.post("/api/sms_start", {"slot": "A", "number": number})
        code, out = a.post("/api/sign_up", {"slot": "A", "door": "sms", "name": "Odile", "birthday": born(34), "gender": "woman",
                                            "proof": {"number": number, "code": out["door"]["code"]},
                                            "username": name})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["phones"]["A"]["username"], name)
        self.assertFalse(out["phones"]["A"]["username_needed"])
        other.sign_up("A", "Mia")
        code, seen = other.get("/api/state")
        self.assertNotIn(name, json.dumps(seen))

    def test_existing_accounts_are_asked_until_they_pick(self):
        b = self.browser()
        out = b.sign_up("A")
        self.assertTrue(out["phones"]["A"]["username_needed"])
        code, out = b.post("/api/set_username", {"slot": "A", "username": "Picked_Now"})
        self.assertEqual(code, 200, out)
        self.assertFalse(out["phones"]["A"]["username_needed"])
        self.assertEqual(out["phones"]["A"]["username"], "Picked_Now")
        self.assertIsNone(out["phones"]["A"]["username_next_change"])

    def test_the_check_says_only_available_or_not(self):
        a, b = self.browser(), self.browser()
        a.sign_up("A")
        a.post("/api/set_username", {"slot": "A", "username": "in_use_7"})
        for name, want in (("in_use_7", "not_available"), ("IN_USE_7", "not_available"), ("belong_x", "not_available"),
                           ("p001", "not_available"), ("free_name_7", "available"), ("no", "invalid")):
            self.assertEqual(self.check(b, {"slot": "A", "username": name}), {"username": want}, name)
        # its own name reads as available to the account itself
        self.assertEqual(self.check(a, {"slot": "A", "username": "in_use_7"}), {"username": "available"})

    def test_the_check_needs_a_phone_and_is_rate_limited(self):
        b = self.browser()
        self.check(b, {"slot": "zz9", "username": "free_name"}, 404)
        with mock.patch.object(server, "CHECKS", usernames.Checks()):
            for _ in range(usernames.Checks.PER_BROWSER):
                self.check(b, {"slot": "A", "username": "free_name"})
            out = self.check(b, {"slot": "A", "username": "free_name"}, 429)
            self.assertEqual(out["error"], usernames.Checks.REFUSED)

    def test_every_action_that_looks_a_username_up_shares_the_limit(self):
        # a sign-up whose door proof fails (a door accounts no longer open through, here), or a change refused, still
        # tells a taken name from a free one: each counts
        b = self.browser()
        with mock.patch.object(server, "CHECKS", usernames.Checks()):
            for _ in range(usernames.Checks.PER_BROWSER):
                code, out = b.post("/api/sign_up", {"slot": "A", "door": "proof_of_work", "name": "Odile", "birthday": born(34),
                                                    "gender": "woman", "proof": {"challenge": "x", "counter": 1},
                                                    "username": "free_name"})
                self.assertEqual(code, 400, out)
            code, out = b.post("/api/sign_up", {"slot": "A", "door": "proof_of_work", "name": "Odile", "birthday": born(34),
                                                "gender": "woman", "proof": {"challenge": "x", "counter": 1},
                                                "username": "free_name"})
            self.assertEqual((code, out["error"]), (429, usernames.Checks.REFUSED))
            code, out = b.post("/api/verify", {"slot": "A", "name": "Odile", "birthday": born(34), "gender": "woman",
                                               "username": "free_name"})
            self.assertEqual(code, 429, out)
        a = self.browser()
        a.sign_up("A")
        with mock.patch.object(server, "CHECKS", usernames.Checks()):
            for i in range(usernames.Checks.PER_BROWSER):
                a.post("/api/set_username", {"slot": "A", "username": f"pick_{i}"})
            code, out = a.post("/api/set_username", {"slot": "A", "username": "pick_x"})
            self.assertEqual((code, out["error"]), (429, usernames.Checks.REFUSED))
        m = self.browser()
        address = "maud@example.com"
        m.post("/api/channel/send", {"from": address, "to": "hello@belong.example", "subject": "Hi", "body": "Hello",
                                  "auth": "pass"})
        token = server.SESSION.channel.pending[address]["token"]
        with mock.patch.object(server, "CHECKS", usernames.Checks()):
            with mock.patch.object(usernames.Checks, "PER_BROWSER", 0):
                code, out = m.post("/api/channel/signup", {"token": token, "name": "Maud", "birthday": born(41), "gender": "woman",
                                                        "username": "free_name"})
            self.assertEqual((code, out["error"]), (429, usernames.Checks.REFUSED))

    def test_set_username_from_another_browser_is_refused(self):
        a, thief = self.browser(), self.browser()
        a.sign_up("A")
        code, out = thief.post("/api/set_username", {"slot": "A", "username": "stolen_1"})
        self.assertEqual(code, 401)


class Limits(unittest.TestCase):
    def test_ipv6_is_bucketed_by_64(self):
        self.assertEqual(usernames.address_bucket("2001:db8:1:2:aaaa::1"), usernames.address_bucket("2001:db8:1:2::9"))
        self.assertNotEqual(usernames.address_bucket("2001:db8:1:3::1"), usernames.address_bucket("2001:db8:1:2::1"))
        self.assertEqual(usernames.address_bucket("192.0.2.1"), "192.0.2.1")

    def test_per_address_minute_and_server_breaker(self):
        t = [0.0]
        c = usernames.Checks(clock=lambda: t[0])
        for i in range(usernames.Checks.PER_ADDRESS):
            self.assertTrue(c.allow("192.0.2.1", f"b{i}"))
        self.assertFalse(c.allow("192.0.2.1", "fresh-cookie"))
        t[0] = 61
        self.assertTrue(c.allow("192.0.2.1", "fresh-cookie"))
        with mock.patch.object(usernames.Checks, "ALL", 1):
            d = usernames.Checks(clock=lambda: 0.0)
            self.assertTrue(d.allow("a", None))
            self.assertFalse(d.allow("b", None))

    def test_no_address_is_stored(self):
        c = usernames.Checks()
        c.allow("192.0.2.77", None)
        self.assertEqual(c.held_addresses(), 1)
        src = Path(usernames.__file__).read_text()
        self.assertNotIn("print(", src)
        self.assertNotIn("open(", src)


if __name__ == "__main__":
    unittest.main()
