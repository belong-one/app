"""Your info, suggestions and opportunities (SPEC §6.1; TRUST.md #46 to #49).

Your info is the person's main profile, what they set on it and tell their agent (never written back from a listing): only their phone sees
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
from dataclasses import replace
from unittest import mock

from belong import your_info
from belong.agent_llm import ClaudeAgent
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.schema import FIELD_REGISTRY, HIDDEN, K_CROWD, OPPORTUNITIES_MAX, OPPORTUNITIES_PER_DAY, SHOWN, Field, Listing, Person
from belong.warden import Opportunity, Suggestion
from tests.helpers import gender_on, profile_from_listings
from tests.test_agent_llm import ScriptedClient, reply, text
from tests.test_demo import _Page
from types import SimpleNamespace as NS
from tests.helpers import born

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
        person = Person(id=pid, verified=True, age_band="30-34", created_at="2026-09-01T00:00:00Z",
                        gender=gender_on(listing))
        assert s.warden.admit(person, listing, s.board, history=True).accepted
        ids.append(pid)
    return ids


class InfoAgent:
    """A stand-in model agent for the info chat: it calls save_info with these items and replies."""

    def __init__(self, items, words="Thanks, I've noted that.", remove=()):
        self.items, self.words, self.calls, self.remove = items, words, [], list(remove)

    def respond(self, *a, **kw):
        raise AssertionError("not used here")

    def info_respond(self, conversation, user_text, first_name, so_far, save):
        self.calls.append(so_far)
        self.result = save({"items": self.items, "remove": self.remove})
        return self.words


CRAFT = [{"name": "craft", "values": ["bookbinding"], "hidden": False}]


def session(items=CRAFT, wanters=K_CROWD + 2) -> DemoSession:
    s = DemoSession(seed=7, agent=InfoAgent(items))
    s.run_inline = True
    seed(s, wanters, "wr")
    s.clock.advance(days=1)  # the next day: the Warden's Demand (built once a day) counts them
    s.verify("A", "Ines", born(34), "woman")
    return s


def live(s: DemoSession, slot="A", seeking="a chess partner", hidden=None, profile=True) -> str:
    lid = s.new_listing(slot)
    fields = {"first_name": "Ines", "city": CITY, "country": COUNTRY, "kind": "other", "seeking": seeking,
              "offering": seeking}
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]
    rows += [{"key": k, "value": v, "visibility": HIDDEN} for k, v in (hidden or {}).items()]
    s.submit(slot, {"intent_text": f"Looking for {seeking} in Ghent.", "exactness": 0.5, "fields": rows}, lid)
    assert s.slots[slot].listing(lid).entry["accepted"], s.slots[slot].listing(lid).entry
    if profile:
        profile_from_listings(s, slot, lid)  # the person puts where they live on their main profile
    return lid


def tell(s: DemoSession, slot="A") -> None:
    s.info_message(slot, "I bind books by hand.")


def start_matching(s: DemoSession, slot: str, lid: str) -> None:
    """Start matching from the listing's draft, as the phone sends it (demo.html submit)."""
    d = s.slots[slot].listing(lid).draft
    keep = ("about", "name", "compare", "steps", "required")
    fields = [{"key": f["key"], "value": f["value"], "visibility": f["visibility"], "confirmed": bool(f.get("confirmed")),
               **({k: f[k] for k in keep if k in f} if ":" in f["key"] else {})}
              for f in d["fields"] if f.get("enabled", True) and f.get("value") not in (None, "", [])]
    s.submit(slot, {"intent_text": d["intent_text"], "exactness": d["exactness"], "fields": fields}, lid)


class AboutThemNotTheListing(unittest.TestCase):
    def test_their_info_has_what_is_about_them_never_what_belongs_to_one_listing(self):
        """From a listing, their info takes personal facts (where they live) and what they told its agent about
        themselves; never what that listing offers or looks for, how far it travels, or its own details (a level), and
        never their gender: it is an account fact from the ID check, shown beside their info, never one of its items."""
        draft = {"kind": "other", "about_me": ["plays harp"], "fields": [
            {"key": "city", "value": "Oslo", "visibility": SHOWN},
            {"key": "gender", "value": "woman", "visibility": SHOWN},
            {"key": "offering", "value": "a harp duet partner", "visibility": SHOWN},
            {"key": "seeking", "value": "a harp duet partner", "visibility": SHOWN},
            {"key": "travel", "value": "Same city", "visibility": SHOWN},
            {"key": "me:level", "value": ["advanced"], "visibility": SHOWN}]}
        info = []
        your_info.absorb(info, your_info.rows_of(draft))
        self.assertEqual(sorted(i["key"] for i in info), sorted(["city", your_info.ABOUT_ME]))
        self.assertTrue(your_info.fit("a harp tutor", info))  # what they do, from what they said about themselves


