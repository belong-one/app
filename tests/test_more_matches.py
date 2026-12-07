"""More matches (SPEC §6.1): a live listing gets APPROACH_LIMIT introductions a day, best fit first, and its person can ask
for another APPROACH_LIMIT over the next 24 hours (DemoSession.more_matches, Warden.more_introductions). The phone offers
it only from what it already shows (phone_state's more_matches), and every front end asks through the same method: the
web app's "More matches" (actions.ACTIONS, APP_PHONE_ACTIONS), the person's own AI's more_matches tool (connected.py)
and the main agent's more_matches tool (main_agent.MAIN_TOOLS). Stub agents and an in-process MCP client: no network."""
from __future__ import annotations

import unittest

from belong import actions, connected, main_agent
from belong.demo import APPROACH_LIMIT, DemoError, DemoSession
from tests.helpers import Node, born
from tests.test_connected import kiln
from tests.test_main_agent import MainStub
from tests.mcp_helpers import Client, new_session
from tests.test_opportunities import THEY_ARE, live, seed


def busy_listing(agent=None, others=12):
    """A live listing with more people who fit it than one day's introductions."""
    s = DemoSession(seed=7, agent=agent)
    s.run_inline = True
    s.verify("A", "Ines", born(34), "woman")
    seed(s, others, "x", seeking=THEY_ARE)
    return s, live(s, seeking=THEY_ARE, profile=False)


def mine(s, lid, slot="A"):
    return next(l for l in s.phone_state(slot)["listings"] if l["id"] == lid)


def match_until(s, lid, n):
    for _ in range(10):
        if len(mine(s, lid)["intros"]) >= n:
            return
        s.clock.advance(hours=1)
        s.run_matchmaker(quiet=True)


class TheOffer(unittest.TestCase):
    def test_offered_only_once_the_phone_shows_a_days_worth_and_an_ask_adds_another(self):
        s, lid = busy_listing()
        s.run_matchmaker(quiet=True)
        below = mine(s, lid)
        self.assertLess(len(below["intros"]), APPROACH_LIMIT)
        self.assertFalse(below["more_matches"])
        match_until(s, lid, APPROACH_LIMIT)
        s.clock.advance(hours=1)
        s.run_matchmaker(quiet=True)
        at = mine(s, lid)
        self.assertEqual(len(at["intros"]), APPROACH_LIMIT)  # the day's limit holds
        self.assertTrue(at["more_matches"])
        self.assertEqual(s.warden.day_limit(lid), APPROACH_LIMIT)
        actions.ACTIONS["more_matches"](s, {"slot": "A", "listing_id": lid})
        self.assertEqual(s.warden.day_limit(lid), 2 * APPROACH_LIMIT)
        match_until(s, lid, APPROACH_LIMIT + 1)
        self.assertGreater(len(mine(s, lid)["intros"]), APPROACH_LIMIT)

    def test_a_draft_is_refused_and_never_offered(self):
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Ines", born(34), "woman")
        lid = s.new_listing("A")
        self.assertFalse(mine(s, lid)["more_matches"])
        with self.assertRaises(DemoError):
            s.more_matches("A", lid)
        self.assertEqual(s.warden.day_limit(lid), APPROACH_LIMIT)

    def test_the_web_app_may_ask(self):
        self.assertIn("more_matches", actions.APP_PHONE_ACTIONS)
        self.assertIs(actions.app_action("more_matches"), actions.ACTIONS["more_matches"])


