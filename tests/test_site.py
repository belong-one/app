"""The public website (site/, built by tools/build_site.py): its pages (the landing page, the Use page, whose
technical part is made from site/use.md, with badges between the ways in and that part, the developer page, whose
technical part is made from site/developers.md, Sign in and the account) and the plain text published for AI agents
(use.md, developers.md, llms.txt) say Belong
the way every page does, use the design system's words, logo and tokens only, never reuse the demo's examples,
never link to the internal demo or the source repository, never overclaim privacy, and load nothing from any other
host, so visiting it tells no third party anything."""
from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_copy import _unescape, _wordmarks, name_mid_sentence, shown_strings
from tests.test_neutral import ACTIVITY_WORDS, said

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402

_TMP = tempfile.TemporaryDirectory()
OUT = Path(_TMP.name) / "site"


def setUpModule():
    build_site.build(OUT)


def tearDownModule():
    _TMP.cleanup()


def pages() -> list[Path]:
    """Every page a visitor can open: the built site, so the documentation is read as it is shown."""
    return sorted(OUT.rglob("*.html"))


def texts() -> list[Path]:
    """The plain text published for AI agents to read."""
    return sorted([*OUT.rglob("*.md"), *OUT.rglob("*.txt")])


def text_of(page: Path) -> str:
    """Everything a visitor, an agent or a search result reads: shown strings and the page's description, or a
    plain text file whole."""
    if page.suffix in (".md", ".txt"):
        return page.read_text(encoding="utf-8")
    html = page.read_text(encoding="utf-8")
    extra = re.findall(r"""<meta\s+name="description"\s+content="([^"]*)\"""", html)
    return " ".join(_unescape(s) for s in shown_strings(page) + extra)


