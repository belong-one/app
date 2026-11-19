"""An in-process MCP client for the person's own AI (mcp.py, connected.py): a demo session with kept accounts in memory,
an account, a connection made through Belong's real authorization server (oauth.py: registration, authorize, Connect,
the code swapped for tokens), and calls through mcp.handle exactly as the server makes them. No network."""
from __future__ import annotations

import hashlib
import json
import secrets
import weakref
from urllib.parse import parse_qs, urlsplit

from belong import connected, jws, mcp, oauth
from belong.accounts import AccountStore
from belong.demo import DemoSession
from belong.server import ACTIONS

ISSUER = "https://belong.test"
CB = "https://agent.example/cb"


def facts(name: str = "Ada", gender: str = "woman") -> dict:
    return {"first_name": name, "age_band": "30-34", "gender": gender, "door": "sms", "verified": False,
            "plan": "free", "settings": {}, "front": "ai"}


def new_session(people: int = 300, seed: int = 7) -> DemoSession:
    store = AccountStore(":memory:")
    s = DemoSession(seed=seed, agent=None, people=people, matchmaker="rules", store=store,
                    account_key=secrets.token_bytes(32))
    weakref.finalize(s, store.close)
    # Agent work runs on its own thread, as on the server: the tools run the phone's actions with the session's lock
    # held, as the server does, and a simulated match's reply takes the lock itself.
    s.run_inline = False
    s.ai_audit = True
    s.plan_numbers["pow_bits"] = 8  # the admin panel's lowest: quick to solve in a test
    return s


class Client:
    """One account's AI, connected to a session: call(tool, args) as an MCP client would."""

    def __init__(self, s: DemoSession, name: str = "Ada", gender: str = "woman", scope: str = None,
                 known: bool = False, account: str = None, label: str = "Agent"):
        self.s = s
        self.limits, self.puzzles = connected.Limits(), connected.Puzzles()
        self.tick = None  # what the server runs at each tool call (server._match_if_due), when a test sets it
        self.account = account or s.store.create(facts(name, gender), s._real_now())
        with s.lock:
            self.slot = s.seat(self.account)
        cid = s.oauth.register({"redirect_uris": [CB], "client_name": label})["client_id"]
        v = secrets.token_urlsafe(48)
        params = {"client_id": cid, "redirect_uri": CB, "response_type": "code", "code_challenge_method": "S256",
                  "code_challenge": jws.b64url(hashlib.sha256(v.encode()).digest())}
        if scope:
            params["scope"] = scope
        key, cookie = s.oauth.authorize(params, ISSUER, secrets.token_hex(4))
        s.oauth.bind(key, cookie, self.account)
        with s.lock:
            url = s.ai_approve(key, cookie, self.account)
        code = parse_qs(urlsplit(url).query)["code"][0]
        form = {"grant_type": ["authorization_code"], "code": [code], "client_id": [cid], "code_verifier": [v]}
        tokens = s.ai_token(form, ISSUER)
        self.token, self.refresh = tokens["access_token"], tokens["refresh_token"]
        self.grant = s.oauth.check_access(self.token, ISSUER)
        if known:  # as if its company had signed every token request (oauth.known_grant): tests only
            s.store._write("UPDATE oauth_grants SET known=1 WHERE id=?", (self.grant["id"],))
            self.grant = s.oauth.check_access(self.token, ISSUER)

    def tools(self, issuer: str = ISSUER) -> connected.Tools:
        return connected.Tools(self.s, ACTIONS, issuer, limits=self.limits, puzzles=self.puzzles, tick=self.tick)

    def raw(self, method: str, params=None, era: str = "legacy", token=None, headers=None, mid=1, body=None,
            issuer: str = ISSUER) -> tuple:
        """(status, headers, reply) for one JSON-RPC message, as /mcp answers it."""
        message = {"jsonrpc": "2.0", "method": method, "params": dict(params or {})}
        if mid is not None:
            message["id"] = mid
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if token is not False:
            h["Authorization"] = "Bearer " + (token or self.token)
        if era == "modern":
            message["params"]["_meta"] = {mcp.META_VERSION: mcp.VERSION}
            h.update({"MCP-Protocol-Version": mcp.VERSION, "Mcp-Method": method})
            if method == "tools/call":
                h["Mcp-Name"] = message["params"].get("name")
        elif era not in ("legacy", None):
            h["MCP-Protocol-Version"] = era
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        data = body if body is not None else json.dumps(message).encode()
        return mcp.handle(h, data, issuer, lambda t: self.s.oauth.check_access(t, issuer), self.tools(issuer),
                          oauth.SCOPES, audit=self.s.ai_audit_call)

    def call(self, tool: str, args=None, era: str = "legacy") -> dict:
        """A tools/call's result (the tool's content, structuredContent and isError)."""
        status, _, reply = self.raw("tools/call", {"name": tool, "arguments": args or {}}, era=era)
        assert status == 200, (status, reply)
        assert "result" in reply, reply
        return reply["result"]

    def data(self, tool: str, args=None) -> dict:
        """A successful call's structuredContent."""
        out = self.call(tool, args)
        assert not out.get("isError"), out
        return out["structuredContent"]

    def text(self, out: dict) -> str:
        return " ".join(c["text"] for c in out["content"])

    def solve(self, out: dict) -> str:
        """The answer to a puzzle reply, as an AI that can run code sends it: challenge:counter."""
        puzzle = json.loads(out["content"][0]["text"])
        from belong.doors import zero_bits
        n = 0
        while zero_bits(hashlib.sha256(f"{puzzle['challenge']}:{n}".encode()).digest()) < puzzle["bits"]:
            n += 1
        return f"{puzzle['challenge']}:{n}"


def listing_args(intent: str, kind: str = "other", fields=(), details=(), exactness: float = 0.6) -> dict:
    """A full update_listing call (agent_llm.UPDATE_LISTING_TOOL)."""
    return {"kind": kind, "intent_text": intent, "exactness": exactness, "fields": list(fields),
            "details": list(details), "suggestions": [], "about_me": [], "singles_out": False}


def field(key: str, *values, visibility: str = "shown") -> dict:
    return {"key": key, "values": list(values), "visibility": visibility}
