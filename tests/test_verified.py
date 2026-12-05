"""Verified people only and the badge (SPEC §5): a listing that asks for it meets only people whose account passed the
ID check, both ways, in matching and at every Warden exit that pairs two people; every view of a match carries the
Warden's badge, "Verified" or "Not verified", and nobody can write those words themselves; the independent audit
(leaks.py, A14) rebuilds both from the board as it was. And a reason cites only built-ins it has a sentence for."""
from __future__ import annotations

import unittest
from dataclasses import replace

from belong import schema
from belong.demo import DemoError
from belong.leaks import leak_report
from belong.matching.contract import FollowUp, Proposal
from belong.matching.marketboard import Marketboard
from tests.helpers import ai_matcher
from tests.helpers import nearly_for
from belong.schema import BADGE, K_CROWD, SHOWN, Field, shown_claim_problems, vouching_problems
from belong.warden import only_turns_off
from tests.helpers import ROOMMATE_REFS, detail, fld, listing, person, warden
from tests.helpers import born

REASONS = ("city", "seeking", "offering") + ROOMMATE_REFS


def roommate(pid: str, name: str, only=False, **kw):
    """A roommate in Osaka from November: every one of them matches every other."""
    return replace(listing(pid, "Looking for a roommate in Osaka, moving in November.", [
        fld("first_name", name), fld("city", "Osaka"), fld("age_band", "25-29"), fld("kind", "other"),
        fld("seeking", "a flatmate"), fld("offering", "a flatmate"),
        detail("interests", ("jazz", "ramen")), detail("free time", "weekends"),
        detail("move in month", "November", about="both")]), verified_only=only, notify_close=True, **kw)


def board_of(*people):
    """(warden, board) holding a roommate listing for each (listing id, verified, verified people only)."""
    w, board = warden(), Marketboard()
    for i, (pid, verified, only) in enumerate(people):
        door = schema.ID_CHECK if verified else "sms"
        assert w.admit(person(pid, verified=verified, door=door), roommate(pid, f"N{chr(97 + i)}", only), board).accepted
    return w, board


def pairs(result) -> set:
    return {frozenset((p.person_a, p.person_b)) for p in result.proposals}


def P(a, b, **kw):
    return Proposal(**{"person_a": a, "person_b": b, "a_intent_met": True, "b_intent_met": True, "score": 1.0,
                       "shown_score": 1.0, "shown_threshold": 0.1, "reason_fields": REASONS, "used_hidden_fields": (),
                       **kw})


class Matching(unittest.TestCase):
    def test_a_listing_for_verified_people_only_meets_only_verified_people_both_ways(self):
        w, board = board_of(("picky", True, True), ("sure", True, False), ("stated", False, False))
        for matcher in (ai_matcher(), ai_matcher(embedder=None)):
            got = pairs(matcher.match(board))
            self.assertIn(frozenset(("picky", "sure")), got)
            self.assertIn(frozenset(("sure", "stated")), got)  # not verified: everyone else still meets them
            self.assertNotIn(frozenset(("picky", "stated")), got)

    def test_its_own_person_need_not_be_verified(self):
        """The choice is the listing's; it asks about the other person only."""
        w, board = board_of(("picky", False, True), ("sure", True, False), ("stated", False, False))
        got = pairs(ai_matcher().match(board))
        self.assertEqual(got, {frozenset(("picky", "sure")), frozenset(("sure", "stated"))})

    def test_off_by_default(self):
        self.assertFalse(schema.Listing("x", "y", 0.5, (), "2026-10-12T09:00:00Z").verified_only)

    def test_no_question_quotes_a_listing_for_verified_people_only_to_someone_not_verified(self):
        w, board = warden(), Marketboard()
        customer = replace(listing("pc", "Need my air conditioner fixed in Tokyo this weekend.", [
            fld("first_name", "Mia"), fld("country", "Japan"), fld("city", "Tokyo"),
            fld("seeking", "an air conditioner repair technician"),
            fld("offering", "an air conditioner repair customer")]), notify_close=True, notify_questions=True,
            verified_only=True)
        fixer = replace(listing("pf", "I'm a repairman in Tokyo looking for repair jobs.", [
            fld("first_name", "Ken"), fld("country", "Japan"), fld("city", "Tokyo"),
            fld("seeking", "a repair customer"), fld("offering", "a repairman")]), notify_questions=True)
        for verified in (True, False):
            w, board = warden(), Marketboard()
            assert w.admit(person("pc"), customer, board).accepted
            assert w.admit(person("pf", verified=verified, door=schema.ID_CHECK if verified else "sms"), fixer,
                           board).accepted
            asked = [f for f in ai_matcher(judge=nearly_for("a repair customer")).match(board).followups
                     if f.question_id == "also_offer"]
            self.assertEqual(bool(asked), verified, verified)
            out = w.exit_followup(FollowUp("pf", "also_offer", about="pc"), board, board.changes)
            self.assertEqual(out is not None, verified, verified)
            if not verified:
                self.assertEqual(w.receipts[-1].check, "verified_only_met")


