"""The main agent's follow-ups (SPEC §6.2, TRUST.md #51 to #54): the first sign-in, the dot on its icon, its one question
before opportunities are on, the person's own opportunity scope and their display preferences.

1. Right after the first sign-in the phone opens the main agent, which greets them and asks about them; what they answer
   goes to Your info by its own rules (update_info, or your_info.items_from_rules without a model).
2. Its icon in the top bar shows the tabs' pure red dot while it has a message they haven't seen.
3. The Opportunities section isn't on the Belong tab until they say yes. The agent asks once per category, from a word
   of their own shown info and their own place, "many" only when the Warden's Demand backs it, through the Warden's own
   check (exit_opportunity_ask) and the leak audit (A11); working out whether to ask shows and counts no card.
4. Their own scope: structured filters, applied strictly in code before a card is made, each reading only what the other
   listing shows.
5. Display preferences: a fixed set, stored per account, the usual layout the default.
Stub agents only: no network."""
from __future__ import annotations

import json
import re
import unittest
from dataclasses import replace

from belong import main_agent, preferences
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.schema import FIELD_REGISTRY, HIDDEN, K_CROWD, SHOWN, Field, Listing, Person
from tests.test_accounts import by_text, session as account_session
from tests.test_demo import _Page
from tests.test_main_agent import MainStub, answer_greeting, two_people
from tests.test_opportunities import WANTED, f, live, seed, session, tell
from tests.helpers import born


def asked_session(wanters=K_CROWD + 2, extra=(), **kw) -> DemoSession:
    """Ines in Ghent with bookbinding in her info and a live listing; `wanters` people near her look for a bookbinding
    teacher. She has answered the greeting, so the agent may ask."""
    s = session(wanters=wanters, **kw)
    answer_greeting(s, text="I live in Ghent, Belgium.")
    tell(s)
    live(s)
    s.phone_state("A")  # a check-in from their phone
    return s


def asks(s, slot="A") -> list:
    return [m for m in s.phone_state(slot)["main_chat"] if "We noticed" in m["text"]]


def counted(s, person="demoA") -> tuple:
    """(cards counted as shown to this person today, introductions counted against every other listing today)."""
    w = s.warden
    return len(w._opportunities_today(person)), sum(w._approaches_today(l.person_id) for l in s.board.listings()
                                                    if l.owner != person)


