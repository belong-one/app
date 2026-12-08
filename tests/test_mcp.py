"""The MCP endpoint's protocol (mcp.py; SPEC §6.4; TRUST.md #107): both eras, version negotiation, the modern headers,
the bearer challenge, the media types, Origin, scopes and the account a call acts for. A stub tool table and token
check: no session, no network."""
from __future__ import annotations

import base64
import json
import unittest

from belong import mcp, oauth

ISSUER = "https://belong.test"
GRANT = {"id": "g" + "1" * 24, "account_id": "acct-1", "scopes": "account:read listings:read", "known": 0}


class StubTools(mcp.Tools):
    def __init__(self):
        self.table = [
            {"name": "account", "description": "d", "inputSchema": {"type": "object"}, "scope": "account:read"},
            {"name": "listings", "description": "d", "inputSchema": {"type": "object"}, "scope": "listings:read"},
            {"name": "send_message", "description": "d", "inputSchema": {"type": "object"}, "scope": "messages:send"},
            {"name": "card_only", "description": "d", "inputSchema": {"type": "object"}, "scope": "account:read",
             "_meta": {"ui": {"visibility": ["app"]}}},
        ]
        self.calls = []

    def call(self, account_id, grant, name, args):
        self.calls.append((account_id, name, args))
        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"tool": name}}


def post(message, headers=None, token="good", body=None, tools=None, origins=()):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    tools = tools or StubTools()
    data = body if body is not None else json.dumps(message).encode()
    status, extra, reply = mcp.handle({k: v for k, v in h.items() if v is not None}, data, ISSUER,
                                      lambda t: dict(GRANT) if t == "good" else None, tools, oauth.SCOPES, origins)
    return status, dict(extra), reply, tools


def modern(method, params=None, mid=1, **headers):
    message = {"jsonrpc": "2.0", "id": mid, "method": method,
               "params": {**(params or {}), "_meta": {mcp.META_VERSION: mcp.VERSION}}}
    h = {"MCP-Protocol-Version": mcp.VERSION, "Mcp-Method": method}
    if method == "tools/call":
        h["Mcp-Name"] = (params or {}).get("name")
    h.update(headers)
    return message, h


