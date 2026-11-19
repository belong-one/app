"""Passkeys (WebAuthn), checked strictly (SPEC §2, "Passkeys"). OPEN SOURCE.

What a passkey tells Belong, and what Belong checks, with no storage and no I/O here (the store keeps what is said
below; accounts.Challenges keeps the one-time challenges):

  registration   the browser's clientDataJSON and attestationObject. Belong asks for no attestation ("none") and
                 never reads or keeps the attestation statement, the authenticator's model (AAGUID) or its backup
                 flags: nothing about the device. It checks the challenge it gave, the page's origin, the site's
                 address (the rpId hash), that the person was present and that the device checked it was them (user
                 verification), and reads the new credential's id and public key. It keeps the id, the public key in
                 a normalized form (SPKI for ES256 and RS256, the raw 32 bytes for EdDSA), its key type and algorithm,
                 and the counter.
  sign-in        the clientDataJSON, authenticatorData, signature and user handle. The same checks, then the signature
                 with the algorithm stored at registration (nothing in the request chooses it), the user handle
                 against the account's, and the counter, which must move forward unless it has always been 0.

Every read checks there are enough bytes left before taking them, and anything out of shape is refused with one plain
sentence. Algorithms: ES256 (-7), RS256 (-257, 2048 to 4096 bits, exponent 65537) and EdDSA (-8 and -19, Ed25519).

Registration needs no signature (no attestation is checked), so it is plain Python. Signatures at sign-in are verified
with the `cryptography` package, imported only when first needed (available()); it is third-party code, outside the
published measurement. Without it the server still runs and says passkeys aren't available on it. Only calls present
in cryptography 38 (Debian 12's) are used.

Standard library only, besides that lazy import.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from dataclasses import dataclass

ES256, RS256, EDDSA, ED25519 = -7, -257, -8, -19
OFFERED = (ES256, EDDSA, ED25519, RS256)  # what a ceremony offers, in order of preference
KTY = {ES256: 2, RS256: 3, EDDSA: 1, ED25519: 1}  # COSE key type each algorithm needs: EC2, RSA, OKP
UP, UV, BE, BS, AT, ED = 0x01, 0x04, 0x08, 0x10, 0x40, 0x80  # authenticator data flags
CLIENT_DATA_MAX = 2048
ATTESTATION_MAX = 16 * 1024
CREDENTIAL_ID_MAX = 1023
SIGNATURE_MAX = 1024
USER_HANDLE_MAX = 64
CBOR_DEPTH_MAX = 8
RSA_BITS = (2048, 4096)
PASSKEYS_MAX = 10  # per account
LABEL_MAX = 40
USER_NAME = "Belong account"  # user.name and user.displayName: never the person's name
RP_NAME = "Belong"

# P-256 (NIST, SEC 2): y^2 = x^3 - 3x + b (mod p), checked before a point is kept.
_P256_P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
_P256_B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
_P256_SPKI = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")
_RSA_ALG_ID = bytes.fromhex("300d06092a864886f70d0101010500")
_B64URL = re.compile(r"[A-Za-z0-9_-]*")


class PasskeyError(Exception):
    """A passkey or its answer refused. Its words are one plain sentence for the person."""


_crypto = None


def available() -> bool:
    """Can this server check passkey signatures (the cryptography package)? Imported once, when first asked."""
    global _crypto
    if _crypto is None:
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
            _crypto = {"InvalidSignature": InvalidSignature, "hashes": hashes, "serialization": serialization,
                       "ec": ec, "ed25519": ed25519, "padding": padding, "rsa": rsa}
        except ImportError:
            _crypto = False
    return _crypto is not False


# -- base64url, canonical only ---------------------------------------------------------------------------------------

def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(text, max_bytes: int) -> bytes:
    """Canonical base64url only: no padding, no other characters, no spare bits, and at most max_bytes once decoded.
    So one value has one spelling, and an id or challenge can't be written two ways."""
    if not isinstance(text, str) or len(text) > (max_bytes * 4 + 2) // 3 or not _B64URL.fullmatch(text) \
            or len(text) % 4 == 1:
        raise PasskeyError("That passkey answer isn't in the right shape.")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if b64url(raw) != text or len(raw) > max_bytes:
        raise PasskeyError("That passkey answer isn't in the right shape.")
    return raw


