"""The web server (belong/server.py): loopback only unless told otherwise, the demo's password (asked alone, at
/demo/login) on what is left of the demo (the trust page and the message channel, until they move), a bad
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


class Password(unittest.TestCase):
    """The hosted demo asks for its password alone (/demo/login), then a cookie proves it."""

    def setUp(self):
        server._failures.clear()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.env = mock.patch.dict(os.environ, {"BELONG_PASSWORD": "tide-42"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        server._failures.clear()

    def request(self, path, data=None, cookie=None):
        """(status, headers, body) without following redirects."""
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        req = urllib.request.Request(self.base + path, data=data, headers={"Cookie": cookie} if cookie else {})
        try:
            with urllib.request.build_opener(NoRedirect).open(req) as r:
                return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read().decode()

    def sign_in(self, password, next_path="/demo/trust"):
        return self.request("/demo/login", urllib.parse.urlencode({"password": password, "next": next_path}).encode())

    def test_no_password_set_means_open(self):
        with mock.patch.dict(os.environ, {"BELONG_PASSWORD": ""}):
            self.assertTrue(server._authorized(""))
            self.assertEqual(self.request("/api/state")[0], 200)

    def test_pages_send_you_to_sign_in_and_actions_are_refused(self):
        status, headers, _ = self.request("/demo/trust")
        self.assertEqual((status, headers["Location"]), (303, "/demo/login?next=/demo/trust"))
        # The retired demo's old page paths and its pages are unknown now: 404, password or not.
        for path in ("/trust", "/demo", "/demo/welcome", "/demo/inspector", "/api/demo"):
            self.assertEqual(self.request(path)[0], 404, path)
        for path in ("/api/state", "/api/trust/receipts"):
            self.assertEqual(self.request(path)[0], 401, path)
        self.assertEqual(self.request("/api/reset", b"{}")[0], 404)  # the presenter's tools are gone
        self.assertEqual(self.request("/api/probe/attacks", b"{}")[0], 401)
        self.assertEqual(self.request("/ds/tokens.css")[0], 200)  # the sign-in page's own styles
        status, headers, _ = self.request("/ds/logo/belong-icon.svg")  # the logo and its icon, on the sign-in page too
        self.assertEqual((status, headers["Content-Type"]), (200, "image/svg+xml"))
        self.assertEqual(self.request("/ds/logo/../tokens.css")[0], 404)

    def test_the_sign_in_page_asks_for_the_password_alone(self):
        status, _, page = self.request("/demo/login?next=/demo/trust")
        self.assertEqual(status, 200)
        self.assertIn('type="password"', page)
        self.assertNotIn("username", page.lower())
        self.assertIn('value="/demo/trust"', page)

    def test_the_right_password_sets_a_cookie_that_doesnt_contain_it(self):
        status, headers, _ = self.sign_in("tide-42", "/demo/trust")
        self.assertEqual((status, headers["Location"]), (303, "/demo/trust"))
        cookie = headers["Set-Cookie"]
        self.assertNotIn("tide-42", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        jar = cookie.split(";")[0]
        self.assertEqual(self.request("/api/state", cookie=jar)[0], 200)
        self.assertEqual(self.request("/demo/trust", cookie=jar)[0], 200)

    def test_a_wrong_password_or_cookie_gets_nothing(self):
        status, headers, page = self.sign_in("tide-4")
        self.assertEqual(status, 401)
        self.assertIsNone(headers["Set-Cookie"])
        self.assertIn("That password isn't right.", page)
        self.assertEqual(self.request("/api/state", cookie=f"{server.COOKIE}=tide-42")[0], 401)
        self.assertEqual(self.request("/api/state", cookie=f"{server.COOKIE}=")[0], 401)

    def test_never_sent_to_another_site_after_signing_in(self):
        # Nor to the account site: the demo's sign-in leads only to the demo's own paths, the trust page by default.
        for target in ("//evil.example", "https://evil.example", "/\\evil.example", "/", "/me/state", "/demox",
                       "/demo"):
            self.assertEqual(self.sign_in("tide-42", target)[1]["Location"], "/demo/trust", target)

    def test_the_icon_comes_without_the_cookie(self):
        # A phone fetches the home screen icon on its own, without the cookie.
        with urllib.request.urlopen(self.base + "/apple-touch-icon.png") as r:
            self.assertEqual((r.status, r.headers["Content-Type"]), (200, "image/png"))
            self.assertEqual(r.read()[:8], b"\x89PNG\r\n\x1a\n")
        html = (server.WEB / "login.html").read_text()
        self.assertIn('<link rel="apple-touch-icon" href="/apple-touch-icon.png">', html)

    def test_a_bad_length_is_refused_before_reading_and_probes_run_a_few_at_once(self):
        """Security review F05: a negative or garbled Content-Length gets 400 at once, never a read that waits; a
        probe past PROBE_SLOTS running gets 503."""
        import http.client
        cookie = self.sign_in("tide-42")[1]["Set-Cookie"].split(";")[0]
        port = self.httpd.server_address[1]
        app = DemoSession(people=0, real=True, verify=False, agent=None, store=AccountStore(":memory:"),
                          account_key=secrets.token_bytes(32))
        self.addCleanup(app.store.close)
        mock.patch.object(server, "APP", app).start()
        self.addCleanup(mock.patch.stopall)
        for path, headers in (("/auth/signin", {"Origin": f"http://127.0.0.1:{port}"}),
                              ("/me/do/agent", {"Sec-Fetch-Site": "same-origin"}),
                              ("/staff/api/numbers", {"Sec-Fetch-Site": "same-origin"}),
                              ("/api/channel/send", {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"})):
            for bad in ("-5", "abc", "1e3"):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.putrequest("POST", path)
                for k, v in headers.items():
                    c.putheader(k, v)
                c.putheader("Content-Length", bad)
                c.endheaders()
                # refused at once (the sign-in routes say 413, as for a body past their own cap), never a read that waits
                self.assertIn(c.getresponse().status, (400, 413) if path.startswith("/auth/") else (400,), (path, bad))
                c.close()
        taken = [server._PROBE_SLOTS.acquire(blocking=False) for _ in range(server.PROBE_SLOTS)]
        try:
            self.assertTrue(all(taken))
            self.assertEqual(self.request("/api/probe/attacks", b"{}", cookie)[0], 503)
        finally:
            for _ in taken:
                server._PROBE_SLOTS.release()

    def test_guessing_is_limited(self):
        for _ in range(server.LOGIN_LIMIT):
            self.sign_in("wrong")
        status, headers, page = self.sign_in("tide-42")  # even the right one waits out the minute
        self.assertEqual(status, 429)
        self.assertIsNone(headers["Set-Cookie"])


class StateRoutes(unittest.TestCase):
    """The trust page's read of which Matchmaker runs; the channel page's one phone, and never the whole demo."""

    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.env = mock.patch.dict(os.environ, {"BELONG_PASSWORD": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.httpd.shutdown()
        self.httpd.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_one_phone_only(self):
        status, body = self.get("/api/state?phone=A")
        self.assertEqual((status, list(body)), (200, ["phones"]))
        self.assertEqual(list(body["phones"]), ["A"])
        self.assertEqual(self.get("/api/state?phone=zzz")[0], 404)
        self.assertEqual(self.get("/api/state"), (200, {"phones": {}}))  # never every phone, never a presenter's view
        with self.assertRaises(urllib.error.HTTPError) as gone:  # the inspector's question is gone with it
            urllib.request.urlopen(self.base + "/api/demo")
        gone.exception.close()
        self.assertEqual(gone.exception.code, 404)

    def test_which_matchmaker_runs_for_the_trust_page(self):
        """Only whether the Matchmaker AI runs and which model: never what it was sent or answered."""
        status, body = self.get("/api/trust/matchmaker")
        self.assertEqual((status, body), (200, {"ai": True, "model": "", "embeddings": ""}))  # a stand-in judge
        with mock.patch.object(server.SESSION, "matchmaker_state",
                               lambda: {"ai": True, "model": "OpenAI gpt-5", "usage": {"prompt_tokens": 9},
                                        "last_run": {"pairs": 3}}):
            self.assertEqual(self.get("/api/trust/matchmaker")[1], {"ai": True, "model": "OpenAI gpt-5", "embeddings": ""})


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


    def test_hosted_never_starts_without_a_password(self):
        with mock.patch.object(server, "serve") as serve, \
                mock.patch.dict(os.environ, {"BELONG_REQUIRE_PASSWORD": "1", "BELONG_PASSWORD": ""}):
            self.assertEqual(main(["serve"]), 2)
            serve.assert_not_called()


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
