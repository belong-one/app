"""The message channel: people use Belong entirely by sending it messages from an address, as one more front end
(SPEC §6.3; TRUST.md #58 to #64, #136). It is meant to carry text messages or messaging apps later.

Off unless BELONG_CHANNEL=on (switches.channel_on; DemoSession.channel_on): while off nothing here sends, reads or
answers anything (_send and receive do nothing), the server answers its routes as unknown ones, and no page, phone, AI
tool, website or trust page offers it or shows an address for it.

Simulated in the demo: nothing is really sent and there is no message provider. Each address has an in-memory inbox,
and an inbound message is a plain dict {from, to, subject, body, auth}, where auth stands for what the receiving server
found (SPF, DKIM and DMARC, and the domain they were aligned to).

It acts only through the methods a phone's own taps call (DemoSession.main_message, agent_message, submit,
answer_followup, decide, send_message, verify, sign_up), so every Warden check and hard rule applies unchanged, and
every message it sends about the person's account is written from that person's own phone_state, so a message can say
nothing their phone wouldn't show them. The fixed rules here:

  - A message is read only when its sender's own domain vouches for it (authenticated): a forged From gets no action
    and no reply, so nobody can make Belong write to someone else.
  - An address with no account, or one with the message channel turned off, gets at most UNVERIFIED_PER_DAY messages
    in any 24 hours, each in fixed words. The first is the sign-up link: its page opens the account through the text message
    door (a code to their phone number, the same as the app's: sign_up) or straight through the ID check (verify).
    Until then there is no account: nothing goes live and nobody is matched; what they wrote is kept (at most HELD_MAX
    messages) and passed to their main agent once they have one.
  - An address belongs to at most one account. A person registered in the app can add theirs (set_address); it counts once
    they type, on that same phone, the code Belong sent to it (confirm), so linking needs both the phone and
    the inbox, and nothing done in the inbox alone (a reply, an auto-reply, a link opened) links it to anyone. A
    claim nobody confirmed affects nobody else: messages from that address are read as from any address without an
    account, and the claim lapses with its code (TOKEN_DAYS).
  - Each listing and each introduction has its own reply address with an unguessable token (l-..., i-...). A token
    works only for messages from the address of the person it was made for; anything else is ignored without a reply.
    Once what it is about is no longer theirs (a deleted listing, a match that closed), it does nothing and gets
    only a fixed note back, to that same person.
  - Automatic messages (Auto-Submitted, RFC 3834: out-of-office and the like) are never read or answered.
  - What a person wrote is their reply alone: quoted text (">" lines, an "On ... wrote:" header over up to three
    lines, an "Original Message" or From:/Sent:/To: header block) and a signature ("-- ", "Sent from ...") are cut
    off. A message to pass on that still holds their own address or one of Belong's addresses isn't passed on.
  - Every message about an account goes to its confirmed address as it is when the message goes, never to an address
    that changed while its agent worked.
  - A match is answered only by the reply "yes" or "no" alone (or through the main agent's own answer_match tool,
    which needs their clear words). After both said yes, replies to the introduction's address go through
    send_message to the other person, who sees Belong's relay address, never the real one; their messages come back
    the same way, and also show in the app's Found chat.
  - Belong sends matches, questions and messages unprompted only to an account with message updates on (on for
    someone who signed up through the channel, off for an app account until they turn it on); what it sends follows
    the listing's own choices for close matches and questions, because it is only what the phone already shows.
  - An introduction message says the match came through a holders-only listing exactly when it was first issued under
    one, in fixed words, never naming the badge (HELD_LINE; TRUST.md #97).

With kept accounts (accounts.py; TRUST.md #82), while messages are simulated, only test addresses (test_address) can sign
up, be added or write to Belong; each message in an inbox records which browser or account may read it, so a
sign-up link or code sent for one browser's sign-up shows in no other and works in no other; and messages from an address
someone else holds or is signing up with gets a stand-in answer only its writer sees, the same as a free address's.

Every message Belong sends is kept (sent) for the leak audit (leaks.py, A13), which checks each one against what its
recipient may know, by its own code.
"""
from __future__ import annotations

import contextlib
import re
import secrets
from datetime import datetime, timedelta

from . import agent
from .schema import BADGE, gender_label, genders_text, is_detail_key

BELONG_DOMAIN = "belong.example"  # a reserved name: the demo sends nothing anywhere
BELONG_ADDRESS = "hello@" + BELONG_DOMAIN
UNVERIFIED_PER_DAY = 3  # messages to an address without an account (or with the message channel off), any 24 hours
CONFIRM_PER_DAY = 1  # of those, confirmation codes (whoever asked), so others' claims never use up its sign-up messages
CONFIRM_TRIES = 5  # wrong codes before a claim is dropped
INBOUND_PER_DAY = 50  # messages read from one address in any 24 hours; past that, none is read or answered
HELD_MAX = 5  # messages kept from an address before its ID check
ADDRESS_CHANGES_PER_DAY = 3  # times an account may ask to link an address, any 24 hours
TOKEN_DAYS = 7  # a sign-up link or a confirmation code works this long, and an unconfirmed claim lasts as long
SUBJECT_MAX, BODY_MAX, TEXT_MAX = 200, 8000, 2000
SIGNUP_LINK = "https://" + BELONG_DOMAIN + "/signup/"
REPLY_WORDS = {"yes": True, "no": False}
START_WORDS = {"start", "start matching"}
HIDDEN_NOTE = "Hidden, used for matching, never shown"
BADGE_LINE = "Their account: "  # then the Warden's badge, in its exact words (schema.BADGE)
HELD_LINE = "You matched through a holders-only listing."  # a match first issued under holders only (TRUST.md #97)

_ADDRESS = re.compile(r"[a-z0-9._%+-]{1,64}@[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+")
_TOKEN_ADDRESS = re.compile(r"([li])-([0-9a-f]{32})@" + re.escape(BELONG_DOMAIN))
_ANY_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_AGE_RANGE = re.compile(r"(\d{2})\s*(?:to|-|–)\s*(\d{2})")  # an age range answer, the whole reply