class AboutMe(unittest.TestCase):
    def test_what_they_tell_the_listings_agent_about_themselves_reaches_their_info_and_fits(self):
        """The listing agent's save has a required about_me: what the person said about themselves (a hobby, a skill),
        kept for their own info only, never a field of the listing; anything sensitive or with contact details is
        dropped."""
        from belong.agent_llm import UPDATE_LISTING_TOOL, _about_me
        self.assertIn("about_me", UPDATE_LISTING_TOOL["input_schema"]["required"])
        self.assertEqual(_about_me(["kayaking", "speaks Danish", "call me on 0612345678", "Catholic", 7]),
                         ["kayaking", "speaks Danish"])
        draft = {"kind": "other", "about_me": ["kayaking"], "fields": [{"key": "city", "value": "Oslo", "visibility": SHOWN}]}
        info = []
        your_info.absorb(info, your_info.rows_of(draft))
        self.assertEqual(your_info.find(info, your_info.ABOUT_ME)["values"], ["kayaking"])
        self.assertTrue(your_info.fit("a kayaking partner", info))
        self.assertFalse(any(f["key"] == your_info.ABOUT_ME for f in draft["fields"]))  # never on the listing


class WhatTheRequestShares(unittest.TestCase):
    def test_a_shared_detail_their_info_says_is_carried_and_one_it_doesnt_is_asked(self):
        """A listing whose request both people share something ("both", e.g. its subject): the would-be listing shares
        it when the person's info shows that very value, and otherwise their agent asks for it first (never a guess from
        words in common)."""
        other = Listing(person_id="o1", intent_text="Looking for a harp tutor.", exactness=0.5, owner_id="o1",
                        updated_at="2026-10-01T00:00:00Z", fields=(
            Field("city", "Oslo", SHOWN, False), Field("country", "Norway", SHOWN, False),
            Field("seeking", "a harp tutor", SHOWN, False), Field("offering", "a harp student", SHOWN, False),
            Field("both:subject", ("harp",), SHOWN, False, "same", (), True)))
        plays = [{"key": "me:about me", "label": "About me", "values": ["Harp"], "sensitive": False, "vis": {}}]
        cand, _ = your_info.candidate(other, plays, "me1", "Ines", "30-34", "c1", "2026-10-20T09:00:00Z")
        self.assertEqual([list(f.strings()) for f in cand.fields if f.key == "both:subject"], [["harp"]])
        self.assertEqual(your_info.missing_wishes(other, plays), [])
        cooks = [{"key": "me:about me", "label": "About me", "values": ["plays harp"], "sensitive": False, "vis": {}}]
        self.assertEqual([f.key for f in your_info.missing_wishes(other, cooks)], ["both:subject"])


    def test_a_shared_detail_carries_only_the_values_their_info_shows(self):
        """A "both" detail of several values, one of which their info shows: the would-be listing (and so the draft
        made from it) shares that one only, never a value the person never gave."""
        other = Listing(person_id="o1", intent_text="Looking for a study partner.", exactness=0.5, owner_id="o1",
                        updated_at="2026-10-01T00:00:00Z", fields=(
            Field("city", "Oslo", SHOWN, False), Field("country", "Norway", SHOWN, False),
            Field("seeking", "a study partner", SHOWN, False), Field("offering", "a study partner", SHOWN, False),
            Field("both:subject", ("geology", "astronomy"), SHOWN, False, "same", (), True)))
        info = [{"key": "me:about me", "label": "About me", "values": ["Astronomy"], "sensitive": False, "vis": {}}]
        cand, rows = your_info.candidate(other, info, "me1", "Ines", "30-34", "c1", "2026-10-20T09:00:00Z")
        self.assertEqual([list(f.strings()) for f in cand.fields if f.key == "both:subject"], [["astronomy"]])
        draft = your_info.draft_of(cand, rows, "Ines", "30-34")
        self.assertEqual([f["value"] for f in draft["fields"] if f["key"] == "both:subject"], [["astronomy"]])


class TheirPlaceForACard(unittest.TestCase):
    def _other(self, city, country, seeking="a tile setter"):
        return Listing(person_id="o1", intent_text="Looking for someone.", exactness=0.5, owner_id="o1",
                       updated_at="2026-10-01T00:00:00Z", fields=(
            Field("city", city, SHOWN, False), Field("country", country, SHOWN, False),
            Field("kind", "other", SHOWN, False), Field("seeking", seeking, SHOWN, False),
            Field("offering", "a homeowner", SHOWN, False)))

    def test_the_would_be_listing_takes_the_place_of_theirs_that_is_near(self):
        """With several places in their info, the would-be listing takes the one the other listing is near (the rule
        looks admits it by), not simply the first: a listing near their second city is tried from that city."""
        info = [{"key": "city", "label": "City", "values": ["Lyon", "Paris"], "sensitive": False, "vis": {}},
                {"key": "country", "label": "Country", "values": ["France"], "sensitive": False, "vis": {}}]
        cand, _ = your_info.candidate(self._other("Versailles", "France"), info, "me1", "Ines", "30-34", "c1",
                                      "2026-10-20T09:00:00Z")
        self.assertEqual(cand.shown()["city"], "Paris")
        self.assertEqual(cand.shown()["country"], "France")

    def test_the_persons_scope_is_read_before_the_cut(self):
        """looks reads the person's own scope (keep) before it cuts to OPPORTUNITY_LOOKS, so listings their scope
        leaves out never take the places of ones it keeps."""
        from belong.matching.marketboard import Marketboard
        board = Marketboard()
        n = your_info.OPPORTUNITY_LOOKS
        for i in range(n + 3):
            pid = f"o{i}"
            seeking = "a tile setter" if i < n else "a bookbinder"
            board.put(Person(id=pid, verified=True, age_band="30-34", created_at="2026-09-01T00:00:00Z"),
                      replace(self._other("Ghent", "Belgium", seeking), person_id=pid, owner_id=pid))
        info = [{"key": "city", "label": "City", "values": ["Ghent"], "sensitive": False, "vis": {}},
                {"key": "country", "label": "Country", "values": ["Belgium"], "sensitive": False, "vis": {}}]
        keep = lambda shown: shown.get("seeking") == "a bookbinder"
        self.assertEqual(sorted(your_info.looks(board, "me1", info, keep=keep)), ["o30", "o31", "o32"])


