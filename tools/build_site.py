"""Build the public website (site/) into a folder any static host can serve.

    python3 tools/build_site.py                      # into out/site, for https://app.belong.one
    python3 tools/build_site.py --out /tmp/site
    python3 tools/build_site.py --app http://localhost:8000   # a local preview against the local account site

The account site (app.belong.one) does the signing in: "{{app}}" in a page, Markdown file or text is replaced by its
origin (APP_ORIGIN, or --app: https, or http://localhost:<port> for a local preview), so the sign-in page's script calls
its routes there; the account page itself lives on the account site, not here.

Copies site/ as it is, puts each shared piece in place (a line "<!--#include _name.html-->" in a page, or
"<!--#include _name.md-->" in a Markdown file, becomes that file of site/: the private badges story on the landing
and developer pages, the sections the Use and developer documents share), and adds the Belong design system's files from belong/web/ds (tokens.css, belong.css, the
fonts and the logo, so the site loads nothing from any other host) and the touch icon.

The technical parts of the Use and developer pages are Markdown (site/use.md, site/developers.md): each becomes its
page in its own layout (site/_developers.html, or site/_page.html when it has none of its own), read by the
small Markdown reader below, which knows only what it uses: headings, paragraphs, lists (one level of nesting),
tables, fenced code, `code`, **bold** and [links](url). Each Markdown file is published beside its page, shared
pieces in place, for AI agents to read (site/llms.txt points to them).

Text messages and the ID check (belong/switches.py): a part of a page or Markdown file between <!--#verify--> and
<!--#/verify--> is published only with BELONG_VERIFY=on, and one between <!--#noverify--> and <!--#/noverify--> only
without it (the default, so a publish never shows them by accident); the markers themselves never are. Pure standard
library."""
from __future__ import annotations

import argparse
import html
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
DS = ROOT / "belong" / "web" / "ds"
DS_FILES = ("tokens.css", "belong.css")
ICON = ROOT / "belong" / "web" / "apple-touch-icon.png"
APP_ORIGIN = "https://app.belong.one"
sys.path.insert(0, str(ROOT))
from belong.switches import strip_verify, verify_on  # noqa: E402  (standard library only)


# -- Markdown ---------------------------------------------------------------------------------------------------

def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"[`*]", "", text).lower()).strip("-")


def inline(text: str) -> str:
    """One line's worth of Markdown as HTML: code spans first (their text is never read as anything else)."""
    out = []
    for n, part in enumerate(re.split(r"(`[^`]*`)", text)):
        if n % 2:
            out.append(f"<code>{html.escape(part[1:-1])}</code>")
            continue
        part = html.escape(part, quote=False)
        part = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", part)
        part = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{html.escape(m.group(2))}">{m.group(1)}</a>', part)
        out.append(part)
    return "".join(out)


def _list(lines: list[str]) -> str:
    """A list, its items' continuation lines joined, and a more indented list inside an item nested in it."""
    items: list[tuple[int, list[str]]] = []
    for line in lines:
        m = re.match(r"( *)- (.*)", line)
        if m:
            items.append((len(m.group(1)), [m.group(2)]))
        else:
            items[-1][1].append(line.strip())
    out, top = ["<ul>"], items[0][0]
    for i, (indent, words) in enumerate(items):
        text = inline(" ".join(words))
        if indent > top:
            if i == 0 or items[i - 1][0] == top:
                out[-1] = out[-1].removesuffix("</li>") + "<ul>"
            out.append(f"<li>{text}</li>")
            if i + 1 == len(items) or items[i + 1][0] == top:
                out.append("</ul></li>")
        else:
            out.append(f"<li>{text}</li>")
    out.append("</ul>")
    return "".join(out)


def _table(lines: list[str]) -> str:
    rows = [[c.strip() for c in line.strip().strip("|").split("|")] for line in lines]
    head, body = rows[0], [r for r in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
    th = "".join(f"<th>{inline(c)}</th>" for c in head)
    trs = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body)
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


