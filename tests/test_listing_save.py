"""What a model agent's save tells it about the listing it just wrote (agent_llm.build_draft and _summary, SPEC §4):
where the person is as the world city list reads it, the two roles in plain sentences, the description's wishes beside
the details, and a reply that speaks from the last save. Stub models only: no network. The places, activities and
roles here are none of the demo's and none of a reported case."""
from __future__ import annotations

import unittest

from belong import agent, agent_llm, places
from belong.agent_llm import ClaudeAgent, _summary, build_draft
from belong.agent_openai import OpenAIAgent
from belong.schema import SHOWN
from tests.test_agent_llm import ScriptedClient, ScriptedPost, det, oa_text, oa_tool, reply, text, tool


def save(city=None, country=None, seeking="a pottery teacher", offering="a pottery student", fmt=None,
         intent="Looking for someone to teach me pottery.", details=()):
    fields = [{"key": "seeking", "values": [seeking], "visibility": SHOWN},
              {"key": "offering", "values": [offering], "visibility": SHOWN},
              {"key": "headline", "values": ["Learning to throw pots"], "visibility": SHOWN}]
    if city:
        fields.append({"key": "city", "values": [city], "visibility": SHOWN})
    if country:
        fields.append({"key": "country", "values": [country], "visibility": SHOWN})
    if fmt:
        fields.append({"key": "format", "values": [fmt], "visibility": SHOWN})
    return {"kind": "other", "exactness": 0.6, "intent_text": intent, "fields": fields, "details": list(details)}


def build(args, current=None, said=("I'd like to learn pottery",)):
    draft, problems, notes = build_draft(args, "Ines", "30-34", current, said=list(said))
    assert not problems, problems
    return draft, notes


def where(draft):
    by = {f["key"]: f["value"] for f in draft["fields"]}
    return by.get("city"), by.get("country")


class ANameInOneCountry(unittest.TestCase):
    def test_another_name_of_one_city_fills_it_in_and_says_which_city_it_was_read_as(self):
        """Another name the list carries for one city is not ambiguous: the country is filled in, the city takes its
        own name, so the listing is placed, and which city it was read as is said so the agent can check."""
        for typed in ("Muenchen", "Lisboa", "Praha"):
            draft, notes = build(save(typed))
            city, country = where(draft)
            self.assertEqual(places.sole_country(typed), country, typed)
            self.assertEqual(city, places.canonical_place(typed, country)[0], typed)
            self.assertIn(agent_llm.PLACE_READ_AS.format(country=country, city=city, typed=typed), notes)
            self.assertFalse(any("more than one" in n for n in notes), notes)
            self.assertIsNotNone(places.center(city, country), typed)

    def test_another_name_several_cities_carry_is_kept_as_written(self):
        """A name the list carries for several cities only as another name (a district's name in more than one city,
        say) fills in no country, and the city stays as written, so the agent is told it can't place it."""
        typed = next(t for t in ("New Town", "Old Town") if places.candidates(t)
                     and not places.candidates(t, None, own_name=True))
        draft, notes = build(save(typed))
        self.assertEqual(where(draft), (typed, None))
        self.assertFalse(any(n.startswith("Saved the country") or n.startswith("Saved the city as") for n in notes))
        self.assertFalse(any("more than one" in n for n in notes), notes)  # no "which country?": it isn't a city
        self.assertTrue(any(n.startswith(f"'{typed}' isn't a city or town") for n in notes), notes)
        # Written before a city of the country saved, it is a smaller place in that city.
        draft, notes = build(save(f"{typed}, Porto", "Portugal"), said=("I live in Portugal",))
        self.assertEqual(where(draft), ("Porto", "Portugal"))

    def test_a_citys_own_name_in_one_country_still_says_the_filled_country(self):
        draft, notes = build(save("Porto"))
        self.assertEqual(where(draft), ("Porto", "Portugal"))
        self.assertIn(agent_llm.PLACE_COUNTRY_FILLED.format(country="Portugal", city="Porto"), notes)

    def test_more_than_one_is_said_only_of_a_name_in_several_countries(self):
        for typed in ("Kingston", "Valencia", "Córdoba"):
            draft, notes = build(save(typed))
            self.assertIsNone(where(draft)[1], typed)
            said = [n for n in notes if n.startswith("The world city list has more than one")]
            self.assertTrue(said, notes)
            self.assertGreater(len(places.shared_by(typed)), 1)

    def test_without_the_rule_it_would_not_be_placed(self):
        from unittest import mock
        with mock.patch.object(places, "sole_country", return_value=None):
            draft, notes = build(save("Muenchen"))
        self.assertEqual(where(draft), ("Muenchen", None))
        self.assertTrue(any(n.startswith("'Muenchen' isn't a city or town") for n in notes), notes)  # unplaced

    def test_the_agent_is_told_to_write_the_citys_full_name(self):
        self.assertIn("written in full as the world city list would write it", agent_llm.SYSTEM_PROMPT)