class TheListingAgentStartsFromIt(unittest.TestCase):
    def test_a_new_listings_agent_is_told_to_start_from_their_info(self):
        """Their own info (their main profile) goes to their own listing's agent to start the listing from: each item
        that fits, as it is, with its shown or hidden choice; nothing of it is put on the listing by the app before the
        agent's save."""
        from belong.agent_llm import profile_so_far
        s = session()
        tell(s)
        st = s.slots["A"]
        s.phone_state("A")  # a view of their phone gathers nothing into their info
        said = profile_so_far({"your_info": your_info.info_so_far(st.info)})
        self.assertIn("bookbinding", said)
        self.assertIn("Start from it", said)
        self.assertIn("never changes their main profile", said)
        lid = s.new_listing("A")
        self.assertIsNone(s.slots["A"].listing(lid).draft)  # nothing put on the listing by the app


class TheInfoChatTakesThingsOut(unittest.TestCase):
    def test_asked_to_take_a_value_out_it_does_and_says_only_what_happened(self):
        """The info agent can take an item or one of its values out (remove), as the trash button does; and its reply
        never claims a change its save didn't make."""
        s = session()
        tell(s)
        st = s.slots["A"]
        s.phone_state("A")  # a view of their phone gathers nothing into their info
        s.llm = InfoAgent([{"name": "craft", "values": ["marbling"], "hidden": False}])
        s.info_message("A", "I also do marbling.")
        self.assertEqual(sorted(your_info.find(st.info, "me:craft")["values"]), ["bookbinding", "marbling"])
        s.llm = InfoAgent([], words="Done, it's gone.", remove=[{"name": "Craft", "value": "marbling"}])
        s.info_message("A", "take marbling out")
        self.assertEqual(your_info.find(st.info, "me:craft")["values"], ["bookbinding"])
        s.llm = InfoAgent([{"name": "craft", "values": ["bookbinding"], "hidden": False}], words="Removed it for you.")
        s.info_message("A", "it's still there")  # a save that changed nothing: its words aren't used
        self.assertNotEqual(st.info_chat[-1]["text"], "Removed it for you.")
        s.llm = InfoAgent([], words="Gone.", remove=[{"name": "craft", "value": ""}])
        s.info_message("A", "remove craft altogether")
        self.assertIsNone(your_info.find(st.info, "me:craft"))
        s.phone_state("A")  # a view of their phone gathers nothing into their info
        self.assertIsNone(your_info.find(st.info, "me:craft"))  # not gathered back


    def test_a_removal_without_a_string_value_takes_out_nothing_and_is_said_as_not_done(self):
        """Only an empty or blank value means the whole item: a removal with no value, or one that isn't a string, is
        never guessed as the whole item; it takes out nothing, and the reply says so in fixed words."""
        s = session()
        tell(s)
        st = s.slots["A"]
        info = [dict(i) for i in st.info]
        for asked in ({"name": "craft"}, {"name": "craft", "value": None}, {"name": "craft", "value": 5}):
            self.assertEqual(your_info.removals_from_model({"remove": [asked]}, info), [])
            s.llm = InfoAgent([], words="Gone.", remove=[asked])
            s.info_message("A", "take craft out")
            self.assertEqual(your_info.find(st.info, "me:craft")["values"], ["bookbinding"])
            self.assertEqual(st.info_chat[-1]["text"], "I couldn't take 'craft' out: your info doesn't have it.")
        self.assertEqual(your_info.removals_from_model({"remove": [{"name": "craft", "value": " "}]}, info),
                         [("me:craft", None)])

    def test_what_it_couldnt_take_out_or_read_is_named_never_dropped(self):
        """A removal that matches nothing, and an item with no name, are each said as not done, to the model and in the
        reply, so the model's own "all done" never shows over them."""
        s = session()
        tell(s)
        st = s.slots["A"]
        s.llm = InfoAgent([{"name": "language", "values": ["Dutch"], "hidden": False}], words="Added Dutch, removed chess.",
                          remove=[{"name": "chess", "value": ""}])
        s.info_message("A", "I speak Dutch, and take chess out")
        self.assertEqual(your_info.find(st.info, "me:language")["values"], ["Dutch"])
        said = st.info_chat[-1]["text"]
        self.assertNotIn("removed chess", said)
        self.assertIn("I couldn't take 'chess' out: your info doesn't have it.", said)
        self.assertIn("Not in their info, so not taken out: 'chess'.", s.llm.result)
        s.llm = InfoAgent([{"values": ["x"], "hidden": False}, "odd"], words="All saved.")
        s.info_message("A", "something")
        self.assertNotEqual(st.info_chat[-1]["text"], "All saved.")
        self.assertIn(f"{your_info.UNNAMED!r}: {your_info.NO_NAME}", st.info_chat[-1]["text"])
        self.assertIn(f"Not added: {your_info.UNNAMED!r}", s.llm.result)


