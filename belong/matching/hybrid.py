"""The Matchmaker (SPEC §3, §5, §6, §8.3): structured bounds, the Matchmaker AI's verdicts, the Warden's checks. OPEN SOURCE.

Open source, and still treated as hostile: it can only hand the Warden the objects in contract.py, and the Warden checks
every one.

  1. Code keeps only what is structured, never meaning (matcher.Bounds, hard_met): narrowing (how they meet, where, the
     same kind of match), dating's genders and ages wanted, a required step-scale wish on the identical declared scale
     (matcher.details_hard), never one person's two listings, verified people only and holders only (both ways), and
     the opt-ins. The judge never adds a pair these bounds refuse, and these bounds never make a pair. A stated dating
     age range is read here on shown age bands only (could anyone in the band meet it); the exact age each person turns
     this year (Person.age_years) is applied only after the judge's verdict, to a pair that would otherwise be proposed
     (matcher.ages_ok), so the judge never gets it and which pairs it is asked about never depends on it (TRUST.md #172).
  2. The judge, a callable injected from outside this package (plain data in, plain data out), decides every pair that
     passes them: does each offer what the other wants, from their shown phrases, topics, open details and
     descriptions. Per direction "match", "close" or "no"; a fit in [0, 1] for ranking; and per listing whether it
     seems to hunt one particular person, which can only drop that listing's pairs. Whether a listing hunts one person
     is asked about it alone (a request with no candidates), so no other listing's text can get it flagged, and the
     verdicts on a focus listing's pairs are used only once it has been asked about alone. No pair is ever proposed or
     refused without its verdict: there is no word rule anywhere to fall back on.
  3. What it receives (build_entry, LLMMatcher._send): for each listing its shown fields as a ShownView gives them
     (what it is for, never where or how it meets, dating's ages and genders, or a first name) and its description,
     every text as its writer wrote it (schema.display_form), with what is taken out found on its canonical form
     (schema.canonical), so "José" and "Jose" are one. Every first name and listing or person id on the board is taken
     out of every text, and every hidden text of anyone (a value, an open detail's name or steps) too, unless it stands
     inside a text the listing shows itself (Redactor); in a listing off the board (an opportunity's would-be listing,
     ask_pair), wherever it stands. Never a hidden field, never a first name, never an id: each
     listing goes by a label of that request only ("c1", "c2" ...), mapped back here. Every request is kept, exactly
     as sent, with the board change it was built at (payloads, payload_changes, sent_requests), and the independent
     audit checks each one (leaks.py, A8).
  4. Its answer is read strictly (read_answer): only the allowed keys, only labels of that request, only the fixed
     verdicts, only a number in [0, 1]; anything else is dropped and counted. No text of the answer is ever kept: a
     label becomes the id this code gave it, a verdict this code's own constant, a fit a plain float.
  5. The result is the Proposal contract: reason fields and open-detail refs from fixed code (reason_fields,
     detail_refs); hidden fields only through the crowd-gated bonus (hidden_overlap); the fit as the shown score.
     Questions are the fixed ones (age range, "also offer", "include close matches?"); "also offer" is asked only of
     a listing whose wants the judge says are nearly met ("close"), through every gate (Bounds._offers).
  6. Which pairs it reads first: every listing passing the bounds is a candidate, and an injected embedder (plain data
     in, plain vectors out, like the judge) turns the same entries the judge is sent into vectors (_vectors): one for
     the whole entry, one for what it wants and one for what it offers, each plain text of the entry's own values
     (embed_parts), so two listings meet by what they say, never by how their entries are built.
     Each focus listing's candidates are read in the order of how well each side's wants meet the other's offer
     (counterpart_likeness: the cosine of its wants and their offer, with the other direction averaged in where both
     have parts for it, every candidate of one focus listing on that one scale; one with no part for it after all that
     have one; the whole entries' only to order those, or for a focus listing with no such part; less half of how much
     the candidate is on its own side, wanting what it wants and offering what it offers), the likeliest first, so a
     listing that gives what it wants comes before one merely like it, with near-copies spread out among the likeliest
     (counterpart_order) and none dropped.
     Embedding requests are built, labeled, kept and audited exactly like the judge's (embed_payloads,
     sent_embeddings; leaks.py, A32), and their answer is read strictly (read_vectors). A vector only orders: it never
     proposes or refuses a pair, and never holds one back. Without an embedder (or one that failed this run), candidates
     go in board order, those updated in the last day first; a focus listing whose own vectors are still on their way
     has its candidates in that same order meanwhile, and a candidate whose vectors are on their way comes after the
     scored ones, until a later run has them. Each focus listing's own entry is embedded before any other listing's,
     the newest first, in requests of its own that an embedder with takes_first asks first; a request still on its way
     is sent again unchanged while its listings are, so its answer is read when it comes (_embed).
  7. Cost: verdicts are kept per pair of listing versions (what the judge saw of each) and asked again only when one
     changes, or any other listing of the request it came from changes or goes; vectors are kept per listing version,
     in a mapping handed in from outside this package (vector_store.CompactVectors: 32-bit floats) or a plain dict.
     At most max_pairs_per_run pairs are sent in a run, the likeliest first across every focus listing: round after
     round, the focus listings whose next candidates are the likeliest (by counterpart_likeness; without vectors, those
     with the fewest pairs judged so far, the newest first) each take their next few, so every focus listing gets its
     top few before any gets more; then each focus listing's pairs go in requests of at most max_per_request
     candidates. A focus listing's pairs are sent only once it has been asked about alone (8). Each run's counts are in
     last_run.
  8. Pairs wait, never decided otherwise: with no judge, a request the judge fails on or leaves unanswered, a pair over
     the run's cap, a judge still getting its answer elsewhere (it raises JudgeWaiting, as the demo's does while a model
     answers off its lock), or, over the cap, a pair ordered without a vector still on its way ("embedding"), the pair is
     neither proposed nor refused, and its listings aren't asked "include close matches?" meanwhile (they may yet have a
     match). A later run asks again. The one exception is the cap alone: a listing whose pairs wait only on it, with at
     least one full request's worth of verdicts (its likeliest, judged first), is asked all the same
     (_likeliest_judged). A listing not asked for that reason is still_matching (its own phone says so) only while its
     own version, new or changed by its person, hasn't yet been through a run that left nothing of its own waiting, and
     only for the pairs that could bring it something (a match, or a close match to it): once settled it stays so until
     its person changes it, so nobody's phone ever turns because someone else posted or edited (_still). Requests
     holding such a new or changed listing are asked first by a judge with takes_first (_judged's new).

This file has no network: the judge and the embedder are whatever the caller passes in (outside this package, e.g. a
model reached over an API).
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from dataclasses import replace

from ..schema import HIDDEN, MATCH_KINDS, canonical, display_form, value_strings
from .contract import MatchResult, Proposal
from .marketboard import Marketboard
from .matcher import (CLOSE_EXACTNESS, Bounds, Reading, ages_ok, asks_first, details_hard, detail_refs,  # noqa: F401
                      hard_met, held_ok, reason_fields, recently_updated, understood, verified_ok)
from .narrow import ONLINE, ShownView, how_they_meet

# A direction's verdict: what one listing wants, the other gives ("match"), nearly gives ("close"), or not ("no").
MATCH, CLOSE, NO = "match", "close", "no"
VERDICTS = (MATCH, CLOSE, NO)
_VERDICT = {v: v for v in VERDICTS}  # the judge's string is never kept: this code's own constant is
# The only shape of an answer read back. Top level: the verdicts, and the labels of listings that seem to hunt one
# particular person. Each verdict: the candidate's label, whether the candidate gives what the focus listing wants,
# whether the focus listing gives what the candidate wants, and the fit.
ANSWER_KEYS = ("pairs", "hunts_one_person")
PAIR_KEYS = ("candidate", "focus_wants", "candidate_wants", "fit")
# Why part of an answer was dropped (counted in last_run["dropped"]), in fixed words.
DROPS = ("answer", "key", "pair", "label", "verdict", "fit", "repeat", "hunt", "vector")
# A listing's shown built-ins that go in a request, and the names they go by there. Where and how people meet, the
# ages and genders dating asks for, and a first name never do: the bounds decide the first ones, and a name is no
# business of the judge's.
ENTRY_FIELDS = (("headline", "headline"), ("seeking", "looking_for"), ("offering", "offering"), ("topics", "topics"),
                ("pay", "pay"))
REMOVED = "…"  # what stands where a text was taken out
# The parts of an entry the embedder turns into vectors (embed_parts): the whole entry, what it wants, what it offers.
# A detail about "them" or "both" is wanted, one about "me" or "both" is offered; topics are the listing's subject, on
# both sides. The two sides go as plain text of the entry's own values, never more.
EMBED_PARTS = ("entry", "wants", "offers")
# How far below every part-to-part score a candidate with no part for its focus listing's main direction scores
# (counterpart_likeness): a scored candidate lies in [-1 - SAME_SIDE_WEIGHT, 1 + SAME_SIDE_WEIGHT] (a mean of cosines,
# less SAME_SIDE_WEIGHT times another), a banded one in [-1 - COUNTERPART_BAND, 1 - COUNTERPART_BAND], so the two bands
# never overlap while SAME_SIDE_WEIGHT < COUNTERPART_BAND - 2.
COUNTERPART_BAND = 3.0
# How much a candidate that wants what the focus listing wants and offers what it offers (one on the same side) is moved
# down (counterpart_likeness): half of the two sides' mean likeness. A mirror listing (wants the same as it offers) is
# moved down by as much as it rises, so its order holds.
SAME_SIDE_WEIGHT = 0.5
# Variety in each focus listing's order (counterpart_order): the next candidate is the one whose likeness, weighted by
# VARIETY_KEEP, least repeats a candidate already ahead of it (by the whole entries' cosine, weighted by the rest). The
# first places of one request (MAX_PER_REQUEST) are chosen so from the VARIETY_POOL likeliest; every other candidate
# follows them in likeness order (the rule as measured). Nothing is dropped.
VARIETY_KEEP = 0.8
VARIETY_POOL = 80
# The likeness of a candidate when the focus listing or it has no vector: the floor of the scored band, so it never
# outranks a scored candidate, same-side ones included, and stays above the banded ones.
UNSCORED = -1.0 - SAME_SIDE_WEIGHT
_PART_OF = {"wants": ("looking_for", ("them", "both")), "offers": ("offering", ("me", "both"))}
LABEL_LETTERS = "ckmqxz"  # a request's labels: the first of these whose labels are no id on the board

MAX_PAIRS_PER_RUN = 400  # pairs sent to the judge in one run; the rest wait
MAX_PER_REQUEST = 20  # candidates in one request: one focus listing with its next-best candidates
MIN_SHARE = 5  # candidates a focus listing takes in one round of the run's cap, at least (when the cap is short)
EMBED_BATCH = 32  # entries in one embedding request (up to three texts each: embed_parts)
VECTOR_MAX = 8192  # numbers in one vector read back; more is no vector
VECTORS_KEPT = 100_000  # vectors kept; all let go when there are more
FIT_FLOOR = 0.0  # a proposal's fit is the judge's own, in [0, 1]: there is no word score to clear
CACHE_MAX = 50_000  # verdicts kept; the least recently used let go first when there are more
PAYLOADS_KEPT = 2_000  # requests kept for the audit by default; older ones are let go and counted


class JudgeWaiting(Exception):
    """Raised by a judge or an embedder that has no answer yet and is getting one elsewhere: the request's pairs wait
    for a later run (see the module's docstring, 8)."""


_WAITING = object()  # what _send returns for a request whose answer isn't there yet


def _wide(listing) -> ShownView:
    """A listing read as if it cast a wide net (a close match is judged that way)."""
    return ShownView(replace(listing, exactness=CLOSE_EXACTNESS))


# -- what the judge receives ------------------------------------------------------------------------------------------

_WORD = re.compile(r"\w+")
# Quote marks and apostrophes outside the "initial" and "final" quote categories (Pi, Pf): read as one.
_QUOTES = frozenset("'\"`´ʹʺʻʼʽʾʿˈˊˋ˝′″‴‵‶‷‚„＂＇")


def _shows_nothing(c: str) -> bool:
    """A character that shows nothing: a format character (Unicode category Cf: a soft hyphen, a zero-width space or
    joiner, a direction mark...) or a variation selector."""
    return unicodedata.category(c) == "Cf" or 0xFE00 <= ord(c) <= 0xFE0F or 0xE0100 <= ord(c) <= 0xE01EF


def _loose(t: str) -> list:
    """A canonical text as it is and its loose readings, [(reading, where each of its characters stands in t, or None
    when they stand where they are)]: a text is found as it is written, however a phone or a paste wrote its marks. A
    character that shows nothing and a quote mark or apostrophe are taken out in one reading ("joined") and read as a
    space in the other ("spaced"); a dash is a space in both (as canonical reads "-"); runs of spaces are one, and
    there are none at the ends."""
    out = [(t, None)]
    if t.isascii() and not any(q in t for q in "'\"`"):
        return out  # nothing to read loosely: both readings are the text itself
    for gap in ("", " "):
        chars, at = [], []
        for i, c in enumerate(t):
            cat = unicodedata.category(c)
            if _shows_nothing(c) or cat in ("Pi", "Pf") or c in _QUOTES:
                c = gap
            elif cat == "Pd":
                c = " "
            if not c or (c == " " and (not chars or chars[-1] == " ")):
                continue
            chars.append(c)
            at.append(i)
        while chars and chars[-1] == " ":
            chars.pop()
            at.pop()
        reading = "".join(chars)
        if all(reading != r for r, _ in out):
            out.append((reading, at))
    return out


def _cores(text: str) -> set:
    """What is looked for when a text is taken out: its canonical form, and each loose reading of it without the
    punctuation and spaces at its ends, so "ltd." is found in "ltd," too."""
    out = {canonical(text)} - {""}
    for reading, _ in _loose(canonical(text)):
        a, b = 0, len(reading)
        while a < b and (reading[a] == " " or unicodedata.category(reading[a]).startswith("P")):
            a += 1
        while b > a and (reading[b - 1] == " " or unicodedata.category(reading[b - 1]).startswith("P")):
            b -= 1
        if a < b:
            out.add(reading[a:b])
    return out


def _pattern(text: str):
    """Where a text stands in another as whole words: bounded by a non-word character at an end that is a Latin letter
    or digit; in any other script, anywhere (a name in a script written without spaces can stand inside a run)."""
    left = r"(?<!\w)" if text[:1].isascii() and text[:1].isalnum() else ""
    right = r"(?!\w)" if text[-1:].isascii() and text[-1:].isalnum() else ""
    return re.compile(left + re.escape(text) + right)


def _occurrences(pattern, text: str):
    m = pattern.search(text)
    while m:
        yield m.start(), m.end()
        m = pattern.search(text, m.start() + 1)


class Redactor:
    """Takes texts out of what the judge receives. Every text is read in canonical form (schema.canonical: case,
    width, accents written as marks on Latin letters and spacing don't matter), and so is what it takes out, but what is sent is the
    text as written (schema.display_form), capitals and accents kept:
      always:  the first names and the listing and person ids of everyone on the board;
      hidden:  every hidden text of everyone (values, and an open detail's name and steps), unless the occurrence
               stands inside an occurrence of a text the listing shows itself (it is in the request anyway).
    Each is found however its marks are written (_loose: a character that shows nothing, a curly or straight quote
    mark or apostrophe, a dash) and with or without the punctuation at its ends (_cores). Each taken-out stretch of
    the written text becomes REMOVED; what is sent is the written text otherwise."""

    def __init__(self, always=(), hidden=()):
        self._index, self._loose = defaultdict(list), []
        always = {c for s in always for c in _cores(s)}
        for text, is_always in [(s, True) for s in sorted(always)] + \
                [(s, False) for s in sorted({c for s in hidden for c in _cores(s)} - always)]:
            entry = (text, _pattern(text), is_always)
            first = _WORD.match(text)
            # Indexed by its first word when that word, as written, is a whole word wherever the text stands.
            if first and text[0].isascii() and text[0].isalnum() and (
                    first.end() < len(text) or (text[-1].isascii() and text[-1].isalnum())):
                self._index[first.group()].append(entry)
            else:
                self._loose.append(entry)

    def clean(self, text, keep=()) -> str:
        """The text as written (schema.display_form) with what this redactor takes out replaced by REMOVED. What is
        taken out is found on the text's canonical form (_aligned maps each of its characters back to the written
        text), so "José" and "Jose" are one (an accent Unicode writes as a mark; a letter of its own such as ø or ł
        stays itself); a stretch that starts or ends inside a written character takes all of
        it. keep: the canonical texts the listing shows itself. Should the map ever fail, the whole text goes as
        REMOVED, even when nothing would be taken out (it fails closed)."""
        d = display_form(text)
        t, owner = _aligned(d)
        if not t:
            return d if owner is not None else REMOVED
        keep = {c for s in keep if s for c in _cores(s)}
        spans = []
        for reading, at in _loose(t):
            kept = set()
            for s in keep:
                if s in reading:
                    for a, b in _occurrences(_pattern(s), reading):
                        kept.update(range(a, b))
            for s, pattern, is_always in [e for w in set(_WORD.findall(reading)) for e in self._index.get(w, ())] \
                    + self._loose:
                if s in reading:
                    spans += [(a, b) if at is None else (at[a], at[b - 1] + 1)
                              for a, b in _occurrences(pattern, reading)
                              if is_always or not all(i in kept for i in range(a, b))]
        if not spans:
            return d if owner is not None else REMOVED
        if owner is None:
            return REMOVED
        out, at = [], 0
        for a, b in sorted((owner[a][0], owner[b - 1][1]) for a, b in spans):
            if a < at:  # overlaps the last one: one stretch
                if b > at:
                    at = b
                continue
            out += [d[at:a], REMOVED]
            at = b
        out.append(d[at:])
        return " ".join("".join(out).split())


_SEPARATORS = re.compile(r"[-_/\s]+")  # what canonical form reads as one space (its own copy of schema's rule)


def _aligned(d: str):
    """(canonical(d), where each of its characters comes from in d: a (start, end) stretch of d), or (canonical(d),
    None) when the map can't be built. d is split into clusters (a character and the combining marks after it), each
    cluster goes through canonical form's own steps (NFKC, casefold, NFKD, accents on Latin letters dropped, NFC) and
    each character out points at its cluster; a run of separators becomes one space pointing at all of them, none at
    the ends. The result must be canonical(d) itself, or there is no map."""
    chars, own = [], []
    i, n = 0, len(d)
    while i < n:
        j = i + 1
        while j < n and unicodedata.combining(d[j]):
            j += 1
        t = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", d[i:j]).casefold())
        kept, base = [], ""
        for c in t:
            if unicodedata.combining(c) and base.isascii():
                continue
            if not unicodedata.combining(c):
                base = c
            kept.append(c)
        for c in unicodedata.normalize("NFC", "".join(kept)):
            chars.append(c)
            own.append((i, j))
        i = j
    s, out, at, k = "".join(chars), [], [], 0
    while k < len(s):
        m = _SEPARATORS.match(s, k)
        if m:
            if out:
                out.append(" ")
                at.append((own[k][0], own[m.end() - 1][1]))
            k = m.end()
        else:
            out.append(s[k])
            at.append(own[k])
            k += 1
    if out and out[-1] == " ":
        out.pop()
        at.pop()
    got = "".join(out)
    return (got, at) if got == canonical(d) else (canonical(d), None)


class _Both:
    """Two redactors, one after the other: what either takes out is taken out."""

    def __init__(self, first: Redactor, second: Redactor):
        self.first, self.second = first, second

    def clean(self, text, keep=()) -> str:
        # The second reads only what the first left, piece by piece: its marks (REMOVED) are never read again (as text,
        # canonical form would turn one into three dots).
        out = []
        for piece in self.first.clean(text, keep).split(REMOVED):
            cleaned = self.second.clean(piece, keep) if piece.strip() else ""
            out.append((" " if piece[:1].isspace() else "") + cleaned + (" " if piece[-1:].isspace() else ""))
        return " ".join(REMOVED.join(out).split())


def shown_texts(view: ShownView) -> set:
    """The canonical texts a listing shows that go in its entry (ENTRY_FIELDS and its open details' names, values and
    steps): what the hidden part of the Redactor leaves where it stands inside them."""
    out = {canonical(s) for key, _ in ENTRY_FIELDS if view.get(key) is not None for s in value_strings(view.get(key))}
    out |= {canonical(s) for f in view.fields.values() if f.about for s in f.texts()}
    return out - {""}


def build_entry(view: ShownView, kind, redactor: Redactor, keep_own: bool = True) -> dict:
    """One listing as the judge receives it: what it is for (kind and exactness, as the bounds read them), its shown
    headline, phrases, topics and pay, its shown open details, and its description, each text as written, cleaned by the
    redactor. Built from a ShownView, so nothing hidden is there to send. keep_own: leave a hidden text of someone else
    where it stands inside a text this listing shows itself (a listing on the board, whose shown text is there for
    anyone it is introduced to); False for a listing off the board, which has no such excuse."""
    keep = shown_texts(view) if keep_own else set()
    clean = lambda text: redactor.clean(text, keep)  # noqa: E731
    try:
        exactness = round(min(1.0, max(0.0, float(view.exactness))), 2)
    except (TypeError, ValueError):
        exactness = 0.5
    entry = {"kind": kind if kind in MATCH_KINDS else "", "exactness": exactness}
    for key, name in ENTRY_FIELDS:
        value = view.get(key)
        if value is None:
            continue
        entry[name] = clean(value) if isinstance(value, str) else [clean(s) for s in value_strings(value)]
    details = []
    for key in sorted(view.fields):
        f = view.fields[key]
        if not f.about:
            continue
        d = {"about": f.about, "name": clean(f.name), "values": [clean(s) for s in f.strings()],
             "compare": "steps" if f.compare == "steps" else "same"}
        if d["compare"] == "steps":
            d["steps"] = [clean(s) for s in f.steps]
        if f.about != "me":
            d["required"] = bool(f.required)
        details.append(d)
    if details:
        entry["details"] = details
    entry["description"] = clean(view.intent_text)
    return entry


def _joined(value) -> str:
    return value if isinstance(value, str) else ", ".join(value)


def embed_parts(entry: dict) -> dict:
    """The parts of a checked entry the embedder turns into vectors: {"entry": the entry itself, "wants": a text,
    "offers": a text}. "wants" is the entry's looking_for, then its topics joined with ", ", then each of its details
    about "them" or "both", in the entry's order, as its name, ": " and its values joined with ", "; "offers" is the
    same with offering and its details about "me" or "both". The pieces are joined with "; ", none empty, and a part
    is left out when it would be empty (the entry has neither that phrase nor such a detail). Nothing else goes in: no
    kind, headline, description, keys, about, compare, steps or required, and no word the entry doesn't hold, so a
    listing's wants meet another's offer by what they say, never by how their entries are built. Deterministic, and
    built only of the entry's own values (leaks.py renders the same text with its own code, A32)."""
    parts = {"entry": entry}
    if not isinstance(entry, dict):
        return parts
    for part, (phrase, abouts) in _PART_OF.items():
        details = [d for d in entry.get("details") or () if isinstance(d, dict) and d.get("about") in abouts]
        if phrase not in entry and not details:
            continue
        pieces = [_joined(entry[phrase])] if phrase in entry else []
        if entry.get("topics"):
            pieces.append(_joined(entry["topics"]))
        pieces += [str(d.get("name", "")) + ": " + ", ".join(d.get("values") or []) for d in details]
        text = "; ".join(p for p in pieces if p)
        if text:
            parts[part] = text
    return parts


def counterpart_likeness(focus: dict, candidate: dict) -> float:
    """How likely a candidate is to give what the focus listing wants and want what it gives, from each one's part
    vectors ({part: unit vector}, read_vectors), on one scale for every candidate of one focus listing, set by the
    focus listing's own parts alone. The focus listing's main direction is cos(focus wants, candidate offers) when it
    has a "wants" part, otherwise cos(candidate wants, focus offers) when it has an "offers" part; the other direction
    is averaged in when both listings have parts for it. From that, SAME_SIDE_WEIGHT times how far the candidate is on
    the focus listing's own side is taken away: the mean of cos(focus wants, candidate wants) and cos(focus offers,
    candidate offers), over those both listings have (none: nothing is taken away), so a listing that wants what the
    focus listing wants and gives what it gives (one more seeker of the same thing) falls behind one that gives it. A
    candidate with no part for the main direction scores below every candidate that has one (by COUNTERPART_BAND),
    ordered among such candidates by the whole entries' cosine, so an entry-vs-entry likeness (high between listings
    that want the same thing) is never compared with a wants-vs-offers one. Only a focus listing with neither part is
    scored by the whole entries' cosine. Only orders which candidates the judge reads first."""
    focus, candidate = focus or {}, candidate or {}
    u, v = focus.get("entry"), candidate.get("entry")
    entry = _cosine(u, v) if u is not None and v is not None else 0.0
    directions = ((focus.get("wants"), candidate.get("offers")), (candidate.get("wants"), focus.get("offers")))
    if focus.get("wants") is None:
        directions = directions[::-1]
    (main_w, main_o), (other_w, other_o) = directions
    if focus.get("wants") is None and focus.get("offers") is None:
        return entry
    if main_w is None or main_o is None:
        return entry - COUNTERPART_BAND
    sides = [_cosine(main_w, main_o)]
    if other_w is not None and other_o is not None:
        sides.append(_cosine(other_w, other_o))
    same = [_cosine(x, y) for x, y in ((focus.get("wants"), candidate.get("wants")),
                                       (focus.get("offers"), candidate.get("offers"))) if x is not None and y is not None]
    return sum(sides) / len(sides) - (SAME_SIDE_WEIGHT * sum(same) / len(same) if same else 0.0)


def counterpart_order(candidates: list, likeness: dict, vectors: dict, places: int = MAX_PER_REQUEST) -> list:
    """One focus listing's candidates in the order the judge reads them: candidates already in likeness order (each
    one's counterpart_likeness in likeness), vectors {candidate: its part vectors}. The first `places` (one request's
    worth) are chosen for variety from the VARIETY_POOL likeliest: each next one is the one with the highest VARIETY_KEEP
    * likeness - (1 - VARIETY_KEEP) * its highest whole-entry cosine with any candidate already placed (-1 before any
    is), so near-copies of one listing don't fill the first places and the different listings behind them are read
    sooner; ties keep the likeness order. The rest follow in likeness order. Every candidate stays: only the order
    changes."""
    pool, rest = list(candidates[:VARIETY_POOL]), list(candidates[VARIETY_POOL:])
    nearest = {b: -1.0 for b in pool}
    out = []
    while pool and len(out) < places:
        b = max(pool, key=lambda x: VARIETY_KEEP * likeness[x] - (1 - VARIETY_KEEP) * nearest[x])
        pool.remove(b)
        out.append(b)
        u = (vectors.get(b) or {}).get("entry")
        for x in pool:
            v = (vectors.get(x) or {}).get("entry")
            if u is not None and v is not None:
                nearest[x] = max(nearest[x], _cosine(u, v))
    return out + pool + rest


def _frozen(x):
    """Plain data as something that can be a key (the verdict cache's)."""
    if isinstance(x, dict):
        return ("d",) + tuple((k, _frozen(v)) for k, v in sorted(x.items()))
    if isinstance(x, list):
        return ("l",) + tuple(_frozen(v) for v in x)
    return x


def _copy(x):
    """A deep copy of plain data, so nothing the judge does to its request changes the one kept."""
    if isinstance(x, dict):
        return {k: _copy(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_copy(v) for v in x]
    return x


def answer_schema(request: dict) -> dict:
    """The JSON schema of an answer to this request (for a judge that can hold a model to one): exactly the keys
    read_answer reads, this request's candidates as the only labels of a verdict and, in a request about one listing
    alone, its label as the only one that may be said to hunt one person (LLMMatcher._may_flag), the fixed verdicts, a
    fit in [0, 1], and nothing else. An empty list of labels is left as any string (a schema's list of choices can't be
    empty): read_answer drops whatever comes there, as it checks all of it again whatever the judge did."""
    candidates = [c for c in request.get("candidates", ()) if isinstance(c, str)]
    focus = request.get("focus")
    flaggable = [focus] if not candidates and isinstance(focus, str) else []
    label = lambda labels: {"type": "string", "enum": labels} if labels else {"type": "string"}  # noqa: E731
    verdict = {"type": "string", "enum": list(VERDICTS)}
    pair = {"type": "object", "additionalProperties": False, "required": list(PAIR_KEYS),
            "properties": {"candidate": label(candidates), "focus_wants": verdict,
                           "candidate_wants": verdict, "fit": {"type": "number", "minimum": 0, "maximum": 1}}}
    return {"type": "object", "additionalProperties": False, "required": list(ANSWER_KEYS),
            "properties": {"pairs": {"type": "array", "items": pair},
                           "hunts_one_person": {"type": "array", "items": label(flaggable)}}}


def read_answer(answer, candidates, labels) -> tuple:
    """Read a judge's answer strictly: ({candidate label: (focus_wants, candidate_wants, fit)}, {labels said to hunt
    one particular person}, Counter of what was dropped and why (DROPS)), or None if the answer isn't an object at
    all. Only the keys in ANSWER_KEYS and PAIR_KEYS, only labels of this request (a verdict's candidate among
    `candidates`, a hunt among `labels`), only the fixed verdicts and a number in [0, 1], each of exactly its plain
    type. Nothing else is kept: the label is looked up, the verdict is this code's constant, the fit a new float."""
    if type(answer) is not dict:
        return None
    dropped = Counter()
    dropped["key"] += sum(1 for k in answer if k not in ANSWER_KEYS)
    pairs = answer.get("pairs", [])
    if type(pairs) is not list:
        dropped["pair"] += 1
        pairs = []
    if len(pairs) > 2 * len(candidates) + 8:  # more than any honest answer: the rest isn't read
        dropped["pair"] += len(pairs) - (2 * len(candidates) + 8)
        pairs = pairs[:2 * len(candidates) + 8]
    verdicts = {}
    for item in pairs:
        if type(item) is not dict:
            dropped["pair"] += 1
            continue
        dropped["key"] += sum(1 for k in item if k not in PAIR_KEYS)
        if any(k not in item for k in PAIR_KEYS):
            dropped["pair"] += 1
            continue
        label, fw, cw, fit = (item[k] for k in PAIR_KEYS)
        if type(label) is not str or label not in candidates:
            dropped["label"] += 1
            continue
        if type(fw) is not str or fw not in _VERDICT or type(cw) is not str or cw not in _VERDICT:
            dropped["verdict"] += 1
            continue
        if type(fit) not in (int, float) or not 0 <= fit <= 1:  # NaN and infinities compare false
            dropped["fit"] += 1
            continue
        if label in verdicts:
            dropped["repeat"] += 1
            continue
        verdicts[candidates[candidates.index(label)]] = (_VERDICT[fw], _VERDICT[cw], float(fit))
    hunts = answer.get("hunts_one_person", [])
    if type(hunts) is not list:
        dropped["hunt"] += 1
        hunts = []
    if len(hunts) > 2 * len(labels) + 8:
        dropped["hunt"] += len(hunts) - (2 * len(labels) + 8)
        hunts = hunts[:2 * len(labels) + 8]
    hunting = set()
    for label in hunts:
        if type(label) is str and label in labels:
            hunting.add(labels[labels.index(label)])
        else:
            dropped["hunt"] += 1
    return verdicts, hunting, +dropped


def _finite(x) -> bool:
    """A plain number that is finite as a float (an integer too big for one is not)."""
    try:
        return math.isfinite(float(x))
    except OverflowError:
        return False


def read_vectors(answer, labels, parts: dict) -> tuple:
    """Read an embedder's answer strictly: ({label: {part: unit vector as a tuple of new floats}}, Counter of what was
    dropped and why (DROPS)), or None if the answer isn't an object at all. Only {"vectors": {label: {part:
    [numbers]}}}; only labels of this request, each with exactly the parts asked for it (parts: {label: its part names,
    embed_parts}); each vector a list of 1 to VECTOR_MAX plain finite numbers (never a bool or a string), all of one
    length within the answer, and not all zero. A label with any part out of shape has no vectors. Nothing else is
    kept: a vector becomes this code's own unit vector."""
    if type(answer) is not dict:
        return None
    dropped = Counter()
    dropped["key"] += sum(1 for k in answer if k != "vectors")
    vectors = answer.get("vectors")
    if type(vectors) is not dict:
        dropped["vector"] += 1
        return {}, +dropped
    wanted = set(labels)
    dropped["label"] += sum(1 for k in vectors if not (type(k) is str and k in wanted))
    out, length = {}, None
    for label in labels:
        got = vectors.get(label)
        if got is None:
            continue
        asked = tuple(parts.get(label, ())) if isinstance(parts, dict) else ()
        if type(got) is not dict or set(got) != set(asked) or not asked:
            dropped["vector"] += 1
            continue
        mine, size = {}, length
        for part in asked:
            vec = got[part]
            if type(vec) is not list or not 1 <= len(vec) <= VECTOR_MAX \
                    or not all(type(x) in (int, float) and _finite(x) for x in vec) \
                    or (size is not None and len(vec) != size):
                break
            norm = math.sqrt(sum(float(x) * float(x) for x in vec))
            if not norm or not math.isfinite(norm):
                break
            size = len(vec)
            mine[part] = tuple(float(x) / norm for x in vec)
        if len(mine) != len(asked):
            dropped["vector"] += 1
            continue
        out[label], length = mine, size
    return out, +dropped


def _desc(text: str) -> tuple:
    """A sort key that orders texts (ISO times) newest first."""
    return tuple(-ord(c) for c in text) + (1,)


def _cosine(u, v) -> float:
    """Cosine similarity of two unit vectors of one length (0 for vectors of different lengths)."""
    if len(u) != len(v):
        return 0.0
    return sum(x * y for x, y in zip(u, v))


class LLMMatcher:
    """The Matchmaker (see the module's docstring): the only Matcher.

    judge(request) -> answer: plain data both ways. request = {"focus": label, "candidates": [labels],
    "listings": {label: entry}} (build_entry); answer = {"pairs": [{"candidate", "focus_wants", "candidate_wants",
    "fit"}], "hunts_one_person": [labels]}. It may raise: that request's pairs then wait for a later run. Whether a
    listing seems to hunt one particular person is asked about it alone, in a request with no candidates (a "hunt
    request"), so no other listing's text can shape it; a flag in a request with candidates is dropped and counted. The
    judge's verdicts on a focus listing's pairs are used only once it has been asked about that listing alone, for its
    current version. With no judge, nothing is proposed: every pair the bounds allow waits.

    embedder(request) -> answer: plain data both ways. request = {"listings": {label: entry}} (the same entries the
    judge is sent); answer = {"vectors": {label: {part: [numbers]}}}, one vector for each of the entry's parts
    (embed_parts; read_vectors). Only orders which candidates are judged
    first; it may raise (JudgeWaiting: those listings are ordered without their vectors this run; anything else: board
    order this run). An embedder with a true takes_first attribute is also called with first=True for a request
    holding a focus listing's own entry, so it can ask that request before the others (the request itself is the
    same).

    Kept for the audit and the presenter panel, never sent anywhere from here: payloads (every request sent, exactly
    as sent, at most PAYLOADS_KEPT, older ones counted in payloads_dropped and their pairs of listing ids, nothing
    else, kept in dropped_pairs), labels (each one's labels' listing ids),
    payload_changes (the board change each one was built at; sent_requests() gives all three together, as
    leaks.leak_report reads them), the same for embedding requests (embed_payloads, embed_labels, embed_changes,
    embed_dropped; sent_embeddings()), run_payloads (the last run's requests), last_run (the last run's counts: pairs,
    judgeable, kept, requests, hunt_requests, sent, over_cap, failed and failed_requests, waiting and
    waiting_requests, unanswered, no_judge, embedding (pairs over the cap ordered without a vector still on its way),
    embed_requests, embed_failed,
    vectors_kept, from_judge (proposals), hunting, and dropped by DROPS) and decisions ({pair: how it was decided
    ("judge", "kept", "bounds" (refused by the structured bounds), or waiting: "no_judge", "cap", "failed",
    "waiting", "unanswered", "embedding"; or "hunting" (not asked: its focus listing seems to hunt one person)), the
    judge's verdict, whether it was proposed, and to whom if a close match}), and still_matching (the listings, new or
    changed by their own person and not yet settled, whose "no match yet" the last run couldn't know: a pair that could
    bring them something still waits, beyond what _likeliest_judged allows; _still).

    A judge with a true takes_first attribute is called with first=True for a request holding a listing new or changed
    since it last settled (its question alone, or a pair of it), so it can ask that request before older ones."""

    def __init__(self, judge=None, embedder=None, bounds: Bounds = None, max_pairs_per_run: int = MAX_PAIRS_PER_RUN,
                 max_per_request: int = MAX_PER_REQUEST, embed_batch: int = EMBED_BATCH,
                 payloads_kept=PAYLOADS_KEPT, vectors=None):
        """payloads_kept: requests kept for the audit (judge and embedder each), or None to keep every one (the
        simulation's leak run, so every request sent is audited). vectors: an empty mapping to keep the embedder's
        vectors in, handed in from outside this package (vector_store.CompactVectors keeps them as 32-bit floats);
        a plain dict of tuples without one."""
        self.judge = judge
        self.embedder = embedder
        self.bounds = bounds or Bounds()
        self.max_pairs_per_run = max(0, int(max_pairs_per_run))
        self.max_per_request = max(1, int(max_per_request))
        self.embed_batch = max(1, int(embed_batch))
        self.payloads, self.labels, self.payloads_dropped, self.run_payloads = [], [], 0, []
        self.payload_changes = []  # the board change each kept request was built at (parallel to payloads)
        self.dropped_pairs = set()  # {focus id, candidate id} of every request let go, so R7 still reads every pair
        self.payloads_kept = None if payloads_kept is None else max(1, int(payloads_kept))
        self.embed_payloads, self.embed_labels, self.embed_changes, self.embed_dropped = [], [], [], 0
        self._change = 0  # the board change the current run reads
        self.last_run, self.decisions = {}, {}
        # ((id, entry), (id, entry)) -> (first one's wants, second one's wants, fit, the (id, entry) of every listing
        # in the request it came from): good only while every one of them is on the board unchanged
        self._cache = OrderedDict()  # least recently used first (_remember, _reused)
        self._judged_for = {}  # pair -> the focus listing whose request it was last judged in (_judged)
        self._vectors = {} if vectors is None else vectors  # (id, entry) -> {part: unit vector} (embed_parts)
        self._embed_batches = []  # embedding requests still on their way: each a tuple of (id, (id, entry)) (_embed)
        # The listings whose "no match yet" isn't known after the last run: a pair of theirs still waits on the
        # Matchmaker AI (the complement of _likeliest_judged; their phone says "Still matching").
        self.still_matching = frozenset()
        # listing id -> the listing as it was when a run last left nothing of its own waiting: from then on it isn't
        # still matching until its person changes it, whatever anyone else posts or edits (_match).
        self._settled = {}
        self._asked = {}  # listing id -> its (id, entry) when the judge was asked about it alone, and answered
        self._hunting = {}  # listing id -> its (id, entry) when the judge said it hunts one particular person
        self._secrets = None  # (board, its change, version, Redactor, ids, what the Redactor takes out)
        self._entries = {}  # listing id -> (listing, secrets version, entry, key)
        self._draft_redactors = {}  # what a listing off the board takes out of its own -> its Redactor (ask_pair)
        # A run with publish=False (match): its requests, its run's counts and decisions wait here, kept for nobody,
        # until publish() puts them in the record above (or discard_staged() drops them), so the record the Warden's
        # check and the audit read changes only when the caller says (the demo: with its session lock held).
        self._publish = True
        self._staged = None

    # -- the parts of a run ----------------------------------------------------------------------------------------

    def _redactor(self, board: Marketboard) -> tuple:
        """(version, Redactor, every listing and person id) for the board as it is and has been (every version of
        every listing): rebuilt when the board changes, and its version moves on only when what it takes out does. Kept
        per (the board's origin, its change): a read-only snapshot of a board (Marketboard.snapshot) at one change is
        that board at that change."""
        got = self._secrets
        if got is not None and got[0] is board.origin and got[1] == board.changes:
            return got[2], got[3], got[4]
        always, hidden, ids = set(), set(), set()
        # Every version of every listing, deleted ones too: a first name someone has since changed, and a text they
        # hid in an earlier version, are still theirs.
        for listing in board.history():
            ids.update((listing.person_id, listing.owner, board.person(listing.person_id).id))
            for f in listing.fields:
                if f.key == "first_name":
                    always.update(f.strings())
                if f.visibility == HIDDEN:
                    hidden.update(f.texts())
        always |= ids
        what = (frozenset(always), frozenset(hidden))
        if got is not None and got[5] == what:
            version, redactor = got[2], got[3]
        else:
            version, redactor = (got[2] + 1 if got else 1), Redactor(always, hidden)
            self._entries.clear()
        self._secrets = (board.origin, board.changes, version, redactor, frozenset(ids), what)
        return version, redactor, frozenset(ids)

    def _entry(self, pid: str, listing, view: ShownView, kind, version: int, redactor: Redactor) -> tuple:
        """(entry, key) for one listing, built once per version of it (and of what the redactor takes out)."""
        got = self._entries.get(pid)
        if got is not None and got[0] is listing and got[1] == version:
            return got[2], got[3]
        entry = build_entry(view, kind, redactor)
        key = (pid, _frozen(entry))
        if len(self._entries) > 100_000:
            self._entries.clear()
        self._entries[pid] = (listing, version, entry, key)
        return entry, key

    def _hard(self, run: Reading, a: str, b: str) -> tuple:
        """(a's bounds met exactly, b's, a's with a wide net when a opted in to close matches, b's)."""
        l, v, p = run.listings, run.views, run.parsed
        # Verified people only and holders only are kept out of the pairs already (Bounds.read); asked again here, so
        # a pair they rule out could never reach the judge however it got here.
        if how_they_meet(p[a], v[a], p[b], v[b]) is None or not verified_ok(l, run.verified, a, b) \
                or not held_ok(l, run.holds, a, b):
            return False, False, False, False
        ea, eb = hard_met(p[a], v[a], p[b], v[b]), hard_met(p[b], v[b], p[a], v[a])
        wa = ea or (l[a].notify_close and eb and hard_met(p[a], _wide(l[a]), p[b], v[b]))
        wb = eb or (l[b].notify_close and ea and hard_met(p[b], _wide(l[b]), p[a], v[a]))
        return ea, eb, wa, wb

    @staticmethod
    def _possible(run: Reading, a: str, b: str, hard: tuple) -> bool:
        """Could any verdict make this pair a proposal? Both exactly, or one exactly and the other, opted in to close
        matches, with a wide net."""
        ea, eb, wa, wb = hard
        l = run.listings
        return (ea and eb) or (wa and eb and l[a].notify_close) or (wb and ea and l[b].notify_close)

    def _remember(self, key, verdict) -> None:
        """Keep a verdict, letting the least recently used go first while CACHE_MAX are kept."""
        self._cache.pop(key, None)
        while len(self._cache) >= CACHE_MAX:
            self._cache.popitem(last=False)
        self._cache[key] = verdict

    def _reused(self, key) -> None:
        """A kept verdict counted again: it is now the most recently used."""
        self._cache.move_to_end(key)

    def _labels(self, ids: frozenset, count: int) -> list:
        """count labels for one request, none of them an id on the board."""
        for letter in LABEL_LETTERS:
            labels = [f"{letter}{i}" for i in range(1, count + 1)]
            if not ids.intersection(labels):
                return labels
        n = 0
        while True:  # every short letter is taken: a longer one
            n += 1
            labels = [f"{'c' * (n + 1)}{i}" for i in range(1, count + 1)]
            if not ids.intersection(labels):
                return labels

    @staticmethod
    def _may_flag(labels: list) -> list:
        """The labels a request's answer may say hunt one particular person: only its focus, and only in a request that
        holds it alone (no candidates), so what one listing says can never get another flagged."""
        return labels[:1] if len(labels) == 1 else []

    def _send(self, focus: str, cands: list, entries: dict, ids: frozenset, stats: Counter, dropped: Counter,
              first: bool = False):
        """One request: the focus listing and its candidates, or (no candidates) the focus listing alone, to ask
        whether it seems to hunt one particular person. first: it holds a listing new or changed since it last settled
        (_judged's new), so a judge with takes_first is called with first=True (the request itself is the same).
        Returns ({candidate id: (focus_wants, candidate_wants, fit)},
        {ids said to hunt one particular person}), None if the judge failed or answered nothing readable, or _WAITING
        if its answer isn't there yet."""
        order = [focus, *cands]
        labels = self._labels(ids, len(order))
        to_id = dict(zip(labels, order))
        request = {"focus": labels[0], "candidates": labels[1:],
                   "listings": {label: _copy(entries[pid]) for label, pid in to_id.items()}}
        if self._publish:
            self._keep_request(request, dict(to_id), self._change)
        else:
            self._staged["requests"].append((request, dict(to_id), self._change))
        self.run_payloads.append(request)
        stats["requests" if cands else "hunt_requests"] += 1
        stats["sent"] += len(cands)
        try:
            if first and getattr(self.judge, "takes_first", False):
                answer = self.judge(_copy(request), first=True)
            else:
                answer = self.judge(_copy(request))
        except JudgeWaiting:  # the answer is on its way: these pairs wait for a later run
            stats["waiting_requests"] += 1
            return _WAITING
        except Exception:  # the judge's failure, whatever it is: these pairs wait for a later run
            stats["failed_requests"] += 1
            return None
        read = read_answer(answer, labels[1:], self._may_flag(labels))
        if read is None:
            dropped["answer"] += 1
            stats["failed_requests"] += 1
            return None
        verdicts, hunting, why = read
        dropped.update(why)
        if not cands and type(answer.get("hunts_one_person")) is not list:
            # The question alone has one answer, a list: without it the listing isn't cleared, and its pairs wait.
            if "hunts_one_person" not in answer:
                dropped["hunt"] += 1
            stats["failed_requests"] += 1
            return None
        return {to_id[label]: v for label, v in verdicts.items()}, {to_id[label] for label in hunting}

    def _embed(self, pids: list, entries: dict, keys: dict, ids: frozenset, stats: Counter, dropped: Counter,
               first=()) -> tuple:
        """Vectors for these listings: ({id: {part: unit vector}}, ids whose vectors are still on their way), or
        (None, set()) with no embedder or one that failed this run (then candidates go in board order). Each listing's
        vectors are kept per version of its entry, so only new or changed listings are sent, embed_batch to a request,
        each request labeled like the judge's and kept for the audit (A32).

        first: the focus listings, newest first: their own entries go before every other listing's, in requests of
        their own, asked first (an embedder with takes_first, the demo's queue, puts them at the front of its line), so
        a new listing's own vector is never behind another listing's candidates. A request still on its way is sent
        again exactly as it was while every listing in it is on the board unchanged (so its answer, when it comes, is
        read, and no answer is wasted when what is missing changes); one with a listing that changed or went is let go
        and the others in it go in new requests."""
        if self.embedder is None:
            return None, set()
        current = {pid for pid in entries if pid in keys}
        missing = {pid for pid in pids if keys[pid] not in self._vectors}
        tops = [pid for pid in dict.fromkeys(first) if pid in missing]
        top_set = set(tops)
        batches, placed = [], set()
        for batch in self._embed_batches:  # still on their way: the same requests while every listing is unchanged
            if all(pid in current and keys[pid] == key and key not in self._vectors for pid, key in batch) \
                    and any(pid in missing for pid, _ in batch):
                batches.append([pid for pid, _ in batch])
                placed.update(pid for pid, _ in batch)
        rest = [pid for pid in pids if pid in missing and pid not in top_set and pid not in placed]
        tops = [pid for pid in tops if pid not in placed]
        new = [tops[i:i + self.embed_batch] for i in range(0, len(tops), self.embed_batch)] + \
              [rest[i:i + self.embed_batch] for i in range(0, len(rest), self.embed_batch)]
        batches += new
        rank = {pid: i for i, pid in enumerate(dict.fromkeys(first))}
        # The order they are asked in: each request with a focus listing's own entry first, by its newest one.
        batches.sort(key=lambda b: min((rank[pid] for pid in b if pid in rank), default=len(rank)))
        takes_first = bool(getattr(self.embedder, "takes_first", False))
        pending, still = set(), []
        for part in batches:
            labels = self._labels(ids, len(part))
            to_id = dict(zip(labels, part))
            request = {"listings": {label: _copy(entries[pid]) for label, pid in to_id.items()}}
            if self._publish:
                self._keep_embedding(request, dict(to_id), self._change)
            else:
                self._staged["embeddings"].append((request, dict(to_id), self._change))
            stats["embed_requests"] += 1
            try:
                if takes_first and any(pid in rank for pid in part):
                    answer = self.embedder(_copy(request), first=True)
                else:
                    answer = self.embedder(_copy(request))
            except JudgeWaiting:  # on its way: ordered without these vectors meanwhile (a vector only orders)
                pending.update(part)
                still.append(tuple((pid, keys[pid]) for pid in part))
                continue
            except Exception:  # the embedder's failure: board order this run
                stats["embed_failed"] += 1
                self._embed_batches = still
                return None, set()
            read = read_vectors(answer, labels, {label: tuple(embed_parts(request["listings"][label]))
                                                  for label in labels})
            if read is None:
                dropped["answer"] += 1
                stats["embed_failed"] += 1
                self._embed_batches = still
                return None, set()
            got, why = read
            dropped.update(why)
            if set(got) != set(labels):  # a listing without its vectors: board order this run
                stats["embed_failed"] += 1
                self._embed_batches = still
                return None, set()
            length = len(next(iter(got.values()))["entry"])
            if self._vectors and len(next(iter(self._vectors.values()))["entry"]) != length:
                self._vectors.clear()  # another model's vectors: never compared with these
            if len(self._vectors) + len(got) > VECTORS_KEPT:
                self._vectors.clear()
            for label, vec in got.items():
                self._vectors[keys[to_id[label]]] = vec
        self._embed_batches = still
        stats["vectors_kept"] = len(self._vectors)
        return {pid: self._vectors[keys[pid]] for pid in pids if keys[pid] in self._vectors}, pending

    def _keep_request(self, request: dict, labels: dict, change: int) -> None:
        self.payloads.append(request)
        self.labels.append(labels)
        self.payload_changes.append(change)
        while self.payloads_kept is not None and len(self.payloads) > self.payloads_kept:
            gone, ids = self.payloads[0], self.labels[0]
            self.dropped_pairs.update(frozenset((ids[gone["focus"]], ids[c])) for c in gone["candidates"])
            del self.payloads[0], self.labels[0], self.payload_changes[0]
            self.payloads_dropped += 1

    def _keep_embedding(self, request: dict, labels: dict, change: int) -> None:
        self.embed_payloads.append(request)
        self.embed_labels.append(labels)
        self.embed_changes.append(change)
        while self.payloads_kept is not None and len(self.embed_payloads) > self.payloads_kept:
            del self.embed_payloads[0], self.embed_labels[0], self.embed_changes[0]
            self.embed_dropped += 1

    def publish(self) -> None:
        """A run made with publish=False: its requests (judge and embedder) go into the kept record, in the order they
        were made, and its counts, decisions and requests become the last run's. Nothing staged: nothing changes."""
        staged, self._staged = self._staged, None
        if staged is None:
            return
        for request, labels, change in staged["requests"]:
            self._keep_request(request, labels, change)
        for request, labels, change in staged["embeddings"]:
            self._keep_embedding(request, labels, change)
        if staged["finished"]:
            self.decisions, self.last_run, self.run_payloads = staged["decisions"], staged["last_run"], \
                staged["run_payloads"]
            self.still_matching, self._settled = staged["still_matching"], staged["settled"]

    def discard_staged(self) -> None:
        """A run made with publish=False that is not to count (its board is gone, or it failed): its requests, counts
        and decisions are dropped, never kept or sent."""
        self._staged = None

    def _proposal(self, run: Reading, a: str, b: str, verdict: tuple, hard: tuple):
        """The judge's verdict on a pair (a's wants, b's wants, fit), within the structured bounds, as a Proposal, or
        None. A direction is met if the judge says "match" and the bounds hold exactly; nearly met (a close match, only
        for a listing that opted in) if it says "match" or "close" and they hold with a wide net. Reasons and refs come
        from fixed code (never the only reason: a reason both people show), hidden fields only as the crowd-gated
        bonus; the fit, the judge's own reading of shown content, is the shown score."""
        a_wants, b_wants, fit = verdict
        ea, eb, wa, wb = hard
        l, v, p = run.listings, run.views, run.parsed
        a_met, b_met = a_wants == MATCH and ea, b_wants == MATCH and eb
        a_near = not a_met and a_wants in (MATCH, CLOSE) and wa and l[a].notify_close
        b_near = not b_met and b_wants in (MATCH, CLOSE) and wb and l[b].notify_close
        if a_met and b_met:
            close = ""
        elif a_near and b_met:
            close = a
        elif b_near and a_met:
            close = b
        else:
            return None
        av, bv = v[a], v[b]
        refs = detail_refs(av, bv)
        reasons = reason_fields(p[a].kind, av, bv, how_they_meet(p[a], av, p[b], bv) == ONLINE, refs)
        if not reasons:
            return None  # never the only reason: needs a shown reason
        used, bonus = self.bounds.hidden_part(run, a, b)
        return Proposal(a, b, a_met, b_met, round(fit + bonus, 4), round(fit, 4), FIT_FLOOR, reasons, used, close)

    def _offers(self, run: Reading, a: str, b: str, wants: tuple) -> list:
        """The "also offer" questions for a pair the judge read and that made no proposal: a listing whose wants the
        judge says the other only nearly gives ("close") may be asked whether what the other offers would work for it,
        and one it says the other gives ("no" or "match") is never asked. Every gate is Bounds._offers'."""
        said = dict(zip((a, b), wants))
        near = [pid for pid in asks_first(run.views, a, b) if said[pid] == CLOSE]
        return self.bounds._offers(run, a, b, near) if near else []

    # -- a run -------------------------------------------------------------------------------------------------------

    def match(self, board: Marketboard, focus=None, load=None, known=(), publish: bool = True,
              seen=None) -> MatchResult:
        """focus: only find matches and questions for these listings (against everyone), e.g. the demo's phones.
        load: {listing id: introductions it got in the last 24 hours}, for fair ranking; it only changes the order of
        pairs that already qualify. known: pairs of listing ids already introduced to each other: never read as a pair
        again (not judged, counted, decided or proposed), and each of their listings has a match, so it is not asked
        "include close matches?" or an "also offer" question. Every pair the structured bounds allow is the judge's:
        proposed only on its verdict, and waiting (neither proposed nor refused) until it has one (see the module's
        docstring).
        publish: False to keep this run's requests, counts and decisions staged (nothing goes into the kept record, the
        last run or the decisions) until publish() (or discard_staged()): the demo's run off its session lock, whose
        judge holds every new request until then (demo._OffLock.hold), so a request is in the record before it can
        leave.
        seen: the listings with an introduction their person knows of, for "include close matches?" (Bounds.finish);
        None keeps the rule without it. A stated dating age range is checked exactly, both ways, only after the verdict
        (ages_ok): a pair that fails it alone has waited and been judged like any other, and is dropped like a judge's
        "no"."""
        self._publish, saved = bool(publish), self.run_payloads
        if not publish:
            self._staged = {"requests": [], "embeddings": [], "finished": False}
        try:
            return self._match(board, focus, load, known, seen)
        finally:
            if not self._publish:
                self._staged["run_payloads"], self.run_payloads = self.run_payloads, saved
            self._publish = True

    def _match(self, board: Marketboard, focus, load, known, seen=None) -> MatchResult:
        bounds = self.bounds
        self._change = board.changes
        run = bounds.read(board, focus)
        known = {tuple(sorted(pair)) for pair in known}
        run.pairs = [pair for pair in run.pairs if pair not in known]
        matched = {pid for pair in known for pid in pair}
        stats, dropped, self.run_payloads = Counter(pairs=len(run.pairs)), Counter(), []
        hard = {pair: self._hard(run, *pair) for pair in run.pairs}
        possible = {pair for pair in run.pairs if self._possible(run, *pair, hard[pair])}
        stats["judgeable"] = len(possible)
        verdicts, source, hunting = {}, {}, set()
        if self.judge is not None and possible:
            verdicts, source, hunting = self._judged(board, run, hard, possible, stats, dropped,
                                                     self._unsettled_ids(run))
        candidates, also_offer, decisions, waiting, own_waiting = [], {}, {}, set(), set()
        for pair in run.pairs:
            a, b = pair
            proposal, offers = None, []
            if pair not in possible:
                how = "bounds"
            elif pair in verdicts:
                how = source.get(pair, "judge")
                proposal = self._proposal(run, a, b, verdicts[pair][:3], verdicts[pair][3])
                if proposal is not None and not ages_ok(run, a, b):
                    proposal = None  # a stated age range unmet: dropped after the verdict, never before it
                elif proposal is None and ages_ok(run, a, b):
                    offers = self._offers(run, a, b, verdicts[pair][:2])
            elif self.judge is None:
                how = "no_judge"
                stats["no_judge"] += 1
                waiting.update(pair)
            else:
                how = source.get(pair, "waiting")
                if how != "hunting":
                    waiting.update(pair)
                    own_waiting.update(x for x in pair if self._brings(run, x, pair, hard[pair]))
            if hunting & {a, b}:
                proposal, offers = None, []  # it seems to hunt one particular person: only ever dropped
            if proposal is not None:
                candidates.append(proposal)
                stats["from_judge"] += 1
            for pid, fu in offers:
                if not hunting & {pid, fu.about}:
                    also_offer.setdefault(pid, fu)
            decisions[pair] = {"how": how, "judge": verdicts[pair][:3] if pair in verdicts else None,
                               "proposed": proposal is not None, "close": proposal.close if proposal else ""}
        stats["hunting"] = len(hunting & set(run.listings))
        last_run = {**{k: n for k, n in stats.items()}, "dropped": dict(dropped)}
        # "No match yet" isn't known for a listing until its likeliest pairs are judged (_likeliest_judged): those
        # still waiting aren't asked "include close matches?" (below).
        unsettled = frozenset()
        if self.judge is not None and waiting:
            unsettled = frozenset((waiting - self._likeliest_judged(waiting, verdicts, decisions)) & set(run.listings))
        still, settled = self._still(board, run, unsettled & own_waiting)
        if self._publish:
            self.decisions, self.last_run, self.still_matching, self._settled = decisions, last_run, still, settled
        else:
            self._staged.update(decisions=decisions, last_run=last_run, still_matching=still, settled=settled,
                                finished=True)
        result = bounds.finish(board, run, candidates, also_offer, focus, load, matched, seen)
        if self.judge is None:  # matching can't run: "no match yet" is never known, so nobody is asked to widen
            result = MatchResult(proposals=result.proposals, followups=[
                fu for fu in result.followups if fu.question_id not in ("broaden", "also_offer")])
        elif waiting:  # "no match yet" isn't known until a listing's likeliest pairs are judged (_likeliest_judged)
            result = MatchResult(proposals=result.proposals, followups=[
                fu for fu in result.followups
                if not (fu.question_id == "broaden" and fu.person_id in unsettled)])
        return result

    @staticmethod
    def _brings(run: Reading, x: str, pair: tuple, hard: tuple) -> bool:
        """Could a verdict on this pair bring x something: a match both ways, or a close match to x itself (x opted in,
        with a wide net)? A pair that could only be a close match to the other listing never counts for x: that is
        never news to x (TRUST.md #27)."""
        ea, eb, wa, wb = hard
        if ea and eb:
            return True
        a, b = pair
        return (wa and eb and run.listings[a].notify_close) if x == a else (wb and ea and run.listings[b].notify_close)

    def _unsettled_ids(self, run: Reading) -> frozenset:
        """The listings this run reads that are new or changed by their own person since a run last left nothing of
        theirs waiting (_settled): their requests are asked first, by a judge with takes_first."""
        return frozenset(x for x in run.listings if self._settled.get(x) != run.listings[x])

    def _still(self, board: Marketboard, run: Reading, raw: frozenset) -> tuple:
        """(still_matching, the new _settled) after a run. raw: the listings with a pair waiting on the Matchmaker AI
        before their likeliest were judged, that could bring them something (_brings). A listing is still matching only
        while its own version hasn't yet been through a run that left none of that: once one has, it is settled, and
        stays so until its person changes it, so nothing anyone else posts or edits ever turns it back (its phone never
        tells it a listing fitting its bounds just came). Without a judge nothing settles (no match yet isn't known)."""
        if self.judge is None:
            return frozenset(), self._settled
        still = frozenset(x for x in raw if self._settled.get(x) != run.listings[x])
        settled = {x: l for x, l in self._settled.items() if x in board and x not in run.lists}
        settled.update((x, run.listings[x]) for x in run.lists if x in run.listings and x not in still)
        return still, settled

    def _likeliest_judged(self, waiting: set, verdicts: dict, decisions: dict) -> set:
        """Of the listings with a pair still waiting, those whose likeliest candidates have been judged all the same, so
        "no match yet" holds for them: every pair of theirs still waiting waits only for the run's cap (none is on its
        way, failed or held), and at least one full request's worth of the pairs judged in their own requests
        (max_per_request) has verdicts. Those are judged in their own order, likeliest first (the matching order, or
        board order without vectors), so what waits on the cap is the less likely; a verdict from another listing's
        request, judged in that listing's order, never counts here. A full match found later still reaches them, and
        takes the question away."""
        judged, other = Counter(), set()
        judged_for = self._judged_for
        for pair, how in decisions.items():
            for x in pair:
                if pair in verdicts:
                    if judged_for.get(pair) == x:
                        judged[x] += 1
                elif how["how"] not in ("cap", "bounds", "hunting"):
                    other.add(x)
        return {x for x in waiting if x not in other and judged[x] >= self.max_per_request}

    def _judged(self, board: Marketboard, run: Reading, hard: dict, judgeable: set, stats: Counter,
                dropped: Counter, new=frozenset()) -> tuple:
        """The judge's verdicts for this run: ({pair: (a's wants, b's wants, fit, hard)}, {pair: how it was decided or
        why it waits}, {ids that seem to hunt one particular person}). new: the listings new or changed since they
        last settled (_unsettled_ids): each request holding one, its question alone or a pair of it, is asked first by
        a judge with takes_first, so a new listing's requests never wait behind other listings' older ones."""
        version, redactor, ids = self._redactor(board)
        entries, keys = {}, {}

        def entry_of(pid):
            if pid not in entries:
                entries[pid], keys[pid] = self._entry(pid, run.listings[pid], run.views[pid], run.parsed[pid].kind,
                                                      version, redactor)
            return entries[pid]

        def unchanged(key) -> bool:
            """Is this listing (id, entry) on the board, read in this run, and what the judge saw of it still?"""
            pid = key[0]
            if pid not in run.listings:
                return False
            entry_of(pid)
            return keys[pid] == key

        def pair_of(f, b):
            return (f, b) if f < b else (b, f)

        # One group per focus listing (the first listing, in board order, whose candidates hold the pair).
        groups, assigned = [], set()
        for f, cands in run.lists.items():
            mine = []
            for b in cands:
                pair = pair_of(f, b)
                if pair in judgeable and pair not in assigned:
                    assigned.add(pair)
                    mine.append(b)
            if mine:
                groups.append((f, mine))
        # Which focus listing's request each pair is judged in, and so in whose order (_likeliest_judged).
        self._judged_for = {pair_of(f, b): f for f, mine in groups for b in mine}

        verdicts, source, hunting = {}, {}, set()

        def keep(f, b, f_wants, b_wants, fit):
            pair = pair_of(f, b)
            a_wants, z_wants = (f_wants, b_wants) if pair[0] == f else (b_wants, f_wants)
            verdicts[pair] = (a_wants, z_wants, fit, hard[pair])

        # A verdict kept from before counts only while every listing of the request it came from is unchanged: what
        # the judge said about a pair rests on everything it was shown with it.
        pending = []
        for f, cands in groups:
            entry_of(f)
            left = []
            for b in cands:
                entry_of(b)
                got = self._cache.get((keys[f], keys[b]))
                if got is not None and all(unchanged(k) for k in got[3]):
                    self._reused((keys[f], keys[b]))
                    keep(f, b, *got[:3])
                else:
                    got = self._cache.get((keys[b], keys[f]))
                    if got is not None and all(unchanged(k) for k in got[3]):
                        self._reused((keys[b], keys[f]))
                        keep(f, b, got[1], got[0], got[2])
                    else:
                        left.append(b)
                        continue
                source[pair_of(f, b)] = "kept"
                stats["kept"] += 1
            if left:
                pending.append((f, left))

        # The order each focus listing's candidates are judged in: by how well each side's wants meet the other's
        # offer, less how much each is on the focus listing's own side, from the vectors of what the judge is sent
        # (counterpart_likeness, the likeliest first), with near-copies spread out (counterpart_order), or without
        # vectors, those updated in the last day first, then board order. Never words. A vector only orders, never
        # holds a pair back: a focus listing whose own vectors are still on their way has its candidates in the order
        # without vectors, and a candidate whose vectors are on their way is unscored (after the scored ones), until
        # they come and a later run orders them by them. Each focus listing's own entry is embedded first, the newest
        # first (_embed's first).
        newest = {f: run.listings[f].updated_at or "" for f, _ in pending}
        order = {pid: i for i, pid in enumerate(run.listings)}
        first = sorted((f for f, _ in pending), key=lambda f: (_desc(newest[f]), order[f]))
        left_of = dict(pending)
        needed = list(dict.fromkeys([*first, *(b for f in first for b in left_of[f])]))
        vectors, embedding = self._embed(needed, entries, keys, ids, stats, dropped, first)
        fresh = recently_updated(run.listings[x] for x in needed)
        judged_before = {f: len(cands) for f, cands in groups}
        ready, likeness, unordered = [], {}, set()
        for f, left in pending:
            judged_before[f] -= len(left)
            vf = vectors.get(f) if vectors is not None else None
            if vf is not None:
                for b in left:  # no vector for it (yet): as unlikely as the least likely scored candidate, no lower
                    likeness[(f, b)] = counterpart_likeness(vf, vectors[b]) if b in vectors else UNSCORED
                left.sort(key=lambda b: (-likeness[(f, b)], order[b]))
                left = counterpart_order(left, {b: likeness[(f, b)] for b in left}, vectors, self.max_per_request)
            else:
                unordered.add(f)
                left.sort(key=lambda b: (b not in fresh, order[b]))
            if left:
                ready.append((f, left))

        # The run's cap, spent on the likeliest pairs first across every focus listing: round after round, the focus
        # listings whose next candidate (in counterpart_order) is the likeliest (by its counterpart_likeness, not the
        # variety order's own score; a focus listing without its own vectors, before those with them, by the order
        # without vectors: the fewest pairs judged so far, then the newest) each take up to `share` of their next-best
        # candidates, until the cap is reached, so every focus listing gets its top few before any gets more. The rest
        # wait for a later run (on the cap, or, where a vector is still on its way, on it: "embedding").
        share = min(self.max_per_request, max(MIN_SHARE, self.max_pairs_per_run // max(1, len(ready))))
        taken, budget = {f: 0 for f, _ in ready}, self.max_pairs_per_run

        def turn(item):
            f, left = item
            if f not in unordered:
                return (1, -likeness[(f, left[taken[f]])], "", order[f])
            return (0, judged_before[f] + taken[f], _desc(newest[f]), order[f])
        while budget > 0:
            round_ = sorted((item for item in ready if taken[item[0]] < len(item[1])), key=turn)
            if not round_:
                break
            for f, left in round_:
                if budget <= 0:
                    break
                n = min(share, budget, len(left) - taken[f])
                taken[f] += n
                budget -= n
        chosen = {}
        for f, left in ready:
            mine = left[:taken[f]]
            if mine:
                chosen[f] = [mine[i:i + self.max_per_request] for i in range(0, len(mine), self.max_per_request)]
            for b in left[taken[f]:]:
                if f in embedding or b in embedding:  # ordered without a vector still on its way: not yet the likeliest
                    source[pair_of(f, b)] = "embedding"
                    stats["embedding"] += 1
                else:
                    source[pair_of(f, b)] = "cap"
                    stats["over_cap"] += 1

        # Each focus listing is asked about alone once per version of it, before its pairs' verdicts count: those with
        # pairs chosen this run now, the others when they have some.
        alone = {}
        for f, _ in groups:
            alone[f] = "asked" if self._asked.get(f) == keys[f] else "later"
        # Those whose pairs are chosen this run: each focus listing with a request, and each candidate that is a
        # listing this run matches too (its own verdicts count only once it has been asked about alone as well).
        to_ask = list(dict.fromkeys([f for f in chosen] + [
            b for parts in chosen.values() for part in parts for b in part if b in run.lists]))
        for x in to_ask:
            if self._asked.get(x) == keys[x]:
                alone[x] = "asked"
                continue
            got = self._send(x, [], entries, ids, stats, dropped, first=x in new)
            if got is _WAITING:
                alone[x] = "waiting"
            elif got is None:
                alone[x] = "failed"
            else:
                alone[x] = "asked"
                self._asked[x] = keys[x]
                if x in got[1]:
                    self._hunting[x] = keys[x]
                else:
                    self._hunting.pop(x, None)

        def unready(x):
            """Why a pair of x can't be sent yet: its own question alone is on its way or failed, else None."""
            return alone.get(x) if alone.get(x) in ("waiting", "failed") else None

        for f, parts in chosen.items():
            if self._hunting.get(f) == keys[f]:
                for part in parts:  # it seems to hunt one particular person: its pairs go, so they aren't asked about
                    for b in part:
                        source[pair_of(f, b)] = "hunting"
                continue
            for part in parts:
                # A pair is sent only once its focus listing, and each candidate this run matches too, has been asked
                # about alone: else its verdict couldn't count yet, so it waits unsent (nothing is paid for it).
                held = [b for b in part if unready(f) or unready(b)]
                for b in held:
                    why = unready(f) or unready(b)
                    source[pair_of(f, b)] = why
                    stats[why] += 1
                part = [b for b in part if b not in held]
                if not part:
                    continue
                got = self._send(f, part, entries, ids, stats, dropped, first=bool(new.intersection([f, *part])))
                if got is _WAITING:
                    for b in part:
                        source[pair_of(f, b)] = "waiting"
                    stats["waiting"] += len(part)
                    continue
                if got is None:
                    for b in part:
                        source[pair_of(f, b)] = "failed"
                    stats["failed"] += len(part)
                    continue
                answered, flagged = got
                for pid in flagged:  # (none: a request with candidates may flag nobody, _may_flag)
                    self._hunting[pid] = keys[pid]
                group = (keys[f], *(keys[b] for b in part))
                for b in part:
                    pair = pair_of(f, b)
                    if b not in answered:
                        source[pair] = "unanswered"
                        stats["unanswered"] += 1
                        continue
                    f_wants, b_wants, fit = answered[b]
                    self._remember((keys[f], keys[b]), (f_wants, b_wants, fit, group))
                    keep(f, b, f_wants, b_wants, fit)
                    source[pair] = "judge"

        # The judge's verdict on a pair counts only once its focus listing has been asked about alone (else it waits),
        # and never while the other listing's own answer is on its way or failed.
        focus_of = {pair_of(f, b): f for f, cands in groups for b in cands}
        for pair in list(verdicts):
            states = {alone.get(x, "asked") for x in pair if x == focus_of[pair] or alone.get(x) != "later"}
            why = next((st for st in ("waiting", "failed", "later") if st in states), None)
            if why is not None:
                del verdicts[pair]
                source[pair] = "cap" if why == "later" else why
                stats["over_cap" if why == "later" else why] += 1

        # A listing the judge said hunts one particular person stays so until it changes.
        for pid, key in list(self._hunting.items()):
            if pid not in run.listings:
                continue
            if keys.get(pid, None) is None:
                entry_of(pid)
            if keys[pid] == key:
                hunting.add(pid)
            else:
                del self._hunting[pid]
        return verdicts, source, hunting

    def sent_requests(self) -> list:
        """Every kept request, for the independent audit (leaks.leak_report's judge_requests): {"request": exactly as
        sent, "labels": {label: listing id}, "board_change": the board change it was built at}. A label for a listing
        that wasn't on the board (ask_pair) is checked by the audit against the session's own record of the would-be
        listings, never against anything kept here."""
        return [{"request": request, "labels": dict(labels), "board_change": change}
                for request, labels, change in zip(self.payloads, self.labels, self.payload_changes)]

    # -- one pair of a listing that may not be on the board: an opportunity (your_info.ai_pair) ------------------------

    def ask_pair(self, board: Marketboard, listing, other_id: str):
        """The judge's verdict on one listing (on the board or not: an opportunity's would-be listing) and one listing
        on the board: (focus_wants, candidate_wants, fit) for (listing, other), "waiting" if its answer is on its way,
        or None (no judge, the judge failed or left it out, or the other listing seems to hunt one particular person).
        One request like any other, kept and audited (A8). A listing off the board goes only if the session registered
        it with the Warden first (Warden.expect_draft, your_info.ai_pair): its own first name, ids and hidden texts are
        taken out like everyone's, and so is every hidden text of anyone on the board wherever it stands in it (it has
        no shown text on the board to excuse one). A verdict is kept while both listings are as they were, and only one judged
        with these two alone: one from a bigger request rests on its other listings too."""
        if self.judge is None or other_id not in board or not board.listing(other_id).active:
            return None
        self._change = board.changes
        version, redactor, ids = self._redactor(board)
        other = board.listing(other_id)
        off_board = not (listing.person_id in board and board.listing(listing.person_id) is listing)
        if off_board:
            # Its own first name, ids and hidden texts are taken out too, after everything the board's redactor takes
            # out (a small redactor of its own, kept per what it takes out).
            names = {s for f in listing.fields if f.key == "first_name" for s in f.strings()}
            secret = {t for f in listing.fields if f.visibility == HIDDEN for t in f.texts()}
            what = (frozenset(names | {listing.person_id, listing.owner}), frozenset(secret))
            extra = self._draft_redactors.get(what)
            if extra is None:
                if len(self._draft_redactors) > 1_000:
                    self._draft_redactors.clear()
                extra = self._draft_redactors[what] = Redactor(*what)
            redactor = _Both(redactor, extra)
            ids = ids | {listing.person_id, listing.owner}
        entries = {}
        for pid, l in ((listing.person_id, listing), (other_id, other)):
            view = ShownView(l)
            entries[pid] = build_entry(view, understood(view).kind, redactor, keep_own=not (off_board and l is listing))
        key = ((listing.person_id, _frozen(entries[listing.person_id])), (other_id, _frozen(entries[other_id])))
        if self._hunting.get(other_id) == (other_id, _frozen(entries[other_id])):
            return None
        got = self._cache.get(key)
        if got is not None and set(got[3]) <= set(key):  # only a verdict judged with these two listings alone
            self._reused(key)
            return got[:3]
        stats, dropped = Counter(), Counter()
        sent = self._send(listing.person_id, [other_id], entries, ids, stats, dropped)
        if sent is _WAITING:
            return "waiting"
        if sent is None or other_id not in sent[0]:
            return None
        self._remember(key, (*sent[0][other_id], key))
        return sent[0][other_id]

    def proposal_for(self, board: Marketboard, person, listing, other_id: str, verdict: tuple):
        """The Proposal the structured bounds and this verdict (listing's wants, other's wants, fit) make for one
        listing off the board and one on it, read on a scratch board holding just the two (nothing here is sent
        anywhere), or None: a match both ways only, never a close one."""
        scratch = Marketboard()
        scratch.put(board.person(other_id), board.listing(other_id))
        scratch.put(person, listing)
        run = self.bounds.read(scratch, focus={listing.person_id})
        pair = tuple(sorted((listing.person_id, other_id)))
        if pair not in run.pairs:
            return None
        hard = self._hard(run, *pair)
        a_wants, b_wants, fit = verdict
        if pair[0] != listing.person_id:
            a_wants, b_wants = b_wants, a_wants
        proposal = self._proposal(run, *pair, (a_wants, b_wants, fit), hard)
        if proposal is not None and not ages_ok(run, *pair):
            return None  # a stated dating age range, exactly, after the verdict (TRUST.md #172)
        return proposal if proposal is not None and not proposal.close else None

    def sent_embeddings(self) -> list:
        """Every kept embedding request, for the independent audit (leaks.leak_report's embed_requests, A32), in the
        same shape as sent_requests."""
        return [{"request": request, "labels": dict(labels), "board_change": change}
                for request, labels, change in zip(self.embed_payloads, self.embed_labels, self.embed_changes)]

    def vector_of(self, board: Marketboard, pid: str):
        """The kept unit vector of a listing's whole entry as it is now on the board, or None (ordering only:
        opportunities)."""
        if pid not in board or not board.listing(pid).active:
            return None
        version, redactor, _ = self._redactor(board)
        listing = board.listing(pid)
        view = ShownView(listing)
        key = self._entry(pid, listing, view, understood(view).kind, version, redactor)[1]
        return (self._vectors.get(key) or {}).get("entry")

    # -- for the quality measure -------------------------------------------------------------------------------------

    def ask(self, board: Marketboard, focus: str, candidates: list) -> tuple:
        """The judge's own verdicts on any pairs, without the bounds or a proposal: ({candidate id: (focus_wants,
        candidate_wants, fit)}, set(): a request with candidates never flags anyone, see _may_flag), or None if the
        judge failed. The same request, the same strict reading, and the request is kept like every other. For
        measuring the Matchmaker AI against synthetic ground truth (tools/compare_judges.py), never for matching."""
        self._change = board.changes
        version, redactor, ids = self._redactor(board)
        entries = {}
        for pid in [focus, *candidates]:
            listing = board.listing(pid)
            view = ShownView(listing)
            entries[pid] = self._entry(pid, listing, view, understood(view).kind, version, redactor)[0]
        stats, dropped = Counter(), Counter()
        self.run_payloads = []
        got = self._send(focus, list(candidates), entries, ids, stats, dropped)
        self.last_run = {**{k: n for k, n in stats.items()}, "dropped": dict(dropped)}
        return None if got is _WAITING else got

    def embed(self, board: Marketboard, pids: list) -> dict:
        """The embedder's vectors for these listings ({id: {part: unit vector}}; those it gave none are left out),
        through the same requests, kept and audited like every other. For the quality measure
        (tools/compare_judges.py)."""
        self._change = board.changes
        version, redactor, ids = self._redactor(board)
        entries, keys = {}, {}
        for pid in pids:
            listing = board.listing(pid)
            view = ShownView(listing)
            entries[pid], keys[pid] = self._entry(pid, listing, view, understood(view).kind, version, redactor)
        stats, dropped = Counter(), Counter()
        vectors, _ = self._embed(list(pids), entries, keys, ids, stats, dropped)
        return vectors or {}
