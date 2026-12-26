"""The Concierge (the web app's one chat with the person's main agent; DemoSession.main_message with a context,
main_agent.context, suggest_ask; SPEC §2, §6.2): every message carries what is open (their profile, a new listing, one of
their listings, or nothing); another person's listing is refused; the model is told it; the rule-based agent routes by
it; every chat entry is numbered beside the chats (chat_seq) so the web app can merge one log; a listing agent's reply
to a relayed turn is marked "via": "main"; and "Start a listing" on a suggestion asks first, in fixed words, a yes
starting it and a no letting it go. Stub agents only: no network."""
from __future__ import annotations

import unittest
from unittest import mock

from belong import main_agent
from belong.demo import DemoError, DemoSession
from tests.test_main_agent import MainStub
from tests.test_opportunities import CITY, WANTED, live, session as opp_session, tell
from tests.helpers import born


def people(agent=None) -> DemoSession:
    s = DemoSession(seed=7, agent=agent, people=30)
    s.run_inline = True
    s.verify("A", "Aino", born(36), "woman")
    s.verify("B", "Tomas", born(36), "man")
    for slot in ("A", "B"):
        s.slots[slot].greeted = False  # past the first sign-in's greeting
    return s


class Context(unittest.TestCase):
    def test_each_turn_keeps_what_it_was_about_and_when_on_their_own_phone(self):
        # Their phone sets subjects apart and can show one subject's history alone: each message and its reply keep
        # what was open (their profile, a new listing, one of their listings, nothing) and the time.
        s = people(MainStub())
        lid = s.new_listing("A")
        for ctx in ("me", "new", lid, None):
            s.main_message("A", "hello", ctx)
        chat = s.phone_state("A")["main_chat"]
        turns = [m for m in chat if m.get("from") == "me"]
        self.assertEqual([m["about"] for m in turns], ["me", "new", lid, None])
        for m in turns:
            reply = chat[chat.index(m) + 1]
            self.assertEqual((reply["from"], reply["about"]), ("agent", m["about"]))
            self.assertTrue(m["at"].endswith("+00:00") and reply["at"] >= m["at"])

    def test_the_context_reaches_the_model(self):
        stub = MainStub()
        s = people(stub)
        lid = s.new_listing("A")
        s.main_message("A", "hello", "me")
        s.main_message("A", "hello", "new")
        s.main_message("A", "hello", lid)
        s.main_message("A", "hello")
        lines = [next(l for l in c.splitlines() if l.startswith("They are looking at")) for c in stub.contexts]
        self.assertEqual(lines[:2], ["They are looking at: their profile.",
                                     "They are looking at: a new listing they are describing."])
        self.assertTrue(lines[2].startswith(f"They are looking at: listing id {lid} ("))
        self.assertEqual(lines[3], "They are looking at: nothing in particular.")
        self.assertIn("they mean the one they're looking at", main_agent.MAIN_SYSTEM)

    def test_another_persons_listing_or_anything_else_is_refused(self):
        s = people(MainStub())
        theirs = s.new_listing("B")
        for bad in (theirs, "nothing", 7, {"id": theirs}):
            with self.assertRaises(DemoError):
                s.main_message("A", "hello", bad)
        self.assertEqual([m["from"] for m in s.phone_state("A")["main_chat"]].count("me"), 0)  # nothing was taken in


