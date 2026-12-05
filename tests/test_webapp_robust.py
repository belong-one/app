"""The web app's page (belong/web/app.js; SPEC §2 "The web app") when things happen out of order: answers arriving late,
pages closing mid-animation, a tab left hidden or idle, edits made in quick succession, redraws while someone types, and
keyboard use of its menus. Run with node on the small stand-in for the browser (tests/webapp_dom.js) and fed real views
(tests/test_webapp_page.py's world). No network: node and the stand-in only."""
from __future__ import annotations

import json
import unittest

from tests.test_webapp_page import _Page, app_view, world

STALE_GET = """const realFetch = env.ctx.fetch;
  // A read of the page that takes 3 seconds to come back, carrying the view as it was when it was asked for.
  const slowGets = () => { env.ctx.fetch = (u, o) => { const p = realFetch(u, o); return u.startsWith("/me/phone") ? new Promise(r => env.ctx.setTimeout(() => r(p), 3000)) : p; }; };
  const fresh = (f) => { const v = JSON.parse(JSON.stringify(env.view())); f(v.phone); v.version = "v" + Math.random(); return v; };"""


class OutOfOrder(_Page, unittest.TestCase):
    WIDTH = 1100   # the chat, with cards in it

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])
        a, b = cls.slots["Ada"], cls.slots["Bea"]
        s2, slots2, _, lids2 = world()
        try:
            iid = s2.slots[slots2["Ada"]].listing(lids2["Ada"]).intro_ids[0]
            s2.decide(slots2["Ada"], iid, True)
            s2.decide(slots2["Bea"], iid, True)
            cls.connected, cls.iid = app_view(s2, slots2["Ada"]), iid
        finally:
            s2.store.close()

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    # ---- Not now ----
    def test_a_not_now_still_playing_is_dropped_when_the_page_switches_transport(self):
        # (the tour's sample card answered, then the tour left for the real account: its id never reaches the server)
        out = self.run_page("""env.click("cno-i0000"); await env.advance(100);
  await env.ctx.window.BelongApp.startReal(false, env.view()); await env.advance(2000);
  out.posts = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);
  out.toast = env.el("toast").textContent;""", self.ada)
        self.assertEqual(out["posts"], [])
        self.assertEqual(out["toast"], "")

    def test_a_not_now_still_playing_goes_when_the_page_closes_and_only_once(self):
        out = self.run_page("""env.click("cno-i0000"); await env.advance(200);
  out.before = env.calls.filter(c => c.url === "/me/do/decide").length;
  env.fire("pagehide"); await env.advance(10);
  out.closing = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);
  await env.advance(2000);   // back from the browser's memory, the blink ends: nothing sent twice
  out.after = env.calls.filter(c => c.url === "/me/do/decide").length;""", self.ada)
        self.assertEqual(out["before"], 0)   # the blink still plays first, as the owner chose
        self.assertEqual(out["closing"], [{"intro_id": "i0000", "yes": False}])
        self.assertEqual(out["after"], 1)


if __name__ == "__main__":
    unittest.main()