class EditingAnItem(unittest.TestCase):
    def test_a_row_is_edited_as_a_whole_and_held_to_the_same_rules(self):
        """Editing one row of their info: its values become the new ones on the same side, held to the rules (no
        contact details), the old ones not gathered back; no values at all removes it."""
        s = session()
        tell(s)
        st = s.slots["A"]
        s.phone_state("A")  # a view of their phone gathers nothing into their info
        s.edit_info("A", "me:craft", SHOWN, ["letterpress", "marbling"])
        self.assertEqual(sorted(your_info.find(st.info, "me:craft")["values"]), ["letterpress", "marbling"])
        with self.assertRaises(DemoError):
            s.edit_info("A", "me:craft", SHOWN, ["call me on 0612345678"])
        s.phone_state("A")  # a view of their phone gathers nothing into their info
        self.assertNotIn("bookbinding", your_info.find(st.info, "me:craft")["values"])
        s.edit_info("A", "me:craft", SHOWN, [])
        self.assertIsNone(your_info.find(st.info, "me:craft"))


class YourInfo(unittest.TestCase):
    def test_from_listings_only_as_the_person_puts_it_there_each_value_once_and_hidden_kept(self):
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
        # A listing never writes to the main profile by itself (TRUST.md #46).
        self.assertEqual({i["key"]: i for i in s.phone_state("A")["info"]}["city"]["values"], [CITY])
        profile_from_listings(s, "A", lid)  # put there by the person: both values kept
        self.assertEqual({i["key"]: i for i in s.phone_state("A")["info"]}["city"]["values"], [CITY, "Antwerp"])

    def test_a_sensitive_item_always_stays_hidden(self):
        s = session(items=[{"name": "religion", "values": ["Quaker"], "hidden": False}])
        tell(s)
        item = your_info.find(s.slots["A"].info, "religion")
        self.assertEqual(your_info.values_at(item, HIDDEN), ["Quaker"])
        with self.assertRaises(DemoError):
            s.set_info_visibility("A", "religion", SHOWN)

    def test_items_can_be_switched_and_removed_and_a_removed_value_isnt_gathered_again(self):
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        s.set_info_visibility("A", "city", HIDDEN)
        self.assertEqual(your_info.values_at(your_info.find(s.slots["A"].info, "city"), SHOWN), [])
        s.remove_info("A", "employer")
        self.assertIsNone(your_info.find(s.phone_state("A")["info"] and s.slots["A"].info, "employer"))
        live(s, seeking="a rowing partner", hidden={"employer": "Acme Bindery"}, profile=False)
        self.assertIsNone(your_info.find(s.slots["A"].info, "employer"))  # a listing never writes it back

    def test_the_model_agent_saves_only_what_the_rules_allow(self):
        agent = InfoAgent([*CRAFT, {"name": "partner", "values": ["call me on 0612345678"], "hidden": False},
                           {"name": "income", "values": ["high"], "hidden": False}], words="Saved it all!")
        s = DemoSession(seed=7, agent=agent)
        s.run_inline = True
        s.verify("A", "Ines", born(34), "woman")
        tell(s)
        info = {i["key"]: i for i in s.slots["A"].info}
        self.assertEqual(info["me:craft"]["values"], ["bookbinding"])
        self.assertEqual(your_info.values_at(info["income_band"], SHOWN), [])  # sensitive: hidden whatever the model said
        self.assertNotIn("me:partner", info)  # contact details are refused
        last = s.phone_state("A")["info_chat"][-1]["text"]
        self.assertNotIn("Saved it all", last)  # something was refused: the reply says what happened, not the model
        self.assertIn("couldn't add 'partner'", last)
        self.assertIn("Not added: 'partner'", agent.result)

    def test_the_rule_based_agent_reads_the_chat_too(self):
        s = DemoSession(seed=7, agent=None)
        s.run_inline = True
        s.verify("A", "Ines", born(34), "woman")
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
        report = leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, suggestions=forged)
        self.assertEqual([x["audit"] for x in report["findings"]], ["A9", "A9"])
        self.assertTrue(leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, suggestions=[good])["ok"])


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
        self.assertEqual(len(cards), OPPORTUNITIES_MAX)
        for card in cards:
            self.assertEqual(card["view"]["fields"]["seeking"], WANTED)
            self.assertNotIn("employer", card["view"]["fields"])
            self.assertTrue(card["view"]["reason"])
            self.assertNotRegex(card["id"], r"^wr")  # never the other listing's id
        phone = json.dumps(s.phone_state("A"))
        self.assertNotIn(SECRET, phone)
        self.assertNotIn("Acme Bindery", json.dumps(cards))
        self.assertEqual(len(s.outputs["opportunities"]), OPPORTUNITIES_MAX)
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["opportunities"], OPPORTUNITIES_MAX)

    def test_never_dating_never_their_own_and_only_what_fits_their_info(self):
        s = session(wanters=0)
        seed(s, 5, "dt", kind="dating")
        seed(s, 5, "far", seeking="a canoe repairer")
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        self.assertEqual(s.phone_state("A")["opportunities"], [])

    def test_taking_one_is_a_direct_match_and_the_other_person_still_says_yes(self):
        """"Interested?" makes a listing of theirs live through the entry check, sends that one listing a match
        through the Warden's introduction check with their yes already given, and connects nobody until the other
        person says yes too. Nothing hidden is made shown."""
        s = session()
        live(s, hidden={"employer": "Acme Bindery"})
        tell(s)
        s.set_tab("A", {"opportunities": True})
        card = s.phone_state("A")["opportunities"][0]
        about = s._card(s.slots["A"], card["id"])[3]
        lid = s.take_opportunity("A", card["id"])
        state = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual((state["title"], state["listed"]), (f"{WANTED}, from an opportunity", True))
        made = s.board.listing(lid)
        self.assertEqual((made.shown()["offering"], made.shown()["seeking"]), (WANTED, THEY_ARE))
        self.assertNotIn("employer", made.shown())  # nothing hidden made shown
        intros = [s.intros[i] for i in s.slots["A"].listing(lid).intro_ids]
        self.assertEqual([{i.person_a, i.person_b} for i in intros], [{lid, about}])  # with that one listing
        self.assertTrue(s.decisions[(intros[0].intro_id, lid)])  # their tap is their yes
        # Connected only if the other person (here a simulated one, who answers for themselves) says yes too.
        self.assertEqual(bool(s.connections), s.decisions.get((intros[0].intro_id, about)) is True)
        self.assertNotIn(card["id"], [c["id"] for c in s.phone_state("A")["opportunities"]])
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

    def test_picking_what_they_wish_for_on_the_card_makes_it_a_direct_match(self):
        """What their listing wishes for that the person's info lacks is picked on the card, from that listing's own
        values: it goes into their info and Interested is a direct match; a value of their own making is refused."""
        from tests.helpers import detail
        s = session(wanters=0)
        seed(s, 3, "yr", extra=(detail("binding style", "coptic", about="them"),))
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        card = s.phone_state("A")["opportunities"][0]
        with self.assertRaises(DemoError):
            s.take_opportunity("A", card["id"], {"binding style": "anything I like"})
        lid = s.take_opportunity("A", card["id"], {"binding style": "coptic"})
        self.assertIn(lid, s.board)  # live at once
        self.assertTrue(s.slots["A"].listing(lid).intro_ids)  # and the match went out
        self.assertIn("coptic", your_info.find(s.slots["A"].info, "me:binding style")["values"])

    def test_a_card_that_no_longer_passes_changes_nothing_in_their_info(self):
        """What they picked on a card that isn't open any more is never kept: the refusal means nothing happened."""
        from unittest import mock
        from tests.helpers import detail
        s = session(wanters=0)
        seed(s, 3, "yr", extra=(detail("binding style", "coptic", about="them"),))
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        card = s.phone_state("A")["opportunities"][0]
        st = s.slots["A"]
        before = json.dumps((st.info, sorted(map(str, st.info_removed)), st.info_rev), default=str)
        with mock.patch.object(s, "_opportunity", lambda *a, **k: None), self.assertRaises(DemoError):
            s.take_opportunity("A", card["id"], {"binding style": "coptic"})
        self.assertIsNone(your_info.find(st.info, "me:binding style"))
        self.assertEqual(json.dumps((st.info, sorted(map(str, st.info_removed)), st.info_rev), default=str), before)

    def test_the_audit_finds_a_card_that_shows_a_hidden_detail(self):
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        s.phone_state("A")
        good = s.outputs["opportunities"][0]
        forged = json.loads(json.dumps(good))
        forged["view"]["fields"]["employer"] = SECRET
        report = leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, opportunities=[forged])
        self.assertIn("A10", [x["audit"] for x in report["findings"]])
        self.assertTrue(leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, opportunities=[good])["ok"])

    def test_only_the_warden_makes_them(self):
        with self.assertRaises(PermissionError):
            Suggestion(object(), "p", "t", 1, "a", "b", "c")
        with self.assertRaises(PermissionError):
            Opportunity(object(), "p", "q", 1, {"fields": {}, "reason": ""})


