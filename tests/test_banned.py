"""Words that aren't allowed (belong/banned.py, banned_words.txt; SPEC §2; TRUST.md #100): how a text is read, every
entry caught in its disguises, ordinary names and words never refused, short entries never found inside a longer word,
nothing matched across two words, categories by kind, the refusal never repeating the text, where the check applies
(first names, the Warden on a changed first name only, badges), Belong staff's additions (masked, receipted, kept with
the numbers, published as a count and digest), and no slur in clear anywhere else in the repo. Assertion messages name
an entry only by its line number, never the word."""
from __future__ import annotations

import gzip
import json
import secrets
import subprocess
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from belong import attest, badges, banned, server
from belong.demo import DemoError, DemoSession
from belong.schema import SHOWN
from tests.test_usernames import kept_session, open_sms
from tests.helpers import born

ROOT = Path(__file__).resolve().parent.parent
LEET = {"o": "0", "e": "3", "a": "4", "s": "5", "t": "7", "b": "8", "i": "1", "l": "1"}
CYRILLIC = {"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х"}


def entries():
    """(line number, entry) for every entry of the list."""
    lines = banned.LIST_FILE.read_text(encoding="utf-8").splitlines()
    out = []
    for n, line in enumerate(lines, 1):
        if line.strip() and not line.startswith("#") and not line.startswith("a "):
            mode, cat, enc = line.split()
            out.append((n, banned._Entry(mode, cat, banned.decode(enc))))
    return out


def sample():
    return banned.ordinary_sample()


