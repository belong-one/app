"""Accounts that survive a restart, and signing in (SPEC §2, "Signing in"). OPEN SOURCE.

What Belong keeps about an account, in one SQLite database that only the server's own user can read (the folder 0700,
the files 0600):

  accounts   a random id that never leaves this module and the session that seats it (never a URL, an event, a
             receipt or a reply); the first name, birthday (a private fact that only ever gives the age band: schema.age_band_on;
             None for an account kept before birthdays), age band, gender, door, verified or not, plan, settings and the
             message channel's confirmed address; the phone number or AI client user that opened it, and the identity document
             that verified it, only as keyed hashes (HMAC with the account key, which is kept apart from the database);
             that document's issuing country only as an ISO 3166-1 alpha-2 code (id_country), only while the account is
             verified by the ID check, read only by id_country() for the country step of the public badge proof check;
             and the name printed on that document as the ID check read it (id_name), only while the account is
             verified by the ID check, read only by id_name() for that account's own public badge proof checks (in
             place of a photo of its identity document), never shown to anyone and never in what get() returns.
             Dates to the day only. No IP address and no browser details, ever.
  sessions   a signed-in browser: only the SHA-256 of a random 256-bit token (the token itself is only in the
             browser's cookie), when it signed in and when it was last seen. Expiry is worked out when checked: the
             last visit plus session_days, and never more than session_max_days after signing in.
             Its username (usernames.py) as typed, and its case fold as the unique key; read only for the account's own
             phone. How it was verified (the ID check, or by Belong staff) and Belong staff's own daily allowance for
             it, if any, are columns of their own that a save from a phone never writes. So are how it signs in
             (signin.py): its password only as a keyed scrypt hash and the day it was set, its sign-in email address
             as typed (shown only on its own account page) and as a keyed hash to look it up by, the Google account
             that signs it in only as a keyed hash of Google's id, and whether it is Belong staff (set only on the
             server, by python3 -m belong staff).
  username_holds
             names held back after a change or a deleted account, only as keyed hashes (never the name in clear), and
             who may take each back (a keyed hash of the account), until a day.
  passkeys   only what checking a passkey needs: its id, public key, algorithm, counter, dates, and the person's own
             name for it. Never anything about the device.
  badges, badge_invites, badge_holdings, badge_notices
             private badges (badges.py, which manages them): issuers, invite codes and holders only as keyed hashes.
  public_badges, public_badge_asks
             public badges proposed through the chat (badges.py, "Public badges"): each proposal's random ref, its name
             and key, its state, days, how it was reviewed, a refusal's code, the proof kinds and expiry rule the first
             ask's agent proposed, Belong's own once made with its severity and the review rules' version, and its
             number; who asked only as a keyed hash of the ref and their account (different for each badge, so one
             person's asks can't be joined), with the name and proof their agent chose. No count of anyone's asks or
             proofs.
  public_badge_apps
             applications for made public badges (badges.py, "Applying"): the badge's ref, the applicant only as the same
             keyed hash of the ref and their account as their ask, the application's state (send proof, being checked,
             held, closed), a closure's code, its days, how many checks failed, when one last failed, who decided
             ("agent": Belong's proof-check AI, the only one that grants), the day a lapsing badge runs out, and why a
             proof was last sent back (a fixed code, and for answers one fixed code per question), and a random salt
             its one-time profile code is made from (never the code), and where the applicant holds the badge (a
             country code and, where it is granted region by region, a region's name, with when it last changed and
             how many times it changed that day), and whether a held one is turned on (shown on their profile) or off.
             Never the proof itself: a
             photo, text or link sent as proof is held in memory only until the decision.
  public_badge_places
             what Belong's AI found proves a made public badge in one place (a country, and a region of it where the
             status is granted region by region), the same for everyone there: whether it is granted there, the
             region names, the line of what to send, the checklist, the documents and the register. Never about anyone.
  oauth_clients, oauth_grants, oauth_spent
             the person's own AIs (oauth.py, which manages them): which AI was connected (its client id, its name as
             the consent page showed it, where its sign-in returns, its maker when it is a known AI), and for each
             connection the account, what it may do, the address it was made at, and its renewal token only as a
             SHA-256 (every spent one too, so a reused one is recognized), with dates to the day. Never an access
             token (those are checked by their own MAC and never stored), an IP address, a device or anything the AI
             did.
  payments   one row per payment through Stripe (payments.py has the flows): a random ref (the only thing Stripe and
             return addresses carry), its kind, state, amount and day, the Stripe ids only while they are needed, and
             on an ID check waiting for its last step only its birthday (the document's date of birth), age band, gender and
             the document's keyed hash. Gone
             with the account. Whether an account's gender was chosen by its person because the document gave none
             (gender_stated) is a column of the account's.
  stripe_events, stripe_due, id_holds
             webhook event ids handled (30 days); what Stripe is still owed for a deleted account (only a Stripe id, an
             action and a day, written in the same transaction as the delete); and a deleted account's document, only
             as its keyed hash, held for 30 days.

What a session of real accounts keeps across a restart (version 19; DemoSession.persist_session writes it after each
change, in one transaction, and restores it when the server starts):

  receipts   the Warden's public receipt log, as it is (seq, check, result, timestamp, commitment, hash: never content,
             warden.Receipt). Insert-only: triggers refuse an update, a delete or a receipt that isn't the next one, and
             the whole log is verified before the server starts (warden.Warden.restore_receipts). Kept when an account is
             deleted, as the public log always was. The seed its commitments' key comes from is pinned in meta
             (audit_seed): a log is continued only under the same key.
  board_events
             each change the board made to a kept account's listings and account facts, by its change number: a listing
             put (its every field, hidden ones included: the one place hidden values are on disk) or withdrawn, or the
             account's facts as matching reads them. Under the account's board id (a keyed hash of its account id), never
             the account id itself in a body.
  account_state, listing_state
             one row per kept account and per listing of its: what its own phone holds besides the account's facts (its
             listings' drafts and chats, its main agent's chat, Your info, its settings for each listing, today's usage).
  intros, messages, chat_links
             introductions with a kept account on either side (the simulated test people on the other), with what each
             side decided; the messages between two connected people; and a chat link only as the SHA-256 of its secret
             and of its window's (never a secret). No view: a restored introduction's views are made again by the Warden
             from the restored board.
  session_state
             the session's own counters and windows that are about no one account (the next introduction's number, say).

Every row about an account is removed with it (ON DELETE CASCADE: an introduction with either side's account, and its
messages and chat links with it), overwritten on disk like the rest.

Deleted rows are overwritten on disk (secure_delete) and the write-ahead log is emptied after every delete. A save
only ever updates a row that is there, so a late save can't bring a deleted account back. An account nobody can sign
back into (no password, no Google, no live session, no passkey, no live connection of an AI; an address confirmed
while the message channel ran is no way in now)
is deleted (orphans); one
left so by a token event (a connection revoked, reused or run out) only after GRACE_DAYS, never at once, so nobody
holding an old token can delete an account.

Also here, as plain functions over plain data: the strict cookie reader, the cookie names, the one-time passkey
challenges and fresh passkey confirmations (Challenges: in memory only, never on disk; passkeys.py checks the answers),
the in-memory caps on new accounts (Limits: the connection's address only in memory, for an hour, never stored), and resolve_phone, which decides
from a browser's cookies alone which phone a label is: an account's (its session cookie), the title screen, a
simulated person this browser took over, or none at all. A phone link alone is never a key.

Standard library only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .schema import AVATAR_STYLES, calendar_date

SCHEMA_VERSION = "19"
KEY_CHECK = b"belong account key check"
# Labels a browser gives its phones: A, B, and c1, c2, ... for accounts opened on an AI's sign-in page (server.Browser.next_label).
# Local to one browser; a label never names an account.
LABEL = re.compile(r"[A-Za-z0-9]{1,8}")
APP_LABELS = ("A", "B")
TAKE_OVER_ID = re.compile(r"[A-Za-z0-9]{1,16}")
COOKIE_HEADER_MAX = 8 * 1024
COOKIE_PAIRS_MAX = 64
_COOKIE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_COOKIE_VALUE = re.compile(r"[A-Za-z0-9_.-]{1,256}")
TOUCH_EVERY = timedelta(hours=1)  # a session's last visit is written at most this often
PER_CONNECTION_PER_HOUR = 10  # new accounts from one connection's address in an hour
SIGNUP_STARTS_PER_HOUR = 10  # sign-ups through Stripe started from one connection's address in an hour
SETTINGS_KEYS = ("always_close", "always_questions", "always_verified", "tab_suggestions", "tab_opportunities",
                 "said_handover_app", "said_web_start")
DOOR_NAMES = ("known_client", "proof_of_work", "sms", "id_check")
PLAN_NAMES = ("free", "monthly")
FRONTS = ("app", "channel", "ai")  # where an account was opened: the app, the message channel (retired), an AI's sign-in page
# A connection of an AI (oauth_grants) stops after this many days without use, and this many after it was made.
GRANT_IDLE_DAYS = 90
GRANT_MAX_DAYS = 365
# An account a token event left with no way back in (no session, passkey, password, Google or live connection) is deleted
# this many days later if it is still so.
GRACE_DAYS = 30

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (
  id            TEXT PRIMARY KEY,
  user_handle   BLOB NOT NULL UNIQUE,
  first_name    TEXT NOT NULL,
  age_band      TEXT NOT NULL,
  gender        TEXT NOT NULL,
  door          TEXT NOT NULL,
  door_key      TEXT,
  verified      INTEGER NOT NULL,
  id_key        TEXT UNIQUE,
  plan          TEXT NOT NULL,
  settings      TEXT NOT NULL,
  channel_address TEXT UNIQUE,
  channel_on      INTEGER NOT NULL DEFAULT 0,
  channel_updates INTEGER NOT NULL DEFAULT 0,
  front         TEXT NOT NULL,
  created_on    TEXT NOT NULL,
  updated_on    TEXT NOT NULL,
  username            TEXT,
  username_key        TEXT,
  username_changed_on TEXT,
  verified_by         TEXT,
  daily_tokens        INTEGER,
  gender_stated       INTEGER NOT NULL DEFAULT 0,
  unreachable_since   TEXT,
  password_hash       TEXT,
  password_on         TEXT,
  login_email         TEXT,
  login_key           TEXT,
  google_key          TEXT,
  staff               INTEGER NOT NULL DEFAULT 0,
  birth_date          TEXT,
  id_country          TEXT,
  id_name             TEXT
);
CREATE TABLE IF NOT EXISTS username_holds (
  name_hash  TEXT PRIMARY KEY,
  holder     TEXT,
  until      TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS accounts_door_key ON accounts(door, door_key) WHERE door_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS sessions (
  token_hash   TEXT PRIMARY KEY,
  account_id   TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  created_at   TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_account ON sessions(account_id);
CREATE TABLE IF NOT EXISTS passkeys (
  credential_id TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  public_key    BLOB NOT NULL,
  kty           INTEGER NOT NULL,
  alg           INTEGER NOT NULL,
  sign_count    INTEGER NOT NULL,
  label         TEXT NOT NULL,
  created_on    TEXT NOT NULL,
  last_used_on  TEXT
);
CREATE INDEX IF NOT EXISTS passkeys_account ON passkeys(account_id);
CREATE TABLE IF NOT EXISTS badges (
  number       INTEGER PRIMARY KEY,
  issuer_key   TEXT,
  name         TEXT NOT NULL,
  description  TEXT NOT NULL,
  issuer_name  TEXT NOT NULL,
  version      INTEGER NOT NULL DEFAULT 1,
  edits_month  TEXT,
  edits        INTEGER NOT NULL DEFAULT 0,
  status       TEXT NOT NULL,
  created_on   TEXT NOT NULL,
  ends_on      TEXT,
  ended_on     TEXT,
  holders_text TEXT,
  counts_day   TEXT
);
CREATE INDEX IF NOT EXISTS badges_issuer ON badges(issuer_key);
CREATE TABLE IF NOT EXISTS badge_invites (
  id           TEXT PRIMARY KEY,
  badge        INTEGER NOT NULL REFERENCES badges(number) ON DELETE CASCADE,
  label        TEXT NOT NULL,
  code_hash    TEXT NOT NULL UNIQUE,
  use_limit    INTEGER,
  uses         INTEGER NOT NULL DEFAULT 0,
  expires_on   TEXT,
  enabled      INTEGER NOT NULL DEFAULT 1,
  created_on   TEXT NOT NULL,
  uses_text    TEXT
);
CREATE TABLE IF NOT EXISTS badge_holdings (
  badge        INTEGER NOT NULL REFERENCES badges(number) ON DELETE CASCADE,
  holder_key   TEXT NOT NULL,
  invite       TEXT REFERENCES badge_invites(id) ON DELETE SET NULL,
  state        TEXT NOT NULL,
  version      INTEGER NOT NULL,
  held_on      TEXT,
  PRIMARY KEY (badge, holder_key)
);
CREATE INDEX IF NOT EXISTS badge_holdings_invite ON badge_holdings(invite);
CREATE TABLE IF NOT EXISTS badge_notices (
  badge        INTEGER NOT NULL,
  holder_key   TEXT NOT NULL,
  name         TEXT NOT NULL,
  how          TEXT NOT NULL,
  day          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS badge_notices_holder ON badge_notices(holder_key);
CREATE TABLE IF NOT EXISTS public_badges (
  ref          TEXT PRIMARY KEY,
  name         TEXT NOT NULL,
  name_key     TEXT NOT NULL UNIQUE,
  state        TEXT NOT NULL,
  proposed_on  TEXT NOT NULL,
  reviewed_on  TEXT,
  made_on      TEXT,
  reviewed_by  TEXT,
  why          TEXT,
  proof        TEXT,
  lapses       INTEGER,
  asked_proof  TEXT,
  asked_lapses INTEGER,
  number       INTEGER UNIQUE,
  review_failed_at TEXT,
  setup        TEXT,
  setup_tries  INTEGER NOT NULL DEFAULT 0,
  setup_failed_at TEXT,
  guide        TEXT,
  questions    TEXT,
  severity     TEXT,
  rules        INTEGER,
  recheck      TEXT,
  rechecked    INTEGER,
  review_tries INTEGER NOT NULL DEFAULT 0,
  about        TEXT,
  checklist    TEXT,
  setup_rules  INTEGER,
  narrower     TEXT,
  where_list   TEXT,
  together     INTEGER NOT NULL DEFAULT 0,
  sites        TEXT,
  by_place     INTEGER
);
CREATE TABLE IF NOT EXISTS public_badge_asks (
  ref          TEXT NOT NULL REFERENCES public_badges(ref) ON DELETE CASCADE,
  asker_key    TEXT NOT NULL,
  wording      TEXT NOT NULL,
  proof        TEXT NOT NULL,
  lapses       INTEGER NOT NULL,
  asked_on     TEXT NOT NULL,
  PRIMARY KEY (ref, asker_key)
);
CREATE TABLE IF NOT EXISTS public_badge_apps (
  ref          TEXT NOT NULL REFERENCES public_badges(ref) ON DELETE CASCADE,
  app_key      TEXT NOT NULL,
  state        TEXT NOT NULL,
  why          TEXT,
  started_on   TEXT NOT NULL,
  decided_on   TEXT,
  decided_by   TEXT,
  tries        INTEGER NOT NULL DEFAULT 0,
  failed_at    TEXT,
  until        TEXT,
  again        TEXT,
  wrong        INTEGER NOT NULL DEFAULT 0,
  short        TEXT,
  misfit       INTEGER NOT NULL DEFAULT 0,
  proven_kinds TEXT,
  proven_severity TEXT,
  missing      TEXT,
  proven_together INTEGER NOT NULL DEFAULT 0,
  code_salt    TEXT,
  place_country TEXT,
  place_region TEXT,
  place_at     TEXT,
  place_moves  TEXT,
  again_part   TEXT,
  active       INTEGER,
  PRIMARY KEY (ref, app_key)
);
CREATE TABLE IF NOT EXISTS public_badge_places (
  ref          TEXT NOT NULL REFERENCES public_badges(ref) ON DELETE CASCADE,
  country      TEXT NOT NULL,
  region       TEXT NOT NULL DEFAULT '',
  rules        INTEGER NOT NULL,
  state        TEXT,
  tries        INTEGER NOT NULL DEFAULT 0,
  failed_at    TEXT,
  regions      TEXT,
  guide        TEXT,
  checklist    TEXT,
  documents    TEXT,
  register     TEXT,
  PRIMARY KEY (ref, country, region)
);
CREATE TABLE IF NOT EXISTS account_notices (
  account_id   TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  receipt      TEXT NOT NULL,
  line         TEXT NOT NULL,
  day          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS account_notices_account ON account_notices(account_id);
CREATE TABLE IF NOT EXISTS oauth_clients (
  client_id     TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  name          TEXT NOT NULL,
  redirect_uris TEXT NOT NULL,
  maker         TEXT,
  created_on    TEXT NOT NULL,
  last_grant_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_grants (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  client_id     TEXT NOT NULL,
  label         TEXT NOT NULL,
  maker         TEXT,
  known         INTEGER NOT NULL,
  scopes        TEXT NOT NULL,
  resource      TEXT NOT NULL,
  host          TEXT NOT NULL,
  redirect_host TEXT NOT NULL,
  refresh_hash  TEXT NOT NULL UNIQUE,
  rotations     INTEGER NOT NULL DEFAULT 0,
  created_on    TEXT NOT NULL,
  last_used_on  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_grants_account ON oauth_grants(account_id);
CREATE TABLE IF NOT EXISTS oauth_spent (
  hash          TEXT PRIMARY KEY,
  grant_id      TEXT NOT NULL REFERENCES oauth_grants(id) ON DELETE CASCADE,
  spent_on      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_spent_grant ON oauth_spent(grant_id);
CREATE TABLE IF NOT EXISTS payments (
  ref          TEXT PRIMARY KEY,
  account_id   TEXT REFERENCES accounts(id) ON DELETE CASCADE,
  browser_hash TEXT,
  kind         TEXT NOT NULL,
  stripe_id    TEXT,
  customer_id  TEXT,
  covers       TEXT,
  amount_cents INTEGER,
  currency     TEXT,
  state        TEXT NOT NULL,
  tries        INTEGER NOT NULL DEFAULT 0,
  counted_vr   TEXT,
  age_band     TEXT,
  birth_date   TEXT,
  gender       TEXT,
  id_key       TEXT,
  id_country   TEXT,
  id_name      TEXT,
  redact_due   INTEGER NOT NULL DEFAULT 0,
  redact_next  TEXT,
  created_on   TEXT NOT NULL,
  done_on      TEXT
);
CREATE INDEX IF NOT EXISTS payments_account ON payments(account_id);
CREATE INDEX IF NOT EXISTS payments_stripe ON payments(stripe_id);
CREATE INDEX IF NOT EXISTS payments_covers ON payments(covers);
CREATE TABLE IF NOT EXISTS stripe_events (id TEXT PRIMARY KEY, seen_on TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stripe_due (
  stripe_id  TEXT PRIMARY KEY,
  action     TEXT NOT NULL,
  next_on    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS id_holds (id_key TEXT PRIMARY KEY, until TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts (
  seq          INTEGER PRIMARY KEY,
  check_name   TEXT NOT NULL,
  result       TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
  timestamp    TEXT NOT NULL,
  commitment   TEXT NOT NULL,
  hash         TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS receipts_in_order BEFORE INSERT ON receipts
  WHEN NEW.seq IS NOT (SELECT IFNULL(MAX(seq) + 1, 0) FROM receipts)
  BEGIN SELECT RAISE(ABORT, 'receipts are added in order'); END;
CREATE TRIGGER IF NOT EXISTS receipts_never_changed BEFORE UPDATE ON receipts
  BEGIN SELECT RAISE(ABORT, 'receipts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS receipts_never_deleted BEFORE DELETE ON receipts
  BEGIN SELECT RAISE(ABORT, 'receipts are append-only'); END;
CREATE TABLE IF NOT EXISTS board_events (
  change       INTEGER PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('put', 'person', 'withdraw')),
  account_id   TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  subject      TEXT NOT NULL,
  body         TEXT
);
CREATE INDEX IF NOT EXISTS board_events_account ON board_events(account_id);
CREATE TABLE IF NOT EXISTS account_state (
  account_id   TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
  body         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listing_state (
  listing_id   TEXT PRIMARY KEY,
  account_id   TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  body         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS listing_state_account ON listing_state(account_id);
CREATE TABLE IF NOT EXISTS intros (
  intro_id     TEXT PRIMARY KEY,
  a_account    TEXT REFERENCES accounts(id) ON DELETE CASCADE,
  b_account    TEXT REFERENCES accounts(id) ON DELETE CASCADE,
  body         TEXT NOT NULL,
  CHECK (a_account IS NOT NULL OR b_account IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS intros_a ON intros(a_account);
CREATE INDEX IF NOT EXISTS intros_b ON intros(b_account);
CREATE TABLE IF NOT EXISTS messages (
  intro_id     TEXT NOT NULL REFERENCES intros(intro_id) ON DELETE CASCADE,
  idx          INTEGER NOT NULL,
  body         TEXT NOT NULL,
  PRIMARY KEY (intro_id, idx)
);
CREATE TABLE IF NOT EXISTS chat_links (
  digest       TEXT PRIMARY KEY,
  account_id   TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  intro_id     TEXT NOT NULL REFERENCES intros(intro_id) ON DELETE CASCADE,
  body         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_links_account ON chat_links(account_id);
CREATE INDEX IF NOT EXISTS chat_links_intro ON chat_links(intro_id);
CREATE TABLE IF NOT EXISTS session_state (name TEXT PRIMARY KEY, body TEXT NOT NULL);
"""

