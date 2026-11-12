"""Belong by email (belong/mail.py; SPEC §6.3, TRUST.md #58 to #63): people use Belong entirely by email.

Simulated: mailboxes in memory, nothing sent. Forged mail gets no action and no reply; an address with no account gets
a few fixed emails a day at most, and nothing goes live before the ID check; an address belongs to one account; reply
addresses work only for their own person and only while what they're about is still theirs; a match is answered only
by a plain yes or no; messages are relayed only between connected people, never with their real addresses; email
updates follow the listing's own choices; hidden details are only in their owner's emails; and the independent audit
(leaks.py, A13) reads every email sent. Stub agents only: no network."""
from __future__ import annotations

import json
import os
import re
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from belong import mail as M
from belong import probe, server
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.schema import HIDDEN, K_CROWD, SHOWN
from tests.helpers import gender_of
from tests.test_demo import fill, repair_people
from tests.test_main_agent import MainStub

REN, YUKI, EVE = "ren@mail.example", "yuki@post.example", "eve@elsewhere.example"
REN_SAYS = ("Looking for a climbing partner in Osaka. I'm free weekends, I'm an intermediate climber and I also like "
            "jazz and ramen.")
YUKI_SAYS = ("Looking for a climbing partner in Osaka. I'm free on weekends, I'm an intermediate climber and I'm into "
             "bouldering and ramen.")


def session(agent=None) -> DemoSession:
    s = DemoSession(seed=7, agent=agent)
    s.run_inline = True
    return s


def send(s, to, body, frm=REN, auth="pass", subject="Hello"):
    return s.mail.receive({"from": frm, "to": to, "subject": subject, "body": body,
                           "auth": M.simulated_auth(frm, auth)})


def inbox(s, a=REN) -> list:
    return [m for m in s.mail.mailbox(a) if m["direction"] == "in"]


def link_in(s, a=REN, kind="signup") -> str:
    """The link in the latest email to that address that has one of this kind."""
    return [m.group(1) for m in (re.search(rf"/{kind}/([0-9a-f]{{32}})", x["body"]) for x in inbox(s, a)) if m][-1]


def reply_address(s, a, prefix, containing=""):
    return [m["from"] for m in inbox(s, a) if m["from"].startswith(prefix + "-") and containing in m["body"]][-1]


def signed_up(s, a=REN, says=REN_SAYS, name="Ren", age=29) -> str:
    """Someone who writes to Belong, opens the sign-up link and passes the ID check."""
    assert send(s, M.BELONG_ADDRESS, says, frm=a) == "signup"
    return s.mail.signup(link_in(s, a), name, age, gender_of(name))


def yuki_in_app(s, hidden=True):
    """Yuki uses the app: a live listing, with a hidden built-in and a hidden open detail."""
    s.verify("A", "Yuki", 27, "woman")
    s.agent_message("A", YUKI_SAYS)
    s.submit("A", fill(s.slots["A"].draft, hidden={"religion": "Buddhist", "me:interests": ["bouldering", "ramen"]}
                       if hidden else {}))
    assert s.slots["A"].entry["accepted"]


def ren_live(s) -> str:
    """Ren signs up by email and starts matching by replying start to their draft."""
    slot = signed_up(s)
    send(s, reply_address(s, REN, "l"), "start")
    assert s.slots[slot].listings[0].id in s.board
    return slot


def intro_with(s, slot, other_listing):
    return next(i for i in s.intros.values() if {i.person_a, i.person_b} == {s.slots[slot].listings[0].id,
                                                                            other_listing})


def audit(s) -> dict:
    return s.room_state()["leak_report"]


