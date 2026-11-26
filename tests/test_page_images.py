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
        self.assertEqual(set(badges.AGAIN), set(badges.RESEND))
        self.assertIn('class="body-s text-error" role="alert"', js)


if __name__ == "__main__":
    unittest.main()