class Limits(unittest.TestCase):
    """A card is a look at someone's profile: only with a live listing of one's own, a few new listings a day whatever
    one dismisses or rewrites in one's info, each counted against that listing's daily introduction limit."""

    PLACE = [{"name": "city", "values": [CITY], "hidden": False}, {"name": "country", "values": [COUNTRY], "hidden": False}]

    def test_no_cards_without_a_live_active_listing_of_their_own(self):
        s = session(items=CRAFT + self.PLACE)
        s.set_tab("A", {"opportunities": True})
        tell(s)  # their info alone says where they are and what they do
        self.assertEqual(s.phone_state("A")["opportunities"], [])
        # The Warden refuses it too, not only the phone's search.
        with mock.patch.object(your_info, "has_live_listing", lambda board, person_id: True):
            s.slots["A"].opportunities = (None, [])
            self.assertEqual(s.phone_state("A")["opportunities"], [])
        refused = {(r.check, r.result) for r in s.warden.receipts}
        self.assertTrue({("opportunity_own_listing", "fail"), ("judge_draft", "fail")} & refused)
        lid = live(s)
        self.assertEqual(len(s.phone_state("A")["opportunities"]), OPPORTUNITIES_MAX)
        s.set_active("A", lid, False)  # paused: none again
        self.assertEqual(s.phone_state("A")["opportunities"], [])

    def test_dismissing_cards_or_rewriting_their_info_shows_no_more_than_the_daily_cap(self):
        s = session(wanters=40)
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        seen = set()
        for _ in range(60):
            cards = s.phone_state("A")["opportunities"]
            if not cards:
                break
            seen |= {c["view"]["fields"]["first_name"] for c in cards}
            s.dismiss_opportunity("A", cards[0]["id"])
        self.assertEqual(len(seen), OPPORTUNITIES_PER_DAY)
        s.info_message("A", "I also repair book spines.")  # their info changes: still no new listing today
        self.assertEqual(s.phone_state("A")["opportunities"], [])
        s.clock.advance(days=1)  # the next day, a few more
        self.assertTrue(s.phone_state("A")["opportunities"])

    def test_each_card_counts_once_against_that_listings_daily_limit(self):
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        s.phone_state("A")
        shown = {o["about"] for o in s.outputs["opportunities"]}
        self.assertEqual(len(shown), OPPORTUNITIES_MAX)
        self.assertEqual({p: s.warden._approaches_today(p) for p in shown}, {p: 1 for p in shown})
        seed(s, 1, "zz", seeking="a canoe repairer")  # the board changes elsewhere: shown again, not counted again
        s.phone_state("A")
        self.assertEqual({p: s.warden._approaches_today(p) for p in shown}, {p: 1 for p in shown})
        # A listing at its daily limit isn't shown to anyone else.
        s.warden.approach_limit = 1
        s.verify("B", "Bo", born(30), "man")
        live(s, "B")
        tell(s, "B")
        s.set_tab("B", {"opportunities": True})
        s.phone_state("B")
        theirs = {o["about"] for o in s.outputs["opportunities"] if o["person_id"] == s.slots["B"].person_id}
        self.assertTrue(theirs)
        self.assertFalse(theirs & shown)

    def test_a_check_in_after_an_unrelated_change_asks_the_warden_nothing_again(self):
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        s.phone_state("A")
        count = lambda: sum(r.check == "opportunity_pair" for r in s.warden.receipts)
        before, mine = count(), len(s.slots["A"].receipts)
        for i in range(3):
            seed(s, 1, f"zz{i}", seeking="a canoe repairer")
            self.assertEqual(len(s.phone_state("A")["opportunities"]), OPPORTUNITIES_MAX)
        self.assertEqual((count(), len(s.slots["A"].receipts)), (before, mine))


