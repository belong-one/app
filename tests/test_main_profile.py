"""The main profile is the person's info (your_info.py, SPEC §6.1; TRUST.md #46): a new listing's profile is filled from
it (a model agent is given all of it and puts on what fits, with each item's shown or hidden choice; the rules agent
takes where they are), and editing a listing's profile changes only that listing, never the main profile or another
listing. Examples here are unrelated to the tour's. No network."""
from __future__ import annotations

import unittest

from belong import agent
from belong.agent_llm import build_draft, profile_so_far
from belong.demo import DemoSession
from belong.schema import HIDDEN, SHOWN
from tests.helpers import born


def person(s):
    s.run_inline = True
    s.verify("A", "Aino", born(36), "woman")
    s.edit_info("A", "city", SHOWN, ["Tallinn"])
    s.edit_info("A", "country", SHOWN, ["Estonia"])
    s.edit_info("A", "neighborhood", HIDDEN, ["Kalamaja"])
    s.edit_info("A", "me:kiteboard", SHOWN, ["twin tip"])


def field(listing, key):
    return next((f for f in listing["draft"]["fields"] if f["key"] == key), None)


class FilledFromTheMainProfile(unittest.TestCase):
    def test_a_new_item_can_be_added_on_the_main_profile(self):
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        rows = {r["key"]: r for r in s.phone_state("A")["info"]}
        self.assertEqual(rows["me:kiteboard"]["values"], ["twin tip"])
        self.assertEqual(rows["neighborhood"]["visibility"], HIDDEN)

    def test_an_item_holds_every_value_given_with_no_limit(self):
        """No limit on how many values an item of their info holds (the owner's choice, 2026-12-04): every value they
        give is kept and on their phone, shown and hidden alike, and a model agent starting a listing is given them
        all; a bad value among them still refuses the edit and changes nothing."""
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        tricks = ["twin tip", "jumping", "kiteloop", "handle pass", "board off", "megaloop", "unhooked", "foiling"]
        s.edit_info("A", "me:kiteboard", SHOWN, tricks)
        s.edit_info("A", "neighborhood", HIDDEN, ["Kalamaja", "Kadriorg", "Pirita", "Nomme", "Kristiine", "Lasnamae"])
        rows = {(r["key"], r["visibility"]): r["values"] for r in s.phone_state("A")["info"]}
        self.assertEqual(rows[("me:kiteboard", SHOWN)], tricks)
        self.assertEqual(len(rows[("neighborhood", HIDDEN)]), 6)
        before = s.phone_state("A")["info"]
        from belong.demo import DemoError
        with self.assertRaises(DemoError):
            s.edit_info("A", "me:kiteboard", SHOWN, tricks + ["insta @kite_aino"])
        self.assertEqual(s.phone_state("A")["info"], before)
        seen = []

        class Agent:
            def respond(self, conversation, text, name, band, current, **kw):
                seen.append(profile_so_far(current))
                return "Tell me more.", None
        s.llm = Agent()
        s.agent_message("A", "A kiting buddy, please", s.new_listing("A"))
        self.assertTrue(seen)
        self.assertEqual([t for t in tricks if t not in seen[0]], [])

    def test_a_model_agent_is_told_to_start_from_it(self):
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        seen = []

        class Agent:
            def respond(self, conversation, text, name, band, current, **kw):
                seen.append(profile_so_far(current))
                conversation.append({"role": "user", "content": text})
                draft, _, _ = build_draft({"kind": "other", "intent_text": "A fencing partner in Tallinn.",
                                           "exactness": 0.6, "suggestions": [],
                                           "fields": [{"key": "city", "values": ["Tallinn"], "visibility": "shown"},
                                                      {"key": "neighborhood", "values": ["Kalamaja"],
                                                       "visibility": "hidden"},
                                                      {"key": "seeking", "values": ["a fencing partner"],
                                                       "visibility": "shown"},
                                                      {"key": "offering", "values": ["a fencing partner"],
                                                       "visibility": "shown"}]}, name, band)
                return "Here it is.", draft
        s.llm = Agent()
        lid = s.new_listing("A")
        s.agent_message("A", "A fencing partner, please", lid)
        self.assertTrue(seen)
        for words in ("start from it", "tallinn", "kiteboard", "twin tip", "kalamaja", "hidden",
                      "be strict with what they keep hidden", "never carry one just because it is in their main profile"):
            self.assertIn(words, seen[0].lower())
        self.assertNotIn("never save one without their yes", seen[0])
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual(field(mine, "neighborhood")["visibility"], HIDDEN)

    def test_the_rules_agent_takes_where_they_are(self):
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        lid = s.new_listing("A")
        s.agent_message("A", "Looking for someone to practise fencing with", lid)
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual(field(mine, "city")["value"], "Tallinn")
        self.assertEqual((field(mine, "neighborhood")["value"], field(mine, "neighborhood")["visibility"]),
                         ("Kalamaja", HIDDEN))
        self.assertIsNone(field(mine, "me:kiteboard"))  # it can't judge fit: places alone

    def test_a_place_the_draft_has_is_never_mixed_with_the_profiles(self):
        # Where they are is taken as a whole, and only when the draft has no place at all: a listing somewhere else
        # never gets a neighborhood (or a country or city) of the profile's place.
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        lid = s.new_listing("A")
        s.agent_message("A", "Looking for someone to play chess with in Lisbon, Portugal", lid)
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual((field(mine, "city")["value"], field(mine, "country")["value"]), ("Lisbon", "Portugal"))
        self.assertIn(field(mine, "neighborhood")["value"], (None, "", []))

    def test_after_taking_the_profiles_place_the_agent_doesnt_ask_where_they_are(self):
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        lid = s.new_listing("A")
        s.agent_message("A", "Looking for someone to practise fencing with", lid)
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual(field(mine, "city")["value"], "Tallinn")
        said = " ".join(m["text"] for m in mine["chat"])
        self.assertNotIn(agent.WHICH_CITY, said)
        self.assertIn(agent.PLACE_FROM_PROFILE, said)
        self.assertNotIn("Kalamaja", said)  # the note names no value of theirs


