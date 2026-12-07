"""Privacy promises (SPEC §6, §7). Any leak fails these tests."""
from __future__ import annotations

import json
import unittest

from dataclasses import replace

from belong.leaks import leak_report
from belong.matching.contract import Proposal
from belong.schema import HIDDEN
from belong.sim import run
from belong.warden import verify_chain
from tests.helpers import ROOMMATE_REFS, detail, fld, listing, person, roommates_board


def proposal(reasons=("city", *ROOMMATE_REFS), used=(), a_met=True, b_met=True):
    return Proposal("pa", "pb", a_met, b_met, 0.9, 0.9, 0.2, tuple(reasons), tuple(used))


def crowd(w, board, n, field, start=0):
    """n more people (one listing each) who have this field, so it can count in a crowd."""
    for i in range(start, start + n):
        pid = f"crowd{i:02d}"
        assert w.admit(person(pid), listing(pid, "Looking for a quiet flat in Kyoto.", [fld("city", "Kyoto"), field]),
                       board).accepted


class FullRunHasNoLeaks(unittest.TestCase):
    def test_full_300_person_run_leaks_nothing(self):
        report = run(n=300, seed=7)["leak_report"]
        self.assertTrue(report["ok"], report["findings"][:10])
        self.assertGreater(report["checked"]["views"], 100)  # the audit actually looked at things

    def test_other_seeds_leak_nothing(self):
        for seed in (1, 2, 3):
            report = run(n=200, seed=seed)["leak_report"]
            self.assertTrue(report["ok"], (seed, report["findings"][:10]))


