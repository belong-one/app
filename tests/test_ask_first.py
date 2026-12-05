"""The person's agent asks first: Start matching waits while it says it still needs to ask the person something before
matching could find the right people (update_listing's ask_first, schema.ASK_FIRST, agent.still_needs' NEED_ANSWERS),
on every path (agent.ready, DemoSession._ready and has_profile, the person's own AI's still_needed and start_matching),
and a built-in wish (who they'd like to meet, those people's ages) is kept only when the person said it
(agent.ground_built_in_wishes). Examples are unrelated listings: a used telescope, a bridge club, an accordion teacher.
Stub models only, never the network."""
from __future__ import annotations

import unittest
from unittest import mock

from belong import agent, agent_llm, connected
from belong.agent_llm import ClaudeAgent, build_draft, _summary
from belong.demo import DemoSession
from belong.schema import (ASK_FIRST, ASK_FIRST_MAX, FREE_TEXT_MAX, NEED_ANSWERS, NEED_WHO_TO_MEET, SHOWN,
                           START_NEEDS)
from tests.helpers import born
from tests.mcp_helpers import Client, field, listing_args, new_session
from tests.test_agent_llm import ScriptedClient, reply, text, tool

QUESTIONS = ["What kind of telescope are you after?", "What's your budget?"]


def telescope(asks=None, **more):
    """A save for a used telescope in Ghent: everything matching needs, and the agent's questions (ask_first)."""
    args = {"kind": "other", "exactness": 0.6, "intent_text": "Looking to buy a used telescope in Ghent.",
            "fields": [{"key": "headline", "values": ["Buying a used telescope"], "visibility": SHOWN},
                       {"key": "seeking", "values": ["a used telescope seller"], "visibility": SHOWN},
                       {"key": "offering", "values": ["a used telescope buyer"], "visibility": SHOWN},
                       {"key": "city", "values": ["Ghent"], "visibility": SHOWN},
                       {"key": "country", "values": ["Belgium"], "visibility": SHOWN}],
            "details": [], "suggestions": [], "separate_listing": False, "new_listing": None, "about_me": [],
            "about_me_hidden": [], "same_role": False, "singles_out": False,
            "wish_words": {"wants_gender": "", "wants_age": ""}}
    if asks is not None:
        args[ASK_FIRST] = asks
    args.update(more)
    return args


def dating(wants_gender=None, wish_words=None, city="Valencia"):
    fields = [{"key": "city", "values": [city], "visibility": SHOWN}]
    if wants_gender:
        fields.append({"key": "wants_gender", "values": list(wants_gender), "visibility": SHOWN})
    return {"kind": "dating", "exactness": 0.6, "intent_text": f"Hoping to meet someone special in {city}.",
            "fields": fields, "details": [], "suggestions": [], "separate_listing": False, "new_listing": None,
            "about_me": [], "about_me_hidden": [], "same_role": False, "singles_out": False, ASK_FIRST: [],
            "wish_words": wish_words or {"wants_gender": "", "wants_age": ""}}


def value(draft, key):
    return next((f["value"] for f in draft["fields"] if f["key"] == key), None)


