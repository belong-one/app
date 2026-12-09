"""The account site over HTTP, hardened (belong/server.py's product routes on APP, belong/accounts.py; SPEC §2, "Signing
in"; TRUST.md #75 to #78, #80, #83, #170): its one cookie, the names it answers to, requests from other sites, a restart,
logging out and deleting, the caps on new accounts and the floored counts. Ported from the retired demo's
tests/test_signin.py, each on the real routes. And no browser is ever sent matching internals (TRUST.md #170): there is
no presenter's view on the server, and DemoSession.presenter_view, which tests and the probe still read, filters a
browser's view (leaks A33). Each browser is a cookie jar of its own; no network beyond loopback."""
from __future__ import annotations

import ast
import http.client
import json
import os
import re
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from belong import accounts, leaks, server
from belong.accounts import AccountStore
from belong.demo import DemoSession, _Slot
from belong.schema import HIDDEN, SHOWN
from tests.helpers import born
from tests.test_account_site import Site
from tests.test_signin import Browser

ROOT = Path(__file__).resolve().parent.parent
SECRET = "Quillmoor Ltd"  # a hidden value of one account's listing, which nobody else may ever see


def listing(b, name, seeking, offering, hidden=None):
    """A live listing on the signed-in account's own phone, through the web app's actions: its id."""
    status, out = b.post("/me/do/new_listing", {})
    assert status == 200, out
    lid = out["result"]
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": "Lyon", "seeking": seeking, "offering": offering}.items()]
    if hidden:
        rows.append({"key": "employer", "value": hidden, "visibility": HIDDEN})
    status, out = b.post("/me/do/submit", {"listing_id": lid, "listing": {
        "intent_text": f"Looking for {seeking} in Lyon.", "exactness": 0.6, "fields": rows}})
    assert status == 200, out
    return lid