class FirstSignIn(unittest.TestCase):
    def test_the_first_sign_in_greets_them_and_asks_about_them(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Ines", born(34), "woman")
        p = s.phone_state("A")
        self.assertEqual(p["main_chat"], [{"from": "agent", "text": main_agent.greeting("Ines"), "greeting": True}])
        self.assertTrue(p["greeted"])
        for words in ("where you live", "what you do", "hobbies", "skills", "languages",
                      "as much or as little as you want to share", "Your info, which only you can see"):
            self.assertIn(words, p["main_chat"][0]["text"])
        s.verify("A", "Ines", born(34), "woman")  # signing in again doesn't greet again
        self.assertEqual(len(s.phone_state("A")["main_chat"]), 1)

    def test_the_greetings_promise_a_tap_only_where_the_code_waits_for_one(self):
        """Both openings say what reaches another person waits for their tap, and name the one tool that acts at once
        (send_message, outside main_agent.REACHES_OTHERS): never a tap promised for a message that sends when asked."""
        at_once = {t["name"] for t in main_agent.MAIN_TOOLS} - main_agent.REACHES_OTHERS
        self.assertIn("send_message", at_once)
        for words in (main_agent.MAIN_CHAT_START, main_agent.greeting("Ines"), main_agent.greeting("")):
            self.assertIn("waits here for your tap", words)
            self.assertIn("except a message to someone you're connected with, which I send when you ask", words)

    def test_signing_up_through_a_door_greets_them_the_same_way(self):
        """An unverified account, opened through the door, gets the same first greeting as one opened through the ID
        check, once."""
        s = account_session()
        by_text(s, "A", name="Ines")
        by_text(s, "B", number="+44 7700 900456", name="Mads", age=51, gender="man")
        for slot, name in (("A", "Ines"), ("B", "Mads")):
            p = s.phone_state(slot)
            self.assertEqual(p["main_chat"], [{"from": "agent", "text": main_agent.greeting(name), "greeting": True}])
            self.assertTrue(p["greeted"])

    def test_without_a_model_what_they_answer_goes_to_your_info_and_no_listing_starts(self):
        s = two_people(None)
        s.main_message("A", "I live in Osaka, Japan.")
        p = s.phone_state("A")
        self.assertEqual({r["key"]: r["values"] for r in p["info"]}, {"city": ["Osaka"], "country": ["Japan"]})
        self.assertEqual(s.slots["A"].listings, [])
        self.assertTrue(p["main_chat"][-1]["text"].startswith("Thanks. I've added to your info: "))
        self.assertFalse(p["greeted"])
        s.main_message("A", "Looking for someone to repair a vintage radio in Leuven")  # after that, a listing
        self.assertEqual(len(s.slots["A"].listings), 1)

    def test_a_model_continues_from_the_greeting_and_saves_with_update_info(self):
        stub = MainStub([("update_info", {"items": [{"name": "craft", "values": ["glass blowing"], "hidden": False}],
                                          "remove": []})], words="Lovely, noted.")
        conversations = []
        stub.main_respond = (lambda orig: lambda conv, *a: (conversations.append(list(conv)), orig(conv, *a))[1])(
            stub.main_respond)
        s = two_people(stub)
        s.main_message("A", "I blow glass.")
        self.assertEqual(conversations[0][0], {"role": "assistant", "content": main_agent.greeting("Ines")})
        self.assertIn("You have just greeted them", stub.contexts[0])
        self.assertEqual({r["key"]: r["values"] for r in s.phone_state("A")["info"]}["me:craft"], ["glass blowing"])
        s.main_message("A", "Anything else?")
        self.assertNotIn("You have just greeted them", stub.contexts[1])


class TheQuestionBeforeOpportunities(unittest.TestCase):
    def test_it_asks_once_from_their_own_word_and_place_and_counts_no_card(self):
        s = asked_session()
        found = asks(s)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["text"], main_agent.ask_text("bookbinding", "Ghent", True))
        self.assertTrue(found[0]["ask"])
        self.assertEqual(s.phone_state("A")["asking"], "bookbinding")
        self.assertEqual(counted(s), (0, 0))  # nothing shown, nothing counted against anyone's limit
        self.assertEqual(s.phone_state("A")["opportunities"], [])
        for _ in range(3):
            s.phone_state("A")
        self.assertEqual(len(asks(s)), 1)  # asked once
        report = s.room_state()["leak_report"]
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["asks"], 1)
        # Nothing about anyone in particular: no name, no count, nobody else's words.
        self.assertNotIn("Wren", found[0]["text"])
        self.assertNotIn(WANTED, found[0]["text"])
        self.assertNotRegex(found[0]["text"], r"\d")

    def test_a_listing_the_matchmaker_ai_approves_backs_the_question_whatever_its_words(self):
        """Which listings back the question is the Matchmaker AI's verdict alone: with no value of their info sharing a
        word with what those listings look for, the question still comes, worded with the fixed ASK_ANY (the word is
        only wording, never a gate), and a no is kept for it."""
        from belong.probe import agreeable_judge
        from belong.schema import ASK_ANY
        from tests.test_opportunities import InfoAgent
        s = DemoSession(seed=7, agent=InfoAgent([{"name": "craft", "values": ["paper conservation"], "hidden": False}]),
                        matchmaker=agreeable_judge)
        s.run_inline = True
        seed(s, K_CROWD + 2, "wr")
        s.clock.advance(days=1)
        s.verify("A", "Ines", born(34), "woman")
        answer_greeting(s, text="I live in Ghent, Belgium.")
        tell(s)
        live(s)
        s.phone_state("A")
        self.assertEqual([m["text"] for m in asks(s)], [main_agent.ask_text(ASK_ANY, "Ghent", True)])
        self.assertIn("We noticed something in your info", asks(s)[0]["text"])
        report = s.room_state()["leak_report"]
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["asks"], 1)
        s.answer_ask("A", False)
        self.assertIn("I won't ask about that again", s.phone_state("A")["main_chat"][-1]["text"])

    def test_many_only_when_the_wardens_demand_backs_it(self):
        s = asked_session(wanters=3)  # three people: a card would pass, but no crowd backs "many"
        self.assertEqual(asks(s)[0]["text"], main_agent.ask_text("bookbinding", "Ghent", False))
        self.assertIn("some people near Ghent", asks(s)[0]["text"])

    def test_yes_turns_them_on_and_only_then_are_cards_shown_and_counted(self):
        s = asked_session()
        s.answer_ask("A", True)
        p = s.phone_state("A")
        self.assertTrue(p["tab"]["opportunities"])
        self.assertEqual([m["text"] for m in p["main_chat"][-2:]], ["Yes, show me", main_agent.ASK_YES])
        self.assertFalse(any(m.get("ask") for m in p["main_chat"]))  # its buttons go
        self.assertIsNone(p["asking"])
        self.assertTrue(p["opportunities"])
        self.assertEqual(counted(s)[0], len(p["opportunities"]))

    def test_no_is_kept_and_that_category_is_never_asked_again(self):
        s = asked_session()
        s.answer_ask("A", False)
        p = s.phone_state("A")
        self.assertEqual(p["main_chat"][-1]["text"], main_agent.ask_no("bookbinding"))
        self.assertFalse(p["tab"]["opportunities"])
        s.clock.advance(days=1)
        s.phone_state("A")
        self.assertEqual(len(asks(s)), 1)
        with self.assertRaises(DemoError):
            s.answer_ask("A", True)  # nothing is waiting now
        s.set_tab("A", {"opportunities": True})  # they can always turn them on later
        self.assertTrue(s.phone_state("A")["opportunities"])

    def test_without_a_model_a_typed_yes_or_no_answers_it_and_starts_no_listing(self):
        for typed, on in (("yes", True), ("No thanks", False)):
            with self.subTest(typed=typed):
                s = asked_session()
                before = len(s.slots["A"].listings)
                s.main_message("A", typed)
                p = s.phone_state("A")
                self.assertEqual(len(s.slots["A"].listings), before)  # never a new listing from "yes"
                self.assertIsNone(p["asking"])
                self.assertEqual(p["tab"]["opportunities"], on)
                self.assertEqual(p["main_chat"][-1]["text"], main_agent.ASK_YES if on else main_agent.ask_no("bookbinding"))
                self.assertFalse(any(m.get("ask") for m in p["main_chat"]))  # its buttons go
                report = s.room_state()["leak_report"]
                self.assertTrue(report["ok"], report["findings"])

    def test_without_a_model_only_a_bare_answer_right_after_it_answers_it(self):
        """Words meant for something else never decide it: a request that only starts like yes or no, a yes typed to
        one of their listings, or a yes once another turn has passed."""
        def left_open(s):
            p = s.phone_state("A")
            self.assertIsNotNone(p["asking"])
            self.assertFalse(p["tab"]["opportunities"])
            self.assertEqual(s.slots["A"].declined, set())

        def rules_session():
            s = asked_session()
            s.llm = None  # no model agent at all: listings come from the rules too
            return s

        for typed in ("Please find me a tennis partner in Lisbon", "Sure, I want a running buddy",
                      "No, I want a chess partner"):
            with self.subTest(typed=typed):
                s = rules_session()
                before = len(s.slots["A"].listings)
                s.main_message("A", typed)
                left_open(s)
                self.assertEqual(len(s.slots["A"].listings), before + 1)  # a request: its listing, as without the question
        s = rules_session()
        lid = s.slots["A"].listings[0].id
        s.main_message("A", "yes", context=lid)
        left_open(s)
        s = rules_session()
        s.main_message("A", "Please find me a tennis partner in Lisbon")
        s.main_message("A", "yes")  # no longer the turn right after the question
        left_open(s)

    def test_the_model_answers_it_with_its_tool_and_any_scope_they_give(self):
        s = asked_session()
        stub = MainStub([("answer_opportunity_question", {"yes": True}),
                         ("set_opportunity_scope", {**preferences.empty_scope(), "age_bands": ["30-34"]})])
        s.llm = stub
        s.main_message("A", "Yes please, but only people in their early thirties")
        self.assertIn("You asked them whether they'd like opportunities (bookbinding)", stub.contexts[0])
        st = s.slots["A"]
        self.assertTrue(st.tab["opportunities"])
        self.assertEqual(st.scope["age_bands"], ["30-34"])
        self.assertEqual([ok for ok, _ in stub.results], [True, True])

    def test_never_while_greeting_while_on_or_without_a_live_listing(self):
        s = session()
        tell(s)
        live(s)
        self.assertEqual(asks(s), [])  # still answering the greeting
        answer_greeting(s, text="I live in Ghent, Belgium.")
        self.assertEqual(len(asks(s)), 1)
        s2 = session()
        answer_greeting(s2, text="I live in Ghent, Belgium.")
        tell(s2)
        self.assertEqual(asks(s2), [])  # no live listing of their own: the Warden would show them nothing
        s2.set_tab("A", {"opportunities": True})
        live(s2)
        self.assertEqual(asks(s2), [])  # already on

    def test_turning_them_on_in_settings_is_their_yes(self):
        s = asked_session()
        s.set_tab("A", {"opportunities": True})
        self.assertIsNone(s.phone_state("A")["asking"])
        self.assertFalse(any(m.get("ask") for m in s.phone_state("A")["main_chat"]))


    def test_the_place_it_names_is_where_the_people_behind_it_are(self):
        # Her info has two places; the only person looking is near the second. The question names that one, never a
        # place nobody behind it is near.
        s = session(wanters=0)
        answer_greeting(s, text="I live in Ghent, Belgium.")
        tell(s)
        live(s)
        s.phone_state("A")  # her info takes in her listing's place (nobody is looking yet: nothing to ask)
        seed(s, 1, "an", city="Liège")  # about 140 km from Ghent
        st = s.slots["A"]
        city = next(r for r in st.info if r["key"] == "city")
        city["values"].append("Liège")
        city["vis"]["liege"] = SHOWN  # keyed canonically
        st.info_rev += 1
        found = asks(s)
        self.assertEqual([m["text"] for m in found], [main_agent.ask_text("bookbinding", "Liège", False)])

    def test_turning_them_off_in_settings_ends_the_questions(self):
        s = asked_session()
        s.set_tab("A", {"opportunities": True})
        s.set_tab("A", {"opportunities": False})  # their own no, stronger than any one word's
        s.clock.advance(days=2)
        s.info_message("A", "I also restore old maps.")
        st = s.slots["A"]
        st.asked.clear()  # even a word never asked about
        st.info_rev += 1
        s.phone_state("A")
        self.assertEqual(len(asks(s)), 1)
        self.assertIsNone(s.phone_state("A")["asking"])