class EditingAListingChangesOnlyIt(unittest.TestCase):
    def test_a_change_on_one_listing_leaves_the_main_profile_and_the_other_listing(self):
        s = DemoSession(seed=7, agent=None, people=30)
        person(s)
        first = s.new_listing("A")
        s.agent_message("A", "Looking for someone to practise fencing with", first)
        second = s.new_listing("A")
        s.agent_message("A", "Looking for a choir to sing bass in", second)
        info_before = s.phone_state("A")["info"]
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == first)
        draft = {**mine["draft"], "fields": [{**f, "value": "Tartu"} if f["key"] == "city" else f
                                             for f in mine["draft"]["fields"]]}
        s.keep_change("A", draft, first)
        after = {l["id"]: l for l in s.phone_state("A")["listings"]}
        self.assertEqual(field(after[first], "city")["value"], "Tartu")
        self.assertEqual(field(after[second], "city")["value"], "Tallinn")
        self.assertEqual(s.phone_state("A")["info"], info_before)
        self.assertNotIn("Tartu", repr(s.phone_state("A")["info"]))


if __name__ == "__main__":
    unittest.main()


class WhatAGoneListingGave(unittest.TestCase):
    """What only a listing's own chat put in their info (its about_me) goes when that listing is deleted, so a later,
    unrelated listing's agent is never handed it as true of them everywhere (DemoSession.delete_listing,
    your_info.take_back; TRUST.md #46). A value the person put there themselves, or another listing of theirs still
    gives, stays. A model agent is told to carry only what bears on the new listing and to never mention the rest."""

    @staticmethod
    def saving(about_by_turn):
        seen = []

        class Agent:
            def respond(self, conversation, text, name, band, current, **kw):
                seen.append(current)
                about = about_by_turn.pop(0)
                draft, _, _ = build_draft({"kind": "other", "intent_text": "A partner in Tallinn.", "exactness": 0.6,
                                           "suggestions": [], "details": [], "about_me": about,
                                           "fields": [{"key": "city", "values": ["Tallinn"], "visibility": "shown"},
                                                      {"key": "seeking", "values": ["a partner"], "visibility": "shown"},
                                                      {"key": "offering", "values": ["a partner"],
                                                       "visibility": "shown"}]}, name, band)
                return "Here it is.", draft
        return Agent(), seen

    @staticmethod
    def told(s):
        return [v for r in s.phone_state("A")["info"] if r["key"] == "me:skills and interests" for v in r["values"]]

    def test_deleting_a_listing_takes_back_only_what_its_chat_alone_gave(self):
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Aino", born(36), "woman")
        s.llm, seen = self.saving([["falconry", "beekeeping"], ["beekeeping"], []])
        gone = s.new_listing("A")
        s.agent_message("A", "Someone to fly hawks with", gone)
        stays = s.new_listing("A")
        s.agent_message("A", "A beekeeping mentor", stays)
        # theirs, told to their agent (Your info's own save, as its chat and the main agent's update_info make it)
        s._apply_info(s.slots["A"], [{"key": "me:skills and interests", "value": ["glassblowing"], "visibility": SHOWN}], [])
        self.assertEqual(sorted(self.told(s)), ["beekeeping", "falconry", "glassblowing"])
        s.delete_listing("A", gone)
        self.assertEqual(sorted(self.told(s)), ["beekeeping", "glassblowing"])  # another listing still gives one
        s.agent_message("A", "A sculpting class", s.new_listing("A"))
        self.assertNotIn("falconry", seen[-1]["your_info"])  # the new listing's agent is never handed it
        s.delete_listing("A", stays)
        self.assertEqual(self.told(s), ["glassblowing"])  # what they put there themselves stays

    def test_what_they_put_there_themselves_stays_and_a_value_said_again_comes_back(self):
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Aino", born(36), "woman")
        s.llm, _ = self.saving([["woodturning"], ["woodturning"]])
        first = s.new_listing("A")
        s.agent_message("A", "A lathe to share", first)
        s.delete_listing("A", first)
        self.assertEqual(self.told(s), [])
        again = s.new_listing("A")
        s.agent_message("A", "A lathe to share", again)  # not a removal: said again, it is gathered again
        self.assertEqual(self.told(s), ["woodturning"])
        s.edit_info("A", "me:skills and interests", SHOWN, ["woodturning"])
        s.delete_listing("A", again)
        self.assertEqual(self.told(s), ["woodturning"])

    def test_a_model_agent_carries_only_what_bears_on_the_listing_and_never_mentions_the_rest(self):
        said = profile_so_far({"your_info": "Their info so far:\n- Skills and interests: origami (shown)"}).lower()
        for words in ("only what bears on what this listing is for", "unrelated to this request stays off",
                      "your reply never mentions it", "only when this save puts it there"):
            self.assertIn(words, said)
        from belong.agent_llm import UPDATE_LISTING_TOOL
        about = UPDATE_LISTING_TOOL["input_schema"]["properties"]["about_me"]["description"]
        self.assertIn("never what they are looking for or want to learn", about)
