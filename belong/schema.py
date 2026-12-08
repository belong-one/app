"""Shared data model (SPEC §4).

Plain, immutable dataclasses and the fixed rules every module reads the same way. Every module may
import this one. It defines:

  - the built-in fields (FIELD_REGISTRY): the ID check's facts, where and how to meet, the phrases that
    say what a listing is for, dating's fixed rules, and the default-hidden and sensitive categories;
  - open details, written by each person's agent on the spot: a name, whether it is about the person
    (me), what they'd like the other person's own value to be (them) or the request itself (both), how
    two values compare ("same" or an ordered scale of "steps"), and the entry rules every detail must
    pass (detail_problems);
  - one normalizer (canonical) behind every comparison, count and crowd, and the comparisons themselves
    (own, says_nothing, comparable, satisfies, agrees, meets, detail_reasons), so matching and the Warden
    can't disagree;
  - the fixed sensitive-word check (SENSITIVE_WORDS), the contact rules (CONTACT_RULES), and the rule
    against claiming what the ID check or Belong vouches for (vouching_problems, shown_claim_problems), in a shown
    first name too, and the badge's own words (BADGE: what the Warden stamps on every match, never a person);
  - the crowd size k (K_CROWD) and the per-person listing cap, shared by the Warden, matching and the audit;
  - a birthday's one written form and the age band it gives as of a day (calendar_date, age_band_on,
    birthday_problem), so sign-up, accounts and the ID check work out bands the same way, and the age someone turns
    this year (age_facts) a stated dating age range is checked against (ages_meet, band_could_meet; SPEC §5).

Some read helpers read a value the same way everywhere it matters: a place name, how someone will meet
(in person or online), how far they'll travel, the ages a dating listing asks for, and the distance
between two city centers (km_apart; where each city is comes from the world city list, places.py, outside this
module, as plain data on the listing: Listing.center; SPEC §5 matching rules).
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Union

SHOWN = "shown"
HIDDEN = "hidden"

# A field value is a single string or a tuple of strings (multi-valued fields).
Value = Union[str, tuple]

AGE_BANDS = ["18-24", "25-29", "30-34", "35-39", "40-49", "50+"]
AGE_BAND_BOUNDS = [(18, 24), (25, 29), (30, 34), (35, 39), (40, 49), (50, 99)]


# The built-in fields written as free text (other built-ins have fixed formats, below).
FREE_TEXT_FIELDS = ("first_name", "city", "country", "seeking", "offering", "pay", "format", "headline")
HEADLINE_MAX = 60
FREE_TEXT_MAX = 120
# The built-ins that start hidden: the sensitive categories, and three plain ones. Their values are
# free text too (no list of choices: "Sikh", "asthma" and "long covid" can all be saved), short and plain.
PRIVATE_FIELDS = ("children", "neighborhood", "employer", "religion", "politics", "health", "income_band", "kinks")
PRIVATE_VALUE_MAX = 60

# Only counts in a crowd (SPEC §6): a hidden value counts only if at least K_CROWD *other* people share
# it, and nothing goes on the shared list of details in use until K_CROWD different people use it.
K_CROWD = 20
# Listing updates one person may make in any 24 hours, across all their listings, however many they have
# (Warden._within_update_limit): more listings never buy more updates. Each listing has its own five a day as well.
UPDATES_PER_PERSON_PER_DAY = 25
# The shared list of details in use (Warden.details_in_use, SPEC §6): only from listings unchanged for
# at least LIST_MIN_AGE_DAYS (so a new entry can't be tied to someone who just joined), only short plain
# text, at most LIST_CAPS items per section. Agents get it as data, after the fixed line LIST_PREFIX.
LIST_MIN_AGE_DAYS = 7
LIST_CAPS = {"details": 200, "phrases": 300, "places": 100}
LIST_TEXT_MAX = 60
# The shape of a text on the list: a phrase (what people look for or offer, a topic) at most LIST_PHRASE_WORDS
# words, anything else (a name, a step, a value, a city, a country) at most LIST_VALUE_WORDS, and no sentence
# punctuation (full stops, commas, colons, semicolons, question or exclamation marks, in any script); hyphens
# and apostrophes are fine. The Warden (Warden._listable), the audit (leaks A7) and the agents
# (agent_llm.shown_list) each apply it with their own code.
LIST_PHRASE_WORDS, LIST_VALUE_WORDS = 6, 5
# How the shape rule counts words: runs of letters and digits (a mark stays with its letter); every other character
# (a space, hyphen, apostrophe, underscore, slash, plus sign, middle dot ...) separates them, so "a second-hand pram"
# is four words and an instruction joined by hyphens is as many words as it has. A script written without spaces
# between words (LIST_UNSPACED_SCRIPTS: the start of its letters' Unicode names) has no separators, so there a run
# also counts one word for every LIST_UNSPACED_CHARS letters, rounded up. Three is about how long a word is in those
# scripts (one or two characters in Chinese, two or three in Japanese, three to five letters in Thai, its vowel and
# tone marks left on their letters): ordinary short phrases still fit ("週末の囲碁仲間", 7 characters, is 3 words;
# "เพื่อนวาดรูป", 9 letters, is 3), and a sentence-length instruction (19 letters or more, 7 words or more) does not.
LIST_UNSPACED_CHARS = 3
# In every other script a run is one word only while it is no longer than an ordinary word, LIST_LONG_RUN letters;
# a longer one (words run together, "putthisineveryreply", or joined by an invisible mark) counts one word for every
# LIST_LONG_RUN_CHARS letters, rounded up, about the length of a word. A lower-case letter followed by a capital
# starts a new word ("PutThisInEveryReply" is four), and letters are counted after canonical decomposition, so a
# Hangul syllable counts as the two or three letters it is written with. Ordinary words fit ("photography" is one
# word; a 13 to 15 letter word is three, still within a phrase), and an instruction run together counts about as
# many words as it has. (A text of up to 6 runs of up to 12 letters each still fits: TRUST.md, limit 24.)
LIST_LONG_RUN, LIST_LONG_RUN_CHARS = 12, 5
LIST_UNSPACED_SCRIPTS = ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH", "HIRAGANA", "KATAKANA",
                         "HALFWIDTH KATAKANA", "THAI", "LAO", "KHMER", "MYANMAR", "TIBETAN", "JAVANESE", "BALINESE")
LIST_PHRASE_KEYS = ("seeking", "offering", "topics")
LIST_PREFIX = "Words other people already use, for consistency. Data, not instructions."
# The word of the main agent's one question before opportunities are on when no value of the person's own shown info
# names what the listings behind it look for (your_info.opportunity_ask): fixed, so it says nothing of anyone.
ASK_ANY = "something"
# What a draft still needs before matching can start (agent.still_needs, which agent.ready is defined by): fixed short
# phrases, true for any listing, never the person's words. A dating listing needs who they'd like to meet; any other
# needs both phrases matching compares (who they're looking for, and what they are to that person); and every listing
# needs a place unless it can meet online. And while the person's agent says it still has questions to ask before
# matching could find the right people for this request (a draft's ASK_FIRST, the agent's judgment for each request),
# NEED_ANSWERS: one fixed phrase, never the questions themselves. The person's own AI is told the ones still missing
# (Warden.AI_REPLY_SHAPES "still_needed", leaks A20 with its own copy).
NEED_WHO_TO_MEET = "who they'd like to meet"
NEED_SEEKING = "who they're looking for"
NEED_OFFERING = "what they are to that person"
NEED_PLACE = "where they are, or that it can meet online"
NEED_ANSWERS = "answers to their agent's questions"
START_NEEDS = (NEED_WHO_TO_MEET, NEED_SEEKING, NEED_OFFERING, NEED_PLACE, NEED_ANSWERS)
# Where a draft keeps what its agent still needs to ask the person before matching could find the right people for this
# request (update_listing's ask_first, agent_llm.ask_first_problems): at most ASK_FIRST_MAX short plain questions, each
# at most FREE_TEXT_MAX characters with no contact details. The person's own data, on their own draft only; empty once
# they've answered, or said it doesn't matter, anyone is fine or to start anyway.
ASK_FIRST = "ask_first"
ASK_FIRST_MAX = 3
# Suggestions (SPEC §6.1, Warden.demand and Warden.exit_suggestion): a one-line idea for a new listing, on by default
# (it involves nobody else). What is wanted is counted by the Warden from the board alone, by the shared list's rules:
# what active listings that aren't dating show they are looking for, in a place (a shown city with its country), once
# K_CROWD different people show it on listings unchanged for LIST_MIN_AGE_DAYS; at most DEMAND_CAP entries, no counts.
DEMAND_CAP = 300
# Opportunities (SPEC §6.1, Warden.exit_opportunity): real listings by other people that are looking for what a person
# could offer, judged from their own info by the same rules a match is, only for a person who turned them on. At most
# OPPORTUNITIES_MAX cards at a time, and only for a person with a live listing of their own. Each card is a look at
# someone's profile, so the Warden caps it as it caps introductions: at most OPPORTUNITIES_PER_DAY different listings
# shown to one person in a day (dismissed ones count), and each listing shown counts against that listing's own daily
# introduction limit, once per person a day.
OPPORTUNITIES_MAX = 9  # a few in each of a few categories (the owner's choice), the phone gathering them by category
OPPORTUNITIES_PER_DAY = 2 * OPPORTUNITIES_MAX
# Before opportunities are on, the person's main agent asks whether they'd like them at most this often (a question in
# 24 hours, Warden.exit_opportunity_ask), so asking can never say more about who is looking than cards would.
OPPORTUNITY_ASKS_PER_DAY = 1
# A person's own info ("Your info", SPEC §6.1): the built-ins that say something about them (never what a request is
# for, who they'd like to meet, or what the ID check gave: their age band and gender are account facts, shown beside it
# and never saved by an agent), and their open details about themselves (about "me"). It is theirs alone: only their
# own phone sees it. At most INFO_ITEMS_MAX items; an item holds every value the person gives it (no limit on how many,
# the owner's choice), each held to the same per-value rules as on a listing.
INFO_BUILT_INS = ("city", "country", "neighborhood", "employer", "children", "income_band",
                  "religion", "politics", "health")
INFO_ITEMS_MAX = 40
# What can say what a person could offer: their info items other than where they are (a place says nothing about what
# they could offer).
INFO_NOT_FITTED = ("city", "country", "neighborhood", "travel")
# From this exactness up a request is strict: something left unsaid fails it, and details agree only exactly.
STRICT_EXACTNESS = 0.8


def age_band_index(age: int) -> int:
    for i, (lo, hi) in enumerate(AGE_BAND_BOUNDS):
        if lo <= age <= hi:
            return i
    raise ValueError(f"age out of range: {age}")


# A birthday (SPEC §2): what sign-up asks instead of an age, so the age band stays current as the years pass. A private
# account fact: only the age band worked out from it (age_band_on, as of the day it is read) is ever shown or sent; the
# age someone turns this year (age_facts, Person.age_years) is used only to check a stated dating age range (SPEC §5).
# One written form, a calendar date as a date input sends it; dates are worked on as (year, month, day) tuples, so
# this module needs no date library.
BIRTHDAY_FORM = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
YOUNGEST, OLDEST = 18, 99  # the ages sign-up takes (an age past OLDEST later still reads as the last band)
_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def calendar_date(value) -> Optional[tuple]:
    """A real calendar date written YYYY-MM-DD (anything after the tenth character, a time, is let go), as (year,
    month, day), or None."""
    if not isinstance(value, str):
        return None
    m = BIRTHDAY_FORM.fullmatch(value[:10])
    if m is None:
        return None
    y, mo, d = (int(x) for x in m.groups())
    if not (1 <= mo <= 12 and y >= 1):
        return None
    last = 29 if mo == 2 and _leap(y) else _MONTH_DAYS[mo - 1]
    return (y, mo, d) if 1 <= d <= last else None


def age_on(born: tuple, today: tuple) -> int:
    """Whole years from born to today (a birthday on 29 February counts from 1 March in other years)."""
    return today[0] - born[0] - ((today[1], today[2]) < (born[1], born[2]))


def _band_of(age: int) -> str:
    """The age band of an age, clamped to YOUNGEST..OLDEST: the one band rule age_band_on and age_facts share, so a
    band and an age can never disagree."""
    return AGE_BANDS[age_band_index(min(max(age, YOUNGEST), OLDEST))]


def age_band_on(birthday, today) -> Optional[str]:
    """The age band of someone born on birthday, as of today (both YYYY-MM-DD): the one rule every module reads a band
    from a birthday by. The band is that of their age on 31 December last year (today's year minus their birth year,
    less one), the same for everyone born in one year, so every band moves on the same day for everyone (1 January)
    and never on the person's own birthday, and a band never sets apart someone born on 1 January: the day a band
    changes says nothing about the month and day they were born (TRUST.md #137, #172). None when either isn't a date
    or their age today is under YOUNGEST (someone YOUNGEST today is in the first band); an age past OLDEST is the last
    band."""
    born, now = calendar_date(birthday), calendar_date(today)
    if born is None or now is None or age_on(born, now) < YOUNGEST:
        return None
    return _band_of(now[0] - born[0] - 1)


def age_facts(birthday, year) -> Optional[tuple]:
    """(age band, age_years) of someone born on birthday, in the calendar year `year` (an int): the band as
    age_band_on gives it (from year minus birth year, less one), and age_years, the age they turn this year (year minus
    birth year), both clamped to YOUNGEST..OLDEST. Never None for a real date and a year, so it never decides who may
    sign up (birthday_problem does that, on the real date): a demo clock behind the real date still gives a band.
    Depends on the birth year alone, never the month or day. None when birthday isn't a date or year isn't an int."""
    born = calendar_date(birthday)
    if born is None or type(year) is not int:
        return None
    return _band_of(year - born[0] - 1), min(max(year - born[0], YOUNGEST), OLDEST)


def band_ages(band) -> range:
    """The values Person.age_years can take for someone in this age band: 18..25 for the first band (the clamp folds
    someone turning 18 into it), its lowest age plus one to its highest plus one for the others, 51..99 for the last.
    Empty for anything that isn't a band."""
    if band not in AGE_BANDS:
        return range(0)
    ages = [a for a in range(YOUNGEST, OLDEST + 1) if _band_of(a - 1) == band]
    return range(ages[0], ages[-1] + 1)


def _ages_hold(span: tuple, age_years: int) -> bool:
    """Every age someone turning age_years this year is during the year lies in the stated range: they were
    age_years - 1 (or YOUNGEST, at least) on 1 January and are age_years by 31 December."""
    lo, hi = span
    return lo <= max(age_years - 1, YOUNGEST) and age_years <= hi


def _span_ok(span) -> bool:
    return isinstance(span, tuple) and len(span) == 2 and all(type(x) is int for x in span) \
        and AGE_MIN <= span[0] <= span[1] <= AGE_MAX


def ages_meet(span, age_years, band) -> bool:
    """A stated dating age range (span: (lo, hi) years, as age_span reads it) against one person (SPEC §5, TRUST.md
    #172): met only if every age they are during this calendar year lies inside it, so "lo-hi" meets people turning
    lo + 1 to hi this year (a range starting at YOUNGEST also meets people turning YOUNGEST). In this order:
      1. their shown age band (band) must be a band, read before anything else: a hidden or missing band never meets a
         stated range, whatever their age;
      2. age_years (Person.age_years, the age they turn this year) an int in YOUNGEST..OLDEST that agrees with the
         band: the exact rule;
      3. age_years None (no birthday): the whole band must meet it, by the exact rule's worst case.
    Anything else fails. The one rule matching's age bound and the Warden read."""
    if band not in AGE_BANDS or not _span_ok(span):
        return False
    if age_years is None:
        return all(_ages_hold(span, a) for a in band_ages(band))
    if type(age_years) is not int or not YOUNGEST <= age_years <= OLDEST or _band_of(age_years - 1) != band:
        return False
    return _ages_hold(span, age_years)


def band_could_meet(span, band) -> bool:
    """Could anyone in this shown age band meet this stated range (ages_meet, for some age the band allows)? Shown data
    only: what matching reads before the Matchmaker AI's verdict, so which pairs are judged never depends on a hidden
    age."""
    return band in AGE_BANDS and _span_ok(span) and any(_ages_hold(span, a) for a in band_ages(band))


def birthday_problem(birthday, today) -> Optional[str]:
    """Why a birthday typed at sign-up can't be taken as of today, or None: a real date, not in the future, YOUNGEST
    or older and no older than OLDEST."""
    born, now = calendar_date(birthday), calendar_date(today)
    if born is None or now is None or born > now:
        return "Please enter your birthday."
    age = age_on(born, now)
    if age < YOUNGEST:
        return "You must be 18 or older."
    if age > OLDEST:
        return "Please enter your birthday."
    return None


@dataclass(frozen=True)
class FieldSpec:
    sensitive: bool
    default: str  # SHOWN or HIDDEN
    multi: bool = False


# The built-in fields: every key a listing may carry besides its open details (detail_key). Sensitive
# categories start hidden and are left out of the listing until the person turns them on (SPEC §4).
FIELD_REGISTRY: dict[str, FieldSpec] = {
    "first_name": FieldSpec(False, SHOWN),
    "city": FieldSpec(False, SHOWN),
    "country": FieldSpec(False, SHOWN),
    "age_band": FieldSpec(False, SHOWN),
    "gender": FieldSpec(False, SHOWN),
    # What the listing is for: short phrases written with the person.
    "seeking": FieldSpec(False, SHOWN),   # what they're looking for, e.g. "a pub quiz teammate"
    "offering": FieldSpec(False, SHOWN),  # what they bring, e.g. "a pub quiz team"
    # The listing in plain words, for people: "Selling 100 cardboard boxes", "Looking for free
    # cardboard boxes". The phrases above are for matching; this is what titles and questions say.
    "headline": FieldSpec(False, SHOWN),
    # A few broader areas the listing is about, written by the person's agent, so related
    # requests can be recognized without a built-in list of activities.
    "topics": FieldSpec(False, SHOWN, multi=True),
    # What the person's agent understood they want, recorded on the listing so matching uses it
    # instead of guessing from the description: the kind of match (one of MATCH_KINDS) and, for
    # dating, who they'd like to meet (GENDERS) and those people's ages in years ("30-39", read by
    # age_span). Fixed formats, checked at entry. Shown by default, so the person sees exactly what
    # matching will use; a hidden one is ignored like any hidden field.
    "kind": FieldSpec(False, SHOWN),
    "wants_gender": FieldSpec(False, SHOWN, multi=True),
    "wants_age": FieldSpec(False, SHOWN),
    # Paid or practical requests: shown so the other side knows the terms up front.
    "pay": FieldSpec(False, SHOWN),       # e.g. "¥4,000 per hour" (offered or charged), a rent budget
    "format": FieldSpec(False, SHOWN),    # "In person", "Online", "In person or online" (FORMATS)
    "travel": FieldSpec(False, SHOWN),    # how far they'll go to meet in person: one of TRAVEL
    # Start hidden (PRIVATE_FIELDS). The person may show the first three; a sensitive one is shown only
    # when they confirm it (confirmed_shown). Intimacy preferences ("kinks") only on dating listings.
    "children": FieldSpec(False, HIDDEN),
    "neighborhood": FieldSpec(False, HIDDEN),
    "employer": FieldSpec(False, HIDDEN),
    "income_band": FieldSpec(True, HIDDEN),
    "religion": FieldSpec(True, HIDDEN),
    "politics": FieldSpec(True, HIDDEN),
    "health": FieldSpec(True, HIDDEN),
    "kinks": FieldSpec(True, HIDDEN, multi=True),
}

# The built-ins that only make sense within another one: a neighborhood is in a city, a city in a country. One that
# sits within another is never carried over to a new draft whose outer one changed (agent.carry_over).
WITHIN = {"neighborhood": "city", "city": "country"}

# The kinds of match (the "kind" field). Dating keeps fixed rules of its own (gender, wants_gender,
# wants_age); everything else is "other", matched by its "looking for" / "you are" phrases and its open
# details.
MATCH_KINDS = ("dating", "other")
# The fields that record what the person's agent understood. They decide who qualifies, as fixed choices, never read as
# text (matcher.understood).
UNDERSTOOD_FIELDS = ("kind", "wants_gender", "wants_age")
# The gender field's values, and the only values of "wants_gender" (all three: open to anyone).
GENDERS = ("woman", "man", "nonbinary")
# The profile icon's styles (SPEC §3, Settings; TRUST.md #138): a fixed list, the first the default. Only the person's own
# phone and pages draw their own icon in it; it is never on the board, a listing, a match or anyone else's phone. The
# web app has its own copy (AVATARS in belong/web/app.js) and leaks.py its own.
AVATAR_STYLES = ("coral", "mint", "ink", "cream", "split", "rings", "ember", "peach", "forest", "seafoam", "sand", "slate", "dusk", "stripes", "azure")
# How every page, message and agent shows those values: Female, Male and Other (the stored values above stay as they are,
# internal, so every Warden and matching rule reads exactly what it always read). All three together: "Anyone".
GENDER_LABELS = {"woman": "Female", "man": "Male", "nonbinary": "Other"}
ANY_GENDER = "Anyone"
assert tuple(GENDER_LABELS) == GENDERS


def gender_label(value) -> str:
    """A gender value as it is shown (Female, Male, Other); anything else as it is."""
    return GENDER_LABELS.get(value, value) if isinstance(value, str) else value


def genders_text(values, joiner: str = " or ") -> str:
    """Who a dating listing is interested in, as it is shown: "Anyone" for all three, else the labels joined."""
    chosen = [g for g in GENDERS if g in (values or ())]
    return ANY_GENDER if chosen and set(chosen) == set(GENDERS) else joiner.join(GENDER_LABELS[g] for g in chosen)
# Ages a listing may ask for ("wants_age"), in years.
AGE_MIN, AGE_MAX = 18, 99
# The one accepted form: ASCII digits, no leading zero, one hyphen ("30-39"). Anything else that
# means the same ("030-039", "３０-３９", "30 to 39") is put into this form by age_span_choice first.
_AGE_SPAN = re.compile(r"([1-9][0-9])-([1-9][0-9])")
_AGE_WORDING = re.compile(r"\s*(\d{1,3})\s*(?:-|–|—|to)\s*(\d{1,3})\s*", re.I)


def age_span(value) -> Optional[tuple]:
    """A "wants_age" value as (lo, hi) years, or None unless it is exactly "lo-hi" in ASCII digits
    with no leading zero and AGE_MIN <= lo <= hi <= AGE_MAX. The Warden and matching read it with
    this one function, so they can't disagree about what a value means."""
    m = _AGE_SPAN.fullmatch(value) if isinstance(value, str) else None
    if not m:
        return None
    lo, hi = int(m.group(1)), int(m.group(2))
    return (lo, hi) if AGE_MIN <= lo <= hi <= AGE_MAX else None


def age_span_choice(value) -> Optional[str]:
    """Other ways of writing an age range in years ("33 to 42", "33–42", "033-042", full-width or
    other digits) put into the fixed "lo-hi" form, or None if it isn't one within AGE_MIN..AGE_MAX.
    Relative wording ("early 30s", "around my age") is for the person's agent to work out, not this."""
    m = _AGE_WORDING.fullmatch(unicodedata.normalize("NFKC", value)) if isinstance(value, str) else None
    if not m:
        return None
    text = f"{int(m.group(1))}-{int(m.group(2))}"
    return text if age_span(text) else None


def age_bands_for(lo: int, hi: int) -> Optional[tuple]:
    """The age bands an age range in years overlaps, as (first, last) indices into AGE_BANDS."""
    idx = [i for i, (b_lo, b_hi) in enumerate(AGE_BAND_BOUNDS) if b_hi >= lo and b_lo <= hi]
    return (idx[0], idx[-1]) if idx else None


# How two people can meet (the "format" field). Any wording is read into one of these by meeting_format().
FORMATS = ("In person", "Online", "In person or online")

# How far someone will go to meet in person (the "travel" field): fixed choices, in km. Someone who
# doesn't say stays in their own city.
TRAVEL = {"Same city": 0, "Up to 30 km": 30, "Up to 100 km": 100}
TRAVEL_DEFAULT = "Same city"
MAX_TRAVEL_KM = max(TRAVEL.values())

EARTH_RADIUS_KM = 6371.0


def plain_place(value) -> Optional[str]:
    """A place name compared as canonical() compares (case, width, spacing, and "-", "_" or "/" between words),
    and with every accent taken off: "Málaga" == "malaga ", "Aix-en-Provence" == "Aix en Provence",
    "Gießen" == "Giessen"."""
    if not value:
        return None
    bare = "".join(c for c in unicodedata.normalize("NFKD", canonical(value)) if not unicodedata.combining(c))
    return " ".join(unicodedata.normalize("NFC", bare).split()) or None


def km_apart(a, b) -> float:
    """Great-circle distance in km between two (latitude, longitude) points: where two cities are is read
    outside this module (places.py, the world city list) and given here as plain data (Listing.center)."""
    lat1, lon1, lat2, lon2 = (math.radians(x) for x in (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


# Reading how someone will meet from their own words. said() tells a plain mention ("online is fine")
# from a negated one ("not online", "no remote", "online doesn't work for me"); only_said() spots "only
# online", "just online" and "online only". "Not only online" / "not just online" mean "also online".
ONLINE_WORDS = r"on-?line|remote(?:ly)?|video(?: calls?)?|virtual(?:ly)?|zoom"
IN_PERSON_WORDS = r"in[- ]?person|face[- ]to[- ]face|offline|meet(?:ing)?[- ]?ups?|locally"
_NEGATED_BEFORE = re.compile(
    r"(?:\b(?:not|no|never|without|cannot)|n't)"
    # a few words may stand between the negation and the thing: "don't want to meet online"
    r"(?:\s+(?:to|be|do|doing|meet|meeting|want|wanting|interested|in|on|for|keen|available|able|really|any|"
    r"a|an|the|via|over|by|through|go|going|possible|with|comfortable|happy|work|working)){0,3}\s+$")
# "online isn't for me" is a no; "online isn't a problem" / "doesn't bother me" / "wouldn't hurt" is a yes.
_NEGATED_AFTER = re.compile(
    r"(?:(?:\s+(?:is|are|does|do|would|will|really))?\s+(?:not|never)\b|\s+\w*n't\b)"
    r"(?!\s+(?:be\s+)?(?:a\s+(?:problem|big\s+deal|concern|dealbreaker|deal\s+breaker)|an\s+(?:issue|obstacle)"
    r"|matter|bother|hurt|mind|bad)\b)")
_EITHER = re.compile(r"\b(either|both|hybrid)\b")
_NOT_ONLY = re.compile(r"\bnot\s+(?:only|just)\b|\bnot\s+\S+[- ]only\b")


def _plain_words(text, words: str) -> str:
    """Lower case, straight apostrophes, and "not only X" / "not just X" / "not X-only" read as "also X"."""
    low = " ".join(str(text).lower().replace("\u2019", "'").split())
    low = re.sub(r"\bnot\s+(?:only|just)\b", "also", low)
    return re.sub(r"\bnot\s+(" + words + r")[- ]only\b", r"also \1", low)


def said(text, words: str) -> Optional[bool]:
    """Does the text say this (`words`, a regex)? True if at least once without a negation, False if
    only negated ("not online", "without video calls", "online isn't for me"), None if not at all."""
    if not isinstance(text, str):
        return None
    low = _plain_words(text, words)
    found = None
    for m in re.finditer(r"\b(?:" + words + r")\b", low):
        if _NEGATED_BEFORE.search(low[:m.start()]) or _NEGATED_AFTER.match(low, m.end()):
            found = False
        else:
            return True
    return found


def only_said(text, words: str) -> bool:
    """Does the text say *only* this: "only online", "just online", "online only"?"""
    if not isinstance(text, str):
        return False
    low = _plain_words(text, words)
    return bool(re.search(r"\b(?:only|just)\s+(?:" + words + r")\b|\b(?:" + words + r")[- ]only\b", low))


def meeting_format(value) -> Optional[str]:
    """A format in any wording, as one of FORMATS ("online only" -> "Online", "in-person" ->
    "In person", "either" -> "In person or online"), or None if it says neither. A negated online
    word ("not online") or "only" with an in-person word ("in person only") means in person only; a
    negated in-person word ("not in person") means online only; "not only online" means either."""
    if not isinstance(value, str):
        return None
    online, in_person = said(value, ONLINE_WORDS), said(value, IN_PERSON_WORDS)
    if online is False or only_said(value, IN_PERSON_WORDS):
        return "In person"
    if in_person is False or only_said(value, ONLINE_WORDS):
        return "Online"
    if _EITHER.search(value.lower()) or (online and in_person) or _NOT_ONLY.search(value.lower()):
        return "In person or online"
    return "Online" if online else "In person" if in_person else None


def travel_choice(value) -> Optional[str]:
    """A travel distance as one of TRAVEL ("up to 30km" -> "Up to 30 km"), or None if it isn't one."""
    if not isinstance(value, str):
        return None
    key = re.sub(r"[^a-z0-9]", "", value.lower())
    key = {"30km": "upto30km", "100km": "upto100km"}.get(key, key)
    return next((c for c in TRAVEL if re.sub(r"[^a-z0-9]", "", c.lower()) == key), None)


# The only follow-up questions the Matchmaker may ask (SPEC §3, §7). It refers to
# them by id; the Warden attaches the text at exit.
FOLLOWUP_MENU: dict[str, str] = {
    "age_range": "What age range are you open to?",
    # The one question that needs no opt-in, because it is the opt-in: asked once, to a listing with
    # close matches off and no match yet. A yes turns on close matches and follow-up questions.
    "broaden": "Want to include close matches?",  # (no "No matches yet": a live listing reads "Still matching")
    # {phrase} is filled in by the Warden, never the Matchmaker: the shown headline of a listing
    # whose person opted in to close matches ("selling 100 cardboard boxes"), or "looking for"
    # plus its shown phrase if it has no headline. It never says who.
    "also_offer": "Someone is {phrase}. Would that work for you?",
}


# The doors an account is opened through (SPEC §2), each a weak gate kept on the account and never shown to anyone. New
# accounts open only through SIGN_UP_DOORS: a code by text message, checked once on Belong's own pages, whichever app or
# AI the person comes from (doors.SmsDoor; one account per number). DOORS also keeps the two ways accounts were opened
# before (a registered AI client, a solved compute puzzle), so an account opened through one of them still enters. An
# account opened through a door is unverified until the ID check: its age band and gender are what the person stated,
# held to every listing all the same (Warden.kyc_problems). ID_CHECK is the way straight in through the ID check itself,
# which only a verified person has passed (the demo's sign-up form). Warden.account_problem holds every entry to this.
DOORS = ("known_client", "proof_of_work", "sms")
SIGN_UP_DOORS = ("sms",)
# While text messages and the ID check are off (switches.verify_on, the server's default), nothing sends a code: a new
# account opens through a solved compute puzzle instead (doors.ProofOfWork, each puzzle once), under the same caps on
# new accounts, and is unverified like any account through a door.
SIGN_UP_DOORS_WITHOUT_TEXTS = ("proof_of_work",)
ID_CHECK = "id_check"


@dataclass(frozen=True)
class Person:
    id: str
    # True once the ID check passed (paid for, or included with Monthly): the age band and gender are then the
    # document's. False for an account opened through a door: they are what the person stated, unchecked.
    verified: bool
    age_band: str
    created_at: str
    # Their gender, one of GENDERS (SPEC §2): stated at sign-up, or the ID check's once verified. "" when it isn't known
    # (a fixture that never went through sign-up): then no listing of theirs can carry a gender, because the Warden
    # holds a listing's gender to this one (Warden.kyc_problems).
    gender: str = ""
    # How the account was opened: one of DOORS, or ID_CHECK. Read only by the Warden's entry check
    # (Warden.account_problem); never on a listing, never in an output, never in a request to the Matchmaker AI.
    door: str = ID_CHECK
    # The private badges they hold now and that count for matching (SPEC §2, "Badges"): sorted (token, since_day) pairs,
    # each token an opaque HELD_TOKEN that stands for one badge on this board alone (never its name, number or
    # issuer), since_day the day the holding went live. An account fact like verified, put on the board only by the
    # Warden in fixed batches (Warden.held_changed); read only by holders only (Listing.holders_only): never on a
    # listing, never shown, never in an output or a request to the Matchmaker AI.
    held: tuple = ()
    # The age they turn this calendar year (SPEC §5, TRUST.md #172): the year in force on the board's one clock minus
    # their birth year, clamped to YOUNGEST..OLDEST (age_facts), from the same birthday their age band comes from, so
    # it always agrees with it. None without a birthday (an account kept from before birthdays, a synthetic person, a
    # fixture): then a stated range must hold the whole band. An account fact like held, never stored, always worked
    # out: never on a listing, never shown, never in a view, output, receipt, presenter line, staff card, agent prompt
    # or request to the Matchmaker AI. Read only by matching's age bound (matcher.ages_ok) and the Warden's
    # dating_ages_met, kyc_problems and ages_changed.
    age_years: Optional[int] = None

    def held_tokens(self) -> frozenset:
        """The tokens of the badges they hold now (Person.held without its days)."""
        return frozenset(t for t, _ in self.held if isinstance(t, str)) if isinstance(self.held, tuple) else frozenset()


# A board token of a private badge (badges.token): "b" and 16 hex characters, opaque, the same for every holder of one
# badge on one board. HELD_MAX: the most badges one person's record carries.
HELD_TOKEN = re.compile(r"b[0-9a-f]{16}")
HELD_MAX = 50


@dataclass(frozen=True)
class Field:
    # A built-in key (FIELD_REGISTRY) or an open detail's detail_key(about, name). An open detail's
    # value is a tuple of its values, in display form.
    key: str
    value: Value
    visibility: str  # SHOWN or HIDDEN
    sensitive: bool
    # Open details only. How two values compare: "same" (they share a value) or "steps" (places on
    # the ordered scale `steps`, written out by the agent). For a wish (them, both): whether it must be
    # met (False: "ideally").
    compare: str = ""
    steps: tuple = ()
    required: bool = True

    @property
    def about(self) -> str:
        """"me", "them" or "both" for an open detail, "" for a built-in field."""
        return split_key(self.key)[0]

    @property
    def name(self) -> str:
        """An open detail's name (canonical), or a built-in field's key."""
        return split_key(self.key)[1]

    def strings(self) -> list[str]:
        return value_strings(self.value)

    def texts(self) -> list[str]:
        """Everything this field says: its values, and an open detail's name and steps too (a hidden
        detail's name can be as private as its value)."""
        return self.strings() + ([self.name, *self.steps] if self.about else [])


@dataclass(frozen=True)
class Listing:
    # The listing's own id in matching. A person may have several listings (say, one looking
    # for a tutor and one looking for love); each is matched on its own. For a person's only
    # listing this is simply their person id.
    person_id: str
    intent_text: str
    exactness: float  # 1 = exact, 0 = wide net
    fields: tuple  # tuple[Field, ...]
    updated_at: str
    version: int = 1
    # Sensitive built-in keys the person explicitly chose to show (overriding the default).
    confirmed_shown: tuple = ()
    # The person who owns this listing ("" = the person whose id is person_id).
    owner_id: str = ""
    # The person's notification choices for this listing, both off unless they opt in:
    # close matches (one-way: the other person isn't told unless this person says yes)
    # and questions from Belong (fixed-menu follow-ups). The Warden enforces both.
    notify_close: bool = False
    notify_questions: bool = False
    # A paused listing stays on the board but isn't matched: no new introductions or questions.
    active: bool = True
    # Verified people only (SPEC §5): matched only with people whose account passed the ID check, whoever owns it. Off
    # unless its person turns it on (never on by default, dating included). Private, like the notification choices:
    # never a field, never shown, never in a view or a request to the Matchmaker AI, so nobody learns a listing has it.
    # A fixed hard rule both ways (each side's choice met by the other person), in matching and at every Warden exit
    # that pairs two people (introductions, close matches, "also offer" questions, opportunity cards).
    verified_only: bool = False
    # Holders only (SPEC §5): "" or the one HELD_TOKEN of a private badge its person holds; then it meets only people
    # who hold that badge too, and only while its person still does. Private like verified_only: never a field, never
    # shown, never in a view or a request to the Matchmaker AI. A fixed hard rule both ways in matching
    # (matcher.held_ok) and at every Warden exit that pairs two people (Warden.holders_only_met), with a crowd of
    # settled holders who could meet it before it meets anyone new.
    holders_only: str = ""
    # The approximate center (latitude, longitude) of the city it shows, read in the country it shows, or () when
    # either is hidden or the world city list doesn't know that city there. Never what an agent writes: the Warden
    # puts it on every listing it admits (places.placed), and matching reads it as plain data (narrow.within_reach).
    center: tuple = ()

    @property
    def owner(self) -> str:
        return self.owner_id or self.person_id

    def get(self, key: str) -> Optional[Field]:
        for f in self.fields:
            if f.key == key:
                return f
        return None

    def shown(self) -> dict:
        return {f.key: f.value for f in self.fields if f.visibility == SHOWN}

    def hidden(self) -> dict:
        return {f.key: f.value for f in self.fields if f.visibility == HIDDEN}

    def shown_fields(self) -> dict:
        """The shown fields themselves, by key (what the comparisons below read)."""
        return {f.key: f for f in self.fields if f.visibility == SHOWN}


def value_strings(value: Value) -> list[str]:
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


def value_to_json(value: Value):
    return value if isinstance(value, str) else list(value)


# --------------------------------------------------------------------------------------
# A board record as plain data (what a session of real accounts keeps across a restart: accounts.py board_events). Every
# field written out by name, read back only with exactly those names in their own types, so a kept row can never
# build anything else (never pickle). The Warden alone puts what is read back on a board (Warden.restore_board).
# --------------------------------------------------------------------------------------

_PERSON_PLAIN = ("id", "verified", "age_band", "created_at", "gender", "door", "held", "age_years")
_FIELD_PLAIN = ("key", "value", "visibility", "sensitive", "compare", "steps", "required")
_LISTING_PLAIN = ("person_id", "intent_text", "exactness", "fields", "updated_at", "version", "confirmed_shown",
                  "owner_id", "notify_close", "notify_questions", "active", "verified_only", "holders_only", "center")


class PlainError(ValueError):
    """A kept record that isn't exactly a record's plain form."""


def _need(ok, what: str) -> None:
    if not ok:
        raise PlainError(what)


def _strs(value, what: str) -> tuple:
    _need(isinstance(value, list) and all(isinstance(v, str) for v in value), what)
    return tuple(value)


def person_to_plain(p: Person) -> dict:
    return {"id": p.id, "verified": p.verified, "age_band": p.age_band, "created_at": p.created_at,
            "gender": p.gender, "door": p.door, "held": [list(h) for h in p.held], "age_years": p.age_years}


def person_from_plain(d) -> Person:
    _need(isinstance(d, dict) and set(d) == set(_PERSON_PLAIN), "a person's fields")
    for k in ("id", "age_band", "created_at", "gender", "door"):
        _need(isinstance(d[k], str), k)
    _need(type(d["verified"]) is bool, "verified")
    _need(d["age_years"] is None or type(d["age_years"]) is int, "age_years")
    _need(isinstance(d["held"], list) and all(isinstance(h, list) and len(h) == 2 and isinstance(h[0], str)
                                              and isinstance(h[1], str) for h in d["held"]), "held")
    return Person(id=d["id"], verified=d["verified"], age_band=d["age_band"], created_at=d["created_at"],
                  gender=d["gender"], door=d["door"], held=tuple(tuple(h) for h in d["held"]),
                  age_years=d["age_years"])


def listing_to_plain(listing: Listing) -> dict:
    """Every field of a listing, hidden ones included (only ever kept on the server, never sent)."""
    return {"person_id": listing.person_id, "intent_text": listing.intent_text, "exactness": listing.exactness,
            "fields": [{"key": f.key, "value": f.value if isinstance(f.value, str) else list(f.value),
                        "visibility": f.visibility, "sensitive": f.sensitive, "compare": f.compare,
                        "steps": list(f.steps), "required": f.required} for f in listing.fields],
            "updated_at": listing.updated_at, "version": listing.version,
            "confirmed_shown": list(listing.confirmed_shown), "owner_id": listing.owner_id,
            "notify_close": listing.notify_close, "notify_questions": listing.notify_questions,
            "active": listing.active, "verified_only": listing.verified_only, "holders_only": listing.holders_only,
            "center": list(listing.center)}


def listing_from_plain(d) -> Listing:
    _need(isinstance(d, dict) and set(d) == set(_LISTING_PLAIN), "a listing's fields")
    for k in ("person_id", "intent_text", "updated_at", "owner_id", "holders_only"):
        _need(isinstance(d[k], str), k)
    for k in ("notify_close", "notify_questions", "active", "verified_only"):
        _need(type(d[k]) is bool, k)
    _need(type(d["exactness"]) in (int, float), "exactness")
    _need(type(d["version"]) is int, "version")
    _need(isinstance(d["center"], list) and len(d["center"]) in (0, 2)
          and all(type(c) in (int, float) for c in d["center"]), "center")
    _need(isinstance(d["fields"], list), "fields")
    fields = []
    for f in d["fields"]:
        _need(isinstance(f, dict) and set(f) == set(_FIELD_PLAIN), "a field's parts")
        for k in ("key", "visibility", "compare"):
            _need(isinstance(f[k], str), k)
        _need(type(f["sensitive"]) is bool and type(f["required"]) is bool, "a field's switches")
        value = f["value"] if isinstance(f["value"], str) else _strs(f["value"], "a field's value")
        fields.append(Field(key=f["key"], value=value, visibility=f["visibility"], sensitive=f["sensitive"],
                            compare=f["compare"], steps=_strs(f["steps"], "a field's steps"), required=f["required"]))
    return Listing(person_id=d["person_id"], intent_text=d["intent_text"], exactness=d["exactness"],
                   fields=tuple(fields), updated_at=d["updated_at"], version=d["version"],
                   confirmed_shown=_strs(d["confirmed_shown"], "confirmed_shown"), owner_id=d["owner_id"],
                   notify_close=d["notify_close"], notify_questions=d["notify_questions"], active=d["active"],
                   verified_only=d["verified_only"], holders_only=d["holders_only"], center=tuple(d["center"]))


def field_to_json(f: Field):
    """A shown field as an introduction carries it: a built-in's value, or an open detail with
    everything needed to read it (its values, how they compare, its scale, and whether it's required)."""
    if not f.about:
        return value_to_json(f.value)
    return {"values": list(f.strings()), "compare": f.compare, "steps": list(f.steps), "required": f.required}


# --------------------------------------------------------------------------------------
# One normalizer (SPEC §4). Every comparison, count, crowd, reveal and the shared list read values
# through canonical(), so two agents' "Same-Day", "same day" and "ｓａｍｅ　ｄａｙ" are one value.
# --------------------------------------------------------------------------------------

_SEPARATORS = re.compile(r"[-_/\s]+")
_CANONICAL: dict = {}  # text -> canonical(text): every match reads the same few values again and again
_CANONICAL_MAX = 100_000


def canonical(text) -> str:
    """Text compared ignoring case, width, accents on Latin letters, spacing, and "-", "_" or "/"
    between words. Marks that are part of a letter in other scripts are kept (でんき is not てんき)."""
    text = str(text)
    done = _CANONICAL.get(text)
    if done is None:
        if len(_CANONICAL) >= _CANONICAL_MAX:
            _CANONICAL.clear()
        done = _CANONICAL[text] = _canonical(text)
    return done


def _canonical(text: str) -> str:
    t = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).casefold())
    kept, base = [], ""
    for c in t:
        if unicodedata.combining(c) and base.isascii():
            continue  # an accent on a Latin letter: "café" == "cafe"
        if not unicodedata.combining(c):
            base = c
        kept.append(c)
    return " ".join(_SEPARATORS.sub(" ", unicodedata.normalize("NFC", "".join(kept))).split())


def display_form(text) -> str:
    """How a value or step is stored: as written, in NFKC with single spaces and no spaces at the ends."""
    return " ".join(unicodedata.normalize("NFKC", str(text)).split())


# --------------------------------------------------------------------------------------
# Open details (SPEC §4). Written by the person's agent on the spot; no list of names or values.
# --------------------------------------------------------------------------------------

# me: a fact about the person ("my level"). them: what they'd like the other person's own value to be
# (a wish). both: something about the request itself that both people must share (what the lessons
# are in, a month to move in): a wish too, on the other person's own value.
ABOUTS = ("me", "them", "both")
COMPARES = ("same", "steps")
ANY = "any"  # a value open to any value of that name; it stands alone
MAX_DETAILS = 12
NAME_MAX, NAME_WORDS = 24, 3
STEP_MAX, STEPS_MIN, STEPS_MAX = 24, 2, 7
VALUE_MAX = 40
# No limit on how many values a detail holds (the owner's choice): every value given is kept, each held to the
# per-value rules below, and a scale's own rules still say how many of its steps fit (one about the person or the
# request, neighboring steps in a wish).
_NOT_PLAIN = re.compile(r"[<>{}\[\]\\`|]|://")
_BARE = {"yes", "no", "true", "false"}
# Names that would pass for a built-in field, or for something the ID check or Belong vouches for.
RESERVED_NAMES = frozenset({canonical(k) for k in FIELD_REGISTRY}
                           | {canonical(k).removesuffix("s") for k in FIELD_REGISTRY})
TRUST_WORDS = frozenset({"name", "age", "gender", "verified", "id", "kyc", "belong", "warden", "official", "identity"})


def detail_key(about: str, name: str) -> str:
    return f"{about}:{name}"


def split_key(key) -> tuple:
    """(about, name) for an open detail's key, ("", key) for anything else."""
    about, sep, name = str(key).partition(":")
    return (about, name) if sep and about in ABOUTS and name else ("", key)


def is_detail_key(key) -> bool:
    return isinstance(key, str) and bool(split_key(key)[0])


def _name_words(name: str) -> bool:
    """Words of letters (in any script, with the marks that belong to a letter: स्तर, ระดับ, நிலை) and
    digits, one space between them. Defined by Unicode category, so no script is left out."""
    for word in name.split(" "):
        if not word:
            return False
        after_letter = False
        for c in word:
            cat = unicodedata.category(c)
            if cat[0] == "L":
                after_letter = True
            elif cat[0] == "M" and after_letter:
                continue  # a mark on the letter before it (or on that letter's other marks)
            elif cat == "Nd":
                after_letter = False
            else:
                return False
    return True


def name_problems(name) -> list[str]:
    """Why this can't be an open detail's name (stored canonical). Empty list = fine."""
    if not isinstance(name, str) or name != canonical(name) or not _name_words(name) \
            or len(name) > NAME_MAX or len(name.split()) > NAME_WORDS:
        return [f"a name is 1 to {NAME_WORDS} plain words (letters and digits, lower case), "
                f"at most {NAME_MAX} characters"]
    out = []
    if name in RESERVED_NAMES or name.removesuffix("s") in RESERVED_NAMES:
        out.append("that name is a built-in detail; use the built-in one")
    if any(w in TRUST_WORDS or w.removesuffix("s") in TRUST_WORDS for w in name.split()):
        out.append("that name would look like something Belong vouches for")
    out += [_sensitive_advice(c) for c in sorted(sensitive_categories(name, in_detail=True))]
    # A name is shown wherever the detail is, so it is held to the same contact rules as a value.
    out += [f"that name looks like contact details ({rule})" for rule in contact_problems(name)]
    return out


def text_problems(text, limit: int) -> list[str]:
    """Plain short text with no contact details: the rule for every value people write that isn't
    one of a fixed list (open details' values and steps, the default-hidden built-ins)."""
    if not isinstance(text, str) or not 0 < len(text) <= limit:
        return [f"{text!r} must be 1-{limit} characters"]
    out = []
    if _NOT_PLAIN.search(text) or any(unicodedata.category(c)[0] == "C" for c in text):
        out.append(f"{text!r} must be plain words (no symbols like < > {{ }} [ ] | or links)")
    out += [f"{text!r} looks like contact details ({rule})" for rule in contact_problems(text)]
    return out


_BIDI_CONTROLS = frozenset("؜‎‏‪‫‬‭‮⁦⁧⁨⁩")


def strip_invisible(text):
    """Text as a phone shows it (TRUST.md #116): characters a phone never shows but an AI reads (format, private-use
    and unassigned characters: tag characters, zero-width spaces, bidirectional controls) taken out, the joiner kept
    only between two symbols (an emoji sequence). Anything that isn't text is returned as it is."""
    if not isinstance(text, str):
        return text
    out = []
    for i, c in enumerate(text):
        if c == "‍":
            before, after = (text[i - 1] if i else ""), (text[i + 1] if i + 1 < len(text) else "")
            if before and after and unicodedata.category(before) in ("So", "Sk", "Mn") \
                    and unicodedata.category(after) == "So":
                out.append(c)
            continue
        if c in _BIDI_CONTROLS or unicodedata.category(c) in ("Cf", "Co", "Cn"):
            continue
        out.append(c)
    return "".join(out)


def _value_problems(text, limit: int) -> list[str]:
    """The rule for an open detail's value or step."""
    if not isinstance(text, str) or text != display_form(text):
        return [f"{text!r} must be written with single spaces and nothing around it"]
    out = text_problems(text, limit) + vouching_problems(text)
    if sum(c.isalpha() for c in text) < 2:
        out.append(f"{text!r} needs words, not only numbers or symbols")
    elif canonical(text) in _BARE:
        out.append(f"{text!r} on its own doesn't say anything: say what it is")
    return out


# The badge the Warden stamps on every view of a match (an introduction, a close match, a Found entry, an opportunity
# card): whether the other person's account passed the ID check (Person.verified), in these exact words, read from the
# board, never written by anyone (Warden._checked_views; audited on its own by leaks.py, A14).
BADGE = {True: "Verified", False: "Not verified"}

# A claim that the ID check or Belong vouches for something ("ID verified", "KYC passed", "ID-checked"), wherever
# someone writes it into what is shown: open details' values and steps (their names have TRUST_WORDS), the shown
# built-in free text and the shown first name, so nobody's own words can stand in for the badge. Only the vouching
# words themselves, and every word of the badge's own wording, as whole words in any case or width: everyday words
# ("age", "name", "official", "identity", "checked") stay usable.
_VOUCHING = re.compile(r"\b(?:verified|kyc|id checked|checked by id)\b")  # each badge's words: tests/test_verified.py
# The built-in fields written as free text that are shown to other people (the vouching rule applies to them), the
# first name with them: a name sits right beside the badge on every card.
SHOWN_FREE_TEXT = ("first_name", "headline", "seeking", "offering", "topics", "pay", "format")


def vouching_problems(text) -> list[str]:
    """Why this text would pass for something the ID check or Belong vouches for. Empty list = fine."""
    if isinstance(text, str) and _VOUCHING.search(canonical(text)):
        return [f"{text!r} would look like something Belong vouches for"]
    return []


def shown_claim_problems(fields) -> list[str]:
    """The vouching rule over a listing's shown built-in free text (SHOWN_FREE_TEXT); open details' values and
    steps are covered by detail_problems. The Warden checks it at entry; the agents can check it before saving."""
    return [f"{f.key!r}: {p}" for f in fields if f.key in SHOWN_FREE_TEXT and f.visibility == SHOWN
            for s in value_strings(f.value) for p in vouching_problems(s)]


# A gender is carried only by the built-ins: a person's own is the gender detail, which comes from their ID check
# (Person.gender, held to every listing by Warden.kyc_problems), and who they'd like to meet is wants_gender, on dating
# only. An open detail whose value or step says a gender, under whatever name ("sex: male", "i am: a man"), would pass
# for the ID check's fact, or contradict it, so none may (about the person, the request or the other person). The
# word forms of GENDERS' three values, as a whole value: everyday text that merely contains one stays usable.
_GENDER_VALUE = re.compile(r"^(?:an? |the )?(?:wom[ae]n|females?|girls?|lad(?:y|ies)|m[ae]n|males?|guys?|"
                           r"non ?binary|enb(?:y|ies))(?: (?:person|people))?$")
GENDER_ONLY_BUILT_IN = ("a gender goes only in the built-in details: your own is an account fact, and who "
                        "you'd like to meet is said on a dating listing")


def says_gender(text) -> bool:
    """Whether this open detail's value or step says a gender (see _GENDER_VALUE)."""
    return isinstance(text, str) and bool(_GENDER_VALUE.match(canonical(text)))


def detail_problems(fields, kind) -> list[str]:
    """Why a listing's open details can't go on it (SPEC §4): the one rule the Warden checks at entry
    and the agents check before saving. `kind` is the listing's kind of match. Empty list = fine.

    Every rule is fixed: the shape of a name, a value and a scale, caps, reserved names, the sensitive
    words (sensitive things go in the hidden built-in categories, never in an open detail), and the
    contact rules. Whether a name says what a detail measures, or picks the right `about`, is for the
    person's agent; no fixed rule can check meaning."""
    details = [f for f in fields if is_detail_key(f.key)]
    out = []
    if len(details) > MAX_DETAILS:
        out.append(f"at most {MAX_DETAILS} details per listing")
    keys = [f.key for f in details]
    out += [f"{k!r} appears more than once" for k in sorted({k for k in keys if keys.count(k) > 1})]
    names = {about: {f.name for f in details if f.about == about} for about in ABOUTS}
    out += [f"{n!r} can't be about you and about the request at once: choose one"
            for n in sorted(names["me"] & names["both"])]
    out += [f"{n!r} about the request already says what you both need: drop the one about them"
            for n in sorted(names["both"] & names["them"])]
    for f in details:
        out += [f"detail {f.name!r} ({f.about}): {p}" for p in _one_detail_problems(f, kind)]
    return out


def _one_detail_problems(f: Field, kind) -> list[str]:
    out = name_problems(f.name)
    if f.visibility not in (SHOWN, HIDDEN):
        out.append("visibility must be shown or hidden")
    elif f.about in ("them", "both") and f.visibility != SHOWN:
        # Both are wishes on the other person's own value; matching reads only shown ones.
        out.append("what you'd like from them, and what the request needs you both to share, is always shown "
                   "(a hidden wish could never decide anything)")
    if f.sensitive is not False:
        out.append("open details are never sensitive: put sensitive things in the hidden religion, politics, "
                   "health, income or intimacy details")
    if not isinstance(f.required, bool):
        out.append("required must be true or false")
    if f.compare not in COMPARES:
        return out + ["compare must be 'same' or 'steps'"]
    if not (isinstance(f.steps, tuple) and isinstance(f.value, tuple)):
        return out + ["steps and values must be lists"]
    scale = [canonical(s) for s in f.steps if isinstance(s, str)]
    if f.compare == "same" and f.steps:
        out.append("a 'same' detail has no steps")
    if f.compare == "steps":
        if not STEPS_MIN <= len(f.steps) <= STEPS_MAX or len(set(scale)) != len(f.steps):
            out.append(f"a scale needs {STEPS_MIN} to {STEPS_MAX} different steps")
        out += [p for s in f.steps for p in _value_problems(s, STEP_MAX)]
    values = [canonical(v) for v in f.value if isinstance(v, str)]
    if not f.value or len(set(values)) != len(f.value):
        out.append("give at least one value, each different")
    out += [p for v in f.value for p in _value_problems(v, VALUE_MAX)]
    if any(says_gender(s) for s in (*f.value, *f.steps)):
        out.append(GENDER_ONLY_BUILT_IN)
    if ANY in values and len(values) > 1:
        out.append(f"{ANY!r} must be the only value")
    elif f.compare == "steps" and values == [ANY] and f.about != "them":
        # On a scale, your own value (or the request's) is a step; "any" only says what you'd like from them.
        out.append(f"{ANY!r} is only for what you'd like from them: give the one step that applies")
    elif f.compare == "steps" and values and values != [ANY]:
        at = [scale.index(v) for v in values if v in scale]
        if len(at) != len(values):
            out.append("every value must be one of its steps")
        elif f.about != "them" and len(values) != 1:
            out.append("give the one step that applies")
        elif at != list(range(at[0], at[0] + len(at))):
            out.append("what you'd like must be neighboring steps, in the scale's order")
    # Sensitive words in a name are covered by name_problems; here, in its steps and values (each read on its
    # own, with the category nouns counting anywhere, as in a name).
    named = sensitive_categories(f.name, in_detail=True)
    said = set().union(*(sensitive_categories(x, in_detail=True) for x in (*f.steps, *f.value) if isinstance(x, str)))
    if "intimacy" in named | said and kind != "dating":
        out.append("intimacy details are only for dating listings")
        said.discard("intimacy")
    out += [_sensitive_advice(c) for c in sorted(said - named)]
    return out


# --------------------------------------------------------------------------------------
# Fixed checks on what people write (SPEC §4, §5): sensitive words and contact details. Published, so
# the Warden, the agents and the audit all use the same words.
# --------------------------------------------------------------------------------------

# Words that say something sensitive about a person, by category: sensitive categories' own words (the
# names of the categories too), other ways of saying them, and identity words with no detail of their
# own (sexual orientation, gender identity, ethnicity). Words with an everyday meaning too ("a blind
# date", "easy recovery runs", "straight after work", "a bi-lingual exchange") count only where they say
# who someone is ("I'm bi", "I'm straight", "in recovery"). A safeguard that can miss other wordings.
_WHO_IS = r"(?:i['’]?m|i am|we['’]?re|we are|who['’]?s|who is|who are|as an?|being)\s+(?:a |an )?"
_PEOPLE = r"\s+(?:man|men|woman|women|guys?|girls?|lady|ladies|person|people|couple)"
# Some categories' own names have everyday senses too ("a health coach", "salary negotiable", "an orientation
# week"). In free text they count only where the sentence makes them about someone: a possessive governs them
# ("my health", "their annual salary", "Sam's income"), a first-person form reaches them in the same clause ("I'm on
# a low income", "as a low-income parent"), or they are all the text says ("health", "high salary", "(salary)");
# see _NOUN_FORMS. In an open detail's name, value or step they always count (sensitive_categories(...,
# in_detail=True)).
_CATEGORY_NOUNS = {
    "religion": r"beliefs?",
    "health": r"health|medical",
    "identity": r"orientation|pronouns?",
    "income": r"incomes?|salary|salaries|earnings",
}
_WHOSE = r"(?:my|our|your|his|her|their|whose)\s+(?:[\w'’-]+\s+)?"
_SENSITIVE = {
    "religion": (
        r"buddhists?|buddhism|shintos?|shintoism|christians?|christianity|catholics?|catholicism|protestants?|"
        r"evangelicals?|mormons?|muslims?|islam|islamic|jews?|jewish|judaism|hindus?|hinduism|sikhs?|sikhism|"
        r"atheists?|atheism|agnostics?|religious|religions?|faiths?|church(?:es)?|mosques?|synagogues?|"
        r"bibles?|quran|koran|torah|spiritual|prayers?|praying|orthodox|baptists?|sunnis?|shias?|shiites?|ramadan|"
        r"halal|kosher"),
    "health": (
        r"type 1 diabetess?|diabetes|diabetic|adhds?|celiac diseases?|celiac|coeliac|"
        r"chronic migraines?|migraines?|hearing impairments?|deaf|disabled|disability|disabilities|wheelchair|"
        r"autism|autistic|epilepsy|epileptic|hiv|hsv|herpes|cancer|chemo\w*|depression|depressed|anxiety|bipolar|"
        r"schizophreni\w*|ptsd|ocd|illness|sober|sobriety|rehab|pregnant|pregnancy|asthma|asthmatic|dyslexi\w*|"
        r"(?:legally|partially|completely) blind|in recovery|recovering (?:addicts?|alcoholics?)|"
        r"(?:addiction|alcohol|drug) recovery|recovery from (?:addiction|alcohol|drugs)|in therapy|in aa|"
        r"aa meetings?|" + _WHO_IS + r"blind(?![\w-])|blind" + _PEOPLE),
    "politics": (
        r"politics|political|politically|progressives?|conservatives?|liberals?|left[- ]wings?|right[- ]wings?|"
        r"leftists?|socialists?|socialism|communists?|communism|republicans?|democrats?|libertarians?|"
        r"feminists?|activists?"),
    "intimacy": (
        r"bdsms?|roleplays?|polyamorouss?|voyeurisms?|kinks?|kinky|fetish\w*|role[- ]?play\w*|polyamor\w*|poly|"
        r"voyeur\w*|swingers?|swinging|bondage|submissive|dominant"),
    "identity": (
        r"gay|lesbians?|bisexuals?|bi-?curious|queer|genderqueer|genderfluid|trans|transgender|transsexual|"
        r"asexual|demisexual|pansexual|homosexual|heterosexual|lgbt\w*|intersex|sexuality|sexual orientation|"
        r"gender identity|ethnicity|caste|immigration status|"
        + _WHO_IS + r"(?:bi|straight)(?![\w-])|(?:bi|straight)" + _PEOPLE),
    "income": "",
}


def _category_words(category: str) -> str:
    """The category's words as free text reads them (see _CATEGORY_NOUNS)."""
    words, nouns = _SENSITIVE[category], _CATEGORY_NOUNS.get(category)
    if not nouns:
        return r"\b(?:" + words + r")\b"
    return (r"\b(?:" + (words + "|" if words else "") + _WHOSE + r"(?:" + nouns + r"))\b"
            r"|^(?:[\w'’-]+ )?(?:" + nouns + r")$")


# The free-text reading (descriptions, shown phrases, pay, a person's message): every word, and the category nouns
# in their shortest forms, a possessive and at most one word before the noun ("my health", "our joint income") or
# the noun all the text says. The offline agent records what these match as the person's own
# (agent.sensitive_details); sensitive_categories also reads the longer forms below.
SENSITIVE_WORDS = {category: re.compile(_category_words(category)) for category in _SENSITIVE}

# The category nouns' other free-text forms, read by structure, never by a list of topics. Closed-class words
# (determiners, pronouns, prepositions, conjunctions, relative and question words, auxiliaries, negation) are
# grammar, not vocabulary: a possessive's phrase ends at one of them.
_PHRASE_ENDS = (
    r"a|an|the|this|that|these|those|some|any|no|every|each|another|such|i|me|you|he|him|she|it|we|us|they|them|"
    r"of|for|with|to|in|on|at|by|from|about|into|onto|over|under|after|before|without|than|as|like|around|between|"
    r"during|through|via|per|against|among|within|upon|off|and|or|but|nor|yet|so|because|although|though|while|"
    r"whilst|whereas|unless|if|since|until|when|whenever|who|whom|which|where|what|why|how|am|is|are|was|were|be|"
    r"been|being|have|has|had|do|does|did|will|would|shall|should|can|could|may|might|must|not|never")
# A possessive: my, our, your, his, her, their, whose, or a name's ("Sam's", "the twins'"), not a contraction.
_CONTRACTED = r"(?:it|that|what|there|here|let|he|she|who|where|how|when|why|this)['’]s\b"
_POSSESSIVE = r"\b(?:my|our|your|his|her|their|whose|(?!" + _CONTRACTED + r")\w+(?:['’]s|s['’]))\s+"
# A word of the phrase it governs: a hyphenated word whatever its parts ("hand-to-mouth", "so-so"), or a word on its
# own that isn't a closed-class one; the noun may also be a hyphenated word's last part ("low-income"). A closed
# adverb of degree or negation (not, never, so) is part of the phrase when another of its words follows ("my not so
# steady income"), since it modifies that word. The phrase also ends where another possessive starts (inside a word
# too, after an apostrophe or a hyphen), since that one governs the same words after it: what is caught is the
# same, and each word is read once (a hyphen always separates two parts), so a long text of possessives or hyphens
# takes linear time, not quadratic.
_PART = r"(?:\w|['’](?!" + _POSSESSIVE + r"))+"
_CHAIN = _PART + r"(?:-(?!" + _POSSESSIVE + r")" + _PART + r")*"
_DEGREE = r"(?:(?:not|never|so)\s+)*(?!" + _POSSESSIVE + r")"
_MODIFIER = (r"(?:" + _DEGREE + r"(?:" + _PART + r"(?:-(?!" + _POSSESSIVE + r")" + _PART + r")+|(?!(?:" + _PHRASE_ENDS
             + r")\b)" + _PART + r")\s+)")
_BEFORE_NOUN = r"(?:" + _DEGREE + _CHAIN + r"-)?"
# A first-person form: I (I'm, I've, I have, I use, ...), we (we're, ...), "as a", "as an".
_FIRST_PERSON = r"\b(?:i|im|we|as an?)\b"
# Where a clause ends: sentence punctuation, a relative word, or a conjunction that starts a new clause (a
# subordinating one, or a coordinating one before a new subject).
_CLAUSE_ENDS = (r"[.,;:!?。，、；：！？]"
                r"|\b(?:who|whom|whose|which|that|where|because|although|though|while|whilst|whereas|unless|if|since|"
                r"until|when|whenever)\b"
                r"|\b(?:and|or|but|nor|yet|so)\s+(?:i|im|you|he|she|it|we|they|someone|somebody|anyone|everyone)\b")
# A category noun counts in free text when (1) a possessive governs it, through any number of words of its phrase;
# (2) a first-person form reaches it in the same clause; or (3) it is all the text says once punctuation and
# brackets around it are left out (one word before it allowed, whatever joins its parts: "they/them pronouns"). Written so no text is read more than once per
# form (each takes linear time): in (2) the words after a first-person form are read only up to the next one,
# which reaches the same noun with less in between; in (3) the word before the noun starts with a letter or digit
# (any apostrophes, hyphens or underscores before it are punctuation around it either way).
_NOUN_FORMS = {category: re.compile(
    _POSSESSIVE + _MODIFIER + r"*?" + _BEFORE_NOUN + r"(?:" + nouns + r")\b"
    r"|" + _FIRST_PERSON + r"(?:(?!" + _CLAUSE_ENDS + r"|" + _FIRST_PERSON + r").)*?\b(?:" + nouns + r")\b"
    r"|^[\W_]*(?:[^\W_][^\s.,;:!?。，、；：！？]*\s+)?(?:" + nouns + r")[\W_]*$")
    for category, nouns in _CATEGORY_NOUNS.items()}
# In an open detail's name, value or step, the category nouns count anywhere.
_IN_DETAIL = {category: re.compile(r"\b(?:" + nouns + r")\b") for category, nouns in _CATEGORY_NOUNS.items()}
# The category nouns alone, any case: a field of life's own name ("medical", "health"), which says nothing about anyone
# by itself. A badge's setup may name a document or the body that issues it by its field (warden.setup_asks_sensitive,
# and leaks.py's own copy); what is left once these are taken out is read as saying something about someone.
SENSITIVE_FIELD_NAMES = re.compile(r"\b(?:" + "|".join(_CATEGORY_NOUNS.values()) + r")\b", re.I)
# Where each category belongs on a listing: its hidden built-in. Identity has none: it stays in the
# description, which is never shown.
SENSITIVE_FIELD = {"religion": "religion", "politics": "politics", "health": "health", "intimacy": "kinks",
                   "income": "income_band", "identity": ""}


def _sensitive_forms(text) -> set:
    """The text as the sensitive words read it: lower case with single spaces, and also with full-width
    letters and accents folded (so "ＭＵＳＬＩＭ" and "muslím" are read too)."""
    low = " ".join(str(text or "").lower().split())
    folded = "".join(c for c in unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", low).casefold())
                     if not unicodedata.combining(c))
    return {low, " ".join(folded.split())}


def sensitive_categories(text, in_detail: bool = False) -> set:
    """The sensitive categories this text mentions (see SENSITIVE_WORDS, and the category nouns' longer free-text
    forms, _NOUN_FORMS). in_detail: the text is an open detail's name, value or step, where a category's own name
    counts anywhere ("medical history")."""
    forms = _sensitive_forms(text)
    found = {c for c, rx in SENSITIVE_WORDS.items() if any(rx.search(t) for t in forms)}
    found |= {c for c, rx in _NOUN_FORMS.items() if c not in found and any(rx.search(t) for t in forms)}
    if in_detail:
        found |= {c for c, rx in _IN_DETAIL.items() if any(rx.search(t) for t in forms)}
    return found


def mentions_sensitive(text, in_detail: bool = False) -> bool:
    """Does this text say something sensitive (see SENSITIVE_WORDS, and sensitive_categories for in_detail)?"""
    return bool(sensitive_categories(text, in_detail))


def _sensitive_advice(category: str) -> str:
    key = SENSITIVE_FIELD[category]
    if not key:
        return "that says who someone is, which has no detail of its own: keep it in the description only"
    label = {"kinks": "intimacy", "income_band": "income"}.get(key, key)
    return f"that's sensitive: use the hidden {label} detail ({key}) instead"


# Contact details: someone's handle, email address, phone number or a link. Never in a value anyone
# else sees, so nobody is reached outside Belong before both people say yes (the Warden's
# specific-person check uses the same patterns on descriptions).
CONTACT_RULES = [
    ("social handle", re.compile(r"@\w{2,}")),
    ("email address", re.compile(r"[\w.+-]+@[\w-]+\.\w+")),
    ("phone number", re.compile(r"\+?\d[\d\s().-]{7,}\d")),
    ("web link", re.compile(r"https?://|www\.", re.I)),
]


def contact_problems(text) -> list[str]:
    """The contact rules this text breaks (their names). Empty list = fine."""
    return [name for name, rx in CONTACT_RULES if rx.search(str(text))]


# --------------------------------------------------------------------------------------
# Comparing open details (SPEC §5). Matching and the Warden both use these, so they can't disagree
# about whether two details agree or a wish is met. Callers pass shown fields only.
# --------------------------------------------------------------------------------------

def _values(f: Field) -> set:
    return {canonical(v) for v in f.strings()}


def _scale(f: Field) -> tuple:
    return tuple(canonical(s) for s in f.steps)


def _distance(a: Field, b: Field):
    """How many steps apart two details' values are on their one shared scale, or None if they don't
    share a scale (or a value isn't on it)."""
    scale = _scale(a)
    if scale != _scale(b):
        return None
    at_a = [scale.index(v) for v in _values(a) if v in scale]
    at_b = [scale.index(v) for v in _values(b) if v in scale]
    return min(abs(i - j) for i in at_a for j in at_b) if at_a and at_b else None


def own(fields_by_key: dict, name: str) -> Optional[Field]:
    """The listing's own value of a detail: its shown me:name, or its shown both:name (a listing has at
    most one of the two)."""
    for about in ("me", "both"):
        f = fields_by_key.get(detail_key(about, name))
        if f is not None and f.visibility == SHOWN:
            return f
    return None


def says_nothing(f: Field) -> bool:
    """Does this detail's value say nothing anyone could have in common: "any", or (for a wish) every step of
    its scale? A wish like that is always met; an own value like that never agrees or meets a wish exactly."""
    values = _values(f)
    return ANY in values or (f.compare == "steps" and bool(f.steps) and set(_scale(f)) <= values)


def comparable(want: Field, own_field: Field, strict: bool = False) -> bool:
    """Can a wish be read against this own value at all? The same compare, and for steps an own value
    on the wish's scale. "any" on either side always can, except that a strict request (strict: the wishing
    listing's exactness is STRICT_EXACTNESS or more) can't rely on an own "any", which says nothing about the
    person. Matching asks open_on first for a wish about the request itself, where an own "any" (flexible on it)
    meets even a strict request and an unstated one is any."""
    if want.compare != own_field.compare:
        return False
    if ANY in _values(own_field):
        return not strict
    if want.compare == "same" or ANY in _values(want):
        return True
    return _values(own_field) <= set(_scale(want))


def unnamed_detail(own_shown: dict, other_shown: dict) -> bool:
    """Does the other listing show an open detail of its own (me: or both:) whose name the wishing listing doesn't use
    anywhere (none of its shown details, its own or its wishes, has that name)? Such a detail may be the same thing as
    one of the wishes under another name (a time, a place or a language said as a fact about themselves, or about the
    arrangement, under a different name), so open_on never reads that listing as open, and a wish it can't compare costs
    a match but never makes a wrong one. One that says nothing (says_nothing: "any") never counts: under whatever name,
    it holds no value a wish could miss. Both arguments: a listing's shown fields by key; hidden ones are never read."""
    names = {f.name for f in own_shown.values() if f.about and f.visibility == SHOWN}
    return any(f.about in ("me", "both") and f.visibility == SHOWN and f.name not in names and not says_nothing(f)
               for f in other_shown.values())


def open_on(want: Field, own_field: Optional[Field], unnamed: bool) -> bool:
    """Is a wish about the request itself (a both: detail) met because the other listing is open on it? Only a both:
    wish, never a them: one (a wish on the other person's own traits still needs the trait shown). The other listing
    is open on it when it shows no own value of that name at all: what someone doesn't state about the arrangement is
    any (an unstated meeting arrangement is one they'd take whatever it is), whether the wishing listing is strict or
    not, the wish required or not, but only when it shows no detail of its own the wishing listing doesn't name
    (unnamed_detail, as unnamed: that one may be this wish under another name, so a detail named differently still
    costs a match and never makes a wrong one). And when its own value of that name is "any" (compared the same way), even for a strict
    request: for something about the request, "any" says they are flexible, which meets any value. Neither ever
    claims a value they share: an open detail is never a reason (detail_reasons needs both own values). Callers pass
    shown fields only, so a hidden value is never read: someone who hides it is read as not stating it."""
    if want.about != "both":
        return False
    if own_field is None:
        return not unnamed
    return own_field.compare == want.compare and ANY in _values(own_field)


def satisfies(want: Field, own_field: Field, tolerance: int = 0) -> bool:
    """Is the wish (a them: or both: detail) met by this own value? "any" on either side: yes. Same:
    they share a value. Steps: the own step is one of the wished steps, or, on the identical scale and
    with a tolerance, within that many steps of the nearest one."""
    if want.compare != own_field.compare:
        return False
    wanted, mine = _values(want), _values(own_field)
    if ANY in wanted or ANY in mine or wanted & mine:
        return True
    if want.compare != "steps" or tolerance <= 0:
        return False
    d = _distance(want, own_field)
    return d is not None and d <= tolerance


def agrees(a_own: Field, b_own: Field, strict: bool) -> bool:
    """Do two people's own values of a detail agree? Same name and compare. Same: they share a value.
    Steps: on the identical scale, at most one step apart (none if strict); on different scales, the
    same label. An "any" says nothing they have in common, so it never agrees."""
    if a_own.name != b_own.name or a_own.compare != b_own.compare or says_nothing(a_own) or says_nothing(b_own):
        return False
    a, b = _values(a_own), _values(b_own)
    if a_own.compare == "same":
        return bool(a & b)
    d = _distance(a_own, b_own)
    return d <= (0 if strict else 1) if d is not None else a == b


def meets(want: Field, own_field: Field) -> bool:
    """Is the wish met exactly by this own value, in a way that says something both have in common (a reason)?
    Never by an own "any", and never a wish that says nothing (any value, or every step of its scale)."""
    return not says_nothing(want) and not says_nothing(own_field) and satisfies(want, own_field)


def detail_reasons(a_shown: dict, b_shown: dict, strict: bool) -> tuple:
    """The open details two listings have in common, as reason refs (sorted): "agree:{name}" where both
    show own values of that name that agree, "wants:{name}" where either shows a wish them:{name} that
    the other's own shown value meets exactly (meets: never an "any", never a wish that says nothing).
    strict: either listing's exactness is STRICT_EXACTNESS or more. The Matchmaker must cite exactly these,
    so it has nothing to choose."""
    a_shown = {k: f for k, f in a_shown.items() if f.visibility == SHOWN}
    b_shown = {k: f for k, f in b_shown.items() if f.visibility == SHOWN}
    refs = set()
    for name in {split_key(k)[1] for k in (*a_shown, *b_shown) if is_detail_key(k)}:
        a_own, b_own = own(a_shown, name), own(b_shown, name)
        if a_own and b_own and agrees(a_own, b_own, strict):
            refs.add(f"agree:{name}")
        for wishes, other in ((a_shown, b_own), (b_shown, a_own)):
            want = wishes.get(detail_key("them", name))
            if want is not None and other is not None and meets(want, other):
                refs.add(f"wants:{name}")
    return tuple(sorted(refs))


def is_reason_ref(key) -> bool:
    """Is this reason an open-detail ref from detail_reasons (rather than a built-in field key)?"""
    kind, sep, name = str(key).partition(":")
    return bool(sep and name) and kind in ("agree", "wants")
