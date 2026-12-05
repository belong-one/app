"""Matching's structured bounds and quality (SPEC §5, §6, §8). Whether what one listing looks for is what the other
offers is the Matchmaker AI's verdict (tests/test_hybrid.py); here the suite's stand-in judge (tests.helpers.stub_judge)
plays it, and what is tested is everything code still decides: hidden fields, the crowd, reasons, what a listing is
for, and the step-scale bounds."""
from __future__ import annotations

import unittest
from dataclasses import replace

from belong.matching.intent import parse_intent
from belong.matching.marketboard import Marketboard
from belong.matching.matcher import Bounds, ShownView, details_hard, hard_met, understood
from belong.schema import HIDDEN, SHOWN, STRICT_EXACTNESS, Field, Listing, Person, canonical, detail_reasons
from belong.sim import run
from belong.synth import draft_listing, generate
from tests.helpers import ai_matcher, detail, stub_embedder, stub_judge, warden


class Quality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run(n=300, seed=7, judge=stub_judge, embedder=stub_embedder)

    def test_proposals_are_correct_by_ground_truth(self):
        self.assertGreaterEqual(self.result["metrics"]["precision"], 0.95)

    def test_most_matchable_people_get_a_proposal(self):
        self.assertGreaterEqual(self.result["metrics"]["coverage"], 0.85)

    def test_every_proposal_is_mutual(self):
        """Both must be looking: nobody is approached who didn't ask. (A close match is the one
        exception, and only for someone who opted in: see the next test.)"""
        exact = [p for p in self.result["proposals_internal"] if not p["close"]]
        self.assertTrue(exact)
        for p in exact:
            self.assertTrue(p["truly_compatible"], p)

    def test_close_matches_go_one_way_to_people_who_opted_in(self):
        people = {r["id"]: r for r in self.result["people"]}
        close = [p for p in self.result["proposals_internal"] if p["close"]]
        self.assertTrue(close)
        intros = {(i["person_a"], i["person_b"]): i for i in self.result["introductions"]}
        for p in close:
            self.assertTrue(people[p["close"]]["notify_close"], p)
            intro = intros.get((p["person_a"], p["person_b"]))
            if intro:
                self.assertEqual(intro["one_way_to"], p["close"])
                me, other = ("a", "b") if p["close"] == p["person_a"] else ("b", "a")
                if not intro[f"{me}_said_yes"]:
                    self.assertIsNone(intro[f"{other}_said_yes"], "the other person saw a close match before a yes")


def synthetic_board(n=300, seed=7, dialects=0.0):
    w, board = warden(), Marketboard()
    personas = generate(n, seed, dialects)
    for p in personas:
        w.admit(p.person, draft_listing(p, "2026-10-12T09:00:00Z"), board)
    return board, {p.person.id: p for p in personas}


