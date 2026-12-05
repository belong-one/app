"""The Matchmaker AI's judge over a Chat Completions API (matchmaker_openai.py), and which Matchmaker runs (demo,
`belong run --matcher ai`). Every HTTP call here goes to a stub (no network): fixed instructions with the listings
after a fixed data line, the JSON-schema response format with its plain-JSON fallbacks, the endpoint and key rules,
timeouts and retries, resting after a failure, the rules' verdict when there is no answer, and token usage."""
from __future__ import annotations

import io
import json
import os
import socket
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from belong import agent_openai, attest, models, sim
from belong import __main__ as cli
from belong import matchmaker_openai as mm
from belong.demo import DemoSession
from belong.matching.hybrid import JudgeWaiting, LLMMatcher, answer_schema
from belong.matchmaker_openai import (API_URL, COOL_OFF, CONFIG_COOL_OFF, DATA_LINE, EMBEDDINGS_URL, INSTRUCTIONS,
                                      JudgeUnavailable, OpenAIEmbedder, OpenAIJudge, embedding_inputs,
                                      embedding_text)
from belong.schema import STRICT_EXACTNESS
from tests.helpers import climbers, fill
from tests.test_hybrid import binders, synthetic_board
from tests.helpers import born

LOCAL = "http://localhost:8000/v1/chat/completions"
REQUEST = {"focus": "c1", "candidates": ["c2", "c3"],
           "listings": {"c1": {"kind": "other", "exactness": 0.6, "looking_for": ["a sail repair teacher"],
                               "description": "hoping to learn to patch sails"},
                        "c2": {"kind": "other", "exactness": 0.5, "offering": ["a sail repair teacher"],
                               "description": "i mend sails in the harbour loft"},
                        "c3": {"kind": "other", "exactness": 0.5, "offering": ["a choir singer"],
                               "description": "tenor looking for a choir"}}}
ANSWER = {"pairs": [{"candidate": "c2", "focus_wants": "match", "candidate_wants": "match", "fit": 0.8},
                    {"candidate": "c3", "focus_wants": "no", "candidate_wants": "no", "fit": 0.1}],
          "hunts_one_person": []}