def markdown(text: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(title, body HTML, [(id, heading)] for each second-level heading)."""
    lines, out, toc, title, i = text.splitlines(), [], [], "", 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("```"):
            end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("```")), len(lines))
            out.append(f"<pre><code>{html.escape(chr(10).join(lines[i + 1:end]))}</code></pre>")
            i = end + 1
        elif m := re.match(r"(#{1,4}) (.*)", line):
            level, words = len(m.group(1)), m.group(2).strip()
            if level == 1:
                title = words
            else:
                ident = slug(words)
                if level == 2:
                    toc.append((ident, re.sub(r"[`*]", "", words)))
                out.append(f'<h{level} id="{ident}">{inline(words)}</h{level}>')
            i += 1
        else:
            block = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("```", "#")):
                block.append(lines[i])
                i += 1
            if block[0].startswith("|"):
                out.append(_table(block))
            elif re.match(r" *- ", block[0]):
                out.append(_list(block))
            else:
                out.append(f"<p>{inline(' '.join(l.strip() for l in block))}</p>")
    return title, "\n".join(out), toc


def doc_page(source: Path, template: str) -> str:
    title, body, toc = markdown(source.read_text(encoding="utf-8"))
    nav = "".join(f'<a href="#{ident}">{html.escape(words)}</a>' for ident, words in toc)
    return template.replace("{{title}}", html.escape(title)).replace("{{toc}}", nav).replace("{{body}}", body)


def include(page: str) -> str:
    """The page with each "<!--#include _name.html-->" (or _name.md) line replaced by that shared piece of site/."""
    return re.sub(r"^[ \t]*<!--#include (_[a-z-]+\.(?:html|md))-->[ \t]*$",
                  lambda m: (SITE / m.group(1)).read_text(encoding="utf-8").rstrip("\n"), page, flags=re.M)


# -- Build ------------------------------------------------------------------------------------------------------

def app_origin(app) -> str:
    """The account site's origin for this build: https with a host name, or plain http to localhost with a port."""
    app = (app or APP_ORIGIN).rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+(?::\d{1,5})?|http://localhost:\d{1,5}", app):
        raise ValueError("--app must be https://<host> or http://localhost:<port>")
    return app


def build(out: Path, verify: bool = None, app: str = None) -> list[Path]:
    """Write the site into `out` (emptied first) and return every file written. verify: text messages and the ID check
    on (True) or off (False); None reads BELONG_VERIFY (switches.verify_on: off unless it is "on"). app: the account
    site's origin (app_origin; APP_ORIGIN by default)."""
    verify = verify_on() if verify is None else verify is True
    app = app_origin(app)
    if out.exists():
        shutil.rmtree(out)
    written = []
    for src in sorted(SITE.rglob("*")):
        if src.is_dir() or src.name.startswith((".", "_")):
            continue
        dst = out / src.relative_to(SITE)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in (".html", ".md", ".txt"):
            dst.write_text(strip_verify(include(src.read_text(encoding="utf-8")), verify).replace("{{app}}", app),
                           encoding="utf-8")
        else:
            shutil.copyfile(src, dst)
        written.append(dst)
        if src.suffix == ".md":
            page, own = dst.with_suffix(".html"), src.parent / f"_{src.stem}.html"
            layout = strip_verify(include((own if own.exists() else src.parent / "_page.html").read_text(encoding="utf-8")),
                                  verify)
            page.write_text(doc_page(dst, layout).replace("{{app}}", app), encoding="utf-8")
            written.append(page)
    for sub in ("fonts", "logo"):
        (out / "ds" / sub).mkdir(parents=True, exist_ok=True)
    for name in DS_FILES:
        written.append(Path(shutil.copyfile(DS / name, out / "ds" / name)))
    for font in sorted((DS / "fonts").glob("*.woff2")):
        written.append(Path(shutil.copyfile(font, out / "ds" / "fonts" / font.name)))
    for logo in sorted((DS / "logo").glob("*.svg")):
        written.append(Path(shutil.copyfile(logo, out / "ds" / "logo" / logo.name)))
    written.append(Path(shutil.copyfile(ICON, out / ICON.name)))
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "out" / "site", help="folder to write (emptied first)")
    parser.add_argument("--app", default=APP_ORIGIN, help="the account site's origin (default %(default)s)")
    args = parser.parse_args()
    try:
        files = build(args.out, app=args.app)
    except ValueError as e:
        parser.error(str(e))
    print(f"Built {len(files)} files into {args.out}")


if __name__ == "__main__":
    main()