class APlaceThatIsNoCity(unittest.TestCase):
    def test_a_smaller_place_before_a_city_of_the_saved_country_leaves_the_city_as_the_city(self):
        draft, notes = build(save("Harbour Steps, Praha", "Czechia"), said=("I'm in Czechia, learning pottery",))
        self.assertEqual(where(draft), ("Prague", "Czechia"))
        self.assertIn(agent_llm.PLACE_SMALLER.format(city="Prague", smaller="Harbour Steps"), notes)

    def test_without_a_country_the_part_after_is_said_never_taken(self):
        """With no country, the part after a smaller place may be a region that shares a city's name elsewhere: it is
        never made the city (nor its country filled in); the agent is told the list knows a city of that name."""
        for typed, part in (("Harbour Steps, Praha", "Praha"), ("Cobble Row, Tuscany", "Tuscany")):
            draft, notes = build(save(typed))
            self.assertEqual(where(draft), (typed, None), typed)
            said = [n for n in notes if n.startswith(f"'{typed}' isn't a city or town")]
            self.assertTrue(said and f"does have a city called '{part}'" in said[0], notes)

    def test_a_region_that_is_no_city_of_the_saved_country_is_not_the_city(self):
        draft, notes = build(save("Cobble Row, Tuscany", "Italy"), said=("I'm in Italy, learning pottery",))
        self.assertEqual(where(draft), ("Cobble Row, Tuscany", "Italy"))
        self.assertFalse(any("smaller place in" in n for n in notes), notes)

    def test_a_city_before_a_region_is_kept_as_before(self):
        draft, notes = build(save("Hamilton, Ontario"))
        self.assertEqual(where(draft)[0], "Hamilton")
        self.assertFalse(any("smaller place" in n for n in notes), notes)

    def test_a_city_the_list_cant_place_is_said_with_a_question_and_readiness_is_unchanged(self):
        draft, notes = build(save("Lantern Quay", "Portugal"))
        self.assertEqual(where(draft), ("Lantern Quay", "Portugal"))
        self.assertIn(agent_llm.PLACE_NOT_A_CITY.format(city="Lantern Quay", where=" in Portugal"), notes)
        self.assertTrue(agent.ready(draft))  # what a listing needs to go live is unchanged
        summary = _summary(draft)
        self.assertIn("Their city, Lantern Quay, Portugal, can't be placed on the world city list, so no distance to "
                      "anyone can be worked out: in person, only someone showing that very same city can be found",
                      summary)
        self.assertIn("Ask them which city or town they're in", summary)

    def test_a_placed_city_or_an_online_listing_says_nothing_of_it(self):
        for args in (save("Porto", "Portugal"), save("Lantern Quay", "Portugal", fmt="Online")):
            draft, notes = build(args)
            self.assertNotIn("can't be placed", _summary(draft))
        draft, _ = build(save("Lantern Quay", "Portugal", fmt="In person or online"))
        self.assertIn("(online matches still can be)", _summary(draft))

    def test_the_agent_is_told_a_smaller_place_is_never_the_city(self):
        self.assertIn("is never the city: save the city or town it's in", agent_llm.SYSTEM_PROMPT)
        self.assertIn("hidden neighborhood detail", agent_llm.SYSTEM_PROMPT)