# What an account row holds besides its id, handle and dates: what DemoSession.account_facts gives and save takes.
FACTS = ("first_name", "age_band", "birth_date", "gender", "door", "door_key", "verified", "id_key", "plan", "settings",
         "channel_address", "channel_on", "channel_updates", "front", "verified_by")
# How a verified account was verified: the ID check (paid, included with Monthly, or the ID check door), or by hand by
# Belong staff (their person tools). On the account alone; matches see the same "Verified" either way.
VERIFIED_BY = ("id_check", "staff")
# Payments through Stripe (payments.py): a row's kinds and states (one way: payments.py says which steps), the columns
# a step may write, and what Stripe may be owed for a deleted account.
PAY_KINDS = ("fee", "monthly", "identity", "signup_fee")
PAY_STATES = ("creating", "open", "paid", "live", "verified", "applied", "spent", "ended", "failed", "expired",
              "canceled")
PAY_FINAL = frozenset({"applied", "spent", "ended", "failed", "expired", "canceled"})
PAY_COLUMNS = frozenset({"stripe_id", "customer_id", "age_band", "birth_date", "gender", "id_key", "id_country", "id_name",
                         "redact_due", "redact_next",
                         "done_on", "account_id", "tries", "counted_vr"})
DUE_ACTIONS = ("redact", "redact_poll", "cancel", "delete_customer", "expire")
REF = re.compile(r"[0-9a-f]{32}")
EVENTS_KEPT_DAYS = 30


class StoreError(Exception):
    """The store refused (a door, document or address already held) or failed. Its words never say which."""


class KeyMismatch(StoreError):
    """The account key doesn't match the database: its keyed hashes could never be compared again."""


class UsernameTaken(StoreError):
    """That username is in use or held back (the only refusal a person already learns of from the availability
    check)."""


class TooSoon(StoreError):
    """A username was changed less than usernames.CHANGE_DAYS ago: next is the first day it may change again."""

    def __init__(self, next_day: str):
        super().__init__("Not yet.")
        self.next_day = next_day


# One linear path of versions, each step adding the accounts' columns it brought (in place on an older file; the new
# tables come from _SCHEMA's CREATE TABLE IF NOT EXISTS). Version 2: usernames, how an account was verified and the
# per-person allowance; 3: payments through Stripe (gender_stated; the payments, stripe_events, stripe_due and
# id_holds tables); 4: the person's own AIs (unreachable_since; the oauth tables). Every step adds only what is
# missing, so a database a build wrote with one of the later steps' columns but an earlier number (the AI build kept
# number 2) comes up the same way.
_STEPS = (
    (2, (("username", "TEXT"), ("username_key", "TEXT"), ("username_changed_on", "TEXT"), ("verified_by", "TEXT"),
         ("daily_tokens", "INTEGER"))),
    (3, (("gender_stated", "INTEGER NOT NULL DEFAULT 0"),)),
    (4, (("unreachable_since", "TEXT"),)),
    (5, (("password_hash", "TEXT"), ("password_on", "TEXT"), ("login_email", "TEXT"), ("login_key", "TEXT"),
         ("google_key", "TEXT"), ("staff", "INTEGER NOT NULL DEFAULT 0"))),
    (7, (("birth_date", "TEXT"),)),
    (8, (("id_country", "TEXT"),)),
    (16, (("id_name", "TEXT"),)),
)
# Version 7 also gave a payments row its own birth_date (an ID check waiting for its last step keeps the document's
# date of birth, as it keeps its age band): added in place, like the accounts' columns.
PAY_STEPS = (("birth_date", "TEXT"), ("id_country", "TEXT"), ("id_name", "TEXT"))
# Version 9: what a made public badge asks applicants to send, written once for everyone (setup, setup_tries,
# setup_failed_at, guide, questions: badges.BadgeBook.public_setup_done), and on an application why its last proof was
# sent back and how many were (again, wrong: badges.RESEND), each added in place like the accounts' columns.
# Version 10: a made public badge's severity, the review rules' version it was decided under and whether it waits to go
# back to review (severity, rules, recheck, rechecked: badges.BadgeBook.public_redecide), and on an application which
# answers fell short and whether a proof was sent back as not fitting (short, misfit); the daily proof count
# (public_badge_quota) is gone, its table dropped. A change to any table's columns always takes a new version: an older
# server then refuses the database (_check_version) instead of opening one with columns its audit doesn't know.
# Version 11: how a held badge was proven, recorded on its application when it is granted (proven_kinds, proven_severity:
# the badge's proof kinds and severity then, fixed codes only), so a later re-review never changes what a holding says;
# held applications from before are given the badge's own at the upgrade. And on a made badge how many of its re-reviews
# failed under the current review rules (review_tries: badges.BadgeBook.public_rereview_failed).
# Version 12: what a made public badge's setup also writes once for everyone, the line saying what it means and the
# checklist of what its proof must show (about, checklist), the setup rules' version it was set up under (setup_rules:
# badges.SETUP_RULES), the narrower names a proposal too broad to check one way offers (narrower), and on an application
# which checklist items its last proof didn't show (missing: item numbers only).
# Version 13: where a made public badge's proof comes from in the main countries that grant it, written once for
# everyone by its setup (where_list: a JSON list of {country, proof}, badges.stored_where), never about anyone.
# Version 14: whether a made public badge's proof kinds are needed together or any one is enough (together: Belong's
# review's choice, case by case), the sites where a public profile shows it for a badge proven by a code on one (sites:
# a JSON list of bare domain names, badges.stored_sites), and on an application whether a held one was proven by its
# kinds together (proven_together) and the random salt its one-time profile code is made from (code_salt: the code
# itself is never kept; badges.profile_code).
# Version 15: where an applicant holds a public badge, on their own application (place_country: an ISO 3166-1 alpha-2
# code; place_region: a region's name from that country's research, or none; place_at: when it was last changed, and
# place_moves: how many times it changed on one day, "day|n", for badges.PLACE_CHANGES_PER_DAY; all four dropped by a trigger once the application is held or closed), and what Belong's AI
# found proves a badge
# in each place, the same for everyone there (public_badge_places: never about anyone; badges.BadgeBook.public_place_done).
# Version 16: whether what proves a made public badge depends on where its holder holds it, written once for everyone by
# its setup (by_place: 1 or 0, badges.BadgeBook.public_setup_done; applicants are asked where only when it is 1), and the
# name printed on the identity document that verified an account, as the ID check read it (id_name on accounts, and on a
# payments row only while its other derived facts are), kept only while the account is verified by the ID check and read
# only through id_name(), for that account's own public badge proof checks.
# Version 17: on an application sent back for proof, which part of what was sent the refusal was about (again_part: one
# of badges.PROOF_PARTS, a fixed code), kept only while again is, so the applicant's own card says it in fixed words.
# Version 18: whether a held public badge is turned on (shown on its holder's profile) or off (active: 1 or 0). Added
# empty: holdings are kept only under keyed hashes, so no SQL can group one person's; the badge store settles each by
# code on its holder's next read (badges.BadgeBook._settle_active: oldest grant first, on while fewer than
# badges.ACTIVE_MAX are, the rest off), with no hand edits.
# Version 19: what a session of real accounts keeps across restarts (DemoSession.persist_session restores it on start):
# the Warden's receipt log itself (receipts: insert-only, each the next seq, by triggers; never deleted, not even with an
# account, since a receipt holds no content), the board's changes for kept accounts (board_events), each kept account's
# own state and its listings' (account_state, listing_state), introductions with a kept account on either side (intros),
# their messages and chat links (only as hashes) (messages, chat_links), and the session's counters that are about no
# one account (session_state). Every row about an account goes with it (ON DELETE CASCADE, overwritten on disk).
# Tables only, from _SCHEMA's IF NOT EXISTS; no column of an older table changed.
PUBLIC_STEPS = (("public_badges", (("setup", "TEXT"), ("setup_tries", "INTEGER NOT NULL DEFAULT 0"),
                                   ("setup_failed_at", "TEXT"), ("guide", "TEXT"), ("questions", "TEXT"),
                                   ("severity", "TEXT"), ("rules", "INTEGER"), ("recheck", "TEXT"),
                                   ("rechecked", "INTEGER"), ("review_tries", "INTEGER NOT NULL DEFAULT 0"),
                                   ("about", "TEXT"), ("checklist", "TEXT"), ("setup_rules", "INTEGER"),
                                   ("narrower", "TEXT"), ("where_list", "TEXT"),
                                   ("together", "INTEGER NOT NULL DEFAULT 0"), ("sites", "TEXT"),
                                   ("by_place", "INTEGER"))),
                ("public_badge_apps", (("again", "TEXT"), ("wrong", "INTEGER NOT NULL DEFAULT 0"), ("short", "TEXT"),
                                       ("misfit", "INTEGER NOT NULL DEFAULT 0"), ("proven_kinds", "TEXT"),
                                       ("proven_severity", "TEXT"), ("missing", "TEXT"),
                                       ("proven_together", "INTEGER NOT NULL DEFAULT 0"), ("code_salt", "TEXT"),
                                       ("place_country", "TEXT"), ("place_region", "TEXT"), ("place_at", "TEXT"),
                                       ("place_moves", "TEXT"), ("again_part", "TEXT"), ("active", "INTEGER"))))
