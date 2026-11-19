"""Words that aren't allowed in what people choose to be called or what others are shown (SPEC §2, "Usernames" and
"Words that aren't allowed"). OPEN SOURCE, published with the Warden's code.

One list (banned_words.txt, beside this file), read lazily on first use and kept only in memory. Each line is
`<mode> <category> <encoded>`: mode `t` (a whole token only), `s` (anywhere inside one word: only long, unambiguous
entries, checked against the ordinary-words sample when added) or `n` (a whole run of digits); category `slur`, `abuse`
(sexual and violent abuse words) or `hate` (hate numbers and symbols); `encoded` is the entry, XORed with a fixed byte
string and written in base64, so the words don't sit in clear across the code, its diffs and searches. Lines
`a <encoded>` are allowed tokens: real names that equal a short entry. Anyone can decode the file; the encoding only
keeps it out of plain sight. Words people use to name themselves or their community (a sexuality, a gender identity,
an ethnicity, a religion, a disability) are never entries, reclaimed ones included.

How a text is read (fold, forms): case, widths and accents folded; look-alike letters of other scripts read as Latin;
inside a token that has a letter, digits and symbols that stand for letters read as those letters (0 o, 3 e, 4 a, 5 s,
7 t, 8 b, @ a, $ s); 1, ! and | stand for i or l (a short entry is tried with each, a long one with i and l read as
one letter); runs of three or more of one character read as two, and a whole-token entry is also caught with any of its
letters doubled or stretched (runs of one letter read as one on both sides), in its plural (s, es), and with digits
added at a token's end; letters spaced out with _ or spaces are joined. A
token made only of digits stays a number. Short entries match whole tokens only (so they are never found inside an
ordinary word); long ones match inside one word, never across two.

problems(text, kind) says only "that isn't allowed": never the text, which part or which entry. kind picks the
categories: usernames and first names are checked for all three; badge text (name, description, issuer name) for
slurs and hate numbers only, so support groups can name what they support people through.

Belong staff's additions (from /admin) are kept beside the admin panel's numbers, in the same encoding, and added here
(set_extra); their number and digest are published (extra_digest). Adding a word is never retroactive: callers check
only text that is new or changed.

Standard library only. Nothing here logs, prints or returns an entry (tools/banned_list.py --reveal is the one way to
read the list, for maintainers).
"""
from __future__ import annotations

import base64
import hashlib
import re
import threading
import unicodedata
from pathlib import Path

PKG = Path(__file__).resolve().parent
LIST_FILE = PKG / "banned_words.txt"
ORDINARY_FILE = PKG / "ordinary_words.txt"
DICTIONARY_FILE = PKG.parent / "tests" / "data" / "ordinary_dictionary.txt.gz"  # read only when adding a word, and by
# the tests; not needed to check a text
_KEY = b"belong: words that aren't allowed, kept out of plain sight"
MODES = ("t", "s", "n")
CATEGORIES = ("slur", "abuse", "hate")
KINDS = {"username": ("slur", "abuse", "hate"), "first_name": ("slur", "abuse", "hate"), "badge": ("slur", "hate")}
SHORT = 6  # entries with fewer folded letters than this are whole tokens only, and keep i and l apart
NOT_ALLOWED = "that isn't allowed"
MAX_VARIANTS_FROM = 4  # a token with more 1, ! or | than this is read with i and l as one letter

# Letters of other scripts that look like Latin ones (Cyrillic, then Greek), read as those letters.
_SCRIPTS = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ӏ": "l",
                          "ј": "j", "ԁ": "d", "к": "k", "в": "b", "н": "h", "т": "t", "м": "m", "ѕ": "s", "ԛ": "q",
                          "α": "a", "ε": "e", "ο": "o", "ρ": "p", "ι": "i", "κ": "k", "ν": "v", "τ": "t", "υ": "u"})
