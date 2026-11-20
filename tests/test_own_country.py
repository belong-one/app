"""The app's own agent never picks a country for a city name the world city list has in more than one country
(agent_llm.own_country, SPEC §4, TRUST.md #57). The Belong standard checks the data it gets; in this app the agent is
ours, so a country it saves for such a city must be one the person gave: named in their own words for the listing, set
on their profile themselves, or answered after their agent asked. Stub models only: no network. The cities here are
none of the demo's and not the one in the report."""
from __future__ import annotations

import unittest
from unittest import mock

from belong import agent, agent_llm, places
from belong.agent_llm import ClaudeAgent, build_draft
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoSession
from tests.test_agent_llm import ScriptedClient, ScriptedPost, oa_text, oa_tool, reply, text, tool
from tests.helpers import born

SHARED = ("Kingston", "Richmond", "Valencia", "Córdoba", "San Jose")


def save(city, country_text=None):
    """An update_listing call as a model writes it, for a chess partner in `city`, with the country it chose."""
    fields = [{"key": "city", "values": [city], "visibility": "shown"},
              {"key": "seeking", "values": ["a chess partner"], "visibility": "shown"},
              {"key": "offering", "values": ["a chess partner"], "visibility": "shown"},
              {"key": "headline", "values": ["Looking for a chess partner"], "visibility": "shown"}]
    if country_text:
        fields.append({"key": "country", "values": [country_text], "visibility": "shown"})
    return {"intent_text": f"Looking for a chess partner in {city}.", "kind": "other", "exactness": 0.6,
            "fields": fields}


def place(draft):
    by = {f["key"]: f.get("value") for f in draft["fields"]}
    return by.get("city"), by.get("country") or None


def build(city, country_text, said, current=None):
    draft, problems, notes = build_draft(save(city, country_text), "Ana", "30-34", current, said=said)
    assert not problems, problems
    return draft, notes


def other_country(city):
    """A country the world city list has a city of this name in (what a model might pick)."""
    return places.shared_by(city)[1]


