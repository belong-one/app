"""Build the pre-alpha simulated test people (server.PRE_ALPHA_TEST_PEOPLE): 30,000 people in San
Francisco, each with a color for a last name ("Sam Fuchsia") so anyone can tell them apart, from the listing templates
in tools/test_people_seeds.json, about the same number from each. They need not match each other: each is something a
real test user might be looking for. Deterministic: the same templates and seed give the same file. Every person is
put through the Warden's entry check here first, and a template any of whose people would be refused is left out
(said). Each person carries at most one of their template's optional details, so it fits a typical request more often
than it conflicts with one; free time is two or three common slots and follows what the person's own words say about
when, a hidden neighborhood the request names is theirs, and a headline is in the same voice as the request (a parent's
or the learner's own). Daters come in every age, and a template written for one stage of life ("ages") draws inside it.

    python3 tools/make_test_people.py [--count 30000] [--seed 2026] [--together]

Writes belong/test_people_sf.json.gz. To remove every test person, see PRE_ALPHA_TEST_PEOPLE in belong/server.py."""
from __future__ import annotations

import argparse
import contextlib
import gzip
import io
import json
import os
import random
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from belong import probe  # noqa: E402
from belong.schema import FIELD_REGISTRY, Field, HIDDEN, SHOWN, VALUE_MAX, _value_problems, age_band_on, name_problems  # noqa: E402
from belong.warden import specific_person_problems  # noqa: E402

SEEDS = ROOT / "tools" / "test_people_seeds.json"
OUT = ROOT / "belong" / "test_people_sf.json.gz"

# Every test person's shown place: the full-name rule reads a listing's words with its own shown city and country.
PLACE = (Field("country", "United States", SHOWN, False), Field("city", "San Francisco", SHOWN, False))

# Colors that are rarely real last names, so every test person reads as one at a glance.
COLORS = """Fuchsia Teal Crimson Indigo Amber Cerulean Magenta Scarlet Violet Saffron Cobalt Coral Ochre Sienna Mauve Lilac
Jade Emerald Umber Azure Vermilion Chartreuse Turquoise Maroon Lavender Periwinkle Aquamarine Burgundy Cinnabar Russet
Sepia Taupe Topaz Celadon Cyan Plum Mahogany Tangerine Marigold Goldenrod Orchid Carmine Cerise Viridian Sapphire Ruby
Garnet Amethyst Mint Lemon Pewter Sable Heliotrope Wisteria Gamboge Puce Chartreux Apricot Persimmon Saffronite
Aureolin Byzantium Cadmium Carnelian Citrine Claret Cyclamen Damask Ecru Eggplant Fandango Fawn Firebrick Flax Glaucous
Gunmetal Harlequin Honeydew Isabelline Jonquil Khaki Lapis Malachite Mango Mantis Mulberry Mustard Nectarine Obsidian
Onyx Opal Paprika Pistachio Pumpkin Quartz Raspberry Razzmatazz Rosewood Sangria Seafoam Shamrock Sherbet Smalt Tawny
Thistle Tomato Ultramarine Vanilla Verdigris Xanadu Zaffre Cranberry Cocoa Cinnamon Clementine Denim Dandelion
Eucalyptus Glacier Ivory Kiwi Lagoon Nutmeg Papaya Pomegranate Spruce Tamarind Tumbleweed Walnut Bittersweet Bisque
Alabaster Cyanine Gentian Lavandula Marzipan Nacre Saffronia Tourmaline Wintergreen""".split()
COLORS = [c for c in dict.fromkeys(COLORS) if c not in ("Chartreux", "Saffronite")]

