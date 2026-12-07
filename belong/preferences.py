"""The person's own opportunity scope and display preferences, set through their main agent (SPEC §6.2).

The scope: what the person tells their agent about which opportunities they want ("only one subject, not another",
some ages, some genders, in person or online, how far, a value of a detail), kept as structured filters per account and
applied strictly in code before a card is made (DemoSession._opportunities, keeps). Every filter reads only what the
other listing shows (keeps is handed Listing.shown(), never a hidden field), so a scope can never tell the person
anything about what anyone hides: an "only" filter keeps a listing only when what it shows says so, and a "not" filter
drops a listing only when what it shows says so. A listing that doesn't show a field is decided the same way whatever it
hides there.

The display preferences: a fixed set of choices about the person's own phone (VIEW_CHOICES), the current design the
default. Sorting by age or distance reads only the shown age band and the shown place of the other listing.

Plain data in, plain data out: nothing here reaches anyone but the person.
"""
from __future__ import annotations

from . import your_info
from .places import km_between
from .schema import AGE_BANDS, GENDER_LABELS, GENDERS, canonical, meeting_format, split_key, text_problems

# -- the scope ----------------------------------------------------------------------------------------------------

FORMAT_CHOICES = ("in person", "online")
SCOPE_TEXT_MAX = 40  # characters in one category or detail value
SCOPE_ITEMS_MAX = 8  # values in one list
SCOPE_KM_MAX = 1000
EMPTY_SCOPE = {"include_categories": [], "exclude_categories": [], "age_bands": [], "genders": [], "formats": [],
               "max_km": None, "details": []}


def empty_scope() -> dict:
    return {k: (list(v) if isinstance(v, list) else v) for k, v in EMPTY_SCOPE.items()}


def is_empty(scope) -> bool:
    return not scope or scope == EMPTY_SCOPE


def _texts(raw, problems: list, what: str) -> list:
    out = []
    for v in raw if isinstance(raw, list) else []:
        if not isinstance(v, str) or not v.strip():
            continue
        v = " ".join(v.split())
        bad = text_problems(v, SCOPE_TEXT_MAX)
        if bad:
            problems.append(f"{what} {v!r}: {bad[0]}")
        elif canonical(v) not in {canonical(x) for x in out}:
            out.append(v)
    if len(out) > SCOPE_ITEMS_MAX:
        problems.append(f"at most {SCOPE_ITEMS_MAX} {what} values")
    return out[:SCOPE_ITEMS_MAX]


def _choices(raw, allowed, problems: list, what: str) -> list:
    out = []
    for v in raw if isinstance(raw, list) else []:
        c = canonical(v) if isinstance(v, str) else None
        match = next((a for a in allowed if canonical(a) == c), None)
        if match is None:
            problems.append(f"{what} is one of: {', '.join(allowed)}")
        elif match not in out:
            out.append(match)
    return [a for a in allowed if a in out]  # in the fixed order


def scope_from_model(raw) -> tuple:
    """The scope the agent asked for, read strictly: (scope, problems). Every filter is one of the fixed kinds; a value
    outside a fixed choice, or text that isn't short and plain, is refused (and named in problems), never guessed."""
    raw = raw if isinstance(raw, dict) else {}
    problems = []
    scope = empty_scope()
    scope["include_categories"] = _texts(raw.get("include_categories"), problems, "category")
    scope["exclude_categories"] = _texts(raw.get("exclude_categories"), problems, "category")
    scope["age_bands"] = _choices(raw.get("age_bands"), AGE_BANDS, problems, "an age band")
    scope["genders"] = _choices(raw.get("genders"), GENDERS, problems, "a gender")
    scope["formats"] = _choices(raw.get("formats"), FORMAT_CHOICES, problems, "a format")
    km = raw.get("max_km")
    if km is not None:
        if isinstance(km, bool) or not isinstance(km, (int, float)) or not 0 < km <= SCOPE_KM_MAX:
            problems.append(f"a distance is a number of km from 1 to {SCOPE_KM_MAX}")
        else:
            scope["max_km"] = int(round(km)) or 1
    for d in raw.get("details") if isinstance(raw.get("details"), list) else []:
        if not isinstance(d, dict) or not isinstance(d.get("name"), str) or not d["name"].strip():
            problems.append("a detail filter needs the detail's name")
            continue
        name = " ".join(d["name"].lower().split())
        if text_problems(name, SCOPE_TEXT_MAX):
            problems.append(f"detail {name!r}: {text_problems(name, SCOPE_TEXT_MAX)[0]}")
            continue
        inc = _texts(d.get("include"), problems, name)
        exc = _texts(d.get("exclude"), problems, name)
        if inc or exc:
            scope["details"] = [x for x in scope["details"] if x["name"] != name] + [
                {"name": name, "include": inc, "exclude": exc}]
    scope["details"] = scope["details"][:SCOPE_ITEMS_MAX]
    return scope, problems