class TheModelsCountryForASharedName(unittest.TestCase):
    def test_not_said_it_is_left_out_and_the_agent_asks(self):
        for city in SHARED:
            picked = other_country(city)
            draft, notes = build(city, picked, [f"Someone to play chess with on weekends in {city}"])
            # Named as the list names the city alone: the country it left out never renames the city either.
            self.assertEqual(place(draft), (places.canonical_place(city, None)[0], None), city)
            self.assertIn(agent_llm.PLACE_COUNTRY_UNSAID.format(country=picked, city=place(draft)[0]), notes)
            self.assertTrue(any(n.startswith(f"The world city list has more than one {place(draft)[0]} (")
                                for n in notes), notes)
            self.assertEqual(draft[agent.COUNTRY_ASKED], {"city": places.key(place(draft)[0]), "typed": 1})
            self.assertNotIn(agent.COUNTRY_THEIRS, draft)

    def test_without_the_rule_the_models_country_would_stand(self):
        # Remove the rule: the model's own pick is taken as the person's, which the test above refuses.
        with mock.patch.object(agent_llm, "own_country", return_value=(True, "")):
            draft, _ = build("Kingston", "Canada", ["Someone to play chess with in Kingston"])
        self.assertEqual(place(draft), ("Kingston", "Canada"))
        draft, _ = build("Kingston", "Canada", ["Someone to play chess with in Kingston"])
        self.assertEqual(place(draft), ("Kingston", None))

    def test_named_by_the_person_it_is_kept(self):
        # By its English name (any case) or its ISO code, typed as a code.
        for typed, city, country_text in (("Chess in Richmond, South Africa please", "Richmond", "South Africa"),
                                          ("chess in richmond, new zealand", "Richmond", "New Zealand"),
                                          ("Chess in Richmond, in the US", "Richmond", "United States"),
                                          ("chess partner, Valencia (ESP)", "Valencia", "Spain")):
            draft, notes = build(city, country_text, [typed])
            self.assertEqual(place(draft), (city, country_text), typed)
            self.assertEqual(draft[agent.COUNTRY_THEIRS], country_text)
            self.assertFalse(any("more than one" in n for n in notes), notes)
        # In an earlier message for this listing too.
        draft, _ = build("Córdoba", "Argentina", ["I live in Argentina", "chess partner in Córdoba"])
        self.assertEqual(place(draft), ("Córdoba", "Argentina"))

    def test_a_local_name_the_list_doesnt_have_is_asked_once(self):
        # The list has countries' English names and codes only: a name in another language is asked about once, and
        # their answer is trusted.
        first, notes = build("Hamilton", "New Zealand", ["chess in Hamilton, Aotearoa"])
        self.assertEqual(place(first), ("Hamilton", None))
        answered, _ = build("Hamilton", "New Zealand", ["chess in Hamilton, Aotearoa", "Aotearoa, like I said"],
                            current=first)
        self.assertEqual(place(answered), ("Hamilton", "New Zealand"))

    def test_a_lowercase_word_that_is_also_a_code_names_nothing(self):
        # "us", "can": words, not codes, unless typed as codes.
        for typed in ("can someone play chess with us in Kingston", "CHESS IN KINGSTON US"):
            draft, _ = build("Kingston", "United States", [typed])
            self.assertEqual(place(draft), ("Kingston", None), typed)
        draft, _ = build("Kingston", "United States", ["chess with us in Kingston, US"])
        self.assertEqual(place(draft), ("Kingston", "United States"))

    def test_after_the_agent_asked_their_reply_is_trusted_whatever_it_says(self):
        first, _ = build("San Jose", "Costa Rica", ["Chess on weekends in San Jose"])
        self.assertEqual(place(first)[1], None)
        # In the same turn, before they've typed anything more: still left out (never a loop around the question).
        again, notes = build("San Jose", "Costa Rica", ["Chess on weekends in San Jose"], current=first)
        self.assertEqual(place(again)[1], None)
        self.assertEqual(again[agent.COUNTRY_ASKED]["typed"], 1)  # asked as of the first time
        # Their answer names no country the list knows: the agent read it, and its save stands.
        answered, notes = build("San Jose", "Costa Rica", ["Chess on weekends in San Jose", "the tico one, yes"],
                                current=again)
        self.assertEqual(place(answered), ("San José", "Costa Rica"))  # the list's own name
        self.assertEqual(answered[agent.COUNTRY_ANSWERED], {"city": places.key("San José"), "country": "Costa Rica"})
        self.assertNotIn(agent.COUNTRY_THEIRS, answered)  # theirs for this city, not whatever the city
        # From then on it is theirs for this city, carried on every save.
        later, _ = build("San Jose", None, ["Chess on weekends in San Jose", "the tico one, yes", "evenings too"],
                         current=answered)
        self.assertEqual(place(later), ("San José", "Costa Rica"))
        self.assertEqual(later[agent.COUNTRY_ANSWERED]["country"], "Costa Rica")

    def test_an_answer_about_another_city_is_not_an_answer_about_this_one(self):
        first, _ = build("Kingston", "Jamaica", ["Chess in Kingston"])
        moved, _ = build("Richmond", "Canada", ["Chess in Kingston", "actually Richmond now"], current=first)
        self.assertEqual(place(moved), ("Richmond", None))

    def test_a_country_kept_for_one_city_is_asked_again_for_another_shared_one(self):
        first, _ = build("Kingston", "Jamaica", ["Chess in Kingston, Jamaica"])
        self.assertEqual(place(first), ("Kingston", "Jamaica"))
        moved, notes = build("Richmond", None, ["Chess in Kingston, Jamaica", "I've moved to Richmond"], current=first)
        self.assertEqual(place(moved)[1], "Jamaica")  # still named in their words: theirs
        unnamed, _ = build("Kingston", None, ["Chess in Kingston"])
        unnamed = {**unnamed, "fields": [f if f["key"] != "country" else {**f, "value": "Jamaica"}
                                         for f in unnamed["fields"]]}
        unnamed.pop(agent.COUNTRY_ASKED)
        moved, _ = build("Richmond", None, ["Chess in Kingston", "I've moved to Richmond"], current=unnamed)
        self.assertEqual(place(moved), ("Richmond", None))  # carried over to a new city nobody placed: asked

    def test_the_same_city_and_country_as_before_stay(self):
        first, _ = build("Valencia", "Venezuela", ["Chess in Valencia, Venezuela"])
        again, notes = build("Valencia", None, ["Chess in Valencia, Venezuela", "weekends"], current=first)
        self.assertEqual(place(again), ("Valencia", "Venezuela"))
        self.assertFalse(any("wasn't saved" in n for n in notes), notes)