class AsksFirstHoldsStartMatching(unittest.TestCase):
    """A draft with everything matching needs still can't start while its agent has questions left."""

    def test_a_broad_save_with_questions_left_cant_start(self):
        draft, problems, _ = build_draft(telescope(QUESTIONS), "Lotte", "30-34")
        self.assertEqual(problems, [])
        self.assertEqual(draft[ASK_FIRST], QUESTIONS)
        self.assertEqual(agent.still_needs(draft), [NEED_ANSWERS])
        self.assertFalse(agent.ready(draft))
        self.assertFalse(DemoSession._ready(draft))
        self.assertIn(NEED_ANSWERS, START_NEEDS)

    def test_answered_or_anything_is_fine_opens_it(self):
        # The agent empties ask_first once the person answered, or said it doesn't matter: nothing else holds it.
        draft, problems, _ = build_draft(telescope([]), "Lotte", "30-34")
        self.assertEqual(problems, [])
        self.assertNotIn(ASK_FIRST, draft)
        self.assertEqual(agent.still_needs(draft), [])
        self.assertTrue(agent.ready(draft))

    def test_left_out_keeps_the_drafts_own_and_the_offline_agent_has_none(self):
        first, _, _ = build_draft(telescope(QUESTIONS), "Lotte", "30-34")
        later, problems, _ = build_draft(telescope(), "Lotte", "30-34", current=first)
        self.assertEqual(problems, [])
        self.assertEqual(later[ASK_FIRST], QUESTIONS)
        # A draft no agent asked anything on (the offline rules agent's) goes by the other rules alone.
        rules = agent.draft_from_message("Looking for a bridge club in Leeds, Tuesday evenings.", "Lotte", "30-34")
        self.assertEqual(agent.asks_first(rules), [])
        self.assertNotIn(NEED_ANSWERS, agent.still_needs(rules))

    def test_its_shape_is_bounded(self):
        too_many = [f"Question {n}?" for n in range(ASK_FIRST_MAX + 1)]
        for bad in (too_many, ["x" * (FREE_TEXT_MAX + 1)], ["Text me at +32 470 12 34 56?"], "What budget?", [3]):
            draft, problems, _ = build_draft(telescope(bad), "Lotte", "30-34")
            self.assertIsNone(draft, bad)
            self.assertTrue(problems, bad)
        draft, problems, _ = build_draft(telescope(["  What's your budget? ", "What's your budget?", " "]), "Lotte",
                                         "30-34")
        self.assertEqual(problems, [])
        self.assertEqual(draft[ASK_FIRST], ["What's your budget?"])

    def test_the_agent_is_told_it_cant_start_and_to_ask_now(self):
        draft, _, _ = build_draft(telescope(QUESTIONS), "Lotte", "30-34")
        told = _summary(draft)
        self.assertIn("Start matching can't open yet. Still needed: " + NEED_ANSWERS, told)
        self.assertIn(" ".join(QUESTIONS), told)
        self.assertIn("Ask these in this reply", told)
        self.assertIn("save again with ask_first empty", told)
        ready, _, _ = build_draft(telescope([]), "Lotte", "30-34")
        self.assertNotIn("can't open yet", _summary(ready))
        self.assertIn("ask_first", agent_llm.UPDATE_LISTING_TOOL["input_schema"]["required"])
        self.assertIn("ask_first", connected._listing_schema["required"])
        self.assertIn("ask_first", connected.START_RULE)

    def test_remove_the_rule_and_the_broad_save_starts(self):
        draft, _, _ = build_draft(telescope(QUESTIONS), "Lotte", "30-34")
        with mock.patch.object(agent, "asks_first", lambda d: []):
            self.assertTrue(agent.ready(draft))  # what the tests above catch


class TheModelAgentPath(unittest.TestCase):
    """Through the demo with a stub model: the questions hold Start matching and the profile, then the answer opens
    them."""

    def test_the_phone_follows_the_agents_questions(self):
        client = ScriptedClient(reply(tool(telescope(QUESTIONS), "t1")), reply(text(" ".join(QUESTIONS))),
                                reply(tool(telescope([]), "t2")), reply(text("Thanks, that's enough to start.")))
        s = DemoSession(seed=7, agent=ClaudeAgent(client=client), people=30)
        s.verify("A", "Lotte", born(32), "woman")
        s.agent_message("A", "I want a used telescope in Ghent.")
        mine = s.phone_state("A")["listings"][0]
        self.assertFalse(mine["ready"])
        self.assertFalse(mine["has_profile"])
        self.assertEqual(mine["needs"], [NEED_ANSWERS])
        told = client.requests[1]["messages"][-1]["content"][0]["content"]
        self.assertIn("Start matching can't open yet", told)
        self.assertIn(QUESTIONS[0], told)
        s.agent_message("A", "Any kind is fine, under 300 euros.")
        mine = s.phone_state("A")["listings"][0]
        self.assertTrue(mine["ready"])
        self.assertTrue(mine["has_profile"])
        self.assertEqual(mine["needs"], [])


class YourOwnAIPath(unittest.TestCase):
    """The person's own AI (connected.py) gets the same rule: still_needed names it and start_matching refuses."""

    def setUp(self):
        self.s = new_session(people=30)
        self.a = Client(self.s, "Odile", known=True)

    def save(self, asks, listing_id=None):
        listing = {**listing_args("Looking for an accordion teacher, online.", fields=[
            field("seeking", "an accordion teacher"), field("offering", "an accordion student"),
            field("format", "Online")]), ASK_FIRST: asks}
        args = {"person_message": "I'd like an accordion teacher, online.", "listing": listing}
        if listing_id:
            args["listing_id"] = listing_id
        return self.a.data("save_listing", args)["listing"]

    def test_questions_left_hold_start_matching_and_an_empty_list_opens_it(self):
        item = self.save(["What's your level?"])
        self.assertFalse(item["can_start_matching"])
        self.assertEqual(item["still_needed"], [NEED_ANSWERS])
        out = self.a.call("start_matching", {"listing_id": item["listing_id"]})
        self.assertTrue(out["isError"])
        self.assertEqual(self.a.text(out), connected.not_ready([NEED_ANSWERS]))
        item = self.save([], item["listing_id"])
        self.assertTrue(item["can_start_matching"])
        self.assertNotIn("still_needed", item)
        from tests.test_connected import audit
        self.assertEqual(audit(self.s), [])


