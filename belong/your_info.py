"""Your info, suggestions and opportunities: the person's side (SPEC §6.1).

"Your info" is one person's own profile, cumulative from all their listings: each built-in that says something about
them (schema.INFO_BUILT_INS) and each open detail about themselves (about "me"), every value once, several values kept
when listings differ, each value keeping its own shown or hidden (hidden wins when a listing hides it; a sensitive item
is always hidden). It grows only with what the person puts there: what they tell their main agent or its own chat about
themselves (items_from_rules, items_from_model: only details about them, never a wish, held to the schema's rules by
item_problems), what they edit on it, and the suggestions they add. What they tell one listing's agent about themselves
(its about_me) stays with that listing and is only suggested for their info (pending), shown or hidden as that agent
saved it, until they add it with one tap or dismiss it; a deleted listing's suggestions go with it. It belongs to the person alone: only their own phone shows it (DemoSession.phone_state), it is never on
the Marketboard, never sent to the Matchmaker, and the presenter's panel shows only how many items there are.

Suggestions are read from it by one fixed rule (fit): a word of what someone is looking for, in some form
(agent.same_word), grammar aside, in a value they show of an item that isn't sensitive and isn't where or who they are.
Only shown items, so nothing made from it shows what they hid. That rule only picks an idea to suggest to one person and
words a question or a card's group (fitting_value); it never decides whether two people match, which is the Matchmaker
AI's.

Suggestions (on unless the person turns them off): one line, "<what is wanted> is wanted in <city>", from the Warden's
Demand (what K_CROWD different people near them look for, built from the board alone), for something that fits their
info and that no listing of theirs already offers (suggestion). The Warden checks it before it goes (exit_suggestion).

Opportunities (off until the person turns them on): real listings by other people looking for what the person could
offer. Which listings are tried is structured (looks: active, not dating, someone else's, near one of their places),
in order of embedding similarity to their own live listings when the Matchmaker AI's embeddings are there, else board
order. For each, the listing they would make from their info is built (candidate: what it offers is what that listing
looks for, and the other way round; their place, the details that listing wishes for and what their info shows about
them, each value with their own shown or hidden), and whether they could give what that listing looks for is the
Matchmaker AI's verdict on what their info shows (ai_pair: the would-be listing without the borrowed phrase, judged
like any pair and checked by the Warden before it goes), never a word rule. Then the structured bounds and the Warden's
introduction checks (opportunity, Warden.exit_opportunity), which also limit how many people a card shows:
only with a live listing of their own, a few new listings a day, each counted against that listing's daily limit.
Taking one makes that listing a draft for them to check; only once they start matching does it go through the entry
check, and only a real introduction, which the other person still says yes to, connects them.
"""
from __future__ import annotations

import copy
from dataclasses import replace

from . import agent
from .places import km_between, placed
from .schema import (ASK_ANY, FIELD_REGISTRY, FREE_TEXT_MAX, HIDDEN, INFO_BUILT_INS, INFO_ITEMS_MAX, INFO_NOT_FITTED,
                     MAX_TRAVEL_KM, PRIVATE_VALUE_MAX, SHOWN, Field, Listing, canonical, detail_problems,
                     display_form, field_to_json, is_detail_key, mentions_sensitive, says_nothing, split_key, text_problems,
                     value_to_json)

