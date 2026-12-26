"""What an agent says after a save is what the save did (TRUST.md #46): what the person told a listing's agent about
themselves (about_me) is only suggested for Your info, never put on the listing by it, so the model is told so after
every save in fixed words built from the draft (agent_llm.about_me_line in _summary), and a reply, the listing agent's
or the main agent's relay of it, never claims it was added: each sentence that names such a value not on the
listing's profile is taken out and the app's fixed words say what happened (agent.without_claims,
DemoSession._held_to_save, DemoSession._main_held). And the line "You skipped your agent's questions." comes only from
the person's own tap on the questions they saw (DemoSession.skip_questions). Examples are unrelated: a used telescope
in Ghent, a dating listing in Valencia, a partner in Tallinn; interests like beekeeping and origami. Stub models only,
never the network."""
from __future__ import annotations

import ast
import pathlib
import unittest
from unittest import mock

from belong import agent
from belong.agent_llm import ClaudeAgent, _summary, build_draft
from belong.demo import DemoError, DemoSession
from belong.schema import ASK_FIRST, SHOWN
from tests.helpers import born
from tests.test_agent_llm import ScriptedClient, reply, text, tool
from tests.test_ask_first import QUESTIONS, dating, telescope
from tests.test_main_agent import MainStub

ABOUT = ["beekeeping", "origami"]
CLAIM = "I've added beekeeping and origami to your interests."


def interests_detail(values):
    return {"name": "interests", "about": "me", "compare": "same", "steps": [], "values": list(values),
            "visibility": SHOWN, "required": False, "their_words": ""}


def session(*replies):
    s = DemoSession(seed=7, agent=ClaudeAgent(client=ScriptedClient(*replies)), people=30)
    s.verify("A", "Lotte", born(32), "woman")
    return s


def last_said(s):
    return [m["text"] for m in s.slots["A"].listings[0].chat if m.get("from") == "agent"][-1]


class TheModelIsToldWhatTheSaveDid(unittest.TestCase):

    def test_a_save_names_what_is_only_suggested(self):
        for args in (telescope(about_me=ABOUT), dating(["woman"]) | {"about_me": ABOUT}):
            draft, problems, _ = build_draft(args, "Lotte", "30-34")
            self.assertEqual(problems, [])
            said = _summary(draft)
            self.assertIn("only suggested for their Your info", said)
            self.assertIn("beekeeping, origami", said)
            self.assertIn("Never say these were added", said)
            self.assertIn("only in the description", said)

    def test_a_value_on_the_listing_is_not_called_off_it(self):
        draft, problems, _ = build_draft(telescope(about_me=ABOUT, details=[interests_detail(["beekeeping"])]),
                                         "Lotte", "30-34")
        self.assertEqual(problems, [])
        said = _summary(draft)
        self.assertIn("only suggested for their Your info (the app tells them so itself): origami.", said)

    def test_nothing_said_about_themselves_adds_nothing(self):
        draft, _, _ = build_draft(telescope(), "Lotte", "30-34")
        self.assertNotIn("only suggested", _summary(draft))


