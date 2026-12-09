"""Kept accounts (belong/accounts.py; SPEC §2, "Signing in"; TRUST.md #75, #76, #80, #81): the store on its own, and a
DemoSession over it, restarted by opening a second session over the same database file in a temporary folder. Never
touches out/."""
from __future__ import annotations

import io
import json
import os
import secrets
import sqlite3
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from belong import accounts, server
from belong.accounts import AccountStore, KeyMismatch, Limits, StoreError, parse_cookies
from belong.demo import DemoError, DemoSession, RealClock
from tests.helpers import born

ROOT = Path(__file__).resolve().parent.parent
NOW = "2026-11-15T10:00:00Z"
FACTS = {"first_name": "Odile", "age_band": "30-34", "gender": "woman", "door": "sms", "door_key": "ab" * 32,
         "verified": False, "id_key": None, "plan": "free", "settings": {"always_close": True}, "channel_address": None,
         "channel_on": False, "channel_updates": False, "front": "app"}


def session_over(store, key, wall=None, case=None):
    s = DemoSession(seed=7, agent=None, store=store, account_key=key, wall=wall)
    s.run_inline = True
    return s


def lister(s, slot, name, seeking, offering, hidden=None):
    """A live listing with these shown details (and one hidden, if given): its id."""
    from belong.schema import HIDDEN, SHOWN
    lid = s.new_listing(slot)
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": "Lyon", "seeking": seeking, "offering": offering}.items()]
    if hidden:
        rows.append({"key": "employer", "value": hidden, "visibility": HIDDEN})
    s.submit(slot, {"intent_text": f"Looking for {seeking} in Lyon.", "exactness": 0.6, "fields": rows}, lid)
    return lid


def sign_up_sms(s, number="+15550100", name="Odile"):
    """A new account through the text-message door on a fresh seat, as the server does it: (slot, account id)."""
    from belong.demo import _Slot
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    code = s.sms_start(slot, number, asker="pre:test")["code"]
    s.sign_up(slot, "sms", name, born(34), "woman", {"number": number, "code": code}, asker="pre:test")
    return slot, s.account_of[slot]