RETIRED_TABLES = ("public_badge_quota",)
# Version 8: the country of the identity document that verified an account (id_country), an ISO 3166-1 alpha-2 code and
# nothing else, kept only while the account is verified by the ID check, and on a payments row only while its other
# derived facts are (payments.document_country). Never one of FACTS and never in what get() returns: read only through
# id_country(), for the country step of Belong's proof check of public badge applications (proof_check.py).
COUNTRY = re.compile(r"[A-Z]{2}")
# Version 6 gave the message channel's columns (the channel is retired; what they hold is kept) and its way in their own names, keeping what they hold:
# old name -> new name, and the front of an account opened through it -> "channel".
RENAMED = (("email", "channel_address"), ("email_on", "channel_on"), ("email_updates", "channel_updates"))
# The sign-in columns (version 5; signin.py has the rules): never in FACTS, so a save from a phone or the account page
# never writes them, and never in what get() returns. Only the methods under "signing in" read or write them.
SIGNIN_COLUMNS = ("password_hash", "password_on", "login_email", "login_key", "google_key", "staff")
# Columns get() never returns: the sign-in columns, the identity document's country (read only through id_country) and
# the name on it (read only through id_name).
UNSHOWN_COLUMNS = SIGNIN_COLUMNS + ("id_country", "id_name")
# The name on an identity document as the ID check read it (payments.document_name), kept only in this shape: letters
# and marks, with spaces, apostrophes, dots and hyphens between, at most ID_NAME_MAX characters.
ID_NAME_MAX = 100
ID_NAME = re.compile(r"[^\W\d_]+(?:[ '’.\-]+[^\W\d_]+)*\.?")


def id_name_ok(name) -> bool:
    """Whether a name is one the store keeps as an identity document's name (ID_NAME, at most ID_NAME_MAX characters)."""
    return isinstance(name, str) and 0 < len(name) <= ID_NAME_MAX and bool(ID_NAME.fullmatch(name))
VERIFIED_BY = ("id_check", "staff")


def _when(now) -> datetime:
    return datetime.fromisoformat(str(now).rstrip("Z"))


