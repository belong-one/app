"""Signing in, over HTTP (belong/server.py with kept accounts, belong/accounts.py; SPEC §2, "Signing in"; TRUST.md #75
to #78, #80): each browser is a cookie jar of its own; the server's session is patched to one over a store in memory
(or in a temporary folder, for a restart). No network beyond loopback."""
from __future__ import annotations

import ast
import http.client
import json
import os
import re
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from belong import accounts, leaks, server
from belong.accounts import AccountStore
from belong.demo import DemoSession
from belong.schema import HIDDEN, SHOWN
from tests.helpers import born

ROOT = Path(__file__).resolve().parent.parent
SECRET = "Quillmoor Ltd"  # a hidden value of one browser's listing, which no other browser may ever see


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

    def sign_up(self, label="A", name="Odile", number=None):
        """An account through the text-message door (a made-up number), signed in on this browser under the label."""
        number = number or f"+1{200 + secrets.randbelow(800)}55501{secrets.randbelow(100):02d}"  # set aside for fiction
        status, out = self.post("/api/sms_start", {"slot": label, "number": number})
        assert status == 200, out
        status, out = self.post("/api/sign_up", {"slot": label, "door": "sms", "name": name, "birthday": born(34),
                                                 "gender": "woman",
                                                 "proof": {"number": number, "code": out["door"]["code"]}})
        assert status == 200, out
        return out

    def listing(self, label, name, seeking, offering, hidden=None):
        """A live listing on this browser's phone: its id."""
        status, out = self.post("/api/new_listing", {"slot": label})
        assert status == 200, out
        lid = out["phones"][label]["current"]
        rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                {"first_name": name, "country": "France", "city": "Lyon", "seeking": seeking,
                 "offering": offering}.items()]
        if hidden:
            rows.append({"key": "employer", "value": hidden, "visibility": HIDDEN})
        status, out = self.post("/api/submit", {"slot": label, "listing_id": lid, "listing": {
            "intent_text": f"Looking for {seeking} in Lyon.", "exactness": 0.6, "fields": rows}})
        assert status == 200, out
        return lid