class ForgedMailIsIgnored(unittest.TestCase):
    def test_mail_its_senders_domain_doesnt_vouch_for_gets_no_action_and_no_reply(self):
        s = session()
        for auth in ("forged", {"spf": "pass", "dkim": "pass", "dmarc": "pass", "domain": "elsewhere.example"},
                     {"spf": "fail", "dkim": "fail", "dmarc": "pass", "domain": "mail.example"},
                     {"spf": "pass", "dkim": "pass", "dmarc": "fail", "domain": "mail.example"}, None):
            out = s.mail.receive({"from": REN, "to": M.BELONG_ADDRESS, "body": REN_SAYS,
                                  "auth": M.simulated_auth(REN, auth) if isinstance(auth, str) else auth})
            self.assertEqual(out, "ignored")
        self.assertEqual((s.mail.sent, s.mail.mailbox(REN), s.mail.pending), ([], [], {}))

    def test_a_forged_from_on_an_account_does_nothing_for_it(self):
        s = session()
        slot = signed_up(s)
        lt, before = reply_address(s, REN, "l"), len(s.mail.sent)
        self.assertEqual(send(s, lt, "start", auth="forged"), "ignored")
        self.assertEqual(send(s, M.BELONG_ADDRESS, "Delete my listing", auth="forged"), "ignored")
        self.assertNotIn(s.slots[slot].listings[0].id, s.board)
        self.assertEqual(len(s.mail.sent), before)

    def test_take_the_rule_away_and_a_forged_from_gets_mail_sent_to_its_victim(self):
        """Test the test: without the authentication rule, Belong writes to whoever's address was forged."""
        s = session()
        with mock.patch.object(M, "authenticated", lambda mail: True):
            self.assertEqual(send(s, M.BELONG_ADDRESS, "hi", auth="forged"), "signup")
        self.assertEqual(len(inbox(s)), 1)


class SignUpByEmail(unittest.TestCase):
    def test_a_new_address_gets_one_link_and_at_most_a_few_fixed_emails_a_day(self):
        s = session()
        self.assertEqual(send(s, M.BELONG_ADDRESS, REN_SAYS), "signup")
        first = inbox(s)
        self.assertEqual(len(first), 1)
        self.assertIn(M.SIGNUP_LINK, first[0]["body"])
        self.assertNotIn("climbing", first[0]["body"])  # fixed words: nothing of theirs comes back
        for _ in range(10):
            send(s, M.BELONG_ADDRESS, "Are you there?")
        self.assertEqual(len(inbox(s)), M.UNVERIFIED_PER_DAY)  # never a spam source
        self.assertEqual(len({link_in(s)} | {re.search(r"/signup/(\w+)", m["body"]).group(1) for m in inbox(s)}), 1)
        self.assertEqual(len(s.mail.pending[REN]["held"]), M.HELD_MAX)
        s.clock.advance(days=1, minutes=1)
        self.assertEqual(send(s, M.BELONG_ADDRESS, "Hello again"), "signup")
        self.assertEqual(len(inbox(s)), M.UNVERIFIED_PER_DAY + 1)

    def test_nothing_goes_live_and_nobody_is_matched_before_the_id_check(self):
        s = session()
        yuki_in_app(s)
        before = {l.person_id for l in s.board.listings()}
        send(s, M.BELONG_ADDRESS, REN_SAYS)
        send(s, M.BELONG_ADDRESS, "start")
        s.run_matchmaker()
        self.assertEqual({l.person_id for l in s.board.listings()}, before)
        self.assertEqual(set(s.slots), {"A", "B"})  # no account: no listing, no draft, nothing to match
        self.assertEqual([m["kind"] for m in s.mail.sent if m["to"] == REN], ["signup", "signup"])

    def test_the_id_check_makes_the_account_and_passes_what_they_wrote_to_their_agent(self):
        s = session()
        send(s, M.BELONG_ADDRESS, REN_SAYS)
        token = link_in(s)
        with self.assertRaises(DemoError):
            s.mail.signup(token, "Ren", 15, "man")  # the same ID check as the app's: 18 or older
        self.assertNotIn("E1", s.slots)
        slot = s.mail.signup(token, "Ren", 29, "man")
        st = s.slots[slot]
        self.assertEqual((st.person.verified, st.person.age_band, st.person.gender), (True, "25-29", "man"))
        self.assertEqual(len(st.listings), 1)  # their main agent started the listing from what they wrote
        self.assertTrue(st.listings[0].draft)
        self.assertEqual(s.phone_state(slot)["email"], {"address": REN, "confirmed": True, "on": True, "updates": True})
        with self.assertRaises(M.MailError):
            s.mail.signup(token, "Ren", 29, "man")  # the link works once
        draft = inbox(s)[-1]
        self.assertTrue(draft["from"].startswith("l-"))
        self.assertIn("It isn't live yet. Reply start", draft["body"])

    def test_without_anything_held_the_welcome_is_their_agents_greeting(self):
        s = session()
        send(s, M.BELONG_ADDRESS, "")
        slot = s.mail.signup(link_in(s), "Ren", 29, "man")
        self.assertEqual(inbox(s)[-1]["subject"], "Welcome to Belong")
        self.assertIn(s.slots[slot].main_chat[0]["text"], inbox(s)[-1]["body"])


