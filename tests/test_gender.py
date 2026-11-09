"""Gender is an account fact from the ID check, like the age band (SPEC §2, TRUST.md #4 and #55).

Sign-up asks for it once (Male / Female / Other, stored as schema.GENDERS), and Belong receives three facts: that the
person is verified, their age band and their gender. From then on no agent asks for their name, age or gender: wherever
a listing carries the gender detail it is filled in from the account, and the person chooses only whether it's shown or
hidden. The Warden refuses a listing whose gender differs from the ID check's (no fakes). Your info shows it as an
account fact, never an item an agent saves. Stub agents only: no network."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from belong import agent, main_agent, your_info
from belong.agent_llm import SYSTEM_PROMPT, ClaudeAgent, profile_so_far, who_line
from belong.demo import DemoError, DemoSession
from belong.matching.marketboard import Marketboard
from belong.schema import GENDERS, HIDDEN, SHOWN
from belong.synth import generate
from tests.helpers import fld, listing, person, warden
from tests.test_agent_llm import ScriptedClient, reply, text, tool
from tests.test_demo import _Page, fill
from tests.test_main_agent import MainStub, two_people
from tests.test_dating import PAGE

DATING = "Looking to meet a man in Osaka, early 30s, who's into jazz. I like jazz too."


def dating_save(*extra):
    """An update_listing call for a dating listing, with these extra fields."""
    return {"kind": "dating", "exactness": 0.6, "suggestions": [], "separate_listing": False, "details": [],
            "about_me": [], "singles_out": False, "intent_text": "Looking to meet a man in Osaka, early 30s.",
            "fields": [{"key": "city", "values": ["Osaka"], "visibility": SHOWN},
                       {"key": "wants_gender", "values": ["man"], "visibility": SHOWN},
                       {"key": "wants_age", "values": ["30-33"], "visibility": SHOWN}, *extra]}


def gender_row(draft):
    return next((f for f in draft["fields"] if f["key"] == "gender"), None)


class SignUp(unittest.TestCase):
    def test_it_refuses_a_missing_or_unknown_gender(self):
        s = DemoSession(seed=7, agent=None)
        for given in (None, "", "female", "Woman", "other", ["woman"]):
            with self.assertRaises(DemoError, msg=given):
                s.verify("A", "Ines", 34, given)
            self.assertIsNone(s.slots["A"].person, given)

    def test_belong_receives_three_facts_and_the_phone_shows_its_own(self):
        s = DemoSession(seed=7, agent=None)
        for slot, g in (("A", "woman"), ("B", "nonbinary")):
            s.verify(slot, "Sam", 33, g)
            self.assertEqual(s.slots[slot].person.gender, g)
            self.assertEqual(s.phone_state(slot)["gender"], g)
        event = next(e for e in s.room_state()["events"] if e["title"] == "Identity check for phone A")
        self.assertIn("only these three facts", event["text"])
        self.assertEqual(event["payload"], {"verified": True, "age_band": "30-34", "gender": "woman"})

    def test_the_form_asks_male_female_or_other_and_says_three_facts(self):
        self.assertIn('const GENDER_CHOICES = [["man", "Male"], ["woman", "Female"], ["nonbinary", "Other"]];', PAGE)
        self.assertEqual({v for v in re.findall(r'\["(\w+)", "(?:Male|Female|Other)"\]', PAGE)}, set(GENDERS))
        self.assertIn("We receive only three facts: that you're verified, your age band and your gender.", PAGE)
        self.assertNotIn("two facts", PAGE)
        # Every preset's phone signs up with a gender, as its story has it.
        presets = PAGE[PAGE.index("const SCENARIOS = {"):PAGE.index("\n};", PAGE.index("const SCENARIOS = {"))]
        names = re.findall(r'name: "[^"]+", age: \d+(, gender: "(\w+)")?', presets)
        self.assertTrue(names)
        self.assertTrue(all(g in GENDERS for _, g in names), names)
        chat = (Path(__file__).resolve().parent.parent / "belong" / "web" / "chat.html").read_text()
        self.assertIn("your age band and your gender", chat)
        self.assertIn("gender: L.form.gender", chat)


class TheSignUpForm(_Page, unittest.TestCase):
    def test_a_tap_chooses_a_gender_never_coral_and_it_is_sent_with_the_sign_up(self):
        out = self.run_page("""
