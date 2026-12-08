"""Belong as the authorization server for the person's own AI (SPEC §2, "Your own AI"; TRUST.md #110 to #115). OPEN
SOURCE.

A person adds Belong to their AI (Claude, ChatGPT or any other) as a connector. The AI sends them to Belong's own page,
where they sign in (Google, or this browser's session) or sign up (Google, then first name, birthday, gender, username,
and a compute puzzle solved in the browser, or with BELONG_VERIFY=on a made-up phone number confirmed once by a code
instead), see what the AI may do, and press Connect. The AI gets a code it
swaps for tokens. It never sees a Google sign-in, code or number. Fixed rules, as OAuth 2.1 and the MCP
authorization specification ask:

  Addresses     one issuer per address the server answers to: https://NAME, its resource https://NAME/mcp (plain http
                only on this computer). Everything minted carries its issuer and works only there.
  Clients       a client id is an AI's own metadata document at an https address (fetched under cimd.py's rules,
                checked here: its id, a name, 1 to 10 sign-in addresses sharing the document's origin or on this
                computer, no secret), or an id Belong issued when the AI registered (stateless: the id carries its
                redirects and name under Belong's MAC; nothing is stored until a connection is made).
  Requests      a sign-in returns only to an address the client registered, matched exactly (on this computer, any
                port, RFC 8252); response type "code"; PKCE with S256 only; the resource, if given, is exactly this
                server's; scopes only from SCOPES (account management is never offered). Errors show on Belong's own
                page, never sent to an address someone registered, except to a known AI's own address
                (clients.py). Every redirect carries the issuer (iss).
  Codes         32 random bytes, kept only as a hash, for 60 seconds, once; a code used again revokes the connection
                it made.
  Access tokens 15 minutes, never stored: each carries its connection and resource under Belong's MAC and is checked
                against the connection on every call (so disconnecting ends it at once, and a restart doesn't).
  Renewal       a new renewal token on every use, only hashes kept (every spent one too); reusing any spent one
                disconnects that AI and tells the person. A connection ends after 90 days without use, or a year.
  Known AIs     a connection counts as known (it skips the compute puzzle each new listing needs) in one of two ways:
                the client is a known AI's signing document and every token request carries an assertion signed with
                that company's published keys (jws.py); or the sign-in returns to that AI's own address and every
                token request (the code swapped and every renewal) comes from an address in that company's own
                published egress ranges (from_egress; the caller's address as the server reads it). Never by a name,
                an id or a redirect alone; known can only be lost (a renewal from outside the ranges loses it).

Nothing here reaches the network: the client document fetch is handed in (cimd.Fetcher on the server, a stub in tests),
and so is the clock. Standard library, clients.py, jws.py and banned.py only.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from .jws import b64url, b64url_decode, verify as verify_assertion
from .banned import folded
from .clients import KNOWN_AIS

SCOPES = ("account:read", "account:settings", "listings:read", "listings:write", "matches:read", "matches:answer",
          "messages:read", "messages:send")
OFFLINE = "offline_access"
# What the consent page says the AI may do: one line per kind of thing it asked about (listings, matches, messages,
# account), the line for exactly the scopes of that kind it asked for, never more.
SCOPE_LINES = (
    (("listings:read", "listings:write"), "See and change your listings, hidden details included"),
    (("listings:read",), "See your listings, hidden details included"),
    (("listings:write",), "Change your listings, hidden details included"),
    (("matches:read", "matches:answer"), "See your matches and answer them"),
    (("matches:read",), "See your matches"),
    (("matches:answer",), "Answer your matches"),
    (("messages:read", "messages:send"), "Read and send your messages"),
    (("messages:read",), "Read your messages"),
    (("messages:send",), "Send messages"),
    (("account:read", "account:settings"), "See your account and change your settings"),
    (("account:read",), "See your account"),
    (("account:settings",), "Change your settings"),
)
ACCESS_SECONDS = 15 * 60
CODE_SECONDS = 60
SPENT_CODE_SECONDS = 120
PENDING_SECONDS = 10 * 60
PENDING_MAX = 1000
PENDING_PER_PEER_PER_HOUR = 10
FLOW_COOKIES_MAX = 5
REFRESH_PER_HOUR = 120
# Registrations and token requests: counted per caller address first (one address can never use up everyone's), then
# against a server-wide cap far above what one address may send.
REGISTER_PER_PEER_PER_MINUTE = 20
REGISTER_PER_MINUTE = 6000
TOKEN_PER_PEER_PER_MINUTE = 600
TOKEN_PER_MINUTE = 30000
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_MAX_SECONDS = 300
NAME_MAX = 60
REDIRECTS_MAX = 10
URI_MAX = 512
STATE_MAX = 512
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
_DCR_ID = re.compile(r"cl_([A-Za-z0-9_-]{1,2000})\.([A-Za-z0-9_-]{32})")
_ACCESS = re.compile(r"at_([A-Za-z0-9_-]{1,800})\.([A-Za-z0-9_-]{43})")
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")

# What Belong's own page says (sentence case, plain words; the page shows them as they are).
NO_CLIENT = "This AI can't connect to Belong."
NOT_CHECKED = "This AI couldn't be checked. Try again in a minute."
BAD_REDIRECT = "This AI's sign-in address doesn't match."
BAD_REQUEST = "This AI's sign-in request isn't one Belong can accept."
EXPIRED = "This sign-in has expired. Start again from your AI."
BUSY = "Too many sign-ins at once. Try again in a minute."


class OAuthError(Exception):
    """A token, registration or revocation request refused: its HTTP status, the RFC 6749 error code and a short
    description that never says which check failed beyond that code."""

    def __init__(self, status: int, error: str, description: str = ""):
        super().__init__(error)
        self.status, self.error, self.description = status, error, description

    def body(self) -> dict:
        return {"error": self.error, **({"error_description": self.description} if self.description else {})}


class PageError(Exception):
    """An authorize request refused on Belong's own page (one plain sentence)."""


