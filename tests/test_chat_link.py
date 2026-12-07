"""Chat links (TRUST.md #166): the person's own AI asks Belong's MCP for a link to one of their connections
(connected.Tools chat_link, DemoSession.chat_link_issue, Warden.exit_chat_link), which opens once, in one browser,
without signing in (chat_link_open: the link's secret spent, its window's own secret in a session cookie), shows that
one chat alone (talk_state) and sends through the person's own Send (talk_send), until its window goes quiet for
TALK_GRACE, the board is reset or the two are no longer connected. Every link handed out is audited (leaks A31) and
every window reply too (A26). An in-process MCP client and an in-process server: no network."""
from __future__ import annotations

import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from belong import demo as demo_module, leaks, server
from belong.warden import CHAT_LINK_NOTE
from tests.mcp_helpers import ISSUER, Client, new_session
from tests.test_connected import kiln


def secret_of(link: str) -> str:
    return re.fullmatch(re.escape(ISSUER) + r"/talk/([A-Za-z0-9_-]{43})", link).group(1)


class Links(unittest.TestCase):
    """Two accounts whose AIs list the same thing, matched; connected unless a test says otherwise."""

    def setUp(self):
        s = self.s = new_session(people=0)
        self.a, self.b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        la = self.a.data("save_listing", kiln(hidden_near="Ribeira", faith="Quaker"))["listing"]["listing_id"]
        lb = self.b.data("save_listing", kiln(hidden_near="Foz", faith="Shaker"))["listing"]["listing_id"]
        self.a.data("start_matching", {"listing_id": la})
        self.b.data("start_matching", {"listing_id": lb})
        with s.lock:
            s.run_matchmaker()
        self.ma = next(m["match_id"] for m in self.a.data("matches")["matches"]
                       if m["listing_id"] == la and m["other_shown"].get("first_name") == "Pia")
        self.mb = next(m["match_id"] for m in self.b.data("matches")["matches"]
                       if m["listing_id"] == lb and m["other_shown"].get("first_name") == "Odile")

    def connect(self):
        self.a.data("answer", {"match_id": self.ma, "answer": "yes"})
        self.b.data("answer", {"match_id": self.mb, "answer": "yes"})

    def link(self) -> str:
        out = self.a.call("chat_link", {"match_id": self.ma})
        self.assertFalse(out.get("isError"), out)
        reply = out["structuredContent"]
        self.assertEqual(set(reply), {"match_id", "link", "note"})
        self.assertEqual((reply["match_id"], reply["note"]), (self.ma, CHAT_LINK_NOTE))
        return reply["link"]

    def findings(self, audit):
        with self.s.lock:
            return [f for f in self.s._leak_report()["findings"] if f["audit"] == audit]

    def test_opens_once_shows_that_one_chat_and_sends_as_the_person(self):
        self.connect()
        self.b.data("send_message", {"match_id": self.mb, "text": "Saturday firing?"})
        secret = secret_of(self.link())
        with self.s.lock:
            window = self.s.chat_link_open(secret)
            self.assertIsNotNone(window)
            self.assertIsNone(self.s.chat_link_open(secret))  # spent: never a second browser
            state = self.s.talk_state(*window)
            self.assertEqual(set(state), {"name", "thread", "typing"})
            self.assertEqual(state["name"], "Pia")
            self.assertEqual([m["text"] for m in state["thread"]], ["Saturday firing?"])
            self.s.talk_send(*window, "Yes, see you then")
        theirs = self.b.data("thread", {"match_id": self.mb})["match"]["thread"]
        self.assertEqual((theirs[-1]["text"], theirs[-1]["from_me"]), ("Yes, see you then", False))
        blob = json.dumps(state)
        for hidden in ("Foz", "Shaker", "Ribeira", "Quaker"):
            self.assertNotIn(hidden, blob)
        self.assertEqual(self.findings("A31"), [])
        self.assertEqual(self.findings("A26"), [])
        self.assertEqual(self.findings("A20"), [])

    def test_only_for_a_connection_of_their_own(self):
        out = self.a.call("chat_link", {"match_id": self.ma})  # not connected yet
        self.assertTrue(out["isError"])
        self.connect()
        out = self.a.call("chat_link", {"match_id": "i9999"})  # none of theirs: missing, whosever it is
        self.assertEqual(out["content"], [{"type": "text", "text": "No such match."}])
        with self.s.lock:
            self.assertEqual(self.s.chat_links_out, [])

    def test_ends_when_its_window_goes_quiet_on_a_reset_and_once_unconnected(self):
        self.connect()
        clock = [1000.0]
        with mock.patch.object(demo_module.time, "monotonic", lambda: clock[0]):
            secret = secret_of(self.link())
            clock[0] += demo_module.TALK_OPEN_WITHIN + 1
            with self.s.lock:
                self.assertIsNone(self.s.chat_link_open(secret))  # not opened in time
            secret = secret_of(self.link())
            with self.s.lock:
                window = self.s.chat_link_open(secret)
                clock[0] += demo_module.TALK_GRACE - 1
                self.assertIsNotNone(self.s.talk_state(*window))  # still open: it checked in
                clock[0] += demo_module.TALK_GRACE + 1
                self.assertIsNone(self.s.talk_state(*window))  # quiet too long: the window closed
                with self.assertRaises(demo_module.DemoError):
                    self.s.talk_send(*window, "Hello?")
            secret = secret_of(self.link())
            with self.s.lock:
                window = self.s.chat_link_open(secret)
                self.s.reset()
                self.assertIsNone(self.s.talk_state(*window))

    def test_two_windows_in_one_browser_never_share_one_chat(self):
        self.connect()
        first, second = secret_of(self.link()), secret_of(self.link())
        with self.s.lock:
            w1, w2 = self.s.chat_link_open(first), self.s.chat_link_open(second)
            self.assertNotEqual(w1[0], w2[0])
            self.assertIsNone(self.s.talk_state(w1[0], w2[1]))  # one window's cookie never opens another's
            self.assertIsNotNone(self.s.talk_state(*w1))
            self.assertIsNotNone(self.s.talk_state(*w2))

    def test_disconnecting_the_ai_ends_its_links(self):
        self.connect()
        secret = secret_of(self.link())
        with self.s.lock:
            window = self.s.chat_link_open(secret)
            grant = next(e["grant"] for e in self.s.chat_links.values())
            self.assertIsNotNone(grant)
            self.s.disconnect_ai(self.a.slot, grant)
            self.assertIsNone(self.s.talk_state(*window))

    def test_the_warden_lets_out_only_this_servers_link_to_the_secret_kept(self):
        self.connect()
        with self.s.lock:
            view = self.s.phone_state(self.a.slot, effects=False)
            secret, digest = self.s.chat_link_issue(self.a.slot, self.ma)
        account = self.a.account
        w = self.s.warden
        good = f"{ISSUER}/talk/{secret}"
        self.assertIsNotNone(w.exit_chat_link(account, view, self.ma, good, ISSUER, digest))
        for match, link, issuer, kept, who in (
                (self.ma, f"https://elsewhere.test/talk/{secret}", ISSUER, digest, account),
                (self.ma, good + "x", ISSUER, digest, account),
                (self.ma, good, ISSUER, "0" * 64, account),
                ("i9999", good, ISSUER, digest, account),
                (self.ma, good, ISSUER, digest, "someone-else")):
            self.assertIsNone(w.exit_chat_link(who, view, match, link, issuer, kept), (match, link, kept, who))

    def test_the_audit_finds_a_link_out_of_shape_or_twice(self):
        self.connect()
        self.link()
        with self.s.lock:
            good = self.s.chat_links_out[-1]
        self.assertEqual(leaks._chat_link_problems([good]), [])
        bad = [dict(good, reply=dict(good["reply"], extra=1)), dict(good, connected=[]), dict(good, digest="0" * 64),
               dict(good, reply=dict(good["reply"], link="https://x.test/talk/short")), dict(good, issuer="https://x.test")]
        for r in bad:
            self.assertTrue(leaks._chat_link_problems([r]), r)
        self.assertTrue(leaks._chat_link_problems([good, good]))  # the same secret out twice