class TheWardensCheckOnTheQuestion(unittest.TestCase):
    def setUp(self):
        self.s = asked_session()
        st = self.s.slots["A"]
        # The listings a card about passed the Warden's own checks for her (nothing shown, nothing counted).
        self.person, self.backing = st.person, [b for (who, b) in self.s.warden._opportunity_checked if who == "demoA"]
        self.places = [("Ghent", "Belgium")]

    def ask(self, backing=None, places=None, words=("bookbinding",), keep_cap=False, **changes):
        if not keep_cap:
            self.s.warden._asks.clear()  # each rule on its own: the daily cap is tested by itself below
        return self.s.warden.exit_opportunity_ask(
            self.person, {"category": "bookbinding", "city": "Ghent", "country": "Belgium", "many": True, **changes},
            self.places if places is None else places, list(words), self.backing if backing is None else backing,
            self.s.board)

    def test_only_behind_cards_its_own_checks_passed_and_only_their_own_word_and_place(self):
        self.assertIsNotNone(self.ask(backing=self.backing[:1]))
        self.assertIsNone(self.ask(backing=["nobody"]))  # not on the board
        self.assertIsNone(self.ask(backing=["demoA-1"]))  # their own, never checked
        self.assertIsNone(self.ask(backing=self.backing[:1], words=("knitting",)))  # not a word of theirs
        self.assertIsNone(self.ask(backing=self.backing[:1], places=[("Bruges", "Belgium")]))
        self.assertIsNone(self.ask(backing=self.backing[:1], count=3))  # nothing rides along
        self.assertIsNone(self.ask(backing=self.backing[:1], category="call me on 0612345678"))

    def test_a_checked_card_backs_a_question_only_on_the_board_it_was_checked_on(self):
        """A person's or a badge's change moves the board but no listing's version: a card checked before it never
        backs a question after it (the candidate, the person's verification, badges or the crowd may differ now)."""
        b = self.backing[0]
        version = self.s.board.listing(b).version
        self.assertIsNotNone(self.ask(backing=[b]))
        self.s.board.set_person(self.s.board.person_of(self.person.id))  # a change to a person, no listing's
        self.assertEqual(self.s.board.listing(b).version, version)
        self.assertIsNone(self.ask(backing=[b]))
        self.assertEqual((self.s.warden.receipts[-1].check, self.s.warden.receipts[-1].result), ("ask_backed", "fail"))

    def test_only_a_place_every_listing_behind_it_is_near(self):
        self.places = [("Ghent", "Belgium"), ("Arlon", "Belgium")]
        self.assertIsNotNone(self.ask(backing=self.backing[:1], many=False))
        self.assertIsNone(self.ask(backing=self.backing[:1], city="Arlon", many=False))  # nobody behind it is near Arlon

    def test_many_only_when_the_demand_has_it_in_that_place(self):
        fresh = asked_session(wanters=3)
        st = fresh.slots["A"]
        backing = [b for (who, b) in fresh.warden._opportunity_checked if who == "demoA"][:1]
        args = (st.person, places := [("Ghent", "Belgium")], ["bookbinding"], backing, fresh.board)

        def ask(many):
            fresh.warden._asks.clear()
            return fresh.warden.exit_opportunity_ask(args[0], {"category": "bookbinding", "city": "Ghent",
                                                               "country": "Belgium", "many": many}, *args[1:])
        self.assertIsNone(ask(True))
        self.assertIsNotNone(ask(False))
        self.assertEqual(places, [("Ghent", "Belgium")])

    def test_at_most_one_question_a_day(self):
        self.assertIsNone(self.ask(backing=self.backing[:1], keep_cap=True))  # the session's own question was today
        self.s.clock.advance(days=1)
        self.assertIsNotNone(self.ask(backing=self.backing[:1], keep_cap=True))
        self.assertIsNone(self.ask(backing=self.backing[:1], keep_cap=True))

    def test_checking_a_card_shows_nothing_and_counts_nothing(self):
        self.assertEqual(counted(self.s), (0, 0))
        self.assertTrue(self.s.warden._opportunity_checked)
        self.assertFalse(self.s.warden._opportunity_views.get("demoA"))


