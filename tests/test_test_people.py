"""A local test server's simulated test people (server.load_test_people, DemoSession.add_test_people):
read from BELONG_TEST_PEOPLE only on a loopback host with no hosted server's setting, refused otherwise, nothing without it; each listing through the
Warden's entry check (a refused one skipped), matched with real accounts by the same rules, answering a match and chat
the way the demo's synthetic people do, and back after every reset. Sessions over stores in memory; no network."""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import tempfile
import unittest
from unittest import mock

from belong import probe, server
from belong.demo import DemoSession
from belong.schema import SHOWN


def person(name="Noor", wants="a chess partner", city="Lyon", **extra):
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": city, "seeking": wants, "offering": wants}.items()]
    return {"name": name, "gender": "woman", "birthday": probe.born(34),
            "listing": {"intent_text": f"Looking for {wants} in {city}.", "exactness": 0.6, "fields": rows}, **extra}


class AlwaysYes(random.Random):
    def random(self):
        return 0.0


class StubModel:
    def __init__(self):
        self.calls = []

    def chat_json(self, system, messages, schema):
        self.calls.append((system, messages))
        return {"reply": "Hello from the stub.", "react": ""}


def quiet(fn, *args, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kw)
    return result, out.getvalue()


class LoadingTheFile(unittest.TestCase):
    def setUp(self):
        self.s = probe._real_world(5)
        fd, self.path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump({"people": [person()]}, f)

    def tearDown(self):
        os.unlink(self.path)
        self.s.store.close()

    def test_loaded_on_any_host_hosted_included(self):
        for host, env in [("127.0.0.1", {}), ("0.0.0.0", {}), ("127.0.0.1", {"BELONG_HOSTS": "belong.one", "BELONG_DB": "x"})]:
            s = probe._real_world(5)
            n, said = quiet(server.load_test_people, s, host, {"BELONG_TEST_PEOPLE": self.path, **env})
            self.assertEqual(n, 1, (host, env))
            self.assertIn("Test people: 1 simulated people added", said)
            self.assertEqual(list(s.test_people.values()), ["Noor"])
            self.assertIn("test1", s.board)
            s.store.close()

    def test_a_gzipped_file_is_read(self):
        import gzip
        with open(self.path, "rb") as f:
            raw = f.read()
        gz = self.path + ".gz"
        with open(gz, "wb") as f:
            f.write(gzip.compress(raw))
        try:
            n, _ = quiet(server.load_test_people, self.s, "0.0.0.0", {"BELONG_TEST_PEOPLE": gz})
            self.assertEqual(n, 1)
        finally:
            os.unlink(gz)

    def test_off_turns_them_all_off_even_the_packaged_file(self):
        n, said = quiet(server.load_test_people, self.s, "0.0.0.0", {"BELONG_TEST_PEOPLE": "off"})
        self.assertEqual((n, self.s.test_people, self.s.board.listings()), (0, {}, []))
        self.assertIn("off", said)

    def test_unset_reads_the_packaged_file_and_nothing_once_it_is_removed(self):
        packaged = os.path.join(os.path.dirname(server.__file__), "_test_people_check.json")
        with open(self.path, "rb") as f, open(packaged, "wb") as g:
            g.write(f.read())
        try:
            with mock.patch.object(server, "PRE_ALPHA_TEST_PEOPLE", "_test_people_check.json"):
                n, _ = quiet(server.load_test_people, self.s, "0.0.0.0", {})
            self.assertEqual(n, 1)
        finally:
            os.unlink(packaged)
        fresh = probe._real_world(7)
        for setting in ("", "_no_such_file.json"):
            with mock.patch.object(server, "PRE_ALPHA_TEST_PEOPLE", setting):
                n, said = quiet(server.load_test_people, fresh, "0.0.0.0", {})
            self.assertEqual((n, said, fresh.test_people, fresh.board.listings()), (0, "", {}, []), setting)
        fresh.store.close()

    def test_a_session_never_reads_a_file_by_itself(self):
        with mock.patch.dict(os.environ, {"BELONG_TEST_PEOPLE": self.path}):
            fresh = probe._real_world(6)
        self.assertEqual((fresh.test_people, fresh.board.listings()), ({}, []))
        fresh.store.close()

    def test_the_packaged_people_all_pass_the_wardens_entry_check_with_color_last_names(self):
        import gzip
        path = os.path.join(os.path.dirname(server.__file__), server.PRE_ALPHA_TEST_PEOPLE)
        if not server.PRE_ALPHA_TEST_PEOPLE or not os.path.isfile(path):
            self.skipTest("no packaged test people")
        with open(path, "rb") as f:
            people = json.loads(gzip.decompress(f.read()))["people"]
        with self.s.lock:
            added, refused = self.s.add_test_people(people)
        self.assertEqual((added, refused), (len(people), []))
        self.assertTrue(all(len(p["name"].split()) == 2 for p in people))
        self.assertEqual(len({p["name"] for p in people}), len(people))