INFO_CHAT_START = ("This is your info: what's true about you for all your listings. Only you can see it. "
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


# What the person told their listing's agent about themselves (agent_llm: about_me): suggested for their info as this
# one item (pending), added only when they say so.
ABOUT_ME = "me:skills and interests"


def _personal(key) -> bool:
    """A listing's row that says something about the person themselves, not about that one listing: a personal built-in
    (INFO_BUILT_INS: where they live, their children...; never what the ID check gave). A listing's own open details (a level, a pace, free time) and what it
    offers or how far it travels belong to that listing, so they stay out; what the person says about themselves
    reaches their info through their agent's about_me (ABOUT_ME) instead."""
    return key in INFO_BUILT_INS


def rows_of(draft) -> list:
    """The rows of a listing's draft that are info: personal facts about them (_personal), turned on, with a value, and
    what they told its agent about themselves (about_me, as ABOUT_ME)."""
    about = [x for x in (draft or {}).get("about_me", []) if isinstance(x, str)]
    told = [{"key": ABOUT_ME, "value": about, "visibility": SHOWN}] if about else []
    return told + [f for f in (draft or {}).get("fields", []) if isinstance(f, dict) and _personal(f.get("key"))
                   and f.get("enabled", True) and _values(f.get("value"))]


def rows_of_listing(listing: Listing) -> list:
    """The same for a listing as it went live: its personal facts (_personal)."""
    return [{"key": f.key, "value": value_to_json(f.value), "visibility": f.visibility, "compare": f.compare,
             "steps": list(f.steps)} for f in listing.fields if _personal(f.key)]


def find(info: list, key: str):
    return next((i for i in info if i["key"] == key), None)


def visibility_of(item: dict, value: str) -> str:
    """Shown or hidden for one value of an item: each value keeps its own (a value hidden on one listing stays hidden
    even when another listing shows a different value of the same item)."""
    return HIDDEN if item["sensitive"] else item["vis"].get(canonical(value), SHOWN)


def values_at(item: dict, visibility: str) -> list:
    """The item's values that are shown (or hidden)."""
    return [v for v in item["values"] if visibility_of(item, v) == visibility]


def rows_for_phone(info: list) -> list:
    """The person's info as their phone shows it: one row per item and shown or hidden, so a row's switch only ever
    covers values that are all shown or all hidden (switching it moves exactly those)."""
    out = []
    for i in info:
        for vis in (SHOWN, HIDDEN):
            values = values_at(i, vis)
            if values:
                out.append({"key": i["key"], "label": i["label"], "values": values, "visibility": vis,
                            "sensitive": i["sensitive"]})
    return out


def snapshot(info: list) -> list:
    """The person's info as they set it, each value with its own shown or hidden, read straight from what is stored
    (not through visibility_of, which the would-be listing is made with), kept with each opportunity card for the leak
    audit (A10), which checks the would-be listing against it with its own code."""
    return [{"key": i["key"], "values": [{"value": v, "visibility": HIDDEN if i["sensitive"]
                                          or i["vis"].get(canonical(v)) != SHOWN else SHOWN} for v in i["values"]]}
            for i in info]


def absorb(info: list, rows, removed=frozenset(), by_person: bool = False) -> bool:
    """Add what these rows say about the person to their info (in place); True if anything changed. Each value once
    (as schema.canonical compares it), every value given (no limit on how many an item holds) and at most INFO_ITEMS_MAX
    items (a new item past that is left out, and the caller names it); a value the person
    removed (removed: (key, canonical value)) comes back only if they add it themselves (by_person). Shown or hidden,
    per value: a sensitive item is always hidden; a value hidden on a listing is hidden, unless the person chose its
    shown or hidden themselves."""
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
            item = {"key": key, "label": "What you offer" if key == "offering" else agent.label_for(key), "values": [], "sensitive": sensitive, "vis": {},
                    "chosen": set()}
            if is_detail_key(key):
                item["compare"] = row.get("compare") if row.get("compare") in ("same", "steps") else "same"
                item["steps"] = list(row.get("steps") or []) if item["compare"] == "steps" else []
            info.append(item)
            changed = True
        for v in new:
            c = canonical(v)
            if by_person:  # theirs: put there by the person (their info chat, an agent, a suggestion they added)
                item.setdefault("told", set()).add(c)
            if c not in item["vis"]:
                item["values"].append(v)
                item["vis"][c] = HIDDEN if hidden else SHOWN
                changed = True
            elif hidden and item["vis"][c] != HIDDEN and c not in item["chosen"]:
                item["vis"][c] = HIDDEN
                changed = True
    info[:] = [i for i in info if i["values"]]
    return changed


def pending(info: list, told, declined=frozenset()) -> list:
    """What the person told one listing's agent about themselves (its about_me), as suggestions for their info: never in
    it until they add one (DemoSession.accept_info_suggestion), and only ever on their own phone. told: (listing id,
    value, shown or hidden) in the order their listings gave them. One suggestion per value (as schema.canonical
    compares it), from the first listing that gave it, hidden if any listing that gave it keeps it hidden; never one
    their info already has (under any item), one they dismissed or removed (declined: (key, canonical value)), or one
    the schema's rules for their info don't pass (item_problems). Each: key, label, value, visibility, listing."""
    have = {canonical(v) for i in info for v in i["values"]}
    out, at = [], {}
    for lid, value, visibility in told:
        v = display_form(value) if isinstance(value, str) else ""
        c = canonical(v)
        if not v or c in have or (ABOUT_ME, c) in declined or item_problems(ABOUT_ME, [v]):
            continue
        if c in at:
            if visibility == HIDDEN:
                out[at[c]]["visibility"] = HIDDEN  # hidden wins, as it does in their info
            continue
        at[c] = len(out)
        out.append({"key": ABOUT_ME, "label": agent.label_for(ABOUT_ME), "value": v,
                    "visibility": HIDDEN if visibility == HIDDEN else SHOWN, "listing": lid})
    return out


def set_visibility(info: list, key: str, visibility: str) -> None:
    """The person switches an item shown or hidden: every value of it (the phone's rows, rows_for_phone, each hold the
    values that are all on the other side, so this moves exactly that row). A sensitive item always stays hidden."""
    item = find(info, key)
    if item is None or visibility not in (SHOWN, HIDDEN):
        raise ValueError("No such item.")
    if item["sensitive"] and visibility == SHOWN:
        raise ValueError("A sensitive detail always stays hidden.")
    for v in item["values"]:
        item["vis"][canonical(v)] = visibility
        item["chosen"].add(canonical(v))


def remove(info: list, key: str, removed: set, value=None, visibility=None) -> None:
    """The person removes an item (or one of its values, or the values on one side: its shown or its hidden row). It
    isn't suggested from their listings again; they can always tell their agent again."""
    item = find(info, key)
    if item is None:
        raise ValueError("No such item.")
    gone = [v for v in item["values"] if (value is None or canonical(v) == canonical(value))
            and (visibility is None or visibility_of(item, v) == visibility)]
    if not gone:
        raise ValueError("No such item.")
    removed |= {(key, canonical(v)) for v in gone}
    item["values"] = [v for v in item["values"] if v not in gone]
    for v in gone:
        item["vis"].pop(canonical(v), None)
        item["chosen"].discard(canonical(v))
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
    draft = agent.draft_from_message(text, first_name, age_band, words=words, request=False)  # about them, not a request
    return [{"key": f["key"], "value": f["value"], "visibility": f.get("visibility", SHOWN),
             "compare": f.get("compare", "same"), "steps": f.get("steps", [])}
            for f in rows_of(draft) if not item_problems(f["key"], _values(f["value"]))]


# -- the model agents' info chat (agent_llm.ClaudeAgent.info_respond, agent_openai.OpenAIAgent.info_respond) ----------

INFO_SYSTEM = ("You are the person's own agent in Belong. They are telling you about themselves for their info: a "
               "private profile only they can see, true of them for all their listings, used to suggest new listings. Reply "
               "briefly and warmly in plain words. Save what they say about themselves with the save_info tool: each "
               "item has a name (one to three plain lower-case words naming what it is about them), every short value "
               "they gave, and hidden (true if they asked to keep it hidden). Use these names for where they are "
               "and who they are: city, country, neighborhood, employer, children, travel. Their first name, age band "
               "and gender are account facts (from their account): never ask for them or "
               "save them. Religion, "
               "politics, health and income go under those names and are always hidden. Never save what they want "
               "in someone else, anything about another person, or contact details. If they said nothing about "
               "themselves, don't call the tool. To take something out, put it in remove (its name as their info shows it, and the "
               "value, or an empty value for the whole item). Never say you saved or removed something the tool didn't.")
SAVE_INFO_TOOL = {
    "name": "save_info",
    "description": "Add facts the person said about themselves to their private info (items), and take out what they "
                   "asked to remove (remove).",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["items", "remove"],
                     "properties": {"items": {"type": "array", "items": {
                         "type": "object", "additionalProperties": False, "required": ["name", "values", "hidden"],
                         "properties": {"name": {"type": "string"},
                                        "values": {"type": "array", "items": {"type": "string"}},
                                        "hidden": {"type": "boolean"}}}},
                                    "remove": {"type": "array", "description": "What they asked to take out: the "
                                               "item's name as their info shows it, and one of its values, or an "
                                               "empty value for the whole item. [] if nothing.", "items": {
                         "type": "object", "additionalProperties": False, "required": ["name", "value"],
                         "properties": {"name": {"type": "string"}, "value": {"type": "string"}}}}}},
}
_BUILT_IN_NAMES = {**{canonical(k): k for k in INFO_BUILT_INS}, "income": "income_band"}
# What the person's account already holds from sign-up and the ID check (schema.Person): never an item an agent saves.
# Their phone shows the age band and gender beside their info as account facts.
FROM_ID_CHECK = {"first name": "first name", "age band": "age band", "gender": "gender"}
ACCOUNT_FACT = "is an account fact, so Belong already knows it and it can't be changed here"
UNNAMED = "an item with no name"  # how an entry with no name of its own is said as not done
NO_NAME = "each item needs a name"
NOT_IN_INFO = "your info doesn't have it"


