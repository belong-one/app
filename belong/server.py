"""Web server. By default loopback only (127.0.0.1 and ::1), never on a network interface.

Hosted (see README, "Run it online"): behind HTTPS (Caddy on a VM, or Cloud Run), with
BELONG_PASSWORD set. Then every page and action needs it: /login asks for the password alone and sets
a cookie that proves it without containing it.

  /, /demo                  two-person demo (belong/web/demo.html)
  /welcome                  landing page (belong/web/landing.html)
  /connector (and /chat)    a demo of the real connection (belong/web/connector.html): a chat window plays an AI
                            that registers, sends you to Belong's sign-in page, swaps the code for tokens and calls
                            /mcp with them, drawing matches with the real match card; only its replies are played
                            (/api/connector/think, connector_demo.py), and the same account's phone sits beside it
  /trust                    trust page (belong/web/trust.html)
  /oauth/authorize          Belong's sign-in and consent page for a person's own AI (belong/web/authorize.html), open
                            without the demo password like every path below
  /mcp                      the MCP endpoint for a person's own AI: a bearer access token, else 401 with the challenge
                            that starts sign-in; its tools are what the person's phone can do (connected.py)
  /inspector                batch-run inspector (belong/web/index.html + out/run.json); "Take over" gives a
                            synthetic person a phone in the live demo (/demo?phone=<their id>)
  /admin                    the admin panel (belong/web/admin.html), presenter only: the numbers behind plans and
                            doors (belong/plans.py) and counts of accounts, never a person
  /badges                   the badge dashboard (belong/web/badges.html): a Verified account's own private badges,
                            their invites and floored daily counts, never a holder
  /mail                     the demo's mailboxes for Belong by email (belong/web/mail.html), linked from the
                            presenter panel: one address's own mail at a time
  /api/...                  demo actions; each POST returns the full demo state, or, with ?phone=<slot> (a
                            single-phone page), that phone's state alone (sms_start adds "door": the sign-up code;
                            signup_puzzle, "puzzle": the sign-up's compute puzzle). While text messages and the ID
                            check are off (switches.py, the default), the actions only they need (sms_start, verify,
                            get_verified, pay_gender) answer 404 as unknown ones do, and signup_puzzle only then.
                            A "slot" must be a phone that exists: A,
                            B, someone taken over, or someone who signed up by email (E1, E2, ...)

Kept accounts (belong/accounts.py, SPEC §2 "Signing in"): serve() alone opens the accounts' database (open_accounts:
BELONG_DB, else out/belong.db; the key from BELONG_ACCOUNT_KEY, else out/account.key) and says which. Then a "slot" in
a request or ?phone= is the browser's own label (A, B, e1, e2, ..., or a simulated person it took over), read with its
cookies through accounts.resolve_phone: an account's phone only with that account's session cookie, A or B without
one only to open an account, anything else "No such phone.". Every reply is shaped by view(): this browser's phones,
and the presenter's view filtered to them (DemoSession.presenter_view). Only Belong's own pages may act: the Host must
be one of allowed_hosts() (else 421), and a POST must come from the same origin (Sec-Fetch-Site or Origin).
  POST /api/account/logout              {slot}: this browser's session for that phone ends
  POST /api/account/logout_all          {slot}: every session of that account ends
  POST /api/account/delete              {slot, confirm: true}: the account deleted (DemoSession.delete_account)
  After a log out, an account nobody can sign back into is deleted; the reply says so ("account_deleted").
  Passkeys (belong/passkeys.py, SPEC §2 "Passkeys"), each {slot} one of this browser's phones; without the
  cryptography package every one answers 503:
  POST /api/passkey/register/options    {slot}: options for adding a passkey ("passkey"); with one already, only
                                        after a confirmation
  POST /api/passkey/register/finish     {slot, rawId, response: {clientDataJSON, attestationObject}, label?}
  POST /api/passkey/signin/options      {slot: A or B}: options for signing in with a passkey
  POST /api/passkey/signin/finish       {slot, rawId, response: {clientDataJSON, authenticatorData, signature,
                                        userHandle}}: a fresh session for that label ("signed_in")
  POST /api/passkey/confirm/options     {slot}: options for confirming it's you with one of the account's passkeys
  POST /api/passkey/confirm/finish      {slot, rawId, response}: this session confirmed for 5 minutes
  POST /api/passkey/rename              {slot, id, label}
  POST /api/passkey/remove              {slot, id}: after a confirmation
  A phone's state carries "signin": whether passkeys work here, and an account's own passkeys.

Belong by email (belong/mail.py, SPEC §6.3), simulated: each address has a mailbox in memory, and nothing is sent.
  GET  /api/mail?address=<a>            that address's own mailbox (or ?phone=<slot>: the mailbox of the address
                                        that phone has confirmed, and nothing before it's confirmed)
  POST /api/mail/send                   {from, to, subject, body, auth: "pass"|"forged"}: an email arriving at Belong
                                        (with ?phone=, only as that phone's confirmed address)
  POST /api/mail/sms                    {token, number}: the sign-up link's code by text message (simulated: the
                                        answer is {code, note}, and no text message is sent)
  POST /api/mail/signup                 {token, name, age, gender}: the sign-up link's page, through the ID check; or
                                        with {number, code}, an unverified account through the text message door;
                                        while text messages are off, with {proof: {challenge, counter}} from
  POST /api/mail/puzzle                 {token}: the sign-up link's compute puzzle (only while they are off; then
                                        /api/mail/sms answers 404)
  Each answers {"address", "slot", "messages", ...}. A phone's own address, the code that confirms it and its choices
  go through /api/email_address, /api/email_confirm and /api/email_settings, like any phone action.

The admin panel (presenter only: never from a single-phone page, ?phone=). That is all "presenter only" means: the
demo's password is the one credential, and a single-phone link is a view, not a permission, so whoever has the
password can open the panel (TRUST.md, limit 34):
  GET  /api/admin                       every number with its range, and counts of accounts by door, by plan and
                                        verified or not, over the demo's phones and the kept accounts
                                        (admin_state)
  POST /api/admin                       {numbers: {name: whole number}}: all checked (plans.validated) or none changed;
                                        each change a receipt in the log, and kept in out/admin.json (git-ignored) by
                                        the running server only
  GET  /api/admin/badges                private badges: counts only, floored (admin_badges)
  POST /api/admin/badges                {find: number} or {revoke: number, confirm: true}: Belong removes a whole badge
                                        at once (admin_badges_post); holders keep their accounts

Belong staff's person tools (admin_people.py; TRUST.md #103 to #106): only with kept accounts and BELONG_ADMIN_PASSWORD
set (at least 16 characters, not the demo's password), else every route below answers 404. Each is a POST with a JSON
body (a username or search never goes in a URL), needs the demo's password like every page, never ?phone= (403), and
comes from Belong's own pages by Sec-Fetch-Site or Origin, one of which must be there (403). All but signin need a
live staff session (its cookie, __Host-belong_admin over https, else belong_admin; the session in memory only):
  POST /api/admin/signin                {password}: a staff session (failures capped per address and across the server;
                                        at most 4 sessions, one more refused)
  POST /api/admin/signout               that session ends
  POST /api/admin/people/search         {q}: {"usernames": at most 20 containing it, "more"}
  POST /api/admin/people/open           {username}: {"card": the account's one card (Warden.exit_admin_person)}
  POST /api/admin/people/verify         {username, confirm: true}: verified by hand (DemoSession.staff_verify)
  POST /api/admin/people/unverify       {username, confirm: true, id_check_confirmed?: true}: its verification removed
  POST /api/admin/people/limit          {username, tokens: whole number or null}: its own daily allowance on Free
  Each a receipt with no content; searches, opens and actions capped per session, searches and opens per day.

The badge dashboard (SPEC §2, "Badges"; kept accounts only, else 503), each for one of this browser's own account
phones (?phone=<label> or {phone}), through accounts.resolve_phone (401 without its session); the account must be
Verified and reachable by a passkey or a confirmed email address (403 with what to do):
  GET  /api/badges                      without ?phone=: {"phones": the labels this browser holds accounts for}; with
                                        it, {"badges": ...} as Warden.exit_badge_counts lets it out
  POST /api/badges                      {phone, action: create|edit|end|invite_new|invite_enable|invite_replace|
                                        remove_by_invite, ...}: the dashboard after it, and a new invite's code and link
                                        once ("code", "link"; only its keyed hash is kept)
A phone's own badges go through the phone actions badge_preview {slot, code}, badge_accept {slot, code},
badge_decline {slot}, badge_leave {slot, number} and badge_confirm {slot, number}; its state carries "badges".

The person's own AI (oauth.py; SPEC §2, "Your own AI"; TRUST.md #110 to #115), open to anyone (no demo password),
each with its issuer taken from the allowed name the request is for (https behind the proxy, or http on this computer;
anywhere else none of it answers):
  GET  /.well-known/oauth-protected-resource[/mcp]   RFC 9728
  GET  /.well-known/oauth-authorization-server       RFC 8414
  POST /oauth/register                  dynamic client registration (stateless ids)
  GET  /oauth/authorize                 checks the AI's request and shows Belong's page (a flow cookie of its own)
  POST /oauth/flow/<step>               the page's steps (start, username, sms_start, sign_up, passkey/options,
                                        passkey/finish, continue, approve, deny), same origin, with the flow cookie;
                                        while text messages are off, puzzle in place of sms_start (which answers 404)
  POST /oauth/token                     a code or renewal token for an access token (form)
  POST /oauth/revoke                    RFC 7009, always 200
  POST /mcp                             bearer token; GET and DELETE answer 405
  POST /api/account/disconnect_ai       {slot, id}: Settings, Connected AIs (the account's session, like any phone)
  The /connector demo (behind the demo password like every page): GET /connector/callback hands the code back to the
  page that opened the sign-in; POST /api/connector/think {text, context} turns a typed message into one tool call
  (a tool name and arguments, never a result); POST /api/connector/phone {token} names this browser's own phone for
  the account that access token stands for, or none.
  Cross-origin headers only for the origins in BELONG_MCP_ORIGINS (empty by default; the MCP Inspector on this
  computer).

Trust API (for people and their agents; see the trust page for examples):
  GET  /api/trust/attestation?nonce=N   measurements + policy (simulated attestation)
  GET  /api/trust/source                list of open-source files with SHA-256
  GET  /api/trust/source/<file>         the file itself (open-source files only)
  GET  /api/trust/receipts?from=N       the public, hash-chained receipt log
  POST /api/probe/canary                plant secrets, run a week, search all outputs
  POST /api/probe/attacks               try to break in and get data out
"""
from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import (accounts, admin_people, attest, banned, cimd, connected, connector_demo, mcp, oauth, passkeys, payments,
               places, probe, stripe_api, switches, usernames)
from .accounts import AccountStore, KeyMismatch, Limits, StoreError, cookie_name, parse_cookies, resolve_phone
from .demo import DemoError, DemoSession, _Slot
from .doors import DoorError
from .mail import TEST_ONLY, TOKEN_DAYS, MailError, address as mail_address, simulated_auth, test_address

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "belong" / "web"
FILES = {
    "/": (WEB / "demo.html", "text/html; charset=utf-8"),
    "/demo": (WEB / "demo.html", "text/html; charset=utf-8"),
    # Where Stripe sends a browser back: the same page, which changes nothing until its own same-origin check
    # (pay_return); the request itself carries no cookie (they're SameSite=Strict) and does nothing.
    "/pay/return": (WEB / "demo.html", "text/html; charset=utf-8"),
    "/welcome": (WEB / "landing.html", "text/html; charset=utf-8"),
    "/connector": (WEB / "connector.html", "text/html; charset=utf-8"),
    "/chat": (WEB / "connector.html", "text/html; charset=utf-8"),
    "/connector/callback": (WEB / "connector-callback.html", "text/html; charset=utf-8"),
    "/trust": (WEB / "trust.html", "text/html; charset=utf-8"),
    "/trust/TRUST.md": (ROOT / "TRUST.md", "text/plain; charset=utf-8"),
    "/inspector": (WEB / "index.html", "text/html; charset=utf-8"),
    "/mail": (WEB / "mail.html", "text/html; charset=utf-8"),
    "/admin": (WEB / "admin.html", "text/html; charset=utf-8"),
    "/admin.js": (WEB / "admin.js", "text/javascript; charset=utf-8"),
    "/authorize.js": (WEB / "authorize.js", "text/javascript; charset=utf-8"),
    "/badges": (WEB / "badges.html", "text/html; charset=utf-8"),
    "/nav.js": (WEB / "nav.js", "text/javascript; charset=utf-8"),
    "/apple-touch-icon.png": (WEB / "apple-touch-icon.png", "image/png"),
    "/run.json": (ROOT / "out" / "run.json", "application/json"),
}
MAX_BODY = 64 * 1024
# How many sandbox probes (/api/probe/...) may run at once; more are told to try again (security review F05).
PROBE_SLOTS = 2
_PROBE_SLOTS = threading.BoundedSemaphore(PROBE_SLOTS)

# How many synthetic people the demo starts with (BELONG_PEOPLE; tests use DemoSession's own 300).
PEOPLE = int(os.environ.get("BELONG_PEOPLE", "5000"))
SESSION = DemoSession(people=PEOPLE)