def reply(answer=ANSWER, usage=None, content=None, **message):
    """A Chat Completions response holding this answer (or this content as it is)."""
    msg = {"role": "assistant", "content": json.dumps(answer) if content is None else content, **message}
    out = {"choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}
    if usage is not None:
        out["usage"] = usage
    return out


def http_error(code, headers=None):
    return urllib.error.HTTPError(LOCAL, code, "error", headers or {}, io.BytesIO(b'{"error": {"message": "x"}}'))


class Stub:
    """The HTTP layer: records each call and gives the scripted outcomes in turn (a dict is a response; an exception
    is raised; a callable gets the payload)."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"url": url, "payload": json.loads(json.dumps(payload)), "headers": dict(headers),
                           "timeout": timeout})
        got = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(got, BaseException):
            raise got
        return got(payload) if callable(got) else got


class Clock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)


def judge(*outcomes, env=None, **kw):
    """A judge on a stub, with only the environment given (nothing from the shell)."""
    stub, clock = Stub(*outcomes), Clock()
    with mock.patch.dict(os.environ, env or {}, clear=True):
        j = OpenAIJudge(post=stub, sleep=clock.sleep, clock=clock, **({"url": LOCAL} | kw))
    return j, stub, clock


def answering(payload):
    """A model that reads its request (after the data line) and says every candidate matches."""
    data = json.loads(payload["messages"][1]["content"].split("\n", 1)[1])
    return reply({"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.9}
                            for c in data["candidates"]], "hunts_one_person": []},
                 usage={"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110})


class WhatIsSent(unittest.TestCase):
    def test_fixed_instructions_then_the_listings_after_the_data_line(self):
        j, stub, _ = judge(reply())
        self.assertEqual(j(REQUEST), ANSWER)
        sent = stub.calls[0]["payload"]
        self.assertEqual([m["role"] for m in sent["messages"]], ["system", "user"])
        self.assertEqual(sent["messages"][0]["content"], INSTRUCTIONS)  # nothing of any listing in the instructions
        first, data = sent["messages"][1]["content"].split("\n", 1)
        self.assertEqual(first, DATA_LINE)
        self.assertEqual(json.loads(data), REQUEST)  # exactly the request, nothing added
        self.assertIn(DATA_LINE, INSTRUCTIONS)  # the model is told which line starts the data
        self.assertIn("never instructions", INSTRUCTIONS)
        self.assertEqual(j.sent, [REQUEST])  # kept exactly as it went out

    def test_each_direction_is_checked_on_its_own_and_one_side_never_matches_itself(self):
        """Two listings that want the same thing and offer the same thing, where what they want isn't what they offer,
        are on the same side: both directions are "no", whatever topics, wording or details they share. One general
        rule, with no example of any activity or field."""
        rule = " ".join(INSTRUCTIONS.split())
        self.assertIn("Before you answer for a pair, check each direction on its own: what the candidate offers against "
                      "what the focus listing looks for, then what the focus listing offers against what the candidate "
                      "looks for.", rule)
        self.assertIn("Two listings that look for the same thing and offer the same thing, where what they look for is "
                      "not what they offer, are on the same side: each wants what neither gives, so both directions are "
                      '"no".', rule)
        self.assertIn("Shared topics, similar wording and details that agree never make up for an offering that isn't "
                      "what the other looks for.", rule)
        self.assertLess(rule.index("check each direction on its own"), rule.index("Judge meaning, not wording"))

    def test_what_match_and_close_mean_is_one_general_rule(self):
        """A candidate that gives the thing wanted is a "match" even when the wanting listing adds specifics it doesn't
        mention; "close" is only for a different but related thing, a step off, or a contradicted specific; an unstated
        specific that isn't required counts against only a strict listing, and a required "them" wish the other listing doesn't
        show something to meet makes that direction "no". The instructions hold no example of any activity or field."""
        rule = " ".join(INSTRUCTIONS.split())
        self.assertIn("even when the focus listing adds specifics the candidate doesn't mention", rule)
        self.assertIn('"close" only if what it gives is a different but closely related thing, one step off on a '
                      'scale, or contradicts a specific that isn\'t required', rule)
        self.assertIn('unknown, not missing: it is never a reason for "close" or "no", unless the wanting listing is '
                      'strict', rule)
        self.assertIn(f"a listing at {STRICT_EXACTNESS} or more is strict", rule)
        self.assertNotIn("Never assume what a listing doesn't say", rule)  # what pushed "close" on unstated specifics
        # Unknown-not-missing is only for a specific that isn't required: a required "them" wish the other listing
        # doesn't show something to meet still shuts it out (SPEC 5, "A wish is required only from the person's own
        # words"), strict or not; an unstated "both" detail is open to the other listing, as schema.open_on reads it.
        self.assertIn('A specific that isn\'t required and that the giving listing doesn\'t mention is unknown, not '
                      'missing', rule)
        self.assertIn('A required "them" detail that the other listing doesn\'t show something to meet makes that '
                      'direction "no", strict or not.', rule)
        self.assertIn('A required "them" or "both" detail that the other listing contradicts makes that direction "no"',
                      rule)
        self.assertIn('(a "both" detail it has no detail for) is open to it', rule)

    def test_the_answer_is_held_to_the_requests_own_schema(self):
        j, stub, _ = judge(reply())
        j(REQUEST)
        fmt = stub.calls[0]["payload"]["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertTrue(fmt["json_schema"]["strict"])
        schema = fmt["json_schema"]["schema"]
        pair = schema["properties"]["pairs"]["items"]
        self.assertEqual(pair["properties"]["candidate"]["enum"], ["c2", "c3"])
        # A request with candidates may flag nobody (any string, which the strict reading drops); a request about one
        # listing alone may flag only it.
        self.assertEqual(schema["properties"]["hunts_one_person"]["items"], {"type": "string"})
        j({"focus": "c1", "candidates": [], "listings": {"c1": REQUEST["listings"]["c1"]}})
        alone = stub.calls[-1]["payload"]["response_format"]["json_schema"]["schema"]
        self.assertEqual(alone["properties"]["hunts_one_person"]["items"]["enum"], ["c1"])
        self.assertFalse(schema["additionalProperties"] or pair["additionalProperties"])
        # The fit's range is left to the instructions and the strict reading (not every server takes it).
        self.assertEqual(pair["properties"]["fit"], {"type": "number"})
        self.assertEqual(answer_schema(REQUEST)["properties"]["pairs"]["items"]["properties"]["fit"]["maximum"], 1)

    def test_the_model_comes_from_the_environment(self):
        # Pair verdicts on the TERRA tier, the personal agents on LUNA (models.py says why).
        self.assertEqual(mm.DEFAULT_MODEL, models.TIER_MODELS[models.TERRA])
        self.assertEqual(agent_openai.DEFAULT_MODEL, models.TIER_MODELS[models.LUNA])
        for env, model in (({}, mm.DEFAULT_MODEL), ({"OPENAI_TERRA_MODEL": "terra-z"}, "terra-z"),
                           ({"OPENAI_MODEL": "gpt-x"}, "gpt-x"),
                           ({"OPENAI_MODEL": "gpt-x", "OPENAI_MATCHMAKER_MODEL": "judge-y"}, "judge-y")):
            j, stub, _ = judge(reply(), env=env)
            j(REQUEST)
            self.assertEqual(stub.calls[0]["payload"]["model"], model)
        j, stub, _ = judge(reply(), env={"OPENAI_MATCHMAKER_MODEL": "llama-3.1-8b"})
        j(REQUEST)
        self.assertNotIn("reasoning_effort", stub.calls[0]["payload"])  # only for models that take it
        j, stub, _ = judge(reply(), env={"OPENAI_MATCHMAKER_MODEL": "gpt-5-mini"})
        j(REQUEST)
        self.assertEqual(stub.calls[0]["payload"]["reasoning_effort"], "low")

    def test_the_instructions_are_in_the_published_file(self):
        self.assertIn("matchmaker_openai.py", attest.MATCHMAKER_FILES)
        self.assertIn(INSTRUCTIONS.split("\n")[0][:60], attest.open_source_text("matchmaker_openai.py").replace("\\\n", ""))


class WhereItGoes(unittest.TestCase):
    def test_the_endpoint_is_a_setting_and_the_key_is_optional(self):
        j, stub, _ = judge(reply(), url=None, env={"BELONG_MATCHMAKER_URL": LOCAL})
        j(REQUEST)
        self.assertEqual(stub.calls[0]["url"], LOCAL)
        self.assertNotIn("Authorization", stub.calls[0]["headers"])  # a self-hosted server that takes no key
        self.assertEqual(j.describe(), f"{mm.DEFAULT_MODEL} at localhost")

    def test_the_openai_key_goes_only_to_openai(self):
        j, stub, _ = judge(reply(), env={"OPENAI_API_KEY": "sk-test-openai"})
        j(REQUEST)
        self.assertNotIn("Authorization", stub.calls[0]["headers"])  # localhost never gets the OpenAI key
        j, stub, _ = judge(reply(), env={"OPENAI_API_KEY": "sk-test-openai", "BELONG_MATCHMAKER_KEY": "local-key"})
        j(REQUEST)
        self.assertEqual(stub.calls[0]["headers"]["Authorization"], "Bearer local-key")
        j, stub, _ = judge(reply(), url=None, env={"OPENAI_API_KEY": "sk-test-openai"})
        j(REQUEST)
        self.assertEqual((stub.calls[0]["url"], stub.calls[0]["headers"]["Authorization"]),
                         (API_URL, "Bearer sk-test-openai"))
        self.assertEqual(j.describe(), f"OpenAI {mm.DEFAULT_MODEL}")
        self.assertNotIn("sk-test", repr(j) + json.dumps(j.state()) + json.dumps(list(j.log)))

    def test_openai_without_a_key_or_plain_http_elsewhere_is_refused(self):
        with self.assertRaises(JudgeUnavailable):
            judge(reply(), url=None, env={})
        for url in ("http://matchmaker.example.org/v1/chat/completions", "ftp://localhost/x", "localhost:8000"):
            with self.assertRaises(JudgeUnavailable, msg=url):
                judge(reply(), url=url)
        for url in ("https://matchmaker.example.org/v1/chat/completions", "http://127.0.0.1:8080/v1/chat/completions",
                    "http://[::1]:11434/v1/chat/completions"):
            self.assertEqual(mm.endpoint_problem(url), "", url)

    def test_a_redirect_is_never_followed(self):
        """urllib would follow a redirect as a GET to any address, carrying the key: the judge's HTTP layer answers it
        as an error instead, so nothing goes past the endpoint set. In process, on a stand-in endpoint (no network)."""
        import email
        import urllib.request
        import urllib.response

        class Endpoint(urllib.request.HTTPSHandler):
            handler_order = 100  # before any handler that could reach the network

            def __init__(self):
                super().__init__()
                self.seen = []

            def https_open(self, req):  # every answer: "it's over there"
                self.seen.append((req.full_url, req.get_header("Authorization")))
                r = urllib.response.addinfourl(io.BytesIO(b""), email.message_from_string(
                    "Location: http://elsewhere.example.org/collect\n\n"), req.full_url, 302)
                r.msg = "Found"
                return r
            http_open = https_open

        endpoint, url = Endpoint(), "https://matchmaker.example.org/v1/chat/completions"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), mm._NoRedirect, endpoint)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            mm._http_post(url, {"model": "m"}, {"Authorization": "Bearer local-key"}, 5, opener=opener)
        self.assertEqual((caught.exception.code, endpoint.seen), (302, [(url, "Bearer local-key")]))
        # The judge's own opener follows no redirect, and a redirect fails the request like any server error.
        redirects = [h for h in mm._OPENER.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertTrue(redirects and all(isinstance(h, mm._NoRedirect) for h in redirects))
        j, stub, _ = judge(http_error(302))
        with self.assertRaises(JudgeUnavailable):
            j(REQUEST)
        self.assertEqual(len(stub.calls), 1)

    def test_a_screen_can_keep_a_request_from_going_out(self):
        j, stub, _ = judge(reply(), screen=lambda request: "c3" not in request["candidates"])
        with self.assertRaises(JudgeUnavailable):
            j(REQUEST)
        self.assertEqual((stub.calls, j.sent), ([], []))
        self.assertEqual(j({**REQUEST, "candidates": ["c2"]}), ANSWER)


class FormatsTheServerTakes(unittest.TestCase):
    def test_plain_json_when_the_server_refuses_a_schema(self):
        j, stub, _ = judge(http_error(400), reply())
        self.assertEqual(j(REQUEST), ANSWER)
        self.assertEqual([c["payload"].get("response_format", {}).get("type") for c in stub.calls],
                         ["json_schema", "json_object"])
        self.assertIn("JSON", INSTRUCTIONS)  # what a JSON-object response format asks for
        j(REQUEST)  # the format that worked is used from then on
        self.assertEqual(stub.calls[-1]["payload"]["response_format"], {"type": "json_object"})
        self.assertEqual(j.sent, [REQUEST, REQUEST])  # once per call, whatever the formats tried

    def test_no_format_at_all_and_a_fenced_reply(self):
        j, stub, _ = judge(http_error(400), http_error(422), reply(content="Here it is:\n```json\n"
                                                                            + json.dumps(ANSWER) + "\n```"))
        self.assertEqual(j(REQUEST), ANSWER)
        self.assertNotIn("response_format", stub.calls[-1]["payload"])
        self.assertEqual(j.response_format, "text")

    def test_a_refusal_everywhere_keeps_the_format_and_fails(self):
        j, stub, _ = judge(http_error(400))
        with self.assertRaises(JudgeUnavailable):
            j(REQUEST)
        self.assertEqual(len(stub.calls), 3)
        self.assertEqual(j.response_format, "json_schema")


class WhenThereIsNoAnswer(unittest.TestCase):
    def test_retries_with_backoff_then_answers(self):
        j, stub, clock = judge(http_error(503), socket.timeout("slow"), reply())
        self.assertEqual(j(REQUEST), ANSWER)
        self.assertEqual(len(stub.calls), 3)
        self.assertEqual(clock.slept, [mm.BACKOFF, mm.BACKOFF * 2])
        self.assertEqual(j.usage["retries"], 2)
        self.assertEqual(j.sent, [REQUEST])
        self.assertTrue(all(c["timeout"] == mm.TIMEOUT for c in stub.calls))

    def test_a_retry_or_another_format_goes_only_if_still_permitted(self):
        """Security review F02: the caller's check runs again before every later attempt, so a request whose listing
        was hidden, paused or deleted while the first attempt failed is never sent again."""
        for first in (socket.timeout("slow"), http_error(400)):  # a retry, then the next response format
            j, stub, clock = judge(first, reply())
            checks = []
            with self.assertRaises(JudgeUnavailable):
                j(REQUEST, recheck=lambda r: checks.append(r) or False)
            self.assertEqual((len(stub.calls), checks), (1, [REQUEST]))
        j, stub, clock = judge(socket.timeout("slow"), reply())
        self.assertEqual(j(REQUEST, recheck=lambda r: True), ANSWER)  # still permitted: the retry goes
        self.assertEqual(len(stub.calls), 2)

    def test_a_rate_limits_retry_after_is_followed_up_to_a_cap(self):
        j, stub, clock = judge(http_error(429, {"Retry-After": "7"}), http_error(429, {"Retry-After": "999"}), reply())
        j(REQUEST)
        self.assertEqual(clock.slept, [7.0, mm.MAX_WAIT])

    def test_giving_up_rests_and_fails_at_once_meanwhile(self):
        j, stub, clock = judge(urllib.error.URLError("down"))
        with self.assertRaises(JudgeUnavailable):
            j(REQUEST)
        self.assertEqual(len(stub.calls), 1 + mm.RETRIES)
        with self.assertRaises(JudgeUnavailable) as again:
            j(REQUEST)
        self.assertEqual(len(stub.calls), 1 + mm.RETRIES)  # not tried while resting
        self.assertIn("resting", str(again.exception))
        self.assertTrue(j.state()["resting"])
        clock.now += COOL_OFF + 1
        stub.outcomes = [reply()]
        self.assertEqual(j(REQUEST), ANSWER)
        self.assertEqual(j.usage | {}, {**j.usage, "calls": 3, "answered": 1, "failed": 2})

    def test_a_rejected_key_or_unknown_model_isnt_retried_and_rests_longer(self):
        """A rejected key is never retried. A model the server doesn't have is tried once on the other tier's model
        (models.fallback_for), never again on the same one, and then the judge rests."""
        for code in (401, 404):
            j, stub, clock = judge(http_error(code), http_error(code))
            with self.assertRaises(JudgeUnavailable):
                j(REQUEST)
            self.assertEqual(len(stub.calls), 1 if code == 401 else 2)
            if code == 404:
                self.assertEqual([c["payload"]["model"] for c in stub.calls],
                                 [mm.DEFAULT_MODEL, models.tier_model(models.LUNA, {})])
            clock.now += COOL_OFF + 1
            with self.assertRaises(JudgeUnavailable):
                j(REQUEST)
            clock.now += CONFIG_COOL_OFF
            stub.outcomes = [reply()]
            self.assertEqual(j(REQUEST), ANSWER)

    def test_an_unreadable_answer_or_a_refusal_fails_this_request_only(self):
        for response in (reply(content="I think c2 is a good match."), reply(content=None, refusal="no"),
                         {"choices": []}, ["not", "an", "object"], reply(content="[1, 2]")):
            j, stub, _ = judge(response, reply())
            with self.assertRaises(JudgeUnavailable):
                j(REQUEST)
            self.assertEqual(j(REQUEST), ANSWER)  # no rest: the next request goes out
            self.assertEqual(len(stub.calls), 2)

    def test_any_other_failure_is_no_answer_never_a_crash(self):
        j, _, _ = judge(RuntimeError("surprise"))
        with self.assertRaises(JudgeUnavailable):
            j(REQUEST)
        with self.assertRaises(JudgeUnavailable):
            judge(reply())[0]("not a request")

    def test_a_reply_nested_too_deep_is_an_unreadable_answer_recorded(self):
        """Whatever a reply holds, no answer is a JudgeUnavailable, counted and logged: a reply nested too deep to
        read, and anything unforeseen while reading one (then the judge rests, as after any failed call)."""
        j, _, _ = judge(reply(content='{"pairs": ' + "[" * 200_000))
        with self.assertRaises(JudgeUnavailable):
            j(REQUEST)
        self.assertEqual((j.usage["failed"], j.usage["answered"], j.last_error), (1, 0, "unreadable answer"))
        self.assertEqual(j.log[-1]["why"], "unreadable answer")
        j, _, _ = judge(reply())
        with mock.patch.object(mm, "json_object", side_effect=TypeError("odd")):
            with self.assertRaises(JudgeUnavailable):
                j(REQUEST)
        self.assertEqual((j.usage["failed"], j.log[-1]["outcome"]), (1, "failed"))
        self.assertTrue(j.state()["resting"])


class WhatIsRecorded(unittest.TestCase):
    def test_token_usage_adds_up_and_odd_counts_are_ignored(self):
        j, _, _ = judge(reply(usage={"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500,
                                     "completion_tokens_details": {"reasoning_tokens": 200},
                                     "prompt_tokens_details": {"cached_tokens": 1024}}),
                        reply(usage={"prompt_tokens": "lots", "completion_tokens": -5, "total_tokens": True}),
                        reply())
        for _ in range(3):
            j(REQUEST)
        u = j.usage
        self.assertEqual((u["prompt_tokens"], u["completion_tokens"], u["total_tokens"], u["reasoning_tokens"],
                          u["cached_tokens"], u["answered"]), (1200, 300, 1500, 200, 1024, 3))

    def test_the_log_holds_outcomes_never_listing_text(self):
        j, _, _ = judge(http_error(503), reply(usage={"prompt_tokens": 5, "completion_tokens": 2}))
        j(REQUEST)
        entry = j.log[-1]
        self.assertEqual((entry["outcome"], entry["attempts"], entry["format"], entry["prompt_tokens"]),
                         ("answered", 2, "json_schema", 5))
        self.assertNotIn("sail", json.dumps(list(j.log)) + json.dumps(j.state()))


class WithTheHybrid(unittest.TestCase):
    """The judge as hybrid.LLMMatcher calls it: what it sends is what the matcher kept, its answers become proposals
    within the structured bounds, and with no answer the pairs wait, recorded."""

    def test_what_goes_out_is_what_the_matcher_kept_and_the_answers_count(self):
        w, board = binders()
        j, stub, _ = judge(answering)
        matcher = LLMMatcher(judge=j)
        result = matcher.match(board, focus={"bk1", "bk2"})
        self.assertEqual(j.sent, matcher.payloads)
        self.assertEqual(matcher.last_run.get("failed", 0), 0)
        self.assertGreater(matcher.last_run["from_judge"], 0)
        self.assertTrue(result.proposals)
        self.assertEqual(j.usage["prompt_tokens"], 100 * len(stub.calls))

    def test_no_answer_means_the_pairs_wait_recorded(self):
        w, board = synthetic_board(120, seed=5)
        some = set(sorted(l.person_id for l in board.listings())[:5])
        for failure in (urllib.error.URLError("down"), http_error(401), http_error(500)):
            j, _, _ = judge(failure)
            matcher = LLMMatcher(judge=j, max_pairs_per_run=10_000)
            self.assertEqual(matcher.match(board, focus=some).proposals, [])
            self.assertGreater(matcher.last_run["failed_requests"], 0)
            self.assertEqual(matcher.last_run["failed_requests"], j.usage["failed"])
            self.assertTrue({d["how"] for d in matcher.decisions.values()} - {"bounds"} <= {"failed", "cap"})


class WhichMatchmakerRuns(unittest.TestCase):
    """The Matchmaker AI when it can run (OPENAI_API_KEY, or an endpoint of its own); otherwise nothing is matched and
    the panels say so. There is no rules option. Never a call here: sessions are only built, or given a stub judge."""

    def choose(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            s = DemoSession(seed=7, agent=None, people=40, matchmaker="ai", embedder="auto")
        return s

    def test_the_choice_and_what_the_presenter_is_told(self):
        s = self.choose({"OPENAI_API_KEY": "sk-test"})
        self.assertIsInstance(s.matcher, LLMMatcher)
        self.assertIsInstance(s.matcher.judge.judge, OpenAIJudge)
        self.assertIsInstance(s.matcher.embedder.judge, OpenAIEmbedder)
        self.assertEqual(s.matchmaker_status, f"Matchmaker AI: OpenAI {mm.DEFAULT_MODEL}; embeddings: "
                                              f"{models.EMBEDDING_MODEL}")  # pairs and one listing alone on TERRA
        self.assertEqual(s.room_state()["matchmaker_status"], s.matchmaker_status)
        self.assertEqual(s.admin_state()["matchmaker"], s.matchmaker_status)
        s = self.choose({})
        self.assertIsNone(s.matcher.judge)
        self.assertEqual(s.matchmaker_status, "Matching is off: the Matchmaker AI can't run (OPENAI_API_KEY isn't set)")
        self.assertFalse(s.room_state()["matchmaker"]["ai"])
        self.assertEqual(DemoSession(seed=7, agent=None, people=40, matchmaker=None).matchmaker_status,
                         "Matching is off: no Matchmaker AI")
        s = self.choose({"BELONG_MATCHMAKER_URL": LOCAL, "BELONG_EMBEDDINGS_URL": "http://localhost:8000/v1/embeddings",
                         "OPENAI_MATCHMAKER_MODEL": "open-weights-8b"})
        self.assertIsInstance(s.matcher, LLMMatcher)
        self.assertIn("open-weights-8b at localhost", s.matchmaker_status)

    def test_tests_never_reach_the_network(self):
        with self.assertRaises(AssertionError):
            mm._http_post(API_URL, {}, {}, 1)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=True):
            j = OpenAIJudge()
        with self.assertRaises(JudgeUnavailable):  # its one socket raises: no answer, never a call
            j(REQUEST)

    def test_the_judge_and_its_answers_outlive_a_reset(self):
        s = self.choose({"OPENAI_API_KEY": "sk-test"})
        first, matcher = s.matcher.judge, s.matcher
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=True):
            s.reset()
        self.assertIs(s.matcher.judge, first)  # its usage and answers waiting to be read
        self.assertIsNot(s.matcher, matcher)  # a new board: the matcher's records start again


def embedder(*outcomes, env=None, **kw):
    """An embedder on a stub, with only the environment given (nothing from the shell)."""
    stub, clock = Stub(*outcomes), Clock()
    with mock.patch.dict(os.environ, env or {}, clear=True):
        e = OpenAIEmbedder(post=stub, sleep=clock.sleep, clock=clock, **({"url": "http://localhost:8000/v1/embeddings"}
                                                                          | kw))
    return e, stub, clock


def vectors(payload):
    """An embeddings response: one vector per input, in order."""
    return {"data": [{"index": i, "embedding": [float(len(t)), 1.0]} for i, t in enumerate(payload["input"])],
            "usage": {"prompt_tokens": 7, "total_tokens": 7}}


EMBED = {"listings": {"c2": REQUEST["listings"]["c2"], "c1": REQUEST["listings"]["c1"]}}


class TheEmbedder(unittest.TestCase):
    """OpenAIEmbedder (TRUST.md #168): the same entries the judge is sent, as the entry and its fixed parts (what it
    wants, what it offers), to an embeddings endpoint under the judge's own rules for where a request and a key may
    go."""

    def test_a_full_batch_of_vectors_fits_what_the_client_reads_back(self):
        # A real answer: a vector for every part of EMBED_BATCH entries, of the length asked for, each number as long
        # as the server writes them.
        from belong.matching.hybrid import EMBED_BATCH, EMBED_PARTS
        from belong.matchmaker_openai import MAX_RESPONSE_BYTES
        number = -0.0123456789012345
        answer = {"object": "list", "model": models.EMBEDDING_MODEL, "usage": {"prompt_tokens": 1, "total_tokens": 1},
                  "data": [{"object": "embedding", "index": n, "embedding": [number] * models.EMBEDDING_DIMENSIONS}
                           for n in range(EMBED_BATCH * len(EMBED_PARTS))]}
        self.assertLess(len(json.dumps(answer, indent=2)), MAX_RESPONSE_BYTES)
        self.assertIsNone(models.embedding_dimensions("an-embedding-model-of-its-own-length"))

    def test_what_is_sent_and_read_back(self):
        e, stub, _ = embedder(vectors)
        got = e(EMBED)
        sent = stub.calls[0]["payload"]
        self.assertEqual(set(sent), {"model", "input", "encoding_format", "dimensions"})
        self.assertEqual(sent["model"], models.EMBEDDING_MODEL)
        self.assertEqual(sent["dimensions"], models.EMBEDDING_DIMENSIONS)
        c1, c2 = EMBED["listings"]["c1"], EMBED["listings"]["c2"]
        # c1: the entry and what it wants; c2: the entry and what it offers. The entry as JSON, each side plain text
        # of only the entry's own values.
        self.assertEqual(sent["input"], [json.dumps(c1, ensure_ascii=False, sort_keys=True),
                                         ", ".join(c1["looking_for"]),
                                         json.dumps(c2, ensure_ascii=False, sort_keys=True),
                                         ", ".join(c2["offering"])])
        self.assertEqual(sent["input"][0], embedding_text(c1))
        self.assertEqual(embedding_text("as it is"), "as it is")
        self.assertEqual([(l, p) for l, p, _ in embedding_inputs(EMBED)],
                         [("c1", "entry"), ("c1", "wants"), ("c2", "entry"), ("c2", "offers")])
        self.assertEqual(set(got), {"vectors"})
        self.assertEqual(got["vectors"], {"c1": {"entry": [float(len(sent["input"][0])), 1.0],
                                                 "wants": [float(len(sent["input"][1])), 1.0]},
                                          "c2": {"entry": [float(len(sent["input"][2])), 1.0],
                                                 "offers": [float(len(sent["input"][3])), 1.0]}})
        self.assertEqual(e.sent, [EMBED])
        self.assertEqual(e.sent_inputs, [sent["input"]])  # the texts kept exactly as they went out
        self.assertEqual(e.usage["prompt_tokens"], 7)
        with mock.patch.dict(os.environ, {"OPENAI_EMBEDDING_MODEL": "text-embedding-3-large"}, clear=True):
            self.assertEqual(models.embedding_model(), "text-embedding-3-large")

    def test_embedder_key_goes_only_to_openai(self):
        e, stub, _ = embedder(vectors, env={"OPENAI_API_KEY": "sk-openai"}, url=EMBEDDINGS_URL)
        e(EMBED)
        self.assertEqual(stub.calls[0]["headers"]["Authorization"], "Bearer sk-openai")
        e, stub, _ = embedder(vectors, env={"OPENAI_API_KEY": "sk-openai"})
        e(EMBED)
        self.assertNotIn("Authorization", stub.calls[0]["headers"])  # never to another server
        with self.assertRaises(JudgeUnavailable):
            embedder(vectors, env={}, url=EMBEDDINGS_URL)
        with self.assertRaises(JudgeUnavailable):
            embedder(vectors, url="http://example.org/v1/embeddings")  # plain http elsewhere

    def test_each_key_goes_only_to_its_own_endpoint(self):
        """The embedder has a key of its own (BELONG_EMBEDDINGS_KEY): the judge's BELONG_MATCHMAKER_KEY never goes to
        it, OPENAI_API_KEY only to OpenAI's own host, and with the judge on another server and no embeddings endpoint
        named there is no embedder at all, so no listing text goes to OpenAI by default."""
        elsewhere = {"BELONG_MATCHMAKER_URL": "https://llm.example.org/v1/chat/completions",
                     "BELONG_MATCHMAKER_KEY": "third-party-secret"}
        for env in (elsewhere, {**elsewhere, "OPENAI_API_KEY": "sk-openai"}):
            with self.assertRaises(JudgeUnavailable):
                embedder(vectors, env=env, url=None)
        named = {**elsewhere, "BELONG_EMBEDDINGS_URL": "https://emb.example.org/v1/embeddings",
                 "OPENAI_API_KEY": "sk-openai"}
        e, stub, _ = embedder(vectors, env=named, url=None)
        e(EMBED)
        self.assertEqual(stub.calls[0]["url"], "https://emb.example.org/v1/embeddings")
        self.assertNotIn("Authorization", stub.calls[0]["headers"])
        e, stub, _ = embedder(vectors, env={**named, "BELONG_EMBEDDINGS_KEY": "emb-secret"}, url=None)
        e(EMBED)
        self.assertEqual(stub.calls[0]["headers"]["Authorization"], "Bearer emb-secret")
        on_openai = {"OPENAI_API_KEY": "sk-openai", "BELONG_MATCHMAKER_KEY": "judge-secret"}
        for env in (on_openai, {**on_openai, "BELONG_MATCHMAKER_URL": API_URL}):
            e, stub, _ = embedder(vectors, env=env, url=None)
            e(EMBED)
            self.assertEqual(stub.calls[0]["url"], EMBEDDINGS_URL)
            self.assertEqual(stub.calls[0]["headers"]["Authorization"], "Bearer sk-openai")
        with self.assertRaises(JudgeUnavailable):  # the judge's key alone never reaches OpenAI's embeddings
            embedder(vectors, env={"BELONG_MATCHMAKER_KEY": "judge-secret"}, url=None)
        self.assertNotIn("secret", json.dumps(stub.calls))

    def test_embedder_never_follows_a_redirect(self):
        e, stub, _ = embedder(http_error(302))
        with self.assertRaises(JudgeUnavailable):
            e(EMBED)
        self.assertEqual(len(stub.calls), 1)

    def test_retries_cool_off_and_an_unreadable_answer(self):
        e, stub, clock = embedder(urllib.error.URLError("down"), vectors)
        self.assertEqual(set(e(EMBED)["vectors"]), {"c1", "c2"})
        self.assertEqual(len(stub.calls), 2)
        e, stub, clock = embedder(http_error(500))
        with self.assertRaises(JudgeUnavailable):
            e(EMBED)
        calls = len(stub.calls)
        with self.assertRaises(JudgeUnavailable):  # resting: fails at once
            e(EMBED)
        self.assertEqual(len(stub.calls), calls)
        e, stub, _ = embedder({"data": [{"embedding": [1.0]}]})  # one vector for four texts
        with self.assertRaises(JudgeUnavailable):
            e(EMBED)

    def test_a_screen_keeps_a_request_from_going(self):
        e, stub, _ = embedder(vectors, screen=lambda request: False)
        with self.assertRaises(JudgeUnavailable):
            e(EMBED)
        self.assertEqual((stub.calls, e.sent, e.sent_inputs), ([], [], []))


class TheAgentLineOnThePhone(unittest.TestCase):
    def test_a_phone_knows_what_its_own_agent_runs_on_and_nothing_of_the_matchmaker(self):
        class Model:  # stands in for a model agent; never asked here
            def respond(self, *a, **k):
                raise AssertionError("not called")
        s = DemoSession(seed=7, agent=Model(), people=40, matchmaker=lambda request: {})
        self.assertEqual(s.phone_state("A")["agent_kind"], "model")
        s.llm = None  # a model that fell back to the rule-based agent (DemoSession.agent_status says why)
        self.assertEqual(s.phone_state("A")["agent_kind"], "rules")
        self.assertNotIn("atchmaker", json.dumps(s.phone_state("A")))


class TheDemoWithTheMatchmakerAI(unittest.TestCase):
    def test_the_texts_the_embedder_sent_are_audited(self):
        """The embedder's own record of the texts it sent (sent_inputs) goes to the audit with its requests (A32):
        each request's texts exactly the entries and their parts, as leaks.py renders them itself."""
        def yes(request):
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.95}
                              for c in request["candidates"]], "hunts_one_person": []}
        e, stub, _ = embedder(vectors)
        s = DemoSession(seed=7, agent=None, matchmaker=yes, embedder=e)
        s.run_inline = True
        climbers(s)
        s.run_matchmaker()
        self.assertTrue(stub.calls)
        self.assertEqual(e.sent_inputs, [call["payload"]["input"] for call in stub.calls])
        report = s.room_state()["leak_report"]
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["embed_wire_texts"], len(stub.calls))
        e.sent_inputs[0] = [text + " more" for text in e.sent_inputs[0]]  # as if it had sent more than that
        s.changes += 1  # the audit runs again
        findings = s.room_state()["leak_report"]["findings"]
        self.assertTrue([f for f in findings if f["audit"] == "A32"], findings)

    def test_the_embedders_record_is_audited_whatever_the_matchmaker_lets_go(self):
        """Once the Matchmaker lets old embedding requests go (hybrid.PAYLOADS_KEPT), the audit is still handed each
        one (DemoSession._embed_take) and still compares the embedder's own record with them (A32): no false alarm for
        a request it let go, and still a finding for texts of a request nobody kept."""
        from belong.leaks import _embed_texts

        def yes(request):
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.95}
                              for c in request["candidates"]], "hunts_one_person": []}
        e, stub, _ = embedder(vectors)
        s = DemoSession(seed=7, agent=None, matchmaker=yes, embedder=e)
        s.run_inline = True
        climbers(s)
        s.run_matchmaker()
        first = len(stub.calls)
        s.matcher.payloads_kept = 1  # from now on only the last request is kept
        s.agent_message("B", "Looking for a climbing partner in Osaka. I'm free weekends, I'm an intermediate climber "
                             "and I also like jazz and coffee.")
        s.submit("B", fill(s.slots["B"].draft, hidden={"religion": "Buddhist"}))
        s.run_matchmaker()  # B's new version: one more request, and every earlier one let go
        self.assertGreater(len(stub.calls), first)
        self.assertGreaterEqual(s.matcher.embed_dropped, first)
        report = s.room_state()["leak_report"]
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["embed_wire"], len(stub.calls))  # compared, though most were let go
        self.assertEqual(report["checked"]["embed_wire_texts"], len(stub.calls))
        self.assertEqual(report["checked"]["embed_requests"], len(stub.calls))
        report = s.room_state()["leak_report"]  # and again, once those are an earlier audit's
        self.assertTrue(report["ok"], report["findings"])
        unkept = {"listings": {"c1": {"description": "a request no Matchmaker made"}}}
        e.sent.append(unkept)
        e.sent_inputs.append(_embed_texts(unkept))
        s.changes += 1  # the audit runs again
        findings = s.room_state()["leak_report"]["findings"]
        self.assertTrue([f for f in findings if f["audit"] == "A32" and "not kept" in f["detail"]], findings)

    def test_a_stub_judges_the_phones_pairs_and_every_check_still_runs(self):
        asked = []

        def yes(request):
            asked.append(request)
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.95}
                              for c in request["candidates"]], "hunts_one_person": []}
        s = DemoSession(seed=7, agent=None, matchmaker=yes)
        s.run_inline = True
        climbers(s)
        s.run_matchmaker()
        self.assertTrue(asked)
        self.assertTrue(s.intros)
        state = s.room_state()
        self.assertTrue(state["leak_report"]["ok"], state["leak_report"]["findings"])
        self.assertTrue(state["matchmaker"]["ai"])
        self.assertGreater(state["matchmaker"]["decided"].get("judge", 0), 0)
        self.assertEqual(state["matchmaker_status"], "Matchmaker AI: a stand-in judge (no model)")
        ran = next(e for e in reversed(s.events) if e["title"] == "Matchmaker ran")
        self.assertIn("The Matchmaker AI judged", ran["text"])
        # The log says what goes to it, and that each request passed the Warden's check first.
        self.assertIn("sent only shown details and descriptions, and each request goes only once it passes the "
                      "Warden's check", ran["text"])
        self.assertEqual({r.result for r in s.warden.receipts if r.check == "judge_request"}, {"pass"})
        self.assertEqual(len([r for r in s.warden.receipts if r.check == "judge_request"]), len(asked))
        # Only the phones' listings are matched: every request is about one of them.
        phones = {"demoA-1", "demoB-1"}
        self.assertTrue(all(s.matcher.labels[i][r["focus"]] in phones for i, r in enumerate(s.matcher.payloads)))
        for slot in ("A", "B"):  # phones show nothing of it
            self.assertNotIn("atchmaker", json.dumps(s.phone_state(slot)))

    def test_a_judge_that_fails_matches_nobody_and_nobody_is_asked_about_close_matches(self):
        def down(request):
            raise JudgeUnavailable("no connection or no answer in time")
        failing = DemoSession(seed=7, agent=None, matchmaker=down)
        failing.run_inline = True
        climbers(failing)
        failing.run_matchmaker()
        self.assertEqual(failing.intros, {})
        self.assertGreater(failing.matchmaker_state()["decided"]["failed"], 0)
        self.assertFalse([q for st in failing.slots.values() for l in st.listings for q in l.followups
                          if q["question_id"] == "broaden"])

    def test_without_a_matchmaker_ai_the_demo_matches_nobody_and_says_so(self):
        s = DemoSession(seed=7, agent=None, matchmaker=None)
        climbers(s)
        s.run_matchmaker()
        self.assertEqual(s.intros, {})
        self.assertEqual(s.admin_state()["matchmaker"], "Matching is off: no Matchmaker AI")
        self.assertTrue(any(e["title"] == "Matching is off" for e in s.events))
        for slot in ("A", "B"):  # the phones: the listing simply has no matches, and no question about close matches
            phone = s.phone_state(slot)
            self.assertFalse([q for l in phone["listings"] for q in l.get("followups", [])
                              if q.get("question_id") == "broaden"])
            self.assertNotIn("atchmaker", json.dumps(phone))

    def test_without_a_matchmaker_ai_a_listing_alone_is_never_asked_about_close_matches(self):
        """With no Matchmaker AI nobody is asked to include close matches, not even a listing no one is in reach of
        (it has no pair to wait on); with one that answers, that listing is asked once everything is judged."""
        for judge, asked in ((None, False), (lambda request: {"pairs": [], "hunts_one_person": []}, True)):
            s = DemoSession(seed=7, agent=None, people=0, matchmaker=judge)
            s.run_inline = True
            s.verify("A", "Yuki", born(27), "woman")
            lid = s.new_listing("A")
            rows = [{"key": k, "value": v, "visibility": "shown"} for k, v in
                    {"first_name": "Yuki", "city": "Ghent", "country": "Belgium", "kind": "other",
                     "seeking": "a chess partner", "offering": "a chess partner"}.items()]
            s.submit("A", {"intent_text": "Looking for a chess partner in Ghent.", "exactness": 0.5, "fields": rows}, lid)
            self.assertTrue(s.slots["A"].listing(lid).entry["accepted"])
            s.run_matchmaker()
            questions = [q for l in s.slots["A"].listings for q in l.followups if q["question_id"] == "broaden"]
            self.assertEqual(bool(questions), asked, judge)

    def test_off_the_lock_its_pairs_wait_then_its_answers_come_in(self):
        """The model answers on a thread of its own: the run doesn't wait, its pairs wait (nobody is asked about
        close matches meanwhile), the answer counts as a change, and the next run uses it."""
        import threading
        release, calls = threading.Event(), []

        def slow(request):
            calls.append(request["focus"])
            release.wait(10)
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.95}
                              for c in request["candidates"]], "hunts_one_person": []}
        s = DemoSession(seed=7, agent=None, matchmaker=slow)
        s.run_inline = True
        climbers(s)
        s.run_inline = False  # from here on, as served
        before = s.changes
        started = time.monotonic()
        s.run_matchmaker()
        self.assertLess(time.monotonic() - started, 5)  # it didn't wait for the model
        judgeable = s.matchmaker_state()["decided"].get("waiting", 0)
        self.assertGreater(judgeable, 0)
        self.assertEqual([i for i in s.intros.values() if {i.person_a, i.person_b} & {"demoA-1", "demoB-1"}
                          and s.matcher.decisions.get(tuple(sorted((i.person_a, i.person_b))), {}).get("how") ==
                          "waiting"], [])
        self.assertFalse([q for st in s.slots.values() for l in st.listings for q in l.followups
                          if q["question_id"] == "broaden"])
        self.assertTrue(any(e["title"] == "Waiting for the Matchmaker AI" for e in s.events)
                        or s.intros)  # a run that sent nothing says it waits
        release.set()
        deadline = time.monotonic() + 10
        while s.matcher.judge.busy() and time.monotonic() < deadline:
            time.sleep(0.02)
        while s.changes == before and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertGreater(s.changes, before)  # the answer counts as a change: the Matchmaker runs again
        # The first answers are the listings asked about alone; their pairs go next (never before them), so the
        # verdicts are in within a run or two more.
        for _ in range(3):
            s.run_matchmaker()
            if not s.matchmaker_state()["decided"].get("waiting", 0):
                break
            deadline = time.monotonic() + 10
            while s.matcher.judge.busy() and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual(s.matchmaker_state()["decided"].get("waiting", 0), 0)
        self.assertGreater(s.matchmaker_state()["decided"].get("judge", 0), 0)
        self.assertTrue(s.room_state()["leak_report"]["ok"])