class WardenExit(unittest.TestCase):
    def test_the_warden_refuses_the_pair_whatever_the_matchmaker_says(self):
        w, board = board_of(("picky", True, True), ("sure", True, False), ("stated", False, False))
        self.assertIsNotNone(w.exit_introduction(P("picky", "sure"), board, board.changes))
        for p in (P("picky", "stated"), P("stated", "picky"), P("picky", "stated", a_intent_met=False, close="picky")):
            self.assertIsNone(w.exit_introduction(p, board, board.changes))
            self.assertEqual((w.receipts[-1].check, w.receipts[-1].result), ("verified_only_met", "fail"))

    def test_every_view_carries_the_badge_for_the_person_it_shows(self):
        w, board = board_of(("sure", True, False), ("stated", False, False))
        intro = w.exit_introduction(P("sure", "stated"), board, board.changes)
        self.assertEqual(intro.a_view["verified"], BADGE[False])  # sure sees stated: not verified
        self.assertEqual(intro.b_view["verified"], BADGE[True])
        self.assertEqual(set(intro.a_view), {"fields", "reason", "verified"})
        self.assertNotIn("verified", intro.a_view["fields"])  # the Warden's, never a field of anyone's
        self.assertIn("verified_badge", {r.check for r in w.receipts})

    def test_a_reissue_tells_the_newer_badge(self):
        w, board = board_of(("sure", True, False), ("stated", False, False))
        intro = w.exit_introduction(P("sure", "stated"), board, board.changes)
        live = board.listing("stated")
        now_verified = person("stated", verified=True, door="sms")
        self.assertTrue(w.recheck_account(now_verified, replace(live, version=2), board).accepted)
        again = w.refresh_introduction(intro.intro_id, list(REASONS), board)
        self.assertEqual(again.a_view["verified"], BADGE[True])
        self.assertEqual(again.board_change, intro.board_change)  # still audited as it was first sent
        report = leak_report(board, [again.to_dict()], [], [], [], set(), K_CROWD, 15)
        self.assertTrue(report["ok"], report["findings"])

    def test_a_reduced_view_keeps_the_badge_and_an_emptied_one_has_none(self):
        w, board = board_of(("sure", True, False), ("stated", False, False))
        intro = w.exit_introduction(P("sure", "stated"), board, board.changes)
        assert w.withdraw(person("stated"), "stated", board)
        again = w.refresh_introduction(intro.intro_id, list(REASONS), board)
        self.assertEqual(again.a_view["verified"], BADGE[False])
        self.assertEqual(again.b_view["verified"], BADGE[True])  # the one who left keeps what it had
        from belong.warden import _view_schema_ok
        self.assertTrue(_view_schema_ok({"fields": {}, "reason": ""}))
        self.assertFalse(_view_schema_ok({"fields": {"city": "Osaka"}, "reason": ""}))  # a view needs its badge
        self.assertFalse(_view_schema_ok({"fields": {}, "reason": "", "verified": "verified"}))  # in its exact words
        self.assertFalse(_view_schema_ok({"fields": {}, "reason": "", "verified": True}))

    def test_a_yes_after_the_other_listing_was_deleted_still_rechecks_verified_people_only(self):
        """B says yes, then deletes their listing, then Belong staff remove B's verification. A's listing is for
        verified people only: A's yes is checked against the board as it is now, B's deleted listing read as it was
        last and B as they are now, so the two never connect."""
        w, board = board_of(("picky", True, True), ("sure", True, False))
        intro = w.exit_introduction(P("picky", "sure"), board, board.changes)
        self.assertIsNotNone(intro)
        w.record_decision(intro.intro_id, "sure", True, board)
        sure = person("sure", verified=True, door=schema.ID_CHECK)
        self.assertTrue(w.withdraw(sure, "sure", board))
        self.assertTrue(w.verification_removed(replace(sure, verified=False), board, "ref"))
        w.record_decision(intro.intro_id, "picky", True, board)
        self.assertFalse(w.is_connected(intro.intro_id))

    def test_verified_people_only_must_be_a_plain_true_or_false(self):
        w, board = warden(), Marketboard()
        result = w.admit(person("p1"), replace(roommate("p1", "Ann"), verified_only="yes"), board)
        self.assertFalse(result.accepted)
        self.assertIn("listing_schema", result.failed_checks)

    def test_turning_it_on_is_never_held_back_by_the_update_limit_turning_it_off_is(self):
        w, board = board_of(("p1", True, False))
        live = board.listing("p1")
        on = replace(live, version=live.version + 1, verified_only=True)
        self.assertTrue(only_turns_off(on, board, "p1"))
        self.assertFalse(only_turns_off(replace(on, intent_text=on.intent_text + " Quiet."), board, "p1"))
        v = live.version
        while w.admit(person("p1"), replace(board.listing("p1"), version=v + 1,
                                            intent_text=f"{live.intent_text} ({v})"), board).accepted:
            v += 1  # the day's updates used up
        live = board.listing("p1")
        on = replace(live, version=live.version + 1, verified_only=True)
        self.assertTrue(w.admit(person("p1"), on, board).accepted)  # past the limit, turning it on still goes in
        off = replace(on, version=on.version + 1, verified_only=False)
        self.assertFalse(only_turns_off(off, board, "p1"))
        self.assertFalse(w.admit(person("p1"), off, board).accepted)  # turning it off is an ordinary update


    def test_a_close_matchs_yes_writes_the_same_public_receipt_whatever_the_warden_found(self):
        """Someone not verified says yes to a close match, then reads the public receipt log: what it says (check and
        result, all anyone can read without the audit key) is the same whether the other listing turned verified
        people only on meanwhile or not. The chain still grows by one receipt and verifies, and the audit key alone
        tells the two apart (the outcome is in the commitment)."""
        from belong.warden import verify_chain
        seen, commitments = {}, {}
        for turn_on in (False, True):
            w, board = board_of(("sure", True, False), ("stated", False, False))
            intro = w.exit_introduction(P("stated", "sure", a_intent_met=False, close="stated"), board, board.changes)
            self.assertIsNotNone(intro)
            if turn_on:
                live = board.listing("sure")
                self.assertTrue(w.admit(person("sure", verified=True, door=schema.ID_CHECK),
                                        replace(live, version=live.version + 1, verified_only=True), board).accepted)
            start = len(w.receipts)
            self.assertEqual(w.record_decision(intro.intro_id, "stated", True, board), not turn_on)
            public = [r.to_dict() for r in w.receipts[start:]]
            self.assertEqual(len(public), 1)
            seen[turn_on] = [(r["check"], r["result"]) for r in public]
            self.assertEqual(verify_chain([r.to_dict() for r in w.receipts]), (True, -1))
            import hashlib, hmac, json
            body = json.dumps({"intro": intro.intro_id, "passed_on": not turn_on}, sort_keys=True)
            commitments[turn_on] = hmac.new(w._key, f"{public[0]['seq']}|{public[0]['check']}|{body}".encode(),
                                            hashlib.sha256).hexdigest() == public[0]["commitment"]
        self.assertEqual(seen[False], seen[True])
        self.assertNotIn("fail", {result for _, result in seen[True]})
        self.assertEqual(commitments, {False: True, True: True})  # the audit key confirms what happened