class ShownPerValue(unittest.TestCase):
    def test_a_value_hidden_on_one_listing_stays_hidden_beside_one_shown_on_another(self):
        s = session()
        live(s)
        lid = s.new_listing("A")
        s.submit("A", {"intent_text": "Looking for a rower in Antwerp.", "exactness": 0.5, "fields": [
            *({"key": k, "value": v, "visibility": SHOWN} for k, v in
              {"first_name": "Ines", "country": COUNTRY, "kind": "other", "seeking": "a rower", "offering": "a rower"}
              .items()), {"key": "city", "value": "Antwerp", "visibility": HIDDEN}]}, lid)
        profile_from_listings(s, "A", lid)  # the person puts it on their main profile, hidden as it is there
        rows = [(r["values"], r["visibility"]) for r in s.phone_state("A")["info"] if r["key"] == "city"]
        self.assertEqual(rows, [([CITY], SHOWN), (["Antwerp"], HIDDEN)])
        # The listing made from their info for something in Antwerp keeps that city hidden.
        other = Listing("x1", "Looking for a teacher.", 0.5, (f("first_name", "Wren"), f("city", "Antwerp"),
                        f("country", COUNTRY), f("kind", "other"), f("seeking", WANTED), f("offering", THEY_ARE)),
                        "2026-10-01T09:00:00Z")
        cand, _ = your_info.candidate(other, s.slots["A"].info, "p", "Ines", "30-34", "c1", "2026-10-02T09:00:00Z")
        self.assertEqual((cand.get("city").value, cand.get("city").visibility), ("Antwerp", HIDDEN))
        # Removing a row removes only its values; switching the hidden row to shown moves only what it holds.
        s.remove_info("A", "city", visibility=HIDDEN)
        rows = lambda: [(r["values"], r["visibility"]) for r in s.phone_state("A")["info"] if r["key"] == "city"]
        self.assertEqual(rows(), [([CITY], SHOWN)])
        s.set_info_visibility("A", "city", HIDDEN)
        self.assertEqual(rows(), [([CITY], HIDDEN)])


