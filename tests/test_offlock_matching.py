"""Matching and the audit off the session's lock (server._beat; DemoSession.match_begin, match_compute, match_apply,
audit_inputs, audit_report; TRUST.md #131, #44, #171): a save, a phone view or a web app request answers in
milliseconds while a Matchmaker run or the audit computes; a run's requests reach the judge only once it is applied,
then screened by the Warden against the board as it is; a match or question made from an older board is never
delivered (proposal_current, A34); never two runs at once; every receipt is written by the thread holding the lock.
Stub judges on threads of their own, no network."""
from __future__ import annotations

import hashlib
import json
import threading
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest import mock

from belong import probe, server
from belong.demo import DemoSession
from belong.matching.contract import FollowUp
from belong.matching.hybrid import LLMMatcher
from belong.matching.marketboard import Marketboard
from belong.schema import HIDDEN, SHOWN
from belong.warden import Warden, verify_chain
from tests.test_account_site import Site

FAST = 0.5  # seconds: a generous bound for "milliseconds" on a busy CI machine; a wait behind a run would never end


def judge(request: dict) -> dict:
    """The agreeable stand-in, but answered on the judge's own thread (not answers_at_once)."""
    judge.calls.append(request)
    return probe.agreeable_judge(request)


judge.calls = []


def embedder(request: dict) -> dict:
    embedder.calls.append(request)
    return probe.stand_in_embedder(request)


embedder.calls = []


def world(seed: int = 3):
    """Two real accounts, Odile and Bea, each with a live listing looking for the same thing, matched off the lock."""
    s = probe._real_world(seed, judge=judge, embedder=embedder)
    with s.lock:
        a, b = probe._real_account(s, "Odile"), probe._real_account(s, "Bea")
        la = probe._real_listing(s, a, "Odile", "a chess partner")
        lb = probe._real_listing(s, b, "Bea", "a chess partner")
    s.run_inline = False
    server._last_purge[id(s)] = float("inf")  # never the daily purge (these accounts have no way to sign back in)
    return s, (a, la), (b, lb)


