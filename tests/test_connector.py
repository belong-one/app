"""The /connector demo (connector.html, connector_demo.py; SPEC §6.4; README, "Use Belong from your own AI"): a real
client of Belong's real connection. It registers, sends the person to Belong's own sign-in page, swaps the code for
tokens and calls /mcp with them, and draws matches with the real match card; only its replies are played
(/api/connector/think: a tool name and arguments, never a result). It is off on the server while the account site's
OAuth opens real accounts (TRUST.md #127); its played replies are still tested here. Round trips on 127.0.0.1;
no network beyond this computer."""
from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from belong import connected, connector_demo
from tests.mcp_helpers import Client, new_session
from tests.test_connect_server import Flow

WEB = Path(__file__).resolve().parent.parent / "belong" / "web"
PAGE = (WEB / "connector.html").read_text()
CALLBACK = (WEB / "connector-callback.html").read_text()


class PlayedAI(unittest.TestCase):
    def test_a_message_becomes_one_tool_call_never_a_result(self):
        self.assertEqual(connector_demo.think("yes", {"pending": "i1"}),
                         {"tool": "answer", "arguments": {"match_id": "i1", "answer": "yes"}})
        self.assertEqual(connector_demo.think("not now", {"pending": "i1"})["arguments"]["answer"], "no")
        self.assertEqual(connector_demo.think("start", {"listing_id": "L1"}),
                         {"tool": "start_matching", "arguments": {"listing_id": "L1"}})
        self.assertEqual(connector_demo.think("any matches?", {})["tool"], "matches")
        self.assertEqual(connector_demo.think("show my listings", {})["tool"], "listings")
        self.assertIn("say", connector_demo.think("", {}))
        self.assertNotIn("answer", json.dumps(connector_demo.think("yes", {})))  # no match waiting: not an answer

    def test_a_listing_is_drafted_by_belongs_own_agent_and_saves_through_the_tools(self):
        s = new_session(people=60)
        with s.lock:
            words = connector_demo.words(s)
        plan = connector_demo.think("I want a date in Porto, a man 30 to 40", {}, words)
        self.assertEqual(plan["tool"], "save_listing")
        self.assertTrue(plan["keep"])
        listing = plan["arguments"]["listing"]
        self.assertEqual(listing["kind"], "dating")
        self.assertNotIn("first_name", json.dumps(listing["fields"]))  # account facts come from Belong
        c = Client(s, "Ada", known=True)
        saved = c.data("save_listing", plan["arguments"])["listing"]
        again = connector_demo.think("and they should like hiking", {"listing_id": saved["listing_id"],
                                                                     "said": [plan["arguments"]["person_message"]]},
                                     words)
        self.assertEqual(again["arguments"]["listing_id"], saved["listing_id"])  # the same listing, in context
        self.assertIn("Porto", again["arguments"]["person_message"])

    def test_an_unclear_request_is_asked_about_and_kept(self):
        plan = connector_demo.think("hello there", {}, None)
        self.assertEqual(set(plan), {"say", "keep"})

    def test_a_model_agent_drafts_when_one_is_configured(self):
        class Model:
            def respond(self, conversation, text, first_name, band, current, in_use=None):
                self.text = text
                return "Saved.", {"kind": "dating", "intent_text": "A date.", "exactness": 0.6,
                                  "fields": [{"key": "city", "value": "Porto", "visibility": "shown"}]}
        m = Model()
        plan = connector_demo.think("A date in Porto", {"said": ["Hi"]}, None, m)
        self.assertEqual(m.text, "Hi\nA date in Porto")
        self.assertEqual(plan["arguments"]["listing"]["fields"], [{"key": "city", "values": ["Porto"],
                                                                   "visibility": "shown"}])


class Page(unittest.TestCase):
    """The page itself: the real connection only, its tokens in memory, the card in a sandbox."""

    def test_it_is_a_real_oauth_and_mcp_client(self):
        for part in ('fetch("/oauth/register"', '"/oauth/authorize?"', 'code_challenge_method: "S256"',
                     'fetch("/oauth/token"', 'grant_type: "refresh_token"', 'fetch("/oauth/revoke"', 'fetch("/mcp"',
                     '"MCP-Protocol-Version": VERSION', '"Mcp-Method": method', 'headers["Mcp-Name"] = named',
                     "resource: MCP", 'data.iss !== ORIGIN', "data.state !== s.state"):
            self.assertIn(part, PAGE)
        self.assertNotIn("localStorage", PAGE)  # tokens live in the page's memory only
        self.assertNotIn("sessionStorage.setItem(\"belong-connector-token", PAGE)
        self.assertIn('frame.setAttribute("sandbox", "allow-scripts")', PAGE)  # never allow-same-origin
        self.assertNotIn("allow-same-origin", PAGE)
        self.assertIn('seenBy.includes("app")', PAGE)  # the card may call only the tools marked for it

    def test_the_callback_hands_back_only_to_this_origin(self):
        self.assertIn("window.opener.postMessage(out, location.origin)", CALLBACK)
        self.assertIn('history.replaceState(null, "", location.pathname)', CALLBACK)  # the code leaves the address
        self.assertNotIn('"*"', CALLBACK)

    def test_its_text_is_short(self):
        shown = re.sub(r"<script>.*?</script>|<style>.*?</style>", "", PAGE, flags=re.S)
        words = re.sub(r"<[^>]+>", " ", shown.split("<body>")[1]).split()
        self.assertLessEqual(len(words), 12, words)  # a heading, the composer and one button


class Served(Flow):
    def test_it_is_off_on_the_server(self):
        """The connector demo played an AI connecting through Belong's OAuth, and that OAuth now opens real accounts on
        the account site, so the demo is never pointed at it: every path of it answers as an unknown one, with or
        without the demo's password (TRUST.md #127). Its page and the played replies stay in the repository."""
        for password in ("", "secret-demo"):
            with mock.patch.dict(os.environ, {"BELONG_PASSWORD": password}):
                b = self.page()
                for path in ("/connector", "/chat", "/connector/callback", "/demo/connector"):
                    self.assertEqual(b.get(path)[0], 404, path)
                for path in ("/api/connector/think", "/api/connector/phone"):
                    self.assertEqual(b.post(path, {})[0], 404, path)


class Gone(unittest.TestCase):
    def test_the_old_mockups_session_is_gone(self):
        from belong import server
        for name in ("_CHAT", "CHAT_ACTIONS", "chat_session", "chat_state"):
            self.assertFalse(hasattr(server, name), name)
        self.assertFalse((WEB / "chat.html").exists())
        self.assertNotIn("/connector", server.FILES)
        for page in sorted(WEB.glob("*.html")) + sorted(WEB.glob("*.js")):
            self.assertNotIn("/api/chat/", page.read_text(), page.name)
            self.assertNotIn("session=chat", page.read_text(), page.name)


if __name__ == "__main__":
    unittest.main()
