"""Accounts that survive a restart, and signing in (SPEC §2, "Signing in"). OPEN SOURCE.

What Belong keeps about an account, in one SQLite database that only the server's own user can read (the folder 0700,
the files 0600):

  accounts   a random id that never leaves this module and the session that seats it (never a URL, an event, a
             receipt or a reply); the first name, age band, gender, door, verified or not, plan, settings and the
             confirmed email address; the phone number or AI client user that opened it, and the identity document
             that verified it, only as keyed hashes (HMAC with the account key, which is kept apart from the database).
             Dates to the day only. No IP address and no browser details, ever.
  sessions   a signed-in browser: only the SHA-256 of a random 256-bit token (the token itself is only in the
             browser's cookie), when it signed in and when it was last seen. Expiry is worked out when checked: the
             last visit plus session_days, and never more than session_max_days after signing in.
             Its username (usernames.py) as typed, and its case fold as the unique key; read only for the account's own
             phone. How it was verified (the ID check, or by Belong staff) and Belong staff's own daily allowance for
             it, if any, are columns of their own that a save from a phone never writes.
  username_holds
             names held back after a change or a deleted account, only as keyed hashes (never the name in clear), and
             who may take each back (a keyed hash of the account), until a day.
  passkeys   only what checking a passkey needs: its id, public key, algorithm, counter, dates, and the person's own
             name for it. Never anything about the device.
  badges, badge_invites, badge_holdings, badge_notices
             private badges (badges.py, which manages them): issuers, invite codes and holders only as keyed hashes.
  oauth_clients, oauth_grants, oauth_spent
             the person's own AIs (oauth.py, which manages them): which AI was connected (its client id, its name as
             the consent page showed it, where its sign-in returns, its maker when it is a known AI), and for each
             connection the account, what it may do, the address it was made at, and its renewal token only as a
             SHA-256 (every spent one too, so a reused one is recognized), with dates to the day. Never an access
             token (those are checked by their own MAC and never stored), an IP address, a device or anything the AI
             did.

Deleted rows are overwritten on disk (secure_delete) and the write-ahead log is emptied after every delete. A save
only ever updates a row that is there, so a late save can't bring a deleted account back. An account nobody can sign
back into (no live session, no passkey, no confirmed email, no live connection of an AI) is deleted (orphans); one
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

SCHEMA_VERSION = "2"
KEY_CHECK = b"belong account key check"
# Labels a browser gives its phones: A, B, and e1, e2, ... for accounts made by email. Local to one browser; a label
# never names an account.
LABEL = re.compile(r"[A-Za-z0-9]{1,8}")
APP_LABELS = ("A", "B")
EMAIL_LABEL = re.compile(r"e[1-9][0-9]{0,6}")
TAKE_OVER_ID = re.compile(r"[A-Za-z0-9]{1,16}")
COOKIE_HEADER_MAX = 8 * 1024
COOKIE_PAIRS_MAX = 64
_COOKIE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_COOKIE_VALUE = re.compile(r"[A-Za-z0-9_.-]{1,256}")
TOUCH_EVERY = timedelta(hours=1)  # a session's last visit is written at most this often
PER_CONNECTION_PER_HOUR = 10  # new accounts from one connection's address in an hour
SETTINGS_KEYS = ("always_close", "always_questions", "always_verified", "tab_suggestions", "tab_opportunities")
DOOR_NAMES = ("known_client", "proof_of_work", "sms", "id_check")
PLAN_NAMES = ("free", "monthly")
FRONTS = ("app", "email", "ai")  # where an account was opened: the app, Belong by email, an AI's sign-in page
# A connection of an AI (oauth_grants) stops after this many days without use, and this many after it was made.
GRANT_IDLE_DAYS = 90
GRANT_MAX_DAYS = 365
# An account a token event left with no way back in (no session, passkey, address or live connection) is deleted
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
  email         TEXT UNIQUE,
  email_on      INTEGER NOT NULL DEFAULT 0,
  email_updates INTEGER NOT NULL DEFAULT 0,
  front         TEXT NOT NULL,
  created_on    TEXT NOT NULL,
  updated_on    TEXT NOT NULL,
  username            TEXT,
  username_key        TEXT,
  username_changed_on TEXT,
  verified_by         TEXT,
  daily_tokens        INTEGER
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
"""

