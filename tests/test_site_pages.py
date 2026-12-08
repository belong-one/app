"""The website's sign-in and account pages, run (site/signin.html and site/account.html with _account-script.html, as
tools/build_site.py builds them, in node through tests/site_dom.js; SPEC §2 "Signing in", "Usernames"; TRUST.md #55,
#76, #79, #80, #98, #101, #130): the promises the retired demo phone's tests (its sign-in page and sign-up form)
proved there, proved on the pages people use. A passkey sign-in only where the server and the browser can do it,
never with a hint of whose; signing up only through Google, then the details form sends the username and the
gender as given; the account page
lists its own passkeys, asks before removing one and confirms with a passkey first, confirms before adding a second,
logs out without deleting, asks before logging out everywhere and before deleting, and changes the username. Every
request is recorded and answered by the test; nothing reaches the network."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from belong.warden import ACCOUNT_PAGE_KEYS

ROOT = Path(__file__).resolve().parent.parent
SITE_DOM = Path(__file__).resolve().parent / "site_dom.js"
APP = "https://app.belong.one"
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402

_TMP = tempfile.TemporaryDirectory()
OUT = {False: Path(_TMP.name) / "plain", True: Path(_TMP.name) / "verify"}
# A coral primary: a .btn that is neither secondary, ghost, destructive nor the sign-in page's gray Cancel.
PRIMARY = re.compile(r'<button[^>]* class="btn(?![^"]*\b(?:secondary|ghost|destructive|cancel)\b)[^"]*"[^>]*>([^<]*)<')
KEY = {"id": "AAECAwQFBgcICQoLDA0ODw", "label": "Work laptop", "added": "2026-11-02", "last_used": "2026-11-14"}
OPTIONS = {"passkey": {"challenge": "AAECAw", "rpId": "belong.one", "timeout": 60000, "allowCredentials": [],
                       "user": {"id": "AAEC", "name": "Belong account", "displayName": "Belong account"},
                       "excludeCredentials": []}}


def setUpModule():
    for verify, out in OUT.items():
        build_site.build(out, verify=verify)


def tearDownModule():
    _TMP.cleanup()


def account(**over) -> dict:
    """The account page's state as GET /me/state sends it: exactly the Warden's keys (exit_account_page)."""
    a = {"first_name": "Ada", "username": "Ada_31", "username_next_change": None, "login_email": "ada@example.org",
         "password_set": True, "password_on": "2026-11-01", "google": False, "google_on": None, "passkeys": [],
         "passkeys_here": True, "connected_ais": [], "connector": "", "plan": "free",
         "usage": {"used": 0, "allowance": 100}, "prices": {"monthly_usd": 9}, "badges": [], "pay": None, **over}
    assert set(a) == set(ACCOUNT_PAGE_KEYS), set(a) ^ set(ACCOUNT_PAGE_KEYS)
    return a


class _SitePage:
    PAGE = ""     # the built page
    MARK = ""     # a line only that page's own script has (not the pre-launch gate's or the menu's)

    def run_site(self, body: str, answers: dict, verify=False, webauthn=True, hash="") -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        html = (OUT[verify] / self.PAGE).read_text(encoding="utf-8")
        inner = html[html.index("<body>") + len("<body>"):html.rindex("</body>")]
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        own = [s for s in scripts if self.MARK in s]
        self.assertEqual(len(own), 1, self.MARK)
        markup = re.sub(r"<script>.*?</script>", "", inner, flags=re.S)
        cfg = {"markup": markup, "app": APP, "answers": answers, "webauthn": webauthn, "hash": hash,
               "pathname": "/" + self.PAGE}
        code = f"""const {{ makeSite }} = require({json.dumps(str(SITE_DOM))});