class TheAuditOfWouldBeListings(unittest.TestCase):
    def test_a10_finds_a_value_the_person_hid_on_the_listing_made_from_their_info(self):
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        s.phone_state("A")
        good = s.outputs["opportunities"][0]
        audit = lambda ops: leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, opportunities=ops)
        self.assertTrue(audit([good])["ok"], audit([good])["findings"])
        forged = json.loads(json.dumps(good))
        for item in forged["info"]:
            if item["key"] == "city":
                for v in item["values"]:
                    v["visibility"] = HIDDEN
        self.assertIn("A10", [x["audit"] for x in audit([forged])["findings"]])
        swapped = json.loads(json.dumps(good))
        swapped["mine"]["offering"] = "a lute maker"
        self.assertIn("A10", [x["audit"] for x in audit([swapped])["findings"]])

    def test_a10_reads_a_shared_value_against_what_their_info_shows(self):
        """A shared ("both") value on the would-be listing must be the other listing's own, and every word of it a word
        of something the person's info shows: said only in what they hid, or not the other's value, it is a finding."""
        from belong.leaks import _would_be_problems
        theirs = Listing(person_id="o1", intent_text="Looking for a harp tutor.", exactness=0.5, owner_id="o1",
                         updated_at="2026-10-01T00:00:00Z", fields=(
            Field("seeking", "a harp tutor", SHOWN, False), Field("offering", "a harp student", SHOWN, False),
            Field("both:subject", ("harp",), SHOWN, False, "same", (), True)))
        mine = {"seeking": "a harp student", "offering": "a harp tutor", "both:subject": ["harp"]}
        info = lambda vis: [{"key": "me:about me", "values": [{"value": "plays harp", "visibility": vis}]}]
        self.assertEqual(_would_be_problems(mine, info(SHOWN), theirs), [])
        self.assertTrue(_would_be_problems(mine, info(HIDDEN), theirs))  # said only in what they hid
        self.assertTrue(_would_be_problems({**mine, "both:subject": ["lute"]}, info(SHOWN), theirs))  # not theirs

    def test_a10_catches_a_bug_that_would_show_what_the_person_hid(self):
        s = session()
        live(s)
        tell(s)
        s.set_info_visibility("A", "city", HIDDEN)
        s.set_tab("A", {"opportunities": True})
        with mock.patch.object(your_info, "visibility_of", lambda item, value: SHOWN):  # a bug in making the listing
            s.phone_state("A")
        self.assertTrue(s.outputs["opportunities"])
        report = s._leak_report()
        self.assertIn("A10", [x["audit"] for x in report["findings"]])


