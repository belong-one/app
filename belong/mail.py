"""Belong by email: people use Belong entirely by email, as one more front end (SPEC §6.3; TRUST.md #58 to #63).

Simulated in the demo: nothing is really sent and there is no mail provider. Each address has an in-memory mailbox, and
inbound mail is a plain dict {from, to, subject, body, auth}, where auth stands for what the receiving mail server
found (SPF, DKIM and DMARC, and the domain they were aligned to).

It acts only through the methods a phone's own taps call (DemoSession.main_message, agent_message, submit,
answer_followup, decide, send_message, verify), so every Warden check and hard rule applies unchanged, and every email
it sends about the person's account is written from that person's own phone_state, so an email can say nothing their
phone wouldn't show them. The fixed rules here:

  - Mail is read only when its sender's own domain vouches for it (authenticated): a forged From gets no action and no
    reply, so nobody can make Belong write to someone else.
  - An address with no account, or one with Belong by email turned off, gets at most UNVERIFIED_PER_DAY emails in any
    24 hours, each in fixed words. The first is the link to the ID check (the same verify as the app's sign-up). Until
    that check passes there is no account: nothing goes live and nobody is matched; what they wrote is kept (at most
    HELD_MAX messages) and passed to their main agent once they're verified.
  - An address belongs to at most one account. A person registered in the app can add theirs (set_email); it counts
    once they confirm it, by replying to Belong's email or opening its link.
  - Each listing and each introduction has its own reply address with an unguessable token (l-..., i-...). A token
    works only for mail from the address of the person it was made for, and only while what it is about is still
    theirs; anything else is ignored without a reply.
  - A match is answered only by the reply "yes" or "no" alone (or through the main agent's own answer_match tool,
    which needs their clear words). After both said yes, replies to the introduction's address go through
    send_message to the other person, who sees Belong's relay address, never the real one; their messages come back
    the same way, and also show in the app's Found chat.
  - Belong sends matches, questions and messages unprompted only to an account with email updates on (on for someone
    who signed up by email, off for an app account until they turn it on); what it sends follows the listing's own
    choices for close matches and questions, because it is only what the phone already shows.

Every email Belong sends is kept (sent) for the leak audit (leaks.py, A13), which checks each one against what its
recipient may know, by its own code.
"""
from __future__ import annotations

import contextlib
import re
import secrets
from datetime import datetime, timedelta

from . import agent
from .schema import is_detail_key

BELONG_DOMAIN = "belong.example"  # a reserved name: the demo sends nothing anywhere
BELONG_ADDRESS = "hello@" + BELONG_DOMAIN
UNVERIFIED_PER_DAY = 3  # emails to an address without an account (or with Belong by email off), any 24 hours
INBOUND_PER_DAY = 50  # emails read from one address in any 24 hours; past that, none is read or answered
HELD_MAX = 5  # messages kept from an address before its ID check
ADDRESS_CHANGES_PER_DAY = 3  # times an account may ask to link an address, any 24 hours
TOKEN_DAYS = 7  # a sign-up or confirmation link works this long (demo time)
SUBJECT_MAX, BODY_MAX, TEXT_MAX = 200, 8000, 2000
SIGNUP_LINK = "https://" + BELONG_DOMAIN + "/signup/"
CONFIRM_LINK = "https://" + BELONG_DOMAIN + "/confirm/"
REPLY_WORDS = {"yes": True, "no": False}
START_WORDS = {"start", "start matching"}
HIDDEN_NOTE = "Hidden, used for matching, never shown"

_ADDRESS = re.compile(r"[a-z0-9._%+-]{1,64}@[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+")
_TOKEN_ADDRESS = re.compile(r"([lic])-([0-9a-f]{32})@" + re.escape(BELONG_DOMAIN))
_AGE_RANGE = re.compile(r"(\d{2})\s*(?:to|-|–)\s*(\d{2})")  # an age range answer, the whole reply


class MailError(ValueError):
    """A request the mailbox can't carry out (shown to whoever made it, in plain words)."""


def address(value) -> str:
    """An email address in one form (lower case, no spaces around it), or "" if it isn't one."""
    a = value.strip().lower() if isinstance(value, str) else ""
    return a if len(a) <= 254 and _ADDRESS.fullmatch(a) else ""


def authenticated(mail: dict) -> bool:
    """Does the sender's own domain vouch for this mail (the receiving server's results)? DMARC passed, aligned to the
    From address's own domain, with SPF or DKIM passing. A fixed rule: anything else is forged or unknown."""
    sender = address(mail.get("from"))
    auth = mail.get("auth")
    if not sender or not isinstance(auth, dict):
        return False
    return (auth.get("dmarc") == "pass" and auth.get("domain") == sender.split("@", 1)[1]
            and "pass" in (auth.get("spf"), auth.get("dkim")))