class Cookies(Site):
    def test_sign_up_sets_a_private_cookie(self):
        b, status, out = self.sign_up()
        self.assertEqual(status, 200, out)
        cookie = next(c for c in b.set_cookies if c.startswith("belong_id="))
        for part in ("HttpOnly", "SameSite=Lax", "Path=/", f"Max-Age={30 * 86400}"):
            self.assertIn(part, cookie)
        self.assertNotIn("Secure", cookie)
        self.assertNotIn("Domain=", cookie)
        token = cookie.split(";")[0].split("=", 1)[1]
        self.assertGreaterEqual(len(token), 43)
        self.assertNotIn(token, "\n".join(self.store._db.iterdump()))
        # Over https, behind the server's own proxy: the __Host- prefix and Secure.
        with mock.patch.dict(os.environ, {"BELONG_BEHIND_PROXY": "1"}):
            s = Browser(self.port, host=f"localhost:{self.port}",
                        headers={"Origin": "http://localhost:8100", "Sec-Fetch-Site": "same-site",
                                 "X-Forwarded-Proto": "https"})
            _, status, out = self.sign_up(s, email="bea@example.org", name="Bea")
            self.assertEqual(status, 200, out)
            cookie = next(c for c in s.set_cookies if c.startswith("__Host-belong_id="))
            self.assertIn("; Secure", cookie)
            mine = Browser(self.port, host=f"localhost:{self.port}", headers={"X-Forwarded-Proto": "https"})
            mine.jar = dict(s.jar)
            self.assertEqual(mine.get("/me/state")[1]["account"]["first_name"], "Bea")

    def test_strict_cookie_parser_survives_junk(self):
        b, *_ = self.sign_up()
        me = self.page({'junk"': "x", **b.jar, "bad": "a,b", "x": "<script>"})
        status, out = me.get("/me/state")
        self.assertEqual(status, 200, out)
        self.assertEqual(out["account"]["first_name"], "Ada")

    def test_planted_cookie_replaced_on_sign_in(self):
        b = self.site()
        planted = "planted" + "x" * 40
        b.jar["belong_id"] = planted
        self.assertEqual(self.page(b.jar).get("/me/state")[0], 401)
        self.assertEqual(b.get("/auth/whoami")[1]["signed_in"], False)
        self.assertNotIn("belong_id", b.jar)  # a cookie that signs nobody in is cleared
        b.jar["belong_id"] = planted
        _, status, out = self.sign_up(b)
        self.assertEqual(status, 200, out)
        self.assertNotEqual(b.jar["belong_id"], planted)  # a fresh token, never the planted one
        self.assertEqual(self.page(b.jar).get("/me/state")[1]["account"]["first_name"], "Ada")

    def test_dead_cookie_cleared(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        self.store.end_session(b.jar["belong_id"])
        self.assertEqual(me.get("/me/state")[0], 401)
        self.assertTrue(any(c.startswith("belong_id=;") and "Max-Age=0" in c for c in me.set_cookies))

    def test_security_headers(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        for path in ("/", "/me/state", "/me/phone", "/auth/whoami", "/badges"):
            me.get(path)
            csp = me.last_headers.get("Content-Security-Policy", "")
            self.assertIn("frame-ancestors", csp, path)
            self.assertIn("object-src 'none'", csp, path)
            self.assertEqual(me.last_headers.get("X-Content-Type-Options"), "nosniff", path)
            self.assertEqual(me.last_headers.get("Referrer-Policy"), "no-referrer", path)
        me.get("/")
        self.assertIn("frame-ancestors 'none'", me.last_headers["Content-Security-Policy"])  # the web app: never framed
        self.assertNotIn("'unsafe-inline'", me.last_headers["Content-Security-Policy"].split("style-src")[0])


class Hosts(Site):
    def test_unknown_host_421(self):
        b = Browser(self.port, host="evil.example")
        self.assertEqual(b.get("/me/state")[0], 421)
        self.assertEqual(b.get("/")[0], 421)
        self.assertEqual(b.post("/auth/signup", {})[0], 421)
        self.assertEqual(b.post("/me/do/new_listing", {})[0], 421)
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "belong.example.org"}):
            self.assertEqual(Browser(self.port, host="belong.example.org").get("/auth/whoami")[0], 200)
        self.assertEqual(Browser(self.port, host=f"localhost:{self.port}").get("/auth/whoami")[0], 200)

    def test_plain_http_lan_host_works(self):
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "192.168.1.20"}):
            own = f"http://192.168.1.20:{self.port}"
            b = Browser(self.port, host=f"192.168.1.20:{self.port}", headers={"Origin": own})
            status, out = b.post("/auth/pending", {}, headers={"Sec-Fetch-Site": "same-origin"})
            self.assertEqual((status, out), (200, {"pending": False}))
            _, status, out = self.sign_up(b)
            self.assertEqual(status, 200, out)
            self.assertEqual(b.get("/me/state")[1]["account"]["first_name"], "Ada")

    def test_forwarded_proto_ignored_without_proxy(self):
        b = Browser(self.port, host=f"localhost:{self.port}",
                    headers={"Origin": "http://localhost:8100", "Sec-Fetch-Site": "same-site",
                             "X-Forwarded-Proto": "https"})
        _, status, out = self.sign_up(b)
        self.assertEqual(status, 200, out)
        self.assertIn("belong_id", b.jar)  # not __Host-: the header is believed only behind the proxy
        self.assertFalse(any("Secure" in c for c in b.set_cookies))

    def test_cross_site_post_refused(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            self.assertEqual(me.post("/me/do/new_listing", {}, headers=headers)[0], 403, headers)
        evil = Browser(self.port, host=f"localhost:{self.port}", headers={"Origin": "https://evil.example"})
        evil.jar = dict(b.jar)
        for path in ("/me/do/new_listing", "/me/name", "/auth/signup"):
            self.assertEqual(evil.post(path, {}, headers={"Sec-Fetch-Site": "cross-site"})[0], 403, path)
        for jar in (b.jar, {}):  # no Origin and no Sec-Fetch-Site: refused, cookie or not
            self.assertEqual(self._raw_post("/me/do/new_listing", jar), 403)
        with self.app.lock:
            self.assertEqual([l for st in self.app.slots.values() for l in st.listings], [])  # nothing was made


    def _raw_post(self, path, jar):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"localhost:{self.port}", "Content-Type": "application/json"}
        if jar:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
        c.request("POST", path, b"{}", h)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status


