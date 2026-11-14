"""Web server. By default loopback only (127.0.0.1 and ::1), never on a network interface.

Hosted (see README, "Run it online"): behind HTTPS (Caddy on a VM, or Cloud Run), with
BELONG_PASSWORD set. Then every page and action needs it: /login asks for the password alone and sets
a cookie that proves it without containing it.

  /, /demo                  two-person demo (belong/web/demo.html)
  /welcome                  landing page (belong/web/landing.html)
  /connector (and /chat)    mockup: one person using Belong inside a ChatGPT-style chat, through a connector
                            (belong/web/chat.html), on its own demo session
  /trust                    trust page (belong/web/trust.html)
  /inspector                batch-run inspector (belong/web/index.html + out/run.json); "Take over" gives a
                            synthetic person a phone in the live demo (/demo?phone=<their id>)
  /admin                    the admin panel (belong/web/admin.html), presenter only: the numbers behind plans and
                            doors (belong/plans.py) and counts of accounts, never a person
  /mail                     the demo's mailboxes for Belong by email (belong/web/mail.html), linked from the
                            presenter panel: one address's own mail at a time
  /api/...                  demo actions; each POST returns the full demo state, or, with ?phone=<slot> (a
                            single-phone page), that phone's state alone (door_challenge, client_sign_in and
                            sms_start add "door": the compute puzzle, the registered client's sign-in token, or the
                            sign-up code). A "slot" must be a phone that exists: A,
                            B, someone taken over, or someone who signed up by email (E1, E2, ...; the connector's
                            session: A or B only)

Belong by email (belong/mail.py, SPEC §6.3), simulated: each address has a mailbox in memory, and nothing is sent.
  GET  /api/mail?address=<a>            that address's own mailbox (or ?phone=<slot>: the mailbox of the address
                                        that phone has confirmed, and nothing before it's confirmed)
  POST /api/mail/send                   {from, to, subject, body, auth: "pass"|"forged"}: an email arriving at Belong
                                        (with ?phone=, only as that phone's confirmed address)
  POST /api/mail/sms                    {token, number}: the sign-up link's code by text message (simulated: the
                                        answer is {code, note}, and no text message is sent)
  POST /api/mail/signup                 {token, name, age, gender}: the sign-up link's page, through the ID check; or
                                        with {number, code}, an unverified account through the text message door
  Each answers {"address", "slot", "messages", ...}. A phone's own address, the code that confirms it and its choices
  go through /api/email_address, /api/email_confirm and /api/email_settings, like any phone action.

The admin panel (presenter only: never from a single-phone page, ?phone=). That is all "presenter only" means: the
demo's password is the one credential, and a single-phone link is a view, not a permission, so whoever has the
password can open the panel (TRUST.md, limit 34):
  GET  /api/admin                       every number with its range, and counts of accounts by door, by plan and
                                        verified or not, over the demo's phones and the connector's session
                                        (admin_state)
  POST /api/admin                       {numbers: {name: whole number}}: all checked (plans.validated) or none changed;
                                        each change a receipt in the log, and kept in out/admin.json (git-ignored) by
                                        the running server only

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
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import attest, places, probe
from .demo import DemoError, DemoSession
from .mail import MailError, address as mail_address, simulated_auth

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "belong" / "web"
FILES = {
    "/": (WEB / "demo.html", "text/html; charset=utf-8"),
    "/demo": (WEB / "demo.html", "text/html; charset=utf-8"),
    "/welcome": (WEB / "landing.html", "text/html; charset=utf-8"),
    "/connector": (WEB / "chat.html", "text/html; charset=utf-8"),
    "/chat": (WEB / "chat.html", "text/html; charset=utf-8"),
    "/trust": (WEB / "trust.html", "text/html; charset=utf-8"),
    "/trust/TRUST.md": (ROOT / "TRUST.md", "text/plain; charset=utf-8"),
    "/inspector": (WEB / "index.html", "text/html; charset=utf-8"),
    "/mail": (WEB / "mail.html", "text/html; charset=utf-8"),
    "/admin": (WEB / "admin.html", "text/html; charset=utf-8"),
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
# The chat mockup's own session: one person, matched against the synthetic people, so it never
# touches the two phones. Made on first use.
_CHAT = None
CHAT_ACTIONS = {"reset", "verify", "door_challenge", "client_sign_in", "sms_start", "sign_up", "get_verified", "subscribe", "end_plan", "new_listing", "open_listing", "prefill", "visibility", "agent", "save_draft", "offers", "submit", "match", "answer", "set_active", "delete_listing",
                "decide", "set_prefs", "message", "react", "update_profile"}


def chat_session() -> DemoSession:
    global _CHAT
    if _CHAT is None:
        _CHAT = DemoSession(people=PEOPLE)
        _CHAT.assistant_slots = {"A"}  # the connector user
        _CHAT.plan_numbers.update(SESSION.plan_numbers)  # the admin panel's numbers hold there too
    return _CHAT


def chat_state(session: DemoSession) -> dict:
    return {"me": session.phone_state("A"), "agent_status": session.agent_status}

# action -> function(session, body)
ACTIONS = {
    "reset": lambda s, b: s.reset(),
    "verify": lambda s, b: s.verify(b.get("slot"), b.get("name"), b.get("age"), b.get("gender"), b.get("email")),
    # The doors (doors.py): a compute puzzle for a client that isn't a registered AI client, a sign-up code by text
    # message (simulated: the reply carries the code), an unverified account through one of them, and the ID check
    # that makes an account verified (simulated payment, or included with Monthly).
    "door_challenge": lambda s, b: s.door_challenge(b.get("slot")),
    # The registered AI client's own sign-in, which the demo plays (simulated OAuth): a token naming its user.
    "client_sign_in": lambda s, b: s.client_sign_in(b.get("slot"), b.get("client_id")),
    "sms_start": lambda s, b: s.sms_start(b.get("slot"), b.get("number")),
    "sign_up": lambda s, b: s.sign_up(b.get("slot"), b.get("door"), b.get("name"), b.get("age"), b.get("gender"),
                                      b.get("proof"), b.get("email")),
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
}
UNLOCKED = {ACTIONS["agent"], ACTIONS["info_message"], ACTIONS["main_message"]}
PROBES = {"canary": probe.canary_test, "attacks": probe.attack_suite}


def mailbox(session: DemoSession, address: str) -> dict:
    """One address's own mailbox, for the demo's mailbox page: its mail both ways, the phone it's linked to (or
    None: no account yet), and the ID check's fee for its sign-up page (the same for everyone; simulated payment).
    Call with the session's lock held."""
    a = mail_address(address)
    return {"address": a, "slot": session.mail.accounts.get(a), "messages": session.mail.mailbox(a),
            "prices": {"verification_usd": session.plan_numbers["verification_fee_usd"]}}