# action -> function(session, body)
ACTIONS = {
    "reset": lambda s, b: s.reset(),
    "verify": lambda s, b: s.verify(b.get("slot"), b.get("name"), b.get("age"), b.get("gender"), b.get("email"),
                                    b.get("username")),
    # The door (doors.py): a sign-up code by text message (simulated: the reply carries the code), an unverified
    # account through it, and the ID check that makes an account verified (simulated payment, or included with Monthly).
    "sms_start": lambda s, b: s.sms_start(b.get("slot"), b.get("number")),
    # While text messages are off (switches.py): a compute puzzle for a new account, solved by the page and sent with
    # sign_up's "proof_of_work".
    "signup_puzzle": lambda s, b: s.signup_puzzle(b.get("slot")),
    "sign_up": lambda s, b: s.sign_up(b.get("slot"), b.get("door"), b.get("name"), b.get("age"), b.get("gender"),
                                      b.get("proof"), b.get("email"), username=b.get("username")),
    # The account's own username (usernames.py), chosen or changed in Settings: kept accounts only.
    "set_username": lambda s, b: s.set_username(b.get("slot"), b.get("username")),
    "get_verified": lambda s, b: s.get_verified(b.get("slot"), b.get("via") or "payment"),
    # Plans (plans.py, simulated payment): Monthly, its ID check included, and back to Free.
    "subscribe": lambda s, b: s.subscribe(b.get("slot")),
    "end_plan": lambda s, b: s.end_plan(b.get("slot")),
    "new_listing": lambda s, b: s.new_listing(b.get("slot")),
    "update_profile": lambda s, b: s.update_profile(b.get("slot"), b.get("name")),
    "delete_listing": lambda s, b: s.delete_listing(b.get("slot"), b.get("listing_id")),
    "set_active": lambda s, b: s.set_active(b.get("slot"), b.get("listing_id"), b.get("active")),
    "set_prefs": lambda s, b: s.set_prefs(b.get("slot"), b.get("listing_id"), b.get("prefs")),
    "settings": lambda s, b: s.set_settings(b.get("slot"), b.get("settings")),
    "message": lambda s, b: s.send_message(b.get("slot"), b.get("intro_id"), b.get("text")),
    "react": lambda s, b: s.react(b.get("slot"), b.get("intro_id"), b.get("index"), b.get("emoji")),
    "open_listing": lambda s, b: s.open_listing(b.get("slot"), b.get("listing_id")),
    "prefill": lambda s, b: s.prefill(b.get("slot"), b.get("text"), b.get("listing_id")),
    "visibility": lambda s, b: s.set_visibility(b.get("slot"), b.get("listing_id"), b.get("visibility"),
                                                b.get("confirmed")),
    # The person's own tap for a sensitive detail their connected AI asked to show (DemoSession.ai_request_shown).
    "confirm_shown": lambda s, b: s.confirm_shown(b.get("slot"), b.get("listing_id"), b.get("key"), b.get("yes")),
    "agent": lambda s, b: s.agent_message(b.get("slot"), b.get("text"), b.get("listing_id")),
    # Save draft, and a change kept on the profile (a detail sheet closed, the editor done): saved, then the person's
    # agent is told what changed so the rest of the profile can say the same (its turn runs off the lock), or the
    # phone offers that change in the other parts.
    "save_draft": lambda s, b: s.keep_change(b.get("slot"), b.get("draft") or {}, b.get("listing_id")),
    "offers": lambda s, b: s.answer_offers(b.get("slot"), b.get("listing_id"), b.get("keys")),
    "submit": lambda s, b: s.submit(b.get("slot"), b.get("listing") or {}, b.get("listing_id")),
    "match": lambda s, b: s.run_matchmaker(),
    "answer": lambda s, b: s.answer_followup(b.get("slot"), b.get("question_id"), b.get("answer") or {},
                                             b.get("listing_id")),
    "decide": lambda s, b: s.decide(b.get("slot"), b.get("intro_id"), b.get("yes")),
    "reveal": lambda s, b: s.reveal(b.get("slot"), b.get("intro_id"), b.get("keys") or []),
    "attack": lambda s, b: s.attack(),
    # The presenter's panel: the badge batch now (accepted badges count, left ones go), so holders only can be shown
    # without waiting up to badges.TICK_MINUTES. Never from a single-phone page.
    "badge_batch": lambda s, b: s.badge_batches(force=True),
    # The inspector's "Take over": a phone for a synthetic person (the reply carries its "slot").
    "take_over": lambda s, b: s.take_over(b.get("persona_id")),
    "hand_back": lambda s, b: s.hand_back(b.get("slot")),
    # The Belong tab beyond the person's listings (SPEC §6.1): their own info and its chat with their agent (off the lock,
    # as "agent" is), the suggestion and the opportunity cards.
    "tab_settings": lambda s, b: s.set_tab(b.get("slot"), b.get("settings")),
    "info_message": lambda s, b: s.info_message(b.get("slot"), b.get("text")),
    # The main agent (main_agent.py): off the lock, as "agent" is; it acts only through the methods above.
    "main_message": lambda s, b: s.main_message(b.get("slot"), b.get("text")),
    "info_visibility": lambda s, b: s.set_info_visibility(b.get("slot"), b.get("key"), b.get("visibility")),
    "info_remove": lambda s, b: s.remove_info(b.get("slot"), b.get("key"), b.get("value"), b.get("visibility")),
    "info_edit": lambda s, b: s.edit_info(b.get("slot"), b.get("key"), b.get("visibility"), b.get("values")),
    "dismiss_suggestion": lambda s, b: s.dismiss_suggestion(b.get("slot")),
    "start_suggested": lambda s, b: s.start_suggested(b.get("slot")),
    "dismiss_opportunity": lambda s, b: s.dismiss_opportunity(b.get("slot"), b.get("id")),
    "take_opportunity": lambda s, b: s.take_opportunity(b.get("slot"), b.get("id"), b.get("answers")),
    # A yes or no to the main agent's one question before opportunities are on (its buttons in the chat).
    "opportunity_ask": lambda s, b: s.answer_ask(b.get("slot"), b.get("yes")),
    # Belong by email (mail.py): the phone's own address (confirmed by email), and its choices.
    "email_address": lambda s, b: s.set_email(b.get("slot"), b.get("address")),
    "email_confirm": lambda s, b: s.confirm_email(b.get("slot"), b.get("code")),
    "email_settings": lambda s, b: s.set_email_prefs(b.get("slot"), b.get("settings")),
    # Private badges (badges.py; SPEC §2, "Badges"): a phone's own. Opening a code and declining record nothing.
    # "_peer": the connection's address, always set by the server (never the request's own), for the cap on failed
    # invite codes per connection (badges.Attempts).
    "badge_preview": lambda s, b: s.badge_preview(b.get("slot"), b.get("code"), b.get("_peer")),
    "badge_accept": lambda s, b: s.badge_accept(b.get("slot"), b.get("code"), b.get("_peer")),
    "badge_decline": lambda s, b: s.badge_decline(b.get("slot")),
    "badge_leave": lambda s, b: s.badge_leave(b.get("slot"), b.get("number")),
    "badge_confirm": lambda s, b: s.badge_confirm(b.get("slot"), b.get("number")),
    # Stripe (payments.py): back from Stripe's page (the page's own same-origin check: a ref, or none for the account's
    # own ID check under way), and the person's own gender when their document gave none. Only with Stripe keys and
    # kept accounts (_pay_post); otherwise there is nothing to finish.
    "pay_return": lambda s, b: _no_payments(),
    "pay_gender": lambda s, b: _no_payments(),
}
UNLOCKED = {ACTIONS["agent"], ACTIONS["info_message"], ACTIONS["main_message"]}
# Text messages and the ID check (switches.py; DemoSession.verify_on): what exists only while they are on, and what only
# while they are off. Each is answered as an unknown route otherwise (route_on), so nothing reachable asks for a phone
# number or an identity document, or sends a code, while they are off.
VERIFY_ACTIONS = {"verify", "sms_start", "get_verified", "pay_gender"}
NO_VERIFY_ACTIONS = {"signup_puzzle"}
VERIFY_MAIL = {"sms"}
NO_VERIFY_MAIL = {"puzzle"}
VERIFY_FLOW = {"sms_start"}
NO_VERIFY_FLOW = {"puzzle"}
VERIFY_ADMIN = {"/api/admin/people/verify", "/api/admin/people/unverify"}


def route_on(session: DemoSession, name: str, on_only: set, off_only: set) -> bool:
    """Does this route exist now: one only text messages and the ID check need exists only while they're on, one that
    stands in for them only while they're off, any other always."""
    return not ((name in on_only and not session.verify_on) or (name in off_only and session.verify_on))
# With Stripe on (SESSION.payments): what goes to payments.py instead of the simulated paths, off the session's lock
# (calls to Stripe take seconds); "verify" only for a phone with no account here (a new account through the ID check).
PAY_ACTIONS = {"get_verified", "subscribe", "end_plan", "pay_return", "pay_gender"}
STRIPE_WEBHOOK = "/api/stripe/webhook"
SIGNUP_SECONDS = 24 * 3600  # the sign-up cookie: one per browser, for a new account's ID check through Stripe


def _no_payments():
    raise DemoError(payments.NOTHING)
# Belong staff's person tools: their sign-in sessions and counts, in memory only (admin_people.Staff).
STAFF = admin_people.Staff()
ADMIN_PEOPLE_POSTS = {"/api/admin/signin", "/api/admin/signout", "/api/admin/people/search", "/api/admin/people/open",
                      "/api/admin/people/verify", "/api/admin/people/unverify", "/api/admin/people/limit"}


def admin_cookie(secure: bool) -> str:
    """The staff session's cookie: __Host- prefixed over https (Path=/, Secure, no Domain), plain on http loopback."""
    return "__Host-belong_admin" if secure else "belong_admin"


def person_tools_on(session: DemoSession) -> bool:
    """Whether Belong staff's person tools are on: kept accounts, and an admin password that may be used."""
    return session.store is not None and admin_people.configured() is not None


def admin_people_post(session: DemoSession, path: str, body: dict, token, peer: str) -> tuple:
    """One person-tools request, already past the demo's password, the Host, ?phone= and the origin checks: (status,
    reply, the new session token or "" to clear it or None to leave it). Refused for anything else."""
    password = admin_people.configured()
    if session.store is None or password is None:
        raise admin_people.Refused(404, admin_people.OFF)
    if path == "/api/admin/signin":
        return 200, {"signed_in": True}, STAFF.sign_in(body.get("password"), password, peer)
    if path == "/api/admin/signout":
        STAFF.sign_out(token)
        return 200, {"signed_in": False}, ""
    sid = STAFF.session(token)
    if sid is None:
        raise admin_people.Refused(401, admin_people.SIGN_IN)
    name = path.rsplit("/", 1)[1]
    STAFF.allow(sid, {"unverify": "verify"}.get(name, name))
    with session.lock:
        if name == "search":
            return 200, admin_people.search(session, body.get("q")), None
        if name == "open":
            return 200, {"card": staff_card(session, admin_people.open_card(session, body.get("username")))}, None
        account_id = admin_people.account_of(session, body.get("username"))
        try:
            if name in ("verify", "unverify") and body.get("confirm") is not True:
                raise DemoError("Confirm first.")
            if name == "verify":
                said = session.staff_verify(account_id)
            elif name == "unverify":
                said = session.remove_verification(account_id, body.get("id_check_confirmed") is True)
            else:
                tokens = body.get("tokens")
                if isinstance(tokens, bool) or not (tokens is None or isinstance(tokens, int)):
                    raise DemoError("A daily allowance is a whole number, or Free's own.")
                said = session.set_own_limit(account_id, tokens)
        except DemoError as e:
            raise admin_people.Refused(400, str(e))
        session.changes += 1
        session.persist_accounts()
        return 200, {"said": said, "card": staff_card(session, admin_people.open_card(session, body.get("username"),
                                                                                        receipt=False))}, None


# A card's parts that only text messages and the ID check give: left out of what is sent while they are off.
CARD_VERIFY_KEYS = ("verified", "verified_by", "facts", "gender_facts")


def staff_card(session: DemoSession, card: dict) -> dict:
    """The card the Warden let out (Warden.exit_admin_person, its fixed shape), as sent to Belong staff's page: whole
    while text messages and the ID check are on; while they are off, without whether or how the account is verified
    or how its facts were checked (the account keeps them; only what is sent leaves them out)."""
    if session.verify_on or not isinstance(card, dict):
        return card
    return {k: v for k, v in card.items() if k not in CARD_VERIFY_KEYS}


PROBES = {"canary": probe.canary_test, "attacks": probe.attack_suite}


def mailbox(session: DemoSession, address: str, who=None) -> dict:
    """One address's own mailbox, for the demo's mailbox page: its mail both ways, the phone it's linked to (or
    None: no account yet), and the ID check's fee for its sign-up page (the same for everyone; simulated payment).
    Call with the session's lock held.

    who: with kept accounts, the browser asking (Browser). A browser reads only its own messages (Browser.mail_owners:
    what it wrote, and the codes its own accounts asked for), and the mail to a kept account's address only with that
    account's session in this browser; otherwise the answer is exactly that of an address nobody holds, so the page
    never says whether an address has an account, and a sign-up link or code sent for someone else's sign-up is never
    on it. The phone is named by this browser's label."""
    a = mail_address(address)
    prices = {"verification_usd": session.plan_numbers["verification_fee_usd"]} if session.verify_on else {}
    if session.store is None or who is None:
        return {"address": a, "slot": session.mail.accounts.get(a), "messages": session.mail.mailbox(a),
                "prices": prices, "verify": session.verify_on}
    label = who.label_of_address(a)
    owners = who.mail_owners() | ({None} if label is not None else set())
    return {"address": a, "slot": label, "messages": session.mail.mailbox(a, owners), "prices": prices,
            "made_up_only": True, "verify": session.verify_on}  # only test addresses and made-up numbers here (mail.test_address)


def phone_address(session: DemoSession, phone) -> str | None:
    """The address a phone's page may read and send as: the one that phone has confirmed and that is linked to it,
    or None. An address it only added (unconfirmed, perhaps someone else's) is never one. Lock held."""
    if phone not in session.slots:
        return None
    return session.mail._to(phone)


def mail_post(session: DemoSession, name: str, body: dict, phone=None, who=None) -> dict:
    """The mailbox page's actions. send and signup run off the lock (the agents take it themselves), as "agent" does.
    With ?phone=, only that phone's own confirmed address may send. who: with kept accounts, the browser asking
    (Browser): only test addresses (mail.test_address); ?phone= is one of its labels; a kept account's address acts
    only with that account's session here (otherwise, as for an address another browser is signing up with, nothing is
    done and this browser alone gets the answer a free address gets: Mailer._stand_in); a sign-up link works only in
    the browser that wrote for it; and an account made by email is signed in on this browser under its next email
    label."""
    if name == "send":
        sender = body.get("from")
        if phone is not None:
            with session.lock:
                slot = who.phone_slot(phone) if who is not None else phone
                mine = phone_address(session, slot)
            if mine is None or mail_address(sender) != mine:
                raise MailError("This page is another address.")
        auth = body.get("auth")
        mail = {"from": sender, "to": body.get("to"), "subject": body.get("subject"), "body": body.get("body"),
                "auth": auth if isinstance(auth, dict) else simulated_auth(str(sender or ""), auth)}
        owner, closed = None, False
        if who is not None:
            with session.lock:
                a = mail_address(sender)
                if a and not test_address(a):
                    raise MailError(TEST_ONLY)
                owner = who.mail_binding(create=True)
                closed = phone is None and bool(a) and who.address_closed(a, who.label_of_address(a))
        result = session.mail.receive(mail, owner, closed)
        with session.lock:
            return {"result": result, **mailbox(session, sender, who)}
    if name == "sms":  # the sign-up link's code by text message (simulated: the reply carries it)
        with session.lock:
            return session.mail.sms_start(body.get("token"), body.get("number"),
                                          who.mail_owners() if who is not None else None)
    if name == "puzzle":  # while text messages are off: the sign-up link's compute puzzle, for its page to solve
        with session.lock:
            session.mail.puzzle_for(body.get("token"), who.mail_owners() if who is not None else None)
            return {"puzzle": session.signup_puzzle()}
    if name == "signup":
        owners = None
        if who is not None:
            with session.lock:
                who.may_open_account()
                owners = who.mail_owners()
                if body.get("username") is not None and isinstance(body.get("token"), str) and not CHECKS.allow(
                        who.peer, "t:" + hashlib.sha256(body["token"].encode()).hexdigest()):
                    raise Refused(429, usernames.Checks.REFUSED)
        slot = session.mail.signup(body.get("token"), body.get("name"), body.get("age"), body.get("gender"),
                                   body.get("number"), body.get("code"), owners, username=body.get("username"),
                                   proof=body.get("proof"))
        with session.lock:
            label = who.signed_up(slot, email=True) if who is not None else slot
            return {**mailbox(session, session.mail.of[slot]["address"], who), "slot": label}
    raise KeyError(name)


MAIL_POSTS = {"send", "sms", "signup", "puzzle"}


# -- Kept accounts: who is asking (accounts.py; SPEC §2, "Signing in") ----------------------------------------------

# Caps on new kept accounts (accounts.Limits): an hour and in all (admin numbers), and per connection, its address held
# only in memory.
LIMITS = Limits()
AI_LIMITS = Limits()  # the AI sign-in page's own caps (Browser.may_open_account(ai=True))
# Starts of a sign-up through Stripe (a payments row, a Checkout and a hold in payments.PendingSignups each), counted per
# connection's address before any account opens, so one caller can't fill the holds or flood Stripe
# (Browser.may_start_signup).
SIGNUP_STARTS = Limits(per_peer=accounts.SIGNUP_STARTS_PER_HOUR)
# What a phone with no account in this browser may do: open one (and the steps before it), nothing else.
ANONYMOUS = {"sign_up", "verify", "sms_start", "signup_puzzle"}
OPENS = {"sign_up", "verify"}  # of those, what opens an account
PRESENTER = {"reset", "match", "attack", "take_over", "badge_batch"}  # the presenter's actions, which take no phone
PRESENTER_ONLY = {"badge_batch"}  # refused from a single-phone page (?phone=), which is a view, not a permission
ACCOUNT_POSTS = {"logout", "logout_all", "delete", "disconnect_ai"}  # /api/account/<name>
# /api/passkey/<name>: add a passkey (register), sign in with one on A or B (signin), confirm it's you with one
# (confirm: needed for adding a second, removing one, and deleting the account), rename and remove.
PASSKEY_POSTS = {"register/options", "register/finish", "signin/options", "signin/finish", "confirm/options",
                 "confirm/finish", "rename", "remove"}
PASSKEYS_OFF = "Passkeys aren't available on this server."
PASSKEYS_NEED = "Passkeys need a secure connection to this site's own name (https, or localhost on this computer)."
CONFIRM_FIRST = "Confirm it's you with your passkey first."
EXPIRED = "That passkey request has expired or was already used. Try again."
UNKNOWN_PASSKEY = "This passkey isn't one Belong knows."
# The availability check's rate limit, shared with the username sign-in (usernames.Checks; addresses in memory only).
CHECKS = usernames.Checks()
# Every action that can look a typed username up in the store (and so tell a taken name from a free one, by its refusal
# or by getting further) shares that rate limit, whatever else it then checks: the sign-ups (the phone's and the email
# sign-up link's) and the change in Settings.
USERNAME_ACTIONS = {"sign_up", "verify", "set_username"}


def username_next_change(changed_on, now) -> str | None:
    """The first day a username changed on this day may change again, while that is still to come; else None."""
    if not changed_on:
        return None
    from datetime import date, timedelta
    nxt = date.fromisoformat(changed_on) + timedelta(days=usernames.CHANGE_DAYS)
    return nxt.isoformat() if nxt > date.fromisoformat(str(now)[:10]) else None


def username_check(session: DemoSession, who, body: dict, peer: str) -> dict:
    """POST /api/username/check (lock held): {"username": "available" | "not_available" | "invalid"} and nothing else.
    Bound to one of this browser's phones (A or B with no account, to sign up; an account's own phone, to change it), a
    live email sign-up link's token, or the connector's sign-up ("chat": true). Rate-limited per address and browser
    (usernames.Checks). Taken, held back, reserved, id-shaped and not allowed all read "not_available"; both store
    lookups run first, whatever the name, so the answer takes the same time. "invalid" only for the shape, which the
    page already knows."""
    name = body.get("username")
    account, browser = None, None
    if session.store is not None and who is not None:
        if isinstance(body.get("token"), str):
            if not session.mail.signup_token_live(body["token"], who.mail_owners()):
                raise Refused(400, "That sign-up link has expired or was already used.")
            browser = "t:" + hashlib.sha256(body["token"].encode()).hexdigest()
        elif body.get("chat") is True:
            browser = "p:" + hashlib.sha256(who.pre().encode()).hexdigest()
        else:
            found = who.resolve(body.get("slot"))
            if found.kind not in ("anonymous", "account"):
                raise Refused(404, "No such phone.")
            account = found.account
            browser = ("s:" + accounts.token_hash(found.token)) if found.kind == "account" else \
                "p:" + hashlib.sha256(who.pre().encode()).hexdigest()
    if not CHECKS.allow(peer, browser):
        raise Refused(429, usernames.Checks.REFUSED)
    return {"username": session.username_answer(name, account)}