def scope_words(scope) -> str:
    """The scope in plain words, fixed words around the person's own values: what the agent repeats back and Your info
    shows. Empty: ""."""
    if is_empty(scope):
        return ""
    parts = []
    if scope["include_categories"]:
        parts.append("only " + _or(scope["include_categories"]))
    if scope["exclude_categories"]:
        parts.append("not " + _or(scope["exclude_categories"]))
    if scope["age_bands"]:
        parts.append("ages " + _or(scope["age_bands"]))
    if scope["genders"]:
        parts.append("gender " + _or([GENDER_LABELS[g] for g in scope["genders"]]))
    if scope["formats"]:
        parts.append(_or(scope["formats"]) + (" only" if len(scope["formats"]) == 1 else ""))
    if scope["max_km"] is not None:
        parts.append(f"within {scope['max_km']} km")
    for d in scope["details"]:
        bits = ([f"only {_or(d['include'])}"] if d["include"] else []) + (
            [f"not {_or(d['exclude'])}"] if d["exclude"] else [])
        parts.append(f"{d['name']}: {', '.join(bits)}")
    text = "; ".join(parts)
    return text[:1].upper() + text[1:] + "."


def _or(values) -> str:
    values = [str(v) for v in values]
    return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " or " + values[-1]


def _said(term: str, text) -> bool:
    """Does this text say every word of the term, in some form (your_info.covered: grammar aside)?"""
    return isinstance(text, str) and your_info.covered(term, [text])


def _strings(value) -> list:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if isinstance(v, (str, int, float)) and not isinstance(v, bool)]
    return [str(value)] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else []


def _modes(shown: dict) -> set:
    """How the listing shows it meets; one that shows no format is read as in person."""
    fmt = meeting_format(shown.get("format")) if isinstance(shown.get("format"), str) else None
    return {"In person": {"in person"}, "Online": {"online"}}.get(fmt, set(FORMAT_CHOICES) if fmt else {"in person"})


def keeps(scope, shown: dict, places=()) -> bool:
    """Does the person's scope keep this listing? `shown`: the other listing's shown fields only (Listing.shown());
    `places`: the person's own (city, country) pairs, for a distance. Strictly in code, one fixed rule per filter, each
    reading only what is shown: an "only" filter keeps the listing only when what it shows says so (a field it doesn't
    show doesn't), and a "not" filter drops it only when what it shows says so. Nothing hidden is ever read."""
    if is_empty(scope):
        return True
    shown = shown if isinstance(shown, dict) else {}
    # A category is a subject, read in what the listing shows it looks for and in the broader topics its person's agent
    # wrote for it (both shown), so a broad subject the person names works whatever words a listing happens to use.
    about = [shown.get("seeking"), *your_info.topics_of(shown)]
    if scope["include_categories"] and not any(_said(t, a) for t in scope["include_categories"] for a in about):
        return False
    if any(_said(t, a) for t in scope["exclude_categories"] for a in about):
        return False
    if scope["age_bands"] and shown.get("age_band") not in scope["age_bands"]:
        return False
    if scope["genders"] and canonical(shown.get("gender")) not in scope["genders"]:
        return False
    modes = _modes(shown)
    if scope["formats"] and not modes & set(scope["formats"]):
        return False
    if scope["max_km"] is not None and "in person" in modes:
        km = [km_between(c, k, shown.get("city"), shown.get("country")) for c, k in places]
        if not any(d is not None and d <= scope["max_km"] for d in km):
            return False
    for d in scope["details"]:
        values = [v for k, val in shown.items() if ":" in k and split_key(k)[1] == d["name"] for v in _strings(val)]
        if d["include"] and not any(_said(t, v) for t in d["include"] for v in values):
            return False
        if any(_said(t, v) for t in d["exclude"] for v in values):
            return False
    return True


# -- the display preferences --------------------------------------------------------------------------------------

VIEW_CHOICES = {
    "order": ("listings_first", "opportunities_first"),
    "sort_matches": ("default", "newest", "waiting_on_you", "age_youngest", "age_oldest", "distance", "most_in_common"),
    "sort_opportunities": ("category", "newest", "age_youngest", "age_oldest"),
}
HIDEABLE = ("opportunities", "close_matches")
VIEW_DEFAULT = {"order": "listings_first", "sort_matches": "default", "sort_opportunities": "category", "hide": [],
                "compact": False}