def simulated_auth(sender: str, choice: str) -> dict:
    """What the receiving server would find, for the demo's mailbox: "pass" (sent by the address's own server) or
    "forged" (anyone else writing its address on the From line)."""
    if choice == "pass":
        return {"spf": "pass", "dkim": "pass", "dmarc": "pass", "domain": (address(sender) or "@").split("@", 1)[1]}
    return {"spf": "fail", "dkim": "fail", "dmarc": "fail", "domain": "elsewhere.example"}


def own_text(body) -> str:
    """What the person wrote: the body without the quoted mail below it (lines starting ">", and from a line
    "On ... wrote:" on), at most TEXT_MAX characters."""
    lines = []
    for line in (body if isinstance(body, str) else "").replace("\r\n", "\n").split("\n"):
        if re.match(r"\s*On .{0,200}wrote:\s*$", line):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line)
    return "\n".join(lines).strip()[:TEXT_MAX]


def one_word(text: str) -> str:
    """The whole reply as one plain word or phrase in lower case (punctuation at its ends taken off), or "" when it
    says more than one line."""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    return re.sub(r"\s+", " ", lines[0].strip(" .!,;:")).lower() if len(lines) == 1 else ""


def _when(ts: str) -> datetime:
    return datetime.fromisoformat(ts.rstrip("Z"))


def _value(v) -> str:
    if isinstance(v, dict):  # an open detail in an introduction's view
        v = v.get("values", [])
    return ", ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v)