class TheRoles(unittest.TestCase):
    def test_the_summary_restates_both_roles_in_plain_sentences(self):
        draft, _ = build(save("Porto", "Portugal"))
        self.assertIn("Roles: matching will look for a pottery teacher, and will tell each one it finds that the "
                      "person posting this is a pottery student.", _summary(draft))

    def test_the_roles_come_first_beside_the_headline(self):
        """The roles are the first thing a save says, next to the headline in the agent's own plain words, so a pair
        written the wrong way round stands beside the words it contradicts."""
        draft, _ = build(save("Porto", "Portugal", seeking="a bonsai pruning client",
                              offering="a bonsai pruning gardener"))
        summary = _summary(draft)
        self.assertTrue(summary.startswith('Draft saved. The headline says "Learning to throw pots". Roles: matching '
                                           'will look for a bonsai pruning client'), summary)
        self.assertLess(summary.index("Roles:"), summary.index("A match will see only"))
        self.assertIn('"Offering" is the person themselves', summary)

    def test_offering_is_defined_as_the_person_themselves(self):
        prompt = " ".join(agent_llm.SYSTEM_PROMPT.split())
        self.assertIn('"offering" = the person themselves, the role they will be to whoever they meet', prompt)
        # The equals example comes after the rule that a giver and a receiver differ, never before it as the default.
        self.assertLess(prompt.index('"offering" = the person themselves'), prompt.index("seeking and offering \"a squash partner\""))
        self.assertIn("then set same_role true", prompt)

    def test_the_same_phrase_on_both_sides_is_said_on_every_save_and_never_refused(self):
        args = save("Porto", "Portugal", seeking="a beekeeping mentor", offering="a beekeeping mentor")
        draft, notes = build(args)
        self.assertIn(agent_llm.ROLES_SAME.format(phrase="a beekeeping mentor"), notes)
        again, notes = build(args, current=draft)  # kept as it was: said again, still saved
        self.assertIn(agent_llm.ROLES_SAME.format(phrase="a beekeeping mentor"), notes)
        _, notes = build(save("Porto", "Portugal", seeking="a beekeeping mentor", offering="a beekeeping apprentice"))
        self.assertFalse(any(n.startswith("seeking and offering are both") for n in notes), notes)

    def test_equals_stated_with_same_role_save_quietly_every_time(self):
        """Two equals wanting the same thing: the agent states it with same_role and is never told again, on the first
        save or any later one, so a mutual request has no loop."""
        args = {**save("Porto", "Portugal", seeking="a tandem cycling partner", offering="a tandem cycling partner"),
                "same_role": True}
        draft, notes = build(args)
        self.assertFalse(any(n.startswith("seeking and offering are both") for n in notes), notes)
        _, notes = build(args, current=draft)
        self.assertFalse(any(n.startswith("seeking and offering are both") for n in notes), notes)
        self.assertIn("same_role", agent_llm.UPDATE_LISTING_TOOL["input_schema"]["required"])
        self.assertIn("same_role true", agent_llm.ROLES_SAME)

    def test_the_note_reaches_a_model_on_every_save_until_it_states_equals(self):
        """Through a stub OpenAI agent: a mirrored pair gets the note in each save's result; the same save with
        same_role doesn't."""
        mirrored = save("Porto", "Portugal", seeking="a sourdough baking tutor", offering="a sourdough baking tutor")
        post = ScriptedPost(oa_tool(mirrored), oa_text("Saved."), oa_tool({**mirrored, "same_role": True}),
                            oa_text("Saved."))
        bot, history = OpenAIAgent(api_key="test", post=post), []
        bot.respond(history, "I'd like to bake sourdough", "Ines", "30-34")
        results = [m["content"] for m in history if m.get("role") == "tool"]
        self.assertIn("seeking and offering are both", results[-1])
        bot.respond(history, "we'd bake together as equals", "Ines", "30-34")
        results = [m["content"] for m in history if m.get("role") == "tool"]
        self.assertNotIn("seeking and offering are both", results[-1])

    def test_options_joined_by_or_stay_on_one_side(self):
        self.assertIn('Options joined by "or" are all for that one side', agent_llm.SYSTEM_PROMPT)


class TheDescriptionsWishes(unittest.TestCase):
    def test_the_summary_sets_the_description_beside_the_wishes_saved_as_details(self):
        args = save("Porto", "Portugal", intent="Looking for a pottery teacher who works in stoneware.",
                    details=[det("clay body", "stoneware", about="them", required=False)])
        draft, _ = build(args)
        summary = _summary(draft)
        self.assertIn('Their description says: "Looking for a pottery teacher who works in stoneware."',
                      summary)
        self.assertIn("Wishes saved as details: clay body (about them).", summary)
        draft, _ = build(save("Porto", "Portugal"))
        self.assertIn("Wishes saved as details: none.", _summary(draft))


