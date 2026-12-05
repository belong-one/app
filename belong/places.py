"""The world city list (SPEC §5, where and how far): where a shown city is, and how far apart two are.

Reads places.tsv once, the first time a place is asked about. That file is built from GeoNames
(https://www.geonames.org, the cities15000 dump and countryInfo, licensed CC BY 4.0) by
tools/make_gazetteer.py: every city of 15,000 people or more, with its country, approximate center,
population and a few Latin-script other names people type ("Lisboa", "NYC"), read only with a country. Data only: nothing in it is
about a person.

  - resolve(text, country=None): the place a city name stands for, compared ignoring case, accents and
    punctuation ("sao paulo" == "São Paulo", "St. Gallen" == "st gallen"). With a country, only a city in that
    country (an unknown country, or a city not in it, is no place), its own name before another name it goes by,
    then the bigger city. Without one, never a guess: only a city whose own name it is (another name never places
    anyone on its own), and only when every city of that name is in one country or the biggest has at least
    DOMINANT times the people of the biggest in any other country; otherwise no place (shared_by says where they
    are, so the agent can ask). A country's name or code is never read as a city of another country: with no
    country given, only as a city of that country by its own name.
  - sole_country(text): the country of the one city a name can stand for (by its own name or another), so a save
    fills that country in, says so, and the city is then read in it (agent_llm.build_draft); other_name_of(text)
    says when that was only another name, so the agent is told which city it was read as and can check.
  - country(text): a country by its English name, or its two- or three-letter ISO code.
  - countries_named(text): the countries a person's own words name by those same names and codes, for the app's
    agent check that a country it saves is one the person gave (agent_llm.own_country): a name in any case, a code
    only typed in capitals in words that aren't all capitals ("us", "can" or "IN" in a shouted line are words), and
    never a country's name that is only part of a longer name (a longer country's, or a capitalized name it is
    joined to).
  - center(city, country) and km_between(...): a distance is only ever read in the country shown with each city,
    as before: no country, or a city the list doesn't know there, is no distance, never a guess.
  - placed(listing): a listing with the center of its shown city in its shown country on it (Listing.center), the
    plain data matching reads, so nothing in belong/matching ever opens this file. The Warden puts it on every
    listing it admits (Warden.admit), whatever the listing came with.

Published with the Warden's files (attest.WARDEN_FILES, the data in attest.WARDEN_DATA), since the Warden reads it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .schema import SHOWN, Listing, km_apart, plain_place

DATA = Path(__file__).resolve().parent / "places.tsv"
DOMINANT = 10  # without a country, the biggest city of a name stands for it only with this many times the people of
#                the biggest of that name in any other country


@dataclass(frozen=True)
class Place:
    name: str          # the city's own name in the list ("Lisbon", "Frankfurt am Main")
    country: str       # its country's English name ("Portugal")
    code: str          # its country's two-letter ISO code ("PT")
    lat: float
    lon: float
    population: int

    @property
    def center(self) -> tuple:
        return (self.lat, self.lon)


def key(text) -> str:
    """A place name as it is looked up: plain_place (case, width, accents), then apostrophes taken out and
    every other mark that isn't a letter or digit read as a space ("St. John's" == "st johns")."""
    plain = plain_place(text) if isinstance(text, str) else None
    if not plain:
        return ""
    out = []
    for c in plain:
        if c in "'’ʼ`":
            continue
        out.append(c if c.isalnum() else " ")
    return " ".join("".join(out).split())


@dataclass(frozen=True)
class _Data:
    places: tuple            # Place, in file order
    names: dict              # key -> ((tier, index), ...): tier 0 the city's own name, 1 another name it goes by
    countries: dict          # key of a name or code -> (code, English name)


