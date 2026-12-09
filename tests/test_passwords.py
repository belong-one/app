"""No passwords any more, and what signin.py keeps (TRUST.md #123 to #125, #129): signing in is Google only, so nothing
hashes or checks a password; Google's address is kept only in its shape and looked up by a keyed hash; Google sign-ins
started are capped; only Belong's own app and website are taken. No network."""
from __future__ import annotations

import inspect
import unittest
from pathlib import Path

from belong import signin

KEY, OTHER = b"k" * 32, b"o" * 32


class NoPasswords(unittest.TestCase):
    def test_nothing_hashes_or_checks_a_password_any_more(self):
        """Signing in is Google only: signin.py has no password hashing, checking or rules, the common-password list
        is gone, and the only limit left is Google sign-ins started."""
        for gone in ("hash_password", "check_password", "password_problems", "common_passwords", "MISMATCH", "_derive",
                     "SCRYPT_N"):
            self.assertFalse(hasattr(signin, gone), gone)
        self.assertFalse((Path(signin.__file__).parent / "common_passwords.txt").exists())
        limits = signin.SigninLimits()
        for gone in ("paused", "failed", "succeeded"):
            self.assertFalse(hasattr(limits, gone), gone)
        self.assertNotIn("scrypt", inspect.getsource(signin))


class Addresses(unittest.TestCase):
    def test_googles_address_kept_only_in_its_shape_and_looked_up_by_a_keyed_hash(self):
        for ok in ("ada@example.org", "a.b+c@sub.example.co"):
            self.assertEqual(signin.email_problems(ok), "", ok)
        for bad in ("", "ada", "ada@", "ada@example", "a b@example.org", "a@b@example.org", "x" * 250 + "@ex.org",
                    "ada\u0000@example.org", None, 7):
            self.assertEqual(signin.email_problems(bad), signin.NOT_EMAIL, bad)
        # Looked up by a keyed hash, case folded; the address itself is only shown to its own account.
        self.assertEqual(signin.login_key(KEY, "Ada@Example.org "), signin.login_key(KEY, "ada@example.org"))
        self.assertNotEqual(signin.login_key(KEY, "ada@example.org"), signin.login_key(OTHER, "ada@example.org"))
        self.assertNotIn("ada", signin.login_key(KEY, "ada@example.org"))


class Limits(unittest.TestCase):
    def test_google_starts_are_capped(self):
        now = [0.0]
        limits = signin.SigninLimits(clock=lambda: now[0])
        self.assertTrue(all(limits.google_start("203.0.113.5") for _ in range(signin.SigninLimits.GOOGLE_PER_MINUTE)))
        self.assertFalse(limits.google_start("203.0.113.5"))
        self.assertTrue(limits.google_start("198.51.100.9"))  # another connection
        now[0] += 60
        self.assertTrue(limits.google_start("203.0.113.5"))  # a minute later


class Origins(unittest.TestCase):
    def test_only_the_app_and_the_website(self):
        own, site = "https://app.belong.one", "https://belong.one"
        self.assertTrue(signin.account_origin_ok(site, "same-site", own, site))
        self.assertTrue(signin.account_origin_ok(own, "same-origin", own, site))
        for origin, fetch in (("https://evil.example", "cross-site"), (None, None), (site, "cross-site"),
                              ("https://other.belong.one", "same-site"), ("null", None)):
            self.assertFalse(signin.account_origin_ok(origin, fetch, own, site), (origin, fetch))


if __name__ == "__main__":
    unittest.main()
