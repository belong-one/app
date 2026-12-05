"""The person's own AI and Stripe together (connected.py beside payments.py; SPEC §6.4 and §2; TRUST.md #107, #108,
#113, #120, #121): no tool reaches a payment or the ID check, whatever the AI sends, so plans and getting verified stay
on the person's own phone; and deleting an account, by every path, ends its AIs' connections and queues what Stripe is
still owed. Stripe is played in memory (stripe_fake), no network."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

from belong import connected, payments, stripe_api, stripe_fake
from belong.leaks import stripe_kept_problems, stripe_sent_problems
from belong.server import ACTIONS

# The steps of paying and of an ID check through Stripe (the account page's /me/plan/... alone, never an action).
PAY_ACTIONS = {"get_verified", "subscribe", "end_plan", "pay_return", "pay_gender"}
from tests.mcp_helpers import Client, field, listing_args, new_session

ORIGIN, BACK = "http://localhost:8000", "/"
CONNECTED = Path(connected.__file__)


def with_stripe(s):
    fake = stripe_fake.FakeStripe()
    s.payments = payments.Payments(stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=fake,
                                                     clock=lambda: 1_800_000_000), s.store, s)
    return fake


def live_monthly(s, fake, account):
    s.payments.start_monthly(account, ORIGIN, BACK)
    cs = list(fake.checkouts)[-1]
    fake.pay(cs)
    s.payments.confirm(s.store.payment_for_stripe(cs)["ref"], {account}, ORIGIN, BACK)
    return list(fake.subscriptions)[-1]


def grants_of(s, account):
    with s.store._lock:
        return s.store._db.execute("SELECT COUNT(*) FROM oauth_grants WHERE account_id=?", (account,)).fetchone()[0]


class NoToolReachesPayments(unittest.TestCase):
    def test_the_tools_call_no_payment_action_and_name_no_payment_code(self):
        tree = ast.parse(CONNECTED.read_text(encoding="utf-8"))
        called = {n.slice.value for n in ast.walk(tree) if isinstance(n, ast.Subscript)
                  and isinstance(n.value, ast.Name) and n.value.id == "act" and isinstance(n.slice, ast.Constant)}
        self.assertTrue(called)
        self.assertLessEqual(called, set(ACTIONS))
        self.assertEqual(called & (PAY_ACTIONS | {"verify", "sign_up"}), set())
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
            {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | \
            {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names} | \
            {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        for word in ("payments", "stripe_api", "stripe", "get_verified", "subscribe", "end_plan", "pay_return",
                     "pay_gender", "start_monthly", "start_verification", "phone_pay"):
            self.assertNotIn(word, names)
        tools = {t["name"] for t in connected.TABLE}
        self.assertFalse({t for t in tools if any(w in t for w in ("pay", "plan", "verif", "subscri", "checkout"))})

    def test_a_tools_keeps_only_the_actions_its_tools_call(self):
        tree = ast.parse(CONNECTED.read_text(encoding="utf-8"))
        called = {n.slice.value for n in ast.walk(tree) if isinstance(n, ast.Subscript)
                  and isinstance(n.value, ast.Name) and n.value.id == "act" and isinstance(n.slice, ast.Constant)}
        self.assertEqual(called, set(connected.TOOL_ACTIONS))
        self.assertEqual(connected.TOOL_ACTIONS & (PAY_ACTIONS | {"verify", "sign_up", "delete", "logout"}), set())
        tools = connected.Tools(None, ACTIONS, "https://belong.test")
        self.assertEqual(set(tools.actions), set(connected.TOOL_ACTIONS))
        self.assertEqual(set(tools.actions) & PAY_ACTIONS, set())

    def test_every_tool_with_stripe_on_sends_nothing_to_stripe_and_changes_no_plan(self):
        s = new_session(people=60)
        fake = with_stripe(s)
        ai = Client(s)
        out = ai.call("save_listing", {"person_message": "A chess partner in Lisbon, please.",
                                       "listing": listing_args("A chess partner in Lisbon",
                                                               fields=[field("city", "Lisbon"),
                                                                       field("country", "PT")])})
        if out.get("isError") and out["content"][0]["text"].startswith("{"):
            out = ai.call("save_listing", {"person_message": "A chess partner in Lisbon, please.",
                                           "listing": listing_args("A chess partner in Lisbon",
                                                                   fields=[field("city", "Lisbon"),
                                                                           field("country", "PT")]),
                                           "puzzle": ai.solve(out)})
        # Every tool, with nothing and with what a steered AI might try: a plan, a payment, a verification.
        steer = {"plan": "monthly", "verified": True, "pay": True, "via": "payment", "action": "subscribe",
                 "settings": {"plan": "monthly"}}
        for tool in connected.TABLE:
            ai.call(tool["name"], {})
            ai.call(tool["name"], dict(steer))
        for tool in ("get_verified", "subscribe", "end_plan", "pay_return", "pay_gender", "checkout"):
            _, _, reply = ai.raw("tools/call", {"name": tool, "arguments": {}})
            self.assertEqual(reply.get("error", {}).get("message"), "Unknown tool", tool)
        self.assertEqual(fake.calls, [])
        self.assertEqual(s.payments.stripe.sent, [])
        with s.store._lock:
            self.assertEqual(s.store._db.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)
        row = s.store.get(ai.account)
        self.assertEqual((row["plan"], row["verified"]), ("free", 0))
        account = ai.data("account")
        self.assertNotIn("pay", account)
        self.assertEqual(stripe_kept_problems(s.stripe_audit()), [])

    def test_what_the_ai_reads_of_a_paying_account_holds_no_stripe_id_or_address(self):
        s = new_session(people=60)
        fake = with_stripe(s)
        ai = Client(s)
        live_monthly(s, fake, ai.account)
        sent = len(fake.calls)
        self.assertEqual(ai.data("account")["plan"], "monthly")
        for tool in ("listings", "matches", "connections", "receipts", "questions", "account"):
            ai.call(tool, {})
        self.assertEqual(len(fake.calls), sent)  # reading never reaches Stripe
        a = s.stripe_audit()
        self.assertEqual(stripe_sent_problems(a, s.board) + stripe_kept_problems(a), [])
        # A22 reads what connected AIs got: a Stripe id there is found.
        s.ai_calls.append({**s.ai_calls[-1], "result": {"structuredContent": {"note": list(fake.subscriptions)[-1]}}})
        self.assertTrue(stripe_kept_problems(s.stripe_audit()))


class DeletingEndsConnectionsAndQueuesStripe(unittest.TestCase):
    def check(self, how):
        s = new_session(people=60)
        fake = with_stripe(s)
        ai = Client(s)
        sub = live_monthly(s, fake, ai.account)
        self.assertEqual(grants_of(s, ai.account), 1)
        with s.lock:
            if how == "delete_account":
                s.delete_account(ai.slot)
            elif how == "delete_kept":
                s.slots.pop(ai.slot)
                s.seats.pop(ai.account)
                s.account_of.pop(ai.slot)
                s.delete_kept(ai.account)
            else:  # purge: its last connection gone, and the 30 days on the clock have run
                s.store._write("DELETE FROM oauth_grants WHERE account_id=?", (ai.account,))
                s.store._write("UPDATE accounts SET unreachable_since='2020-01-01' WHERE id=?", (ai.account,))
                self.assertEqual(s.purge_accounts(), 1)
        self.assertIsNone(s.store.get(ai.account))
        self.assertEqual(grants_of(s, ai.account), 0)
        with s.store._lock:
            self.assertEqual(s.store._db.execute("SELECT COUNT(*) FROM oauth_spent").fetchone()[0], 0)
        status, _, _ = ai.raw("tools/call", {"name": "account", "arguments": {}})
        self.assertEqual(status, 401)  # the token's connection is gone: its next call fails
        due = dict(s.store.stripe_due(s._real_now()))
        self.assertEqual(due[sub], "cancel")
        self.assertIn("delete_customer", due.values())
        with s.payments._sweeping:  # the sweep a deletion starts on its own thread, finished first: one running
            pass                    # would make this one a no-op, and the queue might not be read yet
        s.payments.sweep()
        self.assertEqual(fake.subscriptions[sub]["status"], "canceled")
        self.assertEqual(fake.customers, {})

    def test_delete_account(self):
        self.check("delete_account")

    def test_delete_kept(self):
        self.check("delete_kept")

    def test_purge(self):
        self.check("purge")


_V2_ACCOUNTS = ("CREATE TABLE accounts (id TEXT PRIMARY KEY, user_handle BLOB NOT NULL UNIQUE, first_name TEXT NOT "
                "NULL, age_band TEXT NOT NULL, gender TEXT NOT NULL, door TEXT NOT NULL, door_key TEXT, verified "
                "INTEGER NOT NULL, id_key TEXT UNIQUE, plan TEXT NOT NULL, settings TEXT NOT NULL, email TEXT UNIQUE, "
                "email_on INTEGER NOT NULL DEFAULT 0, email_updates INTEGER NOT NULL DEFAULT 0, front TEXT NOT NULL, "
                "created_on TEXT NOT NULL, updated_on TEXT NOT NULL, username TEXT, username_key TEXT, "
                "username_changed_on TEXT, verified_by TEXT, daily_tokens INTEGER{extra});")
_ROW = ("INSERT INTO accounts(id, user_handle, first_name, age_band, gender, door, verified, plan, settings, front, "
        "created_on, updated_on{cols}) VALUES ('a1', x'00', 'Odile', '30-34', 'woman', 'sms', 1, 'monthly', '{{}}', "
        "'ai', '2026-01-01', '2026-01-01'{vals});")


class OneMigrationPath(unittest.TestCase):
    """accounts._STEPS: a database from version 2, from the AI build (number 2, with its column and tables), and from
    the Stripe build (number 3) all come up to SCHEMA_VERSION the same way, keeping what they hold."""

    def open_old(self, version: str, extra: str = "", cols: str = "", vals: str = "", more: str = ""):
        import os
        import sqlite3
        import tempfile

        from belong import accounts
        d = tempfile.mkdtemp()
        path = os.path.join(d, "old.db")
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                         f"INSERT INTO meta VALUES ('schema_version', '{version}');" +
                         _V2_ACCOUNTS.format(extra=extra) + _ROW.format(cols=cols, vals=vals) + more)
        db.commit()
        db.close()
        store = accounts.AccountStore(path)
        self.addCleanup(store.close)
        with store._lock:
            version_now = store._db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
            tables = {r[0] for r in store._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            columns = {r[1] for r in store._db.execute("PRAGMA table_info(accounts)")}
        self.assertEqual(version_now, accounts.SCHEMA_VERSION)
        self.assertLessEqual({"payments", "stripe_events", "stripe_due", "id_holds", "oauth_clients", "oauth_grants",
                              "oauth_spent"}, tables)
        self.assertLessEqual({"gender_stated", "unreachable_since", "username", "daily_tokens"}, columns)
        return store

    def test_from_version_2(self):
        row = self.open_old("2").get("a1")
        self.assertEqual((row["plan"], row["verified_by"], row["gender_stated"], row["unreachable_since"]),
                         ("monthly", "id_check", 0, None))

    def test_from_the_ai_builds_version_2(self):
        store = self.open_old("2", extra=", unreachable_since TEXT", cols=", unreachable_since", vals=", '2026-11-01'",
                              more="CREATE TABLE oauth_clients (client_id TEXT PRIMARY KEY, kind TEXT NOT NULL, name "
                                   "TEXT NOT NULL, redirect_uris TEXT NOT NULL, maker TEXT, created_on TEXT NOT NULL, "
                                   "last_grant_on TEXT NOT NULL);"
                                   "INSERT INTO oauth_clients VALUES ('c1', 'dcr', 'Agent', '[]', NULL, '2026-11-01', "
                                   "'2026-11-01');")
        self.assertEqual(store.get("a1")["unreachable_since"], "2026-11-01")
        self.assertEqual(store.get("a1")["gender_stated"], 0)
        with store._lock:
            self.assertEqual(store._db.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0], 1)

    def test_from_the_stripe_builds_version_3(self):
        store = self.open_old("3", extra=", gender_stated INTEGER NOT NULL DEFAULT 0", cols=", gender_stated",
                              vals=", 1",
                              more="CREATE TABLE id_holds (id_key TEXT PRIMARY KEY, until TEXT NOT NULL);"
                                   "INSERT INTO id_holds VALUES ('" + "a" * 64 + "', '2026-12-01');")
        self.assertEqual((store.get("a1")["gender_stated"], store.get("a1")["unreachable_since"]), (1, None))
        with store._lock:
            self.assertEqual(store._db.execute("SELECT COUNT(*) FROM id_holds").fetchone()[0], 1)

    def test_from_version_4_to_5_the_sign_in_columns(self):
        """Version 5 (signin.py): the sign-in columns added, empty, with their unique indexes; nothing copied from the
        old confirmed address and nothing deleted; get() never returns them."""
        store = self.open_old("4", extra=", gender_stated INTEGER NOT NULL DEFAULT 0, unreachable_since TEXT",
                              cols=", email", vals=", 'odile@example.org'")
        with store._lock:
            columns = {r[1] for r in store._db.execute("PRAGMA table_info(accounts)")}
            indexes = {r[1] for r in store._db.execute("PRAGMA index_list(accounts)")}
            row = store._db.execute("SELECT password_hash, login_email, login_key, google_key, staff FROM accounts "
                                    "WHERE id='a1'").fetchone()
        self.assertLessEqual({"password_hash", "password_on", "login_email", "login_key", "google_key", "staff"}, columns)
        self.assertLessEqual({"accounts_login", "accounts_google"}, indexes)
        self.assertEqual(tuple(row), (None, None, None, None, 0))
        got = store.get("a1")
        self.assertEqual(got["channel_address"], "odile@example.org")
        self.assertFalse(set(got) & {"password_hash", "login_email", "login_key", "google_key", "staff"})
        self.assertEqual(store.no_way_in(), 1)

    def test_from_version_5_to_6_the_channel_columns_renamed(self):
        """Version 6: the message channel's columns and its way in under their own names, keeping what they hold; the
        old names are gone."""
        store = self.open_old("5", extra=", gender_stated INTEGER NOT NULL DEFAULT 0, unreachable_since TEXT, "
                                         "password_hash TEXT, password_on TEXT, login_email TEXT, login_key TEXT, "
                                         "google_key TEXT, staff INTEGER NOT NULL DEFAULT 0",
                              cols=", email, email_on, email_updates", vals=", 'odile@example.org', 1, 1",
                              more="UPDATE accounts SET front='email';")
        with store._lock:
            columns = {r[1] for r in store._db.execute("PRAGMA table_info(accounts)")}
        self.assertLessEqual({"channel_address", "channel_on", "channel_updates"}, columns)
        self.assertFalse({"email", "email_on", "email_updates"} & columns)
        got = store.get("a1")
        self.assertEqual((got["channel_address"], got["channel_on"], got["channel_updates"], got["front"]),
                         ("odile@example.org", 1, 1, "channel"))
        self.assertEqual(store.find_by_channel("odile@example.org"), "a1")

    def test_a_newer_database_is_refused_not_written(self):
        import os
        import sqlite3
        import tempfile

        from belong.accounts import AccountStore, StoreError
        path = os.path.join(tempfile.mkdtemp(), "new.db")
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                         "INSERT INTO meta VALUES ('schema_version', '99');")
        db.commit()
        db.close()
        with self.assertRaises(StoreError):
            AccountStore(path)
        db = sqlite3.connect(path)
        self.assertEqual({r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}, {"meta"})
        db.close()


if __name__ == "__main__":
    unittest.main()
