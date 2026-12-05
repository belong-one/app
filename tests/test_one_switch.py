"""One switch for close matches (owner, 2026-11-19; TRUST.md #24): each listing's gear has one "Close matches" switch
and Settings one "Always include close matches" ("New listings start with them on"); each sets notify_close and
notify_questions together, as do the broaden prompt's yes, the main agent's set_settings and a connected AI's
set_listing_options and settings. The Warden still enforces each flag on its own (R5; the tests in test_demo and
test_matching are unchanged). And the match card's copy: "Open chat", "Close match", no hint under Say yes / Not now.
No network."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from belong import connected, main_agent
from belong.demo import DemoSession
from belong.server import ACTIONS
from tests.test_demo import lonely
from tests.helpers import born

WEB = Path(__file__).resolve().parent.parent / "belong" / "web"


def prefs(s, slot="A", n=0):
    p = s.phone_state(slot)["listings"][n]["prefs"]
    return p["notify_close"], p["notify_questions"]


class OneSwitch(unittest.TestCase):
    def test_the_gear_sets_both(self):
        s = DemoSession(seed=7, agent=None, people=30)
        lid = lonely(s)
        ACTIONS["set_prefs"](s, {"slot": "A", "listing_id": lid, "close": True})
        self.assertEqual(prefs(s), (True, True))
        self.assertEqual((s.board.listing(lid).notify_close, s.board.listing(lid).notify_questions), (True, True))
        ACTIONS["set_prefs"](s, {"slot": "A", "listing_id": lid, "close": False})
        self.assertEqual(prefs(s), (False, False))

    def test_the_setting_starts_new_listings_with_both_on(self):
        s = DemoSession(seed=7, agent=None, people=30)
        s.verify("A", "Mia", born(30), "woman")
        ACTIONS["settings"](s, {"slot": "A", "settings": {"always_close": True}})
        self.assertEqual(s.phone_state("A")["settings"]["always_questions"], True)
        s.new_listing("A")
        self.assertEqual(prefs(s), (True, True))
        ACTIONS["settings"](s, {"slot": "A", "settings": {"always_close": False, "always_questions": True}})
        self.assertEqual(s.phone_state("A")["settings"]["always_questions"], False)  # never on its own
        s.new_listing("A")  # the untouched draft starts again from the settings
        self.assertEqual(prefs(s), (False, False))

    def test_the_broaden_yes_turns_on_both(self):
        s = DemoSession(seed=7, agent=None)
        lid = lonely(s)
        s.run_matchmaker()
        s.answer_followup("A", "broaden", {"yes": True}, lid)
        self.assertEqual(prefs(s), (True, True))

    def test_the_main_agent_has_one_setting_for_both(self):
        tool = next(t for t in main_agent.MAIN_TOOLS if t["name"] == "set_settings")
        self.assertNotIn("always_questions", tool["input_schema"]["properties"])
        s = DemoSession(seed=7, agent=None, people=30)
        s.verify("A", "Mia", born(30), "woman")
        s._main_set_settings("A", s.generation, {"always_close": True, "opportunities": None}, [], [], [], "")
        self.assertEqual((s.slots["A"].settings["always_close"], s.slots["A"].settings["always_questions"]),
                         (True, True))
        self.assertNotIn("always_questions", main_agent.context(s.phone_state("A")))

    def test_a_connected_ais_tools_set_both(self):
        self.assertNotIn("questions", connected.BY_NAME["set_listing_options"]["inputSchema"]["properties"])
        self.assertNotIn("always_questions", connected.BY_NAME["settings"]["inputSchema"]["properties"])
        from tests.mcp_helpers import Client, new_session
        from tests.test_connected import kiln
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        lid = a.data("save_listing", kiln())["listing"]["listing_id"]
        opts = a.data("set_listing_options", {"listing_id": lid, "close_matches": True})["listing"]["options"]
        self.assertEqual((opts["notify_close"], opts["notify_questions"]), (True, True))
        opts = a.data("set_listing_options", {"listing_id": lid, "close_matches": False})["listing"]["options"]
        self.assertEqual((opts["notify_close"], opts["notify_questions"]), (False, False))
        self.assertEqual(a.data("settings", {"always_close": True})["settings"]["always_questions"], True)

    def test_the_phone_has_one_switch_for_both(self):
        page = (WEB / "demo.html").read_text(encoding="utf-8")
        self.assertIn('popRow("Close matches", "People who almost fit, both ways"', page)
        self.assertIn('popRow("Always include close matches", "New listings start with them on"', page)
        self.assertNotIn('popRow("Questions"', page)
        self.assertNotIn("Always allow questions", page)

    def test_the_web_app_has_one_switch_for_both(self):
        """The web app (app.js): the gear's one "Close matches" and Settings' one "Always include close matches", each
        sending the one choice (the gear's `close`, the setting's both flags together), never a Questions switch."""
        page = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('row(ids.close, "Close matches", "People who almost fit, both ways"', page)
        self.assertIn('row("set-close", "Always include close matches", "New listings start with them on"', page)
        self.assertIn('act("set_prefs", { listing_id: el.dataset.lid, close: el.checked })', page)
        self.assertIn("always_close: el.checked, always_questions: el.checked", page)
        self.assertNotRegex(page, r'row\([^)]*"Questions"')
        self.assertNotIn("Always allow questions", page)


class MatchCardCopy(unittest.TestCase):
    def test_open_chat_close_match_and_no_hint(self):
        page = (WEB / "demo.html").read_text(encoding="utf-8")
        card = page[page.index("function introCard("):page.index("\n}\n", page.index("function introCard("))]
        self.assertIn(">Open chat</button>", card)
        self.assertNotIn("Open chat in Found", page)
        self.assertNotIn("You're only introduced if you both say yes.", card)
        self.assertNotIn("They haven't been told about you. If you say yes, they're asked too.", card)
        self.assertEqual(re.findall(r'text-ai"[^>]*>([^<]*)</p>', card), ["Close match"])

    def test_the_web_apps_card_says_close_match_and_no_hint(self):
        page = (WEB / "app.js").read_text(encoding="utf-8")
        card = page[page.index("function introCard("):page.index("\n}\n", page.index("function introCard("))]
        self.assertNotIn("Open chat in Found", page)
        self.assertNotIn("You're only introduced if you both say yes.", card)
        self.assertNotIn("They haven't been told about you. If you say yes, they're asked too.", card)
        self.assertEqual(re.findall(r'text-ai"[^>]*>([^<]*)</p>', card), ["Close match"])


if __name__ == "__main__":
    unittest.main()
