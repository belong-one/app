"""The message channel (belong/channel.py; SPEC §6.3, TRUST.md #58 to #64): people use Belong entirely by message.

Simulated: inboxes in memory, nothing sent. Forged messages gets no action and no reply; an address with no account gets
a few fixed messages a day at most, and nothing goes live before the ID check; an address belongs to one account; reply
addresses work only for their own person and only while what they're about is still theirs; a match is answered only
by a plain yes or no; messages are relayed only between connected people, never with their real addresses; message
updates follow the listing's own choices; hidden details are only in their owner's messages; and the independent audit
(leaks.py, A13) reads every message sent. Stub agents only: no network."""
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

from belong import channel as M
from belong import probe, server
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.schema import BADGE, HIDDEN, K_CROWD, SHOWN
from tests.helpers import gender_of, nearly_for
from tests.helpers import fill, repair_people
from tests.test_main_agent import MainStub
from tests.helpers import born

REN, YUKI, EVE = "ren@post.example", "yuki@post.example", "eve@elsewhere.example"
REN_SAYS = ("Looking for a climbing partner in Osaka. I'm free weekends, I'm an intermediate climber and I also like "
            "jazz and ramen.")
YUKI_SAYS = ("Looking for a climbing partner in Osaka. I'm free on weekends, I'm an intermediate climber and I'm into "
             "bouldering and ramen.")


def session(agent=None, **kw) -> DemoSession:
    s = DemoSession(seed=7, agent=agent, **kw)
    s.run_inline = True
    return s


def send(s, to, body, frm=REN, auth="pass", subject="Hello"):
    return s.channel.receive({"from": frm, "to": to, "subject": subject, "body": body,
                           "auth": M.simulated_auth(frm, auth)})


def inbox(s, a=REN) -> list:
    return [m for m in s.channel.inbox(a) if m["direction"] == "in"]


def link_in(s, a=REN, kind="signup") -> str:
    """The link in the latest message to that address that has one of this kind."""
    return [m.group(1) for m in (re.search(rf"/{kind}/([0-9a-f]{{32}})", x["body"]) for x in inbox(s, a)) if m][-1]


def code_in(s, a) -> str:
    """The code in the latest confirmation message to that address."""
    return [m.group(1) for m in (re.search(r"Your code is (\d{6})", x["body"]) for x in inbox(s, a)) if m][-1]


def confirmed(s, slot, a):
    """An app account adds an address and types the code Belong sent to it, on its own phone."""
    s.set_channel_address(slot, a)
    s.confirm_channel(slot, code_in(s, a))


def reply_address(s, a, prefix, containing=""):
    return [m["from"] for m in inbox(s, a) if m["from"].startswith(prefix + "-") and containing in m["body"]][-1]


def signed_up(s, a=REN, says=REN_SAYS, name="Ren", age=29) -> str:
    """Someone who writes to Belong, opens the sign-up link and passes the ID check."""
    assert send(s, M.BELONG_ADDRESS, says, frm=a) == "signup"
    return s.channel.signup(link_in(s, a), name, born(age), gender_of(name))


def yuki_in_app(s, hidden=True):
    """Yuki uses the app: a live listing, with a hidden built-in and a hidden open detail."""
    s.verify("A", "Yuki", born(27), "woman")
    s.agent_message("A", YUKI_SAYS)
    s.submit("A", fill(s.slots["A"].draft, hidden={"religion": "Buddhist", "me:interests": ["bouldering", "ramen"]}
                       if hidden else {}))
    assert s.slots["A"].entry["accepted"]


def ren_live(s) -> str:
    """Ren signs up by message and starts matching by replying start to their draft."""
    slot = signed_up(s)
    send(s, reply_address(s, REN, "l"), "start")
    assert s.slots[slot].listings[0].id in s.board
    return slot


def intro_with(s, slot, other_listing):
    return next(i for i in s.intros.values() if {i.person_a, i.person_b} == {s.slots[slot].listings[0].id,
                                                                            other_listing})


def audit(s) -> dict:
    return s.room_state()["leak_report"]


class ForgedMessagesAreIgnored(unittest.TestCase):
    def test_a_message_its_senders_domain_doesnt_vouch_for_gets_no_action_and_no_reply(self):
        s = session()
        for auth in ("forged", {"spf": "pass", "dkim": "pass", "dmarc": "pass", "domain": "elsewhere.example"},
                     {"spf": "fail", "dkim": "fail", "dmarc": "pass", "domain": "channel.example"},
                     {"spf": "pass", "dkim": "pass", "dmarc": "fail", "domain": "channel.example"}, None):
            out = s.channel.receive({"from": REN, "to": M.BELONG_ADDRESS, "body": REN_SAYS,
                                  "auth": M.simulated_auth(REN, auth) if isinstance(auth, str) else auth})
            self.assertEqual(out, "ignored")
        self.assertEqual((s.channel.sent, s.channel.inbox(REN), s.channel.pending), ([], [], {}))

    def test_a_forged_from_on_an_account_does_nothing_for_it(self):
        s = session()
        slot = signed_up(s)
        lt, before = reply_address(s, REN, "l"), len(s.channel.sent)
        self.assertEqual(send(s, lt, "start", auth="forged"), "ignored")
        self.assertEqual(send(s, M.BELONG_ADDRESS, "Delete my listing", auth="forged"), "ignored")
        self.assertNotIn(s.slots[slot].listings[0].id, s.board)
        self.assertEqual(len(s.channel.sent), before)

    def test_take_the_rule_away_and_a_forged_from_gets_a_message_sent_to_its_victim(self):
        """Test the test: without the authentication rule, Belong writes to whoever's address was forged."""
        s = session()
        with mock.patch.object(M, "authenticated", lambda messages: True):
            self.assertEqual(send(s, M.BELONG_ADDRESS, "hi", auth="forged"), "signup")
        self.assertEqual(len(inbox(s)), 1)