def resubmit(s, slot, lid, name, wants, text=None, hidden=()):
    rows = [{"key": k, "value": v, "visibility": HIDDEN if k in hidden else SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": "Lyon", "seeking": wants, "offering": wants}.items()]
    return s.submit(slot, {"intent_text": text or f"Looking for {wants} in Lyon.", "exactness": 0.6, "fields": rows},
                    lid)


def settle(s, seconds: float = 10.0) -> None:
    """Until every request the judge and embedder were handed is answered (or refused)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if all(c is None or c.busy() == 0 for c in (s._judge, s._embedder)):
            return
        time.sleep(0.005)
    raise AssertionError("the stand-in judge never answered")


def beat(s) -> None:
    server._last_match.pop(id(s), None)
    server._beat(s)


def beat_until(s, done, runs: int = 15) -> bool:
    for _ in range(runs):
        beat(s)
        settle(s)
        with s.lock:
            if done():
                return True
    return False


def warm(s, pair: frozenset) -> None:
    """Runs until the Matchmaker would propose the pair from its kept verdicts, with nothing delivered."""
    def proposed():
        return any(frozenset((p.person_a, p.person_b)) == pair for p in s.last_proposals)
    def held(self, run):
        self.last_proposals, self.last_proposals_at = list(run.result.proposals), run.change
        return False
    with mock.patch.object(DemoSession, "_apply_run", held):
        assert beat_until(s, proposed), "the stand-in judge never proposed the pair"
    assert not s.intros


class Gate:
    """LLMMatcher.match, off the lock, stopped until go: entered says it is computing."""

    def __init__(self, after=False):
        self.entered, self.go, self.calls, self.after = threading.Event(), threading.Event(), 0, after

    @contextmanager
    def held(self):
        real, gate = LLMMatcher.match, self

        def match(m, board, focus=None, load=None, known=(), publish=True, seen=None):
            gate.calls += 1
            if publish:
                return real(m, board, focus, load, known, publish, seen)
            if not gate.after:
                gate.entered.set()
                assert gate.go.wait(20)
            out = real(m, board, focus, load, known, publish, seen)
            if gate.after:  # its requests made and staged, the run not yet applied
                gate.entered.set()
                assert gate.go.wait(20)
            return out
        with mock.patch.object(LLMMatcher, "match", match):
            yield self


def in_thread(fn, *args):
    out = {}

    def run():
        try:
            out["value"] = fn(*args)
        except BaseException as e:  # (reported by the test that joins it)
            out["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, out


def timed(fn, *args):
    t0 = time.perf_counter()
    out = fn(*args)
    return time.perf_counter() - t0, out


class Responsive(unittest.TestCase):
    def test_a_save_and_a_phone_view_answer_while_a_run_computes(self):
        s, (a, la), _ = world()
        with Gate().held() as gate:
            t, out = in_thread(beat, s)
            self.assertTrue(gate.entered.wait(10))
            took = []
            for _ in range(5):
                t0 = time.perf_counter()
                with s.lock:
                    self.assertTrue(s.matching_busy())
                    resubmit(s, a, la, "Odile", "a chess partner", text=f"Chess in Lyon {len(took)}.")
                    s.phone_state(a)
                took.append(time.perf_counter() - t0)
            self.assertLess(max(took), FAST, took)
            gate.go.set()
            t.join(20)
        self.assertNotIn("error", out)
        with s.lock:
            self.assertFalse(s.matching_busy())

    def test_never_two_runs_at_once(self):
        s, *_ = world()
        with Gate().held() as gate:
            t, out = in_thread(beat, s)
            self.assertTrue(gate.entered.wait(10))
            took, _ = timed(beat, s)  # a second beat while the first computes: runs nothing, waits for nothing
            self.assertLess(took, FAST)
            with s.lock:
                self.assertFalse(s.run_matchmaker())  # nor the presenter's run
            gate.go.set()
            t.join(20)
        self.assertEqual(gate.calls, 1)
        self.assertNotIn("error", out)

    def test_a_failed_or_stopped_compute_lets_the_next_run_begin(self):
        s, *_ = world()
        with mock.patch.object(LLMMatcher, "match", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                beat(s)
        with s.lock:
            self.assertFalse(s.matching_busy())
            self.assertFalse(s._judge._holding)
        beat(s)  # and the next one runs
        with s.lock:
            self.assertFalse(s.matching_busy())

    def test_the_run_is_computed_off_the_lock(self):
        s, *_ = world()
        calls = []
        real = LLMMatcher.match

        def match(m, board, focus=None, load=None, known=(), publish=True, seen=None):
            calls.append((publish, s.lock.locked(), board is s.board, board.read_only))
            return real(m, board, focus, load, known, publish, seen)
        with mock.patch.object(LLMMatcher, "match", match):
            beat(s)
        self.assertEqual(calls, [(False, False, False, True)])


class Requests(Site):
    """No page and no web app request runs matching or the audit; /me/do/submit answers while a run computes."""

    def test_no_request_path_starts_a_run(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        ran = []
        with mock.patch.object(DemoSession, "match_begin", lambda *a, **k: ran.append("begin")), \
                mock.patch.object(DemoSession, "audit_inputs", lambda *a, **k: ran.append("audit")), \
                mock.patch.object(DemoSession, "_leak_report", lambda *a, **k: ran.append("audit")):
            self.assertEqual(me.get("/me/phone")[0], 200)
            self.assertEqual(me.get("/me/state")[0], 200)
            status, out = me.post("/me/do/new_listing", {})
            self.assertEqual(status, 200, out)
            lid = out["result"]
            status, out = me.post("/me/do/submit", {"listing_id": lid, "listing": {
                "intent_text": "Looking for a chess partner in Lyon.", "exactness": 0.6, "fields": [
                    {"key": k, "value": v, "visibility": SHOWN} for k, v in
                    {"first_name": "Ada", "country": "France", "city": "Lyon", "seeking": "a chess partner",
                     "offering": "a chess partner"}.items()]}})
            self.assertEqual(status, 200, out)
            self.assertEqual(me.get("/me/phone")[0], 200)
        self.assertEqual(ran, [])
        self.assertTrue(server._WAKE.is_set())  # the action woke the ticker instead

    def test_me_do_submit_answers_while_a_run_computes(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        slot = next(s for s, st in self.app.slots.items() if st.person is not None)
        with self.app.lock:
            lid = probe._real_listing(self.app, slot, "Ada", "a chess partner")
            # The Matchmaker AI on a thread of its own, as in production (this site's stand-in answers inline).
            self.app._matchmaker_choice, self.app._judge = judge, None
            self.app._embedder_choice, self.app._embedder = embedder, None
            self.app.matcher, _ = self.app._make_matchmaker()
        self.app.run_inline = False
        body = {"listing_id": lid, "listing": {"intent_text": "Looking for a chess partner in Lyon, evenings.",
                                               "exactness": 0.6, "fields": [
                                                   {"key": k, "value": v, "visibility": SHOWN} for k, v in
                                                   {"first_name": "Ada", "country": "France", "city": "Lyon",
                                                    "seeking": "a chess partner", "offering": "a chess partner"}.items()]}}
        with Gate().held() as gate:
            t, out = in_thread(beat, self.app)
            self.assertTrue(gate.entered.wait(10))
            took, (status, reply) = timed(me.post, "/me/do/submit", body)
            self.assertEqual(status, 200, reply)
            self.assertLess(took, 4 * FAST)  # an HTTP round trip, the save and the view: never the run's wait
            took, (status, _) = timed(me.get, "/me/phone")
            self.assertEqual(status, 200)
            self.assertLess(took, 4 * FAST)
            gate.go.set()
            t.join(20)
        self.assertNotIn("error", out)


class StaleRuns(unittest.TestCase):
    """A listing changed while a run computed gets nothing from that run; the next run works on the board as it is."""

    def changed_during_a_run(self, change, delivered_later: bool):
        s, (a, la), (b, lb) = world()
        warm(s, frozenset((la, lb)))
        receipts = len(s.warden.receipts)
        with Gate().held() as gate:
            t, out = in_thread(beat, s)
            self.assertTrue(gate.entered.wait(10))
            with s.lock:
                change(s, a, la)
            gate.go.set()
            t.join(20)
        self.assertNotIn("error", out)
        with s.lock:
            self.assertEqual(s.intros, {})  # nothing from the older board
            self.assertEqual(s.outputs["followups"], [])
            self.assertNotIn(frozenset((la, lb)), s.held_back)  # not held back: the next run judges it afresh
            self.assertNotIn("proposal_current", [r.check for r in s.warden.receipts[receipts:] if r.result == "fail"])
        got = beat_until(s, lambda: bool(s.intros))
        if delivered_later is not None:
            self.assertEqual(got, delivered_later)
        with s.lock:
            report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])
        return s

    def test_a_listing_changed_during_a_run(self):
        self.changed_during_a_run(lambda s, a, la: resubmit(s, a, la, "Odile", "a chess partner",
                                                            text="Looking for a chess partner in Lyon, evenings."),
                                  True)

    def test_a_detail_hidden_during_a_run(self):
        self.changed_during_a_run(lambda s, a, la: resubmit(s, a, la, "Odile", "a chess partner", hidden=("city",)),
                                  None)  # (matched later or not, as the board now says: the audit checks what went)

    def test_a_listing_paused_during_a_run(self):
        self.changed_during_a_run(lambda s, a, la: s.set_active(a, la, False), False)

    def test_a_listing_deleted_during_a_run(self):
        self.changed_during_a_run(lambda s, a, la: s.delete_listing(a, la), False)

    def test_account_facts_changed_during_a_run(self):
        def facts(s, a, la):
            person = s.board.person(la)
            self.assertTrue(s.board.set_person(replace(person, created_at="2000-01-01T00:00:00Z")))  # (as a badge batch does)
        self.changed_during_a_run(facts, True)

    def test_a_reset_during_a_run_delivers_nothing_and_sends_nothing(self):
        s, (a, la), (b, lb) = world()
        warm(s, frozenset((la, lb)))
        with Gate().held() as gate:
            t, out = in_thread(beat, s)
            self.assertTrue(gate.entered.wait(10))
            with s.lock:
                old = s.matcher
                s.reset(s.seed)
            gate.go.set()
            t.join(20)
        self.assertNotIn("error", out)
        with s.lock:
            self.assertEqual(s.intros, {})
            self.assertFalse(s.matching_busy())
            self.assertEqual(s._judge._staged, [])
            self.assertFalse(s._judge._holding)
            self.assertIsNone(old._staged)

    def test_a_pair_refused_as_stale_is_not_held_back(self):
        """The Warden's own refusal (proposal_current) holds nothing back, a facts change alone included: the next try
        on the board as it is goes out."""
        s, (a, la), (b, lb) = world()
        warm(s, frozenset((la, lb)))
        with s.lock:
            p = next(p for p in s.last_proposals if {p.person_a, p.person_b} == {la, lb})
            made_at = s.board.changes
            person = s.board.person(la)
            s.board.set_person(replace(person, created_at="2000-01-01T00:00:00Z"))  # no listing version moves
            start = len(s.warden.receipts)
            self.assertIsNone(s._deliver(p, made_at))
            self.assertEqual([r.check for r in s.warden.receipts[start:] if r.result == "fail"], ["proposal_current"])
            self.assertEqual(s.held_back, {})
            self.assertFalse(s._still_held(p))
            self.assertIsNotNone(s._deliver(p, s.board.changes))  # on the board as it is: it goes
            # The same for a question: refused as stale, it isn't held back either.
            listing = next(l for st in s.slots.values() for l in st.listings if l.id == lb)
            stale = s.board.changes
            resubmit(s, b, lb, "Bea", "a chess partner", text="Chess, Lyon.")
            s._ask(FollowUp(lb, "broaden"), stale)
            self.assertEqual(s.held_questions, {})
            self.assertEqual(listing.followups, [])
            report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])

    def test_a_made_at_from_the_future_or_not_a_number_is_refused(self):
        s, (a, la), (b, lb) = world()
        warm(s, frozenset((la, lb)))
        with s.lock:
            p = next(p for p in s.last_proposals if {p.person_a, p.person_b} == {la, lb})
            for made_at in (s.board.changes + 1, None, "0", True, -1, float(s.board.changes)):
                self.assertIsNone(s.warden.exit_introduction(p, s.board, made_at), made_at)


class StaleAudit(unittest.TestCase):
    """A34: the audit finds an introduction or question that went out after a listing in it, or its owner, changed
    since the board it was made from, even a change undone in between; its own walk of the board's events."""

    def test_the_audit_finds_a_stale_introduction_and_question(self):
        s, (a, la), (b, lb) = world()
        warm(s, frozenset((la, lb)))
        with s.lock:
            p = next(p for p in s.last_proposals if {p.person_a, p.person_b} == {la, lb})
            made_at = s.board.changes
            # Changed and changed back: the same at both ends, a change all the same.
            resubmit(s, a, la, "Odile", "a chess partner", text="Something else in Lyon.")
            resubmit(s, a, la, "Odile", "a chess partner")
            self.assertTrue(s.board.changed_since(la, made_at))
            with mock.patch.object(Warden, "_current", lambda *args: True):  # the Warden's rule taken away
                s._ask(FollowUp(la, "broaden"), made_at)  # (before the match: "no match yet" holds)
                self.assertIsNotNone(s._deliver(p, made_at))
            self.assertTrue(s.outputs["followups"])
            report = s._leak_report()
        found = [f["detail"] for f in report["findings"] if f["audit"] == "A34"]
        self.assertTrue(any(f.startswith(next(iter(s.intros))) for f in found), found)
        self.assertTrue(any(f.startswith("question 0") for f in found), found)

    def test_the_audit_finds_an_output_with_no_record(self):
        s, (a, la), (b, lb) = world()
        warm(s, frozenset((la, lb)))
        with s.lock:
            p = next(p for p in s.last_proposals if {p.person_a, p.person_b} == {la, lb})
            intro = s._deliver(p, s.board.changes)
            self.assertTrue(s._leak_report()["ok"])
            del s.intro_made[intro.intro_id]
            report = s._leak_report()
        self.assertIn("A34", [f["audit"] for f in report["findings"]])


class HeldRequests(unittest.TestCase):
    """A run computed off the lock holds its requests until it is applied; then each is screened as any other (#44)."""

    def test_requests_go_only_once_the_run_is_applied_and_are_screened_then(self):
        s, (a, la), (b, lb) = world()
        judge.calls.clear()
        embedder.calls.clear()
        with Gate(after=True).held() as gate:
            t, out = in_thread(beat, s)
            self.assertTrue(gate.entered.wait(10))
            with s.lock:
                staged = [r for _, r, _ in s._embedder._staged]  # (the first run asks for vectors first)
                self.assertTrue(staged)
                self.assertEqual(embedder.calls, [])  # nothing has gone
                self.assertFalse(any(r in s.matcher.embed_payloads for r in staged))  # nor is in the record yet
                refused = s._embedder.refused
                # True of no request now: both listings, since their entries read the same and the focus listing's own
                # entry goes in a request of its own (hybrid._embed), so a staged request may stand for either.
                resubmit(s, a, la, "Odile", "a chess partner", hidden=("city",))
                resubmit(s, b, lb, "Bea", "a chess partner", hidden=("city",))
            gate.go.set()
            t.join(20)
        self.assertNotIn("error", out)
        settle(s)
        with s.lock:
            self.assertTrue(all(r in s.matcher.embed_payloads for r in staged))  # in the record before it could go
            self.assertGreater(s._embedder.refused, refused)  # the Warden's check refused those no longer true
        self.assertTrue(beat_until(s, lambda: bool(s.intros)))  # and later runs go on, the judge's requests too
        with s.lock:
            for sent, passed in ((embedder.calls, s.warden.embed_passed), (judge.calls, s.warden.judge_passed)):
                self.assertTrue(sent)
                for request in sent:  # every request that reached a client was one the Warden's check let through
                    digest = hashlib.sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode()).digest()
                    self.assertIn(digest, passed)
            report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])

    def test_a_discarded_runs_requests_never_go_and_can_be_staged_again(self):
        s, *_ = world()
        judge.calls.clear()
        embedder.calls.clear()
        real = LLMMatcher.match

        def fails_after(m, board, focus=None, load=None, known=(), publish=True, seen=None):
            real(m, board, focus, load, known, publish, seen)
            raise RuntimeError("the compute failed after making its requests")
        with mock.patch.object(LLMMatcher, "match", fails_after):
            with self.assertRaises(RuntimeError):
                beat(s)
        time.sleep(0.05)
        with s.lock:
            self.assertEqual(embedder.calls + judge.calls, [])
            for c in (s._judge, s._embedder):
                self.assertEqual(c.busy(), 0)  # none left counted as busy
                self.assertEqual(c._staged, [])
                self.assertFalse(c._holding)
            self.assertEqual(s.matcher.payloads + s.matcher.embed_payloads, [])
        beat(s)
        settle(s)
        self.assertTrue(embedder.calls)  # the same requests, staged again, went this time


    def test_a_request_refused_for_a_board_changed_since_is_screened_again_when_made_again(self):
        """A request the Warden refused because the board moved while it waited (a listing's text changed) is refused
        only for that board: once the text is changed back, the same request, made again, is screened again and goes,
        never held back for FAILED_FOR seconds as if the judge had failed on it."""
        s, (a, la), (b, lb) = world()
        first, other = "Looking for a chess partner in Lyon, evenings.", "Looking for a chess partner in Lyon, mornings."
        with s.lock:
            resubmit(s, a, la, "Odile", "a chess partner", text=first)
        staged = []
        for _ in range(15):  # runs until one stages a pair's request to the judge
            with Gate(after=True).held() as gate:
                t, out = in_thread(beat, s)
                self.assertTrue(gate.entered.wait(10))
                with s.lock:
                    staged = [key for key, *_ in s._judge._staged]
                    refused = s._judge.refused
                    if staged:
                        resubmit(s, a, la, "Odile", "a chess partner", text=other)  # true of none of them now
                gate.go.set()
                t.join(20)
            self.assertNotIn("error", out)
            settle(s)
            if staged:
                break
        self.assertTrue(staged)
        with s.lock:
            self.assertGreater(s._judge.refused, refused)  # refused against the board as it was then
            self.assertFalse(s.intros)
            resubmit(s, a, la, "Odile", "a chess partner", text=first)  # changed back: the same requests are true again
        self.assertTrue(beat_until(s, lambda: bool(s.intros)))  # each run takes milliseconds: well within FAILED_FOR

