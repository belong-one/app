"""The world city list (places.py, SPEC §5): any city of 15,000 people or more, from any country, with no list of
particular places anywhere in the code. Every place here is outside the demo's own stories."""
from __future__ import annotations

import copy
import unittest
from dataclasses import replace
from unittest import mock

from belong import agent, agent_llm, attest, places
from belong.matching.contract import Proposal
from belong.matching.marketboard import Marketboard
from belong.matching.matcher import ShownView
from tests.helpers import ai_matcher
from belong.matching.narrow import _squares_within, within_reach
from belong.places import canonical_place, country, distance_km, km_between, placed, resolve
from belong.schema import HIDDEN, km_apart
from belong.warden import reason_text
from tests.helpers import detail, fld, listing, person, warden
from tests.helpers import born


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
    return w, board, {frozenset((p.person_a, p.person_b)) for p in ai_matcher().match(board).proposals}


class Resolve(unittest.TestCase):
    def test_cities_of_many_countries_with_accents_case_and_punctuation(self):
        self.assertEqual(at("Reykjavik"), ("Reykjavík", "Iceland"))
        self.assertEqual(at("BOGOTA"), at("Bogotá"))
        self.assertEqual(at("bogota")[1], "Colombia")
        self.assertEqual(at("montreal", "Canada"), ("Montréal", "Canada"))
        self.assertEqual(at("Nairobi"), ("Nairobi", "Kenya"))
        self.assertEqual(at("st. gallen", "Switzerland"), at("Sankt Gallen"))
        self.assertEqual(at("Zurich")[1], "Switzerland")
        self.assertEqual(at("  Wellington ", "new zealand"), ("Wellington", "New Zealand"))
        self.assertEqual(at("Ulaanbaatar", "Mongolia")[1], "Mongolia")

    def test_other_names_people_type_read_in_their_country(self):
        self.assertEqual(at("Saigon", "Vietnam"), ("Ho Chi Minh City", "Vietnam"))
        self.assertEqual(at("Bombay", "IN"), ("Mumbai", "India"))
        self.assertEqual(at("Wien", "Austria"), ("Vienna", "Austria"))
        self.assertEqual(at("Praha", "cz"), ("Prague", "Czechia"))
        self.assertEqual(at("Den Haag", "nl")[1], "The Netherlands")
        self.assertEqual(at("NYC", "usa"), ("New York City", "United States"))

    def test_another_name_alone_never_places_anyone(self):
        """Without a country, only a city's own name is read: another name a city goes by never renames or places
        anyone on its own."""
        for text in ("Saigon", "Bombay", "Wien", "Praha", "NYC", "st. gallen"):
            self.assertIsNone(resolve(text), text)
        self.assertEqual(places.shared_by("Wien"), ["Austria"])
        self.assertEqual(places.sole_country("Wien"), "Austria")  # one city: an agent's save fills it in and says so
        self.assertEqual(places.other_name_of("Wien").name, "Vienna")  # ... and says which city it read it as

    def test_another_name_several_cities_carry_fills_in_no_country(self):
        """Another name the list carries for more than one city, even all in one country, is a district's or a common
        word's as often as a city's: no country is filled in from it. Checked over the whole list, not examples."""
        data = places._data()
        for k, hits in data.names.items():
            if hits and all(h[0] != 0 for h in hits) and not data.countries.get(k):
                many = len({(data.places[i].name, data.places[i].code, data.places[i].lat) for _, i in hits}) > 1
                if many:
                    self.assertIsNone(places.sole_country(k), k)
                    self.assertIsNone(places.other_name_of(k), k)

    def test_a_small_towns_other_name_never_places_anyone_at_it(self):
        """cities15000 doesn't say which other names are historic, so the list keeps only those of a big city or
        sharing a word with the city's own name: in a country, a name that is only an old name of some small town
        there gives no place, never that town."""
        from tools.make_gazetteer import OTHER_NAME_MIN
        for line in places.DATA.read_text(encoding="utf-8").splitlines():
            cols = line.split("\t")
            if line.startswith("#") or cols[0] == "=" or not cols[6] or int(cols[5]) >= OTHER_NAME_MIN:
                continue
            words = {w for n in cols[:2] for w in places.key(n).split() if len(w) >= 3}
            for other in cols[6].split("|"):
                self.assertTrue(words & set(places.key(other).split()), (cols[0], other))
        # Two capitals' names, each also a historic name of a small town in another country, and a big city's
        # current other name in the same place.
        for capital in ("Berlin", "Moscow"):
            home = resolve(capital)
            for p in places.candidates(capital):
                if p.code != home.code:
                    self.assertEqual(places.key(p.name), places.key(capital), (capital, p))  # only by its own name
        self.assertEqual(at("Saint Albans", "United Kingdom"), ("St Albans", "United Kingdom"))  # shares a word

    def test_a_name_several_countries_cities_share_is_no_guess(self):
        """Without a country, a name whose cities are in more than one country stands for the biggest only when it
        has DOMINANT times the people of the biggest elsewhere; otherwise no place, and shared_by says where."""
        for text in ("Victoria", "Kingston", "Cambridge", "Valencia", "Hamilton", "Córdoba"):
            self.assertIsNone(resolve(text), text)
            self.assertGreater(len(places.shared_by(text)), 1, text)
            self.assertEqual(canonical_place(text, None), (text, None))
        self.assertIn("Canada", places.shared_by("Victoria"))
        self.assertEqual(at("Victoria", "Canada"), ("Victoria", "Canada"))
        self.assertEqual(at("Portland")[1], "United States")  # every city of the name in one country
        self.assertEqual(places.shared_by("Portland"), [])
        self.assertEqual(at("Reykjavik"), ("Reykjavík", "Iceland"))  # the only one

    def test_a_country_typed_as_a_city_is_never_another_countrys_city(self):
        for text in ("India", "Jordan", "Mexico", "Georgia", "us", "NZL"):
            self.assertIsNone(resolve(text), text)
            self.assertEqual(canonical_place(text, None), (text, None))
            self.assertEqual(places.shared_by(text), [])
        self.assertIsNone(resolve("Mexico", "Philippines"))  # nor in another country given with it
        self.assertEqual(at("Mexico", "Mexico"), ("Mexico City", "Mexico"))  # in its own country, by another name
        self.assertEqual(at("Singapore"), ("Singapore", "Singapore"))  # a city of that country by its own name

    def test_an_ambiguous_name_is_read_in_the_country_given(self):
        self.assertEqual(at("Cordoba", "Spain"), ("Córdoba", "Spain"))
        self.assertEqual(at("Cordoba", "Argentina"), ("Córdoba", "Argentina"))
        self.assertEqual(at("Paris")[1], "France")  # many times bigger than any other Paris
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

    def test_placed_reads_only_the_shown_city_and_country_and_replaces_any_center_given(self):
        shown = roommate("pa", "Johannesburg", "South Africa")
        self.assertAlmostEqual(placed(shown).center[0], resolve("Johannesburg").lat)
        hidden_city = replace(shown, fields=tuple(fld("city", "Johannesburg", HIDDEN) if f.key == "city" else f
                                                  for f in shown.fields))
        self.assertEqual(placed(hidden_city).center, ())
        self.assertEqual(placed(replace(hidden_city, center=(1.0, 2.0))).center, ())
        self.assertEqual(placed(roommate("pb", "Qwertyburg", "Kenya")).center, ())


