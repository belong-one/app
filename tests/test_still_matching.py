"""While matching still runs for a listing, its person is told so (SPEC §3; TRUST.md #173): a live listing with a
pair of its own still waiting on the Matchmaker AI (LLMMatcher.still_matching) is "Still matching" on its own phone
(DemoSession._still_matching, phone_state's still_matching) and in its main agent's answer (main_agent.show_card),
never "no matches yet", and only as a yes or no about that listing, turned on only by that listing's own change and
never by anyone else's (LLMMatcher._still). And the demo's line to the embedder asks a focus
listing's own entry first (_OffLock's front line, first=True), so a new listing never waits behind other listings'
candidates. Stub judges and embedders, no network. The examples (a language exchange, a board game group) are new."""
from __future__ import annotations

import threading
import time
import unittest
from pathlib import Path

from belong import main_agent, probe, server
from belong.demo import _OffLock
from belong.matching.hybrid import JudgeWaiting
from tests.test_offlock_matching import beat, beat_until, settle


class TheFrontLine(unittest.TestCase):
    """_OffLock: a request called with first=True is asked before every request already waiting without it, in the
    order such requests came, and is never the one let go when the line is full."""

    def make(self):
        started, go, asked = threading.Event(), threading.Event(), []

        def embed(request):
            asked.append(request["n"])
            started.set()
            assert go.wait(10)
            return {"n": request["n"]}
        line = _OffLock(embed, lambda: None, lambda: False)
        return line, started, go, asked

    def ask(self, line, n, first=False):
        with self.assertRaises(JudgeWaiting):
            line({"n": n}, first=first) if first else line({"n": n})

    def test_first_requests_go_before_the_rest(self):
        line, started, go, asked = self.make()
        self.ask(line, 0)
        self.assertTrue(started.wait(10))  # the thread is busy with the first one; the rest wait in line
        for n in range(1, 6):
            self.ask(line, n)
        self.ask(line, 10, first=True)
        self.ask(line, 11, first=True)
        self.ask(line, 3, first=True)  # already waiting: moves to the front line
        go.set()
        end = time.monotonic() + 10
        while line.busy() and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual(asked, [0, 10, 11, 3, 1, 2, 4, 5])

    def test_a_full_line_lets_another_request_go_first(self):
        line, started, go, asked = self.make()
        line.QUEUED = 3
        self.ask(line, 0)
        self.assertTrue(started.wait(10))
        self.ask(line, 20, first=True)
        for n in range(1, 6):
            self.ask(line, n)
        go.set()
        end = time.monotonic() + 10
        while line.busy() and time.monotonic() < end:
            time.sleep(0.005)
        self.assertIn(20, asked)
        self.assertEqual(asked[:2], [0, 20])

    def test_the_judge_and_a_plain_embedder_are_called_as_before(self):
        line = _OffLock(lambda request: {"ok": True}, lambda: None, lambda: True)
        self.assertEqual(line({"n": 1}), {"ok": True})
        self.assertEqual(line({"n": 1}, first=True), {"ok": True})  # inline: answered at once either way


class HeldJudge:
    """The agreeable stand-in on the judge's own thread, holding every request with candidates until go."""

    def __init__(self):
        self.go = threading.Event()

    def __call__(self, request):
        if request.get("candidates"):
            assert self.go.wait(20)
        return probe.agreeable_judge(request)


def world(judge):
    s = probe._real_world(5, judge=judge, embedder=probe.stand_in_embedder)
    with s.lock:
        a, b = probe._real_account(s, "Odile"), probe._real_account(s, "Bea")
        la = probe._real_listing(s, a, "Odile", "a language exchange partner")
        lb = probe._real_listing(s, b, "Bea", "a language exchange partner")
    s.run_inline = False
    server._last_purge[id(s)] = float("inf")
    return s, (a, la), (b, lb)


def mine(s, slot, lid):
    return next(l for l in s.phone_state(slot)["listings"] if l["id"] == lid)


