"""Your info, suggestions and opportunities (SPEC §6.1; TRUST.md #46 to #49).

Your info is the person's own, cumulative from their listings and what they tell their agent: only their phone sees
it, never the board, the Matchmaker or the presenter's panel (a count only). Suggestions, on by default, are one line
built by the Warden from what K_CROWD different people near them show they look for. Opportunities, off until the
person turns them on, are real listings by other people looking for what their info says they could offer, found by the
Matchmaker's own rules and let out only through the checks an introduction passes; taking one makes a listing of their
own, through the entry check, and only a real introduction both say yes to connects them. And the phone's Belong tab
(demo.html, run with node): the grey Opportunities section, the suggestion footnote, the cards and Your info."""
from __future__ import annotations

import json
import re
import unittest

from belong import your_info
from belong.agent_llm import ClaudeAgent
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.schema import FIELD_REGISTRY, HIDDEN, K_CROWD, SHOWN, Field, Listing, Person
from belong.warden import Opportunity, Suggestion
from tests.test_agent_llm import ScriptedClient, reply, text
from tests.test_demo import _Page
from types import SimpleNamespace as NS

CITY, COUNTRY = "Ghent", "Belgium"
WANTED, THEY_ARE = "a bookbinding teacher", "a bookbinding student"
SECRET = "Glassworks Ltd"  # every wanter's hidden employer: never on anyone's phone


def f(key, value, visibility=SHOWN):
    return Field(key, value, visibility, FIELD_REGISTRY[key].sensitive)


def seed(s: DemoSession, n: int, prefix: str, seeking=WANTED, kind="other", extra=(), city=CITY) -> list:
    """n other people, each with an aged live listing looking for `seeking` in Ghent (the operator's seeded history)."""
    ids = []
    for i in range(n):
        pid = f"{prefix}{i}"
        fields = (f("first_name", f"Wren{i}"), f("age_band", "30-34"), f("city", city), f("country", COUNTRY),
                  f("kind", kind), f("seeking", seeking), f("offering", THEY_ARE), f("employer", SECRET, HIDDEN), *extra)
        listing = Listing(person_id=pid, intent_text="Looking for someone to teach me a craft in town.", exactness=0.5,
                          fields=fields, updated_at="2026-10-01T09:00:00Z")
        person = Person(id=pid, verified=True, age_band="30-34", created_at="2026-09-01T00:00:00Z")
        assert s.warden.admit(person, listing, s.board, history=True).accepted
        ids.append(pid)
    return ids


class InfoAgent:
    """A stand-in model agent for the info chat: it calls save_info with these items and replies."""

    def __init__(self, items, words="Thanks, I've noted that."):
        self.items, self.words, self.calls = items, words, []

    def respond(self, *a, **kw):
        raise AssertionError("not used here")

    def info_respond(self, conversation, user_text, first_name, so_far, save):
        self.calls.append(so_far)
        self.result = save({"items": self.items})
        return self.words


CRAFT = [{"name": "craft", "values": ["bookbinding"], "hidden": False}]


def session(items=CRAFT, wanters=K_CROWD + 2) -> DemoSession:
    s = DemoSession(seed=7, agent=InfoAgent(items))
    s.run_inline = True
    seed(s, wanters, "wr")
    s.clock.advance(days=1)  # the next day: the Warden's Demand (built once a day) counts them
    s.verify("A", "Ines", 34)
    return s


def live(s: DemoSession, slot="A", seeking="a chess partner", hidden=None) -> str:
    lid = s.new_listing(slot)
    fields = {"first_name": "Ines", "city": CITY, "country": COUNTRY, "kind": "other", "seeking": seeking,
              "offering": seeking}
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]
    rows += [{"key": k, "value": v, "visibility": HIDDEN} for k, v in (hidden or {}).items()]
    s.submit(slot, {"intent_text": f"Looking for {seeking} in Ghent.", "exactness": 0.5, "fields": rows}, lid)
    assert s.slots[slot].listing(lid).entry["accepted"], s.slots[slot].listing(lid).entry
    return lid


def tell(s: DemoSession, slot="A") -> None:
    s.info_message(slot, "I bind books by hand.")