class ReceiptsUnderTheLock(unittest.TestCase):
    def test_every_receipt_is_written_by_the_thread_holding_the_lock(self):
        s, (a, la), (b, lb) = world()

        class Tracking:
            def __init__(self):
                self._lock, self.holder = threading.Lock(), None

            def acquire(self, blocking=True, timeout=-1):
                got = self._lock.acquire(blocking, timeout)
                if got:
                    self.holder = threading.get_ident()
                return got

            def release(self):
                self.holder = None
                self._lock.release()

            def locked(self):
                return self._lock.locked()

            __enter__ = acquire

            def __exit__(self, *exc):
                self.release()
        lock = Tracking()
        s.lock = lock
        for c in (s._judge, s._embedder):
            c._session_lock = lock
        wrong = []
        real = Warden._receipt

        def receipt(w, check, ok, subject):
            if lock.holder != threading.get_ident():
                wrong.append(check)
            return real(w, check, ok, subject)
        with mock.patch.object(Warden, "_receipt", receipt):
            t, out = in_thread(beat_until, s, lambda: bool(s.intros))
            for n in range(20):
                with s.lock:
                    resubmit(s, a, la, "Odile", "a chess partner", text=f"Looking for a chess partner in Lyon {n % 2}.")
                time.sleep(0.01)
            t.join(60)
            beat_until(s, lambda: bool(s.intros))
        self.assertNotIn("error", out)
        self.assertEqual(wrong, [])
        with s.lock:
            self.assertEqual(verify_chain([r.to_dict() for r in s.warden.receipts]), (True, -1))
            self.assertTrue(s.intros)