class TheAuditOfTheQuestion(unittest.TestCase):
    def test_a_question_out_of_shape_not_theirs_or_with_an_unbacked_many_is_found(self):
        s = asked_session(wanters=3)
        s.answer_ask("A", False)
        honest = dict(s.outputs["asks"][0])

        def found(ask):
            return [x for x in leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, asks=[ask])["findings"]]
        self.assertEqual(found(honest), [])
        self.assertTrue(found({**honest, "many": True, "seeking": WANTED}))  # three people aren't a crowd
        self.assertTrue(found({**honest, "many": True, "seeking": None}))
        self.assertTrue(found({**honest, "category": "knitting"}))
        self.assertTrue(found({**honest, "city": "Bruges"}))
        self.assertTrue(found({**honest, "who": "Wren0"}))
        hidden = [{**i, "values": [{**v, "visibility": HIDDEN} for v in i["values"]]} if i["key"] == "me:craft" else i
                  for i in honest["info"]]
        self.assertTrue(found({**honest, "info": hidden}))  # a word their info hides is never said

    def test_a_question_backed_by_a_listing_for_verified_people_only_to_someone_not_verified_is_found(self):
        """A14 reads each listing behind the question, as it was when it was asked, against whether the person asked
        was verified then: by its own code, whatever the Warden's check did."""
        s = asked_session(wanters=3)
        s.answer_ask("A", False)
        honest = dict(s.outputs["asks"][0])
        self.assertTrue(honest["backing"])
        self.assertTrue(s.slots["A"].person.verified)  # the person asked here is verified

        def a14(ask, board=s.board):
            return [x for x in leak_report(board, [], [], [], [], set(), K_CROWD, 15, asks=[ask])["findings"]
                    if x["audit"] == "A14"]
        self.assertEqual(a14(honest), [])
        self.assertTrue(a14({**honest, "backing": []}))
        self.assertTrue(a14({**honest, "backing": [["nobody-1", 1]]}))
        self.assertTrue(a14({**honest, "asked_at": None}))
        # The same question to someone not verified, with a listing for verified people only behind it, is found.
        pid, version = honest["backing"][0]
        board = s.board
        listing = board.listing(pid)
        board.put(board.person(pid), replace(listing, version=listing.version + 1, verified_only=True))
        stated = replace(s.slots["A"].person, verified=False, door="sms")
        for lid in [l.id for l in s.slots["A"].listings if l.id in board]:
            board.put(stated, board.listing(lid))
        later = {**honest, "backing": [[pid, listing.version + 1]], "asked_at": board.changes}
        self.assertTrue(any("verified people only" in x["detail"] for x in a14(later)))
        self.assertEqual(a14({**later, "backing": [[pid, version]]}), [])  # the listing as it was: it took everyone