def info_so_far(info: list) -> str:
    """What the person's info holds, for their own agent (it is their agent: it may see their hidden items)."""
    if not info:
        return "Their info is empty so far."
    lines = [f"- {r['label']}: {', '.join(r['values'])} ({r['visibility']})" for r in rows_for_phone(info)]
    return "Their info so far:\n" + "\n".join(lines)


def items_from_model(raw, info=()) -> tuple:
    """A save_info call, read strictly: (rows to add, what was refused and why). Each item is a built-in about them (by
    its name) or an open detail about "me", held to item_problems; anything sensitive is hidden whatever the model said;
    anything else (a wish, another person, an odd shape) is refused, never guessed.

    Merged with their info as it is (info: its items, each with a key and values): a value the item already holds is
    not counted again, so values new to an item are what this call adds, every one of them (no limit on how many values
    an item takes or holds, the owner's choice); each is held to item_problems, and a refused one refuses the item by
    name with its reason, never cut silently. An item whose values are all held already comes back as it is, and the
    caller says it is already there."""
    rows, refused = [], []
    items = raw.get("items") if isinstance(raw, dict) else None
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not isinstance(it.get("name"), str) or not it["name"].strip():
            refused.append((UNNAMED, [NO_NAME]))  # said as not added, never dropped silently
            continue
        name = canonical(it["name"])
        if name in FROM_ID_CHECK:  # an account fact: known already, never kept as an item
            refused.append((it["name"], [f"your {FROM_ID_CHECK[name]} {ACCOUNT_FACT}"]))
            continue
        key = _BUILT_IN_NAMES.get(name) or f"me:{name}"
        values, seen = [], set()
        for v in _values(it.get("values")):  # each value once, as schema.canonical compares it
            if canonical(v) not in seen:
                seen.add(canonical(v))
                values.append(v)
        held = {canonical(v) for i in info if isinstance(i, dict) and i.get("key") == key
                for v in i.get("values") or [] if isinstance(v, str)}
        new = [v for v in values if canonical(v) not in held]
        values = new or values  # all held already: the caller says so, never as something added
        problems = item_problems(key, values)
        if problems:
            refused.append((it["name"], problems))
            continue
        if values:
            hidden = it.get("hidden") is True or _sensitive(key)
            rows.append({"key": key, "value": values, "visibility": HIDDEN if hidden else SHOWN, "compare": "same",
                         "steps": []})
    return rows, refused