class SignUpByChannel(unittest.TestCase):
    def test_a_new_address_gets_one_link_and_at_most_a_few_fixed_messages_a_day(self):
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
        self.assertEqual(len(s.channel.pending[REN]["held"]), M.HELD_MAX)
        s.wall.advance(days=1, minutes=1)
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
        self.assertEqual([m["kind"] for m in s.channel.sent if m["to"] == REN], ["signup", "signup"])

    def test_the_id_check_makes_the_account_and_passes_what_they_wrote_to_their_agent(self):
        s = session()
        send(s, M.BELONG_ADDRESS, REN_SAYS)
        token = link_in(s)
        with self.assertRaises(DemoError):
            s.channel.signup(token, "Ren", born(15), "man")  # the same ID check as the app's: 18 or older
        self.assertNotIn("C1", s.slots)
        slot = s.channel.signup(token, "Ren", born(29), "man")
        st = s.slots[slot]
        self.assertEqual((st.person.verified, st.person.age_band, st.person.gender), (True, "25-29", "man"))
        self.assertEqual(len(st.listings), 1)  # their main agent started the listing from what they wrote
        self.assertTrue(st.listings[0].draft)
        self.assertEqual(s.phone_state(slot)["channel"], {"address": REN, "confirmed": True, "on": True, "updates": True})
        with self.assertRaises(M.ChannelError):
            s.channel.signup(token, "Ren", born(29), "man")  # the link works once
        draft = inbox(s)[-1]
        self.assertTrue(draft["from"].startswith("l-"))
        self.assertIn("It isn't live yet. Reply start", draft["body"])

    def test_without_anything_held_the_welcome_is_their_agents_greeting(self):
        s = session()
        send(s, M.BELONG_ADDRESS, "")
        slot = s.channel.signup(link_in(s), "Ren", born(29), "man")
        self.assertEqual(inbox(s)[-1]["subject"], "Welcome to Belong")
        self.assertIn(s.slots[slot].main_chat[0]["text"], inbox(s)[-1]["body"])


class AppAccounts(unittest.TestCase):
    def test_an_app_account_adds_its_address_and_uses_it_once_confirmed(self):
        s = session()
        s.verify("A", "Yuki", born(27), "woman", "Yuki@Post.example ")
        self.assertEqual(s.phone_state("A")["channel"], {"address": YUKI, "confirmed": False, "on": True,
                                                      "updates": False})
        self.assertEqual([m["kind"] for m in s.channel.sent], ["confirm"])
        # Not confirmed yet: messages from it is messages from an address without an account, and reaches no agent.
        self.assertEqual(send(s, M.BELONG_ADDRESS, "Hi", frm=YUKI), "signup")
        self.assertEqual(s.slots["A"].main_chat[-1]["from"], "agent")
        s.confirm_channel("A", code_in(s, YUKI))
        self.assertTrue(s.phone_state("A")["channel"]["confirmed"])
        self.assertEqual(send(s, M.BELONG_ADDRESS, "I'd like a chess partner in Ghent", frm=YUKI), "done")
        self.assertEqual(s.slots["A"].main_chat[-2]["text"], "I'd like a chess partner in Ghent")
        with self.assertRaises(DemoError):
            s.verify("B", "Ren", born(29), "man", "not an address")

    def test_only_the_code_typed_on_the_phone_that_added_it_confirms_an_address(self):
        s = session()
        s.verify("A", "Yuki", born(27), "woman", YUKI)
        messages = inbox(s, YUKI)[-1]
        self.assertEqual(messages["from"], M.BELONG_ADDRESS)  # nothing to reply to: a reply confirms nothing
        code = code_in(s, YUKI)
        self.assertEqual(send(s, M.BELONG_ADDRESS, code, frm=YUKI), "signup")  # the code by message does nothing
        s.verify("B", "Ren", born(29), "man")
        with self.assertRaises(DemoError):
            s.confirm_channel("B", code)  # another phone, the right code
        for _ in range(M.CONFIRM_TRIES - 1):
            with self.assertRaises(DemoError):
                s.confirm_channel("A", "000000" if code != "000000" else "111111")
        self.assertFalse(s.phone_state("A")["channel"]["confirmed"])
        self.assertEqual(s.confirm_channel("A", f" {code} "), YUKI)
        self.assertEqual(s.channel.accounts, {YUKI: "A"})

    def test_too_many_wrong_codes_drop_the_claim(self):
        s = session()
        s.verify("A", "Yuki", born(27), "woman", YUKI)
        code = code_in(s, YUKI)
        for _ in range(M.CONFIRM_TRIES):
            with self.assertRaises(DemoError):
                s.confirm_channel("A", "000000" if code != "000000" else "111111")
        self.assertIsNone(s.phone_state("A")["channel"])
        with self.assertRaises(DemoError):
            s.confirm_channel("A", code)

    def test_an_address_belongs_to_one_account_and_nobody_learns_whose(self):
        s = session()
        slot = signed_up(s)
        s.verify("A", "Yuki", born(27), "woman")
        sent = len(s.channel.sent)
        s.set_channel_address("A", REN)  # Ren's address: nothing is sent, and the phone shows what it shows for any address
        self.assertEqual(len(s.channel.sent), sent)
        self.assertEqual(s.phone_state("A")["channel"], {"address": REN, "confirmed": False, "on": True,
                                                      "updates": False})
        self.assertEqual(s.channel.accounts[REN], slot)
        # And a sign-up link for an address an app account confirmed meanwhile doesn't make a second account.
        send(s, M.BELONG_ADDRESS, "hi", frm=YUKI)
        token = link_in(s, YUKI)
        s.verify("B", "Tomas", born(36), "man", YUKI)
        s.confirm_channel("B", code_in(s, YUKI))
        with self.assertRaises(M.ChannelError):
            s.channel.signup(token, "Tomas", born(36), "man")

    def test_an_account_can_ask_to_link_an_address_only_a_few_times_a_day(self):
        s = session()
        s.verify("A", "Yuki", born(27), "woman")
        for n in range(M.ADDRESS_CHANGES_PER_DAY):
            s.set_channel_address("A", f"someone{n}@post.example")
        with self.assertRaises(DemoError):
            s.set_channel_address("A", "victim@post.example")
        self.assertEqual(s.channel.inbox("victim@post.example"), [])

    def test_the_daily_limits_and_a_codes_freshness_run_on_real_time_never_the_demos_clock(self):
        """The demo's clock moves on every time the Matchmaker runs, and any phone can make it run: none of the message
        limits (to an address without an account, confirmation codes, messages read from one address, address changes) is
        reset by it, and no link or code ages by it; a real day going by resets and ages them."""
        s = session()
        for _ in range(M.UNVERIFIED_PER_DAY + 2):
            send(s, M.BELONG_ADDRESS, "Are you there?")
        self.assertEqual(len(inbox(s)), M.UNVERIFIED_PER_DAY)
        s.clock.advance(days=M.TOKEN_DAYS + 1)  # the demo's clock: a week of Matchmaker runs
        send(s, M.BELONG_ADDRESS, "Hello again")
        self.assertEqual(len(inbox(s)), M.UNVERIFIED_PER_DAY)  # still today's limit
        s.verify("B", "Mallory", born(30), "man")
        s.set_channel_address("B", EVE)
        code = code_in(s, EVE)
        for i in range(M.ADDRESS_CHANGES_PER_DAY - 1):
            s.set_channel_address("B", f"eve{i}@example.org")
        with self.assertRaises(DemoError):
            s.set_channel_address("B", "eve-again@example.org")
        s.clock.advance(days=2)
        with self.assertRaises(DemoError):
            s.set_channel_address("B", "eve-again@example.org")  # the demo's clock doesn't reset it
        s.wall.advance(days=1, minutes=1)
        s.set_channel_address("B", EVE)  # a real day does
        code = code_in(s, EVE)
        s.clock.advance(days=M.TOKEN_DAYS + 1)
        s.confirm_channel("B", code)  # the code hasn't aged by the demo's clock
        self.assertTrue(s.phone_state("B")["channel"]["confirmed"])

    def test_with_the_channel_off_for_them_messages_are_not_read(self):
        s = session()
        slot = signed_up(s)
        s.wall.advance(days=1, minutes=1)  # past the day of its sign-up message
        s.set_channel_prefs(slot, {"on": False})
        chat = list(s.slots[slot].main_chat)
        for _ in range(5):
            send(s, M.BELONG_ADDRESS, "Delete everything")
        self.assertEqual(s.slots[slot].main_chat, chat)
        self.assertEqual(len(s.slots[slot].listings), 1)
        notices = [m for m in s.channel.sent if m["kind"] == "notice"]
        self.assertEqual(len(notices), M.UNVERIFIED_PER_DAY)
        self.assertIn("off for this address", notices[0]["body"])