class Reasons(unittest.TestCase):
    def test_a_reason_cites_only_built_ins_it_has_a_sentence_for(self):
        w, board = board_of(("a", True, False), ("b", True, False))
        for wordless in (("age_band",), ("first_name",), ("age_band",) + ROOMMATE_REFS):
            self.assertIsNone(w.exit_introduction(P("a", "b", reason_fields=wordless), board, board.changes), wordless)
            self.assertEqual(w.receipts[-1].check, "reason_fields_shown")
        intro = w.exit_introduction(P("a", "b"), board, board.changes)
        self.assertTrue(intro.a_view["reason"])

    def test_the_audit_finds_a_wordless_reason_on_its_own(self):
        w, board = board_of(("a", True, False), ("b", True, False))
        report = leak_report(board, [], [], [], [P("a", "b", reason_fields=("age_band",))], set(), K_CROWD, 15)
        self.assertIn("R1", {f["audit"] for f in report["findings"]})
        self.assertTrue(leak_report(board, [], [], [], [P("a", "b")], set(), K_CROWD, 15)["ok"])


class Vouching(unittest.TestCase):
    def test_nobody_can_write_the_badge(self):
        for words in BADGE.values():
            self.assertTrue(vouching_problems(words), words)
            self.assertTrue(vouching_problems(words.upper()), words)
        for said in ("ID-checked", "id checked tutor", "Checked by ID"):
            self.assertTrue(vouching_problems(said), said)
        for fine in ("checked in", "my ID card", "not sure", "checked baggage"):
            self.assertEqual(vouching_problems(fine), [], fine)

    def test_nor_in_a_first_name(self):
        self.assertTrue(shown_claim_problems([Field("first_name", "Sam Verified", SHOWN, False)]))
        self.assertEqual(shown_claim_problems([Field("first_name", "Sam", SHOWN, False)]), [])
        w, board = warden(), Marketboard()
        result = w.admit(person("p1"), roommate("p1", "Verified Ann"), board)
        self.assertIn("listing_schema", result.failed_checks)

    def test_nor_at_sign_up_or_in_the_profile(self):
        """Refused where it is typed, in the Warden's words, rather than only once a listing tries to go live: every
        door, the ID check's form and a later change of name."""
        from belong.demo import DemoSession
        s = DemoSession(seed=7, agent=None, people=30)
        s.run_inline = True
        for name in ("Verified", "Kyc", "Sam ID checked"):
            with self.assertRaisesRegex(DemoError, "vouches for", msg=name):
                s.verify("A", name, born(34), "woman")
            code = s.sms_start("B", f"+4477009001{len(name):02d}")["code"]
            with self.assertRaisesRegex(DemoError, "vouches for", msg=name):
                s.sign_up("B", "sms", name, born(34), "woman", {"number": f"+4477009001{len(name):02d}", "code": code})
        self.assertIsNone(s.slots["A"].person)
        self.assertIsNone(s.slots["B"].person)
        s.verify("A", "Sam", born(34), "woman")
        with self.assertRaisesRegex(DemoError, "vouches for"):
            s.update_profile("A", "Verified")
        self.assertEqual(s.slots["A"].name, "Sam")


