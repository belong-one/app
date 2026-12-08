"""No passkeys any more (SPEC §2, "Signing in"; TRUST.md #79, #80, #101): signing in is Google only. On every front the
passkey routes answer a plain "not found" (never a server error), signed in or not; no reply says anything about
passkeys; a database from before keeps no passkey (its table is dropped when the store opens), so deleting an account
leaves none behind. No network beyond loopback."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest

from belong import server
from belong.accounts import AccountStore
from tests.test_account_site import Site
from tests.test_signin import Browser

STEPS = ("register/options", "register/finish", "confirm/options", "confirm/finish", "remove", "rename",
         "signin/options", "signin/finish")


class NoPasskeys(Site):
    def test_every_passkey_route_answers_not_found(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        answer = {"rawId": "AAAA", "response": {"clientDataJSON": "e30", "authenticatorData": "AAAA",
                                                "signature": "AAAA", "userHandle": "AAAA"}}
        for step in STEPS:
            self.assertEqual(me.post(f"/me/passkey/{step}", answer), (404, {"error": server.NOT_HERE}), step)
        for step in ("options", "finish"):
            for who in (self.site(), self.page(), Browser(self.port, host=f"localhost:{self.port}",
                                                          headers={"Origin": f"http://localhost:{self.port}"})):
                status, _ = who.post(f"/auth/passkey/{step}", answer)
                self.assertIn(status, (403, 404), step)  # refused for its origin, or not found: never a 5xx
                self.assertFalse(who.get("/auth/whoami")[1]["signed_in"])

    def test_no_reply_says_anything_about_passkeys(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        for path in ("/auth/whoami", "/me/state", "/me/phone"):
            status, out = me.get(path)
            self.assertEqual(status, 200, path)
            self.assertNotIn("passkey", json.dumps(out).lower(), path)


class OldDatabase(unittest.TestCase):
    def test_a_database_from_before_keeps_no_passkey_and_no_password(self):
        """A database written before signing in became Google only: its passkeys table is dropped and its password
        hashes emptied when the store opens, and deleting an account afterwards leaves no row of it anywhere."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "accounts.db")
            store = AccountStore(path)
            account = store.create({"first_name": "Ada", "age_band": "30-34", "gender": "woman", "door": "sms",
                                    "verified": False, "plan": "free", "settings": {}, "front": "app"},
                                   "2026-11-01T00:00:00Z")
            store.close()
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE passkeys (credential_id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES "
                       "accounts(id) ON DELETE CASCADE, public_key BLOB NOT NULL, kty INTEGER NOT NULL, alg INTEGER "
                       "NOT NULL, sign_count INTEGER NOT NULL, label TEXT NOT NULL, created_on TEXT NOT NULL, "
                       "last_used_on TEXT)")
            db.execute("INSERT INTO passkeys VALUES ('cred-1', ?, x'00', 1, -8, 0, 'Laptop', '2026-11-01', NULL)",
                       (account,))
            db.execute("UPDATE accounts SET password_hash='scrypt$15$8$1$salt$hash', password_on='2026-11-01'")
            db.commit()
            db.close()
            store = AccountStore(path)
            try:
                tables = {r[0] for r in store._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn("passkeys", tables)
                row = store._db.execute("SELECT password_hash, password_on FROM accounts").fetchone()
                self.assertEqual(tuple(row), (None, None))
                self.assertTrue(store.delete(account, "2026-12-01T00:00:00Z"))
                dump = "\n".join(store._db.iterdump())
                for gone in (account, "cred-1", "scrypt$"):
                    self.assertNotIn(gone, dump)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