class TheWardenAndMatchingUseIt(unittest.TestCase):
    def test_the_warden_puts_the_center_on_and_never_takes_the_listings_own(self):
        w, board = warden(), Marketboard()
        claimed = replace(roommate("pa", "Lima", "Peru"), center=(48.85, 2.35))  # says it is in Paris
        self.assertTrue(w.admit(person("pa"), claimed, board).accepted)
        self.assertEqual(board.listing("pa").center, resolve("Lima", "Peru").center)
        hidden = replace(roommate("pb", "Lima", "Peru"), center=(48.85, 2.35))
        hidden = replace(hidden, fields=tuple(fld("country", "Peru", HIDDEN) if f.key == "country" else f
                                              for f in hidden.fields))
        self.assertTrue(w.admit(person("pb"), hidden, board).accepted)
        self.assertEqual(board.listing("pb").center, ())
        self.assertEqual(ShownView(replace(hidden, center=(1.0, 2.0))).center, ())  # a hidden country: no center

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

    def test_within_reach_reads_the_center_only_from_shown_places(self):
        a, b = placed(roommate("pa", "Johannesburg", "South Africa", "Up to 100 km")), \
            placed(roommate("pb", "Pretoria", "South Africa", "Up to 100 km"))
        self.assertEqual(within_reach(ShownView(a), ShownView(b)), "city")
        self.assertIsNone(within_reach(ShownView(replace(a, center=())), ShownView(b)))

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

    def test_a_center_on_the_180th_meridian_is_posted_where_it_is_looked_for(self):
        """Longitude 180 and -180 are one line: a center on it is posted in the square the lookup wraps to, so two
        listings a few km apart across it find each other either way."""
        from belong.matching.matcher import understood
        from belong.matching.narrow import _square, shortlists
        self.assertEqual(_square((-16.5, 180.0)), _square((-16.5, -180.0)))
        self.assertIn(_square((-16.5, 180.0)), _squares_within((-16.5, -179.95), 30))
        for east, west in (((-16.5, 180.0), (-16.5, -179.95)), ((-16.5, -180.0), (-16.5, 179.95))):
            a = replace(roommate("pa", "Aaa", "Fiji", "Up to 30 km"), center=east)
            b = replace(roommate("pb", "Bbb", "Fiji", "Up to 30 km"), center=west)
            views = {l.person_id: ShownView(l) for l in (a, b)}
            self.assertEqual(within_reach(views["pa"], views["pb"]), "city")
            lists = shortlists({pid: understood(v) for pid, v in views.items()}, views)
            self.assertEqual((lists["pa"], lists["pb"]), (["pb"], ["pa"]), east)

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
        intro = w.exit_introduction(Proposal("pa", "pb", True, True, 1.0, 1.0, 0.1, ("city",), ()), board, board.changes)
        self.assertIsNotNone(intro)
        self.assertEqual((intro.a_view["reason"], intro.b_view["reason"]),
                         ("You're near one another: Johannesburg and Pretoria.",
                          "You're near one another: Pretoria and Johannesburg."))

    def test_the_leak_report_checks_where_reasons_are_true_by_its_own_reading(self):
        """leaks.py reads the published list itself (A12): a "near one another" for cities too far apart, or a "both
        in" for two different cities, is a finding, even when the Warden's own reading is switched off."""
        from belong.leaks import leak_report

        def placed_in(pid, city):
            return listing(pid, "Looking for a roommate, moving in March.", [
                fld("first_name", pid.title()), fld("city", city), fld("country", "South Africa"),
                fld("seeking", "a roommate"), fld("offering", "a roommate")])

        def audit(b_city, a_reason):
            w, board = warden(), Marketboard()
            for l in (placed_in("pa", "Johannesburg"), placed_in("pb", b_city)):
                assert w.admit(person(l.person_id), l, board, history=True).accepted
            d = w.exit_introduction(Proposal("pa", "pb", True, True, 1.0, 1.0, 0.1, ("city",), ()), board, board.changes).to_dict()
            if a_reason:
                d["a_view"]["reason"] = a_reason
            with mock.patch.object(places, "_data", lambda: (_ for _ in ()).throw(AssertionError("read places.py"))):
                return [f["audit"] for f in leak_report(board, [d], [], [], [], set(), 20, 15)["findings"]]
        self.assertEqual(audit("Pretoria", None), [])  # the Warden's own "near one another", true
        self.assertEqual(audit("Cape Town", None), [])  # "You're in ...; they're in ..."
        self.assertEqual(audit("Cape Town", "You're near one another: Johannesburg and Cape Town."), ["A12"])
        self.assertEqual(audit("Cape Town", "You're both in Cape Town."), ["A12"])
        self.assertEqual(audit("Pretoria", "You're both in Pretoria."), ["A12"])  # near, but not one city

    def test_matching_never_reads_the_list(self):
        """The listings carry their centers; matching runs with the list's reader switched off."""
        far = "Up to 100 km"
        w, board = warden(), Marketboard()
        for l in (roommate("pa", "Johannesburg", "South Africa", far), roommate("pb", "Pretoria", "South Africa", far)):
            assert w.admit(person(l.person_id), l, board, history=True).accepted

        def no_reading():
            raise AssertionError("matching read the world city list")
        with mock.patch.object(places, "_data", no_reading), mock.patch.object(places, "resolve", no_reading):
            found = {frozenset((p.person_a, p.person_b)) for p in ai_matcher().match(board).proposals}
        self.assertEqual(found, {frozenset(("pa", "pb"))})


