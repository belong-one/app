"""The journey through the person's own AI (SPEC §6.4; TRUST.md #119, #171): what each step's reply tells the AI to do
next, in fixed words the Warden holds (AI_REPLY_SHAPES; leaks A20 keeps its own copies). Once two people are connected
the AI is told to offer a chat link, asking first; once a listing is matching, that matches come later and only when
asked; a listing has no profile on the card until the phone would show one (has_profile); a live listing's changes are
never presented as live (changes_not_live); a sensitive detail asked shown says where the person confirms it; the
matches reply carries Belong's questions; and a limit's refusal says truly when to try again. No network."""
from __future__ import annotations

import unittest
from unittest import mock

from belong import connected, leaks, mcp
from belong import warden as warden_module
from tests.mcp_helpers import Client, field, listing_args, new_session
from tests.test_connected import kiln


def a20(s) -> list:
    with s.lock:
        return [f for f in s._leak_report()["findings"] if f["audit"] == "A20"]


class Connected(unittest.TestCase):
    """Two accounts whose AIs list the same thing and are matched (no one else on the board)."""

    def setUp(self):
        s = self.s = new_session(people=0)
        self.a, self.b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        self.la = self.a.data("save_listing", kiln(hidden_near="Ribeira", faith="Quaker"))["listing"]["listing_id"]
        self.lb = self.b.data("save_listing", kiln(hidden_near="Foz", faith="Shaker"))["listing"]["listing_id"]
        self.started = self.a.data("start_matching", {"listing_id": self.la})
        self.b.data("start_matching", {"listing_id": self.lb})
        with s.lock:
            s.run_matchmaker()
        self.ma = next(m["match_id"] for m in self.a.data("matches")["matches"])
        self.mb = next(m["match_id"] for m in self.b.data("matches")["matches"])

    def test_the_reply_that_connects_two_people_tells_the_ai_to_offer_a_chat_link_and_no_reply_before_does(self):
        before = [self.a.data("matches"), self.a.data("match", {"match_id": self.ma}), self.a.data("connections")]
        first = self.a.data("answer", {"match_id": self.ma, "answer": "yes"})
        for reply in before + [first]:
            self.assertNotIn("connected_note", reply)
        self.assertEqual(first["match"]["state"], "waiting")
        last = self.b.data("answer", {"match_id": self.mb, "answer": "yes"})  # this yes connects them
        self.assertEqual(last["match"]["state"], "connected")
        self.assertEqual(last["connected_note"], warden_module.AI_CONNECTED_NOTE)
        for tool, args in (("matches", {}), ("match", {"match_id": self.ma}), ("connections", {})):
            self.assertEqual(self.a.data(tool, args)["connected_note"], warden_module.AI_CONNECTED_NOTE, tool)
        self.assertNotIn("connected_note", self.a.data("match_card_refresh"))  # the card's own call: no AI reads it
        self.assertIn("chat_link", warden_module.AI_CONNECTED_NOTE)
        self.assertIn("only once they say yes", warden_module.AI_CONNECTED_NOTE)  # the ask-first rule stays
        self.assertIn("chat_link", mcp.INSTRUCTIONS)
        self.assertIn("Ask before every answer, message, comparison, start of matching or change to what is shown",
                      mcp.INSTRUCTIONS)
        self.assertFalse(self.a.call("chat_link", {"match_id": self.ma}).get("isError"))
        self.assertEqual(a20(self.s), [])

    def test_the_note_is_held_to_connected_matches_and_a20_sees_it_without_the_wardens_rule(self):
        honest = connected._connected_note
        always = lambda items: {"connected_note": warden_module.AI_CONNECTED_NOTE}
        with mock.patch.object(connected, "_connected_note", always):
            out = self.a.call("matches")  # nobody is connected yet: the Warden holds it back
        self.assertTrue(out["isError"])
        self.assertEqual(self.a.text(out), connected.NOT_SAFE)
        self.assertEqual(a20(self.s), [])
        with mock.patch.object(connected, "_connected_note", always), \
                mock.patch.object(warden_module, "ai_shape_problems", lambda *x, **k: []):
            out = self.a.call("matches")  # the rule taken away: it gets out, and A20 (its own copy) sees it
        self.assertFalse(out.get("isError"))
        self.assertTrue(a20(self.s))
        self.assertIs(connected._connected_note, honest)
        self.assertEqual(leaks._A20_CONNECTED_TEXT, warden_module.AI_CONNECTED_NOTE)

    def test_the_note_rides_only_with_a_connected_match_the_reply_carries(self):
        self.a.data("answer", {"match_id": self.ma, "answer": "yes"})
        self.b.data("answer", {"match_id": self.mb, "answer": "yes"})  # connected on Odile's first listing
        c = Client(self.s, "Quinn", known=True)
        lc = c.data("save_listing", kiln(city="Braga"))["listing"]["listing_id"]
        la2 = self.a.data("save_listing", kiln(city="Braga"))["listing"]["listing_id"]
        c.data("start_matching", {"listing_id": lc})
        self.a.data("start_matching", {"listing_id": la2})
        with self.s.lock:
            self.s.run_matchmaker()
        other = next(m for m in self.a.data("matches", {"listing_id": la2})["matches"])
        self.assertNotEqual(other["state"], "connected")
        for tool, args in (("matches", {"listing_id": la2}), ("matches", {"state": other["state"]}),
                           ("match", {"match_id": other["match_id"]}),
                           ("answer", {"match_id": other["match_id"], "answer": "no"})):
            self.assertNotIn("connected_note", self.a.data(tool, args), (tool, args))
        for tool, args in (("matches", {}), ("matches", {"listing_id": self.la}), ("match", {"match_id": self.ma}),
                           ("connections", {})):
            got = self.a.data(tool, args)
            self.assertEqual(got["connected_note"], warden_module.AI_CONNECTED_NOTE, (tool, args))
        self.assertEqual([m["state"] for m in self.a.data("connections")["connections"]], ["connected"])
        # The Warden reads the note against the reply's own matches: one that carries none connected is held back.
        always = lambda items: {"connected_note": warden_module.AI_CONNECTED_NOTE}
        with mock.patch.object(connected, "_connected_note", always):
            out = self.a.call("matches", {"listing_id": la2})
        self.assertTrue(out["isError"])
        self.assertEqual(a20(self.s), [])
        with mock.patch.object(connected, "_connected_note", always), \
                mock.patch.object(warden_module, "ai_shape_problems", lambda *x, **k: []):
            out = self.a.call("matches", {"listing_id": la2})  # the Warden's rule taken away: A20's own copy sees it
        self.assertFalse(out.get("isError"))
        self.assertTrue(a20(self.s))

    def test_starting_matching_says_matches_come_later_and_only_when_asked(self):
        self.assertEqual(self.started["listing"]["note"], warden_module.AI_MATCHING_NOTE)
        self.assertIn("call matches", warden_module.AI_MATCHING_NOTE)
        self.assertEqual(leaks._A20_SHAPES["start_matching"]["listing"][2]["note"][2], warden_module.AI_MATCHING_NOTE)
        tools = {t["name"]: t for t in self.a.raw("tools/list")[2]["result"]["tools"]}
        self.assertIn("call matches", tools["start_matching"]["description"])
        self.assertIn("what's new", mcp.INSTRUCTIONS)
        self.assertFalse(tools["chat_link"]["annotations"]["destructiveHint"])  # it changes nothing of anyone's
        self.assertTrue(tools["chat_link"]["annotations"]["openWorldHint"])
        self.assertEqual(a20(self.s), [])

    def test_the_matches_reply_carries_the_questions_belong_asks_about_a_listing_with_no_match(self):
        s = new_session(people=0)
        c = Client(s, "Mia", known=True)
        lid = c.data("save_listing", kiln(city="Braga"))["listing"]["listing_id"]
        c.data("start_matching", {"listing_id": lid})
        with s.lock:
            s.run_matchmaker()
        asked = c.data("questions")["questions"]
        got = c.data("matches")
        self.assertTrue(asked)
        self.assertEqual(got["questions"], asked)
        self.assertEqual(c.data("match_card_refresh")["questions"], asked)
        self.assertEqual(got["matches"], [])
        self.assertNotIn("connected_note", got)
        self.assertEqual(a20(s), [])

    def test_an_answer_not_shaped_as_its_question_asks_is_refused_and_the_question_stays(self):
        """An empty answer, mixed keys or a yes that isn't true or false never counts as a no: it is refused with the
        tools' own words and the question is still there to answer."""
        s = new_session(people=0)
        c = Client(s, "Mia", known=True)
        lid = c.data("save_listing", kiln(city="Braga"))["listing"]["listing_id"]
        c.data("start_matching", {"listing_id": lid})
        with s.lock:
            s.run_matchmaker()
        q = next(q for q in c.data("questions")["questions"] if q["answer_type"] == "yes_no")
        for bad in ({}, {"yes": True, "min": 20}, {"min": 20, "max": 30}, {"yes": 1}):
            out = c.call("answer_question", {"listing_id": lid, "question_id": q["question_id"], "answer": bad})
            self.assertTrue(out["isError"], bad)
            self.assertEqual(out["content"][0]["text"], connected.BAD_ARGS)
            self.assertIn(q["question_id"], [x["question_id"] for x in c.data("questions")["questions"]], bad)
        self.assertFalse(connected._answer_fits({"answer": {"type": "age_range"}}, {"min": 20.5, "max": 30}))
        self.assertTrue(connected._answer_fits({"answer": {"type": "age_range"}}, {"min": 20, "max": 30}))
        out = c.call("answer_question", {"listing_id": lid, "question_id": q["question_id"], "answer": {"yes": False}})
        self.assertFalse(out.get("isError"), out)
        self.assertNotIn(q["question_id"], [x["question_id"] for x in c.data("questions")["questions"]])
        self.assertEqual(a20(s), [])