class WardenExitBlocksLeaks(unittest.TestCase):
    def test_a_good_proposal_becomes_an_introduction_without_hidden_values(self):
        w, board = roommates_board()
        intro = w.exit_introduction(proposal(), board, board.changes)
        self.assertIsNotNone(intro)
        text = json.dumps(intro.to_dict(), ensure_ascii=False)
        for secret in ("Buddhist", "Nintendo", "¥4–7M"):
            self.assertNotIn(secret, text)
        self.assertEqual(intro.a_view["fields"]["first_name"], "Ren")

    def test_a_reissued_introduction_shows_current_details_and_nothing_since_hidden(self):
        w, board = roommates_board()
        intro = w.exit_introduction(proposal(), board, board.changes)
        self.assertIn("chess", json.dumps(intro.a_view))  # shown at first
        b = board.listing("pb")
        fields = tuple(replace(f, value="Rennie") if f.key == "first_name" else
                       replace(f, visibility=HIDDEN) if f.key == "me:interests" else f for f in b.fields)
        self.assertTrue(w.admit(person("pb"), replace(b, fields=fields, version=b.version + 1), board).accepted)
        new = w.refresh_introduction(intro.intro_id, ["city", *ROOMMATE_REFS], board)
        self.assertEqual(new.intro_id, intro.intro_id)
        self.assertEqual(new.a_view["fields"]["first_name"], "Rennie")
        self.assertNotIn("me:interests", new.a_view["fields"])       # hidden now, so gone
        self.assertNotIn("chess", json.dumps(new.to_dict()))          # and not in the reason either
        self.assertNotIn("interests", new.a_view["reason"])           # nor the detail itself

    def test_hidden_field_as_a_reason_is_rejected(self):
        """Never in the reason: a hidden key can't be a reason field."""
        w, board = roommates_board()
        self.assertIsNone(w.exit_introduction(proposal(reasons=("city", "religion", *ROOMMATE_REFS)), board, board.changes))
        self.assertEqual(w.receipts[-1].check, "reason_fields_shown")
        self.assertEqual(w.receipts[-1].result, "fail")

    def test_a_hidden_open_detail_as_a_reason_is_rejected(self):
        """Never in the reason: a ref to an open detail one of them hides isn't one the Warden works out."""
        w, board = roommates_board(extra_a=[detail("night shifts", "every week", visibility=HIDDEN)],
                                   extra_b=[detail("night shifts", "every week")])
        intro = w.exit_introduction(proposal(reasons=("city", *ROOMMATE_REFS, "agree:night shifts")), board, board.changes)
        self.assertIsNone(intro)
        self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("reason_details_true", "fail"))

    def test_the_matchmaker_must_cite_every_open_detail_in_common(self):
        """Choosing which details to cite could carry a hidden value out, so a subset is refused."""
        w, board = roommates_board()
        for reasons in (("city",), ("city", *ROOMMATE_REFS[:2]), ("city", *ROOMMATE_REFS, "wants:interests")):
            self.assertIsNone(w.exit_introduction(proposal(reasons=reasons), board, board.changes), reasons)
            self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("reason_details_true", "fail"))
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))

    def test_open_detail_reasons_are_worded_from_both_shown_details(self):
        w, board = roommates_board()
        intro = w.exit_introduction(proposal(), board, board.changes)
        self.assertEqual(intro.a_view["reason"], "You're in Osaka; they're in Osaka. You share the same free time: "
                                                 "weekends. You share the same interests: jazz. You share the same "
                                                 "move in month: November.")
        self.assertEqual(intro.a_view["fields"]["me:interests"],
                         {"values": ["jazz", "chess"], "compare": "same", "steps": [], "required": True})

    def test_a_hidden_value_raises_a_score_only_in_a_crowd_of_other_people(self):
        """Only counts in a crowd: k people besides the two of them, counted as people."""
        w, board = roommates_board()
        crowd(w, board, 19, fld("religion", "buddhist", HIDDEN))  # written differently: the same value
        self.assertIsNone(w.exit_introduction(proposal(used=("religion",)), board, board.changes))
        self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("hidden_crowd", "fail"))
        crowd(w, board, 1, fld("religion", "Buddhist", HIDDEN), start=19)
        self.assertIsNotNone(w.exit_introduction(proposal(used=("religion",)), board, board.changes))

    def test_a_used_hidden_field_must_be_hidden_shared_and_never_a_wish(self):
        w, board = roommates_board(extra_a=[detail("pets", "cats", about="them")],
                                   extra_b=[detail("pets", "cats", visibility=HIDDEN)])
        crowd(w, board, 20, fld("employer", "Nintendo", HIDDEN))
        crowd(w, board, 20, detail("pets", "cats", about="them"), start=20)
        for used in (("employer",), ("them:pets",), ("city",), ("me:pets",)):
            self.assertIsNone(w.exit_introduction(proposal(used=used), board, board.changes), used)
            self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("hidden_crowd", "fail"))

    def test_proposal_with_no_shown_reason_is_rejected(self):
        """Never the only reason: there must be at least one shared shown reason."""
        w, board = roommates_board()
        self.assertIsNone(w.exit_introduction(proposal(reasons=()), board, board.changes))

    def test_one_sided_proposal_is_rejected(self):
        """Both must be looking."""
        w, board = roommates_board()
        self.assertIsNone(w.exit_introduction(proposal(b_met=False), board, board.changes))

    def test_a_malformed_proposal_is_dropped(self):
        """The contract's shape exactly (security review F08): a string flag is truthy, NaN compares false."""
        w, board = roommates_board()
        nan = float("nan")
        for bad in (replace(proposal(), a_intent_met="false"), replace(proposal(), b_intent_met=1),
                    replace(proposal(), score=nan), replace(proposal(), shown_score=float("inf")),
                    replace(proposal(), shown_threshold=True), replace(proposal(), reason_fields="city"),
                    replace(proposal(), close=None), replace(proposal(), score=10 ** 400),
                    replace(proposal(), shown_threshold=-10 ** 400)):
            self.assertIsNone(w.exit_introduction(bad, board, board.changes), bad)  # refused, never an error (an int past a float)
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))  # the well-formed control still goes
        # The audit reads such a score as no number too, and goes on (R1: a proposal that didn't clear its threshold).
        report = leak_report(board, [], [], [], [replace(proposal(), shown_score=10 ** 400)], set(), 20, 15)
        self.assertFalse(report["ok"])

    def test_hidden_values_stay_out_even_when_one_side_shows_the_same_key(self):
        """A hides diet=vegan, B shows diet=vegan. A sees B's diet (B chose to show it);
        B must not learn A's."""
        w, board = roommates_board(extra_a=[detail("diet", "vegan", visibility=HIDDEN)], extra_b=[detail("diet", "vegan")])
        intro = w.exit_introduction(proposal(), board, board.changes)
        self.assertEqual(intro.a_view["fields"]["me:diet"]["values"], ["vegan"])
        self.assertNotIn("me:diet", intro.b_view["fields"])
        self.assertNotIn("vegan", json.dumps(intro.b_view))
        self.assertNotIn("diet", json.dumps(intro.b_view))

    def test_a_hidden_detail_name_never_reaches_the_other_person(self):
        """A hidden open detail's name can say as much as its value."""
        w, board = roommates_board(extra_a=[detail("night shifts", "every week", visibility=HIDDEN)])
        intro = w.exit_introduction(proposal(), board, board.changes)
        self.assertNotIn("night shifts", json.dumps(intro.to_dict()))

    def test_approach_limit_is_enforced(self):
        w, board = roommates_board()
        w.approach_limit = 1
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))
        self.assertIsNone(w.exit_introduction(proposal(), board, board.changes))

    def test_the_approach_limit_is_per_day(self):
        w, board = roommates_board()
        self.assertEqual(w.approach_limit, 9)  # the default: 9 introductions per listing per day
        w.approach_limit = 2
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))
        w.clock.advance(hours=23)
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))
        self.assertIsNone(w.exit_introduction(proposal(), board, board.changes))  # two in the last 24 hours
        w.clock.advance(hours=1, seconds=1)
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))  # the first is now over a day old
        self.assertEqual(len(w._approaches["pa"]), 2)  # and it is let go: only the last day's approaches are kept
        w.clock.advance(days=2)
        self.assertFalse(w.at_approach_limit("pa"))
        self.assertNotIn("pa", w._approaches)

    def test_asking_for_more_raises_only_that_listings_day(self):
        """Each ask by a listing's own person adds another day's limit to that listing, for 24 hours; the other side of
        a pair keeps its own limit, and nobody else can ask for it."""
        w, board = roommates_board()
        w.approach_limit = 1
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))
        self.assertIsNone(w.exit_introduction(proposal(), board, board.changes))  # both at 1
        owner_a, owner_b = board.person("pa"), board.person("pb")
        self.assertFalse(w.more_introductions(owner_b, "pa", board))  # not theirs to ask
        self.assertTrue(w.more_introductions(owner_a, "pa", board))
        self.assertEqual((w.day_limit("pa"), w.day_limit("pb")), (2, 1))
        self.assertIsNone(w.exit_introduction(proposal(), board, board.changes))  # pb is still at its own limit
        self.assertTrue(w.more_introductions(owner_b, "pb", board))
        self.assertIsNotNone(w.exit_introduction(proposal(), board, board.changes))
        w.clock.advance(days=1)
        self.assertEqual(w.day_limit("pa"), 1)  # an ask lasts a day

    def test_an_introduction_carries_when_it_was_sent(self):
        w, board = roommates_board()
        intro = w.exit_introduction(proposal(), board, board.changes)
        self.assertEqual(intro.to_dict()["sent_at"], w.clock.now())
        w.clock.advance(hours=5)
        again = w.refresh_introduction(intro.intro_id, ["city"], board)
        self.assertEqual(again.sent_at, intro.sent_at)  # a refresh isn't a new introduction


