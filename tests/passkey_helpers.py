"""A software authenticator for the passkey tests (tests/test_passkeys.py, tests/test_signin.py): it makes keys with the
cryptography package and answers WebAuthn ceremonies the way a browser and a device would, with knobs for every way an
answer can be wrong. Imported only where cryptography is installed."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct

from belong import passkeys

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    HAVE_CRYPTOGRAPHY = True
except ImportError:  # the pure tests still run
    HAVE_CRYPTOGRAPHY = False


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def cbor(value) -> bytes:
    """A small CBOR encoder (integers, bytes, text, lists, dicts), definite lengths only."""
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)
    if isinstance(value, bool):
        return bytes([0xf5 if value else 0xf4])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode()
        return head(3, len(raw)) + raw
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor(v) for v in value)
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())
    raise TypeError(type(value))


class Authenticator:
    """One passkey on one device: alg is -7 (ES256), -257 (RS256), -8 or -19 (EdDSA)."""

    def __init__(self, alg: int = passkeys.ES256, credential_id: bytes = None):
        self.alg = alg
        self.credential_id = credential_id or os.urandom(16)
        self.count = 0
        self.counting = True
        if alg == passkeys.ES256:
            self.key = ec.generate_private_key(ec.SECP256R1())
        elif alg == passkeys.RS256:
            self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        else:
            self.key = ed25519.Ed25519PrivateKey.generate()
        self.user_handle = None

    def cose(self) -> dict:
        pub = self.key.public_key()
        if self.alg == passkeys.ES256:
            n = pub.public_numbers()
            return {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        if self.alg == passkeys.RS256:
            n = pub.public_numbers()
            return {1: 3, 3: -257, -1: n.n.to_bytes((n.n.bit_length() + 7) // 8, "big"), -2: (65537).to_bytes(3, "big")}
        raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return {1: 1, 3: self.alg, -1: 6, -2: raw}

    @staticmethod
    def client_data(kind, challenge, origin, **extra) -> bytes:
        data = {"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False, **extra}
        return json.dumps({k: v for k, v in data.items() if v is not None}).encode()

    def register(self, options: dict, origin: str, rp_id: str = None, flags: int = None, kind="webauthn.create",
                 cose: dict = None, raw_id: bytes = None, extra_auth: bytes = b"", client_extra: dict = None,
                 fmt="none", challenge: str = None) -> dict:
        """The browser's answer to navigator.credentials.create(options)."""
        rp_id = rp_id if rp_id is not None else options["rp"]["id"]
        self.user_handle = base64.urlsafe_b64decode(options["user"]["id"] + "==")
        flags = passkeys.UP | passkeys.UV | passkeys.AT if flags is None else flags
        key = cbor(cose if cose is not None else self.cose())
        auth = (hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count) +
                os.urandom(16) + struct.pack(">H", len(self.credential_id)) + self.credential_id + key + extra_auth)
        att = cbor({"fmt": fmt, "attStmt": {}, "authData": auth})
        cd = self.client_data(kind, challenge or options["challenge"], origin, **(client_extra or {}))
        return {"rawId": b64(raw_id if raw_id is not None else self.credential_id),
                "response": {"clientDataJSON": b64(cd), "attestationObject": b64(att)}}

    def sign(self, data: bytes) -> bytes:
        if self.alg == passkeys.ES256:
            return self.key.sign(data, ec.ECDSA(hashes.SHA256()))
        if self.alg == passkeys.RS256:
            return self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        return self.key.sign(data)

    def assert_(self, options: dict, origin: str, rp_id: str = None, flags: int = None, kind="webauthn.get",
                user_handle: bytes = None, count: int = None, raw_signature: bool = False, tamper: bool = False,
                client_extra: dict = None, extra_auth: bytes = b"", challenge: str = None) -> dict:
        """The browser's answer to navigator.credentials.get(options)."""
        rp_id = rp_id if rp_id is not None else options["rpId"]
        if count is None:
            if self.counting:
                self.count += 1
            count = self.count
        flags = passkeys.UP | passkeys.UV if flags is None else flags
        auth = hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", count) + extra_auth
        cd = self.client_data(kind, challenge or options["challenge"], origin, **(client_extra or {}))
        sig = self.sign(auth + hashlib.sha256(cd).digest())
        if raw_signature and self.alg == passkeys.ES256:
            r, s = decode_dss_signature(sig)
            sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        if tamper:
            sig = sig[:-1] + bytes([sig[-1] ^ 1])
        handle = self.user_handle if user_handle is None else user_handle
        return {"rawId": b64(self.credential_id), "response": {
            "clientDataJSON": b64(cd), "authenticatorData": b64(auth), "signature": b64(sig),
            "userHandle": b64(handle or b"")}}