def with_country(draft, country_text, theirs=False):
    """The draft with this country on it (as the person's own, COUNTRY_THEIRS, when theirs), nothing asked."""
    out = {**draft, "fields": [f if f["key"] != "country" else {**f, "value": country_text} for f in draft["fields"]]}
    for k in (agent.COUNTRY_ASKED, agent.COUNTRY_THEIRS, agent.COUNTRY_ANSWERED):
        out.pop(k, None)
    if theirs:
        out[agent.COUNTRY_THEIRS] = country_text
    return out


class WhatThePersonGaveStays(unittest.TestCase):
    def test_a_model_switching_a_country_set_on_the_profile_puts_theirs_back(self):
        first, _ = build("Hamilton", None, ["Chess on Sundays in Hamilton"])
        mine = with_country(first, "New Zealand", theirs=True)  # they set it on their profile themselves
        draft, notes = build("Hamilton", "Canada", ["Chess on Sundays in Hamilton", "mornings suit me"], current=mine)
        self.assertEqual(place(draft), ("Hamilton", "New Zealand"))
        self.assertEqual(draft[agent.COUNTRY_THEIRS], "New Zealand")
        self.assertNotIn(agent.COUNTRY_ASKED, draft)  # never asked again
        self.assertIn(agent_llm.PLACE_COUNTRY_KEPT.format(country="Canada", city="Hamilton", kept="New Zealand"), notes)
        self.assertFalse(any("more than one Hamilton (" in n for n in notes), notes)

    def test_a_model_switching_a_country_they_named_puts_theirs_back(self):
        first, _ = build("Valencia", "Venezuela", ["chess in Valencia, Venezuela"])
        draft, notes = build("Valencia", "Spain", ["chess in Valencia, Venezuela", "weekday evenings"], current=first)
        self.assertEqual(place(draft), ("Valencia", "Venezuela"))
        self.assertNotIn(agent.COUNTRY_ASKED, draft)

    def test_without_putting_it_back_they_would_be_asked_again(self):
        # Remove the rule: the profile's country is lost with the model's, which the tests above refuse.
        first, _ = build("Hamilton", None, ["Chess on Sundays in Hamilton"])
        mine = with_country(first, "New Zealand", theirs=True)
        with mock.patch.object(agent_llm, "_theirs_before", return_value=None):
            draft, _ = build("Hamilton", "Canada", ["Chess on Sundays in Hamilton", "mornings"], current=mine)
        self.assertEqual(place(draft), ("Hamilton", None))

    def test_through_the_claude_agent_after_a_profile_edit(self):
        client = ScriptedClient(reply(tool(save("Córdoba"))), reply(text("Which Córdoba?")))
        s = ThroughTheApp.session(None, ClaudeAgent(client=client))
        s.agent_message("A", "Chess in Córdoba")
        mine = s.slots["A"].listing()
        d = mine.draft
        s.save_draft("A", {"intent_text": d["intent_text"], "exactness": d["exactness"],
                           "fields": [{"key": f["key"], "value": "Spain" if f["key"] == "country" else f["value"],
                                       "enabled": f.get("enabled", True)} for f in d["fields"]]}, mine.id)
        client.responses += [reply(tool(save("Córdoba", "Argentina"))), reply(text("Saved."))]
        s.agent_message("A", "Saturdays are best")
        self.assertEqual(place(mine.draft), ("Córdoba", "Spain"))
        self.assertEqual(mine.draft[agent.COUNTRY_THEIRS], "Spain")