class LegacyEra(unittest.TestCase):
    def test_initialize_negotiates_a_version_and_mints_no_session(self):
        for asked, got in (("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-03-26"), ("2024-01-01", "2025-11-25")):
            status, extra, reply, _ = post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                            "params": {"protocolVersion": asked}})
            self.assertEqual((status, reply["result"]["protocolVersion"]), (200, got))
            self.assertNotIn("Mcp-Session-Id", extra)
            self.assertEqual(reply["result"]["serverInfo"]["name"], "belong")
            self.assertIn("Matches and messages reset whenever Belong's server restarts; accounts and listings stay.",
                          reply["result"]["instructions"])

    def test_notifications_get_202_and_ping_an_empty_result(self):
        status, _, reply, _ = post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((status, reply), (202, None))
        self.assertEqual(post({"jsonrpc": "2.0", "id": 3, "method": "ping"})[2]["result"], {})

    def test_an_unknown_version_header_is_refused(self):
        status, _, reply, _ = post({"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                   headers={"MCP-Protocol-Version": "2099-01-01"})
        self.assertEqual((status, reply["error"]["code"]), (400, mcp.UNSUPPORTED_VERSION))
        self.assertEqual(post({"jsonrpc": "2.0", "id": 1, "method": "ping"},
                              headers={"MCP-Protocol-Version": "2025-06-18"})[0], 200)

    def test_unknown_methods(self):
        status, _, reply, _ = post({"jsonrpc": "2.0", "id": 1, "method": "sampling/createMessage"})
        self.assertEqual((status, reply["error"]["code"]), (200, -32601))


class ModernEra(unittest.TestCase):
    def test_discover_needs_no_token_and_says_what_is_supported(self):
        message, h = modern("server/discover")
        status, _, reply, _ = post(message, h, token=None)
        self.assertEqual(status, 200)
        self.assertEqual(reply["result"]["supportedVersions"][0], mcp.VERSION)
        self.assertEqual(set(reply["result"]) >= {"capabilities", "serverInfo", "instructions"}, True)

    def test_headers_must_match_the_body(self):
        message, h = modern("tools/call", {"name": "account", "arguments": {}})
        self.assertEqual(post(message, h)[0], 200)
        for change in ({"Mcp-Name": "listings"}, {"Mcp-Method": "tools/list"}, {"Mcp-Name": None},
                       {"MCP-Protocol-Version": None}):
            status, _, reply, tools = post(message, {**h, **change})
            self.assertEqual((status, reply["error"]["code"]), (400, mcp.HEADER_MISMATCH), change)
            self.assertEqual(tools.calls, [])
        no_meta = {**message, "params": {"name": "account", "arguments": {}}}
        self.assertEqual(post(no_meta, h)[2]["error"]["code"], mcp.HEADER_MISMATCH)

    def test_a_base64_header_is_read_strictly(self):
        message, h = modern("tools/call", {"name": "account", "arguments": {}})
        encoded = "=?base64?" + base64.b64encode(b"account").decode() + "?="
        self.assertEqual(post(message, {**h, "Mcp-Name": encoded})[0], 200)
        self.assertEqual(post(message, {**h, "Mcp-Name": "=?base64?!!!?="})[0], 400)

    def test_another_version_is_minus_32022_with_the_supported_ones(self):
        message, h = modern("tools/list")
        message["params"]["_meta"][mcp.META_VERSION] = "2030-01-01"
        status, _, reply, _ = post(message, {**h, "MCP-Protocol-Version": "2030-01-01"})
        self.assertEqual((status, reply["error"]["code"]), (400, mcp.UNSUPPORTED_VERSION))
        self.assertEqual(reply["error"]["data"], {"supported": list(mcp.SUPPORTED), "requested": "2030-01-01"})

    def test_unknown_methods_are_404(self):
        message, h = modern("tasks/list")
        self.assertEqual(post(message, h)[:1], (404,))


class Transport(unittest.TestCase):
    def test_the_challenge_without_a_token_and_with_a_bad_one(self):
        status, extra, _, _ = post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)
        self.assertEqual(status, 401)
        self.assertIn(f'resource_metadata="{ISSUER}/.well-known/oauth-protected-resource/mcp"',
                      extra["WWW-Authenticate"])
        self.assertNotIn("invalid_token", extra["WWW-Authenticate"])
        status, extra, _, _ = post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token="bad")
        self.assertEqual(status, 401)
        self.assertIn('error="invalid_token"', extra["WWW-Authenticate"])

    def test_media_types_size_of_messages_and_batches(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(post(ping, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(post(ping, {"Content-Type": "application/json; charset=utf-8"})[0], 200)
        self.assertEqual(post(ping, {"Accept": "text/html"})[0], 406)
        self.assertEqual(post(ping, {"Accept": None})[0], 200)
        self.assertEqual(post(ping, {"Accept": "*/*"})[0], 200)
        status, _, reply, _ = post(None, body=b"{nope")
        self.assertEqual((status, reply["error"]["code"]), (400, -32700))
        status, _, reply, _ = post([ping, ping])
        self.assertEqual((status, reply["error"]["code"]), (400, -32600))
        self.assertEqual(post({"jsonrpc": "2.0", "id": 1, "result": {}})[0], 400)

    def test_origin_must_be_this_servers_own(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(post(ping, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(post(ping, {"Origin": ISSUER})[0], 200)
        self.assertEqual(post(ping, {"Origin": "http://localhost:6274"}, origins=("http://localhost:6274",))[0], 200)

    def test_tools_are_listed_and_called_only_within_the_connections_scopes(self):
        status, _, reply, _ = post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual([t["name"] for t in reply["result"]["tools"]], ["account", "listings", "card_only"])
        self.assertEqual(reply["result"]["tools"][2]["_meta"], {"ui": {"visibility": ["app"]}})  # the host hides it
        self.assertFalse(any("scope" in t for t in reply["result"]["tools"]))
        status, extra, reply, tools = post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": "send_message", "arguments": {}}})
        self.assertEqual(status, 403)
        self.assertIn('error="insufficient_scope"', extra["WWW-Authenticate"])
        self.assertIn('scope="account:read listings:read messages:send"', extra["WWW-Authenticate"])
        self.assertEqual(tools.calls, [])
        status, _, reply, _ = post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": "nope", "arguments": {}}})
        self.assertEqual(reply["error"]["code"], -32602)

    def test_the_account_is_the_tokens_never_the_requests(self):
        _, _, reply, tools = post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "account", "arguments": {}, "_meta": {"account": "acct-2"}}})
        self.assertEqual(tools.calls, [("acct-1", "account", {})])
        self.assertEqual(reply["result"]["structuredContent"], {"tool": "account"})

    def test_the_audit_hook_gets_the_tokens_account(self):
        seen = []
        h = {"Content-Type": "application/json", "Authorization": "Bearer good"}
        mcp.handle(h, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": "account", "arguments": {}}}).encode(), ISSUER,
                   lambda t: dict(GRANT), StubTools(), oauth.SCOPES, audit=lambda *a: seen.append(a[:2]))
        self.assertEqual(seen, [("acct-1", "account")])


if __name__ == "__main__":
    unittest.main()
