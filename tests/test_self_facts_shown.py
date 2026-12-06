"""What a person tells a listing's agent about themselves goes on that listing as a shown open detail about them, on
every kind of listing, dating too, so a match sees it; one tap hides it, and a request to keep it private saves it
hidden. It is also suggested for Your info (never added there by itself). A sensitive fact still goes only in its
hidden built-in detail and is never shown without the person's own confirm (TRUST.md #46, #3; the owner's decision,
2026-12-06). The prompt (agent_llm.SYSTEM_PROMPT, the about_me tool description) tells every model agent so, and the
OpenAI agent shares both. Examples are unrelated to any reported case: a language exchange in Bilbao and a dating
listing in Porto; facts like speaking Basque, rowing and chess. Stub models only, never the network."""
from __future__ import annotations

import dataclasses
import unittest
from unittest import mock

from belong import agent_llm, agent_openai
from belong.agent_llm import SYSTEM_PROMPT, UPDATE_LISTING_TOOL, ClaudeAgent, build_draft
from belong.demo import DemoSession
from belong.schema import ASK_FIRST, HIDDEN, SHOWN, split_key
from tests.helpers import born
from tests.test_agent_llm import ScriptedClient, reply, text, tool

EVERY_KIND = "- What they tell you about themselves, on every kind of listing, dating too"
OFF_LINE = "on this listing's profile"


def language_exchange(**more):
    args = {"kind": "other", "exactness": 0.6, "intent_text": "Looking for someone to swap Spanish and Basque over coffee "
            "in Bilbao.",
            "fields": [{"key": "headline", "values": ["Swapping languages over coffee"], "visibility": SHOWN},
                       {"key": "seeking", "values": ["a language exchange partner"], "visibility": SHOWN},
                       {"key": "offering", "values": ["a language exchange partner"], "visibility": SHOWN},
                       {"key": "city", "values": ["Bilbao"], "visibility": SHOWN},
                       {"key": "country", "values": ["Spain"], "visibility": SHOWN}],
            "details": [], "suggestions": [], "separate_listing": False, "new_listing": None, "about_me": [],
            "about_me_hidden": [], "same_role": True, "singles_out": False, ASK_FIRST: [],
            "wish_words": {"wants_gender": "", "wants_age": ""}}
    args.update(more)
    return args


def porto_dating(**more):
    args = {"kind": "dating", "exactness": 0.6, "intent_text": "Hoping to meet someone kind in Porto.",
            "fields": [{"key": "city", "values": ["Porto"], "visibility": SHOWN},
                       {"key": "country", "values": ["Portugal"], "visibility": SHOWN}],
            "details": [], "suggestions": [], "separate_listing": False, "new_listing": None, "about_me": [],
            "about_me_hidden": [], "same_role": False, "singles_out": False, ASK_FIRST: [],
            "wish_words": {"wants_gender": "", "wants_age": ""}}
    args.update(more)
    return args


def about_me_detail(name, values, visibility=SHOWN):
    return {"name": name, "about": "me", "compare": "same", "steps": [], "values": list(values),
            "visibility": visibility, "required": True, "their_words": ""}


def session(*replies):
    s = DemoSession(seed=11, agent=ClaudeAgent(client=ScriptedClient(*replies)), people=30)
    s.verify("A", "Iker", born(34), "man")
    return s


def mine(s):
    return s.slots["A"].listings[0]


def detail(s, name):
    return next((f for f in mine(s).draft["fields"] if split_key(f["key"]) == ("me", name)), None)


def last_said(s):
    return [m["text"] for m in mine(s).chat if m.get("from") == "agent"][-1]


def tells_every_kind(prompt: str) -> bool:
    """Whether a prompt tells the agent, for every kind of listing, to save what the person says about themselves as a
    shown open detail about them (hidden only on request, never a sensitive one) and also in about_me."""
    at = prompt.find(EVERY_KIND)
    if at < 0:
        return False
    bullet = prompt[at:prompt.find("\n- ", at + 1)]
    return all(w in bullet for w in ('open detail about "me"', "shown unless they ask to keep it private",
                                     "never something sensitive", "about_me"))


class ThePromptSaysItForEveryKind(unittest.TestCase):

    def test_every_kind_is_told_to_put_it_on_the_listing_shown(self):
        self.assertTrue(tells_every_kind(SYSTEM_PROMPT))
        not_dating = SYSTEM_PROMPT[SYSTEM_PROMPT.find("- For every kind except dating"):SYSTEM_PROMPT.find(EVERY_KIND)]
        self.assertNotIn("what the person says about themselves", not_dating)  # no longer only for other kinds

    def test_remove_the_rule_and_dating_is_left_out(self):
        at = SYSTEM_PROMPT.find(EVERY_KIND)
        without = SYSTEM_PROMPT[:at] + SYSTEM_PROMPT[SYSTEM_PROMPT.find("\n- ", at + 1) + 1:]
        self.assertFalse(tells_every_kind(without))

    def test_only_what_was_said_for_this_listing(self):
        at = SYSTEM_PROMPT.find(EVERY_KIND)
        bullet = SYSTEM_PROMPT[at:SYSTEM_PROMPT.find("\n- ", at + 1)]
        self.assertIn("Only what they told you for this listing", bullet)
        self.assertIn("what they said earlier for the other one stays with that one", bullet)

    def test_about_me_says_it_also_goes_on_the_listing(self):
        said = UPDATE_LISTING_TOOL["input_schema"]["properties"]["about_me"]["description"]
        self.assertIn("goes on this listing only as its open detail about me", said)
        self.assertIn("on every kind of listing", said)
        self.assertNotIn("never put on the listing", said)

    def test_the_openai_agent_shares_the_prompt_and_the_tool(self):
        self.assertIs(agent_openai.SYSTEM_PROMPT, SYSTEM_PROMPT)
        with open(agent_openai.__file__, encoding="utf-8") as f:
            source = f.read()
        self.assertIn('"parameters": UPDATE_LISTING_TOOL["input_schema"]', source)