PRE_SECONDS = 3600  # the browser's one cookie from before it signs in (the text-message door's asker)


class Browser:
    """One request's browser, with kept accounts: its cookies (read strictly, accounts.parse_cookies), whether they go
    over https, its address (only for the caps on new accounts, in memory), and the cookies to set in the reply. Every
    phone label it names goes through accounts.resolve_phone here, so a phone link alone is never a key. Use with the
    session's lock held."""

    def __init__(self, session: DemoSession, header: str, secure: bool, peer: str):
        self.session, self.store = session, session.store
        self.jar = parse_cookies(header)
        self.secure, self.peer = secure, peer
        self.cookies = []  # Set-Cookie values for the reply
        self._resolved = {}
        self.rp = None  # (rpId, origin) where passkeys can be used for this request, else None (_Handler._rp)
        self.issuer = None  # this request's OAuth issuer (_Handler._issuer), or None where no AI can connect

    @property
    def days(self) -> tuple:
        n = self.session.plan_numbers
        return n["session_days"], n["session_max_days"]

    def now(self) -> str:
        return self.session._real_now()

    def _cookie(self, name: str, value: str, max_age: int) -> None:
        self.cookies.append(f"{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict"
                            + ("; Secure" if self.secure else ""))
        if max_age:
            self.jar[name] = value
        else:
            self.jar.pop(name, None)

    def resolve(self, label) -> accounts.Phone:
        """Which phone this label is for this browser. A session cookie that no longer signs anyone in is cleared in
        the reply; a live one seen for the first time in an hour is sent again with its full lifetime."""
        key = label if isinstance(label, str) else repr(label)
        if key in self._resolved:
            return self._resolved[key]
        days, max_days = self.days
        phone = resolve_phone(self.session, self.store, self.jar, label, self.now(), self.secure, days, max_days)
        if isinstance(label, str) and accounts.LABEL.fullmatch(label):
            name = cookie_name("account", self.secure, label)
            if phone.kind == "account" and phone.touched:
                self._cookie(name, phone.token, days * 86400)
            elif phone.kind != "account" and name in self.jar:
                self._cookie(name, "", 0)
        self._resolved[key] = phone
        return phone

    def phone_slot(self, label):
        phone = self.resolve(label)
        return phone.slot if phone.kind in ("account", "simulated") else None

    def phone_view(self, phone: accounts.Phone) -> dict:
        """A phone's own state; for kept accounts also "signin": whether passkeys work on this server and this
        address, and on an account's phone its own passkeys (id, name, dates) and whether it just confirmed it's them."""
        # made_up_only: the text-message door takes only numbers set aside for fiction (doors.MADE_UP_NUMBERS), and
        # an email address only a test one (mail.test_address), so the phone's forms say so.
        signin = {"available": passkeys.available(), "rp_ok": self.rp is not None,
                  "made_up_only": self.session.doors.sms.made_up_only}
        if phone.kind == "anonymous":
            return {**self.session.blank_phone(phone.label), "signin": signin}
        out = {**self.session.phone_state(phone.slot), "slot": phone.label}
        if phone.kind == "account":
            # The account's username, for its own phone alone (never in phone_state, which other replies carry): and
            # whether it still needs one, and the first day it may change again.
            name = self.store.username_of(phone.account)
            out["username"] = name
            out["username_needed"] = name is None
            out["username_next_change"] = username_next_change(self.store.username_changed_on(phone.account),
                                                               self.now())
            # Whether Belong staff verified the account by hand, for its own phone alone: matches see the same
            # "Verified" either way, and phone_state (which other replies carry) never says how.
            st = self.session.slots.get(phone.slot)
            if self.session.verify_on:
                out["staff_verified"] = bool(st is not None and st.person is not None and st.person.verified
                                             and st.verified_by == "staff")
            signin["passkeys"] = [{"id": k["credential_id"], "label": k["label"], "added": k["created_on"],
                                   "last_used": k["last_used_on"]} for k in self.store.passkeys_of(phone.account)]
            signin["confirmed"] = self.session.challenges.confirmed(accounts.token_hash(phone.token), phone.account)
            out["signin"] = signin
            # Settings, Connected AIs: the account's own connections (DemoSession.connected_ais, Warden-checked), for
            # its own phone alone, and the address to add Belong at.
            out["connected_ais"] = self.session.connected_ais(phone.account)
            out["connector"] = connector_address(self.issuer)
        return out

    def account_phones(self) -> dict:
        """{label: Phone} for every label this browser holds a live account session for."""
        out = {}
        for label in accounts.account_labels(self.jar, self.secure):
            phone = self.resolve(label)
            if phone.kind == "account":
                out[label] = phone
        return out

    def visible(self) -> dict:
        """{slot: label}: what this browser may see in the presenter's view, its own accounts and its own take-overs
        (the simulated people are always seen)."""
        labels = {p.slot: label for label, p in self.account_phones().items()}
        for slot in list(self.session.take_overs):
            if self.resolve(slot).kind == "simulated":
                labels[slot] = slot
        return labels

    def label_of_address(self, address: str):
        """This browser's label for the kept account whose confirmed address this is, or None."""
        account = self._address_account(address)
        if account is None:
            return None
        return next((label for label, p in self.account_phones().items() if p.account == account), None)

    def _address_account(self, address: str):
        slot = self.session.mail.accounts.get(address)
        return self.session.account_of.get(slot) or self.store.find_by_email(address)

    def address_closed(self, address: str, label) -> bool:
        """A kept account's address, without that account's session in this browser: answered as an address nobody
        holds."""
        return label is None and self._address_account(address) is not None

    def mail_binding(self, create: bool = False):
        """Whose mail this browser wrote: a hash of its one mail cookie (random, TOKEN_DAYS), made on its first send
        when create; None without one."""
        name = cookie_name("mail", self.secure)
        token = self.jar.get(name)
        if token is None or len(token) < 20:
            if not create:
                return None
            token = secrets.token_urlsafe(16)
            self._cookie(name, token, TOKEN_DAYS * 86400)
        return "m:" + hashlib.sha256(token.encode()).hexdigest()

    def mail_owners(self) -> set:
        """The mail this browser may read in a mailbox: what it wrote (mail_binding), and the codes its own accounts
        asked for (Mailer.set_email's "slot:<slot>")."""
        out = {"slot:" + p.slot for p in self.account_phones().values()}
        mine = self.mail_binding()
        if mine is not None:
            out.add(mine)
        return out

    def pre(self) -> str:
        """The browser's one cookie from before it signs in (random, an hour): who a text-message code is for."""
        name = cookie_name("pre", self.secure)
        token = self.jar.get(name)
        if token is None or len(token) < 20:
            token = secrets.token_urlsafe(16)
            self._cookie(name, token, PRE_SECONDS)
        return token

    def may_open_account(self, ai: bool = False) -> None:
        """The caps on new accounts: the phone's and Belong by email's (accounts_per_hour, accounts_max, counting only
        their own), or, with ai, an AI's sign-in page's own (ai_accounts_per_hour, ai_accounts_max), so filling one
        never stops the other; both also per connection's address."""
        n = self.session.plan_numbers
        if ai:
            ok = AI_LIMITS.allowed(self.peer, self.store.count(ai=True), n["ai_accounts_per_hour"],
                                   n["ai_accounts_max"])
        else:
            ok = LIMITS.allowed(self.peer, self.store.count(ai=False), n["accounts_per_hour"], n["accounts_max"])
        if not ok:
            raise DemoError(Limits.REFUSED)

    def may_start_signup(self) -> None:
        """A sign-up through Stripe starting from this connection's address: refused past SIGNUP_STARTS_PER_HOUR in an
        hour (and past payments.PENDING_CAP an hour across the server), else counted now, whether or not an account
        opens later."""
        if not SIGNUP_STARTS.allowed(self.peer, 0, payments.PENDING_CAP, 1):
            raise DemoError(Limits.REFUSED)
        SIGNUP_STARTS.record(self.peer)

    def next_label(self) -> str:
        """The next email-style label (e1, e2, ...) this browser holds no account under."""
        held = set(accounts.account_labels(self.jar, self.secure))
        n = 1
        while f"e{n}" in held:
            n += 1
        return f"e{n}"

    def signed_up(self, slot: str, label: str = None, email: bool = False, ai: bool = False) -> str:
        """A new account on this slot signs this browser in (signed_in; an email account, or one opened on an AI's
        sign-in page, gets the next free e-label here), and counts towards the caps on new accounts (with ai, the AI
        page's own). Returns the label."""
        if email or ai:
            label = self.next_label()
        self.signed_in(self.session.account_of[slot], label)
        (AI_LIMITS if ai else LIMITS).record(self.peer)
        return label

    def signed_in(self, account_id: str, label: str) -> None:
        """This browser signed in to the account under the label: always a fresh session token in the label's cookie,
        never one reused. A label already signed in has its old session ended on the server first."""
        old = self.resolve(label)
        if old.kind == "account":
            self.store.end_session(old.token)
            self.session.challenges.forget(binding=accounts.token_hash(old.token))
        token = self.store.new_session(account_id, self.now())
        self._cookie(cookie_name("account", self.secure, label), token, self.days[0] * 86400)
        self._resolved.pop(label, None)

    def pre_binding(self, label: str) -> str:
        """What a passkey sign-in's challenge is bound to: this browser's cookie from before signing in, and the label."""
        return hashlib.sha256(f"{self.pre()}:{label}".encode()).hexdigest()

    def sign_out(self, label: str) -> None:
        self._cookie(cookie_name("account", self.secure, label), "", 0)
        self._resolved.pop(label, None)

    def take_cookie(self, slot: str, token: str = None) -> None:
        self._cookie(cookie_name("take", self.secure, slot), token or "", 3600 * 24 if token else 0)
        self._resolved.pop(slot, None)


class Refused(Exception):
    """A passkey request refused, with its status code and one plain sentence."""

    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code = code


def _answer(body: dict, fields: tuple) -> tuple:
    """A passkey answer's parts, each canonical base64url within its size (passkeys.b64url_decode): rawId, then the
    response's fields in order."""
    response = body.get("response")
    if not isinstance(response, dict):
        raise passkeys.PasskeyError("That passkey answer isn't in the right shape.")
    sizes = {"clientDataJSON": passkeys.CLIENT_DATA_MAX, "attestationObject": passkeys.ATTESTATION_MAX,
             "authenticatorData": 1024, "signature": passkeys.SIGNATURE_MAX, "userHandle": passkeys.USER_HANDLE_MAX}
    raw_id = passkeys.b64url_decode(body.get("rawId"), passkeys.CREDENTIAL_ID_MAX)
    return (raw_id, *(passkeys.b64url_decode(response.get(f), sizes[f]) for f in fields))


def _ceremony(who: Browser, client_raw: bytes, kind: str, binding: str):
    """The challenge this answer names, taken out of the outstanding ones before anything else is checked
    (accounts.Challenges.pop); refused unless it is live, this binding's, of this kind, and for this address."""
    c = who.session.challenges.pop(passkeys.challenge_of(client_raw), kind, binding)
    if c is None or (c.rp_id, c.origin) != who.rp:
        raise Refused(400, EXPIRED)
    return c


def _options(c, credentials=()) -> dict:
    return {"challenge": passkeys.b64url(c.challenge), "rpId": c.rp_id, "userVerification": "required",
            "allowCredentials": [{"type": "public-key", "id": k} for k in credentials],
            "timeout": accounts.Challenges.LIFETIME * 1000}


def _issued(c):
    if c is None:
        raise Refused(503, "Too many passkey requests at once. Try again in a minute.")
    return c


def _signed_assertion(who: Browser, c, raw_id: bytes, client_raw: bytes, auth_raw: bytes, signature: bytes,
                      handle: bytes, account_id: str = None) -> dict:
    """A sign-in answer checked against the stored passkey it names (of this account, if one is given), and its
    counter moved forward by a compare-and-set (AccountStore.bump_counter). Returns the account's row."""
    store = who.store
    cred = store.passkey(passkeys.b64url(raw_id))
    if cred is None or (account_id is not None and cred["account_id"] != account_id):
        raise Refused(400, UNKNOWN_PASSKEY)
    row = store.get(cred["account_id"])
    if row is None:
        raise Refused(400, UNKNOWN_PASSKEY)
    count = passkeys.verify_assertion(client_raw, auth_raw, signature, handle, cred, row["user_handle"], c.challenge,
                                      c.rp_id, c.origin)
    if not store.bump_counter(cred["credential_id"], count, who.now()):
        raise Refused(400, "That passkey looks like a copy: its counter didn't move forward.")
    return row


def passkey_action(session: DemoSession, who: Browser, found: accounts.Phone, name: str, body: dict) -> dict:
    """One passkey step for one of this browser's phones (lock held); what it adds to the reply. Adding, confirming,
    renaming and removing need that account's session; signing in is for A or B. Each answer's challenge is taken out
    before it is checked (_ceremony). Once an account has a passkey, adding another or removing one needs a fresh
    confirmation with one (accounts.Challenges.confirmed); each change is written in the account's main chat."""
    store, challenges = who.store, session.challenges
    if name.startswith("signin/"):
        if found.label not in accounts.APP_LABELS or found.kind not in ("anonymous", "account"):
            raise Refused(400, "Sign in with a passkey on phone A or B.")
    elif found.kind != "account":
        raise Refused(401, "Sign in first.")
    if name in ("rename", "remove"):
        cred_id = body.get("id") if isinstance(body.get("id"), str) else ""
        if name == "rename":
            if not store.rename_passkey(found.account, cred_id, passkeys.clean_label(body.get("label"))):
                raise Refused(404, "No such passkey.")
            return {}
        if not challenges.confirmed(accounts.token_hash(found.token), found.account):
            raise Refused(403, CONFIRM_FIRST)
        mine = [p for p in store.passkeys_of(found.account) if p["credential_id"] == cred_id]
        if mine:
            try:  # an issuer keeps a passkey or a confirmed address (DemoSession.badges_keep_reach)
                session.badges_keep_reach(found.account, len(store.passkeys_of(found.account)) - 1,
                                          bool((session.mail.of.get(found.slot) or {}).get("confirmed")))
            except DemoError as e:
                raise Refused(409, str(e))
        if not store.remove_passkey(found.account, cred_id):
            raise Refused(404, "No such passkey.")
        session.passkey_noted(found.slot, added=False)
        return {}
    if who.rp is None:
        raise Refused(400, PASSKEYS_NEED)
    rp_id, origin = who.rp
    if name.startswith("signin/"):
        binding = who.pre_binding(found.label)
        if name == "signin/options":
            # With a username: the same discoverable ceremony (no credential hint, whatever the name), and the
            # challenge remembers which account it is for (accounts.signin_challenge), so only a passkey of that
            # account can answer it. It shares the availability check's rate limit.
            if "username" in body and not CHECKS.allow(who.peer, binding):
                raise Refused(429, usernames.Checks.REFUSED)
            c = _issued(accounts.signin_challenge(challenges, store, binding, rp_id, origin, passkeys.OFFERED,
                                                  body.get("username"), "username" in body))
            return {"passkey": accounts.signin_options(c)}
        raw_id, client_raw, auth_raw, signature, handle = _answer(
            body, ("clientDataJSON", "authenticatorData", "signature", "userHandle"))
        c = _ceremony(who, client_raw, "signin", binding)
        row = _signed_assertion(who, c, raw_id, client_raw, auth_raw, signature, handle, c.account_id)
        for label, phone in who.account_phones().items():
            if phone.account == row["id"] and label != found.label:
                raise Refused(400, f"This account is already open on phone {label}.")
        who.signed_in(row["id"], found.label)
        return {"signed_in": found.label}
    binding = accounts.token_hash(found.token)
    keys = store.passkeys_of(found.account)
    if name == "confirm/options":
        if not keys:
            raise Refused(400, "This account has no passkey yet.")
        c = _issued(challenges.issue("confirm", binding, rp_id, origin, passkeys.OFFERED, found.account))
        return {"passkey": _options(c, [k["credential_id"] for k in keys])}
    if name == "confirm/finish":
        raw_id, client_raw, auth_raw, signature, handle = _answer(
            body, ("clientDataJSON", "authenticatorData", "signature", "userHandle"))
        c = _ceremony(who, client_raw, "confirm", binding)
        if c.account_id != found.account:
            raise Refused(400, EXPIRED)
        _signed_assertion(who, c, raw_id, client_raw, auth_raw, signature, handle, found.account)
        challenges.confirm(binding, found.account)
        return {"confirmed": True}
    # register/options and register/finish
    if len(keys) >= passkeys.PASSKEYS_MAX:
        raise Refused(400, f"Belong keeps up to {passkeys.PASSKEYS_MAX} passkeys for an account. Remove one first.")
    if keys and not challenges.confirmed(binding, found.account):
        raise Refused(403, CONFIRM_FIRST)
    if name == "register/options":
        c = _issued(challenges.issue("register", binding, rp_id, origin, passkeys.OFFERED, found.account))
        row = store.get(found.account)
        return {"passkey": {
            "challenge": passkeys.b64url(c.challenge), "rp": {"id": rp_id, "name": passkeys.RP_NAME},
            "user": {"id": passkeys.b64url(row["user_handle"]), "name": passkeys.USER_NAME,
                     "displayName": passkeys.USER_NAME},
            "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in passkeys.OFFERED],
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True,
                                       "userVerification": "required"},
            "attestation": "none", "excludeCredentials": [{"type": "public-key", "id": k["credential_id"]}
                                                          for k in keys],
            "timeout": accounts.Challenges.LIFETIME * 1000}}
    raw_id, client_raw, att_raw = _answer(body, ("clientDataJSON", "attestationObject"))
    c = _ceremony(who, client_raw, "register", binding)
    if c.account_id != found.account:
        raise Refused(400, EXPIRED)
    new = passkeys.verify_registration(client_raw, att_raw, raw_id, c.challenge, c.rp_id, c.origin, c.offered)
    if store.passkey(new.credential_id) is not None:
        raise Refused(400, "That passkey is already added.")
    try:
        store.add_passkey(found.account, new.credential_id, new.public_key, new.kty, new.alg, new.sign_count,
                          passkeys.clean_label(body.get("label")), who.now())
    except StoreError:
        raise Refused(400, "That passkey is already added.")
    session.passkey_noted(found.slot, added=True)
    return {"passkey_added": True}