def _stamp(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat() + "Z"


def _day(now) -> str:
    return str(now)[:10]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def key_check(key: bytes) -> str:
    return hmac.new(key, KEY_CHECK, hashlib.sha256).hexdigest()


def load_account_key(environ=None, fallback: Path = None) -> bytes:
    """The account key: BELONG_ACCOUNT_KEY (64 hex characters; on the hosted server it comes from a root-only
    environment file, never from beside the database), else, for a local server, a file of 32 random bytes made at
    first start (mode 0600). Raises StoreError for a key that isn't 64 hex characters."""
    environ = os.environ if environ is None else environ
    given = environ.get("BELONG_ACCOUNT_KEY", "").strip()
    if given:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", given):
            raise StoreError("BELONG_ACCOUNT_KEY must be 64 hex characters.")
        return bytes.fromhex(given)
    if fallback is None:
        raise StoreError("No account key.")
    fallback = Path(fallback)
    if fallback.exists():
        raw = fallback.read_bytes()
        if len(raw) != 32:
            raise StoreError(f"{fallback} isn't an account key.")
        return raw
    fallback.parent.mkdir(parents=True, exist_ok=True)
    raw = secrets.token_bytes(32)
    fd = os.open(fallback, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    return raw


class AccountStore:
    """One SQLite connection behind its own lock. Lock order: a session's lock, then this one, never the reverse; the
    store never calls back into a session. `now` is real time (an ISO string, UTC), passed in."""

    def __init__(self, path=":memory:"):
        self.path = str(path)
        self.memory = self.path == ":memory:"
        self._lock = threading.RLock()
        if not self.memory:
            folder = Path(self.path).resolve().parent
            if not folder.exists():
                folder.mkdir(parents=True, mode=0o700)
                os.chmod(folder, 0o700)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._check_version()
            for pragma in ("foreign_keys=ON", "secure_delete=ON", "synchronous=NORMAL"):
                self._db.execute(f"PRAGMA {pragma}")
            if not self.memory:
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            self._db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
            self._migrate()
            self._private()
        # The key the held-back names are hashed with: the account key once attach_store sets it (set_key), else one
        # of its own for this store's life.
        self._hold_key = secrets.token_bytes(32)
        self._today = ""  # the day a payment step is written on (set with the lock held, before each step)

    def _check_version(self) -> None:
        """Before anything is written: a database newer than this code (or with a version it can't read) is refused,
        the connection closed, and nothing in it changed."""
        found = self._db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
        row = self._db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() if found else None
        try:
            newer = row is not None and int(row["value"]) > int(SCHEMA_VERSION)
        except ValueError:
            newer = True
        if newer:
            self._db.close()
            raise StoreError("The accounts' database is newer than this server.")

    def _migrate(self) -> None:
        """An older database brought up to SCHEMA_VERSION in one transaction, every step of _STEPS in order whatever
        number it says (the AI build stayed at 2 with its column, the Stripe build said 3 with another; tables come
        from _SCHEMA's IF NOT EXISTS): the columns each step added that it lacks, the message channel's columns renamed
        (RENAMED), every verified account so far marked as verified by the ID check (the only way there was), and the username index. (A database newer than this code
        never gets here: _check_version.)"""
        have = {r["name"] for r in self._db.execute("PRAGMA table_info(accounts)")}
        self._db.execute("BEGIN IMMEDIATE")
        try:
            for old, new in RENAMED:  # version 6: the message channel's columns under their own names
                if old in have and new not in have:
                    self._db.execute(f"ALTER TABLE accounts RENAME COLUMN {old} TO {new}")
                    have.discard(old)
                    have.add(new)
            self._db.execute("UPDATE accounts SET front='channel' WHERE front='email'")
            for _, columns in _STEPS:  # every step, whatever the number says: each adds only what is missing
                for name, kind in columns:
                    if name not in have:
                        self._db.execute(f"ALTER TABLE accounts ADD COLUMN {name} {kind}")
                        have.add(name)
            paid = {r["name"] for r in self._db.execute("PRAGMA table_info(payments)")}
            for name, kind in PAY_STEPS:
                if name not in paid:
                    self._db.execute(f"ALTER TABLE payments ADD COLUMN {name} {kind}")
            for table, columns in PUBLIC_STEPS:
                there = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns:
                    if name not in there:
                        self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            # version 11: held applications from before it say how they were proven by their badge's own kinds and severity
            self._db.execute("UPDATE public_badge_apps SET proven_kinds=(SELECT proof FROM public_badges b WHERE "
                             "b.ref=public_badge_apps.ref), proven_severity=(SELECT severity FROM public_badges b WHERE "
                             "b.ref=public_badge_apps.ref) WHERE state='held' AND proven_kinds IS NULL")
            # version 15: where an applicant holds a badge is kept only while it waits for proof or is being checked
            self._db.execute("CREATE TRIGGER IF NOT EXISTS public_badge_place_drop AFTER UPDATE OF state ON "
                             "public_badge_apps WHEN NEW.state NOT IN ('proof', 'checking') AND "
                             "(NEW.place_country IS NOT NULL OR NEW.place_region IS NOT NULL) BEGIN UPDATE "
                             "public_badge_apps SET place_country=NULL, place_region=NULL WHERE ref=NEW.ref AND "
                             "app_key=NEW.app_key; END")
            self._db.execute("CREATE TRIGGER IF NOT EXISTS public_badge_place_at_drop AFTER UPDATE OF state ON "
                             "public_badge_apps WHEN NEW.state NOT IN ('proof', 'checking') AND "
                             "(NEW.place_at IS NOT NULL OR NEW.place_moves IS NOT NULL) BEGIN UPDATE "
                             "public_badge_apps SET place_at=NULL, place_moves=NULL WHERE ref=NEW.ref AND "
                             "app_key=NEW.app_key; END")
            self._db.execute("UPDATE public_badge_apps SET place_country=NULL, place_region=NULL, place_at=NULL, "
                             "place_moves=NULL WHERE state NOT IN ('proof', 'checking')")
            for table in RETIRED_TABLES:  # tables nothing reads any more: dropped (secure_delete overwrites them)
                self._db.execute(f"DROP TABLE IF EXISTS {table}")
            self._db.execute("UPDATE accounts SET verified_by='id_check' WHERE verified=1 AND verified_by IS NULL")
            self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS accounts_username ON accounts(username_key) "
                             "WHERE username_key IS NOT NULL")
            self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS accounts_login ON accounts(login_key) "
                             "WHERE login_key IS NOT NULL")
            self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS accounts_google ON accounts(google_key) "
                             "WHERE google_key IS NOT NULL")
            self._db.execute("UPDATE meta SET value=? WHERE key='schema_version'", (SCHEMA_VERSION,))
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    def set_key(self, key: bytes) -> None:
        """The account key, for the held-back names' keyed hashes (DemoSession.attach_store, once check_key passed)."""
        self._hold_key = bytes(key)

    # -- the files ----------------------------------------------------------------------------------------------

    def _private(self) -> None:
        """The database and its write-ahead files readable by the server's own user alone."""
        if self.memory:
            return
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.chmod(p, 0o600)

    def _checkpoint(self) -> None:
        """After a delete: the write-ahead log emptied, so a deleted row isn't left in it."""
        if not self.memory:
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._private()

    def _write(self, sql: str, args=()) -> sqlite3.Cursor:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cur = self._db.execute(sql, args)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
            return cur

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- the account key ----------------------------------------------------------------------------------------

    def check_key(self, key: bytes) -> bool:
        """Does this key match the database? A database with no keyed hash in it takes any key (and remembers it);
        one with keyed hashes needs the key they were made with."""
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key='key_check'").fetchone()
            if row is not None and hmac.compare_digest(row["value"], key_check(key)):
                return True
            keyed = self._db.execute(
                "SELECT 1 FROM accounts WHERE door_key IS NOT NULL OR id_key IS NOT NULL OR login_key IS NOT NULL "
                "OR google_key IS NOT NULL OR password_hash IS NOT NULL UNION ALL "
                "SELECT 1 FROM badges WHERE issuer_key IS NOT NULL UNION ALL SELECT 1 FROM badge_invites UNION ALL "
                "SELECT 1 FROM badge_holdings UNION ALL SELECT 1 FROM badge_notices UNION ALL "
                "SELECT 1 FROM public_badge_asks UNION ALL "
                "SELECT 1 FROM public_badge_apps UNION ALL "
                "SELECT 1 FROM username_holds UNION ALL SELECT 1 FROM id_holds UNION ALL "
                "SELECT 1 FROM payments WHERE id_key IS NOT NULL UNION ALL "
                # a session's kept state: each kept account is on the board under a keyed hash of its id
                # (DemoSession.board_person_id), so it reads right only with the key it was kept with
                "SELECT 1 FROM board_events UNION ALL SELECT 1 FROM account_state UNION ALL "
                "SELECT 1 FROM listing_state UNION ALL SELECT 1 FROM intros UNION ALL SELECT 1 FROM chat_links "
                "LIMIT 1").fetchone()
            if row is not None and keyed is not None:
                return False
            self._write("INSERT OR REPLACE INTO meta(key, value) VALUES ('key_check', ?)", (key_check(key),))
            return True

    # -- accounts -----------------------------------------------------------------------------------------------

    @staticmethod
    def _row_args(facts: dict) -> tuple:
        settings = facts.get("settings") or {}
        avatar = settings.get("avatar")
        settings = {k: settings.get(k) is True for k in SETTINGS_KEYS}
        if avatar in AVATAR_STYLES[1:]:  # the profile icon's style, only one of the fixed few (the default isn't kept)
            settings["avatar"] = avatar
        if facts["door"] not in DOOR_NAMES or facts["plan"] not in PLAN_NAMES or facts["front"] not in FRONTS:
            raise StoreError("That account can't be kept.")
        verified = bool(facts["verified"])
        by = facts.get("verified_by") if facts.get("verified_by") in VERIFIED_BY else "id_check"
        born = facts.get("birth_date")
        if born is not None and calendar_date(born) is None:
            raise StoreError("That account can't be kept.")
        return (str(facts["first_name"]), str(facts["age_band"]), born, str(facts["gender"]), facts["door"],
                facts.get("door_key"), int(verified), facts.get("id_key"), facts["plan"],
                json.dumps(settings, sort_keys=True), facts.get("channel_address") or None, int(bool(facts.get("channel_on"))),
                int(bool(facts.get("channel_updates"))), facts["front"], by if verified else None)

    def create(self, facts: dict, now, username: str = None) -> str:
        """A new account with these facts (and this username, already checked by usernames.problems): its id.
        UsernameTaken if the username is in use or held back (checked again here, in the same transaction as the
        insert, and the unique index is the authority); StoreError if its door key, document or address is already
        held (the same words whichever it is)."""
        account_id = secrets.token_hex(16)
        name_key = username.casefold() if username is not None else None
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                if name_key is not None and not self._name_free(name_key, None, _day(now)):
                    raise UsernameTaken("That username isn't available.")
                if facts.get("id_key") and not self._document_free(facts["id_key"], None, _day(now)):
                    raise StoreError("That can't open an account.")
                try:
                    self._db.execute(
                        "INSERT INTO accounts(id, user_handle, first_name, age_band, birth_date, gender, door, door_key, verified, "
                        "id_key, plan, settings, channel_address, channel_on, channel_updates, front, verified_by, created_on, "
                        "updated_on, username, username_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (account_id, secrets.token_bytes(32), *self._row_args(facts), _day(now), _day(now), username,
                         name_key))
                except sqlite3.IntegrityError:
                    held = name_key is not None and self._db.execute(
                        "SELECT 1 FROM accounts WHERE username_key=?", (name_key,)).fetchone()
                    raise UsernameTaken("That username isn't available.") if held else \
                        StoreError("That can't open an account.")
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return account_id

    # -- usernames (usernames.py has the rules; only the account's own phone reads one) ------------------------------

    def _hold_hash(self, name_key: str) -> str:
        return hmac.new(self._hold_key, f"username|{name_key}".encode(), hashlib.sha256).hexdigest()

    def _holder_hash(self, account_id: str) -> str:
        return hmac.new(self._hold_key, f"holder|{account_id}".encode(), hashlib.sha256).hexdigest()

    def _name_free(self, name_key: str, account_id, today: str) -> bool:
        """Lock held. No other account has this name, and no live hold on it but this account's own. Both lookups run
        whatever the name, so the answer takes the same time."""
        row = self._db.execute("SELECT id FROM accounts WHERE username_key=?", (name_key,)).fetchone()
        hold = self._db.execute("SELECT holder FROM username_holds WHERE name_hash=? AND until>?",
                                (self._hold_hash(name_key), today)).fetchone()
        if row is not None and row["id"] != account_id:
            return False
        if hold is not None and (account_id is None or hold["holder"] is None or
                                 not hmac.compare_digest(hold["holder"], self._holder_hash(account_id))):
            return False
        return True

    def username_free(self, name_key: str, now, account_id: str = None) -> bool:
        """Is this key (usernames.key) free for this account (or for a new one)?"""
        with self._lock:
            return self._name_free(name_key, account_id, _day(now))

    def username_of(self, account_id) -> str | None:
        """The account's username as typed, or None: for its own phone only (server.Browser.phone_view)."""
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT username FROM accounts WHERE id=?", (account_id,)).fetchone()
        return row["username"] if row else None

    def username_changed_on(self, account_id) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT username_changed_on FROM accounts WHERE id=?", (account_id,)).fetchone()
        return row["username_changed_on"] if row else None

    def find_by_username(self, name_key) -> str | None:
        """The account with this username key, or None (the username sign-in; Belong staff's person tools)."""
        if not isinstance(name_key, str) or not name_key:
            return None
        with self._lock:
            row = self._db.execute("SELECT id FROM accounts WHERE username_key=?", (name_key,)).fetchone()
        return row["id"] if row else None

    def set_username(self, account_id: str, username: str, now, change_days: int, hold_days: int) -> str:
        """The account's username, already checked by usernames.problems, in one transaction: free (not another
        account's, not held back for anyone else), at most one change in change_days (the first pick, from none, and
        taking back a name this account holds back, aren't changes), and the old name held back for hold_days, for
        this account alone to take back. Returns "first", "changed", "taken_back" or "same". UsernameTaken, TooSoon."""
        name_key = username.casefold()
        today = _when(now).date()
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT username, username_key, username_changed_on FROM accounts WHERE id=?",
                                       (account_id,)).fetchone()
                if row is None:
                    raise StoreError("No such account.")
                if row["username"] == username:
                    self._db.execute("COMMIT")
                    return "same"
                mine = self._db.execute("SELECT holder FROM username_holds WHERE name_hash=? AND until>?",
                                        (self._hold_hash(name_key), today.isoformat())).fetchone()
                # a name this account itself holds back (its own, only: whether anyone else holds it is never told here)
                taking_back = mine is not None and mine["holder"] is not None and \
                    hmac.compare_digest(mine["holder"], self._holder_hash(account_id))
                same_key = row["username_key"] == name_key  # only its capitals change
                first = row["username"] is None
                changed_on = row["username_changed_on"]
                # The change limit comes before whether the name is free, so an account inside its window learns
                # nothing about other names (it would otherwise be a lookup outside the availability check's limit).
                if not (first or taking_back or same_key) and changed_on is not None:
                    next_day = datetime.fromisoformat(changed_on).date() + timedelta(days=change_days)
                    if today < next_day:
                        raise TooSoon(next_day.isoformat())
                if not self._name_free(name_key, account_id, today.isoformat()):
                    raise UsernameTaken("That username isn't available.")
                if row["username_key"] is not None and not same_key:
                    self._db.execute("INSERT OR REPLACE INTO username_holds(name_hash, holder, until) VALUES (?, ?, ?)",
                                     (self._hold_hash(row["username_key"]), self._holder_hash(account_id),
                                      (today + timedelta(days=hold_days)).isoformat()))
                if taking_back:
                    self._db.execute("DELETE FROM username_holds WHERE name_hash=?", (self._hold_hash(name_key),))
                stamp = changed_on if (first or taking_back or same_key) else today.isoformat()
                self._db.execute("UPDATE accounts SET username=?, username_key=?, username_changed_on=? WHERE id=?",
                                 (username, name_key, stamp, account_id))
                self._db.execute("COMMIT")
            except sqlite3.IntegrityError:
                self._db.execute("ROLLBACK")
                raise UsernameTaken("That username isn't available.")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return "first" if first else "taken_back" if taking_back else "changed"

    def search_usernames(self, fragment: str, limit: int) -> tuple:
        """(up to limit usernames whose key contains this fragment, in order, as typed; whether more match). The
        fragment's LIKE wildcards are escaped, so _ matches only _. For Belong staff's person tools only."""
        frag = fragment.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._lock:
            rows = self._db.execute("SELECT username FROM accounts WHERE username_key LIKE ? ESCAPE '\\' "
                                    "ORDER BY username_key LIMIT ?", (f"%{frag}%", limit + 1)).fetchall()
        return [r["username"] for r in rows[:limit]], len(rows) > limit

    # -- Belong staff's person tools (server.py, admin_people.py): columns outside FACTS, or written only for an account
    # no phone holds (a seated account changes through its slot, so persist_accounts never overwrites it) ------------

    def set_verification(self, account_id: str, verified: bool, by=None) -> bool:
        """An account no phone holds, verified by Belong staff (by "staff") or its verification removed (verified False,
        by None). Its age band and gender stay as they are; a gender kept as stated (gender_stated) stays only while the
        account is verified by the ID check, so it goes either way, and so does the identity document's country
        (id_country: only ever from the ID check), and so does the name on it (id_name). Whether the row was there."""
        if verified and by not in VERIFIED_BY:
            raise StoreError("That isn't a way to be verified.")
        cur = self._write("UPDATE accounts SET verified=?, verified_by=?, gender_stated=0, id_country=NULL, id_name=NULL "
                          "WHERE id=?",
                          (int(bool(verified)), by if verified else None, account_id))
        return cur.rowcount == 1

    def set_daily_tokens(self, account_id: str, tokens) -> bool:
        """The account's own daily allowance on Free, set by Belong staff (a whole number, 0 pauses its agents), or None
        for Free's own number again. Never one of FACTS, so a save from its phone leaves it as it is."""
        if tokens is not None and (not isinstance(tokens, int) or isinstance(tokens, bool) or tokens < 0):
            raise StoreError("That isn't a daily allowance.")
        cur = self._write("UPDATE accounts SET daily_tokens=? WHERE id=?", (tokens, account_id))
        return cur.rowcount == 1

    def daily_tokens_of(self, account_id) -> int | None:
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT daily_tokens FROM accounts WHERE id=?", (account_id,)).fetchone()
        return row["daily_tokens"] if row else None

    def add_notice(self, account_id: str, receipt: dict, line: str, now) -> None:
        """Something Belong staff did to an account no phone holds, kept for its own phone: the receipt (plain data) and
        the line for its main chat, handed over the next time it is seated (take_notices). Gone with the account."""
        self._write("INSERT INTO account_notices(account_id, receipt, line, day) VALUES (?, ?, ?, ?)",
                    (account_id, json.dumps(receipt, sort_keys=True), str(line), _day(now)))

    def take_notices(self, account_id) -> list:
        """The account's waiting notices, oldest first, as [(receipt dict, line)], removed as they are read."""
        if not isinstance(account_id, str):
            return []
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                rows = self._db.execute("SELECT rowid, receipt, line FROM account_notices WHERE account_id=? "
                                        "ORDER BY rowid", (account_id,)).fetchall()
                self._db.execute("DELETE FROM account_notices WHERE account_id=?", (account_id,))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return [(json.loads(r["receipt"]), r["line"]) for r in rows]

    def get(self, account_id) -> dict | None:
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            return None
        out = {k: row[k] for k in row.keys() if k not in UNSHOWN_COLUMNS}
        out["settings"] = json.loads(out["settings"])
        return out

    def save(self, account_id: str, facts: dict, now) -> bool:
        """An account's facts as they are now: only ever an UPDATE of a row that is there, so a late save never brings
        a deleted account back. Whether the row was there. StoreError on a held door key, document or address. The
        identity document's country and the name on it are never written from facts: they stay only while the account
        stays verified by the ID check, and go otherwise."""
        sql, args = self._save_sql(account_id, facts, now)
        try:
            cur = self._write(sql, args)
        except sqlite3.IntegrityError:
            raise StoreError("That change can't be kept.")
        return cur.rowcount == 1

    def _save_sql(self, account_id: str, facts: dict, now) -> tuple:
        """save's one UPDATE and its arguments (keep runs the same inside its own transaction)."""
        args = self._row_args(facts)
        by_id_check = bool(args[6]) and args[14] == "id_check"
        return ("UPDATE accounts SET first_name=?, age_band=?, birth_date=?, gender=?, door=?, door_key=?, verified=?, "
                "id_key=?, plan=?, settings=?, channel_address=?, channel_on=?, channel_updates=?, front=?, "
                "verified_by=?, updated_on=?, id_country=CASE WHEN ? THEN id_country ELSE NULL END, "
                "id_name=CASE WHEN ? THEN id_name ELSE NULL END WHERE id=?",
                (*args, _day(now), int(by_id_check), int(by_id_check), account_id))

    def delete(self, account_id: str, now=None, hold_days: int = 30) -> bool:
        """The account, its sessions, passkeys and payment rows, gone (overwritten on disk), and the write-ahead log
        emptied. In the same transaction: its username held back for hold_days, for nobody (only as a keyed hash); the
        identity document that verified it held for hold_days too (id_holds: its keyed hash and a day), so it can't
        verify a new account straight away; and what Stripe is still owed for it queued in stripe_due (only a Stripe
        id, an action and a day): its ID check sessions redacted, its live subscription canceled, its Stripe customer
        deleted. No Stripe call happens here (payments.Payments.sweep does them, off every lock)."""
        today = _when(now).date() if now is not None else datetime.utcnow().date()
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT username_key, id_key FROM accounts WHERE id=?", (account_id,)).fetchone()
                until = (today + timedelta(days=hold_days)).isoformat()
                if row is not None and row["username_key"] is not None:
                    self._db.execute("INSERT OR REPLACE INTO username_holds(name_hash, holder, until) VALUES (?, NULL, ?)",
                                     (self._hold_hash(row["username_key"]), until))
                if row is not None and row["id_key"]:
                    self._db.execute("INSERT OR REPLACE INTO id_holds(id_key, until) VALUES (?, ?)",
                                     (row["id_key"], until))
                for p in self._db.execute("SELECT kind, state, stripe_id, customer_id, redact_due FROM payments "
                                          "WHERE account_id=?", (account_id,)).fetchall():
                    sid = p["stripe_id"] or ""
                    if sid.startswith("vs_"):
                        self._queue_due(sid, "redact_poll" if p["redact_due"] == 2 else "redact", today.isoformat())
                    elif sid.startswith("sub_") and p["state"] == "live":
                        self._queue_due(sid, "cancel", today.isoformat())
                    elif sid.startswith("cs_test_") and p["state"] in ("creating", "open"):
                        self._queue_due(sid, "expire", today.isoformat())
                    if p["customer_id"]:
                        self._queue_due(p["customer_id"], "delete_customer", today.isoformat())
                cur = self._db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._checkpoint()
        return cur.rowcount == 1

    def all_keys(self) -> list:
        """Every account's door and keyed hashes, for the doors to know what is held: [(id, door, door_key, id_key)]."""
        with self._lock:
            return [tuple(r) for r in self._db.execute("SELECT id, door, door_key, id_key FROM accounts")]

    def count(self, ai: bool = None) -> int:
        """Accounts in all; with ai True only those opened on an AI's sign-in page, with ai False only the others (the
        two have caps of their own: server.Browser.may_open_account)."""
        with self._lock:
            if ai is None:
                return self._db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM accounts WHERE (front='ai')=?", (int(bool(ai)),)).fetchone()[0]

    def counts(self) -> dict:
        """Counts only: accounts in all, by door, by plan, verified or not. Never an id, a name or an address."""
        with self._lock:
            by_door = dict(self._db.execute("SELECT door, COUNT(*) FROM accounts GROUP BY door").fetchall())
            by_plan = dict(self._db.execute("SELECT plan, COUNT(*) FROM accounts GROUP BY plan").fetchall())
            verified = dict(self._db.execute("SELECT verified, COUNT(*) FROM accounts GROUP BY verified").fetchall())
        return {"accounts": sum(by_door.values()), "by_door": {d: by_door.get(d, 0) for d in DOOR_NAMES},
                "by_plan": {p: by_plan.get(p, 0) for p in PLAN_NAMES}, "verified": verified.get(1, 0),
                "not_verified": verified.get(0, 0)}

    def payment_counts(self) -> dict:
        """Counts only, for the admin panel (floored there): ID check fees paid through Stripe (a $0 fee isn't a
        payment) and Monthly subscriptions live now. Never a ref, an account, an amount or a day."""
        with self._lock:
            fees = self._db.execute("SELECT COUNT(*) FROM payments WHERE kind IN ('fee', 'signup_fee') AND "
                                    "state IN ('paid', 'spent') AND amount_cents > 0").fetchone()[0]
            live = self._db.execute("SELECT COUNT(*) FROM payments WHERE kind='monthly' AND state='live'").fetchone()[0]
        return {"fees_paid": fees, "monthly_live": live}


    # -- payments and the ID check through Stripe (payments.py has the flows; nothing here calls Stripe) ---------------

    def _document_free(self, id_key: str, account_id, today: str) -> bool:
        """Lock held. No other account was verified by this document, and it isn't held after a deleted account."""
        other = self._db.execute("SELECT 1 FROM accounts WHERE id_key=? AND id IS NOT ?", (id_key, account_id)).fetchone()
        return other is None and not self._held(id_key, today)

    def _held(self, id_key: str, today: str) -> bool:
        """Lock held. Is this document held after the account it verified was deleted (id_holds)?"""
        return self._db.execute("SELECT 1 FROM id_holds WHERE id_key=? AND until>?", (id_key, today)).fetchone() \
            is not None

    def document_free(self, id_key: str, account_id, now) -> bool:
        """May this document (its keyed hash) verify this account (None: a new one)?"""
        with self._lock:
            return self._document_free(id_key, account_id, _day(now))

    def new_payment(self, kind: str, state: str, now, account_id=None, browser_hash=None, covers=None,
                    amount_cents=None, currency=None) -> str:
        """A new payment row (its ref: 32 random hex characters, the only thing Stripe and URLs ever carry)."""
        if kind not in PAY_KINDS or state not in PAY_STATES or (account_id is None) == (browser_hash is None):
            raise StoreError("That payment can't be kept.")
        ref = secrets.token_hex(16)
        self._write("INSERT INTO payments(ref, account_id, browser_hash, kind, covers, amount_cents, currency, state, "
                    "created_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (ref, account_id, browser_hash, kind, covers, amount_cents, currency, state, _day(now)))
        return ref

    def payment(self, ref) -> dict | None:
        if not isinstance(ref, str) or not REF.fullmatch(ref):
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM payments WHERE ref=?", (ref,)).fetchone()
        return dict(row) if row else None

    def payment_for_stripe(self, stripe_id) -> dict | None:
        if not isinstance(stripe_id, str) or not stripe_id:
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM payments WHERE stripe_id=? ORDER BY rowid DESC",
                                   (stripe_id,)).fetchone()
        return dict(row) if row else None

    def payments_of(self, account_id) -> list:
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT * FROM payments WHERE account_id=? ORDER BY rowid",
                                                      (account_id,))]

    def identity_for(self, covers: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM payments WHERE kind='identity' AND covers=?", (covers,)).fetchone()
        return dict(row) if row else None

    def open_identity_for(self, account_id) -> dict | None:
        """The account's own identity row still under way (open, or verified and waiting for its gender), if any."""
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM payments WHERE account_id=? AND kind='identity' AND state IN "
                                   "('open', 'verified') ORDER BY rowid DESC", (account_id,)).fetchone()
        return dict(row) if row else None

    def _advance(self, ref: str, from_state: str, to_state: str, cols: dict) -> bool:
        """Lock held, inside a transaction. One step of the one-way state machine: only from from_state. An identity
        row reaching an end state is due for redaction; the derived facts go when a row leaves verified."""
        if to_state not in PAY_STATES or from_state in PAY_FINAL or set(cols) - PAY_COLUMNS:
            raise StoreError("That payment step isn't allowed.")
        sets = dict(cols)
        row = self._db.execute("SELECT kind, stripe_id FROM payments WHERE ref=?", (ref,)).fetchone()
        held = (row["stripe_id"] or "") if row is not None else ""
        # A Checkout's id only while it is open, a subscription's only while it is live: no longer needed after.
        if "stripe_id" not in sets and (held.startswith("cs_test_") or (held.startswith("sub_") and to_state != "live")):
            sets["stripe_id"] = None
        if to_state in PAY_FINAL:
            sets["done_on"] = sets.get("done_on") or self._today
            if row is not None and row["kind"] == "identity" and (sets.get("stripe_id") or row["stripe_id"]):
                sets.setdefault("redact_due", 1)
        if from_state == "verified" and to_state != "verified":
            sets.update(age_band=None, birth_date=None, gender=None, id_key=None, id_country=None, id_name=None)
        names = ", ".join(f"{k}=?" for k in sets)
        cur = self._db.execute(f"UPDATE payments SET state=?{', ' + names if names else ''} WHERE ref=? AND state=?",
                               (to_state, *sets.values(), ref, from_state))
        return cur.rowcount == 1

    def advance(self, ref: str, from_state: str, to_state: str, now=None, **cols) -> bool:
        """One step for a row that writes no account (open, expired, failed, ...): whether this call made it."""
        with self._lock:
            self._today = _day(now) if now is not None else datetime.utcnow().date().isoformat()
            self._db.execute("BEGIN IMMEDIATE")
            try:
                won = self._advance(ref, from_state, to_state, cols)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return won

    def set_payment(self, ref: str, **cols) -> bool:
        """Columns of a row that aren't a step (its Stripe ids, redaction progress)."""
        if not cols or set(cols) - PAY_COLUMNS:
            raise StoreError("That payment change isn't allowed.")
        names = ", ".join(f"{k}=?" for k in cols)
        return self._write(f"UPDATE payments SET {names} WHERE ref=?", (*cols.values(), ref)).rowcount == 1

    def begin_identity(self, covers_ref: str, per_day: int, now) -> tuple:
        """The identity row a paid fee, a live Monthly or a paid sign-up covers: (its ref, whether it was made just now),
        in one transaction, so two tabs or a webhook racing a return page get the same one. A new one only while the
        account (or the sign-up's browser) has made fewer than per_day today. StoreError otherwise."""
        today = _day(now)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cover = self._db.execute("SELECT * FROM payments WHERE ref=?", (covers_ref,)).fetchone()
                if cover is None or cover["kind"] == "identity" or cover["state"] not in ("paid", "live"):
                    raise StoreError("Nothing pays for an ID check.")
                row = self._db.execute("SELECT ref FROM payments WHERE kind='identity' AND covers=?",
                                       (covers_ref,)).fetchone()
                if row is not None:
                    self._db.execute("COMMIT")
                    return row["ref"], False
                who = ("account_id", cover["account_id"]) if cover["account_id"] else ("browser_hash",
                                                                                        cover["browser_hash"])
                made = self._db.execute(f"SELECT COUNT(*) FROM payments WHERE kind='identity' AND {who[0]}=? AND "
                                        "created_on=?", (who[1], today)).fetchone()[0]
                if made >= per_day:
                    raise StoreError("Too many ID checks today.")
                ref = secrets.token_hex(16)
                self._db.execute("INSERT INTO payments(ref, account_id, browser_hash, kind, covers, state, created_on) "
                                 "VALUES (?, ?, ?, 'identity', ?, 'creating', ?)",
                                 (ref, cover["account_id"], cover["browser_hash"], covers_ref, today))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return ref, True

    def count_try(self, ref: str, report_id: str, cap: int) -> int | None:
        """A failed try on an identity row, counted once per report (every report counted on the row is kept, in
        counted_vr separated by spaces, so one counted before is never counted again, even after a newer one): the
        tries after it, or None if this report was already counted (or the cap already reached)."""
        if not isinstance(report_id, str) or not report_id or report_id.split() != [report_id]:
            return None
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT tries, counted_vr FROM payments WHERE ref=? AND kind='identity'",
                                       (ref,)).fetchone()
                counted = (row["counted_vr"] or "").split() if row is not None else []
                if row is None or row["tries"] >= cap or report_id in counted:
                    self._db.execute("COMMIT")
                    return None
                self._db.execute("UPDATE payments SET tries=tries+1, counted_vr=? WHERE ref=?",
                                 (" ".join(counted + [report_id]), ref))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
            return row["tries"] + 1

    def apply_payment(self, ref: str, from_state: str, to_state: str, now, account_id=None, facts=None, plan=None,
                      covers_to=None, event_id=None, cols=None) -> tuple:
        """A payment's effect on its account, all or nothing, in one transaction: the row re-read (not in from_state:
        (False, its state)); with facts carrying an id_key, the document checked free (another account's, or held:
        the row fails and is due for redaction: (False, "document")); the account's verified facts or plan written;
        the row advanced (and its covering row to covers_to); event_id recorded. (True, to_state) when this call won.
        facts: {"age_band", "birth_date", "gender", "gender_stated", "id_key", "id_country", "id_name"} from
        payments.facts_from_report, payments.document_country and payments.document_name (the birth date the document's;
        None leaves the account's as it is; the country an ISO code and the name by id_name_ok, anything else kept as
        none)."""
        today = _day(now)
        with self._lock:
            self._today = today
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT * FROM payments WHERE ref=?", (ref,)).fetchone()
                if row is None or row["state"] != from_state:
                    self._db.execute("COMMIT")
                    return False, (row["state"] if row is not None else None)
                target = account_id or row["account_id"]
                if facts is not None and facts.get("id_key") and not self._document_free(facts["id_key"], target,
                                                                                         today):
                    self._advance(ref, from_state, "failed", {})
                    if covers_to and row["covers"]:
                        self._db.execute("UPDATE payments SET state=?, done_on=? WHERE ref=? AND state='paid'",
                                         (covers_to, today, row["covers"]))
                    self._db.execute("COMMIT")
                    return False, "document"
                if target is not None and facts is not None:
                    country, name = facts.get("id_country"), facts.get("id_name")
                    cur = self._db.execute(
                        "UPDATE accounts SET verified=1, verified_by='id_check', age_band=?, "
                        "birth_date=COALESCE(?, birth_date), gender=?, gender_stated=?, id_key=?, id_country=?, "
                        "id_name=?, updated_on=? WHERE id=?",
                        (facts["age_band"], facts.get("birth_date"), facts["gender"],
                         int(bool(facts.get("gender_stated"))), facts["id_key"],
                         country if isinstance(country, str) and COUNTRY.fullmatch(country) else None,
                         name if id_name_ok(name) else None, today, target))
                    if cur.rowcount != 1:
                        raise StoreError("No such account.")
                if target is not None and plan is not None:
                    if plan not in PLAN_NAMES:
                        raise StoreError("No such plan.")
                    self._db.execute("UPDATE accounts SET plan=?, updated_on=? WHERE id=?", (plan, today, target))
                cols = dict(cols or {})
                if account_id is not None and row["account_id"] is None:
                    cols["account_id"] = target
                self._advance(ref, from_state, to_state, cols)
                if covers_to and row["covers"]:
                    self._db.execute("UPDATE payments SET state=?, done_on=? WHERE ref=? AND state='paid'",
                                     (covers_to, today, row["covers"]))
                if event_id is not None:
                    self._db.execute("INSERT OR IGNORE INTO stripe_events(id, seen_on) VALUES (?, ?)", (event_id, today))
                self._db.execute("COMMIT")
            except sqlite3.IntegrityError:
                self._db.execute("ROLLBACK")
                # The backstop for the unique document index (a race the check above lost): only then is the document
                # the reason. Any other constraint (an account deleted meanwhile, say) is an ordinary failure.
                if facts is not None and facts.get("id_key") and \
                        not self._document_free(facts["id_key"], account_id or row["account_id"], today):
                    self.advance(ref, from_state, "failed", now)
                    return False, "document"
                raise StoreError("That payment couldn't be applied.")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return True, to_state

    def end_plan_row(self, ref: str, now, account_plan: str = "free") -> bool:
        """A live Monthly row ended (canceled at Stripe, or by the person) and its account on Free, together."""
        with self._lock:
            self._today = _day(now)
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT account_id FROM payments WHERE ref=? AND state='live'", (ref,)).fetchone()
                won = row is not None and self._advance(ref, "live", "ended", {})
                if won and row["account_id"]:
                    self._db.execute("UPDATE accounts SET plan=?, updated_on=? WHERE id=?",
                                     (account_plan, _day(now), row["account_id"]))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return bool(won)

    def event_seen(self, event_id) -> bool:
        """Was this webhook event already handled? Read only: an event is recorded only once it was handled."""
        with self._lock:
            return self._db.execute("SELECT 1 FROM stripe_events WHERE id=?", (event_id,)).fetchone() is not None

    def record_event(self, event_id: str, now) -> None:
        self._write("INSERT OR IGNORE INTO stripe_events(id, seen_on) VALUES (?, ?)", (event_id, _day(now)))

    def _queue_due(self, stripe_id: str, action: str, day: str) -> None:
        if action not in DUE_ACTIONS:
            raise StoreError("That isn't something Stripe is owed.")
        self._db.execute("INSERT OR REPLACE INTO stripe_due(stripe_id, action, next_on) VALUES (?, ?, ?)",
                         (stripe_id, action, day))

    def queue_due(self, stripe_id: str, action: str, now) -> None:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._queue_due(stripe_id, action, _day(now))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def stripe_due(self, now) -> list:
        """What Stripe is owed for deleted accounts, due today: [(stripe id, action)]."""
        with self._lock:
            return [(r["stripe_id"], r["action"]) for r in self._db.execute(
                "SELECT stripe_id, action FROM stripe_due WHERE next_on<=? ORDER BY stripe_id", (_day(now),))]

    def due_done(self, stripe_id: str) -> None:
        self._write("DELETE FROM stripe_due WHERE stripe_id=?", (stripe_id,))

    def due_later(self, stripe_id: str, action: str, next_on: str) -> None:
        self._write("UPDATE stripe_due SET action=?, next_on=? WHERE stripe_id=?", (action, next_on, stripe_id))

    def redactions_due(self, now) -> list:
        """Identity rows whose session Stripe should redact (redact_due 1) or whose redaction is being checked (2)."""
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM payments WHERE kind='identity' AND redact_due IN (1, 2) AND stripe_id IS NOT NULL "
                "AND (redact_next IS NULL OR redact_next<=?) ORDER BY rowid", (_day(now),))]

    def stale_checkouts(self, now) -> list:
        """Checkouts still open from before yesterday, so at least a day old (the sweep expires them)."""
        cutoff = (_when(now).date() - timedelta(days=1)).isoformat()
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM payments WHERE state='open' AND stripe_id LIKE 'cs_test_%' AND created_on<?",
                (cutoff,))]

    def stale_identities(self, now, days: int) -> list:
        """Identity rows still under way (creating, open, or verified and waiting for their last step) begun more than
        days - 1 calendar days ago, so at least a day old when days is 2 (the sweep ends them)."""
        cutoff = (_when(now).date() - timedelta(days=days - 1)).isoformat()
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM payments WHERE kind='identity' AND state IN ('creating', 'open', 'verified') AND "
                "created_on<? ORDER BY rowid", (cutoff,))]

    def id_country(self, account_id):
        """The country of the identity document that verified this account (an ISO 3166-1 alpha-2 code), or None: only
        for an account verified by the ID check. For the country step of Belong's proof check alone (proof_check.py)."""
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT id_country, verified, verified_by FROM accounts WHERE id=?",
                                   (account_id,)).fetchone()
        if row is None or not row["verified"] or row["verified_by"] != "id_check":
            return None
        c = row["id_country"]
        return c if isinstance(c, str) and COUNTRY.fullmatch(c) else None

    def id_country_accounts(self) -> list:
        """The ids of the accounts verified by the ID check whose identity document gave a country (never the country
        itself): the only candidates when Belong's proof check looks up an applicant's country at the moment it runs
        (DemoSession._applicant_country)."""
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT id FROM accounts WHERE id_country IS NOT NULL AND verified=1 AND verified_by='id_check'")]

    def set_id_country(self, account_id: str, country) -> None:
        """A new account opened straight through the ID check (DemoSession.open_signup): its identity document's country,
        from its own payments row, written only on an account verified by the ID check, and only as an ISO code."""
        if isinstance(country, str) and COUNTRY.fullmatch(country):
            self._write("UPDATE accounts SET id_country=? WHERE id=? AND verified=1 AND verified_by='id_check'",
                        (country, account_id))

    def id_name(self, account_id):
        """The name printed on the identity document that verified this account, as the ID check read it, or None: only
        for an account verified by the ID check. For that account's own public badge proof checks alone, in place of a
        photo of its identity document (DemoSession._applicant_name); never shown to anyone."""
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT id_name, verified, verified_by FROM accounts WHERE id=?",
                                   (account_id,)).fetchone()
        if row is None or not row["verified"] or row["verified_by"] != "id_check":
            return None
        return row["id_name"] if id_name_ok(row["id_name"]) else None

    def id_name_accounts(self) -> list:
        """The ids of the accounts verified by the ID check that keep their identity document's name (never the name):
        the only candidates when Belong's proof check looks up an applicant's name at the moment it runs."""
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT id FROM accounts WHERE id_name IS NOT NULL AND verified=1 AND verified_by='id_check'")]

    def set_id_name(self, account_id: str, name) -> None:
        """A new account opened straight through the ID check (DemoSession.open_signup): the name on its identity
        document, from its own payments row, written only on an account verified by the ID check, only by id_name_ok."""
        if id_name_ok(name):
            self._write("UPDATE accounts SET id_name=? WHERE id=? AND verified=1 AND verified_by='id_check'",
                        (name, account_id))

    def mark_gender_stated(self, account_id: str) -> None:
        """A gender the person chose themselves because their document gave none (payments.py): kept as stated."""
        self._write("UPDATE accounts SET gender_stated=1 WHERE id=?", (account_id,))

    def gender_stated_of(self, account_id) -> bool:
        if not isinstance(account_id, str):
            return False
        with self._lock:
            row = self._db.execute("SELECT gender_stated FROM accounts WHERE id=?", (account_id,)).fetchone()
        return bool(row and row["gender_stated"])

    # -- what a session of real accounts keeps across restarts (version 19; demo.py decides what, never this store) ---

    RECEIPTS_PAGE = 5000  # kept receipts read this many at a time (kept_receipts), never the whole log at once

    def pin_seed(self, seed: int) -> bool:
        """The seed the receipt log's commitments are keyed from (the Warden's audit key), pinned in meta the first time:
        False, and nothing changed, if receipts are kept under another one (a log is continued only under its own key);
        True otherwise, the seed then pinned."""
        if type(seed) is not int:
            raise StoreError("The seed is a whole number.")
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key='audit_seed'").fetchone()
            if row is not None and row["value"] == str(seed):
                return True
            if row is not None and self._db.execute("SELECT 1 FROM receipts LIMIT 1").fetchone() is not None:
                return False
            self._write("INSERT OR REPLACE INTO meta(key, value) VALUES ('audit_seed', ?)", (str(seed),))
            return True

    def receipt_count(self) -> int:
        """How many receipts the kept log holds."""
        with self._lock:
            return self._db.execute("SELECT IFNULL(MAX(seq) + 1, 0) FROM receipts").fetchone()[0]

    def kept_receipts(self):
        """The kept receipt log, oldest first, as receipt dicts (warden.Receipt.to_dict), read a page at a time."""
        after = -1
        while True:
            with self._lock:
                rows = self._db.execute("SELECT seq, check_name, result, timestamp, commitment, hash FROM receipts "
                                        "WHERE seq > ? ORDER BY seq LIMIT ?", (after, self.RECEIPTS_PAGE)).fetchall()
            for r in rows:
                yield {"seq": r["seq"], "check": r["check_name"], "result": r["result"], "timestamp": r["timestamp"],
                       "commitment": r["commitment"], "hash": r["hash"]}
            if len(rows) < self.RECEIPTS_PAGE:
                return
            after = rows[-1]["seq"]

    @staticmethod
    def _body(value) -> str:
        """A kept row's body: plain JSON (lists, dicts, strings, numbers, booleans, None), never anything else."""
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            raise StoreError("That can't be kept.")

    def keep(self, receipts=(), board_events=(), account_state=(), listing_state=(), drop_listings=(), intros=(),
             drop_intros=(), messages=(), chat_links=(), drop_chat_links=(), session_state=(), facts=(),
             compact=None) -> dict:
        """What changed in a session of real accounts since its last save, all in one transaction (nothing of it kept if
        any part fails, so the next save tries it all again). Each is a list:

          facts          (account_id, facts, now): an account's facts as save writes them, in this same transaction, so
                         its row and the board's record of it never part on a crash. One that save would refuse (a held
                         door key, say) is left out alone (its own savepoint), as save would refuse it, and said in the
                         answer: {account_id: True when its row was written, False when there
                         is no such row (deleted meanwhile), None when it was refused}

          receipts       receipt dicts (warden.Receipt.to_dict), each the next one in the log (a trigger refuses any
                         other); never changed or deleted after
          board_events   (change, kind, account_id, subject, body): one board change for a kept account ("put": subject
                         the listing id, body the listing; "person": subject its board id, body its facts; "withdraw":
                         subject the listing id, no body)
          account_state  (account_id, body); listing_state (listing_id, account_id, body); drop_listings: listing ids
          intros         (intro_id, a_account, b_account, body): an account id, or None for a simulated test person;
                         drop_intros: intro ids (their messages and chat links go with them)
          messages       (intro_id, idx, body)
          chat_links     (digest, account_id, intro_id, body); drop_chat_links: digests
          session_state  (name, body)
          compact        None, or a function (intro bodies, [(listing_id, body)] of listing_state) -> {listing id: the
                         board changes something kept is read at}: the kept board is then cut to what restoring it
                         needs, after the rest of the batch (_compact_board)

        Bodies are plain JSON values. A row about an account that is no longer here (deleted meanwhile), or about an
        introduction that isn't, is left out, so a late save never brings back anything a delete removed."""
        def account_ok(*ids) -> str:
            return " AND ".join("(? IS NULL OR EXISTS (SELECT 1 FROM accounts WHERE id=?))" for _ in ids)

        written = {}
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for account_id, account_facts, now in facts:
                    sql, args = self._save_sql(account_id, account_facts, now)
                    self._db.execute("SAVEPOINT facts")
                    try:
                        written[account_id] = self._db.execute(sql, args).rowcount == 1
                        self._db.execute("RELEASE facts")
                    except sqlite3.IntegrityError:
                        self._db.execute("ROLLBACK TO facts")
                        self._db.execute("RELEASE facts")
                        written[account_id] = None
                for r in receipts:
                    self._db.execute("INSERT INTO receipts(seq, check_name, result, timestamp, commitment, hash) "
                                     "VALUES (?, ?, ?, ?, ?, ?)", (r["seq"], r["check"], r["result"], r["timestamp"],
                                                                   r["commitment"], r["hash"]))
                for change, kind, account_id, subject, body in board_events:
                    self._db.execute("INSERT INTO board_events(change, kind, account_id, subject, body) SELECT ?, ?, ?, "
                                     "?, ? WHERE EXISTS (SELECT 1 FROM accounts WHERE id=?)",
                                     (change, kind, account_id, subject, None if body is None else self._body(body),
                                      account_id))
                for account_id, body in account_state:
                    self._db.execute("INSERT INTO account_state(account_id, body) SELECT ?, ? WHERE EXISTS (SELECT 1 "
                                     "FROM accounts WHERE id=?) ON CONFLICT(account_id) DO UPDATE SET "
                                     "body=excluded.body", (account_id, self._body(body), account_id))
                for listing_id, account_id, body in listing_state:
                    self._db.execute("INSERT INTO listing_state(listing_id, account_id, body) SELECT ?, ?, ? WHERE "
                                     "EXISTS (SELECT 1 FROM accounts WHERE id=?) ON CONFLICT(listing_id) DO UPDATE SET "
                                     "body=excluded.body WHERE listing_state.account_id=excluded.account_id",
                                     (listing_id, account_id, self._body(body), account_id))
                for listing_id in drop_listings:
                    self._db.execute("DELETE FROM listing_state WHERE listing_id=?", (listing_id,))
                for intro_id, a, b, body in intros:
                    if a is None and b is None:
                        raise StoreError("An introduction is kept only with a kept account on it.")
                    self._db.execute("INSERT INTO intros(intro_id, a_account, b_account, body) SELECT ?, ?, ?, ? WHERE "
                                     + account_ok(a, b) + " ON CONFLICT(intro_id) DO UPDATE SET body=excluded.body "
                                     "WHERE intros.a_account IS excluded.a_account AND "
                                     "intros.b_account IS excluded.b_account",
                                     (intro_id, a, b, self._body(body), a, a, b, b))
                for intro_id in drop_intros:
                    self._db.execute("DELETE FROM intros WHERE intro_id=?", (intro_id,))
                for intro_id, idx, body in messages:
                    self._db.execute("INSERT INTO messages(intro_id, idx, body) SELECT ?, ?, ? WHERE EXISTS (SELECT 1 "
                                     "FROM intros WHERE intro_id=?) ON CONFLICT(intro_id, idx) DO UPDATE SET "
                                     "body=excluded.body", (intro_id, idx, self._body(body), intro_id))
                for digest, account_id, intro_id, body in chat_links:
                    self._db.execute("INSERT INTO chat_links(digest, account_id, intro_id, body) SELECT ?, ?, ?, ? "
                                     "WHERE EXISTS (SELECT 1 FROM accounts WHERE id=?) AND EXISTS (SELECT 1 FROM intros "
                                     "WHERE intro_id=?) ON CONFLICT(digest) DO UPDATE SET body=excluded.body WHERE "
                                     "chat_links.account_id=excluded.account_id AND "
                                     "chat_links.intro_id=excluded.intro_id",
                                     (digest, account_id, intro_id, self._body(body), account_id, intro_id))
                for digest in drop_chat_links:
                    self._db.execute("DELETE FROM chat_links WHERE digest=?", (digest,))
                for name, body in session_state:
                    self._db.execute("INSERT INTO session_state(name, body) VALUES (?, ?) ON CONFLICT(name) DO UPDATE "
                                     "SET body=excluded.body", (name, self._body(body)))
                if compact is not None:
                    self._compact_board(compact)
                self._db.execute("COMMIT")
            except BaseException as e:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                if isinstance(e, sqlite3.Error):
                    raise StoreError(f"That wasn't kept: {e}")
                raise
            self._private()
        return written

    def _compact_board(self, refs_of) -> None:
        """The kept board cut to what restoring it needs (inside keep's transaction): an earlier version of a listing,
        and a deleted listing, hidden details and all, are kept only while something kept is read at a board change
        they were live at (a match or a question made from them, refs_of's answer), and a deleted listing only while
        that or its person's phone still holds it (listing_state). Of each listing, the puts kept are its latest (while
        it is live, held on a phone or read at all) and the one live at each change it is read at; a deleted listing
        kept at all keeps its withdrawal. Every other put becomes a row of its person's account facts alone, at the same
        change, so the board's record of each person stays as it was at every change; and the account facts rows before
        the account's first put still kept go (nothing is read at them: the board holds no person before a listing of
        theirs). Each row keeps its own change number (gaps are allowed). Nothing else is touched; with secure_delete on,
        what goes is overwritten."""
        def load(text):
            try:
                return None if text is None else json.loads(text)
            except ValueError:
                raise StoreError("A kept row isn't readable.")

        intros = [load(r["body"]) for r in self._db.execute("SELECT body FROM intros")]
        held = [(r["listing_id"], load(r["body"]))
                for r in self._db.execute("SELECT listing_id, body FROM listing_state")]
        refs = refs_of(intros, held)
        held_ids = {lid for lid, _ in held}
        rows = self._db.execute("SELECT change, kind, account_id, subject, body FROM board_events "
                                "ORDER BY change").fetchall()
        puts, withdrawn, account_of = {}, {}, {}
        for r in rows:
            if r["kind"] == "put":
                puts.setdefault(r["subject"], []).append(r["change"])
                account_of[r["subject"]] = r["account_id"]
            elif r["kind"] == "withdraw":
                withdrawn[r["subject"]] = r["change"]
        kept_puts, drop = set(), set()
        for subject, changes in puts.items():
            read_at = {c for c in refs.get(subject, ()) if type(c) is int}
            mine = set()
            if subject not in withdrawn or subject in held_ids or read_at:
                mine.add(changes[-1])
            for c in read_at:
                live = [p for p in changes if p <= c]
                if live:
                    mine.add(live[-1])
            kept_puts |= mine
            if not mine and subject in withdrawn:
                drop.add(withdrawn[subject])
        first = {}
        for r in rows:
            if r["kind"] == "put" and r["change"] in kept_puts:
                first.setdefault(r["account_id"], r["change"])
        for r in rows:
            if r["kind"] == "withdraw" or r["change"] in kept_puts:
                continue
            start = first.get(r["account_id"])
            if start is None or r["change"] < start:
                drop.add(r["change"])
            elif r["kind"] == "put":
                person = (load(r["body"]) or {}).get("person")
                person_id = person.get("id") if isinstance(person, dict) else None
                if not isinstance(person_id, str):
                    raise StoreError("A kept row isn't readable.")
                self._db.execute("UPDATE board_events SET kind='person', subject=?, body=? WHERE change=?",
                                 (person_id, self._body(person), r["change"]))
        for change in sorted(drop):
            self._db.execute("DELETE FROM board_events WHERE change=?", (change,))

    def kept(self) -> dict:
        """Everything a session of real accounts kept besides the receipt log, as plain data, for it to restore: board
        events by change number, [(change, kind, account_id, subject, body)]; account_state {account_id: body};
        listing_state [(listing_id, account_id, body)]; intros [(intro_id, a_account, b_account, body)]; messages
        {intro_id: [(idx, body)] in order}; chat_links [(digest, account_id, intro_id, body)]; session_state
        {name: body}. A body that isn't JSON raises StoreError (nothing is restored from a damaged database)."""
        def load(text):
            try:
                return None if text is None else json.loads(text)
            except ValueError:
                raise StoreError("A kept row isn't readable.")

        with self._lock:
            out = {
                "board_events": [(r["change"], r["kind"], r["account_id"], r["subject"], load(r["body"]))
                                 for r in self._db.execute("SELECT change, kind, account_id, subject, body FROM "
                                                           "board_events ORDER BY change")],
                "account_state": {r["account_id"]: load(r["body"])
                                  for r in self._db.execute("SELECT account_id, body FROM account_state")},
                "listing_state": [(r["listing_id"], r["account_id"], load(r["body"]))
                                  for r in self._db.execute("SELECT listing_id, account_id, body FROM listing_state "
                                                            "ORDER BY rowid")],
                "intros": [(r["intro_id"], r["a_account"], r["b_account"], load(r["body"]))
                           for r in self._db.execute("SELECT intro_id, a_account, b_account, body FROM intros "
                                                     "ORDER BY rowid")],
                "messages": {},
                "chat_links": [(r["digest"], r["account_id"], r["intro_id"], load(r["body"]))
                               for r in self._db.execute("SELECT digest, account_id, intro_id, body FROM chat_links")],
                "session_state": {r["name"]: load(r["body"])
                                  for r in self._db.execute("SELECT name, body FROM session_state")},
            }
            for r in self._db.execute("SELECT intro_id, idx, body FROM messages ORDER BY intro_id, idx"):
                out["messages"].setdefault(r["intro_id"], []).append((r["idx"], load(r["body"])))
        return out

    # -- sessions -----------------------------------------------------------------------------------------------

    def new_session(self, account_id: str, now) -> str:
        """A new signed-in browser: a fresh random token (returned once, for its cookie); only its SHA-256 is kept."""
        token = secrets.token_urlsafe(32)
        stamp = _stamp(_when(now))
        self._write("INSERT INTO sessions(token_hash, account_id, created_at, last_seen_at) VALUES (?, ?, ?, ?)",
                    (token_hash(token), account_id, stamp, stamp))
        self._write("UPDATE accounts SET unreachable_since=NULL WHERE id=? AND unreachable_since IS NOT NULL",
                    (account_id,))
        return token

    @staticmethod
    def _cutoffs(now, days: int, max_days: int) -> tuple:
        t = _when(now)
        return _stamp(t - timedelta(days=days)), _stamp(t - timedelta(days=max_days))

    def session(self, token, now, days: int, max_days: int) -> tuple:
        """(the account a session token signs in, whether its last visit was just written) or (None, False): live
        while its last visit is less than `days` ago (the number as it is now) and it began less than `max_days` ago.
        Its last visit is written at most once an hour."""
        if not isinstance(token, str) or not 20 <= len(token) <= 256:
            return None, False
        seen_after, made_after = self._cutoffs(now, days, max_days)
        h = token_hash(token)
        with self._lock:
            row = self._db.execute("SELECT account_id, created_at, last_seen_at FROM sessions WHERE token_hash=?",
                                   (h,)).fetchone()
            if row is None or not (row["last_seen_at"] > seen_after and row["created_at"] > made_after):
                return None, False
            touched = _when(now) - _when(row["last_seen_at"]) >= TOUCH_EVERY
            if touched:
                self._write("UPDATE sessions SET last_seen_at=? WHERE token_hash=?", (_stamp(_when(now)), h))
            return row["account_id"], touched

    def end_session(self, token) -> None:
        if isinstance(token, str):
            self._write("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))

    def end_all(self, account_id: str) -> int:
        """Every session of the account ended, and every connection of an AI with them ("Log out of every device ...
        and disconnects your AIs")."""
        self._write("DELETE FROM oauth_grants WHERE account_id=?", (account_id,))
        return self._write("DELETE FROM sessions WHERE account_id=?", (account_id,)).rowcount

    def live_sessions(self, account_id: str, now, days: int, max_days: int) -> int:
        seen_after, made_after = self._cutoffs(now, days, max_days)
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM sessions WHERE account_id=? AND last_seen_at>? AND "
                                    "created_at>?", (account_id, seen_after, made_after)).fetchone()[0]

    @staticmethod
    def _grant_live_sql(hosts) -> tuple:
        """The SQL (for a grant aliased g) and its arguments for a live connection: used in the last GRANT_IDLE_DAYS,
        made less than GRANT_MAX_DAYS ago, and (with hosts) made at an address this server still answers to."""
        sql = "g.last_used_on>? AND g.created_on>?"
        if hosts is not None:
            hosts = sorted(hosts)
            sql += " AND g.host IN (" + ",".join("?" * len(hosts)) + ")" if hosts else " AND 0"
        return sql, tuple(hosts or ())

    @staticmethod
    def _grant_cutoffs(now) -> tuple:
        today = _when(now).date()
        return (str(today - timedelta(days=GRANT_IDLE_DAYS)), str(today - timedelta(days=GRANT_MAX_DAYS)))

    def live_grants(self, account_id: str, now, hosts=None) -> int:
        sql, args = self._grant_live_sql(hosts)
        with self._lock:
            return self._db.execute(f"SELECT COUNT(*) FROM oauth_grants g WHERE g.account_id=? AND {sql}",
                                    (account_id, *self._grant_cutoffs(now), *args)).fetchone()[0]

    def reachable(self, account_id: str, now, days: int, max_days: int, hosts=None) -> bool:
        """Can anyone ever sign back in to this account: a password, Google, a live session, a passkey, or a live
        connection of an AI (with hosts: made at an address this server still answers to)? An address confirmed while
        the message channel ran is kept but signs nobody in, so it never counts."""
        row = self.get(account_id)
        if row is None:
            return False
        return self._signs_in(account_id) or bool(self.passkeys_of(account_id)) or \
            self.live_sessions(account_id, now, days, max_days) > 0 or self.live_grants(account_id, now, hosts) > 0

    def _unreachable_sql(self, now, days: int, max_days: int, hosts) -> tuple:
        seen_after, made_after = self._cutoffs(now, days, max_days)
        sql, args = self._grant_live_sql(hosts)
        return ("password_hash IS NULL AND google_key IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.account_id=a.id AND s.last_seen_at>? AND "
                "s.created_at>?) "
                "AND NOT EXISTS (SELECT 1 FROM passkeys p WHERE p.account_id=a.id) "
                f"AND NOT EXISTS (SELECT 1 FROM oauth_grants g WHERE g.account_id=a.id AND {sql})",
                (seen_after, made_after, *self._grant_cutoffs(now), *args))

    def mark_unreachable(self, account_id: str, now, days: int, max_days: int, hosts=None) -> bool:
        """After a token event (a connection revoked, reused or run out; oauth.py): an account it left with no way back
        in starts its GRACE_DAYS clock (if not already on it), instead of being deleted at once. Whether it is on it."""
        where, args = self._unreachable_sql(now, days, max_days, hosts)
        cur = self._write(f"UPDATE accounts SET unreachable_since=? WHERE id=? AND unreachable_since IS NULL AND "
                          f"id IN (SELECT a.id FROM accounts a WHERE {where})", (_day(now), account_id, *args))
        with self._lock:
            row = self._db.execute("SELECT unreachable_since FROM accounts WHERE id=?", (account_id,)).fetchone()
        return cur.rowcount == 1 or (row is not None and row["unreachable_since"] is not None)

    def purge(self, now, days: int, max_days: int, hosts=None) -> list:
        """Expired sessions and connections deleted; returns the accounts nobody can ever sign back into (no live
        session, no passkey, no password or Google, no live connection of an AI), for the caller to delete through the
        same path as Delete account. An account whose last connection just ran out starts the GRACE_DAYS clock rather
        than going at once; one on the clock goes once it has run, or comes off it if it became reachable again. The
        clause on live connections is in this SQL itself, so nothing here can delete an account one still holds."""
        seen_after, made_after = self._cutoffs(now, days, max_days)
        idle, oldest = self._grant_cutoffs(now)
        grace = str(_when(now).date() - timedelta(days=GRACE_DAYS))
        where, args = self._unreachable_sql(now, days, max_days, hosts)
        with self._lock:
            ran_out = [r["account_id"] for r in self._db.execute(
                "SELECT DISTINCT account_id FROM oauth_grants WHERE last_used_on<=? OR created_on<=?", (idle, oldest))]
            self._write("DELETE FROM sessions WHERE last_seen_at<=? OR created_at<=?", (seen_after, made_after))
            self._write("DELETE FROM oauth_grants WHERE last_used_on<=? OR created_on<=?", (idle, oldest))
            self._write("DELETE FROM username_holds WHERE until<=?", (_day(now),))
            self._write("DELETE FROM id_holds WHERE until<=?", (_day(now),))
            self._write("DELETE FROM stripe_events WHERE seen_on<=?",
                        ((_when(now) - timedelta(days=EVENTS_KEPT_DAYS)).date().isoformat(),))
            for account_id in ran_out:
                self.mark_unreachable(account_id, now, days, max_days, hosts)
            self._write(f"UPDATE accounts SET unreachable_since=NULL WHERE unreachable_since IS NOT NULL AND "
                        f"id NOT IN (SELECT a.id FROM accounts a WHERE {where})", args)
            rows = self._db.execute(f"SELECT id FROM accounts a WHERE {where} AND "
                                    "(a.unreachable_since IS NULL OR a.unreachable_since<=?)", (*args, grace)).fetchall()
            self._checkpoint()
        return [r["id"] for r in rows]

    # -- signing in with a password or Google (signin.py has the rules; version 5's columns) --------------------------

    def _signs_in(self, account_id: str) -> bool:
        with self._lock:
            row = self._db.execute("SELECT password_hash, google_key FROM accounts WHERE id=?", (account_id,)).fetchone()
        return row is not None and (row["password_hash"] is not None or row["google_key"] is not None)

    def find_by_login_key(self, key_hash) -> str | None:
        """The account that signs in with the address this keyed hash is of (signin.login_key), or None."""
        if not isinstance(key_hash, str) or not key_hash:
            return None
        with self._lock:
            row = self._db.execute("SELECT id FROM accounts WHERE login_key=?", (key_hash,)).fetchone()
        return row["id"] if row else None

    def find_by_google(self, key_hash) -> str | None:
        """The account a Google account's keyed hash (signin.google_key) signs in, or None."""
        if not isinstance(key_hash, str) or not key_hash:
            return None
        with self._lock:
            row = self._db.execute("SELECT id FROM accounts WHERE google_key=?", (key_hash,)).fetchone()
        return row["id"] if row else None

    def set_login(self, account_id: str, address, key_hash) -> bool:
        """The account's sign-in address (as typed, for its own page) and its keyed hash; None for both clears it.
        StoreError if another account has it (the unique index is the authority)."""
        try:
            cur = self._write("UPDATE accounts SET login_email=?, login_key=? WHERE id=?", (address, key_hash, account_id))
        except sqlite3.IntegrityError:
            raise StoreError("That email can't be used for a new account.")
        return cur.rowcount == 1

    def set_password(self, account_id: str, stored: str, now) -> bool:
        """The account's password hash (signin.hash_password) and the day it was set."""
        return self._write("UPDATE accounts SET password_hash=?, password_on=? WHERE id=?",
                           (stored, _day(now), account_id)).rowcount == 1

    def password_hash_of(self, account_id) -> str | None:
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT password_hash FROM accounts WHERE id=?", (account_id,)).fetchone()
        return row["password_hash"] if row else None

    def set_google(self, account_id: str, key_hash) -> bool:
        """The keyed hash of the Google account that signs in to this account (None: none). StoreError if another
        account has it."""
        try:
            cur = self._write("UPDATE accounts SET google_key=? WHERE id=?", (key_hash, account_id))
        except sqlite3.IntegrityError:
            raise StoreError("This Google account is used by another Belong account.")
        return cur.rowcount == 1

    def login_facts(self, account_id) -> dict | None:
        """What the account's own page shows of how it signs in: its sign-in address, whether it has a password (and
        the day it was set) and whether Google signs it in. Never the hashes."""
        if not isinstance(account_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT login_email, password_hash, password_on, google_key FROM accounts WHERE id=?",
                                   (account_id,)).fetchone()
        if row is None:
            return None
        return {"login_email": row["login_email"], "password_set": row["password_hash"] is not None,
                "password_on": row["password_on"], "google": row["google_key"] is not None}

    def no_way_in(self) -> int:
        """How many accounts have no password and no Google (count only): they come back through an old session, a
        passkey or an AI's connection, and are then asked to add a password."""
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM accounts WHERE password_hash IS NULL AND google_key IS NULL"
                                    ).fetchone()[0]

    # -- Belong staff: set only on the server (python3 -m belong staff), read on every staff request ---------------

    def is_staff(self, account_id) -> bool:
        if not isinstance(account_id, str):
            return False
        with self._lock:
            row = self._db.execute("SELECT staff FROM accounts WHERE id=?", (account_id,)).fetchone()
        return bool(row and row["staff"] == 1)

    def set_staff(self, username, on: bool) -> bool:
        """The account with exactly this username (case ignored) marked as staff or not. Whether there is one."""
        if not isinstance(username, str) or not username:
            return False
        return self._write("UPDATE accounts SET staff=? WHERE username_key=?",
                           (1 if on else 0, username.casefold())).rowcount == 1

    def staff_usernames(self) -> list:
        with self._lock:
            return sorted(r["username"] or "" for r in self._db.execute("SELECT username FROM accounts WHERE staff=1"))

    def session_made(self, token) -> str | None:
        """When this session token's session began (its stamp), or None."""
        if not isinstance(token, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT created_at FROM sessions WHERE token_hash=?", (token_hash(token),)).fetchone()
        return row["created_at"] if row else None

    def end_others(self, account_id: str, keep_token) -> int:
        """Every session of the account but this one ended (a password change)."""
        return self._write("DELETE FROM sessions WHERE account_id=? AND token_hash<>?",
                           (account_id, token_hash(keep_token or ""))).rowcount

    # -- passkeys (checked by passkeys.py; kept here) -------------------------------------------------------------

    def add_passkey(self, account_id: str, credential_id: str, public_key: bytes, kty: int, alg: int, sign_count: int,
                    label: str, now) -> None:
        try:
            self._write("INSERT INTO passkeys(credential_id, account_id, public_key, kty, alg, sign_count, label, "
                        "created_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (credential_id, account_id, public_key, int(kty), int(alg), int(sign_count),
                         str(label)[:40] or "Passkey", _day(now)))
        except sqlite3.IntegrityError:
            raise StoreError("That passkey can't be added.")
        self._write("UPDATE accounts SET unreachable_since=NULL WHERE id=?", (account_id,))

    def passkey(self, credential_id) -> dict | None:
        if not isinstance(credential_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM passkeys WHERE credential_id=?", (credential_id,)).fetchone()
        return dict(row) if row else None

    def passkeys_of(self, account_id: str) -> list:
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT credential_id, label, alg, created_on, last_used_on FROM passkeys WHERE account_id=? "
                "ORDER BY created_on, credential_id", (account_id,))]

    def remove_passkey(self, account_id: str, credential_id: str) -> bool:
        with self._lock:
            cur = self._write("DELETE FROM passkeys WHERE account_id=? AND credential_id=?", (account_id, credential_id))
            self._checkpoint()
        return cur.rowcount == 1

    def rename_passkey(self, account_id: str, credential_id: str, label: str) -> bool:
        """The person's own name for one of their passkeys (only theirs: the account is part of the match)."""
        cur = self._write("UPDATE passkeys SET label=? WHERE account_id=? AND credential_id=?",
                          (str(label)[:40] or "Passkey", account_id, credential_id))
        return cur.rowcount == 1

    def bump_counter(self, credential_id: str, new: int, now) -> bool:
        """A sign-in's counter, written only if it still moves forward from what is stored (or stays 0 for a passkey
        that never counts): a compare-and-set, so of two sign-ins with the same counter (a copied passkey, used at the
        same moment) only one wins. Whether this one did."""
        if not isinstance(new, int) or isinstance(new, bool) or not 0 <= new < 2 ** 32:
            return False
        cur = self._write("UPDATE passkeys SET sign_count=?, last_used_on=? WHERE credential_id=? AND "
                          "(sign_count < ? OR (sign_count = 0 AND ? = 0))", (new, _day(now), credential_id, new, new))
        return cur.rowcount == 1

    # -- the person's own AIs (oauth.py checks every request; kept here) ---------------------------------------------

    GRANT_COLUMNS = ("id", "account_id", "client_id", "label", "maker", "known", "scopes", "resource", "host",
                     "redirect_host", "rotations", "created_on", "last_used_on")

    def add_grant(self, account_id: str, client: dict, label: str, maker, known: bool, scopes: str, resource: str,
                  host: str, redirect_host: str, refresh_hash: str, now) -> str | None:
        """A new connection of an AI to this account (the client's row made or brought up to date with it, in the same
        transaction), its renewal token only as a hash; the account comes off the grace clock. Its id (a random
        handle, also the one Settings disconnects by), or None if the account is gone."""
        grant_id = "g" + secrets.token_hex(12)
        day = _day(now)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                if self._db.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone() is None:
                    self._db.execute("ROLLBACK")
                    return None
                self._db.execute(
                    "INSERT INTO oauth_clients(client_id, kind, name, redirect_uris, maker, created_on, last_grant_on) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(client_id) DO UPDATE SET name=excluded.name, "
                    "redirect_uris=excluded.redirect_uris, maker=excluded.maker, last_grant_on=excluded.last_grant_on",
                    (client["client_id"], client["kind"], client["name"], json.dumps(list(client["redirect_uris"])),
                     maker, day, day))
                self._db.execute(
                    "INSERT INTO oauth_grants(id, account_id, client_id, label, maker, known, scopes, resource, host, "
                    "redirect_host, refresh_hash, rotations, created_on, last_used_on) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                    (grant_id, account_id, client["client_id"], label, maker, int(bool(known)), scopes, resource,
                     host, redirect_host, refresh_hash, day, day))
                self._db.execute("UPDATE accounts SET unreachable_since=NULL WHERE id=?", (account_id,))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return grant_id

    def _grant_row(self, row) -> dict | None:
        return {k: row[k] for k in self.GRANT_COLUMNS} if row is not None else None

    def grant(self, grant_id) -> dict | None:
        if not isinstance(grant_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM oauth_grants WHERE id=?", (grant_id,)).fetchone()
        return self._grant_row(row)

    def grant_by_refresh(self, refresh_hash: str) -> dict | None:
        """The connection whose current renewal token has this hash, or None."""
        with self._lock:
            row = self._db.execute("SELECT * FROM oauth_grants WHERE refresh_hash=?", (refresh_hash,)).fetchone()
        return self._grant_row(row)

    def spent_grant(self, refresh_hash: str) -> str | None:
        """The connection a renewal token with this hash was spent by (any rotation back), or None."""
        with self._lock:
            row = self._db.execute("SELECT grant_id FROM oauth_spent WHERE hash=?", (refresh_hash,)).fetchone()
        return row["grant_id"] if row else None

    def rotate_grant(self, grant_id: str, old_hash: str, new_hash: str, now, known: bool) -> bool:
        """A renewal: the new token's hash takes the old one's place only if the old one is still current (a
        compare-and-set, so of two renewals with one token only one wins), the old one kept as spent, the use dated,
        and known only ever cleared. Committed before the caller answers. Whether this one won."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cur = self._db.execute(
                    "UPDATE oauth_grants SET refresh_hash=?, rotations=rotations+1, known=known AND ?, last_used_on=? "
                    "WHERE id=? AND refresh_hash=?", (new_hash, int(bool(known)), _day(now), grant_id, old_hash))
                if cur.rowcount == 1:
                    self._db.execute("INSERT OR IGNORE INTO oauth_spent(hash, grant_id, spent_on) VALUES (?, ?, ?)",
                                     (old_hash, grant_id, _day(now)))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._private()
        return cur.rowcount == 1

    def touch_grant(self, grant_id: str, now) -> None:
        """A connection's last use, to the day, written at most once a day."""
        self._write("UPDATE oauth_grants SET last_used_on=? WHERE id=? AND last_used_on<>?",
                    (_day(now), grant_id, _day(now)))

    def revoke_grant(self, grant_id, account_id: str = None) -> str | None:
        """The connection gone (its spent tokens with it; with account_id only if it is that account's). The account it
        was of, or None if there was no such connection."""
        if not isinstance(grant_id, str):
            return None
        with self._lock:
            row = self._db.execute("SELECT account_id FROM oauth_grants WHERE id=?", (grant_id,)).fetchone()
            if row is None or (account_id is not None and row["account_id"] != account_id):
                return None
            self._write("DELETE FROM oauth_grants WHERE id=?", (grant_id,))
            self._checkpoint()
        return row["account_id"]

    def grants_of(self, account_id) -> list:
        """The account's connections, oldest first, for its own phone's Settings (Connected AIs)."""
        if not isinstance(account_id, str):
            return []
        with self._lock:
            rows = self._db.execute("SELECT * FROM oauth_grants WHERE account_id=? ORDER BY created_on, rowid",
                                    (account_id,)).fetchall()
        return [self._grant_row(r) for r in rows]



# -- passkey challenges and confirmations (in memory, never on disk) -------------------------------------------------

@dataclass(frozen=True)
class Challenge:
    """One outstanding passkey challenge: what it is for (kind: register, signin or confirm), who it is bound to (a
    hash of the browser's cookie before sign-in, or of the session's token), the site's address and origin it was
    given for, the algorithms offered, and the account (for register and confirm)."""
    challenge: bytes
    kind: str
    binding: str
    rp_id: str
    origin: str
    offered: tuple
    account_id: str | None
    expires: float


class Challenges:
    """One-time passkey challenges, in memory only: 32 random bytes each, for LIFETIME seconds, bound to one browser or
    session and one kind, at most one outstanding per binding and kind (a new one replaces it). At CAP outstanding,
    new ones are refused, never old ones dropped. An answer names its challenge (in its client data); the challenge is
    looked up by a hash of its bytes, taken out before anything else is checked, pass or fail, so it can be answered
    once at most, and counts only if it is still live and was given to this binding for this kind. Also the sessions
    that just confirmed it's them with a passkey, for CONFIRMED_FOR seconds (adding a second passkey, removing one,
    deleting the account)."""

    LIFETIME = 120
    CAP = 1000
    CONFIRMED_FOR = 300
    KINDS = ("register", "signin", "confirm")

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._open: dict = {}  # sha256(challenge) -> Challenge
        self._latest: dict = {}  # (kind, binding) -> sha256(challenge): one outstanding each
        self._confirmed: dict = {}  # session token hash -> (account id, until)

    @staticmethod
    def _key(challenge: bytes) -> bytes:
        return hashlib.sha256(challenge).digest()

    def _drop(self, key) -> None:
        c = self._open.pop(key, None)
        if c is not None and self._latest.get((c.kind, c.binding)) == key:
            del self._latest[(c.kind, c.binding)]

    def _trim(self, now: float) -> None:
        for key in [k for k, c in self._open.items() if not self._live(c, now)]:
            self._drop(key)
        for key in [k for k, (_, until) in self._confirmed.items() if until <= now]:
            del self._confirmed[key]

    @staticmethod
    def _live(c: Challenge, now: float) -> bool:
        return now < c.expires

    @staticmethod
    def _bound(c: Challenge, kind: str, binding: str) -> bool:
        return c.kind == kind and hmac.compare_digest(c.binding, binding)

    def _take(self, key):
        c = self._open.get(key)
        self._drop(key)
        return c

    def issue(self, kind: str, binding: str, rp_id: str, origin: str, offered=(), account_id=None):
        """A new challenge (the Challenge) or None at the cap."""
        if kind not in self.KINDS or not isinstance(binding, str) or not binding:
            return None
        with self._lock:
            now = self._clock()
            self._trim(now)
            old = self._latest.get((kind, binding))
            if old is not None:
                self._drop(old)
            if len(self._open) >= self.CAP:
                return None
            c = Challenge(secrets.token_bytes(32), kind, binding, rp_id, origin, tuple(offered), account_id,
                          now + self.LIFETIME)
            key = self._key(c.challenge)
            self._open[key] = c
            self._latest[(kind, binding)] = key
            return c

    def pop(self, challenge, kind: str, binding: str):
        """The challenge an answer names (its raw bytes), taken out whatever happens next; returned only if it is still
        live and was given to this binding for this kind, else None."""
        if not isinstance(challenge, (bytes, bytearray)) or len(challenge) != 32 or not isinstance(binding, str):
            return None
        with self._lock:
            c = self._take(self._key(bytes(challenge)))
            if c is None or not self._live(c, self._clock()) or not self._bound(c, kind, binding):
                return None
            return c

    def outstanding(self) -> int:
        with self._lock:
            self._trim(self._clock())
            return len(self._open)

    def confirm(self, token_hash: str, account_id: str) -> None:
        with self._lock:
            self._confirmed[token_hash] = (account_id, self._clock() + self.CONFIRMED_FOR)

    def confirmed(self, token_hash: str, account_id: str) -> bool:
        """Did this session confirm it's them with a passkey of this account in the last CONFIRMED_FOR seconds?"""
        with self._lock:
            held = self._confirmed.get(token_hash)
            return held is not None and held[0] == account_id and self._clock() < held[1]

    def forget(self, account_id: str = None, binding: str = None) -> None:
        """Every challenge and confirmation of this account (deleted), or bound to this session or browser (ended)."""
        with self._lock:
            for key in [k for k, c in self._open.items()
                        if (account_id is not None and c.account_id == account_id) or
                        (binding is not None and c.binding == binding)]:
                self._drop(key)
            for key in [k for k, (a, _) in self._confirmed.items()
                        if (account_id is not None and a == account_id) or (binding is not None and k == binding)]:
                del self._confirmed[key]


NO_ACCOUNT = "no-account"  # a username sign-in's challenge for a name no account has: no passkey's account is this


def signin_challenge(challenges: Challenges, store, binding: str, rp_id: str, origin: str, offered,
                     username=None, with_username: bool = False):
    """A passkey sign-in's challenge (or None at the cap). With a username (with_username): the challenge remembers
    which account it is for, or NO_ACCOUNT for a name no account has (the lookup runs whatever the name), so only a
    passkey of that account can answer it. The options sent are the same either way (signin_options)."""
    account = None
    if with_username:
        shaped = isinstance(username, str) and re.fullmatch(r"[A-Za-z0-9_]{3,20}", username) is not None
        found = store.find_by_username(username.casefold() if shaped else "-")
        account = found if found is not None else NO_ACCOUNT
    return challenges.issue("signin", binding, rp_id, origin, offered, account)


def signin_options(c: Challenge) -> dict:
    """What a sign-in sends the browser: the challenge, the site and how long, and never a credential hint, so the
    reply is the same for any username (or none) and says nothing about an account or its passkeys."""
    import base64
    return {"challenge": base64.urlsafe_b64encode(c.challenge).rstrip(b"=").decode(), "rpId": c.rp_id,
            "userVerification": "required", "allowCredentials": [], "timeout": Challenges.LIFETIME * 1000}


# -- caps on new accounts --------------------------------------------------------------------------------------------

class Limits:
    """At most `per_hour` new stored accounts an hour across the server, `max_total` in all, and
    PER_CONNECTION_PER_HOUR (or per_peer) from one connection's address. The address is held here only, in memory, for an hour, and
    never stored or logged."""

    REFUSED = "Belong isn't opening new accounts right now. Try again later."

    def __init__(self, clock=time.monotonic, per_peer: int = PER_CONNECTION_PER_HOUR):
        self._clock = clock
        self._per_peer = per_peer
        self._lock = threading.Lock()
        self._all = deque()
        self._by_peer: dict = {}

    def _trim(self, now: float) -> None:
        while self._all and now - self._all[0] >= 3600:
            self._all.popleft()
        for peer in list(self._by_peer):
            times = self._by_peer[peer]
            while times and now - times[0] >= 3600:
                times.popleft()
            if not times:
                del self._by_peer[peer]

    def allowed(self, peer, total: int, per_hour: int, max_total: int) -> bool:
        with self._lock:
            now = self._clock()
            self._trim(now)
            return total < max_total and len(self._all) < per_hour and \
                len(self._by_peer.get(peer, ())) < self._per_peer

    def record(self, peer) -> None:
        with self._lock:
            now = self._clock()
            self._all.append(now)
            self._by_peer.setdefault(peer, deque()).append(now)

    def held_addresses(self) -> int:
        with self._lock:
            self._trim(self._clock())
            return len(self._by_peer)


# -- cookies ---------------------------------------------------------------------------------------------------------

def parse_cookies(header) -> dict:
    """A Cookie header read strictly: name=value pairs whose name and value match fixed patterns, anything malformed
    skipped (never an error, so a planted bad cookie can't lock anyone out), at most COOKIE_PAIRS_MAX pairs, and
    nothing at all from a header over COOKIE_HEADER_MAX. The first of two with the same name wins."""
    if not isinstance(header, str) or len(header) > COOKIE_HEADER_MAX:
        return {}
    jar = {}
    for n, part in enumerate(header.split(";")):
        if n >= COOKIE_PAIRS_MAX:
            break
        name, eq, value = part.strip().partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        if eq and _COOKIE_NAME.fullmatch(name) and _COOKIE_VALUE.fullmatch(value) and name not in jar:
            jar[name] = value
    return jar


def cookie_name(kind: str, secure: bool, label: str = "") -> str:
    """account (a label's session), take (a simulated person taken over), pre (one per browser, before signing in),
    signup (one per browser: the new account its ID check through Stripe is for, payments.PendingSignups). Over https
    with the __Host- prefix: Secure, Path=/ and no Domain forced, so a sibling host can't plant one."""
    base = {"account": "belong_a_", "take": "belong_t_", "pre": "belong_pre",
            "signup": "belong_signup"}[kind] + label
    return ("__Host-" if secure else "") + base


def account_labels(jar: dict, secure: bool) -> list:
    """The labels this browser holds an account cookie for (at most 32), app labels first."""
    prefix = cookie_name("account", secure)
    found = [n[len(prefix):] for n in jar if n.startswith(prefix) and LABEL.fullmatch(n[len(prefix):])]
    return sorted(found, key=lambda l: (l not in APP_LABELS, len(l), l))[:32]


@dataclass(frozen=True)
class Phone:
    """What a label is for one browser: kind "account" (slot: its seat), "anonymous" (A or B, the title screen),
    "simulated" (a simulated person this browser took over; slot: theirs) or "none" (answered as no such phone)."""
    kind: str
    label: str
    slot: str | None = None
    account: str | None = None
    token: str | None = None
    touched: bool = False


def resolve_phone(session, store, jar: dict, label, now, secure: bool, days: int, max_days: int) -> Phone:
    """Which phone a label is for this browser, from its cookies alone. Call with the session's lock held (it may seat
    an account). An account's phone only through that account's session cookie; A or B without one is the title
    screen; a simulated person only for the browser holding its take-over cookie; anything else, a raw seat id or
    another browser's take-over included, is "none", answered exactly as a phone that doesn't exist."""
    if not isinstance(label, str) or not LABEL.fullmatch(label) and not TAKE_OVER_ID.fullmatch(label):
        return Phone("none", str(label)[:16])
    if LABEL.fullmatch(label):
        token = jar.get(cookie_name("account", secure, label))
        if token is not None and store is not None:
            account_id, touched = store.session(token, now, days, max_days)
            if account_id is not None:
                slot = session.seat(account_id)
                if slot is not None:
                    return Phone("account", label, slot, account_id, token, touched)
        if label in APP_LABELS:
            return Phone("anonymous", label)
    held = jar.get(cookie_name("take", secure, label))
    if held is not None and session.holds_take_over(label, held):
        return Phone("simulated", label, label)
    return Phone("none", label)