class Phones(Site):
    def test_restart_keeps_the_account_and_its_listings(self):
        key = secrets.token_bytes(32)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "belong.db"
            first = DemoSession(seed=7, people=0, real=True, verify=False, store=AccountStore(path), account_key=key)
            first.run_inline = True
            first.plan_numbers["pow_bits"] = 8
            with mock.patch.object(server, "APP", first):
                b, status, out = self.sign_up()
                self.assertEqual(status, 200, out)
                me = self.page(b.jar)
                lid = listing(me, "Ada", "a kite repairer", "a kite owner", hidden="Quillmoor Ltd")
                self.assertEqual(me.post("/me/do/settings", {"settings": {"always_close": True}})[0], 200)
                before = me.get("/me/phone")[1]["phone"]
            first.store.close()  # every action above was kept as it happened: no save at the end
            again = DemoSession(seed=7, people=0, real=True, verify=False, store=AccountStore(path), account_key=key)
            with mock.patch.object(server, "APP", again):
                status, out = me.get("/me/phone")
                self.assertEqual(status, 200, out)
                phone = out["phone"]
                self.assertEqual((phone["name"], [x["id"] for x in phone["listings"]]), ("Ada", [lid]))
                self.assertEqual({k: v for k, v in phone.items() if k != "slot"},
                                 {k: v for k, v in before.items() if k != "slot"})  # as the phone left it
                self.assertTrue(phone["settings"]["always_close"])
                self.assertIn(lid, again.board)  # live again, its hidden detail with it, never shown
                self.assertEqual(again.board.listing(lid).hidden(), {"employer": "Quillmoor Ltd"})
                self.assertNotIn("Quillmoor", json.dumps(phone["listings"][0].get("intros", [])))
                self.assertEqual(self.page().get("/me/phone")[0], 401)  # another browser: nothing
            again.store.close()

    def test_ids_never_leave_the_store(self):
        one, *_ = self.sign_up()
        a = listing(self.page(one.jar), "Ada", "a kite repairer", "a kite owner")
        two, *_ = self.sign_up(email="bea@example.org", name="Bea")
        c = listing(self.page(two.jar), "Bea", "a sailing crew", "a boat")
        ids = [r[0] for r in self.store._db.execute("SELECT id FROM accounts")]
        self.assertEqual(len(ids), 2)
        texts = []
        for jar in (one.jar, two.jar):
            me = self.page(jar)
            texts += [json.dumps(me.get("/me/phone")[1]), json.dumps(me.get("/me/state")[1]),
                      json.dumps(me.get("/auth/whoami")[1])]
        with self.app.lock:
            texts.append(json.dumps(self.app.events, default=str))
        for aid in ids:
            for text in texts:
                self.assertNotIn(aid, text)
                self.assertNotIn(self.app.board_person_id(aid), text)  # nor its board id (TRUST.md #77)
        self.assertNotEqual(a[:4], c[:4])
        self.assertTrue(a.startswith("L") and c.startswith("L"))

    def test_no_reply_carries_matching_internals(self):
        """TRUST.md #170 over HTTP: no reply of the account site carries the presenter's view (once its "room") or
        anything leaks A33 looks for, whatever the account does."""
        one, *_ = self.sign_up()
        me = self.page(one.jar)
        listing(me, "Ada", "a kite repairer", "a kite owner", hidden=SECRET)
        two, *_ = self.sign_up(email="bea@example.org", name="Bea")
        listing(self.page(two.jar), "Bea", "a kite owner", "a kite repairer")
        server.tick_app(self.app)
        replies = [me.get("/me/phone")[1], me.get("/me/state")[1], me.get("/auth/whoami")[1],
                   me.post("/me/do/app_opened", {})[1], me.post("/me/name", {"name": "Adah"})[1]]
        for out in replies:
            self.assertIsInstance(out, dict)
            self.assertNotIn("room", out)
            for part in out.values():
                if isinstance(part, dict):
                    self.assertNotIn("room", part)
                    self.assertNotIn("matchmaker", part)
                    self.assertNotIn("leak_report", part)