def two_wanted(s) -> tuple:
    """Two groups of people near Ines looking for a bookbinding teacher: women who show it, and men who hide it."""
    women = seed(s, 4, "wo", extra=(f("gender", "woman"),))
    men = seed(s, 4, "mh", extra=(f("gender", "man", HIDDEN),))
    return women, men


class TheirOwnScope(unittest.TestCase):
    def test_it_is_read_strictly_into_fixed_filters(self):
        scope, problems = preferences.scope_from_model({
            "include_categories": ["pottery", "x" * 99], "exclude_categories": ["call 0612345678"],
            "age_bands": ["30-34", "thirty"], "genders": ["Woman", "alien"], "formats": ["online", "by post"],
            "max_km": 10, "details": [{"name": "Level", "include": ["beginner"], "exclude": []}, {"name": ""}]})
        self.assertEqual(scope, {"include_categories": ["pottery"], "exclude_categories": [], "age_bands": ["30-34"],
                                 "genders": ["woman"], "formats": ["online"], "max_km": 10,
                                 "details": [{"name": "level", "include": ["beginner"], "exclude": []}]})
        self.assertEqual(len(problems), 6)
        self.assertEqual(preferences.scope_words(scope),
                         "Only pottery; ages 30-34; gender Female; online only; within 10 km; level: only beginner.")
        self.assertEqual(preferences.scope_from_model({"max_km": True})[1], ["a distance is a number of km from 1 to 1000"])

    def test_every_filter_reads_only_what_the_other_listing_shows(self):
        def listing(*fields):
            return Listing("x", "Looking for a teacher.", 0.5, (f("kind", "other"), f("seeking", WANTED), *fields),
                           "2026-10-01T09:00:00Z", owner_id="o")
        only_women = {**preferences.empty_scope(), "genders": ["woman"]}
        hides_woman, hides_man = listing(f("gender", "woman", HIDDEN)), listing(f("gender", "man", HIDDEN))
        self.assertEqual(preferences.keeps(only_women, hides_woman.shown()), preferences.keeps(only_women, hides_man.shown()))
        self.assertFalse(preferences.keeps(only_women, hides_woman.shown()))  # "only" keeps what is shown to say so
        self.assertTrue(preferences.keeps(only_women, listing(f("gender", "woman")).shown()))
        no_smokers = {**preferences.empty_scope(), "details": [{"name": "smoking", "include": [], "exclude": ["yes"]}]}
        smokes = Field("me:smoking", ("yes",), SHOWN, False, "same", (), False)
        self.assertFalse(preferences.keeps(no_smokers, listing(smokes).shown()))
        hidden = Field("me:smoking", ("yes",), HIDDEN, False, "same", (), False)
        self.assertTrue(preferences.keeps(no_smokers, listing(hidden).shown()))  # "not" drops only what is shown

    def test_categories_formats_ages_and_distance(self):
        shown = {"seeking": "a bookbinding teacher", "age_band": "30-34", "city": "Sintra", "country": "Portugal"}
        scope = lambda **kw: {**preferences.empty_scope(), **kw}
        home = [("Lisbon", "Portugal")]
        self.assertTrue(preferences.keeps(scope(include_categories=["bookbinding"]), shown))
        self.assertFalse(preferences.keeps(scope(include_categories=["calligraphy"]), shown))
        self.assertFalse(preferences.keeps(scope(exclude_categories=["teachers"]), shown))  # any form of the word
        self.assertFalse(preferences.keeps(scope(age_bands=["40-49"]), shown))
        self.assertFalse(preferences.keeps(scope(max_km=10), shown, home))  # Sintra is about 25 km away
        self.assertTrue(preferences.keeps(scope(max_km=30), shown, home))
        self.assertFalse(preferences.keeps(scope(max_km=30), {**shown, "city": "Atlantis"}, home))  # unknown: not kept
        self.assertTrue(preferences.keeps(scope(max_km=10), {**shown, "format": "Online"}, home))  # no meeting place
        self.assertFalse(preferences.keeps(scope(formats=["online"]), shown))  # no format shown: in person
        self.assertTrue(preferences.keeps(scope(formats=["online"]), {**shown, "format": "In person or online"}))

    def test_it_is_applied_before_a_card_is_made_so_a_listing_it_leaves_out_is_never_shown_or_counted(self):
        s = session(wanters=0)
        women, men = two_wanted(s)
        s.clock.advance(days=1)
        answer_greeting(s, text="I live in Ghent, Belgium.")
        tell(s)
        live(s)
        stub = MainStub([("set_opportunity_scope", {**preferences.empty_scope(), "genders": ["woman"]})])
        s.llm = stub
        s.main_message("A", "Only women, please")
        s.set_tab("A", {"opportunities": True})
        cards = s.phone_state("A")["opportunities"]
        self.assertEqual({c["view"]["fields"]["first_name"] for c in cards}, {f"Wren{i}" for i in range(4)})
        self.assertTrue(all(c["view"]["fields"]["gender"] == "woman" for c in cards))
        self.assertEqual(set(s.warden._opportunities_today("demoA")), set(women))
        self.assertTrue(all(s.warden._approaches_today(m) == 0 for m in men))  # never counted against them

    def test_it_is_repeated_back_and_shown_in_your_info(self):
        s = two_people(MainStub([("set_opportunity_scope", {**preferences.empty_scope(), "genders": ["alien"],
                                                            "max_km": 10})]))
        answer_greeting(s)
        p = s.phone_state("A")
        self.assertEqual(p["scope"]["words"], "Within 10 km.")
        self.assertIn("Opportunities now: Within 10 km.", p["main_chat"][-1]["text"])  # fixed words: one was refused
        self.assertIn("I couldn't filter by all of that. A gender is one of: woman, man, nonbinary.",
                      p["main_chat"][-1]["text"])
        self.assertIn("Opportunity scope: Within 10 km.", main_agent.context(p))
        self.assertNotIn("Within 10 km", json.dumps(s.phone_state("B")))


