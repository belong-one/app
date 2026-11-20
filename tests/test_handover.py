"""Between the person's two front ends (TRUST.md #133): each listing records where it was made (_Listing.origin: "app",
or "ai" for one their own AI made through Belong's tools); the web app's Concierge says once that it can see listings
made with their own AI (main_agent.HANDOVER_APP), or asks a new account for its first listing (main_agent.web_start);
and a connected AI is told, in fixed words only (warden.AI_APP_NOTE), that the person also uses the Concierge in the
app, with which of their listings were made there. Never anything said in the other front end. No network."""
from __future__ import annotations

import unittest

from belong import connected, leaks, main_agent
from belong import warden as warden_module
from belong.demo import DemoSession
from belong.server import ACTIONS
from tests.mcp_helpers import Client, new_session
from tests.test_connected import kiln
from tests.helpers import born


def lines(s, slot, text):
    return [m["text"] for m in s.phone_state(slot)["main_chat"]].count(text)


class TheWebAppSaysItOnce(unittest.TestCase):
    def test_listings_made_by_their_own_ai_get_one_handover_line(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        a.data("save_listing", kiln())
        with s.lock:
            self.assertEqual([l["origin"] for l in s.phone_state(a.slot)["listings"]], ["ai"])
            ACTIONS["app_opened"](s, {"slot": a.slot})
            ACTIONS["app_opened"](s, {"slot": a.slot})
            self.assertEqual(lines(s, a.slot, main_agent.HANDOVER_APP), 1)
            self.assertEqual(lines(s, a.slot, main_agent.web_start("Odile")), 0)  # they have a listing
            self.assertTrue(s.store.get(s.account_of[a.slot])["settings"]["said_handover_app"])  # kept for a restart

    def test_a_new_accounts_concierge_opens_on_the_first_question_alone(self):
        s = DemoSession(seed=7, agent=None, people=30)
        s.verify("A", "Rae", born(36), "woman")
        self.assertEqual(lines(s, "A", main_agent.greeting("Rae")), 1)
        s.app_opened("A")
        self.assertEqual([m["text"] for m in s.phone_state("A")["main_chat"]], [main_agent.web_start("Rae")])

    def test_an_app_only_account_gets_no_handover_but_the_first_question_once(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        with s.lock:
            ACTIONS["app_opened"](s, {"slot": a.slot})
            ACTIONS["app_opened"](s, {"slot": a.slot})
            self.assertEqual(lines(s, a.slot, main_agent.web_start("Odile")), 1)
            # One greeting: the first question replaces the sign-up greeting (which asks about them instead) as the
            # chat's opening, so the Concierge doesn't open on two greetings that ask different things.
            chat = s.phone_state(a.slot)["main_chat"]
            said = [m["text"] for m in chat]
            self.assertEqual(said[-1], main_agent.web_start("Odile"))
            self.assertTrue(chat[-1].get("greeting"))
            self.assertNotIn(main_agent.MAIN_CHAT_START, said)
            self.assertEqual([m for m in chat if m.get("greeting")], [chat[-1]])
            self.assertFalse(s.slots[a.slot].greeted)
            ACTIONS["new_listing"](s, {"slot": a.slot})
            ACTIONS["app_opened"](s, {"slot": a.slot})
            self.assertEqual(lines(s, a.slot, main_agent.HANDOVER_APP), 0)
            self.assertEqual(s.phone_state(a.slot)["listings"][0]["origin"], "app")


class TheirAiIsToldOnlyThatTheAppExists(unittest.TestCase):
    def test_an_app_made_listing_brings_the_fixed_note(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        self.assertNotIn("app_note", a.data("account"))  # their AI alone: no note
        mine = a.data("save_listing", kiln())["listing"]
        self.assertFalse(mine["made_in_app"])
        self.assertNotIn("app_note", a.data("listings"))
        with s.lock:  # a listing made in the app, with a draft saved
            lid = ACTIONS["new_listing"](s, {"slot": a.slot})
        s.agent_message(a.slot, "Looking for a fencing partner in Porto", lid)  # takes the lock itself
        account, listings = a.data("account"), a.data("listings")
        self.assertEqual(account["app_note"], warden_module.AI_APP_NOTE)
        self.assertEqual(listings["app_note"], warden_module.AI_APP_NOTE)
        self.assertEqual(sorted(l["made_in_app"] for l in listings["listings"]), [False, True])
        self.assertNotIn("fencing partner in Porto", account["app_note"])
        self.assertEqual([f for f in s._leak_report()["findings"] if f["audit"] == "A20"], [])

    def test_the_note_claims_no_app_made_listing_when_they_only_wrote_to_the_concierge(self):
        # The note is sent whenever used_app is true, which writing to the Concierge alone makes true, so it must stay
        # true then: it says the person uses the Concierge, and nothing about where any listing was made.
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        a.data("save_listing", kiln())
        s.main_message(a.slot, "I live in Porto and speak Portuguese", "me")
        listings = a.data("listings")
        self.assertEqual([l["made_in_app"] for l in listings["listings"]], [False])
        self.assertEqual(listings["app_note"], warden_module.AI_APP_NOTE)
        self.assertNotIn("listing", warden_module.AI_APP_NOTE.lower())
        self.assertEqual(leaks._A20_APP_NOTE, warden_module.AI_APP_NOTE)

    def test_words_planted_in_the_note_are_refused_by_the_warden_and_the_audit(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        with s.lock:
            lid = ACTIONS["new_listing"](s, {"slot": a.slot})
        s.main_message(a.slot, "My concierge secret: lighthouse keeper")  # takes the lock itself
        with s.lock:
            view = s.phone_state(a.slot, effects=False)
        self.assertTrue(view["used_app"])
        good = connected.project("account", view, {})
        self.assertIsNotNone(s.warden.exit_ai_reply(view["holder"], "account", view, good))
        bad = {**good, "app_note": "They told the Concierge: lighthouse keeper."}
        self.assertIsNone(s.warden.exit_ai_reply(view["holder"], "account", view, bad))
        no_app = {**view, "used_app": False}
        self.assertIsNone(s.warden.exit_ai_reply(view["holder"], "account", no_app, good))  # only when it applies
        shape = leaks._A20_SHAPES["account"]
        self.assertTrue(leaks._a20_fits(good, shape, [view]))
        self.assertFalse(leaks._a20_fits(bad, shape, [view]))
        self.assertFalse(leaks._a20_fits(good, shape, [no_app]))
        self.assertIsNotNone(lid)


if __name__ == "__main__":
    unittest.main()