class RulesAgentRoutes(unittest.TestCase):
    def test_their_profile_goes_to_your_infos_rules(self):
        s = people()
        s.main_message("A", "I live in Tallinn, Estonia.", "me")
        self.assertIn("Tallinn", repr(s.phone_state("A")["info"]))
        self.assertEqual(s.slots["A"].listings, [])  # no listing started
        self.assertTrue(s.phone_state("A")["main_chat"][-1]["text"].startswith("Thanks. I've added to your info"))

    def test_a_listing_goes_to_its_own_agent_and_its_reply_is_marked(self):
        s = people()
        lid = s.new_listing("A")
        s.main_message("A", "Looking for someone to practise fencing with in Tallinn", lid)
        mine = s.slots["A"].listing(lid)
        self.assertEqual(len(s.slots["A"].listings), 1)  # the same listing, no new one
        relayed = [m for m in mine.chat if m.get("from") == "main"]
        self.assertEqual(len(relayed), 1)
        after = mine.chat[mine.chat.index(relayed[0]) + 1:]
        self.assertTrue(after and all(m.get("via") == "main" for m in after if m.get("from") == "agent"))
        said = " ".join(m["text"] for m in after if m.get("from") == "agent")  # every line of its reply, in order
        self.assertEqual(s.phone_state("A")["main_chat"][-1]["text"], main_agent.listing_reply(None, said))

    def test_every_line_the_listing_agent_said_this_turn_is_passed_on(self):
        # A listing's agent can answer one turn in several lines (what it understood, then each thing it still needs to
        # ask); the rule-based Concierge passes on all of them, in order, not only the last, whichever way it went there.
        for message in ("Hoping to find a long-term relationship", "Someone to restore old clocks with"):
            for context in ("new", "listing"):
                with self.subTest(message=message, context=context):
                    s = people()
                    lid = s.new_listing("A") if context == "listing" else "new"
                    s.main_message("A", message, lid)
                    mine = s.slots["A"].listings[-1]
                    turn = mine.chat[max(n for n, m in enumerate(mine.chat) if m.get("from") == "main") + 1:]
                    lines = [m["text"] for m in turn if m.get("from") == "agent"]
                    self.assertGreater(len(lines), 1)  # the case this test is about
                    said = s.phone_state("A")["main_chat"][-1]["text"]
                    at = [said.find(" ".join(line.split())) for line in lines]
                    self.assertNotIn(-1, at, said)
                    self.assertEqual(at, sorted(at))

    def test_a_new_listing_or_nothing_starts_one(self):
        for context in ("new", None):
            with self.subTest(context=context):
                s = people()
                s.main_message("A", "Looking for someone to practise fencing with in Tallinn", context)
                self.assertEqual(len(s.slots["A"].listings), 1)
                self.assertIn("I've started a draft listing", s.phone_state("A")["main_chat"][-1]["text"])

    def test_an_answer_goes_to_the_draft_the_chat_is_about_and_a_new_request_starts_its_own(self):
        s = people()
        s.main_message("A", "Looking for someone to practise fencing with")
        first = s.slots["A"].listings[0].id
        for answer in ("Tallinn, Estonia", "weekday evenings"):
            s.main_message("A", answer)
            self.assertEqual([l.id for l in s.slots["A"].listings], [first])
            self.assertEqual(s.phone_state("A")["main_chat"][-1]["listings"], [first])
        for n, request in enumerate(("I'm also looking for someone to teach me piano", "I need a flatmate",
                                      "Find me a plumber", "Can you find a dog walker?"), 2):
            s.main_message("A", request)
            self.assertEqual(len(s.slots["A"].listings), n)

    def test_a_request_after_a_draft_that_asks_for_nothing_yet_is_that_drafts(self):
        s = people()
        for text in ("Hello there", "Looking for someone to practise fencing with", "Tallinn, Estonia"):
            s.main_message("A", text)
            self.assertEqual(len(s.slots["A"].listings), 1)

    def test_remove_the_rule_and_an_answer_starts_a_second_draft(self):
        with mock.patch.object(DemoSession, "_answers_draft", lambda *a: False):
            s = people()
            s.main_message("A", "Looking for someone to practise fencing with")
            s.main_message("A", "Tallinn, Estonia")
        self.assertEqual(len(s.slots["A"].listings), 2)

    def test_with_nothing_the_chat_is_about_a_message_still_starts_a_listing(self):
        s = people()
        s.main_message("A", "Looking for someone to practise fencing with")
        s.main_message("A", "show my listings")  # the chat moved on to something else
        s.main_message("A", "Tallinn, Estonia")
        self.assertEqual(len(s.slots["A"].listings), 2)

    def test_what_is_open_wins_over_the_greeting(self):
        """Right after the first sign-in's greeting (which asks about them), a message with a new listing or one of their
        listings open is about that, not their info; with nothing open it still answers the greeting."""
        s = people()
        s.slots["A"].greeted = True
        s.main_message("A", "Looking for someone to practise fencing with in Tallinn", "new")
        self.assertEqual(len(s.slots["A"].listings), 1)
        self.assertIn("I've started a draft listing", s.phone_state("A")["main_chat"][-1]["text"])
        s.slots["B"].greeted = True
        s.main_message("B", "I live in Tallinn, Estonia.")
        self.assertEqual(s.slots["B"].listings, [])
        self.assertIn("Tallinn", repr(s.phone_state("B")["info"]))
        # A request answers the greeting too: it starts their listing, never a line about them in their info.
        s = people()
        s.slots["A"].greeted = True
        s.main_message("A", "Looking for someone to practise fencing with in Tallinn")
        self.assertEqual((len(s.slots["A"].listings), s.phone_state("A")["info"]), (1, []))
        # The web app's first question on an empty account is what they're looking for: their answer starts a listing.
        s = people()
        s.slots["A"].greeted = True
        s.app_opened("A")
        s.main_message("A", "Looking for someone to practise fencing with in Tallinn")
        self.assertEqual(len(s.slots["A"].listings), 1)


