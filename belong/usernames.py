"""Usernames (SPEC §2, "Usernames"). OPEN SOURCE, published with the accounts.

Every kept account has one: letters A-Z and a-z, digits and _, 3 to 20 characters. Capitals are kept as typed
(Robin_22 shows as Robin_22); uniqueness ignores case (key). Only the person ever sees theirs: it is kept in the
account store (accounts.py) and read only for that account's own phone (server.Browser.phone_view), never into a
session's state, a listing, the board, an introduction, a receipt, the presenter's log or anything sent to
an agent or the Matchmaker's AI.

Here, as plain functions: the shape, the names that would pass for Belong or its staff (reserved, read through the
same folding as banned.py: capitals, look-alike letters of other scripts, digits for letters, letters spaced out with _
and doubled), internal id shapes (so no username can be mistaken for an id in a log, a receipt or an audit), the words
that aren't allowed (banned.problems), and the in-memory rate limit of the availability check (Checks: the connection's
address held only in memory, never stored or logged). Every refusal other than the shape reads the same: "That username
isn't available."

Standard library and belong.banned only.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

from .banned import _CAMEL, _LEET, base, merged, singled
from .banned import problems as banned_problems

USERNAME = re.compile(r"[A-Za-z0-9_]{3,20}")
CHANGE_DAYS = 30  # at most one change by the person in this many days (the first pick isn't a change)
HOLD_DAYS = 30  # a name changed away from, or of a deleted account, is held back this long
NOT_AVAILABLE = "That username isn't available."
SHAPE = "A username is 3 to 20 letters, digits or _."
TAKEN_JUST_NOW = "That username was just taken. Choose another."

# Shapes of Belong's own ids (beside the patterns their own modules use; tests/test_usernames.py checks each module's
# generator against these): a kept listing id, a badge token, a seat's slot, a person id, a kept account's board id, a
# synthetic person, an introduction, an account id or keyed-hash prefix (hex). And a run of 7 or more digits anywhere,
# which reads as a phone or badge number.
INTERNAL_ID_SHAPES = (
    re.compile(r"L[0-9a-f]{16}"),
    re.compile(r"b[0-9a-f]{16}"),
    re.compile(r"s[0-9a-f]{14}"),
    re.compile(r"demo(?:[AB]|E[0-9]+|s[0-9a-f]{14})"),
    re.compile(r"P[0-9a-f]{16}"),
    re.compile(r"p[0-9]{3,}"),
    re.compile(r"i[0-9]{4,}"),
    re.compile(r"[0-9a-f]{16,20}"),
)
_LONG_DIGITS = re.compile(r"[0-9]{7,}")

# Names that would pass for Belong or its staff. Brand words: refused as a token and anywhere inside the name. Core
# role words: refused as a whole token. Context role words: refused as the whole name, or next to a brand or role word.
# Plain words: refused only as the whole name (digits and _ taken off its ends).
RESERVED_BRAND = ("belong", "warden", "matchmaker", "superfoundry")
RESERVED_ROLE = ("admin", "administrator", "moderator", "support", "security", "official", "system", "sysadmin",
                 "root", "staff", "kyc", "noreply", "postmaster", "webmaster")
RESERVED_CONTEXT = ("mod", "operator", "owner", "team", "verified", "verify", "trust", "safety", "abuse", "billing",
                    "legal", "privacy")
RESERVED_PLAIN = ("help", "api", "info", "contact", "service", "null", "undefined", "anonymous", "test")


def key(name: str) -> str:
    """The unique key: usernames are ASCII by rule, so this is the case fold."""
    return name.casefold()


def shape_ok(name) -> bool:
    return isinstance(name, str) and bool(USERNAME.fullmatch(name))


def _read(token: str) -> str:
    """A token as reserved words are compared: folded, stand-ins as letters, i and l as one letter."""
    return merged(base(token).translate(_LEET))


def _runs(text: str) -> list:
    out = []
    for c in text:
        if out and out[-1][0] == c:
            out[-1][1] += 1
        else:
            out.append([c, 1])
    return out


def _stretch_of(token: str, word: str) -> bool:
    """Whether token is word with some of its letters doubled or more (adminn, aadmin), or word itself."""
    a, b = _runs(token), _runs(word)
    return len(a) == len(b) and all(x[0] == y[0] and x[1] >= y[1] for x, y in zip(a, b))


def _tokens(name: str) -> list:
    """The name's tokens in order, read for comparing: split on _ and capitals; runs of single letters joined."""
    raw = []
    for part in name.split("_"):
        if not part:
            continue
        subs = [s for s in _CAMEL.findall(part) if s]
        # digits stand for letters inside a word (Adm1n), so a camel split never cuts at digits between letters; digits
        # at a token's ends stay apart (admin1)
        merged_parts = []
        i = 0
        while i < len(subs):
            s = subs[i]
            while i + 2 < len(subs) and subs[i + 1].isdigit() and not s.isdigit() and not subs[i + 2].isdigit():
                s, i = s + subs[i + 1] + subs[i + 2], i + 2
            merged_parts.append(s)
            i += 1
        raw += merged_parts
    out, run = [], []
    for t in raw + [""]:
        if len(t) == 1:
            run.append(t)
            continue
        if len(run) >= 2:
            out.append("".join(run))
        elif run:
            out.append(run[0])
        run = []
        if t:
            out.append(t)
    return [_read(t) for t in out]


