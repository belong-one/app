"""The web app's routes (server.py: / and /account, GET /me/phone, POST /me/do/<action>, the tour's fixed files;
Warden.exit_app_view; leaks A26; TRUST.md #134): signed in, / is the web app and /account the account page; the web
app shows only the signed-in account's own phone view and does only what that phone can, its slot from the sign-in and
never the body, from Belong's own pages only. Round trips on 127.0.0.1; no network beyond this computer."""
from __future__ import annotations

import json
import re
import unittest
from unittest import mock

from belong import connected, server
from belong.schema import HIDDEN, SHOWN
from tests.test_account_site import Site

# Names that are never the web app's: the retired demo's (the presenter's tools, signing up and verifying on a demo
# phone), and the account page's own routes (paying, a plan, the name and username, the retired channel's, a badge's steps).
DEMO_ONLY = {"reset", "match", "attack", "badge_batch", "take_over", "hand_back", "sign_up", "signup_puzzle", "verify",
             "sms_start", "get_verified", "pay_gender"}
ACCOUNT_PAGE = {"subscribe", "end_plan", "pay_return", "set_username", "update_profile", "channel_address",
                "channel_confirm", "channel_settings", "badge_accept", "badge_confirm", "badge_decline", "badge_leave",
                "badge_preview"}
BADGE_STEPS = {"badge_preview", "badge_accept", "badge_decline", "badge_leave", "badge_confirm"}