class YourInfo(unittest.TestCase):
    def test_it_gathers_from_listings_each_value_once_and_keeps_hidden_hidden(self):
        s = session()
        live(s, hidden={"employer": "Acme Bindery", "religion": "Quaker"})
        live(s, seeking="a rowing partner")
        info = {i["key"]: i for i in s.phone_state("A")["info"]}
        self.assertEqual(info["city"]["values"], [CITY])  # once, though both listings say it
        self.assertEqual((info["employer"]["values"], info["employer"]["visibility"]), (["Acme Bindery"], HIDDEN))
        self.assertEqual((info["religion"]["visibility"], info["religion"]["sensitive"]), (HIDDEN, True))
        self.assertNotIn("seeking", info)  # what a listing is for is never about them
        # Several values are kept when listings differ.
        lid = s.new_listing("A")
        s.submit("A", {"intent_text": "Looking for a rowing partner in Antwerp.", "exactness": 0.5, "fields": [
            {"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": "Ines", "city": "Antwerp", "country": COUNTRY, "kind": "other", "seeking": "a rower",
             "offering": "a rower"}.items()]}, lid)
        self.assertEqual({i["key"]: i for i in s.phone_state("A")["info"]}["city"]["values"], [CITY, "Antwerp"])

    def test_a_sensitive_item_always_stays_hidden(self):
        s = session(items=[{"name": "religion", "values": ["Quaker"], "hidden": False}])
        tell(s)
        item = your_info.find(s.slots["A"].info, "religion")
        self.assertEqual(item["visibility"], HIDDEN)
        with self.assertRaises(DemoError):
            s.set_info_visibility("A", "religion", SHOWN)

    def test_items_can_be_switched_and_removed_and_a_removed_value_isnt_gathered_again(self):
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        s.set_info_visibility("A", "city", HIDDEN)
        self.assertEqual(your_info.find(s.slots["A"].info, "city")["visibility"], HIDDEN)
        s.remove_info("A", "employer")
        self.assertIsNone(your_info.find(s.phone_state("A")["info"] and s.slots["A"].info, "employer"))
        live(s, seeking="a rowing partner", hidden={"employer": "Acme Bindery"})
        self.assertIsNone(your_info.find(s.slots["A"].info, "employer"))  # from their listings: not again

    def test_the_model_agent_saves_only_what_the_rules_allow(self):
        agent = InfoAgent([*CRAFT, {"name": "partner", "values": ["call me on 0612345678"], "hidden": False},
                           {"name": "income", "values": ["high"], "hidden": False}], words="Saved it all!")
        s = DemoSession(seed=7, agent=agent)
        s.run_inline = True
        s.verify("A", "Ines", 34)
        tell(s)
        info = {i["key"]: i for i in s.slots["A"].info}
        self.assertEqual(info["me:craft"]["values"], ["bookbinding"])
        self.assertEqual(info["income_band"]["visibility"], HIDDEN)  # sensitive: hidden whatever the model said
        self.assertNotIn("me:partner", info)  # contact details are refused
        last = s.phone_state("A")["info_chat"][-1]["text"]
        self.assertNotIn("Saved it all", last)  # something was refused: the reply says what happened, not the model
        self.assertIn("couldn't add 'partner'", last)
        self.assertIn("Not added: 'partner'", agent.result)

    def test_the_rule_based_agent_reads_the_chat_too(self):
        s = DemoSession(seed=7, agent=None)
        s.run_inline = True
        s.verify("A", "Ines", 34)
        s.info_message("A", "Nothing much to say.")
        self.assertEqual(s.phone_state("A")["info_chat"][-1]["text"], your_info.NOTHING_ADDED)
        with self.assertRaises(DemoError):
            s.info_message("A", "  ")

    def test_both_model_agents_save_through_the_tool(self):
        tool = NS(type="tool_use", id="t1", name="save_info", input={"items": CRAFT})
        client = ScriptedClient(reply(text("Noted."), tool), reply(text("Anything else?")))
        saved = []
        out = ClaudeAgent(client=client).info_respond([], "I bind books.", "Ines", "Their info is empty so far.",
                                                      lambda args: saved.append(args) or "Added: Craft.")
        self.assertEqual((saved, out), ([{"items": CRAFT}], "Noted.\n\nAnything else?"))
        self.assertEqual(client.requests[0]["tools"][0]["name"], "save_info")
        answers = [{"choices": [{"message": {"content": "Noted.", "tool_calls": [
            {"id": "c1", "function": {"name": "save_info", "arguments": json.dumps({"items": CRAFT})}}]}}]},
                   {"choices": [{"message": {"content": ""}}]}]
        sent = []
        openai = OpenAIAgent(api_key="test", post=lambda url, payload, headers: sent.append(payload) or answers.pop(0))
        saved = []
        self.assertEqual(openai.info_respond([], "I bind books.", "Ines", "", lambda a: saved.append(a) or "ok"), "Noted.")
        self.assertEqual((saved, sent[0]["tools"][0]["function"]["name"]), ([{"items": CRAFT}], "save_info"))

    def test_only_their_own_phone_sees_it_and_the_presenter_only_a_count(self):
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        tell(s)
        state = s.state()
        self.assertIn("Acme Bindery", json.dumps(state["phones"]["A"]))
        self.assertNotIn("bookbinding", json.dumps(state["phones"]["B"]))
        room = json.dumps(state["room"])
        self.assertNotIn("bookbinding", room)  # what they told their agent: on no listing, so nowhere but their phone
        self.assertEqual(state["room"]["your_info"], [{"slot": "A", "name": "Ines", "items": 4, "opportunities": False}])
        self.assertFalse(any(f.key == "me:craft" for l in s.board.listings() for f in l.fields))  # never on the board


