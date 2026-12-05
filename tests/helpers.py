"""Small builders shared by the tests."""
from __future__ import annotations

import os
import unittest

from belong.matching.hybrid import embed_parts
from belong.matching.marketboard import Marketboard
from belong.schema import FIELD_REGISTRY, HIDDEN, ID_CHECK, SHOWN, YOUNGEST, Field, Listing, Person, detail_key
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
    """Two people who clearly match (roommates in Osaka), each with hidden details, both shown as the same kind of
    match (the Warden pairs only listings that show one: warden.same_kind)."""
    w = w or warden()
    board = Marketboard()
    a = listing("pa", "Looking for a roommate in Osaka, moving in November.", [
        fld("first_name", "Yuki"), fld("city", "Osaka"), fld("age_band", "25-29"), fld("kind", "other"),
        detail("interests", ("jazz", "ramen")), detail("free time", "weekends"),
        detail("move in month", "November", about="both"),
        fld("religion", "Buddhist", HIDDEN), fld("employer", "Nintendo", HIDDEN), *extra_a,
    ], confirmed=())
    b = listing("pb", "Need a flatmate in Osaka from November.", [
        fld("first_name", "Ren"), fld("city", "Osaka"), fld("age_band", "25-29"), fld("kind", "other"),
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
    """A birthday (YYYY-MM-DD, as sign-up takes it) of someone who is age today on the real date (until 31 December)
    and was on 31 December last year, the day the age band is read as of (schema.age_band_on), so the band it gives
    holds all year: born on 31 December, age + 1 years before this year. They turn age + 1 this year (age_years)."""
    from datetime import datetime, timezone
    # Under 18 (sign-up's youngest age): born on 31 December, age years before this year, so they are under 18 on
    # every day of the year, 31 December too (age - 1 until then), for a test that they are refused.
    year = datetime.now(timezone.utc).year
    return f"{year - age - (0 if age < YOUNGEST else 1):04d}-12-31"


# -- Stand-ins for the Matchmaker AI (test fixtures only, never product code) ------------------------------------------
#
# Matching is the Matchmaker AI's (belong/matching/hybrid.py): with no judge nothing is matched. Tests never call the
# network, so every session and run in the suite gets these stand-ins unless it passes its own (tests/__init__.py
# installs them as the default). stub_judge answers the way the old word rules did, read from the redacted entries it is
# sent (a phrase's last word as its main noun, every wish on a same-named detail), only so that the suite's fixtures,
# written for those rules, keep the pairs they expect: it stands in for a model's verdict, and nothing in belong/ reads
# words to decide a pair. stub_embedder hashes an entry's words into a fixed vector, so entries with words in common
# are ordered first.

import hashlib as _hashlib
import json as _json
import re as _re
import unicodedata as _unicodedata

from belong.schema import (ANY as _ANY, STRICT_EXACTNESS as _STRICT, canonical as _canonical,  # noqa: E402
                           comparable as _comparable, open_on as _open_on, satisfies as _satisfies_detail,
                           says_nothing as _says_nothing, unnamed_detail as _unnamed_detail)

_STOP = {"a", "an", "the", "my", "our", "your", "for", "to", "of", "and", "or", "in", "on", "with", "who", "someone",
         "somebody", "person", "people", "some", "new", "join", "find", "looking", "can", "could", "also", "that",
         "which", "will", "would", "me", "us", "them", "is", "are", "be", "help"}
_ALT = _re.compile(r"\s+or\s+|\s*;\s*", _re.I)
_ASCII = _re.compile(r"[a-z]+")
_CLOSE = 0.2


def _letter_words(text) -> list:
    t = _canonical(text)
    if t.isascii():
        return _ASCII.findall(t)
    out, word = [], []
    for c in t:
        cat = _unicodedata.category(c)
        if cat[0] == "L" or (cat[0] == "M" and word):
            word.append(c)
        elif word:
            out.append("".join(word))
            word = []
    if word:
        out.append("".join(word))
    return out


def _tokens(text) -> list:
    out = []
    for w in _letter_words(text):
        if w in _STOP or len(w) < 2:
            continue
        if w.isascii():
            for suffix in ("ists", "ist", "ers", "er", "ing", "s"):
                if len(w) > len(suffix) + 2 and w.endswith(suffix):
                    w = w[: -len(suffix)]
                    break
            if len(w) > 3 and w[-1] == w[-2]:
                w = w[:-1]
        out.append(w)
    return out


def _options(text) -> list:
    parts = [list(dict.fromkeys(_tokens(p))) for p in _ALT.split(text or "")]
    parts = [p for p in parts if p]
    if len(parts) < 2 or all(len(p) == 1 for p in parts):
        return parts
    role = parts[-1][-1]
    out = []
    for i, p in enumerate(parts):
        if len(p) == 1 and p[0] == role:
            p = [t for q in parts[:i] + parts[i + 1:] for t in q if t != q[-1]] + p
        elif len(p) == 1:
            p = p + [role]
        out.append(list(dict.fromkeys(p)))
    return out


def _one(want, have_list, exactness, also=()) -> bool:
    if not want or not have_list or want[-1] != have_list[-1]:
        return False
    head = want[-1]
    have = set(have_list) | {t for text in also for t in _tokens(text)}
    phrase = set(have_list)
    share = sum(1 for w in want if w in phrase) / len(want)
    about = set(want) - {head}
    if exactness < 0.5:
        if share < 0.5:
            return False
        return not about or len(about & have) / len(about) >= 0.5
    if about:
        if about - phrase and phrase - {head} - set(want):
            return False
        return len(about & phrase) / len(about) > 0.5
    return share > 0.5


def _phrase_ok(wanted, offered, exactness, also=(), own=None) -> bool:
    theirs = set(_tokens(str(offered or "")))
    for w in _options(wanted):
        if own is not None and not (set(w) - set(_tokens(str(own or "")))) <= theirs:
            continue
        if any(_one(w, h, exactness, also) for h in _options(offered)):
            return True
    return False


def _related(a, b) -> bool:
    short, long_ = sorted((a, b), key=len)
    return a == b or (len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5]) or (len(short) >= 4 and long_.startswith(short))


def _nearly(wanted, offered, wtopics=(), otopics=(), own=None) -> bool:
    if not wanted or not offered:
        return False
    tw = {t for x in wtopics or () for t in _tokens(x)}
    th = {t for x in otopics or () for t in _tokens(x)}
    own_heads = {o[-1] for o in _options(str(own or ""))}
    for w in _options(wanted):
        hw = w[-1]
        about_w = (set(w) - {hw}) | tw
        lacks = set() if own is None else (set(w) - set(_tokens(str(own or "")))) - {hw}
        for h in _options(offered):
            hh = h[-1]
            if hh != hw and hh in own_heads:
                continue
            theirs = set(h) | th
            if not all(any(a == b or _related(a, b) for b in theirs) for a in lacks):
                continue
            if any(_related(a, b) for a in about_w for b in theirs - {hw}):
                return True
    return False


def _fields_of(entry) -> dict:
    out = {}
    for d in entry.get("details") or ():
        f = Field(detail_key(d["about"], d["name"]), tuple(d["values"]), SHOWN, False,
                  compare=d.get("compare", "same"), steps=tuple(d.get("steps") or ()),
                  required=bool(d.get("required", True)))
        out[f.key] = f
    return out


def _own(fields, name):
    from belong.schema import own
    return own(fields, name)


def _details_ok(a_fields, b_fields, exactness) -> bool:
    strict = exactness >= _STRICT
    unnamed = None
    for key, want in a_fields.items():
        if want.about not in ("them", "both") or _says_nothing(want):
            continue
        theirs = _own(b_fields, want.name)
        if want.about == "both":
            if unnamed is None:
                unnamed = _unnamed_detail(a_fields, b_fields)
            if _open_on(want, theirs, unnamed):
                continue
        if theirs is None or not _comparable(want, theirs, strict):
            if want.required or strict:
                return False
            continue
        if not _satisfies_detail(want, theirs, 1 if exactness < 0.5 else 0):
            return False
    return True


def _about_values(fields) -> list:
    return [v for f in fields.values() if f.about in ("me", "both") for v in f.strings() if _canonical(v) != _ANY]


def _wants(a, b, exactness) -> bool:
    """Is what entry a looks for given by entry b, as the old word rules read it (dating: the bounds decide alone)."""
    af, bf = _fields_of(a), _fields_of(b)
    if a.get("kind") == "dating":
        met = True
    elif b.get("offering") is None and a.get("looking_for") is not None:
        # A would-be listing that says only what it is about (an opportunity's): a word of what a looks for, besides
        # its main noun, among what b shows about itself.
        want = {t for o in _options(a["looking_for"]) for t in o[:-1]}
        met = bool(want & {t for v in _about_values(bf) for t in _tokens(v)})
    else:
        met = a.get("looking_for") is not None and b.get("offering") is not None and (a.get("offering") is not None
                                                                                  or b.get("looking_for") is not None) and _phrase_ok(
            a["looking_for"], b["offering"], exactness, _about_values(bf), own=a.get("offering"))
    return met and _details_ok(af, bf, exactness)


def verdict_of(a, b) -> str:
    """The stand-in's verdict on whether entry b gives what entry a wants: "match", "close" or "no"."""
    x = a.get("exactness", 0.5)
    if _wants(a, b, x):
        return "match"
    if _wants(a, b, _CLOSE):
        return "close"
    if a.get("kind") != "dating" and _nearly(a.get("looking_for"), b.get("offering"), a.get("topics"), b.get("topics"),
                                             a.get("offering")) and _details_ok(_fields_of(a), _fields_of(b), _CLOSE):
        return "close"
    return "no"


def _fit(a, b) -> float:
    aw, bw = set(_tokens(_json.dumps(a, ensure_ascii=False))), set(_tokens(_json.dumps(b, ensure_ascii=False)))
    return round(0.4 + 0.6 * len(aw & bw) / max(1, len(aw | bw)), 4)


def stub_judge(request: dict) -> dict:
    """The suite's stand-in for the Matchmaker AI's judge (a test fixture: see the note above): each pair's verdicts
    both ways by verdict_of, a fit from the words the two entries share, and nobody flagged."""
    listings = request.get("listings") or {}
    focus = listings.get(request.get("focus"), {})
    pairs = []
    for c in request.get("candidates", ()):
        cand = listings.get(c, {})
        pairs.append({"candidate": c, "focus_wants": verdict_of(focus, cand), "candidate_wants": verdict_of(cand, focus),
                      "fit": _fit(focus, cand)})
    return {"pairs": pairs, "hunts_one_person": []}


def table_judge(verdicts: dict, default=("no", "no", 0.5)):
    """A stand-in judge with set verdicts: {(focus's looking_for or headline, candidate's): (focus_wants,
    candidate_wants, fit)}, every other pair `default`."""
    def judge(request):
        listings = request.get("listings") or {}
        name = lambda e: e.get("looking_for") or e.get("headline") or e.get("description")  # noqa: E731
        f = name(listings.get(request.get("focus"), {}))
        pairs = []
        for c in request.get("candidates", ()):
            fw, cw, fit = verdicts.get((f, name(listings.get(c, {}))), default)
            pairs.append({"candidate": c, "focus_wants": fw, "candidate_wants": cw, "fit": fit})
        return {"pairs": pairs, "hunts_one_person": []}
    judge.answers_at_once = True
    return judge


EMBED_BUCKETS = 64


def stub_embedder(request: dict) -> dict:
    """The suite's stand-in for the Matchmaker AI's embedder: each part of each entry (hybrid.embed_parts) as its words
    hashed into EMBED_BUCKETS counts (and one constant, so no vector is all zero). Texts with words in common point the
    same way."""
    out = {}
    for label, entry in (request.get("listings") or {}).items():
        out[label] = {}
        for part, text in embed_parts(entry).items():
            vec = [0.0] * EMBED_BUCKETS + [1.0]
            for w in _tokens(_json.dumps(text, ensure_ascii=False)):
                vec[int.from_bytes(_hashlib.sha256(w.encode()).digest()[:4], "big") % EMBED_BUCKETS] += 1.0
            out[label][part] = vec
    return {"vectors": out}


def ai_matcher(k_crowd=None, max_per_person=3, judge=None, embedder=None, max_pairs_per_run=10 ** 6, **kw):
    """The Matchmaker with the suite's stand-ins (stub_judge, stub_embedder unless given) and every pair judged in one
    run: what the suite matches with where it once used the word rules alone."""
    from belong.matching.hybrid import LLMMatcher
    from belong.matching.matcher import Bounds
    from belong.schema import K_CROWD
    kw.pop("shortlist_size", None)
    kw.pop("word_index", None)
    return LLMMatcher(judge or stub_judge, embedder or stub_embedder,
                      bounds=Bounds(k_crowd=K_CROWD if k_crowd is None else k_crowd, max_per_person=max_per_person, **kw),
                      max_pairs_per_run=max_pairs_per_run)


def asking_judge(request: dict) -> dict:
    """stub_judge, but a pair it reads as nearly one way and a match the other is read as nearly and no: the verdicts
    that make the Matchmaker ask "also offer" (one person at a time) instead of proposing a close match."""
    out = stub_judge(request)
    for p in out["pairs"]:
        ways = (p["focus_wants"], p["candidate_wants"])
        if "close" in ways and "match" in ways:
            p["focus_wants"], p["candidate_wants"] = ("close", "no") if ways[0] == "close" else ("no", "close")
    return out


def both_close_judge(request: dict) -> dict:
    """stub_judge, but a pair it reads as nearly at least one way is read as nearly both
    ways: both people may be asked "also offer", one at a time."""
    out = stub_judge(request)
    for p in out["pairs"]:
        ways = {p["focus_wants"], p["candidate_wants"]}
        if "close" in ways:
            p["focus_wants"] = p["candidate_wants"] = "close"
    return out


def nearly_for(*who):
    """A stand-in judge: a listing looking for one of `who` is nearly given what it wants ("close"), every other
    direction "no"."""
    def judge(request):
        ls = request["listings"]
        say = lambda e: "close" if e.get("looking_for") in who else "no"  # noqa: E731
        return {"pairs": [{"candidate": c, "focus_wants": say(ls[request["focus"]]), "candidate_wants": say(ls[c]),
                           "fit": 0.8} for c in request["candidates"]], "hunts_one_person": []}
    judge.answers_at_once = True
    return judge


# The suite's stand-ins answer at once (no model): a session calls them directly, never on a thread (demo._OffLock).
for _stand_in in (stub_judge, stub_embedder, asking_judge, both_close_judge):
    _stand_in.answers_at_once = True


# -- People and drafts for DemoSession tests (moved here from tests/test_demo.py, which still re-exports them) ----------

def fill(draft, values=None, hidden=None):
    """Take the agent's draft, set some values, and choose visibilities like a person would."""
    values, hidden = values or {}, hidden or {}
    fields = []
    for f in draft["fields"]:
        f = dict(f)
        if f["key"] in values:
            f["value"] = values[f["key"]]
        if f["key"] in hidden:
            f["value"] = hidden[f["key"]]
            f["visibility"] = HIDDEN
            f["enabled"] = True
        if f["value"] and f["enabled"]:
            fields.append(f)
    return {"intent_text": draft["intent_text"], "exactness": draft["exactness"], "fields": fields}


def climbers(s):
    """Two people looking for the same thing, in the words other people already use (the offline agent's only
    vocabulary). Each hides a built-in detail and an open detail its agent wrote (their interests)."""
    s.verify("A", "Yuki", born(27), "woman")
    s.agent_message("A", "Looking for a climbing partner in Osaka. I'm free on weekends, I'm an intermediate "
                         "climber and I'm into bouldering and ramen.")
    s.submit("A", fill(s.slots["A"].draft, hidden={"religion": "Buddhist", "me:interests": ["bouldering", "ramen"]}))
    s.verify("B", "Ren", born(29), "man")
    s.agent_message("B", "Looking for a climbing partner in Osaka. I'm free weekends, I'm an intermediate climber "
                         "and I also like jazz and ramen.")
    s.submit("B", fill(s.slots["B"].draft, hidden={"religion": "Buddhist", "health": "ADHD", "me:interests": ["jazz", "ramen"]}))


def repair_people(s, close=True, questions=True):
    """A wants an AC technician; B is a repairman who wants repair customers."""
    def person(slot, name, age, prefs, intent, fields):
        s.verify(slot, name, born(age), gender_of(name))
        lid = s.new_listing(slot)
        s.set_prefs(slot, lid, prefs)
        s.submit(slot, {"intent_text": intent, "exactness": 0.6,
                        "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]}, lid)
        return lid
    a = person("A", "Mia", 30, {"notify_close": close, "notify_questions": True},
               "Need my air conditioner fixed in Tokyo this weekend.",
               {"first_name": "Mia", "country": "Japan", "city": "Tokyo",
                "seeking": "an air conditioner repair technician", "offering": "an air conditioner repair customer"})
    b = person("B", "Ken", 42, {"notify_close": False, "notify_questions": questions},
               "I'm a repairman in Tokyo looking for repair jobs.",
               {"first_name": "Ken", "country": "Japan", "city": "Tokyo",
                "seeking": "a repair customer", "offering": "a repairman"})
    return a, b


def lonely(s) -> str:
    """Someone nobody on the board is looking for: no match, so they're asked about close matches."""
    s.verify("A", "Mia", born(30), "woman")
    lid = s.new_listing("A")
    s.submit("A", {"intent_text": "Looking for a theremin teacher in Reykjavik.", "exactness": 0.6,
                   "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                              {"first_name": "Mia", "country": "Iceland", "city": "Reykjavik",
                               "seeking": "a theremin teacher", "offering": "a theremin student"}.items()]}, lid)
    return lid


def box_people(s):
    """A seller of boxes and someone looking for free boxes, both opted in to everything."""
    def person(slot, name, age, fields, intent):
        s.verify(slot, name, born(age), gender_of(name))
        lid = s.new_listing(slot)
        s.set_prefs(slot, lid, {"notify_close": True, "notify_questions": True})
        s.submit(slot, {"intent_text": intent, "exactness": 0.6,
                        "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]}, lid)
        return lid
    seller = person("A", "Kai", 31, {"first_name": "Kai", "country": "Japan", "city": "Nagoya", "headline": "Selling 100 cardboard boxes",
                                     "seeking": "a cardboard box buyer", "offering": "a cardboard box seller", "pay": "$1 each",
                                     "topics": ["cardboard boxes", "moving supplies"]}, "Selling 100 cardboard boxes in Nagoya.")
    seeker = person("B", "Ren", 52, {"first_name": "Ren", "country": "Japan", "city": "Nagoya", "headline": "Looking for free cardboard boxes",
                                     "seeking": "a free cardboard box giver", "offering": "a cardboard box recipient", "pay": "Free",
                                     "topics": ["cardboard boxes", "moving"]}, "Looking for free cardboard boxes in Nagoya.")
    return seller, seeker


# -- A page's script, run in pieces with node ---------------------------------------------------------------------------

from pathlib import Path as _Path  # noqa: E402

WEB = _Path(__file__).resolve().parent.parent / "belong" / "web"


def web_text(page: str) -> str:
    """A page or script under belong/web, as text."""
    return (WEB / page).read_text()


def js_part(name: str, text: str) -> str:
    """One top-level function or constant (named by how it starts: "function x", "const y") from a page's script, by
    brackets."""
    start = text.index(name)
    i = text.index("{", start) if name.startswith("function") else start
    depth, seen = 0, False
    while True:
        ch = text[i]
        depth += ch in "{[(" and 1 or 0
        depth -= ch in "}])" and 1 or 0
        seen = seen or ch in "{[("
        i += 1
        if seen and depth == 0:
            return text[start:text.find("\n", i) if not name.startswith("function") else i]


def run_js_parts(names, body: str, page: str = "app.js"):
    """Runs the named pieces of a page's script (the web app's, app.js, unless another is given) and then body with
    node; returns what body printed, read as JSON. Raises SkipTest without node."""
    import shutil
    import subprocess
    import tempfile
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node isn't installed")
    text = web_text(page)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write("\n".join(js_part(n, text) for n in names) + "\n" + body)
    out = subprocess.run([node, f.name], capture_output=True, text=True)
    if out.returncode:
        raise AssertionError(out.stderr)
    return _json.loads(out.stdout)


class Node:
    """Runs named functions from a page's script with node: the web app's (app.js) unless a test names another."""

    PAGE = "app.js"

    def run_js(self, names, body, page: str | None = None):
        return run_js_parts(names, body, page or self.PAGE)
