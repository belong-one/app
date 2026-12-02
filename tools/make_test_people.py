"""Build the pre-alpha simulated test people (server.PRE_ALPHA_TEST_PEOPLE; TRUST.md #162): 5,000 people in San
Francisco, each with a color for a last name ("Sam Fuchsia") so anyone can tell them apart, from the listing templates
in tools/test_people_seeds.json. Deterministic: the same templates and seed give the same file. Every person is put
through the Warden's entry check here first, and a template any of whose people would be refused is left out (said).

    python3 tools/make_test_people.py [--count 5000] [--seed 2026]

Writes belong/test_people_sf.json.gz. To remove every test person, see PRE_ALPHA_TEST_PEOPLE in belong/server.py."""
from __future__ import annotations

import argparse
import contextlib
import gzip
import io
import json
import random
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from belong import probe  # noqa: E402
from belong.schema import FIELD_REGISTRY, HIDDEN, SHOWN, VALUE_MAX, _value_problems, age_band_on, name_problems  # noqa: E402
from belong.warden import specific_person_problems  # noqa: E402

SEEDS = ROOT / "tools" / "test_people_seeds.json"
OUT = ROOT / "belong" / "test_people_sf.json.gz"

# Colors that are rarely real last names, so every test person reads as one at a glance.
COLORS = """Fuchsia Teal Crimson Indigo Amber Cerulean Magenta Scarlet Violet Saffron Cobalt Coral Ochre Sienna Mauve Lilac
Jade Emerald Umber Azure Vermilion Chartreuse Turquoise Maroon Lavender Periwinkle Aquamarine Burgundy Cinnabar Russet
Sepia Taupe Topaz Celadon Cyan Plum Mahogany Tangerine Marigold Goldenrod Orchid Carmine Cerise Viridian Sapphire Ruby
Garnet Amethyst Mint Lemon Pewter Sable Heliotrope Wisteria Gamboge Puce Chartreux Apricot Persimmon Saffronite""".split()
COLORS = [c for c in dict.fromkeys(COLORS) if c not in ("Chartreux", "Saffronite")]

WOMEN = """Ava Maya Sofia Olivia Emma Isabella Mia Chloe Zoe Grace Lily Hannah Nora Leah Aria Layla Priya Ananya Mei Yuna
Hana Sakura Jia Lin Mariana Lucia Camila Valentina Gabriela Elena Ines Carmen Rosa Amara Zainab Aisha Fatima Leila Noor
Sara Rachel Rebecca Naomi Ruth Esther Talia Claire Julia Anna Kate Megan Emily Sarah Jessica Lauren Nicole Ashley Amanda
Tiffany Kim Linh Thao Mai Anh Hoa Ngoc Sunita Kavya Meera Divya Riya Tara Nadia Yasmin Imani Nia Kiara Jada Aaliyah Simone
Monique Brianna Erin Molly Fiona Siobhan Ingrid Astrid Freya Lena Greta Marta Paula Beatriz Luisa Daniela Paola Ximena""".split()
MEN = """Liam Noah Ethan Lucas Mason Logan James Benjamin Elijah Oliver Daniel Henry Samuel Jack Owen Leo Caleb Isaac Nathan
Adrian Mateo Diego Santiago Javier Carlos Miguel Rafael Andres Luis Pablo Marco Tomas Hiro Kenji Takumi Ren Sora Wei Jun
Hao Minh Duc Tuan Bao Arjun Rohan Vikram Aditya Rahul Kiran Dev Omar Yusuf Karim Tariq Hassan Ali Malik Darius Andre
Marcus Jamal Terrence Isaiah Xavier Theo Felix Hugo Anton Lars Erik Nils Mikael Stefan Jonas Ivan Dmitri Pavel Sergei
Patrick Sean Connor Declan Brendan Kevin Brian Eric Jason Ryan Tyler Kyle Justin Aaron Paul Mark David Michael Joseph""".split()
EITHER = """Alex Sam Jordan Taylor Riley Casey Morgan Avery Quinn Rowan Sage Jamie Robin Kai Remy Ari Eden Skyler Emerson
Finley Hayden Reese Parker Blake Dakota Marlowe River Shiloh Arden Elliot""".split()