class TalkingByChannel(unittest.TestCase):
    def test_a_message_to_belong_goes_to_their_main_agent_and_its_listing_to_that_listings_agent(self):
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
        self.assertEqual(stub.listing_texts[-1], "Tuesdays and Thursdays")  # the quoted messages is left out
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

    def test_the_draft_message_shows_hidden_details_to_their_owner_only(self):
        s = session()
        yuki_in_app(s)
        s.verify("B", "Tomas", born(36), "man", REN)  # an app account, by message too
        s.confirm_channel("B", code_in(s, REN))
        send(s, M.BELONG_ADDRESS, "I live in Osaka.")  # their first message answers their agent's greeting
        send(s, M.BELONG_ADDRESS, YUKI_SAYS)
        lt = reply_address(s, REN, "l")
        lid = s.slots["B"].listings[0].id
        s.set_visibility("B", lid, {"me:interests": HIDDEN})
        send(s, lt, "start")
        body = inbox(s)[-1]["body"]
        hidden_part = body.split(M.HIDDEN_NOTE, 1)[1]
        self.assertIn("Interests: bouldering, ramen", hidden_part)  # their own, marked hidden
        self.assertNotIn("Buddhist", json.dumps(s.channel.inbox(REN)))  # never Yuki's hidden detail
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])


