"""The web pages: every screen the phone page can open exists (a screen was once deleted by an
edit and the menu silently stopped working), the inspector's "Take over" works, and every script parses."""
from __future__ import annotations

import re
import unittest
from pathlib import Path
from tests.helpers import born

PAGE_DIR = Path(__file__).resolve().parent.parent / "belong" / "web"
PAGE = (PAGE_DIR / "demo.html").read_text()


class Screens(unittest.TestCase):
    def test_every_screen_the_page_opens_exists(self):
        defined = set(re.findall(r"^  (\w+)\(slot, p, L\) \{", PAGE, flags=re.M))
        opened = set(re.findall(r"""(?:openView|menuGo)\(\s*'\$\{slot\}'\s*,\s*'(\w+)'""", PAGE))
        opened |= set(re.findall(r"""go\(\s*'\$\{slot\}'\s*,\s*'(\w+)'""", PAGE))
        opened |= set(re.findall(r'\[\s*"(\w+)",\s*"(?:Profile|Settings|Plan|Receipts)"\s*\]', PAGE))
        opened |= {"verify", "signedout", "belong", "found", "thread", "profile"}
        self.assertTrue(opened)
        self.assertEqual(opened - defined, set(), "screens the page opens but doesn't define")


class SaysWhatIsSimulated(unittest.TestCase):
    """The phone's forms keep saying to use made-up addresses and numbers with kept accounts (TRUST #82), in their
    placeholders only (the owner's choice: no notes under the fields): the sign-up form's email and phone number, and
    Settings' email."""

    def test_sign_up_and_settings_say_to_use_made_up_ones(self):
        self.assertEqual(PAGE.count('placeholder="A made-up address, like sam@example.com"'), 2)
        self.assertIn("A made-up number, like +44 7700 900123", PAGE)


class TakeOverLink(unittest.TestCase):
    """The inspector's "Take over" reaches a real action, and the phone page opens any phone the demo makes."""

    def test_the_inspector_takes_over_through_an_action_the_server_has(self):
        from belong import server
        inspector = (PAGE_DIR / "index.html").read_text()
        self.assertIn('fetch("/api/take_over"', inspector)
        self.assertIn("take_over", server.ACTIONS)
        self.assertIn('"/demo?phone=" + encodeURIComponent(d.slot)', inspector)

    def test_the_phone_page_accepts_every_phone_id_the_demo_makes(self):
        from belong.demo import SLOT_ID
        accepted = re.search(r"const VIEW = ONLY && /(.+?)/\.test\(ONLY\)", PAGE).group(1)
        self.assertEqual(accepted, "^" + SLOT_ID.pattern + "$")


class TrustPage(unittest.TestCase):
    def test_the_attack_count_comes_from_the_suite(self):
        """The page states no fixed number of attacks; it shows how many the suite actually tried."""
        trust = (PAGE_DIR / "trust.html").read_text()
        self.assertIsNone(re.search(r"Tries \d+ attacks", trust))
        self.assertIn('id="attack-count"', trust)
        self.assertIn('$("attack-count").textContent = `${r.attempts} attacks`', trust)


class Script(unittest.TestCase):
    """Every page's own script parses (a syntax error blanks the whole page)."""

    def test_every_page_script_parses(self):
        import shutil, subprocess, tempfile
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        web = Path(__file__).resolve().parent.parent / "belong" / "web"
        for page in sorted(web.glob("*.html")):
            html = page.read_text()
            for n, block in enumerate(re.findall(r"<script>(.*?)</script>", html, flags=re.S)):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
                    f.write(block)
                result = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, f"{page.name} script {n}: {result.stderr}")


