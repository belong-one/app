"""What a session of real accounts keeps across a restart (belong/accounts.py, version 19; DemoSession.persist_session;
TRUST.md #75, #77, #80): a kept account's board id the same on every seat, the tables that keep the rest and what an
account's deletion takes with it, and the Warden's receipt log continued, never started again, verified before the
server starts. A restart is a second session over the same database file in a temporary folder. No network."""
from __future__ import annotations

import io
import json
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

from belong import accounts, leaks, probe, server, usernames
from belong.accounts import AccountStore, StoreError
from belong.demo import DemoSession
from belong.demo import Chat, _Slot
from belong.warden import (APP_ENTRY_REFUSED, GENESIS, Clock, KeptStateBroken, ReceiptLogBroken, Warden, chain_hash,
                           verify_chain)
from tests.test_store import FACTS, NOW, lister, sign_up_sms
from tests.test_test_people import AlwaysYes


def real_session(path, key, seed=7) -> DemoSession:
    s = DemoSession(seed=seed, people=0, real=True, verify=True, agent=None, store=AccountStore(path), account_key=key)
    s.run_inline = True
    return s


def bare(name="Odile") -> dict:
    """An account's facts with no keyed hash in them (so only the kept rows decide check_key)."""
    return {**FACTS, "first_name": name, "door_key": None}


class Restarts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "kept" / "belong.db"
        self.key = secrets.token_bytes(32)

    def tearDown(self):
        self.tmp.cleanup()

    def account_with_listing(self, s, number="+15550100", name="Odile"):
        with s.lock:
            slot, aid = sign_up_sms(s, number, name)
            s.store.new_session(aid, s._real_now())  # so the account can be signed back into (not purged)
            lid = lister(s, slot, name, "a kite repairer", "a kite owner", hidden="Quillmoor Ltd")
            s.persist_accounts()
        return slot, aid, lid

    def refused(self, seed=7) -> None:
        """A session over the kept database doesn't start: the receipt log is refused."""
        store = AccountStore(self.path)
        try:
            with self.assertRaises(ReceiptLogBroken):
                DemoSession(seed=seed, people=0, real=True, verify=True, agent=None, store=store,
                            account_key=self.key)
        finally:
            store.close()

    def restart(self, s, seed=7) -> DemoSession:
        with s.lock:
            s.persist_accounts()
        s.store.close()
        return real_session(self.path, self.key, seed)