class Suggestions(unittest.TestCase):
    def test_on_by_default_built_by_the_warden_from_the_crowd(self):
        s = session()
        self.assertTrue(s.phone_state("A")["tab"]["suggestions"])
        live(s)
        self.assertIsNone(s.phone_state("A")["suggestion"])  # nothing in their info fits yet
        tell(s)
        self.assertEqual(s.phone_state("A")["suggestion"], {"seeking": WANTED, "city": CITY})
        self.assertEqual(len(s.outputs["suggestions"]), 1)
        self.assertIn("suggestion", [r["check"] for r in s.slots["A"].receipts])
        self.assertTrue(s._leak_report()["ok"], s._leak_report()["findings"])

    def test_fewer_than_the_crowd_or_listings_too_new_suggest_nothing(self):
        s = session(wanters=K_CROWD - 1)
        live(s)
        tell(s)
        self.assertIsNone(s.phone_state("A")["suggestion"])

    def test_not_what_they_already_offer_dismissable_and_off_in_settings(self):
        s = session()
        live(s)
        tell(s)
        self.assertIsNotNone(s.phone_state("A")["suggestion"])
        s.dismiss_suggestion("A")
        self.assertIsNone(s.phone_state("A")["suggestion"])
        t = session()
        tell(t)
        live(t, seeking="a bookbinding teacher")  # they offer it already
        self.assertIsNone(t.phone_state("A")["suggestion"])
        u = session()
        live(u)
        tell(u)
        u.set_tab("A", {"suggestions": False})
        self.assertIsNone(u.phone_state("A")["suggestion"])

    def test_starting_a_listing_from_it_prefills_what_they_offer_and_nothing_goes_live(self):
        s = session()
        live(s)
        tell(s)
        s.phone_state("A")
        lid = s.start_suggested("A")
        mine = s.slots["A"].listing(lid)
        offering = next(r for r in mine.draft["fields"] if r["key"] == "offering")
        self.assertEqual((offering["value"], lid in s.board), (WANTED, False))
        self.assertIn("wanted in Ghent", mine.chat[0]["text"])

    def test_the_audit_finds_a_suggestion_the_crowd_doesnt_back(self):
        s = session()
        live(s)
        tell(s)
        s.phone_state("A")
        good = s.outputs["suggestions"][0]
        forged = [{**good, "seeking": "a lute maker"}, {**good, "count": 30}]
        report = leak_report(s.board, [], [], [], [], [], set(), {}, K_CROWD, 15, suggestions=forged)
        self.assertEqual([x["audit"] for x in report["findings"]], ["A9", "A9"])
        self.assertTrue(leak_report(s.board, [], [], [], [], [], set(), {}, K_CROWD, 15, suggestions=[good])["ok"])