class AuditOffTheLock(unittest.TestCase):
    def test_a_save_answers_while_the_audit_computes_and_a_leak_planted_meanwhile_is_found_next(self):
        s, (a, la), (b, lb) = world()
        entered, go = threading.Event(), threading.Event()
        real = DemoSession.audit_report
        calls = []

        def audit(inputs):
            calls.append(1)
            if len(calls) == 1:
                entered.set()
                assert go.wait(20)
            return real(inputs)
        with mock.patch.object(DemoSession, "audit_report", staticmethod(audit)), \
                mock.patch.object(server, "_last_audit", {}), mock.patch.object(server, "AUDIT_EVERY", 0):
            t, out = in_thread(beat, s)
            self.assertTrue(entered.wait(10))
            took = []
            for n in range(5):
                t0 = time.perf_counter()
                with s.lock:
                    resubmit(s, a, la, "Odile", "a chess partner", text=f"Chess in Lyon {n}.")
                    s.phone_state(a)
                took.append(time.perf_counter() - t0)
            self.assertLess(max(took), FAST, took)
            with s.lock:  # a question let out with no record of the board it came from, while the audit computes
                s.outputs["followups"].append({"person_id": la, "question_id": "broaden", "question_text": "",
                                               "phrase": "", "offer_add": "", "seek_add": "", "pay": "",
                                               "board_change": s.board.changes})
                s.changes += 1
            go.set()
            t.join(20)
            self.assertNotIn("error", out)
            self.assertTrue(out.get("value") is None)
            first = server._last_audit[id(s)]
            beat(s)  # the next beat's audit reads the whole record again
            self.assertNotEqual(server._last_audit[id(s)], first)
        self.assertEqual(len(calls), 2)
        with s.lock:
            report = s._leak_report()
        self.assertIn("A34", [f["audit"] for f in report["findings"]])

    def test_the_audits_inputs_are_copies_the_session_never_changes(self):
        s, (a, la), (b, lb) = world()
        beat_until(s, lambda: bool(s.intros))
        with s.lock:
            inputs = s.audit_inputs()
        first = DemoSession.audit_report(inputs)
        with s.lock:  # the session goes on: every structure the audit reads changes
            resubmit(s, a, la, "Odile", "a chess partner", text="Chess, Lyon, weekends.")
            s._event("in", "Something else happened")
            s.connections.add(frozenset(("x", "y")))
            s.close_passed["nope"] = 1
            s.outputs["followups"].append({"person_id": la})
            s.outputs["drafts"].append({"person_id": "z"})
            s.intro_made.clear()
            s.followup_made.append({"n": 99})
            s.badge_replies.append({"kind": "counts", "reply": {}})
            s.yes_at.clear()
            del s.events[:1]
            s.delete_listing(b, lb)
        self.assertEqual(DemoSession.audit_report(inputs), first)
        DemoSession.audit_done(inputs)
        self.assertTrue(first["ok"], first["findings"])


    def test_the_stores_are_read_as_they_were_beside_the_board(self):
        from tests.test_badges import Phones, born

        def holder():
            s = DemoSession(seed=3, agent=None, people=30)
            s.run_inline = True
            s.verify("A", "Ana", born(30), "woman")
            Phones.listed(None, s, "A", "Ana")
            number = s.badges.create("s|issuer", "Kiln club", "Members.", "Kiln Club Ltd", s._real_now())
            s.badge_accept("A", s.badges.invite_new("s|issuer", number, "Spring", s._real_now())[1])
            s.badge_batches(force=True)
            self.assertTrue(s.slots["A"].person.held)
            return s, number

        def revoked_during_the_audit(s, number):
            inputs = s.audit_inputs()
            self.assertTrue(s.revoke_badge(number))  # the store and the board both change while the audit runs
            self.assertEqual(s.slots["A"].person.held, ())
            try:
                return DemoSession.audit_report(inputs)
            finally:
                DemoSession.audit_done(inputs)
        s, number = holder()
        report = revoked_during_the_audit(s, number)
        self.assertTrue(report["ok"], report["findings"])
        # Remove the rule: read live, the store after the revoke is set against the board from before it.
        with mock.patch.object(DemoSession, "_stores_frozen", staticmethod(lambda kw: [])):
            live = revoked_during_the_audit(*holder())
        self.assertIn("A15", {f["audit"] for f in live["findings"]}, live)
        # The control: a store change the board never got, made before the copy, is still found.
        n2 = s.badges.create("s|issuer", "Glaze circle", "Members.", "Glaze Circle", s._real_now())
        s.badge_accept("A", s.badges.invite_new("s|issuer", n2, "Spring", s._real_now())[1])
        s.badges.tick(s._real_now())  # a batch the board never got (no Warden, no receipt)
        inputs = s.audit_inputs()
        s.badge_batches(force=True)  # put right meanwhile: the copy still holds what the audit was handed
        self.assertIn("A15", {f["audit"] for f in DemoSession.audit_report(inputs)["findings"]})
        DemoSession.audit_done(inputs)

    def test_a_failure_before_the_audit_never_leaves_its_lock_held(self):
        s, (a, la), (b, lb) = world()
        with mock.patch.object(server, "_last_audit", {}), mock.patch.object(server, "AUDIT_EVERY", 0), \
                mock.patch.object(server, "_housekeeping", side_effect=RuntimeError("database is locked")):
            with self.assertRaises(RuntimeError):
                beat(s)
        self.assertTrue(s.audit_lock.acquire(blocking=False))  # the next audit can still begin
        s.audit_lock.release()
        with mock.patch.object(server, "_last_audit", {}), mock.patch.object(server, "AUDIT_EVERY", 0):
            beat(s)
            self.assertIn(id(s), server._last_audit)


