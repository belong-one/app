"""A live listing with no match reads "Still matching", in fixed words that say nothing about anyone (SPEC §3;
TRUST.md #173): on its own phone (app.js summary, broadenHtml), in its main agent's answer (main_agent.show_card,
_listing_lines), on the match card and the connector page. What the board holds, and whether pairs of it wait on the
Matchmaker AI, never changes a word of it: a board with no candidates and one with many, waiting or judged, give the
same phone state, agent words and connected-AI replies for the listing. And the demo's line to the judge and the
embedder asks a request called with first=True first (_OffLock's front line), so a new listing never waits behind
other listings' older requests. Stub judges and embedders, no network. The examples (a language exchange, a board game
group) are new."""
from __future__ import annotations

import json
import threading
import time
import unittest
from pathlib import Path

from belong import connected, main_agent, probe, schema, server
from belong.demo import _OffLock
from belong.matching.hybrid import JudgeWaiting
from tests.test_offlock_matching import beat

ROOT = Path(__file__).resolve().parent.parent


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


def holding(request):
    """Every pair request waits (its answer on its way); a question about one listing alone is answered."""
    if request.get("candidates"):
        raise JudgeWaiting()
    return probe.agreeable_judge(request)


def refusing(request):
    """Every pair judged: no, both ways."""
    return {"pairs": [{"candidate": c, "focus_wants": "no", "candidate_wants": "no", "fit": 0.1}
                      for c in request.get("candidates", ())], "hunts_one_person": []}


def outputs(judge, others: int) -> dict:
    """Odile's live listing (close matches on, so "include close matches?" isn't in play) on a board with this many
    other listings fitting it: everything about it her phone, her main agent and her connected AI are given."""
    s = probe._real_world(5, judge=judge, embedder=probe.stand_in_embedder)
    with s.lock:
        a = probe._real_account(s, "Odile")
        la = probe._real_listing(s, a, "Odile", "a language exchange partner")
        s.set_prefs(a, la, {"notify_close": True})
        for i in range(others):
            b = probe._real_account(s, "Bea" + "abcdefgh"[i])
            probe._real_listing(s, b, "Bea" + "abcdefgh"[i], "a language exchange partner")
    server._last_purge[id(s)] = float("inf")
    for _ in range(3):
        beat(s)
    with s.lock:
        phone = s.phone_state(a)
        mine = next(l for l in phone["listings"] if l["id"] == la)
        phone = {**phone, "listings": [mine]}
        out = {"listing": mine, "lines": main_agent._listing_lines(mine),
               "matches": main_agent.show_card(phone, "matches", la)[1:],
               "all_matches": main_agent.show_card(phone, "matches")[1:],
               "item": connected.listing_item(mine), "card": connected.card_listing(mine),
               "waiting": s.matcher.last_run.get("waiting", 0)}
    return json.loads(json.dumps(out).replace(la, "LISTING"))


class TheWordsAreFixed(unittest.TestCase):
    def test_the_same_whatever_the_board_holds(self):
        empty = outputs(holding, 0)
        waiting = outputs(holding, 6)
        judged = outputs(refusing, 6)
        self.assertEqual(empty.pop("waiting"), 0)
        self.assertGreater(waiting.pop("waiting"), 0)  # pairs of hers wait on the Matchmaker AI
        self.assertEqual(judged.pop("waiting"), 0)
        self.assertEqual(empty, waiting)
        self.assertEqual(empty, judged)
        self.assertFalse(empty["listing"]["intros"])
        self.assertEqual(empty["matches"][0], "Still matching for a language exchange partner.")
        self.assertIn('say "Still matching"', "\n".join(empty["lines"]))
        self.assertNotIn("still_matching", json.dumps(empty))

    def test_the_main_agents_words_by_the_listings_own_state(self):
        listing = {"id": "l1", "title": "a board game group", "listed": True, "active": True, "intros": []}
        phone = {"listings": [listing]}
        self.assertEqual(main_agent.show_card(phone, "matches", "l1")[1], "Still matching for a board game group.")
        self.assertEqual(main_agent.show_card(phone, "matches")[1], "Still matching for your listings.")
        listing["active"] = False  # paused: its own words
        self.assertEqual(main_agent.show_card(phone, "matches", "l1")[1], "There are no matches for a board game group yet.")
        self.assertNotIn("Still matching", "\n".join(main_agent._listing_lines(listing)))
        listing.update(active=True, listed=False)  # a draft: its own words
        self.assertNotIn("Still matching", main_agent.show_card(phone, "matches", "l1")[1])
        listing.update(listed=True, intros=[{"intro_id": "i1", "status": "pending"}])
        self.assertNotIn("Still matching", "\n".join(main_agent._listing_lines(listing)))

    def test_the_pages_read_only_the_listings_own_state(self):
        web = ROOT / "belong" / "web"
        app = (web / "app.js").read_text()
        self.assertIn('if (!n) return statusOf(l) === "live" ? STILL_MATCHING : "No matches yet";', app)
        self.assertIn('if (!q) return statusOf(l) === "live" ?', app)
        self.assertIn('l.live && l.active ? STILL : NONE', (web / "match-card.html").read_text())
        connector = (web / "connector.html").read_text()
        self.assertIn('some(l => l.live && l.active) ? "Still matching." : "No matches yet."', connector)
        self.assertIn('(args || {}).state ? "No matches like that." :', connector)  # a state asked for isn't none
        self.assertNotIn("No matches", schema.FOLLOWUP_MENU["broaden"])  # never beside "Still matching"
        for path in [*(ROOT / "belong").rglob("*.py"), *web.rglob("*.js"), *web.rglob("*.html")]:
            self.assertNotIn("still_matching", path.read_text(), path)  # no bit about waiting pairs, anywhere


if __name__ == "__main__":
    unittest.main()