class Opportunities(unittest.TestCase):
    def test_off_by_default(self):
        s = session()
        live(s)
        tell(s)
        state = s.phone_state("A")
        self.assertEqual((state["tab"]["opportunities"], state["opportunities"]), (False, []))
        self.assertEqual(s.outputs["opportunities"], [])

    def test_cards_show_only_what_the_listing_shows_never_a_hidden_detail(self):
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        tell(s)
        s.set_tab("A", {"opportunities": True})
        cards = s.phone_state("A")["opportunities"]
        self.assertEqual(len(cards), 3)
        for card in cards:
            self.assertEqual(card["view"]["fields"]["seeking"], WANTED)
            self.assertNotIn("employer", card["view"]["fields"])
            self.assertTrue(card["view"]["reason"])
            self.assertNotRegex(card["id"], r"^wr")  # never the other listing's id
        phone = json.dumps(s.phone_state("A"))
        self.assertNotIn(SECRET, phone)
        self.assertNotIn("Acme Bindery", json.dumps(cards))
        self.assertEqual(len(s.outputs["opportunities"]), 3)
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["opportunities"], 3)

    def test_never_dating_never_their_own_and_only_what_fits_their_info(self):
        s = session(wanters=0)
        seed(s, 5, "dt", kind="dating")
        seed(s, 5, "far", seeking="a canoe repairer")
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        self.assertEqual(s.phone_state("A")["opportunities"], [])

    def test_taking_one_makes_a_listing_of_theirs_and_the_other_person_still_says_yes(self):
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        tell(s)
        s.set_tab("A", {"opportunities": True})
        card = s.phone_state("A")["opportunities"][0]
        lid = s.take_opportunity("A", card["id"])
        state = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual((state["title"], state["listed"]), (f"{WANTED}, from an opportunity", True))
        made = s.board.listing(lid)
        self.assertEqual((made.shown()["offering"], made.shown()["seeking"]), (WANTED, THEY_ARE))
        self.assertNotIn("employer", made.shown())  # nothing hidden made shown
        self.assertNotIn(card["id"], [c["id"] for c in s.phone_state("A")["opportunities"]])
        s.run_matchmaker()
        intros = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)["intros"]
        self.assertTrue(intros)
        self.assertTrue(all(i["status"] == "pending" for i in intros))  # an introduction, nothing more
        self.assertFalse(s.connections)
        self.assertTrue(s._leak_report()["ok"], s._leak_report()["findings"])

    def test_dismissed_stays_dismissed(self):
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        first = s.phone_state("A")["opportunities"][0]["id"]
        s.dismiss_opportunity("A", first)
        live(s, seeking="a rowing partner")  # the board changes: worked out again
        self.assertNotIn(first, [c["id"] for c in s.phone_state("A")["opportunities"]])
        with self.assertRaises(DemoError):
            s.take_opportunity("A", first)

    def test_what_their_info_lacks_is_asked_first_and_nothing_goes_live(self):
        from tests.helpers import detail
        s = session(wanters=0)
        seed(s, 3, "yr", extra=(detail("binding style", "coptic", about="them"),))
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        card = s.phone_state("A")["opportunities"][0]
        self.assertEqual(card["missing"], ["Binding style"])
        lid = s.take_opportunity("A", card["id"])
        self.assertNotIn(lid, s.board)
        self.assertIn("binding style", s.slots["A"].listing(lid).chat[0]["text"])

    def test_the_audit_finds_a_card_that_shows_a_hidden_detail(self):
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        s.phone_state("A")
        good = s.outputs["opportunities"][0]
        forged = json.loads(json.dumps(good))
        forged["view"]["fields"]["employer"] = SECRET
        report = leak_report(s.board, [], [], [], [], [], set(), {}, K_CROWD, 15, opportunities=[forged])
        self.assertIn("A10", [x["audit"] for x in report["findings"]])
        self.assertTrue(leak_report(s.board, [], [], [], [], [], set(), {}, K_CROWD, 15, opportunities=[good])["ok"])

    def test_only_the_warden_makes_them(self):
        with self.assertRaises(PermissionError):
            Suggestion(object(), "p", "t", 1, "a", "b", "c")
        with self.assertRaises(PermissionError):
            Opportunity(object(), "p", "q", 1, {"fields": {}, "reason": ""})


class OnThePhone(_Page, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        tell(s)
        cls.off = json.loads(json.dumps(s.state()))
        s.set_tab("A", {"opportunities": True})
        cls.on = json.loads(json.dumps(s.state()))

    def page(self, state, then="var out = phone('A');"):
        return self.run_page(f"""S = {json.dumps(state)}; go("A", "belong"); {then}
console.log(JSON.stringify({{ out }}));""")["out"]

    def test_the_belong_tab_has_the_footnote_and_the_grey_section_off(self):
        html = self.page(self.off)
        self.assertIn("A bookbinding teacher is wanted in Ghent.", html)
        self.assertIn("startSuggested('A')", html)
        self.assertLess(html.index("suggest-line"), html.index('class="opps off"'))
        section = html[html.index('class="opps off"'):]
        self.assertIn(">Opportunities</h2>", section)
        self.assertIn('class="btn secondary sm" onclick="setTab(\'A\',\'opportunities\',true)">Turn on opportunities', section)
        self.assertNotIn("Interested?", html)

    def test_on_the_cards_and_a_way_to_turn_it_off(self):
        html = self.page(self.on)
        section = html[html.index('class="opps"'):]
        self.assertEqual(section.count("Interested?"), 3)
        self.assertIn("See your info", section)
        self.assertIn("setTab('A','opportunities',false)", section)
        self.assertNotIn(SECRET, html)
        # Coral is the one action colour: every button in the section is secondary or ghost.
        self.assertEqual(re.findall(r'class="btn(?! (?:secondary|ghost))[^"]*"', section), [])

    def test_your_info_shows_hidden_items_in_the_red_band(self):
        html = self.page(self.on, "openView('A', 'info'); var out = phone('A');")
        self.assertIn("Your info", html)
        band = html[html.index('class="hidden-band info-hidden"'):]
        self.assertIn("Acme Bindery", band)
        self.assertIn("Used for matching, never shown", band)
        self.assertIn("Tell your agent more about you", html)


if __name__ == "__main__":
    unittest.main()
