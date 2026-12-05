"""The web pages: every page's script parses, and the dark theme's tokens."""
from __future__ import annotations

import re
import unittest
from pathlib import Path


PAGE_DIR = Path(__file__).resolve().parent.parent / "belong" / "web"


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


if __name__ == "__main__":
    unittest.main()


class DarkTheme(unittest.TestCase):
    """tokens.css carries the design system's dark theme (tools/make_tokens_css.py from tools/ds/tokens.json): every
    token with a dark value again under :root[data-theme="dark"] only (never the system's setting: every page is light
    unless the dashboard's button says dark); and it is exactly what the generator writes from the checked-in sources
    (no hand edits)."""

    def test_the_dark_block_holds_every_dark_token(self):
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
            self.assertIn(f"--{name}:", css[:css.index(':root[data-theme="dark"]')])  # in the light theme too
        self.assertNotIn("prefers-color-scheme", css)
        switch = re.search(r':root\[data-theme="dark"\] \{(.*?)\}', css, re.S)
        self.assertIsNotNone(switch)
        for block in (switch.group(1),):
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
