"""The structured bounds of matching (SPEC §3, §5, §6, §8.3). OPEN SOURCE.

Open source, and still treated as hostile: it needs no trust, because it can only hand the Warden the objects defined in
contract.py, and the Warden re-checks every one.

Matching is the Matchmaker AI's (hybrid.LLMMatcher, the only Matcher): whether what one listing looks for is what the
other offers, what its topics, open details and description mean, a match or only a close one, and how well two
listings fit are its verdicts, made on shown content only. This file holds only what is structured and never about
meaning, so no pair is ever proposed or refused here by words:

  1. What a listing is for (understood): its shown kind of match, and for dating the shown genders and ages it wants
     (no age range shown: one age band either side of its own, intent.default_age_range). A listing that shows its
     "looking for" and "you are" phrases and no kind is "other"; one that shows neither and no kind isn't matched until
     its agent records what it is for. Its description is never read here: the Matchmaker AI reads it.
  2. Narrowing (narrow.py): how they meet (in person, online), where (travel distance), and the same kind of match.
     Every listing passing them is a candidate; which ones the Matchmaker AI reads first is ordered by embeddings of
     the same entries it is sent (hybrid.py), never by words here.
  3. The hard bounds of a pair (hard_met): the same kind; for dating, the other's shown gender and age band in what is
     wanted (_dating_met: with a range stated, could anyone in the band meet it exactly; the exact age each person turns
     this year, Person.age_years, is applied both ways only after the Matchmaker AI's verdict, ages_ok, SPEC §5); and a wish on a step scale (details_hard) only where both sides use the identical declared
     scale and the person marked it required or their listing strict. Never one person's two listings, verified people
     only (verified_ok) and holders only (held_ok), both ways.
  4. Never the only reason: a proposal needs a reason both people show (reason_fields: where they can meet, the open
     details schema.detail_reasons gives, their phrases); the Matchmaker AI's verdict, made on shown content alone, is
     what makes the pair.
  5. Hidden fields may only raise the score, and only values that at least k other people share (hidden_overlap).
  6. Pick the best pairs, at most `max_per_person` each, fairly: a little lower for a listing that already had
     introductions in the last day, a little higher for one updated in the last day. Ranking only: no pair skips a
     check above (TRUST.md #32).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from ..schema import (AGE_BANDS, FOLLOWUP_MENU, FREE_TEXT_MAX, GENDERS, HIDDEN, K_CROWD, MATCH_KINDS, STRICT_EXACTNESS,
                      Listing, age_bands_for, age_span, ages_meet, band_could_meet, canonical, comparable,
                      detail_reasons, open_on, satisfies, says_nothing, split_key, unnamed_detail)
from .contract import FollowUp, MatchResult, Matcher, Proposal  # noqa: F401 (re-exported)
from .intent import ParsedIntent, default_age_range
from .marketboard import Marketboard
from .narrow import ShownView, how_they_meet, shortlists, within_reach

# A close match is judged as if its person had cast a wide net.
CLOSE_EXACTNESS = 0.2
# A wide net (exactness under 0.5) also accepts a step next to the ones it asked for, on the identical scale
# (schema.satisfies widens only there).
WIDE_NET_STEPS = 1


def asks_first(views: dict, a: str, b: str) -> list:
    """Who of two listings is asked an "also offer" question first, by fixed rules whatever they are about: the one
    that asked more exactly, then the first in board order (a < b). Nothing about what either says decides it."""
    return sorted((a, b), key=lambda pid: (-views[pid].exactness, pid))


def about(view) -> list:
    """What someone shows about themselves beyond their phrases: the values of their shown "me" and "both" details
    (never a wish about the other person, and "any" is no value of its own)."""
    return list(view.own_values())


def has_phrases(view) -> bool:
    return view.get("seeking") is not None and view.get("offering") is not None


def understood(view: ShownView) -> ParsedIntent:
    """What a listing is for, as matching reads it, from its shown structured fields alone: the shown "kind" if it is
    one of MATCH_KINDS, else "other" when it shows both phrases, else None (not matched until its agent records it);
    for dating the shown "wants_gender" (none shown: nobody is wanted yet) and "wants_age" (none: the default range,
    asked about). Never its description or headline's words."""
    kind = view.get("kind")
    if kind not in MATCH_KINDS:
        kind = "other" if has_phrases(view) else None
    if kind != "dating":
        return ParsedIntent(kind)
    genders = view.get("wants_gender")
    if isinstance(genders, str):
        genders = (genders,)
    seeking = tuple(sorted(set(genders))) if isinstance(genders, (tuple, list)) and genders \
        and set(genders) <= set(GENDERS) else ()
    span = age_span(view.get("wants_age"))
    return ParsedIntent("dating", seeking=seeking, age_range=age_bands_for(*span) if span else None,
                        age_years=span)


