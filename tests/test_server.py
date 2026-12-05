"""The web server (belong/server.py): loopback only unless told otherwise, the retired demo's paths unknown, a bad
Content-Length refused before any read on every route, and the real accounts' Matchmaker running on the ticker's beat
only when something changed (or once a minute anyway)."""
from __future__ import annotations

import json
import os
import secrets
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

from belong import server
from belong.__main__ import main
from belong.accounts import AccountStore
from belong.demo import DemoSession


class Routes(unittest.TestCase):
    """What is left after the demo: the account site alone. The demo's pages, its password, the trust page and the
    message channel are gone, so their paths answer 404 as unknown ones do."""

    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def request(self, path, data=None):
        """(status, headers, body) without following redirects."""
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        req = urllib.request.Request(self.base + path, data=data,
                                     headers={"Sec-Fetch-Site": "same-origin"} if data is not None else {})
        try:
            with urllib.request.build_opener(NoRedirect).open(req) as r:
                return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read().decode()

    def test_the_retired_demo_is_unknown(self):
        for path in ("/trust", "/demo", "/demo/welcome", "/demo/inspector", "/api/demo", "/demo/trust",
                     "/demo/trust/TRUST.md", "/api/trust/receipts", "/api/trust/attestation", "/demo/login",
                     "/demo/channel", "/demo/nav.js", "/api/state", "/api/state?phone=A", "/api/channel",
                     "/api/channel?address=ren@example.com", "/login"):
            status, headers, _ = self.request(path)
            self.assertEqual(status, 404, path)
            self.assertIsNone(headers["Set-Cookie"], path)
        for path in ("/demo/login", "/api/reset", "/api/probe/attacks", "/api/channel/send", "/api/channel/signup",
                     "/api/channel_address", "/api/username/check"):
            self.assertEqual(self.request(path, b"{}")[0], 404, path)
        self.assertFalse(hasattr(server, "COOKIE"))  # no demo password, so no cookie for it
        self.assertFalse(hasattr(server, "SESSION"))  # and no session but the account site's
        self.assertEqual(self.request("/ds/tokens.css")[0], 200)  # the design system's files are still served
        status, headers, _ = self.request("/ds/logo/belong-icon.svg")
        self.assertEqual((status, headers["Content-Type"]), (200, "image/svg+xml"))
        self.assertEqual(self.request("/ds/logo/../tokens.css")[0], 404)

    def test_the_icon_comes_without_a_cookie(self):
        # A phone fetches the home screen icon on its own, without any cookie.
        with urllib.request.urlopen(self.base + "/apple-touch-icon.png") as r:
            self.assertEqual((r.status, r.headers["Content-Type"]), (200, "image/png"))
            self.assertEqual(r.read()[:8], b"\x89PNG\r\n\x1a\n")

    def test_a_bad_length_is_refused_before_reading(self):
        """Security review F05: a negative or garbled Content-Length gets 400 at once, never a read that waits."""
        import http.client
        port = self.httpd.server_address[1]
        app = DemoSession(people=0, real=True, verify=False, agent=None, store=AccountStore(":memory:"),
                          account_key=secrets.token_bytes(32))
        self.addCleanup(app.store.close)
        mock.patch.object(server, "APP", app).start()
        self.addCleanup(mock.patch.stopall)
        for path, headers in (("/auth/signin", {"Origin": f"http://127.0.0.1:{port}"}),
                              ("/me/do/agent", {"Sec-Fetch-Site": "same-origin"}),
                              ("/staff/api/numbers", {"Sec-Fetch-Site": "same-origin"}),
                              ("/api/channel/send", {"Sec-Fetch-Site": "same-origin"})):
            for bad in ("-5", "abc", "1e3"):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.putrequest("POST", path)
                for k, v in headers.items():
                    c.putheader(k, v)
                c.putheader("Content-Length", bad)
                c.endheaders()
                # refused at once (the sign-in routes say 413, as for a body past their own cap; an unknown path 404,
                # its body never read), never a read that waits
                expected = (400, 413) if path.startswith("/auth/") else (404,) if path.startswith("/api/") else (400,)
                self.assertIn(c.getresponse().status, expected, (path, bad))
                c.close()


@mock.patch("belong.__main__.load_dotenv", lambda: None)  # never read the real .env in tests
class Listening(unittest.TestCase):
    def test_loopback_unless_told_otherwise(self):
        with mock.patch.object(server, "serve") as serve, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BELONG_HOST", None)
            os.environ.pop("PORT", None)
            main(["serve"])
            serve.assert_called_once_with(8000, "127.0.0.1")
        with mock.patch.object(server, "serve") as serve, \
                mock.patch.dict(os.environ, {"BELONG_HOST": "0.0.0.0", "PORT": "8080"}):
            main(["serve"])
            serve.assert_called_once_with(8080, "0.0.0.0")


class MatchingOnTheBeat(unittest.TestCase):
    """Real accounts' Matchmaker runs on the ticker's beat (_beat, through _due), only when something changed or its
    last run sent something, never more often than MATCH_EVERY, and once a minute anyway (IDLE_EVERY)."""

    def setUp(self):
        self.s = DemoSession(seed=7, agent=None, people=40)
        self.more = False
        self.begun = 0

        def begin(quiet=False):
            self.begun += 1
            return SimpleNamespace(off=False)
        for name, fn in (("match_begin", begin), ("match_compute", lambda run: None),
                         ("match_apply", lambda run: self.more), ("matching_busy", lambda: False),
                         ("match_abandon", lambda run: None)):
            mock.patch.object(self.s, name, fn).start()
        self.clock = mock.patch.object(server.time, "monotonic", return_value=1000.0).start()
        self.addCleanup(mock.patch.stopall)
        server._last_match.pop(id(self.s), None)
        self.addCleanup(server._last_match.pop, id(self.s), None)

    def beat(self, at):
        self.clock.return_value = 1000.0 + at
        server._beat(self.s)
        return self.begun

    def test_the_first_beat_runs_it(self):
        self.assertEqual(self.beat(0), 1)

    def test_nothing_changed_means_it_waits(self):
        self.beat(0)
        self.assertEqual(self.beat(server.MATCH_EVERY), 1)
        self.assertEqual(self.beat(server.IDLE_EVERY - 1), 1)
        self.assertEqual(self.beat(server.IDLE_EVERY), 2)  # once a minute anyway

    def test_a_change_starts_it_again_but_not_more_than_every_few_seconds(self):
        self.beat(0)
        self.s.changes += 1
        self.assertEqual(self.beat(1), 1)
        self.assertEqual(self.beat(server.MATCH_EVERY), 2)
        self.s.board.changes += 1  # a listing updated (e.g. by the agent, off the request)
        self.assertEqual(self.beat(2 * server.MATCH_EVERY), 3)

    def test_after_sending_something_it_looks_again(self):
        self.more = True  # there may be more people waiting
        self.beat(0)
        self.more = False
        self.assertEqual(self.beat(server.MATCH_EVERY), 2)
        self.assertEqual(self.beat(2 * server.MATCH_EVERY), 2)


if __name__ == "__main__":
    unittest.main()