class TheReplySaysOnlyWhatHappened(unittest.TestCase):

    def test_a_claimed_add_is_replaced_by_the_fixed_words(self):
        for args in (telescope(about_me=ABOUT), dating(["woman"], {"wants_gender": "a woman", "wants_age": ""})
                     | {"about_me": ABOUT}):
            s = session(reply(tool(args, "t1")), reply(text(f"Your draft is saved. {CLAIM} Anything else?")))
            s.agent_message("A", "A woman, please. I keep bees and fold paper." if args["kind"] == "dating"
                            else "I want a used telescope in Ghent. I keep bees and fold paper.")
            said = last_said(s)
            self.assertNotIn(CLAIM, said)
            self.assertIn("Your draft is saved.", said)
            self.assertIn("Anything else?", said)
            self.assertIn("Beekeeping and origami aren't on this listing's profile.", said)
            self.assertIn("I've suggested adding beekeeping and origami to Your info.", said)

    def test_remove_the_rule_and_the_claim_shows(self):
        with mock.patch.object(DemoSession, "_held_to_save", lambda self, st, mine, r, made: r):
            s = session(reply(tool(telescope(about_me=ABOUT), "t1")), reply(text(CLAIM)))
            s.agent_message("A", "I want a used telescope in Ghent. I keep bees and fold paper.")
        self.assertIn(CLAIM, last_said(s))

    def test_a_later_claim_about_an_earlier_value_is_held_too(self):
        s = session(reply(tool(telescope(about_me=["beekeeping"]), "t1")), reply(text("Saved.")),
                    reply(tool(telescope(about_me=["beekeeping", "origami"]), "t2")),
                    reply(text("I've put beekeeping and origami on your profile.")))
        s.agent_message("A", "I want a used telescope in Ghent. I keep bees.")
        s.agent_message("A", "And I fold paper.")
        said = last_said(s)
        self.assertNotIn("on your profile", said.replace("on this listing's profile", ""))
        self.assertIn("I've suggested adding origami and beekeeping to Your info.", said)

    def test_a_question_and_a_detail_really_on_the_profile_stay(self):
        args = telescope(about_me=ABOUT, details=[interests_detail(["beekeeping"])])
        words = "Beekeeping is on your profile now. Should origami be on it too?"
        s = session(reply(tool(args, "t1")), reply(text(words)))
        s.agent_message("A", "I want a used telescope in Ghent. I keep bees and fold paper.")
        said = last_said(s)
        self.assertIn(words, said)
        self.assertNotIn("Beekeeping isn't", said)
        self.assertNotIn("Beekeeping and", said)
        self.assertIn("Origami isn't on this listing's profile.", said)  # newly suggested, and not on it

    def test_without_claims_keeps_lines_and_the_fixed_sentences(self):
        out, named = agent.without_claims("Saved.\n\n- Origami: added\n- Ready to start", ["origami"])
        self.assertEqual((out, named), ("Saved.\n\n- Ready to start", ["origami"]))
        fixed = "I've suggested adding origami to Your info. Origami isn't on this listing's profile."
        self.assertEqual(agent.without_claims(fixed, ["origami"]), (fixed, []))
        mixed = "Origami is on your profile and beekeeping isn't on this listing's profile."
        self.assertEqual(agent.without_claims(mixed, ABOUT)[0], "")


    def test_sentences_end_only_where_a_sentence_ends(self):
        for words in ("The meetup starts at 7.45 by the harbor. Bring what you like.",
                      "Details are at example.org/club, i.e. the club page. Ready?",
                      "I kept your note (any weekday evening.) Shall I start?",
                      "You wrote 'no rush!' and that's fine. Next step?"):
            self.assertEqual(agent.without_claims(words, ["origami"]), (words, []))
        out, named = agent.without_claims("It costs 3.50 a week. Origami is now in your listing. More at x.io/y.",
                                          ["origami"])
        self.assertEqual((out, named), ("It costs 3.50 a week. More at x.io/y.", ["origami"]))

    def test_a_claim_naming_nothing_is_still_followed_by_what_happened(self):
        s = session(reply(tool(telescope(about_me=ABOUT), "t1")), reply(text("Done, I've put that in.")))
        s.agent_message("A", "I want a used telescope in Ghent. I keep bees and fold paper.")
        said = last_said(s)
        self.assertIn("Beekeeping and origami aren't on this listing's profile.", said)
        self.assertEqual(said.count("on this listing's profile"), 1)
        self.assertIn("I've suggested adding beekeeping and origami to Your info.", said)

    def test_remove_the_rule_and_a_claim_naming_nothing_stands_alone(self):
        real = DemoSession._held_to_save

        def named_only(self, st, mine, r, made):  # the earlier rule: only what the reply named
            return real(self, st, mine, r, None) if made is not None else real(self, st, mine, r, made)
        with mock.patch.object(DemoSession, "_held_to_save", named_only):
            s = session(reply(tool(telescope(about_me=ABOUT), "t1")), reply(text("Done, I've put that in.")))
            s.agent_message("A", "I want a used telescope in Ghent. I keep bees and fold paper.")
        self.assertNotIn("on this listing's profile", last_said(s))

    def test_on_the_profile_means_all_of_it_in_a_field_about_them(self):
        fields = [{"key": "them:craft", "value": ["origami"], "enabled": True},
                  {"key": "me:craft", "value": ["candle making"], "enabled": True},
                  {"key": "both:languages", "value": ["Estonian"], "enabled": True}]
        self.assertFalse(agent.on_listing("origami", fields))  # a wish about whom they look for
        self.assertFalse(agent.on_listing("candle making workshops", fields))  # only part of what they told
        self.assertTrue(agent.on_listing("candle making", fields))
        self.assertTrue(agent.on_listing("Estonian", fields))
        self.assertEqual(agent.off_listing(["origami", "candle making"], fields), ["origami"])

    def test_what_the_request_asks_for_is_never_about_them(self):
        # What they seek, the listing's title and topics say what the listing asks for, never something about them.
        fields = [{"key": "seeking", "value": ["a fencing coach"], "enabled": True},
                  {"key": "headline", "value": ["Fencing lessons in Lyon"], "enabled": True},
                  {"key": "topics", "value": ["fencing"], "enabled": True},
                  {"key": "offering", "value": ["fencing lessons for kids"], "enabled": True}]
        self.assertFalse(agent.on_listing("fencing", fields[:3]))
        self.assertEqual(agent.off_listing(["fencing"], fields[:3]), ["fencing"])
        self.assertEqual(agent.without_claims("I added fencing to your profile.", agent.off_listing(["fencing"],
                                                                                                    fields[:3]))[1],
                         ["fencing"])
        self.assertTrue(agent.on_listing("fencing", fields))  # what they offer does describe them

    def test_a_fact_split_between_a_details_name_and_value_is_found_under_it(self):
        # The agent says which detail holds it; the code checks that the detail is there, about them, and says so.
        fields = [{"key": "me:beekeeping experience", "value": ["9 years"], "enabled": True},
                  {"key": "me:languages", "value": ["Estonian"], "enabled": True},
                  {"key": "them:tools", "value": ["loom"], "enabled": True},
                  {"key": "seeking", "value": ["a loom"], "enabled": True},
                  {"key": "me:gear", "value": ["kayak"], "enabled": False}]
        told = "has kept bees for 9 years"
        self.assertEqual(agent.off_listing([told], fields), [told])  # not there word for word
        self.assertEqual(agent.off_listing([told], fields, {told: "beekeeping experience"}), [])
        row = ("Beekeeping experience", ("9 years",))
        self.assertEqual(agent.saved_under(told, fields, "beekeeping experience"), row)
        self.assertEqual(agent.saved_under(told, fields, "me:beekeeping experience"), row)
        self.assertEqual(agent.on_profile_line([row, None, row]),
                         "On this listing's profile: Beekeeping experience (9 years).")
        for value, under in ((told, "experience"), (told, None),  # no such detail
                             ("has kept bees for 19 years", "beekeeping experience"),  # another number
                             ("folds origami", "languages"),  # a detail that says something else
                             ("owns a loom", "tools"), ("owns a loom", "seeking"),  # not about them
                             ("owns a kayak", "gear")):  # taken off the profile
            with self.subTest(value=value, under=under):
                self.assertIsNone(agent.saved_under(value, fields, under))

    def test_a_fact_saved_in_other_words_is_never_called_off_the_profile_until_its_detail_goes(self):
        told = {"text": "has kept bees for 9 years", "detail": "beekeeping experience"}
        row = {**interests_detail(["9 years"]), "name": "beekeeping experience"}
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                about = {"about_me": [] if hidden else [told], "about_me_hidden": [told] if hidden else []}
                s = session(reply(tool(telescope(details=[row], **about), "t1")),
                            reply(text("I've added your nine years with bees.")),
                            reply(tool(telescope(), "t2")),
                            reply(text("Has kept bees for 9 years is on it.")))
                s.agent_message("A", "I want a used telescope in Ghent. I've kept bees for 9 years.")
                self.assertNotIn("isn't on this listing's profile", last_said(s))
                self.assertIn("I've added your nine years with bees.", last_said(s))
                mine = s.slots["A"].listings[0]
                self.assertNotIn("about_me_under", mine.draft)  # kept with the listing, never on its draft
                self.assertEqual(mine.about_me_under, {told["text"]: told["detail"]})
                s.agent_message("A", "Take that off.")  # the detail is gone: a claim it is there is held again
                self.assertIn("isn't on this listing's profile", last_said(s))
                self.assertEqual(mine.about_me_under, {})  # and its name is kept no longer

    def test_a_detail_that_holds_part_of_a_fact_never_carries_a_claim_of_all_of_it(self):
        told = {"text": "folds paper and keeps bees", "detail": "pastimes"}
        row = {**interests_detail(["keeps bees"]), "name": "pastimes"}
        s = session(reply(tool(telescope(details=[row], about_me=[told]), "t1")),
                    reply(text("It now says you folds paper and keeps bees. Anything else?")))
        s.agent_message("A", "I want a used telescope in Ghent. I fold paper and keep bees.")
        said = last_said(s)
        self.assertNotIn("It now says", said)
        self.assertIn("Anything else?", said)
        self.assertIn("On this listing's profile: Pastimes (keeps bees).", said)  # what it really holds
        self.assertNotIn("isn't on this listing's profile", said)

    def test_remove_the_rule_and_what_they_seek_counts_as_about_them(self):
        fields = [{"key": "seeking", "value": ["a fencing coach"], "enabled": True}]
        with mock.patch.object(agent, "_ABOUT_THE_REQUEST", ()):
            self.assertTrue(agent.on_listing("fencing", fields))