def phone_address(session: DemoSession, phone) -> str | None:
    """The address a phone's page may read and send as: the one that phone has confirmed and that is linked to it,
    or None. An address it only added (unconfirmed, perhaps someone else's) is never one. Lock held."""
    if phone not in session.slots:
        return None
    return session.mail._to(phone)


def mail_post(session: DemoSession, name: str, body: dict, phone=None) -> dict:
    """The mailbox page's actions. send and signup run off the lock (the agents take it themselves), as "agent" does.
    With ?phone=, only that phone's own confirmed address may send."""
    if name == "send":
        sender = body.get("from")
        if phone is not None:
            with session.lock:
                mine = phone_address(session, phone)
            if mine is None or mail_address(sender) != mine:
                raise MailError("This page is another address.")
        auth = body.get("auth")
        mail = {"from": sender, "to": body.get("to"), "subject": body.get("subject"), "body": body.get("body"),
                "auth": auth if isinstance(auth, dict) else simulated_auth(str(sender or ""), auth)}
        result = session.mail.receive(mail)
        with session.lock:
            return {"result": result, **mailbox(session, sender)}
    if name == "sms":  # the sign-up link's code by text message (simulated: the reply carries it)
        with session.lock:
            return session.mail.sms_start(body.get("token"), body.get("number"))
    if name == "signup":
        slot = session.mail.signup(body.get("token"), body.get("name"), body.get("age"), body.get("gender"),
                                   body.get("number"), body.get("code"))
        with session.lock:
            return {**mailbox(session, session.mail.of[slot]["address"]), "slot": slot}
    raise KeyError(name)