class TheFormat(unittest.TestCase):
    """Format is a hard bound on who can be found: saved only from what the person said or what the request plainly
    needs, and each save says what the chosen one shuts out. Notes only: what a listing needs to go live is unchanged."""

    def test_the_agent_is_told_format_is_a_hard_bound_saved_only_when_said(self):
        prompt = " ".join(agent_llm.SYSTEM_PROMPT.split())
        self.assertIn("Format is a hard bound on who can be found", prompt)
        self.assertIn("set it only from what they said about how they'd meet the person they're looking for", prompt)
        self.assertIn('Otherwise leave "format" out, save the rest, and ask how they\'d like to meet.', prompt)

    def test_each_format_says_what_it_shuts_out(self):
        for fmt, said in (("In person", "anyone who meets only online is left out"),
                          ("Online", "anyone who meets only in person is left out, wherever they are"),
                          ("In person or online", "in person only near the place they show")):
            draft, _ = build(save("Porto", "Portugal", fmt=fmt))
            summary = _summary(draft)
            self.assertIn(f"Format {fmt}: ", summary)
            self.assertIn(said, summary, fmt)
            self.assertIn("keep it only if they said how they'd meet", summary)
        draft, _ = build(save("Porto", "Portugal"))
        self.assertNotIn("Format ", _summary(draft))  # no format saved, nothing said

    def test_either_way_with_no_place_says_only_online_can_be_found_and_readiness_is_unchanged(self):
        draft, _ = build(save(fmt="In person or online", seeking="a harmonica teacher", offering="a harmonica student"))
        summary = _summary(draft)
        self.assertIn("No place is saved, so it can go live, but only people online can be found: in person nobody "
                      "can be until they say where they are.", summary)
        self.assertTrue(agent.ready(draft))  # a note: nothing new is needed to go live
        self.assertNotIn("No place is saved", _summary(build(save("Porto", "Portugal", fmt="In person or online"))[0]))
        self.assertNotIn("No place is saved", _summary(build(save(fmt="Online"))[0]))

    def test_an_unsaid_format_saves_without_one_and_the_rest_still_saves(self):
        """A stub model that leaves format out (as told when the person never said how they'd meet): the save goes
        through, and nothing in the summary claims a format."""
        args = save("Porto", "Portugal", seeking="a calligraphy teacher", offering="a calligraphy student")
        post = ScriptedPost(oa_tool(args), oa_text("How would you like to meet: in person, online or either?"))
        reply_, draft = OpenAIAgent(api_key="test", post=post).respond([], "I'd like to learn calligraphy", "Ines",
                                                                       "30-34")
        self.assertIsNotNone(draft)
        self.assertNotIn("format", {f["key"] for f in draft["fields"] if f.get("value")})
        self.assertIn("How would you like to meet", reply_)


GOOD = save("Porto", "Portugal")
BAD = {**GOOD, "kind": "nonsense"}  # refused: kind must be one of its fixed choices


class TheReplySpeaksFromTheLastSave(unittest.TestCase):
    def test_words_from_before_a_save_that_worked_after_a_refused_one_are_left_out(self):
        client = ScriptedClient(reply(text("Sorry, I couldn't save that."), tool(BAD, "t1")),
                                reply(tool(GOOD, "t2")), reply(text("Your listing is saved.")))
        message, draft = ClaudeAgent(client=client).respond([], "pottery lessons in Porto", "Ines", "30-34")
        self.assertIsNotNone(draft)
        self.assertNotIn("couldn't save", message)
        self.assertIn("Your listing is saved.", message)
        post = ScriptedPost(oa_tool(BAD, "c1", t="Sorry, I couldn't save that."), oa_tool(GOOD, "c2"),
                            oa_text("Your listing is saved."))
        message, draft = OpenAIAgent(api_key="test", post=post).respond([], "pottery lessons", "Ines", "30-34")
        self.assertIsNotNone(draft)
        self.assertNotIn("couldn't save", message)
        self.assertIn("Your listing is saved.", message)

    def test_nothing_written_after_it_gives_the_reply_true_to_what_was_saved(self):
        post = ScriptedPost(oa_tool(BAD, "c1", t="That didn't save."), oa_tool(GOOD, "c2"), oa_text(""))
        message, draft = OpenAIAgent(api_key="test", post=post).respond([], "pottery lessons", "Ines", "30-34")
        self.assertEqual(message, agent_llm.quiet_reply(draft))

    def test_without_a_refusal_words_beside_the_save_still_count(self):
        post = ScriptedPost(oa_tool(GOOD, "c1", t="Which mornings suit you?"), oa_text(""))
        message, _ = OpenAIAgent(api_key="test", post=post).respond([], "pottery lessons", "Ines", "30-34")
        self.assertIn("Which mornings suit you?", message)

    def test_the_agent_is_told_to_speak_from_the_last_result(self):
        self.assertIn("Your reply speaks from the last save's result", agent_llm.SYSTEM_PROMPT)
        self.assertIn("Never ask again what they've already answered", agent_llm.SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
