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
from pathlib import Path

from belong import accounts, server, usernames
from belong.accounts import AccountStore, StoreError
from belong.demo import DemoSession
from belong.warden import GENESIS, Clock, ReceiptLogBroken, Warden, chain_hash, verify_chain
from tests.test_store import FACTS, NOW, lister, sign_up_sms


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