const site = makeSite({json.dumps(cfg)});
site.run({json.dumps(own[0])});
(async () => {{
  const out = {{}};
  await site.settle();
  {body}
  out.requests = site.requests; out.ceremonies = site.ceremonies; out.replaced = site.env.replaced;
  console.log(JSON.stringify(out));
}})().catch(e => {{ console.error(e && e.stack || e); process.exit(1); }});
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(code)
        done = subprocess.run([node, f.name], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    @staticmethod
    def posts(out) -> list:
        return [(r["path"], r["body"]) for r in out["requests"] if r["method"] == "POST"]


class TheSignInPage(_SitePage, unittest.TestCase):
    PAGE = "signin.html"
    MARK = 'call("/auth/passkey/options"'
    SIGNED_OUT = {"signed_in": False, "staff": False, "google": False, "verify": False, "passkeys": True}

    def test_a_passkey_is_offered_only_where_the_server_and_the_browser_can_do_it(self):
        """TRUST #79: "Sign in with a passkey" shows only when the account site says passkeys work here (the package,
        and https or localhost: /auth/whoami's passkeys) and the browser has WebAuthn; otherwise nothing of it."""
        body = 'out.passkey = site.shown("in-passkey"); out.others = site.shown("in-others"); out.or = site.shown("in-or");'
        on = self.run_site(body, {"/auth/whoami": self.SIGNED_OUT})
        self.assertEqual((on["passkey"], on["others"], on["or"]), (True, True, True))
        off = self.run_site(body, {"/auth/whoami": {**self.SIGNED_OUT, "passkeys": False}})
        self.assertEqual((off["passkey"], off["others"], off["or"]), (False, False, False))
        no_browser = self.run_site(body, {"/auth/whoami": self.SIGNED_OUT}, webauthn=False)
        self.assertFalse(no_browser["passkey"])

    def test_a_passkey_sign_in_sends_no_name_and_asks_for_no_one_in_particular(self):
        """TRUST #79, #101: the options are asked for with nothing (no username, no address), the device is asked with
        no credential hint and user verification required, and only the device's answer goes back; then home."""
        out = self.run_site('site.click("in-passkey"); await site.until(() => site.env.replaced.length);',
                            {"/auth/whoami": self.SIGNED_OUT, "/auth/passkey/options": OPTIONS,
                             "/auth/passkey/finish": {"next": "/"}})
        posts = self.posts(out)
        self.assertEqual([p for p, _ in posts], ["/auth/passkey/options", "/auth/passkey/finish"])
        self.assertEqual(posts[0][1], {})
        [ceremony] = out["ceremonies"]
        self.assertEqual(ceremony["kind"], "get")
        self.assertEqual(ceremony["publicKey"]["allowCredentials"], [])
        self.assertEqual(ceremony["publicKey"]["userVerification"], "required")
        self.assertEqual(set(posts[1][1]), {"rawId", "response"})
        self.assertEqual(set(posts[1][1]["response"]), {"clientDataJSON", "authenticatorData", "signature", "userHandle"})
        self.assertTrue(all(r["credentials"] == "include" for r in out["requests"]))
        self.assertEqual(out["replaced"], ["./"])

    def test_a_refused_passkey_sign_in_signs_no_one_in(self):
        out = self.run_site('site.click("in-passkey"); await site.settle(); out.err = site.el("in-start-err").textContent;',
                            {"/auth/whoami": self.SIGNED_OUT, "/auth/passkey/options": OPTIONS,
                             "/auth/passkey/finish": [400, {"error": "That passkey isn't one of Belong's."}]})
        self.assertEqual(out["err"], "That passkey isn't one of Belong's.")
        self.assertEqual(out["replaced"], [])

    def test_signing_up_is_google_only_and_says_so_when_google_is_off(self):
        """TRUST #124: the New user? tab offers Google (directly or through the person's own AI) and nothing else: no
        email address or password field anywhere on the page's sign-up, and without Google configured it says signing
        up isn't available instead of offering another way."""
        body = """site.click("tab-up"); out.google = site.shown("up-start") && !site.el("up-start").querySelector(".google").hidden;
out.agent = site.shown("up-agent"); out.off = site.shown("up-off"); out.up = site.el("up").innerHTML;"""
        on = self.run_site(body, {"/auth/whoami": {**self.SIGNED_OUT, "google": True}})
        self.assertEqual((on["google"], on["agent"], on["off"]), (True, True, False))
        self.assertNotRegex(on["up"], r'type="(?:email|password)"|up-email|up-password')
        off = self.run_site(body, {"/auth/whoami": self.SIGNED_OUT})
        self.assertEqual((off["google"], off["agent"], off["off"]), (False, False, True))
        # The account site not answering: whether Google works is unknown, so nothing is offered and it says so.
        down = self.run_site(body, {"/auth/whoami": [503, {}]})
        self.assertEqual((down["google"], down["agent"], down["off"]), (False, False, True))
        html = (OUT[False] / self.PAGE).read_text(encoding="utf-8")
        self.assertNotIn("up-email-form", html)
        self.assertNotIn("password_again", html)

    def test_the_sign_up_sends_the_username_and_the_gender_as_given(self):
        """TRUST #98, #55: back from Google, the one details form takes a username (User ID) and the gender from a
        choice of Female, Male and Other, neither of them a coral button, and both go with the sign-up (marked as
        Google's, with no address or password), after the check that it's a person."""
        fill = """out.details = site.shown("up-details");
site.el("up-name").value = "Robin"; site.el("up-id").value = %s;
site.el("up-birthday").value = "1994-05-06"; site.el("up-gender").value = "nonbinary";
out.form = site.el("up-details-form").innerHTML;
site.submit("up-details-form"); await site.until(() => site.env.replaced.length);"""
        answers = {"/auth/whoami": {**self.SIGNED_OUT, "google": True}, "/auth/pending": {"pending": True},
                   "/auth/puzzle": {"puzzle": {"challenge": "c1", "bits": 1}}, "/auth/signup": {"next": "/"}}
        out = self.run_site(fill % '" Robin_22 "', answers, hash="#finish")
        self.assertTrue(out["details"])
        options = re.search(r'<select[^>]*id="up-gender"[^>]*>(.*?)</select>', out["form"], re.S).group(1)
        self.assertEqual(re.findall(r'<option value="(\w+)">(\w+)</option>', options),
                         [("woman", "Female"), ("man", "Male"), ("nonbinary", "Other")])
        self.assertEqual(PRIMARY.findall(out["form"]), ["Create account"])
        posts = self.posts(out)
        self.assertEqual([p for p, _ in posts], ["/auth/pending", "/auth/puzzle", "/auth/signup"])
        self.assertEqual(posts[1][1], {"for": "signup"})
        sent = posts[2][1]
        self.assertEqual({k: sent[k] for k in ("name", "username", "gender", "birthday", "via")},
                         {"name": "Robin", "username": "Robin_22", "gender": "nonbinary", "birthday": "1994-05-06",
                          "via": "google"})
        self.assertFalse({"email", "password", "password_again"} & set(sent))
        self.assertEqual(sent["proof"]["challenge"], "c1")
        none = self.run_site(fill % '""', answers, hash="#finish")
        self.assertIsNone(self.posts(none)[2][1]["username"])

    def test_with_text_messages_on_the_code_comes_first_then_goes_with_the_sign_up(self):
        """TRUST #1: with text messages on, the number gets a code first, and the code goes with the rest; no puzzle."""
        out = self.run_site("""site.el("up-name").value = "Robin"; site.el("up-gender").value = "woman";
out.codeBefore = site.shown("up-code-row");
site.el("up-number").value = "+44 7700 900123"; site.submit("up-details-form"); await site.settle();
out.codeAfter = site.shown("up-code-row"); out.signups = site.requests.filter(r => r.path === "/auth/signup").length;
site.el("up-code").value = "123456"; site.submit("up-details-form"); await site.until(() => site.env.replaced.length);""",
                            {"/auth/whoami": {**self.SIGNED_OUT, "verify": True, "google": True},
                             "/auth/pending": {"pending": True}, "/auth/sms_start": {"ok": True},
                             "/auth/signup": {"next": "/"}}, verify=True, hash="#finish")
        self.assertEqual((out["codeBefore"], out["codeAfter"], out["signups"]), (False, True, 0))
        posts = self.posts(out)
        self.assertEqual([p for p, _ in posts], ["/auth/pending", "/auth/sms_start", "/auth/signup"])
        self.assertEqual(posts[1][1], {"number": "+44 7700 900123"})
        self.assertEqual((posts[2][1]["number"], posts[2][1]["code"], posts[2][1]["gender"], posts[2][1]["via"]),
                         ("+44 7700 900123", "123456", "woman", "google"))
        self.assertNotIn("proof", posts[2][1])

    def test_signing_in_by_email_asks_that_it_is_a_person_before_anything_is_sent(self):
        out = self.run_site("""site.el("in-email").value = "ada@example.org"; site.submit("in-email-form");
site.el("in-password").value = "harbour lights 42"; site.submit("in-password-form"); await site.settle();
out.err = site.el("in-err").textContent; out.before = site.writes().length;
site.el("in-person").checked = true; site.submit("in-password-form"); await site.until(() => site.env.replaced.length);""",
                            {"/auth/whoami": self.SIGNED_OUT, "/auth/puzzle": {"puzzle": {"challenge": "c2", "bits": 1}},
                             "/auth/signin": {"next": "/"}})
        self.assertEqual((out["err"], out["before"]), ("Confirm you're a person first.", 0))
        posts = self.posts(out)
        self.assertEqual([p for p, _ in posts], ["/auth/puzzle", "/auth/signin"])
        self.assertEqual({k: posts[1][1][k] for k in ("email", "password")},
                         {"email": "ada@example.org", "password": "harbour lights 42"})


class TheAccountPage(_SitePage, unittest.TestCase):
    PAGE = "account.html"
    MARK = '".account").classList.add("ready")'

    def page(self, body: str, a: dict, answers=None) -> dict:
        state = {"account": a}
        return self.run_site(body, {"/me/state": state, **(answers or {})})

    def test_it_lists_its_own_passkeys_and_offers_one_only_where_they_work(self):
        """TRUST #79: each passkey with its name and the days it was added and last used, and Add a passkey only where
        the server can do passkeys; with none held and none possible, no Passkeys part at all."""
        body = ('out.part = site.shown("passkeys-part"); out.add = site.shown("passkey-add"); '
                'out.list = site.el("passkeys").textContent; out.empty = site.shown("passkeys-empty");')
        held = self.page(body, account(passkeys=[KEY]))
        self.assertEqual((held["part"], held["add"], held["empty"]), (True, True, False))
        self.assertIn("Work laptop", held["list"])
        self.assertIn("Added November 2, 2026 · last used November 14, 2026", held["list"])
        none = self.page(body, account())
        self.assertEqual((none["part"], none["add"], none["empty"]), (True, True, True))
        off = self.page(body, account(passkeys_here=False))
        self.assertFalse(off["part"])
        held_off = self.page(body, account(passkeys=[KEY], passkeys_here=False))
        self.assertEqual((held_off["part"], held_off["add"]), (True, False))  # it can still be removed

    def test_removing_a_passkey_asks_first_then_confirms_with_a_passkey(self):
        """TRUST #79: removing one asks first (Cancel sends nothing), then a passkey confirmation before the removal."""
        click = 'site.el("passkeys").querySelector("button").click(); out.open = site.el("ask").open; out.title = site.el("ask-title").textContent;'
        answers = {"/me/passkey/confirm/options": {**OPTIONS, "passkey": {**OPTIONS["passkey"],
                                                                          "allowCredentials": [{"id": KEY["id"]}]}},
                   "/me/passkey/confirm/finish": {"account": account(passkeys=[KEY])},
                   "/me/passkey/remove": {"account": account()}}
        cancel = self.page(click + ' site.el("ask").returnValue = "no"; site.el("ask").close(); await site.settle();',
                           account(passkeys=[KEY]), answers)
        self.assertEqual((cancel["open"], cancel["title"]), (True, "Remove the passkey Work laptop?"))
        self.assertEqual(self.posts(cancel), [])
        out = self.page(click + ' site.el("ask").returnValue = "yes"; site.el("ask").close(); '
                        'await site.until(() => site.requests.some(r => r.path === "/me/passkey/remove"));',
                        account(passkeys=[KEY]), answers)
        self.assertEqual([p for p, _ in self.posts(out)],
                         ["/me/passkey/confirm/options", "/me/passkey/confirm/finish", "/me/passkey/remove"])
        self.assertEqual(self.posts(out)[-1][1], {"id": KEY["id"]})
        self.assertEqual(out["ceremonies"][0]["publicKey"]["userVerification"], "required")

    def test_a_second_passkey_needs_the_first_and_the_first_goes_straight_on(self):
        """TRUST #79: with a passkey held, adding another starts with a passkey confirmation; without, it doesn't."""
        answers = {"/me/passkey/confirm/options": OPTIONS, "/me/passkey/confirm/finish": {"account": account(passkeys=[KEY])},
                   "/me/passkey/register/options": OPTIONS, "/me/passkey/register/finish": {"account": account(passkeys=[KEY])}}
        go = 'site.click("passkey-add"); await site.until(() => site.requests.some(r => r.path === "/me/passkey/register/finish"));'
        second = self.page(go, account(passkeys=[KEY]), answers)
        self.assertEqual([p for p, _ in self.posts(second)], ["/me/passkey/confirm/options", "/me/passkey/confirm/finish",
                                                              "/me/passkey/register/options", "/me/passkey/register/finish"])
        first = self.page(go, account(), answers)
        self.assertEqual([p for p, _ in self.posts(first)], ["/me/passkey/register/options", "/me/passkey/register/finish"])
        self.assertEqual(set(self.posts(first)[-1][1]["response"]), {"clientDataJSON", "attestationObject"})
        refused = self.page('site.click("passkey-add"); await site.settle();', account(passkeys=[KEY]),
                            {**answers, "/me/passkey/confirm/finish": [400, {"error": "That didn't work."}]})
        self.assertNotIn("/me/passkey/register/options", [p for p, _ in self.posts(refused)])

    def test_log_out_never_deletes_and_log_out_everywhere_asks_first(self):
        """TRUST #76, #130: Log out ends this browser's session with no question (it never deletes the account) and goes
        where the server says; Log out everywhere asks first, and Cancel sends nothing."""
        gone = {"account": None, "next": "https://belong.one/signin.html"}
        out = self.page('site.click("logout"); await site.until(() => site.env.replaced.length); out.open = !!site.el("ask").open;',
                        account(), {"/me/logout": gone})
        self.assertEqual(self.posts(out), [("/me/logout", {})])
        self.assertFalse(out["open"])
        self.assertEqual(out["replaced"], ["https://belong.one/signin.html"])
        everywhere = 'site.doc.querySelector(\'[data-ask="logout_all"]\').click(); out.title = site.el("ask-title").textContent; out.text = site.el("ask-text").textContent;'
        cancel = self.page(everywhere + ' site.el("ask").returnValue = "no"; site.el("ask").close(); await site.settle();',
                           account(), {"/me/logout_all": gone})
        self.assertEqual(cancel["title"], "Log out everywhere?")
        self.assertIn("this one too", cancel["text"])
        self.assertEqual(self.posts(cancel), [])
        yes = self.page(everywhere + ' site.el("ask").returnValue = "yes"; site.el("ask").close(); '
                        'await site.until(() => site.env.replaced.length);', account(), {"/me/logout_all": gone})
        self.assertEqual(self.posts(yes), [("/me/logout_all", {})])

    def test_delete_asks_first_and_sends_its_confirmation(self):
        """TRUST #80: Delete account says what goes and that it can't be undone, Cancel sends nothing, and yes sends the
        confirmation the server needs (it also needs a recent sign-in or a passkey confirmation: test_account_site)."""
        ask = ('site.doc.querySelector(\'[data-ask="delete"]\').click(); out.title = site.el("ask-title").textContent; '
               'out.text = site.el("ask-text").textContent; out.yes = site.el("ask-yes").outerHTML;')
        gone = {"account": None, "deleted": True, "next": "https://belong.one/signin.html"}
        cancel = self.page(ask + ' site.el("ask").returnValue = "no"; site.el("ask").close(); await site.settle();',
                           account(), {"/me/delete": gone})
        self.assertEqual(cancel["title"], "Delete your account?")
        self.assertIn("listings, matches and chats will be deleted", cancel["text"])
        self.assertIn("This can't be undone.", cancel["text"])
        self.assertIn('class="btn destructive sm"', cancel["yes"])
        self.assertEqual(self.posts(cancel), [])
        yes = self.page(ask + ' site.el("ask").returnValue = "yes"; site.el("ask").close(); '
                        'await site.until(() => site.env.replaced.length);', account(), {"/me/delete": gone})
        self.assertEqual(self.posts(yes), [("/me/delete", {"confirm": True})])
        self.assertEqual(yes["replaced"], ["https://belong.one/signin.html"])

    def test_its_own_username_shows_as_text_and_a_change_sends_the_new_one(self):
        """TRUST #98: the account's own username, written as text, and a change sends only the new name."""
        out = self.page("""out.shown = site.el("v-username").innerHTML;
site.doc.querySelector('[data-edit="username"] button').click();
const box = site.doc.querySelector('[data-edit="username"] form');
box.querySelector("input").value = " Ada_32 "; box.dispatchEvent(new site.ctx.Event("submit", { bubbles: true }));
await site.until(() => site.requests.some(r => r.path === "/me/username")); await site.settle();
out.after = site.el("v-username").textContent;""", account(username="<b>Ada_31</b>"),
                        {"/me/username": {"account": account(username="Ada_32")}})
        self.assertEqual(out["shown"], "&lt;b&gt;Ada_31&lt;/b&gt;")
        self.assertEqual(self.posts(out), [("/me/username", {"username": "Ada_32"})])
        self.assertEqual(out["after"], "Ada_32")

    def test_the_plan_has_one_coral_button(self):
        """The plan part: on Free, Switch to Monthly is the one coral button; on Monthly, Back to Free, never coral."""
        body = 'out.plan = site.el("plan").outerHTML; out.use = site.el("use-text").textContent;'
        free = self.page(body, account(usage={"used": 45, "allowance": 100}))
        shown = re.sub(r"<button[^>]* hidden[ >][^<]*</button>", "", free["plan"])
        self.assertEqual(PRIMARY.findall(shown), ["Switch to Monthly"])
        self.assertEqual(free["use"], "45% used")
        monthly = self.page(body, account(plan="monthly"))
        shown = re.sub(r"<button[^>]* hidden[ >][^<]*</button>", "", monthly["plan"])
        self.assertEqual(PRIMARY.findall(shown), [])
        self.assertIn("Back to Free", shown)


if __name__ == "__main__":
    unittest.main()