class Audit(unittest.TestCase):
    """leaks.py A14, its own code: the board as it was at the change each output went out."""

    def report(self, board, intros=(), followups=(), opportunities=()):
        return leak_report(board, list(intros), list(followups), [], [], set(), K_CROWD, 15,
                           opportunities=list(opportunities))

    def test_it_passes_the_warden_s_own_and_finds_a_forged_badge_or_pair(self):
        w, board = board_of(("picky", True, True), ("sure", True, False), ("stated", False, False))
        honest = w.exit_introduction(P("sure", "stated"), board, board.changes).to_dict()
        self.assertTrue(self.report(board, [honest])["ok"])
        forged = [{**honest, "a_view": {**honest["a_view"], "verified": BADGE[True]}},
                  {**honest, "a_view": {k: v for k, v in honest["a_view"].items() if k != "verified"}},
                  {**honest, "a_view": {**honest["a_view"], "verified": "Verified by Belong"}},
                  {**honest, "person_a": "picky"}]
        for d in forged:
            self.assertIn("A14", {f["audit"] for f in self.report(board, [d])["findings"]}, d)

    def test_it_reads_the_board_as_it_was(self):
        """Turning verified people only on after an introduction went out leaves that introduction standing."""
        w, board = board_of(("sure", True, False), ("stated", False, False))
        intro = w.exit_introduction(P("sure", "stated"), board, board.changes)
        live = board.listing("sure")
        assert w.admit(person("sure"), replace(live, version=2, verified_only=True), board).accepted
        again = w.refresh_introduction(intro.intro_id, list(REASONS), board)
        self.assertTrue(self.report(board, [again.to_dict()])["ok"])
        # ...but an introduction said to have gone out after that change is found.
        self.assertIn("A14", {f["audit"] for f in self.report(
            board, [{**again.to_dict(), "board_change": board.changes}])["findings"]})

    def test_a_question_quoting_a_listing_for_verified_people_only_is_found(self):
        w, board = warden(), Marketboard()
        customer = replace(listing("pc", "Need my air conditioner fixed in Tokyo this weekend.", [
            fld("first_name", "Mia"), fld("country", "Japan"), fld("city", "Tokyo"),
            fld("seeking", "an air conditioner repair technician"),
            fld("offering", "an air conditioner repair customer")]), notify_close=True)
        fixer = replace(listing("pf", "I'm a repairman in Tokyo looking for repair jobs.", [
            fld("first_name", "Ken"), fld("country", "Japan"), fld("city", "Tokyo"),
            fld("seeking", "a repair customer"), fld("offering", "a repairman")]), notify_questions=True)
        assert w.admit(person("pc"), customer, board).accepted
        assert w.admit(person("pf", verified=False, door="sms"), fixer, board).accepted
        out = w.exit_followup(FollowUp("pf", "also_offer", about="pc"), board, board.changes).to_dict()
        self.assertTrue(self.report(board, followups=[out])["ok"])
        assert w.admit(person("pc"), replace(board.listing("pc"), version=2, verified_only=True), board).accepted
        self.assertTrue(self.report(board, followups=[out])["ok"])  # it went out before
        self.assertIn("A14", {f["audit"] for f in self.report(
            board, followups=[{**out, "board_change": board.changes}])["findings"]})


