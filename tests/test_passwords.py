"""Passwords and sign-in names (belong/signin.py; TRUST.md #123, #124): what is kept, the rules, the limits and the one
answer. No network."""
from __future__ import annotations

import inspect
import unittest

from belong import signin

KEY, OTHER = b"k" * 32, b"o" * 32


class Storage(unittest.TestCase):
    def test_a_keyed_scrypt_hash_in_its_own_shape(self):
        stored = signin.hash_password("tidewater lanterns 7", KEY)
        scheme, logn, r, p, salt, digest = stored.split("$")
        self.assertEqual((scheme, logn, r, p), ("scrypt", "15", "8", "1"))
        self.assertEqual((len(signin._unb64(salt)), len(signin._unb64(digest))), (16, 32))
        self.assertNotIn("tidewater", stored)
        self.assertNotEqual(stored, signin.hash_password("tidewater lanterns 7", KEY))  # a salt of its own each time
        self.assertTrue(signin.check_password("tidewater lanterns 7", stored, KEY))
        self.assertFalse(signin.check_password("tidewater lanterns 8", stored, KEY))

    def test_a_copied_database_alone_cant_be_tried(self):
        # The account key (kept apart from the database) is mixed in before scrypt: with any other key, the right
        # password doesn't match.
        stored = signin.hash_password("tidewater lanterns 7", KEY)
        self.assertFalse(signin.check_password("tidewater lanterns 7", stored, OTHER))

    def test_compared_in_constant_time_and_the_same_work_without_a_hash(self):
        self.assertIn("hmac.compare_digest(got, want)", inspect.getsource(signin.check_password))
        calls = []
        real = signin._derive
        signin._derive = lambda *a: calls.append(1) or real(*a)
        try:
            for stored in (None, "nonsense", signin.hash_password("x" * 12, KEY)):
                calls.clear()
                signin.check_password("guess guess guess", stored, KEY)
                self.assertEqual(len(calls), 1, stored)
        finally:
            signin._derive = real
        self.assertEqual(signin._SCRYPT_SLOTS._initial_value, signin.SCRYPT_AT_ONCE)


class Rules(unittest.TestCase):
    def test_the_password_rules(self):
        self.assertEqual(signin.password_problems("short1"), [signin.SHORT])
        self.assertEqual(signin.password_problems("x" * 129), [signin.LONG])
        for common in ("password123", "Password123", "qwertyuiop", "1234567890", "aaaaaaaaaaaa", "abcdefghijkl"):
            self.assertIn(signin.COMMON, signin.password_problems(common), common)
        self.assertIn(signin.HAS_NAME, signin.password_problems("my name is odile_7 ok", "x@y.org", "Odile_7"))
        self.assertIn(signin.HAS_NAME, signin.password_problems("odile at home 99", "odile@example.org"))
        self.assertEqual(signin.password_problems("harbour lights 42", "ada@example.org", "ada_l"), [])

    def test_an_email_address_as_a_sign_in_name(self):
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
    def test_one_connection_cant_lock_someone_out_everywhere(self):
        now = [0.0]
        limits = signin.SigninLimits(clock=lambda: now[0])
        for _ in range(signin.SigninLimits.PER_PAIR):
            limits.failed("k1", "203.0.113.5")
        self.assertTrue(limits.paused("k1", "203.0.113.5"))
        self.assertFalse(limits.paused("k1", "198.51.100.9"))  # the person themselves, from elsewhere
        now[0] += signin.SigninLimits.WINDOW
        self.assertFalse(limits.paused("k1", "203.0.113.5"))

    def test_a_connection_and_an_address_have_ceilings(self):
        limits = signin.SigninLimits(clock=lambda: 0.0)
        for n in range(signin.SigninLimits.PER_BUCKET):
            limits.failed(f"k{n}", "2001:db8::1")
        self.assertTrue(limits.paused("fresh", "2001:db8::2"))  # IPv6 by its /64
        spread = signin.SigninLimits(clock=lambda: 0.0)
        for n in range(signin.SigninLimits.PER_KEY_CEILING):
            spread.failed("k1", f"198.51.100.{n}")
        self.assertTrue(spread.paused("k1", "192.0.2.1"))  # the looser ceiling across every connection

    def test_taken_answers_and_google_starts_are_capped(self):
        limits = signin.SigninLimits(clock=lambda: 0.0)
        self.assertTrue(all(limits.taken_answer("203.0.113.5") for _ in range(signin.SigninLimits.TAKEN_PER_DAY)))
        self.assertFalse(limits.taken_answer("203.0.113.5"))
        self.assertTrue(all(limits.google_start("203.0.113.5") for _ in range(signin.SigninLimits.GOOGLE_PER_MINUTE)))
        self.assertFalse(limits.google_start("203.0.113.5"))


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
