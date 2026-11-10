"""The world city list (places.py, SPEC §5): any city of 15,000 people or more, from any country, with no list of
particular places anywhere in the code. Every place here is outside the demo's own stories."""
from __future__ import annotations

import unittest
from dataclasses import replace
from unittest import mock

from belong import agent_llm, attest, places
from belong.matching.contract import Proposal
from belong.matching.marketboard import Marketboard
from belong.matching.matcher import OfflineMatcher, ShownView
from belong.matching.narrow import within_reach
from belong.places import canonical_place, country, distance_km, km_between, placed, resolve
from belong.schema import HIDDEN, km_apart
from belong.warden import reason_text
from tests.helpers import detail, fld, listing, person, warden


def at(text, where=None):
    p = resolve(text, where)
    return (p.name, p.country) if p else None


def roommate(pid, city, country_text, travel=None):
    fields = [fld("first_name", pid.title()), fld("city", city), fld("country", country_text), fld("kind", "other"),
              fld("seeking", "a roommate"), fld("offering", "a roommate"), detail("move in month", "March", "both")]
    if travel:
        fields.append(fld("travel", travel))
    return listing(pid, f"Looking for a roommate in {city}, moving in March.", fields)


def pairs(*listings):
    w, board = warden(), Marketboard()
    for l in listings:
        assert w.admit(person(l.person_id), l, board, history=True).accepted
    return w, board, {frozenset((p.person_a, p.person_b)) for p in OfflineMatcher().match(board).proposals}


class Resolve(unittest.TestCase):
    def test_cities_of_many_countries_with_accents_case_and_punctuation(self):
        self.assertEqual(at("Reykjavik"), ("Reykjavík", "Iceland"))
        self.assertEqual(at("BOGOTA"), at("Bogotá"))
        self.assertEqual(at("bogota")[1], "Colombia")
        self.assertEqual(at("montreal", "Canada"), ("Montréal", "Canada"))
        self.assertEqual(at("Nairobi"), ("Nairobi", "Kenya"))
        self.assertEqual(at("st. gallen"), at("Sankt Gallen"))
        self.assertEqual(at("Zurich")[1], "Switzerland")
        self.assertEqual(at("  Wellington ", "new zealand"), ("Wellington", "New Zealand"))
        self.assertEqual(at("Ulaanbaatar")[1], "Mongolia")

    def test_other_names_people_type(self):
        self.assertEqual(at("Saigon"), ("Ho Chi Minh City", "Vietnam"))
        self.assertEqual(at("Bombay"), ("Mumbai", "India"))
        self.assertEqual(at("Wien"), ("Vienna", "Austria"))
        self.assertEqual(at("Praha"), ("Prague", "Czechia"))
        self.assertEqual(at("Den Haag")[1], "The Netherlands")
        self.assertEqual(at("NYC"), ("New York City", "United States"))

    def test_an_ambiguous_name_is_read_in_the_country_given_else_the_biggest(self):
        self.assertEqual(at("Córdoba")[1], "Argentina")
        self.assertEqual(at("Cordoba", "Spain"), ("Córdoba", "Spain"))
        self.assertEqual(at("Paris")[1], "France")
        self.assertEqual(at("Paris", "United States")[1], "United States")
        self.assertEqual(at("London", "CA")[1], "Canada")
        self.assertEqual(at("Valencia", "Spain")[1], "Spain")
        self.assertEqual(at("Valencia", "VE")[1], "Venezuela")

    def test_what_the_list_doesnt_know_is_no_place(self):
        self.assertIsNone(resolve("Qwertyburg"))
        self.assertIsNone(resolve("Nairobi", "Peru"))  # never read in another country
        self.assertIsNone(resolve("Nairobi", "Narnia"))  # nor in a country the list doesn't know
        self.assertIsNone(resolve(""))
        self.assertIsNone(resolve(None))

    def test_countries_by_name_or_iso_code(self):
        self.assertEqual(country("New Zealand"), ("NZ", "New Zealand"))
        self.assertEqual(country("nzl"), ("NZ", "New Zealand"))
        self.assertEqual(country("nz"), ("NZ", "New Zealand"))
        self.assertEqual(country("Côte d'Ivoire") or country("Ivory Coast"), ("CI", "Ivory Coast"))
        self.assertIsNone(country("Narnia"))