class TestPeople(unittest.TestCase):
    def setUp(self):
        self.s = probe._real_world(3)

    def tearDown(self):
        self.s.store.close()

    def test_a_refused_listing_is_skipped(self):
        bad = person(name="Ola")
        bad["listing"]["exactness"] = 7  # outside the schema: the Warden's entry check refuses it
        with self.s.lock:
            added, refused = self.s.add_test_people([bad, person(), "not a person"])
        self.assertEqual(added, 1)
        self.assertEqual([name for name, _ in refused], ["Ola", "test3"])
        self.assertEqual([l.person_id for l in self.s.board.listings()], ["test2"])
        with self.assertRaises(Exception):
            DemoSession(people=0, agent=None).add_test_people([person()])  # the demo has its own people

    def test_matches_a_real_account_answers_yes_and_says_hello_through_persona_chat(self):
        s = self.s
        with s.lock:
            s.add_test_people([person()])
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            self.assertTrue(s._board_is_real())
            s.run_matchmaker()
        self.assertEqual(len(s.intros), 1)
        intro = next(iter(s.intros.values()))
        self.assertIn("test1", (intro.person_a, intro.person_b))
        s.rng, s.llm = AlwaysYes(1), StubModel()
        s.decide(slot, intro.intro_id, True)
        self.assertTrue(s.warden.is_connected(intro.intro_id))  # the test person said yes by themselves
        self.assertEqual([m["from"] for m in s.threads[intro.intro_id]], ["test1"])
        self.assertEqual(s.threads[intro.intro_id][0]["text"], "Hello from the stub.")
        system, _ = s.llm.calls[0]
        self.assertIn("Noor", system)
        self.assertIn("simulated", system)
        s.send_message(slot, intro.intro_id, "Hi Noor, Saturday?")
        self.assertEqual(len(s.llm.calls), 2)
        self.assertEqual(s.threads[intro.intro_id][-1]["from"], "test1")
        mine = s.phone_state(slot)
        self.assertNotIn("test1", json.dumps(mine.get("listings")).replace(intro.intro_id, ""))
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])

    def test_without_a_model_the_built_in_reply(self):
        s = self.s
        with s.lock:
            s.add_test_people([person()])
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            s.run_matchmaker()
        intro = next(iter(s.intros.values()))
        s.rng = AlwaysYes(1)
        self.assertIsNone(s.llm)
        s.decide(slot, intro.intro_id, True)
        self.assertEqual(len(s.threads[intro.intro_id]), 1)

    def test_back_on_a_fresh_board_and_a_planted_listing_still_stops_matching(self):
        s = self.s
        with s.lock:
            s.add_test_people([person()])
            s.reset()
        self.assertEqual(list(s.test_people), ["test1"])
        self.assertIn("test1", s.board)
        from dataclasses import replace
        mine, who = s.board.listing("test1"), s.board.person("test1")
        s.warden.admit(replace(who, id="p990002"), replace(mine, person_id="p990002-1", owner_id="p990002"), s.board)
        err = io.StringIO()
        with s.lock, contextlib.redirect_stderr(err):
            self.assertFalse(s._board_is_real())
        self.assertIn("A25", [f["audit"] for f in s._leak_report()["findings"]])