def _stripped(name: str) -> str:
    return _read(re.sub(r"^[0-9_]+|[0-9_]+$", "", name))


def _brand_inside(toks: list, brand: list) -> bool:
    """A brand word anywhere inside one token (x_be1ong_x, BelongHQ, Matchmakers), or spelled by two or more tokens
    side by side that lie wholly inside it (Bel_ong, Be_long_HQ). Never across the boundary of two words that carry
    more than it (Isabel_Ong, Howard_Enfield): the same rule as the word check, which never matches across two words."""
    words = [singled(b) for b in brand]
    for i in range(len(toks)):
        if any(w in singled(toks[i]) for w in words):
            return True
        for j in range(i + 2, len(toks) + 1):
            joined = singled("".join(toks[i:j]))
            if joined in words:
                return True
            if not any(w.startswith(joined) for w in words):
                break
    return False


def reserved(name: str) -> bool:
    """Whether this name would pass for Belong or its staff."""
    toks = [t.strip("0123456789") or t for t in _tokens(name)]
    brand = [_read(w) for w in RESERVED_BRAND]
    role = [_read(w) for w in RESERVED_ROLE]
    if _brand_inside(toks, brand):
        return True
    if any(_stretch_of(t, w) for t in toks for w in brand + role):
        return True
    whole = _stripped(name)
    if whole in {_read(w) for w in RESERVED_CONTEXT + RESERVED_PLAIN}:
        return True
    context = {_read(w) for w in RESERVED_CONTEXT}
    official = set(brand) | set(role) | context
    for i, t in enumerate(toks):
        if t in context:
            near = toks[max(0, i - 1):i] + toks[i + 1:i + 2]
            if any(n in official and n != t or any(_stretch_of(n, w) for w in brand + role) for n in near):
                return True
    return False


def id_shaped(name: str) -> bool:
    return any(p.fullmatch(name) for p in INTERNAL_ID_SHAPES) or bool(_LONG_DIGITS.search(name))


def problems(name) -> list:
    """[] or one sentence: the shape rule, or NOT_AVAILABLE for an id shape, a reserved name or a word that isn't
    allowed (the same sentence for each, never which)."""
    if not shape_ok(name):
        return [SHAPE]
    if id_shaped(name) or reserved(name) or banned_problems(name, "username"):
        return [NOT_AVAILABLE]
    return []


# -- the availability check's rate limit (in memory, never stored) -------------------------------------------------

def address_bucket(peer) -> str:
    """The connection's address as a rate limit holds it: an IPv6 address by its /64 (one household or one machine
    gets many), anything else as it is."""
    import ipaddress
    text = str(peer or "")
    try:
        ip = ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return text
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


class Checks:
    """How often usernames may be checked (the availability check, and the username sign-in, which shares it): per
    connection address (IPv6 by /64) PER_ADDRESS a minute and PER_ADDRESS_DAY a day; per browser PER_BROWSER a minute
    and PER_BROWSER_DAY a day (a second line: a fresh cookie is a fresh bucket); across the server ALL a minute (a
    breaker against a flood). Addresses are held here only, in memory, and never stored or logged."""

    PER_ADDRESS, PER_ADDRESS_DAY = 30, 300
    PER_BROWSER, PER_BROWSER_DAY = 20, 200
    ALL = 6000
    REFUSED = "Too many checks. Wait a minute."

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._all = deque()
        self._by: dict = {}  # ("a" | "b", bucket) -> deque of times within the day

    def _trim(self, now: float) -> None:
        while self._all and now - self._all[0] >= 60:
            self._all.popleft()
        for k in list(self._by):
            times = self._by[k]
            while times and now - times[0] >= 86400:
                times.popleft()
            if not times:
                del self._by[k]

    def allow(self, peer, browser) -> bool:
        """Whether one more check may run now for this address and browser; counted if so."""
        with self._lock:
            now = self._clock()
            self._trim(now)
            keys = [("a", address_bucket(peer), self.PER_ADDRESS, self.PER_ADDRESS_DAY)]
            if browser:
                keys.append(("b", str(browser), self.PER_BROWSER, self.PER_BROWSER_DAY))
            if len(self._all) >= self.ALL:
                return False
            for kind, bucket, minute, day in keys:
                times = self._by.get((kind, bucket), ())
                if len(times) >= day or sum(1 for t in times if now - t < 60) >= minute:
                    return False
            self._all.append(now)
            for kind, bucket, _, _ in keys:
                self._by.setdefault((kind, bucket), deque()).append(now)
            return True

    def held_addresses(self) -> int:
        with self._lock:
            self._trim(self._clock())
            return sum(1 for k in self._by if k[0] == "a")
