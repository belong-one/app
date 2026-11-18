"""What a new draft keeps from the one it replaces (agent.carry_over, agent_llm.build_draft; SPEC §3, TRUST.md #34):
a built-in that sits within another (schema.WITHIN: a neighborhood in its city, a city in its country) never outlives a
change of the one it sits within, an outer one never stays with a new inner one the world list places elsewhere, and an
agent that lists a detail with no value removes it on purpose, unlike leaving it out, with the person's own shown or
hidden choice kept. Every place here is outside the reported case and the demo's stories."""
from __future__ import annotations

import unittest

from belong import agent
from belong.agent_llm import build_draft
from belong.schema import HIDDEN, SHOWN, WITHIN
from tests.mcp_helpers import Client, field, listing_args, new_session

PHRASES = [("seeking", ["a chess partner"], SHOWN), ("offering", ["a chess partner"], SHOWN)]


def save(fields, current=None):
    args = {"kind": "other", "intent_text": "Looking for someone to play chess with.", "exactness": 0.6,
            "fields": [{"key": k, "values": v, "visibility": vis} for k, v, vis in list(fields) + PHRASES],
            "details": [], "suggestions": [], "separate_listing": False, "about_me": [], "singles_out": False}
    draft, problems, _ = build_draft(args, "Noor", "30-34", current=current)
    assert not problems, problems
    return draft


def values(draft) -> dict:
    return {f["key"]: f["value"] for f in draft["fields"] if f.get("value") not in (None, "", [])}


def kept(draft, choices=None) -> dict:
    return {**draft, "choices": choices or {}}


class WithinAnother(unittest.TestCase):
    def setUp(self):
        self.first = kept(save([("city", ["Ghent"], SHOWN), ("country", ["Belgium"], SHOWN),
                                ("neighborhood", ["Patershol"], HIDDEN), ("travel", ["Up to 30 km"], SHOWN)]))

    def test_a_new_city_leaves_the_old_neighborhood_behind(self):
        got = values(save([("city", ["Bruges"], SHOWN)], self.first))
        self.assertEqual(got["city"], "Brugge")  # as the world list writes it
        self.assertEqual(got["country"], "Belgium")  # the same country: it stays
        self.assertNotIn("neighborhood", got)
        self.assertEqual(got["travel"], "Up to 30 km")  # what isn't about where they are carries as before

    def test_the_same_city_written_another_way_keeps_it(self):
        got = values(save([("city", ["ghent"], SHOWN)], self.first))
        self.assertEqual(got["neighborhood"], "Patershol")

    def test_a_new_country_leaves_the_city_and_with_it_the_neighborhood(self):
        got = values(save([("country", ["Chile"], SHOWN)], self.first))
        self.assertEqual(got["country"], "Chile")
        self.assertNotIn("city", got)
        self.assertNotIn("neighborhood", got)

    def test_the_same_country_written_another_way_keeps_the_city_and_neighborhood(self):
        for again in ("België", "Belgique", "Kingdom of Belgium"):  # names the list doesn't know, or names in a longer one
            got = values(save([("country", [again], SHOWN)], self.first))
            self.assertEqual((got.get("city"), got.get("neighborhood")), ("Gent", "Patershol"), again)
        got = values(save([("country", ["Republic of Chile"], SHOWN)], self.first))  # read as another country
        self.assertNotIn("city", got)
        self.assertNotIn("neighborhood", got)

    def test_a_city_of_another_country_doesnt_keep_the_old_country(self):
        got = values(save([("city", ["Rotterdam"], SHOWN)], self.first))
        self.assertEqual((got["city"], got["country"]), ("Rotterdam", "The Netherlands"))
        self.assertNotIn("neighborhood", got)

    def test_a_city_the_list_cant_place_keeps_the_country_but_not_the_neighborhood(self):
        got = values(save([("city", ["Vrolikdorp"], SHOWN)], self.first))
        self.assertEqual(got["country"], "Belgium")
        self.assertNotIn("neighborhood", got)

    def test_leaving_the_place_out_keeps_all_of_it(self):
        got = values(save([], self.first))
        self.assertEqual((got["city"], got["country"], got["neighborhood"]), ("Gent", "Belgium", "Patershol"))

    def test_the_rule_reads_any_inner_and_outer_pair_not_place_names(self):
        old = {"fields": [{"key": "city", "value": "Aaa"}, {"key": "neighborhood", "value": "Bbb"},
                          {"key": "country", "value": "Ccc"}]}
        new = {"fields": [{"key": "city", "value": "Ddd"}]}
        facts = {"city": "Aaa", "neighborhood": "Bbb", "country": "Ccc"}
        self.assertEqual(agent.outside_its_place(new, old, facts), {"neighborhood"})
        new = {"fields": [{"key": "country", "value": "Eee"}]}
        self.assertEqual(agent.outside_its_place(new, old, facts), {"city", "neighborhood"})
        self.assertEqual(agent.outside_its_place({"fields": []}, old, facts), set())
        for inner, outer in WITHIN.items():  # every pair in the rule, by its own keys
            self.assertNotEqual(inner, outer)