class Store(unittest.TestCase):
    def setUp(self):
        self.store = AccountStore(":memory:")
        self.addCleanup(self.store.close)

    def test_memory_store_never_touches_out(self):
        before = set((ROOT / "out").glob("*")) if (ROOT / "out").exists() else set()
        s = session_over(AccountStore(":memory:"), secrets.token_bytes(32))
        self.addCleanup(s.store.close)
        sign_up_sms(s)
        after = set((ROOT / "out").glob("*")) if (ROOT / "out").exists() else set()
        self.assertEqual(before, after)
        self.assertIsNone(server.APP.store, "importing the server opens no database")

    def test_the_account_key_check_covers_the_sign_in_hashes(self):
        """A store whose only keyed data is sign-in data (a sign-in address, a Google id: both keyed with the account
        key) refuses another key, so the wrong key never replaces the check."""
        key = secrets.token_bytes(32)
        for column, value in (("login", "aa" * 32), ("google", "bb" * 32)):
            store = AccountStore(":memory:")
            self.addCleanup(store.close)
            self.assertTrue(store.check_key(key))
            aid = store.create({**FACTS, "door": "proof_of_work", "door_key": None}, NOW)
            if column == "login":
                store.set_login(aid, "odile@example.com", value)
            else:
                store.set_google(aid, value)
            self.assertFalse(store.check_key(secrets.token_bytes(32)), column)
            self.assertTrue(store.check_key(key), column)

    def test_each_report_counts_one_try_even_after_a_newer_one(self):
        """Overlapping polls around a new attempt can bring an older report back after a newer one was counted: it
        isn't counted again."""
        aid = self.store.create(FACTS, NOW)
        ref = secrets.token_hex(16)
        self.store._write("INSERT INTO payments(ref, account_id, kind, state, created_on) "
                          "VALUES (?, ?, 'identity', 'open', '2026-11-15')", (ref, aid))
        self.assertEqual(self.store.count_try(ref, "vr_a", 3), 1)
        self.assertEqual(self.store.count_try(ref, "vr_b", 3), 2)
        self.assertIsNone(self.store.count_try(ref, "vr_a", 3))  # the older report again: already counted
        self.assertIsNone(self.store.count_try(ref, "vr_b", 3))
        self.assertIsNone(self.store.count_try(ref, "vr_c vr_d", 3))  # never two at once
        self.assertEqual(self.store.payment(ref)["tries"], 2)
        self.assertEqual(self.store.count_try(ref, "vr_c", 3), 3)
        self.assertIsNone(self.store.count_try(ref, "vr_d", 3))  # the cap
        from belong.leaks import stripe_kept_problems
        audit = lambda: [p for p in stripe_kept_problems({"db": self.store._db, "lock": self.store._lock})
                         if "counted report" in p]
        self.assertEqual(audit(), [])  # every counted report is a report id (A22)
        self.store._write("UPDATE payments SET counted_vr='vr_a anything' WHERE ref=?", (ref,))
        self.assertEqual(len(audit()), 1)

    def test_a_payment_failing_another_constraint_isnt_called_a_document_conflict(self):
        """Only the unique document index makes a payment fail as "document": an account gone meanwhile (a foreign
        key) is an ordinary failure, and the row stays where it was."""
        ref = secrets.token_hex(16)
        self.store._write("INSERT INTO payments(ref, kind, state, created_on) VALUES (?, 'fee', 'open', '2026-11-15')",
                          (ref,))
        with self.assertRaises(StoreError):
            self.store.apply_payment(ref, "open", "paid", NOW, account_id=secrets.token_hex(16))
        self.assertEqual(self.store.payment(ref)["state"], "open")

    def test_only_the_token_hash_is_kept(self):
        aid = self.store.create(FACTS, NOW)
        token = self.store.new_session(aid, NOW)
        rows = self.store._db.execute("SELECT token_hash FROM sessions").fetchall()
        self.assertEqual([r[0] for r in rows], [accounts.token_hash(token)])
        dump = "\n".join(self.store._db.iterdump())
        self.assertNotIn(token, dump)

    def test_session_slides_and_expires(self):
        aid = self.store.create(FACTS, NOW)
        token = self.store.new_session(aid, NOW)
        self.assertEqual(self.store.session(token, "2026-12-10T10:00:00Z", 30, 180), (aid, True))  # 25 days on: slid
        self.assertEqual(self.store.session(token, "2027-01-05T10:00:00Z", 30, 180)[0], aid)  # 26 days after that
        self.assertEqual(self.store.session(token, "2027-02-10T10:00:00Z", 30, 180), (None, False))  # 36 days idle
        self.assertEqual(self.store.session("x" * 43, NOW, 30, 180), (None, False))

    def test_lowering_session_days_applies_at_once(self):
        aid = self.store.create(FACTS, NOW)
        token = self.store.new_session(aid, NOW)
        later = "2026-11-25T10:00:00Z"
        self.assertEqual(self.store.session(token, later, 30, 180)[0], aid)
        token = self.store.new_session(aid, NOW)
        self.assertIsNone(self.store.session(token, later, 5, 180)[0])

    def test_absolute_session_cap(self):
        aid = self.store.create(FACTS, NOW)
        token = self.store.new_session(aid, NOW)
        t = accounts._when(NOW)
        from datetime import timedelta
        for days in range(20, 180, 20):  # visited every 20 days: it slides, until the cap
            self.assertEqual(self.store.session(token, accounts._stamp(t + timedelta(days=days)), 30, 180)[0], aid)
        self.assertIsNone(self.store.session(token, accounts._stamp(t + timedelta(days=181)), 30, 180)[0])

    def test_log_out_everywhere_ends_every_session(self):
        aid = self.store.create(FACTS, NOW)
        tokens = [self.store.new_session(aid, NOW) for _ in range(3)]
        self.store.end_session(tokens[0])
        self.assertIsNone(self.store.session(tokens[0], NOW, 30, 180)[0])
        self.assertEqual(self.store.session(tokens[1], NOW, 30, 180)[0], aid)
        self.assertEqual(self.store.end_all(aid), 2)
        self.assertTrue(all(self.store.session(t, NOW, 30, 180)[0] is None for t in tokens))

    def test_delete_cascades_sessions(self):
        aid = self.store.create(FACTS, NOW)
        token = self.store.new_session(aid, NOW)
        self.assertTrue(self.store.delete(aid))
        self.assertIsNone(self.store.get(aid))
        self.assertIsNone(self.store.session(token, NOW, 30, 180)[0])
        for table in ("accounts", "sessions"):
            self.assertEqual(self.store._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_save_never_recreates_a_deleted_row(self):
        aid = self.store.create(FACTS, NOW)
        self.store.delete(aid)
        self.assertFalse(self.store.save(aid, {**FACTS, "plan": "monthly"}, NOW))
        self.assertIsNone(self.store.get(aid))
        self.assertEqual(self.store.count(), 0)

    def test_purge_deletes_unreachable_accounts(self):
        lone = self.store.create(FACTS, NOW)
        signed = self.store.create({**FACTS, "door_key": "cd" * 32}, NOW)
        self.store.new_session(signed, NOW)
        mailed = self.store.create({**FACTS, "door_key": "ef" * 32, "channel_address": "o@example.com"}, NOW)
        googled = self.store.create({**FACTS, "door_key": "01" * 32}, NOW)
        self.store.set_google(googled, "ab" * 32)
        # From before signing in became Google only: a password hash (written straight in) is no way back in.
        old = self.store.create({**FACTS, "door_key": "02" * 32}, NOW)
        self.store._write("UPDATE accounts SET password_hash='scrypt$15$8$1$s$h', password_on=? WHERE id=?",
                          (NOW[:10], old))
        # an address kept from the message channel's days signs nobody in, so it is no way back in
        self.assertEqual(sorted(self.store.purge(NOW, 30, 180)), sorted([lone, mailed, old]))
        self.assertFalse(self.store.reachable(old, NOW, 30, 180))
        self.assertTrue(self.store.reachable(googled, NOW, 30, 180))
        for gone in (mailed, lone, old):
            self.store.delete(gone)  # the caller deletes them (DemoSession.purge_accounts)
        self.assertEqual(sorted(self.store.purge("2027-02-01T00:00:00Z", 30, 180)), [signed])  # its session ran out

    def test_held_keys_refused_in_the_same_words(self):
        self.store.create(FACTS, NOW)
        with self.assertRaises(StoreError) as door:
            self.store.create(FACTS, NOW)
        self.store.create({**FACTS, "door_key": "cd" * 32, "id_key": "99" * 32}, NOW)
        with self.assertRaises(StoreError) as document:
            self.store.create({**FACTS, "door_key": "ef" * 32, "id_key": "99" * 32}, NOW)
        self.assertEqual(str(door.exception), str(document.exception))

    def test_counts_only(self):
        self.store.create({**FACTS, "first_name": "Zelda", "channel_address": "zelda@example.com"}, NOW)
        counts = self.store.counts()
        self.assertEqual(counts["accounts"], 1)
        self.assertEqual(counts["by_door"]["sms"], 1)
        text = repr(counts)
        for secret in ("Zelda", "zelda@example.com", FACTS["door_key"]):
            self.assertNotIn(secret, text)

    def test_no_ip_or_user_agent_column(self):
        columns = {r[1].lower() for t in ("accounts", "sessions", "meta")
                   for r in self.store._db.execute(f"PRAGMA table_info({t})")}
        for banned in ("ip", "address", "user_agent", "agent", "aaguid", "attestation", "device", "number", "phone"):
            self.assertFalse(any(banned == c or c.startswith(banned + "_") for c in columns), banned)
        self.assertNotIn("expires_at", columns)

    def test_dates_to_the_day(self):
        aid = self.store.create(FACTS, NOW)
        row = self.store.get(aid)
        self.assertEqual((row["created_on"], row["updated_on"]), ("2026-11-15", "2026-11-15"))

    def test_strict_cookie_parser(self):
        self.assertEqual(parse_cookies('a=1; bad cookie; =x; b="two"; c=th<ree; a=again; d=ok'),
                         {"a": "1", "b": "two", "d": "ok"})
        self.assertEqual(parse_cookies("x=1;" * 3000), {})  # over 8 KB: nothing at all
        self.assertEqual(len(parse_cookies(";".join(f"k{i}=v" for i in range(100)))), accounts.COOKIE_PAIRS_MAX)
        self.assertEqual(parse_cookies(None), {})

    def test_limits(self):
        t = [0.0]
        limits = Limits(clock=lambda: t[0])
        for _ in range(accounts.PER_CONNECTION_PER_HOUR):
            self.assertTrue(limits.allowed("10.0.0.1", 0, 60, 2000))
            limits.record("10.0.0.1")
        self.assertFalse(limits.allowed("10.0.0.1", 0, 60, 2000))  # this connection, this hour
        self.assertTrue(limits.allowed("10.0.0.2", 0, 60, 2000))
        self.assertFalse(limits.allowed("10.0.0.2", 0, 10, 2000))  # across the server, this hour
        self.assertFalse(limits.allowed("10.0.0.2", 2000, 60, 2000))  # in all
        t[0] = 3601
        self.assertTrue(limits.allowed("10.0.0.1", 0, 60, 2000))
        self.assertEqual(limits.held_addresses(), 0)  # the address is forgotten after the hour


class OnDisk(unittest.TestCase):
    """The database in a temporary folder: a restart is a second session over the same file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "kept" / "belong.db"
        self.key = secrets.token_bytes(32)

    def tearDown(self):
        self.tmp.cleanup()

    def test_attach_store(self):
        store = AccountStore(self.path)
        s = DemoSession(seed=7, agent=None)
        self.assertEqual(set(s.slots), {"A", "B"})
        s.attach_store(store, self.key)
        self.assertIs(s.store, store)
        self.assertEqual(s.slots, {})  # no phone seated until someone signs in
        self.assertEqual(store._db.execute("SELECT value FROM meta WHERE key='key_check'").fetchone()[0],
                         accounts.key_check(self.key))
        store.close()

    def test_account_survives_reopen(self):
        s = session_over(AccountStore(self.path), self.key)
        slot, aid = sign_up_sms(s)
        token = s.store.new_session(aid, s._real_now())
        s.new_listing(slot)
        s.subscribe(slot)  # Monthly: verified too
        s.set_settings(slot, {"always_close": True})
        s.persist_accounts()
        s.store.close()
        again = session_over(AccountStore(self.path), self.key)  # the restart
        found = accounts.resolve_phone(again, again.store, {"belong_a_A": token}, "A", again._real_now(), False, 30, 180)
        self.assertEqual(found.kind, "account")
        st = again.slots[found.slot]
        self.assertNotEqual(found.slot, slot)  # a new seat each time
        self.assertEqual((st.name, st.plan, st.person.verified, st.settings["always_close"]),
                         ("Odile", "monthly", True, True))
        # The demo's own session over a store keeps the account alone (only real accounts' keep their listings:
        # DemoSession.keeps_session, tests/test_restart.py), so its listings start again.
        self.assertEqual(st.listings, [])
        self.assertEqual(again.phone_state(found.slot)["account"], True)
        again.store.close()

    def test_one_account_per_number_across_restart(self):
        s = session_over(AccountStore(self.path), self.key)
        slot, aid = sign_up_sms(s, "+15550123")
        s.store.new_session(aid, s._real_now())
        s.store.close()
        again = session_over(AccountStore(self.path), self.key)
        with self.assertRaises(DemoError):
            sign_up_sms(again, "+1 555 0123", "Mallory")
        self.assertEqual(again.store.count(), 1)
        again.store.close()

    def test_wrong_account_key_exits_78(self):
        out = Path(self.tmp.name) / "out"
        env = {"BELONG_DB": str(self.path), "BELONG_ACCOUNT_KEY": self.key.hex()}
        with redirect_stdout(io.StringIO()):
            store = server.open_accounts(DemoSession(seed=7, agent=None), env, out)
        s = session_over(store, self.key)
        slot, aid = sign_up_sms(s)
        s.store.new_session(aid, s._real_now())
        store.close()
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            server.open_accounts(DemoSession(seed=7, agent=None),
                                 {**env, "BELONG_ACCOUNT_KEY": secrets.token_bytes(32).hex()}, out)
        self.assertEqual(stop.exception.code, 78)
        self.assertIn("doesn't match this database", err.getvalue())
        # The hosted server never makes up a key: BELONG_HOSTED, or for one release its old name.
        for name in ("BELONG_HOSTED", "BELONG_REQUIRE_PASSWORD"):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                server.open_accounts(DemoSession(seed=7, agent=None), {name: "1", "BELONG_DB": str(self.path)}, out)
            self.assertEqual(stop.exception.code, 78, name)
        self.assertFalse(server.hosted({}))
        self.assertTrue(server.hosted({"BELONG_HOSTED": "1"}))
        self.assertTrue(server.hosted({"BELONG_REQUIRE_PASSWORD": "1"}))  # the old name, for one release

    def test_server_prints_its_database(self):
        out = Path(self.tmp.name) / "out"
        printed = io.StringIO()
        with redirect_stdout(printed):
            store = server.open_accounts(DemoSession(seed=7, agent=None), {}, out)
        self.assertIn(f"Accounts: {(out / 'belong.db').resolve()} (0 accounts)", printed.getvalue())
        self.assertEqual(stat.S_IMODE(os.stat(out / "account.key").st_mode), 0o600)
        store.close()

    def test_database_file_is_private(self):
        store = AccountStore(self.path)
        store.create(FACTS, NOW)
        self.assertEqual(stat.S_IMODE(os.stat(self.path.parent).st_mode), 0o700)
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.path) + suffix)
            self.assertTrue(p.exists(), suffix)
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600, suffix)
        store.close()

    def test_secure_delete_and_checkpoint(self):
        store = AccountStore(self.path)
        self.assertEqual(store._db.execute("PRAGMA secure_delete").fetchone()[0], 1)
        aid = store.create({**FACTS, "first_name": "Quillonia"}, NOW)
        store.delete(aid)
        self.assertEqual(os.path.getsize(str(self.path) + "-wal"), 0)  # the log emptied after the delete
        store.close()
        self.assertNotIn(b"Quillonia", self.path.read_bytes())


class Accounts(unittest.TestCase):
    """A DemoSession over a store: seats, deletion, persistence."""

    def setUp(self):
        self.wall = RealClock()
        self.s = session_over(AccountStore(":memory:"), secrets.token_bytes(32), self.wall)
        self.addCleanup(self.s.store.close)

    def test_ids_are_random_and_private(self):
        slot, aid = sign_up_sms(self.s)
        self.assertNotIn(aid, slot)
        self.assertRegex(slot, r"s[0-9a-f]{14}")
        a = lister(self.s, slot, "Odile", "a kite repairer", "a kite owner")
        b = lister(self.s, slot, "Odile", "a sailing crew", "a boat")
        for lid in (a, b):
            self.assertRegex(lid, r"L[0-9a-f]{16}")
        self.assertNotEqual(a, b)
        self.assertNotIn(slot, a + b)
        text = repr(self.s.state()) + repr([r.to_dict() for r in self.s.warden.receipts])
        self.assertNotIn(aid, text)

    def test_delete_account_withdraws_listings_and_keeps_receipts(self):
        slot, aid = sign_up_sms(self.s)
        lid = lister(self.s, slot, "Odile", "a kite repairer", "a kite owner")
        self.assertIn(lid, self.s.board)
        before = len(self.s.warden.receipts)
        self.s.delete_account(slot)
        self.assertNotIn(lid, self.s.board)
        self.assertIsNone(self.s.store.get(aid))
        self.assertNotIn(slot, self.s.slots)
        new = [r.to_dict() for r in self.s.warden.receipts[before:]]
        self.assertTrue(any(r["check"] == "listing_withdrawn" and r["result"] == "pass" for r in new))
        self.assertTrue(self.s.warden.verify_chain() if hasattr(self.s.warden, "verify_chain") else True)
        sign_up_sms(self.s, name="Odile")  # the number is free again

    def test_delete_clears_memory(self):
        slot, aid = sign_up_sms(self.s)
        self.assertTrue(any(slot in e["slots"] for e in self.s.events))
        self.s.delete_account(slot)
        self.assertFalse(any(slot in e["slots"] and e["title"] != "An account was deleted" for e in self.s.events))

    def test_delete_clears_its_matchmaker_pairs(self):
        """A Matchmaker run's line names each pair (its first names, the hidden fields that raised it) and is tagged
        by pairs, not slots: deleting the account takes its pairs out of it too."""
        slot, aid = sign_up_sms(self.s)
        self.s._event("inside", "Matchmaker ran", "Proposed 2 pairs.",
                      payload=[{"pair": "Odile + Bram", "hidden_fields_that_raised_it": ["employer"]},
                               {"pair": "Cleo + Dov", "hidden_fields_that_raised_it": []}],
                      pairs=[[slot], []])
        self.s.delete_account(slot)
        line = next(e for e in self.s.events if e["title"] == "Matchmaker ran")
        self.assertNotIn("Odile", json.dumps(line))
        self.assertEqual((line["payload"], line["pairs"]),
                         ([{"pair": "Cleo + Dov", "hidden_fields_that_raised_it": []}], [[]]))

    def test_persist_saves_only_changes(self):
        slot, aid = sign_up_sms(self.s)
        with mock.patch.object(self.s.store, "save", wraps=self.s.store.save) as save:
            self.s.persist_accounts()
            self.assertEqual(save.call_count, 0)
            self.s.update_profile(slot, "Odette")
            self.s.persist_accounts()
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.s.store.get(aid)["first_name"], "Odette")

    def test_release_deletes_only_unreachable(self):
        slot, aid = sign_up_sms(self.s)
        token = self.s.store.new_session(aid, self.s._real_now())
        self.assertFalse(self.s.release(aid))
        self.s.store.end_session(token)
        self.assertTrue(self.s.release(aid))
        self.assertIsNone(self.s.store.get(aid))
        self.assertNotIn(slot, self.s.slots)

    def test_reset_keeps_accounts(self):
        slot, aid = sign_up_sms(self.s)
        self.s.store.new_session(aid, self.s._real_now())
        self.s.reset()
        self.assertEqual(self.s.slots, {})
        self.assertIsNotNone(self.s.store.get(aid))
        again = self.s.seat(aid)
        self.assertNotEqual(again, slot)
        self.assertEqual(self.s.slots[again].name, "Odile")

    def test_other_side_sees_deleted(self):
        slot, aid = sign_up_sms(self.s)
        other, _ = sign_up_sms(self.s, "+15550199", "Bea")
        lid = lister(self.s, slot, "Odile", "a kite repairer", "a kite owner")
        lister(self.s, other, "Bea", "a kite owner", "a kite repairer")
        self.s.run_matchmaker()
        intro = next(i for i in self.s.intros.values() if lid in (i.person_a, i.person_b))
        self.s.decide(slot, intro.intro_id, True)
        self.s.decide(other, intro.intro_id, True)
        self.s.delete_account(slot)
        seen = self.s.phone_state(other)["listings"][0]["intros"][0]
        self.assertTrue(seen["deleted"])
        self.assertEqual(seen["status"], "closed")
        self.assertEqual(seen["view"]["fields"]["first_name"], "Deleted account")
        self.assertNotIn("Odile", repr(seen))
        with self.assertRaises(DemoError):
            self.s.send_message(other, intro.intro_id, "Hello?")


if __name__ == "__main__":
    unittest.main()