class RedirectError(Exception):
    """An authorize request refused by sending the AI back to its own (known AI's) address with the error."""

    def __init__(self, url: str):
        super().__init__(url)
        self.url = url


@dataclass(frozen=True)
class Client:
    client_id: str
    kind: str  # "cimd" or "dcr"
    name: str  # as the AI gives it (shown as its own words, never trusted)
    redirect_uris: tuple
    auth_method: str = "none"  # or "private_key_jwt", only for a known AI's signing document
    jwks: dict | None = None

    def row(self) -> dict:
        return {"client_id": self.client_id, "kind": self.kind, "name": self.name,
                "redirect_uris": list(self.redirect_uris)}


@dataclass
class Pending:
    key: str
    binding: str
    client: Client
    redirect_uri: str
    challenge: str
    issuer: str
    resource: str
    scopes: tuple
    offline: bool
    state: str | None
    maker: str | None
    expires: float
    account_id: str | None = None


@dataclass
class _Code:
    client: Client
    redirect_uri: str
    challenge: str
    issuer: str
    resource: str
    scopes: tuple
    offline: bool
    account_id: str
    maker: str | None
    label: str
    expires: float


# -- addresses ----------------------------------------------------------------------------------------------------

def resource_of(issuer: str) -> str:
    return issuer + "/mcp"


def host_of(issuer: str) -> str:
    """The name in an issuer, without scheme or port (what the account store keeps a connection under)."""
    return (urlsplit(issuer).hostname or "").lower() if issuer else ""


def _norm_resource(value: str) -> str | None:
    """A resource as compared: scheme and host case-insensitive, one trailing slash after /mcp allowed (the alias)."""
    if not isinstance(value, str) or len(value) > URI_MAX:
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if parts.query or parts.fragment or parts.username or parts.password or not parts.hostname:
        return None
    path = parts.path[:-1] if parts.path.endswith("/") and parts.path != "/" else parts.path
    return f"{parts.scheme.lower()}://{parts.hostname.lower()}{f':{port}' if port else ''}{path}"


def resource_ok(given, issuer: str) -> bool:
    """Is this the resource of this issuer (exactly, or with the trailing slash the alias /mcp/ has)?"""
    return _norm_resource(given) is not None and _norm_resource(given) == _norm_resource(resource_of(issuer))


def resource_metadata(issuer: str, trailing: bool = False) -> dict:
    """RFC 9728, for this address (offline_access left out, as the MCP specification asks)."""
    return {"resource": resource_of(issuer) + ("/" if trailing else ""), "authorization_servers": [issuer],
            "scopes_supported": list(SCOPES), "bearer_methods_supported": ["header"], "resource_name": "Belong",
            "resource_documentation": issuer + "/trust#your-own-ai"}