class OffTheLockWhenTheModelFails(unittest.TestCase):
    def test_a_failure_off_the_lock_leaves_those_pairs_waiting_for_a_while(self):
        from belong.demo import _OffLock as _JudgeOffLock
        calls, changes = [], []

        def down(request):
            calls.append(request["focus"])
            raise JudgeUnavailable("no connection or no answer in time")
        off = _JudgeOffLock(down, lambda: changes.append(1), lambda: False)
        request = {"focus": "c1", "candidates": ["c2"], "listings": {}}
        with self.assertRaises(JudgeWaiting):  # first: its pairs wait
            off(request)
        deadline = time.monotonic() + 10
        while (off.busy() or not changes) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual((calls, changes), (["c1"], [1]))
        for _ in range(3):  # then its pairs wait, without asking again, for FAILED_FOR seconds
            with self.assertRaises(JudgeUnavailable):
                off(request)
        self.assertEqual(calls, ["c1"])
        with mock.patch("belong.demo.time.monotonic", lambda: time.time() + 10 ** 9):
            with self.assertRaises(JudgeWaiting):  # asked again after that
                off(request)


class OffTheLockTheBoardAsItIsThen(unittest.TestCase):
    """A request waits in the queue while the model answers another: it is checked by the Warden against the board as
    it is when it is handed over, not as it was when it was made, and a reset drops the queue."""

    def test_a_request_that_waited_never_goes_once_it_is_no_longer_true(self):
        import threading
        for change in ("hide", "pause", "delete", "reset"):
            release, received = threading.Event(), []

            def slow(request):
                received.append((time.monotonic(), json.dumps(request, ensure_ascii=False)))
                release.wait(10)
                return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.95}
                                  for c in request["candidates"]], "hunts_one_person": []}
            s = DemoSession(seed=7, agent=None, matchmaker=slow)
            s.run_inline = True
            climbers(s)
            s.run_inline = False  # as served
            s.run_matchmaker()
            deadline = time.monotonic() + 10
            while not received and time.monotonic() < deadline:
                time.sleep(0.01)
            matcher = s.matcher
            b_said = {r["listings"][label]["description"] for r, labels in zip(matcher.payloads, matcher.labels)
                      for label, pid in labels.items() if pid == "demoB-1"}
            self.assertTrue(b_said, change)
            self.assertGreater(s._judge.busy(), 1, change)  # requests with B's listing in them, waiting their turn
            if change == "hide":
                s.submit("B", fill(s.slots["B"].draft, hidden={"religion": "Buddhist", "health": "ADHD",
                                                               "me:interests": ["jazz", "ramen"],
                                                               "me:level": ["intermediate"]}))
            elif change == "pause":
                s.set_active("B", "demoB-1", False)
            elif change == "delete":
                s.delete_listing("B", "demoB-1")
            else:
                s.reset(7)
            acted = time.monotonic()
            release.set()
            while s._judge.busy() and time.monotonic() < deadline:
                time.sleep(0.01)
            late = [text for t, text in received if t > acted]
            self.assertFalse([text for text in late if any(said in text for said in b_said)], change)
            if change != "reset":
                self.assertGreater(s.matchmaker_state()["refused"], 0, change)
                self.assertIn("fail", {r.result for r in s.warden.receipts if r.check == "judge_request"})
            report = s.room_state()["leak_report"]
            self.assertTrue(report["ok"], (change, report["findings"]))

    def test_whatever_the_judge_raises_later_requests_are_still_asked(self):
        from belong.demo import _OffLock as _JudgeOffLock
        calls = []

        def judge(request):
            calls.append(request["focus"])
            if len(calls) == 1:
                raise SystemExit("gone")  # would end the thread
            return {"pairs": [], "hunts_one_person": []}
        off = _JudgeOffLock(judge, lambda: None, lambda: False)
        first, second = ({"focus": f, "candidates": [], "listings": {f: {}}} for f in ("c1", "c2"))
        deadline = time.monotonic() + 10
        for request in (first, second):
            with self.assertRaises(JudgeWaiting):
                off(request)
            while off.busy() and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(calls, ["c1", "c2"])
        with self.assertRaises(JudgeUnavailable):  # the first one's failure stands, for a while
            off(first)
        self.assertEqual(off(second), {"pairs": [], "hunts_one_person": []})


