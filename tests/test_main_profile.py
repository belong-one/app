"""The main profile is the person's info (your_info.py, SPEC §6.1; TRUST.md #46): a new listing's profile is filled from
it (a model agent is given all of it and puts on what fits, with each item's shown or hidden choice; the rules agent
takes where they are), and editing a listing's profile changes only that listing, never the main profile or another
listing. Examples here are unrelated to the tour's. No network."""
from __future__ import annotations

import unittest

from belong import agent, main_agent
from belong.agent_llm import build_draft, profile_so_far
from belong.demo import DemoError, DemoSession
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



class WhatAListingChatHeard(unittest.TestCase):
    """What the person tells one listing's agent about themselves (its about_me) is never added to their info by itself
    (the owner's decision, 2026-12-05; it replaced the automatic add these tests asserted before): it stays with that
    listing and is suggested on their own profile, shown or hidden as the agent saved it, until they add it with one
    tap or dismiss it. A dismissed value isn't suggested again; a deleted listing's suggestions go with it; carry-over to
    a new listing uses only their info (DemoSession._info_pending, accept_info_suggestion, dismiss_info_suggestion;
    TRUST.md #46). A model agent is told to carry only what bears on the new listing and to never mention the rest."""

    @staticmethod
    def saving(about_by_turn, hidden_by_turn=None):
        seen = []
        hidden_by_turn = list(hidden_by_turn or [])

        class Agent:
            def respond(self, conversation, text, name, band, current, **kw):
                seen.append(current)
                about = about_by_turn.pop(0)
                hidden = hidden_by_turn.pop(0) if hidden_by_turn else []
                draft, _, _ = build_draft({"kind": "other", "intent_text": "A partner in Tallinn.", "exactness": 0.6,
                                           "suggestions": [], "details": [], "about_me": about,
                                           "about_me_hidden": hidden,
                                           "fields": [{"key": "city", "values": ["Tallinn"], "visibility": "shown"},
                                                      {"key": "seeking", "values": ["a partner"], "visibility": "shown"},
                                                      {"key": "offering", "values": ["a partner"],
                                                       "visibility": "shown"}]}, name, band)
                return "Here it is.", draft
        return Agent(), seen

    @staticmethod
    def told(s):
        return [v for r in s.phone_state("A")["info"] if r["key"] == "me:skills and interests" for v in r["values"]]

    @staticmethod
    def suggested(s):
        return {x["value"]: x["visibility"] for x in s.phone_state("A")["info_suggested"]}

    def session(self, about, hidden=None):
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Aino", born(36), "woman")
        s.llm, seen = self.saving(about, hidden)
        return s, seen

    def test_a_listing_chat_fact_is_suggested_never_added_and_its_reply_says_so(self):
        s, _ = self.session([["repairs clocks"]])
        lid = s.new_listing("A")
        s.agent_message("A", "Someone to share a workshop with. I repair clocks.", lid)
        self.assertEqual(self.told(s), [])  # not in their info
        self.assertEqual(self.suggested(s), {"repairs clocks": SHOWN})
        x = s.phone_state("A")["info_suggested"][0]
        self.assertEqual((x["key"], x["listing"]), ("me:skills and interests", lid))
        said = s.slots["A"].listing(lid).chat[-1]["text"]
        # Named as the page it is on, never "your profile", which in this chat is the listing's own.
        self.assertIn("I've suggested adding repairs clocks to Your info. You can add or dismiss each suggestion there.",
                      said)
        self.assertNotIn("profile", said[said.index("I've suggested"):])

    def test_a_reply_says_it_suggested_only_when_it_did(self):
        s, _ = self.session([[], ["origami"], ["origami"]])
        lid = s.new_listing("A")
        s.agent_message("A", "Someone to fold paper with", lid)
        self.assertNotIn("suggested", s.slots["A"].listing(lid).chat[-1]["text"])
        s.agent_message("A", "I fold origami", lid)
        self.assertIn("suggested adding origami", s.slots["A"].listing(lid).chat[-1]["text"])
        s.agent_message("A", "Still origami", lid)  # nothing new suggested: nothing said
        self.assertNotIn("suggested", s.slots["A"].listing(lid).chat[-1]["text"])

    def test_accepting_adds_it_as_theirs_and_dismissing_lets_it_go_for_good(self):
        s, _ = self.session([["birdwatching", "speaks Tagalog"], ["speaks Tagalog"]])
        first = s.new_listing("A")
        s.agent_message("A", "A birding partner", first)
        s.accept_info_suggestion("A", "me:skills and interests", "birdwatching")
        self.assertEqual(self.told(s), ["birdwatching"])
        self.assertEqual(self.suggested(s), {"speaks Tagalog": SHOWN})
        s.dismiss_info_suggestion("A", "me:skills and interests", "speaks Tagalog")
        self.assertEqual(self.suggested(s), {})
        second = s.new_listing("A")
        s.agent_message("A", "A language exchange", second)  # said again, in another listing: not suggested again
        self.assertEqual(self.suggested(s), {})
        self.assertNotIn("suggested", s.slots["A"].listing(second).chat[-1]["text"])
        with self.assertRaises(DemoError):
            s.accept_info_suggestion("A", "me:skills and interests", "speaks Tagalog")
        s.delete_listing("A", first)  # what they added is theirs: it stays
        self.assertEqual(self.told(s), ["birdwatching"])

    def test_a_deleted_listings_suggestions_go_with_it_and_carry_over_ignores_them(self):
        s, seen = self.session([["falconry"], ["beekeeping"], []])
        gone = s.new_listing("A")
        s.agent_message("A", "Someone to fly hawks with", gone)
        stays = s.new_listing("A")
        s.agent_message("A", "A beekeeping mentor", stays)
        self.assertEqual(set(self.suggested(s)), {"falconry", "beekeeping"})
        s.agent_message("A", "A sculpting class", s.new_listing("A"))
        self.assertNotIn("falconry", str(seen[-1]))  # pending: never handed to a new listing's agent
        self.assertNotIn("beekeeping", str(seen[-1]))
        s.delete_listing("A", gone)
        self.assertEqual(set(self.suggested(s)), {"beekeeping"})
        self.assertNotIn("falconry", str(s.phone_state("A")))

    def test_a_hidden_one_stays_hidden_and_goes_nowhere_else(self):
        s, _ = self.session([[]], [["sings in a choir"]])
        lid = s.new_listing("A")
        s.agent_message("A", "A choir partner. Keep it hidden that I sing in a choir.", lid)
        self.assertEqual(self.suggested(s), {"sings in a choir": HIDDEN})
        self.assertNotIn("sings in a choir", str(s.slots["A"].listing(lid).draft))  # never on the listing by this
        self.assertNotIn("sings in a choir", str(s.events))  # nor the presenter's log
        self.assertNotIn("sings in a choir", str(s.phone_state("B")))
        s.accept_info_suggestion("A", "me:skills and interests", "sings in a choir")
        row = next(r for r in s.phone_state("A")["info"] if r["key"] == "me:skills and interests")
        self.assertEqual((row["values"], row["visibility"]), (["sings in a choir"], HIDDEN))

    def test_a_model_agent_carries_only_what_bears_on_the_listing_and_never_mentions_the_rest(self):
        said = profile_so_far({"your_info": "Their info so far:\n- Skills and interests: origami (shown)"}).lower()
        for words in ("only what bears on what this listing is for", "unrelated to this request stays off",
                      "your reply never mentions it", "only when this save puts it there"):
            self.assertIn(words, said)
        from belong.agent_llm import UPDATE_LISTING_TOOL
        about = UPDATE_LISTING_TOOL["input_schema"]["properties"]["about_me"]["description"]
        self.assertIn("never what they are looking for or want to learn", about)