class ChannelPage(unittest.TestCase):
    """The demo's inboxes for the message channel (belong/web/channel.html; SPEC §6.3): served and linked while the
    channel is on, asks the server only for one address's own messages (A and B through their own phone), styled from
    the design system's tokens with one coral primary, and draws a draft message's hidden details in the fixed hidden
    look."""

    CHANNEL = (PAGE_DIR / "channel.html").read_text()

    def test_it_is_served_and_the_presenter_links_to_it(self):
        from belong import server
        self.assertEqual(server.FILES["/demo/channel"][0], PAGE_DIR / "channel.html")
        self.assertIn('<a href="/demo/channel" target="_blank">', PAGE)
        self.assertIn('<script src="/demo/nav.js"></script>', self.CHANNEL)

    def test_it_calls_only_what_the_server_has_and_only_for_one_address(self):
        from belong import server
        called = set(re.findall(r"[`\"]/api/([\w/]+)", self.CHANNEL))
        self.assertEqual(called, {"channel", "channel/send", "channel/sms", "channel/signup", "channel/puzzle", "state",
                                  "username/check"})
        # No link confirms an address: only its code. The sign-up link's text message code (sms) opens an account
        # through that door; it confirms no address either, and nor does the sign-up's compute puzzle (puzzle) while
        # text messages are off.
        self.assertEqual({"send", "sms", "signup", "puzzle"}, set(server.CHANNEL_POSTS))
        # The phone's own address and choices go through that phone's own actions, scoped to it.
        self.assertIn("call(`/api/${name}${scope()}`, body)", self.CHANNEL)
        self.assertLessEqual({"channel_address", "channel_confirm", "channel_settings"}, set(server.ACTIONS))
        self.assertEqual(set(re.findall(r'phoneAction\("(\w+)"', self.CHANNEL)),
                         {"channel_address", "channel_confirm", "channel_settings"})
        # Never the presenter's whole state: a phone is read with ?phone=, an inbox by its address or phone.
        self.assertIsNone(re.search(r"/api/state(?!\?phone=)", self.CHANNEL))
        self.assertIn("`/api/channel?phone=${encodeURIComponent(who)}`", self.CHANNEL)
        self.assertIn("`/api/channel?address=${encodeURIComponent(other)}`", self.CHANNEL)
        self.assertIn('const scope = () => who === "address" ? "" : `?phone=${encodeURIComponent(who)}`;', self.CHANNEL)

    def test_the_phone_has_its_channel_address_its_code_and_its_two_choices(self):
        """The app's own way to the message channel (SPEC §6.3), only while it is on: an address field at sign-up, and
        in Settings the address, the code that confirms it and the two choices, each through that phone's own action."""
        from belong import server
        self.assertIn('id="address-${slot}" type="text"', PAGE)
        self.assertIn("...addressOf(F), ...usernameOf(slot), ...payRef", PAGE)  # sent with the ID check
        self.assertIn("${channelSettings(slot, p, L)}", PAGE)
        for action in ("channel_address", "channel_confirm", "channel_settings"):
            self.assertIn(f'api("{action}"', PAGE)
            self.assertIn(action, server.ACTIONS)
        for words in ("Use Belong by message too", "Message updates", "The code Belong sent you"):
            self.assertIn(words, PAGE)
        from belong import channel as M
        self.assertIn("Settings in the Belong app", M.Channel._unknown.__code__.co_consts.__repr__())

    def test_it_is_styled_only_from_the_design_system(self):
        ds = (PAGE_DIR / "ds" / "tokens.css").read_text() + (PAGE_DIR / "ds" / "belong.css").read_text()
        defined = set(re.findall(r"(--[\w-]+)\s*:", ds))
        used = set(re.findall(r"var\((--[\w-]+)\)", self.CHANNEL))  # a var with a fallback may be the page's own
        self.assertTrue(used)
        self.assertEqual(used - defined, set())
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(", self.CHANNEL))
        self.assertIn('<link rel="stylesheet" href="/ds/tokens.css">', self.CHANNEL)
        self.assertIn('<link rel="stylesheet" href="/ds/belong.css">', self.CHANNEL)

    def test_one_coral_primary_send(self):
        primaries = re.findall(r'<button class="btn(?![^"]*\b(?:secondary|ghost)\b)[^"]*"[^>]*>([^<]*)<', self.CHANNEL)
        self.assertEqual(primaries, ["Send"])

    def test_its_fixed_words_are_belongs_own(self):
        from belong import channel as M
        from belong.schema import GENDERS
        self.assertIn(f'const BELONG_ADDRESS = "{M.BELONG_ADDRESS}";', self.CHANNEL)
        self.assertIn(f'const BELONG_DOMAIN = "{M.BELONG_DOMAIN}";', self.CHANNEL)
        self.assertIn(f'const HIDDEN_NOTE = "{M.HIDDEN_NOTE}";', self.CHANNEL)
        self.assertEqual(M.SIGNUP_LINK, "https://belong.example/signup/")
        self.assertIn(r"const LINK = /https:\/\/belong\.example\/(signup)\/([0-9a-f]{32})/g;", self.CHANNEL)
        choices = re.search(r"const GENDER_CHOICES = (\[.*?\]);\n", self.CHANNEL).group(1)
        self.assertEqual({g for g, _ in __import__("json").loads(choices)}, set(GENDERS))

    def _node(self, expression: str):
        """The page's pure rendering block, run on its own in node, and the value of one expression after it."""
        import json, shutil, subprocess, tempfile
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        block = re.findall(r"<script>(.*?)</script>", self.CHANNEL, flags=re.S)[0]
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(block + f"\nprocess.stdout.write(JSON.stringify({expression}));\n")
        result = subprocess.run([node, f.name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def _render(self, bodies: list) -> list:
        import json
        return self._node(f"{json.dumps(bodies)}.map(bodyHtml)")

    def test_threads_are_conversations_with_belong_newest_first(self):
        """A real inbox: an address's own messages go "out" to Belong, Belong's comes "in"; each thread is one Belong
        address (its main address, a listing's or a match's), the newest first, and the received ones are marked."""
        import json
        from belong import channel as M
        from tests.test_channel import REN, signed_up
        from tests.test_channel import session as channel_session
        s = channel_session()
        signed_up(s)
        box = s.channel.inbox(REN)
        self.assertEqual({m["direction"] for m in box}, {"in", "out"})
        threads = self._node(f"threadsOf({json.dumps(box)}, 'all').map(t => [t.key, t.list.map(m => m.n)])")
        self.assertGreaterEqual(len(threads), 2)
        for key, ns in threads:
            self.assertTrue(key.endswith("@" + M.BELONG_DOMAIN), key)
            self.assertEqual(ns, sorted(ns))
        lasts = [ns[-1] for _, ns in threads]
        self.assertEqual(lasts, sorted(lasts, reverse=True))
        self.assertEqual(sorted(n for _, ns in threads for n in ns), [m["n"] for m in box])
        sent = self._node(f"threadsOf({json.dumps(box)}, 'out').flatMap(t => t.list.map(m => m.from))")
        self.assertEqual(set(sent), {REN})
        mine = self._node(f"{json.dumps([m for m in box if m['direction'] == 'out'][0])}")
        html = self._node(f"messageHtml({json.dumps(mine)}, {json.dumps(REN)})")
        self.assertIn(f"{REN} (you)", html)

    def test_a_draft_messages_hidden_details_are_drawn_in_the_hidden_look(self):
        """A real draft message (tests/test_channel.py's scenario): its own hidden detail sits in the sunken well with the
        Hidden badge and "Used for matching, never shown"; its shown details sit outside it."""
        from belong import channel as M
        from belong.schema import HIDDEN
        from tests.test_channel import REN, YUKI_SAYS, code_in, inbox, reply_address, send, session, yuki_in_app
        s = session()
        yuki_in_app(s)
        s.verify("B", "Tomas", born(36), "man", REN)
        confirm_body = inbox(s)[-1]["body"]
        s.confirm_channel("B", code_in(s, REN))
        send(s, M.BELONG_ADDRESS, "I live in Osaka.")
        send(s, M.BELONG_ADDRESS, YUKI_SAYS)
        lid = s.slots["B"].listings[0].id
        s.set_visibility("B", lid, {"me:interests": HIDDEN})
        send(s, reply_address(s, REN, "l"), "start")
        draft = inbox(s)[-1]["body"]
        self.assertIn(M.HIDDEN_NOTE, draft)
        hidden_line = draft.split(M.HIDDEN_NOTE, 1)[1].strip().split("\n")[0].strip()
        hidden_value = hidden_line.split(": ", 1)[1]
        shown_line = draft.split("\nShown\n", 1)[1].split("\n")[0].strip()
        shown_value = shown_line.split(": ", 1)[1]
        signup_body = "To use the message channel, first sign up: " + M.SIGNUP_LINK + "ab" * 16
        html, confirm, signup, hostile = self._render([draft, confirm_body, signup_body, "<script>x</script> & 'q'"])
        before, well = html.split('<div class="hidden-well">', 1)
        self.assertIn(hidden_value, well)
        self.assertNotIn(hidden_value, before)
        self.assertIn(shown_value, before)
        self.assertIn('<span class="badge ai">Hidden</span>', well)
        self.assertIn('<div class="hidden-note" style="margin-top: var(--space-2)">Used for matching, never shown</div>',
                      well)
        self.assertNotIn(M.HIDDEN_NOTE, html)  # the line becomes the fixed look, not text
        self.assertIn(code_in(s, REN), confirm)  # the code is text to read, with nothing to click
        self.assertNotIn("data-", confirm)
        self.assertIn('data-signup="' + "ab" * 16 + '"', signup)
        self.assertNotIn("<script>", hostile)
        self.assertIn("&lt;script&gt;x&lt;/script&gt; &amp; &#39;q&#39;", hostile)


if __name__ == "__main__":
    unittest.main()


class DarkTheme(unittest.TestCase):
    """tokens.css carries the design system's dark theme (tools/make_tokens_css.py from tools/ds/tokens.json): every
    token with a dark value again under prefers-color-scheme, guarded by :root:not([data-theme="light"]), and under
    :root[data-theme="dark"]; and it is exactly what the generator writes from the checked-in sources (no hand edits)."""

    def test_both_dark_blocks_hold_every_dark_token(self):
        import json
        css = (PAGE_DIR / "ds" / "tokens.css").read_text()
        tokens = json.loads((PAGE_DIR.parent.parent / "tools" / "ds" / "tokens.json").read_text())
        dark = [t["name"] for fam in ("color", "spacing", "radius", "shadow", "other") for t in tokens[fam]["tokens"]
                if isinstance(t["value"], dict) and "dark" in t["value"]]
        self.assertGreater(len(dark), 40)
        for name in ("surface-rail", "surface-sidebar", "surface-ground", "surface-frame", "surface-profile",
                     "surface-selected", "surface-bubble-me", "surface-bubble-agent", "surface-bubble-them",
                     "accent-navy"):
            self.assertIn(name, dark)
            self.assertIn(f"--{name}:", css[:css.index("@media")])  # in the light theme too
        media = re.search(r'@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme="light"\]\) \{(.*?)\}\s*\}',
                          css, re.S)
        switch = re.search(r':root\[data-theme="dark"\] \{(.*?)\}', css, re.S)
        self.assertIsNotNone(media)
        self.assertIsNotNone(switch)
        for block in (media.group(1), switch.group(1)):
            self.assertEqual(sorted(re.findall(r"--([\w-]+):", block)), sorted(dark))
            self.assertIn("color-scheme: dark;", block)

    def test_tokens_css_is_what_the_generator_writes(self):
        import importlib.util
        import shutil
        import tempfile
        root = PAGE_DIR.parent.parent
        spec = importlib.util.spec_from_file_location("make_tokens_css", root / "tools" / "make_tokens_css.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        with tempfile.TemporaryDirectory() as out:
            shutil.copytree(PAGE_DIR / "ds" / "fonts", Path(out) / "fonts")
            import contextlib
            import io
            with contextlib.redirect_stderr(io.StringIO()):
                text = tool.build(root / "tools" / "ds", Path(out))
        self.assertEqual(text, (PAGE_DIR / "ds" / "tokens.css").read_text())
        self.assertEqual((root / "tools" / "ds" / "tokens" / "theme-dark.css").read_text(),
                         (PAGE_DIR / "ds" / "theme-dark.css").read_text())