class TheMainAgentRelaysOnlyWhatHappened(unittest.TestCase):
    """The main agent's model rewords its listing agent's reply: it can't turn a suggestion into an add."""

    class Stub(MainStub):
        def respond(self, conversation, user_text, name, band, current, **kw):
            draft, _, _ = build_draft({"kind": "other", "intent_text": "A partner in Tallinn.", "exactness": 0.6,
                                       "suggestions": [], "details": [], "about_me": ABOUT, "about_me_hidden": [],
                                       "fields": [{"key": "city", "values": ["Tallinn"], "visibility": SHOWN},
                                                  {"key": "seeking", "values": ["a partner"], "visibility": SHOWN},
                                                  {"key": "offering", "values": ["a partner"], "visibility": SHOWN}]},
                                      name, band)
            return CLAIM, draft

    def run_turn(self):
        stub = self.Stub(words=f"{CLAIM} I've also suggested them for your info - add them there.")
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Aino", born(36), "woman")
        s.llm = stub
        lid = s.new_listing("A")
        s.agent_message("A", "A partner in Tallinn", lid)
        stub.calls = [("message_listing", {"listing_id": lid, "text": "I keep bees and fold paper."})]
        s.main_message("A", "I keep bees and fold paper.", context=lid)
        return s, stub

    def test_the_relay_says_the_fixed_words(self):
        s, stub = self.run_turn()
        said = s.phone_state("A")["main_chat"][-1]["text"]
        self.assertNotIn("added", said)
        self.assertIn("Beekeeping and origami aren't on this listing's profile.", said)
        self.assertIn("I've suggested adding beekeeping and origami to Your info.", said)
        told = stub.results[0][1]
        self.assertIn("only suggested for their Your info", told)

    def test_a_relay_naming_nothing_is_still_followed_by_what_happened(self):
        stub = self.Stub(words="All set, I've handled that for you.")
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Aino", born(36), "woman")
        s.llm = stub
        lid = s.new_listing("A")
        s.agent_message("A", "A partner in Tallinn", lid)
        stub.calls = [("message_listing", {"listing_id": lid, "text": "I keep bees and fold paper."})]
        s.main_message("A", "I keep bees and fold paper.", context=lid)
        said = s.phone_state("A")["main_chat"][-1]["text"]
        self.assertIn("Beekeeping and origami aren't on this listing's profile.", said)
        self.assertEqual(said.count("on this listing's profile"), 1)

    def test_remove_the_rule_and_the_relay_claims_it(self):
        with mock.patch.object(DemoSession, "_main_held", lambda self, st, r, listed: r):
            s, _ = self.run_turn()
        self.assertIn(CLAIM, s.phone_state("A")["main_chat"][-1]["text"])