_VIEW_WORDS = {
    "order": {"listings_first": "your listings first", "opportunities_first": "opportunities first"},
    "sort_matches": {"default": "best matches first", "newest": "newest matches first",
                     "waiting_on_you": "matches waiting on you first", "age_youngest": "matches youngest first",
                     "age_oldest": "matches oldest first", "distance": "nearest matches first",
                     "most_in_common": "matches with most in common first"},
    "sort_opportunities": {"category": "opportunities by category", "newest": "newest opportunities first",
                           "age_youngest": "opportunities youngest first", "age_oldest": "opportunities oldest first"},
}


def default_view() -> dict:
    return {**VIEW_DEFAULT, "hide": []}


def view_from_model(raw, current) -> tuple:
    """The display preferences the agent asked for, from the fixed set only: (view, problems). null keeps a choice as it
    is; reset restores the default first."""
    raw = raw if isinstance(raw, dict) else {}
    view = default_view() if raw.get("reset") is True else {**default_view(), **(current or {})}
    problems = []
    for key, allowed in VIEW_CHOICES.items():
        v = raw.get(key)
        if v is None:
            continue
        if v in allowed:
            view[key] = v
        else:
            problems.append(f"{key} is one of: {', '.join(allowed)}")
    for key, hide in (("hide", True), ("show", False)):
        for section in raw.get(key) if isinstance(raw.get(key), list) else []:
            if section not in HIDEABLE:
                problems.append(f"only these can be hidden or shown: {', '.join(HIDEABLE)}")
                continue
            hidden = set(view["hide"]) | {section} if hide else set(view["hide"]) - {section}
            view["hide"] = [s for s in HIDEABLE if s in hidden]
    if raw.get("compact") is not None:
        if isinstance(raw["compact"], bool):
            view["compact"] = raw["compact"]
        else:
            problems.append("compact is true or false")
    return view, problems


def view_words(view) -> str:
    """The display preferences in plain words (what the agent repeats back)."""
    view = {**default_view(), **(view or {})}
    if view == default_view():
        return "The usual layout."
    parts = [_VIEW_WORDS[k][view[k]] for k in VIEW_CHOICES if view[k] != VIEW_DEFAULT[k]]
    parts += [f"{s.replace('_', ' ')} hidden" for s in view["hide"]]
    if view["compact"]:
        parts.append("a compact match list")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:] + "."


def _age(fields: dict, oldest: bool):
    """A sort key by the shown age band (none shown: last)."""
    band = fields.get("age_band")
    i = AGE_BANDS.index(band) if band in AGE_BANDS else None
    return (1, 0) if i is None else (0, -i if oldest else i)


def sort_intros(intros: list, how: str, my_place=(None, None), in_common=None, fit=None) -> list:
    """A listing's matches in the person's chosen order (stable: the order they came breaks ties). Reads only what the
    match's view shows (its shown age band, its shown place), for most in common the number of reasons the Warden
    wrote from fields both show (in_common: intro id -> that number), and for the default, best matches first, the
    Matchmaker's fit read from shown fields alone (fit: intro id -> a number, higher first)."""
    order = list(enumerate(intros))
    if how == "newest":
        return [i for _, i in reversed(order)]
    if how == "waiting_on_you":
        key = lambda x: (x[1].get("status") != "pending", x[0])
    elif how in ("age_youngest", "age_oldest"):
        key = lambda x: (_age((x[1].get("view") or {}).get("fields") or {}, how == "age_oldest"), x[0])
    elif how == "distance":
        def key(x):
            f = (x[1].get("view") or {}).get("fields") or {}
            km = km_between(my_place[0], my_place[1], f.get("city"), f.get("country"))
            return (km is None, km or 0, x[0])
    elif how == "most_in_common":
        key = lambda x: (-(in_common or {}).get(x[1].get("intro_id"), 0), x[0])
    elif how == "default":
        key = lambda x: (-(fit or {}).get(x[1].get("intro_id"), 0.0), x[0])
    else:
        return list(intros)
    return [i for _, i in sorted(order, key=key)]


def sort_cards(cards: list, how: str, first_seen=None) -> list:
    """Opportunity cards in the person's chosen order: by category (the phone groups them; the order found), newest
    first (when each first showed on their phone: first_seen, card id -> time), or by the shown age band."""
    order = list(enumerate(cards))
    if how == "newest":
        key = lambda x: (_neg((first_seen or {}).get(x[1]["id"], "")), x[0])
    elif how in ("age_youngest", "age_oldest"):
        key = lambda x: (_age((x[1].get("view") or {}).get("fields") or {}, how == "age_oldest"), x[0])
    else:
        return list(cards)
    return [c for _, c in sorted(order, key=key)]


def _neg(text: str) -> tuple:
    return tuple(-ord(c) for c in text)