def removals_from_model(raw, info: list) -> list:
    """The items a save_info call asks to take out, read strictly against their info as it is: (key, value or None for
    the whole item), each naming an item their info has by its name or label, and a value it holds, or an empty or
    blank value for the whole item. Anything else (a missing or non-string value among them) is ignored, never guessed:
    removals_each names each such entry."""
    out = []
    asked = raw.get("remove") if isinstance(raw, dict) else None
    for it in asked if isinstance(asked, list) else []:
        if not isinstance(it, dict) or not isinstance(it.get("name"), str) or not isinstance(it.get("value"), str):
            continue
        name = canonical(it["name"])
        item = next((i for i in info if canonical(i["label"]) == name or i["key"] == (_BUILT_IN_NAMES.get(name)
                                                                                     or f"me:{name}")), None)
        if item is None:
            continue
        value = it["value"] if it["value"].strip() else None
        if value is not None and canonical(value) not in {canonical(v) for v in item["values"]}:
            continue
        out.append((item["key"], value))
    return out


def removals_each(raw, info: list) -> tuple:
    """A save_info call's removals read one at a time (removals_from_model): (what to take out, the name of each one
    that takes out nothing), so a removal that matches nothing, or isn't one, is said as not done, never dropped."""
    out, unmatched = [], []
    asked = raw.get("remove") if isinstance(raw, dict) else None
    for it in asked if isinstance(asked, list) else []:
        found = removals_from_model({"remove": [it]}, info)
        out += found
        if not found:
            name = it.get("name") if isinstance(it, dict) else None
            unmatched.append(name if isinstance(name, str) and name.strip() else UNNAMED)
    return out, unmatched


def save_result(rows: list, refused: list, info=()) -> str:
    """What the save_info tool answers the model: each item with the values this call added to it, the values it
    already held (info: their info before the call), and each item or value not added, by name, and why, so the model
    can say only what was kept."""
    held = {(i.get("key"), canonical(v)) for i in info if isinstance(i, dict) for v in i.get("values") or []
            if isinstance(v, str)}
    kept, there = [], []
    for r in rows:
        new = [v for v in _values(r["value"]) if (r["key"], canonical(v)) not in held]
        old = [v for v in _values(r["value"]) if (r["key"], canonical(v)) in held]
        if new:
            kept.append(f"{agent.label_for(r['key'])} ({', '.join(new)})")
        if old:
            there.append(f"{agent.label_for(r['key'])} ({', '.join(old)})")
    parts = ["Kept: " + "; ".join(kept) + "." if kept else "Nothing was added."]
    if there:
        parts.append("Already in their info, so not added again: " + "; ".join(there) + ".")
    parts += [f"Not added: {name!r}: {problems[0]}." for name, problems in refused]
    return " ".join(parts)


def info_reply(model_reply, added: list, refused: list, removed=(), saved=False, not_removed=()) -> str:
    """What the info chat says after a turn: the model's own words only when everything it tried was done (nothing
    refused, no removal that took out nothing: not_removed, by name), and, if it saved, its save changed something;
    otherwise (or with no model) what was added, taken out, refused and not taken out, in fixed words, so the reply
    never claims more than happened."""
    if not refused and not not_removed and (added or removed or not saved) and isinstance(model_reply, str) \
            and model_reply.strip():
        return " ".join(model_reply.split())[:1000]
    parts = []
    if added:
        parts.append("Added to your info: " + ", ".join(added) + ".")
    if removed:
        parts.append("Taken out of your info: " + ", ".join(removed) + ".")
    for name, problems in refused:
        parts.append(f"I couldn't add {name!r}: {problems[0]}.")
    for name in not_removed:
        parts.append(f"I couldn't take {name!r} out: {NOT_IN_INFO}.")
    return " ".join(parts) or NOTHING_ADDED


# -- what a person could offer: the fit rule ----------------------------------------------------------------------