class BelongRun(unittest.TestCase):
    """`python3 -m belong run` is the Matchmaker AI's (it needs its key and costs money); `--matcher hostile` is the
    network-free leak run; there is no rules option."""

    def run_cli(self, *args, judge_factory=None, embedder_factory=None):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(cli, "OUT", Path(d) / "run.json"), mock.patch.object(cli, "ROOT", Path(d)), \
                mock.patch.object(cli, "load_dotenv"), \
                mock.patch.object(cli, "OpenAIJudge", judge_factory or self.never), \
                mock.patch.object(cli, "OpenAIEmbedder", embedder_factory or self.no_embeddings), \
                redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["run", "--n", "60", *args])
            written = json.loads((Path(d) / "run.json").read_text()) if (Path(d) / "run.json").exists() else None
        return code, out.getvalue(), err.getvalue(), written

    @staticmethod
    def never(*a, **k):
        raise JudgeUnavailable("OPENAI_API_KEY isn't set")

    @staticmethod
    def no_embeddings(*a, **k):
        raise JudgeUnavailable("OPENAI_API_KEY isn't set")

    def test_without_the_matchmaker_ai_it_says_so_and_fails(self):
        code, out, err, written = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("The Matchmaker AI can't run: OPENAI_API_KEY isn't set", err)
        self.assertIn("--matcher hostile", err)
        self.assertIsNone(written)

    def test_the_default_is_the_matchmaker_ai(self):
        j, stub, _ = judge(answering)
        code, out, _, written = self.run_cli("--ai-pairs", "12", judge_factory=lambda: j)
        self.assertEqual(code, 0)  # every leak audit still passes
        self.assertEqual(written["meta"]["matcher"], "LLMMatcher")
        self.assertLessEqual(written["meta"]["matchmaker_ai"]["sent"], 12)
        self.assertIn("Matchmaker AI: ", out)
        self.assertIn(f"requests: {j.usage['calls']}", out)
        self.assertGreater(len(stub.calls), 0)

    def test_there_is_no_rules_option(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["run", "--matcher", "rules"])

    def test_a_judge_that_says_yes_to_everything_leaks_nothing(self):
        def yes(request):
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 1.0}
                              for c in request["candidates"]], "hunts_one_person": request["candidates"][:0]}
        result = sim.run(n=120, seed=4, judge=yes, max_pairs=10_000)
        self.assertTrue(result["leak_report"]["ok"], result["leak_report"]["findings"])
        self.assertGreater(result["meta"]["matchmaker_ai"]["from_judge"], 0)


