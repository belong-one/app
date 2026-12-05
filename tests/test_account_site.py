"""The account site (app.belong.one; server.py's product routes; TRUST.md #124, #126, #127, #129, #130): signing up and in
from the website's page and the app itself, the account page and its changes, which paths are the product's and which
the demo's (behind the demo password), the website's exact origin for its fetches, and that no product route ever
touches the demo's session. Round trips on 127.0.0.1; no network beyond this computer."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from belong import accounts, doors, leaks, server, signin
from belong.accounts import AccountStore
from belong.demo import DemoSession
from tests.test_signin import Browser
from tests.helpers import born

SITE = "http://localhost:8100"
PASSWORD = "harbour lights 42"


def solve(p: dict) -> dict:
    n = 0
    while doors.zero_bits(hashlib.sha256(f"{p['challenge']}:{n}".encode()).digest()) < p["bits"]:
        n += 1
    return {"challenge": p["challenge"], "counter": str(n)}


class Site(unittest.TestCase):
    """A server whose account site runs on a fresh session of real accounts (text messages off)."""

    def setUp(self):
        self.store = AccountStore(":memory:")
        self.app = DemoSession(seed=7, people=0, real=True, verify=False, store=self.store,
                               account_key=secrets.token_bytes(32))
        self.app.run_inline = True
        self.app.plan_numbers["pow_bits"] = 8
        self.patches = [mock.patch.object(server, "APP", self.app),
                        mock.patch.object(server, "SIGNIN_POW", doors.ProofOfWork(secrets.token_bytes(32),
                                                                                  {"pow_bits": 4, "pow_minutes": 10})),
                        mock.patch.object(server, "SIGNIN_LIMITS", signin.SigninLimits()),
                        mock.patch.object(server, "LIMITS", accounts.Limits()),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": "", "BELONG_HOSTS": "", "BELONG_DEMO_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_REQUIRE_PASSWORD": "",
                                                     "BELONG_SITE_ORIGIN": ""})]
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

    def site(self):
        """A browser on the website, fetching the app's routes (same site, its own origin)."""
        return Browser(self.port, host=f"localhost:{self.port}", headers={"Origin": SITE, "Sec-Fetch-Site": "same-site"})

    def page(self, jar=None):
        """The same browser on the app's own pages."""
        b = Browser(self.port, host=f"localhost:{self.port}")
        b.jar = dict(jar or {})
        return b

    def sign_up(self, b=None, email="ada@example.org", name="Ada", username=None, password=PASSWORD):
        b = b or self.site()
        status, out = b.post("/auth/puzzle", {"for": "signup"})
        self.assertEqual(status, 200, out)
        body = {"email": email, "password": password, "password_again": password, "name": name, "birthday": born(31),
                "gender": "woman", "username": username, "proof": solve(out["puzzle"])}
        return b, *b.post("/auth/signup", body)

    def sign_in(self, b=None, email="ada@example.org", password=PASSWORD):
        b = b or self.site()
        status, out = b.post("/auth/puzzle", {})
        return b, *b.post("/auth/signin", {"email": email, "password": password, "proof": solve(out["puzzle"])})