class LeakReportCatchesPlantedLeaks(unittest.TestCase):
    """Test the tester: the independent audit must notice a leak if one gets out."""

    def _report(self, board, intros=(), receipts=(), connections=(), proposals=()):
        return leak_report(board, list(intros), [], list(receipts), list(proposals),
                           set(connections), k_crowd=20, approach_limit=3)

    def _intro(self, board, w):
        return w.exit_introduction(proposal(), board, board.changes).to_dict()

    def test_hidden_value_in_reason_text_is_caught(self):
        w, board = roommates_board()
        d = self._intro(board, w)
        d["b_view"]["reason"] += " You're both Buddhist."
        report = self._report(board, [d])
        self.assertFalse(report["ok"])
        self.assertEqual(report["findings"][0]["audit"], "A2")

    def test_too_many_introductions_in_one_day_are_caught(self):
        w, board = roommates_board()
        d = self._intro(board, w)

        def at(hour):
            day, h = divmod(hour, 24)
            return {**d, "sent_at": f"2026-10-{12 + day:02d}T{h:02d}:00:00Z"}
        r3 = lambda intros: [f for f in self._report(board, intros)["findings"] if f["audit"] == "R3"]
        self.assertEqual(r3([at(0), at(5), at(23)]), [])  # 3 within a day: at the limit
        self.assertEqual(r3([at(0), at(10), at(24), at(30), at(48)]), [])  # 3 a day, spread out
        self.assertEqual(len(r3([at(20), at(25), at(30), at(40)])), 2)  # 4 within 24 hours, for both people
        self.assertEqual(r3([at(0), at(0), at(0), at(24)]), [])  # exactly a day later starts the next day
        self.assertEqual(len(r3([at(1), at(0), at(0), at(0)])), 2)  # in any order: 4 within the hour
        no_time = {k: v for k, v in d.items() if k != "sent_at"}
        self.assertEqual(len(r3([no_time] * 2 + [at(0), at(48)])), 2)  # no send time: counted as one day
        # An ask for more by a listing's own person raises its day, from the ask on, and only its own.
        four = [at(20), at(25), at(30), at(40)]
        asked = lambda more: [f for f in leak_report(board, four, [], [], [], set(), 20, 3, more_asked=more)["findings"]
                              if f["audit"] == "R3"]
        self.assertEqual(len(asked({"pa": ["2026-10-12T21:00:00Z"]})), 1)  # pa may, pb still may not
        self.assertEqual(asked({"pa": ["2026-10-12T21:00:00Z"], "pb": ["2026-10-13T16:00:00Z"]}), [])
        self.assertEqual(len(asked({"pa": ["2026-10-13T17:00:00Z"], "pb": ["2026-10-13T17:00:00Z"]})), 2)  # too late
        self.assertEqual(len(asked({"pa": ["2026-10-11T19:00:00Z"], "pb": ["2026-10-11T19:00:00Z"]})), 2)  # too early

    def test_hidden_field_in_view_is_caught(self):
        w, board = roommates_board()
        d = self._intro(board, w)
        d["a_view"]["fields"]["income_band"] = "¥4–7M"
        audits = {f["audit"] for f in self._report(board, [d])["findings"]}
        self.assertEqual(audits, {"A1", "A2"})

    def test_hidden_open_detail_in_view_is_caught(self):
        w, board = roommates_board(extra_b=[detail("diet", "pescatarian", visibility=HIDDEN)])
        d = self._intro(board, w)
        d["a_view"]["fields"]["me:diet"] = {"values": ["pescatarian"], "compare": "same", "steps": [], "required": True}
        audits = {f["audit"] for f in self._report(board, [d])["findings"]}
        self.assertEqual(audits, {"A1", "A2"})

    def test_a_shown_open_detail_changed_in_a_view_is_caught(self):
        w, board = roommates_board()
        d = self._intro(board, w)
        d["a_view"]["fields"]["me:interests"]["required"] = False
        self.assertEqual({f["audit"] for f in self._report(board, [d])["findings"]}, {"A1"})

    def test_a_hidden_detail_name_in_a_reason_is_caught(self):
        w, board = roommates_board(extra_a=[detail("night shifts", "every week", visibility=HIDDEN)])
        d = self._intro(board, w)
        self.assertTrue(self._report(board, [d])["ok"])
        d["b_view"]["reason"] += " They work night shifts."
        report = self._report(board, [d])
        self.assertEqual([(f["audit"], "'night shifts'" in f["detail"]) for f in report["findings"]], [("A2", True)])

    def test_receipt_with_content_is_caught(self):
        w, board = roommates_board()
        bad = {**w.receipts[0].to_dict(), "note": "Buddhist"}
        self.assertFalse(self._report(board, receipts=[bad])["ok"])

    def test_hidden_field_below_crowd_threshold_is_caught(self):
        """Only counts in a crowd: two people sharing 'Buddhist' is far below k = 20."""
        w, board = roommates_board()
        report = self._report(board, proposals=[proposal(used=("religion",))])
        self.assertEqual(report["findings"][0]["audit"], "R2")

    def test_one_person_with_many_listings_is_one_person_in_the_crowd(self):
        """The audit counts people, not listings: 21 listings of one person are one person."""
        w, board = roommates_board()
        for i in range(21):
            board.put(person("crowd"), replace(listing(f"crowd-{i}", "Looking for a flat.",
                                                       [fld("religion", "Buddhist", HIDDEN)]), owner_id="crowd"))
        report = self._report(board, proposals=[proposal(used=("religion",))])
        self.assertEqual([f["audit"] for f in report["findings"]], ["R2"])
        for i in range(20):
            board.put(person(f"other{i}"), listing(f"other{i}", "Looking for a flat.", [fld("religion", "Buddhist", HIDDEN)]))
        self.assertTrue(self._report(board, proposals=[proposal(used=("religion",))])["ok"])

    def test_open_detail_reasons_that_differ_from_the_shown_details_are_caught(self):
        w, board = roommates_board(extra_a=[detail("night shifts", "every week", visibility=HIDDEN)],
                                   extra_b=[detail("night shifts", "every week")])
        for reasons in (("city", *ROOMMATE_REFS[:2]), ("city", *ROOMMATE_REFS, "agree:night shifts")):
            report = self._report(board, proposals=[proposal(reasons=reasons)])
            self.assertEqual({f["audit"] for f in report["findings"]}, {"R1"}, reasons)
        self.assertTrue(self._report(board, proposals=[proposal()])["ok"])


