"""Build belong/places.tsv, Belong's world city list, from GeoNames.

Data: GeoNames (https://www.geonames.org), licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
Download https://download.geonames.org/export/dump/cities15000.zip (unzip it) and
https://download.geonames.org/export/dump/countryInfo.txt into a folder of their own, then run, from the repo:

    python3 -I tools/make_gazetteer.py <path>/cities15000.txt <path>/countryInfo.txt belong/places.tsv

Both files are read as untrusted data (paths as arguments, never run from their folder). The output is plain
UTF-8 text (published with the Warden's files and measured like them: attest.WARDEN_DATA), sorted so a rebuild
diffs cleanly:

    = <ISO code> <ISO3 code> <English name>                       one line per country
    <name> <ascii name, if it reads differently> <ISO code> <lat> <lon> <population> <other|names>

Other names: at most OTHER_NAMES per city, shortest first, in Latin script, capitalised as names are (GeoNames'
lower-case entries are machine transliterations), without digits, each reading differently from the city's own
names (places.key). Then, since cities15000 doesn't say which other names are current and which historic, only
those of a city of OTHER_NAME_MIN people or more, or sharing a word (of three letters or more) with its own name, are
kept (_kept): a small town's old name, which may be another city's name, never places anyone at that town. Nothing is
added or left out for any particular place.
"""
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from belong.places import key  # noqa: E402  (the same reading the lookups use)

OTHER_NAMES = 80
OTHER_NAME_MIN = 100_000
NAME_MAX = 40
HEADER = """\
# Belong's world city list: every city of 15,000 people or more, with its country, approximate centre,
# population and a few other names. Built by tools/make_gazetteer.py from GeoNames (https://www.geonames.org,
# cities15000 and countryInfo), licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Rebuild,
# don't edit. Columns (tab-separated): see tools/make_gazetteer.py.
"""


def _latin(text: str) -> bool:
    return all(not c.isalpha() or "LATIN" in unicodedata.name(c, "") for c in text)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).replace("|", " ").replace("\t", " ").split())


def _others(own: set, alternates: str) -> list:
    out, seen = [], set(own)
    for raw in alternates.split(","):
        text = _clean(raw)
        letters = [c for c in text if c.isalpha()]
        if not text or len(text) > NAME_MAX or not letters or not letters[0].isupper() or not _latin(text) \
                or any(c.isdigit() for c in text):
            continue
        k = key(text)
        if k and k not in seen:
            seen.add(k)
            out.append(text)
    return sorted(out, key=lambda t: (len(t), t))[:OTHER_NAMES]


def _kept(own: set, others: list, population: int) -> list:
    """The other names a city keeps (see the docstring): all of a city of OTHER_NAME_MIN people or more, else only those
    sharing a word of three letters or more with one of its own names (own: their keys)."""
    if population >= OTHER_NAME_MIN:
        return others
    words = {w for k in own for w in k.split() if len(w) >= 3}
    return [o for o in others if words & set(key(o).split())]


def main(cities_path: str, countries_path: str, out_path: str) -> None:
    countries = []
    for line in Path(countries_path).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        cols = line.split("\t")
        countries.append(("=", cols[0], cols[1], _clean(cols[4])))
    known = {c[1] for c in countries}
    rows = []
    for line in Path(cities_path).read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if len(cols) < 15 or cols[8] not in known:
            continue
        name, ascii_name = _clean(cols[1]), _clean(cols[2])
        if not name or name.startswith(("#", "=")):
            continue
        ascii_name = ascii_name if key(ascii_name) != key(name) else ""
        own = {key(name), key(ascii_name)} - {""}
        others = _kept(own, _others(own, cols[3]), int(cols[14] or 0))
        rows.append((cols[8], key(name), name, ascii_name, f"{float(cols[4]):.3f}", f"{float(cols[5]):.3f}",
                     str(int(cols[14] or 0)), "|".join(others)))
    rows.sort()
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(HEADER)
        for c in sorted(countries, key=lambda c: c[1]):
            f.write("\t".join(c) + "\n")
        for code, _, name, ascii_name, lat, lon, population, others in rows:
            f.write("\t".join((name, ascii_name, code, lat, lon, population, others)) + "\n")
    print(f"{out_path}: {len(countries)} countries, {len(rows)} cities, {Path(out_path).stat().st_size:,} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
