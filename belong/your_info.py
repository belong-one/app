"""Your info, suggestions and opportunities: the person's side (SPEC §6.1).

"Your info" is one person's own profile, cumulative from all their listings: each built-in that says something about
them (schema.INFO_BUILT_INS) and each open detail about themselves (about "me"), every value once, several values kept
when listings differ, each item keeping shown or hidden (hidden wins when a listing hides it; a sensitive item is always
hidden). It grows as listings are drafted, saved or go live (absorb), and with what the person tells their agent about
themselves (items_from_rules, items_from_model: only details about them, never a wish, held to the schema's rules by
item_problems). It belongs to the person alone: only their own phone shows it (DemoSession.phone_state), it is never on
the Marketboard, never sent to the Matchmaker, and the presenter's panel shows only how many items there are.

What a person could offer is read from it by one fixed rule (fitting): a word of what someone is looking for, in some
form (agent.same_word), grammar aside, in a value of an item they show that isn't sensitive and isn't where or who they
are. Only shown items, so nothing made from it shows what they hid. No word list: the agent supplies meaning.

Suggestions (on unless the person turns them off): one line, "<what is wanted> is wanted in <city>", from the Warden's
Demand (what K_CROWD different people near them look for, built from the board alone), for something that fits their
info and that no listing of theirs already offers (suggestion). The Warden checks it before it goes (exit_suggestion).

Opportunities (off until the person turns them on): real listings by other people looking for what the person could
offer. For each listing that fits, the listing they would make from their info is built (candidate: what it offers is
what that listing looks for, and the other way round; their place and the details that listing wishes for, each with
their own shown or hidden), and the pair is tested by the Matchmaker's own rules and the Warden's introduction checks
(DemoSession._opportunities, Warden.exit_opportunity). Taking one makes that listing, through the entry check, and only
a real introduction, which the other person still says yes to, connects them.
"""
from __future__ import annotations

import copy

from . import agent
from .schema import (FIELD_REGISTRY, FREE_TEXT_MAX, HIDDEN, INFO_BUILT_INS, INFO_ITEMS_MAX, INFO_NOT_FITTED,
                     INFO_VALUES_MAX, MAX_VALUES, PRIVATE_VALUE_MAX, SHOWN, Field, Listing, canonical, detail_problems,
                     display_form, is_detail_key, mentions_sensitive, says_nothing, split_key, text_problems,
                     value_to_json)

INFO_CHAT_START = ("This is your info: what your listings say about you, gathered in one place. Only you can see it. "
                   "Tell me more about yourself and I'll add it, such as what you do or what you're good at.")
NOTHING_ADDED = "I didn't find anything about you to add. Tell me something about yourself and I'll add it."


def is_info_key(key) -> bool:
    """A detail that says something about the person: a built-in of INFO_BUILT_INS, or an open detail about "me"."""
    return isinstance(key, str) and (key in INFO_BUILT_INS or split_key(key)[0] == "me")


def _values(value) -> list:
    raw = value if isinstance(value, (list, tuple)) else [] if value in (None, "") else [value]
    return [display_form(v) for v in raw if isinstance(v, str) and display_form(v)]


def _sensitive(key: str) -> bool:
    return key in FIELD_REGISTRY and FIELD_REGISTRY[key].sensitive


def rows_of(draft) -> list:
    """The rows of a listing's draft that are info: about the person, turned on, with a value."""
    return [f for f in (draft or {}).get("fields", []) if isinstance(f, dict) and is_info_key(f.get("key"))
            and f.get("enabled", True) and _values(f.get("value"))]


def rows_of_listing(listing: Listing) -> list:
    """The same for a listing as it went live."""
    return [{"key": f.key, "value": value_to_json(f.value), "visibility": f.visibility, "compare": f.compare,
             "steps": list(f.steps)} for f in listing.fields if is_info_key(f.key)]


def find(info: list, key: str):
    return next((i for i in info if i["key"] == key), None)