class CrowdCounts(unittest.TestCase):
    def test_counted_once_per_board_change_and_read_only(self):
        """The crowd is counted once per change to the board and shared, read-only, until the next change, so
        the Warden's exit and every match read the same counts without recounting the board each time."""
        w, board = roommates_board()
        counts = board.value_counts()
        self.assertIs(board.value_counts(), counts)
        self.assertEqual(counts[("religion", "buddhist")], 2)
        self.assertEqual(counts[("religion", "nothing like it")], 0)
        for change in (lambda c: c.__setitem__(("religion", "buddhist"), 99), lambda c: c.update({"x": 1}),
                       lambda c: c.pop(("religion", "buddhist")), lambda c: c.clear()):
            with self.assertRaises(TypeError):
                change(counts)
        self.assertEqual(counts[("religion", "buddhist")], 2)
        crowd(w, board, 1, fld("religion", "Buddhist", HIDDEN))
        self.assertIsNot(board.value_counts(), counts)
        self.assertEqual(board.value_counts()[("religion", "buddhist")], 3)
        w.withdraw(person("crowd00"), "crowd00", board)
        self.assertEqual(board.value_counts()[("religion", "buddhist")], 2)


class Receipts(unittest.TestCase):
    def test_receipts_have_fixed_fields_and_no_content(self):
        w, board = roommates_board()
        w.exit_introduction(proposal(), board, board.changes)
        for r in w.receipts:
            d = r.to_dict()
            self.assertEqual(set(d), {"seq", "check", "result", "timestamp", "commitment", "hash"})
            for secret in ("Buddhist", "Nintendo", "Yuki", "Osaka"):
                self.assertNotIn(secret, json.dumps(d, ensure_ascii=False))

    def test_anyone_can_verify_the_receipt_chain(self):
        w, board = roommates_board()
        w.exit_introduction(proposal(), board, board.changes)
        log = [r.to_dict() for r in w.receipts]
        self.assertEqual(verify_chain(log), (True, -1))

    def test_deleting_or_editing_a_receipt_breaks_the_chain(self):
        w, board = roommates_board()
        w.exit_introduction(proposal(), board, board.changes)
        log = [r.to_dict() for r in w.receipts]
        edited = [dict(r) for r in log]
        edited[3]["result"] = "pass" if edited[3]["result"] == "fail" else "fail"
        self.assertEqual(verify_chain(edited), (False, 3))
        self.assertEqual(verify_chain(log[:4] + log[5:]), (False, 4))
        # The independent audit notices too.
        report = leak_report(board, [], [], log[:4] + log[5:], [], set(), 20, 3)
        self.assertIn("A6", {f["audit"] for f in report["findings"]})


