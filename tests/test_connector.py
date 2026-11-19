"""The /connector demo (connector.html, connector_demo.py; SPEC §6.4; README, "Use Belong from your own AI"): a real
client of Belong's real connection. It registers, sends the person to Belong's own sign-in page, swaps the code for
tokens and calls /mcp with them, and draws matches with the real match card; only its replies are played
(/api/connector/think: a tool name and arguments, never a result). It stays behind the demo password, and the phone it
shows beside the chat is only this browser's own phone for the account its token stands for. Round trips on 127.0.0.1;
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
    def test_it_stays_behind_the_demo_password(self):
        with mock.patch.dict(os.environ, {"BELONG_PASSWORD": "secret-demo"}):
            b = self.page()
            for path in ("/connector", "/connector/callback"):
                self.assertEqual(b.get(path)[0], 303, path)
            for path in ("/api/connector/think", "/api/connector/phone"):
                self.assertEqual(b.post(path, {})[0], 401, path)

    def test_the_whole_flow_over_http(self):
        """As the page does it: register with the page's callback, Belong's page, the code swapped at /oauth/token,
        then /mcp with the token from this origin, and the side phone found for this browser alone."""
        redirect = f"http://localhost:{self.port}/connector/callback"
        b = self.page()
        self.assertEqual(b.get("/connector")[0], 200)
        self.assertEqual(b.get("/connector/callback?code=x&state=y")[0], 200)
        client_id = self.register(redirect)
        key, v = self.start(b, client_id, redirect=redirect, resource=f"http://localhost:{self.port}/mcp")
        self.sign_up(b, key)
        status, out = b.post("/oauth/flow/approve", {"request": key})
        self.assertEqual(status, 200, out)
        back = parse_qs(urlsplit(out["redirect"]).query)
        self.assertTrue(out["redirect"].startswith(redirect + "?"))
        self.assertEqual(back["iss"], [f"http://localhost:{self.port}"])
        status, tokens, _ = self.ai().request("POST", "/oauth/token", {
            "grant_type": "authorization_code", "code": back["code"][0], "client_id": client_id, "code_verifier": v,
            "redirect_uri": redirect, "resource": f"http://localhost:{self.port}/mcp"}, form=True)
        self.assertEqual(status, 200, tokens)
        status, out = b.post("/api/connector/phone", {"token": tokens["access_token"]})
        self.assertEqual(status, 200)
        self.assertIsNotNone(out["label"])
        stranger = self.page()
        self.assertEqual(stranger.post("/api/connector/phone", {"token": tokens["access_token"]})[1],
                         {"label": None})  # another browser holds no phone for it
        self.assertEqual(b.post("/api/connector/phone", {"token": "at_nope.x"})[1], {"label": None})
        origin = {"Origin": f"http://localhost:{self.port}"}
        status, listed, _ = self.ai(headers=origin).request(
            "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": connected.AI_CARD_URI}},
            headers={"Authorization": "Bearer " + tokens["access_token"], "Accept": "application/json"})
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["result"]["contents"][0]["uri"], connected.AI_CARD_URI)
        status, plan = b.post("/api/connector/think", {"text": "any matches?", "context": {}})
        self.assertEqual((status, plan), (200, {"tool": "matches", "arguments": {}}))

    def test_think_and_phone_are_never_for_a_single_phone_page(self):
        b = self.page()
        self.assertEqual(b.post("/api/connector/think?phone=A", {"text": "hi"})[0], 403)


class Gone(unittest.TestCase):
    def test_the_old_mockups_session_is_gone(self):
        from belong import server
        for name in ("_CHAT", "CHAT_ACTIONS", "chat_session", "chat_state"):
            self.assertFalse(hasattr(server, name), name)
        self.assertFalse((WEB / "chat.html").exists())
        self.assertEqual(server.FILES["/connector"][0].name, "connector.html")
        demo = (WEB / "demo.html").read_text()
        self.assertNotIn("/api/chat/", demo)
        self.assertNotIn("session=chat", demo)


if __name__ == "__main__":
    unittest.main()