class BuiltInWishesOnlyWhenSaid(unittest.TestCase):
    """Who they'd like to meet (and those people's ages) stays on a save only when the person's words say it."""

    def test_an_unsaid_wants_gender_isnt_kept(self):
        said = ["Hoping to meet someone special in Valencia."]
        draft, problems, notes = build_draft(dating(("woman", "man", "nonbinary")), "Rafa", "35-39", said=said)
        self.assertEqual(problems, [])
        self.assertIsNone(value(draft, "wants_gender"))
        self.assertIn(NEED_WHO_TO_MEET, agent.still_needs(draft))
        self.assertFalse(agent.ready(draft))
        self.assertTrue(any("wants_gender" in n and "wasn't kept" in n for n in notes), notes)

    def test_their_words_quoted_or_read_keep_it(self):
        said = ["Hoping to meet someone special in Valencia.", "Honestly, I'm open to anyone."]
        quoted, _, _ = build_draft(dating(("woman", "man", "nonbinary"), {"wants_gender": "open to anyone",
                                                                          "wants_age": ""}), "Rafa", "35-39",
                                   said=said[:1] + ["Me da igual, cualquiera."])
        self.assertIsNone(value(quoted, "wants_gender"))  # words that aren't theirs never count
        quoted, _, _ = build_draft(dating(("woman", "man", "nonbinary"), {"wants_gender": "open to anyone",
                                                                          "wants_age": ""}), "Rafa", "35-39", said=said)
        self.assertEqual(sorted(value(quoted, "wants_gender")), ["man", "nonbinary", "woman"])
        # Words in a language matching's reading doesn't know count when the agent quotes them.
        other = ["Busco conocer a alguien en Valencia.", "Me interesan las mujeres."]
        kept, _, _ = build_draft(dating(("woman",), {"wants_gender": "las mujeres", "wants_age": ""}), "Rafa",
                                 "35-39", said=other)
        self.assertEqual(value(kept, "wants_gender"), ["woman"])
        read, _, _ = build_draft(dating(("man",)), "Rafa", "35-39", said=["I'd like to meet a man in Valencia."])
        self.assertEqual(value(read, "wants_gender"), ["man"])
        self.assertTrue(agent.ready(read))

    def test_one_already_on_the_profile_stays_and_an_unsaid_age_goes(self):
        start = {"kind": "dating", "fields": [{"key": "wants_gender", "value": ["nonbinary"], "enabled": True,
                                               "visibility": SHOWN}]}
        kept, _, _ = build_draft(dating(("nonbinary",)), "Rafa", "35-39", current=start,
                                 said=["Free on Sundays."])
        self.assertEqual(value(kept, "wants_gender"), ["nonbinary"])
        args = dating(("nonbinary",))
        args["fields"].append({"key": "wants_age", "values": ["30-45"], "visibility": SHOWN})
        aged, _, _ = build_draft(args, "Rafa", "35-39", current=start, said=["Free on Sundays."])
        self.assertIsNone(value(aged, "wants_age"))
        aged, _, _ = build_draft(args, "Rafa", "35-39", current=start, said=["Ideally 30 to 45."])
        self.assertEqual(value(aged, "wants_age"), "30-45")

    def test_without_said_words_nothing_is_grounded(self):
        # No rule without what they typed (a save the demo gives no words for): as before.
        draft, _, _ = build_draft(dating(("woman",)), "Rafa", "35-39")
        self.assertEqual(value(draft, "wants_gender"), ["woman"])

    def test_remove_the_rule_and_the_guess_stays(self):
        said = ["Hoping to meet someone special in Valencia."]
        with mock.patch.object(agent_llm, "ground_built_in_wishes", lambda rows, *a, **k: (rows, [])):
            draft, _, _ = build_draft(dating(("woman", "man", "nonbinary")), "Rafa", "35-39", said=said)
        self.assertTrue(agent.ready(draft))  # what test_an_unsaid_wants_gender_isnt_kept catches


if __name__ == "__main__":
    unittest.main()