def nearly_for_test_person(request):
    """A stand-in Matchmaker AI: the test person's own wants (a go teacher) are only nearly met ("close"); every other
    direction is a match."""
    ls = request["listings"]
    say = lambda e: "close" if e.get("looking_for") == "a go teacher" else "match"  # noqa: E731
    return {"pairs": [{"candidate": c, "focus_wants": say(ls[request["focus"]]), "candidate_wants": say(ls[c]),
                       "fit": 0.8} for c in request["candidates"]], "hunts_one_person": []}


nearly_for_test_person.answers_at_once = True


class AlwaysNo(random.Random):
    def random(self):
        return 0.99


class CloseMatchesForTestPeople(unittest.TestCase):
    """Every simulated test person's listing has close matches on (the owner's choice); real accounts' stay off."""

    def setUp(self):
        self.s = probe._real_world(4, judge=nearly_for_test_person)

    def tearDown(self):
        self.s.store.close()

    def close_match(self, rng):
        s = self.s
        tester = person(name="Noor", wants="a go teacher")
        tester["listing"]["fields"] = [f for f in tester["listing"]["fields"] if f["key"] != "offering"] + [
            {"key": "offering", "value": "a chess partner", "visibility": SHOWN},
            {"key": "employer", "value": "Quillmoor Works", "visibility": "hidden"}]
        with s.lock:
            s.add_test_people([tester])
            slot = probe._real_account(s, "Odile")
            lid = probe._real_listing(s, slot, "Odile", "a chess partner")
            s.rng = rng
            s.run_matchmaker()
        return slot, lid

    def test_close_matches_are_on_for_test_people_only(self):
        slot, lid = self.close_match(AlwaysYes(1))
        self.assertTrue(self.s.board.listing("test1").notify_close)
        self.assertFalse(self.s.board.listing("test1").notify_questions)
        mine = self.s.board.listing(lid)
        self.assertEqual((mine.notify_close, mine.notify_questions), (False, False))  # a real account's: still off
        self.assertEqual(self.s.slots[slot].listings[0].prefs["notify_close"], False)

    def test_a_close_match_to_a_test_person_is_answered_and_passed_on(self):
        s = self.s
        slot, lid = self.close_match(AlwaysYes(1))
        self.assertEqual(len(s.intros), 1)
        intro = next(iter(s.intros.values()))
        self.assertEqual(intro.one_way_to, "test1")  # only the test person's wants were nearly met
        self.assertIs(s.decisions.get((intro.intro_id, "test1")), True)  # answered by themselves, through _record
        self.assertIn(intro.intro_id, s.close_passed)  # the Warden's check at the yes passed it on
        phone = json.dumps(s.phone_state(slot))
        self.assertIn(intro.intro_id, phone)  # the real person now sees it, and decides for themselves
        self.assertNotIn("Quillmoor", phone)  # the test person's hidden detail is never shown
        self.assertFalse(s.warden.is_connected(intro.intro_id))
        s.decide(slot, intro.intro_id, True)
        self.assertTrue(s.warden.is_connected(intro.intro_id))
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])

    def test_a_passed_on_close_match_tells_the_real_person_and_drops_the_close_matches_question(self):
        s = self.s
        tester = person(name="Noor", wants="a go teacher")
        with s.lock:
            slot = probe._real_account(s, "Odile")
            lid = probe._real_listing(s, slot, "Odile", "a chess partner")
            s.run_matchmaker()
        mine = s.slots[slot].listings[0]
        self.assertIn("broaden", [q["question_id"] for q in mine.followups])  # no match yet: asked once
        self.assertIn("Want to include close matches?", json.dumps(s.phone_state(slot)))
        with s.lock:
            s.add_test_people([tester])
            s.rng = AlwaysYes(1)
            s.run_matchmaker()
        intro = next(iter(s.intros.values()))
        self.assertEqual(intro.one_way_to, "test1")
        self.assertIn(intro.intro_id, s.close_passed)
        self.assertNotIn("broaden", [q["question_id"] for q in mine.followups])  # no longer true, so gone
        self.assertIn("match", [m.get("notice") for m in mine.chat])  # told, as any match reaching them is
        phone = json.dumps(s.phone_state(slot))
        self.assertIn(intro.intro_id, phone)
        self.assertNotIn("Want to include close matches?", phone)

    def test_a_yes_after_the_close_matches_question_at_the_same_change_is_no_leak(self):
        """The real person is asked "include close matches?" in the same run a close match goes one way to the test
        person, who says yes later with the board unchanged: the question came first, so the audit finds nothing (a yes
        moves no board change; the order comes from how many questions had gone out when it was passed on)."""
        s, real_record, held = self.s, DemoSession._record, []

        def later(session, intro_id, listing_id, yes):  # the test person answers after the run, as a phone would
            if listing_id == "test1" and not held:
                held.append(intro_id)
                return None
            return real_record(session, intro_id, listing_id, yes)
        with mock.patch.object(DemoSession, "_record", later):
            self.close_match(AlwaysYes(1))
        broaden = [q for q in s.outputs["followups"] if q["question_id"] == "broaden"]
        self.assertTrue(broaden and held)
        changes = s.board.changes
        with s.lock:
            s._record(held[0], "test1", True)
        self.assertEqual((s.board.changes, s.close_passed[held[0]]), (changes, broaden[0]["board_change"]))
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])

    def test_r5_orders_a_pass_and_a_question_at_one_change(self):
        from belong import leaks
        intro = {"intro_id": "i1", "person_a": "L", "person_b": "M", "one_way_to": "M", "board_change": 2}
        question = {"person_id": "L", "question_id": "broaden", "board_change": 2}
        check = lambda after: leaks._broaden_seen_problems([intro], [question], {"i1": 2}, after)  # noqa: E731
        self.assertTrue(check({"i1": 0}))  # passed on before the question went: L knew of it
        self.assertFalse(check({"i1": 1}))  # passed on after it
        self.assertTrue(check(None))  # no record of the order: a pass at that change counts as before

    def test_a_test_persons_no_means_the_real_person_never_learns(self):
        s = self.s
        slot, lid = self.close_match(AlwaysNo(1))
        intro = next(iter(s.intros.values()))
        self.assertEqual(intro.one_way_to, "test1")
        self.assertIs(s.decisions.get((intro.intro_id, "test1")), False)
        self.assertNotIn(intro.intro_id, s.close_passed)
        self.assertNotIn(intro.intro_id, json.dumps(s.phone_state(slot)))
        self.assertNotIn("match", [m.get("notice") for m in s.slots[slot].listings[0].chat])  # never told
        with self.assertRaises(Exception):
            s.decide(slot, intro.intro_id, True)
        report = s._leak_report()
        self.assertTrue(report["ok"], report["findings"])