_LEET = str.maketrans({"0": "o", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s"})
_IL_STAND_INS = "1!|"
_MERGE = str.maketrans({"i": "l", "1": "l", "!": "l", "|": "l"})
# The look-alike reading the badge's trust words use (badges.badge_text_problems): i, l, 1, ! and | all read as l,
# 0 as o, 3 as e, 5 as s, and the other scripts' look-alikes.
_TRUST_FOLD = str.maketrans({"0": "o", "1": "l", "i": "l", "3": "e", "5": "s", "|": "l", "!": "l", "ι": "l", "і": "l"})
_TOKEN = re.compile(r"(?:[^\W_]|[@$!|])+")
_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+|[^A-Za-z0-9]+")
_RUN3 = re.compile(r"(.)\1{2,}")
_DOUBLE = re.compile(r"(.)\1+")
_DIGITS = re.compile(r"[0-9]+")


def base(text: str) -> str:
    """Case, widths and accents folded, and other scripts' look-alike letters read as Latin."""
    t = unicodedata.normalize("NFKC", text).casefold()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return t.translate(_SCRIPTS)


def folded(text: str) -> str:
    """The trust words' reading (badges.py): base, then i, l, 1, ! and | as one letter, 0 as o, 3 as e, 5 as s."""
    return base(text).translate(_TRUST_FOLD)


def _has_letter(token: str) -> bool:
    return any(c.isalpha() for c in token)


def shortened(token: str) -> str:
    """Runs of three or more of one character read as two (Annna as anna; Scott and Anna keep their doubles)."""
    return _RUN3.sub(lambda m: m.group(1) * 2, token)


def singled(token: str) -> str:
    return _DOUBLE.sub(lambda m: m.group(1), token)


def merged(token: str) -> str:
    return token.translate(_MERGE)


def _variants(token: str) -> set:
    """A token with letters, its stand-ins read as letters: i and l kept as written, and each 1, ! or | tried as both
    (at most 2**MAX_VARIANTS_FROM readings; with more, the merged reading only)."""
    t = token.translate(_LEET)
    spots = [i for i, c in enumerate(t) if c in _IL_STAND_INS]
    if len(spots) > MAX_VARIANTS_FROM:
        return {merged(t)}
    out = {t}
    for i in spots:
        out = {v[:i] + c + v[i + 1:] for v in out for c in "il"}
    return out


class Forms:
    """How one text is read for matching: tokens (each with its readings, and whether it had a run of three or more),
    words (each whitespace word with its punctuation taken out, read merged) and numbers (whole digit runs)."""

    def __init__(self, text: str):
        raw = unicodedata.normalize("NFKC", text if isinstance(text, str) else "")
        b = base(raw)
        self.numbers = set(_DIGITS.findall(b))
        self.tokens = []  # (readings: set, merged reading, had a run of 3+)
        pieces = []  # every token in order, for joining spaced-out letters
        for word in raw.split():
            for tok in _TOKEN.findall(word):
                subs = [tok] + [s for s in _CAMEL.findall(tok) if s != tok and _TOKEN.fullmatch(s)]
                # and the token with digits on its end taken off (a number added after a word, or before it)
                subs += [s for s in {tok.rstrip("0123456789"), tok.lstrip("0123456789")} if s and s != tok]
                for s in subs:
                    self._add(base(s))
                pieces.append(base(tok))
            pieces.append(None)  # a space between words
        self.words = set()
        for word in b.split():
            joined = "".join(_TOKEN.findall(word))
            if joined and _has_letter(joined):
                self.words.add(shortened(merged(joined.translate(_LEET))))
        # Letters spaced out (f_o_o, f o o): each run of two or more single-character tokens joined into one token and
        # one word.
        run = []
        for p in pieces + [None, "xx"]:
            if p is not None and len(p) == 1:
                run.append(p)
                continue
            if p is None:
                continue
            if len(run) >= 2:
                joined = "".join(run)
                self._add(joined)
                if _has_letter(joined):
                    self.words.add(shortened(merged(joined.translate(_LEET))))
            run = []

    def _add(self, token: str) -> None:
        if not token or not _has_letter(token):
            return
        had_run = bool(_RUN3.search(token.translate(_LEET)))
        readings = {shortened(v) for v in _variants(token)}
        self.tokens.append((readings, shortened(merged(token.translate(_LEET))), had_run))


def entry_form(entry: str) -> str:
    """An entry as it is compared: base-folded, stand-ins read as letters (its i and l as written)."""
    return base(entry).translate(_LEET)


class _Entry:
    __slots__ = ("mode", "cat", "form", "merged", "singled_merged", "singled")

    def __init__(self, mode: str, cat: str, raw: str):
        self.mode, self.cat = mode, cat
        self.form = raw if mode == "n" else entry_form(raw)
        self.merged = shortened(merged(self.form))
        self.singled_merged = singled(self.merged)
        self.singled = singled(self.form)


def _letters(form: str) -> int:
    return sum(c.isalpha() for c in form)


def encode(entry: str) -> str:
    data = entry.encode()
    return base64.b64encode(bytes(c ^ _KEY[i % len(_KEY)] for i, c in enumerate(data))).decode()


def decode(text: str) -> str:
    data = base64.b64decode(text.encode(), validate=True)
    return bytes(c ^ _KEY[i % len(_KEY)] for i, c in enumerate(data)).decode()


def parse(lines) -> tuple:
    """(entries, allowed tokens) from the list's lines; a malformed line raises ValueError naming its line number only."""
    entries, allowed = [], set()
    for n, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        try:
            if parts[0] == "a" and len(parts) == 2:
                allowed.add(entry_form(decode(parts[1])))
                continue
            mode, cat, enc = parts
            raw = decode(enc)
        except (ValueError, IndexError):
            raise ValueError(f"line {n} of the list isn't in the right shape")
        if mode not in MODES or cat not in CATEGORIES or not raw:
            raise ValueError(f"line {n} of the list isn't in the right shape")
        e = _Entry(mode, cat, raw)
        if mode == "n" and not e.form.isdigit() or mode != "n" and (
                not _has_letter(e.form) or mode == "s" and _letters(e.form) < SHORT):
            raise ValueError(f"line {n} of the list isn't in the right shape")
        entries.append(e)
    return entries, allowed


_lock = threading.Lock()
_listed = None  # (entries, allowed), read on first use
_extra = []  # Belong staff's additions: [_Entry]
_extra_rows = []  # as kept: [{"id", "mode", "cat", "e", "added"}]


def _list() -> tuple:
    global _listed
    with _lock:
        if _listed is None:
            _listed = parse(LIST_FILE.read_text(encoding="utf-8").splitlines())
        return _listed


def set_extra(rows) -> None:
    """Belong staff's additions as kept ([{"id", "mode": "t"|"s", "cat", "e": encoded, "added"}]), replacing any before.
    A row that isn't in the right shape is left out."""
    global _extra, _extra_rows
    good, entries = [], []
    for r in rows or ():
        try:
            e = _Entry(r["mode"], r["cat"], decode(r["e"]))
        except (KeyError, TypeError, ValueError):
            continue
        if e.mode in ("t", "s") and e.cat in CATEGORIES and _has_letter(e.form) and \
                (e.mode == "t" or _letters(e.form) >= SHORT):
            good.append({k: r[k] for k in ("id", "mode", "cat", "e", "added") if k in r})
            entries.append(e)
    with _lock:
        _extra, _extra_rows = entries, good


def extra_rows() -> list:
    with _lock:
        return [dict(r) for r in _extra_rows]


def extra_digest() -> dict:
    """What is published about Belong staff's additions: how many, and a digest over their sorted encoded entries (anyone
    holding a copy of the list can confirm it; nobody can read the words from it)."""
    with _lock:
        encoded = sorted(r["e"] for r in _extra_rows)
    return {"count": len(encoded), "digest": hashlib.sha256("\n".join(encoded).encode()).hexdigest()}


def _bare(reading: str) -> list:
    """A token's reading, and the same with a plural ending (s, es) taken off: a whole-token entry is caught in its
    plural too."""
    out = [reading]
    for end in ("es", "s"):
        if reading.endswith(end) and len(reading) - len(end) >= 2:
            out.append(reading[:-len(end)])
    return out


def _runs(text: str) -> list:
    out = []
    for c in text:
        if out and out[-1][0] == c:
            out[-1][1] += 1
        else:
            out.append([c, 1])
    return out


def _stretched(reading: str, form: str) -> bool:
    """Whether a reading is this form with some of its letters doubled or stretched (each run as long or longer, the
    same letters in the same order), or the form itself."""
    a, b = _runs(reading), _runs(form)
    return len(a) == len(b) and all(x[0] == y[0] and x[1] >= y[1] for x, y in zip(a, b))


def _token_hit(e: _Entry, readings: set, merged_reading: str, had_run: bool) -> bool:
    """Whether a token is this whole-token entry: as written, with any of its letters doubled or stretched, or in its
    plural."""
    if _letters(e.form) < SHORT:
        # a token's runs of three or more are read as two, so when it had one, the entry is read the same way
        form = shortened(e.form) if had_run else e.form
        return any(_stretched(b, form) for r in readings for b in _bare(r))
    return any(_stretched(b, e.merged) for b in _bare(merged_reading))


def matches(text, categories=CATEGORIES, entries=None, allowed=None) -> bool:
    """Whether this text holds an entry of these categories (the list and Belong staff's additions, or the entries
    given)."""
    if not isinstance(text, str) or not text.strip():
        return False
    if entries is None:
        listed, allowed = _list()
        with _lock:
            entries = listed + _extra
    allowed = allowed or set()
    # A cheap reading first: the whole text glued together, read merged, with doubles singled. Every way an entry can
    # match leaves its singled merged form inside this, so an entry that isn't there can't match.
    cheap = singled(re.sub(r"[^a-z0-9]", "", merged(base(text).translate(_LEET))))
    digits = set(_DIGITS.findall(base(text)))
    entries = [e for e in entries if e.cat in categories and
               (e.form in digits if e.mode == "n" else e.singled_merged in cheap)]
    if not entries:
        return False
    f = Forms(text)
    for e in entries:
        if e.mode == "n":
            if e.form in f.numbers:
                return True
        elif e.mode == "t":
            for readings, merged_reading, had_run in f.tokens:
                if readings & allowed:
                    continue
                if _token_hit(e, readings, merged_reading, had_run):
                    return True
        else:
            for w in f.words:
                if e.merged in w or e.singled_merged in singled(w):
                    return True
    return False


def problems(text, kind: str) -> list:
    """[] or exactly [NOT_ALLOWED]: never the text, never which part, never which entry. kind: "username",
    "first_name" or "badge" (KINDS)."""
    return [NOT_ALLOWED] if matches(text, KINDS[kind]) else []


# -- the ordinary-words sample: what an added word must never refuse ---------------------------------------------------

def ordinary_sample() -> tuple:
    """(single words and names, sentences, community names): the published sample (ordinary_words.txt: names across
    languages, place names known for the substring problem, sentences whose adjacent word pairs a word must not match
    across, and badge-like community names, which only the badge categories must pass), and the full word list in
    tests/data when it is there."""
    words, sentences, communities = [], [], []
    section = ""
    for line in ORDINARY_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("#"):
            section = line
            continue
        if not line:
            continue
        if section.startswith("# Badge-like"):
            communities.append(line)
        else:
            (sentences if " " in line else words).append(line)
    if DICTIONARY_FILE.exists():
        import gzip
        with gzip.open(DICTIONARY_FILE, "rt", encoding="utf-8") as f:
            words += [w.strip() for w in f if w.strip()]
    return words, sentences, communities


def would_refuse_ordinary(entry: str, mode: str, cat: str = "slur", sample=None) -> bool:
    """Whether a word added in this mode and category would refuse a word, a name, a sentence, or two adjacent words
    glued together (a username has no spaces) of the ordinary sample; and, for the categories badges are checked for,
    a community name."""
    e = _Entry(mode, cat, entry)
    words, sentences, communities = sample if sample is not None else ordinary_sample()
    texts = list(words)
    for s in list(sentences) + (list(communities) if cat in KINDS["badge"] else []):
        texts.append(s)
        ws = s.split()
        texts += [f"{a}{b}" for a, b in zip(ws, ws[1:])]
    return any(matches(t, (cat,), [e], set()) for t in texts)


def add_problem(word, mode: str, cat: str, sample=None) -> str | None:
    """Why this word can't be added by Belong staff in this mode ("t" whole word, "s" inside words) and category, or
    None."""
    if cat not in CATEGORIES:
        return "Choose what kind of word it is."
    if not isinstance(word, str) or not 0 < len(word) <= 40 or mode not in ("t", "s"):
        return "Give one word, and whether it is a whole word or found inside words."
    form = entry_form(word.strip())
    if " " in word.strip() or not _has_letter(form) or _letters(form) < 3:
        return "Give one word of at least 3 letters."
    if mode == "s" and _letters(form) < SHORT:
        return "A word found inside other words needs at least 6 letters; add it as a whole word."
    if would_refuse_ordinary(word.strip(), mode, cat, sample):
        return "That word would refuse ordinary names; add it as a whole word, or not at all."
    return None