class OverHttp(unittest.TestCase):
    """The routes: loading /talk/<secret> changes nothing; its page's POST /talk/open opens it once with that window's
    own cookie; /talk/w/<id>/state answers only that window; sends only from Belong's own page."""

    def setUp(self):
        self.s = server.APP
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.http.server_address[1]}"

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()

    def get(self, path, cookie=None, headers=None):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        req = urllib.request.Request(self.base + path, headers={**({"Cookie": cookie} if cookie else {}),
                                                                **(headers or {})})
        try:
            r = urllib.request.build_opener(NoRedirect).open(req)
            return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def post(self, path, body, cookie=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Host": "localhost", "Content-Type": "application/json",
                                              "Origin": "http://localhost", "Sec-Fetch-Site": "same-origin",
                                              **({"Cookie": cookie} if cookie else {})})
        try:
            r = urllib.request.urlopen(req)
            return r.status, dict(r.headers), json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), json.loads(e.read() or b"{}")

    def test_loading_the_link_changes_nothing_and_its_click_opens_it_once(self):
        import hashlib
        secret = "A" * 43
        entry = {"slot": "x", "account": None, "person": "p", "intro": "i", "grant": None, "made": 0.0,
                 "generation": 0, "wid": "W" * 16, "window": None, "seen": None}
        with mock.patch.object(server.APP, "_talk_good", lambda e: True), \
                mock.patch.object(demo_module.time, "monotonic", lambda: 1.0):
            with self.s.lock:
                self.s.chat_links[hashlib.sha256(secret.encode()).hexdigest()] = entry
            code, h, page = self.get(f"/talk/{secret}", headers={"Host": "localhost"})
            self.assertEqual(code, 200)
            self.assertIsNone(h.get("Set-Cookie"))
            self.assertIn(b"/talk.js", page)
            self.assertIn("frame-ancestors 'none'", h.get("Content-Security-Policy", ""))
            self.assertIn("script-src 'self';", h.get("Content-Security-Policy", ""))  # no inline script
            self.assertIsNone(entry["window"])  # a preview or scanner spent nothing
            code, h, out = self.post("/talk/open", {"link": secret})
            self.assertEqual((code, out), (200, {"window": "W" * 16}))
            cookie = h.get("Set-Cookie", "")
            self.assertTrue(cookie.startswith("belong_talk_" + "W" * 16 + "="), cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Strict", cookie)
            self.assertNotIn("Max-Age", cookie)  # gone when the browser closes
            self.assertEqual(self.post("/talk/open", {"link": secret})[0], 410)  # spent
            code, _, _ = self.get(f"/talk/w/{'W' * 16}/state", headers={"Host": "localhost"})
            self.assertEqual(code, 410)  # no window cookie: ended, the same answer as any other
        with self.s.lock:
            self.s.chat_links.clear()

    def test_send_only_from_belongs_own_page(self):
        req = urllib.request.Request(self.base + "/talk/w/" + "W" * 16 + "/send", data=b'{"text": "hi"}', method="POST",
                                     headers={"Host": "localhost", "Content-Type": "application/json",
                                              "Origin": "https://evil.test", "Sec-Fetch-Site": "cross-site"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 403)


if __name__ == "__main__":
    unittest.main()


class OpenChatWindow(unittest.TestCase):
    """talk.js on a tiny stand-in for the browser (node): Open chat opens the chat in a small window of its own, opened
    in the click itself; where the browser won't open one it goes on in the same tab; a refused link opens nothing."""

    def run_page(self, popup: bool, ok: bool = True) -> dict:
        import os
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        js = os.path.join(os.path.dirname(server.__file__), "web", "talk.js")
        harness = r"""
const fs = require("fs"); const out = { opened: [], popTo: null, tabTo: null, closed: false, url: null };
const els = {}; const el = id => els[id] || (els[id] = { id, hidden: true, disabled: false, value: "", textContent: "",
  listeners: {}, addEventListener(t, f) { this.listeners[t] = f; }, focus() {}, appendChild() {}, requestSubmit() {} });
const pop = { closed: false, location: { replace: u => { out.popTo = u; } }, close() { out.closed = true; pop.closed = true; } };
global.document = { getElementById: el, title: "" };
global.location = { pathname: "/talk/" + "s".repeat(43), replace: u => { out.tabTo = u; } };
global.history = { replaceState: (a, b, u) => { out.url = u; } };
global.window = { open: (u, n, f) => { out.opened.push([u, n, f]); return POPUP ? pop : null; } };
global.fetch = async () => ({ ok: OK, status: OK ? 200 : 410, json: async () => ({ window: "W".repeat(16) }) });
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
(async () => { await els.open.listeners.click(); await new Promise(r => setTimeout(r, 0));
  out.openingHidden = els.opening.hidden; console.log(JSON.stringify(out)); })();
""".replace("POPUP", "true" if popup else "false").replace("OK", "true" if ok else "false")
        res = subprocess.run([node, "-e", harness, js], capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_open_chat_opens_a_small_window_of_its_own(self):
        out = self.run_page(popup=True)
        self.assertEqual(out["opened"], [["", "belong-chat", "popup,width=420,height=720"]])
        self.assertEqual((out["popTo"], out["tabTo"]), ("/talk/w/" + "W" * 16, None))
        self.assertTrue(out["openingHidden"])
        self.assertEqual(out["url"], "/talk")  # the secret leaves this tab's address bar too

    def test_without_a_window_it_goes_on_in_the_same_tab(self):
        out = self.run_page(popup=False)
        self.assertEqual((out["popTo"], out["tabTo"]), (None, "/talk/w/" + "W" * 16))

    def test_a_link_that_has_ended_opens_nothing(self):
        out = self.run_page(popup=True, ok=False)
        self.assertEqual((out["popTo"], out["tabTo"], out["closed"]), (None, None, True))