# -- CBOR (RFC 8949), the subset WebAuthn uses -----------------------------------------------------------------------

class _Reader:
    """Bytes read front to back; every read checks there are enough left first."""

    def __init__(self, data: bytes, start: int = 0):
        self.data, self.i = data, start

    def take(self, n: int) -> bytes:
        if n < 0 or self.i + n > len(self.data):
            raise PasskeyError("That passkey answer is cut short.")
        out = self.data[self.i:self.i + n]
        self.i += n
        return out

    def left(self) -> int:
        return len(self.data) - self.i


def _cbor_item(r: _Reader, depth: int):
    if depth > CBOR_DEPTH_MAX:
        raise PasskeyError("That passkey answer is nested too deeply.")
    head = r.take(1)[0]
    major, info = head >> 5, head & 0x1f
    if info < 24:
        n = info
    elif info <= 27:
        n = int.from_bytes(r.take(1 << (info - 24)), "big")
    else:  # 28 to 30 are reserved, 31 is an indefinite length: neither is allowed
        raise PasskeyError("That passkey answer isn't in the right shape.")
    if major == 0:
        return n
    if major == 1:
        return -1 - n
    if major in (2, 3):
        if n > r.left():
            raise PasskeyError("That passkey answer is cut short.")
        raw = r.take(n)
        if major == 2:
            return raw
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise PasskeyError("That passkey answer isn't in the right shape.")
    if major == 4:
        if n > r.left():  # every item takes at least one byte
            raise PasskeyError("That passkey answer is cut short.")
        return [_cbor_item(r, depth + 1) for _ in range(n)]
    if major == 5:
        if 2 * n > r.left():
            raise PasskeyError("That passkey answer is cut short.")
        out = {}
        for _ in range(n):
            key = _cbor_item(r, depth + 1)
            if not isinstance(key, (int, str)) or isinstance(key, bool) or key in out:
                raise PasskeyError("That passkey answer isn't in the right shape.")
            out[key] = _cbor_item(r, depth + 1)
        return out
    # 6 (tags) and 7 (floats, true, false, null and the rest): never in what Belong reads
    raise PasskeyError("That passkey answer isn't in the right shape.")


def cbor_decode(data: bytes, start: int = 0, whole: bool = True):
    """One CBOR item from data at start: (value, where it ends). Unsigned and negative integers, byte and text strings,
    arrays and maps (integer or text keys, none twice), definite lengths only, at most CBOR_DEPTH_MAX deep. With
    whole, nothing may follow it."""
    if not isinstance(data, (bytes, bytearray)):
        raise PasskeyError("That passkey answer isn't in the right shape.")
    r = _Reader(bytes(data), start)
    value = _cbor_item(r, 0)
    if whole and r.left():
        raise PasskeyError("That passkey answer has something left over.")
    return value, r.i


# -- the parts of an answer ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AuthData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    credential_id: bytes = b""
    cose: dict = None


def parse_auth_data(raw: bytes, registering: bool) -> AuthData:
    """The authenticator data. At sign-in exactly 37 bytes (rpId hash, flags, counter: no attested credential, no
    extensions); at registration at least 55 plus the credential id's length, then the credential id and its COSE
    key and nothing after. The model's id (AAGUID) is skipped, never read."""
    if not isinstance(raw, (bytes, bytearray)):
        raise PasskeyError("That passkey answer isn't in the right shape.")
    raw = bytes(raw)
    r = _Reader(raw)
    rp_id_hash, flags, count = r.take(32), r.take(1)[0], int.from_bytes(r.take(4), "big")
    if flags & ED:
        raise PasskeyError("That passkey answer carries extensions Belong didn't ask for.")
    if not registering:
        if len(raw) != 37 or flags & AT:
            raise PasskeyError("That passkey answer isn't in the right shape.")
        return AuthData(rp_id_hash, flags, count)
    if not flags & AT or len(raw) < 55:
        raise PasskeyError("That passkey answer has no new passkey in it.")
    r.take(16)  # the authenticator's model (AAGUID): skipped, never kept
    length = int.from_bytes(r.take(2), "big")
    if length < 1 or length > CREDENTIAL_ID_MAX or len(raw) < 55 + length:
        raise PasskeyError("That passkey answer is cut short.")
    credential_id = r.take(length)
    cose, end = cbor_decode(raw, r.i, whole=False)
    if end != len(raw):
        raise PasskeyError("That passkey answer has something left over.")
    if not isinstance(cose, dict):
        raise PasskeyError("That passkey's key isn't one Belong can use.")
    return AuthData(rp_id_hash, flags, count, credential_id, cose)