# -- The person's own AI (oauth.py; SPEC §2, "Your own AI"; TRUST.md #110 to #115) -------------------------------------
# Open to anyone (no demo password): the AI companies' servers call the discovery, registration, token and revocation
# endpoints and /mcp; the person's own browser loads the sign-in and consent page and its steps. Nothing else opens.

OAUTH_OPEN = {"/mcp", "/mcp/", "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp",
              "/.well-known/oauth-protected-resource/mcp/", "/.well-known/oauth-authorization-server",
              "/.well-known/openid-configuration", "/oauth/register", "/oauth/authorize", "/oauth/token",
              "/oauth/revoke", "/authorize.js", "/puzzle", "/puzzle.js", "/puzzle/solve"}
FLOW_STEPS = {"start", "username", "sms_start", "puzzle", "sign_up", "passkey/options", "passkey/finish", "continue", "approve",
              "deny"}
FLOW_PER_MINUTE = 30  # steps a minute for one pending sign-in
OAUTH_BODY_MAX = 8 * 1024
NO_HTTPS = "Connecting an AI needs https."
NO_ACCOUNTS = "This server keeps no accounts, so no AI can connect to it."
_flow_counts: dict = {}
_flow_lock = threading.Lock()
# Where the dev-only cross-origin headers may go (BELONG_MCP_ORIGINS; never set on the hosted server).
CORS_PATHS = OAUTH_OPEN - {"/oauth/authorize", "/authorize.js", "/puzzle", "/puzzle.js", "/puzzle/solve"}
MCP_BODY_MAX = 64 * 1024  # one JSON-RPC message to /mcp
# The compute puzzle a new listing from an AI Belong doesn't know needs (connected.py), solved in the person's own
# browser: open without the demo password (its ticket is the only key, and it buys only that one listing).
PUZZLE_SOLVES_PER_MINUTE = 10  # per address
_puzzle_counts: dict = {}


_MCP_VERSION: list = []


def _mcp_version() -> str:
    """The version /mcp names itself by: the start of the published sign-in code's measurement (attest.py)."""
    if not _MCP_VERSION:
        _MCP_VERSION.append(attest.measurements()["accounts"][:12])
    return _MCP_VERSION[0]


def flow_cookie(key: str, secure: bool) -> str:
    """One flow cookie per pending sign-in (its first 8 characters), so two at once (two AIs in two tabs) don't break
    each other, and a sign-in started elsewhere can't overwrite this one."""
    return ("__Host-" if secure else "") + "belong_flow_" + key[:8]


def connector_address(issuer) -> str | None:
    """The address to add Belong at in an AI: the first name in BELONG_HOSTS over https, else this request's own
    (on this computer), else None."""
    hosts = [h.strip().lower() for h in os.environ.get("BELONG_HOSTS", "").split(",") if h.strip()]
    if hosts:
        return f"https://{hosts[0]}/mcp"
    return oauth.resource_of(issuer) if issuer else None


def _flow_allowed(key: str) -> bool:
    now = time.monotonic()
    with _flow_lock:
        for k in [k for k, v in _flow_counts.items() if v and now - v[-1] >= 60]:
            del _flow_counts[k]
        times = [t for t in _flow_counts.get(key, []) if now - t < 60]
        if len(times) >= FLOW_PER_MINUTE:
            _flow_counts[key] = times
            return False
        _flow_counts[key] = times + [now]
        return True


def _flow_label(who: Browser, account_id) -> str | None:
    """This browser's label for a live session of this account, or None."""
    return next((label for label, p in who.account_phones().items() if p.account == account_id), None)


def flow_step(session: DemoSession, who: Browser, step: str, key: str, cookie: str, pending, body: dict) -> dict:
    """One step of Belong's sign-in and consent page for an AI (lock held), for the pending request this browser's flow
    cookie started. Sign in with this browser's session ("continue") or a passkey, or sign up on the phone's own
    fields with a code by text message checked once (made-up numbers only while texts are simulated); then Connect
    ("approve": same origin, the same account's live session in this browser) or Cancel ("deny"). A phone number is
    never a way to sign in. Each step's reply goes to this browser alone; what the AI gets is only the return address
    with its code (DemoSession.ai_approve)."""
    store = session.store
    flow_hash = hashlib.sha256(cookie.encode()).hexdigest()
    asker = "flow:" + flow_hash[:32]
    if step == "start":
        phones = who.account_phones()
        rows = []
        for label, phone in phones.items():
            row = store.get(phone.account)
            if row is not None:
                rows.append({"label": label, "first_name": row["first_name"], "username": row["username"]})
        return {"consent": session.ai_consent(pending), "accounts": rows,
                "signed_in": pending.account_id is not None and _flow_label(who, pending.account_id) is not None,
                "signin": {"available": passkeys.available(), "rp_ok": who.rp is not None,
                           "made_up_only": session.doors.sms.made_up_only},
                "verify": session.verify_on}
    if step == "username":
        if not CHECKS.allow(who.peer, "f:" + flow_hash):
            raise Refused(429, usernames.Checks.REFUSED)
        return {"username": session.username_answer(body.get("username"))}
    if step == "sms_start":
        return {"code": session.sms_start(None, body.get("number"), asker=asker)["code"]}
    if step == "puzzle":  # while text messages are off: the sign-up's compute puzzle, for the page to solve
        return {"puzzle": session.signup_puzzle()}
    if step == "sign_up":
        if body.get("username") is not None and not CHECKS.allow(who.peer, "f:" + flow_hash):
            raise Refused(429, usernames.Checks.REFUSED)
        who.may_open_account(ai=True)
        slot = session.new_slot_id()
        session.slots[slot] = _Slot(slot)
        try:
            door, proof = ("sms", {"number": body.get("number"), "code": body.get("code")}) if session.verify_on \
                else ("proof_of_work", {"challenge": body.get("challenge"), "counter": body.get("counter")})
            session.sign_up(slot, door, body.get("name"), body.get("age"), body.get("gender"), proof, asker=asker,
                            username=body.get("username"), front="ai")
        except (DemoError, MailError) as e:
            if slot in session.account_of:
                session.delete_account(slot)
            raise DemoError(str(e))
        finally:
            if slot not in session.account_of:
                session.slots.pop(slot, None)
        who.signed_up(slot, ai=True)
        session.oauth.bind(key, cookie, session.account_of[slot])
        return {"signed_in": True}
    if step == "continue":
        label = body.get("label")
        phone = who.account_phones().get(label) if isinstance(label, str) else None
        if phone is None:
            raise Refused(401, "Sign in first.")
        session.oauth.bind(key, cookie, phone.account)
        return {"signed_in": True}
    if step.startswith("passkey/"):
        if not passkeys.available():
            raise Refused(503, PASSKEYS_OFF)
        if who.rp is None:
            raise Refused(400, PASSKEYS_NEED)
        rp_id, origin = who.rp
        binding = hashlib.sha256(f"flow:{cookie}".encode()).hexdigest()
        if step == "passkey/options":
            if "username" in body and not CHECKS.allow(who.peer, "f:" + flow_hash):
                raise Refused(429, usernames.Checks.REFUSED)
            c = _issued(accounts.signin_challenge(session.challenges, store, binding, rp_id, origin, passkeys.OFFERED,
                                                  body.get("username"), "username" in body))
            return {"passkey": accounts.signin_options(c)}
        raw_id, client_raw, auth_raw, signature, handle = _answer(
            body, ("clientDataJSON", "authenticatorData", "signature", "userHandle"))
        c = _ceremony(who, client_raw, "signin", binding)
        row = _signed_assertion(who, c, raw_id, client_raw, auth_raw, signature, handle, c.account_id)
        if _flow_label(who, row["id"]) is None:
            who.signed_in(row["id"], who.next_label())
        session.oauth.bind(key, cookie, row["id"])
        return {"signed_in": True}
    if step == "approve":
        if pending.account_id is None or _flow_label(who, pending.account_id) is None:
            raise Refused(401, "Sign in first.")
        return {"redirect": session.ai_approve(key, cookie, pending.account_id)}
    if step == "deny":
        return {"redirect": session.ai_deny(key, cookie)}
    raise Refused(404, "No such step.")


def view(session: DemoSession, who: Browser = None, phone=None) -> tuple:
    """(status, body) for every reply about the demo, GET, POST and error alike, with the session's lock held.
    Without kept accounts, as before: one phone (?phone=) or every phone with the presenter's view. With them, for
    this browser only: a phone it holds (its label's account, the title screen for A or B, a simulated person it took
    over), or 404 "No such phone." for anything else; without ?phone=, its own phones and the presenter's view filtered
    to them (DemoSession.presenter_view)."""
    if session.store is None or who is None:
        if phone is not None:
            if phone not in session.slots:
                return 404, {"error": "No such phone."}
            return 200, {"phones": {phone: session.phone_state(phone)}}
        return 200, session.state()
    if phone is not None:
        found = who.resolve(phone)
        if found.kind == "none":
            return 404, {"error": "No such phone."}
        return 200, {"phones": {phone: who.phone_view(found)}}
    phones = {}
    for label in dict.fromkeys(list(accounts.APP_LABELS) + list(who.account_phones())):
        found = who.resolve(label)
        if found.kind != "none":
            phones[label] = who.phone_view(found)
    labels = who.visible()
    for slot, label in labels.items():
        if label == slot:  # a simulated person this browser took over
            phones[slot] = session.phone_state(slot)
    return 200, {"phones": phones, "room": session.presenter_view(labels)}


# -- The admin panel (/admin): the numbers behind plans and doors ----------------------------------

# Where the running server keeps the admin panel's numbers between restarts (out/ is git-ignored). None until serve()
# sets it: tests and imports never read or write it, and their numbers live in memory alone.
ADMIN_FILE = ROOT / "out" / "admin.json"
_admin_path = None


def load_admin(session: DemoSession, path: Path) -> None:
    """The numbers kept in that file, onto the session, and Belong staff's added words onto banned.py (at start, so no
    receipt: nothing changed). A file that is missing changes nothing; numbers that don't pass plans.validated are
    ignored as a whole, and said so (never what the words are)."""
    from . import plans
    if not path.exists():
        return
    try:
        kept = json.loads(path.read_text())
        numbers = plans.validated(kept.get("numbers"), session.plan_numbers)
    except (ValueError, AttributeError) as e:
        print(f"Ignoring the numbers in {path}: {e}", flush=True)
    else:
        session.plan_numbers.update(numbers)
    try:
        banned.set_extra(json.loads(path.read_text()).get("banned_extra") or [])
    except (ValueError, AttributeError):
        print(f"Ignoring the added words in {path}: not in the right shape.", flush=True)


_admin_lock = threading.Lock()


def save_admin(path: Path, numbers: dict = None, banned_extra: list = None) -> None:
    """The numbers, or Belong staff's added words, into that file, the other kept as it was (read, one part replaced,
    both written back), whole or not at all (written beside it, then moved into place)."""
    with _admin_lock:
        kept = {}
        if path.exists():
            try:
                kept = json.loads(path.read_text())
                kept = kept if isinstance(kept, dict) else {}
            except ValueError:
                kept = {}
        if numbers is not None:
            kept["numbers"] = numbers
        if banned_extra is not None:
            kept["banned_extra"] = banned_extra
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: kept[k] for k in ("numbers", "banned_extra") if k in kept}, indent=1,
                                  sort_keys=True))
        os.replace(tmp, path)


def admin_state() -> dict:
    """The admin panel's numbers and counts: the demo's phones and simulated people, each account once, and the kept
    accounts counted from the database (floored)."""
    with SESSION.lock:
        rows, state = SESSION.account_rows(), SESSION.admin_state(counts={})
        if SESSION.store is not None:
            # A kept account is counted only from the database below, never exactly here, even while it is seated
            # on a phone: "counts" holds the simulated people alone.
            rows = {k: v for k, v in rows.items() if k[0] == "simulated"}
    state = {**state, "counts": DemoSession.count_accounts(rows)}
    store = SESSION.store
    if store is not None:
        # The kept accounts, counted from the database, each count under COUNT_FLOOR said only as "fewer than 20", so
        # watching the counts around one person's sign-up says nothing about their door, plan or verification. The
        # simulated people keep nothing.
        state["stored"] = floored(store.counts())
        if SESSION.payments is not None:  # Stripe's part, counts only: fees paid and live Monthly subscriptions
            state["payments"] = floored(store.payment_counts())
        state["simulated"] = len(SESSION.personas)
    state["banned_extra"] = banned_rows_shown()  # Belong staff's added words, masked
    return state if SESSION.verify_on else without_verify(state)


# The admin numbers that only text messages and the ID check use (plans.NUMBERS), left out of the panel while they're
# off (switches.py), with the counts of verified accounts, of their doors and of ID check fees.
VERIFY_NUMBERS = {"verification_fee_usd", "id_check_tries", "sms_sends_per_number_per_day", "sms_wrong_codes_per_number",
                  "sms_starts_per_account_per_day", "sms_wrong_codes_per_account_per_day", "sms_code_minutes"}


def without_verify(state: dict) -> dict:
    """The admin panel's state with nothing of text messages or the ID check: their numbers, the verified and not
    verified counts, the two doors that are theirs, and the ID check fees paid. "verify": False tells the page."""
    def counts(c):
        if not isinstance(c, dict):
            return c
        c = {k: v for k, v in c.items() if k not in ("verified", "not_verified")}
        if isinstance(c.get("by_door"), dict):
            c["by_door"] = {d: n for d, n in c["by_door"].items() if d not in ("sms", "id_check")}
        return c
    out = {**state, "verify": False}
    out["numbers"] = {k: v for k, v in state.get("numbers", {}).items() if k not in VERIFY_NUMBERS}
    out["ranges"] = {k: v for k, v in state.get("ranges", {}).items() if k not in VERIFY_NUMBERS}
    for key in ("counts", "stored"):
        if key in out:
            out[key] = counts(out[key])
    if isinstance(out.get("payments"), dict):
        out["payments"] = {k: v for k, v in out["payments"].items() if k != "fees_paid"}
    return out


COUNT_FLOOR = 20


def floored(counts):
    """Counts with every number under COUNT_FLOOR said only as "fewer than 20"."""
    if isinstance(counts, dict):
        return {k: floored(v) for k, v in counts.items()}
    return f"fewer than {COUNT_FLOOR}" if isinstance(counts, int) and counts < COUNT_FLOOR else counts


def admin_post(body: dict) -> dict:
    """The admin panel's change (DemoSession.set_plan_numbers), then kept in the file when the server runs with
    one."""
    with SESSION.lock:
        changed = SESSION.set_plan_numbers(body.get("numbers"))
        numbers = dict(SESSION.plan_numbers)
    if changed and _admin_path is not None:
        save_admin(_admin_path, numbers=numbers)
    return {**admin_state(), "changed": changed}


def banned_rows_shown() -> list:
    """Belong staff's added words as the admin panel lists them: masked (first letter, length, whole word or inside
    words, kind, day added), with the id to remove one. Never the word."""
    out = []
    for r in banned.extra_rows():
        try:
            word = banned.decode(r["e"])
        except ValueError:
            continue
        out.append({"id": r.get("id"), "first": word[:1], "letters": len(word), "mode": r["mode"], "cat": r["cat"],
                    "added": r.get("added")})
    return out