class TheBoardSnapshot(unittest.TestCase):
    def test_a_snapshot_is_read_only_and_reads_as_its_board_did(self):
        s, (a, la), (b, lb) = world()
        with s.lock:
            snap = s.board.snapshot()
            person, listing = s.board.person(la), s.board.listing(la)
            resubmit(s, a, la, "Odile", "a chess partner", text="Chess, Lyon, weekends.")
        for act in (lambda: snap.put(person, listing), lambda: snap.withdraw(la), lambda: snap.set_person(person)):
            with self.assertRaises(TypeError):
                act()
        self.assertIs(snap.listing(la), listing)
        self.assertLess(snap.changes, s.board.changes)
        self.assertFalse(snap.changed_since(la, snap.changes))
        self.assertTrue(s.board.changed_since(la, snap.changes))

    def test_a_snapshot_lists_each_owners_listings_as_its_board_did(self):
        s, (a, la), (b, lb) = world()
        with s.lock:
            owner = s.board.listing(la).owner
            mine = [l.person_id for l in s.board.listings_of(owner)]
            snap = s.board.snapshot()
            s.delete_listing(a, la)
        self.assertEqual([l.person_id for l in snap.listings_of(owner)], mine)
        self.assertNotIn(la, [l.person_id for l in s.board.listings_of(owner)])

    def test_the_redactor_is_never_reused_across_boards_that_differ_at_one_change(self):
        s, (a, la), (b, lb) = world()
        with s.lock:
            one = Marketboard()
            one.put(s.board.person(la), s.board.listing(la))
            other = Marketboard()
            other.put(s.board.person(lb), s.board.listing(lb))
        self.assertEqual(one.changes, other.changes)
        m = LLMMatcher()
        first = m._redactor(one)
        self.assertIs(m._redactor(one.snapshot())[1], first[1])  # a snapshot at the same change is that board
        second = m._redactor(other)
        self.assertNotEqual(second[2], first[2])  # another board: its own ids, never the first's
        self.assertIn(lb, second[2])
        self.assertNotIn(la, second[2])


if __name__ == "__main__":
    unittest.main()