class SkippedOnlyByTheirOwnTap(unittest.TestCase):

    def asked(self):
        s = session(reply(tool(telescope(QUESTIONS), "t1")), reply(text("")))
        s.agent_message("A", "I want a used telescope in Ghent.")
        return s, s.slots["A"].listings[0]

    def test_a_tap_on_the_questions_they_saw_skips_them(self):
        s, mine = self.asked()
        s.skip_questions("A", mine.id, list(QUESTIONS))
        self.assertEqual(agent.asks_first(mine.draft), [])
        self.assertEqual(mine.chat[-1], {"from": "change", "text": agent.SKIPPED_LINE})

    def test_a_tap_on_questions_since_replaced_skips_nothing(self):
        s, mine = self.asked()
        with self.assertRaises(DemoError):
            s.skip_questions("A", mine.id, ["What colour should it be?"])
        self.assertEqual(agent.asks_first(mine.draft), QUESTIONS)
        self.assertNotIn(agent.SKIPPED_LINE, [m.get("text") for m in mine.chat])
        # Remove the rule (no questions sent with the tap) and the same stale tap skips them.
        s.skip_questions("A", mine.id)
        self.assertEqual(mine.draft.get(ASK_FIRST), None)

    def test_the_action_passes_what_was_shown(self):
        # The phone no longer has a skip control (Finish later and Cancel listing instead); the action keeps "seen".
        from belong import actions
        root = pathlib.Path(actions.__file__).parent
        self.assertIn('b.get("seen")', (root / "actions.py").read_text())
        self.assertNotIn("skip_questions", (root / "web" / "app.js").read_text())

    def test_only_skip_questions_writes_the_line(self):
        root = pathlib.Path(agent.__file__).parent
        writers = []
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text())
            for fn in ast.walk(tree):
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for node in ast.walk(fn):
                        if (isinstance(node, ast.Attribute) and node.attr == "SKIPPED_LINE") or (
                                isinstance(node, ast.Name) and node.id == "SKIPPED_LINE") or (
                                isinstance(node, ast.Constant) and node.value == agent.SKIPPED_LINE):
                            writers.append((path.name, fn.name))
        self.assertEqual(sorted(set(writers)), [("demo.py", "skip_questions")])
        for path in root.rglob("*"):
            if path.suffix in (".js", ".html"):
                self.assertNotIn(agent.SKIPPED_LINE, path.read_text(errors="ignore"), path)


if __name__ == "__main__":
    unittest.main()
