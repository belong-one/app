"""Web server. By default loopback only (127.0.0.1 and ::1), never on a network interface.

Two parts, on two sessions that share no store, key, board, Matchmaker or sign-in state (TRUST.md #127, #128):

The account site (app.belong.one; route_kind "product", on APP, DemoSession(real=True): real accounts only, no
synthetic people, matched by the Matchmaker AI through the same Warden checks as the demo, each person's own agent
OpenAI's model or the rules). Open without the demo's password; each part has its own
sign-in. On the hosted server it answers on every allowed name but BELONG_DEMO_HOSTS.
  /                         the web app (belong/web/app.html, /app.js) for a signed-in account, else 303 to the
                            website's sign-in page (site_origin() + "/signin.html")
  /chat/<id>                one of the signed-in account's own chats (a connection on its own phone) in a window of its
                            own: the web app's page showing only that chat; signed out, 303 to the sign-in page; any
                            other id, an unknown route's answer
  /account, /pay/return     303 to the website's account page (site/account.html), keeping only a Stripe return's ref
  /badges, /me/badges       the badge dashboard (belong/web/badges.html, /badges.js) for the signed-in account's own
                            badges, for an account that may issue (DemoSession.badge_issuer; Warden.exit_badge_counts)
  /auth/whoami, /auth/puzzle, /auth/signin, /auth/signup, /auth/username, /auth/pending, /auth/sms_start (texts on
  only), /auth/passkey/options, /auth/passkey/finish
                            signing up and in (signin.py: email and password, a puzzle, the limits, one answer),
                            called by the website's Sign in page with fetch: its exact origin only (CORS with
                            credentials, refusals too) or the app's own (signin.account_origin_ok)
  /auth/google/start, /auth/google/callback
                            Continue with Google (google_signin.py; only with GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)
  /me/state, POST /me/...   the account page's data (account_page, Warden.exit_account_page) and its changes: password,
                            name, username, logout, logout_all, delete, disconnect_ai, passkey/..., plan/..., badge/...;
                            the app's own origin, and the website's exact origin (site_me: CORS with credentials)
  /staff, /staff/api/...    Belong staff's page and person tools, for staff accounts alone (TRUST.md #126); anyone else
                            gets an unknown route's answer
  /oauth/..., /mcp, /.well-known/oauth-..., /puzzle   the person's own AI (below)
  /api/stripe/webhook       Stripe's webhook (its own signature)
  The session is the cookie __Host-belong_id (belong_id on http loopback): HttpOnly, Path=/, SameSite=Lax, no Domain.

The demo (not the product; route_kind "demo", on SESSION, with its synthetic people), behind BELONG_PASSWORD, and on
the hosted server only on the names in BELONG_DEMO_HOSTS (with BELONG_HOSTS set and none named, the demo is off):
  /demo                     two-person demo (belong/web/demo.html)
  /demo/login               the demo's password
  /demo/welcome             landing page (belong/web/landing.html)
  /demo/trust               trust page (belong/web/trust.html)
  /demo/inspector           batch-run inspector (belong/web/index.html + out/run.json); "Take over" gives a
                            synthetic person a phone in the live demo (/demo?phone=<their id>)
  /demo/admin               the demo's numbers and badges (belong/web/admin.html), presenter only
  /demo/badges              the badge dashboard (belong/web/badges.html) for a demo phone's own badges
  /demo/channel             the demo's inboxes for the message channel (belong/web/channel.html), only while it is on
  /api/...                  demo actions (all but Stripe's webhook); each POST returns the full demo state, or, with
                            ?phone=<slot> (a single-phone page), that phone's state alone (sms_start adds "door": the
                            sign-up code; signup_puzzle, "puzzle": the sign-up's compute puzzle). While text messages
                            and the ID check are off (switches.py, the default), the actions only they need (sms_start,
                            verify, get_verified, pay_gender) answer 404 as unknown ones do, and signup_puzzle only
                            then. A "slot" must be a phone that exists: A, B, someone taken over, or someone who signed
                            up through the message channel (C1, C2, ...)
  The demo's old page paths (/welcome, /trust, /inspector, /admin, /login, ...) answer 308 to their /demo path.
  The connector demo (/connector, /chat, /api/connector/...) is off: the account site's OAuth now opens real accounts.

Kept accounts (belong/accounts.py, SPEC §2 "Signing in"): serve() alone opens the accounts' database (open_accounts:
BELONG_DB, else out/belong.db; the key from BELONG_ACCOUNT_KEY, else out/account.key) and says which. Then a "slot" in
a request or ?phone= is the browser's own label (A, B, c1, c2, ..., or a simulated person it took over), read with its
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

The message channel (belong/channel.py, SPEC §6.3), simulated: each address has an inbox in memory, and nothing is
sent. Off unless BELONG_CHANNEL=on (switches.channel_on): while off, every route below, the page
/demo/channel and the phone actions channel_address, channel_confirm and channel_settings answer 404 as unknown ones do.
  GET  /api/channel?address=<a>         that address's own inbox (or ?phone=<slot>: the inbox of the address that
                                        phone has confirmed, and nothing before it's confirmed)
  POST /api/channel/send                {from, to, subject, body, auth: "pass"|"forged"}: a message arriving at Belong
                                        (with ?phone=, only as that phone's confirmed address)
  POST /api/channel/sms                 {token, number}: the sign-up link's code by text message (simulated: the
                                        answer is {code, note}, and no text message is sent)
  POST /api/channel/signup              {token, name, birthday, gender}: the sign-up link's page, through the ID check; or
                                        with {number, code}, an unverified account through the text message door;
                                        while text messages are off, with {proof: {challenge, counter}} from
  POST /api/channel/puzzle              {token}: the sign-up link's compute puzzle (only while they are off; then
                                        /api/channel/sms answers 404)
  Each answers {"address", "slot", "messages", ...}. A phone's own address, the code that confirms it and its choices
  go through /api/channel_address, /api/channel_confirm and /api/channel_settings, like any phone action.

The admin panel (presenter only: never from a single-phone page, ?phone=). That is all "presenter only" means: the
demo's password is the one credential, and a single-phone link is a view, not a permission, so whoever has the
password can open the panel (TRUST.md, limit 34):
  GET  /api/admin                       every number with its range, and counts of accounts by door, by plan and
                                        verified or not, over the demo's phones and the kept accounts
                                        (admin_state)
  POST /api/admin                       {numbers: {name: whole number}}: all checked (plans.validated) or none changed;
                                        each change a receipt in the log, and kept in out/admin.json (git-ignored) by
                                        the running server only
  GET  /api/admin/badges                private badges: counts only, floored; public badges: names, states and
                                        floored interest, never who asked (admin_badges)
  POST /api/admin/badges                {find: number} or {revoke: number, confirm: true}: Belong removes a whole badge
                                        at once (admin_badges_post); holders keep their accounts. {public: approve |
                                        refuse | remove | clear, ref, ...}: Belong's review of a public badge by hand

Belong staff's person tools (admin_people.py; TRUST.md #103 to #105, #126): on the account site (above), each a
POST with a JSON body from the app's own pages, for a fresh staff session: /staff/api/people/search {q},
/staff/api/people/open {username}, /staff/api/people/verify and unverify {username, confirm: true} (texts on only),
/staff/api/people/limit {username, tokens}, and /staff/api/numbers, /staff/api/badges, /staff/api/banned (the admin
panel's numbers, badges and words, for real accounts). Each a receipt with no content; capped per staff account and
per day.

The badge dashboard (SPEC §2, "Badges"; kept accounts only, else 503), each for one of this browser's own account
phones (?phone=<label> or {phone}), through accounts.resolve_phone (401 without its session); the account must be
Verified and reachable by a passkey, a password, Google or a confirmed channel address (403 with what to do):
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
  POST /me/disconnect_ai                {id}: the account page's Connected AIs (the account's own session)
  The sign-in page also takes signin (email and password, with signin_puzzle), google, and sign_up with email and
  password (or a pending Google sign-in): the same as the website's (auth_signin, auth_signup), on the account site.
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

import base64
import collections
import hashlib
import hmac
import html
import io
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

from . import (accounts, admin_people, attest, banned, cimd, connected, connector_demo, google_signin, mcp, oauth,
               passkeys, payments, places, plans, probe, signin, stripe_api, switches, tour_agent, usage, usernames)
from . import badges as badges_module
from .accounts import AccountStore, KeyMismatch, Limits, StoreError, cookie_name, parse_cookies, resolve_phone
from .agent_openai import OpenAIAgent
from .demo import DemoError, DemoSession, _Slot
from .doors import DoorError
from .channel import TEST_ONLY, TOKEN_DAYS, ChannelError, address as channel_address, simulated_auth, test_address

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "belong" / "web"
_HTML, _JS = "text/html; charset=utf-8", "text/javascript; charset=utf-8"
# The demo (not the product, never public): its pages under /demo, behind the demo's password, on the demo's own host
# when BELONG_DEMO_HOSTS names one (demo_here), on DemoSession SESSION with its synthetic people. Its actions keep their
# /api/... paths (all but Stripe's webhook are the demo's).
DEMO_FILES = {
    "/demo": (WEB / "demo.html", _HTML),
    "/demo/welcome": (WEB / "landing.html", _HTML),
    "/demo/trust": (WEB / "trust.html", _HTML),
    "/demo/trust/TRUST.md": (ROOT / "TRUST.md", "text/plain; charset=utf-8"),
    "/demo/inspector": (WEB / "index.html", _HTML),
    "/demo/channel": (WEB / "channel.html", _HTML),
    "/demo/admin": (WEB / "admin.html", _HTML),
    "/demo/admin.js": (WEB / "admin.js", _JS),
    "/demo/badges": (WEB / "badges.html", _HTML),
    "/demo/badges.js": (WEB / "badges.js", _JS),
    "/demo/nav.js": (WEB / "nav.js", _JS),
    "/demo/run.json": (ROOT / "out" / "run.json", "application/json"),
}
# The product (app.belong.one): the account page and its scripts, Belong staff's page, the sign-in page for a person's
# own AI and the puzzle page, on APP, real accounts only. Open without the demo's password: each has its own sign-in.
PRODUCT_FILES = {
    "/badges.js": (WEB / "badges.js", _JS),
    "/staff": (WEB / "admin.html", _HTML),
    "/staff.js": (WEB / "admin.js", _JS),
    "/authorize.js": (WEB / "authorize.js", _JS),
    "/apple-touch-icon.png": (WEB / "apple-touch-icon.png", "image/png"),
    "/app.js": (WEB / "app.js", _JS),
    "/app.css": (WEB / "app.css", "text/css; charset=utf-8"),
    "/talk.js": (WEB / "talk.js", _JS),
}
FILES = {**DEMO_FILES, **PRODUCT_FILES}
# The web app's tour (belong/web/tour/): a fixed list, never a path from the URL. Its sample data and the narration's
# audio are content only: no product Python reads them, and the tour sends nothing (TRUST.md #135).
TOUR_VOICE = ("0", "1a", "1b", "2a", "2b", "2c", "2d", "3a", "3b", "3c", "3d", "4", "4b", "5a", "5b", "6a", "6b", "7")
TOUR_FILES = {"/tour/tour.json": (WEB / "tour" / "tour.json", "application/json"),
              "/tour/tour.js": (WEB / "tour" / "tour.js", _JS),
              **{f"/tour/voice/{n}.mp3": (WEB / "tour" / "voice" / f"{n}.mp3", "audio/mpeg") for n in TOUR_VOICE}}
# The demo's old page paths: a permanent redirect to their /demo path (behind the password), where the demo is served.
OLD_DEMO_PATHS = {"/welcome", "/trust", "/trust/TRUST.md", "/inspector", "/admin", "/admin.js", "/nav.js",
                  "/run.json", "/login"}
# The connector demo is off: it played an AI connecting through OAuth, and the product's OAuth now makes real accounts,
# so it is never pointed at it (TRUST.md #127). Its paths answer as unknown ones.
CONNECTOR_OFF = {"/connector", "/chat", "/connector/callback", "/demo/connector", "/demo/chat", "/demo/connector/callback",
                 "/api/connector/think", "/api/connector/phone"}
MAX_BODY = 64 * 1024
# How many sandbox probes (/api/probe/...) may run at once; more are told to try again (security review F05).
PROBE_SLOTS = 2
_PROBE_SLOTS = threading.BoundedSemaphore(PROBE_SLOTS)

# How many synthetic people the demo starts with (BELONG_PEOPLE; tests use DemoSession's own 300).
PEOPLE = int(os.environ.get("BELONG_PEOPLE", "5000"))
SESSION = DemoSession(people=PEOPLE, badge_reviewer="auto", proof_checker="auto")
# Real people's accounts (the account site, OAuth and /mcp for a person's own AI, Stripe): a session of their own with no
# synthetic people, only seated accounts' listings on its board, matched by the Matchmaker AI through the same Warden
# checks as the demo (nothing is matched without it), and OpenAI's model as each person's own agent when
# OPENAI_API_KEY is set (DemoSession(real=True); TRUST.md #127, #128, #132). Belong's proof check of
# badge applications is opt-in here as everywhere (BELONG_PROOF_CHECK=ai with OPENAI_API_KEY; TRUST.md #145): a key alone
# never sends a real person's proof anywhere. It shares no store, key, board, Matchmaker or sign-in state with the demo.
APP = DemoSession(people=0, agent="auto", real=True, badge_reviewer="auto", proof_checker="auto")

# action -> function(session, body)
ACTIONS = {
    "reset": lambda s, b: s.reset(),
    "verify": lambda s, b: s.verify(b.get("slot"), b.get("name"), b.get("birthday"), b.get("gender"),
                                    b.get("channel_address"), b.get("username")),
    # The door (doors.py): a sign-up code by text message (simulated: the reply carries the code), an unverified
    # account through it, and the ID check that makes an account verified (simulated payment, or included with Monthly).
    "sms_start": lambda s, b: s.sms_start(b.get("slot"), b.get("number")),
    # While text messages are off (switches.py): a compute puzzle for a new account, solved by the page and sent with
    # sign_up's "proof_of_work".
    "signup_puzzle": lambda s, b: s.signup_puzzle(b.get("slot")),
    "sign_up": lambda s, b: s.sign_up(b.get("slot"), b.get("door"), b.get("name"), b.get("birthday"), b.get("gender"),
                                      b.get("proof"), b.get("channel_address"), username=b.get("username")),
    # The account's own username (usernames.py), chosen or changed in Settings: kept accounts only.
    "set_username": lambda s, b: s.set_username(b.get("slot"), b.get("username")),
    "get_verified": lambda s, b: s.get_verified(b.get("slot"), b.get("via") or "payment"),
    # Plans (plans.py, simulated payment): Monthly, its ID check included, and back to Free.
    "subscribe": lambda s, b: s.subscribe(b.get("slot")),
    "end_plan": lambda s, b: s.end_plan(b.get("slot")),
    "new_listing": lambda s, b: s.new_listing(b.get("slot")),
    "update_profile": lambda s, b: s.update_profile(b.get("slot"), b.get("name")),
    "set_birthday": lambda s, b: s.set_birthday(b.get("slot"), b.get("birthday")),
    "delete_listing": lambda s, b: s.delete_listing(b.get("slot"), b.get("listing_id")),
    "set_active": lambda s, b: s.set_active(b.get("slot"), b.get("listing_id"), b.get("active")),
    # "close": the app's one switch, close matches and questions together; "prefs": each flag (the demo's tests).
    "set_prefs": lambda s, b: s.set_prefs(b.get("slot"), b.get("listing_id"),
                                          {"notify_close": b["close"] is True, "notify_questions": b["close"] is True}
                                          if isinstance(b.get("close"), bool) else b.get("prefs")),
    "settings": lambda s, b: s.set_settings(b.get("slot"), b.get("settings")),
    # The person's profile icon's style, one of schema.AVATAR_STYLES (TRUST.md #138).
    "set_avatar": lambda s, b: s.set_avatar(b.get("slot"), b.get("style")),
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
    # "_cards": set by the server, True only from the web app, whose chat draws the cards (never the request's own).
    "main_message": lambda s, b: s.main_message(b.get("slot"), b.get("text"), b.get("context"), b.get("_cards") is True),
    "suggest_ask": lambda s, b: s.suggest_ask(b.get("slot")),
    "app_opened": lambda s, b: s.app_opened(b.get("slot")),
    "info_visibility": lambda s, b: s.set_info_visibility(b.get("slot"), b.get("key"), b.get("visibility")),
    "info_remove": lambda s, b: s.remove_info(b.get("slot"), b.get("key"), b.get("value"), b.get("visibility")),
    "info_edit": lambda s, b: s.edit_info(b.get("slot"), b.get("key"), b.get("visibility"), b.get("values")),
    # A suggestion for their info from what a listing's agent heard them say about themselves: add it, or let it go.
    "info_accept": lambda s, b: s.accept_info_suggestion(b.get("slot"), b.get("key"), b.get("value")),
    "info_dismiss": lambda s, b: s.dismiss_info_suggestion(b.get("slot"), b.get("key"), b.get("value")),
    "dismiss_suggestion": lambda s, b: s.dismiss_suggestion(b.get("slot")),
    "start_suggested": lambda s, b: s.start_suggested(b.get("slot")),
    "dismiss_opportunity": lambda s, b: s.dismiss_opportunity(b.get("slot"), b.get("id")),
    "take_opportunity": lambda s, b: s.take_opportunity(b.get("slot"), b.get("id"), b.get("answers")),
    # A yes or no to the main agent's one question before opportunities are on (its buttons in the chat).
    "opportunity_ask": lambda s, b: s.answer_ask(b.get("slot"), b.get("yes")),
    # The message channel (channel.py), only while it is on: the phone's own address (confirmed by a code sent to
    # it), and its choices.
    "channel_address": lambda s, b: s.set_channel_address(b.get("slot"), b.get("address")),
    "channel_confirm": lambda s, b: s.confirm_channel(b.get("slot"), b.get("code")),
    "channel_settings": lambda s, b: s.set_channel_prefs(b.get("slot"), b.get("settings")),
    # Private badges (badges.py; SPEC §2, "Badges"): a phone's own. Opening a code and declining record nothing.
    # "_peer": the connection's address, always set by the server (never the request's own), for the cap on failed
    # invite codes per connection (badges.Attempts).
    "badge_preview": lambda s, b: s.badge_preview(b.get("slot"), b.get("code"), b.get("_peer")),
    "badge_accept": lambda s, b: s.badge_accept(b.get("slot"), b.get("code"), b.get("_peer")),
    "badge_decline": lambda s, b: s.badge_decline(b.get("slot")),
    "badge_leave": lambda s, b: s.badge_leave(b.get("slot"), b.get("number")),
    "badge_confirm": lambda s, b: s.badge_confirm(b.get("slot"), b.get("number")),
    # Public badges (badges.py, "Applying"): leave one held, or withdraw an application. Proof goes only through the web
    # app's own upload path (POST /me/proof), never through an action.
    "badge_public_leave": lambda s, b: s.badge_public_leave(b.get("slot"), b.get("ref")),
    # Turn a public badge they hold on (shown on their profile) or off (kept, never shown or used): at most
    # badges.ACTIVE_MAX on at once.
    "badge_public_active": lambda s, b: s.badge_public_active(b.get("slot"), b.get("ref"), b.get("active")),
    # Where they hold a badge they applied for (a country, and a region from its research's list when it asks one).
    "badge_public_place": lambda s, b: s.badge_public_place(b.get("slot"), b.get("ref"), b.get("country"),
                                                            b.get("region")),
    # Stripe (payments.py): back from Stripe's page (the page's own same-origin check: a ref, or none for the account's
    # own ID check under way), and the person's own gender when their document gave none. Only with Stripe keys and
    # kept accounts (_pay_post); otherwise there is nothing to finish.
    "pay_return": lambda s, b: _no_payments(),
    "pay_gender": lambda s, b: _no_payments(),
}
UNLOCKED = {ACTIONS["agent"], ACTIONS["info_message"], ACTIONS["main_message"]}

# What the web app (app.belong.one/, POST /me/do/<action>) may do: exactly what a person's own phone can, for their own
# account (TRUST.md #134). Never the presenter's tools, signing up, verifying, paying or a plan (those are the account
# page's or the demo's), and never the name or username (the account page's).
APP_PHONE_ACTIONS = frozenset({
    "new_listing", "open_listing", "delete_listing", "set_active", "set_prefs", "settings", "prefill", "agent",
    "save_draft", "offers", "visibility", "confirm_shown", "submit", "answer", "decide", "message", "react",
    "tab_settings", "info_message", "info_edit", "info_visibility", "info_remove", "info_accept", "info_dismiss", "main_message",
    "dismiss_suggestion", "start_suggested", "suggest_ask", "dismiss_opportunity", "app_opened", "take_opportunity", "opportunity_ask",
    "set_birthday", "set_avatar", "badge_public_leave", "badge_public_place", "badge_public_active"})


class AppLimits(connected.Limits):
    """The web app's limits per account (in memory): the ones a connected AI's tools have (TRUST.md #117) for its
    actions, and at most 2 reads of its own view a second."""
    WINDOWS = {**connected.Limits.WINDOWS, "poll": (2, 1)}


APP_LIMITS = AppLimits()


def app_action(name):
    """The phone's action the web app may run under this name (APP_PHONE_ACTIONS), or None: any other name answers as
    an unknown route does."""
    return ACTIONS.get(name) if isinstance(name, str) and name in APP_PHONE_ACTIONS else None


def app_body(body: dict, slot: str, peer) -> dict:
    """A web app action's body, its slot the signed-in account's own (never one the body names) and its peer the
    server's."""
    return {**(body if isinstance(body, dict) else {}), "slot": slot, "_peer": peer, "_cards": True}


def same_origin_ok(fetch_site, origin, own: str) -> bool:
    """A change from Belong's own pages: Sec-Fetch-Site, when sent, exactly same-origin (same-site is refused: a
    sibling name or the website can't act here); without it, Origin exactly this server's own. Neither: refused."""
    if fetch_site is not None:
        return fetch_site.strip().lower() == "same-origin"
    return origin is not None and origin.strip() == own
# Text messages and the ID check (switches.py; DemoSession.verify_on): what exists only while they are on, and what only
# while they are off. Each is answered as an unknown route otherwise (route_on), so nothing reachable asks for a phone
# number or an identity document, or sends a code, while they are off.
VERIFY_ACTIONS = {"verify", "sms_start", "get_verified", "pay_gender"}
NO_VERIFY_ACTIONS = {"signup_puzzle"}
VERIFY_CHANNEL = {"sms"}
NO_VERIFY_CHANNEL = {"puzzle"}
VERIFY_FLOW = {"sms_start"}
NO_VERIFY_FLOW = {"puzzle"}
VERIFY_ADMIN = {"/api/admin/people/verify", "/api/admin/people/unverify"}


# The message channel (switches.channel_on; DemoSession.channel_on): its phone actions, answered as unknown routes while
# it is off, as are its own routes (/api/channel, /api/channel/..., /demo/channel).
CHANNEL_ACTIONS = {"channel_address", "channel_confirm", "channel_settings"}


def route_on(session: DemoSession, name: str, on_only: set, off_only: set) -> bool:
    """Does this route exist now: one only text messages and the ID check need exists only while they're on, one that
    stands in for them only while they're off, any other always."""
    return not ((name in on_only and not session.verify_on) or (name in off_only and session.verify_on))


def channel_route_on(session: DemoSession, name: str = None) -> bool:
    """Does this route exist now: the message channel's (CHANNEL_ACTIONS, or name None: its own routes and page) only
    while it is on; any other always."""
    return session.channel_on or (name is not None and name not in CHANNEL_ACTIONS)
# With Stripe on (SESSION.payments): what goes to payments.py instead of the simulated paths, off the session's lock
# (calls to Stripe take seconds); "verify" only for a phone with no account here (a new account through the ID check).
PAY_ACTIONS = {"get_verified", "subscribe", "end_plan", "pay_return", "pay_gender"}
STRIPE_WEBHOOK = "/api/stripe/webhook"
SIGNUP_SECONDS = 24 * 3600  # the sign-up cookie: one per browser, for a new account's ID check through Stripe


def _no_payments():
    raise DemoError(payments.NOTHING)
# Belong staff (TRUST.md #126): accounts marked as staff on the server alone (python3 -m belong staff), signed in like any
# account; their caps and when each staff session last acted, in memory only (admin_people.Staff).
STAFF = admin_people.Staff()
STAFF_POSTS = {"numbers", "badges", "banned", "people/search", "people/open", "people/verify", "people/unverify",
               "people/limit"}
VERIFY_STAFF = {"people/verify", "people/unverify"}


def staff_post(session: DemoSession, name: str, body: dict, account_id: str) -> tuple:
    """One person-tools request from a staff account, already past every check (the staff gate): (status, reply).
    admin_people.Refused for anything else."""
    STAFF.allow(account_id, {"unverify": "verify"}.get(name.rsplit("/", 1)[1], name.rsplit("/", 1)[1]))
    name = name.rsplit("/", 1)[1]
    with session.lock:
        if name == "search":
            return 200, admin_people.search(session, body.get("q"))
        if name == "open":
            return 200, {"card": staff_card(session, admin_people.open_card(session, body.get("username")))}
        account = admin_people.account_of(session, body.get("username"))
        try:
            if name in ("verify", "unverify") and body.get("confirm") is not True:
                raise DemoError("Confirm first.")
            if name == "verify":
                said = session.staff_verify(account)
            elif name == "unverify":
                said = session.remove_verification(account, body.get("id_check_confirmed") is True)
            else:
                tokens = body.get("tokens")
                if isinstance(tokens, bool) or not (tokens is None or isinstance(tokens, int)):
                    raise DemoError("A daily allowance is a whole number, or Free's own.")
                said = session.set_own_limit(account, tokens)
        except DemoError as e:
            raise admin_people.Refused(400, str(e))
        session.changes += 1
        session.persist_accounts()
        return 200, {"said": said, "card": staff_card(session, admin_people.open_card(session, body.get("username"),
                                                                                       receipt=False))}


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


def inbox(session: DemoSession, address: str, who=None) -> dict:
    """One address's own inbox, for the demo's channel page: its messages both ways, the phone it's linked to (or
    None: no account yet), and the ID check's fee for its sign-up page (the same for everyone; simulated payment).
    Call with the session's lock held.

    who: with kept accounts, the browser asking (Browser). A browser reads only its own messages (Browser.channel_owners:
    what it wrote, and the codes its own accounts asked for), and the messages to a kept account's address only with that
    account's session in this browser; otherwise the answer is exactly that of an address nobody holds, so the page
    never says whether an address has an account, and a sign-up link or code sent for someone else's sign-up is never
    on it. The phone is named by this browser's label."""
    a = channel_address(address)
    prices = {"verification_usd": session.plan_numbers["verification_fee_usd"]} if session.verify_on else {}
    if session.store is None or who is None:
        return {"address": a, "slot": session.channel.accounts.get(a), "messages": session.channel.inbox(a),
                "prices": prices, "verify": session.verify_on}
    label = who.label_of_address(a)
    owners = who.channel_owners() | ({None} if label is not None else set())
    return {"address": a, "slot": label, "messages": session.channel.inbox(a, owners), "prices": prices,
            "made_up_only": True, "verify": session.verify_on}  # only test addresses and made-up numbers here (channel.test_address)


def phone_address(session: DemoSession, phone) -> str | None:
    """The address a phone's page may read and send as: the one that phone has confirmed and that is linked to it,
    or None. An address it only added (unconfirmed, perhaps someone else's) is never one. Lock held."""
    if phone not in session.slots:
        return None
    return session.channel._to(phone)


def channel_post(session: DemoSession, name: str, body: dict, phone=None, who=None) -> dict:
    """The channel page's actions. send and signup run off the lock (the agents take it themselves), as "agent" does.
    With ?phone=, only that phone's own confirmed address may send. who: with kept accounts, the browser asking
    (Browser): only test addresses (channel.test_address); ?phone= is one of its labels; a kept account's address acts
    only with that account's session here (otherwise, as for an address another browser is signing up with, nothing is
    done and this browser alone gets the answer a free address gets: Channel._stand_in); a sign-up link works only in
    the browser that wrote for it; and an account made through the channel is signed in on this browser under its next
    channel label."""
    if name == "send":
        sender = body.get("from")
        if phone is not None:
            with session.lock:
                slot = who.phone_slot(phone) if who is not None else phone
                mine = phone_address(session, slot)
            if mine is None or channel_address(sender) != mine:
                raise ChannelError("This page is another address.")
        auth = body.get("auth")
        msg = {"from": sender, "to": body.get("to"), "subject": body.get("subject"), "body": body.get("body"),
               "auth": auth if isinstance(auth, dict) else simulated_auth(str(sender or ""), auth)}
        owner, closed = None, False
        if who is not None:
            with session.lock:
                a = channel_address(sender)
                if a and not test_address(a):
                    raise ChannelError(TEST_ONLY)
                owner = who.channel_binding(create=True)
                closed = phone is None and bool(a) and who.address_closed(a, who.label_of_address(a))
        result = session.channel.receive(msg, owner, closed)
        with session.lock:
            return {"result": result, **inbox(session, sender, who)}
    if name == "sms":  # the sign-up link's code by text message (simulated: the reply carries it)
        with session.lock:
            return session.channel.sms_start(body.get("token"), body.get("number"),
                                          who.channel_owners() if who is not None else None)
    if name == "puzzle":  # while text messages are off: the sign-up link's compute puzzle, for its page to solve
        with session.lock:
            session.channel.puzzle_for(body.get("token"), who.channel_owners() if who is not None else None)
            return {"puzzle": session.signup_puzzle()}
    if name == "signup":
        owners = None
        if who is not None:
            with session.lock:
                who.may_open_account()
                owners = who.channel_owners()
                if body.get("username") is not None and isinstance(body.get("token"), str) and not CHECKS.allow(
                        who.peer, "t:" + hashlib.sha256(body["token"].encode()).hexdigest()):
                    raise Refused(429, usernames.Checks.REFUSED)
        slot = session.channel.signup(body.get("token"), body.get("name"), body.get("birthday"), body.get("gender"),
                                   body.get("number"), body.get("code"), owners, username=body.get("username"),
                                   proof=body.get("proof"))
        with session.lock:
            label = who.signed_up(slot, channel=True) if who is not None else slot
            return {**inbox(session, session.channel.of[slot]["address"], who), "slot": label}
    raise KeyError(name)


CHANNEL_POSTS = {"send", "sms", "signup", "puzzle"}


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
# or by getting further) shares that rate limit, whatever else it then checks: the sign-ups (the phone's and the channel's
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
    live channel sign-up link's token, or the connector's sign-up ("chat": true). Rate-limited per address and browser
    (usernames.Checks). Taken, held back, reserved, id-shaped and not allowed all read "not_available"; both store
    lookups run first, whatever the name, so the answer takes the same time. "invalid" only for the shape, which the
    page already knows."""
    name = body.get("username")
    account, browser = None, None
    if session.store is not None and who is not None:
        if isinstance(body.get("token"), str):
            if not session.channel.signup_token_live(body["token"], who.channel_owners()):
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
        # a channel address only a test one (channel.test_address), so the phone's forms say so.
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
        slot = self.session.channel.accounts.get(address)
        return self.session.account_of.get(slot) or self.store.find_by_channel(address)

    def address_closed(self, address: str, label) -> bool:
        """A kept account's address, without that account's session in this browser: answered as an address nobody
        holds."""
        return label is None and self._address_account(address) is not None

    def channel_binding(self, create: bool = False):
        """Whose messages this browser wrote: a hash of its one channel cookie (random, TOKEN_DAYS), made on its first send
        when create; None without one."""
        name = cookie_name("channel", self.secure)
        token = self.jar.get(name)
        if token is None or len(token) < 20:
            if not create:
                return None
            token = secrets.token_urlsafe(16)
            self._cookie(name, token, TOKEN_DAYS * 86400)
        return "m:" + hashlib.sha256(token.encode()).hexdigest()

    def channel_owners(self) -> set:
        """The messages this browser may read in an inbox: what it wrote (channel_binding), and the codes its own
        accounts asked for (Channel.set_address's "slot:<slot>")."""
        out = {"slot:" + p.slot for p in self.account_phones().values()}
        mine = self.channel_binding()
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
        """The caps on new accounts: the phone's and the message channel's (accounts_per_hour, accounts_max, counting only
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
        """The next channel-style label (c1, c2, ...) this browser holds no account under."""
        held = set(accounts.account_labels(self.jar, self.secure))
        n = 1
        while f"c{n}" in held:
            n += 1
        return f"c{n}"

    def signed_up(self, slot: str, label: str = None, channel: bool = False, ai: bool = False) -> str:
        """A new account on this slot signs this browser in (signed_in; a channel account, or one opened on an AI's
        sign-in page, gets the next free e-label here), and counts towards the caps on new accounts (with ai, the AI
        page's own). Returns the label."""
        if channel or ai:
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


# -- The account site (app.belong.one; SPEC §2, "Signing in"; TRUST.md #123 to #130) ---------------------------------
# Real people sign up and in here (or on the website's sign-in page, which calls these routes), and manage their account
# on its one page. Everything here runs on APP alone, never on the demo's SESSION.

ACCOUNT_COOKIE = "belong_id"
FRESH_SECONDS = 10 * 60  # a sign-in this recent may delete the account or add a password
SIGNIN_LIMITS = signin.SigninLimits()
# The small puzzle signing in asks for ("Confirm you're a person"): a key of its own, so it never opens an account.
from .doors import ProofOfWork as _ProofOfWork  # noqa: E402
SIGNIN_POW = _ProofOfWork(secrets.token_bytes(32), {"pow_bits": 16, "pow_minutes": 10})
GOOGLE = None  # Continue with Google (google_signin.GoogleClient), set by serve() from the environment; None: off
GOOGLE_FLOW_SECONDS, GOOGLE_PENDING_SECONDS, GOOGLE_FLOWS_MAX = 600, 900, 1000
_google_flows: dict = {}  # SHA-256 of a flow cookie -> {state, verifier, nonce, made, to, flow}
_google_pending: dict = {}  # SHA-256 of a pending cookie -> {google_key, email, made}: a Google sign-up to finish
_google_lock = threading.Lock()
AUTH_BODY_MAX = 8 * 1024
NOT_HERE = "Not found."


def _env_list(name: str) -> list:
    return [h.strip().lower() for h in os.environ.get(name, "").split(",") if h.strip()]


def site_me(path: str) -> bool:
    """The account routes the website's account page uses (GET /me/state and POST /me/<its actions>), which also
    answer the website's exact origin: never the web app's own (/me/phone, /me/do/..., /me/badges, the tour's
    Concierge), which stay the app's alone."""
    if path == "/me/state":
        return True
    name = path.removeprefix("/me/") if path.startswith("/me/") else None
    return bool(name) and not name.startswith(("do/", "tour/")) and name not in ("phone", "badges", "state")


def site_origin() -> str:
    """The website's exact origin, the only other one the account routes take (BELONG_SITE_ORIGIN; else
    https://belong.one on the hosted server, http://localhost:8100 on this computer)."""
    given = os.environ.get("BELONG_SITE_ORIGIN", "").strip().rstrip("/")
    if given:
        return given
    return "https://belong.one" if _env_list("BELONG_HOSTS") else "http://localhost:8100"


def demo_hosts() -> set:
    """The names only the demo answers on (BELONG_DEMO_HOSTS), never the product."""
    return set(_env_list("BELONG_DEMO_HOSTS"))


def demo_here(host) -> bool:
    """Does the demo answer on this name: one of BELONG_DEMO_HOSTS when set; with none set, only on a server without
    BELONG_HOSTS (this computer), so the hosted product never shares a name, and so an origin, with the demo's pages."""
    hosts = demo_hosts()
    if hosts:
        return host in hosts
    return not _env_list("BELONG_HOSTS")


def product_here(host) -> bool:
    return host not in demo_hosts()


PRODUCT_PATHS = {"/", "/account", "/pay/return", "/badges", "/tour-preview"}


def chat_window(path: str):
    """The connection id in /chat/<id> (the web app's chat in a window of its own), or None."""
    m = re.fullmatch(r"/chat/([A-Za-z0-9_-]{1,64})", path)
    return m.group(1) if m else None


def own_chat(session, slot: str, intro_id: str) -> bool:
    """Is this a chat the account's own phone shows: a connection (both said yes) on one of its own listings, read from
    its own phone view without effects. Lock held."""
    view = session.phone_state(slot, effects=False)
    return any(isinstance(i, dict) and i.get("intro_id") == intro_id and i.get("status") == "connected"
               for l in view.get("listings") or [] for i in l.get("intros") or [])


_TOUR_BUSY: set = set()  # accounts (or the local preview) with a tour Concierge turn running


def tour_preview_on() -> bool:
    """/tour-preview: the web app's tour without signing in, for checking the tour on this computer only. Off unless
    BELONG_TOUR_PREVIEW=on, and never on the hosted server (BELONG_HOSTS set). It shows only the tour's own sample data
    (its own data file); a Concierge message the story doesn't script goes to POST /me/tour/concierge, which keeps
    nothing (TRUST #135). Every account path still needs a sign-in."""
    return os.environ.get("BELONG_TOUR_PREVIEW", "").strip().lower() == "on" and not _env_list("BELONG_HOSTS")


def route_kind(path: str):
    """What a path is: "product" (the account site, APP), "demo" (behind the demo's password, SESSION), "static" (the
    design files and the icon, for both), "old" (a demo page's old path), or None (unknown: 404)."""
    if path in CONNECTOR_OFF:
        return None
    if path.startswith(("/ds/", "/tour/")) or path == "/apple-touch-icon.png":
        return "static"
    if path == STRIPE_WEBHOOK:
        return "product"
    if path == "/demo" or path.startswith("/demo/") or path.startswith("/api/"):
        return "demo"
    if path in OLD_DEMO_PATHS:
        return "old"
    if path == "/talk" or path.startswith("/talk/"):  # a chat link and its window (TRUST.md #166)
        return "product"
    if chat_window(path):  # one of the signed-in account's own chats in a window of its own
        return "product"
    if path in PRODUCT_FILES or path in PRODUCT_PATHS or path in OAUTH_OPEN or \
            path.startswith(("/oauth/", "/auth/", "/me/", "/staff/api/")) or path == "/staff":
        return "product"
    return None


class AccountBrowser(Browser):
    """One request's browser on the account site: its one session cookie (__Host-belong_id over https, else
    belong_id; HttpOnly, Path=/, SameSite=Lax, no Domain, so it lives on the app's own name and goes with the website's
    same-site fetches), always under the one label "me". The phone code it shares (passkeys, the AI's sign-in page,
    payments) sees Phone("account", "me", ...) for a live session and Phone("anonymous", "me") otherwise."""

    LABEL = "me"

    def _cookie(self, name: str, value: str, max_age: int) -> None:
        self.cookies.append(f"{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax"
                            + ("; Secure" if self.secure else ""))
        if max_age:
            self.jar[name] = value
        else:
            self.jar.pop(name, None)

    def account_cookie(self) -> str:
        return ("__Host-" if self.secure else "") + ACCOUNT_COOKIE

    def resolve(self, label="me") -> accounts.Phone:
        if label != self.LABEL:
            return accounts.Phone("none", str(label)[:16])
        if label in self._resolved:
            return self._resolved[label]
        days, max_days = self.days
        name = self.account_cookie()
        token = self.jar.get(name)
        phone = accounts.Phone("anonymous", label)
        if token is not None and self.store is not None:
            account_id, touched = self.store.session(token, self.now(), days, max_days)
            slot = self.session.seat(account_id) if account_id is not None else None
            if slot is not None:
                phone = accounts.Phone("account", label, slot, account_id, token, touched)
                if touched:
                    self._cookie(name, token, days * 86400)
            else:
                self._cookie(name, "", 0)
        self._resolved[label] = phone
        return phone

    def account_phones(self) -> dict:
        phone = self.resolve(self.LABEL)
        return {self.LABEL: phone} if phone.kind == "account" else {}

    def visible(self) -> dict:
        return {}

    def next_label(self) -> str:
        return self.LABEL

    def signed_up(self, slot: str, label: str = None, channel: bool = False, ai: bool = False) -> str:
        self.signed_in(self.session.account_of[slot], self.LABEL)
        (AI_LIMITS if ai else LIMITS).record(self.peer)
        return self.LABEL

    def signed_in(self, account_id: str, label: str = "me") -> None:
        """Always a new session token (never one carried over), the old one ended on the server first."""
        old = self.resolve(self.LABEL)
        if old.kind == "account":
            self.store.end_session(old.token)
            self.session.challenges.forget(binding=accounts.token_hash(old.token))
        token = self.store.new_session(account_id, self.now())
        self._cookie(self.account_cookie(), token, self.days[0] * 86400)
        self._resolved.pop(self.LABEL, None)

    def sign_out(self, label: str = "me") -> None:
        self._cookie(self.account_cookie(), "", 0)
        self._resolved.pop(self.LABEL, None)

    def take_cookie(self, slot: str, token: str = None) -> None:
        raise DemoError("Not for real accounts.")

    def channel_binding(self, create: bool = False):
        return None

    def channel_owners(self) -> set:
        return set()

    def fresh(self, phone: accounts.Phone) -> bool:
        """Was this session made within FRESH_SECONDS (a sign-in just now)?"""
        made = self.store.session_made(phone.token) if phone.kind == "account" else None
        return made is not None and _seconds_since(made, self.now()) < FRESH_SECONDS

    def legacy_bridge(self) -> None:
        """Accounts signed in before the account site (a phone label's own session cookie on this same name): when this
        browser holds no account session but exactly one live old one, it becomes this browser's account session (a
        new token) and the old token ends on the server and its cookie is cleared. More than one is never guessed."""
        if self.resolve(self.LABEL).kind == "account":
            return
        live = []
        for label in accounts.account_labels(self.jar, self.secure):
            token = self.jar.get(cookie_name("account", self.secure, label))
            account_id, _ = self.store.session(token, self.now(), *self.days)
            if account_id is not None:
                live.append((label, token, account_id))
        if len({a for _, _, a in live}) != 1:
            return
        for label, token, _ in live:
            self.store.end_session(token)
            Browser._cookie(self, cookie_name("account", self.secure, label), "", 0)
        self._resolved.pop(self.LABEL, None)
        token = self.store.new_session(live[0][2], self.now())
        self._cookie(self.account_cookie(), token, self.days[0] * 86400)


def _seconds_since(stamp: str, now: str) -> float:
    from datetime import datetime
    try:
        return (datetime.fromisoformat(str(now).rstrip("Z")) - datetime.fromisoformat(str(stamp).rstrip("Z"))
                ).total_seconds()
    except ValueError:
        return float("inf")


def account_page(session: DemoSession, who: AccountBrowser, phone: accounts.Phone):
    """GET /me/state: what the account page shows of this one signed-in account, built from its own phone's view
    (Browser.phone_view: nothing the phone doesn't already show its own person) and how it signs in, as the Warden
    lets it out (exit_account_page; leaks A23). None if it can't be shown. Lock held."""
    view = who.phone_view(phone)
    login = session.store.login_facts(phone.account) or {}
    sign = view.get("signin") or {}
    badges = view.get("badges") or {"held": []}
    page = {"first_name": view.get("name") or "", "username": view.get("username"),
            "username_next_change": view.get("username_next_change"), "login_email": login.get("login_email"),
            "password_set": bool(login.get("password_set")), "password_on": login.get("password_on"),
            "google": bool(login.get("google")), "google_on": GOOGLE is not None,
            "passkeys": sign.get("passkeys") or [], "passkeys_here": bool(sign.get("available") and sign.get("rp_ok")),
            "connected_ais": view.get("connected_ais") or [], "connector": view.get("connector"),
            "plan": view.get("plan"), "usage": view.get("usage"), "prices": view.get("prices"),
            "badges": {"held": badges.get("held") or [], "offer": badges.get("offer"),
                       "can_hold": bool(badges.get("can_hold"))},
            "pay": view.get("pay")}
    if session.verify_on:
        page["verified"] = bool(view.get("id_verified"))
    own = {"login_email": login.get("login_email"), "username": view.get("username")}
    out = session.warden.exit_account_page(page, own, session.verify_on)
    seat = session.slots.get(phone.slot)
    session.account_pages.append({"reply": out, "own": own,
                                  "person": seat.person.id if seat is not None and seat.person else None})
    del session.account_pages[:-1000]
    return out


def _proof(body: dict) -> tuple:
    proof = body.get("proof") if isinstance(body.get("proof"), dict) else {}
    return proof.get("challenge"), proof.get("counter")


def auth_signin(session: DemoSession, who: AccountBrowser, body: dict) -> dict:
    """POST /auth/signin {email, password, proof}: the small puzzle first (nothing else is looked at without it), then
    the limits, then the password, the same work and the same answer whether or not an account has that address or a
    password (signin.check_password against a stand-in). Called off the session's lock: scrypt runs without it."""
    challenge, counter = _proof(body)
    try:
        SIGNIN_POW.check(challenge, counter, session.ai_now())
    except DoorError:
        raise Refused(400, "Confirm you're a person first.")
    key = session._account_key or b""
    address = signin.normal_email(body.get("email"))
    lk = signin.login_key(key, address)
    if SIGNIN_LIMITS.paused(lk, who.peer):
        raise Refused(429, signin.PAUSED)
    with session.lock:
        account_id = session.store.find_by_login_key(lk) if address else None
        stored = session.store.password_hash_of(account_id) if account_id else None
    if not signin.check_password(body.get("password"), stored, key) or account_id is None:
        SIGNIN_LIMITS.failed(lk, who.peer)
        raise Refused(401, signin.MISMATCH)
    SIGNIN_LIMITS.succeeded(lk, who.peer)
    with session.lock:  # the very hash that was checked, still the account's: a change meanwhile wins
        if session.store.get(account_id) is None or session.store.password_hash_of(account_id) != stored:
            raise Refused(401, signin.MISMATCH)
        who.signed_in(account_id)
    return {"next": "/"}


def auth_signup(session: DemoSession, who: AccountBrowser, body: dict, pending=None, front: str = "app",
                asker: str = None) -> dict:
    """POST /auth/signup: a new account. The puzzle (or, with text messages on, the text code) first, so nothing about
    the address is looked at without it; then every rule that doesn't depend on whose address it is (its shape, the
    password's rules, the first name, a birthday of someone 18 or over, gender and username), so a wrong field gets the same answer whether or
    not the address has an account; then whether the address is free (said only TAKEN_PER_DAY times a day to one
    connection, and spending the puzzle, so one solved puzzle asks about one address at most); then the password hashed
    and DemoSession.sign_up on APP (the caps on new accounts), with the sign-in name and password kept with it. A
    sign-up spends its puzzle just before the hash (ProofOfWork.claim), so no puzzle runs scrypt twice, and the caps
    are checked again where the new account is recorded. pending: a Google identity
    to finish ({google_key, email}), which takes the place of the email and password."""
    via_google = pending is not None
    challenge, counter = _proof(body)
    sms = session.verify_on

    def spend():  # the compute puzzle used up (text codes are used up by their own door)
        if not sms:
            with session.lock:
                try:
                    session.doors.pow.check(challenge, counter, session._real_now())
                except DoorError:
                    pass

    asker = asker or "app:" + hashlib.sha256(who.pre().encode()).hexdigest()[:32]
    with session.lock:
        try:
            who.may_open_account(ai=front == "ai")
        except DemoError as e:
            raise Refused(400, str(e))
        if sms:
            door, proof = "sms", {"number": body.get("number"), "code": body.get("code")}
            try:  # checked (a wrong code counted) before anything else, used up only when the account opens
                session.doors.sms.valid(proof["number"], proof["code"], asker, session._real_now())
            except DoorError as e:
                raise Refused(400, str(e))
        else:
            door, proof = "proof_of_work", {"challenge": challenge, "counter": counter}
            try:
                session.doors.pow.valid(challenge, counter, session._real_now())
            except DoorError as e:
                raise Refused(400, str(e))
    key = session._account_key or b""
    if not via_google:
        address = signin.normal_email(body.get("email"))
        problem = signin.email_problems(address)
        if problem:
            raise Refused(400, problem)
        if body.get("password") != body.get("password_again"):
            raise Refused(400, signin.TWICE)
        problems = signin.password_problems(body.get("password"), address, body.get("username") or "")
        if problems:
            raise Refused(400, problems[0])
    with session.lock:  # the same checks sign_up makes, here before anything about the address is looked at
        try:
            session._stated(body.get("name"), body.get("birthday"), body.get("gender"))
            session._username_ok(body.get("username"))
        except DemoError as e:
            raise Refused(400, str(e))
    if via_google:
        address, stored, lk = pending.get("email"), None, None
    else:
        lk = signin.login_key(key, address)
        with session.lock:
            taken = session.store.find_by_login_key(lk) is not None
        if taken:
            spend()
            if not SIGNIN_LIMITS.taken_answer(who.peer):
                raise Refused(429, signin.PAUSED)
            raise Refused(400, signin.EMAIL_TAKEN)
        if not sms:  # the puzzle spent before scrypt, so one puzzle runs it once (sign_up redeems the claim)
            with session.lock:
                try:
                    proof = {"claim": session.doors.pow.claim(challenge, counter, session._real_now())}
                except DoorError as e:
                    raise Refused(400, str(e))
        stored = signin.hash_password(body["password"], key)
    with session.lock:
        try:  # the caps on new accounts again, checked and recorded (who.signed_up) in this one hold of the lock
            who.may_open_account(ai=front == "ai")
        except DemoError as e:
            if "claim" in proof:
                session.doors.pow.drop(proof["claim"])
            raise Refused(400, str(e))
        if via_google and address:
            lk = signin.login_key(key, address)
            if session.store.find_by_login_key(lk) is not None:  # someone typed this address first: not linked,
                address, lk = None, None                           # and nothing said about them
        slot = session.new_slot_id()
        session.slots[slot] = _Slot(slot)
        try:
            session.sign_up(slot, door, body.get("name"), body.get("birthday"), body.get("gender"), proof,
                            asker=asker,
                            username=body.get("username"), front=front)
            account_id = session.account_of[slot]
            try:
                if lk is not None:
                    session.store.set_login(account_id, address, lk)
                if via_google:
                    session.store.set_google(account_id, pending["google_key"])
                else:
                    session.store.set_password(account_id, stored, session._real_now())
            except StoreError:
                session.delete_account(slot)
                raise DemoError(signin.EMAIL_TAKEN)
        except (DemoError, ChannelError) as e:
            if slot in session.account_of:
                session.delete_account(slot)
            raise Refused(400, str(e))
        finally:
            if slot not in session.account_of:
                session.slots.pop(slot, None)
            if "claim" in proof:
                session.doors.pow.drop(proof["claim"])  # redeemed or refused: its puzzle stays spent
        who.signed_up(slot, ai=front == "ai")
        session.changes += 1
        session.persist_accounts()
    return {"next": "/"}


def _staff_gate(session: DemoSession, who: AccountBrowser) -> str | None:
    """The staff account behind this request, or None (then the route answers as an unknown one): a live account
    session, the account marked staff in the store (read now, never cached), the session made less than
    admin_people.SESSION_MAX ago and, once it has used the tools, last within SESSION_IDLE. Lock held."""
    phone = who.resolve("me")
    if phone.kind != "account" or not session.store.is_staff(phone.account):
        return None
    made = session.store.session_made(phone.token)
    if made is None or not STAFF.fresh(accounts.token_hash(phone.token), _seconds_since(made, who.now())):
        return None
    return phone.account


def google_start(peer: str, to: str, flow=None) -> tuple:
    """A new Google sign-in: (the address to send the browser to, the flow cookie's value), or None past the limits.
    Only a SHA-256 of the cookie is kept, with the state, PKCE verifier and nonce, for GOOGLE_FLOW_SECONDS; a full table
    (GOOGLE_FLOWS_MAX) drops its oldest flow rather than refuse everyone."""
    if GOOGLE is None or not SIGNIN_LIMITS.google_start(peer):
        return None
    cookie, state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier, challenge = signin.pkce_pair()
    now = time.monotonic()
    with _google_lock:
        for k in [k for k, v in _google_flows.items() if now - v["made"] >= GOOGLE_FLOW_SECONDS]:
            del _google_flows[k]
        while len(_google_flows) >= GOOGLE_FLOWS_MAX:  # full: the oldest goes, so nobody can hold the table shut
            _google_flows.pop(next(iter(_google_flows)))
        _google_flows[hashlib.sha256(cookie.encode()).hexdigest()] = {
            "state": state, "verifier": verifier, "nonce": nonce, "made": now, "to": to, "flow": flow}
    return state, nonce, challenge, cookie


def google_take(cookie, state):
    """The flow this cookie started, taken out (used once), if it is live and its state is this one; else None."""
    if not isinstance(cookie, str) or not isinstance(state, str):
        return None
    with _google_lock:
        flow = _google_flows.pop(hashlib.sha256(cookie.encode()).hexdigest(), None)
    if flow is None or time.monotonic() - flow["made"] >= GOOGLE_FLOW_SECONDS or \
            not hmac.compare_digest(flow["state"].encode(), state.encode()):
        return None
    return flow


def google_pending_hold(identity: dict) -> str:
    cookie = secrets.token_urlsafe(32)
    now = time.monotonic()
    with _google_lock:
        for k in [k for k, v in _google_pending.items() if now - v["made"] >= GOOGLE_PENDING_SECONDS]:
            del _google_pending[k]
        if len(_google_pending) >= GOOGLE_FLOWS_MAX:
            _google_pending.pop(next(iter(_google_pending)))
        _google_pending[hashlib.sha256(cookie.encode()).hexdigest()] = {**identity, "made": now}
    return cookie


def google_pending(cookie, take: bool = False):
    if not isinstance(cookie, str):
        return None
    h = hashlib.sha256(cookie.encode()).hexdigest()
    with _google_lock:
        found = _google_pending.pop(h, None) if take else _google_pending.get(h)
    if found is None or time.monotonic() - found["made"] >= GOOGLE_PENDING_SECONDS:
        return None
    return found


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
                                          bool((session.channel.of.get(found.slot) or {}).get("confirmed")))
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
FLOW_STEPS = {"start", "username", "sms_start", "puzzle", "signin_puzzle", "signin", "sign_up", "google",
              "passkey/options", "passkey/finish", "continue", "approve", "deny"}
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
                "verify": session.verify_on, "google": GOOGLE is not None,
                "pending_google": google_pending(who.jar.get(("__Host-" if who.secure else "") + "belong_gp"))
                is not None}
    if step == "username":
        if not CHECKS.allow(who.peer, "f:" + flow_hash):
            raise Refused(429, usernames.Checks.REFUSED)
        return {"username": session.username_answer(body.get("username"))}
    if step == "sms_start":
        return {"code": session.sms_start(None, body.get("number"), asker=asker)["code"]}
    if step == "puzzle":  # while text messages are off: the sign-up's compute puzzle, for the page to solve
        return {"puzzle": session.signup_puzzle()}
    if step == "signin_puzzle":  # the small puzzle signing in with a password asks for ("Confirm you're a person")
        return {"puzzle": SIGNIN_POW.challenge(session.ai_now())}
    if step == "google":  # Continue with Google: back to this page's request afterwards (_google_start)
        if GOOGLE is None:
            raise Refused(404, "No such step.")
        from urllib.parse import quote
        back = body.get("back") if isinstance(body.get("back"), str) else ""
        return {"redirect": "/auth/google/start?to=flow&back=" + quote(back, safe="")}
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
    if isinstance(who, AccountBrowser):  # the account site: its one account's page (account_page), or none
        found = who.resolve("me")
        return 200, {"account": account_page(session, who, found) if found.kind == "account" else None}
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

# Where the running server keeps the admin panel's numbers between restarts. None until serve() sets it: tests and
# imports never read or write it, and their numbers live in memory alone. Beside the accounts' database when BELONG_DB
# names one (the hosted server's, which a deploy never touches; a deploy replaces out/), else out/ (git-ignored).
ADMIN_FILE = ROOT / "out" / "admin.json"
_admin_path = None


def admin_file(environ) -> Path:
    db = environ.get("BELONG_DB")
    return Path(db).resolve().parent / "admin.json" if db else ADMIN_FILE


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


_admin_lock = threading.RLock()  # the admin file, and each staff change from reading what's kept to saving it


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


def admin_state(session: DemoSession = None) -> dict:
    """The admin panel's numbers and counts: the demo's phones and simulated people, each account once, and the kept
    accounts counted from the database (floored). session: the demo's (SESSION, the default) or the real accounts'
    (APP, for Belong staff)."""
    SESSION_ = SESSION if session is None else session
    with SESSION_.lock:
        rows, state = SESSION_.account_rows(), SESSION_.admin_state(counts={})
        if SESSION_.store is not None:
            # A kept account is counted only from the database below, never exactly here, even while it is seated
            # on a phone: "counts" holds the simulated people alone.
            rows = {k: v for k, v in rows.items() if k[0] == "simulated"}
    state = {**state, "counts": DemoSession.count_accounts(rows)}
    store = SESSION_.store
    if store is not None:
        # The kept accounts, counted from the database, each count under COUNT_FLOOR said only as "fewer than 20", so
        # watching the counts around one person's sign-up says nothing about their door, plan or verification. The
        # simulated people keep nothing.
        state["stored"] = floored(store.counts())
        if SESSION_.payments is not None:  # Stripe's part, counts only: fees paid and live Monthly subscriptions
            state["payments"] = floored(store.payment_counts())
        state["simulated"] = len(SESSION_.personas)
    if SESSION_.real:  # Belong staff's added words, masked: on staff's own page alone, never the demo's panel
        state["banned_extra"] = banned_rows_shown()
    return state if SESSION_.verify_on else without_verify(state)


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


def admin_post(body: dict, session: DemoSession = None) -> dict:
    """The admin panel's change (DemoSession.set_plan_numbers): the real accounts' numbers (APP, Belong staff's page)
    kept in the file when the server runs with one; the demo's in memory only."""
    session = SESSION if session is None else session
    with _admin_lock:  # changed and saved in one go, so two staff saves reach the file in the order they were made
        with session.lock:
            changed = session.set_plan_numbers(body.get("numbers"))
            numbers = dict(session.plan_numbers)
        if changed and _admin_path is not None and session is APP:
            save_admin(_admin_path, numbers=numbers)
    return {**admin_state(session), "changed": changed}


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


def admin_banned_post(body: dict, session: DemoSession = None) -> dict:
    """{"add": word, "mode": "token" | "substring", "category": "slur" | "abuse" | "hate"} or {"remove": id}: Belong
    staff's additions to the words that aren't allowed (banned.add_problem: at least 3 letters, a word found inside
    others at least 6, and never one that would refuse an ordinary name or word). Kept in the admin file (save_admin),
    each add or remove an admin_banned_word receipt over the entry's hash alone. Not retroactive: only text that is
    new or changed is checked against it. At most BANNED_ADD_PER_HOUR changes an hour."""
    with _admin_lock:  # read, changed and saved in one go, so no staff change is lost to another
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
                            "added": (SESSION if session is None else session)._real_now()[:10]}]
            action = "add"
        banned.set_extra(kept)
        _banned_changes.append(now)
        if _admin_path is not None:
            save_admin(_admin_path, banned_extra=kept)
        session = SESSION if session is None else session
        with session.lock:
            session.warden.record_banned_word(action, entry)
    return {"banned_extra": banned_rows_shown()}