MAIL_POSTS = {"send", "sms", "signup"}


# -- The admin panel (/admin): the numbers behind plans and doors ----------------------------------

# Where the running server keeps the admin panel's numbers between restarts (out/ is git-ignored). None until serve()
# sets it: tests and imports never read or write it, and their numbers live in memory alone.
ADMIN_FILE = ROOT / "out" / "admin.json"
_admin_path = None


def load_admin(session: DemoSession, path: Path) -> None:
    """The numbers kept in that file, onto the session (at start, so no receipt: nothing changed). A file that is
    missing changes nothing; one that doesn't pass plans.validated is ignored as a whole, and said so."""
    from . import plans
    if not path.exists():
        return
    try:
        numbers = plans.validated(json.loads(path.read_text()).get("numbers"), session.plan_numbers)
    except (ValueError, AttributeError) as e:
        print(f"Ignoring {path}: {e}", flush=True)
        return
    session.plan_numbers.update(numbers)


def save_admin(numbers: dict, path: Path) -> None:
    """The numbers into that file, whole or not at all (written beside it, then moved into place)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"numbers": numbers}, indent=1, sort_keys=True))
    os.replace(tmp, path)


def admin_state() -> dict:
    """The admin panel's numbers and counts, the counts over every session: the demo's phones and the connector's
    (the only place the registered-client and compute-puzzle doors are used), each account once. Each session's
    accounts are read under its own lock, one at a time."""
    with SESSION.lock:
        rows, state = SESSION.account_rows(), SESSION.admin_state(counts={})
    chat = _CHAT
    if chat is not None:
        with chat.lock:
            more = chat.account_rows()
        return {**state, "counts": DemoSession.count_accounts(rows, more)}
    return {**state, "counts": DemoSession.count_accounts(rows)}


def admin_post(body: dict) -> dict:
    """The admin panel's change (DemoSession.set_plan_numbers), for the demo and the connector's session alike, then
    kept in the file when the server runs with one."""
    with SESSION.lock:
        changed = SESSION.set_plan_numbers(body.get("numbers"))
        numbers = dict(SESSION.plan_numbers)
    if _CHAT is not None:
        with _CHAT.lock:
            _CHAT.set_plan_numbers(numbers)
    if changed and _admin_path is not None:
        save_admin(numbers, _admin_path)
    return {**admin_state(), "changed": changed}


# -- The hosted demo's password (BELONG_PASSWORD) ------------------------------------------------

COOKIE = "belong_session"
SIGNED_IN_FOR = 30 * 24 * 3600  # seconds
OPEN_PATHS = {"/login", "/apple-touch-icon.png"}  # and the design files (/ds/...), which the sign-in page needs;
# the icon, because a phone fetches it for its home screen without the cookie
LOGIN_LIMIT = 20  # failed attempts a minute, from anyone; then sign-in pauses for that minute
_failures: list = []
_failures_lock = threading.Lock()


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
    from http.cookies import CookieError, SimpleCookie
    try:
        jar = SimpleCookie(cookie_header or "")
    except CookieError:
        return False
    given = jar[COOKIE].value if COOKIE in jar else ""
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


class _Handler(BaseHTTPRequestHandler):
    def _locked_out(self, path: str) -> bool:
        if path in OPEN_PATHS or path.startswith("/ds/") or _authorized(self.headers.get("Cookie", "")):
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
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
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
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def do_GET(self):
        path = self.path.split("?")[0]
        if self._locked_out(path):
            return
        if path == "/login":
            if _authorized(self.headers.get("Cookie", "")):  # signed in already, or no password set
                return self._redirect(_safe_next(self._query().get("next", "/")))
            return self._login_page(next_path=self._query().get("next", "/"))
        if path == "/api/state":
            phone = self._query().get("phone")
            with SESSION.lock:
                _match_if_due(SESSION)
                if phone is not None:
                    # A single-phone page (a phone of its own, or a taken-over person): just that
                    # phone, without the presenter's view and its leak audit.
                    if phone not in SESSION.slots:
                        return self._json(404, {"error": "No such phone."})
                    return self._json(200, {"phones": {phone: SESSION.phone_state(phone)}})
                return self._json(200, SESSION.state())
        if path == "/api/mail":
            q = self._query()
            with SESSION.lock:
                _match_if_due(SESSION)
                SESSION.mail.sync()
                if q.get("phone") is not None:
                    mine = phone_address(SESSION, q["phone"])
                    if mine is None:
                        return self._json(404, {"error": "That phone has no confirmed email address."})
                    return self._json(200, mailbox(SESSION, mine))
                if not mail_address(q.get("address")):
                    return self._json(400, {"error": "Give an email address."})
                return self._json(200, mailbox(SESSION, q["address"]))
        if path == "/api/admin":
            if self._query().get("phone") is not None:
                return self._json(403, {"error": "The admin panel is for the presenter only."})
            return self._json(200, admin_state())
        if path == "/api/demo":
            # What the live demo holds, so the inspector can tell whether its run shows the same people.
            return self._json(200, {"seed": SESSION.seed, "people": SESSION.people})
        if path == "/api/chat/state":
            session = chat_session()
            with session.lock:
                _match_if_due(session)
                # ?full=1: the test phone beside the chat (person B in the same session) needs the
                # phone-demo state; the chat itself only ever gets person A's.
                return self._json(200, session.state() if "full=1" in self.path else chat_state(session))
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
        self._send(200, route[0].read_bytes(), route[1])

    def _design_file(self, rel: str):
        """Belong design system files (tokens, components, fonts). Fixed list, no paths from the URL."""
        files = {"tokens.css": "text/css; charset=utf-8", "belong.css": "text/css; charset=utf-8",
                 "theme-dark.css": "text/css; charset=utf-8"}
        files.update({f"fonts/{f.name}": "font/woff2" for f in (WEB / "ds" / "fonts").glob("*.woff2")})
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
            return self._json(200, attest.attestation(q.get("nonce", "")))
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
        if self._locked_out(path):
            return
        if path == "/login":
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
        if path == "/api/admin":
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
                return self._json(200, admin_post(body))
            except DemoError as e:
                return self._json(400, {"error": str(e), **admin_state()})
        if path.startswith("/api/mail/"):
            name = path.removeprefix("/api/mail/")
            if name not in MAIL_POSTS:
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
            try:
                out = mail_post(SESSION, name, body, self._query().get("phone"))
            except (DemoError, MailError) as e:
                return self._json(400, {"error": str(e)})
            with SESSION.lock:
                SESSION.changes += 1
            return self._json(200, out)
        session, shape = SESSION, lambda s: s.state()
        phone = self._query().get("phone")
        if phone is not None and not path.startswith("/api/chat/"):
            # A single-phone page: every answer is that phone alone, as its GET is, never the other phones or the
            # presenter's view; and it acts only for that phone.
            shape = lambda s: {"phones": {phone: s.phone_state(phone)} if phone in s.slots else {}}
        if path.startswith("/api/chat/"):
            name = path.removeprefix("/api/chat/")
            if name not in CHAT_ACTIONS:
                return self.send_error(404)
            session, path = chat_session(), "/api/" + name
            shape = (lambda x: x.state()) if "full=1" in self.path else chat_state
        action = ACTIONS.get(path.removeprefix("/api/"))
        if not path.startswith("/api/") or action is None:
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
        if session is not SESSION:
            # The chat is person A; the optional test phone beside it is person B.
            body["slot"] = body.get("slot") if body.get("slot") in ("A", "B") else "A"
        elif "slot" in body:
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
            if action in (ACTIONS["door_challenge"], ACTIONS["client_sign_in"], ACTIONS["sms_start"]):
                out["door"] = result  # the compute puzzle, the client's sign-in token, or the sign-up code
            return self._json(200, out)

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
    button. It runs when an open page checks in (they poll every few seconds), so nothing runs while
    nobody is looking; and it only runs when something changed (a listing, an answer, a decision) or
    its last run sent something, plus once a minute anyway. Call with the session's lock held."""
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


def serve(port: int = 8000, host: str = "127.0.0.1") -> None:
    """Listen on loopback only (IPv4 and IPv6) unless a host is given (the hosted container)."""
    global _admin_path
    places._data()  # read the world city list now, not inside the first listing's admission
    _admin_path = ADMIN_FILE  # the admin panel's numbers, kept between restarts
    with SESSION.lock:
        load_admin(SESSION, _admin_path)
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
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