class DisplayPreferences(unittest.TestCase):
    def test_a_fixed_set_and_reset_restores_the_usual_layout(self):
        view, problems = preferences.view_from_model({"order": "opportunities_first", "sort_matches": "by star sign",
                                                      "hide": ["close_matches", "listings"], "compact": True}, None)
        self.assertEqual(view, {"order": "opportunities_first", "sort_matches": "default",
                                "sort_opportunities": "category", "hide": ["close_matches"], "compact": True})
        self.assertEqual(len(problems), 2)
        self.assertEqual(preferences.view_words(view),
                         "Opportunities first, close matches hidden, a compact match list.")
        self.assertEqual(preferences.view_from_model({"reset": True}, view)[0], preferences.default_view())
        self.assertEqual(preferences.view_words(preferences.default_view()), "The usual layout.")
        self.assertEqual(preferences.view_from_model({"show": ["close_matches"]}, view)[0]["hide"], [])

    def test_the_agent_sets_it_per_account_and_the_phone_gets_it(self):
        call = {"reset": False, "order": "opportunities_first", "sort_matches": "waiting_on_you",
                "sort_opportunities": None, "hide": [], "show": [], "compact": None}
        stub = MainStub([("set_view", call)])
        s = two_people(stub)
        answer_greeting(s)
        self.assertEqual(s.phone_state("A")["view"]["order"], "opportunities_first")
        self.assertEqual(s.phone_state("B")["view"], preferences.default_view())  # the other person's is theirs
        stub.calls = [("set_view", {**call, "reset": True, "order": None, "sort_matches": None})]
        s.main_message("A", "Reset my layout")
        self.assertEqual(s.phone_state("A")["view"], preferences.default_view())
        stub.calls = [("set_view", {**call, "order": "alphabetical"})]
        s.main_message("A", "Sort my listings alphabetically")
        self.assertIn("I couldn't change your layout that way.", s.phone_state("A")["main_chat"][-1]["text"])

    def test_sorting_reads_only_what_a_match_shows(self):
        intros = [{"intro_id": "i1", "status": "waiting", "view": {"fields": {"age_band": "40-49", "city": "Porto",
                                                                               "country": "Portugal"}}},
                  {"intro_id": "i2", "status": "pending", "view": {"fields": {"age_band": "25-29", "city": "Sintra",
                                                                               "country": "Portugal"}}},
                  {"intro_id": "i3", "status": "pending", "view": {"fields": {}}}]
        ids = lambda how, **kw: [i["intro_id"] for i in preferences.sort_intros(intros, how, **kw)]
        self.assertEqual(ids("default"), ["i1", "i2", "i3"])
        self.assertEqual(ids("newest"), ["i3", "i2", "i1"])
        self.assertEqual(ids("waiting_on_you"), ["i2", "i3", "i1"])
        self.assertEqual(ids("age_youngest"), ["i2", "i1", "i3"])  # nothing shown: last
        self.assertEqual(ids("age_oldest"), ["i1", "i2", "i3"])
        self.assertEqual(ids("distance", my_place=("Lisbon", "Portugal")), ["i2", "i1", "i3"])
        self.assertEqual(ids("most_in_common", in_common={"i3": 3, "i1": 1}), ["i3", "i1", "i2"])
        cards = [{"id": "a", "view": {"fields": {"age_band": "40-49"}}}, {"id": "b", "view": {"fields": {"age_band": "18-24"}}}]
        self.assertEqual([c["id"] for c in preferences.sort_cards(cards, "age_youngest")], ["b", "a"])
        self.assertEqual([c["id"] for c in preferences.sort_cards(cards, "newest", {"a": "2026-10-01", "b": "2026-10-02"})],
                         ["b", "a"])
        self.assertEqual(preferences.sort_cards(cards, "category"), cards)