def _words(text) -> list:
    return [w for *_, w in agent._text_words(text) if not agent._grammar(w)]


def fitted_values(info: list) -> list:
    """The values that can say what a person could offer: shown, of an item that isn't sensitive and isn't where or who
    they are (INFO_NOT_FITTED). Only shown ones, so nothing made from them shows what they hid."""
    return [v for i in info if not i["sensitive"] and i["key"] not in (*INFO_NOT_FITTED, "offering")
            for v in values_at(i, SHOWN)]


def topics_of(shown: dict) -> list:
    """A listing's shown topics as a list of texts: the broader subjects its person's agent wrote for it, so that
    related requests are found even when their words differ (never a hidden field)."""
    topics = shown.get("topics")
    return [topics] if isinstance(topics, str) else [t for t in topics or () if isinstance(t, str)]


def fit(wanted: str, info: list, topics=()) -> int:
    """How many words of what someone is looking for a value of the person's fitted items says, in some form
    (agent.same_word), grammar aside: a word counts when it is longer than agent.SHORT_WORD + 1 letters, or when it is
    the whole of the person's value (a one-word value). One fixed length rule, no word list. topics: the other
    listing's shown topics (topics_of), read by the same rule when its "looking for" itself fits nothing, so a request
    worded differently from the person's info is still found through the subject its agent named. 0: it doesn't fit."""
    # What a listing offers is a role ("a bookkeeper for small shops"), not a set of words: it fits only someone
    # looking for that role, every word of it (covered), so a learner's role never reads as a skill.
    roles = values_at(find(info, "offering"), SHOWN) if find(info, "offering") else []
    if covered(wanted, roles):
        return len(_words(wanted))
    return _fit_words(wanted, info) or max((_fit_words(t, info) for t in topics), default=0)


def _fit_words(wanted: str, info: list) -> int:
    longer = agent.SHORT_WORD + 1
    found = set()
    own = []
    for v in fitted_values(info):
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
        elif about == "both" and f.visibility == SHOWN and not says_nothing(f) and not _shares(f, info):
            out.append(f)  # what the request shares (its subject, say), that nothing in their info says
    return out


def _shares(f, info: list) -> bool:
    """Does the person's info show one of the values of what the other listing's request shares (a "both" detail),
    exactly (compared canonically, never by words in common): then the would-be listing shares it too. Otherwise their
    agent asks first (missing_wishes)."""
    mine = {canonical(v) for v in fitted_values(info)}
    return any(canonical(v) in mine for v in f.strings())


def candidate(other: Listing, info: list, owner: str, first_name: str, age_band: str, listing_id: str, now: str,
              assume=(), verified_only: bool = False) -> tuple:
    """The listing the person would make from their info for an opportunity: (Listing, its draft rows). What it offers
    is what the other listing looks for, and what it looks for is what that one offers (both shown, its kind "other");
    where they are (a city, preferring the other listing's, its country, how far they'll go) and each detail the other
    listing wishes for that their info has, each with the person's own shown or hidden, so hidden stays hidden. Nothing
    sensitive, nothing else. assume: wished details (Fields) their info lacks, added as the other listing wishes them,
    only to test whether the pair would match once the person says them (never made, never shown). verified_only: what
    a new listing of theirs would start with (their "Always verified people only" setting), so a card is only ever one
    their listing could match."""
    seeking, offering = _shown(other, "offering"), _shown(other, "seeking")
    rows = [{"key": "first_name", "value": first_name, "visibility": SHOWN},
            {"key": "age_band", "value": age_band, "visibility": SHOWN},
            {"key": "kind", "value": "other", "visibility": SHOWN},
            {"key": "seeking", "value": seeking, "visibility": SHOWN},
            {"key": "offering", "value": offering, "visibility": SHOWN}]
    # Their city and country as one of their own places (city, country) that the other listing shows it is near
    # (near_place, the rule looks admits it by), the same city first: never a city of one place with the country of
    # another. With none near (a listing that meets online), each as below.
    near = [p for p in places(info) if near_place(p, other.shown())]
    place = next((p for p in near if canonical(p[0]) == canonical(_shown(other, "city") or "")), near[0] if near else None)
    for key in ("city", "country", "travel"):
        item = find(info, key)
        if item is None:
            continue
        theirs = _shown(other, key)
        value = next((v for v in item["values"] if theirs and canonical(v) == canonical(theirs)), item["values"][0])
        if place is not None and key != "travel":
            value = place[0] if key == "city" else place[1]
        rows.append({"key": key, "value": value, "visibility": visibility_of(item, value)})
    for f in other.fields:
        about, name = split_key(f.key)
        if about != "them" or f.visibility != SHOWN:
            continue
        item = find(info, f"me:{name}")
        if item is not None and not item["sensitive"]:  # its shown values, or else its hidden ones, never mixed
            vis = SHOWN if values_at(item, SHOWN) else HIDDEN
            values = values_at(item, vis)
            values = values[:1] if f.compare == "steps" else values  # their own value on a scale is one step
            rows.append(agent.detail_row("me", name, f.compare, f.steps, values, vis))
    mine = {canonical(v) for v in fitted_values(info)}
    for f in other.fields:  # what the request shares, when their info says it: always shown, as a shared detail is
        about, name = split_key(f.key)
        if about == "both" and f.visibility == SHOWN and not says_nothing(f) and _shares(f, info):
            # Only the values their info shows (_shares' own reading), never one of the other listing's they never gave
            rows.append(agent.detail_row("both", name, f.compare, f.steps,
                                         [v for v in f.strings() if canonical(v) in mine], SHOWN))
    for f in assume:
        about, name = split_key(f.key)
        rows.append(agent.detail_row("both" if about == "both" else "me", name, f.compare, f.steps,
                                     list(f.strings())[:1], SHOWN))
    # What their info shows about them (each of its own details, shown and not sensitive), so the Matchmaker AI can
    # read whether they could give what the other listing looks for.
    have = {r["key"] for r in rows}
    for item in info:
        about, name = split_key(item["key"])
        if about == "me" and not item["sensitive"] and item["key"] not in have and values_at(item, SHOWN):
            rows.append(agent.detail_row("me", name, "same", (), values_at(item, SHOWN), SHOWN))
    fields = []
    for r in rows:
        if is_detail_key(r["key"]):
            fields.append(agent.detail_field(r))
        elif r["value"] not in (None, ""):
            fields.append(Field(r["key"], r["value"], r["visibility"], FIELD_REGISTRY[r["key"]].sensitive))
    # A wish the schema can't read against what they wrote (another scale) is left out rather than refused at entry.
    fields = [f for f in fields if not (f.about and detail_problems([f], "other"))]
    rows = [r for r in rows if not is_detail_key(r["key"]) or any(f.key == r["key"] for f in fields)]
    intent = f"Offering {offering}, for {seeking}."[:500] if offering and seeking else ""
    listing = Listing(person_id=listing_id, intent_text=intent, exactness=0.5, fields=tuple(fields), updated_at=now,
                      owner_id=owner, verified_only=verified_only is True)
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


