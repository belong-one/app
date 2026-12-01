"""A local test server's simulated test people (server.load_test_people, DemoSession.add_test_people; TRUST.md #162):
read from BELONG_TEST_PEOPLE only on a loopback host with no hosted server's setting, refused otherwise, nothing without it; each listing through the
Warden's entry check (a refused one skipped), matched with real accounts by the same rules, answering a match and chat
the way the demo's synthetic people do, and back after every reset. Sessions over stores in memory; no network."""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from belong import probe, server
from belong.demo import DemoSession
from belong.schema import SHOWN


def person(name="Noor", wants="a chess partner", city="Lyon", **extra):
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": city, "seeking": wants, "offering": wants}.items()]
    return {"name": name, "gender": "woman", "birthday": probe.born(34),
            "listing": {"intent_text": f"Looking for {wants} in {city}.", "exactness": 0.6, "fields": rows}, **extra}


class AlwaysYes(random.Random):
    def random(self):
        return 0.0


class StubModel:
    def __init__(self):
        self.calls = []

    def chat_json(self, system, messages, schema):
        self.calls.append((system, messages))
        return {"reply": "Hello from the stub.", "react": ""}


def quiet(fn, *args, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kw)
    return result, out.getvalue()


class LoadingTheFile(unittest.TestCase):
    def setUp(self):
        self.s = probe._real_world(5)
        fd, self.path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump({"people": [person()]}, f)

    def tearDown(self):
        os.unlink(self.path)
        self.s.store.close()

    def test_loaded_on_a_loopback_host(self):
        for host in server.LOOPBACK_HOSTS:
            n, said = quiet(server.load_test_people, self.s, host, {"BELONG_TEST_PEOPLE": self.path})
            self.assertEqual(n, 1)
            self.assertIn("Test people: 1 added", said)
            self.assertEqual(list(self.s.test_people.values()), ["Noor"])
            self.assertIn("test1", self.s.board)

    def test_refused_on_loopback_when_a_hosted_servers_setting_is_set(self):
        for key in server.HOSTED_SETTINGS:
            env = {"BELONG_TEST_PEOPLE": self.path, key: "belong.one" if key == "BELONG_HOSTS" else "1"}
            n, said = quiet(server.load_test_people, self.s, "127.0.0.1", env)
            self.assertEqual((n, self.s.test_people, self.s.board.listings()), (0, {}, []), key)
            self.assertIn("ignored", said)

    def test_refused_on_every_other_host(self):
        n, said = quiet(server.load_test_people, self.s, "0.0.0.0", {"BELONG_TEST_PEOPLE": self.path})
        self.assertEqual((n, self.s.test_people, self.s.board.listings()), (0, {}, []))
        self.assertIn("ignored", said)

    def test_nothing_without_the_setting(self):
        n, said = quiet(server.load_test_people, self.s, "127.0.0.1", {})
        self.assertEqual((n, said, self.s.test_people, self.s.board.listings()), (0, "", {}, []))
        with mock.patch.dict(os.environ, {"BELONG_TEST_PEOPLE": self.path}):
            fresh = probe._real_world(6)  # a session never reads the file by itself
        self.assertEqual((fresh.test_people, fresh.board.listings()), ({}, []))
        fresh.store.close()

    def test_the_server_refuses_to_start_with_test_people_off_this_computer(self):
        with self.s.lock:
            self.s.add_test_people([person()])
        with mock.patch.object(server, "_bound_host", "0.0.0.0"):
            self.assertTrue(any("test people" in p for p in server.separation_problems(self.s, SimpleNamespace(store=None, real=False))))
        clear = {k: "" for k in server.HOSTED_SETTINGS}
        with mock.patch.object(server, "_bound_host", "127.0.0.1"), mock.patch.dict(os.environ, clear):
            self.assertFalse(any("test people" in p for p in server.separation_problems(self.s, SimpleNamespace(store=None, real=False))))
        for key in server.HOSTED_SETTINGS:  # the hosted VM listens on loopback behind its proxy
            with mock.patch.object(server, "_bound_host", "127.0.0.1"), mock.patch.dict(os.environ, {**clear, key: "1"}):
                self.assertTrue(any("test people" in p for p in server.separation_problems(self.s, SimpleNamespace(store=None, real=False))), key)