class Drafts(unittest.TestCase):
    """One account whose AI drafts and changes listings."""

    def setUp(self):
        self.s = new_session(people=0)
        self.a = Client(self.s, "Tom", known=True)

    def test_a_listing_has_no_profile_until_the_phone_would_show_one(self):
        vague = self.a.data("save_listing", {"person_message": "I'm new in town and kind of lonely.",
                                             "listing": listing_args("New in town, looking for people.")})["listing"]
        self.assertIs(vague["has_profile"], False)
        self.assertFalse(vague["can_start_matching"])
        more = kiln(listing_id=vague["listing_id"])
        ready = self.a.data("save_listing", more)["listing"]
        self.assertIs(ready["has_profile"], True)
        self.assertIn("has_profile", warden_module.AI_PROFILE_SHOWN)
        self.assertEqual(a20(self.s), [])

    def test_a_live_listings_changes_are_never_presented_as_live(self):
        lid = self.a.data("save_listing", kiln(more=[field("format", "In person")]))["listing"]["listing_id"]
        self.a.data("start_matching", {"listing_id": lid})
        live = self.a.data("listings", {"listing_id": lid})["listings"][0]
        self.assertIs(live["changes_not_live"], False)
        self.assertNotIn("changes_note", live)
        changed = self.a.data("set_visibility", {"listing_id": lid, "visibility": {"format": "hidden"}})["listing"]
        self.assertIs(changed["changes_not_live"], True)
        self.assertEqual(changed["changes_note"], warden_module.AI_CHANGES_NOTE)
        with self.s.lock:
            on_board = {f.key: f.visibility for f in self.s.board.listing(lid).fields}
        self.assertEqual(on_board["format"], "shown")  # what the note says: matching still sees the old one
        tools = {t["name"]: t for t in self.a.raw("tools/list")[2]["result"]["tools"]}
        self.assertNotIn("Hiding applies at once;", tools["set_visibility"]["description"])
        self.assertIn("changes_not_live", tools["set_visibility"]["description"])
        self.a.data("start_matching", {"listing_id": lid})
        after = self.a.data("listings", {"listing_id": lid})["listings"][0]
        self.assertIs(after["changes_not_live"], False)
        with self.s.lock:
            self.assertEqual({f.key: f.visibility for f in self.s.board.listing(lid).fields}["format"], "hidden")
        self.assertEqual(a20(self.s), [])

    def test_draft_saves_on_a_live_listing_never_use_up_the_saves_that_make_them_live(self):
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        self.a.data("start_matching", {"listing_id": lid})
        for n in range(15):
            self.a.data("save_listing", kiln(listing_id=lid, hidden_near=f"Ribeira {n}"))
        out = self.a.call("start_matching", {"listing_id": lid})
        self.assertFalse(out.get("isError"), out)
        self.assertIs(self.a.data("listings", {"listing_id": lid})["listings"][0]["changes_not_live"], False)

    def test_a_full_window_says_truly_when_to_try_again(self):
        self.assertEqual(connected.too_many(60), connected.TOO_MANY)
        self.assertEqual(connected.too_many(3600), connected.TOO_MANY_HOUR)
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        outs = [self.a.call("pause_listing", {"listing_id": lid, "active": True}) for _ in range(7)]
        self.assertEqual(self.a.text(outs[-1]), connected.TOO_MANY_HOUR)
        self.assertIn(connected.TOO_MANY_HOUR, warden_module.AI_ERROR_FIXED)
        self.assertIn(connected.TOO_MANY_HOUR, leaks._A20_FIXED)

    def test_set_visibility_says_when_it_couldnt_set_what_was_asked_and_where_a_tap_is_confirmed(self):
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        out = self.a.call("set_visibility", {"listing_id": lid, "visibility": {"no such detail": "shown"}})
        self.assertEqual(out["content"][-1]["text"], connected.NOT_ALL)
        out = self.a.call("set_visibility", {"listing_id": lid, "visibility": {"neighborhood": "shown"}})
        self.assertNotIn(connected.NOT_ALL, self.a.text(out))
        args = kiln(listing_id=lid)
        next(f for f in args["listing"]["fields"] if f["key"] == "religion")["visibility"] = "shown"
        out = self.a.call("save_listing", args)  # a sensitive detail asked shown through a save waits too, and says so
        self.assertEqual(out["content"][-1]["text"], connected.CONFIRM)
        self.assertIn("Belong app", connected.CONFIRM)
        again = self.a.call("save_listing", args)  # already waiting: said once
        self.assertNotIn(connected.CONFIRM, self.a.text(again))
        for text in (connected.CONFIRM, connected.NOT_ALL):
            self.assertIn(text, warden_module.AI_ERROR_FIXED)
            self.assertIn(text, leaks._A20_FIXED)
        self.assertEqual(a20(self.s), [])

    def test_the_puzzle_tells_the_ai_what_to_say_and_that_nothing_is_saved(self):
        s = new_session(people=0)
        c = Client(s, "Ines")
        out = c.call("save_listing", kiln())
        self.assertTrue(out["isError"])
        self.assertIn("nothing is saved yet", warden_module.AI_PUZZLE_TEXT)
        self.assertIn("same save_listing", warden_module.AI_PUZZLE_TEXT)
        self.assertEqual(leaks._A20_PUZZLE, warden_module.AI_PUZZLE_TEXT)
        self.assertFalse(c.call("save_listing", kiln(puzzle=c.solve(out))).get("isError"))
        self.assertEqual(a20(s), [])

    def test_leaks_keeps_its_own_copies_of_the_new_notes(self):
        self.assertEqual(leaks._A20_CARDS_NOTE, warden_module.AI_CARDS_SHOWN)
        self.assertEqual(leaks._A20_PROFILE_NOTE, warden_module.AI_PROFILE_SHOWN)
        self.assertEqual(leaks._A20_LISTING["changes_note"][2], warden_module.AI_CHANGES_NOTE)
        self.assertNotIn("Yes and No", warden_module.AI_CARDS_SHOWN)  # true whatever state the matches are in


if __name__ == "__main__":
    unittest.main()