class SigningUpAndIn(Site):
    def test_the_websites_menu_learns_signed_in_and_staff_and_logs_this_browser_out(self):
        b, status, _ = self.sign_up(username="ada_menu")
        me = b.get("/auth/whoami")[1]
        self.assertEqual((me["signed_in"], me["staff"]), (True, False))
        self.assertTrue(self.store.set_staff("ada_menu", True))
        self.assertTrue(b.get("/auth/whoami")[1]["staff"])
        other = self.site()  # another browser, not signed in: never staff
        theirs = other.get("/auth/whoami")[1]
        self.assertEqual((theirs["signed_in"], theirs["staff"]), (False, False))
        evil = Browser(self.port, host=f"localhost:{self.port}",
                       headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        evil.jar = dict(b.jar)
        self.assertEqual(evil.post("/auth/logout", {})[0], 403)  # another site can't log them out
        self.assertTrue(b.get("/auth/whoami")[1]["signed_in"])
        self.assertEqual(b.post("/auth/logout", {}), (200, {"signed_in": False}))
        me = b.get("/auth/whoami")[1]
        self.assertEqual((me["signed_in"], me["staff"]), (False, False))
        self.assertEqual(self.page(b.jar).get("/me/state")[0], 401)
        self.assertEqual(b.post("/auth/logout", {}), (200, {"signed_in": False}))  # signed out already: nothing to do
        self.assertEqual(self.store.count(), 1)  # the account stays

    def test_sign_up_then_sign_in_and_the_cookie(self):
        b, status, out = self.sign_up()
        self.assertEqual((status, out), (200, {"next": "/"}))
        cookie = next(c for c in b.set_cookies if c.startswith("belong_id="))
        for flag in ("HttpOnly", "SameSite=Lax", "Path=/"):
            self.assertIn(flag, cookie)
        self.assertNotIn("Domain=", cookie)
        self.assertTrue(b.get("/auth/whoami")[1]["signed_in"])
        _, status, out = self.sign_in()
        self.assertEqual((status, out), (200, {"next": "/"}))
        _, status, out = self.sign_in(email="ADA@Example.org ")  # case and spaces don't matter
        self.assertEqual(status, 200)
        row = self.store._db.execute("SELECT password_hash, login_email, login_key FROM accounts").fetchone()
        self.assertTrue(row[0].startswith("scrypt$15$8$1$"))
        self.assertEqual(row[1], "ada@example.org")
        self.assertNotIn(PASSWORD, "\n".join(self.store._db.iterdump()))

    def test_the_same_answer_for_any_email(self):
        self.sign_up()
        with self.store._lock:
            google_only = self.store.create({"first_name": "Bea", "age_band": "30-34", "gender": "woman",
                                             "door": "proof_of_work", "verified": False, "plan": "free",
                                             "settings": {}, "front": "app"}, self.app._real_now())
        self.store.set_login(google_only, "bea@example.org", signin.login_key(self.app._account_key, "bea@example.org"))
        self.store.set_google(google_only, "g" * 64)
        answers = [self.sign_in(email=e, password=p)[1:] for e, p in
                   (("nobody@example.org", PASSWORD), ("ada@example.org", "wrong guess here"),
                    ("bea@example.org", PASSWORD))]
        self.assertEqual(answers, [(401, {"error": signin.MISMATCH})] * 3)

    def test_the_puzzle_comes_first_and_tries_are_capped(self):
        self.sign_up()
        b = self.site()
        status, out = b.post("/auth/signin", {"email": "ada@example.org", "password": PASSWORD})
        self.assertEqual((status, out["error"]), (400, "Confirm you're a person first."))
        status, out = b.post("/auth/signup", {"email": "ada@example.org", "password": PASSWORD,
                                              "password_again": PASSWORD, "name": "X", "birthday": born(30), "gender": "man"})
        self.assertEqual(status, 400)  # nothing about the address is said without a solved puzzle
        self.assertNotEqual(out["error"], signin.EMAIL_TAKEN)
        for _ in range(signin.SigninLimits.PER_PAIR):
            self.sign_in(b, password="wrong guess here")
        self.assertEqual(self.sign_in(b)[1:], (429, {"error": signin.PAUSED}))  # even the right one, from here
        self.assertEqual(self.sign_in(self.site())[1], 429)  # the same connection (127.0.0.1) for every browser here
        _, status, out = self.sign_up(email="ada@example.org", name="Eve")
        self.assertEqual((status, out["error"]), (400, signin.EMAIL_TAKEN))

    def test_the_rules_for_a_new_account(self):
        _, status, out = self.sign_up(password="password123")
        self.assertEqual((status, out["error"]), (400, signin.COMMON))
        _, status, out = self.sign_up(email="not an address")
        self.assertEqual((status, out["error"]), (400, signin.NOT_EMAIL))
        b = self.site()
        status, p = b.post("/auth/puzzle", {"for": "signup"})
        status, out = b.post("/auth/signup", {"email": "ada@example.org", "password": PASSWORD,
                                              "password_again": PASSWORD + "x", "name": "Ada", "birthday": born(31),
                                              "gender": "woman", "proof": solve(p["puzzle"])})
        self.assertEqual((status, out["error"]), (400, signin.TWICE))
        status, p = b.post("/auth/puzzle", {"for": "signup"})
        status, out = b.post("/auth/signup", {"email": "kid@example.org", "password": PASSWORD,
                                              "password_again": PASSWORD, "name": "Kid", "birthday": born(16),
                                              "gender": "woman", "proof": solve(p["puzzle"])})
        self.assertEqual(status, 400)  # 18 and over
        self.assertEqual(self.store.count(), 0)


    def test_one_puzzle_runs_scrypt_once_even_for_signups_at_the_same_time(self):
        """A sign-up spends its puzzle before the hash: a second sign-up with the same solved puzzle, sent while the
        first is hashing, is refused before it hashes."""
        b = self.site()
        status, p = b.post("/auth/puzzle", {"for": "signup"})
        proof = solve(p["puzzle"])
        real, hashed, second = signin.hash_password, [], []

        def body(email):
            return {"email": email, "password": PASSWORD, "password_again": PASSWORD, "name": "Ada",
                    "birthday": born(31), "gender": "woman", "proof": proof}

        def hash_and_race(password, key):
            hashed.append(1)
            if len(hashed) == 1:  # the same puzzle again, from another browser, while this one hashes
                second.append(self.site().post("/auth/signup", body("bea@example.org")))
            return real(password, key)
        with mock.patch.object(signin, "hash_password", hash_and_race):
            first = b.post("/auth/signup", body("ada@example.org"))
        self.assertEqual(second, [(400, {"error": "That compute puzzle was already used."})])
        self.assertEqual(len(hashed), 1)
        self.assertEqual(first, (200, {"next": "/"}))
        self.assertEqual(self.store.count(), 1)

    def test_the_caps_on_new_accounts_are_checked_where_the_account_is_recorded(self):
        """The caps are read before the hash and recorded after it: an account opened meanwhile counts."""
        self.app.plan_numbers["accounts_per_hour"] = 1
        real, raced = signin.hash_password, []

        def hash_and_race(password, key):
            out = real(password, key)
            if not raced:
                raced.append(1)
                raced.append(self.sign_up(email="bea@example.org", name="Bea")[1])  # another account, meanwhile
            return out
        with mock.patch.object(signin, "hash_password", hash_and_race):
            _, status, out = self.sign_up()
        self.assertEqual(raced[1], 200)
        self.assertEqual((status, out), (400, {"error": accounts.Limits.REFUSED}))
        self.assertEqual(self.store.count(), 1)

    def test_a_sign_up_naming_a_username_shares_the_username_checks_limit(self):
        """A sign-up refused on another field still tells a taken username from a free one: each counts."""
        from belong import usernames
        b = self.site()
        status, p = b.post("/auth/puzzle", {"for": "signup"})
        body = {"email": "ada@example.org", "password": PASSWORD, "password_again": PASSWORD + "x", "name": "Ada",
                "birthday": born(31), "gender": "woman", "username": "free_name_7", "proof": solve(p["puzzle"])}
        with mock.patch.object(server, "CHECKS", usernames.Checks()):
            for _ in range(usernames.Checks.PER_BROWSER):
                self.assertEqual(b.post("/auth/signup", body), (400, {"error": signin.TWICE}))
            self.assertEqual(b.post("/auth/signup", body), (429, {"error": usernames.Checks.REFUSED}))


    def test_no_answer_reaches_the_socket_while_a_sessions_lock_is_held(self):
        """Every answer is written to the socket only after the handler let go of the lock: a client that stops
        reading can't stall everyone else."""
        held = []
        setup = server._Handler.setup

        def spying_setup(handler):
            setup(handler)
            real = handler.wfile

            class Spy:
                def write(self, data):
                    held.append(server.APP.lock.locked() or server.SESSION.lock.locked())
                    return real.write(data)

                def __getattr__(self, name):
                    return getattr(real, name)
            handler.wfile = Spy()
        with mock.patch.object(server._Handler, "setup", spying_setup):
            b, status, _ = self.sign_up()
            self.assertEqual(status, 200)
            me = self.page(b.jar)
            self.assertEqual(me.get("/me/state")[0], 200)
            self.assertEqual(self.site().post("/auth/username", {"username": "free_name_7"})[0], 200)
            self.assertEqual(me.post("/me/logout", {})[0], 200)
        self.assertTrue(held)
        self.assertEqual(set(held), {False})


class Origins(Site):
    def test_cors_only_for_the_website_and_on_refusals_too(self):
        b = self.site()
        status, out = b.post("/auth/signin", {})
        self.assertEqual(status, 400)
        self.assertEqual(b.last_headers.get("Access-Control-Allow-Origin"), SITE)
        self.assertEqual(b.last_headers.get("Access-Control-Allow-Credentials"), "true")
        evil = Browser(self.port, host=f"localhost:{self.port}",
                       headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(evil.post("/auth/signin", {})[0], 403)
        self.assertNotIn("Access-Control-Allow-Origin", evil.last_headers)
        bare = Browser(self.port, host=f"localhost:{self.port}")
        bare.headers = {"Sec-Fetch-Site": "same-site"}  # no Origin at all: refused
        self.assertEqual(bare.request("POST", "/auth/signin", {}, headers={"Sec-Fetch-Site": "same-site"})[0], 403)
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("OPTIONS", "/auth/signup", headers={"Host": f"localhost:{self.port}", "Origin": SITE,
                                                       "Access-Control-Request-Method": "POST"})
        r = c.getresponse()
        r.read()
        self.assertEqual((r.status, r.getheader("Access-Control-Allow-Origin")), (204, SITE))
        c.close()

    def test_account_changes_only_from_the_app_and_the_websites_account_page(self):
        # The website's account page reads and changes the account (its exact origin, with credentials, CORS for it
        # alone); the web app's own routes stay the app's; anywhere else is refused, and gets no CORS answer.
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        self.assertEqual(me.get("/me/state")[0], 200)
        from_site = self.site()
        from_site.jar = dict(b.jar)
        self.assertEqual(from_site.get("/me/state")[0], 200)
        self.assertEqual(from_site.last_headers["Access-Control-Allow-Origin"], SITE)
        self.assertEqual(from_site.last_headers["Access-Control-Allow-Credentials"], "true")
        for web_app_only in ("/me/do/answer", "/me/badges", "/me/tour/concierge"):
            self.assertEqual(from_site.post(web_app_only, {})[0], 403, web_app_only)
            self.assertNotIn("Access-Control-Allow-Origin", from_site.last_headers)
        self.assertEqual(from_site.get("/me/phone")[0], 403)
        evil = Browser(self.port, host=f"localhost:{self.port}",
                       headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        evil.jar = dict(b.jar)
        for path in ("/me/logout", "/me/delete", "/me/name"):
            self.assertEqual(evil.post(path, {"confirm": True})[0], 403, path)
            self.assertNotIn("Access-Control-Allow-Origin", evil.last_headers)
        self.assertEqual(evil.get("/me/state")[0], 403)
        self.assertNotIn("Access-Control-Allow-Origin", evil.last_headers)
        sneaky = Browser(self.port, host=f"localhost:{self.port}", headers={"Origin": SITE, "Sec-Fetch-Site": "cross-site"})
        sneaky.jar = dict(b.jar)
        self.assertEqual(sneaky.post("/me/logout", {})[0], 403)  # the website's name, but not from the same site
        self.assertEqual(me.post("/me/logout", {}, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(from_site.post("/me/logout", {})[0], 200)  # its own Log out
        self.assertEqual(from_site.get("/me/state")[0], 401)


class Routes(Site):
    def test_every_path_has_its_kind(self):
        kinds = {path: server.route_kind(path) for path in server.FILES}
        for path, (_, _) in server.DEMO_FILES.items():
            self.assertEqual(kinds[path], "demo", path)
        for path in server.PRODUCT_FILES:
            self.assertIn(kinds[path], ("product", "static"), path)
        for path in ("/", "/pay/return", "/auth/signin", "/me/state", "/staff", "/staff/api/people/search", "/mcp",
                     "/oauth/authorize", "/oauth/flow/start", "/.well-known/oauth-authorization-server",
                     server.STRIPE_WEBHOOK, "/puzzle", "/puzzle/solve", "/badges", "/me/badges"):
            self.assertEqual(server.route_kind(path), "product", path)
        # What is left of the demo until it moves: the trust page and the message channel (PR3, PR4).
        for path in ("/demo/login", "/demo/trust", "/demo/channel", "/api/state", "/api/username/check",
                     "/api/trust/receipts", "/api/probe/canary", "/api/channel", "/api/channel/send",
                     "/api/channel_address"):
            self.assertEqual(server.route_kind(path), "demo", path)
        # The retired demo's pages and actions, and its old page paths, are unknown: 404 like any other.
        for path in server.CONNECTOR_OFF | {"/nothing", "/badges/x", "/demo", "/demo/welcome", "/demo/inspector",
                                            "/demo/admin", "/demo/badges", "/demo/run.json", "/api/sign_up",
                                            "/api/admin", "/api/badges", "/api/demo", "/api/layout", "/api/take_over",
                                            "/api/account/logout", "/api/passkey/signin/options", "/welcome",
                                            "/inspector", "/admin", "/login", "/run.json"}:
            self.assertIsNone(server.route_kind(path), path)

    def test_the_demo_password_covers_the_trust_page_and_the_channel_alone(self):
        with mock.patch.dict(os.environ, {"BELONG_PASSWORD": "tide-42"}):
            b = self.page()
            self.assertEqual(b.get("/")[0], 303)  # signed out: the website's sign-in page, never the demo's login
            self.assertEqual(b.last_headers["Location"], SITE + "/signin.html")
            self.assertEqual(self.site().get("/auth/whoami")[0], 200)
            _, status, _ = self.sign_up()
            self.assertEqual(status, 200)
            self.assertEqual(b.get("/demo/trust")[0], 303)
            self.assertEqual(b.get("/api/state")[0], 401)
            for gone in ("/demo", "/welcome", "/demo/inspector", "/api/demo"):
                self.assertEqual(b.get(gone)[0], 404, gone)  # retired: unknown, password or not
            self.assertEqual(b.post("/api/sign_up", {})[0], 404)

    def test_on_the_hosted_server_the_trust_page_answers_only_on_its_own_name(self):
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "app.example.test,demo.example.test"}):
            app = Browser(self.port, host="app.example.test")
            self.assertEqual(app.get("/demo/trust")[0], 404)
            self.assertEqual(app.get("/api/state")[0], 404)
            with mock.patch.dict(os.environ, {"BELONG_DEMO_HOSTS": "demo.example.test"}):
                demo = Browser(self.port, host="demo.example.test")
                self.assertEqual(demo.get("/demo/trust")[0], 200)
                self.assertEqual(demo.get("/demo")[0], 404)  # the two-phone demo is gone everywhere
                self.assertEqual(demo.get("/")[0], 303)  # its root goes to the page still served there
                self.assertEqual(demo.last_headers["Location"], "/demo/trust")
                self.assertEqual(demo.get("/me/state")[0], 404)  # the account site isn't on the demo's name
                self.assertEqual(demo.post("/auth/signin", {})[0], 404)
                self.assertEqual(app.get("/demo/trust")[0], 404)
                self.assertEqual(app.get("/")[0], 303)  # the product answers on its own name

    def test_no_product_route_touches_the_demo(self):
        class Untouchable:
            def __getattr__(self, name):
                raise AssertionError(f"a product route read the demo's session ({name})")
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        with mock.patch.object(server, "SESSION", Untouchable()):
            self.assertEqual(me.get("/me/state")[0], 200)
            self.assertEqual(self.site().get("/auth/whoami")[0], 200)
            self.assertEqual(self.sign_in()[1], 200)
            self.assertEqual(me.post("/me/name", {"name": "Adah"})[0], 200)
            self.assertEqual(me.get("/")[0], 200)
            self.sign_up(email="bea@example.org", name="Bea")

    def test_the_account_page_is_the_websites_and_does_nothing_in_a_frame(self):
        # The website can't send frame-ancestors, so its account page stays hidden and binds nothing unless it is the
        # top window: the check comes before anything else in its script, and fails closed.
        page = (server.WEB.parent.parent / "site" / "account.html").read_text()
        script = (server.WEB.parent.parent / "site" / "_account-script.html").read_text()
        self.assertIn("  .account { visibility: hidden; }\n  .account.ready { visibility: visible; }", page)
        guard = script.index("if (!top) return;")
        self.assertLess(guard, script.index('classList.add("ready")'))
        self.assertLess(guard, script.index("addEventListener"))
        self.assertLess(guard, script.index("fetch("))
        self.assertIn("try { top = window.top === window.self; } catch (_) { top = false; }", script)
        self.assertNotRegex(script, r"\son[a-z]+=")
        self.assertNotIn("innerHTML = data", script)
        called = [p for p in re.findall(r'call\("(/[a-z/_]+)"', script) if p != "/me/"]  # ("/me/" + a kind of change)
        self.assertTrue(called and all(p.startswith("/me/") and server.site_me(p) for p in called), called)
        self.assertNotIn("Back to Belong", page)


class ThePage(Site):
    def test_exactly_its_own_account(self):
        b, *_ = self.sign_up()
        self.sign_up(email="bea@example.org", name="Bea", username="bea_q7")
        status, out = self.page(b.jar).get("/me/state")
        page = out["account"]
        from belong.warden import ACCOUNT_PAGE_KEYS
        self.assertEqual(set(page), set(ACCOUNT_PAGE_KEYS))
        self.assertEqual((page["login_email"], page["first_name"], page["password_set"]), ("ada@example.org", "Ada", True))
        blob = json.dumps(out)
        self.assertNotIn("bea", blob.lower())
        self.assertNotRegex(blob, r"[0-9a-f]{32}|scrypt\$")
        self.assertTrue(self.app._leak_report()["ok"], self.app._leak_report()["findings"])

    def test_a23_and_a24_find_what_doesnt_belong(self):
        b, *_ = self.sign_up()
        self.page(b.jar).get("/me/state")
        good = self.app.account_pages[-1]
        bad = {"reply": {**good["reply"], "login_email": "bea@example.org"}, "own": good["own"]}
        extra = {"reply": {**good["reply"], "account_id": "a" * 32}, "own": good["own"]}
        self.assertEqual(len(leaks._account_page_problems([good, bad, extra])), 2)
        problems = leaks._signin_secret_problems({"db": self.store._db, "lock": self.store._lock},
                                                 {"presenter line": [{"text": "signed in as ada@example.org"}]})
        self.assertEqual(len(problems), 1)

    def test_password_change_ends_other_sessions_and_needs_the_current_one(self):
        b, *_ = self.sign_up()
        other, *_ = self.sign_in()
        me = self.page(b.jar)
        status, out = me.post("/me/password", {"current": "wrong guess here", "new": "new harbour 77", "again": "new harbour 77"})
        self.assertEqual(status, 401)
        old = me.jar["belong_id"]
        status, out = me.post("/me/password", {"current": PASSWORD, "new": "new harbour 77", "again": "new harbour 77"})
        self.assertEqual(status, 200, out)
        self.assertNotEqual(me.jar["belong_id"], old)  # this browser gets a new session token too
        self.assertEqual(self.page(other.jar).get("/me/state")[0], 401)
        self.assertEqual(self.sign_in(password="new harbour 77")[1], 200)

    def test_a_password_change_meanwhile_stops_a_sign_in_with_the_old_one(self):
        """The hash is read under the lock and checked off it: a change that lands in between wins."""
        self.sign_up()
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        real = signin.check_password
        changed = signin.hash_password("new harbour 77", self.app._account_key)

        def check_then_changed(password, stored, key):
            ok = real(password, stored, key)
            self.store.set_password(account, changed, self.app._real_now())  # the owner's change, meanwhile
            return ok
        sessions = self.store._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        with mock.patch.object(signin, "check_password", check_then_changed):
            self.assertEqual(self.sign_in()[1:], (401, {"error": signin.MISMATCH}))
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], sessions)

    def test_a_password_change_in_flight_loses_to_a_log_out_everywhere_or_another_change(self):
        """The new hash is made off the lock: a log out everywhere, or another change, meanwhile wins."""
        b, *_ = self.sign_up()
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        real = signin.hash_password
        for meanwhile, status in ((lambda: self.store.end_all(account), 401),
                                  (lambda: self.store.set_password(account, real("other harbour 88", self.app._account_key),
                                                                   self.app._real_now()), 409)):
            b, *_ = self.sign_in()
            me = self.page(b.jar)
            before = self.store.password_hash_of(account)

            def hash_then(password, key, meanwhile=meanwhile):
                out = real(password, key)
                meanwhile()
                return out
            with mock.patch.object(signin, "hash_password", hash_then):
                got, out = me.post("/me/password", {"current": PASSWORD, "new": "new harbour 77",
                                                    "again": "new harbour 77"})
            self.assertEqual(got, status, out)
            self.assertFalse(signin.check_password("new harbour 77", self.store.password_hash_of(account),
                                                   self.app._account_key))
            if status == 401:
                self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
                self.assertEqual(self.store.password_hash_of(account), before)
            self.store.set_password(account, real(PASSWORD, self.app._account_key), self.app._real_now())

    def test_logging_out_never_deletes_and_deleting_needs_a_fresh_sign_in(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        self.assertEqual(me.post("/me/logout", {})[1]["account"], None)
        self.assertEqual(self.store.count(), 1)
        b, *_ = self.sign_in()
        me = self.page(b.jar)
        self.assertEqual(me.post("/me/delete", {})[0], 400)  # confirm first
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        stale = self.store.new_session(account, "2026-01-01T00:00:00Z")
        with mock.patch.object(self.store, "session", lambda t, n, d, m: (account, False)):
            late = self.page({"belong_id": stale})
            status, out = late.post("/me/delete", {"confirm": True})
        self.assertEqual((status, out["error"]), (403, "Sign in again to delete your account."))
        status, out = me.post("/me/delete", {"confirm": True})
        self.assertEqual((status, out.get("deleted")), (200, True))
        self.assertEqual(self.store.count(), 0)

    def test_an_account_with_no_way_in_adds_a_password(self):
        b, *_ = self.sign_up()
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        self.store._write("UPDATE accounts SET password_hash=NULL, login_email=NULL, login_key=NULL WHERE id=?",
                          (account,))
        me = self.page(b.jar)
        page = me.get("/me/state")[1]["account"]
        self.assertEqual((page["password_set"], page["google"], page["login_email"]), (False, False, None))
        status, out = me.post("/me/password", {"email": "ada.new@example.org", "new": "new harbour 77",
                                               "again": "new harbour 77"})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["account"]["login_email"], "ada.new@example.org")
        self.assertEqual(self.sign_in(email="ada.new@example.org", password="new harbour 77")[1], 200)

    def test_the_old_phone_session_comes_over_once(self):
        _, *_ = self.sign_up()
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        old = self.store.new_session(account, self.app._real_now())
        b = self.page({"belong_a_A": old})
        status, _ = b.get("/")
        self.assertEqual(status, 200)
        self.assertIn("belong_id", b.jar)
        self.assertNotIn("belong_a_A", b.jar)
        self.assertEqual(self.store.session(old, self.app._real_now(), 30, 90)[0], None)  # ended on the server
        two = self.page({"belong_a_A": self.store.new_session(account, self.app._real_now())})
        self.sign_up(email="bea@example.org", name="Bea")
        second = self.store._db.execute("SELECT id FROM accounts WHERE id<>?", (account,)).fetchone()[0]
        two.jar["belong_a_B"] = self.store.new_session(second, self.app._real_now())
        self.assertEqual(two.get("/")[0], 303)  # two accounts: never guessed


class Abuse(Site):
    """Ways to use the account site's routes against people who aren't asking (TRUST.md #125)."""

    def test_signing_up_says_nothing_about_an_address_while_another_field_is_wrong(self):
        self.sign_up(email="ada@example.org", username="ada_one")
        b = self.site()
        hashed = []
        real_hash = signin.hash_password
        with mock.patch.object(signin, "hash_password", lambda *a: hashed.append(1) or real_hash(*a)):
            answers = []
            for email in ("ada@example.org", "free@example.org"):
                status, out = b.post("/auth/puzzle", {"for": "signup"})
                answers.append(b.post("/auth/signup", {"email": email, "password": PASSWORD, "password_again": PASSWORD,
                                                       "name": "Bo", "birthday": born(12), "gender": "man", "username": "bo_q7",
                                                       "proof": solve(out["puzzle"])}))
        self.assertEqual(answers[0], answers[1])  # the same answer for an address in use and a free one
        self.assertEqual(answers[0][1]["error"], "You must be 18 or older.")
        self.assertEqual(hashed, [])  # and no password hashed for a sign-up that can't open
        self.assertEqual(self.store.count(), 1)

    def test_an_address_in_use_spends_the_puzzle(self):
        self.sign_up(email="ada@example.org", username="ada_one")
        b = self.site()
        status, out = b.post("/auth/puzzle", {"for": "signup"})
        proof = solve(out["puzzle"])
        body = {"email": "ada@example.org", "password": PASSWORD, "password_again": PASSWORD, "name": "Bo",
                "birthday": born(31), "gender": "man", "username": "bo_q7", "proof": proof}
        self.assertEqual(b.post("/auth/signup", body), (400, {"error": signin.EMAIL_TAKEN}))
        status, out = b.post("/auth/signup", {**body, "email": "other@example.org"})
        self.assertEqual((status, out["error"]), (400, "That compute puzzle was already used."))
        status, out = b.post("/auth/signup", body)
        self.assertEqual((status, out["error"]), (400, "That compute puzzle was already used."))

    def test_guesses_at_the_current_password_are_limited(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        wrong = {"current": "wrong guess here", "new": "new harbour 77", "again": "new harbour 77"}
        for _ in range(signin.SigninLimits.PER_PAIR):
            self.assertEqual(me.post("/me/password", wrong)[0], 401)
        status, out = me.post("/me/password", {**wrong, "current": PASSWORD})
        self.assertEqual((status, out["error"]), (429, signin.PAUSED))  # even the right one, from here
        self.assertEqual(self.sign_in(password=PASSWORD)[1], 429)

    def test_a_full_table_of_google_sign_ins_drops_its_oldest(self):
        with mock.patch.object(server, "GOOGLE", object()), mock.patch.object(server, "_google_flows", {}), \
                mock.patch.object(server, "GOOGLE_FLOWS_MAX", 5), \
                mock.patch.object(server.SIGNIN_LIMITS, "google_start", lambda peer: True):
            first = server.google_start("192.0.2.1", "dashboard")
            for _ in range(10):
                self.assertIsNotNone(server.google_start("192.0.2.1", "dashboard"))
            self.assertEqual(len(server._google_flows), 5)
            self.assertIsNone(server.google_take(first[3], first[0]))  # the oldest went first
            last = server.google_start("198.51.100.7", "dashboard")
            self.assertIsNotNone(server.google_take(last[3], last[0]))

    def test_staffs_words_show_only_on_real_accounts_numbers(self):
        with mock.patch.object(server, "banned_rows_shown", lambda: [{"id": "x", "first": "Z", "letters": 9}]):
            self.assertNotIn("banned_extra", server.admin_state(DemoSession(people=0)))  # a simulation's never
            self.assertEqual(server.admin_state(self.app)["banned_extra"][0]["first"], "Z")


class LiveAudit(Site):
    def test_the_audit_runs_on_real_accounts_and_says_only_counts(self):
        import contextlib
        import io
        with mock.patch.object(server, "_last_audit", {}), mock.patch.object(server, "_last_match", {}):
            b, *_ = self.sign_up()
            self.page(b.jar).get("/me/state")  # a page only reads: it never runs the audit (nor matching)
            self.assertIsNone(server._last_audit.get(id(self.app)))
            server.tick_app(self.app)  # the ticker's beat runs it, off the lock (_beat)
            last = server._last_audit.get(id(self.app))
            self.assertIsNotNone(last)
            # The beat's own two steps (_beat): _audit_begin under the lock, _audit_finish off it.
            with self.app.lock:
                self.assertIsNone(server._audit_begin(self.app, last["at"] + 1))  # nothing changed
                self.app.changes += 1
                self.assertIsNone(server._audit_begin(self.app, last["at"] + 1))  # changed, but too soon
                inputs = server._audit_begin(self.app, last["at"] + server.AUDIT_EVERY + 1)
            self.assertIsNotNone(inputs)
            report = server._audit_finish(self.app, inputs)
            self.assertTrue(report["ok"], report["findings"])
            self.assertTrue(self.app.audit_lock.acquire(blocking=False))  # let go after the audit
            self.app.audit_lock.release()
            bad = {"ok": False, "findings": [{"audit": "A23", "detail": "ada@example.org shown"}] * 2, "checked": {}}
            err = io.StringIO()
            with self.app.lock:
                self.app.changes += 1
                inputs = server._audit_begin(self.app, last["at"] + 3 * server.AUDIT_EVERY)
            with mock.patch.object(self.app, "audit_report", lambda inputs: bad), contextlib.redirect_stderr(err):
                server._audit_finish(self.app, inputs)
            self.assertIn("A23 x2", err.getvalue())
            self.assertNotIn("ada@", err.getvalue())


class IssuingBadges(Site):
    def test_the_account_site_has_its_own_badge_dashboard(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        page = (server.WEB.parent.parent / "site" / "account.html").read_text()  # on the website now
        # The account page itself has no "Issue badges" section (the owner's choice); the dashboard stays at /badges.
        self.assertNotIn('href="#issued"', page)
        self.assertNotIn("Issue badges", page)
        status, html = me.get("/badges")
        self.assertEqual(status, 200)
        csp = me.last_headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("script-src 'self';", csp)
        self.assertNotRegex(html, r"<script>(?!</script>)|<script\s+(?!src=)|\son[a-z]+=")
        self.assertIn('<script src="/badges.js"></script>', html)
        self.assertNotIn("/demo/", html)
        self.assertEqual(me.get("/badges.js")[0], 200)
        self.assertEqual(self.page().get("/badges")[0], 303)  # signed out: the website's sign-in page
        self.assertEqual(self.page().get("/me/badges")[0], 401)
        status, out = me.get("/me/badges")
        self.assertEqual((status, out["error"]), (403, "Badges can be issued from an account on Monthly."))
        account = self.store._db.execute("SELECT id FROM accounts").fetchone()[0]
        self.store._write("UPDATE accounts SET plan='monthly' WHERE id=?", (account,))
        self.assertEqual(me.get("/me/badges"), (200, {"badges": []}))
        status, out = me.post("/me/badges", {"action": "create", "name": "Oakwood Member",
                                              "issuer_name": "Oakwood Community Center",
                                              "description": "Members of the center."})
        self.assertEqual(status, 200, out)
        number = out["number"]
        status, out = me.post("/me/badges", {"action": "invite_new", "number": number})
        self.assertEqual(status, 200, out)
        self.assertTrue(out["link"].startswith(f"http://localhost:{self.port}/#badge="))
        site = self.site()  # the website can't make the account's changes
        site.jar = dict(b.jar)
        self.assertEqual(site.post("/me/badges", {"action": "create", "name": "X", "issuer_name": "Y",
                                                  "description": "Z"})[0], 403)
        # Another account taking the invite holds it; its holder is never on the issuer's dashboard.
        other, *_ = self.sign_up(email="bea@example.org", name="Bea", username="bea_q7")
        them = self.page(other.jar)
        code = out["code"]
        status, got = them.post("/me/badge/preview", {"code": code})
        self.assertEqual(status, 200, got)
        self.assertEqual(got["badge"]["name"], "Oakwood Member")
        self.assertNotIn("bea", json.dumps(me.get("/me/badges")[1]).lower())


if __name__ == "__main__":
    unittest.main()