def _dating_met(ap: ParsedIntent, av: ShownView, bv: ShownView) -> bool:
    """Dating's own rules on shown data: B's shown gender is one A wants, and B's shown age band could meet A's stated
    range (schema.band_could_meet: someone in it could, exactly, with no slack: neither a wide net nor a close match
    widens a stated range), or with no range stated is within one band either side of A's own. Which pairs are judged
    never depends on anyone's hidden age: the exact age is checked only after the verdict (ages_ok)."""
    gender, band = bv.get("gender"), bv.get("age_band")
    # Someone open to anyone doesn't need to know your gender; anyone else needs it shown (a hidden
    # gender never decides a match, so it can't count for them).
    anyone = set(GENDERS) <= set(ap.seeking)
    if band not in AGE_BANDS or not (anyone or gender in ap.seeking):
        return False
    if ap.age_years is not None:
        return band_could_meet(ap.age_years, band)
    # No age range said: not a strict preference (as with any detail they didn't say), so one age band
    # either side of their own shown band (default_age_range in intent.py).
    lo, hi = default_age_range(av.get("age_band"))
    slack = 1 if av.exactness < 0.5 else 0
    return lo - slack <= AGE_BANDS.index(band) <= hi + slack


def ages_ok(run: "Reading", a: str, b: str) -> bool:
    """A stated dating age range, both ways, exactly (SPEC §5, TRUST.md #171): for each of the two that is dating and
    states a range, the other's age this year (run.ages, Person.age_years from the board) must meet it by
    schema.ages_meet, which fails a hidden or missing shown age band before it reads the age. Applied only after the
    Matchmaker AI's verdict, to a pair that would otherwise be proposed (hybrid.LLMMatcher.match, proposal_for), never
    before: which pairs wait, are judged or are asked about never depends on a hidden age, and the age never enters a
    score, an order or a request."""
    for x, y in ((a, b), (b, a)):
        p = run.parsed[x]
        if p.kind == "dating" and p.age_years is not None \
                and not ages_meet(p.age_years, run.ages.get(y), run.views[y].get("age_band")):
            return False
    return True


def details_hard(av: ShownView, bv: ShownView) -> bool:
    """The only part of A's shown wishes code decides: a wish on a step scale (compare "steps") that A marked required,
    or that a strict listing holds, where B shows its own detail of that name on the identical declared scale
    (schema.comparable). B's step must be one A wished for (schema.satisfies; a wide net one step either side). A wish
    that says nothing, and one about the request itself ("both") that B is open on (schema.open_on), is always met.
    Every other wish (one on values, one only "ideally" wished, one B has no detail on the same scale for) is about
    meaning and is the Matchmaker AI's to read. Shown fields only."""
    strict = av.exactness >= STRICT_EXACTNESS
    unnamed = None
    for want in av.wishes():
        if want.compare != "steps" or says_nothing(want) or not (want.required or strict):
            continue
        theirs = bv.own(want.name)
        if want.about == "both":
            if unnamed is None:
                unnamed = unnamed_detail(av.fields, bv.fields)
            if open_on(want, theirs, unnamed):
                continue
        if theirs is None or theirs.compare != "steps" or not comparable(want, theirs, strict) \
                or [canonical(s) for s in theirs.steps] != [canonical(s) for s in want.steps]:
            continue  # not one declared scale: the Matchmaker AI's to read
        if not satisfies(want, theirs, WIDE_NET_STEPS if av.exactness < 0.5 else 0):
            return False
    return True