class Mailer:
    """The email front end of one demo session. Its methods that act for a person take the session lock themselves
    around what needs it (receive and signup call the agents off the lock, as the phone's own requests do); sync, and
    the account methods (set_email, confirm, set_prefs, state_for), expect it held."""

    def __init__(self, session):
        self.s = session
        self.boxes = {}  # address -> [{"n", "direction": "in"|"out", "from", "to", "subject", "body", "at"}]
        self.sent = []  # every email Belong sent, with what the leak audit (A13) needs
        self.accounts = {}  # linked address -> slot (confirmed)
        self.ever = {}  # every address ever linked -> person id (the audit reads it)
        self.of = {}  # slot -> {"address", "confirmed", "on", "updates"}
        self.pending = {}  # address without an account -> {"token", "held": [texts], "at"}
        self.tokens = {}  # token -> ("signup", address, at) | ("confirm", slot, address, at) | ("l", slot, listing)
        #                   | ("i", slot, listing, intro)
        self.listing_token, self.intro_token = {}, {}  # (slot, listing) / (slot, intro) -> token
        self.limited = {}  # address -> times Belong wrote to it without an account behind it (or with email off)
        self.inbound = {}  # address -> times mail from it was read
        self.changes = {}  # slot -> times it asked to link an address
        self.told = {}  # slot -> what was already emailed to it (sync)
        self.next_slot = 1

    def _lock(self):
        """The session lock, around what needs it. Tests run agent work inline (run_inline), and a simulated person's
        reply then takes the lock itself inside decide or send_message, so there, where nothing else runs at once, it
        isn't taken here."""
        return contextlib.nullcontext() if self.s.run_inline else self.s.lock

    # -- sending -----------------------------------------------------------------------------------

    def _send(self, to: str, kind: str, subject: str, body: str, sender: str = BELONG_ADDRESS, person=None,
              intro_id=None, author=None, slot=None) -> None:
        at = self.s.clock.now()
        rec = {"n": len(self.sent), "at": at, "from": sender, "to": to, "subject": subject[:SUBJECT_MAX],
               "body": body[:BODY_MAX], "kind": kind, "person": person, "board_change": self.s.board.changes}
        if intro_id:
            rec["intro_id"] = intro_id
        if author:
            rec["author"] = author
        self.sent.append(rec)
        self.boxes.setdefault(to, []).append({"n": len(self.boxes.get(to, [])), "direction": "in", "from": sender,
                                              "to": to, "subject": rec["subject"], "body": rec["body"], "at": at})
        # The presenter sees that Belong wrote, and what kind of email: never to whom or what it says.
        self.s._event("out", "Belong sent an email", f"{kind.capitalize()} email. Only its recipient reads what it "
                                                     "says.", slots=[slot] if slot else [])

    def _within_day(self, times: list) -> list:
        now = _when(self.s.clock.now())
        return [t for t in times if now - _when(t) < timedelta(days=1)]

    def _send_limited(self, to: str, kind: str, subject: str, body: str, sender: str = BELONG_ADDRESS) -> bool:
        """An email to an address with no account behind it (or with Belong by email off): fixed words only, and at
        most UNVERIFIED_PER_DAY in any 24 hours. Whether it went."""
        times = self.limited[to] = self._within_day(self.limited.get(to, []))
        if len(times) >= UNVERIFIED_PER_DAY:
            return False
        times.append(self.s.clock.now())
        self._send(to, kind, subject, body, sender)
        return True

    def _blocked(self, title: str, text: str) -> None:
        self.s._event("blocked", title, text)

    # -- the person's account ------------------------------------------------------------------------

    def state_for(self, slot: str):
        """Their own email settings, for their own phone only."""
        a = self.of.get(slot)
        return dict(a) if a else None

    def set_email(self, slot: str, value) -> None:
        """An app account asks to use an address for Belong by email (sign-up's email field, or Settings). It counts
        once confirmed. An address already linked to another account gets nothing, and the person is told the same as
        for any other, so nobody can learn whether an address has an account. "" takes their address off."""
        st = self.s._verified(slot)
        a = address(value) if value else ""
        if value and not a:
            raise MailError("That doesn't look like an email address.")
        old = self.of.get(slot)
        if old and old["address"] == a:
            return
        if a:
            times = self.changes[slot] = self._within_day(self.changes.get(slot, []))
            if len(times) >= ADDRESS_CHANGES_PER_DAY:
                raise MailError("You've changed your email address too often today. Try again tomorrow.")
            times.append(self.s.clock.now())
        if old and self.accounts.get(old["address"]) == slot:
            del self.accounts[old["address"]]
        self.of.pop(slot, None)
        if not a:
            self.s._event("in", f"{st.name} took their email address off", "Belong by email is off for them.",
                          slots=[slot])
            return
        self.of[slot] = {"address": a, "confirmed": False, "on": True, "updates": False}
        self.s._event("in", f"{st.name} added an email address", "It counts once they confirm it.", slots=[slot])
        if a in self.accounts:
            return  # another account's: nothing is sent, and nothing says so
        token = secrets.token_hex(16)
        self.tokens[token] = ("confirm", slot, a, self.s.clock.now())
        self._send_limited(a, "confirm", "Confirm your email address for Belong",
                           "Someone asked Belong to use this address for their account. If it was you, reply to this "
                           f"email or open {CONFIRM_LINK}{token} to confirm it.\n\nIf it wasn't you, ignore this email: "
                           "nothing more is done with it.", sender=f"c-{token}@{BELONG_DOMAIN}")

    def confirm(self, token) -> str:
        """Their address is theirs: the confirmation email's link was opened (or replied to). Returns the address."""
        found = self.tokens.get(token) if isinstance(token, str) else None
        if not found or found[0] != "confirm" or not self._fresh(found[3]):
            raise MailError("That link doesn't work any more.")
        _, slot, a, _ = found
        mine = self.of.get(slot)
        if slot not in self.s.slots or not mine or mine["address"] != a or a in self.accounts:
            raise MailError("That link doesn't work any more.")
        del self.tokens[token]
        mine["confirmed"] = True
        self.accounts[a] = slot
        self.ever[a] = self.s.slots[slot].person_id
        self.pending.pop(a, None)
        self.s._event("in", f"{self.s.slots[slot].name} confirmed their email address",
                      "They can use Belong by email now.", slots=[slot])
        return a

    def set_prefs(self, slot: str, prefs) -> None:
        """Belong by email on or off (off: mail from their address isn't read), and email updates (matches,
        questions and messages sent without their writing first). Only a plain true turns one on; a key not sent
        keeps what it was."""
        self.s._verified(slot)
        mine = self.of.get(slot)
        if not mine:
            raise MailError("Add your email address first.")
        prefs = prefs if isinstance(prefs, dict) else {}
        for k in ("on", "updates"):
            if k in prefs:
                mine[k] = prefs[k] is True
        self.s._event("in", f"{self.s.slots[slot].name} changed their email settings",
                      f"Belong by email {'on' if mine['on'] else 'off'}, updates {'on' if mine['updates'] else 'off'}.",
                      slots=[slot])

    def _fresh(self, at: str) -> bool:
        return _when(self.s.clock.now()) - _when(at) < timedelta(days=TOKEN_DAYS)

    def _usable(self, a: str):
        """The slot whose confirmed address this is, with Belong by email on, or None."""
        slot = self.accounts.get(a)
        mine = self.of.get(slot) if slot else None
        return slot if mine and mine["confirmed"] and mine["on"] and slot in self.s.slots else None

    # -- receiving -----------------------------------------------------------------------------------

    def receive(self, mail) -> str:
        """One email arriving at Belong. Call WITHOUT the session lock (the agents are called off it). Returns what
        happened, in one word, for the demo's mailbox: "ignored", "limited", "signup", "done"."""
        with self._lock():
            if not isinstance(mail, dict):
                return "ignored"
            sender, to = address(mail.get("from")), address(mail.get("to"))
            subject = str(mail.get("subject") or "")[:SUBJECT_MAX]
            body = str(mail.get("body") or "")[:BODY_MAX]
            if not sender or not to:
                return "ignored"
            if not authenticated(mail):
                # Its sender may not be who the From line says: nothing is done and nothing is sent back to that
                # address (it could be someone else's), and nothing of it is kept.
                self._blocked("Forged email ignored", "Its sender's domain didn't vouch for it, so Belong did nothing "
                                                      "and wrote nothing back.")
                return "ignored"
            times = self.inbound[sender] = self._within_day(self.inbound.get(sender, []))
            if len(times) >= INBOUND_PER_DAY:
                self._blocked("Email ignored", f"More than {INBOUND_PER_DAY} emails from one address today.")
                return "ignored"
            times.append(self.s.clock.now())
            self.boxes.setdefault(sender, []).append({"n": len(self.boxes.get(sender, [])), "direction": "out",
                                                      "from": sender, "to": to, "subject": subject, "body": body,
                                                      "at": self.s.clock.now()})
            text = own_text(body)
            if to == BELONG_ADDRESS:
                slot = self._usable(sender)
                if slot is None:
                    return self._unknown(sender, text)
                route = ("main", slot)
            else:
                m = _TOKEN_ADDRESS.fullmatch(to)
                found = self.tokens.get(m.group(2)) if m else None
                if not found or found[0] != m.group(1) and not (found[0] == "confirm" and m.group(1) == "c"):
                    self._blocked("Email ignored", "Sent to a reply address Belong never gave out.")
                    return "ignored"
                if found[0] == "confirm":
                    if found[2] != sender:
                        self._blocked("Email ignored", "A confirmation reply from another address.")
                        return "ignored"
                    try:
                        self.confirm(m.group(2))
                    except MailError:
                        return "ignored"
                    return "done"
                slot = self._usable(sender)
                if slot is None or slot != found[1]:
                    # A reply address works only for the address it was given to: a guessed, passed-on or stolen one
                    # does nothing, and gets no answer either way.
                    self._blocked("Email ignored", "A reply address used by an address it wasn't given to.")
                    return "ignored"
                route = found
        if route[0] == "main":
            return self._to_main(route[1], text)
        if route[0] == "l":
            return self._to_listing(route[1], route[2], text)
        return self._to_intro(route[1], route[2], route[3], text)

    def _unknown(self, sender: str, text: str) -> str:
        """Lock held. Mail to Belong from an address it can't act for: no account yet (sign-up), not confirmed yet,
        or Belong by email turned off. Fixed words only, at most UNVERIFIED_PER_DAY a day."""
        slot = next((s for s, a in self.of.items() if a["address"] == sender), None)
        if slot is not None and self.accounts.get(sender) == slot:  # their account's, with email off
            sent = self._send_limited(sender, "notice", "Belong by email is off",
                                      "Belong by email is off for this address, so nothing in your email was read or "
                                      "done. You can turn it on again in the app's settings.")
            return "limited" if sent else "ignored"
        if slot is not None and not self.of[slot]["confirmed"]:
            sent = self._send_limited(sender, "notice", "Confirm your email address first",
                                      "This address is waiting to be confirmed. Reply to the confirmation email Belong "
                                      "sent you, or open its link, and then write again.")
            return "limited" if sent else "ignored"
        p = self.pending.get(sender)
        if p is None or not self._fresh(p["at"]):
            if p is not None:
                self.tokens.pop(p["token"], None)
            token = secrets.token_hex(16)
            p = self.pending[sender] = {"token": token, "held": [], "at": self.s.clock.now()}
            self.tokens[token] = ("signup", sender, p["at"])
        if text and len(p["held"]) < HELD_MAX:
            p["held"].append(text)
        sent = self._send_limited(sender, "signup", "Finish signing up for Belong",
                                  "To use Belong by email, first finish the ID check: "
                                  f"{SIGNUP_LINK}{p['token']}\n\nIt asks your first name, your age and your gender. "
                                  "Until it's done, nothing you send goes live and nobody is matched with you. What "
                                  "you wrote is kept for your agent until then.\n\nIf you didn't write to Belong, "
                                  "ignore this email.")
        return "signup" if sent else "ignored"

    def signup(self, token, name, age, gender) -> str:
        """The sign-up link's page: the same ID check as the app's sign-up (verify). Makes their account (a phone
        slot of its own), links the address, and passes what they wrote before to their main agent. Call WITHOUT the
        session lock. Returns the new account's slot."""
        from .demo import DemoError, _Slot
        with self._lock():
            found = self.tokens.get(token) if isinstance(token, str) else None
            if not found or found[0] != "signup" or not self._fresh(found[2]):
                raise MailError("That link doesn't work any more. Write to Belong again for a new one.")
            a = found[1]
            if a in self.accounts:
                raise MailError("That address already has an account.")
            slot = f"E{self.next_slot}"
            while slot in self.s.slots or slot in self.s.handed_back:
                self.next_slot += 1
                slot = f"E{self.next_slot}"
            self.s.slots[slot] = _Slot(slot)
            try:
                self.s.verify(slot, name, age, gender)
            except DemoError:
                del self.s.slots[slot]
                raise
            self.next_slot += 1
            del self.tokens[token]
            held = self.pending.pop(a, {}).get("held", [])
            self.of[slot] = {"address": a, "confirmed": True, "on": True, "updates": True}
            self.accounts[a] = slot
            self.ever[a] = self.s.slots[slot].person_id
            st = self.s.slots[slot]
            self._told(slot)["main"] = len(st.main_chat)
            if held:
                st.greeted = False  # they've already said what they want: that goes to their agent, not Your info
            else:
                self._send(a, "reply", "Welcome to Belong", st.main_chat[-1]["text"] + self._main_footer(),
                           person=st.person_id, slot=slot)
        if held:
            self._to_main(slot, "\n\n".join(held))
        return slot

    # -- what a person's email asks for --------------------------------------------------------------

    def _told(self, slot: str) -> dict:
        return self.told.setdefault(slot, {"main": 0, "listings": {}, "intros": set(), "connected": set(),
                                           "relayed": {}, "questions": set()})

    def _to_main(self, slot: str, text: str) -> str:
        """Mail to Belong itself: their main agent, as the chat icon in the app."""
        from .demo import DemoError
        error = None
        if not text:
            error = "Your email was empty, so there was nothing to pass on."
        else:
            try:
                self.s.main_message(slot, text)
            except DemoError as e:
                error = str(e)
        with self._lock():
            if slot not in self.s.slots:
                return "ignored"
            st, told = self.s.slots[slot], self._told(slot)
            said = [m["text"] for m in st.main_chat[told["main"]:] if m.get("from") == "agent"]
            opened = [lid for m in st.main_chat[told["main"]:] for lid in m.get("listings", [])]
            told["main"] = len(st.main_chat)
            words = "\n\n".join(said) if error is None else error
            self._send(self.of[slot]["address"], "reply", "Re: your message to Belong", words + self._main_footer(),
                       person=st.person_id, slot=slot)
            for lid in dict.fromkeys(opened):
                if any(l.id == lid for l in st.listings):
                    self._listing_mail(slot, lid, [])
        return "done"

    @staticmethod
    def _main_footer() -> str:
        return ("\n\n--\nReply to this email to talk to your agent: it can start a listing, change one, or answer a "
                "match for you.")

    def _to_listing(self, slot: str, listing_id: str, text: str) -> str:
        """Mail to one listing's reply address: "start" goes live through the Warden's entry check, a yes or no
        answers its one question waiting, and anything else goes to that listing's own agent."""
        from .demo import DemoError
        with self._lock():
            st = self.s.slots[slot]
            mine = next((l for l in st.listings if l.id == listing_id), None)
            if mine is None:
                self._send(self.of[slot]["address"], "reply", "That listing was deleted",
                           "That listing was deleted, so nothing was done.", person=st.person_id, slot=slot,
                           sender=self._reply_address("l", (slot, listing_id), (slot, listing_id)))
                return "done"
            word = one_word(text)
            if word in START_WORDS:
                return self._start(slot, mine)
            asked = self.s._listing_state(mine)["followups"]
            if len(asked) == 1 and (word in REPLY_WORDS if asked[0]["answer"]["type"] == "yes_no"
                                    else _AGE_RANGE.fullmatch(word) is not None):
                return self._answer(slot, mine, asked[0], word, text)
        try:
            self.s.agent_message(slot, text, listing_id)
            notes = []
        except DemoError as e:
            notes = [str(e)]
        with self._lock():
            st = self.s.slots.get(slot)
            mine = next((l for l in st.listings if l.id == listing_id), None) if st else None
            if mine is not None:
                start = self._told(slot)["listings"].get(listing_id, 0)
                moved = [m["moved_to"] for m in mine.chat[start:] if m.get("moved_to")]
                self._listing_mail(slot, listing_id, notes)
                for lid in dict.fromkeys(moved):  # a separate listing its agent started: its own email and address
                    if any(l.id == lid for l in st.listings):
                        self._listing_mail(slot, lid, [])
        return "done"

    def _start(self, slot: str, mine) -> str:
        """Lock held. Start matching (or save changes) from the draft as it stands, as the phone sends it."""
        from .demo import DemoError
        notes = []
        if not mine.draft:
            notes.append("There's nothing to start yet. Tell me what you're looking for first.")
        elif mine.id in self.s.board and not self.s._unsaved(mine):
            notes.append("Your listing is already live, with nothing new to save.")
        else:
            keep = ("about", "name", "compare", "steps", "required")
            fields = [{"key": f["key"], "value": f["value"], "visibility": f["visibility"],
                       "confirmed": bool(f.get("confirmed")),
                       **({k: f[k] for k in keep if k in f} if is_detail_key(f["key"]) else {})}
                      for f in mine.draft.get("fields", [])
                      if f.get("enabled", True) and f.get("value") not in (None, "", [])]
            try:
                self.s.submit(slot, {"intent_text": mine.draft.get("intent_text", ""),
                                     "exactness": mine.draft.get("exactness", 0.6), "fields": fields}, mine.id)
            except DemoError as e:
                notes.append(str(e))
            if mine.entry and not mine.entry["accepted"]:
                notes.append("It couldn't go live: " + " ".join(mine.entry["problems"]))
        self._listing_mail(slot, mine.id, notes)
        return "done"

    def _answer(self, slot: str, mine, question: dict, word: str, text: str) -> str:
        """Lock held. Their answer to the one question waiting on this listing, in the fixed form it asks for."""
        from .demo import DemoError
        if question["answer"]["type"] == "age_range":
            m = _AGE_RANGE.fullmatch(word)
            answer = {"min": m.group(1), "max": m.group(2)} if m else {}
        else:
            answer = {"yes": REPLY_WORDS[word]}
        notes = []
        try:
            self.s.answer_followup(slot, question["question_id"], answer, mine.id)
            notes.append("Thanks, that's your answer.")
        except DemoError as e:
            notes.append(str(e))
        self._listing_mail(slot, mine.id, notes)
        return "done"

    def _to_intro(self, slot: str, listing_id: str, intro_id: str, text: str) -> str:
        """Mail to an introduction's reply address: yes or no while it waits on them; once both said yes, a message to
        the other person (send_message)."""
        from .demo import DemoError
        with self._lock():
            st = self.s.slots[slot]
            a, person = self.of[slot]["address"], st.person_id
            here = {"person": person, "slot": slot,  # answered from the same reply address
                    "sender": self._reply_address("i", (slot, intro_id), (slot, listing_id, intro_id))}
            mine = next((l for l in st.listings if l.id == listing_id), None)
            if mine is None:
                self._send(a, "reply", "That listing was deleted", "That listing was deleted, so nothing was done.",
                           **here)
                return "done"
            item = next((i for i in self.s._listing_state(mine)["intros"] if i["intro_id"] == intro_id), None)
            status = item["status"] if item else "closed"
            if status == "connected":
                if not text:
                    return "done"
                try:
                    self.s.send_message(slot, intro_id, text)
                except DemoError as e:
                    self._send(a, "reply", "Your message wasn't sent", str(e), **here)
                return "done"
            word = one_word(text)
            if status == "pending" and word in REPLY_WORDS:
                try:
                    self.s.decide(slot, intro_id, REPLY_WORDS[word])
                except DemoError as e:
                    self._send(a, "reply", "Your answer wasn't recorded", str(e), **here)
                    return "done"
                words = ("Thanks, you said yes. You'll hear from Belong when they answer." if REPLY_WORDS[word]
                         else "Thanks, you said no. Nobody is told who said no.")
                if REPLY_WORDS[word] and self.s.warden.is_connected(intro_id):
                    return "done"  # connected: the connected email says so (sync, in decide)
                self._send(a, "reply", "Your answer", words, **here)
                return "done"
            words = {"pending": "To answer this match, reply with just yes or no. Nothing else is passed on until "
                                "you've both said yes.",
                     "waiting": "You've said yes. Nothing is passed on until they say yes too."}.get(
                status, "This match is closed, so nothing was done.")
            self._send(a, "reply", "About this match", words, **here)
        return "done"

    # -- what Belong writes about a listing ------------------------------------------------------------

    def _reply_address(self, kind: str, key: tuple, target: tuple) -> str:
        table = self.listing_token if kind == "l" else self.intro_token
        token = table.get(key)
        if token is None:
            token = table[key] = secrets.token_hex(16)
            self.tokens[token] = (kind, *target)
        return f"{kind}-{token}@{BELONG_DOMAIN}"

    def _listing_mail(self, slot: str, listing_id: str, notes: list) -> None:
        """Lock held. One listing's email to its own person: what its agent said since the last one, the notes, and
        the profile as their phone shows it, hidden details included (to them alone), from that listing's own reply
        address."""
        st = self.s.slots[slot]
        phone = self.s.phone_state(slot)
        l = next(x for x in phone["listings"] if x["id"] == listing_id)
        told = self._told(slot)["listings"]
        said = [m["text"] for m in l["chat"][told.get(listing_id, 0):] if m.get("from") == "agent"]
        told[listing_id] = len(l["chat"])
        parts = [*said, *notes, self._profile(l)]
        if l["listed"]:
            parts.append("It's live." + (" Some changes on it aren't live yet: reply start to save them."
                                         if l["unsaved"] else ""))
        elif self.s._ready(l["draft"]):
            parts.append("It isn't live yet. Reply start to start matching, or tell me what to change.")
        else:
            parts.append("It isn't live yet. Tell me more, and I'll fill it in.")
        sender = self._reply_address("l", (slot, listing_id), (slot, listing_id))
        self._send(self.of[slot]["address"], "draft", f"Your listing: {l['title']}", "\n\n".join(p for p in parts if p),
                   sender=sender, person=st.person_id, slot=slot)

    @staticmethod
    def _profile(l: dict) -> str:
        """A listing's profile as the phone shows it to its person: shown details, then hidden ones, each marked."""
        rows = [f for f in (l.get("draft") or {}).get("fields", [])
                if f.get("enabled", True) and f.get("value") not in (None, "", [])]
        if not rows:
            return ""
        line = lambda f: f"  {f.get('label') or agent.label_for(f['key'])}: {_value(f['value'])}"
        shown = [line(f) for f in rows if f.get("visibility") != "hidden"]
        hidden = [line(f) for f in rows if f.get("visibility") == "hidden"]
        out = ["Your profile (only you get this email):", "Shown", *shown]
        if hidden:
            out += [HIDDEN_NOTE, *hidden]
        return "\n".join(out)

    # -- what Belong writes without being asked: only to accounts with email updates on ----------------------

    def sync(self) -> None:
        """Lock held. For each account with email updates on: what its phone now shows that it hasn't been emailed
        yet (a new match, a question, being connected, a message from someone it's connected with, its agent's own
        messages), written from that phone's own phone_state."""
        for slot, mine in list(self.of.items()):
            if not (mine["confirmed"] and mine["on"] and mine["updates"]) or slot not in self.s.slots:
                continue
            if self.s.slots[slot].person is None:
                continue
            self._sync_one(slot)

    def _sync_one(self, slot: str) -> None:
        st, told, a = self.s.slots[slot], self._told(slot), self.of[slot]["address"]
        phone = self.s.phone_state(slot)
        if not phone["main_busy"]:
            # Only what their agent wrote on its own (a question it asks them), never its replies to what they wrote
            # in the app: those are on their phone, where they asked.
            chat = phone["main_chat"]
            said = [m["text"] for n, m in enumerate(chat[told["main"]:], told["main"])
                    if m.get("from") == "agent" and not (n and chat[n - 1].get("from") == "me")]
            told["main"] = len(chat)
            if said:
                self._send(a, "reply", "A message from your agent", "\n\n".join(said) + self._main_footer(),
                           person=st.person_id, slot=slot)
        for l in phone["listings"]:
            new = [m for m in l["chat"][told["listings"].get(l["id"], len(l["chat"])):]
                   if m.get("from") == "agent" and m.get("notice") not in ("match", "question")]
            if l["id"] in told["listings"] and new and not l["agent_busy"]:
                self._listing_mail(slot, l["id"], [])
            for q in l["followups"]:
                key = (l["id"], q["question_id"], q["question_text"])
                if key in told["questions"]:
                    continue
                told["questions"].add(key)
                how = ("Reply with an age range, like 30 to 45." if q["answer"]["type"] == "age_range"
                       else "Reply with just yes or no.")
                self._send(a, "question", f"A question about your listing: {l['title']}",
                           f"{q['question_text']}\n\n{how}",
                           sender=self._reply_address("l", (slot, l["id"]), (slot, l["id"])),
                           person=st.person_id, slot=slot)
            for i in l["intros"]:
                self._sync_intro(slot, st, a, told, l, i)

    def _sync_intro(self, slot, st, a, told, l, i) -> None:
        iid = i["intro_id"]
        sender = self._reply_address("i", (slot, iid), (slot, l["id"], iid))
        if iid not in told["intros"]:
            told["intros"].add(iid)
            if i["status"] in ("pending", "waiting"):
                view = i["view"] or {}
                fields, wishes = [], []
                for k, v in (view.get("fields") or {}).items():
                    if k == "kind":
                        continue
                    ideally = " (ideally)" if isinstance(v, dict) and v.get("required") is False else ""
                    (wishes if k.startswith("them:") else fields).append(f"  {agent.label_for(k)}: {_value(v)}{ideally}")
                top = ("Close match: not exactly what you asked for. They aren't told about you unless you say yes."
                       if i["close"] else f"Belong found someone for your listing: {l['title']}.")
                ask = ("Reply with just yes if you'd like to be put in touch, or no if not. Nobody is told who said no."
                       if i["status"] == "pending" else "You've said yes. You'll hear when they answer.")
                self._send(a, "intro", f"Belong found someone for: {l['title']}",
                           "\n\n".join([top, "What they show:\n" + "\n".join(fields),
                                        *(["What they'd like:\n" + "\n".join(wishes)] if wishes else []),
                                        f"Why: {view.get('reason', '')}", ask]),
                           sender=sender, person=st.person_id, intro_id=iid, slot=slot)
        if i["status"] != "connected":
            return
        if iid not in told["connected"]:
            told["connected"].add(iid)
            self._send(a, "connected", f"You're connected: {l['title']}",
                       "You both said yes. Reply to this email to write to them: Belong passes your message on, and "
                       "neither of you sees the other's email address. Your messages also show in the app's Found "
                       "chat.", sender=sender, person=st.person_id, intro_id=iid, slot=slot)
        thread = i.get("thread") or []
        first = (i["view"] or {}).get("fields", {}).get("first_name")
        for n in range(told["relayed"].get(iid, 0), len(thread)):
            m = thread[n]
            if m["mine"]:
                continue
            who = first if isinstance(first, str) and first else "Your match"
            self._send(a, "relay", f"Re: {l['title']}",
                       f"{who} wrote:\n\n{m['text']}\n\n--\nReply to this email to answer. Belong passes it on; "
                       "neither of you sees the other's email address.",
                       sender=sender, person=st.person_id, intro_id=iid, author=self._other(iid, l["id"]), slot=slot)
        told["relayed"][iid] = len(thread)

    def _other(self, intro_id: str, listing_id: str) -> str:
        intro = self.s.intros[intro_id]
        return intro.person_b if intro.person_a == listing_id else intro.person_a

    # -- the demo's mailbox, and the audit ----------------------------------------------------------------

    def mailbox(self, a: str) -> list:
        """One address's own mail, both ways (only ever shown for that address)."""
        return [dict(m) for m in self.boxes.get(address(a), [])]

    def audit_input(self) -> dict:
        """Everything the leak audit (leaks.py, A13) reads about email, as plain data: every email sent, every
        address ever linked and to whom, the threads relayed messages come from, what each person typed themselves
        (their own words may come back to them), and which decisions were yes."""
        own = {}
        for st in list(self.s.slots.values()) + list(self.s.handed_back.values()):
            words = [st.name or ""] + [m["text"] for m in st.main_chat + st.info_chat if m.get("from") == "me"]
            for l in st.listings:
                words += [m.get("typed") or m["text"] for m in l.chat if m.get("from") in ("me", "main")]
                words += list(l.said_before)
            own[st.person_id] = [w for w in words if w]
        return {"mails": [dict(m) for m in self.sent], "accounts": dict(self.ever), "domain": BELONG_DOMAIN,
                "limited_per_day": UNVERIFIED_PER_DAY, "own_words": own,
                "threads": {k: [{"from": m["from"], "text": m["text"]} for m in v] for k, v in self.s.threads.items()},
                "yes": sorted(k for k, v in self.s.decisions.items() if v is True)}