WOMEN = """Ava Maya Sofia Olivia Emma Isabella Mia Chloe Zoe Grace Lily Hannah Nora Leah Aria Layla Priya Ananya Mei Yuna
Hana Sakura Jia Lin Mariana Lucia Camila Valentina Gabriela Elena Ines Carmen Rosa Amara Zainab Aisha Fatima Leila Noor
Sara Rachel Rebecca Naomi Ruth Esther Talia Claire Julia Anna Kate Megan Emily Sarah Jessica Lauren Nicole Ashley Amanda
Tiffany Kim Linh Thao Mai Anh Hoa Ngoc Sunita Kavya Meera Divya Riya Tara Nadia Yasmin Imani Nia Kiara Jada Aaliyah Simone
Monique Brianna Erin Molly Fiona Siobhan Ingrid Astrid Freya Lena Greta Marta Paula Beatriz Luisa Daniela Paola Ximena
Abigail Adriana Alicia Alina Amelia Andrea Angela Bianca Caroline Catalina Celia Charlotte Clara Cristina Delia Diana
Elisa Eliza Ella Eva Evelyn Flora Gemma Gina Helen Ivy Jasmine Joanna Josephine Katrina Laila Lara Lucy Lydia Madeline
Margot Marisol Maxine Mila Miriam Natalia Nina Olga Phoebe Renata Rhea Sabrina Selena Serena Sienna Sofie Stella Teresa
Vera Victoria Vivian Wren Yara Zara Asha Chiara Dalia Farah Ishani Keiko Mina Nadine Rania Shreya Sunny Uma Vanessa""".split()
MEN = """Liam Noah Ethan Lucas Mason Logan James Benjamin Elijah Oliver Daniel Henry Samuel Jack Owen Leo Caleb Isaac Nathan
Adrian Mateo Diego Santiago Javier Carlos Miguel Rafael Andres Luis Pablo Marco Tomas Hiro Kenji Takumi Ren Sora Wei Jun
Hao Minh Duc Tuan Bao Arjun Rohan Vikram Aditya Rahul Kiran Dev Omar Yusuf Karim Tariq Hassan Ali Malik Darius Andre
Marcus Jamal Terrence Isaiah Xavier Theo Felix Hugo Anton Lars Erik Nils Mikael Stefan Jonas Ivan Dmitri Pavel Sergei
Patrick Sean Connor Declan Brendan Kevin Brian Eric Jason Ryan Tyler Kyle Justin Aaron Paul Mark David Michael Joseph
Abel Alan Albert Alonso Ambrose Amir Anders Andrew Arthur August Axel Bruno Cesar Chris Cole Colin Cyrus Dante
Dean Desmond Dominic Edgar Edwin Elias Emil Enzo Ezra Frank Gabriel George Gideon Graham Grant Harvey Ian Jacob Joel
Julian Kofi Lionel Lorenzo Magnus Martin Matteo Max Milo Nolan Oscar Peter Philip Raj Ravi Roman Rupert Sami Silas
Simon Soren Steven Teo Tobias Victor Vincent Wesley Yosef Zane Akira Bilal Emeka Farid Haruto Idris Jin Nikhil Sanjay""".split()
EITHER = """Alex Sam Jordan Taylor Riley Casey Morgan Avery Quinn Rowan Sage Jamie Robin Kai Remy Ari Eden Skyler Emerson
Finley Hayden Reese Parker Blake Dakota Marlowe River Shiloh Arden Elliot Ash Bellamy Briar Cameron Charlie Darcy Devon
Drew Ellis Frankie Harper Jesse Jules Kendall Lane Lennon Linden Lou Micah Nico Oakley Phoenix Rio Sasha Tatum
Toby Wynn Zion Adair Bay Cypress Ever Halley Jory Kit""".split()

NEIGHBORHOODS = """Mission District|Noe Valley|Castro|Haight-Ashbury|Inner Sunset|Outer Sunset|Inner Richmond|Outer Richmond|
Marina|Pacific Heights|Nob Hill|Russian Hill|North Beach|Chinatown|SoMa|Mission Bay|Potrero Hill|Dogpatch|Bernal Heights|
Glen Park|Excelsior|Bayview|Hayes Valley|Lower Haight|Western Addition|Japantown|Tenderloin|Financial District|
Cole Valley|Twin Peaks|West Portal|Visitacion Valley|Presidio Heights|Lake Street|Duboce Triangle""".replace("\n", "").split("|")


# Free time in one set of slots, so "weekends" and "weekend mornings" read alike; a person's free time follows what their
# own words say about when ("for weekend games", "after work"), and is never one narrow slot (two or three of them).
DAYS, TIMES = ("weekday", "weekend"), ("mornings", "afternoons", "evenings")
SLOTS = [f"{d} {t}" for d in DAYS for t in TIMES]
_SLOT_WORDS = {"weekdays": [f"weekday {t}" for t in TIMES], "weekends": [f"weekend {t}" for t in TIMES],
               "lunch hours": ["weekday afternoons"], "weekday lunch": ["weekday afternoons"],
               "weekday middays": ["weekday mornings", "weekday afternoons"]}