BANNED_ADD_PER_HOUR = 30
_banned_changes: list = []


def admin_banned_post(body: dict) -> dict:
    """{"add": word, "mode": "token" | "substring", "category": "slur" | "abuse" | "hate"} or {"remove": id}: Belong
    staff's additions to the words that aren't allowed (banned.add_problem: at least 3 letters, a word found inside
    others at least 6, and never one that would refuse an ordinary name or word). Kept in the admin file (save_admin),
    each add or remove an admin_banned_word receipt over the entry's hash alone. Not retroactive: only text that is
    new or changed is checked against it. At most BANNED_ADD_PER_HOUR changes an hour."""
    now = time.monotonic()
    _banned_changes[:] = [t for t in _banned_changes if now - t < 3600]
    if len(_banned_changes) >= BANNED_ADD_PER_HOUR:
        raise DemoError("Too many changes to the word list this hour. Try again later.")
    rows = banned.extra_rows()
    if "remove" in body:
        kept = [r for r in rows if r.get("id") != body.get("remove")]
        if len(kept) == len(rows):
            raise DemoError("No such word.")
        gone = next(r for r in rows if r.get("id") == body.get("remove"))
        action, entry = "remove", gone["e"]
    else:
        mode = {"token": "t", "substring": "s"}.get(body.get("mode"))
        word = body.get("add")
        problem = banned.add_problem(word, mode, body.get("category"))
        if problem:
            raise DemoError(problem)
        entry = banned.encode(word.strip())
        if any(r["e"] == entry for r in rows):
            raise DemoError("That word is already on the list.")
        kept = rows + [{"id": secrets.token_hex(4), "mode": mode, "cat": body["category"], "e": entry,
                        "added": SESSION._real_now()[:10]}]
        action = "add"
    banned.set_extra(kept)
    _banned_changes.append(now)
    if _admin_path is not None:
        save_admin(_admin_path, banned_extra=kept)
    with SESSION.lock:
        SESSION.warden.record_banned_word(action, entry)
    return {"banned_extra": banned_rows_shown()}


def admin_badges() -> dict:
    """Private badges, for the admin panel: counts only (badges by status, holdings in all), each under COUNT_FLOOR said
    only as "fewer than 20". Never a badge's holders."""
    with SESSION.lock:
        return {"badges": floored(SESSION.badges.counts())}


def admin_badges_post(body: dict) -> dict:
    """{"find": number}: whether a badge with that number is live, and its name and issuer name (what anyone it was
    offered to saw), so Belong can act on a report; {"revoke": number, "confirm": true}: Belong removes the whole badge
    at once (holders keep their accounts), with an admin_badge_revoked receipt whose commitment alone holds the
    number."""
    number = body.get("revoke", body.get("find"))
    if not isinstance(number, int) or isinstance(number, bool):
        raise DemoError("Give a badge's number.")
    with SESSION.lock:
        if "revoke" in body:
            if body.get("confirm") is not True:
                raise DemoError("Confirm first: the badge ends for every holder at once.")
            done = SESSION.revoke_badge(number)
            if done:
                SESSION.warden.record_revoke(number)
            return {"badges": floored(SESSION.badges.counts()), "revoked": done}
        return {"badges": floored(SESSION.badges.counts()), "found": SESSION.badges.find(number)}


# -- The hosted demo's password (BELONG_PASSWORD) ------------------------------------------------

COOKIE = "belong_session"
SIGNED_IN_FOR = 30 * 24 * 3600  # seconds
# Open without the demo's password: the sign-in page; the icon, because a phone fetches it for its home screen without
# the cookie; and Stripe's webhook, which can't hold the demo's password and is let in by its own signature alone
# (_stripe_webhook). Besides these, the design files (/ds/...), which the sign-in page needs, and the person's own AI's
# paths (OAUTH_OPEN and /oauth/flow/...), which hold their own checks. Nothing else opens.
OPEN_PATHS = {"/login", "/apple-touch-icon.png", STRIPE_WEBHOOK}
LOGIN_LIMIT = 20  # failed attempts a minute, from anyone; then sign-in pauses for that minute
_failures: list = []
_failures_lock = threading.Lock()


# On every reply: scripts and styles only from this server (the pages' own inline ones included), nothing framed by
# another site, no plugins, no base or form target elsewhere, and no referrer sent on.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' "
                               "'unsafe-inline'; img-src 'self' data:; font-src 'self'; object-src 'none'; "
                               "base-uri 'none'; frame-ancestors 'self'; connect-src 'self'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
# The admin panel, where a staff session's cookie lives: no inline script at all (its script is /admin.js), so a value
# drawn by mistake as markup could never run with it.
ADMIN_CSP = SECURITY_HEADERS["Content-Security-Policy"].replace("script-src 'self' 'unsafe-inline'", "script-src 'self'")
STRICT_SCRIPT_PAGES = {"/admin", "/oauth/authorize", "/puzzle"}
# Belong's sign-in and consent page for an AI: never framed by anyone, itself included (a click on Connect must be the
# person's own, on Belong's page).
FRAMELESS_PAGES = {"/oauth/authorize", "/puzzle"}
FRAMELESS_CSP = ADMIN_CSP.replace("frame-ancestors 'self'", "frame-ancestors 'none'")


def _password() -> str:
    return os.environ.get("BELONG_PASSWORD", "")


def _session_token(password: str) -> str:
    """What the cookie holds: derived from the password, so it proves you knew it without containing
    it, survives restarts and redeploys, and stops working when the password changes."""
    return hmac.new(password.encode(), b"belong demo session v1", hashlib.sha256).hexdigest()


def _authorized(cookie_header: str) -> bool:
    """With BELONG_PASSWORD set (the hosted demo), every request needs the sign-in cookie."""
    password = _password()
    if not password:
        return True
    given = parse_cookies(cookie_header or "").get(COOKIE, "")
    return hmac.compare_digest(given.encode(), _session_token(password).encode())


def _too_many_failures(record: bool = False) -> bool:
    now = time.monotonic()
    with _failures_lock:
        _failures[:] = [t for t in _failures if now - t < 60]
        if record:
            _failures.append(now)
        return len(_failures) >= LOGIN_LIMIT


def _safe_next(target: str) -> str:
    """Only a path on this site (never another site) after signing in."""
    return target if target.startswith("/") and not target.startswith("//") and "\\" not in target else "/"


# -- Which addresses the server answers to, and requests from other sites ---------------------------------------------

_bound_host = None  # the --host address serve() listens on


def allowed_hosts() -> set:
    """The names this server answers to (the Host header, without its port): localhost, 127.0.0.1 and [::1], the
    address it listens on unless that is every address, and BELONG_HOSTS (comma-separated; the hosted server sets its
    own name). Anything else gets 421 with no body, which also stops DNS rebinding against a local server."""
    hosts = {"localhost", "127.0.0.1", "[::1]"}
    if _bound_host and _bound_host not in ("0.0.0.0", "::", ""):
        hosts.add(_bound_host.lower() if ":" not in _bound_host else f"[{_bound_host.lower()}]")
    hosts |= {h.strip().lower() for h in os.environ.get("BELONG_HOSTS", "").split(",") if h.strip()}
    return hosts


_HOST = re.compile(r"(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9.-]{1,253})(?::([0-9]{1,5}))?")


def host_name(header):
    """The name in a Host header (lower case, without its port), or None if it isn't one."""
    found = _HOST.fullmatch(header.strip()) if isinstance(header, str) else None
    return found.group(1).lower() if found else None


def _loopback(address) -> bool:
    try:
        return ipaddress.ip_address(str(address).split("%")[0]).is_loopback
    except ValueError:
        return False