class Served(unittest.TestCase):
    """A server over a fresh session with kept accounts for each test."""

    def setUp(self):
        self.store = AccountStore(":memory:")
        self.key = secrets.token_bytes(32)
        self.session = DemoSession(seed=7, agent=None, store=self.store, account_key=self.key)
        self.session.run_inline = True
        self.patches = [mock.patch.object(server, "SESSION", self.session),
                        mock.patch.dict(os.environ, {"BELONG_PASSWORD": "", "BELONG_HOSTS": "",
                                                     "BELONG_BEHIND_PROXY": "", "BELONG_REQUIRE_PASSWORD": ""}),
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


class Cookies(Served):
    def test_sign_up_sets_a_private_cookie(self):
        b = self.browser()
        b.sign_up("A")
        cookie = next(c for c in b.set_cookies if c.startswith("belong_a_A="))
        for part in ("HttpOnly", "SameSite=Strict", "Path=/", f"Max-Age={30 * 86400}"):
            self.assertIn(part, cookie)
        self.assertNotIn("Secure", cookie)
        token = cookie.split(";")[0].split("=", 1)[1]
        self.assertGreaterEqual(len(token), 43)
        self.assertNotIn(token, "\n".join(self.store._db.iterdump()))
        # Over https, behind the server's own proxy: the __Host- prefix and Secure.
        with mock.patch.dict(os.environ, {"BELONG_BEHIND_PROXY": "1"}):
            s = self.browser(headers={"X-Forwarded-Proto": "https"})
            s.sign_up("A", "Bea")
            cookie = next(c for c in s.set_cookies if c.startswith("__Host-belong_a_A="))
            self.assertIn("; Secure", cookie)
            self.assertEqual(s.get("/api/state?phone=A")[1]["phones"]["A"]["name"], "Bea")

    def test_strict_cookie_parser_survives_junk(self):
        b = self.browser()
        b.sign_up("A")
        b.jar = {'junk"': "x", **b.jar, "bad": "a,b", "x": "<script>"}
        status, out = b.get("/api/state?phone=A")
        self.assertEqual(status, 200)
        self.assertEqual(out["phones"]["A"]["name"], "Odile")

    def test_planted_cookie_replaced_on_sign_in(self):
        b = self.browser()
        b.jar["belong_a_A"] = "planted" + "x" * 40
        self.assertEqual(b.get("/api/state?phone=A")[1]["phones"]["A"]["account"], False)
        self.assertNotIn("belong_a_A", b.jar)  # a cookie that signs nobody in is cleared
        b.sign_up("A")
        self.assertEqual(b.get("/api/state?phone=A")[1]["phones"]["A"]["name"], "Odile")

    def test_dead_cookie_cleared(self):
        b = self.browser()
        b.sign_up("A")
        token = b.jar["belong_a_A"]
        self.store.end_session(token)
        b.get("/api/state")
        self.assertTrue(any(c.startswith("belong_a_A=;") and "Max-Age=0" in c for c in b.set_cookies))

    def test_security_headers(self):
        b = self.browser()
        for path in ("/demo", "/api/state", "/demo/admin"):
            b.get(path)
            self.assertIn("frame-ancestors 'self'", b.last_headers.get("Content-Security-Policy", ""))
            self.assertIn("object-src 'none'", b.last_headers["Content-Security-Policy"])
            self.assertEqual(b.last_headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(b.last_headers.get("Referrer-Policy"), "no-referrer")


class Hosts(Served):
    def test_unknown_host_421(self):
        b = self.browser(host="evil.example")
        self.assertEqual(b.get("/api/state")[0], 421)
        self.assertEqual(b.post("/api/verify", {"slot": "A"})[0], 421)
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "belong.example.org", "BELONG_DEMO_HOSTS": "belong.example.org"}):
            self.assertEqual(self.browser(host="belong.example.org").get("/api/state")[0], 200)
        self.assertEqual(self.browser(host=f"localhost:{self.port}").get("/api/state")[0], 200)

    def test_plain_http_lan_host_works(self):
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "192.168.1.20", "BELONG_DEMO_HOSTS": "192.168.1.20"}):
            b = self.browser(host=f"192.168.1.20:{self.port}",
                             headers={"Origin": f"http://192.168.1.20:{self.port}"})
            b.headers.pop("Sec-Fetch-Site", None)
            b.sign_up("A")
            self.assertEqual(b.get("/api/state?phone=A")[1]["phones"]["A"]["name"], "Odile")

    def test_forwarded_proto_ignored_without_proxy(self):
        b = self.browser(headers={"X-Forwarded-Proto": "https"})
        b.sign_up("A")
        self.assertIn("belong_a_A", b.jar)  # not __Host-: the header is believed only behind the proxy
        self.assertFalse(any("Secure" in c for c in b.set_cookies))

    def test_cross_site_post_refused(self):
        b = self.browser()
        b.sign_up("A")
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            self.assertEqual(b.post("/api/new_listing", {"slot": "A"}, headers=headers)[0], 403)
        c = self.browser()
        c.jar = dict(b.jar)
        c.request("POST", "/api/new_listing", {"slot": "A"}, headers={"Sec-Fetch-Site": "same-origin"})
        status, _ = self._raw_post(c.jar, {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self._raw_post(c.jar, {})  # no Origin, no Sec-Fetch-Site, but an account cookie
        self.assertEqual(status, 403)
        status, _ = self._raw_post({}, {})  # a plain client with no cookies still works
        self.assertEqual(status, 401)

    def _raw_post(self, jar, headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json", **headers}
        if jar:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
        c.request("POST", "/api/new_listing", b'{"slot": "A"}', h)
        r = c.getresponse()
        out = r.status, r.read()
        c.close()
        return out


class Phones(Served):
    def test_a_phone_link_alone_cannot_act_or_see_an_account(self):
        b = self.browser()
        b.sign_up("A")
        lid = b.listing("A", "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        slot = next(iter(self.session.slots))
        other = self.browser()
        status, out = other.get("/api/state?phone=A")
        self.assertEqual(out["phones"]["A"]["account"], False)  # A in another browser is its own title screen
        for label in (slot, "c1", "Z"):
            self.assertEqual(other.get(f"/api/state?phone={label}")[0], 404)
            status, out = other.post("/api/delete_listing", {"slot": label, "listing_id": lid})
            self.assertEqual((status, out["error"]), (404, "No such phone."))
        self.assertEqual(other.post("/api/delete_listing", {"slot": "A", "listing_id": lid})[0], 401)
        self.assertIn(lid, self.session.board)
        status, out = other.get("/api/state")
        self.assertNotIn(SECRET, json.dumps(out))
        self.assertNotIn("Odile", json.dumps(out))

    def test_two_labels_hold_two_accounts_in_one_browser(self):
        b = self.browser()
        b.sign_up("A", "Odile")
        b.sign_up("B", "Bea")
        _, out = b.get("/api/state")
        self.assertEqual((out["phones"]["A"]["name"], out["phones"]["B"]["name"]), ("Odile", "Bea"))
        self.assertEqual(b.get("/api/state?phone=B")[1]["phones"]["B"]["slot"], "B")
        self.assertEqual(b.post("/api/settings", {"slot": "A", "settings": {"always_close": True}})[0], 200)
        _, out = b.get("/api/state")
        self.assertTrue(out["phones"]["A"]["settings"]["always_close"])
        self.assertFalse(out["phones"]["B"]["settings"]["always_close"])

    def test_restart_keeps_the_account_not_its_listings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "belong.db"
            first = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            first.run_inline = True
            with mock.patch.object(server, "SESSION", first):
                b = self.browser()
                b.sign_up("A")
                b.listing("A", "Odile", "a kite repairer", "a kite owner")
                b.post("/api/settings", {"slot": "A", "settings": {"always_close": True}})
            first.store.close()
            again = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            with mock.patch.object(server, "SESSION", again):
                _, out = b.get("/api/state?phone=A")
                phone = out["phones"]["A"]
                self.assertEqual((phone["name"], phone["account"], phone["listings"]), ("Odile", True, []))
                self.assertTrue(phone["settings"]["always_close"])
                self.assertFalse(self.browser().get("/api/state?phone=A")[1]["phones"]["A"]["account"])
            again.store.close()

    def test_ids_never_leave_the_store(self):
        b = self.browser()
        b.sign_up("A")
        a = b.listing("A", "Odile", "a kite repairer", "a kite owner")
        b.sign_up("B", "Bea")
        c = b.listing("B", "Bea", "a sailing crew", "a boat")
        ids = [r[0] for r in self.store._db.execute("SELECT id FROM accounts")]
        texts = [json.dumps(b.get("/api/state")[1]), json.dumps(b.get("/api/trust/receipts")[1]),
                 json.dumps(self.session.events), json.dumps(b.post("/api/match")[1])]
        for aid in ids:
            for text in texts:
                self.assertNotIn(aid, text)
        self.assertNotEqual(a[:4], c[:4])
        self.assertTrue(a.startswith("L") and c.startswith("L"))

    def test_actions_refuse_another_accounts_ids(self):
        owner, thief = self.browser(), self.browser()
        owner.sign_up("A", "Odile")
        lid = owner.listing("A", "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        thief.sign_up("A", "Mallory")
        mine = thief.listing("A", "Mallory", "a kite owner", "a kite repairer")
        self.session.run_matchmaker()
        intro = next(iter(self.session.intros), "i-none")
        before = json.dumps(owner.get("/api/state?phone=A")[1]["phones"]["A"]["listings"])
        for name in server.ACTIONS:
            if name in server.PRESENTER or name in server.ANONYMOUS or name in ("hand_back",):
                continue
            body = {"slot": "A", "listing_id": lid, "intro_id": intro, "id": lid, "question_id": "broaden",
                    "listing": {"intent_text": "x", "fields": []}, "draft": {}, "text": "hello", "yes": True,
                    "active": False, "prefs": {"notify_close": True}, "keys": [], "visibility": SHOWN,
                    "settings": {}, "name": "Mallory", "key": "seeking", "value": "x", "values": ["x"]}
            if name in ("message", "decide", "react") and intro in {
                    i for l in self.session.slots[thief_slot(self.session, "Mallory")].listings for i in l.intro_ids}:
                continue  # an introduction both share is theirs too
            status, out = thief.post(f"/api/{name}", body)
            self.assertNotIn(SECRET, json.dumps(out), name)
        after = json.dumps(owner.get("/api/state?phone=A")[1]["phones"]["A"]["listings"])
        self.assertEqual(json.loads(before)[0]["id"], json.loads(after)[0]["id"])
        self.assertIn(lid, self.session.board)
        self.assertTrue(self.session.board.listing(lid).active)
        self.assertIn(mine, self.session.board)


def thief_slot(session, name):
    return next(s for s, st in session.slots.items() if st.name == name)


class Presenter(Served):
    def test_every_reply_is_filtered(self):
        one, two = self.browser(), self.browser()
        one.sign_up("A", "Odile")
        lid = one.listing("A", "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        one.post("/api/match")
        two.sign_up("B", "Bea")
        replies = [two.get("/api/state")[1], two.post("/api/new_listing", {"slot": "B"})[1],
                   two.post("/api/new_listing", {"slot": "A"})[1], two.post("/api/match")[1],
                   two.post("/api/attack")[1], two.post("/api/delete_listing", {"slot": "B", "listing_id": "x"})[1],
                   two.get("/api/state?phone=s0")[1], two.post("/api/nothing", {})]
        for out in replies:
            text = json.dumps(out)
            for secret in (SECRET, "Odile", lid):
                self.assertNotIn(secret, text)
        self.assertIn(SECRET, json.dumps(one.get("/api/state")[1]))  # the presenter sees their own

    def test_events_filtered_then_sliced(self):
        one, two = self.browser(), self.browser()
        one.sign_up("A", "Odile")
        one.post("/api/settings", {"slot": "A", "settings": {"always_close": True}})
        mine = [e for e in one.get("/api/state")[1]["room"]["events"] if "Odile" in e["title"]]
        self.assertTrue(mine)
        two.sign_up("A", "Bea")
        for _ in range(80):  # Bea's activity floods the log
            two.post("/api/settings", {"slot": "A", "settings": {"always_close": True}})
            two.post("/api/settings", {"slot": "A", "settings": {"always_close": False}})
        events = one.get("/api/state")[1]["room"]["events"]
        self.assertTrue(any("Odile" in e["title"] for e in events), "others' activity pushed hers out")
        self.assertFalse(any("Bea" in json.dumps(e) for e in events))
        self.assertEqual([e["n"] for e in events], list(range(events[0]["n"], events[0]["n"] + len(events))))
        self.assertFalse(any(re.fullmatch(r"s[0-9a-f]{14}", s) for e in events for s in e["slots"]))

    def test_matchmaker_runs_and_counts_never_in_a_browsers_view(self):
        """With kept accounts no browser gets matching internals (TRUST.md #170): no Matchmaker run, no line of its own
        work, no Matchmaker state, no board or audit counts, no crowd count, whoever's pairs they are."""
        one, two = self.browser(), self.browser()
        one.sign_up("A", "Odile")
        one.listing("A", "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        two.sign_up("A", "Bea")
        two.listing("A", "Bea", "a kite owner", "a kite repairer")
        self.session.run_matchmaker()
        ran = [e for e in self.session.events if e["title"] == "Matchmaker ran"]
        both = [p for e in ran for p in e["payload"] if "Odile" in p["pair"] and "Bea" in p["pair"]]
        self.assertTrue(both, "the two phones were proposed to each other")
        self.assertIn("matchmaker", self.session.room_state())  # the presenter's view without labels keeps them
        for b in (one, two):
            room = b.get("/api/state")[1]["room"]
            self.assertEqual(leaks.browser_view_problems(room), [])
            self.assertFalse(any(e["kind"] == "inside" for e in room["events"]))
            for key in ("matchmaker", "matchmaker_last_run", "listings"):
                self.assertNotIn(key, room)
            self.assertNotIn("checked", room["leak_report"])
            self.assertFalse(any("crowd" in f or "usable" in f for l in room["inside"] for f in l["fields"]))

    def test_leak_findings_counted_for_others(self):
        one, two = self.browser(), self.browser()
        one.sign_up("A", "Odile")
        lid = one.listing("A", "Odile", "a kite repairer", "a kite owner")
        two.sign_up("A", "Bea")
        theirs = two.listing("A", "Bea", "a sailing crew", "a boat")
        report = {"ok": False, "checked": {}, "findings": [{"audit": "A1", "detail": f"listing {lid} leaked"},
                                                           {"audit": "A2", "detail": f"listing {theirs} leaked"}]}
        with mock.patch.object(self.session, "_leak_report", return_value=report):
            self.session._audit = (None, None)
            seen = one.get("/api/state")[1]["room"]["leak_report"]
        self.assertEqual([f["audit"] for f in seen["findings"]], ["A1"])
        self.assertEqual(seen["others"], "1 finding about other people's listings")
        self.assertNotIn(theirs, json.dumps(seen))

    def test_attack_uses_only_own_listings(self):
        one, two = self.browser(), self.browser()
        one.sign_up("A", "Odile")
        one.listing("A", "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        two.sign_up("A", "Bea")
        theirs = two.listing("A", "Bea", "a sailing crew", "a boat")
        status, out = two.post("/api/attack")
        self.assertEqual(status, 200)
        new = [e for e in self.session.events if "compromised" in e["title"] or e["title"].startswith("Blocked")]
        self.assertTrue(new)
        self.assertFalse(any("Odile" in json.dumps(e) for e in new))
        self.assertTrue(any("Bea" in e["title"] for e in new))
        self.assertNotIn("Bea", json.dumps(one.get("/api/state")[1]["room"]["events"]))
        self.assertIn(theirs, self.session.board)

    def test_every_event_naming_a_person_is_tagged(self):
        """Static: every presenter log line in demo.py is tagged with the phones it names (slots=, or pairs= for a
        payload of pairs), except the few whose title names nobody."""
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
        # And at run time: two browsers through sign-up, a listing, a match, an attack and a message, then no line in
        # one browser's view names the other's person.
        one, two = self.browser(), self.browser()
        one.sign_up("A", "Odile")
        one.listing("A", "Odile", "a kite repairer", "a kite owner", hidden=SECRET)
        two.sign_up("A", "Bea")
        two.listing("A", "Bea", "a kite owner", "a kite repairer")
        one.post("/api/match")
        one.post("/api/attack")
        two.post("/api/attack")
        two.post("/api/subscribe", {"slot": "A"})
        two.post("/api/channel_address", {"slot": "A", "address": "bea@example.com"})
        for b, other in ((one, "Bea"), (two, "Odile")):
            text = json.dumps(b.get("/api/state")[1]["room"])
            self.assertNotIn(other, text)
        self.assertNotIn(SECRET, json.dumps(two.get("/api/state")[1]))


class TakeOvers(Served):
    def persona(self):
        return next(pid for pid in sorted(self.session.personas) if pid in self.session.board
                    and self.session.board.listing(pid).owner == pid)

    def test_take_over_bound_to_its_browser(self):
        one, two = self.browser(), self.browser()
        pid = self.persona()
        status, out = one.post("/api/take_over", {"persona_id": pid})
        self.assertEqual((status, out["slot"]), (200, pid))
        self.assertIn(pid, one.get("/api/state")[1]["phones"])
        self.assertEqual(one.get(f"/api/state?phone={pid}")[0], 200)
        self.assertEqual(two.get(f"/api/state?phone={pid}")[0], 404)
        self.assertNotIn(pid, two.get("/api/state")[1]["phones"])
        self.assertEqual(two.post("/api/message", {"slot": pid, "intro_id": "x", "text": "hi"})[0], 404)
        self.assertEqual(one.post("/api/take_over", {"persona_id": pid})[0], 200)  # the same browser again
        self.assertEqual(one.post("/api/hand_back", {"slot": pid})[0], 200)
        self.assertEqual(one.get(f"/api/state?phone={pid}")[0], 404)

    def test_take_over_held_elsewhere_refused(self):
        one, two = self.browser(), self.browser()
        pid = self.persona()
        one.post("/api/take_over", {"persona_id": pid})
        status, out = two.post("/api/take_over", {"persona_id": pid})
        self.assertEqual((status, out["error"]), (400, "Someone else has taken over this person."))
        self.assertEqual(two.post("/api/hand_back", {"slot": pid})[0], 404)


class Sessions(Served):
    def test_log_out_ends_this_session(self):
        b = self.browser()
        b.sign_up("A")
        token = b.jar["belong_a_A"]
        aid = self.store.session(token, self.session._real_now(), 30, 180)[0]
        self.store.add_passkey(aid, "cred", b"k", 1, -8, 0, "Phone", "2026-11-15")  # so it isn't deleted
        status, out = b.post("/api/account/logout", {"slot": "A"})
        self.assertEqual((status, out["account_deleted"]), (200, False))
        self.assertNotIn("belong_a_A", b.jar)
        self.assertFalse(out["phones"]["A"]["account"])
        self.assertIsNone(self.store.session(token, self.session._real_now(), 30, 180)[0])
        self.assertIsNotNone(self.store.get(aid))

    def test_log_out_deletes_an_orphan(self):
        b = self.browser()
        b.sign_up("A")
        b.listing("A", "Odile", "a kite repairer", "a kite owner")
        self.assertEqual(self.store.count(), 1)
        status, out = b.post("/api/account/logout", {"slot": "A"})
        self.assertEqual((status, out["account_deleted"]), (200, True))
        self.assertEqual(self.store.count(), 0)
        self.assertEqual(self.session.slots, {})

    def test_log_out_everywhere(self):
        one, two = self.browser(), self.browser()
        one.sign_up("A")
        two.jar = dict(one.jar)  # the same account signed in on another device (a copied session, for the test)
        aid = self.store.session(one.jar["belong_a_A"], self.session._real_now(), 30, 180)[0]
        status, out = one.post("/api/account/logout_all", {"slot": "A"})
        self.assertEqual(status, 200)
        self.assertFalse(two.get("/api/state?phone=A")[1]["phones"]["A"]["account"])
        self.assertIsNone(self.store.get(aid))  # no session, passkey or address left: deleted

    def test_reset_logs_out_this_browsers_labels(self):
        b, other = self.browser(), self.browser()
        b.sign_up("A")
        b.sign_up("B", "Bea")
        other.sign_up("A", "Cleo")
        status, out = b.post("/api/reset")
        self.assertEqual(status, 200)
        self.assertEqual((out["phones"]["A"]["account"], out["phones"]["B"]["account"]), (False, False))
        self.assertEqual(self.store.count(), 1)  # Odile and Bea had no passkey or address: gone
        self.assertEqual(other.get("/api/state?phone=A")[1]["phones"]["A"]["name"], "Cleo")

    def test_delete_account_over_http(self):
        b = self.browser()
        b.sign_up("A")
        lid = b.listing("A", "Odile", "a kite repairer", "a kite owner")
        self.assertEqual(b.post("/api/account/delete", {"slot": "A"})[0], 400)  # it asks to confirm
        self.assertEqual(self.browser().post("/api/account/delete", {"slot": "A", "confirm": True})[0], 401)
        status, out = b.post("/api/account/delete", {"slot": "A", "confirm": True})
        self.assertEqual((status, out["account_deleted"]), (200, True))
        self.assertNotIn(lid, self.session.board)
        self.assertEqual(self.store.count(), 0)
        self.assertFalse(out["phones"]["A"]["account"])

    def test_delete_with_passkey_needs_confirmation(self):
        b = self.browser()
        b.sign_up("A")
        aid = self.store.session(b.jar["belong_a_A"], self.session._real_now(), 30, 180)[0]
        self.store.add_passkey(aid, "cred", b"k", 1, -8, 0, "Phone", "2026-11-15")
        status, _ = b.post("/api/account/delete", {"slot": "A", "confirm": True})
        self.assertEqual(status, 403)
        self.assertIsNotNone(self.store.get(aid))


class Channel(Served):
    def signup_by_email(self, b, address):
        """The message channel's sign-up through the ID check: the account and its channel label in this browser."""
        b.post("/api/channel/send", {"from": address, "to": "hello@belong.example", "subject": "Hi", "body": "Hello",
                                  "auth": "pass"})
        token = server.SESSION.channel.pending[address]["token"]
        status, out = b.post("/api/channel/signup", {"token": token, "name": "Maud", "birthday": born(41), "gender": "woman"})
        self.assertEqual(status, 200, out)
        return out

    def test_channel_account_is_stored_and_reached_through_it_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "belong.db"
            first = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            first.run_inline = True
            b = self.browser()
            with mock.patch.object(server, "SESSION", first):
                out = self.signup_by_email(b, "maud@example.com")
                self.assertEqual(out["slot"], "c1")
                self.assertEqual(b.get("/api/state?phone=c1")[1]["phones"]["c1"]["name"], "Maud")
                first.persist_accounts()
            first.store.close()
            again = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            again.run_inline = True
            self.assertEqual(again.store.count(), 1)  # kept: it has a confirmed address
            with mock.patch.object(server, "SESSION", again):
                result = again.channel.receive({"from": "maud@example.com", "to": "hello@belong.example",
                                             "subject": "Hi", "body": "Start a listing: a kite repairer in Lyon",
                                             "auth": {"spf": "pass", "dkim": "pass", "dmarc": "pass",
                                                      "domain": "example.com"}})
                self.assertEqual(result, "done")
                self.assertEqual(b.get("/api/state?phone=c1")[1]["phones"]["c1"]["name"], "Maud")
            again.store.close()

    def test_inbox_of_an_account_answers_like_a_free_one(self):
        b = self.browser()
        self.signup_by_email(b, "maud@example.com")
        mine = b.get("/api/channel?address=maud@example.com")[1]
        self.assertEqual(mine["slot"], "c1")
        self.assertTrue(mine["messages"])
        other = self.browser()
        theirs = other.get("/api/channel?address=maud@example.com")[1]
        free = other.get("/api/channel?address=nobody@example.com")[1]
        self.assertEqual({k: v for k, v in theirs.items() if k != "address"},
                         {k: v for k, v in free.items() if k != "address"})
        sent = len(self.session.channel.sent)
        held = other.post("/api/channel/send", {"from": "maud@example.com", "to": "hello@belong.example",
                                             "subject": "x", "body": "delete everything", "auth": "pass"})
        self.assertEqual(len(self.session.channel.sent), sent)  # nothing done or sent for anyone
        free = other.post("/api/channel/send", {"from": "nobody@example.com", "to": "hello@belong.example",
                                             "subject": "x", "body": "delete everything", "auth": "pass"})
        self.assertEqual(self.same_but_address(held, "maud@example.com"),
                         self.same_but_address(free, "nobody@example.com"))  # a held address answers as a free one
        self.assertEqual(held[1]["result"], "signup")
        # The stand-in link opens nothing, and the account's own inbox never shows what the other browser wrote.
        token = re.search(r"/signup/([0-9a-f]{32})", held[1]["messages"][-1]["body"]).group(1)
        self.assertEqual(other.post("/api/channel/signup", {"token": token, "name": "Eve", "birthday": born(30),
                                                         "gender": "woman"})[0], 400)
        self.assertNotIn("delete everything", json.dumps(b.get("/api/channel?address=maud@example.com")[1]))

    @staticmethod
    def same_but_address(reply, address):
        """A mail reply with its address and any sign-up link's token taken out."""
        text = json.dumps(reply).replace(address, "ADDRESS")
        return re.sub(r"/signup/[0-9a-f]{32}", "/signup/TOKEN", text)

    def test_a_sign_up_link_and_code_reach_only_the_browser_that_asked(self):
        victim, other = self.browser(), self.browser()
        victim.post("/api/channel/send", {"from": "vera@example.com", "to": "hello@belong.example", "subject": "Hi",
                                       "body": "Hello", "auth": "pass"})
        self.assertEqual(len(victim.get("/api/channel?address=vera@example.com")[1]["messages"]), 2)
        seen = other.get("/api/channel?address=vera@example.com")[1]
        self.assertEqual(seen["messages"], [])  # as for an address nobody wrote from
        token = self.session.channel.pending["vera@example.com"]["token"]
        status, out = other.post("/api/channel/signup", {"token": token, "name": "Eve", "birthday": born(30), "gender": "woman"})
        self.assertEqual(status, 400, out)  # the link works only in the browser that wrote for it
        self.assertEqual(other.post("/api/channel/sms", {"token": token, "number": "+447700900321"})[0], 400)
        # Writing from that address in another browser takes nothing over: the stand-in answer only.
        status, out = other.post("/api/channel/send", {"from": "vera@example.com", "to": "hello@belong.example",
                                                    "subject": "Hi", "body": "Hello", "auth": "pass"})
        self.assertEqual(out["result"], "signup")
        self.assertNotIn(token, json.dumps(out))
        self.assertNotIn(token, json.dumps(other.get("/api/channel?address=vera@example.com")[1]))
        self.assertEqual(self.session.channel.pending["vera@example.com"], {**self.session.channel.pending[
            "vera@example.com"], "token": token, "held": ["Hello"]})  # nothing of theirs is kept for Vera's agent
        self.assertEqual(len(victim.get("/api/channel?address=vera@example.com")[1]["messages"]), 2)
        status, out = victim.post("/api/channel/signup", {"token": token, "name": "Vera", "birthday": born(30), "gender": "woman"})
        self.assertEqual(status, 200, out)
        # A code an account asked for reaches only that account's browser.
        victim.sign_up("A", "Odile")
        self.assertEqual(victim.post("/api/channel_address", {"slot": "A", "address": "odile@example.com"})[0], 200)
        self.assertEqual(len(victim.get("/api/channel?address=odile@example.com")[1]["messages"]), 1)
        self.assertEqual(other.get("/api/channel?address=odile@example.com")[1]["messages"], [])

    def test_only_made_up_addresses_and_numbers(self):
        b = self.browser()
        status, out = b.post("/api/channel/send", {"from": "vera@realmail.com", "to": "hello@belong.example",
                                                "subject": "Hi", "body": "Hello", "auth": "pass"})
        self.assertEqual((status, out["error"]), (400, server.TEST_ONLY))
        self.assertEqual(self.session.channel.pending, {})
        b.sign_up("A")
        status, out = b.post("/api/channel_address", {"slot": "A", "address": "realperson@gmail.com"})
        self.assertEqual((status, out["error"]), (400, server.TEST_ONLY))
        self.assertEqual(self.session.channel.claims, {})
        real = "+447911123456"
        status, out = b.post("/api/sms_start", {"slot": "B", "number": real})
        self.assertEqual(status, 400, out)
        self.assertIn("made-up number", out["error"])
        status, out = b.post("/api/sign_up", {"slot": "B", "door": "sms", "name": "Bea", "birthday": born(30), "gender": "woman",
                                              "proof": {"number": real, "code": "123456"}})
        self.assertEqual(status, 400, out)
        self.assertIn("made-up number", out["error"])
        self.assertEqual(self.store.count(), 1)
        self.assertTrue(b.get("/api/state?phone=A")[1]["phones"]["A"]["signin"]["made_up_only"])

    def test_channel_phone_param_goes_through_resolve(self):
        b = self.browser()
        self.signup_by_email(b, "maud@example.com")
        slot = next(iter(self.session.slots))
        other = self.browser()
        self.assertEqual(other.get(f"/api/channel?phone={slot}")[0], 404)
        self.assertEqual(other.get("/api/channel?phone=c1")[0], 404)
        self.assertEqual(b.get("/api/channel?phone=c1")[0], 200)
        status, _ = other.post("/api/channel/send?phone=c1", {"from": "maud@example.com", "to": "hello@belong.example",
                                                           "subject": "x", "body": "y", "auth": "pass"})
        self.assertEqual(status, 400)


class Limits(Served):
    def test_account_creation_caps(self):
        self.session.set_plan_numbers({"accounts_per_hour": 2})
        b = self.browser()
        b.sign_up("A")
        b.sign_up("B", "Bea")
        c = self.browser()
        number = "+12025550142"
        code = c.post("/api/sms_start", {"slot": "A", "number": number})[1]["door"]["code"]
        status, out = c.post("/api/sign_up", {"slot": "A", "door": "sms", "name": "Cleo", "birthday": born(30),
                                              "gender": "woman", "proof": {"number": number, "code": code}})
        self.assertEqual((status, out["error"]), (400, accounts.Limits.REFUSED))
        self.assertEqual(self.store.count(), 2)

    def test_ip_never_stored(self):
        b = self.browser()
        b.sign_up("A")
        dump = "\n".join(self.store._db.iterdump())
        self.assertNotIn("127.0.0.1", dump)
        self.assertNotIn("Python-urllib", dump)


class Admin(Served):
    def test_admin_counts_floor(self):
        b = self.browser()
        b.sign_up("A")
        out = b.get("/api/admin")[1]
        self.assertEqual(out["stored"]["accounts"], "fewer than 20")
        self.assertEqual(out["stored"]["by_door"]["sms"], "fewer than 20")
        self.assertIn("counts", out)
        text = json.dumps(out)
        for secret in ["Odile"] + [r[0] for r in self.store._db.execute("SELECT id FROM accounts")]:
            self.assertNotIn(secret, text)
        self.assertEqual(server.floored({"a": 25, "b": 3}), {"a": 25, "b": "fewer than 20"})

    def test_one_sign_up_moves_no_admin_number_below_the_floor(self):
        """Watching /api/admin around one sign-up (or a sign-in seating a kept account) says nothing about it."""
        watcher, b = self.browser(), self.browser()
        before = watcher.get("/api/admin")[1]
        b.sign_up("A")
        b.post("/api/subscribe", {"slot": "A"})
        after = watcher.get("/api/admin")[1]
        for k in ("counts", "stored", "simulated"):
            self.assertEqual(before[k], after[k], k)

    def test_admin_counts_unchanged_without_store(self):
        plain = DemoSession(seed=7, agent=None)
        with mock.patch.object(server, "SESSION", plain):
            out = server.admin_state()
        # Belong staff's added words are on staff's own page alone, never the demo's panel.
        self.assertEqual(set(out), {"numbers", "ranges", "counts", "matchmaker"})
        self.assertIsInstance(out["matchmaker"], str)  # what runs the matching, in fixed words: no counts


try:
    from tests.passkey_helpers import HAVE_CRYPTOGRAPHY, Authenticator
except ImportError:  # pragma: no cover
    HAVE_CRYPTOGRAPHY = False


class PasskeysOff(Served):
    """Without the cryptography package the server runs, and every passkey endpoint says passkeys aren't available."""

    def test_without_the_package_every_endpoint_says_so(self):
        from belong import passkeys
        b = self.browser(host=f"localhost:{self.port}")
        b.sign_up("A")
        with mock.patch.object(passkeys, "_crypto", False):
            for name in sorted(server.PASSKEY_POSTS):
                status, out = b.post(f"/api/passkey/{name}", {"slot": "A"})
                self.assertEqual((status, out["error"]), (503, server.PASSKEYS_OFF), name)
            phone = b.get("/api/state?phone=A")[1]["phones"]["A"]
            self.assertFalse(phone["signin"]["available"])
            self.assertEqual(b.get("/api/state?phone=B")[1]["phones"]["B"]["signin"]["available"], False)


@unittest.skipUnless(HAVE_CRYPTOGRAPHY, "the cryptography package isn't installed here (CI installs it)")
class Passkeys(Served):
    """Passkeys over HTTP, on localhost (a secure context for passkeys), played by a software authenticator."""

    def browser(self, **kw):
        kw.setdefault("host", f"localhost:{self.port}")
        return Browser(self.port, **kw)

    @property
    def origin(self):
        return f"http://localhost:{self.port}"

    def account(self, b, label="A"):
        return self.store.session(b.jar[f"belong_a_{label}"], self.session._real_now(), 30, 180)[0]

    def add(self, b, auth, label="A", **kw):
        status, out = b.post("/api/passkey/register/options", {"slot": label})
        self.assertEqual(status, 200, out)
        answer = auth.register(out["passkey"], self.origin, **kw)
        return b.post("/api/passkey/register/finish", {"slot": label, **answer, "label": "Laptop"})

    def confirm(self, b, auth, label="A"):
        status, out = b.post("/api/passkey/confirm/options", {"slot": label})
        self.assertEqual(status, 200, out)
        status, out = b.post("/api/passkey/confirm/finish", {"slot": label, **auth.assert_(out["passkey"], self.origin)})
        self.assertEqual(status, 200, out)
        return out

    def sign_in(self, b, auth, label="A", **kw):
        status, out = b.post("/api/passkey/signin/options", {"slot": label})
        self.assertEqual(status, 200, out)
        return b.post("/api/passkey/signin/finish", {"slot": label, **auth.assert_(out["passkey"], self.origin, **kw)})

    def test_register_and_sign_in_from_another_browser(self):
        b = self.browser()
        b.sign_up("A")
        status, out = b.post("/api/passkey/register/options", {"slot": "A"})
        self.assertEqual(status, 200, out)
        opts = out["passkey"]
        self.assertEqual((opts["rp"]["id"], opts["attestation"]), ("localhost", "none"))
        self.assertEqual(opts["authenticatorSelection"]["userVerification"], "required")
        self.assertEqual(opts["user"]["name"], "Belong account")  # never the first name
        self.assertEqual(opts["user"]["displayName"], "Belong account")
        self.assertNotIn("Odile", json.dumps(opts))
        auth = Authenticator()
        status, out = b.post("/api/passkey/register/finish",
                             {"slot": "A", **auth.register(opts, self.origin), "label": "Laptop"})
        self.assertEqual(status, 200, out)
        keys = out["phones"]["A"]["signin"]["passkeys"]
        self.assertEqual([k["label"] for k in keys], ["Laptop"])
        # Another browser, another device's window: signs in with the passkey and gets the account.
        other = self.browser()
        self.assertFalse(other.get("/api/state?phone=A")[1]["phones"]["A"]["account"])
        status, out = self.sign_in(other, auth)
        self.assertEqual((status, out.get("signed_in")), (200, "A"), out)
        self.assertEqual(out["phones"]["A"]["name"], "Odile")
        self.assertNotEqual(other.jar["belong_a_A"], b.jar["belong_a_A"])  # a fresh token, never one reused
        self.assertEqual(self.store.passkey(keys[0]["id"])["sign_count"], 1)

    def test_username_sign_in_refuses_another_accounts_passkey(self):
        """TRUST #101: with a username, the options are the same as without (no credential hint, for a real name and an
        unknown one alike), and only a passkey of that account signs in; a username alone never does."""
        a, b = self.browser(), self.browser()
        a.sign_up("A", "Odile")
        b.sign_up("A", "Mia")
        a.post("/api/set_username", {"slot": "A", "username": "odile_rings"})
        b.post("/api/set_username", {"slot": "A", "username": "mia_rings"})
        auth_a, auth_b = Authenticator(), Authenticator()
        self.assertEqual(self.add(a, auth_a)[0], 200)
        self.assertEqual(self.add(b, auth_b)[0], 200)
        other = self.browser()
        replies = []
        for name in ("odile_rings", "nobody_here", "mia_rings"):
            status, out = other.post("/api/passkey/signin/options", {"slot": "B", "username": name})
            self.assertEqual(status, 200, out)
            replies.append({k: v for k, v in out["passkey"].items() if k != "challenge"})
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(replies[0]["allowCredentials"], [])
        # Odile's username with Mia's passkey: refused, and the browser isn't signed in.
        status, out = other.post("/api/passkey/signin/options", {"slot": "B", "username": "odile_rings"})
        status, out = other.post("/api/passkey/signin/finish", {"slot": "B", **auth_b.assert_(out["passkey"], self.origin)})
        self.assertEqual((status, out["error"]), (400, server.UNKNOWN_PASSKEY))
        self.assertFalse(out["phones"]["B"]["account"])
        # An unknown username: no passkey answers it.
        status, out = other.post("/api/passkey/signin/options", {"slot": "B", "username": "nobody_here"})
        status, out = other.post("/api/passkey/signin/finish", {"slot": "B", **auth_a.assert_(out["passkey"], self.origin)})
        self.assertEqual(status, 400)
        # Her own passkey with her username signs in.
        status, out = other.post("/api/passkey/signin/options", {"slot": "B", "username": "odile_rings"})
        status, out = other.post("/api/passkey/signin/finish", {"slot": "B", **auth_a.assert_(out["passkey"], self.origin)})
        self.assertEqual((status, out["phones"]["B"]["name"]), (200, "Odile"), out)
        self.assertEqual(out["phones"]["B"]["username"], "odile_rings")

    def test_passkey_sign_in_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "belong.db"
            first = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            first.run_inline = True
            b, auth = self.browser(), Authenticator(alg=-8)
            with mock.patch.object(server, "SESSION", first):
                b.sign_up("A")
                self.assertEqual(self.add(b, auth)[0], 200)
            first.store.close()
            again = DemoSession(seed=7, agent=None, store=AccountStore(path), account_key=self.key)
            again.run_inline = True
            with mock.patch.object(server, "SESSION", again):
                status, out = self.sign_in(self.browser(), auth, "B")
                self.assertEqual((status, out["phones"]["B"]["name"]), (200, "Odile"), out)
            again.store.close()

    def test_refusals_over_http(self):
        b = self.browser()
        b.sign_up("A")
        auth = Authenticator()
        # Wrong rpId, no user verification: refused.
        for kw in ({"rp_id": "elsewhere.test"}, {"flags": 0x41}):
            status, out = self.add(b, auth, **kw)
            self.assertEqual(status, 400, kw)
        # Wrong origin: refused, and the challenge is used up by that answer.
        status, out = b.post("/api/passkey/register/options", {"slot": "A"})
        answer = auth.register(out["passkey"], "http://elsewhere.test")
        self.assertEqual(b.post("/api/passkey/register/finish", {"slot": "A", **answer})[0], 400)
        good = auth.register(out["passkey"], self.origin)
        status, out = b.post("/api/passkey/register/finish", {"slot": "A", **good})
        self.assertEqual((status, out["error"]), (400, server.EXPIRED))  # one answer per challenge, right or wrong
        self.assertEqual(self.add(b, auth)[0], 200)
        # Signing in: an unknown passkey, a replayed answer, a bad signature, a counter going back.
        other = self.browser()
        status, out = self.sign_in(other, Authenticator())
        self.assertEqual((status, out["error"]), (400, server.UNKNOWN_PASSKEY))
        status, opts = other.post("/api/passkey/signin/options", {"slot": "A"})
        answer = auth.assert_(opts["passkey"], self.origin)
        self.assertEqual(other.post("/api/passkey/signin/finish", {"slot": "A", **answer})[0], 200)
        status, out = other.post("/api/passkey/signin/finish", {"slot": "A", **answer})
        self.assertEqual((status, out["error"]), (400, server.EXPIRED))
        self.assertEqual(self.sign_in(self.browser(), auth, tamper=True)[0], 400)
        status, out = self.sign_in(self.browser(), auth, count=1)
        self.assertEqual(status, 400)
        self.assertIn("copy", out["error"])
        # Another browser's challenge can't be answered from this one.
        status, opts = other.post("/api/passkey/signin/options", {"slot": "B"})
        thief = self.browser()
        status, out = thief.post("/api/passkey/signin/finish",
                                 {"slot": "B", **auth.assert_(opts["passkey"], self.origin)})
        self.assertEqual((status, out["error"]), (400, server.EXPIRED))
        self.assertFalse(out["phones"]["B"]["account"])

    def test_passkeys_need_a_secure_context(self):
        b = self.browser(host=f"127.0.0.1:{self.port}")  # an IP address, never an rpId
        b.sign_up("A")
        status, out = b.post("/api/passkey/register/options", {"slot": "A"})
        self.assertEqual((status, out["error"]), (400, server.PASSKEYS_NEED))
        self.assertFalse(out["phones"]["A"]["signin"]["rp_ok"])
        with mock.patch.dict(os.environ, {"BELONG_HOSTS": "belong.test", "BELONG_DEMO_HOSTS": "belong.test"}):
            plain = self.browser(host="belong.test")  # a name, but plain http: not a secure context
            self.assertEqual(plain.post("/api/passkey/signin/options", {"slot": "A"})[1]["error"], server.PASSKEYS_NEED)
            with mock.patch.dict(os.environ, {"BELONG_BEHIND_PROXY": "1"}):
                https = self.browser(host="belong.test", headers={"X-Forwarded-Proto": "https"})
                status, out = https.post("/api/passkey/signin/options", {"slot": "A"})
                self.assertEqual((status, out["passkey"]["rpId"]), (200, "belong.test"))

    def test_adding_second_passkey_needs_confirmation(self):
        b = self.browser()
        b.sign_up("A")
        first, second = Authenticator(), Authenticator(alg=-8)
        self.assertEqual(self.add(b, first)[0], 200)
        status, out = b.post("/api/passkey/register/options", {"slot": "A"})
        self.assertEqual((status, out["error"]), (403, server.CONFIRM_FIRST))
        out = self.confirm(b, first)
        self.assertTrue(out["phones"]["A"]["signin"]["confirmed"])
        self.assertEqual(self.add(b, second)[0], 200)
        self.assertEqual(len(self.store.passkeys_of(self.account(b))), 2)
        # A confirmation is for its own session: another browser signed in to the account isn't confirmed by it.
        other = self.browser()
        self.assertEqual(self.sign_in(other, second)[0], 200)
        self.assertEqual(other.post("/api/passkey/register/options", {"slot": "A"})[0], 403)

    def test_remove_and_rename(self):
        b = self.browser()
        b.sign_up("A")
        auth = Authenticator()
        out = self.add(b, auth)[1]
        cred = out["phones"]["A"]["signin"]["passkeys"][0]["id"]
        status, out = b.post("/api/passkey/rename", {"slot": "A", "id": cred, "label": "  Work\nlaptop  "})
        self.assertEqual(out["phones"]["A"]["signin"]["passkeys"][0]["label"], "Work laptop")
        self.assertEqual(b.post("/api/passkey/remove", {"slot": "A", "id": cred})[0], 403)
        # Another account can't rename or remove it.
        other = self.browser()
        other.sign_up("A", "Bea")
        self.assertEqual(other.post("/api/passkey/rename", {"slot": "A", "id": cred, "label": "Mine"})[0], 404)
        self.confirm(b, auth)
        status, out = b.post("/api/passkey/remove", {"slot": "A", "id": cred})
        self.assertEqual(status, 200)
        self.assertEqual(out["phones"]["A"]["signin"]["passkeys"], [])

    def test_passkey_change_written_to_main_chat(self):
        b = self.browser()
        b.sign_up("A")
        auth = Authenticator()
        out = self.add(b, auth)[1]
        chat = [m["text"] for m in out["phones"]["A"]["main_chat"]]
        self.assertTrue(any(t.startswith("A passkey was added on ") for t in chat), chat)
        self.confirm(b, auth)
        cred = out["phones"]["A"]["signin"]["passkeys"][0]["id"]
        out = b.post("/api/passkey/remove", {"slot": "A", "id": cred})[1]
        chat = [m["text"] for m in out["phones"]["A"]["main_chat"]]
        self.assertTrue(any(t.startswith("A passkey was removed on ") for t in chat), chat)

    def test_delete_with_passkey_after_confirmation(self):
        b = self.browser()
        b.sign_up("A")
        auth = Authenticator()
        self.add(b, auth)
        aid = self.account(b)
        self.assertEqual(b.post("/api/account/delete", {"slot": "A", "confirm": True})[0], 403)
        self.confirm(b, auth)
        status, out = b.post("/api/account/delete", {"slot": "A", "confirm": True})
        self.assertEqual((status, out["account_deleted"]), (200, True))
        self.assertIsNone(self.store.get(aid))
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM passkeys").fetchone()[0], 0)
        self.assertEqual(self.session.challenges.outstanding(), 0)
        self.assertEqual(self.sign_in(self.browser(), auth)[1]["error"], server.UNKNOWN_PASSKEY)

    def test_one_account_one_label_per_browser(self):
        b = self.browser()
        b.sign_up("A")
        auth = Authenticator()
        self.add(b, auth)
        status, out = self.sign_in(b, auth, "B")
        self.assertEqual((status, out["error"]), (400, "This account is already open on phone A."))
        self.assertFalse(out["phones"]["B"]["account"])

    def test_sign_in_replaces_the_labels_old_session(self):
        b, other = self.browser(), self.browser()
        b.sign_up("A")
        auth = Authenticator()
        self.add(b, auth)
        other.sign_up("A", "Bea")
        old = other.jar["belong_a_A"]
        status, out = self.sign_in(other, auth)
        self.assertEqual((status, out["phones"]["A"]["name"]), (200, "Odile"))
        self.assertIsNone(self.store.session(old, self.session._real_now(), 30, 180)[0])

    def test_only_a_phones_own_passkeys_are_listed(self):
        one, two = self.browser(), self.browser()
        one.sign_up("A")
        two.sign_up("A", "Bea")
        self.add(one, Authenticator())
        self.assertEqual(two.get("/api/state?phone=A")[1]["phones"]["A"]["signin"]["passkeys"], [])
        self.assertNotIn("Laptop", json.dumps(two.get("/api/state")[1]))


if __name__ == "__main__":
    unittest.main()