# Proof for a public badge application (POST /me/proof): at most two images as data URLs (the credential document's and,
# for a badge whose two document kinds are needed together, an identity document's: badges.two_slots), its body at most this.
PROOF_BODY_MAX = 2 * ((badges_module.PROOF_MAX_BYTES * 4) // 3) + 8 * 1024


def proof_photo(value) -> tuple:
    """A proof photo sent as a data URL ("data:image/jpeg;base64,..."): (bytes, its type), (None, None) when none was
    sent, or (False, None) when it isn't one of badges.PROOF_TYPES in base64. badges.proof_problem checks the bytes."""
    if value is None or value == "":
        return None, None
    if not isinstance(value, str) or not value.startswith("data:") or ";base64," not in value[:40]:
        return False, None
    head, data = value[5:].split(";base64,", 1)
    if head not in badges_module.PROOF_TYPES:
        return False, None
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        return False, None
    return raw, head


def admin_badges(session: DemoSession = None) -> dict:
    """Private badges, for the admin panel: counts only (badges by status, holdings in all), each under COUNT_FLOOR said
    only as "fewer than 20". Never a badge's holders. And public badges: counts by state and each proposal's name, state,
    interest (floored the same way), days, proof and refusal, with the number of people who must ask and whether a
    review agent runs. Never who asked."""
    session = SESSION if session is None else session
    with session.lock:
        return {"badges": floored(session.badges.counts()), "public": _public_admin(session)}


def _public_admin(session: DemoSession) -> dict:
    """Call with the session's lock held: the admin panel's public badges (TRUST.md #141: names and floored interest,
    never who asked)."""
    from . import badge_review
    apps, per = session.public_admin_applications(floored)
    rows = [{**r, "asks": floored(r["asks"]), "applications": per.get(r["ref"])} for r in session.badges.public_rows()]
    return {"counts": floored(session.badges.public_counts()), "rows": rows, "applications": apps,
            "threshold": session.plan_numbers["public_badge_interest"], "reviewer": session.badge_reviewer is not None,
            "checker": session.proof_checker is not None,
            "kinds": list(badge_review.allowed_kinds(session.verify_on)), "reasons": list(badge_review.REVIEW_CODES)}


def admin_badges_post(body: dict, session: DemoSession = None) -> dict:
    """{"find": number}: whether a badge with that number is live, and its name and issuer name (what anyone it was
    offered to saw), so Belong can act on a report; {"revoke": number, "confirm": true}: Belong removes the whole badge
    at once (holders keep their accounts), with an admin_badge_revoked receipt whose commitment alone holds the
    number. {"public": "approve" | "refuse" | "remove" | "clear", "ref", ...}: Belong's review of a public badge by
    hand (DemoSession.public_badge_admin), each an admin_public_badge receipt."""
    session = SESSION if session is None else session
    if "public" in body:
        with session.lock:
            done = session.public_badge_admin(body)
            return {"badges": floored(session.badges.counts()), "public": _public_admin(session), **done}
    number = body.get("revoke", body.get("find"))
    if not isinstance(number, int) or isinstance(number, bool):
        raise DemoError("Give a badge's number.")
    with session.lock:
        if "revoke" in body:
            if body.get("confirm") is not True:
                raise DemoError("Confirm first: the badge ends for every holder at once.")
            done = session.revoke_badge(number)
            if done:
                session.warden.record_revoke(number)
            return {"badges": floored(session.badges.counts()), "revoked": done}
        return {"badges": floored(session.badges.counts()), "found": session.badges.find(number)}


# -- The hosted demo's password (BELONG_PASSWORD) ------------------------------------------------

COOKIE = "belong_session"
SIGNED_IN_FOR = 30 * 24 * 3600  # seconds
# The demo's password covers the demo alone (route_kind "demo": /demo and /demo/..., and the /api/... actions but
# Stripe's webhook); of those only its own sign-in page opens without it. The account site's paths (route_kind
# "product") never ask for it: each has its own sign-in (TRUST.md #127).
OPEN_PATHS = {"/demo/login"}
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
STRICT_SCRIPT_PAGES = {"/demo/admin", "/demo/badges", "/staff", "/oauth/authorize", "/puzzle", "/", "/badges"}
# The account site's pages (the account page, Belong staff's page) and Belong's sign-in and consent page for an AI: no
# inline script and never framed by anyone, themselves included (a click on Delete, Disconnect or Connect must be the
# person's own, on Belong's page).
FRAMELESS_PAGES = {"/oauth/authorize", "/puzzle", "/", "/staff", "/badges"}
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
    """Only one of the demo's own paths (never another site, never the account site) after the demo's sign-in."""
    ok = target.startswith(("/demo", "/api/")) and not target.startswith("//") and "\\" not in target
    return target if ok and (target == "/demo" or target.startswith(("/demo/", "/demo?", "/api/"))) else "/demo"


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
    def handle_one_request(self):
        """One request, its whole answer written into memory first and sent to the socket only once its handler has
        returned, after every hold of a session's lock has unwound: a client that stops reading can stall only its
        own connection, never everyone else's requests or matching."""
        sock, self.wfile = self.wfile, io.BytesIO()
        try:
            super().handle_one_request()
        finally:
            out, self.wfile = self.wfile.getvalue(), sock
            if out:
                try:
                    sock.write(out)
                    sock.flush()
                except OSError:
                    self.close_connection = True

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

    def _from_site(self) -> bool:
        """The website's own pages (its account page): Origin exactly the website's, and Sec-Fetch-Site, when sent,
        same-site (signin.account_origin_ok, as the /auth routes take it)."""
        return self.headers.get("Origin") == site_origin() and signin.account_origin_ok(
            self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site"), self._origin(), site_origin())

    def _same_origin(self) -> bool:
        """Stricter than _cross_site, for Belong staff's person tools: Sec-Fetch-Site (same-origin) or Origin (this
        server's own) must be there and say so; a request with neither is refused, cookie or not."""
        return same_origin_ok(self.headers.get("Sec-Fetch-Site"), self.headers.get("Origin"), self._origin())

    def _browser(self, session: DemoSession) -> Browser:
        """This request's browser (kept accounts), whose cookies go out with the reply: on the account site (APP) an
        AccountBrowser, with passkeys for the shared relying party (_app_rp)."""
        cls = AccountBrowser if session is APP else Browser
        self._who = cls(session, self.headers.get("Cookie", ""), self._secure(), self._peer())
        self._who.rp = self._app_rp() if session is APP else self._rp()
        self._who.issuer = self._issuer()
        return self._who

    def _app_rp(self):
        """(rpId, (origins...)) for passkeys on the account site: the relying party BELONG_RP_ID (else belong.one on the
        hosted server, the name itself on this computer), which this request's name must be or end with, and the exact
        origins whose pages may use it: the app's own and the website's (site_origin). None where passkeys can't work."""
        own = self._rp()
        if own is None:
            return None
        name, origin = own
        rp = os.environ.get("BELONG_RP_ID", "").strip().lower() or ("belong.one" if _env_list("BELONG_HOSTS") else name)
        if not (name == rp or name.endswith("." + rp)):
            rp = name
        return rp, (origin, site_origin())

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
        """The demo's password, for a demo path (the caller sends only those here)."""
        if path in OPEN_PATHS or _authorized(self.headers.get("Cookie", "")):
            return False
        if self.command == "GET" and not path.startswith("/api/"):
            from urllib.parse import quote
            self.send_response(303)
            self.send_header("Location", "/demo/login?next=" + quote(self.path, safe="/"))
            self.end_headers()
        else:
            # Read (and drop) any body first: answering before it's read can cut the connection
            # before the answer arrives.
            length = self._body_length()
            if length and length <= MAX_BODY:
                self.rfile.read(length)
            self._json(401, {"error": "This demo needs its password. Sign in at /demo/login."})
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
        """303 to that address, with the cookies this request set (an account session, Google's flow cookies)."""
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        who = getattr(self, "_who", None)
        for cookie in (who.cookies if who is not None else ()):
            self.send_header("Set-Cookie", cookie)
        for cookie in getattr(self, "_extra_cookies", ()):
            self.send_header("Set-Cookie", cookie)
        self._extra_cookies = []
        self.end_headers()

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        path = self.path.split("?")[0]
        # a chat link's window and its reads (TRUST.md #166), and the web app's chat window: never framed, no inline script
        talk = path.startswith("/talk/") or chat_window(path) is not None
        strict = path in STRICT_SCRIPT_PAGES
        for header, value in SECURITY_HEADERS.items():
            if header == "Content-Security-Policy":
                value = FRAMELESS_CSP if path in FRAMELESS_PAGES or talk else ADMIN_CSP if strict else value
            self.send_header(header, value)
        if path in FRAMELESS_PAGES or talk:
            self.send_header("X-Frame-Options", "DENY")
        cors = self._cors_origin(path)
        if cors is not None:
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Access-Control-Expose-Headers", "WWW-Authenticate")
            self.send_header("Vary", "Origin")
        elif (path.startswith("/auth/") or site_me(path)) and self.headers.get("Origin") == site_origin():
            # The website's sign-in and account pages read every answer of these routes, refusals too; its exact
            # origin only, with credentials, never "*" (TRUST.md #129, #130).
            self.send_header("Access-Control-Allow-Origin", site_origin())
            self.send_header("Access-Control-Allow-Credentials", "true")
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

    def _where(self, path: str):
        """(route kind, whether it answers on this name) for a request already past _refuse_host."""
        kind, host = route_kind(path), self._host()
        if kind == "static":
            return kind, True
        if kind in ("demo", "old"):
            return kind, demo_here(host)
        if kind == "product":
            return kind, product_here(host)
        return None, False

    def do_GET(self):
        path = self.path.split("?")[0]
        if self._refuse_host():
            return
        kind, here = self._where(path)
        if kind == "static":
            if path.startswith("/ds/"):
                return self._design_file(path.removeprefix("/ds/"))
            if path.startswith("/tour/"):
                route = TOUR_FILES.get(path)
                if route is None or not route[0].is_file():
                    return self.send_error(404)
                return self._send(200, route[0].read_bytes(), route[1])
            route = PRODUCT_FILES[path]
            return self._send(200, route[0].read_bytes(), route[1])
        if kind == "old" and here:
            query = self.path[len(path):]
            self.send_response(308)
            self.send_header("Location", "/demo" + path + query)
            self.end_headers()
            return
        if not here:
            if path == "/" and demo_here(self._host()):  # a name only the demo answers on
                return self._redirect("/demo")
            return self.send_error(404)
        if kind == "product":
            return self._product_get(path)
        if self._locked_out(path):
            return
        return self._demo_get(path)

    def _demo_get(self, path: str):
        """The demo's GETs (behind its password): its pages under /demo and its /api/... reads, on SESSION."""
        if path == "/demo/login":
            if _authorized(self.headers.get("Cookie", "")):  # signed in already, or no password set
                return self._redirect(_safe_next(self._query().get("next", "/demo")))
            return self._login_page(next_path=self._query().get("next", "/demo"))
        if path == "/api/state":
            phone = self._query().get("phone")
            with SESSION.lock:
                _match_if_due(SESSION)
                # A single-phone page (a phone of its own, or a taken-over person): just that phone, without the
                # presenter's view and its leak audit. With kept accounts, only what this browser holds (view).
                who = self._browser(SESSION) if SESSION.store is not None else None
                return self._json(*view(SESSION, who, phone))
        if path == "/api/channel":
            if not channel_route_on(SESSION):  # off (switches.channel_on): as an unknown route
                return self.send_error(404)
            q = self._query()
            with SESSION.lock:
                _match_if_due(SESSION)
                SESSION.channel.sync()
                who = self._browser(SESSION) if SESSION.store is not None else None
                if q.get("phone") is not None:
                    slot = who.phone_slot(q["phone"]) if who is not None else q["phone"]
                    mine = phone_address(SESSION, slot)
                    if mine is None:
                        return self._json(404, {"error": "That phone has no confirmed address."})
                    return self._json(200, inbox(SESSION, mine, who))
                if not channel_address(q.get("address")):
                    return self._json(400, {"error": "Give an address."})
                return self._json(200, inbox(SESSION, q["address"], who))
        if path in ("/api/admin", "/api/admin/badges"):
            if self._query().get("phone") is not None:
                return self._json(403, {"error": "The admin panel is for the presenter only."})
            if path == "/api/admin":
                # The demo's numbers alone: Belong staff's person tools are on the account site (/staff), never here.
                return self._json(200, {**admin_state(), "people": {"on": False, "signed_in": False}})
            return self._json(200, admin_badges())
        if path == "/api/badges":
            return self._badges(self._query().get("phone"), None)
        if path == "/api/demo":
            # What the live demo holds, so the inspector can tell whether its run shows the same people.
            return self._json(200, {"seed": SESSION.seed, "people": SESSION.people, "verify": SESSION.verify_on})
        if path.startswith("/api/trust/"):
            return self._trust_get(path.removeprefix("/api/trust/"))
        if path == "/api/layout":
            # The profile's rows for a kind of match, when the person changes the kind in the editor.
            return self._json(200, SESSION.layout(self._query().get("kind")))
        route = DEMO_FILES.get(path)
        if path == "/demo/channel" and not channel_route_on(SESSION):  # off (switches.channel_on): no such page
            route = None
        if path == "/demo/run.json" and route and not route[0].exists():
            return self._json(503, {"preparing": True})  # the inspector's run is still being built
        if route is None or not route[0].exists():
            return self.send_error(404)
        body = route[0].read_bytes()
        if route[1].startswith(("text/html", "text/javascript")):
            # A page's parts that exist only while text messages and the ID check are on (switches.strip_verify), or
            # only while the message channel is (switches.strip_channel).
            body = switches.strip_channel(switches.strip_verify(body.decode(), SESSION.verify_on),
                                          SESSION.channel_on).encode()
        if path == "/demo/admin":
            body = body.replace(b'src="/nav.js"', b'src="/demo/nav.js"').replace(b'src="/admin.js"',
                                                                              b'src="/demo/admin.js"')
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
            # Whether the Matchmaker AI runs (the trust page says so: without it nothing is matched), on which model and
            # embeddings model. Only which models, never what they were sent or what they answered.
            with SESSION.lock:
                state = SESSION.matchmaker_state()
            embed = (state.get("embedder") or {}).get("model", "") if state["ai"] else ""
            return self._json(200, {"ai": state["ai"], "model": state.get("model", "") if state["ai"] else "",
                                    "embeddings": embed})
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
        if self._refuse_host():
            return
        kind, here = self._where(path)
        if kind not in ("product", "demo") or not here:
            return self._drop_body(404, {"error": NOT_HERE})
        if kind == "product":
            return self._product_post(path)
        if self._locked_out(path):
            return
        return self._demo_post(path)

    def _demo_post(self, path: str):
        """The demo's POSTs (behind its password): its sign-in and its /api/... actions, on SESSION."""
        if self._cross_site():
            return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        if path == "/demo/login":
            return self._login()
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
        if path in ("/api/admin", "/api/admin/badges"):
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
        if path.startswith("/api/channel/"):
            name = path.removeprefix("/api/channel/")
            if name not in CHANNEL_POSTS or not channel_route_on(SESSION) or \
                    not route_on(SESSION, name, VERIFY_CHANNEL, NO_VERIFY_CHANNEL):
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
                out = channel_post(SESSION, name, body, self._query().get("phone"), who)
            except (DemoError, ChannelError) as e:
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
                not route_on(session, path.removeprefix("/api/"), VERIFY_ACTIONS, NO_VERIFY_ACTIONS) or \
                not channel_route_on(session, path.removeprefix("/api/")):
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
        body["_cards"] = False  # the demo's phone draws no chat cards (only the web app's, app_body)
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
            if not (action is ACTIONS["submit"] and result == "unchanged"):  # exactly what is live: nothing new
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
            if action is ACTIONS["submit"] and isinstance(result, str):
                out["result"] = result  # "unchanged": a save of what is already live
            return self._json(200, out)

    # -- the account site (app.belong.one): every route on APP ----------------------------------------------------

    def _no_store(self) -> bool:
        if APP.store is None:
            self._drop_body(503, {"error": NO_ACCOUNTS})
            return True
        return False

    def _page(self, rel: str) -> bytes:
        return switches.strip_verify((WEB / rel).read_text(), APP.verify_on).encode()

    def _product_get(self, path: str):
        """The account site's GETs: the account page (or the website's sign-in page when signed out), what the
        website's sign-in page asks, Google's start and return, the account page's data, Belong staff's page, and the
        person's own AI's paths."""
        if path in OAUTH_OPEN or path.startswith("/oauth/"):
            return self._oauth_get(path)
        if path == "/talk" or path.startswith("/talk/"):
            return self._talk_get(path)
        if path in PRODUCT_FILES and path != "/staff":
            route = PRODUCT_FILES[path]
            if not route[0].is_file():
                return self.send_error(404)
            return self._send(200, route[0].read_bytes(), route[1])
        if self._no_store():
            return
        if path == "/tour-preview":
            if not tour_preview_on():
                return self.send_error(404)
            return self._send(200, self._page("app.html").replace(b'href="https://belong.one/"',
                                                                  f'href="{site_origin()}/"'.encode()), _HTML)
        if path in ("/account", "/pay/return"):
            # The account page is on the website (site/account.html): old links, the web app's Account and Stripe's
            # return come here and go on there, with a Stripe return's own ref (letters, digits, _ and - only) and
            # nothing else of the query.
            q = self._query()
            ref = q.get("pay") if isinstance(q.get("pay"), str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", q.get("pay")) \
                else None
            keep = f"?pay={ref}" + ("&cancel=1" if q.get("cancel") == "1" else "") if ref else ""
            return self._redirect(site_origin() + "/account.html" + keep)
        if path in ("/", "/badges") or chat_window(path):
            with APP.lock:
                who = self._browser(APP)
                who.legacy_bridge()
                found = who.resolve("me")
                signed = found.kind == "account"
                # The chat window only for one of this account's own chats; any other id answers as an unknown route
                # does, so it never says whether that chat exists.
                theirs = signed and (not chat_window(path) or own_chat(APP, found.slot, chat_window(path)))
            if not signed:
                return self._redirect(site_origin() + "/signin.html")
            if not theirs:
                return self.send_error(404)
            if path == "/badges":  # the badge dashboard for this account (DemoSession.badge_issuer decides who may issue)
                page = self._page("badges.html").replace(b'<script src="/demo/nav.js"></script>\n', b"").replace(
                    b'src="/demo/badges.js"', b'src="/badges.js"')
                return self._send(200, page, _HTML)
            if path == "/" or chat_window(path):  # the web app (app.html: no inline script; its data from GET /me/phone)
                return self._send(200, self._page("app.html").replace(b'href="https://belong.one/"',
                                                                      f'href="{site_origin()}/"'.encode()), _HTML)
        if path == "/auth/whoami":
            with APP.lock:
                who = self._browser(APP)
                who.legacy_bridge()
                found = who.resolve("me")
                signed = found.kind == "account"
                # Staff or not decides only whether the website's account menu offers Belong's staff page; this
                # browser's own account alone, never anyone else's.
                staff = bool(signed and APP.store is not None and APP.store.is_staff(found.account))
                rp = who.rp
            return self._json(200, {"signed_in": signed, "staff": staff, "google": GOOGLE is not None,
                                    "verify": APP.verify_on, "passkeys": bool(passkeys.available() and rp is not None)})
        if path == "/auth/google/start":
            return self._google_start()
        if path == "/auth/google/callback":
            return self._google_callback()
        if path == "/me/state":
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if not self._from_site() and fetch_site is not None and fetch_site.strip().lower() != "same-origin":
                return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            with APP.lock:  # (it only reads: matching runs on the ticker, _beat)
                who = self._browser(APP)
                phone = who.resolve("me")
                if phone.kind != "account":
                    return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
                return self._json(200, {"account": account_page(APP, who, phone)})
        if path == "/me/phone":
            return self._app_phone()
        if path == "/me/badges":
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if fetch_site is not None and fetch_site.strip().lower() != "same-origin":
                return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._my_badges(None)
        if path == "/staff" or path.startswith("/staff/api/"):
            with APP.lock:
                who = self._browser(APP)
                staff = _staff_gate(APP, who)
                stale = None
                if staff is None and path == "/staff":
                    # A staff account whose session is past its staff limits (admin_people.SESSION_MAX / SESSION_IDLE):
                    # that session ends, as Log out does, and the page goes to sign in again rather than answering as
                    # an unknown page. Anyone not staff still gets the unknown page, so nothing says the page exists.
                    found = who.resolve("me")
                    if found.kind == "account" and APP.store is not None and APP.store.is_staff(found.account):
                        APP.store.end_session(found.token)
                        APP.challenges.forget(binding=accounts.token_hash(found.token))
                        who.sign_out("me")
                        APP.release(found.account)
                        APP.changes += 1
                        stale = True
            if stale:
                return self._redirect(site_origin() + "/signin.html")
            if staff is None:
                return self.send_error(404)
            if path == "/staff":
                page = self._page("admin.html").replace(b'<script src="/nav.js"></script>', b"").replace(
                    b'src="/admin.js"', b'src="/staff.js"').replace(b'<p class="eyebrow">Presenter only</p>',
                                                                  b'<p class="eyebrow">Belong staff</p>')
                return self._send(200, page, _HTML)
            name = path.removeprefix("/staff/api/")
            if name == "numbers":
                STAFF.allow(staff, "numbers")
                return self._json(200, {**admin_state(APP), "people": {"on": True, "signed_in": True}})
            if name == "badges":
                return self._json(200, admin_badges(APP))
            return self.send_error(404)
        return self.send_error(404)

    # -- a chat link and its window (TRUST.md #166) -------------------------------------------------------------------

    def _talk_cookie(self, wid: str) -> str:
        """A window's own cookie: one per window, so two chat links open in one browser never share one."""
        return ("__Host-" if self._secure() else "") + "belong_talk_" + wid

    def _talk_wid(self, path: str):
        """The window id in /talk/w/<id>[/...], or None."""
        m = re.fullmatch(r"/talk/w/([A-Za-z0-9_-]{16})(/state|/send)?", path)
        return (m.group(1), m.group(2) or "") if m else (None, None)

    def _talk_get(self, path: str):
        """GET /talk/<secret>: the window's page, which changes nothing (a link preview or scanner can't spend it); the
        person's click on it opens the link (POST /talk/open). GET /talk/w/<id>: that window's page. GET
        /talk/w/<id>/state: that one chat, for that window's own cookie only (DemoSession.talk_state)."""
        self._who = None
        wid, rest = self._talk_wid(path)
        if wid is not None and rest == "/state":
            if (self.headers.get("Sec-Fetch-Site") or "same-origin").strip().lower() != "same-origin":
                return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            window = parse_cookies(self.headers.get("Cookie", "")).get(self._talk_cookie(wid))
            with APP.lock:
                out = APP.talk_state(wid, window)
            return self._json(200, out) if out is not None else self._json(410, {"error": "This chat link has ended."})
        if (wid is not None and rest == "") or re.fullmatch(r"/talk/[A-Za-z0-9_-]{43}", path):
            return self._send(200, (WEB / "talk.html").read_bytes(), _HTML)
        return self.send_error(404)

    def _talk_post(self, path: str):
        """POST /talk/open {"link"}: the link's one opening (DemoSession.chat_link_open), from its own page: that window's
        cookie (HttpOnly, SameSite=Strict, no lifetime, so it goes when the browser closes) and its id; a link opened
        before, ended or unknown answers only that it has ended. POST /talk/w/<id>/send {"text"}: a message from that
        window (DemoSession.talk_send). Same origin only."""
        body = self._read_json()
        if body is None:
            return
        if path == "/talk/open":
            with APP.lock:
                opened = APP.chat_link_open(body.get("link") if isinstance(body.get("link"), str) else "")
            if opened is None:
                return self._json(410, {"error": "This chat link has ended."})
            wid, window = opened
            self._extra_cookies = [f"{self._talk_cookie(wid)}={window}; Path=/; HttpOnly; SameSite=Strict"
                                   + ("; Secure" if self._secure() else "")]
            return self._json(200, {"window": wid})
        wid, rest = self._talk_wid(path)
        if wid is None or rest != "/send":
            return self._json(404, {"error": "Not found."})
        window = parse_cookies(self.headers.get("Cookie", "")).get(self._talk_cookie(wid))
        with APP.lock:
            try:
                APP.talk_send(wid, window, body.get("text") if isinstance(body.get("text"), str) else "")
            except DemoError as e:
                return self._json(410 if "ended" in str(e) else 400, {"error": str(e)})
            out = APP.talk_state(wid, window)
        return self._json(200, out) if out is not None else self._json(410, {"error": "This chat link has ended."})

    def _product_post(self, path: str):
        """The account site's POSTs: Stripe's webhook and the person's own AI's paths (their own checks), the sign-in
        and sign-up routes the website's page calls (/auth/...: its exact origin or the app's own), the account page's
        changes (/me/...: the app's own origin only) and Belong staff's tools (/staff/api/...)."""
        if path == STRIPE_WEBHOOK:
            return self._stripe_webhook()
        if path in ("/mcp", "/mcp/", "/oauth/register", "/oauth/token", "/oauth/revoke"):
            return self._oauth_post(path)  # called by an AI's servers: no cookie is ever read here
        if path == "/talk/open" or path.startswith("/talk/w/"):
            if not self._same_origin():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._talk_post(path)
        if path == "/puzzle/solve":
            if not self._same_origin():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._puzzle_solve()
        if path.startswith("/oauth/flow/"):
            if self._cross_site():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._flow_post(path.removeprefix("/oauth/flow/"))
        if path.startswith("/auth/"):
            if not signin.account_origin_ok(self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site"),
                                            self._origin(), site_origin()):
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            if self._no_store():
                return
            return self._auth_post(path.removeprefix("/auth/"))
        if path == "/me/tour/concierge":
            if not self._same_origin():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            return self._tour_concierge()
        if path == "/me/proof":
            if not self._same_origin():
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            if self._no_store():
                return
            return self._proof_upload()
        if path.startswith("/me/"):
            if not (self._same_origin() or (site_me(path) and self._from_site())):
                return self._drop_body(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            if self._no_store():
                return
            return self._me_post(path.removeprefix("/me/"))
        if path.startswith("/staff/api/"):
            # Anyone but a fresh staff session gets exactly an unknown route's answer, before anything else is said.
            body = self._read_json()
            if body is None:
                return
            staff = None
            if APP.store is not None:
                with APP.lock:
                    staff = _staff_gate(APP, self._browser(APP))
            name = path.removeprefix("/staff/api/")
            if staff is None or name not in STAFF_POSTS or not route_on(APP, name, VERIFY_STAFF, set()):
                return self._json(404, {"error": NOT_HERE})
            if not self._same_origin():
                return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
            try:
                if name in ("numbers", "badges", "banned"):
                    STAFF.allow(staff, name)
                    if name == "numbers":
                        return self._json(200, admin_post(body, APP))
                    if name == "badges":
                        return self._json(200, admin_badges_post(body, APP))
                    return self._json(200, admin_banned_post(body, APP))
                return self._json(*staff_post(APP, name, body, staff))
            except admin_people.Refused as e:
                return self._json(e.code, {"error": str(e)})
            except DemoError as e:
                return self._json(400, {"error": str(e)})
        return self._drop_body(404, {"error": NOT_HERE})

    # -- the web app (app.belong.one/): its own view and its phone's actions, for the signed-in account ------------

    def _app_view(self, session: DemoSession, who, phone, light: bool = False):
        """(the view, its version) of this signed-in account's own phone for the web app, as the Warden lets it out
        (exit_app_view), or None. light: read without effects (a hidden tab's poll), so nothing is worked out or spent
        because it was read; "holder" is left out. Kept for the audit (leaks A26). Lock held."""
        raw = session.phone_state(phone.slot, effects=not light)
        view = {k: v for k, v in raw.items() if k not in ("holder", "taken_over")}
        out = session.warden.exit_app_view(view, phone.slot, phone.account, session.account_of.get)
        if out is None:
            return None
        st = session.slots[phone.slot]
        session.keep_received(st, out, "web app", app=True, account=phone.account,
                              account_of_slot=session.account_of.get(phone.slot))
        return out, hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode()).hexdigest()[:32]

    def _app_phone(self):
        """GET /me/phone[?light=1]: the signed-in account's own phone view for the web app ({"phone", "version"}). It
        only reads: matching and the audit run on the ticker (_beat), never inside a request. Only from Belong's own
        pages, signed in."""
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site is not None and fetch_site.strip().lower() != "same-origin":
            return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        light = self._query().get("light") == "1"
        with APP.lock:
            who = self._browser(APP)
            phone = who.resolve("me")
            if phone.kind != "account":
                return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
            if not APP_LIMITS.allow([("poll", phone.account)]):
                return self._json(429, {"error": connected.TOO_MANY})
            found = self._app_view(APP, who, phone, light)
        if found is None:
            return self._json(500, {"error": "Belong couldn't show that safely."})
        return self._json(200, {"phone": found[0], "version": found[1]})

    def _app_do(self, name: str, body: dict):
        """POST /me/do/<action>: one of the phone's own actions (APP_PHONE_ACTIONS) for the signed-in account, its slot
        the session's own (whatever the body says), within the connected AIs' limits; the reply is the new view. Any
        other name answers as an unknown route does, signed in or not."""
        action = app_action(name)
        if action is None:
            return self._json(404, {"error": NOT_HERE})
        session = APP
        with session.lock:
            who = self._browser(session)
            phone = who.resolve("me")
            if phone.kind != "account":
                return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
            if not APP_LIMITS.allow([("any", phone.account), ("write", phone.account)]):
                return self._json(429, {"error": connected.TOO_MANY})
            body = app_body(body, phone.slot, who.peer)  # the account's own slot, never the body's
        try:
            if action in UNLOCKED:
                result = action(session, body)  # takes the session lock itself, around the slow agent call
            else:
                with session.lock:
                    result = action(session, body)
        except DemoError as e:
            return self._json(400, {"error": str(e)})
        with session.lock:
            session.changes += 1
            session.persist_accounts()
            found = self._app_view(session, who, phone)
        _nudge()  # the ticker's next beat comes now (still no sooner than MATCH_EVERY after a run)
        if found is None:
            return self._json(500, {"error": "Belong couldn't show that safely."})
        return self._json(200, {"phone": found[0], "version": found[1],
                                "result": result if isinstance(result, (str, int, bool)) else None})

    def _auth_post(self, name: str):
        """/auth/<name>, from the website's sign-in page or the app's own: sign in, sign up, the puzzles, the username
        check, a pending Google sign-up, and signing in with a passkey. Answers carry the website's CORS headers (_send),
        errors too, so its page can read them."""
        length = self._body_length()
        if length is None or length > AUTH_BODY_MAX:
            return self._drop_body(413, {"error": "Request too large."})
        body = self._read_json()
        if body is None:
            return
        with APP.lock:
            who = self._browser(APP)
        try:
            if name == "signin":
                return self._json(200, auth_signin(APP, who, body))
            if name == "signup":
                pending = None
                if body.get("via") == "google":
                    pending = google_pending(who.jar.get(self._g_cookie("gp")), take=False)
                    if pending is None:
                        raise Refused(400, "That Google sign-in ran out. Start again.")
                if body.get("username") is not None and not CHECKS.allow(  # the username check's own limit
                        who.peer, "p:" + hashlib.sha256(who.pre().encode()).hexdigest()):
                    raise Refused(429, usernames.Checks.REFUSED)
                out = auth_signup(APP, who, body, pending)
                if pending is not None:
                    google_pending(who.jar.get(self._g_cookie("gp")), take=True)
                    who._cookie(self._g_cookie("gp"), "", 0)
                return self._json(200, out)
            if name == "puzzle":
                with APP.lock:
                    if body.get("for") == "signup":
                        if APP.verify_on:
                            return self._json(404, {"error": NOT_HERE})
                        return self._json(200, {"puzzle": APP.signup_puzzle()})
                    return self._json(200, {"puzzle": SIGNIN_POW.challenge(APP.ai_now())})
            if name == "pending":
                found = google_pending(who.jar.get(self._g_cookie("gp")))
                return self._json(200, {"pending": found is not None})
            if name == "username":
                if not CHECKS.allow(who.peer, "p:" + hashlib.sha256(who.pre().encode()).hexdigest()):
                    raise Refused(429, usernames.Checks.REFUSED)
                with APP.lock:
                    return self._json(200, {"username": APP.username_answer(body.get("username"))})
            if name == "sms_start":
                if not APP.verify_on:
                    return self._json(404, {"error": NOT_HERE})
                with APP.lock:
                    asker = "app:" + hashlib.sha256(who.pre().encode()).hexdigest()[:32]
                    return self._json(200, {"code": APP.sms_start(None, body.get("number"), asker=asker)["code"]})
            if name == "logout":
                # The website's account menu: this browser's own session ends (as the account page's Log out), and
                # nothing else; signed out already, nothing to do.
                with APP.lock:
                    found = who.resolve("me")
                    if found.kind == "account" and APP.store is not None:
                        APP.store.end_session(found.token)
                        APP.challenges.forget(binding=accounts.token_hash(found.token))
                        who.sign_out("me")
                        APP.release(found.account)
                        APP.changes += 1
                        APP.persist_accounts()
                return self._json(200, {"signed_in": False})
            if name in ("passkey/options", "passkey/finish"):
                if not passkeys.available():
                    raise Refused(503, PASSKEYS_OFF)
                with APP.lock:
                    return self._json(200, self._passkey_signin(who, name, body))
        except Refused as e:
            return self._json(e.code, {"error": str(e)})
        except passkeys.PasskeyError as e:
            return self._json(400, {"error": str(e)})
        except DemoError as e:
            return self._json(400, {"error": str(e)})
        return self._json(404, {"error": NOT_HERE})

    def _passkey_signin(self, who: AccountBrowser, name: str, body: dict) -> dict:
        """Signing in with a passkey on the account site (lock held): a discoverable ceremony for the shared relying
        party, bound to this browser's cookie from before signing in."""
        if who.rp is None:
            raise Refused(400, PASSKEYS_NEED)
        rp_id, origins = who.rp
        binding = who.pre_binding("me")
        if name == "passkey/options":
            c = _issued(APP.challenges.issue("signin", binding, rp_id, origins, passkeys.OFFERED, None))
            return {"passkey": accounts.signin_options(c)}
        raw_id, client_raw, auth_raw, signature, handle = _answer(
            body, ("clientDataJSON", "authenticatorData", "signature", "userHandle"))
        c = _ceremony(who, client_raw, "signin", binding)
        row = _signed_assertion(who, c, raw_id, client_raw, auth_raw, signature, handle, None)
        who.signed_in(row["id"])
        APP.changes += 1
        return {"next": "/"}

    def _tour_concierge(self):
        """POST /me/tour/concierge: the tour's Concierge (tour_agent, TRUST #135). The person's own model agent answers
        about the tour's sample, which the browser sends with each message and gets back with the changes to make to its
        own copy; nothing of the account changes but its day's agent use. For a signed-in account (within its limits,
        one turn at a time, each listing turn only while it isn't paused, its use counted against its plan and every
        model call recorded as its own agent's are: DemoSession._agent_call), or the local tour preview
        (tour_preview_on). With no model agent, {"reply": None}."""
        body = self._read_json()
        if body is None:
            return
        st, key = None, "preview"
        with APP.lock:
            who = self._browser(APP)
            phone = who.resolve("me")
            if phone.kind == "account":
                if not APP_LIMITS.allow([("any", phone.account), ("write", phone.account)]):
                    return self._json(429, {"error": connected.TOO_MANY})
                st, key = APP._signed_up(phone.slot), phone.account
                try:
                    APP._hold_if_paused(st)
                except DemoError as e:
                    return self._json(400, {"error": str(e)})
            elif not tour_preview_on():
                return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
            if key in _TOUR_BUSY:
                return self._json(429, {"error": "Your agent is still replying."})
            _TOUR_BUSY.add(key)
            llm = APP.llm
        call = check = None
        if st is not None:
            def call(fn, *a, **kw):
                return APP._agent_call(st, fn, *a, **kw)

            def check():
                with APP.lock:
                    return plans.notice(st.plan, "paused", st.own_tokens) if APP._paused(st) else None
        meter = None
        try:
            with usage.metering() as meter:
                out = tour_agent.turn(llm, body.get("sample"), body.get("text"), body.get("context"), call, check)
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        finally:
            with APP.lock:
                _TOUR_BUSY.discard(key)
                if st is not None and meter is not None:
                    APP._charge(st, meter.tokens, st.main_chat)  # its plan's notice where the Concierge's turns put it
        return self._json(200, out)

    def _proof_upload(self):
        """POST /me/proof, from the web app's own page only: {"ref", "photo": a data URL of an image or null, "id_photo": a
        data URL of an identity document's photo or null (a badge whose two document kinds are needed together:
        badges.two_slots), "link": the https link to their own public profile or null (a badge proven by a code on one), "text": a
        line or null, "answers": refused for every badge, as no public badge is proven by answers (badges.RETIRED_KINDS)}, the signed-in account's proof for its own application (DemoSession.badge_proof), in a body of at
        most PROOF_BODY_MAX (the only route that takes more than MAX_BODY). Decoded here and handed on in memory: never
        written to disk or logged, never in an answer. The reply is the new view."""
        length = self._body_length()
        if length is None:
            return self._json(400, {"error": "Bad request: Content-Length"})
        if length > PROOF_BODY_MAX:
            return self._json(413, {"error": badges_module.PROOF_PROBLEMS["photo"]})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json(400, {"error": "Bad request."})
        photo, mime = proof_photo(body.get("photo"))
        id_photo, id_mime = proof_photo(body.get("id_photo"))
        if photo is False or id_photo is False:
            return self._json(400, {"error": badges_module.PROOF_PROBLEMS["photo"]})
        session = APP
        with session.lock:
            who = self._browser(session)
            phone = who.resolve("me")
            if phone.kind != "account":
                return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
            if not APP_LIMITS.allow([("any", phone.account), ("write", phone.account)]):
                return self._json(429, {"error": connected.TOO_MANY})
            try:
                answers = body.get("answers")
                link = body.get("link")
                session.badge_proof(phone.slot, body.get("ref"), photo, mime, body.get("text"),
                                    answers if isinstance(answers, list) else None, id_photo, id_mime,
                                    link if isinstance(link, str) else None)
            except DemoError as e:
                return self._json(400, {"error": str(e)})
            finally:
                body = photo = id_photo = answers = link = None  # the request's own copy of the proof goes now
            session.changes += 1
            found = self._app_view(session, who, phone)
        if found is None:
            return self._json(500, {"error": "Belong couldn't show that safely."})
        return self._json(200, {"phone": found[0], "version": found[1], "result": None})

    def _me_post(self, name: str):
        """/me/<name>: the account page's changes, each for this browser's own signed-in account, the reply its new
        state ({"account": ...})."""
        body = self._read_json()
        if body is None:
            return
        session = APP
        if name.startswith("do/"):
            return self._app_do(name.removeprefix("do/"), body)
        if name == "badges":
            return self._my_badges(body)
        if name in ("plan/subscribe", "plan/end", "plan/return", "plan/verify"):
            if session.payments is None:
                return self._json(400, {"error": payments.NOTHING})
            action = {"plan/subscribe": "subscribe", "plan/end": "end_plan", "plan/return": "pay_return",
                      "plan/verify": "get_verified"}[name]
            if action == "get_verified" and not session.verify_on:
                return self._json(404, {"error": NOT_HERE})
            return self._pay_post(action, {**body, "slot": "me"}, None, session)
        with session.lock:
            who = self._browser(session)
            phone = who.resolve("me")
            state = lambda: {"account": account_page(session, who, who.resolve("me"))
                             if who.resolve("me").kind == "account" else None}
            if phone.kind != "account":
                return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
        try:
            if name == "password":
                return self._json(200, {**self._me_password(who, phone, body), **state()})
            with session.lock:
                if name == "logout":
                    session.store.end_session(phone.token)
                    session.challenges.forget(binding=accounts.token_hash(phone.token))
                    STAFF.forget(accounts.token_hash(phone.token))
                    who.sign_out()
                    session.changes += 1
                    return self._json(200, {"account": None, "next": site_origin() + "/signin.html"})
                if name == "logout_all":
                    session.store.end_all(phone.account)
                    session.challenges.forget(account_id=phone.account)
                    who.sign_out()
                    session.changes += 1
                    return self._json(200, {"account": None, "next": site_origin() + "/signin.html"})
                if name == "delete":
                    if body.get("confirm") is not True:
                        raise Refused(400, "Confirm that you want to delete your account.")
                    if not (who.fresh(phone) or session.challenges.confirmed(accounts.token_hash(phone.token),
                                                                             phone.account)):
                        raise Refused(403, "Sign in again to delete your account.")
                    session.delete_account(phone.slot)
                    who.sign_out()
                    sweep_soon(session)
                    session.changes += 1
                    return self._json(200, {"account": None, "deleted": True, "next": site_origin() + "/signin.html"})
                if name == "disconnect_ai":
                    session.disconnect_ai(phone.slot, body.get("id"))
                elif name == "name":
                    session.update_profile(phone.slot, body.get("name"))
                elif name == "username":
                    if not CHECKS.allow(who.peer, "s:" + accounts.token_hash(phone.token)):
                        raise Refused(429, usernames.Checks.REFUSED)
                    session.set_username(phone.slot, body.get("username"))
                elif name.startswith("passkey/") and name.removeprefix("passkey/") in (
                        "register/options", "register/finish", "confirm/options", "confirm/finish", "remove"):
                    if not passkeys.available():
                        raise Refused(503, PASSKEYS_OFF)
                    extra = passkey_action(session, who, phone, name.removeprefix("passkey/"), body)
                    session.changes += 1
                    session.persist_accounts()
                    return self._json(200, {**extra, **state()})
                elif name.startswith("badge/") and name.removeprefix("badge/") in ("preview", "accept", "decline",
                                                                                    "leave", "confirm"):
                    action = ACTIONS["badge_" + name.removeprefix("badge/")]
                    result = action(session, {**body, "slot": phone.slot, "_peer": who.peer})
                    session.changes += 1
                    session.persist_accounts()
                    return self._json(200, {**({"badge": result} if name == "badge/preview" else {}), **state()})
                else:
                    return self._json(404, {"error": NOT_HERE})
                session.changes += 1
                session.persist_accounts()
                return self._json(200, state())
        except Refused as e:
            return self._json(e.code, {"error": str(e)})
        except passkeys.PasskeyError as e:
            return self._json(400, {"error": str(e)})
        except (DemoError, StoreError) as e:
            return self._json(400, {"error": str(e)})

    def _me_password(self, who: AccountBrowser, phone: accounts.Phone, body: dict) -> dict:
        """Change the password (the current one first), or add one to an account that has none (its sign-in address
        too, if it has none; on any live session of an account with no password, as the account page asks first).
        Every other session ends, and this one gets a new token."""
        session = APP
        key = session._account_key or b""
        with session.lock:
            stored = session.store.password_hash_of(phone.account)
            facts = session.store.login_facts(phone.account) or {}
            username = session.store.username_of(phone.account) or ""
        if body.get("new") != body.get("again"):
            raise Refused(400, signin.TWICE)
        address = facts.get("login_email")
        if stored is not None:
            # The same limits as signing in (auth_signin), read before the guess is checked: a session held by someone
            # else can't try passwords without end, and the sign-in page's count and this one are one count.
            lk = signin.login_key(key, address or "")
            if SIGNIN_LIMITS.paused(lk, who.peer):
                raise Refused(429, signin.PAUSED)
            if not signin.check_password(body.get("current"), stored, key):
                SIGNIN_LIMITS.failed(lk, who.peer)
                raise Refused(401, "That isn't your current password.")
            SIGNIN_LIMITS.succeeded(lk, who.peer)
        elif not address:
            address = signin.normal_email(body.get("email"))
            problem = signin.email_problems(address)
            if problem:
                raise Refused(400, problem)
        problems = signin.password_problems(body.get("new"), address or "", username)
        if problems:
            raise Refused(400, problems[0])
        new = signin.hash_password(body["new"], key)
        with session.lock:  # still signed in, and the password still the one checked: a log out or change meanwhile wins
            if session.store.session_made(phone.token) is None:
                raise Refused(401, "Sign in first.")
            if session.store.password_hash_of(phone.account) != stored:
                raise Refused(409, "Your password changed meanwhile. Reload and try again.")
            if not facts.get("login_email"):
                lk = signin.login_key(key, address)
                if session.store.find_by_login_key(lk) not in (None, phone.account):
                    raise Refused(400, signin.EMAIL_TAKEN)
                session.store.set_login(phone.account, address, lk)
            session.store.set_password(phone.account, new, session._real_now())
            session.store.end_others(phone.account, phone.token)
            who.signed_in(phone.account)
            session.changes += 1
        return {"changed": True}

    def _g_cookie(self, kind: str) -> str:
        return ("__Host-" if self._secure() else "") + {"g": "belong_g", "gp": "belong_gp"}[kind]

    def _g_set(self, kind: str, value: str, seconds: int) -> None:
        self._extra_cookies = list(getattr(self, "_extra_cookies", ())) + [
            f"{self._g_cookie(kind)}={value}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Lax"
            + ("; Secure" if self._secure() else "")]

    def _google_start(self):
        """GET /auth/google/start?to=dashboard|flow[&back=/oauth/authorize?...]: a top-level navigation from Belong's
        own pages, the website or a typed address (never from another site), to Google with a fresh state, nonce and
        PKCE challenge bound to a cookie of this browser's own."""
        if GOOGLE is None:
            return self.send_error(404)
        if (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        q = self._query()
        to = "flow" if q.get("to") == "flow" else "dashboard"
        back = q.get("back") if to == "flow" else None
        if back is not None and not (back.startswith("/oauth/authorize?") and "\\" not in back and len(back) < 4000):
            back = None
        started = google_start(self._peer(), to, back)
        if started is None:
            return self._json(429, {"error": signin.PAUSED})
        state, nonce, challenge, cookie = started
        self._g_set("g", cookie, GOOGLE_FLOW_SECONDS)
        url = GOOGLE.auth_url(self._origin() + "/auth/google/callback", state, nonce, challenge)
        self.send_response(302)
        self.send_header("Location", url)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        for c in self._extra_cookies:
            self.send_header("Set-Cookie", c)
        self._extra_cookies = []
        self.end_headers()

    def _google_callback(self):
        """GET /auth/google/callback?code&state: only with this browser's flow cookie and its state, once and in time;
        the code exchanged and the ID token checked (google_signin), off the session's lock. Then: Google's account
        signs in to the account it belongs to; or, if the verified address is another account's sign-in name, it is
        neither linked nor refused (that account may have typed someone else's address); or a new account is held
        for its details step on the website's sign-in page (GOOGLE_PENDING_SECONDS)."""
        if GOOGLE is None:
            return self.send_error(404)
        q = self._query()
        jar = parse_cookies(self.headers.get("Cookie", ""))
        flow = google_take(jar.get(self._g_cookie("g")), q.get("state"))
        self._g_set("g", "", 0)
        fail = site_origin() + "/signin.html#google-failed"
        if flow is None or q.get("error") or not q.get("code"):
            return self._redirect(fail)
        try:
            sub, email = GOOGLE.exchange(q["code"], flow["verifier"], self._origin() + "/auth/google/callback",
                                         flow["nonce"])
        except signin.SigninError:
            return self._redirect(fail)
        except Exception as e:  # never Google's answer, a code or a token in the words
            print(f"A Google sign-in failed: {type(e).__name__}", file=sys.stderr, flush=True)
            return self._redirect(fail)
        key = APP._account_key or b""
        gk = signin.google_key(key, sub)
        back = flow.get("flow") or site_origin() + "/"  # signed in: back to the website, its menu now the account's
        with APP.lock:
            who = self._browser(APP)
            account_id = APP.store.find_by_google(gk)
            if account_id is not None and APP.store.get(account_id) is not None:
                who.signed_in(account_id)
                self._g_set("gp", "", 0)
                APP.changes += 1
                return self._redirect(back)
        self._g_set("gp", google_pending_hold({"google_key": gk, "email": email}), GOOGLE_PENDING_SECONDS)
        return self._redirect(back if flow.get("flow") else site_origin() + "/signin.html#finish")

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
        """The website's preflight for the account site's sign-in routes (its exact origin only), and the dev-only one
        (BELONG_MCP_ORIGINS, for the MCP Inspector on this computer); refused otherwise."""
        path = self.path.split("?")[0]
        if self._refuse_host():
            return
        if (path.startswith("/auth/") or site_me(path)) and self.headers.get("Origin") == site_origin() and \
                product_here(self._host()):
            self._extra_headers = [("Access-Control-Allow-Methods", "GET, POST"),
                                   ("Access-Control-Allow-Headers", "Content-Type"), ("Access-Control-Max-Age", "600")]
            return self._send(204, b"", "text/plain; charset=utf-8")
        if self._cors_origin(path) is None:
            return self._json(403, {"error": "Not from here."})
        self._extra_headers = [("Access-Control-Allow-Methods", "GET, POST"),
                               ("Access-Control-Allow-Headers", "Authorization, Content-Type, MCP-Protocol-Version, "
                                                                "Mcp-Method, Mcp-Name"),
                               ("Access-Control-Max-Age", "600")]
        return self._send(204, b"", "text/plain; charset=utf-8")

    def _auth_page(self, code: int = 200, request: str = "", error: str = "") -> None:
        page = switches.strip_verify((WEB / "authorize.html").read_text(), APP.verify_on)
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
        if issuer is None or APP.oauth is None or path == "/.well-known/openid-configuration":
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
        if APP.oauth is None:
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
            key, cookie = APP.oauth.authorize(params, issuer, self._peer())
        except oauth.PageError as e:
            return self._auth_page(400, error=str(e))
        except oauth.RedirectError as e:
            with APP.lock:
                url = APP.ai_error_redirect(e.url, params.get("redirect_uri"), issuer, params.get("state"))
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
        if step not in FLOW_STEPS or not route_on(APP, step, VERIFY_FLOW, NO_VERIFY_FLOW):
            return self._json(404, {"error": "No such step."})
        if step == "approve" and not self._same_origin():
            return self._json(403, {"error": "Refused: this request didn't come from Belong's own pages."})
        if APP.oauth is None:
            return self._json(503, {"error": NO_ACCOUNTS})
        key = body.get("request") if isinstance(body.get("request"), str) else ""
        secure = self._secure()
        cookie = parse_cookies(self.headers.get("Cookie", "")).get(flow_cookie(key, secure)) if key else None
        pending = APP.oauth.pending(key, cookie)
        if pending is None:
            return self._json(400, {"error": oauth.EXPIRED})
        if not _flow_allowed(key):
            return self._json(429, {"error": "Too many tries. Wait a minute, then try again."})
        if step in ("signin", "sign_up"):
            # The same sign-in and sign-up as the website's (auth_signin, auth_signup: scrypt off the lock), then this
            # request is bound to the account. A new account here counts towards an AI page's own caps.
            with APP.lock:
                who = self._browser(APP)
            try:
                if step == "signin":
                    auth_signin(APP, who, body)
                else:
                    held = None
                    if body.get("via") == "google":  # looked at now, taken only once the account opens
                        held = google_pending(who.jar.get(self._g_cookie("gp")), take=False)
                        if held is None:
                            raise Refused(400, "That Google sign-in ran out. Start again.")
                    if body.get("username") is not None and not CHECKS.allow(
                            who.peer, "f:" + hashlib.sha256(cookie.encode()).hexdigest()):
                        raise Refused(429, usernames.Checks.REFUSED)
                    auth_signup(APP, who, body, held, front="ai",
                                asker="flow:" + hashlib.sha256(cookie.encode()).hexdigest()[:32])
                    if held is not None:
                        google_pending(who.jar.get(self._g_cookie("gp")), take=True)
                        self._g_set("gp", "", 0)
            except Refused as e:
                return self._json(e.code, {"error": str(e)})
            except DemoError as e:
                return self._json(400, {"error": str(e)})
            with APP.lock:
                phone = who.resolve("me")
                if phone.kind != "account":
                    return self._json(401, {"error": "Sign in first."})
                APP.oauth.bind(key, cookie, phone.account)
            return self._json(200, {"signed_in": True})
        with APP.lock:
            who = self._browser(APP)
            try:
                out = flow_step(APP, who, step, key, cookie, pending, body)
            except passkeys.PasskeyError as e:
                return self._json(400, {"error": str(e)})
            except Refused as e:
                return self._json(e.code, {"error": str(e)})
            except DemoError as e:
                return self._json(400, {"error": str(e)})
            APP.changes += 1
            APP.persist_accounts()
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
        if issuer is None or APP.oauth is None:
            return self._drop_body(404, {"error": NO_HTTPS if issuer is None else NO_ACCOUNTS})
        if path in ("/mcp", "/mcp/"):
            return self._mcp_post(issuer)
        if path == "/oauth/register":
            length = self._body_length()
            if length is None or length > OAUTH_BODY_MAX:
                return self._drop_body(400, {"error": "invalid_client_metadata"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                out = APP.oauth.register(body, self._peer())
            except ValueError:
                return self._oauth_json(400, {"error": "invalid_client_metadata"})
            except oauth.OAuthError as e:
                return self._oauth_json(e.status, e.body())
            return self._oauth_json(201, out)
        try:
            form = self._form()
            if path == "/oauth/revoke":
                APP.oauth.revoke(form)
                return self._oauth_json(200, {})
            return self._oauth_json(200, APP.ai_token(form, issuer, self._peer()))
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
        tools = connected.Tools(APP, ACTIONS, issuer, tick=_nudge)  # a call wakes the ticker (_beat), never runs matching
        status, headers, reply = mcp.handle(
            self.headers, raw, issuer, lambda token: APP.oauth.check_access(token, issuer), tools, oauth.SCOPES,
            allowed, audit=APP.ai_audit_call if APP.ai_audit else None, version=_mcp_version())
        self._extra_headers = list(headers)
        if reply is None:
            return self._send(status, b"", "application/json")
        return self._json(status, reply)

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
        with APP.lock:
            try:
                APP.doors.pow.check(challenge, counter, APP.ai_now())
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

    def _my_badges(self, body) -> None:
        """The account site's badge dashboard (GET with body None, else one action), for this browser's own signed-in
        account on APP, the same as the demo's (_badges): its account able to issue (DemoSession.badge_issuer), what the
        Warden lets out (exit_badge_counts), never a holder, never another issuer's badge."""
        session = APP
        with session.lock:
            who = self._browser(session)
            found = who.resolve("me")
            if found.kind != "account":
                return self._json(401, {"error": "Sign in first.", "signin": site_origin() + "/signin.html"})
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
            session.persist_accounts()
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
                return self._pay_post(name, body, phone, session)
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

    def _pay_post(self, name: str, body: dict, phone, session: DemoSession = None) -> None:
        """get_verified, subscribe, end_plan, a new account's verify, pay_return and pay_gender with Stripe on. The
        browser's phones are resolved with the lock held; Stripe is called off it; only the apply (inside payments.py)
        and opening a new account take it again. The reply is the phone's view plus "payment": where the phone goes
        next (a Stripe address only, checked here too), or what happened."""
        session = APP if session is None else session
        pay = session.payments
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
            back = "/account" if session is APP else f"/demo?phone={label}" if phone is not None and \
                accounts.LABEL.fullmatch(str(label)) else "/demo"
            mine = {p.account for p in who.account_phones().values()}
            token = who.jar.get(cookie_name("signup", who.secure))
            typed = None
            if name == "verify":
                try:
                    who.may_open_account()
                    first, band, gender, _ = session._stated(body.get("name"), body.get("birthday"),
                                                             body.get("gender"))
                    username = session._username_ok(body.get("username"))
                    address = (body.get("channel_address") or "").strip() or None
                    session._address_ok(address)  # only while the message channel is on, and only an address
                    if not isinstance(body.get("pay_ref"), str):
                        who.may_start_signup()
                except DemoError as e:
                    return fail(400, str(e))
                typed = {"name": first, "age_band": band, "gender": gender, "username": username, "channel_address": address}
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
                    reply = self._open_signup(who, label, ref, token, typed, session, body.get("gender")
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

    def _open_signup(self, who: Browser, label, ref, token, typed, session, chosen) -> dict:
        """A new account through Stripe's ID check, opened only here, from the browser that started it (lock held):
        its verified row's derived facts, the facts it typed (held in memory, or typed again after a restart), and its
        gender: the document's, or the one it chose (kept as stated). Signs this browser in under the label."""
        pay = session.payments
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
        except (DemoError, ChannelError) as e:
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
        pay = APP.payments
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
        if not (name == "submit" and result == "unchanged"):  # a save of exactly what is live: nothing new to match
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
                session.sign_up(slot, body.get("door"), body.get("name"), body.get("birthday"), body.get("gender"),
                                body.get("proof"), body.get("channel_address"), asker=asker, username=body.get("username"))
            elif name == "verify":
                session.verify(slot, body.get("name"), body.get("birthday"), body.get("gender"),
                               body.get("channel_address"), body.get("username"))
            elif name == "signup_puzzle":
                return session.signup_puzzle()
            else:
                return session.sms_start(slot, body.get("number"), asker=asker)
        except (DemoError, ChannelError) as e:
            if slot in session.account_of:
                session.delete_account(slot)  # opened, then its address refused: nothing is kept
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


def _due(session: DemoSession, now: float) -> bool:
    """Is a Matchmaker run due: something changed (a listing, an answer, a decision) or its last run sent something,
    and MATCH_EVERY seconds have passed, or IDLE_EVERY have anyway. Lock held."""
    last = _last_match.get(id(session))
    if last is None:
        return True
    changed = last["more"] or _activity(session) != last["seen"]
    return (changed and now - last["at"] >= MATCH_EVERY) or now - last["at"] >= IDLE_EVERY


def _timers(session: DemoSession) -> None:
    """The timers every beat runs first, lock held: the badge batches when due by real time (every 15 minutes; the daily
    update), and Belong's review of public badges and proof checks waiting for it, each on a thread of its own."""
    session.badge_batches()
    session._reviews_soon()
    session._checks_soon()


def _housekeeping(session: DemoSession, now: float) -> None:
    """After a run, lock held: what an agent's turn changed off the lock (a setting, say) kept, and the daily purge and
    the Stripe sweep when due."""
    if session.store is not None:
        session.persist_accounts()
        if now - _last_purge.get(id(session), now - PURGE_EVERY) >= PURGE_EVERY:
            _last_purge[id(session)] = now
            session.purge_accounts()  # expired sessions, and accounts nobody can sign back into
        if session.payments is not None and now - _last_sweep.get(id(session), now - SWEEP_EVERY) >= SWEEP_EVERY:
            _last_sweep[id(session)] = now
            sweep_soon(session)  # Stripe work owed (redactions, cancellations), off the lock


def _match_if_due(session: DemoSession) -> None:
    """The demo's Matchmaker runs on its own, like the real service would, so nobody has to press a button. It runs when
    an open demo page checks in (they poll every few seconds), so nothing runs while nobody is looking, with the lock
    held throughout (the demo's runs are small); and only when something changed or its last run sent something, plus
    once a minute anyway. Call with the session's lock held. Real accounts run on the ticker instead (_beat), with
    matching and the audit computed off the lock."""
    _timers(session)
    now = time.monotonic()
    if not _due(session, now):
        return
    try:
        more = session.run_matchmaker(quiet=True)
    except DemoError:
        more = False  # no demo listings yet
    _last_match[id(session)] = {"at": now, "seen": _activity(session), "more": more}
    if session.real:
        _audit_if_due(session, now)
    _housekeeping(session, now)


def _beat(session: DemoSession) -> None:
    """One beat for real accounts (TRUST.md #131), taking the session's lock itself, phase by phase, so no save, tap or
    page waits behind matching or the audit: under the lock the timers, the due check (as _match_if_due's) and the
    run's start (DemoSession.match_begin: what it reads, the board as a read-only snapshot); without it the
    Matchmaker's own work (match_compute); under it again the run applied through the Warden's checks against the board
    as it is then (match_apply) and the audit's inputs copied (audit_inputs); without it the audit (audit_report). A
    run whose judge answers inline (a stand-in, or tests' run_inline) is computed under the lock as before. Only one run
    and one audit at a time (each lock is only ever tried). A change made while the run computed counts as unseen, so
    the next beat runs again (still no sooner than MATCH_EVERY)."""
    with session.lock:
        _timers(session)
        now = time.monotonic()
        if not _due(session, now):
            return
        if session.matching_busy():
            return  # a run is going already (never two at once)
        try:
            run = session.match_begin(quiet=True)
        except DemoError:  # no listings yet
            run = None
        begin = _activity(session)  # what this run reads
        if run is None:  # nothing to match (or the board isn't only seated accounts'): the rest as after a run
            _last_match[id(session)] = {"at": now, "seen": _activity(session), "more": False}
            _housekeeping(session, now)  # before the audit takes its lock: a failure here never leaves it held
            inputs = _audit_begin(session, now) if session.real else None
        else:
            if not run.off:
                try:
                    session.match_compute(run)
                except BaseException:
                    session.match_abandon(run)
                    raise
    if run is not None:
        if run.off:
            try:
                session.match_compute(run)  # the session's lock released
            except BaseException:
                with session.lock:
                    session.match_abandon(run)
                raise
        with session.lock:
            unseen = _activity(session) != begin  # changed while it computed: its proposals for those were dropped
            more = session.match_apply(run)  # (match_lock let go however it ends)
            _last_match[id(session)] = {"at": now, "seen": begin if unseen else _activity(session), "more": more}
            _housekeeping(session, now)  # before the audit takes its lock: a failure here never leaves it held
            inputs = _audit_begin(session, now) if session.real else None
    if inputs is not None:
        try:
            _audit_end(session, session.audit_report(inputs))  # the session's lock released
        finally:
            session.audit_done(inputs)
            session.audit_lock.release()


def _nudge(session: DemoSession = None) -> None:
    """Something changed for real accounts (a phone's action, a connected AI's tool call): the ticker's next beat comes
    now instead of at the end of its TICK_EVERY wait. Takes no lock and runs nothing; the beat's own due check
    (MATCH_EVERY) still decides whether a run starts."""
    _WAKE.set()


TICK_EVERY = 6  # seconds: the real accounts' ticker (tick_app), so matches arrive while no page is open
_WAKE = threading.Event()  # set by _nudge: the ticker's wait ends early


def tick_app(app: DemoSession = None) -> None:
    """One beat of the real accounts' ticker (_beat on APP, which takes its lock itself, phase by phase), which runs the
    Matchmaker only after a change or once a minute anyway. serve() calls this every TICK_EVERY seconds (sooner after a
    nudge) on a thread of its own; tests call it directly. Never the demo: the demo matches only while one of its pages
    checks in."""
    app = APP if app is None else app
    if not app.real:
        return
    _beat(app)


def _ticker() -> None:
    while True:
        _WAKE.wait(TICK_EVERY)
        _WAKE.clear()
        try:
            tick_app()
        except Exception as e:  # one bad beat never stops the next; never a body or a key in the words
            print(f"The real accounts' ticker will try again: {type(e).__name__}", file=sys.stderr, flush=True)


AUDIT_EVERY = 60  # seconds: the real accounts' independent audit, at most this often, and only after a change
_last_audit: dict = {}  # id(session) -> {"at": when it last ran, "seen": what it had seen}


def _audit_if_due(session: DemoSession, now: float) -> dict | None:
    """The independent audit (leaks.leak_report, through DemoSession._leak_report: A23 to A25 among the rest) over the
    real accounts' live outputs, as the demo's presenter view runs it over the demo's: at most every AUDIT_EVERY
    seconds, and only once something changed since it last ran. Any finding is said on the server's error output as
    counts by audit alone (never what was found: a finding can quote what leaked). Lock held. The report, or None when
    it didn't run."""
    if not session.audit_lock.acquire(blocking=False):
        return None
    try:
        if not _audit_is_due(session, now):
            return None
        report = session._leak_report()
    finally:
        session.audit_lock.release()
    return _audit_end(session, report)


def _audit_is_due(session: DemoSession, now: float) -> bool:
    """Lock held: is the audit due (AUDIT_EVERY, and something changed since it last read)? If so, what it reads now is
    recorded as seen: anything sent after this is in the next audit, which reads the whole record again."""
    seen = (_activity(session), len(session.account_pages), len(session.intros), len(session.warden.receipts))
    last = _last_audit.get(id(session))
    if last is not None and (last["seen"] == seen or now - last["at"] < AUDIT_EVERY):
        return False
    _last_audit[id(session)] = {"at": now, "seen": seen}
    return True


def _audit_begin(session: DemoSession, now: float):
    """Lock held: the audit's inputs (DemoSession.audit_inputs, copies) when it is due and no audit is going, holding
    session.audit_lock until _beat lets it go after the audit; else None."""
    if not session.audit_lock.acquire(blocking=False):
        return None
    try:
        if _audit_is_due(session, now):
            return session.audit_inputs()
    except BaseException:
        session.audit_lock.release()
        raise
    session.audit_lock.release()
    return None


def _audit_end(session: DemoSession, report: dict) -> dict:
    """Say any finding on the server's error output, as counts by audit alone. The report."""
    if not report["ok"]:
        counts = collections.Counter(str(f.get("audit", "?")) for f in report["findings"])
        print("The audit of real accounts found problems: "
              + ", ".join(f"{a} x{n}" for a, n in sorted(counts.items())), file=sys.stderr, flush=True)
    return report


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


# Pre-alpha testing (the owner's choice): this many simulated test people in San Francisco, every last
# name a color ("Sam Fuchsia") so anyone can tell them apart, are added to the real accounts' session on every server,
# the live one included, each time it starts. They are never written to the accounts' database, so they're gone on the
# next start without them. To remove all of them: set this to "" (or delete the file) and deploy; or, without a
# deploy, set BELONG_TEST_PEOPLE=off in the server's .env and restart it. Built by tools/make_test_people.py.
PRE_ALPHA_TEST_PEOPLE = "test_people_sf.json.gz"


def load_test_people(app: DemoSession, host: str, environ=os.environ) -> int:
    """The simulated test people: BELONG_TEST_PEOPLE names a JSON file (.gz too)
    {"people": [{"name", "gender", "birthday", "listing": the body DemoSession.submit takes}]}, "off" turns them off,
    and unset it is the packaged pre-alpha file (PRE_ALPHA_TEST_PEOPLE) while there is one. Added to the real accounts'
    session (DemoSession.add_test_people) and back after every reset, on any server (the owner's choice for pre-alpha
    testing). How many were added."""
    import gzip
    path = (environ.get("BELONG_TEST_PEOPLE") or "").strip()
    if path.lower() == "off":
        print("Test people: off (BELONG_TEST_PEOPLE=off).", flush=True)
        return 0
    if not path:
        packaged = Path(__file__).resolve().parent / PRE_ALPHA_TEST_PEOPLE if PRE_ALPHA_TEST_PEOPLE else None
        if not packaged or not packaged.is_file():
            return 0
        path = str(packaged)
    try:
        raw = Path(path).read_bytes()
        data = json.loads((gzip.decompress(raw) if path.endswith(".gz") else raw).decode("utf-8"))
    except (OSError, ValueError, EOFError) as e:
        print(f"Test people: none added, {path} can't be read ({e.__class__.__name__}).", flush=True)
        return 0
    people = data.get("people") if isinstance(data, dict) else None
    with app.lock:
        added, refused = app.add_test_people(people if isinstance(people, list) else [])
    for name, why in refused:
        print(f"Test person {name} skipped: {why}", flush=True)
    print(f"Test people: {added} simulated people added from {Path(path).name}", flush=True)
    return added


def separation_problems(app: DemoSession = None, demo: DemoSession = None) -> list:
    """What would break the line between real accounts and the demo (TRUST.md #127, #128), in words with no data:
    serve() refuses to start with any."""
    app, demo = APP if app is None else app, SESSION if demo is None else demo
    checks = [(app.real, "the account site's session isn't one of real accounts"),
              (not app.personas, "the account site's session has synthetic people"),
              (app.llm is None or isinstance(app.llm, OpenAIAgent), "real accounts have an agent other than OpenAI's"),
              (app.matcher is not demo.matcher, "the account site and the demo share a Matchmaker"),
              (app.clock is app.wall, "real accounts don't run on real time"),
              (app is not demo, "the account site and the demo are one session"),
              (app.store is None or app.store is not demo.store, "the account site and the demo share a store"),
              (not demo.real, "the demo is a session of real accounts")]
    return [words for ok, words in checks if not ok]


def serve(port: int = 8000, host: str = "127.0.0.1") -> None:
    """Listen on loopback only (IPv4 and IPv6) unless a host is given (the hosted container). Real accounts' store
    (BELONG_DB) goes to the account site's session (APP), with Stripe and Google when their keys are set; the demo
    gets a store of its own in memory, with a key made for this start, so nothing a demo phone does is kept."""
    global _admin_path, _bound_host, GOOGLE
    os.umask(0o077)  # every file the server makes is its own user's alone, the accounts' database first
    _bound_host = host
    places._data()  # read the world city list now, not inside the first listing's admission
    _admin_path = admin_file(os.environ)  # Belong staff's numbers for real accounts, kept between restarts and deploys
    with APP.lock:
        load_admin(APP, _admin_path)
    open_accounts(APP)
    load_test_people(APP, host)
    with SESSION.lock:
        SESSION.attach_store(AccountStore(":memory:"), secrets.token_bytes(32))
        SESSION.hosts = allowed_hosts
    setup_stripe(APP)
    GOOGLE = google_signin.from_env()
    problems = separation_problems()
    if problems:
        print("The server didn't start: " + "; ".join(problems) + ".", file=sys.stderr, flush=True)
        raise SystemExit(78)
    attest.measurements()  # and hash the published files once
    threading.Thread(target=_ticker, daemon=True).start()  # real accounts match while no page is open (tick_app)
    httpd = ThreadingHTTPServer((host, port), _Handler)
    if host == "127.0.0.1":
        try:
            httpd6 = _IPv6Server(("::1", port), _Handler)
            threading.Thread(target=httpd6.serve_forever, daemon=True).start()
        except OSError:
            pass  # no IPv6 loopback on this machine
    where = f"http://localhost:{port}" if host == "127.0.0.1" else f"{host}:{port}"
    lock = "   password required" if os.environ.get("BELONG_PASSWORD") else ""
    demo = ("on " + ", ".join(sorted(demo_hosts()))) if demo_hosts() else \
        "off (set BELONG_DEMO_HOSTS)" if _env_list("BELONG_HOSTS") else f"at {where}/demo"
    print(f"Account site at {where}   demo {demo}{lock}   (Ctrl+C to stop)", flush=True)
    print(f"Sign-in page: {site_origin()}/signin.html   Continue with Google: " + ("on" if GOOGLE else "off (no "
          "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)") + "   real accounts: " + APP._matchmaker_label() + ", "
          + ("OpenAI's model agent" if isinstance(APP.llm, OpenAIAgent) else "the rule-based agent"),
          flush=True)
    if os.environ.get("BELONG_ADMIN_PASSWORD"):
        print("BELONG_ADMIN_PASSWORD is ignored: Belong staff are accounts marked with python3 -m belong staff.",
              flush=True)
    print(f"Accounts with no password and no Google: {APP.store.no_way_in()}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