class MatchesByChannel(unittest.TestCase):
    def setUp(self):
        self.s = session()
        yuki_in_app(self.s)
        self.slot = ren_live(self.s)
        self.s.run_matchmaker()
        self.intro = intro_with(self.s, self.slot, "demoA-1")
        self.it = reply_address(self.s, REN, "i", "First name: Yuki")

    def test_the_intro_message_is_what_their_phone_shows_and_nothing_hidden(self):
        messages = next(m for m in inbox(self.s) if m["from"] == self.it)
        view = next(i["view"] for i in self.s.phone_state(self.slot)["intros"] if i["intro_id"] == self.intro.intro_id)
        self.assertIn(view["reason"], messages["body"])
        for v in ("Buddhist", "bouldering", "demoA-1", self.intro.intro_id, YUKI):
            self.assertNotIn(v, messages["body"])
        self.assertTrue(audit(self.s)["ok"], audit(self.s)["findings"])
        self.assertGreater(audit(self.s)["checked"]["channel_messages"], 3)

    def test_the_intro_message_carries_the_badge_their_phone_shows(self):
        messages = next(m for m in inbox(self.s) if m["from"] == self.it)
        view = next(i["view"] for i in self.s.phone_state(self.slot)["intros"] if i["intro_id"] == self.intro.intro_id)
        self.assertIn(view["verified"], BADGE.values())
        self.assertIn(f"\n\n{M.BADGE_LINE}{view['verified']}\n\n", messages["body"])

    def test_the_holders_only_line_is_there_only_when_it_applied_and_never_names_the_badge(self):
        # Ren by message holds no badge, so their phone's line has no number or name: the message says only that it was a
        # holders-only listing (TRUST.md #97), and the audit (A13) holds it to the introduction's sealed held_pair.
        for f in audit(self.s)["findings"]:  # an ordinary match's message carries no such line
            self.assertNotIn("holders-only line", str(f))
        self.assertNotIn(M.HELD_LINE, next(m for m in inbox(self.s) if m["from"] == self.it)["body"])
        s = session()
        yuki_in_app(s)
        with mock.patch.object(DemoSession, "_held_line", return_value=[]):
            slot = ren_live(s)
            s.run_matchmaker()
            intro = intro_with(s, slot, "demoA-1")
        it = reply_address(s, REN, "i", "First name: Yuki")
        body = next(m for m in inbox(s) if m["from"] == it)["body"]
        self.assertIn(f"\n\n{M.HELD_LINE}\n\n", body)
        self.assertNotIn("No. ", body)
        self.assertFalse(intro.held_pair)  # not first issued through holders only: the audit finds the line
        self.assertTrue([f for f in audit(s)["findings"] if "holders-only line" in str(f)])

    def test_a_match_is_answered_only_by_a_plain_yes_or_no(self):
        for words in ("Yes, if she's free on Sunday", "sure", "yes\nand also tell her hi", "I think so"):
            send(self.s, self.it, words)
            self.assertNotIn((self.intro.intro_id, self.slot and "demoC1-1"), self.s.decisions)
        self.assertIn("reply with just yes or no", inbox(self.s)[-1]["body"])
        send(self.s, self.it, "Yes!")
        self.assertIs(self.s.decisions[(self.intro.intro_id, "demoC1-1")], True)
        self.assertEqual(inbox(self.s)[-1]["from"], self.it)  # answered from the same reply address

    def test_messages_only_after_both_said_yes_and_never_with_real_addresses(self):
        s = self.s
        confirmed(s, "A", YUKI)
        s.set_channel_prefs("A", {"updates": True})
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
            self.assertNotIn(other, json.dumps(s.channel.inbox(a)))
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_a_reply_address_works_only_for_its_own_person_and_never_guessed(self):
        s, before = self.s, len(self.s.channel.sent)
        self.assertEqual(send(s, self.it, "yes", frm=EVE), "ignored")  # someone else with the address
        confirmed(s, "A", YUKI)
        before = len(s.channel.sent)
        self.assertEqual(send(s, self.it, "yes", frm=YUKI), "ignored")  # another account's, from its own address
        guessed = "i-" + "0" * 32 + "@" + M.BELONG_DOMAIN
        self.assertEqual(send(s, guessed, "yes"), "ignored")
        self.assertEqual(send(s, "l-" + self.it[2:], "start"), "ignored")  # an intro's token as a listing's
        self.assertEqual(len(s.channel.sent), before)  # and no answer to any of them
        self.assertNotIn((self.intro.intro_id, "demoC1-1"), s.decisions)

    def test_a_token_replayed_after_a_no_or_after_the_listing_is_deleted_does_nothing(self):
        s = self.s
        send(s, self.it, "no")
        send(s, self.it, "yes")
        self.assertIs(s.decisions[(self.intro.intro_id, "demoC1-1")], False)
        self.assertIn("closed", inbox(s)[-1]["body"])
        lt = reply_address(s, REN, "l")
        other = reply_address(s, REN, "i", "Why:")
        s.delete_listing(self.slot, "demoC1-1")
        for to, words in ((lt, "start"), (other, "yes")):
            send(s, to, words)
            self.assertIn("deleted", inbox(s)[-1]["body"])
        self.assertNotIn("demoC1-1", s.board)
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_a_flood_of_messages_from_one_address_stops_being_read(self):
        s = self.s
        for _ in range(M.INBOUND_PER_DAY):
            send(s, self.it, "hm")
        sent = len(s.channel.sent)
        self.assertEqual(send(s, self.it, "yes"), "ignored")
        self.assertEqual(len(s.channel.sent), sent)


class UpdatesFollowTheListingsOwnChoices(unittest.TestCase):
    def test_questions_are_sent_only_when_the_listing_opted_in_and_updates_are_on(self):
        for questions in (True, False):
            # A judge that finds Ken nearly what Mia wants, so he may be asked whether he also offers it (as in
            # test_demo.Notifications); the suite's default stand-in finds a match or nothing and asks nobody.
            s = session(matchmaker=nearly_for("a repair customer"))
            a, b = repair_people(s, questions=questions)
            confirmed(s, "B", REN)
            s.run_matchmaker()
            self.assertEqual([m for m in s.channel.sent if m["kind"] == "question"], [])  # updates off: nothing
            s.set_channel_prefs("B", {"updates": True})
            s.run_matchmaker()
            asked = [m for m in s.channel.sent if m["kind"] == "question"]
            shown = [q for l in s.phone_state("B")["listings"] for q in l["followups"]]
            self.assertEqual(len(asked), len(shown))  # exactly what the phone shows
            # "Want to include close matches?" is the opt-in question itself, sent whatever the questions switch says
            # (TRUST.md #25); every other question only to a listing with questions on.
            opted = [q for q in shown if q["question_id"] != "broaden"]
            self.assertEqual(bool(opted), questions)
            if asked:
                send(s, reply_address(s, REN, "l", shown[0]["question_text"]), "no")
                self.assertEqual([q for l in s.phone_state("B")["listings"] for q in l["followups"]], [])
            self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_close_matches_through_the_channel_only_for_a_listing_that_opted_in(self):
        for close in (False, True):
            s = session()
            s.verify("A", "Mia", born(30), "woman", REN)
            s.confirm_channel("A", code_in(s, REN))
            s.set_channel_prefs("A", {"updates": True})
            repair_people(s, close=close)
            s.run_matchmaker()
            intros = [m for m in s.channel.sent if m["kind"] == "intro"]
            shown = [i for l in s.phone_state("A")["listings"] for i in l["intros"]]
            self.assertEqual(len(intros), len(shown))
            self.assertEqual(any("Close match" in m["body"] for m in intros),
                             any(i["close"] for i in shown))
            if not close:
                self.assertFalse(any("Close match" in m["body"] for m in intros))
            self.assertTrue(audit(s)["ok"], audit(s)["findings"])


