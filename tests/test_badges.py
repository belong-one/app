"""Private badges and holders only (belong/badges.py, accounts._SCHEMA, matcher.held_ok, hybrid._hard,
Warden.holders_only_met / held_crowd / held_required_problem / held_changed, leaks A15, DemoSession's badge methods;
SPEC §2 "Badges", §5 holders only; TRUST.md #84-#97)."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from belong import badges as badges_module
from belong.accounts import AccountStore
from belong.badges import BadgeBook, BadgeError, badge_text_problems, floor_count, normalize_code, token
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.matching.contract import FollowUp, Proposal
from belong.matching.marketboard import Marketboard
from tests.helpers import ai_matcher
from belong.schema import K_CROWD, SHOWN, Listing
from belong.warden import Clock, Warden, _Watched, could_pair, held_crowd, only_turns_off
from belong import server
from belong import demo as server_demo
from tests.helpers import detail, fld, person
from tests.test_signin import Served
from tests.helpers import born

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

    def test_an_invites_memo_is_optional(self):
        book = self.book()
        number, _, _ = self.issued(book)
        book.invite_new("iss", number, "", NOW)
        book.invite_new("iss", number, None, NOW)
        labels = [r["label"] for r in book._rows("SELECT label FROM badge_invites WHERE badge=? ORDER BY rowid", (number,))]
        self.assertEqual(labels, ["First invites", "Invite 2", "Invite 3"])
        with self.assertRaises(badges_module.BadgeError):
            book.invite_new("iss", number, "call 07700 900123", NOW)  # a memo given is still checked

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
        for matcher in (ai_matcher(), ai_matcher(embedder=None)):
            got = pairs(matcher.match(board, focus={"a", "b", "c"}))
            self.assertIn(frozenset(("a", "b")), got)
            self.assertNotIn(frozenset(("a", "c")), got)  # c holds no badge
            self.assertIn(frozenset(("b", "c")), got)  # b's listing asks for nothing
        self.assertIsNotNone(w.exit_introduction(P("a", "b"), board, board.changes))
        for p in (P("a", "c"), P("c", "a"), P("a", "c", a_intent_met=False, close="a")):
            self.assertIsNone(w.exit_introduction(p, board, board.changes))
            self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("holders_only_met", "fail"))
        self.assertIsNone(w.exit_followup(FollowUp("c", "also_offer", about="a"), board, board.changes))
        self.assertEqual(w.receipts[-1].check, "holders_only_met")

    def test_an_ex_holders_listing_matches_no_one(self):
        w, board = world()
        w.held_changed([holder("a")], board)  # a no longer holds T: their listing still asks for it
        self.assertNotIn(frozenset(("a", "b")), pairs(ai_matcher().match(board, focus={"a"})))
        self.assertIsNone(w.exit_introduction(P("a", "b"), board, board.changes))

    def test_holders_only_waits_for_a_crowd_that_could_meet(self):
        for crowd, since, city, ok in ((K_CROWD, SETTLED, "Ghent", True), (K_CROWD - 1, SETTLED, "Ghent", False),
                                       (K_CROWD, FRESH, "Ghent", False), (K_CROWD, SETTLED, "Namur", False)):
            w, board = world(crowd=crowd, crowd_since=since, crowd_city=city)
            got = w.exit_introduction(P("a", "b"), board, board.changes)
            self.assertEqual(got is not None, ok, (crowd, since, city))
            if not ok:
                self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("holders_only_met", "fail"))
        # The crowd never counts the two being paired: b settled and in the crowd's place doesn't make 19 enough.
        w, board = world(crowd=K_CROWD - 1)
        self.assertIsNone(w.exit_introduction(P("a", "b"), board, board.changes))

    def test_the_crowd_counts_only_holders_matching_could_pair_with(self):
        # TRUST.md #90: the floor counts holders matching could pair with the listing on every fixed rule (place,
        # verified people only, its shown wishes, dating's who and ages), never just everyone in town.
        def date(pid, gender, wants, ages="25-45", only="", band="30-34"):
            fields = [fld("first_name", "Sam", SHOWN), fld("kind", "dating", SHOWN), fld("city", "Ghent", SHOWN),
                      fld("country", "Belgium", SHOWN), fld("age_band", band, SHOWN), fld("gender", gender, SHOWN),
                      fld("wants_gender", (wants,), SHOWN)]
            if ages:
                fields.append(fld("wants_age", ages, SHOWN))
            return Listing(pid, "Looking for someone to date.", 0.5, tuple(fields), "2026-10-12T09:00:00Z",
                           holders_only=only)

        def floor(a, crowd, a_person=None, crowd_person=None):
            board = Marketboard()
            board.put(a_person or holder("a", (T, SETTLED)), a)
            board.put(holder("t", (T, SETTLED)), date("t", "woman", "man"))
            for i, l in enumerate(crowd):
                board.put(crowd_person(f"h{i}") if crowd_person else holder(f"h{i}", (T, SETTLED)),
                          replace(l, person_id=f"h{i}"))
            return held_crowd(board.listing("a"), ("a", "t"), board, NOW, K_CROWD)
        a = date("a", "man", "woman", only=T)
        self.assertTrue(floor(a, [date("x", "woman", "man")] * K_CROWD))
        self.assertFalse(floor(a, [date("x", "man", "man")] * K_CROWD))  # none of them wants a man or is a woman
        self.assertFalse(floor(a, [date("x", "woman", "man", band="50+")] * K_CROWD))  # outside the ages a wants
        self.assertFalse(floor(a, [date("x", "woman", "man", ages="18-24")] * K_CROWD))  # a is outside theirs
        self.assertFalse(floor(date("a", "man", "woman", ages="", only=T), [date("x", "woman", "man")] * K_CROWD))
        # Verified people only, both ways.
        unverified = lambda pid: replace(holder(pid, (T, SETTLED)), verified=False, door="sms")  # noqa: E731
        strict = replace(a, verified_only=True)
        self.assertTrue(floor(strict, [date("x", "woman", "man")] * K_CROWD))
        self.assertFalse(floor(strict, [date("x", "woman", "man")] * K_CROWD, crowd_person=unverified))
        # A wish the listing shows, met by the target alone.
        wishing = replace(studio("a", "Ana", only=T), fields=studio("a", "Ana").fields + (
            detail("glaze", "celadon", about="them"),))
        plain = studio("x", "Sam")
        ha, hx = holder("a", (T, SETTLED)), holder("x", (T, SETTLED))  # both hold T: holders only is met both ways
        self.assertTrue(could_pair(studio("a", "Ana", only=T), ha, plain, hx))
        self.assertFalse(could_pair(studio("a", "Ana", only=T), person("a"), plain, person("x")))  # neither holds it
        self.assertFalse(could_pair(wishing, ha, plain, hx))
        has_it = replace(plain, fields=plain.fields + (detail("glaze", "celadon"),))
        self.assertTrue(could_pair(wishing, ha, has_it, hx))
        # And the audit's own copy agrees: an introduction past a crowd that couldn't pair is reported (A15).
        w, board = world()
        honest = w.exit_introduction(P("a", "b"), board, board.changes)
        self.assertTrue(leak_report(board, [honest.to_dict()], [], [], [], set(), K_CROWD, 15,
                                    held_pairs={honest.intro_id: [T]})["ok"])
        def unpairable():
            w2, board2 = Warden(Clock(), key=b"test-key"), Marketboard()
            w2.admit(holder("a", (T, SETTLED)), replace(studio("a", "Ana", only=T), verified_only=True), board2)
            w2.admit(holder("b", (T, SETTLED)), studio("b", "Bo"), board2)
            for i in range(K_CROWD):
                w2.admit(replace(holder(f"h{i}", (T, SETTLED)), verified=False, door="sms"), studio(f"h{i}", "Sam"), board2,
                         history=True)
            return w2, board2
        w2, board2 = unpairable()
        self.assertIsNone(w2.exit_introduction(P("a", "b"), board2, board2.changes))
        w2, board2 = unpairable()
        with mock.patch("belong.warden.could_pair", lambda x, xp, y, yp: True):
            forced = w2.exit_introduction(P("a", "b"), board2, board2.changes)
        self.assertIsNotNone(forced)
        report = leak_report(board2, [forced.to_dict()], [], [], [], set(), K_CROWD, 15,
                             held_pairs={forced.intro_id: [T]})
        self.assertIn("A15", {f["audit"] for f in report["findings"]}, report)

    def test_the_crowd_never_counts_holders_whose_own_badge_requirement_rules_the_listing_out(self):
        """K_CROWD settled holders of T, each of whose listings asks for a second badge U that "a" doesn't hold: none of
        them could ever be paired with "a", so they never make up its floor, at the Warden or in the audit (A15)."""
        def mixed():
            w2, board2 = Warden(Clock(), key=b"test-key"), Marketboard()
            assert w2.admit(holder("a", (T, SETTLED)), studio("a", "Ana", only=T), board2).accepted
            assert w2.admit(holder("b", (T, SETTLED)), studio("b", "Bo"), board2).accepted
            for i in range(K_CROWD):
                assert w2.admit(holder(f"h{i}", (T, SETTLED), (U, SETTLED)), studio(f"h{i}", "Sam", only=U), board2,
                                history=True).accepted
            return w2, board2
        w2, board2 = mixed()
        self.assertFalse(could_pair(board2.listing("a"), board2.person("a"), board2.listing("h0"), board2.person("h0")))
        self.assertIsNone(w2.exit_introduction(P("a", "b"), board2, board2.changes))
        self.assertEqual((w2.receipts[-1].check, w2.receipts[-1].result), ("holders_only_met", "fail"))
        w2, board2 = mixed()
        with mock.patch("belong.warden.held_crowd", lambda *a: True):
            forced = w2.exit_introduction(P("a", "b"), board2, board2.changes)
        self.assertIsNotNone(forced)
        report = leak_report(board2, [forced.to_dict()], [], [], [], set(), K_CROWD, 15,
                             held_pairs={forced.intro_id: [T]})
        self.assertIn("A15", {f["audit"] for f in report["findings"]}, report)

    def test_the_audit_of_a_question_behind_a_holders_only_listing_reads_its_owner_and_crowd_too(self):
        """A main agent's question backed by a holders-only listing (A15): the one asked held its badge, and so did the
        listing's own person, with the settled crowd behind it, at the change it was asked at, as for a card."""
        def found(w, board):
            ask = {"person_id": "b", "backing": [["a", board.listing("a").version]], "asked_at": board.changes}
            report = leak_report(board, [], [], [], [], set(), K_CROWD, 15, asks=[ask])
            return [f["detail"] for f in report["findings"] if f["audit"] == "A15" and "behind it" in f["detail"]]
        self.assertEqual(found(*world()), [])
        self.assertTrue(found(*world(crowd=K_CROWD - 1)))  # too few other settled holders
        w, board = world()
        w.held_changed([holder("a")], board)  # the listing's own person no longer holds its badge
        self.assertTrue(found(w, board))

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
        intro = w.exit_introduction(P("a", "b"), board, board.changes)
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
        intro2 = w2.exit_introduction(P("a", "b"), board2, board2.changes)
        start = len(w2.receipts)
        w2.record_decision(intro2.intro_id, "a", True, board2)
        w2.record_decision(intro2.intro_id, "b", True, board2)
        self.assertTrue(w2.is_connected(intro2.intro_id))
        self.assertEqual([(r.check, r.result) for r in w2.receipts[start:]], blocked)  # the log reads the same

    def test_narrowing_later_tells_nothing_about_a_match(self):
        w, board = world(a_only="")
        intro = w.exit_introduction(P("a", "c"), board, board.changes)  # c holds no badge; nothing asked for one
        self.assertEqual(intro.held_pair, ())
        assert w.admit(holder("a", (T, SETTLED)), replace(board.listing("a"), version=2, holders_only=T), board).accepted
        again = w.refresh_introduction(intro.intro_id, ["city", "seeking", "offering"], board)
        self.assertEqual((again.a_view, again.b_view, again.held_pair), (intro.a_view, intro.b_view, ()))
        w.record_decision(intro.intro_id, "a", True, board)
        w.record_decision(intro.intro_id, "c", True, board)
        self.assertTrue(w.is_connected(intro.intro_id))  # a requirement added later applies to new pairs only

    def test_a_close_match_isnt_passed_on_after_a_badge_is_lost(self):
        w, board = world()
        intro = w.exit_introduction(P("b", "a", a_intent_met=False, close="b"), board, board.changes)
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
    def report(self, board, intros=(), connections=frozenset(), **kw):
        return leak_report(board, list(intros), [], [], [], set(connections), K_CROWD, 15, **kw)

    def test_the_audit_finds_a_non_holder_paired_and_passes_an_honest_match(self):
        w, board = world()
        honest = w.exit_introduction(P("a", "b"), board, board.changes)
        self.assertTrue(self.report(board, [honest.to_dict()], held_pairs={honest.intro_id: [T]})["ok"])
        forged = {**honest.to_dict(), "person_b": "c"}
        found = self.report(board, [forged])["findings"]
        self.assertIn("A15", {f["audit"] for f in found})
        wrong_pair = self.report(board, [honest.to_dict()], held_pairs={honest.intro_id: []})
        self.assertIn("A15", {f["audit"] for f in wrong_pair["findings"]})

    def test_the_audit_checks_holding_at_the_yes(self):
        # TRUST.md #92: a connection through holders only needs both people to hold its badges at the later yes (A15).
        w, board = world()
        intro = w.exit_introduction(P("a", "b"), board, board.changes)
        before = board.changes
        w.held_changed([holder("b")], board)
        pair = {frozenset(("a", "b"))}
        ok = lambda when: self.report(board, [intro.to_dict()], connections=pair,  # noqa: E731
                                      held_pairs={intro.intro_id: [T]}, yes_at={intro.intro_id: when})
        self.assertTrue(ok({"a": before, "b": before})["ok"])
        for when in ({"a": before, "b": board.changes}, {"a": before}):
            self.assertIn("A15", {f["audit"] for f in ok(when)["findings"]}, when)

    def test_the_audit_finds_a_badge_token_in_anything_sent_or_logged(self):
        _, board = world()
        self.assertTrue(self.report(board, presenter=[{"text": "nothing here"}])["ok"])
        got = self.report(board, presenter=[{"text": f"the badge {T}"}])
        self.assertIn("A15", {f["audit"] for f in got["findings"]})

    def test_the_audit_compares_the_board_with_the_store(self):
        s = DemoSession(seed=3, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Ana", born(30), "woman")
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
        s = DemoSession(seed=3, agent=None, people=30, store=store, account_key=key)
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
        s.verify("A", "Ana", born(30), "woman")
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

    def test_a_yes_the_warden_didnt_count_reads_as_waiting_everywhere(self):
        # TRUST.md #92: losing a badge changes nothing anyone sees. A yes the Warden didn't count reads on both phones,
        # in Found and in mail exactly like a yes still waiting for the other person, never as connected.
        from tests.test_channel import confirmed

        def run(lose: bool, answers=("A", "B")):
            s = self.session()
            s.warden.k_crowd = 0  # this is about the yes, not the holder floor
            s.verify("A", "Ana", born(30), "woman")
            s.verify("B", "Bo", born(30), "man")
            for slot, address in (("A", "ana@example.com"), ("B", "bo@example.com")):
                confirmed(s, slot, address)
                s.set_channel_prefs(slot, {"updates": True})
            la, lb = self.listed(s, "A", "Ana"), self.listed(s, "B", "Bo")
            number, code = self.issued(s)
            _, more = s.badges.invite_new("s|issuer", number, "More", s._real_now())
            s.badge_accept("A", code)
            s.badge_accept("B", more)
            s.badge_batches(force=True)
            s.set_prefs("A", la, {"holders_only": number})
            s.held_back.clear()
            s._deliver(Proposal(la, lb, True, True, 1.0, 1.0, 0.1, ("city",), ()), s.board.changes)
            iid = next(i for i, x in s.intros.items() if {x.person_a, x.person_b} == {la, lb})
            self.assertTrue(s.intros[iid].held_pair)
            if lose:
                s.badge_leave("B", number)
                s.badge_batches(force=True)
            for slot in answers:
                s.decide(slot, iid, True)
            seen = {}
            for slot, lid in (("A", la), ("B", lb)):
                mine = next(x for x in s.phone_state(slot)["listings"] if x["id"] == lid)
                item = next(i for i in mine["intros"] if i["intro_id"] == iid)
                seen[slot] = {k: v for k, v in item.items() if k != "held"}  # B's own holding differs, A's doesn't
            kinds = [m["kind"] for m in s.channel.sent]
            return s, iid, seen, kinds

        s, iid, seen, kinds = run(False)
        self.assertEqual({v["status"] for v in seen.values()}, {"connected"})  # the control: both still hold
        self.assertIn("connected", kinds)
        s, iid, seen, kinds = run(True)
        self.assertFalse(s.warden.is_connected(iid))
        self.assertEqual({v["status"] for v in seen.values()}, {"waiting"})
        self.assertNotIn("connected", kinds)
        self.assertFalse(any("thread" in v for v in seen.values()))
        with self.assertRaisesRegex(DemoError, "both said yes"):
            s.send_message("A", iid, "Hello")
        # What each sees is exactly what they'd see had the other simply not answered yet.
        _, _, a_only, a_kinds = run(True, answers=("A",))
        _, _, b_only, b_kinds = run(True, answers=("B",))
        self.assertEqual(seen["A"], a_only["A"])
        self.assertEqual(seen["B"], b_only["B"])
        self.assertEqual(set(kinds), set(a_kinds) | set(b_kinds))  # and mail sends nothing it wouldn't then

    def test_a_refusal_for_holders_only_reaches_no_phone(self):
        r = [{"check": "proposal_mutual", "result": "pass"}, {"check": "holders_only_met", "result": "fail"}]
        self.assertEqual(DemoSession._for_phone(r), [])
        self.assertEqual(DemoSession._for_phone(r[:1]), r[:1])

    def test_a_revoke_and_an_issuers_deletion_reach_the_board_at_once(self):
        s = self.session()
        s.verify("A", "Ana", born(30), "woman")
        s.verify("B", "Bo", born(30), "man")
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
        s.verify("A", "Ana", born(30), "woman")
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
            s.verify(slot, "Ana", born(30), "woman")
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

    def test_a_notice_reaches_a_holder_who_wasnt_there_when_it_happened(self):
        # Brief item 6: each removal is a notice for the person it concerns, though they were signed out or the server
        # restarted meanwhile; kept under the holding's keyed hash, gone with the account.
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "belong.db")
            s = self.session(AccountStore(path), KEY)
            from belong.demo import _Slot
            slot = s.new_slot_id()
            s.slots[slot] = _Slot(slot)
            s.verify(slot, "Ana", born(30), "woman")
            account = s.account_of[slot]
            number, code = self.issued(s)
            n2 = s.badges.create("s|issuer", "Glaze circle", "Members.", "Glaze Circle", s._real_now())
            iid, c2 = s.badges.invite_new("s|issuer", n2, "Spring", s._real_now(), single_use=True)
            s.badge_accept(slot, code)
            s.badge_accept(slot, c2)
            s.badge_batches(force=True)
            s.store.new_session(account, s._real_now())
            s.store.close()
            again = self.session(AccountStore(path), KEY)  # a restart: nobody seated
            self.assertTrue(again.revoke_badge(number))
            again.badges.remove_by_invite("s|issuer", n2, iid, again._real_now())
            again.run_badge_daily()
            seated = again.seat(account)
            notices = again.phone_state(seated)["badges"]["notices"]
            self.assertEqual(sorted((n["number"], n["text"]) for n in notices),
                             sorted([(number, "No longer held: removed by Belong"),
                                     (n2, "No longer held: removed by its issuer")]))
            self.assertEqual({n["name"] for n in notices}, {"Kiln club", "Glaze circle"})
            again.store.close()
            third = self.session(AccountStore(path), KEY)  # still there after another restart
            self.assertEqual(len(third.phone_state(third.seat(account))["badges"]["notices"]), 2)
            third.delete_kept(account)
            self.assertEqual(third.badges._rows("SELECT COUNT(*) AS n FROM badge_notices")[0]["n"], 0)
            third.store.close()

    def test_a_restart_or_reset_doesnt_run_the_daily_update_again(self):
        # TRUST.md #86: one daily update (and count snapshot) a day, kept with the badges, whatever restarts.
        with tempfile.TemporaryDirectory() as d, mock.patch.object(DemoSession, "_real_now",
                                                                   lambda self: "2026-11-17T10:00:00Z"):
            path = os.path.join(d, "belong.db")
            s = self.session(AccountStore(path), KEY)
            s.badge_batches()
            self.assertEqual(s.badges.last_daily(), "2026-11-17")
            number, code = self.issued(s)
            iid, other = s.badges.invite_new("s|issuer", number, "Autumn", s._real_now(), single_use=True)
            s.badges.accept(other, "x", s._real_now())
            s.badges.tick(s._real_now())
            s.badges.remove_by_invite("s|issuer", number, iid, s._real_now())  # waits for the next daily update
            state = lambda book: book._rows("SELECT state FROM badge_holdings")[0]["state"]  # noqa: E731
            self.assertEqual(state(s.badges), "removing")
            s.reset()
            s.badge_batches()
            self.assertEqual(state(s.badges), "removing")
            s.store.close()
            again = self.session(AccountStore(path), KEY)
            again.badge_batches()
            self.assertEqual(state(again.badges), "removing")
            with mock.patch.object(DemoSession, "_real_now", lambda self: "2026-11-18T04:30:00Z"):
                again.badge_batches()  # the next day's
            self.assertEqual(again.badges._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"], 0)
            again.store.close()

    def test_an_account_nobody_can_sign_back_into_leaves_no_holding(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "belong.db")
            s = self.session(AccountStore(path), KEY)
            from belong.demo import _Slot
            slot = s.new_slot_id()
            s.slots[slot] = _Slot(slot)
            s.verify(slot, "Ana", born(30), "woman")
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
        self.assertEqual((status, set(got)), (200, {"badges", "public"}))  # public badges: tests/test_public_badges.py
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


class ExitsAndAudit(unittest.TestCase):
    """Warden.exit_badge_counts / exit_badge_offer and leaks A16 (TRUST.md #86, #88)."""

    ROW = {"number": 1234567, "name": "Kiln club", "description": "Members.", "issuer_name": "Kiln Club Ltd",
           "status": "live", "ends_on": None, "holders": "Fewer than 5", "counts_day": None,
           "invites": [{"id": "0123456789abcdef", "label": "Spring", "single_use": True, "use_limit": 1,
                        "expires_on": "2027-01-01", "enabled": True, "uses": "Not used yet"}]}
    OFFER = {"number": 1234567, "name": "Kiln club", "issuer_name": "Kiln Club Ltd", "description": "Members."}

    def test_the_dashboard_reply_has_its_shape_and_only_floored_counts(self):
        w = Warden(Clock(), key=b"k")
        self.assertEqual(w.exit_badge_counts({"badges": [self.ROW]}), {"badges": [self.ROW]})
        for bad in ({**self.ROW, "holders": "7"}, {**self.ROW, "holders": "16+"}, {**self.ROW, "holder": "x"},
                    {**self.ROW, "name": f"Kiln {T}"}, {**self.ROW, "description": "a" * 32},
                    {**self.ROW, "invites": [{**self.ROW["invites"][0], "uses": "Fewer than 5"}]},
                    {**self.ROW, "invites": [{**self.ROW["invites"][0], "code": "ABCDE12345"}]}):
            self.assertIsNone(w.exit_badge_counts({"badges": [bad]}), bad)
        self.assertIsNone(w.exit_badge_counts({"badges": [self.ROW], "accounts": []}))
        for good in ("5+", "95+", "100+", "990+", "1000+", "12300+"):
            self.assertIsNotNone(w.exit_badge_counts({"badges": [{**self.ROW, "holders": good}]}), good)
        self.assertEqual(floor_count(7), "5+")  # the store's floors are the ones the Warden lets out

    def test_the_accept_screen_shows_exactly_the_badge(self):
        w = Warden(Clock(), key=b"k")
        self.assertEqual(w.exit_badge_offer(self.OFFER), self.OFFER)
        for bad in ({**self.OFFER, "invite": "x"}, {**self.OFFER, "number": 12}, {**self.OFFER, "name": T}):
            self.assertIsNone(w.exit_badge_offer(bad))

    def test_audit_a16_rebuilds_the_shapes_itself(self):
        ok = leak_report(Marketboard(), [], [], [], [], set(), K_CROWD, 15,
                         badge_replies=[{"kind": "counts", "reply": {"badges": [self.ROW]}},
                                        {"kind": "offer", "reply": self.OFFER}])
        self.assertTrue(ok["ok"], ok["findings"])
        bad = leak_report(Marketboard(), [], [], [], [], set(), K_CROWD, 15,
                          badge_replies=[{"kind": "counts", "reply": {"badges": [{**self.ROW, "holders": "6"}]}},
                                         {"kind": "offer", "reply": {**self.OFFER, "holder": "x"}}])
        self.assertEqual([f["audit"] for f in bad["findings"]].count("A16"), 2, bad["findings"])

    def test_audit_a16_reads_every_field_of_a_row_and_an_invite_by_its_type(self):
        invite = self.ROW["invites"][0]
        for row in ({**self.ROW, "status": "Kiln club's members"}, {**self.ROW, "number": "1234567"},
                    {**self.ROW, "number": True},
                    {**self.ROW, "invites": [{**invite, "id": "Spring members 2027"}]},
                    {**self.ROW, "invites": [{**invite, "enabled": "yes"}]},
                    {**self.ROW, "invites": [{**invite, "single_use": 1, "uses": "7"}]},
                    {**self.ROW, "invites": [{**invite, "use_limit": "ten"}]}):
            bad = leak_report(Marketboard(), [], [], [], [], set(), K_CROWD, 15,
                              badge_replies=[{"kind": "counts", "reply": {"badges": [row]}}])
            self.assertIn("A16", [f["audit"] for f in bad["findings"]], row)


class PhoneOwn(unittest.TestCase):
    """A phone's own badges (DemoSession.badge_preview / _decline / _accept / _leave, _badge_phone): the accept screen
    through the Warden, declining records nothing, notices of badges no longer held, holders only in the listing's
    state (TRUST.md #88, #95)."""

    def session(self):
        s = DemoSession(seed=3, agent=None, people=30)
        s.run_inline = True
        s.verify("A", "Ana", born(30), "woman")
        return s

    def test_the_accept_sheet_names_the_issuer_and_the_limits(self):
        s = self.session()
        number, code = Phones.issued(None, s)
        start, rows = len(s.warden.receipts), s.badges._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"]
        offer = s.badge_preview("A", code)
        self.assertEqual(offer, {"number": number, "name": "Kiln club", "issuer_name": "Kiln Club Ltd",
                                 "description": "Members."})
        self.assertEqual(s.phone_state("A")["badges"]["offer"], offer)
        self.assertIsNone(s.phone_state("B")["badges"]["offer"])
        self.assertEqual(s.badge_replies[-1], {"kind": "offer", "reply": offer})
        page = (Path(__file__).resolve().parent.parent / "belong" / "web" / "demo.html").read_text()
        for line in ("Belong hasn't checked who issued this badge.",
                     "If you match someone through a holders-only listing, you'll both know you hold this badge",
                     "whether an invite it sent was used, but never your account, profile or listings."):
            self.assertIn(line, page)
        self.assertEqual(len(s.warden.receipts), start)  # opening an invite is never recorded
        with self.assertRaisesRegex(DemoError, "doesn't work"):
            s.badge_preview("A", "0000000000")
        self.assertIsNone(s.phone_state("A")["badges"]["offer"])

    def test_declining_records_nothing(self):
        s = self.session()
        number, code = Phones.issued(None, s)
        s.badge_preview("A", code)
        start = len(s.warden.receipts)
        dump = "\n".join(s.badges.store._db.iterdump())
        s.badge_decline("A")
        self.assertIsNone(s.phone_state("A")["badges"]["offer"])
        self.assertEqual(len(s.warden.receipts), start)
        self.assertEqual("\n".join(s.badges.store._db.iterdump()), dump)

    def test_own_badges_their_states_and_notices(self):
        s = self.session()
        number, code = Phones.issued(None, s)
        s.badge_accept("A", code)
        held = s.phone_state("A")["badges"]["held"]
        self.assertEqual([(h["number"], h["state"]) for h in held], [(number, "pending")])
        self.assertEqual(set(held[0]), {"number", "name", "issuer_name", "description", "state"})
        self.assertEqual(s.phone_state("B")["badges"], {"held": [], "offer": None, "notices": [], "can_hold": False,
                                                        "applications": [], "can_apply": False, "can_check": False})
        s.badge_batches(force=True)
        self.assertEqual(s.phone_state("A")["badges"]["held"][0]["state"], "live")
        s.badge_leave("A", number)
        self.assertEqual(s.phone_state("A")["badges"]["held"][0]["state"], "leaving")
        s.badge_batches(force=True)
        b = s.phone_state("A")["badges"]
        self.assertEqual(b["held"], [])
        self.assertEqual([(n["number"], n["text"]) for n in b["notices"]], [(number, "No longer held: you left")])
        # Belong revokes another: the notice says so, and names nobody else.
        n2 = s.badges.create("s|issuer", "Glaze circle", "Members.", "Glaze Circle", s._real_now())
        _, c2 = s.badges.invite_new("s|issuer", n2, "Spring", s._real_now())
        s.badge_accept("A", c2)
        s.badge_batches(force=True)
        s.revoke_badge(n2)
        self.assertEqual(s.phone_state("A")["badges"]["notices"][-1]["text"], "No longer held: removed by Belong")
        self.assertNotIn(s._token_of(n2), repr(s.phone_state("A")))

    def test_the_listing_says_when_its_badge_is_no_longer_held(self):
        s = self.session()
        lid = Phones.listed(None, s, "A", "Ana")
        number, code = Phones.issued(None, s)
        s.badge_accept("A", code)
        s.badge_batches(force=True)
        s.set_prefs("A", lid, {"holders_only": number})
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual((mine["holders_only"], mine["holders_only_lost"]), (number, False))
        self.assertNotIn("holders_only", mine["prefs"])  # the switches stay as they were
        s.badge_leave("A", number)
        s.badge_batches(force=True)
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertEqual((mine["holders_only"], mine["holders_only_lost"]), (number, True))
        s.set_prefs("A", lid, {"holders_only": None})
        self.assertEqual(s.board.listing(lid).holders_only, "")

    def test_the_holders_only_line_shows_only_when_it_applied(self):
        # TRUST.md #97: a match first issued through holders only names the badge to this person from their own live
        # holding in the wording they confirmed; paused, leaving or gone, it says only that it was holders only.
        from types import SimpleNamespace
        s = self.session()
        lid = Phones.listed(None, s, "A", "Ana")
        mine = next(l for l in s.slots["A"].listings if l.id == lid)
        number, code = Phones.issued(None, s)
        s.badge_accept("A", code)
        s.badge_batches(force=True)
        t, other = s._token_of(number), token(KEY, 2345678)
        line = lambda *pair: s._held_line(mine, SimpleNamespace(held_pair=pair))
        self.assertIsNone(line())
        self.assertEqual(line(t), [{"number": number, "name": "Kiln club"}])
        self.assertEqual(line(other), [])  # never one they don't hold
        self.assertNotIn(t, repr(line(t)))
        s.badges.edit("s|issuer", number, s._real_now(), name="Kiln circle")
        self.assertEqual(line(t), [])  # new wording they haven't agreed to, even before the daily update pauses it
        s.badges.daily(s._real_now())
        s.badge_batches(force=True)
        self.assertEqual(line(t), [])  # paused until they confirm
        s.badge_confirm("A", number)
        s.badge_batches(force=True)
        self.assertEqual(line(t), [{"number": number, "name": "Kiln circle"}])
        s.badge_leave("A", number)
        self.assertEqual(line(t), [])
        s.slots["A"].front = "channel"
        self.assertEqual(line(t), [])

    def test_a_taken_over_listing_keeps_its_holders_only(self):
        # The board's token maps back to its badge number, so the takeover keeps the requirement; one this session
        # can't map back refuses the takeover rather than open the listing to everyone.
        s = self.session()
        pid = next(p for p in s.personas if p in s.board and s.board.listing(p).owner == p)
        live = s.board.listing(pid)
        known = s._token_of(4242424)
        real = s.board.listing
        with mock.patch.object(s.board, "listing", side_effect=lambda lid: replace(real(lid), holders_only=token(
                KEY, 1357913)) if lid == pid else real(lid)):
            with self.assertRaisesRegex(DemoError, "can't be taken over"):
                s.take_over(pid)
        with mock.patch.object(s.board, "listing", side_effect=lambda lid: replace(real(lid), holders_only=known)
                               if lid == pid else real(lid)):
            slot = s.take_over(pid)
        self.assertEqual(next(l for l in s.slots[slot].listings).badge, 4242424)
        self.assertEqual(live.holders_only, "")  # synthetic listings never ask for a badge themselves

    def test_channel_only_and_taken_over_people_hold_no_badges(self):
        s = self.session()
        number, code = Phones.issued(None, s)
        s.slots["A"].front = "channel"
        self.assertFalse(s.phone_state("A")["badges"]["can_hold"])
        with self.assertRaisesRegex(DemoError, "app"):
            s.badge_preview("A", code)


class PhonePage(unittest.TestCase):
    """demo.html (run with node): the accept screen, the gear's holders only and the menu's Badges entry."""

    def run_js(self, body):
        from tests.test_demo import _Node
        node = _Node()
        node.skipTest, node.assertEqual = self.skipTest, self.assertEqual
        return node.run_js(["const esc", "const badge", "const canHoldBadges", "function badgeOffer",
                            "function holdersRow", "function heldLine"], body)

    def test_the_match_card_says_holders_only_only_when_it_applied(self):
        out = self.run_js("""
          console.log(JSON.stringify([heldLine({held: null}), heldLine({held: []}),
                                      heldLine({held: [{number: 1234567, name: "Kiln <club>"}]})]));""")
        none, bare, named = out
        self.assertEqual(none, "")
        self.assertIn("You matched through a holders-only listing.", bare)
        self.assertNotIn("No.", bare)
        self.assertIn("you both hold No. 1234567, Kiln &lt;club&gt;.", named)

    def test_the_accept_screen_has_its_fixed_lines_and_one_coral_button(self):
        out = self.run_js("""
          const o = {number: 1234567, name: "Kiln <club>", issuer_name: "Kiln Club Ltd", description: "Members."};
          console.log(JSON.stringify([badgeOffer("A", o, true), badgeOffer("A", o, false)]));""")
        with_code, without = out
        self.assertIn("Kiln &lt;club&gt;", with_code)
        self.assertIn("Issued by Kiln Club Ltd", with_code)
        self.assertIn("No. 1234567", with_code)
        self.assertIn("Belong hasn't checked who issued this badge.", with_code)
        self.assertEqual(with_code.count('class="btn sm"'), 1)  # Accept: the one coral button
        self.assertNotIn('class="btn sm"', without)  # no code in this page any more: nothing to accept with

    def test_the_gear_offers_only_badges_that_count_now(self):
        out = self.run_js("""
          const p = {badges: {held: [{number: 1111111, name: "Kiln club", state: "live"},
                                     {number: 2222222, name: "Glaze", state: "pending"}]}};
          console.log(JSON.stringify([holdersRow("A", p, {id: "L1", holders_only: null}),
                                      holdersRow("A", {badges: {held: []}}, {id: "L1", holders_only: null}),
                                      holdersRow("A", {badges: {held: []}}, {id: "L1", holders_only: 3333333})]));""")
        row, none, lost = out
        self.assertIn("Kiln club, No. 1111111", row)
        self.assertNotIn("2222222", row)  # accepted, not counted until the next batch
        self.assertIn("at least 20 other holders", row)
        self.assertEqual(none, "")
        self.assertIn("No. 3333333, no longer held", lost)


class DashboardPage(unittest.TestCase):
    """badges.js (run with node): a badge's controls and label from its status and end date."""

    def test_a_future_end_date_leaves_a_badge_live(self):
        from tests.test_demo import _Node
        node = _Node()
        node.skipTest, node.assertEqual = self.skipTest, self.assertEqual
        out = node.run_js(["function badgeState"], """
          const t = "2026-11-17";
          console.log(JSON.stringify([badgeState({status: "live", ends_on: null}, t),
            badgeState({status: "live", ends_on: "2027-06-30"}, t), badgeState({status: "live", ends_on: t}, t),
            badgeState({status: "ended", ends_on: "2026-11-10"}, t), badgeState({status: "revoked"}, t)]));""",
                          page="badges.js")
        self.assertEqual(out, [{"live": True, "state": "Live"}, {"live": True, "state": "Live until 2027-06-30"},
                               {"live": False, "state": "Ends 2026-11-17"}, {"live": False, "state": "Ended"},
                               {"live": False, "state": "Revoked"}])


class Seeded(unittest.TestCase):
    """The demo's seeded badge (badges.BadgeBook.seed_demo, DemoSession._seed_badge, sim.run): once per database,
    held by simulated people as Person.held only, its code on the presenter's panel alone, revocable."""

    def test_simulated_holders_and_the_presenters_code(self):
        s = DemoSession(seed=3, agent=None, people=200)
        s.run_inline = True
        holders = [p for p in s.personas.values() if p.person.held and s.board.has_person(p.person.id)]
        self.assertTrue(10 <= len(holders) <= 50, len(holders))
        token_ = holders[0].person.held[0][0]
        self.assertTrue(all(p.person.held[0][0] == token_ for p in holders))
        self.assertFalse(any(l.holders_only for l in s.board.listings()))  # no simulated listing asks for it
        self.assertEqual(s.board.person_of(holders[0].person.id).held, holders[0].person.held)
        badge = s.presenter_view()["demo_badge"]
        self.assertEqual(set(badge), {"number", "name", "code"})
        self.assertNotIn("demo_badge", repr(s.phone_state("A")))
        self.assertNotIn(token_, json.dumps(s.presenter_view(), default=str))
        # A phone holds it with the presenter's code; Belong revokes it: the simulated holders lose it too.
        s.verify("A", "Ana", born(30), "woman")
        self.assertEqual(s.badge_preview("A", badge["code"])["name"], "Demo members")
        s.badge_accept("A", badge["code"])
        s.badge_batches(force=True)
        self.assertEqual(s.slots["A"].person.held_tokens(), {token_})
        self.assertTrue(s.revoke_badge(badge["number"]))
        self.assertFalse(any(s.board.person_of(p.person.id).held for p in holders))
        self.assertIsNone(s.presenter_view()["demo_badge"])
        self.assertTrue(s._leak_report()["ok"])

    def test_once_per_database_and_never_again_once_revoked(self):
        book = BadgeBook()
        n = book.seed_demo("Demo members", "A demo badge.", "Demo issuer", NOW)
        self.assertEqual(book.seed_demo("Demo members", "A demo badge.", "Demo issuer", NOW), n)
        first = book.seeded_invite(n, "Presenter", NOW)
        second = book.seeded_invite(n, "Presenter", NOW)
        self.assertEqual(book._rows("SELECT COUNT(*) AS n FROM badge_invites")[0]["n"], 1)
        with self.assertRaises(BadgeError):
            book.preview(first, "x", NOW)  # replaced at each start
        self.assertEqual(book.preview(second, "x", NOW)["number"], n)
        book.revoke(n, NOW)
        self.assertIsNone(book.seed_demo("Demo members", "A demo badge.", "Demo issuer", NOW))
        book.close()

    def test_the_simulation_seeds_the_same_holders(self):
        from belong.badges import seed_key, seeded_held
        a = seeded_held(seed_key(7), "p0001", "2026-10-12")
        self.assertEqual(a, seeded_held(seed_key(7), "p0001", "2026-10-12"))
        held = [seeded_held(seed_key(7), f"p{i:04d}", "2026-10-12") for i in range(800)]
        self.assertTrue(60 <= sum(1 for h in held if h) <= 140)
        self.assertTrue(all(h[0][1] == "2026-09-12" for h in held if h))


class Dashboard(Served):
    """/badges and /api/badges over HTTP with kept accounts (TRUST.md #85, #86): only a Verified account reachable by a
    passkey or a confirmed address; each issuer reaches only its own badges; counts never exact, never an account."""

    def issuer(self, label="A", name="Odile"):
        b = self.browser()
        b.sign_up(label, name)
        slot = next(s for s, a in self.session.account_of.items() if self.store.get(a)["first_name"] == name)
        return b, slot

    def confirm(self, slot, address):
        with self.session.lock:
            self.session.set_channel_address(slot, address)
            said = [m["body"] for m in self.session.channel.inbox(address) if m["direction"] == "in"]
            self.session.confirm_channel(slot, re.findall(r"Your code is (\d{6})", said[-1])[-1])
            self.session.persist_accounts()

    def test_an_unverified_account_is_told_to_get_verified_first(self):
        b, slot = self.issuer()
        self.assertEqual(b.get("/api/badges")[1], {"phones": ["A"]})
        status, out = b.get("/api/badges?phone=A")
        self.assertEqual((status, out["error"]), (403, "Get verified first: only Verified accounts can issue badges."))
        self.assertEqual(b.post("/api/get_verified", {"slot": "A", "via": "payment"})[0], 200)
        status, out = b.get("/api/badges?phone=A")
        self.assertEqual(status, 403)
        self.assertIn("Add a passkey or a password first", out["error"])
        self.confirm(slot, "odile@example.test")
        self.assertEqual(b.get("/api/badges?phone=A"), (200, {"badges": []}))
        self.assertEqual(self.browser().get("/api/badges?phone=A")[0], 401)  # another browser, no session
        self.assertEqual(b.get("/api/badges?phone=B")[0], 401)

    def test_issuing_inviting_and_accepting_over_http(self):
        b, slot = self.issuer()
        b.post("/api/get_verified", {"slot": "A", "via": "payment"})
        self.confirm(slot, "odile@example.test")
        status, out = b.post("/api/badges", {"phone": "A", "action": "create", "name": "Kiln club",
                                             "description": "Members of one studio.", "issuer_name": "Kiln Club Ltd"})
        self.assertEqual(status, 200, out)
        number = out["number"]
        status, out = b.post("/api/badges", {"phone": "A", "action": "invite_new", "number": number,
                                             "label": "Spring", "single_use": True})
        self.assertEqual(status, 200, out)
        code, link = out["code"], out["link"]
        self.assertRegex(code, r"^[0-9A-Z]{5}-[0-9A-Z]{5}$")
        self.assertTrue(link.endswith("/#badge=" + code.replace("-", "")))
        self.assertNotIn(code.replace("-", ""), "\n".join(self.store._db.iterdump()))  # only its keyed hash
        row = out["badges"][0]
        self.assertEqual((row["holders"], row["invites"][0]["uses"]), ("Fewer than 5", "Not used yet"))
        # Someone else, on their own browser, opens the code and accepts it.
        m = self.browser()
        m.sign_up("A", "Mads")
        status, out = m.post("/api/badge_preview", {"slot": "A", "code": code})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["phones"]["A"]["badges"]["offer"]["issuer_name"], "Kiln Club Ltd")
        status, out = m.post("/api/badge_accept", {"slot": "A", "code": code})
        self.assertEqual(out["phones"]["A"]["badges"]["held"][0]["state"], "pending")
        self.assertEqual(m.post("/api/badge_accept", {"slot": "A", "code": code})[0], 400)  # single use, used
        # The issuer's dashboard after the daily update: floored, the invite only "Used", never who.
        with self.session.lock:
            self.session.run_badge_daily()
        status, out = b.get("/api/badges?phone=A")
        self.assertEqual((out["badges"][0]["holders"], out["badges"][0]["invites"][0]["uses"]), ("Fewer than 5", "Used"))
        mads = next(a for a in self.session.account_of.values() if self.store.get(a)["first_name"] == "Mads")
        self.assertNotIn(mads, json.dumps(out))
        self.assertEqual(self.session.badge_replies[-1], {"kind": "counts", "reply": out})
        # Another Verified issuer can't touch it: "No such badge."
        c, cslot = self.issuer("B", "Ines")
        c.post("/api/get_verified", {"slot": "B", "via": "payment"})
        self.confirm(cslot, "ines@example.test")
        status, out = c.post("/api/badges", {"phone": "B", "action": "end", "number": number, "confirm": True})
        self.assertEqual((status, out["error"]), (400, "No such badge."))
        status, out = b.post("/api/badges", {"phone": "A", "action": "end", "number": number})
        self.assertEqual(status, 400)  # confirm first
        self.assertTrue(self.session._leak_report()["ok"])

    def test_an_issuer_cant_take_off_its_last_way_back_in(self):
        # TRUST.md #85: an account issuing live badges keeps a passkey or a confirmed address, so clearing the address
        # and logging out never deletes it and ends every holder's badge.
        b, slot = self.issuer()
        b.post("/api/get_verified", {"slot": "A", "via": "payment"})
        self.confirm(slot, "odile@example.test")
        status, out = b.post("/api/badges", {"phone": "A", "action": "create", "name": "Kiln club",
                                             "description": "Members of one studio.", "issuer_name": "Kiln Club Ltd"})
        number = out["number"]
        for address in ("", "someone.else@example.test"):
            status, out = b.post("/api/channel_address", {"slot": "A", "address": address})
            self.assertEqual((status, out.get("error")), (400, server_demo.ISSUER_REACH), address)
        status, out = b.post("/api/account/logout", {"slot": "A"})
        self.assertEqual((status, out["account_deleted"]), (200, False))
        account = next(iter(self.store._db.execute("SELECT id FROM accounts")))[0]
        self.assertTrue(self.session.badges.issues_live(account))
        # Once its badges have ended, it may.
        with self.session.lock:
            seated = self.session.seat(account)
            self.session.badges.end(account, number, self.session._real_now())
            self.session.badges.daily(self.session._real_now())
            self.session.set_channel_address(seated, "")

    def test_the_presenter_runs_the_badge_batch_and_a_phone_page_cant(self):
        b, slot = self.issuer()
        number = self.session.badges.create("s|issuer", "Kiln club", "Members.", "Kiln Club Ltd",
                                            self.session._real_now())
        _, code = self.session.badges.invite_new("s|issuer", number, "Spring", self.session._real_now())
        with self.session.lock:
            self.session.badge_batches()  # the first batch since the start, so the next is 15 minutes away
        self.assertEqual(b.post("/api/badge_accept", {"slot": "A", "code": code})[0], 200)
        status, out = b.post("/api/badge_batch?phone=A", {})
        self.assertEqual(status, 403)
        self.assertEqual(b.get("/api/state?phone=A")[1]["phones"]["A"]["badges"]["held"][0]["state"], "pending")
        status, out = b.post("/api/badge_batch", {})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["phones"]["A"]["badges"]["held"][0]["state"], "live")

    def test_failed_codes_are_capped_per_connection_across_accounts(self):
        # TRUST.md #87: 30 failed codes an hour from one connection, whichever accounts they come from, and a reset
        # doesn't clear the count.
        from belong.badges import ATTEMPTS_PER_ADDRESS, ATTEMPTS_PER_HOUR
        number = self.session.badges.create("s|issuer", "Kiln club", "Members.", "Kiln Club Ltd",
                                            self.session._real_now())
        _, code = self.session.badges.invite_new("s|issuer", number, "Spring", self.session._real_now())
        people = ATTEMPTS_PER_ADDRESS // ATTEMPTS_PER_HOUR
        for n in range(people):
            b = self.browser()
            b.sign_up("A", f"Ana{'abcdefgh'[n]}")
            for _ in range(ATTEMPTS_PER_HOUR):
                self.assertEqual(b.post("/api/badge_preview", {"slot": "A", "code": "AAAAA-AAAAA", "_peer": "x"})[0],
                                 400)
        with self.session.lock:
            self.session.reset()
        late = self.browser()
        late.sign_up("A", "Lotte")
        status, out = late.post("/api/badge_preview", {"slot": "A", "code": code})
        self.assertEqual((status, out.get("error")), (400, "That code doesn't work."))

    def test_the_page_is_served(self):
        b = self.browser()
        status, page = b.get("/demo/badges")
        self.assertEqual(status, 200)
        self.assertIn("Badge dashboard", page)
        self.assertIn("script-src 'self';", b.last_headers["Content-Security-Policy"])  # its script is a file
        self.assertIn('<script src="/demo/badges.js"></script>', page)
        status, script = b.get("/demo/badges.js")
        self.assertEqual(status, 200)
        self.assertIn("Memo (optional)", script)
        self.assertEqual(script.count('class="btn" type="submit"'), 1)  # one coral button: Create badge
        self.assertNotRegex(script, r"\son[a-z]+=")  # no inline handlers, which that policy wouldn't run

    def test_without_kept_accounts_it_says_so(self):
        with mock.patch.object(server, "SESSION", DemoSession(seed=7, agent=None, people=30)):
            self.assertEqual(self.browser().get("/api/badges?phone=A")[0], 503)


