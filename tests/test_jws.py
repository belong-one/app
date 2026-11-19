"""jws.py: one RS256 client assertion checked against published keys (TRUST.md #1, #67). RFC 7515's own example, a
key of the wrong size or kind, padding that isn't the full encoding, and every header trick refused. No network."""
from __future__ import annotations

import hashlib
import json
import unittest

from belong import jws
from tests.oauth_helpers import RFC_D, RFC_JWK, RFC_N, RFC_TOKEN, _int, sign

KEYS = {"keys": [RFC_JWK]}


class TheRfcExample(unittest.TestCase):
    def test_rfc_7515_a2_verifies(self):
        claims = jws.verify(RFC_TOKEN, KEYS)
        self.assertEqual(claims, {"iss": "joe", "exp": 1300819380, "http://example.com/is_root": True})

    def test_our_signer_matches_the_rfc_signature(self):
        head, body, sig = RFC_TOKEN.split(".")
        n, d = _int(RFC_N), _int(RFC_D)
        k = (n.bit_length() + 7) // 8
        em = jws._encoded(hashlib.sha256(f"{head}.{body}".encode()).digest(), k)
        self.assertEqual(jws.b64url(pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")), sig)

    def test_any_change_breaks_it(self):
        head, body, sig = RFC_TOKEN.split(".")
        for bad in (f"{head}.{body}x.{sig}", f"{head}.{body}.{sig[:-2]}AA", f"{head}.{body}.{sig[:-1]}",
                    f"{head}.{body}", f"{head}.{body}.{sig}.x", RFC_TOKEN + "=", f"{head}.{body}.{sig}==", "", None,
                    f"{head} .{body}.{sig}"):
            self.assertIsNone(jws.verify(bad, KEYS), bad)


class Keys(unittest.TestCase):
    def test_a_wrong_key_never_verifies(self):
        other = dict(RFC_JWK, n=jws.b64url((_int(RFC_N) + 2).to_bytes(256, "big")))
        self.assertIsNone(jws.verify(RFC_TOKEN, {"keys": [other]}))
        self.assertIsNone(jws.verify(RFC_TOKEN, {"keys": []}))
        self.assertIsNone(jws.verify(RFC_TOKEN, {}))
        self.assertIsNone(jws.verify(RFC_TOKEN, None))

    def test_small_or_odd_keys_are_refused(self):
        small = dict(RFC_JWK, n=jws.b64url(((1 << 1023) | 1).to_bytes(128, "big")))
        for key in (small, dict(RFC_JWK, e="Ag"), dict(RFC_JWK, e="AQ"), dict(RFC_JWK, kty="EC"),
                    dict(RFC_JWK, alg="RS512"), dict(RFC_JWK, use="enc"), dict(RFC_JWK, n="AA" + RFC_N),
                    dict(RFC_JWK, n=RFC_N + "=")):
            self.assertIsNone(jws.rsa_key(key), key)
        self.assertIsNotNone(jws.rsa_key(dict(RFC_JWK, alg="RS256", use="sig", kid="k1")))

    def test_with_a_kid_only_that_key_is_tried(self):
        token = sign({"alg": "RS256", "kid": "k2"}, {"iss": "x"})
        self.assertIsNone(jws.verify(token, {"keys": [dict(RFC_JWK, kid="k1")]}))
        self.assertEqual(jws.verify(token, {"keys": [dict(RFC_JWK, kid="k2")]}), {"iss": "x"})


class Headers(unittest.TestCase):
    def test_alg_none_and_other_algs_are_refused(self):
        head, body, sig = RFC_TOKEN.split(".")
        for header in ({"alg": "none"}, {"alg": "HS256"}, {"alg": "RS512"}, {"alg": "rs256"}, {}, {"alg": None}):
            h = jws.b64url(json.dumps(header).encode())
            self.assertIsNone(jws.verify(f"{h}.{body}.{sig}", KEYS), header)
            self.assertIsNone(jws.verify(f"{h}.{body}.", KEYS), header)
            self.assertIsNone(jws.verify(sign(header, {"iss": "x"}), KEYS), header)

    def test_keys_named_by_the_header_and_crit_are_refused(self):
        for extra in ({"jwk": RFC_JWK}, {"jku": "https://evil.example/k"}, {"x5u": "https://evil.example/c"},
                      {"x5c": ["MII"]}, {"crit": ["exp"]}, {"kid": 7}):
            self.assertIsNone(jws.verify(sign({"alg": "RS256", **extra}, {"iss": "x"}), KEYS), extra)

    def test_header_and_payload_are_json_objects(self):
        for payload in ([1], "x", 3):
            head = jws.b64url(b'{"alg":"RS256"}')
            body = jws.b64url(json.dumps(payload).encode())
            self.assertIsNone(jws.verify(f"{head}.{body}.{RFC_TOKEN.split('.')[2]}", KEYS))


class Padding(unittest.TestCase):
    def test_the_whole_block_is_compared_never_parsed(self):
        """A block that carries the right hash but isn't exactly the encoding (short padding, garbage after the
        DigestInfo, a missing zero) is refused: only the full encoding built here counts."""
        head, body = "eyJhbGciOiJSUzI1NiJ9", jws.b64url(b'{"iss":"x"}')
        digest = hashlib.sha256(f"{head}.{body}".encode()).digest()
        n, d = _int(RFC_N), _int(RFC_D)
        k = 256
        info = jws._SHA256_INFO + digest
        for em in (b"\x00\x01" + b"\xff" * 8 + b"\x00" + info + b"\x00" * (k - 11 - len(info)),  # short padding
                   b"\x00\x02" + b"\xff" * (k - len(info) - 3) + b"\x00" + info,  # block type 2
                   b"\x00\x01" + b"\xff" * (k - len(info) - 2) + info,  # no zero separator
                   b"\x00\x01" + b"\xfe" + b"\xff" * (k - len(info) - 4) + b"\x00" + info):
            sig = jws.b64url(pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big"))
            self.assertIsNone(jws.verify(f"{head}.{body}.{sig}", KEYS))
        good = jws._encoded(digest, k)
        sig = jws.b64url(pow(int.from_bytes(good, "big"), d, n).to_bytes(k, "big"))
        self.assertEqual(jws.verify(f"{head}.{body}.{sig}", KEYS), {"iss": "x"})

    def test_a_signature_of_another_length_or_too_large_is_refused(self):
        head, body = "eyJhbGciOiJSUzI1NiJ9", jws.b64url(b'{"iss":"x"}')
        n = _int(RFC_N)
        for sig in (b"\x01" * 255, b"\x01" * 257, n.to_bytes(256, "big"), (n + 1).to_bytes(256, "big")):
            self.assertIsNone(jws.verify(f"{head}.{body}.{jws.b64url(sig)}", KEYS))


if __name__ == "__main__":
    unittest.main()