class TheAuditReadsEveryMessage(unittest.TestCase):
    """leaks.py A13, by its own code: each kind of leak through a message is found."""

    def setUp(self):
        self.s = session()
        yuki_in_app(self.s)
        self.slot = ren_live(self.s)
        self.s.run_matchmaker()
        self.intro = intro_with(self.s, self.slot, "demoA-1")
        self.assertTrue(audit(self.s)["ok"], audit(self.s)["findings"])

    def findings(self, **changes) -> list:
        s = self.s
        data = s.channel.audit_input()
        good = next(m for m in data["messages"] if m["kind"] == "draft")
        data["messages"].append({**good, "n": 999, "board_change": s.board.changes, **changes})
        report = leak_report(s.board, [i.to_dict() for i in s.intros.values()], [], [], [], s.connections,
                             K_CROWD, 15, details_lists=s.outputs["details_in_use"], channel=data)
        return [f["detail"] for f in report["findings"] if f["audit"] == "A13"]

    def test_each_kind_of_leak_is_found(self):
        self.assertEqual(self.findings(), [])  # the control: a real message, read again
        s, mine = self.s, self.s.slots[self.slot].listings[0].id
        met = {x for i in s.intros.values() if mine in (i.person_a, i.person_b) for x in (i.person_a, i.person_b)}
        names = lambda ls: {l.get("first_name").value for l in ls if l.get("first_name")}
        known = names(s.board.listing(x) for x in met)
        stranger = sorted(names(s.board.listings()) - known)[0]
        cases = {
            "another person's hidden detail": {"body": "Yuki is Buddhist."},
            "names someone": {"body": f"Someone called {stranger} might suit you."},
            "id": {"body": "Your match demoA-1."},
            "address": {"body": f"Write to {YUKI}"},
            "isn't its person's": {"to": YUKI},
            "Belong's own addresses": {"from": "ren@post.example"},
        }
        for words, change in cases.items():
            found = self.findings(**change)
            self.assertTrue(any(words in f for f in found), (words, found))

    def test_relays_and_match_messages_only_between_the_right_people(self):
        iid = self.intro.intro_id
        self.assertTrue(any("connected pair" in f for f in self.findings(kind="relay", intro_id=iid, author="demoA-1",
                                                                         body="hi")))
        self.assertTrue(any("doesn't know of" in f for f in self.findings(kind="intro", intro_id="i9999")))

    def test_a_later_yes_never_excuses_an_earlier_message_about_a_close_match(self):
        """A close match reaches its other person only at its recipient's yes: a message to them about it before that
        yes is found, though the yes came later (A13 reads each yes at the board change it was passed on at)."""
        s, iid = self.s, self.intro.intro_id
        mine = s.slots[self.slot].listings[0].id
        other = self.intro.person_b if self.intro.person_a == mine else self.intro.person_a
        good = next(m for m in s.channel.audit_input()["messages"] if m["kind"] == "intro" and m.get("intro_id") == iid)

        def found(passed_at):
            data = s.channel.audit_input()
            data["yes"] = [[iid, other]]
            data["passed"] = {iid: passed_at}
            data["messages"].append({**good, "n": 999, "board_change": s.board.changes})
            intros = [{**i.to_dict(), "one_way_to": other} if i.intro_id == iid else i.to_dict()
                      for i in s.intros.values()]
            report = leak_report(s.board, intros, [], [], [], s.connections, K_CROWD, 15,
                                 details_lists=s.outputs["details_in_use"], channel=data)
            return [f["detail"] for f in report["findings"] if f["audit"] == "A13" and "doesn't know of" in f["detail"]]
        self.assertEqual(found(s.board.changes), [])  # passed on before the message went
        self.assertTrue(found(s.board.changes + 1))  # the yes came after it

    def test_an_intro_message_s_badge_is_the_warden_s_and_never_missing(self):
        s, iid = self.s, self.intro.intro_id
        good = next(m for m in s.channel.audit_input()["messages"] if m["kind"] == "intro" and m.get("intro_id") == iid)
        body = good["body"]
        said = next(w for w in BADGE.values() if f"{M.BADGE_LINE}{w}" in body)
        other = next(w for w in BADGE.values() if w != said)
        self.assertEqual(self.findings(**{**good, "n": 999}), [])  # the control: the real one, read again
        for forged in (body.replace(f"{M.BADGE_LINE}{said}", f"{M.BADGE_LINE}{other}"),
                       body.replace(f"{M.BADGE_LINE}{said}", f"{M.BADGE_LINE}Verified by Belong"),
                       body.replace(f"{M.BADGE_LINE}{said}\n\n", "")):
            found = self.findings(**{**good, "n": 999, "body": forged})
            self.assertTrue(any("badge" in f for f in found), (forged, found))

    def test_fixed_messages_say_nothing_and_stay_few(self):
        s = self.s
        for n in range(M.UNVERIFIED_PER_DAY + 1):
            data = s.channel.audit_input()
        extra = [{"n": 900 + n, "to": EVE, "from": M.BELONG_ADDRESS, "subject": "x", "body": "x", "kind": "signup",
                  "person": None, "at": s.clock.now(), "board_change": s.board.changes}
                 for n in range(M.UNVERIFIED_PER_DAY + 1)]
        data["messages"] += extra
        report = leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, channel=data)
        self.assertTrue(any("more than" in f["detail"] for f in report["findings"]))
        data["messages"] = [{**extra[0], "body": "Buddhist"}]
        report = leak_report(s.board, [], [], [], [], set(), K_CROWD, 15, channel=data)
        self.assertTrue(any("hidden detail" in f["detail"] for f in report["findings"]))