class ClearedOnPurpose(unittest.TestCase):
    def test_no_value_removes_a_detail_and_leaving_it_out_keeps_it(self):
        first = kept(save([("city", ["Ghent"], SHOWN), ("pay", ["40 euros an hour"], SHOWN)]))
        self.assertEqual(values(save([], first))["pay"], "40 euros an hour")
        cleared = save([("pay", [], SHOWN)], first)
        self.assertNotIn("pay", values(cleared))
        self.assertEqual(cleared[agent.CLEARED], ["pay"])
        self.assertNotIn("pay", values(save([("pay", ["  "], SHOWN)], first)))  # blank is no value

    def test_clearing_keeps_the_persons_choice_of_hidden(self):
        first = kept(save([("city", ["Ghent"], SHOWN), ("neighborhood", ["Patershol"], SHOWN)]),
                     {"neighborhood": HIDDEN})
        cleared = kept(save([("neighborhood", [], SHOWN)], first), {"neighborhood": HIDDEN})
        self.assertNotIn("neighborhood", values(cleared))
        again = save([("neighborhood", ["Prinsenhof"], SHOWN)], cleared)
        row = next(f for f in again["fields"] if f["key"] == "neighborhood")
        self.assertEqual((row["value"], row["visibility"]), ("Prinsenhof", SHOWN))  # the agent chose shown itself
        again = save([("city", ["Ghent"], SHOWN)], kept(again, {"neighborhood": HIDDEN}))
        row = next(f for f in again["fields"] if f["key"] == "neighborhood")
        self.assertEqual(row["visibility"], HIDDEN)  # left alone, the person's own hidden stands

    def test_a_cleared_country_isnt_filled_from_the_city_nor_said_to_be(self):
        first = kept(save([("city", ["Tartu"], SHOWN), ("country", ["Estonia"], SHOWN)]))
        args = {"kind": "other", "intent_text": "Looking for someone to play chess with.", "exactness": 0.6,
                "fields": [{"key": k, "values": v, "visibility": SHOWN}
                           for k, v in (("city", ["Tartu"]), ("country", []), ("seeking", ["a chess partner"]),
                                        ("offering", ["a chess partner"]))],
                "details": [], "suggestions": [], "separate_listing": False, "about_me": [], "singles_out": False}
        draft, problems, notes = build_draft(args, "Noor", "30-34", current=first)
        self.assertFalse(problems)
        self.assertNotIn("country", values(draft))
        self.assertFalse(draft.get(agent.FROM_CITY))
        self.assertFalse(any("Saved the country" in n for n in notes), notes)  # the agent is told nothing untrue

    def test_a_cleared_detail_is_never_filled_in(self):
        draft = {"kind": "other", "fields": [], agent.CLEARED: ["travel"]}
        self.assertEqual(agent.fill_gaps(draft, {"travel": "Same city", "city": "Ghent"}), ["city"])


class ThroughThePersonsOwnAI(unittest.TestCase):
    def test_an_ai_moving_a_listing_to_another_city_leaves_the_hidden_neighborhood_behind(self):
        s = new_session(people=30)
        a = Client(s, "Noor", known=True)
        fields = [field("city", "Ghent"), field("country", "Belgium"), field("seeking", "a chess partner"),
                  field("offering", "a chess partner"), field("neighborhood", "Patershol", visibility="hidden")]
        args = {"person_message": "I'd like a chess partner.", "listing": listing_args("Chess, weekly.", fields=fields)}
        lid = a.data("save_listing", args)["listing"]["listing_id"]
        moved = [field("city", "Antwerp"), field("seeking", "a chess partner"), field("offering", "a chess partner")]
        out = a.data("save_listing", {"listing_id": lid, "person_message": "I've moved to Antwerp.",
                                      "listing": listing_args("Chess, weekly.", fields=moved)})["listing"]
        got = {f["key"]: f["values"] for f in out["fields"]}
        self.assertEqual(got["city"], "Antwerp")
        self.assertNotIn("neighborhood", got)


if __name__ == "__main__":
    unittest.main()