_DAY_CUES = {"weekday": r"\bweekdays?\b|\bweeknights?\b|\bmidweek\b|\bafter work\b|\bbefore work\b|\b(mon|tues|wednes|thurs|fri)days?\b",
             "weekend": r"\bweekends?\b|\bsaturdays?\b|\bsundays?\b"}
_TIME_CUES = {"mornings": r"\bmornings?\b|\bsunrise\b|\bbefore work\b|\bearly (runs?|rides?|swims?|hours)\b",
              "afternoons": r"\bafternoons?\b|\blunch\w*\b|\bmidday\b|\bdaytime\b",
              "evenings": r"\bevenings?\b|\bweeknights?\b|\bafter work\b|\b(late )?nights?\b(?! shift)|\btonight\b"}
_COMMON = ["weekday evenings", "weekend afternoons", "weekend mornings", "weekday afternoons", "weekday mornings",
           "weekend evenings"]
_NEXT = {"weekday mornings": "weekday afternoons", "weekday afternoons": "weekday mornings",
         "weekday evenings": "weekend afternoons", "weekend mornings": "weekend afternoons",
         "weekend afternoons": "weekend mornings", "weekend evenings": "weekend afternoons"}


def _slots(value: list) -> set:
    out = set()
    for v in value:
        v = v.lower()
        if v in _SLOT_WORDS:
            out.update(_SLOT_WORDS[v])
        elif v in SLOTS:
            out.add(v)
        else:  # "saturday mornings", "sunday evenings"
            day = "weekend" if v.startswith(("saturday", "sunday")) else "weekday"
            out.update(f"{day} {t}" for t in TIMES if t in v)
    return out


def _free_time(value: list, text: str) -> list:
    text = text.lower()
    days = [d for d, cue in _DAY_CUES.items() if re.search(cue, text)]
    times = [t for t, cue in _TIME_CUES.items() if re.search(cue, text)]
    said = {f"{d} {t}" for d in days or DAYS for t in times or TIMES} if days or times else set()
    slots = said or _slots(value) or {"weekday evenings", "weekend afternoons"}
    if len(slots) == 1:
        slots.add(_NEXT[next(iter(slots))])
    slots = set(sorted(slots, key=_COMMON.index)[:3])  # a detail holds at most three values: the most common times
    return [s for s in SLOTS if s in slots]


# Where a person's own words put them ("I live in the Marina", "we're in the Richmond"), for their hidden neighborhood.
_PLACE_WORDS = {**{n: n for n in NEIGHBORHOODS}, "Mission": "Mission District", "Sunset": "Outer Sunset",
                "Richmond": "Inner Richmond", "Haight": "Haight-Ashbury", "Bernal": "Bernal Heights",
                "Fillmore": "Western Addition", "Union Square": "Financial District", "downtown": "Financial District"}
_PLACE_RE = "|".join(re.escape(w) for w in sorted(_PLACE_WORDS, key=len, reverse=True))


def _home(intent: str):
    said = re.search(rf"\b(?:live|living|based|I'm|I am|we're|we are|we live)\s+(?:in|near|around)\s+(?:the\s+)?({_PLACE_RE})\b", intent)
    if said:
        return _PLACE_WORDS[said.group(1)]
    named = {_PLACE_WORDS[m] for m in re.findall(rf"\b({_PLACE_RE})\b", intent)}
    return named.pop() if len(named) == 1 else None


# Whose voice a line is in: a parent's ("for my kid") or the learner's own ("I'm a student"), so a headline never
# contradicts the request it goes with.
def _voice(text: str):
    if re.search(r"\b(my|our) (kid|kids|son|daughter|child|children|teen|toddler|high schooler)\b", text, re.I):
        return "parent"
    if re.search(r"\bI'm (a|an) [\w -]*student\b|\bI'm in (high school|college|grad school)\b", text, re.I):
        return "self"
    return None