def hard_met(ap: ParsedIntent, av: ShownView, bp: ParsedIntent, bv: ShownView) -> bool:
    """A's structured bounds on B: the same kind of match, for dating B's shown gender and age band in what A wants
    (_dating_met), and A's step-scale wishes as details_hard reads them. Whether B gives what A wants is the
    Matchmaker AI's verdict."""
    if ap.kind is None or ap.kind != bp.kind:
        return False
    if ap.kind == "dating" and not _dating_met(ap, av, bv):
        return False
    return details_hard(av, bv)


def detail_refs(av: ShownView, bv: ShownView) -> tuple:
    """The open details two listings have in common, as the reason refs the Warden works out itself
    (schema.detail_reasons, from both people's shown details; strict if either listing is)."""
    return detail_reasons(av.fields, bv.fields, max(av.exactness, bv.exactness) >= STRICT_EXACTNESS)


def reason_fields(kind: str, av: ShownView, bv: ShownView, online: bool = False, refs=None) -> tuple:
    """What genuinely connects two people, shown by both: where they can meet, the open details they
    have in common (refs, exactly detail_refs: the Warden accepts no subset), and for anything but
    dating their phrases. `online`: they meet online, so if they aren't near each other, how they
    meet is the reason ("format")."""
    keys = []
    place = within_reach(av, bv)
    if place:
        keys.append(place)
    elif online and av.get("format") is not None and bv.get("format") is not None:
        keys.append("format")
    keys += detail_refs(av, bv) if refs is None else refs
    if kind != "dating" and has_phrases(av) and has_phrases(bv):
        keys += ["seeking", "offering"]
        if av.get("headline") is not None and bv.get("headline") is not None:
            keys.append("headline")  # the reason says who they are in their own words
    return tuple(keys)


# Fair ranking (step 6). Small next to the differences between good and poor matches, so they only
# break near-ties: a listing introduced to many people today gives way to one nobody has seen yet,
# and a listing someone just updated is looked at first.
LOAD_PENALTY = 0.01  # per introduction either listing had in the last 24 hours
FRESH_BOOST = 0.02  # per listing updated within a day of the newest update on the board

_STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?")