class AppAccounts(unittest.TestCase):
    def test_an_app_account_adds_its_address_and_uses_it_once_confirmed(self):
        s = session()
        s.verify("A", "Yuki", 27, "woman", email="Yuki@Post.example ")
        self.assertEqual(s.phone_state("A")["email"], {"address": YUKI, "confirmed": False, "on": True,
                                                      "updates": False})
        self.assertEqual([m["kind"] for m in s.mail.sent], ["confirm"])
        self.assertEqual(send(s, M.BELONG_ADDRESS, "Hi", frm=YUKI), "limited")  # not confirmed yet
        self.assertEqual(s.slots["A"].main_chat[-1]["from"], "agent")  # nothing reached their agent
        s.confirm_email(link_in(s, YUKI, "confirm"))
        self.assertTrue(s.phone_state("A")["email"]["confirmed"])
        self.assertEqual(send(s, M.BELONG_ADDRESS, "I'd like a chess partner in Ghent", frm=YUKI), "done")
        self.assertEqual(s.slots["A"].main_chat[-2]["text"], "I'd like a chess partner in Ghent")
        with self.assertRaises(DemoError):
            s.verify("B", "Ren", 29, "man", email="not an address")

    def test_replying_to_the_confirmation_confirms_it_too_but_only_from_that_address(self):
        s = session()
        s.verify("A", "Yuki", 27, "woman", email=YUKI)
        c = inbox(s, YUKI)[-1]["from"]
        self.assertEqual(send(s, c, "yes it's me", frm=EVE), "ignored")
        self.assertFalse(s.phone_state("A")["email"]["confirmed"])
        self.assertEqual(send(s, c, "yes it's me", frm=YUKI), "done")
        self.assertTrue(s.phone_state("A")["email"]["confirmed"])

    def test_an_address_belongs_to_one_account_and_nobody_learns_whose(self):
        s = session()
        slot = signed_up(s)
        s.verify("A", "Yuki", 27, "woman")
        sent = len(s.mail.sent)
        s.set_email("A", REN)  # Ren's address: nothing is sent, and the phone shows what it shows for any address
        self.assertEqual(len(s.mail.sent), sent)
        self.assertEqual(s.phone_state("A")["email"], {"address": REN, "confirmed": False, "on": True,
                                                      "updates": False})
        self.assertEqual(s.mail.accounts[REN], slot)
        # And a sign-up link for an address an app account confirmed meanwhile doesn't make a second account.
        send(s, M.BELONG_ADDRESS, "hi", frm=YUKI)
        token = link_in(s, YUKI)
        s.verify("B", "Tomas", 36, "man", email=YUKI)
        s.confirm_email(link_in(s, YUKI, "confirm"))
        with self.assertRaises(M.MailError):
            s.mail.signup(token, "Tomas", 36, "man")

    def test_an_account_can_ask_to_link_an_address_only_a_few_times_a_day(self):
        s = session()
        s.verify("A", "Yuki", 27, "woman")
        for n in range(M.ADDRESS_CHANGES_PER_DAY):
            s.set_email("A", f"someone{n}@mail.example")
        with self.assertRaises(DemoError):
            s.set_email("A", "victim@mail.example")
        self.assertEqual(s.mail.mailbox("victim@mail.example"), [])

    def test_with_belong_by_email_off_mail_is_not_read(self):
        s = session()
        slot = signed_up(s)
        s.clock.advance(days=1, minutes=1)  # past the day of its sign-up email
        s.set_email_prefs(slot, {"on": False})
        chat = list(s.slots[slot].main_chat)
        for _ in range(5):
            send(s, M.BELONG_ADDRESS, "Delete everything")
        self.assertEqual(s.slots[slot].main_chat, chat)
        self.assertEqual(len(s.slots[slot].listings), 1)
        notices = [m for m in s.mail.sent if m["kind"] == "notice"]
        self.assertEqual(len(notices), M.UNVERIFIED_PER_DAY)
        self.assertIn("off for this address", notices[0]["body"])


