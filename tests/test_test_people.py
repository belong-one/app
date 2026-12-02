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

    def test_loaded_on_any_host_hosted_included(self):
        for host, env in [("127.0.0.1", {}), ("0.0.0.0", {}), ("127.0.0.1", {"BELONG_HOSTS": "belong.one", "BELONG_DB": "x"})]:
            s = probe._real_world(5)
            n, said = quiet(server.load_test_people, s, host, {"BELONG_TEST_PEOPLE": self.path, **env})
            self.assertEqual(n, 1, (host, env))
            self.assertIn("Test people: 1 simulated people added", said)
            self.assertEqual(list(s.test_people.values()), ["Noor"])
            self.assertIn("test1", s.board)
            s.store.close()

    def test_a_gzipped_file_is_read(self):
        import gzip
        with open(self.path, "rb") as f:
            raw = f.read()
        gz = self.path + ".gz"
        with open(gz, "wb") as f:
            f.write(gzip.compress(raw))
        try:
            n, _ = quiet(server.load_test_people, self.s, "0.0.0.0", {"BELONG_TEST_PEOPLE": gz})
            self.assertEqual(n, 1)
        finally:
            os.unlink(gz)

    def test_off_turns_them_all_off_even_the_packaged_file(self):
        n, said = quiet(server.load_test_people, self.s, "0.0.0.0", {"BELONG_TEST_PEOPLE": "off"})
        self.assertEqual((n, self.s.test_people, self.s.board.listings()), (0, {}, []))
        self.assertIn("off", said)

    def test_unset_reads_the_packaged_file_and_nothing_once_it_is_removed(self):
        packaged = os.path.join(os.path.dirname(server.__file__), "_test_people_check.json")
        with open(self.path, "rb") as f, open(packaged, "wb") as g:
            g.write(f.read())
        try:
            with mock.patch.object(server, "PRE_ALPHA_TEST_PEOPLE", "_test_people_check.json"):
                n, _ = quiet(server.load_test_people, self.s, "0.0.0.0", {})
            self.assertEqual(n, 1)
        finally:
            os.unlink(packaged)
        fresh = probe._real_world(7)
        for setting in ("", "_no_such_file.json"):
            with mock.patch.object(server, "PRE_ALPHA_TEST_PEOPLE", setting):
                n, said = quiet(server.load_test_people, fresh, "0.0.0.0", {})
            self.assertEqual((n, said, fresh.test_people, fresh.board.listings()), (0, "", {}, []), setting)
        fresh.store.close()

    def test_a_session_never_reads_a_file_by_itself(self):
        with mock.patch.dict(os.environ, {"BELONG_TEST_PEOPLE": self.path}):
            fresh = probe._real_world(6)
        self.assertEqual((fresh.test_people, fresh.board.listings()), ({}, []))
        fresh.store.close()

    def test_the_packaged_people_all_pass_the_wardens_entry_check_with_color_last_names(self):
        import gzip
        path = os.path.join(os.path.dirname(server.__file__), server.PRE_ALPHA_TEST_PEOPLE)
        if not server.PRE_ALPHA_TEST_PEOPLE or not os.path.isfile(path):
            self.skipTest("no packaged test people")
        with open(path, "rb") as f:
            people = json.loads(gzip.decompress(f.read()))["people"]
        with self.s.lock:
            added, refused = self.s.add_test_people(people)
        self.assertEqual((added, refused), (len(people), []))
        self.assertTrue(all(len(p["name"].split()) == 2 for p in people))
        self.assertEqual(len({p["name"] for p in people}), len(people))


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