# The names set aside for examples and tests (RFC 2606, RFC 6761), which no real inbox uses. With kept accounts, while
# messages are simulated (the demo shows every inbox on screen), only addresses here can sign up, be added to an account or
# write to Belong, so nobody can put a real person's address on an account, lock its owner out, or ask whether it has an
# account (Channel.test_only).
TEST_DOMAINS = ("example.com", "example.org", "example.net")
TEST_ENDINGS = (".test", ".invalid", ".example")
TEST_ONLY = ("Use a made-up address at example.com or ending in .test, like ren@example.com: this demo shows every "
             "inbox on screen.")
OFF = "That isn't something Belong can do."  # while the channel is off (switches.channel_on), as an unknown action
DEAD_LINK = "That link doesn't work any more. Write to Belong again for a new one."


def test_address(a: str) -> bool:
    """Is this address (in address() form) at a name set aside for examples and tests?"""
    domain = a.rpartition("@")[2]
    return domain in TEST_DOMAINS or domain.endswith(TEST_ENDINGS)


class ChannelError(ValueError):
    """A request the inbox can't carry out (shown to whoever made it, in plain words)."""


def address(value) -> str:
    """An address in one form (lower case, no spaces around it), or "" if it isn't one."""
    a = value.strip().lower() if isinstance(value, str) else ""
    return a if len(a) <= 254 and _ADDRESS.fullmatch(a) else ""


def authenticated(msg: dict) -> bool:
    """Does the sender's own domain vouch for this message (the receiving server's results)? DMARC passed, aligned to the
    From address's own domain, with SPF or DKIM passing. A fixed rule: anything else is forged or unknown."""
    sender = address(msg.get("from"))
    auth = msg.get("auth")
    if not sender or not isinstance(auth, dict):
        return False
    return (auth.get("dmarc") == "pass" and auth.get("domain") == sender.split("@", 1)[1]
            and "pass" in (auth.get("spf"), auth.get("dkim")))


def simulated_auth(sender: str, choice: str) -> dict:
    """What the receiving server would find, for the demo's inbox: "pass" (sent by the address's own server) or
    "forged" (anyone else writing its address on the From line)."""
    if choice == "pass":
        return {"spf": "pass", "dkim": "pass", "dmarc": "pass", "domain": (address(sender) or "@").split("@", 1)[1]}
    return {"spf": "fail", "dkim": "fail", "dmarc": "fail", "domain": "elsewhere.example"}


_HEADER = re.compile(r"\s*\*?(From|Sent|To|Date|Subject|Cc)\*?\s*:", re.I)
_SEPARATOR = re.compile(r"\s*(_{3,}|-{3,}|={3,})\s*")
_QUOTE_HEAD = re.compile(r"\s*-{2,}\s*(Original Message|Forwarded message)\b.*", re.I)
_SIGNATURE = re.compile(r"--\s?")  # the signature line (RFC 3676: "-- "), or "--"
_SENT_FROM = re.compile(r"\s*Sent from \S.{0,60}", re.I)


def own_text(body) -> str:
    """What the person wrote: their reply alone, at most TEXT_MAX characters. Quoted text is cut off (lines starting
    ">", and from an "On ... wrote:" header spread over up to three lines, an "Original Message" or "Forwarded
    message" line, or a From:/Sent:/To: header block, after a separator line or not), and so is a signature (from a
    line "-- " on, and a last line "Sent from ...")."""
    lines = (body if isinstance(body, str) else "").replace("\r\n", "\n").split("\n")
    kept = []
    for n, line in enumerate(lines):
        if line.lstrip().startswith(">"):
            continue
        if _SIGNATURE.fullmatch(line) or _QUOTE_HEAD.fullmatch(line):
            break
        if line.strip().startswith("On ") and any(
                " ".join(l.strip() for l in lines[n:n + k]).endswith("wrote:") for k in (1, 2, 3)):
            break
        after = [l for l in lines[n + 1:n + 4] if l.strip()]
        if _SEPARATOR.fullmatch(line) and after and _HEADER.match(after[0]):
            break
        if re.match(r"\s*\*?From\*?\s*:", line, re.I) and any(_HEADER.match(l) for l in after):
            break
        kept.append(line)
    while kept and (not kept[-1].strip() or _SENT_FROM.fullmatch(kept[-1])):
        kept.pop()
    return "\n".join(kept).strip()[:TEXT_MAX]


def one_word(text: str) -> str:
    """The whole reply as one plain word or phrase in lower case (punctuation at its ends taken off), or "" when it
    says more than one line."""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    return re.sub(r"\s+", " ", lines[0].strip(" .!,;:")).lower() if len(lines) == 1 else ""


def _when(ts: str) -> datetime:
    return datetime.fromisoformat(ts.rstrip("Z"))


def _value(v, key: str = "") -> str:
    if isinstance(v, dict):  # an open detail in an introduction's view
        v = v.get("values", [])
    if key in ("gender", "wants_gender"):  # shown as Female, Male, Other (schema.GENDER_LABELS)
        return genders_text(v, ", ") if key == "wants_gender" else gender_label(v)
    return ", ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v)