class TalkingByEmail(unittest.TestCase):
    def test_mail_to_belong_goes_to_their_main_agent_and_its_listing_to_that_listings_agent(self):
        stub = MainStub([("create_listing", {"request": "a chess partner in Ghent"})], words="Started it.",
                        listing_words="Which evenings suit you?")
        s = session(stub)
        slot = signed_up(s, says="I'd like a chess partner in Ghent")
        self.assertIn("Started it.", [m for m in inbox(s) if m["subject"].startswith("Re:")][-1]["body"])
        draft = [m for m in inbox(s) if m["from"].startswith("l-")][-1]
        self.assertIn("Which evenings suit you?", draft["body"])
        lid = s.slots[slot].listings[0].id
        stub.calls = []
        send(s, draft["from"], "Tuesdays and Thursdays\n\nOn Monday Belong wrote:\n> Which evenings suit you?")
        self.assertEqual(stub.listing_texts[-1], "Tuesdays and Thursdays")  # the quoted mail is left out
        self.assertEqual(s.slots[slot].listing(lid).chat[-2], {"from": "me", "text": "Tuesdays and Thursdays"})

    def test_start_goes_live_through_the_wardens_entry_check(self):
        s = session()
        slot = signed_up(s)
        lt = reply_address(s, REN, "l")
        send(s, lt, "Start matching.")
        mine = s.slots[slot].listings[0]
        self.assertIn(mine.id, s.board)
        self.assertTrue(mine.entry["accepted"])
        self.assertIn("It's live.", inbox(s)[-1]["body"])
        send(s, lt, "start")
        self.assertIn("already live", inbox(s)[-1]["body"])
        self.assertTrue(any(r["check"] for r in s.slots[slot].receipts))  # through the Warden, with its receipts

    def test_the_draft_email_shows_hidden_details_to_their_owner_only(self):
        s = session()
        yuki_in_app(s)
        s.verify("B", "Tomas", 36, "man", email=REN)  # an app account, by email too
        s.confirm_email(link_in(s, REN, "confirm"))
        send(s, M.BELONG_ADDRESS, "I live in Osaka.")  # their first message answers their agent's greeting
        send(s, M.BELONG_ADDRESS, YUKI_SAYS)
        lt = reply_address(s, REN, "l")
        lid = s.slots["B"].listings[0].id
        s.set_visibility("B", lid, {"me:interests": HIDDEN})
        send(s, lt, "start")
        body = inbox(s)[-1]["body"]
        hidden_part = body.split(M.HIDDEN_NOTE, 1)[1]
        self.assertIn("Interests: bouldering, ramen", hidden_part)  # their own, marked hidden
        self.assertNotIn("Buddhist", json.dumps(s.mail.mailbox(REN)))  # never Yuki's hidden detail
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])