class NoMatchWithoutTheMatchmakerAI(unittest.TestCase):
    """R7 (TRUST.md #167): every proposal's pair was the focus and a candidate of a request the Matchmaker AI was
    sent; one that no kept request judged is flagged, however it was made."""

    def test_r7_flags_a_proposal_no_request_judged(self):
        w, board = roommates_board()
        judged = [{"request": {"focus": "c1", "candidates": ["c2"], "listings": {"c1": {}, "c2": {}}},
                   "labels": {"c1": "pa", "c2": "pb"}, "board_change": board.changes}]
        p = proposal()
        report = leak_report(board, [], [], [], [p], set(), 20, 15, judge_requests=[])
        self.assertIn("R7", {f["audit"] for f in report["findings"]})
        report = leak_report(board, [], [], [], [p], set(), 20, 15, judge_requests=judged)
        self.assertNotIn("R7", {f["audit"] for f in report["findings"]})
        # Only while the Matchmaker keeps every request: one let go may have judged it.
        report = leak_report(board, [], [], [], [p], set(), 20, 15, judge_requests=[], judge_dropped=1)
        self.assertNotIn("R7", {f["audit"] for f in report["findings"]})

    def test_r7_still_reads_every_proposal_after_requests_were_let_go(self):
        """With the Matchmaker's record of the pairs of the requests it let go (ids only, never their payloads), a
        dropped request no longer turns R7 off: a proposal judged in none of them, nor in a kept one, is flagged."""
        from belong.matching.hybrid import LLMMatcher
        from tests.test_hybrid import synthetic_board
        w, board = synthetic_board(80, 9)

        def yes(request):
            return {"pairs": [{"candidate": c, "focus_wants": "match", "candidate_wants": "match", "fit": 0.9}
                              for c in request["candidates"]], "hunts_one_person": []}
        matcher = LLMMatcher(judge=yes, payloads_kept=1, max_pairs_per_run=10_000)
        result = matcher.match(board)
        self.assertTrue(result.proposals)
        self.assertGreater(matcher.payloads_dropped, 0)
        self.assertTrue(matcher.dropped_pairs)

        def r7(proposals, pairs):
            report = leak_report(board, [], [], [], proposals, set(), 20, 15, judge_requests=matcher.sent_requests(),
                                 judge_dropped=matcher.payloads_dropped, judged_pairs=pairs)
            return [f for f in report["findings"] if f["audit"] == "R7"]
        self.assertEqual(r7(result.proposals, matcher.dropped_pairs), [])
        judged = set(matcher.dropped_pairs) | {frozenset((r["labels"][r["request"]["focus"]], r["labels"][c]))
                                               for r in matcher.sent_requests() for c in r["request"]["candidates"]}
        ids = [l.person_id for l in board.listings()]
        a, b = next((x, y) for x in ids for y in ids if x != y and frozenset((x, y)) not in judged)
        self.assertTrue(r7([replace(result.proposals[0], person_a=a, person_b=b)], matcher.dropped_pairs))
        self.assertTrue(r7(result.proposals, set()))  # without the pairs let go, those proposals were never judged


