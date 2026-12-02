"""Every image a page builds in the browser must be one the page's own security policy lets it load (SPEC §6.2).

A page that draws a picture from a blob: URL while its policy's img-src has no blob: fails silently: the picture never
loads (a proof photo was never added, though the person chose one). This reads each page's script and the policy the
server sends with it. No network."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from belong import server

WEB = Path(server.__file__).resolve().parent / "web"


def img_sources(csp: str) -> set:
    m = re.search(r"img-src ([^;]+)", csp)
    return set(m.group(1).split()) if m else set()


class PageImagesFollowThePolicy(unittest.TestCase):
    def test_no_page_makes_a_blob_url_its_policy_refuses(self):
        allowed = img_sources(server.SECURITY_HEADERS["Content-Security-Policy"])
        for page in sorted(WEB.glob("*.js")) + sorted(WEB.glob("*.html")):
            text = page.read_text(encoding="utf-8")
            if "createObjectURL" in text:
                self.assertIn("blob:", allowed, f"{page.name} makes a blob: URL, which img-src refuses")

    def test_the_proof_photo_is_read_as_a_data_url(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        body = js[js.index("function shrinkPhoto"):js.index("async function sendProof")]
        self.assertIn("readAsDataURL", body)
        self.assertIn("data:", img_sources(server.SECURITY_HEADERS["Content-Security-Policy"]))


class SentBackWordsMatch(unittest.TestCase):
    def test_the_card_says_why_a_proof_went_back_in_the_servers_words_as_an_error(self):
        from belong import badges
        js = (WEB / "app.js").read_text(encoding="utf-8")
        block = js[js.index("const AGAIN_WORDS"):js.index("};", js.index("const AGAIN_WORDS"))]
        for code, words in badges.AGAIN.items():
            self.assertIn(f'{code}: "{words}"', block.replace("\n", " ").replace("\n  ", " "))
            self.assertIn("Please send", words)
        self.assertEqual(set(badges.AGAIN), set(badges.SENT_BACK))
        self.assertTrue(set(badges.RESEND) < set(badges.SENT_BACK))
        self.assertIn('class="body-s text-error" role="alert"', js)


if __name__ == "__main__":
    unittest.main()


class EveryCardTheAgentMayAttachCanBeShown(unittest.TestCase):
    """A card kind the main agent may attach that the Warden's view check (or the audit's own copy) doesn't know makes
    the whole web app view refused, again on every poll while that card is in the chat: the site looks down. Every
    kind main_agent.CARD_KINDS lists must pass both, so a new kind can't be added in one place only."""

    def test_each_card_kind_passes_the_warden_and_the_audit(self):
        from belong import leaks, main_agent, warden
        self.assertEqual(set(main_agent.CARD_KINDS), set(warden.APP_CARD_KINDS))
        bare = set(main_agent.CARD_KINDS) - set(leaks._A26_CARDS_NAMED)
        self.assertEqual(bare, set(leaks._A26_CARDS_BARE))
        self.assertEqual(set(warden._APP_CARD_NO_ID), set(leaks._A26_CARDS_BARE))