class CandidatesOnly(unittest.TestCase):
    """A test person's listing is never a focus listing: only a candidate for real people's listings. No pair of two
    test people and no question about one alone goes to the Matchmaker AI (a stub judge here); a pair of a real
    listing and a test person's is judged both ways and introduced through the Warden like any other."""

    def setUp(self):
        self.seen = []

        def judge(request):
            self.seen.append(request)
            return probe.agreeable_judge(request)
        self.s = probe._real_world(3, judge=judge)
        with self.s.lock:
            self.s.add_test_people([person(name=n) for n in ("Noor", "Ada", "Bea", "Cyd", "Dee", "Eve")])

    def tearDown(self):
        self.s.store.close()

    def test_only_real_listings_are_focus_listings_and_real_to_test_pairs_are_judged_both_ways(self):
        s = self.s
        with s.lock:
            slot = probe._real_account(s, "Odile")
            real = probe._real_listing(s, slot, "Odile", "a chess partner")
            s.run_matchmaker()
        tests = set(s.test_people)
        sent = s.matcher.sent_requests()
        self.assertTrue(sent)
        for item in sent:
            request, labels = item["request"], item["labels"]
            self.assertEqual(labels[request["focus"]], real)  # every request is about the real listing
            self.assertTrue(set(labels.values()) - tests)  # never test people alone or together
        hunts = [item for item in sent if not item["request"]["candidates"]]
        self.assertEqual([item["labels"][item["request"]["focus"]] for item in hunts], [real])
        self.assertEqual({p for pair in s.matcher.decisions for p in pair} - tests, {real})
        for pair, d in s.matcher.decisions.items():
            self.assertIn(real, pair)
            self.assertEqual((d["how"], d["judge"][:2]), ("judge", ("match", "match")))  # both directions judged
        self.assertEqual(len(s.matcher.decisions), len(tests))
        self.assertTrue(s.intros)  # through the Warden's introduction check
        self.assertTrue(all(real in (i.person_a, i.person_b) for i in s.intros.values()))
        self.assertTrue(s._leak_report()["ok"])

    def test_without_the_focus_rule_test_people_would_be_matched_with_each_other(self):
        """The control: it is the focus handed to the run that keeps them out. Matching the whole board (no focus)
        sends pairs of two test people and asks about each of them alone."""
        s = self.s
        with s.lock:
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            self.seen.clear()
            s.matcher.match(s.board)
        tests = set(s.test_people)
        self.assertTrue(any(set(item["labels"].values()) <= tests for item in s.matcher.sent_requests()))
        self.assertTrue(any(set(pair) <= tests for pair in s.matcher.decisions))

    def test_with_no_real_listing_nothing_is_sent(self):
        with self.s.lock, self.assertRaises(Exception):
            self.s.run_matchmaker()
        self.assertEqual(self.seen, [])

