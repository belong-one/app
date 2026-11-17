"""Private badges and holders only (belong/badges.py, accounts._SCHEMA, matcher.held_ok, hybrid._hard,
Warden.holders_only_met / held_crowd / held_required_problem / held_changed, leaks A15, DemoSession's badge methods;
SPEC §2 "Badges", §5 holders only; TRUST.md #84-#87, #89-#96)."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace

from belong import badges as badges_module
from belong.accounts import AccountStore
from belong.badges import BadgeBook, BadgeError, badge_text_problems, floor_count, normalize_code, token
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.matching.contract import FollowUp, Proposal
from belong.matching.hybrid import LLMMatcher
from belong.matching.marketboard import Marketboard
from belong.matching.matcher import OfflineMatcher
from belong.schema import K_CROWD, SHOWN, Listing
from belong.warden import Clock, Warden, _Watched, only_turns_off
from tests.helpers import fld, person

NOW = "2026-11-17T10:00:00Z"
KEY = bytes(range(32))
T = token(KEY, 1234567)  # a badge's board token
U = token(KEY, 7654321)  # another badge's
SETTLED, FRESH = "2026-09-01", "2026-10-11"  # the Warden's clock starts on 2026-10-12


def studio(pid: str, name: str, city="Ghent", only: str = "", kind="other", **kw) -> Listing:
    """Someone sharing a pottery studio in a city: every one of them in one city matches every other."""
    return Listing(pid, "Sharing a pottery studio, two evenings a week.", 0.5, (
        fld("first_name", name, SHOWN), fld("age_band", "25-29", SHOWN), fld("kind", kind, SHOWN),
        fld("city", city, SHOWN), fld("country", "Belgium", SHOWN), fld("seeking", "a studio partner", SHOWN),
        fld("offering", "a studio partner", SHOWN)), "2026-10-12T09:00:00Z", holders_only=only, notify_close=True,
        notify_questions=True, **kw)


def holder(pid: str, *held) -> object:
    return replace(person(pid), held=tuple(sorted(held)))


def world(crowd=K_CROWD, crowd_since=SETTLED, crowd_city="Ghent", a_only=T, b_held=((T, SETTLED),)):
    """A Warden and board: "a" (holds T, its listing holders only for T), "b" (holds what b_held says), "c" (holds
    nothing), and a crowd of other holders of T."""
    w, board = Warden(Clock(), key=b"test-key"), Marketboard()
    assert w.admit(holder("a", (T, SETTLED)), studio("a", "Ana", only=a_only), board).accepted
    assert w.admit(holder("b", *b_held), studio("b", "Bo"), board).accepted
    assert w.admit(person("c"), studio("c", "Kai"), board).accepted
    for i in range(crowd):
        assert w.admit(holder(f"h{i}", (T, crowd_since)), studio(f"h{i}", "Sam", city=crowd_city), board,
                       history=True).accepted
    return w, board


def P(a, b, **kw):
    return Proposal(**{"person_a": a, "person_b": b, "a_intent_met": True, "b_intent_met": True, "score": 1.0,
                       "shown_score": 1.0, "shown_threshold": 0.1, "reason_fields": ("city", "seeking", "offering"),
                       "used_hidden_fields": (), **kw})


def pairs(result) -> set:
    return {frozenset((p.person_a, p.person_b)) for p in result.proposals}


class Store(unittest.TestCase):
    def book(self):
        return BadgeBook(key=KEY)  # its own store in memory

    def issued(self, book, issuer="iss", **invite):
        number = book.create(issuer, "Kiln club", "Members of the kiln club.", "Kiln Club Ltd", NOW)
        iid, code = book.invite_new(issuer, number, "First invites", NOW, **invite)
        return number, iid, code

    def test_holdings_are_keyed_per_badge(self):
        book = self.book()
        n1, _, c1 = self.issued(book)
        n2, _, c2 = self.issued(book)
        account = "acct-7f3a"
        book.accept(c1, account, NOW)
        book.accept(c2, account, NOW)
        dump = "\n".join(book.store._db.iterdump())
        self.assertNotIn(account, dump)
        self.assertNotIn("iss", [r["issuer_key"] for r in book._rows("SELECT issuer_key FROM badges")])
        keys = {r["holder_key"] for r in book._rows("SELECT holder_key FROM badge_holdings")}
        self.assertEqual(len(keys), 2)  # one person's two holdings share nothing a copy of the database can join
        self.assertEqual(keys, {book.holder_key(n1, account), book.holder_key(n2, account)})

    def test_an_invite_keeps_only_its_codes_keyed_hash(self):
        import hashlib
        book = self.book()
        _, _, code = self.issued(book)
        dump = "\n".join(book.store._db.iterdump())
        self.assertNotIn(code, dump)
        self.assertNotIn(hashlib.sha256(code.encode()).hexdigest(), dump)
        self.assertIn(badges_module.code_hash(KEY, code), dump)

    def test_the_account_key_check_covers_the_badges(self):
        store = AccountStore(":memory:")
        self.assertTrue(store.check_key(KEY))
        book = BadgeBook(store, KEY)
        self.issued(book)
        self.assertFalse(store.check_key(bytes(32)))  # no account yet, but keyed badge rows: another key is refused
        self.assertTrue(store.check_key(KEY))
        store.close()

    def test_a_used_up_expired_or_switched_off_invite_doesnt_work(self):
        book = self.book()
        number, iid, code = self.issued(book, single_use=True)
        book.accept(code, "h1", NOW)
        with self.assertRaisesRegex(BadgeError, "doesn't work"):
            book.preview(code, "h2", NOW)  # used up
        _, _, later = self.issued(book, expires_on="2026-11-20")
        book.preview(later, "h3", NOW)
        with self.assertRaisesRegex(BadgeError, "doesn't work"):
            book.preview(later, "h3", "2026-11-20T00:00:00Z")  # expired
        _, iid2, off = self.issued(book)
        book.invite_enable("iss", book._rows("SELECT badge FROM badge_invites WHERE id=?", (iid2,))[0]["badge"],
                           iid2, False, NOW)
        with self.assertRaisesRegex(BadgeError, "doesn't work"):
            book.accept(off, "h4", NOW)  # switched off
        n, i, old = self.issued(book)
        new = book.invite_replace("iss", n, i, NOW)
        with self.assertRaisesRegex(BadgeError, "doesn't work"):
            book.accept(old, "h5", NOW)  # replaced
        self.assertEqual(book.accept(new.lower()[:5] + "-" + new[5:], "h5", NOW), n)  # case and hyphens don't matter

    def test_failures_read_the_same_and_are_capped(self):
        book = self.book()
        _, _, code = self.issued(book)
        words = set()
        for bad in ("nonsense", "0000000000", code[:-1] + ("0" if code[-1] != "0" else "1")):
            with self.assertRaises(BadgeError) as e:
                book.preview(bad, "guesser", NOW)
            words.add(str(e.exception))
        self.assertEqual(words, {"That code doesn't work."})
        for _ in range(badges_module.ATTEMPTS_PER_HOUR):
            try:
                book.preview("0000000000", "guesser", NOW)
            except BadgeError:
                pass
        with self.assertRaisesRegex(BadgeError, "doesn't work"):
            book.preview(code, "guesser", NOW)  # past the cap, even a good code isn't looked up
        self.assertEqual(book.preview(code, "someone else", NOW)["name"], "Kiln club")

    def test_an_issuer_cant_accept_its_own_badge_and_another_issuers_is_no_such_badge(self):
        book = self.book()
        number, iid, code = self.issued(book)
        with self.assertRaisesRegex(BadgeError, "issued this badge"):
            book.accept(code, "iss", NOW)
        for act in (lambda: book.edit("other", number, NOW, name="Taken"), lambda: book.end("other", number, NOW),
                    lambda: book.invite_new("other", number, "Mine now", NOW),
                    lambda: book.remove_by_invite("other", number, iid, NOW),
                    lambda: book.end("iss", 9999999, NOW)):
            with self.assertRaisesRegex(BadgeError, "No such badge"):
                act()
        self.assertEqual([b["number"] for b in book.badges_of("other")], [])

    def test_counts_are_floored_and_daily(self):
        self.assertEqual([floor_count(n) for n in (0, 4, 5, 9, 99, 100, 109, 999, 1000, 1999)],
                         ["Fewer than 5", "Fewer than 5", "5+", "5+", "95+", "100+", "100+", "990+", "1000+", "1900+"])
        book = self.book()
        number, iid, code = self.issued(book)
        _, single, one = self.issued(book, single_use=True)
        for i in range(7):
            book.accept(code, f"h{i}", NOW)
        book.tick(NOW)
        mine = {b["number"]: b for b in book.badges_of("iss")}[number]
        self.assertEqual(mine["holders"], "Fewer than 5")  # nothing counted until the daily snapshot
        book.daily("2026-11-18T05:00:00Z")
        by = {b["number"]: b for b in book.badges_of("iss")}
        mine = by[number]
        self.assertEqual((mine["holders"], mine["counts_day"], mine["invites"][0]["uses"]),
                         ("5+", "2026-11-18", "5+"))
        self.assertEqual([b for n, b in by.items() if n != number][0]["invites"][0]["uses"], "Not used yet")
        reply = repr(book.badges_of("iss"))
        for i in range(7):
            self.assertNotIn(book.holder_key(number, f"h{i}"), reply)
        self.assertNotIn(code, reply)

    def test_badge_wording_is_folded_before_the_trust_words(self):
        for refused in ("BeIong staff", "B3long team", "Bel ong crew", "Verified members", "Official fans",
                        "ID holders", "Kyc club", "Wаrden circle", "Identity group"):
            self.assertTrue(badge_text_problems(refused, 40), refused)
        for kept in ("Ridge club", "Midwife circle", "Riverside co-op staff", "Acme Corp alumni"):
            self.assertEqual(badge_text_problems(kept, 40), [], kept)
        self.assertTrue(badge_text_problems("Call +32 470 12 34 56", 40))
        self.assertEqual(normalize_code("abcde-fghjk"), "ABCDEFGHJK")
        self.assertEqual(normalize_code("o1l1i-00000"), "01111" + "00000")
        self.assertIsNone(normalize_code("ABCDE-FGHJU"))

    def test_an_edit_pauses_every_holding_until_its_holder_confirms(self):
        book = self.book()
        number, _, code = self.issued(book)
        book.accept(code, "h1", NOW)
        book.tick(NOW)
        self.assertEqual(len(book.held_by("h1")), 1)
        book.edit("iss", number, NOW, name="Kiln club alumni")
        self.assertEqual(len(book.held_by("h1")), 1)  # counts until the daily update
        book.daily("2026-11-18T05:00:00Z")
        self.assertEqual(book.held_by("h1"), [])
        self.assertEqual(book.holdings_of("h1")[0]["state"], "paused")
        book.confirm(number, "h1")
        self.assertEqual(book.held_by("h1"), [])  # from the next tick
        book.tick(NOW)
        self.assertEqual(book.held_by("h1"), [(number, "2026-11-17")])  # its first day stands
        book.edit("iss", number, "2026-11-18T05:00:00Z", description="Members.")
        book.edit("iss", number, "2026-11-18T05:00:00Z", description="Members, past and present.")
        with self.assertRaisesRegex(BadgeError, "3 times a month"):
            book.edit("iss", number, NOW, description="Anyone.")

    def test_each_removal_waits_for_its_batch(self):
        book = self.book()
        number, iid, code = self.issued(book)
        n2, iid2, code2 = self.issued(book)
        for who in ("h1", "h2"):
            book.accept(code, who, NOW)
        book.accept(code2, "h3", NOW)
        self.assertEqual(book.held_by("h1"), [])  # accepted: from the next tick
        book.tick(NOW)
        book.leave(number, "h1")
        self.assertEqual(len(book.held_by("h1")), 1)  # leaving: until the next tick
        book.tick(NOW)
        self.assertEqual(book.held_by("h1"), [])
        book.remove_by_invite("iss", number, iid, NOW)
        book.tick(NOW)
        self.assertEqual(len(book.held_by("h2")), 1)  # an issuer's removal: at the daily update
        book.end("iss", n2, NOW)
        book.tick(NOW)
        self.assertEqual(len(book.held_by("h3")), 1)
        book.daily("2026-11-18T05:00:00Z")
        self.assertEqual((book.held_by("h2"), book.held_by("h3")), ([], []))
        self.assertEqual({b["number"]: b["status"] for b in book.badges_of("iss")}[n2], "ended")
        with self.assertRaisesRegex(BadgeError, "doesn't work"):
            book.preview(code2, "h9", NOW)

    def test_a_revoke_applies_at_once_and_an_issuers_deletion_keeps_numbers(self):
        book = self.book()
        number, _, code = self.issued(book)
        book.accept(code, "h1", NOW)
        book.tick(NOW)
        self.assertTrue(book.revoke(number, NOW))
        self.assertEqual(book.held_by("h1"), [])
        self.assertFalse(book.revoke(number, NOW))
        n2, _, c2 = self.issued(book)
        book.accept(c2, "h1", NOW)
        self.assertEqual(book.end_all_of("iss", NOW), 2)
        rows = book._rows("SELECT * FROM badges")
        self.assertEqual({r["number"] for r in rows}, {number, n2})  # numbers stay taken
        self.assertTrue(all(r["issuer_key"] is None and r["name"] == "" for r in rows if r["number"] == n2))
        self.assertEqual(book._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"], 0)
        _, _, c3 = self.issued(book, issuer="iss2")
        book.accept(c3, "h1", NOW)
        self.assertEqual(book.forget_holder("h1"), 1)

    def test_badges_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "belong.db")
            store = AccountStore(path)
            book = BadgeBook(store, KEY)
            number, _, code = self.issued(book)
            book.accept(code, "h1", NOW)
            book.tick(NOW)
            store.close()
            again = BadgeBook(AccountStore(path), KEY)
            self.assertEqual(again.held_by("h1"), [(number, "2026-11-17")])
            self.assertEqual(again.badges_of("iss")[0]["name"], "Kiln club")
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
            again.store.close()


class Matching(unittest.TestCase):
    def test_holders_only_meets_only_holders_both_ways(self):
        w, board = world()
        for matcher in (OfflineMatcher(), LLMMatcher(judge=None)):
            got = pairs(matcher.match(board, focus={"a", "b", "c"}))
            self.assertIn(frozenset(("a", "b")), got)
            self.assertNotIn(frozenset(("a", "c")), got)  # c holds no badge
            self.assertIn(frozenset(("b", "c")), got)  # b's listing asks for nothing
        self.assertIsNotNone(w.exit_introduction(P("a", "b"), board))
        for p in (P("a", "c"), P("c", "a"), P("a", "c", a_intent_met=False, close="a")):
            self.assertIsNone(w.exit_introduction(p, board))
            self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("holders_only_met", "fail"))
        self.assertIsNone(w.exit_followup(FollowUp("c", "also_offer", about="a"), board))
        self.assertEqual(w.receipts[-1].check, "holders_only_met")

    def test_an_ex_holders_listing_matches_no_one(self):
        w, board = world()
        w.held_changed([holder("a")], board)  # a no longer holds T: their listing still asks for it
        self.assertNotIn(frozenset(("a", "b")), pairs(OfflineMatcher().match(board, focus={"a"})))
        self.assertIsNone(w.exit_introduction(P("a", "b"), board))

    def test_holders_only_waits_for_a_crowd_that_could_meet(self):
        for crowd, since, city, ok in ((K_CROWD, SETTLED, "Ghent", True), (K_CROWD - 1, SETTLED, "Ghent", False),
                                       (K_CROWD, FRESH, "Ghent", False), (K_CROWD, SETTLED, "Namur", False)):
            w, board = world(crowd=crowd, crowd_since=since, crowd_city=city)
            got = w.exit_introduction(P("a", "b"), board)
            self.assertEqual(got is not None, ok, (crowd, since, city))
            if not ok:
                self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("holders_only_met", "fail"))
        # The crowd never counts the two being paired: b settled and in the crowd's place doesn't make 19 enough.
        w, board = world(crowd=K_CROWD - 1)
        self.assertIsNone(w.exit_introduction(P("a", "b"), board))

    def test_requiring_a_badge_needs_holding_it(self):
        w, board = world()
        refused = w.admit(person("c"), replace(board.listing("c"), version=2, holders_only=T), board)
        self.assertFalse(refused.accepted)
        self.assertIn("don't hold the badge", "; ".join(refused.problems))
        self.assertFalse(w.admit(person("c"), replace(board.listing("c"), version=2, holders_only="not-a-token"),
                                 board).accepted)
        # An unchanged requirement a person no longer holds never blocks another edit.
        w.held_changed([holder("a")], board)
        self.assertTrue(w.admit(holder("a"), replace(board.listing("a"), version=2, notify_close=False),
                                board).accepted)
        # Turning holders only on narrows (the daily limit never holds it back); any other change of it doesn't.
        live = board.listing("b")
        on = replace(live, version=live.version + 1, holders_only=T)
        self.assertTrue(only_turns_off(on, board, "b"))
        self.assertTrue(w.admit(holder("b", (T, SETTLED)), on, board).accepted)
        self.assertFalse(only_turns_off(replace(board.listing("b"), version=9, holders_only=""), board, "b"))
        self.assertFalse(only_turns_off(replace(board.listing("b"), version=9, holders_only=U), board, "b"))

    def test_a_lost_badge_blocks_the_yes_and_changes_no_view(self):
        w, board = world()
        intro = w.exit_introduction(P("a", "b"), board)
        self.assertEqual(intro.held_pair, (T,))
        self.assertNotIn("held_pair", intro.to_dict())
        self.assertNotIn(T, repr(intro.to_dict()))
        w.held_changed([holder("b")], board)  # b's badge was removed
        again = w.refresh_introduction(intro.intro_id, ["city", "seeking", "offering"], board)
        self.assertEqual((again.a_view, again.b_view, again.held_pair), (intro.a_view, intro.b_view, (T,)))
        start = len(w.receipts)
        w.record_decision(intro.intro_id, "a", True, board)
        w.record_decision(intro.intro_id, "b", True, board)
        self.assertFalse(w.is_connected(intro.intro_id))
        blocked = [(r.check, r.result) for r in w.receipts[start:]]
        w2, board2 = world()
        intro2 = w2.exit_introduction(P("a", "b"), board2)
        start = len(w2.receipts)
        w2.record_decision(intro2.intro_id, "a", True, board2)
        w2.record_decision(intro2.intro_id, "b", True, board2)
        self.assertTrue(w2.is_connected(intro2.intro_id))
        self.assertEqual([(r.check, r.result) for r in w2.receipts[start:]], blocked)  # the log reads the same

    def test_narrowing_later_tells_nothing_about_a_match(self):
        w, board = world(a_only="")
        intro = w.exit_introduction(P("a", "c"), board)  # c holds no badge; nothing asked for one
        self.assertEqual(intro.held_pair, ())
        assert w.admit(holder("a", (T, SETTLED)), replace(board.listing("a"), version=2, holders_only=T), board).accepted
        again = w.refresh_introduction(intro.intro_id, ["city", "seeking", "offering"], board)
        self.assertEqual((again.a_view, again.b_view, again.held_pair), (intro.a_view, intro.b_view, ()))
        w.record_decision(intro.intro_id, "a", True, board)
        w.record_decision(intro.intro_id, "c", True, board)
        self.assertTrue(w.is_connected(intro.intro_id))  # a requirement added later applies to new pairs only

    def test_a_close_match_isnt_passed_on_after_a_badge_is_lost(self):
        w, board = world()
        intro = w.exit_introduction(P("b", "a", a_intent_met=False, close="b"), board)
        self.assertIsNotNone(intro)
        w.held_changed([holder("a")], board)
        self.assertFalse(w.record_decision(intro.intro_id, "b", True, board))

    def test_one_receipt_per_batch_even_when_nothing_changed(self):
        w, board = world()
        for batch in ([], [holder("b")], [holder("c", (U, NOW[:10])), holder("nobody", (U, NOW[:10]))]):
            start = len(w.receipts)
            w.held_changed(batch, board)
            self.assertEqual([r.check for r in w.receipts[start:]], ["held_changed"])
        # Only a person's badges change: anything else on their record is refused.
        self.assertEqual(w.held_changed([replace(holder("c"), verified=False)], board), [])
        self.assertEqual(w.held_changed([holder("c", ("bad", NOW[:10]))], board), [])

    def test_holders_only_listings_feed_no_demand_and_no_shared_list(self):
        w = Warden(Clock("2026-11-01T09:00:00"), key=b"test-key")
        board = Marketboard()
        for i in range(K_CROWD):
            only = T if i == 0 else ""
            assert w.admit(holder(f"q{i}", (T, SETTLED)), studio(f"q{i}", "Sam", only=only), board,
                           history=True).accepted
        self.assertEqual(w.demand(board).wanted(), [])  # 19 without the holders-only listing: not K
        self.assertNotIn("a studio partner", repr(w.details_in_use(board).to_dict()))
        w2 = Warden(Clock("2026-11-01T09:00:00"), key=b"test-key")
        board2 = Marketboard()
        for i in range(K_CROWD):
            assert w2.admit(holder(f"q{i}", (T, SETTLED)), studio(f"q{i}", "Sam"), board2, history=True).accepted
        self.assertEqual(len(w2.demand(board2).wanted()), 1)  # the control: K listings that ask for nothing

    def test_no_badge_token_can_ride_in_a_request_to_the_matchmaker_ai(self):
        _, board = world()
        watched = _Watched(board)
        self.assertIn(T, watched.ids)


class Audit(unittest.TestCase):
    def report(self, board, intros=(), **kw):
        return leak_report(board, list(intros), [], [], [], [], set(), {}, K_CROWD, 15, **kw)

    def test_the_audit_finds_a_non_holder_paired_and_passes_an_honest_match(self):
        w, board = world()
        honest = w.exit_introduction(P("a", "b"), board)
        self.assertTrue(self.report(board, [honest.to_dict()], held_pairs={honest.intro_id: [T]})["ok"])
        forged = {**honest.to_dict(), "person_b": "c"}
        found = self.report(board, [forged])["findings"]
        self.assertIn("A15", {f["audit"] for f in found})
        wrong_pair = self.report(board, [honest.to_dict()], held_pairs={honest.intro_id: []})
        self.assertIn("A15", {f["audit"] for f in wrong_pair["findings"]})

    def test_the_audit_finds_a_badge_token_in_anything_sent_or_logged(self):
        _, board = world()
        self.assertTrue(self.report(board, presenter=[{"text": "nothing here"}])["ok"])
        got = self.report(board, presenter=[{"text": f"the badge {T}"}])
        self.assertIn("A15", {f["audit"] for f in got["findings"]})

    def test_the_audit_compares_the_board_with_the_store(self):
        s = DemoSession(seed=3, agent=None, people=30, matchmaker="rules")
        s.run_inline = True
        s.verify("A", "Ana", 30, "woman")
        Phones.listed(None, s, "A", "Ana")
        number = s.badges.create("s|issuer", "Kiln club", "Members.", "Kiln Club Ltd", s._real_now())
        _, code = s.badges.invite_new("s|issuer", number, "Spring", s._real_now())
        s.badge_accept("A", code)
        self.assertTrue(s._leak_report()["ok"])  # accepted, not counted yet: the board and the store agree
        s.badge_batches(force=True)
        self.assertEqual(s.slots["A"].person.held_tokens(), {s._token_of(number)})
        self.assertTrue(s._leak_report()["ok"])
        s.badges.tick(s._real_now())  # a batch the board never got (no Warden, no receipt)
        s.badges.leave(number, "s|demoA")
        s.badges.tick(s._real_now())
        report = s._leak_report()
        self.assertIn("A15", {f["audit"] for f in report["findings"]}, report)


class Phones(unittest.TestCase):
    def session(self, store=None, key=None):
        s = DemoSession(seed=3, agent=None, people=30, matchmaker="rules", store=store, account_key=key)
        s.run_inline = True
        return s

    def issued(self, s):
        number = s.badges.create("s|issuer", "Kiln club", "Members.", "Kiln Club Ltd", s._real_now())
        _, code = s.badges.invite_new("s|issuer", number, "Spring", s._real_now())
        return number, code

    def listed(self, s, slot, name):
        lid = s.new_listing(slot)
        fields = {"first_name": name, "country": "Belgium", "city": "Ghent", "age_band": "30-34", "kind": "other",
                  "seeking": "a kiln partner", "offering": "a kiln partner"}
        s.submit(slot, {"intent_text": "Sharing a kiln on weekday evenings.", "exactness": 0.6,
                        "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]}, lid)
        return lid

    def test_holders_only_on_a_listing_needs_a_badge_that_counts(self):
        s = self.session()
        s.verify("A", "Ana", 30, "woman")
        lid = self.listed(s, "A", "Ana")
        number, code = self.issued(s)
        with self.assertRaisesRegex(DemoError, "don't hold"):
            s.set_prefs("A", lid, {"holders_only": number})
        s.badge_accept("A", code)
        with self.assertRaisesRegex(DemoError, "don't hold"):
            s.set_prefs("A", lid, {"holders_only": number})  # accepted, but not counted until the next batch
        start = len(s.warden.receipts)
        s.badge_batches(force=True)
        self.assertEqual([r.check for r in s.warden.receipts[start:]], ["held_changed"])
        self.assertIn("held_changed", [r["check"] for r in s.phone_state("A")["receipts"]])
        s.set_prefs("A", lid, {"holders_only": number})
        self.assertEqual(s.board.listing(lid).holders_only, s._token_of(number))
        self.assertNotIn(s._token_of(number), repr(s.phone_state("A")))
        self.assertNotIn(s._token_of(number), repr(s.presenter_view()))
        s.badge_leave("A", number)
        self.assertEqual(len(s.slots["A"].person.held), 1)  # until the next batch
        s.badge_batches(force=True)
        self.assertEqual(s.slots["A"].person.held, ())
        self.assertEqual(s.board.person(lid).held, ())
        self.assertTrue(s._leak_report()["ok"])

    def test_a_refusal_for_holders_only_reaches_no_phone(self):
        r = [{"check": "proposal_mutual", "result": "pass"}, {"check": "holders_only_met", "result": "fail"}]
        self.assertEqual(DemoSession._for_phone(r), [])
        self.assertEqual(DemoSession._for_phone(r[:1]), r[:1])

    def test_a_revoke_and_an_issuers_deletion_reach_the_board_at_once(self):
        s = self.session()
        s.verify("A", "Ana", 30, "woman")
        s.verify("B", "Bo", 30, "man")
        self.listed(s, "A", "Ana")
        number, code = self.issued(s)
        s.badge_accept("A", code)
        s.badge_batches(force=True)
        self.assertTrue(s.slots["A"].person.held)
        self.assertTrue(s.revoke_badge(number))
        self.assertEqual(s.slots["A"].person.held, ())
        # B issues a badge A holds; B deletes their account: A keeps theirs, the badge ends at once.
        n2 = s.badges.create("s|demoB", "Glaze circle", "Members.", "Glaze Circle", s._real_now())
        _, c2 = s.badges.invite_new("s|demoB", n2, "Spring", s._real_now())
        s.badge_accept("A", c2)
        s.badge_batches(force=True)
        self.assertTrue(s.slots["A"].person.held)
        s.delete_account("B")
        self.assertEqual(s.slots["A"].person.held, ())
        self.assertIn("A", s.slots)
        self.assertTrue(s._leak_report()["ok"])

    def test_deleting_a_holders_account_forgets_its_holdings(self):
        s = self.session()
        s.verify("A", "Ana", 30, "woman")
        number, code = self.issued(s)
        s.badge_accept("A", code)
        s.badge_batches(force=True)
        s.delete_account("A")
        self.assertEqual(s.badges._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"], 0)

    def test_a_kept_accounts_badges_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "belong.db")
            s = self.session(AccountStore(path), KEY)
            from belong.demo import _Slot
            slot = s.new_slot_id()
            s.slots[slot] = _Slot(slot)
            s.verify(slot, "Ana", 30, "woman")
            account = s.account_of[slot]
            number, code = self.issued(s)
            s.badge_accept(slot, code)
            s.badge_batches(force=True)
            s.store.new_session(account, s._real_now())  # someone can sign back in, so the restart keeps it
            s.store.close()
            again = self.session(AccountStore(path), KEY)
            seated = again.seat(account)
            self.assertEqual(again.slots[seated].person.held_tokens(), {again._token_of(number)})
            self.assertEqual(again.badges_of(seated)[0]["number"], number)
            again.store.close()

    def test_an_account_nobody_can_sign_back_into_leaves_no_holding(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "belong.db")
            s = self.session(AccountStore(path), KEY)
            from belong.demo import _Slot
            slot = s.new_slot_id()
            s.slots[slot] = _Slot(slot)
            s.verify(slot, "Ana", 30, "woman")
            number, code = self.issued(s)
            s.badge_accept(slot, code)
            s.store.close()
            again = self.session(AccountStore(path), KEY)  # the restart's purge deletes it, by Delete account's path
            self.assertEqual(again.badges._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"], 0)
            again.store.close()


class AdminBadges(unittest.TestCase):
    """/api/admin/badges: the presenter's alone (never a single-phone page), counts only, and Belong's revoke."""

    def setUp(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        from belong import server
        self.server, self.json, self.urllib = server, json, (urllib.request, urllib.error)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, path, body=None):
        request, error = self.urllib
        data = None if body is None else self.json.dumps(body).encode()
        try:
            with request.urlopen(request.Request(self.base + path, data=data)) as r:
                return r.status, self.json.loads(r.read())
        except error.HTTPError as e:
            with e:
                return e.code, self.json.loads(e.read())

    def test_counts_find_and_revoke(self):
        s = self.server.SESSION
        with s.lock:
            number = s.badges.create("s|issuer", "Kiln club", "Members.", "Kiln Club Ltd", s._real_now())
        status, got = self.call("/api/admin/badges")
        self.assertEqual((status, set(got)), (200, {"badges"}))
        self.assertEqual(set(got["badges"]), {"live", "ended", "revoked", "holdings"})
        self.assertEqual(self.call("/api/admin/badges?phone=A")[0], 403)
        self.assertEqual(self.call("/api/admin/badges?phone=A", {"revoke": number, "confirm": True})[0], 403)
        self.assertEqual(self.call("/api/admin/badges", {"find": number})[1]["found"]["name"], "Kiln club")
        self.assertEqual(self.call("/api/admin/badges", {"revoke": number})[0], 400)  # confirm first
        start = len(s.warden.receipts)
        status, got = self.call("/api/admin/badges", {"revoke": number, "confirm": True})
        self.assertEqual((status, got["revoked"]), (200, True))
        self.assertIn("admin_badge_revoked", [r.check for r in s.warden.receipts[start:]])
        self.assertNotIn(str(number), repr([r.to_dict() for r in s.warden.receipts[start:]]))
        self.assertIsNone(self.call("/api/admin/badges", {"find": number})[1]["found"])


if __name__ == "__main__":
    unittest.main()