class AgentsSaveTheListsNames(unittest.TestCase):
    def test_canonical_place(self):
        self.assertEqual(canonical_place("lisboa", "pt"), ("Lisbon", "Portugal"))
        self.assertEqual(canonical_place("lisboa", None), ("lisboa", None))  # another name alone: kept, never a guess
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
        # Another name alone for one city: not ambiguous, so the country is filled in, the city read in it takes its
        # own name (places.sole_country), and which city it was read as is said. Nobody is asked which country.
        self.assertEqual((by["city"], by["country"]), ("Ho Chi Minh City", "Vietnam"))
        self.assertIn(agent_llm.PLACE_READ_AS.format(country="Vietnam", city="Ho Chi Minh City", typed="saigon"), notes)
        self.assertFalse(any("more than one" in n for n in notes), notes)
        args["fields"].append({"key": "country", "values": ["vietnam"], "visibility": "shown"})
        draft, problems, notes = agent_llm.build_draft(args, "Ana", "30-34")
        by = {f["key"]: f["value"] for f in draft["fields"]}
        self.assertEqual((by["city"], by["country"]), ("Ho Chi Minh City", "Vietnam"))
        self.assertTrue(any("Ho Chi Minh City, Vietnam" in n for n in notes), notes)
        args["fields"][-1] = {"key": "country", "values": ["Narnia"], "visibility": "shown"}
        draft, problems, notes = agent_llm.build_draft(args, "Ana", "30-34")
        by = {f["key"]: f["value"] for f in draft["fields"]}
        self.assertEqual((by["city"], by["country"]), ("saigon", "Narnia"))
        self.assertTrue(any("'Narnia' isn't a country" in n for n in notes), notes)