# -- opportunities: the search, shared by the demo (DemoSession._opportunities) and the simulation (sim.belong_tab) --

OPPORTUNITY_LOOKS = 30  # at most this many listings are tried by the Matchmaker AI each time
WAITING = "waiting"  # ai_pair's answer while the Matchmaker AI's verdict is on its way


def has_live_listing(board, person_id: str) -> bool:
    """Has this person a live, active listing (the Warden's own check, opportunity_own_listing, decides; this only
    spares the search when it would refuse everything)."""
    return any(l.owner == person_id and l.active for l in board.listings())


def looks(board, person_id: str, info: list, offering=(), skip=frozenset(), order=None, keep=None) -> list:
    """The listings worth trying for this person, by structured rules only: active, not dating, by someone else, not
    skipped (their own, dismissed, taken or introduced), showing what it looks for, not exactly what a listing of theirs
    already offers, and near one of their places (near_place) or meeting online. order(listing id) -> a sort key (the
    Matchmaker AI's embedding similarity to their own listings, embedding_order), else board order. Whether they could
    give what it looks for is the Matchmaker AI's (ai_pair), never read here. keep(shown fields): the person's own scope
    (preferences.keeps), read here with the rest, before the cut, so a listing it leaves out never takes the place of
    one it keeps. At most OPPORTUNITY_LOOKS ids."""
    places_ = places(info)
    own = {canonical(o) for o in offering if isinstance(o, str)}
    found = []
    for n, other in enumerate(board.listings()):
        if other.person_id in skip or other.owner == person_id or not other.active:
            continue
        shown = other.shown()
        if shown.get("kind") == "dating" or not isinstance(shown.get("seeking"), str) \
                or canonical(shown["seeking"]) in own:
            continue
        if shown.get("format") != "Online" and not any(near_place(p, shown) for p in places_):
            continue
        if keep is not None and not keep(shown):
            continue
        found.append(((order(other.person_id) if order is not None else 0), n, other.person_id))
    return [pid for *_, pid in sorted(found)[:OPPORTUNITY_LOOKS]]


def embedding_order(matcher, board, mine):
    """A sort key for looks: how close each listing's embedding is to the nearest of these listings of the person's
    own (the Matchmaker AI's own vectors, LLMMatcher.vector_of), best first; None without vectors (board order)."""
    vectors = [v for v in (matcher.vector_of(board, pid) for pid in mine) if v is not None] \
        if matcher is not None and hasattr(matcher, "vector_of") else []
    if not vectors:
        return None

    def key(pid):
        theirs = matcher.vector_of(board, pid)
        if theirs is None:
            return 0.0
        return -max(sum(x * y for x, y in zip(v, theirs)) if len(v) == len(theirs) else 0.0 for v in vectors)
    return key