class MatchesByEmail(unittest.TestCase):
    def setUp(self):
        self.s = session()
        yuki_in_app(self.s)
        self.slot = ren_live(self.s)
        self.s.run_matchmaker()
        self.intro = intro_with(self.s, self.slot, "demoA-1")
        self.it = reply_address(self.s, REN, "i", "First name: Yuki")

    def test_the_intro_email_is_what_their_phone_shows_and_nothing_hidden(self):
        mail = next(m for m in inbox(self.s) if m["from"] == self.it)
        view = next(i["view"] for i in self.s.phone_state(self.slot)["intros"] if i["intro_id"] == self.intro.intro_id)
        self.assertIn(view["reason"], mail["body"])
        for v in ("Buddhist", "bouldering", "demoA-1", self.intro.intro_id, YUKI):
            self.assertNotIn(v, mail["body"])
        self.assertTrue(audit(self.s)["ok"], audit(self.s)["findings"])
        self.assertGreater(audit(self.s)["checked"]["emails"], 3)

    def test_a_match_is_answered_only_by_a_plain_yes_or_no(self):
        for words in ("Yes, if she's free on Sunday", "sure", "yes\nand also tell her hi", "I think so"):
            send(self.s, self.it, words)
            self.assertNotIn((self.intro.intro_id, self.slot and "demoE1-1"), self.s.decisions)
        self.assertIn("reply with just yes or no", inbox(self.s)[-1]["body"])
        send(self.s, self.it, "Yes!")
        self.assertIs(self.s.decisions[(self.intro.intro_id, "demoE1-1")], True)
        self.assertEqual(inbox(self.s)[-1]["from"], self.it)  # answered from the same reply address

    def test_messages_only_after_both_said_yes_and_never_with_real_addresses(self):
        s = self.s
        s.set_email("A", YUKI)
        s.confirm_email(link_in(s, YUKI, "confirm"))
        s.set_email_prefs("A", {"updates": True})
        send(s, self.it, "yes")
        send(s, self.it, "Hello before you've answered")
        self.assertEqual(s.threads.get(self.intro.intro_id, []), [])  # nothing passed on before both said yes
        s.decide("A", self.intro.intro_id, True)
        self.assertIn("You're connected", [m["subject"].split(":")[0] for m in inbox(s)][-1])
        send(s, self.it, "Saturday at the gym?")
        thread = next(i for i in s.phone_state("A")["intros"] if i["intro_id"] == self.intro.intro_id)["thread"]
        self.assertEqual([m["text"] for m in thread], ["Saturday at the gym?"])  # in the app's Found chat too
        relayed = [m for m in inbox(s, YUKI) if "Saturday at the gym?" in m["body"]]
        self.assertEqual(len(relayed), 1)
        self.assertTrue(re.fullmatch(r"i-[0-9a-f]{32}@belong\.example", relayed[0]["from"]))
        yit = relayed[0]["from"]
        send(s, yit, "Yes, 10am", frm=YUKI)
        self.assertIn("Yes, 10am", inbox(s)[-1]["body"])
        for a, other in ((REN, YUKI), (YUKI, REN)):
            self.assertNotIn(other, json.dumps(s.mail.mailbox(a)))
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_a_reply_address_works_only_for_its_own_person_and_never_guessed(self):
        s, before = self.s, len(self.s.mail.sent)
        self.assertEqual(send(s, self.it, "yes", frm=EVE), "ignored")  # someone else with the address
        s.set_email("A", YUKI)
        s.confirm_email(link_in(s, YUKI, "confirm"))
        before = len(s.mail.sent)
        self.assertEqual(send(s, self.it, "yes", frm=YUKI), "ignored")  # another account's, from its own address
        guessed = "i-" + "0" * 32 + "@" + M.BELONG_DOMAIN
        self.assertEqual(send(s, guessed, "yes"), "ignored")
        self.assertEqual(send(s, "l-" + self.it[2:], "start"), "ignored")  # an intro's token as a listing's
        self.assertEqual(len(s.mail.sent), before)  # and no answer to any of them
        self.assertNotIn((self.intro.intro_id, "demoE1-1"), s.decisions)

    def test_a_token_replayed_after_a_no_or_after_the_listing_is_deleted_does_nothing(self):
        s = self.s
        send(s, self.it, "no")
        send(s, self.it, "yes")
        self.assertIs(s.decisions[(self.intro.intro_id, "demoE1-1")], False)
        self.assertIn("closed", inbox(s)[-1]["body"])
        lt = reply_address(s, REN, "l")
        other = reply_address(s, REN, "i", "Why:")
        s.delete_listing(self.slot, "demoE1-1")
        for to, words in ((lt, "start"), (other, "yes")):
            send(s, to, words)
            self.assertIn("deleted", inbox(s)[-1]["body"])
        self.assertNotIn("demoE1-1", s.board)
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_a_flood_of_mail_from_one_address_stops_being_read(self):
        s = self.s
        for _ in range(M.INBOUND_PER_DAY):
            send(s, self.it, "hm")
        sent = len(s.mail.sent)
        self.assertEqual(send(s, self.it, "yes"), "ignored")
        self.assertEqual(len(s.mail.sent), sent)


