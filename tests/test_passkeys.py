"""Passkeys (belong/passkeys.py, accounts.Challenges, AccountStore.bump_counter; SPEC §2, "Passkeys"; TRUST.md #79).
A software authenticator (tests/passkey_helpers.py) plays the device with the cryptography package; the tests that need
it skip only where it isn't installed, and in CI it must be (test_cryptography_is_installed_in_ci). The pure checks
(CBOR, lengths, the counter, challenges) run everywhere."""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import struct
import threading
import unittest
from pathlib import Path
from unittest import mock

from belong import accounts, passkeys
from belong.accounts import AccountStore, Challenges
from belong.passkeys import PasskeyError
from tests.passkey_helpers import HAVE_CRYPTOGRAPHY, Authenticator, b64, cbor

ROOT = Path(__file__).resolve().parent.parent
RP, ORIGIN = "localhost", "http://localhost:8000"
NOW = "2026-11-15T10:00:00Z"
needs = unittest.skipUnless(HAVE_CRYPTOGRAPHY, "the cryptography package isn't installed here (CI installs it)")


def options(challenge: bytes, handle: bytes = b"h" * 32) -> dict:
    return {"challenge": b64(challenge), "rp": {"id": RP, "name": "Belong"},
            "user": {"id": b64(handle), "name": passkeys.USER_NAME, "displayName": passkeys.USER_NAME}, "rpId": RP}


def decoded(answer: dict) -> dict:
    out = {"rawId": base64.urlsafe_b64decode(answer["rawId"] + "==")}
    for k, v in answer["response"].items():
        out[k] = base64.urlsafe_b64decode(v + "==")
    return out