class TheSiteSpeaksLikeBelong(unittest.TestCase):
    def test_the_pages_are_there(self):
        """The pages, by the owner's choice: the landing page, the Use page, which carries badges too, Sign in, the
        developer page, and the account page (here since 2026-11-21, so the site reads as one with it; its data comes
        from the account site)."""
        self.assertEqual({str(p.relative_to(OUT)) for p in pages()},
                         {"index.html", "use.html", "signin.html", "developers.html", "account.html"})
        self.assertEqual({str(p.relative_to(OUT)) for p in texts()}, {"use.md", "developers.md", "llms.txt"})

    def test_the_name_has_no_stop_and_the_logo_is_the_design_systems(self):
        """In text the name is Belong; the logo is the design system's own file (ink, or cream on the black footer),
        never typed, linked home."""
        for page in pages():
            self.assertEqual([h for s in shown_strings(page) for h in name_mid_sentence(_unescape(s))], [], page.name)
            html = page.read_text(encoding="utf-8")
            self.assertEqual(_wordmarks(html), [], page.name)
            logos = re.findall(r'<a class="logo" href="\./"><img src="ds/logo/belong-wordmark-small-(?:ink|cream)\.svg" alt="Belong"', html)
            self.assertEqual(len(logos), 2, page.name)  # top bar and footer
        for text in texts():
            self.assertEqual(name_mid_sentence(text.read_text(encoding="utf-8")), [], text.name)

    def test_the_pre_launch_gate_shows_the_wordmark_for_its_theme(self):
        """The gate's ground is the page's own (white, or near black in the dark theme): the ink wordmark on the light
        theme, the cream one on the dark theme, by the same rule the tokens switch by (dark only on a page that says
        data-theme="dark"; never the system's setting)."""
        for page in pages():
            html = page.read_text(encoding="utf-8")
            self.assertIn('class="gate-light" src="ds/logo/belong-wordmark-small-ink.svg"', html, page.name)
            self.assertIn('class="gate-dark" src="ds/logo/belong-wordmark-small-cream.svg"', html, page.name)
            css = re.sub(r"\s+", " ", html)
            self.assertIn(".gate .gate-dark { display: none; }", css, page.name)
            self.assertNotIn("prefers-color-scheme", css, page.name)
            self.assertIn(':root[data-theme="dark"] .gate .gate-light { display: none; } '
                          ':root[data-theme="dark"] .gate .gate-dark { display: block; }', css, page.name)

    def test_no_metaphor_no_synonyms_for_shown_and_hidden_no_emoji(self):
        """No room, vault, safe, lock or shield; a detail is "shown" or "hidden", never "secret", "public",
        "private" or "visible" ("tokens are secret", "public infrastructure" and "safe to show" are other things)."""
        for page in pages() + texts():
            text = text_of(page).lower().replace("roommate", "")
            for pattern in (r"\broom", r"\bvaults?\b", r"\b(?:a|the) safe\b", r"\b(?:un)?lock(?:ed|s)?\b", r"\bpadlock",
                            r"\bshields?\b", r"\bvisible\b",
                            r"\b(?:secret|public|private) (?:details?|fields?|profiles?|listings?|data)\b",
                            r"\b(?:is|are|made|make|kept|keep|stays?) public\b"):
                self.assertFalse(re.search(pattern, text), (page.name, pattern))
            self.assertFalse(re.search("[\U0001F300-\U0001FAFF☀-➿]", text), page.name)

    def test_it_never_overclaims_privacy(self):
        """The promise is between people: Belong runs the matcher and can see what it holds, so no page ever says "not
        even we can see it". (By the owner's choice the site reads as the finished product, with no status labels.)"""
        for page in pages() + texts():
            self.assertFalse(re.search(r"not even (we|us|belong)|no one at belong|can't access it|even the people who run",
                                       text_of(page).lower()), page.name)

    def test_no_example_of_the_demo(self):
        """The site's examples are its own, never the synthetic people's stories, hobbies or subjects."""
        for page in pages() + texts():
            text = text_of(page)
            self.assertEqual([w for w in ACTIVITY_WORDS if said(w, text)], [], page.name)

    def test_styled_only_with_tokens(self):
        """No color of its own: every color comes from the design system's tokens."""
        for path in [*SITE.rglob("*.css"), *SITE.rglob("*.html")]:
            css = path.read_text(encoding="utf-8")
            if path.suffix == ".html":
                css = " ".join(re.findall(r"<style\b[^>]*>(.*?)</style>", css, flags=re.S) +
                               re.findall(r'style="([^"]*)"', css))
            css = re.sub(r"/\*.*?\*/", " ", css, flags=re.S)
            self.assertFalse(re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla|oklch)\(", css), path.name)


class TheBuiltSite(unittest.TestCase):
    def test_no_link_to_the_source_repository(self):
        """By the owner's choice the site doesn't point at the code: no GitHub link or address anywhere."""
        for path in pages() + texts():
            self.assertNotIn("github", path.read_text(encoding="utf-8").lower(), path.name)

    def test_the_store_buttons_stay_hidden_while_they_lead_to_no_app_of_ours(self):
        # Each points at a store's front page until Belong's own is there: nobody is sent to one that isn't Belong's.
        seen = 0
        for page in sorted(OUT.rglob("*.html")):
            text = page.read_text(encoding="utf-8")
            for block in re.findall(r'<div class="stores[^>]*>.*?</div>', text, re.S):
                seen += 1
                if re.search(r'href="https://(?:apps\.apple\.com/|play\.google\.com/store/apps)"', block):
                    self.assertRegex(block.split(">")[0], r"\bhidden\b", page.name)
        self.assertGreater(seen, 1)

    def test_no_link_to_the_internal_demo(self):
        """The demo and its pages (/demo, /trust, /connector, /inspector, its host) are internal."""
        for page in pages():
            for ref in re.findall(r'href="([^"]+)"', page.read_text(encoding="utf-8")):
                self.assertFalse(re.search(r"sslip\.io|^/(?:demo|trust|connector|inspector|chat|login)\b", ref),
                                 (page.name, ref))

    def test_motion_can_be_stopped(self):
        """Anything that moves does so only without reduced motion: CSS animation only inside its media query, and a
        script that plays something checks it first, so reduced motion shows the resting markup, the last frame.
        (By the owner's choice the landing page's film has no pause button; it plays only while on screen.)"""
        for path in [*SITE.rglob("*.css"), *SITE.rglob("*.html")]:
            text = path.read_text(encoding="utf-8")
            outside = re.sub(r"@media \(prefers-reduced-motion: no-preference\) \{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}",
                             "", text)
            self.assertFalse(re.search(r"\banimation\s*:", outside), path.name)
            for script in re.findall(r"<script\b[^>]*>(.*?)</script>", text, flags=re.S):
                if re.search(r"\bset(?:Timeout|Interval)\b|requestAnimationFrame", script):
                    self.assertIn('matchMedia("(prefers-reduced-motion: reduce)")', script, path.name)

    def test_every_page_is_filled_in(self):
        for page in pages():
            self.assertNotIn("{{", page.read_text(encoding="utf-8"), page.name)

    def test_every_markdown_file_becomes_a_page_and_stays_text(self):
        """Each Markdown file (not a shared piece, whose name starts with "_") is published as its text, every shared
        piece put in place and nothing else changed, and becomes a page with its title."""
        for doc in SITE.rglob("*.md"):
            if doc.name.startswith("_"):
                continue
            page = OUT / doc.relative_to(SITE).with_suffix(".html")
            title = doc.read_text(encoding="utf-8").splitlines()[0].removeprefix("# ")
            self.assertIn(f">{title}</h2>", page.read_text(encoding="utf-8"), doc.name)
            self.assertEqual((OUT / doc.relative_to(SITE)).read_text(encoding="utf-8"),
                             build_site.strip_verify(build_site.include(doc.read_text(encoding="utf-8")),
                                                     build_site.verify_on()))
            self.assertNotIn("<!--#include", (OUT / doc.relative_to(SITE)).read_text(encoding="utf-8"), doc.name)

    def test_every_local_link_and_file_is_there(self):
        for page in pages():
            html = page.read_text(encoding="utf-8")
            for ref in re.findall(r'(?:href|src)="([^"]+)"', html):
                if re.match(r"https?://|mailto:", ref):
                    continue
                path, _, anchor = ref.partition("#")
                target = (page.parent / path).resolve() if path else page
                if target.is_dir():
                    target = target / "index.html"
                self.assertTrue(target.exists(), (page.name, ref))
                if anchor:
                    self.assertIn(f'id="{anchor}"', target.read_text(encoding="utf-8"), (page.name, ref))
        for css in OUT.rglob("*.css"):
            for ref in re.findall(r"url\(['\"]?([^'\")]+)", css.read_text(encoding="utf-8")):
                self.assertTrue((css.parent / ref).exists(), (css.name, ref))

    def test_the_city_lists_credit_is_published(self):
        """The world city list (belong/places.tsv) is GeoNames' data under CC BY 4.0, which asks for credit: the
        developer page, and its Markdown for agents, give it with the license."""
        for name in ("developers.html", "developers.md"):
            text = (OUT / name).read_text(encoding="utf-8")
            self.assertIn("https://www.geonames.org", text, name)
            self.assertIn("https://creativecommons.org/licenses/by/4.0/", text, name)
            self.assertIn("CC BY 4.0", text, name)

    def test_nothing_loads_from_another_host(self):
        """Stylesheets, scripts, fonts, images and icons all come from the site itself: no CDN, font service or
        analytics ever learns who visited. Only plain links (the source code) point elsewhere."""
        for path in OUT.rglob("*"):
            if path.suffix == ".html":
                html = path.read_text(encoding="utf-8")
                self.assertFalse(re.search(r"<script\b[^>]*\bsrc=", html), path.name)
                for tag in re.findall(r"<(?:link|img|source|iframe|video|audio|embed|object)\b[^>]*>", html, flags=re.I):
                    self.assertFalse(re.search(r"""(?:href|src|data)=["']?(?:https?:)?//""", tag), (path.name, tag))
            if path.suffix in (".html", ".css"):
                text = path.read_text(encoding="utf-8")
                self.assertFalse(re.search(r"url\(['\"]?(?:https?:)?//|@import", text), path.name)


class TheSignInPageUsesTheAccountSite(unittest.TestCase):
    """Sign in and New user? on the website call the account site's routes (TRUST.md #129): its origin comes from the
    build (APP_ORIGIN, or --app for a local preview), nothing else is called, and no page links an account page here."""

    def test_the_app_origin_comes_from_the_build(self):
        page = (OUT / "signin.html").read_text(encoding="utf-8")
        self.assertIn('<meta name="belong-app" content="https://app.belong.one">', page)
        with tempfile.TemporaryDirectory() as d:
            build_site.build(Path(d) / "s", app="http://localhost:8000")
            local = (Path(d) / "s" / "signin.html").read_text(encoding="utf-8")
        self.assertIn('<meta name="belong-app" content="http://localhost:8000">', local)
        for bad in ("http://belong.one", "https://evil.example/x", "javascript:alert(1)", "http://localhost"):
            with self.assertRaises(ValueError, msg=bad):
                build_site.app_origin(bad)

    def test_it_calls_only_the_account_sites_sign_in_routes(self):
        page = (OUT / "signin.html").read_text(encoding="utf-8")
        called = set(re.findall(r'call\("(/[a-z/_]+)"', page))
        self.assertEqual(called, {"/auth/whoami", "/auth/pending", "/auth/puzzle", "/auth/sms_start", "/auth/signup"})
        # Signing in is Google only: no email and password, no passkey.
        # (The pre-launch gate's own password field is the site's, outside <main>.)
        main = page[page.index('<main class="signin">'):]
        self.assertNotRegex(main, r'type="(?:email|password)"|passkey|/auth/signin')
        # (sms_start only where the page has a phone number field, which is there only with text messages on.)
        self.assertIn('credentials: "include"', page)
        own = (SITE / "signin.html").read_text(encoding="utf-8")  # its own script (the pre-launch gate is shared)
        self.assertNotIn("localStorage", own)
        self.assertNotIn("document.cookie", own)
        self.assertIn('/auth/google/start?to=dashboard', page)
        self.assertNotRegex(page, r"[Ff]orgot")  # no reset by email: nothing about one

    def test_signed_in_the_nav_is_the_account_menu_and_signing_in_comes_back_here(self):
        """Every page with the nav swaps Sign in for the account menu once whoami says signed in: Account (this site's
        account page), Web app, Admin only for staff, and Log out (the app's /auth/logout), no Badges; signing in
        returns to the landing page, except a tour link, which goes on to the tour."""
        for name in ("index.html", "use.html", "developers.html", "account.html"):
            page = (OUT / name).read_text(encoding="utf-8")
            self.assertIn('id="nav-signin"', page, name)
            menu = page[page.index('/auth/whoami"'):]
            self.assertIn('["Account", "account.html"]', menu, name)
            for label, path in (("Web app", "/"), ("Admin", "/staff")):
                self.assertIn(f'["{label}", APP + "{path}"]', menu, name)
            self.assertNotIn("Badges", menu[:menu.index("</script>")], name)
            self.assertIn('if (me.staff) items.push(["Admin"', menu, name)
            self.assertIn('APP + "/auth/logout", { method: "POST", credentials: "include"', menu, name)
            self.assertNotIn('a.textContent = "Account"', page, name)
        page = (OUT / "signin.html").read_text(encoding="utf-8")
        self.assertIn('const AFTER = location.hash === "#tour" ? APP + "/#tour" : "./";', page)
        self.assertIn("location.replace(AFTER)", page)

    def test_what_the_server_turns_off_stays_hidden(self):
        """Google starts hidden and shows only when /auth/whoami says it is on; a component's own display (.btn's
        inline-flex) must not undo hidden, and without it the page says signing in isn't available."""
        own = (SITE / "signin.html").read_text(encoding="utf-8")
        self.assertRegex(own, r"\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}")
        self.assertIn('class="btn secondary block google" hidden', own)
        self.assertIn('id="off" role="alert" hidden', own)
        self.assertIn('$("off").hidden = !!me.google;', own)

    def test_no_page_links_an_account_page_here(self):
        for page in pages():
            self.assertNotRegex(page.read_text(encoding="utf-8"), r'href="[^"]*account\.html', page.name)


class TheMarkdownReader(unittest.TestCase):
    def test_what_the_docs_use(self):
        title, body, toc = build_site.markdown(
            "# A title\n\nSome **bold** and `a <tag>` and [a link](https://x.example).\n\n## 1. First part\n\n"
            "- one\n  continued\n- two\n  - nested\n- three\n\n| a | b |\n|---|---|\n| `x` | y |\n\n"
            "```json\n{\"k\": \"<v>\"}\n```\n")
        self.assertEqual(title, "A title")
        self.assertEqual(toc, [("1-first-part", "1. First part")])
        self.assertIn("<strong>bold</strong> and <code>a &lt;tag&gt;</code>", body)
        self.assertIn('<a href="https://x.example">a link</a>', body)
        self.assertIn("<ul><li>one continued</li><li>two<ul><li>nested</li></ul></li><li>three</li></ul>", body)
        self.assertIn("<td><code>x</code></td><td>y</td>", body)
        self.assertIn("<pre><code>{&quot;k&quot;: &quot;&lt;v&gt;&quot;}</code></pre>", body)


if __name__ == "__main__":
    unittest.main()