def person_for(seed: dict, n: int, rng: random.Random, names: set, today: str) -> dict:
    gender = rng.choices(("woman", "man", "nonbinary"), (47, 47, 6))[0]
    pool = {"woman": WOMEN + EITHER[:10], "man": MEN + EITHER[:10], "nonbinary": EITHER}[gender]
    for _ in range(100000):
        name = f"{rng.choice(pool)} {rng.choice(COLORS)}"
        if name not in names:
            names.add(name)
            break
    else:
        raise SystemExit(f"Out of {gender} names: add first names or colors.")
    if seed.get("ages"):  # a template written for one stage of life ("I just retired", "I'm in grad school")
        age = rng.randint(*seed["ages"])
    elif seed["kind"] == "dating" and rng.random() < 0.4:  # daters of every age, so an older tester finds some too
        age = rng.randint(38, 78)
    else:
        age = min(70, max(21, int(rng.gauss(34, 9))))
    year = int(today[:4]) - age
    birthday = f"{year:04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
    if age_band_on(birthday, today) is None:
        birthday = f"{year:04d}-01-01"
    intent = rng.choice(seed["intent_options"])
    headline = rng.choice([h for h in seed["headline_options"] if _voice(h) in (None, _voice(intent))]
                          or seed["headline_options"])
    fields = [("kind", seed["kind"]), ("first_name", name), *((f.key, f.value) for f in PLACE),
              ("travel", rng.choices(("Same city", "Up to 30 km"), (80, 20))[0]),
              ("seeking", seed["seeking"]), ("offering", seed["offering"]),
              ("headline", headline), ("topics", list(seed["topics"])),
              ("format", seed["format"])]
    if seed.get("pay_options"):
        fields.append(("pay", rng.choice(seed["pay_options"])))
    if seed["kind"] == "dating":
        wants = {"woman": [["man"], ["woman"], ["man", "woman"]], "man": [["woman"], ["man"], ["woman", "man"]],
                 "nonbinary": [["woman", "man", "nonbinary"], ["nonbinary"], ["woman"], ["man"]]}[gender]
        weights = {"woman": (75, 15, 10), "man": (80, 15, 5), "nonbinary": (40, 20, 20, 20)}[gender]
        lo, hi = max(18, age - rng.randint(3, 7)), min(99, age + rng.randint(3, 9))
        fields += [("gender", gender), ("wants_gender", rng.choices(wants, weights)[0]), ("wants_age", f"{lo}-{hi}")]
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields]
    rows.append({"key": "neighborhood", "value": _home(intent) or rng.choice(NEIGHBORHOODS), "visibility": HIDDEN})
    # At most one optional detail (half of them none), and of a wish both sides share, its wider choices more often:
    # a differing optional detail makes a pair only close, so fewer and broader details fit more requests.
    details = [rng.choice(seed["details"])] if seed["details"] and rng.random() < 0.5 else []
    for d in details:
        options = d["value_options"]
        weights = [len(v) for v in options] if d["about"] != "me" and d["compare"] == "same" else None
        value = list(rng.choices(options, weights)[0])
        if d["name"] == "free time":
            value = _free_time(value, f"{headline} {intent}")
        rows.append({"key": f"{d['about']}:{d['name']}", "about": d["about"], "name": d["name"], "compare": d["compare"],
                     "steps": list(d["steps"]), "required": False, "value": value, "visibility": SHOWN})
    return {"name": name, "gender": gender, "birthday": birthday,
            "listing": {"intent_text": intent, "exactness": round(rng.uniform(0.5, 0.9), 2),
                        "fields": rows}}


CHUNK = 1000


def _refused_together(people: list) -> tuple:
    """The names the Warden's entry check refuses of these people added together, exactly as the server adds them
    (DemoSession.add_test_people on a session of real accounts), and its reasons as (name, why)."""
    s = probe._real_world(1)
    try:
        with s.lock, contextlib.redirect_stdout(io.StringIO()):
            s.add_test_people(people)
        ok = set(s.test_people.values())
        return [p["name"] for p in people if p["name"] not in ok], s.test_people_refused
    finally:
        s.store.close()