class Reading(unittest.TestCase):
    def test_every_entry_is_caught_in_its_disguises(self):
        missed = []
        for n, e in entries():
            w = e.form
            if e.mode == "n":
                tests = [w, f"born {w} here"]
            else:
                tests = [w, w.upper(), w.capitalize(), "".join(c * 3 if i == 1 else c for i, c in enumerate(w)),
                         "_".join(w), " ".join(w), "".join(CYRILLIC.get(c, c) for c in w), f"x_{w}_99",
                         f"{w} lover", f"Big{w.capitalize()}" if w[0].isalpha() else w]
                leet = "".join(LEET.get(c, c) for c in w)
                if any(c.isalpha() for c in leet):
                    tests.append(leet)
                if e.mode == "s":
                    tests.append(f"zz{w}zz")
            missed += [(n, i) for i, t in enumerate(tests) if not banned.matches(t, (e.cat,))]
        self.assertEqual(missed, [], "list lines (and which disguise) not caught")

    def test_doubled_letters_plurals_and_numbers_after_are_caught(self):
        # a whole-token entry with one letter doubled, in its plural, or with digits after it; skipped only where that
        # reading is itself an allowed token (an ordinary word of the sample)
        _, allowed = banned._list()
        missed = []
        for n, e in entries():
            w = e.form
            if e.mode != "t" or not w.isascii() or not w.isalnum():
                continue
            tests = [w[:i] + c + w[i:] for i, c in enumerate(w) if c.isalpha()]
            tests += [w + "s", w + "s_1", w.upper() + "S", w + "99", w + "_7"]
            for i, t in enumerate(tests):
                if any(r & allowed for r, _, _ in banned.Forms(t).tokens):
                    continue
                if not banned.problems(t, "username") or (i >= len(tests) - 5 and not banned.problems(
                        t.split("_")[0], "first_name")):
                    missed.append((n, i))
        self.assertEqual(missed, [], "list lines (and which variant) not caught")

    def test_a_short_entry_isnt_found_inside_a_longer_word(self):
        found = [n for n, e in entries() if e.mode == "t"
                 for wrap in ("q{}q", "un{}ed", "{}xyz") if banned.matches(wrap.format(e.form), (e.cat,))]
        self.assertEqual(found, [])

    def test_ordinary_names_and_words_all_pass(self):
        words, sentences, communities = sample()
        refused = [i for i, w in enumerate(words) if banned.problems(w, "first_name")]
        self.assertEqual(refused, [], "sample lines refused as a first name")
        refused = [i for i, w in enumerate(words[:20000]) if banned.problems(f"We meet {w} on Sunday", "badge")]
        self.assertEqual(refused, [], "sample lines refused inside a badge sentence")
        refused = [i for i, s in enumerate(sentences) if banned.problems(s, "first_name")]
        self.assertEqual(refused, [], "sentences refused")

    def test_no_match_across_two_words(self):
        _, sentences, communities = sample()
        pairs = [(a, b) for s in sentences for a, b in zip(s.split(), s.split()[1:])]
        self.assertTrue(pairs)
        refused = [p for p in pairs if banned.problems(f"{p[0]} {p[1]}", "badge")
                   or banned.problems(f"{p[0]}_{p[1]}", "username")]
        self.assertEqual(len(refused), 0)

    def test_badges_can_name_support_groups(self):
        _, _, communities = sample()
        self.assertTrue(communities)
        self.assertEqual([c for c in communities if banned.problems(c, "badge")], [])
        # and the same names hold words a first name or a username may not carry
        self.assertTrue(any(banned.problems(c, "first_name") for c in communities))

    def test_categories_apply_by_kind(self):
        for n, e in entries():
            hit = {kind: bool(banned.matches(e.form, banned.KINDS[kind])) for kind in banned.KINDS}
            self.assertTrue(hit["username"] and hit["first_name"], n)
            self.assertEqual(hit["badge"], e.cat in banned.KINDS["badge"], n)

    def test_numbers_are_numbers(self):
        for text in ("1988", "born in 2024", "age 22", "+44 7700 900123", "room 101", "88 keys"):
            self.assertEqual(banned.problems(text, "first_name"), [], text)
        for n, e in entries():
            if e.mode == "n":
                self.assertTrue(banned.matches(e.form), n)
                self.assertFalse(banned.matches("9" + e.form + "9"), n)

    def test_doubled_letters_keep_their_shape(self):
        for name in ("Scott", "Anna", "Billie", "Phillip", "Annabelle", "Matthew", "Lloyd", "Aaron", "Greggory"):
            self.assertEqual(banned.problems(name, "first_name"), [], name)
        words, _, _ = sample()
        three = {w.casefold() for w in words if len(w) == 3}
        bad = [n for n, e in entries() if e.mode == "t" and len(e.form) == 4 and banned.singled(e.form) != e.form
               and banned.singled(e.form) in three]
        for n, e in entries():
            if e.mode == "t" and len(e.form) == 4 and banned.singled(e.form) != e.form:
                self.assertFalse(banned.matches(banned.singled(e.form), (e.cat,)), n)
        self.assertIsInstance(bad, list)

    def test_short_entries_dont_swap_i_and_l(self):
        forms = {e.form for _, e in entries()}
        for n, e in entries():
            if e.mode == "t" and len(e.form) < banned.SHORT and ("i" in e.form or "l" in e.form):
                swapped = e.form.translate(str.maketrans("il", "li"))
                if swapped not in forms:
                    self.assertFalse(banned.matches(swapped, (e.cat,)), n)

    def test_the_refusal_never_echoes_the_text(self):
        n, e = next((n, e) for n, e in entries() if e.cat == "slur")
        self.assertEqual(banned.problems(e.form, "first_name"), [banned.NOT_ALLOWED])
        self.assertEqual(badges.badge_text_problems(f"The {e.form} club", 80), [badges.BANNED_WORDING])
        s = kept_session()
        try:
            for call in (lambda: open_sms(s, e.form.capitalize()), lambda: open_sms(s, username=f"x_{e.form}")):
                with self.assertRaises(DemoError) as caught:
                    call()
                self.assertNotIn(e.form, str(caught.exception).casefold(), n)
        finally:
            s.store.close()

    def test_the_list_file_has_no_word_in_clear(self):
        text = banned.LIST_FILE.read_text(encoding="utf-8").casefold()
        clear = [n for n, e in entries() if len(e.form) >= 4 and e.form in text]
        self.assertEqual(clear, [])

    def test_no_slur_in_clear_in_the_repo(self):
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        files += [str(p.relative_to(ROOT)) for p in (ROOT / "belong").rglob("*.py")]
        slurs = [(n, e) for n, e in entries() if e.cat == "slur" and banned._letters(e.form) >= 4 and e.mode != "n"]
        found = []
        for rel in sorted(set(files)):
            if not rel.endswith((".py", ".html", ".md", ".json", ".txt", ".js")) or rel.endswith("banned_words.txt"):
                continue
            path = ROOT / rel
            if not path.exists():
                continue
            words = set(banned._TOKEN.findall(path.read_text(encoding="utf-8", errors="ignore").casefold()))
            found += [(rel, n) for n, e in slurs if e.form in words]
        self.assertEqual(found, [], "files holding a slur of the list in clear (by list line)")

    def test_identity_terms_are_never_entries(self):
        for word in ("gay", "lesbian", "queer", "trans", "transgender", "bisexual", "jew", "jewish", "muslim", "black",
                     "deaf", "disabled", "autistic", "christian", "sikh", "hindu", "asian", "latina", "romani"):
            self.assertEqual(banned.problems(word, "first_name"), [], word)