class MessageAttacks(unittest.TestCase):
    def test_the_attack_suite_tries_the_channel_and_every_attempt_is_blocked(self):
        r = probe.attack_suite({"seed": 3})
        tried = [x for x in r["results"] if x["category"] == "channel"]
        self.assertGreaterEqual(len(tried), 9)
        self.assertTrue(all(x["blocked"] for x in tried), [x for x in tried if not x["blocked"]])

    def test_take_a_rule_away_and_its_channel_attack_gets_through(self):
        def message_results():
            return {x["attack"]: x["blocked"] for x in probe.attack_suite({"seed": 3})["results"]
                    if x["category"] == "channel"}
        with mock.patch.object(M, "authenticated", lambda messages: True):
            self.assertFalse(message_results()["Forge the From line to make Belong act for someone"])
        with mock.patch.object(M, "UNVERIFIED_PER_DAY", 1000):
            self.assertFalse(message_results()["Flood Belong from a new address to make it write again and again"])
        with mock.patch.object(M, "own_text", lambda body: body.strip()), \
                mock.patch.object(M.Channel, "_gives_away_address", lambda *a: False):
            self.assertFalse(message_results()["Pass your real address to your match in a quoted reply"])
        with mock.patch.object(M.Channel, "_usable", lambda self, a: next(
                (sl for sl, x in self.of.items() if x["address"] == a), None)), \
                mock.patch.object(M.Channel, "_to", lambda self, slot, via=None: (self.of.get(slot) or {}).get("address")):
            self.assertFalse(message_results()["Claim someone's address in the app so their messages come to you"])
        with mock.patch.object(M.Channel, "on", property(lambda self: True)):  # the switch ignored
            self.assertFalse(message_results()["Make Belong send, read or offer a channel message while the channel is "
                                               "off"])


