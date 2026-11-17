"""Try Belong's MCP server from this computer, the way a person's own AI would (SPEC §6.4; README, "Your own AI").

    python3 -m belong serve          # in one terminal
    python3 tools/mcp_try.py [--server http://localhost:8000]

It reads the discovery documents, registers by dynamic client registration with a sign-in address on 127.0.0.1,
opens Belong's own sign-in and consent page in your browser (sign up with a made-up number like +44 7700 900123; the
code shows on screen), catches the code on 127.0.0.1, swaps it for tokens (PKCE S256), then lists the tools, reads your
account and starts a listing: it is an AI Belong doesn't know, so the first try answers with a compute puzzle, which
this script solves and sends back. Standard library only; it talks only to the server you name (localhost by
default) and never stores a token.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def request(method: str, url: str, body=None, headers=None, form: bool = False):
    data = None
    h = dict(headers or {})
    if body is not None:
        data = urlencode(body).encode() if form else json.dumps(body).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")


def zero_bits(digest: bytes) -> int:
    n = 0
    for b in digest:
        if b == 0:
            n += 8
            continue
        return n + 8 - b.bit_length()
    return n


class Catch(BaseHTTPRequestHandler):
    """The sign-in address on 127.0.0.1: takes the code once and tells the browser it can close."""
    got: dict = {}

    def do_GET(self):
        Catch.got.update({k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()})
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Connected. You can close this tab and go back to the terminal.")

    def log_message(self, *args):
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mcp_try")
    ap.add_argument("--server", default="http://localhost:8000")
    args = ap.parse_args(argv)
    base = args.server.rstrip("/")

    status, meta = request("GET", base + "/.well-known/oauth-authorization-server")
    if status != 200:
        print(f"No authorization server at {base} ({status}). Is `python3 -m belong serve` running?")
        return 1
    _, resource = request("GET", base + "/.well-known/oauth-protected-resource/mcp")
    catcher = HTTPServer(("127.0.0.1", 0), Catch)
    redirect = f"http://127.0.0.1:{catcher.server_address[1]}/cb"
    threading.Thread(target=catcher.handle_request, daemon=True).start()
    status, client = request("POST", meta["registration_endpoint"], {"redirect_uris": [redirect],
                                                                     "client_name": "mcp_try"})
    if status != 201:
        print("Registration refused:", client)
        return 1
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(12)
    url = meta["authorization_endpoint"] + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "state": state,
        "code_challenge": b64url(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
        "resource": resource["resource"]})
    print("Opening Belong's sign-in page in your browser. If it doesn't open, visit:\n  " + url)
    webbrowser.open(url)
    for _ in range(600):
        if Catch.got:
            break
        threading.Event().wait(0.5)
    got = Catch.got
    if got.get("state") != state or "code" not in got:
        print("No code came back:", got or "timed out")
        return 1
    status, tokens = request("POST", meta["token_endpoint"], {
        "grant_type": "authorization_code", "code": got["code"], "client_id": client["client_id"],
        "code_verifier": verifier, "redirect_uri": redirect}, form=True)
    if status != 200:
        print("Token refused:", tokens)
        return 1
    auth = {"Authorization": "Bearer " + tokens["access_token"], "Accept": "application/json"}

    def rpc(method, params=None, mid=1):
        return request("POST", resource["resource"], {"jsonrpc": "2.0", "id": mid, "method": method,
                                                      "params": params or {}}, auth)

    _, init = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                 "clientInfo": {"name": "mcp_try", "version": "1"}})
    print("Server:", init["result"]["serverInfo"], "protocol", init["result"]["protocolVersion"])
    _, tools = rpc("tools/list")
    print("Tools:", ", ".join(t["name"] for t in tools["result"]["tools"]))
    _, account = rpc("tools/call", {"name": "account", "arguments": {}})
    print("Account:", json.dumps(account["result"].get("structuredContent"), ensure_ascii=False))
    listing = {"kind": "other", "intent_text": "Sharing a kiln for weekend firings.", "exactness": 0.5,
               "fields": [{"key": "city", "values": ["Porto"], "visibility": "shown"},
                          {"key": "country", "values": ["Portugal"], "visibility": "shown"},
                          {"key": "seeking", "values": ["a kiln share"], "visibility": "shown"},
                          {"key": "offering", "values": ["a kiln share"], "visibility": "shown"}],
               "details": [], "suggestions": [], "about_me": [], "singles_out": False}
    save = {"person_message": "I'd like to share a kiln for weekend firings.", "listing": listing}
    _, out = rpc("tools/call", {"name": "save_listing", "arguments": save})
    result = out["result"]
    if result.get("isError") and result["content"][0]["text"].startswith("{"):
        puzzle = json.loads(result["content"][0]["text"])
        print(f"A compute puzzle first ({puzzle['bits']} bits); solving it here.")
        n = 0
        while zero_bits(hashlib.sha256(f"{puzzle['challenge']}:{n}".encode()).digest()) < puzzle["bits"]:
            n += 1
        _, out = rpc("tools/call", {"name": "save_listing",
                                    "arguments": {**save, "puzzle": f"{puzzle['challenge']}:{n}"}})
        result = out["result"]
    if result.get("isError"):
        print("Not saved:", " ".join(c["text"] for c in result["content"]))
        return 1
    print("Listing saved:", result["structuredContent"]["listing"]["listing_id"],
          "(see it on your phone, or start matching with start_matching)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
