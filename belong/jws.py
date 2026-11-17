"""Checking one signed client assertion (SPEC §2, "Your own AI"; TRUST.md #1, #67): a compact JWS signed with RS256,
against the keys an AI's company publishes. OPEN SOURCE.

Used only for a known AI (clients.py): its token requests carry a short-lived assertion its company's servers sign,
and Belong counts the connection as known only while every one checks (oauth.known_grant). Hand-written on purpose
(standard library only), so it is kept small and strict:

  - RS256 only (RSASSA-PKCS1-v1_5 with SHA-256). "none", any other alg, and an alg the key itself doesn't allow are
    refused. ES256 is added only once a known AI's published keys use it.
  - The signature is checked by raising it to the key's exponent and comparing the WHOLE result with the encoding
    Belong builds itself (00 01 FF..FF 00, SHA-256's DigestInfo, the hash), in constant time: the decrypted block is
    never parsed, so a padding trick (Bleichenbacher's forgery against low exponents) has nothing to hide in.
  - RSA keys under 2048 bits, a "crit" header, and keys named by the header itself ("jwk", "jku", "x5u", "x5c") are
    refused: the keys come only from the company's own published document.
  - Base64url is read strictly (no padding, no other characters, canonical), and the header and payload must be JSON
    objects.

Pure functions: no network, no clock (the caller checks the claims' times).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re

MIN_RSA_BITS = 2048
TOKEN_MAX = 8 * 1024
_B64URL = re.compile(r"[A-Za-z0-9_-]*")
# The DER prefix of a SHA-256 DigestInfo (RFC 8017, 9.2, note 1).
_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_HEADER_KEYS_REFUSED = ("crit", "jwk", "jku", "x5u", "x5c")


def b64url_decode(text) -> bytes | None:
    """Strict base64url without padding: None for anything else (padding, other characters, a non-canonical last
    character, a length no encoding has)."""
    if not isinstance(text, str) or not _B64URL.fullmatch(text) or len(text) % 4 == 1:
        return None
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        return None
    return raw if b64url(raw) == text else None


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _int(text) -> int | None:
    raw = b64url_decode(text)
    if not raw or raw[0] == 0:  # a JWK integer has no leading zero octets
        return None
    return int.from_bytes(raw, "big")


def rsa_key(jwk) -> tuple | None:
    """(n, e) of an RSA signing key in a JWK, or None: kty RSA, at least MIN_RSA_BITS, an odd exponent from 3 to 2**32,
    and no "alg" or "use" that says it isn't for RS256 signatures."""
    if not isinstance(jwk, dict) or jwk.get("kty") != "RSA":
        return None
    if "alg" in jwk and jwk["alg"] != "RS256":
        return None
    if "use" in jwk and jwk["use"] != "sig":
        return None
    n, e = _int(jwk.get("n")), _int(jwk.get("e"))
    if n is None or e is None or n.bit_length() < MIN_RSA_BITS or not (3 <= e <= 2 ** 32) or e % 2 == 0:
        return None
    return n, e


def _encoded(digest: bytes, k: int) -> bytes | None:
    """EMSA-PKCS1-v1_5 for SHA-256 (RFC 8017, 9.2), k octets long."""
    t = _SHA256_INFO + digest
    if k < len(t) + 11:
        return None
    return b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t


def rs256_ok(signing_input: bytes, signature: bytes, n: int, e: int) -> bool:
    """Is this an RS256 signature of the input under (n, e)? The whole decrypted block is compared with the encoding
    built here, never parsed."""
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    expected = _encoded(hashlib.sha256(signing_input).digest(), k)
    if expected is None:
        return False
    return hmac.compare_digest(pow(s, e, n).to_bytes(k, "big"), expected)


def _keys(jwks, kid) -> list:
    keys = jwks.get("keys") if isinstance(jwks, dict) else None
    if not isinstance(keys, list):
        return []
    found = [k for k in keys if isinstance(k, dict) and (kid is None or k.get("kid") == kid)]
    return [key for key in (rsa_key(k) for k in found[:20]) if key is not None]


def verify(token, jwks) -> dict | None:
    """The payload of a compact JWS signed with RS256 by one of these keys (a JWK set: {"keys": [...]}), or None.
    With a "kid" in the header only the key of that id is tried; without one, every RSA key in the set."""
    if not isinstance(token, str) or len(token) > TOKEN_MAX or token.count(".") != 2:
        return None
    head_b64, body_b64, sig_b64 = token.split(".")
    head_raw, body_raw, sig = b64url_decode(head_b64), b64url_decode(body_b64), b64url_decode(sig_b64)
    if head_raw is None or body_raw is None or not sig:
        return None
    try:
        header, payload = json.loads(head_raw), json.loads(body_raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(header, dict) or not isinstance(payload, dict):
        return None
    if header.get("alg") != "RS256" or any(k in header for k in _HEADER_KEYS_REFUSED):
        return None
    kid = header.get("kid")
    if kid is not None and not isinstance(kid, str):
        return None
    signing_input = f"{head_b64}.{body_b64}".encode()
    if any(rs256_ok(signing_input, sig, n, e) for n, e in _keys(jwks, kid)):
        return payload
    return None