class _Handler(BaseHTTPRequestHandler):
    def _host(self):
        """The allowed name this request is for, or None (then 421)."""
        name = host_name(self.headers.get("Host", ""))
        return name if name in allowed_hosts() else None

    def _behind_proxy(self) -> bool:
        """X-Forwarded-* is believed only behind the server's own proxy: BELONG_BEHIND_PROXY=1 and a loopback peer."""
        return os.environ.get("BELONG_BEHIND_PROXY") == "1" and _loopback(self.client_address[0])

    def _https(self) -> bool:
        return self._behind_proxy() and self.headers.get("X-Forwarded-Proto", "") == "https"

    def _secure(self) -> bool:
        """Cookies Secure (and __Host- named): over https, and always on the hosted demo except to a loopback host."""
        if self._https():
            return True
        host = host_name(self.headers.get("Host", "")) or ""
        return bool(os.environ.get("BELONG_REQUIRE_PASSWORD")) and host not in ("localhost", "127.0.0.1", "[::1]")

    def _peer(self) -> str:
        """The connection's address, for the caps on new accounts and on an AI's registrations and token requests
        (in memory, never stored or logged)."""
        if self._behind_proxy():
            hops = [h.strip() for h in self.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
            if hops:
                return hops[-1]
        return str(self.client_address[0])

    def _origin(self) -> str:
        return ("https://" if self._https() else "http://") + self.headers.get("Host", "").strip()

    def _cross_site(self) -> bool:
        """A POST from another site: Sec-Fetch-Site, when sent, must be same-origin; otherwise Origin, when sent, must
        be this server's own; with neither, it is refused only when it carries an account cookie (so a plain HTTP
        client without cookies still works)."""
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site is not None:
            return fetch_site.strip().lower() != "same-origin"
        origin = self.headers.get("Origin")
        if origin is not None:
            return origin.strip() != self._origin()
        jar = parse_cookies(self.headers.get("Cookie", ""))
        return any(n.startswith(("belong_a_", "__Host-belong_a_", "belong_pre", "__Host-belong_pre", "belong_t_",
                                 "__Host-belong_t_", "belong_admin", "__Host-belong_admin", "belong_flow_",
                                 "__Host-belong_flow_")) for n in jar)

    def _same_origin(self) -> bool:
        """Stricter than _cross_site, for Belong staff's person tools: Sec-Fetch-Site (same-origin) or Origin (this
        server's own) must be there and say so; a request with neither is refused, cookie or not."""
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site is not None:
            return fetch_site.strip().lower() == "same-origin"
        origin = self.headers.get("Origin")
        return origin is not None and origin.strip() == self._origin()

    def _admin_people(self, path: str):
        """Belong staff's person tools (admin_people_post), behind every check the other admin routes have, a stricter
        origin check, and their own password and session."""
        body = self._read_json()
        if body is None:
            return
        if self._query().get("phone") is not None:
            return self._json(403, {"error": "The admin panel is for the presenter only."})
        if not self._same_origin():
            return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        secure = self._secure()
        name = admin_cookie(secure)
        token = parse_cookies(self.headers.get("Cookie", "")).get(name)
        try:
            code, out, new = admin_people_post(SESSION, path, body, token, self._peer())
        except admin_people.Refused as e:
            return self._json(e.code, {"error": str(e)})
        if new is not None:
            life = admin_people.SESSION_MAX if new else 0
            self._extra_cookies = [f"{name}={new}; Path=/; Max-Age={life}; HttpOnly; SameSite=Strict"
                                   + ("; Secure" if secure else "")]
        return self._json(code, out)

    def _browser(self, session: DemoSession) -> Browser:
        """This request's browser (kept accounts), whose cookies go out with the reply."""
        self._who = Browser(session, self.headers.get("Cookie", ""), self._secure(), self._peer())
        self._who.rp = self._rp()
        self._who.issuer = self._issuer()
        return self._who

    def _issuer(self):
        """This request's OAuth issuer, from the allowed name it is for (allowed_hosts, never the raw header): https and
        that name behind the server's own proxy, or plain http with the port the browser used on this computer only;
        None anywhere else (a network address over plain http: no AI can connect there)."""
        found = _HOST.fullmatch(self.headers.get("Host", "").strip())
        name = self._host()
        if found is None or name is None:
            return None
        if self._https():
            return "https://" + name
        if name in ("localhost", "127.0.0.1", "[::1]"):
            port = found.group(2)
            return "http://" + name + (f":{port}" if port else "")
        return None

    def _cors_origin(self, path: str):
        """The dev-only cross-origin reader allowed here (BELONG_MCP_ORIGINS lists it exactly), or None."""
        origin = self.headers.get("Origin")
        allowed = {o.strip() for o in os.environ.get("BELONG_MCP_ORIGINS", "").split(",") if o.strip()}
        return origin if path in CORS_PATHS and origin in allowed else None

    def _rp(self):
        """(rpId, origin) for passkeys on this request, or None. The rpId is the allowed name this request is for
        (allowed_hosts, never the raw header), never an IP address; passkeys need a secure context: https, or
        localhost on this computer. The origin is the scheme, that name and the port the browser used."""
        found = _HOST.fullmatch(self.headers.get("Host", "").strip())
        name = self._host()
        if found is None or name is None:
            return None
        try:
            ipaddress.ip_address(name.strip("[]"))
            return None
        except ValueError:
            pass
        https = self._https()
        if not https and name != "localhost":
            return None
        port = found.group(2)
        return name, ("https://" if https else "http://") + name + (f":{port}" if port else "")

    def _locked_out(self, path: str) -> bool:
        if path in OPEN_PATHS or path in OAUTH_OPEN or path.startswith("/ds/") or path.startswith("/oauth/flow/") or \
                _authorized(self.headers.get("Cookie", "")):
            return False
        if self.command == "GET" and not path.startswith("/api/"):
            from urllib.parse import quote
            self.send_response(303)
            self.send_header("Location", "/login?next=" + quote(self.path, safe="/"))
            self.end_headers()
        else:
            # Read (and drop) any body first: answering before it's read can cut the connection
            # before the answer arrives.
            length = self._body_length()
            if length and length <= MAX_BODY:
                self.rfile.read(length)
            self._json(401, {"error": "This demo needs its password. Sign in at /login."})
        return True

    def _body_length(self):
        """The request's Content-Length: a plain whole number, never negative; None if it is anything else, which is
        refused before any of the body is read (security review F05)."""
        raw = (self.headers.get("Content-Length") or "0").strip()
        return int(raw) if raw.isascii() and raw.isdigit() else None

    def _login_page(self, code: int = 200, next_path: str = "/", error: str = "") -> None:
        page = (WEB / "login.html").read_text()
        page = page.replace("{{next}}", html.escape(_safe_next(next_path)))
        page = page.replace("{{error_class}}", " error" if error else "")
        page = page.replace("{{error}}", f'<p class="error" role="alert">{html.escape(error, quote=False)}</p>' if error else "")
        self._send(code, page.encode(), "text/html; charset=utf-8")

    def _login(self) -> None:
        from urllib.parse import parse_qs
        length = self._body_length()
        if length is None:
            return self._json(400, {"error": "Bad request: Content-Length"})
        if length > MAX_BODY:
            return self._json(413, {"error": "Request too large."})
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8", "replace")).items()}
        next_path = _safe_next(form.get("next", "/"))
        password = _password()
        if not password:
            return self._redirect(next_path)
        if _too_many_failures():
            return self._login_page(429, next_path, "Too many tries. Wait a minute, then try again.")
        if not hmac.compare_digest(form.get("password", "").encode(), password.encode()):
            _too_many_failures(record=True)
            return self._login_page(401, next_path, "That password isn't right.")
        secure = "; Secure" if self._secure() else ""
        self.send_response(303)
        self.send_header("Set-Cookie", f"{COOKIE}={_session_token(password)}; Path=/; Max-Age={SIGNED_IN_FOR}; "
                                       f"HttpOnly; SameSite=Lax{secure}")
        self.send_header("Location", next_path)
        self.end_headers()

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        path = self.path.split("?")[0]
        strict = path in STRICT_SCRIPT_PAGES
        for header, value in SECURITY_HEADERS.items():
            if header == "Content-Security-Policy":
                value = FRAMELESS_CSP if path in FRAMELESS_PAGES else ADMIN_CSP if strict else value
            self.send_header(header, value)
        if path in FRAMELESS_PAGES:
            self.send_header("X-Frame-Options", "DENY")
        cors = self._cors_origin(path)
        if cors is not None:
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Access-Control-Expose-Headers", "WWW-Authenticate")
            self.send_header("Vary", "Origin")
        for header, value in getattr(self, "_extra_headers", ()):
            self.send_header(header, value)
        self._extra_headers = []
        who = getattr(self, "_who", None)
        for cookie in (who.cookies if who is not None else ()):
            self.send_header("Set-Cookie", cookie)
        for cookie in getattr(self, "_extra_cookies", ()):
            self.send_header("Set-Cookie", cookie)
        self._extra_cookies = []
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def _refuse_host(self) -> bool:
        """421 with no body for a Host this server doesn't answer to (allowed_hosts)."""
        self._who = None
        if self._host() is not None:
            return False
        length = self._body_length() if self.command == "POST" else 0
        if length and length <= MAX_BODY:
            self.rfile.read(length)
        self.send_response(421)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return True

    def do_GET(self):
        path = self.path.split("?")[0]
        if self._refuse_host() or self._locked_out(path):
            return
        if path in OAUTH_OPEN or path.startswith("/oauth/"):
            return self._oauth_get(path)
        if path == "/login":
            if _authorized(self.headers.get("Cookie", "")):  # signed in already, or no password set
                return self._redirect(_safe_next(self._query().get("next", "/")))
            return self._login_page(next_path=self._query().get("next", "/"))
        if path == "/api/state":
            phone = self._query().get("phone")
            with SESSION.lock:
                _match_if_due(SESSION)
                # A single-phone page (a phone of its own, or a taken-over person): just that phone, without the
                # presenter's view and its leak audit. With kept accounts, only what this browser holds (view).
                who = self._browser(SESSION) if SESSION.store is not None else None
                return self._json(*view(SESSION, who, phone))
        if path == "/api/mail":
            q = self._query()
            with SESSION.lock:
                _match_if_due(SESSION)
                SESSION.mail.sync()
                who = self._browser(SESSION) if SESSION.store is not None else None
                if q.get("phone") is not None:
                    slot = who.phone_slot(q["phone"]) if who is not None else q["phone"]
                    mine = phone_address(SESSION, slot)
                    if mine is None:
                        return self._json(404, {"error": "That phone has no confirmed email address."})
                    return self._json(200, mailbox(SESSION, mine, who))
                if not mail_address(q.get("address")):
                    return self._json(400, {"error": "Give an email address."})
                return self._json(200, mailbox(SESSION, q["address"], who))
        if path in ("/api/admin", "/api/admin/badges"):
            if self._query().get("phone") is not None:
                return self._json(403, {"error": "The admin panel is for the presenter only."})
            if path == "/api/admin":
                # Whether Belong staff's person tools are on here, and whether this browser holds a live staff session.
                token = parse_cookies(self.headers.get("Cookie", "")).get(admin_cookie(self._secure()))
                on = person_tools_on(SESSION)
                return self._json(200, {**admin_state(), "people": {
                    "on": on, "signed_in": on and STAFF.session(token) is not None}})
            return self._json(200, admin_badges())
        if path == "/api/badges":
            return self._badges(self._query().get("phone"), None)
        if path == "/api/demo":
            # What the live demo holds, so the inspector can tell whether its run shows the same people.
            return self._json(200, {"seed": SESSION.seed, "people": SESSION.people, "verify": SESSION.verify_on})
        if path.startswith("/ds/"):
            return self._design_file(path.removeprefix("/ds/"))
        if path.startswith("/api/trust/"):
            return self._trust_get(path.removeprefix("/api/trust/"))
        if path == "/api/layout":
            # The profile's rows for a kind of match, when the person changes the kind in the editor.
            return self._json(200, SESSION.layout(self._query().get("kind")))
        route = FILES.get(path)
        if path == "/run.json" and route and not route[0].exists():
            return self._json(503, {"preparing": True})  # the inspector's run is still being built
        if route is None or not route[0].exists():
            return self.send_error(404)
        body = route[0].read_bytes()
        if route[1].startswith(("text/html", "text/javascript")):
            # A page's parts that exist only while text messages and the ID check are on (switches.strip_verify).
            body = switches.strip_verify(body.decode(), SESSION.verify_on).encode()
        self._send(200, body, route[1])

    def _design_file(self, rel: str):
        """Belong design system files (tokens, components, fonts, logo). Fixed list, no paths from the URL."""
        files = {"tokens.css": "text/css; charset=utf-8", "belong.css": "text/css; charset=utf-8",
                 "theme-dark.css": "text/css; charset=utf-8"}
        files.update({f"fonts/{f.name}": "font/woff2" for f in (WEB / "ds" / "fonts").glob("*.woff2")})
        files.update({f"logo/{f.name}": "image/svg+xml" for f in (WEB / "ds" / "logo").glob("*.svg")})
        ctype = files.get(rel)
        if ctype is None:
            return self.send_error(404)
        self._send(200, (WEB / "ds" / rel).read_bytes(), ctype)

    def _query(self) -> dict:
        from urllib.parse import parse_qs, urlparse
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _trust_get(self, what: str):
        q = self._query()
        if what == "attestation":
            return self._json(200, attest.attestation(q.get("nonce", ""), SESSION.verify_on))
        if what == "source":
            m = attest.measurements()
            return self._json(200, {"open_source": m["open_source_files"], "warden_measurement": m["warden"],
                                    "matchmaker_measurement": m["matchmaker"]})
        if what.startswith("source/"):
            text = attest.open_source_text(what.removeprefix("source/"))
            if text is None:
                return self._json(404, {"error": "Not one of the published files. See /api/trust/source."})
            return self._send(200, text.encode(), "text/plain; charset=utf-8")
        if what == "matchmaker":
            # Which Matchmaker runs (the trust page says so): the rules alone, or with the Matchmaker AI (OpenAI's API
            # or the server set). Only which model, never what it was sent or what it answered.
            with SESSION.lock:
                state = SESSION.matchmaker_state()
            return self._json(200, {"ai": state["ai"], "model": state.get("model", "") if state["ai"] else ""})
        if what == "receipts":
            try:
                start = max(0, int(q.get("from", 0)))
            except ValueError:
                start = 0
            with SESSION.lock:
                log = [r.to_dict() for r in SESSION.warden.receipts]
            prev = log[start - 1]["hash"] if 0 < start <= len(log) else "0" * 64
            return self._json(200, {"total": len(log), "from": start, "prev_hash": prev,
                                    "receipts": log[start:start + 5000]})
        return self.send_error(404)

    def do_POST(self):
        path = self.path.split("?")[0]
        if self._refuse_host() or self._locked_out(path):
            return
        if path in ("/mcp", "/mcp/", "/oauth/register", "/oauth/token", "/oauth/revoke"):
            return self._oauth_post(path)  # called by an AI's servers: no cookie is ever read here
        if path == "/puzzle/solve":
            if not self._same_origin():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._puzzle_solve()
        if path.startswith("/oauth/flow/"):
            if self._cross_site():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._flow_post(path.removeprefix("/oauth/flow/"))
        if (path.startswith("/api/") or path == "/login") and self._cross_site():
            length = self._body_length()
            if length and length <= MAX_BODY:
                self.rfile.read(length)
            return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        if path == "/login":
            return self._login()
        if path == STRIPE_WEBHOOK:
            return self._stripe_webhook()
        if path.startswith("/api/probe/"):
            fn = PROBES.get(path.removeprefix("/api/probe/"))
            if fn is None:
                return self.send_error(404)
            length = self._body_length()
            if length is None:
                return self._json(400, {"error": "Bad request: Content-Length"})
            if length > MAX_BODY:
                return self._json(413, {"error": "Request too large."})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except (ValueError, TypeError) as e:
                return self._json(400, {"error": f"Bad request: {e}"})
            # Each probe builds a sandbox of its own: only a few at once (security review F05).
            if not _PROBE_SLOTS.acquire(blocking=False):
                return self._json(503, {"error": "Busy running other tests. Try again in a minute."})
            try:
                return self._json(200, fn(body))
            except (ValueError, TypeError) as e:
                return self._json(400, {"error": f"Bad request: {e}"})
            finally:
                _PROBE_SLOTS.release()
        if path in ADMIN_PEOPLE_POSTS and route_on(SESSION, path, VERIFY_ADMIN, set()):
            return self._admin_people(path)
        if path in ("/api/connector/think", "/api/connector/phone"):
            body = self._read_json()
            if body is None:
                return
            if self._query().get("phone") is not None:
                return self._json(403, {"error": "Only the connector's page can do that."})
            if path == "/api/connector/think":
                with SESSION.lock:
                    words, model = connector_demo.words(SESSION), SESSION.llm
                    in_use = SESSION.details_in_use() if model is not None else None
                return self._json(200, connector_demo.think(body.get("text"), body.get("context"), words, model,
                                                            in_use))
            return self._connector_phone(body)
        if path in ("/api/admin", "/api/admin/badges", "/api/admin/banned"):
            length = self._body_length()
            if length is None:
                return self._json(400, {"error": "Bad request: Content-Length"})
            if length > MAX_BODY:
                return self._json(413, {"error": "Request too large."})
            if self._query().get("phone") is not None:
                self.rfile.read(length)
                return self._json(403, {"error": "The admin panel is for the presenter only."})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Bad request."})
            try:
                if path == "/api/admin/banned":
                    return self._json(200, admin_banned_post(body))
                return self._json(200, admin_post(body) if path == "/api/admin" else admin_badges_post(body))
            except DemoError as e:
                return self._json(400, {"error": str(e), **(admin_state() if path == "/api/admin" else {})})
        if path == "/api/badges":
            body = self._read_json()
            if body is None:
                return
            return self._badges(body.get("phone"), body)
        if path == "/api/username/check":
            body = self._read_json()
            if body is None:
                return
            phone = self._query().get("phone")
            if phone is not None and body.get("slot") != phone:
                return self._json(400, {"error": "This page is another phone."})
            with SESSION.lock:
                who = self._browser(SESSION) if SESSION.store is not None else None
                try:
                    return self._json(200, username_check(SESSION, who, body, self._peer()))
                except Refused as e:
                    return self._json(e.code, {"error": str(e)})
        if path.startswith("/api/mail/"):
            name = path.removeprefix("/api/mail/")
            if name not in MAIL_POSTS or not route_on(SESSION, name, VERIFY_MAIL, NO_VERIFY_MAIL):
                return self.send_error(404)
            length = self._body_length()
            if length is None:
                return self._json(400, {"error": "Bad request: Content-Length"})
            if length > MAX_BODY:
                return self._json(413, {"error": "Request too large."})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Bad request."})
            who = None
            if SESSION.store is not None:
                with SESSION.lock:
                    who = self._browser(SESSION)
            try:
                out = mail_post(SESSION, name, body, self._query().get("phone"), who)
            except (DemoError, MailError) as e:
                return self._json(400, {"error": str(e)})
            except Refused as e:
                return self._json(e.code, {"error": str(e)})
            with SESSION.lock:
                SESSION.changes += 1
                SESSION.persist_accounts()
            return self._json(200, out)
        if path.startswith("/api/account/"):
            name = path.removeprefix("/api/account/")
            if name not in ACCOUNT_POSTS:
                return self.send_error(404)
            body = self._read_json()
            if body is None:
                return
            return self._account_post(name, body, self._query().get("phone"))
        if path.startswith("/api/passkey/"):
            name = path.removeprefix("/api/passkey/")
            if name not in PASSKEY_POSTS:
                return self.send_error(404)
            body = self._read_json()
            if body is None:
                return
            return self._passkey_post(name, body, self._query().get("phone"))
        session, shape = SESSION, lambda s: s.state()
        phone = self._query().get("phone")
        if phone is not None:
            # A single-phone page: every answer is that phone alone, as its GET is, never the other phones or the
            # presenter's view; and it acts only for that phone.
            shape = lambda s: {"phones": {phone: s.phone_state(phone)} if phone in s.slots else {}}
        action = ACTIONS.get(path.removeprefix("/api/"))
        if not path.startswith("/api/") or action is None or \
                not route_on(session, path.removeprefix("/api/"), VERIFY_ACTIONS, NO_VERIFY_ACTIONS):
            return self.send_error(404)
        length = self._body_length()
        if length is None:
            return self._json(400, {"error": "Bad request: Content-Length"})
        if length > MAX_BODY:
            return self._json(413, {"error": "Request too large."})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json(400, {"error": "Bad request."})
        body["_peer"] = self._peer()  # the server's own, whatever the request said
        if path.removeprefix("/api/") in PRESENTER_ONLY and phone is not None:
            return self._json(403, {"error": "Only the presenter's page can do that."})
        if session.store is not None:
            return self._kept_post(path.removeprefix("/api/"), action, body, phone)
        if "slot" in body:
            if phone is not None and body["slot"] != phone:
                with session.lock:
                    return self._json(400, {"error": "This page is another phone.", **shape(session)})
            # A, B, or a synthetic person taken over in this session; nothing else.
            with session.lock:
                known = isinstance(body["slot"], str) and body["slot"] in session.slots
                if not known:
                    return self._json(400, {"error": "No such phone.", **shape(session)})
        try:
            if action in UNLOCKED:
                result = action(session, body)  # takes the session lock itself, around the slow agent call
            else:
                with session.lock:
                    result = action(session, body)
            with session.lock:
                session.changes += 1  # something happened: the Matchmaker will look again
        except DemoError as e:
            with session.lock:
                return self._json(400, {"error": str(e), **shape(session)})
        with session.lock:
            out = shape(session)
            if action is ACTIONS["take_over"]:
                out["slot"] = result
            if action is ACTIONS["sms_start"]:
                out["door"] = result  # the sign-up code
            if action is ACTIONS["signup_puzzle"]:
                out["puzzle"] = result  # the sign-up's compute puzzle
            return self._json(200, out)

    # -- the person's own AI (oauth.py) ----------------------------------------------------------------------------

    def _drop_body(self, code: int, obj) -> None:
        length = self._body_length()
        if length and length <= MAX_BODY:
            self.rfile.read(length)
        return self._json(code, obj)

    def do_DELETE(self):
        path = self.path.split("?")[0]
        if self._refuse_host():
            return
        if path in ("/mcp", "/mcp/"):
            self._extra_headers = [("Allow", "POST")]
            return self._json(405, {"error": "Use POST."})
        return self.send_error(405)

    def do_OPTIONS(self):
        """The dev-only preflight (BELONG_MCP_ORIGINS, for the MCP Inspector on this computer); refused otherwise."""
        path = self.path.split("?")[0]
        if self._refuse_host():
            return
        if self._cors_origin(path) is None:
            return self._json(403, {"error": "Not from here."})
        self._extra_headers = [("Access-Control-Allow-Methods", "GET, POST"),
                               ("Access-Control-Allow-Headers", "Authorization, Content-Type, MCP-Protocol-Version, "
                                                                "Mcp-Method, Mcp-Name"),
                               ("Access-Control-Max-Age", "600")]
        return self._send(204, b"", "text/plain; charset=utf-8")

    def _auth_page(self, code: int = 200, request: str = "", error: str = "") -> None:
        page = switches.strip_verify((WEB / "authorize.html").read_text(), SESSION.verify_on)
        page = page.replace("{{request}}", html.escape(request))
        page = page.replace("{{error}}", html.escape(error, quote=False))
        page = page.replace("{{error_hidden}}", "" if error else " hidden")
        self._send(code, page.encode(), "text/html; charset=utf-8")

    def _oauth_get(self, path: str):
        """The discovery documents (per address), Belong's sign-in and consent page, its script, and /mcp's 405."""
        if path == "/authorize.js":
            return self._send(200, (WEB / "authorize.js").read_bytes(), "text/javascript; charset=utf-8")
        if path == "/puzzle.js":
            return self._send(200, (WEB / "puzzle.js").read_bytes(), "text/javascript; charset=utf-8")
        if path == "/puzzle":
            return self._puzzle_page()
        if path in ("/mcp", "/mcp/"):
            self._extra_headers = [("Allow", "POST")]
            return self._json(405, {"error": "Use POST."})
        issuer = self._issuer()
        if path == "/oauth/authorize":
            return self._authorize_get(issuer)
        if issuer is None or SESSION.oauth is None or path == "/.well-known/openid-configuration":
            return self.send_error(404)
        if path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            return self._json(200, oauth.resource_metadata(issuer))
        if path == "/.well-known/oauth-protected-resource/mcp/":
            return self._json(200, oauth.resource_metadata(issuer, trailing=True))
        if path == "/.well-known/oauth-authorization-server":
            return self._json(200, oauth.server_metadata(issuer))
        return self.send_error(404)

    def _authorize_get(self, issuer):
        """GET /oauth/authorize: the AI's request checked (oauth.OAuth.authorize; its client document fetched off the
        session's lock), a flow cookie of its own set, and Belong's page shown. A refusal shows on Belong's page,
        except one a known AI's own address may get back (Warden.exit_ai_redirect first)."""
        from urllib.parse import parse_qs, urlsplit
        if issuer is None:
            return self._auth_page(400, error=NO_HTTPS)
        if SESSION.oauth is None:
            return self._auth_page(503, error=NO_ACCOUNTS)
        query = urlsplit(self.path).query
        try:
            raw = parse_qs(query, keep_blank_values=True, strict_parsing=True) if query else {}
        except ValueError:
            raw = None
        if raw is None or any(len(v) != 1 for v in raw.values()):
            return self._auth_page(400, error=oauth.BAD_REQUEST)
        params = {k: v[0] for k, v in raw.items()}
        try:
            key, cookie = SESSION.oauth.authorize(params, issuer, self._peer())
        except oauth.PageError as e:
            return self._auth_page(400, error=str(e))
        except oauth.RedirectError as e:
            with SESSION.lock:
                url = SESSION.ai_error_redirect(e.url, params.get("redirect_uri"), issuer)
            if url is None:
                return self._auth_page(400, error=oauth.BAD_REQUEST)
            self.send_response(302)
            self.send_header("Location", url)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            return
        secure = self._secure()
        jar = parse_cookies(self.headers.get("Cookie", ""))
        prefix = flow_cookie("", secure)
        held = [n for n in jar if n.startswith(prefix)]
        flags = "; Path=/; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")
        self._extra_cookies = [f"{n}=; Max-Age=0{flags}" for n in held[:max(0, len(held) - oauth.FLOW_COOKIES_MAX + 1)]]
        self._extra_cookies.append(f"{flow_cookie(key, secure)}={cookie}; Max-Age={oauth.PENDING_SECONDS}{flags}")
        return self._auth_page(200, request=key)

    def _flow_post(self, step: str):
        """POST /oauth/flow/<step>: one step of Belong's page (flow_step) for the pending sign-in this browser's flow
        cookie started; Connect also needs Sec-Fetch-Site or Origin to say it came from this page."""
        body = self._read_json()
        if body is None:
            return
        if step not in FLOW_STEPS or not route_on(SESSION, step, VERIFY_FLOW, NO_VERIFY_FLOW):
            return self._json(404, {"error": "No such step."})
        if step == "approve" and not self._same_origin():
            return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        if SESSION.oauth is None:
            return self._json(503, {"error": NO_ACCOUNTS})
        key = body.get("request") if isinstance(body.get("request"), str) else ""
        secure = self._secure()
        cookie = parse_cookies(self.headers.get("Cookie", "")).get(flow_cookie(key, secure)) if key else None
        pending = SESSION.oauth.pending(key, cookie)
        if pending is None:
            return self._json(400, {"error": oauth.EXPIRED})
        if not _flow_allowed(key):
            return self._json(429, {"error": "Too many tries. Wait a minute, then try again."})
        with SESSION.lock:
            who = self._browser(SESSION)
            try:
                out = flow_step(SESSION, who, step, key, cookie, pending, body)
            except passkeys.PasskeyError as e:
                return self._json(400, {"error": str(e)})
            except Refused as e:
                return self._json(e.code, {"error": str(e)})
            except DemoError as e:
                return self._json(400, {"error": str(e)})
            SESSION.changes += 1
            SESSION.persist_accounts()
        if step in ("approve", "deny"):
            flags = "; Path=/; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")
            self._extra_cookies = [f"{flow_cookie(key, secure)}=; Max-Age=0{flags}"]
        return self._json(200, out)

    def _form(self):
        """An OAuth request's form (application/x-www-form-urlencoded, parameters of the type ignored, at most
        OAUTH_BODY_MAX, read strictly): {name: [values]}. OAuthError otherwise."""
        from urllib.parse import parse_qs
        length = self._body_length()
        if length is None or length > OAUTH_BODY_MAX:
            if length and length <= MAX_BODY:
                self.rfile.read(length)
            raise oauth.OAuthError(400, "invalid_request", "too long")
        raw = self.rfile.read(length) if length else b""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/x-www-form-urlencoded":
            raise oauth.OAuthError(400, "invalid_request", "send a form")
        try:
            return parse_qs(raw.decode("utf-8"), keep_blank_values=True, strict_parsing=True) if raw else {}
        except (ValueError, UnicodeDecodeError):
            raise oauth.OAuthError(400, "invalid_request", "not a form")

    def _oauth_json(self, code: int, obj) -> None:
        self._extra_headers = list(getattr(self, "_extra_headers", ())) + [("Pragma", "no-cache")]
        if code == 429:
            self._extra_headers.append(("Retry-After", "60"))
        return self._json(code, obj)

    def _oauth_post(self, path: str):
        """/oauth/register, /oauth/token, /oauth/revoke and /mcp: called by an AI's servers, never reading a cookie."""
        issuer = self._issuer()
        if issuer is None or SESSION.oauth is None:
            return self._drop_body(404, {"error": NO_HTTPS if issuer is None else NO_ACCOUNTS})
        if path in ("/mcp", "/mcp/"):
            return self._mcp_post(issuer)
        if path == "/oauth/register":
            length = self._body_length()
            if length is None or length > OAUTH_BODY_MAX:
                return self._drop_body(400, {"error": "invalid_client_metadata"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                out = SESSION.oauth.register(body, self._peer())
            except ValueError:
                return self._oauth_json(400, {"error": "invalid_client_metadata"})
            except oauth.OAuthError as e:
                return self._oauth_json(e.status, e.body())
            return self._oauth_json(201, out)
        try:
            form = self._form()
            if path == "/oauth/revoke":
                SESSION.oauth.revoke(form)
                return self._oauth_json(200, {})
            return self._oauth_json(200, SESSION.ai_token(form, issuer, self._peer()))
        except oauth.OAuthError as e:
            if path == "/oauth/revoke":
                return self._oauth_json(200, {})
            return self._oauth_json(e.status, e.body())

    def _mcp_post(self, issuer: str):
        """/mcp (mcp.handle): the person's own AI calling Belong's tools (connected.Tools), with a bearer access token
        for this address (else 401 with the challenge that starts sign-in). An Origin, when sent, must be this
        server's own (or the dev-only BELONG_MCP_ORIGINS)."""
        length = self._body_length()
        if length is None or length > MCP_BODY_MAX:
            return self._drop_body(413, {"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32600, "message": "Too large"}})
        raw = self.rfile.read(length) if length else b""
        allowed = tuple(o.strip() for o in os.environ.get("BELONG_MCP_ORIGINS", "").split(",") if o.strip())
        tools = connected.Tools(SESSION, ACTIONS, issuer, tick=_match_if_due)  # a call runs matching, as a check-in does
        status, headers, reply = mcp.handle(
            self.headers, raw, issuer, lambda token: SESSION.oauth.check_access(token, issuer), tools, oauth.SCOPES,
            allowed, audit=SESSION.ai_audit_call if SESSION.ai_audit else None, version=_mcp_version())
        self._extra_headers = list(headers)
        if reply is None:
            return self._send(status, b"", "application/json")
        return self._json(status, reply)

    def _connector_phone(self, body: dict):
        """POST /api/connector/phone {token}: which of this browser's own phones holds the account the /connector page's
        access token stands for (that account's own session in this browser), so the page can show that phone beside
        the chat; {"label": null} for anything else. Never another browser's phone or any account's details."""
        issuer = self._issuer()
        token = body.get("token")
        if issuer is None or SESSION.oauth is None or not isinstance(token, str) or len(token) > 2000:
            return self._json(200, {"label": None})
        grant = SESSION.oauth.check_access(token, issuer)
        if grant is None:
            return self._json(200, {"label": None})
        with SESSION.lock:
            who = self._browser(SESSION)
            label = _flow_label(who, grant["account_id"])
        return self._json(200, {"label": label})

    def _puzzle_page(self):
        """GET /puzzle?t=<ticket>: the person's own browser solves the compute puzzle their AI was given for a new
        listing (puzzle.js). The ticket is the only key; it names no account and buys only that one listing."""
        ticket = self._query().get("t", "")
        found = connected.PUZZLES.issued(ticket)
        page = (WEB / "puzzle.html").read_text()
        page = page.replace("{{ticket}}", html.escape(ticket if found else ""))
        page = page.replace("{{challenge}}", html.escape(found[1] if found else ""))
        page = page.replace("{{expired_hidden}}", "" if not found else " hidden")
        page = page.replace("{{work_hidden}}", " hidden" if not found else "")
        return self._send(200 if found else 404, page.encode(), "text/html; charset=utf-8")

    def _puzzle_solve(self):
        """POST /puzzle/solve {t, challenge, counter}: the person's browser's answer, checked and spent (doors.pow), and
        one credit for that connection's next new listing. Capped per address."""
        body = self._read_json()
        if body is None:
            return
        now, peer = time.monotonic(), self._peer()
        with _flow_lock:
            times = [t for t in _puzzle_counts.get(peer, []) if now - t < 60]
            if len(times) >= PUZZLE_SOLVES_PER_MINUTE:
                return self._json(429, {"error": "Too many tries. Wait a minute, then try again."})
            _puzzle_counts[peer] = times + [now]
        ticket, challenge, counter = body.get("t"), body.get("challenge"), body.get("counter")
        found = connected.PUZZLES.issued(ticket)
        if found is None or found[1] != challenge:
            return self._json(400, {"error": "This check has expired. Ask your AI to try again."})
        with SESSION.lock:
            try:
                SESSION.doors.pow.check(challenge, counter, SESSION.ai_now())
            except DoorError as e:
                return self._json(400, {"error": str(e)})
        connected.PUZZLES.solved(ticket)
        return self._json(200, {"done": True})

    def _badges(self, phone, body) -> None:
        """The badge dashboard (GET with body None, else one action): for one of this browser's own account phones, its
        account Verified and reachable (DemoSession.badge_issuer). Without a phone named, the labels it holds accounts
        for. Never a holder, never another issuer's badge (they read as "No such badge.")."""
        session = SESSION
        with session.lock:
            if session.store is None:
                return self._json(503, {"error": "Badges need kept accounts, which this server doesn't keep."})
            who = self._browser(session)
            if phone is None and body is None:
                return self._json(200, {"phones": sorted(who.account_phones())})
            found = who.resolve(phone)
            if found.kind != "account":
                return self._json(401, {"error": "Sign in on your phone first."})
            try:
                session.badge_issuer(found.account)
            except DemoError as e:
                return self._json(403, {"error": str(e)})
            try:
                if body is None:
                    return self._json(200, session.badge_dashboard(found.account))
                out = session.badge_issue(found.account, body, self._origin())
            except DemoError as e:
                try:
                    current = session.badge_dashboard(found.account)
                except DemoError:
                    current = {}
                return self._json(400, {"error": str(e), **current})
            session.changes += 1
            return self._json(200, out)

    def _read_json(self):
        """The request's JSON object, or None once an error reply went out."""
        length = self._body_length()
        if length is None:
            self._json(400, {"error": "Bad request: Content-Length"})
            return None
        if length > MAX_BODY:
            self._json(413, {"error": "Request too large."})
            return None
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self._json(400, {"error": "Bad request."})
            return None
        return body

    def _account_post(self, name: str, body: dict, phone) -> None:
        """Log out (this browser), log out of every device, and delete the account: each needs that account's session
        in this browser. After a log out, an account nobody can sign back into (no session, passkey or confirmed
        address) is deleted (DemoSession.release), and the reply says so."""
        session = SESSION
        with session.lock:
            who = self._browser(session) if session.store is not None else None
            fail = lambda code, error: self._json(code, {"error": error, **view(session, who, phone)[1]})
            if who is None:
                return fail(400, "This server keeps no accounts.")
            label = body.get("slot")
            if phone is not None and label != phone:
                return fail(400, "This page is another phone.")
            found = who.resolve(label)
            if found.kind != "account":
                return fail(404 if found.kind == "none" else 401,
                            "No such phone." if found.kind == "none" else "Sign in first.")
            if name == "disconnect_ai":
                try:
                    session.disconnect_ai(found.slot, body.get("id"))
                except DemoError as e:
                    return fail(400, str(e))
                session.changes += 1
                session.persist_accounts()
                return self._json(*view(session, who, phone))
            deleted = False
            if name == "delete":
                if body.get("confirm") is not True:
                    return fail(400, "Confirm that you want to delete your account.")
                if session.store.passkeys_of(found.account) and \
                        not session.challenges.confirmed(accounts.token_hash(found.token), found.account):
                    return fail(403, CONFIRM_FIRST)
                session.delete_account(found.slot)
                deleted = True
                sweep_soon(session)  # what Stripe is owed for it, off the lock
            elif name == "logout":
                session.store.end_session(found.token)
                session.challenges.forget(binding=accounts.token_hash(found.token))
            else:
                session.store.end_all(found.account)
                session.challenges.forget(account_id=found.account)
            who.sign_out(label)
            if not deleted:
                deleted = session.release(found.account)
            session.changes += 1
            session.persist_accounts()
            code, out = view(session, who, phone)
            return self._json(code, {**out, "account_deleted": deleted})

    def _passkey_post(self, name: str, body: dict, phone) -> None:
        """The passkey endpoints (PASSKEY_POSTS), each for one of this browser's phones, with the session's lock held
        throughout (passkey_action). Without the cryptography package every one answers 503."""
        session = SESSION
        with session.lock:
            who = self._browser(session) if session.store is not None else None
            fail = lambda code, error: self._json(code, {"error": error, **view(session, who, phone)[1]})
            if who is None:
                return fail(400, "This server keeps no accounts.")
            label = body.get("slot")
            if phone is not None and label != phone:
                return fail(400, "This page is another phone.")
            found = who.resolve(label)
            if found.kind == "none":
                return fail(404, "No such phone.")
            if not passkeys.available():
                return fail(503, PASSKEYS_OFF)
            try:
                extra = passkey_action(session, who, found, name, body)
            except passkeys.PasskeyError as e:
                return fail(400, str(e))
            except Refused as e:
                return fail(e.code, str(e))
            session.changes += 1
            session.persist_accounts()
            code, out = view(session, who, phone)
            return self._json(code, {**out, **extra})

    def _kept_post(self, name: str, action, body: dict, phone) -> None:
        """An action with kept accounts. Every phone it names goes through resolve_phone for this browser: an
        account's only with its session, a simulated person only for the browser that took them over, and a phone
        with no account here (A or B) may only open one; a sign-up signs this browser in. The presenter's actions see
        only this browser's phones: attack uses only its own listings, a take-over is held by this browser alone, and
        reset also logs it out of A and B. Every reply is shaped by view()."""
        session = SESSION
        result = None
        if session.payments is not None and (name in PAY_ACTIONS or name == "verify"):
            with session.lock:
                found = self._browser(session).resolve(body.get("slot"))
            if name != "verify" or found.kind == "anonymous":
                return self._pay_post(name, body, phone)
        with session.lock:
            who = self._browser(session)
            fail = lambda code, error: self._json(code, {"error": error, **view(session, who, phone)[1]})
            if phone is not None and "slot" in body and body["slot"] != phone:
                return fail(400, "This page is another phone.")
            if name in PRESENTER:
                try:
                    result = self._presenter(name, body, who)
                except DemoError as e:
                    return fail(400, str(e))
                return self._reply(session, who, phone, name, result)
            found = who.resolve(body.get("slot"))
            if found.kind == "none":
                return fail(404, "No such phone.")
            if name in USERNAME_ACTIONS and body.get("username") is not None and found.kind in ("anonymous", "account"):
                browser = ("s:" + accounts.token_hash(found.token)) if found.kind == "account" else \
                    "p:" + hashlib.sha256(who.pre().encode()).hexdigest()
                if not CHECKS.allow(who.peer, browser):
                    return fail(429, usernames.Checks.REFUSED)
            if found.kind == "anonymous":
                if name not in ANONYMOUS:
                    return fail(401, "Sign in first.")
                try:
                    result = self._anonymous(name, body, who, found.label)
                except DemoError as e:
                    return fail(400, str(e))
                return self._reply(session, who, phone, name, result)
            if name == "hand_back":
                if found.kind != "simulated":
                    return fail(400, "Only a synthetic person who was taken over can be handed back.")
                who.take_cookie(found.slot)
            body["slot"] = found.slot
        try:
            if action in UNLOCKED:
                result = action(session, body)  # takes the session lock itself, around the slow agent call
            else:
                with session.lock:
                    result = action(session, body)
        except DemoError as e:
            with session.lock:
                return fail(400, str(e))
        with session.lock:
            return self._reply(session, who, phone, name, result)

    # -- Stripe (payments.py): the phone's actions, the return check and the webhook --------------------------------

    def _pay_origin(self):
        """Where Stripe sends the browser back: the scheme, the allowed name this request is for (never the raw Host
        header) and the port the browser used (left out when it is the scheme's default). None if there is none."""
        found = _HOST.fullmatch(self.headers.get("Host", "").strip())
        name = self._host()
        if found is None or name is None:
            return None
        https = self._https()
        port = found.group(2)
        if port is not None and not (port.isdigit() and 1 <= int(port) <= 65535):
            return None
        if port is not None and int(port) == (443 if https else 80):
            port = None
        return ("https://" if https else "http://") + name + (f":{int(port)}" if port else "")

    def _pay_post(self, name: str, body: dict, phone) -> None:
        """get_verified, subscribe, end_plan, a new account's verify, pay_return and pay_gender with Stripe on. The
        browser's phones are resolved with the lock held; Stripe is called off it; only the apply (inside payments.py)
        and opening a new account take it again. The reply is the phone's view plus "payment": where the phone goes
        next (a Stripe address only, checked here too), or what happened."""
        session, pay = SESSION, SESSION.payments
        with session.lock:
            who = self._browser(session)
            fail = lambda code, error: self._json(code, {"error": error, **view(session, who, phone)[1]})
            label = body.get("slot")
            if phone is not None and label != phone:
                return fail(400, "This page is another phone.")
            found = who.resolve(label)
            if found.kind == "none":
                return fail(404, "No such phone.")
            if found.kind == "simulated":
                return fail(400, "A simulated person's plan can't change.")
            origin = self._pay_origin()
            if origin is None:
                return fail(400, payments.NOTHING)
            back = f"/demo?phone={label}" if phone is not None and accounts.LABEL.fullmatch(str(label)) else "/"
            mine = {p.account for p in who.account_phones().values()}
            token = who.jar.get(cookie_name("signup", who.secure))
            typed = None
            if name == "verify":
                try:
                    who.may_open_account()
                    first, band, gender = session._stated(body.get("name"), body.get("age"), body.get("gender"))
                    username = session._username_ok(body.get("username"))
                    email = (body.get("email") or "").strip() or None
                    if email and not mail_address(email):
                        raise DemoError("That doesn't look like an email address.")
                    if not isinstance(body.get("pay_ref"), str):
                        who.may_start_signup()
                except DemoError as e:
                    return fail(400, str(e))
                typed = {"name": first, "age_band": band, "gender": gender, "username": username, "email": email}
                if not (isinstance(token, str) and len(token) >= 20):
                    token = secrets.token_urlsafe(32)
                    who._cookie(cookie_name("signup", who.secure), token, SIGNUP_SECONDS)
            elif name in ("get_verified", "subscribe", "end_plan") and found.kind != "account":
                return fail(401, "Sign in first.")
        try:
            if name == "verify" and isinstance(body.get("pay_ref"), str):
                # Its typed facts again (after a restart lost them, or while its ID check was still processing): its own
                # identity row checked with Stripe first, then opened below once verified.
                reply = pay.confirm(body["pay_ref"], (), origin, back, token=token)
            elif name == "verify":
                reply = pay.start_signup(token, typed, origin, back)
            elif name == "get_verified":
                reply = pay.start_verification(found.account, origin, back)
            elif name == "subscribe":
                reply = pay.start_monthly(found.account, origin, back)
            elif name == "end_plan":
                reply = pay.end_monthly(found.account)
            elif name == "pay_gender" and found.kind == "account":
                reply = pay.set_gender(found.account, body.get("gender"))
            elif name == "pay_gender":
                reply = {"signup": True}
            elif body.get("ref") is None and found.kind == "account":
                reply = pay.confirm_pending(found.account)
            else:
                reply = pay.confirm(body.get("ref"), mine, origin, back, token=token, cancel=body.get("cancel") is True)
        except payments.PayError as e:
            with session.lock:
                return fail(400, str(e))
        except stripe_api.SandboxOnly:
            with session.lock:
                return fail(503, payments.UNREACHABLE)
        with session.lock:
            if reply.get("signup"):
                ref = body.get("pay_ref") if name == "verify" else body.get("ref")
                try:
                    reply = self._open_signup(who, label, ref, token, typed, body.get("gender")
                                              if name == "pay_gender" else None)
                except DemoError as e:
                    return fail(400, str(e))
            session.changes += 1
            session.persist_accounts()
            code, out = view(session, who, phone)
            if isinstance(reply.get("redirect"), str) and not stripe_api.stripe_url(
                    reply["redirect"], stripe_api.CHECKOUT_HOSTS + stripe_api.VERIFY_HOSTS):
                reply = {k: v for k, v in reply.items() if k != "redirect"}
            out["payment"] = {k: v for k, v in reply.items() if k in ("redirect", "pending", "needs", "done", "error",
                                                                      "retry", "signup_form")}
            return self._json(code, out)

    def _open_signup(self, who: Browser, label, ref, token, typed, chosen) -> dict:
        """A new account through Stripe's ID check, opened only here, from the browser that started it (lock held):
        its verified row's derived facts, the facts it typed (held in memory, or typed again after a restart), and its
        gender: the document's, or the one it chose (kept as stated). Signs this browser in under the label."""
        session, pay = SESSION, SESSION.payments
        row = pay.signup_ready(ref, token)
        if row is None:
            raise DemoError(payments.NOTHING)
        facts = typed or pay.pending_facts(row, token)
        if facts is None:
            return {"signup_form": True}
        gender, stated = row["gender"], False
        if gender is None:
            if chosen is None:
                if typed is not None:  # typed again: held (in memory, for this browser) until the gender is chosen
                    pay.pending.hold(row["covers"], payments.browser_hash(token), typed)
                return {"needs": "gender"}
            gender, stated = chosen, True
        if who.resolve(label).kind != "anonymous":
            raise DemoError("This phone already has an account.")
        who.may_open_account()
        slot = session.new_slot_id()
        session.slots[slot] = _Slot(slot)
        try:
            account_id = session.open_signup(slot, facts, row, gender, stated)
            if not pay.signup_opened(row, account_id):
                session.delete_account(slot)
                raise DemoError(payments.NOTHING)
        except (DemoError, MailError) as e:
            if slot in session.account_of:
                session.delete_account(slot)
            raise DemoError(str(e))
        finally:
            if slot not in session.account_of:
                session.slots.pop(slot, None)
        who.signed_up(slot, label=label)
        return {"done": "verified"}

    def _stripe_webhook(self) -> None:
        """POST /api/stripe/webhook: 404 unless Stripe runs with a webhook secret; refused with any Belong cookie (Stripe
        sends none); JSON only, at most MAX_BODY; then payments.Payments.handle_event (signature, fetch to confirm,
        apply once), off the session's lock."""
        pay = SESSION.payments
        length = self._body_length()

        def drop():
            if length and length <= MAX_BODY:
                self.rfile.read(length)
        if pay is None or not pay.stripe.webhooks:
            drop()
            return self.send_error(404)
        if any(n.startswith(("belong", "__Host-belong")) for n in parse_cookies(self.headers.get("Cookie", ""))):
            drop()
            return self._json(403, {"error": "Refused."})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            drop()
            return self._json(415, {"error": "JSON only."})
        if length is None:
            return self._json(400, {"error": "Bad request: Content-Length"})
        if length > MAX_BODY:
            return self._json(413, {"error": "Request too large."})
        code = pay.handle_event(self.rfile.read(length), self.headers.get("Stripe-Signature"))
        return self._json(code, {"received": code == 200})

    def _reply(self, session: DemoSession, who: Browser, phone, name: str, result) -> None:
        session.changes += 1  # something happened: the Matchmaker will look again
        session.persist_accounts()
        code, out = view(session, who, phone)
        if name == "take_over":
            out["slot"] = result
        if name == "sms_start":
            out["door"] = result  # the sign-up code
        if name == "signup_puzzle":
            out["puzzle"] = result  # the sign-up's compute puzzle
        return self._json(code, out)

    def _presenter(self, name: str, body: dict, who: Browser):
        """reset, match, attack, take_over and badge_batch, with kept accounts (lock held)."""
        session = SESSION
        if name == "match":
            return session.run_matchmaker()
        if name == "attack":
            return session.attack(set(who.visible()))
        if name == "badge_batch":
            return session.badge_batches(force=True)
        if name == "take_over":
            pid = body.get("persona_id") if isinstance(body.get("persona_id"), str) else ""
            mine = who.jar.get(cookie_name("take", who.secure, pid)) if accounts.TAKE_OVER_ID.fullmatch(pid) else None
            token = mine if mine is not None and session.holds_take_over(pid, mine) else secrets.token_urlsafe(32)
            slot = session.take_over(pid, hashlib.sha256(token.encode()).hexdigest())
            if token is not mine:
                who.take_cookie(slot, token)
            return slot
        # reset: this browser's A and B are signed out too, so it starts again on two title screens; an account
        # nobody can sign back into then is deleted (DemoSession.release).
        held = []
        for label in accounts.APP_LABELS:
            found = who.resolve(label)
            if found.kind == "account":
                session.store.end_session(found.token)
                held.append(found.account)
            who.sign_out(label)
        session.reset()
        for account in held:
            session.release(account)
        who._resolved.clear()
        return None

    def _anonymous(self, name: str, body: dict, who: Browser, label: str):
        """A phone with no account in this browser: open one (lock held). The steps run on a slot of their own,
        dropped unless an account was opened on it; a sign-up signs this browser in under the label."""
        session = SESSION
        if name in OPENS:
            who.may_open_account()
        asker = "pre:" + hashlib.sha256(who.pre().encode()).hexdigest()[:32]
        slot = session.new_slot_id()
        session.slots[slot] = _Slot(slot)
        try:
            if name == "sign_up":
                session.sign_up(slot, body.get("door"), body.get("name"), body.get("age"), body.get("gender"),
                                body.get("proof"), body.get("email"), asker=asker, username=body.get("username"))
            elif name == "verify":
                session.verify(slot, body.get("name"), body.get("age"), body.get("gender"), body.get("email"),
                               body.get("username"))
            elif name == "signup_puzzle":
                return session.signup_puzzle()
            else:
                return session.sms_start(slot, body.get("number"), asker=asker)
        except (DemoError, MailError) as e:
            if slot in session.account_of:
                session.delete_account(slot)  # opened, then its email refused: nothing is kept
            raise DemoError(str(e))
        finally:
            if slot not in session.account_of:
                session.slots.pop(slot, None)
        who.signed_up(slot, label=label)
        return None

    def log_message(self, *args):
        pass


class _IPv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


MATCH_EVERY = 6  # at most this often (seconds) when something has changed
IDLE_EVERY = 60  # and once a minute anyway, for what only time changes (a daily limit opening up again)
_last_match: dict = {}  # id(session) -> {"at": when it last ran, "seen": what it had seen, "more": it sent something}


def _activity(session: DemoSession) -> tuple:
    return session.board.changes, session.changes


def _match_if_due(session: DemoSession) -> None:
    """The demo's Matchmaker runs on its own, like the real service would, so nobody has to press a
    button. It runs when an open page checks in (they poll every few seconds) or a person's own AI calls
    a tool (connected.Tools' tick), so nothing runs while nobody is looking; and it only runs when something changed (a listing, an answer, a decision) or
    its last run sent something, plus once a minute anyway. Call with the session's lock held."""
    session.badge_batches()  # the badge batches, when due by real time (every 15 minutes; the daily update)
    now, last = time.monotonic(), _last_match.get(id(session))
    if last is not None:
        changed = last["more"] or _activity(session) != last["seen"]
        if not (changed and now - last["at"] >= MATCH_EVERY) and now - last["at"] < IDLE_EVERY:
            return
    try:
        more = session.run_matchmaker(quiet=True)
    except DemoError:
        more = False  # no demo listings yet
    _last_match[id(session)] = {"at": now, "seen": _activity(session), "more": more}
    if session.store is not None:
        session.persist_accounts()  # what an agent's turn changed off the lock (a setting, say)
        if now - _last_purge.get(id(session), now - PURGE_EVERY) >= PURGE_EVERY:
            _last_purge[id(session)] = now
            session.purge_accounts()  # expired sessions, and accounts nobody can sign back into
        if session.payments is not None and now - _last_sweep.get(id(session), now - SWEEP_EVERY) >= SWEEP_EVERY:
            _last_sweep[id(session)] = now
            sweep_soon(session)  # Stripe work owed (redactions, cancellations), off the lock


PURGE_EVERY = 24 * 3600  # seconds
_last_purge: dict = {}
SWEEP_EVERY = 3600  # seconds: payments.Payments.sweep, at most this often on the check-ins' timer
_last_sweep: dict = {}


def sweep_soon(session: DemoSession) -> None:
    """The Stripe sweep (redactions asked for and checked, subscriptions canceled and customers deleted for deleted
    accounts, stale Checkouts expired) on a thread of its own, never with the session's lock held."""
    pay = session.payments
    if pay is None:
        return

    def run():
        try:
            pay.sweep()
        except Exception as e:  # tried again on the next sweep; never a key or a body in the words
            print(f"The Stripe sweep will try again: {type(e).__name__}", file=sys.stderr, flush=True)
    threading.Thread(target=run, daemon=True).start()


def setup_stripe(session: DemoSession, environ=None, http=None) -> None:
    """Stripe in its sandbox, when the server has STRIPE_SECRET_KEY (serve() alone calls this; tests pass http=, a
    stub): the key's shape checked, then GET /v1/balance must say livemode false, before the server listens. A live or
    malformed key, or a live answer, stops it with exit code 78; so does Stripe being unreachable (never half set up).
    Says which, never a key. Without a key, or without kept accounts, the ID check and payments stay simulated."""
    environ = os.environ if environ is None else environ
    try:
        client = stripe_api.from_env(environ, **({"http": http} if http is not None else {}))
    except stripe_api.SandboxOnly as e:
        print(str(e), file=sys.stderr, flush=True)
        raise SystemExit(78)
    if client is None:
        print("Stripe: off (no STRIPE_SECRET_KEY): the ID check and payments are simulated", flush=True)
        return
    if session.store is None:
        print("Stripe: off (accounts aren't kept): the ID check and payments are simulated", flush=True)
        return
    try:
        client.confirm_sandbox()
    except stripe_api.SandboxOnly:
        print(stripe_api.LIVE_REFUSED, file=sys.stderr, flush=True)
        raise SystemExit(78)
    except stripe_api.StripeError:
        print("Stripe can't be reached, so the server didn't start. Try again, or start without STRIPE_SECRET_KEY.",
              file=sys.stderr, flush=True)
        raise SystemExit(78)
    with session.lock:
        session.payments = payments.Payments(client, session.store, session)
        session.stripe_hosts = allowed_hosts
    print("Stripe: sandbox, webhooks " + ("on" if client.webhooks else "off (no STRIPE_WEBHOOK_SECRET)"), flush=True)
    sweep_soon(session)


def open_accounts(session: DemoSession, environ=None, out: Path = None) -> AccountStore:
    """The kept accounts' database, opened by serve() alone (importing this module opens nothing; tests pass a store of
    their own): BELONG_DB, else out/belong.db, with the account key from BELONG_ACCOUNT_KEY (the hosted server's comes
    from a root-only environment file), else out/account.key for a local server. The hosted demo
    (BELONG_REQUIRE_PASSWORD) refuses to start without BELONG_ACCOUNT_KEY, and any server with a key that doesn't
    match the database stops with exit code 78 (the service file doesn't restart it then). Says which database it
    opened. Each server has its own database, never shared: a local one keeps test accounts only."""
    environ = os.environ if environ is None else environ
    out = ROOT / "out" if out is None else Path(out)
    if environ.get("BELONG_REQUIRE_PASSWORD") and not environ.get("BELONG_ACCOUNT_KEY"):
        print("BELONG_ACCOUNT_KEY isn't set. The hosted demo keeps its account key apart from the database (README, "
              "\"Run it online\").", file=sys.stderr, flush=True)
        raise SystemExit(78)
    try:
        key = accounts.load_account_key(environ, out / "account.key")
    except StoreError as e:
        print(str(e), file=sys.stderr, flush=True)
        raise SystemExit(78)
    path = Path(environ.get("BELONG_DB") or out / "belong.db").resolve()
    store = AccountStore(path)
    try:
        with session.lock:
            session.attach_store(store, key)
    except KeyMismatch:
        store.close()
        print("The account key doesn't match this database: restore the key, or delete the database to start fresh.",
              file=sys.stderr, flush=True)
        raise SystemExit(78)
    # The person's own AIs: their client documents fetched under cimd.py's rules (the server's one outbound fetch), and
    # connections made at a name this server no longer answers to stop counting.
    session.oauth.fetch = cimd.Fetcher()
    session.hosts = allowed_hosts
    print(f"Accounts: {path} ({store.count()} accounts)", flush=True)
    if environ.get("BELONG_REQUIRE_PASSWORD") and out.resolve() in path.parents:
        print("Warning: the accounts' database is under out/, which a deploy may delete. Set BELONG_DB.", flush=True)
    return store


def serve(port: int = 8000, host: str = "127.0.0.1") -> None:
    """Listen on loopback only (IPv4 and IPv6) unless a host is given (the hosted container)."""
    global _admin_path, _bound_host
    os.umask(0o077)  # every file the server makes is its own user's alone, the accounts' database first
    _bound_host = host
    places._data()  # read the world city list now, not inside the first listing's admission
    _admin_path = ADMIN_FILE  # the admin panel's numbers, kept between restarts
    with SESSION.lock:
        load_admin(SESSION, _admin_path)
    open_accounts(SESSION)
    setup_stripe(SESSION)
    attest.measurements()  # and hash the published files once
    httpd = ThreadingHTTPServer((host, port), _Handler)
    if host == "127.0.0.1":
        try:
            httpd6 = _IPv6Server(("::1", port), _Handler)
            threading.Thread(target=httpd6.serve_forever, daemon=True).start()
        except OSError:
            pass  # no IPv6 loopback on this machine
    where = f"http://localhost:{port}" if host == "127.0.0.1" else f"{host}:{port}"
    lock = "   password required" if os.environ.get("BELONG_PASSWORD") else ""
    print(f"Demo at {where}   inspector at {where}/inspector{lock}   (Ctrl+C to stop)", flush=True)
    off = admin_people.why_off() if SESSION.store is not None else "accounts aren't kept"
    print("Belong staff's person tools: " + (f"off ({off})" if off else "on, behind BELONG_ADMIN_PASSWORD"),
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