def absorb(info: list, rows, removed=frozenset(), by_person: bool = False) -> bool:
    """Add what these rows say about the person to their info (in place); True if anything changed. Each value once
    (as schema.canonical compares it), at most INFO_VALUES_MAX per item and INFO_ITEMS_MAX items; a value the person
    removed (removed: (key, canonical value)) comes back only if they add it themselves (by_person). Shown or hidden:
    a sensitive item is always hidden; a row hidden on a listing makes the item hidden, unless the person chose the
    item's shown or hidden themselves and the value isn't new to it."""
    changed = False
    for row in rows:
        key = row.get("key")
        if not is_info_key(key):
            continue
        sensitive = _sensitive(key)
        hidden = sensitive or row.get("visibility") == HIDDEN
        item = find(info, key)
        new = [v for v in _values(row.get("value")) if by_person or (key, canonical(v)) not in removed]
        if item is None:
            if not new or len(info) >= INFO_ITEMS_MAX:
                continue
            item = {"key": key, "label": agent.label_for(key), "values": [], "sensitive": sensitive,
                    "visibility": HIDDEN if hidden else SHOWN, "chosen": False}
            if is_detail_key(key):
                item["compare"] = row.get("compare") if row.get("compare") in ("same", "steps") else "same"
                item["steps"] = list(row.get("steps") or []) if item["compare"] == "steps" else []
            info.append(item)
            changed = True
        have = {canonical(v) for v in item["values"]}
        added = False
        for v in new:
            if canonical(v) not in have and len(item["values"]) < INFO_VALUES_MAX:
                item["values"].append(v)
                have.add(canonical(v))
                added = changed = True
        if hidden and item["visibility"] != HIDDEN and (added or not item["chosen"]):
            item["visibility"] = HIDDEN
            changed = True
    info[:] = [i for i in info if i["values"]]
    return changed


def set_visibility(info: list, key: str, visibility: str) -> None:
    """The person switches an item shown or hidden. A sensitive item always stays hidden."""
    item = find(info, key)
    if item is None or visibility not in (SHOWN, HIDDEN):
        raise ValueError("No such item.")
    if item["sensitive"] and visibility == SHOWN:
        raise ValueError("A sensitive detail always stays hidden.")
    item["visibility"], item["chosen"] = visibility, True


def remove(info: list, key: str, removed: set, value=None) -> None:
    """The person removes an item (or one of its values). It isn't gathered from their listings again; they can always
    tell their agent again."""
    item = find(info, key)
    if item is None:
        raise ValueError("No such item.")
    gone = [v for v in item["values"] if value is None or canonical(v) == canonical(value)]
    if not gone:
        raise ValueError("No such item.")
    removed |= {(key, canonical(v)) for v in gone}
    item["values"] = [v for v in item["values"] if v not in gone]
    info[:] = [i for i in info if i["values"]]


def item_problems(key, values) -> list:
    """Why the person's agent can't add this to their info (empty: fine). The schema's own rules: a built-in's value is
    short plain text (or one of its fixed choices) and a non-sensitive built-in never says something sensitive; an open
    detail about them is held to schema.detail_problems exactly as on a listing that isn't dating."""
    values = [v for v in values if isinstance(v, str)]
    if not is_info_key(key) or not values:
        return ["only details about you go in your info"]
    if is_detail_key(key):
        return detail_problems([Field(key, tuple(values), SHOWN, False, "same", (), True)], "other")
    options = agent.field_options().get(key)
    out = []
    for v in values:
        if options and v not in options:
            out.append(f"{agent.label_for(key)} is one of: {', '.join(options)}")
        out += text_problems(v, FREE_TEXT_MAX if key in ("city", "country") else PRIVATE_VALUE_MAX)
        if not _sensitive(key) and mentions_sensitive(v):
            out.append(f"{v!r} says something sensitive: it goes in a hidden detail of its own")
    return out