class OnlyWhatBearsOnTheNewListing(unittest.TestCase):
    """A detail from a deleted listing never reaches a new, unrelated listing: not its agent, not the main agent's
    context it replies from, not what the listing's turn hands back to it. A fact of Your info that bears on a new
    listing still reaches its agent, which is told to say so when it puts it on. And the main agent still sends details
    to the listing the chat is about, never to a deleted one (TRUST.md #46, #50). Stub clients only."""

    class Stub:
        """A model agent for both chats: a listing's turn saves through build_draft with the next scripted about_me
        (and what it was handed in its reply, so anything carried would show); a main turn runs its scripted calls."""

        def __init__(self, about_by_turn, calls=()):
            self.about, self.calls = list(about_by_turn), list(calls)
            self.currents, self.contexts, self.results, self.texts = [], [], [], []
            self.conversations = []

        def respond(self, conversation, text, name, band, current, **kw):
            self.currents.append(current or {})
            self.texts.append(text)
            about = self.about.pop(0) if self.about else []
            draft, _, _ = build_draft({"kind": "other", "intent_text": "A partner in Tallinn.", "exactness": 0.6,
                                       "suggestions": [], "details": [], "about_me": about,
                                       "fields": [{"key": "city", "values": ["Tallinn"], "visibility": "shown"},
                                                  {"key": "seeking", "values": ["a partner"], "visibility": "shown"},
                                                  {"key": "offering", "values": ["a partner"],
                                                   "visibility": "shown"}]}, name, band)
            return "Here it is. " + str((current or {}).get("your_info", "")), draft

        def main_respond(self, conversation, user_text, first_name, context, run):
            # Keeps its record of the chat as the model agents do: their message, each call and its result, its reply.
            self.contexts.append(context)
            self.conversations.append([dict(m) for m in conversation])
            conversation.append({"role": "user", "content": user_text})
            self.results = [run(name, args) for name, args in self.calls]
            for (name, args), (_, result) in zip(self.calls, self.results):
                conversation.append({"role": "assistant", "content": "", "tool_calls": [{"name": name, "args": args}]})
                conversation.append({"role": "tool", "content": result})
            conversation.append({"role": "assistant", "content": "All done."})
            return "All done."

    def session(self, stub):
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Aino", born(36), "woman")
        s.llm = stub
        return s

    def test_a_gone_listings_fact_never_reaches_a_new_listings_agent_or_its_reply(self):
        stub = self.Stub([["restores vintage motorbikes"]])
        s = self.session(stub)
        gone = s.new_listing("A")
        s.agent_message("A", "Someone to restore old motorbikes with", gone)
        self.assertIn("restores vintage motorbikes", str(s.phone_state("A")["info_suggested"]))  # suggested only
        self.assertNotIn("restores vintage motorbikes", str(s.phone_state("A")["info"]))
        s.delete_listing("A", gone)
        stub.calls = [("create_listing", {"request": "a partner to play go with in Tallinn"})]
        s.main_message("A", "Find me someone to play go with in Tallinn")
        new = s.slots["A"].listings[-1]
        self.assertNotEqual(new.id, gone)
        self.assertNotIn("motorbike", str(stub.currents[-1]))  # the new listing's agent is never handed it
        self.assertNotIn("motorbike", stub.contexts[-1])  # nor the main agent, which writes the reply
        self.assertNotIn("motorbike", str(stub.results))  # nor what the listing's turn hands back to it
        self.assertNotIn("motorbike", str(new.draft))
        self.assertNotIn("motorbike", str(s.phone_state("A")))

    def test_a_deleted_listings_turns_leave_the_main_agents_record_and_a_live_ones_stay(self):
        stub = self.Stub([[], [], []], [("create_listing", {"request": "someone to restore old motorbikes with in Tallinn"})])
        s = self.session(stub)
        s.main_message("A", "Find me someone to restore old motorbikes with in Tallinn")
        gone = s.slots["A"].listings[-1].id
        stub.calls = [("create_listing", {"request": "a partner to play go with in Tallinn"})]
        s.main_message("A", "Find me someone to play go with in Tallinn")
        kept = s.slots["A"].listings[-1].id
        stub.calls = []
        s.main_message("A", "Thanks")
        self.assertIn("motorbike", str(stub.conversations[-1]))  # still theirs: still in the record
        s.delete_listing("A", gone)
        stub.calls = [("create_listing", {"request": "a partner for long walks in Tallinn"})]
        s.main_message("A", "And someone for long walks in Tallinn")
        record = str(stub.conversations[-1])
        self.assertNotIn("motorbike", record)  # what the deleted listing was for never goes back to the model
        self.assertNotIn(gone, record)
        self.assertIn("play go", record)  # a listing still theirs keeps its turns, and so does a turn on nothing
        self.assertIn(kept, record)
        self.assertIn("Thanks", record)
        new = s.slots["A"].listings[-1]
        self.assertNotIn("motorbike", str(stub.currents[-1]))
        self.assertNotIn("motorbike", stub.contexts[-1])
        self.assertNotIn("motorbike", str(new.draft))
        self.assertIn("isn't among their listings below was deleted", main_agent.MAIN_SYSTEM)

    def test_a_fact_that_bears_on_a_new_listing_still_reaches_its_agent(self):
        stub = self.Stub([[]])
        s = self.session(stub)
        # theirs, as Your info's own chat and the main agent's update_info save it
        s._apply_info(s.slots["A"], [{"key": "me:skills and interests", "value": ["letterpress printing"],
                                      "visibility": SHOWN}], [])
        s.edit_info("A", "city", SHOWN, ["Tartu"])
        lid = s.new_listing("A")
        s.agent_message("A", "A print studio to share", lid)
        handed = stub.currents[-1]["your_info"]
        self.assertIn("letterpress printing", handed)  # still there for a listing it bears on
        self.assertIn("Tartu", handed)
        said = profile_so_far(stub.currents[-1]).lower()
        self.assertIn("when it does, say so", said)  # and the person is told when it goes on

    def test_the_main_agent_still_sends_details_to_the_listing_the_chat_is_about_never_a_deleted_one(self):
        stub = self.Stub([], [("create_listing", {"request": "a partner to play go with in Tallinn"})])
        s = self.session(stub)
        s.main_message("A", "Find me someone to play go with in Tallinn")
        lid = s.slots["A"].listings[-1].id
        stub.calls = [("update_info", {"items": [{"name": "languages", "values": ["estonian"], "hidden": False}],
                                       "remove": [], "general": False})]
        s.main_message("A", "I speak Estonian")
        self.assertIn(f"This chat is about: listing id {lid}", stub.contexts[-1])
        self.assertEqual(stub.texts[-1], "I speak Estonian")  # that listing's own agent got it
        s.main_message("A", "I speak Estonian")  # its last reply passed a message to it: still the subject
        s.delete_listing("A", lid)
        sent = len(stub.texts)
        s.main_message("A", "I speak Estonian")
        self.assertNotIn("This chat is about", stub.contexts[-1])  # a deleted listing is never the subject
        self.assertEqual(len(stub.texts), sent)  # and nothing went to it


if __name__ == "__main__":
    unittest.main()