def _on_p256(x: int, y: int) -> bool:
    p = _P256_P
    return x < p and y < p and (y * y - (x * x * x - 3 * x + _P256_B)) % p == 0


def _der_length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _der(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_length(len(body)) + body


def _der_int(raw: bytes) -> bytes:
    raw = raw.lstrip(b"\x00") or b"\x00"
    return _der(0x02, (b"\x00" if raw[0] & 0x80 else b"") + raw)


def read_cose_key(cose: dict, offered) -> tuple:
    """(kty, alg, the normalized public key) from a COSE key whose key type, algorithm and curve agree, whose algorithm
    this ceremony offered, and which holds exactly the parts that algorithm has: ES256 a point on P-256 (kept as SPKI),
    RS256 a 2048 to 4096 bit modulus with exponent 65537 (kept as SPKI), EdDSA 32 raw bytes on Ed25519 (kept raw)."""
    bad = PasskeyError("That passkey's key isn't one Belong can use.")
    if not isinstance(cose, dict):
        raise bad
    kty, alg = cose.get(1), cose.get(3)
    if not isinstance(alg, int) or isinstance(alg, bool) or alg not in KTY or alg not in tuple(offered) \
            or kty != KTY[alg]:
        raise bad
    if alg == ES256:
        x, y = cose.get(-2), cose.get(-3)
        if set(cose) != {1, 3, -1, -2, -3} or cose.get(-1) != 1 or not isinstance(x, bytes) or \
                not isinstance(y, bytes) or len(x) != 32 or len(y) != 32 or \
                not _on_p256(int.from_bytes(x, "big"), int.from_bytes(y, "big")):
            raise bad
        return kty, alg, _P256_SPKI + b"\x04" + x + y
    if alg == RS256:
        n, e = cose.get(-1), cose.get(-2)
        if set(cose) != {1, 3, -1, -2} or not isinstance(n, bytes) or not isinstance(e, bytes):
            raise bad
        bits = int.from_bytes(n, "big").bit_length()
        if not RSA_BITS[0] <= bits <= RSA_BITS[1] or int.from_bytes(e, "big") != 65537 or not n[-1] & 1:
            raise bad
        rsa_key = _der(0x30, _der_int(n) + _der_int(e))
        return kty, alg, _der(0x30, _RSA_ALG_ID + _der(0x03, b"\x00" + rsa_key))
    x = cose.get(-2)  # EdDSA, -8 or -19: Ed25519 only
    if set(cose) != {1, 3, -1, -2} or cose.get(-1) != 6 or not isinstance(x, bytes) or len(x) != 32:
        raise bad
    return kty, alg, x


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise PasskeyError("That passkey answer isn't in the right shape.")
        out[k] = v
    return out


def _client_data(raw) -> dict:
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > CLIENT_DATA_MAX:
        raise PasskeyError("That passkey answer isn't in the right shape.")
    try:
        data = json.loads(bytes(raw).decode("utf-8"), object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, ValueError):
        raise PasskeyError("That passkey answer isn't in the right shape.")
    if not isinstance(data, dict):
        raise PasskeyError("That passkey answer isn't in the right shape.")
    return data


def challenge_of(client_data_raw) -> bytes:
    """The challenge an answer's client data names (canonical base64url, 32 bytes), for taking it out of the outstanding
    ones (accounts.Challenges.pop) before anything else is checked."""
    raw = b64url_decode(_client_data(client_data_raw).get("challenge"), 32)
    if len(raw) != 32:
        raise PasskeyError("That passkey answer isn't for this request.")
    return raw


def check_client_data(raw: bytes, kind: str, challenge: bytes, origin) -> None:
    """clientDataJSON: at most CLIENT_DATA_MAX bytes of UTF-8 JSON (no key twice) whose type is this ceremony's
    ("webauthn.create" or "webauthn.get"), whose challenge is the one Belong gave (compared in constant time), whose
    origin is this site's own (origin: one, or a tuple of the exact origins allowed: the account site's own and the
    website's, whose pages share the relying party belong.one), and that wasn't made inside another site's frame
    (crossOrigin true, or a topOrigin)."""
    data = _client_data(raw)
    if data.get("type") != kind:
        raise PasskeyError("That passkey answer is for something else.")
    try:
        given = b64url_decode(data.get("challenge"), 64)
    except PasskeyError:
        given = b""
    if not hmac.compare_digest(given, challenge):
        raise PasskeyError("That passkey answer isn't for this request.")
    allowed = (origin,) if isinstance(origin, str) else tuple(o for o in origin if isinstance(o, str))
    if data.get("origin") not in allowed:
        raise PasskeyError("That passkey answer came from another site.")
    if data.get("crossOrigin", False) is not False or "topOrigin" in data:
        raise PasskeyError("That passkey answer came from inside another site.")


def _check_flags(auth: AuthData, rp_id: str) -> None:
    if not hmac.compare_digest(auth.rp_id_hash, hashlib.sha256(rp_id.encode()).digest()):
        raise PasskeyError("That passkey is for another site.")
    if not auth.flags & UP:
        raise PasskeyError("That passkey answer doesn't show you were there.")
    if not auth.flags & UV:
        raise PasskeyError("Your device didn't check it's you. Passkeys need your fingerprint, face or PIN.")


@dataclass(frozen=True)
class NewPasskey:
    """What Belong keeps of a new passkey (and nothing else about it)."""
    credential_id: str  # canonical base64url
    public_key: bytes
    kty: int
    alg: int
    sign_count: int


def verify_registration(client_data_raw: bytes, attestation_raw: bytes, raw_id: bytes, challenge: bytes, rp_id: str,
                        origin: str, offered) -> NewPasskey:
    """A new passkey's answer, checked: the client data (type webauthn.create), the attestation object (a CBOR map of
    fmt, attStmt and authData; the attestation statement is never read), the authenticator data (this site's rpId
    hash, present, user verified, an attested credential, no extensions), rawId equal to the credential id inside it,
    and its key (read_cose_key)."""
    check_client_data(client_data_raw, "webauthn.create", challenge, origin)
    if not isinstance(attestation_raw, (bytes, bytearray)) or len(attestation_raw) > ATTESTATION_MAX:
        raise PasskeyError("That passkey answer isn't in the right shape.")
    att, _ = cbor_decode(attestation_raw)
    if not isinstance(att, dict) or set(att) != {"fmt", "attStmt", "authData"} or not isinstance(att["fmt"], str) \
            or not isinstance(att["attStmt"], dict) or not isinstance(att["authData"], bytes):
        raise PasskeyError("That passkey answer isn't in the right shape.")
    auth = parse_auth_data(att["authData"], registering=True)
    _check_flags(auth, rp_id)
    if not isinstance(raw_id, (bytes, bytearray)) or not hmac.compare_digest(bytes(raw_id), auth.credential_id):
        raise PasskeyError("That passkey answer doesn't match its own id.")
    kty, alg, public_key = read_cose_key(auth.cose, offered)
    return NewPasskey(b64url(auth.credential_id), public_key, kty, alg, auth.sign_count)


def check_counter(stored: int, new: int) -> bool:
    """A sign-in's counter: 0 then 0 again is fine (a passkey that never counts); after a count, never 0 again and
    always more than before. A copy of a passkey shows up as a counter that didn't move forward."""
    if not isinstance(stored, int) or not isinstance(new, int):
        return False
    if stored == 0 and new == 0:
        return True
    return new > stored


def _der_ecdsa(sig: bytes) -> bool:
    """An ECDSA signature in strict DER: SEQUENCE { INTEGER r, INTEGER s }, minimal lengths, nothing left over (the raw
    64-byte form is refused)."""
    if len(sig) < 8 or len(sig) > 72 or sig[0] != 0x30 or sig[1] != len(sig) - 2:
        return False
    i = 2
    for _ in range(2):
        if i + 2 > len(sig) or sig[i] != 0x02:
            return False
        n = sig[i + 1]
        body = sig[i + 2:i + 2 + n]
        if n < 1 or n > 33 or len(body) != n or body[0] & 0x80 or (n > 1 and body[0] == 0 and not body[1] & 0x80):
            return False
        i += 2 + n
    return i == len(sig)


def verify_signature(public_key: bytes, kty: int, alg: int, signature: bytes, signed: bytes) -> None:
    """The signature over `signed`, with the stored key and algorithm (their key type checked again). Needs available()."""
    if not available():
        raise PasskeyError("Passkeys aren't available on this server.")
    if alg not in KTY or KTY[alg] != kty or not isinstance(signature, (bytes, bytearray)) or \
            not 0 < len(signature) <= SIGNATURE_MAX:
        raise PasskeyError("That passkey's signature isn't right.")
    c = _crypto
    try:
        if alg == ES256:
            if not _der_ecdsa(bytes(signature)):
                raise PasskeyError("That passkey's signature isn't right.")
            key = c["serialization"].load_der_public_key(public_key)
            if not isinstance(key, c["ec"].EllipticCurvePublicKey) or key.curve.name != "secp256r1":
                raise PasskeyError("That passkey's key isn't one Belong can use.")
            key.verify(bytes(signature), signed, c["ec"].ECDSA(c["hashes"].SHA256()))
        elif alg == RS256:
            key = c["serialization"].load_der_public_key(public_key)
            if not isinstance(key, c["rsa"].RSAPublicKey) or not RSA_BITS[0] <= key.key_size <= RSA_BITS[1]:
                raise PasskeyError("That passkey's key isn't one Belong can use.")
            key.verify(bytes(signature), signed, c["padding"].PKCS1v15(), c["hashes"].SHA256())
        else:
            if len(public_key) != 32 or len(signature) != 64:
                raise PasskeyError("That passkey's signature isn't right.")
            c["ed25519"].Ed25519PublicKey.from_public_bytes(public_key).verify(bytes(signature), signed)
    except c["InvalidSignature"]:
        raise PasskeyError("That passkey's signature isn't right.")
    except (ValueError, TypeError):
        raise PasskeyError("That passkey's key isn't one Belong can use.")


def verify_assertion(client_data_raw: bytes, auth_data_raw: bytes, signature: bytes, user_handle: bytes,
                     stored: dict, account_handle: bytes, challenge: bytes, rp_id: str, origin: str) -> int:
    """A sign-in's answer, checked against the stored passkey (stored: its public_key, kty, alg, sign_count): the user
    handle given and equal to the account's (constant time), the client data (type webauthn.get), the authenticator
    data (exactly 37 bytes, this site's rpId hash, present, user verified), the signature over authData and the hash
    of the client data with the stored algorithm, and the counter (check_counter). Returns the new counter; the caller
    still has to win AccountStore.bump_counter."""
    if not isinstance(user_handle, (bytes, bytearray)) or not user_handle or \
            not isinstance(account_handle, (bytes, bytearray)) or \
            not hmac.compare_digest(bytes(user_handle), bytes(account_handle)):
        raise PasskeyError("That passkey isn't for this account.")
    check_client_data(client_data_raw, "webauthn.get", challenge, origin)
    auth = parse_auth_data(auth_data_raw, registering=False)
    _check_flags(auth, rp_id)
    verify_signature(stored["public_key"], stored["kty"], stored["alg"], signature,
                     bytes(auth_data_raw) + hashlib.sha256(bytes(client_data_raw)).digest())
    if not check_counter(stored["sign_count"], auth.sign_count):
        raise PasskeyError("That passkey looks like a copy: its counter didn't move forward.")
    return auth.sign_count


def clean_label(label) -> str:
    """The person's own name for a passkey: plain text, at most LABEL_MAX characters, "Passkey" if empty."""
    text = " ".join(str(label or "").split()) if isinstance(label, str) else ""
    text = "".join(ch for ch in text if ch.isprintable())[:LABEL_MAX].strip()
    return text or "Passkey"