const calls = [];
fetch = (url, o) => { calls.push([url, o ? JSON.parse(o.body) : null]); return new Promise(() => {}); };
S = { phones: { A: { verified: false, listings: [] }, B: { verified: false, listings: [] } }, events: [] };
local.A.signin = true; renderPhone("A");
const before = phone("A");
local.A.form.gender = "woman"; renderPhone("A");
const after = phone("A");
verify("A");
console.log(JSON.stringify({ before, after, calls }));""")
        group = re.search(r'<div class="segmented choice" role="radiogroup"[^>]*>(.*?)</div>', out["after"], re.S).group(1)
        self.assertEqual(re.findall(r">(Male|Female|Other)</button>", group), ["Male", "Female", "Other"])
        self.assertIn('aria-checked="true" class="on"', group)
        self.assertEqual(len(re.findall(r'class="on"', group)), 1)
        self.assertNotIn("btn", group)  # a choice, never the coral button
        self.assertNotIn('class="on"', re.search(r'role="radiogroup"[^>]*>(.*?)</div>', out["before"], re.S).group(1))
        sent = [body for url, body in out["calls"] if url.endswith("/verify")]
        self.assertEqual(sent[-1]["gender"], "woman")


class TheWardenHoldsItToTheIdCheck(unittest.TestCase):
    def test_a_listing_with_another_gender_is_refused_with_a_receipt(self):
        w = warden()
        l = listing(fields=[fld("gender", "man")])
        result = w.admit(person(gender="woman"), l, Marketboard())
        self.assertFalse(result.accepted)
        self.assertIn("listing_schema", result.failed_checks)
        self.assertIn("gender must match the gender from the ID check", "; ".join(result.problems))
        self.assertEqual([r.check for r in w.receipts if r.result == "fail"], ["listing_schema"])

    def test_a_gender_the_id_check_didnt_give_is_refused_and_the_same_one_goes_in(self):
        self.assertFalse(warden().admit(person(), listing(fields=[fld("gender", "woman")]), Marketboard()).accepted)
        self.assertTrue(warden().admit(person(gender="woman"), listing(fields=[fld("gender", "woman")]),
                                       Marketboard()).accepted)
        self.assertTrue(warden().admit(person(gender="woman"), listing(fields=[fld("gender", "woman", HIDDEN)]),
                                       Marketboard()).accepted)  # hidden is their choice
        self.assertTrue(warden().admit(person(gender="woman"), listing(), Marketboard()).accepted)  # none carried

    def test_every_synthetic_persons_id_check_gender_is_the_one_their_listing_says(self):
        for p in generate(300, seed=7):
            self.assertIn(p.person.gender, GENDERS, p.person.id)
            if "gender" in p.values:
                self.assertEqual(p.values["gender"], p.person.gender, p.person.id)


class FilledInNeverAsked(unittest.TestCase):
    def test_the_rule_based_agent_fills_it_in_and_never_asks(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", 31, "woman")
        s.agent_message("A", "I'm a man looking to meet a man in Osaka, early 30s.")  # what they type never changes it
        row = gender_row(s.phone_state("A")["listings"][0]["draft"])
        self.assertEqual((row["value"], row["fixed"], row["visibility"]), ("woman", True, SHOWN))
        self.assertFalse(any(re.search(r"gender|are you a (wo)?man", m["text"], re.I)
                             for m in s.slots["A"].listing().chat if m["from"] == "agent"))

    def test_a_dating_listing_goes_live_with_the_id_checks_gender_whatever_the_phone_sends(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", 31, "woman")
        s.agent_message("A", DATING)
        body = fill(s.slots["A"].listing().draft)
        body["fields"] = [{**f, "value": "man", "visibility": HIDDEN} if f["key"] == "gender" else f
                          for f in body["fields"]]
        s.submit("A", body)
        self.assertTrue(s.slots["A"].listing().entry["accepted"])
        live = s.board.listing("demoA-1").get("gender")
        self.assertEqual((live.value, live.visibility), ("woman", HIDDEN))  # their choice of hidden stands
        # Left out by the phone, a dating listing still carries it, shown or hidden as they chose.
        body["fields"] = [f for f in body["fields"] if f["key"] != "gender"]
        s.submit("A", body)
        self.assertEqual(s.board.listing("demoA-1").get("gender").value, "woman")

    def test_the_profile_changes_only_shown_or_hidden(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", 31, "woman")
        s.agent_message("A", DATING)
        draft = s.slots["A"].listing().draft
        body = {"intent_text": draft["intent_text"], "exactness": draft["exactness"],
                "fields": [{**f, "value": "nonbinary"} if f["key"] == "gender" else f for f in draft["fields"]]}
        s.save_draft("A", body)
        self.assertEqual(gender_row(s.slots["A"].listing().draft)["value"], "woman")
        s.set_visibility("A", s.slots["A"].listing().id, {"gender": HIDDEN})
        self.assertEqual(gender_row(s.slots["A"].listing().draft)["visibility"], HIDDEN)
        # The phone shows it as the ID check's (fieldRow), with the shown or hidden choice still there.
        self.assertIn("if (f.locked || f.fixed) control =", PAGE)
        self.assertIn("const choice = f.locked ? \"\"", PAGE)  # fixed rows keep their shown or hidden choice

    def test_a_model_agent_is_told_it_and_its_other_gender_is_never_saved(self):
        client = ScriptedClient(reply(tool(dating_save({"key": "gender", "values": ["man"], "visibility": SHOWN}))),
                                reply(text("Saved.")))
        s = DemoSession(seed=7, agent=ClaudeAgent(client=client))
        s.verify("A", "Mika", 31, "woman")
        s.agent_message("A", "Looking to meet a man in Osaka, early 30s.")
        system = client.requests[0]["system"]
        system = system if isinstance(system, str) else " ".join(b.get("text", "") for b in system)
        self.assertIn("first name Mika, age band 30-34, gender woman", system)
        self.assertIn("never ask for them", system)
        row = gender_row(s.slots["A"].listing().draft)
        self.assertEqual((row["value"], row["fixed"]), ("woman", True))
        told = json.dumps(client.requests[-1]["messages"][-1]["content"])
        self.assertIn("comes from their ID check (woman)", told)

    def test_no_agent_is_told_to_ask_and_each_is_told_it_is_known(self):
        self.assertNotIn("ask plainly", SYSTEM_PROMPT)
        self.assertIn("Their first name, age band and gender are known from their ID check", SYSTEM_PROMPT)
        self.assertIn("gender man", who_line("Ken", "35-39", "man"))
        self.assertIn("from their ID check", profile_so_far({"kind": "dating", "intent_text": "x", "fields": [
            {"key": "gender", "value": "man", "visibility": SHOWN, "enabled": True}]}))
        self.assertIn("never ask for them", main_agent.MAIN_SYSTEM)
        self.assertIn("never ask for them", your_info.INFO_SYSTEM)
        self.assertNotIn("gender", main_agent.greeting("Ines").lower())
        s = two_people()
        self.assertIn("From their ID check: age band 30-34, gender woman.", main_agent.context(s.phone_state("A")))


class YourInfo(unittest.TestCase):
    def test_an_agent_can_never_save_it_and_is_told_why(self):
        rows, refused = your_info.items_from_model({"items": [{"name": "Gender", "values": ["man"], "hidden": False},
                                                              {"name": "age band", "values": ["50+"], "hidden": False}]})
        self.assertEqual(rows, [])
        self.assertEqual([name for name, _ in refused], ["Gender", "age band"])
        self.assertIn("comes from your ID check", refused[0][1][0])

    def test_the_main_agents_update_is_refused_in_honest_words_and_the_phone_shows_the_account_fact(self):
        stub = MainStub([("update_info", {"items": [{"name": "gender", "values": ["man"], "hidden": False}],
                                          "remove": []})])
        s = two_people(stub)
        s.main_message("A", "I'm a man, put that in my info")
        p = s.phone_state("A")
        self.assertNotIn("gender", [r["key"] for r in p["info"]])
        self.assertEqual(p["gender"], "woman")
        self.assertIn("comes from your ID check", p["main_chat"][-1]["text"] + json.dumps(stub.results))
        # A listing's gender is never gathered into it either: the account holds it.
        s.llm = None
        s.agent_message("A", DATING)
        self.assertNotIn("gender", [r["key"] for r in s.phone_state("A")["info"]])


if __name__ == "__main__":
    unittest.main()