class TheSimulation(unittest.TestCase):
    def test_belong_run_audits_real_suggestions_and_opportunity_cards(self):
        from belong.sim import belong_tab
        from tests.helpers import stub_judge
        tab = belong_tab(judge=stub_judge)
        self.assertGreater(tab["suggestions"], 0)
        self.assertGreater(tab["opportunities"], 0)
        self.assertTrue(tab["leak_report"]["ok"], tab["leak_report"]["findings"][:5])
        self.assertEqual(tab["leak_report"]["checked"]["opportunities"], tab["opportunities"])
        # Every request sent to the Matchmaker AI is audited, none let go before the audit reads it (A8; R7 runs).
        self.assertEqual(tab["judge_dropped"], 0)
        self.assertGreater(tab["judge_requests"], 0)
        self.assertEqual(tab["leak_report"]["checked"]["judge_requests"], tab["judge_requests"])
        # And the main agent's questions before opportunities are on (A11, TRUST.md #52).
        self.assertGreater(tab["asks"], 0)
        self.assertEqual(tab["leak_report"]["checked"]["asks"], tab["asks"])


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

    def test_the_belong_tab_has_no_opportunities_at_all_until_they_say_yes(self):
        """Off (they haven't said yes to their agent's question, or in Settings), the section isn't on the Belong tab at
        all: not its name, not a bar (the owner's choice)."""
        html = self.page(self.off)
        self.assertNotIn("suggest-line", html)  # no suggestions line under the listings (the owner's choice)
        self.assertNotIn('class="opps', html)
        self.assertNotIn(">Opportunities</h2>", html)
        self.assertNotIn("Interested?", html)

    def test_your_info_before_any_listing_and_the_section_once_on(self):
        """Your info and its agent are there before any listing, from the profile icon in the top bar, on or off; the
        section shows once they turn it on."""
        s = session()
        off = self.page(json.loads(json.dumps(s.state())))
        self.assertIn("openView('A','info')", off[:off.index('class="screen')])
        s.set_tab("A", {"opportunities": True})
        on = self.page(json.loads(json.dumps(s.state())))
        self.assertIn("Cards show once one of your listings is live", on)

    def test_on_the_cards_and_a_way_to_turn_it_off(self):
        html = self.page(self.on)
        section = html[html.index('class="opps"'):]
        # Each card a bar that opens when tapped, the rest inside it.
        self.assertEqual(section.count('<details class="card sm opp-card"'), OPPORTUNITIES_MAX)
        self.assertEqual(section.count('<summary class="row opp-bar">'), OPPORTUNITIES_MAX)
        self.assertEqual(section.count(">Interested</button>"), OPPORTUNITIES_MAX)
        # Says what really happens: a direct match with their yes given, connected only if the other says yes too.
        self.assertEqual(section.count("Then they get a match with your yes already given, and you're connected only "
                                       "if they say yes too."), sum(1 for c in self.on["phones"]["A"]["opportunities"]
                                                                    if not c["missing"]))
        self.assertNotIn('aria-label="Your info"', section)  # the profile icon is in the top bar, on every screen
        self.assertIn('aria-label="Your info"', html[:html.index('class="screen')])
        self.assertNotIn('role="switch"', section)
        self.assertNotIn(SECRET, html)
        # Coral is the one action color: every button in the section is secondary or ghost.
        self.assertEqual(re.findall(r'class="btn(?! (?:secondary|ghost))[^"]*"', section), [])

    def test_tapping_an_info_row_opens_its_edit_sheet(self):
        """Each row of Your info opens a sheet, as highlighted text on a listing does: its values to edit, shown or
        hidden, Remove and Done."""
        html = self.page(self.on, "openView('A', 'info'); var out = phone('A');")
        self.assertIn("openInfoEdit('A',this.dataset.key,this.dataset.vis)", html)
        sheet = self.page(self.on, "openView('A','info'); openInfoEdit('A','me:craft','shown'); var out = infoSheet('A');")
        self.assertIn('class="detail-sheet"', sheet)
        self.assertIn('value="bookbinding"', sheet)
        self.assertIn("infoSave('A')", sheet)
        self.assertIn("infoDelete('A')", sheet)

    def test_a_match_from_a_card_is_shown_in_opportunities_not_as_a_listing(self):
        """Interested is a direct match: the listing made for it isn't among theirs to manage; the match is shown in
        Opportunities, with whether the other person has said yes."""
        s = session()
        live(s)
        tell(s)
        s.set_tab("A", {"opportunities": True})
        card = s.phone_state("A")["opportunities"][0]
        lid = s.take_opportunity("A", card["id"])
        html = self.page(json.loads(json.dumps(s.state())))
        self.assertNotIn(f"openListing('A','{lid}')", html)  # not under Your listings
        section = html[html.index('class="opps"'):]
        self.assertIn("opp-sent", section)
        self.assertTrue("Waiting for theirs" in section or "You're connected" in section or "passed" in section)

    def test_your_info_shows_hidden_items_in_the_red_band(self):
        html = self.page(self.on, "openView('A', 'info'); var out = phone('A');")
        self.assertIn("Your info", html)
        band = html[html.index('class="hidden-band info-hidden"'):]
        self.assertIn("Acme Bindery", band)
        self.assertIn("Used for matching, never shown", band)
        # Its agent in the same chat sheet as a listing's: minimized to its latest message, opening to the chat.
        self.assertIn('<div class="chat-sheet min">', html)
        self.assertIn('<span class="eyebrow">Your agent</span>', html)
        opened = self.page(self.on, "var out = infoChatHtml('A', S.phones.A, { infoChatMin: false });")
        self.assertIn('id="info-A"', opened)
        self.assertIn("sendInfo('A')", opened)


if __name__ == "__main__":
    unittest.main()


class FoundThroughTopics(unittest.TestCase):
    """What a listing looks for is found through the topics its person's agent wrote for it too (shown fields only), so
    a request worded differently from someone's info, or from their limits, is read the same way in every domain."""

    def info(self):
        info = []
        your_info.absorb(info, [{"key": "me:skills", "value": ["calligraphy"], "visibility": "shown"}], by_person=True)
        return info

    def test_fit_reads_the_other_listings_topics(self):
        info = self.info()
        self.assertEqual(your_info.fit("a lettering tutor", info), 0)
        self.assertGreater(your_info.fit("a lettering tutor", info, ["calligraphy", "fine art"]), 0)
        self.assertEqual(your_info.fitting_value("a lettering tutor", info, ["calligraphy"]), "calligraphy")
        self.assertEqual(your_info.topics_of({"topics": ("calligraphy", 3)}), ["calligraphy"])
        self.assertEqual(your_info.topics_of({"topics": "calligraphy"}), ["calligraphy"])

    def test_a_hidden_value_never_fits(self):
        info = []
        your_info.absorb(info, [{"key": "me:skills", "value": ["calligraphy"], "visibility": "hidden"}], by_person=True)
        self.assertEqual(your_info.fit("a lettering tutor", info, ["calligraphy"]), 0)

    def test_a_category_limit_reads_the_topics_a_listing_shows(self):
        from belong import preferences
        scope = {**preferences.empty_scope(), "include_categories": ["woodwork"]}
        self.assertFalse(preferences.keeps(scope, {"seeking": "a cabinet maker"}))
        self.assertTrue(preferences.keeps(scope, {"seeking": "a cabinet maker", "topics": ("woodwork", "furniture")}))
        scope = {**preferences.empty_scope(), "exclude_categories": ["woodwork"]}
        self.assertFalse(preferences.keeps(scope, {"seeking": "a cabinet maker", "topics": ("woodwork",)}))
        self.assertTrue(preferences.keeps(scope, {"seeking": "a cabinet maker"}))