class BoardPersonId(Restarts):
    def test_a_kept_account_has_one_board_id_on_every_seat(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        pid = s.slots[slot].person_id
        self.assertTrue(any(p.fullmatch(pid) for p in usernames.INTERNAL_ID_SHAPES), pid)
        self.assertEqual(pid, s.board_person_id(aid))
        self.assertEqual((s.slots[slot].person.id, s.board.listing(lid).owner_id, s.board.owner_id(lid)),
                         (pid, pid, pid))
        # Seated again in the same session (its seat gone), then after a restart: a new slot, the same board id.
        with s.lock:
            del s.slots[slot]
            again = s.seat(aid)
        self.assertNotEqual(again, slot)
        self.assertEqual((s.slots[again].person_id, s.slots[again].person.id), (pid, pid))
        t = self.restart(s)
        with t.lock:
            back = t.seat(aid)
        self.assertEqual((t.slots[back].person_id, t.slots[back].person.id), (pid, pid))
        t.store.close()

    def test_the_board_id_comes_from_the_key_and_the_account_alone(self):
        s = real_session(self.path, self.key)
        _, aid, _ = self.account_with_listing(s)
        _, other, _ = self.account_with_listing(s, "+15550101", "Pia")
        self.assertNotEqual(s.board_person_id(aid), s.board_person_id(other))
        mine = s.board_person_id(aid)
        s._account_key = secrets.token_bytes(32)
        self.assertNotEqual(s.board_person_id(aid), mine)  # nobody without the account key can work it out
        s.store.close()

    def test_the_board_id_never_reaches_a_phone_or_a_receipt(self):
        s = real_session(self.path, self.key)
        slot, aid, _ = self.account_with_listing(s)
        _, other, _ = self.account_with_listing(s, "+15550101", "Pia")
        ids = [s.board_person_id(aid), s.board_person_id(other), aid, other]
        with s.lock:
            seen = json.dumps([s.phone_state(slot), [r.to_dict() for r in s.warden.receipts],
                               list(s.store.kept_receipts()), s.presenter_view(labels={"A": slot})], default=str)
        for i in ids:
            self.assertNotIn(i, seen)
        s.store.close()

    def test_the_board_id_never_reaches_a_connected_ai(self):
        from tests.mcp_helpers import Client, new_session
        from tests.test_connected import kiln
        s = new_session(people=0)
        a = Client(s, "Odile", known=True)
        la = a.data("save_listing", kiln())["listing"]["listing_id"]
        a.data("start_matching", {"listing_id": la})
        pid = s.slots[a.slot].person_id
        self.assertEqual(pid, s.board_person_id(a.account))
        with s.lock:
            self.assertEqual(s.board.owner_id(la), pid)
        seen = json.dumps([a.data(tool) for tool in ("account", "listings", "matches", "receipts", "connections")])
        self.assertNotIn(pid, seen)
        self.assertNotIn(a.account, seen)


class KeptTables(unittest.TestCase):
    def setUp(self):
        self.store = AccountStore(":memory:")

    def tearDown(self):
        self.store.close()

    def rows(self, sql, args=()):
        with self.store._lock:
            return [tuple(r) for r in self.store._db.execute(sql, args)]

    def receipt(self, seq, prev):
        commitment = secrets.token_hex(32)
        return {"seq": seq, "check": "listing_schema", "result": "pass", "timestamp": NOW, "commitment": commitment,
                "hash": chain_hash(prev, seq, "listing_schema", "pass", NOW, commitment)}

    def test_version_19_and_its_tables(self):
        self.assertEqual(accounts.SCHEMA_VERSION, "19")
        tables = {r[0] for r in self.rows("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({"receipts", "board_events", "account_state", "listing_state", "intros", "messages",
                              "chat_links", "session_state"}, tables)
        doc = accounts.__doc__
        for table in ("receipts", "board_events", "account_state, listing_state", "intros, messages, chat_links",
                      "session_state"):
            self.assertIn(f"\n  {table}", doc)

    def test_an_older_database_gets_the_tables_and_keeps_what_it_held(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            store = AccountStore(path)
            aid = store.create(FACTS, NOW)
            store.close()
            db = sqlite3.connect(path)
            for table in ("chat_links", "messages", "intros", "listing_state", "account_state", "board_events",
                          "session_state", "receipts"):
                db.execute(f"DROP TABLE {table}")
            db.execute("UPDATE meta SET value='18' WHERE key='schema_version'")
            db.commit()
            db.close()
            store = AccountStore(path)
            self.assertIsNotNone(store.get(aid))
            store.keep(account_state=[(aid, {"x": 1})], receipts=[self.receipt(0, GENESIS)])
            self.assertEqual(store.kept()["account_state"], {aid: {"x": 1}})
            with store._lock:
                self.assertEqual(store._db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0],
                                 "19")
            store.close()

    def test_receipts_are_insert_only_and_in_order(self):
        r0 = self.receipt(0, GENESIS)
        r1 = self.receipt(1, r0["hash"])
        self.store.keep(receipts=[r0, r1])
        self.assertEqual(list(self.store.kept_receipts()), [r0, r1])
        self.assertEqual(self.store.receipt_count(), 2)
        for sql in ("UPDATE receipts SET result='fail' WHERE seq=0", "DELETE FROM receipts WHERE seq=1",
                    "DELETE FROM receipts", "INSERT INTO receipts VALUES (5, 'x', 'pass', 't', 'c', 'h')",
                    "INSERT OR REPLACE INTO receipts VALUES (0, 'x', 'pass', 't', 'c', 'h')"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                self.store._write(sql)
        self.assertEqual(list(self.store.kept_receipts()), [r0, r1])
        # A batch with a receipt out of order keeps nothing of the batch.
        aid = self.store.create(FACTS, NOW)
        with self.assertRaises(StoreError):
            self.store.keep(receipts=[self.receipt(3, r1["hash"])], account_state=[(aid, {"x": 1})])
        self.assertEqual(self.store.kept()["account_state"], {})
        self.assertEqual(self.store.receipt_count(), 2)

    def test_kept_receipts_read_a_page_at_a_time(self):
        prev, made = GENESIS, []
        for n in range(7):
            made.append(self.receipt(n, prev))
            prev = made[-1]["hash"]
        self.store.keep(receipts=made)
        self.store.RECEIPTS_PAGE = 3
        self.assertEqual(list(self.store.kept_receipts()), made)

    def fill(self):
        """Two accounts with every kind of kept row, an introduction between them, and one with a simulated person."""
        a, b = self.store.create(bare("Ada"), NOW), self.store.create(bare("Bea"), NOW)
        self.store.keep(
            board_events=[(1, "put", a, "La", {"fields": ["hidden value"]}), (2, "person", a, "Pa", {"v": 1}),
                          (3, "put", b, "Lb", {"fields": []}), (4, "withdraw", a, "La", None)],
            account_state=[(a, {"info": ["mine"]}), (b, {"info": ["hers"]})],
            listing_state=[("La", a, {"chat": ["hello"]}), ("Lb", b, {"chat": []})],
            intros=[("i0001", a, b, {"decisions": {}}), ("i0002", a, None, {"decisions": {}}),
                    ("i0003", None, b, {"decisions": {}})],
            messages=[("i0001", 0, {"text": "hi"}), ("i0001", 1, {"text": "hey"}), ("i0002", 0, {"text": "yo"})],
            chat_links=[("d1", a, "i0001", {"wid": "w"}), ("d2", b, "i0003", {"wid": "v"})],
            session_state=[("next_intro", 4)],
            receipts=[self.receipt(0, GENESIS)])
        return a, b

    def test_kept_rows_round_trip(self):
        a, b = self.fill()
        kept = self.store.kept()
        self.assertEqual([e[:4] for e in kept["board_events"]],
                         [(1, "put", a, "La"), (2, "person", a, "Pa"), (3, "put", b, "Lb"), (4, "withdraw", a, "La")])
        self.assertEqual(kept["board_events"][0][4], {"fields": ["hidden value"]})
        self.assertIsNone(kept["board_events"][3][4])
        self.assertEqual(kept["account_state"], {a: {"info": ["mine"]}, b: {"info": ["hers"]}})
        self.assertEqual(kept["messages"]["i0001"], [(0, {"text": "hi"}), (1, {"text": "hey"})])
        self.assertEqual(kept["session_state"], {"next_intro": 4})
        # Saved again: bodies change, rows don't multiply, and a row never moves to another account.
        self.store.keep(account_state=[(a, {"info": []})], listing_state=[("La", b, {"stolen": True})],
                        intros=[("i0001", b, a, {"swapped": True})], session_state=[("next_intro", 5)])
        kept = self.store.kept()
        self.assertEqual(kept["account_state"][a], {"info": []})
        self.assertEqual([x for x in kept["listing_state"] if x[0] == "La"], [("La", a, {"chat": ["hello"]})])
        self.assertEqual([x for x in kept["intros"] if x[0] == "i0001"], [("i0001", a, b, {"decisions": {}})])
        self.assertEqual(kept["session_state"], {"next_intro": 5})
        with self.assertRaises(StoreError):
            self.store.keep(intros=[("i0009", None, None, {})])  # only with a kept account on it
        with self.assertRaises(StoreError):
            self.store.keep(session_state=[("x", object())])  # plain JSON only
        # Dropped: an introduction takes its messages and chat links with it.
        self.store.keep(drop_intros=["i0001"], drop_listings=["Lb"], drop_chat_links=["d2"])
        kept = self.store.kept()
        self.assertNotIn("i0001", kept["messages"])
        self.assertEqual([x[0] for x in kept["chat_links"]], [])
        self.assertEqual([x[0] for x in kept["listing_state"]], ["La"])

    def test_the_kept_board_is_cut_to_what_restoring_it_needs(self):
        a = self.store.create(bare("Ada"), NOW)

        def put(change, lid, secret):
            return (change, "put", a, lid, {"person": {"id": "Pa", "v": change}, "listing": {"secret": secret}})
        self.store.keep(board_events=[put(1, "L1", "first"), put(2, "L2", "old"), put(3, "L2", "new")],
                        listing_state=[("L1", a, {}), ("L2", a, {})])

        def board():
            return [(e[0], e[1], e[3], e[4]) for e in self.store.kept()["board_events"]]
        # Something kept is read at change 2: the version live then stays.
        self.store.keep(compact=lambda intros, listings: {"L2": {2}})
        self.assertEqual([e[:3] for e in board()], [(1, "put", "L1"), (2, "put", "L2"), (3, "put", "L2")])
        # Nothing is: the earlier version becomes its person's facts alone, at its own change.
        self.store.keep(compact=lambda intros, listings: {})
        self.assertEqual(board(), [(1, "put", "L1", put(1, "L1", "first")[4]), (2, "person", "Pa", {"id": "Pa", "v": 2}),
                                   (3, "put", "L2", put(3, "L2", "new")[4])])
        # L1 deleted, off its phone and read at by nothing: none of it stays, nor the facts before the first put kept.
        self.store.keep(board_events=[(4, "withdraw", a, "L1", None)], drop_listings=["L1"],
                        compact=lambda intros, listings: {})
        self.assertEqual([e[:3] for e in board()], [(3, "put", "L2")])
        self.assertNotIn("old", json.dumps(board()))
        # What the function is given: the kept introductions' and listings' bodies.
        seen = []
        self.store.keep(compact=lambda intros, listings: seen.append((intros, listings)) or {})
        self.assertEqual(seen, [([], [("L2", {})])])

    def test_a_damaged_row_restores_nothing(self):
        a, _ = self.fill()
        self.store._write("UPDATE account_state SET body='{not json' WHERE account_id=?", (a,))
        with self.assertRaises(StoreError):
            self.store.kept()

    def test_deleting_an_account_removes_every_kept_row_about_it(self):
        a, b = self.fill()
        self.assertTrue(self.store.delete(a, NOW))
        for table, column in (("board_events", "account_id"), ("account_state", "account_id"),
                              ("listing_state", "account_id"), ("intros", "a_account"), ("intros", "b_account"),
                              ("chat_links", "account_id")):
            self.assertEqual(self.rows(f"SELECT * FROM {table} WHERE {column}=?", (a,)), [], table)
        self.assertEqual(self.rows("SELECT intro_id FROM intros"), [("i0003",)])  # its introductions went with it
        self.assertEqual(self.rows("SELECT * FROM messages"), [])  # and their messages
        self.assertEqual(self.rows("SELECT digest FROM chat_links"), [("d2",)])
        self.assertEqual(self.rows("SELECT account_id FROM account_state"), [(b,)])  # the other account keeps its own
        self.assertEqual(self.store.receipt_count(), 1)  # the public log stays: it holds no content
        self.assertEqual(self.rows("PRAGMA secure_delete"), [(1,)])
        # A late save about the deleted account brings nothing back, and doesn't stop the rest of the batch.
        self.store.keep(account_state=[(a, {"back": True}), (b, {"info": []})],
                        board_events=[(9, "put", a, "Lc", {})], listing_state=[("Lc", a, {})],
                        intros=[("i0001", a, b, {})], messages=[("i0001", 2, {"text": "late"})],
                        chat_links=[("d3", a, "i0003", {})])
        kept = self.store.kept()
        self.assertEqual(kept["account_state"], {b: {"info": []}})
        self.assertEqual([e[0] for e in kept["board_events"]], [3])
        self.assertEqual(([x[0] for x in kept["intros"]], kept["messages"], [x[0] for x in kept["chat_links"]]),
                         (["i0003"], {}, ["d2"]))

    def test_kept_rows_need_the_key_they_were_kept_with(self):
        key, other = secrets.token_bytes(32), secrets.token_bytes(32)
        for table in ("account_state", "listing_state", "board_events", "intros"):
            with self.subTest(table):
                store = AccountStore(":memory:")
                aid = store.create(bare(), NOW)
                self.assertTrue(store.check_key(key))  # nothing keyed yet: any key, remembered
                rows = {"account_state": {"account_state": [(aid, {})]},
                        "listing_state": {"listing_state": [("La", aid, {})]},
                        "board_events": {"board_events": [(1, "person", aid, "P0", {})]},
                        "intros": {"intros": [("i0001", aid, None, {})]}}[table]
                store.keep(**rows)
                self.assertFalse(store.check_key(other))
                self.assertTrue(store.check_key(key))
                store.close()


class ReceiptLog(Restarts):
    def test_the_log_continues_across_restarts_and_verifies_end_to_end(self):
        s = real_session(self.path, self.key)
        self.account_with_listing(s)
        made = s.warden.receipts_in_log
        self.assertEqual(s.store.receipt_count(), made)
        t = self.restart(s)
        self.assertEqual(t.warden._receipts_before, made)
        first = t.warden.receipts[0]
        kept = list(t.store.kept_receipts())
        self.assertEqual((first.seq, kept[-1]["seq"] + 1), (made, made))  # the next one, linked to the last kept
        self.assertEqual(first.hash, chain_hash(kept[-1]["hash"], first.seq, first.check, first.result,
                                                first.timestamp, first.commitment))
        self.account_with_listing(t, "+15550101", "Pia")
        u = self.restart(t)
        whole = list(u.store.kept_receipts())
        self.assertEqual(verify_chain(whole), (True, -1))
        self.assertEqual([r["seq"] for r in whole], list(range(len(whole))))
        self.assertGreater(len(whole), made)
        with u.lock:
            u.persist_accounts()
        report = u._leak_report()
        self.assertEqual([f for f in report["findings"] if f["audit"] in ("A5", "A6")], [])
        u.store.close()

    def tamper(self, sql):
        db = sqlite3.connect(self.path)
        db.execute("DROP TRIGGER receipts_never_changed")
        db.execute("DROP TRIGGER receipts_never_deleted")
        db.execute(sql)
        db.commit()
        db.close()

    def kept_log(self):
        s = real_session(self.path, self.key)
        self.account_with_listing(s)
        s.store.close()
        store = AccountStore(self.path)
        log = list(store.kept_receipts())
        store.close()
        return log

    def test_a_broken_log_stops_the_server_and_is_never_started_again(self):
        for sql in ("UPDATE receipts SET commitment='{}' WHERE seq=1".format("0" * 64),
                    "UPDATE receipts SET result='fail' WHERE seq=0",
                    "DELETE FROM receipts WHERE seq=2",
                    "UPDATE receipts SET timestamp='2020-01-01T00:00:00Z' WHERE seq=(SELECT MAX(seq) FROM receipts)"):
            with self.subTest(sql):
                self.tearDown()
                self.setUp()
                self.kept_log()
                self.tamper(sql)
                store = AccountStore(self.path)
                before = list(store.kept_receipts())
                store.close()
                self.refused()
                err = io.StringIO()
                env = {"BELONG_DB": str(self.path), "BELONG_ACCOUNT_KEY": self.key.hex()}
                with redirect_stderr(err), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop:
                    server.open_accounts(DemoSession(seed=7, people=0, real=True, agent=None), env,
                                         Path(self.tmp.name) / "out")
                self.assertEqual(stop.exception.code, 78)
                self.assertIn("broken receipt log", err.getvalue())
                store = AccountStore(self.path)
                self.assertEqual(list(store.kept_receipts()), before)  # nothing added, nothing started again
                store.close()

    def test_the_log_is_continued_only_under_its_own_seed(self):
        log = self.kept_log()
        self.refused(seed=8)
        again = real_session(self.path, self.key, seed=7)
        self.assertEqual(again.warden._receipts_before, len(log))
        again.store.close()

    def test_sessions_that_keep_nothing_more_write_no_receipts(self):
        store = AccountStore(self.path)
        s = DemoSession(seed=7, agent=None, people=0, store=store, account_key=self.key)  # the demo over a store
        s.run_inline = True
        with s.lock:
            slot, aid = sign_up_sms(s)
            lister(s, slot, "Odile", "a kite repairer", "a kite owner")
            s.persist_accounts()
        self.assertFalse(s.keeps_session)
        self.assertEqual(store.receipt_count(), 0)
        store.close()


def view(s, slot) -> dict:
    """A phone's own view, but its seat (a new random slot after every restart)."""
    return {k: v for k, v in s.phone_state(slot).items() if k != "slot"}


class KeptListings(Restarts):
    """Listings and everything a person's own phone holds come back after a restart as they were (TRUST.md #75)."""

    def kept_rows(self, sql, args=()):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def test_a_listing_comes_back_as_it_was(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)  # live, with a hidden detail
        with s.lock:
            s.set_prefs(slot, lid, {"notify_close": True})
            draft = s.new_listing(slot)  # a second listing, a draft its agent is still writing
        s.agent_message(slot, "I'm looking for a cello teacher in Lyon", listing_id=draft)
        with s.lock:
            st = s.slots[slot]
            mine, other = st.listing(lid), st.listing(draft)
            before, board_before = view(s, slot), s.board.listing(lid)
            changes, chat = s.board.changes, [dict(e) for e in other.chat]
            self.assertTrue(mine.has_profile and mine.prefs["notify_close"])
        again = self.restart(s)
        with again.lock:
            found = again.seats[aid]
            st = again.slots[found]
            self.assertNotEqual(found, slot)  # a new seat, as ever
            self.assertEqual(view(again, found), before)  # everything its phone showed, as it was
            self.assertEqual([x.id for x in st.listings], [lid, draft])
            self.assertEqual(again.board.listing(lid), board_before)  # the same version, hidden detail and all
            self.assertEqual(again.board.listing(lid).hidden(), {"employer": "Quillmoor Ltd"})
            self.assertEqual(again.board.changes, changes)  # every change number as it was (outputs are read by them)
            self.assertNotIn(draft, again.board)  # a draft stays a draft
            back = st.listing(draft)
            self.assertEqual(([dict(e) for e in back.chat], back.draft), (chat, other.draft))
            self.assertEqual((st.listing(lid).prefs["notify_close"], st.listing(lid).has_profile), (True, True))
            self.assertFalse(back.agent_busy)
            self.assertTrue(again._leak_report()["ok"])
            # A restored listing goes on as any other: its next update is checked and goes live.
            again.set_prefs(found, lid, {"notify_close": False})
            self.assertFalse(again.board.listing(lid).notify_close)
        again.store.close()

    def test_chats_main_chat_and_your_info_come_back_with_their_order(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        s.agent_message(slot, "Make it about kites in Lyon", listing_id=lid)
        s.main_message(slot, "Show my listings")
        s.info_message(slot, "I live in Lyon, France")
        with s.lock:
            st = s.slots[slot]
            chats = {name: ([dict(e) for e in getattr(st, name)], getattr(st, name).seqs())
                     for name in ("main_chat", "info_chat")}
            listing_chat = ([dict(e) for e in st.listing(lid).chat], st.listing(lid).chat.seqs())
            info, conversation = list(st.info), list(st.main_conversation)
            self.assertTrue(info, "the rules agent kept something for their info")
        again = self.restart(s)
        with again.lock:
            st = again.slots[again.seats[aid]]
            for name, kept in chats.items():
                self.assertEqual(([dict(e) for e in getattr(st, name)], getattr(st, name).seqs()), kept, name)
            self.assertEqual(([dict(e) for e in st.listing(lid).chat], st.listing(lid).chat.seqs()), listing_chat)
            self.assertEqual((st.info, st.main_conversation), (info, conversation))
            newest = max(chats["main_chat"][1] + listing_chat[1] + chats["info_chat"][1])
            st.main_chat.append({"from": "agent", "text": "Still here."})
            self.assertGreater(st.main_chat.seqs()[-1], newest)  # said after everything kept
        again.store.close()

    def test_a_kept_main_chat_entry_passes_the_wardens_rule_again(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        s.store.close()
        db = sqlite3.connect(self.path)
        body = json.loads(db.execute("SELECT body FROM account_state WHERE account_id=?", (aid,)).fetchone()[0])
        body["main_chat"]["entries"].append({"from": "agent", "text": "planted", "cards": [{"kind": 5}]})
        body["main_chat"]["seqs"].append(body["main_chat"]["seqs"][-1] + 1)
        db.execute("UPDATE account_state SET body=? WHERE account_id=?", (json.dumps(body), aid))
        db.commit()
        db.close()
        with redirect_stderr(io.StringIO()):
            again = real_session(self.path, self.key)
        with again.lock:
            last = again.slots[again.seats[aid]].main_chat[-1]
            self.assertEqual(last, {"from": "agent", "text": APP_ENTRY_REFUSED})  # the fixed line, never the entry
        again.store.close()

    def test_settings_usage_and_the_update_limit_survive(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            st = s.slots[slot]
            s.set_settings(slot, {"always_close": True})
            s._charge(st, 1234, st.main_chat)
            accepted = 0
            for n in range(20):  # updates until the Warden's daily limit for the listing refuses one
                s.submit(slot, {"intent_text": f"Looking for a kite owner in Lyon, take {n}.", "exactness": 0.6,
                                "fields": [{"key": f.key, "value": f.value, "visibility": f.visibility}
                                           for f in s.board.listing(lid).fields]}, lid)
                if not st.listing(lid).entry["accepted"]:
                    break
                accepted += 1
            self.assertIn("too many listing updates today", st.listing(lid).entry["problems"])
            used, version = st.used, s.board.listing(lid).version
        again = self.restart(s)
        with again.lock:
            found = again.seats[aid]
            st = again.slots[found]
            self.assertEqual((st.settings["always_close"], st.used, st.usage_day), (True, used, s._real_now()[:10]))
            again.submit(found, {"intent_text": "Looking for a kite owner in Lyon, once more.", "exactness": 0.6,
                                 "fields": [{"key": f.key, "value": f.value, "visibility": f.visibility}
                                            for f in again.board.listing(lid).fields]}, lid)
            self.assertFalse(st.listing(lid).entry["accepted"])  # a restart never gives a fresh day
            self.assertIn("too many listing updates today", st.listing(lid).entry["problems"])
            self.assertEqual(again.board.listing(lid).version, version)
        again.store.close()

    def test_a_deleted_account_leaves_no_row_and_comes_back_as_nothing(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        other_slot, other, other_lid = self.account_with_listing(s, "+15550101", "Bea")
        with s.lock:
            s.delete_account(slot)
            s.persist_accounts()
        for table in ("board_events", "account_state", "listing_state"):
            self.assertEqual(self.kept_rows(f"SELECT * FROM {table} WHERE account_id=?", (aid,)), [], table)
        self.assertEqual(self.kept_rows("SELECT listing_id FROM listing_state"), [(other_lid,)])
        again = self.restart(s)
        with again.lock:
            self.assertNotIn(aid, again.seats)
            self.assertFalse(again.board.ever_held(lid))  # nothing of it on the board, not even its history
            self.assertIn(other_lid, again.board)
            self.assertEqual([x.id for x in again.slots[again.seats[other]].listings], [other_lid])
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_deleted_listing_stays_deleted(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            s.delete_listing(slot, lid)
            s.persist_accounts()
        self.assertEqual(self.kept_rows("SELECT * FROM listing_state WHERE listing_id=?", (lid,)), [])
        again = self.restart(s)
        with again.lock:
            self.assertEqual(again.slots[again.seats[aid]].listings, [])
            # Nothing of it kept (nothing kept is read at it): not on the board, not even its history; a new listing's
            # id is random and never one the board or a phone holds (new_listing_id).
            self.assertNotIn(lid, again.board)
            self.assertFalse(again.board.ever_held(lid))
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def database_bytes(self) -> bytes:
        """The database file and its write-ahead files as they are on disk."""
        return b"".join(Path(str(self.path) + suffix).read_bytes() for suffix in ("", "-wal")
                        if Path(str(self.path) + suffix).exists())

    def test_a_deleted_listings_hidden_details_leave_the_database(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)  # a hidden employer, Quillmoor Ltd
        with s.lock:
            other = lister(s, slot, "Odile", "a cello teacher", "a cellist")  # another listing of theirs stays
        self.assertTrue(any("Quillmoor" in (r[0] or "") for r in self.kept_rows("SELECT body FROM board_events")))
        with s.lock:
            s.delete_listing(slot, lid)
            s.persist_accounts()
        for table in ("board_events", "listing_state", "account_state"):
            self.assertFalse([r for r in self.kept_rows(f"SELECT * FROM {table}") if "Quillmoor" in json.dumps(r)],
                             table)
        self.assertEqual(self.kept_rows("SELECT * FROM board_events WHERE subject=?", (lid,)), [])
        s.store.close()
        self.assertNotIn(b"Quillmoor", self.database_bytes())  # overwritten on disk, not only out of the table
        again = real_session(self.path, self.key)
        with again.lock:
            self.assertFalse(again.board.ever_held(lid))
            self.assertIn(other, again.board)
            self.assertEqual([x.id for x in again.slots[again.seats[aid]].listings], [other])
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_detail_taken_off_a_listing_leaves_the_database(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            st = s.slots[slot]
            s.submit(slot, {"intent_text": "Looking for a kite owner in Lyon.", "exactness": 0.6,
                            "fields": [{"key": f.key, "value": f.value, "visibility": f.visibility}
                                       for f in s.board.listing(lid).fields if f.key != "employer"]}, lid)
            self.assertTrue(st.listing(lid).entry["accepted"])
            self.assertEqual(s.board.listing(lid).hidden(), {})
            version, changes = s.board.listing(lid).version, s.board.changes
            s.persist_accounts()
        self.assertFalse([r for r in self.kept_rows("SELECT body FROM board_events") if "Quillmoor" in (r[0] or "")])
        self.assertEqual([k for k, in self.kept_rows("SELECT kind FROM board_events WHERE account_id=? ORDER BY "
                                                     "change", (aid,))], ["put"])  # nothing before it is read
        s.store.close()
        self.assertNotIn(b"Quillmoor", self.database_bytes())  # overwritten on disk, not only out of the table
        again = real_session(self.path, self.key)
        with again.lock:
            self.assertEqual((again.board.listing(lid).version, again.board.listing(lid).hidden()), (version, {}))
            self.assertEqual(again.board.changes, changes)
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_listing_withdrawn_but_still_on_the_phone_comes_back_once(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:  # taken off the board by the Warden (a re-check it no longer passes, say), still on the phone
            s.warden.withdraw(s.board.person(lid), lid, s.board)
            s.persist_accounts()
        for _ in range(3):
            s = self.restart(s)
            with s.lock:
                st = s.slots[s.seats[aid]]
                self.assertEqual(len(st.listings), 1)  # never a second copy of it
                self.assertEqual(len(self.kept_rows("SELECT * FROM listing_state WHERE account_id=?", (aid,))), 1)
                self.assertTrue(s._leak_report()["ok"])
        s.store.close()

    def test_a_turn_of_the_main_or_info_agent_running_at_a_stop_is_kept_as_it_was_before_it(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            st = s.slots[slot]
            for busy, name, start in (("main_busy", "main_conversation", "main_turn_start"),
                                      ("info_busy", "info_conversation", "info_turn_start")):
                before = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "done"}]
                setattr(st, name, before + [{"role": "user", "content": "Show my listings"},
                                            {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]}])
                setattr(st, start, len(before))
                setattr(st, busy, True)  # a tool call made, its result not yet back
        server.stop_cleanly(s)
        again = real_session(self.path, self.key)
        with again.lock:
            st = again.slots[again.seats[aid]]
            for name in ("main_conversation", "info_conversation"):
                self.assertEqual(getattr(st, name), [{"role": "user", "content": "earlier"},
                                                     {"role": "assistant", "content": "done"}], name)
            self.assertFalse(st.main_busy or st.info_busy)
        again.store.close()

    def test_a_save_pressed_during_an_agent_turn_cut_off_by_a_stop_goes_to_the_warden_after_it(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            mine = s.slots[slot].listing(lid)
            version = s.board.listing(lid).version
            mine.draft["intent_text"] = "Looking for a kite owner in Lyon, weekends too."
            mine.agent_busy, mine.agent_turn_start, mine.save_after = True, len(mine.agent_conversation), True
        server.stop_cleanly(s)
        again = real_session(self.path, self.key)
        with again.lock:
            mine = again.slots[again.seats[aid]].listing(lid)
            self.assertFalse(mine.save_after or mine.agent_busy)
            self.assertTrue(mine.entry["accepted"])
            self.assertEqual(again.board.listing(lid).intent_text, "Looking for a kite owner in Lyon, weekends too.")
            self.assertGreater(again.board.listing(lid).version, version)
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_an_accounts_facts_are_kept_with_the_board_in_one_transaction(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            st = s.slots[slot]
            s.set_settings(slot, {"always_close": True})
            real_keep = s.store.keep

            def failing(**batch):
                self.assertTrue(batch["facts"])  # the changed facts go in the batch, never on their own
                raise StoreError("That wasn't kept: disk full")
            s.store.keep = failing
            with redirect_stderr(io.StringIO()):
                s.persist_accounts()
            self.assertFalse(s.store.get(aid)["settings"].get("always_close"))  # nothing of it written
            s.store.keep = real_keep
            s.persist_accounts()  # tried again, all of it
            self.assertTrue(s.store.get(aid)["settings"]["always_close"])
            self.assertEqual(st.persisted, s.account_facts(st))
        s.store.close()

    def test_a_receipt_a_read_makes_is_kept_before_the_reply(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            count = s.store.receipt_count()
            s.keep_receipts_now()  # nothing new: nothing written
            self.assertEqual(s.store.receipt_count(), count)
            s.warden._receipt("suggestion", True, {"x": 1})  # as a phone view's suggestion check makes one
            s.keep_receipts_now()
            self.assertEqual(s.store.receipt_count(), count + 1)
        s.store.close()

    def test_a_kept_board_row_out_of_shape_or_place_stops_the_server(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        _, bea, _ = self.account_with_listing(s, "+15550101", "Bea")
        s.store.close()
        good = self.kept_rows("SELECT change, body FROM board_events WHERE kind='put' AND account_id=?", (aid,))[0]
        for name, sql, args in (
                ("a field of another type", "UPDATE board_events SET body=? WHERE change=?",
                 (good[1].replace('"version": 1', '"version": "1"'), good[0])),
                ("a listing kept under another account", "UPDATE board_events SET account_id=? WHERE change=?",
                 (bea, good[0])),
                ("an extra field", "UPDATE board_events SET body=? WHERE change=?",
                 (json.dumps({**json.loads(good[1]), "more": 1}), good[0]))):
            with self.subTest(name):
                db = sqlite3.connect(self.path)
                db.execute("SAVEPOINT x")
                db.execute(sql, args)
                db.commit()
                store = AccountStore(self.path)
                try:
                    with self.assertRaises(KeptStateBroken):
                        DemoSession(seed=7, people=0, real=True, verify=True, agent=None, store=store,
                                    account_key=self.key)
                finally:
                    store.close()
                db.execute("UPDATE board_events SET account_id=?, body=? WHERE change=?", (aid, good[1], good[0]))
                db.commit()
                db.close()
        again = real_session(self.path, self.key)  # put right: it starts
        self.assertIn(lid, again.board)
        again.store.close()

    def test_test_people_are_never_kept_and_come_back_from_their_spec(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        spec = [{"name": "Sam Fuchsia", "gender": "man", "birthday": "1990-04-02", "listing": {
            "intent_text": "Looking for a kite repairer in Lyon.", "exactness": 0.6, "fields": [
                {"key": k, "value": v, "visibility": "shown"} for k, v in
                {"first_name": "Sam", "country": "France", "city": "Lyon", "seeking": "a kite repairer",
                 "offering": "a kite"}.items()]}}]
        with s.lock:
            self.assertEqual(s.add_test_people(spec)[0], 1)
            s.persist_accounts()
        self.assertEqual(self.kept_rows("SELECT * FROM board_events WHERE subject LIKE 'test%'"), [])
        again = self.restart(s)
        with again.lock:
            self.assertNotIn("test1", again.board)
            again.add_test_people(spec)  # as the server does after opening the accounts
            self.assertIn("test1", again.board)
            self.assertIn(lid, again.board)
            self.assertGreater(again.board.events()[-1][0], max(c for c, *_ in again.store.kept()["board_events"]))
        again.store.close()

    def test_test_peoples_admissions_are_receipted_apart_and_never_kept(self):
        spec = [{"name": "Sam Fuchsia", "gender": "man", "birthday": "1990-04-02", "listing": {
            "intent_text": "Looking for a kite repairer in Lyon.", "exactness": 0.6, "fields": [
                {"key": k, "value": v, "visibility": "shown"} for k, v in
                {"first_name": "Sam", "country": "France", "city": "Lyon", "seeking": "a kite repairer",
                 "offering": "a kite"}.items()]}}]
        s = real_session(self.path, self.key)
        self.account_with_listing(s)
        for _ in range(3):  # every start admits them again; the kept log never grows by it
            with s.lock:
                s.persist_accounts()
                kept_before = s.store.receipt_count()
                in_log = s.warden.receipts_in_log
                self.assertEqual(s.add_test_people(spec)[0], 1)
                self.assertEqual(s.warden.receipts_in_log, in_log)  # nothing of theirs in the kept log
                apart = s.warden.receipts_apart
                self.assertIn("listing_schema", [r.check for r in apart])  # receipted all the same
                self.assertEqual(verify_chain([r.to_dict() for r in apart]), (True, -1))  # from the genesis hash
                s.persist_accounts()
                self.assertEqual(s.store.receipt_count(), kept_before)
                self.assertTrue(s._leak_report()["ok"])
            s = self.restart(s)
        # A6 reads the log apart as a chain of its own: one broken in it is found.
        with s.lock:
            s.add_test_people(spec)
            r = s.warden.receipts_apart[1]
            s.warden.receipts_apart[1] = replace(r, result="fail" if r.result == "pass" else "pass")
            self.assertIn("the receipt log apart is broken at receipt 1",
                          [f["detail"] for f in s._leak_report()["findings"] if f["audit"] == "A6"])
        s.store.close()

    def test_a_clean_stop_keeps_what_changed_since_the_last_save(self):
        s = real_session(self.path, self.key)
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            s.slots[slot].main_chat.append({"from": "agent", "text": "Said just before the stop."})  # not saved yet
        server.stop_cleanly(s)  # what serve() does on SIGTERM (every deploy) or Ctrl+C
        with self.assertRaises(Exception):
            s.store.count()  # closed
        again = real_session(self.path, self.key)
        with again.lock:
            self.assertEqual(again.slots[again.seats[aid]].main_chat[-1]["text"], "Said just before the stop.")
        again.store.close()

    def test_only_a_session_of_real_accounts_keeps_listings(self):
        store = AccountStore(self.path)
        s = DemoSession(seed=7, agent=None, store=store, account_key=self.key)  # the demo's own, over a store
        s.run_inline = True
        with s.lock:
            slot, aid = sign_up_sms(s)
            s.store.new_session(aid, s._real_now())
            lister(s, slot, "Odile", "a kite repairer", "a kite owner")
            s.persist_accounts()
        for table in ("board_events", "account_state", "listing_state"):
            self.assertEqual(self.kept_rows(f"SELECT * FROM {table}"), [], table)
        store.close()


def judged_session(path, key) -> DemoSession:
    """A session of real accounts matched by a stub Matchmaker AI under which a simulated test person's wants are only
    nearly met (so a match with them is a close match, one way to them). No network."""
    from tests.test_test_people import nearly_for_test_person
    s = DemoSession(seed=5, people=0, real=True, verify=False, agent=None, store=AccountStore(path), account_key=key,
                    matchmaker=nearly_for_test_person, embedder=probe.stand_in_embedder)
    s.run_inline = True
    s.plan_numbers["pow_bits"] = 8
    return s


def noor(offering="a chess partner") -> dict:
    """A simulated test person who looks for a go teacher and offers a chess partner, with a hidden detail."""
    from tests.test_test_people import person
    tester = person(name="Noor", wants="a go teacher")
    tester["listing"]["fields"] = [f for f in tester["listing"]["fields"] if f["key"] != "offering"] + [
        {"key": "offering", "value": offering, "visibility": "shown"},
        {"key": "employer", "value": "Quillmoor Works", "visibility": "hidden"}]
    return tester


class KeptMatches(Restarts):
    """Matches, answers, connections, messages, chat links and the Warden's counters come back after a restart, each
    introduction issued again by the Warden from the board as it was put back, never from views read off the disk
    (TRUST.md #75)."""

    kept_rows = KeptListings.kept_rows

    def session(self) -> DemoSession:
        s = DemoSession(seed=7, people=0, real=True, verify=False, agent=None, store=AccountStore(self.path),
                        account_key=self.key)
        s.run_inline = True
        return s

    def restart(self, s, seed=7) -> DemoSession:
        with s.lock:
            s.persist_accounts()
        s.store.close()
        return self.session()

    def account_with_listing(self, s, number=None, name="Odile"):
        """An account (through the compute puzzle, so any number of them) with a live listing: (slot, account, listing)."""
        with s.lock:
            s.plan_numbers["pow_bits"] = 8
            slot = probe._real_account(s, name)
            aid = s.account_of[slot]
            s.store.new_session(aid, s._real_now())
            lid = lister(s, slot, name, "a kite repairer", "a kite owner", hidden="Quillmoor Ltd")
            s.persist_accounts()
        return slot, aid, lid

    def matched(self, s):
        """Two accounts whose listings match (the rules), introduced: (slot a, account a, listing a, slot b, account b,
        listing b, intro id)."""
        a, aid, la = self.account_with_listing(s)
        b, bid, lb = self.account_with_listing(s, "+15550101", "Bea")
        with s.lock:
            s.submit(b, {"intent_text": "Looking for a kite owner in Lyon.", "exactness": 0.6, "fields": [
                {"key": k, "value": v, "visibility": "shown"} for k, v in
                {"first_name": "Bea", "country": "France", "city": "Lyon", "seeking": "a kite owner",
                 "offering": "a kite repairer"}.items()]}, lb)
            s.run_matchmaker()
            intro = next(i for i in s.intros.values() if {i.person_a, i.person_b} == {la, lb})
            s.persist_accounts()
        return a, aid, la, b, bid, lb, intro.intro_id

    def intros_of(self, s, slot):
        return [i for l in s.phone_state(slot)["listings"] for i in l["intros"]]

    def test_a_match_comes_back_with_the_same_views_and_answers(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        s.decide(a, iid, True)
        with s.lock:
            seen = (self.intros_of(s, a), self.intros_of(s, b))
            views, reasons = s.intros[iid].to_dict(), s.intro_reasons[iid]
            self.assertTrue(seen[0] and seen[1])
        again = self.restart(s)
        with again.lock:
            na, nb = again.seats[aid], again.seats[bid]
            self.assertEqual((self.intros_of(again, na), self.intros_of(again, nb)), seen)
            self.assertEqual(again.intros[iid].to_dict(), views)
            self.assertEqual(again.intro_reasons[iid], reasons)
            self.assertEqual(again.decisions, {(iid, la): True})  # the one answer given, and only it
            self.assertFalse(again.warden.is_connected(iid))
            self.assertIn("introduction_restored", [r.check for r in again.warden.receipts])
            self.assertTrue(again._leak_report()["ok"])
        again.decide(nb, iid, True)  # the other answers after the restart: now they are connected
        with again.lock:
            self.assertTrue(again.warden.is_connected(iid))
            self.assertEqual(self.intros_of(again, na)[0]["status"], "connected")
            again.persist_accounts()
        third = self.restart(again)
        with third.lock:
            self.assertTrue(third.warden.is_connected(iid))  # still connected after another restart
            self.assertIn(frozenset((la, lb)), third.connections)
            self.assertEqual(self.intros_of(third, third.seats[bid])[0]["status"], "connected")
            self.assertTrue(third._leak_report()["ok"])
        third.store.close()

    def test_the_other_side_sees_the_same_match_before_and_after_a_restart_once_a_listing_is_deleted(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        with s.lock:
            s.delete_listing(a, la)
            seen = self.intros_of(s, b)
            s.persist_accounts()
        self.assertTrue(seen)
        again = self.restart(s)
        with again.lock:
            self.assertEqual(self.intros_of(again, again.seats[bid]), seen)
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_detail_hidden_since_the_match_is_not_shown_after_a_restart(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        with s.lock:
            self.assertIn("Lyon", json.dumps(self.intros_of(s, b)[0]["view"]["fields"]["city"]))
            # The city hidden on the board, with this session's own reissue left out, so its stored introduction still
            # shows it: only the restore's own reissue can take it away.
            s._refresh_intros = lambda listing_id: None
            s.submit(a, {"intent_text": "Looking for a kite repairer in Lyon.", "exactness": 0.6, "fields": [
                {"key": f.key, "value": f.value, "visibility": "hidden" if f.key == "city" else f.visibility}
                for f in s.board.listing(la).fields]}, la)
            self.assertEqual(s.board.listing(la).hidden().get("city"), "Lyon")
            self.assertIn("city", self.intros_of(s, b)[0]["view"]["fields"])
            s.persist_accounts()
        self.assertNotIn(b'"a_view"', b"".join(r[0].encode() for r in self.kept_rows("SELECT body FROM intros")))
        again = self.restart(s)
        with again.lock:
            view = self.intros_of(again, again.seats[bid])[0]["view"]
            self.assertNotIn("city", view["fields"])  # hidden since: never on anyone's screen again
            self.assertIn("Odile", json.dumps(view["fields"]["first_name"]))
            self.assertNotIn("Lyon", json.dumps(again.intros[iid].b_view if again.intros[iid].person_a == la
                                                else again.intros[iid].a_view))
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_version_a_kept_match_was_made_from_stays_until_the_match_goes(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        with s.lock:
            made_at = s.intros[iid].board_change
            for n in range(2):  # two updates after the match: only the version it was made from is read at
                s.submit(a, {"intent_text": f"Looking for a kite repairer in Lyon, take {n}.", "exactness": 0.6,
                             "fields": [{"key": f.key, "value": f.value, "visibility": f.visibility}
                                        for f in s.board.listing(la).fields]}, la)
            s.persist_accounts()
        puts = [c for c, in self.kept_rows("SELECT change FROM board_events WHERE kind='put' AND subject=?", (la,))]
        self.assertEqual(len(puts), 2)  # the one live at the match's board change, and the latest
        self.assertTrue(puts[0] <= made_at < puts[1])
        for _ in range(2):  # restored, and restored again from what the first restore kept
            s = self.restart(s)
            with s.lock:
                self.assertIn(iid, s.intros)
                self.assertTrue(s._leak_report()["ok"])
        with s.lock:  # both listings deleted: the match goes, and every version with it
            s.delete_listing(s.seats[aid], la)
            s.delete_listing(s.seats[bid], lb)
            s.persist_accounts()
        self.assertEqual(self.kept_rows("SELECT * FROM intros"), [])
        self.assertEqual(self.kept_rows("SELECT * FROM board_events WHERE kind!='person'"), [])
        s.store.close()

    def test_messages_and_reactions_come_back_and_go_on(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        s.decide(a, iid, True)
        s.decide(b, iid, True)
        s.send_message(a, iid, "Hello Bea")
        s.send_message(b, iid, "Hello Odile")
        s.react(b, iid, 0, "👍")
        with s.lock:
            thread = [dict(m) for m in s.threads[iid]]
            s.persist_accounts()
        self.assertEqual(len(self.kept_rows("SELECT * FROM messages WHERE intro_id=?", (iid,))), 2)
        again = self.restart(s)
        na, nb = again.seats[aid], again.seats[bid]
        with again.lock:
            self.assertEqual(again.threads[iid], thread)
            self.assertEqual(self.intros_of(again, na)[0]["thread"][0]["reactions"], [{"emoji": "👍", "mine": False}])
        again.send_message(na, iid, "Still here")
        again.react(na, iid, 1, "❤️")
        again.react(nb, iid, 0, "👍")  # the same again takes it back
        with again.lock:
            self.assertEqual([m["text"] for m in again.threads[iid]], ["Hello Bea", "Hello Odile", "Still here"])
            self.assertEqual((again.threads[iid][0]["reactions"], again.threads[iid][1]["reactions"]), ({}, {la: "❤️"}))
            self.assertTrue(again._leak_report()["ok"])
        third = self.restart(again)
        with third.lock:
            self.assertEqual(third.threads[iid], again.threads[iid])
        third.store.close()

    def test_a_new_match_after_a_restart_never_takes_an_old_id(self):
        s = self.session()
        a, aid, la, b, bid, lb, first = self.matched(s)
        c, cid, lc = self.account_with_listing(s, "+15550102", "Cleo")
        d, did, ld = self.account_with_listing(s, "+15550103", "Dora")
        with s.lock:
            s.submit(d, {"intent_text": "Looking for a kite owner in Lyon.", "exactness": 0.6, "fields": [
                {"key": k, "value": v, "visibility": "shown"} for k, v in
                {"first_name": "Dora", "country": "France", "city": "Lyon", "seeking": "a kite owner",
                 "offering": "a kite repairer"}.items()]}, ld)
            s.run_matchmaker()
            ids = sorted(s.intros)
            self.assertGreater(len(ids), 1)
            s.delete_account(d)  # its matches' rows go with it, the newest id among them
            s.persist_accounts()
        kept = {r[0] for r in self.kept_rows("SELECT intro_id FROM intros")}
        self.assertNotEqual(kept, set(ids))
        again = self.restart(s)
        with again.lock:
            self.assertEqual(set(again.intros), kept)
        e, eid, le = self.account_with_listing(again, "+15550104", "Edna")
        with again.lock:
            again.submit(e, {"intent_text": "Looking for a kite owner in Lyon.", "exactness": 0.6, "fields": [
                {"key": k, "value": v, "visibility": "shown"} for k, v in
                {"first_name": "Edna", "country": "France", "city": "Lyon", "seeking": "a kite owner",
                 "offering": "a kite repairer"}.items()]}, le)
            again.run_matchmaker()
            new = sorted(set(again.intros) - kept)
            self.assertTrue(new)
            self.assertFalse(set(new) & set(ids), (new, ids))  # never an id given before, even one since gone
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_close_match_passed_on_and_the_close_question_asked_stay(self):
        s = judged_session(self.path, self.key)
        with s.lock:
            slot = probe._real_account(s, "Odile")
            aid = s.account_of[slot]
            s.store.new_session(aid, s._real_now())
            lid = probe._real_listing(s, slot, "Odile", "a chess partner")
            s.run_matchmaker()  # no match yet: "include close matches?" asked, once ever
            self.assertIn(lid, s.warden._broadened)
            s.add_test_people([noor()])
            s.rng = AlwaysYes(1)
            s.run_matchmaker()  # a close match, one way to the test person, who says yes: passed on to Odile
            iid = next(iter(s.intros))
            self.assertEqual(s.intros[iid].one_way_to, "test1")
            self.assertIn(iid, s.close_passed)
            seen = self.intros_of(s, slot)
            s.persist_accounts()
        again = judged_session(self.path, self.key)
        with again.lock:
            self.assertEqual(again.intros, {})  # its test person's listing isn't back yet
            again.add_test_people([noor()])  # as the server does after opening the accounts
            found = again.seats[aid]
            self.assertEqual(self.intros_of(again, found), seen)
            self.assertIsNotNone(again.warden.passed_on(iid))
            self.assertIn(iid, again.close_passed)
            self.assertIn(lid, again.warden._broadened)  # asked once ever: never again after a restart
            self.assertEqual([q["question_id"] for q in again.outputs["followups"]], ["broaden"])
            self.assertNotIn("Quillmoor", json.dumps(again.phone_state(found)))
            report = again._leak_report()
            self.assertTrue(report["ok"], report["findings"])
        again.decide(found, iid, True)
        with again.lock:
            self.assertTrue(again.warden.is_connected(iid))
            self.assertTrue(again.threads.get(iid))  # the test person says hello, as before a restart
            report = again._leak_report()
            self.assertTrue(report["ok"], report["findings"])
        again.store.close()

    def test_a_match_with_a_test_person_survives_only_with_their_listing_as_it_was(self):
        s = judged_session(self.path, self.key)
        with s.lock:
            s.add_test_people([noor()])
            slot = probe._real_account(s, "Odile")
            aid = s.account_of[slot]
            s.store.new_session(aid, s._real_now())
            probe._real_listing(s, slot, "Odile", "a chess partner")
            s.rng = AlwaysYes(1)
            s.run_matchmaker()
            iid = next(iter(s.intros))
        s.decide(slot, iid, True)
        s.send_message(slot, iid, "Hello Noor")
        with s.lock:
            self.assertTrue(s.warden.is_connected(iid))
            thread = [dict(m) for m in s.threads[iid]]
            s.persist_accounts()
        self.assertEqual(self.kept_rows("SELECT a_account IS NULL OR b_account IS NULL FROM intros"), [(1,)])
        again = judged_session(self.path, self.key)
        with again.lock:
            again.add_test_people([noor(offering="a tennis partner")])  # someone else under the same number now
            self.assertEqual(again.intros, {})  # so the match doesn't come back with them
            again.persist_accounts()
        again.store.close()
        third = judged_session(self.path, self.key)
        with third.lock:
            third.add_test_people([noor()])  # the same person again: the match is back, messages and all
            self.assertTrue(third.warden.is_connected(iid))
            self.assertEqual(third.threads[iid], thread)
            report = third._leak_report()
            self.assertTrue(report["ok"], report["findings"])
        third.send_message(third.seats[aid], iid, "Back again")
        with third.lock:
            self.assertEqual(third.threads[iid][len(thread)]["text"], "Back again")
        third.store.close()

    def test_test_peoples_limits_waiting_questions_and_cut_off_replies_come_back_with_them(self):
        s = judged_session(self.path, self.key)
        with s.lock:
            s.add_test_people([noor()])
            slot = probe._real_account(s, "Odile")
            aid = s.account_of[slot]
            s.store.new_session(aid, s._real_now())
            lid = probe._real_listing(s, slot, "Odile", "a chess partner")
            s.rng = AlwaysYes(1)
            s.run_matchmaker()
            iid = next(iter(s.intros))
            test = next(iter(s.test_people))
        s.decide(slot, iid, True)
        with s.lock:
            approaches = list(s.warden._approaches.get(test, []))
            self.assertTrue(approaches)  # the Warden counted the introduction against the test person
            mine = s.slots[slot].listing(lid)
            mine.prefs["notify_questions"] = True
            question = {"question_id": "q-test", "question_text": "Would you also meet on weekends?",
                        "offer_add": None, "seek_add": None, "pay": None, "about": test}
            mine.followups.append(dict(question))
            # Their message is in, the simulated reply to it not yet written when the server stops.
            replies = s.persona_replies.get(iid, 0)
            s.threads[iid].append({"from": lid, "text": "Still there?", "at": "2026-12-08T10:00:00+00:00",
                                   "reactions": {}})
            s.persist_accounts()
        s.store.close()
        again = judged_session(self.path, self.key)
        with again.lock:  # before the test person is back: the question waits, and is kept while it waits
            nslot = again.seats[aid]
            self.assertNotIn(question, again.slots[nslot].listing(lid).followups)
            again.persist_accounts()
        again.store.close()
        third = judged_session(self.path, self.key)
        with third.lock:
            third.add_test_people([noor()])
            nslot = third.seats[aid]
            self.assertEqual(third.warden._approaches.get(test), approaches)  # no fresh day for them
            self.assertIn(question, third.slots[nslot].listing(lid).followups)
            self.assertEqual(third.threads[iid][-1]["from"], lid)
        third.resume_persona_turns()
        with third.lock:
            self.assertEqual(third.threads[iid][-1]["from"], test)  # the cut-off reply, written now
            self.assertEqual(third.persona_replies[iid], replies + 1)
            report = third._leak_report()
            self.assertTrue(report["ok"], report["findings"])
            third.persist_accounts()
        third.store.close()
        fourth = judged_session(self.path, self.key)
        with fourth.lock:  # someone else under the test person's number: the question about them doesn't come back
            fourth.add_test_people([noor(offering="a tennis partner")])
            self.assertNotIn(question, fourth.slots[fourth.seats[aid]].listing(lid).followups)
        fourth.resume_persona_turns()
        fourth.store.close()

    def test_a_chat_link_still_opens_after_a_restart(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        s.decide(a, iid, True)
        s.decide(b, iid, True)
        with s.lock:
            secret, digest = s.chat_link_issue(a, iid)
            s.persist_accounts()
        self.assertEqual(self.kept_rows("SELECT digest FROM chat_links"), [(digest,)])
        self.assertNotIn(secret.encode(), self.path.read_bytes())  # only its hash is kept
        again = self.restart(s)
        with again.lock:
            opened = again.chat_link_open(secret)
            self.assertIsNotNone(opened)
            self.assertIsNone(again.chat_link_open(secret))  # it opens once, as before
            self.assertEqual(again.talk_state(*opened)["name"], "Bea")
            again.talk_send(*opened, "From the link")
            self.assertEqual(again.threads[iid][-1]["text"], "From the link")
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_deleted_account_leaves_no_match_message_or_link_and_the_other_side_sees_nothing_of_it(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        s.decide(a, iid, True)
        s.decide(b, iid, True)
        s.send_message(a, iid, "Hello Bea")
        with s.lock:
            s.chat_link_issue(b, iid)
            s.persist_accounts()
            s.delete_account(a)
            s.persist_accounts()
        for table in ("intros", "messages", "chat_links"):
            self.assertEqual(self.kept_rows(f"SELECT * FROM {table}"), [], table)
        again = self.restart(s)
        with again.lock:
            nb = again.seats[bid]
            self.assertEqual(again.intros, {})
            self.assertEqual(self.intros_of(again, nb), [])
            self.assertNotIn("Odile", json.dumps(again.phone_state(nb)))
            self.assertNotIn("Hello Bea", json.dumps(again.phone_state(nb)))
            self.assertTrue(again._leak_report()["ok"])
        again.store.close()

    def test_a_kept_match_out_of_place_stops_the_server(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        s.store.close()
        good = self.kept_rows("SELECT body FROM intros WHERE intro_id=?", (iid,))[0][0]
        body = json.loads(good)
        other = dict(body, warden=dict(body["warden"], person_b=body["warden"]["person_a"]))
        wider = dict(body, warden=dict(body["warden"], held_pair=["not a token"]))
        for name, bad in (("a listing twice", other), ("a token out of shape", wider),
                          ("a field more", dict(body, warden=dict(body["warden"], a_view={"fields": {}})))):
            with self.subTest(name):
                db = sqlite3.connect(self.path)
                db.execute("UPDATE intros SET body=? WHERE intro_id=?", (json.dumps(bad), iid))
                db.commit()
                db.close()
                store = AccountStore(self.path)
                try:
                    with self.assertRaises(KeptStateBroken):
                        DemoSession(seed=7, people=0, real=True, verify=False, agent=None, store=store,
                                    account_key=self.key)
                finally:
                    store.close()
        db = sqlite3.connect(self.path)
        db.execute("UPDATE intros SET body=? WHERE intro_id=?", (good, iid))
        db.commit()
        db.close()
        again = self.session()  # put right: it starts, with the match
        self.assertIn(iid, again.intros)
        again.store.close()


class KeptAudit(Restarts):
    """The audit of what a session of real accounts keeps (leaks A36 to A38, TRUST.md #174): clean on what the session
    writes and restores, and finding each thing planted in the database or the session's record of it. It borrows
    KeptMatches' world, not its tests."""

    session, restart = KeptMatches.session, KeptMatches.restart
    account_with_listing, matched = KeptMatches.account_with_listing, KeptMatches.matched

    def kept_findings(self, s) -> list:
        with s.lock:
            return [f["detail"] for f in s._leak_report()["findings"] if f["audit"] in ("A36", "A37", "A38")]

    def plain_account(self, s, name="Bea"):
        """An account with a listing that hides nothing: (slot, account, listing)."""
        with s.lock:
            s.plan_numbers["pow_bits"] = 8
            slot = probe._real_account(s, name)
            aid = s.account_of[slot]
            s.store.new_session(aid, s._real_now())
            lid = probe._real_listing(s, slot, name, "a kite flying partner")
            s.persist_accounts()
        return slot, aid, lid

    def test_its_copies_of_the_kept_shapes_are_what_the_session_writes(self):
        s = self.session()
        slot, aid, lid = self.account_with_listing(s)
        with s.lock:
            st = s.slots[slot]
            self.assertEqual(set(s._slot_plain(st)), leaks._K_ACCOUNT)
            self.assertEqual(set(s._listing_plain(st.listings[0])), leaks._K_LISTING_STATE)
            self.assertEqual(leaks._k_board_id(self.key, aid), s.board_person_id(aid))
            self.assertEqual(leaks._K_INTRO_RECORD, Warden._INTRO_KEPT)
        s.store.close()

    def test_a_listing_kept_by_an_older_version_is_kept_again_in_this_ones_shape(self):
        s = self.session()
        slot, aid, lid = self.account_with_listing(s)
        s.store.close()
        with sqlite3.connect(self.path) as db:
            body = json.loads(db.execute("SELECT body FROM listing_state WHERE listing_id = ?", (lid,)).fetchone()[0])
            del body["about_me_under"]  # a name this version added
            db.execute("UPDATE listing_state SET body = ? WHERE listing_id = ?", (json.dumps(body), lid))
        db.close()
        again = self.session()
        self.assertEqual(self.kept_findings(again), [])
        self.assertEqual(again.slots[again.seats[aid]].listing(lid).about_me_under, {})
        again.store.close()

    def test_a_restored_match_is_read_against_what_the_store_held_and_the_board(self):
        s = self.session()
        a, aid, la, b, bid, lb, iid = self.matched(s)
        again = self.restart(s)
        with again.lock:
            report = again._leak_report()
            self.assertTrue(report["ok"], report["findings"])
            self.assertEqual(report["checked"]["restored_introductions"], 1)
            kept = again._kept_intros_at_start[iid]["warden"]
            kept["one_way_to"] = la  # the session's record of the start no longer what was issued again
        self.assertTrue(any("not the listings, close match or badges" in f for f in self.kept_findings(again)))
        with again.lock:
            del again._kept_intros_at_start[iid]  # issued again, but not one the store held
        self.assertTrue(any("not one the store held" in f for f in self.kept_findings(again)))
        again.store.close()

    def test_a_hidden_detail_in_another_accounts_kept_row_is_found(self):
        s = self.session()
        self.account_with_listing(s)  # hides "Quillmoor Ltd"
        b, bid, lb = self.plain_account(s)
        self.assertEqual(self.kept_findings(s), [])
        with s.lock:
            body = json.loads(s.store._db.execute("SELECT body FROM listing_state WHERE listing_id=?", (lb,))
                              .fetchone()[0])
            body["held_questions"] = [["more", "Quillmoor Ltd", 1]]
            s.store._db.execute("UPDATE listing_state SET body=? WHERE listing_id=?", (json.dumps(body), lb))
        self.assertTrue(any("hidden detail of another account" in f for f in self.kept_findings(s)))
        with s.lock:  # nor in the session's own counters, which are nobody's
            s.store._db.execute("UPDATE listing_state SET body=(SELECT body FROM listing_state WHERE listing_id=?) "
                                "WHERE listing_id=?", (lb, lb))
            s.store._db.execute("INSERT OR REPLACE INTO session_state(name, body) VALUES ('changes', ?)",
                                (json.dumps("Quillmoor Ltd"),))
        self.assertTrue(any("the session's 'changes'" in f for f in self.kept_findings(s)))
        s.store.close()

    def test_a_version_restoring_the_board_doesnt_need_is_found(self):
        s = self.session()
        slot, aid, lid = self.account_with_listing(s)
        self.assertEqual(self.kept_findings(s), [])
        with s.lock:
            db = s.store._db
            change, account, body = db.execute("SELECT change, account_id, body FROM board_events WHERE kind='put' "
                                               "ORDER BY change DESC").fetchone()
            top = db.execute("SELECT MAX(change) FROM board_events").fetchone()[0]
            db.execute("INSERT INTO board_events(change, kind, account_id, subject, body) VALUES (?, 'put', ?, ?, ?)",
                       (top + 1, account, lid, body))  # the version before it now one nothing is read at
        self.assertTrue(any(f"board change {change}: a version of listing" in f for f in self.kept_findings(s)))
        s.store.close()

    def test_a_sign_in_secret_in_a_kept_row_is_found(self):
        s = self.session()
        slot, aid, lid = self.account_with_listing(s)
        b, bid, lb = self.plain_account(s)
        with s.lock:
            db = s.store._db
            db.execute("UPDATE accounts SET password_hash='scrypt$planted$0123456789' WHERE id=?", (aid,))
        self.assertEqual(self.kept_findings(s), [])  # a hash in its own column is no finding
        with s.lock:
            body = json.loads(db.execute("SELECT body FROM account_state WHERE account_id=?", (bid,)).fetchone()[0])
            body["info"] = [{"key": "note", "values": [{"value": "scrypt$planted$0123456789", "visibility": "shown"}]}]
            db.execute("UPDATE account_state SET body=? WHERE account_id=?", (json.dumps(body), bid))
        self.assertTrue(any("carries how an account signs in" in f for f in self.kept_findings(s)))
        s.store.close()

    def test_a_receipt_this_process_holds_that_the_kept_log_doesnt_is_found(self):
        s = self.session()
        self.account_with_listing(s)
        with s.lock:
            tables = leaks._k_tables(s.store._db, s.store._lock)
            mine = [r.to_dict() for r in s.warden.receipts]
            self.assertEqual(leaks._kept_receipt_problems(tables, mine), [])
            forked = [dict(mine[-1], check="something_else")]  # the same number, another receipt
            self.assertTrue(leaks._kept_receipt_problems(tables, forked))
        s.store.close()


class WardenRestore(unittest.TestCase):
    def log(self, n):
        w = Warden(Clock(), key=b"k" * 32)
        for i in range(n):
            w.record_setting(f"n{i}", i, i + 1)
        return [r.to_dict() for r in w.receipts]

    def test_restore_checks_every_receipt_and_keeps_only_the_anchor(self):
        rows = self.log(5)
        w = Warden(Clock(), key=b"k" * 32)
        self.assertEqual(w.restore_receipts(iter(rows)), 5)
        self.assertEqual((w.receipts, w.receipts_in_log), ([], 5))
        w.record_setting("next", 0, 1)
        self.assertEqual(w.receipts[0].seq, 5)
        self.assertEqual(verify_chain(rows + [w.receipts[0].to_dict()]), (True, -1))
        with self.assertRaises(ReceiptLogBroken):
            w.restore_receipts(rows)  # only before any receipt of its own

    def test_restore_refuses_a_receipt_out_of_shape_or_place(self):
        rows = self.log(4)
        for bad in ([rows[0], rows[2], rows[3]], rows[1:], [*rows[:2], {**rows[2], "extra": 1}, rows[3]],
                    [*rows[:3], {**rows[3], "seq": True}], [{**rows[0], "result": "maybe"}, *rows[1:]],
                    [*rows[:3], {**rows[3], "commitment": rows[3]["commitment"].upper()}], [None]):
            w = Warden(Clock(), key=b"k" * 32)
            with self.assertRaises(ReceiptLogBroken):
                w.restore_receipts(bad)
            self.assertEqual(w.receipts_in_log, 0)  # nothing restored
            w.record_setting("x", 0, 1)
            self.assertEqual(w.receipts[0].seq, 0)


if __name__ == "__main__":
    unittest.main()