class LoadingFast(unittest.TestCase):
    """Adding tens of thousands of test people stays fast (server.load_test_people at start and on every reset): the
    entry check reads one person's own listings through the board's index (Marketboard.listings_of), never the whole
    board per listing, and every person still goes through every one of its checks."""

    def test_listings_of_is_the_board_filtered_by_owner_through_puts_updates_and_withdrawals(self):
        from dataclasses import replace
        from belong.matching.marketboard import Marketboard
        s = probe._real_world(4)
        with s.lock:
            s.add_test_people([person(name=n) for n in ("Noor", "Ada", "Bea")])
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            probe._real_listing(s, slot, "Odile", "a go partner")
        board = s.board
        copy = Marketboard()
        for l in board.listings():
            copy.put(board.person(l.person_id), l)
        moved = board.listings()[0]
        copy.put(board.person(moved.person_id), replace(moved, owner_id="someone else"))  # an owner that changed
        copy.withdraw(board.listings()[1].person_id)
        for b in (board, copy):
            owners = {l.owner for l in b.listings(include_withdrawn=True)} | {"nobody"}
            for o in owners:
                self.assertEqual(b.listings_of(o), [l for l in b.listings() if l.owner == o], o)
        s.store.close()

    def test_every_person_goes_through_every_entry_check_without_reading_the_whole_board(self):
        from unittest import mock
        from belong.matching.marketboard import Marketboard
        s = probe._real_world(5)
        people = [person(name=n) for n in ("Noor", "Ada", "Bea", "Cyd", "Dee", "Eve", "Fay", "Gus")]
        before = len(s.warden.receipts)
        calls = []
        real = Marketboard.listings
        with s.lock, mock.patch.object(Marketboard, "listings", lambda self, *a, **k: calls.append(1) or real(
                self, *a, **k)):
            added, refused = s.add_test_people(people)
        self.assertEqual((added, refused), (len(people), []))
        self.assertEqual(calls, [])  # no whole-board read per listing
        self.assertEqual(len(s.warden.receipts), before)  # their admissions are receipted apart, never kept
        checks = [r.check for r in s.warden.receipts_apart]
        for check in ("account", "listing_schema", "listing_id_owner", "sensitive_defaults", "specific_person",
                      "update_rate_limit"):
            self.assertEqual(checks.count(check), len(people), check)
        s.store.close()

