"""Plans and the admin panel (SPEC §2; belong/plans.py, belong/usage.py, DemoSession's plan methods, /admin).

Free has a daily allowance of tokens for the person's agents, one pool across every agent and the turns the app starts
itself: a notice once a day near it, in fixed words with a way to subscribe, and a pause at it until the next real
day (never one that matching runs bring sooner), while matching, answering matches, messages and settings carry on. Monthly includes the ID check
and has a high daily cap with the same notice. Counts come from the model's own usage fields, read strictly, and by
estimate where there are none (the rule-based agent). A plan is the account's alone: never on the board, and on no
phone but its own. The admin panel changes the numbers, every one checked, each change a receipt, and shows counts
only. No test calls the network or touches the server's admin file."""
from __future__ import annotations

import dataclasses
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from belong import plans, usage
from belong.agent_llm import ClaudeAgent
from belong.agent_openai import OpenAIAgent
from belong.demo import DemoError, DemoSession
from belong.schema import Listing, Person
from belong.warden import Clock
from belong.warden import verify_chain
from tests.helpers import gender_of
from tests.test_accounts import by_text
from tests.test_agent_llm import ScriptedClient, ScriptedPost, oa_text, reply, text
from tests.helpers import born

PAUSED_FREE = plans.NOTICE[("free", "paused")]


def session(llm=None, people=40) -> DemoSession:
    s = DemoSession(seed=7, agent=llm, people=people, wall=Clock("2026-10-12T09:00:00"))
    s.run_inline = True
    return s


def notices(chat) -> list:
    return [m["plan_notice"] for m in chat if m.get("plan_notice")]


class Counting(unittest.TestCase):
    """What a call used: the model's own usage fields, read strictly, else an estimate; only inside a person's turn."""

    def test_a_count_is_a_plain_whole_number_or_nothing(self):
        for bad in (True, 1.5, -3, "100", None, 10 ** 13, [5]):
            self.assertEqual(usage.count(bad), 0, bad)
        self.assertEqual(usage.count(1234), 1234)

    def test_openai_usage_is_read_and_a_missing_one_is_estimated(self):
        self.assertEqual(usage.openai_tokens({"usage": {"total_tokens": 900, "prompt_tokens": 1}}, {}), 900)
        self.assertEqual(usage.openai_tokens({"usage": {"prompt_tokens": 700, "completion_tokens": 50}}, {}), 750)
        self.assertEqual(usage.openai_tokens({"usage": {"total_tokens": "lots"}}, {}), 0)  # given, but not a count
        # The prompt read from OpenAI's cache counts a tenth (rounded up); never more of it than the prompt itself, and
        # a cached count that isn't a count is none.
        hit = {"prompt_tokens": 9000, "completion_tokens": 500, "total_tokens": 9500,
               "prompt_tokens_details": {"cached_tokens": 8000}}
        self.assertEqual(usage.openai_tokens({"usage": hit}, {}), 1000 + 800 + 500)
        self.assertEqual(usage.openai_tokens({"usage": {**hit, "prompt_tokens_details": {"cached_tokens": 99999}}}, {}),
                         900 + 500)
        self.assertEqual(usage.openai_tokens({"usage": {**hit, "prompt_tokens_details": {"cached_tokens": -1}}}, {}), 9500)
        self.assertEqual(usage.openai_tokens({"usage": {**hit, "prompt_tokens_details": "lots"}}, {}), 9500)
        self.assertEqual(usage.cached(1), 1)
        sent = {"messages": [{"role": "user", "content": "x" * 400}]}
        self.assertEqual(usage.openai_tokens({"choices": []}, sent), usage.estimate(sent, {"choices": []}))
        self.assertGreaterEqual(usage.openai_tokens({"choices": []}, sent), 100)

    def test_claude_usage_counts_input_output_and_the_cache(self):
        r = NS(usage=NS(input_tokens=500, output_tokens=40, cache_creation_input_tokens=10, cache_read_input_tokens=7),
               content=[])
        self.assertEqual(usage.claude_tokens(r, "sent"), 551)  # the 7 read from the cache count as 1 (a tenth, up)
        none = NS(content=[NS(type="text", text="y" * 80)])
        self.assertEqual(usage.claude_tokens(none, "x" * 400), usage.estimate("x" * 400, "y" * 80))

    def test_the_estimate_is_characters_over_four_and_never_nothing(self):
        self.assertEqual(usage.estimate("abcd" * 10), 10)
        self.assertEqual(usage.estimate("abcde"), 2)
        self.assertEqual(usage.estimate(""), 1)

    def test_a_call_outside_a_turn_counts_for_nobody_and_turns_inside_turns_count_once(self):
        usage.charge(500)  # no meter open: nothing to count it on, and no error
        with usage.metering() as outer:
            usage.charge(10)
            with usage.metering() as inner:
                usage.charge(7)
            usage.charge(True)  # not a count
        self.assertEqual((outer.tokens, inner.tokens), (10, 7))

    def test_each_agent_reports_what_its_calls_used(self):
        post = ScriptedPost({**oa_text("Hello."), "usage": {"total_tokens": 321}})
        with usage.metering() as m:
            OpenAIAgent(api_key="test", post=post).main_respond([], "Hi", "Noor", "", lambda t, a: (True, ""))
        self.assertEqual(m.tokens, 321)
        client = ScriptedClient(reply(text("Hello."), used=(400, 30)))
        with usage.metering() as m:
            ClaudeAgent(client=client).main_respond([], "Hi", "Noor", "", lambda t, a: (True, ""))
        self.assertEqual(m.tokens, 430)


