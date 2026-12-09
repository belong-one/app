"""The website's sign-in and account pages, run (site/signin.html and site/account.html with _account-script.html, as
tools/build_site.py builds them, in node through tests/site_dom.js; SPEC §2 "Signing in", "Usernames"; TRUST.md #55,
#76, #79, #80, #98, #101, #124, #130): the promises the retired demo phone's tests (its sign-in page and sign-up
form) proved there, proved on the pages people use. Signing in and signing up only through Google, with no password or
passkey anywhere, then the details form sends the username and the gender as given; the account page offers no
password or passkey, logs out without deleting, asks before logging out everywhere and before deleting, and changes the
username. Every request is recorded and answered by the test; nothing reaches the network."""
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
# Anything of a password or a passkey in a page's markup or its own script.
OLD_WAYS = re.compile(r'type="password"|passkey|/auth/signin\b|/me/password|navigator\.credentials', re.I)


def setUpModule():
    for verify, out in OUT.items():
        build_site.build(out, verify=verify)


def tearDownModule():
    _TMP.cleanup()


def account(**over) -> dict:
    """The account page's state as GET /me/state sends it: exactly the Warden's keys (exit_account_page)."""
    a = {"first_name": "Ada", "username": "Ada_31", "username_next_change": None, "login_email": "ada@example.org",
         "google": True, "google_on": "2026-11-01", "connected_ais": [], "connector": "", "plan": "free",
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
    MARK = 'call("/auth/pending"'
    SIGNED_OUT = {"signed_in": False, "staff": False, "google": False, "verify": False}

    def test_signing_in_and_up_is_google_only_and_says_so_when_google_is_off(self):
        """TRUST #124, #125: the page offers Google (directly, or through the person's own AI to sign up) and nothing
        else: no email address, password or passkey anywhere on it, and without Google configured, or with the account
        site not answering, it says signing in isn't available instead of offering another way."""
        body = """out.google = !site.el("start").querySelector(".google").hidden;
out.agent = site.shown("up-agent"); out.off = site.shown("off"); out.start = site.el("start").innerHTML;"""
        on = self.run_site(body, {"/auth/whoami": {**self.SIGNED_OUT, "google": True}})
        self.assertEqual((on["google"], on["agent"], on["off"]), (True, True, False))
        self.assertNotRegex(on["start"], r'type="(?:email|password)"')
        off = self.run_site(body, {"/auth/whoami": self.SIGNED_OUT})
        self.assertEqual((off["google"], off["agent"], off["off"]), (False, False, True))
        down = self.run_site(body, {"/auth/whoami": [503, {}]})
        self.assertEqual((down["google"], down["agent"], down["off"]), (False, False, True))
        html = (OUT[False] / self.PAGE).read_text(encoding="utf-8")
        main = html[html.index('<main class="signin">'):]  # the pre-launch gate's own field is outside <main>
        self.assertNotRegex(main, OLD_WAYS)
        self.assertNotIn("password_again", main)
        self.assertEqual([p for p, _ in self.posts(on)], [])  # nothing sent before the person acts

    def test_google_sends_the_browser_to_the_account_sites_own_start(self):
        """TRUST #124: the button sends no address or name; the account site starts Google's sign-in itself."""
        out = self.run_site('site.el("start").querySelector(".google").click(); await site.settle();',
                            {"/auth/whoami": {**self.SIGNED_OUT, "google": True}})
        self.assertEqual(self.posts(out), [])
        self.assertEqual(out["ceremonies"], [])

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


class TheAccountPage(_SitePage, unittest.TestCase):
    PAGE = "account.html"
    MARK = '".account").classList.add("ready")'

    def page(self, body: str, a: dict, answers=None) -> dict:
        state = {"account": a}
        return self.run_site(body, {"/me/state": state, **(answers or {})})

    def test_it_offers_no_password_or_passkey(self):
        """TRUST #79, #125: Google is the one way in, so the account page has no password, passkey or other sign-in
        row, in its markup or its script, and loading it asks for nothing of the kind."""
        html = (OUT[False] / self.PAGE).read_text(encoding="utf-8")
        main = html[html.index("<main"):]
        self.assertNotRegex(main, OLD_WAYS)
        out = self.page('out.html = site.doc.body.innerHTML;', account())
        self.assertNotRegex(out["html"], r"(?i)password|passkey")
        self.assertEqual(self.posts(out), [])
        self.assertEqual(out["ceremonies"], [])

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
        confirmation the server needs (it also needs a recent sign-in: test_account_site)."""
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
