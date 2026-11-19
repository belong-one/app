"""Real accounts run on real time (DemoSession(real=True), server.tick_app; TRUST.md #131): the Warden's clock of a
session of real accounts is the session's own RealClock, so the Matchmaker's runs never move it, "unchanged for a week"
is a real week, and the server's ticker matches real accounts while no page is open. The demo's simulated clock still
moves on with each run. Sessions over stores in memory; no network."""
from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime
from unittest import mock

from belong import probe, server
from belong.demo import DemoSession
from belong.matching.marketboard import Marketboard
from belong.schema import K_CROWD
from tests.helpers import detail, fld, listing, person


def seconds_apart(a: str, b: str) -> float:
    return abs((datetime.fromisoformat(a.rstrip("Z")) - datetime.fromisoformat(b.rstrip("Z"))).total_seconds())


class RealTime(unittest.TestCase):
    def test_matching_never_moves_a_real_sessions_clock(self):
        s = probe._real_world(3)
        try:
            self.assertIs(s.clock, s.wall)
            self.assertIs(s.warden.clock, s.wall)
            with s.lock:
                a = probe._real_account(s, "Odile")
                probe._real_listing(s, a, "Odile", "a chess partner")
                for i in range(1000):
                    s.run_matchmaker(quiet=bool(i % 2))
            self.assertLess(seconds_apart(s.clock.now(), s.wall.now()), 5)
            self.assertLess(seconds_apart(s.clock.now(), DemoSession(people=0, real=True).wall.now()), 60)
            s.reset()
            self.assertIs(s.clock, s.wall)  # and after a reset
        finally:
            s.store.close()

    def test_the_demo_still_moves_on(self):
        s = DemoSession(people=0, agent=None)
        self.assertIsNot(s.clock, s.wall)
        before = s.clock.now()
        s._advance_demo_clock(quiet=True)
        self.assertEqual(seconds_apart(before, s.clock.now()), 600)
        s._advance_demo_clock(quiet=False)
        self.assertEqual(seconds_apart(before, s.clock.now()), 600 + 3600)

    def test_unchanged_for_a_week_is_a_real_week(self):
        s = probe._real_world(4)
        try:
            board = Marketboard()  # the session's own Warden and clock, on a board of plain listings
            for n in range(K_CROWD + 1):
                l = replace(listing(f"l{n:04d}", "Looking for someone to play duets with.",
                                    [fld("city", "Lyon"), fld("country", "France"), detail("tempo", "unhurried")]),
                            updated_at=s.clock.now(), owner_id=f"o{n:04d}")
                self.assertTrue(s.warden.admit(person(f"o{n:04d}"), l, board).accepted)
            for _ in range(200):  # however much the Matchmaker would have run, nothing ages a day
                s._advance_demo_clock(quiet=False)
            self.assertNotIn("unhurried", repr(s.warden.details_in_use(board).vocabulary()))
            s.wall.advance(days=7, hours=1)  # a real week
            self.assertIn("unhurried", repr(s.warden.details_in_use(board).vocabulary()))
        finally:
            s.store.close()


class Ticker(unittest.TestCase):
    def test_the_tick_matches_real_accounts_and_never_the_demo(self):
        app = probe._real_world(5)
        demo = DemoSession(people=0, agent=None)
        ran = []
        try:
            with mock.patch.object(server, "_match_if_due", lambda s: ran.append(s)):
                server.tick_app(app)
                server.tick_app(demo)
            self.assertEqual(ran, [app])
            with app.lock:
                a, b = probe._real_account(app, "Odile"), probe._real_account(app, "Bea")
                probe._real_listing(app, a, "Odile", "a chess partner")
                probe._real_listing(app, b, "Bea", "a chess partner")
            server._last_match.pop(id(app), None)
            server.tick_app(app)  # no page open: the tick alone introduces them
            self.assertTrue(app.intros)
            self.assertFalse(app.lock.locked())
        finally:
            app.store.close()

    def test_the_server_starts_only_on_real_time(self):
        app = probe._real_world(6)
        try:
            self.assertEqual(server.separation_problems(app, DemoSession(people=0, agent=None)), [])
            from belong.warden import Clock
            app.clock = Clock()
            self.assertIn("real accounts don't run on real time",
                          server.separation_problems(app, DemoSession(people=0, agent=None)))
        finally:
            app.store.close()


if __name__ == "__main__":
    unittest.main()
