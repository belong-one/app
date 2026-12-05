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
from belong.agent_llm import SYSTEM_PROMPT, ClaudeAgent, build_draft, profile_so_far, who_line
from belong.demo import DemoError, DemoSession
from belong.matching.marketboard import Marketboard
from belong.schema import GENDER_ONLY_BUILT_IN, GENDERS, HIDDEN, SHOWN, detail_problems
from belong.synth import generate
from tests.helpers import detail, fld, listing, person, warden
from tests.test_agent_llm import ScriptedClient, reply, text, tool
from tests.test_demo import _Page
from tests.helpers import climbers, fill
from tests.test_main_agent import MainStub, two_people
from tests.test_dating import PAGE
from tests.helpers import born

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
                s.verify("A", "Ines", born(34), given)
            self.assertIsNone(s.slots["A"].person, given)

    def test_belong_receives_three_facts_and_the_phone_shows_its_own(self):
        s = DemoSession(seed=7, agent=None)
        for slot, g in (("A", "woman"), ("B", "nonbinary")):
            s.verify(slot, "Sam", born(33), g)
            self.assertEqual(s.slots[slot].person.gender, g)
            self.assertEqual(s.phone_state(slot)["gender"], g)
        event = next(e for e in s.room_state()["events"] if e["title"] == "Identity check for phone A")
        self.assertIn("only these three facts", event["text"])
        self.assertEqual(event["payload"], {"verified": True, "age_band": "30-34", "gender": "woman"})

    def test_signing_in_again_can_never_change_the_id_checks_facts(self):
        """The ID check's age band and gender are the account's from the first sign-up: a later check that gives another
        one is refused and changes nothing, not the account, not the live listing, not the draft."""
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", born(31), "woman")
        s.agent_message("A", DATING)
        s.submit("A", fill(s.slots["A"].listing().draft))
        self.assertTrue(s.slots["A"].listing().entry["accepted"])
        for age, gender in ((52, "man"), (31, "man"), (52, "woman"), (31, "nonbinary")):
            with self.assertRaises(DemoError, msg=(age, gender)):
                s.verify("A", "Mika", born(age), gender)
            p = s.slots["A"].person
            self.assertEqual((p.age_band, p.gender), ("30-34", "woman"))
            live = s.board.listing("demoA-1")
            self.assertEqual((live.get("age_band").value, live.get("gender").value), ("30-34", "woman"))
            self.assertEqual(gender_row(s.phone_state("A")["listings"][0]["draft"])["value"], "woman")
        # The same facts sign them in again: no second greeting, and a first name typed differently is an update the
        # Warden re-checks on the live listing (update_profile).
        s.verify("A", "Mika", born(31), "woman")
        self.assertEqual(len(s.phone_state("A")["main_chat"]), 1)
        s.verify("A", "Mikaela", born(31), "woman")
        self.assertEqual(s.board.listing("demoA-1").get("first_name").value, "Mikaela")

    def test_the_form_asks_male_female_or_other_and_says_three_facts(self):
        self.assertIn('const GENDER_CHOICES = [["man", "Male"], ["woman", "Female"], ["nonbinary", "Other"]];', PAGE)
        self.assertEqual({v for v in re.findall(r'\["(\w+)", "(?:Male|Female|Other)"\]', PAGE)}, set(GENDERS))
        # The screens are nearly text-free (the owner's choice): what Belong receives is said on the trust page.
        trust = (Path(__file__).resolve().parent.parent / "belong" / "web" / "trust.html").read_text()
        self.assertIn("Your account holds three facts: whether you're verified, your age band and your gender", trust)
        self.assertNotIn("two facts", PAGE)
        # Every preset's phone signs up with a gender, as its story has it.
        presets = PAGE[PAGE.index("const SCENARIOS = {"):PAGE.index("\n};", PAGE.index("const SCENARIOS = {"))]
        names = re.findall(r'name: "[^"]+", age: \d+(, gender: "(\w+)")?', presets)
        self.assertTrue(names)
        self.assertTrue(all(g in GENDERS for _, g in names), names)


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


    def test_the_choice_is_one_radio_group_for_the_keyboard(self):
        """One tab stop (the chosen one, or the first while none is), arrow keys move the choice, and focus goes back to
        the choice after the redraw (pickGender), as on any radio group."""
        out = self.run_page("""
S = { phones: { A: { verified: false, listings: [] }, B: { verified: false, listings: [] } }, events: [] };
local.A.signin = true; renderPhone("A");
const none = phone("A");
const key = k => genderKey({ key: k, target: { dataset: { gender: local.A.form.gender } }, preventDefault() {} }, "A");
local.A.form.gender = "woman";
key("ArrowRight"); const right = local.A.form.gender;
key("ArrowRight"); const wrapped = local.A.form.gender;
key("ArrowLeft"); const left = local.A.form.gender;
console.log(JSON.stringify({ none, after: phone("A"), right, wrapped, left }));""")
        stops = lambda html: re.findall(r'tabindex="(-?\d)" data-gender="(\w+)"', html)
        self.assertEqual(stops(out["none"]), [("0", "man"), ("-1", "woman"), ("-1", "nonbinary")])
        self.assertEqual((out["right"], out["wrapped"], out["left"]), ("nonbinary", "man", "nonbinary"))
        self.assertEqual(stops(out["after"]), [("-1", "man"), ("-1", "woman"), ("0", "nonbinary")])
        self.assertIn('onkeydown="genderKey(event', out["after"])
        self.assertIn("pickGender(", out["after"])

    def test_the_listing_row_says_the_sign_up_choice(self):
        """The person sees their gender on a listing as they chose it at sign-up (Male, Female, Other)."""
        self.assertIn('f.key === "gender" ? genderLabel(f.value) : f.value', PAGE)