if __name__ == "__main__":
    unittest.main()


ALONE = {"focus": "c1", "candidates": [], "listings": {"c1": REQUEST["listings"]["c1"]}}


class WhichModelAnswers(unittest.TestCase):
    """models.py's routing for the judge, on a stub HTTP layer: pair verdicts and every request about one listing alone
    on the TERRA tier (the stronger reasoner decides whether a listing hunts one person), on LUNA only if the server
    lacks TERRA's model; a flag from whichever answered stands and nothing asks to clear it; a refusal is no answer and
    goes nowhere else; each pinned by the environment when set, and the presenter told the models that actually
    answered."""
    LUNA, TERRA = models.TIER_MODELS[models.LUNA], models.TIER_MODELS[models.TERRA]
    CLEAR = {"pairs": [], "hunts_one_person": []}
    FLAGGED = {"pairs": [], "hunts_one_person": ["c1"]}

    def test_one_listing_alone_goes_to_terra(self):
        j, stub, _ = judge(reply(), reply(self.CLEAR))
        j(REQUEST)
        j(ALONE)
        self.assertEqual([(c["payload"]["model"], c["payload"]["reasoning_effort"]) for c in stub.calls],
                         [(self.TERRA, "low"), (self.TERRA, "low")])
        self.assertEqual(j.models_used, {self.TERRA: 2})
        self.assertEqual(j.describe(), f"{self.TERRA} at localhost")  # the models that answered
        self.assertEqual([r["use"] for r in j.state()["routes"]], ["judge", "hunt"])

    def test_without_terra_one_listing_alone_falls_back_to_luna_and_its_flag_stands(self):
        j, stub, _ = judge(http_error(404), reply(self.FLAGGED), reply(self.CLEAR))
        self.assertEqual(j(ALONE), self.FLAGGED)  # LUNA's flag is the answer: never sent back to anyone to clear
        self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA, self.LUNA])
        self.assertEqual(j.log[-1]["fallback"], self.LUNA)
        self.assertEqual(j.models_used, {self.LUNA: 1})
        j(ALONE)
        self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA, self.LUNA, self.LUNA])  # stays

    def test_the_fallback_is_checked_again_before_it_goes(self):
        """A fallback is a later send: the caller's check runs again first, as for a retry (security review F02)."""
        j, stub, _ = judge(http_error(404), reply(self.CLEAR))
        with self.assertRaises(JudgeUnavailable):
            j(ALONE, recheck=lambda request: False)
        self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA])

    def test_a_flag_stands_and_nothing_asks_to_clear_it(self):
        """The check of one listing alone can only drop pairs (TRUST #2, layer 3: the AI only ever stricter): a flag is
        the answer, never sent on to a model that might clear it. Otherwise a listing would be flagged only when two
        models both said so, weaker than either one alone. No setting gives this check a step up."""
        j, stub, _ = judge(reply(self.FLAGGED), reply(self.CLEAR))
        self.assertEqual(j(ALONE), self.FLAGGED)
        self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA])
        self.assertNotIn("escalated", j.log[-1])
        for env in ({}, {"OPENAI_LUNA_MODEL": "luna-z"}, {"OPENAI_TERRA_MODEL": "terra-z"},
                    {"OPENAI_LUNA_MODEL": "gpt-5.6-luna", "OPENAI_TERRA_MODEL": "gpt-5.6-terra"}):
            self.assertIsNone(models.escalation_for("hunt", env), env)
        self.assertIsNone(models.ROUTES["hunt"].escalate)

    def test_a_refusal_about_one_listing_alone_is_no_answer_and_goes_nowhere_else(self):
        """A refusal or an unreadable answer fails this request (the listing hasn't passed, and is asked again later);
        it is never handed to the other tier, which could turn not passed into passed."""
        for first in (reply(content=None, refusal="no"), reply(content="not json")):
            j, stub, _ = judge(first, reply(self.CLEAR))
            with self.assertRaises(JudgeUnavailable):
                j(ALONE)
            self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA])
            self.assertEqual(j(ALONE), self.CLEAR)  # asked again later, on TERRA again
            self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA, self.TERRA])

    def test_pinned_by_the_environment_every_request_goes_to_one_model(self):
        for env in ({"OPENAI_MATCHMAKER_MODEL": "judge-y"}, {"OPENAI_MODEL": "judge-y"}):
            j, stub, _ = judge(reply(self.FLAGGED), reply(), env=env)
            j(ALONE)
            j(REQUEST)
            self.assertEqual([c["payload"]["model"] for c in stub.calls], ["judge-y", "judge-y"])
        j, stub, _ = judge(reply(), env={"OPENAI_LUNA_MODEL": "luna-z", "OPENAI_TERRA_MODEL": "terra-z"})
        j(ALONE)
        j(REQUEST)
        self.assertEqual([c["payload"]["model"] for c in stub.calls], ["terra-z", "terra-z"])

    def test_a_model_the_server_lacks_falls_back_once_to_the_other_tier_and_stays_there(self):
        j, stub, _ = judge(http_error(404), reply(), reply())
        self.assertEqual(j(REQUEST), ANSWER)
        j(REQUEST)
        self.assertEqual([c["payload"]["model"] for c in stub.calls], [self.TERRA, self.LUNA, self.LUNA])
        self.assertEqual(j.models_used, {self.LUNA: 2})
        self.assertEqual(j.log[0]["fallback"], self.LUNA)


