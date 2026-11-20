"""Simulated people reply in the demo (belong/persona_chat.py, DemoSession._persona_turn): a hello
when a real person matches with them, then answers to that person's messages, written only from what
they'd know. Never anyone's hidden details, open details among them. Tests use a stub model (no network)."""
from __future__ import annotations

import unittest

from belong.demo import PERSONA_REPLIES, REACTIONS, DemoSession
from belong.persona_chat import context
from belong.schema import HIDDEN, SHOWN
from tests.test_demo import fill
from tests.helpers import born


def climbers(s: DemoSession):
    """Two phones, each drafted by the rule-based agent in words on the demo's shared list of details in use
    ("a climbing partner", a level, free time, interests), each with hidden details of their own."""
    s.verify("A", "Yuki", born(27), "woman")
    s.agent_message("A", "Looking for a climbing partner in Osaka. I'm free on weekends, I'm an intermediate "
                         "climber and I'm into bouldering and ramen.")
    s.submit("A", fill(s.slots["A"].draft, hidden={"religion": "Buddhist", "me:interests": ["ramen"]}))
    s.verify("B", "Ren", born(29), "man")
    s.agent_message("B", "Looking for a climbing partner at Osaka gyms. I'm free weekends, I'm an intermediate "
                         "climber and I also like jazz and ramen.")
    s.submit("B", fill(s.slots["B"].draft, hidden={"religion": "Buddhist", "health": "ADHD"}))


class StubModel:
    def __init__(self, reply="Sounds fun! Saturday?", react=""):
        self.calls, self.reply, self.react = [], reply, react

    def chat_json(self, system, messages, schema):
        self.calls.append((system, messages))
        return {"reply": self.reply, "react": self.react}


def connected_to_a_synthetic_person(s: DemoSession, model=None):
    """Phone A says yes to someone synthetic, and they say yes too. The model plays simulated people
    from then on (the listings are drafted by the rule-based agent first)."""
    climbers(s)
    s.run_matchmaker(quiet=True)
    s.llm = model
    for st in s.phone_state("A")["intros"]:
        intro = s.intros[st["intro_id"]]
        other = intro.person_b if intro.person_a == "demoA-1" else intro.person_a
        if s._slot_of(other) is None:
            s.decisions[(intro.intro_id, other)] = True
            s.warden.record_decision(intro.intro_id, other, True)  # they already said yes
            s.decide("A", intro.intro_id, True)
            return intro.intro_id, other
    raise AssertionError("A has no synthetic match")


class SimulatedReplies(unittest.TestCase):
    def setUp(self):
        self.s = DemoSession(seed=7, agent=None)
        self.s.run_inline = True
        self.model = StubModel()

    def thread(self, intro_id):
        return next(i for i in self.s.phone_state("A")["intros"] if i["intro_id"] == intro_id)["thread"]

    def test_they_say_hello_when_you_match(self):
        intro_id, _ = connected_to_a_synthetic_person(self.s, self.model)
        t = self.thread(intro_id)
        self.assertEqual([(m["mine"], m["text"]) for m in t], [(False, "Sounds fun! Saturday?")])
        self.assertEqual(len(self.model.calls), 1)

    def test_they_answer_your_message_and_may_react(self):
        intro_id, _ = connected_to_a_synthetic_person(self.s, self.model)
        self.model.reply, self.model.react = "Haha, me too.", "😂"
        self.s.send_message("A", intro_id, "I only climb when there's ramen after, haha")
        t = self.thread(intro_id)
        self.assertEqual(t[-1]["text"], "Haha, me too.")
        self.assertEqual(t[-2]["reactions"], [{"emoji": "😂", "mine": False}])
        state = next(i for i in self.s.phone_state("A")["intros"] if i["intro_id"] == intro_id)
        self.assertFalse(state["typing"])
        self.assertTrue(state["simulated"])

    def test_the_model_never_sees_anyones_hidden_details(self):
        intro_id, other = connected_to_a_synthetic_person(self.s, self.model)
        self.s.send_message("A", intro_id, "Hi!")
        both = (self.s.board.listing("demoA-1"), self.s.board.listing(other))
        hidden = {v for listing in both for f in listing.fields if f.visibility == HIDDEN for v in f.strings()}
        shown = {v for listing in both for f in listing.fields if f.visibility != HIDDEN for v in f.strings()}
        hidden -= shown  # a value one of them shows openly (e.g. both don't smoke) may appear
        self.assertIn("Buddhist", hidden)
        self.assertIn("me:interests", {f.key for f in both[0].fields if f.visibility == HIDDEN})  # an open detail
        for system, messages in self.model.calls:
            sent = system + " ".join(m["content"] for m in messages)
            for value in hidden:
                self.assertNotIn(value, sent)
        self.assertIn("Yuki", self.model.calls[-1][0])  # they know the name A shows

    def test_two_real_people_get_no_simulated_replies(self):
        climbers(self.s)
        self.s.run_matchmaker(quiet=True)
        self.s.llm = self.model
        intro_id = next(i["intro_id"] for i in self.s.phone_state("A")["intros"]
                        if {self.s.intros[i["intro_id"]].person_a, self.s.intros[i["intro_id"]].person_b} == {"demoA-1", "demoB-1"})
        self.s.decide("A", intro_id, True)
        self.s.decide("B", intro_id, True)
        self.s.send_message("A", intro_id, "Hi Ren!")
        self.assertEqual(self.model.calls, [])

    def test_without_a_model_a_short_built_in_reply(self):
        intro_id, _ = connected_to_a_synthetic_person(self.s, None)
        self.s.send_message("A", intro_id, "Thanks for saying yes!")
        t = self.thread(intro_id)
        self.assertFalse(t[-1]["mine"])
        self.assertEqual(t[-2]["reactions"], [{"emoji": "🙏", "mine": False}])
        self.assertTrue(set(r["emoji"] for m in t for r in m["reactions"]) <= set(REACTIONS))

    def test_a_model_error_still_gets_a_reply(self):
        class Broken:
            def chat_json(self, *a):
                raise RuntimeError("down")
        intro_id, _ = connected_to_a_synthetic_person(self.s, Broken())
        self.assertEqual(len(self.thread(intro_id)), 1)

    def test_replies_stop_after_a_while(self):
        intro_id, _ = connected_to_a_synthetic_person(self.s, self.model)
        for n in range(PERSONA_REPLIES + 3):
            self.s.send_message("A", intro_id, f"message {n}")
        self.assertEqual(len(self.model.calls), PERSONA_REPLIES)
        self.assertTrue(self.s.room_state()["leak_report"]["ok"])