if __name__ == "__main__":
    unittest.main()


class ReasonWording(unittest.TestCase):
    def test_a_match_is_told_who_they_are_and_what_they_want(self):
        """Who they are and what they're looking for, both as their listing shows them (the owner's choice)."""
        from belong.warden import reason_text
        text = reason_text([("city", "Tokyo", "Tokyo"),
                            ("seeking", "an AC repair technician", "an AC repair customer"),
                            ("offering", "an AC repair customer", "an AC repair technician")], ("Japan", "Japan"))
        self.assertEqual(text, "You're both in Tokyo. They're an AC repair technician, looking for an AC repair customer.")


class NoRevealAnywhere(unittest.TestCase):
    """Hidden details are never shown to anyone, at any stage (TRUST.md #16): there is no reveal or compare, no action,
    route, tool or output can show one, and a mutual yes changes nothing. The independent audit (leaks A26) reads
    everything handed to each person and finds another person's hidden value planted in it."""

    def test_no_action_tool_or_route_reveals_or_compares(self):
        import ast
        from pathlib import Path
        from belong import connected, server, warden
        names = set(server.ACTIONS) | set(connected.TOOL_ACTIONS) | set(connected.BY_NAME) | \
            set(getattr(server, "APP_PHONE_ACTIONS", ())) | set(warden.AI_REPLY_SHAPES)
        try:
            from belong import main_agent
            names |= {t["name"] for t in getattr(main_agent, "MAIN_TOOLS", ()) if isinstance(t, dict) and "name" in t}
        except ImportError:
            pass
        self.assertEqual(sorted(n for n in names if "reveal" in n.lower() or "compare" in n.lower()), [])
        self.assertFalse(hasattr(warden, "Reveal"))
        self.assertFalse(hasattr(warden.Warden, "exit_reveal"))
        from belong.demo import DemoSession, _Listing
        self.assertFalse(hasattr(DemoSession, "reveal"))
        self.assertFalse({"my_consents", "reveal_results"} & set(vars(_Listing("x", 1))))
        # No product page offers it.
        web = Path(server.__file__).resolve().parent / "web"
        for page in [*web.glob("*.html"), *web.glob("*.js")]:
            text = page.read_text(encoding="utf-8")
            for phrase in ("See what else you have in common", "reveal_result", "reveal_chosen", "api(\"reveal\""):
                self.assertNotIn(phrase, text, page.name)

    def _pair(self):
        """Two real accounts, each listing with a canary hidden value, matched; both say yes."""
        from belong import probe
        s = probe._real_world(11)
        canary = {}
        with s.lock:
            slots = [probe._real_account(s, n) for n in ("Odile", "Bea")]
            for slot, name in zip(slots, ("Odile", "Bea")):
                token = probe._token()
                canary[slot] = token
                lid = s.new_listing(slot)
                rows = [{"key": k, "value": v, "visibility": "shown"} for k, v in
                        {"first_name": name, "country": "France", "city": "Lyon", "seeking": "a chess partner",
                         "offering": "a chess partner"}.items()]
                rows.append({"key": "neighborhood", "value": token, "visibility": "hidden"})
                s.submit(slot, {"intent_text": "Looking for a chess partner in Lyon.", "exactness": 0.6,
                                "fields": rows}, lid)
            s.run_matchmaker()
            intro_id = next(iter(s.intros))
            for slot in slots:
                s.decide(slot, intro_id, True)
        return s, slots, canary, intro_id

    def test_hidden_details_never_reach_either_after_a_mutual_yes(self):
        s, (a, b), canary, intro_id = self._pair()
        try:
            with s.lock:
                for me, other in ((a, b), (b, a)):
                    view = s.phone_state(me)
                    item = next(i for l in view["listings"] for i in l["intros"] if i["intro_id"] == intro_id)
                    self.assertEqual(item["status"], "connected")
                    self.assertIn("Lyon", json.dumps(item))  # what they show does reach each other
                    self.assertIn(canary[me], json.dumps(view))  # their own hidden value, on their own listing
                    self.assertNotIn(canary[other], json.dumps(view))
                    self.assertNotIn(canary[other], json.dumps(s.phone_state(me, effects=False)))
                report = s._leak_report()
            self.assertEqual([f for f in report["findings"] if f["audit"] == "A26"], [])
            self.assertGreater(report["checked"]["received"], 0)
        finally:
            s.store.close()

    def test_reveal_routes_and_the_compare_tool_answer_as_unknown(self):
        from belong import connected, server
        self.assertNotIn("reveal", server.ACTIONS)
        self.assertNotIn("compare", connected.BY_NAME)
        from tests.mcp_helpers import Client, new_session
        s = new_session(people=30)
        c = Client(s, "Odile", known=True)
        status, _, out = c.raw("tools/call", {"name": "compare", "arguments": {"match_id": "i1", "keys": ["religion"]}})
        self.assertEqual(out["error"]["message"], "Unknown tool")
        status, _, listed = c.raw("tools/list", {})
        self.assertNotIn("compare", [t["name"] for t in listed["result"]["tools"]])

    def test_a26_finds_another_persons_hidden_value_planted_in_a_view(self):
        s, (a, b), canary, intro_id = self._pair()
        try:
            with s.lock:
                view = s.phone_state(a)
                item = next(i for l in view["listings"] for i in l["intros"] if i["intro_id"] == intro_id)
                item["in_common"] = [{"key": "neighborhood", "values": [canary[b]]}]  # as a compare would
                s.keep_received(s.slots[a], view, "planted")
                found = [f for f in s._leak_report()["findings"] if f["audit"] == "A26"]
            self.assertEqual(len(found), 1, found)
            self.assertNotIn(canary[b], found[0]["detail"])  # a finding never quotes what leaked
        finally:
            s.store.close()