class TestPeople(unittest.TestCase):
    def setUp(self):
        self.s = probe._real_world(3)

    def tearDown(self):
        self.s.store.close()

    def test_a_refused_listing_is_skipped(self):
        bad = person(name="Ola")
        bad["listing"]["exactness"] = 7  # outside the schema: the Warden's entry check refuses it
        with self.s.lock:
            added, refused = self.s.add_test_people([bad, person(), "not a person"])
        self.assertEqual(added, 1)
        self.assertEqual([name for name, _ in refused], ["Ola", "test3"])
        self.assertEqual([l.person_id for l in self.s.board.listings()], ["test2"])
        with self.assertRaises(Exception):
            DemoSession(people=0, agent=None).add_test_people([person()])  # the demo has its own people

    def test_matches_a_real_account_answers_yes_and_says_hello_through_persona_chat(self):
        s = self.s
        with s.lock:
            s.add_test_people([person()])
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            self.assertTrue(s._board_is_real())
            s.run_matchmaker()
        self.assertEqual(len(s.intros), 1)
        intro = next(iter(s.intros.values()))
        self.assertIn("test1", (intro.person_a, intro.person_b))
        s.rng, s.llm = AlwaysYes(1), StubModel()
        s.decide(slot, intro.intro_id, True)
        self.assertTrue(s.warden.is_connected(intro.intro_id))  # the test person said yes by themselves
        self.assertEqual([m["from"] for m in s.threads[intro.intro_id]], ["test1"])
        self.assertEqual(s.threads[intro.intro_id][0]["text"], "Hello from the stub.")
        system, _ = s.llm.calls[0]
        self.assertIn("Noor", system)
        self.assertIn("simulated", system)
        s.send_message(slot, intro.intro_id, "Hi Noor, Saturday?")
        self.assertEqual(len(s.llm.calls), 2)
        self.assertEqual(s.threads[intro.intro_id][-1]["from"], "test1")
        mine = s.phone_state(slot)
        self.assertNotIn("test1", json.dumps(mine.get("listings")).replace(intro.intro_id, ""))
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])

    def test_without_a_model_the_built_in_reply(self):
        s = self.s
        with s.lock:
            s.add_test_people([person()])
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            s.run_matchmaker()
        intro = next(iter(s.intros.values()))
        s.rng = AlwaysYes(1)
        self.assertIsNone(s.llm)
        s.decide(slot, intro.intro_id, True)
        self.assertEqual(len(s.threads[intro.intro_id]), 1)

    def test_back_on_a_fresh_board_and_a_planted_listing_still_stops_matching(self):
        s = self.s
        with s.lock:
            s.add_test_people([person()])
            s.reset()
        self.assertEqual(list(s.test_people), ["test1"])
        self.assertIn("test1", s.board)
        from dataclasses import replace
        mine, who = s.board.listing("test1"), s.board.person("test1")
        s.warden.admit(replace(who, id="p990002"), replace(mine, person_id="p990002-1", owner_id="p990002"), s.board)
        err = io.StringIO()
        with s.lock, contextlib.redirect_stderr(err):
            self.assertFalse(s._board_is_real())
        self.assertIn("A25", [f["audit"] for f in s._leak_report()["findings"]])


if __name__ == "__main__":
    unittest.main()


class LocalMatchmaker(unittest.TestCase):
    """A local test server's real accounts matched by the Matchmaker AI (server.load_local_matchmaker,
    DemoSession.use_ai_matchmaker_locally; TRUST.md #163): only with BELONG_LOCAL_MATCHMAKER=ai on a server on this
    computer alone, refused otherwise, the rules without it, and the server refuses to start with it anywhere else.
    The judge is a stub over a stub HTTP layer: no network."""

    def setUp(self):
        from belong import demo
        from belong.matchmaker_openai import OpenAIJudge

        class Stubbed(OpenAIJudge):
            def __init__(self):
                super().__init__(api_key="test", post=lambda *a, **k: {"pairs": []})

        self.patch = mock.patch.object(demo, "OpenAIJudge", Stubbed)
        self.patch.start()
        self.s = probe._real_world(4)

    def tearDown(self):
        self.patch.stop()
        self.s.store.close()

    def test_on_only_on_this_computer_alone(self):
        from belong.matching.hybrid import LLMMatcher
        from belong.matching.matcher import OfflineMatcher
        on = {"BELONG_LOCAL_MATCHMAKER": "ai"}
        for host, env in (("0.0.0.0", on), ("127.0.0.1", {}), *(("127.0.0.1", {**on, k: "1"}) for k in server.HOSTED_SETTINGS)):
            ok, said = quiet(server.load_local_matchmaker, self.s, host, env)
            self.assertFalse(ok, (host, env))
            self.assertIsInstance(self.s.matcher, OfflineMatcher)
            self.assertEqual(bool(env) and "ignored" in said or not env and said == "", True, (host, env))
        ok, said = quiet(server.load_local_matchmaker, self.s, "127.0.0.1", on)
        self.assertTrue(ok)
        self.assertIsInstance(self.s.matcher, LLMMatcher)
        self.assertIn("Matchmaker AI", said)
        with self.s.lock:
            self.s.reset()
        self.assertIsInstance(self.s.matcher, LLMMatcher)  # kept through a reset
        clear = {k: "" for k in server.HOSTED_SETTINGS}
        demo = SimpleNamespace(store=None, real=False)
        with mock.patch.object(server, "_bound_host", "127.0.0.1"), mock.patch.dict(os.environ, clear):
            self.assertFalse([p for p in server.separation_problems(self.s, demo) if "rules" in p or "judge" in p])
        with mock.patch.object(server, "_bound_host", "0.0.0.0"):
            self.assertTrue([p for p in server.separation_problems(self.s, demo) if "rules" in p])

    def test_the_demo_has_no_local_switch(self):
        demo = DemoSession(people=0, agent=None)
        with self.assertRaises(Exception):
            demo.use_ai_matchmaker_locally()