if __name__ == "__main__":
    unittest.main()




class TheNewYear(unittest.TestCase):
    def test_test_people_move_with_the_year_and_stay_on_the_board(self):
        """Across 1 January a test person's band and age move like an account's (TRUST.md #172): one whose band moves
        has its listing re-checked by the Warden with the new band and stays on the board; one whose band stays has
        only its age moved, in the Warden's one yearly batch; the audit (A35) rebuilds both on its own."""
        import secrets
        from belong.accounts import AccountStore
        from belong.warden import Clock
        wall = Clock("2026-12-31T09:00:00")
        s = DemoSession(people=0, real=True, verify=False, seed=5, agent=None, store=AccountStore(":memory:"),
                        account_key=secrets.token_bytes(32), matchmaker=probe.agreeable_judge,
                        embedder=probe.stand_in_embedder, wall=wall)
        s.run_inline = True
        try:
            s.add_test_people([person(birthday="1991-06-10"), person("Lea", "a go partner", birthday="1990-03-03")])
            self.assertEqual(set(s.test_people), {"test1", "test2"})
            self.assertEqual((s.board.person("test1").age_band, s.board.person("test1").age_years), ("30-34", 35))
            self.assertEqual((s.board.person("test2").age_band, s.board.person("test2").age_years), ("35-39", 36))
            wall.advance(days=1)
            s.refresh_age_bands()
            self.assertIn("test1", s.board)
            self.assertEqual((s.board.person("test1").age_band, s.board.person("test1").age_years), ("35-39", 36))
            self.assertEqual(s.board.listing("test1").get("age_band").value, "35-39")
            self.assertEqual((s.board.person("test2").age_band, s.board.person("test2").age_years), ("35-39", 37))
            self.assertEqual([f for f in s._leak_report()["findings"] if f["audit"] == "A35"], [])
        finally:
            s.store.close()

    def test_an_introduction_held_back_with_a_test_person_reaches_neither_the_phone_nor_the_browser(self):
        """Held back (here at the daily limit), it would tell that a pair reached the Warden, which for dating means
        both ages fitted (TRUST.md #172): no receipt of it on the real person's phone, and no line of it in their
        browser's view of the log, even with nobody seated on the other side. The presenter's own log keeps it."""
        s = probe._real_world(5)
        try:
            with s.lock:
                s.add_test_people([person()])
                slot = probe._real_account(s, "Odile")
                probe._real_listing(s, slot, "Odile", "a chess partner")
                before = len(s.phone_state(slot)["receipts"])
                s.warden.approach_limit = 0
                s.run_matchmaker()
            self.assertTrue(s.held_back)
            added = [r["check"] for r in s.phone_state(slot)["receipts"][before:]]
            self.assertFalse({"proposal_mutual", "approach_limit", "dating_ages_met"} & set(added), added)
            view = s.presenter_view({slot: "you"})
            self.assertFalse([e for e in view["events"] if "held back" in e["title"]])
            self.assertTrue([e for e in s.presenter_view()["events"] if "held back" in e["title"]])
        finally:
            s.store.close()