class StillMatchingOnTheirPhone(unittest.TestCase):
    def test_still_matching_while_its_pairs_wait_then_the_match(self):
        judge = HeldJudge()
        s, (a, la), (b, lb) = world(judge)
        try:
            def waiting():
                return mine(s, a, la)["still_matching"]
            for _ in range(10):
                beat(s)
                time.sleep(0.05)
                with s.lock:
                    if waiting():
                        break
            with s.lock:
                state = mine(s, a, la)
                self.assertTrue(state["still_matching"])
                self.assertFalse(state["intros"])
                phone = s.phone_state(a)
                card, said, _ = main_agent.show_card(phone, "matches", la)
                self.assertIsNone(card)
                self.assertTrue(said.startswith(main_agent.STILL_MATCHING))
                self.assertNotIn("no matches", said.lower())
                self.assertIn("still matching", main_agent._listing_lines(state)[-1])
                # Only this yes or no: the same keys as any listing's, and a plain bool.
                self.assertIs(type(state["still_matching"]), bool)
        finally:
            judge.go.set()
        settle(s)
        self.assertTrue(beat_until(s, lambda: bool(mine(s, a, la)["intros"])))
        with s.lock:
            self.assertFalse(mine(s, a, la)["still_matching"])

    def test_never_for_a_paused_listing_or_without_a_judge_waiting(self):
        s, (a, la), (b, lb) = world(probe.agreeable_judge)
        with s.lock:
            s.matcher.still_matching = frozenset({la, lb})
            self.assertTrue(mine(s, a, la)["still_matching"])
            s.set_active(a, la, False)
            self.assertFalse(mine(s, a, la)["still_matching"])
            s.matcher.still_matching = frozenset()
            self.assertFalse(mine(s, b, lb)["still_matching"])


    def test_someone_elses_new_listing_never_shows_on_a_settled_phone(self):
        judge = HeldJudge()
        s = probe._real_world(5, judge=judge, embedder=probe.stand_in_embedder)
        with s.lock:
            b = probe._real_account(s, "Bea")
            lb = probe._real_listing(s, b, "Bea", "a language exchange partner")
        s.run_inline = False
        server._last_purge[id(s)] = float("inf")
        try:
            self.assertTrue(beat_until(s, lambda: lb in s.matcher._settled))  # nothing of hers waits: settled
            with s.lock:
                self.assertFalse(mine(s, b, lb)["still_matching"])
                a = probe._real_account(s, "Odile")
                la = probe._real_listing(s, a, "Odile", "a language exchange partner")
            seen = []
            for _ in range(10):  # the judge holds their pair: Odile's phone says so, Bea's never changes
                beat(s)
                time.sleep(0.05)
                with s.lock:
                    seen.append((mine(s, b, lb)["still_matching"], mine(s, a, la)["still_matching"]))
            self.assertFalse(any(bea for bea, _ in seen), seen)
            self.assertTrue(any(odile for _, odile in seen), seen)
            with s.lock:
                phone = s.phone_state(b)
                self.assertNotIn("still matching", "\n".join(main_agent._listing_lines(mine(s, b, lb))))
                self.assertNotIn(main_agent.STILL_MATCHING, main_agent.show_card(phone, "matches", lb)[1])
        finally:
            judge.go.set()
        settle(s)

class TheMainAgentsWords(unittest.TestCase):
    def test_no_matches_yet_only_when_nothing_waits(self):
        listing = {"id": "l1", "title": "a board game group", "listed": True, "active": True, "intros": [],
                   "still_matching": False}
        phone = {"listings": [listing]}
        self.assertIn("no matches", main_agent.show_card(phone, "matches", "l1")[1])
        listing["still_matching"] = True
        said = main_agent.show_card(phone, "matches", "l1")[1]
        self.assertEqual(said, "Still matching for a board game group.")
        self.assertEqual(main_agent.show_card(phone, "matches")[1], "Still matching for your listings.")



class TheirOwnAI(unittest.TestCase):
    """The person's connected AI reads the same yes or no as their phone (still_matching on the listing and on the
    match card's listing), through the Warden's reply table, and the independent audit (A20) sees it as the phone's
    own value; the card and the connector page say "Still matching." then, not "No matches yet."."""

    def test_the_connected_ai_gets_the_phones_own_bit(self):
        from tests.mcp_helpers import Client, new_session
        from tests.test_connected import kiln
        s = new_session(people=0)
        a = Client(s, "Odile", known=True)
        lid = a.data("save_listing", kiln())["listing"]["listing_id"]
        a.data("start_matching", {"listing_id": lid})
        with s.lock:
            s.matcher.still_matching = frozenset({lid})
        listing = a.data("listings", {"listing_id": lid})["listings"][0]
        self.assertIs(listing["still_matching"], True)
        reply = a.data("matches")
        self.assertEqual(reply["matches"], [])
        self.assertIs(next(l for l in reply["listings"] if l["listing_id"] == lid)["still_matching"], True)
        with s.lock:
            s.matcher.still_matching = frozenset()
        self.assertIs(a.data("listings", {"listing_id": lid})["listings"][0]["still_matching"], False)
        with s.lock:
            self.assertEqual([f for f in s._leak_report()["findings"] if f["audit"] == "A20"], [])
        root = Path(__file__).resolve().parent.parent / "belong" / "web"
        self.assertIn("l.still_matching ? STILL : NONE", (root / "match-card.html").read_text())
        self.assertIn("some(l => l.still_matching)", (root / "connector.html").read_text())

if __name__ == "__main__":
    unittest.main()
