"""Marketboard (SPEC §3): where accepted listings are kept for matching.

Nothing on it acts. Only the Warden's entry check calls put(); the Matchmaker reads.
"""
from __future__ import annotations

from collections import Counter

from ..schema import Listing, Person, canonical


class Counts(Counter):
    """Counts nobody can change: the board shares one copy with every reader until the board changes."""

    def __init__(self, counts=()):
        dict.update(self, counts)

    def _read_only(self, *args, **kwargs):
        raise TypeError("the board's counts are read-only")

    __setitem__ = __delitem__ = update = subtract = clear = pop = popitem = setdefault = _read_only
    __iadd__ = __isub__ = __ior__ = __iand__ = _read_only


class Marketboard:
    def __init__(self):
        # Each person's account facts, one per person (whoever owns several listings has the same on each), as of the
        # last listing of theirs put on the board: what matching and the audit read through person().
        self._persons: dict[str, Person] = {}
        self._owners: dict[str, str] = {}  # listing id -> the id of the person who owns it
        # Every version each person has had, by change number: (change, Person), so the audit reads a person as they
        # were when an output was made (person_as_of), never facts they only had later (verified since, say).
        self._person_events: dict[str, list] = {}
        self._listings: dict[str, Listing] = {}
        # Deleted listings: off the board and never matched, kept aside only so the independent
        # audit can still check what was already sent (see TRUST.md, honest limits).
        self._withdrawn: dict[str, Listing] = {}
        # Every version each listing has had, so the audit can check an output against the listing
        # as it was when the output was sent (a question quotes the version live at the time).
        self._versions: dict[str, list] = {}
        # What happened to each listing, by change number: (change, the new version, or None when it was
        # withdrawn). The audit rebuilds the board as it was at any change (as_of).
        self._events: dict[str, list] = {}
        self._of_owner: dict[str, dict] = {}  # each listing's own owner (Listing.owner) -> its live listings' ids
        self.changes = 0  # goes up whenever a listing is added, updated or withdrawn
        self._counts = None  # (the change they were counted at, value_counts())
        # Which board this is: a snapshot carries its board's (snapshot), so a cache kept per (origin, changes) reads a
        # snapshot and its board at one change as the one board they are (a snapshot never changes: read-only).
        self.origin = object()
        self.read_only = False
        # Every change in order, as (change, kind, id, what): ("put", listing id, (person, listing)), ("person", person
        # id, person) or ("withdraw", listing id, None). Plain references to what the board already holds, so a session
        # that keeps its board across restarts (demo.py) can write out each change once (changes_since); never read by
        # matching.
        self._log: list = []

    def snapshot(self) -> "Marketboard":
        """A read-only copy of the board as it is now, for reading while the board itself goes on changing (a Matchmaker
        run off the session's lock, the audit's inputs): every listing, person and event as of this change. Listings
        and people are frozen, so the copy shares them; each list of versions and events is copied. put, withdraw and
        set_person on it raise."""
        snap = Marketboard.__new__(Marketboard)
        snap._persons, snap._owners = dict(self._persons), dict(self._owners)
        snap._person_events = {k: list(v) for k, v in self._person_events.items()}
        snap._listings, snap._withdrawn = dict(self._listings), dict(self._withdrawn)
        snap._versions = {k: list(v) for k, v in self._versions.items()}
        snap._of_owner = {k: dict(v) for k, v in self._of_owner.items()}
        snap._events = {k: list(v) for k, v in self._events.items()}
        snap.changes, snap._counts, snap.origin, snap.read_only = self.changes, self._counts, self.origin, True
        snap._log = list(self._log)
        return snap

    def _writable(self) -> None:
        if self.read_only:
            raise TypeError("a snapshot of the board is read-only")

    def changed_since(self, listing_id: str, change: int) -> bool:
        """Did the listing under this id, or its owner's account facts, change after change number `change` (updated,
        paused, withdrawn, or the person's facts set since)? True for an id the board never held."""
        happened = self._events.get(listing_id)
        if not happened:
            return True
        if happened[-1][0] > change:
            return True
        facts = self._person_events.get(self._owners.get(listing_id), ())
        return bool(facts) and facts[-1][0] > change

    def owner_id(self, listing_id: str) -> str:
        """The id of the person who owns the listing under this id (live or withdrawn), for the audit."""
        return self._owners[listing_id]

    def person_events(self) -> list:
        """Every change to a person's account facts in order, as (change, person id, their facts from then on), for the
        audit."""
        return sorted(((at, k, p) for k, happened in self._person_events.items() for at, p in happened),
                      key=lambda e: (e[0], e[1]))

    def put(self, person: Person, listing: Listing) -> None:
        """Store a listing under its own id (a person may own several)."""
        self._writable()
        self.changes += 1
        self._owners[listing.person_id] = person.id
        if self._persons.get(person.id) != person:
            self._persons[person.id] = person
            self._person_events.setdefault(person.id, []).append((self.changes, person))
        before = self._listings.get(listing.person_id)
        if before is not None and before.owner != listing.owner:
            self._of_owner.get(before.owner, {}).pop(listing.person_id, None)
        self._of_owner.setdefault(listing.owner, {})[listing.person_id] = None
        self._listings[listing.person_id] = listing
        self._versions.setdefault(listing.person_id, []).append(listing)
        self._events.setdefault(listing.person_id, []).append((self.changes, listing))
        self._log.append((self.changes, "put", listing.person_id, (person, listing)))

    def set_person(self, person: Person) -> bool:
        """A person's account facts changed with no listing of theirs changing (only the Warden calls this, in its fixed
        batches of badge changes, Warden.held_changed, and of yearly age moves, Warden.ages_changed). Kept like put()
        keeps them, a new change number, so the audit reads each person as they were at every change (person_as_of).
        Whether they are on the board at all."""
        self._writable()
        if person.id not in self._persons:
            return False
        self.changes += 1
        if self._persons[person.id] != person:
            self._persons[person.id] = person
            self._person_events.setdefault(person.id, []).append((self.changes, person))
        self._log.append((self.changes, "person", person.id, person))
        return True

    def has_person(self, person_id: str) -> bool:
        return person_id in self._persons

    def person_of(self, person_id: str) -> Person:
        """A person's account facts as they are on the board now, by their own id."""
        return self._persons[person_id]

    def listing(self, listing_id: str) -> Listing:
        return self._listings[listing_id] if listing_id in self._listings else self._withdrawn[listing_id]

    def history(self) -> list[Listing]:
        """Every version of every listing ever accepted, deleted ones included (for the audit)."""
        return [v for k in sorted(self._versions) for v in self._versions[k]]

    def as_of(self, change: int) -> list[Listing]:
        """The listings that were live on the board right after change number `change` (for the audit)."""
        out = []
        for k in sorted(self._events):
            then = [listing for at, listing in self._events[k] if at <= change]
            if then and then[-1] is not None:
                out.append(then[-1])
        return out

    def events(self) -> list:
        """Every change to the board in order, as (change, listing id, the new version or None when it was
        withdrawn), for the audit."""
        return sorted((at, k, listing) for k, happened in self._events.items() for at, listing in happened)

    def ever_held(self, listing_id: str) -> bool:
        """Was a listing ever accepted under this id (live now or withdrawn)?"""
        return listing_id in self._events

    def first_change(self, listing_id: str):
        """The change a listing under this id was first put on the board at, or None if it never was."""
        happened = self._events.get(listing_id)
        return happened[0][0] if happened else None

    def withdrawn(self, listing_id: str) -> bool:
        """Was the listing under this id ever withdrawn?"""
        return listing_id in self._withdrawn

    def withdraw(self, listing_id: str) -> None:
        """Take a listing off the board (only the Warden calls this, when its owner deletes it)."""
        self._writable()
        self.changes += 1
        self._withdrawn[listing_id] = self._listings.pop(listing_id)
        self._of_owner.get(self._withdrawn[listing_id].owner, {}).pop(listing_id, None)
        self._events.setdefault(listing_id, []).append((self.changes, None))
        self._log.append((self.changes, "withdraw", listing_id, None))

    def changes_since(self, change: int) -> list:
        """Every change after change number `change`, in order, as the board logged it (see _log)."""
        lo, hi = 0, len(self._log)
        while lo < hi:  # the log is in change order: the first entry after `change`
            mid = (lo + hi) // 2
            if self._log[mid][0] <= change:
                lo = mid + 1
            else:
                hi = mid
        return self._log[lo:]

    def load_events(self, rows, changes=None) -> None:
        """A board kept across a restart, put back exactly as it was: each row (change, kind, id, what) as changes_since
        gave it, applied with its own change number, so every version, event and change number is what it was (the
        audit reads outputs against them). Change numbers must go up (gaps allowed: changes of people the session
        doesn't keep), and only onto an empty board. changes: the last change number the board had given (None: the
        last row's), so a change number is never given twice, whoever's change it was. Only the Warden calls this
        (Warden.restore_board, which checks every record first); raises ValueError, and the board must then be thrown
        away, on anything out of place."""
        self._writable()
        if self.changes or self._events or self._persons:
            raise ValueError("a kept board goes back only onto an empty one")
        for change, kind, subject, what in rows:
            if type(change) is not int or change <= self.changes:
                raise ValueError("a kept board's changes must go up")
            self.changes = change - 1
            if kind == "put":
                person, listing = what
                if not (isinstance(person, Person) and isinstance(listing, Listing) and listing.person_id == subject
                        and listing.owner == person.id):
                    raise ValueError("a kept listing out of place")
                if subject in self._withdrawn or (subject in self._owners and self._owners[subject] != person.id):
                    raise ValueError("a kept listing under someone else's id, or one deleted")
                self.put(person, listing)
            elif kind == "person":
                if not (isinstance(what, Person) and what.id == subject and self.set_person(what)):
                    raise ValueError("a kept person out of place")
            elif kind == "withdraw":
                if subject not in self._listings or what is not None:
                    raise ValueError("a kept withdrawal of no live listing")
                self.withdraw(subject)
            else:
                raise ValueError("not a kind of change")
            if self.changes != change:
                raise ValueError("a kept change out of place")
        if changes is not None:
            if type(changes) is not int or changes < self.changes:
                raise ValueError("a kept board's last change before its changes")
            self.changes = changes

    def person(self, listing_id: str) -> Person:
        """The person who owns the listing, with their account facts as they are now (the same for every listing of
        theirs)."""
        return self._persons[self._owners[listing_id]]

    def person_as_of(self, listing_id: str, change: int) -> Person:
        """The person who owns the listing as they were right after change number `change` (for the audit). KeyError
        if they weren't on the board yet then: nobody is read as they were before they joined."""
        then = [p for at, p in self._person_events[self._owners[listing_id]] if at <= change]
        if not then:
            raise KeyError(listing_id)
        return then[-1]

    def listings(self, include_withdrawn: bool = False) -> list[Listing]:
        everything = {**self._withdrawn, **self._listings} if include_withdrawn else self._listings
        return [everything[k] for k in sorted(everything)]

    def listings_of(self, owner: str) -> list[Listing]:
        """The live listings whose own owner (Listing.owner) is this, in id order: the same as
        [l for l in listings() if l.owner == owner], without reading the whole board (the entry check asks it for every
        listing it admits)."""
        return [self._listings[k] for k in sorted(self._of_owner.get(owner, ()))]

    def __contains__(self, listing_id: str) -> bool:
        return listing_id in self._listings

    def value_counts(self) -> Counts:
        """How many different people have each (key, canonical value), shown or hidden, on active
        listings. Used for the crowd rule: a hidden value counts only if enough other people share it.
        People, not listings, so one person with several listings is counted once.

        Counted once per board change and shared, read-only, until the next one: listings are frozen and
        every change goes through put() or withdraw(), which move `changes` on."""
        if self._counts is not None and self._counts[0] == self.changes:
            return self._counts[1]
        owners: dict = {}
        for listing in self._listings.values():
            if not listing.active:
                continue
            for f in listing.fields:
                for s in f.strings():
                    owners.setdefault((f.key, canonical(s)), set()).add(listing.owner)
        counts = Counts({kv: len(people) for kv, people in owners.items()})
        self._counts = (self.changes, counts)
        return counts