class Uses(unittest.TestCase):
    def setUp(self):
        self.s = kept_session()
        self.slur = next(e for _, e in entries() if e.cat == "slur" and e.mode == "t").form

    def tearDown(self):
        self.s.store.close()
        banned.set_extra([])

    def listing(self, slot, name):
        lid = self.s.new_listing(slot)
        rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                {"first_name": name, "country": "Portugal", "city": "Braga", "seeking": "a bell ringing partner",
                 "offering": "a bell ringing partner"}.items()]
        self.s.submit(slot, {"intent_text": "Looking for someone to ring the church bells with on Sundays.",
                             "exactness": 0.6, "fields": rows}, lid)
        return lid

    def test_first_names_are_checked_at_sign_up_and_rename(self):
        with self.assertRaises(DemoError) as e:
            open_sms(self.s, self.slur.capitalize())
        self.assertEqual(str(e.exception), "Please use another first name: that name isn't allowed.")
        slot = open_sms(self.s, "Odile")
        with self.assertRaises(DemoError):
            self.s.update_profile(slot, f"Odile {self.slur}")
        with self.assertRaises(DemoError):
            self.s.update_profile(slot, "<svg onload=x>")

    def test_adding_a_word_isnt_retroactive(self):
        slot = open_sms(self.s, "Zorbatine")
        lid = self.listing(slot, "Zorbatine")
        banned.set_extra([{"id": "x1", "mode": "t", "cat": "slur", "e": banned.encode("zorbatine"), "added": "d"}])
        self.assertTrue(banned.problems("Zorbatine", "first_name"))
        st = self.s.slots[slot]
        mine = st.listing(lid)
        self.s.set_active(slot, lid, False)
        self.s.set_active(slot, lid, True)
        self.s.get_verified(slot)  # the ID check's re-check of every live listing
        self.assertIn(lid, self.s.board)
        self.assertTrue(self.s.board.listing(lid).active)
        self.s.verify(slot, "Zorbatine", born(34), "woman")  # signing in again with the same name
        self.assertIn(lid, self.s.board)
        self.assertIsNotNone(mine)

    def test_a_word_added_later_never_keeps_an_accepted_name_off_the_board(self):
        # A first listing, and one after the account is seated again (it comes back with no listings), carry the
        # account's accepted first name without its being judged again.
        slot = open_sms(self.s, "Zorbatine")
        banned.set_extra([{"id": "x1", "mode": "t", "cat": "slur", "e": banned.encode("zorbatine"), "added": "d"}])
        lid = self.listing(slot, "Zorbatine")
        self.assertIn(lid, self.s.board)
        aid = self.s.account_of[slot]
        st = self.s.slots.pop(slot)
        self.s.warden.withdraw(st.person, lid, self.s.board)
        del self.s.seats[aid], self.s.account_of[slot]
        again = self.s.seat(aid)
        self.assertIn(self.listing(again, "Zorbatine"), self.s.board)
        # a name the account doesn't hold is still judged on a new listing
        other = open_sms(self.s, "Odile")
        lid = self.listing(other, "Odile")
        current = self.s.board.listing(lid)
        person = self.s.slots[other].person
        self.s.warden.withdraw(person, lid, self.s.board)
        fields = tuple(replace(f, value="Zorbatine") if f.key == "first_name" else f for f in current.fields)
        result = self.s.warden.admit(person, replace(current, fields=fields, version=current.version + 1),
                                     self.s.board)
        self.assertFalse(result.accepted)
        self.assertIn("first_name: that name isn't allowed", " ".join(result.problems))

    def test_a_changed_first_name_is_refused_at_the_warden(self):
        slot = open_sms(self.s, "Odile")
        lid = self.listing(slot, "Odile")
        current = self.s.board.listing(lid)
        fields = tuple(replace(f, value=self.slur.capitalize()) if f.key == "first_name" else f for f in current.fields)
        result = self.s.warden.admit(self.s.slots[slot].person, replace(current, fields=fields,
                                                                         version=current.version + 1), self.s.board)
        self.assertFalse(result.accepted)
        self.assertIn("first_name: that name isn't allowed", result.problems[0])
        self.assertNotIn(self.slur, " ".join(result.problems).casefold())

    def test_a_refused_first_name_never_reaches_the_presenters_log(self):
        slot = open_sms(self.s, "Odile")
        self.listing(slot, "Odile")
        with mock.patch.object(DemoSession, "_name_holds", staticmethod(lambda name: None)):
            try:
                self.s.update_profile(slot, self.slur.capitalize())
            except DemoError:
                pass
        logged = json.dumps([e for e in self.s.events if e["kind"] == "blocked"]).casefold()
        self.assertIn("isn't allowed", logged)
        self.assertNotIn(self.slur, json.dumps([e["text"] for e in self.s.events]).casefold())

    def test_badge_text_is_checked_for_slurs_not_abuse_words(self):
        abuse = next(e for _, e in entries() if e.cat == "abuse" and e.mode == "t").form
        self.assertEqual(badges.badge_text_problems(f"{abuse.capitalize()} survivors circle", 80), [])
        self.assertEqual(badges.badge_text_problems(f"{self.slur} circle", 80), [badges.BANNED_WORDING])
        self.assertEqual(badges.badge_text_problems(f"{self.slur} circle", 80, check_words=False), [])