# What an account row holds besides its id, handle and dates: what DemoSession.account_facts gives and save takes.
FACTS = ("first_name", "age_band", "gender", "door", "door_key", "verified", "id_key", "plan", "settings", "email",
         "email_on", "email_updates", "front", "verified_by")
# How a verified account was verified: the ID check (paid, included with Monthly, or the ID check door), or by hand by
# Belong staff (their person tools). On the account alone; matches see the same "Verified" either way.
VERIFIED_BY = ("id_check", "staff")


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


# Columns added after the first version of the database, with their types: added in place on an older file.
_ADDED = (("username", "TEXT"), ("username_key", "TEXT"), ("username_changed_on", "TEXT"), ("verified_by", "TEXT"),
          ("daily_tokens", "INTEGER"), ("unreachable_since", "TEXT"))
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

    def _migrate(self) -> None:
        """An older database brought up to SCHEMA_VERSION in one transaction: the columns added since, every verified
        account so far marked as verified by the ID check (the only way there was), and the username index."""
        have = {r["name"] for r in self._db.execute("PRAGMA table_info(accounts)")}
        self._db.execute("BEGIN IMMEDIATE")
        try:
            for name, kind in _ADDED:
                if name not in have:
                    self._db.execute(f"ALTER TABLE accounts ADD COLUMN {name} {kind}")
            self._db.execute("UPDATE accounts SET verified_by='id_check' WHERE verified=1 AND verified_by IS NULL")
            self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS accounts_username ON accounts(username_key) "
                             "WHERE username_key IS NOT NULL")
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
                "SELECT 1 FROM accounts WHERE door_key IS NOT NULL OR id_key IS NOT NULL UNION ALL "
                "SELECT 1 FROM badges WHERE issuer_key IS NOT NULL UNION ALL SELECT 1 FROM badge_invites UNION ALL "
                "SELECT 1 FROM badge_holdings UNION ALL SELECT 1 FROM badge_notices UNION ALL "
                "SELECT 1 FROM username_holds LIMIT 1").fetchone()
            if row is not None and keyed is not None:
                return False
            self._write("INSERT OR REPLACE INTO meta(key, value) VALUES ('key_check', ?)", (key_check(key),))
            return True

    # -- accounts -----------------------------------------------------------------------------------------------

    @staticmethod
    def _row_args(facts: dict) -> tuple:
        settings = facts.get("settings") or {}
        settings = {k: settings.get(k) is True for k in SETTINGS_KEYS}
        if facts["door"] not in DOOR_NAMES or facts["plan"] not in PLAN_NAMES or facts["front"] not in FRONTS:
            raise StoreError("That account can't be kept.")
        verified = bool(facts["verified"])
        by = facts.get("verified_by") if facts.get("verified_by") in VERIFIED_BY else "id_check"
        return (str(facts["first_name"]), str(facts["age_band"]), str(facts["gender"]), facts["door"],
                facts.get("door_key"), int(verified), facts.get("id_key"), facts["plan"],
                json.dumps(settings, sort_keys=True), facts.get("email") or None, int(bool(facts.get("email_on"))),
                int(bool(facts.get("email_updates"))), facts["front"], by if verified else None)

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
                try:
                    self._db.execute(
                        "INSERT INTO accounts(id, user_handle, first_name, age_band, gender, door, door_key, verified, "
                        "id_key, plan, settings, email, email_on, email_updates, front, verified_by, created_on, "
                        "updated_on, username, username_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
        by None). Its age band and gender stay as they are. Whether the row was there."""
        if verified and by not in VERIFIED_BY:
            raise StoreError("That isn't a way to be verified.")
        cur = self._write("UPDATE accounts SET verified=?, verified_by=? WHERE id=?",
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
        out = dict(row)
        out["settings"] = json.loads(out["settings"])
        return out

    def find_by_email(self, address) -> str | None:
        """The account whose confirmed address this is (in mail.address form), or None."""
        if not isinstance(address, str) or not address:
            return None
        with self._lock:
            row = self._db.execute("SELECT id FROM accounts WHERE email=?", (address,)).fetchone()
        return row["id"] if row else None

    def save(self, account_id: str, facts: dict, now) -> bool:
        """An account's facts as they are now: only ever an UPDATE of a row that is there, so a late save never brings
        a deleted account back. Whether the row was there. StoreError on a held door key, document or address."""
        try:
            cur = self._write("UPDATE accounts SET first_name=?, age_band=?, gender=?, door=?, door_key=?, verified=?, "
                              "id_key=?, plan=?, settings=?, email=?, email_on=?, email_updates=?, front=?, "
                              "verified_by=?, updated_on=? WHERE id=?", (*self._row_args(facts), _day(now), account_id))
        except sqlite3.IntegrityError:
            raise StoreError("That change can't be kept.")
        return cur.rowcount == 1

    def delete(self, account_id: str, now=None, hold_days: int = 30) -> bool:
        """The account, its sessions and passkeys, gone (overwritten on disk), and the write-ahead log emptied. Its
        username is held back for hold_days, for nobody (only as a keyed hash), in the same transaction."""
        today = _when(now).date() if now is not None else datetime.utcnow().date()
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT username_key FROM accounts WHERE id=?", (account_id,)).fetchone()
                if row is not None and row["username_key"] is not None:
                    self._db.execute("INSERT OR REPLACE INTO username_holds(name_hash, holder, until) VALUES (?, NULL, ?)",
                                     (self._hold_hash(row["username_key"]),
                                      (today + timedelta(days=hold_days)).isoformat()))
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
        """Can anyone ever sign back in to this account: a live session, a passkey, a confirmed address, or a live
        connection of an AI (with hosts: made at an address this server still answers to)?"""
        row = self.get(account_id)
        if row is None:
            return False
        return bool(row["email"]) or bool(self.passkeys_of(account_id)) or \
            self.live_sessions(account_id, now, days, max_days) > 0 or self.live_grants(account_id, now, hosts) > 0

    def _unreachable_sql(self, now, days: int, max_days: int, hosts) -> tuple:
        seen_after, made_after = self._cutoffs(now, days, max_days)
        sql, args = self._grant_live_sql(hosts)
        return ("email IS NULL "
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
        session, no passkey, no confirmed address, no live connection of an AI), for the caller to delete through the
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
            for account_id in ran_out:
                self.mark_unreachable(account_id, now, days, max_days, hosts)
            self._write(f"UPDATE accounts SET unreachable_since=NULL WHERE unreachable_since IS NOT NULL AND "
                        f"id NOT IN (SELECT a.id FROM accounts a WHERE {where})", args)
            rows = self._db.execute(f"SELECT id FROM accounts a WHERE {where} AND "
                                    "(a.unreachable_since IS NULL OR a.unreachable_since<=?)", (*args, grace)).fetchall()
            self._checkpoint()
        return [r["id"] for r in rows]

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
    PER_CONNECTION_PER_HOUR from one connection's address. The address is held here only, in memory, for an hour, and
    never stored or logged."""

    REFUSED = "Belong isn't opening new accounts right now. Try again later."

    def __init__(self, clock=time.monotonic):
        self._clock = clock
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
                len(self._by_peer.get(peer, ())) < PER_CONNECTION_PER_HOUR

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
    mail (one per browser: whose mail it wrote, server.Browser.mail_binding). Over https with the __Host- prefix:
    Secure, Path=/ and no Domain forced, so a sibling host can't plant one."""
    base = {"account": "belong_a_", "take": "belong_t_", "pre": "belong_pre", "mail": "belong_m"}[kind] + label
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