class TheWardenHoldsItToTheIdCheck(unittest.TestCase):
    def test_a_listing_with_another_gender_is_refused_with_a_receipt(self):
        w = warden()
        l = listing(fields=[fld("gender", "man")])
        result = w.admit(person(gender="woman"), l, Marketboard())
        self.assertFalse(result.accepted)
        self.assertIn("listing_schema", result.failed_checks)
        self.assertIn("gender must match the account's gender", "; ".join(result.problems))
        self.assertEqual([r.check for r in w.receipts if r.result == "fail"], ["listing_schema"])

    def test_a_gender_the_id_check_didnt_give_is_refused_and_the_same_one_goes_in(self):
        self.assertFalse(warden().admit(person(), listing(fields=[fld("gender", "woman")]), Marketboard()).accepted)
        self.assertTrue(warden().admit(person(gender="woman"), listing(fields=[fld("gender", "woman")]),
                                       Marketboard()).accepted)
        self.assertTrue(warden().admit(person(gender="woman"), listing(fields=[fld("gender", "woman", HIDDEN)]),
                                       Marketboard()).accepted)  # hidden is their choice
        self.assertTrue(warden().admit(person(gender="woman"), listing(), Marketboard()).accepted)  # none carried

    def test_no_open_detail_says_a_gender_under_another_name(self):
        """The built-ins carry a gender (the ID check's, and on dating who they'd like to meet): an open detail whose
        value or step says one, under any name and about anyone, is refused, at the Warden and wherever agents check
        (schema.detail_problems). Everyday words that only contain one stay usable."""
        me = person("p1", age_band="30-34", gender="woman")
        base = [fld("first_name", "Ana"), fld("age_band", "30-34"), fld("city", "Lisbon"), fld("country", "Portugal"),
                fld("kind", "dating"), fld("gender", "woman"), fld("wants_gender", ("man",)), fld("wants_age", "30-39")]
        for name, value in (("sex", "male"), ("sex", "Female"), ("biological sex", "Men"), ("i am", "a man"),
                            ("who i am", "non-binary"), ("member of", "the women")):
            l = listing("p1", intent="Looking to meet someone in Lisbon for a relationship.",
                        fields=base + [detail(name, value)])
            result = warden().admit(me, l, Marketboard())
            self.assertFalse(result.accepted, (name, value))
            self.assertIn(GENDER_ONLY_BUILT_IN, "; ".join(result.problems))
        for about in ("me", "both", "them"):
            self.assertTrue(detail_problems([detail("x", "males", about=about)], "other"), about)
        steps = detail("group", "mixed", compare="steps", steps=("women", "mixed"))
        self.assertIn(f"detail 'group' (me): {GENDER_ONLY_BUILT_IN}", detail_problems([steps], "other"))
        for value in ("mandolin", "female vocals", "manga", "a group of men and women"):
            self.assertNotIn(GENDER_ONLY_BUILT_IN, " ".join(detail_problems([detail("x", value)], "other")), value)
        # Your info holds it to the same rule.
        rows, refused = your_info.items_from_model({"items": [{"name": "sex", "values": ["female"], "hidden": False}]})
        self.assertEqual(rows, [])
        self.assertIn(GENDER_ONLY_BUILT_IN, " ".join(refused[0][1]))

    def test_every_synthetic_persons_id_check_gender_is_the_one_their_listing_says(self):
        for p in generate(300, seed=7):
            self.assertIn(p.person.gender, GENDERS, p.person.id)
            if "gender" in p.values:
                self.assertEqual(p.values["gender"], p.person.gender, p.person.id)