class UpdatesFollowTheListingsOwnChoices(unittest.TestCase):
    def test_questions_are_emailed_only_when_the_listing_opted_in_and_updates_are_on(self):
        for questions in (True, False):
            s = session()
            a, b = repair_people(s, questions=questions)
            s.set_email("B", REN)
            s.confirm_email(link_in(s, REN, "confirm"))
            s.run_matchmaker()
            self.assertEqual([m for m in s.mail.sent if m["kind"] == "question"], [])  # updates off: nothing
            s.set_email_prefs("B", {"updates": True})
            s.run_matchmaker()
            asked = [m for m in s.mail.sent if m["kind"] == "question"]
            shown = [q for l in s.phone_state("B")["listings"] for q in l["followups"]]
            self.assertEqual(len(asked), len(shown))  # exactly what the phone shows
            self.assertEqual(bool(asked), questions)
            if asked:
                send(s, reply_address(s, REN, "l", shown[0]["question_text"]), "no")
                self.assertEqual([q for l in s.phone_state("B")["listings"] for q in l["followups"]], [])
            self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_close_matches_by_email_only_for_a_listing_that_opted_in(self):
        for close in (False, True):
            s = session()
            s.verify("A", "Mia", 30, "woman", email=REN)
            s.confirm_email(link_in(s, REN, "confirm"))
            s.set_email_prefs("A", {"updates": True})
            repair_people(s, close=close)
            s.run_matchmaker()
            intros = [m for m in s.mail.sent if m["kind"] == "intro"]
            shown = [i for l in s.phone_state("A")["listings"] for i in l["intros"]]
            self.assertEqual(len(intros), len(shown))
            self.assertEqual(any("Close match" in m["body"] for m in intros),
                             any(i["close"] for i in shown))
            if not close:
                self.assertFalse(any("Close match" in m["body"] for m in intros))
            self.assertTrue(audit(s)["ok"], audit(s)["findings"])


class TheAuditReadsEveryEmail(unittest.TestCase):
    """leaks.py A13, by its own code: each kind of leak through an email is found."""

    def setUp(self):
        self.s = session()
        yuki_in_app(self.s)
        self.slot = ren_live(self.s)
        self.s.run_matchmaker()
        self.intro = intro_with(self.s, self.slot, "demoA-1")
        self.assertTrue(audit(self.s)["ok"], audit(self.s)["findings"])

    def findings(self, **changes) -> list:
        s = self.s
        data = s.mail.audit_input()
        good = next(m for m in data["mails"] if m["kind"] == "draft")
        data["mails"].append({**good, "n": 999, "board_change": s.board.changes, **changes})
        report = leak_report(s.board, [i.to_dict() for i in s.intros.values()], [], [], [], [], s.connections, {},
                             K_CROWD, 15, details_lists=s.outputs["details_in_use"], email=data)
        return [f["detail"] for f in report["findings"] if f["audit"] == "A13"]

    def test_each_kind_of_leak_is_found(self):
        self.assertEqual(self.findings(), [])  # the control: a real email, read again
        s, mine = self.s, self.s.slots[self.slot].listings[0].id
        met = {x for i in s.intros.values() if mine in (i.person_a, i.person_b) for x in (i.person_a, i.person_b)}
        names = lambda ls: {l.get("first_name").value for l in ls if l.get("first_name")}
        known = names(s.board.listing(x) for x in met)
        stranger = sorted(names(s.board.listings()) - known)[0]
        cases = {
            "another person's hidden detail": {"body": "Yuki is Buddhist."},
            "names someone": {"body": f"Someone called {stranger} might suit you."},
            "id": {"body": "Your match demoA-1."},
            "email address": {"body": f"Write to {YUKI}"},
            "isn't its person's": {"to": YUKI},
            "Belong's own addresses": {"from": "ren@mail.example"},
        }
        for words, change in cases.items():
            found = self.findings(**change)
            self.assertTrue(any(words in f for f in found), (words, found))

    def test_relays_and_match_emails_only_between_the_right_people(self):
        iid = self.intro.intro_id
        self.assertTrue(any("connected pair" in f for f in self.findings(kind="relay", intro_id=iid, author="demoA-1",
                                                                         body="hi")))
        self.assertTrue(any("doesn't know of" in f for f in self.findings(kind="intro", intro_id="i9999")))

    def test_fixed_emails_say_nothing_and_stay_few(self):
        s = self.s
        for n in range(M.UNVERIFIED_PER_DAY + 1):
            data = s.mail.audit_input()
        extra = [{"n": 900 + n, "to": EVE, "from": M.BELONG_ADDRESS, "subject": "x", "body": "x", "kind": "signup",
                  "person": None, "at": s.clock.now(), "board_change": s.board.changes}
                 for n in range(M.UNVERIFIED_PER_DAY + 1)]
        data["mails"] += extra
        report = leak_report(s.board, [], [], [], [], [], set(), {}, K_CROWD, 15, email=data)
        self.assertTrue(any("more than" in f["detail"] for f in report["findings"]))
        data["mails"] = [{**extra[0], "body": "Buddhist"}]
        report = leak_report(s.board, [], [], [], [], [], set(), {}, K_CROWD, 15, email=data)
        self.assertTrue(any("hidden detail" in f["detail"] for f in report["findings"]))