class Distances(unittest.TestCase):
    def test_distances_between_cities_never_in_the_demo(self):
        self.assertAlmostEqual(km_between("Buenos Aires", "Argentina", "Montevideo", "Uruguay"), 205, delta=15)
        self.assertAlmostEqual(km_between("Johannesburg", "South Africa", "Pretoria", "South Africa"), 55, delta=8)
        self.assertAlmostEqual(km_between("Wellington", "New Zealand", "Lower Hutt", "New Zealand"), 13, delta=5)
        self.assertAlmostEqual(distance_km(resolve("Quito"), resolve("Guayaquil")), 270, delta=20)
        self.assertEqual(km_between("Gent", "Belgium", "Ghent", "Belgium"), 0.0)  # two names for one city
        self.assertEqual(km_apart((0.0, 0.0), (0.0, 0.0)), 0.0)

    def test_no_country_or_an_unknown_place_is_no_distance(self):
        self.assertIsNone(km_between("Johannesburg", None, "Pretoria", "South Africa"))
        self.assertIsNone(km_between("Johannesburg", "South Africa", "Qwertyburg", "South Africa"))
        self.assertIsNone(km_between("Johannesburg", "Kenya", "Pretoria", "South Africa"))
        self.assertEqual(km_between("Qwertyburg", "Kenya", "qwertyburg ", "kenya"), 0.0)  # still the same name

    def test_placed_reads_only_the_shown_city_and_country_and_replaces_any_centre_given(self):
        shown = roommate("pa", "Johannesburg", "South Africa")
        self.assertAlmostEqual(placed(shown).centre[0], resolve("Johannesburg").lat)
        hidden_city = replace(shown, fields=tuple(fld("city", "Johannesburg", HIDDEN) if f.key == "city" else f
                                                  for f in shown.fields))
        self.assertEqual(placed(hidden_city).centre, ())
        self.assertEqual(placed(replace(hidden_city, centre=(1.0, 2.0))).centre, ())
        self.assertEqual(placed(roommate("pb", "Qwertyburg", "Kenya")).centre, ())


class TheWardenAndMatchingUseIt(unittest.TestCase):
    def test_the_warden_puts_the_centre_on_and_never_takes_the_listings_own(self):
        w, board = warden(), Marketboard()
        claimed = replace(roommate("pa", "Lima", "Peru"), centre=(48.85, 2.35))  # says it is in Paris
        self.assertTrue(w.admit(person("pa"), claimed, board).accepted)
        self.assertEqual(board.listing("pa").centre, resolve("Lima", "Peru").centre)
        hidden = replace(roommate("pb", "Lima", "Peru"), centre=(48.85, 2.35))
        hidden = replace(hidden, fields=tuple(fld("country", "Peru", HIDDEN) if f.key == "country" else f
                                              for f in hidden.fields))
        self.assertTrue(w.admit(person("pb"), hidden, board).accepted)
        self.assertEqual(board.listing("pb").centre, ())
        self.assertEqual(ShownView(replace(hidden, centre=(1.0, 2.0))).centre, ())  # a hidden country: no centre

    def test_travel_distance_between_cities_of_any_country(self):
        far = "Up to 100 km"
        self.assertEqual(pairs(roommate("pa", "Johannesburg", "South Africa", far),
                               roommate("pb", "Pretoria", "South Africa", far))[2], {frozenset(("pa", "pb"))})
        self.assertEqual(pairs(roommate("pa", "Johannesburg", "South Africa", "Up to 30 km"),
                               roommate("pb", "Pretoria", "South Africa", far))[2], set())  # about 55 km
        self.assertEqual(pairs(roommate("pa", "Johannesburg", "South Africa"),
                               roommate("pb", "Pretoria", "South Africa", far))[2], set())  # stays in their city
        self.assertEqual(pairs(roommate("pa", "Buenos Aires", "Argentina", far),
                               roommate("pb", "Montevideo", "Uruguay", far))[2], set())  # not the same country
        self.assertEqual(pairs(roommate("pa", "Saigon", "Vietnam"),
                               roommate("pb", "Ho Chi Minh City", "Vietnam"))[2], {frozenset(("pa", "pb"))})  # 0 km

    def test_within_reach_reads_the_centre_only_from_shown_places(self):
        a, b = placed(roommate("pa", "Johannesburg", "South Africa", "Up to 100 km")), \
            placed(roommate("pb", "Pretoria", "South Africa", "Up to 100 km"))
        self.assertEqual(within_reach(ShownView(a), ShownView(b)), "city")
        self.assertIsNone(within_reach(ShownView(replace(a, centre=())), ShownView(b)))

    def test_narrowing_looks_in_every_square_in_reach(self):
        from belong.matching.narrow import _squares_within
        # Across 180 degrees: a point just west of it reaches the squares at the other end of the map.
        self.assertIn((-17, -180), _squares_within((-16.5, 179.9), 30))
        self.assertIn((-17, 179), _squares_within((-16.5, 179.9), 0))
        # Far north, a degree of longitude is short, so more squares are in reach.
        near_pole = _squares_within((78.2, 15.6), 100)
        self.assertTrue({(78, c) for c in range(10, 21)} <= set(near_pole))
        self.assertEqual(pairs(roommate("pa", "Suva", "Fiji", far := "Up to 30 km"), roommate("pb", "Nasinu", "Fiji", far))[2],
                         {frozenset(("pa", "pb"))})
        self.assertEqual(pairs(roommate("pa", "Tromsø", "Norway", far), roommate("pb", "Tromso", "Norway"))[2],
                         {frozenset(("pa", "pb"))})

    def test_the_wardens_near_one_another_reason(self):
        za = ("South Africa", "South Africa")
        self.assertEqual(reason_text([("city", "Johannesburg", "Pretoria")], za),
                         "You're near one another: Johannesburg and Pretoria.")
        self.assertEqual(reason_text([("city", "Johannesburg", "Cape Town")], za),
                         "You're in Johannesburg; they're in Cape Town.")
        self.assertEqual(reason_text([("city", "Saigon", "Ho Chi Minh City")], ("Vietnam", "Vietnam")),
                         "You're both in Ho Chi Minh City.")
        def placed_in(pid, city):
            return listing(pid, "Looking for a roommate, moving in March.", [
                fld("first_name", pid.title()), fld("city", city), fld("country", "South Africa"),
                fld("seeking", "a roommate"), fld("offering", "a roommate")])
        w, board = warden(), Marketboard()
        for l in (placed_in("pa", "Johannesburg"), placed_in("pb", "Pretoria")):
            assert w.admit(person(l.person_id), l, board, history=True).accepted
        intro = w.exit_introduction(Proposal("pa", "pb", True, True, 1.0, 1.0, 0.1, ("city",), ()), board)
        self.assertIsNotNone(intro)
        self.assertEqual((intro.a_view["reason"], intro.b_view["reason"]),
                         ("You're near one another: Johannesburg and Pretoria.",
                          "You're near one another: Pretoria and Johannesburg."))

    def test_matching_never_reads_the_list(self):
        """The listings carry their centres; matching runs with the list's reader switched off."""
        far = "Up to 100 km"
        w, board = warden(), Marketboard()
        for l in (roommate("pa", "Johannesburg", "South Africa", far), roommate("pb", "Pretoria", "South Africa", far)):
            assert w.admit(person(l.person_id), l, board, history=True).accepted

        def no_reading():
            raise AssertionError("matching read the world city list")
        with mock.patch.object(places, "_data", no_reading), mock.patch.object(places, "resolve", no_reading):
            found = {frozenset((p.person_a, p.person_b)) for p in OfflineMatcher().match(board).proposals}
        self.assertEqual(found, {frozenset(("pa", "pb"))})