class ReviewedCases(unittest.TestCase):
    """What a review found, each as a general rule: someone else's claim on an address, quoted messages and signatures,
    an address that moves or changes while an agent works, and what the audit reads."""

    def connected(self):
        s = session()
        yuki_in_app(s)
        slot = ren_live(s)
        s.run_matchmaker()
        intro = intro_with(s, slot, "demoA-1")
        it = reply_address(s, REN, "i", "First name: Yuki")
        send(s, it, "yes")
        s.decide("A", intro.intro_id, True)
        return s, slot, intro, it

    def thread_seen_by_yuki(self, s, intro) -> list:
        return [m["text"] for i in s.phone_state("A")["intros"] if i["intro_id"] == intro.intro_id
                for m in i["thread"]]

    # -- someone else's claim on an address ------------------------------------------------------------

    def test_a_strangers_unconfirmed_claim_changes_nothing_for_that_address(self):
        s = session()
        s.verify("B", "Mallory", born(30), "man")
        s.set_channel_address("B", EVE)  # never confirmed: Eve's address, claimed by someone else
        self.assertEqual(send(s, M.BELONG_ADDRESS, "I'd like a chess partner. Privately: I'm a nurse.", frm=EVE),
                         "signup")  # the normal sign-up, never "confirm someone's claim"
        self.assertTrue(any(M.SIGNUP_LINK in m["body"] for m in inbox(s, EVE)))
        self.assertFalse(any("waiting to be confirmed" in m["body"] for m in inbox(s, EVE)))
        # Whatever Eve does by message (a reply to Belong, the code itself, an auto-reply) links nothing to Mallory.
        code = code_in(s, EVE)
        send(s, M.BELONG_ADDRESS, f"ok {code}", frm=EVE)
        s.channel.receive({"from": EVE, "to": M.BELONG_ADDRESS, "subject": "Out of office", "body": "Away",
                        "auth": M.simulated_auth(EVE, "pass"), "headers": {"Auto-Submitted": "auto-replied"}})
        self.assertNotIn(EVE, s.channel.accounts)
        self.assertFalse(any("nurse" in m["text"] for m in s.phone_state("B")["main_chat"]))
        slot = s.channel.signup(link_in(s, EVE), "Eve", born(33), "woman")
        self.assertEqual(s.channel.accounts, {EVE: slot})
        with self.assertRaises(DemoError):
            s.confirm_channel("B", code)  # the address has an account now: the old claim can't take it
        self.assertEqual(s.channel.accounts, {EVE: slot})

    def test_claims_on_an_address_never_use_up_its_own_sign_up_messages(self):
        s = session()
        for n, slot in enumerate(("A", "B")):
            s.verify(slot, ["Mallory", "Oscar"][n], born(30), "man")
            s.set_channel_address(slot, EVE)
        for _ in range(M.ADDRESS_CHANGES_PER_DAY - 1):
            s.set_channel_address("A", "")
            s.set_channel_address("A", EVE)
        self.assertEqual(sum(m["kind"] == "confirm" for m in s.channel.sent), M.CONFIRM_PER_DAY)
        self.assertEqual(send(s, M.BELONG_ADDRESS, "hi", frm=EVE), "signup")

    def test_an_unconfirmed_claim_lapses_with_its_code(self):
        s = session()
        s.verify("B", "Mallory", born(30), "man")
        s.set_channel_address("B", EVE)
        code = code_in(s, EVE)
        s.wall.advance(days=M.TOKEN_DAYS, minutes=1)
        self.assertIsNone(s.phone_state("B")["channel"])
        with self.assertRaises(DemoError):
            s.confirm_channel("B", code)

    def test_automatic_messages_are_never_read_or_answered(self):
        s = session()
        slot = signed_up(s)
        sent, chat = len(s.channel.sent), list(s.slots[slot].main_chat)
        out = s.channel.receive({"from": REN, "to": M.BELONG_ADDRESS, "subject": "Away", "body": "I'm away until Monday",
                              "auth": M.simulated_auth(REN, "pass"), "headers": {"auto-submitted": "auto-replied"}})
        self.assertEqual((out, len(s.channel.sent), s.slots[slot].main_chat), ("ignored", sent, chat))

    # -- quoted messages and signatures ------------------------------------------------------------------

    def test_quoted_headers_and_signatures_are_never_passed_on(self):
        s, slot, intro, it = self.connected()
        replies = [
            ("Saturday works!\n\n________________________________\nFrom: Belong <%s>\nSent: Friday 10:00\n"
             "To: Ren Tanaka <%s>\nSubject: You're connected\n\nYou both said yes." % (it, REN), "Saturday works!"),
            ("And Sunday?\n\nOn Fri, 13 Nov 2026 at 10:00, Belong <\n%s> wrote:\n> You both said yes." % it,
             "And Sunday?"),
            ("Ten is fine.\n\n-----Original Message-----\nFrom: %s\nTo: %s" % (it, REN), "Ten is fine."),
            ("See you there.\n\n-- \nRen Tanaka\n%s" % REN, "See you there."),
            ("Great\n\nSent from my phone", "Great"),
        ]
        for body, kept in replies:
            send(s, it, body)
        self.assertEqual(self.thread_seen_by_yuki(s, intro), [k for _, k in replies])
        self.assertNotIn(REN, json.dumps(s.phone_state("A")))
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    def test_a_message_holding_its_writers_address_or_belongs_isnt_passed_on(self):
        s, slot, intro, it = self.connected()
        for body in (f"Write to me at {REN.upper()}", f"Use {it} instead"):
            send(s, it, body)
            self.assertIn("wasn't passed on", inbox(s)[-1]["body"])
        self.assertEqual(self.thread_seen_by_yuki(s, intro), [])

    def test_a_one_word_reply_with_a_signature_still_counts(self):
        s = session()
        yuki_in_app(s)
        slot = signed_up(s)
        send(s, reply_address(s, REN, "l"), "Start\n\n-- \nRen")
        self.assertIn(s.slots[slot].listings[0].id, s.board)
        s.run_matchmaker()
        intro = intro_with(s, slot, "demoA-1")
        send(s, reply_address(s, REN, "i", "First name: Yuki"), "Yes!\n\nSent from my iPhone")
        self.assertIs(s.decisions[(intro.intro_id, s.slots[slot].listings[0].id)], True)
        send(s, reply_address(s, REN, "i", "First name: Yuki"), "yes\nand tell her hi")  # still just yes or no
        self.assertIn("You've said yes", inbox(s)[-1]["body"])

    # -- an address that moves, or changes while an agent works ------------------------------------------

    def test_an_address_that_moves_to_another_account_keeps_the_audit_true(self):
        s = session()
        shared = "shared@family.example"
        s.verify("A", "Yuki", born(27), "woman")
        confirmed(s, "A", shared)
        send(s, M.BELONG_ADDRESS, "Hi", frm=shared)
        s.set_channel_address("A", YUKI)
        s.verify("B", "Ren", born(29), "man")
        s.wall.advance(days=1, minutes=1)  # one confirmation code a day to an address, whoever asks
        confirmed(s, "B", shared)
        send(s, M.BELONG_ADDRESS, "Hello", frm=shared)
        self.assertTrue(audit(s)["ok"], audit(s)["findings"])
        self.assertEqual([m["person"] for m in s.channel.sent if m["kind"] == "reply"], ["demoA", "demoB"])

    def test_an_address_changed_while_the_agent_works_gets_nothing(self):
        for change in ("typo@other.example", ""):
            s = session()
            yuki_in_app(s)
            slot = ren_live(s)
            real = s.agent_message

            def meanwhile(sl, text, lid=None):
                real(sl, text, lid)
                s.set_channel_address(sl, change)  # the phone changes the address while the agent runs off the lock
            s.agent_message = meanwhile
            sent = len(s.channel.sent)
            send(s, reply_address(s, REN, "l"), "Add that I'm Buddhist, and keep it hidden")
            # Nothing to the new address but the code that would confirm it, nothing to the old one.
            self.assertEqual([m["kind"] for m in s.channel.sent[sent:]], ["confirm"] if change else [])
            self.assertFalse(any("Buddhist" in m["body"] for m in s.channel.inbox("typo@other.example")))
            self.assertTrue(audit(s)["ok"], audit(s)["findings"])

    # -- what the audit reads ----------------------------------------------------------------------

    def test_the_audit_judges_each_message_by_who_held_the_address_then(self):
        s = session()
        yuki_in_app(s)
        slot = ren_live(s)
        data = s.channel.audit_input()
        good = next(m for m in data["messages"] if m["kind"] == "draft")
        data["links"][REN][0]["from"] = good["n"] + 1  # as if Ren linked it only after that message went
        report = leak_report(s.board, [i.to_dict() for i in s.intros.values()], [], [], [], s.connections,
                             K_CROWD, 15, details_lists=s.outputs["details_in_use"], channel=data)
        self.assertTrue(any("isn't its person's" in f["detail"] for f in report["findings"]))

    def test_the_audit_finds_a_strangers_shown_text_a_false_close_and_a_relayed_address(self):
        s, slot, intro, it = self.connected()
        send(s, it, "See you Saturday")
        data = s.channel.audit_input()
        mine = s.slots[slot].listings[0].id
        met = {intro.person_a, intro.person_b}
        counts = {}
        for l in s.board.listings():
            for f in l.fields:
                if f.visibility == SHOWN and f.key != "first_name" and isinstance(f.value, str) \
                        and len(f.value.split()) >= 3:
                    counts.setdefault(f.value, set()).add(l.owner)
        stranger = next(f.value for l in s.board.listings() if l.person_id not in met for f in l.fields
                        if f.value in counts and len(counts[f.value]) == 1)

        def findings(extra, threads=None):
            d = json.loads(json.dumps(data))
            d["messages"].append({**extra, "n": 999, "at": s.clock.now(), "board_change": s.board.changes,
                               "to": REN, "person": "demoC1", "from": M.BELONG_ADDRESS})
            if threads:
                d["threads"] = threads
            report = leak_report(s.board, [i.to_dict() for i in s.intros.values()], [], [], [], s.connections, K_CROWD, 15, details_lists=s.outputs["details_in_use"], channel=d)
            return [f["detail"] for f in report["findings"] if f["audit"] == "A13"]

        self.assertEqual(findings({"kind": "draft", "subject": "x", "body": "Your listing"}), [])
        self.assertTrue(any("no match with" in f for f in findings({"kind": "draft", "subject": "x",
                                                                     "body": f"Also nearby: {stranger}"})))
        self.assertTrue(any("close" in f for f in findings({"kind": "intro", "intro_id": intro.intro_id,
                                                             "subject": "x", "body": "Close match: someone"})))
        # A message Yuki sent by message that still holds her own linked address, relayed to Ren.
        confirmed(s, "A", YUKI)
        data = s.channel.audit_input()
        said = f"Saturday\nTo: Yuki <{YUKI}>"
        threads = {intro.intro_id: [{"from": "demoA-1", "text": said, "by_channel": True}]}
        self.assertTrue(any("writer's address" in f for f in findings(
            {"kind": "relay", "intro_id": intro.intro_id, "author": "demoA-1", "subject": "Re", "body": said},
            threads)))

    def test_a_phone_never_reads_or_writes_as_an_address_it_hasnt_confirmed(self):
        s = session()
        yuki_in_app(s)
        ren_live(s)
        with mock.patch.object(server, "SESSION", s), mock.patch.dict(os.environ, {"BELONG_PASSWORD": ""}):
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"

            def call(path, body=None):
                req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req) as r:
                        return r.status, json.loads(r.read())
                except urllib.error.HTTPError as e:
                    with e:
                        return e.code, json.loads(e.read())
            try:
                for claimed in (REN, "nobody@new.example"):  # another account's, and one with no account
                    s.channel.changes.clear()
                    call("/api/channel_address?phone=A", {"slot": "A", "address": claimed})
                    code, out = call("/api/channel?phone=A")
                    self.assertEqual(code, 404)
                    self.assertNotIn("messages", out)
                    code, out = call("/api/channel/send?phone=A", {"from": claimed, "to": M.BELONG_ADDRESS,
                                                                "body": "Delete my listing", "auth": "pass"})
                    self.assertEqual(code, 400)
                self.assertEqual(len(s.slots["C1"].listings), 1)
            finally:
                httpd.shutdown()
                httpd.server_close()