class Demo(unittest.TestCase):
    """The demo: the listing's own choice and the account setting, through the Warden like any update, and the badge
    on what each phone is sent."""

    def setUp(self):
        from belong.demo import DemoSession
        self.s = DemoSession(seed=7, agent=None)
        self.s.run_inline = True

    def go_live(self, slot, name, verified=True):
        s = self.s
        if verified:
            s.verify(slot, name, born(34), "woman")
        else:
            number = "+44 7700 900123" if slot == "A" else "+44 7700 900456"
            code = s.sms_start(slot, number)["code"]
            s.sign_up(slot, "sms", name, born(34), "woman", {"number": number, "code": code})
        lid = s.new_listing(slot)
        fields = {"first_name": name, "country": "Iceland", "city": "Akureyri", "age_band": "30-34", "kind": "other",
                  "seeking": "a sea kayak partner", "offering": "a sea kayak partner"}
        s.submit(slot, {"intent_text": "Looking for someone to paddle the fjord with at weekends.", "exactness": 0.6,
                        "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]}, lid)
        assert s.slots[slot].listing(lid).entry["accepted"], s.slots[slot].listing(lid).entry
        return lid

    def intros(self, slot):
        return [i for l in self.s.phone_state(slot)["listings"] for i in l["intros"]]

    def test_off_until_turned_on_and_the_setting_starts_new_listings_with_it(self):
        s = self.s
        s.verify("A", "Ines", born(44), "woman")
        self.assertFalse(s.phone_state("A")["settings"]["always_verified"])
        self.assertFalse(s.slots["A"].listing(s.new_listing("A")).prefs["verified_only"])
        s.set_settings("A", {"always_verified": True})
        self.assertTrue(s.slots["A"].listing(s.new_listing("A")).prefs["verified_only"])

    def test_the_badge_reaches_each_phone_and_the_choice_keeps_the_unverified_away(self):
        s = self.s
        mine = self.go_live("A", "Ines")
        self.go_live("B", "Noor", verified=False)
        s.run_matchmaker()
        a, b = self.intros("A"), self.intros("B")
        self.assertTrue(a and b)
        self.assertEqual(a[0]["view"]["verified"], BADGE[False])  # Noor came in through a door
        self.assertEqual(b[0]["view"]["verified"], BADGE[True])
        self.assertTrue(s.room_state()["leak_report"]["ok"], s.room_state()["leak_report"]["findings"])
        # Turned on, it changes the listing's own choice through the Warden (and the existing match stands).
        s.set_prefs("A", mine, {"verified_only": True})
        self.assertTrue(s.board.listing(mine).verified_only)
        self.assertTrue(s.board.listing(mine).notify_close is False)  # a choice not sent keeps what it was
        self.assertTrue(s.room_state()["leak_report"]["ok"], s.room_state()["leak_report"]["findings"])

    def test_a_listing_for_verified_people_only_never_meets_an_unverified_one(self):
        s = self.s
        s.verify("A", "Ines", born(44), "woman")
        s.set_settings("A", {"always_verified": True})
        lid = s.new_listing("A")
        fields = {"first_name": "Ines", "country": "Iceland", "city": "Akureyri", "age_band": "40-49", "kind": "other",
                  "seeking": "a sea kayak partner", "offering": "a sea kayak partner"}
        s.submit("A", {"intent_text": "Looking for someone to paddle the fjord with at weekends.", "exactness": 0.6,
                       "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]}, lid)
        self.assertTrue(s.board.listing(lid).verified_only)
        self.go_live("B", "Noor", verified=False)
        s.run_matchmaker()  # the same two meet when the setting is off (the test above)
        self.assertEqual(self.intros("A"), [])
        self.assertEqual(self.intros("B"), [])
        self.assertTrue(s.room_state()["leak_report"]["ok"], s.room_state()["leak_report"]["findings"])

    def test_a_refusal_for_verified_people_only_reaches_no_phone(self):
        """A compromised Matchmaker pairs the two anyway: the Warden refuses it, and neither phone gets its receipts,
        since they would tell the one who isn't verified that a listing for verified people only was paired with
        theirs. The presenter's log keeps them."""
        s = self.s
        a, b = self.go_live("A", "Noor", verified=False), self.go_live("B", "Ines")
        s.set_prefs("B", b, {"verified_only": True})
        before = {slot: len(s.phone_state(slot)["receipts"]) for slot in ("A", "B")}
        self.assertIsNone(s._deliver(P(a, b, reason_fields=("city",)), s.board.changes))
        for slot in ("A", "B"):
            got = s.phone_state(slot)["receipts"][before[slot]:]
            self.assertNotIn("verified_only_met", [r["check"] for r in got], slot)
        blocked = [e for e in s.room_state()["events"] if e["kind"] == "blocked"][-1]
        self.assertIn(("verified_only_met", "fail"), [(r["check"], r["result"]) for r in blocked["receipts"]])
        # A question quoting it, refused the same way, isn't on the asked person's phone either.
        s.set_prefs("A", a, {"notify_questions": True})
        s.set_prefs("B", b, {"notify_close": True})
        before = len(s.phone_state("A")["receipts"])
        s._exit_followup(FollowUp(a, "also_offer", about=b), "A", s.slots["A"].listing(a), s.board.changes)
        self.assertNotIn("verified_only_met", [r["check"] for r in s.phone_state("A")["receipts"][before:]])

    def test_the_public_log_after_a_close_matchs_yes_reads_the_same_either_way(self):
        """What /api/trust/receipts gives anyone after the yes is the same whether the close match was passed on or
        held back for verified people only, so the person who said yes can't read it there."""
        from belong.demo import DemoSession
        seen = {}
        for turn_on in (False, True):
            self.s = DemoSession(seed=7, agent=None)
            self.s.run_inline = True
            s = self.s
            a, b = self.go_live("A", "Noor", verified=False), self.go_live("B", "Ines")
            s.set_prefs("A", a, {"notify_close": True})
            intro = s._deliver(P(a, b, a_intent_met=False, close=a, reason_fields=("city",)), s.board.changes)
            if turn_on:
                s.set_prefs("B", b, {"verified_only": True})
            start = len(s.warden.receipts)
            s.decide("A", intro.intro_id, True)
            self.assertEqual(intro.intro_id in s.close_passed, not turn_on)
            seen[turn_on] = [(r.check, r.result) for r in s.warden.receipts[start:]]
        self.assertTrue(seen[False])
        self.assertEqual(seen[False], seen[True])

    def test_a_close_match_reaches_its_other_person_only_if_verified_people_only_still_holds(self):
        """A close match to someone not verified goes out while the other listing takes everyone, which then turns
        verified people only on. The recipient's yes, when the match would first reach that listing, is checked by
        the Warden on the board as it is now: held back, the other person never learns of it, the recipient gets no
        receipt of the refusal, and the independent audit passes what was done."""
        s = self.s
        a, b = self.go_live("A", "Noor", verified=False), self.go_live("B", "Ines")
        s.set_prefs("A", a, {"notify_close": True})
        intro = s._deliver(P(a, b, a_intent_met=False, close=a, reason_fields=("city",)), s.board.changes)
        self.assertIsNotNone(intro)
        self.assertEqual(self.intros("B"), [])
        s.set_prefs("B", b, {"verified_only": True})
        before = len(s.phone_state("A")["receipts"])
        s.decide("A", intro.intro_id, True)
        self.assertEqual(self.intros("B"), [])  # never told
        self.assertNotIn(intro.intro_id, s.close_passed)
        self.assertNotIn("verified_only_met", [r["check"] for r in s.phone_state("A")["receipts"][before:]])
        with self.assertRaises(DemoError):
            s.decide("B", intro.intro_id, True)  # nor can it be answered from there
        report = s.room_state()["leak_report"]
        self.assertTrue(report["ok"], report["findings"])
        # The audit finds one passed on regardless (A14, read again at the yes).
        s.close_passed[intro.intro_id] = s.board.changes
        self.assertIn("A14", {f["audit"] for f in s._leak_report()["findings"]})

    def test_a_close_match_still_reaches_its_other_person_when_nothing_rules_it_out(self):
        s = self.s
        a, b = self.go_live("A", "Noor", verified=False), self.go_live("B", "Ines")
        s.set_prefs("A", a, {"notify_close": True})
        intro = s._deliver(P(a, b, a_intent_met=False, close=a, reason_fields=("city",)), s.board.changes)
        s.decide("A", intro.intro_id, True)
        self.assertEqual([i["intro_id"] for i in self.intros("B")], [intro.intro_id])
        self.assertIn(intro.intro_id, s.close_passed)
        self.assertTrue(s.room_state()["leak_report"]["ok"], s.room_state()["leak_report"]["findings"])


if __name__ == "__main__":
    unittest.main()