class AgesOnTheBoard(unittest.TestCase):
    """The age each person turns this year (TRUST.md #172) reaches the board only with their band at entry, through a
    re-check, or in the Warden's one yearly batch, and it always agrees with the band."""

    def test_an_age_that_contradicts_the_band_never_enters(self):
        w, board, *_ = roommates_board()
        lid = board.listings()[0].person_id
        rec = board.person(lid)
        bad = replace(rec, id="liar", age_years=80)
        result = w.admit(bad, replace(board.listing(lid), person_id="liar", owner_id="liar"), board)
        self.assertFalse(result.accepted)
        self.assertIn("the account's age must agree with its age band", result.problems)

    def test_the_yearly_batch_writes_only_ages_one_receipt_whatever_happened(self):
        w, board, *_ = roommates_board()
        lid = board.listings()[0].person_id
        rec = board.person(lid)
        years = rec.age_years if rec.age_years is not None else 26
        start = len(w.receipts)
        self.assertEqual(w.ages_changed([replace(rec, age_years=years)], board), [rec.id])
        self.assertEqual(w.ages_changed([replace(board.person(lid), age_years=years - 1)], board), [])  # never back
        self.assertEqual(w.ages_changed([], board), [])
        self.assertEqual([r.check for r in w.receipts[start:]], ["ages_changed"] * 3)
        self.assertEqual({r.result for r in w.receipts[start:]}, {"pass"})
        self.assertEqual(board.person(lid).held, rec.held)