def refused(people: list, together: bool = False) -> tuple:
    """The indexes of the people the Warden's entry check refuses, and its reasons as (name, why). Each person goes
    through the same entry check the server runs (DemoSession.add_test_people), in chunks of CHUNK people on fresh
    sessions side by side: the check reads a listing's own words and, of the board, only the listings of the same
    person (one each here, every test person being their own) and the Warden's shared list (empty until its daily
    build), so a chunk refuses exactly whom all of them together would. together: all in one session, as the server
    does (about a minute and a half for 30,000: the check looks over the whole board for each new listing)."""
    if together or len(people) <= CHUNK:
        names, why = _refused_together(people)
    else:
        chunks = [people[i:i + CHUNK] for i in range(0, len(people), CHUNK)]
        with ProcessPoolExecutor(max_workers=min(len(chunks), os.cpu_count() or 1)) as pool:
            results = list(pool.map(_refused_together, chunks))
        names = [n for r, _ in results for n in r]
        why = [w for _, ws in results for w in ws]
    names = set(names)
    return {i for i, p in enumerate(people) if p["name"] in names}, why


def usable(seed: dict) -> dict:
    """The template with only what the Warden would take: request wordings and headlines with no pair of words it could
    read as a person's full name (a park's name can; the listing's own city and country can't), plain ones built from what it's looking for when none is left;
    no open detail under a built-in's name; and each detail's values in the scale's rule (on a scale, one step for
    yourself or the request, neighboring steps in order for what you'd like from them)."""
    intents = [i for i in seed["intent_options"] if not specific_person_problems(i, PLACE)]
    heads = [h for h in seed["headline_options"] if not specific_person_problems(h, PLACE)]
    details = []
    for d in seed["details"]:
        d = {**d, "name": d["name"].replace("-", " ")}
        if d["name"] in FIELD_REGISTRY or name_problems(d["name"]):
            continue
        options = []
        for vals in d["value_options"]:
            if d["compare"] == "steps":
                steps = [s.lower() for s in d["steps"]]
                at = sorted({steps.index(v.lower()) for v in vals if v.lower() in steps})
                if not at or (d["about"] != "them" and len(at) != 1) or at != list(range(at[0], at[-1] + 1)):
                    continue
                vals = [d["steps"][i] for i in at]
            if not any(_value_problems(v, VALUE_MAX) for v in vals):
                options.append(list(vals))
        if options:
            details.append({**d, "value_options": options})
    return {**seed, "intent_options": intents or [f"Looking for {seed['seeking']} in San Francisco."],
            "headline_options": heads or [f"Looking for {seed['seeking']}"[:60]], "details": details}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--count", type=int, default=30000)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--together", action="store_true", help="the last check with everyone in one session, as the server")
    args = ap.parse_args()
    started = time.monotonic()
    today = date.today().isoformat()
    seeds = [usable(s) for area in json.loads(SEEDS.read_text(encoding="utf-8")) for s in area["seeds"]]
    names, rng = set(), random.Random(args.seed)
    people, strikes, why_all, seeds_names = [], {}, [], {}
    for _ in range(20):  # each round fills what the last one lacked; a template refused 3 times is left out
        live = [i for i in range(len(seeds)) if strikes.get(i, 0) < 3]
        need = args.count - len(people)
        if need <= 0 or not live:
            break
        picks = [live[(len(people) + k) % len(live)] for k in range(need)]  # in turn, so each about as often
        batch = [person_for(seeds[i], 0, rng, names, today) for i in picks]
        for i, person in zip(picks, batch):
            seeds_names.setdefault(i, set()).add(person["name"])
        bad, why = refused(batch)
        why_all += why
        for k in bad:
            strikes[picks[k]] = strikes.get(picks[k], 0) + 1
            names.discard(batch[k]["name"])
        people += [p for k, p in enumerate(batch) if k not in bad]
    dropped = sorted(i for i, n in strikes.items() if n >= 3)
    for i in dropped:
        why = sorted({w for n, w in why_all if n in seeds_names.get(i, ())})[:2]
        print(f"Template left out: {seeds[i]['headline_options'][0]!r}: {why}", file=sys.stderr)
    for name, w in why_all[:15]:
        print(f"  refused once: {name}: {w}", file=sys.stderr)
    final_bad, _ = refused(people, args.together)  # everyone at their final place in the list, as the server adds them
    assert not final_bad, f"{len(final_bad)} refused together"
    data = json.dumps({"people": people}, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    OUT.write_bytes(gzip.compress(data, mtime=0))
    print(f"{len(people)} test people from {len(seeds) - len(dropped)} of {len(seeds)} templates "
          f"({len(why_all)} draws refused and redrawn) -> {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} KB) "
          f"in {time.monotonic() - started:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