def judged_as(cand: Listing) -> Listing:
    """The would-be listing as the Matchmaker AI reads it: without the phrase it borrows from the other listing (what it
    offers) and without a description made from it, so whether they could give what that listing looks for is read from
    what their info shows about them."""
    return replace(cand, intent_text="", fields=tuple(f for f in cand.fields if f.key != "offering"))


# Would-be listings a session keeps in its own record for the audit (the newest; the demo trims to this): more than the
# requests the Matchmaker keeps (hybrid.PAYLOADS_KEPT), each of which carries at most one.
DRAFTS_RECORDED = 5_000


def draft_data(listing: Listing) -> dict:
    """A would-be listing as plain data, for the session's own record of what the Matchmaker AI may be asked about
    (leaks.leak_report's drafts, A8): its ids, description, exactness and fields (each with its value, shown or hidden,
    and an open detail's compare, steps and whether it is required)."""
    return {"person_id": listing.person_id, "owner": listing.owner, "intent_text": listing.intent_text,
            "exactness": listing.exactness,
            "fields": [{"key": f.key, "value": list(f.value) if isinstance(f.value, tuple) else f.value,
                        "visibility": f.visibility, "sensitive": f.sensitive, "compare": f.compare,
                        "steps": list(f.steps), "required": f.required} for f in listing.fields]}


def ai_pair(cand: Listing, other: Listing, person, board, matcher, warden=None, record=None):
    """The pair of a would-be listing and one on the board: (Proposal or None, the verdict), WAITING while the
    Matchmaker AI's verdict is on its way, or None without one (no Matchmaker AI, it failed, or the Warden didn't take
    the would-be listing). The verdict is the Matchmaker AI's on judged_as(cand): built here, from the person's own info,
    and registered with the Warden first (warden.expect_draft), the only way a listing off the board can stand in a
    request (exit_judge_request), never from anything the Matchmaker keeps; and kept in the session's own record
    (record: a list, draft_data) for the audit (A8). The Proposal is what the structured bounds and that verdict make of
    the candidate itself, on a scratch board holding just the two (the candidate never goes on the real board): a match
    both ways, never a close one."""
    if matcher is None or getattr(matcher, "judge", None) is None or warden is None:
        return None
    judged = placed(judged_as(cand))
    if not warden.expect_draft(person, judged, board):
        return None
    if record is not None:
        data = draft_data(judged)
        if data not in record[-50:]:
            record.append(data)
    verdict = matcher.ask_pair(board, judged, other.person_id)
    if verdict is None or verdict == WAITING:
        return verdict
    return matcher.proposal_for(board, person, placed(cand), other.person_id, verdict), verdict


def _tested(board, person, first_name: str, info: list, other: Listing, listing_id: str, k_crowd: int, now: str,
            verified_only: bool = False, matcher=None, warden=None, record=None):
    """The would-be listing for that listing and the pair the Matchmaker AI and the bounds make of it: (candidate,
    rows, missing, proposal or None, verdict or None, waiting), as opportunity reads it."""
    missing = missing_wishes(other, info)
    cand, rows = candidate(other, info, person.id, first_name, person.age_band, listing_id, now,
                           verified_only=verified_only)
    tested = cand if not missing else candidate(other, info, person.id, first_name, person.age_band, listing_id, now,
                                                assume=missing, verified_only=verified_only)[0]
    got = ai_pair(tested, other, person, board, matcher, warden, record)
    if got is None or got == WAITING:
        return cand, rows, missing, None, None, got == WAITING
    proposal, verdict = got
    if proposal is not None and missing:  # the reasons as the listing they have stands (the Warden accepts no other)
        proposal = matcher.proposal_for(board, person, placed(cand), other.person_id, verdict)
        if proposal is None:
            return cand, rows, missing, None, verdict, False
    return cand, rows, missing, proposal, verdict, False


def opportunity_possible(warden, board, person, first_name: str, info: list, other: Listing, listing_id: str,
                         k_crowd: int, verified_only: bool = False, matcher=None, record=None) -> bool:
    """Would a card about that listing pass now (the same Matchmaker AI verdict, bounds and Warden checks as
    opportunity), without showing it or counting it (Warden.check_opportunity): what the main agent's one question
    before opportunities are on asks behind (DemoSession._opportunity_ask). Without the Matchmaker AI's verdict, no."""
    cand, _, _, proposal, _, _ = _tested(board, person, first_name, info, other, listing_id, k_crowd,
                                         warden.clock.now(), verified_only, matcher, warden, record)
    return proposal is not None and warden.check_opportunity(proposal, cand, person, board)


def near_place(place, shown: dict) -> bool:
    """Does a listing that shows these fields show it is near this (city, country) of the person's: the same city in
    the same country, or a known distance within MAX_TRAVEL_KM (places.km_between)? Only what it shows is read."""
    city, country = place
    km = km_between(city, country, shown.get("city"), shown.get("country"))
    return km is not None and km <= MAX_TRAVEL_KM