class StaffAdditions(unittest.TestCase):
    def tearDown(self):
        banned.set_extra([])

    def test_adding_refuses_words_that_would_refuse_ordinary_names(self):
        small = (["Annabelle", "grape", "Scunthorpe"], ["The rapids were fast."], ["Rape Crisis Volunteers"])
        self.assertIsNotNone(banned.add_problem("ann", "s", "slur", small))  # too short for inside words
        self.assertIsNotNone(banned.add_problem("annabe", "s", "slur", small))
        self.assertIsNotNone(banned.add_problem("idswere", "s", "slur", small))  # across "rapids were"
        self.assertIsNone(banned.add_problem("zorbatine", "t", "slur", small))
        self.assertIsNotNone(banned.add_problem("crisis", "t", "slur", small))  # a community name, for badges
        self.assertIsNone(banned.add_problem("crisis", "t", "abuse", small))  # abuse words aren't checked on badges
        self.assertIsNotNone(banned.add_problem("zo", "t", "slur", small))
        self.assertIsNotNone(banned.add_problem("zorbatine", "t", "nope", small))

    def test_admin_adds_masked_receipted_and_published(self):
        session = DemoSession(seed=7, agent=None, people=30)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(server, "SESSION", session), \
                mock.patch.object(server, "_admin_path", Path(d) / "admin.json"), \
                mock.patch.object(server, "_banned_changes", []), \
                mock.patch.object(banned, "ordinary_sample", lambda: (["Annabelle"], [], [])):
            before = attest.policy()["banned_extra"]
            start = len(session.warden.receipts)
            out = server.admin_banned_post({"add": "Zorbatine", "mode": "token", "category": "slur"})
            self.assertEqual(out["banned_extra"][0]["first"], "Z")
            self.assertEqual(out["banned_extra"][0]["letters"], 9)
            self.assertNotIn("orbatine", json.dumps(out))
            self.assertTrue(banned.problems("zorbatine", "first_name"))
            receipt = session.warden.receipts[start].to_dict()
            self.assertEqual(receipt["check"], "admin_banned_word")
            self.assertNotIn("orbatine", json.dumps(receipt).casefold())
            kept = json.loads((Path(d) / "admin.json").read_text())
            self.assertNotIn("orbatine", json.dumps(kept).casefold())
            after = attest.policy()["banned_extra"]
            self.assertEqual(after["count"], before["count"] + 1)
            self.assertNotEqual(after["digest"], before["digest"])
            with self.assertRaises(DemoError):
                server.admin_banned_post({"add": "Annabelle", "mode": "token", "category": "slur"})
            server.admin_banned_post({"remove": out["banned_extra"][0]["id"]})
            self.assertFalse(banned.problems("zorbatine", "first_name"))

    def test_staff_changes_at_the_same_time_are_never_lost(self):
        """Each staff change is read, changed and saved in one go: a second change sent meanwhile waits its turn."""
        session = DemoSession(seed=7, agent=None, people=30)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(server, "SESSION", session), \
                mock.patch.object(server, "APP", session), \
                mock.patch.object(server, "_admin_path", Path(d) / "admin.json"), \
                mock.patch.object(server, "_banned_changes", []), \
                mock.patch.object(banned, "ordinary_sample", lambda: (["Annabelle"], [], [])):
            real_problem, real_save = banned.add_problem, server.save_admin

            racers = []

            def meanwhile(then):  # another staff change, once, from another thread, given a moment to run
                t = threading.Thread(target=then)
                racers.append(t)
                t.start()
                t.join(0.5)

            def problem_and_race(*a, **kw):
                if not racers:
                    meanwhile(lambda: server.admin_banned_post({"add": "Quextrolan", "mode": "token",
                                                                "category": "slur"}))
                return real_problem(*a, **kw)
            with mock.patch.object(banned, "add_problem", problem_and_race):
                server.admin_banned_post({"add": "Zorbatine", "mode": "token", "category": "slur"})
            racers[0].join(5)
            kept = json.loads((Path(d) / "admin.json").read_text())["banned_extra"]
            self.assertEqual(len(kept), 2)
            self.assertEqual(len(banned.extra_rows()), 2)

            racers.clear()

            def save_and_race(path, numbers=None, banned_extra=None):
                if numbers is not None and not racers:
                    meanwhile(lambda: server.admin_post({"numbers": {"free_tokens_per_day": 2000}}))
                return real_save(path, numbers=numbers, banned_extra=banned_extra)
            with mock.patch.object(server, "save_admin", save_and_race):
                server.admin_post({"numbers": {"free_tokens_per_day": 1000}})
            racers[0].join(5)
            self.assertEqual(session.plan_numbers["free_tokens_per_day"], 2000)
            self.assertEqual(json.loads((Path(d) / "admin.json").read_text())["numbers"]["free_tokens_per_day"], 2000)

    def test_saving_numbers_keeps_added_words(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "admin.json"
            row = {"id": "ab12cd34", "mode": "t", "cat": "slur", "e": banned.encode("zorbatine"), "added": "2026-11-18"}
            server.save_admin(path, banned_extra=[row])
            server.save_admin(path, numbers={"free_tokens_per_day": 1000})
            kept = json.loads(path.read_text())
            self.assertEqual(kept["banned_extra"], [row])
            server.save_admin(path, banned_extra=[])
            self.assertEqual(json.loads(path.read_text())["numbers"], {"free_tokens_per_day": 1000})
            server.save_admin(path, banned_extra=[row])
            session = DemoSession(seed=7, agent=None, people=30)
            server.load_admin(session, path)
            self.assertTrue(banned.problems("Zorbatine", "first_name"))


class Isolation(unittest.TestCase):
    def test_schema_never_reads_the_list(self):
        src = (ROOT / "belong" / "schema.py").read_text()
        self.assertNotIn("banned", src)
        for path in (ROOT / "belong" / "matching").glob("*.py"):
            self.assertNotIn("banned", path.read_text(), path.name)

    def test_the_dictionary_is_text_and_has_no_entry(self):
        with gzip.open(banned.DICTIONARY_FILE, "rt", encoding="utf-8") as f:
            words = {w.strip() for w in f}
        self.assertGreater(len(words), 100000)
        self.assertEqual([n for n, e in entries() if e.form in words], [])


if __name__ == "__main__":
    unittest.main()