class CI(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CI"), "only in CI, which must never skip the passkey tests")
    def test_cryptography_is_installed_in_ci(self):
        import cryptography  # noqa: F401
        self.assertTrue(passkeys.available())
        self.assertTrue(HAVE_CRYPTOGRAPHY)


class Cbor(unittest.TestCase):
    def test_cbor_reads_webauthn_shapes(self):
        value = {"fmt": "none", "attStmt": {}, "authData": b"\x00" * 40, 1: -7, -2: [1, 2, b"x"]}
        self.assertEqual(passkeys.cbor_decode(cbor(value))[0], value)
        self.assertEqual(passkeys.cbor_decode(cbor(2 ** 40))[0], 2 ** 40)
        self.assertEqual(passkeys.cbor_decode(cbor(-257))[0], -257)

    def test_cbor_refuses_tags_floats_indefinite_trailing_deep_duplicate_and_reserved_info(self):
        bad = [
            b"\xc0\x00",                    # a tag
            b"\xf9\x3c\x00",                # a half float
            b"\xf5",                        # true
            b"\xf6",                        # null
            b"\x5f\x41\x00\xff",            # an indefinite byte string
            b"\x9f\x00\xff",                # an indefinite array
            cbor(1) + b"\x00",              # something left over
            b"\x81" * 12 + b"\x00",         # too deep
            b"\xa2\x01\x00\x01\x00",        # a key twice
            b"\x1c", b"\x1d", b"\x1e",      # reserved additional info 28 to 30
            b"\xa1\x41\x00\x00",            # a byte-string key
            b"\x62\xff\xfe",                # text that isn't UTF-8
        ]
        for data in bad:
            with self.assertRaises(PasskeyError, msg=data):
                passkeys.cbor_decode(data)

    def test_every_truncation_refused(self):
        # Declared lengths beyond what is left, refused before anything is taken.
        for data in (b"\x5a\xff\xff\xff\xff", b"\x9b" + b"\xff" * 8, b"\xbb" + b"\xff" * 8, b"\x19\x01", b"\x58",
                     b"\x43ab", b""):
            with self.assertRaises(PasskeyError, msg=data):
                passkeys.cbor_decode(data)
        rp_hash = hashlib.sha256(RP.encode()).digest()
        # Authenticator data: under 37 bytes; a sign-in's not exactly 37; a registration's under 55 plus the id's
        # length; an id longer than what follows; a COSE key cut short; something after the key.
        for raw in (rp_hash, rp_hash + b"\x05\x00\x00\x00"):
            with self.assertRaises(PasskeyError):
                passkeys.parse_auth_data(raw, registering=False)
        with self.assertRaises(PasskeyError):
            passkeys.parse_auth_data(rp_hash + b"\x05\x00\x00\x00\x01" + b"\x00", registering=False)
        head = rp_hash + bytes([0x45]) + b"\x00" * 4 + b"\x00" * 16
        key = cbor({1: 1, 3: -8, -1: 6, -2: b"k" * 32})
        cases = [head + struct.pack(">H", 16) + b"i" * 2,          # under 55 + L
                 head + struct.pack(">H", 4000) + b"i" * 40,        # an id over 1023 bytes
                 head + struct.pack(">H", 16) + b"i" * 16 + key[:-3],  # the key cut short
                 head + struct.pack(">H", 16) + b"i" * 16 + key + b"\x00"]  # something after it
        for raw in cases:
            with self.assertRaises(PasskeyError):
                passkeys.parse_auth_data(raw, registering=True)
        self.assertEqual(passkeys.parse_auth_data(head + struct.pack(">H", 16) + b"i" * 16 + key, True).credential_id,
                         b"i" * 16)

    def test_canonical_base64url_only(self):
        self.assertEqual(passkeys.b64url_decode("AQID", 8), b"\x01\x02\x03")
        for text in ("AQID=", "AQI+", "AQI/", "AQJ", "A", "AQ==", " AQID", "AR"):
            with self.assertRaises(PasskeyError, msg=text):
                passkeys.b64url_decode(text, 8)
        with self.assertRaises(PasskeyError):
            passkeys.b64url_decode(b64(b"x" * 9), 8)


class Keys(unittest.TestCase):
    """Reading a COSE key needs no package: the parts must agree and fit their algorithm."""

    def test_alg_kty_crv_must_agree(self):
        ed = {1: 1, 3: -8, -1: 6, -2: b"k" * 32}
        self.assertEqual(passkeys.read_cose_key(ed, passkeys.OFFERED)[:2], (1, -8))
        for bad in ({**ed, 1: 2}, {**ed, -1: 1}, {**ed, 3: -7}, {**ed, 3: -257}, {**ed, 3: -36}, {**ed, -2: b"k" * 31},
                    {**ed, 99: 1}, {1: 1, 3: -8, -1: 6}):
            with self.assertRaises(PasskeyError, msg=bad):
                passkeys.read_cose_key(bad, passkeys.OFFERED)

    def test_alg_not_offered_refused(self):
        with self.assertRaises(PasskeyError):
            passkeys.read_cose_key({1: 1, 3: -8, -1: 6, -2: b"k" * 32}, (passkeys.ES256,))

    def test_point_off_curve_refused(self):
        with self.assertRaises(PasskeyError):
            passkeys.read_cose_key({1: 2, 3: -7, -1: 1, -2: b"\x01" * 32, -3: b"\x02" * 32}, passkeys.OFFERED)

    def test_short_rsa_refused(self):
        n = (1 << 1023) | 1
        with self.assertRaises(PasskeyError):
            passkeys.read_cose_key({1: 3, 3: -257, -1: n.to_bytes(128, "big"), -2: b"\x01\x00\x01"}, passkeys.OFFERED)

    def test_rsa_over_4096_refused(self):
        n = (1 << 4100) | 1
        with self.assertRaises(PasskeyError):
            passkeys.read_cose_key({1: 3, 3: -257, -1: n.to_bytes(513, "big"), -2: b"\x01\x00\x01"}, passkeys.OFFERED)
        n = (1 << 2047) | 1
        with self.assertRaises(PasskeyError):  # an exponent other than 65537
            passkeys.read_cose_key({1: 3, 3: -257, -1: n.to_bytes(256, "big"), -2: b"\x03"}, passkeys.OFFERED)

    def test_check_counter(self):
        self.assertTrue(passkeys.check_counter(0, 0))
        self.assertTrue(passkeys.check_counter(0, 1))
        self.assertTrue(passkeys.check_counter(5, 6))
        self.assertFalse(passkeys.check_counter(5, 5))
        self.assertFalse(passkeys.check_counter(5, 4))
        self.assertFalse(passkeys.check_counter(5, 0))

    def test_strict_der_signatures(self):
        self.assertTrue(passkeys._der_ecdsa(bytes.fromhex("3006020101020101")))
        for sig in (b"\x01" * 64, bytes.fromhex("3006020181020101"), bytes.fromhex("300702020001020101"),
                    bytes.fromhex("3007020101020101" + "00"), bytes.fromhex("3005020101020101")):
            self.assertFalse(passkeys._der_ecdsa(sig), sig.hex())

    def test_no_name_in_user_fields(self):
        self.assertEqual(passkeys.USER_NAME, "Belong account")


class ChallengeRules(unittest.TestCase):
    def setUp(self):
        self.t = [0.0]
        self.c = Challenges(clock=lambda: self.t[0])

    def test_challenge_is_one_time(self):
        made = self.c.issue("signin", "b1", RP, ORIGIN)
        self.assertEqual(len(made.challenge), 32)
        self.assertIs(self.c.pop(made.challenge, "signin", "b1"), made)
        self.assertIsNone(self.c.pop(made.challenge, "signin", "b1"))

    def test_challenge_expires(self):
        made = self.c.issue("signin", "b1", RP, ORIGIN)
        self.t[0] = Challenges.LIFETIME + 1
        self.assertIsNone(self.c.pop(made.challenge, "signin", "b1"))

    def test_challenge_bound_to_browser(self):
        made = self.c.issue("signin", "b1", RP, ORIGIN)
        self.assertIsNone(self.c.pop(made.challenge, "signin", "b2"))
        self.assertIsNone(self.c.pop(made.challenge, "signin", "b1"))  # taken out by the wrong answer too
        made = self.c.issue("signin", "b1", RP, ORIGIN)
        self.assertIsNone(self.c.pop(made.challenge, "register", "b1"))

    def test_one_outstanding_per_binding_and_kind(self):
        first = self.c.issue("signin", "b1", RP, ORIGIN)
        second = self.c.issue("signin", "b1", RP, ORIGIN)
        self.assertIsNone(self.c.pop(first.challenge, "signin", "b1"))
        self.assertIs(self.c.pop(second.challenge, "signin", "b1"), second)

    def test_challenge_cap_refuses_new(self):
        with mock.patch.object(Challenges, "CAP", 3):
            made = [self.c.issue("signin", f"b{i}", RP, ORIGIN) for i in range(3)]
            self.assertIsNone(self.c.issue("signin", "b9", RP, ORIGIN))
            self.assertIs(self.c.pop(made[0].challenge, "signin", "b0"), made[0])  # the old ones kept
            self.assertIsNotNone(self.c.issue("signin", "b9", RP, ORIGIN))

    def test_noncanonical_challenge_refused(self):
        made = self.c.issue("signin", "b1", RP, ORIGIN)
        cd = json.dumps({"type": "webauthn.get", "challenge": b64(made.challenge) + "=", "origin": ORIGIN}).encode()
        with self.assertRaises(PasskeyError):
            passkeys.challenge_of(cd)

    def test_confirmation_lasts_five_minutes_for_its_account(self):
        self.c.confirm("t1", "acct")
        self.assertTrue(self.c.confirmed("t1", "acct"))
        self.assertFalse(self.c.confirmed("t1", "other"))
        self.assertFalse(self.c.confirmed("t2", "acct"))
        self.t[0] = Challenges.CONFIRMED_FOR + 1
        self.assertFalse(self.c.confirmed("t1", "acct"))

    def test_forget(self):
        made = self.c.issue("confirm", "t1", RP, ORIGIN, account_id="acct")
        self.c.confirm("t1", "acct")
        self.c.forget(account_id="acct")
        self.assertIsNone(self.c.pop(made.challenge, "confirm", "t1"))
        self.assertFalse(self.c.confirmed("t1", "acct"))


class Counter(unittest.TestCase):
    def setUp(self):
        self.store = AccountStore(":memory:")
        self.aid = self.store.create({"first_name": "Odile", "age_band": "30-34", "gender": "woman",
                                      "door": "proof_of_work", "verified": False, "plan": "free", "settings": {},
                                      "front": "app"}, NOW)
        self.store.add_passkey(self.aid, "cred", b"k" * 32, 1, -8, 5, "Laptop", NOW)

    def tearDown(self):
        self.store.close()

    def test_bump_counter_is_compare_and_set(self):
        self.assertFalse(self.store.bump_counter("cred", 5, NOW))
        self.assertFalse(self.store.bump_counter("cred", 4, NOW))
        self.assertTrue(self.store.bump_counter("cred", 6, NOW))
        self.assertEqual(self.store.passkey("cred")["sign_count"], 6)
        self.assertEqual(self.store.passkey("cred")["last_used_on"], "2026-11-15")

    def test_concurrent_assertions_one_wins(self):
        won = []
        barrier = threading.Barrier(8)

        def go():
            barrier.wait()
            won.append(self.store.bump_counter("cred", 7, NOW))
        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(won.count(True), 1)

    def test_rename_only_own(self):
        other = self.store.create({"first_name": "Bea", "age_band": "30-34", "gender": "woman", "door": "proof_of_work",
                                   "verified": False, "plan": "free", "settings": {}, "front": "app"}, NOW)
        self.assertFalse(self.store.rename_passkey(other, "cred", "Mine now"))
        self.assertTrue(self.store.rename_passkey(self.aid, "cred", "Work laptop"))
        self.assertEqual(self.store.passkey("cred")["label"], "Work laptop")
        self.assertFalse(self.store.remove_passkey(other, "cred"))


@needs
class Ceremonies(unittest.TestCase):
    """Registration and sign-in, end to end against the module, for each algorithm, and every refusal."""

    def register(self, auth: Authenticator, **kw):
        ch = os.urandom(32)
        answer = decoded(auth.register(options(ch), ORIGIN, **kw))
        return passkeys.verify_registration(answer["clientDataJSON"], answer["attestationObject"], answer["rawId"],
                                            ch, RP, ORIGIN, passkeys.OFFERED)

    def stored(self, auth: Authenticator) -> dict:
        new = self.register(auth)
        return {"public_key": new.public_key, "kty": new.kty, "alg": new.alg, "sign_count": new.sign_count}

    def sign_in(self, auth: Authenticator, stored: dict, handle=b"h" * 32, **kw) -> int:
        ch = os.urandom(32)
        a = decoded(auth.assert_(options(ch), ORIGIN, **kw))
        return passkeys.verify_assertion(a["clientDataJSON"], a["authenticatorData"], a["signature"], a["userHandle"],
                                         stored, handle, ch, RP, ORIGIN)

    def round_trip(self, alg):
        auth = Authenticator(alg)
        new = self.register(auth)
        self.assertEqual(new.credential_id, b64(auth.credential_id))
        self.assertEqual(new.alg, alg)
        stored = {"public_key": new.public_key, "kty": new.kty, "alg": new.alg, "sign_count": 0}
        self.assertEqual(self.sign_in(auth, stored), 1)
        if alg in (passkeys.ES256, passkeys.RS256):  # kept as SPKI, which the package reads back
            from cryptography.hazmat.primitives import serialization
            serialization.load_der_public_key(new.public_key)

    def test_register_and_sign_in_es256(self):
        self.round_trip(passkeys.ES256)

    def test_register_and_sign_in_rs256(self):
        self.round_trip(passkeys.RS256)

    def test_register_and_sign_in_eddsa_minus8(self):
        self.round_trip(passkeys.EDDSA)

    def test_register_and_sign_in_eddsa_minus19(self):
        self.round_trip(passkeys.ED25519)

    def test_raw_id_must_match_credential(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), raw_id=os.urandom(16))

    def test_wrong_origin_refused(self):
        auth = Authenticator()
        ch = os.urandom(32)
        a = decoded(auth.register(options(ch), "https://elsewhere.test"))
        with self.assertRaises(PasskeyError):
            passkeys.verify_registration(a["clientDataJSON"], a["attestationObject"], a["rawId"], ch, RP, ORIGIN,
                                         passkeys.OFFERED)
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            ch = os.urandom(32)
            a = decoded(auth.assert_(options(ch), "https://elsewhere.test"))
            passkeys.verify_assertion(a["clientDataJSON"], a["authenticatorData"], a["signature"], a["userHandle"],
                                      stored, b"h" * 32, ch, RP, ORIGIN)

    def test_wrong_rp_id_hash_refused(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), rp_id="elsewhere.test")
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, rp_id="elsewhere.test")

    def test_wrong_type_refused(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), kind="webauthn.get")
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, kind="webauthn.create")

    def test_wrong_challenge_refused(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), challenge=b64(os.urandom(32)))

    def test_cross_origin_refused(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), client_extra={"crossOrigin": True})

    def test_top_origin_refused(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), client_extra={"topOrigin": "https://elsewhere.test"})

    def test_extension_data_refused(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), flags=passkeys.UP | passkeys.UV | passkeys.AT | passkeys.ED,
                          extra_auth=cbor({"credProtect": 1}))
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, flags=passkeys.UP | passkeys.UV | passkeys.ED, extra_auth=cbor({"x": 1}))

    def test_user_verification_required(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), flags=passkeys.UP | passkeys.AT)
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, flags=passkeys.UP)

    def test_user_presence_required(self):
        with self.assertRaises(PasskeyError):
            self.register(Authenticator(), flags=passkeys.UV | passkeys.AT)
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, flags=passkeys.UV)

    def test_user_handle_required(self):
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, user_handle=b"")

    def test_user_handle_mismatch_refused(self):
        auth = Authenticator()
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, user_handle=b"x" * 32)

    def test_bad_signature_refused(self):
        for alg in (passkeys.ES256, passkeys.EDDSA, passkeys.RS256):
            auth = Authenticator(alg)
            stored = self.stored(auth)
            with self.assertRaises(PasskeyError, msg=alg):
                self.sign_in(auth, stored, tamper=True)

    def test_es256_raw_signature_refused(self):
        auth = Authenticator(passkeys.ES256)
        stored = self.stored(auth)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, stored, raw_signature=True)

    def test_stored_alg_decides(self):
        """The algorithm comes from what was stored, with its key type checked again: a stored Ed25519 key relabelled
        ES256, or with a key type that doesn't fit, signs nothing."""
        auth = Authenticator(passkeys.EDDSA)
        stored = self.stored(auth)
        for wrong in ({**stored, "alg": passkeys.ES256}, {**stored, "kty": 2}, {**stored, "alg": -36}):
            with self.assertRaises(PasskeyError, msg=wrong):
                self.sign_in(auth, wrong)

    def test_counter_going_back_refused(self):
        auth = Authenticator()
        stored = self.stored(auth)
        self.assertEqual(self.sign_in(auth, {**stored, "sign_count": 3}, count=4), 4)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, {**stored, "sign_count": 4}, count=4)
        with self.assertRaises(PasskeyError):
            self.sign_in(auth, {**stored, "sign_count": 4}, count=0)

    def test_malformed_attestation_refused(self):
        auth = Authenticator()
        ch = os.urandom(32)
        a = decoded(auth.register(options(ch), ORIGIN))
        for att in (b"\xa0", cbor({"fmt": "none", "attStmt": {}}), cbor([1, 2]), a["attestationObject"] + b"\x00",
                    cbor({"fmt": "none", "attStmt": {}, "authData": b"\x00" * 10}),
                    cbor({"fmt": "none", "attStmt": {}, "authData": b"x", "extra": 1})):
            with self.assertRaises(PasskeyError):
                passkeys.verify_registration(a["clientDataJSON"], att, a["rawId"], ch, RP, ORIGIN, passkeys.OFFERED)
        with self.assertRaises(PasskeyError):  # client data with a key twice
            cd = b'{"type":"webauthn.create","type":"webauthn.create","challenge":"%s","origin":"%s"}' % (
                b64(ch).encode(), ORIGIN.encode())
            passkeys.verify_registration(cd, a["attestationObject"], a["rawId"], ch, RP, ORIGIN, passkeys.OFFERED)

    def test_nothing_about_the_device_is_kept(self):
        """Registration returns only the id, the public key, its type and algorithm and the counter: never the
        attestation statement, its format or the model id (AAGUID)."""
        new = self.register(Authenticator(), fmt="packed")
        self.assertEqual(set(vars(new)), {"credential_id", "public_key", "kty", "alg", "sign_count"})
        store = AccountStore(":memory:")
        self.addCleanup(store.close)
        columns = {r[1] for r in store._db.execute("PRAGMA table_info(passkeys)")}
        self.assertEqual(columns, {"credential_id", "account_id", "public_key", "kty", "alg", "sign_count", "label",
                                   "created_on", "last_used_on"})


class WithoutThePackage(unittest.TestCase):
    def test_server_runs_without_cryptography(self):
        with mock.patch.object(passkeys, "_crypto", False):
            self.assertFalse(passkeys.available())
            with self.assertRaises(PasskeyError) as e:
                passkeys.verify_signature(b"k" * 32, 1, -8, b"s" * 64, b"data")
            self.assertEqual(str(e.exception), "Passkeys aren't available on this server.")

    def test_no_top_level_import_of_the_package(self):
        tree = ast.parse((ROOT / "belong" / "passkeys.py").read_text())
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        for node in top:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            self.assertFalse(any(n.startswith("cryptography") for n in names), names)


if __name__ == "__main__":
    unittest.main()
