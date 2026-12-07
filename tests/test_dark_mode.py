"""Every page is light, whatever the system's setting (the owner's choice): the dark theme comes only with
data-theme="dark", which only the dashboard's own light/dark button sets (belong/web/app.js), and the dashboard starts
light too. The pages that can turn dark still read in it, through the design system's tokens and their dark values. A
color that doesn't switch is a page that turns unreadable: light text on a white ground, a white band under light text,
the ink wordmark on a near black ground. So:

- no page, stylesheet or page script follows the system's setting (no prefers-color-scheme), nothing but the
  dashboard's button sets data-theme="dark", and the dashboard is light until the person picks dark;

- every token for a surface, a line or text in tools/ds/tokens.json, and every gradient token, has a dark value (the
  palette's own colors, sf-..., are the raw steps the themes are built from, and have none);
- no page, stylesheet or page script under site/ and belong/web/ writes a literal color, outside the exceptions
  CLAUDE.md lists (the notification red, Google's G in Google's colors) and a browser's theme-color, which can't take a
  token and must be the light ground's own color;
- a neutral of the palette (paper, char, ink, black, white: they don't switch) is used only in a page-level value that
  is given again for the dark theme, or in one of the few things drawn in one theme on purpose, each named below with
  its reason;
- the ink wordmark always has its cream twin, and belong.css shows each on its own theme only.

The files are read as they are, comments taken out."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "belong" / "web"
SITE = ROOT / "site"
TOKENS = json.loads((ROOT / "tools" / "ds" / "tokens.json").read_text(encoding="utf-8"))
BELONG_CSS = WEB / "ds" / "belong.css"


def page_files() -> list[Path]:
    """Every page, stylesheet and page script (the generated tokens.css and theme-dark.css are the tokens themselves)."""
    files = [*SITE.glob("*.html"), *SITE.glob("*.css"), *WEB.glob("*.html"), *WEB.glob("*.css"), *WEB.glob("*.js"),
             *(WEB / "tour").glob("*.js"), BELONG_CSS]
    return sorted(set(files))


def without_comments(text: str) -> str:
    """The text without CSS and JavaScript block comments, HTML comments and // line comments (a // after a colon is
    a URL, not a comment)."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    return re.sub(r"(?m)(^|[\s;,)}])//[^\n]*", r"\1", text)


def light_value(name: str) -> str:
    for fam in ("color",):
        for t in TOKENS[fam]["tokens"]:
            if t["name"] == name:
                v = t["value"]["light"] if isinstance(t["value"], dict) else t["value"]
                ref = re.fullmatch(r"\{([\w.-]+)\}", v)
                return light_value(ref.group(1)) if ref else v
    raise KeyError(name)


def dark_value(name: str) -> str:
    t = next(t for t in TOKENS["color"]["tokens"] if t["name"] == name)
    return t["value"]["dark"]