class TheirAnswer(unittest.TestCase):
    def test_an_answer_naming_another_country_is_not_the_models(self):
        first, _ = build("Hamilton", None, ["Chess in Hamilton"])
        said = ["Chess in Hamilton", "New Zealand"]
        draft, notes = build("Hamilton", "Canada", said, current=first)
        self.assertEqual(place(draft), ("Hamilton", None))
        self.assertNotIn(agent.COUNTRY_ANSWERED, draft)
        self.assertIn(agent_llm.PLACE_COUNTRY_NOT_ANSWER.format(country="Canada", named="New Zealand"), notes)
        self.assertEqual(draft[agent.COUNTRY_ASKED]["typed"], 2)  # asked again as of now
        # The country their answer gave is kept.
        fixed, _ = build("Hamilton", "New Zealand", said, current=draft)
        self.assertEqual(place(fixed), ("Hamilton", "New Zealand"))
        # And if they then change their mind in words the list doesn't read, their agent's save stands: no loop.
        later, _ = build("Hamilton", "Bermuda", said + ["no wait, the island one"], current=draft)
        self.assertEqual(place(later), ("Hamilton", "Bermuda"))

    def test_without_the_rule_any_answer_would_do(self):
        first, _ = build("Hamilton", None, ["Chess in Hamilton"])
        with mock.patch.object(agent_llm, "_named_in", return_value=set()):
            draft, _ = build("Hamilton", "Canada", ["Chess in Hamilton", "New Zealand"], current=first)
        self.assertEqual(place(draft), ("Hamilton", "Canada"))

    def test_through_the_openai_agent(self):
        post = ScriptedPost(oa_tool(save("Victoria")), oa_text("Which Victoria?"))
        s = ThroughTheApp.session(None, OpenAIAgent(api_key="test", post=post))
        s.agent_message("A", "Looking for a chess partner in Victoria")
        mine = s.slots["A"].listing()
        post.responses += [oa_tool(save("Victoria", "Philippines")), oa_text("Saved.")]
        s.agent_message("A", "Canada, the one on the island")
        self.assertEqual(place(mine.draft), ("Victoria", None))

    def test_an_answer_for_one_city_is_asked_again_for_another(self):
        first, _ = build("Hamilton", "Canada", ["Chess in Hamilton"])
        said = ["Chess in Hamilton", "the Waikato one"]
        answered, _ = build("Hamilton", "New Zealand", said, current=first)
        self.assertEqual(place(answered), ("Hamilton", "New Zealand"))
        moved, notes = build("Richmond", "New Zealand", said + ["I've moved, make it Richmond"], current=answered)
        self.assertEqual(place(moved), ("Richmond", None))
        self.assertTrue(any(n.startswith("The world city list has more than one Richmond (") for n in notes), notes)
        # The same answer as a country set on the profile (the old record) would have followed them: it doesn't.
        old = with_country(answered, "New Zealand", theirs=True)
        stays, _ = build("Richmond", "New Zealand", said + ["I've moved, make it Richmond"], current=old)
        self.assertEqual(place(stays), ("Richmond", "New Zealand"))


class ThePlaceWrittenIntoTheCity(unittest.TestCase):
    def test_a_country_in_the_city_is_checked_like_one_saved_apart(self):
        draft, notes = build("Valencia, Venezuela", None, ["Chess partner in Valencia"])
        self.assertEqual(place(draft), ("Valencia", None))
        self.assertIn(agent.COUNTRY_ASKED, draft)
        draft, _ = build("Córdoba (Spain)", None, ["Chess partner in Córdoba, Spain"])
        self.assertEqual(place(draft), ("Córdoba", "Spain"))

    def test_a_region_they_didnt_type_is_left_off_and_they_are_asked(self):
        draft, notes = build("Hamilton, Ontario", None, ["Chess partner in Hamilton"])
        self.assertEqual(place(draft), ("Hamilton", None))
        self.assertIn(agent_llm.PLACE_CITY_ONLY.format(city="Hamilton", rest="Ontario"), notes)
        self.assertIn(agent.COUNTRY_ASKED, draft)
        # Their own words stay as they wrote them.
        draft, _ = build("Hamilton, Waikato", None, ["Chess partner in Hamilton, Waikato"])
        self.assertEqual(place(draft)[0], "Hamilton, Waikato")

    def test_a_country_in_the_listings_words_they_didnt_say_is_pointed_out(self):
        args = {**save("Victoria"), "intent_text": "Looking for a chess partner in Victoria, Canada."}
        _, _, notes = build_draft(args, "Ana", "30-34", said=["chess partner in Victoria"])
        self.assertTrue(any(n.startswith("The listing's words name Canada, which they haven't said") for n in notes))
        _, _, notes = build_draft(args, "Ana", "30-34", said=["chess partner in Victoria, Canada"])
        self.assertFalse(any(n.startswith("The listing's words name") for n in notes), notes)


class ACountryInsideALongerName(unittest.TestCase):
    def test_a_country_name_inside_another_name_is_no_country(self):
        self.assertEqual(places.countries_named("chess in Durango, New Mexico"), set())
        self.assertEqual(places.countries_named("Papua New Guinea"), {"PG"})
        self.assertEqual(places.countries_named("Guinea-Bissau"), {"GW"})
        self.assertEqual(places.countries_named("In Canada, near Hamilton"), {"CA"})  # a sentence's first word
        self.assertEqual(places.countries_named("Hamilton Canada"), {"CA"})  # a city beside it
        draft, _ = build("Durango", "Mexico", ["chess in Durango, New Mexico"])
        self.assertEqual(place(draft), ("Durango", None))

    def test_a_country_without_a_city_of_that_name_is_asked_about(self):
        draft, _ = build("Hamilton", "Mexico", ["chess in Hamilton, Mexico"])
        self.assertEqual(place(draft), ("Hamilton", None))


