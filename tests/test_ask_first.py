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

    def test_a_ready_save_never_tells_the_agent_the_listing_has_everything(self):
        """Having what Start matching needs (agent.ready) is the least a listing needs, not proof it would find the
        right people: the ready save's result asks the agent to confirm that judgment before it says matching can
        start, and to put its questions in ask_first if the listing would still fit many people of its kind there.
        Both providers read this one text (_summary), and the tool and the instructions say the same."""
        ready, _, _ = build_draft(telescope([]), "Lotte", "30-34")
        self.assertTrue(agent.ready(ready))
        told = " ".join(_summary(ready).split())
        self.assertNotIn("has what matching needs", told)
        self.assertIn("the least Start matching needs", told)
        self.assertIn("before you say matching can start, confirm your judgment", told)
        self.assertIn("in ask_first", told)
        tool = agent_llm.UPDATE_LISTING_TOOL["input_schema"]["properties"]["ask_first"]["description"]
        self.assertIn("made again on every save", tool)
        self.assertIn("Never what Belong asks for itself", tool)
        prompt = " ".join(agent_llm.SYSTEM_PROMPT.split())
        self.assertIn("That is the least a listing needs, not all it takes to find the right people", prompt)
        self.assertIn("Never put there what Belong asks for itself", prompt)
        self.assertNotIn("Ask only for what they gave nothing about", prompt)
        # The person stays in charge: a skip or "start anyway" is never undone by the re-judging on each save.
        self.assertIn("and they haven't skipped your questions or said to start anyway", told)
        self.assertIn("don't put questions back in ask_first or ask them in your replies, unless what "
                      "they're looking for changes", prompt)
        self.assertIn("What they said, in part or in a word, is their answer.", prompt)  # never re-asked
        # One round: their reply ends the questions, and anything beyond kind and place already sets a request apart.
        self.assertIn("Their next reply ends it: empty ask_first, whatever and however briefly they answered, and never "
                      "add a new question after it.", prompt)
        self.assertIn("the default is none", prompt)
        self.assertIn("you haven't asked them your own questions on this listing yet", told)
        self.assertIn("One round only", tool)
        self.assertIn("Never ask for anything they've already said anywhere in this conversation", prompt)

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