class HiddenFieldRules(unittest.TestCase):
    def test_hidden_fields_only_raise_scores_and_never_justify_a_match(self):
        board, _ = synthetic_board()
        for p in ai_matcher().match(board).proposals:
            self.assertGreaterEqual(p.score, p.shown_score)
            self.assertGreaterEqual(p.shown_score, p.shown_threshold)
            self.assertTrue(p.reason_fields)

    def test_removing_hidden_fields_never_removes_a_match(self):
        """If a pair is proposed, it would also qualify with every hidden field deleted: hidden open
        details too (the synthetic people hide some of theirs, and some agents hide one more)."""
        for dialects in (0.0, 0.25):
            board, _ = synthetic_board(dialects=dialects)
            self.assertTrue(any(f.visibility == HIDDEN and ":" in f.key for l in board.listings() for f in l.fields))
            shown_only = Marketboard()
            for l in board.listings():
                shown_only.put(board.person(l.person_id),
                               replace(l, fields=tuple(f for f in l.fields if f.visibility == SHOWN)))
            # (a judge that reads what both show, not the descriptions, which the redactor cuts differently once the
            # hidden texts it takes out of them are gone)
            def phrases_only(request):
                listings = {l: {k: v for k, v in e.items() if k != "description"} for l, e in request["listings"].items()}
                return stub_judge({**request, "listings": listings})
            m = ai_matcher(max_per_person=10_000, judge=phrases_only)
            full = {(p.person_a, p.person_b) for p in m.match(board).proposals}
            without = {(p.person_a, p.person_b) for p in m.match(shown_only).proposals}
            self.assertLessEqual(full, without, dialects)

    def test_crowd_threshold_blocks_rare_hidden_values(self):
        """A hidden key raises a score only when the pair share a value (compared canonically) that at
        least k OTHER people have: counted here independently, by different people on active listings."""
        board, _ = synthetic_board()
        people = {}
        for l in board.listings():
            for f in l.fields:
                for v in f.strings():
                    people.setdefault((f.key, canonical(v)), set()).add(l.owner)
        used_any = False
        for p in ai_matcher(k_crowd=20).match(board).proposals:
            a, b = board.listing(p.person_a), board.listing(p.person_b)
            for key in p.used_hidden_fields:
                used_any = True
                fa, fb = a.get(key), b.get(key)
                self.assertIn(HIDDEN, (fa.visibility, fb.visibility), key)
                self.assertFalse(key.startswith("them:"), key)  # a wish about the other person never counts
                shared = {canonical(v) for v in fa.strings()} & {canonical(v) for v in fb.strings()}
                others = [people[(key, s)] - {a.owner, b.owner} for s in shared]
                self.assertTrue(any(len(o) >= 20 for o in others), (key, shared))
        self.assertTrue(used_any)
        # With an impossible threshold, no hidden field is ever used.
        self.assertFalse(any(p.used_hidden_fields for p in ai_matcher(k_crowd=10_000).match(board).proposals))

    def test_the_crowd_is_k_other_people_not_listings(self):
        """Two people who share a hidden value it counts for only when k people besides the two of them
        have it. One person's several listings count once."""
        def board_with(others, listings_each=1):
            board = Marketboard()
            for i in range(2 + others):
                pid = f"q{i:02d}"
                for j in range(listings_each if i >= 2 else 1):
                    lid = pid if j == 0 else f"{pid}-{j}"
                    board.put(Person(pid, True, "25-29", "t"), Listing(lid, "x", 0.5, (
                        detail("night shifts", "every week", visibility=HIDDEN),), "t", owner_id=pid))
            return board
        m = Bounds(k_crowd=20)
        for others, each, used in ((20, 1, True), (19, 1, False), (4, 5, False)):
            board = board_with(others, each)
            got = m.hidden_overlap(board.listing("q00"), board.listing("q01"), board.value_counts())
            self.assertEqual(got, ("me:night shifts",) if used else (), (others, each))

    def test_a_wish_about_the_other_person_never_counts_as_hidden(self):
        """Only what someone is (me:, both:, the hidden built-ins) may raise a score, never what they'd like
        the other person to be, even on a board the Warden didn't check (the Warden refuses a hidden wish)."""
        board = Marketboard()
        for i in range(30):
            visibility = HIDDEN if i == 0 else SHOWN
            board.put(Person(f"q{i:02d}", True, "25-29", "t"), Listing(f"q{i:02d}", "x", 0.5, (
                detail("night shifts", "every week", about="them", visibility=visibility),
                detail("diet", "vegan", visibility=visibility)), "t"))
        got = Bounds(k_crowd=20).hidden_overlap(board.listing("q00"), board.listing("q01"), board.value_counts())
        self.assertEqual(got, ("me:diet",))

    def test_reasons_cite_exactly_the_details_in_common(self):
        """The open-detail reasons are exactly the ones the Warden works out from both people's shown
        details (schema.detail_reasons), never a subset or a hidden one."""
        board, _ = synthetic_board(dialects=0.25)
        props = ai_matcher().match(board).proposals
        self.assertTrue(any(":" in r for p in props for r in p.reason_fields))
        for p in props:
            a, b = board.listing(p.person_a), board.listing(p.person_b)
            refs = tuple(sorted(r for r in p.reason_fields if r.startswith(("agree:", "wants:"))))
            strict = max(a.exactness, b.exactness) >= STRICT_EXACTNESS
            self.assertEqual(refs, detail_reasons(a.shown_fields(), b.shown_fields(), strict), p)