class ASelfFactLandsShownOnTheListingAndAsASuggestion(unittest.TestCase):

    def check(self, args, name, value, words):
        s = session(reply(tool(args, "t1")), reply(text("Saved.")))
        s.agent_message("A", words)
        f = detail(s, name)
        self.assertIsNotNone(f)
        self.assertEqual(f["visibility"], SHOWN)
        self.assertIn(value, f["value"])
        pending = s._info_pending(s.slots["A"])
        self.assertIn((value, SHOWN), [(x["value"], x["visibility"]) for x in pending])
        self.assertNotIn(value, [v for i in s.slots["A"].info for v in i["values"]])  # suggested, never added by itself
        self.assertNotIn(OFF_LINE, last_said(s))  # it is on the profile: the off-profile line doesn't fire
        return s

    def test_on_a_language_exchange(self):
        self.check(language_exchange(details=[about_me_detail("languages", ["basque"])], about_me=["basque"]),
                   "languages", "basque", "I'd like to swap Spanish for Basque practice in Bilbao. I speak Basque.")

    def test_on_a_dating_listing(self):
        self.check(porto_dating(details=[about_me_detail("pastimes", ["rowing", "chess"])], about_me=["rowing", "chess"]),
                   "pastimes", "rowing", "Someone kind in Porto. I row most mornings and play chess.")

    def test_one_tap_hides_it(self):
        s = self.check(porto_dating(details=[about_me_detail("pastimes", ["chess"])], about_me=["chess"]),
                       "pastimes", "chess", "Someone kind in Porto. I play chess.")
        lid = mine(s).id
        s.set_visibility("A", lid, {detail(s, "pastimes")["key"]: HIDDEN})
        self.assertEqual(detail(s, "pastimes")["visibility"], HIDDEN)

    def test_without_the_detail_it_is_off_the_profile_and_said_so(self):
        # Remove the rule (the old dating behavior: only about_me, nothing on the listing): the value is off the
        # listing's profile and the reply's fixed words say so, so the binding fires only when it is truly off.
        s = session(reply(tool(porto_dating(about_me=["chess"]), "t1")), reply(text("Saved.")))
        s.agent_message("A", "Someone kind in Porto. I play chess.")
        self.assertIsNone(detail(s, "pastimes"))
        self.assertIn("Chess isn't on this listing's profile.", last_said(s))


class KeptPrivateOrSensitive(unittest.TestCase):

    def test_a_request_to_keep_it_private_saves_it_hidden(self):
        args = language_exchange(details=[about_me_detail("profession", ["carpenter"], HIDDEN)],
                                 about_me_hidden=["carpenter"])
        s = session(reply(tool(args, "t1")), reply(text("Saved, and kept hidden.")))
        s.agent_message("A", "Swap Spanish and Basque in Bilbao. I'm a carpenter, but keep that private.")
        self.assertEqual(detail(s, "profession")["visibility"], HIDDEN)
        self.assertIn(("carpenter", HIDDEN), [(x["value"], x["visibility"]) for x in s._info_pending(s.slots["A"])])

    def test_a_sensitive_fact_is_never_shown_without_their_confirm(self):
        args = porto_dating(fields=porto_dating()["fields"] + [{"key": "health", "values": ["asthma"],
                                                                 "visibility": SHOWN}])
        draft, problems, _ = build_draft(args, "Iker", "30-34")
        self.assertEqual(problems, [])
        health = next(f for f in draft["fields"] if f["key"] == "health")
        self.assertEqual(health["visibility"], HIDDEN)
        # Never as an open detail: the fixed rule refuses a sensitive word there, on any kind.
        for base in (porto_dating, language_exchange):
            _, problems, _ = build_draft(base(details=[about_me_detail("conditions", ["asthma"])]), "Iker", "30-34")
            self.assertTrue(problems)

    def test_remove_the_rule_and_a_sensitive_fact_shows(self):
        spec = agent_llm.FIELD_REGISTRY["health"]
        args = porto_dating(fields=porto_dating()["fields"] + [{"key": "health", "values": ["asthma"],
                                                                 "visibility": SHOWN}])
        # Both rules out (the sensitive built-in's start-hidden, and no sensitive word in anything shown): it shows.
        with mock.patch.dict(agent_llm.FIELD_REGISTRY, {"health": dataclasses.replace(spec, sensitive=False)}), \
                mock.patch.object(agent_llm, "mentions_sensitive", lambda *a, **k: False):
            draft, _, _ = build_draft(args, "Iker", "30-34")
        self.assertEqual(next(f for f in draft["fields"] if f["key"] == "health")["visibility"], SHOWN)


if __name__ == "__main__":
    unittest.main()