def chess(city, country_text=None, visibility="shown"):
    fields = [{"key": "city", "values": [city], "visibility": visibility},
              {"key": "seeking", "values": ["a chess partner"], "visibility": "shown"},
              {"key": "offering", "values": ["a chess partner"], "visibility": "shown"}]
    if country_text:
        fields.append({"key": "country", "values": [country_text], "visibility": "shown"})
    draft, problems, notes = agent_llm.build_draft({"intent_text": "Looking for a chess partner, weekday evenings.",
                                                    "kind": "other", "exactness": 0.6, "fields": fields}, "Ana", "30-34")
    return {f["key"]: f for f in draft["fields"]}, draft, notes


class AModelAgentsSaveNeverGuessesACountry(unittest.TestCase):
    def test_a_shared_city_name_gets_no_country_and_the_agent_is_asked(self):
        for city in ("Victoria", "Kingston", "Valencia"):
            by, _, notes = chess(city)
            self.assertEqual(by["city"]["value"], city)
            self.assertIn(by.get("country", {}).get("value"), (None, "", []), city)
            self.assertTrue(any(n.startswith(f"The world city list has more than one {city} (") for n in notes), notes)
        by, _, notes = chess("Victoria", "Canada")
        self.assertEqual((by["city"]["value"], by["country"]["value"]), ("Victoria", "Canada"))
        self.assertFalse(any("more than one" in n for n in notes), notes)

    def test_a_country_saved_as_the_city_stays_as_written(self):
        for text in ("India", "Jordan", "Mexico"):
            by, _, notes = chess(text)
            self.assertEqual(by["city"]["value"], text)
            self.assertIn(by.get("country", {}).get("value"), (None, "", []), text)
            self.assertFalse(any("Saved the place as" in n for n in notes), notes)

    def test_a_country_filled_in_is_always_said(self):
        by, draft, notes = chess("Graz")
        self.assertEqual(by["country"]["value"], "Austria")
        self.assertIn("Saved the country as Austria, from the city Graz. If they're in a Graz in another country, "
                      "ask them and save that country.", notes)
        self.assertTrue(draft.get(agent.FROM_CITY))
        by, draft, notes = chess("Graz", "Austria")  # given by the agent: nothing filled in, nothing said
        self.assertFalse(any(n.startswith("Saved the country as") for n in notes), notes)
        self.assertFalse(draft.get(agent.FROM_CITY))

    def test_hiding_the_city_hides_the_country_it_filled_in(self):
        _, draft, _ = chess("Graz")
        self.assertEqual({f["key"]: f["visibility"] for f in draft["fields"]}["country"], "shown")
        # The rule itself, then through the phone's editor.
        hidden = {**draft, "fields": [{**f, "visibility": HIDDEN} if f["key"] == "city" else dict(f)
                                      for f in draft["fields"]]}
        self.assertTrue(agent.country_follows_city(hidden))
        self.assertEqual({f["key"]: f["visibility"] for f in hidden["fields"]}["country"], HIDDEN)
        chose = {**draft, "fields": [{**f, "visibility": HIDDEN} if f["key"] == "city" else dict(f)
                                     for f in draft["fields"]]}
        self.assertFalse(agent.country_follows_city(chose, {"city": HIDDEN, "country": "shown"}))  # their own choice
        from belong.demo import DemoSession
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", born(31), "woman")
        s.agent_message("A", "Looking for a chess partner, weekday evenings.")
        mine = s.slots["A"].listing()
        mine.draft = copy.deepcopy(draft)  # as a model agent's save left it
        s.set_visibility("A", mine.id, {"city": HIDDEN})
        self.assertEqual({f["key"]: f["visibility"] for f in mine.draft["fields"]}["country"], HIDDEN)
        s.set_visibility("A", mine.id, {"city": "shown"})
        self.assertEqual({f["key"]: f["visibility"] for f in mine.draft["fields"]}["country"], "shown")
        s.set_visibility("A", mine.id, {"country": "shown"})  # chosen themselves: it no longer follows
        s.set_visibility("A", mine.id, {"city": HIDDEN})
        self.assertEqual({f["key"]: f["visibility"] for f in mine.draft["fields"]}["country"], "shown")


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