# Google's G, in Google's own colors (CLAUDE.md: the site's "Continue with Google" buttons), inside its own svg.
GOOGLE_G = re.compile(r'<svg class="g"[^>]*>.*?</svg>', re.S)
GOOGLE_COLORS = {"#EA4335", "#4285F4", "#FBBC05", "#34A853"}
# The notification dots' pure red (CLAUDE.md), set once as a page-level value.
NOTIFY = "--notify: #ff0000"
HEX = re.compile(r"(?<![&\w])#[0-9a-fA-F]{3,8}(?![\w-])")
FUNCTION = re.compile(r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(", re.I)
# Every color CSS names (its full list of named colors, and the system colors, which follow the browser's theme, not
# the page's).
CSS_NAMED = """
aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown burlywood
cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray
darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen
darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue
firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew
hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan
lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue
mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred
midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid
palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple
rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue
slategray slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow
yellowgreen
""".split()
SYSTEM_COLORS = """
canvas canvastext linktext visitedtext activetext buttonface buttontext buttonborder field fieldtext highlight
highlighttext selecteditem selecteditemtext mark marktext graytext accentcolor accentcolortext
""".split()
NAMED = re.compile(r"(?<![\w.#$-])(?:%s)(?![\w-])" % "|".join(CSS_NAMED + SYSTEM_COLORS), re.I)
# The properties that paint a color (a mask's black is coverage, not a color anyone sees).
PAINTS = re.compile(r"(?<![\w-])((?:background(?:-color|-image)?|color|fill|stroke|stop-color|caret-color|accent-color|"
                    r"outline(?:-color)?|border(?:-(?:top|right|bottom|left|block|inline))?(?:-color)?|box-shadow|"
                    r"text-shadow|text-decoration(?:-color)?|column-rule(?:-color)?|--[\w-]+)\s*:\s*)([^;{}<>\"'`]*)")
SVG_PAINT = re.compile(r"""\b(fill|stroke|stop-color|color)=(["'])(.*?)\2""")
# A color a script sets: a style property, a canvas's paint, a custom property set from script, or an object's color
# key (a style object, a chart's options); the quoted value is what is painted (a cssText is read as CSS, above).
SCRIPT_PAINT = re.compile(r"""(?:\.style\.(?!cssText\b)[\w$]+\s*=|\b(?:fillStyle|strokeStyle|shadowColor)\s*=|"""
                          r"""\bsetProperty\(\s*(?P<q0>['"`])[^'"`]*(?P=q0)\s*,|"""
                          r"""(?<![\w$-])['"]?(?:color|background(?:Color)?|fill|stroke|stopColor|borderColor|"""
                          r"""outlineColor|caretColor|accentColor|textShadow|boxShadow)['"]?\s*:)\s*"""
                          r"""(?P<q>['"`])(?P<value>[^'"`]*)(?P=q)""")


def literal_colors(path: Path) -> list[str]:
    """What in the file is a literal color (after the allowed exceptions are taken out)."""
    text = path.read_text(encoding="utf-8")
    for svg in GOOGLE_G.findall(text):
        assert set(re.findall(r'fill="([^"]*)"', svg)) <= GOOGLE_COLORS, (path.name, svg[:80])
    text = GOOGLE_G.sub(" ", text)
    for tag in re.findall(r'<meta name="theme-color"[^>]*>', text):
        color = re.fullmatch(r'<meta name="theme-color" content="([^"]*)">', tag)
        assert color, (path.name, "one theme-color, the light ground's, for every system setting", tag)
        assert color.group(1).lower() == light_value("surface-app").lower(), (path.name, color.group(1))
    text = re.sub(r'<meta name="theme-color"[^>]*>', " ", text)
    text = without_comments(text).replace(NOTIFY, " ")
    found = [m.group(0) for m in HEX.finditer(text)] + [m.group(0) for m in FUNCTION.finditer(text)]
    for _, value in PAINTS.findall(text):
        found += NAMED.findall(value)
    for m in SCRIPT_PAINT.finditer(text):
        found += NAMED.findall(m.group("value"))
    for _, _, value in SVG_PAINT.findall(text):
        if not (re.fullmatch(r"none|currentColor|transparent|url\(#[\w-]+\)|\$\{[^}]*\}|", value)
                or HEX.fullmatch(value) or FUNCTION.match(value)):  # (a hex or a function is counted above)
            found.append(value)
    return found


# The neutrals of the palette: they look the same in both themes.
NEUTRAL = re.compile(r"var\(--sf-(?:paper|char|ink|white|black)[\w-]*\)")
# What is drawn in one theme on purpose, by file and rule, and why. Anything else that uses a neutral must be a
# page-level value given again for the dark theme.
ONE_THEME = {
    "site/badges.css": {
        # The association's product in the private badges story wears its own brand, light in either theme (its sand,
        # paper and ink, and the light theme's text inside its screens and cards).
        ".stage": "the association's brand colors",
        ".sb-phone, .lp-screen, .sb-card, .sb-stats": "the association's product keeps the light theme's text",
        ".sb-phone": "the association's app",
        ".sb-hero": "the association's app",
        ".sb-hero .house": "the association's picture",
        ".lp-screen": "the association's site",
        ".lp-hero": "the association's site",
        ".lp-scene .house": "the association's picture",
        ".stage .lp-runs": "the association's site",
        ".sb-card, .sb-stats": "the association's app",
        ".lp-base": "a laptop's metal base",
        ".sb-devices::before": "a shadow, dark in either theme",
        # The developer's code editor is dark in either theme, as editors are.
        ".sb-editor": "a code editor", ".sb-tab": "a code editor", ".sb-tab span": "a code editor",
        ".sb-editor pre": "a code editor", ".sb-editor .c": "a code editor", ".caret": "a code editor's caret",
    },
    "belong/web/app.css": {
        ".tour-caption": "a film's caption: light text on a dark veil in either theme",
        ".pop-row.danger:hover, .pop-row.danger:focus-visible": "Delete listing hovered: the destructive button's light "
                                                                 "text on the error red in either theme",
    },
    "belong/web/ds/belong.css": {
        ".btn.destructive": "light text on the error red in either theme",
        ".switch .track::after": "the off switch's thumb, a mid gray in either theme",
    },
    "site/account.html": {
        "dialog::backdrop": "the light theme's veil (the dark theme's is given again, the system's overlay)",
    },
}


def rules(text: str) -> list[tuple[str, str]]:
    """Each innermost CSS rule as (selector, body), whitespace collapsed."""
    return [(" ".join(s.split()), b) for s, b in re.findall(r"([^{};]+)\{([^{}]*)\}", text)]


def given_for_dark(name: str, texts: list[str]) -> bool:
    """Whether a page-level value is given again for the dark theme (on the page's own switch; the same rules give it
    for the system's setting, which test_both_switches_say_the_same checks)."""
    return any('[data-theme="dark"]' in sel and re.search(rf"(?<![\w-]){re.escape(name)}\s*:", body)
               for text in texts for sel, body in rules(text))


class TheTokensHaveADarkTheme(unittest.TestCase):
    def test_every_surface_line_text_and_gradient_token_has_a_dark_value(self):
        """The palette's raw steps (sf-...) stay as they are; every token a page paints a surface, a line or text
        with switches, and so does every gradient (the page ground's gradient-app once stayed white in the dark
        theme, under light text)."""
        missing, checked = [], 0
        for fam in ("color", "other", "shadow"):
            for t in TOKENS[fam]["tokens"]:
                value = t["value"]
                text = json.dumps(value)
                if fam == "color" and t["name"].startswith("sf-"):
                    continue
                if fam != "color" and "gradient" not in text:
                    continue
                checked += 1
                if not (isinstance(value, dict) and "dark" in value):
                    missing.append(t["name"])
        self.assertGreater(checked, 40)
        self.assertEqual(missing, [])
        css = (WEB / "ds" / "tokens.css").read_text(encoding="utf-8")
        dark = css[css.index(':root[data-theme="dark"] {'):]
        self.assertIn("--gradient-app: linear-gradient(180deg, #121212 0%, #121212 100%);", dark)
        self.assertIn(f"#{dark_value('surface-app').lstrip('#')} 0%", dark)  # the ground's own dark color


class ThePagesFollowTheTheme(unittest.TestCase):
    def test_no_literal_colors(self):
        files = page_files()
        self.assertGreater(len(files), 25)
        for path in files:
            self.assertEqual(literal_colors(path), [], str(path.relative_to(ROOT)))

    def test_the_check_finds_a_literal_color(self):
        """The check itself: each kind of literal color is found, and the exceptions are only what they say."""
        import tempfile
        cases = {
            "a { color: #fff; }": 1, "a { background: rgba(0, 0, 0, .5); }": 1, "a { background: white; }": 1,
            "a { border: 1px solid black; }": 1, '<path fill="#123456"/>': 1, '<path fill="red"/>': 1,
            "ctx.fillStyle = '#abcdef';": 1, "a { --x: hsl(0 0% 50%); }": 1,
            "el.style.background = 'white';": 1, "ctx.fillStyle = 'black';": 1, "ctx.strokeStyle = `teal`;": 1,
            "<path fill='white'/>": 1, "a { color: whitesmoke; }": 1, "a { color: lightgray; }": 1,
            "a { background: crimson; }": 1, "a { border-color: darkgray }": 1, "x = {color: 'white'}": 1,
            "a { fill: teal }": 1, "x = {backgroundColor: \"rebeccapurple\"}": 1, "a { color: canvastext; }": 1,
            "el.style.setProperty('--ground', 'ivory');": 1, "el.style.cssText = 'color: white';": 1,
            "el.style.color = 'var(--text-primary)';": 0, 'badge("olive", "Sent")': 0, '<div class="field">': 0,
            "a { white-space: nowrap; }": 0, "a { mask-image: linear-gradient(transparent, black); }": 0,
            "/* on white */ a { color: var(--text-primary); }": 0, "a { --notify: #ff0000; }": 0,
            '<a href="#top">x</a> TRUST.md &#130;': 0, '<path fill="currentColor"/>': 0,
            '<svg class="g" viewBox="0 0 48 48"><path fill="#EA4335" d=""/></svg>': 0,
            '<meta name="theme-color" content="#ffffff">': 0,
        }
        with tempfile.TemporaryDirectory() as tmp:
            for text, want in cases.items():
                path = Path(tmp) / "page.html"
                path.write_text(text, encoding="utf-8")
                self.assertEqual(len(literal_colors(path)), want, text)
            for tag in ('<meta name="theme-color" content="#121212" media="(prefers-color-scheme: dark)">',
                        '<meta name="theme-color" content="#121212">'):
                path.write_text(tag, encoding="utf-8")
                with self.assertRaises(AssertionError):  # never one for the system's dark setting, never a dark one
                    literal_colors(path)
            path.write_text('<svg class="g"><path fill="#000000"/></svg>', encoding="utf-8")
            with self.assertRaises(AssertionError):  # only Google's own colors inside its G
                literal_colors(path)

    def test_the_palettes_neutrals_switch_or_are_drawn_in_one_theme_on_purpose(self):
        belong_css = without_comments(BELONG_CSS.read_text(encoding="utf-8"))
        seen = set()
        for path in page_files():
            name = str(path.relative_to(ROOT))
            text = without_comments(path.read_text(encoding="utf-8"))
            allowed = ONE_THEME.get(name, {})
            for m in NEUTRAL.finditer(text):
                open_at = text.rfind("{", 0, m.start())
                style = text.rfind("<style>", 0, open_at)
                start = max([text.rfind(c, 0, open_at) for c in "{};"] + ([style + len("<style>") - 1] if style >= 0 else []))
                selector = " ".join(text[start + 1:open_at].split())
                decl_start = max(text.rfind(c, 0, m.start()) for c in "{;")
                prop = text[decl_start + 1:m.start()].split(":")[0].strip()
                if prop.startswith("--") and given_for_dark(prop, [text, belong_css]):
                    continue
                self.assertIn(selector, allowed, f"{name}: {prop} in {selector!r} uses {m.group(0)}, which doesn't "
                                                 "switch: give the value again for the dark theme, or say why it is "
                                                 "drawn in one theme")
                seen.add((name, selector))
        unused = {(f, s) for f, sels in ONE_THEME.items() for s in sels} - seen
        self.assertEqual(unused, set())  # the list says only what is so

    def test_nothing_follows_the_systems_setting(self):
        """Light whatever the system says: no page, stylesheet or script reads prefers-color-scheme or guards a rule
        with :root:not([data-theme="light"]) (the old way of following it), tokens.css included."""
        for path in page_files() + [WEB / "ds" / "tokens.css", BELONG_CSS]:
            text = without_comments(path.read_text(encoding="utf-8"))
            self.assertNotIn("prefers-color-scheme", text, str(path.relative_to(ROOT)))
            self.assertNotIn(':root:not([data-theme="light"])', text, str(path.relative_to(ROOT)))
        tokens = (WEB / "ds" / "tokens.css").read_text(encoding="utf-8")
        self.assertIn(':root[data-theme="dark"] {', tokens)  # the dark theme is still there, for the button

    def test_only_the_dashboards_button_turns_a_page_dark_and_it_starts_light(self):
        for path in page_files():
            text = without_comments(path.read_text(encoding="utf-8"))
            # The page's own theme: on <html>, or set from a script (one panel drawn dark inside a page, like the
            # switched-off connector mockup's chat app, is part of that page's picture, not its theme).
            sets = re.findall(r'<html\b[^>]*data-theme="dark"|documentElement\.dataset\.theme\s*=|'
                              r'documentElement\.setAttribute\(\s*["\']data-theme', text)
            # The dashboard's button; and the match card, which shows inside the person's own AI app (ChatGPT,
            # Claude) and takes that app's theme from its host, so it matches the chat it sits in.
            if path.name in ("app.js", "match-card.html"):
                continue
            self.assertEqual(sets, [], str(path.relative_to(ROOT)))
        app = without_comments((WEB / "app.js").read_text(encoding="utf-8"))
        self.assertIn('document.documentElement.dataset.theme = theme === "dark" ? "dark" : "light";', app)
        self.assertIn('function isDark() { return document.documentElement.dataset.theme === "dark"; }', app)


class TheWordmarkHasATwin(unittest.TestCase):
    INK = re.compile(r'<img\b[^<>]*belong-wordmark(?:-small)?-ink\.svg[^<>]*>')

    def test_every_ink_wordmark_is_followed_by_its_cream_twin(self):
        count = 0
        for path in page_files():
            if path.name == "_gate.html":  # the pre-launch gate swaps its own pair (tests/test_site.py)
                continue
            text = path.read_text(encoding="utf-8")
            for m in self.INK.finditer(text):
                count += 1
                ink = m.group(0)
                self.assertRegex(ink, r'class="[^"]*\bon-light\b', (path.name, ink))
                twin = re.match(r"""(?:['"`]\s*\+\s*['"`])?(<img\b[^<>]*>)""", text[m.end():])  # (a script may join two strings)
                self.assertIsNotNone(twin, (path.name, ink))
                self.assertIn("belong-wordmark-small-cream.svg", twin.group(1), path.name)
                self.assertRegex(twin.group(1), r'class="[^"]*\bon-dark\b', path.name)
                strip = lambda tag: re.sub(r'\s(?:src|class)="[^"]*"', "", tag)  # noqa: E731
                self.assertEqual(strip(ink), strip(twin.group(1)), path.name)  # the same size, alt and the rest
        self.assertGreaterEqual(count, 13)  # (the trust page's, the shared menu's and the landing page's phone went with them)

    def test_belong_css_shows_each_on_its_own_theme(self):
        css = " ".join(BELONG_CSS.read_text(encoding="utf-8").split())
        for rule in (':root:not([data-theme="dark"]) .on-dark { display: none !important; }',
                     ':root[data-theme="dark"] .on-light { display: none !important; }'):
            self.assertIn(rule, css)


if __name__ == "__main__":
    unittest.main()