class TheyCanAlwaysGoOn(unittest.TestCase):
    """The questions never trap the person: their own tap skips them (DemoSession.skip_questions), also while their
    agent can't answer (today's allowance used), and a live listing's Save changes never waits for them, on every path
    (agent.save_needs: the phone's canSave, the main agent's start_matching, the person's own AI)."""

    def asked(self):
        client = ScriptedClient(reply(tool(telescope(QUESTIONS), "t1")), reply(text("")))
        s = DemoSession(seed=7, agent=ClaudeAgent(client=client), people=30)
        s.verify("A", "Lotte", born(32), "woman")
        s.agent_message("A", "I want a used telescope in Ghent.")
        return s, s.slots["A"].listings[0]

    def test_a_quiet_turn_asks_the_questions(self):
        s, mine = self.asked()
        said = [m["text"] for m in mine.chat if m.get("from") == "agent"][-1]
        self.assertEqual(said, agent_llm.SAVED_ASKS.format(questions=" ".join(QUESTIONS)))

    def test_their_own_tap_skips_them_even_while_paused(self):
        s, mine = self.asked()
        self.assertEqual(s.phone_state("A")["listings"][0]["needs"], [NEED_ANSWERS])
        with mock.patch.object(DemoSession, "_paused", lambda self, st: True):
            with self.assertRaises(Exception):
                s.agent_message("A", "Any kind is fine.")
            s.skip_questions("A", mine.id)
        item = s.phone_state("A")["listings"][0]
        self.assertEqual(item["needs"], [])
        self.assertTrue(item["ready"])
        self.assertEqual(mine.chat[-1], {"from": "change", "text": agent.SKIPPED_LINE})
        self.assertIn("skip_questions", __import__("belong.actions", fromlist=["x"]).APP_PHONE_ACTIONS)

    def test_go_ahead_to_the_main_agent_skips_the_questions_and_brings_start_matching_at_once(self):
        # "Go ahead" with only its agent's questions left: one call to start_matching skips them through the tap's own
        # method and puts the button on screen, never a refusal first.
        from tests.test_main_agent import turn
        s, mine = self.asked()
        s.shown_on_screen("A")  # their screen shows the listing with its questions
        stub = turn(s, [("start_matching", {"listing_id": mine.id})], text="Nothing to add, go ahead", context=mine.id)
        self.assertTrue(stub.results[0][0], stub.results)
        item = s.phone_state("A")["listings"][0]
        self.assertEqual((item["needs"], item["ready"]), ([], True))
        self.assertEqual(agent.asks_first(mine.draft), [])
        self.assertIn({"from": "change", "text": agent.SKIPPED_LINE}, mine.chat)
        self.assertNotIn("couldn't", s.phone_state("A")["main_chat"][-1]["text"])

    def test_questions_never_put_before_them_are_not_skipped(self):
        # Asked while nothing showed them (their phone hasn't fetched them, the main chat never passed them on): a
        # go-ahead skips nothing, as a tap on questions since replaced skips nothing.
        from tests.test_main_agent import turn
        s, mine = self.asked()
        stub = turn(s, [("start_matching", {"listing_id": mine.id})], text="Go ahead", context=mine.id)
        self.assertFalse(stub.results[0][0], stub.results)
        self.assertEqual(agent.asks_first(mine.draft), QUESTIONS)
        s.shown_on_screen("A")
        mine.draft = {**mine.draft, "ask_first": ["Which kind?"]}  # changed after their screen showed them
        stub = turn(s, [("start_matching", {"listing_id": mine.id})], text="Go ahead", context=mine.id)
        self.assertFalse(stub.results[0][0], stub.results)
        self.assertEqual(agent.asks_first(mine.draft), ["Which kind?"])

    def test_questions_asked_this_same_turn_are_not_skipped(self):
        from tests.test_main_agent import turn
        s, mine = self.asked()
        stub = turn(s, [("message_listing", {"listing_id": mine.id, "text": "Any size"}),
                        ("start_matching", {"listing_id": mine.id})], context=mine.id)
        self.assertFalse(stub.results[1][0], stub.results)
        self.assertEqual(agent.asks_first(mine.draft), QUESTIONS)

    def test_a_refusal_to_start_is_short_and_speaks_to_them(self):
        from tests.test_main_agent import turn
        s, mine = self.asked()
        mine.draft = {**mine.draft, "fields": [f for f in mine.draft["fields"] if f["key"] not in ("city", "country")]}
        turn(s, [("start_matching", {"listing_id": mine.id})], context=mine.id)
        said = s.phone_state("A")["main_chat"][-1]["text"]
        self.assertIn("I couldn't start matching. It still needs where you are or that it can meet online, answers to "
                      "your agent's questions.", said)
        self.assertNotIn("their agent", said)
        self.assertEqual(agent.asks_first(mine.draft), QUESTIONS)  # not all it needs: the questions stay

    def test_a_live_listing_saves_changes_with_questions_left(self):
        from tests.test_main_agent import matched, turn
        s = matched()
        mine = s.slots["A"].listings[0]
        mine.draft = {**mine.draft, ASK_FIRST: ["Which evenings suit you?"],
                      "intent_text": mine.draft.get("intent_text", "") + " Weekends too."}
        item = next(l for l in s.phone_state("A")["listings"] if l["id"] == mine.id)
        self.assertTrue(item["listed"])
        self.assertEqual(agent.save_needs(item["needs"], True), [])
        self.assertEqual(connected.Tools._start_needs(item), [])
        stub = turn(s, [("start_matching", {"listing_id": mine.id})])
        self.assertTrue(stub.results[0][0], stub.results)
        # A draft that isn't live still waits for them, and a live dating listing for someone to meet.
        self.assertEqual(agent.save_needs([NEED_ANSWERS], False), [NEED_ANSWERS])
        self.assertEqual(agent.save_needs([NEED_WHO_TO_MEET, NEED_ANSWERS], True), [NEED_WHO_TO_MEET])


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

    def test_a_later_save_of_the_same_turn_keeps_what_an_earlier_one_grounded(self):
        said = ["Hola, busco conocer mujeres en Valencia"]
        first, _, _ = build_draft(dating(("woman",), {"wants_gender": "mujeres", "wants_age": ""}), "Rafa", "35-39",
                                  said=said, start=None)
        self.assertEqual(value(first, "wants_gender"), ["woman"])
        for again in (dating(), dating(("woman",))):  # left out, or restated without quoting again
            later, problems, notes = build_draft(again, "Rafa", "35-39", current=first, said=said, start=None)
            self.assertEqual(problems, [])
            self.assertEqual(value(later, "wants_gender"), ["woman"], again)
            self.assertFalse(any("wasn't kept" in n for n in notes), notes)

    def test_a_quote_of_only_grammar_sized_words_says_nothing(self):
        said = ["Hoping to meet someone special in Valencia."]
        for words in ("in", "to in"):
            draft, _, _ = build_draft(dating(("woman", "man", "nonbinary"), {"wants_gender": words, "wants_age": ""}),
                                      "Rafa", "35-39", said=said)
            self.assertIsNone(value(draft, "wants_gender"), words)
            self.assertFalse(agent.ready(draft))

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