@lru_cache(maxsize=1)
def _data() -> _Data:
    places, names, countries = [], {}, {}
    with open(DATA, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            cols = line.split("\t")
            if cols[0] == "=":  # = <code> <code3> <English name>
                _, code, code3, name = cols
                for k in (key(code), key(code3), key(name)):
                    countries.setdefault(k, (code, name))
                continue
            name, ascii_name, code, lat, lon, population, others = cols
            i = len(places)
            places.append((name, code, float(lat), float(lon), int(population)))
            seen = set()
            for tier, text in [(0, name), (0, ascii_name)] + [(1, o) for o in others.split("|") if o]:
                k = key(text)
                if k and k not in seen:
                    seen.add(k)
                    names.setdefault(k, []).append((tier, i))
    by_code = {code: name for code, name in countries.values()}
    built = tuple(Place(n, by_code.get(c, c), c, la, lo, p) for n, c, la, lo, p in places)
    return _Data(built, {k: tuple(v) for k, v in names.items()}, countries)


def country(text) -> Optional[tuple]:
    """(two-letter code, English name) of a country written as its English name or ISO code, or None."""
    k = key(text)
    return _data().countries.get(k) if k else None


NAME_WORDS = 8  # the most words a country's English name in the list has (none has more)


def countries_named(text) -> set:
    """The two-letter codes of the countries the text names: any run of its words that is a country's English name
    (compared as key compares, any case), or a word that is a country's two- or three-letter ISO code typed in
    capitals, in a text that has small letters too (else every short word could be a code). Nothing else counts:
    another name a country goes by that the list doesn't have is not read as it.

    A country's name that is only part of a longer name is not that country: a run inside a longer country's name
    (the longest run wins), and, in a text with small letters, a run joined by a space alone to a capitalized word
    on either side that is neither a city nor a country the list knows, unless that word starts the text or a
    sentence (where any word is capitalized). So a state, region or street named after a country is no country."""
    if not isinstance(text, str) or not text.strip():
        return set()
    data, found = _data(), set()
    lowered = any(c.islower() for c in text)
    tokens = list(re.finditer(r"[^\W_]+(?:['’ʼ`][^\W_]+)*", text))
    for m in tokens:
        raw = m.group()
        hit = data.countries.get(key(raw))
        if hit and lowered and raw.isupper() and len(raw) in (2, 3) and key(raw) != key(hit[1]):
            found.add(hit[0])
    # Each word as key compares it, with the token it came from.
    words = [(w, t) for t, m in enumerate(tokens) for w in key(m.group()).split()]
    codes = {k for k, (code, name) in data.countries.items() if k != key(name)}
    runs = []
    for size in range(NAME_WORDS, 0, -1):
        for i in range(len(words) - size + 1):
            run = " ".join(w for w, _ in words[i:i + size])
            hit = data.countries.get(run)
            if hit and run not in codes and not any(a <= i and i + size <= b for a, b, _ in runs):
                runs.append((i, i + size, hit[0]))

    def joined(t: int, before: bool) -> bool:
        """Whether token t is a capitalized word joined by a space alone to the run beside it, and no place itself."""
        if t < 0 or t >= len(tokens):
            return False
        m, other = tokens[t], tokens[t + 1] if before else tokens[t - 1]
        gap = text[m.end():other.start()] if before else text[other.end():m.start()]
        if gap.strip() or not gap or not m.group()[:1].isupper():
            return False
        if before and not text[:m.start()].strip() or before and re.search(r"[.!?\n]\s*$", text[:m.start()]):
            return False  # the first word of the text or of a sentence
        k = key(m.group())
        return k not in data.names and k not in data.countries

    for i, j, code in runs:
        first, last = words[i][1], words[j - 1][1]
        if lowered and (joined(first - 1, True) or joined(last + 1, False)):
            continue
        found.add(code)
    return found


def country_name(text) -> Optional[str]:
    """A country's English name as the list writes it ("usa" -> "United States"), or None if it isn't one."""
    found = country(text)
    return found[1] if found else None


def candidates(text, country_text=None, own_name=False) -> list:
    """Every city a name can stand for, best first (its own name before another name it goes by, then the bigger
    city), in the given country only when one is given; own_name: only cities whose own name it is. A country's name
    or code is only ever a city of that country (and, with no country given, by its own name)."""
    data, k = _data(), key(text)
    if not k:
        return []
    hits = data.names.get(k, ())
    named = data.countries.get(k)  # the text is a country's name or code
    if country_text is not None and str(country_text).strip():
        found = country(country_text)
        if found is None or named is not None and named[0] != found[0]:
            return []
        hits = [h for h in hits if data.places[h[1]].code == found[0]]
    elif named is not None:
        hits = [h for h in hits if data.places[h[1]].code == named[0] and h[0] == 0]
    if own_name:
        hits = [h for h in hits if h[0] == 0]
    ranked = sorted(hits, key=lambda h: (h[0], -data.places[h[1]].population, h[1]))
    return [data.places[i] for _, i in ranked]


def resolve(text, country=None, own_name=False) -> Optional[Place]:
    """The place a city name stands for, read in `country` when one is given (see the module's docstring): without
    one, a city by its own name only, and only if it is the one city of that name it can be."""
    if country is not None and str(country).strip():
        found = candidates(text, country, own_name)
        return found[0] if found else None
    own = candidates(text, None, own_name=True)
    if not own:
        return None
    top, elsewhere = own[0], [p for p in own if p.code != own[0].code]
    return top if not elsewhere or top.population >= DOMINANT * elsewhere[0].population else None


def shared_by(text) -> list:
    """The countries (English names, the biggest city's first) of the cities a name can stand for, by its own name or
    another, when it is given without a country and resolve can't tell which one it is; [] when it can, or when the
    list has no city of that name."""
    if resolve(text) is not None:
        return []
    return list(dict.fromkeys(p.country for p in candidates(text)))


def sole_country(text) -> Optional[str]:
    """The country (its English name) of the one city a name can stand for, by its own name or another the list
    carries, else None: no city of that name, or more than one city (in one country or several), since another name
    shared by several cities is a district's or a common word's as often as a city's. Such a name isn't ambiguous:
    read in that country it is that city (resolve), so a save may fill the country in and say so, and, when it is
    only another name, say which city it was read as, so the agent can check it's the place the person meant. A
    country's name or code is never read as a city here either (candidates)."""
    found = {(p.name, p.code, p.lat, p.lon) for p in candidates(text)}
    return candidates(text)[0].country if len(found) == 1 else None


def other_name_of(text) -> Optional[Place]:
    """The city a name stands for only as another name the list carries for it (never its own name), when it is the
    one city of that name (sole_country), else None."""
    if sole_country(text) is None or candidates(text, None, own_name=True):
        return None
    return candidates(text)[0]


def center(city, country_text) -> Optional[tuple]:
    """A city's approximate center, read in the country given with it, or None (no country, or not known there)."""
    if not (isinstance(country_text, str) and country_text.strip()):
        return None
    place = resolve(city, country_text)
    return place.center if place else None


def distance_km(a: Place, b: Place) -> float:
    """Great-circle distance between two places' centers."""
    return km_apart(a.center, b.center)


def km_between(city_a, country_a, city_b, country_b) -> Optional[float]:
    """Great-circle distance between two cities, each read in its own country: 0 for the same city (by plain name)
    in the same country, None if either country is missing or either city isn't known in its country."""
    a, b, ca, cb = (plain_place(x) if isinstance(x, str) else None for x in (city_a, city_b, country_a, country_b))
    if not (a and b and ca and cb):
        return None
    if (a, ca) == (b, cb):
        return 0.0
    pa, pb = center(city_a, country_a), center(city_b, country_b)
    if pa is None or pb is None:
        return None
    return km_apart(pa, pb)


def placed(listing: Listing) -> Listing:
    """The listing with the center of the city it shows, read in the country it shows (Listing.center), or none:
    a hidden city or country, or a place the list doesn't know there, gives no center. Whatever center it came with
    is replaced."""
    city, where = listing.get("city"), listing.get("country")
    at = ()
    if city is not None and where is not None and city.visibility == SHOWN == where.visibility \
            and isinstance(city.value, str) and isinstance(where.value, str):
        at = center(city.value, where.value) or ()
    return listing if listing.center == at else replace(listing, center=at)


def canonical_place(city, country_text) -> tuple:
    """(city, country) as the list writes them, for an agent's save: a city the list knows, read in the country
    given (or, with none, the one city of that name it can be: resolve), takes its own name and its country's; a
    country alone takes its English name. What the list doesn't know, or can't tell, is kept exactly as written (no
    distance, never a guess)."""
    city = city if isinstance(city, str) and city.strip() else None
    country_text = country_text if isinstance(country_text, str) and country_text.strip() else None
    if city:
        if country_text and country(country_text) is None:
            return city, country_text  # a country the list doesn't know: nothing to read the city in
        place = resolve(city, country_text)
        if place:
            return place.name, place.country
    return city, (country_name(country_text) or country_text) if country_text else None


def countries() -> list:
    """Every country in the list as (two-letter code, English name), once each, in no particular order."""
    return sorted(set(_data().countries.values()))