class Channel:
    """The message front end of one demo session. Its methods that act for a person take the session lock themselves
    around what needs it (receive and signup call the agents off the lock, as the phone's own requests do); sync, and
    the account methods (set_address, confirm, set_prefs, state_for), expect it held."""

    def __init__(self, session):
        self.s = session
        self.boxes = {}  # address -> [{"n", "direction": "in"|"out", "from", "to", "subject", "body", "at"}]
        self.sent = []  # every message Belong sent, with what the leak audit (A13) needs
        self.accounts = {}  # linked address -> slot (confirmed)
        self.links = {}  # address -> [{"person", "from", "until"}]: who held it, between which messages sent (the audit)
        self.of = {}  # slot -> {"address", "confirmed", "on", "updates"} (what their own phone shows)
        self.claims = {}  # slot -> {"address", "code", "at", "tries"}: an address added, not confirmed yet
        self.pending = {}  # address without an account -> {"token", "held": [texts], "at"}
        self.tokens = {}  # token -> ("signup", address, at) | ("l", slot, listing) | ("i", slot, listing, intro)
        self.by_channel = set()  # (intro id, n): the messages in a thread that came through the channel (the audit)
        self.listing_token, self.intro_token = {}, {}  # (slot, listing) / (slot, intro) -> token
        self.limited = {}  # address -> times Belong wrote to it without an account behind it (or with the channel off)
        self.inbound = {}  # address -> times a message from it was read
        self.changes = {}  # slot -> times it asked to link an address
        self.told = {}  # slot -> what was already sent to it (sync)
        # With kept accounts, each message in an inbox carries who may read it ("owner"): the browser that wrote it
        # (a hash of its channel cookie) or the account that asked for a code ("slot:<slot>"); None for messages to a
        # confirmed account. The server shows a browser only its own (server.inbox). Messages from an address someone
        # else holds or is signing up with gets a stand-in answer only its writer sees (_stand_in), counted here.
        self.stand_ins = {}  # (owner, address) -> {"read": [times], "sent": [times], "token": a link that works nowhere}
        self.next_slot = 1

    def _lock(self):
        """The session lock, around what needs it. Tests run agent work inline (run_inline), and a simulated person's
        reply then takes the lock itself inside decide or send_message, so there, where nothing else runs at once, it
        isn't taken here."""
        return contextlib.nullcontext() if self.s.run_inline else self.s.lock

    # -- sending -----------------------------------------------------------------------------------

    @property
    def test_only(self) -> bool:
        """With kept accounts: only test addresses (test_address) may sign up, be added or write to Belong."""
        return self.s.store is not None

    @property
    def on(self) -> bool:
        """Is the message channel on (switches.channel_on, read by the session)? Off: nothing is sent or read."""
        return self.s.channel_on

    def _off(self) -> None:
        """Refuse what only the channel does while it is off, in the same words as any unknown action."""
        if not self.on:
            raise ChannelError(OFF)

    def _send(self, to: str, kind: str, subject: str, body: str, sender: str = BELONG_ADDRESS, person=None,
              intro_id=None, author=None, slot=None, owner=None) -> None:
        if not self.on:  # off: nothing is ever sent, whoever asks
            return
        at = self.s.clock.now()
        rec = {"n": len(self.sent), "at": at, "from": sender, "to": to, "subject": subject[:SUBJECT_MAX],
               "body": body[:BODY_MAX], "kind": kind, "person": person, "board_change": self.s.board.changes}
        if intro_id:
            rec["intro_id"] = intro_id
        if author:
            rec["author"] = author
        self.sent.append(rec)
        self.boxes.setdefault(to, []).append({"n": len(self.boxes.get(to, [])), "direction": "in", "from": sender,
                                              "to": to, "subject": rec["subject"], "body": rec["body"], "at": at,
                                              "owner": owner})
        # The presenter sees that Belong wrote, and what kind of message: never to whom or what it says.
        self.s._event("out", "Belong sent a message", f"{kind.capitalize()} message. Only its recipient reads what it "
                                                     "says.", slots=[slot] if slot else [])

    def _now(self) -> str:
        """Now in real time (DemoSession._real_now), never the demo's clock that matching moves on: what the daily
        limits and a link's or code's freshness read, as plans and doors do, so no run of the Matchmaker resets a limit
        or ages a code."""
        return self.s._real_now()

    def _within_day(self, times: list) -> list:
        now = _when(self._now())
        return [t for t in times if now - _when(t) < timedelta(days=1)]

    def _send_limited(self, to: str, kind: str, subject: str, body: str, sender: str = BELONG_ADDRESS,
                      owner=None) -> bool:
        """A message to an address with no account behind it (or with the message channel off): fixed words only, and at
        most UNVERIFIED_PER_DAY in any 24 hours, of them at most CONFIRM_PER_DAY confirmation codes. Whether it
        went."""
        now = _when(self._now())
        sent = self.limited[to] = [(t, k) for t, k in self.limited.get(to, []) if now - _when(t) < timedelta(days=1)]
        if len(sent) >= UNVERIFIED_PER_DAY or kind == "confirm" and \
                sum(k == "confirm" for _, k in sent) >= CONFIRM_PER_DAY:
            return False
        sent.append((self._now(), kind))
        self._send(to, kind, subject, body, sender, owner=owner)
        return True

    def _to(self, slot: str, via: str | None = None):
        """The address a message about this account goes to, read when it goes: its confirmed address, still linked
        to it (and, given via, still the address the request came from), or None: then nothing is sent."""
        mine = self.of.get(slot)
        a = mine["address"] if mine else None
        if not a or not mine["confirmed"] or self.accounts.get(a) != slot or slot not in self.s.slots:
            return None
        return a if via is None or a == via else None

    def _send_to(self, slot: str, kind: str, subject: str, body: str, via: str | None = None, **kw) -> bool:
        """A message to an account's own address (_to), or none when it has none confirmed now. Whether it went."""
        a = self._to(slot, via)
        if a is None:
            self._blocked("Message not sent", "The account's confirmed address changed meanwhile, so Belong sent "
                                            "nothing.")
            return False
        self._send(a, kind, subject, body, person=self.s.slots[slot].person_id, slot=slot, **kw)
        return True

    def _link(self, a: str, slot: str) -> None:
        self.accounts[a] = slot
        self.links.setdefault(a, []).append({"person": self.s.slots[slot].person_id, "from": len(self.sent),
                                             "until": None})

    def _unlink(self, a: str) -> None:
        self.accounts.pop(a, None)
        for held in self.links.get(a, []):
            if held["until"] is None:
                held["until"] = len(self.sent)

    def _expire(self) -> None:
        """A claim nobody confirmed lapses with its code."""
        for slot, claim in list(self.claims.items()):
            if not self._fresh(claim["at"]):
                del self.claims[slot]
                mine = self.of.get(slot)
                if mine and not mine["confirmed"] and mine["address"] == claim["address"]:
                    del self.of[slot]

    def _blocked(self, title: str, text: str) -> None:
        self.s._event("blocked", title, text)

    # -- the person's account ------------------------------------------------------------------------

    def state_for(self, slot: str):
        """Their own message settings, for their own phone only."""
        self._expire()
        a = self.of.get(slot)
        return dict(a) if a else None

    def set_address(self, slot: str, value) -> None:
        """An app account asks to use an address for the message channel (sign-up's address field, or Settings). It counts
        once they type, on this phone, the code Belong sends to that address (confirm). An address already linked to
        another account gets nothing, and the person is told the same as for any other, so nobody can learn whether
        an address has an account. A claim not confirmed changes nothing for anyone else, and lapses with its code.
        "" takes their address off."""
        self._off()
        st = self.s._signed_up(slot)
        self._expire()
        a = address(value) if value else ""
        if value and not a:
            raise ChannelError("That doesn't look like an address.")
        if a and self.test_only and not test_address(a):
            raise ChannelError(TEST_ONLY)
        old = self.of.get(slot)
        if old and old["address"] == a:
            return
        if a:
            times = self.changes[slot] = self._within_day(self.changes.get(slot, []))
            if len(times) >= ADDRESS_CHANGES_PER_DAY:
                raise ChannelError("You've changed your address too often today. Try again tomorrow.")
            times.append(self._now())
        if old and self.accounts.get(old["address"]) == slot:
            self._unlink(old["address"])
        self.of.pop(slot, None)
        self.claims.pop(slot, None)
        if not a:
            self.s._event("in", f"{st.name} took their address off", "The message channel is off for them.",
                          slots=[slot])
            return
        code = f"{secrets.randbelow(10 ** 6):06d}"
        self.of[slot] = {"address": a, "confirmed": False, "on": True, "updates": False}
        self.claims[slot] = {"address": a, "code": code, "at": self._now(), "tries": 0}
        self.s._event("in", f"{st.name} added an address", "It counts once they type the code Belong sent "
                                                                 "to it.", slots=[slot])
        if self.s.channel_held(a, slot):
            return  # another account's: nothing is sent, and nothing says so
        self._send_limited(a, "confirm", "Your code for Belong",
                           f"Your code is {code}.\n\nSomeone asked Belong to use this address for an account they "
                           "made in the Belong app. If it was you, type this code in the app, on the phone where you "
                           "added the address. Replying to this message or forwarding it does nothing.\n\nIf it wasn't "
                           "you, ignore this message: nothing is linked, and nothing more is sent about it. To use "
                           f"the message channel yourself, write to {BELONG_ADDRESS}.", owner=f"slot:{slot}")

    def confirm(self, slot: str, code) -> str:
        """Their address is theirs: they typed, on the phone that added it, the code Belong sent to it. Returns the
        address. A wrong code counts, and after CONFIRM_TRIES the claim is dropped."""
        self._off()
        self.s._signed_up(slot)
        self._expire()
        claim, mine = self.claims.get(slot), self.of.get(slot)
        if not claim or not mine or mine["confirmed"] or mine["address"] != claim["address"]:
            raise ChannelError("There's no address waiting for a code. Add your address first.")
        a = claim["address"]
        typed = re.sub(r"\s+", "", code) if isinstance(code, str) else ""
        if self.s.channel_held(a, slot) or not secrets.compare_digest(typed.encode(), claim["code"].encode()):
            claim["tries"] += 1
            if claim["tries"] >= CONFIRM_TRIES:
                del self.claims[slot], self.of[slot]
                raise ChannelError("That code didn't work too many times. Add your address again for a new code.")
            raise ChannelError("That code doesn't match. Use the code in the latest message Belong sent to the address.")
        del self.claims[slot]
        mine["confirmed"] = True
        self._link(a, slot)
        self.pending.pop(a, None)
        self.s._event("in", f"{self.s.slots[slot].name} confirmed their address",
                      "They can use the message channel now.", slots=[slot])
        return a

    def set_prefs(self, slot: str, prefs) -> None:
        """The message channel on or off (off: messages from their address aren't read), and message updates (matches,
        questions and messages sent without their writing first). Only a plain true turns one on; a key not sent
        keeps what it was."""
        self._off()
        self.s._signed_up(slot)
        mine = self.of.get(slot)
        if not mine:
            raise ChannelError("Add your address first.")
        prefs = prefs if isinstance(prefs, dict) else {}
        for k in ("on", "updates"):
            if k in prefs:
                mine[k] = prefs[k] is True
        self.s._event("in", f"{self.s.slots[slot].name} changed their message settings",
                      f"The message channel {'on' if mine['on'] else 'off'}, updates {'on' if mine['updates'] else 'off'}.",
                      slots=[slot])

    def _fresh(self, at: str) -> bool:
        return _when(self._now()) - _when(at) < timedelta(days=TOKEN_DAYS)

    def _usable(self, a: str):
        """The slot whose confirmed address this is, with the message channel on, or None. With kept accounts, one not on a
        phone since a restart is seated for it (DemoSession.seat_by_channel)."""
        if a not in self.accounts:
            self.s.seat_by_channel(a)
        slot = self.accounts.get(a)
        mine = self.of.get(slot) if slot else None
        return slot if mine and mine["confirmed"] and mine["on"] and slot in self.s.slots else None

    # -- receiving -----------------------------------------------------------------------------------

    def receive(self, msg, owner=None, closed=False) -> str:
        """One message arriving at Belong. Call WITHOUT the session lock (the agents are called off it). Returns what
        happened, in one word, for the demo's inbox: "ignored", "limited", "signup", "done".

        With kept accounts: only test addresses are read (test_only). owner: the browser writing (a hash of its channel
        cookie), whose own messages these are; closed: the server found the address on an account this browser isn't
        signed in to. Messages from such an address, or from one another browser is signing up with, do nothing for
        anyone and gets a stand-in answer only its writer sees (_stand_in), the same as a free address's, so nobody
        learns whether an address is held."""
        with self._lock():
            if not self.on or not isinstance(msg, dict):  # off: nothing is read, kept or answered
                return "ignored"
            sender, to = address(msg.get("from")), address(msg.get("to"))
            subject = str(msg.get("subject") or "")[:SUBJECT_MAX]
            body = str(msg.get("body") or "")[:BODY_MAX]
            if not sender or not to:
                return "ignored"
            self._expire()
            if self.test_only and not test_address(sender):
                self._blocked("Message ignored", "Only made-up test addresses can use the message channel in this demo.")
                return "ignored"
            if not authenticated(msg):
                # Its sender may not be who the From line says: nothing is done and nothing is sent back to that
                # address (it could be someone else's), and nothing of it is kept.
                self._blocked("Forged message ignored", "Its sender's domain didn't vouch for it, so Belong did nothing "
                                                      "and wrote nothing back.")
                return "ignored"
            headers = msg.get("headers") if isinstance(msg.get("headers"), dict) else {}
            auto = {str(k).lower(): str(v).strip().lower() for k, v in headers.items()}.get("auto-submitted", "no")
            if auto != "no":
                # An out-of-office or other automatic message (RFC 3834): never read, never answered, so no loop and no
                # step taken that its person didn't write.
                self._blocked("Automatic message ignored", "Belong never reads or answers automatic messages.")
                return "ignored"
            if owner is not None and (closed or self._pending_other(sender, owner)):
                return self._stand_in(sender, to, subject, body, owner)
            times = self.inbound[sender] = self._within_day(self.inbound.get(sender, []))
            if len(times) >= INBOUND_PER_DAY:
                self._blocked("Message ignored", f"More than {INBOUND_PER_DAY} messages from one address today.")
                return "ignored"
            times.append(self._now())
            self.boxes.setdefault(sender, []).append({"n": len(self.boxes.get(sender, [])), "direction": "out",
                                                      "from": sender, "to": to, "subject": subject, "body": body,
                                                      "at": self.s.clock.now(), "owner": owner})
            text = own_text(body)
            if to == BELONG_ADDRESS:
                slot = self._usable(sender)
                if slot is None:
                    return self._unknown(sender, text, owner)
                route = ("main", slot)
            else:
                m = _TOKEN_ADDRESS.fullmatch(to)
                found = self.tokens.get(m.group(2)) if m else None
                if not found or found[0] != m.group(1):
                    self._blocked("Message ignored", "Sent to a reply address Belong never gave out.")
                    return "ignored"
                slot = self._usable(sender)
                if slot is None or slot != found[1]:
                    # A reply address works only for the address it was given to: a guessed, passed-on or stolen one
                    # does nothing, and gets no answer either way.
                    self._blocked("Message ignored", "A reply address used by an address it wasn't given to.")
                    return "ignored"
                route = found
        if route[0] == "main":
            return self._to_main(route[1], text, sender)
        if route[0] == "l":
            return self._to_listing(route[1], route[2], text, sender)
        return self._to_intro(route[1], route[2], route[3], text, sender)

    def _pending_other(self, a: str, owner: str) -> bool:
        """Is another browser signing up with this address (a live sign-up link that it wrote for)?"""
        p = self.pending.get(a)
        return p is not None and self._fresh(p["at"]) and p.get("owner") not in (None, owner)

    def _signup_text(self, token: str) -> str:
        # While text messages and the ID check are off (switches.py), it names neither.
        asks = (", and a code by text message (or an ID check, if you'd like to be verified). " if self.s.verify_on
                else ". ")
        return ("To use the message channel, first sign up: "
                f"{SIGNUP_LINK}{token}\n\nIt asks your first name, your birthday and your gender"
                + asks +
                "Until it's done, nothing you send goes live and nobody is matched with you. What "
                "you wrote is kept for your agent until then.\n\nIf you didn't write to Belong, "
                "ignore this message.")

    def _stand_in(self, sender: str, to: str, subject: str, body: str, owner: str) -> str:
        """Lock held. Messages from an address someone else holds or is signing up with, written in this browser: nothing
        is done, read or kept for anyone else, and the writer gets exactly what a free address gets (its own message in
        its inbox, the same events, and to Belong the sign-up message, under the same daily limits), except that its
        link works nowhere. Only this browser sees it, and nothing counts against the address's own limits."""
        now = self._now()
        kept = self.stand_ins.setdefault((owner, sender), {"read": [], "sent": [], "token": secrets.token_hex(16)})
        kept["read"] = self._within_day(kept["read"])
        if len(kept["read"]) >= INBOUND_PER_DAY:
            self._blocked("Message ignored", f"More than {INBOUND_PER_DAY} messages from one address today.")
            return "ignored"
        kept["read"].append(now)
        box = self.boxes.setdefault(sender, [])
        box.append({"n": len(box), "direction": "out", "from": sender, "to": to, "subject": subject, "body": body,
                    "at": self.s.clock.now(), "owner": owner})
        if to != BELONG_ADDRESS:
            m = _TOKEN_ADDRESS.fullmatch(to)
            found = self.tokens.get(m.group(2)) if m else None
            if not found or found[0] != m.group(1):
                self._blocked("Message ignored", "Sent to a reply address Belong never gave out.")
            else:
                self._blocked("Message ignored", "A reply address used by an address it wasn't given to.")
            return "ignored"
        kept["sent"] = self._within_day(kept["sent"])
        if len(kept["sent"]) >= UNVERIFIED_PER_DAY:
            return "ignored"
        kept["sent"].append(now)
        box.append({"n": len(box), "direction": "in", "from": BELONG_ADDRESS, "to": sender,
                    "subject": "Finish signing up for Belong", "body": self._signup_text(kept["token"]),
                    "at": self.s.clock.now(), "owner": owner})
        self.s._event("out", "Belong sent a message", "Signup message. Only its recipient reads what it says.", slots=[])
        return "signup"

    def _unknown(self, sender: str, text: str, owner=None) -> str:
        """Lock held. Messages to Belong from an address it can't act for: no account has it confirmed (sign-up), or
        The message channel turned off. Another account's claim on the address that nobody confirmed changes nothing
        here: they are messages from an address without an account. Fixed words only, at most UNVERIFIED_PER_DAY a day."""
        slot = self.accounts.get(sender)
        if slot is not None:
            if slot not in self.s.slots or self.of.get(slot, {}).get("on", True):
                return "ignored"  # an account no longer in use: nothing to say to it
            sent = self._send_limited(sender, "notice", "The message channel is off",
                                      "The message channel is off for this address, so nothing in your message was read or "
                                      "done. You can turn it on again in Settings in the Belong app.")
            return "limited" if sent else "ignored"
        p = self.pending.get(sender)
        if p is None or not self._fresh(p["at"]):
            if p is not None:
                self.tokens.pop(p["token"], None)
            token = secrets.token_hex(16)
            p = self.pending[sender] = {"token": token, "held": [], "at": self._now(), "owner": owner}
            self.tokens[token] = ("signup", sender, p["at"])
        if text and len(p["held"]) < HELD_MAX:
            p["held"].append(text)
        sent = self._send_limited(sender, "signup", "Finish signing up for Belong", self._signup_text(p["token"]),
                                  owner=owner)
        return "signup" if sent else "ignored"

    def _signup_token(self, token, owners=None) -> str:
        """Lock held. The address a sign-up link is for, or ChannelError once it doesn't work. owners: with kept
        accounts, what the browser using it may read (server.Browser.channel_owners); the link then works only in the
        browser that wrote for it, so a link seen or guessed elsewhere opens nothing."""
        self._off()
        found = self.tokens.get(token) if isinstance(token, str) else None
        if not found or found[0] != "signup" or not self._fresh(found[2]):
            raise ChannelError(DEAD_LINK)
        if owners is not None and (self.pending.get(found[1]) or {}).get("owner") not in owners:
            raise ChannelError(DEAD_LINK)
        if self.test_only and not test_address(found[1]):
            raise ChannelError(DEAD_LINK)
        return found[1]

    def signup_token_live(self, token, owners=None) -> bool:
        """Lock held. Whether a sign-up link still works in this browser (the username check binds to one; it doesn't
        use it up)."""
        try:
            self._signup_token(token, owners)
        except ChannelError:
            return False
        return True

    def sms_start(self, token, number, owners=None) -> dict:
        """Lock held. The sign-up link's code by text message (Belong's own front end's door, doors.SmsDoor; simulated,
        so the answer carries the code and its "Demo only" note): for that link alone, under the same limits as a
        phone's."""
        from .demo import DemoError
        self._signup_token(token, owners)
        try:
            return self.s.sms_start(None, number, asker=f"channel:{token}")
        except DemoError as e:
            raise ChannelError(str(e))

    def puzzle_for(self, token, owners=None) -> None:
        """Lock held. The sign-up link must still work in this browser before its compute puzzle is handed out (while
        text messages are off: signup's proof). Raises ChannelError otherwise."""
        self._signup_token(token, owners)

    def signup(self, token, name, birthday, gender, number=None, code=None, owners=None, username=None,
               proof=None) -> str:
        """The sign-up link's page: the same sign-up as the app's. With a phone number and the code sms_start sent for
        this link, an unverified account through the text message door (sign_up); without, the account straight
        through the ID check (verify). While text messages and the ID check are off (switches.py), neither: proof, a
        compute puzzle the page solved ({challenge, counter}), opens an unverified account through the puzzle's door.
        Makes their account (a phone slot of its own), links the address, and passes what they wrote before to their
        main agent. Call WITHOUT the session lock. Returns the new account's slot."""
        from .demo import DemoError, _Slot
        with self._lock():
            a = self._signup_token(token, owners)
            if self.s.channel_held(a):
                raise ChannelError("That address already has an account.")
            if self.s.store is not None:
                slot = self.s.new_slot_id()  # a kept account's seat: random, like every seat
            else:
                slot = f"C{self.next_slot}"
                while slot in self.s.slots or slot in self.s.handed_back:
                    self.next_slot += 1
                    slot = f"C{self.next_slot}"
            self.s.slots[slot] = _Slot(slot)
            self.s.slots[slot].front = "channel"
            try:
                if not self.s.verify_on:
                    self.s.sign_up(slot, "proof_of_work", name, birthday, gender, proof, asker=f"channel:{token}",
                                   username=username)
                elif number is None:
                    self.s.verify(slot, name, birthday, gender, username=username)
                else:
                    self.s.sign_up(slot, "sms", name, birthday, gender, {"number": number, "code": code},
                                   asker=f"channel:{token}", username=username)
            except DemoError:
                del self.s.slots[slot]
                raise
            if self.s.store is None:
                self.next_slot += 1
            del self.tokens[token]
            held = self.pending.pop(a, {}).get("held", [])
            self.of[slot] = {"address": a, "confirmed": True, "on": True, "updates": True}
            self._link(a, slot)
            st = self.s.slots[slot]
            self._told(slot)["main"] = len(st.main_chat)
            if held:
                st.greeted = False  # they've already said what they want: that goes to their agent, not Your info
            else:
                self._send_to(slot, "reply", "Welcome to Belong", st.main_chat[-1]["text"] + self._main_footer(),
                              via=a)
        if held:
            self._to_main(slot, "\n\n".join(held), a)
        return slot

    # -- what a person's message asks for --------------------------------------------------------------

    def _told(self, slot: str) -> dict:
        return self.told.setdefault(slot, {"main": 0, "listings": {}, "intros": set(), "connected": set(),
                                           "relayed": {}, "questions": set()})

    def _to_main(self, slot: str, text: str, via: str) -> str:
        """Messages to Belong itself: their main agent, as the chat icon in the app."""
        from .demo import DemoError
        error = None
        if not text:
            error = "Your message was empty, so there was nothing to pass on."
        else:
            try:
                self.s.main_message(slot, text, cards=False)  # a message draws no cards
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
            if not self._send_to(slot, "reply", "Re: your message to Belong", words + self._main_footer(), via=via):
                return "done"
            for lid in dict.fromkeys(opened):
                if any(l.id == lid for l in st.listings):
                    self._listing_message(slot, lid, [], via)
        return "done"

    @staticmethod
    def _main_footer() -> str:
        return ("\n\n--\nReply to this message to talk to your agent: it can start a listing or change one. To answer "
                "a match, reply to that match's own message.")

    def _to_listing(self, slot: str, listing_id: str, text: str, via: str) -> str:
        """Messages to one listing's reply address: "start" goes live through the Warden's entry check, a yes or no
        answers its one question waiting, and anything else goes to that listing's own agent."""
        from .demo import DemoError
        with self._lock():
            st = self.s.slots[slot]
            mine = next((l for l in st.listings if l.id == listing_id), None)
            if mine is None:
                self._send_to(slot, "reply", "That listing was deleted", "That listing was deleted, so nothing was "
                              "done.", via=via, sender=self._reply_address("l", (slot, listing_id), (slot, listing_id)))
                return "done"
            word = one_word(text)
            if word in START_WORDS:
                return self._start(slot, mine, via)
            asked = self.s._listing_state(mine)["followups"]
            if len(asked) == 1 and (word in REPLY_WORDS if asked[0]["answer"]["type"] == "yes_no"
                                    else _AGE_RANGE.fullmatch(word) is not None):
                return self._answer(slot, mine, asked[0], word, via)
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
                if self._listing_message(slot, listing_id, notes, via):
                    for lid in dict.fromkeys(moved):  # a separate listing its agent started: its own message and address
                        if any(l.id == lid for l in st.listings):
                            self._listing_message(slot, lid, [], via)
        return "done"

    def _start(self, slot: str, mine, via: str) -> str:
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
        self._listing_message(slot, mine.id, notes, via)
        return "done"

    def _answer(self, slot: str, mine, question: dict, word: str, via: str) -> str:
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
        self._listing_message(slot, mine.id, notes, via)
        return "done"

    def _to_intro(self, slot: str, listing_id: str, intro_id: str, text: str, via: str) -> str:
        """Messages to an introduction's reply address: yes or no while it waits on them; once both said yes, a message to
        the other person (send_message), unless it holds their own address or one of Belong's."""
        from .demo import DemoError
        with self._lock():
            st = self.s.slots[slot]
            here = {"via": via,  # answered from the same reply address
                    "sender": self._reply_address("i", (slot, intro_id), (slot, listing_id, intro_id))}
            mine = next((l for l in st.listings if l.id == listing_id), None)
            if mine is None:
                self._send_to(slot, "reply", "That listing was deleted", "That listing was deleted, so nothing was "
                              "done.", **here)
                return "done"
            item = next((i for i in self.s._listing_state(mine)["intros"] if i["intro_id"] == intro_id), None)
            status = item["status"] if item else "closed"
            if status == "connected":
                if not text:
                    return "done"
                if self._gives_away_address(text, st.person_id, via):
                    self._send_to(slot, "reply", "Your message wasn't sent",
                                  "Your message wasn't passed on: it holds your own address or one of Belong's "
                                  "addresses, often in the earlier message quoted under your reply. Write just your "
                                  "message and send it again.", **here)
                    return "done"
                before = len(self.s.threads.get(intro_id, []))
                try:
                    self.s.send_message(slot, intro_id, text)
                    self.by_channel.add((intro_id, before))
                except DemoError as e:
                    self._send_to(slot, "reply", "Your message wasn't sent", str(e), **here)
                return "done"
            word = one_word(text)
            if status == "pending" and word in REPLY_WORDS:
                try:
                    self.s.decide(slot, intro_id, REPLY_WORDS[word])
                except DemoError as e:
                    self._send_to(slot, "reply", "Your answer wasn't recorded", str(e), **here)
                    return "done"
                words = ("Thanks, you said yes. You'll hear from Belong when they answer." if REPLY_WORDS[word]
                         else "Thanks, you said no. Nobody is told who said no.")
                if REPLY_WORDS[word] and self.s.warden.is_connected(intro_id):
                    return "done"  # connected: the connected message says so (sync, in decide)
                self._send_to(slot, "reply", "Your answer", words, **here)
                return "done"
            words = {"pending": "To answer this match, reply with just yes or no. Nothing else is passed on until "
                                "you've both said yes.",
                     "waiting": "You've said yes. Nothing is passed on until they say yes too."}.get(
                status, "This match is closed, so nothing was done.")
            self._send_to(slot, "reply", "About this match", words, **here)
        return "done"

    def _gives_away_address(self, text: str, person: str, sender: str) -> bool:
        """Does a message to pass on hold its writer's own address (the one it came from, or any they've
        linked) or one of Belong's addresses?"""
        theirs = {sender} | {a for a, held in self.links.items() if any(h["person"] == person for h in held)}
        return any(a.lower() in theirs or a.lower().endswith("@" + BELONG_DOMAIN) for a in _ANY_ADDRESS.findall(text))

    # -- what Belong writes about a listing ------------------------------------------------------------

    def _reply_address(self, kind: str, key: tuple, target: tuple) -> str:
        table = self.listing_token if kind == "l" else self.intro_token
        token = table.get(key)
        if token is None:
            token = table[key] = secrets.token_hex(16)
            self.tokens[token] = (kind, *target)
        return f"{kind}-{token}@{BELONG_DOMAIN}"

    def _listing_message(self, slot: str, listing_id: str, notes: list, via: str | None = None) -> bool:
        """Lock held. One listing's message to its own person: what its agent said since the last one, the notes, and
        the profile as their phone shows it, hidden details included (to them alone), from that listing's own reply
        address. Only to their confirmed address as it is now (and, given via, only if that's still it). Whether it
        went."""
        if self._to(slot, via) is None:
            self._blocked("Message not sent", "The account's confirmed address changed meanwhile, so Belong sent "
                                            "nothing.")
            return False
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
        return self._send_to(slot, "draft", f"Your listing: {l['title']}", "\n\n".join(p for p in parts if p),
                             via=via, sender=sender)

    @staticmethod
    def _profile(l: dict) -> str:
        """A listing's profile as the phone shows it to its person: shown details, then hidden ones, each marked."""
        rows = [f for f in (l.get("draft") or {}).get("fields", [])
                if f.get("enabled", True) and f.get("value") not in (None, "", [])]
        if not rows:
            return ""
        line = lambda f: f"  {f.get('label') or agent.label_for(f['key'])}: {_value(f['value'], f['key'])}"
        shown = [line(f) for f in rows if f.get("visibility") != "hidden"]
        hidden = [line(f) for f in rows if f.get("visibility") == "hidden"]
        out = ["Your profile (only you get this message):", "Shown", *shown]
        if hidden:
            out += [HIDDEN_NOTE, *hidden]
        return "\n".join(out)

    # -- what Belong writes without being asked: only to accounts with message updates on ----------------------

    def sync(self) -> None:
        """Lock held. For each account with message updates on: what its phone now shows that it hasn't been sent
        yet (a new match, a question, being connected, a message from someone it's connected with, its agent's own
        messages), written from that phone's own phone_state. Nothing while the channel is off."""
        if not self.on:
            return
        self._expire()
        for slot, mine in list(self.of.items()):
            if not (mine["confirmed"] and mine["on"] and mine["updates"]) or self._to(slot) is None:
                continue
            if self.s.slots[slot].person is None:
                continue
            self._sync_one(slot)

    def _sync_one(self, slot: str) -> None:
        st, told, a = self.s.slots[slot], self._told(slot), self._to(slot)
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
                self._listing_message(slot, l["id"], [])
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
        """A match's messages: the introduction (what they show, the Warden's badge, why, and how to answer), being
        connected, and the other person's messages."""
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
                    (wishes if k.startswith("them:") else fields).append(f"  {agent.label_for(k)}: {_value(v, k)}{ideally}")
                top = ("Close match: not exactly what you asked for. They aren't told about you unless you say yes."
                       if i["close"] else f"Belong found someone for your listing: {l['title']}.")
                ask = ("Reply with just yes if you'd like to be put in touch, or no if not. Nobody is told who said no."
                       if i["status"] == "pending" else "You've said yes. You'll hear when they answer.")
                # The Warden's badge from the view, in its exact words (schema.BADGE), as the phone shows it.
                badge = view.get("verified") if view.get("verified") in BADGE.values() else None
                self._send(a, "intro", f"Belong found someone for: {l['title']}",
                           "\n\n".join([top, "What they show:\n" + "\n".join(fields),
                                        *([f"{BADGE_LINE}{badge}"] if badge else []),
                                        # Holders only (TRUST.md #97): that it applied, never the badge's number or name.
                                        *([HELD_LINE] if i.get("held") is not None else []),
                                        *(["What they'd like:\n" + "\n".join(wishes)] if wishes else []),
                                        f"Why: {view.get('reason', '')}", ask]),
                           sender=sender, person=st.person_id, intro_id=iid, slot=slot)
        if i["status"] != "connected":
            return
        if iid not in told["connected"]:
            told["connected"].add(iid)
            self._send(a, "connected", f"You're connected: {l['title']}",
                       "You both said yes. Reply to this message to write to them: Belong passes your message on, and "
                       "neither of you sees the other's address. Your messages also show in the app's Found "
                       "chat.", sender=sender, person=st.person_id, intro_id=iid, slot=slot)
        thread = i.get("thread") or []
        first = (i["view"] or {}).get("fields", {}).get("first_name")
        for n in range(told["relayed"].get(iid, 0), len(thread)):
            m = thread[n]
            if m["mine"]:
                continue
            who = first if isinstance(first, str) and first else "Your match"
            self._send(a, "relay", f"Re: {l['title']}",
                       f"{who} wrote:\n\n{m['text']}\n\n--\nReply to this message to answer. Belong passes it on; "
                       "neither of you sees the other's address.",
                       sender=sender, person=st.person_id, intro_id=iid, author=self._other(iid, l["id"]), slot=slot)
        told["relayed"][iid] = len(thread)

    def _other(self, intro_id: str, listing_id: str) -> str:
        intro = self.s.intros[intro_id]
        return intro.person_b if intro.person_a == listing_id else intro.person_a

    # -- the demo's inbox, and the audit ----------------------------------------------------------------

    @staticmethod
    def own_words(st) -> list:
        """What a person typed themselves (their name, their chats): their own words may come back to them."""
        words = [st.name or ""] + [m["text"] for m in st.main_chat + st.info_chat if m.get("from") == "me"]
        for l in st.listings:
            words += [m.get("typed") or m["text"] for m in l.chat if m.get("from") in ("me", "main")]
            words += list(l.said_before)
        return [w for w in words if w]

    def forget(self, slot: str) -> None:
        """A deleted account (DemoSession.delete_account): its address unlinked, and its inbox, sign-up link, codes,
        reply addresses and what was sent to it gone from memory. What was sent stays in `sent` for the leak audit
        until a restart, and who held the address when (`links`) with it."""
        mine = self.of.pop(slot, None)
        a = mine["address"] if mine else None
        if a and self.accounts.get(a) == slot:
            self._unlink(a)
        for held in (a, (self.claims.get(slot) or {}).get("address")):
            if held:
                self.boxes.pop(held, None)
                for key in [k for k in self.stand_ins if k[1] == held]:
                    del self.stand_ins[key]
                self.pending.pop(held, None)
                self.inbound.pop(held, None)
                self.limited.pop(held, None)
        self.claims.pop(slot, None)
        self.told.pop(slot, None)
        self.changes.pop(slot, None)
        for token, found in list(self.tokens.items()):
            if found[0] in ("l", "i") and found[1] == slot or found[0] == "signup" and found[1] == a:
                del self.tokens[token]
        for kept in (self.listing_token, self.intro_token):
            for key in [k for k in kept if k[0] == slot]:
                del kept[key]

    def inbox(self, a: str, owners=None) -> list:
        """One address's own messages, both ways (only ever shown for that address). owners: with kept accounts, only the
        messages whose "owner" is in it (server.inbox: None in it for the messages to the account this browser holds);
        the owner itself is never given out, and the messages are numbered again, so no gap shows another's."""
        mine = [m for m in self.boxes.get(address(a), []) if owners is None or m.get("owner") in owners]
        return [{**{k: v for k, v in m.items() if k != "owner"}, "n": n} for n, m in enumerate(mine)]

    def audit_input(self) -> dict:
        """Everything the leak audit (leaks.py, A13) reads about message, as plain data: every message sent, who held
        each address between which messages, the threads relayed messages come from, what each person typed themselves
        (their own words may come back to them), which decisions were yes, and when each close match was passed on."""
        own = {pid: list(words) for pid, words in self.s.departed.items()}
        for st in list(self.s.slots.values()) + list(self.s.handed_back.values()):
            own[st.person_id] = self.own_words(st)
        return {"messages": [dict(m) for m in self.sent], "domain": BELONG_DOMAIN,
                "links": {a: [dict(h) for h in held] for a, held in self.links.items()},
                "limited_per_day": UNVERIFIED_PER_DAY, "own_words": own,
                # Whether a match's badge is in its messages at all: never while the ID check is off (switches.py).
                "badges": self.s.verify_on,
                "threads": {k: [{"from": m["from"], "text": m["text"], "by_channel": (k, n) in self.by_channel}
                                for n, m in enumerate(v)] for k, v in self.s.threads.items()},
                "yes": sorted(k for k, v in self.s.decisions.items() if v is True),
                # The board change each close match reached its other person at (its recipient's yes), so a message
                # about one is read against when that yes came.
                "passed": dict(self.s.close_passed)}
