"""Real accounts' own agent (DemoSession(real=True), _make_agent, _agent_call; leaks A27; TRUST.md #132): OpenAI's model
agent when OPENAI_API_KEY is set (never Claude), for listing, info and Concierge turns; one failing turn answers with the
rules and the next tries the model again; the Matchmaker stays the rules; and what a person's agent is sent holds what
they are shown and their own hidden details, never another person's hidden data (A27 finds one planted). A stub HTTP
layer only: no network."""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from belong import probe
from belong.agent_llm import AgentUnavailable
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoSession
from belong.matching.matcher import OfflineMatcher
from belong.schema import HIDDEN, SHOWN
from tests.test_agent_llm import ScriptedPost, oa_text


class Post(ScriptedPost):
    """Answers every request with a plain reply (or fails while `down`), keeping each body."""

    def __init__(self):
        super().__init__()
        self.down = False

    def __call__(self, url, payload, headers):
        self.requests.append(json.loads(json.dumps(payload)))
        if self.down:
            raise AgentUnavailable("down for a moment")
        return oa_text("Thanks, noted.")


def pair():
    s = probe._real_world(21)
    post = Post()
    s.llm = OpenAIAgent(api_key="test-not-a-key", model="gpt-test", post=post)
    s.ai_audit = True
    canary, slots, lids = {}, {}, {}
    with s.lock:
        for name in ("Odile", "Bea"):
            slot = probe._real_account(s, name)
            slots[name], canary[name] = slot, probe._token()
            s.slots[slot].greeted = False
            lid = s.new_listing(slot)
            rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                    {"first_name": name, "country": "France", "city": "Lyon", "seeking": "a chess partner",
                     "offering": "a chess partner"}.items()]
            rows.append({"key": "neighborhood", "value": canary[name], "visibility": HIDDEN})
            s.submit(slot, {"intent_text": "Looking for a chess partner in Lyon.", "exactness": 0.6, "fields": rows},
                     lid)
            lids[name] = lid
        s.run_matchmaker()
    return s, post, slots, canary, lids


class TheirOwnAgent(unittest.TestCase):
    def test_openai_by_default_never_claude_and_the_rules_without_a_key(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-not-a-key", "BELONG_AGENT": "claude"}):
            s = DemoSession(people=0, real=True, verify=False)
            self.assertIsInstance(s.llm, OpenAIAgent)
            self.assertIsInstance(s.matcher, OfflineMatcher)
        with mock.patch.dict(os.environ, {"BELONG_AGENT": "openai"}):
            os.environ.pop("OPENAI_API_KEY", None)
            self.assertIsNone(DemoSession(people=0, real=True, verify=False).llm)
        self.assertIsNone(DemoSession(people=0, real=True, verify=False, agent=None).llm)

    def test_listing_info_and_concierge_turns_reach_the_model_and_only_their_own_hidden(self):
        s, post, slots, canary, lids = pair()
        try:
            a = slots["Odile"]
            before = len(post.requests)
            s.agent_message(a, "Weekday evenings suit me best.", lids["Odile"])
            s.info_message(a, "I teach maths.")
            s.main_message(a, "What's waiting for me?")
            mine = post.requests[before:]
            self.assertGreaterEqual(len(mine), 3)
            blob = json.dumps(mine, ensure_ascii=False)
            self.assertIn(canary["Odile"], blob)  # their own hidden detail goes to their own agent
            self.assertNotIn(canary["Bea"], blob)  # never anyone else's
            self.assertIn("Bea", blob)  # what they are shown does (the match waiting on them)
            self.assertEqual(s._leak_report()["checked"]["agent_requests"] >= 3, True)
            self.assertEqual([f for f in s._leak_report()["findings"] if f["audit"] == "A27"], [])
            self.assertIsInstance(s.matcher, OfflineMatcher)
        finally:
            s.store.close()

    def test_after_a_mutual_yes_still_never_the_others_hidden(self):
        s, post, slots, canary, lids = pair()
        try:
            with s.lock:
                intro = next(iter(s.intros))
                for slot in slots.values():
                    s.decide(slot, intro, True)
            before = len(post.requests)
            s.main_message(slots["Odile"], "Tell me about my matches.")
            s.agent_message(slots["Odile"], "Anything new?", lids["Odile"])
            self.assertNotIn(canary["Bea"], json.dumps(post.requests[before:], ensure_ascii=False))
            self.assertEqual([f for f in s._leak_report()["findings"] if f["audit"] == "A27"], [])
        finally:
            s.store.close()

    def test_one_failing_turn_falls_back_for_that_turn_only(self):
        s, post, slots, canary, lids = pair()
        try:
            a = slots["Odile"]
            post.down = True
            s.agent_message(a, "Weekday evenings suit me best.", lids["Odile"])
            self.assertIs(s.llm.__class__, OpenAIAgent)  # still the model for everyone
            chat = s.slots[a].listing(lids["Odile"]).chat
            self.assertEqual(chat[-1]["from"], "agent")  # answered all the same, by the rules
            post.down = False
            before = len(post.requests)
            s.agent_message(a, "Saturdays too.", lids["Odile"])
            self.assertGreater(len(post.requests), before)  # the next turn tries the model again
        finally:
            s.store.close()

    def test_a27_finds_another_persons_hidden_value_in_what_an_agent_was_sent(self):
        s, post, slots, canary, lids = pair()
        try:
            s.main_message(slots["Odile"], "Hello")
            with s.lock:
                s.agent_sent.append({"person": s.slots[slots["Odile"]].person.id, "method": "main_respond",
                                     "sent": {"args": [f"Their neighbourhood is {canary['Bea']}."]}})
                found = [f for f in s._leak_report()["findings"] if f["audit"] == "A27"]
            self.assertEqual(len(found), 1, found)
            self.assertNotIn(canary["Bea"], found[0]["detail"])
            with s.lock:
                s.store.set_username(s.account_of[slots["Bea"]], "bea_q7z", s._real_now(), 30, 30)
                s.agent_sent[-1] = {"person": s.slots[slots["Odile"]].person.id, "method": "main_respond",
                                    "sent": {"args": ["ask bea_q7z"]}}
                found = [f for f in s._leak_report()["findings"] if f["audit"] == "A27"]
            self.assertEqual(len(found), 1, found)
        finally:
            s.store.close()

    def test_a_simulated_reply_is_never_made_for_real_accounts(self):
        from belong import persona_chat
        import random
        with self.assertRaises(ValueError):
            persona_chat.reply(object(), {}, [], "x", ("👍",), random.Random(1), real=True)


if __name__ == "__main__":
    unittest.main()
