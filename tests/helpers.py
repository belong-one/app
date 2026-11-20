"""Small builders shared by the tests."""
from __future__ import annotations

import os
import unittest

from belong.matching.marketboard import Marketboard
from belong.schema import FIELD_REGISTRY, HIDDEN, ID_CHECK, SHOWN, Field, Listing, Person, detail_key
from belong.warden import Clock, Warden


def person(pid="p1", verified=True, age_band="25-29", gender="", door=ID_CHECK):
    return Person(id=pid, verified=verified, age_band=age_band, created_at="2026-10-01T00:00:00Z", gender=gender,
                  door=door)


# The gender each test person's ID check gives (DemoSession.verify takes it, as sign-up does), as their story has it.
GENDER_OF = {**dict.fromkeys(("Ines", "Inês", "Mia", "Noor", "Ada", "Mika", "Ilse", "Lucia", "Aiko", "Priya", "Greta",
                              "Ana", "Lena", "Yuki", "Grace", "Lotte"), "woman"),
             **dict.fromkeys(("Ken", "Ren", "Tomas", "Tariq", "Rafa", "Mateo", "Ravi", "Kai", "Kenji", "Sam", "Bo", "Callum", "Mads", "Tiago"),
                             "man"),
             "Someone": "nonbinary"}


def gender_of(name: str) -> str:
    return GENDER_OF[name]


def gender_on(listing) -> str:
    """The gender a listing says, as its person's ID check gave it (the Warden holds the two together), or ""."""
    f = listing.get("gender")
    return f.value if f is not None else ""


def fld(key, value, visibility=None):
    """A built-in field, with its registry defaults."""
    spec = FIELD_REGISTRY[key]
    return Field(key=key, value=value, visibility=visibility or spec.default, sensitive=spec.sensitive)


def detail(name, values, about="me", visibility=SHOWN, compare="same", steps=(), required=True):
    """An open detail: a name (canonical), about me/them/both, and its values."""
    values = (values,) if isinstance(values, str) else tuple(values)
    return Field(detail_key(about, name), values, visibility, False, compare=compare, steps=tuple(steps),
                 required=required)


def listing(pid="p1", intent="Looking for a roommate in Osaka, moving in November.", fields=(), exactness=0.5,
            confirmed=()):
    return Listing(person_id=pid, intent_text=intent, exactness=exactness, fields=tuple(fields),
                   updated_at="2026-10-12T09:00:00Z", confirmed_shown=tuple(confirmed))


def warden(**kw):
    return Warden(Clock(), key=b"test-key", **kw)


# What the two people in roommates_board have in common, as the Warden works it out from their shown
# details (schema.detail_reasons): a proposal must cite exactly these.
ROOMMATE_REFS = ("agree:free time", "agree:interests", "agree:move in month")


def roommates_board(w=None, extra_a=(), extra_b=()):
    """Two people who clearly match (roommates in Osaka), each with hidden details."""
    w = w or warden()
    board = Marketboard()
    a = listing("pa", "Looking for a roommate in Osaka, moving in November.", [
        fld("first_name", "Yuki"), fld("city", "Osaka"), fld("age_band", "25-29"),
        detail("interests", ("jazz", "ramen")), detail("free time", "weekends"),
        detail("move in month", "November", about="both"),
        fld("religion", "Buddhist", HIDDEN), fld("employer", "Nintendo", HIDDEN), *extra_a,
    ], confirmed=())
    b = listing("pb", "Need a flatmate in Osaka from November.", [
        fld("first_name", "Ren"), fld("city", "Osaka"), fld("age_band", "25-29"),
        detail("interests", ("jazz", "chess")), detail("free time", "weekends"),
        detail("move in month", "November", about="both"),
        fld("religion", "Buddhist", HIDDEN), fld("income_band", "¥4–7M", HIDDEN), *extra_b,
    ])
    assert w.admit(person("pa"), a, board).accepted
    assert w.admit(person("pb"), b, board).accepted
    return w, board


def profile_from_listings(s, slot: str, *listing_ids) -> None:
    """The person puts what their listings say about them (where they live, their employer...: your_info.rows_of) on
    their main profile themselves, through info_edit, each value on the side it is on there. A listing never writes to
    the main profile by itself (TRUST.md #46); tests that need a profile like their listings set it this way."""
    from belong import your_info
    st = s.slots[slot]
    mine = [st.listing(l) for l in listing_ids] if listing_ids else list(st.listings)
    groups = {}
    for l in mine:
        rows = your_info.rows_of(l.draft)
        if l.id in s.board:
            rows += your_info.rows_of_listing(s.board.listing(l.id))
        for r in rows:
            vis = HIDDEN if r.get("visibility") == HIDDEN else SHOWN
            values = r["value"] if isinstance(r["value"], list) else [r["value"]]
            got = groups.setdefault((r["key"], vis), [])
            got += [v for v in values if isinstance(v, str) and v and v not in got]
    for (key, vis), values in groups.items():
        item = your_info.find(st.info, key)
        have = your_info.values_at(item, vis) if item else []
        s.edit_info(slot, key, vis, have + [v for v in values if v not in have])


# The full suite runs nightly and before a public launch (.github/workflows/ci.yml, the `full` job); a pull request runs
# the quick set: every test but the few marked here, which replay the whole guided tour or re-run the attack suite
# once per rule taken away, and take minutes. Every attack, leak audit and simulation still runs on every pull request;
# what waits for the nightly run is the check that each attack would catch its own rule's removal, and the tour's
# longest replays (its single steps run on every pull request).
full_only = unittest.skipIf(os.environ.get("BELONG_QUICK") == "1", "full suite only: nightly and before a public launch")


def born(age: int) -> str:
    """A birthday (YYYY-MM-DD, as sign-up takes it) of someone who is age today on the real date and was on 1 January,
    the day the age band is read as of (schema.age_band_on), so the band it gives holds all year."""
    from datetime import datetime, timezone
    return f"{datetime.now(timezone.utc).year - age:04d}-01-01"