NEIGHBORHOODS = """Mission District|Noe Valley|Castro|Haight-Ashbury|Inner Sunset|Outer Sunset|Inner Richmond|Outer Richmond|
Marina|Pacific Heights|Nob Hill|Russian Hill|North Beach|Chinatown|SoMa|Mission Bay|Potrero Hill|Dogpatch|Bernal Heights|
Glen Park|Excelsior|Bayview|Hayes Valley|Lower Haight|Western Addition|Japantown|Tenderloin|Financial District|
Cole Valley|Twin Peaks|West Portal|Visitacion Valley|Presidio Heights|Lake Street|Duboce Triangle""".replace("\n", "").split("|")


def person_for(seed: dict, n: int, rng: random.Random, names: set, today: str) -> dict:
    gender = rng.choices(("woman", "man", "nonbinary"), (47, 47, 6))[0]
    pool = {"woman": WOMEN + EITHER[:10], "man": MEN + EITHER[:10], "nonbinary": EITHER}[gender]
    while True:
        name = f"{rng.choice(pool)} {rng.choice(COLORS)}"
        if name not in names:
            names.add(name)
            break
    age = min(70, max(21, int(rng.gauss(34, 9))))
    year = int(today[:4]) - age
    birthday = f"{year:04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
    if age_band_on(birthday, today) is None:
        birthday = f"{year:04d}-01-01"
    fields = [("kind", seed["kind"]), ("first_name", name), ("country", "United States"), ("city", "San Francisco"),
              ("travel", rng.choices(("Same city", "Up to 30 km"), (80, 20))[0]),
              ("seeking", seed["seeking"]), ("offering", seed["offering"]),
              ("headline", rng.choice(seed["headline_options"])), ("topics", list(seed["topics"])),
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
    rows.append({"key": "neighborhood", "value": rng.choice(NEIGHBORHOODS), "visibility": HIDDEN})
    for d in seed["details"]:
        rows.append({"key": f"{d['about']}:{d['name']}", "about": d["about"], "name": d["name"], "compare": d["compare"],
                     "steps": list(d["steps"]), "required": False, "value": list(rng.choice(d["value_options"])),
                     "visibility": SHOWN})
    return {"name": name, "gender": gender, "birthday": birthday,
            "listing": {"intent_text": rng.choice(seed["intent_options"]), "exactness": round(rng.uniform(0.5, 0.9), 2),
                        "fields": rows}}


def refused(people: list) -> tuple:
    """The indexes of the people the Warden's entry check refuses, and its reasons as (name, why)."""
    s = probe._real_world(1)
    try:
        with s.lock, contextlib.redirect_stdout(io.StringIO()):
            s.add_test_people(people)
        ok = set(s.test_people.values())
        return {i for i, p in enumerate(people) if p["name"] not in ok}, s.test_people_refused
    finally:
        s.store.close()


def usable(seed: dict) -> dict:
    """The template with only what the Warden would take: request wordings and headlines with no pair of words it could
    read as a person's full name (a park's name can), plain ones built from what it's looking for when none is left;
    no open detail under a built-in's name; and each detail's values in the scale's rule (on a scale, one step for
    yourself or the request, neighboring steps in order for what you'd like from them)."""
    intents = [i for i in seed["intent_options"] if not specific_person_problems(i)]
    heads = [h for h in seed["headline_options"] if not specific_person_problems(h)]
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
    ap.add_argument("--count", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    today = date.today().isoformat()
    seeds = [usable(s) for area in json.loads(SEEDS.read_text(encoding="utf-8")) for s in area["seeds"]]
    names, rng = set(), random.Random(args.seed)
    people, strikes, why_all, seeds_names = [], {}, [], {}
    for _ in range(20):  # each round fills what the last one lacked; a template refused 3 times is left out
        live = [i for i in range(len(seeds)) if strikes.get(i, 0) < 3]
        need = args.count - len(people)
        if need <= 0 or not live:
            break
        picks = [live[(len(people) + k) % len(live)] if len(people) + k < len(live) else rng.choice(live)
                 for k in range(need)]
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
    final_bad, _ = refused(people)  # all together, as the server will add them
    assert not final_bad, f"{len(final_bad)} refused together"
    data = json.dumps({"people": people}, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    OUT.write_bytes(gzip.compress(data, mtime=0))
    print(f"{len(people)} test people from {len(seeds) - len(dropped)} of {len(seeds)} templates "
          f"({len(why_all)} draws refused and redrawn) -> {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