def items_from_rules(text: str, first_name: str, age_band: str, words=None) -> list:
    """What the rule-based agent reads about the person in one message (agent.draft_from_message's own reading): rows
    about them only (a place, a sensitive detail under its hidden category, an open detail about "me"), never a wish."""
    draft = agent.draft_from_message(text, first_name, age_band, words=words)
    return [{"key": f["key"], "value": f["value"], "visibility": f.get("visibility", SHOWN),
             "compare": f.get("compare", "same"), "steps": f.get("steps", [])}
            for f in rows_of(draft) if not item_problems(f["key"], _values(f["value"]))]


# -- the model agents' info chat (agent_llm.ClaudeAgent.info_respond, agent_openai.OpenAIAgent.info_respond) ----------

INFO_SYSTEM = ("You are the person's own agent in Belong. They are telling you about themselves for their info: a "
               "private profile only they can see, gathered from their listings, used to suggest new listings. Reply "
               "briefly and warmly in plain words. Save what they say about themselves with the save_info tool: each "
               "item has a name (one to three plain lower-case words naming what it is about them), one to three "
               "short values, and hidden (true if they asked to keep it hidden). Use these names for where they are "
               "and who they are: city, country, neighborhood, employer, children, gender, travel. Religion, "
               "politics, health and income go under those names and are always hidden. Never save what they want "
               "in someone else, anything about another person, or contact details. If they said nothing about "
               "themselves, don't call the tool. Never say you saved something the tool didn't accept.")
SAVE_INFO_TOOL = {
    "name": "save_info",
    "description": "Add facts the person said about themselves to their private info.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["items"],
                     "properties": {"items": {"type": "array", "items": {
                         "type": "object", "additionalProperties": False, "required": ["name", "values", "hidden"],
                         "properties": {"name": {"type": "string"},
                                        "values": {"type": "array", "items": {"type": "string"}},
                                        "hidden": {"type": "boolean"}}}}}},
}
_BUILT_IN_NAMES = {**{canonical(k): k for k in INFO_BUILT_INS}, "income": "income_band"}


def info_so_far(info: list) -> str:
    """What the person's info holds, for their own agent (it is their agent: it may see their hidden items)."""
    if not info:
        return "Their info is empty so far."
    lines = [f"- {i['label']}: {', '.join(i['values'])} ({i['visibility']})" for i in info]
    return "Their info so far:\n" + "\n".join(lines)


def items_from_model(raw) -> tuple:
    """A save_info call, read strictly: (rows to add, what was refused and why). Each item is a built-in about them (by
    its name) or an open detail about "me", held to item_problems; anything sensitive is hidden whatever the model said;
    anything else (a wish, another person, an odd shape) is refused, never guessed."""
    rows, refused = [], []
    items = raw.get("items") if isinstance(raw, dict) else None
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not isinstance(it.get("name"), str):
            continue
        name = canonical(it["name"])
        key = _BUILT_IN_NAMES.get(name) or f"me:{name}"
        values = _values(it.get("values"))[:MAX_VALUES["me"]]
        problems = item_problems(key, values)
        if problems:
            refused.append((it["name"], problems))
            continue
        hidden = it.get("hidden") is True or _sensitive(key)
        rows.append({"key": key, "value": values, "visibility": HIDDEN if hidden else SHOWN, "compare": "same",
                     "steps": []})
    return rows, refused


def save_result(rows: list, refused: list) -> str:
    """What the save_info tool answers the model: what was added and what wasn't, and why."""
    parts = [f"Added: {', '.join(agent.label_for(r['key']) for r in rows)}." if rows else "Nothing was added."]
    parts += [f"Not added: {name!r}: {problems[0]}." for name, problems in refused]
    return " ".join(parts)


def info_reply(model_reply, added: list, refused: list) -> str:
    """What the info chat says after a turn: the model's own words only when everything it tried to add was added;
    otherwise (or with no model) what was added and what wasn't, in fixed words, so the reply never claims more than
    happened."""
    if not refused and isinstance(model_reply, str) and model_reply.strip():
        return " ".join(model_reply.split())[:1000]
    parts = []
    if added:
        parts.append("Added to your info: " + ", ".join(added) + ".")
    for name, problems in refused:
        parts.append(f"I couldn't add {name!r}: {problems[0]}.")
    return " ".join(parts) or NOTHING_ADDED


