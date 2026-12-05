"""Dating, understood (SPEC §5): ordinary ways of asking for a date are read as dating and services
are not, ages written as decades are understood, a request with no age range is open to people
near your own age, and your own gender is asked for and picked up, never forced to be shown."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from belong import agent
from belong.agent_llm import build_draft
from belong.demo import DemoSession
from belong.matching.intent import ages_text, default_age_range, own_gender, parse_intent, read_listing
from belong.matching.marketboard import Marketboard
from belong.matching.matcher import hard_met
from tests.helpers import ai_matcher
from belong.matching.narrow import ShownView
from belong.schema import HIDDEN, SHOWN, Field, Listing, Person
from belong.sim import run
from belong.synth import generate
from tests.helpers import gender_on, detail, warden
from tests.helpers import fill
from tests.helpers import born, js_part


class DatingWording(unittest.TestCase):
    def test_ordinary_ways_of_asking_for_a_date_are_dating(self):
        cases = {
            "Looking to meet a man in Osaka, around early 30s, who's into photography and jazz.": ("man",),
            "I want to meet a woman in Berlin who loves hiking.": ("woman",),
            "Hoping to find a nice guy in London, late twenties.": ("man",),
            "Looking for a boyfriend in Tokyo.": ("man",),
            "Searching for a girlfriend in Lisbon, mid 30s.": ("woman",),
            "Looking for a husband in Kyoto.": ("man",),
            "Looking for a wife in Kyoto.": ("woman",),
            "Looking for someone special in Osaka.": (),
            "Looking for love in Tokyo, a woman around 30.": ("woman",),
            "Single guy looking for single women in London.": ("woman",),
            "Looking for a romantic connection with men in Berlin.": ("man",),
            "Interested in women in Kyoto, under 35.": ("woman",),
            "Looking for a partner in Osaka, anyone welcome.": ("man", "nonbinary", "woman"),
            "Looking for a woman to share my life with in Tokyo.": ("woman",),
            "Looking to meet a man for a drink in Berlin.": ("man",),
            "Looking for a long-term partner with women in Osaka.": ("woman",),
            "Looking for my future wife in Kyoto.": ("woman",),
        }
        for text, seeking in cases.items():
            p = parse_intent(text)
            self.assertEqual((p.kind, p.seeking), ("dating", seeking), text)

    def test_services_things_and_activities_are_not_dating(self):
        for text in [
            "Looking for a man with a van to help me move in London.",
            "Need a man to fix my sink in Osaka.",
            "Looking for a woman to clean my flat every week.",
            "Looking for a guy who can repair my bike.",
            "Looking for a girl to babysit my kids on weekends.",
            "Looking for a man to paint my living room.",
            "Looking for a woman to teach me piano.",
            "Looking for women to join our book club in Kyoto.",
            "Looking for women for our football team in Berlin.",
            "Selling my husband's golf clubs in Berlin.",
            "Giving away my girlfriend's old desk, free to anyone.",
            "Selling a romantic dinner voucher in Lisbon.",
            "Looking for a dating coach in London.",
            "Looking for a men's barber in Tokyo.",
            "Looking for a chess partner in Tokyo, men or women welcome.",
            "Looking for a business partner for my bakery.",
            "Looking for a partner to play tennis with.",
            "My partner and I are looking for a flat to rent in London.",
            "Looking for a gift for my wife.",
            "My partner and I want to meet new people in Osaka.",
            "Need a room in London, move-in date November.",
            "I'm a man with a van in London, looking for new customers.",
        ]:
            self.assertNotEqual(parse_intent(text).kind, "dating", text)

    def test_a_request_is_read_by_its_sentence_never_by_which_trade_it_names(self):
        """Matching names no trade or service: requests worded the same are read the same whichever one they
        name, a task after who ("a man with a ladder to ...") is what makes a request not a date, and a kind
        the listing shows always comes first."""
        said = lambda trade: f"I'd like to meet a woman in Lyon, and I also need a {trade}."
        readings = {parse_intent(said(trade)).kind for trade in ("glazier", "locksmith", "upholsterer", "piano tuner",
                                                                "tax adviser", "physiotherapist", "decorator")}
        self.assertEqual(len(readings), 1, readings)
        for trade in ("glazier", "tax adviser"):
            self.assertEqual(read_listing(said(trade), {"kind": "other"}.get).kind, "other")
        for text in ("Looking for a man with a ladder to clear my gutters in Leeds.",
                     "Looking for a woman with a sewing machine to take up my curtains.",
                     "Looking for a man in Porto Alegre to proofread my thesis."):
            self.assertIsNone(parse_intent(text).kind, text)
        for text in ("Looking for a man with a kind smile to grow old with.",
                     "Looking to meet a woman in Porto Alegre to share my life with."):
            self.assertEqual(parse_intent(text).kind, "dating", text)

    def test_dating_that_names_a_thing_is_that_thing(self):
        """"A dating app", "my dating profile": the thing is what they mean, not a date (unless it's a partner)."""
        for text in ("Looking for help with my dating profile in Leeds.",
                     "Want someone to build a dating app with me in Porto."):
            self.assertIsNone(parse_intent(text).kind, text)
        for text in ("Looking for a dating partner in Leeds.", "Interested in dating women in Porto.",
                     "Back on the dating scene, hoping to meet a man in Leeds."):
            self.assertEqual(parse_intent(text).kind, "dating", text)

    def test_dating_describing_a_noun_leaves_the_noun_to_say_what_it_is(self):
        """Only the word "dating" is set aside where it describes a noun, and the noun is read for what it means
        by itself, by matching and by the offline agent alike: a romantic noun or someone asked for is still
        dating, a thing or a service is not. No noun is listed either way."""
        for text in ("After my divorce I'm ready for some dating romance with a kind man in Hull.",
                     "Seeking a dating partner near Truro.",
                     "Back in the dating world and keen on a bit of dating flirting with women in Ely."):
            self.assertEqual(parse_intent(text).kind, "dating", text)
            self.assertEqual(agent.draft_from_message(text, "Sam", "30-34").get("kind"), "dating", text)
        for text in ("Need a dating mentor to boost my confidence in Truro.",
                     "Looking for a dating podcast to listen to on my commute.",
                     "Want someone to proofread my dating bio.",
                     "Looking for the dating workshop in Bath next month."):
            self.assertIsNone(parse_intent(text).kind, text)
            self.assertNotEqual(agent.draft_from_message(text, "Sam", "30-34").get("kind"), "dating", text)

    def test_dating_before_a_person_asks_for_them_and_before_any_other_noun_is_set_aside(self):
        """"Dating" before a person (a partner, a man, someone) asks for that person romantically, with or without a
        meeting word; so does "dating" as a verb ("dating again"). Before any other noun, with a determiner or not,
        only "dating" is set aside and the noun says what it is ("dating mentors", "dating photo tips")."""
        for text in ("Would really like a dating partner around Kendal.", "Keen on a dating partner who sails.",
                     "Open to dating women near Kendal.", "Ready to start dating again in Kendal."):
            self.assertEqual(parse_intent(text).kind, "dating", text)
            self.assertEqual(agent.draft_from_message(text, "Sam", "30-34").get("kind"), "dating", text)
        for text in ("Looking for dating mentors in Kendal.", "Want dating photo tips from a pro in Kendal.",
                     "Looking for help writing dating bios for a small agency."):
            self.assertIsNone(parse_intent(text).kind, text)
            self.assertNotEqual(agent.draft_from_message(text, "Sam", "30-34").get("kind"), "dating", text)

    def test_dating_a_person_described_first_is_still_dating(self):
        """"Dating" as a verb whose object is a person with describing words first stays dating: a person noun after
        up to three words that aren't grammar words, or a describing word made from a verb right after it. A noun it
        describes is still set aside."""
        for text in ("Happy to try dating shorter guys near Leeds.", "Curious about dating quiet, bookish women.",
                     "Open to dating widowed men in Bath.", "Fine with dating much older people, honestly."):
            self.assertEqual(parse_intent(text).kind, "dating", text)
            self.assertEqual(agent.draft_from_message(text, "Sam", "30-34").get("kind"), "dating", text)
        for text in ("Looking for dating profile writers in Leeds.", "Want dating chat ideas for a podcast.",
                     "Looking for dating app reviewers in Bath."):
            self.assertIsNone(parse_intent(text).kind, text)

    def test_a_for_after_what_someone_has_describes_them(self):
        """After a "with a ..." that says what the person has, only a purpose said with "to" is a task: a "for ..."
        belongs to the noun before it and describes them. Directly after who, or after where they are, a
        "for ..." is still a task."""
        for text in ("Would like to meet a man with an appetite for the theatre in York.",
                     "Hoping to meet a woman with a hunger for the open road.",
                     "Looking to meet a man with a nose for a bargain and a big laugh."):
            self.assertEqual(parse_intent(text).kind, "dating", text)
            self.assertEqual(agent.draft_from_message(text, "Sam", "30-34").get("kind"), "dating", text)
        for text in ("Looking for a man with a truck to shift some furniture.",
                     "Looking for women for our netball team in Derby.",
                     "Looking for a man near Bath for a garden job."):
            self.assertIsNone(parse_intent(text).kind, text)

    def test_an_activity_with_a_man_or_a_woman_in_it_is_not_dating(self):
        """Who they'd like to do something with isn't a date: these are read as not dating (None), and
        their phrases decide what they are for."""
        for text in ("Looking for a climbing partner in Osaka, a man or a woman.",
                     "Want to meet a woman to run with on weekends.",
                     "Looking for a female maths tutor in Kyoto.",
                     "Looking for a flatmate in London, men or women.",
                     "Looking for a woman to restore old clocks with in Porto.",
                     "Hoping to find men or women to sing barbershop with in Leeds."):
            self.assertIsNone(parse_intent(text).kind, text)

    def test_what_you_say_about_yourself_is_not_who_you_want(self):
        self.assertEqual(parse_intent("I'm a woman looking for a man in Lisbon.").seeking, ("man",))
        self.assertEqual(parse_intent("Single woman, 34, looking for a kind man in Osaka.").seeking, ("man",))
        self.assertEqual(parse_intent("As a gay man I'd like to meet men in Berlin for dating.").seeking, ("man",))
        self.assertEqual(parse_intent("Looking for a relationship in Kyoto, my ex-husband moved away.").seeking, ())

    def test_the_shown_headline_is_read_with_the_description(self):
        text = "I'd like to meet someone kind in Osaka who likes jazz."
        self.assertIsNone(parse_intent(text).kind)
        self.assertEqual(parse_intent(text, "Looking for a long-term partner").kind, "dating")
        # The synthetic people's headlines never change what their descriptions say: dating or not.
        for p in generate(300, 11):
            if not p.truth.bad_intent:
                expected = "dating" if p.truth.kind == "dating" else None
                self.assertEqual(parse_intent(p.intent_text, p.values.get("headline", "")).kind, expected, p.intent_text)

    def test_a_service_is_not_refused_as_dating_by_the_agent_checks(self):
        args = {"kind": "other", "exactness": 0.6, "intent_text": "Need a man with a van to help me move in London.",
                "fields": [{"key": "city", "values": ["London"], "visibility": SHOWN},
                           {"key": "seeking", "values": ["a removals van driver"], "visibility": SHOWN},
                           {"key": "offering", "values": ["a removals customer"], "visibility": SHOWN},
                           {"key": "headline", "values": ["Looking for a man with a van"], "visibility": SHOWN}]}
        draft, problems, _ = build_draft(args, "Sam", "30-34")
        self.assertEqual(problems, [])
        self.assertIsNotNone(draft)


class DecadeAges(unittest.TestCase):
    def ages(self, text):
        return parse_intent(f"Looking for a man in Osaka, {text}.").age_range

    def test_decades_and_rough_ages_map_onto_age_bands(self):
        # AGE_BANDS: 0 18-24, 1 25-29, 2 30-34, 3 35-39, 4 40-49, 5 50+
        cases = {
            "early 30s": (2, 2), "mid 30s": (2, 3), "late 30s": (3, 3), "mid-thirties": (2, 3),
            "in their 30s": (2, 3), "30s": (2, 3), "thirties": (2, 3), "late twenties": (1, 1),
            "30-something": (2, 3), "around 30": (1, 2), "about 45": (4, 4), "early 20s": (0, 0),
            "in his 40s": (4, 4), "50s": (5, 5), "late 20s to early 30s": (1, 2),
            # The ways already understood still are.
            "aged 25 to 34": (1, 2), "between 30 and 39": (2, 3), "roughly 30-39": (2, 3),
            "aged 40 or older": (4, 5), "30+": (2, 5), "under 35": (0, 2),
        }
        for text, expected in cases.items():
            self.assertEqual(self.ages(text), expected, text)
        # A follow-up answer, added to the end of a description.
        self.assertEqual(parse_intent("I'd like to meet women in Osaka for someone to date. Aged 25 to 39.").age_range,
                         (1, 3))

    def test_a_decade_is_an_age_only_where_the_sentence_makes_it_one(self):
        """After "in his / her / their" or "aged", or as a phrase of its own (between commas, at the end, or before
        a "who" or "with" saying more about the person). A decade that describes anything else is no age,
        whatever it describes: no list of what a decade can describe."""
        for text, expected in (("in his fifties", (5, 5)), ("late 40s who reads a lot", (4, 4)),
                               ("mid-twenties with a dog", (0, 1)), ("thirties or forties", (2, 4)),
                               ("roughly late 20s", (1, 1))):
            self.assertEqual(self.ages(text), expected, text)
        for text in ("who restores 70s motorbikes", "who grew up in the sixties", "fan of the eighties",
                     "with a 50s-style kitchen", "who quotes 90s sitcoms, kind"):
            self.assertIsNone(self.ages(text), text)

    def test_a_decade_after_the_person_wanted_after_of_or_after_roughly_is_an_age(self):
        """Directly after the person they want (perhaps after a comma), after "of", and after a word for roughly
        anywhere, as "around 30" is read. A decade followed by a word it describes is still no age, and a man or a
        woman named before they say what they want is the person writing."""
        for text, expected in (("Hoping to meet a lady late 50s near the coast.", (5, 5)),
                               ("Seeking a partner early 40s with a calm temper.", (4, 4)),
                               ("Looking for a woman of forties or fifties.", (4, 5)),
                               ("Want to meet a gentleman close to sixties.", (5, 5)),
                               ("Hoping to find guys mid 20s to early 30s in Leeds.", (0, 2)),
                               ("Looking to meet a man approximately 40s and kind.", (4, 4))):
            self.assertEqual(parse_intent(text).age_range, expected, text)
        for text in ("Looking for a man who is a fan of 70s cinema.",
                     "Looking to meet a woman who reads about 90s pop.",
                     "Looking for a man with a 60s-era camper van.",
                     "Looking for a woman who collects records of 50s jazz.",
                     "Woman 40s looking for a man.", "Man 40s seeking a kind woman."):
            self.assertIsNone(parse_intent(text).age_range, text)

    def test_a_run_of_decades_is_read_whole(self):
        """After "of", a word for roughly or the person wanted, a run of decades ("60s, 70s and 80s") is read whole:
        a word after its last decade that it describes makes it no age, however the decades are joined."""
        for text in ("Looking for a woman who is a fan of 20s and 30s jazz.",
                     "Hoping to meet a man to chat about 50s, 60s and 70s motor racing with.",
                     "Looking for a man, 60s or 70s arcade gamer like me.",
                     "Hoping to meet a man about 30s to 40s cartoons."):
            self.assertIsNone(parse_intent(text).age_range, text)
            self.assertIsNone(agent.wanted_ages(text, "25-29")[0], text)
        for text, expected in (("Looking for a woman of thirties and forties.", (2, 4)),
                               ("Hoping to meet a man about 30s or 40s, kind.", (2, 4)),
                               ("Looking for a man, 30s, 40s or 50s, who walks.", (2, 5))):
            self.assertEqual(parse_intent(text).age_range, expected, text)

    def test_a_decade_next_to_the_person_wanted_is_read_however_it_is_joined(self):
        """In the sentence where they say what they want, a decade next to the person wanted is an age: after a
        comma, a dash or a bracket, after a hedge ("probably"), after "in" or "in the", or directly before them; a
        "+" after it is a lower bound. A man or a woman described in a sentence of its own is the person writing."""
        for text, expected in (("Hoping to meet a woman, probably early 50s, who gardens.", (5, 5)),
                               ("Looking for a man (mid 30s) to go to gigs with.", (2, 3)),
                               ("Would like to meet a guy – late 20s – who cooks.", (1, 1)),
                               ("Hoping to meet a man in mid 40s.", (4, 4)),
                               ("Seeking a lady in the forties.", (4, 4)),
                               ("Looking for a fifty-something man in Kendal.", (5, 5)),
                               ("Hoping to date 30-something women near Kendal.", (2, 3)),
                               ("Looking for a woman 30s+ who swims.", (2, 5))):
            self.assertEqual(parse_intent(text).age_range, expected, text)
            self.assertIsNotNone(agent.wanted_ages(text, "25-29")[0], text)
        for text in ("Hoping to meet a kind woman. Me: guy early 30s, loves films.",
                     "Seeking a woman to hike with. About me: man mid 40s.",
                     "Looking for a man in York. Lady 50s here who dances."):
            self.assertIsNone(parse_intent(text).age_range, text)
        self.assertEqual(parse_intent("Looking for a man, ideally 50s, in York.").age_range, (5, 5))

    def test_a_long_run_of_decades_is_read_in_time_proportional_to_it(self):
        """Each run of decades is found once and read by the words around it, and every join between two decades
        can be read only one way, so a long hostile text (repeated decades, joins, hedges or dashes) takes
        milliseconds, not the exponential or quadratic time a regex that re-reads a run from each decade would."""
        import time
        for unit in ("30s, ", "30s and ", "early 30s-", "thirty-something, ", "ideally ", "a man - ", "40s+ ",
                     "30-something ", "a man. ", "(30s "):
            text = "Looking for a man " + unit * (8000 // len(unit)) + "40s."
            started = time.perf_counter()
            parse_intent(text)
            agent.wanted_ages(text, "25-29")
            self.assertLess(time.perf_counter() - started, 5.0, unit)

    def test_the_default_age_range_is_never_used_when_a_decade_was_said(self):
        """However a decade is said where it is an age, it is read, and the offline agent records it (wants_age)
        instead of saying she named none: matching itself reads only what is recorded, never the words."""
        contexts = ("Hoping to meet a man {} who sails.", "Hoping to meet a man, {}, in Bath.",
                    "Hoping to meet someone {} near Bath.", "Looking for a partner of {}.",
                    "Looking for a man roughly {}.", "Looking for a man in his {}.", "Looking for a man aged {}.",
                    "Hoping to meet a man, ideally {}, who sails.", "Hoping to meet a man - {} - in Bath.",
                    "Hoping to meet a man in {} near Bath.", "Hoping to meet a man ({}) near Bath.",
                    "Hoping to meet a {} man near Bath.")
        decades = {"early 40s": (4, 4), "mid-forties": (4, 4), "40-something": (4, 4), "40s or 50s": (4, 5)}

        def listing(pid, text, gender, band, wants_gender, wants_age=None):
            fields = [Field("first_name", pid, SHOWN, False), Field("city", "Bath", SHOWN, False),
                      Field("country", "United Kingdom", SHOWN, False), Field("kind", "dating", SHOWN, False),
                      Field("gender", gender, SHOWN, False), Field("age_band", band, SHOWN, False),
                      Field("wants_gender", (wants_gender,), SHOWN, False), detail("interests", "sea swimming")]
            if wants_age:
                fields.append(Field("wants_age", wants_age, SHOWN, False))
            return Listing(pid, text, 0.6, tuple(fields), "t")

        for context in contexts:
            for decade, bands in decades.items():
                text = context.format(decade)
                her = listing("her", text, "woman", "25-29", "man")
                self.assertEqual(read_listing(text, ShownView(her).get).age_range, bands, text)
                self.assertNotEqual(read_listing(text, ShownView(her).get).age_range, default_age_range("25-29"))
                ages, note = agent.wanted_ages(text, "25-29")
                self.assertIsNotNone(ages, text)
                self.assertIsNone(note, text)
                # Matching reads only what her agent records (wants_age), never her words.

    def test_your_own_age_is_not_the_age_you_want(self):
        self.assertIsNone(parse_intent("I'm 34 and looking for a man in Osaka.").age_range)
        self.assertIsNone(parse_intent("Single woman, 34, looking for a kind man in Osaka.").age_range)
        self.assertEqual(parse_intent("I'm in my early 30s, looking for a man in his 40s.").age_range, (4, 4))


def dating_listing(pid, intent, gender, band, exactness=0.6, gender_visibility=SHOWN, band_shown=True):
    fields = [Field("first_name", pid, SHOWN, False), Field("city", "Osaka", SHOWN, False),
              Field("country", "Japan", SHOWN, False), Field("gender", gender, gender_visibility, False),
              detail("interests", "jazz"), detail("free time", "weekends")]
    if band_shown:
        fields.append(Field("age_band", band, SHOWN, False))
    return Listing(pid, intent, exactness, tuple(fields), "t")


def met(a: Listing, b: Listing) -> bool:
    """Is a's intent met by b?"""
    return hard_met(parse_intent(a.intent_text), ShownView(a), parse_intent(b.intent_text), ShownView(b))


class NoAgeRangeSaid(unittest.TestCase):
    """Something you didn't say is not a strict preference (as with any detail): with no age range, you're
    open to one age band either side of your own."""

    # Like the synthetic listing in the reported case: no age range at all.
    NO_AGES = "I'd like to meet women in Osaka for someone to date."

    def test_the_default_is_one_band_either_side(self):
        self.assertEqual(default_age_range("30-34"), (1, 3))
        self.assertEqual(default_age_range("18-24"), (0, 1))
        self.assertEqual(default_age_range("50+"), (4, 5))
        self.assertEqual(default_age_range(None), (0, 5))  # no shown age band: any adult
        self.assertEqual((ages_text((1, 3)), ages_text((4, 5))), ("25 to 39", "40 or older"))

    def test_a_listing_with_no_age_range_matches_people_near_its_own_age(self):
        him = dating_listing("him", self.NO_AGES, "man", "30-34")
        for band, ok in [("25-29", True), ("30-34", True), ("35-39", True), ("18-24", False), ("40-49", False)]:
            her = dating_listing("her", "Looking for a relationship with a man in Osaka, aged 18 to 99.", "woman", band)
            self.assertEqual(met(him, her), ok, band)

    def test_both_ways_with_the_reported_request(self):
        him = dating_listing("him", self.NO_AGES, "man", "30-34")
        her = dating_listing("her", "Looking to meet a man in Osaka, around early 30s, who's into photography and jazz.",
                             "woman", "30-34")
        self.assertTrue(met(him, her) and met(her, him))
        # Her request names an age range, so it is strict about it: a man of 40 isn't what she asked for.
        self.assertFalse(met(her, dating_listing("older", self.NO_AGES, "man", "40-49")))

    def test_exactness_slack_still_applies(self):
        her = dating_listing("her", "Looking for a relationship with a man in Osaka, aged 18 to 99.", "woman", "40-49")
        self.assertFalse(met(dating_listing("him", self.NO_AGES, "man", "30-34", exactness=0.6), her))
        self.assertTrue(met(dating_listing("him", self.NO_AGES, "man", "30-34", exactness=0.3), her))

    def test_no_shown_age_band_means_any_adult(self):
        him = dating_listing("him", self.NO_AGES, "man", "30-34", band_shown=False)
        for band in ("18-24", "50+"):
            self.assertTrue(met(him, dating_listing("her", "Looking for a man in Osaka for dating.", "woman", band)))

    def test_people_who_opted_in_are_still_asked_to_narrow_it(self):
        w, board = warden(), Marketboard()
        from dataclasses import replace
        base = dating_listing("him", self.NO_AGES, "man", "30-34")
        listing = replace(base, notify_questions=True, fields=base.fields + (
            Field("kind", "dating", SHOWN, False), Field("wants_gender", ("woman",), SHOWN, False)))
        self.assertTrue(w.admit(Person("him", True, "30-34", "t", gender_on(listing)), listing, board).accepted)
        followups = ai_matcher().match(board).followups
        self.assertIn("age_range", [f.question_id for f in followups if f.person_id == "him"])

    def test_the_batch_run_stays_precise(self):
        """Truth keeps each synthetic person's real range; people who didn't state one and weren't
        asked are matched by the default, and proposals stay right by that truth."""
        result = run(n=300, seed=7)
        dating = result["metrics"]["by_kind"]["dating"]
        self.assertGreaterEqual(dating["precision"], 0.95)
        self.assertGreaterEqual(result["metrics"]["precision"], 0.95)
        self.assertGreaterEqual(result["metrics"]["coverage"], 0.85)


class YourGender(unittest.TestCase):
    def test_a_hidden_gender_never_decides_but_anyone_can_still_match_you(self):
        wants_a_man = dating_listing("a", "Looking for a relationship with a man in Osaka, aged 25 to 39.", "woman", "30-34")
        open_to_anyone = dating_listing("b", "Looking for a relationship with anyone in Osaka, aged 25 to 39.",
                                        "woman", "30-34")
        hidden = dating_listing("c", "Looking for a relationship with a woman in Osaka, aged 25 to 39.", "man", "30-34",
                                gender_visibility=HIDDEN)
        self.assertFalse(met(wants_a_man, hidden))  # his hidden gender can't count for her request
        self.assertTrue(met(open_to_anyone, hidden))  # she doesn't need to know it

    def test_own_gender_is_picked_up_from_what_people_type(self):
        cases = {"I'm a woman": "woman", "I am non-binary": "nonbinary", "I'm nonbinary": "nonbinary",
                 "As a 34 year old gay man, I'd like...": "man", "I'm female": "woman", "I'm a straight guy": "man",
                 "I'm looking for a man": None, "I'm into jazz": None}
        for text, gender in cases.items():
            self.assertEqual(own_gender(text), gender, text)
            # The instant profile never takes it from what they type: it comes from their ID check.
            self.assertNotIn("gender", agent.quick_facts(text), text)

    def test_the_rule_based_agent_never_asks_for_gender_it_comes_from_the_id_check(self):
        def row(draft):
            return next(f for f in draft["fields"] if f["key"] == "gender")
        draft = agent.draft_from_message("Looking to meet a man in Osaka, early 30s, who's into jazz.", "Mika", "30-34",
                                         gender="woman")
        self.assertEqual(draft["kind"], "dating")
        self.assertEqual((row(draft)["value"], row(draft)["fixed"]), ("woman", True))  # on the profile, can't be edited
        self.assertFalse(any("gender" in n.lower() for n in draft["notes"]), draft["notes"])
        # What they type never changes it: the ID check's gender is what the listing says.
        draft = agent.draft_from_message("I'm a man looking for a relationship with anyone in Kyoto.", "Rei", "25-29",
                                         gender="nonbinary")
        self.assertEqual(row(draft)["value"], "nonbinary")
        self.assertTrue(any("you're open to 18 to 34" in n for n in draft["notes"]))  # no age range said
        # A listing that isn't dating carries no gender at all.
        draft = agent.draft_from_message("Looking for a climbing partner in Osaka.", "Rei", "25-29", gender="nonbinary")
        self.assertNotIn("gender", [f["key"] for f in draft["fields"]])
        # Without an ID check (a fixture), it is never asked for either.
        draft = agent.draft_from_message("Looking to meet a man in Osaka, early 30s.", "Mika", "30-34")
        self.assertFalse(any("gender" in n.lower() for n in draft["notes"]), draft["notes"])

    def test_the_model_agent_is_told_their_gender_never_asks_and_hidden_stays_hidden(self):
        from belong.agent_llm import SYSTEM_PROMPT, who_line
        for said in ('"wants_gender"', '"wants_age"', "around my age", "a hidden gender can't help others find them",
                     "never ask for any of them"):
            self.assertIn(said, SYSTEM_PROMPT)
        self.assertNotIn("ask plainly", SYSTEM_PROMPT)
        self.assertIn("gender woman", who_line("Mika", "30-34", "woman"))
        args = {"kind": "dating", "exactness": 0.6,
                "intent_text": "Looking to meet a man in Osaka, around early 30s, who's into photography and jazz.",
                "fields": [{"key": "city", "values": ["Osaka"], "visibility": SHOWN}]}
        draft, problems, _ = build_draft(args, "Mika", "30-34", gender="woman")
        self.assertEqual(problems, [])
        # Her gender is on the draft from the ID check, shown by default, and nothing asks for it.
        gender = next(f for f in draft["fields"] if f["key"] == "gender")
        self.assertEqual((gender["value"], gender["visibility"], gender["fixed"]), ("woman", SHOWN, True))
        self.assertFalse(any("gender" in m and "wants_gender" not in m for m in draft["missing"]), draft["missing"])
        # Who and what ages are recorded by the agent, worked out from what she said ("early 30s").
        self.assertTrue(any("wants_gender" in m for m in draft["missing"]))
        self.assertTrue(any("wants_age" in m and "open to 25 to 39" in m for m in draft["missing"]))
        args["fields"] += [{"key": "wants_gender", "values": ["man"], "visibility": SHOWN},
                           {"key": "wants_age", "values": ["30-33"], "visibility": SHOWN}]
        draft, problems, _ = build_draft(args, "Mika", "30-34", gender="woman")
        self.assertFalse(any("wants_" in m for m in draft["missing"]))
        # An agent that writes another gender is told it stays the account's; only hidden is the person's choice.
        args["fields"].append({"key": "gender", "values": ["man"], "visibility": HIDDEN})
        draft, problems, notes = build_draft(args, "Mika", "30-34", gender="woman")
        self.assertEqual(problems, [])
        gender = next(f for f in draft["fields"] if f["key"] == "gender")
        self.assertEqual((gender["value"], gender["visibility"]), ("woman", HIDDEN))
        self.assertTrue(any("gender is an account fact" in n for n in notes))
        self.assertTrue(any("fewer matches" in n for n in notes))


PAGE = (Path(__file__).resolve().parent.parent / "belong" / "web" / "demo.html").read_text()


def _js(name: str, page: str = None) -> str:
    """One top-level function or constant from the phone page's script (or another page's, given), by brackets
    (tests/helpers.js_part)."""
    return js_part(name, page if page is not None else PAGE)


class Checklist(unittest.TestCase):
    """The profile's checklist on the phone (demo.html), run with node."""

    def run_checklist(self, cases):
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        code = "\n".join(_js(n) for n in ("const hasValue", "const spanOf", "const agesText", "const CLIENT_WORDS",
                                          "const FILLER", "const words", "function sides", "function draftValues",
                                          "function layoutFor", "function lookingFor", "function checklist"))
        code += f"\nconsole.log(JSON.stringify({json.dumps(cases)}.map(([c, l]) => checklist(c, l))));"
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(code)
        out = subprocess.run([node, f.name], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def case(self, message, **change):
        draft = agent.draft_from_message(message, "Mika", "30-34")
        for f in draft["fields"]:
            if f["key"] in change:
                f["value"], f["visibility"] = change[f["key"]]
        return [{"draft": draft}, {"wants": agent.dating_wants(draft)}]

    def test_dating_needs_who_you_want_and_their_age_and_says_why_and_never_asks_your_gender(self):
        no_gender = self.case("Looking to meet a man in Osaka, who's into jazz.")
        with_suggestions = self.case("Looking to meet a man in Osaka, who's into jazz.")
        with_suggestions[0]["draft"]["suggestions"] = [{"label": "Your interests", "ask": "I'm into "}]
        shown = self.case("Looking to meet a man in Osaka, early 30s. I'm a woman.")
        hidden = self.case("Looking to meet a man in Osaka, early 30s.", gender=("woman", HIDDEN))
        nobody = self.case("Looking for someone special in Osaka.")  # dating, but who isn't said
        lists = self.run_checklist([no_gender, with_suggestions, shown, hidden, nobody])
        for items in lists[:2]:  # with or without the agent's own suggestions
            by = {i["label"]: i for i in items}
            self.assertTrue(by["Interested in"]["done"])
            self.assertNotIn("Your gender", by)  # it comes from the ID check: never asked for
            self.assertFalse(by["Their age"]["done"])
            self.assertIn("25–39", by["Their age"]["why"])
        by = {i["label"]: i for i in lists[2]}
        self.assertTrue(by["Their age"]["done"])  # "early 30s" is understood
        self.assertNotIn("Your gender", by)
        by = {i["label"]: i for i in lists[3]}
        self.assertTrue(by["Your gender"]["done"] and by["Your gender"]["warn"])  # hidden is allowed, and explained
        self.assertNotIn("ask", by["Your gender"])  # nothing to type: it isn't asked for
        self.assertIn("fewer matches", by["Your gender"]["why"])
        by = {i["label"]: i for i in lists[4]}
        self.assertFalse(by["Interested in"]["done"])
        self.assertIn("Female, Male, Other, or Anyone", by["Interested in"]["why"])


class ChecklistOnTheWebApp(Checklist):
    """The same checklist on the web app's profile (app.js), run with node: dating needs who (their age is optional), "early 30s"
    is understood, and the person's own gender is never asked for, shown or hidden (TRUST.md #55). The web app's
    checklist carries no "why" lines and no hidden-gender item (its agent says that in the chat), so those two
    phone-only assertions stay with Checklist."""

    def run_checklist(self, cases):
        from tests.helpers import run_js_parts
        return run_js_parts(("const hasValue", "const spanOf", "const agesText", "const CLIENT_WORDS", "const FILLER",
                             "const words", "function sides", "function draftValues", "function layoutFor",
                             "function lookingFor", "function checklist"),
                            f"console.log(JSON.stringify({json.dumps(cases)}.map(([c, l]) => checklist(c, l))));")

    def test_dating_needs_who_you_want_and_their_age_and_says_why_and_never_asks_your_gender(self):
        """On the web app Start matching needs who and where for dating (agent.still_needs); their age is asked for but
        optional (the listing's default ages stand in), so the checklist never counts it against a draft ready to start."""
        no_gender = self.case("Looking to meet a man in Osaka, who's into jazz.")
        with_suggestions = self.case("Looking to meet a man in Osaka, who's into jazz.")
        with_suggestions[0]["draft"]["suggestions"] = [{"label": "Your interests", "ask": "I'm into "}]
        shown = self.case("Looking to meet a man in Osaka, early 30s. I'm a woman.")
        hidden = self.case("Looking to meet a man in Osaka, early 30s.", gender=("woman", HIDDEN))
        nobody = self.case("Looking for someone special in Osaka.")  # dating, but who isn't said
        lists = self.run_checklist([no_gender, with_suggestions, shown, hidden, nobody])
        for items in lists[:2]:  # with or without the agent's own suggestions
            by = {i["label"]: i for i in items}
            self.assertTrue(by["Interested in"]["done"])
            self.assertTrue(by["Interested in"]["need"])
            self.assertFalse(by["Their age"]["done"])
            self.assertFalse(by["Their age"].get("need"))
            self.assertTrue(by["Their age"].get("optional"))
        by = {i["label"]: i for i in lists[2]}
        self.assertTrue(by["Their age"]["done"])  # "early 30s" is understood
        by = {i["label"]: i for i in lists[4]}
        self.assertFalse(by["Interested in"]["done"])
        for items in lists:  # it comes from the ID check: never asked for, shown or hidden
            self.assertNotIn("Your gender", {i["label"] for i in items})
            self.assertFalse(any("gender" in str(i.get("ask", "")).lower() for i in items), items)


class TheReportedCase(unittest.TestCase):
    """A person writes "Looking to meet a man in Osaka, around early 30s, who's into photography and
    jazz." A synthetic man in Osaka whose live listing names no age range is looking for women."""

    MESSAGE = "Looking to meet a man in Osaka, around early 30s, who's into photography and jazz."

    def introduced(self, message):
        s = DemoSession(seed=7, agent=None)
        s.verify("B", "Mika", born(31), "woman")
        s.agent_message("B", message)
        s.submit("B", fill(s.slots["B"].draft))
        self.assertTrue(s.slots["B"].entry["accepted"])
        for _ in range(10):
            s.run_matchmaker(quiet=True)
        others = {i.person_b if i.person_a == "demoB-1" else i.person_a for i in s.intros.values()
                  if "demoB-1" in (i.person_a, i.person_b)}
        no_ages = {pid for pid in others if pid in s.personas and parse_intent(s.board.listing(pid).intent_text).age_range is None}
        return s, others, no_ages

    def test_with_her_gender_shown_she_meets_a_synthetic_man_who_named_no_ages(self):
        # Her own interests, said of herself: what she says of the man is never read as hers (agent.listed_details).
        s, others, no_ages = self.introduced(self.MESSAGE + " I'm a woman and I like jazz too.")
        self.assertTrue(no_ages, others)
        self.assertIn("p003", no_ages)  # the reported listing: "I'd like to meet women in Osaka for someone to date."
        # Her phone shows what her agent understood: a man, "early 30s" in years, as matching reads it.
        # "said": what her description alone says, which matching reads if she hides those details.
        self.assertEqual(s.phone_state("B")["listings"][0]["wants"], {"genders": ["man"], "ages": [30, 33],
                                                                      "default": [25, 39],
                                                                      "said": {"genders": ["man"], "ages": [30, 34]}})
        self.assertTrue(s.room_state()["leak_report"]["ok"])

    def test_her_gender_comes_from_her_id_check_so_she_is_never_asked_and_men_looking_for_women_find_her(self):
        s, others, _ = self.introduced(self.MESSAGE + " I like jazz too.")  # never says she's a woman: her ID check did
        self.assertIn("p003", others)
        self.assertFalse(any("gender" in m["text"].lower() for m in s.slots["B"].chat if m["from"] == "agent"))
        self.assertEqual(s.board.listing("demoB-1").get("gender").value, "woman")


class InspectorShowsBatchRunAnswers(unittest.TestCase):
    def test_answers_to_the_runs_questions_are_marked_and_the_rest_is_as_in_the_live_demo(self):
        result = run(n=300, seed=7)
        answered = [r for r in result["people"] if r["answered_in_run"]]
        self.assertTrue(answered)
        demo = DemoSession(seed=7, agent=None)
        for r in result["people"]:
            if r["admitted"]:
                self.assertEqual(r["intent_as_entered"], demo.board.listing(r["id"]).intent_text, r["id"])
        for r in answered:
            self.assertEqual(f"{r['intent_as_entered']} {r['answered_in_run']}", r["intent_text"])
            self.assertTrue(re.fullmatch(r"Aged \d+ (to \d+|or older)\.", r["answered_in_run"]), r)
        page = (Path(__file__).resolve().parent.parent / "belong" / "web" / "index.html").read_text()
        self.assertIn("Batch-run answer", page)
        self.assertIn("p.answered_in_run", page)


if __name__ == "__main__":
    unittest.main()


class ExactAges(unittest.TestCase):
    """A stated range is checked against the age each person turns this year, from the birthday their band comes from
    (Person.age_years), kept hidden: only bands are shown (SPEC §5, TRUST.md #172). "lo-hi" meets people turning lo + 1
    to hi this year, both ways, after the Matchmaker AI's verdict; neither a wide net nor a close match widens it."""

    def test_the_rule_on_a_birthday_both_edges(self):
        from belong.schema import age_facts, ages_meet
        on = lambda birthday, span: ages_meet(span, *age_facts(birthday, 2026)[::-1])  # noqa: E731
        self.assertTrue(on("1985-11-20", (32, 42)))  # 41 now, born in November: 40 on 1 January, 41 all year after
        self.assertFalse(on("1983-02-02", (32, 42)))  # 43
        self.assertFalse(on("1999-04-04", (29, 38)))  # 27
        self.assertFalse(on("1983-10-10", (32, 42)))  # top edge: 42 in March, 43 in October
        self.assertTrue(on("1984-10-10", (32, 42)))  # 42 by the end of the year
        self.assertFalse(on("1994-01-15", (32, 42)))  # bottom edge: 32 since January, but 31 on 1 January
        self.assertTrue(on("1993-07-07", (32, 42)))
        self.assertFalse(ages_meet((35, 35), 35, "30-34") or ages_meet((35, 35), 36, "35-39"))  # one year: nobody
        # A range starting at 18 also meets someone turning 18 this year, so "18-18" is the one year that meets anyone.
        self.assertTrue(ages_meet((18, 18), 18, "18-24"))
        self.assertTrue(ages_meet((18, 25), 25, "18-24"))
        self.assertFalse(ages_meet((18, 25), 26, "25-29"))
        self.assertTrue(ages_meet((90, 99), 99, "50+"))  # the age is clamped at 99: someone older still reads 99

    def test_a_hidden_or_missing_band_never_meets_a_range_and_no_birthday_needs_the_whole_band(self):
        from belong.schema import AGE_BANDS, ages_meet, band_ages, band_could_meet
        self.assertFalse(ages_meet((30, 50), 40, None))
        self.assertFalse(ages_meet((30, 50), 40, ""))
        self.assertFalse(ages_meet((30, 50), True, "35-39"))  # a bool is not an age
        self.assertFalse(ages_meet((30, 50), 45, "35-39"))  # an age the band can't hold
        for band in AGE_BANDS:
            lo, hi = band_ages(band)[0], band_ages(band)[-1]
            for span in ((18, 99), (lo - 1, hi), (lo, hi), (lo - 1, hi - 1), (30, 40)):
                if span[0] < 18 or span[0] > span[1]:
                    continue
                self.assertEqual(ages_meet(span, None, band), all(ages_meet(span, a, band) for a in band_ages(band)))
                self.assertEqual(band_could_meet(span, band), any(ages_meet(span, a, band) for a in band_ages(band)))

    def _board(self, *rows, exactness=0.6, close=False):
        from tests.helpers import warden
        w, board = warden(), Marketboard()
        for pid, gender, band, years, wants, ages in rows:
            fields = (Field("first_name", pid, SHOWN, False), Field("city", "Bergen", SHOWN, False),
                      Field("country", "Norway", SHOWN, False), Field("gender", gender, SHOWN, False),
                      Field("age_band", band, SHOWN, False), Field("kind", "dating", SHOWN, False),
                      Field("wants_gender", (wants,), SHOWN, False)) + \
                ((Field("wants_age", ages, SHOWN, False),) if ages else ())
            listing = Listing(pid, "Hoping to meet someone for dinners and long walks.", exactness, fields,
                              "2026-10-12T09:00:00Z", notify_close=close)
            assert w.admit(Person(pid, True, band, "t", gender, age_years=years), listing, board).accepted, pid
        return w, board

    def _pairs(self, board):
        return {frozenset((p.person_a, p.person_b)) for p in ai_matcher().match(board).proposals}

    def test_matching_checks_both_ways_after_the_verdict(self):
        # She turns 54 this year and wants men 47-58; each man wants women 47-58.
        rows = [("her", "woman", "50+", 54, "man", "47-58"), ("in", "man", "50+", 53, "woman", "47-58"),
                ("out", "man", "50+", 59, "woman", "47-58"), ("edge", "man", "40-49", 47, "woman", "47-58"),
                ("picky", "man", "50+", 52, "woman", "47-53")]  # she is 54: his range leaves her out
        _, board = self._board(*rows)
        got = self._pairs(board)
        self.assertIn(frozenset(("her", "in")), got)
        for other in ("out", "edge", "picky"):
            self.assertNotIn(frozenset(("her", other)), got, other)

    def test_close_matches_and_a_wide_net_dont_widen_a_range(self):
        rows = [("her", "woman", "25-29", 29, "man", "24-31"), ("in", "man", "30-34", 31, "woman", "24-31"),
                ("out", "man", "30-34", 32, "woman", "24-31")]
        _, board = self._board(*rows, exactness=0.2, close=True)
        got = self._pairs(board)
        self.assertIn(frozenset(("her", "in")), got)
        self.assertNotIn(frozenset(("her", "out")), got)

    def test_no_range_said_keeps_the_default_of_one_band_either_side(self):
        rows = [("her", "woman", "30-34", 33, "man", None), ("near", "man", "35-39", 40, "woman", None),
                ("far", "man", "40-49", 41, "woman", None)]
        _, board = self._board(*rows)
        got = self._pairs(board)
        self.assertIn(frozenset(("her", "near")), got)  # the band next to hers, whatever his age in it
        self.assertNotIn(frozenset(("her", "far")), got)

    def test_the_warden_checks_it_both_ways_and_fails_a_hidden_band(self):
        from belong.matching.contract import Proposal
        from belong.warden import dating_ages_met
        rows = [("her", "woman", "40-49", 45, "man", "32-42"), ("him", "man", "40-49", 41, "woman", "40-46"),
                ("old", "man", "40-49", 43, "woman", "40-46"), ("young", "man", "40-49", 42, "woman", "45-50")]
        w, board = self._board(*rows)
        L, Pp = board.listing, board.person
        self.assertTrue(dating_ages_met(L("her"), Pp("her"), L("him"), Pp("him")))
        self.assertFalse(dating_ages_met(L("her"), Pp("her"), L("old"), Pp("old")))  # 43 > 42
        self.assertFalse(dating_ages_met(L("her"), Pp("her"), L("young"), Pp("young")))  # his range: she was 44
        hidden = replace_field(L("him"), "age_band", HIDDEN)
        self.assertFalse(dating_ages_met(L("her"), Pp("her"), hidden, Pp("him")))
        proposal = Proposal("her", "old", True, True, 1.0, 1.0, 0.1, ("city",), ())
        self.assertIsNone(w.exit_introduction(proposal, board, board.changes))
        self.assertEqual(w.receipts[-1].check, "dating_ages_met")

    def test_two_ages_inside_one_band_are_judged_and_scored_alike(self):
        """The age never enters a score, an order or a request: two people of one band with different ages inside the
        range get the same requests, scores and proposals."""
        def run(years):
            _, board = self._board(("her", "woman", "50+", 54, "man", "47-58"),
                                   ("him", "man", "50+", years, "woman", "47-58"))
            m = ai_matcher()
            proposals = m.match(board).proposals
            return [(p.score, p.shown_score, p.reason_fields) for p in proposals], m.payloads
        self.assertEqual(run(52), run(56))


def replace_field(listing, key, visibility):
    from dataclasses import replace
    return replace(listing, fields=tuple(replace(f, visibility=visibility) if f.key == key else f
                                         for f in listing.fields))
