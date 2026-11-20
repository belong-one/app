"""The phone's pages for kept accounts (demo.html, run with node; SPEC §2 "Signing in", TRUST.md #76, #79, #80): "Sign in
with a passkey" on the sign-in screen, Settings' passkeys (add, rename, remove), log out of every device and delete
account, the warning before a log out that would delete the account, and a passkey step first wherever the server asks
for one. Without kept accounts (no "signin" in the phone's state) none of it shows, and Log out stays local."""
from __future__ import annotations

import json
import unittest

from belong.demo import DemoSession
from tests.test_demo import _Page
from tests.helpers import born

ON = {"available": True, "rp_ok": True}
KEY = {"id": "AAECAwQFBgcICQoLDA0ODw", "label": "Work laptop", "added": "2026-11-02", "last_used": "2026-11-14"}


def states():
    s = DemoSession(seed=7, agent=None)
    s.verify("A", "Ines", born(44), "woman")
    out = json.loads(json.dumps(s.state()))
    return out["phones"]["A"], out["phones"]["B"]


class _PhonePage(_Page):
    @classmethod
    def setUpClass(cls):
        cls.account, cls.blank = states()
        assert cls.account["account"] and not cls.blank["account"]

    def page(self, phones: dict, then: str, answer=None, secure=True):
        """These phones' states, then the steps in `then` (they may await); every request is recorded, and answered
        with `answer` when given (otherwise it never answers)."""
        return self.run_page(f"""
const calls = [], reply = {json.dumps(answer)};
fetch = (url, o) => {{ calls.push([url, o ? JSON.parse(o.body) : null]);
  return reply ? Promise.resolve({{ json: () => Promise.resolve(reply) }}) : new Promise(() => {{}}); }};
window.isSecureContext = {json.dumps(secure)}; window.PublicKeyCredential = function () {{}};
toast = m => calls.push(["toast", m]);
S = {{ phones: {json.dumps(phones)} }};
(async () => {{
  {then}
  for (let n = 0; n < 10; n++) await null;  // steps that wait on a check first get to send
  console.log(JSON.stringify({{ calls, out: typeof out === "undefined" ? null : out }}));
}})().catch(e => console.log(JSON.stringify({{ error: String(e && e.stack || e) }})));""")

    def kept(self, **signin):
        return {**self.account, "signin": {**ON, "passkeys": [], "confirmed": False, **signin}}