class AgentsSaveTheListsNames(unittest.TestCase):
    def test_canonical_place(self):
        self.assertEqual(canonical_place("lisboa", None), ("Lisbon", "Portugal"))
        self.assertEqual(canonical_place("nyc", "usa"), ("New York City", "United States"))
        self.assertEqual(canonical_place("Qwertyburg", "kenya"), ("Qwertyburg", "Kenya"))  # kept, never a guess
        self.assertEqual(canonical_place("Lagos", "Narnia"), ("Lagos", "Narnia"))
        self.assertEqual(canonical_place(None, "nzl"), (None, "New Zealand"))
        self.assertEqual(canonical_place("Nairobi", "Peru"), ("Nairobi", "Peru"))  # not there: as written

    def test_a_model_agents_save_takes_the_lists_names(self):
        args = {"intent_text": "Looking for a chess partner, weekday evenings.", "kind": "other", "exactness": 0.6,
                "fields": [{"key": "city", "values": ["saigon"], "visibility": "shown"},
                           {"key": "seeking", "values": ["a chess partner"], "visibility": "shown"},
                           {"key": "offering", "values": ["a chess partner"], "visibility": "shown"}]}
        draft, problems, notes = agent_llm.build_draft(args, "Ana", "30-34")
        by = {f["key"]: f["value"] for f in draft["fields"]}
        self.assertEqual((by["city"], by["country"]), ("Ho Chi Minh City", "Vietnam"))
        self.assertTrue(any("Ho Chi Minh City, Vietnam" in n for n in notes), notes)
        args["fields"].append({"key": "country", "values": ["Narnia"], "visibility": "shown"})
        draft, problems, notes = agent_llm.build_draft(args, "Ana", "30-34")
        by = {f["key"]: f["value"] for f in draft["fields"]}
        self.assertEqual((by["city"], by["country"]), ("saigon", "Narnia"))
        self.assertTrue(any("'Narnia' isn't a country" in n for n in notes), notes)


class Published(unittest.TestCase):
    def test_the_list_is_published_and_measured_with_the_warden(self):
        m = attest.measurements()
        self.assertIn("places.py", attest.WARDEN_FILES)
        self.assertIn("places.tsv", m["groups"]["warden"])
        self.assertIn("places.tsv", m["open_source_files"])
        self.assertIn("CC BY 4.0", attest.open_source_text("places.tsv").split("\n", 3)[2])

    def test_the_file_is_small_and_sorted(self):
        self.assertLess(places.DATA.stat().st_size, 2_500_000)
        lines = [l.split("\t") for l in places.DATA.read_text(encoding="utf-8").splitlines() if not l.startswith("#")]
        cities = [(c[2], places.key(c[0]), c[0], c[1], c[3], c[4]) for c in lines if c[0] != "="]
        self.assertGreater(len(cities), 30000)
        self.assertEqual(cities, sorted(cities))


if __name__ == "__main__":
    unittest.main()