if __name__ == "__main__":
    unittest.main()


from tests.test_signin import Passkeys as _Passkeys  # noqa: E402
from tests.passkey_helpers import Authenticator  # noqa: E402
from tests.test_signin import HAVE_CRYPTOGRAPHY  # noqa: E402


@unittest.skipUnless(HAVE_CRYPTOGRAPHY, "the cryptography package isn't installed here (CI installs it)")
class IssuerPasskey(Served):
    """The issuer's last passkey (server's /api/passkey/remove, DemoSession.badges_keep_reach; TRUST.md #85), with the
    passkey tests' own helpers (not their tests)."""
    browser, origin, account, add, confirm = (_Passkeys.browser, _Passkeys.origin, _Passkeys.account, _Passkeys.add,
                                              _Passkeys.confirm)

    def test_an_issuer_cant_remove_its_last_passkey(self):
        b = self.browser()
        b.sign_up("A", "Odile")
        auth = Authenticator()
        out = self.add(b, auth)[1]
        cred = out["phones"]["A"]["signin"]["passkeys"][0]["id"]
        b.post("/api/get_verified", {"slot": "A", "via": "payment"})
        account = self.account(b)
        self.assertEqual(b.get("/api/badges?phone=A")[0], 200)
        status, out = b.post("/api/badges", {"phone": "A", "action": "create", "name": "Kiln club",
                                             "description": "Members of one studio.", "issuer_name": "Kiln Club Ltd"})
        self.assertEqual(status, 200, out)
        self.confirm(b, auth)
        status, out = b.post("/api/passkey/remove", {"slot": "A", "id": cred})
        self.assertEqual((status, out.get("error")), (409, server_demo.ISSUER_REACH))
        self.assertEqual(len(self.store.passkeys_of(account)), 1)
        status, out = b.post("/api/account/logout", {"slot": "A"})
        self.assertEqual((status, out["account_deleted"]), (200, False))
        self.assertTrue(self.session.badges.issues_live(account))
