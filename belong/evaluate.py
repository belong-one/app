"""Grade match quality against ground truth (SPEC §8: "prove that free-text intent
matching produces good matches").

Truth is what each synthetic person really wants, as one of synth's stories (climbing, a language
exchange, a roommate...). The Matchmaker never sees it; it only sees the listing, where every story but
dating is the kind "other" with phrases and open details. A proposal is "correct" if, by the truth,
both people's intents are met. The rules below read the truth only, never how a listing writes it, so
a detail written wrongly (or differently, as the dialects do) shows up as a wrong or missed match.
"""
from __future__ import annotations

from .places import km_between
from .schema import AGE_BANDS, TRAVEL, age_span, ages_meet
from .synth import CITIES, COUNTRY_NAMES, Persona, Truth, ages_in_years


def _sched_overlap(x, y) -> bool:
    return x == y or "flexible" in (x, y)


def _country(city: str):
    """The country a synthetic person's city is in (every synthetic listing shows it)."""
    return COUNTRY_NAMES.get(CITIES.get(city, (None,))[0])


def can_meet(a: Truth, b: Truth) -> bool:
    """The matching order's first two steps, on the truth: online if both are open to it (never for
    dating); otherwise in person, with their cities within both people's travel distance."""
    if a.remote_ok and b.remote_ok and "dating" not in (a.kind, b.kind):
        return True
    if not (a.in_person and b.in_person):
        return False
    km = km_between(a.city, _country(a.city), b.city, _country(b.city))
    return km is not None and km <= min(TRAVEL[a.travel], TRAVEL[b.travel])


def truth_intent_met(a: Truth, b: Truth) -> bool:
    if a.kind != b.kind:
        return False
    if not can_meet(a, b):
        return False
    if a.kind == "dating":
        if b.gender not in a.seeking:
            return False
        if not a.omit_age:  # a stated range, in years, met exactly (no slack) by the age they turn this year
            return ages_meet(age_span(ages_in_years(a.age_range)), b.age + 1, AGE_BANDS[b.age_idx])
        slack = 1 if a.exactness < 0.5 else 0
        lo, hi = a.age_range
        return lo - slack <= b.age_idx <= hi + slack
    if a.kind == "language":
        return b.native == a.learning
    if a.kind == "cofounder":
        return a.role != b.role
    if a.kind == "tutoring":
        return a.role != b.role and a.subject == b.subject
    if a.kind in ("climbing", "running"):
        tolerance = 0 if a.exactness >= 0.8 else 1
        if abs(a.level - b.level) > tolerance:
            return False
        return a.exactness < 0.8 or _sched_overlap(a.schedule, b.schedule)
    if a.kind == "other":
        if a.sub != b.sub:
            return False
        if a.sub != "music":
            return True  # chess / photo: symmetric
        if (a.role == "band") == (b.role == "band"):
            return False  # a band needs a musician, a musician needs a band
        genre_ok = a.genre == b.genre or a.exactness < 0.5
        return genre_ok and (a.role != "band" or b.role == a.seeks)
    if a.kind == "service":
        return a.sub == b.sub and a.role != b.role  # a provider and a customer of the same service
    if a.kind == "item":
        # Selling meets buying; giving away meets looking for it free (not looking to pay).
        return a.sub == b.sub and {a.role, b.role} in ({"seller", "buyer"}, {"giver", "taker"})
    return a.move_in == b.move_in  # roommate: moving in the same month


def compatible(a: Persona, b: Persona) -> bool:
    return truth_intent_met(a.truth, b.truth) and truth_intent_met(b.truth, a.truth)


def evaluate(personas: dict, admitted: set, proposals: list, introductions: list,
             connections: set) -> dict:
    ids = sorted(admitted)
    compat_partners = {pid: 0 for pid in ids}
    compat_pairs = 0
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if compatible(personas[a], personas[b]):
                compat_pairs += 1
                compat_partners[a] += 1
                compat_partners[b] += 1
    matchable = {pid for pid, n in compat_partners.items() if n > 0}

    # Close matches are one-way by design (only nearly what their recipient asked for), so
    # precision is measured on exact matches, and close matches are counted on their own.
    close = [p for p in proposals if getattr(p, "close", "")]
    proposals = [p for p in proposals if not getattr(p, "close", "")]
    correct = [p for p in proposals if compatible(personas[p.person_a], personas[p.person_b])]
    proposed_people = {x for p in proposals for x in (p.person_a, p.person_b)}
    introduced_people = {x for i in introductions for x in (i["person_a"], i["person_b"])}

    def among(people: set, by_either: bool = False) -> dict:
        props = [p for p in proposals if p.person_a in people or (by_either and p.person_b in people)]
        good = [p for p in props if compatible(personas[p.person_a], personas[p.person_b])]
        m = people & matchable
        return {
            "people": len(people),
            "matchable": len(m),
            "proposals": len(props),
            "precision": round(len(good) / len(props), 3) if props else None,
            "coverage": round(len(m & proposed_people) / len(m), 3) if m else None,
        }

    # By ground-truth story (the key keeps its old name): every story but dating is listed as "other".
    by_kind = {kind: among({p for p in ids if personas[p].truth.kind == kind})
               for kind in sorted({personas[p].truth.kind for p in ids})}
    # By how their agent wrote details (synth.DIALECTS), when some people's agents write them differently:
    # what a dialect costs in matches, and that it never makes a wrong one.
    dialects = sorted({personas[p].dialect.partition(":")[0] for p in ids} - {""})
    by_dialect = {d or "none": among({p for p in ids if personas[p].dialect.partition(":")[0] == d}, by_either=True)
                  for d in ["", *dialects]} if dialects else {}

    return {
        "admitted": len(ids),
        "truth_compatible_pairs": compat_pairs,
        "matchable_people": len(matchable),
        "proposals": len(proposals),
        "proposals_correct": len(correct),
        "precision": round(len(correct) / len(proposals), 3) if proposals else None,
        "coverage": round(len(matchable & proposed_people) / len(matchable), 3) if matchable else None,
        "introductions": len(introductions),
        "people_introduced": len(introduced_people),
        "connections": len(connections),
        "proposals_using_hidden_fields": sum(1 for p in proposals if p.used_hidden_fields),
        "close_matches": len(close),
        "by_kind": by_kind,
        "by_dialect": by_dialect,
    }
