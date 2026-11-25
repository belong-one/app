"""The tour's Concierge (belong/tour_agent.py, POST /me/tour/concierge; SPEC §6.2, TRUST.md #135).

A message to the tour's Concierge that its story doesn't script goes, with the tour's sample as the browser has it, to
the person's own model agent, which answers with the main agent's own instructions and tools; a listing is still written
by a listing agent through build_draft. What comes back is the reply and the changes for the browser's copy alone: no
account, listing or other person is read or touched, and every id must be one of the sample's own. Stub agents only: no
network."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from unittest import mock

from belong import main_agent, server, tour_agent
from belong.agent_llm import AgentUnavailable, build_draft
from belong.schema import SHOWN
from tests.test_account_site import Site
from tests.test_kept_changes import args

SAMPLE = json.loads((Path(server.WEB) / "tour" / "tour.json").read_text())["view"]
CHESS = args(intent="A chess partner in Valencia for weekend mornings.",
             fields=[("city", "Valencia", SHOWN), ("country", "Spain", SHOWN), ("seeking", "a chess partner", SHOWN),
                     ("offering", "a chess player", SHOWN), ("headline", "Playing weekend chess in Valencia", SHOWN)])


class Stub:
    """A stand-in model agent: the main turn runs `calls`; a listing agent saves `save` through build_draft."""

    def __init__(self, calls=(), words="Done.", save=CHESS, down=False):
        self.calls, self.words, self.save, self.down = list(calls), words, save, down
        self.results, self.contexts, self.listing = [], [], []

    def respond(self, conversation, text, name, band, current, in_use=None, said=None, gender=""):
        self.listing.append({"text": text, "current": current, "said": said, "conversation": list(conversation)})
        if self.down:
            raise AgentUnavailable("down")
        draft, problems, _ = build_draft(self.save, name, band, current, in_use, said=said)
        assert not problems, problems
        return "Which mornings suit you?", draft

    def main_respond(self, conversation, user_text, first_name, context, run):
        self.contexts.append((list(conversation), user_text, first_name, context))
        self.results = [run(name, a) for name, a in self.calls]
        return self.words


def sample():
    return copy.deepcopy(SAMPLE)


class TheTurn(unittest.TestCase):
    def test_a_new_listing_is_written_by_its_own_agent_and_comes_back_as_changes(self):
        stub = Stub([("create_listing", {"request": "A chess partner in Valencia, weekend mornings"})],
                    words="I started your chess listing.")
        before = sample()
        out = tour_agent.turn(stub, before, "Find me a chess partner for weekend mornings", "new")
        self.assertEqual(before, SAMPLE)  # what was sent is never changed in place
        self.assertEqual(out["reply"], "I started your chess listing.")
        self.assertEqual([e["op"] for e in out["effects"]], ["new", "listing"])
        new, wrote = out["effects"]
        self.assertNotIn(new["id"], {l["id"] for l in SAMPLE["listings"]})
        self.assertEqual(out["opened"], [new["id"]])
        self.assertEqual(wrote["title"], "Playing weekend chess in Valencia")
        self.assertEqual({f["key"]: f["value"] for f in wrote["draft"]["fields"]}["first_name"], "Maya")
        self.assertEqual(wrote["reply"], "Which mornings suit you?")
        # The listing agent is given the sample's info (its own agent may see its hidden items) and what they typed.
        given = stub.listing[0]
        self.assertIn("Children: Wants kids (hidden)", given["current"]["your_info"])
        self.assertEqual(given["said"]["listing"], ["Find me a chess partner for weekend mornings"])
        # The main agent is told the sample's own account, as main_agent.context reads it, and what is open.
        conversation, text, name, ctx = stub.contexts[0]
        self.assertEqual((text, name), ("Find me a chess partner for weekend mornings", "Maya"))
        self.assertEqual(ctx, main_agent.context(tour_agent.sample_of(SAMPLE), "new") + "\n" + tour_agent.TOUR_NOTE)
        self.assertTrue(all(m["role"] in ("user", "assistant") and isinstance(m["content"], str) for m in conversation))

    def test_a_listings_change_builds_on_its_draft_and_its_chat(self):
        stub = Stub([("message_listing", {"listing_id": "t-movies", "text": "Make it Friday nights"})])
        out = tour_agent.turn(stub, sample(), "Change my movie listing to Friday nights", "t-movies")
        (wrote,) = out["effects"]
        self.assertEqual((wrote["op"], wrote["id"]), ("listing", "t-movies"))
        self.assertEqual(stub.listing[0]["current"]["intent_text"], SAMPLE["listings"][0]["draft"]["intent_text"])
        self.assertEqual(stub.listing[0]["conversation"], [{"role": "assistant", "content": "Hi Maya, I'm your agent."}])
        self.assertEqual(wrote["title"], "Someone to watch movies with")  # a live listing keeps its name

    def test_on_a_listing_a_save_to_your_info_goes_to_that_listing_as_the_live_concierge_does(self):
        lid = SAMPLE["listings"][0]["id"]
        stub = Stub([("update_info", {"items": [{"name": "trade", "values": ["glassblowing"], "hidden": True}],
                                      "remove": []})])
        out = tour_agent.turn(stub, sample(), "I blow glass for a living, keep that hidden", lid)
        self.assertEqual([x["text"] for x in stub.listing], ["I blow glass for a living, keep that hidden"])
        self.assertEqual([e["op"] for e in out["effects"]], ["listing"])
        self.assertEqual(out["effects"][0]["id"], lid)
        out = tour_agent.turn(stub, sample(), "I blow glass for a living, keep that hidden", "me")
        self.assertEqual([e["op"] for e in out["effects"]], ["info"])  # on their profile: Your info

    def test_pause_delete_info_settings_and_a_match_come_back_as_changes(self):
        stub = Stub([("set_listing_active", {"listing_id": "t-movies", "active": False}),
                     ("answer_match", {"intro_id": "i-lena", "yes": False}),
                     ("update_info", {"items": [{"name": "hobby", "values": ["Chess"], "hidden": False}],
                                      "remove": [{"name": "Pets", "value": ""}]}),
                     ("set_settings", {"always_close": True, "opportunities": None}),
                     ("delete_listing", {"listing_id": "t-movies"})])
        out = tour_agent.turn(stub, sample(), "Tidy things up", None)
        self.assertTrue(all(ok for ok, _ in stub.results), stub.results)
        ops = {e["op"]: e for e in out["effects"]}
        self.assertEqual(list(ops), ["active", "answer", "info", "settings", "delete"])
        self.assertEqual(ops["answer"], {"op": "answer", "intro_id": "i-lena", "yes": False})
        info = {r["key"]: r["values"] for r in ops["info"]["info"]}
        self.assertEqual(info["me:hobby"], ["Chess"])
        self.assertNotIn("me:pets", info)  # the whole item taken out
        self.assertEqual(ops["settings"]["settings"], {"always_close": True})

    def test_info_follows_your_infos_rules_no_doubles_and_removals_matched_as_the_person_writes_them(self):
        stub = Stub([("update_info", {"items": [{"name": "languages", "values": ["english", "French"], "hidden": False}],
                                      "remove": [{"name": "languages", "value": "spanish"}]})])
        out = tour_agent.turn(stub, sample(), "I speak French too, not Spanish", "me")
        rows = [r for r in out["effects"][0]["info"] if r["key"] == "me:languages"]
        self.assertEqual([(r["values"], r["visibility"]) for r in rows], [(["English", "French"], "shown")])
        # Nothing new: refused, and the reply says so rather than the model's words.
        stub = Stub([("update_info", {"items": [{"name": "languages", "values": ["English"], "hidden": False}],
                                      "remove": [{"name": "languages", "value": "Klingon"}]})], words="Added!")
        out = tour_agent.turn(stub, sample(), "I speak English", "me")
        self.assertEqual(out["effects"], [])
        self.assertNotEqual(out["reply"], "Added!")
        # An item the rules refuse is counted as refused, beside what was saved.
        stub = Stub([("update_info", {"items": [{"name": "first name", "values": ["Mia"], "hidden": False},
                                                {"name": "hobby", "values": ["Chess"], "hidden": False}], "remove": []})],
                    words="Saved both!")
        out = tour_agent.turn(stub, sample(), "I'm Mia and I play chess", "me")
        self.assertEqual(len(out["effects"]), 1)
        self.assertNotEqual(out["reply"], "Saved both!")

    def test_a_setting_the_sample_has_no_part_of_is_refused_beside_one_it_has(self):
        stub = Stub([("set_settings", {"always_close": True, "opportunities": True})], words="Both on!")
        out = tour_agent.turn(stub, sample(), "Turn everything on", None)
        self.assertEqual(out["effects"], [{"op": "settings", "settings": {"always_close": True}}])
        self.assertIn(tour_agent.NOT_IN_TOUR, out["reply"])

    def test_a_separate_search_goes_on_a_listing_of_its_own(self):
        apart = dict(CHESS, separate_listing=True)
        stub = Stub([("message_listing", {"listing_id": "t-movies", "text": "Also find me a chess partner"})], save=apart)
        out = tour_agent.turn(stub, sample(), "Also find me a chess partner", "t-movies")
        ops = [(e["op"], e["id"]) for e in out["effects"]]
        self.assertEqual(ops[0], ("listing", "t-movies"))
        self.assertIsNone(out["effects"][0]["draft"])  # the movie listing's draft stays as it was
        self.assertEqual([o for o, _ in ops[1:]], ["new", "listing"])
        self.assertEqual(out["effects"][2]["title"], "Playing weekend chess in Valencia")

    def test_a_listing_agent_that_cant_be_reached_leaves_no_listing_behind(self):
        stub = Stub([("create_listing", {"request": "chess"})], down=True)
        out = tour_agent.turn(stub, sample(), "Start a chess one", None)
        self.assertEqual(out["effects"], [])
        self.assertIn(tour_agent.UNREACHED, out["reply"])

    def test_paused_means_no_listing_turn_and_every_call_goes_through_call(self):
        seen = []
        stub = Stub([("create_listing", {"request": "chess"})])
        out = tour_agent.turn(stub, sample(), "Start a chess one", None,
                              call=lambda fn, *a, **kw: seen.append(fn.__name__) or fn(*a, **kw), check=lambda: "Paused for today.")
        self.assertEqual(out["effects"], [])
        self.assertIn("Paused for today.", out["reply"])
        self.assertEqual(seen, ["main_respond"])
        seen.clear()
        tour_agent.turn(stub, sample(), "Start a chess one", None, call=lambda fn, *a, **kw: seen.append(fn.__name__) or fn(*a, **kw))
        self.assertEqual(seen, ["main_respond", "respond"])

    def test_a_suggestion_starts_once(self):
        s = sample()
        s["offered_suggestion"] = {"seeking": "a chess partner", "city": "Valencia"}
        stub = Stub([("start_suggestion", {}), ("start_suggestion", {})])
        out = tour_agent.turn(stub, s, "yes", "suggest")
        self.assertEqual([e["op"] for e in out["effects"]], ["new", "listing", "suggestion_done"])
        self.assertEqual([ok for ok, _ in stub.results], [True, False])

    def test_at_most_a_few_new_listings_in_one_turn(self):
        stub = Stub([("create_listing", {"request": f"chess {n}"}) for n in range(tour_agent.MAX_NEW + 2)])
        out = tour_agent.turn(stub, sample(), "Lots", None)
        self.assertEqual(sum(e["op"] == "new" for e in out["effects"]), tour_agent.MAX_NEW)

    def test_odd_samples_are_refused_or_read_without_a_crash(self):
        odd = [{"listings": [{"id": "x", "draft": {"fields": "no"}, "intros": [1], "chat": "no"}], "info": [{"key": "a"}],
                "settings": [], "offered_suggestion": "x", "name": 5},
               {"listings": [{"id": "x", "draft": {"fields": [{"key": "seeking", "value": "a"}]}, "intros": [{"intro_id": 3}]}]}]
        for raw in odd:
            stub = Stub([("answer_match", {"intro_id": 3, "yes": True}), ("message_listing", {"listing_id": "x", "text": "hi"}),
                         ("start_suggestion", {}), ("update_info", {"items": "x", "remove": None})])
            out = tour_agent.turn(stub, raw, "hello", "x")
            self.assertIsInstance(out["reply"], str)

    def test_only_the_samples_own_ids_and_parts_and_the_reply_never_claims_more(self):
        stub = Stub([("delete_listing", {"listing_id": "someone-elses"}),
                     ("message_listing", {"listing_id": "nope", "text": "hi"}),
                     ("answer_match", {"intro_id": "i-nobody", "yes": True}),
                     ("set_listing_active", {"listing_id": "t-tennis", "active": False}),
                     ("take_opportunity", {"card_id": "x", "answers": []}),
                     ("set_view", {"reset": True}), ("set_opportunity_scope", {}),
                     ("answer_opportunity_question", {"yes": True}), ("start_suggestion", {})],
                    words="All done!")
        s = sample()
        s["listings"].append({"id": "t-tennis", "listed": False, "draft": None})
        out = tour_agent.turn(stub, s, "Do everything", None)
        self.assertEqual(out["effects"], [])
        self.assertTrue(all(not ok for ok, _ in stub.results))
        self.assertNotEqual(out["reply"], "All done!")  # main_agent.reply: what wasn't done, in fixed words
        self.assertIn("I couldn't delete that listing", out["reply"])

    def test_an_agent_that_cant_be_reached_says_so_with_what_was_done(self):
        class Down(Stub):
            def main_respond(self, conversation, user_text, first_name, context, run):
                super().main_respond(conversation, user_text, first_name, context, run)
                raise AgentUnavailable("down")
        stub = Down([("set_listing_active", {"listing_id": "t-movies", "active": False})])
        out = tour_agent.turn(stub, sample(), "Pause it", None)
        self.assertTrue(out["reply"].startswith(main_agent.UNAVAILABLE), out["reply"])
        self.assertIn("I paused", out["reply"])
        self.assertEqual([e["op"] for e in out["effects"]], ["active"])  # what was done is still made in the browser

    def test_no_agent_means_the_tours_own_words(self):
        self.assertEqual(tour_agent.turn(None, sample(), "hello", None), {"reply": None, "effects": [], "opened": []})
        for bad in (None, [], {"listings": "x"}, {"listings": [{}] * (tour_agent.MAX_LISTINGS + 1)}):
            with self.assertRaises(ValueError):
                tour_agent.turn(Stub(), bad, "hello", None)
        with self.assertRaises(ValueError):
            tour_agent.turn(Stub(), sample(), "   ", None)

    def test_a_context_that_isnt_the_samples_is_nothing_open(self):
        stub = Stub()
        tour_agent.turn(stub, sample(), "hello", "someone-elses-listing")
        self.assertEqual(stub.contexts[0][3], main_agent.context(tour_agent.sample_of(SAMPLE), None) + "\n" + tour_agent.TOUR_NOTE)

    def test_it_reads_nothing_of_any_session(self):
        """tour_agent keeps no state and takes no session: only the sample it is handed."""
        import inspect
        src = inspect.getsource(tour_agent)
        for word in ("APP", "SESSION", "import server", "from .server", ".board", "warden", ".slots", "persist", "open(", ".store", "global "):
            self.assertNotIn(word, src, word)


class TheRoute(Site):
    def test_signed_in_or_the_local_preview_only_and_nothing_of_the_account_changes(self):
        b, status, out = self.sign_up(email="ada@example.org", name="Ada")
        me = self.page(b.jar)
        stub = Stub([("create_listing", {"request": "chess"}), ("set_settings", {"always_close": True, "opportunities": None})])
        slot = next(s for s, st in self.app.slots.items() if st.person is not None and st.name == "Ada")
        settings = dict(self.app.slots[slot].settings) if hasattr(self.app.slots[slot], "settings") else None
        with mock.patch.object(self.app, "llm", stub):
            status, out = me.post("/me/tour/concierge", {"text": "Find me a chess partner", "context": "new",
                                                         "sample": SAMPLE})
            self.assertEqual(status, 200, out)
            self.assertEqual([e["op"] for e in out["effects"]], ["new", "listing", "settings"])
            self.assertEqual(self.app.slots[slot].listings, [])  # the account itself: untouched
            if settings is not None:
                self.assertEqual(dict(self.app.slots[slot].settings), settings)
            # From Belong's own pages only, and a bad body is refused.
            self.assertEqual(me.post("/me/tour/concierge", {"text": "x", "sample": SAMPLE},
                                     headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})[0], 403)
            self.assertEqual(me.post("/me/tour/concierge", {"text": "x", "sample": "nope"})[0], 400)
            # Signed out: only with the local tour preview on.
            self.assertEqual(self.page().post("/me/tour/concierge", {"text": "x", "sample": SAMPLE})[0], 401)
            with mock.patch.dict("os.environ", {"BELONG_TOUR_PREVIEW": "on", "BELONG_HOSTS": ""}):
                status, out = self.page().post("/me/tour/concierge", {"text": "x", "sample": SAMPLE})
                self.assertEqual(status, 200, out)
            with mock.patch.dict("os.environ", {"BELONG_TOUR_PREVIEW": "on", "BELONG_HOSTS": "app.belong.one"}):
                self.assertEqual(self.page().post("/me/tour/concierge", {"text": "x", "sample": SAMPLE})[0], 401)
        with mock.patch.object(self.app, "llm", None):
            status, out = me.post("/me/tour/concierge", {"text": "hello", "sample": SAMPLE})
            self.assertEqual((status, out["reply"]), (200, None))

    def test_one_turn_at_a_time_counted_and_recorded_as_the_accounts_own_agents_turns(self):
        b, status, out = self.sign_up(email="bea@example.org", name="Bea")
        me = self.page(b.jar)
        slot = next(s for s, st in self.app.slots.items() if st.person is not None and st.name == "Bea")
        st = self.app.slots[slot]
        account = self.app.account_of[slot]
        used = []

        class Counted(Stub):
            def main_respond(self, *a):
                from belong import usage
                usage.charge(1234)
                return super().main_respond(*a)
        with mock.patch.object(self.app, "llm", Counted([("create_listing", {"request": "chess"})])), \
                mock.patch.object(self.app, "ai_audit", True), mock.patch.object(self.app, "agent_sent", []):
            before = self.app._used_today(st)
            status, out = me.post("/me/tour/concierge", {"text": "chess", "sample": SAMPLE})
            self.assertEqual(status, 200, out)
            self.assertEqual(self.app._used_today(st) - before, 1234)
            self.assertEqual([r["method"] for r in self.app.agent_sent], ["main_respond", "respond"])
            server._TOUR_BUSY.add(account)
            try:
                self.assertEqual(me.post("/me/tour/concierge", {"text": "chess", "sample": SAMPLE})[0], 429)
            finally:
                server._TOUR_BUSY.discard(account)
            with mock.patch.object(self.app, "_paused", lambda s: True):
                self.assertEqual(me.post("/me/tour/concierge", {"text": "chess", "sample": SAMPLE})[0], 400)
            # A request that fails part-way still frees the account and counts what was used.
            with mock.patch.object(server.tour_agent, "turn", side_effect=ValueError("Bad request.")):
                self.assertEqual(me.post("/me/tour/concierge", {"text": "chess", "sample": SAMPLE})[0], 400)
            self.assertNotIn(account, server._TOUR_BUSY)


if __name__ == "__main__":
    unittest.main()