def server_metadata(issuer: str) -> dict:
    """RFC 8414, for this address."""
    return {"issuer": issuer, "authorization_endpoint": issuer + "/oauth/authorize",
            "token_endpoint": issuer + "/oauth/token", "registration_endpoint": issuer + "/oauth/register",
            "revocation_endpoint": issuer + "/oauth/revoke", "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
            "token_endpoint_auth_signing_alg_values_supported": ["RS256"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "client_id_metadata_document_supported": True, "authorization_response_iss_parameter_supported": True,
            "scopes_supported": list(SCOPES) + [OFFLINE]}


# -- sign-in addresses ----------------------------------------------------------------------------------------------

def _split(uri):
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError:
        return None
    return parts, port


def loopback(uri) -> bool:
    """Is this an address on this computer (http, 127.0.0.1, [::1] or localhost)?"""
    got = _split(uri) if isinstance(uri, str) else None
    if got is None:
        return False
    parts, _ = got
    return parts.scheme == "http" and "@" not in parts.netloc and (parts.hostname or "") in LOOPBACK_HOSTS


def uri_problem(uri) -> str | None:
    """Why this can't be a registered sign-in address (https, or http on this computer; no fragment, no user part, no
    wildcard), or None."""
    if not isinstance(uri, str) or not 0 < len(uri) <= URI_MAX or not uri.isascii() or \
            any(c in uri for c in " \t\r\n\\*"):
        return "not an address"
    got = _split(uri)
    if got is None:
        return "not an address"
    parts, port = got
    if parts.fragment or "#" in uri or parts.username is not None or "@" in parts.netloc or not parts.hostname:
        return "not an address"
    if parts.scheme == "https" or loopback(uri):
        return None
    return "not https"


def _loopback_key(uri: str) -> tuple:
    """A loopback address without its port, localhost read as 127.0.0.1 (RFC 8252 7.3)."""
    parts, _ = _split(uri)
    host = parts.hostname.lower()
    host = "127.0.0.1" if host == "localhost" else host
    return parts.scheme, host, parts.path or "/", parts.query


def redirect_ok(registered, given) -> bool:
    """Does this sign-in address match one the client registered: exactly the same string, or, on this computer only,
    the same but for its port?"""
    if not isinstance(given, str) or uri_problem(given):
        return False
    for r in registered:
        if r == given:
            return True
        if loopback(r) and loopback(given) and _loopback_key(r) == _loopback_key(given):
            return True
    return False


def _origin(uri: str) -> tuple:
    parts, port = _split(uri)
    return parts.scheme, (parts.hostname or "").lower(), port or (443 if parts.scheme == "https" else 80)


def _pattern_hit(pattern: str, text: str):
    """A known AI's address pattern matched against the WHOLE text (never a search inside it)."""
    return re.fullmatch(pattern, text)


def _known_redirect(uri, known=KNOWN_AIS) -> tuple:
    """(entry key, the callback id a pattern matched or None) for a known AI's own sign-in address, matched whole;
    (None, None) otherwise."""
    if not isinstance(uri, str):
        return None, None
    for key, entry in known.items():
        if uri in entry.get("redirect_uris", ()):
            return key, None
        for pattern in entry.get("redirect_patterns", ()):
            m = _pattern_hit(pattern, uri)
            if m:
                return key, m.groupdict().get("cb")
    return None, None


def _published_id(key: str, client_id: str, known=KNOWN_AIS) -> tuple:
    """(is this client id one the entry publishes, the callback id it is for or None)."""
    entry = known[key]
    if client_id in entry.get("client_ids", ()) or client_id in entry.get("signing_client_ids", ()):
        return True, None
    for pattern in entry.get("client_id_patterns", ()):
        m = _pattern_hit(pattern, client_id)
        if m:
            return True, m.groupdict().get("cb")
    return False, None


def redirect_known(client: Client, redirect_uri, known=KNOWN_AIS) -> str | None:
    """The maker of a known AI, when this request returns to that AI's own address and the client registered it; else
    None. It decides only how the consent page names the AI and where authorize errors may go, never "known"."""
    if not isinstance(redirect_uri, str) or redirect_uri not in client.redirect_uris:
        return None
    key, cb = _known_redirect(redirect_uri, known)
    if key is None:
        return None
    _, id_cb = _published_id(key, client.client_id, known)
    if id_cb is not None and id_cb != cb:
        return None  # a per-callback client id goes only with its own callback
    return known[key]["maker"]


def known_name(maker, known=KNOWN_AIS) -> tuple:
    """(product, maker) of a known AI by its maker."""
    for entry in known.values():
        if entry["maker"] == maker:
            return entry["name"], maker
    return None, None


# -- client documents and registrations ---------------------------------------------------------------------------

def clean_name(name) -> str | None:
    """A client's name as it may be shown (as its own words): NFKC, printable, trimmed, at most NAME_MAX characters,
    and never one that reads as Belong. None otherwise."""
    if not isinstance(name, str):
        return None
    text = " ".join(unicodedata.normalize("NFKC", name).split())
    if not text or len(text) > NAME_MAX or not text.isprintable():
        return None
    if any(unicodedata.category(c) in ("Cf", "Co", "Cn") for c in text):
        return None
    letters = re.sub(r"[^a-z]", "", folded(text))
    if "belong" in letters or "belong" in re.sub(r"(.)\1+", r"\1", letters):
        return None
    return text


def _redirect_list(uris) -> tuple | None:
    if not isinstance(uris, list) or not 1 <= len(uris) <= REDIRECTS_MAX:
        return None
    if any(uri_problem(u) for u in uris) or len(set(uris)) != len(uris):
        return None
    return tuple(uris)


def _signing_entry(client_id: str, known=KNOWN_AIS):
    for key, entry in known.items():
        if client_id in entry.get("signing_client_ids", ()):
            return key
    return None


_EGRESS_NETS: dict = {}


def _egress_nets(ranges: tuple) -> tuple:
    """A company's published egress ranges as networks (read once; a range that isn't one is left out)."""
    if ranges not in _EGRESS_NETS:
        nets = []
        for r in ranges:
            try:
                nets.append(ipaddress.ip_network(r, strict=True))
            except (TypeError, ValueError):
                continue
        _EGRESS_NETS[ranges] = tuple(nets)
    return _EGRESS_NETS[ranges]


def caller_address(peer):
    """The caller's address as an IP address (an IPv4 address written as IPv6 read as IPv4), or None."""
    if not isinstance(peer, str) or not 0 < len(peer) <= 64:
        return None
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def from_egress(maker, peer, known=KNOWN_AIS) -> bool:
    """Did this request come from inside that company's own published egress ranges (clients.py "egress")? Only an
    address the server read itself (server.py's _peer: the connection's, or X-Forwarded-For only behind its own proxy);
    none, or one that isn't an address, never does."""
    ip = caller_address(peer)
    if ip is None or not maker:
        return False
    for entry in known.values():
        if entry.get("maker") == maker and any(ip in net for net in _egress_nets(tuple(entry.get("egress", ())))):
            return True
    return False


def _origin_ok(client_id: str, uris: tuple, known=KNOWN_AIS) -> bool:
    """Every sign-in address not on this computer shares the document's origin, except a known AI's own addresses
    for its own published ids (so the consent page can't name one host while the code goes to another)."""
    home = _origin(client_id)
    for u in uris:
        if loopback(u) or _origin(u) == home:
            continue
        key, cb = _known_redirect(u, known)
        if key is None:
            return False
        published, id_cb = _published_id(key, client_id, known)
        if not published or (id_cb is not None and id_cb != cb):
            return False
    return True


def client_from_document(url: str, doc, known=KNOWN_AIS) -> Client | None:
    """A client from its fetched metadata document, or None: a JSON object whose client_id is exactly its own address,
    a name (clean_name), 1 to 10 sign-in addresses (uri_problem) sharing its origin (_origin_ok), and no secret: no
    token_endpoint_auth_method but "none", or "private_key_jwt" only for a known AI's signing document (with its keys
    in "jwks"). Members Belong doesn't use are ignored."""
    if not isinstance(doc, dict) or doc.get("client_id") != url:
        return None
    name, uris = clean_name(doc.get("client_name")), _redirect_list(doc.get("redirect_uris"))
    if name is None or uris is None or not _origin_ok(url, uris, known):
        return None
    method = doc.get("token_endpoint_auth_method", "none")
    if method == "private_key_jwt":
        if _signing_entry(url, known) is None or not isinstance(doc.get("jwks"), dict):
            return None
        return Client(url, "cimd", name, uris, "private_key_jwt", doc["jwks"])
    if method != "none":
        return None
    return Client(url, "cimd", name, uris)


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


class _Window:
    """At most `limit` events in `seconds`, per key (in memory)."""

    def __init__(self, limit: int, seconds: float):
        self.limit, self.seconds = limit, seconds
        self._seen: dict = {}

    def allow(self, key, now: float) -> bool:
        times = self._seen.setdefault(key, deque())
        while times and now - times[0] >= self.seconds:
            times.popleft()
        if len(self._seen) > 10000:
            self._seen = {k: v for k, v in self._seen.items() if v}
        if len(times) >= self.limit:
            return False
        times.append(now)
        return True


# -- the authorization server ----------------------------------------------------------------------------------------

class OAuth:
    """One per server, over the account store. key: the account key (the codes' and tokens' MACs come from it, so a
    restart keeps access tokens working); fetch(url, peer) -> dict: the client document fetch (cimd.Fetcher), None
    for no client documents at all; clock: seconds since the epoch (time.time). on_event(kind, grant row): what the
    person's phone must be told ("reused": a spent code or renewal token came back, "unsigned": a known AI's renewal
    came without its signature, "revoked": an AI revoked its own connection), called after the connection is gone."""

    def __init__(self, store, key: bytes, fetch=None, clock=time.time, on_event=None, known_ais=None):
        self.store = store
        self.known = KNOWN_AIS if known_ais is None else known_ais  # clients.py's list (a sandbox may pass its own)
        self._dcr_key = hmac.new(key, b"oauth dcr", hashlib.sha256).digest()
        self._access_key = hmac.new(key, b"oauth access", hashlib.sha256).digest()
        self.fetch = fetch
        self.clock = clock
        self.on_event = on_event
        self._lock = threading.RLock()
        self._pending: dict = {}
        self._codes: dict = {}
        self._spent_codes: dict = {}  # sha256(code) -> (grant id, until)
        self._denied: dict = {}  # access token MAC -> exp
        self._jtis: dict = {}  # (client id, jti) -> exp
        self._per_peer = _Window(PENDING_PER_PEER_PER_HOUR, 3600)
        self._register_peer = _Window(REGISTER_PER_PEER_PER_MINUTE, 60)
        self._register = _Window(REGISTER_PER_MINUTE, 60)
        self._token_peer = _Window(TOKEN_PER_PEER_PER_MINUTE, 60)
        self._token = _Window(TOKEN_PER_MINUTE, 60)
        self._refresh = _Window(REFRESH_PER_HOUR, 3600)

    # -- time ------------------------------------------------------------------------------------------------------

    def now_iso(self) -> str:
        return datetime.fromtimestamp(self.clock(), timezone.utc).replace(tzinfo=None, microsecond=0).isoformat() + "Z"

    def _trim(self, now: float) -> None:
        self._pending = {k: p for k, p in self._pending.items() if p.expires > now}
        self._codes = {k: c for k, c in self._codes.items() if c.expires > now}
        self._spent_codes = {k: v for k, v in self._spent_codes.items() if v[1] > now}
        self._denied = {k: v for k, v in self._denied.items() if v > now}
        self._jtis = {k: v for k, v in self._jtis.items() if v > now}

    # -- registration (deprecated in MCP, still accepted) -------------------------------------------------------------

    @staticmethod
    def _caller(peer) -> str:
        """The key a caller's own rate limit counts under: its address, so one address never uses up another's."""
        return str(peer)

    def register(self, body, peer=None) -> dict:
        """Dynamic client registration, stateless: the id carries the redirects and name under Belong's MAC, and
        nothing is stored. Every client registered here is public: a request for another way to authenticate is
        answered "none" (RFC 7591 lets the server replace what was asked), never refused. peer: the caller's address,
        for its own rate limit. OAuthError (400 invalid_redirect_uri / invalid_client_metadata, 429)."""
        now = self.clock()
        with self._lock:
            if not (self._register_peer.allow(self._caller(peer), now) and self._register.allow("all", now)):
                raise OAuthError(429, "temporarily_unavailable")
        if not isinstance(body, dict):
            raise OAuthError(400, "invalid_client_metadata", "Not a JSON object.")
        uris = _redirect_list(body.get("redirect_uris"))
        if uris is None:
            raise OAuthError(400, "invalid_redirect_uri", "Give 1 to 10 https sign-in addresses, or on this computer.")
        name = clean_name(body.get("client_name", "An AI")) if body.get("client_name") is not None else "An AI"
        if name is None:
            raise OAuthError(400, "invalid_client_metadata", "That name can't be used.")
        for grant in body.get("grant_types") or ["authorization_code"]:
            if grant not in ("authorization_code", "refresh_token"):
                raise OAuthError(400, "invalid_client_metadata", "Only the code and renewal grants are offered.")
        if any(r != "code" for r in body.get("response_types") or ["code"]):
            raise OAuthError(400, "invalid_client_metadata", "Only the code response is offered.")
        issued = int(now)
        payload = _canonical({"n": name, "r": list(uris), "t": issued})
        mac = b64url(hmac.new(self._dcr_key, payload, hashlib.sha256).digest())[:32]
        client_id = f"cl_{b64url(payload)}.{mac}"
        return {"client_id": client_id, "client_id_issued_at": issued, "redirect_uris": list(uris),
                "client_name": name, "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}

    def _dcr_mac_ok(self, payload: bytes, mac: str) -> bool:
        return hmac.compare_digest(b64url(hmac.new(self._dcr_key, payload, hashlib.sha256).digest())[:32], mac)

    def dcr_client(self, client_id) -> Client | None:
        """The client a registration id stands for, if Belong issued it (its MAC checks), else None. Ids don't run
        out: they store nothing."""
        m = _DCR_ID.fullmatch(client_id) if isinstance(client_id, str) else None
        if m is None:
            return None
        payload = b64url_decode(m.group(1))
        if payload is None or not self._dcr_mac_ok(payload, m.group(2)):
            return None
        try:
            data = json.loads(payload)
        except ValueError:
            return None
        uris = _redirect_list(data.get("r")) if isinstance(data, dict) else None
        name = clean_name(data.get("n")) if isinstance(data, dict) else None
        if uris is None or name is None:
            return None
        return Client(client_id, "dcr", name, uris)

    def client(self, client_id, peer=None) -> Client:
        """The client behind a client id: a registration id Belong issued, or an https metadata document fetched now
        (cimd.py's rules). PageError otherwise."""
        if isinstance(client_id, str) and client_id.startswith("cl_"):
            found = self.dcr_client(client_id)
            if found is None:
                raise PageError(NO_CLIENT)
            return found
        if not isinstance(client_id, str) or not client_id.startswith("https://") or self.fetch is None:
            raise PageError(NO_CLIENT)
        parts = _split(client_id)
        if parts is None or parts[0].path in ("", "/"):
            raise PageError(NO_CLIENT)
        try:
            doc = self.fetch(client_id, peer)
        except Exception:  # the fetch's own refusal, whatever it is: nothing more is said
            raise PageError(NOT_CHECKED)
        found = client_from_document(client_id, doc, self.known)
        if found is None:
            raise PageError(NO_CLIENT)
        return found

    # -- the authorize request -------------------------------------------------------------------------------------

    @staticmethod
    def error_redirect(redirect_uri: str, error: str, description: str, state, issuer: str) -> str:
        q = {"error": error, "error_description": description}
        if state is not None:
            q["state"] = state
        q["iss"] = issuer
        return redirect_uri + ("&" if "?" in redirect_uri else "?") + urlencode(q)

    def authorize(self, params: dict, issuer: str, peer=None) -> tuple:
        """Check an authorize request (each parameter once: the server refuses a repeated one) and keep it pending for
        Belong's page: (pending key, the flow cookie's value, which only its hash is kept against). PageError for a
        refusal shown on Belong's own page; RedirectError for one sent back to a known AI's own address."""
        if not isinstance(params, dict):
            raise PageError(BAD_REQUEST)
        client = self.client(params.get("client_id"), peer)
        redirect_uri = params.get("redirect_uri")
        if not redirect_ok(client.redirect_uris, redirect_uri):
            raise PageError(BAD_REDIRECT)
        maker = redirect_known(client, redirect_uri, self.known)
        state = params.get("state")

        def refuse(error: str, description: str):
            if self._may_redirect_errors(maker) and (state is None or (isinstance(state, str) and
                                                                          len(state) <= STATE_MAX)):
                raise RedirectError(self.error_redirect(redirect_uri, error, description, state, issuer))
            raise PageError(BAD_REQUEST)

        if state is not None and (not isinstance(state, str) or len(state) > STATE_MAX):
            refuse("invalid_request", "state too long")
        if params.get("response_type") != "code":
            refuse("unsupported_response_type", "only code")
        if not self._challenge_ok(params):
            refuse("invalid_request", "PKCE with S256 is required")
        if params.get("resource") is not None and not resource_ok(params["resource"], issuer):
            refuse("invalid_target", "not this server's resource")
        scope = params.get("scope")
        asked = SCOPES
        offline = False
        if scope is not None:
            words = scope.split(" ") if isinstance(scope, str) else None
            if not words or any(w not in SCOPES + (OFFLINE,) for w in words):
                refuse("invalid_scope", "not a scope Belong offers")
            offline = OFFLINE in words
            asked = tuple(s for s in SCOPES if s in words) or SCOPES
        now = self.clock()
        cookie = secrets.token_urlsafe(32)
        with self._lock:
            self._trim(now)
            if len(self._pending) >= PENDING_MAX or not self._per_peer.allow(peer, now):
                raise PageError(BUSY)
            key = secrets.token_urlsafe(24)
            self._pending[key] = Pending(key, hashlib.sha256(cookie.encode()).hexdigest(), client, redirect_uri,
                                         params["code_challenge"], issuer, resource_of(issuer), asked, offline,
                                         state, maker, now + PENDING_SECONDS)
        return key, cookie

    @staticmethod
    def _may_redirect_errors(maker) -> bool:
        """May a refused authorize request go back to its sign-in address? Only a known AI's own (else Belong would
        redirect anywhere anyone registered): every other refusal shows on Belong's page."""
        return maker is not None

    @staticmethod
    def _challenge_ok(params: dict) -> bool:
        """PKCE with S256 and a 43-character challenge: never plain, never left out."""
        return params.get("code_challenge_method") == "S256" and isinstance(params.get("code_challenge"), str) and \
            _CHALLENGE.fullmatch(params["code_challenge"]) is not None

    @staticmethod
    def _bound(p: Pending, cookie: str) -> bool:
        """Is this the browser that started the request (the hash of its own flow cookie)?"""
        return hmac.compare_digest(p.binding, hashlib.sha256(cookie.encode()).hexdigest())

    def pending(self, key, cookie) -> Pending | None:
        """The pending request this browser started (its flow cookie's hash), while it is live; else None."""
        if not isinstance(key, str) or not isinstance(cookie, str):
            return None
        with self._lock:
            self._trim(self.clock())
            p = self._pending.get(key)
            if p is None or not self._bound(p, cookie):
                return None
            return p

    def bind(self, key, cookie, account_id: str) -> bool:
        """The account this browser signed in or up as, for this pending request (approve needs the same one)."""
        with self._lock:
            p = self.pending(key, cookie)
            if p is None:
                return False
            p.account_id = account_id
            return True

    def label(self, p) -> str:
        """How the connection is named from then on (its frozen consent wording): "Claude, by Anthropic", or the
        address the client is known by."""
        if p.maker:
            product, maker = known_name(p.maker, self.known)
            if product:
                return f"{product}, by {maker}"
        return OAuth.who_host(p.client, p.redirect_uri)

    @staticmethod
    def who_host(client: Client, redirect_uri: str) -> str:
        if all(loopback(u) for u in client.redirect_uris):
            return "A program on this computer"
        if client.kind == "cimd":
            return _origin(client.client_id)[1]
        return _origin(redirect_uri)[1]

    def consent_view(self, p: Pending) -> dict:
        """What Belong's consent page shows (the Warden checks its shape before it is sent: Warden.exit_ai_consent):
        who (a known AI by name and maker; any other by the address it is known by, its own name marked as
        self-given), where its sign-in returns, whether that is this computer, and one line per granted scope."""
        product, maker = known_name(p.maker, self.known) if p.maker else (None, None)
        on_this_computer = loopback(p.redirect_uri)
        who = product or self.who_host(p.client, p.redirect_uri)
        self_named = None if product or p.client.name == "An AI" or p.client.name == who else p.client.name
        return {"who": who, "maker": maker, "self_named": self_named,
                "returns_to": "this computer" if on_this_computer else _origin(p.redirect_uri)[1],
                "this_computer": on_this_computer,
                "can": [line for scopes, line in SCOPE_LINES
                        if set(scopes) == {s for s in p.scopes if s.split(":")[0] == scopes[0].split(":")[0]}]}

    def _done(self, key: str) -> None:
        self._pending.pop(key, None)

    def approve(self, key, cookie, account_id: str) -> tuple:
        """The person pressed Connect: a code for the AI. (the redirect with code, state and iss, the connection's
        label). PageError if the request isn't this browser's live one, or was signed in as another account."""
        with self._lock:
            p = self.pending(key, cookie)
            if p is None or p.account_id is None or not hmac.compare_digest(p.account_id, str(account_id)):
                raise PageError(EXPIRED)
            self._done(key)
            code = secrets.token_urlsafe(32)
            label = self.label(p)
            self._codes[hashlib.sha256(code.encode()).hexdigest()] = _Code(
                p.client, p.redirect_uri, p.challenge, p.issuer, p.resource, p.scopes, p.offline, account_id, p.maker,
                label, self.clock() + CODE_SECONDS)
        q = {"code": code}
        if p.state is not None:
            q["state"] = p.state
        q["iss"] = p.issuer
        return p.redirect_uri + ("&" if "?" in p.redirect_uri else "?") + urlencode(q), label

    def deny(self, key, cookie) -> str:
        """The person pressed Cancel: back to the AI with access_denied (always a redirect: they have acted)."""
        with self._lock:
            p = self.pending(key, cookie)
            if p is None:
                raise PageError(EXPIRED)
            self._done(key)
        return self.error_redirect(p.redirect_uri, "access_denied", "The person didn't connect.", p.state, p.issuer)

    # -- tokens ------------------------------------------------------------------------------------------------------

    def access_token(self, grant_id: str, resource: str, now: float, scopes: str) -> str:
        """An access token: its connection, resource, end and the scopes it was issued with (a renewal that narrows
        them gives a narrower token, RFC 6749 6), under Belong's MAC."""
        body = f"{grant_id}|{_norm_resource(resource)}|{int(now) + ACCESS_SECONDS}|{scopes}".encode()
        mac = b64url(hmac.new(self._access_key, body, hashlib.sha256).digest())
        return f"at_{b64url(body)}.{mac}"

    def _access_parts(self, token) -> tuple | None:
        """(grant id, resource, exp, mac, scopes) of an access token whose MAC checks, else None."""
        m = _ACCESS.fullmatch(token) if isinstance(token, str) else None
        if m is None:
            return None
        body = b64url_decode(m.group(1))
        if body is None or not self._mac_ok(body, m.group(2)):
            return None
        try:
            grant_id, resource, exp, scopes = body.decode().split("|")
            return grant_id, resource, int(exp), m.group(2), scopes
        except (ValueError, UnicodeDecodeError):
            return None

    def _mac_ok(self, body: bytes, mac: str) -> bool:
        return hmac.compare_digest(b64url(hmac.new(self._access_key, body, hashlib.sha256).digest()), mac)

    @staticmethod
    def _audience_ok(token_resource: str, grant: dict, issuer: str) -> bool:
        """Was the token made for this address's resource (exactly, the /mcp/ alias included), and its connection made
        at this address? A token from another address, or anything else, never works here."""
        return token_resource == _norm_resource(resource_of(issuer)) and grant["host"] == host_of(issuer)

    def _grant_for(self, grant_id: str):
        """The connection, read from the store on every call (so disconnecting ends it at once), or None."""
        return self.store.grant(grant_id)

    def _grant_live(self, grant: dict) -> bool:
        idle = (datetime.fromtimestamp(self.clock(), timezone.utc).date() - timedelta(days=90)).isoformat()
        oldest = (datetime.fromtimestamp(self.clock(), timezone.utc).date() - timedelta(days=365)).isoformat()
        return grant["last_used_on"] > idle and grant["created_on"] > oldest

    def check_access(self, token, issuer: str) -> dict | None:
        """The connection an access token stands for, if its MAC checks, it hasn't run out or been revoked, it was
        made for this address's resource, and its connection is still there and live (read on every call, so a
        disconnect takes effect at once). Else None. Its scopes are those of the connection the token was issued
        with, so a narrowed renewal's token never calls more (and a connection's own scopes still bound it)."""
        parts = self._access_parts(token)
        if parts is None:
            return None
        grant_id, resource, exp, mac, issued = parts
        now = self.clock()
        if exp <= now:
            return None
        with self._lock:
            if mac in self._denied:
                return None
        grant = self._grant_for(grant_id)
        if grant is None or not self._grant_live(grant) or not self._audience_ok(resource, grant, issuer):
            return None
        today = self.now_iso()[:10]
        if grant["last_used_on"] != today:
            self.store.touch_grant(grant_id, today)
        return {**grant, "scopes": self._issued_scopes(grant["scopes"], issued)}

    @staticmethod
    def _issued_scopes(connection: str, issued: str) -> str:
        """What a call with this token may do: the connection's scopes that the token was issued with, never more."""
        return " ".join(s for s in connection.split() if s in issued.split())

    @staticmethod
    def _one(form: dict, name: str, required: bool = True):
        values = form.get(name)
        if values is None:
            if required:
                raise OAuthError(400, "invalid_request", f"{name} is missing")
            return None
        if not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], str):
            raise OAuthError(400, "invalid_request", f"{name} given more than once")
        return values[0]

    @staticmethod
    def _pkce_ok(verifier, challenge: str) -> bool:
        if not isinstance(verifier, str) or not _VERIFIER.fullmatch(verifier):
            return False
        return hmac.compare_digest(b64url(hashlib.sha256(verifier.encode()).digest()), challenge)

    def _assertion_ok(self, client: Client, form: dict, issuer: str) -> bool:
        """A client assertion from a known AI's signing document: the right type, signed with the keys of its document
        (jws.verify), iss and sub the client, aud this server's token endpoint or issuer, live for at most
        ASSERTION_MAX_SECONDS, its jti never seen before."""
        if client.auth_method != "private_key_jwt" or client.jwks is None:
            return False
        if self._one(form, "client_assertion_type", False) != ASSERTION_TYPE:
            return False
        claims = verify_assertion(self._one(form, "client_assertion", False), client.jwks)
        if claims is None:
            return False
        now = self.clock()
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        exp, iat, jti = claims.get("exp"), claims.get("iat"), claims.get("jti")
        if claims.get("iss") != client.client_id or claims.get("sub") != client.client_id:
            return False
        if not any(a in (issuer, issuer + "/oauth/token") for a in auds if isinstance(a, str)):
            return False
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (exp, iat)):
            return False
        if not (exp > now and exp - iat <= ASSERTION_MAX_SECONDS and iat <= now + 60):
            return False
        if not isinstance(jti, str) or not 0 < len(jti) <= 256:
            return False
        with self._lock:
            self._trim(now)
            if (client.client_id, jti) in self._jtis:
                return False
            self._jtis[(client.client_id, jti)] = exp
        return True

    def known_grant(self, client: Client, redirect_uri: str, form: dict, issuer: str, peer=None) -> bool:
        """Does this token request make a known connection? It returns to a known AI's own address that the client
        registered (redirect_known), and either: the client is that AI's signing document (published by its company)
        and the request carries an assertion signed with that company's published keys (_assertion_ok); or the client
        is a public one and the request comes from inside that company's published egress ranges (_from_egress). A
        name, an id or a redirect alone never makes one, nor a code copied from one's own browser and swapped from
        one's own computer."""
        maker = redirect_known(client, redirect_uri, self.known)
        if maker is None:
            return False
        key = _signing_entry(client.client_id, self.known)
        if key is not None:
            return self.known[key]["maker"] == maker and self._assertion_ok(client, form, issuer)
        return client.auth_method == "none" and self._from_egress(maker, peer)

    def _from_egress(self, maker, peer) -> bool:
        """A token request from inside that company's own published egress ranges (from_egress)."""
        return from_egress(maker, peer, self.known)

    def _renewal_known(self, grant: dict, peer) -> bool:
        """Does a renewal keep a connection known by where it comes from? Only from inside its company's ranges; one
        from outside makes it unknown, and the store never makes it known again (rotate_grant only clears)."""
        return bool(grant["known"]) and self._from_egress(grant["maker"], peer)

    def _client_auth(self, client: Client, form: dict, issuer: str) -> None:
        """A public client sends no client authentication (an assertion from anyone else is refused, never ignored); a
        known AI's signing document must send its assertion."""
        sent = "client_assertion" in form or "client_assertion_type" in form or "client_secret" in form
        if client.auth_method == "none" and sent:
            raise OAuthError(401, "invalid_client")
        if client.auth_method == "private_key_jwt" and not sent:
            raise OAuthError(401, "invalid_client")

    def token(self, form: dict, issuer: str, peer=None) -> dict:
        """POST /oauth/token (form, every parameter once): the code or a renewal token swapped for an access token and
        a new renewal token. peer: the caller's address, for its own rate limit and for a known AI's egress ranges (only
        as the server read it). OAuthError otherwise (RFC 6749 5.2's
        codes; 429 for a rate limit)."""
        now = self.clock()
        with self._lock:
            if not (self._token_peer.allow(self._caller(peer), now) and self._token.allow("all", now)):
                raise OAuthError(429, "slow_down")
        if not isinstance(form, dict):
            raise OAuthError(400, "invalid_request")
        for name, values in form.items():
            if not isinstance(values, list) or len(values) != 1:
                raise OAuthError(400, "invalid_request", f"{name} given more than once")
        grant_type = self._one(form, "grant_type")
        if grant_type == "authorization_code":
            return self._code_grant(form, issuer, now, peer)
        if grant_type == "refresh_token":
            return self._refresh_grant(form, issuer, now, peer)
        raise OAuthError(400, "unsupported_grant_type")

    def _reply(self, grant_id: str, resource: str, refresh: str, scopes: str, offline: bool, now: float) -> dict:
        return {"access_token": self.access_token(grant_id, resource, now, scopes), "token_type": "Bearer",
                "expires_in": ACCESS_SECONDS, "refresh_token": refresh,
                "scope": " ".join(scopes.split() + ([OFFLINE] if offline else []))}

    def _remember_spent(self, h: str, grant_id: str, now: float) -> None:
        """A used code kept as spent for SPENT_CODE_SECONDS, with the connection it made: if it comes back, that
        connection is revoked (OAuth 2.1)."""
        with self._lock:
            self._spent_codes[h] = (grant_id, now + SPENT_CODE_SECONDS)

    def _take_code(self, h: str):
        """A code taken out as it is used, so it works once (lock held)."""
        return self._codes.pop(h, None)

    def _end(self, grant_id, kind: str) -> None:
        """A connection ended by a token event, and the person's phone told (never under this object's lock: the
        phone's side takes the session's lock)."""
        grant = self.store.grant(grant_id) if grant_id else None
        if grant is not None and self.store.revoke_grant(grant_id) is not None:
            self._event(kind, grant)

    def _event(self, kind: str, grant: dict) -> None:
        if self.on_event is not None:
            self.on_event(kind, grant)

    def _code_grant(self, form: dict, issuer: str, now: float, peer=None) -> dict:
        code, client_id = self._one(form, "code"), self._one(form, "client_id")
        verifier = self._one(form, "code_verifier")
        redirect_uri, resource = self._one(form, "redirect_uri", False), self._one(form, "resource", False)
        h = hashlib.sha256(code.encode()).hexdigest()
        with self._lock:
            self._trim(now)
            reused = self._spent_codes.get(h)
            c = self._take_code(h)
        if reused is not None:
            self._end(reused[0], "reused")
            raise OAuthError(400, "invalid_grant")
        if c is None:
            raise OAuthError(400, "invalid_grant")
        if client_id != c.client.client_id:
            raise OAuthError(401, "invalid_client")
        if c.issuer != issuer or (redirect_uri is not None and redirect_uri != c.redirect_uri) or \
                (resource is not None and not resource_ok(resource, issuer)) or not self._pkce_ok(verifier, c.challenge):
            raise OAuthError(400, "invalid_grant")
        self._client_auth(c.client, form, issuer)
        known = bool(self.known_grant(c.client, c.redirect_uri, form, issuer, peer))
        if c.client.auth_method == "private_key_jwt" and not known:
            raise OAuthError(401, "invalid_client")
        refresh = secrets.token_urlsafe(32)
        scopes = " ".join(c.scopes)
        grant_id = self.store.add_grant(c.account_id, c.client.row(), c.label, c.maker, known, scopes, c.resource,
                                        host_of(issuer), _origin(c.redirect_uri)[1] if not loopback(c.redirect_uri)
                                        else "this computer", hashlib.sha256(refresh.encode()).hexdigest(),
                                        self.now_iso())
        if grant_id is None:
            raise OAuthError(400, "invalid_grant")
        self._remember_spent(h, grant_id, now)
        return self._reply(grant_id, c.resource, refresh, scopes, c.offline, now)

    @staticmethod
    def _reuse_detected(spent_grant) -> bool:
        """Was this renewal token spent before (by any rotation of its connection)?"""
        return spent_grant is not None

    def _refresh_grant(self, form: dict, issuer: str, now: float, peer=None) -> dict:
        token, client_id = self._one(form, "refresh_token"), self._one(form, "client_id")
        resource, scope = self._one(form, "resource", False), self._one(form, "scope", False)
        h = hashlib.sha256(token.encode()).hexdigest()
        grant = self.store.grant_by_refresh(h)
        if grant is None:
            spent = self.store.spent_grant(h)
            if self._reuse_detected(spent):
                self._end(spent, "reused")
            raise OAuthError(400, "invalid_grant")
        if client_id != grant["client_id"]:
            raise OAuthError(401, "invalid_client")
        if grant["host"] != host_of(issuer) or not self._grant_live(grant) or \
                (resource is not None and not resource_ok(resource, issuer)):
            raise OAuthError(400, "invalid_grant")
        granted = grant["scopes"].split()
        offline = False
        if scope is not None:
            words = scope.split(" ")
            if any(w not in granted + [OFFLINE] for w in words):
                raise OAuthError(400, "invalid_scope")
            offline = OFFLINE in words
            narrowed = [s for s in granted if s in words]
            granted = narrowed or granted
        with self._lock:
            if not self._refresh.allow(grant["id"], now):
                raise OAuthError(429, "slow_down")
        known = bool(grant["known"])
        if known and _signing_entry(client_id, self.known) is not None:  # known by its company's signature
            try:
                client = self.client(client_id)
            except PageError:
                client = None
            if client is None or not self._assertion_ok(client, form, issuer):
                self._end(grant["id"], "unsigned")
                raise OAuthError(401, "invalid_client")
        else:
            if "client_assertion" in form or "client_secret" in form:
                raise OAuthError(401, "invalid_client")
            known = self._renewal_known(grant, peer)  # known by where: only from inside its company's ranges
        new = secrets.token_urlsafe(32)
        if not self.store.rotate_grant(grant["id"], h, hashlib.sha256(new.encode()).hexdigest(), self.now_iso(),
                                       known):
            self._end(grant["id"], "reused")  # spent meanwhile by another renewal with the same token: a reuse
            raise OAuthError(400, "invalid_grant")
        return self._reply(grant["id"], grant["resource"], new, " ".join(granted), offline, now)

    def revoke(self, form: dict) -> None:
        """POST /oauth/revoke (RFC 7009): a renewal token (current or spent) ends its connection; an access token is
        refused from then on until it would have run out (in memory: a restart forgets it, while disconnecting the
        connection always ends it). Always answered 200."""
        token = None
        try:
            token = self._one(form, "token") if isinstance(form, dict) else None
        except OAuthError:
            return
        if not isinstance(token, str) or len(token) > 4096:
            return
        parts = self._access_parts(token)
        if parts is not None:
            with self._lock:
                self._denied[parts[3]] = parts[2]
            return
        h = hashlib.sha256(token.encode()).hexdigest()
        grant = self.store.grant_by_refresh(h)
        grant_id = grant["id"] if grant else self.store.spent_grant(h)
        self._end(grant_id, "revoked")

    def secrets_now(self) -> set:
        """The hashes of every code still live or spent, for checks that nothing Belong issued is in a reply."""
        with self._lock:
            return set(self._codes) | set(self._spent_codes)