class OtherPlacesAsToday(unittest.TestCase):
    def test_a_city_of_one_country_is_filled_in_and_said(self):
        draft, notes = build("Tromsø", None, ["Chess in Tromsø"])
        self.assertEqual(place(draft), ("Tromsø", "Norway"))
        self.assertIn("Saved the country as Norway, from the city Tromsø. If they're in a Tromsø in another country, "
                      "ask them and save that country.", notes)
        draft, notes = build("Tromsø", "Norway", ["Chess in Tromsø"])
        self.assertEqual(place(draft), ("Tromsø", "Norway"))
        self.assertFalse(any("wasn't saved" in n for n in notes), notes)

    def test_a_name_the_list_reads_as_one_city_takes_that_citys_country(self):
        name = next(n for n in ("Perth", "Lyon") if places.resolve(n) and len(
            {p.code for p in places.candidates(n)}) > 1)
        own = places.resolve(name).country
        elsewhere = next(p.country for p in places.candidates(name) if p.country != own)
        draft, notes = build(name, own, [f"Chess in {name}"])
        self.assertEqual(place(draft), (name, own))
        draft, notes = build(name, elsewhere, [f"Chess in {name}"])
        self.assertEqual(place(draft), (name, own))  # never the model's pick of another one
        self.assertIn(agent_llm.PLACE_COUNTRY_UNSAID.format(country=elsewhere, city=name), notes)
        self.assertTrue(any(n.startswith(f"Saved the country as {own}, from the city {name}.") for n in notes))

    def test_a_city_the_list_doesnt_know_keeps_the_models_country(self):
        draft, _ = build("Qwertyvale", "Canada", ["Chess in Qwertyvale"])
        self.assertEqual(place(draft), ("Qwertyvale", "Canada"))

    def test_without_what_they_typed_there_is_no_rule(self):
        draft, problems, _ = build_draft(save("Kingston", "Canada"), "Ana", "30-34")
        self.assertEqual(place(draft), ("Kingston", "Canada"))