def _minutes(stamp):
    """Minutes since 1970 for an ISO time ("2026-10-12T09:00:00Z"; treated as UTC), or None. Plain
    arithmetic: matching has no clock and needs none."""
    m = _STAMP.match(str(stamp or ""))
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x or 0) for x in m.groups())
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    y -= mo <= 2  # days from the civil calendar (March-based years)
    era, yoe = divmod(y, 400)
    doy = (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + d - 1
    days = era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468
    return days * 1440 + h * 60 + mi + s / 60


_TIMES: dict = {}  # time text -> minutes (most listings share a few update times)


def recently_updated(listings) -> set:
    """Listings updated within a day of the newest update on the board (no wall clock)."""
    times = {}
    for l in listings:
        stamp = str(l.updated_at)
        t = _TIMES.get(stamp, _TIMES)
        if t is _TIMES:
            if len(_TIMES) > 100_000:
                _TIMES.clear()
            t = _TIMES[stamp] = _minutes(stamp)
        times[l.person_id] = t
    known = [t for t in times.values() if t is not None]
    if not known:
        return set()
    newest = max(known)
    return {pid for pid, t in times.items() if t is not None and newest - t < 24 * 60}


def _after_yes(listing: Listing, other: ShownView) -> ShownView:
    """How a listing would read after its person says yes to "Would that work for you?" about the
    other listing: what the other looks for joins what it offers, and what the other is joins what it
    looks for (as the person's agent writes it, agent.also_offer). Only its phrases change: none of
    its details, so a wish it shows still has to be met."""
    add = {"offering": other.get("seeking"), "seeking": other.get("offering")}
    fields = []
    for f in listing.fields:
        extra = add.get(f.key)
        both = f"{f.value} or {extra}"
        if isinstance(extra, str) and extra.lower() not in str(f.value).lower() and len(both) <= FREE_TEXT_MAX:
            f = replace(f, value=both)
        fields.append(f)
    return ShownView(replace(listing, fields=tuple(fields)))


@dataclass
class Reading:
    """One run's reading of the board (Bounds.read): the active listings, their shown views and what each is for, the
    age-range questions, each focus listing's candidates, the pairs (sorted, a < b, never one person's two listings)
    and the crowd counts. Internal to matching."""
    listings: dict
    views: dict
    parsed: dict
    followups: list
    lists: dict
    pairs: list
    crowd: object
    # Listing id -> whether its person's account passed the ID check (Person.verified), for verified_ok.
    verified: dict = field(default_factory=dict)
    # Listing id -> the tokens of the badges its person holds now (Person.held), for held_ok.
    holds: dict = field(default_factory=dict)
    # Listing id -> the age its person turns this year (Person.age_years), for ages_ok only: never in a request, a
    # view, a score or an order.
    ages: dict = field(default_factory=dict)


def held_ok(listings: dict, holds: dict, a: str, b: str) -> bool:
    """Holders only (SPEC §5), both ways: a listing that asks for a badge (Listing.holders_only, an opaque token) pairs
    only while its own person holds it and with a listing whose person holds it too (holds: listing id -> the tokens
    its person holds, plain data from the board). Either side's requirement unmet, and the pair is never decided,
    judged, asked about or proposed. A fixed rule; the Warden checks it again at every exit, with the crowd of settled
    holders a holders-only listing needs before it meets anyone new."""
    for x, y in ((a, b), (b, a)):
        token = listings[x].holders_only
        if token and not (token in holds.get(x, ()) and token in holds.get(y, ())):
            return False
    return True


def verified_ok(listings: dict, verified: dict, a: str, b: str) -> bool:
    """Verified people only (SPEC §5), both ways: a listing that asks for it pairs only with a listing whose person is
    verified (verified: listing id -> Person.verified, plain data from the board). Either side's choice unmet, and the
    pair is never decided, judged, asked about or proposed. A fixed rule; the Warden checks it again at every exit."""
    return all(not listings[x].verified_only or verified.get(y) is True for x, y in ((a, b), (b, a)))


class Bounds:
    """The structured part of a run that the Matchmaker AI's hybrid (hybrid.LLMMatcher) builds on: reading the board
    (read), the crowd-gated hidden bonus (hidden_part), the "also offer" gates (_offers) and picking (finish). It has no
    match(): nothing here can propose a pair without the Matchmaker AI's verdict."""

    def __init__(self, k_crowd: int = K_CROWD, max_per_person: int = 3, hidden_bonus: float = 0.04,
                 hidden_cap: float = 0.12):
        self.k_crowd = k_crowd
        self.max_per_person = max_per_person
        self.hidden_bonus = hidden_bonus
        self.hidden_cap = hidden_cap

    def hidden_overlap(self, a: Listing, b: Listing, crowd) -> tuple:
        """Keys both listings have, hidden on at least one, where they share a value (compared
        canonically) that k other people have too: crowd counts different people per (key, canonical
        value) (Marketboard.value_counts), and the pair themselves are two of them. Never a wish about
        the other person ("them"). This is the only place the Matchmaker reads hidden values."""
        used = []
        for fa in a.fields:
            fb = b.get(fa.key)
            if fb is None or split_key(fa.key)[0] == "them" or HIDDEN not in (fa.visibility, fb.visibility):
                continue
            shared = {canonical(v) for v in fa.strings()} & {canonical(v) for v in fb.strings()}
            if any(crowd[(fa.key, s)] >= self.k_crowd + 2 for s in shared):
                used.append(fa.key)
        return tuple(sorted(used))

    def read(self, board: Marketboard, focus=None) -> "Reading":
        """What each active listing is for, read from its shown structured fields, its candidates (every listing of
        the same kind it could meet: narrow.shortlists), and the pairs (never two listings of one person, verified
        people only and holders only both ways), with the age-range questions to ask."""
        listings = {l.person_id: l for l in board.listings() if l.active}  # paused listings aren't matched
        views = {pid: ShownView(l) for pid, l in listings.items()}
        parsed = {pid: understood(views[pid]) for pid in listings}

        followups = []
        for pid, p in parsed.items():
            if focus is not None and pid not in focus:
                continue
            if not listings[pid].notify_questions:
                continue  # only people who opted in are asked questions
            if p.kind == "dating" and p.age_range is None:
                followups.append(FollowUp(pid, "age_range"))  # to narrow the default (one band either side)

        lists = shortlists(parsed, views, focus)
        verified = {pid: board.person(pid).verified is True for pid in listings}
        holds = {pid: board.person(pid).held_tokens() for pid in listings}
        pairs = {tuple(sorted((a, b))) for a, cands in lists.items() for b in cands
                 if listings[a].owner != listings[b].owner and verified_ok(listings, verified, a, b)
                 and held_ok(listings, holds, a, b)}
        ages = {pid: board.person(pid).age_years for pid in listings}
        return Reading(listings, views, parsed, followups, lists, sorted(pairs), board.value_counts(), verified, holds,
                       ages)

    def hidden_part(self, run: "Reading", a: str, b: str) -> tuple:
        """The hidden fields that raise a pair's score (hidden_overlap, crowd-gated) and the bonus they give."""
        used = self.hidden_overlap(run.listings[a], run.listings[b], run.crowd)
        return used, min(self.hidden_cap, self.hidden_bonus * len(used))

    def _offers(self, run: "Reading", a: str, b: str, near) -> list:
        """The "also offer" questions for a pair the Matchmaker AI read: `near`, the listings whose wants it says the
        other only nearly gives ("close"), in the order to ask them. One person is asked at a time ("Someone is
        offering oil painting lessons. Would that work for you?"); the other only if they say no. A yes makes the
        match. Each question needs the asked person's opt-in to questions and the other's to close matches (their
        headline is quoted, never who they are), both to show their phrases (the question quotes one), a way to
        meet, and a yes that would make a match both ways: a yes adds what the other looks for to what the asked
        person offers and what the other offers to what they look for (_after_yes), so what is left is that the
        structured bounds hold both ways after it (a wish either of them shows must already hold)."""
        listings, views, parsed = run.listings, run.views, run.parsed
        if not near or "dating" in (parsed[a].kind, parsed[b].kind):
            return []  # never between dating listings: a question would tell an age fit without an introduction
        av_, bv_ = views[a], views[b]
        la, lb = listings[a], listings[b]
        possible = (la.notify_questions and lb.notify_close) or (lb.notify_questions and la.notify_close)
        if not (possible and has_phrases(av_) and has_phrases(bv_) and how_they_meet(parsed[a], av_, parsed[b], bv_)):
            return []
        other_of = {a: b, b: a}
        allowed = [p for p in near if listings[p].notify_questions
                   and listings[other_of[p]].notify_close
                   and self._yes_would_match(p, other_of[p], listings, views, parsed)]
        if not allowed:
            return []
        first = allowed[0]
        other = other_of[first]
        offers = [(first, FollowUp(first, "also_offer", about=other))]
        if len(allowed) > 1:
            offers.append((other, FollowUp(other, "also_offer", about=first, after=first)))
        return offers

    def finish(self, board: Marketboard, run: "Reading", candidates: list, also_offer: dict, focus=None,
               load=None, matched=(), seen=None) -> MatchResult:
        """Step 6 and the questions: the best pairs among the candidates (every one already passed every check
        above, with the Matchmaker AI's verdict), and the questions to ask (age range, "also offer", and "include close matches?").
        matched: listings that already have a match from an earlier run (introduced, so no longer a candidate).
        seen: the listings with an introduction their person knows of (the demo passes them), or None. Given,
        "include close matches?" is withheld only from those: a pair the Matchmaker AI approved that was capped, held
        back, or went one way to the other person looks exactly like "no match yet", so the question never tells that
        someone passed a stated age range (TRUST.md #171). None (the simulation and tests): any candidate or earlier
        match withholds it, as before."""
        listings, followups = run.listings, list(run.followups)
        has_match = {pid for p in candidates for pid in (p.person_a, p.person_b)} | set(matched)
        for pid, fu in sorted(also_offer.items()):
            if pid not in has_match and fu.about not in has_match:
                followups.append(fu)
        no_question = has_match if seen is None else set(seen)
        # No match yet and close matches off: ask whether to include them (the Warden asks only once).
        # A yes turns on close matches only; questions keep their own choice. Close matches already look a little wider.
        for pid in sorted(listings):
            if focus is not None and pid not in focus:
                continue
            if not listings[pid].notify_close and pid not in no_question and pid not in also_offer:
                followups.append(FollowUp(pid, "broaden"))

        # Exact matches first; a close match only fills a spare slot, at most one per listing.
        # Close matches are ranked on shown details, never a hidden one (fair ranking, TRUST.md #32,
        # may reorder them), so a hidden detail never decides which close match someone hears about.
        # Fair ranking (only among pairs that passed every check above): a little lower for each
        # introduction either listing had in the last day, a little higher for a listing updated in
        # the last day.
        fresh = recently_updated(board.listings())
        load = load or {}
        if focus is not None:
            # A focused run (the demo's phones): a focus listing's own load is the same for every one
            # of its candidates, so it would change nothing about whom it meets, except to push two
            # focus listings down for each other. Only the other side's load counts.
            load = {pid: n for pid, n in load.items() if pid not in focus}

        def rank(p: Proposal) -> float:
            base = p.shown_score if p.close else p.score
            return (base - LOAD_PENALTY * (load.get(p.person_a, 0) + load.get(p.person_b, 0))
                    + FRESH_BOOST * ((p.person_a in fresh) + (p.person_b in fresh)))

        chosen, count, close_sent = [], {}, set()
        for prop in sorted(candidates, key=lambda p: (bool(p.close), -rank(p), p.person_a, p.person_b)):
            if prop.close and prop.close in close_sent:
                continue
            if count.get(prop.person_a, 0) < self.max_per_person and count.get(prop.person_b, 0) < self.max_per_person:
                if prop.close:
                    close_sent.add(prop.close)
                chosen.append(prop)
                count[prop.person_a] = count.get(prop.person_a, 0) + 1
                count[prop.person_b] = count.get(prop.person_b, 0) + 1

        assert all(f.question_id in FOLLOWUP_MENU for f in followups)
        return MatchResult(proposals=chosen, followups=followups)

    @staticmethod
    def _yes_would_match(asked: str, other: str, listings: dict, views: dict, parsed: dict) -> bool:
        """Would the structured bounds hold both ways after a yes from `asked` to "Would that work for you?" about
        `other`?"""
        after = _after_yes(listings[asked], views[other])
        return (hard_met(parsed[asked], after, parsed[other], views[other])
                and hard_met(parsed[other], views[other], parsed[asked], after))
