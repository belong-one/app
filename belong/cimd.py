"""The one fetch Belong's server makes to an address someone else names (SPEC §2, "Your own AI"; TRUST.md #115): an
AI's own client metadata document (its client id is that document's https address), and a known AI's published signing
keys. OPEN SOURCE.

Rules, each fixed:
  - the address: https, port 443, a name (never an IP address), no user part, no fragment, at most 512 characters;
  - the name is resolved first and every address it gives must be a public one (ipaddress's is_global, which leaves
    out private, loopback, link-local, carrier-grade NAT, reserved and documentation ranges), with an IPv4 address
    inside an IPv6 one (mapped, 6to4, Teredo) checked too; then the connection goes to the address just checked, with
    the certificate checked for the name, so the name can't change its answer between the check and the connection;
  - no proxy, no redirect followed, only a 200 answer of type application/json, at most 8 KB, 2 seconds in all;
  - kept in memory only (never on disk) for the time its answer allows, at least 5 minutes and at most a day;
  - at most 30 fetches a minute across the server and 10 a minute for one person's browser (the authorize page is
    loaded by the person, so that address is theirs, not an AI company's).

Only server.py uses this module; oauth.py is handed its fetch as a function, so no test ever reaches the network.
Standard library only.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from collections import deque
from urllib.parse import urlsplit

URL_MAX = 512
BODY_MAX = 8 * 1024
TIMEOUT = 2.0
CACHE_MIN, CACHE_MAX = 300, 86400
PER_MINUTE = 30
PER_PEER_PER_MINUTE = 10
_NAME = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
_MAX_AGE = re.compile(r"(?:^|,)\s*max-age\s*=\s*([0-9]{1,9})\s*(?:,|$)", re.I)


class FetchError(Exception):
    """The document couldn't be fetched under these rules (the page says only that the AI couldn't be checked)."""


def address_ok(ip) -> bool:
    """Is this address public, an IPv4 address inside an IPv6 one included (mapped, 6to4, Teredo)?"""
    try:
        ip = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast:
        return False
    if ip.version == 6:
        inner = [ip.ipv4_mapped, ip.sixtofour, *(ip.teredo or ())]
        if ip in ipaddress.ip_network("2002::/16") or ip in ipaddress.ip_network("2001::/32") or \
                ip in ipaddress.ip_network("64:ff9b::/96") or ip in ipaddress.ip_network("64:ff9b:1::/48"):
            # 6to4, Teredo and NAT64 carry an IPv4 address that the network would reach: never fetched through them
            return False
        if any(x is not None and not address_ok(x) for x in inner):
            return False
    return True


def url_parts(url) -> tuple | None:
    """(host, path with its query) of an address this module may fetch, or None."""
    if not isinstance(url, str) or len(url) > URL_MAX or not url.isascii() or any(c in url for c in " \t\r\n\\"):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or "@" in parts.netloc \
            or parts.fragment or "#" in url or port not in (None, 443) or not _NAME.fullmatch(host) \
            or parts.netloc.lower() not in (host, host + ":443"):
        return None
    path = parts.path or "/"
    return host, path + (f"?{parts.query}" if parts.query else "")


def _resolve(host: str) -> list:
    return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


class _Pinned(http.client.HTTPSConnection):
    """An https connection to an address already checked, its certificate checked for the name."""

    def __init__(self, ip: str, host: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _connect(ip: str, host: str, path: str, timeout: float) -> tuple:
    """(status, content type, cache control, body up to BODY_MAX + 1 bytes)."""
    conn = _Pinned(ip, host, timeout)
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "User-Agent": "Belong"})
        resp = conn.getresponse()
        body = resp.read(BODY_MAX + 1)
        return resp.status, resp.getheader("Content-Type", ""), resp.getheader("Cache-Control", ""), body
    finally:
        conn.close()


class Fetcher:
    """fetch(url, peer=None) -> the JSON object at that address, or FetchError. resolve and connect are replaced in
    tests (they never touch the network); clock is time.monotonic."""

    def __init__(self, resolve=_resolve, connect=_connect, clock=time.monotonic):
        self._resolve, self._connect, self._clock = resolve, connect, clock
        self._lock = threading.Lock()
        self._cache: dict = {}  # url -> (until, document)
        self._all = deque()
        self._by_peer: dict = {}

    def _allowed(self, peer, now: float) -> bool:
        while self._all and now - self._all[0] >= 60:
            self._all.popleft()
        for p in list(self._by_peer):
            times = self._by_peer[p]
            while times and now - times[0] >= 60:
                times.popleft()
            if not times:
                del self._by_peer[p]
        if len(self._all) >= PER_MINUTE or (peer is not None and len(self._by_peer.get(peer, ())) >=
                                            PER_PEER_PER_MINUTE):
            return False
        self._all.append(now)
        if peer is not None:
            self._by_peer.setdefault(peer, deque()).append(now)
        return True

    def __call__(self, url, peer=None) -> dict:
        parts = url_parts(url)
        if parts is None:
            raise FetchError("not an address Belong fetches")
        host, path = parts
        with self._lock:
            now = self._clock()
            kept = self._cache.get(url)
            if kept is not None and kept[0] > now:
                return json.loads(kept[1])
            if not self._allowed(peer, now):
                raise FetchError("too many fetches")
            if len(self._cache) > 2000:
                self._cache = {u: v for u, v in self._cache.items() if v[0] > now}
        started = self._clock()
        try:
            ips = self._resolve(host)
        except (OSError, UnicodeError):
            raise FetchError("the name doesn't resolve")
        if not ips or not all(address_ok(ip) for ip in ips):
            raise FetchError("the name points somewhere Belong never fetches from")
        left = TIMEOUT - (self._clock() - started)
        if left <= 0:
            raise FetchError("too slow")
        try:
            status, ctype, cache, body = self._connect(ips[0], host, path, left)
        except (OSError, http.client.HTTPException, ssl.SSLError, ValueError):
            raise FetchError("the document couldn't be fetched")
        if self._clock() - started > TIMEOUT:
            raise FetchError("too slow")
        if status != 200:
            raise FetchError("not a 200 answer")  # a redirect is never followed
        if (ctype or "").split(";")[0].strip().lower() != "application/json":
            raise FetchError("not JSON")
        if len(body) > BODY_MAX:
            raise FetchError("too large")
        try:
            doc = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise FetchError("not JSON")
        if not isinstance(doc, dict):
            raise FetchError("not a JSON object")
        age = _MAX_AGE.search(cache or "")
        keep = min(CACHE_MAX, max(CACHE_MIN, int(age.group(1)) if age else CACHE_MIN))
        with self._lock:
            self._cache[url] = (self._clock() + keep, json.dumps(doc))
        return doc