class WebApp(Site):
    def me(self, email="ada@example.org", name="Ada"):
        b, status, out = self.sign_up(email=email, name=name)
        self.assertEqual(status, 200, out)
        return self.page(b.jar)

    def slot_of(self, name):
        return next(s for s, st in self.app.slots.items() if st.person is not None and st.name == name)

    def test_slash_is_the_web_app_and_account_the_account_page(self):
        b = self.page()
        self.assertEqual(b.get("/")[0], 303)
        self.assertEqual(b.last_headers["Location"], server.site_origin() + "/signin.html")
        self.assertEqual(b.get("/account")[0], 303)
        self.assertEqual(b.last_headers["Location"], server.site_origin() + "/account.html")  # the website's page
        me = self.me()
        status, page = me.get("/")
        self.assertEqual(status, 200)
        self.assertIn('<script src="/app.js" defer></script>', page)
        self.assertNotIn("account.js", page)
        self.assertEqual(me.last_headers["Content-Security-Policy"], server.FRAMELESS_CSP)
        self.assertEqual(me.last_headers["Cache-Control"], "no-store")
        self.assertEqual(me.last_headers["X-Frame-Options"], "DENY")
        self.assertNotRegex(page, r"<script>(?!</script>)|<script\s+(?!src=)|\son[a-z]+=")
        self.assertEqual(me.get("/account")[0], 303)  # signed in too: the account page is the website's
        self.assertEqual(me.last_headers["Location"], server.site_origin() + "/account.html")
        self.assertEqual(server.route_kind("/account"), "product")

    def test_the_phone_view_is_the_accounts_own_through_the_warden(self):
        me = self.me()
        status, out = me.get("/me/phone")
        self.assertEqual(status, 200, out)
        self.assertEqual(set(out), {"phone", "version"})
        from belong.warden import APP_VIEW_KEYS
        self.assertLessEqual(set(out["phone"]), APP_VIEW_KEYS)
        self.assertNotIn("holder", out["phone"])
        self.assertEqual(out["phone"]["name"], "Ada")
        self.assertEqual(me.last_headers["Cache-Control"], "no-store")
        self.assertEqual(me.get("/me/phone")[1]["version"], out["version"])  # nothing changed: the same version
        self.assertEqual(self.page().get("/me/phone")[0], 401)
        self.assertEqual(me.request("GET", "/me/phone", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_light_reads_run_no_effects(self):
        me = self.me()
        seen = []
        real = self.app.phone_state

        def spy(slot, effects=True):
            seen.append(effects)
            return real(slot, effects)
        with mock.patch.object(self.app, "phone_state", spy), \
                mock.patch.object(server, "_beat", lambda s: seen.append("match")), \
                mock.patch.object(self.app, "run_matchmaker", lambda *a, **k: seen.append("match")), \
                mock.patch.object(self.app, "match_begin", lambda *a, **k: seen.append("match")):
            status, out = me.get("/me/phone?light=1")
        self.assertEqual(status, 200, out)
        self.assertEqual(seen, [False])
        self.assertNotIn("holder", out["phone"])

    def test_every_action_is_classified_and_only_the_phones_own_reach_it(self):
        # The table (belong/actions.py) holds only what a real caller uses: the phone's own actions (the web app's, which
        # include every connected AI's tool) and a private badge's steps (/me/badge/...). Nothing else is there at all.
        self.assertEqual(set(server.ACTIONS), server.APP_PHONE_ACTIONS | BADGE_STEPS)
        self.assertLessEqual(set(connected.TOOL_ACTIONS), server.APP_PHONE_ACTIONS)
        self.assertEqual(set(server.ACTIONS) & DEMO_ONLY, set())
        self.assertEqual(server.APP_PHONE_ACTIONS & (DEMO_ONLY | ACCOUNT_PAGE), set())
        me = self.me()
        for name in sorted(DEMO_ONLY | ACCOUNT_PAGE | {"logout", "logout_all", "delete", "password", "nothing",
                                                       "reveal", "compare"}):
            status, out = me.post(f"/me/do/{name}", {})
            self.assertEqual((status, out), (404, {"error": server.NOT_HERE}), name)
        self.assertEqual(self.page().post("/me/do/reset", {})[0], 404)  # signed out too: unknown either way
        self.assertEqual(self.page().post("/me/do/new_listing", {})[0], 401)
        self.assertIsNotNone(self.app.store)  # nothing was reset or deleted

    def test_a_body_slot_is_never_used(self):
        ada = self.me()
        bea = self.me(email="bea@example.org", name="Bea")
        b_slot = self.slot_of("Bea")
        status, out = ada.post("/me/do/new_listing", {"slot": b_slot})
        self.assertEqual(status, 200, out)
        self.assertEqual(len(self.app.slots[self.slot_of("Ada")].listings), 1)
        self.assertEqual(self.app.slots[b_slot].listings, [])
        self.assertEqual(out["result"], out["phone"]["listings"][0]["id"])
        self.assertEqual(bea.get("/me/phone")[1]["phone"]["listings"], [])
        # Every reply is the account's own phone alone, an error's too (which carries no phone at all), whatever slot
        # the body names: never the other account's words.
        status, out = bea.post("/me/do/settings", {"slot": self.slot_of("Ada"),
                                                   "settings": {"always_close": True, "always_questions": False}})
        self.assertEqual(status, 200, out)
        self.assertTrue(self.app.slots[b_slot].settings["always_close"])
        self.assertFalse(self.app.slots[self.slot_of("Ada")].settings["always_close"])
        self.assertNotIn("Ada", json.dumps(out))
        status, out = bea.post("/me/do/main_message", {"slot": self.slot_of("Ada"), "text": ""})
        self.assertEqual((status, list(out)), (400, ["error"]))

    def listing(self, who, name, seeking, offering, hidden=None):
        """A live listing on this account's phone, through the web app: its id."""
        status, out = who.post("/me/do/new_listing", {})
        self.assertEqual(status, 200, out)
        lid = out["result"]
        rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                {"first_name": name, "country": "France", "city": "Lyon", "seeking": seeking,
                 "offering": offering}.items()]
        if hidden:
            rows.append({"key": "employer", "value": hidden, "visibility": HIDDEN})
        status, out = who.post("/me/do/submit", {"listing_id": lid, "listing": {
            "intent_text": f"Looking for {seeking} in Lyon.", "exactness": 0.6, "fields": rows}})
        self.assertEqual(status, 200, out)
        return lid

    def test_actions_refuse_another_accounts_ids(self):
        """Every action the web app can call (APP_PHONE_ACTIONS), signed in as one account and naming another's listing
        and introduction: the other's listing stays live and unchanged, and no reply carries its hidden value, its
        name, its listing's id or its slot (TRUST.md #77)."""
        secret = "Quillmoor Ltd"
        ada, cy = self.me(), self.me(email="cy@example.org", name="Cyd")
        mallory = self.me(email="mallory@example.org", name="Mallory")
        lid = self.listing(ada, "Odile", "a kite repairer", "a kite owner", hidden=secret)
        self.listing(cy, "Cyd", "a kite owner", "a kite repairer")
        mine = self.listing(mallory, "Mallory", "a sailing crew", "a boat")
        with self.app.lock:
            self.app.run_matchmaker()
        intro = next(i for i in ada.get("/me/phone")[1]["phone"]["intros"])["intro_id"]  # Ada and Cyd's, not hers
        self.assertNotIn(intro, json.dumps(mallory.get("/me/phone")[1]))
        a_slot = self.slot_of("Ada")
        before = json.dumps(ada.get("/me/phone")[1]["phone"]["listings"])
        body = {"listing_id": lid, "intro_id": intro, "id": lid, "question_id": "broaden",
                "listing": {"intent_text": "x", "fields": []}, "draft": {}, "text": "hello", "yes": True,
                "active": False, "close": False, "prefs": {"notify_close": True}, "keys": [], "visibility": SHOWN,
                "settings": {}, "key": "seeking", "value": "x", "values": ["x"], "index": 0, "emoji": "x",
                "confirmed": True, "answer": {}, "ref": lid}
        with mock.patch.object(server.APP_LIMITS, "allow", lambda keys: True):
            for name in sorted(server.APP_PHONE_ACTIONS):
                status, out = mallory.post(f"/me/do/{name}", body)
                self.assertNotEqual(status, 500, name)
                text = json.dumps(out)
                for word in (secret, "Odile", "Ada", lid, a_slot):
                    self.assertNotIn(word, text, name)
            self.assertEqual(json.dumps(ada.get("/me/phone")[1]["phone"]["listings"]), before)
        self.assertIn(lid, self.app.board)
        self.assertTrue(self.app.board.listing(lid).active)
        self.assertIn(mine, self.app.board)
        self.assertIn(intro, self.app.intros)

    def test_only_from_the_app_itself(self):
        me = self.me()
        for headers in ({"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
                        {"Origin": server.site_origin(), "Sec-Fetch-Site": "same-site"}):
            status, _ = me.post("/me/do/new_listing", {}, headers=headers)
            self.assertEqual(status, 403, headers)
        self.assertEqual(self.app.slots[self.slot_of("Ada")].listings, [])

    def test_the_tours_files_are_a_fixed_list(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("GET", "/tour/voice/0.mp3", headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "audio/mpeg"))
        self.assertEqual(r.read(), (server.WEB / "tour" / "voice" / "0.mp3").read_bytes())
        c.close()
        b = self.page()
        for path in ("/tour/voice/9.mp3", "/tour/../server.py", "/tour/voice/script.json", "/tour/x", "/tour/"):
            self.assertEqual(b.get(path)[0], 404, path)
        self.assertEqual(sorted(server.TOUR_VOICE), sorted(p.stem for p in (server.WEB / "tour" / "voice").glob("*.mp3")))
        # Only clips the tour plays are served: a clip it no longer uses (one for a step taken out) is gone too.
        tour = json.loads((server.WEB / "tour" / "tour.json").read_text())
        used = set(re.findall(r'"audio":\s*"([^"]+)"', json.dumps(tour)))
        self.assertEqual(sorted(server.TOUR_VOICE), sorted(used))
        script = json.loads((server.WEB / "tour" / "voice" / "script.json").read_text())
        self.assertEqual(sorted(script), sorted(used))

    def test_no_product_python_reads_the_tours_data(self):
        """The tour's sample data is content only: no Python under belong/ names its files or folder, except the
        server's fixed list of files it serves."""
        root = server.WEB.parent
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if path.name == "server.py":
                self.assertEqual(sum("tour.json" in line for line in text.splitlines()), 1)  # TOUR_FILES alone
                continue
            for word in ("tour.json", "tour.js", '"tour"', "web/tour", "tour/voice"):
                self.assertNotIn(word, text, path.relative_to(root))

    def test_payments_come_back_to_the_account_page(self):
        import inspect
        source = inspect.getsource(server._Handler._pay_post)
        self.assertIn('back = "/account"', source)
        # The app's /account sends Stripe's return on to the website's account page with its ref, and nothing else.
        b = self.page()
        self.assertEqual(b.get("/account?pay=ref_ab-12&cancel=1&x=evil")[0], 303)
        self.assertEqual(b.last_headers["Location"], server.site_origin() + "/account.html?pay=ref_ab-12&cancel=1")
        self.assertEqual(b.get("/pay/return?pay=ref_ab-12")[0], 303)
        self.assertEqual(b.last_headers["Location"], server.site_origin() + "/account.html?pay=ref_ab-12")
        for bad in ("/account?pay=%3Cscript%3E", "/account?pay=a/../b", "/account?next=https://evil.example"):
            self.assertEqual(b.get(bad)[0], 303)
            self.assertEqual(b.last_headers["Location"], server.site_origin() + "/account.html", bad)
        script = (server.WEB.parent.parent / "site" / "_account-script.html").read_text()
        self.assertIn('call("/me/plan/return", { ref: q.get("pay")', script)

    def test_a_planted_holder_is_refused_and_the_audit_finds_one(self):
        from belong.warden import Warden
        me = self.me()
        slot = self.slot_of("Ada")
        with self.app.lock:
            account = self.app.account_of[slot]
            view = {k: v for k, v in self.app.phone_state(slot).items() if k != "taken_over"}
            w = self.app.warden
            self.assertIsNotNone(w.exit_app_view(view, slot, account, self.app.account_of.get))
            self.assertIsNone(w.exit_app_view({**view, "holder": account}, slot, account, self.app.account_of.get))
            self.assertIsNone(w.exit_app_view({**view, "presenter": 1}, slot, account, self.app.account_of.get))
            self.assertIsNone(w.exit_app_view(view, slot, "someone-else", self.app.account_of.get))
            self.assertIsNone(w.exit_app_view({**view, "slot": "s0"}, slot, account, self.app.account_of.get))
            self.assertEqual([f for f in self.app._leak_report()["findings"] if f["audit"] == "A26"], [])
            self.app.keep_received(self.app.slots[slot], {**view, "holder": account}, "planted", app=True,
                                   account=account, account_of_slot=account)
            self.app.keep_received(self.app.slots[slot], view, "planted 2", app=True, account="someone-else",
                                   account_of_slot=account)
            found = [f for f in self.app._leak_report()["findings"] if f["audit"] == "A26"]
        self.assertEqual({f["detail"].partition(":")[0] for f in found}, {"planted", "planted 2"}, found)
        self.assertIsInstance(Warden, type)

    def test_the_web_app_after_a_mutual_yes_holds_no_hidden_value_of_the_other(self):
        from belong import probe
        ada, bea = self.me(), self.me(email="bea@example.org", name="Bea")
        canary = {}
        for who, name in ((ada, "Ada"), (bea, "Bea")):
            canary[name] = probe._token()
            lid = who.post("/me/do/new_listing", {})[1]["result"]
            rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                    {"first_name": name, "country": "France", "city": "Lyon", "seeking": "a chess partner",
                     "offering": "a chess partner"}.items()]
            rows.append({"key": "neighborhood", "value": canary[name], "visibility": HIDDEN})
            status, out = who.post("/me/do/submit", {"listing_id": lid, "listing": {
                "intent_text": "Looking for a chess partner in Lyon.", "exactness": 0.6, "fields": rows}})
            self.assertEqual(status, 200, out)
        with self.app.lock:
            self.app.run_matchmaker()
        for who in (ada, bea):
            intro = next(i for i in who.get("/me/phone")[1]["phone"]["intros"])
            self.assertEqual(who.post("/me/do/decide", {"intro_id": intro["intro_id"], "yes": True})[0], 200)
        for who, mine, other in ((ada, "Ada", "Bea"), (bea, "Bea", "Ada")):
            blob = json.dumps([who.get("/me/phone")[1], who.get("/me/phone?light=1")[1], who.get("/me/state")[1]])
            self.assertIn("connected", blob)
            self.assertIn(canary[mine], blob)  # their own hidden value, on their own listing
            self.assertNotIn(canary[other], blob)
        with self.app.lock:
            self.assertEqual([f for f in self.app._leak_report()["findings"] if f["audit"] == "A26"], [])


    def test_a_chat_window_is_only_the_signed_in_accounts_own_chat(self):
        """/chat/<id> (the match card's pop-out): signed out it goes to sign-in; signed in it is the web app's page only
        for a connection on that account's own phone; anyone else's chat, one not yet connected, or an unknown id
        answers as an unknown route does, the same for each, so it never says whether a chat exists."""
        ada, bea, cy = self.me(), self.me(email="bea@example.org", name="Bea"), self.me(email="cy@example.org", name="Cy")
        for who, name in ((ada, "Ada"), (bea, "Bea")):
            lid = who.post("/me/do/new_listing", {})[1]["result"]
            rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                    {"first_name": name, "country": "Portugal", "city": "Porto", "seeking": "a pottery partner",
                     "offering": "a pottery partner"}.items()]
            status, out = who.post("/me/do/submit", {"listing_id": lid, "listing": {
                "intent_text": "Looking for a pottery partner in Porto.", "exactness": 0.6, "fields": rows}})
            self.assertEqual(status, 200, out)
        with self.app.lock:
            self.app.run_matchmaker()
        iid = next(i for i in ada.get("/me/phone")[1]["phone"]["intros"])["intro_id"]
        self.assertEqual(ada.get(f"/chat/{iid}")[0], 404)  # not connected yet: no chat to show
        for who in (ada, bea):
            self.assertEqual(who.post("/me/do/decide", {"intro_id": iid, "yes": True})[0], 200)
        for who in (ada, bea):
            status, page = who.get(f"/chat/{iid}")
            self.assertEqual(status, 200)
            self.assertIn('<script src="/app.js" defer></script>', page)
            self.assertEqual(who.last_headers["Content-Security-Policy"], server.FRAMELESS_CSP)
            self.assertEqual(who.last_headers["X-Frame-Options"], "DENY")
            self.assertEqual(who.last_headers["Cache-Control"], "no-store")
        signed_out = self.page()
        self.assertEqual(signed_out.get(f"/chat/{iid}")[0], 303)
        self.assertEqual(signed_out.last_headers["Location"], server.site_origin() + "/signin.html")
        others = [cy.get(f"/chat/{iid}"), cy.get("/chat/i9999"), ada.get("/chat/i9999")]
        self.assertEqual({o[0] for o in others}, {404})
        self.assertEqual(len({o[1] for o in others}), 1)  # the same answer: nothing says the chat exists
        self.assertNotIn(iid, json.dumps(cy.get("/me/phone")[1]))  # and Cy's own view never holds it
        self.assertEqual(server.route_kind(f"/chat/{iid}"), "product")
        self.assertIsNone(server.chat_window("/chat/../me/phone"))


if __name__ == "__main__":
    unittest.main()
