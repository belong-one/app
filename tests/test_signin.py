"""The test browser and server harness the account site's HTTP tests share: Browser (a cookie jar of its own) and
Served (a server whose account site, server.APP, is a fresh session of real accounts over a store in memory). Signing in
on the account site (Google only), its cookie, its hosts and logging out are in tests/test_account_site.py and
tests/test_account_http.py; that no passkey route answers, in tests/test_account_passkeys.py. No network beyond
loopback."""
from __future__ import annotations

import http.client
import json
import os
import secrets
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from belong import accounts, server
from belong.accounts import AccountStore
from belong.demo import DemoSession


class Browser:
    """One browser: its own cookie jar, sending what a page's fetch sends (Sec-Fetch-Site: same-origin)."""

    def __init__(self, port, host=None, headers=None):
        self.port, self.jar = port, {}
        self.host = host or f"127.0.0.1:{port}"
        self.headers = headers or {}
        self.set_cookies = []

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": self.host, "Content-Type": "application/json", **self.headers, **(headers or {})}
        if method == "POST":
            h.setdefault("Sec-Fetch-Site", "same-origin")
        if self.jar:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.jar.items())
        c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        self.set_cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
        for cookie in self.set_cookies:
            name, _, rest = cookie.partition("=")
            value = rest.split(";")[0]
            if "Max-Age=0" in cookie:
                self.jar.pop(name, None)
            else:
                self.jar[name] = value
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = raw.decode()
        self.last_headers = dict(r.getheaders())
        c.close()
        return r.status, data

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body or {}, **kw)


class Served(unittest.TestCase):
    """A server whose account site (server.APP) is a fresh session of real accounts over a store in memory."""

    def setUp(self):
        self.store = AccountStore(":memory:")
        self.key = secrets.token_bytes(32)
        self.session = DemoSession(seed=7, people=0, real=True, agent=None, store=self.store, account_key=self.key)
        self.session.run_inline = True
        self.patches = [mock.patch.object(server, "APP", self.session),
                        mock.patch.dict(os.environ, {"BELONG_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_HOSTED": "", "BELONG_REQUIRE_PASSWORD": ""}),
                        mock.patch.object(server, "LIMITS", accounts.Limits()),
                        mock.patch.object(server, "AI_LIMITS", accounts.Limits())]
        for p in self.patches:
            p.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in reversed(self.patches):
            p.stop()
        self.store.close()

    def browser(self, **kw):
        return Browser(self.port, **kw)


if __name__ == "__main__":
    unittest.main()
