"""Measurements and a (simulated) attestation document. OPEN SOURCE.

What attestation is for: showing that the code running is the published open-source code, so anyone can
check that no one learns about someone else without a two-way match. A signed document, compared with builds
anyone makes from the open-source code, is still to come.

Both agents are open source. What this prototype can do: compute the same
measurements (SHA-256 of the files), one for the Warden agent and one for the
Matchmaker agent, and publish them with the code, so a verifier can see that the code
it downloaded is the code that was measured. It CANNOT prove that this code is what is actually running; only
a signature over the measurements would. The document says so in `signed_by`.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .banned import extra_digest
from .warden import ADMIN_PERSON_KEYS
from .schema import (K_CROWD, LIST_CAPS, LIST_LONG_RUN, LIST_LONG_RUN_CHARS, LIST_MIN_AGE_DAYS, LIST_PHRASE_WORDS,
                     LIST_UNSPACED_CHARS, LIST_VALUE_WORDS, MAX_LISTINGS_PER_OWNER)

PKG = Path(__file__).resolve().parent

# The Warden agent: the boundary every listing and introduction passes through.
WARDEN_FILES = [
    "schema.py",          # built-in fields, open-detail rules, sensitive words, follow-up menu
    "warden.py",          # entry + exit checks, sealed outputs, receipt chain
    "leaks.py",           # independent leak audit
    "attest.py",          # this file
    "places.py",          # the world city list's reader: where a shown city is, how far apart two are
    "matching/__init__.py",   # isolation rules for matching code
    "matching/contract.py",   # the only shapes the Matchmaker may hand the Warden
    "matching/marketboard.py",
    "doors.py",           # who may open an account: the door's fixed rules (text message codes), the compute puzzle
    "clients.py",         # the known AIs, a fixed list from their companies' own documents
    "banned.py",          # words that aren't allowed in a username, a first name or a badge, and how a text is read
]
# The Matchmaker agent: also open source. The Warden agent still treats it as hostile,
# so the privacy guarantee holds even if someone runs a modified Matchmaker.
MATCHMAKER_FILES = [
    "matching/matcher.py",
    "matching/hybrid.py",  # the Matchmaker: structured bounds, the injected judge decides, the embedder orders
    "matchmaker_openai.py",  # that judge and embedder: models over OpenAI's API by default, outside matching/
    "models.py",  # which model answers each request (and each personal-agent use), and when one steps up
    "vector_store.py",  # where the embedder's vectors are kept, as 32-bit floats, outside matching/
    "matching/intent.py",
    "matching/narrow.py",
]
# Signing in (accounts.py: the kept accounts, sessions and the rule for which phone a browser holds; passkeys.py: how
# a passkey is checked): published, and measured on its own, apart from both agents (it is no part of the Warden's
# checks or of matching). passkeys.py verifies signatures with the cryptography package, third-party code that isn't
# part of this measurement.
ACCOUNT_FILES = [
    "accounts.py",
    "passkeys.py",
    "badges.py",  # private badges: kept with the accounts, issuers, codes and holders only as keyed hashes
    "badge_review.py",  # Belong's review of a public badge's name: what it is sent, and its answer read strictly
    "proof_check.py",  # Belong's proof check of a public badge application: what it is sent, and its answer read strictly
    "proof_fetch.py",  # the fetch of a public profile page sent as badge proof: its sites only, public addresses only
    "usernames.py",  # usernames: the shape, reserved names, and the availability check's rate limit
    "admin_people.py",  # Belong staff's person tools: staff accounts marked on the server, their caps
    "signin.py",  # email and password (a keyed scrypt hash), the rules, the limits and the one answer; Google's claims
    "google_signin.py",  # Continue with Google: Google's two fixed addresses, the ID token checked, only its id kept hashed
    "oauth.py",  # the person's own AI: Belong as its authorization server (codes, tokens, renewal, known AIs)
    "jws.py",  # a known AI's signed client assertion, checked against its company's published keys
    "cimd.py",  # the one fetch to an address someone else names: an AI's own client document, under fixed rules
    "mcp.py",  # the endpoint the person's own AI calls: the protocol, the bearer token, and the account it acts for
    "stripe_api.py",  # Stripe's API in its sandbox only: api.stripe.com alone, no redirects, the webhook signature
    "payments.py",  # the ID check and payments through Stripe: what is sent, what is read and kept, applied once
]
# Data the Warden reads, published and measured with its code: the world city list (built from GeoNames, CC BY 4.0,
# by tools/make_gazetteer.py; plain UTF-8 text).
WARDEN_DATA = [
    "places.tsv",
    "banned_words.txt",  # the words that aren't allowed, encoded so they don't sit in clear (banned.py)
    "ordinary_words.txt",  # names, places and sentences an added word must never refuse
]
# Everything published for anyone to read and scrutinize: the code of both agents (OPEN_SOURCE), and the Warden's data.
OPEN_SOURCE = WARDEN_FILES + MATCHMAKER_FILES + ACCOUNT_FILES
PUBLISHED = OPEN_SOURCE + WARDEN_DATA

POLICY = {
    "matching_output": "Warden exit checks only",
    "matching_allowed_imports": ["__future__", "collections", "dataclasses", "math", "re", "typing", "unicodedata",
                                 "belong.schema"],
    # A hidden value counts only if this many people besides the two being matched share it (counted
    # as different people, not listings).
    "k_crowd_threshold": K_CROWD,
    "approach_limit_per_day": 15,
    "listing_updates_per_day": 5,
    "listings_per_person": MAX_LISTINGS_PER_OWNER,
    "output_types": ["Introduction", "FollowUpOut", "DetailsInUse", "Receipt"],
    # Holders only (SPEC §5; badges.py, Warden.holders_only_met): what a listing that asks for a private badge needs.
    "holders_only_crowd": K_CROWD,
    "holders_only_settle_days": LIST_MIN_AGE_DAYS,
    "badge_board_data": "opaque tokens only",
    "badge_tick_minutes": 15,
    # Who may enter (doors.py; Warden.account_problem): an account through a door, verified or not.
    "accounts": {
        "doors": ["a code by text message, checked once on Belong's own pages, whichever app or AI the person comes "
                  "from (simulated; a keyed hash of the number kept, one account per number; a number is never a way "
                  "to sign in)", "accounts opened before through a registered AI client or a compute puzzle keep "
                  "their door; neither opens an account now"],
        "verified": "after the ID check (simulated), one verified account per identity document; the check's birthday "
                    "and gender replace the stated ones, and every live listing is re-checked with them",
        "facts": "age band (worked out from the birthday, which is never shown or sent) and gender: stated at "
                 "sign-up, or the ID check's once verified; every listing is held to them",
    },
    # Usernames (usernames.py) and words that aren't allowed (banned.py; SPEC §2).
    "usernames": {
        "shape": "3 to 20 letters, digits or _, capitals kept, unique ignoring case",
        "seen_by": "the account's own phone and account page only (and Belong staff's person tools)",
        "availability_check": "available or not available only; rate-limited per address (IPv6 by /64) and browser",
        "change": "at most once in 30 days; an old name held back for 30 days, as a keyed hash",
    },
    # Belong staff's person tools (admin_people.py; SPEC §2): what staff accounts can see and do.
    "person_tools": {
        "access": "accounts marked as staff on the server alone (python3 -m belong staff), signed in like any account, "
                  "a session under 8 hours and used within 30 minutes; anyone else gets no such page",
        "search": "part of a username, at most 20 usernames shown; 1,000 searches a day across all staff",
        "card_fields": sorted(ADMIN_PERSON_KEYS),
        "opens_per_day": 300,
        "actions": "verify by hand, remove verification, set a Free account's own daily allowance; each a receipt, "
                   "and the person's own receipts and chat say so",
        "never": "listings, matches, hidden details, badges, messages, connected AIs, phone number, email, account id",
    },
    # The person's own AI (oauth.py, jws.py, cimd.py, clients.py; Warden.exit_ai_consent, exit_connected_ais,
    # exit_ai_redirect, exit_ai_token; leaks A19).
    "connected_ais": {
        "authorization": "OAuth 2.1 with Belong as the authorization server, one issuer per address the server answers "
                         "to; PKCE S256 only; exact sign-in addresses (any port on this computer only); iss on every "
                         "return; client documents (fetched under cimd.py's rules) or stateless registrations",
        "access_tokens": "15 minutes, never stored, each checked against its connection and address on every call",
        "renewal_tokens": "only SHA-256 hashes kept, every spent one too; a new one on every use; any reuse disconnects "
                          "and tells the person; ends after 90 days unused or a year",
        "known": "only a known AI's signing document with an assertion signed by its company's published key "
                 "(clients.py lists none yet); never a name, an id or a redirect alone",
        "consent": "who (a known AI by name, any other by its address, its own name marked as its own), where its "
                   "sign-in returns, one line per thing it may do; never account management",
        "settings": "Connected AIs on the person's own phone; Disconnect ends a connection at its next call; logging out "
                    "of every device and deleting the account end them all",
        "accounts": "a live connection keeps an account; one a token event leaves with no way in waits 30 days",
        "sign_up_caps": "accounts opened on an AI's sign-in page have caps of their own",
        "tools": "exactly what the person's own phone can do for their own account, through the same actions; every "
                 "reply the phone's own view of the account the token stands for, value by value where its table "
                 "maps it (Warden.exit_ai_reply), every refusal one of the tools' own words and never the shared list "
                 "(exit_ai_error), every message checked for the person's own hidden values word for word "
                 "(exit_ai_text); a sensitive detail shown only by the person's own tap; a new listing from an AI "
                 "that isn't known needs a compute puzzle (exit_ai_puzzle); rate limits per account, listing and "
                 "connection, never plans' allowances; listings reset when the server restarts",
    },
    # The account site (server.py's product routes, signin.py, google_signin.py; TRUST.md #123 to #130).
    "account_site": {
        "passwords": "scrypt (n=2^15, r=8, p=1) over HMAC-SHA256 with the account key, a salt each; never kept in clear",
        "sign_in_answer": "one answer and the same work for any email; tries capped per address and connection",
        "google": "openid email only, PKCE S256, state bound to a cookie, nonce; only a keyed hash of Google's id kept",
        "origins": "sign-in and sign-up only from the app or the website, by exact Origin",
        "real_accounts": "a session of their own: no synthetic people, only their own listings on the board, matched by "
                         "the Matchmaker AI like the demo, through the same Warden checks; each person's own agent "
                         "OpenAI's model (with the server's key) or the rules, sent only what that person is shown and "
                         "their own hidden details",
    },
    "words_not_allowed": {
        "where": "usernames and first names (slurs, abuse words, hate numbers); badge names, descriptions and issuer "
                 "names (slurs and hate numbers)",
        "list": "banned_words.txt, published and encoded; Belong staff's additions counted and digested in "
                "banned_extra",
        "retroactive": False,
    },
    "details_in_use": {
        "built_by": "the Warden alone, from the board (no Matchmaker input), at most once a day",
        "min_people": K_CROWD,
        "counted_by": "different people",
        "from": "shown, non-sensitive fields of active listings unchanged for at least "
                f"{LIST_MIN_AGE_DAYS} days",
        "text": f"short plain text: a phrase at most {LIST_PHRASE_WORDS} words, anything else at most "
                f"{LIST_VALUE_WORDS} (a word is a run of letters and digits, whatever joins them, and a capital "
                f"after a lower-case letter starts one; in a script written without spaces, one word per "
                f"{LIST_UNSPACED_CHARS} letters; in any other, a run longer than {LIST_LONG_RUN} letters is one word "
                f"per {LIST_LONG_RUN_CHARS} letters), no sentence punctuation, "
                "no contact details, no sensitive words",
        "max_items": LIST_CAPS,
        "order": "alphabetical, no counts",
    },
    # The Matchmaker AI (matching/hybrid.py, matchmaker_openai.py): whether it is on right now is at
    # /api/trust/matchmaker; what it may receive and answer is fixed.
    "matchmaker_ai": {
        "status": "OPENAI: a model over OpenAI's API (or a self-hosted model at the endpoint set), treated as "
                  "hostile, for every session, real accounts and the demo alike; with none configured nothing is "
                  "matched",
        "receives": "for each pair the structured bounds allow, what both listings show and their descriptions, with "
                    "every first name, id and hidden text taken out, under labels of one request; each request "
                    "checked by the Warden against the board as it is just before it goes (warden.exit_judge_request), "
                    "then audited again (leaks.py, A8: the last 2000 requests kept; the model client's record compared "
                    "with every request the Warden passed); the same entries go to its embedder",
        "embeddings": "the same redacted entries, each sent as the entry and two fixed parts of it (what it wants, "
                      "what it offers), checked by the Warden just before they go (warden.exit_embed_request) and "
                      "audited again, the texts sent included (leaks.py, A32); the vectors only order which pairs are "
                      "judged first, by how well each side's wants meet the other's offer",
        "answers": "verdicts only, read strictly: match, close or no each way, a fit from 0 to 1, and, asked about "
                   "one listing alone, whether it seems to hunt one person (which can only drop its pairs); it never "
                   "adds a pair the structured bounds refuse, and without its verdict no pair is proposed or refused "
                   "(leaks.py, R7)",
        "models": "which model answers each request is published in models.py: pair verdicts and the check of one "
                  "listing alone on the TERRA tier, on LUNA only if the server lacks TERRA's model; a flag stands and "
                  "nothing asks to clear it; every request to the same endpoint, checked the same way; embeddings on "
                  "text-embedding-3-small unless OPENAI_EMBEDDING_MODEL names another",
    },
}


_HASHED: dict = {}  # rel -> ((mtime_ns, size), sha256): a file is hashed again only once it changes


def file_sha256(rel: str) -> str:
    """A published file's SHA-256, worked out again whenever its modification time or size changes (so a measurement
    is always of the file as it is now, without re-reading the world city list on every request)."""
    path = PKG / rel
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    kept = _HASHED.get(rel)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    _HASHED[rel] = (stamp, digest)
    return digest


# While text messages and the ID check are off (BELONG_VERIFY unset, the default; switches.py, TRUST.md #122), the
# published policy says what is in force then, not what would be with them on.
ACCOUNTS_WITHOUT_VERIFY = {
    "doors": ["a compute puzzle the server signs and the browser solves, each usable once, under the caps on new "
              "accounts; opening an account never asks for a phone number or an identity document (some public badges "
              "take a photo of an identity document as proof)",
              "accounts opened before through a text message code or a registered AI client keep their door"],
    "verified": "none: no ID check runs, no account is verified and no Verified mark is shown; verification stored "
                "before is kept untouched and unused",
    "facts": "age band (worked out from the birthday, which is never shown or sent) and gender: stated at sign-up; "
             "every listing is held to them",
}
PERSON_ACTIONS_WITHOUT_VERIFY = ("set a Free account's own daily allowance; a receipt, and the person's own receipts "
                                 "and chat say so")


def policy(verify: bool = False) -> dict:
    """The published policy as it is now: POLICY, and the number and digest of Belong staff's added words
    (banned.extra_digest), which live in an unpublished file, so the Warden's word check can still be confirmed by
    anyone holding a copy of the list. With text messages and the ID check off (`verify` false, the default), the
    account doors, verification and staff actions are the ones in force then."""
    out = {**POLICY, "banned_extra": extra_digest()}
    if not verify:
        out["accounts"] = dict(ACCOUNTS_WITHOUT_VERIFY)
        out["person_tools"] = {**POLICY["person_tools"], "actions": PERSON_ACTIONS_WITHOUT_VERIFY}
    return out


def measurements(verify: bool = False) -> dict:
    files = {rel: file_sha256(rel) for rel in PUBLISHED}
    warden = WARDEN_FILES + WARDEN_DATA
    return {
        "warden": _combined({rel: files[rel] for rel in warden}),
        "matchmaker": _combined({rel: files[rel] for rel in MATCHMAKER_FILES}),
        "accounts": _combined({rel: files[rel] for rel in ACCOUNT_FILES}),
        "policy": hashlib.sha256(json.dumps(policy(verify), sort_keys=True).encode()).hexdigest(),
        "open_source_files": files,
        "groups": {"warden": warden, "matchmaker": MATCHMAKER_FILES, "accounts": ACCOUNT_FILES},
    }


def _combined(files: dict) -> str:
    """One measurement for a set of files: SHA-256 over 'path:sha256' lines, sorted."""
    lines = "\n".join(f"{p}:{h}" for p, h in sorted(files.items()))
    return hashlib.sha256(lines.encode()).hexdigest()


def attestation(nonce: str, verify: bool = False) -> dict:
    """The document a verifier asks for. `nonce` is chosen by the verifier, so an old
    document can't be replayed (in production it is inside the signed payload)."""
    return {
        "nonce": str(nonce)[:128],
        "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "measurements": measurements(verify),
        "policy": policy(verify),
        "signed_by": None,
        "status": ("SIMULATED: prototype. Measurements are real file hashes, but nothing proves this "
                   "code is what is running: this document is unsigned, and a signed one is still to come."),
    }


def open_source_text(rel: str):
    """Source of an open-source file (or the Warden's published data), or None if it isn't one. Read as bytes and
    decoded, so what is served hashes exactly to its measurement."""
    if rel not in PUBLISHED:
        return None
    return (PKG / rel).read_bytes().decode("utf-8")
