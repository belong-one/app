"""Turn the tokens.json of the Belong design system into belong/web/ds/tokens.css.

The design system is the "Belong." Design System artifact
(https://claude.ai/artifact/KDPcQmxczT7iQ7Kcgt1et6). Its sources are kept in tools/ds/ (tokens.json and
tokens/theme-dark.css, as downloaded from the artifact's project/ folder; its fonts live in belong/web/ds/fonts).
To update, download the artifact's project/ folder over tools/ds/ and run:

    python3 tools/make_tokens_css.py tools/ds belong/web/ds

This copies the fonts (one missing from the source keeps the copy already there, with a warning) and the dark theme
file, and writes tokens.css with every token as a CSS variable: the light theme in :root, and every token that has a
dark value again under @media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { ... } } (a page follows
the system unless it sets data-theme="light") and under :root[data-theme="dark"] (the page's own switch).
belong/web/ds/belong.css (the components) is written by hand from tokens.
"""
import json
import re
import shutil
import sys
from pathlib import Path

FAMILIES = ("color", "spacing", "radius", "shadow", "other", "fontWeight", "lineHeight", "letterSpacing", "timing")
GUARD = ':root:not([data-theme="light"])'


def css_value(v, theme: str = "light") -> str:
    if isinstance(v, dict):
        v = v.get(theme, v.get("light", next(iter(v.values()))))
    v = str(v)
    m = re.fullmatch(r"\{([A-Za-z0-9_.-]+)\}", v)
    return f"var(--{m.group(1)})" if m else v


def build(src: Path, out: Path) -> str:
    """tokens.css's text from the sources in src; fonts copied into out/fonts."""
    t = json.loads((src / "tokens.json").read_text())
    (out / "fonts").mkdir(parents=True, exist_ok=True)
    lines = ["/* Belong design system: generated from tokens.json (design system artifact",
             "   https://claude.ai/artifact/KDPcQmxczT7iQ7Kcgt1et6). Do not edit by hand; regenerate. */", ""]
    for f in t["type"]["fonts"]:
        name = Path(f["file"]).name
        if (src / f["file"]).is_file():
            shutil.copy(src / f["file"], out / "fonts" / name)
        elif not (out / "fonts" / name).is_file():
            raise SystemExit(f"font {f['file']} is in neither {src} nor {out / 'fonts'}")
        else:
            print(f"kept fonts/{name}: not in {src}", file=sys.stderr)
        lines.append("@font-face { font-family: '%s'; src: url('fonts/%s') format('woff2'); font-weight: %s; "
                     "font-style: %s; font-display: swap; }" % (f["family"], name, f["weight"], f.get("style", "normal")))
    lines += ["", ":root {"]
    dark = []
    for fam in FAMILIES:
        lines.append(f"  /* {fam} */")
        for tok in t[fam]["tokens"]:
            lines.append(f"  --{tok['name']}: {css_value(tok['value'])};")
            if isinstance(tok["value"], dict) and "dark" in tok["value"]:
                dark.append(f"--{tok['name']}: {css_value(tok['value'], 'dark')};")
    lines.append("  /* type */")
    fams = t["type"]["families"]
    for key in ("display", "body", "mono"):
        lines.append(f"  --font-{key}: {fams[key]};")
    for group in t["type"]["groups"]:
        family = f"var(--font-{group['family']})"
        for s in group["styles"]:
            lines.append(f"  --text-{s['name']}: {s['fontWeight']} {s['fontSize']}/{s['lineHeight']} {family};")
    lines.append("}")
    if dark:
        lines += ["", "/* The dark theme: following the system unless a page sets data-theme=\"light\", */",
                  "@media (prefers-color-scheme: dark) {", f"  {GUARD} {{"]
        lines += [f"    {d}" for d in dark] + ["    color-scheme: dark;", "  }", "}",
                                                "/* and on the page's own switch. */", ':root[data-theme="dark"] {']
        lines += [f"  {d}" for d in dark] + ["  color-scheme: dark;", "}"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    src, out = Path(sys.argv[1]), Path(sys.argv[2])  # tools/ds, belong/web/ds
    out.mkdir(parents=True, exist_ok=True)
    text = build(src, out)
    (out / "tokens.css").write_text(text)
    shutil.copy(src / "tokens" / "theme-dark.css", out / "theme-dark.css")
    print("wrote", out / "tokens.css", text.count("\n"), "lines")