class FilledInNeverAsked(unittest.TestCase):
    def test_the_rule_based_agent_fills_it_in_and_never_asks(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", born(31), "woman")
        s.agent_message("A", "I'm a man looking to meet a man in Osaka, early 30s.")  # what they type never changes it
        row = gender_row(s.phone_state("A")["listings"][0]["draft"])
        self.assertEqual((row["value"], row["fixed"], row["visibility"]), ("woman", True, SHOWN))
        self.assertFalse(any(re.search(r"gender|are you a (wo)?man", m["text"], re.I)
                             for m in s.slots["A"].listing().chat if m["from"] == "agent"))

    def test_a_dating_listing_goes_live_with_the_id_checks_gender_whatever_the_phone_sends(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Mika", born(31), "woman")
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
        s.verify("A", "Mika", born(31), "woman")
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
        s.verify("A", "Mika", born(31), "woman")
        s.agent_message("A", "Looking to meet a man in Osaka, early 30s.")
        system = client.requests[0]["system"]
        system = system if isinstance(system, str) else " ".join(b.get("text", "") for b in system)
        self.assertIn("first name Mika, age band 30-34, gender woman", system)
        self.assertIn("never ask for them", system)
        row = gender_row(s.slots["A"].listing().draft)
        self.assertEqual((row["value"], row["fixed"]), ("woman", True))
        told = json.dumps(client.requests[-1]["messages"][-1]["content"])
        self.assertIn("gender is an account fact (woman)", told)

    def test_a_refused_gender_chooses_nothing_about_shown_or_hidden(self):
        """A value the builder throws away as not theirs never decides whether their gender is shown: only a save of
        their own gender (or none) carries a choice."""
        first, problems, _ = build_draft(dating_save(), "Ana", "30-34", gender="woman")
        self.assertEqual(problems, [])
        gender_row(first)["visibility"] = HIDDEN
        current = {**first, "choices": {"gender": HIDDEN}}
        for value, expected in ((["man"], HIDDEN), (["nonbinary", "woman"], HIDDEN), ([], HIDDEN), (["woman"], SHOWN)):
            draft, problems, _ = build_draft(dating_save({"key": "gender", "values": value, "visibility": SHOWN}),
                                             "Ana", "30-34", current=current, gender="woman")
            self.assertEqual(problems, [])
            self.assertEqual((gender_row(draft)["value"], gender_row(draft)["visibility"]), ("woman", expected), value)
        # Hiding it is always safe: a save with another gender that hides it still hides it.
        draft, _, _ = build_draft(dating_save({"key": "gender", "values": ["man"], "visibility": HIDDEN}),
                                  "Ana", "30-34", current=first, gender="woman")
        self.assertEqual(gender_row(draft)["visibility"], HIDDEN)

    def test_every_model_agent_turn_is_given_their_gender(self):
        """Their message's turn, the turn after a change they made on their profile, and the rewording after a yes:
        each is given their gender, so the prompt's "known (below)" is true and a wrong one is never saved."""
        class Recorder:
            def __init__(self):
                self.genders = []

            def respond(self, conversation, text, name, band, current, in_use=None, edit=None, gender=""):
                self.genders.append(gender)
                return "Done.", None

        s = DemoSession(seed=7, agent=None)
        s.run_inline = True
        climbers(s)
        rec = s.llm = Recorder()
        s.agent_message("A", "Weekends only, please.")
        mine = s.slots["A"].listing()
        body = fill(mine.draft)
        body["fields"] = [{**f, "value": "Weekend climbing in Osaka"} if f["key"] == "headline" else f
                          for f in body["fields"]]
        s.keep_change("A", body)
        s._reword_and_save("A", mine.id, {"question_id": "also_offer", "question_text": "Would you also offer this?",
                                          "offer_add": "", "seek_add": ""})
        self.assertGreaterEqual(len(rec.genders), 3)
        self.assertEqual(set(rec.genders), {"woman"})

    def test_no_agent_is_told_to_ask_and_each_is_told_it_is_known(self):
        self.assertNotIn("ask plainly", SYSTEM_PROMPT)
        self.assertIn("Their first name, age band and gender are account facts, known from their account",
                      SYSTEM_PROMPT)
        self.assertIn("account facts (from their account)", who_line("Ken", "35-39", "man"))
        self.assertIn("gender man", who_line("Ken", "35-39", "man"))
        self.assertIn("an account fact: never ask", profile_so_far({"kind": "dating", "intent_text": "x", "fields": [
            {"key": "gender", "value": "man", "visibility": SHOWN, "enabled": True}]}))
        self.assertIn("never ask for them", main_agent.MAIN_SYSTEM)
        self.assertIn("never ask for them", your_info.INFO_SYSTEM)
        self.assertIn("account facts (from their account)", your_info.INFO_SYSTEM)
        # The same prompt goes to everyone: none says the facts were checked, which isn't true of an unverified account.
        for prompt in (SYSTEM_PROMPT, main_agent.MAIN_SYSTEM, your_info.INFO_SYSTEM, who_line("Ken", "35-39", "man")):
            self.assertNotRegex(prompt, r"(?i)(come|are) from (their|the) ID check")
        self.assertNotIn("gender", main_agent.greeting("Ines").lower())
        s = two_people()
        self.assertIn("Account facts: age band 30-34, gender woman.", main_agent.context(s.phone_state("A")))


class YourInfo(unittest.TestCase):
    def test_an_agent_can_never_save_it_and_is_told_why(self):
        rows, refused = your_info.items_from_model({"items": [{"name": "Gender", "values": ["man"], "hidden": False},
                                                              {"name": "age band", "values": ["50+"], "hidden": False}]})
        self.assertEqual(rows, [])
        self.assertEqual([name for name, _ in refused], ["Gender", "age band"])
        self.assertIn("is an account fact", refused[0][1][0])

    def test_the_main_agents_update_is_refused_in_honest_words_and_the_phone_shows_the_account_fact(self):
        stub = MainStub([("update_info", {"items": [{"name": "gender", "values": ["man"], "hidden": False}],
                                          "remove": []})])
        s = two_people(stub)
        s.main_message("A", "I'm a man, put that in my info")
        p = s.phone_state("A")
        self.assertNotIn("gender", [r["key"] for r in p["info"]])
        self.assertEqual(p["gender"], "woman")
        self.assertIn("is an account fact", p["main_chat"][-1]["text"] + json.dumps(stub.results))
        # A listing's gender is never gathered into it either: the account holds it.
        s.llm = None
        s.agent_message("A", DATING)
        self.assertNotIn("gender", [r["key"] for r in s.phone_state("A")["info"]])


if __name__ == "__main__":
    unittest.main()


class ShownAsFemaleMaleOther(unittest.TestCase):
    """Genders show as Female, Male and Other everywhere (owner, 2026-11-19); the stored values woman, man and nonbinary
    stay internal, so every Warden and matching rule reads exactly what it always read (TRUST.md #55)."""

    def test_genders_show_as_female_male_and_other(self):
        import shutil
        import subprocess
        from belong import preferences
        from belong.schema import ANY_GENDER, GENDER_LABELS, gender_label, genders_text
        from tests.test_dating import _js
        self.assertEqual(GENDERS, ("woman", "man", "nonbinary"))  # the stored values never change
        self.assertEqual(GENDER_LABELS, {"woman": "Female", "man": "Male", "nonbinary": "Other"})
        self.assertEqual((gender_label("woman"), gender_label("x")), ("Female", "x"))
        self.assertEqual((genders_text(["man"]), genders_text(GENDERS), genders_text(["nonbinary", "woman"])),
                         ("Male", ANY_GENDER, "Female or Other"))
        self.assertEqual(agent.wants_text(["man"], "32-40"), "Male, 32 to 40")
        self.assertEqual(agent.LABELS["wants_gender"], "Interested in")
        self.assertEqual(preferences.scope_words({**preferences.empty_scope(), "genders": ["woman"]}), "Gender Female.")
        root = Path(__file__).resolve().parent.parent / "belong" / "web"
        pages = {name: (root / name).read_text() for name in ("demo.html", "app.js", "authorize.html", "channel.html")}
        pages["signin.html"] = (root.parent.parent / "site" / "signin.html").read_text()
        for name, text in pages.items():  # never woman, man or nonbinary as a shown label or option
            self.assertNotRegex(text, r">\s*(Woman|Man|Non-binary|Nonbinary)\s*<", name)
            self.assertNotRegex(text, r'\["(woman|man|nonbinary)", "(Woman|Man|Non-binary)"\]', name)
            self.assertNotIn("a non-binary person", text, name)
        for name in ("demo.html", "app.js"):
            self.assertIn('const GENDER_LABELS = { woman: "Female", man: "Male", nonbinary: "Other" };', pages[name])
        tour = json.loads((root / "tour" / "tour.json").read_text())
        dinner = next(l for l in tour["view"]["listings"] if l["id"] == "t-dinner")
        row = next(f for f in dinner["draft"]["fields"] if f["key"] == "wants_gender")
        self.assertEqual((row["label"], row["value"], tour["view"]["gender"]), ("Interested in", ["man"], "woman"))
        node = shutil.which("node")
        if not node:
            raise unittest.SkipTest("node isn't installed")
        for page in (pages["demo.html"], pages["app.js"]):
            code = "\n".join(_js(n, page) for n in ("const val", "const orList", "const GENDER_LABELS",
                                                    "const genderText", "const shownText", "const spanOf",
                                                    "const agesText", "function wantsText"))
            code += ('\nconsole.log(JSON.stringify([wantsText(["man"], [32, 40]), wantsText(["woman", "man", "nonbinary"]),'
                     ' shownText("gender", "woman"), shownText("wants_gender", ["man", "nonbinary"]), shownText("city", "Valencia")]));')
            out = subprocess.run([node, "-e", code], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(json.loads(out.stdout), ["Male, 32–40", "Anyone", "Female", "Male, Other", "Valencia"])
        # Maya's profile in the tour: her gender reads Female, her dinner listing "Interested in: Male".
        app = pages["app.js"]
        self.assertIn('sentences.push(["Interested in: ", whom || "someone"', app)
        self.assertIn("esc(GENDER_LABELS[P.gender] || P.gender)", app)