class IntentReading(unittest.TestCase):
    def test_only_dating_is_read_from_free_text(self):
        """The description is read only to tell dating from the rest: what else a listing is for is in
        its phrases and details, never read from activity words."""
        cases = {
            "Looking for a serious relationship with a woman in Kyoto, aged 25 to 34.": "dating",
            "I'd like to meet men in Tokyo for something casual.": "dating",
            "A climbing partner in Osaka on weekends. I'm an intermediate climber.": None,
            "Native German speaker learning English, looking for a tandem partner.": None,
            "Need a CTO-type co-founder for my fintech idea (remote is fine).": None,
            "Need a physics tutor in Lisbon or online, weekends.": None,
            "Housemate wanted in Berlin, January move-in.": None,
            "Looking for a second violinist for our string quartet in Porto.": None,
            "Want someone to share a beehive allotment with in Leeds.": None,
        }
        for text, kind in cases.items():
            self.assertEqual(parse_intent(text).kind, kind, text)
        self.assertTrue(parse_intent("Need a CTO-type co-founder for my fintech idea (remote is fine).").remote_ok)

    def test_dating_details(self):
        p = parse_intent("I'd like to meet men in Tokyo for something casual. Ideally aged 30 to 39.")
        self.assertEqual(p.seeking, ("man",))
        self.assertEqual(p.age_range, (2, 3))

    def test_parser_agrees_with_truth_on_synthetic_people(self):
        for p in generate(300, 11):
            if not p.truth.bad_intent:
                # Everything but dating is recognized by its seeking/offering phrases, not the text, so
                # the text must not look like dating.
                expected = "dating" if p.truth.kind == "dating" else None
                self.assertEqual(parse_intent(p.intent_text).kind, expected, p.intent_text)

    def test_matching_never_reads_the_description(self):
        """What a listing is for, as matching reads it, is its shown structured fields alone: words that read like
        dating make nothing dating, and a listing that shows neither a kind nor its phrases isn't matched until its
        agent records what it is for."""
        def view(*extra, intent="Want to meet women for weekend kayaking trips."):
            return ShownView(Listing("p", intent, 0.5, (Field("city", "Osaka", SHOWN, False), *extra), "t"))
        self.assertIsNone(understood(view()).kind)  # the words alone: nothing
        phrases = (Field("seeking", "a kayaking partner", SHOWN, False),
                   Field("offering", "a kayaking partner", SHOWN, False))
        self.assertEqual(understood(view(*phrases)).kind, "other")
        self.assertEqual(understood(view(*phrases, Field("kind", "dating", SHOWN, False))).kind, "dating")
        self.assertEqual(understood(view(*phrases, Field("kind", "dating", HIDDEN, False))).kind, "other")
        dating = understood(view(Field("kind", "dating", SHOWN, False), Field("wants_gender", ("woman",), SHOWN, False),
                                 intent="I'd like to meet men aged 30 to 39."))
        self.assertEqual((dating.seeking, dating.age_range), (("woman",), None))  # shown fields, never the words


class StepScaleBounds(unittest.TestCase):
    """The only wishes code decides (matcher.details_hard): a required or strict step wish where the other side shows
    a detail on the identical declared scale. Everything else about details is the Matchmaker AI's."""

    SIZES = ("small", "medium", "large")

    def pair(self, want, own, exactness=0.5):
        a = ShownView(Listing("a", "x", exactness, (want,), "t"))
        b = ShownView(Listing("b", "y", 0.5, tuple(own), "t"))
        return details_hard(a, b)

    def test_a_required_step_wish_on_one_scale(self):
        want = detail("room size", "large", about="them", compare="steps", steps=self.SIZES)
        self.assertFalse(self.pair(want, [detail("room size", "small", compare="steps", steps=self.SIZES)]))
        self.assertTrue(self.pair(want, [detail("room size", "large", compare="steps", steps=self.SIZES)]))
        # A wide net looks one step either side.
        self.assertTrue(self.pair(want, [detail("room size", "medium", compare="steps", steps=self.SIZES)], 0.3))

    def test_everything_else_is_the_judges(self):
        steps = dict(compare="steps", steps=self.SIZES)
        ideally = detail("room size", "large", about="them", required=False, **steps)
        self.assertTrue(self.pair(ideally, [detail("room size", "small", **steps)]))  # only ideally
        on_values = detail("room type", "loft", about="them")
        self.assertTrue(self.pair(on_values, [detail("room type", "studio")]))  # on values
        want = detail("room size", "large", about="them", **steps)
        self.assertTrue(self.pair(want, []))  # nothing on that scale shown
        self.assertTrue(self.pair(want, [detail("room size", "small", compare="steps", steps=("small", "big"))]))
        # A strict listing, the same.
        self.assertTrue(self.pair(on_values, [detail("room type", "studio")], 0.9))
        self.assertFalse(self.pair(ideally, [detail("room size", "small", **steps)], 0.9))

    def test_hidden_details_are_never_read(self):
        want = detail("room size", "large", about="them", compare="steps", steps=self.SIZES)
        self.assertTrue(self.pair(want, [detail("room size", "small", compare="steps", steps=self.SIZES,
                                                visibility=HIDDEN)]))

    def test_dating_bounds_stay(self):
        from belong.matching.intent import ParsedIntent
        him = ShownView(Listing("a", "x", 0.5, (Field("gender", "man", SHOWN, False),
                                                Field("age_band", "30-34", SHOWN, False)), "t"))
        her = ShownView(Listing("b", "y", 0.5, (Field("gender", "woman", SHOWN, False),
                                                Field("age_band", "30-34", SHOWN, False)), "t"))
        wants_men = ParsedIntent("dating", seeking=("man",))
        self.assertTrue(hard_met(wants_men, her, ParsedIntent("dating", seeking=("woman",)), him))
        self.assertFalse(hard_met(wants_men, him, ParsedIntent("dating", seeking=("man",)), her))
        self.assertFalse(hard_met(wants_men, her, ParsedIntent("other"), him))  # another kind


if __name__ == "__main__":
    unittest.main()



