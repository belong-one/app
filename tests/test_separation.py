"""Real accounts and the demo are apart (DemoSession(real=True), server.APP and server.SESSION, separation_problems;
TRUST.md #127, #128): no synthetic people with real accounts, only seated accounts' listings on their board, matched by
the Matchmaker AI behind the same Warden checks as the demo, as each person's own agent OpenAI's model (with
OPENAI_API_KEY) or the rules and never Claude, separate stores, keys and Matchmakers, and a token of one never works on
the other. Sessions over stores in memory; stand-in judges and embedders; no network."""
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

    def test_real_accounts_use_the_matchmaker_ai_behind_the_wardens_check(self):
        """Real accounts are matched by the Matchmaker AI like the demo (TRUST.md #128): every request to its judge and
        embedder passes the Warden's check first (_judge_screen, _embed_screen), carries no hidden detail, first name
        or id, and is audited (A8, A32)."""
        judged, embedded = [], []

        def judge(request):
            judged.append(request)
            return probe.agreeable_judge(request)

        def embedder(request):
            embedded.append(request)
            return probe.stand_in_embedder(request)
        s = probe._real_world(5, judge, embedder)
        self.assertIsInstance(s.matcher, LLMMatcher)
        self.assertIsNotNone(s.matcher.judge)
        screens = []
        with mock.patch.object(s.warden, "exit_judge_request", wraps=s.warden.exit_judge_request) as jr, \
                mock.patch.object(s.warden, "exit_embed_request", wraps=s.warden.exit_embed_request) as er:
            with s.lock:
                a, b = probe._real_account(s, "Odile"), probe._real_account(s, "Bea")
                probe._real_listing(s, a, "Odile", "a chess partner")
                probe._real_listing(s, b, "Bea", "a chess partner")
                s.run_matchmaker()
            screens = [jr.call_count, er.call_count]
        self.assertEqual(len(s.intros), 1)
        self.assertTrue(judged and embedded)
        self.assertEqual(screens, [len(judged), len(embedded)])  # each one checked by the Warden first
        sent = repr(judged + embedded).lower()
        self.assertNotIn("odile", sent)
        self.assertNotIn("bea'", sent)
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])
        self.assertGreater(report["checked"]["judge_requests"], 0)
        self.assertGreater(report["checked"]["embed_requests"], 0)
        # A request the Warden refuses never reaches the judge.
        self.assertFalse(s._judge_screen({"focus": "a", "candidates": ["b"], "listings": {}}))
        s.store.close()

    def test_without_a_matchmaker_ai_nothing_is_matched_and_staff_are_told(self):
        s = probe._real_world(5)
        s._matchmaker_choice = None
        s._judge = None
        s.matcher, s.matchmaker_status = s._make_matchmaker()
        with s.lock:
            a, b = probe._real_account(s, "Odile"), probe._real_account(s, "Bea")
            probe._real_listing(s, a, "Odile", "a chess partner")
            probe._real_listing(s, b, "Bea", "a chess partner")
            s.run_matchmaker()
        self.assertEqual(s.intros, {})
        self.assertEqual(s.admin_state()["matchmaker"], "Matching is off: no Matchmaker AI")
        s.store.close()

    def test_their_own_agent_is_openais_or_the_rules_never_claude(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-not-a-key", "BELONG_AGENT": "claude"}):
            t = real()
            self.assertIsInstance(t.llm, OpenAIAgent)  # BELONG_AGENT isn't read for real accounts
            t.store.close()
        with mock.patch.dict(os.environ, {"BELONG_AGENT": "claude"}):
            os.environ.pop("OPENAI_API_KEY", None)
            t = real()
            self.assertIsNone(t.llm)  # no key: the rules, never Claude
            t.store.close()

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
        app.matcher = demo.matcher
        self.assertIn("the account site and the demo share a Matchmaker", server.separation_problems(app, demo))
        app.store.close()
        demo.store.close()

    def test_the_module_sessions_are_apart(self):
        self.assertTrue(server.APP.real)
        self.assertFalse(server.SESSION.real)
        self.assertIsNot(server.APP, server.SESSION)
        self.assertEqual(server.APP.personas, {})
        # The server builds no synthetic people at all: what is left of the demo (the trust page and the message
        # channel) runs on a session with none. Synthetic people exist only in tests and simulation runs.
        self.assertEqual(server.SESSION.personas, {})
        self.assertFalse(hasattr(server, "PEOPLE"))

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