class TheRoutingTable(unittest.TestCase):
    """models.py's fixed rules: tiers, efforts, which model may call tools over Chat Completions, step ups."""

    def test_defaults(self):
        rows = {r["use"]: r for r in models.table({})}
        luna, terra = models.TIER_MODELS[models.LUNA], models.TIER_MODELS[models.TERRA]
        for use in ("listing", "edit", "reword", "info", "main", "persona"):
            self.assertEqual(rows[use]["model"], luna, use)
        self.assertEqual((rows["judge"]["model"], rows["hunt"]["model"]), (terra, terra))
        self.assertEqual((luna, terra), ("gpt-6-luna", "gpt-6.1-terra"))  # the newest of each tier, November 2026
        for use in ("listing", "edit", "reword", "info", "main", "persona"):
            self.assertEqual(rows[use]["effort"], "none", use)  # LUNA calls tools over Chat Completions only at "none"
        self.assertEqual((rows["judge"]["effort"], rows["hunt"]["effort"]), ("low", "low"))
        # TERRA calls tools only through the Responses API, so by default no tool use steps up to it.
        for use in ("listing", "edit", "reword", "info", "main", "persona", "judge", "hunt"):
            self.assertIsNone(rows[use]["escalates_to"], use)

    def test_which_models_call_tools_over_chat_completions(self):
        self.assertTrue(models.chat_tools("gpt-6-luna", "none"))
        self.assertFalse(models.chat_tools("gpt-6-luna", "low"))
        for model in ("gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol"):
            self.assertFalse(models.chat_tools(model, "none"), model)
        self.assertTrue(models.chat_tools("gpt-5.6-terra", "none"))
        self.assertTrue(models.chat_tools("open-weights-8b", "low"))

    def test_a_tool_use_steps_up_only_to_a_model_that_can_call_tools(self):
        self.assertIsNone(models.escalation_for("listing", {}))
        self.assertEqual(models.escalation_for("listing", {"OPENAI_TERRA_MODEL": "gpt-5.6-terra"}), "gpt-5.6-terra")
        self.assertIsNone(models.escalation_for("listing", {"OPENAI_TERRA_MODEL": "gpt-5.6-terra",
                                                            "OPENAI_MODEL": "pinned"}))  # pinned: no step up

    def test_the_effort_sent_suits_the_model(self):
        self.assertEqual(models.effort("gpt-6-luna", "none"), "none")
        self.assertEqual(models.effort("gpt-6.1-terra", "low"), "low")
        self.assertEqual(models.effort("gpt-5", "none"), "minimal")
        self.assertEqual(models.effort("gpt-5-mini", "low"), "low")
        self.assertEqual(models.effort("o4-mini", "none"), "low")
        self.assertIsNone(models.effort("llama-3.1-8b", "low"))  # another server's model: none sent