class SignInPages(_PhonePage, unittest.TestCase):
    def test_sign_in_screen_offers_a_passkey_only_with_kept_accounts(self):
        then = 'local.B.signin = true; renderPhone("B"); var out = phone("B");'
        html = self.page({"B": {**self.blank, "signin": ON}}, then)["out"]
        self.assertIn("Sign in with a passkey", html)
        self.assertIn("passkeySignIn('B')", html)
        self.assertIn("Create your account", html)
        html = self.page({"B": self.blank}, then)["out"]
        self.assertNotIn("passkey", html.lower())

    def test_sign_in_screen_says_why_passkeys_are_off(self):
        then = 'local.B.signin = true; renderPhone("B"); var out = phone("B");'
        off = self.page({"B": {**self.blank, "signin": {"available": False, "rp_ok": True}}}, then)["out"]
        self.assertIn("Passkeys aren&#39;t available on this server.", off)
        self.assertNotIn("passkeySignIn", off)
        insecure = self.page({"B": {**self.blank, "signin": {"available": True, "rp_ok": False}}}, then)["out"]
        self.assertIn("Passkeys need a secure connection", insecure)
        self.assertNotIn("passkeySignIn", insecure)
        no_context = self.page({"B": {**self.blank, "signin": ON}}, then, secure=False)["out"]
        self.assertIn("Passkeys need a secure connection", no_context)

    def test_settings_lists_passkeys_and_the_account_steps(self):
        html = self.page({"A": self.kept(passkeys=[KEY])}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        for text in ("Passkeys", "Work laptop", "Added 2 Nov 2026, last used 14 Nov 2026", "Rename", "Remove",
                     "Add a passkey", "Log out of every device", "Delete account"):
            self.assertIn(text, html)
        self.assertIn("never anything about your device", html)
        self.assertNotIn("this account is deleted when you log out", html)  # it has a passkey
        bare = self.page({"A": self.kept()}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        self.assertIn("Without a passkey or a confirmed address, this account is deleted when you log out.", bare)
        plain = self.page({"A": self.account}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        for text in ("Add a passkey", "Log out of every device", "Delete account"):
            self.assertNotIn(text, plain)

    def test_settings_without_passkeys_here_says_why(self):
        html = self.page({"A": self.kept(available=False)}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        self.assertIn("Passkeys aren&#39;t available on this server.", html)
        self.assertNotIn("addPasskey('A')", html)
        self.assertIn("Delete account", html)

    def test_log_out_that_would_delete_asks_first(self):
        out = self.page({"A": self.kept()}, 'go("A", "belong"); signOut("A"); var out = phone("A");')
        self.assertEqual([c for c in out["calls"] if c[0] != "toast"], [])
        self.assertIn("Log out and delete this account?", out["out"])
        self.assertIn("so logging out deletes it. Add a passkey first to keep it.", out["out"])
        self.assertIn("accountStep('A','logout')", out["out"])

    def test_log_out_with_a_passkey_goes_to_the_server(self):
        out = self.page({"A": self.kept(passkeys=[KEY])}, 'go("A", "belong"); signOut("A");')
        self.assertEqual(out["calls"], [["/api/account/logout", {"slot": "A"}]])

    def test_log_out_without_kept_accounts_stays_on_the_page(self):
        out = self.page({"A": self.account}, 'go("A", "belong"); signOut("A"); var out = phone("A");')
        self.assertEqual(out["calls"], [])
        self.assertIn("You're logged out.", out["out"])

    def test_delete_asks_first_and_sends_its_confirmation(self):
        out = self.page({"A": self.kept()}, """openView("A", "ask", {ask: "delete"}); var out = phone("A");
accountStep("A", "delete");""")
        self.assertIn("Delete your account?", out["out"])
        self.assertIn("This can't be undone.", out["out"])
        self.assertIn('role="alertdialog"', out["out"])
        self.assertEqual(out["calls"], [["/api/account/delete", {"slot": "A", "confirm": True}]])

    def test_delete_says_what_else_ends_for_this_account(self):
        """The ask is true of the account as it is now: connected AIs are disconnected and a Monthly plan is canceled
        (store.delete), said only when there is one; and connecting your own AI is never shown as coming soon."""
        then = 'openView("A", "ask", {ask: "delete"}); var out = phone("A");'
        plain = self.page({"A": self.kept()}, then)["out"]
        self.assertNotIn("Your AIs are disconnected", plain)
        self.assertNotIn("Monthly", plain)
        both = {**self.kept(), "plan": "monthly", "connected_ais": [{"id": "c1", "label": "Claude"}]}
        out = self.page({"A": both}, then)["out"]
        self.assertIn("Your AIs are disconnected.", out)
        self.assertIn("Your Monthly plan is canceled.", out)
        settings = self.page({"A": self.kept()}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        title = self.page({"B": {**self.blank, "signin": ON}},
                          'local.B.signin = true; renderPhone("B"); var out = phone("B");')["out"]
        for html in (settings, title):
            self.assertNotIn("Coming soon", html)

    def test_steps_needing_the_passkey_confirm_first(self):
        """Once the account has a passkey, removing one, adding another and deleting the account start with a passkey
        confirmation, unless this session confirmed in the last 5 minutes."""
        for step in ('removePasskey("A", "%s")' % KEY["id"], 'addPasskey("A")', 'accountStep("A", "delete")'):
            out = self.page({"A": self.kept(passkeys=[KEY])}, step + ";")
            self.assertEqual(out["calls"], [["/api/passkey/confirm/options", {"slot": "A"}]], step)
        out = self.page({"A": self.kept(passkeys=[KEY], confirmed=True)}, 'removePasskey("A", "%s");' % KEY["id"])
        self.assertEqual(out["calls"], [["/api/passkey/remove", {"slot": "A", "id": KEY["id"]}]])
        out = self.page({"A": self.kept()}, 'addPasskey("A");')
        self.assertEqual(out["calls"], [["/api/passkey/register/options", {"slot": "A"}]])

    def test_rename_sends_the_typed_name(self):
        out = self.page({"A": self.kept(passkeys=[KEY])}, """menuGo("A", "settings"); local.A.pkEdit = "%s"; renderPhone("A");
var out = phone("A"); $("pk-name-A").value = "Phone"; renamePasskey("A", "%s");""" % (KEY["id"], KEY["id"]))
        self.assertIn('id="pk-name-A"', out["out"])
        self.assertEqual(out["calls"], [["/api/passkey/rename", {"slot": "A", "id": KEY["id"], "label": "Phone"}]])


if __name__ == "__main__":
    unittest.main()


class UsernamePages(_PhonePage, unittest.TestCase):
    """Usernames on the phone (demo.html; SPEC §2 "Usernames", TRUST.md #98, #99, #101): the sign-up form's row with
    kept accounts only, the one-time step for an account without one, Settings, the top menu, and the username
    sign-in, which sends the typed name and nothing else."""

    def test_sign_up_asks_for_a_username_only_with_kept_accounts(self):
        then = 'local.B.signin = true; renderPhone("B"); var out = phone("B");'
        html = self.page({"B": {**self.blank, "signin": ON}}, then)["out"]
        self.assertIn('for="uname-B">Username</label>', html)
        self.assertIn("Only you see it. You can use it to sign in with your passkey.", html)
        self.assertIn('role="status"', html)
        self.assertNotIn("Username", self.page({"B": self.blank}, then)["out"])

    def test_the_username_goes_with_the_sign_up(self):
        then = 'local.B.signin = true; local.B.form = {name: "Mia", birthday: "1996-04-07", gender: "woman", username: "Mia_30"}; verify("B");'
        calls = self.page({"B": {**self.blank, "signin": ON}}, then)["calls"]
        self.assertEqual(calls[0][0], "/api/verify")
        self.assertEqual(calls[0][1]["username"], "Mia_30")
        calls = self.page({"B": self.blank}, then)["calls"]
        self.assertNotIn("username", calls[0][1])

    def test_an_account_without_one_is_asked_first(self):
        out = self.page({"A": {**self.kept(), "username": None, "username_needed": True}},
                        'go("A", "belong"); var out = phone("A");')["out"]
        self.assertIn("Choose your username", out)
        self.assertIn("saveUsername('A')", out)
        self.assertIn("Log out", out)
        self.assertEqual(out.count('class="btn block lg"'), 1)  # one coral button
        done = self.page({"A": {**self.kept(), "username": "Ines_44", "username_needed": False}},
                         'go("A", "belong"); var out = phone("A");')["out"]
        self.assertNotIn("Choose your username", done)

    def test_settings_and_the_menu_show_it_to_its_own_phone(self):
        phone = {**self.kept(), "username": "Ines_44", "username_needed": False, "username_next_change": "2026-12-18"}
        html = self.page({"A": phone}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        for text in ("Username", "Ines_44", "Only you see it.", "You can change it again on 18 Dec 2026."):
            self.assertIn(text, html)
        menu = self.page({"A": phone}, 'go("A", "belong"); toggleMenu("A"); var out = phone("A");')["out"]
        self.assertIn("Ines_44", menu)
        plain = self.page({"A": self.account}, 'menuGo("A", "settings"); var out = phone("A");')["out"]
        self.assertNotIn("Username", plain)

    def test_change_sends_the_new_name(self):
        phone = {**self.kept(), "username": "Ines_44", "username_needed": False}
        calls = self.page({"A": phone}, 'local.A.unameNew = "Ines_45"; saveUsername("A", "unameNew");')["calls"]
        self.assertEqual(calls, [["/api/set_username", {"slot": "A", "username": "Ines_45"}]])

    def test_username_sign_in_sends_only_the_name(self):
        then = 'local.B.signin = true; local.B.byName = true; local.B.signinName = "Ines_44"; passkeySignIn("B", true);'
        calls = self.page({"B": {**self.blank, "signin": ON}}, then)["calls"]
        self.assertEqual(calls, [["/api/passkey/signin/options", {"slot": "B", "username": "Ines_44"}]])
        html = self.page({"B": {**self.blank, "signin": ON}}, 'local.B.signin = true; renderPhone("B"); var out = phone("B");')["out"]
        self.assertIn("Use your username", html)