class OneLog(unittest.TestCase):
    def test_every_entry_is_numbered_in_order_across_the_chats(self):
        s = people()
        lid = s.new_listing("A")
        s.main_message("A", "I live in Tallinn.", "me")
        s.info_message("A", "I speak Estonian.")
        s.main_message("A", "Looking for a fencing partner", lid)
        s.agent_message("A", "On weekday evenings", lid)
        view = s.phone_state("A")
        seq = view["chat_seq"]
        self.assertEqual(len(seq["main"]), len(view["main_chat"]))
        self.assertEqual(len(seq["info"]), len(view["info_chat"]))
        self.assertEqual(len(seq["listings"][lid]), len(next(l for l in view["listings"] if l["id"] == lid)["chat"]))
        every = seq["main"] + seq["info"] + seq["listings"][lid]
        self.assertEqual(len(set(every)), len(every))  # no two the same
        for chat in (seq["main"], seq["info"], seq["listings"][lid]):
            self.assertEqual(chat, sorted(chat))
        # The order things were said: the listing's own turn came after the Concierge's last reply.
        self.assertGreater(seq["listings"][lid][-1], seq["main"][-1])
        self.assertFalse(any("seq" in m for m in view["main_chat"]))  # the entries themselves stay as they were
        self.assertEqual(s.phone_state("A")["chat_seq"], seq)  # stable across reads


class SuggestionAsksFirst(unittest.TestCase):
    def ready(self):
        s = opp_session()
        live(s)
        tell(s)
        s.slots["A"].greeted = False
        self.assertEqual(s.phone_state("A")["suggestion"], {"seeking": WANTED, "city": CITY})
        return s

    def test_it_asks_in_fixed_words_from_the_suggestion_alone(self):
        s = self.ready()
        s.suggest_ask("A")
        view = s.phone_state("A")
        last = view["main_chat"][-1]
        self.assertEqual({k: last[k] for k in ("from", "text")}, {"from": "agent", "text": f"Would you like a listing for {WANTED} in {CITY}?"})
        self.assertEqual(last["about"], "suggest")   # kept with its subject (the phone sets subjects apart)
        self.assertEqual(set(last) - {"from", "text"}, {"about", "at"})
        self.assertEqual(view["offered_suggestion"], {"seeking": WANTED, "city": CITY})
        self.assertEqual(len(s.slots["A"].listings), 1)  # nothing started by asking

    def test_a_yes_starts_it(self):
        s = self.ready()
        s.suggest_ask("A")
        s.main_message("A", "Yes please")
        listings = s.slots["A"].listings
        self.assertEqual(len(listings), 2)
        offering = next(r for r in listings[-1].draft["fields"] if r["key"] == "offering")
        self.assertEqual(offering["value"], WANTED)
        self.assertEqual(s.phone_state("A")["main_chat"][-1]["text"], main_agent.OFFER_YES)
        self.assertIsNone(s.phone_state("A")["offered_suggestion"])

    def test_a_no_starts_nothing(self):
        s = self.ready()
        s.suggest_ask("A")
        s.main_message("A", "No thanks")
        self.assertEqual(len(s.slots["A"].listings), 1)
        self.assertEqual(s.phone_state("A")["main_chat"][-1]["text"], main_agent.OFFER_NO)
        self.assertIsNone(s.phone_state("A")["offered_suggestion"])

    def test_the_model_starts_it_only_while_it_was_asked(self):
        s = self.ready()
        s.llm = MainStub([("start_suggestion", {})])
        s.main_message("A", "start it")
        self.assertEqual(len(s.slots["A"].listings), 1)  # never asked: refused
        s.suggest_ask("A")
        s.main_message("A", "yes, go ahead")
        self.assertEqual(len(s.slots["A"].listings), 2)
        self.assertIn("You asked them whether they'd like a listing", s.llm.contexts[-1])

    def test_any_other_answer_lets_it_go_so_a_later_yes_starts_nothing(self):
        # The offer holds for the one turn right after it was asked: whatever that turn is about, a later yes (meant for
        # something else) never starts it.
        s = self.ready()
        s.llm = None  # the rule-based agent
        lid = s.slots["A"].listings[0].id
        s.suggest_ask("A")
        s.main_message("A", "Something else first", lid)
        self.assertIsNone(s.phone_state("A")["offered_suggestion"])
        s.main_message("A", "Yes", lid)
        self.assertEqual(len(s.slots["A"].listings), 1)
        self.assertNotEqual(s.phone_state("A")["main_chat"][-1]["text"], main_agent.OFFER_YES)

    def test_a_model_turn_that_starts_nothing_lets_it_go(self):
        s = self.ready()
        s.llm = MainStub([])
        s.suggest_ask("A")
        s.main_message("A", "no thanks")
        self.assertIsNone(s.phone_state("A")["offered_suggestion"])
        s.llm = MainStub([("start_suggestion", {})])
        s.main_message("A", "yes")
        self.assertEqual(len(s.slots["A"].listings), 1)  # no longer asked: refused
        self.assertNotIn("You asked them whether they'd like a listing", s.llm.contexts[-1])

    def test_no_suggestion_no_question(self):
        s = people()
        with self.assertRaises(DemoError):
            s.suggest_ask("A")


if __name__ == "__main__":
    unittest.main()