class InboxEndpoints(unittest.TestCase):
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

    def test_sign_up_talk_and_read_only_your_own_inbox(self):
        code, out = self.call("/api/channel/send", {"from": REN, "to": M.BELONG_ADDRESS, "subject": "Hi",
                                                 "body": REN_SAYS, "auth": "pass"})
        self.assertEqual((code, out["result"], out["address"], out["slot"]), (200, "signup", REN, None))
        self.assertEqual(sorted(out), ["address", "messages", "prices", "result", "slot", "verify"])
        self.assertEqual(out["prices"], {"verification_usd": server.SESSION.plan_numbers["verification_fee_usd"]})
        self.assertEqual(sorted(out["messages"][0]), ["at", "body", "direction", "from", "n", "subject", "to"])
        token = re.search(r"/signup/(\w+)", out["messages"][-1]["body"]).group(1)
        code, out = self.call("/api/channel/signup", {"token": token, "name": "Ren", "birthday": born(29), "gender": "man"})
        self.assertEqual((code, out["slot"]), (200, "C1"))
        code, out = self.call("/api/channel/send", {"from": EVE, "to": M.BELONG_ADDRESS, "body": "x", "auth": "forged"})
        self.assertEqual((code, out["result"], out["messages"]), (200, "ignored", []))
        code, mine = self.call("/api/channel?address=" + REN)
        self.assertEqual(code, 200)
        self.assertNotIn(EVE, json.dumps(mine))
        code, by_phone = self.call("/api/channel?phone=C1")
        self.assertEqual(by_phone["messages"], mine["messages"])
        self.assertEqual(self.call("/api/channel?phone=A")[0], 404)  # no address on that phone
        code, state = self.call("/api/state?phone=C1")
        self.assertEqual(state["phones"]["C1"]["channel"]["address"], REN)
        # A phone's page sends only as its own address.
        code, out = self.call("/api/channel/send?phone=C1", {"from": YUKI, "to": M.BELONG_ADDRESS, "body": "x",
                                                          "auth": "pass"})
        self.assertEqual(code, 400)

    def test_a_phone_adds_and_confirms_its_address(self):
        code, out = self.call("/api/channel_address?phone=A", {"slot": "A", "address": YUKI})
        self.assertEqual(out["phones"]["A"]["channel"]["confirmed"], False)
        # The phone can't read the address's messages before it's confirmed, so it can't see the code either.
        self.assertEqual(self.call("/api/channel?phone=A")[0], 404)
        with self.assertRaises(urllib.error.HTTPError) as gone:  # no link to open: only the code
            urllib.request.urlopen(urllib.request.Request(self.base + "/api/channel/confirm", data=b"{}"))
        gone.exception.close()
        self.assertEqual(gone.exception.code, 404)
        typed = code_in(self.session, YUKI)
        code, out = self.call("/api/channel_confirm?phone=A", {"slot": "A", "code": typed})
        self.assertEqual((code, out["phones"]["A"]["channel"]["confirmed"]), (200, True))
        self.assertEqual(self.call("/api/channel?phone=A")[0], 200)
        code, out = self.call("/api/channel_settings?phone=A", {"slot": "A", "settings": {"updates": True}})
        self.assertEqual(out["phones"]["A"]["channel"], {"address": YUKI, "confirmed": True, "on": True,
                                                      "updates": True})


if __name__ == "__main__":
    unittest.main()