class ThroughTheApp(unittest.TestCase):
    @staticmethod
    def session(_self, agent_):
        s = DemoSession(seed=7, agent=agent_)
        s.run_inline = True
        s.verify("A", "Mika", born(31), "woman")
        return s

    def test_the_openai_agent(self):
        post = ScriptedPost(oa_tool(save("Richmond", "Australia")), oa_text("Which country's Richmond is it?"))
        s = self.session(self, OpenAIAgent(api_key="test", post=post))
        s.agent_message("A", "I want someone to play chess with on weekends in Richmond")
        mine = s.slots["A"].listing()
        self.assertEqual(place(mine.draft), ("Richmond", None))
        tool_result = post.requests[1]["messages"][-1]["content"]
        self.assertIn("wasn't saved as their country", tool_result)
        # Their answer, in words the list doesn't read as a country: the next save stands.
        post.responses += [oa_tool(save("Richmond", "Australia")), oa_text("Saved.")]
        s.agent_message("A", "the one down under")
        self.assertEqual(place(mine.draft), ("Richmond", "Australia"))

    def test_the_claude_agent(self):
        client = ScriptedClient(reply(tool(save("Valencia", "Spain"))), reply(text("Which Valencia?")))
        s = self.session(self, ClaudeAgent(client=client))
        s.agent_message("A", "Chess partner wanted, Valencia")
        mine = s.slots["A"].listing()
        self.assertEqual(place(mine.draft), ("Valencia", None))
        client.responses += [reply(tool(save("Valencia", "Spain"))), reply(text("Saved."))]
        s.agent_message("A", "Spain")
        self.assertEqual(place(mine.draft), ("Valencia", "Spain"))

    def test_a_country_on_the_profile_before_never_comes_back_for_a_new_shared_city(self):
        client = ScriptedClient(reply(tool(save("Kingston", "Jamaica"))), reply(text("Saved.")),
                                reply(tool(save("Hamilton"))), reply(text("Which Hamilton?")))
        s = self.session(self, ClaudeAgent(client=client))
        s.agent_message("A", "Chess in Kingston, Jamaica")
        mine = s.slots["A"].listing()
        self.assertEqual(place(mine.draft), ("Kingston", "Jamaica"))
        s.agent_message("A", "Sorry, I meant Hamilton")
        self.assertEqual(place(mine.draft), ("Hamilton", "Jamaica"))  # "Jamaica" is in their own words
        client = ScriptedClient(reply(tool(save("Kingston"))), reply(text("Which Kingston?")),
                                reply(tool(save("Hamilton"))), reply(text("Which Hamilton?")))
        s = self.session(self, ClaudeAgent(client=client))
        s.agent_message("A", "Chess in Kingston")
        mine = s.slots["A"].listing()
        mine.draft = {**mine.draft, "fields": [f if f["key"] != "country" else {**f, "value": "Canada"}
                                               for f in mine.draft["fields"]]}
        mine.draft.pop(agent.COUNTRY_ASKED, None)
        s.agent_message("A", "Hamilton, I mean")
        self.assertEqual(place(mine.draft), ("Hamilton", None))  # the demo's own carry-over never puts it back

    def test_a_country_they_set_on_their_profile_is_theirs(self):
        client = ScriptedClient(reply(tool(save("Kingston", "Canada"))), reply(text("Which Kingston?")))
        s = self.session(self, ClaudeAgent(client=client))
        s.agent_message("A", "Chess in Kingston")
        mine = s.slots["A"].listing()
        self.assertEqual(place(mine.draft), ("Kingston", None))
        d = mine.draft
        body = {"intent_text": d["intent_text"], "exactness": d["exactness"],
                "fields": [{"key": f["key"], "value": "Norfolk Island" if f["key"] == "country" else f["value"],
                            "enabled": f.get("enabled", True)} for f in d["fields"]]}
        s.save_draft("A", body, mine.id)
        self.assertEqual(place(mine.draft), ("Kingston", "Norfolk Island"))
        self.assertEqual(mine.draft[agent.COUNTRY_THEIRS], "Norfolk Island")
        # Their agent's next save keeps it, written out or left out, even with a new city of a shared name.
        client.responses += [reply(tool(save("Kingston", "Norfolk Island"))), reply(text("Saved.")),
                             reply(tool(save("Richmond"))), reply(text("Saved."))]
        s.agent_message("A", "weekends")
        self.assertEqual(place(mine.draft), ("Kingston", "Norfolk Island"))
        s.agent_message("A", "make that Richmond")
        self.assertEqual(place(mine.draft), ("Richmond", "Norfolk Island"))

    def test_the_main_agents_create_listing(self):
        class Main(OpenAIAgent):
            calls = []

            def main_respond(self, conversation, user_text, first_name, context, run):
                for name, args in self.calls:
                    run(name, args)
                return "Started."

        post = ScriptedPost(oa_tool(save("Córdoba", "Mexico")), oa_text("Which Córdoba?"))
        main = Main(api_key="test", post=post)
        main.calls = [("create_listing", {"request": "Chess partner in Córdoba, Mexico"})]  # its words, not theirs
        s = self.session(self, main)
        s.main_message("A", "Start a listing: a chess partner in Córdoba")
        mine = s.slots["A"].listings[0]
        self.assertEqual(place(mine.draft), ("Córdoba", None))
        # What they typed to their main agent does count.
        post = ScriptedPost(oa_tool(save("Córdoba", "Mexico")), oa_text("Saved."))
        main = Main(api_key="test", post=post)
        main.calls = [("create_listing", {"request": "Chess partner in Córdoba, Mexico"})]
        s = self.session(self, main)
        s.main_message("A", "Start a listing: a chess partner in Córdoba, Mexico")
        self.assertEqual(place(s.slots["A"].listings[0].draft), ("Córdoba", "Mexico"))


class ReadingTheirWords(unittest.TestCase):
    def test_countries_named(self):
        self.assertEqual(places.countries_named("near the coast of New Zealand"), {"NZ"})
        self.assertEqual(places.countries_named("based in the UAE these days"), set())  # not a code the list has
        self.assertEqual(places.countries_named("based in the ARE"), {"AE"})
        self.assertEqual(places.countries_named("we can and will"), set())
        self.assertEqual(places.countries_named("NOT IN ANY COUNTRY"), set())
        self.assertEqual(places.countries_named(None), set())


if __name__ == "__main__":
    unittest.main()
