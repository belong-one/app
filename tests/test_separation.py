"""Real accounts and the demo are apart (DemoSession(real=True), server.APP and server.SESSION, separation_problems;
TRUST.md #127, #128): no synthetic people with real accounts, only seated accounts' listings on their board, the rules
Matchmaker only whatever the environment says, as each person's own agent OpenAI's model (with OPENAI_API_KEY) or the
rules and never Claude, separate stores and keys, and a token of one never
works on the other. Sessions over stores in memory; no network."""
from __future__ import annotations

import os
import secrets
import unittest
from unittest import mock

from belong import probe, server
from belong.accounts import AccountStore
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoError, DemoSession
from belong.matching.hybrid import LLMMatcher
from belong.matching.matcher import OfflineMatcher


def real(**kw):
    return DemoSession(people=0, real=True, verify=False, agent="auto", store=AccountStore(":memory:"),
                       account_key=secrets.token_bytes(32), **kw)


class RealSession(unittest.TestCase):
    def test_no_synthetic_people_no_seeded_badge_and_no_presenters_tools(self):
        s = real()
        self.assertEqual((s.personas, s.board.listings()), ({}, []))
        self.assertIsNone(s._seeded_number)
        with self.assertRaises(ValueError):
            DemoSession(people=5, real=True)
        for tool in (lambda: s.take_over("p001"), lambda: s.hand_back("p001"), lambda: s.attack(),
                     lambda: s.badge_batches(force=True)):
            with self.assertRaises(DemoError):
                tool()
        s.store.close()

    def test_rules_only_whatever_the_environment_says(self):
        seen = []
        judge = lambda request: seen.append(request) or {"pairs": [], "hunts_one_person": []}
        with self.assertRaises(ValueError):
            DemoSession(people=0, real=True, matchmaker=judge)
        with self.assertRaises(ValueError):
            DemoSession(people=0, real=True, matchmaker="ai")
        with mock.patch.dict(os.environ, {"BELONG_MATCHMAKER": "ai", "OPENAI_API_KEY": "sk-test-not-a-key",
                                          "BELONG_AGENT": "openai"}):
            s = real()
            self.assertIsInstance(s.matcher, OfflineMatcher)
            self.assertIsNone(s._judge)
            self.assertIsInstance(s.llm, OpenAIAgent)  # their own agent: OpenAI's model, never Claude (TRUST #132)
            s.reset()
            self.assertIsInstance(s.matcher, OfflineMatcher)
            self.assertIsInstance(s.llm, OpenAIAgent)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-not-a-key", "BELONG_AGENT": "claude"}):
            t = real()
            self.assertIsInstance(t.llm, OpenAIAgent)  # BELONG_AGENT isn't read for real accounts
            t.store.close()
        with mock.patch.dict(os.environ, {"BELONG_AGENT": "claude"}):
            os.environ.pop("OPENAI_API_KEY", None)
            t = real()
            self.assertIsNone(t.llm)  # no key: the rules, never Claude
            t.store.close()
        s.matcher = LLMMatcher(judge, rules=OfflineMatcher())  # forced in by hand
        self.assertFalse(s._judge_screen({"focus": "a", "candidates": ["b"], "listings": {}}))
        with self.assertRaises(DemoError):
            s._off_lock(judge)
        self.assertEqual(seen, [])
        self.assertEqual(s._judge_sent()[0] or [], [])
        s.store.close()

    def test_two_real_accounts_match_and_a_planted_listing_meets_nobody(self):
        s = probe._real_world(3)
        with s.lock:
            a, b = probe._real_account(s, "Odile"), probe._real_account(s, "Bea")
            probe._real_listing(s, a, "Odile", "a chess partner")
            probe._real_listing(s, b, "Bea", "a chess partner")
            s.run_matchmaker()
        self.assertEqual(len(s.intros), 1)
        self.assertTrue(s._leak_report()["ok"], s._leak_report()["findings"])
        from dataclasses import replace
        lid = s.slots[a].listings[0].id
        mine, person = s.board.listing(lid), s.board.person(lid)
        s.warden.admit(replace(person, id="p990002"), replace(mine, person_id="p990002-1", owner_id="p990002"), s.board)
        import contextlib
        import io
        err = io.StringIO()
        with s.lock, contextlib.redirect_stderr(err):
            self.assertFalse(s._board_is_real())
            self.assertFalse(s.run_matchmaker())
            self.assertEqual(s.details_in_use(), {})
        self.assertEqual(len(s.intros), 1)
        self.assertIn("1 listing(s)", err.getvalue())
        self.assertNotIn("Odile", err.getvalue())  # a count only
        report = s._leak_report()
        self.assertIn("A25", [f["audit"] for f in report["findings"]])
        s.store.close()

    def test_an_old_confirmed_address_is_kept_as_it_is(self):
        store = AccountStore(":memory:")
        key = secrets.token_bytes(32)
        account = store.create({"first_name": "Ines", "age_band": "30-34", "gender": "woman", "door": "sms",
                                "verified": False, "plan": "free", "settings": {}, "front": "app",
                                "channel_address": "ines@example.org"}, "2026-11-01T00:00:00Z")
        s = DemoSession(people=0, real=True, verify=False, store=store, account_key=key)
        with s.lock:
            slot = s.seat(account)
            s.update_profile(slot, "Inês")
            s.persist_accounts()
        self.assertEqual(store.get(account)["channel_address"], "ines@example.org")  # never cleared by a save
        self.assertEqual(s.channel.accounts, {})  # never linked to an inbox
        store.close()


class TwoSessions(unittest.TestCase):
    def test_the_server_refuses_to_start_on_a_mix(self):
        app, demo = real(), DemoSession(people=30, agent=None, store=AccountStore(":memory:"),
                                        account_key=secrets.token_bytes(32))
        self.assertEqual(server.separation_problems(app, demo), [])
        self.assertTrue(server.separation_problems(demo, demo))
        shared = DemoSession(people=0, real=True, verify=False)
        shared.store = demo.store
        self.assertIn("the account site and the demo share a store", server.separation_problems(shared, demo))
        app.llm = object()
        self.assertIn("real accounts have an agent other than OpenAI's", server.separation_problems(app, demo))
        app.store.close()
        demo.store.close()

    def test_the_module_sessions_are_apart(self):
        self.assertTrue(server.APP.real)
        self.assertFalse(server.SESSION.real)
        self.assertIsNot(server.APP, server.SESSION)
        self.assertEqual(server.APP.personas, {})

    def test_a_demo_token_never_works_on_the_account_site(self):
        # Each session's OAuth signs its access tokens with a key of its own (and keeps its grants in its own store),
        # so a token minted by the demo's is never one the account site's accepts.
        import time
        app, demo = real(), DemoSession(people=0, agent=None, store=AccountStore(":memory:"),
                                        account_key=secrets.token_bytes(32))
        issuer = "http://localhost:8000"
        token = demo.oauth.access_token("g" + "1" * 24, issuer + "/mcp", time.time(), "account:read")
        self.assertIsNone(app.oauth.check_access(token, issuer))
        self.assertIsNot(app.oauth, demo.oauth)
        self.assertIsNot(app.store, demo.store)
        app.store.close()
        demo.store.close()

if __name__ == "__main__":
    unittest.main()
