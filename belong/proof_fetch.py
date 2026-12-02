"""The fetch of a public profile page sent as proof for a public badge (SPEC §2, "Badges", "Public badges"; TRUST.md
#158). OPEN SOURCE.

A badge proven by a code on a public profile (badges.PROFILE_CODE) takes the https link to the applicant's own profile on
one of the sites its setup named (badges.stored_sites). Belong's server opens that page under fixed rules, each checked
by code:

  - the address: https, port 443, a name (never an IP address), no user part, no fragment, at most badges.LINK_MAX
    characters (url_parts), whose host is one of the badge's sites exactly or its www. host (badges.host_allowed), so
    a person can never point Belong at a site of their own choosing nor a page of their own under a shared domain,
    and that carries no profile code however it is encoded (badges.link_carries_code), so a page repeating its own
    address never shows a code nobody put on a profile;
  - the name is resolved first and every address it gives must be a public one (address_ok: never private,
    loopback, link-local, carrier-grade NAT, reserved or documentation ranges, nor an IPv4 address inside an IPv6 one);
    the connection goes to the address just checked, with the certificate checked for the name, so the name can't
    change its answer between the check and the connection;
  - at most REDIRECTS_MOST redirects, each to an address that meets every rule above again (an allowed site, a public
    address); no proxy, no cookie, no other header of the person's;
  - only a 200 answer of type text/html or text/plain, at most BODY_MAX bytes, TIMEOUT seconds in all;
  - the page kept as its visible text only (page_text: scripts, styles and markup taken out), in memory, for the check
    alone, and dropped at the decision with the rest of the proof.

Whether the applicant's own one-time code is in that text is the badge book's match (badges.code_on_page), never this
module's and never the AI's. demo.py is handed a Fetcher, and tests a stub (resolve and connect replaced), so no test
ever reaches the network. Its rules on addresses are its own copies of cimd.py's (the AI sign-in code stands alone).
Standard library only (and badges.py).
"""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from .badges import LINK_MAX, host_allowed, link_carries_code

BODY_MAX = 1024 * 1024
TIMEOUT = 10.0
REDIRECTS_MOST = 3
TYPES = ("text/html", "text/plain")
_REDIRECTS = (301, 302, 303, 307, 308)


_NAME = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")


class FetchError(Exception):
    """The page couldn't be opened under these rules (the application is sent back: badges.PAGE_UNREACHABLE)."""


def address_ok(ip) -> bool:
    """Is this address public, an IPv4 address inside an IPv6 one included (mapped, 6to4, Teredo, NAT64 never)?"""
    try:
        ip = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast:
        return False
    if ip.version == 6:
        if any(ip in ipaddress.ip_network(n) for n in ("2002::/16", "2001::/32", "64:ff9b::/96", "64:ff9b:1::/48")):
            return False  # 6to4, Teredo and NAT64 carry an IPv4 address the network would reach
        if ip.ipv4_mapped is not None and not address_ok(ip.ipv4_mapped):
            return False
    return True


def url_parts(url) -> tuple | None:
    """(host, path with its query) of an address this module may open, or None: https, port 443, a name (never an IP
    address), no user part, no fragment, plain ASCII with no spaces, at most LINK_MAX characters."""
    if not isinstance(url, str) or len(url) > LINK_MAX or not url.isascii() or any(c in url for c in " \t\r\n\\"):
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


class _Text(HTMLParser):
    """A page's visible text: everything but scripts, styles, templates and markup, with attribute values that
    people see as text on a profile (alt and title) kept too."""

    _SKIP = frozenset({"script", "style", "template", "noscript", "svg", "head"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif not self._skip:
            self.parts.extend(v for k, v in attrs if k in ("alt", "title") and isinstance(v, str))

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def page_text(body: bytes, ctype: str) -> str:
    """A page's body as plain text, whitespace folded: the visible text of an HTML page, or the text itself."""
    charset = re.search(r"charset=([\w.-]+)", ctype or "", re.I)
    try:
        text = body.decode(charset.group(1) if charset else "utf-8", errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    if (ctype or "").split(";")[0].strip().lower() == "text/html":
        parser = _Text()
        try:
            parser.feed(text)
            parser.close()
        except Exception:
            raise FetchError("not a page that can be read")
        text = " ".join(parser.parts)
    return " ".join(text.split())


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
    """(status, content type, Location, body up to BODY_MAX + 1 bytes)."""
    conn = _Pinned(ip, host, timeout)
    try:
        conn.request("GET", path, headers={"Accept": "text/html, text/plain", "User-Agent": "Belong"})
        resp = conn.getresponse()
        body = resp.read(BODY_MAX + 1)
        return resp.status, resp.getheader("Content-Type", ""), resp.getheader("Location", ""), body
    finally:
        conn.close()


class Fetcher:
    """fetch(link, sites) -> the page's text, or FetchError. resolve and connect are replaced in tests (they never touch
    the network); clock is for the overall time limit."""

    def __init__(self, resolve=_resolve, connect=_connect, clock=None):
        import time
        self._resolve, self._connect, self._clock = resolve, connect, clock or time.monotonic

    def _allowed(self, url, sites) -> tuple:
        """(host, path) of an address that meets the rules for this badge's sites, or FetchError."""
        if not isinstance(url, str) or len(url) > LINK_MAX:
            raise FetchError("not an address Belong opens")
        parts = url_parts(url)
        if parts is None:
            raise FetchError("not an address Belong opens")
        if not host_allowed(parts[0], sites):
            raise FetchError("not on one of the badge's sites")
        if link_carries_code(url):
            raise FetchError("an address that carries a code")
        return parts

    def __call__(self, link, sites) -> str:
        started = self._clock()
        url = link
        for _ in range(REDIRECTS_MOST + 1):
            host, path = self._allowed(url, sites)
            try:
                ips = self._resolve(host)
            except (OSError, UnicodeError):
                raise FetchError("the name doesn't resolve")
            if not ips or not all(address_ok(ip) for ip in ips):
                raise FetchError("the name points somewhere Belong never opens")
            left = TIMEOUT - (self._clock() - started)
            if left <= 0:
                raise FetchError("too slow")
            try:
                status, ctype, location, body = self._connect(ips[0], host, path, left)
            except (OSError, http.client.HTTPException, ssl.SSLError, ValueError):
                raise FetchError("the page couldn't be opened")
            if self._clock() - started > TIMEOUT:
                raise FetchError("too slow")
            if status in _REDIRECTS:
                if not isinstance(location, str) or not location:
                    raise FetchError("a redirect to nowhere")
                url = urljoin(url, location)
                continue
            if status != 200:
                raise FetchError("not a 200 answer")
            if (ctype or "").split(";")[0].strip().lower() not in TYPES:
                raise FetchError("not a page of text")
            if len(body) > BODY_MAX:
                raise FetchError("too large")
            return page_text(body, ctype)
        raise FetchError("too many redirects")


def fetcher_from_env():
    """The fetcher the server uses: always on with the proof check (a stub in every test)."""
    return Fetcher()