# -- what a person could offer: the fit rule ----------------------------------------------------------------------

def _words(text) -> list:
    return [w for *_, w in agent._text_words(text) if not agent._grammar(w)]


def fitted_items(info: list) -> list:
    """The items that can say what a person could offer: shown, not sensitive, and not where or who they are
    (INFO_NOT_FITTED). Only shown ones, so nothing made from them shows what they hid."""
    return [i for i in info if not i["sensitive"] and i["visibility"] == SHOWN and i["key"] not in INFO_NOT_FITTED]


def fit(wanted: str, info: list) -> int:
    """How many words of what someone is looking for a value of the person's fitted items says, in some form
    (agent.same_word), grammar aside: a word counts when it is longer than agent.SHORT_WORD + 1 letters, or when it is
    the whole of the person's value (a one-word value). One fixed length rule, no word list. 0: it doesn't fit."""
    longer = agent.SHORT_WORD + 1
    found = set()
    own = []
    for item in fitted_items(info):
        for v in item["values"]:
            words = _words(v)
            own += [(w, len(words) == 1) for w in words]
    for w in _words(wanted):
        if any(agent.same_word(w, x) and (len(w) > longer and len(x) > longer or whole and w == x)
               for x, whole in own):
            found.add(w)
    return len(found)


def covered(wanted: str, texts) -> bool:
    """Does one of these texts already say everything wanted says (every word of it, in some form, grammar aside)?"""
    want = _words(wanted)
    return bool(want) and any(all(any(agent.same_word(w, x) for x in _words(t)) for w in want) for t in texts if t)


def places(info: list) -> list:
    """The person's own places, (city, country), from their info: every city with every country they gave."""
    city, country = find(info, "city"), find(info, "country")
    return [(c, k) for c in (city or {}).get("values", []) for k in (country or {}).get("values", [])]


def identity(entry: dict) -> tuple:
    return canonical(entry["seeking"]), canonical(entry["city"]), canonical(entry["country"])


def suggestion(wanted: list, info: list, offering=(), dismissed=frozenset()):
    """The one suggestion to make, or None: an entry of the Demand in one of the person's own places that fits their
    info (fit) and that none of their listings already offers (covered), not dismissed; the best fit first, then the
    Demand's own (alphabetical) order. Exactly {"seeking", "city", "country"}, as the Warden checks it."""
    mine = {(canonical(c), canonical(k)) for c, k in places(info)}
    best = None
    for n, entry in enumerate(wanted):
        if identity(entry)[1:] not in mine or identity(entry) in dismissed or covered(entry["seeking"], offering):
            continue
        score = fit(entry["seeking"], info)
        if score and (best is None or (-score, n) < best[0]):
            best = ((-score, n), {"seeking": entry["seeking"], "city": entry["city"], "country": entry["country"]})
    return best[1] if best else None


# -- opportunities: the listing a person would make from their info ----------------------------------------------

def _shown(listing: Listing, key: str):
    f = listing.get(key)
    return f.value if f is not None and f.visibility == SHOWN and isinstance(f.value, str) else None


def missing_wishes(other: Listing, info: list) -> list:
    """What the other listing wishes for (a shown, required "them" detail that says something) that the person's info
    has no item of: their agent asks for it first."""
    out = []
    for f in other.fields:
        about, name = split_key(f.key)
        if about == "them" and f.visibility == SHOWN and f.required and not says_nothing(f) \
                and find(info, f"me:{name}") is None:
            out.append(f)
    return out