if __name__ == "__main__":
    unittest.main()


class WhatTheModelIsTold(unittest.TestCase):
    def test_open_details_read_as_plain_words_and_hidden_ones_never_appear(self):
        """Shown open details are told by name and whose they are (never a raw key), from the person's own
        shown fields and the introduction view the Warden made; hidden ones are never passed in at all."""
        mine = {"first_name": "Yuki", "city": "Osaka", "me:instrument": ("drums",), "both:genre": ("ska",)}
        view = {"fields": {"first_name": "Ren", "me:instrument": {"values": ["bass guitar"], "compare": "same",
                                                                   "steps": [], "required": True},
                           "them:noise tolerance": {"values": ["quiet", "moderate"], "compare": "steps",
                                                    "steps": ["quiet", "moderate", "lively"], "required": False}},
                "reason": "You share the same genre: ska."}
        ctx = context("Yuki", mine, "Looking for a bassist.", view)
        self.assertEqual(ctx["about_me"], "city: Osaka; instrument: drums; the genre: ska")
        self.assertEqual(ctx["about_them"], "instrument: bass guitar; would like their noise tolerance to be: quiet, "
                                            "moderate")
        self.assertEqual(ctx["their"], "Ren")
        self.assertNotIn("me:", ctx["about_me"] + ctx["about_them"])


class OpenAIChatModel(unittest.TestCase):
    def test_luna_writes_replies_and_the_other_tier_steps_in(self):
        """Simulated people's replies run on the LUNA tier at effort "none" (models.py); if the key doesn't have it,
        the TERRA tier's model writes them instead, and the presenter is told which one did."""
        import io
        import json
        import os
        import urllib.error
        from unittest import mock
        from belong import models
        from belong.agent_openai import OpenAIAgent
        luna, terra = models.TIER_MODELS[models.LUNA], models.TIER_MODELS[models.TERRA]
        asked = []

        def post(url, payload, headers):
            asked.append((payload["model"], payload.get("reasoning_effort")))
            if payload["model"] == luna:
                raise urllib.error.HTTPError(url, 404, "no", {}, io.BytesIO(b"{}"))
            return {"choices": [{"message": {"content": json.dumps({"reply": "Hi!", "react": ""})}}]}
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = OpenAIAgent(api_key="test", post=post)
        self.assertEqual(llm.chat_json("system", [], {}), {"reply": "Hi!", "react": ""})
        self.assertEqual(asked, [(luna, "none"), (terra, "none")])
        self.assertEqual(llm.describe(), f"OpenAI agent ({terra})")
        with mock.patch.dict(os.environ, {"OPENAI_CHAT_MODEL": "chat-x"}, clear=True):
            self.assertEqual(OpenAIAgent(api_key="test", post=post).chat_model, "chat-x")


class TakenOver(unittest.TestCase):
    def test_someone_taken_over_gets_no_simulated_replies(self):
        s = DemoSession(seed=7, agent=None)
        s.run_inline = True
        model = StubModel()
        intro_id, other = connected_to_a_synthetic_person(s, model)
        calls = len(model.calls)
        slot = s.take_over(other)
        s.send_message("A", intro_id, "Are you there?")
        self.assertEqual(len(model.calls), calls)  # the presenter answers as them now
        self.assertTrue(any(i["intro_id"] == intro_id for i in s.phone_state(slot)["intros"]))