class OnThePhone(_Page, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = asked_session()
        cls.asking = json.loads(json.dumps(s.state()))
        s.answer_ask("A", True)
        cls.on = json.loads(json.dumps(s.state()))

    def page(self, state, then):
        return self.run_page(f"""S = {json.dumps(state)}; go("A", "belong"); {then}
console.log(JSON.stringify({{ out }}));""")["out"]

    @staticmethod
    def top(html):
        return html[:html.index('class="screen')]

    def test_the_first_sign_in_opens_the_agent(self):
        s = DemoSession(seed=7, agent=None)
        before = json.loads(json.dumps(s.state()))
        s.verify("A", "Ines", born(34), "woman")
        after = json.loads(json.dumps(s.state()))
        out = self.run_page(f"""S = {json.dumps(before)}; api = async () => {{ S = {json.dumps(after)}; return true; }};
verify("A").then(() => console.log(JSON.stringify({{ out: phone("A") }})));""")["out"]
        self.assertIn('<span class="eyebrow">Your agent</span>', out)
        self.assertIn("as much or as little as you want to share", out)

    def test_the_chat_icon_shows_the_red_dot_until_its_chat_is_seen(self):
        html = self.page(self.asking, "var out = phone('A');")
        icon = re.search(r'<button class="home-btn" onclick="openView\(\'A\',\'agent\'\)".*?</button>', self.top(html)).group()
        self.assertIn('<span class="dot" aria-label="new message"></span>', icon)
        seen = self.page(self.asking, "openView('A','agent'); go('A','belong'); var out = phone('A');")
        self.assertNotIn('class="dot"', self.top(seen))
        self.assertIn("background: var(--notify)", re.search(r"\.home-btn \.dot \{[^}]*\}", (
            __import__("tests.test_dating", fromlist=["PAGE"]).PAGE)).group())

    def test_no_opportunities_section_until_yes_and_the_question_has_two_quiet_buttons(self):
        self.assertNotIn(">Opportunities</h2>", self.page(self.asking, "var out = phone('A');"))
        html = self.page(self.asking, "openView('A','agent'); var out = phone('A');")
        self.assertIn("We noticed bookbinding in your info", html)
        self.assertIn('<button class="btn secondary sm" onclick="answerAsk(\'A\',true)">Yes, show me</button>', html)
        self.assertIn('<button class="btn ghost sm" onclick="answerAsk(\'A\',false)">No thanks</button>', html)
        screen = html[html.index('class="screen'):]
        self.assertEqual(len(re.findall(r'class="btn(?! (?:secondary|ghost))[^"]*"', screen)), 1)  # Send alone
        self.assertIn(">Opportunities</h2>", self.page(self.on, "var out = phone('A');"))

    def test_display_preferences_change_only_this_phones_layout(self):
        state = json.loads(json.dumps(self.on))
        usual = self.page(state, "var out = phone('A');")
        self.assertLess(usual.index("Your listings"), usual.index(">Opportunities</h2>"))
        self.assertIn('class="opp-group"', usual)  # by category, the usual way
        state["phones"]["A"]["view"] = {**preferences.default_view(), "order": "opportunities_first",
                                        "sort_opportunities": "age_oldest", "compact": True}
        moved = self.page(state, "var out = phone('A');")
        self.assertLess(moved.index(">Opportunities</h2>"), moved.index("Your listings"))
        self.assertIn('class="opps first"', moved)
        self.assertNotIn('class="opp-group"', moved)
        self.assertIn('class="stack compact"', moved)
        state["phones"]["A"]["view"] = {**preferences.default_view(), "hide": ["opportunities"]}
        self.assertNotIn(">Opportunities</h2>", self.page(state, "var out = phone('A');"))

    def test_hidden_close_matches_leave_the_list_and_its_count(self):
        state = json.loads(json.dumps(self.on))
        mine = state["phones"]["A"]["listings"][0]
        mine["intros"] = [{"intro_id": "x1", "status": "pending", "close": True,
                           "view": {"fields": {"first_name": "Noor"}, "reason": ""}}]
        self.assertIn("Noor", self.page(state, "var out = phone('A');"))
        state["phones"]["A"]["view"] = {**preferences.default_view(), "hide": ["close_matches"]}
        hidden = self.page(state, "var out = phone('A');")
        self.assertNotIn("Noor", hidden)
        self.assertNotIn("waiting on you", hidden)

    def test_your_info_shows_the_scope_and_opens_the_agent_to_change_it(self):
        state = json.loads(json.dumps(self.on))
        state["phones"]["A"]["scope"] = {"filters": preferences.empty_scope(), "words": "Only women; within 10 km."}
        html = self.page(state, "openView('A','info'); var out = phone('A');")
        self.assertIn('<span class="label tertiary">Opportunities</span><span>Only women; within 10 km.</span>', html)
        self.assertIn("Tell your agent to change it.", html)
        self.assertNotIn(" room", html.lower())


if __name__ == "__main__":
    unittest.main()