class FreeAllowance(unittest.TestCase):
    """Free: one pool a day for every agent of theirs, a notice once near it, a pause at it until the next day."""

    def small(self, s, tokens=1000):
        s.set_plan_numbers({"free_tokens_per_day": tokens})

    def test_the_rule_based_agent_counts_by_estimate_and_pauses_at_the_allowance(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        self.small(s)
        st = s.slots["A"]
        s.new_listing("A")
        s.agent_message("A", "Looking for a sourdough baking partner in Ghent on Sundays.")
        self.assertGreater(st.used, 0)
        message = "I bake on Sundays and would love to share a wood-fired oven with someone nearby. " * 6
        while not s._paused(st):
            s.agent_message("A", message)
        chat = st.listing().chat
        self.assertEqual(notices(chat), ["warn", "paused"])  # each once, in this order
        warn, paused = (m for m in chat if m.get("plan_notice"))
        self.assertEqual(warn["text"], plans.NOTICE[("free", "warn")])
        self.assertEqual(paused["text"], PAUSED_FREE)
        self.assertTrue(warn["subscribe"] and paused["subscribe"])  # Free offers Monthly
        with self.assertRaises(DemoError) as e:
            s.agent_message("A", "One more thing.")
        self.assertEqual(str(e.exception), PAUSED_FREE)
        self.assertEqual(chat[-1], paused)  # nothing was taken in
        before = st.listing().draft
        s.prefill("A", "In Antwerp instead.")  # the instant reading waits too
        self.assertEqual(st.listing().draft, before)
        # Every agent of theirs shares the pool.
        with self.assertRaises(DemoError):
            s.info_message("A", "I'm a baker.")
        with self.assertRaises(DemoError):
            s.main_message("A", "Start a listing for a chess partner.")
        # The next real day it starts again from nothing.
        s.wall.advance(days=1)
        self.assertFalse(s._paused(st))
        s.agent_message("A", "Back again.")
        self.assertEqual(s.phone_state("A")["usage"]["paused"], False)

    def test_matching_runs_never_bring_the_next_day_sooner(self):
        """The demo's clock moves on with every Matchmaker run, which any phone (or the connector) can start; the day
        an allowance counts in is a real one, so a day of runs leaves a paused account paused."""
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        st = s.slots["A"]
        st.usage_day, st.used = s.wall.now()[:10], plans.daily_tokens(s.plan_numbers, "free")
        s.new_listing("A")
        for _ in range(30):
            s.clock.advance(hours=1)  # what thirty runs of "match" do
        self.assertTrue(s._paused(st))
        with self.assertRaises(DemoError) as e:
            s.agent_message("A", "Looking for a sourdough baking partner in Ghent on Sundays.")
        self.assertEqual(str(e.exception), PAUSED_FREE)

    def test_the_notice_comes_once_a_day_and_a_jump_past_both_says_only_that_they_paused(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        st = s.slots["A"]
        chat = []
        allowance, warn = plans.daily_tokens(s.plan_numbers, "free"), plans.warn_at(s.plan_numbers, "free")
        s._charge(st, warn, chat)
        s._charge(st, 1, chat)
        self.assertEqual(notices(chat), ["warn"])
        s.wall.advance(days=1)
        s._charge(st, allowance * 2, chat)
        self.assertEqual(notices(chat), ["warn", "paused"])  # the new day: straight to paused, no warning first
        s._charge(st, 10, chat)
        self.assertEqual(notices(chat), ["warn", "paused"])

    def test_a_model_agents_own_usage_is_what_counts(self):
        client = ScriptedClient(reply(text("Where in Ghent?"), used=(1200, 80)), reply(text("Not yet."), used=(300, 20)))
        s = session(ClaudeAgent(client=client))
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        s.new_listing("A")
        s.agent_message("A", "Looking for a sourdough baking partner.")
        self.assertEqual(s.slots["A"].used, 1600)
        self.assertEqual(s.phone_state("A")["usage"]["used"], 1600)

    def test_a_paused_model_agent_is_never_called_and_kept_changes_are_offered_on_the_phone(self):
        from tests.test_kept_changes import SOFA, kept, values
        from belong.agent_llm import build_draft
        client = ScriptedClient()  # any call would fail: nothing scripted
        s = session(ClaudeAgent(client=client))
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        mine = s.slots["A"].listing(s.new_listing("A"))
        mine.draft, problems, _ = build_draft(SOFA, "Noor", s.slots["A"].person.age_band)
        self.assertEqual(problems, [])
        s.slots["A"].usage_day, s.slots["A"].used = s.wall.now()[:10], plans.daily_tokens(s.plan_numbers, "free")
        s.keep_change("A", kept(mine.draft, {"me:colour": ["blue"]}))
        self.assertEqual(client.requests, [])
        self.assertIsNotNone(s.llm)  # paused is theirs alone: the agent stays on for everyone else
        offered = {o["key"]: o["after"] for o in s.phone_state("A")["listings"][0]["offers"]}
        self.assertEqual(offered, {"headline": "Selling a blue velvet sofa",
                                   "intent_text": "Selling my blue velvet sofa in Utrecht."})
        self.assertEqual(values(mine.draft)["me:colour"], ["blue"])  # their own change is kept
        with self.assertRaises(DemoError):
            s.agent_message("A", "Make it teal.")
        self.assertEqual(client.requests, [])

    def test_one_persons_pause_is_theirs_alone(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        s.verify("B", "Ravi", born(41), "man")
        s.slots["A"].usage_day, s.slots["A"].used = s.wall.now()[:10], 10 ** 6
        s.new_listing("B")
        s.agent_message("B", "Looking for a chess partner in Leeds.")  # B's agent carries on
        self.assertEqual(s.phone_state("B")["usage"]["paused"], False)
        self.assertEqual(s.phone_state("A")["usage"]["paused"], True)

    def test_matching_answers_messages_and_settings_carry_on_while_paused(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        lid = s.new_listing("A")
        s.agent_message("A", "Looking for a sourdough baking partner in Ghent on Sundays.")
        st = s.slots["A"]
        st.usage_day, st.used = s.wall.now()[:10], 10 ** 6
        s.set_settings("A", {"always_close": True})
        s.set_prefs("A", lid, {"notify_questions": True})
        s.set_tab("A", {"suggestions": False, "opportunities": False})
        s.update_profile("A", "Noora")
        self.assertTrue(s.slots["A"].settings["always_close"])
        try:
            s.run_matchmaker()
        except DemoError as e:  # nothing live yet is fine; a pause is never the reason
            self.assertNotEqual(str(e), PAUSED_FREE)


class Monthly(unittest.TestCase):
    def test_subscribing_includes_the_id_check_and_raises_the_cap_at_once(self):
        s = session()
        by_text(s, "A")
        st = s.slots["A"]
        st.usage_day, st.used = s.wall.now()[:10], plans.daily_tokens(s.plan_numbers, "free")
        self.assertTrue(s._paused(st))
        s.subscribe("A")
        self.assertEqual(st.plan, "monthly")
        self.assertTrue(st.person.verified)  # with no fee
        log = [e for e in s.events if "verified their account" in e["title"]]
        self.assertTrue(log and log[-1]["text"].startswith("Included with Monthly."))
        self.assertFalse(s._paused(st))  # today's count kept, against Monthly's cap
        self.assertEqual(s.phone_state("A")["usage"]["allowance"], s.plan_numbers["monthly_tokens_per_day"])
        with self.assertRaises(DemoError):
            s.subscribe("A")
        # The same notice near Monthly's cap, without an offer.
        chat = []
        s._charge(st, plans.warn_at(s.plan_numbers, "monthly") - st.used, chat)  # today's count up to the warning
        self.assertEqual([(m["text"], "subscribe" in m) for m in chat], [(plans.NOTICE[("monthly", "warn")], False)])
        # Back to Free: still verified.
        s.end_plan("A")
        self.assertEqual((st.plan, st.person.verified), ("free", True))
        self.assertTrue(s._paused(st))
        with self.assertRaises(DemoError):
            s.end_plan("A")

    def test_a_verified_account_subscribes_without_a_second_check(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        checks = len([e for e in s.events if "verified their account" in e["title"]])
        s.subscribe("A")
        self.assertEqual(len([e for e in s.events if "verified their account" in e["title"]]), checks)

    def test_a_simulated_persons_plan_never_changes(self):
        s = session()
        slot = s.take_over(next(iter(s.personas)))
        with self.assertRaises(DemoError):
            s.subscribe(slot)


class OwnPhoneOnly(unittest.TestCase):
    """A plan and its usage are the account's: on its own phone, never on another's, never on the board."""

    def test_the_phone_gets_its_own_plan_usage_and_verification_and_nobody_elses(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        by_text(s, "B")
        s.slots["A"].usage_day, s.slots["A"].used = s.wall.now()[:10], 4321
        s.subscribe("A")
        a, b = s.phone_state("A"), s.phone_state("B")
        self.assertEqual((a["plan"], a["id_verified"], a["usage"]["used"]), ("monthly", True, 4321))
        self.assertEqual((b["plan"], b["id_verified"], b["usage"]["used"]), ("free", False, 0))
        self.assertNotIn("4321", json.dumps(b))
        self.assertIsNone(session().phone_state("A")["usage"])  # no account, nothing to count

    def test_no_plan_or_count_reaches_the_person_or_a_listing(self):
        for cls in (Person, Listing):
            names = {f.name for f in dataclasses.fields(cls)}
            self.assertEqual(names & {"plan", "used", "usage", "tokens", "allowance"}, set(), cls)


class AdminNumbers(unittest.TestCase):
    """The admin panel's numbers: every change checked, all or nothing, each a receipt; counts only."""

    def test_a_change_is_checked_whole_and_receipted_one_by_one(self):
        s = session()
        start = len(s.warden.receipts)
        changed = s.set_plan_numbers({"free_tokens_per_day": 20_000, "pow_bits": 18, "warn_at_percent": 90})
        self.assertEqual(changed, ["free_tokens_per_day", "pow_bits"])  # warn_at_percent was already 90
        new = s.warden.receipts[start:]
        self.assertEqual([r.check for r in new], ["admin_setting", "admin_setting"])
        self.assertTrue(verify_chain([r.to_dict() for r in s.warden.receipts])[0])
        self.assertNotIn("20000", json.dumps([r.to_dict() for r in new]))  # what it is, only behind the audit key
        # One bad number refuses the whole change: nothing changes and nothing is receipted.
        for bad in ({"free_tokens_per_day": 999}, {"free_tokens_per_day": True}, {"free_tokens_per_day": 2.5},
                    {"pow_bits": 9, "no_such_number": 1}, {"monthly_tokens_per_day": 10_000},
                    {"pow_bits": 9, "warn_at_percent": 100}, ["pow_bits", 9], None):
            before, receipts = dict(s.plan_numbers), len(s.warden.receipts)
            with self.assertRaises(DemoError, msg=bad):
                s.set_plan_numbers(bad)
            self.assertEqual((s.plan_numbers, len(s.warden.receipts)), (before, receipts), bad)

    def test_the_doors_read_the_same_numbers(self):
        s = session()
        s.set_plan_numbers({"pow_bits": 9})
        self.assertEqual(s.doors.pow.challenge(s._real_now())["bits"], 9)

    def test_a_lower_allowance_applies_at_once(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        s.slots["A"].usage_day, s.slots["A"].used = s.wall.now()[:10], 5_000
        self.assertFalse(s._paused(s.slots["A"]))
        s.set_plan_numbers({"free_tokens_per_day": 5_000})
        self.assertTrue(s._paused(s.slots["A"]))
        # ...and says so in their main agent's chat, once, in the plan's fixed words, though no turn of theirs ran.
        chat = s.slots["A"].main_chat
        self.assertEqual([m["text"] for m in chat if m.get("plan_notice")], [PAUSED_FREE])
        s.set_plan_numbers({"free_tokens_per_day": 4_000})
        self.assertEqual(notices(chat), ["paused"])

    def test_back_to_free_past_its_allowance_says_they_paused(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        s.subscribe("A")
        st = s.slots["A"]
        st.usage_day, st.used = s.wall.now()[:10], plans.daily_tokens(s.plan_numbers, "free") + 10_000
        self.assertFalse(s._paused(st))
        s.end_plan("A")
        self.assertTrue(s._paused(st))
        self.assertEqual(st.main_chat[-1]["text"], PAUSED_FREE)
        self.assertTrue(st.main_chat[-1]["subscribe"])

    def test_counts_only_never_a_person(self):
        s = session()
        s.verify("A", "Noor", born(36), gender_of("Noor"))
        by_text(s, "B", name="Odile")
        s.subscribe("A")
        state = s.admin_state()
        self.assertEqual(set(state), {"numbers", "ranges", "counts", "matchmaker", "matching"})
        self.assertEqual(state["matchmaker"], "Matchmaker AI: a stand-in judge (no model)")  # fixed words, no data
        c = state["counts"]
        self.assertEqual(set(c), {"accounts", "by_door", "by_plan", "verified", "not_verified"})
        self.assertEqual(c["accounts"], len(s.personas) + 2)
        self.assertEqual(sum(c["by_door"].values()), c["accounts"])
        self.assertEqual(sum(c["by_plan"].values()), c["accounts"])
        self.assertEqual(c["verified"] + c["not_verified"], c["accounts"])
        self.assertEqual(c["by_plan"]["monthly"], 1)
        self.assertGreaterEqual(c["by_door"]["sms"], 1)
        blob = json.dumps(state)
        for who in ("Noor", "Odile", "demoA", "demoB", *list(s.personas)[:20]):
            self.assertNotIn(who, blob)
        for v in c["by_door"].values():
            self.assertIsInstance(v, int)


class AdminMatching(unittest.TestCase):
    """How matching is doing, on staff's admin panel (DemoSession.admin_matching, TRUST.md #74): counts, model names,
    fixed words and times only, never anything about a person; a judge resting after an error and a stopped run say so,
    and the server's error output gets one line in fixed words when a judge starts resting and when it answers again."""

    ALLOWED = {"ai": bool, "last_run_at": (str, type(None)), "stopped": (str, type(None)),
               "stopped_at": (str, type(None)), "last_run": dict, "decided": dict, "requests_out": int, "refused": int,
               "judge": dict, "embedder": dict}
    MODEL = {"model": str, "usage": dict, "resting": bool, "last_error": str, "last_status": int, "format": str,
             "requests_out": int, "refused": int}

    def check_shape(self, m):
        from belong.demo import MATCH_STOPPED
        self.assertLessEqual(set(m), set(self.ALLOWED))
        for k, v in m.items():
            self.assertIsInstance(v, self.ALLOWED[k], k)
        self.assertIn(m["stopped"], (None, *MATCH_STOPPED))
        counts = [m["decided"], {k: v for k, v in m["last_run"].items() if k != "dropped"},
                  m["last_run"].get("dropped", {})]
        for part in ("judge", "embedder"):
            if part in m:
                self.assertLessEqual(set(m[part]), set(self.MODEL))
                for k, v in m[part].items():
                    self.assertIsInstance(v, self.MODEL[k], k)
                counts.append(m[part].get("usage", {}))
        for c in counts:
            for k, n in c.items():
                self.assertRegex(k, r"^[a-z_]+$")
                self.assertIs(type(n), int)

    def assertNoCanary(self, state, canaries):
        """No canary anywhere in the JSON, keys included, in any case (a count under a lowercased name is a leak too)."""
        blob = json.dumps(state).lower()
        for canary in canaries:
            self.assertNotIn(canary.lower(), blob)

    def assertNoWord(self, state, word):
        """A short canary (a name that is also part of ordinary words) as a whole word, in any case."""
        self.assertNotRegex(json.dumps(state), r"(?i)\b" + re.escape(word) + r"\b")

    def test_counts_and_fixed_words_only_never_a_person(self):
        from tests.helpers import climbers

        def yes(request):
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.95}
                              for c in request["candidates"]], "hunts_one_person": []}
        s = DemoSession(seed=7, agent=None, matchmaker=yes)
        s.run_inline = True
        climbers(s)  # first names Yuki and Ren, and listing text of their own
        s.run_matchmaker()
        m = s.admin_state()["matching"]
        self.check_shape(m)
        self.assertTrue(m["ai"])
        self.assertIsNone(m["stopped"])
        self.assertIsNotNone(m["last_run_at"])
        self.assertTrue(m["decided"])
        self.assertNoCanary(s.admin_state(), ("Yuki", "Osaka", "bouldering", "ramen", "jazz", "Buddhist", "ADHD",
                                              *[l.id for st in s.slots.values() for l in st.listings],
                                              *list(s.personas)[:20]))
        self.assertNoWord(s.admin_state(), "Ren")

    def test_a_failing_judge_shows_resting_and_its_status_and_the_server_says_so_once(self):
        import contextlib
        import io
        from tests.helpers import climbers
        from tests.test_matchmaker_openai import http_error, judge, reply
        j, stub, clock = judge(http_error(503))
        s = DemoSession(seed=7, agent=None, matchmaker=j)
        s.run_inline = True
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            climbers(s)
            s.run_matchmaker()
            s.changes += 1
            s.run_matchmaker()  # still resting: no second line
        m = s.admin_state()["matching"]
        self.check_shape(m)
        self.assertTrue(m["judge"]["resting"])
        self.assertEqual((m["judge"]["last_error"], m["judge"]["last_status"]), ("the server answered 503", 503))
        self.assertEqual(m["stopped"], "judge resting")
        self.assertEqual(err.getvalue(), "Matchmaker AI judge resting after an error: the server answered 503 "
                                         "(status 503).\n")
        stub.outcomes = [reply()]
        clock.now += 10 ** 6  # the rest is over: the judge answers again, and the server says so once
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            s.changes += 1
            s.run_matchmaker()
        self.assertEqual(err.getvalue(), "Matchmaker AI judge answering again.\n")
        m = s.admin_state()["matching"]
        self.assertFalse(m["judge"]["resting"])
        self.assertNotEqual(m["stopped"], "judge resting")
        self.assertNoCanary(m, ("Yuki", "Osaka", "ramen"))
        self.assertNoWord(m, "Ren")

    def test_an_error_not_in_the_clients_own_words_is_never_shown(self):
        from belong.demo import ERROR_NOT_SHOWN, _admin_model
        for text in ("Yuki said 'meet in Osaka'", "the server answered 503 for Yuki", "Bea@example.com", "yuki",
                     "meet in osaka", "the server answered 50"):
            self.assertEqual(_admin_model({"model": "x", "last_error": text})["last_error"], ERROR_NOT_SHOWN)
        self.assertEqual(_admin_model({"model": "x", "last_error": "the key was rejected"})["last_error"],
                         "the key was rejected")

    def test_every_reason_the_client_gives_is_one_the_panel_knows(self):
        """Each _Failure the Matchmaker AI's client raises is a literal in FAILURE_WORDS or the status line, so the
        panel's exact check (demo._ADMIN_ERROR) shows it, and nothing else could get through."""
        import ast
        import inspect
        from belong import matchmaker_openai as mo
        from belong.demo import _ADMIN_ERROR
        calls = [n for n in ast.walk(ast.parse(inspect.getsource(mo))) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", None) == "_Failure"]
        self.assertTrue(calls)
        for call in calls:
            why = call.args[0]
            if isinstance(why, ast.Constant):
                self.assertIn(why.value, mo.FAILURE_WORDS)
            elif isinstance(why, ast.Name):
                self.assertIn(why.id, ("RESTING", "why"))
            else:  # the one f-string: the status line
                self.assertIsInstance(why, ast.JoinedStr)
                self.assertEqual(why.values[0].value, mo.FAILURE_STATUS)
                self.assertEqual(len(why.values), 2)
        for words in mo.FAILURE_WORDS:
            self.assertTrue(_ADMIN_ERROR.fullmatch(words))

    def test_a_stopped_run_shows_why_in_fixed_words(self):
        import contextlib
        import io
        from dataclasses import replace
        from belong import probe
        s = probe._real_world(3)
        with s.lock:
            a = probe._real_account(s, "Odile")
            probe._real_listing(s, a, "Odile", "a chess partner")
            lid = s.slots[a].listings[0].id
            mine, person = s.board.listing(lid), s.board.person(lid)
            s.warden.admit(replace(person, id="p990002"), replace(mine, person_id="p990002-1", owner_id="p990002"),
                           s.board)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(s.run_matchmaker())
        m = s.admin_state()["matching"]
        self.check_shape(m)
        self.assertEqual(m["stopped"], "board not real: listings with no account here")
        self.assertIsNotNone(m["stopped_at"])
        self.assertNoCanary(s.admin_state(), ("Odile", "chess", lid, "p990002"))


class AdminServer(unittest.TestCase):
    """Belong staff's numbers (/staff and /staff/api/numbers on the account site, a fresh staff session's alone; the
    staff routes' own server and accounts, test_admin_people.Served's, without its tests), checked, and kept in a file
    only by the running server."""

    def setUp(self):
        from belong import server
        from tests import test_admin_people
        self.server, self.served = server, test_admin_people.Served
        self.served.setUp(self)
        self.saved = dict(self.session.plan_numbers)
        # No test may write the server's file: fail loudly if anything tries.
        self.no_file = mock.patch.object(server, "save_admin", side_effect=AssertionError("wrote the admin file"))
        self.no_file.start()

    def tearDown(self):
        self.no_file.stop()
        self.served.tearDown(self)

    def browser(self, slot=None, made=None):
        return self.served.browser(self, slot, made)

    def staff(self):
        return self.served.staff(self)

    def test_the_page_is_served_and_uses_the_design_system(self):
        self.assertTrue(self.server.PRODUCT_FILES["/staff"][0].exists())
        page = self.server.PRODUCT_FILES["/staff"][0].read_text()
        self.assertIn('href="/ds/tokens.css"', page)
        self.assertIn('href="/ds/belong.css"', page)
        self.assertNotIn("nav.js", page)
        self.assertEqual(page.count('class="btn"'), 1)  # one primary button
        status, served = self.staff().get("/staff")
        self.assertEqual(status, 200)
        self.assertEqual(served, self.server._Handler._page(None, "admin.html").decode())  # the file itself
        self.assertEqual(self.browser(self.slot).get("/staff")[0], 404)  # anyone but staff: no such page
        script = self.server.PRODUCT_FILES["/staff.js"][0].read_text()  # the page's script: no inline script (ADMIN_CSP)
        self.assertIn('<script src="/staff.js"></script>', page)
        self.assertNotIn("<script>", page)
        self.assertNotIn("onclick", page + script)
        self.assertNotIn("/api/admin", script)
        for name in plans.NUMBERS:  # every number has its place on the page
            self.assertIn(f'"{name}"', script)

    def test_changes_are_checked_and_kept_in_memory_only_here(self):
        self.assertIsNone(self.server._admin_path)  # only serve() sets it
        staff = self.staff()
        status, out = staff.post("/staff/api/numbers", {"numbers": {"pow_bits": 99}})
        self.assertEqual(status, 400)
        self.assertIn("pow_bits", out["error"])
        new = self.saved["pow_bits"] + 1 if self.saved["pow_bits"] < 32 else 31
        status, out = staff.post("/staff/api/numbers", {"numbers": {"pow_bits": new}})
        self.assertEqual(status, 200, out)
        self.assertEqual((out["changed"], out["numbers"]["pow_bits"]), (["pow_bits"], new))
        self.assertEqual(self.session.plan_numbers["pow_bits"], new)
        self.assertNotIn(str(self.server.ADMIN_FILE), json.dumps(out))
        self.assertEqual(self.browser(self.slot).post("/staff/api/numbers", {"numbers": {"pow_bits": 9}})[0], 404)
        self.assertEqual(self.session.plan_numbers["pow_bits"], new)

    def test_the_file_round_trips_whole_and_a_bad_one_is_ignored(self):
        self.no_file.stop()
        try:
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "admin.json"
                numbers = {**plans.defaults(), "free_tokens_per_day": 12_345}
                self.server.save_admin(path, numbers=numbers)
                s = session()
                self.server.load_admin(s, path)
                self.assertEqual(s.plan_numbers["free_tokens_per_day"], 12_345)
                path.write_text(json.dumps({"numbers": {"free_tokens_per_day": 5}}))  # out of range
                t = session()
                with mock.patch("builtins.print"):
                    self.server.load_admin(t, path)
                self.assertEqual(t.plan_numbers, plans.defaults())
                self.server.load_admin(t, Path(d) / "missing.json")
                self.assertEqual(t.plan_numbers, plans.defaults())
        finally:
            self.no_file.start()
        self.assertNotEqual(self.server.ADMIN_FILE.parent.name, "")  # out/, git-ignored
        self.assertIn("out/", (Path(__file__).resolve().parent.parent / ".gitignore").read_text().split())

    def test_the_file_sits_beside_the_accounts_database_which_a_deploy_never_touches(self):
        # A deploy replaces out/ (deploy/belong-update): with BELONG_DB set, as on the hosted server, the numbers and
        # the added words are kept beside the database instead, so they outlast deploys as the accounts do.
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "lib" / "belong.db"
            self.assertEqual(self.server.admin_file({"BELONG_DB": str(db)}), db.resolve().parent / "admin.json")
        self.assertEqual(self.server.admin_file({}), self.server.ADMIN_FILE)
        self.assertIn("rm -rf /opt/belong/belong /opt/belong/out",
                      (Path(__file__).resolve().parent.parent / "deploy" / "belong-update").read_text())


if __name__ == "__main__":
    unittest.main()