class WebApp(Node, unittest.TestCase):
    """The listing's matches end in a quiet "More matches" only when Belong offers it; a tap asks through act()."""

    def test_the_button_shows_only_when_offered_and_is_never_coral(self):
        body = """
const esc = x => String(x), statusOf = l => l.status, shownIntros = l => l.intros, questionsOf = () => [],
  introCard = (l, i) => `<div>${i.intro_id}</div>`, broadenHtml = () => "";
const base = { id: "L1", status: "live", intros: [{ intro_id: "i1" }] };
console.log(JSON.stringify([matchesHtml({ ...base, more_matches: true }), matchesHtml({ ...base, more_matches: false })]));
"""
        on, off = self.run_js(["function matchesHtml"], body)
        self.assertIn('data-act="more-matches"', on)
        self.assertIn('data-lid="L1"', on)
        self.assertIn(">More matches</button>", on)
        self.assertIn('class="btn ghost sm"', on)
        self.assertNotIn("more-matches", off)

    def test_a_tap_asks_for_more_on_that_listing(self):
        body = """
const calls = [], toasts = [];
const act = async (name, body) => { calls.push([name, body]); return true; }, toast = t => toasts.push(t);
const CLICKS = { %s };
CLICKS["more-matches"]({ dataset: { lid: "L1" } }).then(() => console.log(JSON.stringify([calls, toasts])));
"""
        from tests.helpers import web_text
        text = web_text("app.js")
        start = text.index('  "more-matches":')
        handler = text[start:text.index("\n", start)].strip().rstrip(",")
        calls, toasts = self.run_js([], body % handler)
        self.assertEqual(calls, [["more_matches", {"listing_id": "L1"}]])
        self.assertEqual(len(toasts), 1)


class ConnectedAI(unittest.TestCase):
    """The person's own AI's more_matches tool runs the phone's own action, for its own listings only."""

    @classmethod
    def setUpClass(cls):
        cls.s = new_session(people=30)
        cls.a = Client(cls.s, "Odile", known=True)

    def test_the_tool_raises_the_listings_day_limit(self):
        tool = connected.BY_NAME["more_matches"]
        self.assertEqual(tool["inputSchema"]["required"], ["listing_id"])
        self.assertIn("more_matches", connected.TOOL_ACTIONS)
        self.assertIn(connected.ASK, tool["description"])
        self.assertIn(str(APPROACH_LIMIT), tool["description"])
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        self.assertTrue(self.a.data("start_matching", {"listing_id": lid})["listing"]["live"])
        with self.s.lock:
            self.assertEqual(self.s.warden.day_limit(lid), APPROACH_LIMIT)
        out = self.a.data("more_matches", {"listing_id": lid})
        self.assertEqual(out["listing"]["listing_id"], lid)
        self.assertTrue(out["listing"]["live"])
        with self.s.lock:
            self.assertEqual(self.s.warden.day_limit(lid), 2 * APPROACH_LIMIT)

    def test_a_draft_or_another_accounts_listing_is_refused(self):
        draft = self.a.data("save_listing", kiln(city="Braga"))["listing"]["listing_id"]
        out = self.a.call("more_matches", {"listing_id": draft})
        self.assertTrue(out["isError"])
        self.assertEqual(self.a.text(out), "Only a live listing can get more matches.")
        other = Client(self.s, "Pia", known=True)
        theirs = other.data("save_listing", kiln(city="Faro"))["listing"]["listing_id"]
        other.data("start_matching", {"listing_id": theirs})
        out = self.a.call("more_matches", {"listing_id": theirs})
        self.assertEqual((out["isError"], self.a.text(out)), (True, "No such listing."))
        with self.s.lock:
            self.assertEqual(self.s.warden.day_limit(theirs), APPROACH_LIMIT)


class MainAgent(unittest.TestCase):
    """The main agent asks through the same method, for the person's own live listing."""

    def test_the_main_agent_asks_for_more_on_their_listing(self):
        self.assertIn("more_matches", main_agent.TOOL_NAMES)
        stub = MainStub()
        s, lid = busy_listing(stub)
        stub.calls = [("more_matches", {"listing_id": lid})]
        s.main_message("A", "Can I get more matches for that listing?")
        self.assertTrue(stub.results[0][0])
        self.assertEqual(s.warden.day_limit(lid), 2 * APPROACH_LIMIT)

    def test_the_main_agent_is_refused_for_a_draft(self):
        stub = MainStub()
        s, _ = busy_listing(stub)
        draft = s.new_listing("A")
        stub.calls = [("more_matches", {"listing_id": draft})]
        s.main_message("A", "More matches on my new one please")
        self.assertFalse(stub.results[0][0])
        self.assertEqual(s.warden.day_limit(draft), APPROACH_LIMIT)


if __name__ == "__main__":
    unittest.main()