class Sessions(Site):
    def test_log_out_ends_this_session(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        token = b.jar["belong_id"]
        aid = self.store.session(token, self.app._real_now(), 30, 180)[0]
        status, out = me.post("/me/logout", {})
        self.assertEqual((status, out["account"]), (200, None))
        self.assertNotIn("belong_id", me.jar)
        self.assertIsNone(self.store.session(token, self.app._real_now(), 30, 180)[0])
        self.assertIsNotNone(self.store.get(aid))  # Google signs it in: a way back in, so it stays
        self.assertEqual(self.page(b.jar).get("/me/state")[0], 401)

    def test_log_out_everywhere(self):
        b, *_ = self.sign_up()
        one, two = self.page(b.jar), self.page(b.jar)  # the same account on another device (a copied session)
        elsewhere, status, _ = self.sign_in()  # and a session of its own on a third
        self.assertEqual(status, 200)
        aid = self.store.session(b.jar["belong_id"], self.app._real_now(), 30, 180)[0]
        self.assertEqual(one.post("/me/logout_all", {})[0], 200)
        self.assertEqual(two.get("/me/state")[0], 401)
        self.assertEqual(self.page(elsewhere.jar).get("/me/state")[0], 401)
        self.assertIsNotNone(self.store.get(aid))  # Google signs it in: a way back in, so it stays

    def test_logging_out_of_an_account_google_doesnt_sign_in_to_deletes_it(self):
        """An account from before sign-in became Google only has no way back in once its last session ends, so the web
        app's and the account page's Log out and Log out everywhere delete it then, listing and all, as the website's
        Log out does (#75, #76)."""
        for route in ("/me/logout", "/me/logout_all"):
            with self.subTest(route=route):
                b, *_ = self.sign_up(email=f"{route[4:]}@example.org")
                me = self.page(b.jar)
                lid = listing(me, "Ada", "a kite repairer", "a kite owner")
                aid = self.store.session(b.jar["belong_id"], self.app._real_now(), 30, 180)[0]
                self.store._db.execute("UPDATE accounts SET google_key=NULL WHERE id=?", (aid,))
                self.store._db.commit()
                self.assertIn(lid, self.app.board)
                self.assertEqual(me.post(route, {})[0], 200)
                self.assertIsNone(self.store.get(aid))
                self.assertNotIn(lid, self.app.board)

    def test_logging_out_of_one_of_two_sessions_keeps_it(self):
        """Another live session is still a way back in: ending one keeps the account (#75)."""
        b, *_ = self.sign_up()
        one, two = self.page(b.jar), self.page(b.jar)
        aid = self.store.session(b.jar["belong_id"], self.app._real_now(), 30, 180)[0]
        status, out = self.sign_in()[1:]
        self.assertEqual(status, 200, out)
        self.store._db.execute("UPDATE accounts SET google_key=NULL WHERE id=?", (aid,))
        self.store._db.commit()
        self.assertEqual(one.post("/me/logout", {})[0], 200)
        self.assertIsNotNone(self.store.get(aid))

    def test_delete_account_over_http(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        lid = listing(me, "Ada", "a kite repairer", "a kite owner")
        self.assertEqual(me.post("/me/delete", {})[0], 400)  # it asks to confirm
        self.assertEqual(self.page().post("/me/delete", {"confirm": True})[0], 401)
        status, out = me.post("/me/delete", {"confirm": True})
        self.assertEqual((status, out.get("deleted")), (200, True), out)
        self.assertNotIn(lid, self.app.board)
        self.assertEqual(self.store.count(), 0)
        self.assertNotIn("belong_id", me.jar)

    def test_delete_needs_a_fresh_sign_in(self):
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        aid = self.store.session(b.jar["belong_id"], self.app._real_now(), 30, 180)[0]
        with mock.patch.object(server, "FRESH_SECONDS", 0):  # a session signed in a while ago
            status, out = me.post("/me/delete", {"confirm": True})
        self.assertEqual(status, 403, out)
        self.assertIsNotNone(self.store.get(aid))

    def test_an_account_google_doesnt_sign_in_to_can_still_delete_itself(self):
        """An account from before sign-in became Google only can't sign in again, so the fresh sign-in delete asks of
        an account Google signs in to is never asked of it: its own live session may delete it (#75, #130)."""
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        aid = self.store.session(b.jar["belong_id"], self.app._real_now(), 30, 180)[0]
        self.store._db.execute("UPDATE accounts SET google_key=NULL WHERE id=?", (aid,))
        self.store._db.commit()
        with mock.patch.object(server, "FRESH_SECONDS", 0):  # a session signed in a while ago
            self.assertEqual(me.post("/me/delete", {})[0], 400)  # it still asks to confirm
            status, out = me.post("/me/delete", {"confirm": True})
        self.assertEqual((status, out.get("deleted")), (200, True), out)
        self.assertIsNone(self.store.get(aid))


class Limits(Site):
    def test_account_creation_caps(self):
        self.app.set_plan_numbers({"accounts_per_hour": 2})
        self.assertEqual(self.sign_up()[1], 200)
        self.assertEqual(self.sign_up(email="bea@example.org", name="Bea")[1], 200)
        _, status, out = self.sign_up(email="cleo@example.org", name="Cleo")
        self.assertEqual((status, out["error"]), (400, accounts.Limits.REFUSED))
        self.assertEqual(self.store.count(), 2)

    def test_ip_never_stored(self):
        self.sign_up()
        dump = "\n".join(self.store._db.iterdump())
        self.assertNotIn("127.0.0.1", dump)
        self.assertNotIn("Python-urllib", dump)


class Admin(Site):
    def test_admin_counts_floor(self):
        self.sign_up()
        out = server.admin_state(self.app)
        self.assertEqual(out["stored"]["accounts"], "fewer than 20")
        self.assertIn("counts", out)
        text = json.dumps(out)
        for secret in ["Ada", "ada@example.org"] + [r[0] for r in self.store._db.execute("SELECT id FROM accounts")]:
            self.assertNotIn(secret, text)
        self.assertEqual(server.floored({"a": 25, "b": 3}), {"a": 25, "b": "fewer than 20"})

    def test_one_sign_up_moves_no_admin_number_below_the_floor(self):
        """Watching staff's numbers around one sign-up (and its first listing) says nothing about it."""
        before = server.admin_state(self.app)
        b, *_ = self.sign_up()
        listing(self.page(b.jar), "Ada", "a kite repairer", "a kite owner")
        after = server.admin_state(self.app)
        for k in ("counts", "stored"):
            self.assertEqual(before[k], after[k], k)

    def test_admin_counts_unchanged_without_store(self):
        out = server.admin_state(DemoSession(seed=7, agent=None, people=40))
        # Belong staff's added words are on staff's own page alone, never another session's numbers.
        self.assertEqual(set(out), {"numbers", "ranges", "counts", "matchmaker", "matching"})
        self.assertIsInstance(out["matchmaker"], str)  # what runs the matching, in fixed words: no counts
        self.assertIsInstance(out["matching"], dict)  # how matching is doing (test_plans.AdminMatching checks what it holds)


class NoOldWaysIn(Site):
    """Signing in is Google only: the website's menu is told nothing about passkeys, and the routes that took a
    password or a passkey answer a plain "not found" (never a server error), signed in or not."""

    def test_removed_routes_answer_not_found(self):
        self.assertNotIn("passkeys", self.site().get("/auth/whoami")[1])
        b, *_ = self.sign_up()
        me = self.page(b.jar)
        for path in ("/auth/signin", "/auth/passkey/options", "/auth/passkey/finish"):
            for who in (self.site(), Browser(self.port, host=f"localhost:{self.port}",
                                             headers={"Origin": "http://localhost:8100",
                                                      "Sec-Fetch-Site": "same-site"})):
                self.assertEqual(who.post(path, {"email": "ada@example.org", "password": "x" * 12})[0], 404, path)
        for name in ("password", "passkey/register/options", "passkey/register/finish", "passkey/confirm/options",
                     "passkey/confirm/finish", "passkey/remove"):
            self.assertEqual(me.post(f"/me/{name}", {})[0], 404, name)
        self.assertEqual(me.get("/me/state")[0], 200)  # still signed in


def _kept_session():
    """A simulation-mode session with kept accounts (a store in memory), as the probe's presenter attacks use."""
    s = DemoSession(seed=7, agent=None, people=40, store=AccountStore(":memory:"), account_key=secrets.token_bytes(32))
    s.run_inline = True
    return s


def _account(s, name: str, n: int) -> str:
    """An account opened through the text-message door on a slot of its own, as a sign-up does: its slot."""
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    number = f"+120255501{n:02d}"  # set aside for fiction (doors.MADE_UP_NUMBERS)
    code = s.sms_start(slot, number)["code"]
    s.sign_up(slot, "sms", name, born(34), "woman", {"number": number, "code": code})
    return slot


def _listing(s, slot: str, name: str, seeking: str, offering: str, hidden=None) -> str:
    lid = s.new_listing(slot)
    rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
            {"first_name": name, "country": "France", "city": "Lyon", "seeking": seeking, "offering": offering}.items()]
    if hidden:
        rows.append({"key": "employer", "value": hidden, "visibility": HIDDEN})
    s.submit(slot, {"intent_text": f"Looking for {seeking} in Lyon.", "exactness": 0.6, "fields": rows}, lid)
    return lid


class BrowsersView(unittest.TestCase):
    """DemoSession.presenter_view(labels), one browser's view with kept accounts: no server reply carries it any more,
    and tests and the probe still read it, so its filter keeps its tests (TRUST.md #170, leaks A33)."""

    def setUp(self):
        self.s = _kept_session()
        self.odile, self.bea = _account(self.s, "Odile", 1), _account(self.s, "Bea", 2)

    def tearDown(self):
        self.s.store.close()

    def test_matchmaker_runs_and_counts_never_in_a_browsers_view(self):
        """With kept accounts no browser's view has matching internals (TRUST.md #170): no Matchmaker run, no line of
        its own work, no Matchmaker state, no board or audit counts, no crowd count, whoever's pairs they are."""
        s = self.s
        _listing(s, self.odile, "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        _listing(s, self.bea, "Bea", "a kite owner", "a kite repairer")
        s.run_matchmaker()
        ran = [e for e in s.events if e["title"] == "Matchmaker ran"]
        both = [p for e in ran for p in e["payload"] if "Odile" in p["pair"] and "Bea" in p["pair"]]
        self.assertTrue(both, "the two accounts were proposed to each other")
        self.assertIn("matchmaker", s.room_state())  # the whole view, without labels, keeps them
        for slot in (self.odile, self.bea):
            room = s.presenter_view({slot: "A"})
            self.assertEqual(leaks.browser_view_problems(room), [])
            self.assertFalse(any(e["kind"] == "inside" for e in room["events"]))
            for key in ("matchmaker", "matchmaker_last_run", "listings"):
                self.assertNotIn(key, room)
            self.assertNotIn("checked", room["leak_report"])
            self.assertFalse(any("crowd" in f or "usable" in f for l in room["inside"] for f in l["fields"]))
        self.assertNotEqual(leaks.browser_view_problems(s.presenter_view(None)), [])  # the audit sees the whole one

    def test_events_filtered_then_sliced(self):
        s = self.s
        s.set_settings(self.odile, {"always_close": True})
        mine = [e for e in s.presenter_view({self.odile: "A"})["events"] if "Odile" in e["title"]]
        self.assertTrue(mine)
        for _ in range(80):  # Bea's activity floods the log
            s.set_settings(self.bea, {"always_close": True})
            s.set_settings(self.bea, {"always_close": False})
        events = s.presenter_view({self.odile: "A"})["events"]
        self.assertTrue(any("Odile" in e["title"] for e in events), "others' activity pushed hers out")
        self.assertFalse(any("Bea" in json.dumps(e) for e in events))
        self.assertEqual([e["n"] for e in events], list(range(events[0]["n"], events[0]["n"] + len(events))))
        self.assertFalse(any(re.fullmatch(r"s[0-9a-f]{14}", x) for e in events for x in e["slots"]))

    def test_leak_findings_counted_for_others(self):
        s = self.s
        lid = _listing(s, self.odile, "Odile", "a kite repairer", "a kite owner")
        theirs = _listing(s, self.bea, "Bea", "a sailing crew", "a boat")
        report = {"ok": False, "checked": {}, "findings": [{"audit": "A1", "detail": f"listing {lid} leaked"},
                                                           {"audit": "A2", "detail": f"listing {theirs} leaked"}]}
        with mock.patch.object(s, "_leak_report", return_value=report):
            s._audit = (None, None)
            seen = s.presenter_view({self.odile: "A"})["leak_report"]
        self.assertEqual([f["audit"] for f in seen["findings"]], ["A1"])
        self.assertEqual(seen["others"], "1 finding about other people's listings")
        self.assertNotIn(theirs, json.dumps(seen))

    def test_attack_uses_only_own_listings(self):
        s = self.s
        _listing(s, self.odile, "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        theirs = _listing(s, self.bea, "Bea", "a sailing crew", "a boat")
        before = len(s.events)
        s.attack({self.bea})
        new = [e for e in s.events[before:] if "compromised" in e["title"] or e["title"].startswith("Blocked")]
        self.assertTrue(new)
        self.assertFalse(any("Odile" in json.dumps(e) for e in new))
        self.assertTrue(any("Bea" in e["title"] for e in new))
        self.assertNotIn("Bea", json.dumps(s.presenter_view({self.odile: "A"})["events"]))
        self.assertIn(theirs, s.board)

    def test_every_event_naming_a_person_is_tagged(self):
        """Static: every log line in demo.py is tagged with the phones it names (slots=, or pairs= for a payload of
        pairs), except the few whose title names nobody."""
        named_nobody = {"Matching service started", "Details in use, for every person's agent",
                        "Admin changed plan numbers"}
        tree = ast.parse((ROOT / "belong" / "demo.py").read_text())
        untagged = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "_event":
                keywords = {k.arg for k in node.keywords}
                title = node.args[1] if len(node.args) > 1 else None
                constant = isinstance(title, ast.Constant) and title.value in named_nobody
                if not (keywords & {"slots", "pairs"}) and not constant:
                    untagged.append(node.lineno)
        self.assertEqual(untagged, [])
        # And at run time: two accounts through a listing, a match, an attack each and a plan, then no line in one
        # browser's view names the other's person.
        s = self.s
        _listing(s, self.odile, "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        _listing(s, self.bea, "Bea", "a kite owner", "a kite repairer")
        s.run_matchmaker()
        s.attack({self.odile})
        s.attack({self.bea})
        s.subscribe(self.bea)
        for slot, other in ((self.odile, "Bea"), (self.bea, "Odile")):
            self.assertNotIn(other, json.dumps(s.presenter_view({slot: "A"})))
        self.assertNotIn(SECRET, json.dumps(s.presenter_view({self.bea: "A"})))


if __name__ == "__main__":
    unittest.main()