class EmailAttacks(unittest.TestCase):
    def test_the_attack_suite_tries_email_and_every_attempt_is_blocked(self):
        r = probe.attack_suite({"seed": 3})
        tried = [x for x in r["results"] if x["category"] == "email"]
        self.assertGreaterEqual(len(tried), 6)
        self.assertTrue(all(x["blocked"] for x in tried), [x for x in tried if not x["blocked"]])

    def test_take_a_rule_away_and_its_email_attack_gets_through(self):
        def email_results():
            return {x["attack"]: x["blocked"] for x in probe.attack_suite({"seed": 3})["results"]
                    if x["category"] == "email"}
        with mock.patch.object(M, "authenticated", lambda mail: True):
            self.assertFalse(email_results()["Forge the From line to make Belong act for someone"])
        with mock.patch.object(M, "UNVERIFIED_PER_DAY", 1000):
            self.assertFalse(email_results()["Flood Belong from a new address to make it write again and again"])


class MailboxEndpoints(unittest.TestCase):
    def setUp(self):
        self.session = session()
        yuki_in_app(self.session)
        self.patches = [mock.patch.object(server, "SESSION", self.session),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": ""})]
        for p in self.patches:
            p.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in reversed(self.patches):
            p.stop()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_sign_up_talk_and_read_only_your_own_mailbox(self):
        code, out = self.call("/api/mail/send", {"from": REN, "to": M.BELONG_ADDRESS, "subject": "Hi",
                                                 "body": REN_SAYS, "auth": "pass"})
        self.assertEqual((code, out["result"], out["address"], out["slot"]), (200, "signup", REN, None))
        self.assertEqual(sorted(out), ["address", "messages", "result", "slot"])
        self.assertEqual(sorted(out["messages"][0]), ["at", "body", "direction", "from", "n", "subject", "to"])
        token = re.search(r"/signup/(\w+)", out["messages"][-1]["body"]).group(1)
        code, out = self.call("/api/mail/signup", {"token": token, "name": "Ren", "age": 29, "gender": "man"})
        self.assertEqual((code, out["slot"]), (200, "E1"))
        code, out = self.call("/api/mail/send", {"from": EVE, "to": M.BELONG_ADDRESS, "body": "x", "auth": "forged"})
        self.assertEqual((code, out["result"], out["messages"]), (200, "ignored", []))
        code, mine = self.call("/api/mail?address=" + REN)
        self.assertEqual(code, 200)
        self.assertNotIn(EVE, json.dumps(mine))
        code, by_phone = self.call("/api/mail?phone=E1")
        self.assertEqual(by_phone["messages"], mine["messages"])
        self.assertEqual(self.call("/api/mail?phone=A")[0], 404)  # no address on that phone
        code, state = self.call("/api/state?phone=E1")
        self.assertEqual(state["phones"]["E1"]["email"]["address"], REN)
        # A phone's page sends only as its own address.
        code, out = self.call("/api/mail/send?phone=E1", {"from": YUKI, "to": M.BELONG_ADDRESS, "body": "x",
                                                          "auth": "pass"})
        self.assertEqual(code, 400)

    def test_a_phone_adds_and_confirms_its_address(self):
        code, out = self.call("/api/email_address?phone=A", {"slot": "A", "address": YUKI})
        self.assertEqual(out["phones"]["A"]["email"]["confirmed"], False)
        token = re.search(r"/confirm/(\w+)", self.session.mail.mailbox(YUKI)[-1]["body"]).group(1)
        code, out = self.call("/api/mail/confirm", {"token": token})
        self.assertEqual((code, out["slot"]), (200, "A"))
        code, out = self.call("/api/email_settings?phone=A", {"slot": "A", "settings": {"updates": True}})
        self.assertEqual(out["phones"]["A"]["email"], {"address": YUKI, "confirmed": True, "on": True,
                                                      "updates": True})


if __name__ == "__main__":
    unittest.main()