def fitting_value(wanted: str, info: list, topics=()):
    """The value of the person's own shown info that what someone is looking for fits (fit's own rule, one value at a
    time, its topics read the same way when the request itself fits none): the word their info gives for it, or None."""
    roles = values_at(find(info, "offering"), SHOWN) if find(info, "offering") else []
    for role in roles:
        if covered(wanted, [role]):
            return role
    return _fitting(wanted, info) or next(filter(None, (_fitting(t, info) for t in topics)), None)


def _fitting(wanted: str, info: list):
    longer = agent.SHORT_WORD + 1
    want = _words(wanted)
    for v in fitted_values(info):
        words = _words(v)
        if any(agent.same_word(w, x) and (len(w) > longer and len(x) > longer or len(words) == 1 and w == x)
               for w in want for x in words):
            return v
    return None


def opportunity_ask(warden, board, person, first_name: str, info: list, offering, skip, k_crowd: int, asked=frozenset(),
                    keep=None, verified_only: bool = False, matcher=None, order=None, record=None):
    """The main agent's one question before opportunities are on, shared by the demo (DemoSession._opportunity_ask) and
    the simulation (sim.belong_tab), or None. Which listings back it is the Matchmaker AI's alone: each listing worth
    trying (looks, kept by keep(shown fields), the person's own scope) that a card about would pass now
    (opportunity_possible: the Matchmaker AI's verdict, nothing shown, nothing counted; matcher, order: its Matchmaker
    and looks' order; record: the session's own record of would-be listings, ai_pair). Its word is only wording: the
    value of the person's own shown info that names what the first of them looks for (fitting_value), else the fixed
    ASK_ANY, never one already asked about, and the others behind it are those worded the same; one of
    their own places; "many" when the Warden's Demand has what one of them looks for there. Let out only by
    Warden.exit_opportunity_ask. (the sealed OpportunityAsk, the leak audit's record of it: A11, with the listings behind
    it and the board change it was asked at, for A14; presenter side only, never on a phone)."""
    places_ = places(info)
    if not places_:
        return None
    category, place, backing = None, None, []
    for pid in looks(board, person.id, info, offering, skip, order, keep):
        other = board.listing(pid)
        # Wording only: a miss never drops a listing the Matchmaker AI would approve (it is asked about as ASK_ANY).
        word = fitting_value(other.shown()["seeking"], info, topics_of(other.shown())) or ASK_ANY
        if canonical(word) in asked or (category and canonical(word) != canonical(category)):
            continue
        # The place it names is one of theirs that this listing shows it is near (near_place): never a place nobody
        # behind the question is near. A listing near none of their places backs nothing.
        near = [p for p in places_ if near_place(p, other.shown())]
        if not near or (place is not None and place not in near):
            continue
        if opportunity_possible(warden, board, person, first_name, info, other, f"{person.id}-opportunity", k_crowd,
                                verified_only, matcher, record):
            category, place = category or word, place or near[0]
            backing.append(pid)
    if category is None:
        return None
    city, country = place
    demand = {(canonical(e["seeking"]), canonical(e["city"]), canonical(e["country"]))
              for e in warden.demand(board).wanted()}
    backed_by = next((board.listing(b).shown()["seeking"] for b in backing
                      if (canonical(board.listing(b).shown()["seeking"]), canonical(city), canonical(country)) in demand),
                     None)
    role = find(info, "offering")
    words = fitted_values(info) + (values_at(role, SHOWN) if role else [])
    made = warden.exit_opportunity_ask(person, {"category": category, "city": city, "country": country,
                                                "many": backed_by is not None}, places_, words, backing, board)
    if made is None:
        return None
    return made, {**made.to_dict(), "seeking": backed_by if made.many else None, "info": snapshot(info),
                  "backing": [[b, board.listing(b).version] for b in backing], "asked_at": board.changes}


def opportunity(warden, board, person, first_name: str, info: list, other: Listing, listing_id: str, k_crowd: int,
                verified_only: bool = False, matcher=None, record=None):
    """One opportunity, or None: the listing this person would make from their info for that listing (candidate),
    judged by the Matchmaker AI (ai_pair, through matcher) within the structured bounds and let out only by the Warden's
    checks (exit_opportunity). When the other listing wishes for something their info lacks (missing_wishes), it is
    judged as if they'd said it; the Warden checks the listing as their info has it, with the reasons it gives. Without
    the Matchmaker AI's verdict (none, or still on its way), no card. (the sealed Opportunity, the candidate, its draft
    rows, the wishes missing, the leak audit's record of it, the verdict)."""
    cand, rows, missing, proposal, verdict, _ = _tested(board, person, first_name, info, other, listing_id, k_crowd,
                                                        warden.clock.now(), verified_only, matcher, warden, record)
    if proposal is None:
        return None
    made = warden.exit_opportunity(proposal, cand, person, board)
    if made is None:
        return None
    record = {**made.to_dict(), "mine": {f.key: field_to_json(f) for f in cand.fields if f.visibility == SHOWN},
              "info": snapshot(info)}
    return made, cand, rows, missing, record, verdict