def candidate(other: Listing, info: list, owner: str, first_name: str, age_band: str, listing_id: str, now: str,
              assume=()) -> tuple:
    """The listing the person would make from their info for an opportunity: (Listing, its draft rows). What it offers
    is what the other listing looks for, and what it looks for is what that one offers (both shown, its kind "other");
    where they are (a city, preferring the other listing's, its country, how far they'll go) and each detail the other
    listing wishes for that their info has, each with the person's own shown or hidden, so hidden stays hidden. Nothing
    sensitive, nothing else. assume: wished details (Fields) their info lacks, added as the other listing wishes them,
    only to test whether the pair would match once the person says them (never made, never shown)."""
    seeking, offering = _shown(other, "offering"), _shown(other, "seeking")
    rows = [{"key": "first_name", "value": first_name, "visibility": SHOWN},
            {"key": "age_band", "value": age_band, "visibility": SHOWN},
            {"key": "kind", "value": "other", "visibility": SHOWN},
            {"key": "seeking", "value": seeking, "visibility": SHOWN},
            {"key": "offering", "value": offering, "visibility": SHOWN}]
    for key in ("city", "country", "travel"):
        item = find(info, key)
        if item is None:
            continue
        theirs = _shown(other, key)
        value = next((v for v in item["values"] if theirs and canonical(v) == canonical(theirs)), item["values"][0])
        rows.append({"key": key, "value": value, "visibility": item["visibility"]})
    for f in other.fields:
        about, name = split_key(f.key)
        if about != "them" or f.visibility != SHOWN:
            continue
        item = find(info, f"me:{name}")
        if item is not None and not item["sensitive"]:
            values = item["values"][:1] if f.compare == "steps" else item["values"][:MAX_VALUES["me"]]
            rows.append(agent.detail_row("me", name, f.compare, f.steps, values, item["visibility"]))
    for f in assume:
        rows.append(agent.detail_row("me", split_key(f.key)[1], f.compare, f.steps, list(f.strings())[:1], SHOWN))
    fields = []
    for r in rows:
        if is_detail_key(r["key"]):
            fields.append(agent.detail_field(r))
        elif r["value"] not in (None, ""):
            fields.append(Field(r["key"], r["value"], r["visibility"], FIELD_REGISTRY[r["key"]].sensitive))
    # A wish the rules can't read against what they wrote (another scale) is left out rather than refused at entry.
    fields = [f for f in fields if not (f.about and detail_problems([f], "other"))]
    rows = [r for r in rows if not is_detail_key(r["key"]) or any(f.key == r["key"] for f in fields)]
    intent = f"Offering {offering}, for {seeking}."[:500] if offering and seeking else ""
    listing = Listing(person_id=listing_id, intent_text=intent, exactness=0.5, fields=tuple(fields), updated_at=now,
                      owner_id=owner)
    return listing, rows


def draft_of(listing: Listing, rows: list, first_name: str, age_band: str) -> dict:
    """The new listing's draft for an opportunity taken: the person's profile rows for a listing that isn't dating,
    filled from the listing they'd make (candidate), each row with its own shown or hidden."""
    draft = agent.empty_draft(first_name, age_band)
    have = {f["key"] for f in draft["fields"]}
    draft["fields"] += [copy.deepcopy(r) for r in agent.kind_layout("other")["rows"] if r["key"] not in have]
    by_key = {f["key"]: f for f in draft["fields"]}
    for r in rows:
        if is_detail_key(r["key"]):
            draft["fields"].append(copy.deepcopy(r))
        elif r["key"] in by_key and r["key"] not in ("first_name", "age_band"):
            by_key[r["key"]].update({"value": r["value"], "visibility": r["visibility"], "enabled": True})
    draft.update({"kind": "other", "intent_text": listing.intent_text, "exactness": listing.exactness,
                  "by": "opportunity"})
    return draft


def submit_body(listing: Listing) -> dict:
    """The listing as the phone would send it to go live (DemoSession.submit)."""
    return {"intent_text": listing.intent_text, "exactness": listing.exactness,
            "fields": [{"key": f.key, "value": value_to_json(f.value), "visibility": f.visibility}
                       for f in listing.fields]}
